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


# ---------------------------------------------------------------------------------------------------
# Supplementary checks (beyond the binding tests above): hand-derived values, explicit reference loops,
# range invariants and edge cases.
# ---------------------------------------------------------------------------------------------------
import warnings  # noqa: E402

from conftest import frame_from_rows, trend_rows  # noqa: E402


def _wilder(values, n):
    """Wilder smoothing written as an explicit loop (seeded with the first valid value)."""
    out, s = [], None
    for v in values:
        if not np.isnan(v):
            s = v if s is None else s + (v - s) / n
        out.append(np.nan if s is None else s)
    return np.array(out)


def test_truncation_invariance_at_many_cut_points():
    df = make_ohlcv(220, seed=21, vol=0.025)
    full = ind.compute_all(df)
    for t in (1, 2, 10, 27, 51, 77, 100, 150, 219):
        cut = ind.compute_all(df.iloc[:t + 1])
        pd.testing.assert_series_equal(full.iloc[t].astype(float), cut.iloc[t].astype(float), check_names=False,
                                       rtol=1e-12, atol=1e-12)


def test_adx_di_match_explicit_wilder_loops():
    df = make_ohlcv(300, seed=11, vol=0.02)
    h, lo, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    tr = np.concatenate([[h[0] - lo[0]],
                         np.maximum.reduce([h[1:] - lo[1:], np.abs(h[1:] - c[:-1]), np.abs(lo[1:] - c[:-1])])])
    up, dn = np.diff(h), -np.diff(lo)
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr14 = _wilder(tr, 14)
    pdi = np.concatenate([[np.nan], 100 * _wilder(plus_dm, 14) / atr14[1:]])
    ndi = np.concatenate([[np.nan], 100 * _wilder(minus_dm, 14) / atr14[1:]])
    dx = 100 * np.abs(pdi - ndi) / (pdi + ndi)
    out = ind.compute_all(df)
    for col, expected in (("pdi", pdi), ("ndi", ndi), ("adx", _wilder(dx, 14)), ("atr14", atr14)):
        np.testing.assert_allclose(out[col].to_numpy(), expected, rtol=1e-9, atol=1e-9, equal_nan=True)


def test_adx_separates_trend_direction():
    up = ind.compute_all(make_ohlcv(250, seed=1, drift=0.01, vol=0.005)).iloc[-1]
    assert up["adx"] > 30 and up["pdi"] > up["ndi"]
    down = ind.compute_all(make_ohlcv(250, seed=1, drift=-0.01, vol=0.005)).iloc[-1]
    assert down["adx"] > 30 and down["ndi"] > down["pdi"]


def test_linreg_slope_matches_polyfit():
    df = make_ohlcv(120, seed=7)
    close = df["close"]
    expected = np.polyfit(np.arange(20), close.iloc[-20:].to_numpy(), 1)[0] / close.iloc[-1] * 100
    out = ind.compute_all(df)["lr_slope20"]
    assert out.iloc[-1] == pytest.approx(expected, rel=1e-9)
    assert out.iloc[:19].isna().all() and out.iloc[19:].notna().all()
    ramp = pd.Series(np.arange(100.0, 160.0))        # +1 per bar, last close 159
    assert ind.linreg_slope(ramp, 20).iloc[-1] == pytest.approx(100 / 159)


def test_aroon_on_monotone_series():
    rising = frame_from_rows([(10 + i, 11 + i, 9 + i, 10.5 + i) for i in range(60)])
    out = ind.compute_all(rising)
    assert out["aroon_up"].iloc[-1] == 100.0        # the newest bar holds the 25-bar high
    assert out["aroon_down"].iloc[-1] == 0.0        # the 25-bar low is 25 bars back
    assert out["aroon_up"].iloc[:25].isna().all() and out["aroon_up"].iloc[25:].notna().all()
    falling = frame_from_rows([(100 - i, 101 - i, 99 - i, 100.5 - i) for i in range(60)])
    out = ind.compute_all(falling)
    assert out["aroon_up"].iloc[-1] == 0.0 and out["aroon_down"].iloc[-1] == 100.0


def test_ichimoku_on_linear_ramp_hand_values():
    # close = 10 + i, high = close + 1, low = close - 1
    out = ind.compute_all(frame_from_rows([(10 + i, 11 + i, 9 + i, 10 + i) for i in range(100)]))
    last = out.iloc[-1]
    assert last["ich_tenkan"] == pytest.approx(105.0)       # (high9 + low9) / 2 = close - 4
    assert last["ich_kijun"] == pytest.approx(96.5)         # close - 12.5
    assert last["ich_a"] == pytest.approx(74.75)            # ((tenkan + kijun) / 2) of bar 73
    assert last["ich_b"] == pytest.approx(57.5)             # (high52 + low52) / 2 of bar 73
    assert last["ich_top"] == pytest.approx(74.75) and last["ich_bot"] == pytest.approx(57.5)
    # span A exists from bar 51 (26-bar kijun + 26 displacement), span B from bar 77 (52 + 26 - 1)
    assert np.isnan(out["ich_a"].iloc[50]) and not np.isnan(out["ich_a"].iloc[51])
    assert np.isnan(out["ich_b"].iloc[76]) and not np.isnan(out["ich_b"].iloc[77])
    # the cloud needs both spans, so top / bottom stay NaN until bar 77
    assert np.isnan(out["ich_top"].iloc[76]) and np.isnan(out["ich_bot"].iloc[76])
    assert out["ich_top"].iloc[77] == pytest.approx(52.75) and out["ich_bot"].iloc[77] == pytest.approx(35.5)


def test_oscillators_stay_in_their_ranges():
    out = ind.compute_all(make_ohlcv(500, seed=12, vol=0.03))
    eps = 1e-9
    for col, lo, hi in (("stoch_k", 0, 100), ("stoch_d", 0, 100), ("stochrsi_k", 0, 100), ("stochrsi_d", 0, 100),
                        ("willr14", -100, 0), ("uo", 0, 100), ("rsi14", 0, 100), ("mfi14", 0, 100),
                        ("aroon_up", 0, 100), ("aroon_down", 0, 100), ("cmf20", -1, 1), ("bb_width", 0, np.inf)):
        s = out[col].dropna()
        assert len(s) > 300, col
        assert s.between(lo - eps, hi + eps).all(), col


def test_cci_matches_definition():
    df = make_ohlcv(80, seed=9)
    w = ((df["high"] + df["low"] + df["close"]) / 3).iloc[-20:].to_numpy()
    expected = (w[-1] - w.mean()) / (0.015 * np.mean(np.abs(w - w.mean())))
    assert ind.compute_all(df)["cci20"].iloc[-1] == pytest.approx(expected)


def test_definitional_columns():
    df = make_ohlcv(250, seed=13)
    out = ind.compute_all(df)
    c, h, lo, v = df["close"], df["high"], df["low"], df["volume"]

    def roc(n):
        return 100 * (c / c.shift(n) - 1)

    kst = (roc(10).rolling(10).mean() + 2 * roc(15).rolling(10).mean() + 3 * roc(20).rolling(10).mean()
           + 4 * roc(30).rolling(15).mean())
    median = (h + lo) / 2
    sd = c.rolling(20).std(ddof=0)
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    e3 = c.ewm(span=15, adjust=False).mean().ewm(span=15, adjust=False).mean().ewm(span=15, adjust=False).mean()
    trix = 100 * (e3 / e3.shift(1) - 1)
    pv = c * v
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    stoch_k = (100 * (c - lo.rolling(14).min()) / (h.rolling(14).max() - lo.rolling(14).min())).rolling(3).mean()
    true_low = pd.concat([lo, c.shift()], axis=1).min(axis=1)
    true_range = pd.concat([h, c.shift()], axis=1).max(axis=1) - true_low

    def uo_avg(n):
        return (c - true_low).rolling(n).sum() / true_range.rolling(n).sum()

    mfm = ((c - lo) - (h - c)) / (h - lo)
    vm_plus, vm_minus = (h - lo.shift()).abs(), (lo - h.shift()).abs()
    expected = {
        "macd": macd, "macd_signal": macd.ewm(span=9, adjust=False).mean(),
        "stoch_k": stoch_k, "stoch_d": stoch_k.rolling(3).mean(),
        "uo": 100 * (4 * uo_avg(7) + 2 * uo_avg(14) + uo_avg(28)) / 7,
        "cmf20": (mfm * v).rolling(20).sum() / v.rolling(20).sum(),
        "vi_plus": vm_plus.rolling(14).sum() / tr.rolling(14).sum(),
        "vi_minus": vm_minus.rolling(14).sum() / tr.rolling(14).sum(),
        "roc10": roc(10), "mom10": c - c.shift(10), "kst": kst, "kst_signal": kst.rolling(9).mean(),
        "ao": median.rolling(5).mean() - median.rolling(34).mean(),
        "bb_up": c.rolling(20).mean() + 2 * sd, "bb_lo": c.rolling(20).mean() - 2 * sd,
        "bb_width": 4 * sd / c.rolling(20).mean(),
        "kc_up": c.ewm(span=20, adjust=False).mean() + 2 * tr.ewm(alpha=1 / 20, adjust=False).mean(),
        "dc_up": h.rolling(20).max(), "dc_lo": lo.rolling(20).min(),
        "dc_mid": (h.rolling(20).max() + lo.rolling(20).min()) / 2,
        "hv20": np.log(c).diff().rolling(20).std() * np.sqrt(252) * 100,
        "trix15": trix, "trix_signal": trix.ewm(span=9, adjust=False).mean(),
        "vol_sma20": v.rolling(20).mean(), "traded_value_med20": pv.rolling(20).median(),
        "vwmacd": pv.rolling(12).sum() / v.rolling(12).sum() - pv.rolling(26).sum() / v.rolling(26).sum(),
        "atr_pct": 100 * tr.ewm(alpha=1 / 14, adjust=False).mean() / c,
    }
    for col, series in expected.items():
        pd.testing.assert_series_equal(out[col], series, check_names=False, rtol=1e-9, atol=1e-9, obj=col)


def test_volume_indicators_hand_values():
    rows = [(10, 10.5, 9.5, 10), (10, 11.5, 10, 11), (11, 11, 10, 10.5), (10.5, 10.5, 10.5, 10.5),
            (10.5, 12, 10.5, 12)]
    out = ind.compute_all(frame_from_rows(rows, volume=100.0))
    assert out["obv"].tolist() == [0.0, 100.0, 0.0, 0.0, 100.0]
    # money-flow multipliers: 0, 1/3, 0, 0 (high == low), 1
    assert out["ad"].tolist() == pytest.approx([0.0, 100 / 3, 100 / 3, 100 / 3, 100 / 3 + 100])


def test_mfi_extremes():
    up = frame_from_rows(trend_rows(40, 10.0, 0.5))
    assert ind.compute_all(up)["mfi14"].iloc[-1] == pytest.approx(100.0)       # money flowing in, none out
    down = frame_from_rows(trend_rows(40, 40.0, -0.5))
    assert ind.compute_all(down)["mfi14"].iloc[-1] == pytest.approx(0.0, abs=1e-9)


def test_vwmacd_needs_volume():
    df = make_ohlcv(120, seed=3)
    assert ind.compute_all(df)[["vwmacd", "vwmacd_signal"]].iloc[-1].notna().all()
    df["volume"] = 0.0
    out = ind.compute_all(df)
    assert out["vwmacd"].isna().all() and out["vwmacd_signal"].isna().all()
    assert (out["obv"] == 0).all() and (out["ad"] == 0).all()


def test_psar_and_supertrend_flip_after_a_collapse():
    rows = trend_rows(30, 100.0, 1.0, wick=0.2) + trend_rows(20, 130.0, -3.0, wick=0.2)
    out = ind.compute_all(frame_from_rows(rows))
    assert np.isnan(out["psar"].iloc[0]) and np.isnan(out["psar_dir"].iloc[0])
    assert (out["psar_dir"].iloc[1:31] == 1).all() and (out["psar"].iloc[1:31] < out["low"].iloc[1:31]).all()
    assert out["psar_dir"].iloc[31] == -1 and out["psar"].iloc[31] >= out["high"].iloc[31]
    assert (out["psar_dir"].iloc[31:] == -1).all() and (out["psar"].iloc[31:] >= out["high"].iloc[31:]).all()
    assert (out["st_dir"].iloc[:31] == 1).all() and (out["st_dir"].iloc[31:] == -1).all()
    assert (out["st"].iloc[31:] > out["close"].iloc[31:]).all()      # in a down-trend the line is the upper band


def _psar_reference(h, lo, c, step=0.02, cap=0.2):
    """Wilder / TA-Lib style: the SAR of the next bar is prepared at the end of every bar."""
    n = len(c)
    sar_out, dir_out = [np.nan] * n, [np.nan] * n
    is_long = c[1] >= c[0]
    sar = lo[0] if is_long else h[0]
    ep = h[0] if is_long else lo[0]
    af = step
    for i in range(1, n):
        if is_long:
            if lo[i] <= sar:                                    # the bar touched the SAR: flip to short
                is_long, sar = False, max(ep, h[i - 1], h[i])
                sar_out[i], dir_out[i] = sar, -1.0
                af, ep = step, lo[i]
                sar = max(sar + af * (ep - sar), h[i - 1], h[i])
            else:
                sar_out[i], dir_out[i] = sar, 1.0
                if h[i] > ep:
                    ep, af = h[i], min(af + step, cap)
                sar = min(sar + af * (ep - sar), lo[i - 1], lo[i])
        else:
            if h[i] >= sar:                                     # the bar touched the SAR: flip to long
                is_long, sar = True, min(ep, lo[i - 1], lo[i])
                sar_out[i], dir_out[i] = sar, 1.0
                af, ep = step, h[i]
                sar = min(sar + af * (ep - sar), lo[i - 1], lo[i])
            else:
                sar_out[i], dir_out[i] = sar, -1.0
                if lo[i] < ep:
                    ep, af = lo[i], min(af + step, cap)
                sar = max(sar + af * (ep - sar), h[i - 1], h[i])
    return np.array(sar_out), np.array(dir_out)


def test_psar_matches_reference_algorithm():
    for seed in (0, 1, 2):
        df = make_ohlcv(600, seed=seed, drift=0.0, vol=0.03)
        out = ind.compute_all(df)
        sar, direction = _psar_reference(df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy())
        np.testing.assert_allclose(out["psar"].to_numpy(), sar, rtol=1e-12, atol=1e-12, equal_nan=True)
        np.testing.assert_array_equal(out["psar_dir"].to_numpy()[1:], direction[1:])
        assert (np.diff(direction[1:]) != 0).sum() > 20            # the series really exercises the flips
        up, down = out["psar_dir"] == 1, out["psar_dir"] == -1
        assert (out["psar"][up] <= out["low"][up]).all() and (out["psar"][down] >= out["high"][down]).all()


def test_supertrend_matches_reference_algorithm():
    for seed in (0, 1, 2):
        df = make_ohlcv(600, seed=seed, drift=0.0, vol=0.02)
        out = ind.compute_all(df)
        h, lo, c = (df[k].to_numpy() for k in ("high", "low", "close"))
        tr = np.concatenate([[h[0] - lo[0]],
                             np.maximum.reduce([h[1:] - lo[1:], np.abs(h[1:] - c[:-1]), np.abs(lo[1:] - c[:-1])])])
        atr10 = _wilder(tr, 10)
        basic_up, basic_dn = (h + lo) / 2 + 3 * atr10, (h + lo) / 2 - 3 * atr10
        final_up, final_dn, direction = basic_up.copy(), basic_dn.copy(), np.ones(len(c))
        for i in range(1, len(c)):
            if basic_up[i] < final_up[i - 1] or c[i - 1] > final_up[i - 1]:
                final_up[i] = basic_up[i]
            else:
                final_up[i] = final_up[i - 1]
            if basic_dn[i] > final_dn[i - 1] or c[i - 1] < final_dn[i - 1]:
                final_dn[i] = basic_dn[i]
            else:
                final_dn[i] = final_dn[i - 1]
            direction[i] = 1 if c[i] > final_up[i - 1] else -1 if c[i] < final_dn[i - 1] else direction[i - 1]
        line = np.where(direction == 1, final_dn, final_up)
        np.testing.assert_allclose(out["st"].to_numpy(), line, rtol=1e-12, atol=1e-12)
        np.testing.assert_array_equal(out["st_dir"].to_numpy(), direction)
        assert (np.diff(direction) != 0).sum() > 5                 # both directions are exercised


def test_rsi_with_no_losses_or_no_movement():
    rising = ind.rsi(pd.Series(np.arange(10.0, 30.0)), 14)                   # gains only
    assert np.isnan(rising.iloc[0]) and (rising.iloc[1:] == 100.0).all()
    falling = ind.rsi(pd.Series(np.arange(30.0, 10.0, -1)), 14)              # losses only
    assert np.isnan(falling.iloc[0]) and (falling.iloc[1:] == 0.0).all()
    assert ind.rsi(pd.Series([10.0] * 20), 14).isna().all()                  # nothing moved: undefined, not 100
    flat_then_up = ind.rsi(pd.Series([10.0] * 6 + [11.0, 12.0, 13.0]), 14)
    assert flat_then_up.iloc[:6].isna().all() and (flat_then_up.iloc[6:] == 100.0).all()


def test_zero_denominators_give_nan_not_inf():
    flat = pd.DataFrame({"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1000.0},
                        index=pd.bdate_range("2024-01-01", periods=80))
    out = ind.compute_all(flat)
    assert not np.isinf(out.to_numpy(dtype=float)).any()
    undefined = ["rsi14", "mfi14", "stoch_k", "stochrsi_k", "willr14", "cci20", "bb_pctb", "uo"]
    assert out[undefined].iloc[-1].isna().all()                              # a flat series has no RSI, MFI, ...


def test_short_frames_and_extra_columns():
    base = make_ohlcv(60, seed=3)
    for n in (0, 1, 2, 5, 30):
        out = ind.compute_all(base.iloc[:n])
        assert len(out) == n and out.index.equals(base.index[:n])
        assert (out.dtypes == "float64").all()
    extra = base.copy()
    extra["adj_close"] = extra["close"] * 0.99
    extra["rsi14"] = 123.0                              # an existing column of the same name is replaced
    before = extra.copy()
    out = ind.compute_all(extra)
    pd.testing.assert_frame_equal(extra, before)        # the input is never modified
    assert out.columns.is_unique and (out["adj_close"] == extra["adj_close"]).all()
    assert (out["rsi14"].dropna() != 123.0).all()
    pd.testing.assert_frame_equal(ind.compute_all(out), out)


# ---------------------------------------------------------------------------------------------------
# Warm-up table
# ---------------------------------------------------------------------------------------------------

# values fixed by the plan owner; every other entry follows the same rule (see the comment above WARMUP)
GIVEN_WARMUP = {"ema200": 461, "ema50": 115, "ema20": 46, "ema21": 48, "ema9": 22, "ema10": 24,
                "rsi14": 62, "atr14": 62, "atr_pct": 62, "kc_mid": 90, "kc_up": 90, "kc_lo": 90,
                "st": 44, "st_dir": 44, "adx": 125, "pdi": 125, "ndi": 125,
                "macd": 85, "macd_signal": 85, "macd_hist": 85, "trix15": 130, "trix_signal": 130,
                "psar": 1, "obv": 1, "ad": 1}
# pure rolling-window columns (plus shifts / diffs): NaN for exactly WARMUP bars
WINDOWED = ("sma20 sma50 sma200 ich_tenkan ich_kijun ich_a ich_b ich_top ich_bot aroon_up aroon_down vi_plus "
            "vi_minus lr_slope20 stoch_k stoch_d willr14 cci20 roc10 mom10 uo ao kst kst_signal bb_mid bb_up "
            "bb_lo bb_pctb bb_width dc_up dc_lo dc_mid hv20 cmf20 mfi14 rvol20 vol_sma20 vwmacd "
            "traded_value_med20").split()


def test_warmup_table_covers_every_column():
    assert set(ind.WARMUP) == set(EXPECTED)
    assert all(type(bars) is int and bars >= 1 for bars in ind.WARMUP.values())
    for col, bars in GIVEN_WARMUP.items():
        assert ind.WARMUP[col] == bars, col


def test_warmup_matches_the_nan_prefix_of_the_columns():
    out = ind.compute_all(make_ohlcv(700, seed=17))
    for col in EXPECTED:
        valid = out[col].notna().to_numpy()
        first = int(valid.argmax())
        assert valid.any() and valid[first:].all(), col                 # no holes once the column has started
        if col in WINDOWED:
            assert first == ind.WARMUP[col], col                       # NaN for exactly `warm-up` bars
        else:
            assert first <= ind.WARMUP[col], col                       # recursive: defined early, reliable later


def test_warmup_single_stage_entries_follow_the_seed_weight_rule():
    # after `bars` bars the first bar still weighs (1 - alpha) ** bars in a single-stage recursion: about 1 %
    alpha = {**{f"ema{n}": 2 / (n + 1) for n in (9, 10, 20, 21, 50, 200)},
             "rsi14": 1 / 14, "atr14": 1 / 14, "atr_pct": 1 / 14, "st": 1 / 10, "st_dir": 1 / 10,
             "kc_up": 1 / 20, "kc_lo": 1 / 20}
    for col, a in alpha.items():
        weight = (1 - a) ** ind.WARMUP[col]
        assert 0.004 <= weight <= 0.0105, (col, weight)


def test_warmup_of_takes_the_maximum():
    assert ind.warmup_of(["sma20", "ema200", "rsi14"]) == 461
    assert ind.warmup_of(["ema9"]) == 22
    assert ind.warmup_of(["psar", "high"]) == 1
    assert ind.warmup_of(["close", "volume"]) == 0                      # raw prices need no warm-up
    assert ind.warmup_of([]) == 0
    with pytest.raises(KeyError):
        ind.warmup_of(["sma20", "not_a_column"])


# ---------------------------------------------------------------------------------------------------
# MFI rules, PSAR / SuperTrend with missing bars, CCI, exact values
# ---------------------------------------------------------------------------------------------------

def test_mfi_hand_case_and_no_flow_rules():
    prices = [10, 11, 12, 11, 12, 13, 12, 13, 14, 13, 12, 13, 14, 15, 14]
    out = ind.compute_all(frame_from_rows([(p, p, p, p) for p in prices], volume=100.0))
    # flat bars: typical price = close, money flow = 100 * price; over the last 14 bars the up-moves carry
    # 11700 of money flow and the down-moves 6200
    assert out["mfi14"].iloc[-1] == pytest.approx(100 * 11700 / (11700 + 6200))
    flat_then_up = ind.compute_all(frame_from_rows([(p, p, p, p) for p in [10.0] * 16 + [11.0, 12.0]]))["mfi14"]
    assert flat_then_up.iloc[:16].isna().all()                          # nothing moved: undefined, not 100
    assert (flat_then_up.iloc[16:] == 100.0).all()                      # money flowed in and none out
    # a zig-zag followed by a steady rally: the sum of outflows must be exactly 0 (not a float residue) as soon
    # as the last down-move (bar 8) has left the 14-bar window
    rally = ind.compute_all(frame_from_rows([(p, p, p, p) for p in [10, 12, 9, 13, 8, 12, 9, 14, 7, 12]
                                             + list(range(13, 53))]))["mfi14"]
    assert rally.iloc[21] < 100.0 and (rally.iloc[22:] == 100.0).all()


def test_psar_skips_bars_without_finite_high_low_close():
    df = make_ohlcv(150, seed=14, vol=0.02)
    clean_sar, clean_dir = ind.psar(df.iloc[3:])                        # reference: the frame without the broken head
    broken = df.copy()
    broken.loc[broken.index[0], "high"] = np.nan
    broken.loc[broken.index[1], "low"] = np.nan
    broken.loc[broken.index[2], "close"] = np.nan
    sar, direction = ind.psar(broken)
    assert sar.iloc[:4].isna().all() and direction.iloc[:4].isna().all()    # 3 broken bars + the seed bar
    assert sar.iloc[4:].notna().all() and direction.iloc[4:].isin([1.0, -1.0]).all()
    pd.testing.assert_series_equal(sar.iloc[3:], clean_sar, check_names=False, check_exact=True)
    pd.testing.assert_series_equal(direction.iloc[3:], clean_dir, check_names=False, check_exact=True)
    assert ind.compute_all(broken)["psar"].equals(sar)
    # a non-finite value counts as missing too, and fewer than two usable bars give all NaN
    infinite = df.copy()
    infinite.loc[infinite.index[0], "low"] = -np.inf
    sar_inf, _ = ind.psar(infinite)
    assert sar_inf.iloc[:2].isna().all() and sar_inf.iloc[2:].notna().all()
    assert ind.psar(df.assign(close=np.nan))[0].isna().all() and ind.psar(df.iloc[:1])[0].isna().all()
    # a hole in the middle is skipped as if the bar were not there
    gap = df.copy()
    gap.loc[gap.index[60], ["high", "low"]] = np.nan
    sar_gap, dir_gap = ind.psar(gap)
    assert np.isnan(sar_gap.iloc[60]) and np.isnan(dir_gap.iloc[60])
    ref_sar, ref_dir = ind.psar(df.drop(df.index[60]))
    pd.testing.assert_series_equal(sar_gap.drop(sar_gap.index[60]), ref_sar, check_names=False, check_exact=True)
    pd.testing.assert_series_equal(dir_gap.drop(dir_gap.index[60]), ref_dir, check_names=False, check_exact=True)


def test_supertrend_recovers_from_leading_nan_rows():
    df = make_ohlcv(150, seed=15, vol=0.02)
    clean_line, clean_dir = ind.supertrend(df.iloc[3:])
    broken = df.copy()
    broken.loc[broken.index[:3], ["open", "high", "low", "close"]] = np.nan
    line, direction = ind.supertrend(broken)
    assert line.iloc[:3].isna().all() and direction.iloc[:3].isna().all()
    pd.testing.assert_series_equal(line.iloc[3:], clean_line, check_names=False, check_exact=True)
    pd.testing.assert_series_equal(direction.iloc[3:], clean_dir, check_names=False, check_exact=True)


def _assert_close_same_nans(got, want):
    """Identical NaN positions, and values equal to 1e-12 relative (no assumption about the summation order)."""
    got, want = np.asarray(got, dtype=float), np.asarray(want, dtype=float)
    assert (np.isnan(got) == np.isnan(want)).all()
    np.testing.assert_allclose(got, want, rtol=1e-12, atol=0)


def test_cci_mean_abs_dev_matches_rolling_apply():
    def reference(x, n):
        return x.rolling(n).apply(lambda w: np.mean(np.abs(w - w.mean())), raw=True)

    for seed, base in ((0, 100.0), (1, 0.05), (2, 3e5)):
        tp = make_ohlcv(500, seed=seed, base=base)["close"]
        for n in (1, 5, 20):
            got, want = ind.mean_abs_dev(tp, n), reference(tp, n)
            assert got.index.equals(want.index) and got.iloc[:n - 1].isna().all()
            _assert_close_same_nans(got, want)
    gap = make_ohlcv(100, seed=3)["close"]
    gap.iloc[40] = np.nan                                               # windows that touch the NaN are NaN
    _assert_close_same_nans(ind.mean_abs_dev(gap, 20), reference(gap, 20))
    assert ind.mean_abs_dev(gap.iloc[:10], 20).isna().all()             # shorter than the window
    # and the CCI built on it equals the textbook formula with the rolling-apply deviation
    df = make_ohlcv(300, seed=4)
    tp = (df["high"] + df["low"] + df["close"]) / 3
    expected = (tp - tp.rolling(20).mean()) / (0.015 * reference(tp, 20))
    cci = ind.cci(df, 20)
    assert cci.index.equals(expected.index)
    _assert_close_same_nans(cci, expected)


def test_sma_and_ema_columns_on_a_ramp():
    n_bars = 600                                                        # close = 1, 2, ..., 600 on flat bars
    out = ind.compute_all(frame_from_rows([(i, i, i, i) for i in range(1, n_bars + 1)]))
    last = out.iloc[-1]
    for n in (20, 50, 200):
        assert last[f"sma{n}"] == pytest.approx(n_bars - (n - 1) / 2)
    for n in (9, 10, 20, 21, 50, 200):
        a = 2 / (n + 1)                                  # an EMA trails a unit ramp by (1 - a) / a, less the seed
        assert last[f"ema{n}"] == pytest.approx(n_bars - (1 - a) / a * (1 - (1 - a) ** (n_bars - 1)))
    assert last["bb_mid"] == pytest.approx(n_bars - 9.5) and last["kc_mid"] == pytest.approx(last["ema20"])
    assert last["vwmacd"] == pytest.approx(7.0) and last["vwmacd_signal"] == pytest.approx(7.0)   # vwma = sma here


def test_rsi14_and_stochrsi_on_an_alternating_series():
    close = pd.Series([100.0 + (i % 2) for i in range(300)])            # +1, -1, +1, ... and the last bar is up
    # Wilder steady state for alternating +-1 with a = 1/14: RSI = 100 / (2 - a) after an up bar and
    # 100 (1 - a) / (2 - a) after a down bar
    assert ind.rsi(close, 14).iloc[-1] == pytest.approx(100 * 14 / 27)
    assert ind.rsi(close.iloc[:-1], 14).iloc[-1] == pytest.approx(100 * 13 / 27)
    out = ind.compute_all(frame_from_rows([(c, c, c, c) for c in close]))
    # the RSI is at the top of its 14-bar range after an up bar and at the bottom after a down bar: 100, 0, 100
    assert out["stochrsi_k"].iloc[-1] == pytest.approx(200 / 3)
    assert out["stochrsi_d"].iloc[-1] == pytest.approx(500 / 9)


def test_willr_keltner_bollinger_hand_values():
    rows = [(15, 16, 14, 15)] * 20
    rows[10], rows[12], rows[19] = (15, 20, 14, 15), (15, 16, 10, 15), (13, 14, 12, 12.5)
    # highest high 20, lowest low 10 over the last 14 bars, close 12.5: a quarter of the way up the range
    assert ind.compute_all(frame_from_rows(rows))["willr14"].iloc[-1] == pytest.approx(-75.0)
    flat = ind.compute_all(frame_from_rows([(100, 101, 99, 100)] * 60)).iloc[-1]      # true range 2 on every bar
    assert flat["kc_mid"] == pytest.approx(100.0) and flat["kc_lo"] == pytest.approx(96.0)
    assert flat["bb_mid"] == pytest.approx(100.0) and flat["bb_up"] == flat["bb_lo"]


def test_aroon_tie_takes_the_most_recent_extreme():
    rows = [(9.5, 10, 9, 9.5)] * 40
    rows[39 - 10] = rows[39 - 3] = (9.5, 20, 1, 9.5)                    # equal highs (and lows) 10 and 3 bars back
    out = ind.compute_all(frame_from_rows(rows))
    assert out["aroon_up"].iloc[-1] == pytest.approx(88.0)              # 100 * (25 - 3) / 25, not 100 * (25 - 10) / 25
    assert out["aroon_down"].iloc[-1] == pytest.approx(88.0)


# ---------------------------------------------------------------------------------------------------
# Non-positive prices and warnings
# ---------------------------------------------------------------------------------------------------

def test_hist_vol_ignores_non_positive_closes():
    df = make_ohlcv(120, seed=16)
    df.loc[df.index[30], ["open", "high", "low", "close"]] = 0.0
    df.loc[df.index[31], "close"] = -5.0
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        hv = ind.hist_vol(df["close"], 20)
    # the returns of bars 30, 31 and 32 are undefined, so every 20-return window touching them is NaN
    assert hv.iloc[20:30].notna().all() and hv.iloc[30:52].isna().all() and hv.iloc[52:].notna().all()


def test_compute_all_emits_no_warnings_on_degenerate_frames():
    ok = make_ohlcv(120, seed=18)
    non_positive = ok.copy()
    non_positive.loc[non_positive.index[30], ["open", "high", "low", "close"]] = 0.0
    non_positive.loc[non_positive.index[31], "close"] = -5.0
    holes = ok.copy()
    holes.loc[holes.index[:3], ["open", "high", "low", "close"]] = np.nan
    holes.loc[holes.index[60], ["high", "low"]] = np.nan
    flat = pd.DataFrame({"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1000.0},
                        index=pd.bdate_range("2024-01-01", periods=80))
    frames = (non_positive, holes, flat, ok.assign(volume=0.0), ok.iloc[:0], ok.iloc[:1], ok.iloc[:5])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for frame in frames:
            out = ind.compute_all(frame)
            assert len(out) == len(frame) and not np.isinf(out.to_numpy(dtype=float)).any()
