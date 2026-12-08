"""News collection for the radar: RSS headlines from general feeds, Yahoo per-symbol feeds and Google News.

Three groups of feeds are read on a radar run (see ``collect``), the most important first:

* the general feeds in ``GENERAL_FEEDS``, every run (group ``general``);
* Google News for each held position (group ``held``; the newest ``GOOGLE_PER_SYMBOL`` items of each);
* the Yahoo Finance feed of one quarter of the watchlist, rotating so every symbol refreshes hourly
  (group ``yahoo``; the radar runs every 15 minutes).

Each headline becomes ``{id, t, title, source, link, lang, symbols}`` (``collect`` adds ``group``, and ``feed_symbol``
on Yahoo items); ``merge`` folds new items into the stored list and shares its room between the groups.

Feeds are not trusted. Downloads are bounded in size and time, and every address they touch, redirects included, must
be https (``http_get``); a feed that declares XML entities is refused; text fields come out as plain text, which the
web layer must still escape on output; links must be http(s) URLs; absurd dates are replaced; a feed yields at most
its newest 100 items.
Network access goes through an injectable ``fetch(url) -> bytes`` so tests never touch the network.
"""
from __future__ import annotations

import calendar
import copy
import hashlib
import html
import io
import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple
from urllib.parse import quote, urljoin, urlparse, urlsplit

import feedparser
import requests
from feedparser.encodings import convert_to_utf8

log = logging.getLogger(__name__)

# feedparser reads a time-zone name it does not know as UTC, which puts the dates of 'EET' feeds two hours too late.
# These are the European zones that real feeds use (hours east of UTC); feedparser looks the table up on every parse.
_EXTRA_TIMEZONES = {"wet": 0, "west": 1, "cet": 1, "cest": 2, "eet": 2, "eest": 3}
try:
    from feedparser.datetimes import rfc822 as _feedparser_rfc822
    _feedparser_rfc822.timezone_names.update(_EXTRA_TIMEZONES)
except (ImportError, AttributeError):                # a feedparser release that keeps its table somewhere else
    log.warning("could not teach feedparser the European time-zone names: their dates will read 1-3 hours late")

# A current desktop Chrome: several feed hosts turn a bare python-requests User-Agent away.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/158.0.0.0 Safari/537.36")
TIMEOUT_S = 15            # per network read (connect, then each wait for the next bytes)
TOTAL_S = 20              # wall clock for one whole download, however slowly it trickles in (hard stop: ``http_get``)
MAX_BYTES = 4 * 1024 * 1024   # a response above this is refused: as declared, or counted after decompression
MAX_REDIRECTS = 3         # redirects that ``http_get`` follows, by hand, for one download
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)   # the statuses requests itself follows; 300 and 304 are not redirects
MAX_ITEMS_PER_FEED = 100  # the newest few of a feed are all the radar ever shows
MAX_TITLE = 300           # characters of a headline kept
MAX_PUBLISHER = 100       # characters of a publisher name kept
MAX_LINK = 2048           # a longer URL is not a news link
_READ_CHUNK = 64 * 1024
_RAW_TEXT_MAX = 2000      # characters of a feed field that cleaning looks at, so that hostile fields stay cheap
_STRIP_PASSES = 8         # rounds of tag stripping: markup nested deeper than this is no headline
ROTATION_SLOTS = 4        # a quarter of the watchlist's Yahoo feeds per radar run (every 15 min: each symbol hourly)
GOOGLE_PER_SYMBOL = 20    # Google answers with up to 100 items per query: keep the newest few of each held symbol
TITLE_KEY_CHARS = 100     # merge compares headlines by their first 100 normalised characters at most
# Room in the stored list (of 200 items) that each group is sure of; room a group does not use goes to the others.
GROUP_QUOTAS = {"general": 90, "held": 60, "yahoo": 50}
_GROUP_RANK = {"held": 0, "general": 1, "yahoo": 2}      # a story seen in several groups counts toward the lowest rank
ERROR_TEXT_MAX = 160      # characters of an exception message kept in a reported error

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MIN_DATE = datetime(2000, 1, 1, tzinfo=timezone.utc)   # an earlier feed date is a placeholder (zero timestamp, year 1)
_MAX_AHEAD = timedelta(days=1)                          # a feed date further ahead than this is no publishing time
_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")      # '<' or '</' straight into a letter: '<2%' and 'a < b' are no tags
_SPACES_RE = re.compile(r"\s+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")   # C0 and C1 controls and DEL; tab, CR and LF are among them
_UNSAFE_LINK_RE = re.compile(r"[\"'<>\s]")           # what could end an href attribute or start markup in a link
# '<!ENTITY' with up to three NULs between its letters, so that UTF-16 and UTF-32 spellings are caught too. A news
# feed has no use for entities, and feedparser expands them without limit (a 14 kB response became a 10 MB title).
_ENTITY_DECL = re.compile(rb"<\x00{0,3}!\x00{0,3}E\x00{0,3}N\x00{0,3}T\x00{0,3}I\x00{0,3}T\x00{0,3}Y")
_DOCTYPE_DECL = re.compile(rb"<\x00{0,3}!\x00{0,3}D\x00{0,3}O\x00{0,3}C\x00{0,3}T\x00{0,3}Y\x00{0,3}P\x00{0,3}E")
# '<' straight into a name: the start of an element. What comes before the first one is the prolog.
_ELEMENT_START = re.compile(rb"<\x00{0,3}[A-Za-z_]")
# The encoding that the XML declaration, right at the start of a document, names (feedparser looks for it there too).
_XML_ENCODING = re.compile(rb"""\A<\?xml\s[^>]*?\bencoding\s*=\s*["']([^"']*)["']""")
_SUFFIX_SEP = " - "                              # Google News: 'Headline - Publisher'
# What a Google News query adds after an instrument's name, by the class the universe gives it (stocks, ETFs: 'stock').
_QUERY_WORD = {"crypto": "price", "commodity": "price", "forex": "exchange rate", "index": "index"}
# Romanian feeds often spell s and t with a cedilla; the correct letters have a comma below:
# U+015F U+0163 U+015E U+0162 (cedilla s, t, S, T) become U+0219 U+021B U+0218 U+021A (comma-below s, t, S, T).
_RO_COMMA_BELOW = {0x015F: chr(0x0219), 0x0163: chr(0x021B), 0x015E: chr(0x0218), 0x0162: chr(0x021A)}
RO_SOURCES = frozenset({"Ziarul Financiar"})     # feeds whose headlines are Romanian; every other feed is English

GENERAL_FEEDS = {
    "CNBC": "https://www.cnbc.com/id/10000664/device/rss/rss.html",
    "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "Investing.com": "https://www.investing.com/rss/news.rss",
    "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
    "BCE": "https://www.ecb.europa.eu/rss/press.html",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Ziarul Financiar": "https://www.zf.ro/rss",
}


def yahoo_feed(symbol: str) -> str:
    """Yahoo Finance headline feed of one symbol. The symbol is percent-encoded: '^GSPC', 'GC=F' are legal tickers."""
    return f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote(symbol, safe='')}&region=US&lang=en-US"


def google_feed(query: str) -> str:
    """Google News search feed (English edition)."""
    return f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"


def _read_capped(resp: requests.Response, deadline: float) -> bytes:
    """The body of a streamed response, refused when it passes ``MAX_BYTES`` (counted after decompression, so a gzip
    bomb stops early) or when the clock passes ``deadline``. ``read1`` returns after one network read, so the clock
    is looked at between the chunks of a slow trickle (``iter_content`` would wait for a whole chunk first)."""
    body = bytearray()
    while chunk := resp.raw.read1(_READ_CHUNK, decode_content=True):
        body += chunk
        if len(body) > MAX_BYTES:
            raise ValueError(f"response over the {MAX_BYTES}-byte cap")
        if time.monotonic() > deadline:
            raise requests.Timeout(f"response took over {TOTAL_S} s")
    return bytes(body)


class _FeedSession(requests.Session):
    """The Session of ``http_get``, which follows redirects by hand (it passes ``allow_redirects=False``).

    That alone does not keep requests away from a redirect's body: ``Session.send`` still builds ``response.next``
    for the answer, and doing so reads the whole body into memory (a 300 MiB body took 633 MB). Nothing here uses
    ``.next``, so the one call of ``resolve_redirects`` that builds it does nothing."""

    def resolve_redirects(self, resp, req, yield_requests=False, **kwargs):
        if yield_requests:                       # the call that builds ``response.next``
            return iter(())
        return super().resolve_redirects(resp, req, yield_requests=yield_requests, **kwargs)


def _redirect_target(resp: requests.Response, url: str) -> str | None:
    """Where ``resp``, the answer to ``url``, sends the client: its Location resolved against ``url``. None when it is
    no redirect: a status that is not one of ``_REDIRECT_STATUSES``, or a redirect that gives no address."""
    location = resp.headers.get("Location")
    if resp.status_code not in _REDIRECT_STATUSES or not location:
        return None
    try:                       # http.client reads header bytes as latin-1, but servers mean UTF-8 (as requests assumes)
        location = location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    return urljoin(url, location)


def _body_of_final_answer(resp: requests.Response, url: str, deadline: float) -> bytes:
    """The body of ``resp``, the answer that ends the chain, if it is a 2xx answer within the size and time caps."""
    resp.raise_for_status()                                          # 4xx / 5xx
    if not 200 <= resp.status_code < 300:                            # a stray 1xx or 3xx is not a feed either
        raise requests.HTTPError(f"unexpected HTTP status {resp.status_code} for {url}", response=resp)
    declared = resp.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise ValueError(f"response of {declared} bytes is over the {MAX_BYTES}-byte cap")
    return _read_capped(resp, deadline)


def _http_get_hops(url: str) -> bytes:
    """GET ``url`` and return the body, as long as it is a small, prompt answer from an https address.

    Redirects are followed here, by hand, at most ``MAX_REDIRECTS`` of them. Every address, the first and each
    Location (resolved against the address it came from), must be https and is checked before anything is sent to
    it. The body of a redirect answer is never read: the answer is closed at once. The body of the answer that ends
    the chain is read at most ``MAX_BYTES`` long, and the whole download, hops included, should be over within
    ``TOTAL_S`` seconds: the clock is looked at between requests and between reads (``http_get`` adds a hard stop).

    Raises for network errors, non-2xx answers, an address that is not https, more than ``MAX_REDIRECTS`` redirects,
    a body above ``MAX_BYTES`` and a download that takes more than ``TOTAL_S`` seconds.

    TLS certificate verification stays on (the requests + certifi defaults); never weaken it here.
    """
    deadline = time.monotonic() + TOTAL_S
    redirects = 0
    with _FeedSession() as session:
        while True:
            if urlsplit(url).scheme != "https":                      # checked before sending, so no hop can downgrade
                raise ValueError(f"only https addresses are fetched, not {url}")
            left = deadline - time.monotonic()
            if left <= 0:
                raise requests.Timeout(f"over {TOTAL_S} s used up before {url} was requested")
            with session.get(url, headers={"User-Agent": USER_AGENT}, timeout=min(TIMEOUT_S, left), stream=True,
                             allow_redirects=False) as resp:
                target = _redirect_target(resp, url)
                if target is None:
                    return _body_of_final_answer(resp, url, deadline)
                if redirects == MAX_REDIRECTS:
                    raise requests.TooManyRedirects(f"more than {MAX_REDIRECTS} redirects, the last one from {url}")
            redirects += 1                                           # the redirect answer is closed here, unread
            url = target


def http_get(url: str) -> bytes:
    """``_http_get_hops`` with a hard stop: no complete answer within ``TOTAL_S`` seconds raises ``requests.Timeout``.

    The clock checks inside ``_http_get_hops`` run between two network reads, and a server can keep one read open for
    as long as it likes: response headers that grow a byte a second, or a gzip header whose comment never ends (the
    decoder has nothing to give, so ``read1`` never returns). So the download runs in a daemon thread, which this
    function waits for at most ``TOTAL_S`` + 1 seconds (the extra second lets an ordinary overrun raise its own, more
    exact error first). A thread still busy then is abandoned: it cannot be killed, but being a daemon it never keeps
    the program alive, and it ends with its connection. Whatever the download raises is raised here too.
    """
    outcome: dict[str, Any] = {}

    def download() -> None:
        try:
            outcome["body"] = _http_get_hops(url)
        except BaseException as exc:                 # whatever it was, the caller gets it
            outcome["error"] = exc

    worker = threading.Thread(target=download, name="news-http-get", daemon=True)
    worker.start()
    worker.join(TOTAL_S + 1)
    if worker.is_alive():
        raise requests.Timeout(f"no complete answer within {TOTAL_S} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["body"]


# ------------------------------------------------------------------------------------------------ one feed

def _as_utc(now: datetime | str | None) -> datetime:
    """``now`` as an aware UTC datetime: None is the current time, a naive datetime counts as UTC, a string is
    read as ISO-8601."""
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        now = datetime.fromisoformat(now)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso(moment: datetime) -> str:
    """'2026-12-07T14:30:00Z': UTC, whole seconds, a four-digit year on every platform."""
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _cap(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters, the last of them an ellipsis when something was cut off."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _clean(text: str | None) -> str:
    """Plain one-line text from a feed field.

    Entities are decoded (the double-encoded kind too); markup is stripped until none is left (``<scr<i>ipt>`` only
    shows its tag once the inner one is gone); control, bidi and zero-width characters are removed; whitespace is
    collapsed; Romanian cedilla letters become the correct comma-below ones.

    The result is PLAIN TEXT, not HTML: a lone '<' or '&' can still be in it, so whatever shows it must escape it
    (``textContent`` in the web app, never ``innerHTML``).
    """
    text = html.unescape((text or "")[:_RAW_TEXT_MAX])
    for _ in range(_STRIP_PASSES):
        stripped = _TAG_RE.sub(" ", text)
        if stripped == text:
            break
        text = stripped
    else:                                            # nested deeper than any real title: drop the angle brackets left
        text = text.replace("<", " ").replace(">", " ")
    text = "".join(" " if ch.isspace() else ch for ch in text
                   if ch.isspace() or unicodedata.category(ch) not in ("Cc", "Cf"))
    return _SPACES_RE.sub(" ", text).strip().translate(_RO_COMMA_BELOW)


def _clean_link(raw: str | None) -> str | None:
    """A feed link made safe to put in an <a href>, or None.

    Control characters (a tab hidden in 'java<tab>script:') and surrounding whitespace are removed; only an http or
    https URL with a real host (not just a port or a user name) and at most ``MAX_LINK`` characters survives; quotes,
    angle brackets and whitespace inside it are percent-encoded, so that it cannot end an attribute or start markup.
    """
    link = _CONTROL_RE.sub("", raw or "").strip()
    if len(link) > MAX_LINK:
        return None
    try:
        parts = urlsplit(link)
        host = parts.hostname
    except ValueError:                               # e.g. an unbalanced '[' in the host
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    return _UNSAFE_LINK_RE.sub(lambda match: quote(match.group(), safe=""), link)


def _entry_time(entry, fetched_at: datetime) -> tuple[datetime, bool]:
    """``(time, implausible)``: the published time, else the updated time, else ``fetched_at``.

    A date before 2000 or more than a day after ``fetched_at`` cannot be a publishing time (zero timestamps, unset
    dates, 'never expires' placeholders): it is replaced by ``fetched_at`` and flagged as implausible.

    The keys are read with ``dict.get`` on purpose: ``FeedParserDict[...]`` answers a missing ``updated_parsed`` with
    ``published_parsed`` and raises a DeprecationWarning while doing so (also when the date text was unusable)."""
    for key in ("published_parsed", "updated_parsed"):
        parsed = dict.get(entry, key)
        if parsed:                                   # feedparser stores None when it cannot read the date
            moment = _EPOCH + timedelta(seconds=calendar.timegm(parsed))
            if moment < _MIN_DATE or moment > fetched_at + _MAX_AHEAD:
                return fetched_at, True
            return moment, False
    return fetched_at, False


def _feed_kind(url: str, source: str) -> str:
    """'google', 'yahoo' or 'plain': how a feed's items name their publisher. Told by the host or by the label."""
    host = (urlparse(url).hostname or "").lower()
    label = source.casefold()
    if host == "news.google.com" or label.startswith("google news"):
        return "google"
    if host.endswith("finance.yahoo.com") or label.startswith("yahoo"):
        return "yahoo"
    return "plain"


def _publisher(entry) -> str:
    """The publisher an entry names in its <source> element ('' when it names none)."""
    source = entry.get("source")
    return _clean(source.get("title")) if hasattr(source, "get") else ""


def _strip_publisher(title: str, publisher: str) -> str:
    """Google News ends every title with ' - Publisher': drop it. Only the last ' - ' goes, so a dash inside the
    headline survives; the publisher named by <source> is tried first, any text after the last ' - ' otherwise."""
    suffix = _SUFFIX_SEP + publisher
    if publisher and title.endswith(suffix):
        return title[: -len(suffix)].rstrip()
    head, sep, _ = title.rpartition(_SUFFIX_SEP)
    return head.rstrip() if sep else title


def _declares_entities(body: bytes) -> bool:
    """Whether ``body`` declares XML entities, which a news feed has no use for and feedparser expands without limit.

    Entities are declared in a DOCTYPE, ahead of the first element. So '<!ENTITY' is refused in that prolog (in
    comments too: feedparser takes a declaration there at its word) and anywhere in a document that has a DOCTYPE (a
    '<z' that is no element, inside the DOCTYPE, would otherwise push a real declaration out of the prolog). In a
    document without a DOCTYPE, '<!ENTITY' after the first element is only text: a CDATA description that quotes it,
    say."""
    if _ENTITY_DECL.search(body) is None:
        return False
    first_element = _ELEMENT_START.search(body)
    if first_element is None or _ENTITY_DECL.search(body, 0, first_element.start()):
        return True
    return _DOCTYPE_DECL.search(body) is not None


def _as_feedparser_reads_it(body: bytes) -> bytes:
    """``body`` after feedparser's own decoding step: the UTF-8 that it goes on to parse. Whatever encoding the feed
    names (EBCDIC, UTF-7, an ISO-2022 whose escape codes vanish when it is decoded), a '<!ENTITY' is plain ASCII here,
    where the bytes of ``body`` need not show it. b'' when the step fails: ``feedparser.parse`` fails the same way."""
    try:
        return convert_to_utf8({}, body, {})
    except Exception:
        return b""


def _may_be_utf8(body: bytes) -> bool:
    """Whether ``body`` claims to be UTF-8: its XML declaration names that encoding, or no encoding at all (which XML
    takes to mean UTF-8)."""
    named = _XML_ENCODING.match(body[:300])
    return named is None or named.group(1).decode("ascii", "replace").lower().replace("-", "") == "utf8"


def fetch_feed(url: str, source: str, fetch: Callable[[str], bytes] = http_get,
               now: datetime | str | None = None) -> list[dict]:
    """Download and parse one feed into items ``{id, t, title, source, link, lang, symbols}``.

    ``id`` is the first 12 hex digits of sha1(link, or the title when there is no link); ``t`` is ISO UTC from the
    entry's published or updated time, or the fetch time ``now`` when it has none or when its date is implausible
    (before 2000, or more than a day ahead of ``now``; logged once per feed). Entries whose title is empty once
    cleaned are skipped. ``symbols`` stays empty: symbol linking happens later.

    Titles come out as plain text (at most ``MAX_TITLE`` characters, comma-below Romanian diacritics): escape them on
    output. ``link`` is None unless the entry has an http(s) URL (see ``_clean_link``). Only the newest
    ``MAX_ITEMS_PER_FEED`` items of a feed are returned.

    ``source`` labels the items. Google News items lose the ' - Publisher' title suffix and, when the entry names a
    publisher, are labelled '<Publisher> via Google News'; Yahoo items likewise '<Publisher> via Yahoo'.

    Fetch errors propagate, and so does a response that is not a feed at all, or declares XML entities (both are a
    ValueError): ``collect`` logs them.
    """
    fetched_at = _as_utc(now)
    body = fetch(url)
    if _declares_entities(body) or _declares_entities(_as_feedparser_reads_it(body)):
        raise ValueError("not a safe feed: it declares XML entities, which a news feed has no use for")
    # A stream, not the bare bytes: feedparser opens a bytes argument as a file when it happens to name one.
    parsed = feedparser.parse(io.BytesIO(body))
    if isinstance(parsed.get("bozo_exception"), feedparser.CharacterEncodingOverride) and _may_be_utf8(body):
        # Declared UTF-8 but not valid UTF-8 (one stray byte is enough): feedparser then reads the WHOLE document as
        # windows-1252 and turns every accented letter into mojibake. Replacing only the bad bytes keeps the rest.
        # A feed that declares another encoding is left to feedparser: with a byte that encoding lacks (0x81 in
        # windows-1250), its own fallback still reads every other letter right, and this repair would not.
        parsed = feedparser.parse(io.BytesIO(body.decode("utf-8", "replace").encode("utf-8")))
    if not parsed.entries and (parsed.get("bozo") or not parsed.get("version")):
        reason = parsed.get("bozo_exception") or "no RSS/Atom markup"
        raise ValueError(f"not a readable RSS/Atom feed ({reason})")
    if parsed.get("bozo") and parsed.entries:
        damage = parsed.get("bozo_exception")
        what = _short_error(damage) if isinstance(damage, BaseException) else "unknown damage"
        log.warning("news feed %s (%s) is damaged (%s); %d item(s) read from it anyway",
                    source, url, what, len(parsed.entries))
    kind = _feed_kind(url, source)
    lang = "ro" if source in RO_SOURCES else "en"
    items = []
    implausible_dates = 0
    for entry in parsed.entries:
        title = _clean(entry.get("title"))
        label = source
        if kind != "plain":
            publisher = _publisher(entry)
            if kind == "google":
                title = _strip_publisher(title, publisher)
            if publisher:
                label = f"{_cap(publisher, MAX_PUBLISHER)} via {'Google News' if kind == 'google' else 'Yahoo'}"
        title = _cap(title, MAX_TITLE)               # after the publisher suffix is gone: it sits at the very end
        if not title:
            continue
        link = _clean_link(entry.get("link"))
        moment, implausible = _entry_time(entry, fetched_at)
        implausible_dates += implausible
        items.append({
            "id": hashlib.sha1((link or title).encode("utf-8"), usedforsecurity=False).hexdigest()[:12],
            "t": _iso(moment),
            "title": title,
            "source": label,
            "link": link,
            "lang": lang,
            "symbols": [],
        })
    if implausible_dates:
        log.warning("news feed %s (%s): %d item(s) dated before 2000 or more than a day ahead, "
                    "stamped with the fetch time instead", source, url, implausible_dates)
    if len(items) > MAX_ITEMS_PER_FEED:              # a feed may list its oldest items first
        items = sorted(items, key=lambda item: item["t"], reverse=True)[:MAX_ITEMS_PER_FEED]
    return items


# -------------------------------------------------------------------------------------------- one radar run

class _Job(NamedTuple):
    """One feed to read in a radar run."""
    source: str                       # label of its items, and of the source in the log and in ``errors``
    url: str
    group: str                        # 'general', 'held' or 'yahoo': the share of the stored list its items compete for
    symbols: list[str]                # stamped on every item the feed yields
    keep: int | None = None           # keep only the newest ``keep`` items of the feed
    feed_symbol: str | None = None    # the symbol whose own feed this is (Yahoo): kept on its items, for diagnostics

    @property
    def detail(self) -> str:
        """The symbol this job is about ('' for a general feed): how a skipped-sources message names it."""
        return self.feed_symbol or (self.symbols[0] if self.symbols else "")


def _short_error(exc: BaseException) -> str:
    """'ExceptionType: message' on one line, the message cut to ``ERROR_TEXT_MAX`` characters."""
    message = " ".join(str(exc).split())
    if len(message) > ERROR_TEXT_MAX:
        message = message[: ERROR_TEXT_MAX - 1].rstrip() + "…"
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _names_of(jobs: list[_Job]) -> str:
    """'BCE, Google News (NVDA), Yahoo Finance (AAPL, MSFT)': the sources of ``jobs``, cut to 200 characters."""
    symbols_by_source: dict[str, list[str]] = {}
    for job in jobs:
        symbols = symbols_by_source.setdefault(job.source, [])
        if job.detail:
            symbols.append(job.detail)
    text = ", ".join(f"{source} ({', '.join(symbols)})" if symbols else source
                     for source, symbols in symbols_by_source.items())
    return _cap(text, 200)


def _warn_if_slow(job: _Job, began: float) -> None:
    """A source that took longer than the network timeout has a slow host, however its fetch ended."""
    took = time.monotonic() - began
    if took > TIMEOUT_S:
        log.warning("news source %s (%s) took %.0f s, longer than the %d s timeout",
                    job.source, job.url, took, TIMEOUT_S)


def collect(watch_symbols: list[str], rotation_slot: int, names: dict[str, str], held: list[str],
            fetch: Callable[[str], bytes] = http_get, now: datetime | str | None = None,
            errors: list | None = None, budget_s: float = 90.0, classes: dict[str, str] | None = None) -> list[dict]:
    """Every news item a radar run reads, newest first. Sources are fetched one after the other, the most important
    first; a source that fails is logged as a warning and skipped, so this never raises because of a feed.

    * all the ``GENERAL_FEEDS`` (group 'general');
    * Google News for each held symbol (group 'held'): searched as '<company name> <word>', where the word follows
      the class of the instrument in ``classes`` (a symbol -> class dict such as the universe's: stocks and ETFs
      'stock', crypto and commodities 'price', forex 'exchange rate', indices 'index'; 'stock' when the class is
      unknown), and the company name comes from ``names`` (the symbol itself when it is unknown). Only the newest
      ``GOOGLE_PER_SYMBOL`` items are kept, and they carry ``symbols=[symbol]``;
    * the Yahoo feed of each watch symbol whose index in ``watch_symbols`` is ``rotation_slot`` modulo 4 (group
      'yahoo'; the radar runs every 15 minutes, so every symbol is refreshed hourly). A Yahoo feed lists many stories
      that have nothing to do with its symbol, so its items get ``symbols=[]`` and the symbol only as ``feed_symbol``,
      for diagnostics: linking symbols to a story is the categoriser's job, from its title.

    Every item also carries its ``group``, which ``merge`` uses to share the stored list fairly.

    ``errors`` (optional) is appended to, once for each source that failed, with
    ``{"source": <label>, "url": <url>, "error": "<ExceptionType: short message>"}``.

    ``budget_s`` bounds the time of the whole run: once more than that has passed, the sources not yet started are
    skipped, one warning is logged and one entry (``{"source": "budget", "url": "", "error": "BudgetExceeded: ...
    skipped N of M sources: <their names>"}``) is appended to ``errors``. What was fetched before is still returned.
    A source that takes longer than ``TIMEOUT_S`` is logged as slow.
    """
    fetched_at = _as_utc(now)
    slot = rotation_slot % ROTATION_SLOTS
    classes = classes or {}
    jobs = [_Job(name, url, "general", []) for name, url in GENERAL_FEEDS.items()]
    jobs += [_Job("Google News", google_feed(f"{names.get(sym) or sym} {_QUERY_WORD.get(classes.get(sym), 'stock')}"),
                  "held", [sym], GOOGLE_PER_SYMBOL) for sym in held]
    jobs += [_Job("Yahoo Finance", yahoo_feed(sym), "yahoo", [], feed_symbol=sym)
             for index, sym in enumerate(watch_symbols) if index % ROTATION_SLOTS == slot]
    started = time.monotonic()
    items: list[dict] = []
    for position, job in enumerate(jobs):
        if time.monotonic() - started > budget_s:
            skipped = jobs[position:]
            who = _names_of(skipped)
            log.warning("news time budget of %g s used up after %d of %d sources: skipping the remaining %d (%s)",
                        budget_s, position, len(jobs), len(skipped), who)
            if errors is not None:
                detail = f"{budget_s:g} s used up, skipped {len(skipped)} of {len(jobs)} sources: {who}"
                errors.append({"source": "budget", "url": "", "error": f"BudgetExceeded: {detail}"})
            break
        began = time.monotonic()
        try:
            found = fetch_feed(job.url, job.source, fetch=fetch, now=fetched_at)
        except Exception as exc:                         # a live job outlives whatever one source does
            log.warning("news source %s failed (%s): %s: %s", job.source, job.url, type(exc).__name__, exc)
            if errors is not None:
                errors.append({"source": job.source, "url": job.url, "error": _short_error(exc)})
            _warn_if_slow(job, began)
            continue
        _warn_if_slow(job, began)
        if job.keep is not None:
            found = sorted(found, key=lambda item: item["t"], reverse=True)[: job.keep]
        for item in found:
            item["symbols"] = list(job.symbols)
            item["group"] = job.group
            if job.feed_symbol:
                item["feed_symbol"] = job.feed_symbol
        items += found
    items.sort(key=lambda item: item["t"], reverse=True)
    return items


# --------------------------------------------------------------------------------------- the stored list

def _parse_t(value) -> datetime | None:
    """A stored item's ``t`` as an aware datetime; None when it is missing or unreadable."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _norm_title(title: str) -> str:
    """What makes two copies of a headline the same story: casefolded letters, digits and single spaces only, and no
    more than the first ``TITLE_KEY_CHARS`` of them (one feed often adds a tail to a long headline, or cuts it)."""
    kept = "".join(ch for ch in title.casefold() if ch.isalnum() or ch.isspace())
    return " ".join(kept.split())[:TITLE_KEY_CHARS].rstrip()


def _group_of(item: dict) -> str:
    """The group an item competes in for room in the stored list; an item without a known group counts as general."""
    group = item.get("group")
    return group if group in GROUP_QUOTAS else "general"


def _within_quotas(fresh: list[tuple[datetime, dict]], max_items: int) -> list[tuple[datetime, dict]]:
    """``fresh`` (newest first) cut to ``max_items``, each group first getting its quota of its own newest items and
    the room a group does not use going to the newest of what is left, whatever its group. Order is kept."""
    if len(fresh) <= max_items:
        return fresh
    total = sum(GROUP_QUOTAS.values())
    room = {group: max_items * quota // total for group, quota in GROUP_QUOTAS.items()}
    chosen: set[int] = set()
    for index, (_, twin) in enumerate(fresh):
        group = _group_of(twin)
        if room[group] > 0:
            room[group] -= 1
            chosen.add(index)
    for index in range(len(fresh)):
        if len(chosen) >= max_items:
            break
        chosen.add(index)
    return [fresh[index] for index in sorted(chosen)]


def merge(old: list[dict], new: list[dict], keep_days: int = 7, max_items: int = 200,
          now: datetime | str | None = None) -> list[dict]:
    """The stored list ``old`` plus the fresh items ``new``, deduplicated, trimmed and newest first.

    * An item is a duplicate of one already kept when it has the same ``id`` or the same normalised title (casefolded,
      only letters, digits and spaces; for a long headline only its first ``TITLE_KEY_CHARS`` of them): that catches
      one story arriving from two feeds. Of a group of duplicates the earliest-published copy is kept (the stored one
      on a tie), the ``symbols`` of all of them are united, in the order first seen, and the item counts toward the
      most protected of their groups (held, then general, then yahoo).
    * Dedupe comes before ageing, so a story is as old as its earliest copy: a dateless feed that keeps listing an
      item (its time is the fetch time) cannot keep it alive past ``keep_days``.
    * Items older than ``keep_days`` before ``now`` (default: the current UTC time) are dropped, the rest ordered
      newest first and cut to ``max_items``. When that cuts, the items' ``group`` (set by ``collect``) shares the room
      out as ``GROUP_QUOTAS`` says (90 general, 60 held, 50 yahoo of 200), so that a flood from one group cannot push
      the others out within hours; room a group leaves unused goes to the newest items of the others.

    Pure: the inputs are not changed and the result shares no objects with them. An item whose ``t`` cannot be read
    is skipped with a warning.
    """
    cutoff = _as_utc(now) - timedelta(days=keep_days)
    dated: list[tuple[datetime, dict]] = []
    for item in [*old, *new]:                       # stored copies first, so that they win a tie in time
        moment = _parse_t(item.get("t"))
        if moment is None:
            log.warning("dropping a news item without a readable time: id=%r", item.get("id"))
            continue
        dated.append((moment, item))
    dated.sort(key=lambda pair: pair[0])            # earliest-published first; the sort is stable

    kept: list[tuple[datetime, dict]] = []
    by_id: dict[str, dict] = {}
    by_title: dict[str, dict] = {}
    for moment, item in dated:
        title_key = _norm_title(item.get("title") or "")
        twin = by_id.get(item.get("id"))
        if twin is None and title_key:
            twin = by_title.get(title_key)
        if twin is None:
            twin = copy.deepcopy(item)
            twin["symbols"] = list(dict.fromkeys(twin.get("symbols") or []))
            kept.append((moment, twin))
        else:
            for sym in item.get("symbols") or []:
                if sym not in twin["symbols"]:
                    twin["symbols"].append(sym)
            if _GROUP_RANK[_group_of(item)] < _GROUP_RANK[_group_of(twin)]:
                twin["group"] = _group_of(item)
        if item.get("id"):
            by_id.setdefault(item["id"], twin)
        if title_key:
            by_title.setdefault(title_key, twin)

    fresh = [pair for pair in kept if pair[0] >= cutoff]
    fresh.sort(key=lambda pair: pair[0], reverse=True)
    return [twin for _, twin in _within_quotas(fresh, max_items)]
