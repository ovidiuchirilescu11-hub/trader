"""Synthetic OHLCV builders shared by all tests."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def make_ohlcv(n: int = 600, seed: int = 0, drift: float = 0.0003, vol: float = 0.015,
               start: str = "2022-01-03", base: float = 100.0) -> pd.DataFrame:
    """Random-walk daily bars on business days."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n)
    rets = rng.normal(drift, vol, n)
    close = base * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[base], close[:-1]]) * (1 + rng.normal(0, vol / 4, n))
    hi = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    lo = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    volume = rng.integers(1_000_000, 3_000_000, n).astype(float)
    return pd.DataFrame({"open": open_, "high": hi, "low": lo, "close": close, "volume": volume}, index=idx)


def frame_from_rows(rows: list[tuple[float, float, float, float]], start: str = "2023-01-02",
                    volume: float = 1_000_000.0) -> pd.DataFrame:
    """Rows of (open, high, low, close) -> OHLCV frame on business days."""
    idx = pd.bdate_range(start, periods=len(rows))
    a = np.array(rows, dtype=float)
    return pd.DataFrame({"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3],
                         "volume": np.full(len(rows), volume)}, index=idx)


def trend_rows(n: int, start: float, step: float, wick: float = 0.3) -> list[tuple]:
    """n candles drifting by `step` per bar (negative = downtrend); body = |step|, in the trend direction."""
    rows, p = [], start
    for _ in range(n):
        o = p
        c = p + step
        rows.append((o, max(o, c) + wick, min(o, c) - wick, c))
        p = c
    return rows


@pytest.fixture
def ohlcv():
    return make_ohlcv()
