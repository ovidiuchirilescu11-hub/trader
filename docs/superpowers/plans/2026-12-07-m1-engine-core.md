# M1 Engine Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Python analysis engine `trader`. It fetches daily prices for the universe, computes every analysis family, validates each signal on history, and produces a consultant verdict and plan per instrument. It writes the static JSON the web app will read.

**Architecture:** A pure-function analysis library (indicators, candles, pivots, levels, structure, figures, divergences) feeds a signal registry. A two-pass deep job computes raw per-instrument signal statistics (pass 1, multiprocessing), pools them by asset class, then runs the consultant with shrunk statistics (pass 2) and writes `web/data/latest.json` + `web/data/inst/<slug>.json`.

**Tech Stack:** Python 3.12–3.14, numpy, pandas (2.2+ and 3.x compatible: no chained assignment, no `inplace=`), yfinance, pyarrow, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-trader-design.md` (sections 4–8, 10 data files).

## Conventions (apply to every task)

- Repo root: `%USERPROFILE%\Desktop\TRADER` (Git Bash: `~/Desktop/TRADER`). Python: `.venv/Scripts/python.exe` (created in Task 1). Run tests from the repo root: `.venv/Scripts/python.exe -m pytest engine/tests -q`.
- OHLCV frame: `pandas.DataFrame` with float64 columns `open, high, low, close, volume`. The index is a `DatetimeIndex`: daily frames are tz-naive, normalized to midnight, sorted ascending and unique; intraday frames are tz-aware UTC. Missing volume is 0.0.
- No lookahead: a value at bar `t` may only use rows `<= t`. Pivot-based facts become known `k` bars after the pivot.
- Romanian user-facing strings use correct diacritics (ș ț with comma below). Identifiers and comments are in English.
- Every function that returns per-bar results returns objects aligned to the input index.
- Commit after each task: `git add <files> && git commit -m "<type>: <msg>"` with the trailer line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (use `git commit -F` with a message file or a heredoc).

## File map

```
engine/pyproject.toml                 package metadata + deps
engine/trader/__init__.py             version
engine/trader/config.py               constants and paths
engine/trader/analysis/__init__.py
engine/trader/analysis/indicators.py  Task 2
engine/trader/analysis/candles.py     Task 3
engine/trader/analysis/pivots.py      Task 1 (shared by 4-7)
engine/trader/analysis/levels.py      Task 4
engine/trader/analysis/structure.py   Task 5
engine/trader/analysis/figures.py     Task 6
engine/trader/analysis/divergences.py Task 7
engine/trader/universe.py             Task 8 (+ universe_fallback.json)
engine/trader/data/__init__.py
engine/trader/data/prices.py          Task 9
engine/trader/analysis/signals.py     Task 10
engine/trader/validation.py           Task 11
engine/trader/consultant.py           Task 12
engine/trader/pipeline.py             Task 13 (per-instrument analysis, both passes)
engine/trader/output.py               Task 13
engine/trader/jobs.py                 Task 13
engine/tests/conftest.py              Task 1 (synthetic data helpers)
engine/tests/test_*.py                one per module
```

---

### Task 1: Scaffolding, config, shared pivots, test helpers

**Files:**
- Create: `engine/pyproject.toml`, `engine/trader/__init__.py`, `engine/trader/config.py`, `engine/trader/analysis/__init__.py`, `engine/trader/data/__init__.py`, `engine/trader/analysis/pivots.py`, `engine/tests/conftest.py`, `engine/tests/test_pivots.py`

- [ ] **Step 1: Create the venv and package files**

```bash
cd ~/Desktop/TRADER
py -3.14 -m venv .venv
```

`engine/pyproject.toml`:
```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "trader"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "numpy>=1.26",
  "pandas>=2.2",
  "yfinance>=0.2.50",
  "pyarrow>=15",
  "requests>=2.31",
  "feedparser>=6.0",
]

[project.optional-dependencies]
dev = ["pytest>=8"]

[tool.setuptools.packages.find]
include = ["trader*"]

[tool.setuptools.package-data]
trader = ["*.json", "knowledge/*.json"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`engine/trader/__init__.py`:
```python
"""TRADER analysis engine."""
__version__ = "0.1.0"
```

`engine/trader/analysis/__init__.py` and `engine/trader/data/__init__.py`: empty files.

`engine/trader/config.py`:
```python
"""Central constants. Thresholds referenced by the spec live here so they can be tuned in one place."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # repo root (TRADER/)
VAR = Path(os.environ.get("TRADER_VAR", ROOT / "var"))
CACHE_DAILY = VAR / "cache" / "daily"
CACHE_INTRADAY = VAR / "cache" / "intraday"
WEB_DATA = Path(os.environ.get("TRADER_WEB_DATA", ROOT / "web" / "data"))
TZ_DISPLAY = "Europe/Bucharest"

HISTORY_YEARS = 5
MIN_BARS_FULL = 250            # below this: chart only, no verdict
PIVOT_K_DAILY = 5              # pivot half-window; pivots known k bars later
HORIZONS = (5, 10, 20)         # forward-return horizons (trading days)
PRIMARY_H = 10
SHRINK_K = 20                  # pseudo-count toward the class pool
SCORE_SCALE = 0.06             # absolute tanh scale; tuned once (Task 14)
BUY_SCORE = 65
SELL_SCORE = 35
MIN_RR_T1 = 1.5
RELIABILITY = {"credibil": 1.0, "slab": 0.5, "zgomot": 0.15}
FAMILY_CAP = 1.5               # family sum capped at 1.5 x its largest |member|
WEEKLY_WITH = 1.15
WEEKLY_AGAINST = 0.7
LIQ_MIN = {"stock_us": 5e6, "stock_eu": 2e6, "stock_ro": 2e5, "etf": 2e5}   # EUR/USD/EUR(RO converted) median 20d traded value
TOP_N = 50
```

- [ ] **Step 2: Install in editable mode**

Run:
```bash
.venv/Scripts/python.exe -m pip install -q --disable-pip-version-check -e "engine[dev]"
.venv/Scripts/python.exe -c "import trader, pandas, numpy, yfinance; print(trader.__version__, pandas.__version__)"
```
Expected: `0.1.0 <pandas version>`

- [ ] **Step 3: Write test helpers** in `engine/tests/conftest.py`:

```python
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
        hi = max(o, c) + wick
        lo = min(o, c) - wick
        rows.append((o, hi, lo, c))
        p = c
    return rows


@pytest.fixture
def ohlcv():
    return make_ohlcv()
```

- [ ] **Step 4: Write the failing pivots test** `engine/tests/test_pivots.py`:

```python
import numpy as np
import pandas as pd

from conftest import frame_from_rows, make_ohlcv
from trader.analysis.pivots import Pivot, known_pivots, pivots_known_by


def zigzag_frame():
    # highs peak at bar 5 (value 20) and bar 15 (value 22); lows trough at bar 10 (value 5)
    highs = [10, 11, 12, 13, 14, 20, 14, 13, 12, 11, 9, 11, 12, 13, 14, 22, 14, 13, 12, 11, 10, 10, 10]
    lows = [h - 3 for h in highs]
    lows[10] = 5
    rows = [(h - 1, h, l, h - 1.5) for h, l in zip(highs, lows)]
    return frame_from_rows(rows)


def test_known_pivots_finds_peaks_and_troughs_with_known_delay():
    df = zigzag_frame()
    piv = known_pivots(df, k=3)
    highs = [p for p in piv if p.kind == "H"]
    lows = [p for p in piv if p.kind == "L"]
    assert [p.pos for p in highs] == [5, 15]
    assert [p.price for p in highs] == [20, 22]
    assert 10 in [p.pos for p in lows]
    assert all(p.known_pos == p.pos + 3 for p in piv)
    assert isinstance(highs[0], Pivot)


def test_pivots_known_by_respects_delay():
    df = zigzag_frame()
    piv = known_pivots(df, k=3)
    assert [p.pos for p in pivots_known_by(piv, 7) if p.kind == "H"] == []   # bar 5 known at 8
    assert [p.pos for p in pivots_known_by(piv, 8) if p.kind == "H"] == [5]


def test_no_pivot_in_last_k_bars():
    df = make_ohlcv(200, seed=3)
    piv = known_pivots(df, k=5)
    assert all(p.pos <= len(df) - 1 - 5 for p in piv)
```

- [ ] **Step 5: Run it to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest engine/tests/test_pivots.py -q`
Expected: FAIL (`ModuleNotFoundError: trader.analysis.pivots`)

- [ ] **Step 6: Implement** `engine/trader/analysis/pivots.py`:

```python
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
    n = len(values)
    for i in range(k, n - k):
        window = values[i - k:i + k + 1]
        v = values[i]
        if np.isnan(v):
            continue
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
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest engine/tests/test_pivots.py -q`
Expected: `3 passed`

- [ ] **Step 8: Commit**

```bash
git add engine/pyproject.toml engine/trader engine/tests
git commit -F- <<'EOF'
feat(engine): scaffold package, config, pivots, test helpers

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 2: Indicator library

**Files:**
- Create: `engine/trader/analysis/indicators.py`
- Test: `engine/tests/test_indicators.py`

Contract: every function takes Series/DataFrame and returns Series (or a tuple of Series) aligned to the input. `compute_all(df) -> DataFrame` returns a copy of `df` with these columns added (exact names; other modules depend on them):

`sma20 sma50 sma200 ema9 ema10 ema20 ema21 ema50 ema200 macd macd_signal macd_hist adx pdi ndi psar psar_dir st st_dir ich_tenkan ich_kijun ich_a ich_b ich_top ich_bot aroon_up aroon_down vi_plus vi_minus lr_slope20 rsi14 stoch_k stoch_d stochrsi_k stochrsi_d willr14 cci20 roc10 mom10 uo ao trix15 trix_signal kst kst_signal atr14 atr_pct bb_mid bb_up bb_lo bb_pctb bb_width kc_mid kc_up kc_lo dc_up dc_lo dc_mid hv20 obv ad cmf20 mfi14 rvol20 vol_sma20 vwmacd vwmacd_signal traded_value_med20`

Formulas (Wilder smoothing `rma(x,n) = x.ewm(alpha=1/n, adjust=False).mean()`; `ema(x,n) = x.ewm(span=n, adjust=False).mean()`):
- MACD: `macd = ema12 - ema26`, `macd_signal = ema(macd, 9)`, `macd_hist = macd - macd_signal`.
- RSI 14: `delta = close.diff()`, `gain = rma(delta.clip(lower=0), 14)`, `loss = rma((-delta).clip(lower=0), 14)`, `rsi = 100 - 100/(1 + gain/loss)`. When loss is 0, rsi = 100.
- ATR 14: `tr = max(high-low, |high-prev_close|, |low-prev_close|)`, `atr = rma(tr, 14)`, `atr_pct = atr/close*100`.
- ADX 14: `up = high.diff()`, `dn = -low.diff()`, `+dm = up if (up>dn and up>0) else 0`, `-dm = dn if (dn>up and dn>0) else 0`, `pdi = 100*rma(+dm,14)/atr`, `ndi = 100*rma(-dm,14)/atr`, `dx = 100*|pdi-ndi|/(pdi+ndi)`, `adx = rma(dx,14)`.
- Stochastic 14/3/3: `raw = 100*(close-ll14)/(hh14-ll14)`, `stoch_k = sma(raw,3)`, `stoch_d = sma(stoch_k,3)`.
- Stoch RSI 14: `r = rsi14`, `srsi = (r - min14(r))/(max14(r)-min14(r))*100`, `stochrsi_k = sma(srsi,3)`, `stochrsi_d = sma(stochrsi_k,3)`.
- Williams %R 14: `-100*(hh14-close)/(hh14-ll14)`.
- CCI 20: `tp=(h+l+c)/3`, `(tp - sma(tp,20)) / (0.015 * mean_abs_dev(tp,20))`, where mean_abs_dev = `tp.rolling(20).apply(lambda x: np.mean(np.abs(x - x.mean())), raw=True)`.
- ROC 10: `100*(close/close.shift(10)-1)`; MOM 10: `close - close.shift(10)`.
- Ultimate Oscillator (7,14,28): `bp = close - min(low, prev_close)`, `tr = max(high, prev_close) - min(low, prev_close)`, `avg_n = sum(bp,n)/sum(tr,n)`, `uo = 100*(4*avg7 + 2*avg14 + avg28)/7`.
- Awesome Oscillator: `sma(median,5) - sma(median,34)`, where median = (h+l)/2.
- TRIX 15: `e3 = ema(ema(ema(close,15),15),15)`, `trix = 100*e3.pct_change()`, `trix_signal = ema(trix, 9)`.
- KST: `rcma1 = sma(roc10,10)`, `rcma2 = sma(roc15,10)`, `rcma3 = sma(roc20,10)`, `rcma4 = sma(roc30,15)`, `kst = rcma1 + 2*rcma2 + 3*rcma3 + 4*rcma4`, `kst_signal = sma(kst,9)`.
- Parabolic SAR (0.02 step, 0.2 max): the standard iterative algorithm, returning `psar` and `psar_dir` (+1 when SAR is below price). Implement as a loop over numpy arrays.
- SuperTrend (10,3): `hl2=(h+l)/2`, `atr10 = rma(tr,10)`, `basic_up = hl2 + 3*atr10`, `basic_dn = hl2 - 3*atr10`. Final bands are carried with the standard rules (upper band can only decrease while close stays below it, lower band can only increase while close stays above it). `st_dir` flips to +1 when close > previous final upper and to -1 when close < previous final lower. `st` = the lower band when dir=+1, otherwise the upper band. Loop implementation.
- Ichimoku: `tenkan = (hh9+ll9)/2`, `kijun = (hh26+ll26)/2`, `raw_a = (tenkan+kijun)/2`, `raw_b = (hh52+ll52)/2`, `ich_a = raw_a.shift(26)`, `ich_b = raw_b.shift(26)`, `ich_top = max(ich_a, ich_b)`, `ich_bot = min(ich_a, ich_b)` (the cloud displayed at bar t, built from past data only). No Chikou column.
- Aroon 25: `aroon_up = 100*(25 - bars_since_25bar_high)/25`, where bars_since is computed over a window of 26 values; `aroon_down` likewise from lows.
- Vortex 14: `vm+ = |high - prev_low|`, `vm- = |low - prev_high|`, `vi_plus = sum14(vm+)/sum14(tr)`, `vi_minus = sum14(vm-)/sum14(tr)`.
- Linear-regression slope 20 of close, normalized: `slope / close * 100` (percent per bar). Use `np.polyfit` over rolling windows via a vectorized closed form: for x=0..19, `slope = (n*Σxy - Σx*Σy)/(n*Σx² - (Σx)²)`.
- Bollinger 20/2: `bb_mid = sma20`, `bb_up/lo = mid ± 2*std(20, ddof=0)`, `bb_pctb = (close-lo)/(up-lo)`, `bb_width = (up-lo)/mid`.
- Keltner 20: `kc_mid = ema20`, `kc_up/lo = mid ± 2*atr(20 via rma)`.
- Donchian 20: `dc_up = high.rolling(20).max()`, `dc_lo = low.rolling(20).min()`, `dc_mid` = their average. Note: breakout signals compare close to `dc_up.shift(1)`.
- HV 20: `log(close).diff().rolling(20).std() * sqrt(252) * 100`.
- OBV: `cumsum(sign(close.diff()) * volume)` with the first value 0. A/D: `mfm = ((c-l)-(h-c))/(h-l)` (0 when h==l), `ad = cumsum(mfm*volume)`. CMF 20: `sum20(mfm*vol)/sum20(vol)`. MFI 14: as in BTCSemnal (typical price money flow; positive when tp > prev tp).
- `vol_sma20 = sma(volume,20)`, `rvol20 = volume / vol_sma20.shift(1)` (compared to the *previous* 20 days).
- VW-MACD: `vwma12 = sum12(c*v)/sum12(v)`, `vwma26` likewise, `vwmacd = vwma12 - vwma26`, `vwmacd_signal = ema(vwmacd, 9)`. When volume is all zeros, fill with NaN.
- `traded_value_med20 = (close*volume).rolling(20).median()`.
- Replace ±inf with NaN everywhere at the end.

- [ ] **Step 1: Write the failing tests** `engine/tests/test_indicators.py`:

```python
import numpy as np
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader.analysis import indicators as ind

EXPECTED = ("sma20 sma50 sma200 ema9 ema10 ema20 ema21 ema50 ema200 macd macd_signal macd_hist adx pdi ndi "
            "psar psar_dir st st_dir ich_tenkan ich_kijun ich_a ich_b ich_top ich_bot aroon_up aroon_down "
            "vi_plus vi_minus lr_slope20 rsi14 stoch_k stoch_d stochrsi_k stochrsi_d willr14 cci20 roc10 mom10 "
            "uo ao trix15 trix_signal kst kst_signal atr14 atr_pct bb_mid bb_up bb_lo bb_pctb bb_width kc_mid "
            "kc_up kc_lo dc_up dc_lo dc_mid hv20 obv ad cmf20 mfi14 rvol20 vol_sma20 vwmacd vwmacd_signal "
            "traded_value_med20").split()


def test_compute_all_has_every_column_and_keeps_index():
    df = make_ohlcv(400)
    out = ind.compute_all(df)
    missing = [c for c in EXPECTED if c not in out.columns]
    assert missing == []
    assert out.index.equals(df.index)
    assert not np.isinf(out[EXPECTED].to_numpy(dtype=float)).any()


def test_rsi_bounds_and_extremes():
    up = pd.Series(np.arange(1, 101, dtype=float))
    assert ind.rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(100, 0, -1, dtype=float))
    assert ind.rsi(down, 14).iloc[-1] == pytest.approx(0.0, abs=1e-9)
    r = ind.rsi(make_ohlcv(300)["close"], 14).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_rsi_matches_hand_computed_wilder():
    close = pd.Series([44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08,
                       45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64])
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta).clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    expected = 100 - 100 / (1 + gain / loss)
    assert ind.rsi(close, 14).iloc[-1] == pytest.approx(expected.iloc[-1])


def test_atr_constant_range():
    n = 60
    df = pd.DataFrame({"open": [10.0] * n, "high": [11.0] * n, "low": [9.0] * n, "close": [10.0] * n,
                       "volume": [1.0] * n}, index=pd.bdate_range("2024-01-01", periods=n))
    assert ind.atr(df, 14).iloc[-1] == pytest.approx(2.0)


def test_macd_relationship():
    out = ind.compute_all(make_ohlcv(300))
    diff = (out["macd"] - out["macd_signal"] - out["macd_hist"]).abs().max()
    assert diff < 1e-9


def test_supertrend_flips_with_trend():
    up = make_ohlcv(200, seed=1, drift=0.01, vol=0.005)
    out = ind.compute_all(up)
    assert out["st_dir"].iloc[-1] == 1
    assert (out["st"].iloc[-20:] < out["close"].iloc[-20:]).all()
    down = make_ohlcv(200, seed=1, drift=-0.01, vol=0.005)
    assert ind.compute_all(down)["st_dir"].iloc[-1] == -1


def test_psar_below_price_in_uptrend():
    out = ind.compute_all(make_ohlcv(200, seed=2, drift=0.01, vol=0.004))
    assert out["psar_dir"].iloc[-1] == 1
    assert out["psar"].iloc[-1] < out["low"].iloc[-1]


def test_ichimoku_cloud_uses_only_past():
    df = make_ohlcv(300, seed=4)
    full = ind.compute_all(df)
    cut = ind.compute_all(df.iloc[:200])
    for col in ["ich_a", "ich_b", "ich_top", "ich_bot", "ich_tenkan", "ich_kijun"]:
        assert full[col].iloc[199] == pytest.approx(cut[col].iloc[199], nan_ok=True)


def test_no_indicator_uses_future_bars():
    df = make_ohlcv(320, seed=5)
    full = ind.compute_all(df)
    cut = ind.compute_all(df.iloc[:260])
    a = full.iloc[259][EXPECTED].astype(float)
    b = cut.iloc[259][EXPECTED].astype(float)
    pd.testing.assert_series_equal(a, b, check_names=False, rtol=1e-9, atol=1e-9)


def test_rvol_and_traded_value():
    df = make_ohlcv(100)
    df.loc[df.index[-1], "volume"] = df["volume"].iloc[-21:-1].mean() * 3
    out = ind.compute_all(df)
    assert out["rvol20"].iloc[-1] == pytest.approx(3.0, rel=1e-6)
    assert out["traded_value_med20"].iloc[-1] > 0


def test_bollinger_pctb():
    out = ind.compute_all(make_ohlcv(200))
    row = out.iloc[-1]
    assert row.bb_pctb == pytest.approx((row.close - row.bb_lo) / (row.bb_up - row.bb_lo))
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/Scripts/python.exe -m pytest engine/tests/test_indicators.py -q`
Expected: FAIL (module missing)

- [ ] **Step 3: Implement `indicators.py`.** Expose the public helpers `sma, ema, rma, rsi(close, n), atr(df, n), true_range(df)` and the other indicator functions. `compute_all(df)` assembles all of the columns listed above, following the formulas exactly. The PSAR and SuperTrend loops operate on numpy arrays. Port `ema/rma/rsi/atr/adx/stoch/obv/mfi/bollinger` from `BTCSemnal/semnal/core.py:add_indicators` (identical formulas) and extend.

- [ ] **Step 4: Run tests**

Run: `.venv/Scripts/python.exe -m pytest engine/tests/test_indicators.py -q`
Expected: all pass.

- [ ] **Step 5: Commit** (`feat(engine): indicator library`).

---

### Task 3: Candlestick pattern detectors

**Files:**
- Create: `engine/trader/analysis/candles.py`
- Test: `engine/tests/test_candles.py`

Contract:
```python
@dataclass(frozen=True)
class PatternMeta:
    id: str
    name_ro: str
    direction: int      # +1 bullish, -1 bearish, 0 indecision
    bars: int           # pattern length

PATTERNS: dict[str, PatternMeta]          # every pattern listed below
def detect_all(df: pd.DataFrame) -> pd.DataFrame
    """bool columns `cdl_<id>`, True on the LAST bar of the pattern."""
```

Definitions. For bar `i`: `B=|C-O|`, `R=H-L`, `US=H-max(O,C)`, `LS=min(O,C)-L`, `bull=C>O`, `bear=C<O`, `mid=(O+C)/2`.
- `avgB` = mean of B over the previous 10 bars (`B.rolling(10).mean().shift(1)`), and `avgR` likewise for R.
- `long` = B ≥ avgB; `vlong` = B ≥ 1.8·avgB; `short` = B ≤ 0.6·avgB; `doji` = B ≤ 0.1·avgR; `tiny(x)` = x ≤ 0.1·avgR; `eq(a,b)` = |a−b| ≤ 0.05·avgR.
- Context: `ema10 = ema(C,10)`, `down = (C < ema10) & (C < C.shift(5))`, `up = (C > ema10) & (C > C.shift(5))`. A pattern of L bars ending at i uses `down/up` at bar `i−L` (the trend *before* the pattern).
- `x1`, `x2`, `x3`, `x4` denote the values at i−1, i−2, i−3, i−4; plain = bar i.
- Pattern names: give each `name_ro` with diacritics; the Romanian column below is that name.

| id | dir | L | name_ro | rule |
|---|---|---|---|---|
| doji | 0 | 1 | Doji | doji |
| doji_dragonfly | +1 | 1 | Doji libelulă | doji & tiny(US) & LS ≥ 0.5·R & down |
| doji_gravestone | −1 | 1 | Doji piatră funerară | doji & tiny(LS) & US ≥ 0.5·R & up |
| doji_long_legged | 0 | 1 | Doji cu picioare lungi | doji & US ≥ 0.3·R & LS ≥ 0.3·R & R ≥ avgR |
| hammer | +1 | 1 | Ciocan | short & ¬doji & LS ≥ 2·B & US ≤ max(0.1·avgR, 0.5·B) & min(O,C) ≥ L+0.6·R & down |
| hanging_man | −1 | 1 | Spânzuratul | same shape as hammer & up |
| inverted_hammer | +1 | 1 | Ciocan inversat | short & ¬doji & US ≥ 2·B & LS ≤ max(0.1·avgR, 0.5·B) & max(O,C) ≤ L+0.4·R & down |
| shooting_star | −1 | 1 | Stea căzătoare | same shape as inverted hammer & up |
| marubozu_bull | +1 | 1 | Marubozu de cumpărare | bull & long & tiny(US) & tiny(LS) |
| marubozu_bear | −1 | 1 | Marubozu de vânzare | bear & long & tiny(US) & tiny(LS) |
| spinning_top | 0 | 1 | Titirez | short & ¬doji & US > B & LS > B |
| belt_hold_bull | +1 | 1 | Belt hold de cumpărare | bull & long & tiny(LS) & down |
| belt_hold_bear | −1 | 1 | Belt hold de vânzare | bear & long & tiny(US) & up |
| high_wave | 0 | 1 | Val înalt | short & ¬doji & US ≥ 3·B & LS ≥ 3·B |
| engulfing_bull | +1 | 2 | Engulfing de cumpărare | bear1 & bull & O ≤ C1 & C ≥ O1 & B > B1 & down |
| engulfing_bear | −1 | 2 | Engulfing de vânzare | bull1 & bear & O ≥ C1 & C ≤ O1 & B > B1 & up |
| harami_bull | +1 | 2 | Harami de cumpărare | bear1 & long1 & max(O,C) ≤ O1 & min(O,C) ≥ C1 & B ≤ 0.6·B1 & ¬doji & down |
| harami_bear | −1 | 2 | Harami de vânzare | bull1 & long1 & max(O,C) ≤ C1 & min(O,C) ≥ O1 & B ≤ 0.6·B1 & ¬doji & up |
| harami_cross_bull | +1 | 2 | Harami cross de cumpărare | as harami_bull but doji |
| harami_cross_bear | −1 | 2 | Harami cross de vânzare | as harami_bear but doji |
| piercing | +1 | 2 | Linia de penetrare | bear1 & long1 & bull & O < C1 & C > C1+0.5·B1 & C < O1 & down |
| dark_cloud | −1 | 2 | Nor întunecat | bull1 & long1 & bear & O > C1 & C < C1−0.5·B1 & C > O1 & up |
| tweezer_bottom | +1 | 2 | Pensetă la bază | eq(L,L1) & bear1 & bull & down |
| tweezer_top | −1 | 2 | Pensetă la vârf | eq(H,H1) & bull1 & bear & up |
| kicker_bull | +1 | 2 | Kicker de cumpărare | bear1 & long1 & bull & long & O > O1 & L > C1 |
| kicker_bear | −1 | 2 | Kicker de vânzare | bull1 & long1 & bear & long & O < O1 & H < C1 |
| matching_low | +1 | 2 | Minime egale | bear1 & long1 & bear & eq(C,C1) & down |
| counterattack_bull | +1 | 2 | Contraatac de cumpărare | bear1 & long1 & bull & long & eq(C,C1) & down |
| counterattack_bear | −1 | 2 | Contraatac de vânzare | bull1 & long1 & bear & long & eq(C,C1) & up |
| on_neck | −1 | 2 | On-neck | bear1 & long1 & bull & O < L1 & eq(C,L1) & down |
| in_neck | −1 | 2 | In-neck | bear1 & long1 & bull & O < L1 & C ≥ C1 & C ≤ C1+0.05·avgR & down |
| thrusting | −1 | 2 | Thrusting | bear1 & long1 & bull & O < L1 & C > C1+0.05·avgR & C < C1+0.5·B1 & down |
| homing_pigeon | +1 | 2 | Porumbelul călător | bear1 & long1 & bear & short & O < O1 & C > C1 & down |
| separating_lines_bull | +1 | 2 | Linii separate de cumpărare | bear1 & bull & long & eq(O,O1) & tiny(LS) & up |
| separating_lines_bear | −1 | 2 | Linii separate de vânzare | bull1 & bear & long & eq(O,O1) & tiny(US) & down |
| morning_star | +1 | 3 | Steaua dimineții | bear2 & long2 & short1 & ¬doji1 & max(O1,C1) ≤ C2 & bull & C > C2+0.5·B2 & down |
| evening_star | −1 | 3 | Steaua serii | bull2 & long2 & short1 & ¬doji1 & min(O1,C1) ≥ C2 & bear & C < C2−0.5·B2 & up |
| morning_doji_star | +1 | 3 | Steaua doji a dimineții | as morning_star with doji1 |
| evening_doji_star | −1 | 3 | Steaua doji a serii | as evening_star with doji1 |
| abandoned_baby_bull | +1 | 3 | Copilul abandonat (cumpărare) | bear2 & long2 & doji1 & H1 < L2 & bull & L > H1 & C > C2+0.3·B2 |
| abandoned_baby_bear | −1 | 3 | Copilul abandonat (vânzare) | bull2 & long2 & doji1 & L1 > H2 & bear & H < L1 & C < C2−0.3·B2 |
| three_white_soldiers | +1 | 3 | Trei soldați albi | for k∈{i−2,i−1,i}: bull & B ≥ 0.75·avgB & US ≤ 0.3·B; C2<C1<C; O1∈(O2,C2]; O∈(O1,C1] |
| three_black_crows | −1 | 3 | Trei ciori negre | mirror: bear, LS ≤ 0.3·B, falling closes, opens inside the previous body; up |
| three_inside_up | +1 | 3 | Trei în interior, în sus | harami_bull at i−1 & bull & C > O2 |
| three_inside_down | −1 | 3 | Trei în interior, în jos | harami_bear at i−1 & bear & C < O2 |
| three_outside_up | +1 | 3 | Trei în exterior, în sus | engulfing_bull at i−1 & bull & C > C1 |
| three_outside_down | −1 | 3 | Trei în exterior, în jos | engulfing_bear at i−1 & bear & C < C1 |
| three_stars_south | +1 | 3 | Trei stele în sud | bear2 & long2 & LS2 ≥ B2 & bear1 & B1 < B2 & L1 > L2 & bear & tiny(US) & tiny(LS) & H ≤ H1 & L ≥ L1 & down |
| tasuki_gap_up | +1 | 3 | Tasuki gap ascendent | bull2 & bull1 & L1 > H2 & bear & O < C1 & O > O1 & C < L1 & C > H2 & up |
| tasuki_gap_down | −1 | 3 | Tasuki gap descendent | bear2 & bear1 & H1 < L2 & bull & O > C1 & O < O1 & C > H1 & C < L2 & down |
| stick_sandwich | +1 | 3 | Sandviș | bear2 & bull1 & L1 > C2 & bear & eq(C,C2) & down |
| advance_block | −1 | 3 | Bloc de avans | bull2 & bull1 & bull & C2<C1<C & B < B1 < B2 & US > US2 & up |
| deliberation | −1 | 3 | Deliberare | bull2 & long2 & bull1 & long1 & bull & short & O ≥ C1−0.05·avgR & up |
| unique_three_river | +1 | 3 | Trei râuri unic | bear2 & long2 & bear1 & L1 < L2 & LS1 ≥ B1 & max(O1,C1) ≤ O2 & bull & short & C < C1 & down |
| identical_three_crows | −1 | 3 | Trei ciori identice | three_black_crows shape & eq(O1,C2) & eq(O,C1) & up |
| tri_star_bull | +1 | 3 | Tri-star de cumpărare | doji2 & doji1 & doji & max(O1,C1) < min(O2,C2) & max(O1,C1) < min(O,C) & down |
| tri_star_bear | −1 | 3 | Tri-star de vânzare | doji2 & doji1 & doji & min(O1,C1) > max(O2,C2) & min(O1,C1) > max(O,C) & up |
| rising_three | +1 | 5 | Trei metode ascendente | bull4 & long4; bars i−3..i−1: short & H ≤ H4 & L ≥ L4; bull & long & C > C4; up |
| falling_three | −1 | 5 | Trei metode descendente | mirror of rising_three; down |
| mat_hold | +1 | 5 | Mat hold | bull4 & long4 & min(O3,C3) > C4 & bars i−3..i−1 short & min(L3..L1) > O4 & bull & C > max(H3,H2,H1); up |
| ladder_bottom | +1 | 5 | Scara de jos | bear4, bear3, bear2 with falling O and C; bear1 & US1 ≥ B1; bull & O > O1 & C > H1; down |

(`bull1` = bull at i−1, `long2` = long at i−2, and so on.)

- [ ] **Step 1: Write failing tests** `engine/tests/test_candles.py`:

```python
import pandas as pd
import pytest

from conftest import frame_from_rows, trend_rows
from trader.analysis.candles import PATTERNS, detect_all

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
    from conftest import make_ohlcv
    df = make_ohlcv(300, seed=7)
    full = detect_all(df)
    cut = detect_all(df.iloc[:200])
    assert set(full.columns) == {f"cdl_{k}" for k in PATTERNS}
    assert full.index.equals(df.index)
    pd.testing.assert_series_equal(full.iloc[199], cut.iloc[199], check_names=False)
```

- [ ] **Step 2: Run to verify failure.** Expected: module missing.
- [ ] **Step 3: Implement `candles.py`** following the table exactly, vectorized with numpy/pandas shifts (`s1 = s.shift(1)` and so on). NaN comparisons evaluate to False. Return a bool DataFrame (`fillna(False)`).
- [ ] **Step 4: Run tests** (`pytest engine/tests/test_candles.py -q`); all pass.
- [ ] **Step 5: Commit** (`feat(engine): candlestick pattern detectors`).

---

### Task 4: Levels (S/R zones, Fibonacci, pivot points, prior levels)

**Files:**
- Create: `engine/trader/analysis/levels.py`
- Test: `engine/tests/test_levels.py`

Contract:
```python
@dataclass
class Zone:
    low: float; high: float; touches: int; last_pos: int
    @property
    def mid(self) -> float: ...

def sr_zones(df, atr: pd.Series, pivots: list[Pivot], upto: int | None = None,
             lookback: int = 250, tol_atr: float = 0.5) -> list[Zone]
    """Cluster pivots known by `upto` (default: last bar) whose pos >= upto-lookback.
    Sort by price and merge consecutive prices within tol_atr * atr[upto].
    Zone = [min, max] of the merged prices, padded to at least 0.25*atr wide (centered).
    touches = pivot count. Return the zones sorted by low."""

def nearest(zones: list[Zone], price: float) -> tuple[Zone | None, Zone | None]
    """(support, resistance): support = the zone with the highest `high` <= price;
    resistance = the zone with the lowest `low` > price. A zone containing price counts as
    support when price >= mid, otherwise as resistance."""

@dataclass
class FibSet:
    start_pos: int; start_price: float; end_pos: int; end_price: float
    direction: int          # +1 swing up (retracements below end), -1 swing down
    levels: dict[str, float]  # "23.6","38.2","50","61.8","78.6","127.2","161.8"

def zigzag(df, atr: pd.Series, mult: float = 3.0, upto: int | None = None) -> list[tuple[int, float, str, int]]
    """Classic ZigZag on closes, starting from bar 0 with both a running max and a running min.
    A running extreme is confirmed when close moves mult*atr[j] against it at bar j (the threshold
    uses atr at that bar, never a later one). Return confirmed points (pos, price, 'H'/'L', known_pos)
    with known_pos = j <= upto (default: the last bar). Kinds alternate; the running extreme is excluded."""

def fibonacci(df, atr, upto=None) -> FibSet | None
    """The most recent COMPLETED leg = the last two confirmed zigzag points known by `upto`.
    L->H: direction +1, H->L: direction -1. None if there are fewer than 2 points.
    Retracement r (up leg): end - (end-start)*r. Extension e: end + (end-start)*(e-1), in the leg
    direction. Keys "23.6","38.2","50","61.8","78.6","127.2","161.8"."""

def pivot_points(h: float, l: float, c: float) -> dict[str, float]
    """Classic: P=(h+l+c)/3, R1=2P-l, S1=2P-h, R2=P+(h-l), S2=P-(h-l), R3=h+2(P-l), S3=l-2(h-P).
    Camarilla: R1..R4 = c + (h-l)*1.1/12, /6, /4, /2; S1..S4 = c - same. Keys 'P','R1'.. 'CR1'..'CS4'."""

def prior_levels(df: pd.DataFrame) -> dict[str, float]
    """Keys: pdh pdl pdc (previous bar), pwh pwl pwc (previous complete week), pmh pml pmc
    (previous complete month), h52 l52 (max high/min low over the previous 252 bars excluding the
    last bar), round_above, round_below (nearest 'round' numbers around the last close, step =
    10**floor(log10(price)) / 2)."""
```

- [ ] **Step 1: Failing tests** `engine/tests/test_levels.py`:

```python
import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.levels import (FibSet, Zone, fibonacci, nearest, pivot_points, prior_levels,
                                    sr_zones, zigzag)
from trader.analysis.pivots import known_pivots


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
```

- [ ] **Step 2: Run, expect failure.** **Step 3: Implement per the contract.** **Step 4: Run, all pass.** **Step 5: Commit** (`feat(engine): support/resistance, fibonacci, pivot points`).

---

### Task 5: Market structure (trend state, BOS/CHoCH, FVG, order blocks)

**Files:**
- Create: `engine/trader/analysis/structure.py`
- Test: `engine/tests/test_structure.py`

Contract:
```python
def trend_state(df_ind: pd.DataFrame, pivots: list[Pivot]) -> pd.Series
    """int8 per bar: +1 up, -1 down, 0 range. Needs columns ema20 ema50 ema200 adx (from compute_all).
    score = sign(close-ema50) + sign(ema20-ema50) + sign(ema50-ema200)
            + swing term (+1 when the last two known swing highs AND lows are both rising, -1 when both falling).
    +1 if score >= 3, -1 if score <= -3, else 0. When adx < 15, the result is 0 unless |score| == 4."""

def bos_choch(df: pd.DataFrame, pivots: list[Pivot], trend: pd.Series) -> pd.DataFrame
    """bool columns bos_up bos_down choch_up choch_down. At bar t, let SH/SL be the last known swing
    high/low (known_pos <= t-1). bos_up: close[t] > SH and close[t-1] <= SH and trend[t-1] >= 0.
    choch_up: same cross but trend[t-1] == -1. Mirror for the down events. Each swing level fires once."""

def fvg(df: pd.DataFrame) -> pd.DataFrame
    """bool fvg_up (low[t] > high[t-2]) and fvg_down (high[t] < low[t-2]); float columns
    fvg_top/fvg_bot for the gap bounds of the bar where it formed."""

def open_fvgs(df, upto=None, max_age=60) -> list[dict]
    """Unfilled gaps formed in the last max_age bars: {'pos','dir','top','bot'}. An up gap is
    filled when any later low <= bot; a down gap when any later high >= top."""

def order_blocks(df, pivots, upto=None, max_age=120) -> list[dict]
    """For each bos_up (bos_down) event at bar t, the OB is the last bearish (bullish) candle in
    [swing_pos, t-1]. {'pos','dir','top' (high),'bot' (low),'mitigated': price traded back into
    [bot, top] after t}. Return those with pos >= upto-max_age."""

def ob_retest(df, pivots) -> pd.DataFrame
    """bool ob_retest_bull: low[t] <= top of an unmitigated bullish OB formed before t and close[t] > top.
    ob_retest_bear is the mirror. Built incrementally so that only blocks known by t are used."""
```

- [ ] **Step 1: Failing tests** `engine/tests/test_structure.py`:

```python
import numpy as np
import pandas as pd

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.pivots import known_pivots
from trader.analysis.structure import bos_choch, fvg, open_fvgs, order_blocks, trend_state


def stair_up(n_steps=8):
    """Up legs of green candles and pull-backs of red candles, each step 5 points higher."""
    rows, p = [], 100.0
    for _ in range(n_steps):
        for q in np.linspace(p, p + 10, 6):
            rows.append((q - 0.3, q + 0.4, q - 0.4, q))     # bullish
        for q in np.linspace(p + 10, p + 5, 4):
            rows.append((q + 0.3, q + 0.4, q - 0.4, q))     # bearish
        p += 5
    return frame_from_rows(rows)


def test_trend_state_up_on_staircase():
    df = stair_up()
    di = ind.compute_all(df)
    ts = trend_state(di, known_pivots(df, k=2))
    assert ts.iloc[-1] == 1
    down = frame_from_rows([(o, h, l, c) for (o, h, l, c, _v) in reversed(list(df.itertuples(index=False, name=None)))])
    dd = ind.compute_all(down)
    assert trend_state(dd, known_pivots(down, k=2)).iloc[-1] == -1


def test_bos_up_fires_on_breaking_last_swing_high():
    df = stair_up()
    di = ind.compute_all(df)
    piv = known_pivots(df, k=2)
    ts = trend_state(di, piv)
    ev = bos_choch(df, piv, ts)
    assert ev["bos_up"].sum() >= 3
    assert not ev["bos_down"].iloc[-10:].any()


def test_fvg_detection():
    rows = [(100, 101, 99, 100.5), (101, 106, 100.8, 105.5), (106, 108, 103, 107)]   # low[2]=103 > high[0]=101
    df = frame_from_rows(rows)
    f = fvg(df)
    assert bool(f["fvg_up"].iloc[2])
    assert f["fvg_bot"].iloc[2] == 101 and f["fvg_top"].iloc[2] == 103
    assert open_fvgs(df)[0]["dir"] == 1


def test_order_blocks_have_bounds():
    df = stair_up()
    obs = order_blocks(df, known_pivots(df, k=2))
    assert obs and all(o["top"] >= o["bot"] for o in obs)


def test_structure_no_lookahead():
    df = make_ohlcv(300, seed=9, vol=0.02)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=5)
    full = bos_choch(df, piv, trend_state(di, piv))
    dc = df.iloc[:220]
    dic = ind.compute_all(dc)
    pc = known_pivots(dc, k=5)
    cut = bos_choch(dc, pc, trend_state(dic, pc))
    pd.testing.assert_series_equal(full.iloc[219], cut.iloc[219], check_names=False)
```

- [ ] **Step 2: Run, expect failure.** **Step 3: Implement per the contract.** **Step 4: Run, all pass.** **Step 5: Commit** (`feat(engine): market structure`).

---

### Task 6: Chart figures

**Files:**
- Create: `engine/trader/analysis/figures.py`
- Test: `engine/tests/test_figures.py`

Contract:
```python
@dataclass
class Figure:
    kind: str            # double_top double_bottom tri_asc tri_desc tri_sym rect flag_bull flag_bear hs_top hs_bottom
    direction: int       # expected breakout direction (+1/-1); tri_sym/rect get the break direction once confirmed (0 while forming)
    state: str           # "forming" | "confirmed" | "failed"
    points: list[tuple[int, float]]      # key pivot (pos, price) for drawing
    neckline: tuple[int, float, int, float] | None
    target: float | None                 # measured move
    confirmed_pos: int | None
    name_ro: str

FIGURE_NAMES_RO = {"double_top": "Dublu vârf", "double_bottom": "Dublu fund", "tri_asc": "Triunghi ascendent",
    "tri_desc": "Triunghi descendent", "tri_sym": "Triunghi simetric", "rect": "Dreptunghi (consolidare)",
    "flag_bull": "Steag de cumpărare", "flag_bear": "Steag de vânzare", "hs_top": "Cap și umeri",
    "hs_bottom": "Cap și umeri inversat"}

def detect_figures(df, atr: pd.Series, pivots: list[Pivot], upto: int | None = None, lookback: int = 120) -> list[Figure]
def figure_signals(df, atr, pivots) -> pd.DataFrame
    """bool columns fig_<kind>_up / fig_<kind>_down for the confirmation bar of each figure
    (e.g. fig_double_bottom_up, fig_tri_sym_up, fig_tri_sym_down, fig_hs_top_down).
    Computed incrementally: for each bar t, only pivots known by t; a figure confirms at the first
    close beyond its neckline/boundary after it is complete."""
```

Rules (A = ATR at the evaluation bar; known pivots only):
- **double_bottom:** two known lows L1, L2 with |L1−L2| ≤ 0.6·A, 8–60 bars apart, and a known high H between them with H − max(L1,L2) ≥ 2·A. Neckline = H (horizontal). Confirm: close > H. Target = H + (H − min(L1,L2)). Fail: close < min(L1,L2) − 0.5·A before confirmation. **double_top** is the mirror.
- **Triangles:** take the last ≥ 2 known highs and ≥ 2 known lows within `lookback`, fit lines (least squares on (pos, price)), slopes normalized per bar by A.
  - tri_asc: |slope_high| ≤ 0.05·A and slope_low ≥ 0.1·A.
  - tri_desc: slope_high ≤ −0.1·A and |slope_low| ≤ 0.05·A.
  - tri_sym: slope_high ≤ −0.05·A and slope_low ≥ 0.05·A.
  - All need converging lines whose width at the last pivot is less than 60% of the width at the first pivot.
  - Confirm up: close > the upper line value at t. Confirm down: close < the lower line value.
  - Target = breakout price ± the triangle's initial width.
- **rect:** upper/lower lines with |slope| ≤ 0.05·A, ≥ 2 touches each, width between 2·A and 8·A. Confirm on a close outside. Target = ± width.
- **flag_bull:** an impulse of ≥ 3·A over ≤ 10 bars ending at a known high, then 5–20 bars whose highs and lows regress down (both slopes ≤ 0) within a channel narrower than 50% of the impulse. Confirm: close > channel top. Target = breakout + impulse height. **flag_bear** is the mirror.
- **hs_top:** known highs LS, Head, RS with Head > max(LS,RS) + 0.5·A and |LS−RS| ≤ 1.0·A, plus the two known lows between them forming the neckline. Confirm: close < the neckline at t. Target = neckline − (Head − neckline). **hs_bottom** is the mirror.

- [ ] **Step 1: Failing tests** `engine/tests/test_figures.py`:

```python
import numpy as np

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.figures import detect_figures, figure_signals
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
```

- [ ] **Step 2–5:** run → fail, implement, run → pass, commit (`feat(engine): chart figure detection`).

---

### Task 7: Divergences

**Files:**
- Create: `engine/trader/analysis/divergences.py`
- Test: `engine/tests/test_divergences.py`

Contract:
```python
def divergences(df_ind: pd.DataFrame, pivots: list[Pivot], min_gap: int = 5, max_gap: int = 60) -> pd.DataFrame
    """bool columns div_rsi_bull div_rsi_bear div_rsi_hbull div_rsi_hbear div_macd_bull div_macd_bear
    div_obv_bull div_obv_bear, True at the bar where the SECOND pivot becomes known (known_pos).
    For consecutive known lows L1 (pos a) and L2 (pos b) with min_gap <= b-a <= max_gap:
      regular bullish: price L2 < L1 and osc[b] > osc[a]; hidden bullish: price L2 > L1 and osc[b] < osc[a].
    For consecutive known highs H1 and H2: regular bearish when price H2 > H1 and osc[b] < osc[a];
    hidden bearish when price H2 < H1 and osc[b] > osc[a].
    Oscillators: rsi14, macd_hist, obv (OBV only regular)."""

def latest_divergences(df_ind, pivots, last_n: int = 3) -> list[dict]
    """For drawing: {'kind','osc','a_pos','a_price','b_pos','b_price'} for the most recent ones."""
```

- [ ] **Step 1: Failing tests** `engine/tests/test_divergences.py`:

```python
import numpy as np
import pandas as pd

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.divergences import divergences, latest_divergences
from trader.analysis.pivots import known_pivots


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
```

- [ ] **Step 2–5:** run → fail, implement, run → pass, commit (`feat(engine): divergences`).

---

### Task 8: Universe

**Files:**
- Create: `engine/trader/universe.py`, `engine/trader/universe_fallback.json`, `engine/trader/universe_static.json`
- Test: `engine/tests/test_universe.py`

Contract:
```python
@dataclass(frozen=True)
class Instrument:
    symbol: str; name: str; cls: str; exchange: str; currency: str; country: str; tradable: bool

CLASSES = ("stock_us", "stock_eu", "stock_ro", "etf", "index", "commodity", "forex", "crypto")
def static_instruments() -> list[Instrument]          # ETFs, indices, commodities, forex, crypto from universe_static.json
def fetch_index_members() -> list[Instrument]          # Wikipedia scrapes (network)
def build_universe(online: bool = True) -> list[Instrument]
    """Dedupe by symbol (first wins); online failure -> universe_fallback.json members + static."""
def load_universe(mode: str = "full") -> list[Instrument]
    """'full' = var/universe.json if fresher than 30 days, else build_universe() and save;
       'mini' = the 40 symbols in MINI (offline, from static + a hardcoded stock list);
       'fx_crypto' = classes crypto, forex, commodity."""
def slug(symbol: str) -> str    # '^GSPC'->'IDX_GSPC', 'GC=F'->'GC_F', 'EURUSD=X'->'EURUSD_X'
MINI: list[str]
```

- `universe_static.json` lists every non-stock instrument from spec §4, with Romanian display names:
  - ETFs: VWCE.DE "Vanguard FTSE All-World", CSPX.L "iShares Core S&P 500", EUNL.DE "iShares Core MSCI World", SXR8.DE "iShares Core S&P 500 (Xetra)", IS3N.DE "iShares Core MSCI EM IMI", 4GLD.DE "Xetra-Gold (aur fizic)", EQQQ.DE "Invesco Nasdaq-100", plus ~53 more well-known UCITS tickers (sectors, countries, bonds, silver); each verified by fetching ≥ 250 daily bars in Step 5.
  - Indices: "S&P 500", "Nasdaq 100", "Dow Jones", "Russell 2000", "VIX (frica pieței)", "DAX", "CAC 40", "FTSE 100", "Euro Stoxx 50", "Nikkei 225", "Hang Seng", "Randament obligațiuni SUA 10 ani", "Indicele dolarului".
  - Commodities: "Aur", "Argint", "Platină", "Cupru", "Petrol WTI", "Petrol Brent", "Gaze naturale", "Porumb", "Grâu", "Soia", "Cafea", "Cacao", "Zahăr".
  - Forex: EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, USDCAD, NZDUSD, EURGBP, EURJPY, EURCHF, GBPJPY, EURRON, USDRON, EURPLN, EURSEK, EURNOK, USDTRY, USDCNH, EURHUF, EURCZK as `=X`.
  - Crypto: the 40 largest by market cap that Yahoo serves as `-USD`.
  - `tradable`: false for index/forex/commodity futures, true for ETFs/ETCs, stocks and crypto.
- Wikipedia sources (`pandas.read_html` with a browser User-Agent via urllib; take the table with a ticker/symbol column):
  - S&P 500 `List_of_S%26P_500_companies` (Symbol, Security)
  - S&P 400 `List_of_S%26P_400_companies`
  - S&P 600 `List_of_S%26P_600_companies`
  - DAX `DAX` → `.DE`
  - MDAX `MDAX` → `.DE`
  - CAC 40 `CAC_40` → `.PA`
  - FTSE 100 `FTSE_100_Index` → `.L` (strip trailing dots)
  - AEX `AEX_index` → `.AS`
  - IBEX 35 `IBEX_35` → `.MC`
  - FTSE MIB `FTSE_MIB` → `.MI`
  - SMI `Swiss_Market_Index` → `.SW`
  - OMXS30 `OMX_Stockholm_30` → `.ST`
  - WIG20 `WIG20` → `.WA`
  - BET `BET_index` (ro or en page) → `.RO`

  Normalize tickers: uppercase, `.`→`-` for US, and do not double existing suffixes. For each index, keep what parses; log failures.
- `universe_fallback.json` is a snapshot of `fetch_index_members()` saved in Step 5, committed so offline runs work.

- [ ] **Step 1: Failing tests** `engine/tests/test_universe.py`:

```python
from trader.universe import CLASSES, MINI, Instrument, load_universe, slug, static_instruments


def test_slug_rules():
    assert slug("^GSPC") == "IDX_GSPC"
    assert slug("GC=F") == "GC_F"
    assert slug("EURUSD=X") == "EURUSD_X"
    assert slug("SAP.DE") == "SAP.DE"
    assert slug("BTC-USD") == "BTC-USD"


def test_static_instruments_cover_classes():
    st = static_instruments()
    classes = {i.cls for i in st}
    assert {"etf", "index", "commodity", "forex", "crypto"} <= classes
    assert all(isinstance(i, Instrument) and i.cls in CLASSES for i in st)
    assert len({i.symbol for i in st}) == len(st)
    gold = [i for i in st if i.symbol == "GC=F"][0]
    assert gold.name == "Aur" and gold.tradable is False


def test_mini_universe_offline():
    mini = load_universe("mini")
    assert len(mini) == len(MINI) == 40
    assert {i.cls for i in mini} >= {"stock_us", "stock_eu", "etf", "index", "commodity", "forex", "crypto"}


def test_fallback_has_many_stocks():
    from trader.universe import build_universe
    u = build_universe(online=False)
    assert sum(1 for i in u if i.cls.startswith("stock_")) > 1200
```

- [ ] **Step 2:** run → fail.
- [ ] **Step 3:** Implement `universe.py` and `universe_static.json`.
- [ ] **Step 4:** Generate `universe_fallback.json` online, so the online path gets exercised:

```bash
.venv/Scripts/python.exe -c "from trader.universe import fetch_index_members; import json,dataclasses; m=fetch_index_members(); print(len(m)); json.dump([dataclasses.asdict(i) for i in m], open('engine/trader/universe_fallback.json','w',encoding='utf-8'), ensure_ascii=False, indent=0)"
```
Expected: prints > 1500.
- [ ] **Step 5:** Verify the static list with a quick yfinance check (≥ 250 bars each). Remove symbols that fail.
- [ ] **Step 6:** Run tests and commit (`feat(engine): universe`).

---

### Task 9: Price data (download + parquet cache)

**Files:**
- Create: `engine/trader/data/prices.py`
- Test: `engine/tests/test_prices.py`

Contract:
```python
class PriceStore:
    def __init__(self, cache_dir: Path = config.CACHE_DAILY, downloader=None): ...
        # downloader(symbols: list[str], start: str | None, period: str | None, interval: str) -> dict[str, DataFrame]
        # default = yf_download (below); tests inject a fake
    def daily(self, symbols: list[str], refresh: bool = True) -> dict[str, pd.DataFrame]
        """Load parquet cache; if refresh, download (cached last date - 10 days) .. today for cached symbols
        and HISTORY_YEARS for uncached ones; merge (new rows win), drop NaN/<=0 close, save. Return
        only symbols with >= 1 row. self.errors: dict[symbol, str] for failures."""
    def intraday(self, symbols: list[str], interval: str = "15m", period: str = "5d") -> dict[str, pd.DataFrame]
        """No cache; tz-aware UTC index."""

def yf_download(symbols, start=None, period=None, interval="1d") -> dict[str, pd.DataFrame]
    """yfinance.download in batches of 100 (group_by='ticker', auto_adjust=True, threads=True,
    progress=False). Before the first call: yf.set_tz_cache_location(tempfile.mkdtemp()).
    Normalize columns to lowercase open/high/low/close/volume and the index: daily -> tz-naive
    midnight (tz_localize(None) after converting from the exchange tz, then normalize). Retry each
    batch up to 3 times (sleep 2,4,8 s). Then retry missing symbols one by one once.
    Symbols with no data are absent from the result."""

def clean(df: pd.DataFrame) -> pd.DataFrame
    """Sort, drop duplicate index (keep last), drop rows with NaN/<=0 close, fill NaN volume with 0,
    fix high/low so that high >= max(open, close) and low <= min(open, close)."""
```

- [ ] **Step 1: Failing tests** `engine/tests/test_prices.py`:

```python
import pandas as pd

from conftest import make_ohlcv
from trader.data.prices import PriceStore, clean


class FakeDL:
    def __init__(self, frames):
        self.frames, self.calls = frames, []

    def __call__(self, symbols, start=None, period=None, interval="1d"):
        self.calls.append((tuple(symbols), start, period, interval))
        return {s: self.frames[s] for s in symbols if s in self.frames}


def test_clean_fixes_bad_rows():
    df = make_ohlcv(10)
    df.iloc[3, df.columns.get_loc("close")] = 0
    df.iloc[4, df.columns.get_loc("high")] = df["low"].iloc[4] - 1
    out = clean(df)
    assert len(out) == 9
    assert (out["high"] >= out[["open", "close"]].max(axis=1)).all()


def test_daily_caches_and_merges(tmp_path):
    full = make_ohlcv(300)
    dl = FakeDL({"AAA": full.iloc[:250]})
    store = PriceStore(tmp_path, downloader=dl)
    first = store.daily(["AAA"])
    assert len(first["AAA"]) == 250
    assert (tmp_path / "AAA.parquet").exists()
    dl.frames["AAA"] = full.iloc[240:]
    second = PriceStore(tmp_path, downloader=dl).daily(["AAA"])
    assert len(second["AAA"]) == 300
    assert dl.calls[-1][1] is not None          # incremental: uses a start date


def test_missing_symbol_recorded(tmp_path):
    store = PriceStore(tmp_path, downloader=FakeDL({}))
    out = store.daily(["NOPE"])
    assert out == {} and "NOPE" in store.errors
```

- [ ] **Step 2–4:** run → fail, implement, run → pass. Parquet file names use `slug(symbol)`.
- [ ] **Step 5: Live smoke test.** The marker `-m live` is skipped unless `TRADER_LIVE=1`. Add `engine/tests/test_prices_live.py`:

```python
import os
import pytest
from trader.data.prices import PriceStore

pytestmark = pytest.mark.skipif(os.environ.get("TRADER_LIVE") != "1", reason="network")


def test_live_daily(tmp_path):
    out = PriceStore(tmp_path).daily(["AAPL", "SAP.DE", "BTC-USD", "EURUSD=X", "GC=F", "TLV.RO"])
    assert set(out) == {"AAPL", "SAP.DE", "BTC-USD", "EURUSD=X", "GC=F", "TLV.RO"}
    assert all(len(v) > 1000 for v in out.values())
```

Run: `TRADER_LIVE=1 .venv/Scripts/python.exe -m pytest engine/tests/test_prices_live.py -q`. Expected: pass.
- [ ] **Step 6:** Commit (`feat(engine): price store with parquet cache`).

---

### Amendments from reviews (binding for Tasks 10–13)

- **Indicator warm-up.** `indicators.WARMUP[col]` gives the bars after which each column is unbiased (ema200 needs about 461), and `indicators.warmup_of(cols)` returns the largest of them.
  - `warmup_of` raises KeyError for unknown names. Raw OHLCV names count as 0.
  - Task 10's `evaluate()` must force every signal to False before its warm-up.
  - Each Signal records its indicator columns in `inputs: tuple[str, ...]` and its other dependencies in `min_warmup: int = 0`. Examples:
    - candles need about 20 bars of trend context;
    - structure needs the `trend_state` warm-up of 200;
    - pivot-based modules need their pivot window.
  - The effective warm-up is `max(warmup_of(inputs), min_warmup)`. Add a test that no signal fires before its warm-up.
  - SuperTrend `st_dir` is NaN wherever `st` is NaN.
  - Task 11/13 compute baselines and statistics only from bar `warmup_of(all indicator columns used)` (about 461) onward.
  - The consultant treats ema200-based signals as unavailable when the series is shorter than 461 + 20 bars.
- **Validation contract (Task 11 v3).**
  - `Baseline` has `down` (required) and `add()`. `RawStats` has:
    - `n_thin`, the greedy count of non-overlapping occurrences;
    - `exp_wins`, which is n × the instrument's own up-rate (or strict down-rate for bearish) at that horizon.
    
    Both fields are additive across instruments.
  - The signature is `shrink(raw, pool, base, horizon, direction, k)`. It shrinks toward `base_rate + pool_edge`, where pool_edge = (pool.wins − pool.exp_wins)/pool.n.
    - This is the occurrence-weighted mean of per-instrument edges.
    - Neither instrument drift nor state signals that cluster on rising instruments can leak into the prior.
    - A never-fired signal gets exactly pool_edge.
  - The t standard error uses n_thin. Labels need n_thin ≥ CREDIBLE_N_EFF (10). The thresholds `CREDIBLE_N_EFF`, `CREDIBLE_T` and `WEAK_T` live in config.
  - The t test is deliberately conservative for interleaved and dense signals (sd(t) ≈ 0.55 at 10% iid density). That is multiple-testing protection across ~130 signals. Do not "fix" it with nested variances.
  - Task 13 pools RawStats per (class, signal, horizon), starting each pool from `RawStats.zero()`. `exp_wins` is a required field.
  - An instrument without a baseline borrows the class rate, pool.exp_wins/pool.n.
  - Task 13 shrinks each instrument toward a leave-one-out pool, i.e. the class pool minus the instrument's own RawStats (stats are additive). Otherwise small classes (forex, index, etf, BVB) count an instrument's own record twice.
  - `SignalStats.n_eff` now means `n_thin`. `defaultdict(RawStats)` no longer works, so pools use `RawStats.zero()`.
  - Known limit: runs of exactly h+1 bars can push the t test to about 3.5% false positives at t ≥ 2. This only matters for fixed-window state signals. The exact fix is a triangular-kernel n_eff; add it only if such signals are added.
  - Tests in Tasks 12 and 13 that build stats by hand must set `down`, `n_thin` and `exp_wins`. A RawStats with n_thin = 0 can never be credibil.
- **Candles.** doji requires R > 0, so flat O=H=L=C bars never fire. three_white_soldiers requires the downtrend context at i−3. Nested patterns fire together; the consultant's per-family cap already absorbs that.
- **Data.** The price store keeps a re-adjustment guard and a canary probe. Futures in cents report currency "USX". The crypto list excludes exchange tokens.
- **Unfinished daily bars (pipeline).** The cache keeps today's bar as Yahoo returns it, which is partial while a market is open. Task 13 adds a pure helper `closed_daily(df, inst, now_utc) -> DataFrame` that drops the last bar when its session is not over, using a session table:
  - **stocks/ETFs:** drop today's bar (exchange-local date) until the exchange close + 15 min. Closes in exchange time: US 16:00 America/New_York, XETRA 17:30 Europe/Berlin, Euronext 17:30 Europe/Paris, LSE 16:30 Europe/London, SIX 17:30 Europe/Zurich, Stockholm 17:30, Warsaw 17:00, Milan/Madrid 17:30, BVB 17:45 Europe/Bucharest.
  - **crypto:** drop the bar dated the current UTC date.
  - **forex:** drop the bar dated the current London date.
  - **CME/NYMEX/COMEX/ICE futures:** drop today's bar until 17:00 America/Chicago.
  - **indices:** use the home exchange.

  Signals and statistics use only closed bars. The UI may still show the live last price (from the radar). The same helper also feeds the staleness rule (spec §5).

  **Where it lives.** The M3 Task 6 fix round already adds this helper as `engine/trader/sessions.py`, with its own tests; the paper ledger needs it too. Task 13 imports it and does not write a second copy. So merge m3-t6 into m1-engine before Task 13 starts.
- **Levels v2 (from the Task 4 review).**
  - `sr_zones(max_width_atr=1.0)` caps zone width.
  - `fib_from_points(points)` builds the per-bar Fibonacci. Task 10 runs `zigzag` once and, per bar t, uses the points with known_pos ≤ t (bisect). Never call `fibonacci()` per bar, which is O(n²).
  - `prior_levels(df, as_of="next")` is used for display and planning.
  - Zigzag uses best-since-swing seeding. Do not assume classic seeding.
  - A price inside the lower half of a zone counts as "resistance" with low ≤ close. The consultant then gets rr1 ≤ 0 and downgrades to AȘTEAPTĂ ("prea aproape de rezistență"), which is intended.
  - Round numbers use step = 10ⁿ/10 for a leading 1, else 10ⁿ/2 (138.4 → 130/140).
  - Task 13 passes `round_step=0.01` for forex pairs below 20 and `1.0` for pairs above 20.
  - h52/l52 cover the 365 calendar days up to the last bar.
- **Figures v2 (from the Task 6 review).**
  - Rectangles must be parallel, with end-width ratio within [CONVERGE, 1/CONVERGE].
  - Flags and rectangles use envelope-shifted lines for the width test, the breakout and the drawing.
  - `Figure.line2` is the lower boundary (neckline = upper) for triangles, rectangles and flags. The JSON gets `line2: [t0, p0, t1, p1] | null`.
  - `inst_payload` shows `display_figures(figs, n=3, now=last_pos)`. This replaces the older "last 3 in the window" rule.
    - Spans end at each figure's last point or confirmation.
    - Ranking: active confirmed (last 2 bars) > forming > older confirmed > failed, then most recent.
    - For triangles, rectangles and flags, `neckline` is always the upper line, so a downward breakout is drawn on `line2`.
  - The consultant counts at most ONE figure signal per direction per bar, the one with the largest |contribution|. Two figures on the same pivots (inverse H&S + ascending triangle) must not double the vote.
- **Structure v2 (from the Task 5 review).**
  - `trend_state(..., warmup=200)` returns 0 for the first 200 bars.
  - `ob_retest(..., max_age=120)` ignores order blocks older than 120 bars at the retest.
  - `fvg(df, atr, min_size_atr=0.25)` and `open_fvgs(..., atr)` drop gaps smaller than 0.25 × ATR. Task 10 always passes `atr14`.
  - A `trend` Series passed in must share df's index.
  - Task 10's `build_frame` passes `atr=frame["atr14"]` to `fvg`/`open_fvgs`, and passes the frame's `trend` column to `order_blocks`/`ob_retest`.
  - Task 13's weekly trend calls `trend_state(..., warmup=60)`, matching its own 60-weekly-bar threshold. With the default of 200, any frame shorter than ~4 years would always read 0.
- **Signal registry (from the Task 10 reviews).** These replace the Task 10 rows and notes they name. The module docstring of `signals.py` states the same rules.
  - fib_bounce / fib_reject fire on the bar that turns at a level that held, not on the bar that falls (rises) onto it, and not on a bar that comes back over a level the price had lost.
    - cond[t]: fib_dir == +1 and, for some level in {38.2, 50, 61.8}, `low ≤ level + 0.25·atr`, `close > level` and `max(close[t−5..t−1]) > level` (the level held: one of the 5 closes before was above it), with the close in the upper half of a real range: `close − low ≥ 0.5·(high − low)` and `high > low`.
    - fib_bounce[t] = cond[t] and cond was False on bars t−5..t−1, so a price that hovers on a level fires once. Effective warm-up: atr14's + 5.
    - fib_reject mirrors it in a down leg (fib_dir == −1): `high ≥ level − 0.25·atr`, `close < level`, `min(close[t−5..t−1]) < level`, `high − close ≥ 0.5·(high − low)` and `high > low`.
    - Neither reads the open, so the body gate does not apply and forex keeps them.
    - This replaces the round-1 first-touch rule (`low[t−1] > level + 0.25·atr[t−1]`). That rule picked the bar that fell into the touch band, not the bounce after it. On 37 Yahoo series, 69 % of its fib_bounce bars were red and 13 % were 20-day Donchian breakdowns. Under the turn rule, 2 % fall on an opposite Donchian bar, and the levels family's same-bar contradictions drop from 387 to 35.
    - The held condition (final review): a bar that comes back over a level after 5 closes at or under it reclaims the level; it does not turn at it (fib_reject: back under a level after 5 closes at or over it). On 70 Yahoo series it takes the fib firings from 3,212 to 2,923, and the share that came after 3+ closes beyond the level from 36 % to 12 %. On the 37 series above, 2 % still fall on an opposite Donchian bar, and the same-bar contradictions are 46 (35 without it).
  - The Fibonacci leg at bar t is the one between the last two zigzag points known by t. A leg whose first point was confirmed during the ATR warm-up is not used.
  - high52_break / low52_break = `xup(close, h52)` / `xdn(close, l52)`.
    - h52 / l52 are the highest high / lowest low of the 365 calendar days before the bar, the bar excluded (as `prior_levels`), and NaN until the frame holds a full year.
    - They fire on the first close beyond the year's range, like donchian_up, not on every close of a run of records. Effective warm-up: 253 bars.
  - Zones are rebuilt for every bar t from the pivots known by t−1 and at most 250 bars old, with the close and ATR of bar t−1.
    - Pivots chain into a zone while each lies within 0.5·atr of the one before and the zone stays within 1·atr. A zone is padded to at least 0.25·atr.
    - A zone needs at least 2 pivots (two touches): a lone pivot is skipped.
    - The support is the nearest such zone of pivot lows going down from close[t−1]. Its first zone starts at the highest pivot low below close[t−1] and takes in the pivot lows above the close that chain to it, so a zone may hold close[t−1]. The resistance mirrors it with pivot highs.
  - cdl_bull_at_support: a bullish cdl at t and `sup_lo − 0.5·atr ≤ low[t] ≤ sup_hi + 0.5·atr`; a candle far below the zone is not at it. cdl_bear_at_resistance mirrors it with the high.
  - Figure labels: `FIGURE_NAMES_RO[kind] + " confirmat"`, followed by `" în sus"` / `" în jos"` when the kind has both an _up and a _down column (tri_asc, tri_desc, tri_sym, rect). For example, fig_tri_sym_up = "Triunghi simetric confirmat în sus" and fig_rect_down = "Dreptunghi (consolidare) confirmat în jos". One-way figures keep `" confirmat"` (fig_double_bottom_up = "Dublu fund confirmat"). Every label is unique, and consumers read `label_ro` from REGISTRY or registry.json.
  - Data-quality gates in `evaluate`, judged from rows ≤ t only:
    - **Body.** A bar has no body when |close − open| ≤ 0.05·(high − low). On a session market it also has none when open == close[t−1]: the source copied the previous close into the open (Yahoo's ^FTSE in 2021–2025). Where at least 10 of the last 20 bars (the bar included) have no body, every signal read from the candle's body is False: the candles family, support_bounce, resistance_reject, vol_surge_up and vol_surge_dn. Yahoo's daily forex bars open at the close or a fraction of a pip from it, so their candle signals are off almost everywhere.
    - **Continuous markets.** The signature is `evaluate(frame, continuous=False)`. Task 13 passes `continuous=inst.cls in ("crypto", "forex")`: markets that trade around the clock do open at the previous close, so only the 5 % test counts there.
    - **Range.** fvg_up / fvg_dn are False where one of bars t−2..t is flat (high == low: a settlement-only futures bar), and where at least 10 of the last 20 bars are flat.
    - **Volume.** A bar trades thin when it has no volume or less than 5 % of the median volume of the 60 bars before it (once 20 of them are known). The volume family and div_obv_* are False where at least 3 of the last 21 bars traded thin (Yahoo's continuous futures carry the expiring contract's volume before a roll). They count their warm-up from where volume really starts. That is the first bar that did not trade thin in the first full 21-bar window holding at most 2 thin bars, and they never fire before that window's last bar: `start = max(warm-up + first, opened)`. A stray early print does not start the warm-up (^FCHI reports volume on alternate days in its first weeks). A frame without volume gives all False.
    - **OBV divergences.** `build_frame` drops an OBV divergence whose first pivot traded thin, or where more than 2 bars from its first pivot to its second (both included) traded thin.
  - **Consultant (Task 12).** {high52_break, donchian_up, bos_up} count as one vote per bar, and so do {low52_break, donchian_dn, bos_dn}. Keep the member with the largest |contribution| among those that vote (a positive edge), as for figures, and drop the others.
    - The dropped members add nothing to the total and do not make their family count in the confidence rule, so the group counts as one family. Otherwise a single 20-day breakout votes in three families (volatility, levels, structure) and can reach "ridicată" on its own.
    - A tie goes to the member that comes first in the registry (donchian_up / donchian_dn, then high52_break / low52_break, then bos_up / bos_dn), whatever the order of the votes. The members sit in different families, so the one kept moves the family caps and the confidence.
    - Measured overlap: on 46 Yahoo series, 92 % of the 52-week highs and 83 % of the lows fire on the same bar as the 20-day Donchian breakout. On 37 series, 74 % of the bos_up bars are donchian_up bars and 68 % of the bos_dn bars are donchian_dn bars.
    - The members sit in different families, so the family cap does not merge them. All stay in the registry.
- **Weekly resample.** Use `W-SUN` (Monday–Sunday weeks) everywhere: the same as W-FRI for stocks, and correct for crypto.
- **JSON output.** NaN/inf must become `null`; browsers reject `NaN`. Write every file with `trader.fsutil.write_json_atomic`.
- **Console encoding.** `jobs.main()` calls `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`, and does the same for stderr, before printing anything. Romanian error strings would otherwise crash `print()` on a redirected Windows console (cp1252). Every workflow sets `PYTHONUTF8=1`.
- **Knowledge-base exports (Task 13, for the Învață section).** The deep job copies `knowledge/*.json` to `web/data/kb/` and also writes:
  - `web/data/kb/registry.json`, which is `[{id, family, direction, label_ro}]` from the signal registry. Candle directions come from the candles module. The web app then stops carrying its own copies of the titles and directions.
  - `web/data/kb/stats.json`, which is `{signal_id: {class: {n, n_thin, win, base, edge, label}}}` from the class pools at PRIMARY_H. Învață shows each pattern's measured win rate per asset class from it. For example: "Pe acțiunile din SUA, după Ciocan prețul a urcat în 56% din cazuri în 10 zile, față de 53% în mod obișnuit".
- **Task 12 contract.** `Context` gains `asset_class` (`Instrument.cls`; prices in texts use its precision via `trader.fmt`). `contributions()` takes keyword-only `n_bars` = the length of the closed daily series (`Pass1.last` carries it), and `registry` = `signals.BY_ID`.
  - From the Task 12 review: `entry_alt` is offered only when the stop is also under the support's low (a stop held at close − 3 ATR can sit inside or over a distant support). A buy whose stop would be at or under zero becomes AȘTEAPTĂ without a plan; the `volatil` flag, always raised then, explains it. The VINDE note names a stop only when close − ATR > 0; otherwise it reads "Dacă o ai: ieși. Nu o cumpăra acum."
- **Only positive edges vote (from the Task 12 review, round 2).** Only signals with a positive measured edge vote; a negative edge is no evidence to trade against the signal for a beginner app. A contribution whose `stats.edge` is ≤ 0, NaN or missing casts no vote: it is left out of the total, the family caps, the confidence, `reasons_for`/`reasons_against` and the headline.

### Task 10: Signal registry

**Files:**
- Create: `engine/trader/analysis/signals.py`
- Test: `engine/tests/test_signals.py`

Contract:
```python
FAMILIES = ("trend", "momentum", "volatility", "volume", "candles", "levels", "structure", "figures", "divergences")
FAMILY_RO = {"trend": "Trend", "momentum": "Momentum", "volatility": "Volatilitate", "volume": "Volum",
             "candles": "Lumânări", "levels": "Niveluri", "structure": "Structură", "figures": "Figuri",
             "divergences": "Divergențe"}

@dataclass(frozen=True)
class Signal:
    id: str; family: str; direction: int; label_ro: str

def build_frame(df: pd.DataFrame, k: int = 5) -> tuple[pd.DataFrame, list[Pivot]]
    """compute_all + candles.detect_all + structure (trend_state as column `trend`, bos/choch, fvg, ob_retest)
    + figure_signals + divergences + level-event columns. Return (frame, pivots)."""

def evaluate(frame: pd.DataFrame, continuous: bool = False) -> pd.DataFrame
    """bool DataFrame, one column per REGISTRY id."""

REGISTRY: list[Signal]
```

Signals (id, family, direction, label_ro):
- **Crosses:** `xup(a,b)` = a > b & a.shift(1) ≤ b.shift(1); `xdn` is the mirror.
- **Trend:**

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | ema20_50_up | +1 | xup(ema20, ema50) | "EMA 20 trece peste EMA 50" |
  | ema20_50_dn | −1 | xdn(ema20, ema50) | "EMA 20 trece sub EMA 50" |
  | ema200_up | +1 | xup(close, ema200) | "Prețul trece peste media de 200 de zile" |
  | ema200_dn | −1 | xdn(close, ema200) | "Prețul trece sub media de 200 de zile" |
  | golden_cross | +1 | xup(sma50, sma200) | "Golden cross (SMA 50 peste SMA 200)" |
  | death_cross | −1 | xdn(sma50, sma200) | "Death cross (SMA 50 sub SMA 200)" |
  | macd_up | +1 | xup(macd, macd_signal) | "MACD trece peste linia de semnal" |
  | macd_dn | −1 | xdn(macd, macd_signal) | "MACD trece sub linia de semnal" |
  | macd_zero_up | +1 | xup(macd, 0) | "MACD trece peste zero" |
  | macd_zero_dn | −1 | xdn(macd, 0) | "MACD trece sub zero" |
  | adx_up | +1 | xup(adx, 25) & pdi > ndi | "Începe un trend puternic în sus (ADX > 25)" |
  | adx_dn | −1 | xup(adx, 25) & ndi > pdi | "Începe un trend puternic în jos (ADX > 25)" |
  | psar_up | +1 | psar_dir flips −1→+1 | "Parabolic SAR se întoarce în sus" |
  | psar_dn | −1 | psar_dir flips +1→−1 | "Parabolic SAR se întoarce în jos" |
  | supertrend_up | +1 | st_dir flips −1→+1 | "SuperTrend devine pozitiv" |
  | supertrend_dn | −1 | st_dir flips +1→−1 | "SuperTrend devine negativ" |
  | ichimoku_up | +1 | xup(close, ich_top) | "Prețul iese peste norul Ichimoku" |
  | ichimoku_dn | −1 | xdn(close, ich_bot) | "Prețul coboară sub norul Ichimoku" |
  | tk_up | +1 | xup(ich_tenkan, ich_kijun) | "Tenkan trece peste Kijun (Ichimoku)" |
  | tk_dn | −1 | xdn(ich_tenkan, ich_kijun) | "Tenkan trece sub Kijun (Ichimoku)" |
  | aroon_up | +1 | xup(aroon_up, aroon_down) | "Aroon: noile maxime domină" |
  | aroon_dn | −1 | xup(aroon_down, aroon_up) | "Aroon: noile minime domină" |
  | vortex_up | +1 | xup(vi_plus, vi_minus) | "Vortex se întoarce pozitiv" |
  | vortex_dn | −1 | xup(vi_minus, vi_plus) | "Vortex se întoarce negativ" |

- **Momentum:**

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | rsi_os_exit | +1 | xup(rsi14, 30) | "RSI iese din zona de supravânzare (30)" |
  | rsi_ob_exit | −1 | xdn(rsi14, 70) | "RSI iese din zona de supracumpărare (70)" |
  | rsi_50_up | +1 | xup(rsi14, 50) | "RSI trece peste 50" |
  | rsi_50_dn | −1 | xdn(rsi14, 50) | "RSI trece sub 50" |
  | stoch_up | +1 | xup(stoch_k, stoch_d) & stoch_k < 20 | "Stochastic se întoarce în sus din supravânzare" |
  | stoch_dn | −1 | xdn(stoch_k, stoch_d) & stoch_k > 80 | "Stochastic se întoarce în jos din supracumpărare" |
  | stochrsi_up | +1 | xup(stochrsi_k, stochrsi_d) & stochrsi_k < 20 | "Stoch RSI se întoarce în sus" |
  | stochrsi_dn | −1 | xdn(stochrsi_k, stochrsi_d) & stochrsi_k > 80 | "Stoch RSI se întoarce în jos" |
  | willr_up | +1 | xup(willr14, −80) | "Williams %R iese din supravânzare" |
  | willr_dn | −1 | xdn(willr14, −20) | "Williams %R iese din supracumpărare" |
  | cci_up | +1 | xup(cci20, −100) | "CCI revine peste −100" |
  | cci_dn | −1 | xdn(cci20, 100) | "CCI coboară sub +100" |
  | roc_up | +1 | xup(roc10, 0) | "ROC trece pe pozitiv" |
  | roc_dn | −1 | xdn(roc10, 0) | "ROC trece pe negativ" |
  | ao_up | +1 | xup(ao, 0) | "Awesome Oscillator trece peste zero" |
  | ao_dn | −1 | xdn(ao, 0) | "Awesome Oscillator trece sub zero" |
  | trix_up | +1 | xup(trix15, trix_signal) | "TRIX trece peste semnal" |
  | trix_dn | −1 | xdn(trix15, trix_signal) | "TRIX trece sub semnal" |
  | kst_up | +1 | xup(kst, kst_signal) | "KST trece peste semnal" |
  | kst_dn | −1 | xdn(kst, kst_signal) | "KST trece sub semnal" |
  | uo_up | +1 | xup(uo, 30) | "Ultimate Oscillator iese din supravânzare" |
  | uo_dn | −1 | xdn(uo, 70) | "Ultimate Oscillator iese din supracumpărare" |

- **Volatility:**

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | bb_lo_reentry | +1 | xup(close, bb_lo) | "Prețul revine în benzile Bollinger de jos" |
  | bb_up_reentry | −1 | xdn(close, bb_up) | "Prețul revine în benzile Bollinger de sus" |
  | squeeze_up | +1 | bb_width at its 120-bar minimum in the last 5 bars & xup(close, bb_up) | "Ieșire în sus după comprimarea volatilității" |
  | squeeze_dn | −1 | the same minimum & xdn(close, bb_lo) | "Ieșire în jos după comprimarea volatilității" |
  | keltner_up | +1 | xup(close, kc_up) | "Ieșire peste canalul Keltner" |
  | keltner_dn | −1 | xdn(close, kc_lo) | "Ieșire sub canalul Keltner" |
  | donchian_up | +1 | close > dc_up.shift(1) & close.shift(1) ≤ dc_up.shift(2) | "Nou maxim de 20 de zile (breakout Donchian)" |
  | donchian_dn | −1 | the mirror on dc_lo | "Nou minim de 20 de zile (breakdown Donchian)" |

- **Volume:**

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | obv_up | +1 | xup(obv, ema(obv,20)) | "OBV: volumul începe să susțină creșterea" |
  | obv_dn | −1 | xdn(obv, ema(obv,20)) | "OBV: volumul începe să susțină scăderea" |
  | cmf_up | +1 | xup(cmf20, 0) | "Chaikin Money Flow devine pozitiv" |
  | cmf_dn | −1 | xdn(cmf20, 0) | "Chaikin Money Flow devine negativ" |
  | mfi_up | +1 | xup(mfi14, 20) | "MFI iese din supravânzare" |
  | mfi_dn | −1 | xdn(mfi14, 80) | "MFI iese din supracumpărare" |
  | vol_surge_up | +1 | rvol20 ≥ 2 & close > open & (close−open) ≥ 0.5·atr14 | "Volum de peste 2× media pe o lumânare mare verde" |
  | vol_surge_dn | −1 | rvol20 ≥ 2 & close < open & (open−close) ≥ 0.5·atr14 | "Volum de peste 2× media pe o lumânare mare roșie" |

  The volume family and the OBV divergences count their warm-up from where volume really starts (see the Task 10 amendments), so they are all False on a frame without volume (forex, some indices). Thin volume switches them off too.
- **Candles:** `cdl_<id>` for every PATTERNS entry with direction ≠ 0, labelled with `name_ro`. Context-enriched variants:
  - `cdl_bull_at_support` (+1, "Formațiune de cumpărare pe suport"): any bullish cdl at t & support zone low − 0.5·atr ≤ low[t] ≤ support zone high + 0.5·atr.
  - `cdl_bear_at_resistance` (−1, "Formațiune de vânzare la rezistență"): the mirror.
- **Levels** (zones from pivots known by t−1, computed incrementally every bar with the cheap version below):

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | support_bounce | +1 | low ≤ S.high & close > S.high & close > open | "Respingere de pe suport" |
  | resistance_reject | −1 | the mirror | "Respingere de la rezistență" |
  | breakout_res | +1 | close > R.high & close.shift(1) ≤ R.high | "Ieșire peste rezistență" |
  | breakdown_sup | −1 | the mirror | "Ruptură sub suport" |
  | fib_bounce | +1 | up-leg fib exists & low ≤ level+0.25·atr & close > level & max(close[t−5..t−1]) > level for a level in {38.2, 50, 61.8} & close−low ≥ 0.5·(high−low) & high > low, and no such bar among the 5 before (see the Task 10 amendments) | "Revenire de pe un nivel Fibonacci" |
  | fib_reject | −1 | the mirror for down legs: high ≥ level−0.25·atr & close < level & min(close[t−5..t−1]) < level for a level in {38.2, 50, 61.8} & high−close ≥ 0.5·(high−low) & high > low, and no such bar among the 5 before | "Respingere de la un nivel Fibonacci" |
  | high52_break | +1 | xup(close, h52), h52 = max(high) over the 365 calendar days before the bar | "Nou maxim de 52 de săptămâni" |
  | low52_break | −1 | xdn(close, l52), l52 = min(low) over the 365 calendar days before the bar | "Nou minim de 52 de săptămâni" |

  Incremental zones are cheap: maintain the list of known pivot prices. At each bar, the support is the nearest zone of at least two known pivot lows (within 250 bars) going down from close[t−1], with tolerance 0.5·atr, and the resistance likewise from pivot highs. A zone may hold close[t−1] (see the Task 10 amendments). `levels.sr_zones` is used only for the final display.
- **Structure:**

  | id | dir | condition | label_ro |
  |---|---|---|---|
  | bos_up | +1 | bos_up | "Rupere de structură în sus (BOS)" |
  | bos_dn | −1 | bos_down | "Rupere de structură în jos (BOS)" |
  | choch_up | +1 | choch_up | "Schimbare de caracter în sus (CHoCH)" |
  | choch_dn | −1 | choch_down | "Schimbare de caracter în jos (CHoCH)" |
  | fvg_up | +1 | fvg_up | "Gol de valoare (FVG) în sus" |
  | fvg_dn | −1 | fvg_down | "Gol de valoare (FVG) în jos" |
  | ob_bull | +1 | ob_retest_bull | "Retestare a unui order block de cumpărare" |
  | ob_bear | −1 | ob_retest_bear | "Retestare a unui order block de vânzare" |
  | trend_turn_up | +1 | trend: ≤0 → +1 | "Trendul devine ascendent" |
  | trend_turn_dn | −1 | trend: ≥0 → −1 | "Trendul devine descendent" |

- **Figures:** every `fig_*` column from Task 6, with direction from the suffix and label `FIGURE_NAMES_RO[kind] + " confirmat"`, followed by `" în sus"` / `" în jos"` when the kind has both an _up and a _down column (tri_asc, tri_desc, tri_sym, rect); one-way figures keep `" confirmat"`.
- **Divergences:**

  | id | dir | label_ro |
  |---|---|---|
  | div_rsi_bull | +1 | "Divergență pozitivă RSI" |
  | div_rsi_bear | −1 | "Divergență negativă RSI" |
  | div_rsi_hbull | +1 | "Divergență ascunsă pozitivă RSI" |
  | div_rsi_hbear | −1 | "Divergență ascunsă negativă RSI" |
  | div_macd_bull | +1 | "Divergență pozitivă MACD" |
  | div_macd_bear | −1 | "Divergență negativă MACD" |
  | div_obv_bull | +1 | "Divergență pozitivă OBV" |
  | div_obv_bear | −1 | "Divergență negativă OBV" |

- [ ] **Step 1: Failing tests** `engine/tests/test_signals.py`:

```python
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader.analysis.signals import FAMILIES, REGISTRY, build_frame, evaluate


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
```

- [ ] **Step 2–4:** run → fail, implement, run → pass. If the lookahead test fails, fix the offending signal (never loosen the test).
- [ ] **Step 5:** Commit (`feat(engine): signal registry`).

---

### Task 11: Validation statistics

**Files:**
- Create: `engine/trader/validation.py`
- Test: `engine/tests/test_validation.py`

Contract:
```python
@dataclass
class RawStats:                 # per (instrument, signal, horizon); mergeable into a pool by addition
    n: int = 0; wins: int = 0; sum_ret: float = 0.0; sumsq_ret: float = 0.0
    def add(self, other: "RawStats") -> None: ...

@dataclass
class Baseline:                 # per (instrument, horizon)
    n: int; up: int; sum_ret: float; sumsq_ret: float      # over all bars with a valid forward return

@dataclass
class SignalStats:
    n: int; n_eff: float; win: float; win_raw: float; base: float; edge: float
    avg_ret: float; t: float; label: str                    # label in {"credibil","slab","zgomot"}

def forward_returns(close: pd.Series, horizons=config.HORIZONS) -> pd.DataFrame
    """columns = horizons, value = close.shift(-h)/close - 1 (NaN at the tail)."""

def raw_stats(signals: pd.DataFrame, fwd: pd.DataFrame, directions: dict[str, int]
              ) -> tuple[dict[tuple[str, int], RawStats], dict[int, Baseline]]
    """Direction-adjusted returns: r_adj = r * direction. win = r_adj > 0. Skip NaN forward returns."""

def shrink(raw: RawStats, pool: RawStats, base: Baseline, horizon: int, direction: int,
           k: int = config.SHRINK_K) -> SignalStats
    """p_pool = pool.wins/pool.n if pool.n else base_rate; win = (raw.wins + k*p_pool)/(raw.n + k).
    base_rate: up/n for direction +1, (n-up)/n for -1. edge = win - base_rate.
    avg_ret = raw.sum_ret/raw.n (direction-adjusted) or 0.0 when n == 0.
    t = Welch t between the signal r_adj sample and the baseline r_adj sample, using variances from
    sum/sumsq, with n_eff = max(n/horizon, 1) and nb_eff = max(N/horizon, 2) (ported from BTCSemnal
    analytics._t_stat). t = 0 when n < 3.
    label: 'credibil' if n/horizon >= 10 and t >= 2 and edge > 0; 'slab' if t >= 1 and edge > 0;
    else 'zgomot'."""

def sentence_ro(symbol_name: str, label_ro: str, st: SignalStats, horizon: int, direction: int) -> str
    """Uses the RAW observed rate on this instrument (st.win_raw); the shrunk `win` is only for scoring.
    'Pe NVDA, după „Ciocan”, prețul a fost mai sus peste 10 zile în 61% din 38 de cazuri (de obicei: 54%).'
    For direction -1: '... prețul a fost mai jos ...'. Use the Romanian plural 'de cazuri' when n >= 20,
    'cazuri' when 2-19 and 'caz' when n == 1. When n == 0: 'Semnal rar: nu a mai apărut pe {name};
    statistica vine din restul pieței.'"""
```

- [ ] **Step 1: Failing tests** `engine/tests/test_validation.py`:

```python
import numpy as np
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader.validation import (Baseline, RawStats, forward_returns, raw_stats, sentence_ro, shrink)


def test_forward_returns_shape():
    close = pd.Series([100.0, 110.0, 121.0, 133.1])
    fr = forward_returns(close, horizons=(1, 2))
    assert fr[1].iloc[0] == pytest.approx(0.10)
    assert np.isnan(fr[2].iloc[-1])


def test_random_signal_has_no_credible_edge():
    df = make_ohlcv(3000, seed=41, drift=0.0, vol=0.01)
    rng = np.random.default_rng(1)
    sig = pd.DataFrame({"rand": rng.random(len(df)) < 0.05}, index=df.index)
    fr = forward_returns(df["close"])
    raw, base = raw_stats(sig, fr, {"rand": 1})
    st = shrink(raw[("rand", 10)], RawStats(), base[10], 10, 1)
    assert st.label != "credibil"
    assert abs(st.edge) < 0.06


def test_planted_edge_is_detected():
    n = 3000
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2012-01-02", periods=n)
    sig_mask = rng.random(n) < 0.08
    rets = rng.normal(0, 0.01, n)
    for i in np.where(sig_mask)[0]:
        rets[i + 1:i + 11] += 0.004          # after the signal, drift up for 10 bars
    close = pd.Series(100 * np.exp(np.cumsum(rets[:n])), index=idx)
    sig = pd.DataFrame({"good": sig_mask}, index=idx)
    raw, base = raw_stats(sig, forward_returns(close), {"good": 1})
    st = shrink(raw[("good", 10)], RawStats(), base[10], 10, 1)
    assert st.label == "credibil" and st.edge > 0.1


def test_shrinkage_pulls_small_samples_to_pool():
    base = Baseline(n=1000, up=500, sum_ret=0.0, sumsq_ret=1.0)
    small = RawStats(n=2, wins=2, sum_ret=0.04, sumsq_ret=0.001)
    pool = RawStats(n=1000, wins=550, sum_ret=1.0, sumsq_ret=1.0)
    st = shrink(small, pool, base, 10, 1)
    assert 0.55 < st.win < 0.6          # (2 + 20*0.55)/22 = 0.5909
    assert st.label == "zgomot"


def test_bearish_direction_uses_down_rate():
    base = Baseline(n=100, up=60, sum_ret=0.0, sumsq_ret=1.0)
    st = shrink(RawStats(n=50, wins=30, sum_ret=0.2, sumsq_ret=0.1), RawStats(), base, 10, -1)
    assert st.base == pytest.approx(0.40)


def test_sentence_ro():
    st = shrink(RawStats(n=38, wins=23, sum_ret=0.5, sumsq_ret=0.2), RawStats(),
                Baseline(n=1000, up=540, sum_ret=1, sumsq_ret=1), 10, 1)
    s = sentence_ro("NVDA", "Ciocan", st, 10, 1)
    assert s.startswith("Pe NVDA, după „Ciocan”, prețul a fost mai sus peste 10 zile în ")
    assert "din 38 de cazuri" in s and "(de obicei: 54%)" in s
```

- [ ] **Step 2–4:** run → fail, implement, run → pass. The random-signal test is deterministic. If a correct implementation happens to reach t ≥ 2 on seed 41/1 (a ~2.5% chance), switch to another seed pair and write the reason in a comment. Never loosen the labels.
- [ ] **Step 5:** commit (`feat(engine): signal validation statistics`).

---

### Task 12: Consultant

**Files:**
- Create: `engine/trader/consultant.py`
- Test: `engine/tests/test_consultant.py`

Contract:
```python
@dataclass
class Contribution:
    signal_id: str; family: str; direction: int; value: float; label_ro: str; sentence: str; stats: dict

@dataclass
class Plan:
    entry: float; entry_alt: float | None; stop: float; t1: float; t2: float
    rr1: float; rr2: float; risk_per_unit: float; currency: str; notes_ro: list[str]

@dataclass
class Advice:
    verdict: str                 # "CUMPĂRĂ" | "AȘTEAPTĂ" | "VINDE" | "FĂRĂ ANALIZĂ"
    score: int                   # 0..100
    confidence: str              # "ridicată" | "medie" | "scăzută"
    total: float
    reasons_for: list[Contribution]; reasons_against: list[Contribution]
    plan: Plan | None
    sell_note_ro: str | None
    risk_flags: list[dict]       # {"code": str, "text_ro": str}
    rank_value: float
    headline_ro: str             # one short line for lists: e.g. "Engulfing pe suport · trend în sus · risc/câștig 1:2,2"

@dataclass
class Context:
    weekly_trend: int            # -1/0/1
    mood: str                    # "LINIȘTE" | "PRUDENȚĂ" | "PERICOL"
    liquid: bool; tradable: bool
    earnings_in_days: int | None
    events_today: list[str]      # high-impact event titles for the instrument currency today/tomorrow
    news_negative_48h: bool

def contributions(active: dict[str, int], stats: dict[str, SignalStats], registry: dict[str, Signal],
                  name: str, horizon: int = config.PRIMARY_H) -> list[Contribution]
    """active: signal_id -> bars since it fired (0 = last bar). Candle and figure signals count if fired
    in the last 2 bars, others only on the last bar.
    value = direction * stats.edge * RELIABILITY[stats.label]."""

def combine(contribs: list[Contribution], ctx: Context) -> float
    """Family cap: for each family, if |sum| > FAMILY_CAP * max|member|, scale that family to the cap.
    Sum all families. Multiply by WEEKLY_WITH if sign(total) == weekly_trend != 0, by WEEKLY_AGAINST if
    weekly_trend == -sign(total) != 0. If total > 0 and mood == 'PERICOL', multiply by 0.6."""

def score_of(total: float) -> int     # round(50 + 50*tanh(total / SCORE_SCALE))

def make_plan(close: float, atr: float, support: Zone | None, resistance: Zone | None, zones_above: list[Zone],
              last_swing_low: float | None, currency: str) -> Plan
    """stop = min(support.low - 0.25*atr if support, last_swing_low - 0.25*atr if swing) (ignore None);
    if neither, stop = close - 2*atr. Clamp stop into [close - 3*atr, close - 1*atr].
    risk = close - stop.
    t1 = resistance.low if resistance exists, else close + 2*risk. A nearby resistance therefore
    gives a small rr1, which is what triggers the "prea aproape de rezistență" downgrade.
    t2 = the next zone low above t1 + 0.5*atr if it exists and is <= close + 5*risk, else max(close + 3*risk, t1 + risk).
    entry_alt = round(support.high, ...) when support and close - support.high > 1.5*atr, else None.
    notes_ro: 'Fără rezistență deasupra: țintă calculată la 2R' when there is no resistance."""

def advise(name: str, close: float, atr: float, contribs: list[Contribution], ctx: Context,
           support: Zone | None, resistance: Zone | None, zones_above: list[Zone],
           last_swing_low: float | None, currency: str) -> Advice
```

Verdict logic:
- score ≥ BUY_SCORE → CUMPĂRĂ, ≤ SELL_SCORE → VINDE, else AȘTEAPTĂ.
- CUMPĂRĂ then needs a plan with `rr1 >= MIN_RR_T1`; otherwise it becomes AȘTEAPTĂ and a risk flag {"code": "rr", "text_ro": "Prea aproape de rezistență: risc/câștig mai slab de 1:1,5"} is added.
- If `ctx.tradable` is false or `ctx.liquid` is false, the verdict stays as computed, but `rank_value = 0` and a flag (`illiquid` / `not_tradable`) is added.
- Confidence counts families whose contributions agree with sign(total) and have |value| > 0.005: ≥ 3 families and at least one 'credibil' → "ridicată"; ≥ 2 → "medie"; else "scăzută".
- reasons_for = the top 4 agreeing contributions by |value|; reasons_against = the top 2 opposing ones.
- VINDE: `sell_note_ro = f"Dacă o ai: ieși sau strânge stop-ul la {fmt(close - 1.0*atr)}. Nu o cumpăra acum."`
- Risk flags:

  | code | condition | text_ro |
  |---|---|---|
  | `earnings` | earnings_in_days ≤ 7 | "Rezultate financiare în {n} zile: prețul poate sări" |
  | `macro` | events_today non-empty | "Eveniment economic important: {first}" |
  | `volatil` | atr/close > 5% | "Foarte volatil: mișcări zilnice mari" |
  | `news` | news_negative_48h | "Știri negative recente" |
  | `illiquid` | not liquid | "Se tranzacționează puțin: greu de cumpărat/vândut" |
  | `not_tradable` | not tradable | "Doar pentru context: nu se cumpără direct" |

- rank_value = total * min(rr1, 3) for CUMPĂRĂ, otherwise 0.
- headline_ro: label_ro of the top reason, then "trend în sus/jos/lateral" from weekly_trend, then "risc/câștig 1:{rr1:.1f}" with a decimal comma, joined by " · ".

- [ ] **Step 1: Failing tests** `engine/tests/test_consultant.py`:

```python
import pytest

from trader.analysis.levels import Zone
from trader.consultant import Context, Contribution, advise, combine, make_plan, score_of
from trader.validation import SignalStats

CTX = Context(weekly_trend=1, mood="LINIȘTE", liquid=True, tradable=True, earnings_in_days=None,
              events_today=[], news_negative_48h=False)


def c(fam, val, label="credibil"):
    return Contribution(f"s_{fam}_{val}", fam, 1 if val > 0 else -1, val, "x", "y",
                        {"label": label})


def test_family_cap_limits_correlated_signals():
    many = [c("momentum", 0.03) for _ in range(5)]
    assert combine(many, Context(**{**CTX.__dict__, "weekly_trend": 0})) == pytest.approx(0.045)


def test_weekly_context_multipliers():
    base = [c("trend", 0.03)]
    with_trend = combine(base, CTX)
    against = combine(base, Context(**{**CTX.__dict__, "weekly_trend": -1}))
    assert with_trend == pytest.approx(0.03 * 1.15)
    assert against == pytest.approx(0.03 * 0.7)


def test_score_mapping():
    assert score_of(0.0) == 50
    assert score_of(10.0) == 100
    assert score_of(-10.0) == 0


def test_plan_invariants():
    sup = Zone(low=95.0, high=97.0, touches=3, last_pos=10)
    res = Zone(low=115.0, high=117.0, touches=2, last_pos=20)
    p = make_plan(100.0, 2.0, sup, res, [res, Zone(130.0, 131.0, 2, 30)], 96.0, "USD")
    assert p.stop < p.entry < p.t1 < p.t2
    assert p.entry - p.stop >= 2.0 - 1e-9 and p.entry - p.stop <= 6.0 + 1e-9
    assert p.rr1 == pytest.approx((p.t1 - p.entry) / (p.entry - p.stop))


def test_no_resistance_targets_2r():
    p = make_plan(100.0, 2.0, None, None, [], None, "USD")
    assert p.stop == pytest.approx(96.0)
    assert p.t1 == pytest.approx(108.0)
    assert any("2R" in n for n in p.notes_ro)


def test_buy_downgraded_when_rr_too_small():
    sup = Zone(low=95.0, high=97.0, touches=3, last_pos=10)
    res = Zone(low=101.0, high=102.0, touches=2, last_pos=20)
    contribs = [c("trend", 0.05), c("momentum", 0.05), c("candles", 0.05)]
    a = advise("X", 100.0, 2.0, contribs, CTX, sup, res, [res], 96.0, "USD")
    assert a.verdict == "AȘTEAPTĂ"
    assert any(f["code"] == "rr" for f in a.risk_flags)


def test_strong_agreement_gives_buy_with_high_confidence():
    contribs = [c("trend", 0.05), c("momentum", 0.04), c("candles", 0.04), c("volume", -0.01, "slab")]
    a = advise("X", 100.0, 2.0, contribs, CTX, Zone(95, 97, 3, 1), Zone(115, 117, 2, 2), [], 96.0, "USD")
    assert a.verdict == "CUMPĂRĂ" and a.confidence == "ridicată"
    assert a.plan is not None and a.rank_value > 0
    assert len(a.reasons_for) == 3 and len(a.reasons_against) == 1


def test_sell_note():
    contribs = [c("trend", -0.05), c("momentum", -0.05), c("structure", -0.05)]
    a = advise("X", 100.0, 2.0, contribs, Context(**{**CTX.__dict__, "weekly_trend": -1}),
               None, None, [], None, "USD")
    assert a.verdict == "VINDE" and "Dacă o ai" in a.sell_note_ro


def test_flags():
    ctx = Context(**{**CTX.__dict__, "earnings_in_days": 3, "liquid": False})
    a = advise("X", 100.0, 8.0, [c("trend", 0.05)], ctx, None, None, [], None, "USD")
    codes = {f["code"] for f in a.risk_flags}
    assert {"earnings", "illiquid", "volatil"} <= codes
    assert a.rank_value == 0
```

- [ ] **Step 2–4:** run → fail, implement, run → pass. Numbers in Romanian text use a decimal comma (helper `fmt(x, d=2)` in consultant.py: `f"{x:,.{d}f}"` with ',' and '.' swapped).
- [ ] **Step 5:** commit (`feat(engine): consultant verdict, plan and risk flags`).

---

### Task 13: Pipeline, output JSON and the deep job

**Files:**
- Create: `engine/trader/pipeline.py`, `engine/trader/output.py`, `engine/trader/jobs.py`, `engine/trader/daily.py`
- Test: `engine/tests/test_pipeline.py`

Contract:
```python
# pipeline.py
@dataclass
class Pass1:
    inst: Instrument
    ok: bool                              # False -> insufficient data (chart-only)
    raw: dict                             # (signal_id, horizon) -> RawStats
    base: dict                            # horizon -> Baseline
    active: dict[str, int]                # signal_id -> bars ago (0..1)
    last: dict                            # close, atr, chg_pct, traded_value_med20, weekly_trend, daily_trend, last_swing_low
    support: Zone | None; resistance: Zone | None; zones_above: list[Zone]
    detail_path: Path | None              # partial inst JSON (no advice/signals) written by pass1

def pass1(inst: Instrument, df: pd.DataFrame, tmp_dir: Path) -> Pass1
    """Writes the partial detail payload to tmp_dir/<slug>.json and stores the path in
    `detail_path` (`detail` stays None), so the multiprocessing pool doesn't pickle ~100 KB per instrument.
    - weekly_trend: resample W-FRI (open first, high max, low min, close last, volume sum, dropna).
      With >= 60 weekly bars, compute_all + trend_state(known_pivots(wk, k=3)) last value; else 0.
    - last_swing_low: price of the last pivot low (k=5) known by the last bar, else None.
    - ok=False when len(df) < MIN_BARS_FULL: only bars/overlays are written; the verdict becomes 'FĂRĂ ANALIZĂ'."""
def pools(results: list[Pass1]) -> dict[tuple[str, str, int], RawStats]      # (cls, signal_id, h)
def pass2(p: Pass1, pool: dict, mood: str, fx_to_eur: dict[str, float]) -> tuple[Advice, list[dict]]
    """Returns the advice and the signal list for the UI (every registry signal that ever fired on this
    instrument, with stats, active flag and last-seen date).
    liquid = True for classes not in LIQ_MIN; otherwise traded_value_med20 converted to EUR (currency
    'GBp' -> /100 then GBP; rate from fx_to_eur) must be >= LIQ_MIN[cls]. Missing FX -> liquid=True
    and a log line. pass2 then reads detail_path, adds 'advice' and 'signals', and the job writes the
    final file."""

# daily.py
def market_mood(frames: dict[str, pd.DataFrame]) -> dict
    """{'level','text_ro','drivers':[...]} from ^GSPC ^NDX ^GDAXI ^VIX DX-Y.NYB ^TNX BTC-USD per spec §9.1
    (calendar input is added in M3; for now high-impact events are an empty list)."""

# output.py
SCHEMA = 1
def inst_payload(inst, frame, pivots, zones, fib, figures, divs, markers, bars=400) -> dict
def write_inst(path_dir: Path, slug: str, payload: dict) -> None          # compact JSON (separators=(',',':'))
def write_latest(path: Path, latest: dict) -> None

# jobs.py
def deep(universe_mode: str = "full", out_dir: Path = config.WEB_DATA, workers: int | None = None,
         refresh: bool = True) -> dict
    """1 universe, 2 prices (PriceStore.daily), 3 pass1 in a multiprocessing.Pool (spawn-safe, top-level
    worker function), 4 pools, 5 market mood, 6 pass2 for each instrument, 7 write inst files and
    latest.json, 8 return a summary {'instruments','analysed','errors','top':[...],'seconds'}."""
def main(argv=None) -> int     # `python -m trader.jobs deep --universe mini --out web/data --no-refresh`
```

The `inst/<slug>.json` payload follows spec §10:
- `bars` holds the last 400 daily bars as arrays: t = epoch seconds UTC at midnight, plus o/h/l/c/v rounded to 6 significant digits.
- `overlays` (aligned to bars): ema20, ema50, ema200, bb_up, bb_lo, st, st_dir, ich_a, ich_b.
- `panes`: rsi, macd, macd_signal, macd_hist.
- `levels`: zones `[{lo,hi,touches,kind:'S'|'R'}]`, fib `{start:[t,p], end:[t,p], levels:{...}}`, pivots `{...}`, prior `{...}`.
- `figures` (the last 3 in the window, with point times as t), `markers` (the last 150 bars: candles dir≠0, figures, divergences, structure bos/choch), `mtf` `{W, D}`, `advice` (the dataclass as a dict with the plan), `signals`, and `generated_at` (ISO UTC).

`latest.json`:
```json
{"schema":1,"generated_at":"...","mood":{...},"fx":{"USD":1.087,...},
 "markets":[{"s":"^GSPC","n":"S&P 500","l":7297.1,"ch":-0.42,"tr":1}],
 "top":[{"s","n","c","v","sc","cf","l","ch","rr","hl","plan":{"e","s","t1","t2"}}],
 "instruments":[{"s","n","c","x","cur","l","ch","v":"B|W|S|N","sc","cf":"R|M|S","tr":bool,"lq":bool,"sp":[30 closes]}],
 "counts":{"total":N,"analysed":M,"buy":b,"sell":s},"errors":{"SYM":"msg"}}
```

- `fx` holds EUR→currency rates from `EURUSD=X EURGBP=X EURCHF=X EURSEK=X EURPLN=X EURRON=X EURNOK=X`. GBp handling: Yahoo `.L` prices are in pence. The instrument `currency` stays "GBp" and the UI divides by 100.
- Market rows cover: ^GSPC ^NDX ^GDAXI ^STOXX50E ^VIX GC=F CL=F DX-Y.NYB EURUSD=X ^TNX BTC-USD ETH-USD.

- [ ] **Step 1: Failing integration test** `engine/tests/test_pipeline.py`:

```python
import json

from conftest import make_ohlcv
from trader import jobs
from trader.universe import Instrument


class FakeStore:
    def __init__(self, *_a, **_k):
        self.errors = {}

    def daily(self, symbols, refresh=True):
        out = {}
        for i, s in enumerate(symbols):
            out[s] = make_ohlcv(900, seed=100 + i, vol=0.018)
        return out


def test_deep_job_writes_schema_valid_json(tmp_path, monkeypatch):
    insts = [Instrument(f"T{i}", f"Test {i}", "stock_us", "NYSE", "USD", "US", True) for i in range(6)]
    insts += [Instrument("^GSPC", "S&P 500", "index", "INDEX", "USD", "US", False),
              Instrument("EURUSD=X", "EUR/USD", "forex", "FX", "USD", "", False)]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: insts)
    monkeypatch.setattr(jobs, "PriceStore", FakeStore)
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False)
    latest = json.loads((tmp_path / "latest.json").read_text("utf-8"))
    assert latest["schema"] == 1 and len(latest["instruments"]) == 8
    assert latest["mood"]["level"] in ("LINIȘTE", "PRUDENȚĂ", "PERICOL")
    d = json.loads((tmp_path / "inst" / "T0.json").read_text("utf-8"))
    for key in ["bars", "overlays", "panes", "levels", "markers", "advice", "signals", "mtf"]:
        assert key in d
    assert len(d["bars"]["c"]) == 400
    assert d["advice"]["verdict"] in ("CUMPĂRĂ", "AȘTEAPTĂ", "VINDE", "FĂRĂ ANALIZĂ")
    assert summary["analysed"] == 8
    assert (tmp_path / "inst" / "IDX_GSPC.json").exists()
```

- [ ] **Step 2–4:** run → fail, implement, run → pass. Use `multiprocessing.get_context("spawn").Pool` when `workers > 1`. With `workers=1`, run in-process (tests). Force UTF-8 stdout in `main()` (`sys.stdout.reconfigure(encoding="utf-8")`).
- [ ] **Step 5: Offline mini run against real cached data.** This also fills the cache:

```bash
TRADER_LIVE=1 .venv/Scripts/python.exe -m trader.jobs deep --universe mini --out web/data
ls web/data/inst | wc -l
.venv/Scripts/python.exe -c "import json;d=json.load(open('web/data/latest.json',encoding='utf-8'));print(d['counts'],d['mood']['level'],[t['s'] for t in d['top']][:10])"
```
Expected: 40 files, counts printed, no exception.
- [ ] **Step 6:** commit (`feat(engine): deep scan pipeline and JSON output`).

---

### Amendment: execution tips (binding for Task 13)

From the execution-tips plan (`2026-12-08-execution-tips.md`, task E0).

- **`pass2` signature:** `pass2(p, pool, mood, fx_to_eur, calendar=None)`, where `calendar = {"earnings": {symbol: (date | None, checked: bool)}, "events_today": {ccy: [title, …]}}`.
  - Without a calendar, everything is unknown.
  - With one, `Context.earnings_in_days = (date − scan_date).days` when there is a date, and `Context.events_today = calendar["events_today"].get(base_currency, [])`. T12's `earnings` and `macro` flags then fire.
- **inst payload, top level:** `earnings_date` (ISO `YYYY-MM-DD` or null) and `earnings_checked` (bool).
  - true means the lookup covered 28 days, or a date was found;
  - `null` + true means none within 28 days;
  - `null` + false means unknown.
- **`latest.top[]` rows** carry exactly the data-schema doc's fields: `s, n, c, cur, v, sc, cf, l, ch, rr, hl, plan{e, ea, s, t1, t2}, flags[codes]`. Add:
  - `ap` = `round(atr / close × 100, 2)`;
  - `ed` = `earnings_date`;
  - `ek` = `earnings_checked`.
- **The knowledge copy** stays a glob, `engine/trader/knowledge/*.json` → `<out>/kb/`, so `execution.json` is published without a code change.
- **Tests to add to `engine/tests/test_pipeline.py`:**
  - every inst payload has `earnings_date` and `earnings_checked`, and every top row has `ap`, `ed` and `ek`;
  - with `calendar={"earnings": {"T0": (scan_date + 3 days, True)}, "events_today": {"USD": ["CPI"]}}`, the T0 advice has the `earnings` and `macro` flags and `earnings_date == scan_date + 3`;
  - a symbol absent from a checked map gets `earnings_date: null, earnings_checked: true`.

---

### Task 14: Full-universe run and calibration

- [ ] **Step 1:** Run the full deep scan on the laptop and time it:

```bash
time .venv/Scripts/python.exe -m trader.jobs deep --universe full --out web/data
```
Expected: completes; prints the summary, with analysed ≥ 90% of the total.
- [ ] **Step 2:** Calibrate `SCORE_SCALE`. Compute the share of liquid tradable instruments with score ≥ 65. Pick the s (from 0.03, 0.04, …, 0.10) that gives 5–10%. Re-score from the saved Pass2 totals (pass `--rescore` to `jobs.py` to reuse the cached `var/last_totals.json` written by `deep`). Set the value in `config.py`.
- [ ] **Step 3: Sanity review.** Print the top 15 with verdict, score, confidence, rr1 and headline. Open 3 instrument JSON files and check that the plan levels are sensible against the chart data (stop below support, targets at resistance).
- [ ] **Step 4:** Commit (`chore(engine): calibrate score scale on first full run`) with the timing and distribution in the commit body.
