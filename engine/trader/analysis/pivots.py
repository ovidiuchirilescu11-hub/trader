"""Swing pivots. A pivot high at bar i is the strict maximum of high over [i-k, i+k]
(ties: the first occurrence wins). It is only *known* at bar i+k, and every consumer
must respect `known_pos`."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Pivot:
    pos: int          # integer position of the pivot bar
    known_pos: int    # first bar at which the pivot is confirmed (pos + k)
    price: float
    kind: str         # "H" or "L"


def _extrema(values: np.ndarray, k: int, find_max: bool) -> list[int]:
    out = []
    for i in range(k, len(values) - k):
        v = values[i]
        if np.isnan(v):
            continue
        window = values[i - k:i + k + 1]
        target = np.nanmax(window) if find_max else np.nanmin(window)
        if v == target and int(np.argmax(window == target)) == k:
            out.append(i)
    return out


def known_pivots(df: pd.DataFrame, k: int = 5) -> list[Pivot]:
    """All pivots of the frame, sorted by pos. Only pivots with pos <= len-1-k exist."""
    hi = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    piv = [Pivot(i, i + k, float(hi[i]), "H") for i in _extrema(hi, k, True)]
    piv += [Pivot(i, i + k, float(lo[i]), "L") for i in _extrema(lo, k, False)]
    return sorted(piv, key=lambda p: (p.pos, p.kind))


def pivots_known_by(pivots: list[Pivot], t: int) -> list[Pivot]:
    return [p for p in pivots if p.known_pos <= t]
