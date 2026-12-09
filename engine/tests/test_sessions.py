"""closed_daily: which daily bar is still forming, by class and exchange, across DST changes and weekends."""
from __future__ import annotations

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from trader import sessions
from trader.universe import Instrument


def bars(dates, tz=None):
    idx = pd.DatetimeIndex(pd.to_datetime(list(dates)))
    if tz:
        idx = idx.tz_localize(tz)
    n = len(idx)
    px = 100.0 + np.arange(n, dtype=float)
    return pd.DataFrame({"open": px, "high": px + 1, "low": px - 1, "close": px, "volume": np.full(n, 1e6)},
                        index=idx)


def kept(df):
    return [ts.strftime("%Y-%m-%d") for ts in df.index]


def inst(symbol, cls="", exchange=""):
    return {"symbol": symbol, "cls": cls, "exchange": exchange, "currency": ""}


def assert_final_at(info, day, final_utc):
    """The bar dated `day` is dropped one minute before final_utc and kept from final_utc on."""
    prev = (pd.Timestamp(day) - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    df = bars([prev, day])
    t = pd.Timestamp(final_utc)
    assert kept(sessions.closed_daily(df, info, t - pd.Timedelta(minutes=1))) == [prev]
    assert kept(sessions.closed_daily(df, info, t)) == [prev, day]


# ------------------------------------------------------------------------------------- stocks

@pytest.mark.parametrize("day,final_utc", [
    ("2026-03-06", "2026-03-06T21:15:00Z"),     # Friday, EST (UTC-5): 16:00 + 15 min = 21:15 UTC
    ("2026-03-09", "2026-03-09T20:15:00Z"),     # Monday after the US switch to EDT (UTC-4), Europe still on CET
    ("2026-10-30", "2026-10-30T20:15:00Z"),     # Friday, still EDT: the US switches back on 11-01
    ("2026-11-02", "2026-11-02T21:15:00Z"),     # Monday, EST again
])
def test_us_stock_bar_is_final_15_minutes_after_the_new_york_close(day, final_utc):
    assert_final_at(inst("AAPL", "stock_us", "US"), day, final_utc)
    assert_final_at(inst("AAPL"), day, final_utc)                      # no suffix: a US listing


@pytest.mark.parametrize("symbol,exchange,day,final_utc", [
    ("SAP.DE", "XETRA", "2026-03-27", "2026-03-27T16:45:00Z"),        # 17:30 CET + 15 min
    ("SAP.DE", "XETRA", "2026-03-30", "2026-03-30T15:45:00Z"),        # CEST from 03-29
    ("SAP.DE", "XETRA", "2026-10-23", "2026-10-23T15:45:00Z"),        # still CEST
    ("SAP.DE", "XETRA", "2026-10-26", "2026-10-26T16:45:00Z"),        # CET again from 10-25
    ("MC.PA", "PAR", "2026-01-07", "2026-01-07T16:45:00Z"),
    ("ASML.AS", "AMS", "2026-07-07", "2026-07-07T15:45:00Z"),
    ("SHEL.L", "LSE", "2026-01-07", "2026-01-07T16:45:00Z"),          # 16:30 GMT + 15 min
    ("SHEL.L", "LSE", "2026-07-07", "2026-07-07T15:45:00Z"),          # 16:30 BST + 15 min
    ("NESN.SW", "SIX", "2026-01-07", "2026-01-07T16:45:00Z"),
    ("VOLV-B.ST", "STO", "2026-01-07", "2026-01-07T16:45:00Z"),
    ("PKO.WA", "WSE", "2026-01-07", "2026-01-07T16:15:00Z"),          # 17:00 CET + 15 min
    ("ENI.MI", "MIL", "2026-01-07", "2026-01-07T16:45:00Z"),
    ("SAN.MC", "BME", "2026-01-07", "2026-01-07T16:45:00Z"),
    ("TLV.RO", "BVB", "2026-01-07", "2026-01-07T16:00:00Z"),          # 17:45 EET + 15 min = 18:00 = 16:00 UTC
    ("TLV.RO", "BVB", "2026-07-07", "2026-07-07T15:00:00Z"),          # EEST (UTC+3)
])
def test_european_stock_bar_is_final_15_minutes_after_the_local_close(symbol, exchange, day, final_utc):
    cls = "stock_ro" if symbol.endswith(".RO") else "stock_eu"
    assert_final_at(inst(symbol, cls, exchange), day, final_utc)
    assert_final_at(inst(symbol, cls), day, final_utc)                # exchange missing: from the suffix


@pytest.mark.parametrize("symbol,final_utc", [
    ("UCB.BR", "2026-01-07T16:45:00Z"), ("GALP.LS", "2026-01-07T16:45:00Z"),     # Euronext runs on Paris time
    ("CSPX.L", "2026-01-07T16:45:00Z"), ("VWCE.DE", "2026-01-07T16:45:00Z"),     # ETFs: their exchange
])
def test_euronext_suffixes_and_etfs(symbol, final_utc):
    assert_final_at(inst(symbol, "etf" if symbol in ("CSPX.L", "VWCE.DE") else "stock_eu"), "2026-01-07", final_utc)


def test_universe_records_and_exchange_codes_are_understood():
    sap = Instrument("SAP.DE", "SAP", "stock_eu", "XETRA", "EUR", "DE", True)
    assert_final_at(sap, "2026-01-07", "2026-01-07T16:45:00Z")
    # the exchange wins over the suffix when it is known; an unknown exchange falls back to the suffix
    assert_final_at(inst("XYZ", "stock_eu", "LSE"), "2026-01-07", "2026-01-07T16:45:00Z")
    assert_final_at(inst("SAP.DE", "stock_eu", "???"), "2026-01-07", "2026-01-07T16:45:00Z")
    assert sessions.unfinished_from(sap, "2026-01-07T16:45:00Z") == date(2026, 1, 8)
    assert sessions.unfinished_from(sap, "2026-01-07T16:44:00Z") == date(2026, 1, 7)


@pytest.mark.parametrize("symbol,exchange,day,opens,closes", [
    ("AAPL", "US", "2026-01-07", "14:30", "21:00"),               # 09:30 - 16:00 EST (UTC-5)
    ("AAPL", "US", "2026-03-09", "13:30", "20:00"),               # EDT, while Europe is still on CET
    ("SAP.DE", "XETRA", "2026-03-09", "08:00", "16:30"),          # 09:00 - 17:30 CET
    ("SAP.DE", "XETRA", "2026-03-30", "07:00", "15:30"),          # CEST from 03-29
    ("MC.PA", "PAR", "2026-01-07", "08:00", "16:30"),
    ("SHEL.L", "LSE", "2026-01-07", "08:00", "16:30"),            # 08:00 - 16:30 GMT
    ("SHEL.L", "LSE", "2026-07-07", "07:00", "15:30"),            # BST
    ("NESN.SW", "SIX", "2026-01-07", "08:00", "16:30"),
    ("VOLV-B.ST", "STO", "2026-01-07", "08:00", "16:30"),
    ("PKO.WA", "WSE", "2026-01-07", "08:00", "16:00"),            # 09:00 - 17:00 CET
    ("ENI.MI", "MIL", "2026-01-07", "08:00", "16:30"),
    ("SAN.MC", "BME", "2026-01-07", "08:00", "16:30"),
    ("TLV.RO", "BVB", "2026-01-07", "08:00", "15:45"),            # 10:00 - 17:45 EET (UTC+2)
    ("TLV.RO", "BVB", "2026-07-07", "07:00", "14:45"),            # EEST (UTC+3)
])
def test_session_hours_follow_each_exchanges_local_open_and_close(symbol, exchange, day, opens, closes):
    cls = "stock_ro" if symbol.endswith(".RO") else "stock_us" if exchange == "US" else "stock_eu"
    want = (pd.Timestamp(f"{day} {opens}", tz="UTC"), pd.Timestamp(f"{day} {closes}", tz="UTC"))
    assert sessions.session_hours(inst(symbol, cls, exchange), day) == want
    assert sessions.session_hours(inst(symbol, cls), date.fromisoformat(day)) == want     # from the suffix


def test_markets_without_a_daily_open_have_no_session_hours():
    for info in (inst("BTC-USD", "crypto", "CRYPTO"), inst("EURUSD=X", "forex", "FX"),
                 inst("GC=F", "commodity", "COMEX"), inst("XYZ.HK"), inst("")):
        assert sessions.session_hours(info, "2026-01-07") is None


# --------------------------------------------------------------------- crypto, forex, futures

def test_crypto_drops_the_bar_of_the_current_utc_day_every_day_of_the_week():
    df = bars(["2026-01-09", "2026-01-10", "2026-01-11"])            # Friday, Saturday, Sunday
    btc = inst("BTC-USD", "crypto", "CRYPTO")
    assert kept(sessions.closed_daily(df, btc, "2026-01-10T23:59:00Z")) == ["2026-01-09"]
    assert kept(sessions.closed_daily(df, btc, "2026-01-11T00:00:00Z")) == ["2026-01-09", "2026-01-10"]
    assert kept(sessions.closed_daily(df, btc, "2026-01-11T23:59:59Z")) == ["2026-01-09", "2026-01-10"]
    assert kept(sessions.closed_daily(df, btc, "2026-01-12T00:00:00Z")) == ["2026-01-09", "2026-01-10", "2026-01-11"]
    assert kept(sessions.closed_daily(df, inst("ETH-USD"), "2026-01-11T12:00:00Z")) == ["2026-01-09", "2026-01-10"]
    # in summer too it is the UTC date, not London's (which has already turned at 23:30 UTC)
    summer = bars(["2026-07-06", "2026-07-07"])
    assert kept(sessions.closed_daily(summer, btc, "2026-07-07T23:30:00Z")) == ["2026-07-06"]
    assert kept(sessions.closed_daily(summer, btc, "2026-07-08T00:00:00Z")) == ["2026-07-06", "2026-07-07"]


def test_forex_drops_the_bar_of_the_current_london_date():
    eur = inst("EURUSD=X", "forex", "FX")
    winter = bars(["2026-01-06", "2026-01-07"])
    assert kept(sessions.closed_daily(winter, eur, "2026-01-07T23:59:00Z")) == ["2026-01-06"]
    assert kept(sessions.closed_daily(winter, eur, "2026-01-08T00:00:00Z")) == ["2026-01-06", "2026-01-07"]
    # in summer London is an hour ahead of UTC: its date turns at 23:00 UTC
    summer = bars(["2026-07-06", "2026-07-07"])
    assert kept(sessions.closed_daily(summer, eur, "2026-07-07T22:59:00Z")) == ["2026-07-06"]
    assert kept(sessions.closed_daily(summer, eur, "2026-07-07T23:00:00Z")) == ["2026-07-06", "2026-07-07"]
    assert kept(sessions.closed_daily(summer, inst("USDJPY=X"), "2026-07-07T22:59:00Z")) == ["2026-07-06"]


@pytest.mark.parametrize("symbol,cls,exchange", [
    ("GC=F", "commodity", "COMEX"), ("CL=F", "commodity", "NYMEX"), ("ZC=F", "commodity", "CBOT"),
    ("KC=F", "commodity", "ICE"), ("ES=F", "", "CME"), ("NG=F", "", ""), ("DX-Y.NYB", "index", "INDEX"),
])
def test_futures_bar_is_final_at_17_chicago(symbol, cls, exchange):
    info = inst(symbol, cls, exchange)
    assert_final_at(info, "2026-01-07", "2026-01-07T23:00:00Z")      # CST (UTC-6)
    assert_final_at(info, "2026-07-07", "2026-07-07T22:00:00Z")      # CDT (UTC-5)


@pytest.mark.parametrize("symbol,final_utc", [
    ("^GSPC", "2026-01-07T21:15:00Z"), ("^VIX", "2026-01-07T21:15:00Z"), ("^TNX", "2026-01-07T21:15:00Z"),
    ("^GDAXI", "2026-01-07T16:45:00Z"), ("^STOXX50E", "2026-01-07T16:45:00Z"), ("^FCHI", "2026-01-07T16:45:00Z"),
    ("^FTSE", "2026-01-07T16:45:00Z"),
    ("^N225", "2026-01-07T06:45:00Z"),                                # 15:30 Tokyo + 15 min
    ("^HSI", "2026-01-07T08:25:00Z"),                                 # 16:10 Hong Kong + 15 min
])
def test_indices_use_their_home_exchange(symbol, final_utc):
    assert_final_at(inst(symbol, "index", "INDEX"), "2026-01-07", final_utc)
    assert_final_at(inst(symbol), "2026-01-07", final_utc)


def test_unknown_instruments_wait_until_22_15_utc():
    for info in (inst("XYZ.HK"), inst("^XYZ", "index", "INDEX"), inst("ABC.QQ", "stock_eu"), inst("")):
        assert_final_at(info, "2026-01-07", "2026-01-07T22:15:00Z")


# --------------------------------------------------------------------------- calendars, frames

def test_weekends_keep_fridays_bar_and_mondays_bar_waits_for_the_close():
    df = bars(["2026-01-08", "2026-01-09", "2026-01-12"])            # Thursday, Friday and a Monday row
    aapl = inst("AAPL", "stock_us", "US")
    assert kept(sessions.closed_daily(df.iloc[:2], aapl, "2026-01-10T12:00:00Z")) == ["2026-01-08", "2026-01-09"]
    assert kept(sessions.closed_daily(df.iloc[:2], aapl, "2026-01-11T23:00:00Z")) == ["2026-01-08", "2026-01-09"]
    assert kept(sessions.closed_daily(df, aapl, "2026-01-12T13:00:00Z")) == ["2026-01-08", "2026-01-09"]
    assert kept(sessions.closed_daily(df, aapl, "2026-01-12T21:15:00Z")) == ["2026-01-08", "2026-01-09", "2026-01-12"]


def test_empty_frame_comes_back_empty():
    empty = bars([])
    out = sessions.closed_daily(empty, inst("AAPL", "stock_us", "US"), "2026-01-07T12:00:00Z")
    assert out.empty and list(out.columns) == list(empty.columns)
    # the clock is checked all the same, or a naive one would pass silently for every symbol whose frame is empty
    with pytest.raises(ValueError):
        sessions.closed_daily(empty, inst("AAPL", "stock_us", "US"), "2026-01-07 12:00")


def test_tz_naive_and_tz_aware_date_indexes_give_the_same_answer():
    dates = ["2026-01-06", "2026-01-07"]
    aapl = inst("AAPL", "stock_us", "US")
    now = "2026-01-07T20:00:00Z"                                      # 15:00 in New York: 01-07 still trading
    naive = sessions.closed_daily(bars(dates), aapl, now)
    aware = sessions.closed_daily(bars(dates, tz="America/New_York"), aapl, now)     # yfinance: local midnights
    assert kept(naive) == kept(aware) == ["2026-01-06"]
    assert str(aware.index.tz) == "America/New_York"                  # the frame comes back as it came in
    crypto = sessions.closed_daily(bars(dates, tz="UTC"), inst("BTC-USD", "crypto"), now)
    assert kept(crypto) == ["2026-01-06"]


def test_pure_and_any_aware_clock_is_accepted_but_a_naive_one_is_refused():
    df = bars(["2026-01-06", "2026-01-07"])
    snap = df.copy()
    aapl = inst("AAPL", "stock_us", "US")
    clocks = ("2026-01-07T20:00:00Z", "2026-01-07T22:00:00+02:00", pd.Timestamp("2026-01-07 20:00", tz="UTC"),
              datetime(2026, 1, 7, 20, 0, tzinfo=timezone.utc), pd.Timestamp("2026-01-07 15:00", tz="America/New_York"))
    for now in clocks:
        out = sessions.closed_daily(df, aapl, now)
        assert kept(out) == ["2026-01-06"] and out is not df
    pd.testing.assert_frame_equal(df, snap)
    # a clock without a zone may be the PC's local time: read as UTC it would make a forming bar look final
    for now in (None, "2026-01-07 20:00", datetime(2026, 1, 7, 20, 0), pd.Timestamp("2026-01-07 20:00")):
        with pytest.raises(ValueError):
            sessions.closed_daily(df, aapl, now)
        with pytest.raises(ValueError):
            sessions.unfinished_from(aapl, now)
