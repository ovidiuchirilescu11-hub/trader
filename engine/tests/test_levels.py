import dataclasses
from bisect import bisect_right

import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.levels import (FibSet, ZigPoint, Zone, fib_from_points, fibonacci, nearest, pivot_points,
                                    prior_levels, round_numbers, sr_zones, zigzag)
from trader.analysis.pivots import Pivot, known_pivots


def range_frame(cycles=6):
    """Price oscillating between ~90 (support) and ~110 (resistance)."""
    rows = []
    for _ in range(cycles):
        for p in list(np.linspace(90, 110, 12)) + list(np.linspace(110, 90, 12)):
            rows.append((p, p + 0.5, p - 0.5, p))
    return frame_from_rows(rows)


def test_zones_find_range_bounds():
    df = range_frame()
    atr = ind.atr(df, 14)
    zones = sr_zones(df, atr, known_pivots(df, k=3))
    lows = [z for z in zones if z.low < 92]
    highs = [z for z in zones if z.high > 108]
    assert lows and highs
    assert max(z.touches for z in lows) >= 3
    sup, res = nearest(zones, 100.0)
    assert sup.high <= 100 and sup.low < 92
    assert res.low > 100 and res.high > 108


def test_zones_ignore_unknown_pivots():
    df = range_frame()
    atr = ind.atr(df, 14)
    piv = known_pivots(df, k=3)
    zones_early = sr_zones(df, atr, piv, upto=20)
    assert all(z.last_pos <= 20 - 3 for z in zones_early)


def test_pivot_points_classic_and_camarilla():
    pp = pivot_points(110.0, 90.0, 100.0)
    assert pp["P"] == pytest.approx(100.0)
    assert pp["R1"] == pytest.approx(110.0)
    assert pp["S1"] == pytest.approx(90.0)
    assert pp["CR4"] == pytest.approx(100 + 20 * 1.1 / 2)


def test_fibonacci_up_leg_levels():
    rows = [(p, p + 0.2, p - 0.2, p) for p in np.linspace(100, 160, 40)]
    rows += [(p, p + 0.2, p - 0.2, p) for p in np.linspace(160, 140, 10)]
    df = frame_from_rows(rows)
    atr = ind.atr(df, 14)
    fib = fibonacci(df, atr)
    assert isinstance(fib, FibSet)
    span = fib.end_price - fib.start_price
    assert fib.direction == 1
    assert fib.levels["50"] == pytest.approx(fib.end_price - 0.5 * span)
    assert fib.levels["161.8"] == pytest.approx(fib.end_price + 0.618 * span)


def test_zigzag_points_alternate():
    df = make_ohlcv(400, seed=11, vol=0.02)
    pts = zigzag(df, ind.atr(df, 14), mult=3.0)
    kinds = [p[2] for p in pts]
    assert len(pts) > 4
    assert all(a != b for a, b in zip(kinds, kinds[1:]))
    assert all(p[3] >= p[0] for p in pts)                 # known no earlier than the pivot itself


def test_prior_levels_keys():
    df = make_ohlcv(400)
    pl = prior_levels(df)
    for k in ["pdh", "pdl", "pdc", "pwh", "pwl", "pwc", "pmh", "pml", "pmc", "h52", "l52", "round_above", "round_below"]:
        assert k in pl and np.isfinite(pl[k])
    assert pl["pdc"] == pytest.approx(df["close"].iloc[-2])
    assert pl["round_below"] <= df["close"].iloc[-1] <= pl["round_above"]


# ------------------------------------------------------------------------------------------ helpers

def flat_frame(n=100):
    return frame_from_rows([(100.0, 101.0, 99.0, 100.0)] * n)


def const_atr(df, value=2.0):
    return pd.Series(value, index=df.index)


def closes_frame(closes):
    return frame_from_rows([(c, c + 0.1, c - 0.1, c) for c in closes])


def with_new_future(df, u, seed=123):
    """The same bars up to and including bar u, a different random walk after it."""
    other = make_ohlcv(len(df), seed=seed, base=250.0)
    tail = other.iloc[u + 1:].copy()
    tail.index = df.index[u + 1:]
    return pd.concat([df.iloc[:u + 1], tail])


def grind_pivots(steps=48, move=0.8, start=100.0):
    """Pivot prices that creep upward, three steps up then one down; sorted, neighbours are `move` apart."""
    pivots, price = [], start
    for i in range(steps):
        price += -move if i % 4 == 3 else move
        pivots.append(Pivot(4 * i, 4 * i + 3, round(price, 6), "H" if i % 2 else "L"))
    return pivots


def grind_frame(n=120):
    """Closes creep up: three bars up by 0.2, then one bar down by 0.2; every bar has a range of 1.0 (ATR 1)."""
    rows, close = [], 100.0
    for i in range(n):
        prev, close = close, close + (-0.2 if i % 4 == 3 else 0.2)
        rows.append((prev, close + 0.5, close - 0.5, close))
    return frame_from_rows(rows)


# --------------------------------------------------------------------------------------- sr_zones

def test_zone_clustering_chains_close_prices_and_splits_far_ones():
    df = flat_frame()
    atr = const_atr(df)                                   # merge tolerance 0.5 * 2.0 = 1.0
    piv = [Pivot(10, 15, 100.0, "L"), Pivot(20, 25, 100.9, "L"), Pivot(30, 35, 101.8, "H"),
           Pivot(40, 45, 106.0, "H")]
    zones = sr_zones(df, atr, piv)
    assert len(zones) == 2
    chain, lone = zones
    assert (chain.low, chain.high) == pytest.approx((100.0, 101.8))        # consecutive gaps 0.9 <= 1.0
    assert (chain.touches, chain.last_pos) == (3, 30)
    assert (lone.touches, lone.last_pos) == (1, 40)
    assert isinstance(chain, Zone)


def test_zone_is_padded_to_a_quarter_atr_and_stays_centred():
    df = flat_frame()
    atr = const_atr(df)                                   # minimum width 0.25 * 2.0 = 0.5
    (single,) = sr_zones(df, atr, [Pivot(10, 15, 106.0, "H")])
    assert (single.low, single.high) == pytest.approx((105.75, 106.25))
    assert single.mid == pytest.approx(106.0)
    (pair,) = sr_zones(df, atr, [Pivot(10, 15, 106.0, "H"), Pivot(20, 25, 106.3, "H")])   # 0.3 apart < 0.5
    assert (pair.low, pair.high) == pytest.approx((105.9, 106.4))
    assert pair.mid == pytest.approx(106.15)
    (wide,) = sr_zones(df, atr, [Pivot(10, 15, 106.0, "H"), Pivot(20, 25, 106.8, "H")])   # wide enough: no padding
    assert (wide.low, wide.high) == pytest.approx((106.0, 106.8))


def test_width_cap_stops_a_slow_grind_from_becoming_one_huge_zone():
    df = flat_frame(200)
    atr = const_atr(df)                                   # tolerance 0.5 * 2 = 1.0, width cap 1.0 * 2 = 2.0
    piv = grind_pivots()                                  # 100.8 ... 120.0 in steps of 0.8: gaps within tolerance
    chained = sr_zones(df, atr, piv, max_width_atr=None)  # the old behaviour: one zone for the whole climb
    assert len(chained) == 1 and chained[0].touches == len(piv)
    assert (chained[0].high - chained[0].low) / 2.0 > 8
    zones = sr_zones(df, atr, piv)                        # default cap: 1 ATR
    assert len(zones) > 8
    assert all(z.high - z.low <= 2.0 + 1e-9 for z in zones)
    assert sum(z.touches for z in zones) == len(piv)      # nothing is dropped, only split
    assert [z.low for z in zones] == sorted(z.low for z in zones)


def test_width_cap_on_a_real_slow_grind_frame():
    df = grind_frame()
    atr = ind.atr(df, 14)
    piv = known_pivots(df, k=1)
    one_atr = atr.iloc[-1]
    assert len(piv) > 50
    chained = sr_zones(df, atr, piv, max_width_atr=None)
    assert len(chained) == 1 and chained[0].high - chained[0].low > 8 * one_atr
    zones = sr_zones(df, atr, piv)
    assert len(zones) >= 8
    assert all(z.high - z.low <= 1.0 * one_atr + 1e-9 for z in zones)     # no zone wider than 1 ATR
    assert sum(z.touches for z in zones) == len(piv)


def test_width_cap_is_inclusive_and_measured_from_the_first_price_of_the_cluster():
    df = flat_frame()
    atr = const_atr(df)                                   # tolerance 1.0, cap 2.0
    prices = [100.0, 100.8, 101.6, 102.0, 102.7, 103.5]
    piv = [Pivot(10 + 5 * i, 15 + 5 * i, p, "H") for i, p in enumerate(prices)]

    def spans(zs):
        return [(round(z.low, 6), round(z.high, 6), z.touches) for z in zs]

    # 102.0 is exactly 2.0 above the first price (kept); 102.7 is within tolerance of 102.0 but 2.7 above the first
    assert spans(sr_zones(df, atr, piv)) == [(100.0, 102.0, 4), (102.7, 103.5, 2)]
    # cap 3.0: 102.7 still fits (2.7), 103.5 does not (3.5) although it is within tolerance of 102.7; it is padded
    assert spans(sr_zones(df, atr, piv, max_width_atr=1.5)) == [(100.0, 102.7, 5), (103.25, 103.75, 1)]


def test_width_cap_none_and_a_huge_cap_agree():
    df = flat_frame(200)
    atr = const_atr(df)
    piv = grind_pivots()
    assert sr_zones(df, atr, piv, max_width_atr=None) == sr_zones(df, atr, piv, max_width_atr=1000.0)


def test_sr_zones_rejects_a_tolerance_below_the_minimum_zone_width():
    df = flat_frame()
    atr = const_atr(df)
    piv = [Pivot(10, 15, 100.0, "L")]
    with pytest.raises(ValueError, match="tol_atr"):
        sr_zones(df, atr, piv, tol_atr=0.2)               # padded neighbours could overlap
    assert len(sr_zones(df, atr, piv, tol_atr=0.25)) == 1


def test_neighbouring_zones_overlap_by_at_most_half_the_minimum_width():
    # Padding a narrow zone, or the width cap splitting a dense run, can make neighbours touch; with the
    # default parameters they never overlap by more than half of the 0.25 ATR minimum width.
    for seed in range(12):
        df = make_ohlcv(500, seed=seed, vol=0.015)
        atr = ind.atr(df, 14)
        zones = sr_zones(df, atr, known_pivots(df, k=3))
        assert len(zones) > 5
        for lower, upper in zip(zones, zones[1:]):
            assert upper.low >= lower.high - 0.125 * atr.iloc[-1] - 1e-9


def test_sr_zones_window_and_knowledge_boundaries():
    df = flat_frame(120)
    atr = const_atr(df)
    piv = [Pivot(5, 10, 90.0, "L"), Pivot(60, 65, 95.0, "L"), Pivot(100, 105, 120.0, "H")]

    def mids(**kw):
        return [round(z.mid, 6) for z in sr_zones(df, atr, piv, **kw)]

    assert mids(upto=104, lookback=100) == [90.0, 95.0]               # the pivot of bar 100 is known only at 105
    assert mids(upto=105, lookback=100) == [90.0, 95.0, 120.0]        # known exactly at upto; pos 5 == upto-lookback
    assert mids(upto=106, lookback=100) == [95.0, 120.0]              # pos 5 is now older than the lookback
    assert mids() == [90.0, 95.0, 120.0]                              # default: last bar, lookback 250
    assert mids(lookback=60) == [95.0, 120.0]
    assert sr_zones(df, atr, piv) == sr_zones(df, atr, piv, upto=len(df) - 1)


def test_sr_zones_tolerance_uses_atr_at_upto():
    df = flat_frame(100)
    atr = pd.Series([2.0] * 70 + [10.0] * 30, index=df.index)
    piv = [Pivot(10, 15, 100.0, "L"), Pivot(20, 25, 103.0, "H")]
    assert len(sr_zones(df, atr, piv, upto=60)) == 2                  # tolerance 0.5 * 2 = 1 < 3
    assert len(sr_zones(df, atr, piv, upto=99)) == 1                  # tolerance 0.5 * 10 = 5 >= 3


def test_sr_zones_empty_cases():
    df = flat_frame(50)
    atr = const_atr(df)
    assert sr_zones(df, atr, []) == []
    assert sr_zones(df, atr, [Pivot(10, 15, 100.0, "L")], upto=14) == []      # not known yet
    assert sr_zones(df, atr, [Pivot(10, 15, 100.0, "L")], upto=-1) == []
    nan_atr = pd.Series(np.nan, index=df.index)
    assert sr_zones(df, nan_atr, [Pivot(10, 15, 100.0, "L")]) == []           # no volatility, no tolerance


def test_sr_zones_sorted_by_low_on_random_walk():
    df = make_ohlcv(400, seed=2, vol=0.02)
    zones = sr_zones(df, ind.atr(df, 14), known_pivots(df, k=5))
    assert len(zones) >= 3
    assert [z.low for z in zones] == sorted(z.low for z in zones)
    assert all(z.low <= z.high and z.touches >= 1 for z in zones)
    assert sum(z.touches for z in zones) == len([p for p in known_pivots(df, k=5) if p.pos >= len(df) - 1 - 250])


@pytest.mark.parametrize("u", [80, 200, 333])
def test_sr_zones_ignore_future_bars(u):
    df = make_ohlcv(400, seed=5, vol=0.02)
    df2 = with_new_future(df, u)
    z1 = sr_zones(df, ind.atr(df, 14), known_pivots(df, k=5), upto=u)
    z2 = sr_zones(df2, ind.atr(df2, 14), known_pivots(df2, k=5), upto=u)
    assert z1 and z1 == z2


# ----------------------------------------------------------------------------------------- nearest

def zone(low, high):
    return Zone(low, high, touches=2, last_pos=10)


def test_zone_is_immutable_and_hashable():
    z = Zone(1.0, 2.0, 3, 4)
    with pytest.raises(dataclasses.FrozenInstanceError):
        z.low = 0.0
    assert z.mid == 1.5
    assert {z: "x"}[Zone(1.0, 2.0, 3, 4)] == "x"                      # equal zones hash alike


def test_nearest_support_below_and_resistance_above():
    zones = [zone(80, 82), zone(90, 92), zone(108, 110), zone(120, 122)]
    assert nearest(zones, 100.0) == (zones[1], zones[2])              # the closest ones, not the first or last
    assert nearest(list(reversed(zones)), 100.0) == (zones[1], zones[2])
    assert nearest(zones, 70.0) == (None, zones[0])
    assert nearest(zones, 130.0) == (zones[3], None)
    assert nearest([], 100.0) == (None, None)


def test_nearest_zone_containing_price_follows_the_midpoint_rule():
    zones = [zone(90, 92), zone(99, 103), zone(108, 110)]             # middle zone: mid = 101
    assert nearest(zones, 100.0) == (zones[0], zones[1])              # price below mid: the zone is resistance
    assert nearest(zones, 101.0) == (zones[1], zones[2])              # price at mid: support
    assert nearest(zones, 102.5) == (zones[1], zones[2])              # above mid: support
    assert nearest(zones, 99.0) == (zones[0], zones[1])               # on the zone's low edge, below mid
    assert nearest(zones, 103.0) == (zones[1], zones[2])              # on the high edge: high <= price
    assert nearest(zones, 92.0) == (zones[0], zones[1])               # on the high edge of the lower zone


def test_nearest_overlapping_zones_pick_the_nearest_of_each_side():
    zones = [zone(95, 101), zone(99, 105)]                            # both contain 100; mids 98 and 102
    sup, res = nearest(zones, 100.0)
    assert sup == zones[0] and res == zones[1]


# ----------------------------------------------------------------------------------------- zigzag

GOLDEN_CLOSES = [100, 104, 108, 112, 116, 120, 117, 113, 109, 105, 108, 112, 116, 120, 124, 125, 121, 117, 118]


def test_zigzag_golden_sequence_with_constant_threshold():
    df = closes_frame(GOLDEN_CLOSES)
    atr = const_atr(df)                                               # threshold 3 * 2 = 6
    expected = [(0, 100.0, "L", 2), (5, 120.0, "H", 7), (9, 105.0, "L", 11), (15, 125.0, "H", 17)]
    assert zigzag(df, atr, mult=3.0) == expected
    assert zigzag(df, atr, mult=3.0, upto=10) == expected[:2]
    assert zigzag(df, atr, mult=3.0, upto=11) == expected[:3]
    assert zigzag(df, atr, mult=3.0, upto=1) == []
    assert zigzag(df, atr, mult=3.0, upto=10_000) == expected          # clamped to the last bar
    assert zigzag(df, atr, mult=3.0, upto=-1) == []
    assert zigzag(df, atr, mult=1.0)[0] == (0, 100.0, "L", 1)         # smaller threshold confirms sooner


def test_zigzag_rejects_non_positive_multiplier():
    df = closes_frame(GOLDEN_CLOSES)
    with pytest.raises(ValueError):
        zigzag(df, const_atr(df), mult=0.0)


def test_zigzag_points_are_named_tuples_that_still_compare_as_plain_tuples():
    df = closes_frame(GOLDEN_CLOSES)
    pts = zigzag(df, const_atr(df), mult=3.0)
    first = pts[0]
    assert isinstance(first, ZigPoint) and isinstance(first, tuple)
    assert ZigPoint._fields == ("pos", "price", "kind", "known_pos")
    assert (first.pos, first.price, first.kind, first.known_pos) == (0, 100.0, "L", 2)
    assert first == (0, 100.0, "L", 2)
    pos, price, kind, known = first                                   # unpacks and indexes like the old tuples
    assert (pos, price, kind, known) == (first[0], first[1], first[2], first[3])
    assert all(type(p.pos) is int and type(p.price) is float and type(p.known_pos) is int for p in pts)


def test_a_misaligned_atr_is_rejected_everywhere():
    df = closes_frame(GOLDEN_CLOSES)
    atr = const_atr(df)
    too_short = atr.iloc[:-1]
    too_long = pd.concat([atr, atr.iloc[:1]])
    piv = [Pivot(5, 8, 100.0, "L")]
    for bad in (too_short, too_long):
        with pytest.raises(ValueError, match="aligned"):
            zigzag(df, bad)
        with pytest.raises(ValueError, match="aligned"):
            fibonacci(df, bad)
        with pytest.raises(ValueError, match="aligned"):
            sr_zones(df, bad, piv)
        with pytest.raises(ValueError, match="aligned"):
            sr_zones(df, bad, piv, upto=-1)                           # checked before the early exits
    assert zigzag(df, atr.to_numpy()) == zigzag(df, atr)              # a plain array of the right length is fine


def test_zigzag_skips_nan_atr_bars_but_still_tracks_extremes():
    df = closes_frame(GOLDEN_CLOSES)
    atr = const_atr(df)
    atr.iloc[:7] = np.nan                                             # no confirmation possible before bar 7
    # At bar 7 both the bar-0 low and the bar-5 high are confirmable: the older swing (the low) comes first.
    assert zigzag(df, atr, mult=3.0) == [(0, 100.0, "L", 7), (5, 120.0, "H", 8),
                                         (9, 105.0, "L", 11), (15, 125.0, "H", 17)]


def test_zigzag_zero_atr_gives_no_points():
    df = closes_frame([100.0] * 30)
    assert zigzag(df, pd.Series(0.0, index=df.index)) == []


def test_zigzag_uses_the_threshold_of_the_confirming_bar():
    # The bounce 100 -> 106 happens while the ATR collapses (4 -> 1): the high of bar 1 is confirmed at bar 4
    # (thr 3). The next swing is seeded with the lowest close since that high (bar 3), not with bar 4's close,
    # so the low of bar 3 is confirmed one bar later.
    df = closes_frame([100, 110, 104, 100, 106, 108])
    atr = pd.Series([2.0, 2.0, 4.0, 4.0, 1.0, 1.0], index=df.index)
    assert zigzag(df, atr, mult=3.0) == [(0, 100.0, "L", 1), (1, 110.0, "H", 4), (3, 100.0, "L", 5)]


@pytest.mark.parametrize("u", [60, 150, 233, 399])
def test_zigzag_upto_is_a_prefix_and_ignores_the_future(u):
    df = make_ohlcv(400, seed=11, vol=0.02)
    atr = ind.atr(df, 14)
    full = zigzag(df, atr)
    cut = zigzag(df, atr, upto=u)
    assert cut == [p for p in full if p[3] <= u]
    assert all(p[3] <= u for p in cut)
    assert zigzag(df.iloc[:u + 1], atr.iloc[:u + 1]) == cut                       # truncating the data changes nothing
    df2 = with_new_future(df, u)                                                    # a different future changes nothing
    again = zigzag(df2, ind.atr(df2, 14))
    assert [p for p in again if p[3] <= u] == cut


def test_zigzag_points_are_closes_and_every_leg_clears_the_threshold():
    df = make_ohlcv(600, seed=7, vol=0.02)
    atr = ind.atr(df, 14)
    pts = zigzag(df, atr, mult=3.0)
    assert len(pts) > 6
    close = df["close"].to_numpy()
    assert [p[0] for p in pts] == sorted(set(p[0] for p in pts))                   # strictly increasing positions
    assert [p[3] for p in pts] == sorted(set(p[3] for p in pts))                   # one confirmation per bar
    for pos, price, kind, known in pts:
        assert price == close[pos] and kind in ("H", "L") and pos < known
    for a, b in zip(pts, pts[1:]):                                                  # leg a -> b
        assert abs(b[1] - a[1]) >= 3.0 * atr.iloc[a[3]] - 1e-9                      # >= threshold at a's confirmation


# --------------------------------------------------------------------------------------- fibonacci

def test_fibonacci_down_leg_levels():
    rows = [(p, p + 0.2, p - 0.2, p) for p in np.linspace(160, 100, 40)]
    rows += [(p, p + 0.2, p - 0.2, p) for p in np.linspace(100, 120, 10)]
    df = frame_from_rows(rows)
    fib = fibonacci(df, ind.atr(df, 14))
    assert isinstance(fib, FibSet)
    assert fib.direction == -1
    assert (fib.start_pos, fib.end_pos) == (0, 39)
    assert (fib.start_price, fib.end_price) == pytest.approx((160.0, 100.0))
    span = fib.end_price - fib.start_price                                          # negative
    assert fib.levels["50"] == pytest.approx(fib.end_price - 0.5 * span)            # 130
    assert fib.levels["61.8"] == pytest.approx(fib.end_price - 0.618 * span)
    assert fib.levels["127.2"] == pytest.approx(fib.end_price + 0.272 * span)
    assert fib.levels["161.8"] == pytest.approx(fib.end_price + 0.618 * span)
    assert list(fib.levels) == ["23.6", "38.2", "50", "61.8", "78.6", "127.2", "161.8"]
    ordered = [fib.levels[k] for k in ("161.8", "127.2")] + [fib.end_price] + \
              [fib.levels[k] for k in ("23.6", "38.2", "50", "61.8", "78.6")] + [fib.start_price]
    assert ordered == sorted(ordered)                                  # extensions below, retracements above


def test_fibonacci_up_leg_geometry():
    rows = [(p, p + 0.2, p - 0.2, p) for p in np.linspace(100, 160, 40)]
    rows += [(p, p + 0.2, p - 0.2, p) for p in np.linspace(160, 140, 10)]
    df = frame_from_rows(rows)
    fib = fibonacci(df, ind.atr(df, 14))
    assert (fib.start_pos, fib.end_pos) == (0, 39)
    assert (fib.start_price, fib.end_price) == pytest.approx((100.0, 160.0))
    assert fib.levels["23.6"] == pytest.approx(160 - 0.236 * 60)
    assert fib.levels["78.6"] == pytest.approx(160 - 0.786 * 60)
    assert fib.levels["127.2"] == pytest.approx(160 + 0.272 * 60)
    ordered = [fib.start_price] + [fib.levels[k] for k in ("78.6", "61.8", "50", "38.2", "23.6")] + \
              [fib.end_price] + [fib.levels[k] for k in ("127.2", "161.8")]
    assert ordered == sorted(ordered)


def test_fibonacci_needs_two_confirmed_points():
    rows = [(p, p + 0.2, p - 0.2, p) for p in np.linspace(100, 160, 40)]
    df = frame_from_rows(rows)
    atr = ind.atr(df, 14)
    assert fibonacci(df, atr, upto=0) is None                                       # nothing confirmed yet
    assert len(zigzag(df, atr)) == 1 and fibonacci(df, atr) is None                 # one point is not a leg
    flat = frame_from_rows([(100.0, 100.5, 99.5, 100.0)] * 60)
    assert fibonacci(flat, ind.atr(flat, 14)) is None


@pytest.mark.parametrize("u", [120, 260, 399])
def test_fibonacci_is_the_last_known_leg_and_ignores_the_future(u):
    df = make_ohlcv(400, seed=11, vol=0.02)
    atr = ind.atr(df, 14)
    fib = fibonacci(df, atr, upto=u)
    pts = zigzag(df, atr, upto=u)
    assert fib is not None
    (p0, px0, k0, _), (p1, px1, k1, _) = pts[-2], pts[-1]
    assert (fib.start_pos, fib.start_price, fib.end_pos, fib.end_price) == (p0, px0, p1, px1)
    assert fib.direction == (1 if (k0, k1) == ("L", "H") else -1)
    assert fibonacci(df.iloc[:u + 1], atr.iloc[:u + 1]) == fib
    df2 = with_new_future(df, u)
    assert fibonacci(df2, ind.atr(df2, 14), upto=u) == fib


def test_fib_from_points_uses_the_last_two_points_of_any_tuple_sequence():
    pts = [(0, 100.0, "L", 1), (5, 120.0, "H", 8), (9, 105.0, "L", 11)]
    assert fib_from_points([]) is None and fib_from_points(pts[:1]) is None
    up = fib_from_points(pts[:2])
    assert isinstance(up, FibSet)
    assert (up.start_pos, up.start_price, up.end_pos, up.end_price, up.direction) == (0, 100.0, 5, 120.0, 1)
    assert up.levels["50"] == pytest.approx(110.0) and up.levels["161.8"] == pytest.approx(120.0 + 0.618 * 20)
    down = fib_from_points(pts)                                       # only the last two points count
    assert (down.start_pos, down.start_price, down.end_pos, down.end_price, down.direction) == (5, 120.0, 9, 105.0, -1)
    assert down.levels["50"] == pytest.approx(112.5)                  # end - span * 0.5 with span = -15
    assert down.levels["127.2"] == pytest.approx(105.0 - 0.272 * 15)
    assert fib_from_points([ZigPoint(*p) for p in pts]) == down       # ZigPoint and plain tuples are interchangeable


def test_fib_from_points_per_bar_path_equals_fibonacci_at_every_bar():
    # The signals layer runs the ZigZag once and slices its points per bar, instead of calling fibonacci() per bar.
    df = make_ohlcv(300, seed=11, vol=0.02)
    atr = ind.atr(df, 14)
    pts = zigzag(df, atr)
    known = [p.known_pos for p in pts]
    per_bar = [fib_from_points(pts[:bisect_right(known, t)]) for t in range(len(df))]
    assert per_bar == [fibonacci(df, atr, upto=t) for t in range(len(df))]
    legs = {(f.start_pos, f.end_pos) for f in per_bar if f is not None}
    assert per_bar[0] is None and per_bar[-1] is not None             # both regimes are exercised
    assert len(legs) > 5                                              # and the leg really changes over time


# ---------------------------------------------------------------------------------- pivot points

def test_pivot_points_full_set():
    h, l, c = 120.0, 100.0, 105.0
    pp = pivot_points(h, l, c)
    assert set(pp) == {"P", "R1", "R2", "R3", "S1", "S2", "S3",
                       "CR1", "CR2", "CR3", "CR4", "CS1", "CS2", "CS3", "CS4"}
    p = (h + l + c) / 3
    assert pp["P"] == pytest.approx(p)
    assert pp["R1"] == pytest.approx(2 * p - l) and pp["S1"] == pytest.approx(2 * p - h)
    assert pp["R2"] == pytest.approx(p + (h - l)) and pp["S2"] == pytest.approx(p - (h - l))
    assert pp["R3"] == pytest.approx(h + 2 * (p - l)) and pp["S3"] == pytest.approx(l - 2 * (h - p))
    for i, div in enumerate([12, 6, 4, 2], start=1):
        assert pp[f"CR{i}"] == pytest.approx(c + (h - l) * 1.1 / div)
        assert pp[f"CS{i}"] == pytest.approx(c - (h - l) * 1.1 / div)
    assert all(isinstance(v, float) for v in pp.values())


# ----------------------------------------------------------------------------------- prior_levels

def week_start(ts):
    return (ts - pd.Timedelta(days=ts.weekday())).normalize()


@pytest.mark.parametrize("cut", [47, 63, 64, 80, 119])
def test_prior_week_and_month_are_the_previous_calendar_periods(cut):
    df = make_ohlcv(120, seed=4).iloc[:cut + 1]
    last = df.index[-1]
    this_week = week_start(last)
    prev_week = df[(df.index >= this_week - pd.Timedelta(days=7)) & (df.index < this_week)]
    prev_month = df[df.index.to_period("M") == last.to_period("M") - 1]
    pl = prior_levels(df)
    assert (pl["pwh"], pl["pwl"], pl["pwc"]) == pytest.approx(
        (prev_week["high"].max(), prev_week["low"].min(), prev_week["close"].iloc[-1]))
    assert (pl["pmh"], pl["pml"], pl["pmc"]) == pytest.approx(
        (prev_month["high"].max(), prev_month["low"].min(), prev_month["close"].iloc[-1]))
    assert (pl["pdh"], pl["pdl"], pl["pdc"]) == pytest.approx(
        (df["high"].iloc[-2], df["low"].iloc[-2], df["close"].iloc[-2]))


def test_prior_week_skips_calendar_weeks_without_bars():
    # the week of 9 January has no bars
    idx = pd.bdate_range("2023-01-02", periods=5).append(pd.bdate_range("2023-01-16", periods=3))
    highs = [11, 15, 12, 13, 14, 20, 21, 22]
    lows = [h - 3 for h in highs]
    closes = [h - 1 for h in highs]
    df = pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes, "volume": 1.0}, index=idx)
    pl = prior_levels(df)
    assert (pl["pwh"], pl["pwl"], pl["pwc"]) == (15, 8, 13)                       # the week of 2 Jan: highs 11..14, 15
    assert (pl["pdh"], pl["pdl"], pl["pdc"]) == (21, 18, 20)
    assert np.isnan(pl["pmh"]) and np.isnan(pl["pml"]) and np.isnan(pl["pmc"])    # everything is in January


def january_and_march_frame():
    idx = pd.bdate_range("2023-01-02", periods=5).append(pd.bdate_range("2023-03-06", periods=4))   # no bar in February
    highs = [11, 15, 12, 13, 14, 20, 21, 22, 23]
    lows = [h - 3 for h in highs]
    closes = [h - 1 for h in highs]
    return pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes, "volume": 1.0}, index=idx)


def test_prior_month_skips_calendar_months_without_bars():
    pl = prior_levels(january_and_march_frame())                                   # last bar: Thursday 9 March
    assert (pl["pmh"], pl["pml"], pl["pmc"]) == (15, 8, 13)                       # January: February has no bars
    assert (pl["pwh"], pl["pwl"], pl["pwc"]) == (15, 8, 13)                       # and so does every week in between
    nxt = prior_levels(january_and_march_frame(), as_of="next")
    assert (nxt["pmh"], nxt["pml"], nxt["pmc"]) == (23, 17, 22)        # March so far: the month of the last bar


def test_prior_levels_needs_a_datetime_index_and_a_known_view():
    plain = pd.DataFrame({"open": [1.0, 2.0], "high": [1.5, 2.5], "low": [0.5, 1.5], "close": [1.0, 2.0],
                          "volume": 1.0})
    with pytest.raises(TypeError, match="DatetimeIndex"):
        prior_levels(plain)
    with pytest.raises(TypeError, match="DatetimeIndex"):
        prior_levels(plain.iloc[:0], as_of="next")                                 # an empty frame is no exception
    with pytest.raises(ValueError, match="as_of"):
        prior_levels(make_ohlcv(30), as_of="tomorrow")


# --------------------------------------------------------------------------- the next-session view

def test_the_default_view_is_last():
    df = make_ohlcv(80, seed=2)
    assert prior_levels(df) == prior_levels(df, as_of="last")
    assert prior_levels(df, as_of="next") != prior_levels(df)


@pytest.mark.parametrize("cut", [47, 63, 64, 80, 119])
def test_next_session_view_counts_the_last_bar_as_history(cut):
    df = make_ohlcv(120, seed=4).iloc[:cut + 1]
    last = df.index[-1]
    this_week = df[df.index >= week_start(last)]                                   # Monday .. the last bar
    this_month = df[df.index.to_period("M") == last.to_period("M")]
    year = df[df.index >= last - pd.Timedelta(days=365)]                           # the last bar included
    pl = prior_levels(df, as_of="next")
    assert (pl["pdh"], pl["pdl"], pl["pdc"]) == pytest.approx(
        (df["high"].iloc[-1], df["low"].iloc[-1], df["close"].iloc[-1]))
    assert (pl["pwh"], pl["pwl"], pl["pwc"]) == pytest.approx(
        (this_week["high"].max(), this_week["low"].min(), this_week["close"].iloc[-1]))
    assert (pl["pmh"], pl["pml"], pl["pmc"]) == pytest.approx(
        (this_month["high"].max(), this_month["low"].min(), this_month["close"].iloc[-1]))
    assert (pl["h52"], pl["l52"]) == pytest.approx((year["high"].max(), year["low"].min()))
    last_view = prior_levels(df)
    assert (pl["round_below"], pl["round_above"]) == (last_view["round_below"], last_view["round_above"])


def test_next_session_view_is_what_the_next_bar_sees_when_it_opens_a_new_week_and_month():
    index = pd.bdate_range(end="2023-03-31", periods=121)       # ends on a Friday that closes a week and a month
    full = make_ohlcv(122, seed=6, start=str(index[0].date()))                     # one more bar: Monday 3 April
    assert full.index[-2] == pd.Timestamp("2023-03-31") and full.index[-1] == pd.Timestamp("2023-04-03")
    planned = prior_levels(full.iloc[:-1], as_of="next")
    seen = prior_levels(full, as_of="last")
    for key in ("pdh", "pdl", "pdc", "pwh", "pwl", "pwc", "pmh", "pml", "pmc"):
        assert planned[key] == pytest.approx(seen[key]), key


def test_next_session_52_week_range_includes_the_last_bar():
    df = make_ohlcv(400, seed=9)
    spiked = df.copy()
    spiked.loc[df.index[-1], "high"] = 1e6
    spiked.loc[df.index[-1], "low"] = 1e-6
    nxt = prior_levels(spiked, as_of="next")
    assert (nxt["h52"], nxt["l52"]) == (1e6, 1e-6)
    last_view = prior_levels(spiked)
    assert last_view["h52"] < 1e6 and last_view["l52"] > 1e-6                     # the bar being judged never counts


def test_next_session_view_on_a_single_bar():
    pl = prior_levels(frame_from_rows([(100.0, 101.0, 99.0, 100.5)]), as_of="next")
    assert all(np.isfinite(v) for v in pl.values())
    for prefix in ("pd", "pw", "pm"):
        assert (pl[prefix + "h"], pl[prefix + "l"], pl[prefix + "c"]) == (101.0, 99.0, 100.5)
    assert (pl["h52"], pl["l52"]) == (101.0, 99.0)


def seven_day_frame(n=500, seed=3):
    """A market that trades every calendar day (crypto): one bar per day, so a year is 365 bars."""
    idx = pd.date_range("2022-01-01", periods=n, freq="D")
    close = 100 + np.cumsum(np.random.default_rng(seed).normal(0, 1, n))
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1.0}, index=idx)


def test_52_week_window_is_the_365_calendar_days_before_the_last_bar():
    df = make_ohlcv(400, seed=9)
    last = df.index[-1]
    first_in = int(df.index.searchsorted(last - pd.Timedelta(days=365)))          # first bar of the window
    assert 100 < first_in < 200                                        # ~261 business days of 400 are inside
    window = df.iloc[first_in:-1]                                      # the last bar itself is not part of it
    pl = prior_levels(df)
    assert pl["h52"] == pytest.approx(window["high"].max())
    assert pl["l52"] == pytest.approx(window["low"].min())
    spike = df.copy()
    spike.loc[last, "high"] = 1e6                                      # today's bar is not part of its own range
    spike.loc[last, "low"] = 1e-6
    assert prior_levels(spike)["h52"] == pytest.approx(pl["h52"])
    assert prior_levels(spike)["l52"] == pytest.approx(pl["l52"])
    before = df.copy()
    before.loc[df.index[first_in - 1], "high"] = 1e6                   # the bar just before the window: ignored
    assert prior_levels(before)["h52"] == pytest.approx(pl["h52"])
    first = df.copy()
    first.loc[df.index[first_in], "high"] = 1e6                        # the first bar of the window: counted
    assert prior_levels(first)["h52"] == pytest.approx(1e6)


def test_52_week_window_covers_a_whole_year_for_seven_day_markets():
    df = seven_day_frame()
    last = df.index[-1]
    pl = prior_levels(df)
    window = df[(df.index >= last - pd.Timedelta(days=365)) & (df.index < last)]
    assert len(window) == 365                                                      # not 252 bars
    assert (pl["h52"], pl["l52"]) == pytest.approx((window["high"].max(), window["low"].min()))
    for days_back, counted in ((365, True), (366, False), (300, True)):            # 300 days back is outside 252 bars
        spiked = df.copy()
        spiked.loc[last - pd.Timedelta(days=days_back), "high"] = 1e6
        assert (prior_levels(spiked)["h52"] == 1e6) is counted, days_back


def test_prior_levels_on_a_frame_shorter_than_a_year_uses_what_exists():
    df = make_ohlcv(30, seed=1)
    pl = prior_levels(df)
    assert pl["h52"] == pytest.approx(df["high"].iloc[:-1].max())
    assert pl["l52"] == pytest.approx(df["low"].iloc[:-1].min())
    assert all(np.isfinite(v) for v in pl.values())
    short = make_ohlcv(8, seed=1)                                                  # 3-12 Jan 2022 -> no previous month
    pl = prior_levels(short)
    assert pl["h52"] == pytest.approx(short["high"].iloc[:-1].max())
    assert np.isfinite(pl["pwh"]) and np.isnan(pl["pmh"])


def test_prior_levels_tiny_frames_keep_every_key():
    keys = {"pdh", "pdl", "pdc", "pwh", "pwl", "pwc", "pmh", "pml", "pmc", "h52", "l52", "round_above", "round_below"}
    one = prior_levels(frame_from_rows([(100.0, 101.0, 99.0, 100.0)]))
    assert set(one) == keys
    assert all(np.isnan(one[k]) for k in keys - {"round_above", "round_below"})
    # a leading 1 gets step 10, and the close sits on a round number
    assert (one["round_below"], one["round_above"]) == pytest.approx((100.0, 110.0))
    empty = prior_levels(frame_from_rows([(100.0, 101.0, 99.0, 100.0)]).iloc[:0])
    assert set(empty) == keys and all(np.isnan(v) for v in empty.values())


def round_levels(price, round_step=None):
    pl = prior_levels(frame_from_rows([(price, price * 1.001, price * 0.999, price)] * 3), round_step=round_step)
    return pl["round_below"], pl["round_above"]


@pytest.mark.parametrize("price, below, above", [
    (101.0, 100.0, 110.0),        # a leading 1 gets the finer step 10**2 / 10 = 10
    (138.4, 130.0, 140.0),
    (19.99, 19.0, 20.0),          # step 10**1 / 10 = 1
    (12345.0, 12000.0, 13000.0),  # step 10**4 / 10 = 1000
    (1500.0, 1500.0, 1600.0),     # on a round number: it is the lower bound
    (1.2e-5, 1.2e-5, 1.3e-5),     # step 10**-5 / 10 = 1e-6
    (99.0, 95.0, 100.0),          # any other leading digit: step 10**n / 2 (here 10**1 / 2 = 5)
    (7.3, 7.0, 7.5),
    (0.42, 0.40, 0.45),
    (2.0, 2.0, 2.5),
    (2500.0, 2500.0, 3000.0),
    (0.3, 0.3, 0.35),             # 0.3 / 0.05 is 5.999999999999999 in floats: no spurious step down
    (0.35, 0.35, 0.40),           # 0.35 / 0.05 is 7.000000000000001
    (1.1, 1.1, 1.2),             # 1.1 / 0.1 is 11.000000000000002
    (0.7, 0.7, 0.75),
])
def test_round_numbers_around_the_last_close(price, below, above):
    got_below, got_above = round_levels(price)
    assert got_below == pytest.approx(below, rel=1e-9)
    assert got_above == pytest.approx(above, rel=1e-9)
    assert got_below <= price <= got_above                            # exactly, even on a round number


def test_round_numbers_bracket_the_price_with_the_documented_step_at_any_magnitude():
    def expected_step(price):                                         # via the decimal text, independent of log10
        mantissa, exponent = f"{price:.12e}".split("e")
        return 10.0 ** int(exponent) / (10 if mantissa[0] == "1" else 2)

    rng = np.random.default_rng(0)
    for price in 10 ** rng.uniform(-8, 8, 500):
        price = float(price)
        below, above = round_levels(price)
        step = expected_step(price)
        assert 0 < below <= price <= above
        assert above - below == pytest.approx(step, rel=1e-6)
        assert abs(below / step - round(below / step)) < 1e-6 or below == price   # a multiple of the step


# ------------------------------------------------------------------------- the round_step override

def test_round_step_gives_the_forex_big_figures():
    eurusd = prior_levels(frame_from_rows([(1.0840, 1.0870, 1.0830, 1.0850)] * 3), round_step=0.01)
    assert (eurusd["round_below"], eurusd["round_above"]) == pytest.approx((1.08, 1.09))
    usdjpy = prior_levels(frame_from_rows([(156.30, 156.90, 155.90, 156.37)] * 3), round_step=1.0)
    assert (usdjpy["round_below"], usdjpy["round_above"]) == pytest.approx((156.0, 157.0))
    assert round_levels(1.0850, round_step=0.01) == pytest.approx((1.08, 1.09))
    assert round_levels(156.37, round_step=1.0) == pytest.approx((156.0, 157.0))


def test_without_round_step_the_automatic_step_is_unchanged():
    assert round_levels(1.0850) == pytest.approx((1.0, 1.1))                  # a leading 1: step 0.1
    assert round_levels(156.37) == pytest.approx((150.0, 160.0))              # step 10
    assert round_levels(138.4) == pytest.approx((130.0, 140.0))
    assert round_levels(99.0, round_step=None) == pytest.approx((95.0, 100.0))
    df = make_ohlcv(80, seed=2)
    assert prior_levels(df) == prior_levels(df, round_step=None)
    for price in (101.0, 12345.0, 0.3, 1.2e-5, 7.3):
        assert round_numbers(price) == round_numbers(price, None) == round_levels(price)


def test_round_step_only_changes_the_round_numbers_and_in_both_views():
    df = make_ohlcv(120, seed=4)
    for view in ("last", "next"):
        plain, stepped = prior_levels(df, as_of=view), prior_levels(df, as_of=view, round_step=0.5)
        assert {k: v for k, v in plain.items() if not k.startswith("round")} == \
               {k: v for k, v in stepped.items() if not k.startswith("round")}
        close = df["close"].iloc[-1]
        assert stepped["round_below"] <= close <= stepped["round_above"]
        assert stepped["round_above"] - stepped["round_below"] == pytest.approx(0.5)


@pytest.mark.parametrize("price, step, below, above", [
    (1.0850, 0.01, 1.08, 1.09),
    (1.0800, 0.01, 1.08, 1.09),         # on a big figure: 1.08 / 0.01 is 108.00000000000001 in floats
    (156.37, 1.0, 156.0, 157.0),
    (156.0, 1.0, 156.0, 157.0),
    (1.0850, 0.005, 1.085, 1.09),       # a half-figure step: 1.085 is on it
    (0.3, 0.05, 0.3, 0.35),             # 0.3 / 0.05 is 5.999999999999999: no spurious step down
    (0.35, 0.05, 0.35, 0.40),           # 0.35 / 0.05 is 7.000000000000001
    (0.0042, 0.0001, 0.0042, 0.0043),
    (67432.0, 1000.0, 67000.0, 68000.0),
    (138.4, 100.0, 100.0, 200.0),       # a step far coarser than the price's own scale is fine
    (0.004, 0.01, 0.0, 0.01),           # below the first multiple of the step: the lower bound is 0
])
def test_round_numbers_with_an_explicit_step(price, step, below, above):
    got_below, got_above = round_numbers(price, step)
    assert got_below == pytest.approx(below, rel=1e-9)
    assert got_above == pytest.approx(above, rel=1e-9)
    assert got_below <= price <= got_above                                 # exactly, even on a round number
    assert round_levels(price, round_step=step) == (got_below, got_above)   # prior_levels forwards it unchanged


def test_round_numbers_with_an_explicit_step_bracket_the_price_at_any_scale():
    rng = np.random.default_rng(1)
    for price in 10 ** rng.uniform(-4, 5, 400):
        price = float(price)
        step = float(rng.choice([1e-4, 1e-3, 0.01, 0.05, 0.5, 1.0, 10.0, 1000.0]))
        below, above = round_numbers(price, step)
        assert 0 <= below <= price <= above                                          # 0 when price < step
        assert above - below == pytest.approx(step, rel=1e-6)
        assert abs(below / step - round(below / step)) < 1e-6 or below == price      # a multiple of the step


@pytest.mark.parametrize("bad", [0.0, -0.01, float("nan"), float("inf")])
def test_round_step_must_be_a_positive_number(bad):
    with pytest.raises(ValueError, match="round_step"):
        round_numbers(1.085, bad)
    with pytest.raises(ValueError, match="round_step"):
        prior_levels(make_ohlcv(30), round_step=bad)
    with pytest.raises(ValueError, match="round_step"):
        prior_levels(make_ohlcv(30).iloc[:0], round_step=bad)       # checked even with nothing to compute


@pytest.mark.parametrize("bad", [0.0, -5.0, float("nan"), float("inf")])
def test_round_numbers_needs_a_positive_finite_price(bad):
    with pytest.raises(ValueError, match="price"):
        round_numbers(bad)
    with pytest.raises(ValueError, match="price"):
        round_numbers(bad, 0.01)
