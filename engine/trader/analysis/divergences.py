"""Divergences between price swings and oscillators (RSI 14, MACD histogram, OBV).

Two *consecutive* pivots of the same kind (lows with lows, highs with highs, ordered by position) that are
``min_gap``..``max_gap`` bars apart are compared with the oscillator read at the two pivot bars:

* regular bullish - price makes a lower low,  the oscillator a higher low   (RSI, MACD histogram, OBV)
* regular bearish - price makes a higher high, the oscillator a lower high  (RSI, MACD histogram, OBV)
* hidden bullish  - price makes a higher low,  the oscillator a lower low   (RSI only)
* hidden bearish  - price makes a lower high,  the oscillator a higher high (RSI only)

Prices must differ strictly. The RSI (regular and hidden) must differ by at least ``min_rsi_delta`` points, 2 by
default: a smaller difference cannot be seen on a chart, so "RSI made a higher low" would not be true to the
eye. The MACD histogram and OBV only have to differ strictly. A NaN anywhere gives no signal. OBV needs no
special case for a market without volume: it is then a constant, and a constant is never strictly higher or
lower than itself.

No lookahead: a flag sits on the bar where the second pivot becomes known (its ``known_pos``). Both oscillator
readings are at bars <= that bar, and pivots that are not known inside the frame are ignored.

``pivots`` come from ``known_pivots`` on the same bars as ``df_ind`` (a pivot's ``pos`` is the integer row of
the frame, as for ``iloc``), and ``df_ind`` is the output of ``indicators.compute_all``. The pivots are
checked, and ValueError is raised unless every pivot has 0 <= pos <= known_pos and, within a kind, known_pos
never decreases as pos increases (``known_pivots`` gives known_pos = pos + k). The second rule is what makes
"consecutive" mean the same at every bar: the pivots known at bar t are always the first ones in position
order, so a pivot confirmed later can never change a pairing that was already made.
"""
from __future__ import annotations

from typing import NamedTuple

import numpy as np
import pandas as pd

from trader.analysis.pivots import Pivot

__all__ = ["divergences", "latest_divergences"]


class _Rule(NamedTuple):
    column: str       # name of the output column
    osc: str          # oscillator, as reported by latest_divergences
    source: str       # indicator column the oscillator is read from
    pivot_kind: str   # "L" compares lows, "H" compares highs
    price_dir: int    # +1 / -1: the second pivot lies higher / lower than the first
    osc_dir: int      # the same for the oscillator


# The order is the order of the output columns.
_RULES = (
    _Rule("div_rsi_bull", "rsi", "rsi14", "L", -1, +1),
    _Rule("div_rsi_bear", "rsi", "rsi14", "H", +1, -1),
    _Rule("div_rsi_hbull", "rsi", "rsi14", "L", +1, -1),
    _Rule("div_rsi_hbear", "rsi", "rsi14", "H", -1, +1),
    _Rule("div_macd_bull", "macd", "macd_hist", "L", -1, +1),
    _Rule("div_macd_bear", "macd", "macd_hist", "H", +1, -1),
    _Rule("div_obv_bull", "obv", "obv", "L", -1, +1),
    _Rule("div_obv_bear", "obv", "obv", "H", +1, -1),
)
_SOURCES = tuple(dict.fromkeys(rule.source for rule in _RULES))


class _Found(NamedTuple):
    rank: int       # position of the rule in _RULES, i.e. of its column in the output
    rule: _Rule
    first: Pivot
    second: Pivot
    bar: int        # integer position of the bar where the divergence is known


def _swings_by_kind(pivots: list[Pivot]) -> dict[str, list[Pivot]]:
    """Pivot lows and pivot highs, each ordered by position, after checking the preconditions."""
    pivots = list(pivots)
    for p in pivots:
        if p.pos < 0 or p.known_pos < p.pos:
            raise ValueError(f"malformed pivot {p}: expected 0 <= pos <= known_pos")
    swings: dict[str, list[Pivot]] = {}
    for kind in ("L", "H"):
        swings[kind] = sorted((p for p in pivots if p.kind == kind), key=lambda p: (p.pos, p.known_pos))
        for first, second in zip(swings[kind], swings[kind][1:]):
            if second.known_pos < first.known_pos:
                raise ValueError("known_pos must not decrease as pos increases within a kind: "
                                 f"{first}, then {second}")
    return swings


def _find(df_ind: pd.DataFrame, pivots: list[Pivot], min_gap: int, max_gap: int,
          min_rsi_delta: float) -> list[_Found]:
    missing = [c for c in _SOURCES if c not in df_ind.columns]
    if missing:
        raise KeyError(f"divergences need the indicator columns {missing}; build the frame with compute_all()")
    n = len(df_ind)
    values = {c: df_ind[c].to_numpy(dtype=float) for c in _SOURCES}
    found: list[_Found] = []
    for pivot_kind, swings in _swings_by_kind(pivots).items():
        known = [p for p in swings if p.known_pos < n]               # the others are not known inside the frame
        for first, second in zip(known, known[1:]):
            if not min_gap <= second.pos - first.pos <= max_gap:
                continue
            price_move = second.price - first.price
            for rank, rule in enumerate(_RULES):
                if rule.pivot_kind != pivot_kind:
                    continue
                osc = values[rule.source]
                osc_move = (osc[second.pos] - osc[first.pos]) * rule.osc_dir
                least = min_rsi_delta if rule.osc == "rsi" else 0.0
                # written as "> 0" and ">=" so that a NaN price or oscillator value never passes
                if price_move * rule.price_dir > 0 and osc_move > 0 and osc_move >= least:
                    found.append(_Found(rank, rule, first, second, second.known_pos))
    return found


def divergences(df_ind: pd.DataFrame, pivots: list[Pivot], min_gap: int = 5, max_gap: int = 60,
                min_rsi_delta: float = 2.0) -> pd.DataFrame:
    """Boolean frame (index of `df_ind`), one column per kind of divergence:

    div_rsi_bull div_rsi_bear div_rsi_hbull div_rsi_hbear div_macd_bull div_macd_bear div_obv_bull div_obv_bear

    A column is True on the bar where the second pivot of the pair becomes known (its ``known_pos``). The RSI
    columns need the RSI of the two pivots to differ by at least `min_rsi_delta` points (0 switches that off;
    the RSI must still differ).

    Raises ValueError unless every pivot has 0 <= pos <= known_pos and, within a kind, known_pos never decreases
    as pos increases (true for `known_pivots`). Pivots with known_pos beyond the last bar are ignored.
    """
    flags = {rule.column: np.zeros(len(df_ind), dtype=bool) for rule in _RULES}
    for d in _find(df_ind, pivots, min_gap, max_gap, min_rsi_delta):
        flags[d.rule.column][d.bar] = True
    return pd.DataFrame(flags, index=df_ind.index)


def latest_divergences(df_ind: pd.DataFrame, pivots: list[Pivot], last_n: int = 3, min_gap: int = 5,
                       max_gap: int = 60, min_rsi_delta: float = 2.0) -> list[dict]:
    """The most recent divergences, for drawing: at most `last_n` dicts, oldest first.

    Each is {'kind' (the column of `divergences`), 'osc' ('rsi' | 'macd' | 'obv'), 'a_pos', 'a_price',
    'b_pos', 'b_price'} for the first and second pivot (integer position, pivot price). "Most recent" is by
    the bar where the second pivot became known; divergences on the same bar come out in the order of the
    columns of `divergences` (a bar that is both a pivot high and a pivot low can carry bullish and bearish
    ones). The gap limits, `min_rsi_delta` and the pivot checks are the same as in `divergences`.
    """
    if last_n <= 0:
        return []
    found = sorted(_find(df_ind, pivots, min_gap, max_gap, min_rsi_delta),
                   key=lambda d: (d.bar, d.rank, d.second.pos, d.first.pos))
    return [{"kind": d.rule.column, "osc": d.rule.osc,
             "a_pos": int(d.first.pos), "a_price": float(d.first.price),
             "b_pos": int(d.second.pos), "b_price": float(d.second.price)} for d in found[-last_n:]]
