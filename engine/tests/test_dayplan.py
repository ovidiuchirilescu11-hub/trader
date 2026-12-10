"""Planul zilei (trader.dayplan and the ``dayplan`` job): the rule, the simulation, the stats, the sizing, the plan, the paper
ledger, the Telegram text and the job. Nothing here touches the network, Cloudflare or Telegram: the bars are synthetic and
the job gets a stand-in source, a local store and a fake bot."""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from trader import config, dayplan as dp, jobs, notify
from trader import store as kv
from trader.data import calendar as cal
from trader.data import prices
from trader.store import LocalStore, StoreError

UTC = timezone.utc
EU, US = dp.SESSIONS["eu"], dp.SESSIONS["us"]
DAY = date(2026, 12, 10)                                        # a Thursday
LAST = date(2026, 12, 9)                                        # the last completed day before it
NOW_EU = datetime(2026, 12, 10, 7, 37, tzinfo=UTC)              # 08:37 in Berlin
NOW_US = datetime(2026, 12, 10, 14, 7, tzinfo=UTC)              # 09:07 in New York
OHLC = ["open", "high", "low", "close"]
CEDILLA = "".join(chr(code) for code in (0x15F, 0x163, 0x15E, 0x162))       # the wrong s and t, with a cedilla


# ------------------------------------------------------------------------------------------------------ builders

def stamp(day: date, minute: int, tz: str) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, time(minute // 60, minute % 60)), tz=tz).tz_convert("UTC")


def hourly_frame(day_bars: dict, tz: str) -> pd.DataFrame:
    """{day: [(minute after local midnight, open, high, low, close), ...]} -> hourly frame with a UTC index (bar starts)."""
    rows = [(stamp(day, m, tz), o, h, l, c, 1000.0) for day, bars in day_bars.items() for m, o, h, l, c in bars]
    index = pd.DatetimeIndex([r[0] for r in rows]).as_unit("ns")
    return pd.DataFrame([r[1:] for r in rows], index=index, columns=list(prices.FIELDS))


def day_bars(rows, session: str = "eu") -> dp.DayBars:
    return dp.split_days(hourly_frame({DAY: rows}, dp.SESSIONS[session].tz), dp.SESSIONS[session])[DAY]


def run(setup, rows, cost: float = 0.0, session: str = "eu") -> dp.Outcome:
    return dp.simulate(setup, day_bars(rows, session), dp.SESSIONS[session], cost)


def weekdays_ending(last: date, n: int) -> list[date]:
    days, day = [], last
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return days[::-1]


def world(session: str, last: date, n: int, step: float = 0.15, direction: int = 1, base: float = 100.0,
          wick: float = 0.05) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(daily, hourly) of `n` weekdays ending `last`: every day the price walks `step` per hour in `direction`, from the
    previous day's close, with wicks of `wick`. The daily bars are the hourly ones added up. In the up world every day
    breaks yesterday's high at once and goes on to the target (+2R), in the down world the mirror image."""
    sess = dp.SESSIONS[session]
    start = sess.open.hour * 60 + sess.open.minute
    minutes = [start + 60 * k for k in range(9 if session == "eu" else 7)]
    hourly, daily, price = {}, [], base
    for day in weekdays_ending(last, n):
        bars = []
        for k, m in enumerate(minutes):
            o, c = price + direction * k * step, price + direction * (k + 1) * step
            bars.append((m, o, max(o, c) + wick, min(o, c) - wick, c))
        close = bars[-1][4]
        daily.append((pd.Timestamp(day), price, max(b[2] for b in bars), min(b[3] for b in bars), close, 1e6))
        hourly[day] = bars
        price = close
    frame = pd.DataFrame([r[1:] for r in daily], index=pd.DatetimeIndex([r[0] for r in daily]).as_unit("ns"),
                         columns=list(prices.FIELDS))
    return frame, hourly_frame(hourly, sess.tz)


def rate_frames(last: date) -> dict[str, pd.DataFrame]:
    """EUR pairs for the conversion: 1.25 USD, 0.8 GBP and 160 JPY per EUR."""
    index = pd.DatetimeIndex([pd.Timestamp(d) for d in weekdays_ending(last, 5)]).as_unit("ns")
    return {symbol: pd.DataFrame({c: [rate] * 5 for c in prices.FIELDS}, index=index)
            for symbol, rate in (("EURUSD=X", 1.25), ("EURGBP=X", 0.8), ("EURJPY=X", 160.0))}


def inst(symbol: str, plan: str = "eu", *, ccy: str = "USD", contract: float = 1.0, min_lot: float = 1.0, step: float = 1.0,
         cost: float = 0.0, decimals: int = 2, stock: bool = False, round_clock: bool = False, leverage: float = 1000.0) -> dp.Instr:
    """A test instrument. The leverage is so high that the margin cap (300 EUR) never cuts a volume unless a test asks for it."""
    return dp.Instr(symbol, f"{symbol}.X", plan, contract, ccy, min_lot, step, cost, decimals, stock, round_clock, leverage)


def stats_of_world(hourly, instr, session: str = "eu", today: date = DAY) -> dict:
    sess = dp.SESSIONS[session]
    return dp.history_stats(dp.daily_features(hourly, instr, sess), dp.split_days(hourly, sess), sess, instr, today)


# ---------------------------------------------------------------------------------------------------- the table

def test_the_table_holds_the_instruments_of_the_spec():
    eu, us = {i.symbol: i for i in dp.plan_instruments("eu")}, {i.symbol: i for i in dp.plan_instruments("us")}
    assert len(eu) == 19 and len(us) == 14 and len(dp.INSTRUMENTS) == 33 == len(dp.BY_SYMBOL)
    row = lambda i: (i.xtb, i.contract, i.ccy, i.min_lot, i.step, i.cost_bps)
    assert row(eu["^GDAXI"]) == ("DE40", 25, "EUR", 0.01, 0.01, 2)
    assert row(eu["^STOXX50E"]) == ("EU50", 10, "EUR", 0.01, 0.01, 3)
    assert row(eu["^FTSE"]) == ("UK100", 10, "GBP", 0.01, 0.01, 3)
    for pair in ("EURUSD", "GBPUSD", "AUDUSD"):
        assert row(eu[f"{pair}=X"]) == (pair, 100000, "USD", 0.01, 0.01, 1.5)
    assert row(eu["USDJPY=X"]) == ("USDJPY", 100000, "JPY", 0.01, 0.01, 1.5)
    assert row(eu["BTC-USD"]) == ("BITCOIN", 1, "USD", 0.01, 0.01, 25)
    assert row(eu["ETH-USD"]) == ("ETHEREUM", 1, "USD", 0.01, 0.01, 30)
    assert row(us["^GSPC"]) == ("US500", 50, "USD", 0.01, 0.01, 2) and row(us["^NDX"]) == ("US100", 20, "USD", 0.01, 0.01, 2)
    stocks = [i for i in dp.INSTRUMENTS if i.stock]
    assert {i.symbol for i in stocks if i.plan == "eu"} == {"SAP.DE", "SIE.DE", "ALV.DE", "DTE.DE", "AIR.PA", "MC.PA",
                                                           "TTE.PA", "ASML.AS", "SAN.MC", "ENEL.MI"}
    assert {i.symbol for i in stocks if i.plan == "us"} == {"AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD",
                                                           "NFLX", "AVGO", "JPM", "PLTR"}
    assert all((i.contract, i.min_lot, i.step) == (1, 1, 1) for i in stocks)
    assert {i.cost_bps for i in stocks if i.plan == "eu"} == {15} and {i.cost_bps for i in stocks if i.plan == "us"} == {10}
    assert len({i.xtb for i in dp.INSTRUMENTS}) == len(dp.INSTRUMENTS)
    # ESMA retail leverage: forex majors 30:1, indices 20:1, stocks 5:1, crypto 2:1
    assert {i.leverage for i in dp.INSTRUMENTS if i.symbol.endswith("=X")} == {30}
    assert {i.leverage for i in dp.INSTRUMENTS if i.symbol.startswith("^")} == {20}
    assert {i.leverage for i in stocks} == {5} and {i.leverage for i in dp.INSTRUMENTS if i.symbol.endswith("-USD")} == {2}
    assert {i.symbol for i in dp.INSTRUMENTS if i.round_clock} == {"EURUSD=X", "GBPUSD=X", "AUDUSD=X", "USDJPY=X", "BTC-USD", "ETH-USD"}


def test_spot_gold_is_left_out_and_the_futures_are_never_used():
    names = {i.symbol for i in dp.INSTRUMENTS} | {i.xtb for i in dp.INSTRUMENTS}
    assert "GC=F" not in names and "GOLD" not in names and not any("XAU" in n for n in names)


def test_every_quote_currency_has_a_rate_and_every_plan_reads_the_rates():
    assert {i.ccy for i in dp.INSTRUMENTS} <= {"EUR", *dp.RATE_SYMBOLS}
    for session in dp.PLAN_ORDER:
        assert set(dp.RATE_SYMBOLS.values()) <= set(dp.plan_symbols(session))


# -------------------------------------------------------------------------------------------------- the sessions

@pytest.mark.parametrize("moment, expected", [
    (datetime(2026, 12, 10, 10, 59, tzinfo=UTC), "eu"),         # 11:59 in Berlin (CET)
    (datetime(2026, 12, 10, 11, 0, tzinfo=UTC), "us"),          # 12:00
    (datetime(2027, 6, 7, 9, 59, tzinfo=UTC), "eu"),            # 11:59 (CEST)
    (datetime(2027, 6, 7, 10, 0, tzinfo=UTC), "us"),
    (NOW_EU, "eu"), (NOW_US, "us"),                             # the two times the Worker starts the job
    (datetime(2026, 12, 10, 22, 30, tzinfo=UTC), "us"),         # 23:30 in Berlin
    (datetime(2026, 12, 10, 23, 30, tzinfo=UTC), "eu"),         # 00:30 on the next day
])
def test_the_default_session_is_eu_before_noon_in_berlin_else_us(moment, expected):
    assert dp.default_session(moment) == expected


@pytest.mark.parametrize("session, now, until, close", [
    ("eu", NOW_EU, "2026-12-10T12:00:00Z", "2026-12-10T16:15:00Z"),
    ("eu", datetime(2027, 6, 7, 6, 37, tzinfo=UTC), "2027-06-07T11:00:00Z", "2027-06-07T15:15:00Z"),
    ("us", NOW_US, "2026-12-10T17:00:00Z", "2026-12-10T20:45:00Z"),
    ("us", datetime(2027, 6, 7, 13, 7, tzinfo=UTC), "2027-06-07T16:00:00Z", "2027-06-07T19:45:00Z"),
])
def test_the_plan_times_are_utc_and_follow_daylight_saving(session, now, until, close):
    plan = dp.make_plan(session, now, daily={}, hourly={}, instruments=[])
    assert (plan["entries_until"], plan["close_by"]) == (until, close)
    assert plan["made_at"] == now.strftime("%Y-%m-%dT%H:%M:%SZ") and plan["date"] == now.date().isoformat()


def test_the_bars_are_cut_to_the_session_window_in_local_time_winter_and_summer():
    for day, shift in ((DAY, 1), (date(2027, 6, 10), 2)):                       # Berlin: CET, CEST
        frame = hourly_frame({day: [(m, 1, 1, 1, 1) for m in range(8 * 60, 19 * 60 + 1, 60)]}, EU.tz)
        bars = dp.split_days(frame, EU)[day]
        assert list(bars.minute) == list(range(9 * 60, 17 * 60 + 1, 60))        # 09:00 ... 17:00; 17:15 is the exit
        assert pd.Timestamp(int(bars.ts[0]), tz="UTC").hour == 9 - shift
    for day, hour in ((DAY, 14), (date(2027, 6, 10), 13)):                      # New York: EST, EDT; stock bars start at :30
        frame = hourly_frame({day: [(m, 1, 1, 1, 1) for m in range(9 * 60 + 30, 16 * 60 + 31, 60)]}, US.tz)
        bars = dp.split_days(frame, US)[day]
        assert list(bars.minute) == list(range(9 * 60 + 30, 15 * 60 + 31, 60))
        assert pd.Timestamp(int(bars.ts[0]), tz="UTC").strftime("%H:%M") == f"{hour}:30"


def test_the_price_at_the_open_is_known_only_where_a_bar_started_just_before_it():
    around_the_clock = hourly_frame({DAY: [(m, 1, 1, 1, c) for m, c in ((6 * 60, 7.0), (7 * 60, 8.0), (8 * 60, 9.0), (9 * 60, 5.0))]}, EU.tz)
    assert dp.split_days(around_the_clock, EU)[DAY].before == 9.0              # the 08:00 bar's close: the price at 09:00
    in_session = hourly_frame({LAST: [(17 * 60, 1, 1, 1, 7.0)], DAY: [(9 * 60, 1, 1, 1, 5.0)]}, EU.tz)
    assert dp.split_days(in_session, EU)[DAY].before is None                   # yesterday's close says nothing about the gap


# ----------------------------------------------------------------------------------------------------- the rule

def test_the_levels_are_the_high_or_low_of_yesterday_plus_a_buffer_of_the_atr():
    long = dp.make_setup("buy", high=110.0, low=100.0, atr=2.0)
    assert (long.entry, long.stop, long.target) == pytest.approx((110.1, 109.4, 111.5))
    short = dp.make_setup("sell", high=110.0, low=100.0, atr=2.0)
    assert (short.entry, short.stop, short.target) == pytest.approx((99.9, 100.6, 98.5))
    for setup in (long, short):                                                # the reward is twice the risk, both ways
        assert abs(setup.target - setup.entry) == pytest.approx(2 * abs(setup.entry - setup.stop))


def test_the_trend_filter_allows_one_direction_or_none():
    assert dp.trend(101, 100) == "buy" and dp.trend(99, 100) == "sell"
    assert dp.trend(100, 100) is None and dp.trend(float("nan"), 100) is None and dp.trend(100, float("nan")) is None


def test_atr_and_sma_are_the_ones_of_the_indicator_module():
    daily, hourly = world("eu", LAST, 80)
    feat = dp.daily_features(hourly, inst("UP"), EU)
    from trader.analysis import indicators
    assert feat.atr == pytest.approx(indicators.atr(daily, 14).to_numpy()) and feat.sma[-1] == pytest.approx(daily["close"].tail(20).mean())
    assert feat.atr[-1] == pytest.approx(1.45)                                  # every day of the world has the range 1.35 + 2 wicks


# ----------------------------------------------------------------------------------------------- the simulation

LONG = dp.Setup("buy", 100.0, 99.0, 102.0)
SHORT = dp.Setup("sell", 100.0, 101.0, 98.0)


def test_a_gap_through_the_entry_fills_at_the_open_and_costs_r():
    out = run(LONG, [(540, 101.0, 101.5, 100.8, 101.2), (600, 101.2, 102.5, 101.0, 102.2)])
    assert (out.status, out.fill, out.exit) == ("TP", 101.0, 102.0) and out.r == pytest.approx(1.0)    # not +2: it began at 101


def test_a_fill_at_the_entry_when_the_bar_opens_below_it():
    out = run(LONG, [(540, 99.8, 100.4, 99.6, 100.2), (600, 100.2, 102.4, 100.0, 102.0)])
    assert out.fill == 100.0 and out.status == "TP" and out.r == pytest.approx(2.0)


def test_a_fill_bar_that_touches_the_stop_is_a_loss_even_if_it_reaches_the_target_too():
    out = run(LONG, [(540, 99.8, 102.5, 98.5, 101.0)])
    assert (out.status, out.fill, out.exit) == ("SL", 100.0, 99.0) and out.r == pytest.approx(-1.0)


def test_a_fill_bar_that_reaches_the_target_without_the_stop_is_a_win():
    out = run(LONG, [(540, 99.8, 102.5, 99.5, 102.2)])
    assert (out.status, out.exit) == ("TP", 102.0) and out.r == pytest.approx(2.0)


def test_a_later_bar_that_touches_both_the_stop_and_the_target_counts_as_the_stop():
    out = run(LONG, [(540, 99.9, 100.2, 99.5, 100.1), (600, 100.1, 102.3, 98.9, 101.0)])
    assert (out.status, out.exit) == ("SL", 99.0) and out.r == pytest.approx(-1.0)
    out = run(LONG, [(540, 99.9, 100.2, 99.5, 100.1), (600, 100.1, 102.3, 99.5, 102.0)])           # the stop untouched: a win
    assert (out.status, out.exit) == ("TP", 102.0) and out.r == pytest.approx(2.0)


def test_a_later_bar_that_opens_through_the_stop_is_stopped_at_its_open():
    out = run(LONG, [(540, 100.0, 100.3, 99.6, 100.1), (600, 98.2, 98.5, 97.9, 98.0)])
    assert (out.status, out.exit) == ("SL", 98.2) and out.r == pytest.approx(-1.8)


def test_a_fill_beyond_the_target_gains_nothing_more():
    out = run(LONG, [(540, 103.0, 103.5, 102.8, 103.2)])
    assert (out.status, out.fill, out.exit) == ("TP", 103.0, 103.0) and out.r == pytest.approx(0.0)


def test_with_no_stop_and_no_target_the_trade_closes_at_the_last_bar_that_starts_before_the_exit_time():
    quiet = [(540, 99.9, 100.2, 99.6, 100.1)] + [(m, 100.1, 100.6, 99.6, 100.1) for m in range(600, 1021, 60)]
    quiet[-1] = (1020, 100.1, 100.6, 99.6, 100.5)                               # the 17:00 bar
    out = run(LONG, quiet + [(1035, 100.5, 105.0, 90.0, 95.0)])                 # a 17:15 bar is after the exit time
    assert (out.status, out.exit) == ("închis la final", 100.5) and out.r == pytest.approx(0.5)
    us = [(570, 99.9, 100.2, 99.6, 100.1)] + [(m, 100.1, 100.6, 99.6, 100.1) for m in range(630, 931, 60)]
    us[-1] = (930, 100.1, 100.6, 99.6, 100.4)                                   # the 15:30 bar closes at 16:00; 15:45 is the exit
    out = run(LONG, us + [(945, 100.4, 109.0, 80.0, 90.0)], session="us")
    assert (out.status, out.exit) == ("închis la final", 100.4)


def test_the_entry_window_ends_before_the_bar_that_starts_at_its_end():
    early = [(540, 99.0, 99.9, 98.5, 99.5)]
    assert run(LONG, early + [(780, 99.5, 101.0, 99.4, 100.5)]).status == "neactivat"       # the 13:00 bar: too late
    out = run(LONG, early + [(720, 99.5, 100.4, 99.4, 100.2)])                              # the 12:00 bar: in time
    assert out.fill == 100.0 and out.status == "închis la final"
    assert run(LONG, [(570, 99.0, 99.9, 98.5, 99.5), (750, 99.5, 101.0, 99.4, 100.5)], session="us").status == "neactivat"
    assert run(LONG, [(570, 99.0, 99.9, 98.5, 99.5), (690, 99.5, 100.4, 99.4, 100.2)], session="us").fill == 100.0
    out = run(LONG, early)
    assert (out.status, out.r, out.fill, out.exit) == ("neactivat", 0.0, None, None)


def test_a_short_is_the_mirror_image():
    out = run(SHORT, [(540, 99.5, 99.8, 97.9, 98.2)])                           # gaps down through 100: filled at the open 99.5
    assert (out.status, out.fill, out.exit) == ("TP", 99.5, 98.0) and out.r == pytest.approx(1.5)
    out = run(SHORT, [(540, 100.2, 100.4, 99.8, 100.0), (600, 100.0, 101.4, 97.5, 98.0)])
    assert (out.status, out.exit) == ("SL", 101.0) and out.r == pytest.approx(-1.0)                  # both: the stop first
    out = run(SHORT, [(540, 100.0, 100.1, 99.7, 99.8), (600, 101.6, 101.9, 101.2, 101.5)])         # opens through the stop
    assert out.exit == 101.6 and out.r == pytest.approx(-1.6)


def test_the_cost_is_taken_off_in_r_of_the_fill_price_and_the_risk():
    rows = [(540, 99.9, 102.5, 99.5, 102.0)]
    assert run(LONG, rows, cost=10).r == pytest.approx(2.0 - 10 / 1e4 * 100.0 / 1.0)                # 0.1R
    half = dp.Setup("buy", 100.0, 99.5, 101.0)
    assert dp.simulate(half, day_bars([(540, 99.9, 101.2, 99.8, 101.0)]), EU, 10).r == pytest.approx(2.0 - 0.2)   # half the risk, twice the R
    out = run(LONG, [(540, 101.0, 101.5, 100.8, 101.2), (600, 101.2, 102.5, 101.0, 102.2)], cost=10)
    assert out.r == pytest.approx(1.0 - 10 / 1e4 * 101.0)                                            # the cost of the filled price
    assert run(LONG, [(540, 99.0, 99.9, 98.5, 99.5)], cost=10).r == 0.0                              # no trade, no cost


def test_the_fill_and_the_end_of_the_trade_are_stamped_for_the_daily_rule():
    out = run(LONG, [(540, 99.9, 100.2, 99.5, 100.1), (600, 100.1, 102.3, 99.5, 102.0)])
    assert pd.Timestamp(out.fill_ns, tz="UTC").strftime("%H:%M") == "08:00"                          # 09:00 in Berlin, a bar start
    assert pd.Timestamp(out.done_ns, tz="UTC").strftime("%H:%M") == "10:00"                          # the exit bar (10:00) ends at 11:00
    late = [(540, 99.9, 100.2, 99.6, 100.1)] + [(m, 100.1, 100.6, 99.6, 100.1) for m in range(600, 1021, 60)]
    assert pd.Timestamp(run(LONG, late).done_ns, tz="UTC").strftime("%H:%M") == "16:15"              # the last bar is cut at the exit time


# ------------------------------------------------------------------------------------------------------ the stats

def test_the_stats_are_the_trades_in_r():
    got = dp.stats_of([1.0, -1.0, 2.0, -1.0, -1.0, 0.5])
    assert got["n"] == 6 and got["win"] == 0.5 and got["avg_r"] == pytest.approx(0.5 / 6) and got["total_r"] == pytest.approx(0.5)
    assert got["pf"] == pytest.approx(3.5 / 3) and got["streak"] == 2
    assert dp.stats_of([1.0, 2.0])["pf"] is None and dp.stats_of([1.0, 2.0])["streak"] == 0         # no loss: no profit factor
    assert dp.stats_of([]) is None


def test_the_stats_carry_the_average_r_of_the_two_chronological_halves():
    assert dp.stats_of([1.0, 3.0, -1.0, -3.0])["halves"] == [2.0, -2.0]               # time order: the first two, then the last two
    assert dp.stats_of([1.0, 2.0, 6.0])["halves"] == [1.0, 4.0]                      # the odd one out goes to the second half
    assert dp.stats_of([2.5])["halves"] == [None, 2.5]                               # one trade has no first half


@pytest.mark.parametrize("n, avg, ok", [(30, 0.10, True), (30, 0.0999, False), (29, 0.5, False), (60, 0.35, True), (60, -0.2, False)])
def test_a_setup_is_eligible_with_30_trades_and_plus_0_10_r_after_costs(n, avg, ok):
    assert dp.is_eligible({"n": n, "avg_r": avg, "halves": [avg, avg]}) is ok
    assert dp.is_eligible(None) is False


@pytest.mark.parametrize("halves, ok", [([0.5, 0.2], True), ([0.9, 0.0], False), ([0.9, -0.1], False), ([-0.1, 0.9], False),
                                        ([None, 0.9], False), (None, False), ([0.5], False)])
def test_a_setup_must_earn_in_both_halves_of_its_trades(halves, ok):
    stats = {"n": 60, "avg_r": 0.35}                                                  # n and the average pass; the halves decide
    assert dp.is_eligible({**stats, "halves": halves} if halves is not None else stats) is ok


def test_an_edge_that_lives_in_one_half_of_the_history_is_no_edge_and_the_item_says_why(monkeypatch):
    results = [3.0] * 30 + [-0.2] * 30                                                # +1.4 R on average, but the second half loses
    found = dp.stats_of(results)
    assert found["avg_r"] > dp.MIN_AVG_R and found["halves"] == [3.0, -0.2] and dp.is_eligible(found) is False
    instruments, daily, hourly = full_world()
    real = dp.stats_of
    monkeypatch.setattr(dp, "stats_of", lambda r: None if not r else {**real(r), "halves": [real(r)["avg_r"] * 2, -0.05]})
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)       # every setup earns in one half only
    assert plan["items"] == []
    why = next(s["why"] for s in plan["skipped"] if s["s"] == "UP0")
    assert why.startswith("avantajul pentru cumpărare nu se menține în ambele jumătăți ale istoricului: ")
    assert "−0,05R în a doua (ambele trebuie să fie peste 0)" in why


def test_the_history_stats_of_the_up_world_are_all_wins_of_two_r_in_the_trend_direction_only():
    hourly = world("eu", LAST, 330)[1]
    found = stats_of_world(hourly, inst("UP"))
    assert found["sell"] is None                                               # the trend filter never allows a short here
    assert found["buy"]["n"] > 250 and found["buy"]["win"] == 1.0 and found["buy"]["avg_r"] == pytest.approx(2.0)
    down = stats_of_world(world("eu", LAST, 330, direction=-1)[1], inst("DOWN"))
    assert down["buy"] is None and down["sell"]["avg_r"] == pytest.approx(2.0)


def test_the_history_is_the_last_730_days_on_weekdays_only():
    hourly = world("eu", LAST, 900)[1]
    first = DAY - timedelta(days=dp.HISTORY_DAYS)
    stats = stats_of_world(hourly, inst("UP"))["buy"]
    assert stats["n"] == sum(1 for d in weekdays_ending(LAST, 900) if d >= first)
    assert all(d.weekday() < 5 for d in weekdays_ending(LAST, 10))


def test_a_market_that_is_open_around_the_clock_is_skipped_when_it_is_already_through_the_entry_before_the_open():
    hourly = world("eu", LAST, 120)[1]
    base = stats_of_world(hourly, inst("FX"))["buy"]["n"]
    pre = hourly.index[hourly.index.tz_convert(EU.tz).hour == 9]               # every 09:00 bar gets an 08:00 bar before it ...
    early = hourly.loc[pre].copy()
    early.index = early.index - pd.Timedelta(hours=1)
    for column in OHLC:
        early[column] = 1e6                                                     # ... whose price is far above any entry
    both = pd.concat([hourly, early]).sort_index()
    assert stats_of_world(both, inst("FX"))["buy"] is None and base > 0


def test_a_day_with_only_a_bar_or_two_in_the_window_is_a_gap_in_the_data_and_not_a_trade():
    hourly = world("eu", LAST, 120)[1]
    full = stats_of_world(hourly, inst("UP"))["buy"]["n"]
    keep = hourly.index.tz_convert(EU.tz).hour < 10                              # every day cut down to its first bar
    assert stats_of_world(hourly[keep], inst("UP"))["buy"] is None
    third = hourly.index.tz_convert(EU.tz).hour < 12                             # three bars are a half day: still traded
    assert stats_of_world(hourly[third], inst("UP"))["buy"]["n"] == full


# --------------------------------------------------------------------------------------------- no look-ahead

@pytest.mark.parametrize("stock", [False, True])
def test_nothing_from_the_day_itself_or_later_reaches_its_levels_or_the_stats(stock):
    hourly = world("eu", LAST, 140)[1]
    instr = inst("UP", stock=stock)
    today = weekdays_ending(LAST, 140)[100]
    cut = pd.Timestamp(today)
    local_day = hourly.index.tz_convert(EU.tz).normalize().tz_localize(None)
    before = stats_of_world(hourly, instr, today=today)
    assert before["buy"]["n"] > 30
    garbled = hourly.copy()
    for column in OHLC:                                                         # the day itself and everything after it
        garbled.loc[local_day >= cut, column] = 1e6 if column == "high" else 0.001
    assert stats_of_world(garbled, instr, today=today) == before
    assert stats_of_world(hourly[local_day < cut], instr, today=today) == before   # as if cut off there


def test_the_levels_of_a_day_come_from_the_bar_before_it_even_when_its_own_bar_is_in_the_frame():
    daily, hourly = world("eu", LAST, 100)
    feat = dp.daily_features(hourly, inst("UP"), EU)
    assert dp.bar_before(feat, LAST) == len(daily) - 2                          # the bar of LAST itself is not used for LAST
    assert dp.bar_before(feat, DAY) == len(daily) - 1
    sixty = hourly[hourly.index < stamp(weekdays_ending(LAST, 100)[60], 0, EU.tz)]
    truncated = dp.daily_features(sixty, inst("UP"), EU)                        # features at a bar do not change with later bars
    assert len(truncated.dates) == 60
    for name in ("high", "low", "close", "atr", "sma"):
        assert getattr(feat, name)[59] == pytest.approx(getattr(truncated, name)[59])


def test_a_stale_or_short_history_is_no_basis_for_levels():
    hourly = world("eu", LAST, 100)[1]
    feat = dp.daily_features(hourly, inst("UP"), EU)
    with pytest.raises(dp.Skip, match="vechi"):
        dp.bar_before(feat, LAST + timedelta(days=20))
    thirty = hourly[hourly.index < stamp(weekdays_ending(LAST, 100)[30], 0, EU.tz)]
    with pytest.raises(dp.Skip, match="istoric prea scurt"):
        dp.bar_before(dp.daily_features(thirty, inst("UP"), EU), DAY)
    assert len(dp.daily_features(None, inst("UP"), EU).dates) == 0               # no frame: no bars (and no crash)


# ------------------------------------------------------------------------------------------------ the daily bars

def test_the_daily_bars_are_the_hourly_bars_of_each_local_session_day():
    frame = hourly_frame({
        LAST: [(8 * 60, 9, 99, 1, 9), (9 * 60, 10, 12, 9.5, 11), (10 * 60, 11, 15, 10.5, 14), (17 * 60, 14, 14.5, 12, 13),
               (18 * 60, 13, 80, 0.1, 50)],                                  # 08:00 is before the open, 18:00 after the exit
        DAY: [(9 * 60, 20, 21, 19, 20.5), (10 * 60, 20.5, 22, 20, 21), (11 * 60, 21, 21.5, 20.8, 21.2)],
    }, EU.tz)
    bars = dp.daily_bars(frame, inst("X"), EU)
    assert list(bars.index) == [pd.Timestamp(LAST), pd.Timestamp(DAY)]
    assert list(bars.loc[pd.Timestamp(LAST)]) == [10, 15, 9.5, 13]
    assert list(bars.loc[pd.Timestamp(DAY)]) == [20, 22, 19, 21.2]
    assert list(bars.columns) == OHLC
    assert len(dp.daily_bars(None, inst("X"), EU)) == 0 and len(dp.daily_bars(frame.iloc[:0], inst("X"), EU)) == 0


def test_the_us_day_is_the_new_york_day_and_a_day_with_two_bars_is_a_gap_and_no_bar():
    seven = [(570 + 60 * k, 100 + k, 101 + k, 99 + k, 100.5 + k) for k in range(7)]       # 09:30 ... 15:30
    frame = hourly_frame({LAST: seven + [(20 * 60, 1, 500, 0.5, 2)],                       # 20:00 New York is after the exit
                          DAY: [(570, 1, 2, 0.5, 1.5), (630, 1.5, 2.5, 1, 2)]}, US.tz)
    bars = dp.daily_bars(frame, inst("X", "us"), US)
    assert list(bars.index) == [pd.Timestamp(LAST)]
    assert list(bars.iloc[0]) == [100, 107, 99, 106.5]


def test_forex_and_crypto_use_the_whole_calendar_day_in_berlin_and_the_first_forex_hour_is_no_day():
    sunday, monday = date(2026, 12, 6), date(2026, 12, 7)
    rows = {sunday: [(23 * 60, 1.10, 1.11, 1.09, 1.105)],                        # the forex week opens at 23:00 Berlin time in winter
            monday: [(h * 60, 1.1 + h / 1000, 1.102 + h / 1000, 1.098 + h / 1000, 1.1 + (h + 1) / 1000) for h in range(24)]}
    frame = hourly_frame(rows, EU.tz)
    fx = dp.daily_bars(frame, inst("FX", round_clock=True), EU)
    assert list(fx.index) == [pd.Timestamp(monday)]                              # one bar is not a day
    assert list(fx.iloc[0]) == pytest.approx([1.1, 1.102 + 23 / 1000, 1.098, 1.124])      # 00:00 (23:00 UTC) opens it, 23:00 closes it
    index = dp.daily_bars(frame, inst("IDX"), EU)                                 # an index counts only 09:00 ... 17:00
    assert list(index.index) == [pd.Timestamp(monday)] and list(index.iloc[0]) == pytest.approx([1.109, 1.119, 1.107, 1.118])


def test_the_levels_are_those_of_the_last_complete_hourly_day_whatever_a_stale_daily_frame_says():
    instruments, daily, hourly = full_world()
    base = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    stale = world("eu", LAST - timedelta(days=2), 330, base=50.0)[0]                # a cache a failed refresh left at D-2
    with_stale = dp.make_plan("eu", NOW_EU, daily={**daily, **{i.symbol: stale for i in instruments}}, hourly=hourly,
                              instruments=instruments)
    assert with_stale == base                                                       # the daily frames of the instruments are not read
    up = next(i for i in base["items"] if i["s"] == "UP0")
    day = hourly["UP0"][hourly["UP0"].index >= stamp(LAST, 0, EU.tz)]
    feat = dp.daily_features(hourly["UP0"], instruments[0], EU)
    assert up["entry"] == round(float(day["high"].max()) + 0.05 * float(feat.atr[-1]), 2)


@pytest.mark.parametrize("stock", [False, True])
def test_a_dividend_step_or_a_closing_auction_gap_cannot_put_the_buy_stop_under_yesterdays_real_high(stock):
    instruments, daily, hourly = full_world()
    instruments[0] = inst("UP0", stock=stock)
    drop = hourly["UP0"].index < stamp(weekdays_ending(LAST, 330)[300], 0, EU.tz)       # an ex-dividend step 30 days back: the old
    for column in OHLC:                                                                 # prices are 13% above what the daily bars hold
        hourly["UP0"].loc[drop, column] = hourly["UP0"].loc[drop, column] * 1.13
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    up = next(i for i in plan["items"] if i["s"] == "UP0")
    yesterday = hourly["UP0"][hourly["UP0"].index >= stamp(LAST, 0, EU.tz)]
    assert up["entry"] > float(yesterday["high"].max())


def test_a_symbol_whose_data_refresh_reported_an_error_gets_no_item_even_with_bars_in_the_frame():
    instruments, daily, hourly = full_world()
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments, errors={"UP0": "limită Yahoo"})
    assert next(s["why"] for s in plan["skipped"] if s["s"] == "UP0") == "datele de preț nu s-au putut actualiza (limită Yahoo)"
    assert "UP0" not in {i["s"] for i in plan["items"]}


def test_a_last_complete_day_older_than_a_weekend_and_a_holiday_is_skipped_but_a_holiday_gap_is_planned():
    instruments, daily, hourly = full_world()
    hourly["UP0"] = world("eu", LAST - timedelta(days=8), 330)[1]                    # ends on 1 December
    hourly["UP1"] = world("eu", LAST - timedelta(days=3), 330)[1]                    # ends on 6 December: a weekend and a holiday
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    why = next(s["why"] for s in plan["skipped"] if s["s"] == "UP0")
    assert why == "datele de preț sunt vechi (ultima zi completă: 2026-12-01)"
    assert not any(s["s"] == "UP1" and "vechi" in s["why"] for s in plan["skipped"])
    assert "UP1" in {i["s"] for i in plan["items"]}


# ------------------------------------------------------------------------------------------------------ sizing

def test_the_volume_is_the_risk_over_the_loss_per_lot_floored_to_the_lot_step():
    eurusd = dp.BY_SYMBOL["EURUSD=X"]
    volume, min_risk = dp.size(eurusd, 0.0024, 1 / 1.08)                        # 0.0024 x 100,000 USD = 240 USD = 222.2 EUR a lot
    assert volume == 0.04 and min_risk == pytest.approx(0.01 * 222.22, rel=1e-3)
    usdjpy = dp.BY_SYMBOL["USDJPY=X"]
    assert dp.size(usdjpy, 0.30, 1 / 160)[0] == 0.05                           # 0.30 x 100,000 JPY = 30,000 JPY = 187.5 EUR a lot
    stock = inst("S", stock=True)
    assert dp.size(stock, 0.5075, 0.8)[0] == 24 and dp.size(stock, 3.0, 1.0)[0] == 3.0       # whole shares only


def test_a_loss_per_lot_that_divides_the_risk_exactly_does_not_lose_a_step_to_float_noise():
    instr = inst("X", contract=100.0, min_lot=0.01, step=0.01)
    assert 10 / (1000 / 7) / 0.01 < 7                                           # the plain float division is one step short
    assert dp.size(instr, 1000 / 7 / 100, 1.0)[0] == 0.07


def test_under_the_minimum_lot_there_is_no_volume_and_the_minimum_risk_is_told():
    de40 = dp.BY_SYMBOL["^GDAXI"]
    volume, min_risk = dp.size(de40, 87.5, 1.0)                                 # 87.5 points x 25 EUR x 0.01 lot = 21.9 EUR
    assert volume is None and min_risk == pytest.approx(21.875)
    assert dp.size(de40, 0.0, 1.0)[0] is None                                   # no distance, no volume (and no crash)


def test_the_margin_is_entry_times_contract_times_volume_times_the_eur_rate_over_the_leverage():
    eurusd = dp.BY_SYMBOL["EURUSD=X"]
    assert dp.margin_eur(eurusd, 1.0612, 0.04, 1 / 1.08) == pytest.approx(1.0612 * 100000 * 0.04 / 1.08 / 30)       # 131 EUR at 30:1
    assert dp.fit_margin(eurusd, 1.0612, 0.04, 1 / 1.08) == 0.04                        # under the cap: untouched
    sap = dp.BY_SYMBOL["SAP.DE"]                                                        # a stock: 5:1, whole shares
    assert dp.fit_margin(sap, 187.5, 24, 1.0) == 8                                      # 8 x 187.5 / 5 = 300 EUR exactly: allowed
    assert dp.fit_margin(sap, 187.5, 6, 1.0) == 6 and dp.fit_margin(sap, 2000.0, 24, 1.0) is None     # one share needs 400 EUR
    de40 = dp.BY_SYMBOL["^GDAXI"]
    assert dp.margin_eur(de40, 24350.0, 0.01, 1.0) == pytest.approx(304.375) and dp.fit_margin(de40, 24350.0, 0.01, 1.0) is None
    btc = dp.BY_SYMBOL["BTC-USD"]                                                       # crypto: 2:1
    assert dp.margin_eur(btc, 98000.0, 0.01, 0.9) == pytest.approx(441.0)
    assert dp.fit_margin(btc, 50000.0, 0.05, 0.9) == 0.01                               # 0.01 lot = 225 EUR, 0.02 would be 450


# ---------------------------------------------------------------------------------------------------- the plan

def full_world(session: str = "eu", last: date = LAST):
    """Five instruments of the plan with hourly bars: three up (with growing costs: lower and lower average R), one down,
    one flat. `daily` holds only the EUR rates: the plan reads no other daily bars."""
    ups = [(f"UP{i}", inst(f"UP{i}", session, cost=c)) for i, c in enumerate((0.0, 5.0, 10.0, 15.0))]
    down, flat = inst("DOWN", session), inst("FLAT", session)
    hourly = {name: world(session, last, 330)[1] for name, _ in ups}
    hourly["DOWN"] = world(session, last, 330, direction=-1, base=500.0)[1]
    hourly["FLAT"] = world(session, last, 330, step=0.0)[1]
    return [i for _, i in ups] + [down, flat], rate_frames(last), hourly


def test_the_plan_keeps_the_top_two_by_average_r_and_says_why_the_others_are_out():
    instruments, daily, hourly = full_world()
    notes: dict = {}
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments, notes=notes)
    assert dp.TOP_N == 2
    assert set(plan) == {"date", "session", "made_at", "entries_until", "close_by", "items", "skipped", "paper"}
    assert [i["s"] for i in plan["items"]] == ["DOWN", "UP0"]                   # DOWN and UP0 tie at +2R: by name; the costs rank the rest
    averages = [i["stats"]["avg_r"] for i in plan["items"]]
    assert averages == sorted(averages, reverse=True) and averages[0] == averages[1]
    reasons = {s["s"]: s["why"] for s in plan["skipped"]}
    assert set(reasons) == {"UP1", "UP2", "UP3", "FLAT"} and "tendință" in reasons["FLAT"]
    assert all(reasons[name] == "mai puțin avantajos decât primele 2 (cel mult 2 setup-uri pe sesiune)" for name in ("UP1", "UP2", "UP3"))
    assert notes["candidates"] == 5 and notes["analysed"] == 6 and "UP0 buy" in notes["eligible"] and "DOWN sell" in notes["eligible"]
    assert json.loads(json.dumps(plan)) == plan                                 # plain JSON: no numpy values


def test_an_item_has_the_levels_the_order_the_volume_the_risk_and_the_history():
    instruments, daily, hourly = full_world()
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    up = next(i for i in plan["items"] if i["s"] == "UP0")
    last_close = float(hourly["UP0"]["close"].iloc[-1])
    assert set(up) == {"s", "xtb", "dir", "order", "entry", "stop", "target", "volume", "risk_eur", "gain_eur", "margin_eur", "stats"}
    assert (up["xtb"], up["dir"], up["order"]) == ("UP0.X", "buy", "Buy Stop")
    assert up["entry"] == pytest.approx(last_close + 0.05 + 0.05 * 1.45, abs=0.006)           # high(D-1) + 0.05 ATR
    assert up["stop"] == pytest.approx(up["entry"] - 0.35 * 1.45, abs=0.011)                  # each level is rounded to the cent
    assert up["target"] - up["entry"] == pytest.approx(2 * 0.35 * 1.45, abs=0.011)             # twice the risk above the entry
    assert all(round(up[k], 2) == up[k] for k in ("entry", "stop", "target"))               # the instrument's two decimals
    distance = up["entry"] - up["stop"]                                                    # EUR per USD: 1 / 1.25
    assert up["volume"] == math.floor(10 / (distance * 0.8)) and up["risk_eur"] == pytest.approx(up["volume"] * distance * 0.8, abs=0.01)
    assert up["risk_eur"] <= 10 and up["gain_eur"] == pytest.approx(2 * up["risk_eur"], rel=0.05)
    assert set(up["stats"]) == {"n", "win", "avg_r", "pf", "halves"} and up["stats"]["n"] > 250 and up["stats"]["win"] == 1.0
    assert up["stats"]["pf"] is None and up["stats"]["avg_r"] > 1.0
    assert len(up["stats"]["halves"]) == 2 and all(h > 1.0 for h in up["stats"]["halves"])
    assert up["margin_eur"] == pytest.approx(up["entry"] * up["volume"] * 0.8 / 1000, abs=0.01)           # entry x volume x EUR per USD / leverage
    down = next(i for i in plan["items"] if i["s"] == "DOWN")
    assert (down["dir"], down["order"]) == ("sell", "Sell Stop") and down["entry"] > down["target"] and down["stop"] > down["entry"]


def test_the_us_plan_reads_the_new_york_day():
    instruments, daily, hourly = full_world("us")
    plan = dp.make_plan("us", NOW_US, daily=daily, hourly=hourly, instruments=instruments)
    assert plan["session"] == "us" and plan["date"] == "2026-12-10" and plan["items"]


def test_a_symbol_without_data_is_a_skipped_line_with_its_reason_and_never_fails_the_plan():
    instruments, daily, hourly = full_world()
    del hourly["UP0"], hourly["DOWN"]
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments, errors={"UP0": "eroare rețea"})
    reasons = {s["s"]: s["why"] for s in plan["skipped"]}
    assert reasons["UP0"] == "fără date de preț (eroare rețea)" and reasons["DOWN"] == "fără date de preț"
    assert {i["s"] for i in plan["items"]} == {"UP1", "UP2"} and reasons["UP3"].startswith("mai puțin avantajos")


def test_an_instrument_that_breaks_the_calculation_is_skipped_and_the_others_stay(monkeypatch):
    instruments, daily, hourly = full_world()
    hourly["UP0"] = hourly["UP0"].drop(columns=["close"])                       # unusable data
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    assert any(s["s"] == "UP0" and s["why"].startswith("eroare la calcul") for s in plan["skipped"]) and plan["items"]


def test_what_the_price_has_already_gone_through_is_skipped():
    instruments, daily, hourly = full_world()
    up = hourly["UP0"]
    now_bar = hourly_frame({DAY: [(9 * 60, 700.0, 701.0, 699.0, 700.5)]}, EU.tz)       # today's first bar: far above the entry
    hourly["UP0"] = pd.concat([up, now_bar])
    plan = dp.make_plan("eu", NOW_EU + timedelta(hours=1), daily=daily, hourly=hourly, instruments=instruments)
    why = next(s["why"] for s in plan["skipped"] if s["s"] == "UP0")
    assert why.startswith("prețul (700,50) a trecut deja de nivelul de intrare") and "UP0" not in {i["s"] for i in plan["items"]}


def test_stocks_with_earnings_today_or_the_evening_before_are_skipped_after_everything_else():
    instruments, daily, hourly = full_world()
    instruments[1] = inst("UP1", cost=5.0, stock=True)
    asked = []

    def earnings(instr):
        asked.append(instr.symbol)
        return "rezultate financiare azi"

    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments, earnings=earnings)
    assert asked == ["UP1"]                                                    # only a stock that got through the rest is asked
    assert next(s["why"] for s in plan["skipped"] if s["s"] == "UP1") == "rezultate financiare azi"
    assert "UP1" not in {i["s"] for i in plan["items"]}


def test_the_minimum_lot_that_risks_more_than_the_budget_is_skipped_with_the_minimum_risk():
    instruments, daily, hourly = full_world()
    base = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    up = next(i for i in base["items"] if i["s"] == "UP0")
    minimum = 0.01 * (up["entry"] - up["stop"]) * 100000.0 * 0.8                # the loss at the stop of the smallest lot, in EUR
    instruments[0] = inst("UP0", contract=100000.0, min_lot=0.01, step=0.01)
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    why = next(s["why"] for s in plan["skipped"] if s["s"] == "UP0")
    assert minimum > 10 and why == f"volumul minim (0,01 loturi) ar risca ≈ {round(minimum)} € la stop, peste cei 10 € pe tranzacție"
    assert "UP0" not in {i["s"] for i in plan["items"]}
    instruments[0] = inst("UP0", contract=1000.0, min_lot=0.01, step=0.01)    # 0.01 lot would risk 4 EUR: affordable, so 0.02 lots
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    assert next(i for i in plan["items"] if i["s"] == "UP0")["volume"] == 0.02


def test_a_volume_that_would_need_over_300_eur_of_margin_is_cut_and_one_that_cannot_be_cut_enough_is_skipped():
    instruments, daily, hourly = full_world()
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    free = next(i for i in plan["items"] if i["s"] == "UP0")
    assert free["margin_eur"] < 20 and free["volume"] == 25                               # at 1000:1 the margin is no issue
    instruments[0] = inst("UP0", leverage=5.0)                                            # entry ~545 USD: 25 shares would hold ~1,090 EUR
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    cut = next(i for i in plan["items"] if i["s"] == "UP0")
    assert cut["volume"] == math.floor(300 * 5 / (cut["entry"] * 0.8)) < 25
    assert cut["margin_eur"] == pytest.approx(cut["entry"] * cut["volume"] * 0.8 / 5, abs=0.01) and cut["margin_eur"] <= 300
    assert cut["risk_eur"] == pytest.approx(cut["volume"] * (cut["entry"] - cut["stop"]) * 0.8, abs=0.01) and cut["risk_eur"] < 10
    assert cut["gain_eur"] == pytest.approx(2 * cut["risk_eur"], rel=0.05)                # risk and gain follow the smaller volume
    instruments[0] = inst("UP0", leverage=0.2)                                            # one share alone needs ~2,180 EUR
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    assert next(s["why"] for s in plan["skipped"] if s["s"] == "UP0") == "marja ar depăși 300 €"
    assert "UP0" not in {i["s"] for i in plan["items"]}


def test_a_currency_without_a_rate_cannot_be_sized():
    instruments, daily, hourly = full_world()
    del daily["EURUSD=X"]
    plan = dp.make_plan("eu", NOW_EU, daily=daily, hourly=hourly, instruments=instruments)
    assert not plan["items"] and all("EUR" in s["why"] for s in plan["skipped"] if s["s"].startswith(("UP", "DOWN")))


def test_the_plan_is_made_without_a_weekday_check_or_a_clock_in_the_instruments():
    with pytest.raises(ValueError):
        dp.make_plan("eu", datetime(2026, 12, 10, 7, 37), daily={}, hourly={}, instruments=[])


# ----------------------------------------------------------------------------------------------- the ledger

def plan_doc(session: str = "eu", day: str = "2026-12-09", items=None) -> dict:
    sess, when = dp.SESSIONS[session], date.fromisoformat(day)
    return {"date": day, "session": session, "made_at": f"{day}T07:00:00Z", "paper": None, "skipped": [],
            "entries_until": dp._iso(dp._utc_at(when, sess, sess.entries_until)),
            "close_by": dp._iso(dp._utc_at(when, sess, sess.exit)), "items": items or []}


def item(symbol: str = "EURUSD=X", direction: str = "buy", entry=1.0612, stop=1.0588, target=1.0660, volume=0.04, risk=9.8,
         margin=131.2) -> dict:
    return {"s": symbol, "xtb": dp.BY_SYMBOL[symbol].xtb, "dir": direction, "order": dp.ORDER[direction], "entry": entry,
            "stop": stop, "target": target, "volume": volume, "risk_eur": risk, "gain_eur": 2 * risk, "margin_eur": margin,
            "stats": {"n": 64, "win": 0.41, "avg_r": 0.18, "pf": 1.4, "halves": [0.2, 0.16]}}


def test_a_stored_plan_is_evaluated_75_minutes_after_its_exit_time_and_only_once():
    plan = plan_doc(items=[item(), item("GBPUSD=X")])                                  # exits at 16:15 UTC (17:15 in Berlin)
    entries = dp.entries_of(plan)
    assert [e["item"]["s"] for e in entries] == ["EURUSD=X", "GBPUSD=X"]
    assert set(entries[0]) == {"date", "session", "close_by", "item"} and entries[0]["close_by"] == plan["close_by"]
    assert entries[0]["item"] == plan["items"][0] and entries[0]["date"] == "2026-12-09" and entries[0]["session"] == "eu"
    assert dp.EVAL_DELAY == timedelta(minutes=75)
    assert dp.due_entries(entries, [], datetime(2026, 12, 9, 17, 29, tzinfo=UTC)) == []        # the last bar may not be complete yet
    assert dp.due_entries(entries, [], datetime(2026, 12, 9, 16, 15, tzinfo=UTC)) == []        # the exit time itself is too early
    assert len(dp.due_entries(entries, [], datetime(2026, 12, 9, 17, 30, tzinfo=UTC))) == 2
    done = [{"date": "2026-12-09", "session": "eu", "s": "EURUSD=X"}, {"date": "2026-12-09", "session": "us", "s": "GBPUSD=X"}]
    assert [e["item"]["s"] for e in dp.due_entries(entries, done, NOW_EU)] == ["GBPUSD=X"]       # only an eu/eu row counts
    assert dp.entries_of({"date": "2026-12-09"}) == [] and dp.entries_of(plan_doc(items=[])) == []
    for bad in ({**plan, "close_by": "later"}, {**plan, "session": "asia"}, {**plan, "date": "yesterday"}, {**plan, "items": "x"}):
        assert dp.entries_of(bad) == []
    assert dp.entries_of({**plan, "items": [None, {"s": 5}, plan["items"][0]]}) == entries[:1]


def test_entries_are_merged_by_ledger_key_oldest_first_and_junk_is_dropped():
    old = dp.entries_of(plan_doc("us", "2026-12-08", [item("GBPUSD=X")]))
    new = dp.entries_of(plan_doc("eu", "2026-12-09", [item(), item("GBPUSD=X")]))
    twin = [{**new[0], "item": {**new[0]["item"], "entry": 9.9}}]                        # the same key: the first wins
    merged = dp.merge_entries(new, twin, old, [None, {}, {"date": "2026-12-09"}])
    assert [(e["date"], e["session"], e["item"]["s"]) for e in merged] == [
        ("2026-12-08", "us", "GBPUSD=X"), ("2026-12-09", "eu", "EURUSD=X"), ("2026-12-09", "eu", "GBPUSD=X")]
    assert merged[1]["item"]["entry"] == 1.0612


def test_an_item_that_cannot_be_simulated_is_left_waiting_and_does_not_stop_the_others(caplog):
    plan = plan_doc(items=[{"s": "EURUSD=X", "dir": "buy"}, item("GBPUSD=X", "sell", 1.2500, 1.2530, 1.2440)])    # the first has no levels
    day = date(2026, 12, 9)
    frame = hourly_frame({day: [(540, 1.2520, 1.2525, 1.2490, 1.2500), (600, 1.2500, 1.2540, 1.2480, 1.2490)]}, EU.tz)
    rows = dp.evaluate(plan, plan["items"], {"EURUSD=X": frame, "GBPUSD=X": frame})
    assert [r["s"] for r in rows] == ["GBPUSD=X"] and "EURUSD=X cannot be evaluated" in caplog.text


def test_an_item_without_bars_gets_a_final_row_with_no_euro_only_after_five_days():
    entries = dp.entries_of(plan_doc(items=[item()]))                                      # exits 2026-12-09 16:15 UTC
    assert dp.no_data_rows(entries, datetime(2026, 12, 14, 16, 14, tzinfo=UTC)) == []
    [row] = dp.no_data_rows(entries, datetime(2026, 12, 14, 16, 15, tzinfo=UTC))
    assert (row["status"], row["r"], row["eur"], row["fill_at"], row["s"], row["date"]) == ("fără date", 0.0, 0.0, None, "EURUSD=X", "2026-12-09")
    assert dp.NO_DATA == "fără date" and dp.NO_DATA not in dp.TRADED


def test_the_ledger_rows_are_the_same_simulation_on_the_real_bars_of_the_plans_day():
    plan = plan_doc(items=[item(), item("GBPUSD=X", "sell", 1.2500, 1.2530, 1.2440), item("AUDUSD=X")])
    day = date(2026, 12, 9)
    frames = {"EURUSD=X": hourly_frame({day: [(540, 1.0600, 1.0615, 1.0598, 1.0610), (600, 1.0610, 1.0665, 1.0605, 1.0660)]}, EU.tz),
              "GBPUSD=X": hourly_frame({day: [(540, 1.2520, 1.2525, 1.2490, 1.2500), (600, 1.2500, 1.2540, 1.2480, 1.2490)]}, EU.tz)}
    rows = dp.evaluate(plan, plan["items"], frames)
    assert [r["s"] for r in rows] == ["EURUSD=X", "GBPUSD=X"]                                              # no bars for AUDUSD: pending
    eur, gbp = rows
    assert (eur["status"], eur["fill"], eur["exit"]) == ("TP", 1.0612, 1.066)
    assert eur["r"] == pytest.approx(2.0 - 1.5e-4 * 1.0612 / 0.0024, abs=1e-3) and eur["eur"] == pytest.approx(eur["r"] * 9.8, abs=0.01)
    assert (gbp["status"], gbp["exit"]) == ("SL", 1.2530) and gbp["r"] < -1.0                              # the stop, and the cost on top
    assert eur["fill_at"] == "2026-12-09T08:00:00Z" and eur["done_at"] == "2026-12-09T10:00:00Z"
    assert {"date", "session", "s", "xtb", "dir", "entry", "stop", "target", "volume", "risk_eur", "status", "r", "eur"} <= set(eur)


def test_an_order_that_never_triggered_is_neactivat_with_zero_eur_and_a_holiday_is_the_same():
    plan = plan_doc(items=[item()])
    quiet = {"EURUSD=X": hourly_frame({date(2026, 12, 9): [(540, 1.0560, 1.0580, 1.0550, 1.0570)]}, EU.tz)}
    [row] = dp.evaluate(plan, plan["items"], quiet)
    assert (row["status"], row["r"], row["eur"], row["fill_at"]) == ("neactivat", 0.0, 0.0, None)
    holiday = {"EURUSD=X": hourly_frame({date(2026, 12, 8): [(540, 1, 1, 1, 1)], date(2026, 12, 10): [(540, 1, 1, 1, 1)]}, EU.tz)}
    assert dp.evaluate(plan, plan["items"], holiday)[0]["status"] == "neactivat"                           # bars on both sides, none that day
    stale = {"EURUSD=X": hourly_frame({date(2026, 12, 8): [(540, 1, 1, 1, 1)]}, EU.tz)}
    assert dp.evaluate(plan, plan["items"], stale) == []                                                   # not there yet: try again later


def row_of(session, s, status, eur, fill_at, done_at, day="2026-12-09") -> dict:
    return {"date": day, "session": session, "s": s, "status": status, "r": eur / 10, "eur": eur, "fill_at": fill_at, "done_at": done_at}


def test_after_two_losses_every_later_fill_of_the_day_is_stopped_across_both_sessions():
    rows = [row_of("eu", "A", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
            row_of("eu", "B", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T10:00:00Z"),
            row_of("us", "C", "TP", 20.0, "2026-12-09T14:30:00Z", "2026-12-09T16:00:00Z"),
            row_of("eu", "D", "neactivat", 0.0, None, None)]
    dp.apply_day_rule(rows)
    assert [r["status"] for r in rows] == ["SL", "SL", "oprit — regula zilei", "neactivat"]
    assert rows[2]["eur"] == 0.0 and rows[2]["r"] == 0.0 and rows[2]["was"] == {"status": "TP", "r": 2.0, "eur": 20.0}
    before = json.dumps(rows, sort_keys=True)
    dp.apply_day_rule(rows)
    assert json.dumps(rows, sort_keys=True) == before                           # applying the rule again changes nothing


def test_a_loss_that_is_still_open_when_the_next_order_fills_does_not_count_yet():
    rows = [row_of("eu", "A", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T11:00:00Z"),
            row_of("eu", "B", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
            row_of("eu", "C", "TP", 20.0, "2026-12-09T10:00:00Z", "2026-12-09T12:00:00Z"),     # only B was over at 10:00
            row_of("eu", "D", "TP", 20.0, "2026-12-09T11:00:00Z", "2026-12-09T12:00:00Z")]     # A and B were over at 11:00
    dp.apply_day_rule(rows)
    assert [r["status"] for r in rows] == ["SL", "SL", "TP", "oprit — regula zilei"]


def test_after_a_loss_of_20_eur_the_day_is_over_but_wins_offset_it_and_the_count_of_losses_stays():
    gap = [row_of("eu", "A", "SL", -21.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
           row_of("eu", "B", "TP", 20.0, "2026-12-09T10:00:00Z", "2026-12-09T12:00:00Z")]
    dp.apply_day_rule(gap)
    assert gap[1]["status"] == "oprit — regula zilei"                           # one loss, but -21 EUR is past -20
    net = [row_of("eu", "A", "TP", 20.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
           row_of("eu", "B", "SL", -15.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
           row_of("eu", "C", "TP", 20.0, "2026-12-09T10:00:00Z", "2026-12-09T12:00:00Z")]
    dp.apply_day_rule(net)
    assert [r["status"] for r in net] == ["TP", "SL", "TP"]                     # +5 EUR and one loss: go on
    three = net[:2] + [row_of("eu", "X", "SL", -10.0, "2026-12-09T08:30:00Z", "2026-12-09T09:30:00Z"), net[2]]
    dp.apply_day_rule(three)
    assert [r["status"] for r in three][-1] == "oprit — regula zilei"           # two losses, whatever the wins


def test_the_ledger_is_merged_per_day_deduplicated_ordered_and_capped_at_400_rows():
    existing = [row_of("eu", "A", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z"),
                row_of("eu", "B", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T10:00:00Z")]
    new = [row_of("us", "C", "TP", 20.0, "2026-12-09T14:30:00Z", "2026-12-09T16:00:00Z"), dict(existing[0])]
    merged = dp.merge_ledger(existing, new)
    assert [r["s"] for r in merged] == ["A", "B", "C"] and merged[2]["status"] == "oprit — regula zilei"
    assert dp.merge_ledger(merged, new) == merged                               # nothing doubles, nothing changes
    many = [row_of("eu", f"S{i}", "TP", 1.0, "x", "x", day=(date(2025, 1, 1) + timedelta(days=i)).isoformat()) for i in range(450)]
    capped = dp.merge_ledger(many[:300], many[300:])
    assert len(capped) == dp.LEDGER_MAX == 400 and capped[-1]["s"] == "S449" and capped[0]["s"] == "S50"


def test_the_cap_drops_whole_days_and_the_rule_is_applied_again_only_to_the_days_that_were_added():
    def day_rows(day: str, n: int) -> list[dict]:                                # n untouched rows of one day (eu, then us)
        return [row_of("eu" if k % 2 == 0 else "us", f"{day}-{k}", "TP", 1.0, "t", "t", day=day) for k in range(n)]

    days = [(date(2025, 1, 6) + timedelta(days=i)).isoformat() for i in range(200)]
    ledger = [row for day in days for row in day_rows(day, 2)]                    # 200 days of 2 rows: 400 rows
    assert len(ledger) == 400 and dp.merge_ledger(ledger, []) == ledger
    merged = dp.merge_ledger(ledger, day_rows("2026-12-09", 3))                    # 403 rows: 3 must go, and the cut falls inside day 2
    assert len(merged) == 399 and merged[0]["date"] == days[2] and merged[-1]["date"] == "2026-12-09"     # days 1 and 2 went whole
    assert all(sum(1 for r in merged if r["date"] == d) in (2, 3) for d in {r["date"] for r in merged})
    odd = day_rows(days[0], 3) + [row for day in days[1:] for row in day_rows(day, 2)]    # 3 + 398 = 401 rows
    assert len(odd) == 401
    cut = dp.merge_ledger(odd, [])                                                # 1 must go, but its day has 3 rows: all go
    assert len(cut) == 398 and cut[0]["date"] == days[1]
    assert dp.LEDGER_MAX == 400

    # the rule is not applied again to days that already are in the ledger, whatever is missing from them
    stopped = row_of("eu", "C", "oprit — regula zilei", 0.0, "2026-12-01T10:00:00Z", "2026-12-01T11:00:00Z", day="2026-12-01")
    stopped["was"] = {"status": "TP", "r": 2.0, "eur": 20.0}                       # the two losses that stopped it were cut away
    fresh = row_of("eu", "N", "TP", 15.0, "2026-12-09T09:00:00Z", "2026-12-09T10:00:00Z", day="2026-12-09")
    out = dp.merge_ledger([stopped], [fresh])
    assert [r["status"] for r in out] == ["oprit — regula zilei", "TP"] and out[0]["was"] == stopped["was"]
    # ... and a day that gets more rows later gets the rule again, over all of its rows
    loss_a = row_of("eu", "A", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T09:00:00Z", day="2026-12-09")
    loss_b = row_of("eu", "B", "SL", -10.0, "2026-12-09T08:00:00Z", "2026-12-09T10:00:00Z", day="2026-12-09")
    first = dp.merge_ledger([], [loss_a, loss_b])
    later = row_of("us", "C", "TP", 20.0, "2026-12-09T14:30:00Z", "2026-12-09T16:00:00Z", day="2026-12-09")
    assert dp.merge_ledger(first, [later])[-1]["status"] == "oprit — regula zilei"
    assert later["status"] == "TP"                                                  # the caller's row is not changed in place


def test_the_paper_summary_covers_the_last_20_weekdays_and_counts_only_trades_taken():
    days = lambda back: (DAY - timedelta(days=back)).isoformat()
    ledger = [row_of("eu", "A", "TP", 20.0, "t", "t", day="2026-11-12"), row_of("eu", "B", "SL", -10.0, "t", "t", day="2026-11-13"),
              row_of("eu", "C", "TP", 30.0, "t", "t", day="2026-11-11"),                   # the 21st weekday back: out
              row_of("eu", "D", "neactivat", 0.0, None, None, day="2026-12-09"),
              {**row_of("us", "E", "oprit — regula zilei", 0.0, "t", "t", day="2026-12-09"), "was": {"status": "SL"}},
              row_of("eu", "F", "închis la final", 4.0, "t", "t", day="2026-12-09")]
    got = dp.paper_summary(ledger, DAY)
    assert got == {"days": 3, "since": "2026-11-12", "trades": 3, "wins": 2, "eur": 14.0,
                   "avg_r": pytest.approx((2.0 - 1.0 + 0.4) / 3, abs=1e-3)}       # 3 dates in the window: 12 and 13 Nov, 9 Dec
    assert dp.paper_summary([], DAY) == {"days": 0, "since": None, "trades": 0, "wins": 0, "eur": 0.0, "avg_r": None}
    assert days(0) == DAY.isoformat()


def test_the_paper_summary_counts_the_real_days_and_never_more_than_20():
    weekdays = weekdays_ending(LAST, 30)
    ledger = [row_of("eu", f"S{i}", "TP" if i % 2 else "neactivat", 5.0 if i % 2 else 0.0, "t", "t", day=d.isoformat())
              for i, d in enumerate(weekdays)]
    got = dp.paper_summary(ledger[-4:], DAY)                                        # a young ledger: 4 days, whatever the window
    assert got["days"] == 4 and got["since"] == weekdays[-4].isoformat()
    full = dp.paper_summary(ledger, DAY)                                            # 30 days of rows, a window of 20 weekdays
    assert full["days"] == 20 and full["since"] == weekdays[-20].isoformat()
    assert dp.paper_summary(ledger[:1] + ledger[-1:], DAY)["days"] == 1             # the first day is far out of the window
    twice = dp.paper_summary(ledger[-3:] + [{**ledger[-1], "s": "OTHER"}], DAY)     # two rows on one day are one day
    assert twice["days"] == 3


# ---------------------------------------------------------------------------------------------------- the text

EXAMPLE = {"date": "2026-12-10", "session": "eu", "made_at": "2026-12-10T07:37:00Z", "entries_until": "2026-12-10T12:00:00Z",
           "close_by": "2026-12-10T16:15:00Z", "skipped": [], "items": [item()],
           "paper": {"days": 7, "since": "2026-12-01", "trades": 9, "wins": 4, "eur": 34.0, "avg_r": 0.21}}


def test_the_message_is_the_one_of_the_spec():
    assert dp.format_message(EXAMPLE) == "\n".join([
        "📋 Planul zilei — Europa · joi 10 dec",
        "1) EURUSD — CUMPĂRĂ dacă urcă la 1,0612 (Buy Stop)",
        "   SL 1,0588 · TP 1,0660 · volum 0,04 loturi (risc ≈ 10 €, câștig posibil ≈ 20 €, marjă ≈ 131 €)",
        "   Istoric 2 ani: 64 de cazuri, 41% câștigătoare, +0,18R în medie după costuri",
        "Ordinele neactivate până la 14:00 se anulează. Ce e deschis se închide la 18:15.",
        "XTB trebuie să arate Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE). Dacă XTB arată Buy Limit sau Sell Limit, "
        "prețul a trecut deja de nivel: nu pune ordinul.",
        "Verifică în XTB că pierderea arătată la SL e cam 10 €.",
        "După 2 pierderi sau −20 € azi, anulează ordinele rămase și nu mai pune planul SUA.",
        "Pe hârtie, în ultimele 7 zile de bursă (de la 1 dec): 9 tranzacții, +34 €."])


def test_without_items_the_message_says_not_to_trade():
    text = dp.format_message({**EXAMPLE, "items": [], "session": "us"})
    assert text == ("📋 Planul zilei — SUA · joi 10 dec\n"
                    "Azi nu: niciun setup cu avantaj măsurat. Nu tranzacționa doar ca să tranzacționezi.")


def test_a_sell_a_stock_and_a_plan_without_paper_trades_are_worded_as_they_should():
    sell = item("^GSPC", "sell", 6012.5, 6030.0, 5977.5, 0.01, 8.75)
    stock = {**item("EURUSD=X"), "s": "AAPL", "xtb": "AAPL.US", "entry": 352.4, "stop": 350.0, "target": 357.2, "volume": 1}
    plan = {**EXAMPLE, "session": "us", "items": [sell, stock], "entries_until": "2026-12-10T17:00:00Z",
            "close_by": "2026-12-10T20:45:00Z", "paper": {"days": 1, "since": "2026-12-09", "trades": 1, "wins": 0, "eur": -7.5, "avg_r": -0.8}}
    lines = dp.format_message(plan).splitlines()
    assert lines[1] == "1) US500 — VINDE dacă scade la 6.012,5 (Sell Stop)"
    assert lines[2].startswith("   SL 6.030,0 · TP 5.977,5 · volum 0,01 loturi (risc ≈ 9 €")
    assert lines[4].startswith("2) AAPL.US — CUMPĂRĂ dacă urcă la 352,40") and "volum 1 acțiune (" in lines[5]
    assert lines[7] == "Dacă se activează amândouă: risc total ≈ 19 €."                  # 8,75 + 9,8 = 18,55: two items, one total
    assert lines[8] == "Ordinele neactivate până la 19:00 se anulează. Ce e deschis se închide la 22:45."    # New York in Bucharest time
    assert lines[-1] == "Pe hârtie, în ultima zi de bursă (de la 9 dec): 1 tranzacție, −8 €."
    assert dp.format_message({**plan, "paper": {"days": 20, "since": "2026-11-12", "trades": 0, "wins": 0, "eur": 0.0, "avg_r": None}}
                             ).endswith("Pe hârtie, în ultimele 20 de zile de bursă (de la 12 nov): încă nicio tranzacție încheiată.")
    young = {"days": 0, "since": None, "trades": 0, "wins": 0, "eur": 0.0, "avg_r": None}               # an empty ledger
    assert dp.format_message({**plan, "paper": young}).endswith("Pe hârtie: încă nicio tranzacție încheiată.")
    assert dp.paper_text({"days": 21, "since": "2026-11-12", "trades": 2, "eur": 0}).endswith("în ultimele 21 de zile de bursă (de la 12 nov): 2 tranzacții, 0 €.")
    assert dp.paper_text({"days": 5, "trades": 2, "eur": 3.2}) == "Pe hârtie, în ultimele 5 zile de bursă: 2 tranzacții, +3 €."     # no `since`
    assert "Pe hârtie" not in dp.format_message({**plan, "paper": None})


def test_the_message_shows_the_margin_the_total_risk_of_the_items_the_xtb_order_words_and_the_day_rule():
    one = dp.format_message(EXAMPLE)
    assert "marjă ≈ 131 €)" in one and "risc total" not in one                         # a single item: its own risk is on its line
    two = dp.format_message({**EXAMPLE, "items": [item(), item("GBPUSD=X", risk=9.6, margin=90.4)]})
    assert "Dacă se activează amândouă: risc total ≈ 19 €." in two.splitlines()
    assert "marjă ≈ 90 €)" in two and two.index("risc total") < two.index("Ordinele neactivate")
    old = {**item(), "margin_eur": None}                                                # a plan stored before the margin existed
    assert "marjă" not in dp.format_message({**EXAMPLE, "items": [old]})
    for text in (one, two):
        assert dp.XTB_ORDERS_TEXT in text and dp.DAY_RULE_TEXT in text
    assert "Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE)" in dp.XTB_ORDERS_TEXT
    assert "Dacă XTB arată Buy Limit sau Sell Limit, prețul a trecut deja de nivel: nu pune ordinul." in dp.XTB_ORDERS_TEXT
    assert len(dp.format_message({**EXAMPLE, "items": []}).splitlines()) == 2               # no setup: no rules to repeat


def test_the_day_rule_in_words_is_the_rule_apply_day_rule_applies():
    assert dp.DAY_RULE_TEXT == "După 2 pierderi sau −20 € azi, anulează ordinele rămase și nu mai pune planul SUA."
    assert (dp.DAY_LOSSES, dp.DAY_LOSS_EUR) == (2, 20.0)
    ten = lambda name, eur, start, end: row_of("eu", name, "SL" if eur < 0 else "TP", eur, f"2026-12-09T{start}:00Z", f"2026-12-09T{end}:00Z")
    two_losses = [ten("A", -10.0, "08:00", "09:00"), ten("B", -10.0, "08:00", "09:00"), ten("C", 20.0, "10:00", "12:00")]
    dp.apply_day_rule(two_losses)
    assert two_losses[2]["status"] == dp.DAY_RULE                                       # 2 losses (and -20 EUR): the third is not taken
    one_loss = [ten("A", -9.0, "08:00", "09:00"), ten("C", 20.0, "10:00", "12:00")]
    dp.apply_day_rule(one_loss)
    assert one_loss[1]["status"] == "TP"                                                 # -9 EUR and one loss: go on
    twenty = [ten("A", -20.0, "08:00", "09:00"), ten("C", 20.0, "10:00", "12:00")]
    dp.apply_day_rule(twenty)
    assert twenty[1]["status"] == dp.DAY_RULE                                            # one loss of 20 EUR is enough


def test_the_card_of_the_app_says_the_same_sentences_as_the_message():
    source = (Path(__file__).resolve().parents[2] / "web" / "lib" / "dayplan.js").read_text("utf-8")
    for sentence in (dp.DAY_RULE_TEXT, *dp.XTB_ORDERS_TEXT.split(". "), "marjă ≈", "risc total ≈"):
        assert sentence.rstrip(".") in source, sentence


def test_the_times_follow_the_two_daylight_saving_calendars():
    mismatch = {**EXAMPLE, "date": "2027-03-15", "session": "us", "entries_until": "2027-03-15T16:00:00Z",    # New York is on EDT, Bucharest on EET
                "close_by": "2027-03-15T19:45:00Z"}
    assert "până la 18:00 se anulează" in dp.format_message(mismatch) and "se închide la 21:45" in dp.format_message(mismatch)
    summer = {**EXAMPLE, "date": "2027-06-07", "entries_until": "2027-06-07T11:00:00Z", "close_by": "2027-06-07T15:15:00Z"}
    assert "până la 14:00 se anulează" in dp.format_message(summer) and "se închide la 18:15" in dp.format_message(summer)


@pytest.mark.parametrize("n, text", [(30, "30 de cazuri"), (64, "64 de cazuri"), (100, "100 de cazuri"), (101, "101 cazuri"),
                                     (119, "119 cazuri"), (120, "120 de cazuri"), (219, "219 cazuri"), (1, "1 cazuri")])
def test_romanian_puts_de_after_the_numbers_that_need_it(n, text):
    assert dp._cases(n) == text


def test_the_romanian_text_uses_comma_below_diacritics():
    for path in (Path(dp.__file__), Path(__file__)):
        assert not any(c in path.read_text("utf-8") for c in CEDILLA), path.name
    assert not any(c in dp.format_message(EXAMPLE) for c in CEDILLA)


# ----------------------------------------------------------------------------------------------------- the source

def test_the_hourly_bars_are_asked_for_729_days_or_from_a_date_and_cleaned(monkeypatch):
    calls = []
    good = hourly_frame({LAST: [(540, 1, 2, 0.5, 1.5), (600, 1.5, 2, 1, 1.2)]}, EU.tz)
    bad = good.copy()
    bad.iloc[1, bad.columns.get_loc("close")] = np.nan

    def fake(symbols, start=None, period=None, interval="1d", errors=None, state=None):
        calls.append((list(symbols), start, period, interval))
        errors["GONE"] = "date inexistente / delistat"
        return {"A": good, "B": bad}

    monkeypatch.setattr(prices, "yf_download", fake)
    frames, errors = dp.LiveSource(store=SimpleNamespace()).hourly(["A", "B", "GONE"])
    assert calls == [(["A", "B", "GONE"], None, "729d", "1h")] and set(frames) == {"A", "B"} and len(frames["B"]) == 1
    assert errors == {"GONE": "date inexistente / delistat"}
    dp.LiveSource(store=SimpleNamespace()).hourly(["A"], start="2026-12-08")
    assert calls[-1] == (["A"], "2026-12-08", None, "1h")


def test_the_us_earnings_come_from_one_nasdaq_window_and_a_failed_read_skips_every_us_stock(monkeypatch):
    seen = []

    def window(days, fetch, today):
        seen.append((days, today))
        return [{"symbol": "AAPL", "date": "2026-12-10", "time": "bmo"}, {"symbol": "MSFT", "date": "2026-12-09", "time": "amc"},
                {"symbol": "NVDA", "date": "2026-12-09", "time": "bmo"}]

    monkeypatch.setattr(cal, "earnings_window", window)
    check = dp.LiveSource(store=SimpleNamespace()).earnings(DAY)
    us = lambda symbol: inst(symbol, "us", stock=True)
    assert check(us("AAPL")) == "rezultate financiare azi"
    assert check(us("MSFT")) == "rezultate financiare aseară, după închiderea bursei"
    assert check(us("NVDA")) is None and check(us("TSLA")) is None             # reported yesterday before the open: already priced
    assert seen == [(2, LAST)]                                                  # yesterday and today: read once
    monday = dp.LiveSource(store=SimpleNamespace()).earnings(date(2026, 12, 7))
    monday(us("AAPL"))
    assert seen[-1] == (4, date(2026, 12, 4))                                   # the Friday before, over the weekend

    def broken(days, fetch, today):
        with pytest.raises(OSError):
            fetch("https://example.test/")
        return []

    monkeypatch.setattr(cal, "earnings_window", broken)
    monkeypatch.setattr(cal, "http_get_json", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert "nu s-a putut citi" in dp.LiveSource(store=SimpleNamespace()).earnings(DAY)(us("AAPL"))


def test_the_eu_earnings_come_from_yfinance_one_stock_at_a_time(monkeypatch):
    dates = {"SAP.DE": DAY, "SIE.DE": LAST, "ALV.DE": DAY + timedelta(days=9), "DTE.DE": None}
    asked = []
    monkeypatch.setattr(cal, "yf_next_earnings", lambda symbol, today: asked.append((symbol, today)) or dates[symbol])
    check = dp.LiveSource(store=SimpleNamespace()).earnings(DAY)
    eu = lambda symbol: inst(symbol, "eu", stock=True)
    assert check(eu("SAP.DE")) == "rezultate financiare azi" and check(eu("SIE.DE")) == "rezultate financiare ieri"
    assert check(eu("ALV.DE")) is None and check(eu("DTE.DE")) is None
    assert asked == [(s, LAST) for s in ("SAP.DE", "SIE.DE", "ALV.DE", "DTE.DE")]


# ---------------------------------------------------------------------------------------------------- the job

class Bot:
    """notify.Telegram without the network: remembers what was sent."""

    def __init__(self, ok=True, enabled=True):
        self.sent, self.ok, self._enabled = [], ok, enabled

    def enabled(self):
        return self._enabled

    def send(self, text, silent=False):
        self.sent.append(text)
        return self.ok


class Source:
    """The three methods of dp.LiveSource over frames made here: nothing is downloaded."""

    def __init__(self, daily, hourly, errors=None, earnings=None):
        self.daily_frames, self.hourly_frames, self.errors, self.earn = daily, hourly, errors or {}, earnings or {}
        self.calls = []

    def daily(self, symbols):
        self.calls.append(("daily", list(symbols)))
        return {s: f for s, f in self.daily_frames.items() if s in symbols}, {s: self.errors.get(s, "eroare rețea") for s in symbols if s not in self.daily_frames}

    def hourly(self, symbols, start=None):
        self.calls.append(("hourly", list(symbols), start))
        return {s: f for s, f in self.hourly_frames.items() if s in symbols}, {s: self.errors.get(s, "eroare rețea") for s in symbols if s not in self.hourly_frames}

    def earnings(self, today):
        return lambda instr: self.earn.get(instr.symbol)


class FlakyStore(LocalStore):
    """A local store whose reads or writes of some keys fail."""

    def __init__(self, root, fail_get=(), fail_put=()):
        super().__init__(root)
        self.fail_get, self.fail_put = set(fail_get), set(fail_put)

    def get(self, key):
        if key in self.fail_get:
            self._reading_failed = True
            raise StoreError(f"KV GET {key!r} failed")
        return super().get(key)

    def put(self, key, value):
        if key in self.fail_put:
            raise StoreError(f"KV PUT {key!r} failed")
        super().put(key, value)


class OrderedStore(FlakyStore):
    """A flaky store that remembers the keys it was asked to write, in order."""

    def __init__(self, root, fail_get=(), fail_put=()):
        super().__init__(root, fail_get, fail_put)
        self.asked: list[str] = []

    def put(self, key, value):
        self.asked.append(key)
        super().put(key, value)


class Throttled(Source):
    """Yahoo throttles the reads of the old plans' days (the ones with a start date): `missing` symbols bring no bars, or all
    of them fail with `down`. The read of today's plan (no start date) is as in Source."""

    def __init__(self, daily, hourly, missing=(), down=False):
        super().__init__(daily, hourly)
        self.missing, self.down = set(missing), down

    def hourly(self, symbols, start=None):
        frames, problems = super().hourly(symbols, start)
        if start is None:
            return frames, problems
        if self.down:
            raise OSError("Yahoo down")
        return ({s: f for s, f in frames.items() if s not in self.missing},
                {**problems, **{s: "limită Yahoo" for s in self.missing}})


DAY9 = date(2026, 12, 9)
WON = hourly_frame({DAY9: [(540, 99.9, 100.2, 99.5, 100.1), (600, 100.1, 102.3, 99.5, 102.0)]}, EU.tz)      # a buy stop at 100: TP
LOST = hourly_frame({DAY9: [(540, 99.9, 100.2, 98.5, 99.2)]}, EU.tz)                                         # ... and its stop at 99: SL


def old_plan(*symbols: str, session: str = "eu", day: str = "2026-12-09") -> dict:
    return plan_doc(session, day, [item(s, "buy", 100.0, 99.0, 102.0, 5, 5.0) for s in symbols])


def pending_of(store) -> list[dict]:
    return store.get_json("dayplan:pending") or []


def pending_keys(store) -> set[tuple]:
    return {(e["date"], e["session"], e["item"]["s"]) for e in pending_of(store)}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A laptop: a var folder of the test's own, a short table (UP0, UP1 and DOWN, all in the eu plan, one in the us plan) and
    their synthetic bars, up to the day before NOW_EU."""
    monkeypatch.setattr(config, "VAR", tmp_path / "var")
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)
    instruments = [inst("UP0", cost=0.0), inst("UP1", cost=5.0), inst("DOWN"), inst("USUP", "us", stock=True)]
    monkeypatch.setattr(dp, "INSTRUMENTS", tuple(instruments))
    monkeypatch.setattr(dp, "BY_SYMBOL", {i.symbol: i for i in instruments})
    daily, hourly = rate_frames(LAST), {}                                          # the plan reads daily bars only for the rates
    for name in ("UP0", "UP1"):
        hourly[name] = world("eu", LAST, 330)[1]
    hourly["DOWN"] = world("eu", LAST, 330, direction=-1, base=500.0)[1]
    hourly["USUP"] = world("us", LAST, 330)[1]
    return SimpleNamespace(store=LocalStore(tmp_path / "kv"), daily=daily, hourly=hourly, tmp=tmp_path,
                           source=Source(daily, hourly))


def test_the_job_writes_the_plan_and_sends_the_message(lab):
    bot = Bot()
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=bot, source=lab.source)
    plan = lab.store.get_json("dayplan:eu")
    assert plan["date"] == "2026-12-10" and plan["session"] == "eu" and len(plan["items"]) == 2
    assert plan["paper"] == {"days": 0, "since": None, "trades": 0, "wins": 0, "eur": 0.0, "avg_r": None}
    assert summary["items"] == 2 and summary["telegram"] == "sent" and summary["errors"] == {} and summary["store_failed"] is False
    assert summary["eligible"] and summary["analysed"] == 3 and summary["candidates"] == 3
    [text] = bot.sent
    assert text.startswith("📋 Planul zilei — Europa · joi 10 dec\n1) ") and "Buy Stop" in text and "Sell Stop" in text
    assert lab.store.get("dayplan:us") is None and lab.store.get("dayplan:ledger") is None
    assert ("daily", ["EURUSD=X", "EURGBP=X", "EURJPY=X"]) in lab.source.calls               # daily bars: the rates only
    assert ("hourly", ["UP0", "UP1", "DOWN"], None) in lab.source.calls


def test_the_us_job_reads_only_the_us_instruments(lab):
    summary = jobs.dayplan("us", now=NOW_US, store=lab.store, telegram=Bot(), source=Source(
        rate_frames(LAST), {"USUP": lab.hourly["USUP"]}))
    assert lab.store.get_json("dayplan:us")["items"][0]["s"] == "USUP" and summary["session"] == "us" and lab.store.get("dayplan:eu") is None


def test_a_job_on_the_laptop_sends_nothing_and_the_cloud_or_the_flag_sends(lab, monkeypatch):
    made = []
    monkeypatch.setattr(notify.Telegram, "from_env", classmethod(lambda cls, var_dir=None: made.append(1) or Bot()))
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, source=lab.source)           # no bot given: the job picks its own
    assert made == [] and summary["telegram"] == "off" and summary["items"] == 2
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, source=lab.source, force_telegram=True)     # --telegram, for a manual test
    assert made == [1]
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, source=lab.source)
    assert made == [1, 1]


def test_a_bot_that_is_off_or_refuses_is_no_failure_of_the_plan(lab):
    assert jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(enabled=False), source=lab.source)["telegram"] == "off"
    refused = Bot(ok=False)
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=refused, source=lab.source)
    assert summary["telegram"] == "failed" and lab.store.get_json("dayplan:eu")["items"] and len(refused.sent) == 1


def test_the_message_goes_out_escaped_for_telegram_html(lab, monkeypatch):
    monkeypatch.setattr(dp, "format_message", lambda plan: "a < b & c > d")
    bot = Bot()
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=bot, source=lab.source)
    assert bot.sent == ["a &lt; b &amp; c &gt; d"]


def test_a_plan_without_items_says_not_to_trade(lab):
    flat = {name: lab.source.daily_frames[name] for name in ("EURUSD=X", "EURGBP=X", "EURJPY=X")}
    flat_hourly = {name: world("eu", LAST, 330, step=0.0)[1] for name in ("UP0", "UP1", "DOWN")}
    bot = Bot()
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=bot, source=Source(flat, flat_hourly))
    assert summary["items"] == 0 and lab.store.get_json("dayplan:eu")["items"] == []
    assert bot.sent[0].endswith("Azi nu: niciun setup cu avantaj măsurat. Nu tranzacționa doar ca să tranzacționezi.")


def test_a_stored_plan_past_its_exit_time_goes_to_the_ledger_before_it_is_replaced(lab):
    yesterday = plan_doc("eu", "2026-12-09", [item("UP0", "buy", 100.0, 99.0, 102.0, 5, 5.0), item("UP1", "buy", 100.0, 99.0, 102.0, 5, 5.0)])
    lab.store.put_json("dayplan:eu", yesterday)
    day = date(2026, 12, 9)
    won = hourly_frame({day: [(540, 99.9, 100.2, 99.5, 100.1), (600, 100.1, 102.3, 99.5, 102.0)]}, EU.tz)
    lost = hourly_frame({day: [(540, 99.9, 100.2, 98.5, 99.2)]}, EU.tz)
    source = Source(lab.daily, {**lab.hourly, "UP0": won, "UP1": lost})
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=source)
    ledger = lab.store.get_json("dayplan:ledger")
    assert [(r["s"], r["status"]) for r in ledger] == [("UP0", "TP"), ("UP1", "SL")] and summary["ledger_added"] == 2
    assert ("hourly", ["UP0", "UP1"], "2026-12-08") in source.calls              # the day before the plan's day, to be sure of the bars
    assert lab.store.get_json("dayplan:eu")["date"] == "2026-12-10"                # replaced by today's
    paper = lab.store.get_json("dayplan:eu")["paper"]
    assert paper["trades"] == 2 and paper["wins"] == 1 and paper["eur"] == pytest.approx(ledger[0]["eur"] + ledger[1]["eur"], abs=0.01)
    assert lab.store.get("dayplan:pending") is None                              # everything was evaluated: nothing waits
    again = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=source)
    assert again["ledger_added"] == 0 and lab.store.get_json("dayplan:ledger") == ledger               # nothing is counted twice


def test_the_us_plan_of_the_day_is_evaluated_by_the_next_runs_whichever_session_they_are(lab):
    lab.store.put_json("dayplan:us", plan_doc("us", "2026-12-09", [item("USUP", "buy", 100.0, 99.0, 102.0, 5, 5.0)]))
    lab.store.put_json("dayplan:eu", plan_doc("eu", "2026-12-10", [item("UP0", "buy", 100.0, 99.0, 102.0, 5, 5.0)]))   # not over yet at 08:37
    won = hourly_frame({date(2026, 12, 9): [(570, 99.9, 100.2, 99.5, 100.1), (630, 100.1, 102.3, 99.5, 102.0)]}, US.tz)
    source = Source(lab.daily, {**lab.hourly, "USUP": won})
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=source)
    assert [(r["session"], r["s"], r["status"]) for r in lab.store.get_json("dayplan:ledger")] == [("us", "USUP", "TP")]


def test_an_item_whose_bars_do_not_come_waits_in_pending_while_its_plan_is_replaced_and_is_evaluated_by_a_later_run(lab):
    lab.store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    source = Throttled(lab.daily, {**lab.hourly, "UP0": WON}, missing=["UP1"])
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=source)
    assert [(r["s"], r["status"]) for r in lab.store.get_json("dayplan:ledger")] == [("UP0", "TP")] and summary["ledger_added"] == 1
    assert pending_keys(lab.store) == {("2026-12-09", "eu", "UP1")} and summary["pending"] == 1 and summary["parked"] == 1
    entry = pending_of(lab.store)[0]                                               # the plan metadata it needs, and the item itself
    assert entry["close_by"] == "2026-12-09T16:15:00Z" and entry["item"] == old_plan("UP1")["items"][0]
    assert lab.store.get_json("dayplan:eu")["date"] == "2026-12-10" and summary["errors"]["eu:UP1"] == "limită Yahoo"
    later = Source(lab.daily, {**lab.hourly, "UP0": WON, "UP1": LOST})              # a later run, with the bars
    again = jobs.dayplan("eu", now=NOW_EU + timedelta(days=1), store=lab.store, telegram=Bot(), source=later)
    rows = {(r["date"], r["s"]): r["status"] for r in lab.store.get_json("dayplan:ledger")}
    assert rows == {("2026-12-09", "UP0"): "TP", ("2026-12-09", "UP1"): "SL"} and again["ledger_added"] == 1
    assert ("2026-12-09", "eu", "UP1") not in pending_keys(lab.store)


def test_a_ledger_that_cannot_be_written_loses_no_item_and_a_later_run_writes_it(lab, tmp_path):
    store = FlakyStore(tmp_path / "flaky", fail_put={"dayplan:ledger"})
    store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    source = Source(lab.daily, {**lab.hourly, "UP0": WON, "UP1": LOST})
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=Bot(), source=source)
    assert summary["store_failed"] is True and "dayplan:ledger" in summary["errors"] and store.get("dayplan:ledger") is None
    assert {k[2] for k in pending_keys(store)} == {"UP0", "UP1"} and summary["parked"] == 2      # not counted, and not lost
    assert json.loads(store.get("dayplan:eu"))["date"] == "2026-12-10"
    healthy = LocalStore(tmp_path / "flaky")
    jobs.dayplan("eu", now=NOW_EU, store=healthy, telegram=Bot(), source=source)
    assert [(r["s"], r["status"]) for r in healthy.get_json("dayplan:ledger")] == [("UP0", "TP"), ("UP1", "SL")]
    assert pending_of(healthy) == []


def test_a_failed_evaluation_parks_the_old_plan_and_today_s_plan_is_published_all_the_same(lab):
    lab.store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    bot = Bot()
    source = Throttled(lab.daily, {**lab.hourly, "UP0": WON, "UP1": LOST}, down=True)
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=bot, source=source)
    assert summary["ledger_added"] == 0 and lab.store.get("dayplan:ledger") is None and "eu:2026-12-09" in summary["errors"]
    assert {k[2] for k in pending_keys(lab.store)} == {"UP0", "UP1"}
    assert lab.store.get_json("dayplan:eu")["date"] == "2026-12-10" and len(bot.sent) == 1


def test_a_stored_plan_that_cannot_be_read_is_a_clear_error_and_today_s_plan_still_goes_out(lab, tmp_path, caplog):
    store = FlakyStore(tmp_path / "flaky", fail_get={"dayplan:eu"})
    bot = Bot()
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=bot, source=lab.source)
    assert "dayplan:eu" in summary["errors"]
    assert summary["errors"]["parking"] == "planul vechi dayplan:eu nu s-a putut citi: pozițiile lui neevaluate nu se pot păstra"
    assert "nu se pot păstra" in caplog.text and len(bot.sent) == 1
    assert json.loads((tmp_path / "flaky" / "dayplan__eu.json").read_text("utf-8"))["date"] == "2026-12-10"


def test_a_pending_list_that_cannot_be_written_is_a_clear_error_and_a_failed_store_but_the_plan_goes_out(lab, tmp_path, caplog):
    store = FlakyStore(tmp_path / "flaky", fail_put={"dayplan:pending"})
    store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    bot = Bot()
    source = Throttled(lab.daily, {**lab.hourly, "UP0": WON}, missing=["UP1"])
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=bot, source=source)
    assert summary["store_failed"] is True and "dayplan:pending" in summary["errors"]
    assert summary["errors"]["parking"] == "lista dayplan:pending nu s-a putut scrie: 1 poziții din planul 2026-12-09 eu nu se păstrează"
    assert "nu s-a putut scrie" in caplog.text and len(bot.sent) == 1
    assert json.loads(store.get("dayplan:eu"))["date"] == "2026-12-10"
    assert [r["s"] for r in json.loads(store.get("dayplan:ledger"))] == ["UP0"]                  # what was evaluated is kept


def test_a_pending_list_that_cannot_be_read_is_never_overwritten(lab, tmp_path):
    store = FlakyStore(tmp_path / "flaky", fail_get={"dayplan:pending"})
    store.put_json("dayplan:pending", [{"date": "2026-12-01", "session": "eu", "close_by": "2026-12-01T16:15:00Z",
                                        "item": item("UP1")}])                                    # what the job cannot see
    path = tmp_path / "flaky" / "dayplan__pending.json"
    before = path.read_text("utf-8")
    store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    source = Throttled(lab.daily, {**lab.hourly, "UP0": WON}, missing=["UP1"])
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=Bot(), source=source)
    assert path.read_text("utf-8") == before and summary["pending"] is None
    assert summary["errors"]["parking"] == "lista dayplan:pending nu s-a putut citi: 1 poziții din planul 2026-12-09 eu nu se pot păstra"
    assert json.loads(store.get("dayplan:eu"))["date"] == "2026-12-10"


def test_the_ledger_is_written_first_then_pending_and_only_then_the_new_plan(lab, tmp_path):
    store = OrderedStore(tmp_path / "flaky")
    store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    store.asked.clear()
    jobs.dayplan("eu", now=NOW_EU, store=store, telegram=Bot(), source=Throttled(lab.daily, {**lab.hourly, "UP0": WON}, missing=["UP1"]))
    assert store.asked == ["dayplan:ledger", "dayplan:pending", "dayplan:eu"]


def test_a_second_run_of_the_same_morning_replaces_the_plan_without_parking_it(lab):
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=lab.source)
    summary = jobs.dayplan("eu", now=NOW_EU + timedelta(minutes=5), store=lab.store, telegram=Bot(), source=lab.source)
    assert summary["parked"] == 0 and summary["pending"] == 0 and lab.store.get("dayplan:pending") is None
    assert lab.store.get_json("dayplan:eu")["made_at"] == "2026-12-10T07:42:00Z"


def test_an_exchange_holiday_has_no_bars_so_the_item_waits_and_is_a_plan_that_never_activated_once_later_bars_come(lab):
    lab.store.put_json("dayplan:eu", old_plan("UP0"))
    bar = (540, 100, 101, 99.5, 100.5)
    before = hourly_frame({date(2026, 12, 8): [bar]}, EU.tz)                             # bars up to the evening before the holiday
    jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=Source(lab.daily, {**lab.hourly, "UP0": before}))
    assert lab.store.get("dayplan:ledger") is None and pending_keys(lab.store) == {("2026-12-09", "eu", "UP0")}
    after = hourly_frame({date(2026, 12, 8): [bar], date(2026, 12, 10): [bar]}, EU.tz)       # the next trading day has bars
    jobs.dayplan("eu", now=NOW_EU + timedelta(days=1), store=lab.store, telegram=Bot(), source=Source(lab.daily, {**lab.hourly, "UP0": after}))
    [row] = [r for r in lab.store.get_json("dayplan:ledger") if r["s"] == "UP0"]
    assert (row["date"], row["status"], row["eur"]) == ("2026-12-09", "neactivat", 0.0)
    assert ("2026-12-09", "eu", "UP0") not in pending_keys(lab.store)


def test_an_item_with_no_bars_five_days_after_its_exit_time_gets_a_final_row_of_zero_euro(lab, tmp_path):
    lab.store.put_json("dayplan:eu", old_plan("UP0", day="2026-12-04"))                    # a Friday: exit 16:15, now is 5 days 15 h later
    nothing = {k: v for k, v in lab.hourly.items() if k != "UP0"}
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=Source(lab.daily, nothing))
    [row] = lab.store.get_json("dayplan:ledger")
    assert (row["date"], row["s"], row["status"], row["eur"], row["r"]) == ("2026-12-04", "UP0", "fără date", 0.0, 0.0)
    assert pending_of(lab.store) == [] and summary["ledger_added"] == 1 and summary["parked"] == 0
    fresh = LocalStore(tmp_path / "kv2")                                                     # Monday's plan, 2 days 15 h later: still waiting
    fresh.put_json("dayplan:eu", old_plan("UP0", day="2026-12-07"))
    jobs.dayplan("eu", now=NOW_EU, store=fresh, telegram=Bot(), source=Source(lab.daily, nothing))
    assert fresh.get("dayplan:ledger") is None and pending_keys(fresh) == {("2026-12-07", "eu", "UP0")}


@pytest.mark.parametrize("session, now, late", [
    ("eu", datetime(2026, 12, 10, 7, 59, tzinfo=UTC), False),               # 08:59 in Berlin
    ("eu", datetime(2026, 12, 10, 8, 0, tzinfo=UTC), True),                 # 09:00: the open
    ("us", datetime(2026, 12, 10, 14, 29, tzinfo=UTC), False),              # 09:29 in New York
    ("us", datetime(2026, 12, 10, 14, 30, tzinfo=UTC), True),               # 09:30
    ("eu", datetime(2027, 6, 9, 6, 59, tzinfo=UTC), False),                 # summer: 08:59 CEST
    ("eu", datetime(2027, 6, 9, 7, 0, tzinfo=UTC), True),
])
def test_a_plan_is_stored_and_sent_only_before_its_session_opens(lab, caplog, session, now, late):
    bot = Bot()
    summary = jobs.dayplan(session, now=now, store=lab.store, telegram=bot, source=lab.source)
    assert summary["late"] is late and summary["published"] is (not late) and summary["items"] is not None
    assert (lab.store.get(f"dayplan:{session}") is None) is late and (bot.sent == []) is late
    assert ("plan întârziat, nepublicat" in caplog.text) is late


def test_a_late_run_still_evaluates_what_is_due_and_leaves_the_old_plan_and_the_pending_list_alone(lab, caplog):
    lab.store.put_json("dayplan:eu", old_plan("UP0", "UP1"))
    bot = Bot()
    source = Source(lab.daily, {**lab.hourly, "UP0": WON, "UP1": LOST})
    summary = jobs.dayplan("eu", now=datetime(2026, 12, 10, 9, 30, tzinfo=UTC), store=lab.store, telegram=bot, source=source)   # 10:30 in Berlin
    assert summary["late"] is True and summary["published"] is False and bot.sent == [] and summary["telegram"] == "off"
    assert [(r["s"], r["status"]) for r in lab.store.get_json("dayplan:ledger")] == [("UP0", "TP"), ("UP1", "SL")]
    assert lab.store.get_json("dayplan:eu")["date"] == "2026-12-09" and summary["parked"] == 0 and lab.store.get("dayplan:pending") is None
    assert "plan întârziat, nepublicat" in caplog.text
    down = jobs.dayplan("eu", now=datetime(2026, 12, 10, 9, 30, tzinfo=UTC), store=lab.store, telegram=bot, source=Source({}, {}))
    assert down["data_failed"] is True and bot.sent == []                                    # no warning for a plan that would not go out


def test_a_ledger_that_cannot_be_read_is_never_written_but_the_plan_still_is(lab, tmp_path):
    store = FlakyStore(tmp_path / "flaky", fail_get={"dayplan:ledger"})
    store.put_json("dayplan:eu", plan_doc("eu", "2026-12-09", [item("UP0", "buy", 100.0, 99.0, 102.0, 5, 5.0)]))
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=Bot(), source=lab.source)
    assert "dayplan:ledger" in summary["errors"] and summary["ledger_rows"] is None and summary["items"] == 2
    assert store.get("dayplan:eu") is not None and json.loads(store.get("dayplan:eu"))["date"] == "2026-12-10"
    assert (tmp_path / "flaky" / "dayplan__ledger.json").exists() is False and summary["store_failed"] is False
    assert load_plan(store)["paper"] is None                                     # the summary is unknown, not zero
    assert [e["item"]["s"] for e in json.loads(store.get("dayplan:pending"))] == ["UP0"]      # the old plan is parked, not lost
    assert summary["parked"] == 1 and "parking" not in summary["errors"]


def load_plan(store, key="dayplan:eu"):
    return json.loads(store.get(key))


def test_a_ledger_that_is_no_list_is_not_trusted_either(lab):
    lab.store.put_json("dayplan:ledger", {"rows": []})
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=lab.source)
    assert summary["errors"]["dayplan:ledger"] == "valoarea din magazin nu este o listă JSON" and lab.store.get_json("dayplan:ledger") == {"rows": []}


def test_a_failed_write_is_recorded_and_the_message_still_goes_out(lab, tmp_path):
    store = FlakyStore(tmp_path / "flaky", fail_put={"dayplan:eu"})
    bot = Bot()
    summary = jobs.dayplan("eu", now=NOW_EU, store=store, telegram=bot, source=lab.source)
    assert summary["store_failed"] is True and "dayplan:eu" in summary["errors"] and len(bot.sent) == 1


def test_no_price_data_is_no_plan_and_a_warning_instead_of_a_wrong_all_clear(lab):
    bot = Bot()
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=bot, source=Source({}, {}))
    assert summary["data_failed"] is True and summary["items"] is None and lab.store.get("dayplan:eu") is None
    assert summary["errors"]["plan"] == jobs.DAYPLAN_NO_DATA
    assert bot.sent == ["📋 Planul zilei — Europa · joi 10 dec\nDatele de preț nu s-au putut citi: planul zilei nu s-a putut face."]
    half = Source(lab.daily, {k: v for k, v in lab.hourly.items() if k != "DOWN"})           # a single symbol missing: a plan still
    assert jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=half)["data_failed"] is False


def test_a_source_that_raises_is_no_data_either(lab):
    class Broken(Source):
        def hourly(self, symbols, start=None):
            raise OSError("no network")

    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=Broken({}, {}))
    assert summary["data_failed"] is True and "OSError: no network" in summary["errors"]["plan"]


def test_a_rate_whose_refresh_failed_is_not_used_and_a_daily_source_that_fails_costs_only_the_currencies_that_need_one(lab, monkeypatch):
    class StaleRates(Source):
        def daily(self, symbols):                                               # the cache is there, the refresh failed
            return super().daily(symbols)[0], {"EURUSD=X": "limită Yahoo"}

    class NoRates(Source):
        def daily(self, symbols):
            raise OSError("no cache")

    eur = inst("EURUP", ccy="EUR")                                              # needs no rate
    monkeypatch.setattr(dp, "INSTRUMENTS", dp.INSTRUMENTS + (eur,))
    monkeypatch.setattr(dp, "BY_SYMBOL", {**dp.BY_SYMBOL, "EURUP": eur})
    hourly = {**lab.hourly, "EURUP": world("eu", LAST, 330)[1]}
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=StaleRates(lab.daily, hourly))
    plan = lab.store.get_json("dayplan:eu")
    assert [i["s"] for i in plan["items"]] == ["EURUP"] and summary["errors"]["eu:EURUSD=X"] == "limită Yahoo"
    assert all("USD/EUR" in s["why"] for s in plan["skipped"] if s["s"] != "EURUP")
    summary = jobs.dayplan("eu", now=NOW_EU, store=lab.store, telegram=Bot(), source=NoRates(lab.daily, hourly))
    assert summary["data_failed"] is False and summary["errors"]["eu:rates"] == "OSError: no cache" and summary["items"] == 1


def test_at_the_weekend_there_is_no_plan_and_no_message(lab):
    bot = Bot()
    saturday = datetime(2026, 12, 12, 7, 37, tzinfo=UTC)
    summary = jobs.dayplan("eu", now=saturday, store=lab.store, telegram=bot, source=lab.source)
    assert summary["weekend"] is True and summary["items"] is None and bot.sent == [] and lab.store.get("dayplan:eu") is None
    assert lab.source.calls == []


def test_the_command_line_runs_the_default_session_and_exits_with_the_right_code(lab, monkeypatch, capsys):
    monkeypatch.setattr(dp, "LiveSource", lambda: lab.source)
    monkeypatch.setattr(jobs, "_utc", lambda now: NOW_EU)
    assert jobs.main(["dayplan"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["job"] == "dayplan" and out["session"] == "eu" and out["items"] == 2 and out["telegram"] == "off"
    assert (lab.tmp / "var" / "kv" / "dayplan__eu.json").exists()                  # the laptop's own store
    monkeypatch.setattr(jobs, "_utc", lambda now: NOW_US)
    assert jobs.main(["dayplan"]) == 0 and json.loads(capsys.readouterr().out.strip().splitlines()[-1])["session"] == "us"
    assert jobs.main(["dayplan", "--session", "eu"]) == 0 and json.loads(capsys.readouterr().out.strip().splitlines()[-1])["session"] == "eu"
    with pytest.raises(SystemExit) as refused:
        jobs.main(["dayplan", "--session", "asia"])
    assert refused.value.code == 2
    monkeypatch.setattr(dp, "LiveSource", lambda: Source({}, {}))
    assert jobs.main(["dayplan"]) == jobs.FAILED_EXIT == 1                         # the price data is down
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["data_failed"] is True


def test_on_github_actions_without_the_store_the_job_fails_before_it_does_anything(lab, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")                                   # and no Cloudflare variable (conftest cleared them)
    monkeypatch.setattr(dp, "LiveSource", lambda: pytest.fail("the job must stop before it reads any price"))
    assert jobs.main(["dayplan"]) == jobs.STORE_FAILED_EXIT == 2
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["job"] == "dayplan"


def test_a_store_that_refuses_the_plan_exits_with_the_store_code(lab, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dp, "LiveSource", lambda: lab.source)
    monkeypatch.setattr(jobs, "_utc", lambda now: NOW_EU)
    monkeypatch.setattr(kv, "from_env", lambda: FlakyStore(tmp_path / "flaky", fail_put={"dayplan:eu"}))
    assert jobs.main(["dayplan"]) == jobs.STORE_FAILED_EXIT


# ------------------------------------------------------------------------------------------- the workflow

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def test_the_workflow_is_started_by_hand_or_by_the_worker_and_never_touches_the_state_group_or_the_site():
    text = (WORKFLOWS / "dayplan.yml").read_text("utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.strip().startswith("#"))
    assert "on:\n  workflow_dispatch:\n    inputs:\n      session:" in code and "schedule" not in code
    assert "concurrency:\n  group: trader-dayplan\n  cancel-in-progress: false" in code and "trader-state" not in code
    assert "timeout-minutes: 15" in code and "deploy" not in code and "wrangler" not in code
    assert "      SESSION: ${{ inputs.session }}" in code and '${SESSION:+--session "$SESSION"}' in code
    assert code.count("inputs.session") == 1                                    # it reaches the script only through the environment


def test_the_workflow_passes_the_variables_the_job_reads_and_starts_from_the_price_cache_without_saving_it():
    text = (WORKFLOWS / "dayplan.yml").read_text("utf-8")
    for variable in (*kv.ENV_VARS, notify.ENV_TOKEN, notify.ENV_CHAT):
        assert f"      {variable}: ${{{{ secrets." in text, variable
    radar = (WORKFLOWS / "radar.yml").read_text("utf-8")
    restore = ("      - uses: actions/cache/restore@v4\n        with:\n          path: |\n            var/cache/daily\n"
               "            var/cache/yf\n          key: daily-${{ github.run_id }}\n          restore-keys: daily-\n")
    assert restore in text and restore in radar and "actions/cache/save" not in text and "actions/cache@" not in text
    assert text.index("pip install") < text.index(restore) < text.index("python -m trader.jobs dayplan")
