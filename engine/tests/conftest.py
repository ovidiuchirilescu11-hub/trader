"""Shared by all tests: synthetic OHLCV builders, an environment without cloud settings, and node for the tests that run
the app's own JS."""
from __future__ import annotations

import os
import shutil

import numpy as np
import pandas as pd
import pytest

# What sends trader.store.from_env() to Cloudflare KV (the three CF variables) or makes it refuse local files
# (GITHUB_ACTIONS=true, which GitHub sets in every job, the ci workflow's test run included)
CLOUD_ENV_VARS = ("GITHUB_ACTIONS", "CF_ACCOUNT_ID", "KV_NAMESPACE_ID", "CLOUDFLARE_API_TOKEN")


def pytest_configure(config):
    """Clears the cloud settings once for the whole run, before collection.

    Module code run at collection and session-, module- or class-scoped fixtures all come before no_cloud_env, so
    without this they would still see what the runner exports.
    """
    for name in CLOUD_ENV_VARS:
        os.environ.pop(name, None)


@pytest.fixture(autouse=True)
def no_cloud_env(monkeypatch):
    """Every test starts as on a laptop without Cloudflare settings, wherever the suite runs.

    A test that needs any of these variables sets it itself (see set_cf_env in test_store.py), and monkeypatch undoes
    that after the test. This fixture also clears what a class- or module-scoped fixture sets (see ambient_env there).
    """
    for name in CLOUD_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def require_node() -> str:
    """The node executable, for a test that runs the app's own JS from web/lib (positions.js, format.js) to compare the
    engine with it. Without node such a test is skipped on a laptop but fails in CI (GitHub sets CI=true), where a skip
    would quietly drop the one check that the engine still matches the app."""
    node = shutil.which("node")
    if node is None:
        missing = "node is not installed: this check runs the app's own JS from web/lib"
        if os.environ.get("CI", "").strip().lower() in ("true", "1"):
            pytest.fail(missing)
        pytest.skip(missing)
    return node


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
