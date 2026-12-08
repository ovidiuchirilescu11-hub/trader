import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv, trend_rows
from trader.analysis.candles import PATTERNS, _RULES, _Bars, _shift, detect_all

DOWN = trend_rows(12, 120.0, -1.0, wick=0.3)        # ends at 108
UP = trend_rows(12, 100.0, 1.0, wick=0.3)            # ends at 112


def last(df, pid):
    return bool(detect_all(df)[f"cdl_{pid}"].iloc[-1])


def test_registry_has_all_patterns_with_romanian_names():
    assert len(PATTERNS) >= 60
    for p in PATTERNS.values():
        assert p.direction in (-1, 0, 1)
        assert p.bars in (1, 2, 3, 5)
        assert p.name_ro and p.name_ro[0].isupper()


def test_hammer_after_downtrend():
    p = DOWN[-1][3]
    rows = DOWN + [(p - 0.2, p + 0.05, p - 2.5, p)]               # tiny body at top, long lower wick
    assert last(frame_from_rows(rows), "hammer")
    assert not last(frame_from_rows(rows), "hanging_man")


def test_same_shape_after_uptrend_is_hanging_man():
    p = UP[-1][3]
    rows = UP + [(p - 0.2, p + 0.05, p - 2.5, p)]
    df = frame_from_rows(rows)
    assert last(df, "hanging_man")
    assert not last(df, "hammer")


def test_shooting_star_after_uptrend():
    p = UP[-1][3]
    rows = UP + [(p + 0.2, p + 2.6, p - 0.05, p)]
    assert last(frame_from_rows(rows), "shooting_star")


def test_bullish_engulfing():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.2, p - 1.1, p - 1.0), (p - 1.2, p + 0.6, p - 1.3, p + 0.5)]
    df = frame_from_rows(rows)
    assert last(df, "engulfing_bull")
    assert not last(df, "engulfing_bear")


def test_bearish_engulfing():
    p = UP[-1][3]
    rows = UP + [(p, p + 1.1, p - 0.2, p + 1.0), (p + 1.2, p + 1.3, p - 0.6, p - 0.5)]
    assert last(frame_from_rows(rows), "engulfing_bear")


def test_morning_star():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.1, p - 2.1, p - 2.0),                 # long bear
                   (p - 2.3, p - 2.0, p - 2.8, p - 2.5),           # small body gapped down
                   (p - 2.2, p - 0.2, p - 2.3, p - 0.4)]           # bull closes above the midpoint
    assert last(frame_from_rows(rows), "morning_star")


def test_three_white_soldiers():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 1.1, p - 0.1, p + 1.0),
                   (p + 0.5, p + 2.1, p + 0.4, p + 2.0),
                   (p + 1.5, p + 3.1, p + 1.4, p + 3.0)]
    assert last(frame_from_rows(rows), "three_white_soldiers")


def test_doji_detected_regardless_of_trend():
    p = UP[-1][3]
    rows = UP + [(p, p + 1.0, p - 1.0, p + 0.01)]
    assert last(frame_from_rows(rows), "doji")


def test_marubozu():
    p = UP[-1][3]
    rows = UP + [(p, p + 2.0, p, p + 2.0)]
    assert last(frame_from_rows(rows), "marubozu_bull")


def test_random_candle_is_not_engulfing():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.4, p - 0.4, p - 0.2), (p - 0.1, p + 0.3, p - 0.3, p + 0.1)]
    assert not last(frame_from_rows(rows), "engulfing_bull")


def test_output_shape_and_no_lookahead():
    df = make_ohlcv(300, seed=7)
    full = detect_all(df)
    cut = detect_all(df.iloc[:200])
    assert set(full.columns) == {f"cdl_{k}" for k in PATTERNS}
    assert full.index.equals(df.index)
    pd.testing.assert_series_equal(full.iloc[199], cut.iloc[199], check_names=False)


# --- additional tests -------------------------------------------------------------------------
# DOWN / UP candles all have body 1.0 and range 1.6, so avgB = 1.0 and avgR = 1.6 at the first bar after them.

def test_harami_bull_after_downtrend():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.1, p - 2.1, p - 2.0),                 # long bear
                   (p - 1.5, p - 0.8, p - 1.6, p - 1.0)]           # small bull body inside the long body
    df = frame_from_rows(rows)
    assert last(df, "harami_bull")
    assert not last(df, "harami_bear")


def test_piercing_after_downtrend():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.1, p - 2.1, p - 2.0),                 # long bear
                   (p - 2.5, p - 0.4, p - 2.6, p - 0.5)]           # opens below its close, closes past the midpoint
    df = frame_from_rows(rows)
    assert last(df, "piercing")
    assert not last(df, "dark_cloud")


def test_dark_cloud_after_uptrend():
    p = UP[-1][3]
    rows = UP + [(p, p + 2.1, p - 0.1, p + 2.0),                   # long bull
                 (p + 2.5, p + 2.6, p + 0.4, p + 0.5)]             # opens above its close, closes below the midpoint
    df = frame_from_rows(rows)
    assert last(df, "dark_cloud")
    assert not last(df, "piercing")


def test_evening_star_after_uptrend():
    p = UP[-1][3]
    rows = UP + [(p, p + 2.1, p - 0.1, p + 2.0),                   # long bull
                 (p + 2.3, p + 2.9, p + 2.2, p + 2.6),             # small body gapped up
                 (p + 2.4, p + 2.5, p + 0.2, p + 0.4)]             # bear closes below the midpoint
    df = frame_from_rows(rows)
    assert last(df, "evening_star")
    assert not last(df, "morning_star")
    assert not last(df, "evening_doji_star")                       # the star has a real body


def test_three_black_crows_after_uptrend():
    p = UP[-1][3]
    rows = UP + [(p + 1.0, p + 1.1, p - 0.6, p - 0.5),             # each crow opens inside the previous body,
                 (p + 0.5, p + 0.6, p - 1.1, p - 1.0),             # closes lower and has almost no lower wick
                 (p - 0.2, p - 0.1, p - 1.8, p - 1.7)]
    df = frame_from_rows(rows)
    assert last(df, "three_black_crows")
    assert not last(df, "three_white_soldiers")


def test_tweezer_bottom_after_downtrend():
    p = DOWN[-1][3]
    rows = DOWN + [(p, p + 0.2, p - 1.2, p - 1.0),                 # bear that closes near its low
                   (p - 1.0, p - 0.1, p - 1.18, p - 0.2)]          # bull with (almost) the same low
    df = frame_from_rows(rows)
    assert last(df, "tweezer_bottom")
    assert not last(df, "tweezer_top")


def test_reversal_shapes_in_the_wrong_trend_are_not_reported():
    p = UP[-1][3]                                                  # a bullish-reversal shape after a rise
    tweezer = UP + [(p, p + 0.2, p - 1.2, p - 1.0), (p - 1.0, p - 0.1, p - 1.18, p - 0.2)]
    assert not last(frame_from_rows(tweezer), "tweezer_bottom")
    harami = UP + [(p, p + 0.1, p - 2.1, p - 2.0), (p - 1.5, p - 0.8, p - 1.6, p - 1.0)]
    assert not last(frame_from_rows(harami), "harami_bull")
    q = DOWN[-1][3]                                                # a bearish-reversal shape after a fall
    cloud = DOWN + [(q, q + 2.1, q - 0.1, q + 2.0), (q + 2.5, q + 2.6, q + 0.4, q + 0.5)]
    assert not last(frame_from_rows(cloud), "dark_cloud")


def test_no_lookahead_on_every_row():
    df = make_ohlcv(400, seed=11, vol=0.03)
    full = detect_all(df)
    cut = detect_all(df.iloc[:250])
    pd.testing.assert_frame_equal(full.iloc[:250], cut)


def test_short_and_empty_frames_do_not_raise():
    for n in (0, 1, 3, 6):
        out = detect_all(make_ohlcv(max(n, 1), seed=1).iloc[:n])
        assert len(out) == n
        assert set(out.columns) == {f"cdl_{k}" for k in PATTERNS}
        assert all(dt == bool for dt in out.dtypes)


# --- one textbook example per pattern -----------------------------------------------------------

def after(trend, *offsets):
    """The trend followed by candles given as (open, high, low, close) offsets from the trend's last close."""
    p = trend[-1][3]
    return frame_from_rows(trend + [(p + o, p + h, p + l, p + c) for o, h, l, c in offsets])


CASES = {
    # single candle
    "doji": (UP, [(0, 1.0, -1.0, 0.01)]),
    "doji_dragonfly": (DOWN, [(0, 0.02, -2.0, 0.01)]),
    "doji_gravestone": (UP, [(0, 2.0, -0.02, -0.01)]),
    "doji_long_legged": (UP, [(0, 1.5, -1.5, 0.01)]),
    "hammer": (DOWN, [(-0.2, 0.05, -2.5, 0)]),
    "hanging_man": (UP, [(-0.2, 0.05, -2.5, 0)]),
    "inverted_hammer": (DOWN, [(0, 2.6, -0.05, 0.2)]),
    "shooting_star": (UP, [(0.2, 2.6, -0.05, 0)]),
    "marubozu_bull": (UP, [(0, 2.0, 0, 2.0)]),
    "marubozu_bear": (UP, [(0, 0, -2.0, -2.0)]),
    "spinning_top": (UP, [(-0.15, 1.0, -1.0, 0.15)]),
    "belt_hold_bull": (DOWN, [(0, 1.8, 0, 1.5)]),
    "belt_hold_bear": (UP, [(0, 0, -1.8, -1.5)]),
    "high_wave": (UP, [(-0.15, 1.5, -1.5, 0.15)]),
    # two candles
    "engulfing_bull": (DOWN, [(0, 0.2, -1.1, -1.0), (-1.2, 0.6, -1.3, 0.5)]),
    "engulfing_bear": (UP, [(0, 1.1, -0.2, 1.0), (1.2, 1.3, -0.6, -0.5)]),
    "harami_bull": (DOWN, [(0, 0.1, -2.1, -2.0), (-1.5, -0.8, -1.6, -1.0)]),
    "harami_bear": (UP, [(0, 2.1, -0.1, 2.0), (1.5, 1.6, 0.8, 1.0)]),
    "harami_cross_bull": (DOWN, [(0, 0.1, -2.1, -2.0), (-1.0, -0.5, -1.5, -0.99)]),
    "harami_cross_bear": (UP, [(0, 2.1, -0.1, 2.0), (1.0, 1.5, 0.5, 1.01)]),
    "piercing": (DOWN, [(0, 0.1, -2.1, -2.0), (-2.5, -0.4, -2.6, -0.5)]),
    "dark_cloud": (UP, [(0, 2.1, -0.1, 2.0), (2.5, 2.6, 0.4, 0.5)]),
    "tweezer_bottom": (DOWN, [(0, 0.2, -1.2, -1.0), (-1.0, -0.1, -1.18, -0.2)]),
    "tweezer_top": (UP, [(0, 1.2, -0.2, 1.0), (1.0, 1.18, 0.1, 0.2)]),
    "kicker_bull": (DOWN, [(0, 0.1, -2.1, -2.0), (1.0, 3.1, 0.9, 3.0)]),
    "kicker_bear": (UP, [(0, 2.1, -0.1, 2.0), (-1.0, -0.9, -3.1, -3.0)]),
    "matching_low": (DOWN, [(0, 0.1, -2.1, -2.0), (-1.0, -0.9, -2.3, -2.01)]),
    "counterattack_bull": (DOWN, [(0, 0.1, -2.1, -2.0), (-4.0, -1.9, -4.1, -1.98)]),
    "counterattack_bear": (UP, [(0, 2.1, -0.1, 2.0), (4.0, 4.1, 1.9, 1.98)]),
    "on_neck": (DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -1.9, -3.1, -2.1)]),
    "in_neck": (DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -1.9, -3.1, -1.95)]),
    "thrusting": (DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -1.4, -3.1, -1.5)]),
    "homing_pigeon": (DOWN, [(0, 0.1, -2.1, -2.0), (-0.8, -0.7, -1.3, -1.2)]),
    "separating_lines_bull": (UP, [(0, 0.1, -1.5, -1.4), (0.01, 2.0, 0, 1.9)]),
    "separating_lines_bear": (DOWN, [(0, 1.5, -0.1, 1.4), (-0.01, 0, -1.9, -1.9)]),
    # three candles
    "morning_star": (DOWN, [(0, 0.1, -2.1, -2.0), (-2.3, -2.0, -2.8, -2.5), (-2.2, -0.2, -2.3, -0.4)]),
    "evening_star": (UP, [(0, 2.1, -0.1, 2.0), (2.3, 2.9, 2.2, 2.6), (2.4, 2.5, 0.2, 0.4)]),
    "morning_doji_star": (DOWN, [(0, 0.1, -2.1, -2.0), (-2.3, -2.0, -2.8, -2.29), (-2.2, -0.2, -2.3, -0.4)]),
    "evening_doji_star": (UP, [(0, 2.1, -0.1, 2.0), (2.3, 2.8, 2.0, 2.31), (2.4, 2.5, 0.2, 0.4)]),
    "abandoned_baby_bull": (DOWN, [(0, 0.1, -2.1, -2.0), (-2.6, -2.4, -2.9, -2.59), (-2.3, -1.0, -2.35, -1.1)]),
    "abandoned_baby_bear": (UP, [(0, 2.1, -0.1, 2.0), (2.6, 2.9, 2.4, 2.61), (2.3, 2.35, 1.05, 1.1)]),
    "three_white_soldiers": (DOWN, [(0, 1.1, -0.1, 1.0), (0.5, 2.1, 0.4, 2.0), (1.5, 3.1, 1.4, 3.0)]),
    "three_black_crows": (UP, [(1.0, 1.1, -0.6, -0.5), (0.5, 0.6, -1.1, -1.0), (-0.2, -0.1, -1.8, -1.7)]),
    "three_inside_up": (DOWN, [(0, 0.1, -2.1, -2.0), (-1.5, -0.8, -1.6, -1.0), (-0.9, 0.6, -1.0, 0.5)]),
    "three_inside_down": (UP, [(0, 2.1, -0.1, 2.0), (1.5, 1.6, 0.8, 1.0), (0.9, 1.0, -0.6, -0.5)]),
    "three_outside_up": (DOWN, [(0, 0.2, -1.1, -1.0), (-1.2, 0.6, -1.3, 0.5), (0.6, 1.8, 0.5, 1.7)]),
    "three_outside_down": (UP, [(0, 1.1, -0.2, 1.0), (1.2, 1.3, -0.6, -0.5), (-0.6, -0.5, -1.9, -1.7)]),
    "three_stars_south": (DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0), (-1.5, -1.5, -2.2, -2.2)]),
    "tasuki_gap_up": (UP, [(0, 1.1, -0.1, 1.0), (1.5, 2.6, 1.4, 2.5), (2.3, 2.4, 1.2, 1.25)]),
    "tasuki_gap_down": (DOWN, [(0, 0.1, -1.1, -1.0), (-1.5, -1.4, -2.6, -2.5), (-2.3, -1.2, -2.4, -1.25)]),
    "stick_sandwich": (DOWN, [(0, 0.1, -1.1, -1.0), (-0.8, 0.5, -0.9, 0.4), (0.3, 0.4, -1.05, -1.01)]),
    "advance_block": (UP, [(0, 1.55, -0.05, 1.5), (1.0, 2.4, 0.9, 2.1), (1.8, 3.2, 1.7, 2.4)]),
    "deliberation": (UP, [(0, 1.6, -0.1, 1.5), (1.4, 3.1, 1.3, 3.0), (3.0, 3.6, 2.9, 3.4)]),
    "unique_three_river": (DOWN, [(0, 0.1, -2.1, -2.0), (-0.5, -0.4, -3.0, -1.5), (-2.2, -1.8, -2.3, -1.9)]),
    "identical_three_crows": (UP, [(1.0, 1.1, -0.6, -0.5), (-0.5, -0.4, -2.1, -2.0), (-2.0, -1.9, -3.6, -3.5)]),
    "tri_star_bull": (DOWN, [(-1.0, -0.4, -1.6, -0.99), (-2.5, -2.0, -3.0, -2.49), (-1.0, -0.4, -1.6, -0.99)]),
    "tri_star_bear": (UP, [(1.0, 1.6, 0.4, 1.01), (2.5, 3.0, 2.0, 2.51), (1.0, 1.6, 0.4, 1.01)]),
    # five candles
    "rising_three": (UP, [(0, 3.1, -0.1, 3.0), (2.6, 2.7, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (1.5, 3.8, 1.4, 3.6)]),
    "falling_three": (DOWN, [(0, 0.1, -3.1, -3.0), (-2.6, -2.1, -2.7, -2.2), (-2.2, -1.7, -2.3, -1.8),
                             (-1.8, -1.3, -1.9, -1.4), (-1.5, -1.4, -3.8, -3.6)]),
    "mat_hold": (UP, [(0, 3.1, -0.1, 3.0), (3.4, 3.7, 3.0, 3.1), (3.1, 3.2, 2.6, 2.7), (2.7, 2.8, 2.3, 2.4),
                      (2.5, 4.3, 2.4, 4.2)]),
    "ladder_bottom": (DOWN, [(0, 0.1, -1.1, -1.0), (-0.4, -0.3, -1.7, -1.6), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -0.9, -2.5, -2.4), (-1.5, -0.2, -1.6, -0.3)]),
}


def test_every_pattern_has_a_textbook_case():
    assert set(CASES) == set(PATTERNS)


@pytest.mark.parametrize("pid", sorted(CASES))
def test_pattern_fires_on_its_textbook_case(pid):
    trend, offsets = CASES[pid]
    assert last(after(trend, *offsets), pid)


def test_no_lookahead_on_pattern_rich_data():
    rows = []
    for trend, offsets in CASES.values():                          # every textbook case, back to back
        p = trend[-1][3]
        rows += trend + [(p + o, p + h, p + l, p + c) for o, h, l, c in offsets]
    df = frame_from_rows(rows)
    full = detect_all(df)
    assert full.to_numpy().sum() > 200                              # the check below is not vacuous
    for cut in range(13, len(df), 37):
        pd.testing.assert_frame_equal(full.iloc[:cut], detect_all(df.iloc[:cut]))


def test_names_use_comma_below_diacritics():
    text = set("".join(p.name_ro for p in PATTERNS.values()))
    cedilla = {chr(0x15E), chr(0x15F), chr(0x162), chr(0x163)}          # S, s, T, t with cedilla: wrong
    used = {chr(0x219), chr(0x21B), chr(0x103), chr(0xEE), chr(0xE2)}   # s, t with comma below, a, i, a with marks
    assert not text & cedilla
    assert used <= text


# --- hardening: the pinned table, the primitives, flat bars, the trend context, near misses --------------------

EXPECTED = {   # id: (direction, bars, name_ro), copied row by row from the plan's table
    "doji": (0, 1, "Doji"),
    "doji_dragonfly": (1, 1, "Doji libelulă"),
    "doji_gravestone": (-1, 1, "Doji piatră funerară"),
    "doji_long_legged": (0, 1, "Doji cu picioare lungi"),
    "hammer": (1, 1, "Ciocan"),
    "hanging_man": (-1, 1, "Spânzuratul"),
    "inverted_hammer": (1, 1, "Ciocan inversat"),
    "shooting_star": (-1, 1, "Stea căzătoare"),
    "marubozu_bull": (1, 1, "Marubozu de cumpărare"),
    "marubozu_bear": (-1, 1, "Marubozu de vânzare"),
    "spinning_top": (0, 1, "Titirez"),
    "belt_hold_bull": (1, 1, "Belt hold de cumpărare"),
    "belt_hold_bear": (-1, 1, "Belt hold de vânzare"),
    "high_wave": (0, 1, "Val înalt"),
    "engulfing_bull": (1, 2, "Engulfing de cumpărare"),
    "engulfing_bear": (-1, 2, "Engulfing de vânzare"),
    "harami_bull": (1, 2, "Harami de cumpărare"),
    "harami_bear": (-1, 2, "Harami de vânzare"),
    "harami_cross_bull": (1, 2, "Harami cross de cumpărare"),
    "harami_cross_bear": (-1, 2, "Harami cross de vânzare"),
    "piercing": (1, 2, "Linia de penetrare"),
    "dark_cloud": (-1, 2, "Nor întunecat"),
    "tweezer_bottom": (1, 2, "Pensetă la bază"),
    "tweezer_top": (-1, 2, "Pensetă la vârf"),
    "kicker_bull": (1, 2, "Kicker de cumpărare"),
    "kicker_bear": (-1, 2, "Kicker de vânzare"),
    "matching_low": (1, 2, "Minime egale"),
    "counterattack_bull": (1, 2, "Contraatac de cumpărare"),
    "counterattack_bear": (-1, 2, "Contraatac de vânzare"),
    "on_neck": (-1, 2, "On-neck"),
    "in_neck": (-1, 2, "In-neck"),
    "thrusting": (-1, 2, "Thrusting"),
    "homing_pigeon": (1, 2, "Porumbelul călător"),
    "separating_lines_bull": (1, 2, "Linii separate de cumpărare"),
    "separating_lines_bear": (-1, 2, "Linii separate de vânzare"),
    "morning_star": (1, 3, "Steaua dimineții"),
    "evening_star": (-1, 3, "Steaua serii"),
    "morning_doji_star": (1, 3, "Steaua doji a dimineții"),
    "evening_doji_star": (-1, 3, "Steaua doji a serii"),
    "abandoned_baby_bull": (1, 3, "Copilul abandonat (cumpărare)"),
    "abandoned_baby_bear": (-1, 3, "Copilul abandonat (vânzare)"),
    "three_white_soldiers": (1, 3, "Trei soldați albi"),
    "three_black_crows": (-1, 3, "Trei ciori negre"),
    "three_inside_up": (1, 3, "Trei în interior, în sus"),
    "three_inside_down": (-1, 3, "Trei în interior, în jos"),
    "three_outside_up": (1, 3, "Trei în exterior, în sus"),
    "three_outside_down": (-1, 3, "Trei în exterior, în jos"),
    "three_stars_south": (1, 3, "Trei stele în sud"),
    "tasuki_gap_up": (1, 3, "Tasuki gap ascendent"),
    "tasuki_gap_down": (-1, 3, "Tasuki gap descendent"),
    "stick_sandwich": (1, 3, "Sandviș"),
    "advance_block": (-1, 3, "Bloc de avans"),
    "deliberation": (-1, 3, "Deliberare"),
    "unique_three_river": (1, 3, "Trei râuri unic"),
    "identical_three_crows": (-1, 3, "Trei ciori identice"),
    "tri_star_bull": (1, 3, "Tri-star de cumpărare"),
    "tri_star_bear": (-1, 3, "Tri-star de vânzare"),
    "rising_three": (1, 5, "Trei metode ascendente"),
    "falling_three": (-1, 5, "Trei metode descendente"),
    "mat_hold": (1, 5, "Mat hold"),
    "ladder_bottom": (1, 5, "Scara de jos"),
}


def test_registry_matches_the_table_exactly():
    assert {p.id: (p.direction, p.bars, p.name_ro) for p in PATTERNS.values()} == EXPECTED
    assert all(key == p.id for key, p in PATTERNS.items())


def spec_bars(df):
    """The spec's bar definitions as plain pandas, written independently of candles.py. A bar without range
    (H == L, even with the open a float away from the close) says nothing: `doji` and both directions need a
    range, and `notdoji` (B > 0.1*avgR, False on NaN too) is False for it anyway."""
    o, h, lo, c = df["open"], df["high"], df["low"], df["close"]
    body, rng = (c - o).abs(), h - lo
    avg_body = body.rolling(10).mean().shift(1)                      # mean of the 10 PREVIOUS bars
    avg_rng = rng.rolling(10).mean().shift(1)
    ema10 = c.ewm(span=10, adjust=False).mean()
    both = pd.concat([o, c], axis=1)
    return {
        "O": o, "H": h, "L": lo, "C": c, "B": body, "R": rng,
        "US": h - both.max(axis=1), "LS": both.min(axis=1) - lo,
        "bull": (c > o) & (rng > 0), "bear": (c < o) & (rng > 0),
        "avgB": avg_body, "avgR": avg_rng,
        "long": body >= avg_body, "short": body <= 0.6 * avg_body,
        "doji": (body <= 0.1 * avg_rng) & (rng > 0), "notdoji": body > 0.1 * avg_rng,
        "down": (c < ema10) & (c < c.shift(5)), "up": (c > ema10) & (c > c.shift(5)),
    }


FLAT_BARS = (60, 61, 200, 301)           # O=H=L=C
NEAR_FLAT_BARS = (120, 121, 350)         # H=L=C, the open one float below the close, then above, then below
NEAR_DOJIS = (90, 150, 250, 400)         # close a hair away from the open


def random_frame_with_degenerate_bars():
    df = make_ohlcv(500, seed=3, vol=0.03)
    for i in FLAT_BARS:
        df.iloc[i, :4] = df["close"].iloc[i]
    for k, i in enumerate(NEAR_FLAT_BARS):
        close = df["close"].iloc[i]
        df.iloc[i, :4] = [np.nextafter(close, np.inf if k % 2 else -np.inf), close, close, close]
    for i in NEAR_DOJIS:
        df.iloc[i, df.columns.get_loc("close")] = df["open"].iloc[i] + 1e-4
    return df


def test_primitives_match_the_spec_definitions():
    df = random_frame_with_degenerate_bars()
    bars, spec = _Bars(df), spec_bars(df)
    for name, expected in spec.items():
        np.testing.assert_array_equal(getattr(bars, name), expected.to_numpy(), err_msg=name)
        for k in range(1, 6):                                        # x1 ... x5: the value k bars earlier
            delayed = expected.shift(k, fill_value=False) if expected.dtype == bool else expected.shift(k)
            np.testing.assert_array_equal(getattr(bars, f"{name}{k}"), delayed.to_numpy(), err_msg=f"{name}{k}")
    for name in ("bull", "bear", "long", "short", "doji", "notdoji", "down", "up"):
        assert spec[name].any() and not spec[name].all(), name       # both outcomes occur: the check can fail
    assert not spec["doji"].iloc[list(FLAT_BARS)].any() and not spec["notdoji"].iloc[list(FLAT_BARS)].any()
    near_flat = list(NEAR_FLAT_BARS)
    assert (df["open"] != df["close"]).iloc[near_flat].all()         # the open really is a float away ...
    assert not any(spec[name].iloc[near_flat].any() for name in ("bull", "bear", "doji", "notdoji"))   # ... no matter
    assert spec["doji"].iloc[list(NEAR_DOJIS)].all()
    assert spec["avgB"].iloc[:10].isna().all() and spec["avgB"].iloc[10:].notna().all()


def test_tiny_and_eq_are_exact_at_their_limits():
    df = make_ohlcv(120, seed=5)
    bars = _Bars(df)
    avg_rng = (df["high"] - df["low"]).rolling(10).mean().shift(1).to_numpy()
    live = ~np.isnan(avg_rng)
    zero = np.zeros(len(df))
    tiny_limit, eq_limit = 0.1 * avg_rng, 0.05 * avg_rng
    just_above = lambda x: np.nextafter(x, np.inf)                   # the next float above x
    assert live.sum() == len(df) - 10
    assert bars.tiny(tiny_limit)[live].all()                         # x == 0.1*avgR is tiny ...
    assert not bars.tiny(just_above(tiny_limit))[live].any()         # ... the next float up is not
    assert bars.eq(eq_limit, zero)[live].all() and bars.eq(zero, eq_limit)[live].all()   # |a-b| == 0.05*avgR
    assert not bars.eq(just_above(eq_limit), zero)[live].any()
    assert not bars.eq(zero, just_above(eq_limit))[live].any()
    assert not bars.tiny(tiny_limit)[~live].any() and not bars.eq(eq_limit, zero)[~live].any()   # no average


def test_shift_delays_without_looking_ahead():
    x = np.array([1.0, 2.0, 3.0, 4.0])
    np.testing.assert_array_equal(_shift(x, 0), x)
    np.testing.assert_array_equal(_shift(x, 2), [np.nan, np.nan, 1.0, 2.0])
    np.testing.assert_array_equal(_shift(x, 9), [np.nan] * 4)        # longer than the data
    flags = _shift(np.array([True, True, False]), 1)
    assert flags.dtype == bool and flags.tolist() == [False, True, True]
    assert _shift(np.array([], dtype=float), 3).size == 0


def test_long_short_and_doji_flags_at_their_exact_limits():
    standard = [(0.0, 1.5, -0.5, 1.0)] * 10                          # ten bars with body 1.0 and range 2.0

    def flags_of_next_bar(o, h, lo, c):
        bars = _Bars(frame_from_rows(standard + [(o, h, lo, c)]))
        return {name: bool(getattr(bars, name)[-1]) for name in ("bull", "bear", "long", "short", "doji", "notdoji")}

    assert flags_of_next_bar(0.0, 1.0, -1.0, 1.0)["long"]             # body == avgB
    assert not flags_of_next_bar(0.0, 1.0, -1.0, np.nextafter(1.0, 0.0))["long"]
    assert flags_of_next_bar(0.0, 1.0, -1.0, 0.6)["short"]            # body == 0.6 * avgB
    assert not flags_of_next_bar(0.0, 1.0, -1.0, np.nextafter(0.6, 1.0))["short"]
    at_limit = flags_of_next_bar(0.0, 1.0, -1.0, 0.2)                 # body == 0.1 * avgR
    assert at_limit["doji"] and not at_limit["notdoji"]
    past_limit = flags_of_next_bar(0.0, 1.0, -1.0, np.nextafter(0.2, 1.0))
    assert not past_limit["doji"] and past_limit["notdoji"]
    level = flags_of_next_bar(0.5, 1.0, -1.0, 0.5)                    # close == open: neither bull nor bear
    assert not level["bull"] and not level["bear"]


# --- bars without range (H == L) say nothing: no doji, no direction, no pattern ---------------------------------
FLAT = (0, 0, 0, 0)                                                  # O=H=L=C

# (pattern, trend, candles with a flat bar, the same candles with a little range on that bar)
FLAT_BAR_CASES = [
    ("doji", UP, [FLAT], [(0, 0.5, -0.5, 0)]),
    ("doji_dragonfly", DOWN, [FLAT], [(0, 0, -0.5, 0)]),
    ("doji_gravestone", UP, [FLAT], [(0, 0.5, 0, 0)]),
    ("harami_cross_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-1.0, -1.0, -1.0, -1.0)],
     [(0, 0.1, -2.1, -2.0), (-1.0, -0.9, -1.1, -1.0)]),
    ("harami_cross_bear", UP, [(0, 2.1, -0.1, 2.0), (1.0, 1.0, 1.0, 1.0)],
     [(0, 2.1, -0.1, 2.0), (1.0, 1.1, 0.9, 1.0)]),
    ("morning_doji_star", DOWN, [(0, 0.1, -2.1, -2.0), (-2.3, -2.3, -2.3, -2.3), (-2.2, -0.2, -2.3, -0.4)],
     [(0, 0.1, -2.1, -2.0), (-2.3, -2.2, -2.4, -2.3), (-2.2, -0.2, -2.3, -0.4)]),
    ("evening_doji_star", UP, [(0, 2.1, -0.1, 2.0), (2.3, 2.3, 2.3, 2.3), (2.4, 2.5, 0.2, 0.4)],
     [(0, 2.1, -0.1, 2.0), (2.3, 2.4, 2.2, 2.3), (2.4, 2.5, 0.2, 0.4)]),
    ("abandoned_baby_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-2.6, -2.6, -2.6, -2.6), (-2.3, -0.2, -2.35, -0.5)],
     [(0, 0.1, -2.1, -2.0), (-2.6, -2.5, -2.7, -2.6), (-2.3, -0.2, -2.35, -0.5)]),
    ("abandoned_baby_bear", UP, [(0, 2.1, -0.1, 2.0), (2.6, 2.6, 2.6, 2.6), (2.3, 2.35, 0.2, 0.5)],
     [(0, 2.1, -0.1, 2.0), (2.6, 2.7, 2.5, 2.6), (2.3, 2.35, 0.2, 0.5)]),
    ("tri_star_bull", DOWN, [(-1.0,) * 4, (-2.5,) * 4, (-1.0,) * 4],
     [(-1.0, -0.9, -1.1, -1.0), (-2.5, -2.4, -2.6, -2.5), (-1.0, -0.9, -1.1, -1.0)]),
    ("tri_star_bear", UP, [(1.0,) * 4, (2.5,) * 4, (1.0,) * 4],
     [(1.0, 1.1, 0.9, 1.0), (2.5, 2.6, 2.4, 2.5), (1.0, 1.1, 0.9, 1.0)]),
]


@pytest.mark.parametrize("pid, trend, flat, ranged", FLAT_BAR_CASES, ids=[row[0] for row in FLAT_BAR_CASES])
def test_a_flat_bar_is_not_a_doji(pid, trend, flat, ranged):
    assert last(after(trend, *ranged), pid)             # the same shape with a little range fires ...
    assert not last(after(trend, *flat), pid)           # ... a zero-range bar (O=H=L=C) does not


@pytest.mark.parametrize("trend", [DOWN, UP], ids=["after_downtrend", "after_uptrend"])
def test_a_flat_bar_completes_no_pattern(trend):
    assert not detect_all(after(trend, FLAT)).iloc[-1].any()


def near_flat_row(price, bull):
    """H == L == C with the open one float away from the close: what price adjustment (yfinance auto_adjust scales
    the open by AdjClose/Close) leaves on some flat bars. It is a bull or a bear by one float, and nothing else."""
    return (float(np.nextafter(price, -np.inf if bull else np.inf)), price, price, price)


# (pattern, trend, candles, price of the near-flat bar relative to the trend's last close, whether its open is below
#  the close, a real candle at that price that does complete the pattern)
NEAR_FLAT_CASES = [
    ("deliberation", UP, [(0, 1.6, -0.1, 1.5), (1.4, 3.1, 1.3, 3.0)], 3.0, True, (3.0, 3.6, 2.9, 3.4)),
    ("matching_low", DOWN, [(0, 0.1, -2.1, -2.0)], -2.0, False, (-1.0, -0.9, -2.3, -2.01)),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0)], -1.6, False,
     (-1.5, -1.5, -2.2, -2.2)),
]


@pytest.mark.parametrize("pid, trend, offsets, price, bull, real", NEAR_FLAT_CASES,
                         ids=[row[0] for row in NEAR_FLAT_CASES])
def test_a_near_flat_bar_is_neither_bull_nor_bear(pid, trend, offsets, price, bull, real):
    p = trend[-1][3]
    rows = trend + [(p + o, p + h, p + lo, p + c) for o, h, lo, c in offsets]
    with_real_candle = frame_from_rows(rows + [tuple(p + x for x in real)])
    with_near_flat_bar = frame_from_rows(rows + [near_flat_row(p + price, bull)])
    assert last(with_real_candle, pid)                                  # a real candle there completes it ...
    assert not detect_all(with_near_flat_bar).iloc[-1].any()            # ... a bar with H == L completes nothing
    bars = _Bars(with_near_flat_bar)
    assert not bars.bull[-1] and not bars.bear[-1]


# --- trend context: the right trend, read at the bar before the pattern, decides most patterns ----------------
# patterns whose rule has no trend clause; every other pattern needs the right trend before it
CONTEXT_FREE = {"doji", "doji_long_legged", "marubozu_bull", "marubozu_bear", "spinning_top", "high_wave",
                "kicker_bull", "kicker_bear", "abandoned_baby_bull", "abandoned_baby_bear"}


@pytest.mark.parametrize("pid", sorted(CASES))
def test_textbook_case_after_the_opposite_trend(pid):
    trend, offsets = CASES[pid]
    opposite = UP if trend is DOWN else DOWN            # same average body and range, only the trend differs
    assert last(after(opposite, *offsets), pid) == (pid in CONTEXT_FREE)


def with_context(df, down, up):
    """The bars of `df` with the trend context (and its delayed copies) replaced by the given boolean arrays."""
    bars = _Bars(df)
    for name, flags in (("down", down), ("up", up)):
        setattr(bars, name, flags)
        for k in range(1, 6):
            setattr(bars, f"{name}{k}", _shift(flags, k))
    return bars


@pytest.mark.parametrize("pid", sorted(CASES))
def test_trend_context_is_read_at_the_bar_before_the_pattern(pid):
    trend, offsets = CASES[pid]
    df = after(trend, *offsets)
    nothing = np.zeros(len(df), dtype=bool)
    only_before = nothing.copy()
    only_before[len(df) - 1 - PATTERNS[pid].bars] = True               # the bar just before the pattern

    def fires(down=nothing, up=nothing):
        return bool(_RULES[pid](with_context(df, down, up))[-1])

    if pid in CONTEXT_FREE:
        assert all(fires(flags, flags) for flags in (nothing, only_before, ~only_before, ~nothing))
        return
    right = "down" if trend is DOWN else "up"
    wrong = "up" if right == "down" else "down"
    assert fires(**{right: only_before})                # the right trend at the bar before the pattern: fires
    assert not fires(**{right: ~only_before})           # the right trend at every other bar: does not
    assert not fires(**{wrong: only_before})            # the opposite trend at the bar before: does not


# --- near misses: the textbook shape with exactly one clause broken must not fire ------------------------------
LAPSED = DOWN + [(108.0, 114.1, 107.9, 114.0)]      # DOWN, then a +6 rebound bar that ends the downtrend

NEAR_MISSES = [
    # (pattern, trend, candles after the trend, the clause the shape breaks); everything else is as in the
    # textbook case, so the pattern would fire if that one clause were dropped
    # single candle
    ("doji", UP, [(0, 1.0, -1.0, 0.3)], "body 0.3 is more than 10% of the average range"),
    ("doji_dragonfly", DOWN, [(0, 0.5, -2.0, 0.01)], "upper shadow is not tiny"),
    ("doji_gravestone", UP, [(0, 2.0, -0.5, -0.01)], "lower shadow is not tiny"),
    ("doji_long_legged", UP, [(0, 0.5, -0.5, 0.01)], "range is below the average range"),
    ("hammer", DOWN, [(-0.4, 0.02, -1.1, 0)], "lower shadow is 1.75 bodies, not 2"),
    ("hammer", DOWN, [(-0.55, 0.25, -1.7, 0)], "body is not in the top 40% of the range"),
    ("hammer", LAPSED, [(-0.3, 0.05, -2.5, 0)], "the downtrend ended on the previous bar"),
    ("hanging_man", UP, [(-0.4, 0.02, -1.1, 0)], "lower shadow is 1.75 bodies, not 2"),
    ("inverted_hammer", DOWN, [(0, 1.1, -0.02, 0.4)], "upper shadow is 1.75 bodies, not 2"),
    ("shooting_star", UP, [(0.4, 1.1, -0.02, 0)], "upper shadow is 1.75 bodies, not 2"),
    ("marubozu_bull", UP, [(0, 0.5, 0, 0.5)], "body is below the average body"),
    ("marubozu_bull", UP, [(0, 2.5, 0, 2.0)], "upper shadow is not tiny"),
    ("marubozu_bear", UP, [(0, 0, -2.0, -1.6)], "lower shadow is not tiny"),
    ("spinning_top", UP, [(-0.15, 1.0, -0.2, 0.15)], "lower shadow is shorter than the body"),
    ("belt_hold_bull", DOWN, [(0, 1.8, -0.5, 1.5)], "lower shadow is not tiny"),
    ("belt_hold_bear", UP, [(0, 0.5, -1.8, -1.5)], "upper shadow is not tiny"),
    ("high_wave", UP, [(-0.15, 1.5, -1.0, 0.15)], "lower shadow is 2.8 bodies, not 3"),
    ("high_wave", UP, [(-0.35, 2.55, -2.55, 0.35)], "the body is not short"),
    # two candles
    ("engulfing_bull", DOWN, [(0, 0.2, -1.1, -1.0), (-1.0, 0.1, -1.1, 0)], "equal bodies, not larger"),
    ("engulfing_bull", DOWN, [(0, 0.2, -1.1, -1.0), (-1.2, 0.0, -1.3, -0.1)], "does not reach the previous open"),
    ("engulfing_bear", UP, [(0, 1.1, -0.2, 1.0), (1.0, 1.1, -0.1, 0)], "equal bodies, not larger"),
    ("harami_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-1.8, -0.2, -1.9, -0.3)],
     "inside body is 75% of the first, not 60%"),
    ("harami_bear", UP, [(0, 2.1, -0.1, 2.0), (1.8, 1.9, 0.2, 0.3)], "inside body is 75% of the first, not 60%"),
    ("harami_cross_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-1.2, -0.5, -1.6, -0.8)], "inside bar has a real body"),
    ("harami_cross_bear", UP, [(0, 2.1, -0.1, 2.0), (1.2, 1.7, 0.8, 1.6)], "inside bar has a real body"),
    ("piercing", DOWN, [(0, 0.1, -2.1, -2.0), (-2.5, -1.3, -2.6, -1.4)], "closes below the midpoint"),
    ("piercing", DOWN, [(0, 0.1, -2.1, -2.0), (-2.5, 0.6, -2.6, 0.5)], "closes above the previous open"),
    ("dark_cloud", UP, [(0, 2.1, -0.1, 2.0), (2.5, 2.6, 1.3, 1.4)], "closes above the midpoint"),
    ("dark_cloud", UP, [(0, 2.1, -0.1, 2.0), (2.5, 2.6, -0.6, -0.5)], "closes below the previous open"),
    ("tweezer_bottom", DOWN, [(0, 0.2, -1.2, -1.0), (-1.0, -0.1, -1.5, -0.2)], "lows differ by 0.3"),
    ("tweezer_top", UP, [(0, 1.2, -0.2, 1.0), (1.0, 1.5, 0.1, 0.2)], "highs differ by 0.3"),
    ("kicker_bull", DOWN, [(0, 0.1, -2.1, -2.0), (1.0, 3.1, -2.5, 3.0)], "low reaches into the previous body"),
    ("kicker_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-0.5, 1.5, -0.55, 1.4)], "opens inside the previous body"),
    ("kicker_bear", UP, [(0, 2.1, -0.1, 2.0), (-1.0, 2.5, -3.1, -3.0)], "high reaches into the previous body"),
    ("matching_low", DOWN, [(0, 0.1, -2.1, -2.0), (-1.0, -0.9, -2.6, -2.5)], "closes differ by 0.5"),
    ("counterattack_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-4.0, -1.4, -4.1, -1.5)], "closes differ by 0.5"),
    ("counterattack_bear", UP, [(0, 2.1, -0.1, 2.0), (4.0, 4.1, 2.4, 2.5)], "closes differ by 0.5"),
    ("on_neck", DOWN, [(0, 0.1, -2.1, -2.0), (-2.08, -2.0, -2.15, -2.05)], "opens inside the previous range"),
    ("on_neck", DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -1.9, -3.1, -1.95)], "closes 0.15 above the previous low"),
    ("on_neck", DOWN, [(0, 0.1, -2.1, -2.0), (-2.13, -2.12, -2.2, -2.15)],
     "closes at the previous low but is bearish"),
    ("in_neck", DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -1.4, -3.1, -1.5)], "closes well above the previous close"),
    ("thrusting", DOWN, [(0, 0.1, -2.1, -2.0), (-3.0, -0.5, -3.1, -0.6)], "closes above the midpoint"),
    ("thrusting", DOWN, [(-2.2, -0.9, -2.3, -1.0), (-3.0, -0.6, -3.1, -0.7)], "the first candle is bullish"),
    ("thrusting", DOWN, [(0, 0.1, -0.7, -0.6), (-1.5, -0.3, -1.6, -0.4)], "the first body is not long"),
    ("homing_pigeon", DOWN, [(0, 0.1, -2.1, -2.0), (-0.3, -0.2, -1.6, -1.5)], "second body is not short"),
    ("separating_lines_bull", UP, [(0, 0.1, -1.5, -1.4), (0.5, 2.0, 0.5, 1.9)],
     "opens 0.5 away from the previous open"),
    ("separating_lines_bear", DOWN, [(0, 1.5, -0.1, 1.4), (-0.5, -0.5, -2.4, -2.4)],
     "opens 0.5 away from the previous open"),
    # three candles
    ("morning_star", DOWN, [(0, 0.1, -2.1, -2.0), (-2.2, -2.1, -3.2, -3.1), (-3.0, -0.4, -3.1, -0.5)],
     "the star body is not short"),
    ("morning_star", DOWN, [(0, 0.1, -2.1, -2.0), (-2.3, -2.0, -2.8, -2.5), (-2.2, -1.1, -2.3, -1.2)],
     "closes below the midpoint"),
    ("evening_star", UP, [(0, 2.1, -0.1, 2.0), (2.3, 2.9, 2.2, 2.6), (2.4, 2.5, 0.9, 1.1)],
     "closes above the midpoint"),
    ("morning_doji_star", DOWN, [(0, 0.1, -2.1, -2.0), (-2.3, -2.0, -2.8, -2.6), (-2.2, -0.2, -2.3, -0.4)],
     "the star has a real body"),
    ("evening_doji_star", UP, [(0, 2.1, -0.1, 2.0), (2.3, 2.9, 2.2, 2.6), (2.4, 2.5, 0.2, 0.4)],
     "the star has a real body"),
    ("abandoned_baby_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-2.6, -2.4, -2.9, -2.59), (-2.3, -0.2, -2.5, -0.5)],
     "no gap between the doji and the third bar"),
    ("abandoned_baby_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-2.2, -2.0, -2.7, -2.19), (-1.9, -0.2, -1.95, -0.5)],
     "no gap between the first bar and the doji"),
    ("abandoned_baby_bull", DOWN, [(0, 2.1, -0.1, 2.0), (-0.7, -0.5, -0.9, -0.69), (-0.4, 2.8, -0.45, 2.7)],
     "the first candle is bullish"),
    ("abandoned_baby_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-2.6, -2.4, -2.9, -2.59), (-0.5, -0.4, -1.25, -1.2)],
     "the last candle is bearish"),
    ("abandoned_baby_bull", DOWN, [(0, 0.1, -2.1, -2.0), (-2.6, -2.4, -2.9, -2.59), (-2.3, -1.5, -2.35, -1.6)],
     "closes only 20% into the first body"),
    ("abandoned_baby_bear", UP, [(0, 2.1, -0.1, 2.0), (2.6, 2.9, 2.4, 2.61), (2.3, 2.5, 0.2, 0.5)],
     "no gap between the doji and the third bar"),
    ("abandoned_baby_bear", UP, [(2.0, 2.1, -0.1, 0.0), (2.6, 2.9, 2.4, 2.61), (2.3, 2.35, -0.7, -0.65)],
     "the first candle is bearish"),
    ("abandoned_baby_bear", UP, [(0, 2.1, -0.1, 2.0), (2.6, 2.9, 2.4, 2.61), (2.3, 2.35, 1.5, 1.6)],
     "closes only 20% into the first body"),
    ("three_white_soldiers", DOWN, [(0, 1.1, -0.1, 1.0), (0.5, 2.1, 0.4, 2.0), (2.3, 3.7, 2.2, 3.5)],
     "the third soldier opens above the previous close"),
    ("three_white_soldiers", DOWN, [(0, 1.1, -0.1, 1.0), (0.5, 2.9, 0.4, 2.0), (1.5, 3.1, 1.4, 3.0)],
     "the second soldier has a long upper shadow"),
    ("three_white_soldiers", DOWN, [(0, 1.6, -0.1, 1.5), (0.3, 1.5, 0.2, 1.4), (1.0, 2.6, 0.9, 2.5)],
     "the second close is below the first close"),
    ("three_white_soldiers", DOWN, [(0, 1.1, -0.1, 1.0), (0.5, 2.1, 0.4, 2.0), (0.6, 2.0, 0.5, 1.9)],
     "the last close is below the second close"),
    ("three_white_soldiers", DOWN, [(0, 1.1, -0.1, 1.0), (1.3, 2.5, 1.2, 2.4), (1.8, 3.1, 1.7, 3.0)],
     "the second soldier opens above the first close"),
    ("three_black_crows", UP, [(1.0, 1.1, -0.6, -0.5), (0.5, 0.6, -1.1, -1.0), (-0.2, -0.1, -2.6, -1.7)],
     "the third crow has a long lower shadow"),
    ("three_black_crows", UP, [(1.0, 1.1, -0.6, -0.5), (0.5, 0.6, -1.1, -1.0), (0.2, 0.3, -0.95, -0.9)],
     "the last close is above the second close"),
    ("three_inside_up", DOWN, [(0, 0.1, -2.1, -2.0), (-1.5, -0.8, -1.6, -1.0), (-0.9, -0.2, -1.0, -0.3)],
     "closes below the first open"),
    ("three_inside_down", UP, [(0, 2.1, -0.1, 2.0), (1.5, 1.6, 0.8, 1.0), (0.9, 1.0, 0.4, 0.5)],
     "closes above the first open"),
    ("three_outside_up", DOWN, [(0, 0.2, -1.1, -1.0), (-1.2, 0.6, -1.3, 0.5), (0.2, 0.5, 0.1, 0.45)],
     "closes below the engulfing close"),
    ("three_outside_down", UP, [(0, 1.1, -0.2, 1.0), (1.2, 1.3, -0.6, -0.5), (-0.2, -0.1, -0.5, -0.4)],
     "closes above the engulfing close"),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0), (-1.5, -1.0, -2.2, -2.2)],
     "the last bar has an upper shadow"),
    ("three_stars_south", DOWN, [(-1.5, 0.1, -3.2, 0.0), (-1.0, -0.9, -2.6, -2.0), (-1.5, -1.5, -2.2, -2.2)],
     "the first candle is bullish"),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-2.0, -0.9, -2.6, -1.0), (-1.5, -1.5, -2.2, -2.2)],
     "the second candle is bullish"),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0), (-2.2, -1.5, -2.2, -1.5)],
     "the last candle is bullish"),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0), (-1.5, -1.5, -2.5, -2.2)],
     "the last bar has a lower shadow"),
    ("three_stars_south", DOWN, [(0, 0.1, -3.2, -1.5), (-1.0, -0.9, -2.6, -2.0), (-0.8, -0.8, -2.2, -2.2)],
     "the last high is above the second high"),
    ("tasuki_gap_up", UP, [(0, 1.1, -0.1, 1.0), (1.5, 2.6, 1.4, 2.5), (2.3, 2.4, 0.9, 1.0)],
     "the gap is closed completely"),
    ("tasuki_gap_up", UP, [(1.0, 1.1, -0.1, 0.0), (1.5, 2.6, 1.4, 2.5), (2.3, 2.4, 1.2, 1.25)],
     "the first candle is bearish"),
    ("tasuki_gap_up", UP, [(0, 1.1, -0.1, 1.0), (1.5, 2.6, 1.4, 2.5), (1.45, 1.5, 1.2, 1.25)],
     "opens below the second open"),
    ("tasuki_gap_down", DOWN, [(0, 0.1, -1.1, -1.0), (-1.5, -1.4, -2.6, -2.5), (-2.3, -0.9, -2.4, -1.0)],
     "the gap is closed completely"),
    ("tasuki_gap_down", DOWN, [(-1.0, 0.1, -1.1, 0.0), (-1.5, -1.4, -2.6, -2.5), (-2.3, -1.2, -2.4, -1.25)],
     "the first candle is bullish"),
    ("tasuki_gap_down", DOWN, [(0, 0.1, -1.1, -1.0), (-1.5, -1.4, -2.6, -2.5), (-1.45, -1.2, -1.5, -1.25)],
     "opens above the second open"),
    ("tasuki_gap_down", DOWN, [(0, 0.1, -1.1, -1.0), (-1.5, -1.4, -2.6, -2.5), (-2.7, -1.2, -2.8, -1.25)],
     "opens below the second close"),
    ("stick_sandwich", DOWN, [(0, 0.1, -1.1, -1.0), (-0.8, 0.5, -1.2, 0.4), (0.3, 0.4, -1.05, -1.01)],
     "the middle low reaches the first close"),
    ("stick_sandwich", DOWN, [(0, 0.1, -1.1, -1.0), (-0.8, 0.5, -0.9, 0.4), (0.3, 0.4, -1.5, -1.4)],
     "the closes differ by 0.4"),
    ("advance_block", UP, [(0, 1.55, -0.05, 1.5), (1.0, 2.4, 0.9, 2.1), (1.8, 2.42, 1.7, 2.4)],
     "the upper shadow does not grow"),
    ("advance_block", UP, [(0, 1.55, -0.05, 1.5), (1.0, 2.4, 0.9, 2.1), (1.8, 3.4, 1.7, 3.3)],
     "the third body is larger than the second"),
    ("deliberation", UP, [(0, 1.6, -0.1, 1.5), (1.4, 3.1, 1.3, 3.0), (3.0, 4.6, 2.9, 4.5)],
     "the third body is not short"),
    ("deliberation", UP, [(1.5, 1.6, -0.1, 0.0), (0.2, 1.9, 0.1, 1.8), (1.8, 2.3, 1.7, 2.2)],
     "the first candle is bearish"),
    ("unique_three_river", DOWN, [(0, 0.1, -2.1, -2.0), (-0.5, -0.4, -2.5, -2.4), (-2.9, -2.5, -3.0, -2.6)],
     "the second bar has no long lower shadow"),
    ("unique_three_river", DOWN, [(-2.0, 0.1, -2.1, 0.0), (-2.1, -2.0, -4.0, -3.0), (-3.6, -3.2, -3.7, -3.3)],
     "the first candle is bullish"),
    ("unique_three_river", DOWN, [(0, 0.1, -2.1, -2.0), (-0.2, -0.1, -1.2, -0.6), (-1.5, -1.1, -1.6, -1.2)],
     "the second low is not below the first low"),
    ("unique_three_river", DOWN, [(0, 0.1, -2.1, -2.0), (0.4, 0.5, -3.5, -1.5), (-2.9, -2.5, -3.0, -2.6)],
     "the second bar opens above the first open"),
    ("identical_three_crows", UP, [(1.0, 1.1, -0.6, -0.5), (-0.5, -0.4, -2.1, -2.0), (-1.2, -1.1, -2.7, -2.6)],
     "the third open is not at the previous close"),
    ("tri_star_bull", DOWN, [(-1.0, -0.4, -1.6, -0.99), (-2.5, -2.0, -3.0, -2.49), (-2.6, -2.0, -3.1, -2.59)],
     "the last doji is not above the star"),
    ("tri_star_bull", DOWN, [(-1.0, -0.4, -1.6, -0.99), (-1.005, -0.4, -1.6, -0.995), (-0.5, 0.1, -1.1, -0.49)],
     "the star's body overlaps the first doji's"),
    ("tri_star_bull", DOWN, [(-1.0, -0.4, -1.6, -0.99), (-2.5, -2.0, -3.0, -2.49), (-2.495, -2.0, -3.0, -2.485)],
     "the star's body overlaps the last doji's"),
    ("tri_star_bear", UP, [(1.0, 1.6, 0.4, 1.01), (2.5, 3.0, 2.0, 2.51), (2.6, 3.1, 2.1, 2.61)],
     "the last doji is not below the star"),
    ("tri_star_bear", UP, [(1.0, 1.6, 0.4, 1.01), (1.005, 1.6, 0.4, 1.015), (0.5, 1.1, -0.1, 0.51)],
     "the star's body overlaps the first doji's"),
    ("tri_star_bear", UP, [(1.0, 1.6, 0.4, 1.01), (2.5, 3.0, 2.0, 2.51), (2.495, 3.0, 2.0, 2.505)],
     "the star's body overlaps the last doji's"),
    # five candles
    ("rising_three", UP, [(0, 3.1, -0.1, 3.0), (2.6, 2.7, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (1.5, 2.9, 1.4, 2.8)],
     "the last close is not above the first close"),
    ("rising_three", UP, [(0, 3.1, -0.1, 3.0), (2.6, 3.4, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (1.5, 3.8, 1.4, 3.6)],
     "a middle bar breaks above the first range"),
    ("rising_three", UP, [(3.0, 3.1, -0.1, 0.0), (2.6, 2.7, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (1.5, 3.8, 1.4, 3.6)],
     "the first candle is bearish"),
    ("rising_three", UP, [(0, 0.9, -0.05, 0.8), (0.75, 0.85, 0.3, 0.4), (0.4, 0.5, 0.0, 0.1), (0.1, 0.3, 0.0, 0.2),
                          (0.3, 1.8, 0.25, 1.7)],
     "the first body is not long"),
    ("rising_three", UP, [(0, 3.1, -0.1, 3.0), (2.6, 2.7, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (4.5, 4.6, 3.1, 3.2)],
     "the last candle is bearish"),
    ("rising_three", UP, [(0, 3.1, -0.1, 3.0), (2.6, 2.7, 2.1, 2.2), (2.2, 2.3, 1.7, 1.8), (1.8, 1.9, 1.3, 1.4),
                          (2.4, 3.2, 2.3, 3.1)],
     "the last body is not long"),
    ("falling_three", DOWN, [(0, 0.1, -3.1, -3.0), (-2.6, -2.1, -2.7, -2.2), (-2.2, -1.7, -2.3, -1.8),
                             (-1.8, -1.3, -1.9, -1.4), (-1.5, -1.4, -2.9, -2.8)],
     "the last close is not below the first close"),
    ("falling_three", DOWN, [(-3.0, 0.1, -3.1, 0.0), (-2.6, -2.1, -2.7, -2.2), (-2.2, -1.7, -2.3, -1.8),
                             (-1.8, -1.3, -1.9, -1.4), (-1.5, -1.4, -3.8, -3.6)],
     "the first candle is bullish"),
    ("falling_three", DOWN, [(0, 0.05, -0.95, -0.8), (-0.4, -0.1, -0.5, -0.2), (-0.2, 0.0, -0.4, -0.3),
                             (-0.3, -0.1, -0.6, -0.5), (-0.5, -0.45, -2.0, -1.9)],
     "the first body is not long"),
    ("falling_three", DOWN, [(0, 0.1, -3.1, -3.0), (-2.6, -2.1, -2.7, -2.2), (-2.2, -1.7, -2.3, -1.8),
                             (-1.8, -1.3, -1.9, -1.4), (-4.4, -3.1, -4.5, -3.2)],
     "the last candle is bullish"),
    ("falling_three", DOWN, [(0, 0.1, -3.1, -3.0), (-2.6, -2.1, -2.7, -2.2), (-2.2, -1.7, -2.3, -1.8),
                             (-1.8, -1.3, -1.9, -1.4), (-2.5, -2.4, -3.3, -3.2)],
     "the last body is not long"),
    ("mat_hold", UP, [(0, 3.1, -0.1, 3.0), (3.4, 3.7, 3.0, 3.1), (3.1, 3.2, -0.2, 2.7), (2.7, 2.8, 2.3, 2.4),
                      (2.5, 4.3, 2.4, 4.2)],
     "a pull-back bar drops below the first open"),
    ("mat_hold", UP, [(0, 3.1, -0.1, 3.0), (3.0, 3.2, 2.6, 2.7), (2.7, 2.8, 2.3, 2.4), (2.4, 2.5, 2.1, 2.2),
                      (2.3, 3.4, 2.2, 3.3)],
     "no gap above the first close"),
    ("mat_hold", UP, [(1.0, 1.1, -2.6, -2.5), (3.4, 3.7, 3.0, 3.1), (3.1, 3.2, 2.6, 2.7), (2.7, 2.8, 2.3, 2.4),
                      (2.5, 4.3, 2.4, 4.2)],
     "the first candle is bearish"),
    ("mat_hold", UP, [(0, 0.9, -0.05, 0.8), (1.2, 1.4, 0.9, 1.0), (1.0, 1.1, 0.7, 0.8), (0.8, 0.9, 0.5, 0.6),
                      (0.7, 1.6, 0.6, 1.5)],
     "the first body is not long"),
    ("mat_hold", UP, [(0, 3.1, -0.1, 3.0), (3.1, 4.1, 3.0, 4.0), (3.1, 3.2, 2.6, 2.7), (2.7, 2.8, 2.3, 2.4),
                      (2.5, 4.3, 2.4, 4.2)],
     "the first pull-back body is not short"),
    ("ladder_bottom", DOWN, [(0, 0.1, -1.1, -1.0), (-0.4, -0.3, -1.7, -1.6), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -1.7, -2.5, -2.4), (-1.5, -0.2, -1.6, -0.3)],
     "the fourth bar has a short upper shadow"),
    ("ladder_bottom", DOWN, [(0, 0.1, -1.1, -1.0), (-0.4, -0.3, -1.7, -1.6), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -0.9, -2.5, -2.4), (-1.5, -1.0, -1.6, -1.2)],
     "the last close is not above the previous high"),
    ("ladder_bottom", DOWN, [(-0.2, 0.1, -0.3, 0.0), (-0.4, -0.3, -1.7, -1.6), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -0.9, -2.5, -2.4), (-1.5, -0.2, -1.6, -0.3)],
     "the first candle is bullish"),
    ("ladder_bottom", DOWN, [(0, 0.1, -0.6, -0.5), (-0.8, -0.6, -0.9, -0.7), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -0.9, -2.5, -2.4), (-1.5, -0.2, -1.6, -0.3)],
     "the second candle is bullish"),
    ("ladder_bottom", DOWN, [(0, 0.1, -1.1, -1.0), (-0.4, -0.3, -1.0, -0.9), (-1.0, -0.9, -2.3, -2.2),
                             (-1.8, -0.9, -2.5, -2.4), (-1.5, -0.2, -1.6, -0.3)],
     "the second close is above the first"),
]


@pytest.mark.parametrize("pid, trend, offsets, why", NEAR_MISSES,
                         ids=[f"{row[0]}-{i}" for i, row in enumerate(NEAR_MISSES)])
def test_near_miss_does_not_fire(pid, trend, offsets, why):
    assert not last(after(trend, *offsets), pid), why


def test_every_pattern_has_a_near_miss():
    assert {row[0] for row in NEAR_MISSES} == set(PATTERNS)


# --- the table as an executable spec, checked on fuzzed textbook frames ------------------------------------------
# The plan's rules transcribed again as plain expressions over the pandas definitions in spec_bars (x1 ... x5 is
# the value 1 ... 5 bars earlier, notdoji is B > 0.1*avgR, harami_bull1 the pattern one bar earlier). Any change
# of a clause, a threshold, a delay or a bull/bear/long/short flag makes the detectors disagree with it.
SOLDIER = "(bull{k} & (B{k} >= 0.75 * avgB{k}) & (US{k} <= 0.3 * B{k}))"
CROW = "(bear{k} & (B{k} >= 0.75 * avgB{k}) & (LS{k} <= 0.3 * B{k}))"
SOLDIERS = " & ".join(SOLDIER.format(k=k) for k in ("", "1", "2")) + (
    " & (C2 < C1) & (C1 < C) & (O1 > O2) & (O1 <= C2) & (O > O1) & (O <= C1)")
CROWS = " & ".join(CROW.format(k=k) for k in ("", "1", "2")) + (
    " & (C2 > C1) & (C1 > C) & (O1 < O2) & (O1 >= C2) & (O < O1) & (O >= C1)")
HAMMER = "short & notdoji & (LS >= 2 * B) & (US <= maximum(0.1 * avgR, 0.5 * B)) & (minimum(O, C) >= L + 0.6 * R)"
INVERTED = "short & notdoji & (US >= 2 * B) & (LS <= maximum(0.1 * avgR, 0.5 * B)) & (maximum(O, C) <= L + 0.4 * R)"
HARAMI_BULL = "bear1 & long1 & (maximum(O, C) <= O1) & (minimum(O, C) >= C1) & (B <= 0.6 * B1) & {inner} & down2"
HARAMI_BEAR = "bull1 & long1 & (maximum(O, C) <= C1) & (minimum(O, C) >= O1) & (B <= 0.6 * B1) & {inner} & up2"
MORNING = "bear2 & long2 & short1 & {star} & (maximum(O1, C1) <= C2) & bull & (C > C2 + 0.5 * B2) & down3"
EVENING = "bull2 & long2 & short1 & {star} & (minimum(O1, C1) >= C2) & bear & (C < C2 - 0.5 * B2) & up3"
SMALL_INSIDE_FIRST = " & ".join(f"(short{k} & (H{k} <= H4) & (L{k} >= L4))" for k in (3, 2, 1))

SPEC = {
    "doji": "doji",
    "doji_dragonfly": "doji & tiny(US) & (LS >= 0.5 * R) & down1",
    "doji_gravestone": "doji & tiny(LS) & (US >= 0.5 * R) & up1",
    "doji_long_legged": "doji & (US >= 0.3 * R) & (LS >= 0.3 * R) & (R >= avgR)",
    "hammer": HAMMER + " & down1",
    "hanging_man": HAMMER + " & up1",
    "inverted_hammer": INVERTED + " & down1",
    "shooting_star": INVERTED + " & up1",
    "marubozu_bull": "bull & long & tiny(US) & tiny(LS)",
    "marubozu_bear": "bear & long & tiny(US) & tiny(LS)",
    "spinning_top": "short & notdoji & (US > B) & (LS > B)",
    "belt_hold_bull": "bull & long & tiny(LS) & down1",
    "belt_hold_bear": "bear & long & tiny(US) & up1",
    "high_wave": "short & notdoji & (US >= 3 * B) & (LS >= 3 * B)",
    "engulfing_bull": "bear1 & bull & (O <= C1) & (C >= O1) & (B > B1) & down2",
    "engulfing_bear": "bull1 & bear & (O >= C1) & (C <= O1) & (B > B1) & up2",
    "harami_bull": HARAMI_BULL.format(inner="notdoji"),
    "harami_bear": HARAMI_BEAR.format(inner="notdoji"),
    "harami_cross_bull": HARAMI_BULL.format(inner="doji"),
    "harami_cross_bear": HARAMI_BEAR.format(inner="doji"),
    "piercing": "bear1 & long1 & bull & (O < C1) & (C > C1 + 0.5 * B1) & (C < O1) & down2",
    "dark_cloud": "bull1 & long1 & bear & (O > C1) & (C < C1 - 0.5 * B1) & (C > O1) & up2",
    "tweezer_bottom": "eq(L, L1) & bear1 & bull & down2",
    "tweezer_top": "eq(H, H1) & bull1 & bear & up2",
    "kicker_bull": "bear1 & long1 & bull & long & (O > O1) & (L > C1)",
    "kicker_bear": "bull1 & long1 & bear & long & (O < O1) & (H < C1)",
    "matching_low": "bear1 & long1 & bear & eq(C, C1) & down2",
    "counterattack_bull": "bear1 & long1 & bull & long & eq(C, C1) & down2",
    "counterattack_bear": "bull1 & long1 & bear & long & eq(C, C1) & up2",
    "on_neck": "bear1 & long1 & bull & (O < L1) & eq(C, L1) & down2",
    "in_neck": "bear1 & long1 & bull & (O < L1) & (C >= C1) & (C <= C1 + 0.05 * avgR) & down2",
    "thrusting": "bear1 & long1 & bull & (O < L1) & (C > C1 + 0.05 * avgR) & (C < C1 + 0.5 * B1) & down2",
    "homing_pigeon": "bear1 & long1 & bear & short & (O < O1) & (C > C1) & down2",
    "separating_lines_bull": "bear1 & bull & long & eq(O, O1) & tiny(LS) & up2",
    "separating_lines_bear": "bull1 & bear & long & eq(O, O1) & tiny(US) & down2",
    "morning_star": MORNING.format(star="notdoji1"),
    "evening_star": EVENING.format(star="notdoji1"),
    "morning_doji_star": MORNING.format(star="doji1"),
    "evening_doji_star": EVENING.format(star="doji1"),
    "abandoned_baby_bull": "bear2 & long2 & doji1 & (H1 < L2) & bull & (L > H1) & (C > C2 + 0.3 * B2)",
    "abandoned_baby_bear": "bull2 & long2 & doji1 & (L1 > H2) & bear & (H < L1) & (C < C2 - 0.3 * B2)",
    "three_white_soldiers": SOLDIERS + " & down3",
    "three_black_crows": CROWS + " & up3",
    "three_inside_up": "harami_bull1 & bull & (C > O2)",
    "three_inside_down": "harami_bear1 & bear & (C < O2)",
    "three_outside_up": "engulfing_bull1 & bull & (C > C1)",
    "three_outside_down": "engulfing_bear1 & bear & (C < C1)",
    "three_stars_south": ("bear2 & long2 & (LS2 >= B2) & bear1 & (B1 < B2) & (L1 > L2) & bear & tiny(US) & tiny(LS)"
                          " & (H <= H1) & (L >= L1) & down3"),
    "tasuki_gap_up": "bull2 & bull1 & (L1 > H2) & bear & (O < C1) & (O > O1) & (C < L1) & (C > H2) & up3",
    "tasuki_gap_down": "bear2 & bear1 & (H1 < L2) & bull & (O > C1) & (O < O1) & (C > H1) & (C < L2) & down3",
    "stick_sandwich": "bear2 & bull1 & (L1 > C2) & bear & eq(C, C2) & down3",
    "advance_block": "bull2 & bull1 & bull & (C2 < C1) & (C1 < C) & (B < B1) & (B1 < B2) & (US > US2) & up3",
    "deliberation": "bull2 & long2 & bull1 & long1 & bull & short & (O >= C1 - 0.05 * avgR) & up3",
    "unique_three_river": ("bear2 & long2 & bear1 & (L1 < L2) & (LS1 >= B1) & (maximum(O1, C1) <= O2) & bull & short"
                           " & (C < C1) & down3"),
    "identical_three_crows": CROWS + " & eq(O1, C2) & eq(O, C1) & up3",
    "tri_star_bull": ("doji2 & doji1 & doji & (maximum(O1, C1) < minimum(O2, C2)) & (maximum(O1, C1) < minimum(O, C))"
                      " & down3"),
    "tri_star_bear": ("doji2 & doji1 & doji & (minimum(O1, C1) > maximum(O2, C2)) & (minimum(O1, C1) > maximum(O, C))"
                      " & up3"),
    "rising_three": "bull4 & long4 & " + SMALL_INSIDE_FIRST + " & bull & long & (C > C4) & up5",
    "falling_three": "bear4 & long4 & " + SMALL_INSIDE_FIRST + " & bear & long & (C < C4) & down5",
    "mat_hold": ("bull4 & long4 & (minimum(O3, C3) > C4) & short3 & short2 & short1"
                 " & (minimum(minimum(L3, L2), L1) > O4) & bull & (C > maximum(maximum(H3, H2), H1)) & up5"),
    "ladder_bottom": ("bear4 & bear3 & bear2 & (O4 > O3) & (O3 > O2) & (C4 > C3) & (C3 > C2) & bear1 & (US1 >= B1)"
                      " & bull & (O > O1) & (C > H1) & down5"),
}


def delayed(values, k):
    return values.shift(k, fill_value=False) if values.dtype == bool else values.shift(k)


def spec_namespace(df):
    """Every name a SPEC rule uses, as arrays over the frame, built only from spec_bars (not from candles.py)."""
    ns = {}
    for name, series in spec_bars(df).items():
        ns[name] = series.to_numpy()
        for k in range(1, 6):
            ns[f"{name}{k}"] = delayed(series, k).to_numpy()
    ns.update(maximum=np.maximum, minimum=np.minimum,
              tiny=lambda x: x <= 0.1 * ns["avgR"], eq=lambda a, b: np.abs(a - b) <= 0.05 * ns["avgR"])
    for pid in ("harami_bull", "harami_bear", "engulfing_bull", "engulfing_bear"):    # the patterns others build on
        ns[pid + "1"] = delayed(pd.Series(eval(SPEC[pid], {}, ns), dtype=bool), 1).to_numpy()
    return ns


def evaluate_spec(df):
    """{pattern: bool array} from the executable table."""
    ns = spec_namespace(df)
    return {pid: np.asarray(eval(rule, {}, ns), dtype=bool) for pid, rule in SPEC.items()}


def top_level_clauses(rule):
    """The `&`-joined operands of a SPEC rule (a parenthesised group stays whole)."""
    clauses, depth, start = [], 0, 0
    for i, ch in enumerate(rule):
        depth += (ch == "(") - (ch == ")")
        if ch == "&" and depth == 0:
            clauses.append(rule[start:i].strip())
            start = i + 1
    return clauses + [rule[start:].strip()]


def test_every_near_miss_breaks_exactly_one_clause():
    for pid, trend, offsets, why in NEAR_MISSES:
        ns = spec_namespace(after(trend, *offsets))
        broken = [clause for clause in top_level_clauses(SPEC[pid]) if not eval(clause, {}, ns)[-1]]
        assert len(broken) == 1, f"{pid} ({why}) breaks {broken}"


# (field a candle takes, how many candles back it copies from, the field it copies): open, high, low, close = 0..3
SNAPS = [(0, 1, 0), (0, 1, 3), (3, 1, 3), (3, 1, 2), (3, 2, 3), (1, 1, 1), (2, 1, 2)]


def fuzzed_textbook_frame(copies=100, seed=0):
    """Every textbook case `copies` times after a random trend, its candles scaled and jittered and sometimes
    snapped onto an earlier candle's price, so that single clauses flip from one copy to the next."""
    rng = np.random.default_rng(seed)
    rows = []
    for _, offsets in CASES.values():
        for _ in range(copies):
            trend = UP if rng.random() < 0.5 else DOWN
            p = trend[-1][3]
            scale, jitter = rng.uniform(0.6, 1.5), rng.choice([0.0, 0.03, 0.1, 0.3])
            bars = []
            for o, h, lo, c in offsets:
                bar = [o * scale + rng.normal(0, jitter), h * scale + rng.normal(0, jitter),
                       lo * scale + rng.normal(0, jitter), c * scale + rng.normal(0, jitter)]
                if bars and rng.random() < 0.3:
                    field, back, source = SNAPS[rng.integers(len(SNAPS))]
                    if back <= len(bars):
                        bar[field] = bars[-back][source] + rng.normal(0, 0.02) * (rng.random() < 0.5)
                bar[1] = max(bar[1], bar[0], bar[3])
                bar[2] = min(bar[2], bar[0], bar[3])
                bars.append(bar)
            rows += trend + [(p + o, p + h, p + lo, p + c) for o, h, lo, c in bars]
    return frame_from_rows(rows)


def test_detectors_match_the_executable_table_on_fuzzed_textbook_frames():
    assert set(SPEC) == set(PATTERNS)
    df = fuzzed_textbook_frame()
    got, want = detect_all(df), evaluate_spec(df)
    for pid in PATTERNS:
        assert want[pid].sum() >= 10, f"{pid} hardly occurs in the fuzzed frame"
        diff = np.flatnonzero(got[f"cdl_{pid}"].to_numpy() != want[pid])
        assert not diff.size, f"{pid} differs from the table at bars {diff[:5].tolist()}"
