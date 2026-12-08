import logging
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader import config
from trader.data import prices
from trader.data.prices import PriceStore, YahooState, clean, yf_download

COLS = ["open", "high", "low", "close", "volume"]


class FakeDL:
    def __init__(self, frames):
        self.frames, self.calls = frames, []

    def __call__(self, symbols, start=None, period=None, interval="1d"):
        self.calls.append((tuple(symbols), start, period, interval))
        return {s: self.frames[s] for s in symbols if s in self.frames}


class SeqDL:
    """Answers call n with frames[n] (an empty answer once the script runs out)."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, symbols, start=None, period=None, interval="1d"):
        self.calls.append((tuple(symbols), start, period, interval))
        frames = self.answers.pop(0) if self.answers else {}
        return {s: frames[s] for s in symbols if s in frames}


class FakeYF:
    """Stands in for the yfinance module: handler(tickers, kwargs) returns a frame or raises."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def download(self, tickers, **kw):
        self.calls.append((list(tickers), kw))
        return self.handler(list(tickers), kw)


class RateLimitedYF:
    """A Yahoo that answers the first `ok` ticker requests and refuses everything after that, the canary
    included, the way a rate limit looks through yfinance: all-NaN frames and, if asked to, the ERROR line
    that yfinance logs for the refused tickers. `frames` gives single tickers their own bars."""

    def __init__(self, ok, frames=None, log_errors=False):
        self.left, self.frames, self.log_errors = ok, frames or {}, log_errors
        self.calls, self.tickers = [], 0
        self.default = make_ohlcv(5)
        self.empty = dead_frame(self.default.index)

    def download(self, tickers, **kw):
        self.calls.append((list(tickers), kw))
        out, refused = {}, []
        for t in tickers:
            self.tickers += 1
            if self.left > 0:
                self.left -= 1
                out[t] = self.frames.get(t, self.default)
            else:
                out[t] = self.empty
                refused.append(t)
        if refused and self.log_errors:
            logging.getLogger("yfinance").error(
                "%s: YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')", refused)
        return yf_frame(out)

    def canary_calls(self):
        """The calls that asked for the first canary alone: one per warm-up and one per round of probes."""
        return [c for c in self.calls if c[0] == [prices.CANARY]]

    def probe_calls(self):
        """All single-canary calls (a failing round of probes asks every canary)."""
        return [c for c in self.calls if len(c[0]) == 1 and c[0][0] in prices.CANARIES]


def cap(df):
    """Capitalised column names, as yfinance returns them."""
    return df.rename(columns=str.capitalize)


def yf_frame(frames):
    """Imitates yf.download(group_by='ticker'): (Ticker, Price) columns on the union of the indexes."""
    return pd.concat([cap(f) for f in frames.values()], axis=1, sort=True,
                     keys=list(frames), names=["Ticker", "Price"])


def dead_frame(index):
    """What yfinance returns for a symbol without data: all-NaN columns."""
    return pd.DataFrame(np.nan, index=index, columns=["Open", "High", "Low", "Close", "Volume"])


def use_fake_yf(monkeypatch, handler):
    fake = FakeYF(handler)
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    return fake


def same(a, b):
    assert list(a.index) == list(b.index)
    assert list(a.columns) == list(b.columns)
    np.testing.assert_allclose(a.to_numpy(), b.to_numpy())


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    """Nothing in here waits for real: the sleeps are recorded instead."""
    calls = []
    monkeypatch.setattr(prices.time, "sleep", calls.append)
    return calls


@pytest.fixture(autouse=True)
def no_warm_up(monkeypatch):
    """The warm-up call is one more request in every call log; the tests that care switch it on."""
    monkeypatch.setattr(prices, "WARM_UP", False)


@pytest.fixture(autouse=True)
def far_future_today(monkeypatch):
    """Synthetic bars start in 2022 and some series run into 2028: 'today' is pinned beyond all of them, so
    that nothing is mistaken for a future-dated row. The tests about that set their own date."""
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2100-01-01", tz="UTC"))


# --------------------------------------------------------------------------------------- clean


def test_clean_fixes_bad_rows():
    df = make_ohlcv(10)
    df.iloc[3, df.columns.get_loc("close")] = 0
    df.iloc[4, df.columns.get_loc("high")] = df["low"].iloc[4] - 1
    out = clean(df)
    assert len(out) == 9
    assert (out["high"] >= out[["open", "close"]].max(axis=1)).all()


def test_clean_sorts_and_keeps_last_duplicate():
    df = make_ohlcv(5)
    newer = df.iloc[[1]].copy()
    newer["volume"] = 7.0
    out = clean(pd.concat([df.iloc[::-1], newer]))
    assert len(out) == 5 and out.index.is_monotonic_increasing and out.index.is_unique
    assert out["volume"].iloc[1] == 7.0


def test_clean_fills_missing_values_and_drops_unusable_closes():
    df = make_ohlcv(6)
    df.iloc[1, df.columns.get_loc("open")] = np.nan
    df.iloc[2, df.columns.get_loc("volume")] = np.nan
    df.iloc[3, df.columns.get_loc("close")] = np.nan
    df.iloc[4, df.columns.get_loc("close")] = np.inf
    out = clean(df)
    assert len(out) == 4                                        # rows 3 and 4 are gone
    assert out["open"].iloc[1] == out["close"].iloc[0]          # missing open -> the previous close
    assert out["volume"].iloc[2] == 0
    assert not out.isna().any().any()


def test_clean_missing_open_is_the_previous_valid_close():
    df = make_ohlcv(5)
    df.iloc[1, df.columns.get_loc("close")] = np.nan            # not a bar
    df.iloc[2, df.columns.get_loc("open")] = np.nan
    df.iloc[0, df.columns.get_loc("open")] = np.nan             # first bar: nothing before it
    out = clean(df)
    assert len(out) == 4
    assert out["open"].iloc[0] == out["close"].iloc[0]          # ... so its own close
    assert out["open"].iloc[1] == out["close"].iloc[0]          # skips the dropped row 1
    assert (out["high"] >= out[["open", "close"]].max(axis=1)).all()
    assert (out["low"] <= out[["open", "close"]].min(axis=1)).all()


def test_clean_treats_non_positive_high_low_as_missing():
    df = make_ohlcv(4)
    df.iloc[1, df.columns.get_loc("low")] = 0.0
    df.iloc[2, df.columns.get_loc("high")] = 0.0
    out = clean(df)
    assert len(out) == 4 and (out["low"] > 0).all() and (out["high"] > 0).all()
    assert (out["low"] <= out[["open", "close"]].min(axis=1)).all()
    assert (out["high"] >= out[["open", "close"]].max(axis=1)).all()


def test_clean_returns_float64_ohlcv_even_when_empty():
    out = clean(make_ohlcv(5).iloc[:0])
    assert out.empty and list(out.columns) == COLS and set(out.dtypes) == {np.dtype("float64")}
    assert clean(pd.DataFrame()).empty


# ------------------------------------------------------------------------- PriceStore.daily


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


def test_daily_frames_follow_the_ohlcv_convention(tmp_path):
    df = make_ohlcv(20)
    # tz-aware exchange-local timestamps (midnight in Tokyo would be the previous day in UTC)
    df.index = pd.date_range("2024-01-02", periods=20, freq="B", tz="Asia/Tokyo") + pd.Timedelta(hours=9)
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": df})).daily(["AAA"])["AAA"]
    expected = pd.bdate_range("2024-01-02", periods=20)
    assert out.index.tz is None and (out.index == out.index.normalize()).all()
    assert [d.date() for d in out.index] == [d.date() for d in expected]     # exchange-local dates
    assert list(out.columns) == COLS and set(out.dtypes) == {np.dtype("float64")}
    # and it survives the parquet round trip
    again = PriceStore(tmp_path, downloader=FakeDL({})).daily(["AAA"], refresh=False)["AAA"]
    same(again, out)


def test_default_cache_dir_comes_from_config():
    assert PriceStore().cache_dir == config.CACHE_DAILY


def test_yahoo_cache_dir_sits_next_to_the_price_caches():
    assert config.CACHE_YF == config.VAR / "cache" / "yf"


def test_refresh_false_returns_cache_without_network(tmp_path):
    full = make_ohlcv(120)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full})).daily(["AAA"])
    dl = FakeDL({"BBB": full})
    store = PriceStore(tmp_path, downloader=dl)
    out = store.daily(["AAA", "BBB"], refresh=False)
    assert list(out) == ["AAA"] and len(out["AAA"]) == 120
    assert dl.calls == []                       # no network at all
    assert store.errors == {"BBB": prices.ERR_UNCACHED}     # the uncached symbol is reported, not fetched


@pytest.mark.parametrize("symbol, stem", [("^GSPC", "IDX_GSPC"), ("GC=F", "GC_F"), ("EURUSD=X", "EURUSD_X"),
                                          ("SAP.DE", "SAP.DE"), ("BRK-B", "BRK-B")])
def test_cache_files_are_named_by_slug(tmp_path, symbol, stem):
    assert prices._slug(symbol) == stem
    cache = tmp_path / "nested" / "daily"       # created on demand
    PriceStore(cache, downloader=FakeDL({symbol: make_ohlcv(30)})).daily([symbol])
    assert (cache / f"{stem}.parquet").exists()


def test_cache_files_are_written_through_unique_temp_files(tmp_path, monkeypatch):
    made, real = [], tempfile.mkstemp

    def spy(*args, **kwargs):
        made.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(prices.tempfile, "mkstemp", spy)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": make_ohlcv(30)})).daily(["AAA"])
    assert made == [{"dir": tmp_path, "suffix": ".tmp"}]
    assert [p.name for p in tmp_path.iterdir()] == ["AAA.parquet"]          # nothing left behind


def test_temp_files_left_by_an_interrupted_run_are_swept(tmp_path):
    old, fresh = tmp_path / "tmpold.tmp", tmp_path / "tmpfresh.tmp"
    for path in (old, fresh):
        path.write_bytes(b"half a file")
    long_ago = time.time() - 2 * prices.STALE_TEMP_SECONDS
    os.utime(old, (long_ago, long_ago))
    PriceStore(tmp_path, downloader=FakeDL({"AAA": make_ohlcv(30)})).daily(["AAA"])
    assert not old.exists() and fresh.exists()                  # the fresh one may be another run's live write


def test_failed_refresh_returns_cached_frame_and_records_error(tmp_path):
    full = make_ohlcv(100)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full})).daily(["AAA"])
    store = PriceStore(tmp_path, downloader=FakeDL({}))
    out = store.daily(["AAA"])
    assert len(out["AAA"]) == 100 and store.errors == {"AAA": prices.ERR_DEAD}


class YFRateLimitError(Exception):
    """Same name as yfinance's, which is what the classification goes by."""


def test_downloader_exception_is_isolated(tmp_path):
    PriceStore(tmp_path, downloader=FakeDL({"AAA": make_ohlcv(100)})).daily(["AAA"])

    def boom(symbols, start=None, period=None, interval="1d"):
        raise ConnectionError("offline")

    store = PriceStore(tmp_path, downloader=boom)
    out = store.daily(["AAA", "BBB"])
    assert list(out) == ["AAA"]                              # cache still served
    assert store.errors["AAA"] == store.errors["BBB"] == f"{prices.ERR_NET}: ConnectionError: offline"


def test_downloader_rate_limit_exception_is_told_apart(tmp_path):
    def limited(symbols, start=None, period=None, interval="1d"):
        raise YFRateLimitError("Too Many Requests. Rate limited. Try after a while.")

    store = PriceStore(tmp_path, downloader=limited)
    assert store.daily(["AAA"]) == {} and store.errors["AAA"].startswith(prices.ERR_RATE)


def test_errors_are_reset_when_a_symbol_is_fetched_again(tmp_path):
    dl = FakeDL({})
    store = PriceStore(tmp_path, downloader=dl)
    store.daily(["AAA"])
    assert "AAA" in store.errors
    dl.frames["AAA"] = make_ohlcv(30)
    assert "AAA" in store.daily(["AAA"]) and store.errors == {}


def test_incremental_calls_group_symbols_by_start_date(tmp_path):
    a, b, c = make_ohlcv(100), make_ohlcv(100, seed=1), make_ohlcv(90, seed=2)   # c ends 10 bdays earlier
    PriceStore(tmp_path, downloader=FakeDL({"AAA": a, "BBB": b, "CCC": c})).daily(["AAA", "BBB", "CCC"])
    dl = FakeDL({"AAA": a, "BBB": b, "CCC": c, "DDD": make_ohlcv(100, seed=3)})
    PriceStore(tmp_path, downloader=dl).daily(["AAA", "BBB", "CCC", "DDD"])
    start_ab = (a.index[-1] - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    start_c = (c.index[-1] - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    assert start_ab != start_c
    assert dl.calls == [                        # the big incremental group first, the never-seen symbols last
        (("AAA", "BBB"), start_ab, None, "1d"),
        (("CCC",), start_c, None, "1d"),
        (("DDD",), None, "5y", "1d"),
    ]


def test_overlapping_rows_take_the_new_values(tmp_path):
    full = make_ohlcv(120)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full.iloc[:100]})).daily(["AAA"])
    revised = full.iloc[90:].copy()
    revised.iloc[9, revised.columns.get_loc("volume")] = 5.0        # bar 99 was revised
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": revised})).daily(["AAA"])["AAA"]
    assert len(out) == 120 and out["volume"].iloc[99] == 5.0
    same(out.drop(out.index[99]), full.drop(full.index[99]))


def test_cache_is_trimmed_to_history_years_plus_30_days(tmp_path):
    full = make_ohlcv(1700)                                         # about 6.5 years of business days
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full.iloc[:1600]})).daily(["AAA"])
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": full.iloc[1590:]})).daily(["AAA"])["AAA"]
    cutoff = full.index[-1] - pd.DateOffset(years=config.HISTORY_YEARS) - pd.Timedelta(days=30)
    assert out.index[-1] == full.index[-1] and out.index[0] >= cutoff
    assert out.index[0] - cutoff < pd.Timedelta(days=5)             # ... and nothing more was thrown away
    assert len(out) < len(full)
    on_disk = PriceStore(tmp_path, downloader=FakeDL({})).daily(["AAA"], refresh=False)["AAA"]
    same(on_disk, out)


# -- split / dividend re-adjustment


def readjusted(df, pct, ex_bar):
    """Yahoo's view after a dividend of `pct` goes ex on bar `ex_bar`: every earlier price is scaled down."""
    adj = df.copy()
    adj.loc[adj.index < df.index[ex_bar], ["open", "high", "low", "close"]] *= 1 - pct
    return adj


def test_changed_price_adjustment_triggers_full_redownload(tmp_path):
    full = make_ohlcv(150)
    stale = full.iloc[:120].copy()
    stale[["open", "high", "low", "close"]] *= 2.0              # cached before a 1:2 split
    PriceStore(tmp_path, downloader=FakeDL({"AAA": stale})).daily(["AAA"])
    dl = FakeDL({"AAA": full})
    out = PriceStore(tmp_path, downloader=dl).daily(["AAA"])["AAA"]
    assert [c[1:] for c in dl.calls][1] == (None, "5y", "1d")   # second call: complete history
    same(out, full)                                             # nothing of the stale history is left


def test_a_dividend_of_0_3_percent_is_caught_and_the_redownloads_are_batched(tmp_path):
    a, b, c = make_ohlcv(150), make_ohlcv(150, seed=1), make_ohlcv(150, seed=2)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": a.iloc[:120], "BBB": b.iloc[:120], "CCC": c.iloc[:120]})
               ).daily(["AAA", "BBB", "CCC"])
    adj_a, adj_b = readjusted(a, 0.003, 125), readjusted(b, 0.003, 125)       # 0.3%: the old 0.5% guard missed it
    dl = SeqDL({"AAA": adj_a.iloc[112:], "BBB": adj_b.iloc[112:], "CCC": c.iloc[112:]},
               {"AAA": adj_a, "BBB": adj_b})
    out = PriceStore(tmp_path, downloader=dl).daily(["AAA", "BBB", "CCC"])
    assert len(dl.calls) == 2 and dl.calls[1] == (("AAA", "BBB"), None, "5y", "1d")   # one batch, CCC untouched
    same(out["AAA"], adj_a)
    same(out["BBB"], adj_b)
    same(out["CCC"], c)


def test_an_unchanged_history_is_not_downloaded_again(tmp_path):
    full = make_ohlcv(150)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full.iloc[:120]})).daily(["AAA"])
    dl = FakeDL({"AAA": full.iloc[112:]})
    PriceStore(tmp_path, downloader=dl).daily(["AAA"])
    assert len(dl.calls) == 1


def test_a_download_that_shares_no_date_with_the_cache_is_not_glued_on(tmp_path):
    old = make_ohlcv(100, start="2022-01-03", base=100.0)
    new = make_ohlcv(20, seed=5, start="2026-11-02", base=5.0)       # a reused ticker: another company altogether
    PriceStore(tmp_path, downloader=FakeDL({"AAA": old})).daily(["AAA"])
    dl = SeqDL({"AAA": new}, {"AAA": new})
    out = PriceStore(tmp_path, downloader=dl).daily(["AAA"])["AAA"]
    assert [c[1:] for c in dl.calls][1] == (None, "5y", "1d")
    same(out, new)                                                   # none of the old company's bars survive


def test_a_download_that_shares_no_date_with_a_fresh_cache_replaces_it_whatever_its_length(tmp_path):
    # (with a stale cache any answer is taken anyway: this is the case that only the no-overlap rule decides)
    old = make_ohlcv(100).iloc[0::5]                                 # bars on days 0, 5, 10 ... 95
    new = make_ohlcv(100, seed=5, base=5.0).iloc[22::5]              # another company: days 22, 27 ... 97, none shared
    PriceStore(tmp_path, downloader=FakeDL({"AAA": old})).daily(["AAA"])
    store = PriceStore(tmp_path, downloader=SeqDL({"AAA": new}, {"AAA": new}))
    out = store.daily(["AAA"])["AAA"]
    same(out, new)                                                   # it starts weeks after the old cache did
    assert store.summary["readjust_refused"] == store.summary["readjust_shortened"] == 0 and not store.errors


def test_failed_redownload_keeps_the_old_cache_untouched(tmp_path):
    full = make_ohlcv(150)
    stale = full.iloc[:120].copy()
    stale[["open", "high", "low", "close"]] *= 2.0
    PriceStore(tmp_path, downloader=FakeDL({"AAA": stale})).daily(["AAA"])
    store = PriceStore(tmp_path, downloader=SeqDL({"AAA": full}, {}))
    out = store.daily(["AAA"])["AAA"]
    assert len(out) == 120 and np.isclose(out["close"].iloc[-1], stale["close"].iloc[-1])
    assert store.errors["AAA"].startswith(prices.ERR_READJUST)
    kept = PriceStore(tmp_path, downloader=FakeDL({})).daily(["AAA"], refresh=False)["AAA"]
    assert len(kept) == 120                                     # the next run tries again from this state


def test_a_truncated_full_redownload_does_not_replace_the_cache(tmp_path):
    full = make_ohlcv(1300)                                     # about five years
    cached = full.iloc[:1296]                                   # (a fresh cache: four sessions behind the download)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": cached})).daily(["AAA"])
    adj = readjusted(full, 0.003, 1297)                         # a 0.3% dividend goes ex after the last cached bar
    dl = SeqDL({"AAA": adj.iloc[1288:]}, {"AAA": adj.iloc[-60:]})      # and Yahoo answers the full request with 60 bars
    store = PriceStore(tmp_path, downloader=dl)
    out = store.daily(["AAA"])["AAA"]
    same(out, cached)                                           # all 1,296 bars are still there
    assert store.errors["AAA"].startswith(prices.ERR_READJUST) and "istoric incomplet" in store.errors["AAA"]
    assert store.summary["readjusted"] == 1 and store.summary["readjust_refused"] == 1
    assert store.summary["readjust_shortened"] == 0
    same(PriceStore(tmp_path, downloader=FakeDL({})).daily(["AAA"], refresh=False)["AAA"], cached)   # file untouched
    # the next run, answered properly, brings the adjusted history in
    again = PriceStore(tmp_path, downloader=SeqDL({"AAA": adj.iloc[1288:]}, {"AAA": adj})).daily(["AAA"])["AAA"]
    same(again, adj)


# -- a full re-download is judged by where a healthy one would start
#
# A healthy 5y download begins HISTORY_YEARS before its own last bar, whatever the cache looks like: a cache
# that lags by L days begins L days earlier than a current download does, which must not make a complete
# download look truncated. The cache's own first bar is the yardstick only for a cache shorter than that.

LAST_SESSION = pd.Timestamp("2026-12-07")                       # a Monday


def long_history(end=LAST_SESSION):
    """Random-walk bars from 2019 up to `end`: more than the cache keeps."""
    return make_ohlcv(len(pd.bdate_range("2019-01-01", end)), start="2019-01-01")


def steady_cache(path, world, last):
    """The cache as the store leaves it after months of daily runs: HISTORY_YEARS + 30 days of bars, up to `last`."""
    first = last - pd.DateOffset(years=config.HISTORY_YEARS) - pd.Timedelta(days=prices.TRIM_EXTRA_DAYS)
    rows = world[(world.index >= first) & (world.index <= last)]
    PriceStore(path, downloader=FakeDL({"AAA": rows})).daily(["AAA"])
    return rows


class Yahoo:
    """Serves `data` the way a healthy Yahoo does: `start` gives the rows from that date, a full request the rows
    from HISTORY_YEARS before the last bar, or from `full_from` to imitate an answer that is cut short."""

    def __init__(self, data, full_from=None):
        self.data, self.full_from, self.calls = data, full_from, []

    def __call__(self, symbols, start=None, period=None, interval="1d"):
        self.calls.append("full" if period else "incr")
        first = pd.Timestamp(start) if start else (
            self.full_from or self.data.index[-1] - pd.DateOffset(years=config.HISTORY_YEARS))
        return {s: self.data[self.data.index >= first] for s in symbols}


@pytest.mark.parametrize("lag", [7, 14, 21, 30, 90])
def test_a_cache_that_lags_takes_a_healthy_full_redownload_and_catches_up(tmp_path, lag):
    # the job did not run for `lag` days and a dividend went ex meanwhile
    world = long_history()
    last = world.index[world.index <= LAST_SESSION - pd.Timedelta(days=lag)][-1]
    steady_cache(tmp_path, world, last)
    adj = readjusted(world, 0.003, world.index.get_loc(last) + 2)
    for run in (1, 2):                                          # (a refusal would repeat on every run)
        yahoo = Yahoo(adj)
        store = PriceStore(tmp_path, downloader=yahoo)
        out = store.daily(["AAA"])["AAA"]
        assert out.index[-1] == LAST_SESSION and "AAA" not in store.errors
        assert store.summary["readjusted"] == (1 if run == 1 else 0)
        assert store.summary["readjust_refused"] == store.summary["readjust_shortened"] == 0
        assert yahoo.calls == (["incr", "full"] if run == 1 else ["incr"])
    same(out, adj[adj.index >= LAST_SESSION - pd.DateOffset(years=config.HISTORY_YEARS)])


@pytest.mark.parametrize("beyond_the_slack, accepted", [(False, True), (True, False)])
def test_a_full_redownload_may_start_a_little_after_five_years_before_its_last_bar(tmp_path, beyond_the_slack,
                                                                                    accepted):
    world = long_history()
    cache = steady_cache(tmp_path, world, world.index[-4])      # a fresh cache: three sessions behind
    adj = readjusted(world, 0.003, len(world) - 2)              # a dividend went ex a session ago
    yardstick = LAST_SESSION - pd.DateOffset(years=config.HISTORY_YEARS)
    assert cache.index[0] < yardstick                           # (the cache starts earlier than a 5y download)
    limit = yardstick + pd.Timedelta(days=prices.REDOWNLOAD_SLACK_DAYS)
    start = adj.index[adj.index > limit][0] if beyond_the_slack else adj.index[adj.index <= limit][-1]
    store = PriceStore(tmp_path, downloader=Yahoo(adj, full_from=start))
    out = store.daily(["AAA"])["AAA"]
    same(out, adj.loc[start:] if accepted else cache)
    assert store.summary["readjust_refused"] == (0 if accepted else 1) and store.summary["readjust_shortened"] == 0


@pytest.mark.parametrize("beyond_the_slack, accepted", [(False, True), (True, False)])
def test_a_young_listing_is_judged_by_the_start_of_its_own_cache(tmp_path, beyond_the_slack, accepted):
    # a cache shorter than HISTORY_YEARS began when the instrument did: a download that starts more than
    # REDOWNLOAD_SLACK_DAYS after it has lost the first weeks of the history
    full = make_ohlcv(400)                                      # 1.5 years: "5y before the last bar" lies before it
    PriceStore(tmp_path, downloader=FakeDL({"AAA": full.iloc[:395]})).daily(["AAA"])    # five sessions behind
    adj = readjusted(full, 0.003, 397)
    limit = full.index[0] + pd.Timedelta(days=prices.REDOWNLOAD_SLACK_DAYS)
    start = adj.index[adj.index > limit][0] if beyond_the_slack else adj.index[adj.index <= limit][-1]
    dl = SeqDL({"AAA": adj.iloc[387:]}, {"AAA": adj.loc[start:]})
    out = PriceStore(tmp_path, downloader=dl).daily(["AAA"])["AAA"]
    same(out, adj.loc[start:] if accepted else full.iloc[:395])


# -- ... unless the cache has stopped updating

@pytest.mark.parametrize("gap, taken", [(10, False), (11, True)])
def test_a_truncated_redownload_is_taken_once_the_cache_is_more_than_ten_days_behind(tmp_path, caplog, gap, taken):
    world = long_history()                                      # ends on a Monday: the day `gap` days back is a session
    last = LAST_SESSION - pd.Timedelta(days=gap)
    assert last in world.index
    cache = steady_cache(tmp_path, world, last)
    adj = readjusted(world, 0.003, world.index.get_loc(last) + 2)
    cut = LAST_SESSION - pd.DateOffset(years=config.HISTORY_YEARS) + pd.Timedelta(days=200)    # 200 days too late
    store = PriceStore(tmp_path, downloader=Yahoo(adj, full_from=cut))
    with caplog.at_level(logging.WARNING, logger="trader.data.prices"):
        out = store.daily(["AAA"])["AAA"]
    warned = [r for r in caplog.records if "AAA" in r.getMessage() and "shorter history" in r.getMessage()]
    if taken:
        same(out, adj.loc[cut:])                                # the symbol is up to date again, with a shorter history
        assert "AAA" not in store.errors
        assert store.summary["readjust_shortened"] == 1 and store.summary["readjust_refused"] == 0
        assert len(warned) == 1 and warned[0].levelno == logging.WARNING
    else:
        same(out, cache)
        assert store.errors["AAA"].startswith(prices.ERR_READJUST)
        assert store.summary["readjust_shortened"] == 0 and store.summary["readjust_refused"] == 1 and not warned


def test_a_symbol_whose_redownloads_keep_being_refused_is_not_frozen_for_good(tmp_path):
    world = long_history()
    last = LAST_SESSION - pd.Timedelta(days=21)                 # the cache stops here; a dividend goes ex the day after
    cache = steady_cache(tmp_path, world, last)
    adj = readjusted(world, 0.003, world.index.get_loc(last) + 1)
    taken = None
    for day in world.index[world.index > last]:                 # one daily run per session; Yahoo cuts every 5y answer
        data = adj[adj.index <= day]
        store = PriceStore(tmp_path, downloader=Yahoo(data, full_from=day - pd.DateOffset(years=4)))
        out = store.daily(["AAA"])["AAA"]
        if taken is not None:
            assert out.index[-1] == day and not store.summary["readjust_refused"]       # updating again
        elif store.summary["readjust_shortened"]:
            taken = day
            assert out.index[-1] == day and len(out) < len(cache)           # up to date, with a shorter history
        else:
            same(out, cache)                                    # frozen, as long as the cache is not stale
    assert taken == world.index[world.index - last > pd.Timedelta(days=prices.STALE_CACHE_DAYS)][0]


def test_the_run_summary_counts_the_readjusted_symbols_and_names_them_in_the_log(tmp_path, caplog):
    a, b = make_ohlcv(150), make_ohlcv(150, seed=1)
    PriceStore(tmp_path, downloader=FakeDL({"AAA": a.iloc[:120], "BBB": b.iloc[:120]})).daily(["AAA", "BBB"])
    adj_a = readjusted(a, 0.003, 125)
    # calls: the cached group, then the never-seen CCC (nothing), then the full re-download of AAA
    dl = SeqDL({"AAA": adj_a.iloc[112:], "BBB": b.iloc[112:]}, {}, {"AAA": adj_a})
    store = PriceStore(tmp_path, downloader=dl)
    with caplog.at_level(logging.INFO, logger="trader.data.prices"):
        store.daily(["AAA", "BBB", "CCC"])
    assert store.summary == {"symbols": 3, "cached": 2, "refreshed": 2, "readjusted": 1, "readjust_refused": 0,
                             "readjust_shortened": 0, "errors": 1, "single_retries": 0, "gave_up": False}
    assert any("AAA" in r.getMessage() and "re-adjustment" in r.getMessage() for r in caplog.records)
    assert not any("BBB" in r.getMessage() and "re-adjustment" in r.getMessage() for r in caplog.records)


# -- rows from the future


def test_rows_dated_in_the_future_are_dropped_at_ingest(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2027-01-04 10:00", tz="UTC"))
    bars = make_ohlcv(1300)                                     # ends 2026-12-25
    row = bars.iloc[[-1]]
    rows = pd.concat([bars, row.set_axis([pd.Timestamp("2027-01-05")]),       # tomorrow: an exchange ahead of UTC
                      row.set_axis([pd.Timestamp("2027-01-06")]),             # the day after: not possible
                      row.set_axis([pd.Timestamp("2099-01-02")])])            # bogus
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": rows})).daily(["AAA"])["AAA"]
    assert out.index[-1] == pd.Timestamp("2027-01-05") and len(out) == 1301
    assert out.index[0] == bars.index[0]                        # and the 5-year trim was not anchored on 2099


def test_a_cache_file_with_a_future_row_is_cleaned_and_refreshed_from_the_real_last_bar(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2027-01-04 10:00", tz="UTC"))
    bars = make_ohlcv(100)
    pd.concat([bars, bars.iloc[[-1]].set_axis([pd.Timestamp("2099-01-02")])]).to_parquet(tmp_path / "AAA.parquet")
    dl = FakeDL({"AAA": bars.iloc[90:]})
    out = PriceStore(tmp_path, downloader=dl).daily(["AAA"])["AAA"]
    assert len(out) == 100 and out.index[-1] == bars.index[-1]
    assert dl.calls[0][1] == (bars.index[-1] - pd.Timedelta(days=10)).strftime("%Y-%m-%d")   # not 2098


# -- failures of the cache and of the downloader


def test_an_unwritable_cache_dir_is_reported_and_the_run_goes_on(tmp_path):
    (tmp_path / "blocker").write_bytes(b"a file where a directory is needed")
    store = PriceStore(tmp_path / "blocker" / "daily",
                       downloader=FakeDL({"AAA": make_ohlcv(30), "BBB": make_ohlcv(30, seed=1)}))
    out = store.daily(["AAA", "BBB"])
    assert set(out) == {"AAA", "BBB"} and len(out["AAA"]) == 30        # the data still comes back
    assert all(store.errors[s].startswith(prices.ERR_WRITE) for s in ("AAA", "BBB"))


def test_an_exception_is_never_a_dead_ticker(tmp_path):
    def boom(symbols, start=None, period=None, interval="1d"):
        raise KeyError("symbol not found (HTTP Error 404: Not Found)")

    store = PriceStore(tmp_path, downloader=boom)
    assert store.daily(["AAA"]) == {}
    assert store.errors["AAA"].startswith(prices.ERR_NET) and prices.ERR_DEAD not in store.errors["AAA"]
    assert prices._exception_reason(KeyError("not found")).startswith(prices.ERR_NET)


# -- odd files and odd frames


def test_unreadable_cache_file_is_refetched(tmp_path):
    (tmp_path / "AAA.parquet").write_bytes(b"not a parquet file")
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": make_ohlcv(50)})).daily(["AAA"])
    assert len(out["AAA"]) == 50


def test_cache_files_with_unsorted_or_duplicate_rows_are_sanitized_on_read(tmp_path):
    df = make_ohlcv(5)
    pd.concat([df.iloc[::-1], df.iloc[[0]]]).to_parquet(tmp_path / "AAA.parquet")
    out = PriceStore(tmp_path, downloader=FakeDL({})).daily(["AAA"], refresh=False)["AAA"]
    assert len(out) == 5 and out.index.is_monotonic_increasing and out.index.is_unique


def test_malformed_frame_does_not_sink_other_symbols(tmp_path):
    bad = make_ohlcv(10)
    bad.index = pd.Index([f"not a date {i}" for i in range(10)])
    store = PriceStore(tmp_path, downloader=FakeDL({"BAD": bad, "OK": make_ohlcv(30)}))
    out = store.daily(["BAD", "OK"])
    assert list(out) == ["OK"] and store.errors["BAD"].startswith(prices.ERR_BAD)


def test_close_only_rows_are_dropped_not_turned_into_flat_bars(tmp_path):
    bars = make_ohlcv(30)
    phantom = pd.DataFrame({"open": [np.nan], "high": [np.nan], "low": [np.nan], "close": [bars["close"].iloc[-1]],
                            "volume": [np.nan]}, index=[bars.index[-1] + pd.offsets.BDay(1)])
    out = PriceStore(tmp_path, downloader=FakeDL({"AAA": pd.concat([bars, phantom])})).daily(["AAA"])["AAA"]
    assert len(out) == 30 and out.index[-1] == bars.index[-1]
    half = bars.copy()
    half.iloc[10, half.columns.get_loc("open")] = np.nan             # a missing open alone is repaired, not dropped
    out = PriceStore(tmp_path / "b", downloader=FakeDL({"AAA": half})).daily(["AAA"])["AAA"]
    assert len(out) == 30


def test_default_downloader_is_yf_download(tmp_path, monkeypatch):
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: make_ohlcv(40) for s in t}))
    out = PriceStore(tmp_path).daily(["AAA"])
    assert len(out["AAA"]) == 40 and (tmp_path / "AAA.parquet").exists()
    assert fake.calls[0][1]["period"] == "5y"


def test_store_hands_errors_and_state_only_to_downloaders_that_take_them(tmp_path):
    seen = {}

    def plain(symbols, start=None, period=None, interval="1d"):
        seen["plain"] = True
        return {}

    def rich(symbols, start=None, period=None, interval="1d", errors=None, state=None):
        seen["rich"] = state
        errors["AAA"] = "some reason"
        return {}

    def anything(symbols, **kwargs):
        seen["anything"] = sorted(kwargs)
        return {}

    PriceStore(tmp_path, downloader=plain).daily(["AAA"])
    store = PriceStore(tmp_path, downloader=rich)
    store.daily(["AAA"])
    PriceStore(tmp_path, downloader=anything).daily(["AAA"])
    assert seen["plain"] and store.errors["AAA"] == "some reason" and seen["rich"] is store.yahoo
    assert seen["anything"] == ["errors", "interval", "period", "start", "state"]


# ---------------------------------------------------------------------- PriceStore.intraday


def test_intraday_has_utc_index_and_is_not_cached(tmp_path):
    bars = make_ohlcv(26)
    bars.index = pd.date_range("2024-03-01 09:30", periods=26, freq="15min", tz="America/New_York")
    dl = FakeDL({"AAA": bars})
    store = PriceStore(tmp_path, downloader=dl)
    out = store.intraday(["AAA", "NOPE"])
    assert list(out) == ["AAA"] and str(out["AAA"].index.tz) == "UTC"
    assert out["AAA"].index[0] == pd.Timestamp("2024-03-01 14:30", tz="UTC")     # same instant, UTC
    assert dl.calls == [(("AAA", "NOPE"), None, "5d", "15m")]
    assert "NOPE" in store.intraday_errors and not store.errors
    assert list(tmp_path.iterdir()) == []                                       # nothing written


def test_intraday_drops_the_bar_that_is_still_forming(tmp_path, monkeypatch):
    bars = make_ohlcv(6)
    bars.index = pd.date_range("2024-03-01 09:30", periods=6, freq="15min", tz="America/New_York")   # 14:30 UTC on
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2024-03-01 15:10", tz="UTC"))
    store = PriceStore(tmp_path, downloader=FakeDL({"AAA": bars}))
    assert list(store.intraday(["AAA"])["AAA"].index.strftime("%H:%M")) == ["14:30", "14:45"]   # 15:00 ends 15:15
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2024-03-01 15:15", tz="UTC"))
    assert list(store.intraday(["AAA"])["AAA"].index.strftime("%H:%M")) == ["14:30", "14:45", "15:00"]
    hourly = pd.date_range("2024-03-01 14:00", periods=3, freq="h", tz="UTC")
    store = PriceStore(tmp_path, downloader=FakeDL({"AAA": make_ohlcv(3).set_axis(hourly)}))
    assert list(store.intraday(["AAA"], interval="1h")["AAA"].index.strftime("%H")) == ["14"]


def test_intraday_symbol_with_nothing_but_a_forming_bar_is_reported(tmp_path, monkeypatch):
    bars = make_ohlcv(1)
    bars.index = pd.date_range("2024-03-01 15:00", periods=1, freq="15min", tz="UTC")
    monkeypatch.setattr(prices, "_utcnow", lambda: pd.Timestamp("2024-03-01 15:05", tz="UTC"))
    store = PriceStore(tmp_path, downloader=FakeDL({"AAA": bars}))
    assert store.intraday(["AAA"]) == {} and store.intraday_errors == {"AAA": prices.ERR_DEAD}


def test_interval_deltas():
    assert prices._interval_delta("15m") == pd.Timedelta(minutes=15)
    assert prices._interval_delta("90m") == pd.Timedelta(minutes=90)
    assert prices._interval_delta("1h") == pd.Timedelta(hours=1)
    assert prices._interval_delta("1d") is None


def test_normalize_index_daily_and_intraday():
    tokyo = pd.DatetimeIndex(["2024-03-01 00:00", "2024-03-04 09:00"], tz="Asia/Tokyo")
    daily = prices._normalize_index(tokyo, intraday=False)
    assert daily.tz is None and list(daily.strftime("%Y-%m-%d %H:%M")) == ["2024-03-01 00:00", "2024-03-04 00:00"]
    new_york = pd.DatetimeIndex(["2024-03-01 09:30", "2024-03-01 09:45"], tz="America/New_York")
    utc = prices._normalize_index(new_york, intraday=True)
    assert str(utc.tz) == "UTC" and utc[0] == pd.Timestamp("2024-03-01 14:30", tz="UTC")
    naive = pd.DatetimeIndex(["2024-03-01 10:00"])
    assert str(prices._normalize_index(naive, intraday=True).tz) == "UTC"             # naive is taken as UTC
    assert prices._normalize_index(naive, intraday=False)[0] == pd.Timestamp("2024-03-01")


# ------------------------------------------------------------------------------ yf_download


def test_yf_download_splits_multiindex_frame(monkeypatch):
    a, b = make_ohlcv(30), make_ohlcv(25, seed=1, start="2022-01-10")       # b starts later: union index has gaps
    raw = yf_frame({"AAA": a, "BBB": b, "DEAD": dead_frame(a.index)})
    use_fake_yf(monkeypatch, lambda t, kw: raw)
    out = yf_download(["AAA", "BBB", "DEAD"], period="1y")
    assert set(out) == {"AAA", "BBB"}                                       # no data -> absent
    for sym, src in (("AAA", a), ("BBB", b)):
        got = out[sym]
        assert list(got.columns) == COLS and set(got.dtypes) == {np.dtype("float64")}
        assert got.index.tz is None and got.index.name is None
        same(got, src)                                                      # NaN padding rows removed


def test_yf_download_drops_close_only_rows(monkeypatch):
    bars = make_ohlcv(30)
    phantom = pd.DataFrame({"open": [np.nan], "high": [np.nan], "low": [np.nan], "close": [bars["close"].iloc[-1]],
                            "volume": [np.nan]}, index=[bars.index[-1] + pd.offsets.BDay(1)])
    use_fake_yf(monkeypatch, lambda t, kw: yf_frame({"AAA": pd.concat([bars, phantom])}))
    got = yf_download(["AAA"], period="1y")["AAA"]
    assert len(got) == 30 and got.index[-1] == bars.index[-1]               # no invented doji for today


def test_yf_download_keeps_a_series_that_has_no_open_high_low_at_all(monkeypatch):
    closes = make_ohlcv(10)[["close"]]
    use_fake_yf(monkeypatch, lambda t, kw: yf_frame({"AAA": closes}))
    assert len(yf_download(["AAA"], period="1y")["AAA"]) == 10


def test_yf_download_normalizes_tz_aware_daily_index(monkeypatch):
    a = make_ohlcv(10)
    a.index = pd.date_range("2024-01-02", periods=10, freq="B", tz="Asia/Tokyo")
    use_fake_yf(monkeypatch, lambda t, kw: yf_frame({"AAA": a}))
    got = yf_download(["AAA"], period="1y")["AAA"]
    expected = pd.bdate_range("2024-01-02", periods=10)
    assert got.index.tz is None and [d.date() for d in got.index] == [d.date() for d in expected]


def test_yf_download_intraday_index_is_utc(monkeypatch):
    a = make_ohlcv(10)
    a.index = pd.date_range("2024-03-01 09:30", periods=10, freq="15min", tz="America/New_York")
    use_fake_yf(monkeypatch, lambda t, kw: yf_frame({"AAA": a}))
    got = yf_download(["AAA"], period="5d", interval="15m")["AAA"]
    assert str(got.index.tz) == "UTC" and got.index[0] == pd.Timestamp("2024-03-01 14:30", tz="UTC")


def test_yf_download_says_explicitly_whether_to_ignore_time_zones(monkeypatch):
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: make_ohlcv(10) for s in t}))
    yf_download(["AAA", "BBB"], period="1y")
    yf_download(["AAA", "BBB"], period="5d", interval="15m")
    assert [c[1]["ignore_tz"] for c in fake.calls] == [True, False]


@pytest.mark.parametrize("shape", ["multiindex", "flat"])
def test_yf_download_single_symbol_shapes(monkeypatch, shape):
    a = make_ohlcv(25)
    raw = yf_frame({"AAA": a}) if shape == "multiindex" else cap(a)
    use_fake_yf(monkeypatch, lambda t, kw: raw)
    out = yf_download(["AAA"], period="1y")
    assert list(out) == ["AAA"]
    same(out["AAA"], a)


def test_yf_download_does_not_mistake_tickers_named_like_fields(monkeypatch):
    # LOW (Lowe's) and OPEN are real tickers and also OHLCV field names
    a, b = make_ohlcv(15), make_ohlcv(15, seed=1)
    use_fake_yf(monkeypatch, lambda t, kw: yf_frame({"LOW": a, "OPEN": b}))
    out = yf_download(["LOW", "OPEN"], period="1y")
    assert set(out) == {"LOW", "OPEN"}
    same(out["LOW"], a)
    same(out["OPEN"], b)


def test_yf_download_sends_batches_of_100_with_the_requested_settings(monkeypatch):
    assert prices.BATCH_SIZE == 100
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)                           # the same, ten times smaller
    symbols = [f"S{i:03d}" for i in range(25)]
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: make_ohlcv(5) for s in t}))
    out = yf_download(symbols, period="5y")
    assert set(out) == set(symbols) and [len(c[0]) for c in fake.calls] == [10, 10, 5]
    kw = fake.calls[0][1]
    assert kw["group_by"] == "ticker" and kw["auto_adjust"] is True
    assert kw["threads"] is True and kw["progress"] is False
    assert kw["period"] == "5y" and kw["interval"] == "1d" and "start" not in kw
    yf_download(["S000"], start="2024-01-01")
    kw = fake.calls[-1][1]
    assert kw["start"] == "2024-01-01" and "period" not in kw and kw["threads"] is False   # one ticker: no pool


def test_yf_download_with_nothing_to_do_does_not_touch_yfinance(monkeypatch):
    def fail():
        raise AssertionError("yfinance must not be loaded")
    monkeypatch.setattr(prices, "_yf", fail)
    assert yf_download([], period="1y") == {}
    errors = {}
    assert yf_download(["AAA"], period="1y", errors=errors, state=YahooState(gave_up=True)) == {}
    assert errors == {"AAA": prices.ERR_DOWN}                               # a run that gave up sends nothing


def test_yf_download_retries_a_failing_batch_with_backoff(monkeypatch, slept):
    attempts = []

    def handler(tickers, kw):
        attempts.append(1)
        if len(attempts) <= 2:
            raise ConnectionError("boom")
        return yf_frame({s: make_ohlcv(10) for s in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    out = yf_download(["AAA", "BBB"], period="1y")
    assert set(out) == {"AAA", "BBB"} and slept == [2, 4] and len(fake.calls) == 3


def test_yf_download_gives_up_after_three_retries_then_tries_symbols_one_by_one(monkeypatch, slept):
    def handler(tickers, kw):
        raise ConnectionError("down")

    fake = use_fake_yf(monkeypatch, handler)
    errors = {}
    assert yf_download(["AAA", "BBB"], period="1y", errors=errors) == {}
    assert slept == [2, 4, 8, prices.SINGLE_PACE, prices.SINGLE_PACE]
    assert [c[0] for c in fake.calls] == [["AAA", "BBB"]] * 4 + [["AAA"], ["BBB"]]
    # what failed was the download, not the tickers: they are not "delistat"
    assert errors == {s: f"{prices.ERR_NET}: ConnectionError: down" for s in ("AAA", "BBB")}


def test_yf_download_retries_missing_symbols_one_by_one(monkeypatch, slept):
    a = make_ohlcv(10)

    def handler(tickers, kw):                     # "BBB" only comes back when asked for alone
        return yf_frame({s: a for s in tickers if s != "BBB" or len(tickers) == 1})

    fake = use_fake_yf(monkeypatch, handler)
    errors = {}
    out = yf_download(["AAA", "BBB", "CCC"], period="1y", errors=errors)
    assert set(out) == {"AAA", "BBB", "CCC"} and errors == {}
    assert slept == [prices.SINGLE_PACE]                                    # paced, and no backoff
    assert [c[0] for c in fake.calls] == [["AAA", "BBB", "CCC"], ["BBB"]]


def test_yf_download_dead_symbols_do_not_trigger_backoff(monkeypatch, slept):
    idx = make_ohlcv(5).index
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: dead_frame(idx) for s in t}))
    errors = {}
    assert yf_download(["DEAD"], period="1y", errors=errors) == {}
    assert errors == {"DEAD": prices.ERR_DEAD}
    assert slept == [prices.SINGLE_PACE] and [c[0] for c in fake.calls] == [["DEAD"], ["DEAD"]]   # batch + single


def test_yf_download_dead_batch_is_not_retried_while_the_service_answers(monkeypatch, slept):
    idx = make_ohlcv(5).index
    dead = [f"D{i}" for i in range(6)]

    def handler(tickers, kw):
        if tickers == [prices.CANARY]:                                      # the service itself answers
            return yf_frame({prices.CANARY: make_ohlcv(5)})
        return yf_frame({s: dead_frame(idx) for s in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    errors = {}
    assert yf_download(dead, period="1y", errors=errors) == {}
    assert set(slept) == {prices.SINGLE_PACE}                               # no backoff for dead tickers
    assert [c[0] for c in fake.calls] == [dead, [prices.CANARY]] + [[d] for d in dead]
    assert set(errors) == set(dead) and set(errors.values()) == {prices.ERR_DEAD}


def test_yf_download_failing_service_backs_off_and_does_not_hammer_it(monkeypatch, slept):
    idx = make_ohlcv(5).index
    dead = [f"D{i}" for i in range(6)]
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: dead_frame(idx) for s in t}))   # canaries fail too
    errors, state = {}, YahooState()
    assert yf_download(dead, period="1y", errors=errors, state=state) == {}
    assert slept == [2, 4, 8]
    # the batch once; then only the canaries are asked (all three, as none answers), once at the start and
    # after each pause, instead of the whole batch again
    assert [c[0] for c in fake.calls] == [dead] + [[c] for c in prices.CANARIES] * 4
    assert set(errors.values()) == {prices.ERR_DOWN} and state.suspect and not state.gave_up


def test_yf_download_recovers_when_the_service_comes_back(monkeypatch, slept):
    idx = make_ohlcv(5).index
    names = [f"D{i}" for i in range(6)]

    def handler(tickers, kw):                                               # Yahoo is back once the first pause is over
        return yf_frame({s: (make_ohlcv(10) if slept else dead_frame(idx)) for s in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    assert set(yf_download(names, period="1y")) == set(names)
    assert slept == [2]
    # the batch; the three canaries (all silent); the pause; the first canary answers; the batch again
    assert [c[0] for c in fake.calls] == [names] + [[c] for c in prices.CANARIES] + [[prices.CANARY], names]


def fake_yfinance_module(monkeypatch):
    """A stand-in for `import yfinance` inside _yf(), so that these tests need not load the real thing."""
    seen = []
    module = types.SimpleNamespace(set_tz_cache_location=seen.append)
    monkeypatch.setitem(sys.modules, "yfinance", module)
    monkeypatch.setattr(prices, "_YF", None)
    return module, seen


def test_yf_gets_a_persistent_tz_cache_once(monkeypatch, tmp_path):
    module, seen = fake_yfinance_module(monkeypatch)
    registered = []
    cache = tmp_path / "var" / "cache" / "yf"
    monkeypatch.setattr(config, "CACHE_YF", cache)
    monkeypatch.setattr(prices.atexit, "register", lambda fn, *args, **kwargs: registered.append(fn))
    assert prices._yf() is module
    prices._yf()
    assert seen == [str(cache)] and cache.is_dir()                          # fixed place, not a throw-away dir
    assert registered == [prices.gc.collect]                                # sqlite connections are released at exit


def test_an_unusable_yfinance_cache_dir_falls_back_to_a_throw_away_one(monkeypatch, tmp_path, caplog):
    module, seen = fake_yfinance_module(monkeypatch)
    (tmp_path / "blocker").write_bytes(b"a file where a directory is needed")
    monkeypatch.setattr(config, "CACHE_YF", tmp_path / "blocker" / "yf")
    monkeypatch.setattr(prices.atexit, "register", lambda *args, **kwargs: None)
    with caplog.at_level(logging.WARNING, logger="trader.data.prices"):
        assert prices._yf() is module                                       # the run is not lost over a cache dir
    fallback = Path(seen[0])
    assert len(seen) == 1 and fallback.is_dir() and fallback.parent != tmp_path
    assert any("throw-away" in r.getMessage() for r in caplog.records)
    shutil.rmtree(fallback, ignore_errors=True)


def test_warm_up_is_one_single_symbol_call_before_the_first_threaded_batch(monkeypatch):
    monkeypatch.setattr(prices, "WARM_UP", True)
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: make_ohlcv(10) for s in t}))
    state = YahooState()
    yf_download(["AAA", "BBB"], period="1y", state=state)
    yf_download(["CCC", "DDD"], period="1y", state=state)                   # same run: already warm
    assert [c[0] for c in fake.calls] == [[prices.CANARY], ["AAA", "BBB"], ["CCC", "DDD"]]
    assert fake.calls[0][1]["threads"] is False and fake.calls[1][1]["threads"] is True
    yf_download(["EEE", "FFF"], period="1y")                                # a new run warms up again
    assert fake.calls[3][0] == [prices.CANARY]


# -- what yfinance says about the tickers that failed


def test_error_tap_reads_the_lines_yfinance_logs_and_lets_go_again():
    yf_log = logging.getLogger("yfinance")
    with prices._YfErrorTap() as tap:
        yf_log.error("\n5 Failed downloads:")
        yf_log.error("$DEAD: possibly delisted; no price data found  (period=5y)")
        yf_log.error("%s: OperationalError('database is locked')", ["LOCK", "BRK-B"])
        yf_log.error("['LIMIT', '^GSPC']: YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')")
        yf_log.warning("Crumb fetch rate-limited (HTTP 429), continuing without crumb")     # not a ticker line
    assert tap.by_symbol == {"DEAD": prices.ERR_DEAD, "LOCK": prices.ERR_NET, "BRK-B": prices.ERR_NET,
                             "LIMIT": prices.ERR_RATE, "^GSPC": prices.ERR_RATE}
    assert tap not in yf_log.filters
    yf_log.error("$LATE: possibly delisted")                                # after the block: not listened to
    assert "LATE" not in tap.by_symbol


@pytest.mark.parametrize("text, category", [
    ("YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')", prices.ERR_RATE),
    ("HTTP Error 429: Too Many Requests", prices.ERR_RATE),
    ("HTTP Error 429", prices.ERR_RATE),
    ("HTTP Error 404", prices.ERR_DEAD),
    ("possibly delisted; no price data found  (period=5y)", prices.ERR_DEAD),
    ("No data found, symbol may be delisted", prices.ERR_DEAD),
    ("possibly delisted; no timezone found", prices.ERR_DEAD),
    ("OperationalError('database is locked')", prices.ERR_NET),
    ("Timeout('Failed to perform, curl: (28) Operation timed out after 10002 milliseconds')", prices.ERR_NET),
    ("something about port 14290", prices.ERR_NET),                         # 429 only counts as a whole word
])
def test_classification_of_yfinance_errors(text, category):
    assert prices._classify(text) == category


def test_failure_reasons_tell_dead_tickers_from_rate_limits_and_network_errors(monkeypatch, tmp_path):
    good = make_ohlcv(30)

    def handler(tickers, kw):
        yf_log = logging.getLogger("yfinance")
        if "DEAD" in tickers:
            yf_log.error("$DEAD: possibly delisted; no price data found  (period=5y)")
        if "LOCK" in tickers:
            yf_log.error("['LOCK']: OperationalError('database is locked')")
        if "LIMIT" in tickers:
            yf_log.error("['LIMIT']: YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')")
        answered = [t for t in tickers if t in ("GOOD", prices.CANARY)]
        return yf_frame({t: (good if t in answered else dead_frame(good.index)) for t in tickers})

    use_fake_yf(monkeypatch, handler)
    store = PriceStore(tmp_path)
    out = store.daily(["GOOD", "DEAD", "LOCK", "LIMIT", "MUTE"])
    assert list(out) == ["GOOD"]
    assert store.errors == {"DEAD": prices.ERR_DEAD, "LOCK": prices.ERR_NET, "LIMIT": prices.ERR_RATE,
                            "MUTE": prices.ERR_DEAD}          # MUTE: yfinance said nothing, so "no data"


# -- a rate-limited Yahoo
#
# The simulations are the "2,000 symbols in batches of 100" runs scaled down by five (400 symbols in batches
# of 20): the same assertions in proportion, a fifth of the time.

RATE_LINE = "%s: YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')"


def scaled_run(monkeypatch, symbols=400, batch=20):
    monkeypatch.setattr(prices, "BATCH_SIZE", batch)
    monkeypatch.setattr(prices, "WARM_UP", True)
    return [f"S{i:04d}" for i in range(symbols)]


def test_the_agreed_limits():
    assert prices.BATCH_SIZE == 100 and prices.PAUSE_DOWN == 30 and prices.MAX_FAILED_BATCHES == 2
    assert prices.MAX_SINGLE_RETRIES == 50 and prices.SINGLE_PACE >= 0.3
    assert prices.ADJUST_TOLERANCE == 1e-4 and prices.RETRY_DELAYS == (2, 4, 8)
    assert len(set(prices.CANARIES)) >= 2 and prices.CANARY == prices.CANARIES[0]
    assert prices.REDOWNLOAD_SLACK_DAYS == 15 and prices.STALE_CACHE_DAYS == 10


def test_rate_limit_in_the_middle_of_a_big_run_costs_few_requests(monkeypatch, slept):
    symbols = scaled_run(monkeypatch)
    fake = RateLimitedYF(ok=90)                               # warm-up, four batches, 9 of the fifth; then nothing
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="5d", errors=errors, state=state)
    wasted = fake.tickers - 90                                # ticker requests made after Yahoo stopped answering
    assert wasted <= 0.10 * len(symbols), f"{wasted} wasted requests"
    assert len(got) == 89 and state.gave_up                   # (the warm-up took one of the 90 answers)
    assert set(errors) == set(symbols) - set(got) and set(errors.values()) == {prices.ERR_DOWN}
    assert slept == [prices.PAUSE_DOWN] and state.single_retries == 0       # one long pause, no hammering


def test_rate_limit_at_a_batch_boundary_does_not_send_the_whole_batch_again(monkeypatch, slept):
    symbols = scaled_run(monkeypatch)
    fake = RateLimitedYF(ok=81)                               # the warm-up and four batches, then nothing
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="5d", errors=errors, state=state)
    wasted = fake.tickers - 81
    assert wasted <= 0.10 * len(symbols), f"{wasted} wasted requests"
    assert len(got) == 80 and state.gave_up
    assert slept == [2, 4, 8, prices.PAUSE_DOWN]              # the backoff probes the canaries; then the long pause
    assert len([c for c in fake.calls if len(c[0]) == 20]) == 5             # four good batches + the refused one, once


def test_rate_limit_named_in_the_yfinance_log_is_recognised_without_probing(monkeypatch, slept):
    symbols = scaled_run(monkeypatch)
    fake = RateLimitedYF(ok=90, log_errors=True)
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="5d", errors=errors, state=state)
    assert len(got) == 89 and state.gave_up and state.cause == prices.ERR_RATE
    assert len(fake.canary_calls()) == 2                      # the warm-up and the probe before batch six, no more
    assert sum(why == prices.ERR_RATE for why in errors.values()) == 11     # said so by yfinance itself
    assert sum(why == prices.ERR_DOWN for why in errors.values()) == 300    # the batches that were never sent
    assert slept == [prices.PAUSE_DOWN]


def test_one_silent_canary_does_not_end_the_run(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    good, idx = make_ohlcv(5), make_ohlcv(5).index
    symbols = [f"S{i:03d}" for i in range(100)]
    dead = {f"S{i:03d}" for i in range(20, 26)}               # six of the ten tickers of the third batch
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame(
        {s: (dead_frame(idx) if (s == prices.CANARY or s in dead) else good) for s in t}))   # ^GSPC returns nothing
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="1y", errors=errors, state=state)
    assert set(got) == set(symbols) - dead and not state.gave_up and state.failed_batches == 0
    assert set(errors) == dead and set(errors.values()) == {prices.ERR_DEAD}
    probes = [c[0] for c in fake.calls if len(c[0]) == 1 and c[0][0] in prices.CANARIES]
    assert probes[:2] == [[prices.CANARY], ["AAPL"]]          # the first canary failed, the second one answered


def test_batches_refused_with_rate_limit_errors_are_not_sent_again_and_two_in_a_row_end_the_run(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    good, idx = make_ohlcv(5), make_ohlcv(5).index

    def handler(tickers, kw):                                 # the canaries are answered, every real batch is refused
        if len(tickers) == 1:
            return yf_frame({tickers[0]: good})
        logging.getLogger("yfinance").error(RATE_LINE, tickers)
        return yf_frame({s: dead_frame(idx) for s in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    symbols = [f"S{i:03d}" for i in range(200)]
    errors, state = {}, YahooState()
    assert yf_download(symbols, period="1y", errors=errors, state=state) == {}
    assert len([c for c in fake.calls if len(c[0]) == 10]) == 2             # each refused batch was sent once, not 4x
    assert len(fake.calls) == 3                               # the two batches and the probe before the second
    assert state.gave_up and state.failed_batches == 2 and slept == [prices.PAUSE_DOWN]
    assert {errors[s] for s in symbols[:20]} == {prices.ERR_RATE}
    assert {errors[s] for s in symbols[20:]} == {prices.ERR_DOWN}           # 180 symbols never sent


def test_refused_batches_that_are_not_in_a_row_do_not_end_the_run(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    good, idx = make_ohlcv(5), make_ohlcv(5).index

    def handler(tickers, kw):                                 # two bursts: the first and the third batch are refused
        if len(tickers) > 1 and tickers[0] in ("S000", "S020"):
            logging.getLogger("yfinance").error(RATE_LINE, tickers)
            return yf_frame({s: dead_frame(idx) for s in tickers})
        return yf_frame({s: good for s in tickers})

    use_fake_yf(monkeypatch, handler)
    symbols = [f"S{i:03d}" for i in range(50)]
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="1y", errors=errors, state=state)
    refused = symbols[:10] + symbols[20:30]
    assert set(got) == set(symbols) - set(refused) and set(errors) == set(refused)
    assert not state.gave_up and state.failed_batches == 0                  # the good batch in between reset the count
    assert slept == [prices.PAUSE_DOWN] * 2                                 # a pause after each burst


@pytest.mark.parametrize("singles_work", [True, False])
def test_a_few_refused_tickers_per_batch_are_light_throttling_not_an_outage(monkeypatch, slept, singles_work):
    # a healthy Yahoo that answers 429 for two tickers of every hundred: 98% of each batch arrives
    good, idx = make_ohlcv(5), make_ohlcv(5).index
    symbols = [f"S{i:04d}" for i in range(200)]                              # two batches of 100
    refused = {s for s in symbols if int(s[1:]) % 50 == 7}                  # S0007 and S0057 of each hundred

    def handler(tickers, kw):
        bad = [t for t in tickers if t in refused and (len(tickers) > 1 or not singles_work)]
        if bad:
            logging.getLogger("yfinance").error(RATE_LINE, bad)
        return yf_frame({t: (dead_frame(idx) if t in bad else good) for t in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="1y", errors=errors, state=state)
    assert not state.gave_up and state.failed_batches == 0
    assert len([c for c in fake.calls if len(c[0]) == 100]) == 2            # every batch went out, once
    if singles_work:                                                        # the paced single retries get them all
        assert set(got) == set(symbols) and errors == {} and state.single_retries == 4
    else:                                                                   # refused alone too: 98% is what there is
        assert len(got) == 196 and set(got) == set(symbols) - refused
        assert set(errors) == refused and set(errors.values()) == {prices.ERR_RATE}


@pytest.mark.parametrize("refused, service_trouble", [(4, False), (5, True)])
def test_the_rate_limit_is_service_trouble_when_half_the_batch_is_refused(monkeypatch, slept, refused,
                                                                          service_trouble):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    good, idx = make_ohlcv(5), make_ohlcv(5).index
    symbols = [f"S{i:03d}" for i in range(30)]

    def handler(tickers, kw):                                 # the first `refused` of each batch (not when asked alone)
        bad = [t for t in tickers if len(tickers) > 1 and int(t[1:]) % 10 < refused]
        if bad:
            logging.getLogger("yfinance").error(RATE_LINE, bad)
        return yf_frame({t: (dead_frame(idx) if t in bad else good) for t in tickers})

    use_fake_yf(monkeypatch, handler)
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="1y", errors=errors, state=state)
    assert not state.gave_up and state.failed_batches == 0    # every batch brought something: three in a row are fine
    if service_trouble:                                       # not sent again, no retries, a pause before the next
        assert len(got) == 15 and state.single_retries == 0
        assert set(errors.values()) == {prices.ERR_RATE} and slept == [prices.PAUSE_DOWN] * 2
    else:                                                     # the singles get around it
        assert set(got) == set(symbols) and errors == {} and state.single_retries == 12
        assert slept == [prices.SINGLE_PACE] * 12


def test_a_single_symbol_retry_that_raises_is_not_a_dead_ticker(monkeypatch, slept):
    def handler(tickers, kw):
        if tickers == ["BBB"]:
            raise ConnectionError("reset by peer")            # asked alone, the download itself fails
        return yf_frame({s: make_ohlcv(10) for s in tickers if s != "BBB"})

    use_fake_yf(monkeypatch, handler)
    errors = {}
    assert set(yf_download(["AAA", "BBB", "CCC"], period="1y", errors=errors)) == {"AAA", "CCC"}
    assert errors == {"BBB": f"{prices.ERR_NET}: ConnectionError: reset by peer"}


def test_when_yf_download_raises_every_time_the_symbols_get_the_exception_not_delistat(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    monkeypatch.setattr(prices, "MAX_SINGLE_RETRIES", 3)      # most symbols get no single retry: the batch labels them

    def handler(tickers, kw):
        raise ValueError("cannot reindex on an axis with duplicate labels")

    fake = use_fake_yf(monkeypatch, handler)
    symbols = [f"S{i:02d}" for i in range(60)]
    errors, state = {}, YahooState()
    assert yf_download(symbols, period="1y", errors=errors, state=state) == {}
    why = f"{prices.ERR_NET}: ValueError: cannot reindex on an axis with duplicate labels"
    assert all(errors[s] == why for s in symbols[:20])                      # the two batches that were tried
    assert all(errors[s] == prices.ERR_DOWN_NET for s in symbols[20:])      # the rest was skipped
    assert not any(prices.ERR_DEAD in w or "limită de cereri" in w for w in errors.values())
    assert state.gave_up and state.cause == prices.ERR_NET
    assert len([c for c in fake.calls if len(c[0]) == 10]) == 8             # two batches, four attempts each
    assert len([c for c in fake.calls if len(c[0]) == 1]) == 3              # and the three single-symbol retries


def test_one_batch_that_raises_while_single_symbols_work_is_not_a_failed_run(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)

    def handler(tickers, kw):                                 # a batch that trips yfinance, but its tickers are fine
        if len(tickers) > 1 and tickers[0] == "S00":
            raise ValueError("cannot reindex on an axis with duplicate labels")
        if tickers == ["S05"]:
            raise ConnectionError("reset by peer")            # (one of them fails on its own, when asked alone)
        return yf_frame({s: make_ohlcv(5) for s in tickers})

    use_fake_yf(monkeypatch, handler)
    symbols = [f"S{i:02d}" for i in range(30)]
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="1y", errors=errors, state=state)
    assert set(got) == set(symbols) - {"S05"} and set(errors) == {"S05"}
    assert not state.gave_up and state.failed_batches == 0
    assert state.cause is None                                # the batch was recovered: it blamed nobody


def test_a_network_outage_is_not_called_a_rate_limit(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    idx = make_ohlcv(5).index

    def handler(tickers, kw):                                 # nothing answers; yfinance logs timeouts
        logging.getLogger("yfinance").error("%s: Timeout('curl: (28) Operation timed out')", tickers)
        return yf_frame({s: dead_frame(idx) for s in tickers})

    use_fake_yf(monkeypatch, handler)
    symbols = [f"S{i:02d}" for i in range(40)]
    errors, state = {}, YahooState()
    assert yf_download(symbols, period="1y", errors=errors, state=state) == {}
    assert state.gave_up and state.cause == prices.ERR_NET
    assert {errors[s] for s in symbols[:10]} == {prices.ERR_NET}            # tried: a network error
    assert {errors[s] for s in symbols[10:]} == {prices.ERR_DOWN_NET}       # skipped: Yahoo not answering (network)
    assert not any("limită de cereri" in why for why in errors.values())


def test_a_probe_that_succeeds_ends_the_pause(monkeypatch, slept):
    symbols = [f"S{i:03d}" for i in range(30)]
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    state = YahooState(suspect=True)
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame({s: make_ohlcv(5) for s in t}))
    assert len(yf_download(symbols, period="5d", state=state)) == 30
    assert slept == [prices.PAUSE_DOWN]                       # once; the later batches go out at once
    assert not state.suspect and not state.gave_up
    assert [len(c[0]) for c in fake.calls] == [1, 10, 10, 10]


def test_once_yahoo_stops_answering_the_rest_of_the_run_is_skipped(tmp_path, monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 5)
    big = [f"A{i:02d}" for i in range(15)]                    # one start date: one group of three batches
    small = [f"B{i}" for i in range(2)]                       # another start date: a second group
    data = {s: make_ohlcv(100, seed=i) for i, s in enumerate(big)}
    data.update({s: make_ohlcv(90, seed=50 + i) for i, s in enumerate(small)})
    PriceStore(tmp_path, downloader=FakeDL(data)).daily(big + small)                 # fill the cache
    fake = RateLimitedYF(ok=7, frames={s: f.iloc[-8:] for s, f in data.items()})
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    store = PriceStore(tmp_path)
    out = store.daily(big + small)
    assert set(out) == set(big + small)                       # whatever was not refreshed comes from the cache
    assert store.yahoo.gave_up
    assert {s for s, why in store.errors.items() if why == prices.ERR_DOWN} == set(big[7:] + small)
    assert not [c for c in fake.calls if set(c[0]) & set(small)]            # nothing was sent for the second group
    assert slept == [prices.PAUSE_DOWN]


def test_every_run_starts_with_a_fresh_yahoo_state(tmp_path, monkeypatch, slept):
    data = {"AAA": make_ohlcv(60)}
    PriceStore(tmp_path, downloader=FakeDL(data)).daily(["AAA"])
    store = PriceStore(tmp_path)
    monkeypatch.setattr(prices, "_yf", lambda: RateLimitedYF(ok=0))
    store.daily(["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"])
    assert store.yahoo.suspect and "AAA" in store.errors
    slept.clear()
    monkeypatch.setattr(prices, "_yf", lambda: RateLimitedYF(ok=100, frames=data))
    store.daily(["AAA"])
    assert slept == []                                        # no pause: yesterday's rate limit is not remembered
    assert not store.yahoo.suspect and not store.yahoo.gave_up and "AAA" not in store.errors


def test_single_symbol_retries_are_paced_and_capped(monkeypatch, slept):
    monkeypatch.setattr(prices, "BATCH_SIZE", 10)
    monkeypatch.setattr(prices, "MAX_SINGLE_RETRIES", 5)      # (50 in production; 20 symbols stand for 200)
    symbols = [f"T{i:02d}" for i in range(20)]
    dead = {s for i, s in enumerate(symbols) if i % 5 < 2}    # 4 of every 10: a healthy answer, not a failure
    idx = make_ohlcv(5).index
    fake = use_fake_yf(monkeypatch, lambda t, kw: yf_frame(
        {s: (dead_frame(idx) if s in dead else make_ohlcv(5)) for s in t}))
    errors, state = {}, YahooState()
    got = yf_download(symbols, period="5y", errors=errors, state=state)
    singles = [c for c in fake.calls if len(c[0]) == 1]
    assert len(singles) == state.single_retries == 5
    assert slept == [prices.SINGLE_PACE] * 5 and prices.SINGLE_PACE >= 0.3
    assert set(got) == set(symbols) - dead and set(errors) == dead          # all 8 dead ones are reported anyway
    assert set(errors.values()) == {prices.ERR_DEAD}


def test_single_symbol_retries_stop_when_yahoo_starts_refusing(monkeypatch, slept):
    log_rate_limit = "['%s']: YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')"
    idx = make_ohlcv(5).index
    symbols = [f"T{i:02d}" for i in range(10)]

    def handler(tickers, kw):
        missing = [t for t in tickers if t in ("T01", "T02", "T03")]
        if len(tickers) == 1 and missing:
            logging.getLogger("yfinance").error(log_rate_limit % missing[0])     # refused when asked alone
        return yf_frame({t: (dead_frame(idx) if t in missing else make_ohlcv(5)) for t in tickers})

    fake = use_fake_yf(monkeypatch, handler)
    errors, state = {}, YahooState()
    yf_download(symbols, period="5y", errors=errors, state=state)
    assert [c[0] for c in fake.calls if len(c[0]) == 1] == [["T01"]]        # the first refusal ends the retries
    assert state.suspect and errors["T01"] == prices.ERR_RATE
