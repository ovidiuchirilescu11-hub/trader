"""Offline tests for trader.data.news. Nothing here touches the network: every fetch is a fake."""
from __future__ import annotations

import copy
import gzip
import hashlib
import http.client
import inspect
import io
import logging
import re
import threading
import time
import types
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import NamedTuple

import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3.response import HTTPResponse

from trader.data import news

# feedparser keeps a deprecated key alias alive (entry["updated_parsed"] falls back to published_parsed and
# warns). Turn every warning into an error here, however pytest is invoked, so that trap cannot come back.
pytestmark = pytest.mark.filterwarnings("error")

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 7, 14, 30, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-12-07T14:30:00Z"
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
EMPTY_RSS = b'<?xml version="1.0"?><rss version="2.0"><channel><title>empty</title></channel></rss>'
ITEM_KEYS = {"id", "t", "title", "source", "link", "lang", "symbols"}


# ---------------------------------------------------------------------------------------------- helpers

def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def sha12(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


class FakeFetch:
    """Stands in for http_get: serves canned bytes per URL, records every URL asked for, raises on demand."""

    def __init__(self, routes: dict[str, bytes] | None = None, *, default: bytes = EMPTY_RSS,
                 failures: dict[str, Exception] | None = None):
        self.routes = dict(routes or {})
        self.default = default
        self.failures = dict(failures or {})
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if url in self.failures:
            raise self.failures[url]
        return self.routes.get(url, self.default)


def rss(*items: str) -> bytes:
    """A small RSS 2.0 document around the given <item> snippets."""
    body = "".join(items)
    head = '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>t</title>'
    return f"{head}{body}</channel></rss>".encode()


def rss_item(title: str = "Some headline", link: str | None = "https://news.example.test/a", pub: str | None = None,
             extra: str = "") -> str:
    parts = [f"<title>{title}</title>"]
    if link is not None:
        parts.append(f"<link>{link}</link>")
    if pub is not None:
        parts.append(f"<pubDate>{pub}</pubDate>")
    return "<item>" + "".join(parts) + extra + "</item>"


def story(title: str, t: str, *, link: str | None = None, id: str | None = None, symbols=(), source: str = "CNBC",
          lang: str = "en") -> dict:
    """A news item as fetch_feed produces it, for the merge tests."""
    link = link if link is not None else f"https://news.example.test/{sha12(title)}"
    return {"id": id or sha12(link), "t": t, "title": title, "source": source, "link": link, "lang": lang,
            "symbols": list(symbols)}


# ---------------------------------------------------------------------------------- feed registry + URLs

def test_general_feeds_are_the_agreed_sources():
    assert news.GENERAL_FEEDS == {
        "CNBC": "https://www.cnbc.com/id/10000664/device/rss/rss.html",
        "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "Investing.com": "https://www.investing.com/rss/news.rss",
        "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
        "BCE": "https://www.ecb.europa.eu/rss/press.html",
        "Cointelegraph": "https://cointelegraph.com/rss",
        "Ziarul Financiar": "https://www.zf.ro/rss",
    }


def test_yahoo_feed_url():
    assert news.yahoo_feed("AAPL") == "https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL&region=US&lang=en-US"


@pytest.mark.parametrize("symbol, encoded", [
    ("^GSPC", "%5EGSPC"), ("GC=F", "GC%3DF"), ("EURUSD=X", "EURUSD%3DX"),
    ("BTC-USD", "BTC-USD"), ("SAP.DE", "SAP.DE"),
])
def test_yahoo_feed_percent_encodes_symbols_for_the_query_string(symbol, encoded):
    assert news.yahoo_feed(symbol) == f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={encoded}&region=US&lang=en-US"


def test_google_feed_url_quotes_the_query():
    assert news.google_feed("Apple stock") == \
        "https://news.google.com/rss/search?q=Apple%20stock&hl=en-US&gl=US&ceid=US:en"
    assert news.google_feed("Johnson & Johnson stock") == \
        "https://news.google.com/rss/search?q=Johnson%20%26%20Johnson%20stock&hl=en-US&gl=US&ceid=US:en"


# ----------------------------------------------------------------------------------------------- http_get

HTTP_URL = "https://feed.example.test/rss"
NEWS_URL = "https://feed.example.test/news/rss"        # a URL with a directory, for the relative-Location tests
MIB = 1024 * 1024


class FakeRaw:
    """The urllib3 side of a streamed response. read1() hands out the planned chunks, then b'' at the end; stream()
    (what requests swallows a body with) does too. Every read is written down in `reads`."""

    def __init__(self, chunks=(b"<rss/>",), clock=None, tick=0.0):
        self.chunks = list(chunks)
        self.reads: list[tuple] = []                  # (method, amt, decode_content) of every read
        self.clock, self.tick = clock, tick           # every read takes `tick` seconds of the fake clock
        self.closed = False

    def _next(self, method, amt, decode_content):
        self.reads.append((method, amt, decode_content))
        if self.clock is not None:
            self.clock.now += self.tick
        return self.chunks.pop(0) if self.chunks else b""

    def read1(self, amt=-1, decode_content=None):
        return self._next("read1", amt, decode_content)

    def stream(self, amt=2 ** 16, decode_content=None):
        while chunk := self._next("stream", amt, decode_content):
            yield chunk

    def close(self):
        self.closed = True

    def release_conn(self):
        pass


def real_raw(body: bytes, gzipped: bool = False) -> HTTPResponse:
    """A genuine urllib3 response over an in-memory body: no network, real decompression."""
    headers = {"Content-Encoding": "gzip"} if gzipped else {}
    return HTTPResponse(body=io.BytesIO(body), headers=headers, status=200, preload_content=False)


def streamed(status: int = 200, chunks=(b"<rss/>",), headers=None, raw=None) -> requests.Response:
    """A requests.Response as stream=True leaves it: status and headers read, the body still on the wire (`raw`)."""
    resp = requests.Response()
    resp.status_code = status
    resp.headers.update(headers or {})
    resp.raw = raw if raw is not None else FakeRaw(chunks)
    return resp


def redirect(status: int = 301, location: str = "/moved", chunks=(b"moved",), headers=None) -> requests.Response:
    """A streamed redirect answer: its body is a few bytes of 'moved' text unless `chunks` says otherwise."""
    return streamed(status, chunks, {"Location": location, **(headers or {})})


class Sent(NamedTuple):
    request: requests.PreparedRequest    # what went out
    kwargs: dict                         # how: stream, timeout, verify, ...
    adapter: HTTPAdapter                 # the transport of the Session that sent it
    closed_before: list[bool]            # for each answer given earlier: was it closed when this request went out?


class Wire:
    """The network of these tests. It stands in for HTTPAdapter.send, the one place where requests would open a socket,
    so the real Session, with its redirect, cookie and proxy code, runs and only the bytes are canned.

    `script` holds the answers to the next requests, in order; `response` answers every request after that. `error` is
    raised instead of answering. A request takes `tick` seconds of `clock` (a FakeClock), when there is one.
    `before_answer` is a function the transport runs before it answers: it can block, like a server that is still
    sending its headers. http_get works in a thread of its own: `workers` are the threads that reached the transport,
    and `release` is set when the test is over, to let go of whatever held them up."""

    def __init__(self):
        self.response = streamed()
        self.script: list[requests.Response] = []
        self.error: Exception | None = None
        self.clock, self.tick = None, 0.0
        self.before_answer: Callable[[], object] | None = None
        self.release = threading.Event()
        self.sent: list[Sent] = []
        self.served: list[requests.Response] = []
        self.closed_adapters: list[HTTPAdapter] = []
        self.workers: set[threading.Thread] = set()

    @property
    def urls(self) -> list[str]:
        return [sent.request.url for sent in self.sent]

    def serve(self, adapter, request, kwargs) -> requests.Response:
        self.workers.add(threading.current_thread())
        self.sent.append(Sent(request, kwargs, adapter, [answer.raw.closed for answer in self.served]))
        if self.clock is not None:
            self.clock.now += self.tick
        if self.before_answer is not None:
            self.before_answer()
        if self.error is not None:
            raise self.error
        answer = self.script.pop(0) if self.script else self.response
        answer.url, answer.request = request.url, request
        self.served.append(answer)
        return answer


@pytest.fixture
def wire(monkeypatch) -> Iterator[Wire]:
    """The Wire, plugged in. Sessions ignore the environment (proxy and CA-bundle variables, .netrc, the system proxy),
    so that nothing outside the test can change what they do."""
    wire = Wire()
    session_init, adapter_close = requests.Session.__init__, HTTPAdapter.close

    def init(session, *args, **kwargs):
        session_init(session, *args, **kwargs)
        session.trust_env = False

    def close(adapter):
        wire.closed_adapters.append(adapter)
        adapter_close(adapter)

    monkeypatch.setattr(requests.Session, "__init__", init)
    monkeypatch.setattr(HTTPAdapter, "send", lambda adapter, request, **kwargs: wire.serve(adapter, request, kwargs))
    monkeypatch.setattr(HTTPAdapter, "close", close)
    yield wire
    wire.release.set()                                    # a download the watchdog gave up on is let go of ...
    for worker in wire.workers - {threading.current_thread()}:
        worker.join(5)                                    # ... and is over before the transport is taken away again


class Trickle:
    """Bytes that arrive a few at a time and never end: `head`, then `filler` over and over, one short wait per read,
    until `stop` is set or `lifetime` seconds are over (so that a test that fails cannot hang for good)."""

    def __init__(self, head: bytes, filler: bytes, stop: threading.Event, lifetime: float = 6.0):
        self.head, self.filler, self.stop = bytearray(head), filler, stop
        self.until = time.monotonic() + lifetime
        self.closed = False

    def read1(self, amt: int = -1) -> bytes:
        if self.head:
            chunk = bytes(self.head)
            self.head.clear()
            return chunk
        if self.stop.wait(0.02) or time.monotonic() > self.until:
            return b""
        return self.filler

    read = read1

    def close(self):
        self.closed = True


class TrickleSocket:
    """What http.client reads a response from, over a Trickle."""

    def __init__(self, trickle: Trickle):
        self.trickle = trickle

    def makefile(self, mode="rb", buffering=None):
        trickle = self.trickle

        class Raw(io.RawIOBase):
            def readable(self):
                return True

            def readinto(self, buffer):
                data = trickle.read1(len(buffer))
                buffer[: len(data)] = data
                return len(data)

        return io.BufferedReader(Raw())


@pytest.mark.parametrize("status", [200, 202, 204])
def test_http_get_returns_the_body_as_bytes(wire, status):
    wire.response = streamed(status, chunks=(b"<rss>", b"ok</rss>"))
    body = news.http_get(HTTP_URL)
    assert body == b"<rss>ok</rss>" and type(body) is bytes
    assert wire.urls == [HTTP_URL]


def test_http_get_streams_the_body_in_64_kib_reads_that_decode_it(wire):
    wire.response = streamed(chunks=(b"a", b"b", b"c"))
    news.http_get(HTTP_URL)
    assert wire.sent[0].kwargs["stream"] is True
    assert wire.response.raw.reads == [("read1", 64 * 1024, True)] * 4      # three chunks, then the read that ends it


def test_http_get_presents_a_desktop_chrome_user_agent_and_times_out_after_15_seconds(wire):
    news.http_get(HTTP_URL)
    (sent,) = wire.sent
    assert re.fullmatch(r"Mozilla/5\.0 \(Windows NT 10\.0; Win64; x64\) AppleWebKit/537\.36 \(KHTML, like Gecko\) "
                        r"Chrome/\d+\.\d+\.\d+\.\d+ Safari/537\.36", sent.request.headers["User-Agent"])
    assert sent.kwargs["timeout"] == 15


def test_http_get_never_weakens_certificate_verification(wire):
    news.http_get(HTTP_URL)
    assert wire.sent[0].kwargs["verify"] is True      # what reaches the transport: never False, never a custom bundle


@pytest.mark.parametrize("status, message", [
    (300, "unexpected HTTP status 300"), (304, "unexpected HTTP status 304"),
    (400, "400 Client Error"), (403, "403 Client Error"), (404, "404 Client Error"), (429, "429 Client Error"),
    (500, "500 Server Error"), (503, "503 Server Error"),
])
def test_http_get_raises_for_non_2xx_responses_without_downloading_them(wire, status, message):
    wire.response = streamed(status, chunks=(b"nope",))
    with pytest.raises(requests.HTTPError, match=message):
        news.http_get(HTTP_URL)
    assert wire.response.raw.reads == []


def test_http_get_lets_network_errors_through(wire):
    wire.error = requests.exceptions.SSLError("certificate verify failed")
    with pytest.raises(requests.exceptions.SSLError):
        news.http_get(HTTP_URL)


def test_http_get_uses_a_new_session_for_each_call_and_one_for_all_the_hops_of_a_call(wire):
    wire.script = [redirect()]
    news.http_get(HTTP_URL)                           # two requests: the redirect, then the answer
    news.http_get(HTTP_URL)                           # one more, from a call of its own
    hop_one, hop_two, other_call = (sent.adapter for sent in wire.sent)
    assert hop_one is hop_two and hop_one is not other_call


# ------------------------------------------------------------------------------------ http_get: redirects

@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_http_get_follows_a_redirect_to_another_https_address(wire, status):
    wire.script = [redirect(status, "https://other.example.test/feed")]
    wire.response = streamed(chunks=(b"<rss>", b"moved</rss>"))
    assert news.http_get(HTTP_URL) == b"<rss>moved</rss>"
    assert wire.urls == [HTTP_URL, "https://other.example.test/feed"]


@pytest.mark.parametrize("location, expected", [
    ("/other/feed.xml", "https://feed.example.test/other/feed.xml"),            # from the root of the same host
    ("feed2.xml", "https://feed.example.test/news/feed2.xml"),                  # beside the page that redirected
    ("../index.xml", "https://feed.example.test/index.xml"),                    # one directory up
    ("?page=2", "https://feed.example.test/news/rss?page=2"),                   # the same page, another query
    ("//cdn.example.test/rss", "https://cdn.example.test/rss"),                 # no scheme: the scheme of the page
])
def test_http_get_resolves_a_relative_location_against_the_url_that_redirected(wire, location, expected):
    wire.script = [redirect(302, location)]
    assert news.http_get(NEWS_URL) == b"<rss/>"
    assert wire.urls == [NEWS_URL, expected]


def test_http_get_resolves_each_hop_against_the_page_before_it_not_the_first_url(wire):
    wire.script = [redirect(301, "/moved/a/rss"), redirect(302, "b/rss")]
    news.http_get(NEWS_URL)
    assert wire.urls == [NEWS_URL, "https://feed.example.test/moved/a/rss", "https://feed.example.test/moved/a/b/rss"]


@pytest.mark.parametrize("status, target", [
    (301, "http://feed.example.test/rss"),
    (302, "HTTP://feed.example.test/rss"),
    (303, "ftp://feed.example.test/rss"),
    (307, "file:///data/rss.xml"),
    (308, "javascript:alert(1)"),
])
def test_http_get_refuses_a_redirect_away_from_https_before_sending_anything_to_it(wire, status, target):
    wire.script = [redirect(status, target)]
    with pytest.raises(ValueError, match="https"):
        news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL]                    # the redirect itself went out; its target never did


@pytest.mark.parametrize("url", [
    "http://feed.example.test/rss", "ftp://feed.example.test/rss", "feed.example.test/rss",
])
def test_http_get_asks_only_for_https_addresses_and_sends_nothing_otherwise(wire, url):
    with pytest.raises(ValueError, match="https"):
        news.http_get(url)
    assert wire.sent == []


def test_http_get_never_reads_the_body_of_a_redirect_and_lets_it_go_before_the_next_request(wire):
    huge = redirect(301, "/moved", chunks=[b"x" * MIB] * 6, headers={"Content-Length": str(6 * MIB)})   # 6 MiB > cap
    wire.script = [huge]
    assert news.http_get(HTTP_URL) == b"<rss/>"
    assert huge.raw.reads == []                       # not one byte of it was taken
    assert wire.sent[1].closed_before == [True]       # and it was closed by the time the second request went out


def test_http_get_follows_up_to_3_redirects(wire):
    wire.script = [redirect(301, "/1"), redirect(302, "/2"), redirect(307, "/3")]
    assert news.http_get(HTTP_URL) == b"<rss/>"
    assert wire.urls == [HTTP_URL] + [f"https://feed.example.test/{n}" for n in (1, 2, 3)]


def test_http_get_refuses_a_4th_redirect_without_following_or_reading_it(wire):
    redirects = [redirect(301, f"/{n}") for n in (1, 2, 3, 4)]
    wire.script = list(redirects)
    with pytest.raises(requests.TooManyRedirects, match="3"):
        news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL] + [f"https://feed.example.test/{n}" for n in (1, 2, 3)]      # never '/4'
    assert [answer.raw.reads for answer in redirects] == [[]] * 4                               # nor was any body read
    assert all(answer.raw.closed for answer in redirects)


def test_http_get_gives_up_on_a_redirect_loop_after_3_hops(wire):
    wire.response = redirect(302, "/rss")             # every answer sends the client back to the same address
    with pytest.raises(requests.TooManyRedirects):
        news.http_get(HTTP_URL)
    assert len(wire.sent) == 4


@pytest.mark.parametrize("headers", [{}, {"Location": ""}])
def test_http_get_does_not_follow_a_redirect_that_gives_no_address(wire, headers):
    wire.response = streamed(301, headers=headers)
    with pytest.raises(requests.HTTPError, match="301"):
        news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL] and wire.response.raw.reads == []


@pytest.mark.parametrize("status", [300, 304])
def test_http_get_follows_only_the_statuses_that_are_redirects(wire, status):
    wire.response = streamed(status, headers={"Location": "/elsewhere"})
    with pytest.raises(requests.HTTPError, match=str(status)):
        news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL]


def test_http_get_keeps_one_20_second_clock_for_all_its_hops(wire, clock):
    wire.clock, wire.tick = clock, 8                  # every request takes 8 s
    wire.response = redirect(302, "/again")           # and every answer is one more redirect
    with pytest.raises(requests.Timeout, match="20"):
        news.http_get(HTTP_URL)
    assert len(wire.sent) == 3                        # asked at 0 s, 8 s and 16 s; at 24 s the time was up
    assert [sent.kwargs["timeout"] for sent in wire.sent] == [15, 12, 4]      # no wait may outlast what is left


def test_http_get_sends_no_request_once_no_time_is_left(wire, clock):
    wire.clock, wire.tick = clock, 10
    wire.response = redirect(302, "/again")
    with pytest.raises(requests.Timeout, match="20"):
        news.http_get(HTTP_URL)
    assert [sent.kwargs["timeout"] for sent in wire.sent] == [15, 10]         # a third would start at 20 s: 0 s left


@pytest.mark.parametrize("location", [
    "/caf" + chr(0xC3) + chr(0xA9),       # the UTF-8 bytes of 'é' read as latin-1 text, how http.client hands them over
    "/caf" + chr(0xE9),                   # a latin-1 'é': no UTF-8, so it stays what it is
])
def test_http_get_reads_a_non_ascii_location_as_utf8_when_it_is_utf8(wire, location):
    wire.script = [redirect(301, location)]
    news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL, "https://feed.example.test/caf%C3%A9"]


def test_http_get_keeps_a_location_that_latin_1_cannot_hold_as_it_is(wire):
    wire.script = [redirect(301, "/" + chr(0x4E2D))]
    news.http_get(HTTP_URL)
    assert wire.urls == [HTTP_URL, "https://feed.example.test/%E4%B8%AD"]


def test_http_get_applies_its_size_cap_to_the_answer_it_ends_on(wire):
    final = streamed(headers={"Content-Length": str(4 * MIB + 1)})
    wire.script = [redirect(301, "/moved"), final]
    with pytest.raises(ValueError, match="cap"):
        news.http_get(HTTP_URL)
    assert final.raw.reads == []


# ------------------------------------------------------------------------------------ http_get: the hard clock

GZIP_COMMENT_WITHOUT_END = b"\x1f\x8b\x08\x10" + bytes(4) + b"\x00\xff"      # a gzip header whose comment never ends


def took_to_give_up() -> float:
    """Seconds http_get takes to give up on HTTP_URL with the Timeout of its watchdog."""
    began = time.monotonic()
    with pytest.raises(requests.Timeout, match=f"no complete answer within {news.TOTAL_S} s"):
        news.http_get(HTTP_URL)
    return time.monotonic() - began


def test_http_get_gives_up_on_headers_that_never_finish_arriving(wire, monkeypatch):
    monkeypatch.setattr(news, "TOTAL_S", 0.5)
    headers = Trickle(b"HTTP/1.0 200 OK\r\nX-Pad: ", b"a", wire.release)      # a header line that grows a byte at a time

    def read_the_headers():
        response = http.client.HTTPResponse(TrickleSocket(headers))
        try:
            response.begin()                                                  # what urllib3 does: blocks, no line end
        finally:
            response.close()

    wire.before_answer = read_the_headers
    assert news.TOTAL_S + 0.9 <= took_to_give_up() < news.TOTAL_S + 2.5       # at TOTAL_S + 1: no check inside can help


def test_http_get_gives_up_on_a_body_whose_decoder_never_produces_output(wire, monkeypatch):
    monkeypatch.setattr(news, "TOTAL_S", 0.5)
    body = Trickle(GZIP_COMMENT_WITHOUT_END, b"c", wire.release)              # read1 keeps reading: nothing to decode yet
    wire.response = streamed(raw=HTTPResponse(body=body, headers={"Content-Encoding": "gzip"}, status=200,
                                              preload_content=False))
    assert news.TOTAL_S + 0.9 <= took_to_give_up() < news.TOTAL_S + 2.5


def test_http_get_downloads_in_a_daemon_thread_so_that_a_hung_one_cannot_keep_the_program_alive(wire):
    news.http_get(HTTP_URL)
    (worker,) = wire.workers
    assert worker is not threading.main_thread() and worker.daemon


def test_http_get_passes_on_whatever_the_download_raises_even_when_it_is_no_plain_exception(wire):
    class Abort(BaseException):
        pass

    wire.error = Abort("stop")
    with pytest.raises(Abort):
        news.http_get(HTTP_URL)


# ---------------------------------------------------------------------------------------- http_get: the body

def test_http_get_refuses_a_declared_length_above_4_mib_without_reading_the_body(wire):
    wire.response = streamed(headers={"Content-Length": str(4 * MIB + 1)})
    with pytest.raises(ValueError, match="cap"):
        news.http_get(HTTP_URL)
    assert wire.response.raw.reads == []


def test_http_get_accepts_a_declared_length_of_exactly_4_mib(wire):
    wire.response = streamed(headers={"Content-Length": str(4 * MIB)}, chunks=(b"<rss/>",))
    assert news.http_get(HTTP_URL) == b"<rss/>"


def test_http_get_does_not_trust_an_unreadable_declared_length_but_still_caps_the_body(wire):
    wire.response = streamed(headers={"Content-Length": "lots"}, chunks=[b"x" * MIB] * 8)
    with pytest.raises(ValueError, match="cap"):
        news.http_get(HTTP_URL)


def test_http_get_stops_reading_once_the_body_passes_4_mib(wire):
    wire.response = streamed(chunks=[b"x" * MIB] * 8)
    with pytest.raises(ValueError, match="cap"):
        news.http_get(HTTP_URL)
    assert len(wire.response.raw.reads) == 5                       # the 5th MiB crossed the line; no 6th was asked for


def test_http_get_takes_a_body_of_exactly_4_mib(wire):
    wire.response = streamed(chunks=[b"x" * MIB] * 4)
    assert len(news.http_get(HTTP_URL)) == 4 * MIB


def test_http_get_gives_up_on_a_response_that_takes_longer_than_20_seconds(wire, clock):
    raw = FakeRaw([b"x"] * 50, clock=clock, tick=10)               # a trickle: one byte per 10 s
    wire.response = streamed(raw=raw)
    with pytest.raises(requests.Timeout, match="response took over 20 s"):
        news.http_get(HTTP_URL)
    assert len(raw.reads) == 3                                     # 10 s, 20 s (not over yet), 30 s (over)


def test_http_get_accepts_a_body_that_arrives_within_20_seconds(wire, clock):
    wire.response = streamed(raw=FakeRaw([b"a", b"b"], clock=clock, tick=10))
    assert news.http_get(HTTP_URL) == b"ab"


def test_http_get_closes_the_connection_and_the_session_whether_or_not_the_body_was_taken(wire):
    news.http_get(HTTP_URL)
    assert wire.response.raw.closed
    wire.response = streamed(chunks=[b"x" * MIB] * 8)
    with pytest.raises(ValueError):
        news.http_get(HTTP_URL)
    assert wire.response.raw.closed
    assert {id(sent.adapter) for sent in wire.sent} <= {id(adapter) for adapter in wire.closed_adapters}


def test_http_get_decodes_a_gzip_body(wire):
    feed = b"<rss><channel><title>t</title></channel></rss>" * 500
    wire.response = streamed(raw=real_raw(gzip.compress(feed), gzipped=True))
    assert news.http_get(HTTP_URL) == feed


def test_http_get_stops_a_gzip_bomb_long_before_it_is_unpacked(wire):
    bomb = gzip.compress(b" " * (30 * MIB), compresslevel=9)       # a few dozen KB on the wire, 30 MiB unpacked
    assert len(bomb) < 100_000
    wire.response = streamed(raw=real_raw(bomb, gzipped=True), headers={"Content-Length": str(len(bomb))})
    with pytest.raises(ValueError, match="cap"):
        news.http_get(HTTP_URL)


# ------------------------------------------------------------------------- fetch_feed: the real fixtures

CNBC_URL = news.GENERAL_FEEDS["CNBC"]
YAHOO_AAPL_URL = news.yahoo_feed("AAPL")

# sha1(link)[:12], computed independently of the implementation
CNBC_IDS = ["1e6468f138e9", "4ddbfadb7070", "f3f9d5218a0d", "76d66f53d630", "c77d11938809"]
CNBC_TIMES = ["2026-12-07T00:52:54Z", "2026-12-05T16:58:33Z", "2026-12-04T22:49:18Z",
              "2026-12-04T05:17:33Z", "2026-12-04T02:13:48Z"]
CNBC_TITLES = [
    "China’s $3 trillion succession-planning test for Beijing’s ‘common prosperity’",
    "Trump just signed a law to speed up energy projects. What it means for consumers and businesses",
    "Odds that Jensen Huang departs Nvidia again rise after congressional testimony",
    "Top Chinese golf courses shut abruptly in 'biggest scale' crackdown",
    "Robot startup Foundation CEO fires co-founder Mike LeBlanc after dispute over $4.6M loan",
]
YAHOO_IDS = ["8c3da478b1a5", "5535946d95cf", "fa92cb7a0a16", "54cd17da702a", "e4e166f66fe4"]
YAHOO_TIMES = ["2026-12-07T12:22:50Z", "2026-12-07T11:00:00Z", "2026-12-07T10:47:01Z",
               "2026-12-07T07:20:00Z", "2026-12-06T19:18:19Z"]


def cnbc_items() -> list[dict]:
    return news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: fixture("rss_cnbc.xml")}), now=NOW)


def yahoo_items() -> list[dict]:
    fetch = FakeFetch({YAHOO_AAPL_URL: fixture("rss_yahoo_aapl.xml")})
    return news.fetch_feed(YAHOO_AAPL_URL, "Yahoo Finance", fetch=fetch, now=NOW)


def test_cnbc_fixture_parses_into_five_complete_items():
    items = cnbc_items()
    assert len(items) == 5
    assert all(set(it) == ITEM_KEYS for it in items)
    assert [it["title"] for it in items] == CNBC_TITLES
    assert all(it["source"] == "CNBC" and it["lang"] == "en" and it["symbols"] == [] for it in items)
    assert items[0]["link"] == "https://www.cnbc.com/2026/12/07/china-wealth-succession-common-prosperity.html"


def test_cnbc_times_are_iso_utc():
    items = cnbc_items()
    assert all(ISO_UTC.match(it["t"]) for it in items)
    assert [it["t"] for it in items] == CNBC_TIMES


def test_cnbc_ids_are_the_sha1_of_the_link_and_stable():
    items = cnbc_items()
    assert [it["id"] for it in items] == CNBC_IDS
    assert all(it["id"] == sha12(it["link"]) for it in items)
    assert [it["id"] for it in cnbc_items()] == CNBC_IDS                      # parsing again gives the same ids


def test_yahoo_fixture_parses_into_five_complete_items():
    items = yahoo_items()
    assert len(items) == 5
    assert all(set(it) == ITEM_KEYS for it in items)
    assert [it["id"] for it in items] == YAHOO_IDS
    assert all(it["id"] == sha12(it["link"]) for it in items)
    assert items[0]["title"] == "Is Apple the new Coca-Cola? Wall Street analyst gives tech stock a surprising new label."
    assert items[4]["link"].startswith("https://www.fool.com/")             # a Yahoo feed also points off-site
    assert all(it["source"] == "Yahoo Finance" and it["lang"] == "en" and it["symbols"] == [] for it in items)


def test_yahoo_times_are_iso_utc():
    items = yahoo_items()
    assert all(ISO_UTC.match(it["t"]) for it in items)
    assert [it["t"] for it in items] == YAHOO_TIMES


# ----------------------------------------------------------------------- fetch_feed: the crafted feed

CRAFTED_URL = "https://feed.example.test/crafted.xml"


def crafted_items(now=NOW) -> list[dict]:
    fetch = FakeFetch({CRAFTED_URL: fixture("rss_crafted_nodates.xml")})
    return news.fetch_feed(CRAFTED_URL, "Crafted", fetch=fetch, now=now)


def test_items_without_dates_take_the_fetch_time():
    items = crafted_items()
    assert items and all(it["t"] == NOW_ISO for it in items)


def test_a_naive_fetch_time_is_taken_as_utc():
    assert all(it["t"] == NOW_ISO for it in crafted_items(now=datetime(2026, 12, 7, 14, 30, 0)))


def test_a_fetch_time_in_another_timezone_is_converted_to_utc():
    local = datetime(2026, 12, 7, 16, 30, 0, tzinfo=timezone(timedelta(hours=2)))
    assert all(it["t"] == NOW_ISO for it in crafted_items(now=local))


def test_a_fetch_time_given_as_an_iso_string_is_understood():
    assert all(it["t"] == NOW_ISO for it in crafted_items(now="2026-12-07T14:30:00Z"))


def test_the_fetch_time_defaults_to_the_current_utc_time():
    before = datetime.now(timezone.utc).replace(microsecond=0)
    items = crafted_items(now=None)
    after = datetime.now(timezone.utc)
    stamps = {datetime.fromisoformat(it["t"]) for it in items}
    assert len(stamps) == 1 and before <= stamps.pop() <= after


def test_html_is_stripped_and_entities_are_decoded_in_titles():
    assert [it["title"] for it in crafted_items()] == [
        "Acme lifts outlook & raises dividend",
        "Oil jumps 5% as OPEC’s cut bites",
        "Bitcoin’s rally meets ETF flows & profit-taking",
        "Globex shares slide on weak guidance",
        "Headline without a link",
    ]


def test_items_with_nothing_left_of_the_title_are_skipped():
    links = [it["link"] or "" for it in crafted_items()]          # the one item without a link has None
    assert len(links) == 5
    assert not any(link.endswith(("tags-only", "empty-title")) for link in links)


def test_id_is_the_sha1_of_the_link_or_of_the_title_when_there_is_no_link():
    items = crafted_items()
    assert [it["id"] for it in items] == ["80db5fda4a13", "7b9e61251fd8", "839349bcb008", "254894476392",
                                          "53585f40300f"]
    assert items[-1]["link"] is None and items[-1]["id"] == sha12("Headline without a link")


# ------------------------------------------------------------------------------- fetch_feed: the clock

def one_item(xml: bytes, source: str = "CNBC", now=NOW, url: str = "https://feed.example.test/x.xml") -> dict:
    items = news.fetch_feed(url, source, fetch=FakeFetch(default=xml), now=now)
    assert len(items) == 1
    return items[0]


def atom(*entries: str) -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>'
            + "".join(entries) + "</feed>").encode()


def test_a_published_time_with_an_offset_is_converted_to_utc():
    item = one_item(rss(rss_item(pub="Mon, 07 Dec 2026 09:30:00 -0500")))
    assert item["t"] == "2026-12-07T14:30:00Z"


def test_the_published_time_wins_over_the_updated_time():
    entry = ('<entry><title>A</title><link href="https://news.example.test/a"/>'
             '<published>2026-12-01T10:00:00Z</published><updated>2026-12-07T10:00:00Z</updated></entry>')
    assert one_item(atom(entry))["t"] == "2026-12-01T10:00:00Z"


def test_the_updated_time_is_used_when_there_is_no_published_time():
    entry = ('<entry><title>A</title><link href="https://news.example.test/a"/>'
             '<updated>2026-12-07T10:00:00Z</updated></entry>')
    assert one_item(atom(entry))["t"] == "2026-12-07T10:00:00Z"


@pytest.mark.parametrize("pub", ["not a date", "Mon, 32 Dec 2026 09:30:00 GMT", "Mon, 07 Dec 99999 09:30:00 GMT"])
def test_a_date_that_cannot_be_parsed_falls_back_to_the_fetch_time(pub):
    # feedparser keeps published_parsed = None for these; reading its legacy updated_parsed alias would warn
    assert one_item(rss(rss_item(pub=pub)))["t"] == NOW_ISO


# -------------------------------------------------------------------- fetch_feed: language, links, labels

@pytest.mark.parametrize("source, lang", [
    ("Ziarul Financiar", "ro"), ("CNBC", "en"), ("Cointelegraph", "en"), ("Federal Reserve", "en"),
    ("Yahoo Finance", "en"), ("Google News", "en"),
])
def test_language_is_romanian_only_for_ziarul_financiar(source, lang):
    assert one_item(rss(rss_item()), source=source)["lang"] == lang


def test_whitespace_around_a_link_is_dropped_before_hashing():
    entry = '<entry><title>A</title><link href="  https://news.example.test/a  "/></entry>'   # feedparser keeps it
    item = one_item(atom(entry))
    assert item["link"] == "https://news.example.test/a"
    assert item["id"] == sha12("https://news.example.test/a")


def test_a_less_than_sign_that_opens_no_tag_survives_in_a_title():
    item = one_item(rss(rss_item(title="Yields fall &lt;4% as stocks rise &gt; 2% &lt; Friday's close")))
    assert item["title"] == "Yields fall <4% as stocks rise > 2% < Friday's close"


def test_a_dash_in_a_title_is_kept_outside_google_news():
    item = one_item(rss(rss_item(title="Stocks rally - Dow adds 500 points")))
    assert item["title"] == "Stocks rally - Dow adds 500 points"


def test_a_general_feed_keeps_its_own_name_even_if_the_entry_has_a_source():
    xml = rss(rss_item(extra='<source url="https://other.example.test">Somebody Else</source>'))
    assert one_item(xml, source="CNBC")["source"] == "CNBC"


# --------------------------------------------------------------------- fetch_feed: Google News and Yahoo

GOOGLE_URL = news.google_feed("Acme stock")
GOOGLE_IDS = ["0efad3568490", "42ccecb89b6b", "4ed60b187b1f", "a4c949677342", "4bffa721ba9d", "f6d55c62046a"]


def google_items(source: str = "Google News", url: str = GOOGLE_URL) -> list[dict]:
    return news.fetch_feed(url, source, fetch=FakeFetch({url: fixture("rss_google_news.xml")}), now=NOW)


def test_google_titles_lose_the_publisher_suffix():
    assert [it["title"] for it in google_items()] == [
        "Acme Corp lifts annual outlook after record quarter",
        "Acme Corp - maker of anvils - faces regulator probe",       # only the last ' - ' goes
        "Acme shares slide on weak guidance",
        "Acme announces share buyback",                              # no <source> element: the suffix still goes
        "Acme CFO to step down",                                     # suffix differs from the <source> text
        "Acme shares rise in early trading",                         # no suffix at all: untouched
    ]


def test_google_source_names_the_publisher_when_the_entry_carries_one():
    assert [it["source"] for it in google_items()] == [
        "Example Wire via Google News",
        "The Daily Ledger via Google News",
        "Barron's via Google News",
        "Google News",                                               # no <source> element: the feed's own label
        "Example Wire via Google News",
        "Example Wire via Google News",
    ]


def test_google_items_keep_their_links_times_ids_and_language():
    items = google_items()
    assert items[0]["link"] == "https://news.google.com/rss/articles/CBMiACME0001?oc=5"
    assert [it["t"] for it in items] == ["2026-12-07T13:10:00Z", "2026-12-07T11:45:00Z", "2026-12-06T20:05:00Z",
                                         "2026-12-06T15:30:00Z", "2026-12-05T09:00:00Z", "2026-12-04T14:20:00Z"]
    assert [it["id"] for it in items] == GOOGLE_IDS
    assert all(it["lang"] == "en" and it["symbols"] == [] for it in items)


def test_google_without_a_source_element_cuts_only_the_last_dash():
    xml = rss(rss_item(title="Acme - maker of anvils - lifts outlook - Example Wire"))
    item = one_item(xml, source="Google News", url=GOOGLE_URL)
    assert item["title"] == "Acme - maker of anvils - lifts outlook"
    assert item["source"] == "Google News"


def test_google_handling_is_recognised_from_the_url_whatever_the_label():
    items = google_items(source="Acme feed")
    assert items[0]["title"] == "Acme Corp lifts annual outlook after record quarter"
    assert items[0]["source"] == "Example Wire via Google News"


def test_google_handling_is_recognised_from_the_label_whatever_the_url():
    items = google_items(source="Google News", url="https://mirror.example.test/google.xml")
    assert items[0]["title"] == "Acme Corp lifts annual outlook after record quarter"
    assert items[0]["source"] == "Example Wire via Google News"


def test_yahoo_source_is_yahoo_finance_unless_the_entry_names_a_publisher():
    xml = rss(rss_item(title="Plain Yahoo story", link="https://finance.yahoo.com/a"),
              rss_item(title="Syndicated story", link="https://finance.yahoo.com/b",
                       extra='<source url="https://www.reuters.com">Reuters</source>'))
    items = news.fetch_feed(YAHOO_AAPL_URL, "Yahoo Finance", fetch=FakeFetch(default=xml), now=NOW)
    assert [it["title"] for it in items] == ["Plain Yahoo story", "Syndicated story"]
    assert [it["source"] for it in items] == ["Yahoo Finance", "Reuters via Yahoo"]


def test_yahoo_titles_are_not_cut_at_a_dash():
    reuters = '<source url="https://www.reuters.com">Reuters</source>'
    xml = rss(rss_item(title="Apple rallies - analysts cheer", extra=reuters))
    item = one_item(xml, source="Yahoo Finance", url=YAHOO_AAPL_URL)
    assert item["title"] == "Apple rallies - analysts cheer"


# --------------------------------------------------------------------------- fetch_feed: failure modes

def test_fetch_errors_propagate_so_that_collect_can_log_them():
    fetch = FakeFetch(failures={CNBC_URL: requests.exceptions.SSLError("certificate verify failed")})
    with pytest.raises(requests.exceptions.SSLError):
        news.fetch_feed(CNBC_URL, "CNBC", fetch=fetch, now=NOW)


@pytest.mark.parametrize("body", [
    b"<html><body><h1>Just a moment...</h1></body></html>",       # a bot-protection page served with HTTP 200
    b"",
    b'{"error": "rate limited"}',
    b"\x00\x01 not xml at all",
])
def test_a_response_that_is_not_a_feed_raises_value_error(body):
    with pytest.raises(ValueError, match="not a readable RSS/Atom feed"):
        news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: body}), now=NOW)


def test_a_response_body_is_never_treated_as_a_file_name():
    # feedparser opens a bytes argument as a file when it names one: a broken or hostile server must not be able
    # to make the engine read a local file just by answering with its path
    local_file = str(FIXTURES / "rss_cnbc.xml")
    with pytest.raises(ValueError, match="not a readable RSS/Atom feed"):
        news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: local_file.encode()}), now=NOW)


def test_a_valid_feed_without_items_is_not_an_error():
    assert news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: EMPTY_RSS}), now=NOW) == []


def test_a_feed_cut_short_still_yields_the_items_before_the_damage():
    whole = rss(rss_item(title="First story", link="https://news.example.test/1"),
                rss_item(title="Second story", link="https://news.example.test/2"))
    cut = whole[: -len(b"</channel></rss>")]
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: cut}), now=NOW)
    assert [it["title"] for it in items] == ["First story", "Second story"]


# ---------------------------------------------------------------------------------------------- collect

WATCHLIST = ["AAPL", "NVDA", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "JPM", "XOM", "JNJ"]
NAMES = {"AAPL": "Apple", "NVDA": "Nvidia", "XOM": "Exxon Mobil", "JNJ": "Johnson & Johnson"}
GENERAL_URLS = list(news.GENERAL_FEEDS.values())
ECB_URL = news.GENERAL_FEEDS["BCE"]
YAHOO_PREFIX = "https://feeds.finance.yahoo.com/"
GOOGLE_PREFIX = "https://news.google.com/rss/search"


def urls_with(fetch: FakeFetch, prefix: str) -> list[str]:
    return [url for url in fetch.calls if url.startswith(prefix)]


def warnings_of(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "trader.data.news" and r.levelno == logging.WARNING]


def test_collect_fetches_every_general_feed_on_every_run():
    fetch = FakeFetch()
    news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert sorted(fetch.calls) == sorted(GENERAL_URLS)


@pytest.mark.parametrize("slot, expected", [
    (0, ["AAPL", "GOOGL", "XOM"]),            # indexes 0, 4, 8
    (1, ["NVDA", "META", "JNJ"]),             # indexes 1, 5, 9
    (2, ["MSFT", "TSLA"]),                    # indexes 2, 6
    (3, ["AMZN", "JPM"]),                     # indexes 3, 7
])
def test_collect_fetches_the_yahoo_feeds_of_one_quarter_of_the_watchlist(slot, expected):
    fetch = FakeFetch()
    news.collect(WATCHLIST, slot, NAMES, [], fetch=fetch, now=NOW)
    assert urls_with(fetch, YAHOO_PREFIX) == [news.yahoo_feed(sym) for sym in expected]
    assert len(fetch.calls) == len(GENERAL_URLS) + len(expected)      # and nothing else: no Google without holdings


def test_the_four_rotation_slots_cover_the_whole_watchlist_exactly_once():
    seen = []
    for slot in range(4):
        fetch = FakeFetch()
        news.collect(WATCHLIST, slot, NAMES, [], fetch=fetch, now=NOW)
        seen += urls_with(fetch, YAHOO_PREFIX)
    assert sorted(seen) == sorted(news.yahoo_feed(sym) for sym in WATCHLIST)


@pytest.mark.parametrize("slot, same_as", [(4, 0), (7, 3), (-1, 3)])
def test_a_rotation_slot_outside_0_to_3_wraps_around(slot, same_as):
    wrapped, plain = FakeFetch(), FakeFetch()
    news.collect(WATCHLIST, slot, NAMES, [], fetch=wrapped, now=NOW)
    news.collect(WATCHLIST, same_as, NAMES, [], fetch=plain, now=NOW)
    assert urls_with(wrapped, YAHOO_PREFIX) == urls_with(plain, YAHOO_PREFIX) != []


def test_an_empty_watchlist_fetches_no_yahoo_feeds():
    fetch = FakeFetch()
    news.collect([], 2, NAMES, [], fetch=fetch, now=NOW)
    assert urls_with(fetch, YAHOO_PREFIX) == []


def test_collect_yahoo_items_have_no_symbols_but_remember_the_feed_they_came_from():
    # a Yahoo feed also lists unrelated stories (live, 46% of them), so its symbol is not the story's symbol
    yahoo = fixture("rss_yahoo_aapl.xml")
    fetch = FakeFetch({news.yahoo_feed(sym): yahoo for sym in ("AAPL", "GOOGL", "XOM")})
    items = news.collect(WATCHLIST, 0, NAMES, [], fetch=fetch, now=NOW)
    assert len(items) == 15 and all(it["source"] == "Yahoo Finance" for it in items)
    assert all(it["symbols"] == [] for it in items)
    assert Counter(it["feed_symbol"] for it in items) == {"AAPL": 5, "GOOGL": 5, "XOM": 5}


def test_collect_general_feed_items_have_no_symbols_and_keep_their_feed_name():
    fetch = FakeFetch({CNBC_URL: fixture("rss_cnbc.xml")})
    items = news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert len(items) == 5 and all(it["source"] == "CNBC" and it["symbols"] == [] for it in items)


def test_collect_asks_google_news_about_each_held_position_by_company_name():
    fetch = FakeFetch()
    news.collect([], 0, NAMES, ["NVDA", "JNJ", "ZZZZ"], fetch=fetch, now=NOW)
    assert urls_with(fetch, GOOGLE_PREFIX) == [
        news.google_feed("Nvidia stock"),
        news.google_feed("Johnson & Johnson stock"),
        news.google_feed("ZZZZ stock"),                    # no known name: the symbol stands in
    ]


def test_collect_google_items_carry_the_held_symbol_and_the_publisher():
    fetch = FakeFetch({news.google_feed("Nvidia stock"): fixture("rss_google_news.xml")})
    items = news.collect([], 0, NAMES, ["NVDA"], fetch=fetch, now=NOW)
    assert len(items) == 6 and all(it["symbols"] == ["NVDA"] for it in items)
    assert items[0]["title"] == "Acme Corp lifts annual outlook after record quarter"
    assert items[0]["source"] == "Example Wire via Google News"


def test_collect_returns_the_items_of_all_feeds_newest_first():
    routes = {CNBC_URL: fixture("rss_cnbc.xml"),
              news.yahoo_feed("AAPL"): fixture("rss_yahoo_aapl.xml"),
              news.google_feed("Apple stock"): fixture("rss_google_news.xml")}
    items = news.collect(["AAPL"], 0, NAMES, ["AAPL"], fetch=FakeFetch(routes), now=NOW)
    times = [it["t"] for it in items]
    assert len(items) == 16 and times == sorted(times, reverse=True)
    assert times[0] == "2026-12-07T13:10:00Z" and times[-1] == "2026-12-04T02:13:48Z"
    assert {it["source"].split(" via ")[0] for it in items} >= {"CNBC", "Yahoo Finance", "Example Wire"}


def test_collect_stamps_undated_items_with_one_fetch_time():
    fetch = FakeFetch({CNBC_URL: fixture("rss_crafted_nodates.xml")})
    items = news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert items and all(it["t"] == NOW_ISO for it in items)


def test_collect_carries_on_when_one_source_fails_and_logs_it(caplog):
    fetch = FakeFetch({CNBC_URL: fixture("rss_cnbc.xml")},
                      failures={ECB_URL: requests.exceptions.SSLError("certificate verify failed")})
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        items = news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert len(items) == 5                                    # CNBC still delivered
    assert sorted(fetch.calls) == sorted(GENERAL_URLS)        # the feeds after the broken one were still asked
    (record,) = warnings_of(caplog)
    message = record.getMessage()
    assert "BCE" in message and ECB_URL in message
    assert "SSLError" in message and "certificate verify failed" in message


def test_collect_logs_a_response_that_is_not_a_feed_as_a_failure(caplog):
    fetch = FakeFetch({CNBC_URL: b"<html><body>Just a moment...</body></html>",
                       news.GENERAL_FEEDS["Cointelegraph"]: fixture("rss_cnbc.xml")})
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        items = news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert len(items) == 5                                    # the one good feed still came through
    (record,) = warnings_of(caplog)
    assert "CNBC" in record.getMessage() and "not a readable RSS/Atom feed" in record.getMessage()


def test_collect_never_raises_even_when_every_source_fails(caplog):
    every_url = GENERAL_URLS + [news.yahoo_feed("AAPL"), news.google_feed("Apple stock")]
    fetch = FakeFetch(failures={url: requests.exceptions.ConnectionError("network down") for url in every_url})
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        items = news.collect(["AAPL"], 0, NAMES, ["AAPL"], fetch=fetch, now=NOW)
    assert items == []
    assert len(warnings_of(caplog)) == len(every_url)


def test_collect_and_fetch_feed_use_the_real_http_get_unless_told_otherwise():
    for function in (news.fetch_feed, news.collect):
        assert inspect.signature(function).parameters["fetch"].default is news.http_get


# ----------------------------------------------------------------------------------------------- merge

def at(**delta) -> str:
    """ISO UTC time `delta` (timedelta keywords) before NOW."""
    return (NOW - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def titles(items: list[dict]) -> list[str]:
    return [item["title"] for item in items]


def test_merge_of_nothing_is_empty():
    assert news.merge([], [], now=NOW) == []


def test_merge_dedupes_by_id():
    first = story("First wording of the headline", at(hours=3), id="aaaaaaaaaaaa")
    edited = story("Edited wording of the headline", at(hours=2), id="aaaaaaaaaaaa")     # same article, new title
    assert news.merge([first], [edited], now=NOW) == [first]


def test_merge_unions_the_symbols_of_one_article_seen_in_two_symbol_feeds():
    link = "https://finance.yahoo.com/news/shared-story.html"
    a = story("Shared story", at(hours=2), link=link, symbols=["AAPL"])
    b = story("Shared story", at(hours=2), link=link, symbols=["MSFT"])
    (kept,) = news.merge([a], [b], now=NOW)
    assert kept["symbols"] == ["AAPL", "MSFT"]


def test_merge_dedupes_the_same_story_from_two_feeds_by_normalised_title_and_unions_symbols():
    cnbc = story("Fed holds rates, markets rally", at(hours=3), link="https://cnbc.example.test/fed", source="CNBC")
    yahoo = story("FED HOLDS RATES -- MARKETS RALLY!", at(hours=2), link="https://yahoo.example.test/fed",
                  source="Yahoo Finance", symbols=["SPY"])
    assert cnbc["id"] != yahoo["id"]
    (kept,) = news.merge([cnbc], [yahoo], now=NOW)
    assert (kept["source"], kept["link"], kept["t"]) == ("CNBC", cnbc["link"], cnbc["t"])   # the earliest copy
    assert kept["symbols"] == ["SPY"]


BASE_TITLE = "Apple’s iPhone sales jump 12% in China"


@pytest.mark.parametrize("variant", [
    "apple’s iphone sales jump 12% in china",
    "APPLE'S IPHONE SALES JUMP 12% IN CHINA",
    "Apple's  iPhone sales jump 12% in China!",
    "Apple’s iPhone sales jump 12% in China…",
    "  Apple’s iPhone sales -- jump 12% in China  ",
    "Apple’s iPhone sales jump 12% in\tChina",
])
def test_merge_title_comparison_ignores_case_punctuation_and_spacing(variant):
    assert len(news.merge([story(BASE_TITLE, at(hours=3))], [story(variant, at(hours=2))], now=NOW)) == 1


@pytest.mark.parametrize("other", [
    "Apple’s iPhone sales jump 21% in China",          # a different number
    "Apple’s iPhone sales jump 12% in India",          # a different word
    "Apple’s iPhone sales jump 12% in China again",    # an extra word
])
def test_merge_keeps_stories_whose_titles_really_differ(other):
    assert len(news.merge([story(BASE_TITLE, at(hours=3))], [story(other, at(hours=2))], now=NOW)) == 2


def test_merge_does_not_fold_together_titles_that_normalise_to_nothing():
    assert len(news.merge([story("!!!", at(hours=2))], [story("???", at(hours=1))], now=NOW)) == 2


def test_merge_keeps_the_earliest_published_copy_whichever_list_it_comes_from():
    late = story("Same story", at(hours=1), link="https://late.example.test/s", source="Yahoo Finance")
    early = story("Same story", at(hours=5), link="https://early.example.test/s", source="CNBC")
    for old, new in (([late], [early]), ([early], [late])):
        (kept,) = news.merge(old, new, now=NOW)
        assert kept["source"] == "CNBC"


def test_merge_on_a_tie_in_time_the_stored_copy_wins():
    stored = story("Same story", at(hours=2), link="https://a.example.test/s", source="CNBC")
    fresh = story("Same story", at(hours=2), link="https://b.example.test/s", source="Yahoo Finance")
    (kept,) = news.merge([stored], [fresh], now=NOW)
    assert kept["source"] == "CNBC"


def test_merge_unions_symbols_in_the_order_first_seen_without_repeats():
    a = story("Same story", at(hours=3), link="https://a.example.test", symbols=["AAPL"])
    b = story("Same story", at(hours=2), link="https://b.example.test", symbols=["NVDA", "AAPL"])
    c = story("Same story", at(hours=1), link="https://c.example.test", symbols=["MSFT"])
    (kept,) = news.merge([c, a], [b], now=NOW)                    # the order of the inputs does not matter
    assert kept["symbols"] == ["AAPL", "NVDA", "MSFT"]


def test_merge_lists_each_symbol_once_even_when_a_copy_repeats_it():
    a = story("Same story", at(hours=3), link="https://a.example.test", symbols=["AAPL", "AAPL"])
    b = story("Same story", at(hours=2), link="https://b.example.test", symbols=["NVDA", "NVDA", "AAPL"])
    assert news.merge([a], [b], now=NOW)[0]["symbols"] == ["AAPL", "NVDA"]
    assert news.merge([], [a], now=NOW)[0]["symbols"] == ["AAPL"]


def test_merge_drops_items_older_than_keep_days():
    fresh = story("Fresh", at(days=6, hours=23))
    on_the_line = story("Exactly seven days", at(days=7))
    stale = story("Stale", at(days=7, seconds=1))
    assert titles(news.merge([stale, on_the_line], [fresh], now=NOW)) == ["Fresh", "Exactly seven days"]


def test_merge_keep_days_is_adjustable():
    items = [story("Under a day", at(hours=23)), story("Over a day", at(hours=25))]
    assert titles(news.merge([], items, keep_days=1, now=NOW)) == ["Under a day"]
    assert titles(news.merge([], items, keep_days=2, now=NOW)) == ["Under a day", "Over a day"]


def test_merge_ages_a_story_by_its_earliest_copy():
    link = "https://news.example.test/dateless-feed-story"
    stored = story("Same story", at(days=8), link=link)
    refetched = story("Same story", at(minutes=5), link=link)     # a dateless feed keeps listing it: time = fetch time
    assert news.merge([stored], [refetched], now=NOW) == []


def test_merge_caps_the_list_keeping_the_newest():
    items = [story(f"Story number {i}", at(minutes=i)) for i in range(10)]            # 0 is the newest
    assert titles(news.merge([], items, max_items=3, now=NOW)) == ["Story number 0", "Story number 1", "Story number 2"]


def test_merge_keeps_at_most_200_items_by_default():
    items = [story(f"Story number {i}", at(minutes=i)) for i in range(250)]
    merged = news.merge(items[:100], items[100:], now=NOW)
    assert len(merged) == 200 and merged[0]["title"] == "Story number 0" and merged[-1]["title"] == "Story number 199"


def test_merge_orders_newest_first_across_old_and_new():
    old = [story("B", at(hours=5)), story("D", at(hours=1))]
    new = [story("C", at(hours=3)), story("A", at(hours=7)), story("E", at(minutes=5))]
    assert titles(news.merge(old, new, now=NOW)) == ["E", "D", "C", "B", "A"]


def test_merge_never_mutates_its_inputs_nor_shares_objects_with_them():
    old = [story("Same story", at(hours=3), link="https://a.example.test", symbols=["AAPL"]),
           story("Other", at(hours=2), symbols=["MSFT"])]
    new = [story("Same story", at(hours=2), link="https://b.example.test", symbols=["NVDA"]),
           story("Old news", at(days=30))]
    old_before, new_before = copy.deepcopy(old), copy.deepcopy(new)
    merged = news.merge(old, new, now=NOW)
    assert old == old_before and new == new_before
    assert all(kept is not given and kept["symbols"] is not given["symbols"] for kept in merged for given in old + new)
    for kept in merged:                                            # the result is its own data
        kept["symbols"].append("ZZZ")
        kept["title"] = "changed"
    assert old == old_before and new == new_before


def test_merge_keeps_every_field_of_the_kept_copy():
    enriched = {**story("Enriched", at(hours=1)), "cat": "earnings_beat", "dir": 1, "strength": 2}
    assert news.merge([], [enriched], now=NOW) == [enriched]


def test_merging_the_same_news_again_changes_nothing():
    items = cnbc_items() + yahoo_items()
    once = news.merge([], items, now=NOW)
    assert len(once) == 10
    assert news.merge(once, items, now=NOW) == once


def test_merge_defaults_to_the_current_utc_time():
    now = datetime.now(timezone.utc)
    recent = story("Recent", (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    stale = story("Stale", (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert titles(news.merge([stale], [recent])) == ["Recent"]


@pytest.mark.parametrize("now", [
    datetime(2026, 12, 7, 14, 30),                                                  # naive: taken as UTC
    datetime(2026, 12, 7, 16, 30, tzinfo=timezone(timedelta(hours=2))),             # another zone
    "2026-12-07T14:30:00Z",                                                         # ISO string
])
def test_merge_accepts_a_naive_or_zoned_datetime_or_an_iso_string_as_now(now):
    items = [story("Inside", at(days=6)), story("Outside", at(days=8))]
    assert titles(news.merge([], items, now=now)) == ["Inside"]


def test_merge_skips_items_without_a_readable_time_and_says_so(caplog):
    good = story("Good", at(hours=1))
    garbled = {**story("Garbled", at(hours=1)), "t": "yesterday-ish"}
    missing = {key: value for key, value in story("Missing", at(hours=1)).items() if key != "t"}
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        merged = news.merge([good], [garbled, missing], now=NOW)
    assert titles(merged) == ["Good"]
    assert len(warnings_of(caplog)) == 2


# ======================================================================= follow-up: caps, errors, time budget

def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def dated_feed(prefix: str, count: int, *, oldest_first: bool = False) -> bytes:
    """A feed of `count` items: item 0 is published at NOW, item i is i minutes older."""
    numbers = range(count - 1, -1, -1) if oldest_first else range(count)
    return rss(*[rss_item(title=f"{prefix} headline {i}", link=f"https://news.example.test/{prefix.lower()}/{i}",
                          pub=format_datetime(NOW - timedelta(minutes=i), usegmt=True)) for i in numbers])


class FakeClock:
    """A monotonic clock that only moves when told to."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class SlowFetch(FakeFetch):
    """A FakeFetch whose every request, failing ones too, takes `cost` seconds of the fake clock."""

    def __init__(self, clock: FakeClock, cost: float, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.clock, self.cost = clock, cost

    def __call__(self, url: str) -> bytes:
        self.clock.now += self.cost
        return super().__call__(url)


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(news, "time", types.SimpleNamespace(monotonic=fake))     # only news.py sees the fake clock
    return fake


def test_collect_keeps_only_the_newest_20_google_items_per_held_symbol():
    nvidia, jnj = news.google_feed("Nvidia stock"), news.google_feed("Johnson & Johnson stock")
    fetch = FakeFetch({nvidia: dated_feed("Nvidia", 30, oldest_first=True), jnj: dated_feed("Jnj", 25, oldest_first=True)})
    items = news.collect([], 0, NAMES, ["NVDA", "JNJ"], fetch=fetch, now=NOW)
    kept = {sym: sorted(it["title"] for it in items if it["symbols"] == [sym]) for sym in ("NVDA", "JNJ")}
    assert kept["NVDA"] == sorted(f"Nvidia headline {i}" for i in range(20))      # the 20 newest, not the first 20 listed
    assert kept["JNJ"] == sorted(f"Jnj headline {i}" for i in range(20))
    assert len(items) == 40


def test_the_google_cap_leaves_the_other_feeds_alone():
    routes = {CNBC_URL: dated_feed("Cnbc", 30), news.yahoo_feed("AAPL"): dated_feed("Aapl", 25),
              news.google_feed("Nvidia stock"): dated_feed("Nvidia", 30)}
    items = news.collect(["AAPL"], 0, NAMES, ["NVDA"], fetch=FakeFetch(routes), now=NOW)
    assert Counter(it["source"] for it in items) == {"CNBC": 30, "Yahoo Finance": 25, "Google News": 20}


def test_collect_lists_each_failed_source_in_errors():
    nvidia, googl = news.google_feed("Nvidia stock"), news.yahoo_feed("GOOGL")
    fetch = FakeFetch(failures={ECB_URL: requests.exceptions.SSLError("certificate verify failed"),
                                nvidia: requests.exceptions.ReadTimeout("read timed out"),
                                googl: requests.exceptions.ConnectionError("network down")})
    errors: list[dict] = []
    news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=fetch, now=NOW, errors=errors)
    assert errors == [
        {"source": "BCE", "url": ECB_URL, "error": "SSLError: certificate verify failed"},
        {"source": "Google News", "url": nvidia, "error": "ReadTimeout: read timed out"},
        {"source": "Yahoo Finance", "url": googl, "error": "ConnectionError: network down"},
    ]


def test_a_response_that_is_not_a_feed_is_reported_in_errors_too():
    errors: list[dict] = []
    news.collect([], 0, {}, [], fetch=FakeFetch({CNBC_URL: b"<html>Just a moment...</html>"}), now=NOW, errors=errors)
    assert errors == [{"source": "CNBC", "url": CNBC_URL,
                       "error": "ValueError: not a readable RSS/Atom feed (no RSS/Atom markup)"}]


def test_errors_stays_empty_when_every_source_works():
    errors: list[dict] = []
    news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=FakeFetch(), now=NOW, errors=errors)
    assert errors == []


def test_errors_is_appended_to_not_replaced():
    earlier = {"source": "radar", "url": "", "error": "Earlier: something else"}
    errors = [earlier]
    fetch = FakeFetch(failures={ECB_URL: requests.exceptions.SSLError("certificate verify failed")})
    news.collect([], 0, {}, [], fetch=fetch, now=NOW, errors=errors)
    assert errors[0] is earlier and [e["source"] for e in errors] == ["radar", "BCE"]


def test_an_error_text_is_one_short_line_that_starts_with_the_exception_type():
    long_text = "HTTPSConnectionPool(host='www.example.test', port=443): Max retries exceeded\n" + "x" * 500
    fetch = FakeFetch(failures={CNBC_URL: requests.exceptions.ConnectTimeout(long_text)})
    errors: list[dict] = []
    news.collect([], 0, {}, [], fetch=fetch, now=NOW, errors=errors)
    (entry,) = errors
    assert entry["error"].startswith("ConnectTimeout: HTTPSConnectionPool(host='www.example.test', port=443)")
    assert "\n" not in entry["error"] and len(entry["error"]) <= len("ConnectTimeout: ") + 160
    assert entry["error"].endswith("…")


def test_an_exception_without_a_message_is_reported_by_its_type_alone():
    errors: list[dict] = []
    news.collect([], 0, {}, [], fetch=FakeFetch(failures={CNBC_URL: TimeoutError()}), now=NOW, errors=errors)
    assert errors[0]["error"] == "TimeoutError"


def test_collect_works_through_general_feeds_then_held_positions_then_the_yahoo_rotation():
    fetch = FakeFetch()
    news.collect(WATCHLIST, 1, NAMES, ["NVDA", "JNJ"], fetch=fetch, now=NOW)
    assert fetch.calls == GENERAL_URLS + [
        news.google_feed("Nvidia stock"), news.google_feed("Johnson & Johnson stock"),
        news.yahoo_feed("NVDA"), news.yahoo_feed("META"), news.yahoo_feed("JNJ"),
    ]


def test_collect_stops_when_the_time_budget_is_used_up(clock, caplog):
    fetch = SlowFetch(clock, 10)
    errors: list[dict] = []
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=fetch, now=NOW, errors=errors, budget_s=75)
    # the 7 general feeds start at 0..60 s and the Google feed at 70 s; at 80 s the budget is gone, Yahoo is skipped
    assert fetch.calls == GENERAL_URLS + [news.google_feed("Nvidia stock")]
    assert errors == [{"source": "budget", "url": "",
                       "error": "BudgetExceeded: 75 s used up, skipped 3 of 11 sources: Yahoo Finance (AAPL, GOOGL, XOM)"}]
    (record,) = warnings_of(caplog)                                        # one warning, not one per skipped source
    assert "75" in record.getMessage() and "skipping" in record.getMessage()


def test_the_budget_can_run_out_among_the_general_feeds(clock):
    fetch = SlowFetch(clock, 10)
    errors: list[dict] = []
    news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=fetch, now=NOW, errors=errors, budget_s=25)
    assert fetch.calls == GENERAL_URLS[:3]                  # started at 0, 10 and 20 s; at 30 s the 25 s are gone
    assert errors[-1]["error"] == ("BudgetExceeded: 25 s used up, skipped 8 of 11 sources: Federal Reserve, BCE, "
                                   "Cointelegraph, Ziarul Financiar, Google News (NVDA), Yahoo Finance (AAPL, GOOGL, XOM)")


def test_the_budget_is_exceeded_only_by_more_than_budget_s(clock):
    fetch = SlowFetch(clock, 10)
    news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=fetch, now=NOW, budget_s=20)
    assert fetch.calls == GENERAL_URLS[:3]                  # started at 0, 10 and 20 s: using exactly 20 s is not over


def test_failing_sources_use_up_budget_too(clock):
    failures = {url: requests.exceptions.ConnectTimeout("timed out") for url in GENERAL_URLS}
    errors: list[dict] = []
    news.collect([], 0, {}, [], fetch=SlowFetch(clock, 10, failures=failures), now=NOW, errors=errors, budget_s=25)
    assert [e["source"] for e in errors] == ["CNBC", "MarketWatch", "Investing.com", "budget"]


def test_what_was_fetched_before_the_budget_ran_out_is_still_returned(clock):
    fetch = SlowFetch(clock, 10, {CNBC_URL: fixture("rss_cnbc.xml")})
    items = news.collect([], 0, {}, [], fetch=fetch, now=NOW, budget_s=5)
    assert len(fetch.calls) == 1 and len(items) == 5


def test_the_default_budget_is_90_seconds(clock):
    assert inspect.signature(news.collect).parameters["budget_s"].default == 90.0
    fetch = SlowFetch(clock, 91)
    news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    assert len(fetch.calls) == 1                            # the first source alone used up the default budget


def test_a_run_within_budget_reports_nothing(clock, caplog):
    fetch = SlowFetch(clock, 1)
    errors: list[dict] = []
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        news.collect(WATCHLIST, 0, NAMES, ["NVDA"], fetch=fetch, now=NOW, errors=errors)
    assert len(fetch.calls) == 11 and errors == [] and warnings_of(caplog) == []


# ============================================================================ follow-up: sanitising feed data

# Romanian text as feeds spell it (cedilla s and t) and as it should read (comma below). The two look alike on
# screen, so the letters are spelled by code point.
S_CEDILLA, T_CEDILLA, S_CEDILLA_UP, T_CEDILLA_UP = (chr(code) for code in (0x015F, 0x0163, 0x015E, 0x0162))
S_COMMA, T_COMMA, S_COMMA_UP, T_COMMA_UP = (chr(code) for code in (0x0219, 0x021B, 0x0218, 0x021A))
CEDILLA_HEADLINE = f"Pre{T_CEDILLA}ul gazelor {S_CEDILLA}i {T_CEDILLA_UP}ara {S_CEDILLA_UP}colii"
COMMA_HEADLINE = f"Pre{T_COMMA}ul gazelor {S_COMMA}i {T_COMMA_UP}ara {S_COMMA_UP}colii"


@pytest.mark.parametrize("cedilla, comma_below", [
    (S_CEDILLA, S_COMMA), (T_CEDILLA, T_COMMA), (S_CEDILLA_UP, S_COMMA_UP), (T_CEDILLA_UP, T_COMMA_UP),
])
def test_cedilla_letters_in_titles_become_comma_below(cedilla, comma_below):
    assert cedilla != comma_below
    assert one_item(rss(rss_item(title=f"A{cedilla}B")))["title"] == f"A{comma_below}B"


def test_a_romanian_headline_comes_out_with_comma_below_diacritics():
    assert CEDILLA_HEADLINE != COMMA_HEADLINE
    item = one_item(rss(rss_item(title=CEDILLA_HEADLINE)), source="Ziarul Financiar")
    assert item["title"] == COMMA_HEADLINE


@pytest.mark.parametrize("source, url", [
    ("CNBC", "https://feed.example.test/x.xml"), ("Yahoo Finance", YAHOO_AAPL_URL), ("Google News", GOOGLE_URL),
])
def test_the_diacritics_fix_applies_to_every_feed(source, url):
    item = one_item(rss(rss_item(title=CEDILLA_HEADLINE)), source=source, url=url)
    assert item["title"] == COMMA_HEADLINE


def test_text_that_is_already_comma_below_or_english_is_left_alone():
    for title in (COMMA_HEADLINE, "Apple’s café opens in São Paulo"):
        assert one_item(rss(rss_item(title=title)))["title"] == title


def test_a_publisher_name_is_normalised_like_the_title_so_the_google_suffix_still_goes():
    publisher_cedilla, publisher_comma = f"{S_CEDILLA_UP}tirile Zilei", f"{S_COMMA_UP}tirile Zilei"
    xml = rss(rss_item(title=f"{CEDILLA_HEADLINE} - {publisher_cedilla}",
                       extra=f'<source url="https://z.example.test">{publisher_cedilla}</source>'))
    item = one_item(xml, source="Google News", url=GOOGLE_URL)
    assert (item["title"], item["source"]) == (COMMA_HEADLINE, f"{publisher_comma} via Google News")


@pytest.mark.parametrize("raw", [
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    "java&#9;script:alert(1)",                  # a tab hidden inside the scheme
    "data:text/html,hello",
    "mailto:desk@example.test",
    "ftp://files.example.test/a",
    "/relative/path",
    "//cdn.example.test/a",
    "example.test/a",
    "http://",                                  # a scheme and no host
    "http://[::1",                              # an unbalanced bracket: urlsplit itself raises ValueError
    "   ",
])
def test_a_link_that_is_not_an_http_or_https_url_becomes_none(raw):
    item = one_item(rss(rss_item(link=raw)))
    assert item["link"] is None
    assert item["id"] == sha12(item["title"])   # nothing to hash: the title stands in


@pytest.mark.parametrize("raw, kept", [
    ("https://news.example.test/a?x=1&amp;y=2#frag", "https://news.example.test/a?x=1&y=2#frag"),
    ("http://news.example.test/a", "http://news.example.test/a"),
    ("HTTPS://News.Example.test/A", "HTTPS://News.Example.test/A"),
])
def test_http_and_https_links_are_kept(raw, kept):
    assert one_item(rss(rss_item(link=raw)))["link"] == kept


def test_control_characters_are_removed_from_a_link_before_the_scheme_is_judged():
    item = one_item(rss(rss_item(link="https://news.example.test/a&#9;b&#10;c&#13;d&#127;e")))
    assert item["link"] == "https://news.example.test/abcde"
    assert item["id"] == sha12("https://news.example.test/abcde")


def test_an_item_without_any_link_has_none():
    assert one_item(rss(rss_item(link=None)))["link"] is None


def test_a_date_more_than_a_day_ahead_becomes_the_fetch_time():
    ahead = format_datetime(NOW + timedelta(days=1, seconds=1), usegmt=True)
    assert one_item(rss(rss_item(pub=ahead)))["t"] == NOW_ISO


def test_a_date_exactly_a_day_ahead_is_still_taken_as_it_is():
    a_day_ahead = NOW + timedelta(days=1)
    assert one_item(rss(rss_item(pub=format_datetime(a_day_ahead, usegmt=True))))["t"] == iso(a_day_ahead)


@pytest.mark.parametrize("pub", [
    "Thu, 01 Jan 1970 00:00:00 GMT",            # a zero Unix timestamp
    "Fri, 31 Dec 1999 23:59:59 GMT",
    "Mon, 01 Jan 0001 00:00:00 GMT",            # an unset .NET DateTime
    "Fri, 31 Dec 9999 23:59:59 GMT",            # a 'never expires' placeholder
])
def test_an_implausible_date_becomes_the_fetch_time(pub):
    assert one_item(rss(rss_item(pub=pub)))["t"] == NOW_ISO


def test_the_first_moment_of_the_year_2000_is_still_plausible():
    assert one_item(rss(rss_item(pub="Sat, 01 Jan 2000 00:00:00 GMT")))["t"] == "2000-01-01T00:00:00Z"


def test_implausible_dates_are_logged_once_per_feed(caplog):
    xml = rss(rss_item(link="https://news.example.test/1", pub="Thu, 01 Jan 1970 00:00:00 GMT"),
              rss_item(link="https://news.example.test/2", pub=format_datetime(NOW + timedelta(days=30), usegmt=True)),
              rss_item(link="https://news.example.test/3", pub="Mon, 01 Jan 0001 00:00:00 GMT"),
              rss_item(link="https://news.example.test/4", pub=format_datetime(NOW - timedelta(hours=1), usegmt=True)))
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch(default=xml), now=NOW)
    assert [it["t"] for it in items] == [NOW_ISO, NOW_ISO, NOW_ISO, iso(NOW - timedelta(hours=1))]
    (record,) = warnings_of(caplog)
    assert "CNBC" in record.getMessage() and "3" in record.getMessage()


def test_nothing_is_logged_for_a_feed_with_plausible_dates(caplog):
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        assert len(cnbc_items()) == 5 and len(yahoo_items()) == 5
    assert warnings_of(caplog) == []


# =========================================================================== hardening: size, entities, text, links

def test_a_feed_is_cut_to_its_newest_100_items_newest_first():
    xml = dated_feed("Many", 150, oldest_first=True)
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: xml}), now=NOW)
    assert [it["title"] for it in items] == [f"Many headline {i}" for i in range(100)]


def test_a_feed_of_exactly_100_items_is_kept_whole_in_its_own_order():
    xml = dated_feed("Few", 100, oldest_first=True)
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: xml}), now=NOW)
    assert [it["title"] for it in items] == [f"Few headline {i}" for i in range(99, -1, -1)]


def test_a_feed_of_101_items_loses_exactly_its_oldest_one():
    xml = dated_feed("Edge", 101, oldest_first=True)
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: xml}), now=NOW)
    assert [it["title"] for it in items] == [f"Edge headline {i}" for i in range(100)]


def quadratic_blowup(value_len: int = 10_000, refs: int = 1_000) -> bytes:
    """One 10 kB entity referenced 1,000 times: feedparser would hand back a 10 MB title from a 14 kB response."""
    return (b'<?xml version="1.0"?>\n<!DOCTYPE rss [\n<!ENTITY a "' + b"A" * value_len + b'">\n]>\n'
            b'<rss version="2.0"><channel><title>t</title><item><title>' + b"&a;" * refs +
            b'</title><link>https://a.test/1</link></item></channel></rss>')


BILLION_LAUGHS = (
    b'<?xml version="1.0"?>\n<!DOCTYPE rss [\n<!ENTITY lol "lol">\n'
    + b"".join(b'<!ENTITY lol%d "%s">\n' % (i, (b"&lol%d;" % (i - 1) if i > 1 else b"&lol;") * 10) for i in range(1, 10))
    + b']>\n<rss version="2.0"><channel><title>t</title><item><title>&lol9;</title>'
      b'<link>https://a.test/1</link></item></channel></rss>')
EXTERNAL_ENTITY = (b'<?xml version="1.0"?>\n<!DOCTYPE rss [\n<!ENTITY xxe SYSTEM "file:///some/local/file">\n]>\n'
                   b'<rss version="2.0"><channel><title>t</title><item><title>X &xxe; Y</title>'
                   b'<link>https://a.test/1</link></item></channel></rss>')
PARAMETER_ENTITY = (b'<?xml version="1.0"?>\n<!DOCTYPE rss [\n<!ENTITY % pe SYSTEM "http://127.0.0.1:9/e.dtd">\n%pe;\n]>\n'
                    b'<rss version="2.0"><channel><title>t</title><item><title>PE</title>'
                    b'<link>https://a.test/1</link></item></channel></rss>')


def entity_doc(prolog: bytes, value_len: int = 10_000, refs: int = 1_000) -> bytes:
    """A feed that opens with `prolog` ('@@' in it stands for a long text) and then uses the entity `a` 1,000 times."""
    return (b'<?xml version="1.0"?>\n' + prolog.replace(b"@@", b"A" * value_len)
            + b'\n<rss version="2.0"><channel><title>t</title><item><title>' + b"&a;" * refs
            + b"</title><link>https://a.test/1</link></item></channel></rss>")


# A '<z' that is no element but looks like the start of one, before the declaration: it must not hide the declaration.
FAKE_ELEMENT_IN_A_VALUE = b'<!DOCTYPE rss [\n<!ATTLIST x y CDATA "<z>">\n<!ENTITY a "@@">\n]>'
DOCTYPE_WITH_ENTITY = b'<!DOCTYPE rss [\n<!ENTITY a "@@">\n]>'


def declared_as(encoding: str, doc: bytes) -> bytes:
    """`doc` with `encoding` named in its XML declaration (the bytes themselves stay as they are)."""
    return doc.replace(b'version="1.0"?>', f'version="1.0" encoding="{encoding}"?>'.encode(), 1)


def in_utf7() -> bytes:
    """A feed declared as UTF-7 in which every '<' and '>' after the declaration is spelled out, '+ADw-' and '+AD4-'."""
    declaration, rest = declared_as("utf-7", entity_doc(DOCTYPE_WITH_ENTITY)).split(b"?>", 1)
    return declaration + b"?>" + rest.replace(b"<", b"+ADw-").replace(b">", b"+AD4-")


HOSTILE_FEEDS = {
    "quadratic": quadratic_blowup(),
    "quadratic on the DOCTYPE line": quadratic_blowup().replace(b"[\n<!ENTITY", b"[<!ENTITY"),
    "quadratic in UTF-16": quadratic_blowup().decode().encode("utf-16"),
    "quadratic in UTF-16 big-endian": quadratic_blowup().decode().encode("utf-16-be"),
    "quadratic in UTF-32": quadratic_blowup().decode().encode("utf-32"),
    "billion laughs": BILLION_LAUGHS,
    "external entity": EXTERNAL_ENTITY,
    "parameter entity": PARAMETER_ENTITY,
    "declaration after a fake element in a value": entity_doc(FAKE_ELEMENT_IN_A_VALUE),
    "declaration after a fake element in a comment": entity_doc(b'<!DOCTYPE rss [\n<!-- <z> -->\n<!ENTITY a "@@">\n]>'),
    "declaration after a fake element before the DOCTYPE": entity_doc(
        b'<!-- <z> -->\n<!DOCTYPE rss [\n<!ENTITY a "@@">\n]>'),
    "declaration after a fake element, in UTF-16": entity_doc(FAKE_ELEMENT_IN_A_VALUE).decode().encode("utf-16"),
    "declaration in a comment, which feedparser takes at its word": entity_doc(
        b'<!--\n<!ENTITY a "@@">\n-->\n<!DOCTYPE rss []>'),
    "declaration before the root, without a DOCTYPE": entity_doc(b'<!ENTITY a "@@">'),
    "declaration after '<2' in a comment, without a DOCTYPE": entity_doc(b'<!-- under <2% -->\n<!ENTITY a "@@">'),
    "a declaration and no element at all": b'<?xml version="1.0"?><!ENTITY a "x">',
    # Encodings in which no '<!ENTITY' shows in the bytes, but feedparser decodes them and expands the entity all the same:
    "in EBCDIC": entity_doc(DOCTYPE_WITH_ENTITY).decode().encode("cp037"),
    "in UTF-7, with '<' spelled out": in_utf7(),
    "in ISO-2022-JP, with an escape code inside the word": declared_as(
        "iso-2022-jp", entity_doc(DOCTYPE_WITH_ENTITY.replace(b"<!ENTITY", b"<!EN\x1b(BTITY"))),
}


@pytest.mark.parametrize("name", [
    "in EBCDIC", "in UTF-7, with '<' spelled out", "in ISO-2022-JP, with an escape code inside the word",
])
def test_the_disguised_feeds_really_show_no_entity_declaration_in_their_bytes(name):
    assert news._ENTITY_DECL.search(HOSTILE_FEEDS[name]) is None


@pytest.mark.parametrize("body", list(HOSTILE_FEEDS.values()), ids=list(HOSTILE_FEEDS))
def test_a_feed_that_declares_xml_entities_is_refused_before_it_is_parsed(body, monkeypatch):
    monkeypatch.setattr(news.feedparser, "parse",
                        lambda *args, **kwargs: pytest.fail("feedparser must never see a feed that declares entities"))
    with pytest.raises(ValueError, match="entit"):
        news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: body}), now=NOW)


def test_collect_reports_a_feed_that_declares_entities_like_any_other_failure():
    errors: list[dict] = []
    news.collect([], 0, {}, [], fetch=FakeFetch({CNBC_URL: quadratic_blowup()}), now=NOW, errors=errors)
    (entry,) = errors
    assert entry["source"] == "CNBC" and entry["error"].startswith("ValueError: ") and "entit" in entry["error"]


def test_a_doctype_that_declares_no_entity_is_fine():
    body = (b'<?xml version="1.0"?><!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
            b'"http://my.netscape.com/publish/formats/rss-0.91.dtd"><rss version="0.91"><channel><title>t</title>'
            b"<item><title>Plain old RSS</title><link>https://a.test/1</link></item></channel></rss>")
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: body}), now=NOW)
    assert [it["title"] for it in items] == ["Plain old RSS"]


QUOTED_DECLARATION = '<description><![CDATA[Explainer: <!ENTITY a "x"> is how the attack starts.]]></description>'


def test_a_description_that_quotes_an_entity_declaration_is_only_text():
    # Declarations belong in the prolog, before the first element. Further on the same characters are just words.
    xml = rss(rss_item(title="XML explainer", extra=QUOTED_DECLARATION))
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: xml}), now=NOW)
    assert [it["title"] for it in items] == ["XML explainer"]


def test_a_utf16_feed_that_quotes_an_entity_declaration_in_a_description_is_fine():
    xml = ('<?xml version="1.0" encoding="UTF-16"?><rss version="2.0"><channel><title>t</title><item>'
           f"<title>XML explainer</title><link>https://a.test/1</link>{QUOTED_DECLARATION}</item></channel></rss>")
    items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: xml.encode("utf-16")}), now=NOW)
    assert [it["title"] for it in items] == ["XML explainer"]


def feed_bytes(declared: str | None, *titles: bytes) -> bytes:
    """An RSS feed with one item per title (raw bytes). Its XML declaration names `declared` as the encoding, or none."""
    declaration = b'<?xml version="1.0"' + (f' encoding="{declared}"'.encode() if declared else b"") + b"?>"
    items = b"".join(b"<item><title>" + title + b"</title><link>https://zf.test/%d</link></item>" % number
                     for number, title in enumerate(titles))
    return declaration + b'<rss version="2.0"><channel><title>t</title>' + items + b"</channel></rss>"


@pytest.mark.parametrize("declared", ["UTF-8", "utf-8", "UTF8", "utf8", None])
def test_a_stray_byte_does_not_garble_the_rest_of_a_feed_that_is_or_means_to_be_utf8(declared):
    body = feed_bytes(declared, COMMA_HEADLINE.encode("utf-8"), b"Leul \xba pe plus")
    items = news.fetch_feed("https://www.zf.ro/rss", "Ziarul Financiar", fetch=FakeFetch(default=body), now=NOW)
    assert [it["title"] for it in items] == [COMMA_HEADLINE, f"Leul {chr(0xFFFD)} pe plus"]


BNR_HEADLINE = f"Pre{S_CEDILLA}edintele BNR: dobânda rămâne stabilă"
BNR_COMMA = f"Pre{S_COMMA}edintele BNR: dobânda rămâne stabilă"


@pytest.mark.parametrize("declared, headline, expected", [
    ("windows-1250", BNR_HEADLINE.encode("cp1250"), BNR_COMMA),
    ("windows-1252", "Café Zürich opens".encode("cp1252"), "Café Zürich opens"),
])
def test_a_byte_the_declared_encoding_lacks_does_not_turn_a_feed_into_utf8_mojibake(declared, headline, expected):
    # 0x81 exists in neither windows-1250 nor windows-1252. feedparser then falls back to another single-byte encoding
    # and reads every other letter right; the UTF-8 repair, meant for UTF-8 feeds, would turn them all into U+FFFD.
    body = feed_bytes(declared, headline, b"Leul \x81 pe plus")
    items = news.fetch_feed("https://www.zf.ro/rss", "Ziarul Financiar", fetch=FakeFetch(default=body), now=NOW)
    assert len(items) == 2 and items[0]["title"] == expected


def test_a_damaged_feed_that_still_yields_items_is_logged_as_a_warning(caplog):
    whole = rss(rss_item(title="First story", link="https://news.example.test/1"),
                rss_item(title="Second story", link="https://news.example.test/2"))
    cut = whole[: -len(b"</channel></rss>")]
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        items = news.fetch_feed(CNBC_URL, "CNBC", fetch=FakeFetch({CNBC_URL: cut}), now=NOW)
    assert len(items) == 2
    (record,) = warnings_of(caplog)
    assert "CNBC" in record.getMessage() and "damaged" in record.getMessage()


ANGLE_FREE = re.compile(r"</?[A-Za-z][^<>]*>")


@pytest.mark.parametrize("raw, expected", [
    ("Fed &lt;img&lt;b&gt;src=x onerror=alert(1)&gt; holds", "Fed holds"),
    ("Fed &lt;scr&lt;i&gt;ipt&gt;alert(1)&lt;/scr&lt;i&gt;ipt&gt; holds", "Fed alert(1) holds"),
    ("&amp;lt;b&amp;gt;double&amp;lt;/b&amp;gt; encoded", "double encoded"),
])
def test_markup_that_only_appears_once_the_inner_tags_are_gone_is_stripped_too(raw, expected):
    assert one_item(rss(rss_item(title=raw)))["title"] == expected


def test_markup_nested_deeper_than_any_real_title_leaves_no_angle_brackets(monkeypatch):
    passes: list[int] = []
    real = news._TAG_RE

    class CountingRegex:
        def sub(self, repl, text):
            passes.append(len(text))
            return real.sub(repl, text)

    monkeypatch.setattr(news, "_TAG_RE", CountingRegex())
    title = one_item(rss(rss_item(title="Fed " + "&lt;a" * 50 + "&gt;" * 50 + " holds")))["title"]
    assert "<" not in title and ">" not in title and title.startswith("Fed") and title.endswith("holds")
    assert len(passes) == 8                                      # bounded: it does not loop 50 times


def test_a_huge_nest_of_tags_is_cut_down_before_it_is_worked_on(monkeypatch):
    passes: list[int] = []
    real = news._TAG_RE

    class CountingRegex:
        def sub(self, repl, text):
            passes.append(len(text))
            return real.sub(repl, text)

    monkeypatch.setattr(news, "_TAG_RE", CountingRegex())
    title = one_item(rss(rss_item(title="Fed holds " + "&lt;a" * 5000 + "&gt;" * 5000)))["title"]
    assert title.startswith("Fed holds") and ANGLE_FREE.search(title) is None and len(title) <= 300
    assert len(passes) <= 8 and max(passes) <= 2000              # never more than the first 2,000 characters are looked at


def test_control_bidi_and_zero_width_characters_are_removed_from_titles():
    # raw characters. html.unescape already drops control characters that come as &#7; and the like, and feedparser
    # turns raw C1 controls into their windows-1252 look-alikes, so DEL is the control character that really arrives
    raw = ("Del" + chr(0x7F) + "ete|Apple " + chr(0x202E) + "slla" + chr(0x202C) + " stock|"
           "Zero" + chr(0x200B) + "width|bom" + chr(0xFEFF) + "mark|soft" + chr(0x00AD) + "hyphen")
    title = one_item(rss(rss_item(title=raw)))["title"]
    assert title == "Delete|Apple slla stock|Zerowidth|bommark|softhyphen"


def test_other_whitespace_characters_still_become_one_plain_space():
    raw = "a" + chr(0xA0) + "b" + chr(0x2003) + "c&amp;#9;d&amp;#10;e" + chr(0x2028) + "f"
    assert one_item(rss(rss_item(title=raw)))["title"] == "a b c d e f"


def test_a_long_title_is_cut_at_300_characters_with_an_ellipsis():
    title = one_item(rss(rss_item(title="x" * 400)))["title"]
    assert title == "x" * 299 + "…" and len(title) == 300
    assert one_item(rss(rss_item(title="y" * 300)))["title"] == "y" * 300      # exactly 300 is left alone


def test_a_long_google_title_loses_its_publisher_before_it_is_cut():
    xml = rss(rss_item(title="z" * 400 + " - Example Wire", extra='<source url="https://w.test">Example Wire</source>'))
    item = one_item(xml, source="Google News", url=GOOGLE_URL)
    assert item["title"] == "z" * 299 + "…" and item["source"] == "Example Wire via Google News"


def test_a_publisher_name_is_cut_at_100_characters():
    xml = rss(rss_item(title="Headline - " + "P" * 150, extra='<source url="https://w.test">' + "P" * 150 + "</source>"))
    item = one_item(xml, source="Google News", url=GOOGLE_URL)
    assert item["title"] == "Headline" and item["source"] == "P" * 99 + "… via Google News"


@pytest.mark.parametrize("raw", ["http://:80/x", "https://@/x", "https://user@:443/x", "https:\\\\evil.test/x"])
def test_a_link_without_a_real_host_becomes_none(raw):
    assert one_item(rss(rss_item(link=raw)))["link"] is None


@pytest.mark.parametrize("raw", [
    "https://user@news.example.test/a", "https://news.example.test:8443/a", "https://[::1]/a", "https://[::1]:8443/a",
])
def test_a_link_with_a_user_a_port_or_an_ipv6_host_is_kept(raw):
    assert one_item(rss(rss_item(link=raw)))["link"] == raw


def test_characters_that_could_break_out_of_an_attribute_are_percent_encoded_in_a_link():
    raw = "https://x.test/a b&quot;c&apos;d&lt;e&gt;f&#160;g"
    assert one_item(rss(rss_item(link=raw)))["link"] == "https://x.test/a%20b%22c%27d%3Ce%3Ef%C2%A0g"


def test_a_link_that_is_absurdly_long_becomes_none():
    assert one_item(rss(rss_item(link="https://news.example.test/" + "a" * 3000)))["link"] is None
    assert one_item(rss(rss_item(link="https://news.example.test/" + "a" * 2000)))["link"] is not None


@pytest.mark.parametrize("zone, utc", [
    ("EET", "14:30"), ("EEST", "13:30"), ("CET", "15:30"), ("CEST", "14:30"), ("WET", "16:30"), ("WEST", "15:30"),
    ("EST", "21:30"), ("GMT", "16:30"), ("+0200", "14:30"),
])
def test_european_time_zone_names_in_a_pubdate_are_read_as_what_they_are(zone, utc):
    item = one_item(rss(rss_item(pub=f"Mon, 07 Dec 2026 16:30:00 {zone}")))
    assert item["t"] == f"2026-12-07T{utc}:00Z"


# ========================================================== hardening: groups, quotas, queries, budget details

def test_collect_tags_every_item_with_the_group_of_its_feed():
    routes = {CNBC_URL: fixture("rss_cnbc.xml"), news.yahoo_feed("AAPL"): fixture("rss_yahoo_aapl.xml"),
              news.google_feed("Nvidia stock"): fixture("rss_google_news.xml")}
    items = news.collect(["AAPL"], 0, NAMES, ["NVDA"], fetch=FakeFetch(routes), now=NOW)
    assert Counter(it["group"] for it in items) == {"general": 5, "held": 6, "yahoo": 5}
    for it in items:
        assert it["group"] == {"CNBC": "general", "Yahoo Finance": "yahoo"}.get(it["source"], "held")
        assert ("feed_symbol" in it) == (it["group"] == "yahoo")         # only Yahoo items remember a feed symbol
        assert (it["symbols"] == ["NVDA"]) == (it["group"] == "held")     # and only held-position items carry symbols


def test_the_items_of_one_feed_do_not_share_a_symbol_list():
    fetch = FakeFetch({news.google_feed("Nvidia stock"): fixture("rss_google_news.xml")})
    items = news.collect([], 0, NAMES, ["NVDA"], fetch=fetch, now=NOW)
    items[0]["symbols"].append("ZZZ")
    assert all(it["symbols"] == ["NVDA"] for it in items[1:])


def test_every_feed_of_a_run_is_stamped_with_the_same_fetch_time(monkeypatch):
    ticks = (NOW + timedelta(seconds=n) for n in range(1000))
    real = news._as_utc
    monkeypatch.setattr(news, "_as_utc", lambda now: next(ticks) if now is None else real(now))
    undated = fixture("rss_crafted_nodates.xml")
    fetch = FakeFetch({CNBC_URL: undated, news.GENERAL_FEEDS["MarketWatch"]: undated})
    items = news.collect([], 0, {}, [], fetch=fetch)                    # now=None: the run reads the clock itself
    assert len(items) == 10 and len({it["t"] for it in items}) == 1


def test_a_cut_error_text_does_not_end_in_a_space_before_the_ellipsis():
    errors: list[dict] = []
    failure = RuntimeError("x" * 158 + " " + "y" * 50)                    # the cut falls right after the space
    news.collect([], 0, {}, [], fetch=FakeFetch(failures={CNBC_URL: failure}), now=NOW, errors=errors)
    assert errors[0]["error"] == "RuntimeError: " + "x" * 158 + "…"


def test_cutting_the_google_suffix_leaves_no_trailing_space():
    assert news._strip_publisher("Acme  - Example Wire", "Example Wire") == "Acme"      # the publisher is known
    assert news._strip_publisher("Acme  - Someone Else", "Example Wire") == "Acme"      # it is not: the last ' - ' goes


def test_merge_sends_a_copy_to_the_twin_that_claimed_its_title_first():
    b = story("Shared headline", at(hours=5), link="https://b.example.test/1")
    a = story("Another headline", at(hours=4), link="https://a.example.test/1")
    c = story("Shared headline", at(hours=3), link="https://a.example.test/1")      # a's id, b's title
    d = story("Shared headline", at(hours=2), link="https://d.example.test/1", symbols=["ZZZ"])
    merged = {item["id"]: item for item in news.merge([b, a], [c, d], now=NOW)}
    assert merged[b["id"]]["symbols"] == ["ZZZ"] and merged[a["id"]]["symbols"] == []


@pytest.mark.parametrize("cls, suffix", [
    ("stock_us", "stock"), ("stock_eu", "stock"), ("stock_ro", "stock"), ("etf", "stock"),
    ("crypto", "price"), ("commodity", "price"), ("forex", "exchange rate"), ("index", "index"),
    ("something_new", "stock"),
])
def test_collect_words_the_google_query_after_the_class_of_the_instrument(cls, suffix):
    fetch = FakeFetch()
    news.collect([], 0, {"X": "Name"}, ["X"], fetch=fetch, now=NOW, classes={"X": cls})
    assert urls_with(fetch, GOOGLE_PREFIX) == [news.google_feed(f"Name {suffix}")]


def test_without_a_class_the_google_query_still_ends_in_stock():
    fetch = FakeFetch()
    news.collect([], 0, NAMES, ["NVDA", "BTC-USD"], fetch=fetch, now=NOW)
    news.collect([], 0, NAMES, ["NVDA", "BTC-USD"], fetch=fetch, now=NOW, classes={"OTHER": "crypto"})
    assert urls_with(fetch, GOOGLE_PREFIX) == [news.google_feed("Nvidia stock"), news.google_feed("BTC-USD stock")] * 2


def test_a_class_aware_query_falls_back_to_the_symbol_when_the_name_is_unknown():
    fetch = FakeFetch()
    news.collect([], 0, {}, ["EURUSD=X", "^GSPC"], fetch=fetch, now=NOW, classes={"EURUSD=X": "forex", "^GSPC": "index"})
    assert urls_with(fetch, GOOGLE_PREFIX) == [news.google_feed("EURUSD=X exchange rate"), news.google_feed("^GSPC index")]


def test_the_classes_argument_is_optional():
    assert inspect.signature(news.collect).parameters["classes"].default is None


LONG_HEADLINE = ("Federal Reserve officials signal they are prepared to hold interest rates steady "
                 "well into next year and beyond")


def test_merge_treats_long_headlines_with_the_same_first_100_characters_as_one_story():
    assert len(LONG_HEADLINE) > 100
    one = story(LONG_HEADLINE + " as inflation cools, Reuters reports", at(hours=3), link="https://one.example.test/s")
    two = story(LONG_HEADLINE + " - full story and analysis for investors", at(hours=2), link="https://two.example.test/s")
    (kept,) = news.merge([one], [two], now=NOW)
    assert kept["id"] == one["id"]                                      # the earliest copy


def test_merge_keeps_long_headlines_that_differ_inside_the_first_100_characters():
    one = story(LONG_HEADLINE + " as inflation cools", at(hours=3), link="https://one.example.test/s")
    two = story(LONG_HEADLINE.replace("steady", "higher") + " as inflation cools", at(hours=2),
                link="https://two.example.test/s")
    assert len(news.merge([one], [two], now=NOW)) == 2


def test_merge_matches_a_headline_cut_just_before_a_space_at_the_100th_character():
    long = story("a" * 99 + " tail words that only one of the two feeds prints", at(hours=3),
                 link="https://one.example.test/s")
    cut = story("a" * 99, at(hours=2), link="https://two.example.test/s")
    assert len(news.merge([long], [cut], now=NOW)) == 1


def test_merge_matches_a_headline_cut_at_100_characters_against_its_longer_copy():
    full = story(LONG_HEADLINE + " as inflation cools", at(hours=3), link="https://one.example.test/s")
    cut = story(LONG_HEADLINE[:100], at(hours=2), link="https://two.example.test/s")
    assert len(news.merge([full], [cut], now=NOW)) == 1


def grouped(prefix: str, group: str, count: int, first_minute: int) -> list[dict]:
    """`count` items of one group, published from `first_minute` minutes ago on, a minute apart (the first is newest)."""
    return [{**story(f"{prefix} headline {i}", at(minutes=first_minute + i)), "group": group} for i in range(count)]


def groups_of(items: list[dict]) -> Counter:
    return Counter(item.get("group") for item in items)


def test_merge_keeps_the_per_group_quotas_when_the_list_overflows():
    general = grouped("General", "general", 300, 0)                     # the newest of all
    held = grouped("Held", "held", 100, 1000)
    yahoo = grouped("Yahoo", "yahoo", 100, 2000)                        # the oldest
    merged = news.merge([], general + held + yahoo, now=NOW)
    assert len(merged) == 200 and groups_of(merged) == {"general": 90, "held": 60, "yahoo": 50}
    for group, quota in (("general", 90), ("held", 60), ("yahoo", 50)):  # and within a group the newest ones win
        assert {it["title"] for it in merged if it["group"] == group} == \
            {f"{group.capitalize()} headline {i}" for i in range(quota)}
    times = [it["t"] for it in merged]
    assert times == sorted(times, reverse=True)


def test_unused_quota_flows_to_the_other_groups():
    merged = news.merge([], grouped("General", "general", 300, 0) + grouped("Held", "held", 10, 1000), now=NOW)
    assert groups_of(merged) == {"general": 190, "held": 10}
    merged = news.merge([], grouped("Yahoo", "yahoo", 300, 0) + grouped("Held", "held", 10, 1000), now=NOW)
    assert groups_of(merged) == {"yahoo": 190, "held": 10}


def test_the_quotas_do_not_apply_while_everything_fits():
    items = grouped("General", "general", 150, 0) + grouped("Held", "held", 30, 500) + grouped("Yahoo", "yahoo", 20, 900)
    assert groups_of(news.merge([], items, now=NOW)) == {"general": 150, "held": 30, "yahoo": 20}


def test_the_quotas_scale_with_max_items():
    items = grouped("General", "general", 100, 0) + grouped("Held", "held", 100, 500) + grouped("Yahoo", "yahoo", 100, 900)
    assert groups_of(news.merge([], items, max_items=20, now=NOW)) == {"general": 9, "held": 6, "yahoo": 5}


def test_items_without_a_known_group_count_as_general():
    plain = [story(f"Plain headline {i}", at(minutes=i)) for i in range(150)]                      # no group at all
    odd = [{**story(f"Odd headline {i}", at(minutes=150 + i)), "group": "weird"} for i in range(150)]
    merged = news.merge([], plain + odd + grouped("Yahoo", "yahoo", 100, 1000), now=NOW)
    # as general items they share 90 + the room that is left; counted as yahoo they would crowd the real yahoo items out
    assert len(merged) == 200 and groups_of(merged)["yahoo"] == 50
    assert {it["title"] for it in merged if it.get("group") != "yahoo"} == {f"Plain headline {i}" for i in range(150)}


def test_a_story_seen_in_several_groups_counts_toward_the_most_protected_one():
    link = "https://news.example.test/shared"
    general = {**story("Shared story", at(hours=5), link=link), "group": "general"}
    held = {**story("Shared story", at(hours=3), link=link, symbols=["NVDA"]), "group": "held"}
    yahoo = {**story("Shared story", at(hours=2), link=link), "group": "yahoo"}
    (kept,) = news.merge([general], [held, yahoo], now=NOW)
    assert kept["group"] == "held" and kept["symbols"] == ["NVDA"] and kept["t"] == general["t"]
    early_yahoo = {**yahoo, "t": at(hours=6)}
    (kept,) = news.merge([early_yahoo], [general], now=NOW)
    assert kept["group"] == "general" and kept["t"] == early_yahoo["t"]
    (kept,) = news.merge([general, early_yahoo], [], now=NOW)
    assert kept["group"] == "general"


def test_a_story_that_only_one_copy_has_a_group_for_keeps_that_group():
    grouped_copy = {**story("Shared story", at(hours=3), link="https://news.example.test/s"), "group": "held"}
    plain_copy = story("Shared story", at(hours=5), link="https://news.example.test/s")      # older data: no group
    (kept,) = news.merge([plain_copy], [grouped_copy], now=NOW)
    assert kept["group"] == "held"


def test_the_budget_error_says_which_sources_were_skipped_and_cuts_a_long_list(clock):
    watch = [f"S{i}" for i in range(200)]                               # slot 0: 50 Yahoo feeds
    errors: list[dict] = []
    news.collect(watch, 0, {}, [], fetch=SlowFetch(clock, 100), now=NOW, errors=errors)    # CNBC alone burns 90 s
    (entry,) = errors
    assert entry["error"].startswith("BudgetExceeded: 90 s used up, skipped 56 of 57 sources: MarketWatch, Investing.com, "
                                     "Federal Reserve, BCE, Cointelegraph, Ziarul Financiar, Yahoo Finance (S0, S4, S8")
    assert entry["error"].endswith("…") and len(entry["error"]) <= 270


def test_a_source_that_takes_longer_than_the_timeout_is_warned_about(clock, caplog):
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        news.collect([], 0, {}, [], fetch=SlowFetch(clock, 16), now=NOW, budget_s=10_000)
    slow = warnings_of(caplog)
    assert len(slow) == len(GENERAL_URLS)
    assert "CNBC" in slow[0].getMessage() and CNBC_URL in slow[0].getMessage() and "16 s" in slow[0].getMessage()


def test_a_source_that_takes_exactly_the_timeout_is_not_warned_about(clock, caplog):
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        news.collect([], 0, {}, [], fetch=SlowFetch(clock, 15), now=NOW, budget_s=10_000)
    assert warnings_of(caplog) == []


def test_a_slow_source_that_also_fails_is_warned_about_twice(clock, caplog, monkeypatch):
    monkeypatch.setattr(news, "GENERAL_FEEDS", {"CNBC": CNBC_URL})
    fetch = SlowFetch(clock, 16, failures={CNBC_URL: requests.exceptions.ReadTimeout("timed out")})
    with caplog.at_level(logging.WARNING, logger="trader.data.news"):
        news.collect([], 0, {}, [], fetch=fetch, now=NOW)
    messages = [record.getMessage() for record in warnings_of(caplog)]
    assert len(messages) == 2 and any("ReadTimeout" in m for m in messages) and any("16 s" in m for m in messages)
