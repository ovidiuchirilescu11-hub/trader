import os

import numpy as np
import pandas as pd
import pytest

from trader.data.prices import PriceStore, yf_download

pytestmark = pytest.mark.skipif(os.environ.get("TRADER_LIVE") != "1", reason="network")

SYMBOLS = ["AAPL", "SAP.DE", "BTC-USD", "EURUSD=X", "GC=F", "TLV.RO"]


def assert_ohlcv_convention(df):
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert set(df.dtypes) == {np.dtype("float64")}
    idx = df.index
    assert idx.tz is None and (idx == idx.normalize()).all()          # tz-naive, midnight
    assert idx.is_monotonic_increasing and idx.is_unique
    assert not df.isna().any().any()
    assert (df[["open", "high", "low", "close"]] > 0).all().all()
    assert (df["high"] >= df[["open", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "close"]].min(axis=1)).all()


def test_live_daily(tmp_path):
    out = PriceStore(tmp_path).daily(SYMBOLS)
    assert set(out) == set(SYMBOLS)
    assert all(len(v) > 1000 for v in out.values())
    for df in out.values():
        assert_ohlcv_convention(df)
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    assert today - out["AAPL"].index[-1] < pd.Timedelta(days=6)         # a long weekend at most, not a stale feed

    # a second, incremental refresh must not mistake itself for a split or dividend re-adjustment
    calls = []

    def recording(symbols, start=None, period=None, interval="1d", errors=None, state=None):
        calls.append((list(symbols), start, period))
        return yf_download(symbols, start=start, period=period, interval=interval, errors=errors, state=state)

    again = PriceStore(tmp_path, downloader=recording).daily(SYMBOLS)
    assert calls and all(start is not None for _, start, _ in calls), calls     # no full re-download
    assert set(again) == set(SYMBOLS) and all(len(again[s]) >= len(out[s]) for s in SYMBOLS)
    for df in again.values():
        assert_ohlcv_convention(df)


def test_live_intraday(tmp_path):
    out = PriceStore(tmp_path).intraday(["AAPL", "BTC-USD"])
    assert set(out) == {"AAPL", "BTC-USD"}
    assert all(str(v.index.tz) == "UTC" for v in out.values())
    now = pd.Timestamp.now(tz="UTC")
    assert all(v.index[-1] + pd.Timedelta(minutes=15) <= now for v in out.values())    # no bar still forming
