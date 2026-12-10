"""Planul zilei (the day's plan): before each session opens, 0-2 breakout setups the owner turns into XTB pending orders.

Free price data for the EU markets is 10-15 minutes late, so the app cannot say "enter now". Instead, before a session
opens it publishes the levels of up to two setups (each one risks about 10 EUR against the 20 EUR a day the owner
allows himself); the owner places each one at XTB as a Buy Stop or Sell Stop with a stop loss and a take profit
attached, and XTB executes it in real time.

The rule, "spargerea maximului/minimului de ieri". For a trading day D only the data up to D-1 is used (no look-ahead):

* ATR = ATR14 of the daily bars (``indicators.atr``), SMA20 of the daily closes (the daily bars: see below);
* long only when close(D-1) > SMA20(D-1), short only when close(D-1) < SMA20(D-1);
* long: entry = high(D-1) + 0.05 ATR, stop = entry - 0.35 ATR, target = entry + 2 (entry - stop); short: the mirror
  image (entry = low(D-1) - 0.05 ATR). The same numbers for every instrument: nothing is tuned per instrument.

The simulation (``simulate``) runs the rule on the hourly bars of D inside the session window [open, exit). Bar
timestamps are bar starts (US stock hourly bars start at :30). The first bar that starts before the end of the entry
window and whose high (low, for a short) reaches the entry fills at max(entry, bar open): a gap through the level is a
worse fill. A bar that touches both the stop and the target counts as a stop, also the fill bar; no stop and no target
means the trade is closed at the close of the last bar that starts before the exit time. The result is in R (1R =
entry - stop) minus the round-trip cost: cost_bps / 1e4 * fill / (entry - stop). Two small choices beyond that, both on
the cautious side: a stop is filled at the bar's open when a later bar opens through it, and a gap fill through the
target pays nothing beyond the fill.

``history_stats`` runs the rule over the last 730 days for each (instrument, direction), the trend filter applied:
n, win rate, average R, total R, profit factor, worst losing streak, and the average R of the first and of the second
half of the trades in time order (``halves``). A setup is *eligible* only with n >= 30, an average R of at least +0.10
after costs, and an average R above zero in BOTH halves (an edge that lives in one half of the two years is a streak, not
a rule). (Many instruments times two directions are tested at once, so some pass by luck; the paper ledger below is the
forward check.) ``make_plan`` builds the day's plan from the last completed daily bar
before today, in the plan's time zone: direction from the trend, skip what is not eligible, what the price already went
through, stocks with earnings today or the evening before, and what the 10 EUR risk cannot buy even at the minimum lot
or what would need more than 300 EUR of margin at the minimum lot (the volume is cut to the margin cap first); the top
two by average R are kept.

The daily bars the rule reads (levels, ATR14, SMA20) are built from the hourly bars and from nothing else
(``daily_bars``): one bar per local day of the plan's time zone, from the same frame the simulation and the price check
use. A stock or an index counts the hourly bars inside the session window; forex and crypto, which trade around the
clock, count the whole calendar day in Berlin. D-1 is therefore the last complete local day of that frame before today, and
no other source can disagree with it: not a cached daily frame that a failed refresh left at D-2, and not Yahoo's daily
bars, which are dividend-adjusted (the hourly ones are not: the daily close of ALV.DE is 13% under the hourly close two
years back) and whose official close differs from the last hourly close by the closing auction. An instrument whose last
such day is older than MAX_BAR_AGE_DAYS, or whose data refresh reported an error, gets no item.

The paper ledger (``dayplan:ledger``, a list of at most 400 rows, whole days only) tests the live plans without money:
every run evaluates the items that are due, with the same simulation on the real hourly bars, and applies the daily rule
of the owner: taking each day's fills in time order, after 2 losses or -20 EUR no later fill counts (status "oprit —
regula zilei", 0 EUR). An item is due EVAL_DELAY (75 minutes) after the exit time of its plan, once the last bar is
complete and past Yahoo's delay. The plans carry the paper score of the last 20 trading days (``paper_summary``: the real
number of days covered, and the first).

Nothing waiting for an evaluation is ever lost. The items of the stored plans (``dayplan:eu``, ``dayplan:us``) and of the
list ``dayplan:pending`` are evaluated first; a plan about to be replaced by today's hands its items that have no ledger
row yet over to ``dayplan:pending``, with the plan metadata they need (``entries_of``), BEFORE it is replaced. An item
whose bars are missing, throttled or not there yet (an exchange holiday has no bars at all) waits there for a later run;
after NO_DATA_DAYS days it gets a final row with the status "fără date" and 0 EUR (``no_data_rows``).

A plan is published (stored and sent) only before its session opens: a late or manual run after the open stores and sends
nothing, as the levels may be passed already, but still evaluates what is due (see ``trader.jobs.dayplan``).

The XTB contract sizes, lot steps and costs in INSTRUMENTS are approximate: the owner checks them in XTB (the message
asks to check the loss shown at the stop loss, about 10 EUR).
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from trader import config, fmt
from trader.analysis import indicators
from trader.data import calendar as cal
from trader.data import prices

log = logging.getLogger(__name__)

# ------------------------------------------------------------------------------------------------------- constants

RISK_EUR = 10.0                 # the most the owner risks on one trade (the loss at the stop)
MARGIN_MAX_EUR = 300.0          # the most margin one item may need (the volume is cut to fit)
DAY_LOSS_EUR = 20.0             # after losing this much in a day ...
DAY_LOSSES = 2                  # ... or after this many losing trades, the owner stops for the day
HISTORY_DAYS = 730              # the history the rule is measured on (Yahoo's hourly limit)
HOURLY_PERIOD = "729d"          # what is asked of Yahoo: it refuses more than 730 days, a day less is clear of rounding
MIN_TRADES = 30                 # a setup needs this many past trades ...
MIN_AVG_R = 0.10                # ... and this average R after costs to be eligible
TOP_N = 2                       # items per session: each risks ~10 EUR against the 20 EUR a day
ATR_N, SMA_N = 14, 20
BUFFER_ATR, STOP_ATR, REWARD_R = 0.05, 0.35, 2.0
WARMUP_BARS = 40                # daily bars needed before the rule is used (ATR is seeded with its first bar)
MAX_BAR_AGE_DAYS = 6            # the last daily bar may be this old (a weekend and a holiday), no more
PRE_OPEN_MINUTES = 120          # a bar that started this recently before the open shows the price at the open
MIN_BARS = 3                    # a day with fewer hourly bars in the window is a gap in the data (a half day has 3 to 5)
ROUND_CLOCK_BARS = 12           # ... and for a market that trades around the clock, with fewer than this many bars in the calendar day
                                # (the first hour of the forex week on a Sunday evening is no day)
BAR_MINUTES = 60
LEDGER_MAX = 400
PAPER_DAYS = 20
LEDGER_KEY = "dayplan:ledger"
PENDING_KEY = "dayplan:pending"
EVAL_DELAY = timedelta(minutes=75)      # a plan is evaluated this long after its exit time: the last bar is complete and past Yahoo's delay
NO_DATA_DAYS = 5                        # an item that still has no bars this many days after its exit time gets a final row
ISO = "%Y-%m-%dT%H:%M:%SZ"
UTC = timezone.utc

BUY, SELL = "buy", "sell"
ORDER = {BUY: "Buy Stop", SELL: "Sell Stop"}
NOT_FILLED, TP, SL, TIME_EXIT, DAY_RULE = "neactivat", "TP", "SL", "închis la final", "oprit — regula zilei"
NO_DATA = "fără date"           # the status of an item whose bars never came: 0 EUR, never counted as a trade
TRADED = (TP, SL, TIME_EXIT)

# The owner's rules in words, shared by the Telegram text and (the same sentences) the card of the app (web/lib/dayplan.js).
# DAY_RULE_TEXT is apply_day_rule in words: it is made from its two constants, and a test holds the two together.
XTB_ORDERS_TEXT = ("XTB trebuie să arate Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE). Dacă XTB arată Buy Limit sau Sell "
                   "Limit, prețul a trecut deja de nivel: nu pune ordinul.")        # XTB turns an order whose price was passed into a LIMIT order
DAY_RULE_TEXT = (f"După {DAY_LOSSES} pierderi sau {fmt.MINUS}{fmt.num(DAY_LOSS_EUR, 0)} € azi, anulează ordinele rămase și "
                 f"nu mai pune planul SUA.")

_DAYS_RO = ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică")      # date.weekday(): Monday = 0
_MONTHS_RO = ("ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "nov", "dec")


class Session(NamedTuple):
    key: str
    label: str              # in the message
    tz: str
    open: time
    entries_until: time
    exit: time


SESSIONS = {
    "eu": Session("eu", "Europa", "Europe/Berlin", time(9, 0), time(13, 0), time(17, 15)),
    "us": Session("us", "SUA", "America/New_York", time(9, 30), time(12, 0), time(15, 45)),
}
PLAN_ORDER = ("eu", "us")


class Instr(NamedTuple):
    symbol: str             # Yahoo
    xtb: str                # the name to look for at XTB
    plan: str               # "eu" or "us"
    contract: float         # value, in the quote currency, of a price move of 1.0 for 1 lot
    ccy: str                # the quote currency
    min_lot: float
    step: float             # lot step
    cost_bps: float         # round-trip cost: spread and slippage, in basis points of the price
    decimals: int           # decimals of the prices in the plan
    stock: bool = False     # a stock CFD: earnings matter
    round_clock: bool = False   # trades around the clock (forex, crypto): its day is the calendar day of the plan's time zone
    leverage: float = 20.0      # the ESMA retail leverage of its class: forex majors 30, indices and gold 20, stocks 5, crypto 2


def _stock(symbol: str, xtb: str, plan: str, ccy: str, cost_bps: float) -> Instr:
    return Instr(symbol, xtb, plan, 1.0, ccy, 1.0, 1.0, cost_bps, 2, True, leverage=5.0)


# The XTB contract values, lot steps, costs and leverages are approximate (the leverages are the ESMA limits for retail
# clients: forex majors 30:1, indices and gold 20:1, stocks 5:1, crypto 2:1); the owner checks them in XTB. The decimals are the pip
# for forex (as the app shows forex), one for indices and crypto, two for stocks: a price with fewer digits than the
# platform's own is always a valid order price.
# Spot gold (XTB: GOLD, 100 USD, 0.01 lot, 3 bps) is left out: Yahoo has no spot source (XAUUSD=X, XAU=X, XAUUSD, XAU-USD
# and XAUEUR=X all answer "no data", hourly and daily, probed 2026-12-10) and the futures GC=F trade well above spot, which
# would put the levels in the wrong place. Add the row, plan "eu", once a spot symbol exists.
INSTRUMENTS: tuple[Instr, ...] = (
    Instr("^GDAXI", "DE40", "eu", 25.0, "EUR", 0.01, 0.01, 2.0, 1),
    Instr("^STOXX50E", "EU50", "eu", 10.0, "EUR", 0.01, 0.01, 3.0, 1),
    Instr("^FTSE", "UK100", "eu", 10.0, "GBP", 0.01, 0.01, 3.0, 1),
    Instr("EURUSD=X", "EURUSD", "eu", 100000.0, "USD", 0.01, 0.01, 1.5, 4, round_clock=True, leverage=30.0),
    Instr("GBPUSD=X", "GBPUSD", "eu", 100000.0, "USD", 0.01, 0.01, 1.5, 4, round_clock=True, leverage=30.0),
    Instr("AUDUSD=X", "AUDUSD", "eu", 100000.0, "USD", 0.01, 0.01, 1.5, 4, round_clock=True, leverage=30.0),
    Instr("USDJPY=X", "USDJPY", "eu", 100000.0, "JPY", 0.01, 0.01, 1.5, 2, round_clock=True, leverage=30.0),
    Instr("BTC-USD", "BITCOIN", "eu", 1.0, "USD", 0.01, 0.01, 25.0, 1, round_clock=True, leverage=2.0),
    Instr("ETH-USD", "ETHEREUM", "eu", 1.0, "USD", 0.01, 0.01, 30.0, 1, round_clock=True, leverage=2.0),
    _stock("SAP.DE", "SAP.DE", "eu", "EUR", 15.0),
    _stock("SIE.DE", "SIE.DE", "eu", "EUR", 15.0),
    _stock("ALV.DE", "ALV.DE", "eu", "EUR", 15.0),
    _stock("DTE.DE", "DTE.DE", "eu", "EUR", 15.0),
    _stock("AIR.PA", "AIR.FR", "eu", "EUR", 15.0),
    _stock("MC.PA", "MC.FR", "eu", "EUR", 15.0),
    _stock("TTE.PA", "TTE.FR", "eu", "EUR", 15.0),
    _stock("ASML.AS", "ASML.NL", "eu", "EUR", 15.0),
    _stock("SAN.MC", "SAN.ES", "eu", "EUR", 15.0),
    _stock("ENEL.MI", "ENEL.IT", "eu", "EUR", 15.0),
    Instr("^GSPC", "US500", "us", 50.0, "USD", 0.01, 0.01, 2.0, 1),
    Instr("^NDX", "US100", "us", 20.0, "USD", 0.01, 0.01, 2.0, 1),
    *(_stock(s, f"{s}.US", "us", "USD", 10.0) for s in
      ("AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "NFLX", "AVGO", "JPM", "PLTR")),
)
BY_SYMBOL = {i.symbol: i for i in INSTRUMENTS}
RATE_SYMBOLS = {"USD": "EURUSD=X", "GBP": "EURGBP=X", "JPY": "EURJPY=X"}      # units of the currency per 1 EUR


def plan_instruments(session: str) -> list[Instr]:
    return [i for i in INSTRUMENTS if i.plan == session]


def plan_symbols(session: str) -> list[str]:
    """Every symbol the plan reads: its instruments (hourly bars) and the rates that convert their currencies to EUR
    (daily bars)."""
    return [i.symbol for i in plan_instruments(session)] + list(RATE_SYMBOLS.values())


def plan_key(session: str) -> str:
    return f"dayplan:{session}"


def default_session(now: datetime) -> str:
    """"eu" before 12:00 in Berlin, "us" from then on (the Worker starts the EU plan at 08:37 and the US one at 15:07)."""
    return "eu" if now.astimezone(ZoneInfo(SESSIONS["eu"].tz)).hour < 12 else "us"


# ---------------------------------------------------------------------------------------------------- time helpers

def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _utc_at(day: date, session: Session, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=ZoneInfo(session.tz)).astimezone(UTC)


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime(ISO)


def _parse(text) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def previous_weekday(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


# ---------------------------------------------------------------------------------------------------- the rule

class Setup(NamedTuple):
    direction: str
    entry: float
    stop: float
    target: float


def make_setup(direction: str, high: float, low: float, atr: float) -> Setup:
    """The levels of day D from the high and low of D-1 and the ATR14 of D-1."""
    if direction == BUY:
        entry = high + BUFFER_ATR * atr
        stop = entry - STOP_ATR * atr
        return Setup(BUY, entry, stop, entry + REWARD_R * (entry - stop))
    entry = low - BUFFER_ATR * atr
    stop = entry + STOP_ATR * atr
    return Setup(SELL, entry, stop, entry - REWARD_R * (stop - entry))


def trend(close: float, sma: float) -> str | None:
    """The one direction the trend filter allows: above the SMA20 only long, below it only short, on it none."""
    if not (math.isfinite(close) and math.isfinite(sma)):
        return None
    return BUY if close > sma else SELL if close < sma else None


class Daily(NamedTuple):
    """The daily features, as arrays: bar i holds the date and what is known at its close."""
    dates: np.ndarray       # datetime64[D], sorted
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    atr: np.ndarray
    sma: np.ndarray


def daily_bars(hourly: pd.DataFrame | None, instr: Instr, session: Session) -> pd.DataFrame:
    """The daily bars of the rule, built from the hourly bars and nothing else: one bar per local day of the plan's time
    zone (open of its first bar, highest high, lowest low, close of its last bar), indexed by the local date. A stock or an
    index counts the hourly bars that start inside the session window [open, exit), forex and crypto (``round_clock``) all
    the bars of the calendar day in that zone (Berlin for the EU plan). A day with fewer than MIN_BARS bars in the window
    (ROUND_CLOCK_BARS in the calendar day) is a gap in the data, or the first hour of the forex week, and is no bar."""
    columns = ["open", "high", "low", "close"]
    if hourly is None or len(hourly) == 0:
        return pd.DataFrame(columns=columns, dtype=float, index=pd.DatetimeIndex([], dtype="datetime64[ns]"))
    frame = hourly.sort_index()
    local = frame.index.as_unit("ns").tz_convert(session.tz)
    if instr.round_clock:
        keep, need = np.ones(len(frame), dtype=bool), ROUND_CLOCK_BARS
    else:
        minute = (local.hour * 60 + local.minute).to_numpy()
        keep, need = (minute >= _minutes(session.open)) & (minute < _minutes(session.exit)), MIN_BARS
    frame, local = frame[keep], local[keep]
    grouped = frame[columns].astype(float).groupby(local.normalize().tz_localize(None).as_unit("ns"))
    bars = pd.DataFrame({"open": grouped["open"].first(), "high": grouped["high"].max(), "low": grouped["low"].min(),
                         "close": grouped["close"].last(), "bars": grouped["close"].size()})
    return bars[bars["bars"] >= need][columns]


def daily_features(hourly: pd.DataFrame | None, instr: Instr, session: Session) -> Daily:
    bars = daily_bars(hourly, instr, session)
    if len(bars) == 0:
        none = np.array([], dtype=float)
        return Daily(np.array([], dtype="datetime64[D]"), none, none, none, none, none)
    return Daily(bars.index.to_numpy().astype("datetime64[D]"), bars["high"].to_numpy(), bars["low"].to_numpy(),
                 bars["close"].to_numpy(), indicators.atr(bars, ATR_N).to_numpy(),
                 indicators.sma(bars["close"], SMA_N).to_numpy())


class Skip(Exception):
    """An instrument that gets no setup today; the message is the reason, in Romanian."""


def bar_before(feat: Daily, day: date) -> int:
    """The index of the last daily bar dated before `day`: D-1, the last complete local day of the hourly frame before
    today. Skip when there is none, too little history, or that day is older than MAX_BAR_AGE_DAYS (a weekend and a
    holiday): a longer gap is missing data, not a closed exchange."""
    at = np.datetime64(day)
    j = int(np.searchsorted(feat.dates, at, side="left")) - 1
    if j < WARMUP_BARS:
        raise Skip("istoric prea scurt pentru calcul")
    age = int((at - feat.dates[j]).astype(int))
    if age > MAX_BAR_AGE_DAYS:
        raise Skip(f"datele de preț sunt vechi (ultima zi completă: {feat.dates[j]})")
    return j


# ---------------------------------------------------------------------------------------------- the simulation

class DayBars(NamedTuple):
    """One trading day's hourly bars inside [open, exit) of the session, with `before`: the close of the bar that started
    within PRE_OPEN_MINUTES before the open, the price at the open of a market that trades around the clock (else None)."""
    ts: np.ndarray          # int64: bar starts, ns since the epoch, UTC
    minute: np.ndarray      # minutes after local midnight of each bar start
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    before: float | None


def split_days(hourly: pd.DataFrame | None, session: Session) -> dict[date, DayBars]:
    """The hourly bars (UTC index, bar starts) cut into local days, each with its bars inside [open, exit) only."""
    if hourly is None or len(hourly) == 0:
        return {}
    index = hourly.index.as_unit("ns")
    local = index.tz_convert(session.tz)
    minute = (local.hour * 60 + local.minute).to_numpy()
    key = (local.year * 10000 + local.month * 100 + local.day).to_numpy()
    ts = index.asi8
    o, h, l, c = (hourly[name].to_numpy(dtype=float) for name in ("open", "high", "low", "close"))
    open_m, exit_m = _minutes(session.open), _minutes(session.exit)
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)]
    out: dict[date, DayBars] = {}
    for a, b in zip(starts, ends):
        m = minute[a:b]
        inside = np.flatnonzero((m >= open_m) & (m < exit_m)) + a
        if inside.size == 0:
            continue
        pre = np.flatnonzero((m >= open_m - PRE_OPEN_MINUTES) & (m < open_m)) + a
        k = int(key[a])
        out[date(k // 10000, k // 100 % 100, k % 100)] = DayBars(
            ts[inside], minute[inside], o[inside], h[inside], l[inside], c[inside], float(c[pre[-1]]) if pre.size else None)
    return out


class Outcome(NamedTuple):
    status: str                 # NOT_FILLED, TP, SL or TIME_EXIT
    r: float                    # in R, after the cost; 0 when nothing was filled
    fill: float | None
    exit: float | None
    fill_ns: int | None         # start of the fill bar
    done_ns: int | None         # when the trade is over: the end of the exit bar, at most the exit time


_NOT_FILLED = Outcome(NOT_FILLED, 0.0, None, None, None, None)


def simulate(setup: Setup, bars: DayBars, session: Session, cost_bps: float) -> Outcome:
    """One day of the rule on the hourly bars of the session window (see the module docstring for the rules)."""
    buy = setup.direction == BUY
    entry, stop, target = setup.entry, setup.stop, setup.target
    risk = abs(entry - stop)
    n, until = len(bars.ts), _minutes(session.entries_until)
    fill_at = -1
    if risk > 0:
        for i in range(n):
            if bars.minute[i] >= until:
                break
            if (bars.high[i] >= entry) if buy else (bars.low[i] <= entry):
                fill_at = i
                break
    if fill_at < 0:
        return _NOT_FILLED
    fill = float(max(entry, bars.open[fill_at]) if buy else min(entry, bars.open[fill_at]))
    status, price, last = TIME_EXIT, float(bars.close[n - 1]), n - 1
    for i in range(fill_at, n):
        hit_stop = (bars.low[i] <= stop) if buy else (bars.high[i] >= stop)
        hit_target = (bars.high[i] >= target) if buy else (bars.low[i] <= target)
        if hit_stop:                                        # both in one bar: the stop counts first
            price = stop
            if i > fill_at:                                 # a bar that opens through the stop is stopped at its open
                price = float(min(stop, bars.open[i]) if buy else max(stop, bars.open[i]))
            status, last = SL, i
            break
        if hit_target:
            price = target
            if i == fill_at:                                # filled at or beyond the target: nothing left to gain
                price = float(max(target, fill) if buy else min(target, fill))
            status, last = TP, i
            break
    gross = ((price - fill) if buy else (fill - price)) / risk
    r = gross - cost_bps / 1e4 * fill / risk
    done = int(bars.ts[last]) + min(BAR_MINUTES, _minutes(session.exit) - int(bars.minute[last])) * 60_000_000_000
    return Outcome(status, float(r), fill, float(price), int(bars.ts[fill_at]), done)


# ------------------------------------------------------------------------------------------------------ the stats

def stats_of(results: Sequence[float]) -> dict | None:
    """n, win rate, average R, total R, profit factor (None without a loss), the worst losing streak and `halves` (the
    average R of the first and of the second half of the trades, None for an empty half) of the trades' results in R
    (after costs, in time order). A win is a trade that ends above zero."""
    n = len(results)
    if n == 0:
        return None
    first, second = results[:n // 2], results[n // 2:]
    halves = [sum(first) / len(first) if first else None, sum(second) / len(second)]
    wins = sum(1 for r in results if r > 0)
    gain = sum(r for r in results if r > 0)
    loss = -sum(r for r in results if r <= 0)
    run = worst = 0
    for r in results:
        run = run + 1 if r <= 0 else 0
        worst = max(worst, run)
    return {"n": n, "win": wins / n, "avg_r": sum(results) / n, "total_r": sum(results),
            "pf": gain / loss if loss > 0 else None, "streak": worst, "halves": halves}


def holds_in_both_halves(stats: Mapping) -> bool:
    halves = stats.get("halves")
    return isinstance(halves, Sequence) and len(halves) == 2 and all(h is not None and h > 0 for h in halves)


def is_eligible(stats: Mapping | None) -> bool:
    """n >= MIN_TRADES, an average R of at least MIN_AVG_R after costs, and an average R above zero in both halves."""
    return (stats is not None and stats["n"] >= MIN_TRADES and stats["avg_r"] >= MIN_AVG_R - 1e-12
            and holds_in_both_halves(stats))


def history_stats(feat: Daily, days: Mapping[date, DayBars], session: Session, instr: Instr,
                  today: date) -> dict[str, dict | None]:
    """{"buy": stats, "sell": stats}: the rule over the HISTORY_DAYS before `today`, weekdays only (the plan is only
    published on weekdays). For day D the levels come from the last daily bar before D: nothing from D on is read. Left out:
    a day with fewer than MIN_BARS hourly bars in the window (a gap in the data), and a day where a market that trades
    around the clock was already through the entry before the open, as the live plan skips it."""
    results: dict[str, list[float]] = {BUY: [], SELL: []}
    first = today - timedelta(days=HISTORY_DAYS)
    for day in sorted(days):
        if day < first or day >= today or day.weekday() >= 5:
            continue
        try:
            j = bar_before(feat, day)
        except Skip:
            continue
        side = trend(feat.close[j], feat.sma[j])
        atr = feat.atr[j]
        if side is None or not (math.isfinite(atr) and atr > 0):
            continue
        setup = make_setup(side, float(feat.high[j]), float(feat.low[j]), float(atr))
        bars = days[day]
        if len(bars.ts) < MIN_BARS:
            continue
        if bars.before is not None and ((bars.before >= setup.entry) if side == BUY else (bars.before <= setup.entry)):
            continue
        outcome = simulate(setup, bars, session, instr.cost_bps)
        if outcome.status != NOT_FILLED:
            results[side].append(outcome.r)
    return {BUY: stats_of(results[BUY]), SELL: stats_of(results[SELL])}


# ------------------------------------------------------------------------------------------------------- sizing

def eur_rates(daily: Mapping[str, pd.DataFrame], today: date) -> dict[str, float]:
    """{"EUR": 1.0, "USD": EUR per 1 USD, ...} from the last daily close of the EUR pairs (RATE_SYMBOLS); a rate whose
    last bar is older than MAX_BAR_AGE_DAYS is left out (the job leaves out a frame whose refresh reported an error)."""
    rates = {"EUR": 1.0}
    for ccy, symbol in RATE_SYMBOLS.items():
        frame = daily.get(symbol)
        if frame is None or len(frame) == 0:
            continue
        rate = float(frame["close"].iloc[-1])
        age = (today - pd.Timestamp(frame.index[-1]).date()).days
        if math.isfinite(rate) and rate > 0 and age <= MAX_BAR_AGE_DAYS:
            rates[ccy] = 1.0 / rate
    return rates


def per_lot_eur(instr: Instr, distance: float, rate: float) -> float:
    """What 1 lot gains or loses in EUR when the price moves `distance`."""
    return distance * instr.contract * rate


def size(instr: Instr, distance: float, rate: float, risk_eur: float = RISK_EUR) -> tuple[float | None, float]:
    """(volume, loss in EUR of the minimum lot at this stop distance): volume = floor(risk / loss per lot / step) * step,
    None when that is under the minimum lot."""
    per_lot = per_lot_eur(instr, distance, rate)
    if not per_lot > 0:
        return None, math.inf
    steps = math.floor(risk_eur / per_lot / instr.step + 1e-9)
    volume = round(steps * instr.step, 8)
    return (volume if volume >= instr.min_lot - 1e-12 else None), instr.min_lot * per_lot


def margin_eur(instr: Instr, entry: float, volume: float, rate: float) -> float:
    """The margin the position holds at XTB, in EUR: entry x contract x volume x EUR per quote currency / leverage."""
    return entry * instr.contract * volume * rate / instr.leverage


def fit_margin(instr: Instr, entry: float, volume: float, rate: float, limit: float = MARGIN_MAX_EUR) -> float | None:
    """`volume` cut to the lot step so that its margin is at most `limit` EUR; None when even the minimum lot needs more."""
    per_lot = margin_eur(instr, entry, 1.0, rate)
    if not per_lot > 0:
        return None
    steps = math.floor(limit / per_lot / instr.step + 1e-9)
    fits = round(steps * instr.step, 8)
    volume = min(volume, fits)
    return volume if volume >= instr.min_lot - 1e-12 else None


# ------------------------------------------------------------------------------------------------ number words

def _signed(x: float, d: int = 2) -> str:
    return ("+" if x > 0 else "") + fmt.num(x, d)


def _cases(n: int) -> str:
    """"64 de cazuri", "101 cazuri": Romanian puts "de" after a number whose last two digits are 0 or from 20 up."""
    return f"{n} cazuri" if 1 <= n % 100 < 20 else f"{n} de cazuri"


def _days(n: int) -> str:
    """"7 zile", "20 de zile", "101 zile": the same rule."""
    return f"{n} zile" if 1 <= n % 100 < 20 else f"{n} de zile"


def volume_text(instr: Instr, volume: float) -> str:
    if instr.stock:
        return f"{fmt.num(volume, 0)} {'acțiune' if volume == 1 else 'acțiuni'}"
    return f"{fmt.num(volume, 2)} {'lot' if volume == 1 else 'loturi'}"


# ------------------------------------------------------------------------------------------------------ the plan

@dataclass
class _Context:
    session: Session
    today: date
    now: datetime
    rates: Mapping[str, float]
    hourly: Mapping[str, pd.DataFrame]
    errors: Mapping[str, str]
    earnings: Callable[[Instr], str | None] | None
    notes: dict


def _stats_item(stats: Mapping) -> dict:
    return {"n": int(stats["n"]), "win": round(float(stats["win"]), 3), "avg_r": round(float(stats["avg_r"]), 3),
            "pf": None if stats["pf"] is None else round(float(stats["pf"]), 2),
            "halves": [round(float(h), 3) for h in stats["halves"]]}


def _assess(instr: Instr, ctx: _Context) -> dict:
    """The plan item of `instr` for today, with the key "_rank" (its average R); raises Skip with the reason."""
    hourly, reason = ctx.hourly.get(instr.symbol), ctx.errors.get(instr.symbol)
    if hourly is None or len(hourly) == 0:
        raise Skip("fără date de preț" + (f" ({reason})" if reason else ""))
    if reason:                                              # a refresh that reported an error: what is left may be stale
        raise Skip(f"datele de preț nu s-au putut actualiza ({reason})")
    ctx.notes["analysed"] = ctx.notes.get("analysed", 0) + 1
    feat = daily_features(hourly, instr, ctx.session)
    stats = history_stats(feat, split_days(hourly, ctx.session), ctx.session, instr, ctx.today)
    for side, found in stats.items():
        if is_eligible(found):
            ctx.notes.setdefault("eligible", []).append(f"{instr.symbol} {side}")
    j = bar_before(feat, ctx.today)
    side = trend(feat.close[j], feat.sma[j])
    if side is None:
        raise Skip("fără tendință clară: prețul e chiar pe media de 20 de zile")
    found = stats[side]
    word = "cumpărare" if side == BUY else "vânzare"
    if found is None or found["n"] < MIN_TRADES:
        raise Skip(f"prea puține cazuri în istoric pentru {word}: {0 if found is None else found['n']} (minim {MIN_TRADES})")
    if found["avg_r"] < MIN_AVG_R - 1e-12:
        raise Skip(f"fără avantaj măsurat pentru {word}: {_cases(found['n'])} în istoric, {_signed(found['avg_r'])}R în "
                   f"medie după costuri (minim {_signed(MIN_AVG_R)}R)")
    if not holds_in_both_halves(found):
        first, second = found["halves"]
        raise Skip(f"avantajul pentru {word} nu se menține în ambele jumătăți ale istoricului: {_cases(found['n'])}, "
                   f"{_signed(found['avg_r'])}R în medie, dar {_signed(first)}R în prima jumătate și {_signed(second)}R în "
                   f"a doua (ambele trebuie să fie peste 0)")
    atr = float(feat.atr[j])
    if not (math.isfinite(atr) and atr > 0):
        raise Skip("ATR indisponibil")
    if ctx.now - hourly.index[-1].to_pydatetime() > timedelta(days=MAX_BAR_AGE_DAYS):
        raise Skip(f"datele orare sunt vechi (ultima oră: {hourly.index[-1].date()})")
    setup = make_setup(side, float(feat.high[j]), float(feat.low[j]), atr)
    entry, stop, target = (round(x, instr.decimals) for x in setup[1:])
    if not entry > 0 or entry == stop:
        raise Skip("nivelurile calculate nu sunt valide")
    price = float(hourly["close"].iloc[-1])
    if (price >= entry) if side == BUY else (price <= entry):
        raise Skip(f"prețul ({fmt.num(price, instr.decimals)}) a trecut deja de nivelul de intrare "
                   f"({fmt.num(entry, instr.decimals)})")
    if instr.stock and ctx.earnings is not None:
        why = ctx.earnings(instr)
        if why:
            raise Skip(why)
    rate = ctx.rates.get(instr.ccy)
    if rate is None:
        raise Skip(f"nu am cursul {instr.ccy}/EUR pentru calculul volumului")
    volume, min_risk = size(instr, abs(entry - stop), rate)
    if volume is None:
        raise Skip(f"volumul minim ({volume_text(instr, instr.min_lot)}) ar risca ≈ {fmt.num(min_risk, 0)} € la stop, "
                   f"peste cei {fmt.num(RISK_EUR, 0)} € pe tranzacție")
    volume = fit_margin(instr, entry, volume, rate)                 # a smaller volume risks less than RISK_EUR: that is fine
    if volume is None:
        raise Skip(f"marja ar depăși {fmt.num(MARGIN_MAX_EUR, 0)} €")
    return {"s": instr.symbol, "xtb": instr.xtb, "dir": side, "order": ORDER[side], "entry": entry, "stop": stop,
            "target": target, "volume": volume, "risk_eur": round(volume * per_lot_eur(instr, abs(entry - stop), rate), 2),
            "gain_eur": round(volume * per_lot_eur(instr, abs(target - entry), rate), 2),
            "margin_eur": round(margin_eur(instr, entry, volume, rate), 2), "stats": _stats_item(found),
            "_rank": round(found["avg_r"], 3)}


def make_plan(session: str, now: datetime, *, daily: Mapping[str, pd.DataFrame], hourly: Mapping[str, pd.DataFrame],
              errors: Mapping[str, str] | None = None, earnings: Callable[[Instr], str | None] | None = None,
              paper: Mapping | None = None, instruments: Sequence[Instr] | None = None, notes: dict | None = None) -> dict:
    """Today's plan of `session` ("eu" or "us") at `now` (a moment with a time zone), from the last completed daily bar
    before today in the plan's time zone: ``{date, session, made_at, entries_until, close_by, items, skipped, paper}``.

    `hourly` holds the hourly bars (UTC, bar starts, as far back as HISTORY_DAYS) by Yahoo symbol: the levels, the ATR, the
    SMA, the stats and the check of the price all come from them (see ``daily_bars``). `daily` holds only the daily bars of
    RATE_SYMBOLS, for the conversion to EUR (a rate that could not be refreshed must not be in it). `errors` says why an
    instrument has no hourly bars, or that their refresh failed: such an instrument never gets an item. `earnings(instr)` is asked for the stocks that
    got through everything else and answers the reason to skip one (earnings today or the evening before), or None. An
    instrument that cannot be judged goes to ``skipped`` with the reason; it never fails the plan. `notes`, if given,
    receives {"analysed": instruments with data, "eligible": ["SYMBOL side", ...] measured eligible in either direction,
    "candidates": setups that passed everything, before the top TOP_N}."""
    sess = SESSIONS[session]
    if now.tzinfo is None:
        raise ValueError(f"now must carry a time zone, not {now!r}")
    now = now.astimezone(UTC)
    today = now.astimezone(ZoneInfo(sess.tz)).date()
    notes = {} if notes is None else notes
    ctx = _Context(sess, today, now, eur_rates(daily, today), hourly, errors or {}, earnings, notes)
    pool: list[dict] = []
    skipped: list[dict] = []
    for instr in plan_instruments(session) if instruments is None else instruments:
        try:
            pool.append(_assess(instr, ctx))
        except Skip as skip:
            skipped.append({"s": instr.symbol, "xtb": instr.xtb, "why": str(skip)})
        except Exception as exc:                            # one instrument must not sink the plan
            log.error("dayplan: %s: %s: %s", instr.symbol, type(exc).__name__, exc)
            skipped.append({"s": instr.symbol, "xtb": instr.xtb, "why": f"eroare la calcul ({type(exc).__name__})"})
    pool.sort(key=lambda item: (-item["_rank"], item["s"]))
    notes["candidates"] = len(pool)
    items = [{k: v for k, v in item.items() if k != "_rank"} for item in pool[:TOP_N]]
    skipped += [{"s": item["s"], "xtb": item["xtb"], "why": f"mai puțin avantajos decât primele {TOP_N} (cel mult {TOP_N} "
                 f"setup-uri pe sesiune)"} for item in pool[TOP_N:]]
    return {"date": today.isoformat(), "session": session, "made_at": _iso(now),
            "entries_until": _iso(_utc_at(today, sess, sess.entries_until)),
            "close_by": _iso(_utc_at(today, sess, sess.exit)), "items": items, "skipped": skipped,
            "paper": None if paper is None else dict(paper)}


# ---------------------------------------------------------------------------------------------- the paper ledger

def _stamp(ns: int | None) -> str | None:
    return None if ns is None else pd.Timestamp(ns, tz="UTC").strftime(ISO)


def ledger_key(row: Mapping) -> tuple:
    return row.get("date"), row.get("session"), row.get("s")


def session_open(day: date, session: str) -> datetime:
    """The moment (UTC) the session opens on the local day `day`."""
    return _utc_at(day, SESSIONS[session], SESSIONS[session].open)


def entries_of(plan: Mapping) -> list[dict]:
    """The items of a stored plan as waiting entries, ``{"date", "session", "close_by", "item"}``: the plan metadata an item
    needs to be evaluated later, on its own (``dayplan:pending`` holds these). [] for a plan that cannot be judged."""
    day, close = plan.get("date"), plan.get("close_by")
    if plan.get("session") not in SESSIONS or _day(day) is None or _parse(close) is None:
        return []
    return [{"date": day, "session": plan["session"], "close_by": close, "item": dict(item)}
            for item in plan.get("items") or [] if isinstance(item, Mapping) and isinstance(item.get("s"), str)]


def _day(text) -> date | None:
    try:
        return date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def valid_entry(entry) -> bool:
    return (isinstance(entry, Mapping) and entry.get("session") in SESSIONS and _day(entry.get("date")) is not None
            and _parse(entry.get("close_by")) is not None and isinstance(entry.get("item"), Mapping)
            and isinstance(entry["item"].get("s"), str))


def entry_key(entry: Mapping) -> tuple:
    """The ledger key the entry's row will have."""
    item = entry.get("item")
    return entry.get("date"), entry.get("session"), item.get("s") if isinstance(item, Mapping) else None


def merge_entries(*lists: Sequence) -> list[dict]:
    """The valid entries of several lists, one per ledger key (the first wins), oldest first."""
    seen, out = set(), []
    for entries in lists:
        for entry in entries:
            if valid_entry(entry) and entry_key(entry) not in seen:
                seen.add(entry_key(entry))
                out.append(dict(entry))
    order = {key: i for i, key in enumerate(PLAN_ORDER)}
    out.sort(key=lambda e: (e["date"], order[e["session"]]))
    return out


def due_entries(entries: Sequence, ledger: Sequence[Mapping], now: datetime) -> list[dict]:
    """The entries that can be evaluated at `now`: EVAL_DELAY after their plan's exit time (the last bar is complete and
    past Yahoo's delay), and with no ledger row yet."""
    done = {ledger_key(row) for row in ledger if isinstance(row, Mapping)}
    return [e for e in entries if valid_entry(e) and _parse(e["close_by"]) + EVAL_DELAY <= now and entry_key(e) not in done]


def _number(x) -> float:
    return float(x) if isinstance(x, (int, float)) and math.isfinite(x) else 0.0


def _row(plan: Mapping, item: Mapping, outcome: Outcome) -> dict:
    risk = _number(item.get("risk_eur"))
    return {"date": plan["date"], "session": plan["session"], "s": item.get("s"), "xtb": item.get("xtb"),
            "dir": item.get("dir"), "entry": item.get("entry"), "stop": item.get("stop"), "target": item.get("target"),
            "volume": item.get("volume"), "risk_eur": item.get("risk_eur"), "status": outcome.status,
            "r": round(outcome.r, 3), "eur": round(outcome.r * risk, 2),
            "fill": None if outcome.fill is None else round(outcome.fill, 6),
            "exit": None if outcome.exit is None else round(outcome.exit, 6), "fill_at": _stamp(outcome.fill_ns),
            "done_at": _stamp(outcome.done_ns)}


def evaluate(plan: Mapping, items: Sequence[Mapping], frames: Mapping[str, pd.DataFrame]) -> list[dict]:
    """The ledger rows of `items` of a past plan, simulated on the hourly bars of the plan's day (`frames`, by symbol).
    An item whose bars are not there (no data), or that cannot be simulated, gets no row here: its entry stays in
    ``dayplan:pending`` for a later run (``no_data_rows`` ends it after NO_DATA_DAYS). A day with no session at all in bars
    that go on past it (an exchange holiday) is a plan that never activated."""
    sess, day = SESSIONS[plan["session"]], date.fromisoformat(plan["date"])
    rows = []
    for item in items:
        instr, frame = BY_SYMBOL.get(item.get("s")), frames.get(item.get("s"))
        if instr is None or frame is None or len(frame) == 0:
            continue
        try:
            bars = split_days(frame, sess).get(day)
            if bars is None:
                if frame.index[-1].tz_convert(sess.tz).date() > day:
                    rows.append(_row(plan, item, _NOT_FILLED))
                continue
            setup = Setup(item["dir"], float(item["entry"]), float(item["stop"]), float(item["target"]))
            rows.append(_row(plan, item, simulate(setup, bars, sess, instr.cost_bps)))
        except (KeyError, TypeError, ValueError) as exc:        # a damaged item must not stop the others
            log.error("dayplan: %s %s %s cannot be evaluated: %s: %s", plan["date"], plan["session"], item.get("s"),
                      type(exc).__name__, exc)
    return rows


def no_data_rows(entries: Sequence[Mapping], now: datetime) -> list[dict]:
    """The final ledger rows of entries whose bars never came: NO_DATA_DAYS after their plan's exit time the item is given
    up, with the status "fără date" and 0 EUR (it was never counted as a trade, so nothing is lost silently, and nothing
    is invented)."""
    rows = []
    for entry in entries:
        if now - _parse(entry["close_by"]) >= timedelta(days=NO_DATA_DAYS):
            rows.append(_row(entry, entry["item"], Outcome(NO_DATA, 0.0, None, None, None, None)))
    return rows


def apply_day_rule(rows: Sequence[dict]) -> None:
    """The owner's rule on the rows of ONE day (both sessions), in place: the fills in time order, and after 2 losses or
    -20 EUR (counting the trades that were over by then) every later fill is "oprit — regula zilei" with 0 EUR. The
    simulated result of a stopped row is kept in "was", so applying the rule again gives the same rows."""
    live = []
    for row in rows:
        was = row.get("was")
        if was:
            row.update(was)
            del row["was"]
        if row["status"] in TRADED:
            live.append(row)
    live.sort(key=lambda r: r.get("fill_at") or "")
    taken = []
    for row in live:
        known = [t for t in taken if t["done_at"] <= row["fill_at"]]
        if (sum(1 for t in known if t["eur"] < 0) >= DAY_LOSSES) or (sum(t["eur"] for t in known) <= -DAY_LOSS_EUR):
            row["was"] = {"status": row["status"], "r": row["r"], "eur": row["eur"]}
            row.update(status=DAY_RULE, r=0.0, eur=0.0)
        else:
            taken.append(row)


def merge_ledger(ledger: Sequence[Mapping], new_rows: Sequence[dict]) -> list[dict]:
    """The ledger with `new_rows` added, oldest first, at most LEDGER_MAX rows. The daily rule is applied again only to the
    days of the rows that were added (a day's rows, both sessions, are all in the ledger together), never to the rest: a
    row stopped by the rule must not come back to life because the rows that stopped it are gone. Over LEDGER_MAX the oldest
    days are dropped WHOLE, so no day is ever cut in half."""
    seen = {ledger_key(row) for row in ledger if isinstance(row, Mapping)}
    rows = [dict(row) for row in ledger if isinstance(row, Mapping)]
    added = []
    for row in new_rows:
        if ledger_key(row) not in seen:
            seen.add(ledger_key(row))
            added.append(dict(row))
    rows += added
    days = {row.get("date") for row in added}
    by_day: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("date") in days:
            by_day.setdefault(row.get("date"), []).append(row)
    for day_rows in by_day.values():
        apply_day_rule(day_rows)
    order = {key: i for i, key in enumerate(PLAN_ORDER)}
    rows.sort(key=lambda r: (str(r.get("date")), order.get(r.get("session"), 9)))      # stable: ranks keep their order
    if len(rows) > LEDGER_MAX:
        cut = len(rows) - LEDGER_MAX                        # rows[:cut] go; a day that straddles the cut goes whole
        while cut < len(rows) and rows[cut].get("date") == rows[cut - 1].get("date"):
            cut += 1
        rows = rows[cut:]
    return rows


def paper_summary(ledger: Sequence[Mapping], today: date) -> dict:
    """The paper score of the last PAPER_DAYS trading days (weekdays) up to `today`: {"days", "since", "trades", "wins",
    "eur", "avg_r"}. `days` is the real number of trading days covered, the distinct dates of the ledger rows inside that
    window (at most PAPER_DAYS, fewer while the ledger is young) and `since` the first of them (None without any); the
    figures are over the rows that were traded (not "neactivat", not stopped by the daily rule); avg_r is None without a
    trade."""
    first, counted = today, 0
    while counted < PAPER_DAYS:
        first -= timedelta(days=1)
        counted += first.weekday() < 5
    window = [r for r in ledger if isinstance(r, Mapping) and isinstance(r.get("date"), str) and r["date"] >= first.isoformat()]
    dates = sorted({r["date"] for r in window})
    rows = [r for r in window if r.get("status") in TRADED]
    n = len(rows)
    return {"days": min(len(dates), PAPER_DAYS), "since": dates[0] if dates else None, "trades": n,
            "wins": sum(1 for r in rows if r["eur"] > 0), "eur": round(sum(r["eur"] for r in rows), 2),
            "avg_r": round(sum(r["r"] for r in rows) / n, 3) if n else None}


# ---------------------------------------------------------------------------------------------------- the message

def _bucharest(text: str) -> str:
    when = _parse(text)
    return "—" if when is None else when.astimezone(ZoneInfo(config.TZ_DISPLAY)).strftime("%H:%M")


def message_head(session: str, day: date) -> str:
    return f"📋 Planul zilei — {SESSIONS[session].label} · {_DAYS_RO[day.weekday()]} {day.day} {_MONTHS_RO[day.month - 1]}"


def risk_total_text(items: Sequence[Mapping]) -> str | None:
    """"Dacă se activează amândouă: risc total ≈ 20 €": what the session's items risk together if they all fill. None for
    fewer than two items (the one item's own risk is on its line)."""
    if len(items) < 2:
        return None
    total = sum(float(item.get("risk_eur") or 0) for item in items)
    return f"Dacă se activează {'amândouă' if len(items) == 2 else 'toate'}: risc total ≈ {fmt.num(total, 0)} €"


def format_message(plan: Mapping) -> str:
    """The Telegram text of a plan, in Romanian: times in Europe/Bucharest, a comma for decimals. Plain text."""
    head = message_head(plan["session"], date.fromisoformat(plan["date"]))
    items = plan.get("items") or []
    if not items:
        return head + "\nAzi nu: niciun setup cu avantaj măsurat. Nu tranzacționa doar ca să tranzacționezi."
    lines = [head]
    for number, item in enumerate(items, 1):
        instr = BY_SYMBOL.get(item["s"])
        decimals = instr.decimals if instr else 2
        buy = item["dir"] == BUY
        stats = item["stats"]
        verb = "CUMPĂRĂ dacă urcă la" if buy else "VINDE dacă scade la"
        lines.append(f"{number}) {item['xtb']} — {verb} {fmt.num(item['entry'], decimals)} ({item['order']})")
        volume = volume_text(instr, item["volume"]) if instr else fmt.num(item["volume"], 2)
        margin = f", marjă ≈ {fmt.num(item['margin_eur'], 0)} €" if fmt.is_num(item.get("margin_eur")) else ""
        lines.append(f"   SL {fmt.num(item['stop'], decimals)} · TP {fmt.num(item['target'], decimals)} · volum {volume} "
                     f"(risc ≈ {fmt.num(item['risk_eur'], 0)} €, câștig posibil ≈ {fmt.num(item['gain_eur'], 0)} €{margin})")
        lines.append(f"   Istoric 2 ani: {_cases(stats['n'])}, {fmt.num(stats['win'] * 100, 0)}% câștigătoare, "
                     f"{_signed(stats['avg_r'])}R în medie după costuri")
    total = risk_total_text(items)
    if total:
        lines.append(total + ".")
    lines.append(f"Ordinele neactivate până la {_bucharest(plan['entries_until'])} se anulează. "
                 f"Ce e deschis se închide la {_bucharest(plan['close_by'])}.")
    lines.append(XTB_ORDERS_TEXT)
    lines.append(f"Verifică în XTB că pierderea arătată la SL e cam {fmt.num(RISK_EUR, 0)} €.")
    lines.append(DAY_RULE_TEXT)
    if isinstance(plan.get("paper"), Mapping):
        lines.append(paper_text(plan["paper"]))
    return "\n".join(lines)


def paper_text(paper: Mapping) -> str:
    """The paper score line: "Pe hârtie, în ultimele 7 zile de bursă (de la 3 dec): 9 tranzacții, +34 €." The days are the
    real number of trading days the ledger covers (and the first of them), not the 20 it may grow to; without any day
    covered yet the line has no span."""
    days, trades = paper.get("days") or 0, paper.get("trades") or 0
    first = _day(paper.get("since"))
    if days < 1:
        head = "Pe hârtie:"
    else:
        span = "în ultima zi de bursă" if days == 1 else f"în ultimele {_days(days)} de bursă"
        head = f"Pe hârtie, {span}" + (f" (de la {first.day} {_MONTHS_RO[first.month - 1]})" if first else "") + ":"
    if not trades:
        return f"{head} încă nicio tranzacție încheiată."
    eur = paper.get("eur") or 0
    money = ("+" if eur > 0 else "") + fmt.num(eur, 0) + " €"
    return f"{head} {trades} {'tranzacție' if trades == 1 else 'tranzacții'}, {money}."


# ----------------------------------------------------------------------------------------------------- the source

class LiveSource:
    """What the job reads from outside: hourly bars (Yahoo) for the instruments, daily bars (the PriceStore cache) for the EUR
    rates only, and the earnings. Tests give the job a stand-in with the same three methods."""

    def __init__(self, store: prices.PriceStore | None = None):
        self.prices = prices.PriceStore() if store is None else store

    def daily(self, symbols: Sequence[str]) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        frames = self.prices.daily(list(symbols), refresh=True)
        return frames, {s: why for s, why in self.prices.errors.items() if s in symbols}

    def hourly(self, symbols: Sequence[str], start: str | None = None) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        """Hourly bars (UTC index, bar starts, the bar still forming included): HOURLY_PERIOD back, or from `start` (a date)."""
        errors: dict[str, str] = {}
        got = prices.yf_download(list(symbols), start=start, period=None if start else HOURLY_PERIOD, interval="1h",
                                 errors=errors)
        frames = {}
        for symbol, frame in got.items():
            cleaned = prices.clean(frame)
            if len(cleaned):
                frames[symbol] = cleaned
        return frames, {s: why for s, why in errors.items() if s not in frames}

    def earnings(self, today: date) -> Callable[[Instr], str | None]:
        """A check for make_plan: the reason to skip a stock that reports today or the evening before, else None. US stocks
        come from the Nasdaq calendar (read once, the previous weekday and today); when it cannot be read they are all
        skipped, as an unknown report is a gap risk. EU stocks come from yfinance one by one, only for the stocks asked
        about; it cannot say that none is coming, so a stock it knows nothing of passes."""
        before = previous_weekday(today)
        window: dict = {}

        def us_rows() -> list[dict] | None:
            if "rows" not in window:
                failures: list[BaseException] = []

                def fetch(*args, **kwargs):                 # earnings_window skips a day that fails without a word
                    try:
                        return cal.http_get_json(*args, **kwargs)
                    except Exception as exc:
                        failures.append(exc)
                        raise

                rows = cal.earnings_window(days=(today - before).days + 1, fetch=fetch, today=before)
                window["rows"] = None if failures else rows
            return window["rows"]

        def check(instr: Instr) -> str | None:
            if instr.plan == "us":
                rows = us_rows()
                if rows is None:
                    return "calendarul rezultatelor financiare nu s-a putut citi: mai bine nu azi"
                for row in rows:
                    if str(row.get("symbol", "")).strip().upper() != instr.symbol:
                        continue
                    if row.get("date") == today.isoformat():
                        return "rezultate financiare azi"
                    if row.get("date") == before.isoformat() and row.get("time") != "bmo":
                        return "rezultate financiare aseară, după închiderea bursei"
                return None
            found = cal.yf_next_earnings(instr.symbol, today=before)
            if found == today:
                return "rezultate financiare azi"
            return "rezultate financiare ieri" if found == before else None

        return check
