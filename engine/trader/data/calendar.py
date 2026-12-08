"""Macro calendar and earnings: the data behind the calendar and earnings views of the live layer.

* ForexFactory weekly JSON    -> ``fetch_week``: normalized events, explained from ``knowledge/events.json``.
* Nasdaq earnings calendar    -> ``nasdaq_earnings`` / ``earnings_window``: US reports in the next two weeks.
* yfinance ``Ticker.calendar``-> ``yf_next_earnings``: the next report date of EU/RO names.
* ``measure_reaction``        : the market move after an event, measured on 15m bars (the feed carries no actuals).

Network code takes an injectable ``fetch`` (default ``http_get_json``). The entry points the radar calls never raise
because a source failed: they log through ``logging`` and return an empty result.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import pandas as pd
import requests

try:                                   # a declared dependency; a broken install must not break the calendar import
    import yfinance as yf
except Exception:                      # pragma: no cover
    yf = None

log = logging.getLogger(__name__)

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")
TIMEOUT_S = 15
_EVENTS_PATH = Path(__file__).resolve().parents[1] / "knowledge" / "events.json"


# ------------------------------------------------------------------------------------------------ http

def http_get_json(url, headers=None):
    """GET `url` and return the decoded JSON. Raises on network errors, non-2xx statuses and invalid JSON."""
    merged = {"User-Agent": BROWSER_UA, "Accept": "application/json"}
    merged.update(headers or {})
    response = requests.get(url, headers=merged, timeout=TIMEOUT_S, verify=True)
    response.raise_for_status()
    return response.json()


# ------------------------------------------------------------------------------------- knowledge matching

@functools.lru_cache(maxsize=1)
def load_events() -> list[dict]:
    """The macro-event knowledge base (engine/trader/knowledge/events.json), read once. Treat it as read-only."""
    return json.loads(_EVENTS_PATH.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=None)
def _rx(pattern: str) -> re.Pattern:
    """Each knowledge pattern is compiled once, case-insensitively."""
    return re.compile(pattern, re.I)


def _first_matching(entries: list[dict], title: str) -> dict | None:
    return next((e for e in entries if any(_rx(p).search(title) for p in e["match"])), None)


def match_event(events, title, currency):
    """The knowledge entry that explains an event, or None.

    The event's own currency decides first (file order), so a CAD "CPI y/y" never maps to the US entry. Entries
    with currency "ALL" follow as generic fallbacks.
    """
    return (_first_matching([e for e in events if e["currency"] == currency], title)
            or _first_matching([e for e in events if e["currency"] == "ALL"], title))


# ------------------------------------------------------------------------------------ ForexFactory week

IMPACT = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}       # unknown impact names count as 0
_KB_TEXT_FIELDS = ("name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro")


def _utc_iso(raw: str) -> str:
    """'2026-12-08T08:30:00-05:00' -> '2026-12-08T13:30:00Z'. A time without an offset is refused, not guessed."""
    stamp = datetime.fromisoformat(raw)
    if stamp.tzinfo is None:
        raise ValueError(f"no UTC offset in {raw!r}")
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _blank_to_none(value) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def _ff_id(title: str, feed_date: str, cur: str = "") -> str:
    return "ff-" + hashlib.sha1((title + feed_date + cur).encode("utf-8")).hexdigest()[:10]


class _FFRecord(NamedTuple):
    """A feed record that parsed: cleaned strings, the UTC time and the impact as a number."""
    title: str
    feed_date: str                      # the feed's own date string: the id is hashed from it
    cur: str
    t: str
    impact: int
    forecast: str | None
    previous: str | None


def _parse_ff(item: dict) -> _FFRecord:
    """One raw feed record, checked and cleaned. Raises when it has no usable title or date."""
    title, feed_date = item["title"], item["date"]
    if not isinstance(title, str) or not title.strip() or not isinstance(feed_date, str):
        raise ValueError("record has no usable title or date")
    title, feed_date = title.strip(), feed_date.strip()
    return _FFRecord(title, feed_date, str(item.get("country") or "").strip(), _utc_iso(feed_date),
                     IMPACT.get(str(item.get("impact") or "").strip(), 0),
                     _blank_to_none(item.get("forecast")), _blank_to_none(item.get("previous")))


def fetch_week(fetch=http_get_json) -> list[dict]:
    """This week's macro events from the ForexFactory feed, normalized and explained, sorted by UTC time.

    Keeps an event when its impact is Medium or High, or when it matches a knowledge entry (``kb`` and the Romanian
    texts come from that entry; all None otherwise). The id is ``"ff-" + sha1(title + date)[:10]`` over the feed's
    own title and date string. Records of different currencies that share title and time (CAD and USD "Trade
    Balance" at 08:30) would collide, so for those the currency joins the hash. That is decided over every record
    that parses, kept or not, so an id never changes because a twin record changes impact or gains a knowledge
    entry, and a record the feed repeats keeps its plain id. The feed has no "actual" column: the market reaction
    is measured from prices (``measure_reaction``).

    A failed fetch or an unusable payload gives [] and a warning (the radar then keeps its last good copy);
    a malformed record is skipped, the others are kept. If the knowledge lookup itself fails, the events are kept
    without an explanation.
    """
    try:
        raw = fetch(FF_URL)
    except Exception as exc:
        log.warning("ForexFactory calendar unavailable: %s", exc)
        return []
    if not isinstance(raw, list):
        log.warning("ForexFactory calendar: expected a list, got %s", type(raw).__name__)
        return []
    records = []
    for item in raw:
        try:
            records.append(_parse_ff(item))
        except Exception as exc:
            log.warning("ForexFactory calendar: skipped a malformed record (%s): %.120r", exc, item)
    sharing: dict[str, set] = {}                                    # plain id -> the distinct records that hash to it
    for r in records:
        sharing.setdefault(_ff_id(r.title, r.feed_date), set()).add((r.title, r.feed_date, r.cur))
    knowledge = load_events()
    out, seen = [], set()
    for r in records:
        try:
            entry = match_event(knowledge, r.title, r.cur)
        except Exception as exc:
            log.warning("ForexFactory calendar: knowledge lookup failed for %r (%s)", r.title, exc)
            entry = None
        if r.impact < 2 and entry is None:
            continue
        plain = _ff_id(r.title, r.feed_date)
        event_id = plain if len(sharing[plain]) == 1 else _ff_id(r.title, r.feed_date, r.cur)
        if event_id in seen:                                        # the very same record listed twice
            continue
        seen.add(event_id)
        event = {"id": event_id, "t": r.t, "title": r.title, "cur": r.cur, "impact": r.impact,
                 "forecast": r.forecast, "previous": r.previous, "kb": entry["key"] if entry else None}
        for field in _KB_TEXT_FIELDS:
            event[field] = entry[field] if entry else None
        out.append(event)
    out.sort(key=lambda e: e["t"])                                  # ISO UTC strings sort chronologically; stable
    return out


# ------------------------------------------------------------------------------------- Nasdaq earnings

NASDAQ_URL = "https://api.nasdaq.com/api/calendar/earnings"
NASDAQ_HEADERS = {"Accept": "application/json", "Origin": "https://www.nasdaq.com",
                  "Referer": "https://www.nasdaq.com/", "User-Agent": BROWSER_UA}
_TIME_CODES = {"time-after-hours": "amc", "time-pre-market": "bmo"}    # anything else (not supplied...) -> ""


def _as_date(value) -> date:
    return value.date() if isinstance(value, datetime) else value


_EPS_NUMBER = re.compile(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+")


def _parse_eps(raw) -> float | None:
    """'$1.85' -> 1.85, '($0.12)' -> -0.12, '-$0.12' -> -0.12, '$0' -> 0.0.

    A minus counts only as the very first character or as the parentheses around the amount, so "1-2", "$-1" and
    "(-1)" are not amounts. An empty, 'N/A' or otherwise unreadable value gives None.
    """
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            return float(raw) if math.isfinite(raw) else None
        except OverflowError:                                       # an integer too large for a float
            return None
    if not isinstance(raw, str):
        return None
    text, negative = raw.strip(), False
    if text.startswith("-"):                                        # a leading sign: "-$0.12"
        negative, text = True, text[1:].lstrip()
    text = text.removeprefix("$").lstrip()                          # the currency symbol: "$1.85", "$(0.12)"
    if text.startswith("(") and text.endswith(")"):                 # parentheses mean negative: "($0.12)"
        if negative:
            return None
        negative, text = True, text[1:-1].strip().removeprefix("$").lstrip()
    if not _EPS_NUMBER.fullmatch(text):
        return None
    value = float(text.replace(",", ""))
    return (-value if negative else value) + 0.0                    # "+ 0.0" turns -0.0 into 0.0


def _nasdaq_row(row, iso: str) -> dict:
    """One API row as {symbol, name, date, time, eps_fc}. Raises ValueError when it has no usable symbol."""
    if not isinstance(row, dict):
        raise ValueError("not an object")
    symbol = row.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("no symbol")
    name, when = row.get("name"), row.get("time")
    return {"symbol": symbol.strip(), "name": name.strip() if isinstance(name, str) else "", "date": iso,
            "time": _TIME_CODES.get(when, "") if isinstance(when, str) else "",
            "eps_fc": _parse_eps(row.get("epsForecast"))}


def nasdaq_earnings(day: date, fetch=http_get_json) -> list[dict]:
    """US companies reporting on `day` (Nasdaq calendar): {symbol, name, date (ISO), time, eps_fc}.

    ``time`` is "amc" (after the close), "bmo" (before the open) or "" (not supplied or unreadable). ``eps_fc`` is
    the consensus EPS forecast as a float (negative when the API shows it in parentheses) or None. Weekends,
    holidays and quiet days come back with null rows: []. A row that cannot be used is skipped with a log line and
    never costs the rest of the day. A transport error is not swallowed here; ``earnings_window`` logs it and skips
    the day.
    """
    iso = _as_date(day).isoformat()
    payload = fetch(f"{NASDAQ_URL}?date={iso}", headers=dict(NASDAQ_HEADERS))
    data = payload.get("data") if isinstance(payload, dict) else None
    rows = data.get("rows") if isinstance(data, dict) else None
    out = []
    for row in rows if isinstance(rows, list) else []:
        try:
            out.append(_nasdaq_row(row, iso))
        except Exception as exc:
            log.warning("Nasdaq earnings %s: skipped a bad row (%s): %.80r", iso, exc, row)
    return out


MAX_CONSECUTIVE_FAILURES = 2         # earnings_window gives up after this many failed days in a row


def earnings_window(days: int = 14, fetch=http_get_json, today: date | None = None) -> list[dict]:
    """US earnings over the next `days` calendar days, today included (weekdays only): one row per symbol.

    A symbol reporting on several days keeps its earliest row. The result is sorted by (date, symbol). A day that
    cannot be fetched is logged and skipped, so a partial answer beats none. After two failed days in a row
    (``MAX_CONSECUTIVE_FAILURES``) the walk stops and returns what it has ([] when nothing): a stalled Nasdaq would
    otherwise hold the radar for up to 15 s per remaining day.
    """
    start = date.today() if today is None else _as_date(today)
    first: dict[str, dict] = {}
    failed_in_a_row = 0
    for offset in range(max(int(days), 0)):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:                                      # no US reports on weekends
            continue
        try:
            rows = nasdaq_earnings(day, fetch)
        except Exception as exc:
            failed_in_a_row += 1
            log.warning("Nasdaq earnings for %s unavailable: %s", day.isoformat(), exc)
            if failed_in_a_row >= MAX_CONSECUTIVE_FAILURES:
                log.warning("Nasdaq earnings: %d days failed in a row, stopping after %s with %d symbols collected",
                            failed_in_a_row, day.isoformat(), len(first))
                break
            continue
        failed_in_a_row = 0
        for row in rows:
            first.setdefault(row["symbol"], row)
    return sorted(first.values(), key=lambda r: (r["date"], r["symbol"]))


# --------------------------------------------------------------------------------- yfinance earnings date

def _to_date(value) -> date | None:
    """A date-like value from yfinance (date, datetime, Timestamp, ISO string) as a plain date; None if unreadable."""
    try:
        if pd.isna(value):
            return None
        if isinstance(value, datetime):                             # includes pd.Timestamp
            return value.date()
        if isinstance(value, date):
            return value
        return pd.Timestamp(value).date()
    except Exception:
        return None


def _earnings_dates(calendar) -> list:
    """The raw 'Earnings Date' values of a ``Ticker.calendar``: a dict in current yfinance, a DataFrame in old ones
    (labels in the index, or labels as columns)."""
    if isinstance(calendar, dict):
        values = calendar.get("Earnings Date")
    elif isinstance(calendar, pd.DataFrame):
        if "Earnings Date" in calendar.index:
            values = calendar.loc["Earnings Date"]
        elif "Earnings Date" in calendar.columns:
            values = calendar["Earnings Date"]
        else:
            values = None
    else:
        values = None
    if isinstance(values, pd.DataFrame):                            # a repeated label: flatten all of it
        values = values.to_numpy().ravel()
    if values is None:
        return []
    if hasattr(values, "__iter__") and not isinstance(values, (str, bytes)):
        return list(values)
    return [values]


def yf_next_earnings(symbol, today: date | None = None) -> date | None:
    """The next earnings date (today or later) of `symbol` from the yfinance calendar, or None.

    Meant for EU/RO names, which the Nasdaq calendar does not cover. Never raises: an unknown symbol, a missing
    calendar or any yfinance error gives None (the error is logged).
    """
    try:
        floor = date.today() if today is None else _as_date(today)
        upcoming = sorted(d for d in map(_to_date, _earnings_dates(yf.Ticker(symbol).calendar))
                          if d is not None and d >= floor)
        return upcoming[0] if upcoming else None
    except Exception as exc:
        log.warning("yfinance calendar for %s unavailable: %s", symbol, exc)
        return None


# ----------------------------------------------------------------------------------- measured reaction

BAR = pd.Timedelta(minutes=15)


def _utc_ts(value) -> pd.Timestamp:
    """A datetime, Timestamp or ISO string as a UTC Timestamp; a naive value is taken as UTC."""
    stamp = pd.Timestamp(value)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def _closes_by_start(frame) -> pd.Series | None:
    """Close prices of a 15m frame, indexed by the UTC start of each bar: sorted, one row per bar, bars without a
    close dropped. None when the frame has nothing usable."""
    if not isinstance(frame, pd.DataFrame) or frame.empty or "close" not in frame.columns:
        return None
    index = pd.DatetimeIndex(frame.index)
    index = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
    closes = pd.Series(pd.to_numeric(frame["close"], errors="coerce").to_numpy(), index=index).dropna()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    return None if closes.empty else closes


def _reaction_pct(frame, event_t: pd.Timestamp, window: pd.Timedelta) -> float | None:
    closes = _closes_by_start(frame)
    if closes is None:
        return None
    # A bar labelled s covers [s, s + BAR). "Before" is the bar that ends in (event - BAR, event]; "after" is the bar
    # that ends in (event + window - BAR, event + window] and after the event. There is no fallback to an earlier bar:
    # it would report a shorter move under the window's label (a radar run made too early, a trading gap).
    before = closes[closes.index <= event_t - BAR]
    after = closes[closes.index <= event_t + window - BAR]
    if before.empty or after.empty:
        return None
    if (before.index[-1] <= event_t - 2 * BAR                       # the before bar ended more than BAR ago
            or after.index[-1] <= event_t + window - 2 * BAR        # the after bar ends more than BAR early
            or after.index[-1] + BAR <= event_t):                   # (tiny windows) it must end after the event
        return None
    start, end = float(before.iloc[-1]), float(after.iloc[-1])
    if not (math.isfinite(start) and math.isfinite(end)) or start <= 0:
        return None
    return round((end / start - 1.0) * 100.0, 2) + 0.0             # "+ 0.0" turns -0.0 into 0.0


def measure_reaction(event_t: datetime, intraday: dict[str, pd.DataFrame], window_min=60) -> dict:
    """The market move after an event, in percent, per symbol: {symbol: pct, ..., "window_min": window_min}.

    `intraday` holds tz-aware UTC 15m frames whose bars are labelled by their START time (open/high/low/close/
    volume). The move runs from the close of the bar that ends at or before `event_t` (the one that ends in the last
    15 minutes before it) to the close of the bar that ends `window_min` minutes after the event (within the 15
    minutes before that time, for an event that falls between two bars). There is no fallback to an earlier bar: it
    would report a shorter move under the window's label, as a radar run made too early or a trading gap does. A
    symbol appears only when both bars exist (a stock has no reaction to a pre-market event until the session opens).
    """
    event = _utc_ts(event_t)
    window = pd.Timedelta(minutes=window_min)
    out: dict = {}
    for symbol, frame in (intraday or {}).items():
        try:
            pct = _reaction_pct(frame, event, window)
        except Exception as exc:
            log.warning("market reaction for %s skipped: %s", symbol, exc)
            continue
        if pct is not None:
            out[symbol] = pct
    out["window_min"] = window_min
    return out
