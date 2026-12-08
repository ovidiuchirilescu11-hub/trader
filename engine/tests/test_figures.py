import numpy as np
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.figures import (FIGURE_NAMES_RO, SIGNAL_COLUMNS, Figure, detect_figures, display_figures,
                                     figure_signals)
from trader.analysis.pivots import known_pivots


def seq(points, step=1.0):
    """Linear path through (n_bars, price) waypoints -> candles."""
    rows, price = [], points[0][1]
    for n, target in points[1:]:
        for q in np.linspace(price, target, n + 1)[1:]:
            rows.append((q, q + 0.3, q - 0.3, q))
        price = target
    return rows


def test_double_bottom_confirms_on_neckline_break():
    rows = seq([(0, 120), (20, 100), (10, 110), (10, 100.2), (15, 114)])
    df = frame_from_rows(rows)
    atr = ind.atr(df, 14)
    piv = known_pivots(df, k=3)
    figs = detect_figures(df, atr, piv)
    db = [f for f in figs if f.kind == "double_bottom"]
    assert db and db[-1].state == "confirmed"
    assert db[-1].target > 110
    sig = figure_signals(df, atr, piv)
    assert sig["fig_double_bottom_up"].any()


def test_head_and_shoulders_top():
    rows = seq([(0, 100), (10, 112), (8, 105), (10, 120), (10, 105.5), (8, 112.3), (10, 98)])
    df = frame_from_rows(rows)
    atr = ind.atr(df, 14)
    piv = known_pivots(df, k=3)
    figs = [f for f in detect_figures(df, atr, piv) if f.kind == "hs_top"]
    assert figs and figs[-1].state == "confirmed" and figs[-1].direction == -1


def test_signals_frame_shape_and_no_lookahead():
    df = make_ohlcv(320, seed=13, vol=0.02)
    atr = ind.atr(df, 14)
    full = figure_signals(df, atr, known_pivots(df, k=5))
    cut_df = df.iloc[:250]
    cut = figure_signals(cut_df, ind.atr(cut_df, 14), known_pivots(cut_df, k=5))
    assert list(full.columns) == list(cut.columns)
    assert full.iloc[:250].equals(cut)


# ------------------------------------------------------------------------------------ further cases

COLUMNS = ["fig_double_bottom_up", "fig_double_top_down", "fig_tri_asc_up", "fig_tri_asc_down",
           "fig_tri_desc_up", "fig_tri_desc_down", "fig_tri_sym_up", "fig_tri_sym_down", "fig_rect_up",
           "fig_rect_down", "fig_flag_bull_up", "fig_flag_bear_down", "fig_hs_top_down", "fig_hs_bottom_up"]


def mirror(rows, axis=200.0):
    """Upside-down copy of the candles: a top figure becomes the matching bottom figure."""
    return [(axis - o, axis - lo, axis - hi, axis - c) for o, hi, lo, c in rows]


def path(waypoints, noise=0.0, wick=0.35, seed=0):
    """(n_bars, price) waypoints -> candles that open at the previous close, with optional gaussian noise on
    the closes and the wicks (the review's generator, kept identical so its cases reproduce exactly)."""
    rng = np.random.default_rng(seed)
    rows, price, prev = [], waypoints[0][1], waypoints[0][1]
    for n, target in waypoints[1:]:
        for q in np.linspace(price, target, n + 1)[1:]:
            c = q + (rng.normal(0, noise) if noise else 0.0)
            o = prev
            hi = max(o, c) + wick + (abs(rng.normal(0, noise)) if noise else 0.0)
            lo = min(o, c) - wick - (abs(rng.normal(0, noise)) if noise else 0.0)
            rows.append((o, hi, lo, c))
            prev = c
        price = target
    return rows


def analyse(rows, k=3):
    df = frame_from_rows(rows)
    return df, ind.atr(df, 14), known_pivots(df, k=k)


def last_of(kind, rows, k=3):
    """(the last visible figure of `kind` at the last bar or None, the signal frame)."""
    df, atr, piv = analyse(rows, k)
    figs = [f for f in detect_figures(df, atr, piv) if f.kind == kind]
    return (figs[-1] if figs else None), figure_signals(df, atr, piv)


def kinds_ever_visible(rows, k=3):
    """Every figure kind visible at any bar of the series."""
    df, atr, piv = analyse(rows, k)
    return {f.kind for upto in range(len(df)) for f in detect_figures(df, atr, piv, upto=upto)}


def fitted_sides(piv, atr, t):
    """Least-squares sides through the last two known highs and lows at bar t (independent of the module):
    (slope_high / A, slope_low / A, mean width / A, width at the last pivot / width at the first pivot)."""
    hs = [p for p in piv if p.kind == "H" and p.known_pos <= t][-2:]
    ls = [p for p in piv if p.kind == "L" and p.known_pos <= t][-2:]
    up = np.polyfit([p.pos for p in hs], [p.price for p in hs], 1)
    dn = np.polyfit([p.pos for p in ls], [p.price for p in ls], 1)
    x0, x1 = min(hs[0].pos, ls[0].pos), max(hs[-1].pos, ls[-1].pos)
    w0, w1 = np.polyval(up - dn, x0), np.polyval(up - dn, x1)
    a = atr.iloc[t]
    return up[0] / a, dn[0] / a, (w0 + w1) / 2 / a, w1 / w0


def test_double_bottom_geometry_and_confirmation_bar():
    fig, sig = last_of("double_bottom", seq([(0, 120), (20, 100), (10, 110), (10, 100.2), (15, 114)]))
    assert [p for p, _ in fig.points] == [19, 29, 39]
    assert fig.confirmed_pos == 50 and fig.direction == 1
    assert fig.neckline[1] == fig.neckline[3] == pytest.approx(110.3)
    assert fig.target == pytest.approx(110.3 + (110.3 - 99.7))
    assert fig.name_ro == "Dublu fund"
    assert sig["fig_double_bottom_up"].sum() == 1 and sig["fig_double_bottom_up"].iloc[50]


def test_double_top_confirms_on_neckline_break():
    fig, sig = last_of("double_top", seq([(0, 100), (20, 120), (10, 110), (10, 119.8), (15, 106)]))
    assert fig is not None and fig.state == "confirmed" and fig.direction == -1
    assert [p for p, _ in fig.points] == [19, 29, 39]
    assert fig.confirmed_pos == 50
    assert fig.neckline[1] == fig.neckline[3] == pytest.approx(109.7)
    assert fig.target == pytest.approx(109.7 - (120.3 - 109.7))
    assert fig.name_ro == "Dublu vârf"
    assert sig["fig_double_top_down"].sum() == 1 and sig["fig_double_top_down"].iloc[50]


def test_failed_double_bottom_has_no_signal():
    # the second bottom is in place, then price falls through the bottoms instead of the neckline
    fig, sig = last_of("double_bottom", seq([(0, 120), (20, 100), (10, 110), (10, 100.2), (6, 104), (10, 95)]))
    assert fig is not None and fig.state == "failed"
    assert fig.confirmed_pos is None and fig.target is None
    assert not sig["fig_double_bottom_up"].any()


def test_head_and_shoulders_geometry_and_inverse():
    rows = seq([(0, 100), (10, 112), (8, 105), (10, 120), (10, 105.5), (8, 112.3), (10, 98)])
    top, sig = last_of("hs_top", rows)
    assert [p for p, _ in top.points] == [9, 17, 27, 37, 45]
    assert top.confirmed_pos == 50
    neck_at_head = 104.7 + (105.2 - 104.7) * (27 - 17) / (37 - 17)
    neck_at_break = 104.7 + (105.2 - 104.7) * (50 - 17) / (37 - 17)
    assert top.target == pytest.approx(neck_at_break - (120.3 - neck_at_head))
    assert sig["fig_hs_top_down"].sum() == 1 and sig["fig_hs_top_down"].iloc[50]
    bottom, sig_b = last_of("hs_bottom", mirror(rows))
    assert bottom.state == "confirmed" and bottom.direction == 1 and bottom.confirmed_pos == 50
    assert bottom.name_ro == "Cap și umeri inversat"
    assert sig_b["fig_hs_bottom_up"].iloc[50] and not sig_b["fig_hs_top_down"].any()


def test_ascending_triangle_breakout():
    # flat highs at 110.3, rising lows on one line (101.7 -> 104.2 -> 106.7), then a slow breakout
    rows = seq([(0, 100), (8, 110), (8, 102), (8, 110), (8, 104.5), (8, 110), (8, 107), (8, 111)])
    fig, sig = last_of("tri_asc", rows)
    assert fig is not None and fig.state == "confirmed" and fig.direction == 1
    assert fig.confirmed_pos == 54
    assert [p for p, _ in fig.points] == [7, 15, 23, 31, 39, 47]
    # the lines are 9.85 apart at the first pivot (lower line extended back), but price only spanned
    # 110.3 - 101.7: the measured move is the pattern's own height
    assert fig.target == pytest.approx(110.3 + (110.3 - 101.7))
    assert sig["fig_tri_asc_up"].sum() == 1 and sig["fig_tri_asc_up"].iloc[54]
    assert not sig["fig_tri_asc_down"].any()
    descending, sig_d = last_of("tri_desc", mirror(rows))
    assert descending.state == "confirmed" and descending.direction == -1 and descending.confirmed_pos == 54
    assert sig_d["fig_tri_desc_down"].iloc[54]


def test_rectangle_breakout_both_ways():
    rows = seq([(0, 104), (8, 110), (8, 104), (8, 110), (8, 104), (8, 110), (8, 104), (8, 113)])
    fig, sig = last_of("rect", rows)
    assert fig is not None and fig.state == "confirmed" and fig.direction == 1
    assert fig.confirmed_pos == 53
    assert fig.target == pytest.approx(110.3 + 6.6)
    assert sig["fig_rect_up"].sum() == 1 and sig["fig_rect_up"].iloc[53]
    assert not sig["fig_rect_down"].any()
    down, sig_d = last_of("rect", mirror(rows))
    assert down.state == "confirmed" and down.direction == -1 and down.confirmed_pos == 53
    assert sig_d["fig_rect_down"].iloc[53] and not sig_d["fig_rect_up"].any()


def test_rectangle_is_forming_without_direction_before_the_break():
    rows = seq([(0, 104), (8, 110), (8, 104), (8, 110), (8, 104), (8, 110), (8, 104), (3, 106)])
    fig, sig = last_of("rect", rows)
    assert fig is not None and fig.state == "forming"
    assert fig.direction == 0 and fig.target is None and fig.confirmed_pos is None
    assert not sig[["fig_rect_up", "fig_rect_down"]].to_numpy().any()


def test_bull_and_bear_flags():
    # calm drift, a 10-point impulse in 8 bars, an 8-bar flag drifting down, then the breakout
    rows = seq([(0, 100), (15, 103), (8, 113), (8, 110.6), (6, 116)])
    fig, sig = last_of("flag_bull", rows)
    assert fig is not None and fig.state == "confirmed" and fig.direction == 1
    assert fig.confirmed_pos == 31
    assert fig.points[1][0] == 22 and fig.points[1][1] == pytest.approx(113.3)
    assert fig.target == pytest.approx(110.6 + (113.3 - 102.3))
    assert sig["fig_flag_bull_up"].sum() == 1 and sig["fig_flag_bull_up"].iloc[31]
    bear, sig_b = last_of("flag_bear", mirror(rows))
    assert bear.state == "confirmed" and bear.direction == -1 and bear.confirmed_pos == 31
    assert bear.name_ro == "Steag de vânzare"
    assert sig_b["fig_flag_bear_down"].iloc[31]


def test_flag_still_forming_is_visible_without_signal():
    rows = seq([(0, 100), (15, 103), (8, 113), (8, 110.6)])
    fig, sig = last_of("flag_bull", rows)
    assert fig is not None and fig.state == "forming" and fig.direction == 1
    assert not sig["fig_flag_bull_up"].any()


def test_signal_columns_are_fixed():
    assert list(SIGNAL_COLUMNS) == COLUMNS
    assert set(FIGURE_NAMES_RO) == {"double_top", "double_bottom", "tri_asc", "tri_desc", "tri_sym", "rect",
                                    "flag_bull", "flag_bear", "hs_top", "hs_bottom"}
    quiet = frame_from_rows(seq([(0, 100), (40, 101)]))
    for piv in (known_pivots(quiet, k=5), []):
        sig = figure_signals(quiet, ind.atr(quiet, 14), piv)
        assert list(sig.columns) == COLUMNS
        assert (sig.dtypes == bool).all() and sig.index.equals(quiet.index)
        assert not sig.to_numpy().any()
    empty = quiet.iloc[:0]
    assert list(figure_signals(empty, ind.atr(empty, 14), []).columns) == COLUMNS
    assert detect_figures(empty, ind.atr(empty, 14), []) == []


@pytest.mark.parametrize("seed", [5, 21])
def test_detect_figures_uses_only_the_past(seed):
    df = make_ohlcv(420, seed=seed, vol=0.02)
    full = detect_figures(df, ind.atr(df, 14), known_pivots(df, k=5), upto=299)
    cut_df = df.iloc[:300]
    cut = detect_figures(cut_df, ind.atr(cut_df, 14), known_pivots(cut_df, k=5))
    assert full == cut


def test_detected_confirmations_match_signals():
    confirmed = 0
    for seed in range(6):
        df = make_ohlcv(600, seed=seed, vol=0.02)
        atr = ind.atr(df, 14)
        piv = known_pivots(df, k=5)
        sig = figure_signals(df, atr, piv)
        for f in detect_figures(df, atr, piv, lookback=120):
            assert f.state in ("forming", "confirmed", "failed")
            assert f.name_ro == FIGURE_NAMES_RO[f.kind]
            assert all(p <= len(df) - 1 for p, _ in f.points)
            if f.state == "confirmed":
                confirmed += 1
                col = f"fig_{f.kind}_{'up' if f.direction > 0 else 'down'}"
                assert sig[col].iloc[f.confirmed_pos]
    assert confirmed > 0


# --------------------------------------------------------------------------- rectangles: shape rules

def test_rectangle_needs_parallel_sides():
    # flat sides (|slope| < 0.05A), width 2A..8A, touches on their lines: only the parallelism rule rejects them
    wedge = path([(0, 104), (8, 110), (8, 100), (8, 108.4), (8, 101.6), (8, 106.8), (8, 103.2), (3, 104.6)], wick=1.0)
    widening = path([(0, 104), (8, 106), (8, 103.5), (8, 108), (8, 101.5), (8, 110), (8, 99.5), (3, 103)], wick=1.0)
    for rows, too_far in ((wedge, lambda r: r < 0.6), (widening, lambda r: r > 1 / 0.6)):
        df, atr, piv = analyse(rows)
        su, sd, width, ratio = fitted_sides(piv, atr, len(df) - 1)
        assert abs(su) <= 0.05 and abs(sd) <= 0.05 and 2 <= width <= 8 and too_far(ratio)
        assert "rect" not in kinds_ever_visible(rows)
        sig = figure_signals(df, atr, piv)
        assert not sig[["fig_rect_up", "fig_rect_down"]].to_numpy().any()


def test_rectangle_touches_stay_near_their_boundary():
    # flat range 103..111, but the middle high stops 3.0 short of the top: 37% of the width (cap 25%),
    # though still within 1.0A of the fitted line. The same range with a 1.0 shortfall (12%) is a rectangle.
    def rows(short):
        return path([(0, 107), (8, 110), (8, 104), (8, 110 - short), (8, 104), (8, 110), (8, 104), (3, 106)],
                    wick=1.0)
    assert "rect" not in kinds_ever_visible(rows(3.0))
    assert "rect" in kinds_ever_visible(rows(1.0))


# --------------------------------------------------------------------------- boundaries and breakouts

def test_flag_breakout_must_clear_the_whole_channel():
    # the review's noisy flag: bar 35 closed at 111.69, above the least-squares line of the flag highs but
    # under the 111.98 high of bar 33. The channel is now shifted out to the flag's extremes.
    rows = path([(0, 100), (20, 101), (8, 113), (2, 111.5), (2, 112.3), (2, 110.5), (2, 111.2), (2, 109.2),
                 (5, 115), (6, 122)], noise=0.2, seed=2)
    df, atr, piv = analyse(rows, k=5)
    sig = figure_signals(df, atr, piv)
    assert not sig["fig_flag_bull_up"].iloc[35]
    flag = [f for f in detect_figures(df, atr, piv) if f.kind == "flag_bull"][-1]
    assert flag.state == "confirmed" and flag.confirmed_pos == 39 and sig["fig_flag_bull_up"].iloc[39]
    x0, y0, x1, y1 = flag.neckline                            # upper channel line, pole -> breakout bar
    x2, z0, x3, z1 = flag.line2                               # lower channel line
    assert (x0, x1) == (x2, x3) == (27, 39)
    high, low, close = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()

    def top(x):
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0)

    def bottom(x):
        return z0 + (z1 - z0) * (x - x2) / (x3 - x2)

    assert all(bottom(x) - 1e-9 <= low[x] and high[x] <= top(x) + 1e-9 for x in range(28, 39))
    assert close[39] > top(39) and flag.target == pytest.approx(top(39) + (113.39 - 99.79), abs=0.01)


def test_consolidations_and_flags_carry_both_boundaries():
    with_two = {
        "tri_asc": seq([(0, 100), (8, 110), (8, 102), (8, 110), (8, 104.5), (8, 110), (8, 107), (8, 111)]),
        "rect": seq([(0, 104), (8, 110), (8, 104), (8, 110), (8, 104), (8, 110), (8, 104), (8, 113)]),
        "flag_bull": seq([(0, 100), (15, 103), (8, 113), (8, 110.6), (6, 116)]),
    }
    for kind, rows in with_two.items():
        fig, _ = last_of(kind, rows)
        upper, lower = fig.neckline, fig.line2
        assert upper[0] == lower[0] and upper[2] == lower[2] == fig.confirmed_pos
        assert upper[1] > lower[1] and upper[3] > lower[3]
    tri, _ = last_of("tri_asc", with_two["tri_asc"])
    assert tri.neckline == (7, pytest.approx(110.3), 54, pytest.approx(110.3))
    assert tri.line2[1] == pytest.approx(101.7 - 2.5 / 16 * 8) and tri.line2[3] == pytest.approx(106.7 + 2.5 / 16 * 7)
    for kind, rows in (("double_bottom", seq([(0, 120), (20, 100), (10, 110), (10, 100.2), (15, 114)])),
                       ("hs_top", seq([(0, 100), (10, 112), (8, 105), (10, 120), (10, 105.5), (8, 112.3), (10, 98)]))):
        fig, _ = last_of(kind, rows)
        assert fig.neckline is not None and fig.line2 is None


# --------------------------------------------------------------------------- more figures and states

def test_symmetric_triangle_breaks_down():
    rows = path([(0, 104), (8, 112), (9, 98), (8, 109.5), (8, 100.5), (7, 107.5), (6, 102.5), (4, 105.5), (8, 96),
                 (6, 92)])
    fig, sig = last_of("tri_sym", rows, k=5)
    assert fig.state == "confirmed" and fig.direction == -1 and fig.confirmed_pos == 52
    assert fig.target == pytest.approx(88.54, abs=0.005)
    assert sig["fig_tri_sym_down"].sum() == 1 and sig["fig_tri_sym_down"].iloc[52]
    assert not sig["fig_tri_sym_up"].any()


def test_ascending_triangle_can_break_down():
    rows = seq([(0, 100), (8, 110), (8, 102), (8, 110), (8, 104.5), (8, 110), (8, 107), (4, 109), (8, 100)])
    fig, sig = last_of("tri_asc", rows)
    assert fig.state == "confirmed" and fig.direction == -1 and fig.confirmed_pos == 53
    lower_at_break = 106.7 + 2.5 / 16 * (53 - 47)
    assert fig.target == pytest.approx(lower_at_break - (110.3 - 101.7))
    assert sig["fig_tri_asc_down"].sum() == 1 and sig["fig_tri_asc_down"].iloc[53]
    assert not sig["fig_tri_asc_up"].any()


def test_failed_head_and_shoulders_has_no_signal():
    # the right shoulder is in place, then price rallies through the head instead of the neckline
    rows = seq([(0, 100), (10, 112), (8, 105), (10, 120), (10, 105.5), (8, 112.3), (4, 110), (10, 123)])
    fig, sig = last_of("hs_top", rows)
    assert fig is not None and fig.state == "failed"
    assert fig.confirmed_pos is None and fig.target is None
    assert not sig["fig_hs_top_down"].any()


def test_triangle_expires_at_its_apex():
    # highs 110.3 -> 107.3, lows 99.7 -> 102.7: the lines meet at bar 39.3. Price creeps up inside the
    # narrowing triangle, then rallies once the apex has passed: no breakout signal.
    rows = seq([(0, 104), (8, 110), (8, 100), (8, 107), (8, 103)])
    creep = [103.5, 103.9, 104.1, 104.15, 104.2, 104.22, 104.24, 104.25, 104.26, 104.27, 104.28, 104.29, 104.3]
    rows += [(c, c + 0.3, c - 0.3, c) for c in creep + [105, 106, 107, 108, 109]]
    df, atr, piv = analyse(rows)
    for upto in (36, 39):
        assert [f.state for f in detect_figures(df, atr, piv, upto=upto) if f.kind == "tri_sym"] == ["forming"]
    for upto in (40, len(df) - 1):
        assert not [f for f in detect_figures(df, atr, piv, upto=upto) if f.kind.startswith("tri")]
    assert not figure_signals(df, atr, piv).filter(like="fig_tri").to_numpy().any()


def test_flag_expires_after_20_bars_without_breakout():
    rows = seq([(0, 100), (15, 103), (8, 113), (22, 110.8), (5, 116)])     # flag bars 23..44, breakout after
    df, atr, piv = analyse(rows)
    assert [f.state for f in detect_figures(df, atr, piv, upto=38) if f.kind == "flag_bull"] == ["forming"]
    for upto in (44, len(df) - 1):
        assert not [f for f in detect_figures(df, atr, piv, upto=upto) if f.kind == "flag_bull"]
    assert not figure_signals(df, atr, piv)["fig_flag_bull_up"].any()


def test_flag_expires_when_it_gives_back_half_the_impulse():
    rows = seq([(0, 100), (15, 103), (8, 113), (8, 106), (6, 112)])        # impulse 11.0, pull-back 7.6
    df, atr, piv = analyse(rows)
    assert [f.state for f in detect_figures(df, atr, piv, upto=28) if f.kind == "flag_bull"] == ["forming"]
    for upto in (29, len(df) - 1):
        assert not [f for f in detect_figures(df, atr, piv, upto=upto) if f.kind == "flag_bull"]
    assert not figure_signals(df, atr, piv)["fig_flag_bull_up"].any()


# --------------------------------------------------------------------------- no lookahead, lookback

@pytest.mark.parametrize("k", [3, 5])
def test_figure_signals_prefix_property_at_many_cuts(k):
    df = make_ohlcv(600, seed=31, vol=0.025)
    full = figure_signals(df, ind.atr(df, 14), known_pivots(df, k=k))
    assert full.to_numpy().any()
    for cut in (90, 175, 260, 333, 420, 517, 599):
        part_df = df.iloc[:cut]
        part = figure_signals(part_df, ind.atr(part_df, 14), known_pivots(part_df, k=k))
        assert full.iloc[:cut].equals(part), cut


def test_lookback_only_filters_what_is_shown():
    # the review's case: when the scanner itself ran with `lookback`, lookback=200 showed an hs_top confirmed
    # on bar 892 that has no signal behind it
    df = make_ohlcv(900, seed=4, vol=0.02)
    atr = ind.atr(df, 14)
    piv = known_pivots(df, k=5)
    sig = figure_signals(df, atr, piv)
    default = detect_figures(df, atr, piv)
    short, long = detect_figures(df, atr, piv, lookback=60), detect_figures(df, atr, piv, lookback=200)
    assert all(f in default for f in short) and all(f in long for f in default)
    assert all(min(p for p, _ in f.points) >= len(df) - 1 - 60 for f in short)
    confirmed = [f for f in long if f.state == "confirmed"]
    assert len(confirmed) >= 5 and ("hs_top", 892) not in [(f.kind, f.confirmed_pos) for f in confirmed]
    for f in confirmed:
        assert sig[f"fig_{f.kind}_{'up' if f.direction > 0 else 'down'}"].iloc[f.confirmed_pos]


# --------------------------------------------------------------------------- display priority

def hand_made(kind, state, points, end, confirmed=None, direction=1):
    """A Figure whose lines end at bar `end` (its confirmation / failure bar, or now)."""
    return Figure(kind=kind, direction=direction, state=state, points=points,
                  neckline=(points[0][0], 1.0, end, 1.0), line2=None, target=None, confirmed_pos=confirmed,
                  name_ro=FIGURE_NAMES_RO[kind])


def test_display_keeps_only_the_head_and_shoulders_of_the_review_case():
    # inverse H&S, an ascending triangle on four of its pivots and a failed double top: show the H&S only
    rows = path([(0, 110), (12, 95), (8, 102), (10, 88), (10, 102.5), (8, 95.5), (10, 108), (8, 115)])
    df, atr, piv = analyse(rows, k=5)
    figs = detect_figures(df, atr, piv)
    assert sorted((f.kind, f.state) for f in figs) == [("double_top", "failed"), ("hs_bottom", "confirmed"),
                                                       ("tri_asc", "confirmed")]
    assert [f.kind for f in display_figures(figs, now=len(df) - 1)] == ["hs_bottom"]
    assert figure_signals(df, atr, piv)[["fig_hs_bottom_up", "fig_tri_asc_up"]].iloc[54].all()   # signals stay


def test_display_drops_failed_figures_behind_live_ones():
    rect = hand_made("rect", "confirmed", [(25, 2.0), (30, 1.0), (40, 2.0), (45, 1.0)], end=50, confirmed=50)
    failed_inside = hand_made("double_bottom", "failed", [(10, 1.0), (20, 2.0), (30, 1.1)], end=35)
    assert display_figures([failed_inside, rect], now=60) == [rect]
    older = hand_made("rect", "confirmed", [(5, 2.0), (10, 1.0), (15, 2.0), (20, 1.0)], end=22, confirmed=22)
    failed_last = hand_made("double_top", "failed", [(40, 2.0), (50, 1.0), (60, 2.1)], end=70)
    assert display_figures([older, failed_last], now=75) == [failed_last, older]   # alone: kept


def test_display_never_hides_an_active_figure_behind_an_older_one():
    # the review's case, seed 0 at bar 433: a double bottom confirmed on bar 432 sat behind an inverse H&S
    # confirmed on bar 412 (and a forming hs_top)
    df = make_ohlcv(1300, seed=0, vol=0.02)
    atr, piv = ind.atr(df, 14), known_pivots(df, k=5)
    figs = detect_figures(df, atr, piv, upto=433)
    fresh = [f for f in figs if f.kind == "double_bottom" and f.confirmed_pos == 432]
    older = [f for f in figs if f.kind == "hs_bottom" and f.confirmed_pos == 412]
    assert fresh and older
    shown = display_figures(figs, now=433)
    assert fresh[0] in shown and older[0] not in shown


def test_display_ranks_active_then_forming_then_older_confirmed():
    older = hand_made("rect", "confirmed", [(10, 2.0), (20, 1.0), (30, 2.0), (40, 1.0)], end=45, confirmed=45)
    forming = hand_made("double_bottom", "forming", [(38, 1.0), (48, 2.0), (58, 1.1)], end=70)
    assert display_figures([older, forming], now=70) == [forming]       # forming beats an older breakout
    active = hand_made("flag_bull", "confirmed", [(50, 1.0), (55, 2.5), (68, 2.0)], end=69, confirmed=69)
    assert display_figures([older, forming, active], now=70) == [active]  # same direction: takes its place
    assert display_figures([older, forming, active], now=71) == [forming]  # two bars later it is no longer active


def test_display_hides_a_forming_figure_broken_on_its_own_pivots():
    # a range breaks down through the lows of a forming double bottom: they share pivots, so they are one
    # structure, and the breakout is shown rather than the double bottom it is about to fail
    db = hand_made("double_bottom", "forming", [(30, 1.0), (40, 2.0), (50, 1.0)], end=60)
    rect = hand_made("rect", "confirmed", [(20, 2.0), (30, 1.0), (40, 2.0), (50, 1.0)], end=60, confirmed=60,
                     direction=-1)
    assert display_figures([db, rect], now=60) == [rect]


def test_display_active_figures_only_give_way_to_their_own_direction():
    up = hand_made("double_bottom", "confirmed", [(30, 1.0), (40, 2.0), (50, 1.0)], end=59, confirmed=59)
    up_wider = hand_made("rect", "confirmed", [(20, 2.0), (30, 1.0), (40, 2.0), (50, 1.0)], end=60, confirmed=60)
    down = hand_made("flag_bear", "confirmed", [(45, 2.0), (52, 0.5), (58, 1.0)], end=60, confirmed=60,
                     direction=-1)
    shown = display_figures([up, up_wider, down], now=60)
    assert len(shown) == 2 and down in shown and up_wider in shown          # `up` is a same-direction duplicate


def test_display_spans_end_at_the_last_point():
    # a forming figure no longer reaches "now": it does not chain with a later, separate breakout
    forming = hand_made("double_top", "forming", [(10, 2.0), (25, 1.0), (40, 2.1)], end=90, direction=-1)
    later = hand_made("rect", "confirmed", [(50, 2.0), (55, 1.0), (60, 2.0), (65, 1.0)], end=70, confirmed=70)
    assert display_figures([forming, later], now=90) == [later, forming]


def test_display_keeps_the_n_best_most_recent_first():
    forming = hand_made("double_bottom", "forming", [(0, 1.0), (8, 2.0), (15, 1.0)], end=200)
    olds = [hand_made("rect", "confirmed", [(s, 2.0), (s + 5, 1.0), (s + 10, 2.0), (s + 15, 1.0)], end=s + 20,
                      confirmed=s + 20) for s in (30, 60, 90)]
    assert display_figures(olds, now=200) == olds[::-1]
    assert display_figures([forming] + olds, now=200) == [olds[2], olds[1], forming]   # forming makes the cut
    assert display_figures([forming] + olds, n=1, now=200) == [forming]
    assert display_figures(olds, n=0) == [] and display_figures([]) == []


@pytest.mark.parametrize("seed", [0, 5])
def test_display_on_random_series(seed):
    df = make_ohlcv(900, seed=seed, vol=0.02)
    atr, piv = ind.atr(df, 14), known_pivots(df, k=5)
    actives = formings = 0
    for upto in range(300, 900, 9):
        figs = detect_figures(df, atr, piv, upto=upto)
        shown = display_figures(figs, now=upto)
        active = [f for f in figs if f.state == "confirmed" and f.confirmed_pos >= upto - 1]
        shown_active_dirs = {f.direction for f in shown if f in active}
        for f in active:            # hidden only as a duplicate of an active figure of its direction that is shown
            actives += 1
            assert f in shown or f.direction in shown_active_dirs
        if any(f.state == "forming" for f in figs):
            formings += 1           # a forming figure only ever gives way to an active one
            assert any(f.state == "forming" for f in shown) or shown_active_dirs
    assert actives and formings
