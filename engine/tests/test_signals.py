import functools
import json
import operator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import candles, divergences, figures, levels
from trader.analysis import indicators as ind
from trader.analysis.pivots import known_pivots
from trader.analysis.signals import FAMILIES, REGISTRY, build_frame, evaluate
from trader.analysis.signals import (BY_ID, FAMILY_RO, Signal, _GATED, _RULES, _Ctx, _fibonacci, _year_range,
                                     _zones, effective_warmup, registry_json)


# ------------------------------------------------------------------- binding tests from the plan (verbatim)

def test_registry_is_well_formed():
    ids = [s.id for s in REGISTRY]
    assert len(ids) == len(set(ids)) and len(ids) >= 120
    assert {s.family for s in REGISTRY} == set(FAMILIES)
    assert all(s.direction in (-1, 1) for s in REGISTRY)
    assert all(s.label_ro for s in REGISTRY)


def test_evaluate_returns_bool_frame():
    frame, _ = build_frame(make_ohlcv(500, seed=31, vol=0.02))
    ev = evaluate(frame)
    assert list(ev.columns) == [s.id for s in REGISTRY]
    assert all(dt == bool for dt in ev.dtypes)
    assert ev.to_numpy().sum() > 50          # random data still triggers many signals


@pytest.mark.parametrize("cut", [300, 380, 460])
def test_no_signal_uses_future_data(cut):
    df = make_ohlcv(520, seed=33, vol=0.02)
    full = evaluate(build_frame(df)[0])
    part = evaluate(build_frame(df.iloc[:cut])[0])
    diff = full.iloc[cut - 1] != part.iloc[cut - 1]
    assert not diff.any(), f"lookahead in: {list(diff[diff].index)}"


def test_zero_volume_disables_volume_family():
    df = make_ohlcv(400)
    df["volume"] = 0.0
    ev = evaluate(build_frame(df)[0])
    vol_ids = [s.id for s in REGISTRY if s.family == "volume"]
    assert not ev[vol_ids].to_numpy().any()


def test_volume_family_waits_for_the_first_bar_with_volume():
    df = make_ohlcv(400, seed=4)
    df["volume"] = 0.0
    frame, _ = build_frame(df)
    # whatever the volume columns say, a frame without volume gives no volume signal ...
    wave = pd.Series(np.sin(np.arange(400) / 3), index=frame.index)
    frame = frame.assign(cmf20=wave, mfi14=50 + 45 * wave, obv=wave, rvol20=3.0)
    vol_ids = [s.id for s in REGISTRY if s.family == "volume"]
    assert not evaluate(frame)[vol_ids].to_numpy().any()
    # ... and from the first bar with volume, each volume signal waits for its own warm-up again: until then its
    # indicators (the rvol20 mean, the OBV EMA, the cmf / mfi windows) still hold bars without volume
    frame.loc[frame.index[300]:, "volume"] = 1.0
    ev = evaluate(frame)
    for sid in VOLUME_SIGNALS:
        assert not ev[sid].iloc[:300 + effective_warmup(BY_ID[sid])].any(), (sid, fired_bars(ev, sid)[:3])
    assert ev[vol_ids].iloc[300:].to_numpy().any()


# ------------------------------------------------------------------------------------------- helpers

KB = Path(__file__).resolve().parents[1] / "trader" / "knowledge"
CONTEXT_CANDLES = {"cdl_bull_at_support", "cdl_bear_at_resistance"}
CEDILLA = ("ş", "ţ", "Ş", "Ţ")              # wrong letters: Romanian uses ș ț (comma below)


def candles_through(path, wick=0.3):
    """One candle per step of `path`: it opens at the previous value and closes at the next one, with
    shadows of `wick` on both sides. Each candle opens where the one before closed: see evaluate_crafted."""
    return [(o, max(o, c) + wick, min(o, c) - wick, c) for o, c in zip(path, path[1:])]


def evaluate_crafted(frame):
    """evaluate() for crafted candles that open at the previous close. On a session market such opens are copied
    ones (no body signals), so they are evaluated as a market that trades around the clock."""
    return evaluate(frame, continuous=True)


LEG_DOWN = [108.0 - 2 * i for i in range(10)]           # 108 .. 90
LEG_UP = [92.0 + 2 * i for i in range(10)]              # 92 .. 110


def range_path(cycles=8):
    """110 -> 90 -> 110 ... in steps of 2: pivot lows at 89.7 and pivot highs at 110.3 (with 0.3 wicks)."""
    return [110.0] + (LEG_DOWN + LEG_UP) * cycles


def mirror(rows):
    """Candles upside down (price -> 200 - price): lows become highs, supports become resistances."""
    return [(200 - o, 200 - lo, 200 - h, 200 - c) for o, h, lo, c in rows]


def fired_bars(ev, sid):
    return [int(i) for i in np.flatnonzero(ev[sid].to_numpy())]


# the signals each data-quality gate switches off
BODY_SIGNALS = ({s.id for s in REGISTRY if s.family == "candles"}               # read from the candle's body
                | {"support_bounce", "resistance_reject", "vol_surge_up", "vol_surge_dn"})
RANGE_SIGNALS = {"fvg_up", "fvg_dn"}                                             # read from the bars' ranges
VOLUME_SIGNALS = {s.id for s in REGISTRY if s.family == "volume"} | {"div_obv_bull", "div_obv_bear"}


def damaged(df):
    """Bad data the way Yahoo serves it: no volume on the first 40 bars, opens copied from the previous close
    (^FTSE) on bars 150-249, forex-like bars on bars 300-449 (open == close, then a fraction of a pip from it from
    bar 375), scattered settlement-only bars (open = high = low = close) on one bar in eight from 456 to 496, the
    expiring contract's thin volume before a futures roll on bars 500-529, and settlement-only bars without volume
    on two bars in three from 600 to 699."""
    df = df.copy()
    o, h, lo, c, v = (df.columns.get_loc(x) for x in ("open", "high", "low", "close", "volume"))
    df.iloc[:40, v] = 0.0
    df.iloc[150:250, o] = df.iloc[149:249, c].to_numpy()
    df.iloc[300:375, o] = df.iloc[300:375, c].to_numpy()
    df.iloc[375:450, o] = df.iloc[375:450, c].to_numpy() * (1 + 1e-5)
    df.iloc[500:530, v] = df.iloc[500:530, v].to_numpy() * 0.01
    for flat in (list(range(456, 497, 8)), [i for i in range(600, 700) if i % 3]):
        for col in (o, h, lo):
            df.iloc[flat, col] = df.iloc[flat, c].to_numpy()
    df.iloc[[i for i in range(600, 700) if i % 3], v] = 0.0
    df["high"] = df[["open", "high"]].max(axis=1)              # the price store keeps low <= open <= high
    df["low"] = df[["open", "low"]].min(axis=1)
    return df


def _thin_reference(volume):
    """Bars that traded thin: no volume, or under 5 % of the median volume of the 60 bars before (from 20 of them)."""
    v = volume.fillna(0.0)
    return (v <= 0) | (v < 0.05 * v.rolling(60, min_periods=20).median().shift(1))


def _usable_reference(f, continuous=False):
    """The data-quality gates from their definitions (True: the bar's data can carry the signal), from rows <= t."""
    def share(flags, n):
        return flags.astype(float).rolling(n, min_periods=1).mean()

    o, h, lo, c = f["open"], f["high"], f["low"], f["close"]
    bodiless = (c - o).abs() <= 0.05 * (h - lo)            # open == close, or a fraction of a pip from it
    if not continuous:
        bodiless |= o == c.shift(1)                         # a session market's open copied from the last close
    flat = h == lo
    near_flat = flat.astype(float).rolling(3, min_periods=1).max().astype(bool)      # a flat bar among t-2 .. t
    thin = _thin_reference(f["volume"])
    return {"body": (share(bodiless, 20) < 0.5).to_numpy(),
            "range": ((share(flat, 20) < 0.5) & ~near_flat).to_numpy(),
            "volume": (thin.astype(float).rolling(21, min_periods=1).sum() <= 2).to_numpy()}


def _obv_divergences_reference(f, pivots):
    """div_obv_bull / div_obv_bear: the OBV pairs of divergences.py, without those whose first pivot traded thin
    or that hold more than 2 thin bars from their first pivot to their second (both included)."""
    thin = _thin_reference(f["volume"]).to_numpy()
    out = {col: np.zeros(len(f), dtype=bool) for col in ("div_obv_bull", "div_obv_bear")}
    for d in divergences._find(f, pivots, 5, 60, 2.0):
        if d.rule.osc == "obv" and not thin[d.first.pos] and thin[d.first.pos:d.second.pos + 1].sum() <= 2:
            out[d.rule.column][d.bar] = True
    return {col: pd.Series(flags, index=f.index) for col, flags in out.items()}


def _volume_start_reference(f):
    """(first, opened): where volume really starts. `opened` is the first bar whose full 21-bar window holds at most
    2 thin bars, `first` the first bar of that window that did not trade thin; (len, len) when there is none."""
    thin = _thin_reference(f["volume"]).to_numpy()
    for t in range(20, len(f)):
        window = thin[t - 20:t + 1]
        if window.sum() <= 2:
            return t - 20 + int(np.flatnonzero(~window)[0]), t
    return len(f), len(f)


# a figure that can confirm both ways says which way it broke; a one-way figure does not need to
FIGURE_LABELS = {
    "fig_double_bottom_up": "Dublu fund confirmat",
    "fig_double_top_down": "Dublu vârf confirmat",
    "fig_tri_asc_up": "Triunghi ascendent confirmat în sus",
    "fig_tri_asc_down": "Triunghi ascendent confirmat în jos",
    "fig_tri_desc_up": "Triunghi descendent confirmat în sus",
    "fig_tri_desc_down": "Triunghi descendent confirmat în jos",
    "fig_tri_sym_up": "Triunghi simetric confirmat în sus",
    "fig_tri_sym_down": "Triunghi simetric confirmat în jos",
    "fig_rect_up": "Dreptunghi (consolidare) confirmat în sus",
    "fig_rect_down": "Dreptunghi (consolidare) confirmat în jos",
    "fig_flag_bull_up": "Steag de cumpărare confirmat",
    "fig_flag_bear_down": "Steag de vânzare confirmat",
    "fig_hs_top_down": "Cap și umeri confirmat",
    "fig_hs_bottom_up": "Cap și umeri inversat confirmat",
}


# ------------------------------------------------------------------------------- registry structure

def test_registry_details():
    assert FAMILIES == ("trend", "momentum", "volatility", "volume", "candles", "levels", "structure", "figures",
                        "divergences")
    assert set(FAMILY_RO) == set(FAMILIES)
    for s in REGISTRY:
        assert isinstance(s, Signal)
        assert s.family in FAMILIES, s.id
        assert s.label_ro == s.label_ro.strip() and "  " not in s.label_ro, s.id
        assert not any(ch in s.label_ro for ch in CEDILLA), s.id
        assert isinstance(s.inputs, tuple) and isinstance(s.min_warmup, int) and s.min_warmup >= 0, s.id
        ind.warmup_of(list(s.inputs))           # every input is a compute_all column or OHLCV (KeyError otherwise)
    assert set(_RULES) == {s.id for s in REGISTRY}
    assert BY_ID == {s.id: s for s in REGISTRY}
    labels = [s.label_ro for s in REGISTRY]                # the user tells the signals apart by their labels
    assert len(set(labels)) == len(labels), sorted({x for x in labels if labels.count(x) > 1})
    with pytest.raises(AttributeError):
        REGISTRY[0].id = "x"                    # frozen


def test_registry_counts_per_family():
    counts = {f: sum(s.family == f for s in REGISTRY) for f in FAMILIES}
    directional = sum(1 for m in candles.PATTERNS.values() if m.direction)
    assert counts == {"trend": 24, "momentum": 22, "volatility": 8, "volume": 8, "candles": directional + 2,
                      "levels": 8, "structure": 10, "figures": len(figures.SIGNAL_COLUMNS), "divergences": 8}


def test_candle_signals_come_from_the_candle_module():
    cdl = [s for s in REGISTRY if s.family == "candles" and s.id not in CONTEXT_CANDLES]
    expected = [m for m in candles.PATTERNS.values() if m.direction != 0]
    assert [s.id for s in cdl] == [f"cdl_{m.id}" for m in expected]
    for s, m in zip(cdl, expected):
        assert (s.direction, s.label_ro) == (m.direction, m.name_ro)
    assert (BY_ID["cdl_bull_at_support"].direction, BY_ID["cdl_bull_at_support"].label_ro) == \
        (1, "Formațiune de cumpărare pe suport")
    assert (BY_ID["cdl_bear_at_resistance"].direction, BY_ID["cdl_bear_at_resistance"].label_ro) == \
        (-1, "Formațiune de vânzare la rezistență")


def test_figure_signals_cover_every_figure_column():
    figs = [s for s in REGISTRY if s.family == "figures"]
    assert [s.id for s in figs] == list(figures.SIGNAL_COLUMNS)
    ways: dict[str, set[str]] = {}
    for col in figures.SIGNAL_COLUMNS:
        kind, way = col[4:].rsplit("_", 1)
        ways.setdefault(kind, set()).add(way)
    for s in figs:
        kind, way = s.id[4:].rsplit("_", 1)
        assert s.direction == (1 if way == "up" else -1)
        # a kind with both an _up and a _down signal names the direction; a one-way figure keeps " confirmat"
        suffix = {"up": " în sus", "down": " în jos"}[way] if ways[kind] == {"up", "down"} else ""
        assert s.label_ro == figures.FIGURE_NAMES_RO[kind] + " confirmat" + suffix, s.id
    assert {s.id: s.label_ro for s in figs} == FIGURE_LABELS


def test_data_quality_gates_name_the_signals_their_data_carries():
    assert _GATED == {"body": BODY_SIGNALS, "range": RANGE_SIGNALS, "volume": VOLUME_SIGNALS}


def test_registry_json_lists_the_registry_in_order():
    out = registry_json()
    assert out == [{"id": s.id, "family": s.family, "direction": s.direction, "label_ro": s.label_ro}
                   for s in REGISTRY]
    json.dumps(out, ensure_ascii=False)


def test_knowledge_base_covers_every_signal():
    sig = json.loads((KB / "signals.json").read_text(encoding="utf-8"))
    pats = json.loads((KB / "patterns.json").read_text(encoding="utf-8"))
    plain = {s.id for s in REGISTRY if not s.id.startswith(("cdl_", "fig_"))}
    assert len(sig) == 91
    assert set(sig) == plain | CONTEXT_CANDLES | {"figures"}, set(sig) ^ (plain | CONTEXT_CANDLES | {"figures"})
    for s in REGISTRY:
        if s.id.startswith("fig_"):
            kind = s.id[4:].rsplit("_", 1)[0]
            assert kind in sig["figures"], s.id
            name = sig["figures"][kind]["name_ro"] + " confirmat"
            assert s.label_ro in (name, name + " în sus", name + " în jos"), s.id
        elif s.id.startswith("cdl_") and s.id not in CONTEXT_CANDLES:
            assert s.id[4:] in pats, s.id
            assert s.label_ro == pats[s.id[4:]]["name_ro"], s.id
        else:
            assert sig[s.id]["family"] == s.family, s.id


# --------------------------------------------------------------------------------------- warm-up

def test_effective_warmup_formula_and_key_values():
    for s in REGISTRY:
        assert effective_warmup(s) == max(ind.warmup_of(list(s.inputs)), s.min_warmup), s.id
    w = {s.id: effective_warmup(s) for s in REGISTRY}
    assert w["ema200_up"] == ind.WARMUP["ema200"] + 1                 # a cross also reads the bar before
    assert w["ema20_50_up"] == ind.WARMUP["ema50"] + 1
    assert w["golden_cross"] == ind.WARMUP["sma200"] + 1
    assert w["vol_surge_up"] == ind.WARMUP["atr14"]
    for sid in ("bos_up", "bos_dn", "choch_up", "choch_dn", "trend_turn_up", "trend_turn_dn"):
        assert w[sid] > 200, sid                                       # trend_state is 0 for its first 200 bars
    assert w["ob_bull"] >= 200 + 120 and w["ob_bear"] >= 200 + 120
    assert all(w[s.id] >= 20 for s in REGISTRY if s.family == "candles")
    assert w["high52_break"] >= 252 and w["low52_break"] >= 252


def test_fib_warmup_reads_the_atr_of_the_5_bars_before():
    assert effective_warmup(BY_ID["fib_bounce"]) == effective_warmup(BY_ID["fib_reject"]) == ind.WARMUP["atr14"] + 5


@pytest.mark.parametrize("seed,vol", [(7, 0.02), (8, 0.035), (9, 0.01)])
def test_no_signal_fires_before_its_warmup(seed, vol):
    ev = evaluate(build_frame(make_ohlcv(600, seed=seed, vol=vol))[0])
    for s in REGISTRY:
        w = max(ind.warmup_of(list(s.inputs)), s.min_warmup)
        assert not ev[s.id].iloc[:w].any(), (s.id, w, fired_bars(ev, s.id)[:3])


def test_inputs_declare_every_indicator_column_a_rule_reads():
    frame, _ = build_frame(make_ohlcv(300, seed=5, vol=0.02))
    for s in REGISTRY:
        ctx = _Ctx(frame)
        _RULES[s.id](ctx)
        read = {name for name in ctx.read if name in ind.WARMUP}
        assert read <= set(s.inputs), (s.id, sorted(read - set(s.inputs)))


# ---------------------------------------------------------------------------------- no lookahead

LOOKAHEAD_SERIES = [(101, 0.012, 0.0004, False), (202, 0.02, 0.0, False), (303, 0.032, -0.0005, False),
                    (304, 0.02, 0.0002, True)]
CUTS = (64, 130, 183, 202, 262, 321, 401, 463, 515, 552, 641, 677)


@pytest.mark.parametrize("seed,vol,drift,bad_data", LOOKAHEAD_SERIES)
def test_no_lookahead_at_many_cuts(seed, vol, drift, bad_data):
    df = make_ohlcv(700, seed=seed, vol=vol, drift=drift)
    if bad_data:
        df = damaged(df)                        # the data-quality gates must use rows <= t only too
    full_frame, full_piv = build_frame(df)
    full = evaluate(full_frame)
    for cut in CUTS:
        frame, piv = build_frame(df.iloc[:cut])
        part = evaluate(frame)
        row = part.iloc[cut - 1] != full.iloc[cut - 1]
        assert not row.any(), f"cut {cut}: lookahead in {list(row[row].index)}"
        # stronger: every earlier row agrees too, and so do the frame and the pivots the signals come from
        rows = part.ne(full.iloc[:cut])
        assert not rows.to_numpy().any(), f"cut {cut}: {list(rows.columns[rows.any()])}"
        pd.testing.assert_frame_equal(frame, full_frame.iloc[:cut], check_exact=False, rtol=1e-12, atol=1e-12)
        assert piv == [p for p in full_piv if p.known_pos <= cut - 1]


def _event_bars(frame, pivots):
    """Bars on which pivot-driven state changes: a pivot or a zigzag swing becomes known, a figure confirms, a
    divergence appears. A rule that peeks one bar ahead differs from a cut run exactly when the cut is one of them."""
    swings = levels.zigzag(frame, frame["atr14"])
    flags = frame[list(figures.SIGNAL_COLUMNS) + [c for c in frame.columns if c.startswith("div_")]]
    bars = {p.known_pos for p in pivots} | {p.known_pos for p in swings}
    bars |= {int(i) for i in np.flatnonzero(flags.to_numpy().any(axis=1))}
    return sorted(bars)


@pytest.mark.parametrize("seed,vol", [(404, 0.02), (505, 0.028)])
def test_no_lookahead_at_cuts_on_event_bars(seed, vol):
    df = make_ohlcv(700, seed=seed, vol=vol)
    full_frame, full_piv = build_frame(df)
    full = evaluate(full_frame)
    events = [b for b in _event_bars(full_frame, full_piv) if b >= 70]
    cuts = [events[i] for i in np.linspace(0, len(events) - 1, 14).astype(int)]
    for cut in cuts:                            # the row before an event bar, computed without that bar
        frame, _ = build_frame(df.iloc[:cut])
        pd.testing.assert_series_equal(frame.iloc[-1], full_frame.iloc[cut - 1], check_exact=False, rtol=1e-12,
                                       atol=1e-12)
        row = evaluate(frame).iloc[-1] != full.iloc[cut - 1]
        assert not row.any(), f"cut {cut}: lookahead in {list(row[row].index)}"


def test_level_state_is_prefix_stable_at_every_bar():
    """The zones, Fibonacci and 52-week columns built on bars[:cut] give the full run's row cut-1, for every cut.
    (ATR and pivots are prefix-stable themselves, so the full run's are cut instead of recomputed.)"""
    df = make_ohlcv(400, seed=606, vol=0.025)
    full_frame, piv = build_frame(df)
    bars, atr = df[["open", "high", "low", "close", "volume"]], full_frame["atr14"]
    full = [_zones(bars, atr, piv).to_numpy(), _fibonacci(bars, atr).to_numpy(), _year_range(bars).to_numpy()]
    np.testing.assert_array_equal(np.hstack(full), full_frame[["sup_lo", "sup_hi", "res_lo", "res_hi", "fib_dir",
                                                               "fib_382", "fib_500", "fib_618", "h52", "l52"]])
    for cut in range(1, len(df) + 1):
        known = [p for p in piv if p.known_pos <= cut - 1]
        b, a = bars.iloc[:cut], atr.iloc[:cut]
        for got, want in zip((_zones(b, a, known), _fibonacci(b, a), _year_range(b)), full):
            np.testing.assert_array_equal(got.to_numpy()[-1], want[cut - 1], err_msg=f"cut {cut}")


# --------------------------------------------------------------------------- every rule, restated

def _plan_conditions(f: pd.DataFrame, pivots) -> dict[str, pd.Series]:
    """The plan's signal tables written directly in pandas, independently of signals.py, with the review
    amendments: the 52-week signals are events (the first bar of a break), a Fibonacci signal marks the bar that
    turns at a level that held (the first in 6 bars), and an OBV divergence needs traded volume between its
    pivots."""
    def xup(a, b):
        return (a > b) & (a.shift(1) <= (b.shift(1) if isinstance(b, pd.Series) else b))

    def xdn(a, b):
        return (a < b) & (a.shift(1) >= (b.shift(1) if isinstance(b, pd.Series) else b))

    def flip(s, before, after):
        return (s.shift(1) == before) & (s == after)

    def either(conds):
        return functools.reduce(operator.or_, conds)

    def fib_turn(sign):
        """The low (high) within 0.25 ATR of a level of the up (down) leg that held (one of the 5 closes before
        lay above (below) it), the close beyond the level and in the half of a real range away from it, and no
        such bar among the 5 before."""
        if sign > 0:
            top = c.shift(1).rolling(5).max()                     # max(close[t-5 .. t-1])
            hit = either([(lo <= x + 0.25 * atr) & (c > x) & (top > x) for x in fib]) & (c - lo >= 0.5 * (h - lo))
        else:
            bottom = c.shift(1).rolling(5).min()                  # min(close[t-5 .. t-1])
            hit = either([(h >= x - 0.25 * atr) & (c < x) & (bottom < x) for x in fib]) & (h - c >= 0.5 * (h - lo))
        hit &= (f["fib_dir"] == sign) & (h > lo)
        before = hit.astype(float).shift(1).rolling(5, min_periods=1).max().fillna(0.0) > 0
        return hit & ~before

    c, o, h, lo = f["close"], f["open"], f["high"], f["low"]
    atr = f["atr14"]
    squeezed = f["bb_width"].rolling(5).min() <= f["bb_width"].rolling(120).min()
    obv_ema = f["obv"].ewm(span=20, adjust=False).mean()
    fib = [f["fib_382"], f["fib_500"], f["fib_618"]]
    bull = either([f[f"cdl_{m.id}"] for m in candles.PATTERNS.values() if m.direction == 1])
    bear = either([f[f"cdl_{m.id}"] for m in candles.PATTERNS.values() if m.direction == -1])
    t = f["trend"].astype(float)
    return {
        # trend
        "ema20_50_up": xup(f["ema20"], f["ema50"]), "ema20_50_dn": xdn(f["ema20"], f["ema50"]),
        "ema200_up": xup(c, f["ema200"]), "ema200_dn": xdn(c, f["ema200"]),
        "golden_cross": xup(f["sma50"], f["sma200"]), "death_cross": xdn(f["sma50"], f["sma200"]),
        "macd_up": xup(f["macd"], f["macd_signal"]), "macd_dn": xdn(f["macd"], f["macd_signal"]),
        "macd_zero_up": xup(f["macd"], 0), "macd_zero_dn": xdn(f["macd"], 0),
        "adx_up": xup(f["adx"], 25) & (f["pdi"] > f["ndi"]), "adx_dn": xup(f["adx"], 25) & (f["ndi"] > f["pdi"]),
        "psar_up": flip(f["psar_dir"], -1, 1), "psar_dn": flip(f["psar_dir"], 1, -1),
        "supertrend_up": flip(f["st_dir"], -1, 1), "supertrend_dn": flip(f["st_dir"], 1, -1),
        "ichimoku_up": xup(c, f["ich_top"]), "ichimoku_dn": xdn(c, f["ich_bot"]),
        "tk_up": xup(f["ich_tenkan"], f["ich_kijun"]), "tk_dn": xdn(f["ich_tenkan"], f["ich_kijun"]),
        "aroon_up": xup(f["aroon_up"], f["aroon_down"]), "aroon_dn": xup(f["aroon_down"], f["aroon_up"]),
        "vortex_up": xup(f["vi_plus"], f["vi_minus"]), "vortex_dn": xup(f["vi_minus"], f["vi_plus"]),
        # momentum
        "rsi_os_exit": xup(f["rsi14"], 30), "rsi_ob_exit": xdn(f["rsi14"], 70),
        "rsi_50_up": xup(f["rsi14"], 50), "rsi_50_dn": xdn(f["rsi14"], 50),
        "stoch_up": xup(f["stoch_k"], f["stoch_d"]) & (f["stoch_k"] < 20),
        "stoch_dn": xdn(f["stoch_k"], f["stoch_d"]) & (f["stoch_k"] > 80),
        "stochrsi_up": xup(f["stochrsi_k"], f["stochrsi_d"]) & (f["stochrsi_k"] < 20),
        "stochrsi_dn": xdn(f["stochrsi_k"], f["stochrsi_d"]) & (f["stochrsi_k"] > 80),
        "willr_up": xup(f["willr14"], -80), "willr_dn": xdn(f["willr14"], -20),
        "cci_up": xup(f["cci20"], -100), "cci_dn": xdn(f["cci20"], 100),
        "roc_up": xup(f["roc10"], 0), "roc_dn": xdn(f["roc10"], 0),
        "ao_up": xup(f["ao"], 0), "ao_dn": xdn(f["ao"], 0),
        "trix_up": xup(f["trix15"], f["trix_signal"]), "trix_dn": xdn(f["trix15"], f["trix_signal"]),
        "kst_up": xup(f["kst"], f["kst_signal"]), "kst_dn": xdn(f["kst"], f["kst_signal"]),
        "uo_up": xup(f["uo"], 30), "uo_dn": xdn(f["uo"], 70),
        # volatility
        "bb_lo_reentry": xup(c, f["bb_lo"]), "bb_up_reentry": xdn(c, f["bb_up"]),
        "squeeze_up": squeezed & xup(c, f["bb_up"]), "squeeze_dn": squeezed & xdn(c, f["bb_lo"]),
        "keltner_up": xup(c, f["kc_up"]), "keltner_dn": xdn(c, f["kc_lo"]),
        "donchian_up": (c > f["dc_up"].shift(1)) & (c.shift(1) <= f["dc_up"].shift(2)),
        "donchian_dn": (c < f["dc_lo"].shift(1)) & (c.shift(1) >= f["dc_lo"].shift(2)),
        # volume
        "obv_up": xup(f["obv"], obv_ema), "obv_dn": xdn(f["obv"], obv_ema),
        "cmf_up": xup(f["cmf20"], 0), "cmf_dn": xdn(f["cmf20"], 0),
        "mfi_up": xup(f["mfi14"], 20), "mfi_dn": xdn(f["mfi14"], 80),
        "vol_surge_up": (f["rvol20"] >= 2) & (c > o) & (c - o >= 0.5 * atr),
        "vol_surge_dn": (f["rvol20"] >= 2) & (c < o) & (o - c >= 0.5 * atr),
        # candles in context: the low (high) within half an ATR of the support (resistance) zone, either side
        "cdl_bull_at_support": bull & (lo <= f["sup_hi"] + 0.5 * atr) & (lo >= f["sup_lo"] - 0.5 * atr),
        "cdl_bear_at_resistance": bear & (h >= f["res_lo"] - 0.5 * atr) & (h <= f["res_hi"] + 0.5 * atr),
        # levels
        "support_bounce": (lo <= f["sup_hi"]) & (c > f["sup_hi"]) & (c > o),
        "resistance_reject": (h >= f["res_lo"]) & (c < f["res_lo"]) & (c < o),
        "breakout_res": (c > f["res_hi"]) & (c.shift(1) <= f["res_hi"]),
        "breakdown_sup": (c < f["sup_lo"]) & (c.shift(1) >= f["sup_lo"]),
        # Fibonacci: the bar that turns at a level, not the one that falls (rises) onto it
        "fib_bounce": fib_turn(1), "fib_reject": fib_turn(-1),
        # 52 weeks: the first close beyond the range of the year before, like the Donchian breakout
        "high52_break": xup(c, f["h52"]), "low52_break": xdn(c, f["l52"]),
        # structure
        "bos_up": f["bos_up"], "bos_dn": f["bos_down"], "choch_up": f["choch_up"], "choch_dn": f["choch_down"],
        "fvg_up": f["fvg_up"], "fvg_dn": f["fvg_down"],
        "ob_bull": f["ob_retest_bull"], "ob_bear": f["ob_retest_bear"],
        "trend_turn_up": (t == 1) & (t.shift(1) <= 0), "trend_turn_dn": (t == -1) & (t.shift(1) >= 0),
        # figures, divergences and single candle patterns are the analysis columns themselves (the OBV divergences
        # from divergences.py's own pairs)
        **{col: f[col] for col in figures.SIGNAL_COLUMNS},
        **{col: f[col] for col in f.columns if col.startswith("div_")},
        **_obv_divergences_reference(f, pivots),
        **{f"cdl_{m.id}": f[f"cdl_{m.id}"] for m in candles.PATTERNS.values() if m.direction},
    }


@pytest.mark.parametrize("seed,vol,bad_data,continuous", [(41, 0.02, False, False), (42, 0.03, False, False),
                                                          (43, 0.025, True, False), (44, 0.025, True, True)])
def test_every_signal_matches_the_plan_table(seed, vol, bad_data, continuous):
    df = make_ohlcv(900, seed=seed, vol=vol)
    frame, pivots = build_frame(damaged(df) if bad_data else df)
    ev = evaluate(frame, continuous=continuous)
    expected = _plan_conditions(frame, pivots)
    assert set(expected) == {s.id for s in REGISTRY}
    bars = np.arange(len(frame))
    usable = _usable_reference(frame, continuous)
    assert all((~ok).any() == bad_data for ok in usable.values())    # bad data trips every gate, clean data none
    first_volume, volume_opened = _volume_start_reference(frame)
    for s in REGISTRY:
        # a signal that reads volume counts its warm-up from where volume really starts
        start = effective_warmup(s)
        if s.id in VOLUME_SIGNALS:
            start = max(start + first_volume, volume_opened)
        want = expected[s.id].to_numpy(dtype=bool) & (bars >= start)
        for gate, ids in (("body", BODY_SIGNALS), ("range", RANGE_SIGNALS), ("volume", VOLUME_SIGNALS)):
            if s.id in ids:
                want &= usable[gate]
        got = ev[s.id].to_numpy()
        assert (got == want).all(), (s.id, [int(i) for i in np.flatnonzero(got != want)][:5])


# ----------------------------------------------------------------------- incremental levels, fib, 52w

def _zone_reference(frame, pivots, t, lookback=250):
    """(sup_lo, sup_hi, res_lo, res_hi) at bar t from the definition, without any incremental state. The pivot
    lows (highs) known by t-1 and at most `lookback` bars old are grouped going away from close[t-1]. The first
    group is the one around that close: the nearest pivot low under it (high over it), with the pivots across the
    close that chain to it. The nearest group of at least two pivots (two touches) is the support (resistance)."""
    nan = (np.nan,) * 4
    if t < 1:
        return nan
    u = t - 1
    a, ref = frame["atr14"].iloc[u], frame["close"].iloc[u]
    if not a > 0:
        return nan
    tol, min_w, max_w = 0.5 * a, 0.25 * a, 1.0 * a

    def known(kind):
        return [p.price for p in pivots if p.kind == kind and p.known_pos <= u and p.pos >= u - lookback]

    def zone(near, across):
        """near: the prices on the level's side of the close; across: the others; both nearest first"""
        if not near:
            return np.nan, np.nan
        groups = [[near[0]]]
        for x in across:                        # across the close: each within tol of the one before
            if abs(x - groups[0][-1]) <= tol and abs(x - near[0]) <= max_w:
                groups[0].append(x)
            else:
                break
        for before, x in zip(near, near[1:]):   # then away from the close
            g = groups[-1]
            if abs(x - before) <= tol and max(g + [x]) - min(g + [x]) <= max_w:
                g.append(x)
            else:
                groups.append([x])
        touched = [g for g in groups if len(g) >= 2]
        if not touched:
            return np.nan, np.nan
        lo, hi = min(touched[0]), max(touched[0])
        if hi - lo < min_w:
            mid = (lo + hi) / 2
            return mid - min_w / 2, mid + min_w / 2
        return lo, hi

    lows, highs = known("L"), known("H")
    sup = zone(sorted((x for x in lows if x < ref), reverse=True), sorted(x for x in lows if x >= ref))
    res = zone(sorted(x for x in highs if x > ref), sorted((x for x in highs if x <= ref), reverse=True))
    return (*sup, *res)


@pytest.mark.parametrize("seed,vol", [(51, 0.015), (52, 0.03)])
def test_incremental_zones_match_the_definition(seed, vol):
    df = make_ohlcv(700, seed=seed, vol=vol)
    frame, piv = build_frame(df)
    got = frame[["sup_lo", "sup_hi", "res_lo", "res_hi"]].to_numpy()
    want = np.array([_zone_reference(frame, piv, t) for t in range(len(df))])
    np.testing.assert_array_equal(got, want)
    assert np.isfinite(got[300:]).all(axis=1).mean() > 0.5        # both zones exist most of the time
    # zones that hold the last close (a pivot on each side of it) occur and are compared too: no padding reaches
    # 0.125 ATR past the close
    close, atr = frame["close"].shift(1), frame["atr14"].shift(1)
    assert (frame["sup_hi"] > close + 0.125 * atr).sum() >= 10
    assert (frame["res_lo"] < close - 0.125 * atr).sum() >= 10


def test_fib_columns_follow_the_zigzag_known_at_each_bar():
    df = make_ohlcv(700, seed=17, vol=0.02)
    frame, _ = build_frame(df)
    atr = frame["atr14"]
    seen = 0
    for t in range(0, 700, 5):
        pts = levels.zigzag(df, atr, upto=t)
        row = frame.iloc[t]
        if len(pts) < 2 or pts[-2].known_pos < ind.WARMUP["atr14"]:
            assert np.isnan(row[["fib_dir", "fib_382", "fib_500", "fib_618"]].to_numpy(dtype=float)).all(), t
            continue
        fs = levels.fibonacci(df, atr, upto=t)
        assert row["fib_dir"] == fs.direction, t
        assert (row["fib_382"], row["fib_500"], row["fib_618"]) == (fs.levels["38.2"], fs.levels["50"],
                                                                    fs.levels["61.8"]), t
        seen += 1
    assert seen > 100


def test_52_week_levels_match_prior_levels_after_a_full_year():
    df = make_ohlcv(650, seed=19)
    frame, _ = build_frame(df)
    first = int(np.argmax(df.index >= df.index[0] + pd.Timedelta(days=365)))
    assert frame[["h52", "l52"]].iloc[:first].isna().all().all()
    for t in (first, first + 1, 400, 523, 649):
        pl = levels.prior_levels(df.iloc[:t + 1])
        assert frame["h52"].iloc[t] == pl["h52"] and frame["l52"].iloc[t] == pl["l52"], t


# ---------------------------------------------------------------------------- crafted situations

HAMMER = (92.0, 92.5, 89.6, 92.4)              # opens at the last close, dips into the support, closes green
NEAR_HAMMER = (92.0, 92.5, 91.0, 92.4)         # the same hammer, its low 1 point higher: never enters the zone


def test_hammer_on_support():
    rows = candles_through(range_path() + LEG_DOWN[:-1]) + [HAMMER]
    df = frame_from_rows(rows)
    t = len(df) - 1
    frame, _ = build_frame(df)
    assert frame["sup_hi"].iloc[t] == pytest.approx(89.7 + 0.125 * frame["atr14"].iloc[t - 1])
    ev = evaluate_crafted(frame)
    for sid in ("support_bounce", "cdl_hammer", "cdl_bull_at_support"):
        assert ev[sid].iloc[t], sid
    assert not ev[["breakdown_sup", "resistance_reject", "cdl_bear_at_resistance"]].iloc[t].any()
    # within half an ATR of the zone: still a hammer "on support", but it never dipped into it: no bounce
    ev = evaluate_crafted(build_frame(frame_from_rows(rows[:-1] + [NEAR_HAMMER]))[0])
    assert ev["cdl_hammer"].iloc[t] and ev["cdl_bull_at_support"].iloc[t]
    assert not ev["support_bounce"].iloc[t]


def test_shooting_star_at_resistance():
    rows = mirror(candles_through(range_path() + LEG_DOWN[:-1]) + [HAMMER])
    t = len(rows) - 1
    ev = evaluate_crafted(build_frame(frame_from_rows(rows))[0])
    for sid in ("resistance_reject", "cdl_shooting_star", "cdl_bear_at_resistance"):
        assert ev[sid].iloc[t], sid
    assert not ev[["breakout_res", "support_bounce", "cdl_bull_at_support"]].iloc[t].any()


DIP = [108.0, 106.0, 104.0, 102.0, 100.0, 102.0, 104.0, 106.0, 108.0]   # down and back up: a pivot low at 99.7
BACK = [106.0, 104.0, 102.0]                                              # down again, towards that low
HAMMER_ON_DIP = (102.0, 102.5, 99.6, 102.4)                               # a hammer that dips onto the 99.7 low


def test_a_single_pivot_is_not_a_zone():
    """Zones need two touches. A lone pivot low between the price and the support tested at 89.7 is skipped, so
    the hammer that dips onto it is neither a bounce nor a candle on support. Tested twice, the low is a zone."""
    rows = candles_through(range_path() + DIP + BACK) + [HAMMER_ON_DIP]
    t = len(rows) - 1
    frame, piv = build_frame(frame_from_rows(rows))
    lone = [p for p in piv if p.kind == "L" and p.price == pytest.approx(99.7)]
    assert len(lone) == 1 and lone[0].known_pos < t                 # known: the nearest pivot low under the price
    a = frame["atr14"].iloc[t - 1]
    assert frame[["sup_lo", "sup_hi"]].iloc[t].tolist() == pytest.approx([89.7 - 0.125 * a, 89.7 + 0.125 * a])
    ev = evaluate_crafted(frame)
    assert ev["cdl_hammer"].iloc[t]
    assert not ev[["support_bounce", "cdl_bull_at_support"]].iloc[t].any()
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])  # a lone pivot high is no resistance either
    assert ev["cdl_shooting_star"].iloc[t]
    assert not ev[["resistance_reject", "cdl_bear_at_resistance"]].iloc[t].any()

    rows = candles_through(range_path() + DIP + DIP[1:] + BACK) + [HAMMER_ON_DIP]   # the 99.7 low, tested twice
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    assert frame["sup_hi"].iloc[t] == pytest.approx(99.7 + 0.125 * frame["atr14"].iloc[t - 1])
    ev = evaluate_crafted(frame)
    assert ev[["cdl_hammer", "support_bounce", "cdl_bull_at_support"]].iloc[t].all()
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert ev[["cdl_shooting_star", "resistance_reject", "cdl_bear_at_resistance"]].iloc[t].all()


@pytest.mark.parametrize("bar,at_support", [
    ((92.0, 92.5, 88.5, 92.4), True),           # a hammer whose wick ends under the zone, within half an ATR
    ((92.0, 92.5, 86.0, 92.4), False),          # its wick ends more than half an ATR under the zone
    ((86.0, 86.5, 83.6, 86.4), False),          # a gap down: the whole hammer lies far under the zone
])
def test_a_candle_on_support_stays_near_the_zone(bar, at_support):
    rows = candles_through(range_path() + LEG_DOWN[:-1]) + [bar]
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    low, zone_low, atr = frame["low"].iloc[t], frame["sup_lo"].iloc[t], frame["atr14"].iloc[t]
    assert low < zone_low and (low >= zone_low - 0.5 * atr) == at_support
    ev = evaluate_crafted(frame)
    assert ev["cdl_hammer"].iloc[t] and ev["cdl_bull_at_support"].iloc[t] == at_support
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])  # the mirror: a shooting star at resistance
    assert ev["cdl_shooting_star"].iloc[t] and ev["cdl_bear_at_resistance"].iloc[t] == at_support


def test_breakout_and_breakdown():
    rows = candles_through(range_path() + LEG_DOWN + LEG_UP[:-1] + [112.0])   # ... 106, 108, then 112
    t = len(rows) - 1
    ev = evaluate_crafted(build_frame(frame_from_rows(rows))[0])
    assert fired_bars(ev, "breakout_res") == [t]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert fired_bars(ev, "breakdown_sup") == [t]


TWO_LOWS = DIP + [106.0, 104.0, 102.0, 101.0, 103.0, 105.0, 107.0, 109.0]   # pivot lows at 99.7 and 100.7
INTO_THE_ZONE = [107.0, 105.0, 103.0, 101.5, 100.2]                         # the last close, 100.2, between them


@pytest.mark.parametrize("bar,at_support,at_resistance", [
    ((100.2, 100.4, 96.8, 97.0), ("breakdown_sup",), ("breakout_res",)),         # it closes beyond the zone
    ((100.2, 102.0, 99.5, 101.8), ("support_bounce", "cdl_bull_at_support"),     # it bounces off the zone
     ("resistance_reject", "cdl_bear_at_resistance")),
])
def test_a_two_touch_zone_around_the_close_is_the_level(bar, at_support, at_resistance):
    """The price sits inside a zone of two pivot lows, one under the last close and one over it. Its two touches
    count even though the close splits them: it is the support, and its breakdown or bounce fires."""
    rows = candles_through(range_path() + TWO_LOWS + INTO_THE_ZONE) + [bar]
    t = len(rows) - 1
    frame, piv = build_frame(frame_from_rows(rows))
    lows = sorted(p.price for p in piv if p.kind == "L" and p.known_pos < t and p.price > 95)
    assert lows == pytest.approx([99.7, 100.7]) and frame["close"].iloc[t - 1] == 100.2
    assert frame[["sup_lo", "sup_hi"]].iloc[t].tolist() == pytest.approx([99.7, 100.7])
    assert evaluate_crafted(frame)[list(at_support)].iloc[t].all()
    frame, _ = build_frame(frame_from_rows(mirror(rows)))            # pivot highs at 99.3 and 100.3, close 99.8
    assert frame[["res_lo", "res_hi"]].iloc[t].tolist() == pytest.approx([99.3, 100.3])
    assert evaluate_crafted(frame)[list(at_resistance)].iloc[t].all()


FIB_PATH = ([100.0 + 0.4 * np.sin(i / 2) for i in range(80)]           # no 3-ATR swing while ATR warms up
            + list(np.linspace(100.0 + 0.4 * np.sin(79 / 2), 90.0, 11)[1:])
            + [90.0 + 2 * i for i in range(1, 21)]                     # 92 .. 130
            + [128.0 - 2 * i for i in range(9)])                       # the pullback: 128 .. 112
FIB_TOUCH = (112.0, 112.2, 109.8, 111.6)                               # dips onto the 50 % level (110), closes above


def test_fib_bounce_on_the_50_percent_retracement():
    rows = candles_through(FIB_PATH) + [FIB_TOUCH]
    df = frame_from_rows(rows)
    t = len(df) - 1
    frame, _ = build_frame(df)
    assert frame["fib_dir"].iloc[t] == 1
    assert frame["fib_500"].iloc[t] == pytest.approx(110.0)               # the 90 -> 130 leg
    ev = evaluate_crafted(frame)
    assert ev["fib_bounce"].iloc[t] and not ev["fib_reject"].iloc[t]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert ev["fib_reject"].iloc[t] and not ev["fib_bounce"].iloc[t]


def test_a_fib_touch_fires_once_while_the_price_hovers_on_the_level():
    """The bar after the bounce dips into the same touch band and closes above the level, in the upper half of its
    range, again: the same bounce, not a new one (a bar of the 5 before it already bounced)."""
    rows = candles_through(FIB_PATH) + [FIB_TOUCH, (111.6, 112.0, 109.9, 111.2)]
    t = len(rows) - 2
    frame, _ = build_frame(frame_from_rows(rows))
    level, band = frame["fib_500"], frame["fib_500"] + 0.25 * frame["atr14"]
    h, lo, c = (frame[x].iloc[t + 1] for x in ("high", "low", "close"))
    assert lo <= band.iloc[t + 1] and c > level.iloc[t + 1] and c - lo >= 0.5 * (h - lo)
    ev = evaluate_crafted(frame)
    assert ev["fib_bounce"].iloc[t] and not ev["fib_bounce"].iloc[t + 1]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert ev["fib_reject"].iloc[t] and not ev["fib_reject"].iloc[t + 1]


FIB_APPROACH = (112.0, 112.2, 110.4, 110.45)     # falls into the 50 % level's touch band, closes at its low
FIB_BOUNCE = (110.45, 112.6, 109.9, 112.5)       # dips under the level and closes near its high, 2.5 above it


def test_fib_bounce_marks_the_bounce_not_the_bar_that_falls_onto_the_level():
    """In a pullback the first bar to enter a level's touch band is the falling one: here a red bar that closes at
    its low, just above the 50 % level, without reaching it. The bounce is the bar after it, which dips under the
    level and closes in the upper half of its range. fib_bounce marks the bounce (fib_reject, in the mirror, the
    rejection), and only it."""
    rows = candles_through(FIB_PATH) + [FIB_APPROACH, FIB_BOUNCE]
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    level, band = frame["fib_500"].iloc[t - 1], frame["fib_500"].iloc[t - 1] + 0.25 * frame["atr14"].iloc[t - 1]
    assert (frame["fib_dir"].iloc[t - 1:] == 1).all() and level == pytest.approx(110.0)
    assert level < frame["low"].iloc[t - 1] <= band                      # the falling bar is in the touch band
    ev = evaluate_crafted(frame)
    assert [b for b in fired_bars(ev, "fib_bounce") if b > 100] == [t]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert [b for b in fired_bars(ev, "fib_reject") if b > 100] == [t]


def test_a_settlement_only_bar_does_not_bounce_off_a_fib_level():
    """A futures bar that only carries a settlement price (open = high = low = close) inside the touch band of
    the 50 % level has no range to close in the upper half of: it is no bounce. The traded bar after it that
    bounces off the level is."""
    rows = candles_through(FIB_PATH) + [(110.3, 110.3, 110.3, 110.3), (110.3, 112.2, 109.9, 112.0)]
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    level, band = frame["fib_500"].iloc[t - 1], (frame["fib_500"] + 0.25 * frame["atr14"]).iloc[t - 1]
    assert level < frame["low"].iloc[t - 1] <= band                      # in the touch band, above the level
    ev = evaluate_crafted(frame)
    assert [b for b in fired_bars(ev, "fib_bounce") if b > 100] == [t]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert [b for b in fired_bars(ev, "fib_reject") if b > 100] == [t]


def test_a_close_on_the_middle_of_the_range_turns():
    """The plan's rule is close - low >= 0.5 (high - low): a close exactly on the middle of the range still turns
    (exact binary prices: 111.0 - 109.75 == 0.5 * (112.25 - 109.75))."""
    rows = candles_through(FIB_PATH) + [FIB_APPROACH, (110.45, 112.25, 109.75, 111.0)]
    t = len(rows) - 1
    ev = evaluate_crafted(build_frame(frame_from_rows(rows))[0])
    assert [b for b in fired_bars(ev, "fib_bounce") if b > 100] == [t]
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert [b for b in fired_bars(ev, "fib_reject") if b > 100] == [t]


FIB_LOST = [110.0, 108.0, 106.0, 104.4]          # the pullback goes on through the 61.8 % level (105.28)
FIB_UNDER = [104.0, 104.5, 103.9, 104.6, 104.1, 104.4, 103.8, 104.3, 104.0, 104.4]    # 10 closes under it
FIB_RECLAIM = (104.4, 106.2, 104.1, 106.0)       # back over the level from under it, closes near its high


def test_a_price_back_over_a_fib_level_it_lost_does_not_turn_at_it():
    """A bounce is a turn at a level that held, not the reclaim of a level the price lost long ago. The pullback
    goes on through the 61.8 % level and closes under it for 10 bars; then a bar comes back over the level: its
    low under the level, its close above it and in the upper half of its range. None of the 5 closes before it
    was above the level, so it does not bounce off it: no fib_bounce (in the mirror, no fib_reject)."""
    rows = candles_through(FIB_PATH + FIB_LOST + FIB_UNDER) + [FIB_RECLAIM]
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    level = frame["fib_618"].iloc[t]
    h, lo, c = (frame[x].iloc[t] for x in ("high", "low", "close"))
    assert frame["fib_dir"].iloc[t] == 1 and level == pytest.approx(105.28)
    assert lo < level < c and c - lo >= 0.5 * (h - lo)                   # the shape of a turn ...
    assert (frame["close"].iloc[t - 10:t] < level).all()                 # ... after 10 closes under the level
    ev = evaluate_crafted(frame)
    assert [b for b in fired_bars(ev, "fib_bounce") if b > 100] == []
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert [b for b in fired_bars(ev, "fib_reject") if b > 100] == []


FIB_UNDER_50 = [109.6, 109.4, 109.7, 109.5, 109.6]      # closes just under the 50 % level (110)


@pytest.mark.parametrize("closes_under,fires", [(1, True), (4, True), (5, False)])
def test_a_fib_turn_fires_while_one_of_the_5_closes_before_held_the_level(closes_under, fires):
    """A turn at a level that held still fires: the pullback reaches 112, closes just under the 50 % level for 1
    or 4 bars, then a bar turns up through the level: 112 is still one of the 5 closes before it, above the level.
    After 5 closes under the level it is lost: the same bar reclaims it and does not fire. The mirror: fib_reject."""
    path = FIB_PATH + FIB_UNDER_50[:closes_under]
    rows = candles_through(path) + [(path[-1], 111.3, 109.3, 111.0)]
    t = len(rows) - 1
    frame, _ = build_frame(frame_from_rows(rows))
    level, band = frame["fib_500"].iloc[t], frame["fib_500"].iloc[t] + 0.25 * frame["atr14"].iloc[t]
    h, lo, c = (frame[x].iloc[t] for x in ("high", "low", "close"))
    assert frame["fib_dir"].iloc[t] == 1 and level == pytest.approx(110.0)
    assert lo <= band and c > level and c - lo >= 0.5 * (h - lo)         # the bar turns at the level
    assert (frame["close"].iloc[t - 5:t] < level).sum() == closes_under  # the 5 closes before it
    ev = evaluate_crafted(frame)
    assert [b for b in fired_bars(ev, "fib_bounce") if b > 100] == ([t] if fires else [])
    ev = evaluate_crafted(build_frame(frame_from_rows(mirror(rows)))[0])
    assert [b for b in fired_bars(ev, "fib_reject") if b > 100] == ([t] if fires else [])


@pytest.mark.parametrize("sign,sid", [(1, "high52_break"), (-1, "low52_break")])
def test_a_52_week_break_fires_once_per_run_of_records(sign, sid):
    """Five closes in a row beyond the range of the year before are one break, like a 20-day Donchian breakout:
    the signal fires on the first of them."""
    df = make_ohlcv(500, seed=29, drift=-0.001 * sign)
    t = 420
    edge = df["high"].iloc[:t].max() if sign > 0 else df["low"].iloc[:t].min()
    for i in range(5):
        prev, close = df["close"].iloc[t + i - 1], edge * (1 + 0.03 * sign) ** (i + 1)
        df.iloc[t + i] = (prev, max(prev, close) * 1.001, min(prev, close) * 0.999, close, 2_000_000.0)
    frame, _ = build_frame(df)
    level = frame["h52"] if sign > 0 else frame["l52"]
    assert (sign * (frame["close"] - level)).iloc[t:t + 5].gt(0).all()      # every close of the run is a record
    ev = evaluate(frame)
    assert [b for b in fired_bars(ev, sid) if b >= t - 20] == [t]


def test_volume_surge_on_a_big_candle():
    df = make_ohlcv(300, seed=23)
    t = 280
    prev = df["close"].iloc[t - 1]
    for direction, sid, other in ((1, "vol_surge_up", "vol_surge_dn"), (-1, "vol_surge_dn", "vol_surge_up")):
        bar = df.copy()
        close = prev * (1 + 0.05 * direction)
        bar.iloc[t] = (prev, max(prev, close) * 1.002, min(prev, close) * 0.998, close, 10_000_000.0)
        ev = evaluate(build_frame(bar)[0])
        assert ev[sid].iloc[t] and not ev[other].iloc[t]
    assert not evaluate(build_frame(df)[0])[["vol_surge_up", "vol_surge_dn"]].to_numpy().any()


# --------------------------------------------------------------------------------------- data quality

@pytest.mark.parametrize("offset", [0.0, 1e-5], ids=["open==close", "a fraction of a pip"])
def test_bars_with_open_equal_to_close_give_no_body_signals(offset):
    """Yahoo's daily forex bars open at the close (EURUSD, USDJPY, EURRON on most days of 2022-2025) or a fraction
    of a pip from it (GBPUSD on 9 bars in 10; EURUSD 2026-12-04: 1.0812914 / 1.0813149 on a 0.0067 range, a body
    of 0.35 % of the range), so every bar looks like a doji (tri-stars on 9-14 % of the bars). While half of the
    last 20 bars have a body of at most 5 % of their range, the signals read from the candle body are off; those
    read from highs, lows and closes still work."""
    df = make_ohlcv(900, seed=26, vol=0.02)
    df.iloc[400:700, df.columns.get_loc("open")] = df["close"].iloc[400:700].to_numpy() * (1 + offset)
    df["high"] = df[["open", "high"]].max(axis=1)
    frame, _ = build_frame(df)
    cdl = [f"cdl_{m.id}" for m in candles.PATTERNS.values() if m.direction]
    assert frame[cdl].iloc[409:710].to_numpy().sum() > 30                # dojis everywhere
    ev = evaluate(frame)
    body, others = sorted(BODY_SIGNALS), [s.id for s in REGISTRY if s.id not in BODY_SIGNALS]
    assert not ev[body].iloc[409:710].to_numpy().any()                   # from the 10th such bar of 20 on
    assert ev[body].iloc[:400].to_numpy().any() and ev[body].iloc[710:].to_numpy().any()
    assert ev[others].iloc[409:710].to_numpy().sum() > 50
    assert ev[sorted(RANGE_SIGNALS)].iloc[409:710].to_numpy().any()      # real highs and lows: gaps still count


@pytest.mark.parametrize("body,missing", [(0.04, True), (0.08, False)])
def test_a_body_of_up_to_5_percent_of_the_range_counts_as_missing(body, missing):
    """The line between a missing body and a small real one: bodies of 4 % of the range on bars 400-699 switch
    the body signals off, bodies of 8 % (small, but traded) do not."""
    df = make_ohlcv(900, seed=26, vol=0.02)
    h, lo, c = (df[x].iloc[400:700].to_numpy() for x in ("high", "low", "close"))
    towards_the_middle = np.where(c < (h + lo) / 2, 1.0, -1.0)            # the open stays inside the bar's range
    df.iloc[400:700, df.columns.get_loc("open")] = c + towards_the_middle * body * (h - lo)
    ev = evaluate(build_frame(df)[0])
    fired = ev[sorted(BODY_SIGNALS)].iloc[409:710].to_numpy().sum()
    assert (fired == 0) if missing else (fired > 30)


def test_opens_copied_from_the_previous_close_give_no_body_signals_on_a_session_market():
    """Yahoo's ^FTSE bars open at the previous close on 96-100 % of the days of 2021-2025: the body is then the
    close-to-close move and the overnight gap hides in a shadow (^FTSE had the most bearish engulfings of 37
    markets). On a session market the signals read from the candle body are off while half of the last 20 bars
    open at the previous close. A market that trades around the clock (crypto, forex) does open where it closed,
    so with continuous=True it keeps them."""
    df = make_ohlcv(900, seed=27, vol=0.02)
    df.iloc[400:700, df.columns.get_loc("open")] = df["close"].iloc[399:699].to_numpy()
    df["high"] = df[["open", "high"]].max(axis=1)
    df["low"] = df[["open", "low"]].min(axis=1)
    frame, _ = build_frame(df)
    body, others = sorted(BODY_SIGNALS), [s.id for s in REGISTRY if s.id not in BODY_SIGNALS]
    ev = evaluate(frame)
    assert not ev[body].iloc[409:710].to_numpy().any()                   # from the 10th such bar of 20 on
    assert ev[body].iloc[:400].to_numpy().any() and ev[body].iloc[710:].to_numpy().any()
    assert ev[others].iloc[409:710].to_numpy().sum() > 50
    around_the_clock = evaluate(frame, continuous=True)
    assert around_the_clock[body].iloc[409:710].to_numpy().sum() > 30
    assert around_the_clock[others].equals(ev[others])


def test_settlement_only_bars_give_no_fair_value_gaps():
    """Settlement-only futures bars (open = high = low = close and no volume: two bars in three of PL=F on Yahoo)
    leave a 'gap' after almost every move; fvg_up / fvg_dn fired on 40 % / 37 % of PL=F's bars. They are off
    while half of the last 20 bars are flat."""
    df = make_ohlcv(700, seed=25, vol=0.02)
    flat = [i for i in range(300, 600) if i % 3]
    close = df.iloc[flat, df.columns.get_loc("close")].to_numpy()
    for col in ("open", "high", "low"):
        df.iloc[flat, df.columns.get_loc(col)] = close
    df.iloc[flat, df.columns.get_loc("volume")] = 0.0
    frame, _ = build_frame(df)
    gaps = sorted(RANGE_SIGNALS)
    assert frame[["fvg_up", "fvg_down"]].iloc[330:600].to_numpy().sum() > 30
    ev = evaluate(frame)
    assert not ev[gaps].iloc[330:600].to_numpy().any()
    assert ev[gaps].iloc[:300].to_numpy().any() and ev[gaps].iloc[620:].to_numpy().any()
    assert not ev[sorted(BODY_SIGNALS | VOLUME_SIGNALS)].iloc[330:600].to_numpy().any()   # no body, no volume


def test_scattered_settlement_only_bars_give_no_fair_value_gaps_next_to_them():
    """SI=F and KC=F carry settlement-only bars (high == low) on 9-13 % of their days, scattered: too few for the
    20-bar rule, yet 36 % / 44 % of their gaps had one among their three bars. A settlement price is not a traded
    range, so a gap next to it is no imbalance: fvg_up / fvg_dn are off where one of the gap's three bars is
    flat. The other gaps still count."""
    df = make_ohlcv(700, seed=28, vol=0.02)
    flat = list(range(300, 600, 8))
    close = df.iloc[flat, df.columns.get_loc("close")].to_numpy()
    for col in ("open", "high", "low"):
        df.iloc[flat, df.columns.get_loc(col)] = close
    frame, _ = build_frame(df)
    near_flat = np.zeros(len(df), dtype=bool)
    for i in flat:
        near_flat[i:i + 3] = True                                        # the gaps whose three bars hold bar i
    gaps = frame[["fvg_up", "fvg_down"]].to_numpy().any(axis=1)
    assert (gaps & near_flat).sum() >= 5                                 # structure.py finds gaps next to them
    fired = evaluate(frame)[sorted(RANGE_SIGNALS)].to_numpy().any(axis=1)
    assert not (fired & near_flat).any()
    assert (fired & ~near_flat)[300:600].sum() >= 5


@pytest.mark.parametrize("seed,sid,first,second,thin_end,scale", [
    (319, "div_obv_bear", 411, 434, 420, 0.01),     # the first pivot in the thin weeks: 9 thin bars in the pair
    (305, "div_obv_bull", 388, 434, 420, 0.01),     # the pivots around the thin weeks: 20 thin bars in the pair
    (306, "div_obv_bull", 438, 470, 440, 0.0),      # the first pivot on the next-to-last bar without volume:
])                                                  # 2 thin bars in the pair, but the swing was not traded
def test_an_obv_divergence_needs_traded_volume_between_its_pivots(seed, sid, first, second, thin_end, scale):
    """The expiring contract's thin volume from bar 400, then the new contract. An OBV divergence that reads those
    weeks compares OBV readings that thin bars barely moved, or starts from a swing the expiring contract printed
    (ZS=F 2025-10-08 and 2022-07-01, ZC=F 2025-06-17 on Yahoo). It becomes known once the last 21 bars traded
    normally, so the window gate lets it through: an OBV divergence is dropped when its first pivot traded thin
    or more than 2 bars from its first pivot to its second (both included) did. The other OBV divergences are
    kept."""
    df = make_ohlcv(700, seed=seed, vol=0.02)
    v = df.columns.get_loc("volume")
    df.iloc[400:thin_end, v] = df.iloc[400:thin_end, v].to_numpy() * scale
    frame, pivots = build_frame(df)
    t = second + 5                                                        # where the second pivot becomes known
    assert {(p.pos, p.known_pos) for p in pivots if p.pos in (first, second)} == {(first, first + 5), (second, t)}
    assert divergences.divergences(frame, pivots, min_gap=5, max_gap=60)[sid].iloc[t]   # divergences.py pairs them
    ev = evaluate(frame)
    assert not frame[sid].iloc[t] and not ev[sid].iloc[t]
    reference = _obv_divergences_reference(frame, pivots)
    for col in ("div_obv_bull", "div_obv_bear"):
        assert (frame[col].to_numpy() == reference[col].to_numpy()).all(), \
            (col, fired_bars(frame, col), fired_bars(reference, col))
    assert ev[["div_obv_bull", "div_obv_bear"]].iloc[440:].to_numpy().any()      # the new contract's still count


def test_thin_volume_before_a_futures_roll_switches_the_volume_signals_off():
    """Continuous futures on Yahoo carry the expiring contract's volume for weeks before a roll (KC=F: 0-375
    contracts, then 13,129): rvol20 then measures the new contract against those weeks, a surge that never
    happened. Volume signals are off while 3 or more of the last 21 bars traded under 5 % of the usual volume
    (the median of the 60 bars before) or not at all; isolated holidays without volume do not switch them off."""
    df = make_ohlcv(600, seed=24, vol=0.02)
    v = df.columns.get_loc("volume")
    df.iloc[400:420, v] = df.iloc[400:420, v].to_numpy() * 0.01           # four thin weeks, then the new contract
    df.iloc[[300, 310], v] = 0.0                                         # two holidays
    for t, volume in ((312, 6e6), (425, 2.5e6), (470, 6e6)):              # big green candles
        prev = df["close"].iloc[t - 1]
        df.iloc[t] = (prev, prev * 1.052, prev * 0.998, prev * 1.05, volume)
    frame, _ = build_frame(df)
    assert frame["rvol20"].iloc[425] >= 2                                 # an ordinary volume after thin weeks
    ev = evaluate(frame)
    assert not ev[sorted(VOLUME_SIGNALS)].iloc[402:438].to_numpy().any()  # bars 400-419 are thin
    assert ev["vol_surge_up"].iloc[312] and ev["vol_surge_up"].iloc[470] and not ev["vol_surge_up"].iloc[425]
    assert ev[sorted(VOLUME_SIGNALS)].iloc[438:].to_numpy().any()


@pytest.mark.parametrize("seed", [700, 701, 702])
def test_volume_signals_wait_for_warm_indicators_when_volume_starts_late(seed):
    """An index whose Yahoo history has volume only from some date: right after it, rvol20's mean, the cmf / mfi
    windows and the OBV EMA still hold the bars without volume (obv_up / obv_dn fired on that first bar itself).
    Each volume signal counts its warm-up from the first bar with volume."""
    df = make_ohlcv(700, seed=seed, vol=0.02)
    df.iloc[:300, df.columns.get_loc("volume")] = 0.0
    ev = evaluate(build_frame(df)[0])
    for sid in VOLUME_SIGNALS:
        assert not ev[sid].iloc[:300 + effective_warmup(BY_ID[sid])].any(), (sid, fired_bars(ev, sid)[:3])
    assert ev[sorted(VOLUME_SIGNALS)].iloc[400:].to_numpy().any()


@pytest.mark.parametrize("seed,stray", [(0, 5), (1, 0), (9, 150)])
def test_a_stray_early_volume_print_does_not_start_the_warm_up(seed, stray):
    """Volume starts at bar 330, and one bar long before it reports some (Yahoo's ^FCHI reports volume on
    alternate days in its first weeks). The volume signals count their warm-up from where volume really starts:
    the first bar with volume of the first 21 bars that traded normally, not the stray print. Counted from the
    print, they fired once the thin-volume gate opened (18 bars after volume started), while the OBV EMA and the
    cmf window still held the bars without volume."""
    df = make_ohlcv(700, seed=seed, vol=0.02)
    v = df.columns.get_loc("volume")
    df.iloc[:330, v] = 0.0
    df.iloc[stray, v] = 2_000_000.0
    ev = evaluate(build_frame(df)[0])
    for sid in VOLUME_SIGNALS:
        assert not ev[sid].iloc[:330 + effective_warmup(BY_ID[sid])].any(), (sid, fired_bars(ev, sid)[:3])
    assert ev[sorted(VOLUME_SIGNALS)].iloc[400:].to_numpy().any()


@pytest.mark.parametrize("seed", [710, 711])
def test_one_stray_volume_bar_does_not_wake_the_volume_signals(seed):
    """A frame without volume (forex) with a single bar that reports some: no volume signal, no OBV divergence."""
    df = make_ohlcv(700, seed=seed, vol=0.02)
    df["volume"] = 0.0
    df.iloc[350, df.columns.get_loc("volume")] = 5_000_000.0
    ev = evaluate(build_frame(df)[0])
    assert not ev[sorted(VOLUME_SIGNALS)].to_numpy().any(), [s for s in sorted(VOLUME_SIGNALS) if ev[s].any()]


def test_volume_signals_never_fire_before_the_first_full_volume_window():
    """Volume from bar 0, and an mfi14 that crosses 80 downwards on every odd bar. Before bar 20 no 21-bar window
    is complete, so rows <= t cannot tell where volume really starts: no volume signal fires there (mfi's own
    warm-up, 15, is shorter), and every early bar agrees with a run cut at it."""
    frame, _ = build_frame(make_ohlcv(80, seed=3))
    frame = frame.assign(mfi14=np.where(np.arange(len(frame)) % 2, 70.0, 90.0))
    full = evaluate(frame)
    assert effective_warmup(BY_ID["mfi_dn"]) < 20
    assert not full[sorted(VOLUME_SIGNALS)].iloc[:20].to_numpy().any()
    assert full["mfi_dn"].iloc[21]                                   # the first odd bar of the first full window
    for t in range(30):
        assert (evaluate(frame.iloc[:t + 1]).iloc[t] == full.iloc[t]).all(), t


def test_new_52_week_high_needs_a_full_year_of_history():
    df = make_ohlcv(500, seed=29, drift=-0.001)
    for t, should_fire in ((200, False), (420, True)):
        bar = df.copy()
        prev = bar["close"].iloc[t - 1]
        top = bar["high"].iloc[:t].max() * 1.03                           # above everything so far
        bar.iloc[t] = (prev, top * 1.001, prev * 0.999, top, 2_000_000.0)
        ev = evaluate(build_frame(bar)[0])
        assert bool(ev["high52_break"].iloc[t]) is should_fire, t


def test_squeeze_breakout():
    rng = np.random.default_rng(3)
    busy = list(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 220))))
    flat = [busy[-1]] * 30                                                # the bands shrink to nothing
    rows = candles_through(busy + flat + [busy[-1] * 1.04], wick=0.05)
    ev = evaluate_crafted(build_frame(frame_from_rows(rows))[0])
    assert ev["squeeze_up"].iloc[-1] and not ev["squeeze_dn"].iloc[-1]
    rows = candles_through(busy + flat + [busy[-1] * 0.96], wick=0.05)
    ev = evaluate_crafted(build_frame(frame_from_rows(rows))[0])
    assert ev["squeeze_dn"].iloc[-1] and not ev["squeeze_up"].iloc[-1]


def test_trend_turn_marks_the_bar_the_trend_changes():
    frame, _ = build_frame(make_ohlcv(900, seed=61, vol=0.02))
    ev = evaluate(frame)
    t = frame["trend"].to_numpy()
    for sid, state in (("trend_turn_up", 1), ("trend_turn_dn", -1)):
        bars = fired_bars(ev, sid)
        assert bars, sid
        assert all(t[i] == state and t[i - 1] != state for i in bars), sid


# -------------------------------------------------------------------------------- whole-frame checks

def test_build_frame_returns_the_pivots_it_used():
    df = make_ohlcv(400, seed=2)
    frame, piv = build_frame(df)
    assert piv == known_pivots(df, k=5)
    assert build_frame(df, k=3)[1] == known_pivots(df, k=3)
    assert frame.index.equals(df.index)
    for col in ("trend", "atr14", "cdl_hammer", "bos_up", "fvg_up", "ob_retest_bull", "fig_double_bottom_up",
                "div_rsi_bull", "sup_lo", "sup_hi", "res_lo", "res_hi", "fib_dir", "fib_500", "h52", "l52"):
        assert col in frame.columns, col
    assert not frame.columns.duplicated().any()


def test_build_frame_needs_dates():
    with pytest.raises(TypeError):
        build_frame(make_ohlcv(100).reset_index(drop=True))


@pytest.mark.parametrize("n", [0, 1, 2, 30])
def test_short_frames(n):
    ev = evaluate(build_frame(make_ohlcv(max(n, 1)).iloc[:n])[0])
    assert ev.shape == (n, len(REGISTRY))
    if n <= 2:
        assert not ev.to_numpy().any()              # every signal needs at least two bars
    for s in REGISTRY:
        assert not ev[s.id].iloc[:effective_warmup(s)].any(), s.id


def test_every_family_fires_on_long_random_series():
    fired = set()
    for seed in (71, 72, 73):
        ev = evaluate(build_frame(make_ohlcv(1300, seed=seed, vol=0.02))[0])
        fired |= {s.family for s in REGISTRY if ev[s.id].any()}
    assert fired == set(FAMILIES)
