import os
import time

import pytest

from trader import config
from trader import universe as U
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


# --- beyond the plan's four tests: scraper rules, failure handling and caching (all offline) ---------------

def test_static_flags_and_currencies():
    st = static_instruments()
    assert all(i.tradable == (i.cls in ("etf", "crypto")) for i in st)       # only ETFs/ETCs and crypto are buyable
    assert all(i.currency and i.exchange for i in st)
    assert all(i.symbol.endswith("-USD") for i in st if i.cls == "crypto")
    assert all(i.symbol.endswith("=X") for i in st if i.cls == "forex")
    eurron = [i for i in st if i.symbol == "EURRON=X"][0]
    assert (eurron.currency, eurron.exchange) == ("RON", "FX")               # forex currency = quote currency
    assert not {"SPY", "QQQ", "VOO", "IVV"} & {i.symbol for i in st}         # US-domiciled ETFs: not buyable in the EU


def test_cent_quoted_futures_keep_yahoos_currency():
    by = {i.symbol: i for i in static_instruments() if i.cls == "commodity"}
    # Yahoo quotes grains and softs in US cents ("USX"); "USD" would make a 450 look like 450 dollars
    assert {s for s, i in by.items() if i.currency == "USX"} == {"ZC=F", "ZW=F", "ZS=F", "KC=F", "SB=F"}
    assert {by[s].currency for s in ("GC=F", "SI=F", "PL=F", "HG=F", "CL=F", "BZ=F", "NG=F", "CC=F")} == {"USD"}


def test_crypto_list_is_curated():
    crypto = {i.symbol for i in static_instruments() if i.cls == "crypto"}
    assert 30 <= len(crypto) <= 40
    assert {"BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD"} <= crypto            # the mini universe needs these
    exchange_tokens = {"BNB", "LEO", "WBT", "OKB", "CRO", "JST", "HTX", "BGB", "GT", "KCS", "NIGHT"}
    stablecoins = {"USDT", "USDC", "DAI", "USDE", "USDS", "PYUSD", "FDUSD", "TUSD"}
    privacy_coins = {"ZEC", "XMR"}                  # EU AML rules bar regulated venues from them from mid-2027
    unwanted = exchange_tokens | stablecoins | privacy_coins
    assert not {f"{b}-USD" for b in unwanted} & crypto                       # not buyable by a beginner / not an asset


def test_fx_crypto_mode_and_unknown_mode():
    assert {i.cls for i in load_universe("fx_crypto")} == {"crypto", "forex", "commodity"}
    with pytest.raises(ValueError):
        load_universe("nope")


def test_normalise_ticker_rules():
    n = U._normalise_ticker
    assert n("BRK.B", "") == "BRK-B"                               # US share class: dot -> dash
    assert n("BT.A", ".L") == "BT-A.L"                             # FTSE share class
    assert n("BP.", ".L") == "BP.L"                                # trailing dot dropped
    assert n("SAP", ".DE") == "SAP.DE"
    assert n("SAP.DE", ".DE") == "SAP.DE"                          # an existing suffix is never doubled
    assert n("AIR.PA", ".DE") == "AIR.PA"                          # the DAX table lists Airbus with its Paris suffix
    assert n("BVB: TLV", ".RO") == "TLV.RO"                        # exchange prefix dropped
    assert n("TLV Arhivat în 31 decembrie 2019", ".RO") == "TLV.RO"
    assert n("VOLV B", ".ST") == "VOLV-B.ST"
    assert n("XYZ.BR", ".DE") is None                              # a foreign suffix we do not cover
    assert n("50", ".RO") is None                                  # a table total, not a ticker
    assert n(float("nan"), "") is None


def test_members_from_html_prefers_the_ticker_table_over_a_bigger_changes_table():
    html = """
    <table><thead><tr><th>Symbol</th><th>Security</th></tr></thead>
      <tbody><tr><td>AAA</td><td>Alpha Corp.[1]</td></tr><tr><td>BRK.B</td><td>Berkshire</td></tr></tbody></table>
    <table><thead><tr><th colspan="2">Added</th></tr><tr><th>Ticker</th><th>Security</th></tr></thead>
      <tbody><tr><td>X1</td><td>One</td></tr><tr><td>X2</td><td>Two</td></tr><tr><td>X3</td><td>Three</td></tr></tbody></table>
    """
    rows = U._members_from_html(html, "")
    assert [(i.symbol, i.name, i.cls, i.currency) for i in rows] == [
        ("AAA", "Alpha Corp.", "stock_us", "USD"), ("BRK-B", "Berkshire", "stock_us", "USD")]


def test_stock_market_attributes_follow_the_suffix():
    assert U._stock("SHEL.L", "Shell") == Instrument("SHEL.L", "Shell", "stock_eu", "LSE", "GBp", "GB", True)
    assert U._stock("NESN.SW", "Nestlé") == Instrument("NESN.SW", "Nestlé", "stock_eu", "SIX", "CHF", "CH", True)
    assert U._stock("TLV.RO", "Banca Transilvania") == Instrument(
        "TLV.RO", "Banca Transilvania", "stock_ro", "BVB", "RON", "RO", True)
    assert U._stock("AAPL", "Apple") == Instrument("AAPL", "Apple", "stock_us", "US", "USD", "US", True)


def test_scrape_warns_and_skips_a_failed_source(monkeypatch, capsys):
    monkeypatch.setattr(U, "_PAUSE", 0)

    def fake(src):
        if src.label == "DAX":
            raise RuntimeError("page changed")
        return [U._stock("AAPL", "Apple")]

    monkeypatch.setattr(U, "_fetch_source", fake)
    members, failed = U._scrape()
    assert [s.label for s in failed] == ["DAX"]
    assert [m.symbol for m in members] == ["AAPL"]                 # deduped across sources
    assert "DAX" in capsys.readouterr().err


def test_build_universe_patches_a_failed_source_from_the_snapshot(monkeypatch):
    dax = next(s for s in U.SOURCES if s.label == "DAX")
    fresh = [U._stock("AAPL", "Apple"), U._stock("SAP.DE", "SAP")]
    snapshot = [U._stock("AAPL", "Apple (old)"), U._stock("SAP.DE", "SAP (old)"), U._stock("BMW.DE", "BMW"),
                U._stock("MC.PA", "LVMH")]
    monkeypatch.setattr(U, "_scrape", lambda: (fresh, [dax]))
    monkeypatch.setattr(U, "_snapshot", lambda: snapshot)
    u = U.build_universe()
    by = {i.symbol: i for i in u}
    assert "BMW.DE" in by                                          # Xetra failed -> its snapshot members come back
    assert "MC.PA" not in by                                       # Paris was fetched fine -> no stale rows
    assert by["SAP.DE"].name == "SAP"                              # first (fresh) wins
    assert u.complete is False                                     # so load_universe will not cache it


def test_build_universe_survives_the_network_being_down(monkeypatch):
    def down(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(U, "_get", down)
    monkeypatch.setattr(U, "_PAUSE", 0)
    u = U.build_universe(online=True)
    assert sum(1 for i in u if i.cls.startswith("stock_")) > 1200
    assert len({i.symbol for i in u}) == len(u)
    assert u.complete is False


def test_load_universe_full_is_cached_for_30_days(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VAR", tmp_path)
    calls = []

    def fake_build(online=True):
        calls.append(online)
        return U._Built(static_instruments()[:3])

    monkeypatch.setattr(U, "build_universe", fake_build)
    first = load_universe("full")
    assert len(first) == 3 and (tmp_path / "universe.json").exists()
    assert load_universe("full") == first and len(calls) == 1      # served from var/universe.json
    old = time.time() - 31 * 86400
    os.utime(tmp_path / "universe.json", (old, old))
    load_universe("full")
    assert len(calls) == 2                                         # older than 30 days -> rebuilt


def test_load_universe_does_not_cache_a_snapshot_build(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VAR", tmp_path)
    built = U._Built(static_instruments()[:2])
    built.complete = False
    monkeypatch.setattr(U, "build_universe", lambda online=True: built)
    assert len(load_universe("full")) == 2
    assert not (tmp_path / "universe.json").exists()               # the next run retries the network


def test_delisted_symbols_never_reach_the_universe(tmp_path):
    """ECV.DE (Encavis) was taken private: the snapshot still lists it, the built and the cached universe must not."""
    import json
    from trader import universe as uni

    assert "ECV.DE" in {i.symbol for i in uni._snapshot()}                 # the premise: the stale snapshot has it
    assert not uni.DELISTED & {i.symbol for i in uni.build_universe(online=False)}
    cache = tmp_path / "universe.json"
    cache.write_text(json.dumps([{"symbol": "ECV.DE", "name": "Encavis", "cls": "stock_eu", "exchange": "XETRA",
                                  "currency": "EUR", "country": "DE", "tradable": True},
                                 {"symbol": "SAP.DE", "name": "SAP", "cls": "stock_eu", "exchange": "XETRA",
                                  "currency": "EUR", "country": "DE", "tradable": True}]), encoding="utf-8")
    assert [i.symbol for i in uni._cached_full(cache)] == ["SAP.DE"]
