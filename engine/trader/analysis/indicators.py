"""Technical-indicator library.

Conventions
-----------
* Input: a float64 Series, or an OHLCV DataFrame (columns open, high, low, close, volume) on a sorted,
  unique, tz-naive daily DatetimeIndex.
* Output: Series (or tuples of Series) aligned to the input index.
* No lookahead: the value at bar t is computed from rows <= t only (trailing rolling windows,
  ``ewm(adjust=False)``, forward-only loops, positive shifts). Nothing normalises over the whole series
  and nothing shifts backwards, so computing on data truncated at bar t reproduces the value at t.
* Windowed indicators are NaN until their window is full. Recursive ones (ema, Wilder rma and everything
  built on them) are seeded with the first observation, as ``ewm(adjust=False)`` does, so they are
  defined from the first bars but still warming up.
* A division by zero gives NaN, never +-inf.
* ``WARMUP`` / ``warmup_of`` say how many leading bars of each compute_all column to ignore.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

__all__ = [
    "sma", "ema", "rma", "true_range", "atr", "rsi", "macd", "adx", "stochastic", "stoch_rsi", "williams_r",
    "mean_abs_dev", "cci", "roc", "momentum", "ultimate_oscillator", "awesome_oscillator", "trix", "kst", "psar",
    "supertrend", "ichimoku", "aroon", "vortex", "linreg_slope", "bollinger", "keltner", "donchian", "hist_vol",
    "obv", "ad_line", "cmf", "mfi", "rvol", "vw_macd", "traded_value_median", "compute_all", "WARMUP",
    "warmup_of",
]


# --------------------------------------------------------------------------------------------- helpers

def _div(num: pd.Series, den: pd.Series) -> pd.Series:
    """num / den, NaN (never +-inf) where den == 0."""
    return num / den.where(den != 0)


def _strength_index(up: pd.Series, down: pd.Series) -> pd.Series:
    """100 - 100 / (1 + up / down), the shape shared by RSI (smoothed gains / losses) and MFI (money flows).

    The no-movement cases are spelled out instead of relying on x / 0:
    down > 0 gives the formula; down == 0 with up > 0 gives 100 (everything moved up); down == 0 with
    up == 0 gives NaN (nothing moved, so the index is undefined). NaN inputs give NaN.
    """
    ratio = up / down.where(down > 0)
    return (100 - 100 / (1 + ratio)).mask((down <= 0) & (up > 0), 100.0)


def sma(x: pd.Series, n: int) -> pd.Series:
    """Simple moving average; NaN until n values are available."""
    return x.rolling(n).mean()


def ema(x: pd.Series, n: int) -> pd.Series:
    """Exponential moving average, span n (alpha = 2/(n+1)), seeded with the first value."""
    return x.ewm(span=n, adjust=False).mean()


def rma(x: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing (alpha = 1/n), seeded with the first value."""
    return x.ewm(alpha=1.0 / n, adjust=False).mean()


def true_range(df: pd.DataFrame) -> pd.Series:
    """max(high-low, |high-prev_close|, |low-prev_close|); on the first bar simply high-low."""
    prev_close = df["close"].shift(1)
    spans = pd.concat([df["high"] - df["low"],
                       (df["high"] - prev_close).abs(),
                       (df["low"] - prev_close).abs()], axis=1)
    return spans.max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Average true range, Wilder smoothing."""
    return rma(true_range(df), n)


# ------------------------------------------------------------------------------------------- trend

def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(macd line, signal line, histogram)."""
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def adx(df: pd.DataFrame, n: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(adx, +DI, -DI), Wilder. The directional movement of the first bar is undefined (NaN)."""
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus_dm = up.where((up > dn) & (up > 0), 0.0).where(up.notna())
    minus_dm = dn.where((dn > up) & (dn > 0), 0.0).where(dn.notna())
    tr_n = atr(df, n)
    pdi = 100 * _div(rma(plus_dm, n), tr_n)
    ndi = 100 * _div(rma(minus_dm, n), tr_n)
    dx = 100 * _div((pdi - ndi).abs(), pdi + ndi)
    return rma(dx, n), pdi, ndi


def psar(df: pd.DataFrame, step: float = 0.02, max_step: float = 0.2) -> tuple[pd.Series, pd.Series]:
    """Parabolic SAR (Wilder) -> (sar, dir); dir is +1 when the SAR sits below price, -1 when above.

    Only bars whose high, low and close are all finite take part. The others, leading or not, are NaN in the
    output and are skipped as if they were not in the frame, so a missing value never poisons the recursion.
    The first trend is guessed from close[1] vs close[0] of those bars, so the first of them is NaN as well.
    The SAR never enters the range of the two previous bars, and the trend reverses when the bar's range
    touches the SAR (as in TA-Lib).
    """
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    sar_out = np.full(len(close), np.nan)
    dir_out = np.full(len(close), np.nan)
    bars = np.flatnonzero(np.isfinite(high) & np.isfinite(low) & np.isfinite(close))
    if len(bars) >= 2:
        hi, lo, cl = high[bars].tolist(), low[bars].tolist(), close[bars].tolist()
        n = len(cl)
        sar = [np.nan] * n
        direction = [np.nan] * n
        bull = cl[1] >= cl[0]
        s = lo[0] if bull else hi[0]
        ep = hi[0] if bull else lo[0]          # extreme point of the current trend
        af = step
        for i in range(1, n):
            s += af * (ep - s)
            if bull:
                s = min(s, lo[i - 1], lo[max(i - 2, 0)])
                if lo[i] <= s:                  # price touched the SAR: flip to a down-trend
                    bull = False
                    s = max(ep, hi[i], hi[i - 1])
                    ep, af = lo[i], step
                elif hi[i] > ep:
                    ep, af = hi[i], min(af + step, max_step)
            else:
                s = max(s, hi[i - 1], hi[max(i - 2, 0)])
                if hi[i] >= s:                  # price touched the SAR: flip to an up-trend
                    bull = True
                    s = min(ep, lo[i], lo[i - 1])
                    ep, af = hi[i], step
                elif lo[i] < ep:
                    ep, af = lo[i], min(af + step, max_step)
            sar[i] = s
            direction[i] = 1.0 if bull else -1.0
        sar_out[bars] = sar
        dir_out[bars] = direction
    return pd.Series(sar_out, index=df.index), pd.Series(dir_out, index=df.index)


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> tuple[pd.Series, pd.Series]:
    """SuperTrend -> (line, dir). dir is +1 (line = final lower band) or -1 (line = final upper band).

    Final bands are carried: the upper one can only fall while the previous close stayed below it, the lower
    one can only rise while the previous close stayed above it. dir flips to +1 when close breaks the previous
    final upper band and to -1 when it breaks the previous final lower band. It starts at +1 on the first bar
    with data; bars without data (NaN prices) are NaN in both outputs and the bands restart after them.
    """
    atr_n = rma(true_range(df), n).to_numpy(dtype=float)
    hl2 = ((df["high"] + df["low"]) / 2).to_numpy(dtype=float)
    basic_up = (hl2 + mult * atr_n).tolist()
    basic_dn = (hl2 - mult * atr_n).tolist()
    cl = df["close"].to_numpy(dtype=float).tolist()
    m = len(cl)
    line = [np.nan] * m
    direction = [np.nan] * m
    if m:
        final_up, final_dn, d = basic_up[0], basic_dn[0], 1.0
        line[0] = final_dn
        direction[0] = d if final_dn == final_dn else np.nan
        for i in range(1, m):
            prev_up, prev_dn = final_up, final_dn
            if not (basic_up[i] >= prev_up and cl[i - 1] <= prev_up):
                final_up = basic_up[i]
            if not (basic_dn[i] <= prev_dn and cl[i - 1] >= prev_dn):
                final_dn = basic_dn[i]
            if cl[i] > prev_up:
                d = 1.0
            elif cl[i] < prev_dn:
                d = -1.0
            line[i] = final_dn if d == 1.0 else final_up
            direction[i] = d if line[i] == line[i] else np.nan
    return pd.Series(line, index=df.index, dtype=float), pd.Series(direction, index=df.index, dtype=float)


def ichimoku(df: pd.DataFrame, tenkan_n: int = 9, kijun_n: int = 26, senkou_b_n: int = 52,
             displace: int = 26) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """(tenkan, kijun, cloud A, cloud B, cloud top, cloud bottom) as displayed at bar t.

    The cloud at bar t is built from bar t-26 data (shift(+26)), so it never uses the future. There is no
    Chikou span, which would need future closes. Top / bottom are NaN unless both spans exist.
    """
    def midpoint(n: int) -> pd.Series:
        return (df["high"].rolling(n).max() + df["low"].rolling(n).min()) / 2

    tenkan = midpoint(tenkan_n)
    kijun = midpoint(kijun_n)
    span_a = ((tenkan + kijun) / 2).shift(displace)
    span_b = midpoint(senkou_b_n).shift(displace)
    top = pd.Series(np.maximum(span_a, span_b), index=df.index)
    bottom = pd.Series(np.minimum(span_a, span_b), index=df.index)
    return tenkan, kijun, span_a, span_b, top, bottom


def _bars_since_extreme(x: pd.Series, window: int, find_max: bool) -> pd.Series:
    """Bars since the highest (or lowest) value of the trailing `window` values; ties pick the most recent."""
    a = x.to_numpy(dtype=float)
    out = np.full(len(a), np.nan)
    if len(a) >= window:
        newest_first = sliding_window_view(a, window)[:, ::-1]
        pos = (newest_first.argmax(axis=1) if find_max else newest_first.argmin(axis=1)).astype(float)
        pos[np.isnan(newest_first).any(axis=1)] = np.nan
        out[window - 1:] = pos
    return pd.Series(out, index=x.index)


def aroon(df: pd.DataFrame, n: int = 25) -> tuple[pd.Series, pd.Series]:
    """(aroon up, aroon down) = 100*(n - bars since the extreme of the last n+1 values)/n."""
    since_high = _bars_since_extreme(df["high"], n + 1, find_max=True)
    since_low = _bars_since_extreme(df["low"], n + 1, find_max=False)
    return 100 * (n - since_high) / n, 100 * (n - since_low) / n


def vortex(df: pd.DataFrame, n: int = 14) -> tuple[pd.Series, pd.Series]:
    """(VI+, VI-)."""
    vm_plus = (df["high"] - df["low"].shift(1)).abs()
    vm_minus = (df["low"] - df["high"].shift(1)).abs()
    tr_sum = true_range(df).rolling(n).sum()
    return _div(vm_plus.rolling(n).sum(), tr_sum), _div(vm_minus.rolling(n).sum(), tr_sum)


def linreg_slope(close: pd.Series, n: int = 20) -> pd.Series:
    """Least-squares slope of the last n closes (x = 0..n-1), as percent of the current close per bar.

    Closed form (n*sum(xy) - sum(x)*sum(y)) / (n*sum(x^2) - sum(x)^2), accumulated one lag at a time so the
    result for a window does not depend on how much history surrounds it.
    """
    y = close.to_numpy(dtype=float)
    raw = np.full(len(y), np.nan)
    m = len(y) - n + 1
    if m > 0:
        sxy = np.zeros(m)
        sy = np.zeros(m)
        for j in range(n):
            seg = y[j:j + m]
            sxy += j * seg
            sy += seg
        sx = n * (n - 1) / 2
        sxx = (n - 1) * n * (2 * n - 1) / 6
        raw[n - 1:] = (n * sxy - sx * sy) / (n * sxx - sx * sx)
    return 100 * _div(pd.Series(raw, index=close.index), close)


# ---------------------------------------------------------------------------------------- momentum

def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI. 100 when there are gains and no losses, NaN when nothing has moved (gain == loss == 0)."""
    delta = close.diff()
    gain = rma(delta.clip(lower=0), n)
    loss = rma((-delta).clip(lower=0), n)
    return _strength_index(gain, loss)


def stochastic(df: pd.DataFrame, n: int = 14, smooth_k: int = 3, smooth_d: int = 3) -> tuple[pd.Series, pd.Series]:
    """Slow stochastic (%K, %D) with 14/3/3 defaults."""
    lowest = df["low"].rolling(n).min()
    highest = df["high"].rolling(n).max()
    raw = 100 * _div(df["close"] - lowest, highest - lowest)
    k = sma(raw, smooth_k)
    return k, sma(k, smooth_d)


def stoch_rsi(close: pd.Series, n: int = 14, smooth_k: int = 3, smooth_d: int = 3) -> tuple[pd.Series, pd.Series]:
    """Stochastic of the RSI (%K, %D) on a 0..100 scale."""
    r = rsi(close, n)
    lowest = r.rolling(n).min()
    highest = r.rolling(n).max()
    raw = 100 * _div(r - lowest, highest - lowest)
    k = sma(raw, smooth_k)
    return k, sma(k, smooth_d)


def williams_r(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Williams %R, -100..0."""
    highest = df["high"].rolling(n).max()
    lowest = df["low"].rolling(n).min()
    return -100 * _div(highest - df["close"], highest - lowest)


def mean_abs_dev(x: pd.Series, n: int) -> pd.Series:
    """Mean absolute deviation from the window mean over the trailing n values; NaN for the first n-1 bars.

    Vectorised over a sliding window view. It equals
    ``x.rolling(n).apply(lambda w: np.mean(np.abs(w - w.mean())), raw=True)`` to rounding error (on numpy 2.5
    it is even bit-identical), and a window that holds a NaN gives NaN.
    """
    a = x.to_numpy(dtype=float)
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        windows = sliding_window_view(a, n)
        out[n - 1:] = np.abs(windows - windows.mean(axis=1, keepdims=True)).mean(axis=1)
    return pd.Series(out, index=x.index)


def cci(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """Commodity channel index with the 0.015 constant and the mean absolute deviation."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    return _div(tp - sma(tp, n), 0.015 * mean_abs_dev(tp, n))


def roc(close: pd.Series, n: int = 10) -> pd.Series:
    """Rate of change in percent."""
    return 100 * (_div(close, close.shift(n)) - 1)


def momentum(close: pd.Series, n: int = 10) -> pd.Series:
    """Price momentum: close - close n bars ago."""
    return close - close.shift(n)


def ultimate_oscillator(df: pd.DataFrame, fast: int = 7, mid: int = 14, slow: int = 28) -> pd.Series:
    """Ultimate oscillator (7, 14, 28), weights 4:2:1, 0..100."""
    prev_close = df["close"].shift(1)
    true_low = pd.concat([df["low"], prev_close], axis=1).min(axis=1)
    true_high = pd.concat([df["high"], prev_close], axis=1).max(axis=1)
    buying_pressure = df["close"] - true_low
    span = true_high - true_low

    def average(n: int) -> pd.Series:
        return _div(buying_pressure.rolling(n).sum(), span.rolling(n).sum())

    return 100 * (4 * average(fast) + 2 * average(mid) + average(slow)) / 7


def awesome_oscillator(df: pd.DataFrame, fast: int = 5, slow: int = 34) -> pd.Series:
    """SMA(median price, 5) - SMA(median price, 34)."""
    median = (df["high"] + df["low"]) / 2
    return sma(median, fast) - sma(median, slow)


def trix(close: pd.Series, n: int = 15, signal: int = 9) -> tuple[pd.Series, pd.Series]:
    """(TRIX, signal): percent change of the triple-smoothed EMA, and its EMA."""
    triple = ema(ema(ema(close, n), n), n)
    line = 100 * (_div(triple, triple.shift(1)) - 1)
    return line, ema(line, signal)


def kst(close: pd.Series, signal: int = 9) -> tuple[pd.Series, pd.Series]:
    """Know-sure-thing (Pring) and its SMA signal."""
    rcma1 = sma(roc(close, 10), 10)
    rcma2 = sma(roc(close, 15), 10)
    rcma3 = sma(roc(close, 20), 10)
    rcma4 = sma(roc(close, 30), 15)
    line = rcma1 + 2 * rcma2 + 3 * rcma3 + 4 * rcma4
    return line, sma(line, signal)


# -------------------------------------------------------------------------------------- volatility

def bollinger(close: pd.Series, n: int = 20,
              k: float = 2.0) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """(mid, upper, lower, %B, bandwidth); the standard deviation is the population one (ddof=0)."""
    mid = sma(close, n)
    sd = close.rolling(n).std(ddof=0)
    up = mid + k * sd
    lo = mid - k * sd
    return mid, up, lo, _div(close - lo, up - lo), _div(up - lo, mid)


def keltner(df: pd.DataFrame, n: int = 20, mult: float = 2.0) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(mid = EMA of close, upper, lower) with the bands at mult x Wilder-smoothed true range."""
    mid = ema(df["close"], n)
    width = mult * rma(true_range(df), n)
    return mid, mid + width, mid - width


def donchian(df: pd.DataFrame, n: int = 20) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(highest high, lowest low, midpoint) of the last n bars including the current one.

    Breakout rules should compare close with ``upper.shift(1)``.
    """
    up = df["high"].rolling(n).max()
    lo = df["low"].rolling(n).min()
    return up, lo, (up + lo) / 2


def hist_vol(close: pd.Series, n: int = 20) -> pd.Series:
    """Annualised historical volatility in percent (std of daily log returns x sqrt(252) x 100).

    A non-positive close has no logarithm: the returns that touch it are NaN, and so is every window with one.
    """
    return np.log(close.where(close > 0)).diff().rolling(n).std() * np.sqrt(252) * 100


# ------------------------------------------------------------------------------------------ volume

def obv(df: pd.DataFrame) -> pd.Series:
    """On-balance volume; 0 on the first bar."""
    direction = np.sign(df["close"].diff()).fillna(0.0)
    return (direction * df["volume"]).cumsum()


def _money_flow_multiplier(df: pd.DataFrame) -> pd.Series:
    span = df["high"] - df["low"]
    numerator = (df["close"] - df["low"]) - (df["high"] - df["close"])
    return _div(numerator, span).where(span != 0, 0.0)


def ad_line(df: pd.DataFrame) -> pd.Series:
    """Accumulation / distribution line."""
    return (_money_flow_multiplier(df) * df["volume"]).cumsum()


def cmf(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """Chaikin money flow."""
    flow = _money_flow_multiplier(df) * df["volume"]
    return _div(flow.rolling(n).sum(), df["volume"].rolling(n).sum())


def mfi(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Money flow index. 100 when money flowed in and none out over the window, NaN when no money moved at all."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    flow = tp * df["volume"]
    prev = tp.shift(1)
    pos = flow.where(tp > prev, 0.0).where(prev.notna())
    neg = flow.where(tp < prev, 0.0).where(prev.notna())
    return _strength_index(pos.rolling(n).sum(), neg.rolling(n).sum())


def rvol(volume: pd.Series, n: int = 20) -> pd.Series:
    """Relative volume: volume over the mean of the *previous* n bars."""
    return _div(volume, sma(volume, n).shift(1))


def vw_macd(close: pd.Series, volume: pd.Series, fast: int = 12, slow: int = 26,
            signal: int = 9) -> tuple[pd.Series, pd.Series]:
    """(volume-weighted MACD, signal); all NaN when there is no volume at all."""
    if not (volume.fillna(0) != 0).any():
        empty = pd.Series(np.nan, index=close.index)
        return empty, empty.copy()
    pv = close * volume

    def vwma(n: int) -> pd.Series:
        return _div(pv.rolling(n).sum(), volume.rolling(n).sum())

    line = vwma(fast) - vwma(slow)
    return line, ema(line, signal)


def traded_value_median(close: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    """Rolling median of close x volume."""
    return (close * volume).rolling(n).median()


# ----------------------------------------------------------------------------------------- assembly

def compute_all(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of `df` with every indicator column added (existing columns of the same name are replaced).

    +-inf is replaced by NaN in the result.
    """
    d = df[["high", "low", "close", "volume"]].astype(float)
    close, volume = d["close"], d["volume"]
    c: dict[str, pd.Series] = {}
    # trend
    for n in (20, 50, 200):
        c[f"sma{n}"] = sma(close, n)
    for n in (9, 10, 20, 21, 50, 200):
        c[f"ema{n}"] = ema(close, n)
    c["macd"], c["macd_signal"], c["macd_hist"] = macd(close)
    c["adx"], c["pdi"], c["ndi"] = adx(d)
    c["psar"], c["psar_dir"] = psar(d)
    c["st"], c["st_dir"] = supertrend(d)
    (c["ich_tenkan"], c["ich_kijun"], c["ich_a"], c["ich_b"],
     c["ich_top"], c["ich_bot"]) = ichimoku(d)
    c["aroon_up"], c["aroon_down"] = aroon(d)
    c["vi_plus"], c["vi_minus"] = vortex(d)
    c["lr_slope20"] = linreg_slope(close, 20)
    # momentum
    c["rsi14"] = rsi(close, 14)
    c["stoch_k"], c["stoch_d"] = stochastic(d)
    c["stochrsi_k"], c["stochrsi_d"] = stoch_rsi(close)
    c["willr14"] = williams_r(d, 14)
    c["cci20"] = cci(d, 20)
    c["roc10"] = roc(close, 10)
    c["mom10"] = momentum(close, 10)
    c["uo"] = ultimate_oscillator(d)
    c["ao"] = awesome_oscillator(d)
    c["trix15"], c["trix_signal"] = trix(close)
    c["kst"], c["kst_signal"] = kst(close)
    # volatility
    c["atr14"] = atr(d, 14)
    c["atr_pct"] = 100 * _div(c["atr14"], close)
    c["bb_mid"], c["bb_up"], c["bb_lo"], c["bb_pctb"], c["bb_width"] = bollinger(close)
    c["kc_mid"], c["kc_up"], c["kc_lo"] = keltner(d)
    c["dc_up"], c["dc_lo"], c["dc_mid"] = donchian(d)
    c["hv20"] = hist_vol(close, 20)
    # volume
    c["obv"] = obv(d)
    c["ad"] = ad_line(d)
    c["cmf20"] = cmf(d, 20)
    c["mfi14"] = mfi(d, 14)
    c["rvol20"] = rvol(volume, 20)
    c["vol_sma20"] = sma(volume, 20)
    c["vwmacd"], c["vwmacd_signal"] = vw_macd(close, volume)
    c["traded_value_med20"] = traded_value_median(close, volume, 20)
    new = pd.DataFrame(c, index=df.index)
    base = df.drop(columns=[name for name in new.columns if name in df.columns])
    return pd.concat([base, new], axis=1).replace([np.inf, -np.inf], np.nan)


# ------------------------------------------------------------------------------------------- warm-up

# Bars to ignore at the start of every compute_all column before its values can be trusted.
#   * Rolling-window columns are NaN for exactly that many bars: window - 1, plus any shift / diff lookback
#     (the Ichimoku spans add their 26-bar displacement) and the stages stacked on top.
#   * Recursive columns (ema, Wilder rma and everything built on them) are defined from the first bar but carry
#     their seed, the first bar, until its weight is down to about 1 %: ~2.3 * (n + 1) bars for an EMA of span
#     n, ~4.6 * n for a Wilder rma of length n, and the sum of the stages for stacked smoothings.
WARMUP: dict[str, int] = {
    # trend
    "sma20": 19, "sma50": 49, "sma200": 199,
    "ema9": 22, "ema10": 24, "ema20": 46, "ema21": 48, "ema50": 115, "ema200": 461,
    "macd": 85, "macd_signal": 85, "macd_hist": 85,                  # ema26 (~62) + the 9-bar signal (~23)
    "adx": 125, "pdi": 125, "ndi": 125,                              # rma14 of DM and TR (~62), then rma14 of DX
    "psar": 1, "psar_dir": 1,
    "st": 44, "st_dir": 44,                                          # rma10 of the true range
    "ich_tenkan": 8, "ich_kijun": 25, "ich_a": 51, "ich_b": 77,      # window - 1; the spans add the 26 shift
    "ich_top": 77, "ich_bot": 77,
    "aroon_up": 25, "aroon_down": 25, "vi_plus": 14, "vi_minus": 14, "lr_slope20": 19,
    # momentum
    "rsi14": 62,
    "stoch_k": 15, "stoch_d": 17, "willr14": 13,
    "stochrsi_k": 77, "stochrsi_d": 79,                              # rsi14 (62) + 14-bar range (13) + smoothing (2, 4)
    "cci20": 19, "roc10": 10, "mom10": 10, "uo": 27, "ao": 33,
    "trix15": 130, "trix_signal": 130,
    "kst": 44, "kst_signal": 52,                                     # roc30 + 15-bar mean; + 9-bar mean
    # volatility
    "atr14": 62, "atr_pct": 62,
    "bb_mid": 19, "bb_up": 19, "bb_lo": 19, "bb_pctb": 19, "bb_width": 19,
    "kc_mid": 90, "kc_up": 90, "kc_lo": 90,                          # rma20 of the true range
    "dc_up": 19, "dc_lo": 19, "dc_mid": 19, "hv20": 20,
    # volume
    "obv": 1, "ad": 1,
    "cmf20": 19, "mfi14": 14, "rvol20": 20, "vol_sma20": 19,
    "vwmacd": 25, "vwmacd_signal": 48,                               # 26-bar sums; + the 9-bar signal (~23)
    "traded_value_med20": 19,
}

_RAW_COLUMNS = frozenset({"open", "high", "low", "close", "volume"})


def warmup_of(columns: list[str]) -> int:
    """Largest warm-up, in bars, among `columns`: the first bar index from which all of them are reliable.

    The raw OHLCV columns need none. Any other name must be a compute_all column (a KeyError names the
    unknown ones, so a typo cannot silently pass). An empty list needs 0.
    """
    unknown = [name for name in columns if name not in WARMUP and name not in _RAW_COLUMNS]
    if unknown:
        raise KeyError(f"no warm-up entry for: {', '.join(unknown)}")
    return max((WARMUP.get(name, 0) for name in columns), default=0)
