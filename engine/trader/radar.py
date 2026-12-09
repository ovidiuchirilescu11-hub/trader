"""The 15-minute radar (spec §9.4): what changed on the markets since the last run, said in Romanian.

``run`` is one radar pass over the Store (scan:plans, state:owner, paper:ledger, live:bundle). It builds the watchlist,
reads the 15m bars of the symbols whose market is open, detects the events, refreshes the news, the macro calendar, the
earnings and the market mood, advances the paper ledger, sends the Telegram alerts and writes live:bundle.

What the callers hand in (all injectable, so tests never touch the network):

* ``fetch_intraday(symbols) -> {symbol: DataFrame}``: 15m bars of the last 5 days, columns open/high/low/close/volume (any
  case), the index the START of each bar (tz-aware UTC; a naive index is read as UTC). A forming bar may be in it: the
  radar drops it itself. A symbol without data is left out (or None).
* ``fetch_movers() -> list[str]``: the symbols of Yahoo's day_gainers / day_losers / most_actives (US).
* ``telegram``: ``notify.Telegram`` or any object with ``send(text, silent=False) -> bool`` (and optionally
  ``enabled()``); a false value sends nothing.
* ``universe``: a list of ``universe.Instrument`` (or dicts); None means the committed offline snapshot.
* The news, calendar and earnings fetchers are the modules' own (``trader.data.news.collect``, ``calendar.fetch_week``,
  ``calendar.earnings_window``); the daily bars and the nightly signal statistics of the provisional pass come from
  ``load_daily``. Tests replace these module attributes.

``run`` returns ``{"events": <new events this run>, "alerts_sent": <Telegram messages sent>, "watch": <symbols on the
watchlist>, "errors": [<Romanian notes>]}`` (the same errors go to ``meta.errors`` of the bundle).

Event ids are ``<symbol>:<type>:<key>`` with the key chosen so that one condition is one id for as long as it lasts: the
day for entry, stop, move, vwap and orb (plus the level or the direction), the bar time for trend and volume. A stop
event is keyed by the day only, never by the bar: a held stop ignores quiet hours and the hourly cap, so a per-bar id
would message the owner every 15 minutes all night. An event's ``t`` is its detection time (the run time).

Dedupe happens in one place, ``notify.select_alerts``, through the sent log, which is ``meta.seen`` (``id -> iso``): an
id is put there when its alert is chosen, BEFORE it is sent (the bundle is written first: if that write fails nothing is
sent, otherwise every run would repeat the same alerts) and taken out again when Telegram refuses it. ``meta.seen`` never
drops an event before ``select_alerts``, so an alert held back (hourly cap, a failed send) is retried on the next run
from the stored feed, for as long as the event is under 90 minutes old (a held stop: a day).

A copy of an id that is held, or more severe, than the stored one (the position was added, a quiet plan stop became a
held one) replaces it in the feed, and goes out once even though the id is in ``meta.seen``: ``meta.seen_as`` keeps how
each alert went out ("urgent:held", "important"). ``meta.bars_seen`` keeps, per symbol, the start of the last closed 15m
bar evaluated, so stop, target and entry check every bar of the day since then (cron runs are late or skipped); a stock
is fetched until 60 minutes after its close for the same reason. The stored bundle holds no 15m bars: the app draws its
intraday charts from /api/quote.

A failed read is not a missing key. If the old live:bundle cannot be read nothing is written and nothing is sent (its
``meta.seen`` is unknown); if state:owner cannot be read nothing is sent (the owner's alert settings are unknown); if
paper:ledger cannot be read the paper step is skipped. Paper events (opened, t1, closed, ...) go to the feed only,
as ``info`` (``important`` for fara_date and a possible split), never to Telegram.

Level 3 of the live analysis: for every symbol of the watchlist whose market is open and whose row of scan:plans has
``stats``, the radar re-runs build_frame, evaluate and the consultant on the closed daily bars plus today's forming bar,
with the exact per-signal statistics the nightly pass 2 gave that instrument (no validation runs intraday), and writes
``prov[symbol] = {v, sc, cf, hl, t}``. On the same closed bars it is the nightly verdict and score. A row without ``stats``
gets none. It is provisional ("se confirmă la închidere"), and only a HELD symbol raises an event from it (type ``prov``, ``important``: it reaches Telegram
through the ``stop`` switch).
"""
from __future__ import annotations

import functools
import json
import logging
import math
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd

from trader import config, consultant, fmt, fsutil, newsimpact, notify, paper, pipeline, positions, sessions
from trader import daily as daily_mod
from trader import universe as universe_mod
from trader.analysis import indicators as ind
from trader.analysis import levels, signals
from trader.data import calendar as cal
from trader.data import news as newsfeed
from trader.output import CONFIDENCE_CODE, VERDICT_CODE
from trader.store import Store, StoreError

__all__ = ["KEY_MARKETS", "build_watchlist", "session_open", "detect", "run", "provisional", "load_daily"]

log = logging.getLogger(__name__)

BUNDLE_KEY, PLANS_KEY, STATE_KEY, LEDGER_KEY = "live:bundle", "scan:plans", "state:owner", paper.LEDGER_KEY
KEY_MARKETS = ["^GSPC", "^NDX", "^GDAXI", "^VIX", "GC=F", "CL=F", "DX-Y.NYB", "EURUSD=X", "^TNX", "BTC-USD", "ETH-USD"]
MARKET_NAMES = {"^GSPC": "S&P 500", "^NDX": "Nasdaq 100", "^GDAXI": "DAX", "^VIX": "VIX", "GC=F": "Aur", "CL=F": "Petrol",
                "DX-Y.NYB": "Dolarul (DXY)", "EURUSD=X": "EUR/USD", "^TNX": "Dobânda SUA la 10 ani",
                "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum"}
# The measured reactions use these (ES=F, NQ=F: ^GSPC has no bar before a release ahead of the cash open)
REACTION_SYMBOLS = {"ES=F": "S&P 500", "NQ=F": "Nasdaq 100", "EURUSD=X": "EUR/USD", "GC=F": "Aur", "BTC-USD": "Bitcoin"}
REACTION_WINDOWS = (15, 60)             # minutes after a release
REACTION_GIVE_UP = pd.Timedelta(hours=3)

MAX_WATCH = 120
TOP_WATCH = 20
BAR = pd.Timedelta(minutes=15)
SESSION_BEFORE_MIN = 15                 # a stock is watched from 15 minutes before its open ...
SESSION_AFTER_MIN = 60                  # ... to 60 after its close: a late cron run still reads the session's last bar
MAX_BAR_AGE = pd.Timedelta(minutes=60)  # a last closed bar older than this is a closed market or a dead feed: no events
MIN_TREND_BARS = 30
MOVE_ATR = 2.5
VOLUME_X = 3.0
ORB_MINUTES = 30
ORB_RVOL = 1.5
ENTRY_ATR = 0.1
FEED_MAX = 300
FEED_KEEP = pd.Timedelta(days=3)
SEEN_KEEP = pd.Timedelta(days=4)        # ids stay in meta.seen at least 3 days: a pruned id would re-send a late stop
MAX_BUNDLE_BYTES = 1_000_000            # the cloud hands the bundle to the phone whole
MAX_ERRORS = 40
CALENDAR_REFRESH = pd.Timedelta(minutes=60)
EARNINGS_FROM_HOUR = 6                  # UTC: the first run after this hour refreshes the earnings, once a day
EVENT_SOON = pd.Timedelta(minutes=30)
NEWS_FRESH = pd.Timedelta(hours=6)      # an item published longer ago than this raises no event
PROV_MAX = 60
PROV_BUDGET_S = 25.0
PROV_DROP = 20
PROV_FRESH = pd.Timedelta(hours=3)
SEND_PAUSE_S = 1.1                      # Telegram allows about one message a second per chat
_sleep = time.sleep

_STOCK_CLASSES = ("stock_us", "stock_eu", "stock_ro", "etf", "index")     # their bars are cut to the regular session


# ------------------------------------------------------------------------------------------------ small helpers

def _num(x) -> float | None:
    """A finite float, or None (bools, text and NaN are no numbers)."""
    if isinstance(x, bool) or not isinstance(x, (int, float, np.integer, np.floating)):
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def _utc(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        raise ValueError(f"the clock must carry a time zone (UTC), not {value!r}")
    return ts.tz_convert("UTC")


def _parse(value) -> pd.Timestamp | None:
    """An ISO time (a naive one is UTC) as a UTC Timestamp; None when it is not a time."""
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _iso(ts) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def _app_link(symbol: str) -> str:
    return f"#/i/{quote(symbol, safe='')}"


def _clip(text, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _guess_cls(symbol: str) -> str:
    s = symbol.upper()
    if s == "DX-Y.NYB" or s.startswith("^"):
        return "index"
    if s.endswith("=X"):
        return "forex"
    if s.endswith("=F"):
        return "commodity"
    if s.endswith("-USD"):
        return "crypto"
    if s.endswith(".RO"):
        return "stock_ro"
    return "stock_eu" if "." in s else "stock_us"


def _who(symbol: str, name, cls: str) -> str:
    """How an alert calls an instrument: stocks and ETFs by their ticker, everything else (indices, forex, commodities,
    crypto) by its name, since "GC=F" and "^GSPC" mean nothing to the owner."""
    return symbol if cls.startswith("stock") or cls == "etf" or not name else str(name)


def _session(symbol: str, cls: str) -> sessions.Session:
    return sessions.session_for({"symbol": symbol, "cls": cls})


@functools.lru_cache(maxsize=1)
def _execution() -> dict:
    try:
        return json.loads((Path(__file__).resolve().parent / "knowledge" / "execution.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _inst_view(i) -> dict | None:
    """A universe record (Instrument or dict) as {symbol, name, cls, currency, exchange, tradable}."""
    get = (lambda k: i.get(k)) if isinstance(i, Mapping) else (lambda k: getattr(i, k, None))
    symbol = get("symbol") or get("s")
    if not isinstance(symbol, str) or not symbol:
        return None
    tradable = get("tradable")
    return {"symbol": symbol, "name": get("name") or get("n") or symbol, "cls": get("cls") or get("c") or "",
            "currency": get("currency") or get("cur") or "", "exchange": get("exchange") or get("x") or "",
            "country": get("country") or "", "tradable": True if tradable is None else bool(tradable)}


def _default_universe() -> list:
    try:
        return list(universe_mod.build_universe(online=False))
    except Exception as exc:                                              # noqa: BLE001 - the radar outlives this
        log.warning("radar: no universe (%s: %s)", type(exc).__name__, exc)
        return []


# ------------------------------------------------------------------------------------------------ the watchlist

def _positions(state) -> list[dict]:
    items = state.get("positions") if isinstance(state, dict) else None
    return [p for p in items if isinstance(p, dict) and isinstance(p.get("symbol"), str) and p["symbol"]] \
        if isinstance(items, list) else []


def _stars(state) -> list[str]:
    items = state.get("stars") if isinstance(state, dict) else None
    return [s for s in items if isinstance(s, str) and s] if isinstance(items, list) else []


def _top_rows(plans) -> list[dict]:
    items = plans.get("top") if isinstance(plans, dict) else None
    return [r for r in items if isinstance(r, dict) and isinstance(r.get("s"), str)] if isinstance(items, list) else []


def _norm_row(r: dict) -> dict:
    """A scan:plans row ({s, n, c, cur, plan, atr, last, prev_close, verdict, conf, zones}) or a latest.top row ({s, n, c,
    cur, plan, ap, l, v, cf, sc}) as one shape."""
    last = _num(r.get("last", r.get("l")))
    atr = _num(r.get("atr"))
    if atr is None and _num(r.get("ap")) is not None and last:
        atr = last * _num(r.get("ap")) / 100
    plan = r.get("plan") if isinstance(r.get("plan"), dict) else None
    return {"s": r.get("s"), "n": r.get("n"), "c": r.get("c"), "cur": r.get("cur"), "plan": plan, "atr": atr,
            "last": last, "prev_close": _num(r.get("prev_close")), "verdict": r.get("verdict", r.get("v")),
            "conf": r.get("conf", r.get("cf")), "zones": r.get("zones") if isinstance(r.get("zones"), list) else [],
            "sc": _num(r.get("sc")), "stats": r.get("stats") if isinstance(r.get("stats"), dict) else None}


def _plan_rows(plans) -> dict[str, dict]:
    """{symbol: row} from scan:plans: its "plans" (a list of rows or a dict by symbol) and, for what they lack, "top"."""
    raw = plans.get("plans") if isinstance(plans, dict) else None
    rows: dict[str, dict] = {}
    if isinstance(raw, dict):
        for key, r in raw.items():
            if isinstance(r, dict):
                rows[r.get("s") or key] = _norm_row({**r, "s": r.get("s") or key})
    elif isinstance(raw, list):
        for r in raw:
            if isinstance(r, dict) and isinstance(r.get("s"), str):
                rows[r["s"]] = _norm_row(r)
    for r in _top_rows(plans):
        if r["s"] not in rows:
            rows[r["s"]] = _norm_row(r)
        elif rows[r["s"]]["sc"] is None:
            rows[r["s"]]["sc"] = _num(r.get("sc"))
    return rows


def build_watchlist(plans: dict, state: dict, ledger: dict, movers: list[str]) -> list[str]:
    """The symbols to watch, without repeats, in this order: the owner's positions, the open paper trades (and the
    pending or open short-term ones), the top 20 picks, the stars, the key markets, the movers; at most 120."""
    out: list[str] = []
    seen: set[str] = set()

    def add(symbol) -> None:
        if isinstance(symbol, str) and symbol and symbol not in seen:
            seen.add(symbol)
            out.append(symbol)

    for p in _positions(state):
        add(p["symbol"])
    ledger = ledger if isinstance(ledger, dict) else {}
    for t in ledger.get("trades") or []:
        if isinstance(t, dict) and t.get("status") == "open":
            add(t.get("symbol"))
    for s in ledger.get("short") or []:
        if isinstance(s, dict) and s.get("status") in ("pending", "open"):
            add(s.get("symbol"))
    for r in _top_rows(plans)[:TOP_WATCH]:
        add(r["s"])
    for s in _stars(state):
        add(s)
    for s in KEY_MARKETS:
        add(s)
    for s in movers or []:
        add(s)
    return out[:MAX_WATCH]


# ------------------------------------------------------------------------------------------------ sessions

def _fx_week(when: pd.Timestamp) -> bool:
    """Forex, commodities and indices: from Sunday 22:00 UTC to Friday 22:00 UTC."""
    wd = when.weekday()
    if wd == 5:
        return False
    if wd == 6:
        return when.hour >= 22
    if wd == 4:
        return when.hour < 22
    return True


def session_open(symbol: str, cls: str, now, margin_min: int = 0, after_min: int | None = None) -> bool:
    """Whether the market of `symbol` trades at `now` (a time with a zone). US stocks and ETFs: Monday to Friday 09:30-16:00
    New York time (14:30-21:00 UTC in winter, 13:30-20:00 in summer). European shares: the exchange's own hours
    (XETRA, Euronext, SIX, Stockholm, Milan, Madrid 09:00-17:30, Warsaw 09:00-17:00, London 08:00-16:30, Bucharest
    10:00-17:45, all local time). Crypto: always. Forex, commodities, indices: Sunday 22:00 to Friday 22:00 UTC.
    `margin_min` widens a stock session by that many minutes before the open and, unless `after_min` says otherwise, after
    the close (the radar uses 15 and 60: the last bar of a session is read by a run that starts after the close, even a
    late one). Holidays are not known."""
    when = _utc(now)
    cls = cls or _guess_cls(symbol)
    if cls == "crypto":
        return True
    if cls in ("forex", "commodity", "index"):
        return _fx_week(when)
    sess = _session(symbol, cls)
    if sess.opens_at is None or sess.closes_at is None:
        return _fx_week(when)
    day = when.tz_convert(sess.tz).date()
    if day.weekday() >= 5:
        return False
    start, end = sess.hours(day)
    before = pd.Timedelta(minutes=margin_min)
    after = pd.Timedelta(minutes=margin_min if after_min is None else after_min)
    return start - before <= when < end + after


# ------------------------------------------------------------------------------------------------ 15m frames

def _clean(df) -> pd.DataFrame | None:
    """15m bars as open/high/low/close/volume floats on a sorted, unique, tz-aware UTC index; rows without a positive
    price, or with the high under the low, are dropped. None when nothing usable is left."""
    if df is None or not isinstance(df, pd.DataFrame) or len(df) == 0:
        return None
    cols = {str(c).lower(): c for c in df.columns}
    if not {"open", "high", "low", "close"} <= set(cols):
        return None
    try:
        idx = pd.DatetimeIndex(df.index)
    except (TypeError, ValueError):
        return None
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    data = {k: pd.to_numeric(df[cols[k]], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
            for k in ("open", "high", "low", "close")}
    data["volume"] = (pd.to_numeric(df[cols["volume"]], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
                      if "volume" in cols else np.full(len(df), np.nan))
    out = pd.DataFrame(data, index=idx)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    good = ((out[["open", "high", "low", "close"]] > 0).all(axis=1) & (out["high"] >= out["low"])
            & out[["open", "high", "low", "close"]].notna().all(axis=1))
    out = out[good]
    return out if len(out) else None


def _minutes(idx: pd.DatetimeIndex, sess: sessions.Session) -> tuple[np.ndarray, np.ndarray]:
    """(minute of the exchange-local day, exchange-local date as text) of each bar start."""
    local = idx.tz_convert(sess.tz)
    return (np.asarray(local.hour * 60 + local.minute), np.asarray(local.strftime("%Y-%m-%d"), dtype=object))


def _regular(df: pd.DataFrame, sess: sessions.Session) -> pd.DataFrame:
    """Only the regular session's bars of a stock, ETF or index (pre- and after-market prints are not the market the
    plans are about)."""
    if sess.opens_at is None or sess.closes_at is None:
        return df
    mins, _ = _minutes(df.index, sess)
    start = sess.opens_at.hour * 60 + sess.opens_at.minute
    end = sess.closes_at.hour * 60 + sess.closes_at.minute
    weekday = np.asarray(df.index.tz_convert(sess.tz).day_of_week)
    return df[(mins >= start) & (mins < end) & (weekday < 5)]


def _prepare(intra, symbol: str, cls: str, now: pd.Timestamp, closed: bool = True) -> pd.DataFrame | None:
    """The clean 15m frame of a symbol: regular session only for stocks, and (closed) only the bars that were over by
    `now`: the forming bar is dropped."""
    df = _clean(intra)
    if df is None:
        return None
    if cls in _STOCK_CLASSES:
        df = _regular(df, _session(symbol, cls))
    if closed:
        df = df[df.index + BAR <= now]
    return df if len(df) else None


def _day_bar(df: pd.DataFrame, sess: sessions.Session) -> dict | None:
    """The forming daily bar from the bars of the last day in `df`: its date, OHLC and bars so far."""
    _, days = _minutes(df.index, sess)
    today = days == days[-1]
    part = df[today]
    return {"date": days[-1], "open": float(part["open"].iloc[0]), "high": float(part["high"].max()),
            "low": float(part["low"].min()), "close": float(part["close"].iloc[-1]), "n": int(today.sum())}


def _prev_close(df: pd.DataFrame, sess: sessions.Session, row: dict | None) -> float | None:
    """The close before the day of the last closed bar: the last bar of the earlier days, else the nightly last close."""
    _, days = _minutes(df.index, sess)
    before = df[days < days[-1]]
    if len(before):
        return float(before["close"].iloc[-1])
    if row:
        return row.get("last") or row.get("prev_close")
    return None


# ------------------------------------------------------------------------------------------------ events

def _ctx(symbol: str, ctx, position) -> dict:
    c = dict(ctx or {})
    c.setdefault("cls", _guess_cls(symbol))
    c.setdefault("cur", "")
    c.setdefault("tradable", True)
    c["starred"] = bool(c.get("starred"))
    c["held"] = bool(c.get("held")) or position is not None
    c.setdefault("levels", True)
    return c


def _event(symbol, name, kind, key, now, severity, title, text, ctx, *, dir_=0, short=False) -> dict:
    return {"id": f"{symbol}:{kind}:{key}", "t": _iso(now), "symbol": symbol, "name": name, "type": kind,
            "held": bool(ctx["held"]), "starred": bool(ctx["starred"]), "dir": int(dir_),
            "tradable": bool(ctx["tradable"]), "cls": ctx["cls"], "cur": ctx["cur"], "severity": severity,
            "title_ro": title, "text_ro": text, "short_term": bool(short), "link": _app_link(symbol)}


def _macro_event(kind, key, now, severity, title, text, link) -> dict:
    """An event about no instrument (the market mood, a calendar release)."""
    return {"id": f"{kind}:{key}", "t": _iso(now), "symbol": "", "name": "", "type": kind, "held": False,
            "starred": False, "dir": 0, "tradable": False, "cls": "", "cur": "", "severity": severity,
            "title_ro": title, "text_ro": text, "short_term": False, "link": link}


def _entry_text(name: str, cls: str, plan: dict, px, left: str | None = None) -> str:
    """What to do at the entry price, by what XTB offers: crypto is only a CFD there, BVB shares are not listed. `left` is
    the text for a price that touched the entry on an earlier bar and has moved away since (it replaces "buy now")."""
    kb = _execution()
    vehicle = (kb.get("classes", {}).get(cls) or {}).get("vehicle")
    radar = kb.get("radar_ro") or {}
    if vehicle == "cfd_only" and radar.get("entry_cfd_only"):
        return radar["entry_cfd_only"].format(name=name)
    if vehicle == "none_at_broker" and radar.get("entry_none_at_broker"):
        return radar["entry_none_at_broker"].format(name=name)
    if left:
        return left
    text = "Conform planului, poți cumpăra acum."
    stop, t1 = _num(plan.get("s")), _num(plan.get("t1"))
    if stop is not None and t1 is not None:
        text += f" Stop {px(stop)}, țintă {px(t1)}."
    return text


def _after_target(position: dict, px) -> str:
    """What the stop does once half is sold: it goes up to the entry only when that is above the stop the position has
    (a stop is never moved down); otherwise it stays where it is."""
    entry, stop = _num(position.get("entry")), _num(position.get("stop"))
    if entry is not None and stop is not None and entry > stop:
        return " și muta stop-ul la prețul de intrare."
    return f". Păstrează stop-ul la {px(stop)}." if stop is not None else "."


def _rel_volume(v: np.ndarray, mins: np.ndarray, days: np.ndarray, i: int) -> float | None:
    """The volume of bar i over the mean of the same time of day on the earlier days (at least two of them; else over
    the mean of the 50 bars before it); None without volume."""
    if not (math.isfinite(v[i]) and v[i] > 0):
        return None
    same = (mins == mins[i]) & (days != days[i]) & (np.arange(len(v)) < i) & np.isfinite(v) & (v > 0)
    if same.sum() >= 2:
        base = float(v[same].mean())
    else:
        window = v[max(0, i - 50):i]
        window = window[np.isfinite(window) & (window > 0)]
        if len(window) < 10:
            return None
        base = float(window.mean())
    return float(v[i] / base) if base > 0 else None


def _supertrend_flip(df: pd.DataFrame) -> int:
    """+1 / -1 when SuperTrend(10, 3) on the 15m bars flipped on the last closed bar, else 0."""
    if len(df) < MIN_TREND_BARS:
        return 0
    direction = ind.supertrend(df, 10, 3.0)[1]
    before, now = float(direction.iloc[-2]), float(direction.iloc[-1])
    return int(now) if math.isfinite(before) and math.isfinite(now) and before != now else 0


def _hourly_cross(df: pd.DataFrame, sess: sessions.Session) -> tuple[int, pd.Timestamp] | None:
    """(+1 / -1, start of the hour) when EMA 9 crossed EMA 21 on the hourly closes, the hour having just ended with the
    last closed 15m bar. Hours are built from four whole 15m bars, aligned to the session open."""
    offset = f"{sess.opens_at.minute}min" if sess.opens_at is not None else "0min"
    hours = df["close"].resample("1h", offset=offset).agg(["last", "count"])
    hours = hours[hours["count"] == 4]
    if len(hours) < 25 or hours.index[-1] + 3 * BAR != df.index[-1]:
        return None
    close = hours["last"].astype(float)
    fast, slow = ind.ema(close, 9), ind.ema(close, 21)
    if fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]:
        return 1, hours.index[-1]
    if fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]:
        return -1, hours.index[-1]
    return None


def detect(symbol, name, intra: pd.DataFrame, plan: dict | None, position: dict | None, daily_atr_pct: float,
           prev_close: float, now, *, ctx: dict | None = None, since=None) -> list[dict]:
    """The radar events of one symbol on its last CLOSED 15m bar (the forming bar is dropped; stocks use their regular
    session only). `plan` is a scan:plans plan ({e, ea, s, t1, t2}); `position` the owner's position with its stop and
    first target ({stop, t1, ...}: a missing "t1" key means the plan's); `daily_atr_pct` the ATR in % of the price;
    `prev_close` the close before today. `ctx` (optional) says {cls, cur, tradable, starred, held, levels}: levels False
    leaves out entry, stop and target (a held position with no advice). `since` is the start of the last closed bar the
    previous run evaluated (None: none known): entry, stop and target then look at every closed bar of today after it, so
    a late or skipped run loses nothing (their ids are per day, so that adds no alert); everything else looks at the last
    closed bar only. No events when the last closed bar is more than an hour old.

    entry   (important) the close came back into [e - 0.1 ATR, e] from above, or the bar touched the pullback entry ea.
            Never for a held symbol, nor once today's lowest low has touched the plan's stop (the close is not tested:
            a wick through the stop ends the plan). text_ro follows the vehicle (execution.json).
    stop    (urgent for a position, else important) the bar's low reached the stop (the position's, else the plan's). The
            text agrees with advise_position at the latest close: through the stop it is the app's own advice, and when
            the price is back across the level it says the level was touched (with the bar's low), gives the price now
            and sends the owner to xStation to see whether the order filled; it never says to sell.
    target  (important) the bar's high reached the first target (the position's, else the plan's; also t2 of a plan);
            worded the same way, and a stop is only ever raised ("mută stop-ul la prețul de intrare" needs entry > stop).
    trend   (info; important when held or starred; short_term) SuperTrend(10,3) flipped on the last 15m bar, else EMA 9
            crossed EMA 21 on the hourly closes.
    orb     (same severity; short_term) the close left the opening range (first 30 min) with relative volume over 1.5.
    vwap    (info; important when held) a held symbol's close crossed the session VWAP.
    move    (important) |close / prev_close - 1| over 2.5 x the daily ATR %.
    volume  (info) this bar's volume over 3 x the mean of the same time of day on earlier days.
    Ids are <symbol>:<type>:<key> (see the module docstring); t is `now`."""
    now = _utc(now)
    ctx = _ctx(symbol, ctx, position)
    cls = ctx["cls"]
    df = _prepare(intra, symbol, cls, now)
    if df is None or now - (df.index[-1] + BAR) > MAX_BAR_AGE:
        return []
    sess = _session(symbol, cls)
    mins, days = _minutes(df.index, sess)
    day, today = days[-1], days == days[-1]
    h, low, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    v = df["volume"].to_numpy(float)
    n = len(df)
    plan = plan if isinstance(plan, dict) else None
    position = position if isinstance(position, dict) else None
    held, starred = ctx["held"], ctx["starred"]
    who = _who(symbol, name, cls)
    out: list[dict] = []

    def px(x) -> str:
        return positions.fmt_price(x, cls)

    def add(kind, key, severity, title, text, dir_=0, short=False) -> None:
        out.append(_event(symbol, name, kind, key, now, severity, title, text, ctx, dir_=dir_, short=short))

    # -- the plan's and the position's levels. Stop, target and entry look at every closed bar of today that the last run
    # has not evaluated (`since`): a late or skipped run loses none, and the ids are per day, so this adds no alert
    since_ts = _parse(since) if since is not None else None
    fresh = np.arange(n - 1, n) if since_ts is None else np.flatnonzero(today & np.asarray(df.index > since_ts))
    last = c[-1]
    if ctx["levels"] and len(fresh):
        def when(k) -> str:
            return _bucharest_time(df.index[k])

        advice = position.get("advice") if position else None
        advice = advice if isinstance(advice, dict) else {}
        reason = advice.get("reason_ro")                               # what the Poziții view says at the latest close
        stop_plan = _num(plan.get("s")) if plan else None
        if plan and not held:
            e, ea = _num(plan.get("e")), _num(plan.get("ea"))
            atr = e * _num(daily_atr_pct) / 100 if e and _num(daily_atr_pct) else None
            floor = np.minimum.accumulate(np.where(today, low, np.inf))      # today's lowest low so far, bar by bar
            ref = _num(prev_close)
            hit = None
            for k in fresh:
                if stop_plan is not None and floor[k] <= stop_plan:           # the stop was touched: the plan is over
                    continue
                before = c[k - 1] if k >= 1 and today[k - 1] else ref
                if e and atr and before is not None and before > e and e - ENTRY_ATR * atr <= c[k] <= e:
                    hit = (e, int(k))
                elif ea and low[k] <= ea <= h[k]:
                    hit = (ea, int(k))
                if hit:
                    break
            if hit is not None:
                level, k = hit
                near = abs(last - level) <= max(ENTRY_ATR * (atr or 0.0), level * 0.001)
                left = None if k == n - 1 or near else (
                    f"{name} a atins prețul de intrare din plan ({px(level)}) în bara de la {when(k)}, dar prețul a "
                    f"plecat de atunci: acum e {px(last)}. Nu cumpăra mai sus decât planul; așteaptă o nouă ocazie.")
                add("entry", day, "important", f"{who} a atins prețul de intrare ({px(level)})",
                    _entry_text(name, cls, plan, px, left), 1)
        stop = _num(position.get("stop")) if position else None
        stop = stop if stop is not None else stop_plan
        touched = [int(k) for k in fresh if low[k] <= stop] if stop is not None else []
        if touched:
            k, lowest, through = touched[0], float(low[fresh].min()), last <= stop
            if position:
                if through and reason:
                    text = reason                                       # the app's own words: through the stop, exit
                elif through:
                    text = (f"Prețul e la sau sub stop-ul de la {px(stop)} (acum {px(last)}). Dacă ai pus stop la XTB, "
                            "poziția s-a închis deja: verifică în xStation. Altfel, vinde acum, fără să aștepți o "
                            "revenire.")
                else:
                    text = (f"Prețul a atins stop-ul de la {px(stop)} în bara de la {when(k)} (minim {px(lowest)}), dar "
                            f"acum e înapoi la {px(last)}. Dacă ai pus stop la XTB, verifică în xStation dacă ordinul s-a "
                            "executat: poziția poate fi deja închisă."
                            + (f" Acum, în aplicație: {reason}" if reason else ""))
                add("stop", day, "urgent", f"{who}: prețul a atins stop-ul tău ({px(stop)})", text, -1)
            else:
                text = ("Ideea de cumpărare nu mai e valabilă la acest preț. Nu cumpăra acum; așteaptă o analiză nouă."
                        if through else
                        f"Prețul a atins stop-ul din plan ({px(stop)}) în bara de la {when(k)} (minim {px(lowest)}) și "
                        f"acum e {px(last)}. Ideea de cumpărare nu mai e valabilă: nu cumpăra acum; așteaptă o analiză "
                        "nouă.")
                add("stop", day, "important", f"{who}: prețul a coborât sub stop-ul din plan ({px(stop)})", text, -1)
        if position is not None:
            targets = [("t1", _num(position["t1"]) if "t1" in position else (_num(plan.get("t1")) if plan else None))]
        else:
            targets = [("t1", _num(plan.get("t1"))), ("t2", _num(plan.get("t2")))] if plan else []
        for level, target in targets:
            touched = [int(k) for k in fresh if h[k] >= target] if target is not None else []
            if not touched:
                continue
            k, highest, through = touched[0], float(h[fresh].max()), last >= target
            if position is not None:
                if through and reason:
                    text = reason                                       # sell half (or leave: the app decides)
                elif through:
                    text = (f"Ținta de la {px(target)} a fost atinsă: poți vinde o parte din poziție, de exemplu "
                            f"jumătate{_after_target(position, px)}")
                else:
                    text = (f"Prețul a atins ținta de la {px(target)} în bara de la {when(k)} (maxim {px(highest)}), dar "
                            f"acum e {px(last)}, sub țintă. Dacă ai pus un ordin de vânzare la țintă, verifică în xStation "
                            "dacă s-a executat." + (f" Acum, în aplicație: {reason}" if reason else ""))
                add("target", f"{day}:{level}", "important", f"{who}: ținta 1 a fost atinsă ({px(target)})", text, 1)
            else:
                add("target", f"{day}:{level}", "important",
                    f"{who}: ținta {level[1]} din plan a fost atinsă ({px(target)})",
                    "Cine a cumpărat la prețul din plan poate lua o parte din profit. Dacă nu ai poziție, nu mai "
                    "cumpăra acum: ce se mai poate câștiga s-a micșorat.", 1)

    # -- short-term signals (no word about leverage in these)
    quick = "important" if held or starred else "info"
    flip = _supertrend_flip(df)
    if flip:
        way = "în sus" if flip > 0 else "în jos"
        add("trend", _iso(df.index[-1]), quick, f"{who}: trend nou {way} pe termen scurt",
            "Semnal rapid, risc mai mare: SuperTrend pe grafic de 15 minute. Se poate inversa repede și nu "
            "înlocuiește analiza zilnică.", flip, True)
    else:
        cross = _hourly_cross(df, sess)
        if cross:
            way = "în sus" if cross[0] > 0 else "în jos"
            add("trend", _iso(cross[1]), quick, f"{who}: trend nou {way} pe termen scurt",
                "Semnal rapid, risc mai mare: mediile EMA 9 și EMA 21 s-au încrucișat pe grafic de 1 oră. Se poate "
                "inversa repede și nu înlocuiește analiza zilnică.", cross[0], True)
    if sess.opens_at is not None and today.sum() >= 3:
        start = sess.opens_at.hour * 60 + sess.opens_at.minute
        in_range = today & (mins >= start) & (mins < start + ORB_MINUTES)
        if in_range.sum() == ORB_MINUTES // 15 and mins[-1] >= start + ORB_MINUTES:
            top, bottom = float(h[in_range].max()), float(low[in_range].min())
            way = 1 if c[-1] > top else -1 if c[-1] < bottom else 0
            rvol = _rel_volume(v, mins, days, n - 1) if way else None
            if way and rvol is not None and rvol > ORB_RVOL:
                where = "în sus" if way > 0 else "în jos"
                add("orb", f"{day}:{'up' if way > 0 else 'dn'}", quick,
                    f"{who}: a ieșit {where} din intervalul primelor 30 de minute",
                    f"Prețul a trecut {'peste' if way > 0 else 'sub'} {px(top if way > 0 else bottom)}, limita "
                    f"primelor 30 de minute de la deschidere, cu volum de {fmt.num(rvol, 1)} ori peste normal. "
                    "Semnal rapid, risc mai mare.", way, True)
    if held and today.sum() >= 2:
        vol = np.nan_to_num(v[today])
        if (vol > 0).sum() >= 2:
            typical = (h[today] + low[today] + c[today]) / 3
            cum = np.cumsum(vol)
            vwap = np.where(cum > 0, np.cumsum(typical * vol) / np.where(cum > 0, cum, 1), np.nan)
            before, after = c[today][-2] - vwap[-2], c[today][-1] - vwap[-1]
            way = 1 if before <= 0 < after else -1 if before >= 0 > after else 0
            if way:
                add("vwap", f"{day}:{'up' if way > 0 else 'dn'}", "important",
                    f"{who}: prețul a {'recuperat' if way > 0 else 'pierdut'} VWAP-ul zilei",
                    "VWAP e prețul mediu al zilei, ponderat cu volumul. "
                    + ("Peste el, cumpărătorii de azi sunt pe plus: semn bun, dar nu garanție." if way > 0 else
                       "Sub el, cumpărătorii de azi sunt pe minus: verifică-ți stop-ul și planul."), way)

    # -- move since the previous close and unusual volume
    ref, atr_pct = _num(prev_close), _num(daily_atr_pct)
    if ref and atr_pct and atr_pct > 0:
        change = (c[-1] / ref - 1) * 100
        if abs(change) > MOVE_ATR * atr_pct:
            add("move", f"{day}:{'up' if change > 0 else 'dn'}", "important",
                f"{who}: mișcare mare azi ({fmt.pct(change)})",
                f"Față de închiderea anterioară ({px(ref)}), prețul s-a mișcat de {fmt.num(abs(change) / atr_pct, 1)} "
                "ori cât se mișcă de obicei într-o zi. Verifică știrile înainte să acționezi.", 1 if change > 0 else -1)
    ratio = _rel_volume(v, mins, days, n - 1)
    if ratio is not None and ratio > VOLUME_X:
        add("volume", _iso(df.index[-1]), "info", f"{who}: volum neobișnuit de mare",
            f"În ultimele 15 minute s-a tranzacționat de {fmt.num(ratio, 1)} ori mai mult decât de obicei la această "
            "oră. De multe ori e o veste sau o mișcare mare: verifică știrile.")
    return out


# ------------------------------------------------------------------------------------------------ provisional verdicts

def load_daily(symbols) -> dict[str, pd.DataFrame]:
    """The cached daily bars of `symbols` (the deep scan's files in var/cache/daily; no network)."""
    from trader.data.prices import PriceStore
    return PriceStore(config.CACHE_DAILY).daily(list(symbols), refresh=False)


def _daily_with_today(daily: pd.DataFrame, symbol: str, cls: str, closed15: pd.DataFrame | None,
                      now: pd.Timestamp) -> tuple[pd.DataFrame | None, bool]:
    """(the closed daily bars of the cache plus today's forming bar read from the 15m bars, whether a forming bar was
    added). None bars when there is nothing. No forming bar is added when the 15m bars are not of a day newer than the
    last closed one. The forming bar's volume is neutral (the median of the last 20), as a half day's volume would
    read as a drought."""
    frame = sessions.closed_daily(daily, {"symbol": symbol, "cls": cls}, now)
    frame = frame[["open", "high", "low", "close", "volume"]].astype(float)
    if closed15 is None or not len(closed15):
        return (frame if len(frame) else None), False
    bar = _day_bar(closed15, _session(symbol, cls))
    stamp = pd.Timestamp(bar["date"])
    if len(frame) and stamp <= frame.index[-1]:
        return frame, False
    volume = float(frame["volume"].tail(20).median()) if len(frame) else 0.0
    row = pd.DataFrame({"open": [bar["open"]], "high": [bar["high"]], "low": [bar["low"]], "close": [bar["close"]],
                        "volume": [volume]}, index=pd.DatetimeIndex([stamp]))
    return (pd.concat([frame, row]) if len(frame) else row), True


def provisional(inst: dict, daily_bars: pd.DataFrame, stats, mood_level: str, now) -> dict | None:
    """{v, sc, cf, hl, t}: the consultant's verdict on `daily_bars` (the closed bars, with today's forming bar at the end in
    a run) from `stats`, the exact per-signal statistics the nightly pass 2 gave this instrument (the ``stats`` of its
    row of scan:plans, rebuilt by pipeline.stats_from_json). The history is used whole, as the nightly pass does, and the
    same functions run in the same order (pass 1 and pass 2), so on the same closed bars the verdict, score, confidence
    and headline are the nightly ones. None without statistics or with too little history. Validation is not re-run."""
    rebuilt = pipeline.stats_from_json(stats)
    if rebuilt is None:
        return None
    cls = inst["cls"]
    instrument = universe_mod.Instrument(inst["symbol"], inst["name"], cls, inst["exchange"], inst["currency"],
                                         inst.get("country", ""), bool(inst["tradable"]))
    bars = pipeline.prepared(instrument, daily_bars)
    if len(bars) < config.MIN_BARS_FULL:
        return None
    frame, pivots = signals.build_frame(bars, k=signals.PIVOT_K)
    ev = signals.evaluate(frame, continuous=cls in pipeline.AROUND_THE_CLOCK)
    n = len(frame)
    fired = ev.to_numpy()
    active: dict[str, int] = {}
    for ago in (0, 1):
        for j in np.flatnonzero(fired[n - 1 - ago]):
            active.setdefault(str(ev.columns[j]), ago)
    name = inst["name"] or inst["symbol"]
    contribs = consultant.contributions(active, rebuilt, signals.BY_ID, name, config.PRIMARY_H, n_bars=n)
    close, atr = float(frame["close"].iloc[-1]), float(frame["atr14"].iloc[-1])
    zones = levels.sr_zones(bars, frame["atr14"], pivots)
    support, resistance = levels.nearest(zones, close)
    above = sorted((z for z in zones if close < z.mid), key=lambda z: (z.low, z.high))
    ctx = consultant.Context(weekly_trend=pipeline.weekly_trend(bars), mood=mood_level, liquid=True,
                             tradable=bool(inst["tradable"]), earnings_in_days=None, events_today=[],
                             news_negative_48h=False, asset_class=cls)
    advice = consultant.advise(name, close, atr, contribs, ctx, support, resistance, above,
                               pipeline.last_swing_low(pivots, n), inst["currency"])
    return {"v": VERDICT_CODE[advice.verdict], "sc": int(advice.score), "cf": CONFIDENCE_CODE.get(advice.confidence, ""),
            "hl": advice.headline_ro, "t": _iso(now)}


_VERDICT_WORD = {code: word for word, code in VERDICT_CODE.items()}
_CONFIDENCE_WORD = {code: word for word, code in CONFIDENCE_CODE.items() if code}


def _verdict_code(value) -> str | None:
    if not isinstance(value, str):
        return None
    return VERDICT_CODE.get(value, value if value in ("B", "W", "S", "N") else None)


def _prov_events(inst: dict, new: dict, earlier: dict | None, row: dict | None, now: pd.Timestamp,
                 day: str, ctx: dict) -> list[dict]:
    """The events a HELD symbol's provisional verdict raises: it turned VINDE, or its score fell 20 points or more
    (against the confirmed nightly score, else the earlier provisional one). Never for a symbol that is not held."""
    if not ctx["held"]:
        return []
    symbol, name = inst["symbol"], inst["name"]
    earlier = earlier if isinstance(earlier, dict) else None
    recent = earlier if earlier and (_parse(earlier.get("t")) or pd.Timestamp(0, tz="UTC")) >= now - PROV_FRESH else None
    ref_v = _verdict_code(recent.get("v")) if recent else _verdict_code(row.get("verdict")) if row else None
    ref_sc = (row.get("sc") if row else None)
    if ref_sc is None and recent:
        ref_sc = _num(recent.get("sc"))
    out = []
    if new["v"] == "S" and ref_v not in (None, "S"):
        out.append(_event(symbol, name, "prov", f"{day}:sell", now, "important",
                          f"{name}: analiza provizorie a devenit VINDE",
                          f"Pe ziua în curs, analiza arată acum VINDE (scor {fmt.num(new['sc'], 0)}). E provizoriu, se confirmă la "
                          "închidere. Dacă ai poziția, verifică stop-ul și planul.", ctx, dir_=-1))
    if ref_sc is not None and new["sc"] <= ref_sc - PROV_DROP:
        out.append(_event(symbol, name, "prov", f"{day}:drop", now, "important",
                          f"{name}: scorul provizoriu a scăzut cu {fmt.num(ref_sc - new['sc'], 0)} de puncte",
                          f"Scorul a coborât de la {fmt.num(ref_sc, 0)} la {fmt.num(new['sc'], 0)} față de analiza confirmată. E "
                          "provizoriu, se confirmă la închidere.", ctx, dir_=-1))
    return out


# ------------------------------------------------------------------------------------------------ run: the steps

def _load(store: Store, key: str, default, errors: list[str], want=dict):
    """(value, ok): a missing key gives the default and ok; a failed read, or a value of the wrong kind, gives the
    default and not ok (the caller then does not write that key, and withholds what depends on it)."""
    try:
        value = store.get_json(key, default)
    except StoreError as exc:
        errors.append(f"citire {key}: {exc}")
        return default, False
    except Exception as exc:                                              # noqa: BLE001
        errors.append(f"citire {key}: {type(exc).__name__}: {exc}")
        return default, False
    if value is not default and not isinstance(value, want):
        errors.append(f"citire {key}: formă neașteptată ({type(value).__name__})")
        return default, False
    return value, True


def _prune_seen(seen, now: pd.Timestamp) -> dict[str, str]:
    out = {}
    for key, stamp in (seen.items() if isinstance(seen, dict) else ()):
        moment = _parse(stamp)
        if isinstance(key, str) and moment is not None and now - moment <= SEEN_KEEP:
            out[key] = stamp
    return out


def _price_view(df: pd.DataFrame | None) -> float | None:
    return float(df["close"].iloc[-1]) if df is not None and len(df) else None


def _position_for(symbol: str, lots: list[dict], row: dict | None, cls: str, df: pd.DataFrame | None,
                  errors: list[str]) -> dict | None:
    """The position to raise stop and target events for, with its advice: of several lots of a symbol, the one with
    the highest stop. None when advise_position has nothing to say (no entry price, no last price): a note goes to
    the errors and no alert is raised for it."""
    last = _price_view(df)
    best = None
    for lot in lots:
        inst = {"class": cls, "atr": row.get("atr") if row else None, "last": last,
                "levels": {"zones": row.get("zones") if row else []},
                "advice": {"verdict": _VERDICT_WORD.get(_verdict_code(row.get("verdict"))) if row else None,
                           "confidence": _CONFIDENCE_WORD.get(str(row.get("conf") or "")[:1].upper(), row.get("conf"))
                           if row else None}}
        advice = positions.advise_position(lot, inst)
        if advice is None:
            errors.append(f"poziție {symbol}: lipsesc datele (fără preț sau fără preț de intrare), nicio alertă de "
                          "stop sau țintă")
            continue
        stop = advice.get("stop_now")
        if best is None or (stop if stop is not None else -math.inf) > best[0]:
            best = (stop if stop is not None else -math.inf, lot, advice)
    if best is None:
        return None
    pos = dict(best[1])
    pos["stop"], pos["t1"], pos["advice"] = best[2]["stop_now"], best[2]["target"], best[2]
    return pos


def _news_step(old_news: list, watch: list[str], names: dict, classes: dict, held: list[str], universe_list: list,
               now: pd.Timestamp, errors: list[str]) -> tuple[list, list, bool]:
    """(the stored list, the freshly enriched items, whether the fetch worked). Failed fetches keep the last good copy."""
    problems: list = []
    symbols = [s for s in watch if not s.endswith(("=X", "=F"))]
    try:
        items = newsfeed.collect(symbols, (now.minute // 15) % 4, names, held, now=now.to_pydatetime(),
                                 errors=problems, classes=classes)
    except Exception as exc:                                              # noqa: BLE001
        errors.append(f"știri: {type(exc).__name__}: {exc}")
        return old_news, [], False
    for p in problems:
        errors.append(f"știri: {p.get('source')}: {p.get('error')}" if isinstance(p, dict) else f"știri: {p}")
    if not items:
        if not problems:
            errors.append("știri: nicio sursă nu a dat titluri, se păstrează ultima copie")
        return old_news, [], False
    known = {i.get("id") for i in old_news if isinstance(i, dict)}
    fresh = [i for i in items if i.get("id") not in known]
    enriched = [_drop_broker(i) for i in newsimpact.enrich(fresh, universe_list)] if fresh else []
    return newsfeed.merge(old_news, enriched, now=now.to_pydatetime()), enriched, True


def _drop_broker(item: dict) -> dict:
    """For analyst_* categories a leading broker symbol is the one who writes the note, not the company it is about:
    "Goldman Sachs upgrades Apple" links AAPL, not GS (the linker does it already; this keeps it so)."""
    symbols = list(item.get("symbols") or [])
    if str(item.get("cat") or "").startswith("analyst_") and len(symbols) > 1 and symbols[0] in newsimpact.BROKERS:
        return {**item, "symbols": symbols[1:]}
    return item


def _news_events(enriched: list[dict], held: set, important: set, now: pd.Timestamp, names: dict) -> list[dict]:
    """A strongly positive or negative headline about a held instrument (strength 2 or 3) or a top or starred one
    (strength 3): one important event per symbol and item."""
    out = []
    for item in enriched:
        published = _parse(item.get("t"))
        if published is None or now - published > NEWS_FRESH or item.get("dir") not in (-1, 1):
            continue
        strength = item.get("strength") or 0
        for symbol in item.get("symbols") or []:
            if not ((symbol in held and strength >= 2) or (symbol in important and strength >= 3)):
                continue
            label = item.get("label_ro") or "Veste"
            title = _clip(item.get("title"), 200)
            text = f"„{title}”. {item.get('means_ro') or ''} {item.get('action_ro') or ''}".strip()
            ev = _macro_event("news", f"{symbol}:{item.get('id')}", now, "important", f"{symbol}: {label}",
                              _clip(text, 1200), _app_link(symbol))
            ev.update(id=f"{symbol}:news:{item.get('id')}", symbol=symbol, name=names.get(symbol) or symbol,
                      held=symbol in held, dir=int(item["dir"]))
            out.append(ev)
    return out


def _ro_decimals(text) -> str:
    """A figure from the calendar feed ("0.3%", "1.25M") with the decimal comma the app writes."""
    return re.sub(r"(?<=\d)\.(?=\d)", ",", str(text))


def _bucharest_time(ts: pd.Timestamp) -> str:
    return ts.tz_convert("Europe/Bucharest").strftime("%H:%M")


def _calendar_step(old_cal: list, meta: dict, now: pd.Timestamp, errors: list[str]) -> tuple[list, bool]:
    """(the calendar, whether it was refreshed). `[]` from the fetcher means "keep the last good copy"."""
    last_ok = _parse(meta.get("calendar_ok_at"))
    if last_ok is not None and now - last_ok < CALENDAR_REFRESH and old_cal:
        return old_cal, False
    try:
        week = cal.fetch_week()
    except Exception as exc:                                              # noqa: BLE001
        week = []
        errors.append(f"calendar: {type(exc).__name__}: {exc}")
    if not week:
        errors.append("calendar: nu s-a putut citi, se păstrează ultima copie")
        return old_cal, False
    reactions = {e.get("id"): e.get("reaction") for e in old_cal if isinstance(e, dict) and e.get("reaction")}
    merged = [{**e, "reaction": reactions[e["id"]]} if e.get("id") in reactions else dict(e) for e in week]
    return merged, True


def _reaction_due(calendar: list, now: pd.Timestamp) -> bool:
    """Whether an impact-3 release is inside the window where its 15 or 60 minute reaction can be measured."""
    for e in calendar:
        t = _parse(e.get("t")) if isinstance(e, dict) else None
        if t is not None and e.get("impact") == 3 and t + pd.Timedelta(minutes=REACTION_WINDOWS[0]) <= now \
                < t + pd.Timedelta(minutes=REACTION_WINDOWS[-1]) + REACTION_GIVE_UP:
            return True
    return False


def _calendar_events(calendar: list, frames: dict, now: pd.Timestamp) -> list[dict]:
    """event_soon (impact 3, within 30 minutes) and event_reaction (the measured move 15 and 60 minutes after an
    impact-3 release, from ES=F, NQ=F, EURUSD=X, GC=F and BTC-USD). The measured reaction is also stored on the entry."""
    out = []
    ready = {s: g for s, f in frames.items() if s in REACTION_SYMBOLS and (g := _clean(f)) is not None}
    for e in calendar:
        t = _parse(e.get("t")) if isinstance(e, dict) else None
        if t is None or e.get("impact") != 3:
            continue
        label = e.get("name_ro") or e.get("title") or "Eveniment economic"
        if pd.Timedelta(0) < t - now <= EVENT_SOON:
            facts = []
            if e.get("forecast"):
                facts.append(f"se așteaptă {_ro_decimals(e['forecast'])}")
            if e.get("previous"):
                facts.append(f"data trecută a fost {_ro_decimals(e['previous'])}")
            out.append(_macro_event(
                "event_soon", e["id"], now, "important", f"În 30 de minute: {label}",
                f"{label} ({e.get('cur') or ''}) apare la {_bucharest_time(t)}, ora României"
                + (f"; {', '.join(facts)}" if facts else "")
                + ". Prețurile se pot mișca brusc în jurul orei: ai grijă cu ordinele noi.", "#/stiri"))
        for window in REACTION_WINDOWS:
            if not (t + pd.Timedelta(minutes=window) <= now < t + pd.Timedelta(minutes=window) + REACTION_GIVE_UP):
                continue
            measured = cal.measure_reaction(t.to_pydatetime(), ready, window_min=window) if ready else {}
            moves = {s: p for s, p in measured.items() if s in REACTION_SYMBOLS}
            if not moves:
                continue
            e["reaction"] = {**moves, "window_min": window}
            parts = ", ".join(f"{REACTION_SYMBOLS[s]} {fmt.pct(p)}" for s, p in moves.items())
            out.append(_macro_event("event_reaction", f"{e['id']}:{window}", now, "info",
                                    f"După {label}: reacția pieței",
                                    f"În {window} de minute după anunț: {parts}.", "#/stiri"))
    return out


def _earnings_step(old: list, meta: dict, now: pd.Timestamp, errors: list[str]) -> tuple[list, bool]:
    """Earnings are refreshed once a day, on the first run after 06:00 UTC (Nasdaq takes ~2.6 s per day asked)."""
    last = _parse(meta.get("earnings_ok_at"))
    if now.hour < EARNINGS_FROM_HOUR or (last is not None and last.date() == now.date()):
        return old, False
    try:
        rows = cal.earnings_window(14, today=now.date())
    except Exception as exc:                                              # noqa: BLE001
        rows = []
        errors.append(f"rezultate financiare: {type(exc).__name__}: {exc}")
    if not rows:
        errors.append("rezultate financiare: nu s-au putut citi, se păstrează ultima copie")
        return old, False
    return rows, True


def _mood_step(frames: dict, daily: dict, calendar: list, now: pd.Timestamp, errors: list[str]) -> dict | None:
    """daily.market_mood on the cached daily closes plus today's forming bar from the 15m bars; None when the three
    indices and the VIX are not all there (the old mood stays)."""
    built = {}
    for symbol in daily_mod.MOOD_SYMBOLS:
        df = daily.get(symbol)
        if df is None or not len(df):
            continue
        cls = _guess_cls(symbol)
        try:
            built[symbol] = _daily_with_today(df, symbol, cls, _prepare(frames.get(symbol), symbol, cls, now), now)[0]
        except Exception as exc:                                          # noqa: BLE001
            errors.append(f"stare piață {symbol}: {type(exc).__name__}: {exc}")
    built = {s: f for s, f in built.items() if f is not None and len(f)}
    if not all(s in built for s in ("^GSPC", "^NDX", "^GDAXI", "^VIX")):
        return None
    titles = []
    for e in calendar:
        t = _parse(e.get("t")) if isinstance(e, dict) else None
        if t is not None and e.get("impact") == 3 and e.get("cur") == "USD" and pd.Timedelta(0) <= t - now <= pd.Timedelta(hours=48):
            titles.append(e.get("title") or "")
    result = daily_mod.market_mood(built, titles)
    return {**result, "t": _iso(now)}


def _fit_bundle(bundle: dict) -> dict:
    """Keeps the serialised bundle under MAX_BUNDLE_BYTES: the oldest events, headlines and releases go first."""
    def size() -> int:
        return len(fsutil.dumps_json(bundle).encode("utf-8"))

    for key, floor in (("radar", 100), ("news", 60), ("calendar", 60)):
        while size() > MAX_BUNDLE_BYTES and len(bundle.get(key) or []) > floor:
            bundle[key] = bundle[key][:max(floor, int(len(bundle[key]) * 0.8))]
    return bundle


def _paper_event(e: dict, now: pd.Timestamp) -> dict:
    """A paper-ledger event as the feed shows it: info, or important for fara_date and a possible split; never urgent,
    never held, never a stop type, and with the radar's own timestamp."""
    severity = "important" if e.get("type") == "split_check" or e.get("why") == "fara_date" else "info"
    return {**e, "t": _iso(now), "severity": severity, "held": False, "starred": False, "dir": 0, "tradable": False,
            "cls": e.get("cls") or "", "cur": e.get("cur") or "", "short_term": False, "link": e.get("link") or "#/scor"}


def _write(store: Store, key: str, value, what: str, errors: list[str], attempts: int = 1) -> bool:
    """Puts `value`, trying `attempts` times; a failure that survives them is one note in the errors."""
    failure = None
    for _ in range(attempts):
        try:
            store.put_json(key, value)
            return True
        except Exception as exc:                                          # noqa: BLE001 - StoreError, or a value JSON refuses
            failure = exc
    errors.append(f"scriere {key} ({what}): {type(failure).__name__}: {failure}")
    return False


_RANK = {"urgent": 0, "important": 1}


def _rank(e: dict) -> int:
    return _RANK.get(e.get("severity"), 2)


def _outranks(new: dict, old: dict) -> bool:
    """Whether `new` is a better copy of an event id than `old`: more severe, or as severe and held where the old one is
    not (the order notify.select_alerts keeps copies in)."""
    return (_rank(new), not new.get("held")) < (_rank(old), not old.get("held"))


def _kind_text(e: dict) -> str:
    """How an alert went out, for meta.seen_as: its severity, then ":held" for a position of the owner's."""
    return f"{e.get('severity')}{':held' if e.get('held') else ''}"


def _sent_log(seen: dict, seen_as: dict, feed: list[dict]) -> list[str]:
    """meta.seen as select_alerts' sent log, without the ids whose feed copy outranks the one that was sent (held, or more
    severe): that upgrade may go out once more, and then meta.seen_as records it."""
    by_id = {e["id"]: e for e in feed}
    out = []
    for key, stamp in seen.items():
        e, sent_as = by_id.get(key), seen_as.get(key)
        if e is not None and sent_as is not None:
            severity, _, held = sent_as.partition(":")
            if (_rank(e), not e.get("held")) < (_RANK.get(severity, 2), held != "held"):
                continue
        out.append(f"{key}|{stamp}")
    return out


def _can_send(telegram) -> bool:
    if not telegram:
        return False
    enabled = getattr(telegram, "enabled", None)
    return bool(enabled()) if callable(enabled) else True


def run(store: Store, fetch_intraday, fetch_movers, telegram: notify.Telegram, now=None, universe=None) -> dict:
    """One radar pass; see the module docstring. Returns {events, alerts_sent, watch, errors}; it never raises because a
    source or a step failed (the note goes to the errors), only for a clock without a zone.

    1 load scan:plans, state:owner, paper:ledger and the old live:bundle (a failed read is no missing key)
    2 the watchlist; the 15m bars (5 days) of those whose market is open, plus what the event reactions need
    3 detect per symbol, the market rows, the mood, the provisional verdicts (Level 3)
    4 news: every run (Yahoo rotation slot = minute // 15 % 4), enriched, merged
    5 calendar (refreshed after 60 minutes), event_soon, the measured reactions of impact-3 releases
    6 earnings: once a day, from 06:00 UTC
    7 paper: update_intraday and record_short_term
    8 alerts: select_alerts over the feed, against meta.seen
    9 write live:bundle (before any message is sent), send, correct meta.seen for the failures, write paper:ledger"""
    now = pd.Timestamp.now(tz="UTC").floor("s") if now is None else _utc(now).floor("s")
    errors: list[str] = []
    now_iso = _iso(now)

    # 1 -- load
    plans, ok_plans = _load(store, PLANS_KEY, {}, errors)
    state, ok_state = _load(store, STATE_KEY, {}, errors)
    ledger_raw, ok_ledger = _load(store, LEDGER_KEY, None, errors)
    old, ok_old = _load(store, BUNDLE_KEY, {}, errors)
    old_meta = old.get("meta") if isinstance(old.get("meta"), dict) else {}
    old_feed = [e for e in old.get("radar") or [] if isinstance(e, dict) and isinstance(e.get("id"), str)]
    old_news = [i for i in old.get("news") or [] if isinstance(i, dict)]
    old_cal = [e for e in old.get("calendar") or [] if isinstance(e, dict)]
    old_market = {m.get("s"): m for m in old.get("market") or [] if isinstance(m, dict)}
    old_prov = old.get("prov") if isinstance(old.get("prov"), dict) else {}
    old_bars = ({k: v for k, v in old_meta["bars_seen"].items() if isinstance(v, str)}
                if isinstance(old_meta.get("bars_seen"), dict) else {})
    ledger = ledger_raw if isinstance(ledger_raw, dict) else paper.new_ledger()
    ledger_before = fsutil.dumps_json(ledger)

    uni_list = list(universe) if universe is not None else _default_universe()
    inst_by_sym = {v["symbol"]: v for v in (_inst_view(i) for i in uni_list) if v}
    uni_objs = [universe_mod.Instrument(v["symbol"], v["name"], v["cls"], v["exchange"], v["currency"], v["country"],
                                        v["tradable"]) for v in inst_by_sym.values()]
    rows = _plan_rows(plans)
    lots = _positions(state)
    held = {p["symbol"] for p in lots}
    stars = set(_stars(state))
    top = [r["s"] for r in _top_rows(plans)[:TOP_WATCH]]

    # 2 -- watchlist and bars
    movers: list[str] = []
    try:
        movers = [s for s in (fetch_movers() or []) if isinstance(s, str)]
    except Exception as exc:                                              # noqa: BLE001
        errors.append(f"mișcări mari: {type(exc).__name__}: {exc}")
    if inst_by_sym:
        movers = [s for s in movers if s in inst_by_sym]                  # outside the universe: not analysed here
    watch = build_watchlist(plans, state, ledger, movers)

    def info(symbol: str) -> dict:
        row, inst = rows.get(symbol) or {}, inst_by_sym.get(symbol) or {}
        return {"name": row.get("n") or inst.get("name") or MARKET_NAMES.get(symbol) or symbol,
                "cls": row.get("c") or inst.get("cls") or _guess_cls(symbol),
                "cur": row.get("cur") or inst.get("currency") or "",
                "tradable": bool(inst["tradable"]) if inst else bool(row)}

    open_now = [s for s in watch if session_open(s, info(s)["cls"], now, SESSION_BEFORE_MIN, SESSION_AFTER_MIN)]
    extra = []
    if _reaction_due(old_cal, now):
        extra = [s for s in REACTION_SYMBOLS if s not in open_now and session_open(s, _guess_cls(s), now)]
    asked = open_now + extra
    frames: dict[str, pd.DataFrame] = {}
    if asked:
        try:
            got = fetch_intraday(asked) or {}
            frames = {s: f for s, f in got.items() if isinstance(s, str) and f is not None}
        except Exception as exc:                                          # noqa: BLE001
            errors.append(f"bare de 15 minute: {type(exc).__name__}: {exc}")
        gone = [s for s in open_now if s not in frames]
        if gone:
            errors.append(f"bare de 15 minute: fără date pentru {len(gone)} simboluri ({', '.join(gone[:5])}"
                          f"{'…' if len(gone) > 5 else ''})")
    closed: dict[str, pd.DataFrame] = {}
    for s in open_now:
        df = _prepare(frames.get(s), s, info(s)["cls"], now)
        if df is not None:
            closed[s] = df

    # 3 -- events per symbol, market rows
    new_events: list[dict] = []
    market_now: dict[str, dict] = {}
    bars_seen: dict[str, str] = {}
    names = {s: info(s)["name"] for s in watch}
    for s in open_now:
        df = closed.get(s)
        if df is None:
            continue
        try:
            meta_s = info(s)
            row = rows.get(s)
            prev = _prev_close(df, _session(s, meta_s["cls"]), row)
            last = float(df["close"].iloc[-1])
            if s in KEY_MARKETS:
                market_now[s] = {"s": s, "n": MARKET_NAMES.get(s) or meta_s["name"], "l": float(f"{last:.7g}"),
                                 "ch": round((last / prev - 1) * 100, 2) if prev else None,
                                 "t": _iso(df.index[-1] + BAR)}
            atr = row.get("atr") if row else None
            atr_pct = atr / (row.get("last") or last) * 100 if atr else None
            ctx = {"cls": meta_s["cls"], "cur": meta_s["cur"], "tradable": meta_s["tradable"], "starred": s in stars,
                   "held": s in held}
            position = None
            if s in held:
                position = _position_for(s, [p for p in lots if p["symbol"] == s], row, meta_s["cls"], df, errors)
                ctx["levels"] = position is not None
            new_events += detect(s, meta_s["name"], frames.get(s), row.get("plan") if row else None, position, atr_pct,
                                 prev, now, ctx=ctx, since=old_bars.get(s))
            if ok_state and ok_plans:                                     # positions or plans unknown: look again next run
                bars_seen[s] = _iso(df.index[-1])
        except Exception as exc:                                          # noqa: BLE001 - one symbol never stops the rest
            errors.append(f"{s}: {type(exc).__name__}: {exc}")

    # 3b -- the mood and the provisional verdicts need the daily bars. Every symbol of the watchlist that trades now and
    # whose row of scan:plans has the nightly statistics gets a provisional verdict, the owner's positions first
    prov_syms = [s for s in watch if s in closed and (rows.get(s) or {}).get("stats") is not None][:PROV_MAX]
    mood, prov = old.get("mood") if isinstance(old.get("mood"), dict) else {}, {}
    daily: dict[str, pd.DataFrame] = {}
    try:
        daily = load_daily(list(dict.fromkeys(list(daily_mod.MOOD_SYMBOLS) + prov_syms))) or {}
    except Exception as exc:                                              # noqa: BLE001
        errors.append(f"bare zilnice: {type(exc).__name__}: {exc}")
    # step 5 comes first for the calendar: the mood reads its high-impact events
    calendar, cal_fresh = _calendar_step(old_cal, old_meta, now, errors)
    try:
        fresh_mood = _mood_step(frames, daily, calendar, now, errors) if daily else None
    except Exception as exc:                                              # noqa: BLE001
        fresh_mood = None
        errors.append(f"stare piață: {type(exc).__name__}: {exc}")
    if fresh_mood:
        if mood.get("level") and mood.get("level") != fresh_mood["level"]:
            new_events.append(_macro_event("mood", f"{now.strftime('%Y-%m-%d')}:{fresh_mood['level']}", now, "important",
                                           f"Starea pieței: {fresh_mood['level']}", fresh_mood["text_ro"], "#/azi"))
        mood = fresh_mood
    if daily:
        started = time.monotonic()
        for s in prov_syms:
            if time.monotonic() - started > PROV_BUDGET_S:
                errors.append(f"analiză provizorie: s-a oprit după {PROV_BUDGET_S:g} s, restul la rulajul următor")
                break
            df15, frame = closed[s], daily.get(s)
            meta_s = info(s)
            if frame is None or now - (df15.index[-1] + BAR) > MAX_BAR_AGE:   # no daily bars, or a closed market
                continue
            day = _minutes(df15.index, _session(s, meta_s["cls"]))[1][-1]
            try:
                view = {"symbol": s, "name": meta_s["name"], "cls": meta_s["cls"], "currency": meta_s["cur"],
                        "exchange": (inst_by_sym.get(s) or {}).get("exchange", ""), "tradable": meta_s["tradable"],
                        "country": (inst_by_sym.get(s) or {}).get("country", "")}
                bars, forming = _daily_with_today(frame, s, meta_s["cls"], df15, now)
                # only with a forming bar newer than the closed ones: otherwise it would just be the nightly verdict
                result = (provisional(view, bars, rows[s]["stats"], mood.get("level") or "PRUDENȚĂ", now)
                          if forming and bars is not None else None)
            except Exception as exc:                                      # noqa: BLE001
                errors.append(f"analiză provizorie {s}: {type(exc).__name__}: {exc}")
                continue
            if result is None:
                continue
            prov[s] = result
            new_events += _prov_events(view, result, old_prov.get(s), rows.get(s), now, day,
                                       {"cls": meta_s["cls"], "cur": meta_s["cur"], "tradable": meta_s["tradable"],
                                        "starred": s in stars, "held": s in held})
    for s, entry in old_prov.items():                                     # still in session, not recomputed this run
        stamp = _parse(entry.get("t")) if isinstance(entry, dict) else None
        if s not in prov and s in closed and stamp is not None and now - stamp < pd.Timedelta(minutes=45):
            prov[s] = entry

    # 4 -- news
    news, enriched, news_ok = _news_step(old_news, watch, names, {s: info(s)["cls"] for s in watch}, sorted(held),
                                         uni_objs, now, errors)
    new_events += _news_events(enriched, held, set(top) | stars, now, names)

    # 5 -- calendar events
    new_events += _calendar_events(calendar, frames, now)

    # 6 -- earnings
    earnings, earn_fresh = _earnings_step([r for r in old.get("earnings") or [] if isinstance(r, dict)], old_meta, now, errors)

    # 7 -- paper
    paper_events: list[dict] = []
    if ok_ledger and ok_old:
        try:
            feed15 = {s: f for s in frames if (f := _prepare(frames[s], s, info(s)["cls"], now, closed=False)) is not None}
            paper_events = paper.update_intraday(ledger, feed15, now=now.to_pydatetime())
            paper.record_short_term(ledger, [e for e in new_events if e["type"] == "trend"], feed15,
                                    now=now.to_pydatetime())
        except Exception as exc:                                          # noqa: BLE001
            errors.append(f"paper trading: {type(exc).__name__}: {exc}")
            ledger = None
    paper_ok = ok_ledger and ok_old and ledger is not None
    new_events += [_paper_event(e, now) for e in paper_events if isinstance(e, dict) and e.get("id")]

    # 8 -- the feed and the alerts
    best: dict[str, dict] = {}
    for e in new_events:                                                  # one copy of each id: the best one
        if e["id"] not in best or _outranks(e, best[e["id"]]):
            best[e["id"]] = e
    place = {e["id"]: i for i, e in enumerate(old_feed)}
    added, upgraded = [], []
    for e in best.values():
        i = place.get(e["id"])
        if i is None:
            added.append(e)
        elif _outranks(e, old_feed[i]):                                   # held, or more severe, than the stored copy
            old_feed[i] = e
            upgraded.append(e)
    horizon = now - FEED_KEEP
    feed = sorted(added + old_feed, key=lambda e: str(e.get("t") or ""), reverse=True)
    feed = [e for e in feed if (_parse(e.get("t")) or now) >= horizon][:FEED_MAX]
    seen = _prune_seen(old_meta.get("seen"), now)
    sent_as = old_meta.get("seen_as") if isinstance(old_meta.get("seen_as"), dict) else {}
    seen_as = {k: v for k, v in sent_as.items() if k in seen and isinstance(v, str)}
    chosen: list[dict] = []
    undo: dict[str, tuple] = {}
    if ok_old and ok_state and _can_send(telegram):
        prefs = ((state.get("settings") or {}).get("alerts")) if isinstance(state.get("settings"), dict) else None
        chosen = notify.select_alerts(feed, prefs if isinstance(prefs, dict) else {}, _sent_log(seen, seen_as, feed),
                                      now.to_pydatetime())
        for e in chosen:
            undo[e["id"]] = (seen.get(e["id"]), seen_as.get(e["id"]))
            seen[e["id"]] = now_iso
            seen_as[e["id"]] = _kind_text(e)

    # 9 -- write, then send
    market = [market_now.get(s) or old_market.get(s) for s in KEY_MARKETS]
    market = [m for m in market if m]
    bars_seen = {s: v for s, v in {**old_bars, **bars_seen}.items() if s in set(watch)}
    meta = {**old_meta, "radar_ok_at": now_iso, "errors": errors[:MAX_ERRORS], "seen": seen, "seen_as": seen_as,
            "bars_seen": bars_seen}
    if news_ok:
        meta["news_ok_at"] = now_iso
    if cal_fresh:
        meta["calendar_ok_at"] = now_iso
    if earn_fresh:
        meta["earnings_ok_at"] = now_iso
    bundle = {"schema": 1, "updated_at": now_iso, "radar": feed, "market": market, "news": news, "calendar": calendar,
              "earnings": earnings, "mood": mood, "prov": prov, "meta": meta}
    bundle = _fit_bundle(bundle)
    written = ok_old and _write(store, BUNDLE_KEY, bundle, "pachetul live", errors)
    sent = 0
    if written and chosen:
        failed = []
        for k, e in enumerate(chosen):
            if k:
                _sleep(SEND_PAUSE_S)
            try:
                ok = bool(telegram.send(notify.format_event(e, os.environ.get("TRADER_BASE_URL", ""))))
            except Exception as exc:                                      # noqa: BLE001 - a fake may raise, the real one never does
                errors.append(f"telegram: {type(exc).__name__}")
                ok = False
            if ok:
                sent += 1
            else:
                failed.append(e["id"])
                for table, before in zip((seen, seen_as), undo[e["id"]]):     # back to what was recorded before
                    if before is None:
                        table.pop(e["id"], None)
                    else:
                        table[e["id"]] = before
        if failed:                                                        # so that the next run tries them again
            meta["errors"] = errors[:MAX_ERRORS]
            _write(store, BUNDLE_KEY, bundle, "corectarea mesajelor netrimise", errors, attempts=2)
    if written and paper_ok and fsutil.dumps_json(ledger) != ledger_before:
        _write(store, LEDGER_KEY, ledger, "paper trading", errors)
    log.info("radar: %d new events, %d alerts sent, %d symbols watched, %d errors", len(added) + len(upgraded), sent,
             len(watch), len(errors))
    return {"events": len(added) + len(upgraded), "alerts_sent": sent, "watch": len(watch), "errors": errors}
