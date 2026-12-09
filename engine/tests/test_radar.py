"""The 15-minute radar: the watchlist, market sessions, every event type on synthetic 15m bars (positive and negative),
and `run` end to end on a LocalStore with fake fetchers and a fake Telegram. Nothing here touches the network."""
from __future__ import annotations

import copy
import json
import math
from datetime import date, datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from trader import config, fmt, fsutil, notify, paper, pipeline, positions, radar
from trader.output import CONFIDENCE_CODE, VERDICT_CODE
from trader.store import LocalStore, StoreError
from trader.universe import Instrument

from conftest import make_ohlcv  # noqa: E402

NOW = pd.Timestamp("2026-12-08 12:07", tz="UTC")           # a Tuesday; the bar that started at 12:00 is still forming
NOW_US = pd.Timestamp("2026-12-08 15:37", tz="UTC")        # 10:37 in New York (winter): 14:30-21:00 UTC is the session
DAY = "2026-12-08"
PLAN = {"e": 100.0, "ea": None, "s": 95.0, "t1": 110.0, "t2": 118.0}


# ------------------------------------------------------------------------------------------------ builders

def frame(closes, start, *, spread=0.2, vol=1000.0, vols=None, over=None):
    """15m bars from `start` (UTC) with the given closes; each opens at the close before it."""
    start = pd.Timestamp(start)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    idx = pd.date_range(start, periods=len(closes), freq="15min")
    c = np.asarray(closes, float)
    o = np.concatenate([[c[0]], c[:-1]])
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c) + spread, "low": np.minimum(o, c) - spread, "close": c,
                       "volume": np.full(len(c), vol) if vols is None else np.asarray(vols, float)}, index=idx)
    for i, fields in (over or {}).items():
        for k, x in fields.items():
            df.iloc[i, df.columns.get_loc(k)] = x
    return df


def cframe(closed, forming=None, **kw):
    """Bars that end with the forming bar at 12:00, so the last CLOSED bar is the one that started at 11:45."""
    closed = list(closed)
    forming = closed[-1] if forming is None else forming
    start = pd.Timestamp("2026-12-08 12:00", tz="UTC") - pd.Timedelta(minutes=15 * len(closed))
    return frame(closed + [forming], start, **kw)


def det(df, plan=None, position=None, atr_pct=2.0, prev=None, now=NOW, sym="BTC-USD", cls="crypto", since=None, **ctx):
    return radar.detect(sym, "Test", df, plan, position, atr_pct, prev, now, ctx={"cls": cls, "cur": "USD", **ctx},
                        since=since)


def levels_of(events):
    return [e["type"] for e in events if e["type"] in ("entry", "stop", "target")]


def kinds(events):
    return [e["type"] for e in events]


def us_day(day, closes, **kw):
    return frame(closes, f"{day} 14:30", **kw)                  # winter: the session opens at 14:30 UTC


# ------------------------------------------------------------------------------------------------ watchlist

def test_the_watchlist_keeps_its_order_and_cap():
    plans = {"top": [{"s": f"T{i}"} for i in range(25)]}
    state = {"positions": [{"symbol": "POS1"}, {"symbol": "T3"}], "stars": ["STAR", "POS1"]}
    ledger = {"trades": [{"symbol": "OPEN", "status": "open"}, {"symbol": "DONE", "status": "closed"}],
              "short": [{"symbol": "SHORT", "status": "open"}, {"symbol": "OLD", "status": "closed"}]}
    got = radar.build_watchlist(plans, state, ledger, ["MOVER", "^GSPC", "T1"])
    assert got[:5] == ["POS1", "T3", "OPEN", "SHORT", "T0"]                       # positions, paper, then the top 20
    assert got.index("T19") < got.index("STAR") < got.index("^GSPC") < got.index("MOVER")
    assert "T20" not in got and "DONE" not in got and "OLD" not in got            # only the top 20, only open trades
    assert len(got) == len(set(got))                                              # no repeats
    assert radar.build_watchlist({}, {}, {}, [f"M{i}" for i in range(300)]) == (radar.KEY_MARKETS + [f"M{i}" for i in range(300)])[:120]


def test_a_pending_short_term_trade_keeps_its_symbol_on_the_radar():
    got = radar.build_watchlist({}, {}, {"short": [{"symbol": "AAA", "status": "pending"}]}, [])
    assert got[0] == "AAA"


def test_junk_in_the_stored_documents_never_raises():
    assert radar.build_watchlist(None, [], "x", None) == radar.KEY_MARKETS
    assert radar.build_watchlist({"top": [1, {"s": None}]}, {"positions": [3, {"symbol": 4}], "stars": [None]}, {}, []) \
        == radar.KEY_MARKETS


# ------------------------------------------------------------------------------------------------ sessions

@pytest.mark.parametrize("symbol, cls, when, expected", [
    ("AAPL", "stock_us", "2026-12-08 14:29", False), ("AAPL", "stock_us", "2026-12-08 14:30", True),       # winter
    ("AAPL", "stock_us", "2026-12-08 20:59", True), ("AAPL", "stock_us", "2026-12-08 21:00", False),
    ("AAPL", "stock_us", "2026-06-09 13:29", False), ("AAPL", "stock_us", "2026-06-09 13:30", True),       # summer time
    ("AAPL", "stock_us", "2026-06-09 19:59", True), ("AAPL", "stock_us", "2026-06-09 20:00", False),
    ("AAPL", "stock_us", "2026-12-12 15:00", False),                                                         # a Saturday
    ("SAP.DE", "stock_eu", "2026-12-08 07:59", False), ("SAP.DE", "stock_eu", "2026-12-08 08:00", True),   # CET
    ("SAP.DE", "stock_eu", "2026-12-08 16:29", True), ("SAP.DE", "stock_eu", "2026-12-08 16:30", False),
    ("SAP.DE", "stock_eu", "2026-06-09 06:59", False), ("SAP.DE", "stock_eu", "2026-06-09 07:00", True),   # CEST
    ("SHEL.L", "stock_eu", "2026-12-08 07:59", False), ("SHEL.L", "stock_eu", "2026-12-08 08:00", True),   # London
    ("SHEL.L", "stock_eu", "2026-12-08 16:29", True), ("SHEL.L", "stock_eu", "2026-12-08 16:30", False),
    ("TLV.RO", "stock_ro", "2026-12-08 07:59", False), ("TLV.RO", "stock_ro", "2026-12-08 08:00", True),   # Bucharest
    ("TLV.RO", "stock_ro", "2026-12-08 15:44", True), ("TLV.RO", "stock_ro", "2026-12-08 15:45", False),
    ("BTC-USD", "crypto", "2026-12-12 03:00", True), ("BTC-USD", "crypto", "2026-12-13 12:00", True),       # always
    ("EURUSD=X", "forex", "2026-12-12 12:00", False), ("EURUSD=X", "forex", "2026-12-13 21:59", False),    # the weekend
    ("EURUSD=X", "forex", "2026-12-13 22:00", True), ("EURUSD=X", "forex", "2026-12-09 03:00", True),
    ("EURUSD=X", "forex", "2026-12-11 21:59", True), ("EURUSD=X", "forex", "2026-12-11 22:00", False),
    ("GC=F", "commodity", "2026-12-13 22:00", True), ("^GSPC", "index", "2026-12-12 10:00", False),
])
def test_session_hours(symbol, cls, when, expected):
    assert radar.session_open(symbol, cls, pd.Timestamp(when, tz="UTC")) is expected


def test_the_margin_widens_a_stock_session_only():
    t = lambda s: pd.Timestamp(s, tz="UTC")                                                  # noqa: E731
    assert radar.session_open("AAPL", "stock_us", t("2026-12-08 14:15"), 15)
    assert not radar.session_open("AAPL", "stock_us", t("2026-12-08 14:14"), 15)
    assert radar.session_open("AAPL", "stock_us", t("2026-12-08 21:14"), 15)                 # the last bar's run
    assert not radar.session_open("AAPL", "stock_us", t("2026-12-08 21:15"), 15)
    assert not radar.session_open("EURUSD=X", "forex", t("2026-12-12 12:00"), 15)


def test_session_open_refuses_a_naive_clock():
    with pytest.raises(ValueError):
        radar.session_open("AAPL", "stock_us", datetime(2026, 12, 8, 15, 0))


# ------------------------------------------------------------------------------------------------ entry

def test_entry_when_the_close_comes_back_into_the_zone_from_above():
    got = det(cframe([101.5, 101.0, 100.4, 99.95]), plan=PLAN)
    (e,) = got
    assert (e["id"], e["type"], e["severity"], e["dir"]) == (f"BTC-USD:entry:{DAY}", "entry", "important", 1)
    assert e["t"] == "2026-12-08T12:07:00Z" and e["held"] is False and e["starred"] is False
    assert e["short_term"] is False and e["link"] == "#/i/BTC-USD" and "(100,00)" in e["title_ro"]


@pytest.mark.parametrize("closes", [
    [101.5, 101.0, 100.6, 100.3],            # still above the entry
    [101.5, 101.0, 100.0, 99.5],             # fell through the zone (under e - 0.1 ATR)
    [98.0, 98.5, 99.0, 99.9],                # came from below, not from above
    [101.5, 101.0, 100.4, 94.0],             # the stop is broken: the plan is dead
])
def test_no_entry_when_the_conditions_are_not_met(closes):
    assert [e for e in det(cframe(closes), plan=PLAN) if e["type"] == "entry"] == []


def test_the_forming_bar_is_never_evaluated():
    df = cframe([101.5, 101.0, 100.6, 100.3], forming=99.95)                  # only the forming bar is in the zone
    assert det(df, plan=PLAN) == []


def test_entry_by_touching_the_pullback_price():
    plan = {**PLAN, "ea": 97.0}
    df = cframe([101.0, 101.0, 101.0, 101.0], over={3: {"low": 96.8}})
    (e,) = det(df, plan=plan)
    assert e["type"] == "entry" and "(97,00)" in e["title_ro"]


def test_a_symbol_the_owner_holds_gets_no_entry():
    assert det(cframe([101.5, 101.0, 100.4, 99.95]), plan=PLAN, held=True, levels=False) == []


def test_the_entry_text_follows_the_vehicle():
    df = cframe([101.5, 101.0, 100.4, 99.95])
    crypto = det(df, plan=PLAN)[0]["text_ro"]
    assert "doar CFD" in crypto and crypto.startswith("Test a ajuns la prețul de intrare")        # execution.json
    bvb = det(df, plan=PLAN, sym="TLV.RO", cls="stock_ro")[0]["text_ro"]
    assert "nu există acțiuni BVB" in bvb
    share = det(df, plan=PLAN, sym="SAP.DE", cls="stock_eu")[0]["text_ro"]
    assert share == "Conform planului, poți cumpăra acum. Stop 95,00, țintă 110,00."


# ------------------------------------------------------------------------------------------------ stop and target

def test_a_held_stop_is_urgent_and_uses_the_positions_own_stop():
    df = cframe([101.0, 100.0, 99.0, 98.0], over={3: {"low": 94.8}})
    position = {"stop": 96.0, "t1": 110.0, "entry": 100.0}
    (e,) = det(df, plan=PLAN, position=position)
    assert (e["id"], e["type"], e["severity"], e["held"], e["dir"]) == (f"BTC-USD:stop:{DAY}", "stop", "urgent", True, -1)
    assert "96,00" in e["title_ro"]
    assert det(df, plan=PLAN, position={"stop": 90.0, "t1": 110.0}) == []                 # the position's stop is lower
    assert det(cframe([101.0, 100.0, 99.0, 98.0]), plan=PLAN, position=position) == []    # the low stayed above it


def test_a_position_without_a_stop_falls_back_to_the_plans_stop():
    df = cframe([100.0, 99.0, 98.0, 96.0], over={3: {"low": 94.5}})
    (e,) = det(df, plan=PLAN, position={"stop": None, "t1": 110.0})
    assert e["severity"] == "urgent" and "95,00" in e["title_ro"]


def test_a_plan_stop_without_a_position_is_important_and_not_held():
    df = cframe([100.0, 99.0, 98.0, 96.0], over={3: {"low": 94.5}})
    (e,) = det(df, plan=PLAN)
    assert (e["type"], e["severity"], e["held"]) == ("stop", "important", False)


def test_a_stop_id_is_stable_for_the_day_whatever_the_bar():
    first = cframe([100.0, 99.0, 98.0, 94.0])
    later = frame([100.0, 99.0, 98.0, 94.0, 93.0, 92.0], "2026-12-08 11:00", over={5: {"low": 91.0}})
    a = det(first, plan=PLAN, position={"stop": 96.0, "t1": None})
    b = det(later, plan=PLAN, position={"stop": 96.0, "t1": None}, now=pd.Timestamp("2026-12-08 12:37", tz="UTC"))
    assert [e["id"] for e in a] == [e["id"] for e in b] == [f"BTC-USD:stop:{DAY}"]
    nxt = frame([100.0, 99.0, 98.0, 94.0, 93.0], "2026-12-09 11:00", over={4: {"low": 91.0}})
    c = det(nxt, plan=PLAN, position={"stop": 96.0, "t1": None}, now=pd.Timestamp("2026-12-09 12:07", tz="UTC"))
    assert [e["id"] for e in c] == ["BTC-USD:stop:2026-12-09"]                            # a new day, a new id


def test_the_target_of_a_position_and_of_a_plan():
    df = cframe([105.0, 108.0, 109.5, 110.5], over={3: {"high": 111.0}})
    (e,) = det(df, plan=PLAN, position={"stop": 96.0, "t1": 110.0})
    assert (e["id"], e["type"], e["severity"], e["held"]) == (f"BTC-USD:target:{DAY}:t1", "target", "important", True)
    assert det(df, plan=PLAN, position={"stop": 96.0, "t1": None}) == []                  # the first target is taken
    assert det(df, plan=PLAN, position={"stop": 96.0, "t1": 115.0}) == []                 # not reached
    (p,) = det(df, plan=PLAN)                                                              # no position: the plan's t1
    assert p["held"] is False and p["id"].endswith(":t1")
    both = det(cframe([105.0, 112.0, 117.0, 118.5], over={3: {"high": 119.0}}), plan=PLAN)
    assert sorted(e["id"].rsplit(":", 1)[1] for e in both) == ["t1", "t2"]


def test_a_position_without_a_t1_key_aims_at_the_plans_target():
    df = cframe([105.0, 108.0, 109.5, 110.5], over={3: {"high": 111.0}})
    assert kinds(det(df, plan=PLAN, position={"stop": 96.0})) == ["target"]


def test_levels_can_be_left_out_for_a_position_without_advice():
    df = cframe([100.0, 99.0, 98.0, 94.0], over={3: {"low": 93.0}})
    assert det(df, plan=PLAN, held=True, levels=False) == []


# ------------------------------------------------------------------------------------------------ trend

def jump_series(n_down=60, jump=112.0):
    return list(np.linspace(120.0, 100.0, n_down)) + [jump]


def test_a_supertrend_flip_on_the_last_closed_bar():
    df = cframe(jump_series())
    (e,) = det(df)
    assert (e["type"], e["severity"], e["dir"], e["short_term"]) == ("trend", "info", 1, True)
    assert e["id"] == "BTC-USD:trend:2026-12-08T11:45:00Z"            # the bar that flipped, not the run time
    assert e["t"] == "2026-12-08T12:07:00Z"                           # t: when it became known
    assert "risc mai mare" in e["text_ro"]
    for word in ("levier", "leverage", "CFD"):
        assert word not in e["title_ro"] + e["text_ro"]


def test_a_flip_that_exists_only_on_the_forming_bar_is_not_reported():
    assert det(cframe(list(np.linspace(120.0, 100.0, 61)), forming=112.0)) == []


def test_trend_events_are_important_for_held_and_starred_symbols():
    df = cframe(jump_series())
    assert det(df, starred=True)[0]["severity"] == "important"
    held = det(df, held=True, levels=False)[0]
    assert (held["severity"], held["held"]) == ("important", True)


def test_a_steady_trend_is_not_a_new_trend():
    assert det(cframe(list(np.linspace(100.0, 130.0, 70)))) == []


def test_an_ema_cross_on_the_hourly_closes():
    closes = list(100 + 3 * np.sin(2 * np.pi * np.arange(160) / 48))
    full = frame(closes, "2026-12-07 00:00", spread=1.0)
    sess = radar._session("BTC-USD", "crypto")

    def at(k):                                                       # bars 0..k-1 are closed, bar k is forming
        return full.iloc[:k + 1], full.index[k] + pd.Timedelta(minutes=7)

    crosses = {}
    for k in range(110, 150):
        df, now = at(k)
        hourly = radar._hourly_cross(radar._prepare(df, "BTC-USD", "crypto", now), sess)
        if hourly:
            crosses[k] = hourly
    assert crosses, "the sine wave must cross EMA 9 and EMA 21 on the hours"
    k, (way, hour) = next(iter(crosses.items()))
    df, now = at(k)
    got = [e for e in det(df, now=now) if e["type"] == "trend"]
    assert len(got) == 1 and (got[0]["dir"], got[0]["short_term"], got[0]["severity"]) == (way, True, "info")
    assert got[0]["id"] == f"BTC-USD:trend:{hour.strftime('%Y-%m-%dT%H:%M:%SZ')}"                 # keyed by the hour's bar
    assert got[0]["t"] == now.strftime("%Y-%m-%dT%H:%M:%SZ")
    df, now = at(k + 1)                                                                            # one bar later: off the hour
    assert [e for e in det(df, now=now) if e["type"] == "trend"] == []


# ------------------------------------------------------------------------------------------------ orb, vwap, move, volume

def us_with_history(today_closes, today_vols, today_over=None):
    days = [us_day(d, [100.0] * 26, vol=1000.0) for d in ("2026-12-04", "2026-12-07")]
    return pd.concat(days + [us_day(DAY, today_closes, vols=today_vols, over=today_over)])


def orb_frame(last_close, last_vol):
    closes = [100.4, 100.6, 100.5, last_close, last_close]                      # the last bar is the forming one
    over = {0: {"high": 101.0, "low": 99.5}, 1: {"high": 100.9, "low": 99.6}}
    return us_with_history(closes, [1000, 1000, 1000, last_vol, last_vol], over)


def det_us(df, now=NOW_US, **kw):
    return det(df, sym="AAPL", cls="stock_us", now=now, **kw)


def orb(df):
    return [e for e in det_us(df) if e["type"] == "orb"]


def test_an_opening_range_breakout_with_volume():
    (e,) = orb(orb_frame(101.8, 3000.0))
    assert (e["type"], e["severity"], e["dir"], e["short_term"]) == ("orb", "info", 1, True)
    assert e["id"] == f"AAPL:orb:{DAY}:up"
    assert not any(word in e["title_ro"] + e["text_ro"] for word in ("levier", "leverage", "CFD"))   # never about leverage
    (down,) = orb(orb_frame(98.8, 3000.0))                                                   # and downwards
    assert down["dir"] == -1 and down["id"] == f"AAPL:orb:{DAY}:dn"


def test_no_breakout_without_volume_or_without_leaving_the_range():
    assert orb(orb_frame(101.8, 1200.0)) == []                                               # relative volume 1.2
    assert orb(orb_frame(100.8, 3000.0)) == []                                               # still inside 99.5-101.0


def test_the_opening_range_needs_a_session():
    assert det(cframe(list(np.linspace(100.0, 101.0, 8)), vols=[1000] * 8 + [1000])) == []


def test_regular_session_bars_only_for_stocks():
    pre = us_day(DAY, [105.0] * 4, over={3: {"low": 80.0}})
    pre.index = pre.index - pd.Timedelta(hours=1, minutes=30)                                # 13:00-13:45: pre-market
    assert det_us(pre, plan=PLAN, position={"stop": 96.0, "t1": None}, now=pd.Timestamp("2026-12-08 14:10", tz="UTC")) == []


def test_a_stale_last_bar_gives_no_events():
    df = frame([100.0, 99.0, 98.0, 94.0], "2026-12-08 10:00", over={3: {"low": 93.0}})              # the last bar ends 11:00
    position = {"stop": 96.0, "t1": None}
    at = lambda hh, mm: pd.Timestamp(f"2026-12-08 {hh}:{mm}", tz="UTC")                              # noqa: E731
    assert kinds(det(df, position=position, now=at(11, 55))) == ["stop"]                              # 55 minutes old
    assert det(df, position=position, now=at(12, 5)) == []                                             # 65: a dead feed


def test_vwap_is_for_held_positions_only():
    closes = [100.0] * 47 + [99.0]
    df = cframe(closes)
    assert det(df) == []
    (e,) = det(df, held=True, levels=False)
    assert (e["type"], e["severity"], e["dir"]) == ("vwap", "important", -1) and e["id"] == f"BTC-USD:vwap:{DAY}:dn"
    up = det(cframe([100.0] * 46 + [99.0, 101.0]), held=True, levels=False)
    assert [(x["type"], x["dir"]) for x in up] == [("vwap", 1)]
    assert det(cframe([100.0] + [101.0] * 46 + [101.2]), held=True, levels=False) == []       # above it all along


@pytest.mark.parametrize("last, expected", [(106.0, 1), (94.0, -1), (104.0, 0), (96.0, 0)])
def test_a_move_over_2_5_times_the_daily_atr(last, expected):
    got = [e for e in det(cframe([100.0, 100.0, 100.0, last]), prev=100.0, atr_pct=2.0) if e["type"] == "move"]
    if expected:
        (e,) = got
        assert (e["severity"], e["dir"], e["id"]) == ("important", expected, f"BTC-USD:move:{DAY}:{'up' if expected > 0 else 'dn'}")
        assert fmt.pct((last / 100 - 1) * 100) in e["title_ro"]
    else:
        assert got == []


def test_no_move_without_an_atr_or_a_previous_close():
    df = cframe([100.0, 100.0, 100.0, 130.0])
    assert det(df, atr_pct=None) == [] and det(df, prev=None) == []


def volume_frame(last_vol, days=3):
    n = 96 * days
    vols = [1000.0] * n
    vols[-1] = last_vol
    return cframe([100.0] * n, vols=vols + [1000.0])


def test_volume_over_three_times_the_same_time_of_day():
    (e,) = det(volume_frame(5000.0))
    assert (e["type"], e["severity"], e["id"]) == ("volume", "info", "BTC-USD:volume:2026-12-08T11:45:00Z")
    assert det(volume_frame(2500.0)) == []


def test_volume_falls_back_to_the_last_50_bars_without_earlier_days():
    vols = [1000.0] * 60 + [5000.0]
    assert kinds(det(cframe([100.0] * 61, vols=vols + [1000.0]))) == ["volume"]
    assert det(cframe([100.0] * 8, vols=[1000.0] * 7 + [9000.0, 1000.0])) == []              # too few bars to judge


def test_bars_without_volume_give_no_volume_events():
    assert det(cframe([100.0] * 60, vols=[np.nan] * 61)) == []


def test_detect_is_quiet_on_junk_input():
    assert det(None) == [] and det(pd.DataFrame()) == [] and det(pd.DataFrame({"x": [1]})) == []
    with pytest.raises(ValueError):
        radar.detect("X", "X", None, None, None, 1.0, 1.0, datetime(2026, 12, 8, 12, 0))


# ------------------------------------------------------------------------------------------------ provisional (Level 3)

def daily_frame(n=640, seed=3):
    return make_ohlcv(n=n, seed=seed, start="2024-02-01")


INST = {"symbol": "AAA", "name": "Alpha", "cls": "stock_us", "currency": "USD", "exchange": "US", "tradable": True}


SCAN_NOW = pd.Timestamp("2026-12-08 15:37", tz="UTC")
CASES = [("stock_us", "US", "USD")] * 8 + [("crypto", "CRYPTO", "USD"), ("forex", "FX", "USD"), ("etf", "XETRA", "EUR")]
FX = {"USD": 1.0, "EUR": 1.0}


@pytest.fixture(scope="module")
def nightly(tmp_path_factory):
    """Pass 1 over synthetic instruments of four classes, as the deep scan runs it: one pool, then pass 2 for each (the
    eight stock_us ones are the review's own case)."""
    tmp = tmp_path_factory.mktemp("pass1")
    insts, frames, results = [], {}, []
    for k, (cls, ex, cur) in enumerate(CASES):
        inst = Instrument(f"S{k}", f"Name{k}", cls, ex, cur, "US", True)
        df = make_ohlcv(n=520, seed=10 + k, start="2024-04-01")
        df["volume"] = df["volume"] * 1000                       # liquid, so no liquidity flag is in the way
        insts.append(inst)
        frames[inst.symbol] = df
        results.append(pipeline.pass1(inst, df, tmp, now=SCAN_NOW))
    return SimpleNamespace(insts=insts, frames=frames, results=results, pool=pipeline.pools(results))


def row_stats(nightly, k):
    """The ``stats`` of the instrument's row of scan:plans, through the very JSON the store keeps."""
    return json.loads(fsutil.dumps_json(pipeline.stats_to_json(pipeline.signal_stats(nightly.results[k], nightly.pool))))


def view_of(inst):
    return {"symbol": inst.symbol, "name": inst.name, "cls": inst.cls, "currency": inst.currency,
            "exchange": inst.exchange, "tradable": True, "country": "US"}


@pytest.mark.parametrize("mood", ["PRUDENȚĂ", "PERICOL"])
@pytest.mark.parametrize("buy, sell, rr", [(65, 35, 1.5), (52, 48, 0.1)])
def test_the_provisional_verdict_is_the_nightly_one_on_the_same_closed_bars(nightly, monkeypatch, mood, buy, sell, rr):
    monkeypatch.setattr(config, "BUY_SCORE", buy)               # the looser thresholds give buys and sells to compare too
    monkeypatch.setattr(config, "SELL_SCORE", sell)
    monkeypatch.setattr(config, "MIN_RR_T1", rr)
    verdicts = set()
    for k, (inst, p) in enumerate(zip(nightly.insts, nightly.results)):
        advice, _ = pipeline.pass2(p, nightly.pool, mood, FX, None, scan_date=date(2026, 12, 8))
        got = radar.provisional(view_of(inst), nightly.frames[inst.symbol], row_stats(nightly, k), mood, SCAN_NOW)
        assert (got["v"], got["sc"], got["cf"], got["hl"]) == (
            VERDICT_CODE[advice.verdict], advice.score, CONFIDENCE_CODE[advice.confidence], advice.headline_ro), inst.symbol
        assert set(got) == {"v", "sc", "cf", "hl", "t"} and got["t"] == "2026-12-08T15:37:00Z"
        verdicts.add(got["v"])
    assert "S" in verdicts and ("B" in verdicts or (buy, rr) == (65, 1.5))          # a sell is compared; a buy, once it can be


def same(a, b):
    return a == b or (isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b))


def test_the_published_statistics_come_back_exactly(nightly):
    for p in nightly.results[:3]:
        stats = pipeline.signal_stats(p, nightly.pool)
        again = pipeline.stats_from_json(json.loads(fsutil.dumps_json(pipeline.stats_to_json(stats))))
        voting = {sid: st for sid, st in stats.items() if st.edge > 0}
        assert voting and set(again) == set(voting)                                         # only what can vote is kept
        assert all(same(getattr(again[sid], f), getattr(st, f)) for sid, st in voting.items() for f in vars(st))
    assert pipeline.stats_from_json(None) is None and pipeline.stats_from_json([1]) is None
    assert pipeline.stats_from_json({"a": [1, 2], "b": [1] * 8 + ["q"], 3: [1] * 8 + ["c"], "c": ["x"] * 8 + ["c"]}) == {}
    kept = pipeline.stats_from_json({"a": [3, 2.0, 0.6, 0.6, 0.5, 0.1, 0.0, None, "s"]})["a"]
    assert (kept.n, kept.label, kept.edge) == (3, "slab", 0.1) and math.isnan(kept.t)


def test_the_provisional_verdict_needs_statistics_and_history(nightly):
    inst, df = nightly.insts[0], nightly.frames["S0"]
    assert radar.provisional(view_of(inst), df, None, "PRUDENȚĂ", SCAN_NOW) is None        # a row without stats
    none = radar.provisional(view_of(inst), df, {}, "PRUDENȚĂ", SCAN_NOW)                    # stats with no positive edge
    assert (none["v"], none["sc"]) == ("W", 50)
    voted = radar.provisional(view_of(inst), df, row_stats(nightly, 0), "PRUDENȚĂ", SCAN_NOW)
    assert voted["sc"] != 50                                                                 # the published statistics speak
    assert radar.provisional(view_of(inst), df.tail(200), row_stats(nightly, 0), "PRUDENȚĂ", SCAN_NOW) is None


def test_the_forming_daily_bar_comes_from_the_15m_bars():
    daily = make_ohlcv(n=30, seed=1, start="2026-10-20")
    closed15 = radar._prepare(us_day(DAY, [100.0, 103.0, 99.0, 101.0, 101.0]), "AAA", "stock_us", NOW_US)
    full, forming = radar._daily_with_today(daily, "AAA", "stock_us", closed15, NOW_US)
    assert forming
    assert full.index[-1] == pd.Timestamp(DAY) and len(full) == len(daily[daily.index < DAY]) + 1
    today = full.iloc[-1]
    assert (today["open"], today["close"]) == (closed15["open"].iloc[0], 101.0)
    assert today["high"] == closed15["high"].max() and today["low"] == closed15["low"].min()
    assert today["volume"] == daily["volume"].iloc[-20:].median()                            # neutral, not a half day


# ------------------------------------------------------------------------------------------------ run: the world

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(radar.newsfeed, "collect", lambda *a, **k: [])
    monkeypatch.setattr(radar.cal, "fetch_week", lambda *a, **k: [])
    monkeypatch.setattr(radar.cal, "earnings_window", lambda *a, **k: [])
    monkeypatch.setattr(radar, "load_daily", lambda symbols: {})
    monkeypatch.setattr(radar, "_sleep", lambda s: None)
    monkeypatch.delenv("TRADER_BASE_URL", raising=False)


class FakeTelegram:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def enabled(self):
        return True

    def send(self, text, silent=False):
        self.sent.append(text)
        return self.ok


class FlakyStore(LocalStore):
    def __init__(self, root, fail_get=(), fail_put=()):
        super().__init__(root)
        self.fail_get, self.fail_put = set(fail_get), set(fail_put)

    def get(self, key):
        if key in self.fail_get:
            self._failed_reads.add(key)
            raise StoreError(f"cannot read {key!r}")
        return super().get(key)

    def put(self, key, value):
        if key in self.fail_put:
            raise StoreError(f"cannot write {key!r}")
        return super().put(key, value)


def inst(symbol, name, cls="stock_us", ex="US", cur="USD", tradable=True):
    return Instrument(symbol, name, cls, ex, cur, "US", tradable)


UNIVERSE = [inst("AAPL", "Apple Inc."), inst("MSFT", "Microsoft Corp"), inst("^GSPC", "S&P 500", "index", "INDEX"),
            inst("BTC-USD", "Bitcoin", "crypto", "CRYPTO"), inst("ETH-USD", "Ethereum", "crypto", "CRYPTO")]


def row(symbol, name, cls="stock_us", plan=None, atr=2.0, last=100.0, verdict="B", conf="R", sc=None):
    return {"s": symbol, "n": name, "c": cls, "cur": "USD", "plan": plan, "atr": atr, "last": last,
            "prev_close": last, "verdict": verdict, "conf": conf, "zones": [], **({"sc": sc} if sc else {})}


PLANS = {"date": "2026-12-07", "top": [{"s": "AAPL", "n": "Apple Inc.", "c": "stock_us", "cur": "USD", "v": "B", "sc": 80,
                                        "cf": "R", "l": 101.0, "plan": PLAN, "ap": 2.0}],
         "plans": [row("AAPL", "Apple Inc.", plan=PLAN, last=101.0, sc=80),
                   row("MSFT", "Microsoft Corp", last=98.0, verdict="W", conf="M"),
                   row("^GSPC", "S&P 500", "index", atr=40.0, last=5000.0)]}
STATE = {"v": 1, "settings": {"account": 10000, "currency": "EUR", "risk_pct": 1.0}, "stars": [],
         "positions": [{"id": "p1", "symbol": "MSFT", "entry": 97.0, "qty": 10, "date": "2026-12-01", "stop": 96.0}]}
US_FRAMES = {"AAPL": lambda: us_day(DAY, [101.5, 101.2, 100.8, 99.95, 99.95]),
             "MSFT": lambda: us_day(DAY, [98.0, 97.5, 97.0, 96.5, 96.5], over={3: {"low": 95.8}}),
             "^GSPC": lambda: us_day(DAY, [5000.0, 5004.0, 5008.0, 5010.0, 5010.0])}


def fetcher(frames):
    calls = []

    def fetch(symbols):
        calls.append(list(symbols))
        return {s: frames[s]() for s in symbols if s in frames}
    fetch.calls = calls
    return fetch


def world(tmp_path, plans=PLANS, state=STATE, ledger=None, bundle=None, store_cls=LocalStore, **kw):
    store = store_cls(tmp_path, **kw)
    for key, value in (("scan:plans", plans), ("state:owner", state), ("paper:ledger", ledger), ("live:bundle", bundle)):
        if value is not None:
            LocalStore.put(store, key, json.dumps(value))
    return store


def go(store, frames=US_FRAMES, telegram=None, now=NOW_US, movers=(), universe=UNIVERSE):
    telegram = FakeTelegram() if telegram is None else telegram
    result = radar.run(store, fetcher(frames), lambda: list(movers), telegram, now=now, universe=universe)
    return result, telegram


def stored(store, key="live:bundle"):
    return LocalStore.get_json(store, key)


def by_type(bundle, kind):
    return [e for e in bundle["radar"] if e["type"] == kind]


def test_a_run_writes_the_bundle_and_sends_the_alerts(tmp_path):
    store = world(tmp_path)
    result, tg = go(store)
    assert set(result) == {"events", "alerts_sent", "watch", "errors"}
    assert result["alerts_sent"] == 2 and result["events"] == 2 and result["watch"] >= 4
    bundle = stored(store)
    assert list(bundle) == ["schema", "updated_at", "radar", "market", "news", "calendar", "earnings", "mood", "prov",
                            "meta"]                                                           # no 15m bars in the store
    assert not list(tmp_path.glob("live__intra*"))
    assert bundle["schema"] == 1 and bundle["updated_at"] == "2026-12-08T15:37:00Z"
    entry, stop = by_type(bundle, "entry")[0], by_type(bundle, "stop")[0]
    assert (entry["id"], entry["symbol"], entry["severity"], entry["held"], entry["tradable"]) == \
        (f"AAPL:entry:{DAY}", "AAPL", "important", False, True)
    assert (stop["id"], stop["severity"], stop["held"], stop["cls"], stop["cur"]) == \
        (f"MSFT:stop:{DAY}", "urgent", True, "stock_us", "USD")
    assert set(entry) == {"id", "t", "symbol", "name", "type", "held", "starred", "dir", "tradable", "cls", "cur",
                          "severity", "title_ro", "text_ro", "short_term", "link"}
    assert "96,00" in stop["title_ro"] and "95,80" in stop["text_ro"]                       # prices via trader.fmt
    assert bundle["market"] == [{"s": "^GSPC", "n": "S&P 500", "l": 5010.0, "ch": 0.2, "t": "2026-12-08T15:30:00Z"}]
    assert "xStation" in stop["text_ro"] and "96,50" in stop["text_ro"] and "vinde acum" not in stop["text_ro"]   # a wick
    meta = bundle["meta"]
    assert meta["seen_as"] == {entry["id"]: "important", stop["id"]: "urgent:held"}
    assert meta["bars_seen"] == {s: "2026-12-08T15:15:00Z" for s in ("AAPL", "MSFT", "^GSPC")}
    assert meta["radar_ok_at"] == bundle["updated_at"] and set(meta["seen"]) == {entry["id"], stop["id"]}
    assert len(tg.sent) == 2 and "MSFT" in tg.sent[0]                                        # the urgent stop goes first
    assert tg.sent[1].startswith("<b>AAPL a atins prețul de intrare (100,00)</b>")


def test_the_second_run_dedupes(tmp_path):
    store = world(tmp_path)
    go(store)
    again, tg = go(store, now=NOW_US + pd.Timedelta(minutes=15))
    assert again["alerts_sent"] == 0 and tg.sent == []
    bundle = stored(store)
    ids = [e["id"] for e in bundle["radar"]]
    assert len(ids) == len(set(ids)) == 2 and bundle["updated_at"] == "2026-12-08T15:52:00Z"


def test_quiet_hours_hold_back_an_alert_but_not_a_held_stop(tmp_path):
    now = pd.Timestamp("2026-12-08 01:07", tz="UTC")                                         # 03:07 in Bucharest
    plans = {"top": [{"s": "ETH-USD", "n": "Ethereum", "c": "crypto", "cur": "USD", "v": "B", "sc": 80, "cf": "R",
                      "l": 101.0, "plan": PLAN, "ap": 2.0}],
             "plans": [row("ETH-USD", "Ethereum", "crypto", plan=PLAN, last=101.0), row("BTC-USD", "Bitcoin", "crypto")]}
    state = {**STATE, "positions": [{"id": "p9", "symbol": "BTC-USD", "entry": 100.0, "qty": 1, "date": "2026-12-01",
                                     "stop": 96.0}]}
    start = now.floor("15min") - pd.Timedelta(minutes=15 * 4)
    frames = {"ETH-USD": lambda: frame([101.5, 101.0, 100.4, 99.95, 99.95], start),
              "BTC-USD": lambda: frame([99.0, 98.0, 97.0, 96.5, 96.5], start, over={3: {"low": 95.0}})}
    store = world(tmp_path, plans=plans, state=state)
    result, tg = go(store, frames=frames, now=now)
    bundle = stored(store)
    assert {e["type"] for e in bundle["radar"]} == {"entry", "stop"}                         # both are in the feed
    assert result["alerts_sent"] == 1 and len(tg.sent) == 1 and "Bitcoin" in tg.sent[0]       # only the held stop sent
    assert list(bundle["meta"]["seen"]) == [f"BTC-USD:stop:{DAY}"]                           # the entry may still go out
    later, tg2 = go(store, frames=frames, now=pd.Timestamp("2026-12-08 05:07", tz="UTC"))     # 07:07 local: not quiet
    assert later["alerts_sent"] == 0                                                         # but it is 4 hours old: news no more


def test_a_held_symbol_without_advice_raises_no_stop_and_the_others_go_on(tmp_path):
    state = {**STATE, "positions": [{"id": "p1", "symbol": "MSFT", "entry": 0, "qty": 10, "date": "2026-12-01", "stop": 96.0},
                                    {"id": "p2", "symbol": "AAPL", "entry": 100.0, "qty": 5, "date": "2026-12-01",
                                     "stop": 99.8}]}
    store = world(tmp_path, state=state)
    result, tg = go(store)
    bundle = stored(store)
    assert [e["symbol"] for e in by_type(bundle, "stop")] == ["AAPL"]                        # no stop alert for MSFT
    assert any("MSFT" in err and "lipsesc datele" in err for err in result["errors"])        # None is not an action
    assert bundle["meta"]["errors"] == result["errors"]
    assert all("MSFT" not in m for m in tg.sent)


def test_a_failed_read_of_paper_ledger_skips_the_paper_step_and_changes_nothing(tmp_path):
    ledger = {**paper.new_ledger(), "short": [{"id": "x", "symbol": "AAPL", "status": "pending", "t": "2026-12-08T10:00:00Z"}]}
    store = world(tmp_path, ledger=ledger, store_cls=FlakyStore, fail_get={"paper:ledger"})
    path = store._path("paper:ledger")
    before = path.read_bytes()
    result, tg = go(store)
    assert path.read_bytes() == before
    assert any("paper:ledger" in e for e in result["errors"]) and stored(store)["schema"] == 1
    assert len(tg.sent) == 2                                                                  # the alerts do not need it


def test_a_failed_read_of_the_old_bundle_sends_nothing_and_writes_nothing(tmp_path):
    bundle = {"schema": 1, "updated_at": "2026-12-08T15:00:00Z", "radar": [], "meta": {"seen": {"old:id": "2026-12-08T09:00:00Z"}}}
    store = world(tmp_path, bundle=bundle, store_cls=FlakyStore, fail_get={"live:bundle"})
    path = store._path("live:bundle")
    before = path.read_bytes()
    result, tg = go(store)
    assert tg.sent == [] and path.read_bytes() == before and result["alerts_sent"] == 0
    assert any("live:bundle" in e for e in result["errors"])


def test_a_failed_read_of_the_owner_state_sends_nothing_but_the_events_can_still_go_out_later(tmp_path):
    store = world(tmp_path, store_cls=FlakyStore, fail_get={"state:owner"})
    result, tg = go(store)
    assert tg.sent == [] and any("state:owner" in e for e in result["errors"])
    bundle = stored(store)
    assert bundle["meta"]["seen"] == {} and [e["id"] for e in bundle["radar"]] == [f"AAPL:entry:{DAY}"]
    healthy = LocalStore(tmp_path)
    LocalStore.put(healthy, "state:owner", json.dumps(STATE))
    again, tg2 = go(healthy)
    assert again["alerts_sent"] == 2 and len(tg2.sent) == 2                                   # nothing was marked as seen


def test_nothing_is_sent_when_the_bundle_cannot_be_written(tmp_path):
    store = world(tmp_path, store_cls=FlakyStore, fail_put={"live:bundle"})
    result, tg = go(store)
    assert tg.sent == [] and result["alerts_sent"] == 0 and any("live:bundle" in e for e in result["errors"])
    assert not store._path("live:bundle").exists()


def test_a_message_telegram_refuses_is_tried_again_on_the_next_run(tmp_path):
    store = world(tmp_path)
    result, tg = go(store, telegram=FakeTelegram(ok=False))
    assert result["alerts_sent"] == 0 and len(tg.sent) == 2
    assert stored(store)["meta"]["seen"] == {}                                                # not marked: nothing was delivered
    again, tg2 = go(store, now=NOW_US + pd.Timedelta(minutes=15))
    assert again["alerts_sent"] == 2 and len(tg2.sent) == 2
    final, tg3 = go(store, now=NOW_US + pd.Timedelta(minutes=30))
    assert final["alerts_sent"] == 0


def test_no_telegram_means_no_alerts_and_no_seen_ids(tmp_path):
    store = world(tmp_path)
    for off in (None, False):
        result = radar.run(store, fetcher(US_FRAMES), lambda: [], off, now=NOW_US, universe=UNIVERSE)
        assert result["alerts_sent"] == 0
    assert stored(store)["meta"]["seen"] == {} and len(by_type(stored(store), "stop")) == 1


def test_the_owners_alert_switches_apply(tmp_path):
    state = {**STATE, "settings": {**STATE["settings"], "alerts": {"telegram": True, "types": ["stop"]}}}
    store = world(tmp_path, state=state)
    result, tg = go(store)
    assert result["alerts_sent"] == 1 and "MSFT" in tg.sent[0]


def test_a_symbol_that_has_no_data_is_noted_once(tmp_path):
    store = world(tmp_path)
    result, _ = go(store, frames={"AAPL": US_FRAMES["AAPL"]})
    assert sum("fără date" in e for e in result["errors"]) == 1


def test_a_failing_fetcher_does_not_stop_the_run(tmp_path):
    store = world(tmp_path)

    def boom(symbols):
        raise RuntimeError("yahoo is down")
    result = radar.run(store, boom, lambda: (_ for _ in ()).throw(RuntimeError("no movers")), FakeTelegram(),
                       now=NOW_US, universe=UNIVERSE)
    assert any("yahoo is down" in e for e in result["errors"]) and any("no movers" in e for e in result["errors"])
    assert stored(store)["schema"] == 1


def test_movers_outside_the_universe_are_left_out(tmp_path):
    store = world(tmp_path)
    fetch = fetcher(US_FRAMES)
    radar.run(store, fetch, lambda: ["ZZZZ", "MSFT"], FakeTelegram(), now=NOW_US, universe=UNIVERSE)
    assert "ZZZZ" not in fetch.calls[0] and "MSFT" in fetch.calls[0]


# ------------------------------------------------------------------------------------------------ run: paper trading

def open_crypto_trade():
    led = paper.new_ledger()
    plan = {"e": 100.0, "ea": None, "s": 90.0, "t1": 115.0, "t2": 130.0}
    paper.queue_picks(led, [{"s": "BTC-USD", "n": "Bitcoin", "c": "crypto", "cur": "USD", "sc": 80, "cf": "R", "v": "B",
                             "l": 100.0, "plan": plan}], "2026-12-06")
    daily = pd.DataFrame({"open": [100.0, 100.0], "high": [101.0, 101.0], "low": [99.0, 99.0], "close": [100.0, 100.0],
                          "volume": [1e6, 1e6]}, index=pd.to_datetime(["2026-12-06", "2026-12-07"]))
    paper.update_daily(led, {"BTC-USD": daily}, {"BTC-USD": "B"}, "2026-12-07", now="2026-12-08T01:00:00Z")
    assert [t["status"] for t in led["trades"]] == ["open"]
    return led


def test_paper_events_reach_the_feed_but_never_telegram_and_never_as_urgent(tmp_path):
    now = pd.Timestamp("2026-12-08 05:07", tz="UTC")
    closes = [100.5] * 96 + [100.5] * 12 + [95.0, 94.0, 93.0, 92.0] + [92.0] * 5            # 12-07 whole, 12-08 to 05:00
    frames = {"BTC-USD": lambda: frame(closes, "2026-12-07 00:00", over={109: {"low": 89.0}})}
    store = world(tmp_path, ledger=open_crypto_trade(), plans={}, state={})
    before = stored(store, "paper:ledger")
    result, tg = go(store, frames=frames, now=now)
    bundle = stored(store)
    closed = [e for e in bundle["radar"] if e["type"] == "closed"]
    assert len(closed) == 1 and closed[0]["id"].startswith("paper:") and closed[0]["severity"] == "info"
    assert (closed[0]["held"], closed[0]["starred"]) == (False, False) and closed[0]["t"] == "2026-12-08T05:07:00Z"
    assert not [e for e in bundle["radar"] if e["severity"] == "urgent" and e["id"].startswith("paper:")]
    assert all("Paper trading" not in m for m in tg.sent)                                     # the ledger is virtual money
    after = stored(store, "paper:ledger")
    assert after != before and [t["status"] for t in after["trades"]] == ["closed"]            # the ledger was written
    quiet, _ = go(store, frames=frames, now=now)
    assert stored(store, "paper:ledger") == after                                             # unchanged: not written again


def test_paper_severities_are_capped_at_important():
    base = {"id": "paper:x:closed", "type": "closed", "symbol": "A", "name": "A", "t": "x", "severity": "urgent",
            "title_ro": "t", "text_ro": "t", "link": "#/scor"}
    now = pd.Timestamp("2026-12-08 12:00", tz="UTC")
    assert radar._paper_event(base, now)["severity"] == "info"
    assert radar._paper_event({**base, "why": "fara_date"}, now)["severity"] == "important"
    assert radar._paper_event({**base, "type": "split_check"}, now)["severity"] == "important"
    assert radar._paper_event(base, now)["held"] is False


def test_trend_events_are_recorded_as_short_term_paper_trades(tmp_path):
    now = pd.Timestamp("2026-12-08 12:07", tz="UTC")
    start = pd.Timestamp("2026-12-08 12:00", tz="UTC") - pd.Timedelta(minutes=15 * 61)
    frames = {"BTC-USD": lambda: frame(jump_series() + [112.0], start)}
    store = world(tmp_path, plans={}, state={})
    result, _ = go(store, frames=frames, now=now)
    trend = by_type(stored(store), "trend")
    assert len(trend) == 1 and trend[0]["tradable"] is True and trend[0]["cls"] == "crypto"
    short = stored(store, "paper:ledger")["short"]
    assert [(s["id"], s["status"]) for s in short] == [(trend[0]["id"], "pending")]
    assert _.sent == []                                                                       # info: not sent


# ------------------------------------------------------------------------------------------------ run: calendar, news, earnings

def release(rid="ff-aaa", t="2026-12-08T13:30:00Z", impact=3, **kw):
    return {"id": rid, "t": t, "title": "CPI m/m", "cur": "USD", "impact": impact, "forecast": "0.3%", "previous": "0.2%",
            "kb": "us_cpi", "name_ro": "Inflația în SUA (CPI)", "what_ro": "x", "why_ro": "y", "above_ro": "a",
            "below_ro": "b", "learn_ro": "l", **kw}


def test_event_soon_thirty_minutes_before_an_impact_3_release(tmp_path, monkeypatch):
    monkeypatch.setattr(radar.cal, "fetch_week", lambda *a, **k: [release(), release("ff-bbb", impact=2),
                                                                   release("ff-ccc", "2026-12-08T14:30:00Z")])
    store = world(tmp_path, plans={}, state={})
    now = pd.Timestamp("2026-12-08 13:07", tz="UTC")
    result, tg = go(store, frames={}, now=now)
    bundle = stored(store)
    soon = by_type(bundle, "event_soon")
    assert [e["id"] for e in soon] == ["event_soon:ff-aaa"] and soon[0]["severity"] == "important"
    assert "15:30" in soon[0]["text_ro"] and "0,3%" in soon[0]["text_ro"]                      # Bucharest time (UTC+2)
    assert bundle["meta"]["calendar_ok_at"] == "2026-12-08T13:07:00Z" and len(bundle["calendar"]) == 3
    assert len(tg.sent) == 1                                                                   # the "event" switch is on


def test_the_calendar_is_refreshed_hourly_and_a_failure_keeps_the_last_copy(tmp_path, monkeypatch):
    calls = []
    answers = [[release()], [], [release("ff-new")]]
    monkeypatch.setattr(radar.cal, "fetch_week", lambda *a, **k: calls.append(1) or answers[len(calls) - 1])
    store = world(tmp_path, plans={}, state={})
    t0 = pd.Timestamp("2026-12-08 08:00", tz="UTC")
    go(store, frames={}, now=t0)
    go(store, frames={}, now=t0 + pd.Timedelta(minutes=30))
    assert len(calls) == 1                                                                     # not older than 60 minutes
    result, _ = go(store, frames={}, now=t0 + pd.Timedelta(minutes=75))
    bundle = stored(store)
    assert len(calls) == 2 and [e["id"] for e in bundle["calendar"]] == ["ff-aaa"]            # [] = keep the last good copy
    assert bundle["meta"]["calendar_ok_at"] == "2026-12-08T08:00:00Z"                          # and its time stays
    assert any(e.startswith("calendar") for e in result["errors"])
    go(store, frames={}, now=t0 + pd.Timedelta(minutes=90))
    assert [e["id"] for e in stored(store)["calendar"]] == ["ff-new"]


def test_the_reaction_is_measured_for_impact_3_releases_only(tmp_path):
    seeded = {"schema": 1, "radar": [], "news": [], "earnings": [], "mood": {}, "market": [], "prov": {}, "intra": {},
              "calendar": [release(), release("ff-low", impact=2)],
              "meta": {"calendar_ok_at": "2026-12-08T14:30:00Z", "earnings_ok_at": "2026-12-08T06:00:00Z", "seen": {}}}
    store = world(tmp_path, plans={}, state={}, bundle=seeded)
    now = pd.Timestamp("2026-12-08 14:37", tz="UTC")                                           # 67 minutes after 13:30
    closes = {"ES=F": [5000.0, 5000.0, 4990.0, 4980.0, 4970.0, 4960.0, 4950.0, 4940.0, 4930.0, 4920.0, 4910.0, 4900.0,
                       4900.0, 4900.0, 4900.0, 4900.0, 4900.0],
              "EURUSD=X": [1.1] * 17, "NQ=F": [15000.0] * 17, "GC=F": [3000.0] * 17, "BTC-USD": [90000.0] * 17}
    frames = {s: (lambda c=c: frame(c, "2026-12-08 12:00")) for s, c in closes.items()}
    result, tg = go(store, frames=frames, now=now)
    bundle = stored(store)
    high, low = bundle["calendar"]
    assert high["reaction"]["window_min"] == 60 and set(high["reaction"]) == {"ES=F", "NQ=F", "EURUSD=X", "GC=F",
                                                                              "BTC-USD", "window_min"}
    assert high["reaction"]["ES=F"] < 0 and high["reaction"]["NQ=F"] == 0 and "reaction" not in low
    reactions = by_type(bundle, "event_reaction")
    assert sorted(e["id"] for e in reactions) == ["event_reaction:ff-aaa:15", "event_reaction:ff-aaa:60"]
    assert all(e["severity"] == "info" for e in reactions) and "S&P 500" in reactions[0]["text_ro"]
    assert tg.sent == []                                                                       # info is never sent


def test_a_fetch_of_the_reaction_symbols_only_when_a_release_is_due(tmp_path):
    store = world(tmp_path, plans={}, state={})
    fetch = fetcher({})
    radar.run(store, fetch, lambda: [], FakeTelegram(), now=NOW_US, universe=UNIVERSE)
    assert "ES=F" not in sum(fetch.calls, [])


def test_news_is_enriched_only_when_new_and_failures_keep_the_last_copy(tmp_path, monkeypatch):
    item = {"id": "n1", "t": "2026-12-08T15:20:00Z", "title": "Apple faces a lawsuit", "source": "X", "link": None,
            "symbols": [], "group": "general"}
    answers = {"items": [item]}
    seen_batches = []

    def collect(watch, slot, names, held, now=None, errors=None, classes=None, **k):
        collect.args = (list(watch), slot, held, classes)
        if answers["items"] == "fail":
            errors.append({"source": "CNBC", "url": "u", "error": "Timeout: slow"})
            return []
        return list(answers["items"])

    def enrich(items, universe):
        seen_batches.append([i["id"] for i in items])
        return [{**i, "symbols": ["MSFT"], "cat": "lawsuit", "dir": -1, "strength": 3, "label_ro": "Proces",
                 "means_ro": "m", "impact_ro": "i", "action_ro": "Verifică stop-ul."} for i in items]
    monkeypatch.setattr(radar.newsfeed, "collect", collect)
    monkeypatch.setattr(radar.newsimpact, "enrich", enrich)
    store = world(tmp_path)
    go(store)
    assert collect.args[1] == (NOW_US.minute // 15) % 4 == 2 and collect.args[2] == ["MSFT"]  # slot, the held symbols
    assert collect.args[3]["AAPL"] == "stock_us"                                              # Google query classes
    bundle = stored(store)
    news = by_type(bundle, "news")
    assert [e["id"] for e in news] == ["MSFT:news:n1"] and news[0]["severity"] == "important" and news[0]["held"] is True
    assert news[0]["t"] == "2026-12-08T15:37:00Z"                                              # detection time, not the article's
    assert [i["id"] for i in bundle["news"]] == ["n1"] and bundle["meta"]["news_ok_at"] == "2026-12-08T15:37:00Z"
    go(store, now=NOW_US + pd.Timedelta(minutes=15))
    assert seen_batches == [["n1"]]                                                            # the second run: nothing new
    answers["items"] = "fail"
    result, _ = go(store, now=NOW_US + pd.Timedelta(minutes=30))
    kept = stored(store)
    assert [i["id"] for i in kept["news"]] == ["n1"] and kept["meta"]["news_ok_at"] == "2026-12-08T15:52:00Z"
    assert any("CNBC" in e and "Timeout" in e for e in result["errors"])                       # collect's errors are copied


def test_a_headline_about_a_top_pick_needs_strength_3(tmp_path):
    now = NOW_US
    item = {"id": "n2", "t": "2026-12-08T15:20:00Z", "title": "T", "symbols": ["AAPL"], "dir": 1, "strength": 2}
    assert radar._news_events([item], set(), {"AAPL"}, now, {}) == []
    assert len(radar._news_events([{**item, "strength": 3}], set(), {"AAPL"}, now, {})) == 1
    assert len(radar._news_events([item], {"AAPL"}, {"AAPL"}, now, {})) == 1                   # held: strength 2 is enough
    assert radar._news_events([{**item, "t": "2026-12-08T01:00:00Z", "strength": 3}], {"AAPL"}, set(), now, {}) == []


def test_earnings_are_refreshed_once_a_day_after_06_utc(tmp_path, monkeypatch):
    calls = []
    rows = [{"symbol": "AVGO", "name": "Broadcom", "date": "2026-12-11", "time": "amc", "eps_fc": 1.85}]
    monkeypatch.setattr(radar.cal, "earnings_window", lambda *a, **k: calls.append(k.get("today")) or rows)
    store = world(tmp_path, plans={}, state={})
    run_at = lambda s: go(store, frames={}, now=pd.Timestamp(s, tz="UTC"))                     # noqa: E731
    run_at("2026-12-08 05:52")
    assert calls == []                                                                         # too early
    run_at("2026-12-08 06:07")
    assert len(calls) == 1 and stored(store)["earnings"] == rows
    run_at("2026-12-08 06:22")
    assert len(calls) == 1                                                                     # already done today
    run_at("2026-12-09 05:52")
    assert len(calls) == 1
    run_at("2026-12-09 06:07")
    assert len(calls) == 2


# ------------------------------------------------------------------------------------------------ run: mood, provisional

def test_a_mood_change_is_an_important_event(tmp_path, monkeypatch):
    old = {"schema": 1, "radar": [], "news": [], "earnings": [], "market": [], "prov": {}, "intra": {}, "calendar": [],
           "mood": {"level": "PRUDENȚĂ", "text_ro": "x", "drivers": [], "t": "2026-12-08T14:00:00Z"},
           "meta": {"earnings_ok_at": "2026-12-08T06:00:00Z", "seen": {}}}
    monkeypatch.setattr(radar, "load_daily", lambda symbols: {"^GSPC": make_ohlcv(n=10)})
    monkeypatch.setattr(radar, "_mood_step", lambda *a, **k: {"level": "PERICOL", "text_ro": "Pericol: VIX", "drivers": ["VIX 31,0"],
                                                               "t": "2026-12-08T15:37:00Z"})
    store = world(tmp_path, plans={}, state={}, bundle=old)
    result, tg = go(store, frames={})
    bundle = stored(store)
    (e,) = by_type(bundle, "mood")
    assert (e["severity"], e["id"]) == ("important", f"mood:{DAY}:PERICOL") and bundle["mood"]["level"] == "PERICOL"
    assert len(tg.sent) == 1                                                                   # the "move" switch covers it
    again, _ = go(store, frames={}, now=NOW_US + pd.Timedelta(minutes=15))
    assert len(by_type(stored(store), "mood")) == 1                                            # the same level: no new event


def test_the_mood_comes_from_market_mood_on_the_cached_daily_bars():
    daily = {s: make_ohlcv(n=400, seed=i, start="2025-01-02") for i, s in enumerate(radar.daily_mod.MOOD_SYMBOLS)}
    got = radar._mood_step({}, daily, [], pd.Timestamp("2026-12-08 12:00", tz="UTC"), [])
    assert got["level"] in ("LINIȘTE", "PRUDENȚĂ", "PERICOL") and got["t"] == "2026-12-08T12:00:00Z" and got["drivers"]
    assert radar._mood_step({}, {"^GSPC": daily["^GSPC"]}, [], NOW, []) is None               # indices and VIX must all be there


STATS_OF = {s: {f"sig_{s}": [10, 5.0, 0.6, 0.6, 0.5, 0.1, 0.01, 2.0, "c"]} for s in ("AAPL", "MSFT", "^GSPC", "BTC-USD", "EURUSD=X")}


def with_stats(plans, *symbols):
    """The plans with each of `symbols` given its ``stats`` (the nightly statistics of its row)."""
    plans = copy.deepcopy(plans)
    for r in plans["plans"]:
        if r["s"] in symbols:
            r["stats"] = STATS_OF[r["s"]]
    return plans


def spy_provisional(monkeypatch, result=None):
    """A provisional() that records what it was given: {symbol: (stats, the date of the last daily bar)}."""
    calls = {}

    def fake(inst, bars, stats, mood, now):
        calls[inst["symbol"]] = (stats, bars.index[-1])
        return result or {"v": "S", "sc": 30, "cf": "M", "hl": "Semnale slabe · trend în jos", "t": "2026-12-08T15:37:00Z"}
    monkeypatch.setattr(radar, "provisional", fake)
    return calls


def daily_for(monkeypatch, *symbols, n=400):
    monkeypatch.setattr(radar, "load_daily", lambda asked: {s: daily_frame(n=n) for s in asked if s in symbols})


def test_the_provisional_pass_alerts_only_for_held_symbols_and_is_labelled(tmp_path, monkeypatch):
    daily_for(monkeypatch, "MSFT", "AAPL", "^GSPC")
    calls = spy_provisional(monkeypatch)
    plans = with_stats({**PLANS, "top": [{**PLANS["top"][0], "sc": 80}]}, "AAPL", "MSFT", "^GSPC")
    store = world(tmp_path, plans=plans)
    path = store._path("scan:plans")
    raw = path.read_bytes()
    result, tg = go(store)
    bundle = stored(store)
    assert set(bundle["prov"]) == {"MSFT", "AAPL", "^GSPC"} and set(bundle["prov"]["MSFT"]) == {"v", "sc", "cf", "hl", "t"}
    assert {s: c[0] for s, c in calls.items()} == {s: STATS_OF[s] for s in ("MSFT", "AAPL", "^GSPC")}   # the row's own stats
    assert all(c[1] == pd.Timestamp(DAY) for c in calls.values())                           # on top of today's forming bar
    prov = by_type(bundle, "prov")
    assert [e["symbol"] for e in prov] == ["MSFT"]                                             # only the held one: an event
    (e,) = prov
    assert e["severity"] == "important" and e["id"] == f"MSFT:prov:{DAY}:sell"
    assert "provizoriu" in e["title_ro"] + e["text_ro"] and "se confirmă la închidere" in e["text_ro"]
    assert path.read_bytes() == raw                                                            # scan:plans is never written
    said = [m for m in tg.sent if "provizoriu" in m]
    assert len(said) == 1 and "Microsoft Corp" in said[0]                                      # held MSFT only, not AAPL
    held_drop = radar._prov_events({"symbol": "MSFT", "name": "Microsoft"}, {"v": "W", "sc": 55, "cf": "M", "hl": "", "t": ""},
                                   None, {"verdict": "B", "sc": 80}, NOW_US, DAY,
                                   {"cls": "stock_us", "cur": "USD", "tradable": True, "starred": False, "held": True})
    assert [x["id"] for x in held_drop] == [f"MSFT:prov:{DAY}:drop"]                          # 80 -> 55: down 25
    not_held = radar._prov_events({"symbol": "AAPL", "name": "Apple"}, {"v": "S", "sc": 10, "cf": "M", "hl": "", "t": ""},
                                  None, {"verdict": "B", "sc": 80}, NOW_US, DAY,
                                  {"cls": "stock_us", "cur": "USD", "tradable": True, "starred": False, "held": False})
    assert not_held == []
    small = radar._prov_events({"symbol": "MSFT", "name": "M"}, {"v": "W", "sc": 65, "cf": "M", "hl": "", "t": ""}, None,
                               {"verdict": "B", "sc": 80}, NOW_US, DAY,
                               {"cls": "stock_us", "cur": "USD", "tradable": True, "starred": False, "held": True})
    assert small == []                                                                         # only 15 points


def test_a_row_without_statistics_gets_no_provisional_verdict_and_no_event(tmp_path, monkeypatch):
    daily_for(monkeypatch, "MSFT", "AAPL")
    calls = spy_provisional(monkeypatch)
    result, tg = go(world(tmp_path, plans=with_stats(PLANS, "AAPL")))                          # MSFT is held, but has no stats
    bundle = stored(LocalStore(tmp_path))
    assert set(calls) == {"AAPL"} and set(bundle["prov"]) == {"AAPL"} and by_type(bundle, "prov") == []
    assert not any("provizoriu" in m for m in tg.sent)


def test_key_markets_that_trade_get_a_provisional_verdict_too(tmp_path, monkeypatch):
    plans = {"top": [], "plans": [row("BTC-USD", "Bitcoin", "crypto", last=100.0), row("EURUSD=X", "EUR/USD", "forex", last=1.1),
                                  row("^GSPC", "S&P 500", "index", atr=40.0, last=5000.0)]}
    plans = with_stats(plans, "BTC-USD", "EURUSD=X", "^GSPC")
    daily_for(monkeypatch, "BTC-USD", "EURUSD=X", "^GSPC")
    calls = spy_provisional(monkeypatch)
    frames = {"BTC-USD": lambda: frame([100.0] * 6, "2026-12-08 14:15"), "EURUSD=X": lambda: frame([1.1] * 6, "2026-12-08 14:15"),
              "^GSPC": US_FRAMES["^GSPC"]}
    result, tg = go(world(tmp_path, plans=plans, state={}), frames=frames)
    bundle = stored(LocalStore(tmp_path))
    assert set(calls) == {"BTC-USD", "EURUSD=X", "^GSPC"} and set(bundle["prov"]) == set(calls)
    assert by_type(bundle, "prov") == [] and not tg.sent                                       # none of them is held


def test_no_provisional_verdict_from_a_closed_market_or_a_dead_feed(tmp_path, monkeypatch):
    daily_for(monkeypatch, "AAPL", "BTC-USD")
    calls = spy_provisional(monkeypatch)
    plans = with_stats({"top": PLANS["top"], "plans": [row("AAPL", "Apple Inc.", plan=PLAN, last=101.0),
                                                       row("BTC-USD", "Bitcoin", "crypto", last=100.0)]}, "AAPL", "BTC-USD")
    old = {"BTC-USD": lambda: frame([100.0] * 6, "2026-12-08 09:00")}                          # the last closed bar: 10:00
    go(world(tmp_path, plans=plans, state={}), frames={**US_FRAMES, **old}, now=pd.Timestamp("2026-12-13 15:37", tz="UTC"))
    assert "AAPL" not in calls                                                                 # Sunday: the US market is shut
    assert "BTC-USD" not in calls and stored(LocalStore(tmp_path))["prov"] == {}                # and its last bar is days old
    go(LocalStore(tmp_path), frames={**US_FRAMES, **old}, now=NOW_US)
    assert "BTC-USD" not in calls and "AAPL" in calls                                          # a feed that stopped at 10:00


def test_the_provisional_pass_keeps_to_its_budget(tmp_path, monkeypatch):
    daily_for(monkeypatch, "MSFT", "AAPL", n=300)
    monkeypatch.setattr(radar, "PROV_BUDGET_S", -1.0)
    called = []
    monkeypatch.setattr(radar, "provisional", lambda *a: called.append(1))
    store = world(tmp_path, plans=with_stats(PLANS, "AAPL", "MSFT"))
    result, _ = go(store)
    assert called == [] and any("analiză provizorie" in e for e in result["errors"])


# ------------------------------------------------------------------------------------------------ bundle size, notify tie-break

def test_the_bundle_stays_under_its_cap():
    bundle = {"radar": [{"id": str(i), "title_ro": "x" * 3000} for i in range(300)],
              "news": [{"id": str(i), "title": "y" * 3000} for i in range(200)], "calendar": [], "meta": {}}
    fitted = radar._fit_bundle(bundle)
    assert len(fsutil.dumps_json(fitted).encode()) <= radar.MAX_BUNDLE_BYTES
    assert 100 <= len(fitted["radar"]) < 300 and fitted["radar"][0]["id"] == "0"             # the oldest go, the newest stay


def test_the_stored_bundle_holds_no_15m_bars(tmp_path):
    seeded = {"schema": 1, "radar": [], "meta": {}, "intra": {"AAPL": {"t": [1], "o": [1], "h": [1], "l": [1], "c": [1],
                                                                         "v": [1]}}}
    store = world(tmp_path, bundle=seeded)
    go(store)
    assert "intra" not in stored(store) and not list(tmp_path.glob("live__intra*"))          # not even under another key


def test_a_normal_run_is_well_under_the_cap(tmp_path):
    store = world(tmp_path)
    go(store)
    assert store._path("live:bundle").stat().st_size < radar.MAX_BUNDLE_BYTES // 10


def test_dedupe_prefers_the_held_copy_of_an_id():
    older = {"id": "X:entry:d", "t": "2026-12-08T09:00:00Z", "type": "entry", "severity": "important", "held": False, "title_ro": "plain"}
    newer = {**older, "t": "2026-12-08T09:30:00Z", "held": True, "title_ro": "held"}
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    assert notify.select_alerts([older, newer], {}, [], now) == [newer]
    assert notify.select_alerts([newer, older], {}, [], now) == [newer]


def test_two_lots_of_one_symbol_raise_one_stop_event_with_the_highest_stop(tmp_path):
    state = {**STATE, "positions": [{"id": "a", "symbol": "MSFT", "entry": 97.0, "qty": 5, "date": "2026-12-01", "stop": 95.0},
                                    {"id": "b", "symbol": "MSFT", "entry": 97.0, "qty": 5, "date": "2026-12-02", "stop": 96.0}]}
    store = world(tmp_path, state=state)
    go(store)
    (stop,) = by_type(stored(store), "stop")
    assert stop["id"] == f"MSFT:stop:{DAY}" and "96,00" in stop["title_ro"]


def test_an_analyst_headline_is_about_the_company_not_the_broker():
    item = {"id": "n", "cat": "analyst_upgrade", "symbols": ["GS", "AAPL"]}
    assert radar._drop_broker(item)["symbols"] == ["AAPL"]
    assert radar._drop_broker({**item, "symbols": ["GS"]})["symbols"] == ["GS"]                    # it is all there is
    assert radar._drop_broker({**item, "cat": "lawsuit"})["symbols"] == ["GS", "AAPL"]


def test_the_stored_markets_survive_a_closed_market(tmp_path):
    store = world(tmp_path)
    go(store)
    sunday = pd.Timestamp("2026-12-13 15:37", tz="UTC")
    result, _ = go(store, now=sunday)
    bundle = stored(store)
    assert [m["s"] for m in bundle["market"]] == ["^GSPC"] and "intra" not in bundle
    assert bundle["updated_at"] == "2026-12-13T15:37:00Z"


def test_a_clock_without_a_zone_is_refused(tmp_path):
    with pytest.raises(ValueError):
        radar.run(world(tmp_path), fetcher({}), lambda: [], FakeTelegram(), now=datetime(2026, 12, 8, 15, 0))


def test_calendar_figures_get_the_decimal_comma():
    assert radar._ro_decimals("0.3%") == "0,3%" and radar._ro_decimals("1.25M") == "1,25M" and radar._ro_decimals("230K") == "230K"


def test_alerts_are_paced_one_message_at_a_time(tmp_path, monkeypatch):
    pauses = []
    monkeypatch.setattr(radar, "_sleep", pauses.append)
    result, tg = go(world(tmp_path))
    assert len(tg.sent) == 2 and pauses == [radar.SEND_PAUSE_S] and radar.SEND_PAUSE_S >= 1.1       # none before the first


def test_every_event_carries_an_iso_time_and_real_booleans(tmp_path):
    store = world(tmp_path, ledger=open_crypto_trade())
    go(store)
    for e in stored(store)["radar"]:
        assert pd.Timestamp(e["t"]).tzinfo is not None and e["t"].endswith("Z")
        assert isinstance(e["held"], bool) and isinstance(e["starred"], bool) and isinstance(e["short_term"], bool)


def test_one_bad_symbol_does_not_stop_the_others(tmp_path, monkeypatch):
    real = radar.detect

    def flaky(symbol, *args, **kw):
        if symbol == "AAPL":
            raise RuntimeError("bad data")
        return real(symbol, *args, **kw)
    monkeypatch.setattr(radar, "detect", flaky)
    store = world(tmp_path)
    result, _ = go(store)
    assert any("AAPL" in e and "bad data" in e for e in result["errors"])
    assert [e["symbol"] for e in by_type(stored(store), "stop")] == ["MSFT"]


def test_alerts_call_indices_forex_and_crypto_by_name_and_stocks_by_ticker():
    assert radar._who("AAPL", "Apple Inc.", "stock_us") == "AAPL" and radar._who("CSPX.L", "iShares", "etf") == "CSPX.L"
    assert radar._who("^GSPC", "S&P 500", "index") == "S&P 500" and radar._who("GC=F", "Aur", "commodity") == "Aur"
    assert radar._who("BTC-USD", "Bitcoin", "crypto") == "Bitcoin" and radar._who("EURUSD=X", "", "forex") == "EURUSD=X"
    (e,) = det(cframe([101.5, 101.0, 100.4, 99.95]), plan=PLAN)
    assert e["title_ro"].startswith("Test a atins") and e["symbol"] == "BTC-USD"                  # the name; the id keeps the symbol


# ------------------------------------------------------------------------------------------------ fix round 1

def mover_plans():
    plans = copy.deepcopy(PLANS)
    plans["plans"][1]["plan"] = {"e": 99.0, "ea": None, "s": 96.0, "t1": 110.0, "t2": 118.0}      # MSFT has a plan stop
    return plans


MSFT_RISES = {**US_FRAMES, "MSFT": lambda: us_day(DAY, [98.0, 97.5, 97.0, 96.5, 96.4, 96.4],
                                                  over={3: {"low": 95.8}, 4: {"low": 95.7}})}


def at_utc(text):
    return pd.Timestamp(f"2026-12-08 {text}", tz="UTC")


def test_a_held_copy_replaces_a_plain_one_and_reaches_the_owner_in_quiet_hours(tmp_path):
    state = copy.deepcopy(STATE)
    state["settings"]["alerts"] = {"quiet_from": "17:00", "quiet_to": "18:30"}               # 15:00-16:30 UTC
    store = world(tmp_path, plans=mover_plans(), state=state, store_cls=FlakyStore, fail_get={"state:owner"})
    r1, tg1 = go(store, movers=["MSFT"])                                                       # the positions are unknown
    (plain,) = by_type(stored(store), "stop")
    assert (plain["severity"], plain["held"], tg1.sent) == ("important", False, [])
    assert stored(store)["meta"]["bars_seen"] == {}                                            # nothing was evaluated for good
    r2, tg2 = go(LocalStore(tmp_path), frames=MSFT_RISES, now=at_utc("15:52"), movers=["MSFT"])
    (held,) = by_type(stored(LocalStore(tmp_path)), "stop")
    assert (held["severity"], held["held"], held["id"]) == ("urgent", True, plain["id"])
    assert len(tg2.sent) == 1 and "stop-ul tău" in tg2.sent[0]                                 # the entry waits for the day


def test_a_held_stop_outside_quiet_hours_says_so_not_the_plain_text(tmp_path):
    store = world(tmp_path, plans=mover_plans(), store_cls=FlakyStore, fail_get={"state:owner"})
    go(store, movers=["MSFT"])
    r2, tg2 = go(LocalStore(tmp_path), frames=MSFT_RISES, now=at_utc("15:52"), movers=["MSFT"])
    stop_msgs = [m for m in tg2.sent if "MSFT" in m]
    assert len(stop_msgs) == 1 and "stop-ul tău" in stop_msgs[0] and "Nu cumpăra acum" not in stop_msgs[0]


def test_a_held_copy_goes_out_once_more_when_the_plain_copy_was_already_sent(tmp_path):
    store = world(tmp_path, plans=mover_plans(), state={**STATE, "positions": []})
    r1, tg1 = go(store, movers=["MSFT"])
    assert any("stop-ul din plan" in m for m in tg1.sent)                                      # sent as a plan stop
    assert stored(store)["meta"]["seen_as"][f"MSFT:stop:{DAY}"] == "important"
    LocalStore.put(store, "state:owner", json.dumps(STATE))                                    # now the owner holds MSFT
    r2, tg2 = go(store, frames=MSFT_RISES, now=at_utc("15:52"), movers=["MSFT"])
    assert [m for m in tg2.sent if "stop-ul tău" in m] and len(tg2.sent) == 1
    assert stored(store)["meta"]["seen_as"][f"MSFT:stop:{DAY}"] == "urgent:held"
    more = {**MSFT_RISES, "MSFT": lambda: us_day(DAY, [98.0, 97.5, 97.0, 96.5, 96.4, 96.3, 96.3],
                                                 over={3: {"low": 95.8}, 4: {"low": 95.7}, 5: {"low": 95.6}})}
    r3, tg3 = go(store, frames=more, now=at_utc("16:07"), movers=["MSFT"])
    assert tg3.sent == []                                                                      # the same kind: not again


def test_a_skipped_run_does_not_lose_a_stop(tmp_path):
    plans = {"top": [], "plans": [row("BTC-USD", "Bitcoin", "crypto", last=100.0)]}
    state = {**STATE, "positions": [{"id": "p9", "symbol": "BTC-USD", "entry": 100.0, "qty": 1, "date": "2026-12-01",
                                     "stop": 95.0}]}
    full = frame([100.0] * 12 + [99.0, 98.0, 97.5], "2026-12-08 12:00", over={12: {"low": 94.5}})   # the dip is the 15:00 bar
    store = world(tmp_path, plans=plans, state=state)
    r1, tg1 = go(store, frames={"BTC-USD": lambda: full.iloc[:12]}, now=at_utc("14:52"))
    assert by_type(stored(store), "stop") == [] and tg1.sent == []
    assert stored(store)["meta"]["bars_seen"]["BTC-USD"] == "2026-12-08T14:30:00Z"
    r2, tg2 = go(store, frames={"BTC-USD": lambda: full}, now=at_utc("15:31"))                 # the 15:07 and 15:22 runs never came
    (stop,) = by_type(stored(store), "stop")
    assert (stop["id"], stop["severity"], stop["held"]) == (f"BTC-USD:stop:{DAY}", "urgent", True)
    assert "94,50" in stop["text_ro"] and "98" in stop["text_ro"] and len(tg2.sent) == 1


def test_stop_target_and_entry_look_at_every_new_bar_the_rest_only_at_the_last():
    vols = [1000.0] * 40 + [9000.0] + [1000.0] * 3                                             # a volume spike on bar 40
    df = cframe([100.0] * 40 + [99.0, 98.0, 98.5], 98.5, vols=vols, over={41: {"low": 94.5}})  # bar 41 broke the stop
    pos = {"stop": 95.0, "t1": None}
    got = det(df, position=pos, since=df.index[38])
    assert levels_of(got) == ["stop"] and "volume" not in kinds(got)                            # bar 40's volume is old news
    assert levels_of(det(df, position=pos, since=df.index[41])) == []                           # that bar was evaluated already
    assert levels_of(det(df, position=pos)) == []                                               # no record: the last bar only
    assert levels_of(det(df, position=pos, since="2026-12-07T23:45:00Z")) == ["stop"]           # yesterday's record: all of today
    assert levels_of(det(df, position=pos, since=df.index[-2])) == []                           # nothing new at all
    assert [e["id"] for e in got if e["type"] == "stop"] == [f"BTC-USD:stop:{DAY}"]


def test_the_wick_texts_agree_with_the_advice_at_the_latest_close():
    pos = {"symbol": "BTC-USD", "entry": 100.0, "stop": 96.0, "t1": None, "date": "2026-12-01", "qty": 1}
    inst_ = {"class": "crypto", "atr": 2.0, "last": 98.0, "levels": {"zones": []}, "advice": {"verdict": "AȘTEAPTĂ", "confidence": None}}
    adv = positions.advise_position(pos, inst_)
    df = cframe([101.0, 100.0, 99.0, 98.0], over={3: {"low": 94.8}})
    (e,) = det(df, position={**pos, "stop": adv["stop_now"], "t1": adv["target"], "advice": adv})
    text = e["text_ro"]
    assert adv["reason_ro"] in text and "xStation" in text and "94,80" in text and "98,00" in text   # low, price now
    assert "vinde" not in text.lower()                                                         # nothing to sell: it is back above
    through = det(cframe([101.0, 100.0, 99.0, 95.5], over={3: {"low": 94.8}}),
                  position={**pos, "stop": 96.0, "t1": None, "advice": positions.advise_position(
                      pos, {**inst_, "last": 95.5})})
    assert "vinde" in through[0]["text_ro"] and "(acum" not in through[0]["text_ro"]           # through it: the app's own words


def test_a_target_wick_never_moves_the_stop_down():
    pos = {"symbol": "BTC-USD", "entry": 100.0, "stop": 105.0, "t1": 110.0, "date": "2026-12-01", "qty": 1}
    adv = positions.advise_position(pos, {"class": "crypto", "atr": 3.0, "last": 109.5, "levels": {"zones": []},
                                          "advice": {"verdict": "CUMPĂRĂ", "confidence": None}})
    df = cframe([108.0] * 40 + [109.5], 109.5, over={40: {"high": 110.6}})
    (e,) = [x for x in det(df, position={**pos, "stop": adv["stop_now"], "t1": adv["target"], "advice": adv})
            if x["type"] == "target"]
    assert adv["reason_ro"] in e["text_ro"] and "xStation" in e["text_ro"] and "110,60" in e["text_ro"]
    assert "prețul de intrare" not in e["text_ro"]                                             # the stop is at 105, over the entry
    above = cframe([108.0] * 40 + [111.0], 111.0)
    for entry, stop, wanted, unwanted in ((100.0, 105.0, "Păstrează stop-ul la 105,00", "muta stop-ul"),
                                          (100.0, 95.0, "muta stop-ul la prețul de intrare", "Păstrează stop-ul")):
        (t,) = [x for x in det(above, position={"entry": entry, "stop": stop, "t1": 110.0}) if x["type"] == "target"]
        assert wanted in t["text_ro"] and unwanted not in t["text_ro"]


def test_no_entry_after_a_wick_through_the_plans_stop():
    plan = {"e": 100.0, "ea": 96.0, "s": 95.0, "t1": 110.0, "t2": 118.0}
    same = cframe([101.0] * 40 + [96.5], 96.5, over={40: {"low": 94.8}})                       # one bar: touches ea and the stop
    got = det(same, plan=plan, prev=101.0)
    assert levels_of(got) == ["stop"] and got[0]["severity"] == "important"
    later = cframe([101.0] * 30 + [97.0, 94.0, 94.5, 95.5, 96.2], 96.0)                         # the stop broke earlier today
    assert "entry" not in levels_of(det(later, plan=plan, prev=101.0))
    fine = cframe([101.0] * 30 + [97.0, 96.8, 96.5, 96.3, 96.2], 96.0)                         # never touched: the pullback counts
    assert "entry" in levels_of(det(fine, plan=plan, prev=101.0))


def test_an_entry_that_the_price_has_left_says_so(tmp_path):
    plan = {"e": 100.0, "ea": None, "s": 95.0, "t1": 110.0, "t2": 118.0}
    df = cframe([101.0] * 30 + [100.4, 99.95, 100.8, 102.0, 103.0], 103.0)                      # in the zone, then away
    (e,) = [x for x in det(df, plan=plan, since=df.index[30]) if x["type"] == "entry"]
    assert "doar CFD" in e["text_ro"]                                                           # crypto: its own vehicle text
    (s,) = [x for x in det(df, plan=plan, since=df.index[30], sym="SAP.DE", cls="stock_eu") if x["type"] == "entry"]
    assert "plecat de atunci" in s["text_ro"] and "103,00" in s["text_ro"] and "poți cumpăra acum" not in s["text_ro"]


class ScriptedStore(LocalStore):
    """Fails the numbered puts of live:bundle (1 = the first)."""

    def __init__(self, root, fail_puts=()):
        super().__init__(root)
        self.fail_puts, self.calls = set(fail_puts), 0

    def put(self, key, value):
        if key == "live:bundle":
            self.calls += 1
            if self.calls in self.fail_puts:
                raise StoreError("disk full")
        return super().put(key, value)


def test_the_rewrite_after_failed_sends_is_retried_once(tmp_path):
    store = world(tmp_path, store_cls=ScriptedStore, fail_puts={2})
    result, tg = go(store, telegram=FakeTelegram(ok=False))
    assert store.calls == 3 and not any("scriere" in e for e in result["errors"])
    assert stored(store)["meta"]["seen"] == {} and stored(store)["meta"]["seen_as"] == {}      # corrected after all


def test_a_rewrite_that_keeps_failing_is_one_error(tmp_path):
    store = world(tmp_path, store_cls=ScriptedStore, fail_puts={2, 3})
    result, tg = go(store, telegram=FakeTelegram(ok=False))
    notes = [e for e in result["errors"] if "scriere live:bundle" in e]
    assert store.calls == 3 and len(notes) == 1 and "corectarea" in notes[0]


def test_a_held_provisional_verdict_follows_the_stop_switch(tmp_path, monkeypatch):
    daily_for(monkeypatch, "MSFT", "AAPL")
    spy_provisional(monkeypatch)
    off = tmp_path / "off"
    off.mkdir()
    state = {**STATE, "settings": {**STATE["settings"], "alerts": {"telegram": True, "types": ["entry", "target"]}}}
    result, tg = go(world(off, state=state, plans=with_stats(PLANS, "AAPL", "MSFT")))
    assert not [m for m in tg.sent if "provizoriu" in m]                                       # "Stop atins" is off
    assert any(e["type"] == "prov" for e in stored(LocalStore(off))["radar"])                  # it is still in the feed


def test_a_stock_is_fetched_until_an_hour_after_its_close(tmp_path):
    t = lambda s: pd.Timestamp(s, tz="UTC")                                                    # noqa: E731
    assert radar.session_open("AAPL", "stock_us", t("2026-12-08 21:59"), 15, 60)
    assert not radar.session_open("AAPL", "stock_us", t("2026-12-08 22:00"), 15, 60)
    assert radar.session_open("AAPL", "stock_us", t("2026-12-08 14:15"), 15, 60)               # before the open: 15 only
    assert not radar.session_open("AAPL", "stock_us", t("2026-12-08 14:14"), 15, 60)
    assert not radar.session_open("AAPL", "stock_us", t("2026-12-08 21:16"), 15)                # symmetric without after_min
    frames = {"MSFT": lambda: us_day(DAY, [98.0] * 25 + [96.5], over={25: {"low": 95.5}})}       # the 20:45 bar: the last one
    result, tg = go(world(tmp_path), frames=frames, now=at_utc("21:40"))                        # cron came 40 minutes late
    (stop,) = by_type(stored(LocalStore(tmp_path)), "stop")
    assert stop["symbol"] == "MSFT" and "95,50" in stop["text_ro"]
    assert [m for m in tg.sent if "stop-ul tău" in m]                                           # and it reached the owner
