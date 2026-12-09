"""Exchange sessions: which daily bar is final.

Yahoo files the bar of a session that is still trading under that session's date and keeps changing it
until the session is over, so a daily frame fetched while a market is open ends with an unfinished bar.
closed_daily(df, inst, now_utc) drops it, with this table (closes in exchange time, so daylight saving
time follows zoneinfo):

  stocks, ETFs  the bar dated the exchange's local today, until the close + 15 minutes: US 16:00
                America/New_York, XETRA 17:30 Europe/Berlin, Euronext 17:30 Europe/Paris, LSE 16:30
                Europe/London, SIX 17:30 Europe/Zurich, Stockholm 17:30, Warsaw 17:00, Milan and Madrid
                17:30, BVB 17:45 Europe/Bucharest
  indices       as their home exchange (a small table; Tokyo 15:30 and Hong Kong 16:10 for Asia)
  crypto        the bar dated the current UTC date (Yahoo's crypto days are UTC days)
  forex         the bar dated the current London date
  futures       (CME, CBOT, NYMEX, COMEX, ICE) the bar dated today in Chicago, until 17:00 America/Chicago
  unknown       the bar dated the current UTC date, until 22:15 UTC

A bar dated after that date (a session that has not even opened) goes too. `inst` is a universe record
(symbol, cls, exchange, currency; a dict or an Instrument). Without a known exchange it is inferred from
the symbol: .DE XETRA; .PA .AS .BR .LS Euronext; .L LSE; .SW SIX; .ST Stockholm; .WA Warsaw; .MI Milan;
.MC Madrid; .RO BVB; no suffix US; =F futures; =X forex; -USD crypto; ^ an index.

session_hours(inst, day) gives the UTC start and end of an exchange's regular session on a day, from its
local opening time (US 09:30 America/New_York; LSE 08:00 Europe/London; XETRA, Euronext, SIX, Stockholm,
Warsaw, Milan and Madrid 09:00 local time; BVB 10:00 Europe/Bucharest; Tokyo 09:00; Hong Kong 09:30) and the
closing time above; an index has its home exchange's. Crypto, forex, futures and unknown instruments have
none. Holidays and early closes are not known.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

__all__ = ["closed_daily", "unfinished_from", "Session", "session_for", "session_hours"]

GRACE = timedelta(minutes=15)          # Yahoo's daily stock bar settles after the closing auction


@dataclass(frozen=True)
class Session:
    """A daily bar's date convention: the zone its dates belong to, and the local time from which the bar
    dated today is final (None: never on the same day, the bar dated today is always still trading). A stock
    exchange also has its regular session's local opening and closing times (None elsewhere)."""
    tz: str
    final_at: time | None
    opens_at: time | None = None
    closes_at: time | None = None

    def unfinished_from(self, now: pd.Timestamp) -> date:
        """The date of the earliest bar that may still change at `now` (a UTC Timestamp)."""
        local = now.tz_convert(ZoneInfo(self.tz))
        today = local.date()
        if self.final_at is None or local.time() < self.final_at:
            return today
        return today + timedelta(days=1)

    def hours(self, day) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        """The UTC start and end of the regular session on `day` (a date or "YYYY-MM-DD"), from the local
        opening and closing times (daylight saving time follows zoneinfo); None without them."""
        if self.opens_at is None or self.closes_at is None:
            return None
        d = pd.Timestamp(day).strftime("%Y-%m-%d")
        return tuple(pd.Timestamp(f"{d} {t:%H:%M}", tz=self.tz).tz_convert("UTC")
                     for t in (self.opens_at, self.closes_at))


def _exchange(tz: str, opens: str, close: str) -> Session:
    """A stock exchange trading from `opens` to `close` (local time): its bar is final 15 minutes after the close."""
    shut = datetime.strptime(close, "%H:%M")
    return Session(tz, (shut + GRACE).time(), datetime.strptime(opens, "%H:%M").time(), shut.time())


EXCHANGES = {
    "US": _exchange("America/New_York", "09:30", "16:00"),
    "XETRA": _exchange("Europe/Berlin", "09:00", "17:30"),
    "EURONEXT": _exchange("Europe/Paris", "09:00", "17:30"),  # Amsterdam, Brussels and Lisbon trade on Paris time
    "LSE": _exchange("Europe/London", "08:00", "16:30"),
    "SIX": _exchange("Europe/Zurich", "09:00", "17:30"),
    "STOCKHOLM": _exchange("Europe/Stockholm", "09:00", "17:30"),
    "WARSAW": _exchange("Europe/Warsaw", "09:00", "17:00"),
    "MILAN": _exchange("Europe/Rome", "09:00", "17:30"),
    "MADRID": _exchange("Europe/Madrid", "09:00", "17:30"),
    "BVB": _exchange("Europe/Bucharest", "10:00", "17:45"),
    "TOKYO": _exchange("Asia/Tokyo", "09:00", "15:30"),
    "HONG KONG": _exchange("Asia/Hong_Kong", "09:30", "16:10"),   # the closing auction ends at 16:10
}
CRYPTO = Session("UTC", None)
FOREX = Session("Europe/London", None)
FUTURES = Session("America/Chicago", time(17, 0))
UNKNOWN = Session("UTC", time(22, 15))

# Exchange codes (the universe's short codes and plain names) -> EXCHANGES key
_ALIASES = {
    "US": "US", "NYSE": "US", "NASDAQ": "US",
    "XETRA": "XETRA",
    "EURONEXT": "EURONEXT", "PAR": "EURONEXT", "AMS": "EURONEXT", "BRU": "EURONEXT", "LIS": "EURONEXT",
    "LSE": "LSE", "SIX": "SIX",
    "STOCKHOLM": "STOCKHOLM", "STO": "STOCKHOLM",
    "WARSAW": "WARSAW", "WSE": "WARSAW",
    "MILAN": "MILAN", "MIL": "MILAN",
    "MADRID": "MADRID", "BME": "MADRID",
    "BVB": "BVB",
    "TOKYO": "TOKYO", "TSE": "TOKYO", "HONG KONG": "HONG KONG", "HKEX": "HONG KONG",
}
_FUTURES = frozenset({"CME", "CBOT", "NYMEX", "COMEX", "ICE"})
_SUFFIXES = {".DE": "XETRA", ".PA": "EURONEXT", ".AS": "EURONEXT", ".BR": "EURONEXT", ".LS": "EURONEXT",
             ".L": "LSE", ".SW": "SIX", ".ST": "STOCKHOLM", ".WA": "WARSAW", ".MI": "MILAN", ".MC": "MADRID",
             ".RO": "BVB"}
# Indices -> their home exchange (the dollar index is an ICE future)
INDEX_HOME = {
    "^GSPC": "US", "^NDX": "US", "^DJI": "US", "^RUT": "US", "^VIX": "US", "^TNX": "US", "^IXIC": "US",
    "^GDAXI": "XETRA", "^STOXX50E": "XETRA", "^STOXX": "XETRA", "^FCHI": "EURONEXT", "^AEX": "EURONEXT",
    "^FTSE": "LSE", "^SSMI": "SIX", "^IBEX": "MADRID", "^N225": "TOKYO", "^HSI": "HONG KONG",
}
_INDEX_FUTURES = frozenset({"DX-Y.NYB"})


def closed_daily(df: pd.DataFrame, inst, now_utc) -> pd.DataFrame:
    """The bars of a daily frame whose session had closed at now_utc (a new frame; df is not changed).

    The index may be tz-naive (the session dates) or tz-aware (yfinance's local midnights): a bar's date
    is its wall-clock date either way. now_utc is any timestamp with a zone; one without a zone raises
    ValueError (a local clock read as UTC would make bars still forming look final).
    """
    cut = pd.Timestamp(unfinished_from(inst, now_utc))       # checks the clock, for an empty frame too
    if len(df) == 0:
        return df.copy()
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return df[idx.normalize() < cut]


def unfinished_from(inst, now_utc) -> date:
    """The date of the earliest daily bar of `inst` that may still be forming at now_utc."""
    return session_for(inst).unfinished_from(_utc(now_utc))


def session_hours(inst, day) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """The UTC start and end of the regular session of inst's exchange on `day` (a date or "YYYY-MM-DD"); None
    for crypto, forex, futures and unknown exchanges. Holidays and early closes are not known."""
    return session_for(inst).hours(day)


def session_for(inst) -> Session:
    """The session rule of a universe record (see the module table)."""
    sym = _field(inst, "symbol", "s").upper()
    cls = _field(inst, "cls", "class", "c").lower()
    ex = _field(inst, "exchange", "x").upper()
    if cls == "crypto" or ex == "CRYPTO":
        return CRYPTO
    if cls == "forex" or ex in ("FX", "FOREX"):
        return FOREX
    if cls == "commodity" or ex in _FUTURES:
        return FUTURES
    if cls == "index" or ex == "INDEX" or sym.startswith("^"):
        return _index(sym)
    if ex in _ALIASES:
        return EXCHANGES[_ALIASES[ex]]
    return _by_symbol(sym)


def _index(sym: str) -> Session:
    if sym in _INDEX_FUTURES:
        return FUTURES
    if sym in INDEX_HOME:
        return EXCHANGES[INDEX_HOME[sym]]
    return UNKNOWN if sym.startswith("^") else _by_symbol(sym)


def _by_symbol(sym: str) -> Session:
    if not sym:
        return UNKNOWN
    if sym.endswith("=F"):
        return FUTURES
    if sym.endswith("=X"):
        return FOREX
    if sym.endswith("-USD"):
        return CRYPTO
    if sym.startswith("^"):
        return _index(sym)
    dot = sym.rfind(".")
    if dot < 0:
        return EXCHANGES["US"]
    home = _SUFFIXES.get(sym[dot:])
    return EXCHANGES[home] if home else UNKNOWN


def _field(inst, *names: str) -> str:
    for name in names:
        value = inst.get(name) if isinstance(inst, Mapping) else getattr(inst, name, None)
        if value:
            return str(value).strip()
    return ""


def _utc(x) -> pd.Timestamp:
    try:
        ts = pd.Timestamp(x)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"not a time: {x!r}") from exc
    if pd.isna(ts):
        raise ValueError(f"not a time: {x!r}")
    if ts.tz is None:
        raise ValueError(f"the clock must carry a time zone (UTC), not {x!r}")
    return ts.tz_convert("UTC")
