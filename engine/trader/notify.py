"""Telegram alerts for the owner's phone.

Three independent pieces, so the radar can compose them and each can be tested alone:

* ``select_alerts``: which radar events deserve a message right now (importance, the owner's per-type switches, quiet
  hours, duplicates, an hourly cap, and not too old to be news). A stop on a held position is the exception to the
  night, the cap and the 90-minute age limit: it always reaches the owner, up to a day late. The function is pure: the
  caller sends the result and appends ``"id|iso"`` to its sent log for each event that really went out, so a failed
  send is simply picked up again by the next run, for as long as the event is still fresh. ``quiet_now`` answers
  whether it is night (the deep job sends its summary silently then).
* ``format_event`` / ``format_daily_summary``: Romanian messages in Telegram's HTML dialect. Numbers and dates come
  from ``trader.fmt``, so they read exactly as they do in the app.
* ``Telegram``: the sender. Sending never raises. The bot token is part of the request URL, so nothing here logs the
  real URL, an exception message that quotes it, or a traceback. Message texts and the chat id are never logged either:
  the repository is public, and so are its CI logs.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from trader import config, fmt

__all__ = ["Telegram", "select_alerts", "quiet_now", "format_event", "format_daily_summary"]

log = logging.getLogger(__name__)

API_ROOT = "https://api.telegram.org"
SEND_TIMEOUT_S = 10
MESSAGE_LIMIT = 4096                      # Telegram's limit on the visible text of a message (we hold the HTML to it)
ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
ENV_CHAT = "TELEGRAM_CHAT_ID"
CREDENTIALS_FILE = "telegram.json"        # {"token": "...", "chat_id": "..."} inside var/ (git-ignored)

# Radar event type -> the switch the owner sees in Setări. Only important/urgent events are ever sent.
PREF_GROUP = {
    "entry": "entry", "stop": "stop", "target": "target", "news": "news",
    "trend": "trend", "orb": "trend", "vwap": "trend",
    "move": "move", "volume": "move", "mood": "move",
    "event_soon": "event", "event_reaction": "event",
    "prov": "stop",      # a held symbol's provisional verdict turned VINDE (or its score fell): guards a position, like stop
}
ALERT_TYPES = ("entry", "stop", "target", "move", "news", "event", "trend")      # the switches themselves
DEFAULT_QUIET = ("00:00", "07:00")                                              # Bucharest time
_RANK = {"urgent": 0, "important": 1}                                           # severities that are sent, best first
_HOUR = timedelta(hours=1)
_FAR_FUTURE = datetime.max.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------ small helpers

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _tz() -> ZoneInfo:
    return ZoneInfo(config.TZ_DISPLAY)


def _utc(dt: datetime) -> datetime:
    """The same instant as a plain datetime in UTC (a naive one is taken as UTC). Plain on purpose: two datetimes that
    share one ZoneInfo subtract as wall-clock times, an hour off inside a daylight-saving fold, and a pandas Timestamp
    brings nanoseconds, warnings and a narrower range of years."""
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    u = aware.astimezone(timezone.utc)
    return datetime(u.year, u.month, u.day, u.hour, u.minute, u.second, u.microsecond, tzinfo=timezone.utc)


def _parse_iso(value) -> datetime | None:
    """A point in time as a plain aware UTC datetime, or None when `value` is not one. Accepts ISO-8601 text ('...Z' and
    offsets included) and datetimes, pandas Timestamps among them; a value with no zone is taken as UTC."""
    try:
        if isinstance(value, datetime):
            return None if value != value else _utc(value)             # pandas NaT is a datetime that is not equal to itself
        if isinstance(value, str):
            return _utc(datetime.fromisoformat(value.strip()))
    except (ValueError, OverflowError):                                # unreadable text, or a year UTC cannot hold
        pass
    return None


def _clock(now) -> datetime:
    """`now` as a plain UTC datetime. A naive clock reading is refused with a ValueError: it could be UTC or Bucharest
    time, and a wrong guess would wake the owner at night or silence a stop alert."""
    if not isinstance(now, datetime):
        raise TypeError(f"now must be a datetime, not {type(now).__name__}")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return _utc(now)


def _esc(text) -> str:
    """Escape text for Telegram's HTML parse mode (the only three characters it insists on)."""
    return ("" if text is None else str(text)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _esc_attr(text) -> str:
    """Same, for a double-quoted attribute value."""
    return _esc(text).replace('"', "&quot;")


def _clip(text, limit: int) -> str:
    """Cut raw (unescaped) text to `limit` characters, at a word boundary when one is near, ending in an ellipsis."""
    text = "" if text is None else str(text).strip()
    if len(text) <= limit:
        return text
    cut = text[: max(limit - 1, 0)]
    space = cut.rfind(" ")
    if space >= limit * 0.6:
        cut = cut[:space]
    return cut.rstrip() + "…"


# ------------------------------------------------------------------------------------------ choosing what to send

def _minutes_of_day(value, default: str) -> int:
    """'07:30' -> 450. Anything unreadable falls back to `default` (a quiet night beats a missing one)."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", value) if isinstance(value, str) else None
    if m is None or int(m[1]) > 23 or int(m[2]) > 59:
        m = re.fullmatch(r"(\d{2}):(\d{2})", default)
    return int(m[1]) * 60 + int(m[2])


def _in_quiet_hours(local: datetime, prefs: dict) -> bool:
    start = _minutes_of_day(prefs.get("quiet_from"), DEFAULT_QUIET[0])
    end = _minutes_of_day(prefs.get("quiet_to"), DEFAULT_QUIET[1])
    if start == end:                                    # no quiet hours
        return False
    minute = local.hour * 60 + local.minute
    return start <= minute < end if start < end else (minute >= start or minute < end)     # may cross midnight


def quiet_now(prefs: dict, now: datetime) -> bool:
    """True when `now` is inside the owner's quiet hours: the Bucharest-time window of `prefs` ("quiet_from",
    "quiet_to"; the defaults when missing or unreadable; no quiet hours when the two are equal), the very window
    `select_alerts` uses. The nightly summary goes out without a sound when this is True:
    `telegram.send(text, silent=quiet_now(prefs, now))`. `now` must be timezone-aware (ValueError otherwise). The master
    switch is not looked at: whether to send at all is the caller's decision."""
    prefs = prefs if isinstance(prefs, dict) else {}
    return _in_quiet_hours(_clock(now).astimezone(_tz()), prefs)


def _allowed_groups(types) -> set[str]:
    """The pref groups the owner has switched on. No list (missing, or not a list) means all of them. Whatever in the list
    is not text is ignored, so a mangled settings document cannot stop the radar."""
    if isinstance(types, (list, tuple, set, frozenset)):
        return {t for t in types if isinstance(t, str)}
    return set(ALERT_TYPES)


def _read_sent_log(sent_log, now: datetime) -> tuple[set[str], int]:
    """Entries are 'id|iso'. Returns the ids seen so far and how many were sent within the last hour."""
    ids: set[str] = set()
    recent = 0
    for entry in sent_log or ():
        if not isinstance(entry, str) or not entry:
            continue
        event_id, sep, stamp = entry.rpartition("|")          # ids hold ':' but the stamp never holds '|'
        if not sep:
            ids.add(entry)
            continue
        ids.add(event_id)
        sent_at = _parse_iso(stamp)
        if sent_at is not None and now - sent_at < _HOUR:     # a stamp in the future counts as recent
            recent += 1
    return ids, recent


def select_alerts(events: list[dict], prefs: dict, sent_log: list[str], now: datetime,
                  max_per_hour: int = 6, max_age_min: int | None = 90,
                  max_age_urgent_min: int | None = 1440) -> list[dict]:
    """The events to send now, most urgent first, then oldest first.

    * `prefs` is the owner's alert settings ({"telegram", "quiet_from", "quiet_to", "types"}); a missing key means
      its default (on, 00:00-07:00, every type), so an owner who never saved settings still gets alerts.
    * Only severity important/urgent whose pref group (see PREF_GROUP) is switched on.
    * A held stop is an urgent `stop` event on a position the owner holds. Only an explicit `held: false` says the owner
      does not hold it; an event with no `held` key, or with null, 0 or text there, counts as held (the radar may not
      know, and a lost stop alert for a real position costs far more than one extra message).
    * Quiet hours are Bucharest time and may cross midnight (equal bounds: none). During them only a held stop gets
      through, and the owner's type switches still apply to it.
    * An id already in `sent_log` ('id|iso' entries) is skipped, as is an event without an id (it could never be
      deduplicated). The same id twice in `events` is sent once: the more urgent copy, then a held one (a held stop, or
      an event with `held: true`) over a copy that is not held, then the older one.
    * At most `max_per_hour` messages per hour, counting the `sent_log` entries stamped within the last 60 minutes. A held
      stop is never blocked by that cap: held stops use up its room first and always go out, so a call returns at most
      max(room, number of held stops) events.
    * An event whose `t` is more than `max_age_min` minutes before `now` is dropped, and so is one whose `t` cannot be
      read; None turns the limit off. An event held back by quiet hours, the cap or a switched-off type must not go out
      hours later as if it were news. An event dated after `now` counts as fresh.
    * A held stop follows `max_age_urgent_min` (a day by default) instead of `max_age_min`, with the same rules for None
      and for an unreadable `t`. A stop hit on a position the owner holds must still reach the owner when the radar ran
      late, for example after a delayed scheduled run.
    * `now` must be timezone-aware (ValueError otherwise). Event fields of the wrong kind (an id, type or severity that is
      not text, a `types` list holding lists) never raise: that event, or that entry, is skipped.

    Nothing is modified. The caller appends 'id|now_iso' for each event it manages to send.
    """
    now = _clock(now)                                       # first: a naive clock is a bug whatever the switches say
    prefs = prefs if isinstance(prefs, dict) else {}
    if not prefs.get("telegram", True):
        return []
    allowed = _allowed_groups(prefs.get("types"))
    quiet = _in_quiet_hours(now.astimezone(_tz()), prefs)
    seen, recent = _read_sent_log(sent_log, now)
    max_age = None if max_age_min is None else timedelta(minutes=max_age_min)
    max_age_urgent = None if max_age_urgent_min is None else timedelta(minutes=max_age_urgent_min)

    candidates = []                                         # (rank, not held, time, input position, held stop?, event)
    for index, e in enumerate(events or ()):
        if not isinstance(e, dict):
            continue
        event_id, severity, kind = e.get("id"), e.get("severity"), e.get("type")
        if not (isinstance(event_id, str) and event_id and isinstance(severity, str) and isinstance(kind, str)):
            continue
        if event_id in seen or severity not in _RANK or PREF_GROUP.get(kind) not in allowed:
            continue
        held_stop = severity == "urgent" and kind == "stop" and e.get("held", True) is not False
        limit = max_age_urgent if held_stop else max_age
        happened = _parse_iso(e.get("t"))
        if limit is not None and (happened is None or now - happened > limit):
            continue
        if quiet and not held_stop:
            continue
        owned = held_stop or e.get("held") is True
        candidates.append((_RANK[severity], not owned, happened or _FAR_FUTURE, index, held_stop, e))
    candidates.sort(key=lambda c: c[:4])                    # a held copy beats an older copy that is not held

    chosen, ids = [], set()                                 # one message per id, after sorting: the best copy wins
    for c in candidates:
        if c[5]["id"] not in ids:
            ids.add(c[5]["id"])
            chosen.append(c)
    chosen.sort(key=lambda c: (c[0], c[2], c[3]))           # delivery order: urgent first, then oldest first
    held = [c for c in chosen if c[4]]
    others = [c for c in chosen if not c[4]]
    room = max(0, max_per_hour - recent - len(held))
    return [c[5] for c in sorted(held + others[:room], key=lambda c: (c[0], c[2], c[3]))]


# ------------------------------------------------------------------------------------------ messages

_TITLE_MAX = 300
_TEXT_MAX = 3000
_URL_MAX = 1000
_LEVEL_MAX = 30
_MOOD_MAX = 500
_NAME_MAX = 60
_SYMBOL_MAX = 20
_TOP_PICKS = 3
_LINK_LABEL = "Deschide în TRADER"
_NO_PICKS_RO = "Azi nu e nicio oportunitate clară — e în regulă să stai deoparte."
_GENERIC_CLASS = "other"          # a pick row without its class still gets the class rule for prices, not whole cents


def _app_url(base_url, link=None) -> str | None:
    """`base_url` + '/' + `link` with no doubled slash; None when there is no usable base URL (then no link is shown:
    a bare '#/i/NVDA' is not a link Telegram can open)."""
    base = base_url.strip().rstrip("/") if isinstance(base_url, str) else ""
    if not base:
        return None
    if "://" not in base:
        base = "https://" + base                  # a pasted 'name.pages.dev' still works
    url = f"{base}/{(str(link) if link else '').strip().lstrip('/')}"
    if len(base) > _URL_MAX or not re.fullmatch(r"https?://[^\s/]+(?:/\S*)?", url):
        return None
    return url


def _link_line(url: str | None) -> str:
    return f'<a href="{_esc_attr(url)}">{_LINK_LABEL}</a>' if url else ""


def format_event(e: dict, base_url: str) -> str:
    """One radar event as a Telegram HTML message: bold title, text, link to the app. Texts are escaped.
    A title that is empty or only blanks falls back to the symbol, then to "Alertă TRADER" (Telegram refuses an empty
    bold entity, and the alert would never arrive). Short-term (rapid) events get a lightning-bolt prefix and a risk note
    in the title."""
    title = _clip(e.get("title_ro"), _TITLE_MAX) or _clip(e.get("symbol"), _TITLE_MAX) or "Alertă TRADER"
    if e.get("short_term"):
        title = f"⚡ {title} (rapid, risc mai mare)"
    lines = [f"<b>{_esc(title)}</b>"]
    text = _clip(e.get("text_ro"), _TEXT_MAX)
    if text:
        lines.append(_esc(text))
    link = _link_line(_app_url(base_url, e.get("link")))
    if link:
        lines.append(link)
    return "\n".join(lines)


def _pick_block(number: int, row: dict, suffix: str = "") -> str:
    symbol = _clip(row.get("s"), _SYMBOL_MAX)
    name = _clip(row.get("n"), _NAME_MAX)
    label = f"{name} ({symbol})" if name and name != symbol else symbol
    first = f"{number}. <b>{_esc(label)}</b>" + (f" {_esc(suffix)}" if suffix else "")
    if fmt.is_num(row.get("sc")):
        first += f" · scor {fmt.num(row['sc'], 0)}/100"
    plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
    cur, cls = row.get("cur"), row.get("c") or _GENERIC_CLASS
    parts = [f"{word} {fmt.money(plan.get(key), cur, cls)}"
             for word, key in (("intrare", "e"), ("stop", "s"), ("țintă", "t1")) if fmt.is_num(plan.get(key))]
    if fmt.is_num(row.get("rr")):
        parts.append(f"risc/câștig {fmt.rr(row['rr'])}")          # risk first: "1:2,2" is risking 1 to win 2.2
    if not parts:
        return first
    line = " · ".join(parts)
    return f"{first}\n{_esc(line[0].upper() + line[1:])}"


def format_daily_summary(latest: dict, base_url: str, suffixes: dict | None = None) -> str:
    """The message sent after the nightly deep scan: date (Bucharest), market mood, the top 3 buy picks with their
    plan, a link. `latest` is the deep scan's latest.json. `suffixes` maps a pick's symbol to a short note written
    right after its name (the deep job adds "(la XTB: doar CFD)" to a crypto pick). The message, tags and escapes
    included, is held to MESSAGE_LIMIT characters. That is stricter than Telegram needs, because its limit counts only
    the visible text (tags removed, entities decoded), so whatever passes here is accepted. Texts are clipped before
    they are escaped, and if the escaped message is still too long, whole picks are dropped from the end."""
    latest = latest if isinstance(latest, dict) else {}
    generated = _parse_iso(latest.get("generated_at"))
    title = "Rezumatul zilei" + (f" · {fmt.date_ro(generated)}" if generated else "")
    head = [f"<b>{_esc(title)}</b>"]
    mood = latest.get("mood") if isinstance(latest.get("mood"), dict) else {}
    level = _clip(mood.get("level"), _LEVEL_MAX)
    if level:
        head.append(f"Piața: <b>{_esc(level)}</b>")
    mood_text = _clip(mood.get("text_ro"), _MOOD_MAX)
    if mood_text:
        head.append(_esc(mood_text))

    top = latest.get("top") if isinstance(latest.get("top"), list) else []
    picks = [r for r in top if isinstance(r, dict) and r.get("v") == "B" and r.get("s")][:_TOP_PICKS]
    blocks = ["\n".join(head)]
    if picks:
        notes = suffixes if isinstance(suffixes, dict) else {}
        picks_blocks = [_pick_block(i, r, _clip(notes.get(r["s"]), _NAME_MAX)) for i, r in enumerate(picks, 1)]
        picks_blocks[0] = "<b>Top oportunități de cumpărare</b>\n" + picks_blocks[0]
        blocks += picks_blocks
    else:
        blocks.append(_NO_PICKS_RO)

    link = _link_line(_app_url(base_url))
    tail = [link] if link else []
    # Worst case without picks: ~2,800 characters of header + ~1,100 of link < 4,096, so only picks ever need to go.
    while len("\n\n".join(blocks + tail)) > MESSAGE_LIMIT and len(blocks) > 1:
        blocks.pop()
    return "\n\n".join(blocks + tail)


# ------------------------------------------------------------------------------------------ sending

_BOT_TOKEN_IN_TEXT = re.compile(r"bot\d+:[A-Za-z0-9_-]+")       # how a token looks inside a URL
# Every urllib3 module that logs. One of them, urllib3.connection, writes the request URL at WARNING level ("Failed to
# parse headers (url=...)") when a server sends a malformed header line; any of them may do so in another version.
_HTTP_LOGGERS = ("urllib3.connection", "urllib3.connectionpool", "urllib3.poolmanager", "urllib3.response",
                 "urllib3.util.retry", "urllib3.http2.connection", "urllib3.contrib.pyopenssl")


class _HideBotToken(logging.Filter):
    """requests/urllib3 write request paths ('POST /bot<token>/sendMessage', 'Failed to parse headers (url=...)') to their
    own logs, and the bot token is part of every such path. So the records of urllib3's loggers are rewritten on the way
    out: the message, and a traceback that quotes the token (kept as redacted text, while the live exception that holds
    the token is dropped from the record). A filter must never raise (the exception would surface inside urllib3), hence
    the blanket excepts."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
            hidden = _BOT_TOKEN_IN_TEXT.sub("bot<redacted>", text)
            if hidden != text:
                record.msg, record.args = hidden, ()
        except Exception:                               # noqa: BLE001
            pass
        try:
            if record.exc_text or record.exc_info:      # a handler prints this after the message
                trace = record.exc_text or logging.Formatter().formatException(record.exc_info)
                hidden_trace = _BOT_TOKEN_IN_TEXT.sub("bot<redacted>", trace)
                if hidden_trace != trace:               # handlers print exc_text whenever it is set; the live exception
                    record.exc_text, record.exc_info = hidden_trace, None       # still holds the token, so it goes
        except Exception:                               # noqa: BLE001
            pass
        return True


def _guard_http_logs() -> None:
    """Attach the filter to urllib3's loggers once (idempotent)."""
    for name in _HTTP_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, _HideBotToken) for f in logger.filters):
            logger.addFilter(_HideBotToken())


def _clean(value) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def _json_body(resp) -> dict:
    try:
        body = resp.json()
    except Exception:                                  # not JSON: an HTML error page, an empty body ...
        return {}
    return body if isinstance(body, dict) else {}


def _read_credentials(path: Path) -> tuple[str | None, str | None]:
    """(token, chat_id) from var/telegram.json; (None, None) when it is missing or unusable. Never raises, and never
    echoes the file's content."""
    try:
        raw = path.read_text(encoding="utf-8-sig")          # Notepad may add a BOM
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as exc:
        log.warning("Telegram: cannot read %s (%s); alerts stay off", path.name, type(exc).__name__)
        return None, None
    try:
        data = json.loads(raw)
    except ValueError:
        log.warning("Telegram: %s is not valid JSON; alerts stay off", path.name)
        return None, None
    token = data.get("token") if isinstance(data, dict) else None
    chat = data.get("chat_id") if isinstance(data, dict) else None
    if not isinstance(token, str) or isinstance(chat, bool) or not isinstance(chat, (str, int)):
        log.warning('Telegram: %s needs {"token": "...", "chat_id": "..."}; alerts stay off', path.name)
        return None, None
    return token, str(chat)


class Telegram:
    """The owner's bot. With no token or chat id it is disabled and `send` is a no-op that returns False."""

    def __init__(self, token: str | None, chat_id: str | None, session=None, now=_utcnow):
        self.token = _clean(token)
        self.chat_id = _clean(chat_id)
        self.session = session if session is not None else requests.Session()
        self.now = now                                  # injectable clock, kept so callers and tests share one

    @classmethod
    def from_env(cls, var_dir=config.VAR) -> "Telegram":
        """TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID when both are set (empty counts as unset: that is how GitHub passes a
        missing secret), else var/telegram.json {"token", "chat_id"}, else a disabled bot. The pair always comes from
        one place; a half-set environment is ignored (and reported by name)."""
        token = (os.environ.get(ENV_TOKEN) or "").strip()
        chat = (os.environ.get(ENV_CHAT) or "").strip()
        if token and chat:
            return cls(token, chat)
        if token or chat:
            log.warning("Telegram: %s and %s must both be set; ignoring the half-set environment",
                        ENV_TOKEN, ENV_CHAT)
        return cls(*_read_credentials(Path(var_dir) / CREDENTIALS_FILE))

    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def _redact(self, text: str) -> str:
        if self.token:
            text = text.replace(self.token, "<redacted>")
        return _BOT_TOKEN_IN_TEXT.sub("bot<redacted>", text)

    def send(self, text_html: str, silent: bool = False) -> bool:
        """POST the message (parse_mode HTML, no link preview). With `silent` Telegram delivers it without a sound or a
        vibration (disable_notification), as the nightly summary should be during quiet hours (see `quiet_now`). True
        only when Telegram accepted it. Never raises: failures are logged (with a redacted URL, a status and Telegram's
        own description) and give False. No retry: the caller leaves the event out of its sent log, so the next radar run
        tries again."""
        if not self.enabled():
            log.debug("Telegram: not configured, message skipped")
            return False
        if not isinstance(text_html, str) or not text_html.strip():
            log.debug("Telegram: empty message skipped")
            return False
        _guard_http_logs()
        url = f"{API_ROOT}/bot{self.token}/sendMessage"
        shown = f"{API_ROOT}/bot<redacted>/sendMessage"
        payload = {"chat_id": self.chat_id, "text": text_html, "parse_mode": "HTML", "disable_web_page_preview": True}
        if silent:
            payload["disable_notification"] = True
        try:
            resp = self.session.post(url, json=payload, timeout=SEND_TIMEOUT_S)
        except Exception as exc:                        # noqa: BLE001 - network, TLS, a broken session: all just "not sent"
            log.warning("Telegram: POST %s failed: %s: %s", shown, type(exc).__name__, self._redact(str(exc))[:300])
            return False
        status = getattr(resp, "status_code", None)
        body = _json_body(resp)
        if isinstance(status, int) and 200 <= status < 300 and body.get("ok") is not False:
            log.debug("Telegram: message sent")
            return True
        reason = body.get("description")
        log.warning("Telegram: POST %s -> HTTP %s%s", shown, status,
                    f" ({self._redact(reason)[:200]})" if isinstance(reason, str) and reason else "")
        return False
