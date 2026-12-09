"""Paper-trading ledger and scorecard: fills, costs, capital cap, splits, stale symbols, forming and broken bars,
idempotency and re-runs, intraday/daily interplay, short-term line."""
from __future__ import annotations

import copy
import json
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from trader import config, paper

SYM = "AAA"
SCAN = "2026-01-05"                    # a Monday; bar 0 of every daily frame below is the scan day itself
PLAN = {"e": 100.0, "ea": None, "s": 90.0, "t1": 115.0, "t2": 130.0}
TIGHT = {"e": 100.0, "ea": None, "s": 98.75, "t1": 115.0, "t2": 130.0}    # 1% risk buys 80 units = 8,000
TIGHTER = {"e": 100.0, "ea": None, "s": 99.0, "t1": 115.0, "t2": 130.0}   # 100 units = the whole 10,000
SCAN_BAR = (100, 101, 99, 100)         # the scan day's bar: never used for the entry
QUIET = (100, 104, 98, 102)            # touches no level of PLAN; as the entry bar it gives entry = 100
CALM = (100, 101, 99, 100.5)           # touches no level of TIGHT / TIGHTER either
QUIET15 = (100.5, 101, 100, 100.5)
DAY15 = [QUIET15] * 96                 # a whole UTC day of 15m bars (crypto trades around the clock)
FLAT15 = (100, 100.5, 99.5, 100)       # true range 1.0 on every bar, so ATR(14) is exactly 1.0
# Without costs, capital 10,000 and 1% risk: the first PLAN trade risks 100, qty = 100 / (100 - 90) = 10.
REAL_COST_PCT, REAL_FX_FEE_PCT = dict(config.PAPER_COST_PCT), config.PAPER_FX_FEE_PCT
REAL_BUY_TAX_PCT, REAL_CRYPTO_DAY_PCT = dict(config.PAPER_BUY_TAX_PCT), config.PAPER_CRYPTO_DAY_PCT
LATE = "2026-12-31T00:00:00Z"          # a radar clock after every 15m bar below


@pytest.fixture(autouse=True)
def costs_off(monkeypatch):
    """The fill mechanics are checked without costs; tests that want them call costs_on()."""
    monkeypatch.setattr(config, "PAPER_COST_PCT", {})
    monkeypatch.setattr(config, "PAPER_FX_FEE_PCT", 0.0)
    monkeypatch.setattr(config, "PAPER_BUY_TAX_PCT", {})
    monkeypatch.setattr(config, "PAPER_CRYPTO_DAY_PCT", 0.0)


def costs_on(monkeypatch):
    monkeypatch.setattr(config, "PAPER_COST_PCT", dict(REAL_COST_PCT))
    monkeypatch.setattr(config, "PAPER_FX_FEE_PCT", REAL_FX_FEE_PCT)
    monkeypatch.setattr(config, "PAPER_BUY_TAX_PCT", dict(REAL_BUY_TAX_PCT))
    monkeypatch.setattr(config, "PAPER_CRYPTO_DAY_PCT", REAL_CRYPTO_DAY_PCT)


def pick(sym=SYM, v="B", plan=PLAN, c="stock_us", cur="USD", cf="R", sc=80):
    return {"s": sym, "n": f"{sym} Corp", "c": c, "cur": cur, "sc": sc, "cf": cf, "v": v, "l": 100.0,
            "plan": dict(plan) if isinstance(plan, dict) else plan}


def daily(rows, start=SCAN, index=None):
    """Daily bars from (open, high, low, close[, volume]) rows; the volume defaults to 1e6."""
    idx = pd.DatetimeIndex(pd.to_datetime(index)) if index is not None else pd.bdate_range(start, periods=len(rows))
    a = np.asarray([tuple(r) + (1e6,) * (5 - len(r)) for r in rows], dtype=float)
    return pd.DataFrame({"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3], "volume": a[:, 4]},
                        index=idx)


def scaled(rows, k, start=SCAN):
    """The same daily bars with every price multiplied by k: Yahoo's history re-adjusted for a split."""
    return daily([tuple(np.asarray(r[:4], dtype=float) * k) for r in rows], start=start)


def intra(days: dict[str, list[tuple]], first="14:30"):
    """15m bars labelled by their UTC start, one contiguous block per day starting at `first` (a crypto day of
    96 bars from 00:00 runs into the next day's block). Intraday only uses a bar once the feed holds the bar
    after it, so the last bar of a block is the one still forming."""
    idx, rows = [], []
    for d, bars in days.items():
        t0 = pd.Timestamp(f"{d} {first}", tz="UTC")
        for k, r in enumerate(bars):
            idx.append(t0 + pd.Timedelta(minutes=15 * k))
            rows.append(r)
    return frame15(idx, rows)


def bars15(t0, rows):
    """Contiguous 15m bars from t0 (UTC), across midnight too."""
    return frame15(pd.date_range(pd.Timestamp(t0, tz="UTC"), periods=len(rows), freq="15min"), rows)


def frame15(idx, rows):
    a = np.asarray(rows, dtype=float)
    return pd.DataFrame({"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3],
                         "volume": np.full(len(rows), 1000.0)}, index=pd.DatetimeIndex(idx))


def at(g, last=102.0):
    """A raw daily bar opening at g times the last close (QUIET's 102), moving 1 % around that open."""
    o = last * g
    return (o, o * 1.01, o * 0.99, o)


def day_of(df, i=-1):
    return df.index[i].strftime("%Y-%m-%d")


def after(day) -> str:
    """A run clock at which every bar dated <= day has closed, whatever the class: 06:00 UTC the next day."""
    return (pd.Timestamp(day) + pd.Timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")


def update(led, bars, verdicts, today, now=None, **kw):
    return paper.update_daily(led, bars, verdicts, today, now=now or after(today), **kw)


def run(rows, verdict="W", plan=PLAN, cls="stock_us", cur="USD", sym=SYM):
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(sym, plan=plan, c=cls, cur=cur)], SCAN)
    df = daily(rows)
    events = update(led, {sym: df}, {sym: verdict}, day_of(df))
    return led, events


def the_trade(led, sym=SYM):
    found = [t for t in led["trades"] if t["symbol"] == sym]
    assert len(found) == 1
    return found[0]


def exits(tr):
    return [(x["t"], x["px"], x["qty"], x["why"]) for x in tr["exits"]]


def assert_plain(obj):
    """Only JSON-native Python types (no numpy scalars, no pandas objects, no NaN)."""
    if isinstance(obj, dict):
        assert all(type(k) is str for k in obj)
        for v in obj.values():
            assert_plain(v)
    elif isinstance(obj, list):
        for v in obj:
            assert_plain(v)
    else:
        assert type(obj) in (str, int, float, bool, type(None)), (obj, type(obj))
        if type(obj) is float:
            assert np.isfinite(obj)


# --------------------------------------------------------------------------------------- queue

def test_new_ledger_shape():
    assert paper.LEDGER_KEY == "paper:ledger"
    assert paper.new_ledger() == {"v": 1, "capital": 10000.0, "risk_pct": 1.0, "trades": [], "pending": [],
                                  "short": [], "short_totals": {"n": 0, "wins": 0, "sum_r": 0.0}, "equity": [],
                                  "updated_at": None}


def test_queue_picks_order_limit_and_dedupe():
    led = paper.new_ledger()
    top = [pick("W1", v="W"), pick("N1", plan={"e": 100, "s": 90, "t1": 115}), pick("X0", plan=None),
           pick("M1", plan={"e": 100, "ea": None, "s": 120, "t1": 130, "t2": 140})]
    top += [pick(f"B{i}") for i in range(7)]
    paper.queue_picks(led, top, SCAN)
    assert [p["symbol"] for p in led["pending"]] == ["B0", "B1", "B2", "B3", "B4"]
    assert led["pending"][0] == {"symbol": "B0", "name": "B0 Corp", "cls": "stock_us", "cur": "USD",
                                 "scan_date": SCAN, "plan": PLAN, "score": 80, "conf": "R"}
    # next scan: symbols already pending are skipped and do not use up the quota
    paper.queue_picks(led, top, "2026-01-06")
    assert [p["symbol"] for p in led["pending"]] == [f"B{i}" for i in range(7)]


def test_queue_picks_skips_open_symbols():
    led, _ = run([SCAN_BAR, QUIET])
    assert the_trade(led)["status"] == "open"
    paper.queue_picks(led, [pick()], "2026-01-06")
    assert led["pending"] == []


def test_queue_picks_counts_the_picks_already_taken_from_the_same_scan():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(f"A{i}") for i in range(3)], SCAN)
    paper.queue_picks(led, [pick(f"B{i}") for i in range(5)], SCAN)              # a re-run of the same scan
    assert [p["symbol"] for p in led["pending"]] == ["A0", "A1", "A2", "B0", "B1"]
    # opened or skipped, they still count, and none of them is queued again for that scan
    bars = {s: daily([SCAN_BAR, (116, 118, 114, 117)]) for s in ("A0", "A1", "A2", "B0", "B1")}   # all ratat
    update(led, bars, {}, "2026-01-06")
    assert led["pending"] == [] and [t["status"] for t in led["trades"]] == ["ratat"] * 5
    paper.queue_picks(led, [pick("A0"), pick("C0")], SCAN)
    assert led["pending"] == []
    paper.queue_picks(led, [pick("A0"), pick("C0")], "2026-01-06")                # the next scan has its own 5
    assert [p["symbol"] for p in led["pending"]] == ["A0", "C0"]


def test_a_pick_skipped_from_a_scan_is_not_queued_again_by_a_re_run():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("A0")], SCAN)
    ratat = {"A0": daily([SCAN_BAR, (116, 118, 114, 117)])}
    update(led, ratat, {}, "2026-01-06")
    paper.queue_picks(led, [pick("A0")], SCAN)               # a re-run of that scan, with 4 of its 5 places left
    assert led["pending"] == []
    update(led, ratat, {}, "2026-01-06")
    assert [(t["id"], t["status"]) for t in led["trades"]] == [("A0:2026-01-05", "ratat")]


# --------------------------------------------------------------------------------- daily fills

def test_stop_first_when_stop_and_t1_share_a_bar():
    led, events = run([SCAN_BAR, (100, 116, 89, 105)])
    tr = the_trade(led)
    assert (tr["entry_date"], tr["entry"], tr["risk_amount"], tr["qty"]) == ("2026-01-06", 100.0, 100.0, 10.0)
    assert exits(tr) == [("2026-01-06", 90.0, 10.0, "stop")]
    assert tr["status"] == "closed" and tr["t1_hit"] is False
    assert tr["pnl"] == -100.0 and tr["r"] == -1.0
    assert [e["type"] for e in events] == ["opened", "closed"]
    assert events[1]["why"] == "stop"


def test_gap_below_the_stop_fills_at_the_open():
    led, _ = run([SCAN_BAR, QUIET, (85, 88, 80, 86)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 85.0, 10.0, "gap")]
    assert tr["r"] == pytest.approx(-1.5)


def test_gap_above_t1_sells_half_at_the_open_then_gap_above_t2():
    led, events = run([SCAN_BAR, QUIET, (118, 120, 117, 119), (131, 133, 129, 132)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 118.0, 5.0, "t1"), ("2026-01-08", 131.0, 5.0, "t2")]
    assert tr["pnl"] == pytest.approx(5 * 18 + 5 * 31) and tr["r"] == pytest.approx(2.45)
    assert [e["type"] for e in events] == ["opened", "t1", "closed"]


def test_gap_above_t2_closes_everything_at_the_open():
    # (after a close of 102 the same open, 131 = +28 %, would be held: near the 5/4 ratio of a reverse split)
    led, _ = run([SCAN_BAR, (100, 112, 98, 111), (131, 133, 129, 132)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 131.0, 10.0, "t2")]
    assert tr["r"] == pytest.approx(3.1)


def test_gap_above_t1_then_break_even_stop_on_the_same_bar():
    # the half sold at the open comes first, so a later dip to the entry is a break-even exit
    led, _ = run([SCAN_BAR, QUIET, (118, 120, 99, 105)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 118.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]
    assert tr["r"] == pytest.approx(0.9)


def test_t1_then_t2_on_later_bars_with_half_position_math():
    rows = [SCAN_BAR, QUIET, (103, 116, 101, 114), (114, 125, 105, 120), (121, 131, 119, 128)]
    led, events = run(rows)
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-09", 130.0, 5.0, "t2")]
    assert tr["stop"] == 100.0                                  # moved to the entry after t1
    assert tr["pnl"] == pytest.approx(5 * 15 + 5 * 30)          # 75 + 150
    assert tr["r"] == pytest.approx(2.25)
    assert led["equity"] == [["2026-01-09", 10225.0, 10225.0]]
    assert [e["type"] for e in events] == ["opened", "t1", "closed"]


def test_t1_and_t2_on_the_same_bar_when_the_new_stop_is_untouched():
    led, _ = run([SCAN_BAR, QUIET, (103, 132, 101, 131)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-07", 130.0, 5.0, "t2")]
    assert tr["r"] == pytest.approx(2.25)


def test_t1_bar_that_also_touched_break_even_assumes_the_worse_order():
    # t1, the entry and t2 all on one bar, in an unknown order: the break-even stop is assumed to come
    # after t1, so the rest exits at the entry even though the high passed t2 (the review's scenario A:
    # not at the next day's 140 open)
    led, _ = run([SCAN_BAR, QUIET, (103, 132, 99.5, 120), (140, 145, 138, 142)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]
    assert (tr["status"], tr["exit_date"]) == ("closed", "2026-01-07") and tr["r"] == pytest.approx(0.75)
    # a low exactly at the entry is a touch too, even when the bar opened there
    for bar in ((103, 120, 100, 118), (100, 133, 100, 125)):
        led, _ = run([SCAN_BAR, QUIET, bar])
        assert exits(the_trade(led)) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]


def test_entry_bar_whose_low_is_its_open_takes_t1_then_t2():
    # the entry filled at the bar's lowest tick, so the low came before t1 (the review's scenario B)
    led, _ = run([SCAN_BAR, (100, 133, 100, 125)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-06", 115.0, 5.0, "t1"), ("2026-01-06", 130.0, 5.0, "t2")]
    assert tr["r"] == pytest.approx(2.25)
    # without t2 in range the rest stays open, its stop at the entry
    led, _ = run([SCAN_BAR, (100, 120, 100, 118)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-06", 115.0, 5.0, "t1")] and (tr["status"], tr["stop"]) == ("open", 100.0)
    # an entry bar that dipped under its open is ambiguous like any other bar
    led, _ = run([SCAN_BAR, (100, 133, 99.5, 125)])
    assert exits(the_trade(led)) == [("2026-01-06", 115.0, 5.0, "t1"), ("2026-01-06", 100.0, 5.0, "stop")]


def test_an_entry_bar_without_a_real_open_takes_the_worse_order():
    # the entry day gapped up and its open is missing: 101 (the scan close clipped into the bar) is the entry,
    # but not the bar's first tick, so the low may have come after t1 like on any other bar
    led, _ = run([SCAN_BAR, (np.nan, 133, 101, 125)])
    tr = the_trade(led)
    assert (tr["entry"], tr["qty"]) == (101.0, pytest.approx(100 / 11))
    assert [(t, px, why) for t, px, _, why in exits(tr)] == [("2026-01-06", 115.0, "t1"), ("2026-01-06", 101.0, "stop")]
    assert tr["r"] == pytest.approx(7 / 11)


def test_an_entry_bar_that_closes_back_at_its_open_touched_break_even_after_t1():
    # O = L = C = the entry and a high above t1: the low came first, but the close came after t1 and sat on the
    # break-even stop, so every real order sold the rest at the entry on that bar, not at the next day's t2 gap
    # (the review's entryclose case: best = worst = 0.3R)
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 103.0, "t2": 106.0}
    led, _ = run([SCAN_BAR, (100, 104, 100, 100), (107, 109, 106.5, 108)], plan=plan)
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-06", 103.0, 10.0, "t1"), ("2026-01-06", 100.0, 10.0, "stop")]
    assert (tr["status"], tr["r"]) == ("closed", pytest.approx(0.3))


def test_t1_bar_closing_below_the_entry_must_have_hit_break_even():
    led, _ = run([SCAN_BAR, QUIET, (103, 132, 95, 98)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]
    assert tr["r"] == pytest.approx(0.75)


def test_t2_needs_a_trade_through_on_the_t1_bar_and_after_it():
    # a t1 bar whose high is exactly t2 (its low stayed above the entry): t1 only, the rest stays open
    led, _ = run([SCAN_BAR, QUIET, (103, 130, 101, 125)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1")] and tr["status"] == "open"
    # after t1, a bar opening exactly at t2 is no gap fill, and its high exactly at t2 no fill either
    led, _ = run([SCAN_BAR, QUIET, (103, 120, 101, 118), (130, 130, 125, 128)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 115.0, 5.0, "t1")] and tr["status"] == "open"


def test_gap_above_t1_then_a_high_above_t2_on_the_same_bar():
    # half sells at the 118 open; the rest of the bar never came back to the entry, so its high takes t2
    led, _ = run([SCAN_BAR, QUIET, (118, 132, 117, 125)])
    assert exits(the_trade(led)) == [("2026-01-07", 118.0, 5.0, "t1"), ("2026-01-07", 130.0, 5.0, "t2")]


def test_targets_need_a_trade_through_but_stops_fill_when_touched():
    rows = [SCAN_BAR, QUIET,
            (103, 115, 101, 110),       # high exactly at t1: no fill
            (115, 115, 110, 112),       # opens exactly at t1 and never trades above: no gap fill either
            (113, 120, 112, 118),       # trades through t1: half at 115
            (121, 130, 119, 125)]       # high exactly at t2: no fill
    led, _ = run(rows)
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-09", 115.0, 5.0, "t1")] and tr["status"] == "open"
    led, _ = run([SCAN_BAR, QUIET, (95, 96, 90, 91)])          # a low at the stop fills
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]
    led, _ = run([SCAN_BAR, QUIET, (90, 92, 88, 91)])          # an open at the stop fills there
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "gap")]


def test_time_exit_at_the_close_of_the_20th_session():
    led, _ = run([SCAN_BAR] + [QUIET] * 21)
    tr = the_trade(led)
    assert tr["sessions"] == 20
    assert exits(tr) == [("2026-02-02", 102.0, 10.0, "timp")]   # bar 20 = 20 business days after the scan
    assert tr["r"] == pytest.approx(0.2)

    led, _ = run([SCAN_BAR] + [QUIET] * 19)
    tr = the_trade(led)
    assert (tr["status"], tr["sessions"]) == ("open", 19)


def test_time_exit_on_an_ambiguous_t1_bar_assumes_the_break_even_stop():
    # session 20 takes t1 and dips to the entry (order unknown): the worse order is assumed, so the rest
    # exits at the entry rather than at the higher close
    led, _ = run([SCAN_BAR] + [QUIET] * 19 + [(103, 120, 99.5, 112)])
    tr = the_trade(led)
    assert exits(tr) == [("2026-02-02", 115.0, 5.0, "t1"), ("2026-02-02", 100.0, 5.0, "stop")]
    assert tr["r"] == pytest.approx(0.75)


# ---------------------------------------------------------------- forming bars and broken rows

def test_update_daily_needs_the_run_clock_and_ignores_bars_still_forming():
    with pytest.raises(TypeError):
        paper.update_daily(paper.new_ledger(), {}, {}, SCAN)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    df = daily([SCAN_BAR, QUIET, (101, 102, 85, 88)])          # 01-07 dips under the stop while New York trades
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-07", now="2026-01-07T18:00:00Z")      # 13:00 in New York
    tr = the_trade(led)
    assert (tr["last_bar"], tr["exits"]) == ("2026-01-06", [])
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-07", now="2026-01-07T21:15:00Z")      # 16:15: the bar is final
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]
    # crypto: the bar of the current UTC day is still trading
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    update(led, {SYM: daily([SCAN_BAR, QUIET])}, {SYM: "W"}, "2026-01-06", now="2026-01-06T21:20:00Z")
    assert led["trades"] == [] and len(led["pending"]) == 1


def test_a_row_without_an_open_takes_the_previous_close_clipped_into_the_bar():
    led, _ = run([SCAN_BAR, (np.nan, 104, 101, 102)])          # the scan close 100 is under the bar: 101
    tr = the_trade(led)
    assert (tr["entry_date"], tr["entry"]) == ("2026-01-06", 101.0)
    led, _ = run([SCAN_BAR, QUIET, (np.nan, 103, 89, 95)])     # the previous close 102 is inside: no gap
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]


def test_a_row_missing_its_high_low_or_close_is_dropped_and_retried_on_the_next_run():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    for broken in ((95, 96, 85, np.nan), (95, np.nan, 85, 86), (95, 96, np.nan, 86)):
        update(led, {SYM: daily([SCAN_BAR, QUIET, broken])}, {SYM: "W"}, "2026-01-07")
        tr = the_trade(led)
        assert (tr["last_bar"], tr["sessions"], tr["exits"]) == ("2026-01-06", 1, [])
    update(led, {SYM: daily([SCAN_BAR, QUIET, (95, 96, 85, 86)])}, {SYM: "W"}, "2026-01-08")
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]


def test_prices_of_zero_or_less_are_missing():
    # a zero open is filled in like a missing one (the previous close, 102, is inside the bar): no gap at 0, -10R
    led, _ = run([SCAN_BAR, QUIET, (0, 104, 98, 102)])
    tr = the_trade(led)
    assert (tr["status"], tr["exits"], tr["last_bar"]) == ("open", [], "2026-01-07")
    # a high, low or close of zero or less breaks the row: dropped (and retried), so a zero low books no stop
    for broken in ((102, 0, 98, 102), (102, 104, 0, 102), (102, 104, -98, 102), (102, 104, 98, 0)):
        led, _ = run([SCAN_BAR, QUIET, broken])
        tr = the_trade(led)
        assert (tr["status"], tr["exits"], tr["last_bar"], tr["last_close"]) == ("open", [], "2026-01-06", 102.0)


def test_an_open_outside_its_bar_is_filled_in_like_a_missing_one():
    # a stale open (the previous close, 100) above the high of a gap-down day: nothing traded above 92 that day,
    # so the stop filled at 92 at best, not at 95 (the review's badopen case)
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 110.0, "t2": 120.0}
    led, _ = run([SCAN_BAR, SCAN_BAR, (100, 92, 88, 89)], plan=plan)
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 92.0, 20.0, "gap")] and tr["r"] == pytest.approx(-1.6)
    # an open above the high sells nothing at it: 120 is outside (104, 110), so the bar opens at the previous
    # close clipped into it, 104, under t1
    led, _ = run([SCAN_BAR, QUIET, (120, 110, 104, 105)])
    tr = the_trade(led)
    assert (tr["status"], tr["exits"], tr["last_bar"]) == ("open", [], "2026-01-07")
    # an entry bar opening 1 % under its low (99 / 100) enters at its low, the open clipped into the bar: a clipped
    # open is not the bar's first tick either, so the low-first exception does not apply
    led, _ = run([SCAN_BAR, (99, 133, 100, 125)])
    tr = the_trade(led)
    assert tr["entry"] == 100.0
    assert [(t, px, why) for t, px, _, why in exits(tr)] == [("2026-01-06", 115.0, "t1"), ("2026-01-06", 100.0, "stop")]


def test_an_open_just_outside_its_bar_fills_each_order_on_its_worse_side():
    # real Yahoo rows (CSPX.L, adjusted): on 02.03.2026 the ETF opened at 726.74, 0.18 % under its low of 728.07, a
    # 1.5 % gap down from 737.84. The opening print is real: a stop-market at 730 meeting it fills at 726.74 (-1.22R).
    # Clipped into the bar it filled at the low (728.07, -1.13R), better than that print; the previous close clipped
    # into the bar (737.84) erased the gap and booked the stop at 730 (-1R)
    rows = [(739.44, 744.4994, 739.38, 743.70), (744.82, 746.71, 735.097, 740.45), (740.01, 740.94, 733.08, 737.84),
            (726.74, 739.1613, 728.07, 735.31)]
    plan = {"e": 744.0, "ea": None, "s": 730.0, "t1": 760.0, "t2": 775.0}
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("CSPX.L", plan=plan, c="etf", cur="USD")], "2026-02-25")
    df = daily(rows, index=["2026-02-25", "2026-02-26", "2026-02-27", "2026-03-02"])
    update(led, {"CSPX.L": df}, {}, "2026-03-02")
    tr = the_trade(led, "CSPX.L")
    assert (tr["entry_date"], tr["entry"]) == ("2026-02-26", 744.82)
    assert exits(tr) == [("2026-03-02", 726.74, pytest.approx(100 / 14.82), "gap")]
    assert tr["r"] == pytest.approx((726.74 - 744.82) / 14.82) and round(tr["r"], 2) == -1.22
    # an entry bar whose open is a cent over its high (110.01 / 110.00) opened at that print, above t1: a missed entry,
    # as with an open of 109.99, not an entry at the day's low (104, then t1 and break-even: +0.22R)
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 108.0, "t2": 115.0}
    for open_ in (110.01, 109.99):
        led, events = run([SCAN_BAR, (open_, 110.0, 104, 106)], plan=plan)
        tr = the_trade(led)
        assert (tr["status"], tr["open"]) == ("ratat", open_) and [e["type"] for e in events] == ["missed"]


def test_a_stop_gapped_through_fills_at_an_open_reported_just_under_the_low():
    # the session opened at 85.60, 0.5 % under the low of 86 the row reports (an opening auction printing under the
    # trading that followed): a resting stop at 90 met that print first and filled there (-1.44R), not at the low
    led, _ = run([SCAN_BAR, QUIET, (85.6, 95, 86, 88)])                    # last close 102, stop 90
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 85.6, 10.0, "gap")] and tr["r"] == pytest.approx(-1.44)
    # 15m bars too: a later bar of the session reported to open just under its low is a gap at that print
    led, _ = run([SCAN_BAR, QUIET])
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(101, 102, 100.5, 101.5), (85.6, 95, 86, 88),
                                                          (88, 89, 87, 88)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 85.6, 10.0, "gap")]


def test_an_entry_open_reported_just_over_the_high_is_the_price_paid():
    # the entry day's opening print was 100.50, 0.5 % over the high of 100 the row reports: a market-on-open buy paid
    # 100.50, a risk of 5.50 a unit (18.18 units for the 100 of risk), not the high's 5 (20 units)
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 110.0, "t2": 120.0}
    led, _ = run([SCAN_BAR, (100.5, 100.0, 98.0, 99.0)], plan=plan)
    tr = the_trade(led)
    assert (tr["status"], tr["entry"], tr["entry_fill"], tr["exits"]) == ("open", 100.5, 100.5, [])
    assert tr["qty"] == pytest.approx(100 / 5.5) and tr["risk_amount"] == pytest.approx(100.0)


def test_an_open_reported_further_under_its_low_is_the_low_for_a_trade_already_held():
    # the row says the session opened at 85, more than 1 % under its low of 86, so a resting stop at 90 could not
    # fill at 90: the bar opens at its low, a gap at 86 (-1.4R). The previous close clipped into the bar (95) erased
    # the gap and booked the stop at 90 (-1R). Likewise an open of 88 under a low of 89: a gap at 89
    for bar, px in (((85, 95, 86, 88), 86.0), ((88, 100, 89, 95), 89.0)):
        led, _ = run([SCAN_BAR, QUIET, bar])                           # last close 102, stop 90
        tr = the_trade(led)
        assert exits(tr) == [("2026-01-07", px, 10.0, "gap")] and tr["r"] == pytest.approx((px - 100) / 10)
    # 15m bars too: a later bar of the session reported to open under its low is a gap at that low
    led, _ = run([SCAN_BAR, QUIET])
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(101, 102, 100.5, 101.5), (85, 95, 86, 88),
                                                          (88, 89, 87, 88)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 86.0, 10.0, "gap")]
    # an entry keeps the previous close clipped into the bar (100, not the 89 low): the higher and so the worse fill.
    # The entry bar opened there, so its later dip to 89 is the stop at 90 (-1R), not a gap at the open
    led, _ = run([SCAN_BAR, (80, 104, 89, 102)])
    tr = the_trade(led)
    assert (tr["entry"], tr["qty"]) == (100.0, 10.0) and exits(tr) == [("2026-01-06", 90.0, 10.0, "stop")]


def test_a_close_outside_its_bar_is_a_broken_row_not_a_new_last_close():
    # an LSE share in pence whose 01-07 close came 100x off (27.05 or 270,500): the row is dropped and retried,
    # so the slip never becomes the last close. Then neither Yahoo's corrected close (A) nor a slip that stays
    # (B) is taken for a split (the review's glitch-close case: R -26.73, or a 'split' exit at 27.05)
    plan = {"e": 2700.0, "ea": None, "s": 2600.0, "t1": 2800.0, "t2": 2900.0}
    sb, q = (2700, 2710, 2690, 2700), (2700, 2720, 2690, 2705)
    for slip in (27.05, 270500.0):
        bad = (2705, 2720, 2690, slip)
        for later in ([(2705, 2720, 2690, 2712), (2712, 2725, 2700, 2715)], [bad, (2706, 2720, 2700, 2715)]):
            led = paper.new_ledger()
            paper.queue_picks(led, [pick("SHEL.L", plan=plan, c="stock_eu", cur="GBp")], SCAN)
            events = update(led, {"SHEL.L": daily([sb, q, bad])}, {}, "2026-01-07")
            tr = the_trade(led, "SHEL.L")
            assert (tr["last_bar"], tr["last_close"]) == ("2026-01-06", 2705.0)
            events += update(led, {"SHEL.L": daily([sb, q] + later)}, {}, "2026-01-08")
            tr = the_trade(led, "SHEL.L")
            assert [e["type"] for e in events] == ["opened"]
            assert (tr["status"], tr["exits"], tr["last_bar"], tr["last_close"]) == ("open", [], "2026-01-08", 2715.0)
            assert (tr["entry"], tr["stop"], tr["t2"], tr["qty"]) == (2700.0, 2600.0, 2900.0, 1.0)
    # a close within 1 % of the range is clipped into it; further out, or a high under the low, breaks the row
    led, _ = run([SCAN_BAR, (100, 104, 98, 104.5)])
    assert (the_trade(led)["last_close"], the_trade(led)["marks"]) == (104.0, [["2026-01-06", 104.0]])
    for broken in ((100, 104, 98, 105.5), (100, 99.5, 100.5, 100)):
        led, _ = run([SCAN_BAR, broken])
        assert led["trades"] == [] and len(led["pending"]) == 1


@pytest.mark.parametrize("volume", [0.0, np.nan])
def test_flat_rows_without_volume_are_not_sessions_for_stocks_etfs_and_crypto(volume):
    rows = [SCAN_BAR] + [QUIET] * 10 + [(102, 102, 102, 102, volume)] + [QUIET] * 10     # a holiday placeholder
    df = daily(rows)
    for cls in ("stock_us", "etf", "crypto"):
        led, _ = run(rows, cls=cls)
        tr = the_trade(led)
        assert tr["sessions"] == 20 and exits(tr) == [(day_of(df), 102.0, 10.0, "timp")]
    # forex has no volume on Yahoo: a flat bar is a session there
    led, _ = run(rows, cls="forex")
    assert exits(the_trade(led)) == [(day_of(df, -2), 102.0, 10.0, "timp")]


# ------------------------------------------------------------------------------ verdict exits

def test_verdict_exit_fills_at_the_next_open():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    df = daily([SCAN_BAR, QUIET, (102, 105, 99, 103), (104, 106, 103, 105)])
    update(led, {SYM: df.iloc[:2]}, {SYM: "B"}, "2026-01-06")
    # VINDE is only known after the 01-07 close: nothing happens that day
    assert update(led, {SYM: df.iloc[:3]}, {SYM: "S"}, "2026-01-07") == []
    tr = the_trade(led)
    assert (tr["status"], tr["exit_next_open"], tr["exit_after"]) == ("open", "verdict", "2026-01-07")
    # the market order fills at the next open, even if the verdict has changed meanwhile
    events = update(led, {SYM: df}, {SYM: "W"}, "2026-01-08")
    assert [(e["type"], e["why"]) for e in events] == [("closed", "verdict")]
    assert exits(the_trade(led)) == [("2026-01-08", 104.0, 10.0, "verdict")]
    assert the_trade(led)["r"] == pytest.approx(0.4)


def test_verdict_on_older_bars_is_never_applied():
    led, _ = run([SCAN_BAR, QUIET, (102, 105, 99, 103)], verdict="S")   # one call, two new bars
    tr = the_trade(led)
    assert (tr["status"], tr["exits"], tr["exit_after"]) == ("open", [], "2026-01-07")


def test_verdict_exit_ignores_the_gap_rules():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    df = daily([SCAN_BAR, QUIET, (85, 88, 80, 86)])
    update(led, {SYM: df.iloc[:2]}, {SYM: "S"}, "2026-01-06")
    update(led, {SYM: df}, {SYM: "S"}, "2026-01-07")
    assert exits(the_trade(led)) == [("2026-01-07", 85.0, 10.0, "verdict")]


def test_verdict_exit_waits_for_the_first_bar_after_publication():
    # crypto: the 21:20 UTC scan of 01-08 only has closed UTC days up to 01-07; its verdict is public on
    # 01-08, so the 01-08 bar (open at 00:00 UTC) is still held and the exit fills at the 01-09 open
    days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
    df = daily([SCAN_BAR, QUIET, QUIET, (103, 104, 101, 103.5), (101, 102, 99, 100)], index=days)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    update(led, {SYM: df}, {SYM: "S"}, "2026-01-08", now="2026-01-08T21:20:00Z")      # the 01-08 bar is forming
    assert (the_trade(led)["last_bar"], the_trade(led)["exit_after"]) == ("2026-01-07", "2026-01-08")
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-09", now="2026-01-09T21:20:00Z")
    assert the_trade(led)["status"] == "open"
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-10", now="2026-01-10T21:20:00Z")
    assert exits(the_trade(led)) == [("2026-01-09", 101.0, 10.0, "verdict")]


def test_same_day_rerun_applies_a_new_vinde_and_keeps_a_scheduled_exit():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    df = daily([SCAN_BAR, QUIET, (102, 105, 99, 103), (104, 106, 103, 105)])
    update(led, {SYM: df.iloc[:3]}, {SYM: "W"}, "2026-01-07")
    assert the_trade(led)["exit_next_open"] is None
    assert update(led, {SYM: df.iloc[:3]}, {SYM: "S"}, "2026-01-07") == []        # the re-run says VINDE
    tr = the_trade(led)
    assert (tr["exit_next_open"], tr["exit_after"]) == ("verdict", "2026-01-07")
    update(led, {SYM: df.iloc[:3]}, {SYM: "W"}, "2026-01-07")                     # a later re-run cannot cancel it
    assert the_trade(led)["exit_next_open"] == "verdict"
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-08")
    assert exits(the_trade(led)) == [("2026-01-08", 104.0, 10.0, "verdict")]


# ----------------------------------------------------------------------------- entries skipped

@pytest.mark.parametrize("open_", [116.0, 115.0])
def test_missed_entry_when_the_open_is_at_or_above_t1(open_):
    led, events = run([SCAN_BAR, (open_, 118, 114, 117)])
    tr = the_trade(led)
    assert (tr["status"], tr["open"], tr["date"]) == ("ratat", open_, "2026-01-06") and tr["reason"]
    assert led["pending"] == []
    assert [e["type"] for e in events] == ["missed"]


@pytest.mark.parametrize("open_", [90.0, 85.0])
def test_invalidated_entry_when_the_open_is_at_or_below_the_stop(open_):
    led, events = run([SCAN_BAR, (open_, 95, 84, 92)])
    tr = the_trade(led)
    assert (tr["status"], tr["open"]) == ("invalidat", open_) and tr["reason"]
    assert [e["type"] for e in events] == ["invalidated"]


def test_pending_expires_after_five_sessions_without_a_bar():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    assert update(led, {}, {}, "2026-01-12") == []        # 5 sessions later: still waiting
    assert len(led["pending"]) == 1
    events = update(led, {}, {}, "2026-01-13")             # the 6th session
    assert [e["type"] for e in events] == ["expired"]
    assert led["pending"] == [] and the_trade(led)["status"] == "expirat"


def test_pending_expires_when_the_first_bar_comes_too_late():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    df = daily([SCAN_BAR, QUIET], index=["2026-01-05", "2026-01-13"])
    events = update(led, {SYM: df}, {SYM: "W"}, "2026-01-13")
    assert [e["type"] for e in events] == ["expired"]
    assert the_trade(led)["status"] == "expirat"


def test_a_pending_pick_waits_out_a_price_outage():
    # Yahoo is blocked for a week (every run has data_ok=False): no run proves the pick had no bar, so it does not
    # expire, as an open trade would not close; when prices come back it enters at the 01-06 open it had
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)
    for day in pd.bdate_range("2026-01-06", "2026-01-13").strftime("%Y-%m-%d"):
        assert update(led, {}, {}, day, data_ok=False) == []
    assert len(led["pending"]) == 1 and led["trades"] == []
    events = update(led, {SYM: daily([SCAN_BAR] + [QUIET] * 7)}, {SYM: "W"}, "2026-01-14")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["opened"]
    assert (tr["status"], tr["entry_date"], tr["entry"], tr["last_bar"]) == ("open", "2026-01-06", 100.0, "2026-01-14")


def test_the_picks_exchange_decides_when_its_daily_bar_is_final():
    # 'XYZ' has no suffix (a US listing by its symbol) but its row names the LSE: at 17:00 UTC the London close
    # (16:30, + 15 min) has passed while New York still trades, so the 01-06 bar is final and the pick enters
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("XYZ", c="stock_eu", cur="GBp") | {"x": "LSE"}], SCAN)
    assert led["pending"][0]["exchange"] == "LSE"
    update(led, {"XYZ": daily([SCAN_BAR, QUIET])}, {}, "2026-01-06", now="2026-01-06T17:00:00Z")
    tr = the_trade(led, "XYZ")
    assert (tr["status"], tr["entry_date"], tr["exchange"]) == ("open", "2026-01-06", "LSE")


# ------------------------------------------------------------------------------ stale symbols

def test_symbol_without_new_bars_for_more_than_five_weekdays_is_closed_and_frees_its_capital():
    # the review's OLD scenario: 80 units bought at 100 (8,000 of the 10,000), then 55 scan days without data
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("OLD", plan=TIGHT)], SCAN)
    old = daily([SCAN_BAR, CALM])
    update(led, {"OLD": old}, {}, "2026-01-06")
    assert the_trade(led, "OLD")["qty"] == 80.0
    events = []
    for i, day in enumerate(pd.bdate_range("2026-01-07", periods=55).strftime("%Y-%m-%d")):
        bars = {"OLD": old} if i % 2 else {}                     # no frame, or one with old rows only
        events += update(led, bars, {}, day, data_ok=day != "2026-01-15")     # 01-15: the fetch mostly failed
    tr = the_trade(led, "OLD")
    # 01-14 has 5 weekdays without a bar before it (01-07 .. 01-13), 01-15 has 6 but no data to judge by:
    # closed on 01-16, at min(last close 100.5, stop 98.75)
    assert exits(tr) == [("2026-01-16", 98.75, 80.0, "fara_date")]
    assert (tr["status"], tr["exit_date"], tr["r"]) == ("closed", "2026-01-16", -1.0)
    closed = [e for e in events if e["type"] == "closed"]
    assert [(e["severity"], e["why"], e["t"]) for e in closed] == [("urgent", "fara_date", "2026-01-16")]
    assert "Fără date noi de peste 5 zile - închis virtual, verifică manual" in closed[0]["title_ro"]
    assert paper.scorecard(led, None)["trades"] == 1
    # its 8,000 are free again: the next pick gets its full size
    paper.queue_picks(led, [pick("NEW", plan=TIGHT)], "2026-03-24")
    update(led, {"NEW": daily([SCAN_BAR, CALM], start="2026-03-24")}, {}, "2026-03-25")
    new = the_trade(led, "NEW")
    assert new["qty"] == pytest.approx(new["qty_ideal"]) and new["qty"] == pytest.approx(79.2)


# --------------------------------------------------------------------------------------- splits

def test_split_with_re_adjusted_history_rescales_the_trade():
    # 2:1 split: Yahoo halves the whole history; the next bar is a real +1% move
    rows = [SCAN_BAR, QUIET, (103, 120, 101, 118)]              # half sold at 115 (+75), the rest open
    led, _ = run(rows)
    before = copy.deepcopy(the_trade(led))
    assert led["equity"] == [["2026-01-07", 10075.0, 10165.0]]
    frame = pd.concat([scaled(rows, 0.5), daily([(59.3, 59.8, 59.1, 59.59)], start="2026-01-08")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert [(e["type"], e["severity"]) for e in events] == [("split", "info")]
    assert "Split ajustat" in events[0]["title_ro"]
    assert (tr["status"], tr["last_bar"], tr["last_close"]) == ("open", "2026-01-08", 59.59)
    assert (tr["entry"], tr["entry_fill"], tr["stop0"], tr["stop"], tr["t1"], tr["t2"]) == (50, 50, 45, 50, 57.5, 65)
    assert tr["plan"] == {"e": 50.0, "ea": None, "s": 45.0, "t1": 57.5, "t2": 65.0}
    assert (tr["qty"], tr["qty_open"]) == (20.0, 10.0)
    assert exits(tr) == [("2026-01-07", 57.5, 10.0, "t1")]
    assert (tr["pnl"], tr["risk_amount"], tr["costs"]) == (before["pnl"], before["risk_amount"], before["costs"])
    assert led["equity"] == [["2026-01-07", 10075.0, 10165.0], ["2026-01-08", 10075.0, 10170.9]]
    assert_plain(led)
    # t2, at the halved level, books the same money and R as without the split
    update(led, {SYM: pd.concat([frame, daily([(60, 66, 59.5, 65.5)], start="2026-01-09")])}, {SYM: "W"},
           "2026-01-09")
    tr = the_trade(led)
    assert exits(tr)[-1] == ("2026-01-09", 65.0, 10.0, "t2")
    assert tr["pnl"] == pytest.approx(225.0) and tr["r"] == pytest.approx(2.25)


def test_reverse_split_does_not_book_t2():
    led, _ = run([SCAN_BAR, QUIET])
    frame = pd.concat([scaled([SCAN_BAR, QUIET], 10.0), daily([(1022, 1035, 1015, 1030)], start="2026-01-07")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"]
    assert (tr["status"], tr["exits"], tr["qty_open"], tr["pnl"]) == ("open", [], pytest.approx(1.0), 0.0)
    assert (tr["entry"], tr["stop"], tr["t1"], tr["t2"]) == (1000.0, 900.0, 1150.0, 1300.0)


def test_unadjusted_split_gap_is_held_then_taken_as_a_real_move_after_three_weekdays():
    led, _ = run([SCAN_BAR, QUIET])                                       # last close 102
    gap = (51, 52, 50.5, 51.5)                                            # 01-07 opens at half of it
    frame = daily([SCAN_BAR, QUIET, gap, (51.5, 52, 51, 51.8), (51.8, 52.5, 51.5, 52), (52, 53, 51.5, 52.5)])
    events = update(led, {SYM: frame.iloc[:3]}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [(e["type"], e["severity"]) for e in events] == [("split_check", "urgent")]
    assert "Posibil split - verifică manual" in events[0]["title_ro"]
    assert (tr["status"], tr["last_bar"], tr["sessions"], tr["exits"]) == ("open", "2026-01-06", 1, [])
    assert tr["split_hold"] == {"bar": "2026-01-07", "since": "2026-01-07"}
    assert_plain(led)
    # retried on the next runs, still held (the same alert id, so the owner is told once)
    for n, day in ((4, "2026-01-08"), (5, "2026-01-09")):
        again = update(led, {SYM: frame.iloc[:n]}, {SYM: "W"}, day)
        assert [e["id"] for e in again] == [events[0]["id"]] and the_trade(led)["exits"] == []
    # after 3 weekdays of holding the history is still unadjusted: a real move, booked on its own bar
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-12")
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 51.0, 10.0, "gap")] and tr["split_hold"] is None
    assert [e["type"] for e in events] == ["closed"]


@pytest.mark.parametrize("bar", [
    (1022, 1035, 1015, 1030), at(1 / 10), at(3 / 2), at(2 / 3), at(20),          # ratios on the list
    at(3 / 4), at(4 / 3), at(4 / 5), at(5 / 4),                                     # 4:3 and 5:4 splits, either way
    at(1 / 50 * 1.01), at(1 / 7 * 1.01), at(15), at(25),                            # off the list, 2x or more
], ids=["x10", "1/10", "3/2", "2/3", "x20", "3/4", "4/3", "4/5", "5/4", "1/50", "1/7", "x15", "x25"])
def test_raw_split_like_gaps_are_held(bar):
    # the history is not re-adjusted yet: the bar waits, whatever level its raw prices seem to cross
    led, _ = run([SCAN_BAR, QUIET])                                       # last close 102
    events = update(led, {SYM: daily([SCAN_BAR, QUIET, bar])}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split_check"]
    assert (tr["status"], tr["exits"], tr["last_bar"], tr["qty_open"]) == ("open", [], "2026-01-06", 10.0)


@pytest.mark.parametrize("g,held", [(2 / 3 * 0.971, True), (2 / 3 * 0.969, False),
                                    (1 / 2 * 1.029, True), (1 / 2 * 1.031, False)])
def test_split_ratio_tolerance_is_three_percent(g, held):
    led, _ = run([SCAN_BAR, QUIET])
    events = update(led, {SYM: daily([SCAN_BAR, QUIET, at(g)])}, {SYM: "W"}, "2026-01-07")
    if held:
        assert [e["type"] for e in events] == ["split_check"] and the_trade(led)["exits"] == []
    else:                                                                 # a real fall through the stop
        assert [(e["type"], e["why"]) for e in events] == [("closed", "gap")]
        assert exits(the_trade(led)) == [("2026-01-07", pytest.approx(102 * g), 10.0, "gap")]


@pytest.mark.parametrize("gap", [15.0, 10.0])
def test_an_unadjusted_up_gap_is_never_booked_as_a_gain(gap):
    # a 1:15 (off the list) or 1:10 reverse split whose history Yahoo has not re-adjusted after 3 weekdays:
    # the raw open would book t2 at +143R or +92R; the rest exits at the last close instead, dated today
    led, _ = run([SCAN_BAR, QUIET])                                       # last close 102, t2 130
    later = [at(gap * k) for k in (1.0, 1.005, 1.01, 1.0)]
    frame = daily([SCAN_BAR, QUIET] + later)
    events = update(led, {SYM: frame.iloc[:3]}, {SYM: "W"}, "2026-01-07")
    assert [(e["type"], e["severity"]) for e in events] == [("split_check", "urgent")]
    assert "închid virtual restul poziției la ultima închidere" in events[0]["text_ro"]
    for n, day in ((4, "2026-01-08"), (5, "2026-01-09")):
        assert [e["type"] for e in update(led, {SYM: frame.iloc[:n]}, {SYM: "W"}, day)] == ["split_check"]
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-12")
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-12", 102.0, 10.0, "split")]
    assert (tr["status"], tr["exit_date"], tr["last_bar"], tr["split_hold"]) == ("closed", "2026-01-12",
                                                                                  "2026-01-06", None)
    assert tr["r"] == pytest.approx(0.2)
    assert [(e["type"], e["why"], e["severity"]) for e in events] == [("closed", "split", "urgent")]
    assert "Posibil split neconfirmat - închis virtual, verifică manual" in events[0]["title_ro"]
    assert f"de {int(gap)} ori ultima închidere" in events[0]["text_ro"]


@pytest.mark.parametrize("g", [1.3, 1.5])
def test_a_held_up_gap_smaller_than_a_reverse_split_is_a_real_move(g):
    # a takeover or earnings gap near 4/3 or 3/2 is held like any split-like gap, but no reverse split is that
    # small: after 3 weekdays it is booked as the real move it is (t2 at the open, +3.26R / +5.3R), not closed
    # at the last close for +0.2R. Only an up-gap of 2x or more is a reverse split's size.
    led, _ = run([SCAN_BAR, QUIET])                                       # last close 102, t2 130
    frame = daily([SCAN_BAR, QUIET] + [at(g * k) for k in (1.0, 1.005, 1.01, 1.0)])
    events = []
    for n, day in ((3, "2026-01-07"), (4, "2026-01-08"), (5, "2026-01-09")):
        events += update(led, {SYM: frame.iloc[:n]}, {SYM: "W"}, day)
    assert [e["type"] for e in events] == ["split_check"] * 3
    assert "o tratez ca pe o mișcare reală a prețului" in events[0]["text_ro"]
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-12")
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", pytest.approx(102 * g), 10.0, "t2")]
    assert tr["r"] == pytest.approx((102 * g - 100) / 10)
    assert [(e["type"], e["why"]) for e in events] == [("closed", "t2")]


def test_a_held_split_bar_is_not_closed_for_lack_of_new_bars():
    # the first run in a week sees a 1:2 gap bar (01-07) and holds it; the newer rows behind it show that the
    # symbol trades, so on 01-15 (6 weekdays after the last processed bar) the trade is not closed as
    # "fara_date" at the stop while the split check is pending
    led, _ = run([SCAN_BAR, QUIET])
    frame = daily([SCAN_BAR, QUIET, (51, 52, 50.5, 51.5)] + [(51.5, 52, 51, 51.8)] * 5)       # rows to 01-14
    events = update(led, {SYM: frame.iloc[:7]}, {SYM: "W"}, "2026-01-13")
    for day in ("2026-01-14", "2026-01-15"):
        events += update(led, {SYM: frame}, {SYM: "W"}, day)
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split_check"] * 3
    assert (tr["status"], tr["exits"], tr["split_hold"]) == ("open", [], {"bar": "2026-01-07", "since": "2026-01-13"})


def test_split_hold_counts_from_the_first_run_that_saw_the_bar():
    led, _ = run([SCAN_BAR, QUIET])
    frame = daily([SCAN_BAR, QUIET, (51, 52, 50.5, 51.5), (51.5, 52, 51, 51.8), (51.8, 52.5, 51.5, 52),
                   (52, 53, 51.5, 52.5)])
    update(led, {SYM: frame.iloc[:5]}, {SYM: "W"}, "2026-01-09")          # the first run since 01-06 is on 01-09
    assert the_trade(led)["split_hold"] == {"bar": "2026-01-07", "since": "2026-01-09"}
    assert [e["type"] for e in update(led, {SYM: frame}, {SYM: "W"}, "2026-01-12")] == ["split_check"]
    assert the_trade(led)["exits"] == []


@pytest.mark.parametrize("k", [3 / 4, 4 / 5])
def test_small_splits_with_re_adjusted_history_rescale_the_trade(k):
    # 4:3 and 5:4 splits move the history by 25 % and 20 %, more than a dividend does; the next bar is a
    # small real move, in the new units
    led, _ = run([SCAN_BAR, QUIET])
    frame = pd.concat([scaled([SCAN_BAR, QUIET], k), daily([at(1.005 * k)], start="2026-01-07")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"]
    assert (tr["status"], tr["exits"], tr["last_bar"]) == ("open", [], "2026-01-07")
    assert (tr["entry"], tr["stop"], tr["t1"], tr["qty"]) == (pytest.approx(100 * k), pytest.approx(90 * k),
                                                             pytest.approx(115 * k), pytest.approx(10 / k))
    assert tr["risk_amount"] == pytest.approx(100.0)


def test_split_check_needs_the_frames_row_dated_last_bar():
    # 01-07 took t1 and closed at 124; the next frame lacks that row (broken, so dropped): its 01-06 close of
    # 102 says nothing about a re-adjusted history
    led, _ = run([SCAN_BAR, QUIET, (103, 125, 101, 124)])
    frame = daily([SCAN_BAR, QUIET, (103, 125, 101, np.nan), (124, 126, 123, 125)])
    assert update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08") == []
    tr = the_trade(led)
    assert (tr["stop"], tr["t2"], tr["last_bar"], tr["last_close"]) == (100.0, 130.0, "2026-01-08", 125.0)


def test_a_moved_close_is_a_split_only_when_older_prices_moved_with_it():
    # the trade's stored last close is wrong (a 100x slip kept by an earlier run): the frame's close of that day
    # is 100x the stored one, but the older prices (the witness, the scan day's close) are where they were, so
    # Yahoo corrected one value: the trade takes it, unscaled, instead of a x100 rescale that turns the next bar
    # into a gap under a 9,000 stop
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    tr = the_trade(led)
    tr["last_close"], tr["marks"][-1][1] = 1.04, 1.04
    events = update(led, {SYM: daily(rows + [(104, 107, 103, 106)])}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert events == [] and "splits" not in tr
    assert (tr["status"], tr["entry"], tr["stop"], tr["t1"], tr["qty"]) == ("open", 100.0, 90.0, 115.0, 10.0)
    assert tr["marks"] == [["2026-01-06", 102.0], ["2026-01-07", 104.0], ["2026-01-08", 106.0]]
    assert led["equity"] == [["2026-01-07", 10000.0, 10040.0], ["2026-01-08", 10000.0, 10060.0]]


@pytest.mark.parametrize("bar,fixed", [((103, 112, 91, 91.5), 110.0),              # 1.202: the review's case
                                       ((103, 110, 101, 104), 104 * 1.051)])      # 1.051: just past 5 %
def test_a_corrected_close_is_taken_as_it_is_not_as_a_split(bar, fixed):
    # Yahoo corrects the 01-07 close while every older price stays where it was: the trade takes the corrected
    # close as its last close and last mark, unscaled. Rescaled as a re-adjusted history, by 1.202 its stop would sit
    # at 108.2 and the 01-08 dip to 108 would book a -1R stop; by 1.051 every level would sit 5.1 % higher (the
    # witness did not move, so it confirms no re-adjustment)
    led, _ = run([SCAN_BAR, QUIET, bar])
    events = update(led, {SYM: daily([SCAN_BAR, QUIET, bar[:3] + (fixed,), (110, 112, 108, 111)])}, {SYM: "W"},
                    "2026-01-08")
    tr = the_trade(led)
    assert events == [] and "splits" not in tr
    assert (tr["status"], tr["entry"], tr["stop"], tr["t1"], tr["t2"], tr["qty"]) == ("open", 100.0, 90.0, 115.0,
                                                                                       130.0, 10.0)
    assert tr["marks"] == [["2026-01-06", 102.0], ["2026-01-07", fixed], ["2026-01-08", 111.0]]


def test_a_small_dividend_re_adjustment_leaves_the_trade_as_it_is():
    # an ordinary 2 % dividend re-adjusts the older history by 0.98, within the 5 %: the trade keeps its prices and
    # its last close, and the ex-date's drop is a move of the price it holds
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    before = copy.deepcopy(the_trade(led))
    frame = pd.concat([scaled(rows, 0.98), daily([(102, 103, 101, 102.5)], start="2026-01-08")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert events == [] and "splits" not in tr
    assert [tr[k] for k in ("entry", "stop", "t1", "qty")] == [before[k] for k in ("entry", "stop", "t1", "qty")]
    assert tr["marks"] == before["marks"] + [["2026-01-08", 102.5]]


def test_a_small_dividend_with_a_revised_last_close_is_still_left_as_the_ex_date_s_drop():
    # a 4 % dividend re-adjusts the history by 0.96 while the same fetch revises the 01-07 close down by 2 %: that
    # close moved by 0.9408, past 5 %, but the history itself (the witness) moved by 4 %, a dividend left as the
    # ex-date's drop. The trade keeps its levels and takes the revised close
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    revised = rows[:2] + [(103, 106, 101, 101.92)]
    frame = pd.concat([scaled(revised, 0.96), daily([(98, 99, 97, 98.5)], start="2026-01-08")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert events == [] and "splits" not in tr
    assert (tr["entry"], tr["stop"], tr["qty"], tr["pnl"], tr["exits"]) == (100.0, 90.0, 10.0, 0.0, [])
    assert tr["marks"] == [["2026-01-06", 102.0], ["2026-01-07", pytest.approx(101.92 * 0.96)], ["2026-01-08", 98.5]]


def test_a_large_dividend_is_reinvested_net_of_the_dividend_tax():
    # the review's case: a 7 % dividend (3.50 on a 50.00 close) re-adjusts the history by 0.93, so the trade is
    # rescaled as a reinvested dividend. A holder from the 49 entry, stop 48, flat at 46.50 to the 20th session kept
    # the dividend less the 16 % tax: (46.50 - 49 + 3.50 x 0.84) / 1 = +0.44R at best. Reinvested gross it was +1R;
    # the tax on the position at the 50.00 close (16 % x 7 % x 5,000 = 56) is a cost of the trade
    assert config.PAPER_DIVIDEND_TAX_PCT == 16
    plan = {"e": 49.0, "ea": None, "s": 48.0, "t1": 52.0, "t2": 54.0}
    raw = [(49, 49.2, 48.8, 49), (49, 49.6, 48.9, 49.5), (49.5, 50.2, 49.3, 50.0)]       # scan, entry, cum-date
    ex = [(46.5, 46.9, 46.2, 46.5)] + [(46.5, 46.8, 46.3, 46.5)] * 17                      # 01-08 .. 02-02
    f = 1 - 3.5 / 50.0
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("SNP.RO", plan=plan, c="stock_ro", cur="RON")], SCAN)
    events = []
    for i in range(1, len(raw) + len(ex)):
        df = daily(raw[:i + 1]) if i < 3 else pd.concat([scaled(raw, f), daily(ex[:i - 2], start="2026-01-08")])
        events += update(led, {"SNP.RO": df}, {}, day_of(df))
    tr = the_trade(led, "SNP.RO")
    assert (tr["status"], tr["exit_date"], tr["sessions"]) == ("closed", "2026-02-02", 20)
    assert tr["r"] == pytest.approx(0.44) and tr["r"] <= 0.44 + 1e-9
    assert (tr["pnl"], tr["costs"]) == (pytest.approx(44.0), pytest.approx(56.0))
    assert tr["exits"][0] == {"t": "2026-01-08", "px": pytest.approx(46.5), "qty": 0.0, "why": "impozit_dividend",
                              "fee": pytest.approx(56.0)}
    assert [(t, why) for t, _, _, why in exits(tr)] == [("2026-01-08", "impozit_dividend"), ("2026-02-02", "timp")]
    [split] = [e["text_ro"] for e in events if e["type"] == "split"]
    assert "impozitul de 16% pe dividend, adică 56,00 €" in split
    assert dict((d, r) for d, r, _ in led["equity"])["2026-01-08"] == 9944.0      # the tax is paid on the ex-date
    assert_plain(led)


@pytest.mark.parametrize("tax_pct,r,tax,marked", [(16, 1.44, 56.0, 10144.0), (0, 2.0, 0.0, 10200.0)])
def test_a_reinvested_dividend_gives_up_its_gain_above_the_reinvestment_price(monkeypatch, tax_pct, r, tax, marked):
    # the review's 7 % dividend on a price-up path: from the 46.50 ex-date open the price climbs to 47.50 and stays
    # there to the 20th session. The rescale reinvests the whole dividend at 46.50, the history's price of the day
    # before the ex-date, which no order gets, so the shares it bought give up their gain above it: the trade books
    # what a holder who kept the dividend as cash got, 47.50 - 49 + 3.50 x 0.84 = +1.44R, under the best real outcome
    # (the net dividend reinvested at the 46.50 open: (1 + 2.94 / 46.50) x 47.50 - 49 = +1.503R). Reinvested gross,
    # with the tax paid in cash, it booked +1.515R. Without a tax the rule is the same: +2R, the dividend kept as cash
    monkeypatch.setattr(config, "PAPER_DIVIDEND_TAX_PCT", tax_pct)
    plan = {"e": 49.0, "ea": None, "s": 48.0, "t1": 52.0, "t2": 54.0}
    raw = [(49, 49.2, 48.8, 49), (49, 50.8, 48.9, 50.5), (50.5, 50.9, 49.8, 50.0)]       # scan, entry, cum-date
    ex = [(46.5, 47.6, 46.2, 47.5)] + [(47.5, 47.8, 47.2, 47.5)] * 17                      # 01-08 .. 02-02
    f = 1 - 3.5 / 50.0
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("SNP.RO", plan=plan, c="stock_ro", cur="RON")], SCAN)
    events = []
    for i in range(1, len(raw) + len(ex)):
        df = daily(raw[:i + 1]) if i < 3 else pd.concat([scaled(raw, f), daily(ex[:i - 2], start="2026-01-08")])
        events += update(led, {"SNP.RO": df}, {}, day_of(df))
    tr = the_trade(led, "SNP.RO")
    assert (tr["status"], tr["exit_date"]) == ("closed", "2026-02-02")
    assert tr["r"] == pytest.approx(r) and tr["r"] <= (1 + 3.5 * (1 - tax_pct / 100) / 46.5) * 47.5 - 49
    assert tr["reinvested"] == [["2026-01-08", pytest.approx(0.07), pytest.approx(46.5)]]
    # the 7.53 given up rides on the exit's fee; it is no cost, so the costs are the tax alone
    assert (tr["exits"][-1]["fee"], tr["pnl"], tr["costs"]) == (pytest.approx(7 / 0.93), pytest.approx(r * 100),
                                                                 pytest.approx(tax))
    # marked to market, the trade is the cash holder's from the ex-date on (47.50 - 49 + 2.94 a share: 10,144); the
    # days before it keep their marks (the 01-06 close of 50.50: 10,150)
    equity = {d: m for d, _, m in led["equity"]}
    assert (equity["2026-01-06"], equity["2026-01-07"], equity["2026-01-08"]) == (10150.0, 10100.0, marked)
    [split] = [e["text_ro"] for e in events if e["type"] == "split"]
    assert "nu aduce câștig peste prețul de reinvestire, 46,50" in split
    assert_plain(led)


def test_a_later_split_moves_the_reinvestment_price_with_the_trade():
    # the same dividend, then a 2:1 split on 01-12: the reinvestment price is halved with the rest of the trade
    # (23.25), so the reinvested shares still give up their gain above it and the trade books the same +1.44R
    plan = {"e": 49.0, "ea": None, "s": 48.0, "t1": 52.0, "t2": 54.0}
    raw = [(49, 49.2, 48.8, 49), (49, 50.8, 48.9, 50.5), (50.5, 50.9, 49.8, 50.0),           # 01-05 .. 01-07
           (46.5, 47.6, 46.2, 47.5), (47.5, 47.8, 47.2, 47.5)]                               # 01-08 (ex), 01-09
    raw += [(23.75, 23.9, 23.6, 23.75)] * 16                                                 # 01-12 (2:1) .. 02-02
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("SNP.RO", plan=plan, c="stock_ro", cur="RON")], SCAN)
    for i in range(1, len(raw)):
        rows = [tuple(p * (0.93 if j < 3 <= i else 1.0) * (0.5 if j < 5 <= i else 1.0) for p in r)
                for j, r in enumerate(raw[:i + 1])]                                         # the history Yahoo shows
        update(led, {"SNP.RO": daily(rows)}, {}, day_of(daily(rows)))
    tr = the_trade(led, "SNP.RO")
    assert [k for _, k in tr["splits"]] == [pytest.approx(0.93), pytest.approx(0.5)]
    assert tr["reinvested"] == [["2026-01-08", pytest.approx(0.07), pytest.approx(23.25)]]
    assert (tr["status"], tr["exit_date"]) == ("closed", "2026-02-02") and tr["r"] == pytest.approx(1.44)


def test_a_dividend_tax_after_an_intraday_fill_keeps_the_exits_in_time_order():
    # intraday took t1 on the ex-date of a 7 % dividend (15m prices are not re-adjusted for one); the deep job after
    # the close rescales the rest as a reinvested dividend. The tax, on the half still held (16 % of 7.14 x 5), is
    # dated that session, so it goes before the session's 15m fill
    plan = {"e": 100.0, "ea": None, "s": 90.0, "t1": 104.0, "t2": 120.0}
    led, _ = run([SCAN_BAR, QUIET], plan=plan)                               # last close 102
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(95, 101, 94.5, 100.8), (100.8, 105, 100.6, 104.5),
                                                          (104.5, 105, 104, 104.5)]})
    assert [e["type"] for e in paper.update_intraday(led, {SYM: frame}, now=LATE)] == ["t1"]
    frame = pd.concat([scaled([SCAN_BAR, QUIET], 1 - 7.14 / 102), daily([(95, 105, 94.5, 104.5)], start="2026-01-07")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"] and tr["status"] == "open"
    assert [(t, why) for t, _, _, why in exits(tr)] == [("2026-01-07", "impozit_dividend"),
                                                        ("2026-01-07T14:45:00Z", "t1")]
    assert tr["exits"][0]["fee"] == pytest.approx(0.16 * 7.14 * 5)


def test_an_upward_re_adjustment_off_the_split_ratios_books_no_dividend_tax():
    # older prices moved up by 8 %, off every split ratio: no dividend moves the history up, so nothing is charged,
    # and nothing is credited either (16 % x (1 - 1.08) of the position would be a gain)
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    frame = pd.concat([scaled(rows, 1.08), daily([(112, 113, 111, 112.5)], start="2026-01-08")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"]
    assert (tr["status"], tr["exits"], tr["pnl"], tr["costs"]) == ("open", [], 0.0, 0.0)
    assert "impozit" not in events[0]["text_ro"]


def test_a_re_adjustment_rescales_by_the_witness_and_keeps_the_last_close_s_revision():
    # a 2:1 split re-adjusts the history by 0.5 and the same fetch revises the 01-07 close (104 on its day, 106.08
    # final): that close moved by 0.51, within 3 % of the witness's 0.5, so it is a split, and the 01-08 bar, in the
    # new units, is no gap under the old stop of 90. The trade is rescaled by the history's 0.5 (by 0.51 its levels
    # would sit 2 % off the new units) and takes the revised close as a corrected one
    rows = [SCAN_BAR, QUIET, (103, 108, 101, 104)]
    led, _ = run(rows)
    revised = rows[:2] + [(103, 108, 101, 106.08)]
    frame = pd.concat([scaled(revised, 0.5), daily([(52, 53, 51.5, 52.5)], start="2026-01-08")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"] and tr["splits"] == [["2026-01-08", 0.5]]
    assert (tr["status"], tr["exits"], tr["stop"], tr["qty"], tr["last_close"]) == ("open", [], 45.0, 20.0, 52.5)
    assert tr["marks"] == [["2026-01-06", 51.0], ["2026-01-07", 53.04], ["2026-01-08", 52.5]]


def test_a_close_corrected_after_a_small_dividend_is_no_re_adjustment():
    # the review's case: a 4 % dividend goes ex on 01-08 (the history moves by 0.96, left as the ex-date's drop), then
    # the 01-13 close shown at 110.24 is corrected to 104.00 the next day. The trade's own closes from before 01-08
    # still sit 4 % over the frame's, close enough to the correction's 0.9434 to pass for a re-adjustment of the
    # history; the witness, taken from the previous run's frame, already holds the dividend and did not move
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 115.0, "t2": 130.0}
    base = [(100, 100.5, 99.5, 100), (100, 101, 99, 100.5), (100.5, 101.5, 100, 101)]    # scan, entry, cum-date
    f = 1 - 4.04 / 101.0
    later = [(97, 97.8, 96.5, 97.2), (97.2, 98, 96.8, 97.5), (97.5, 99, 97, 98.5),         # 01-08 (ex) .. 01-12
             (98.5, 104.5, 98, 104.0), (104, 105, 103.5, 104.5), (104.5, 105.5, 104, 105)]  # 01-13 .. 01-15
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(plan=plan)], SCAN)
    events = []
    for i in range(1, 9):
        rows = base[:i + 1] if i < 3 else [tuple(p * f for p in r) for r in base] + later[:i - 2]
        if i == 6:
            rows[6] = tuple(p * 1.06 for p in later[3])                                  # 01-13 on its own day
        events += update(led, {SYM: daily(rows)}, {SYM: "W"}, day_of(daily(rows)))
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["opened"] and "splits" not in tr
    assert (tr["status"], tr["entry"], tr["stop"], tr["t1"], tr["qty"]) == ("open", 100.0, 95.0, 115.0, 20.0)
    assert tr["marks"][5:] == [["2026-01-13", 104.0], ["2026-01-14", 104.5], ["2026-01-15", 105.0]]


def test_a_correction_of_several_recent_rows_is_no_re_adjustment():
    # the 01-07 and 01-08 rows came 6 % too high and are corrected on 01-09: the last close and the trade's 01-07
    # close move together by 1 / 1.06, which the trade's own closes took for a re-adjusted history; the witness,
    # older than the rows a correction touches, stays where it was
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104), (104, 107, 103, 106)]
    high = rows[:2] + [tuple(p * 1.06 for p in r) for r in rows[2:]]
    led, _ = run(high[:3])
    update(led, {SYM: daily(high)}, {SYM: "W"}, "2026-01-08")
    events = update(led, {SYM: daily(rows + [(106, 107, 105, 106.5)])}, {SYM: "W"}, "2026-01-09")
    tr = the_trade(led)
    assert events == [] and "splits" not in tr
    assert (tr["status"], tr["entry"], tr["stop"], tr["qty"]) == ("open", 100.0, 90.0, 10.0)
    assert tr["marks"][-2:] == [["2026-01-08", 106.0], ["2026-01-09", 106.5]]


def test_a_re_adjustment_first_seen_without_the_last_bar_s_row_is_confirmed_on_the_next_run():
    # a 2:1 split shows on 01-08 in a frame whose 01-07 row is broken (dropped): nothing to compare, and the 01-08 bar,
    # at half the last close, is held. The witness keeps the close it had, so when the 01-07 row is back on 01-09 the
    # history's move is still seen and the trade is rescaled; a witness taken from the 01-08 frame would have already
    # moved, the split would pass for a corrected close and the held bar would be a gap under the old stop (-4.8R)
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    later = [(52, 53, 51.5, 52.5), (52.5, 53.5, 52, 53)]
    broken = scaled(rows, 0.5)
    broken.iloc[2, 3] = np.nan
    events = update(led, {SYM: pd.concat([broken, daily(later[:1], start="2026-01-08")])}, {SYM: "W"}, "2026-01-08")
    assert [e["type"] for e in events] == ["split_check"]
    events = update(led, {SYM: pd.concat([scaled(rows, 0.5), daily(later, start="2026-01-08")])}, {SYM: "W"},
                    "2026-01-09")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"] and tr["splits"] == [["2026-01-09", 0.5]]
    assert (tr["status"], tr["exits"], tr["stop"], tr["qty"], tr["last_bar"]) == ("open", [], 45.0, 20.0, "2026-01-09")


def test_a_trade_keeps_a_witness_from_each_run_s_frame():
    # the witness is the close of the last session before the entry as the latest frame shows it, so a re-adjustment
    # of 5 % or less (an ordinary dividend) is absorbed into it
    rows = [SCAN_BAR, QUIET, (103, 106, 101, 104)]
    led, _ = run(rows)
    assert the_trade(led)["witness"] == ["2026-01-05", 100.0]
    later = [(102, 103, 101, 102.5), (102.5, 104, 102, 103)]
    update(led, {SYM: pd.concat([scaled(rows, 0.98), daily(later[:1], start="2026-01-08")])}, {SYM: "W"},
           "2026-01-08")
    assert the_trade(led)["witness"] == ["2026-01-05", pytest.approx(98.0)]
    # a trade stored before witnesses were kept takes one on its first run
    del the_trade(led)["witness"]
    update(led, {SYM: pd.concat([scaled(rows, 0.98), daily(later, start="2026-01-08")])}, {SYM: "W"}, "2026-01-09")
    tr = the_trade(led)
    assert (tr["witness"], tr["last_bar"]) == (["2026-01-05", pytest.approx(98.0)], "2026-01-09")
    assert_plain(led)


def test_a_filled_in_entry_open_still_confirms_a_re_adjusted_history():
    # the entry day reported an open far under its low (80 / 95), so the entry was the scan close clipped into the
    # bar (100). A 2:1 split then halves the history; the trade has no older close yet, but its witness (the scan
    # day's close) moved by the same 0.5: a split, not a corrected close (which would turn the 01-07 bar, in the
    # new units, into a gap under the old stop of 90)
    rows = [SCAN_BAR, (80, 104, 95, 102)]
    led, _ = run(rows)
    assert (the_trade(led)["entry"], the_trade(led)["marks"]) == (100.0, [["2026-01-06", 102.0]])
    frame = pd.concat([scaled(rows, 0.5), daily([(51, 52, 50.5, 51.5)], start="2026-01-07")])
    events = update(led, {SYM: frame}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"]
    assert (tr["status"], tr["exits"], tr["entry"], tr["stop"], tr["qty"]) == ("open", [], 50.0, 45.0, 20.0)


def test_a_bonus_share_issue_rescales_the_trade_instead_of_booking_a_loss():
    # Banca Transilvania's yearly free shares, which Yahoo files as a split (1.148 on 18.07.2024): the history moves
    # by 1/1.148, 12.9 %, less than a split's. Read as a real fall it was a gap through the 5 % stop (-2.40R, 240 EUR,
    # first on the radar's 15m bars), while a holder lost nothing, getting 14.8 % more shares
    k = 1 / 1.148
    plan = {"e": 30.0, "ea": None, "s": 28.5, "t1": 32.0, "t2": 34.0}
    rows = [(30.0, 30.2, 29.8, 30.0), (30.0, 30.4, 29.9, 30.2), (30.2, 30.5, 30.0, 30.3)]       # 07-15 .. 07-17
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("TLV.RO", plan=plan, c="stock_ro", cur="RON")], "2024-07-15")
    update(led, {"TLV.RO": daily(rows, start="2024-07-15")}, {}, "2024-07-17")
    tr = the_trade(led, "TLV.RO")
    qty = tr["qty"]
    # the radar on the ex-date: the 15m history of 07-17 is already in the new units, and 07-18 trades quietly
    # there; the 15m prices sit 12.9 % from the last close, so the session is left to the daily pass
    q = 30.3 * k
    feed = pd.concat([bars15("2024-07-17 07:00", [(q, q * 1.001, q * 0.999, q)] * 31),       # 10:00 .. 17:30 local
                      bars15("2024-07-18 07:00", [(q, q * 1.002, q * 0.998, q * 1.001)] * 9)])
    assert paper.update_intraday(led, {"TLV.RO": feed}, now="2024-07-18T09:20:00Z") == []
    assert (tr["status"], tr["exits"], tr["last_intra"]) == ("open", [], None)
    # the deep job after the close: the older closes moved with the last one, so the trade is rescaled. 1.148 is no
    # split ratio, so the move might be a dividend: it pays the 16 % dividend tax on the 12.9 %, a phantom tax for a
    # bonus issue (41.67, -0.42R), and the free shares give up their gain above the 07-17 close (a phantom cost too:
    # 1.30 marked at the 07-18 close, 0.5 % higher); both err on the safe side
    frame = pd.concat([scaled(rows, k, start="2024-07-15"),
                       daily([(q, q * 1.007, q * 0.997, q * 1.005)], start="2024-07-18")])
    events = update(led, {"TLV.RO": frame}, {}, "2024-07-18")
    assert [(e["type"], e["severity"]) for e in events] == [("split", "info")]
    assert "emisiune de acțiuni gratuite" in events[0]["text_ro"]
    tax = 0.16 * (1 - k) * 30.3 * qty
    assert (tr["status"], tr["last_bar"], tr["pnl"], tr["costs"]) == ("open", "2024-07-18", pytest.approx(-tax),
                                                                       pytest.approx(tax))
    assert exits(tr) == [("2024-07-18", pytest.approx(30.3 * k), 0.0, "impozit_dividend")]
    assert tax == pytest.approx(41.67, abs=0.005)
    assert (tr["entry"], tr["stop"], tr["qty"]) == (pytest.approx(30 * k), pytest.approx(28.5 * k),
                                                   pytest.approx(qty * 1.148))
    assert tr["reinvested"] == [["2024-07-18", pytest.approx(1 - k), pytest.approx(30.3 * k)]]
    given_up = (1 - k) * qty * 30.3 * 0.005
    assert given_up == pytest.approx(1.30, abs=0.005)
    assert led["equity"] == [["2024-07-17", 10000.0, 10020.0],
                             ["2024-07-18", pytest.approx(10000.0 - tax, abs=0.005),
                              pytest.approx(10030.1 - tax - given_up, abs=0.01)]]


def test_a_last_bar_re_fetched_in_the_wrong_unit_is_no_corrected_close():
    # a later fetch returns the 01-07 row of a London share with every price x100, consistent within itself: no
    # older price moved, but neither is it a correction, being 100x the frame's own 01-06 close. Taken as the last
    # close (10,300), each next bar looked like a 1:100 split (urgent alerts, held for 3 weekdays) and the 10,300
    # mark put the mark-to-market drawdown at -91 % for good; the trade keeps its last close of 103 instead
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("SHEL.L", c="stock_eu", cur="GBp")], SCAN)
    good = daily([SCAN_BAR, QUIET, (102, 105, 101, 103)])
    update(led, {"SHEL.L": good}, {}, "2026-01-07")
    slip = good.copy()
    slip.iloc[-1, :4] = slip.iloc[-1, :4].to_numpy() * 100
    events, rows = [], []
    for day in pd.bdate_range("2026-01-08", periods=4).strftime("%Y-%m-%d"):
        rows.append((103, 105, 102, 104))
        events += update(led, {"SHEL.L": pd.concat([slip, daily(rows, start="2026-01-08")])}, {}, day)
    tr = the_trade(led, "SHEL.L")
    assert events == []
    assert (tr["status"], tr["last_bar"], tr["last_close"], tr["sessions"]) == ("open", "2026-01-13", 104.0, 6)
    assert tr["marks"][:3] == [["2026-01-06", 102.0], ["2026-01-07", 103.0], ["2026-01-08", 104.0]]
    assert paper.scorecard(led, None)["max_dd_mtm_pct"] == 0.0


def test_held_split_is_released_when_the_history_gets_adjusted():
    led, _ = run([SCAN_BAR, QUIET])
    update(led, {SYM: daily([SCAN_BAR, QUIET, (51, 52, 50.5, 51.5)])}, {SYM: "W"}, "2026-01-07")   # held
    adjusted = pd.concat([scaled([SCAN_BAR, QUIET], 0.5), daily([(51, 52, 50.5, 51.5)], start="2026-01-07")])
    events = update(led, {SYM: adjusted}, {SYM: "W"}, "2026-01-08")
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["split"]
    assert (tr["status"], tr["last_bar"], tr["split_hold"], tr["stop"], tr["qty"]) == ("open", "2026-01-07", None,
                                                                                       45.0, 20.0)


def test_old_trade_without_last_close_takes_it_from_the_first_frame():
    led, _ = run([SCAN_BAR, QUIET])
    tr = the_trade(led)
    del tr["last_close"], tr["marks"]                                    # as the earlier ledger format stored it
    events = update(led, {SYM: daily([SCAN_BAR, QUIET, (51, 52, 50.5, 51.5)])}, {SYM: "W"}, "2026-01-07")
    assert [e["type"] for e in events] == ["split_check"]
    tr = the_trade(led)
    assert tr["last_close"] == 102.0 and tr["marks"] == [["2026-01-06", 102.0]]
    assert led["equity"][0] == ["2026-01-06", 10000.0, 10020.0]         # marked at that close, not the entry


# ------------------------------------------------------------------------------------- costs

def test_round_trip_costs_foreign_currency_vs_account_currencies(monkeypatch):
    costs_on(monkeypatch)
    df = daily([SCAN_BAR, (100, 104, 98, 100), (100, 103, 99, 101)])
    results = {}
    for cls, cur in (("stock_eu", "CHF"), ("stock_us", "USD"), ("stock_eu", "EUR")):
        led = paper.new_ledger()
        paper.queue_picks(led, [pick(c=cls, cur=cur)], SCAN)
        opened = update(led, {SYM: df.iloc[:2]}, {SYM: "S"}, "2026-01-06")[0]
        update(led, {SYM: df}, {SYM: "W"}, "2026-01-07")                 # out at the unchanged price, 100
        tr = the_trade(led)
        assert tr["entry"] == 100.0 and tr["qty"] == 10.0 and tr["risk_amount"] == 100.0   # raw plan
        results[cur] = (tr, opened)
    chf, chf_opened = results["CHF"]
    assert chf["cost_pct"] == pytest.approx(0.65)                      # 0.15 spread + 0.5 conversion fee
    assert chf["entry_fill"] == pytest.approx(100.65) and chf["exits"][0]["px"] == pytest.approx(99.35)
    assert chf["pnl"] == pytest.approx(-13.0) and chf["r"] == pytest.approx(-0.13)
    assert chf["costs"] == pytest.approx(13.0)
    assert "100,65" in chf_opened["text_ro"] and "0,65%" in chf_opened["text_ro"]
    usd, _ = results["USD"]                                            # the USD sub-account: no conversion
    assert usd["cost_pct"] == pytest.approx(0.1) and usd["pnl"] == pytest.approx(-2.0)
    eur, _ = results["EUR"]
    assert eur["cost_pct"] == pytest.approx(0.15)
    assert eur["pnl"] == pytest.approx(-3.0) and eur["r"] == pytest.approx(-0.03)
    assert eur["pnl"] / (eur["qty"] * eur["entry_fill"]) == pytest.approx(-0.003, abs=2e-5)   # about -0.3%


@pytest.mark.parametrize("cls,cur,cost", [("stock_us", "USD", 0.1), ("stock_eu", "EUR", 0.15),
                                          ("stock_eu", "CHF", 0.65), ("stock_ro", "RON", 0.9),
                                          ("etf", "GBp", 0.6), ("etf", "EUR", 0.1), ("etf", "USD", 0.1),
                                          ("crypto", "USD", 0.4), ("stock_eu", None, 0.65),
                                          ("forex", "JPY", 0.03), ("commodity", "USX", 0.1), ("index", "JPY", 0.05)])
def test_per_side_cost_by_class_and_currency(monkeypatch, cls, cur, cost):
    # the conversion fee is for stocks and ETFs bought as real securities: CFDs on forex, commodities and indices
    # quoted in other currencies (JPY, USX, ...) do not pay it
    costs_on(monkeypatch)
    led, _ = run([SCAN_BAR, QUIET], cls=cls, cur=cur)           # an unknown currency counts as foreign
    assert the_trade(led)["cost_pct"] == pytest.approx(cost)


@pytest.mark.parametrize("sym,cls,cur,tax", [
    ("SHEL.L", "stock_eu", "GBp", 0.5), ("MC.PA", "stock_eu", "EUR", 0.4), ("ENI.MI", "stock_eu", "EUR", 0.1),
    ("SAN.MC", "stock_eu", "EUR", 0.2), ("SAP.DE", "stock_eu", "EUR", 0.0), ("ISF.L", "etf", "GBp", 0.0),
    ("CAC.PA", "etf", "EUR", 0.0), ("AAPL", "stock_us", "USD", 0.0)])
def test_buy_tax_on_real_shares_by_market(monkeypatch, sym, cls, cur, tax):
    monkeypatch.setattr(config, "PAPER_BUY_TAX_PCT", dict(REAL_BUY_TAX_PCT))     # the tax alone, no other cost
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(sym, c=cls, cur=cur)], SCAN)
    df = daily([SCAN_BAR, QUIET, (100, 101, 99, 100)])
    opened = update(led, {sym: df.iloc[:2]}, {sym: "S"}, "2026-01-06")[0]
    update(led, {sym: df}, {sym: "W"}, "2026-01-07")                    # sold at the 100 open: no tax on the sale
    tr = the_trade(led, sym)
    assert tr["tax_pct"] == tax and tr["entry_fill"] == pytest.approx(100 * (1 + tax / 100))
    assert exits(tr) == [("2026-01-07", 100.0, 10.0, "verdict")]
    assert tr["pnl"] == pytest.approx(-10 * tax) and tr["costs"] == pytest.approx(10 * tax)
    assert ("taxă" in opened["text_ro"]) == (tax > 0)


def test_buy_tax_comes_on_top_of_the_per_side_cost(monkeypatch):
    costs_on(monkeypatch)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("MC.PA", c="stock_eu", cur="EUR")], SCAN)
    update(led, {"MC.PA": daily([SCAN_BAR, QUIET])}, {}, "2026-01-06")
    tr = the_trade(led, "MC.PA")
    assert (tr["cost_pct"], tr["tax_pct"]) == (pytest.approx(0.15), pytest.approx(0.4))
    assert tr["entry_fill"] == pytest.approx(100 * (1 + 0.0015 + 0.004))
    assert tr["costs"] == pytest.approx(10 * 100 * 0.0055)


def test_crypto_pays_a_holding_cost_for_every_night(monkeypatch):
    costs_on(monkeypatch)                                                   # 0.4 % per side: entry fill 100.4
    night = REAL_CRYPTO_DAY_PCT / 100                                       # of the entry fill, per unit and night
    days = pd.date_range("2026-01-05", "2026-01-12")                       # crypto trades every calendar day
    above = (114, 118, 110, 115)
    rows = [SCAN_BAR, QUIET, QUIET, (103, 116, 101, 114), above, above, above, (121, 131, 119, 128)]
    df = daily(rows, index=days)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    events = update(led, {SYM: df.iloc[:5]}, {SYM: "W"}, "2026-01-09")
    tr = the_trade(led)
    # XTB's swap table of 07.12.2026: a crypto CFD long pays 0.097222 % a night (about 35.5 % a year)
    assert tr["day_pct"] == REAL_CRYPTO_DAY_PCT == 0.097222 and "costă 0,1% din valoarea ei" in events[0]["text_ro"]
    assert tr["entry_fill"] == pytest.approx(100.4)
    # the half sold at t1 on 01-08 was held 2 nights; on 01-09 the open half, marked at the 115 close net of
    # the selling cost, has 3 nights of holding cost accrued: night x 100.4 x 5 x 3
    realised = 5 * (115 * 0.996 - 100.4) - night * 100.4 * 5 * 2
    marked = realised + 5 * (115 * 0.996 - 100.4) - night * 100.4 * 5 * 3
    assert led["equity"] == [["2026-01-09", round(10000 + realised, 2), round(10000 + marked, 2)]]
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-12")
    tr = the_trade(led)
    assert [(t, px, why) for t, px, _, why in exits(tr)] == [("2026-01-08", pytest.approx(115 * 0.996), "t1"),
                                                              ("2026-01-12", pytest.approx(130 * 0.996), "t2")]
    # 2 nights for the half sold on 01-08, 6 for the rest, valued at the 100.4 entry fill
    fees = [night * 100.4 * 5 * 2, night * 100.4 * 5 * 6]
    assert [x["fee"] for x in tr["exits"]] == [pytest.approx(fees[0]), pytest.approx(fees[1])]
    pnl = 5 * (115 * 0.996 - 100.4) + 5 * (130 * 0.996 - 100.4) - sum(fees)
    assert tr["pnl"] == pytest.approx(pnl) and tr["r"] == pytest.approx(pnl / 100)
    assert tr["costs"] == pytest.approx(100 * 0.004 * 10 + (115 + 130) * 0.004 * 5 + sum(fees))
    assert led["equity"][-1] == ["2026-01-12", round(10000 + pnl, 2), round(10000 + pnl, 2)]
    assert_plain(led)


def test_costs_lower_pnl_and_r_on_t1_then_t2(monkeypatch):
    costs_on(monkeypatch)
    rows = [SCAN_BAR, QUIET, (103, 116, 101, 114), (114, 125, 105, 120), (121, 131, 119, 128)]
    led, _ = run(rows, cls="etf", cur="GBp")                     # 0.1 spread + 0.5 conversion fee per side
    tr = the_trade(led)
    assert [(t, why) for t, _, _, why in exits(tr)] == [("2026-01-07", "t1"), ("2026-01-09", "t2")]
    assert [x["px"] for x in tr["exits"]] == [pytest.approx(115 * 0.994), pytest.approx(130 * 0.994)]
    assert tr["pnl"] == pytest.approx(5 * (114.31 - 100.6) + 5 * (129.22 - 100.6))   # 211.65 instead of 225
    assert tr["r"] == pytest.approx(2.1165)
    assert tr["costs"] == pytest.approx(6.0 + 3.45 + 3.9)
    assert led["equity"] == [["2026-01-09", 10211.65, 10211.65]]
    assert paper.scorecard(led, None)["costs_total"] == pytest.approx(13.35)


# ------------------------------------------------------------------------------- capital cap

def test_entries_are_sized_down_or_refused_when_capital_runs_out():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("A", plan=TIGHT), pick("B", plan=TIGHTER), pick("C", plan=TIGHT)], SCAN)
    df = daily([SCAN_BAR, CALM])
    events = update(led, {s: df for s in "ABC"}, {}, "2026-01-06")
    a, b, c = (the_trade(led, s) for s in "ABC")
    assert (a["qty"], a["qty_ideal"], a["risk_amount"]) == (80.0, 80.0, 100.0)    # 8,000 of 10,000
    assert b["status"] == "fara_capital"                                          # 2,000 buys 20 of 100: < 25%
    assert b["reason"] == "Capital insuficient: prea multe poziții deschise"
    assert (c["status"], c["qty"], c["qty_ideal"]) == ("open", 20.0, 80.0)        # 20 of 80: exactly 25%
    assert c["risk_amount"] == pytest.approx(25.0)
    assert [e["type"] for e in events] == ["opened", "no_capital", "opened"]
    assert "redusă la 25%" in events[2]["text_ro"]
    assert paper.scorecard(led, None)["skipped"]["fara_capital"] == 1


def test_capital_cap_is_order_independent_and_freed_by_earlier_exits():
    a = daily([SCAN_BAR, CALM, (100, 101, 98, 98.5), CALM])           # A: opens 01-06, stopped 01-07 (-100)
    d = daily([SCAN_BAR, CALM, CALM], start="2026-01-06")            # D: queued 01-06, opens 01-07
    e = daily([SCAN_BAR, CALM], start="2026-01-07")                  # E: queued 01-07, opens 01-08
    bars = {"A": a, "D": d, "E": e}

    def upto(day):
        return {s: f[f.index <= day] for s, f in bars.items()}

    step = paper.new_ledger()
    paper.queue_picks(step, [pick("A", plan=TIGHT)], SCAN)
    update(step, upto("2026-01-06"), {}, "2026-01-06")
    paper.queue_picks(step, [pick("D", plan=TIGHT)], "2026-01-06")
    update(step, upto("2026-01-07"), {}, "2026-01-07")
    paper.queue_picks(step, [pick("E", plan=TIGHT)], "2026-01-07")
    update(step, upto("2026-01-08"), {}, "2026-01-08")

    batch = paper.new_ledger()
    paper.queue_picks(batch, [pick("A", plan=TIGHT)], SCAN)
    paper.queue_picks(batch, [pick("D", plan=TIGHT)], "2026-01-06")
    paper.queue_picks(batch, [pick("E", plan=TIGHT)], "2026-01-07")
    update(batch, bars, {}, "2026-01-08")

    assert step["trades"] == batch["trades"]
    # D enters at the 01-07 open while A (stopped later that day) still holds 8,000: 2,000 left = 20 units
    assert the_trade(step, "D")["qty"] == 20.0
    # E enters on 01-08: A's 8,000 is free again, capital 9,900, D holds 2,000: 7,900 buys 79 of 79.2
    assert the_trade(step, "E")["qty"] == pytest.approx(79.0)
    assert the_trade(step, "E")["qty_ideal"] == pytest.approx(79.2)


# --------------------------------------------------------------------- sizing and idempotency

def test_risk_is_sized_on_capital_plus_pnl_realised_before_the_entry_day():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick("AAA"), pick("CCC")], SCAN)
    a = daily([SCAN_BAR, (100, 101, 89, 95)])                       # AAA stopped on 01-06: -100
    c = daily([SCAN_BAR, QUIET, (100, 101, 89, 95)])                # CCC opens 01-06, stopped on 01-07
    update(led, {"AAA": a, "CCC": c.iloc[:2]}, {}, "2026-01-06")
    assert the_trade(led, "CCC")["risk_amount"] == 100.0           # AAA's loss is on the entry day itself
    paper.queue_picks(led, [pick("BBB")], "2026-01-06")
    b = daily([SCAN_BAR, QUIET], start="2026-01-06")                # BBB opens 01-07
    update(led, {"AAA": a, "BBB": b, "CCC": c}, {}, "2026-01-07")
    bbb = the_trade(led, "BBB")
    assert bbb["risk_amount"] == pytest.approx(99.0)               # (10,000 - 100) x 1%; CCC's 01-07 loss excluded
    assert bbb["qty"] == pytest.approx(9.9)
    # mark to market: CCC's 10 units at the 01-06 close of 102; BBB's 9.9 units at the 01-07 close of 102
    assert led["equity"] == [["2026-01-06", 9900.0, 9920.0], ["2026-01-07", 9800.0, 9819.8]]


def test_update_daily_is_idempotent():
    rows = [SCAN_BAR, QUIET, (103, 116, 101, 114), (114, 125, 105, 120)]
    led, _ = run(rows)
    snap = copy.deepcopy(led)
    df = daily(rows)
    assert update(led, {SYM: df}, {SYM: "W"}, day_of(df)) == []
    assert led == snap


def test_overlapping_bars_are_processed_once():
    rows = [SCAN_BAR, QUIET, (103, 116, 101, 114), (114, 125, 105, 120), (121, 131, 119, 128)]
    df = daily(rows)
    step = paper.new_ledger()
    paper.queue_picks(step, [pick()], SCAN)
    for n in (2, 3, 3, 4, 5):
        update(step, {SYM: df.iloc[:n]}, {SYM: "W"}, day_of(df, n - 1))
    once, _ = run(rows)
    assert step["trades"] == once["trades"]
    assert exits(the_trade(step)) == [("2026-01-07", 115.0, 5.0, "t1"), ("2026-01-09", 130.0, 5.0, "t2")]


def test_equity_samples_carry_mark_to_market_and_the_scorecard_its_drawdown(monkeypatch):
    costs_on(monkeypatch)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick()], SCAN)                       # a USD stock: 0.1% per side, entry fill 100.1
    df = daily([SCAN_BAR, QUIET, (101, 102, 94, 95), (95, 99, 94.5, 98)])
    for n in (2, 3, 4):
        update(led, {SYM: df.iloc[:n]}, {SYM: "W"}, day_of(df, n - 1))
    # nothing realised; the 10 open units are worth each close minus the 0.1% it costs to sell them
    assert led["equity"] == [["2026-01-06", 10000.0, 10017.98], ["2026-01-07", 10000.0, 9948.05],
                             ["2026-01-08", 10000.0, 9978.02]]
    sc = paper.scorecard(led, None)
    assert sc["max_dd_pct"] == 0.0 and sc["max_dd_mtm_pct"] == pytest.approx(-0.70)
    assert sc["equity"] == [["2026-01-06", 10000.0], ["2026-01-07", 10000.0], ["2026-01-08", 10000.0]]


# ------------------------------------------------------------------------- intraday + daily

def opened_on_tuesday(cls="stock_us"):
    led, _ = run([SCAN_BAR, QUIET], cls=cls)      # entry 100 on 01-06, last daily bar 01-06
    return led


def test_intraday_needs_the_run_clock():
    with pytest.raises(TypeError):
        paper.update_intraday(paper.new_ledger(), {})
    with pytest.raises(TypeError):
        paper.record_short_term(paper.new_ledger(), [], {})


def test_a_clock_without_a_time_zone_is_refused():
    # on the owner's PC a local clock read as UTC would make bars still forming look final
    for now in ("2026-01-07 21:20", datetime(2026, 1, 7, 21, 20), pd.Timestamp("2026-01-07 21:20")):
        with pytest.raises(ValueError):
            paper.update_daily(paper.new_ledger(), {}, {}, "2026-01-07", now=now)
        with pytest.raises(ValueError):
            paper.update_intraday(paper.new_ledger(), {}, now=now)
        with pytest.raises(ValueError):
            paper.record_short_term(paper.new_ledger(), [], {}, now=now)


def test_intraday_t1_then_daily_bar_does_not_double_count():
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15, QUIET15],
                   "2026-01-07": [(103, 104, 102, 103.5), (103.5, 116, 103, 114), (114, 115, 112, 113),
                                  (113, 114, 112, 113)]})
    events = paper.update_intraday(led, {SYM: frame}, now=LATE)
    tr = the_trade(led)
    assert [e["type"] for e in events] == ["t1"]
    assert exits(tr) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1")]
    assert (tr["stop"], tr["last_intra"], tr["intra_session"]) == (100.0, "2026-01-07T15:00:00Z", "2026-01-07")

    snap = copy.deepcopy(led)
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == [] and led == snap      # same bars again

    df = daily([SCAN_BAR, QUIET, (103, 116, 102, 113)])
    assert update(led, {SYM: df}, {SYM: "W"}, "2026-01-07") == []
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1")]
    assert (tr["status"], tr["pnl"], tr["sessions"], tr["last_bar"]) == ("open", 75.0, 2, "2026-01-07")
    assert led["equity"] == [["2026-01-06", 10000.0, 10020.0], ["2026-01-07", 10075.0, 10140.0]]

    # a session the daily pass has closed is never replayed intraday
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1")]


def test_intraday_stop_then_daily_bar_counts_the_loss_once():
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(99, 99.5, 89, 92), (92, 93, 91, 92)]})
    assert [e["type"] for e in paper.update_intraday(led, {SYM: frame}, now=LATE)] == ["closed"]
    df = daily([SCAN_BAR, QUIET, (99, 100, 89, 92)])
    assert update(led, {SYM: df}, {SYM: "W"}, "2026-01-07") == []
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07T14:30:00Z", 90.0, 10.0, "stop")]
    assert tr["r"] == -1.0
    assert led["equity"][-1] == ["2026-01-07", 9900.0, 9900.0]


def test_daily_bar_catches_a_stop_after_the_last_intraday_bar():
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(103, 104, 102, 103.5), (103.5, 104, 103, 103.5)]})
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []
    assert the_trade(led)["intra_session"] == "2026-01-07"
    df = daily([SCAN_BAR, QUIET, (103, 105, 89, 91)])
    events = update(led, {SYM: df}, {SYM: "W"}, "2026-01-07")
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]
    assert [e["type"] for e in events] == ["closed"]


@pytest.mark.parametrize("bar", [(103.5, 117, 97, 98), (103.5, 117, 99, 110)])
def test_daily_bar_after_intraday_t1_that_touched_the_entry_exits_at_break_even(bar):
    # the daily bar dips to the entry outside what intraday saw: whether it closes below the entry or not,
    # the worse order is assumed
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(103.5, 116, 103, 114), (114, 115, 113, 114)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    update(led, {SYM: daily([SCAN_BAR, QUIET, bar])}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07T14:30:00Z", 115.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]
    assert tr["r"] == pytest.approx(0.75)


def test_intraday_needs_the_session_right_after_the_last_daily_bar():
    led = opened_on_tuesday()
    snap = copy.deepcopy(led)
    hit = [(103.5, 116, 103, 114), (114, 115, 113, 114)]
    # the frame does not reach back to the last daily session, so a missing session cannot be ruled out
    assert paper.update_intraday(led, {SYM: intra({"2026-01-07": hit})}, now=LATE) == []
    # Thursday is not the session after Tuesday: Wednesday is missing
    assert paper.update_intraday(led, {SYM: intra({"2026-01-06": [QUIET15], "2026-01-08": hit})}, now=LATE) == []
    assert led == snap


def test_intraday_needs_the_stock_sessions_opening_bar():
    # the feed lacks Wednesday's 14:30 bar (09:30 in New York, the open). The 14:45 bar is no session open: the
    # missing bar may hold the stop (A) or the t1 crossing (B), so the session is left to the daily pass
    # (the review's firstbar2 cases: A booked +0.3R where every real order lost 1R, B sold t1 at 101.6, not 101)
    plan = {"e": 100.0, "ea": None, "s": 98.0, "t1": 101.0, "t2": 103.0}
    entry_bar, tue = (100, 100.6, 99.4, 100.2), [(100, 100.3, 99.8, 100.1)] * 26          # Tuesday 14:30 .. 20:45
    cases = {"A": ((99.6, 100.6, 97.9, 100.6),
                   [(101.2, 101.5, 100.8, 101.3), (101.3, 101.6, 101.0, 101.4), (101.4, 101.6, 101.2, 101.5)]),
             "B": ((100.3, 101.3, 100.2, 101.3),
                   [(101.6, 101.9, 101.4, 101.8), (101.8, 102.0, 101.6, 101.9), (101.9, 102.0, 101.7, 101.9)])}
    done = {}
    for name, (missing, seen) in cases.items():
        led, _ = run([SCAN_BAR, entry_bar], plan=plan)
        feed = pd.concat([bars15("2026-01-06 14:30", tue), bars15("2026-01-07 14:45", seen)])
        assert paper.update_intraday(led, {SYM: feed}, now="2026-01-07T15:31:00Z") == []
        assert the_trade(led)["last_intra"] is None
        whole = [missing] + seen
        day = (missing[0], max(b[1] for b in whole), min(b[2] for b in whole), seen[-1][3])
        update(led, {SYM: daily([SCAN_BAR, entry_bar, day])}, {SYM: "W"}, "2026-01-07")
        done[name] = the_trade(led)
    assert exits(done["A"]) == [("2026-01-07", 98.0, 50.0, "stop")] and done["A"]["r"] == -1.0
    assert exits(done["B"]) == [("2026-01-07", 101.0, 25.0, "t1")] and done["B"]["status"] == "open"
    # a broken opening bar (no close, so dropped) is missing too: 117, the next bar's open, is no session open,
    # and the daily bar books the stop that came first (the review's first-bar case: +0.85R instead of -1R)
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(101, 118, 88, np.nan), (117, 118, 116, 117.5),
                                                          (117.5, 118, 117, 117.5), (117.5, 118, 117, 117.5)]})
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T16:00:00Z") == []
    update(led, {SYM: daily([SCAN_BAR, QUIET, (101, 118, 88, 117.5)])}, {SYM: "W"}, "2026-01-07")
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 90.0, 10.0, "stop")] and tr["r"] == -1.0


def test_intraday_stock_sessions_run_from_their_exchanges_open_to_its_close():
    # a London share opens at 08:00 (08:00 UTC in January): that bar is the session's open; a feed whose day
    # starts at 08:15 lacks it
    hit = [(103.5, 116, 103, 114), (114, 115, 113, 114)]
    for first, want in (("08:00", [("2026-01-07T08:00:00Z", 115.0, 5.0, "t1")]), ("08:15", [])):
        led, _ = run([SCAN_BAR, QUIET], cls="stock_eu", cur="GBp", sym="SHEL.L")
        paper.update_intraday(led, {"SHEL.L": intra({"2026-01-06": [QUIET15], "2026-01-07": hit}, first=first)},
                              now=LATE)
        assert exits(the_trade(led, "SHEL.L")) == want
    # a US feed with pre-market and after-hours bars: the session runs from the 14:30 bar (09:30 New York) to
    # the 21:00 close, so neither the pre-market dip under the stop nor the after-hours spike over t2 counts
    led = opened_on_tuesday()
    frame = pd.concat([intra({"2026-01-06": [QUIET15]}),
                       bars15("2026-01-07 13:30", [(100, 100.5, 85, 100)] + [QUIET15] * 3),      # 13:30 .. 14:15
                       bars15("2026-01-07 14:30", [QUIET15] * 26),                              # 14:30 .. 20:45
                       bars15("2026-01-07 21:00", [(120, 135, 119, 134), QUIET15])])            # 21:00, 21:15
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T22:00:00Z") == []
    assert (the_trade(led)["exits"], the_trade(led)["last_intra"]) == ([], "2026-01-07T20:45:00Z")


def test_intraday_reads_a_zero_price_as_missing():
    # a 15m bar written with an open of 0 is no gap through the stop (-10R, final): its open is filled in from
    # the bar before (101.5)
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(101, 102, 100.5, 101.5), (0.0, 102, 101, 101.5),
                                                          (101.5, 102, 101, 101.5), (101.5, 102, 101, 101.5)]})
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []
    assert (the_trade(led)["exits"], the_trade(led)["last_intra"]) == ([], "2026-01-07T15:00:00Z")


def test_intraday_leaves_a_split_already_in_the_15m_history_to_the_daily_pass():
    # a 3:2 split has re-adjusted the 15m history (the 01-06 bars at 68, not 102) and the next session opens 4 %
    # lower, at 0.64 x the last close: not a split-like ratio of it, but the 15m close of the last daily session
    # is already more than 5 % away from it, so intraday books nothing (a 'gap' at 65.28 would be -3.47R)
    led = opened_on_tuesday()                                               # last close 102
    old, o = 102 * 2 / 3, 102 * 2 / 3 * 0.96
    frame = pd.concat([bars15("2026-01-06 20:30", [(old, old, old, old)] * 2),
                       bars15("2026-01-07 14:30", [(o, o + 0.3, o - 0.3, o)] * 3)])
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T15:30:00Z") == []
    assert (the_trade(led)["exits"], the_trade(led)["last_intra"]) == ([], None)


def test_daily_bar_after_intraday_t1_on_a_session_that_opened_under_the_entry():
    # the session opened at 99.5, under the entry, and intraday took t1 later: the daily bar comes after that t1,
    # so its low of 99 is the break-even exit at the entry, not a gap at the 99.5 open
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(99.5, 100.5, 99, 100.5), (100.5, 116, 101, 114),
                                                          (114, 115, 113, 114), (114, 115, 113, 114)]})
    assert [e["type"] for e in paper.update_intraday(led, {SYM: frame}, now=LATE)] == ["t1"]
    update(led, {SYM: daily([SCAN_BAR, QUIET, (99.5, 116, 99, 110)])}, {SYM: "W"}, "2026-01-07")
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1"), ("2026-01-07", 100.0, 5.0, "stop")]


def test_intraday_skips_other_classes_bars_still_forming_and_scheduled_exits():
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(103.5, 116, 103, 114), (114, 115, 113, 114)]})
    led = opened_on_tuesday(cls="forex")
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []
    led = opened_on_tuesday()
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T14:40:00Z") == []    # 14:30 bar still open
    assert the_trade(led)["last_intra"] is None
    events = paper.update_intraday(led, {SYM: frame}, now="2026-01-07T14:45:00Z")
    assert [e["type"] for e in events] == ["t1"]
    # a trade already selling at the next open (verdict VINDE) is left alone
    led, _ = run([SCAN_BAR, QUIET], verdict="S")
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == [] and the_trade(led)["exits"] == []


def test_intraday_waits_until_the_feed_has_moved_past_a_bar():
    # a delayed feed at 15:02: the 14:45 bar has closed by the clock but the feed has no 15:00 bar yet, so it
    # may still be filling (its low so far 100.2); complete, it shows the dip to 89 that the next run books
    led = opened_on_tuesday()
    early = intra({"2026-01-06": [QUIET15], "2026-01-07": [QUIET15, (100.5, 100.8, 100.2, 100.4)]})
    assert paper.update_intraday(led, {SYM: early}, now="2026-01-07T15:02:00Z") == []
    assert the_trade(led)["last_intra"] == "2026-01-07T14:30:00Z"
    full = intra({"2026-01-06": [QUIET15], "2026-01-07": [QUIET15, (100.5, 101, 89, 95), (95, 100, 94, 99),
                                                          (99, 116, 98, 112), (112, 113, 111, 112)]})
    events = paper.update_intraday(led, {SYM: full}, now="2026-01-07T15:32:00Z")
    assert [(e["type"], e.get("why")) for e in events] == [("closed", "stop")]
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 90.0, 10.0, "stop")]


def test_intraday_stops_at_a_hole_in_the_15m_bars_and_leaves_the_rest_to_the_daily_pass():
    # crypto: the feed lacks the 01:00 bar of 01-07, in which the price fell through the stop; after it the
    # price rallies through t1. Intraday stops before the hole, so its unseen part cannot turn the stop
    # into t1 plus a break-even exit, and the daily pass applies the full rules to that day
    led = opened_on_tuesday(cls="crypto")
    day7 = DAY15[:8] + [(103, 116, 102, 114)] + [(114, 115, 112, 113)] * 87
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": day7}, first="00:00")
    frame = frame.drop(pd.Timestamp("2026-01-07 01:00", tz="UTC"))
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T12:00:00Z") == []
    assert the_trade(led)["last_intra"] == "2026-01-07T00:30:00Z"
    df = daily([SCAN_BAR, QUIET, (100, 116, 85, 110)], index=["2026-01-05", "2026-01-06", "2026-01-07"])
    events = update(led, {SYM: df}, {SYM: "W"}, "2026-01-08", now="2026-01-08T21:20:00Z")
    assert [(e["type"], e["why"]) for e in events] == [("closed", "stop")]
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07", 90.0, 10.0, "stop")] and tr["r"] == -1.0


def test_intraday_starts_only_at_the_bar_right_after_the_last_one_it_knows():
    day7 = DAY15[:8] + [(103, 116, 102, 114)] + [(114, 115, 112, 113)] * 87       # t1 crossed at 02:00
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": day7}, first="00:00")
    # crypto has no session open: the first bar after the last daily session must be its 00:00 bar, which
    # follows the 23:45 bar of 01-06; without it the radar books nothing on 01-07
    led = opened_on_tuesday(cls="crypto")
    no_midnight = frame.drop(pd.Timestamp("2026-01-07 00:00", tz="UTC"))
    assert paper.update_intraday(led, {SYM: no_midnight}, now="2026-01-07T12:00:00Z") == []
    assert the_trade(led)["last_intra"] is None
    # after the last 15m bar seen (00:30), the next run needs the 00:45 bar
    led = opened_on_tuesday(cls="crypto")
    assert paper.update_intraday(led, {SYM: frame.iloc[:5]}, now="2026-01-07T01:00:00Z") == []
    assert the_trade(led)["last_intra"] == "2026-01-07T00:30:00Z"
    later = frame.drop(pd.Timestamp("2026-01-07 00:45", tz="UTC"))
    assert paper.update_intraday(led, {SYM: later}, now="2026-01-07T12:00:00Z") == []
    assert the_trade(led)["last_intra"] == "2026-01-07T00:30:00Z"
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-07T12:00:00Z") != []      # t1, once complete


def test_intraday_target_gaps_only_on_the_sessions_first_bar():
    # the session's first bar opens above t1: half sells at that open
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(117, 118, 116, 117.5), (117.5, 118, 117, 117.5)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:30:00Z", 117.0, 5.0, "t1")]
    # a later bar opens above t1: the price crossed it between two bars, so a resting limit fills at t1
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(103, 110, 102, 109), (117, 118, 116, 117.5),
                                                           (117.5, 118, 117, 117.5)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1")]
    # ... and above t2: both limits fill at their prices
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(103, 110, 102, 109), (133, 134, 132, 133),
                                                           (133, 134, 132, 133)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 115.0, 5.0, "t1"),
                                     ("2026-01-07T14:45:00Z", 130.0, 5.0, "t2")]
    # a later bar opening under the stop still fills at its open
    led = opened_on_tuesday()
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": [(99, 99.5, 98, 99), (85, 86, 84, 85), (85, 86, 84, 85)]})
    paper.update_intraday(led, {SYM: frame}, now=LATE)
    assert exits(the_trade(led)) == [("2026-01-07T14:45:00Z", 85.0, 10.0, "gap")]


def test_crypto_has_no_session_open_so_targets_crossed_at_midnight_fill_at_the_level():
    # 01-07 closes at 114.9, just under t1; 01-08 opens at 115.3: a resting limit at t1 filled at 115.0
    days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09", "2026-01-10"]
    rows = [SCAN_BAR, QUIET, (102, 114.9, 101, 114.9), (115.3, 118, 114, 117), (117, 129.9, 116, 129.9),
            (130.5, 133, 129, 131)]
    df = daily(rows, index=days)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    update(led, {SYM: df}, {SYM: "W"}, "2026-01-10")
    # and the rest at t2 when a later day opens above it (130.5), not at that open
    assert exits(the_trade(led)) == [("2026-01-08", 115.0, 5.0, "t1"), ("2026-01-10", 130.0, 5.0, "t2")]
    # a stop still fills at the open
    led, _ = run([SCAN_BAR, QUIET, (88, 92, 87, 91)], cls="crypto")
    assert exits(the_trade(led)) == [("2026-01-07", 88.0, 10.0, "gap")]
    # the radar: the 00:00 bar of a UTC day is no session open either
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    update(led, {SYM: df.iloc[:3]}, {SYM: "W"}, "2026-01-07")
    assert (the_trade(led)["last_bar"], the_trade(led)["last_close"]) == ("2026-01-07", 114.9)
    frame = bars15("2026-01-07 23:45", [(114.5, 114.9, 114.4, 114.9), (115.3, 116, 115.1, 115.8),
                                        (115.8, 116, 115.5, 115.9)])
    paper.update_intraday(led, {SYM: frame}, now="2026-01-08T00:30:00Z")
    assert exits(the_trade(led)) == [("2026-01-08T00:00:00Z", 115.0, 5.0, "t1")]


def test_intraday_leaves_a_possible_split_to_the_daily_pass():
    led = opened_on_tuesday()                                               # last close 102
    forming = (51.5, 52, 51, 51.5)
    raw = intra({"2026-01-06": [QUIET15], "2026-01-07": [(51, 52, 44, 51.5), forming]})
    adjusted = intra({"2026-01-06": [(50.25, 50.5, 50, 50.25)], "2026-01-07": [(51, 52, 44, 51.5), forming]})
    # a 1:15 reverse split (off the ratio list) would book t2 at the 1530 open, +143R
    reverse = intra({"2026-01-06": [QUIET15], "2026-01-07": [(1530, 1545, 1520, 1540), (1540, 1545, 1535, 1540)]})
    for frame in (raw, adjusted, reverse):
        assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []
        assert (the_trade(led)["exits"], the_trade(led)["last_intra"]) == ([], None)


def test_crypto_intraday_covers_every_session_up_to_now():
    led = opened_on_tuesday(cls="crypto")
    # the radar early on 01-08: 01-07 is a past day no daily pass has covered yet, and the stop breaks today
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": DAY15,
                   "2026-01-08": [QUIET15, (99, 99.5, 89, 92), (92, 93, 91, 92)]}, first="00:00")
    events = paper.update_intraday(led, {SYM: frame}, now="2026-01-08T00:30:00Z")
    assert [e["type"] for e in events] == ["closed"]
    assert exits(the_trade(led)) == [("2026-01-08T00:15:00Z", 90.0, 10.0, "stop")]


def test_daily_pass_takes_intraday_as_final_for_the_sessions_it_saw_to_the_end():
    led = opened_on_tuesday(cls="crypto")
    day7 = [(100, 101, 99, 100.5), (103, 116, 102, 114)] + [(114, 115, 112, 113)] * 94
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": day7, "2026-01-08": [(113, 114, 112, 113)] * 2},
                  first="00:00")
    assert [e["type"] for e in paper.update_intraday(led, {SYM: frame}, now="2026-01-08T00:15:00Z")] == ["t1"]
    assert the_trade(led)["last_intra"] == "2026-01-08T00:00:00Z"
    # the daily bar of 01-07 dipped under the entry before t1 (intraday saw when): no break-even exit
    df = daily([SCAN_BAR, QUIET, (100, 116, 99, 113), (113, 114, 112, 113)])
    assert update(led, {SYM: df}, {SYM: "W"}, "2026-01-08") == []
    tr = the_trade(led)
    assert exits(tr) == [("2026-01-07T00:15:00Z", 115.0, 5.0, "t1")]
    assert (tr["status"], tr["sessions"], tr["last_bar"]) == ("open", 3, "2026-01-08")


def test_daily_pass_applies_the_full_rules_to_a_session_intraday_saw_whole_without_a_fill():
    # crypto: the radar saw 01-07 whole and went on into 01-08 without booking anything, but the daily bar
    # of 01-07 shows a dip under the stop that the 15m bars missed: the daily pass still books the stop,
    # instead of keeping a trade the market had stopped out
    led = opened_on_tuesday(cls="crypto")
    frame = intra({"2026-01-06": [QUIET15], "2026-01-07": DAY15, "2026-01-08": [QUIET15, QUIET15]}, first="00:00")
    assert paper.update_intraday(led, {SYM: frame}, now="2026-01-08T00:30:00Z") == []
    assert the_trade(led)["last_intra"] == "2026-01-08T00:00:00Z"
    df = daily([SCAN_BAR, QUIET, (100, 101, 89, 100)], index=["2026-01-05", "2026-01-06", "2026-01-07"])
    events = update(led, {SYM: df}, {SYM: "W"}, "2026-01-08", now="2026-01-08T21:20:00Z")
    assert [(e["type"], e["why"]) for e in events] == [("closed", "stop")]
    assert exits(the_trade(led)) == [("2026-01-07", 90.0, 10.0, "stop")]


def test_crypto_intraday_stops_at_the_20th_session():
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    update(led, {SYM: daily([SCAN_BAR] + [QUIET] * 19, index=pd.date_range(SCAN, periods=20))}, {SYM: "W"},
           "2026-01-24")
    assert (the_trade(led)["sessions"], the_trade(led)["last_bar"]) == (19, "2026-01-24")
    frame = intra({"2026-01-24": [QUIET15], "2026-01-25": DAY15, "2026-01-26": [(99, 99.5, 89, 92), QUIET15]},
                  first="00:00")
    assert paper.update_intraday(led, {SYM: frame}, now=LATE) == []         # 01-26 would be session 21
    assert (the_trade(led)["status"], the_trade(led)["last_intra"]) == ("open", "2026-01-25T23:45:00Z")


def test_daily_pass_takes_a_crypto_session_intraday_read_to_its_23_45_bar_as_final():
    # session 20 of a crypto trade, which intraday read whole: to its 23:45 bar, as it cannot go on into session 21.
    # A dip to 99 at 02:00, t1 at 12:00, never under 113 after it: the daily bar's low of 99 came before t1, so the
    # rest exits at the 20th close, 116 (+1.55R), not at the entry in the worse order (+0.75R)
    led = paper.new_ledger()
    paper.queue_picks(led, [pick(c="crypto")], SCAN)
    days = pd.date_range(SCAN, periods=21)
    rows = [SCAN_BAR] + [QUIET] * 19 + [(100.5, 117, 99, 116)]
    update(led, {SYM: daily(rows[:20], index=days[:20])}, {SYM: "W"}, "2026-01-24")
    assert (the_trade(led)["sessions"], the_trade(led)["last_bar"]) == (19, "2026-01-24")
    day25 = ([QUIET15] * 8 + [(100.5, 100.5, 99, 100)] + [(100, 104, 100, 103)] * 39 + [(103, 116, 103, 115.5)]
             + [(115.5, 117, 113, 116)] * 47)
    frame = intra({"2026-01-24": [QUIET15], "2026-01-25": day25, "2026-01-26": [(116, 116.5, 115.5, 116)]},
                  first="00:00")
    events = paper.update_intraday(led, {SYM: frame}, now="2026-01-26T00:20:00Z")
    assert [e["type"] for e in events] == ["t1"] and the_trade(led)["last_intra"] == "2026-01-25T23:45:00Z"
    events = update(led, {SYM: daily(rows, index=days)}, {SYM: "W"}, "2026-01-25")
    tr = the_trade(led)
    assert [(e["type"], e["why"]) for e in events] == [("closed", "timp")]
    assert exits(tr) == [("2026-01-25T12:00:00Z", 115.0, 5.0, "t1"), ("2026-01-25", 116.0, 5.0, "timp")]
    assert (tr["sessions"], tr["r"]) == (20, pytest.approx(1.55))


# ------------------------------------------------------------------------------- short term

TREND = {"id": "AAA:trend:2026-01-06T19:00:00Z", "t": "2026-01-06T19:07:12Z", "symbol": SYM,
         "type": "trend", "dir": 1}
SHORT_NOW = "2026-01-07T00:00:00Z"
# bars start at 14:30 + 15 min * k; the first bar starting after 19:07:12 is k = 19 (19:15)


def short_frame(n=30, changes=None):
    rows = [FLAT15] * n
    for k, r in (changes or {}).items():
        rows[k] = r
    return intra({"2026-01-06": rows})


def test_short_term_entry_at_the_next_bar_and_exit_after_eight_bars():
    led = paper.new_ledger()
    paper.record_short_term(led, [TREND], {SYM: short_frame(changes={26: (100, 100.8, 99.6, 100.6)})}, now=SHORT_NOW)
    (s,) = led["short"]
    assert (s["entry_t"], s["entry"]) == ("2026-01-06T19:15:00Z", 100.0)
    assert s["atr"] == pytest.approx(1.0) and s["stop"] == pytest.approx(99.0)
    assert (s["status"], s["why"], s["bars"], s["exit_t"]) == ("closed", "timp", 8, "2026-01-06T21:00:00Z")
    assert s["exit"] == pytest.approx(100.6) and s["r"] == pytest.approx(0.6)
    assert led["trades"] == [] and led["equity"] == []           # never mixed with the daily trades


def test_short_term_atr_stop_is_checked_first_and_gaps_fill_at_the_open():
    led = paper.new_ledger()
    paper.record_short_term(led, [TREND], {SYM: short_frame(changes={21: (100, 101.5, 98.9, 101)})}, now=SHORT_NOW)
    (s,) = led["short"]
    assert (s["why"], s["exit"], s["exit_t"]) == ("stop", pytest.approx(99.0), "2026-01-06T19:45:00Z")
    assert s["r"] == pytest.approx(-1.0)

    led = paper.new_ledger()
    paper.record_short_term(led, [TREND], {SYM: short_frame(changes={21: (98.5, 99, 98, 98.8)})}, now=SHORT_NOW)
    (s,) = led["short"]
    assert (s["why"], s["exit"]) == ("gap", 98.5) and s["r"] == pytest.approx(-1.5)
    # an entry bar reported to open under its low (95 / 98.5) enters at the previous close clipped into it (100, the
    # worse fill) and opened there: its dip to 98.5 is the stop at 99 (-1R), not a gap at its open
    led = paper.new_ledger()
    paper.record_short_term(led, [TREND], {SYM: short_frame(changes={19: (95, 100.5, 98.5, 100)})}, now=SHORT_NOW)
    (s,) = led["short"]
    assert (s["entry_t"], s["entry"], s["why"], s["exit_t"]) == ("2026-01-06T19:15:00Z", 100.0, "stop",
                                                                 "2026-01-06T19:15:00Z")
    assert s["exit"] == pytest.approx(99.0) and s["r"] == pytest.approx(-1.0)


def test_short_term_waits_for_the_entry_bar_dedupes_and_is_long_only():
    led = paper.new_ledger()
    full = short_frame()
    no_dir = {k: v for k, v in TREND.items() if k != "dir"} | {"id": "AAA:trend:no-dir"}
    down = TREND | {"id": "AAA:trend:down", "dir": -1}
    other = TREND | {"id": "AAA:entry:2026-01-06", "type": "entry"}
    paper.record_short_term(led, [TREND, no_dir, down, other], {SYM: full.iloc[:19]}, now=SHORT_NOW)   # no entry bar
    assert [(s["id"], s["status"]) for s in led["short"]] == [(TREND["id"], "pending"), ("AAA:trend:no-dir", "pending")]
    paper.record_short_term(led, [TREND], {SYM: full.iloc[:23]}, now=SHORT_NOW)     # the newest, 20:00, is not used
    assert [(s["status"], s["bars"]) for s in led["short"]] == [("open", 3), ("open", 3)]
    paper.record_short_term(led, [], {SYM: full}, now=SHORT_NOW)
    assert [(s["status"], s["why"]) for s in led["short"]] == [("closed", "timp"), ("closed", "timp")]


def test_short_term_uses_closed_bars_only():
    led = paper.new_ledger()
    full = short_frame()
    paper.record_short_term(led, [TREND], {SYM: full}, now="2026-01-06T19:29:00Z")   # the 19:15 bar is forming
    assert led["short"][0]["status"] == "pending"
    paper.record_short_term(led, [], {SYM: full}, now="2026-01-06T19:30:00Z")
    assert (led["short"][0]["status"], led["short"][0]["bars"]) == ("open", 1)


def test_short_term_waits_until_the_feed_has_moved_past_a_bar():
    # the twin of test_intraday_waits_until_the_feed_has_moved_past_a_bar (the review's crypto case): at 11:01 a
    # delayed feed's 10:45 bar holds its first minute (low 99.6); closed by the clock, it is still filling.
    # Complete, it dips to 98.2, through the 99 stop. Each bar is read once, so the short line waits for a later
    # bar and books the stop (-1R), not the +1.4R time exit at 12:00
    ev = TREND | {"id": "BTC-USD:trend:2026-01-06T10:00:00Z", "t": "2026-01-06T10:07:12Z", "symbol": "BTC-USD",
                  "cls": "crypto", "cur": "USD", "tradable": True}
    base = [FLAT15] * 43                                                    # 00:00 .. 10:30; the entry bar is 10:15
    partial = bars15("2026-01-06 00:00", base + [(100, 100.4, 99.6, 100.1)])
    complete = bars15("2026-01-06 00:00", base + [(100, 100.4, 98.2, 100.3)] + [(100.3, 101.5, 100.2, 101.4)] * 6)
    led = paper.new_ledger()
    paper.record_short_term(led, [ev], {"BTC-USD": partial}, now="2026-01-06T11:01:00Z")
    (s,) = led["short"]
    assert (s["status"], s["entry_t"], s["bars"], s["last"]) == ("open", "2026-01-06T10:15:00Z", 2,
                                                                 "2026-01-06T10:30:00Z")
    assert s["stop"] == pytest.approx(99.0)
    paper.record_short_term(led, [], {"BTC-USD": complete}, now="2026-01-06T13:00:00Z")
    (s,) = led["short"]
    assert (s["status"], s["why"], s["exit_t"]) == ("closed", "stop", "2026-01-06T10:45:00Z")
    assert s["exit"] == pytest.approx(99.0) and s["r"] == pytest.approx(-1.0)


def test_short_term_entry_bar_waits_too_and_a_sessions_last_bar_needs_only_the_next_session():
    # a US stock (the review's case): known at 19:15, so the entry bar is 19:30. At 19:50 a delayed feed holds
    # its first minutes (low 99.8); at 20:05 the whole bar, whose low of 98.6 went through the 99 stop
    ev = TREND | {"t": "2026-01-06T19:15:00Z", "cls": "stock_us", "cur": "USD", "tradable": True}
    pre = [FLAT15] * 20                                                     # 14:30 .. 19:15
    led = paper.new_ledger()
    paper.record_short_term(led, [ev], {SYM: intra({"2026-01-06": pre + [(100, 100.4, 99.8, 100.3)]})},
                            now="2026-01-06T19:50:00Z")
    assert led["short"][0]["status"] == "pending"
    final = intra({"2026-01-06": pre + [(100, 100.4, 98.6, 99.4), (99.5, 100.6, 99.4, 100.5)]})
    paper.record_short_term(led, [], {SYM: final}, now="2026-01-06T20:05:00Z")
    (s,) = led["short"]
    assert (s["status"], s["why"], s["entry_t"], s["exit_t"]) == ("closed", "stop", "2026-01-06T19:30:00Z",
                                                                "2026-01-06T19:30:00Z")
    assert s["r"] == pytest.approx(-1.0)
    # a session's last bar (20:45) has no later bar in its session: any later bar will do, so it counts once the
    # next session's first bar is in, and a trade entered at 20:15 reaches its 8th bar, 15:30 the next day
    led = paper.new_ledger()
    day6 = [FLAT15] * 26                                                    # 14:30 .. 20:45
    paper.record_short_term(led, [TREND | {"t": "2026-01-06T20:07:12Z"}], {SYM: intra({"2026-01-06": day6})},
                            now="2026-01-06T22:00:00Z")
    assert (led["short"][0]["bars"], led["short"][0]["last"]) == (2, "2026-01-06T20:30:00Z")
    day7 = [FLAT15] * 4 + [(100, 100.5, 99.5, 100.4), FLAT15]               # 14:30 .. 15:45
    paper.record_short_term(led, [], {SYM: intra({"2026-01-06": day6, "2026-01-07": day7})},
                            now="2026-01-07T16:00:00Z")
    (s,) = led["short"]
    assert (s["status"], s["why"], s["bars"], s["exit_t"]) == ("closed", "timp", 8, "2026-01-07T15:30:00Z")
    assert s["r"] == pytest.approx(0.4)


def test_short_term_skips_untradable_symbols():
    led = paper.new_ledger()
    events = [TREND | {"id": "vix", "symbol": "^VIX", "tradable": False},
              TREND | {"id": "flag-none", "tradable": None}, TREND | {"id": "flag-true", "tradable": True}]
    paper.record_short_term(led, events, {SYM: short_frame()}, now=SHORT_NOW)
    assert [s["id"] for s in led["short"]] == ["flag-none", "flag-true"]


def test_short_term_pays_costs(monkeypatch):
    costs_on(monkeypatch)
    led = paper.new_ledger()
    frame = short_frame(changes={26: (100, 100.8, 99.6, 100.6)})
    events = [TREND | {"cls": "crypto", "cur": "USD"}, TREND | {"id": "no-class"},
              TREND | {"id": "shell", "symbol": "SHEL.L", "cls": "stock_eu", "cur": "GBp"}]
    paper.record_short_term(led, events, {SYM: frame, "SHEL.L": frame}, now=SHORT_NOW)
    crypto, unknown, shell = led["short"]
    assert crypto["cost_pct"] == pytest.approx(0.4)          # no conversion fee on crypto
    assert crypto["entry_fill"] == pytest.approx(100.4) and crypto["exit"] == pytest.approx(100.6 * 0.996)
    assert crypto["r"] == pytest.approx((100.6 * 0.996 - 100.4) / 1.0)     # +0.6R before costs, -0.2R after
    assert unknown["cost_pct"] == pytest.approx(0.9)         # no class given: the dearest class + the fee
    # a London share: spread + conversion fee on each side, and the 0.5% stamp duty on the buy
    assert (shell["cost_pct"], shell["tax_pct"]) == (pytest.approx(0.65), pytest.approx(0.5))
    assert shell["entry_fill"] == pytest.approx(101.15) and shell["exit"] == pytest.approx(100.6 * 0.9935)


def test_short_term_crypto_pays_the_swap_of_a_utc_midnight_it_is_held_over(monkeypatch):
    # a BTC trend known at 22:52 enters at the 23:00 bar and exits at the close of its 8th bar, 00:45 the next day:
    # held over one UTC midnight, it pays one night of the CFD's swap, as a daily trade does (0.097 % of the 100.4
    # entry fill, about 0.1R on this 1.0 ATR stop); one known at 19:07 exits at 21:00 the same day and pays none
    costs_on(monkeypatch)
    late, early = (TREND | {"id": f"BTC-USD:trend:{t}", "t": t, "symbol": "BTC-USD", "cls": "crypto", "cur": "USD",
                            "tradable": True} for t in ("2026-01-06T22:52:00Z", "2026-01-06T19:07:12Z"))
    feed = bars15("2026-01-06 14:00", [FLAT15] * 45)                       # 14:00 .. 01:00 the next day
    led = paper.new_ledger()
    paper.record_short_term(led, [late, early], {"BTC-USD": feed}, now="2026-01-07T02:00:00Z")
    over, inside = led["short"]
    assert (over["status"], over["why"], over["entry_t"], over["exit_t"]) == ("closed", "timp", "2026-01-06T23:00:00Z",
                                                                              "2026-01-07T00:45:00Z")
    night = REAL_CRYPTO_DAY_PCT / 100 * 100.4
    assert over["entry_fill"] == pytest.approx(100.4) and over["fee"] == pytest.approx(night)
    assert over["r"] == pytest.approx(100 * 0.996 - 100.4 - night)          # -0.80R of costs, -0.10R of swap
    assert (inside["why"], inside["exit_t"], inside["fee"]) == ("timp", "2026-01-06T21:00:00Z", 0.0)
    assert inside["r"] == pytest.approx(100 * 0.996 - 100.4)
    assert_plain(led)


def test_short_term_trades_expire_when_their_symbol_has_no_15m_bars_for_days():
    # the symbol left the radar's watchlist: no frame comes any more
    led = paper.new_ledger()
    paper.record_short_term(led, [TREND], {}, now=SHORT_NOW)
    paper.record_short_term(led, [], {}, now="2026-01-12T12:00:00Z")      # 01-07, 01-08, 01-09 without bars
    assert led["short"][0]["status"] == "pending"
    paper.record_short_term(led, [], {}, now="2026-01-13T12:00:00Z")      # a 4th weekday
    assert (led["short"][0]["status"], led["short"][0]["why"]) == ("expirat",
                                                                   "fără bare de 15 minute de peste 3 zile lucrătoare")
    # an open one, from its last bar (19:30 on 01-06: the frame's newest, 19:45, may still be filling); a frame
    # whose newest bar is that old counts the same
    led = paper.new_ledger()
    frame = short_frame().iloc[:22]
    paper.record_short_term(led, [TREND], {SYM: frame}, now=SHORT_NOW)
    assert (led["short"][0]["status"], led["short"][0]["bars"], led["short"][0]["last"]) == ("open", 2,
                                                                                          "2026-01-06T19:30:00Z")
    paper.record_short_term(led, [], {SYM: frame}, now="2026-01-12T12:00:00Z")
    assert led["short"][0]["status"] == "open"
    paper.record_short_term(led, [], {SYM: frame}, now="2026-01-13T12:00:00Z")
    assert (led["short"][0]["status"], led["short"][0]["r"]) == ("expirat", None)


def test_short_term_list_stays_bounded_and_the_scorecard_still_counts_every_trade():
    def short(i, day, status="closed", r=0.2):
        return {"id": f"s{i}", "symbol": SYM, "t": f"{day}T15:00:00Z", "status": status, "r": r, "last": None}

    led = paper.new_ledger()
    led["short"] = [short(i, "2026-01-02", r=1.0 if i % 4 == 0 else -0.5) for i in range(400)]   # 100 wins
    led["short"] += [short(i, "2026-01-02", status="expirat", r=None) for i in range(400, 450)]
    led["short"] += [short(i, "2026-01-28") for i in range(450, 800)]          # 350 in the last 7 days
    led["short"].append(short(800, "2026-01-29", status="pending", r=None))
    before = paper.scorecard(led, None)["short_term"]
    assert before == {"n": 750, "win_rate": 0.6, "avg_r": pytest.approx(20 / 750, abs=1e-4)}
    paper.record_short_term(led, [], {}, now="2026-01-30T00:00:00Z")
    # the finished ones older than the 7-day dedupe window and beyond the newest 300 are folded into totals;
    # the expired ones only leave the list
    assert len(led["short"]) == 351 and {s["t"][:10] for s in led["short"]} == {"2026-01-28", "2026-01-29"}
    assert led["short_totals"] == {"n": 400, "wins": 100, "sum_r": -50.0}
    assert paper.scorecard(led, None)["short_term"] == before
    assert_plain(led)
    # dedupe: an id still listed is not new, and an event older than the window never is
    again = TREND | {"id": "s450", "t": "2026-01-28T15:00:00Z"}
    old = TREND | {"id": "brand-new-but-old", "t": "2026-01-20T19:07:12Z"}
    fresh = TREND | {"id": "fresh", "t": "2026-01-29T19:07:12Z"}
    paper.record_short_term(led, [again, old, fresh], {}, now="2026-01-30T00:00:00Z")
    assert len(led["short"]) == 352 and led["short"][-1]["id"] == "fresh"


def test_short_term_list_keeps_the_newest_300_finished_trades():
    def short(i):
        return {"id": f"s{i}", "symbol": SYM, "t": "2026-01-02T15:00:00Z", "status": "closed", "r": 1.0, "last": None}

    led = paper.new_ledger()
    led["short"] = [short(i) for i in range(250)]           # all older than the 7-day window, but only 250
    paper.record_short_term(led, [], {}, now="2026-01-30T00:00:00Z")
    assert len(led["short"]) == 250 and led["short_totals"] == {"n": 0, "wins": 0, "sum_r": 0.0}
    led["short"] += [short(i) for i in range(250, 350)]
    paper.record_short_term(led, [], {}, now="2026-01-30T00:00:00Z")
    assert [s["id"] for s in led["short"]] == [f"s{i}" for i in range(50, 350)]
    assert led["short_totals"] == {"n": 50, "wins": 50, "sum_r": 50.0}


# ------------------------------------------------------------------------------- scorecard

def hand_ledger():
    def closed(sym, cls, conf, r, entry_date, exit_date, costs=0.0):
        return {"id": f"{sym}:x", "symbol": sym, "name": sym, "cls": cls, "conf": conf, "score": 70,
                "status": "closed", "entry_date": entry_date, "entry": 100.0, "entry_fill": 100.0, "stop0": 90.0,
                "t1": 115.0, "t2": 130.0, "risk_amount": 100.0, "pnl": 100.0 * r, "r": r, "costs": costs,
                "exits": [{"t": exit_date, "px": 100.0 + 10.0 * r, "qty": 10.0, "why": "stop" if r < 0 else "t2"}],
                "exit_date": exit_date}

    led = paper.new_ledger()
    led["trades"] = [
        closed("A", "stock_us", "R", 2.0, "2026-01-06", "2026-01-07", costs=6.0),
        closed("B", "stock_us", "M", -1.0, "2026-01-06", "2026-01-08", costs=6.5),
        closed("C", "etf", "M", -1.0, "2026-01-07", "2026-01-09"),
        closed("D", "crypto", "R", 0.5, "2026-01-08", "2026-01-12"),
        closed("F", "stock_us", "R", 0.0, "2026-01-09", "2026-01-12"),       # R = 0 is not a win
        {"id": "E:x", "symbol": "E", "cls": "stock_eu", "conf": "S", "status": "open", "pnl": 25.0, "r": None},
        {"id": "G:x", "symbol": "G", "status": "ratat"}, {"id": "H:x", "symbol": "H", "status": "ratat"},
        {"id": "I:x", "symbol": "I", "status": "invalidat"}, {"id": "J:x", "symbol": "J", "status": "expirat"},
        {"id": "K:x", "symbol": "K", "status": "fara_capital"},
    ]
    led["equity"] = [["2026-01-06", 10000.0], ["2026-01-07", 10200.0], ["2026-01-08", 10100.0],
                     ["2026-01-09", 10000.0], ["2026-01-12", 10075.0]]
    led["short"] = [{"id": "s1", "status": "closed", "r": 1.5}, {"id": "s2", "status": "closed", "r": -1.0},
                    {"id": "s3", "status": "closed", "r": -0.2}, {"id": "s4", "status": "open", "r": None},
                    {"id": "s5", "status": "pending", "r": None}]
    return led


def test_scorecard_math_on_a_hand_computed_ledger():
    led = hand_ledger()
    snap = copy.deepcopy(led)
    # 01-08 is missing from the benchmark: the 01-07 close carries forward
    bench = pd.Series([100.0, 102.0, 101.0, 99.0, 104.0],
                      index=pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-09", "2026-01-12"]))
    sc = paper.scorecard(led, bench)
    assert led == snap                                           # read-only
    assert (sc["trades"], sc["open"]) == (5, 1)
    assert sc["win_rate"] == pytest.approx(0.4)                  # 2 of 5 (R > 0)
    assert sc["avg_r"] == pytest.approx(0.1)                     # (2 - 1 - 1 + 0.5 + 0) / 5
    assert sc["expectancy_r"] == pytest.approx(0.1)
    assert sc["avg_win_r"] == pytest.approx(1.25)                # (2 + 0.5) / 2
    assert sc["avg_loss_r"] == pytest.approx(-2 / 3, abs=1e-4)   # (-1 - 1 + 0) / 3
    assert sc["profit_factor"] == pytest.approx(1.25)            # (200 + 50) / |-100 - 100 + 0|
    assert sc["costs_total"] == pytest.approx(12.5)
    assert sc["total_return_pct"] == pytest.approx(0.75)         # (200 - 100 - 100 + 50 + 0 + 25) / 10,000
    assert sc["max_dd_pct"] == pytest.approx(-1.96)              # 10,200 -> 10,000
    assert sc["max_dd_mtm_pct"] == pytest.approx(-1.96)          # samples without a mark-to-market value
    assert sc["equity"] == led["equity"]
    assert sc["bench"] == [["2026-01-06", 10000.0], ["2026-01-07", 9901.96], ["2026-01-08", 9901.96],
                           ["2026-01-09", 9705.88], ["2026-01-12", 10196.08]]
    assert sc["by_class"]["stock_us"] == {"n": 3, "win_rate": pytest.approx(1 / 3, abs=1e-4),
                                          "avg_r": pytest.approx(1 / 3, abs=1e-4)}
    assert sc["by_class"]["etf"] == {"n": 1, "win_rate": 0.0, "avg_r": -1.0}
    assert sc["by_class"]["crypto"] == {"n": 1, "win_rate": 1.0, "avg_r": 0.5}
    assert sc["by_conf"] == {"M": {"n": 2, "win_rate": 0.0, "avg_r": -1.0},
                             "R": {"n": 3, "win_rate": pytest.approx(2 / 3, abs=1e-4),
                                   "avg_r": pytest.approx(2.5 / 3, abs=1e-4)}}
    assert sc["short_term"] == {"n": 3, "win_rate": pytest.approx(1 / 3, abs=1e-4), "avg_r": pytest.approx(0.1)}
    assert [r["symbol"] for r in sc["recent"]] == ["F", "D", "C", "B", "A"]     # newest exit first
    assert sc["recent"][1]["r"] == 0.5 and sc["recent"][1]["exit"] == 105.0
    assert sc["skipped"] == {"ratat": 2, "invalidat": 1, "fara_capital": 1, "expirat": 1}
    assert_plain(sc)


def test_scorecard_keeps_the_last_20_closed_trades_and_has_no_profit_factor_without_losses():
    led = paper.new_ledger()
    led["trades"] = [{"id": f"T{i:02d}", "symbol": f"T{i:02d}", "status": "closed", "r": 1.0, "pnl": 100.0,
                      "exit_date": f"2026-02-{i + 1:02d}"} for i in range(25)]
    sc = paper.scorecard(led, None)
    assert sc["trades"] == 25 and len(sc["recent"]) == 20
    assert sc["recent"][0]["symbol"] == "T24" and sc["recent"][-1]["symbol"] == "T05"
    assert sc["profit_factor"] is None and sc["avg_loss_r"] is None and sc["avg_win_r"] == 1.0


def test_scorecard_without_trades():
    sc = paper.scorecard(paper.new_ledger(), None)
    assert (sc["trades"], sc["open"]) == (0, 0)
    assert sc["win_rate"] is None and sc["avg_r"] is None and sc["expectancy_r"] is None
    assert sc["avg_win_r"] is None and sc["avg_loss_r"] is None and sc["profit_factor"] is None
    assert sc["total_return_pct"] == 0.0 and sc["max_dd_pct"] == 0.0 and sc["costs_total"] == 0.0
    assert sc["max_dd_mtm_pct"] == 0.0
    assert sc["equity"] == [] and sc["bench"] == [] and sc["by_class"] == {} and sc["by_conf"] == {}
    assert sc["short_term"] == {"n": 0, "win_rate": None, "avg_r": None} and sc["recent"] == []
    assert sc["skipped"] == {"ratat": 0, "invalidat": 0, "fara_capital": 0, "expirat": 0}
    assert_plain(sc)
    bench = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-01-05", "2026-01-06"]))
    assert paper.scorecard(paper.new_ledger(), bench)["bench"] == []


# ------------------------------------------------------------------------ JSON and alert text

def test_ledger_round_trips_through_json(monkeypatch):
    costs_on(monkeypatch)
    rows = [SCAN_BAR, QUIET, (103, 120, 101, 118)]                    # open with the half sold at t1
    led, events = run(rows)
    last15 = (117.5, 118.5, 117.5, 118)                                 # the 01-07 session's last 15m bar
    events += paper.update_intraday(led, {SYM: intra({"2026-01-07": [last15],
                                                      "2026-01-08": [(121, 131, 120, 125), (125, 126, 124, 125)]})},
                                    now=LATE)
    assert [e["type"] for e in events][-1] == "closed"                  # t2, intraday
    paper.record_short_term(led, [TREND], {SYM: short_frame()}, now=SHORT_NOW)
    paper.queue_picks(led, [pick("BBB")], "2026-01-08")
    update(led, {SYM: daily(rows + [(121, 131, 120, 125)])}, {SYM: "W"}, "2026-01-08")
    assert the_trade(led)["status"] == "closed" and led["short"][0]["status"] == "closed"
    assert_plain(led)
    assert json.loads(json.dumps(led, allow_nan=False)) == led
    assert_plain(events)
    assert_plain(paper.scorecard(led, None))


def test_events_carry_romanian_alert_text():
    led, events = run([SCAN_BAR, QUIET, (85, 88, 80, 86)])
    opened, closed = events
    assert opened["id"] == "paper:AAA:2026-01-05:opened" and opened["t"] == "2026-01-06"
    assert opened["text_ro"].startswith("Am cumpărat virtual AAA Corp (AAA)")
    assert "100,00 €" in opened["text_ro"] and "ținta 1 la 115,00" in opened["text_ro"]
    assert "costuri" not in opened["text_ro"]                       # no cost clause when costs are zero
    assert (closed["severity"], closed["why"], closed["t"]) == ("urgent", "gap", "2026-01-07")
    assert "−1,50R" in closed["text_ro"] and "−150,00 €" in closed["text_ro"]
    assert closed["title_ro"] and closed["link"] == "#/scor"
