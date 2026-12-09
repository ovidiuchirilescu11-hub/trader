"""Paper trading: a virtual ledger of the app's own CUMPĂRĂ picks, and the scorecard of how they did.

The owner will not risk real money before this scorecard has shown, live, how the picks perform, so the
fills are meant to be achievable and to lean conservative: every fill pays the trading costs, the
account never borrows, no decision uses a price from before it was public or from a bar still forming,
and when the order of events inside a bar is unknown the worse order is assumed.

The ledger is plain JSON (stored in KV under LEDGER_KEY). Dates are "YYYY-MM-DD" strings; intraday
times are "YYYY-MM-DDTHH:MM:SSZ" (UTC, the 15m bar's start).

  capital, risk_pct  the virtual account (10,000 EUR; EUR is the ledger's reporting currency) and the
                     risk per trade (1 %)
  pending            picks waiting for the next session's open (queue_picks)
  trades             "open" and "closed" trades, plus the picks that never became trades, with a reason:
                     "ratat" (opened at or above target 1), "invalidat" (opened at or below the stop),
                     "fara_capital" (no room left in the account) and "expirat" (no price bar within
                     5 sessions of the scan, judged only on a run whose price fetch worked)
  short              the radar's short-term trend signals ("rapid, risc mai mare"); never mixed with the
                     trades, the equity or the per-class tables. It keeps the pending and open ones, the
                     newest SHORT_KEEP finished ones and every one from the last SHORT_DEDUPE_DAYS days
  short_totals       {n, wins, sum_r} of the closed short-term trades folded out of `short`; the scorecard
                     adds them in
  equity             [date, realised, marked], one sample per update_daily date: capital + the P/L realised
                     through that date, and the same plus the open trades marked to market: their qty held x
                     (that date's close, or the last one before it, net of the sell-side cost - the entry
                     fill), minus the crypto holding cost accrued so far. Each trade keeps its daily closes
                     ("marks"), so every sample is re-derived from the trades on each call.

Costs (config.PAPER_*): each side pays c = the class's spread and slippage (PAPER_COST_PCT), plus XTB's
currency-conversion fee (PAPER_FX_FEE_PCT) for stocks and ETFs quoted in a currency the account does not
hold (PAPER_ACCOUNT_CCYS: a EUR account with a USD sub-account). A buy of a real share also pays its
market's transaction tax (PAPER_BUY_TAX_PCT by symbol suffix: UK stamp duty, the French, Italian and
Spanish FTT; never on ETFs or crypto). A buy fills at px x (1 + c + tax) and a sell at px x (1 - c). Crypto
is a CFD at XTB: each calendar night a unit is held costs PAPER_CRYPTO_DAY_PCT of its entry fill, booked
with its exit ("fee") in the trade's costs and P/L. A dividend the ledger reinvests pays the dividend tax (see
Splits). The levels (stop, targets, break-even) are still compared with market prices, and the initial risk and
qty come from the market entry and the plan's stop, so the costs show up as a lower P/L and R, as they would in
reality.

Daily bars: only bars final at the run's clock count (sessions.closed_daily: a bar whose session is still
trading is dropped), dated <= today. Prices are positive, so 0 or less counts as missing. A row without a
high, low or close is broken and dropped, and so is one whose high is under its low or whose close lies more
than 1 % outside its range (a unit slip such as pence read as pounds), so a broken newest row is retried on
the next run; a close within that 1 % is clipped into the range. An open within that 1 % of the range is a real
opening print (an opening auction can trade a hair outside the range of the session after it, and Yahoo's adjusted
prices can put an open there), met on its worse side by each order: an entry pays the open or the low, whichever is
higher, and a trade already open meets the open or the high, whichever is lower, so a stop it gaps through fills at
the print, under the low. A row without an open, or with one further out (a stale or garbled value), takes the
previous close, clipped into the bar's range; except that for a trade already open, an open reported further under
the low counts as the low: the row says the session opened down there, so a stop could not have filled higher (an
entry keeps the previous close, the higher and so the worse fill). An open outside the bar's range, or filled in, is
not a real first tick (see step 3). 15m bars are cleaned the same way.
For stocks, ETFs and crypto a flat row without volume (O=H=L=C, volume 0 or missing) is a holiday
placeholder, not a session: it is skipped and does not count toward the 20 sessions.

Entry: market-on-open at the first daily bar dated after scan_date. capital_now = capital + P/L
realised on earlier days; the ideal qty = capital_now x risk_pct / 100 / (entry - stop). No leverage:
what open trades hold (valued at their entry fills) plus the new trade must stay within capital_now,
so an entry is sized down to the room left, or skipped as "fara_capital" when that room buys less
than 25 % of the ideal qty. R = realised P/L / (qty x (entry - stop)).

Targets fill only when the price trades through them (high > target, or open > target for a gap); stops
fill when touched (low <= stop, open <= stop). Every new daily bar of an open trade, in this order (steps
1-4 also run on 15m bars, intraday):
  0. A verdict exit scheduled earlier fills at this bar's open ("verdict"), wherever the open is.
  1. Gap at the open. open <= stop: everything left exits at the open ("gap"). open > t2: the rest exits
     at the open ("t2"). open > t1, t1 not taken yet: half exits at the open ("t1") and the stop moves to
     the entry; the rest of the bar comes after that sale, so a low at or under the entry surely hit the
     break-even stop and the rest exits there, otherwise a high above t2 takes t2. Crypto trades around
     the clock, so its UTC midnight is no session open: a target it opens above was crossed by a resting
     limit, which fills at the target (t1, then t2 too when the open is above t2); a stop still fills at
     the open.
  2. Stop first: low <= stop exits the rest at the stop, even when the high also passed t1.
  3. t1 intrabar: half exits at t1 and the stop moves to the entry. A bar that closed at or below the entry
     touched the break-even stop after t1: the rest exits at the entry. A bar whose low stayed above the
     entry never touched it: t2 fills too if the high passed t2, else the rest stays open; so does the
     entry bar when its low is its real open and it closed above that open (the entry fill was the bar's
     lowest tick, so the low came before t1; an open filled in or outside the range proves nothing). Any other
     bar touched the entry in an unknown order: the worse order is assumed and the rest exits at the entry,
     even when the high passed t2.
  4. t2: the rest exits at t2.
  5. At the close of the 20th session (the entry day is session 1) the rest exits at the close ("timp");
     a 20th session that took t1 and touched the entry has already closed the rest at the entry in step 3
     (the worse order). A VINDE verdict on the newest bar is only known after that close, so it schedules
     a market exit at the open of the first bar dated after the day it was published (`today`): the next
     session for stocks, the next UTC day after the scan for crypto. A re-run on the same day applies a
     verdict that has become VINDE; an exit already scheduled stays.

Splits (Yahoo adjusts the history for splits, for bonus-share issues, which it files as splits, and for
dividends): each trade keeps last_close, the market close of its last bar, and a witness: [date, close] of the
last session before its entry, as its latest run's frame showed it (taken on every run whose frame has the row
dated last_bar, so a trade stored without one takes one on its first run). When the frame has the row dated
last_bar and its close differs from last_close by more than 5 %, and the witness row moved too, by more than 5 %
and by the same ratio within 3 %, the history was re-adjusted (a split, a bonus-share issue such as TLV.RO's
yearly 1.12-1.15, or a dividend above 5 %; a smaller dividend is left as the ex-date's drop, and the witness takes
it in at once, so a later correction cannot pass for a re-adjustment): the trade's prices (entry, entry and exit
fills, stops, targets, plan, marks, last_close) are multiplied and its quantities divided by the witness's ratio,
the history's own, so money P/L and R do not change; the frame's close becomes the last close (any rest of its
move was a provisional value revised), and an info event "Split ajustat" goes out. That rescale reinvests a
dividend whole, tax included, at last_close x ratio, the history's price of the day before the ex-date, which no
real order gets. So a ratio below 1 and not near one of SPLIT_RATIOS, which may be a dividend, pays the dividend
tax: PAPER_DIVIDEND_TAX_PCT of (1 - ratio) x last_close x qty_open, the dividend on the position held at that close,
booked in the trade's costs and P/L and kept in its exits as a sale of nothing ("impozit_dividend", the tax as its
fee) dated the first bar after last_bar. And the units it bought, 1 - ratio of the position, give up any gain above
that reinvestment price, from that date on: at every exit (in the exit's fee, which is no cost) and in the mark to
market (the trade keeps [date, share, price] in "reinvested"). A real holder either kept the dividend, net of tax,
or reinvested that at the ex-date's open: the trade is never better than the first, with the orders moved, so never
better than reality. A bonus issue (TLV.RO, AQ.RO) pays both, though it owes no tax and its free shares do gain: a
phantom cost, on the safe side. When the witness did not move with it, Yahoo corrected recent rows: the trade takes
that close as its last close and last mark, unscaled, unless it is a split-like jump from the frame's close before
it (that row re-fetched in a wrong unit, which is ignored). Without a witness, or its row in the frame, nothing
confirms a re-adjustment. When the history is unchanged but a new bar opens at a split-like ratio of the close
before it (within 3 % of 1/20 ... 20, 3/4, 4/3, 4/5 or 5/4, or 2x and more either way), the bar is held, with an
urgent "Posibil split - verifică manual" event, and retried on the next run. After 3 weekdays of holding it counts
as a real move, except an up-gap of 2x or more (less the 3 %): that is a reverse split's size, which no real order
books as a gain, so the rest exits at last_close, dated today ("split"), with an urgent event.

Stale symbols: when the run's price fetch worked (data_ok), an open trade whose symbol has had no closed
bar after its last one for more than 5 weekdays before today (no frame, or old rows only) exits at
min(last_close, stop), dated today ("fara_date"), with an urgent event; it counts as a closed trade and
frees its capital.

Intraday (update_intraday) uses complete 15m bars only: closed by the clock (start + 15 min <= now), with
the feed already holding the bar after it (a delayed feed's newest bar may still be filling), each one
directly after the bar before it. A stock or ETF session starts at its opening bar, the one starting at its
exchange's opening time (sessions.session_hours: US 09:30 New York, LSE 08:00 London, BVB 10:00 Bucharest,
the other European exchanges 09:00 local time; earlier bars of that day are pre-market), and ends at its
close. Crypto has no open: it runs across UTC midnight too, starting right after the 23:45 bar of the last
daily session or after the last 15m bar seen. The first bar that fails (a missing opening bar too) stops the
walk and leaves the rest to the daily pass. Intraday runs only for classes whose session sits inside one UTC
day (stocks and ETFs of an exchange with known hours, crypto), never on a trade with a scheduled exit or a
held split, and starts at the session right after the trade's last daily bar: stocks and ETFs get that one
session, crypto every UTC day from there through now, in order, up to the 20th session. A trade whose 15m
prices look re-adjusted against its last close (the last 15m close of its last daily session more than 5 % away
from it, or the next session's first open at a split-like ratio of it) is left to the daily pass. Only a stock or
ETF session's opening bar fills a target at its open; a target crossed between two bars fills at the target, like
a resting limit (a stop still fills at the open). Intraday fills are final. The daily pass that later covers those
sessions does not count them twice: a session intraday saw to the end (it went on to a later session, or read
the 23:45 bar of a crypto day) adds nothing when intraday booked a fill on it or later; on the session where
intraday stopped, after an intraday t1 the daily bar is read as a step-3 bar (low at or under the entry: the rest
exits there); any other session, with nothing booked intraday on it or later, gets the full daily rules (the 15m
bars may have missed a low the daily bar shows, and anything else they find happened after the radar's last bar).

Short-term radar signals: entry at the open of the first 15m bar starting after the event time t,
stop = entry - ATR(14) of the 15m bars before the entry (checked first, gaps fill at the open), exit at the
close of the 8th bar, costs as above (from the event's cls / cur, plus a real share's buy tax, and for crypto
the CFD's swap for every UTC midnight between the entry and exit bars). t must be the time the signal became
known (the signal bar's end or the run time), not the signal bar's start. Each 15m bar is read once, so only
complete ones are: closed by the clock and moved past by the feed (it holds a later bar, so a delayed feed's
newest bar, which may still be filling, waits for the next run; a stock session's last bar counts once the next
session's first bar is in, as the short line has no daily pass). A pending or open one whose symbol has had no
15m bar for more than SHORT_STALE_SESSIONS weekdays expires (the symbol has left the radar), and an event older
than SHORT_DEDUPE_DAYS is never new.

Contracts with the callers:
  * scan_date and today are the day the scan was published (the deep scan's run date), so the first bar
    dated after it opens after the owner could have acted.
  * now is the run's clock, a time with a zone (UTC); update_daily, update_intraday and record_short_term
    require it and raise ValueError on a naive one (a local clock read as UTC makes forming bars look final).
  * update_daily gets data_ok=False when most of the run's price fetch failed.
  * bars holds a frame for every open trade and pending pick, fetched even when the symbol has left the
    universe: None or an empty frame must mean only that this fetch failed (after 5 weekdays of it the
    trade closes as "fara_date").
  * Daily rows reach update_daily as the source gave them: a missing open, high or low is still NaN, so the
    broken-row rules above apply. A store that repairs rows (fills an open, rebuilds a high or a low) must hand
    these frames over with the repaired values set back to NaN.
  * intra holds each symbol's 15m frame as fetched, the forming bar included, regular-session bars only
    (update_intraday and record_short_term drop what has not closed by now themselves): a bar is only used
    once the feed has moved past it, by update_intraday when the bar right after it is in the frame, by
    record_short_term when any later bar is.
  * top rows carry c and cur (and x, the exchange, when known); trend events carry tradable, cls and cur.
"""
from __future__ import annotations

import bisect
import math
import numbers
from decimal import ROUND_HALF_UP, Decimal

import numpy as np
import pandas as pd

from trader import config
from trader.analysis.indicators import atr
from trader.sessions import closed_daily, session_hours

__all__ = ["LEDGER_KEY", "new_ledger", "queue_picks", "update_daily", "update_intraday", "record_short_term",
           "scorecard"]

LEDGER_KEY = "paper:ledger"
ACCOUNT_CCY = "EUR"        # the ledger's reporting currency: capital, P/L and equity
MAX_SESSIONS = 20          # time exit at the close of the 20th session (the entry day is session 1)
PENDING_SESSIONS = 5       # a pick with no price bar within 5 sessions after its scan expires
STALE_SESSIONS = 5         # an open trade without a new bar for more than 5 weekdays is closed
MIN_FIT = 0.25             # below this share of the ideal qty an entry is refused rather than shrunk
READJUSTED = 0.05          # the close at last_bar moved by more than this between runs: history re-adjusted, ...
SPLIT_CONFIRM = 0.03       # ... if an older price of the trade moved by the same ratio, within this (kept under
                           # READJUSTED / (1 + READJUSTED), so an older price that did not move never confirms)
CLOSE_SLACK = 0.01         # a close or open this far outside its bar's range is clipped into it; a close further
                           # out breaks the row, an open further out is filled in
SPLIT_RATIOS = (1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 8, 1 / 10, 1 / 20, 2 / 3, 3 / 2, 3 / 4, 4 / 3, 4 / 5, 5 / 4,
                2, 3, 4, 5, 8, 10, 20)
SPLIT_TOLERANCE = 0.03     # a gap within 3 % of a split ratio may be a split the history does not show yet
SPLIT_BIG = 2.0            # a gap of 2x or more either way (less the tolerance) is held whatever its ratio
SPLIT_HOLD_DAYS = 3        # weekdays such a bar is held before it counts as a real move (or closes, 2x up)
SHORT_BARS = 8             # short-term exit at the close of the 8th 15m bar (the entry bar is bar 1)
SHORT_ATR_N = 14           # short-term stop distance: ATR(14) on the 15m bars
SHORT_KEEP = 300           # finished short-term trades kept in ledger["short"] beyond the dedupe window
SHORT_DEDUPE_DAYS = 7      # trend ids are keyed by bar time, so an event older than this is never new
SHORT_STALE_SESSIONS = 3   # a pending or open short-term trade expires after more weekdays without 15m bars
RECENT_N = 20              # closed trades listed by the scorecard
INTRA_BAR = pd.Timedelta(minutes=15)
# Classes whose session sits inside one UTC calendar day (stocks and ETFs) or whose daily bars are UTC
# days (crypto): a 15m bar then belongs to the daily session of its UTC date.
INTRADAY_CLASSES = frozenset({"stock_us", "stock_eu", "stock_ro", "etf", "crypto"})
# Classes bought as real securities at XTB, which pay the currency-conversion fee outside the account's
# currencies.
FX_FEE_CLASSES = frozenset({"stock_us", "stock_eu", "stock_ro", "etf"})
# Real shares: they pay their market's transaction tax on a buy (ETFs and crypto never do).
STOCK_CLASSES = frozenset({"stock_us", "stock_eu", "stock_ro"})
# Classes whose daily rows are trading sessions with a volume: a flat row without volume is a placeholder.
PLACEHOLDER_CLASSES = frozenset({"stock_us", "stock_eu", "stock_ro", "etf", "crypto"})

_OHLC = ("open", "high", "low", "close")
_ONE_DAY = np.timedelta64(1, "D")
_LIVE = ("open", "closed")                     # statuses of real (virtual-money) trades
_MINUS = "−"
_SKIPS = {                                      # status -> (event type, reason kept in the ledger)
    "ratat": ("missed", "a deschis la sau peste ținta 1"),
    "invalidat": ("invalidated", "a deschis la sau sub stop"),
    "fara_capital": ("no_capital", "Capital insuficient: prea multe poziții deschise"),
    "expirat": ("expired", f"fără prețuri în {PENDING_SESSIONS} zile de tranzacționare după analiză"),
}


def new_ledger() -> dict:
    """An empty ledger: 10,000 EUR of virtual capital, 1 % risk per trade."""
    return {"v": 1, "capital": 10000.0, "risk_pct": 1.0, "trades": [], "pending": [], "short": [],
            "short_totals": {"n": 0, "wins": 0, "sum_r": 0.0}, "equity": [], "updated_at": None}


# ------------------------------------------------------------------------------------------ queue

def queue_picks(ledger: dict, top: list[dict], scan_date: str, max_new: int = 5) -> None:
    """Queue up to max_new CUMPĂRĂ picks of `top` (latest.json rows, in their order) for the next open.

    The picks already taken from the same scan (pending, opened or skipped) count toward max_new, so a
    re-run of the scan cannot queue more. A row is skipped, without using up the quota, when its verdict is
    not 'B', its plan is incomplete (e, s, t1, t2 finite with s < e < t1 < t2), its symbol is already open
    or pending, or it was already taken from this scan.
    """
    day = _day(scan_date)
    taken = [t for t in ledger["trades"] if t.get("scan_date") == day]
    taken += [p for p in ledger["pending"] if p.get("scan_date") == day]
    busy = {t.get("symbol") for t in ledger["trades"] if t.get("status") == "open"}
    busy |= {p.get("symbol") for p in ledger["pending"]}
    busy |= {t.get("symbol") for t in taken}
    added = len(taken)
    for row in top or ():
        if added >= max_new:
            break
        sym = row.get("s") if isinstance(row, dict) else None
        if not sym or sym in busy or row.get("v") != "B":
            continue
        plan = _clean_plan(row.get("plan"))
        if plan is None:
            continue
        rec = {"symbol": sym, "name": row.get("n") or sym, "cls": row.get("c") or "", "cur": row.get("cur") or "",
               "scan_date": day, "plan": plan, "score": _int_or_none(row.get("sc")), "conf": row.get("cf") or ""}
        if row.get("x"):
            rec["exchange"] = str(row["x"])
        ledger["pending"].append(rec)
        busy.add(sym)
        added += 1


def _clean_plan(plan) -> dict | None:
    if not isinstance(plan, dict):
        return None
    e, s, t1, t2 = (_finite(plan.get(k)) for k in ("e", "s", "t1", "t2"))
    if None in (e, s, t1, t2) or not 0 < s < e < t1 < t2:
        return None
    return {"e": e, "ea": _finite(plan.get("ea")), "s": s, "t1": t1, "t2": t2}


# ------------------------------------------------------------------------------------------ daily

def update_daily(ledger: dict, bars: dict[str, pd.DataFrame], verdicts: dict[str, str], today: str, *, now,
                 data_ok: bool = True) -> list[dict]:
    """Process the new daily bars (final at `now`, the run's UTC clock, and dated <= today): manage open
    trades, open or skip pending picks, then sample the equity at `today`, the day these bars and verdicts
    were published. Pass data_ok=False when most of the run's price fetch failed: a symbol without new bars
    then proves nothing, so no trade is closed and no pick expires for lack of data.

    Each trade remembers its last processed bar, so calling again with the same or overlapping bars
    changes nothing, except that a verdict which has become VINDE schedules its exit. Returns the events
    created by this call (opened, t1, closed, missed, invalidated, no_capital, expired, split, split_check),
    oldest first, each with {id, type, symbol, name, t, severity, title_ro, text_ro, link, ...}. A bar held
    as a possible split repeats its split_check event, with the same id, on every run until it is resolved.
    """
    day = _day(today)
    when = _clock(now)
    bars, verdicts = bars or {}, verdicts or {}
    events: list[dict] = []
    for tr in ledger["trades"]:
        if tr.get("status") == "open":
            df = _daily(bars.get(tr["symbol"]), tr, when, day)
            _advance(tr, df, verdicts.get(tr["symbol"]), day, data_ok, events)
    _open_pending(ledger, bars, verdicts, day, when, data_ok, events)
    _sample_equity(ledger, day)
    _touch(ledger, day)
    events.sort(key=lambda e: e["t"])
    return events


def _advance(tr, df, verdict, today, data_ok, events) -> None:
    """One open trade through the new daily bars of df (None: no usable frame)."""
    if df is not None:
        _check_split(tr, df, today, events)
        _take_witness(tr, df)
        _walk_daily(tr, df, today, events)
        _schedule_verdict(tr, df, verdict, today)
    _close_if_stale(tr, df, today, data_ok, events)


def _open_pending(ledger, bars, verdicts, day, when, data_ok, events) -> None:
    keep, ready = [], []
    for i, p in enumerate(ledger["pending"]):
        df = _daily(bars.get(p["symbol"]), p, when, day)
        after = df.index[df.index > pd.Timestamp(p["scan_date"])] if df is not None else []
        first = after[0] if len(after) else None
        if first is not None and _sessions_after(p["scan_date"], _ds(first)) <= PENDING_SESSIONS:
            ready.append((first, i, p, df))
        elif data_ok and _sessions_after(p["scan_date"], day) > PENDING_SESSIONS:   # an outage proves nothing
            _skip(ledger, p, "expirat", day, None, events)
        else:
            keep.append(p)
    # Open in date order (then queue order), so every entry is sized with all the exits dated before it.
    for first, _, p, df in sorted(ready, key=lambda r: (r[0], r[1])):
        _open(ledger, p, df, first, verdicts.get(p["symbol"]), day, data_ok, events)
    ledger["pending"] = keep


def _open(ledger, p, df, first, verdict, today, data_ok, events) -> None:
    plan, day = p["plan"], _ds(first)
    o = float(df.at[first, "buy"])
    if o >= plan["t1"]:
        return _skip(ledger, p, "ratat", day, o, events)
    if o <= plan["s"]:
        return _skip(ledger, p, "invalidat", day, o, events)
    cls = p.get("cls") or ""
    cost, tax = _cost_pct(cls, p.get("cur")), _buy_tax_pct(p["symbol"], cls)
    fill = o * (1.0 + (cost + tax) / 100.0)
    capital_now = ledger["capital"] + _realised(ledger, before=day)
    ideal = capital_now * ledger["risk_pct"] / 100.0 / (o - plan["s"])
    room = capital_now - _held(ledger, day)
    qty = min(ideal, room / fill) if room > 0 else 0.0
    if not ideal > 0 or qty < MIN_FIT * ideal * (1.0 - 1e-9):
        return _skip(ledger, p, "fara_capital", day, o, events)
    tr = {"id": _tid(p), "symbol": p["symbol"], "name": p.get("name") or p["symbol"], "cls": cls,
          "cur": p.get("cur") or "", "conf": p.get("conf") or "", "score": p.get("score"),
          "scan_date": p["scan_date"], "plan": dict(plan), "status": "open", "entry_date": day, "entry": o,
          "entry_fill": fill, "cost_pct": cost, "tax_pct": tax, "day_pct": _day_pct(cls), "stop0": plan["s"],
          "stop": plan["s"], "t1": plan["t1"], "t2": plan["t2"], "qty_ideal": ideal, "qty": qty, "qty_open": qty,
          "risk_amount": qty * (o - plan["s"]), "t1_hit": False, "exits": [], "pnl": 0.0,
          "costs": o * (cost + tax) / 100.0 * qty, "r": None, "sessions": 0, "last_bar": None,
          "last_close": None, "marks": [], "split_hold": None, "last_intra": None, "intra_session": None,
          "exit_next_open": None, "exit_after": None, "exit_date": None}
    if p.get("exchange"):
        tr["exchange"] = p["exchange"]
    ledger["trades"].append(tr)
    events.append(_ev_opened(tr, ledger["risk_pct"]))
    _advance(tr, df, verdict, today, data_ok, events)


def _held(ledger, day: str) -> float:
    """Money in open trades at the open of `day`: the quantity still held after the exits dated before
    `day`, valued at the entry fill. Trades entered later are left out and same-day entries opened
    first count in full, so the answer does not depend on how many days one call covers."""
    total = 0.0
    for tr in ledger["trades"]:
        if tr.get("status") in _LIVE and tr["entry_date"] <= day:
            held = tr["qty"] - sum(x["qty"] for x in tr["exits"] if x["t"][:10] < day)
            total += max(held, 0.0) * tr["entry_fill"]
    return total


def _skip(ledger, p, status, day, px, events) -> None:
    rec = {"id": _tid(p), "symbol": p["symbol"], "name": p.get("name") or p["symbol"], "cls": p.get("cls") or "",
           "cur": p.get("cur") or "", "conf": p.get("conf") or "", "score": p.get("score"),
           "scan_date": p["scan_date"], "plan": p["plan"], "status": status, "date": day, "open": px,
           "reason": _SKIPS[status][1]}
    ledger["trades"].append(rec)
    events.append(_ev_skipped(rec))


def _check_split(tr, df, today, events) -> None:
    """Re-express the trade in the frame's units when Yahoo has re-adjusted the history (a split, a bonus-share
    issue or a large dividend): the close of last_bar moved by more than READJUSTED and the witness moved with it,
    within SPLIT_CONFIRM, by more than READJUSTED itself (_witness_ratio). The trade is rescaled by the witness's
    ratio, which is the history's own (the close of last_bar may also carry the revision of a provisional value), a
    ratio below 1 off the split list is booked as a dividend (_dividend: its tax, and the units it bought give up any
    gain above the reinvestment price), and the frame's close becomes the last close.
    When the witness did not move with it, only recent rows changed (Yahoo corrected them, or a bad close was stored):
    the trade takes the frame's close as its last close and last mark, unscaled. A close that is a split-like jump
    from the frame's own close before it is no correction but that row re-fetched in a wrong unit (pence read as
    pounds): it is ignored. A trade without a witness (stored before they were kept) confirms nothing on that run."""
    last = tr.get("last_bar")
    if not last:
        return
    prior = df[df.index <= pd.Timestamp(last)]
    if not len(prior):
        return
    close = float(prior["close"].iloc[-1])
    ref = _finite(tr.get("last_close"))
    if ref is None or ref <= 0:                  # a trade from before last_close was kept: start from this frame
        marks = tr.setdefault("marks", [])
        if not marks or marks[-1][0] < _ds(prior.index[-1]):
            _mark(tr, _ds(prior.index[-1]), close)
        tr["last_close"] = close
        return
    if prior.index[-1] != pd.Timestamp(last):
        return                                   # the frame lacks that bar: nothing to compare with
    ratio = close / ref
    if abs(ratio - 1.0) <= READJUSTED:
        return
    k = _witness_ratio(tr, df)
    if k is not None and abs(k - 1.0) > READJUSTED and abs(ratio / k - 1.0) <= SPLIT_CONFIRM:
        _rescale(tr, k)
        tr.setdefault("splits", []).append([today, k])
        tax = _dividend(tr, df, today, k, close) if k < 1.0 and not _near_split_ratio(k) else None
        events.append(_ev_split(tr, today, k, tax, close))
    elif len(prior) > 1 and _split_like(close / float(prior["close"].iloc[-2])):
        return                                   # a slipped row, not a correction: the stored close stays
    tr["last_close"] = close                     # the frame's close (corrected or revised), in the trade's units
    marks = tr.get("marks") or []
    if marks and marks[-1][0] == last:
        marks[-1][1] = close


def _witness_ratio(tr, df) -> float | None:
    """How far the witness moved since the previous run: df's close on its date over the close stored then (None
    without a witness, or when df lacks that row). A re-adjusted history moves every row before the ex-date by its
    ratio; a correction of recent rows leaves the witness where it was, and a re-adjustment the previous run's frame
    already showed (a small dividend that was let go) is already in it."""
    w = tr.get("witness")
    if not isinstance(w, list) or len(w) != 2 or not isinstance(w[0], str):
        return None
    ts, px = pd.Timestamp(w[0]), _finite(w[1])
    if px is None or px <= 0 or ts not in df.index:
        return None
    return float(df.at[ts, "close"]) / px


def _take_witness(tr, df) -> None:
    """The witness the next run checks a re-adjustment with: [date, close] of the last session before the entry, as
    this run's frame shows it. That row is older than any a correction of recent data touches and older than any
    ex-date the trade can meet, so a re-adjustment moves it. Refreshed on every run, so a trade stored without one
    takes one on its first run; except while df lacks the row dated last_bar: no check could be made, so the
    witness stays as it was for the run that can make it."""
    last = tr.get("last_bar")
    if last and pd.Timestamp(last) not in df.index:
        return
    before = df.index[df.index < pd.Timestamp(tr["entry_date"])]
    if len(before):
        tr["witness"] = [_ds(before[-1]), float(df.at[before[-1], "close"])]


def _dividend(tr, df, today, k: float, close: float) -> float:
    """A re-adjustment by k below 1 and not near a split ratio may be a dividend, which the rescale reinvests whole,
    tax included, at close (last_bar's close in the new units: the history's price of the day before the ex-date,
    which no order gets), on the first bar after last_bar, the ex-date at the latest (today without one). So that part
    of the position, 1 - k of it, gives up any gain above close (tr["reinvested"] keeps [date, share, price], see
    _forfeit), and the trade pays the dividend tax, PAPER_DIVIDEND_TAX_PCT of (1 - k) x close x qty_open (the dividend
    on the position held at that close), booked in its costs and P/L and in its exits as a sale of nothing whose fee
    is the tax, on that date. A bonus issue gets both: a phantom cost, on the safe side. Returns the tax."""
    after = df.index[df.index > pd.Timestamp(tr["last_bar"])]
    t = _ds(after[0]) if len(after) else today
    tr.setdefault("reinvested", []).append([t, 1.0 - k, close])
    fee = (_finite(config.PAPER_DIVIDEND_TAX_PCT) or 0.0) / 100.0 * (1.0 - k) * close * tr["qty_open"]
    if not fee > 0:
        return 0.0
    pos = len(tr["exits"])
    while pos and tr["exits"][pos - 1]["t"] > t:     # before the intraday fills of that session, so in time order
        pos -= 1
    tr["exits"].insert(pos, {"t": t, "px": close, "qty": 0.0, "why": "impozit_dividend", "fee": fee})
    tr["pnl"] -= fee
    tr["costs"] += fee
    return fee


def _rescale(tr, k: float) -> None:
    """Prices x k and quantities / k: the same trade in the re-adjusted units (money P/L and R unchanged). The prices
    its dividends were reinvested at move too."""
    for key in ("entry", "entry_fill", "stop0", "stop", "t1", "t2", "last_close"):
        if _finite(tr.get(key)) is not None:
            tr[key] = tr[key] * k
    tr["plan"] = {key: (v * k if _finite(v) is not None else v) for key, v in (tr.get("plan") or {}).items()}
    for key in ("qty_ideal", "qty", "qty_open"):
        tr[key] = tr[key] / k
    for x in tr["exits"]:
        x["px"], x["qty"] = x["px"] * k, x["qty"] / k
    tr["marks"] = [[d, c * k] for d, c in tr.get("marks") or []]
    if tr.get("reinvested"):
        tr["reinvested"] = [[d, s, p * k] for d, s, p in tr["reinvested"]]


def _walk_daily(tr, df, today, events) -> None:
    new = df[df.index >= pd.Timestamp(tr["entry_date"])]
    if tr.get("last_bar"):
        new = new[new.index > pd.Timestamp(tr["last_bar"])]
    gap = tr.get("cls") != "crypto"                  # crypto trades around the clock: no session open
    cols = [new[k].to_numpy(float) for k in _OHLC] + [new["real"].to_numpy(bool)]
    for ts, o, h, l, c, real in zip(new.index, *cols):
        if tr["status"] != "open":
            break
        d = _ds(ts)
        if _hold_split(tr, d, float(o), today, events):
            break
        tr["sessions"] += 1
        tr["last_bar"] = d
        if tr.get("exit_next_open") and d > tr["exit_after"]:
            _close(tr, d, o, tr["exit_next_open"], events)      # the market order placed after the verdict
        else:
            seen = _seen_intraday(tr, d)
            if seen == "t1":
                _after_t1(tr, h, l, d, events)       # intraday saw the session up to t1; the daily bar adds the rest
            elif seen is None:
                first = d == tr["entry_date"]
                if first:
                    o = tr["entry"]                  # the entry bar opened at the entry (its "buy" open)
                # the entry bar's low-first exception needs its real open, and a close above it (a close back
                # at the entry came after t1 and touched the break-even stop)
                _bar(tr, o, h, l, d, events, gap=gap, entry_bar=first and bool(real) and c > o)
        _mark(tr, d, float(c))
        if tr["status"] == "open" and tr["sessions"] >= MAX_SESSIONS:
            _close(tr, d, c, "timp", events)


def _hold_split(tr, d, o, today, events) -> bool:
    """True when bar d must not be processed: it opens at a split-like ratio of the close before it and waits
    for the history to be re-adjusted, at most SPLIT_HOLD_DAYS weekdays. Then it counts as a real move (False),
    except an up-gap of a reverse split's size, which a reverse split would book as a gain no real order ever
    made: that closes the rest at the last close, dated today (True)."""
    ref = _finite(tr.get("last_close"))
    hold = tr.get("split_hold")
    if ref is None or ref <= 0 or not _split_like(o / ref):
        tr["split_hold"] = None
        return False
    since = hold["since"] if hold else today
    if _sessions_after(since, today) >= SPLIT_HOLD_DAYS:
        tr["split_hold"] = None
        if _reverse_split_size(o / ref):
            _close(tr, today, ref, "split", events, bar=d, bar_open=o)
            return True
        return False
    tr["split_hold"] = {"bar": d, "since": since}
    events.append(_ev_split_check(tr, d, o, ref, today))
    return True


def _split_like(g: float) -> bool:
    """g, a new open over the close before it, looks like a split: 2x or more either way, or near a common
    split ratio."""
    if not (math.isfinite(g) and g > 0):
        return False
    if _reverse_split_size(g) or g <= (1.0 + SPLIT_TOLERANCE) / SPLIT_BIG:
        return True
    return _near_split_ratio(g)


def _near_split_ratio(g: float) -> bool:
    """g is within SPLIT_TOLERANCE of a common split ratio (SPLIT_RATIOS)."""
    return any(abs(g / r - 1.0) <= SPLIT_TOLERANCE for r in SPLIT_RATIOS)


def _reverse_split_size(g: float) -> bool:
    """g, an open over the close before it, is an up-gap as big as a reverse split (1:2 or more, less the
    tolerance). The smaller split-like up-gaps (3/2, 4/3, 5/4) are mostly takeover or earnings gaps."""
    return g >= SPLIT_BIG * (1.0 - SPLIT_TOLERANCE)


def _seen_intraday(tr, d) -> str | None:
    """What intraday did on session d: "all" (it saw d to the end, so it went on to a later session or read d's
    23:45 bar, the last of a crypto day, and it booked a fill on d or later: the daily bar adds nothing), "t1"
    (it took t1 on d and stopped inside d) or None (nothing booked intraday on d or later: the full daily rules
    apply). No stock session reaches 23:45 UTC, and intraday never reads a stock session's last bar."""
    last = tr.get("last_intra") or ""
    whole = last[:10] > d or last >= f"{d}T23:45:00Z"
    if whole and any(len(x["t"]) > 10 and x["t"][:10] >= d for x in tr["exits"]):
        return "all"
    if last[:10] == d and _t1_taken_intraday(tr, d):
        return "t1"
    return None


def _t1_taken_intraday(tr, d) -> bool:
    return any(x["why"] == "t1" and len(x["t"]) > 10 and x["t"][:10] == d for x in tr["exits"])


def _schedule_verdict(tr, df, verdict, today) -> None:
    """A VINDE verdict on the newest bar: a market exit at the open of the first bar dated after `today`.
    Applied on any run whose newest bar the trade has reached, so a same-day re-run whose verdict has become
    VINDE schedules it too; an exit already scheduled stays."""
    if (verdict == "S" and tr["status"] == "open" and not tr.get("exit_next_open")
            and tr.get("last_bar") == _ds(df.index[-1])):
        tr["exit_next_open"], tr["exit_after"] = "verdict", today


def _close_if_stale(tr, df, today, data_ok, events) -> None:
    """No closed bar after last_bar for more than STALE_SESSIONS weekdays before today (no frame, or old rows
    only): the symbol may be suspended, delisted or renamed. The rest exits at min(last close, stop), dated
    today. Today itself is not counted: its bar may still be trading."""
    last = tr.get("last_bar")
    if not data_ok or tr["status"] != "open" or not last:
        return
    if df is not None and df.index[-1] > pd.Timestamp(last):
        return                                   # a newer bar exists (held for a split check)
    if int(np.busday_count(np.datetime64(last, "D") + _ONE_DAY, np.datetime64(today, "D"))) <= STALE_SESSIONS:
        return                                   # weekdays strictly between the last bar and today
    ref = _finite(tr.get("last_close"))
    _close(tr, today, tr["stop"] if ref is None else min(ref, tr["stop"]), "fara_date", events)


def _mark(tr, d: str, close: float) -> None:
    tr["last_close"] = close
    tr.setdefault("marks", []).append([d, close])


# ------------------------------------------------------------------------------------------ fills

def _bar(tr, o, h, l, t, events, gap=True, entry_bar=False) -> None:
    """Steps 1-4 on one bar (daily or 15m). gap=False for a bar that opens no session (a 15m bar after its
    session's first, or any crypto bar): a target the price crossed before the bar fills at the target, like
    a resting limit, not at the open."""
    if o <= tr["stop"]:
        return _close(tr, t, o, "gap", events)
    if o > tr["t2"]:
        if gap:
            return _close(tr, t, o, "t2", events)
        if not tr["t1_hit"]:
            _take_t1(tr, t, tr["t1"], events)
        return _close(tr, t, tr["t2"], "t2", events)
    if not tr["t1_hit"] and o > tr["t1"]:
        _take_t1(tr, t, o if gap else tr["t1"], events)
        return _after_t1(tr, h, l, t, events)               # the whole bar came after that sale
    if l <= tr["stop"]:
        return _close(tr, t, tr["stop"], "stop", events)
    if not tr["t1_hit"] and h > tr["t1"]:
        _take_t1(tr, t, tr["t1"], events)
        return _after_t1(tr, h, l, t, events, low_first=entry_bar and l >= o)
    if h > tr["t2"]:
        _close(tr, t, tr["t2"], "t2", events)


def _after_t1(tr, h, l, t, events, low_first=False) -> None:
    """The rest of a bar after t1 filled on it (the stop is now the entry). A low above the entry, or one
    known to come before t1, never touched the break-even stop: t2 fills if the high passed it. Any other
    low touched the entry after t1, or in an unknown order: the worse order is assumed, the rest exits."""
    if l > tr["stop"] or low_first:
        if h > tr["t2"]:
            _close(tr, t, tr["t2"], "t2", events)
        return
    _close(tr, t, tr["stop"], "stop", events)


def _take_t1(tr, t, px, events) -> None:
    net = _fill(tr, t, px, min(tr["qty"] * 0.5, tr["qty_open"]), "t1")
    tr["t1_hit"] = True
    tr["stop"] = tr["entry"]
    events.append(_ev_t1(tr, t, float(px), net))


def _close(tr, t, px, why, events, **info) -> None:
    net = _fill(tr, t, px, tr["qty_open"], why)
    tr.update(qty_open=0.0, status="closed", exit_date=t[:10], exit_next_open=None,
              r=tr["pnl"] / tr["risk_amount"])
    events.append(_ev_closed(tr, t, net, why, **info))


def _fill(tr, t, px, qty, why) -> float:
    """Sell qty at the market price px, net of the per-side cost; returns the fill price. The exit's "fee", off its
    P/L, is the crypto holding cost of the nights it was held, one of the trade's costs, plus the gain the units a
    reinvested dividend bought give up (_forfeit), which is no cost."""
    px, qty = float(px), float(qty)
    c = tr["cost_pct"] / 100.0
    net = px * (1.0 - c)
    x = {"t": t, "px": net, "qty": qty, "why": why}
    hold = _hold_cost(tr, t[:10], qty)
    fee = hold + _forfeit(tr, net, qty, t[:10])
    if _finite(tr.get("day_pct")) or fee > 0:
        x["fee"] = fee
    tr["exits"].append(x)
    tr["qty_open"] -= qty
    tr["pnl"] += (net - tr["entry_fill"]) * qty - fee
    tr["costs"] += px * c * qty + hold
    return net


def _forfeit(tr, net: float, qty: float, day: str) -> float:
    """The gain qty units sold (or marked) at net on day give up: of each dividend reinvested on or before day, the
    share of the units it bought keeps nothing above the price it was reinvested at (see _dividend). So the trade
    is never better than a holder who kept that dividend as cash, net of tax, with the orders moved."""
    return sum(s * qty * max(net - p, 0.0) for d, s, p in tr.get("reinvested") or [] if d <= day)


def _hold_cost(tr, day: str, qty: float) -> float:
    """The crypto CFD's swap: day_pct of the entry fill per unit and calendar night, from the entry to day."""
    return _swap(tr.get("day_pct"), tr["entry_fill"], tr["entry_date"], day) * qty


def _swap(day_pct, fill: float, start: str, end: str) -> float:
    """day_pct % of fill for every calendar night from the date start to the date end, per unit (0 without a
    rate)."""
    pct = _finite(day_pct) or 0.0
    if pct <= 0:
        return 0.0
    return pct / 100.0 * fill * max(_days(start, end), 0)


def _exit_pnl(tr, x) -> float:
    return (x["px"] - tr["entry_fill"]) * x["qty"] - (x.get("fee") or 0.0)


# --------------------------------------------------------------------------------------- intraday

def update_intraday(ledger: dict, intra: dict[str, pd.DataFrame], *, now) -> list[dict]:
    """Run the stop / t1 / t2 checks of the open trades on the complete 15m bars newer than each trade's last
    check, so alerts fire during the day. A bar is complete when it has closed by `now`, the run's UTC clock
    (start + 15 min <= now), and the feed already holds the bar after it. Returns the t1 and closed events.

    Work starts at the session right after the trade's last daily bar, and only when the frame reaches back
    to that daily session (or to the last 15m bar seen), so no session can be skipped: stocks and ETFs get
    that one session, from its opening bar to its close, crypto every UTC day from there through now, in
    order, up to the 20th session. Each bar must directly follow the one before it (see _intra_todo); the
    first hole, a missing opening bar included, stops the walk, and the daily pass covers the rest. Trades
    with a scheduled verdict exit or a held split are left alone, and so is a trade whose 15m prices look
    split against its last close (the daily pass sorts that out).
    """
    when = _clock(now)
    events: list[dict] = []
    newest = None
    for tr in ledger["trades"]:
        if (tr.get("status") != "open" or tr.get("cls") not in INTRADAY_CLASSES or tr.get("exit_next_open")
                or tr.get("split_hold") or not tr.get("last_bar")):
            continue
        feed = _intra_feed(intra.get(tr["symbol"]) if intra else None)
        df = _closed15(feed, when)
        if df is None:
            continue
        days = np.asarray(df.index.strftime("%Y-%m-%d"), dtype=object)
        o, h, l = (df[k].to_numpy(float) for k in ("open", "high", "low"))
        for j, opening in _intra_todo(tr, df, days, feed.index):
            if tr["status"] != "open":
                break
            t = _iso(df.index[j])
            # only a stock or ETF session's opening bar opens: crypto's midnight, and any later bar, fill
            # targets at the level
            _bar(tr, o[j], h[j], l[j], t, events, gap=opening)
            tr["last_intra"], tr["intra_session"] = t, days[j]
            newest = max(newest or t, t)
    if newest:
        _touch(ledger, newest)
    return events


def _intra_todo(tr, df, days, feed: pd.DatetimeIndex) -> list[tuple[int, bool]]:
    """(position in df, opens a session) of the closed 15m bars intraday may process now for tr, in order.

    Every bar must be complete and directly follow the bar before it, so "seen to the end" means seen whole.
    A stock or ETF session starts at its opening bar, the one starting at its exchange's opening time (earlier
    bars of that day are pre-market), and ends at its close; without that bar, or without known hours, the
    session is left to the daily pass, since its first part is unknown. Crypto has no open: its first bar is
    the one right after the 23:45 bar of last_bar's day (or after the last 15m bar seen), across UTC midnight
    too. A bar also needs the bar after it in `feed` (the cleaned frame with the forming bars), so the feed has
    moved past it: until then it may still be filling. The walk stops at the first bar that fails."""
    last, seen = tr["last_bar"], tr.get("last_intra")
    if seen and seen[:10] <= last:
        seen = None                              # the daily pass has covered that session since
    crypto = tr.get("cls") == "crypto"
    opening = end = None                         # a stock session's opening bar and close (UTC)
    if seen is None:
        if days[0] > last:
            return []                            # the frame must reach back to the last daily session
        nxt = int(np.searchsorted(days, last, side="right"))      # the first bar after the last daily session
        if nxt >= len(df):
            return []
        if crypto:                               # it follows the 23:45 bar of last_bar's day
            start, prev_t = nxt, pd.Timestamp(last, tz="UTC") + pd.Timedelta(days=1) - INTRA_BAR
        else:
            hours = session_hours(_inst(tr), days[nxt])
            if hours is None:
                return []
            opening, end = hours
            start = int(df.index.searchsorted(opening))
            if start >= len(df) or df.index[start] != opening:
                return []                        # no opening bar (yet): the session's first part is unknown
            prev_t = opening - INTRA_BAR
        if _split_suspect(tr, float(df["close"].iloc[nxt - 1]), float(df["open"].iloc[start])):
            return []
        prev = last
    else:
        prev_t = pd.Timestamp(seen)
        if df.index[0] > prev_t:
            return []                            # ... or to the last 15m bar seen
        start = int(df.index.searchsorted(prev_t, side="right"))
        prev = seen[:10]
        if not crypto:
            hours = session_hours(_inst(tr), prev)
            if hours is None:
                return []
            end = hours[1]
    room = MAX_SESSIONS - int(tr.get("sessions") or 0)      # sessions left before the time exit
    out = []
    for j in range(start, len(df)):
        d, t = days[j], df.index[j]
        if d != prev:                            # a new session: the next one, or stop here
            if crypto:
                ok = _adjacent(prev, d, "crypto") and _days(last, d) <= room
            else:
                ok = prev == last and _adjacent(last, d, tr.get("cls"))
            if not ok:
                break
            prev = d
        if end is not None and t >= end:
            break                                # the stock session has closed: later bars are after-hours
        if t - prev_t != INTRA_BAR:
            break                                # a hole: the bars in it are unknown
        if t + INTRA_BAR not in feed:
            break                                # the feed has not moved past this bar: it may still be filling
        out.append((j, opening is not None and t == opening))
        prev_t = t
    return out


def _split_suspect(tr, before: float, first: float) -> bool:
    """The 15m prices disagree with the trade's last close the way a re-adjusted history would: `before`, the last
    15m close of the last daily session, is more than READJUSTED (5 %) away from it (a split, or a bonus-share issue
    such as TLV.RO's 1.148 yearly ones), or `first`, the next session's first open, is at a split-like ratio of it."""
    ref = _finite(tr.get("last_close"))
    if ref is None or ref <= 0:
        return False
    return abs(before / ref - 1.0) > READJUSTED or _split_like(first / ref)


def _adjacent(a: str, b: str, cls: str | None) -> bool:
    """Session b directly follows session a: the next day for crypto, no weekday in between otherwise
    (an exchange holiday in between also blocks, which only defers that session to the daily pass)."""
    da, db = np.datetime64(a, "D"), np.datetime64(b, "D")
    if cls == "crypto":
        return bool(db - da == _ONE_DAY)
    return int(np.busday_count(da + _ONE_DAY, db)) == 0


def _days(a: str, b: str) -> int:
    return int((np.datetime64(b, "D") - np.datetime64(a, "D")) / _ONE_DAY)


# ------------------------------------------------------------------------------------- short term

def record_short_term(ledger: dict, events: list[dict], intra: dict[str, pd.DataFrame], *, now) -> None:
    """Record the radar's 'trend' events as long-only short-term trades in ledger["short"] and advance the
    pending and open ones on the complete 15m bars: closed by `now`, the run's UTC clock (start + 15 min <=
    now), and moved past by the feed, which holds a later bar (a delayed feed's newest bar may still be
    filling, and each bar is read once). Any later bar will do, not only the next one: a stock session's last
    bar is complete once the next session's first bar is in, as no daily pass covers the short line.

    Events are deduped by id; one older than SHORT_DEDUPE_DAYS is never new (trend ids are keyed by bar
    time and the radar only reports recent bars), so only the ids of that window must be remembered.
    dir == -1 and tradable == False are ignored; a missing dir counts as +1 and a missing tradable flag as
    tradable. Entry: the open of the first 15m bar starting after t. Stop: entry - ATR(14) of the bars
    before the entry, checked first (a gap through it fills at the open). Exit: the close of the 8th bar.
    Fills pay the per-side cost of the event's cls / cur (without a class, the dearest class plus the
    conversion fee), a buy of a real share its market's transaction tax, and a crypto trade the CFD's swap for
    every UTC midnight between its entry and exit bars ("fee", per unit, taken off r). A pending or open trade whose
    symbol has had no 15m bar for more than SHORT_STALE_SESSIONS weekdays expires. Finished trades beyond
    the newest SHORT_KEEP and older than the dedupe window are folded into ledger["short_totals"].
    """
    when = _clock(now)
    shorts = ledger.setdefault("short", [])
    horizon = _iso(when - pd.Timedelta(days=SHORT_DEDUPE_DAYS))
    seen = {s.get("id") for s in shorts}
    stamps = []
    for e in events or ():
        if not isinstance(e, dict) or e.get("type") != "trend" or not _is_long(e.get("dir")):
            continue
        if e.get("tradable") is not None and not e["tradable"]:
            continue
        eid, sym, t = e.get("id"), e.get("symbol"), _utc(e.get("t"))
        if not eid or not sym or t is None or _iso(t) < horizon or eid in seen:
            continue
        seen.add(eid)
        cls = e.get("cls") or e.get("c") or ""
        shorts.append({"id": eid, "symbol": sym, "name": e.get("name") or sym, "cls": cls, "t": _iso(t),
                       "status": "pending", "cost_pct": _cost_pct(cls, e.get("cur")),
                       "tax_pct": _buy_tax_pct(sym, cls), "day_pct": _day_pct(cls), "entry_t": None, "entry": None,
                       "entry_fill": None, "atr": None, "stop": None, "bars": 0, "last": None, "exit_t": None,
                       "exit": None, "fee": None, "why": None, "r": None})
        stamps.append(_iso(t))
    today = _ds(when)
    for s in shorts:
        if s.get("status") in ("pending", "open"):
            df = _complete15(_intra_feed(intra.get(s["symbol"]) if intra else None), when)
            stamp = _advance_short(s, df) if df is not None else None
            if stamp:
                stamps.append(stamp)
            if s["status"] in ("pending", "open") and _short_stale(s, df, today):
                _expire_short(s, f"fără bare de 15 minute de peste {SHORT_STALE_SESSIONS} zile lucrătoare")
    _fold_short(ledger, horizon)
    if stamps:
        _touch(ledger, max(stamps))


def _short_stale(s, df, today: str) -> bool:
    """The symbol has had no 15m bar for more than SHORT_STALE_SESSIONS weekdays before today (counted from
    the trade's own last time when no bar is newer): it has left the radar's watchlist."""
    ref = s.get("last") or s.get("t") or ""
    if df is not None:
        ref = max(ref, _iso(df.index[-1]))
    if not ref:
        return False
    gap = np.busday_count(np.datetime64(ref[:10], "D") + _ONE_DAY, np.datetime64(today, "D"))
    return int(gap) > SHORT_STALE_SESSIONS


def _fold_short(ledger, horizon: str) -> None:
    """Keep ledger["short"] small: the finished trades beyond the newest SHORT_KEEP whose event time is older
    than horizon (the dedupe window) leave the list, the closed ones adding to short_totals."""
    shorts = ledger["short"]
    done = [i for i, s in enumerate(shorts) if s.get("status") not in ("pending", "open")]
    drop = {i for i in done[:max(len(done) - SHORT_KEEP, 0)] if (shorts[i].get("t") or "") < horizon}
    if not drop:
        return
    tot = ledger.get("short_totals") if isinstance(ledger.get("short_totals"), dict) else {}
    n, wins, sum_r = int(tot.get("n") or 0), int(tot.get("wins") or 0), float(tot.get("sum_r") or 0.0)
    for i in sorted(drop):
        r = _finite(shorts[i].get("r")) if shorts[i].get("status") == "closed" else None
        if r is not None:
            n, wins, sum_r = n + 1, wins + (r > 0), sum_r + r
    ledger["short_totals"] = {"n": n, "wins": wins, "sum_r": sum_r}
    ledger["short"] = [s for i, s in enumerate(shorts) if i not in drop]


def _advance_short(s, df) -> str | None:
    """Move one short-term trade forward on df; returns the newest bar time used, if any."""
    idx = df.index
    c = s["cost_pct"] / 100.0
    if s["status"] == "pending":
        t = pd.Timestamp(s["t"])
        if idx[0] > t:
            return _expire_short(s, "datele de 15 minute nu mai ajung până la semnal")
        k = int(idx.searchsorted(t, side="right"))            # first bar starting strictly after t
        if k >= len(idx):
            return None                                        # the entry bar has not come yet
        a = float(atr(df.iloc[:k], SHORT_ATR_N).iloc[-1]) if k >= SHORT_ATR_N else math.nan
        if not (math.isfinite(a) and a > 0):
            return _expire_short(s, "prea puține bare pentru ATR")
        entry = float(df["buy"].iloc[k])
        tax = (_finite(s.get("tax_pct")) or 0.0) / 100.0
        s.update(status="open", entry_t=_iso(idx[k]), entry=entry, entry_fill=entry * (1.0 + c + tax), atr=a,
                 stop=entry - a)
        start = k
    else:
        last = pd.Timestamp(s["last"])
        if idx[0] > last:
            return _expire_short(s, "lipsesc bare de 15 minute")
        start = int(idx.searchsorted(last, side="right"))
    stamp = None
    opens, lows, closes = (df[k].to_numpy(float) for k in ("open", "low", "close"))
    for j in range(start, len(idx)):
        s["bars"] += 1
        s["last"] = stamp = _iso(idx[j])
        o = s["entry"] if s["bars"] == 1 else opens[j]           # the entry bar opened at the entry
        if o <= s["stop"]:
            px, why = o, "gap"
        elif lows[j] <= s["stop"]:
            px, why = s["stop"], "stop"
        elif s["bars"] >= SHORT_BARS:
            px, why = closes[j], "timp"
        else:
            continue
        net = float(px) * (1.0 - c)
        # a crypto CFD pays its swap for every UTC midnight it was held over, like the daily trades
        fee = _swap(s.get("day_pct"), s["entry_fill"], s["entry_t"][:10], stamp[:10])
        s.update(status="closed", exit_t=stamp, exit=net, why=why, fee=fee,
                 r=(net - s["entry_fill"] - fee) / (s["entry"] - s["stop"]))
        break
    return stamp


def _expire_short(s, reason) -> None:
    s.update(status="expirat", why=reason)


def _is_long(d) -> bool:
    if d is None:
        return True
    v = _finite(d)
    return v is not None and v >= 0


# -------------------------------------------------------------------------------------- scorecard

def scorecard(ledger: dict, benchmark: pd.Series | None) -> dict:
    """Summary for the Scor screen. Read-only; with no trades it returns zeros and None.

    win_rate is a fraction (R > 0 counts as a win, anything else as a loss); avg_r = expectancy_r = mean R
    of the closed trades; avg_win_r / avg_loss_r are the mean R of the wins / losses; profit_factor is the
    money won over the money lost (None without losses). total_return_pct is the realised P/L over the
    capital. max_dd_pct is the deepest fall of the realised equity samples below their running peak
    (starting from the capital), as a signed percent: -4.2 means 4.2 % under the peak; max_dd_mtm_pct is
    the same on the mark-to-market samples (open trades valued at each sample's close, net of the selling
    cost), which also counts the falls of trades still open. costs_total is every cost paid by the trades
    (spreads, conversion fees, transaction taxes, crypto holding costs, dividend taxes, including the entry costs
    of open trades), in EUR. bench is the benchmark's closes rebased to the capital at the first equity date and
    sampled (last close on or before) at every equity date; [] without a benchmark. recent lists the last
    20 closed trades, newest exit first. skipped counts the picks that never became trades, by status.
    Also: capital, risk_pct, updated_at.
    """
    capital = _finite(ledger.get("capital")) or 0.0
    trades = [t for t in ledger.get("trades") or [] if isinstance(t, dict)]
    live = [t for t in trades if t.get("status") in _LIVE]
    closed = [t for t in trades if t.get("status") == "closed" and _finite(t.get("r")) is not None]
    wins = [t for t in closed if t["r"] > 0]
    losses = [t for t in closed if t["r"] <= 0]
    head = _stats([t["r"] for t in closed])
    gross_loss = -sum(_finite(t.get("pnl")) or 0.0 for t in losses)
    realised = sum(_finite(t.get("pnl")) or 0.0 for t in live)
    samples = [s for s in ledger.get("equity") or [] if isinstance(s, (list, tuple)) and len(s) >= 2]
    equity = [[str(s[0]), float(s[1])] for s in samples]
    marked = [float(s[2]) if len(s) > 2 and _finite(s[2]) is not None else float(s[1]) for s in samples]
    shorts = [s for s in ledger.get("short") or []
              if isinstance(s, dict) and s.get("status") == "closed" and _finite(s.get("r")) is not None]
    folded = ledger.get("short_totals") if isinstance(ledger.get("short_totals"), dict) else {}
    recent = sorted(closed, key=lambda t: (t.get("exit_date") or "", t.get("entry_date") or "", t.get("id") or ""),
                    reverse=True)[:RECENT_N]
    return {
        "trades": head["n"],
        "open": sum(1 for t in trades if t.get("status") == "open"),
        "win_rate": head["win_rate"],
        "avg_r": head["avg_r"],
        "expectancy_r": head["avg_r"],
        "avg_win_r": _mean_r(wins),
        "avg_loss_r": _mean_r(losses),
        "profit_factor": (_round(sum(_finite(t.get("pnl")) or 0.0 for t in wins) / gross_loss, 4)
                          if gross_loss > 0 else None),
        "total_return_pct": _round(realised / capital * 100.0, 2) if capital > 0 else 0.0,
        "max_dd_pct": _max_dd_pct(capital, [v for _, v in equity]),
        "max_dd_mtm_pct": _max_dd_pct(capital, marked),
        "costs_total": _round(sum(_finite(t.get("costs")) or 0.0 for t in live), 2),
        "equity": equity,
        "bench": _bench(benchmark, equity, capital),
        "by_class": _group(closed, "cls"),
        "by_conf": _group(closed, "conf"),
        "short_term": _stats([s["r"] for s in shorts], folded),
        "recent": [_recent_row(t) for t in recent],
        "skipped": {k: sum(1 for t in trades if t.get("status") == k) for k in _SKIPS},
        "capital": capital,
        "risk_pct": _finite(ledger.get("risk_pct")),
        "updated_at": ledger.get("updated_at"),
    }


def _stats(rs: list[float], folded: dict | None = None) -> dict:
    """{n, win_rate, avg_r} of the R values rs, plus the trades folded into {n, wins, sum_r} totals."""
    folded = folded or {}
    n0, wins0, sum0 = (_finite(folded.get(k)) or 0.0 for k in ("n", "wins", "sum_r"))
    n = len(rs) + int(n0)
    if not n:
        return {"n": 0, "win_rate": None, "avg_r": None}
    wins = sum(1 for r in rs if r > 0) + wins0
    return {"n": n, "win_rate": _round(wins / n, 4), "avg_r": _round((sum(rs) + sum0) / n, 4)}


def _mean_r(trades: list[dict]) -> float | None:
    return _round(sum(t["r"] for t in trades) / len(trades), 4) if trades else None


def _group(closed: list[dict], key: str) -> dict:
    groups: dict[str, list[float]] = {}
    for t in closed:
        groups.setdefault(str(t.get(key) or ""), []).append(t["r"])
    return {k: _stats(v) for k, v in sorted(groups.items())}


def _max_dd_pct(capital: float, values: list[float]) -> float:
    peak = capital if capital > 0 else (values[0] if values else 0.0)
    worst = 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            worst = min(worst, v / peak - 1.0)
    return _round(worst * 100.0, 2)


def _bench(benchmark, equity: list, capital: float) -> list:
    if benchmark is None or not equity or not capital > 0:
        return []
    s = benchmark["close"] if isinstance(benchmark, pd.DataFrame) else pd.Series(benchmark)
    if s.empty:
        return []
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s = pd.Series(pd.to_numeric(s, errors="coerce").to_numpy(float), index=idx.normalize())
    s = s[np.isfinite(s.to_numpy())]
    s = s[~s.index.duplicated(keep="last")].sort_index()
    if s.empty:
        return []
    vals = s.asof(pd.DatetimeIndex([pd.Timestamp(d) for d, _ in equity])).to_numpy(float)
    base = vals[0]
    if not (math.isfinite(base) and base > 0):
        return []
    return [[d, _round(capital * v / base, 2)] for (d, _), v in zip(equity, vals) if math.isfinite(v)]


def _recent_row(t: dict) -> dict:
    exits = [x for x in t.get("exits") or [] if isinstance(x, dict)]
    qty = sum(x.get("qty") or 0.0 for x in exits)
    avg_exit = sum((x.get("px") or 0.0) * (x.get("qty") or 0.0) for x in exits) / qty if qty > 0 else None
    return {"id": t.get("id"), "symbol": t.get("symbol"), "name": t.get("name") or t.get("symbol"),
            "cls": t.get("cls") or "", "conf": t.get("conf") or "", "score": t.get("score"),
            "entry_date": t.get("entry_date"), "entry": _sig(t.get("entry")), "entry_fill": _sig(t.get("entry_fill")),
            "stop": _sig(t.get("stop0")), "t1": _sig(t.get("t1")), "t2": _sig(t.get("t2")),
            "exit_date": t.get("exit_date"), "exit": _sig(avg_exit), "why": exits[-1].get("why") if exits else None,
            "pnl": _round(t["pnl"], 2) if _finite(t.get("pnl")) is not None else None, "r": _round(t["r"], 4),
            "cost_pct": _finite(t.get("cost_pct")),
            "costs": _round(t["costs"], 2) if _finite(t.get("costs")) is not None else None,
            "exits": [dict(x) for x in exits]}


# ------------------------------------------------------------------------------------------ texts

def _ev(rec, kind, t, severity, title, text, key=None, **extra) -> dict:
    eid = f"paper:{rec['id']}:{kind}" + (f":{key}" if key else "")
    return {"id": eid, "type": kind, "symbol": rec["symbol"], "name": rec.get("name") or rec["symbol"], "t": t,
            "severity": severity, "title_ro": title, "text_ro": text, "link": "#/scor", **extra}


def _ev_opened(tr, risk_pct) -> dict:
    text = f"Am cumpărat virtual {_label(tr)} la deschiderea zilei, la {_px(tr['entry'])}"
    tax = _finite(tr.get("tax_pct")) or 0.0
    if tr["cost_pct"] + tax > 0:
        text += f"; cu costurile de tranzacționare ({_pct_txt(tr['cost_pct'] + tax)} la cumpărare"
        if tax > 0:
            text += f", din care {_pct_txt(tax)} taxă pe tranzacții"
        text += f") prețul plătit e {_px(tr['entry_fill'])}"
    text += (f". Stop-ul e la {_px(tr['stop0'])}, ținta 1 la {_px(tr['t1'])}, ținta 2 la {_px(tr['t2'])}. "
             f"Risc: {_eur(tr['risk_amount'])}")
    if tr["qty"] < tr["qty_ideal"] * (1.0 - 1e-9):
        share = _pct_txt(round(100.0 * tr["qty"] / tr["qty_ideal"]))
        text += (f". Poziția e redusă la {share} din mărimea normală, pentru că restul capitalului virtual e "
                 f"deja în alte poziții.")
    else:
        text += f", adică {_pct_txt(risk_pct)} din capitalul virtual."
    if _finite(tr.get("day_pct")):
        text += (f" Crypto la XTB e un CFD: fiecare noapte în care poziția e ținută costă {_pct_txt(tr['day_pct'])} "
                 f"din valoarea ei (swap).")
    return _ev(tr, "opened", tr["entry_date"], "info", f"Paper trading: am cumpărat {tr['symbol']}", text,
               px=tr["entry_fill"])


def _ev_t1(tr, t, px, net) -> dict:
    entry = _px(tr["entry"])
    if px > tr["t1"]:
        text = (f"{_label(tr)} a deschis peste ținta 1, la {_px(px)}. Am vândut virtual jumătate din poziție "
                f"la deschidere și am mutat stop-ul la prețul de intrare ({entry}).")
    else:
        text = (f"Am vândut virtual jumătate din poziție la {_px(net)} și am mutat stop-ul la prețul de intrare "
                f"({entry}), ca restul să nu mai poată aduce o pierdere, în afară de costuri sau de un gap.")
    return _ev(tr, "t1", t, "important", f"Paper trading: {tr['symbol']} a atins ținta 1", text, px=net)


def _ev_closed(tr, t, px, why, bar=None, bar_open=None) -> dict:
    sym, res = tr["symbol"], f"{_r_txt(tr['r'])} ({_eur(tr['pnl'], signed=True)})"
    if why == "gap":
        sev, title = "urgent", f"Paper trading: {sym} a deschis sub stop"
        text = (f"Prețul a deschis sub stop-ul de la {_px(tr['stop'])}, așa că tranzacția virtuală s-a închis "
                f"la deschidere, la {_px(px)}. Rezultat: {res}.")
    elif why == "stop" and tr["t1_hit"]:
        sev, title = "important", f"Paper trading: {sym} a ieșit la prețul de intrare"
        text = (f"Restul poziției s-a închis la prețul de intrare ({_px(px)} după costuri), după ce ținta 1 "
                f"fusese atinsă. Rezultat total: {res}.")
    elif why == "stop":
        sev, title = "urgent", f"Paper trading: {sym} a atins stop-ul"
        text = f"Tranzacția virtuală s-a închis la stop, la {_px(px)}. Rezultat: {res}."
    elif why == "t2":
        sev, title = "important", f"Paper trading: {sym} a atins ținta 2"
        text = f"Tranzacția virtuală s-a închis la {_px(px)}. Rezultat total: {res}."
    elif why == "verdict":
        sev, title = "info", f"Paper trading: {sym} a ieșit, verdictul e VINDE"
        text = (f"Verdictul pentru {_label(tr)} a devenit VINDE după închiderea pieței, așa că tranzacția "
                f"virtuală s-a închis la următoarea deschidere, la {_px(px)}. Rezultat: {res}.")
    elif why == "fara_date":
        sev = "urgent"
        title = (f"Paper trading: {sym} – Fără date noi de peste {STALE_SESSIONS} zile - închis virtual, "
                 f"verifică manual")
        text = (f"Nu au mai venit prețuri noi pentru {_label(tr)} de peste {STALE_SESSIONS} zile de "
                f"tranzacționare, așa că am închis virtual restul poziției la {_px(px)} (cel mai mic dintre "
                f"ultima închidere și stop, după costuri). Rezultat: {res}. Verifică manual ce s-a întâmplat: "
                f"simbolul poate fi suspendat, delistat sau redenumit.")
    elif why == "split":
        ref = tr["last_close"]
        sev = "urgent"
        title = f"Paper trading: {sym} – Posibil split neconfirmat - închis virtual, verifică manual"
        text = (f"{_label(tr)} a deschis pe {_date_txt(bar)} la {_px(bar_open)}, adică de "
                f"{_ratio_txt(bar_open / ref)} ori ultima închidere ({_px(ref)}), iar istoricul de prețuri nu s-a "
                f"ajustat în {SPLIT_HOLD_DAYS} zile lucrătoare. Un asemenea salt poate fi un split invers, care nu "
                f"aduce niciun câștig, așa că nu l-am trecut ca profit: am închis virtual restul poziției la "
                f"ultima închidere, {_px(px)} după costuri. Rezultat: {res}. Verifică manual ce s-a întâmplat.")
    else:
        sev, title = "info", f"Paper trading: {sym} a ieșit după {MAX_SESSIONS} de zile"
        text = (f"Au trecut {MAX_SESSIONS} de zile de tranzacționare de la intrare, fără stop și fără ținta 2, "
                f"așa că tranzacția virtuală s-a închis la prețul de închidere, {_px(px)}. Rezultat: {res}.")
    return _ev(tr, "closed", t, sev, title, text, px=px, why=why, r=tr["r"], pnl=tr["pnl"])


def _ev_split(tr, t, ratio, tax=None, px=None) -> dict:
    """tax: None for a split, else the dividend tax paid on a dividend reinvested at px."""
    k = _ratio_txt(ratio)
    text = (f"Istoricul de prețuri pentru {_label(tr)} a fost reajustat, după un split, o emisiune de acțiuni "
            f"gratuite sau un dividend mare: toate prețurile vechi au fost înmulțite cu {k}. Am ajustat la fel "
            f"tranzacția virtuală: intrarea, stop-ul și țintele × {k}, cantitatea ÷ {k}.")
    if tax is not None:
        text += (f" Raportul nu e unul de split, așa că poate fi un dividend: îl socotesc reinvestit, dar scad din "
                 f"profit impozitul de {_pct_txt(config.PAPER_DIVIDEND_TAX_PCT)} pe dividend, adică {_eur(tax)}, iar "
                 f"partea din poziție cumpărată cu el nu aduce câștig peste prețul de reinvestire, {_px(px)}, ca și "
                 f"cum dividendul ar fi rămas în bani. O emisiune de acțiuni gratuite nu plătește impozit, iar "
                 f"acțiunile primite chiar pot câștiga, dar le aplic și ei pe amândouă, din prudență.")
    else:
        text += " Profitul în euro și R nu se schimbă (un dividend e socotit reinvestit)."
    return _ev(tr, "split", t, "info", f"Paper trading: {tr['symbol']} – Split ajustat", text, key=t,
               ratio=float(ratio))


def _ev_split_check(tr, d, o, ref, t) -> dict:
    if _reverse_split_size(o / ref):             # a reverse split is never booked as a gain
        then = "închid virtual restul poziției la ultima închidere, fără să trec saltul ca profit"
    else:
        then = "o tratez ca pe o mișcare reală a prețului"
    text = (f"{_label(tr)} a deschis pe {_date_txt(d)} la {_px(o)}, adică de {_ratio_txt(o / ref)} ori ultima "
            f"închidere ({_px(ref)}): un raport tipic pentru un split. Nu am folosit încă bara. Verifică manual "
            f"dacă a fost un split: dacă istoricul de prețuri se ajustează, ajustez și tranzacția; dacă nu, după "
            f"{SPLIT_HOLD_DAYS} zile lucrătoare {then}.")
    return _ev(tr, "split_check", t, "urgent", f"Paper trading: {tr['symbol']} – Posibil split - verifică manual",
               text, key=d, px=float(o))


def _ev_skipped(rec) -> dict:
    kind, sym, lbl, plan = _SKIPS[rec["status"]][0], rec["symbol"], _label(rec), rec["plan"]
    if rec["status"] == "ratat":
        title = f"Paper trading: intrare ratată în {sym}"
        text = (f"{lbl} a deschis la {_px(rec['open'])}, deja la sau peste ținta 1 ({_px(plan['t1'])}). "
                f"Nu mai merita cumpărat, așa că intrarea nu s-a făcut.")
    elif rec["status"] == "invalidat":
        title = f"Paper trading: plan anulat pentru {sym}"
        text = (f"{lbl} a deschis la {_px(rec['open'])}, la sau sub stop-ul din plan ({_px(plan['s'])}). "
                f"Planul nu mai era valabil, așa că intrarea nu s-a făcut.")
    elif rec["status"] == "fara_capital":
        title = f"Paper trading: fără capital pentru {sym}"
        text = (f"{lbl} a deschis la {_px(rec['open'])}, dar capitalul virtual era deja în pozițiile deschise "
                f"(fără împrumut), așa că intrarea nu s-a făcut.")
    else:
        title = f"Paper trading: intrare expirată pentru {sym}"
        text = (f"Nu au apărut prețuri noi pentru {lbl} în {PENDING_SESSIONS} zile de tranzacționare după "
                f"analiză, așa că intrarea a expirat.")
    return _ev(rec, kind, rec["date"], "info", title, text)


def _label(rec) -> str:
    name, sym = rec.get("name"), rec["symbol"]
    return f"{name} ({sym})" if name and name != sym else sym


def _num(x: float, d: int) -> tuple[Decimal, str]:
    """Rounded |x| (half away from zero) and its Romanian text: thousands dot, decimal comma, U+2212 minus."""
    q = Decimal(repr(abs(float(x)))).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)
    s = f"{q:,.{d}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return q, (_MINUS + s if x < 0 and q != 0 else s)


def _px(x: float) -> str:
    """Prices as the web app shows them: 2 decimals from 1, 4 from 0.01, else 6."""
    a = abs(float(x))
    return _num(x, 2 if a >= 1 or a == 0 else 4 if a >= 0.01 else 6)[1]


def _eur(x: float, signed: bool = False) -> str:
    q, s = _num(x, 2)
    return f"{'+' if signed and x > 0 and q != 0 else ''}{s} €"


def _r_txt(r: float) -> str:
    q, s = _num(r, 2)
    return f"{'+' if r > 0 and q != 0 else ''}{s}R"


def _pct_txt(x: float) -> str:
    x = float(x)
    return f"{int(x)}%" if x.is_integer() else f"{_num(x, 2)[1].rstrip('0').rstrip(',')}%"


def _ratio_txt(x: float) -> str:
    """A price ratio with up to 4 decimals: 0,5 · 10 · 0,6667."""
    s = _num(x, 4)[1]
    return s.rstrip("0").rstrip(",") if "," in s else s


def _date_txt(d: str) -> str:
    return f"{d[8:10]}.{d[5:7]}.{d[:4]}"


# ---------------------------------------------------------------------------------------- helpers

def _cost_pct(cls, cur) -> float:
    """Per-side cost in % of the price: the class's spread and slippage, plus the conversion fee for stocks
    and ETFs quoted in a currency the account does not hold (config.PAPER_ACCOUNT_CCYS). An unknown
    currency counts as foreign; an unknown class costs like the dearest class and pays the fee too."""
    table = config.PAPER_COST_PCT
    base = table.get(cls) if cls else None
    if base is None:
        base = max(table.values(), default=0.0)
    foreign = (cur or "") not in config.PAPER_ACCOUNT_CCYS
    fee = config.PAPER_FX_FEE_PCT if foreign and (cls in FX_FEE_CLASSES or cls not in table) else 0.0
    return float(base) + float(fee)


def _buy_tax_pct(symbol, cls) -> float:
    """The transaction tax on a buy of a real share, in % (config.PAPER_BUY_TAX_PCT, by Yahoo suffix)."""
    if cls not in STOCK_CLASSES:
        return 0.0
    sym = str(symbol or "").upper()
    dot = sym.rfind(".")
    return float(config.PAPER_BUY_TAX_PCT.get(sym[dot:], 0.0)) if dot >= 0 else 0.0


def _day_pct(cls) -> float:
    """The holding cost per calendar night, in % of the position's entry value: crypto CFDs only."""
    return float(config.PAPER_CRYPTO_DAY_PCT) if cls == "crypto" else 0.0


def _inst(rec) -> dict:
    """The universe-record fields closed_daily needs, from a trade or a pending pick."""
    inst = {"symbol": rec["symbol"], "cls": rec.get("cls") or ""}
    if rec.get("exchange"):
        inst["exchange"] = rec["exchange"]
    return inst


def _daily(df, rec, when, day: str) -> pd.DataFrame | None:
    """The daily bars of rec's symbol final at `when` and dated <= day, cleaned (see _bars, placeholders by
    class) on a tz-naive midnight index, ascending and unique."""
    if df is None or len(df) == 0:
        return None
    df = closed_daily(df, _inst(rec), when)
    if len(df) == 0:
        return None
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    out = _bars(df, idx.normalize(), placeholders=rec.get("cls") in PLACEHOLDER_CLASSES)
    if out is None:
        return None
    out = out[out.index <= pd.Timestamp(day)]
    return out if len(out) else None


def _complete15(feed, when) -> pd.DataFrame | None:
    """The 15m bars of feed (see _intra_feed) that have closed by `when` and that the feed has moved past: it
    holds a later bar, so the newest one, which a delayed feed may still be filling, is left out."""
    df = _closed15(feed, when)
    if df is None:
        return None
    df = df[df.index < feed.index[-1]]
    return df if len(df) else None


def _intra_feed(df) -> pd.DataFrame | None:
    """15m OHLC on a UTC index (bar start), ascending, unique, cleaned (see _bars), forming bars included."""
    if df is None or len(df) == 0:
        return None
    idx = pd.DatetimeIndex(df.index)
    return _bars(df, idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC"))


def _closed15(df, when) -> pd.DataFrame | None:
    """The 15m bars of df that have closed by `when` (start + 15 min <= when)."""
    if df is None:
        return None
    out = df[df.index + INTRA_BAR <= when]
    return out if len(out) else None


def _bars(df, idx, placeholders: bool = False) -> pd.DataFrame | None:
    """OHLC on idx, ascending and unique (the last of duplicates wins), plus "buy" and "real". Prices are
    positive: 0 or less is missing. A row is broken and dropped without a finite high, low or close, with its high
    under its low, or with a close more than CLOSE_SLACK outside its range (a closer one is clipped into it).

    An open within CLOSE_SLACK of the range is a real opening print (an opening auction can trade a hair outside the
    range of the session after it, and Yahoo's adjusted prices can put an open there: CSPX.L opened 0.18 % under its
    low on a 1.5 % gap-down day), and each order meets it on its worse side: "buy", the open a market buy fills at, is
    the open or the low, whichever is higher, so a buy never fills under the print; "open", the open a position
    already held meets, is the open or the high, whichever is lower, so a sale never fills over it (a stop it gaps
    through fills at the print, under the low). A missing open, or one further out (a stale or garbled value), takes
    the previous close (its own close for the first row), clipped into the range; but "open" is the low when the row
    reports an open further under the low: the session opened down there, so a stop could not fill higher ("buy"
    keeps the previous close there, the higher and so the worse fill). "real": the open came from the source, inside
    the range. With placeholders, flat rows without volume (O=H=L=C, volume 0 or missing) go too: a holiday filed
    as a bar is not a session."""
    cols = {str(c).lower(): c for c in df.columns}
    if not set(_OHLC) <= set(cols):
        return None

    def num(name):
        return pd.to_numeric(df[cols[name]], errors="coerce").to_numpy(dtype=float, na_value=np.nan)

    data = {k: num(k) for k in _OHLC}
    data["volume"] = num("volume") if "volume" in cols else np.full(len(df), np.nan)
    out = pd.DataFrame(data, index=idx)
    out = out[~out.index.duplicated(keep="last")].sort_index()

    def positive(name):                          # prices are positive: 0 or less is missing
        a = out[name].to_numpy()
        return np.where(a > 0, a, np.nan)

    o, h, l, c = (positive(k) for k in _OHLC)
    v = out["volume"].to_numpy()
    good = (np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & (l <= h)
            & (c >= l * (1.0 - CLOSE_SLACK)) & (c <= h * (1.0 + CLOSE_SLACK)))
    o, h, l, c, v = o[good], h[good], l[good], c[good], v[good]
    if not len(c):
        return None
    c = np.minimum(np.maximum(c, l), h)
    prev = np.minimum(np.maximum(np.concatenate((c[:1], c[:-1])), l), h)     # the previous close, in this bar
    real = np.isfinite(o) & (o >= l) & (o <= h)
    near = np.isfinite(o) & (o >= l * (1.0 - CLOSE_SLACK)) & (o <= h * (1.0 + CLOSE_SLACK))
    buy = np.where(near, np.maximum(o, l), prev)                    # a buy never fills under a reported open
    o = np.where(near, np.minimum(o, h), np.where(o < l, l, prev))  # a sale never fills over a reported open
    keep = ~((o == h) & (h == l) & (l == c) & ~(v > 0)) if placeholders else np.ones(len(c), dtype=bool)
    out = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "buy": buy, "real": real},
                       index=out.index[good])[keep]
    return out if len(out) else None


def _realised(ledger, before: str) -> float:
    """P/L of every exit dated strictly before `before` (a session date)."""
    total = 0.0
    for tr in ledger["trades"]:
        if tr.get("status") in _LIVE:
            total += sum(_exit_pnl(tr, x) for x in tr["exits"] if x["t"][:10] < before)
    return total


def _sample_equity(ledger, day: str) -> None:
    """Re-derive every equity sample (the old dates plus `day`) from the trades, so a late exit dated on or
    before an older sample also lands in it: [date, realised, marked to market]."""
    live = [tr for tr in ledger["trades"] if tr.get("status") in _LIVE]
    dates = sorted({s[0] for s in ledger["equity"]} | {day})
    flows = sorted((x["t"][:10], _exit_pnl(tr, x)) for tr in live for x in tr["exits"])
    marked = [0.0] * len(dates)
    for tr in live:
        lo = bisect.bisect_left(dates, tr["entry_date"])
        hi = bisect.bisect_left(dates, tr["exit_date"]) if tr.get("exit_date") else len(dates)
        mark_days = [m[0] for m in tr.get("marks") or []]
        for k in range(lo, hi):
            marked[k] += _unrealised(tr, dates[k], mark_days)
    acc, i, out = float(ledger["capital"]), 0, []
    for k, d in enumerate(dates):
        while i < len(flows) and flows[i][0] <= d:
            acc += flows[i][1]
            i += 1
        out.append([d, _round(acc, 2), _round(acc + marked[k], 2)])
    ledger["equity"] = out


def _unrealised(tr, d: str, mark_days: list[str]) -> float:
    """What the part of tr still held at the close of d would fetch (that close or the last one before it,
    net of the sell-side cost), minus its entry fill, the holding cost accrued so far and the gain its reinvested
    dividends give up (_forfeit). mark_days are the dates of tr["marks"]."""
    held = tr["qty"] - sum(x["qty"] for x in tr["exits"] if x["t"][:10] <= d)
    if held <= tr["qty"] * 1e-9:
        return 0.0
    k = bisect.bisect_right(mark_days, d)
    px = tr["marks"][k - 1][1] if k else tr["entry"]
    net = px * (1.0 - tr["cost_pct"] / 100.0)
    return held * (net - tr["entry_fill"]) - _hold_cost(tr, d, held) - _forfeit(tr, net, held, d)


def _touch(ledger, stamp: str) -> None:
    """updated_at = the newest data time the ledger reflects (a session date or a 15m bar time)."""
    if stamp > (ledger.get("updated_at") or ""):
        ledger["updated_at"] = stamp


def _sessions_after(a: str, b: str) -> int:
    """Weekdays in (a, b]."""
    return int(np.busday_count(np.datetime64(a, "D") + _ONE_DAY, np.datetime64(b, "D") + _ONE_DAY))


def _tid(p) -> str:
    return f"{p['symbol']}:{p['scan_date']}"


def _day(x) -> str:
    return pd.Timestamp(x).strftime("%Y-%m-%d")


def _ds(ts) -> str:
    return ts.strftime("%Y-%m-%d")


def _iso(ts) -> str:
    return ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc(x) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(x)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    return ts.tz_localize("UTC") if ts.tz is None else ts.tz_convert("UTC")


def _clock(now) -> pd.Timestamp:
    """The run's clock as a UTC Timestamp. A time without a zone raises ValueError: on the owner's PC a local
    clock read as UTC would make bars still forming look final."""
    try:
        ts = pd.Timestamp(now)
    except (TypeError, ValueError):
        ts = None
    if ts is None or pd.isna(ts):
        raise ValueError(f"now must be the run's time, not {now!r}")
    if ts.tz is None:
        raise ValueError(f"now must carry a time zone (UTC), not {now!r}")
    return ts.tz_convert("UTC")


def _finite(x) -> float | None:
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def _int_or_none(x) -> int | None:
    v = _finite(x)
    return int(round(v)) if v is not None else None


def _round(x: float, d: int) -> float:
    return round(float(x), d) + 0.0              # + 0.0 turns -0.0 into 0.0


def _sig(x) -> float | None:
    """Prices keep 6 significant digits (data schema)."""
    v = _finite(x)
    return float(f"{v:.6g}") if v is not None else None
