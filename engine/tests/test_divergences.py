import itertools
import json

import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.divergences import divergences, latest_divergences
from trader.analysis.pivots import Pivot, known_pivots


def test_regular_bullish_rsi_divergence():
    # steep fall to 80, bounce, then a slow drift to a slightly lower low: RSI makes a higher low
    path = list(np.linspace(120, 80, 15)) + list(np.linspace(80, 92, 8)) + list(np.linspace(92, 79, 30)) + list(np.linspace(79, 90, 10))
    df = frame_from_rows([(p, p + 0.3, p - 0.3, p) for p in path])
    di = ind.compute_all(df)
    dv = divergences(di, known_pivots(df, k=3))
    assert dv["div_rsi_bull"].any()
    assert latest_divergences(di, known_pivots(df, k=3))


def test_divergence_columns_and_no_lookahead():
    df = make_ohlcv(300, seed=21, vol=0.02)
    di = ind.compute_all(df)
    full = divergences(di, known_pivots(df, k=5))
    expected = {"div_rsi_bull", "div_rsi_bear", "div_rsi_hbull", "div_rsi_hbear",
                "div_macd_bull", "div_macd_bear", "div_obv_bull", "div_obv_bear"}
    assert set(full.columns) == expected
    cut = df.iloc[:230]
    dc = divergences(ind.compute_all(cut), known_pivots(cut, k=5))
    pd.testing.assert_series_equal(full.iloc[229], dc.iloc[229], check_names=False)


# ------------------------------------------------------------------------------------------ helpers

COLUMNS = ["div_rsi_bull", "div_rsi_bear", "div_rsi_hbull", "div_rsi_hbear",
           "div_macd_bull", "div_macd_bear", "div_obv_bull", "div_obv_bear"]
DELAY = 3      # confirmation delay (k) of the hand-made pivots


def price_frame(path, volume=1_000_000.0):
    return frame_from_rows([(p, p + 0.3, p - 0.3, p) for p in path], volume=volume)


def mirror(path):
    """The same path upside down: lows become highs, falls become rallies."""
    return [200.0 - p for p in path]


def analyse(path, k=3, volume=1_000_000.0, **limits):
    df = price_frame(path, volume)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=k)
    return di, piv, divergences(di, piv, **limits)


def fired(dv):
    """{column: [bar positions where it is True]}, only for the columns that fire at all."""
    return {c: np.flatnonzero(dv[c].to_numpy()).tolist() for c in dv.columns if dv[c].any()}


def bull_path(drift_bars=30):
    """Steep fall to 80 (RSI 0), bounce to 92, then a slow drift to a slightly lower low (RSI recovers).

    Lows at bar 14 (price 79.7) and bar 22 + drift_bars (78.7); k = 3.
    """
    return (list(np.linspace(120, 80, 15)) + list(np.linspace(80, 92, 8))
            + list(np.linspace(92, 79, drift_bars)) + list(np.linspace(79, 90, 10)))


def hidden_bull_path():
    """Choppy slow decline to a low (RSI ~37), a long rally, then a short sharp drop to a HIGHER low (RSI ~32).

    Lows at bar 25 (price 102.5) and bar 50 (103.5), the high between them at bar 45; k = 3.
    """
    p = [105.0]
    for _ in range(12):
        p += [p[-1] - 1.0, p[-1] - 1.0 + 0.9]
    p.append(p[-1] - 1.0)
    low = p[-1]
    p += list(np.linspace(low, low + 20, 21)[1:])
    p += list(np.linspace(p[-1], low + 1, 6)[1:])
    p += list(np.linspace(p[-1], p[-1] + 6, 8)[1:])
    return p


def obv_path():
    """Steep fall to 80, then 40 small up bars and 4 big down bars to a lower low.

    Price makes a lower low while the net signed volume between the lows is positive.
    Lows at bar 14 (price 79.7) and bar 58 (78.7); k = 3.
    """
    return (list(np.linspace(120, 80, 15)) + list(np.linspace(80, 88, 41)[1:])
            + list(np.linspace(88, 79, 5)[1:]) + list(np.linspace(79, 87, 9)[1:]))


def osc_frame(n, **overrides):
    """Frame with just the three oscillator columns; flat unless given {bar: value} overrides."""
    cols = {"rsi14": np.full(n, 50.0), "macd_hist": np.zeros(n), "obv": np.zeros(n)}
    for col, values in overrides.items():
        for pos, v in values.items():
            cols[col][pos] = v
    return pd.DataFrame(cols, index=pd.bdate_range("2023-01-02", periods=n))


def low(pos, price, k=DELAY):
    return Pivot(pos, pos + k, price, "L")


def high(pos, price, k=DELAY):
    return Pivot(pos, pos + k, price, "H")


# ------------------------------------------------------------------- realistic price paths, by hand

def test_regular_bullish_signal_lands_on_the_second_lows_known_pos():
    di, piv, dv = analyse(bull_path())
    lows = [p for p in piv if p.kind == "L"]
    assert [p.pos for p in lows] == [14, 52]
    assert lows[1].price < lows[0].price                                   # lower low in price ...
    assert di["rsi14"].iloc[52] - di["rsi14"].iloc[14] >= 2.0              # ... higher low in RSI, by 2+ points
    assert lows[1].known_pos == 55
    # RSI and the MACD histogram both made a higher low; OBV fell with the price, so it stays quiet
    assert fired(dv) == {"div_rsi_bull": [55], "div_macd_bull": [55]}


def test_regular_bearish_rsi_divergence():
    di, piv, dv = analyse(mirror(bull_path()))
    highs = [p for p in piv if p.kind == "H"]
    assert [p.pos for p in highs] == [14, 52]
    assert highs[1].price > highs[0].price                                 # higher high in price ...
    assert di["rsi14"].iloc[14] - di["rsi14"].iloc[52] >= 2.0              # ... lower high in RSI, by 2+ points
    assert fired(dv) == {"div_rsi_bear": [55], "div_macd_bear": [55]}


def test_hidden_bullish_rsi_divergence():
    di, piv, dv = analyse(hidden_bull_path())
    lows = [p for p in piv if p.kind == "L"]
    assert [p.pos for p in lows] == [25, 50]
    assert lows[1].price > lows[0].price                                   # higher low in price ...
    assert di["rsi14"].iloc[25] - di["rsi14"].iloc[50] >= 2.0              # ... lower low in RSI, by 2+ points
    assert fired(dv) == {"div_rsi_hbull": [53]}                            # hidden: RSI only, never "regular"


def test_hidden_bearish_rsi_divergence():
    di, piv, dv = analyse(mirror(hidden_bull_path()))
    highs = [p for p in piv if p.kind == "H"]
    assert [p.pos for p in highs] == [25, 50]
    assert highs[1].price < highs[0].price                                 # lower high in price ...
    assert di["rsi14"].iloc[50] - di["rsi14"].iloc[25] >= 2.0              # ... higher high in RSI, by 2+ points
    assert fired(dv) == {"div_rsi_hbear": [53]}


@pytest.mark.parametrize("drift_bars, gap, signals", [(52, 60, True), (53, 61, False), (62, 70, False)])
def test_gap_limits_on_a_realistic_frame(drift_bars, gap, signals):
    di, piv, dv = analyse(bull_path(drift_bars))
    lows = [p for p in piv if p.kind == "L"]
    assert lows[1].pos - lows[0].pos == gap
    both = {"div_rsi_bull": [lows[1].known_pos], "div_macd_bull": [lows[1].known_pos]}
    assert fired(dv) == (both if signals else {})
    # lift the limit and the very same pair of lows diverges, so the gap was the only thing in the way
    assert fired(divergences(di, piv, max_gap=gap)) == both


def test_obv_divergence_needs_volume():
    _, piv, dv = analyse(obv_path())
    assert [p.pos for p in piv if p.kind == "L"] == [14, 58]
    assert fired(dv) == {"div_rsi_bull": [61], "div_macd_bull": [61], "div_obv_bull": [61]}
    _, _, bear = analyse(mirror(obv_path()))
    assert fired(bear) == {"div_rsi_bear": [61], "div_macd_bear": [61], "div_obv_bear": [61]}


def test_zero_volume_never_signals_obv():
    for path, expected in ((obv_path(), {"div_rsi_bull": [61], "div_macd_bull": [61]}),
                           (mirror(obv_path()), {"div_rsi_bear": [61], "div_macd_bear": [61]})):
        di, _, dv = analyse(path, volume=0.0)
        assert (di["obv"] == 0).all()
        assert not dv[["div_obv_bull", "div_obv_bear"]].to_numpy().any()
        assert fired(dv) == expected                                       # price and momentum still diverge
    # a series with no volume at all (NaN) is just as silent
    df = price_frame(obv_path())
    df["volume"] = np.nan
    di = ind.compute_all(df)
    assert not divergences(di, known_pivots(df, k=3))[["div_obv_bull", "div_obv_bear"]].to_numpy().any()


# ------------------------------------------------------------------------ hand-made pivots and gaps

OSC_LEVELS = {"rsi14": (30.0, 60.0), "macd_hist": (-1.0, 0.5), "obv": (-5e6, 2e6)}        # (lower, higher)
MOVES = ("down", "flat", "up")                                       # of the second pivot against the first
EXPECTED_COLUMN = {                                                  # (pivot kind, price, oscillator) -> column
    ("L", "down", "up"): {"rsi14": "div_rsi_bull", "macd_hist": "div_macd_bull", "obv": "div_obv_bull"},
    ("L", "up", "down"): {"rsi14": "div_rsi_hbull"},                 # hidden: RSI only
    ("H", "up", "down"): {"rsi14": "div_rsi_bear", "macd_hist": "div_macd_bear", "obv": "div_obv_bear"},
    ("H", "down", "up"): {"rsi14": "div_rsi_hbear"},
}


@pytest.mark.parametrize("kind", ["L", "H"])
@pytest.mark.parametrize("price_move", MOVES)
@pytest.mark.parametrize("osc_move", MOVES)
def test_rule_table_for_every_oscillator(kind, price_move, osc_move):
    a, b = 10, 40
    pa, pb = {"down": (100.0, 95.0), "flat": (100.0, 100.0), "up": (100.0, 105.0)}[price_move]
    piv = [Pivot(a, a + DELAY, pa, kind), Pivot(b, b + DELAY, pb, kind)]
    for col, (lower, higher) in OSC_LEVELS.items():
        va, vb = {"down": (higher, lower), "flat": (lower, lower), "up": (lower, higher)}[osc_move]
        dv = divergences(osc_frame(60, **{col: {a: va, b: vb}}), piv)     # the other oscillators stay flat
        column = EXPECTED_COLUMN.get((kind, price_move, osc_move), {}).get(col)
        assert fired(dv) == ({column: [b + DELAY]} if column else {}), col


RSI_RULES = [("L", "down", "up", "div_rsi_bull"), ("H", "up", "down", "div_rsi_bear"),
             ("L", "up", "down", "div_rsi_hbull"), ("H", "down", "up", "div_rsi_hbear")]


@pytest.mark.parametrize("kind, price_move, osc_move, column", RSI_RULES)
@pytest.mark.parametrize("delta, signals", [(0.5, False), (1.99, False), (2.0, True), (2.01, True), (30.0, True)])
def test_rsi_divergences_need_a_two_point_difference(kind, price_move, osc_move, column, delta, signals):
    # regular and hidden alike: the RSI of the two pivots must differ by min_rsi_delta (2.0) or more
    a, b = 10, 40
    pa, pb = {"down": (100.0, 95.0), "up": (100.0, 105.0)}[price_move]
    di = osc_frame(60, rsi14={a: 40.0, b: 40.0 + delta if osc_move == "up" else 40.0 - delta})
    piv = [Pivot(a, a + DELAY, pa, kind), Pivot(b, b + DELAY, pb, kind)]
    assert fired(divergences(di, piv)) == ({column: [b + DELAY]} if signals else {})
    assert [d["kind"] for d in latest_divergences(di, piv)] == ([column] if signals else [])


def test_macd_and_obv_only_need_to_differ_strictly():
    piv = [low(10, 100.0), low(40, 95.0)]
    di = osc_frame(60, rsi14={10: 40.0, 40: 41.99}, macd_hist={10: 0.0, 40: 1e-9}, obv={10: 0.0, 40: 1.0})
    assert fired(divergences(di, piv)) == {"div_macd_bull": [43], "div_obv_bull": [43]}    # RSI moved by 1.99 only


def test_min_rsi_delta_is_a_parameter():
    piv = [low(10, 100.0), low(40, 95.0)]
    bull = {"div_rsi_bull": [43]}
    di = osc_frame(60, rsi14={10: 40.0, 40: 44.0})                         # a higher low in RSI, by 4 points
    assert fired(divergences(di, piv)) == bull
    assert fired(divergences(di, piv, min_rsi_delta=4.0)) == bull          # the minimum itself is enough
    assert fired(divergences(di, piv, min_rsi_delta=4.01)) == {}
    assert [d["kind"] for d in latest_divergences(di, piv, min_rsi_delta=4.0)] == ["div_rsi_bull"]
    assert latest_divergences(di, piv, min_rsi_delta=4.01) == []
    # 0 switches the minimum off, but the RSI must still differ
    tiny = osc_frame(60, rsi14={10: 40.0, 40: 40.001})
    assert fired(divergences(tiny, piv)) == {}
    assert fired(divergences(tiny, piv, min_rsi_delta=0.0)) == bull
    assert fired(divergences(osc_frame(60, rsi14={10: 40.0, 40: 40.0}), piv, min_rsi_delta=0.0)) == {}


@pytest.mark.parametrize("gap, signals", [(3, False), (4, False), (5, True), (6, True),
                                          (59, True), (60, True), (61, False), (70, False)])
def test_gap_limits_on_hand_made_pivots(gap, signals):
    a, b = 10, 10 + gap
    di = osc_frame(b + 10, rsi14={a: 30.0, b: 60.0})
    dv = divergences(di, [low(a, 100.0), low(b, 95.0)])
    assert fired(dv) == ({"div_rsi_bull": [b + DELAY]} if signals else {})


def test_gap_limits_are_parameters():
    di = osc_frame(100, rsi14={10: 30.0, 13: 60.0, 80: 60.0})
    near = [low(10, 100.0), low(13, 95.0)]                                 # 3 bars apart
    far = [low(10, 100.0), low(80, 95.0)]                                  # 70 bars apart
    assert fired(divergences(di, near)) == {}
    assert fired(divergences(di, near, min_gap=3)) == {"div_rsi_bull": [16]}
    assert fired(divergences(di, far)) == {}
    assert fired(divergences(di, far, max_gap=70)) == {"div_rsi_bull": [83]}
    assert fired(divergences(di, far, min_gap=71, max_gap=200)) == {}


def test_signal_is_on_the_bar_where_the_second_pivot_is_known():
    di = osc_frame(100, rsi14={20: 30.0, 50: 60.0})
    piv = [Pivot(20, 25, 100.0, "L"), Pivot(50, 58, 95.0, "L")]            # confirmed 5 and 8 bars late
    dv = divergences(di, piv)
    assert fired(dv) == {"div_rsi_bull": [58]}
    assert dv.index[58] == di.index[58]


def test_only_adjacent_pivots_of_the_same_kind_are_compared():
    # L1 vs L3 alone would be a bullish divergence (99 < 100 with RSI 41 > 40), but L2 sits in between
    piv = [low(10, 100.0), high(20, 110.0), low(30, 101.0), high(40, 109.0), low(50, 99.0)]
    di = osc_frame(80, rsi14={10: 40.0, 30: 45.0, 50: 41.0})
    assert fired(divergences(di, piv)) == {}


def test_highs_and_lows_are_paired_separately():
    piv = [low(10, 100.0), high(20, 110.0), low(30, 95.0), high(40, 115.0)]
    di = osc_frame(80, rsi14={10: 30.0, 30: 40.0, 20: 70.0, 40: 60.0})
    assert fired(divergences(di, piv)) == {"div_rsi_bull": [33], "div_rsi_bear": [43]}


def test_nan_oscillator_values_give_no_signal():
    piv = [low(10, 100.0), low(40, 95.0)]
    rising = {"rsi14": {10: 30.0, 40: 60.0}, "macd_hist": {10: -1.0, 40: 0.5}, "obv": {10: -5e6, 40: 2e6}}
    column = {"rsi14": "div_rsi_bull", "macd_hist": "div_macd_bull", "obv": "div_obv_bull"}
    assert set(fired(divergences(osc_frame(60, **rising), piv))) == set(column.values())
    for col, bar in itertools.product(rising, (10, 40)):
        di = osc_frame(60, **rising)
        di.iloc[bar, di.columns.get_loc(col)] = np.nan
        assert set(fired(divergences(di, piv))) == set(column.values()) - {column[col]}


def test_nan_pivot_price_gives_no_signal():
    di = osc_frame(60, rsi14={10: 30.0, 40: 60.0})
    assert fired(divergences(di, [low(10, 100.0), low(40, 95.0)])) == {"div_rsi_bull": [43]}
    assert fired(divergences(di, [low(10, np.nan), low(40, 95.0)])) == {}
    assert fired(divergences(di, [low(10, 100.0), low(40, np.nan)])) == {}


def test_pivots_not_known_inside_the_frame_are_ignored():
    # the pair (30, 37) diverges but is only confirmed at bar 40, one past the last bar of this 40-bar frame
    di = osc_frame(40, rsi14={10: 30.0, 30: 60.0, 37: 70.0})
    piv = [low(10, 100.0), low(30, 95.0), low(37, 90.0), low(50, 85.0)]
    assert fired(divergences(di, piv)) == {"div_rsi_bull": [33]}


def test_a_pivot_without_rsi_still_separates_its_neighbours():
    # the lows at 10 and 50 alone would be a bullish divergence, but the low at 30 sits between them
    di = osc_frame(80, rsi14={10: 30.0, 30: np.nan, 50: 60.0})
    assert fired(divergences(di, [low(10, 100.0), low(50, 95.0)])) == {"div_rsi_bull": [53]}
    piv = [low(10, 100.0), low(30, 98.0), low(50, 95.0)]
    assert fired(divergences(di, piv)) == {}
    assert latest_divergences(di, piv) == []


@pytest.mark.parametrize("bad", [Pivot(-1, 2, 100.0, "L"),            # before the first bar
                                 Pivot(10, 9, 100.0, "H"),            # known before it happened
                                 Pivot(500, 400, 100.0, "L"),         # the same, far beyond the frame
                                 Pivot(-3, 500, 100.0, "H")])         # a late known_pos does not hide a negative pos
def test_malformed_pivots_are_rejected(bad):
    di = osc_frame(60, rsi14={10: 30.0, 40: 60.0})
    piv = [low(10, 100.0), low(40, 95.0), bad]
    for fn in (divergences, latest_divergences):
        with pytest.raises(ValueError, match="malformed pivot"):
            fn(di, piv)


def test_known_pos_must_not_decrease_as_pos_increases():
    di = osc_frame(100, rsi14={20: 30.0, 50: 60.0})
    for kind in ("L", "H"):
        piv = [Pivot(20, 70, 100.0, kind), Pivot(50, 58, 95.0, kind)]          # the later pivot is known first
        for fn in (divergences, latest_divergences):
            with pytest.raises(ValueError, match="must not decrease"):
                fn(di, piv)
    # the rule is per kind, and equal confirmation bars are fine
    divergences(di, [Pivot(20, 70, 100.0, "L"), Pivot(50, 58, 110.0, "H")])
    assert fired(divergences(di, [Pivot(20, 55, 100.0, "L"), Pivot(50, 55, 95.0, "L")])) == {"div_rsi_bull": [55]}
    # it is checked for pivots beyond the frame too, which are otherwise ignored
    beyond = [low(10, 100.0), Pivot(40, 200, 95.0, "L"), low(45, 90.0)]
    with pytest.raises(ValueError, match="must not decrease"):
        divergences(osc_frame(60), beyond)


def test_pivots_on_the_same_bar_are_ordered_by_known_pos():
    # two lows on bar 10 that were confirmed at different times: the order of the input is irrelevant
    di = osc_frame(60, rsi14={10: 30.0, 40: 60.0})
    twins = [Pivot(10, 13, 100.0, "L"), Pivot(10, 15, 100.0, "L")]
    for piv in (twins + [low(40, 95.0)], twins[::-1] + [low(40, 95.0)]):
        assert fired(divergences(di, piv)) == {"div_rsi_bull": [43]}


def test_pivot_order_in_the_input_does_not_matter():
    piv = [low(10, 100.0), high(20, 110.0), low(30, 95.0), high(40, 115.0), low(60, 90.0), high(70, 118.0)]
    di = osc_frame(100, rsi14={10: 30.0, 30: 40.0, 60: 45.0, 20: 70.0, 40: 60.0, 70: 50.0})
    expected = divergences(di, piv)
    assert fired(expected)                                                 # not an empty comparison
    for seed in range(5):
        shuffled = [piv[i] for i in np.random.default_rng(seed).permutation(len(piv))]
        pd.testing.assert_frame_equal(divergences(di, shuffled), expected)
    pd.testing.assert_frame_equal(divergences(di, iter(piv)), expected)    # any iterable of pivots will do


# ------------------------------------------------------------------------------- degenerate input

def test_no_pivots_and_empty_frames():
    di = osc_frame(30)
    dv = divergences(di, [])
    assert list(dv.columns) == COLUMNS and dv.index.equals(di.index)
    assert not dv.to_numpy().any()
    empty = divergences(di.iloc[:0], [])
    assert list(empty.columns) == COLUMNS and len(empty) == 0
    assert latest_divergences(di, []) == []


def test_result_is_a_bool_frame_and_the_input_is_untouched():
    df = make_ohlcv(250, seed=4, vol=0.02)
    di = ind.compute_all(df)
    before = di.copy()
    dv = divergences(di, known_pivots(df, k=5))
    assert list(dv.columns) == COLUMNS
    assert (dv.dtypes == bool).all()
    assert dv.index.equals(di.index)
    pd.testing.assert_frame_equal(di, before)


def test_missing_indicator_columns_are_reported():
    di = ind.compute_all(make_ohlcv(100, seed=1))
    for fn in (divergences, latest_divergences):
        with pytest.raises(KeyError, match=r"obv.*compute_all"):
            fn(di.drop(columns="obv"), [])
        with pytest.raises(KeyError, match=r"rsi14.*compute_all"):
            fn(di.drop(columns=["rsi14", "macd_hist"]), [])


# --------------------------------------------------------------------------- latest_divergences

@pytest.fixture
def five_divergences():
    """Hand-made frame with five divergences on four different bars (two share bar 78)."""
    piv = [low(10, 100.0), low(30, 95.0), low(60, 97.0), high(40, 110.0), high(75, 115.0), high(100, 113.0)]
    di = osc_frame(130,
                   rsi14={10: 30.0, 30: 40.0, 60: 35.0, 40: 70.0, 75: 60.0, 100: 65.0},
                   obv={40: 5e6, 75: 1e6})
    return di, piv


def test_latest_divergences_fields():
    df = price_frame(bull_path())
    di = ind.compute_all(df)
    piv = known_pivots(df, k=3)
    found = latest_divergences(di, piv)
    assert {d["kind"] for d in found} == {"div_rsi_bull", "div_macd_bull"}
    for d in found:
        assert set(d) == {"kind", "osc", "a_pos", "a_price", "b_pos", "b_price"}
        assert (d["a_pos"], d["b_pos"]) == (14, 52)
        assert d["a_price"] == pytest.approx(79.7) and d["b_price"] == pytest.approx(78.7)
    assert {d["kind"]: d["osc"] for d in found} == {"div_rsi_bull": "rsi", "div_macd_bull": "macd"}


def test_latest_divergences_order_and_limit(five_divergences):
    di, piv = five_divergences
    everything = latest_divergences(di, piv, last_n=10)
    assert [d["b_pos"] for d in everything] == [30, 60, 75, 75, 100]                   # oldest first
    assert everything[0] == {"kind": "div_rsi_bull", "osc": "rsi", "a_pos": 10, "a_price": 100.0,
                             "b_pos": 30, "b_price": 95.0}
    assert everything[1]["kind"] == "div_rsi_hbull"
    assert {d["kind"] for d in everything[2:4]} == {"div_rsi_bear", "div_obv_bear"}
    assert {d["osc"] for d in everything[2:4]} == {"rsi", "obv"}
    assert everything[4]["kind"] == "div_rsi_hbear"
    assert latest_divergences(di, piv) == everything[-3:]                              # default last_n = 3
    assert latest_divergences(di, piv, last_n=4) == everything[-4:]
    assert latest_divergences(di, piv, last_n=1) == everything[-1:]
    assert latest_divergences(di, piv, last_n=0) == []
    assert latest_divergences(di, piv, last_n=-2) == []


def test_latest_divergences_on_one_bar_come_out_in_column_order():
    # Bar 50 is both a pivot low and a pivot high (an outside bar). Against the low of bar 20 it is a higher low in
    # RSI, MACD and OBV; against the high of bar 10 it is a lower high in all three. That is six divergences on
    # bar 53, and the high pair starts earlier than the low pair, so ordering by the first pivot would mix them up.
    piv = [high(10, 110.0), low(20, 100.0), low(50, 95.0), high(50, 115.0)]
    di = osc_frame(100, rsi14={10: 70.0, 20: 30.0, 50: 50.0}, macd_hist={10: 1.0, 20: -1.0, 50: 0.0},
                   obv={10: 5e6, 20: -5e6, 50: 0.0})
    dv = divergences(di, piv)
    in_column_order = [c for c in dv.columns if dv[c].iloc[53]]
    assert in_column_order == ["div_rsi_bull", "div_rsi_bear", "div_macd_bull", "div_macd_bear",
                               "div_obv_bull", "div_obv_bear"]
    assert [d["kind"] for d in latest_divergences(di, piv, last_n=10)] == in_column_order
    assert [d["kind"] for d in latest_divergences(di, piv, last_n=2)] == in_column_order[-2:]


def test_latest_divergences_agree_with_the_signal_frame(five_divergences):
    di, piv = five_divergences
    dv = divergences(di, piv)
    found = latest_divergences(di, piv, last_n=100)
    known_at = {p.pos: p.known_pos for p in piv}
    assert int(dv.to_numpy().sum()) == len(found) == 5
    for d in found:
        assert dv[d["kind"]].iloc[known_at[d["b_pos"]]]                                # same bar as the flag
    # custom gap limits are honoured the same way as in divergences(); the pairs are 20, 30, 35 and 25 bars wide
    for max_gap, count in ((19, 0), (29, 2), (30, 3), (35, 5)):
        assert len(latest_divergences(di, piv, last_n=100, max_gap=max_gap)) == count
        assert int(divergences(di, piv, max_gap=max_gap).to_numpy().sum()) == count


def test_latest_divergences_are_plain_python_values(five_divergences):
    di, piv = five_divergences
    found = latest_divergences(di, piv, last_n=100)
    json.dumps(found)                                                                  # exporter dumps these as is
    assert all(type(d["a_pos"]) is int and type(d["b_pos"]) is int for d in found)
    assert all(type(d["a_price"]) is float and type(d["b_price"]) is float for d in found)


# ------------------------------------------------------------------------- random walks, in bulk

@pytest.mark.parametrize("seed", [21, 22, 23])
def test_no_lookahead_on_whole_prefixes(seed):
    df = make_ohlcv(300, seed=seed, vol=0.02)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=5)
    full = divergences(di, piv)
    assert full.iloc[:230].to_numpy().any()                                            # not a vacuous comparison
    for cut in (120, 230, 299):
        sub = df.iloc[:cut]
        pd.testing.assert_frame_equal(full.iloc[:cut], divergences(ind.compute_all(sub), known_pivots(sub, k=5)))
        # pivots known only after the cut must not leak in either
        pd.testing.assert_frame_equal(full.iloc[:cut], divergences(di.iloc[:cut], piv))


@pytest.mark.parametrize("seed", [21, 22, 23])
def test_latest_divergences_are_the_flags_read_bar_by_bar_in_column_order(seed):
    df = make_ohlcv(300, seed=seed, vol=0.02)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=5)
    dv = divergences(di, piv)
    flags = [(bar, c) for bar in range(len(dv)) for c in dv.columns if dv[c].iloc[bar]]
    assert flags
    found = latest_divergences(di, piv, last_n=1000)
    assert [d["kind"] for d in found] == [c for _, c in flags]
    known_at = {(p.kind, p.pos): p.known_pos for p in piv}
    assert [known_at["L" if d["kind"].endswith("bull") else "H", d["b_pos"]] for d in found] == [b for b, _ in flags]


def mirrored(df, top=400.0):
    """The bars upside down (prices -> top - price); a high becomes a low and vice versa, volume is kept."""
    out = df.copy()
    out["open"], out["close"] = top - df["open"], top - df["close"]
    out["high"], out["low"] = top - df["low"], top - df["high"]
    return out


def test_a_mirror_image_swaps_bullish_and_bearish():
    pairs = [("div_rsi_bull", "div_rsi_bear"), ("div_rsi_hbull", "div_rsi_hbear"),
             ("div_macd_bull", "div_macd_bear"), ("div_obv_bull", "div_obv_bear")]
    seen = set()
    for seed in range(1, 7):
        df = make_ohlcv(400, seed=seed, vol=0.02)
        up = divergences(ind.compute_all(df), known_pivots(df, k=5))
        flipped = mirrored(df)
        down = divergences(ind.compute_all(flipped), known_pivots(flipped, k=5))
        for bull, bear in pairs:
            assert np.array_equal(down[bear].to_numpy(), up[bull].to_numpy()), (seed, bull)
            assert np.array_equal(down[bull].to_numpy(), up[bear].to_numpy()), (seed, bear)
        seen |= {c for c in up.columns if up[c].any()}
    assert seen == set(COLUMNS)                                                        # every column was exercised
