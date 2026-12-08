"""Tests for trader.data.calendar: the ForexFactory week, Nasdaq earnings, yfinance dates, measured reaction.

Fixtures (saved from the live endpoints on 2026-12-07):

* ``fixtures/ff_week.json``          the whole ForexFactory weekly feed (week of 2026-12-06), as served
* ``fixtures/nasdaq_earnings.json``  the Nasdaq earnings calendar for 2026-12-08, trimmed to 15 rows

Every network call goes through an injected fake fetch (or a patched ``requests.get``): no test touches the network.
"""
from __future__ import annotations

import hashlib
import json
import re
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import requests

import trader
from trader.data import calendar as cal

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- http_get_json

class FakeResponse:
    def __init__(self, payload=None, status: int = 200):
        self.payload, self.status = payload, status

    def raise_for_status(self):
        if not 200 <= self.status < 300:
            raise requests.HTTPError(f"HTTP {self.status}")

    def json(self):
        return self.payload


def patch_get(monkeypatch, response: FakeResponse) -> dict:
    """Replace requests.get with a recorder that answers `response`; returns what the code under test sent."""
    seen: dict = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return response

    monkeypatch.setattr(cal.requests, "get", fake_get)
    return seen


def test_http_get_json_sends_browser_ua_with_timeout_and_tls_verification(monkeypatch):
    seen = patch_get(monkeypatch, FakeResponse({"ok": 1}))
    assert cal.http_get_json("https://example.test/x") == {"ok": 1}
    assert seen["url"] == "https://example.test/x"
    assert seen["timeout"] == 15
    assert seen["verify"] is True
    assert seen["headers"]["User-Agent"].startswith("Mozilla/5.0")


def test_http_get_json_merges_caller_headers_over_the_defaults(monkeypatch):
    seen = patch_get(monkeypatch, FakeResponse([]))
    cal.http_get_json("https://example.test/x", headers={"Origin": "https://o.test", "User-Agent": "custom/1"})
    assert seen["headers"]["Origin"] == "https://o.test"
    assert seen["headers"]["User-Agent"] == "custom/1"


@pytest.mark.parametrize("status", [403, 404, 429, 500, 503])
def test_http_get_json_raises_on_non_2xx(monkeypatch, status):
    patch_get(monkeypatch, FakeResponse({"error": "x"}, status=status))
    with pytest.raises(requests.HTTPError):
        cal.http_get_json("https://example.test/x")


# --------------------------------------------------------------------------- load_events

def test_load_events_reads_the_knowledge_file_once():
    events = cal.load_events()
    path = Path(trader.__file__).parent / "knowledge" / "events.json"
    assert events == json.loads(path.read_text(encoding="utf-8"))
    assert len(events) >= 30
    assert cal.load_events() is events                                   # cached: the same list object


# --------------------------------------------------------------------------- match_event

# (ForexFactory title, ForexFactory "country" = currency, expected knowledge key) against the real knowledge file
REAL_MAPPING = [
    ("CPI m/m", "USD", "us_cpi"), ("CPI y/y", "USD", "us_cpi"), ("Core CPI y/y", "USD", "us_core_cpi"),
    ("Non-Farm Employment Change", "USD", "us_nfp"), ("ADP Non-Farm Employment Change", "USD", "us_adp"),
    ("Federal Funds Rate", "USD", "fed_rate"), ("FOMC Statement", "USD", "fomc_statement"),
    ("FOMC Press Conference", "USD", "fomc_press"),
    ("CPI y/y", "CAD", "cpi_other"), ("CPI m/m", "CAD", "cpi_other"),     # never the US entry
    ("CPI y/y", "GBP", "uk_cpi"), ("CPI y/y", "CNY", "cn_cpi"), ("CPI Flash Estimate y/y", "EUR", "eu_cpi"),
    ("Cash Rate", "AUD", "rba_rate"), ("Overnight Rate", "CAD", "boc_rate"),
    ("RBA Press Conference", "AUD", "central_bank_speech"), ("OPEC Meetings", "ALL", "opec_meeting"),
    # the wrong matches of the M3 calendar review, now on the entry that explains them
    ("German Prelim CPI m/m", "EUR", "de_cpi"), ("German Final CPI m/m", "EUR", "cpi_other"),
    ("French Final CPI m/m", "EUR", "cpi_other"), ("Spanish Flash CPI y/y", "EUR", "cpi_other"),
    ("Italian Prelim CPI m/m", "EUR", "cpi_other"), ("Core CPI Flash Estimate y/y", "EUR", "eu_cpi"),
    ("Final Core CPI y/y", "EUR", "eu_cpi"),
    ("Advance GDP q/q", "USD", "us_gdp"), ("GDP q/y", "CNY", "cn_gdp"), ("GDP m/m", "GBP", "gdp_other"),
    ("ADP Weekly Employment Change", "USD", "us_adp_weekly"),
    ("Flash Manufacturing PMI", "USD", "us_flash_pmi"), ("Flash Services PMI", "USD", "us_flash_pmi"),
    ("Chicago PMI", "USD", "us_chicago_pmi"), ("Final Manufacturing PMI", "USD", "us_final_pmi"),
    ("Final Services PMI", "USD", "us_final_pmi"), ("ISM Manufacturing PMI", "USD", "us_ism_manufacturing"),
    ("ISM Manufacturing Prices", "USD", "us_ism_manufacturing_prices"), ("Core CPI y/y", "GBP", "uk_core_cpi"),
    # events the knowledge base did not explain before
    ("10-y Bond Auction", "USD", "us_bond_auction"), ("30-y Bond Auction", "USD", "us_bond_auction"),
    ("Revised Nonfarm Productivity q/q", "USD", "us_productivity"),
    ("Prelim Nonfarm Productivity q/q", "USD", "us_productivity"),
    ("Revised Unit Labor Costs q/q", "USD", "us_unit_labor_costs"), ("Natural Gas Storage", "USD", "us_natgas_storage"),
    ("API Weekly Statistical Bulletin", "USD", "us_api_crude"), ("NFIB Small Business Index", "USD", "us_nfib"),
    ("Federal Budget Balance", "USD", "us_budget"), ("Consumer Credit m/m", "USD", "us_consumer_credit"),
    ("Employment Cost Index q/q", "USD", "us_eci"), ("Empire State Manufacturing Index", "USD", "us_empire_state"),
    ("Philly Fed Manufacturing Index", "USD", "us_philly_fed"),
    ("President Trump Speaks", "USD", "us_president_speech"),
    ("German Industrial Production m/m", "EUR", "de_industrial_production"),
    ("Italian Industrial Production m/m", "EUR", "it_industrial_production"),
    ("German Factory Orders m/m", "EUR", "de_factory_orders"), ("Sentix Investor Confidence", "EUR", "eu_sentix"),
    ("Eurogroup Meetings", "EUR", "eu_eurogroup"), ("ECOFIN Meetings", "EUR", "eu_ecofin"),
    ("Italian 10-y Bond Auction", "EUR", "it_bond_auction"),
    ("Industrial Production m/m", "GBP", "uk_industrial_production"),
    ("Manufacturing Production m/m", "GBP", "uk_manufacturing_production"),
    ("Consumer Inflation Expectations", "GBP", "uk_inflation_expectations"),
    ("Average Earnings Index 3m/y", "GBP", "uk_average_earnings"), ("10-y Bond Auction", "GBP", "uk_bond_auction"),
    ("Average Cash Earnings y/y", "JPY", "jp_wages"), ("PPI y/y", "JPY", "jp_ppi"),
    ("Household Spending y/y", "JPY", "jp_household_spending"), ("Tankan Manufacturing Index", "JPY", "jp_tankan"),
    ("30-y Bond Auction", "JPY", "jp_bond_auction"),
    ("New Loans", "CNY", "cn_new_loans"), ("M2 Money Supply y/y", "CNY", "cn_m2"),
    ("Foreign Currency Reserves", "CHF", "ch_fx_reserves"), ("Building Permits m/m", "CAD", "ca_building_permits"),
    # review round 1: more wrong matches, and real titles that had no entry or only a generic one
    ("Prelim UoM Inflation Expectations", "USD", "us_uom_inflation_expectations"),
    ("Revised UoM Inflation Expectations", "USD", "us_uom_inflation_expectations"),
    ("Revised UoM Consumer Sentiment", "USD", "us_consumer_sentiment"),
    ("Monetary Policy Report Hearings", "GBP", "central_bank_speech"),
    ("BOE Monetary Policy Report", "GBP", "boe_rate"), ("Monetary Policy Summary", "GBP", "boe_rate"),
    ("MPC Official Bank Rate Votes", "GBP", "boe_rate"),
    ("ZEW Economic Sentiment", "EUR", "eu_zew"), ("German ZEW Economic Sentiment", "EUR", "de_zew"),
    ("Spanish Manufacturing PMI", "EUR", "pmi_other"), ("Italian Services PMI", "EUR", "pmi_other"),
    ("French Flash Services PMI", "EUR", "eu_pmi"), ("German Final Manufacturing PMI", "EUR", "eu_pmi"),
    ("Final Services PMI", "EUR", "eu_pmi"),
    ("FOMC Member Powell Speaks", "USD", "fed_speakers"), ("Fed Chair Powell Testifies", "USD", "fed_chair"),
    ("ECB President-Designate Hernandez de Cos Speaks", "EUR", "ecb_president_designate"),
    ("ECB President Lagarde Speaks", "EUR", "ecb_press"),
    ("Richmond Manufacturing Index", "USD", "us_richmond_fed"),
    ("Advance GDP Price Index q/q", "USD", "us_gdp_price_index"),
    ("Final GDP Price Index q/q", "USD", "us_gdp_price_index"),
    ("Industrial Production m/m", "USD", "us_industrial_production"),
    ("Industrial Production m/m", "EUR", "industrial_production_other"),
    ("French Industrial Production m/m", "EUR", "industrial_production_other"),
    ("Industrial Production y/y", "CNY", "industrial_production_other"),
    ("Prelim Industrial Production m/m", "JPY", "industrial_production_other"),
    ("German 10-y Bond Auction", "EUR", "bond_auction_other"), ("Spanish 10-y Bond Auction", "EUR", "bond_auction_other"),
    ("10-y Bond Auction", "JPY", "bond_auction_other"), ("30-y Bond Auction", "GBP", "bond_auction_other"),
    ("German Unemployment Change", "EUR", "jobs_other"), ("Spanish Unemployment Change", "EUR", "jobs_other"),
    ("Tokyo Core CPI y/y", "JPY", "jp_cpi"), ("National Core CPI y/y", "JPY", "jp_cpi"),
    ("1-y Loan Prime Rate", "CNY", "cn_lpr"), ("5-y Loan Prime Rate", "CNY", "cn_lpr"),
    ("Wage Price Index q/q", "AUD", "au_wages"), ("Inflation Expectations q/q", "NZD", "nz_inflation_expectations"),
    ("Annual Budget Release", "GBP", "uk_budget"), ("Autumn Forecast Statement", "GBP", "uk_budget"),
    ("Treasury Sec Yellen Speaks", "USD", "us_treasury_secretary"),
    ("S&P/CS Composite-20 HPI y/y", "USD", "us_housing"),
    # review round 2: central-bank minutes have their own entry, not the speech one
    ("BOC Summary of Deliberations", "CAD", "central_bank_minutes"),
    ("Monetary Policy Meeting Minutes", "AUD", "central_bank_minutes"),
    ("ECB Monetary Policy Meeting Accounts", "EUR", "central_bank_minutes"),
    ("BOJ Summary of Opinions", "JPY", "central_bank_minutes"),
]


@pytest.mark.parametrize("title,cur,key", REAL_MAPPING)
def test_match_event_on_the_real_knowledge_file(title, cur, key):
    entry = cal.match_event(cal.load_events(), title, cur)
    assert entry is not None and entry["key"] == key


# (ForexFactory title, currency, a key it must NOT map to): the wrong matches the M3 calendar review found.
# A wrong explanation is worse than none.
REAL_NOT_MAPPING = [
    ("German Final CPI m/m", "EUR", "de_cpi"), ("German Final CPI m/m", "EUR", "eu_cpi"),
    ("French Final CPI m/m", "EUR", "eu_cpi"), ("French Prelim CPI m/m", "EUR", "eu_cpi"),
    ("Spanish Flash CPI y/y", "EUR", "eu_cpi"), ("Italian Prelim CPI m/m", "EUR", "eu_cpi"),
    ("Advance GDP Price Index q/q", "USD", "us_gdp"), ("Advance GDP Price Index q/q", "USD", "gdp_other"),
    ("Prelim GDP Price Index q/q", "USD", "us_gdp"), ("Final GDP Price Index y/y", "JPY", "gdp_other"),
    ("Final GDP Price Index y/y", "CNY", "cn_gdp"),                    # probes the Chinese entry's own pattern
    ("ADP Weekly Employment Change", "USD", "us_adp"),
    ("Chicago PMI", "USD", "us_flash_pmi"), ("Final Manufacturing PMI", "USD", "us_flash_pmi"),
    ("Final Services PMI", "USD", "us_flash_pmi"), ("ISM Manufacturing Prices", "USD", "us_ism_manufacturing"),
    ("Core CPI y/y", "GBP", "uk_cpi"),
    ("Vice President Vance Speaks", "USD", "us_president_speech"),     # probes the anchor at the start
    # review round 1
    ("Prelim UoM Inflation Expectations", "USD", "us_consumer_sentiment"),
    ("Revised UoM Inflation Expectations", "USD", "us_consumer_sentiment"),
    ("Monetary Policy Report Hearings", "GBP", "boe_rate"),            # a hearing in parliament, not a decision
    ("ZEW Economic Sentiment", "EUR", "de_zew"),                       # the euro-area figure
    ("Spanish Manufacturing PMI", "EUR", "eu_pmi"), ("Italian Services PMI", "EUR", "eu_pmi"),
    ("FOMC Member Powell Speaks", "USD", "fed_chair"),
    ("ECB President-Designate Hernandez de Cos Speaks", "EUR", "ecb_press"),
    ("Industrial Production m/m", "USD", "industrial_production_other"),   # the US is not "another country"
    ("Assist Treasury Sec Kashkari Speaks", "USD", "us_treasury_secretary"),
    ("BOJ Core CPI y/y", "JPY", "jp_cpi"),                             # the BoJ's own measure also drops energy
    # review round 2
    ("Monetary Policy Meeting Minutes", "AUD", "central_bank_speech"),  # minutes are not a speech
]


@pytest.mark.parametrize("title,cur,wrong", REAL_NOT_MAPPING)
def test_match_event_never_gives_the_wrong_explanations_found_in_review(title, cur, wrong):
    entry = cal.match_event(cal.load_events(), title, cur)
    assert entry is None or entry["key"] != wrong


def test_final_pmis_are_low_importance():
    assert {e["key"]: e["importance"] for e in cal.load_events()}.get("us_final_pmi") == 1


# Events the feed never gives a forecast. Their texts say so and name what the number is compared with, instead of
# "above/below expectations" with nothing in the app to compare against.
NO_FORECAST = {
    "us_api_crude": "nu apar cifre",                   # API sells its data: the row has no numbers at all
    "ch_fx_reserves": "Nu are prognoză",
    "us_uom_inflation_expectations": "Nu are prognoză",
    "nz_inflation_expectations": "Nu are prognoză",
    "uk_inflation_expectations": "Nu are prognoză",
    "us_adp_weekly": "Nu are prognoză",
}


@pytest.mark.parametrize("key,says", NO_FORECAST.items())
def test_entries_of_events_without_a_forecast_say_what_the_number_is_compared_with(key, says):
    entry = {e["key"]: e for e in cal.load_events()}.get(key)
    assert entry is not None and says in entry["what_ro"]
    assert "decât se aștepta" not in entry["above_ro"] + entry["below_ro"]


# crafted list: the generic "ALL" entry deliberately comes FIRST in the file
CRAFTED = [
    {"key": "any_cpi", "currency": "ALL", "match": [r"\bcpi\b"]},
    {"key": "us_cpi", "currency": "USD", "match": [r"\bcore cpi\b", r"\bcpi\b"]},
    {"key": "us_cpi_dup", "currency": "USD", "match": [r"\bcpi\b"]},
    {"key": "ca_rate", "currency": "CAD", "match": [r"\bovernight rate\b"]},
]


def test_match_event_same_currency_beats_a_generic_entry_listed_earlier():
    assert cal.match_event(CRAFTED, "CPI y/y", "USD")["key"] == "us_cpi"


def test_match_event_other_currency_never_maps_to_the_us_entry():
    assert cal.match_event(CRAFTED, "CPI y/y", "CAD")["key"] == "any_cpi"
    assert cal.match_event(CRAFTED, "CPI y/y", "JPY")["key"] == "any_cpi"     # no JPY entries at all


def test_match_event_takes_the_first_matching_entry_in_file_order():
    assert cal.match_event(CRAFTED, "Core CPI m/m", "USD") is CRAFTED[1]      # the entry itself, not a copy


def test_match_event_is_case_insensitive_and_returns_none_without_a_match():
    assert cal.match_event(CRAFTED, "cpi y/y", "USD")["key"] == "us_cpi"
    assert cal.match_event(CRAFTED, "Haircut Index", "USD") is None
    assert cal.match_event(CRAFTED, "Overnight Rate", "USD") is None          # a CAD entry does not leak to USD


def reference_match_event(events, title, currency):
    """The lookup exactly as the task specifies it (patterns not precompiled), for a differential test."""
    def first(entries):
        return next((e for e in entries if any(re.search(p, title, re.I) for p in e["match"])), None)
    own = first([e for e in events if e["currency"] == currency])
    return own or first([e for e in events if e["currency"] == "ALL"])


def test_match_event_agrees_with_the_reference_lookup_on_every_saved_title_and_currency():
    events = cal.load_events()
    titles = ({r["title"] for r in load_fixture("ff_week.json")} | {t for t, _, _ in REAL_MAPPING}
              | {t for t, _, _ in REAL_NOT_MAPPING})
    currencies = {e["currency"] for e in events} | {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY",
                                                    "All", "XXX"}
    assert len(titles) > 90 and len(currencies) >= 11
    for title in titles:
        for currency in currencies:
            assert cal.match_event(events, title, currency) is reference_match_event(events, title, currency), (
                title, currency)


def test_match_event_compiles_each_pattern_only_once(monkeypatch):
    pattern = r"\bonce-only-pattern-7f3a\b"
    compiled: list[str] = []
    real_compile = re.compile
    monkeypatch.setattr(cal.re, "compile", lambda p, flags=0: compiled.append(p) or real_compile(p, flags))
    events = [{"key": "k", "currency": "USD", "match": [pattern]}]
    for _ in range(5):
        assert cal.match_event(events, "Once-Only-Pattern-7f3a", "USD")["key"] == "k"
    assert compiled.count(pattern) == 1


# --------------------------------------------------------------------------- fetch_week

EVENT_KEYS = {"id", "t", "title", "cur", "impact", "forecast", "previous",
              "kb", "name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro"}
KB_FIELDS = ("kb", "name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro")
IMPACT = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}
UTC_ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def ff_item(title, cur="USD", date="2026-12-10T08:30:00-05:00", impact="High", forecast="", previous=""):
    """One raw ForexFactory record, shaped like the live feed."""
    return {"title": title, "country": cur, "date": date, "impact": impact, "forecast": forecast, "previous": previous}


def fake_fetch(payload):
    """A fake fetch that answers every URL with `payload` (or raises it, when it is an exception) and records calls."""
    calls: list = []

    def fetch(url, headers=None):
        calls.append((url, headers))
        if isinstance(payload, Exception):
            raise payload
        return payload

    fetch.calls = calls
    return fetch


@pytest.fixture(scope="module")
def ff_raw():
    return load_fixture("ff_week.json")


@pytest.fixture(scope="module")
def week(ff_raw):
    return cal.fetch_week(fake_fetch(ff_raw))


def find(events, title, cur):
    hits = [e for e in events if e["title"] == title and e["cur"] == cur]
    assert len(hits) == 1, (title, cur, len(hits))
    return hits[0]


def test_fetch_week_requests_the_forexfactory_url(ff_raw):
    fetch = fake_fetch(ff_raw)
    cal.fetch_week(fetch)
    assert [url for url, _ in fetch.calls] == [cal.FF_URL]
    assert cal.FF_URL == "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def test_fetch_week_events_have_exactly_the_documented_shape(week):
    assert week
    for e in week:
        assert set(e) == EVENT_KEYS, e["title"]
        assert UTC_ISO.fullmatch(e["t"]), e["t"]
        assert e["id"].startswith("ff-") and len(e["id"]) == 13
        assert e["impact"] in (0, 1, 2, 3)
        for field in ("forecast", "previous"):
            assert e[field] is None or (isinstance(e[field], str) and e[field] == e[field].strip() != "")


def test_fetch_week_keeps_impact_two_or_more_or_a_knowledge_match(ff_raw, week):
    events = cal.load_events()
    expected = {(r["title"], r["country"]) for r in ff_raw
                if IMPACT[r["impact"]] >= 2 or cal.match_event(events, r["title"], r["country"])}
    assert {(e["title"], e["cur"]) for e in week} == expected
    assert all(e["impact"] >= 2 or e["kb"] for e in week)
    dropped = [r for r in ff_raw if (r["title"], r["country"]) not in expected]
    assert dropped and all(IMPACT[r["impact"]] <= 1 for r in dropped)           # nothing important is lost
    assert sum(1 for r in ff_raw if IMPACT[r["impact"]] >= 2) == sum(1 for e in week if e["impact"] >= 2) == 26


def test_fetch_week_golden_count_for_the_saved_week():
    # Pins the filter on the saved week with the current knowledge base: 26 High/Medium events (all explained)
    # plus 56 Low events that match an entry. Extending events.json can change it: re-check, then update.
    raw = load_fixture("ff_week.json")
    assert len(raw) == 103
    assert len(cal.fetch_week(fake_fetch(raw))) == 82


def test_fetch_week_converts_the_feed_offset_to_utc(week):
    assert find(week, "FOMC Statement", "USD")["t"] == "2026-12-09T19:00:00Z"          # 14:00 at -05:00
    assert find(week, "CPI m/m", "USD")["t"] == "2026-12-10T13:30:00Z"
    assert find(week, "Cash Rate", "AUD")["t"] == "2026-12-08T03:30:00Z"               # 22:30 at -05:00 rolls the day
    assert find(week, "Official Cash Rate", "NZD")["t"] == "2026-12-09T01:00:00Z"


@pytest.mark.parametrize("raw,expected", [
    ("2026-07-15T08:30:00-04:00", "2026-07-15T12:30:00Z"),       # US summer time
    ("2026-12-10T08:30:00-05:00", "2026-12-10T13:30:00Z"),
    ("2026-12-10T09:30:00+01:00", "2026-12-10T08:30:00Z"),
    ("2026-12-10T13:30:00+00:00", "2026-12-10T13:30:00Z"),
    ("2026-12-10T13:30:00Z", "2026-12-10T13:30:00Z"),
    ("2026-12-31T20:00:00-05:00", "2027-01-01T01:00:00Z"),       # year rollover
])
def test_fetch_week_offset_conversion(raw, expected):
    [e] = cal.fetch_week(fake_fetch([ff_item("CPI m/m", date=raw)]))
    assert e["t"] == expected


def test_fetch_week_maps_impact_names_to_numbers(week):
    assert find(week, "FOMC Statement", "USD")["impact"] == 3
    assert find(week, "BOE Gov Bailey Speaks", "GBP")["impact"] == 2                   # Medium
    assert find(week, "Unemployment Claims", "USD")["impact"] == 1                     # Low, kept by its kb match
    names = ("High", "Medium", "Low", "Holiday", "Non-Economic")
    feed = [ff_item("CPI m/m", impact=name, date=f"2026-12-10T08:3{i}:00-05:00") for i, name in enumerate(names)]
    assert [e["impact"] for e in cal.fetch_week(fake_fetch(feed))] == [3, 2, 1, 0, 0]  # unknown names count as 0


def test_fetch_week_drops_low_and_holiday_events_without_a_knowledge_match():
    feed = [ff_item("Gnomes Index", impact="High"), ff_item("Gnomes Index 2", impact="Medium"),
            ff_item("Gnomes Index 3", impact="Low"), ff_item("Italian Bank Holiday", cur="EUR", impact="Holiday")]
    assert [e["title"] for e in cal.fetch_week(fake_fetch(feed))] == ["Gnomes Index", "Gnomes Index 2"]


def test_fetch_week_is_sorted_by_utc_time_and_stable_on_ties():
    feed = [ff_item("B second", date="2026-12-10T09:00:00-05:00"), ff_item("A tie 1", date="2026-12-10T08:30:00-05:00"),
            ff_item("A tie 2", date="2026-12-10T08:30:00-05:00", cur="EUR"),
            ff_item("Z early", date="2026-12-09T23:00:00+00:00")]
    assert [e["title"] for e in cal.fetch_week(fake_fetch(feed))] == ["Z early", "A tie 1", "A tie 2", "B second"]


def test_fetch_week_fixture_is_sorted_by_time(week):
    assert [e["t"] for e in week] == sorted(e["t"] for e in week)


def test_fetch_week_blank_forecast_and_previous_become_none():
    feed = [ff_item("CPI m/m", forecast="", previous="  "), ff_item("CPI y/y", forecast="0.3%", previous="3.85|3.4")]
    first, second = cal.fetch_week(fake_fetch(feed))
    assert (first["forecast"], first["previous"]) == (None, None)
    assert (second["forecast"], second["previous"]) == ("0.3%", "3.85|3.4")


# --- knowledge mapping through fetch_week (the fixture week has no NFP, so those titles are crafted)

def test_fetch_week_explains_events_from_the_knowledge_base(week):
    entries = {e["key"]: e for e in cal.load_events()}
    fomc = find(week, "FOMC Statement", "USD")
    assert fomc["kb"] == "fomc_statement"
    for field in ("name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro"):
        assert fomc[field] == entries["fomc_statement"][field] and fomc[field]
    assert find(week, "Federal Funds Rate", "USD")["kb"] == "fed_rate"
    assert find(week, "CPI m/m", "USD")["kb"] == "us_cpi"
    assert find(week, "Core CPI y/y", "USD")["kb"] == "us_core_cpi"
    assert find(week, "CPI y/y", "CNY")["kb"] == "cn_cpi"                            # a non-US CPI, Low impact, kept


def test_fetch_week_gives_the_saved_week_the_right_explanations(week):
    kb = {(e["title"], e["cur"]): e["kb"] for e in week}
    assert kb[("German Final CPI m/m", "EUR")] == "cpi_other"         # not the German flash entry
    assert kb[("French Final CPI m/m", "EUR")] == "cpi_other"         # not the euro-area entry
    assert {e["kb"] for e in week if e["title"] == "ADP Weekly Employment Change"} == {"us_adp_weekly"}
    assert ("Final GDP Price Index y/y", "JPY") not in kb             # the deflator is not growth: Low, unexplained
    assert kb[("30-y Bond Auction", "JPY")] == "jp_bond_auction"
    assert kb[("30-y Bond Auction", "USD")] == "us_bond_auction"
    assert kb[("Building Permits m/m", "CAD")] == "ca_building_permits"   # the US housing entry stays US-only
    assert kb[("ECB President-Designate Hernandez de Cos Speaks", "EUR")] == "ecb_president_designate"
    assert kb[("ECB President Lagarde Speaks", "EUR")] == "ecb_press"   # one ECB president in the week, not two


def test_fetch_week_maps_crafted_nfp_and_non_us_cpi_titles():
    feed = [ff_item("Non-Farm Employment Change", date="2026-12-04T08:30:00-05:00"),
            ff_item("ADP Non-Farm Employment Change", date="2026-12-02T08:15:00-05:00", impact="Medium"),
            ff_item("CPI y/y", cur="CAD"), ff_item("CPI m/m", cur="CAD"), ff_item("CPI y/y", cur="GBP"),
            ff_item("CPI Flash Estimate y/y", cur="EUR")]
    by_key = {(e["title"], e["cur"]): e["kb"] for e in cal.fetch_week(fake_fetch(feed))}
    assert by_key[("Non-Farm Employment Change", "USD")] == "us_nfp"
    assert by_key[("ADP Non-Farm Employment Change", "USD")] == "us_adp"
    assert by_key[("CPI y/y", "CAD")] == "cpi_other"                                  # never the US entry
    assert by_key[("CPI m/m", "CAD")] == "cpi_other"
    assert by_key[("CPI y/y", "GBP")] == "uk_cpi"
    assert by_key[("CPI Flash Estimate y/y", "EUR")] == "eu_cpi"


def test_fetch_week_unmatched_important_event_has_empty_knowledge_fields():
    [e] = cal.fetch_week(fake_fetch([ff_item("Gnomes Index", impact="High", forecast="1.5")]))
    assert all(e[f] is None for f in KB_FIELDS)
    assert e["impact"] == 3 and e["forecast"] == "1.5"


# --- ids

def spec_id(title, date):
    return "ff-" + hashlib.sha1((title + date).encode("utf-8")).hexdigest()[:10]


def test_fetch_week_id_follows_the_sha1_of_title_and_feed_date():
    [cpi] = cal.fetch_week(fake_fetch([ff_item("CPI m/m", date="2026-12-10T08:30:00-05:00")]))
    assert cpi["id"] == "ff-5a0c089c62" == spec_id("CPI m/m", "2026-12-10T08:30:00-05:00")
    [fomc] = cal.fetch_week(fake_fetch([ff_item("FOMC Statement", date="2026-12-09T14:00:00-05:00")]))
    assert fomc["id"] == "ff-8f1bbb22b9"


def test_fetch_week_ids_are_stable_across_calls_and_feed_order(ff_raw, week):
    again = cal.fetch_week(fake_fetch(list(reversed(ff_raw))))
    assert {e["id"]: (e["title"], e["cur"]) for e in again} == {e["id"]: (e["title"], e["cur"]) for e in week}
    assert [e["id"] for e in cal.fetch_week(fake_fetch(ff_raw))] == [e["id"] for e in week]


def test_fetch_week_ids_are_unique_when_two_currencies_share_title_and_time(ff_raw, week):
    # CAD and USD "Trade Balance" are both published at 08:30 -05:00 on 2026-12-08: the plain id would collide
    twin = [r for r in ff_raw if r["title"] == "Trade Balance" and r["date"] == "2026-12-08T08:30:00-05:00"]
    assert sorted(r["country"] for r in twin) == ["CAD", "USD"]
    assert len({e["id"] for e in week}) == len(week)
    cad, usd = find(week, "Trade Balance", "CAD"), find(week, "Trade Balance", "USD")
    assert cad["id"] != usd["id"]
    # every event that does not collide keeps the plain "ff-" + sha1(title + date)[:10] id
    plain = {spec_id(r["title"], r["date"]) for r in ff_raw}
    qualified = [e for e in week if e["id"] not in plain]
    assert {(e["title"], e["cur"]) for e in qualified} == {("Trade Balance", "CAD"), ("Trade Balance", "USD")}
    assert find(week, "Trade Balance", "CNY")["id"] in plain                          # other rows keep the plain id


def test_fetch_week_lists_a_record_that_the_feed_repeats_only_once():
    cpi = ff_item("CPI m/m")
    out = cal.fetch_week(fake_fetch([cpi, dict(cpi), ff_item("CPI m/m", date="2026-12-11T08:30:00-05:00")]))
    assert [e["t"] for e in out] == ["2026-12-10T13:30:00Z", "2026-12-11T13:30:00Z"]
    assert len({e["id"] for e in out}) == 2


def test_fetch_week_an_id_does_not_change_when_its_twin_record_is_filtered_out():
    # USD and CAD "Gnomes Index" share title and time, so both ids carry the currency. The USD id must not flip
    # back to the plain one when the CAD record stops passing the keep filter (here it drops to Low impact).
    usd = ff_item("Gnomes Index", cur="USD", impact="High")
    kept = cal.fetch_week(fake_fetch([usd, ff_item("Gnomes Index", cur="CAD", impact="Medium")]))
    dropped = cal.fetch_week(fake_fetch([usd, ff_item("Gnomes Index", cur="CAD", impact="Low")]))
    assert [e["cur"] for e in kept] == ["USD", "CAD"]
    assert [e["cur"] for e in dropped] == ["USD"]
    assert kept[0]["id"] == dropped[0]["id"] != spec_id("Gnomes Index", usd["date"])
    assert kept[1]["id"] != kept[0]["id"]


def test_fetch_week_an_id_does_not_change_when_its_twin_gains_a_knowledge_entry(monkeypatch):
    # same twin pair, but the CAD record is dropped only because the knowledge base has no entry for it (yet)
    usd, cad = ff_item("Gnomes Index", cur="USD", impact="High"), ff_item("Gnomes Index", cur="CAD", impact="Low")
    before = cal.fetch_week(fake_fetch([usd, cad]))
    entry = {"key": "gnomes", "currency": "CAD", "match": [r"\bgnomes\b"], "importance": 1,
             **{f: "x" for f in ("name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro")}}
    original = cal.load_events
    monkeypatch.setattr(cal, "load_events", lambda: [*original(), entry])
    after = cal.fetch_week(fake_fetch([usd, cad]))
    assert [e["cur"] for e in before] == ["USD"] and [e["cur"] for e in after] == ["USD", "CAD"]
    assert after[0]["id"] == before[0]["id"]


def test_fetch_week_a_record_the_feed_repeats_keeps_its_plain_id():
    cpi = ff_item("CPI m/m")
    [once] = cal.fetch_week(fake_fetch([cpi]))
    [twice] = cal.fetch_week(fake_fetch([cpi, dict(cpi)]))
    assert once["id"] == twice["id"] == spec_id("CPI m/m", cpi["date"])


def test_fetch_week_keeps_the_events_when_the_knowledge_lookup_fails(monkeypatch, caplog):
    def broken(events, title, currency):
        raise RuntimeError("bad pattern")

    monkeypatch.setattr(cal, "match_event", broken)
    feed = [ff_item("CPI m/m", impact="High"), ff_item("Unemployment Claims", impact="Low")]
    with caplog.at_level("WARNING", logger=cal.log.name):
        out = cal.fetch_week(fake_fetch(feed))
    assert [e["title"] for e in out] == ["CPI m/m"]                    # important events survive, unexplained
    assert all(out[0][f] is None for f in KB_FIELDS)
    assert any("bad pattern" in r.getMessage() for r in caplog.records)


# --- a failing source never raises

def test_fetch_week_returns_empty_and_logs_when_the_fetch_fails(caplog):
    with caplog.at_level("WARNING", logger=cal.log.name):
        assert cal.fetch_week(fake_fetch(requests.ConnectionError("boom"))) == []
    assert any("boom" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("payload", [None, {"error": "rate limited"}, "<html>blocked</html>", 42])
def test_fetch_week_returns_empty_on_an_unexpected_payload(payload, caplog):
    with caplog.at_level("WARNING", logger=cal.log.name):
        assert cal.fetch_week(fake_fetch(payload)) == []
    assert caplog.records


def test_fetch_week_skips_malformed_records_and_keeps_the_rest(caplog):
    good = ff_item("CPI m/m")
    feed = [None, "text", {"title": "No date", "country": "USD", "impact": "High"},
            ff_item("Naive time", date="2026-12-10T08:30:00"), ff_item("Bad time", date="soon"),
            {"date": "2026-12-10T08:30:00-05:00", "country": "USD", "impact": "High"},       # no title
            good]
    with caplog.at_level("WARNING", logger=cal.log.name):
        out = cal.fetch_week(fake_fetch(feed))
    assert [e["title"] for e in out] == ["CPI m/m"]
    assert any(r.levelname == "WARNING" for r in caplog.records)


# --------------------------------------------------------------------------- nasdaq_earnings

NASDAQ_DAY = date(2026, 12, 8)
ROW_KEYS = {"symbol", "name", "date", "time", "eps_fc"}


def nasdaq_payload(*rows):
    """The envelope the Nasdaq API answers with, around the given rows."""
    return {"data": {"asOf": "Tue, Dec 8, 2026", "headers": {}, "rows": list(rows)}, "message": None,
            "status": {"rCode": 200, "bCodeMessage": None, "developerMessage": None}}


def nasdaq_row(symbol="XYZ", name="Xyz Corp", time="time-after-hours", eps="$1.85"):
    return {"lastYearRptDt": "12/09/2025", "lastYearEPS": "$1.00", "time": time, "symbol": symbol,
            "fiscalQuarterEnding": "Oct/2026", "name": name, "marketCap": "$1,000,000", "epsForecast": eps,
            "noOfEsts": "3"}


@pytest.fixture(scope="module")
def nasdaq_raw():
    return load_fixture("nasdaq_earnings.json")


@pytest.fixture(scope="module")
def day_rows(nasdaq_raw):
    return cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(nasdaq_raw))


def test_nasdaq_earnings_requests_the_dated_url_with_the_headers_the_api_needs(nasdaq_raw):
    fetch = fake_fetch(nasdaq_raw)
    cal.nasdaq_earnings(NASDAQ_DAY, fetch)
    [(url, headers)] = fetch.calls
    assert url == "https://api.nasdaq.com/api/calendar/earnings?date=2026-12-08"
    assert headers["Accept"] == "application/json"
    assert headers["Origin"] == "https://www.nasdaq.com"
    assert headers["Referer"] == "https://www.nasdaq.com/"
    assert headers["User-Agent"].startswith("Mozilla/5.0")


def test_nasdaq_earnings_accepts_a_datetime_for_the_day(nasdaq_raw):
    fetch = fake_fetch(nasdaq_raw)
    cal.nasdaq_earnings(datetime(2026, 12, 8, 14, 30), fetch)
    assert fetch.calls[0][0].endswith("?date=2026-12-08")


def test_nasdaq_earnings_parses_the_saved_response(day_rows, nasdaq_raw):
    assert len(day_rows) == len(nasdaq_raw["data"]["rows"]) == 15
    assert [r["symbol"] for r in day_rows] == [r["symbol"] for r in nasdaq_raw["data"]["rows"]]    # API order kept
    for r in day_rows:
        assert set(r) == ROW_KEYS
        assert r["date"] == "2026-12-08"
        assert r["time"] in ("amc", "bmo", "")
        assert r["eps_fc"] is None or isinstance(r["eps_fc"], float)
    by = {r["symbol"]: r for r in day_rows}
    assert by["SNPS"] == {"symbol": "SNPS", "name": "Synopsys, Inc.", "date": "2026-12-08", "time": "amc",
                          "eps_fc": 3.09}
    assert (by["AZO"]["time"], by["AZO"]["eps_fc"]) == ("bmo", 36.06)
    assert (by["GME"]["time"], by["GME"]["eps_fc"]) == ("", 0.2)
    assert (by["NAVN"]["time"], by["NAVN"]["eps_fc"]) == ("amc", -0.01)                      # "($0.01)" is negative
    assert by["BRZE"]["eps_fc"] == -0.22 and by["ZENA"]["eps_fc"] == -0.18
    assert by["WOOF"]["eps_fc"] == 0.0                                                      # "$0" is zero, not missing
    assert by["BHP"]["eps_fc"] is None and by["BRC"]["eps_fc"] is None and by["ARQQ"]["eps_fc"] is None
    counts = {t: sum(1 for r in day_rows if r["time"] == t) for t in ("amc", "bmo", "")}
    assert counts == {"amc": 6, "bmo": 4, "": 5}


@pytest.mark.parametrize("raw,expected", [
    ("time-after-hours", "amc"), ("time-pre-market", "bmo"), ("time-not-supplied", ""),
    ("", ""), (None, ""), ("something-new", ""),
])
def test_nasdaq_earnings_time_codes(raw, expected):
    [row] = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(nasdaq_payload(nasdaq_row(time=raw))))
    assert row["time"] == expected


@pytest.mark.parametrize("raw,expected", [
    ("$1.85", 1.85), ("($0.12)", -0.12), ("$0", 0.0), ("$0.00", 0.0), ("$36.06", 36.06),
    ("-$0.12", -0.12), ("$(0.12)", -0.12), ("$1,234.50", 1234.5), ("  $2.50 ", 2.5),
    ("", None), (None, None), ("N/A", None), ("n/a", None), ("--", None), ("$", None), ("abc", None),
    ("$1.2.3", None), (1.85, 1.85),
    # a minus is a leading sign or parentheses, nothing else
    ("-0.12", -0.12), ("-.5", -0.5), ("- $0.12", -0.12), ("(0.12)", -0.12), ("( $0.12 )", -0.12), (".5", 0.5),
    ("1-2", None), ("12-", None), ("$1-2", None), ("1.5-", None), ("--1", None), ("-", None), ("-$", None),
    ("$-0.12", None), ("(-0.12)", None), ("-(0.12)", None), ("($0.12", None), ("$0.12)", None), ("(($0.12))", None),
    ("()", None), ("1,2", None), ("1,23.4", None), (",5", None), ("1e3", None), ("nan", None), ("inf", None),
    ("+1.5", None), ("1 2", None),
    (chr(0x663), None), (chr(0x663) + "." + chr(0x661), None),          # Arabic-Indic digits are not amounts
])
def test_nasdaq_earnings_eps_forecast_parsing(raw, expected):
    [row] = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(nasdaq_payload(nasdaq_row(eps=raw))))
    assert row["eps_fc"] == expected
    assert (row["eps_fc"] is None) == (expected is None)


@pytest.mark.parametrize("raw", ["($0.00)", "-$0", "-0.0"])
def test_nasdaq_earnings_a_negative_zero_forecast_is_plain_zero(raw):
    [row] = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(nasdaq_payload(nasdaq_row(eps=raw))))
    assert str(row["eps_fc"]) == "0.0"


@pytest.mark.parametrize("raw", [pytest.param(float("nan"), id="nan"), pytest.param(float("inf"), id="inf"),
                                 pytest.param(10 ** 400, id="huge-int"), pytest.param(True, id="bool"),
                                 pytest.param([1.85], id="list"), pytest.param({"v": 1}, id="dict")])
def test_nasdaq_earnings_a_forecast_that_is_not_a_finite_number_is_missing(raw):
    [row] = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(nasdaq_payload(nasdaq_row(eps=raw))))
    assert row["eps_fc"] is None


def test_nasdaq_earnings_trims_names_and_skips_rows_without_a_symbol():
    payload = nasdaq_payload(nasdaq_row("KFY", "Korn Ferry "), nasdaq_row(symbol=""), nasdaq_row(symbol=None),
                             None, "junk", nasdaq_row("NONAME", None))
    rows = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(payload))
    assert [(r["symbol"], r["name"]) for r in rows] == [("KFY", "Korn Ferry"), ("NONAME", "")]


def test_nasdaq_earnings_a_bad_row_costs_only_that_row(caplog):
    payload = nasdaq_payload(
        nasdaq_row("GOOD"),
        nasdaq_row("LISTTIME", time=["time-pre-market"]),             # not text: the time is simply unknown
        nasdaq_row("DICTTIME", time={"v": "time-pre-market"}),
        nasdaq_row("DICTEPS", eps={"value": 1}),                      # not text: no forecast
        nasdaq_row("LISTNAME", name=["A", "B"]),                      # not text: no name
        nasdaq_row(symbol=["XYZ"]), nasdaq_row(symbol=None), nasdaq_row(symbol=""), nasdaq_row(symbol=42),
        42, "junk", None, ["list"],                                   # rows that are not objects
        nasdaq_row("LAST", time="time-pre-market", eps="($0.12)"))
    with caplog.at_level("WARNING", logger=cal.log.name):
        rows = cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(payload))
    assert [r["symbol"] for r in rows] == ["GOOD", "LISTTIME", "DICTTIME", "DICTEPS", "LISTNAME", "LAST"]
    by = {r["symbol"]: r for r in rows}
    assert by["LISTTIME"]["time"] == "" and by["DICTTIME"]["time"] == ""
    assert by["DICTEPS"]["eps_fc"] is None and by["LISTNAME"]["name"] == ""
    assert (by["LAST"]["time"], by["LAST"]["eps_fc"]) == ("bmo", -0.12)
    skipped = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(skipped) == 8                                          # one log line for each row that was dropped
    assert all("2026-12-08" in message for message in skipped)


@pytest.mark.parametrize("payload", [
    {"data": {"asOf": "Sat, Dec 5, 2026", "headers": None, "rows": None}, "message": None,
     "status": {"rCode": 200, "bCodeMessage": None, "developerMessage": None}},        # the real weekend answer
    {"data": {"rows": []}}, {"data": None}, {"data": {}}, {}, None, [], "text",
])
def test_nasdaq_earnings_returns_an_empty_list_when_there_are_no_rows(payload):
    assert cal.nasdaq_earnings(date(2026, 12, 5), fake_fetch(payload)) == []


def test_nasdaq_earnings_lets_a_transport_error_reach_the_caller():
    # earnings_window logs and skips the day; a direct caller can tell "no reports" from "no answer"
    with pytest.raises(requests.ConnectionError):
        cal.nasdaq_earnings(NASDAQ_DAY, fake_fetch(requests.ConnectionError("boom")))


# --------------------------------------------------------------------------- earnings_window

def per_day_fetch(by_day=None, fail=()):
    """A fake Nasdaq fetch: each requested date is answered from `by_day` ({iso: [row, ...]}), the dates in
    `fail` raise, and weekends get the API's null rows. `requested` records the dates asked for, in order."""
    by_day = by_day or {}
    requested: list[str] = []

    def fetch(url, headers=None):
        iso = url.rsplit("date=", 1)[1]
        requested.append(iso)
        if iso in fail:
            raise requests.ConnectionError(f"no answer for {iso}")
        if iso not in by_day:
            return {"data": {"asOf": "x", "headers": None, "rows": None}, "message": None, "status": {"rCode": 200}}
        return nasdaq_payload(*by_day[iso])

    fetch.requested = requested
    return fetch


WED = date(2026, 12, 9)          # a Wednesday; 2026-12-12 and -13 are the weekend


def test_earnings_window_walks_the_next_days_and_skips_weekends():
    fetch = per_day_fetch()
    assert cal.earnings_window(days=7, fetch=fetch, today=WED) == []
    # today plus the 6 days after it, weekdays only: Wed Dec 9 ... Tue Dec 15
    assert fetch.requested == ["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]


def test_earnings_window_defaults_to_fourteen_calendar_days():
    fetch = per_day_fetch()
    cal.earnings_window(fetch=fetch, today=date(2026, 12, 7))                  # a Monday
    assert fetch.requested == [f"2026-12-{d:02d}" for d in (7, 8, 9, 10, 11, 14, 15, 16, 17, 18)]
    assert all(date.fromisoformat(d).weekday() < 5 for d in fetch.requested)


def test_earnings_window_starting_on_a_weekend_begins_on_monday():
    fetch = per_day_fetch()
    cal.earnings_window(days=3, fetch=fetch, today=date(2026, 12, 12))        # Sat, Sun, Mon
    assert fetch.requested == ["2026-12-14"]


@pytest.mark.parametrize("days", [0, -3])
def test_earnings_window_with_no_days_asks_for_nothing(days):
    fetch = per_day_fetch()
    assert cal.earnings_window(days=days, fetch=fetch, today=WED) == []
    assert fetch.requested == []


def test_earnings_window_dedupes_by_symbol_keeping_the_earliest_date_and_sorts():
    by_day = {
        "2026-12-09": [nasdaq_row("BBB", eps="$2.00", time="time-pre-market"), nasdaq_row("AAA", eps="$1.00")],
        "2026-12-10": [nasdaq_row("AAA", eps="$9.99"), nasdaq_row("CCC", time="time-not-supplied"),
                       nasdaq_row("BBB", eps="$9.99")],
        "2026-12-11": [nasdaq_row("DDD"), nasdaq_row("CCC", eps="$9.99")],
        "2026-12-14": [nasdaq_row("AAA")],
    }
    out = cal.earnings_window(days=7, fetch=per_day_fetch(by_day), today=WED)
    assert [(r["date"], r["symbol"]) for r in out] == [
        ("2026-12-09", "AAA"), ("2026-12-09", "BBB"), ("2026-12-10", "CCC"), ("2026-12-11", "DDD")]
    first = {r["symbol"]: r for r in out}
    assert first["AAA"]["eps_fc"] == 1.0 and first["BBB"]["eps_fc"] == 2.0     # the earliest row wins, not the last
    assert (first["BBB"]["time"], first["CCC"]["time"], first["AAA"]["time"]) == ("bmo", "", "amc")
    assert all(set(r) == ROW_KEYS for r in out)


def test_earnings_window_keeps_the_first_row_of_a_symbol_listed_twice_on_one_day():
    day = {"2026-12-09": [nasdaq_row("AAA", name="First", eps="$1.00"), nasdaq_row("AAA", name="Second", eps="$2.00")]}
    [row] = cal.earnings_window(days=1, fetch=per_day_fetch(day), today=WED)
    assert (row["name"], row["eps_fc"]) == ("First", 1.0)


def test_earnings_window_logs_and_skips_a_failing_day(caplog):
    by_day = {"2026-12-09": [nasdaq_row("AAA")], "2026-12-10": [nasdaq_row("BBB")], "2026-12-11": [nasdaq_row("CCC")]}
    fetch = per_day_fetch(by_day, fail={"2026-12-10"})
    with caplog.at_level("WARNING", logger=cal.log.name):
        out = cal.earnings_window(days=3, fetch=fetch, today=WED)
    assert [r["symbol"] for r in out] == ["AAA", "CCC"]                       # the walk went on after the failure
    assert fetch.requested == ["2026-12-09", "2026-12-10", "2026-12-11"]
    assert any("2026-12-10" in r.getMessage() for r in caplog.records if r.levelname == "WARNING")


def test_earnings_window_never_raises_when_every_day_fails(caplog):
    days = {f"2026-12-{d:02d}" for d in (9, 10, 11, 14)}
    fetch = per_day_fetch(fail=days)
    with caplog.at_level("WARNING", logger=cal.log.name):
        assert cal.earnings_window(days=6, fetch=fetch, today=WED) == []
    assert fetch.requested == ["2026-12-09", "2026-12-10"]                  # it gives up after two failures in a row
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 3     # two failed days, then giving up


def test_earnings_window_stops_after_two_failures_in_a_row_and_returns_what_it_has(caplog):
    # a stalled Nasdaq must not keep the radar waiting through every remaining day (about 15 s per request)
    ok = {"2026-12-07": [nasdaq_row("AAA")]}
    fetch = per_day_fetch(ok, fail={f"2026-12-{d:02d}" for d in range(8, 22)})
    with caplog.at_level("WARNING", logger=cal.log.name):
        out = cal.earnings_window(fetch=fetch, today=date(2026, 12, 7))               # 14 days = ten weekdays
    assert fetch.requested == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert [r["symbol"] for r in out] == ["AAA"]
    assert any("in a row" in r.getMessage() for r in caplog.records if r.levelname == "WARNING")


def test_earnings_window_failures_that_are_not_in_a_row_do_not_stop_the_walk():
    ok = {"2026-12-07": [nasdaq_row("AAA")], "2026-12-09": [nasdaq_row("BBB")], "2026-12-11": [nasdaq_row("CCC")]}
    fetch = per_day_fetch(ok, fail={"2026-12-08", "2026-12-10"})
    out = cal.earnings_window(days=5, fetch=fetch, today=date(2026, 12, 7))
    assert fetch.requested == ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    assert [r["symbol"] for r in out] == ["AAA", "BBB", "CCC"]


def test_earnings_window_counts_failures_across_a_weekend():
    # Friday and the next Monday are consecutive requests: the weekend in between asks for nothing
    fetch = per_day_fetch({"2026-12-10": [nasdaq_row("AAA")]},
                          fail={"2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16"})
    out = cal.earnings_window(days=7, fetch=fetch, today=date(2026, 12, 10))
    assert fetch.requested == ["2026-12-10", "2026-12-11", "2026-12-14"]
    assert [r["symbol"] for r in out] == ["AAA"]


def test_earnings_window_a_bad_row_is_not_a_failed_day():
    bad = nasdaq_row("BAD", time=["time-pre-market"])                       # one malformed row on every day
    by_day = {f"2026-12-{d:02d}": [bad, nasdaq_row(f"OK{d}")] for d in (9, 10, 11)}
    fetch = per_day_fetch(by_day)
    out = cal.earnings_window(days=3, fetch=fetch, today=WED)
    assert fetch.requested == ["2026-12-09", "2026-12-10", "2026-12-11"]
    assert [(r["date"], r["symbol"]) for r in out] == [
        ("2026-12-09", "BAD"), ("2026-12-09", "OK9"), ("2026-12-10", "OK10"), ("2026-12-11", "OK11")]


def test_earnings_window_today_defaults_to_the_current_date(monkeypatch):
    class Frozen(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 11)                                          # a Friday

    monkeypatch.setattr(cal, "date", Frozen)
    fetch = per_day_fetch()
    cal.earnings_window(days=4, fetch=fetch)
    assert fetch.requested == ["2026-12-11", "2026-12-14"]


def test_earnings_window_accepts_a_datetime_as_today():
    fetch = per_day_fetch()
    cal.earnings_window(days=1, fetch=fetch, today=datetime(2026, 12, 9, 23, 59))
    assert fetch.requested == ["2026-12-09"]


def test_earnings_window_on_the_saved_day_lists_every_symbol_once(nasdaq_raw):
    answer = {iso: nasdaq_raw["data"]["rows"] for iso in ("2026-12-07", "2026-12-08", "2026-12-09")}
    out = cal.earnings_window(days=3, fetch=per_day_fetch(answer), today=date(2026, 12, 7))
    assert len(out) == 15 and {r["date"] for r in out} == {"2026-12-07"}       # every symbol keeps its first day
    assert [r["symbol"] for r in out] == sorted(r["symbol"] for r in out)


# --------------------------------------------------------------------------- yf_next_earnings

TODAY = date(2026, 12, 9)


def patch_yfinance(monkeypatch, calendar=None, fail_at=None):
    """Replace the yfinance module the calendar uses with a fake Ticker; returns the symbols it was asked for."""
    asked: list[str] = []

    class FakeTicker:
        def __init__(self, symbol):
            if fail_at == "init":
                raise RuntimeError("no network")
            asked.append(symbol)

        @property
        def calendar(self):
            if fail_at == "calendar":
                raise KeyError("quoteSummary")
            return calendar

    monkeypatch.setattr(cal, "yf", types.SimpleNamespace(Ticker=FakeTicker))
    return asked


def next_earnings(monkeypatch, calendar, today=TODAY):
    patch_yfinance(monkeypatch, calendar)
    return cal.yf_next_earnings("SAP.DE", today=today)


def test_yf_next_earnings_takes_the_first_date_from_today_on(monkeypatch):
    asked = patch_yfinance(monkeypatch, {"Earnings Date": [date(2026, 12, 1), date(2026, 12, 20), date(2027, 1, 28)],
                                         "Earnings Average": 1.9})
    assert cal.yf_next_earnings("SAP.DE", today=TODAY) == date(2026, 12, 20)
    assert asked == ["SAP.DE"]


def test_yf_next_earnings_counts_today_itself(monkeypatch):
    assert next_earnings(monkeypatch, {"Earnings Date": [TODAY, date(2027, 1, 28)]}) == TODAY


def test_yf_next_earnings_returns_a_plain_date_even_for_timestamps_and_strings(monkeypatch):
    for value in (pd.Timestamp("2026-12-20 00:00"), datetime(2026, 12, 20, 21, 30), "2026-12-20", date(2026, 12, 20)):
        result = next_earnings(monkeypatch, {"Earnings Date": [value]})
        assert result == date(2026, 12, 20) and type(result) is date, value


def test_yf_next_earnings_is_none_when_every_date_has_passed(monkeypatch):
    assert next_earnings(monkeypatch, {"Earnings Date": [date(2026, 11, 1), date(2026, 12, 8)]}) is None


def test_yf_next_earnings_picks_the_earliest_upcoming_date_of_an_unordered_list(monkeypatch):
    assert next_earnings(monkeypatch, {"Earnings Date": [date(2027, 1, 28), date(2026, 12, 20)]}) == date(2026, 12, 20)


def test_yf_next_earnings_skips_unreadable_entries(monkeypatch):
    dates = [None, pd.NaT, "not a date", date(2026, 12, 20)]
    assert next_earnings(monkeypatch, {"Earnings Date": dates}) == date(2026, 12, 20)


@pytest.mark.parametrize("calendar", [
    {}, {"Earnings Date": []}, {"Earnings Date": None}, {"Dividend Date": date(2026, 12, 20)},      # no earnings key
    None, [], "n/a", 42, pd.DataFrame(),
])
def test_yf_next_earnings_is_none_without_an_earnings_date(monkeypatch, calendar):
    assert next_earnings(monkeypatch, calendar) is None


def test_yf_next_earnings_accepts_a_single_date_instead_of_a_list(monkeypatch):
    assert next_earnings(monkeypatch, {"Earnings Date": date(2026, 12, 20)}) == date(2026, 12, 20)


def test_yf_next_earnings_reads_the_old_dataframe_shape(monkeypatch):
    # old yfinance: labels in the index, one column per date
    old = pd.DataFrame({0: [pd.Timestamp("2026-12-01"), 1.9], 1: [pd.Timestamp("2026-12-20"), 2.1]},
                       index=["Earnings Date", "Earnings Average"])
    assert next_earnings(monkeypatch, old) == date(2026, 12, 20)
    # transposed: labels as columns, one row per date
    flipped = pd.DataFrame({"Earnings Date": [pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-20")],
                            "Earnings Average": [1.9, 2.1]})
    assert next_earnings(monkeypatch, flipped) == date(2026, 12, 20)


@pytest.mark.parametrize("fail_at", ["init", "calendar"])
def test_yf_next_earnings_is_none_when_yfinance_raises(monkeypatch, caplog, fail_at):
    patch_yfinance(monkeypatch, {"Earnings Date": [date(2027, 1, 28)]}, fail_at=fail_at)
    with caplog.at_level("WARNING", logger=cal.log.name):
        assert cal.yf_next_earnings("SAP.DE", today=TODAY) is None
    assert any("SAP.DE" in r.getMessage() for r in caplog.records)


def test_yf_next_earnings_is_none_when_yfinance_is_missing(monkeypatch):
    monkeypatch.setattr(cal, "yf", None)
    assert cal.yf_next_earnings("SAP.DE", today=TODAY) is None


def test_yf_next_earnings_defaults_to_the_current_date(monkeypatch):
    now = date.today()
    patch_yfinance(monkeypatch, {"Earnings Date": [now - timedelta(days=3), now + timedelta(days=5)]})
    assert cal.yf_next_earnings("SAP.DE") == now + timedelta(days=5)


# --------------------------------------------------------------------------- measure_reaction

EVENT = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)          # the FOMC statement, 14:00 New York


def stamp(hhmm: str, day: int = 9) -> pd.Timestamp:
    hour, minute = hhmm.split(":")
    return pd.Timestamp(2026, 12, day, int(hour), int(minute), tz="UTC")


def bars(closes: dict, day: int = 9) -> pd.DataFrame:
    """15m bars labelled by their START ("HH:MM" UTC); open = high = low = close."""
    values = list(closes.values())
    index = pd.DatetimeIndex([stamp(hhmm, day) for hhmm in closes])
    return pd.DataFrame({"open": values, "high": values, "low": values, "close": values, "volume": 1000.0}, index=index)


# the bar that ENDS at 19:00 (start 18:45) closes at 200; the bar that ends one hour later (start 19:45) at 202
CLOSES = {"18:30": 150.0, "18:45": 200.0, "19:00": 199.0, "19:15": 198.0, "19:30": 197.0, "19:45": 202.0,
          "20:00": 300.0, "20:15": 301.0, "20:30": 302.0, "20:45": 210.0, "21:00": 400.0}


def test_measure_reaction_exact_percentages_over_sixty_minutes():
    intraday = {"^GSPC": bars(CLOSES), "EURUSD=X": bars({"18:45": 50.0, "19:45": 49.5}),
                "BTC-USD": bars({"18:45": 1000.0, "19:45": 1002.5})}
    out = cal.measure_reaction(EVENT, intraday)
    assert out == {"^GSPC": 1.0, "EURUSD=X": -1.0, "BTC-USD": 0.25, "window_min": 60}
    assert list(out) == ["^GSPC", "EURUSD=X", "BTC-USD", "window_min"]            # symbols in order, window last


@pytest.mark.parametrize("window_min,expected", [(15, -0.5), (30, -1.0), (60, 1.0), (120, 5.0)])
def test_measure_reaction_uses_the_bar_that_ends_window_minutes_after_the_event(window_min, expected):
    # window 15 -> bar 19:00 (199), 30 -> 19:15 (198), 60 -> 19:45 (202), 120 -> 20:45 (210); before is always 200
    assert cal.measure_reaction(EVENT, {"X": bars(CLOSES)}, window_min=window_min) == {"X": expected,
                                                                                       "window_min": window_min}


def test_measure_reaction_rounds_to_two_decimals():
    out = cal.measure_reaction(EVENT, {"A": bars({"18:45": 3.0, "19:45": 3.0106}),
                                       "B": bars({"18:45": 3.0, "19:45": 2.9894}),
                                       "C": bars({"18:45": 7.0, "19:45": 7.0071})})
    assert (out["A"], out["B"], out["C"]) == (0.35, -0.35, 0.1)


def test_measure_reaction_before_is_the_bar_that_ends_exactly_at_the_event():
    # the bar starting at 18:45 ends at 19:00 and counts; the one starting at 19:00 is already after the event
    out = cal.measure_reaction(EVENT, {"X": bars({"18:45": 100.0, "19:00": 90.0, "19:45": 110.0})})
    assert out["X"] == 10.0


ADP_EVENT = datetime(2026, 12, 8, 13, 16, tzinfo=timezone.utc)      # ADP weekly: published between two bars
ADP_BARS = {"12:45": 99.0, "13:00": 100.0, "13:15": 80.0, "13:30": 81.0, "13:45": 82.0, "14:00": 105.0, "14:15": 70.0}


def test_measure_reaction_for_an_event_between_two_bars():
    # bar 13:00 (ends 13:15) is "before"; bar 13:15 straddles the event. The window ends at 14:16, and the bar that
    # ends inside (14:01, 14:16] is the one starting at 14:00
    assert cal.measure_reaction(ADP_EVENT, {"X": bars(ADP_BARS, day=8)}) == {"X": 5.0, "window_min": 60}


def test_measure_reaction_for_an_event_between_two_bars_needs_both_of_its_bars():
    without_after = {k: v for k, v in ADP_BARS.items() if k != "14:00"}      # 13:45 ends 14:00: too early for 14:16
    assert cal.measure_reaction(ADP_EVENT, {"X": bars(without_after, day=8)}) == {"window_min": 60}
    without_before = {k: v for k, v in ADP_BARS.items() if k != "13:00"}     # 12:45 ends 13:00: stale for 13:16
    assert cal.measure_reaction(ADP_EVENT, {"X": bars(without_before, day=8)}) == {"window_min": 60}


def test_measure_reaction_omits_a_symbol_whose_after_bar_is_missing():
    # no bar starts at 19:45. The earlier 19:15 bar would be a 30-minute move under the 60-minute label, so there
    # is no reaction; the same frame is fine for the window its last bar really closes (30 minutes)
    frame = bars({"18:45": 200.0, "19:15": 198.0})
    assert cal.measure_reaction(EVENT, {"X": frame}) == {"window_min": 60}
    assert cal.measure_reaction(EVENT, {"X": frame}, window_min=30) == {"X": -1.0, "window_min": 30}


def test_measure_reaction_omits_the_symbol_until_the_window_has_passed():
    # a radar run made too early must not report a short move under the 60-minute label (event 19:00Z)
    early = bars({"18:30": 150.0, "18:45": 200.0, "19:00": 199.0})            # the bars so far end at 19:15
    assert cal.measure_reaction(EVENT, {"X": early}) == {"window_min": 60}
    assert cal.measure_reaction(EVENT, {"X": early}, window_min=15) == {"X": -0.5, "window_min": 15}
    # run after run, the symbol appears exactly when the bar that ends at 20:00 (it starts at 19:45) is in
    for last, expected in (("19:15", {"window_min": 60}), ("19:30", {"window_min": 60}),
                           ("19:45", {"X": 1.0, "window_min": 60})):
        so_far = {start: close for start, close in CLOSES.items() if start <= last}
        assert cal.measure_reaction(EVENT, {"X": bars(so_far)}) == expected, last


def test_measure_reaction_omits_the_symbol_across_a_trading_gap():
    # a CME contract pauses 22:00-23:00 UTC: for an event at 21:30 the bar that ends at 22:30 does not exist, and the
    # last bar before the pause (21:45) is only a 30-minute move
    event = datetime(2026, 12, 9, 21, 30, tzinfo=timezone.utc)
    futures = bars({"21:00": 99.0, "21:15": 100.0, "21:30": 101.0, "21:45": 102.0, "23:00": 110.0, "23:15": 111.0})
    assert cal.measure_reaction(event, {"ES=F": futures}) == {"window_min": 60}
    assert cal.measure_reaction(event, {"ES=F": futures}, window_min=30) == {"ES=F": 2.0, "window_min": 30}
    assert cal.measure_reaction(event, {"ES=F": futures}, window_min=105) == {"ES=F": 10.0, "window_min": 105}


def test_measure_reaction_omits_the_symbol_when_the_before_bar_is_stale():
    # "before" is the bar that ends within the last 15 minutes before the event; an older close would stretch the move
    assert cal.measure_reaction(EVENT, {"X": bars({"18:00": 100.0, "19:45": 202.0})}) == {"window_min": 60}
    assert cal.measure_reaction(EVENT, {"X": bars({"18:30": 100.0, "19:45": 202.0})}) == {"window_min": 60}
    assert cal.measure_reaction(EVENT, {"X": bars({"18:45": 100.0, "19:45": 202.0})}) == {"X": 102.0, "window_min": 60}


def test_measure_reaction_a_window_shorter_than_a_bar_cannot_reuse_the_before_bar():
    # 5 minutes after 13:20 the only bar in reach is the one that ended at 13:15: the "before" bar itself, not a move
    event = datetime(2026, 12, 8, 13, 20, tzinfo=timezone.utc)
    assert cal.measure_reaction(event, {"X": bars(ADP_BARS, day=8)}, window_min=5) == {"window_min": 5}
    # 10 minutes after 13:25 the bar 13:15 (ends 13:30) is the one that closes the window; 13:00 is "before"
    event = datetime(2026, 12, 8, 13, 25, tzinfo=timezone.utc)
    assert cal.measure_reaction(event, {"X": bars(ADP_BARS, day=8)}, window_min=10) == {"X": -20.0, "window_min": 10}


def test_measure_reaction_after_bar_must_end_after_the_event():
    # the only bar before the target time is the "before" bar itself: it ends AT the event, so there is no reaction
    out = cal.measure_reaction(EVENT, {"X": bars({"18:00": 100.0, "18:45": 200.0})})
    assert out == {"window_min": 60}
    # a bar that starts after the target time is not used either
    assert cal.measure_reaction(EVENT, {"X": bars({"18:45": 200.0, "20:15": 210.0})}) == {"window_min": 60}


def test_measure_reaction_omits_symbols_without_both_closes():
    no_close = bars(CLOSES).drop(columns="close")
    all_nan = bars(CLOSES).assign(close=float("nan"))
    zero_before = bars({"18:45": 0.0, "19:45": 5.0})
    after_only = bars({"19:45": 202.0, "20:00": 205.0})
    before_only = bars({"18:00": 100.0, "18:45": 200.0})
    intraday = {"OK": bars(CLOSES), "EMPTY": bars(CLOSES).iloc[0:0], "NONE": None, "NO_CLOSE": no_close,
                "ALL_NAN": all_nan, "ZERO": zero_before, "AFTER_ONLY": after_only, "BEFORE_ONLY": before_only}
    assert cal.measure_reaction(EVENT, intraday) == {"OK": 1.0, "window_min": 60}
    assert cal.measure_reaction(EVENT, {}) == {"window_min": 60}
    assert cal.measure_reaction(EVENT, {}, window_min=15) == {"window_min": 15}


def test_measure_reaction_treats_a_bar_without_a_close_as_missing():
    frame = bars(CLOSES)
    frame.loc[stamp("19:45"), "close"] = float("nan")                  # the "after" bar has no close
    # it is missing, so the symbol is omitted: bar 19:30 (197) would be a 45-minute move under the 60-minute label
    assert cal.measure_reaction(EVENT, {"X": frame}) == {"window_min": 60}
    elsewhere = bars(CLOSES)
    elsewhere.loc[stamp("19:15"), "close"] = float("nan")              # a gap in the middle changes nothing
    assert cal.measure_reaction(EVENT, {"X": elsewhere}) == {"X": 1.0, "window_min": 60}


def test_measure_reaction_overnight_gap_is_not_a_reaction():
    # a US stock has no bars between 21:00 and the 14:30 open: an event at 13:30 UTC cannot be measured on it
    session = bars({"20:30": 100.0, "20:45": 101.0}, day=9)
    out = cal.measure_reaction(datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc), {"AAPL": session})
    assert out == {"window_min": 60}


def test_measure_reaction_handles_other_timezones_and_naive_indexes():
    frame = bars(CLOSES)
    new_york = frame.tz_convert("America/New_York")
    naive = frame.tz_localize(None)                                     # naive labels are taken as UTC
    out = cal.measure_reaction(EVENT, {"UTC": frame, "NY": new_york, "NAIVE": naive})
    assert out == {"UTC": 1.0, "NY": 1.0, "NAIVE": 1.0, "window_min": 60}
    ny_event = datetime(2026, 12, 9, 14, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert cal.measure_reaction(ny_event, {"UTC": frame})["UTC"] == 1.0
    assert cal.measure_reaction(datetime(2026, 12, 9, 19, 0), {"UTC": frame})["UTC"] == 1.0     # naive event = UTC
    assert cal.measure_reaction("2026-12-09T19:00:00Z", {"UTC": frame})["UTC"] == 1.0             # ISO strings too


def test_measure_reaction_copes_with_unsorted_and_duplicated_bars():
    frame = bars(CLOSES)
    scrambled = pd.concat([frame.iloc[::-1], frame.loc[[stamp("19:45")]]])      # reversed, 19:45 listed twice
    assert cal.measure_reaction(EVENT, {"X": scrambled})["X"] == 1.0


def test_measure_reaction_an_empty_duplicate_of_a_bar_does_not_hide_the_good_row():
    frame = bars(CLOSES)
    empty_copy = frame.loc[[stamp("19:45")]].assign(close=float("nan"))         # the same bar again, without a close
    assert cal.measure_reaction(EVENT, {"X": pd.concat([frame, empty_copy])}) == {"X": 1.0, "window_min": 60}


def test_measure_reaction_values_are_plain_floats_and_never_negative_zero():
    out = cal.measure_reaction(EVENT, {"UP": bars({"18:45": 100.0, "19:45": 100.0001}),
                                       "DOWN": bars({"18:45": 100.0, "19:45": 99.9999}),
                                       "FLAT": bars({"18:45": 100.0, "19:45": 100.0})})
    assert [type(out[k]) for k in ("UP", "DOWN", "FLAT")] == [float, float, float]
    assert [str(out[k]) for k in ("UP", "DOWN", "FLAT")] == ["0.0", "0.0", "0.0"]
    assert json.loads(json.dumps(out)) == out


def test_measure_reaction_skips_a_frame_it_cannot_read(caplog):
    broken = pd.DataFrame({"close": [1.0, 2.0]}, index=["not a time", "either"])
    with caplog.at_level("WARNING", logger=cal.log.name):
        out = cal.measure_reaction(EVENT, {"BROKEN": broken, "OK": bars(CLOSES)})
    assert out == {"OK": 1.0, "window_min": 60}
    assert any("BROKEN" in r.getMessage() for r in caplog.records)
