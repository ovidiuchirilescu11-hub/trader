"""Candlestick pattern detectors.

Every pattern is a vectorised rule over the OHLC arrays and delayed copies of them. A pattern is reported on
the LAST bar of its formation and only ever reads bars <= that bar: delays are always >= 0 and the averages
come from the 10 bars *before* the bar they judge, so a value never changes when later bars are appended.

Bar measures (bar i): B = |C-O| body, R = H-L range, US = H-max(O,C) upper shadow, LS = min(O,C)-L lower
shadow, bull = C>O, bear = C<O (both need a range, H>L). avgB / avgR are the mean body / range of the previous
10 bars. Thresholds are relative to them: long B>=avgB, short B<=0.6*avgB, doji B<=0.1*avgR, tiny(x)
x<=0.1*avgR, eq(a,b) |a-b|<=0.05*avgR.

Trend context is evaluated at the bar just BEFORE the pattern: for a pattern of L bars ending at i that is
bar i-L, hence the `down1` / `down2` / `down3` / `down5` in the rules below (`down`/`up`: close under/over
its EMA10 and under/over the close 5 bars earlier).

Every comparison against a NaN (warm-up bars, missing data) is False, so a rule never fires on an input that
does not exist: rules that read avgB / avgR wait for 10 bars (engulfing, three outside up/down, tasuki gap,
advance block and ladder bottom read no average and can fire as soon as the trend context exists).
Negations are written as the opposite comparison (`notdoji` is B > 0.1*avgR), never as `~doji`, which would
be True on NaN. A bar without range (H=L) is neither a doji nor a "notdoji" and neither bull nor bear, so no
rule can complete on it. That covers the flat bar O=H=L=C and the bar whose open is one float away from the
close, which price adjustment (yfinance auto_adjust scales the open by AdjClose/Close) leaves on some flat bars.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

AVG_BARS = 10           # window of the average body / range
EMA_SPAN = 10           # trend context: close vs EMA10 ...
SLOPE_BARS = 5          # ... and vs the close 5 bars earlier
MAX_DELAY = 5           # longest pattern (rising/falling three, mat hold, ladder bottom)


@dataclass(frozen=True)
class PatternMeta:
    id: str
    name_ro: str
    direction: int      # +1 bullish, -1 bearish, 0 indecision
    bars: int           # pattern length


PATTERNS: dict[str, PatternMeta] = {}
_RULES: dict[str, Callable[["_Bars"], np.ndarray]] = {}


def _pattern(pid: str, name_ro: str, direction: int, bars: int):
    """Register a rule together with its metadata, so the registry and the detectors cannot drift apart."""
    def register(rule: Callable[["_Bars"], np.ndarray]):
        PATTERNS[pid] = PatternMeta(pid, name_ro, direction, bars)
        _RULES[pid] = rule
        return rule
    return register


def _shift(a: np.ndarray, k: int) -> np.ndarray:
    """The array delayed by k >= 0 bars: position t holds a[t-k]; NaN (False for bool) before the start."""
    out = np.zeros(a.shape, dtype=bool) if a.dtype == bool else np.full(a.shape, np.nan)
    if k < len(a):
        out[k:] = a[:len(a) - k]
    return out


class _Bars:
    """Per-bar arrays the rules read. For every base array `x`, `x1` ... `x5` is `x` delayed by 1 ... 5
    bars (the value at i-1 ... i-5), so a rule reads like the table: `c.bear1 & c.bull & (c.O <= c.C1)`.
    Base arrays: O H L C B R US LS bull bear avgB avgR long short doji notdoji down up."""

    def __init__(self, df: pd.DataFrame) -> None:
        op, hi, lo, cl = (df[k].to_numpy(dtype=float, na_value=np.nan) for k in ("open", "high", "low", "close"))
        body = np.abs(cl - op)
        rng = hi - lo
        avg_body = pd.Series(body).rolling(AVG_BARS).mean().shift(1).to_numpy()
        avg_rng = pd.Series(rng).rolling(AVG_BARS).mean().shift(1).to_numpy()
        ema = pd.Series(cl).ewm(span=EMA_SPAN, adjust=False).mean().to_numpy()
        slope_ref = _shift(cl, SLOPE_BARS)
        base = {
            "O": op, "H": hi, "L": lo, "C": cl, "B": body, "R": rng,
            "US": hi - np.maximum(op, cl), "LS": np.minimum(op, cl) - lo,
            "bull": (cl > op) & (rng > 0), "bear": (cl < op) & (rng > 0),
            "avgB": avg_body, "avgR": avg_rng,
            "long": body >= avg_body, "short": body <= 0.6 * avg_body,
            "doji": body <= 0.1 * avg_rng, "notdoji": body > 0.1 * avg_rng,
            "down": (cl < ema) & (cl < slope_ref), "up": (cl > ema) & (cl > slope_ref),
        }
        base["doji"] &= rng > 0     # a bar without range says nothing: no doji, no "notdoji", no direction
        for name, arr in base.items():
            setattr(self, name, arr)
            for k in range(1, MAX_DELAY + 1):
                setattr(self, f"{name}{k}", _shift(arr, k))

    def at(self, name: str, k: int) -> np.ndarray:
        """`name` delayed by k bars (k = 0: the bar itself)."""
        return getattr(self, name if k == 0 else f"{name}{k}")

    def tiny(self, x: np.ndarray) -> np.ndarray:
        return x <= 0.1 * self.avgR

    def eq(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return np.abs(a - b) <= 0.05 * self.avgR


# --- single candle -----------------------------------------------------------------------------

@_pattern("doji", "Doji", 0, 1)
def _doji(c: _Bars) -> np.ndarray:
    return c.doji


@_pattern("doji_dragonfly", "Doji libelulă", 1, 1)
def _doji_dragonfly(c: _Bars) -> np.ndarray:
    return c.doji & c.tiny(c.US) & (c.LS >= 0.5 * c.R) & c.down1


@_pattern("doji_gravestone", "Doji piatră funerară", -1, 1)
def _doji_gravestone(c: _Bars) -> np.ndarray:
    return c.doji & c.tiny(c.LS) & (c.US >= 0.5 * c.R) & c.up1


@_pattern("doji_long_legged", "Doji cu picioare lungi", 0, 1)
def _doji_long_legged(c: _Bars) -> np.ndarray:
    return c.doji & (c.US >= 0.3 * c.R) & (c.LS >= 0.3 * c.R) & (c.R >= c.avgR)


def _hammer_shape(c: _Bars) -> np.ndarray:
    """Small body at the top of the range, long lower shadow, (almost) no upper shadow."""
    return (c.short & c.notdoji & (c.LS >= 2 * c.B)
            & (c.US <= np.maximum(0.1 * c.avgR, 0.5 * c.B))
            & (np.minimum(c.O, c.C) >= c.L + 0.6 * c.R))


def _inverted_hammer_shape(c: _Bars) -> np.ndarray:
    """Small body at the bottom of the range, long upper shadow, (almost) no lower shadow."""
    return (c.short & c.notdoji & (c.US >= 2 * c.B)
            & (c.LS <= np.maximum(0.1 * c.avgR, 0.5 * c.B))
            & (np.maximum(c.O, c.C) <= c.L + 0.4 * c.R))


@_pattern("hammer", "Ciocan", 1, 1)
def _hammer(c: _Bars) -> np.ndarray:
    return _hammer_shape(c) & c.down1


@_pattern("hanging_man", "Spânzuratul", -1, 1)
def _hanging_man(c: _Bars) -> np.ndarray:
    return _hammer_shape(c) & c.up1


@_pattern("inverted_hammer", "Ciocan inversat", 1, 1)
def _inverted_hammer(c: _Bars) -> np.ndarray:
    return _inverted_hammer_shape(c) & c.down1


@_pattern("shooting_star", "Stea căzătoare", -1, 1)
def _shooting_star(c: _Bars) -> np.ndarray:
    return _inverted_hammer_shape(c) & c.up1


@_pattern("marubozu_bull", "Marubozu de cumpărare", 1, 1)
def _marubozu_bull(c: _Bars) -> np.ndarray:
    return c.bull & c.long & c.tiny(c.US) & c.tiny(c.LS)


@_pattern("marubozu_bear", "Marubozu de vânzare", -1, 1)
def _marubozu_bear(c: _Bars) -> np.ndarray:
    return c.bear & c.long & c.tiny(c.US) & c.tiny(c.LS)


@_pattern("spinning_top", "Titirez", 0, 1)
def _spinning_top(c: _Bars) -> np.ndarray:
    return c.short & c.notdoji & (c.US > c.B) & (c.LS > c.B)


@_pattern("belt_hold_bull", "Belt hold de cumpărare", 1, 1)
def _belt_hold_bull(c: _Bars) -> np.ndarray:
    return c.bull & c.long & c.tiny(c.LS) & c.down1


@_pattern("belt_hold_bear", "Belt hold de vânzare", -1, 1)
def _belt_hold_bear(c: _Bars) -> np.ndarray:
    return c.bear & c.long & c.tiny(c.US) & c.up1


@_pattern("high_wave", "Val înalt", 0, 1)
def _high_wave(c: _Bars) -> np.ndarray:
    return c.short & c.notdoji & (c.US >= 3 * c.B) & (c.LS >= 3 * c.B)


# --- two candles -------------------------------------------------------------------------------

@_pattern("engulfing_bull", "Engulfing de cumpărare", 1, 2)
def _engulfing_bull(c: _Bars) -> np.ndarray:
    return c.bear1 & c.bull & (c.O <= c.C1) & (c.C >= c.O1) & (c.B > c.B1) & c.down2


@_pattern("engulfing_bear", "Engulfing de vânzare", -1, 2)
def _engulfing_bear(c: _Bars) -> np.ndarray:
    return c.bull1 & c.bear & (c.O >= c.C1) & (c.C <= c.O1) & (c.B > c.B1) & c.up2


def _harami_bull_shape(c: _Bars) -> np.ndarray:
    return (c.bear1 & c.long1 & (np.maximum(c.O, c.C) <= c.O1) & (np.minimum(c.O, c.C) >= c.C1)
            & (c.B <= 0.6 * c.B1) & c.down2)


def _harami_bear_shape(c: _Bars) -> np.ndarray:
    return (c.bull1 & c.long1 & (np.maximum(c.O, c.C) <= c.C1) & (np.minimum(c.O, c.C) >= c.O1)
            & (c.B <= 0.6 * c.B1) & c.up2)


@_pattern("harami_bull", "Harami de cumpărare", 1, 2)
def _harami_bull(c: _Bars) -> np.ndarray:
    return _harami_bull_shape(c) & c.notdoji


@_pattern("harami_bear", "Harami de vânzare", -1, 2)
def _harami_bear(c: _Bars) -> np.ndarray:
    return _harami_bear_shape(c) & c.notdoji


@_pattern("harami_cross_bull", "Harami cross de cumpărare", 1, 2)
def _harami_cross_bull(c: _Bars) -> np.ndarray:
    return _harami_bull_shape(c) & c.doji


@_pattern("harami_cross_bear", "Harami cross de vânzare", -1, 2)
def _harami_cross_bear(c: _Bars) -> np.ndarray:
    return _harami_bear_shape(c) & c.doji


@_pattern("piercing", "Linia de penetrare", 1, 2)
def _piercing(c: _Bars) -> np.ndarray:
    return (c.bear1 & c.long1 & c.bull & (c.O < c.C1) & (c.C > c.C1 + 0.5 * c.B1) & (c.C < c.O1)
            & c.down2)


@_pattern("dark_cloud", "Nor întunecat", -1, 2)
def _dark_cloud(c: _Bars) -> np.ndarray:
    return (c.bull1 & c.long1 & c.bear & (c.O > c.C1) & (c.C < c.C1 - 0.5 * c.B1) & (c.C > c.O1)
            & c.up2)


@_pattern("tweezer_bottom", "Pensetă la bază", 1, 2)
def _tweezer_bottom(c: _Bars) -> np.ndarray:
    return c.eq(c.L, c.L1) & c.bear1 & c.bull & c.down2


@_pattern("tweezer_top", "Pensetă la vârf", -1, 2)
def _tweezer_top(c: _Bars) -> np.ndarray:
    return c.eq(c.H, c.H1) & c.bull1 & c.bear & c.up2


@_pattern("kicker_bull", "Kicker de cumpărare", 1, 2)
def _kicker_bull(c: _Bars) -> np.ndarray:
    return c.bear1 & c.long1 & c.bull & c.long & (c.O > c.O1) & (c.L > c.C1)


@_pattern("kicker_bear", "Kicker de vânzare", -1, 2)
def _kicker_bear(c: _Bars) -> np.ndarray:
    return c.bull1 & c.long1 & c.bear & c.long & (c.O < c.O1) & (c.H < c.C1)


@_pattern("matching_low", "Minime egale", 1, 2)
def _matching_low(c: _Bars) -> np.ndarray:
    return c.bear1 & c.long1 & c.bear & c.eq(c.C, c.C1) & c.down2


@_pattern("counterattack_bull", "Contraatac de cumpărare", 1, 2)
def _counterattack_bull(c: _Bars) -> np.ndarray:
    return c.bear1 & c.long1 & c.bull & c.long & c.eq(c.C, c.C1) & c.down2


@_pattern("counterattack_bear", "Contraatac de vânzare", -1, 2)
def _counterattack_bear(c: _Bars) -> np.ndarray:
    return c.bull1 & c.long1 & c.bear & c.long & c.eq(c.C, c.C1) & c.up2


@_pattern("on_neck", "On-neck", -1, 2)
def _on_neck(c: _Bars) -> np.ndarray:
    return c.bear1 & c.long1 & c.bull & (c.O < c.L1) & c.eq(c.C, c.L1) & c.down2


@_pattern("in_neck", "In-neck", -1, 2)
def _in_neck(c: _Bars) -> np.ndarray:
    return (c.bear1 & c.long1 & c.bull & (c.O < c.L1) & (c.C >= c.C1)
            & (c.C <= c.C1 + 0.05 * c.avgR) & c.down2)


@_pattern("thrusting", "Thrusting", -1, 2)
def _thrusting(c: _Bars) -> np.ndarray:
    return (c.bear1 & c.long1 & c.bull & (c.O < c.L1) & (c.C > c.C1 + 0.05 * c.avgR)
            & (c.C < c.C1 + 0.5 * c.B1) & c.down2)


@_pattern("homing_pigeon", "Porumbelul călător", 1, 2)
def _homing_pigeon(c: _Bars) -> np.ndarray:
    return c.bear1 & c.long1 & c.bear & c.short & (c.O < c.O1) & (c.C > c.C1) & c.down2


@_pattern("separating_lines_bull", "Linii separate de cumpărare", 1, 2)
def _separating_lines_bull(c: _Bars) -> np.ndarray:
    return c.bear1 & c.bull & c.long & c.eq(c.O, c.O1) & c.tiny(c.LS) & c.up2


@_pattern("separating_lines_bear", "Linii separate de vânzare", -1, 2)
def _separating_lines_bear(c: _Bars) -> np.ndarray:
    return c.bull1 & c.bear & c.long & c.eq(c.O, c.O1) & c.tiny(c.US) & c.down2


# --- three candles -----------------------------------------------------------------------------

def _morning_star_shape(c: _Bars) -> np.ndarray:
    """Long bear, a short star gapped below its close, a bull closing past the midpoint of the long bear."""
    return (c.bear2 & c.long2 & c.short1 & (np.maximum(c.O1, c.C1) <= c.C2) & c.bull
            & (c.C > c.C2 + 0.5 * c.B2) & c.down3)


def _evening_star_shape(c: _Bars) -> np.ndarray:
    return (c.bull2 & c.long2 & c.short1 & (np.minimum(c.O1, c.C1) >= c.C2) & c.bear
            & (c.C < c.C2 - 0.5 * c.B2) & c.up3)


@_pattern("morning_star", "Steaua dimineții", 1, 3)
def _morning_star(c: _Bars) -> np.ndarray:
    return _morning_star_shape(c) & c.notdoji1


@_pattern("evening_star", "Steaua serii", -1, 3)
def _evening_star(c: _Bars) -> np.ndarray:
    return _evening_star_shape(c) & c.notdoji1


@_pattern("morning_doji_star", "Steaua doji a dimineții", 1, 3)
def _morning_doji_star(c: _Bars) -> np.ndarray:
    return _morning_star_shape(c) & c.doji1


@_pattern("evening_doji_star", "Steaua doji a serii", -1, 3)
def _evening_doji_star(c: _Bars) -> np.ndarray:
    return _evening_star_shape(c) & c.doji1


@_pattern("abandoned_baby_bull", "Copilul abandonat (cumpărare)", 1, 3)
def _abandoned_baby_bull(c: _Bars) -> np.ndarray:
    return (c.bear2 & c.long2 & c.doji1 & (c.H1 < c.L2) & c.bull & (c.L > c.H1)
            & (c.C > c.C2 + 0.3 * c.B2))


@_pattern("abandoned_baby_bear", "Copilul abandonat (vânzare)", -1, 3)
def _abandoned_baby_bear(c: _Bars) -> np.ndarray:
    return (c.bull2 & c.long2 & c.doji1 & (c.L1 > c.H2) & c.bear & (c.H < c.L1)
            & (c.C < c.C2 - 0.3 * c.B2))


def _three_white_soldiers_shape(c: _Bars) -> np.ndarray:
    soldier = c.bull & (c.B >= 0.75 * c.avgB) & (c.US <= 0.3 * c.B)
    return (soldier & _shift(soldier, 1) & _shift(soldier, 2)
            & (c.C2 < c.C1) & (c.C1 < c.C)
            & (c.O1 > c.O2) & (c.O1 <= c.C2) & (c.O > c.O1) & (c.O <= c.C1))


@_pattern("three_white_soldiers", "Trei soldați albi", 1, 3)
def _three_white_soldiers(c: _Bars) -> np.ndarray:
    return _three_white_soldiers_shape(c) & c.down3


def _three_black_crows_shape(c: _Bars) -> np.ndarray:
    crow = c.bear & (c.B >= 0.75 * c.avgB) & (c.LS <= 0.3 * c.B)
    return (crow & _shift(crow, 1) & _shift(crow, 2)
            & (c.C2 > c.C1) & (c.C1 > c.C)
            & (c.O1 < c.O2) & (c.O1 >= c.C2) & (c.O < c.O1) & (c.O >= c.C1))


@_pattern("three_black_crows", "Trei ciori negre", -1, 3)
def _three_black_crows(c: _Bars) -> np.ndarray:
    return _three_black_crows_shape(c) & c.up3


@_pattern("three_inside_up", "Trei în interior, în sus", 1, 3)
def _three_inside_up(c: _Bars) -> np.ndarray:
    return _shift(_harami_bull(c), 1) & c.bull & (c.C > c.O2)


@_pattern("three_inside_down", "Trei în interior, în jos", -1, 3)
def _three_inside_down(c: _Bars) -> np.ndarray:
    return _shift(_harami_bear(c), 1) & c.bear & (c.C < c.O2)


@_pattern("three_outside_up", "Trei în exterior, în sus", 1, 3)
def _three_outside_up(c: _Bars) -> np.ndarray:
    return _shift(_engulfing_bull(c), 1) & c.bull & (c.C > c.C1)


@_pattern("three_outside_down", "Trei în exterior, în jos", -1, 3)
def _three_outside_down(c: _Bars) -> np.ndarray:
    return _shift(_engulfing_bear(c), 1) & c.bear & (c.C < c.C1)


@_pattern("three_stars_south", "Trei stele în sud", 1, 3)
def _three_stars_south(c: _Bars) -> np.ndarray:
    return (c.bear2 & c.long2 & (c.LS2 >= c.B2) & c.bear1 & (c.B1 < c.B2) & (c.L1 > c.L2)
            & c.bear & c.tiny(c.US) & c.tiny(c.LS) & (c.H <= c.H1) & (c.L >= c.L1) & c.down3)


@_pattern("tasuki_gap_up", "Tasuki gap ascendent", 1, 3)
def _tasuki_gap_up(c: _Bars) -> np.ndarray:
    return (c.bull2 & c.bull1 & (c.L1 > c.H2) & c.bear & (c.O < c.C1) & (c.O > c.O1)
            & (c.C < c.L1) & (c.C > c.H2) & c.up3)


@_pattern("tasuki_gap_down", "Tasuki gap descendent", -1, 3)
def _tasuki_gap_down(c: _Bars) -> np.ndarray:
    return (c.bear2 & c.bear1 & (c.H1 < c.L2) & c.bull & (c.O > c.C1) & (c.O < c.O1)
            & (c.C > c.H1) & (c.C < c.L2) & c.down3)


@_pattern("stick_sandwich", "Sandviș", 1, 3)
def _stick_sandwich(c: _Bars) -> np.ndarray:
    return c.bear2 & c.bull1 & (c.L1 > c.C2) & c.bear & c.eq(c.C, c.C2) & c.down3


@_pattern("advance_block", "Bloc de avans", -1, 3)
def _advance_block(c: _Bars) -> np.ndarray:
    return (c.bull2 & c.bull1 & c.bull & (c.C2 < c.C1) & (c.C1 < c.C)
            & (c.B < c.B1) & (c.B1 < c.B2) & (c.US > c.US2) & c.up3)


@_pattern("deliberation", "Deliberare", -1, 3)
def _deliberation(c: _Bars) -> np.ndarray:
    return (c.bull2 & c.long2 & c.bull1 & c.long1 & c.bull & c.short
            & (c.O >= c.C1 - 0.05 * c.avgR) & c.up3)


@_pattern("unique_three_river", "Trei râuri unic", 1, 3)
def _unique_three_river(c: _Bars) -> np.ndarray:
    return (c.bear2 & c.long2 & c.bear1 & (c.L1 < c.L2) & (c.LS1 >= c.B1)
            & (np.maximum(c.O1, c.C1) <= c.O2) & c.bull & c.short & (c.C < c.C1) & c.down3)


@_pattern("identical_three_crows", "Trei ciori identice", -1, 3)
def _identical_three_crows(c: _Bars) -> np.ndarray:
    return _three_black_crows_shape(c) & c.eq(c.O1, c.C2) & c.eq(c.O, c.C1) & c.up3


@_pattern("tri_star_bull", "Tri-star de cumpărare", 1, 3)
def _tri_star_bull(c: _Bars) -> np.ndarray:
    star_top = np.maximum(c.O1, c.C1)
    return (c.doji2 & c.doji1 & c.doji & (star_top < np.minimum(c.O2, c.C2))
            & (star_top < np.minimum(c.O, c.C)) & c.down3)


@_pattern("tri_star_bear", "Tri-star de vânzare", -1, 3)
def _tri_star_bear(c: _Bars) -> np.ndarray:
    star_bottom = np.minimum(c.O1, c.C1)
    return (c.doji2 & c.doji1 & c.doji & (star_bottom > np.maximum(c.O2, c.C2))
            & (star_bottom > np.maximum(c.O, c.C)) & c.up3)


# --- five candles ------------------------------------------------------------------------------

def _inside_first_bar(c: _Bars, k: int) -> np.ndarray:
    """Bar i-k is short and stays within the range of the first bar of the five (bar i-4)."""
    return c.at("short", k) & (c.at("H", k) <= c.H4) & (c.at("L", k) >= c.L4)


@_pattern("rising_three", "Trei metode ascendente", 1, 5)
def _rising_three(c: _Bars) -> np.ndarray:
    return (c.bull4 & c.long4 & _inside_first_bar(c, 3) & _inside_first_bar(c, 2) & _inside_first_bar(c, 1)
            & c.bull & c.long & (c.C > c.C4) & c.up5)


@_pattern("falling_three", "Trei metode descendente", -1, 5)
def _falling_three(c: _Bars) -> np.ndarray:
    return (c.bear4 & c.long4 & _inside_first_bar(c, 3) & _inside_first_bar(c, 2) & _inside_first_bar(c, 1)
            & c.bear & c.long & (c.C < c.C4) & c.down5)


@_pattern("mat_hold", "Mat hold", 1, 5)
def _mat_hold(c: _Bars) -> np.ndarray:
    return (c.bull4 & c.long4 & (np.minimum(c.O3, c.C3) > c.C4) & c.short3 & c.short2 & c.short1
            & (np.minimum(np.minimum(c.L3, c.L2), c.L1) > c.O4)
            & c.bull & (c.C > np.maximum(np.maximum(c.H3, c.H2), c.H1)) & c.up5)


@_pattern("ladder_bottom", "Scara de jos", 1, 5)
def _ladder_bottom(c: _Bars) -> np.ndarray:
    return (c.bear4 & c.bear3 & c.bear2 & (c.O4 > c.O3) & (c.O3 > c.O2) & (c.C4 > c.C3) & (c.C3 > c.C2)
            & c.bear1 & (c.US1 >= c.B1) & c.bull & (c.O > c.O1) & (c.C > c.H1) & c.down5)


def detect_all(df: pd.DataFrame) -> pd.DataFrame:
    """bool columns `cdl_<id>`, True on the LAST bar of the pattern. Same index as `df`; needs the columns
    open/high/low/close."""
    bars = _Bars(df)
    found = {f"cdl_{pid}": np.asarray(rule(bars), dtype=bool) for pid, rule in _RULES.items()}
    return pd.DataFrame(found, index=df.index)
