"""The deep scan: pass 1 and pass 2 per instrument, the JSON files the web app reads, the knowledge-base exports and the
command line.

Most tests share one scan (the ``scan`` fixture) of a small synthetic universe with every case the files must show: a
stock with too little history (FĂRĂ ANALIZĂ, chart only), an index and a forex pair (volume dropped, big-figure round
numbers), a crypto, a London stock quoted in pence, and a calendar. The field lists are read from the data-schema doc
itself (docs/superpowers/specs/2026-12-07-data-schema.md), so the doc and the engine cannot drift apart.
"""
from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import time
import zlib
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader import config, consultant, daily, fsutil, jobs, output, pipeline
from trader.analysis import candles, figures, levels, signals
from trader.analysis import indicators as ind
from trader.analysis.pivots import Pivot
from trader.consultant import BUY, Advice, Plan
from trader.universe import Instrument, slug
from trader.validation import Baseline, RawStats, SignalStats, shrink

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DOC = ROOT / "docs" / "superpowers" / "specs" / "2026-12-07-data-schema.md"
KNOWLEDGE = ROOT / "engine" / "trader" / "knowledge"
OHLCV = ["open", "high", "low", "close", "volume"]


@pytest.fixture(autouse=True)
def var_folder(tmp_path_factory, monkeypatch):
    """The deep job's temporary folder lives under config.VAR / "tmp": a folder of the test's own, not the repo's
    var/."""
    folder = tmp_path_factory.mktemp("var")
    monkeypatch.setattr(config, "VAR", folder)
    return folder


# ------------------------------------------------------------------------------------------- the plan's test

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


# ------------------------------------------------------------------------------------------- the shared scan

NOW = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)       # Tuesday night: every market of the scan has closed
SCAN_DATE = date(2026, 12, 8)
LAST_DAY = "2026-12-07"                                       # the synthetic frames end on Monday
BASES = {"EURUSD=X": 1.08, "EURGBP=X": 0.86, "EURCHF=X": 0.94, "EURSEK=X": 11.3, "EURPLN=X": 4.25, "EURRON=X": 5.0,
         "EURNOK=X": 11.6, "^VIX": 18.0, "^TNX": 4.2, "X.L": 2650.0}
LENGTHS = {"SHORT": 200}                                      # under MIN_BARS_FULL: chart only


def stock(symbol, cls="stock_us", exchange="US", currency="USD", tradable=True):
    return Instrument(symbol, f"Test {symbol}", cls, exchange, currency, "US", tradable)


def synthetic(symbol, n=None, end=LAST_DAY, days="B"):
    """Business-day (or every-day) random-walk bars ending on `end`, the same for a symbol whatever else is asked."""
    n = n or LENGTHS.get(symbol, 900)
    start = pd.date_range(end=end, periods=n, freq=days)[0]
    df = make_ohlcv(n, seed=zlib.crc32(symbol.encode()) % 100_000, vol=0.018, base=BASES.get(symbol, 100.0),
                    start=str(start.date()))
    if days != "B":
        df.index = pd.date_range(start, periods=n, freq=days)
    return df


class SeededStore:
    """A price store with deterministic frames per symbol (the plan's FakeStore seeds by position in the request)."""
    frames: dict = {}
    bars: int | None = None                                     # bars a symbol (None: LENGTHS, else 900)

    def __init__(self, *_a, **_k):
        self.errors = {}

    def daily(self, symbols, refresh=True):
        return {s: self.frames.get(s, synthetic(s, n=self.bars)).copy() for s in symbols}


class QuickStore(SeededStore):
    """300 bars a symbol: enough for an analysis, for the tests of the job's own flow."""
    bars = 300


UNIVERSE = [stock(f"T{i}") for i in range(6)] + [
    stock("SHORT"),
    Instrument("^GSPC", "S&P 500", "index", "INDEX", "USD", "US", False),
    Instrument("EURUSD=X", "EUR/USD", "forex", "FX", "USD", "", False),
    Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True),
    Instrument("X.L", "London Test", "stock_eu", "LSE", "GBp", "GB", True),
]
CALENDAR = {"earnings": {"T0": (SCAN_DATE + timedelta(days=3), True), "T1": (None, True)},
            "events_today": {"USD": ["CPI"], "GBP": ["Decizia BoE"]}}


def strict_json(path: Path):
    """The file parsed as browsers do: NaN and Infinity are not JSON."""
    def refuse(token):
        raise AssertionError(f"{path.name}: {token} is not JSON")
    return json.loads(path.read_text("utf-8"), parse_constant=refuse)


@pytest.fixture(scope="module")
def scan(tmp_path_factory):
    out = tmp_path_factory.mktemp("scan")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "VAR", tmp_path_factory.mktemp("var"))
        mp.setattr(jobs, "load_universe", lambda mode: UNIVERSE)
        mp.setattr(jobs, "PriceStore", SeededStore)
        # A smaller score scale turns these random walks' small totals into verdicts, so that the scan writes buys
        # with plans and a top list for the field checks; the rules themselves are unchanged.
        mp.setattr(config, "SCORE_SCALE", 0.002)
        summary = jobs.deep("mini", out_dir=out, workers=1, refresh=False, now=NOW, calendar=CALENDAR)
    files = {p.stem: strict_json(p) for p in sorted((out / "inst").glob("*.json"))}
    return SimpleNamespace(out=out, summary=summary, latest=strict_json(out / "latest.json"), files=files,
                           inst=lambda symbol: files[slug(symbol)])


def test_every_instrument_gets_a_row_and_a_file(scan):
    rows = scan.latest["instruments"]
    assert [r["s"] for r in rows] == [i.symbol for i in UNIVERSE]
    assert sorted(scan.files) == sorted(slug(i.symbol) for i in UNIVERSE)
    assert scan.summary["instruments"] == len(UNIVERSE)
    assert scan.summary["analysed"] == len(UNIVERSE) - 1                  # SHORT has too little history
    assert scan.latest["counts"]["total"] == len(UNIVERSE)
    assert scan.latest["counts"]["analysed"] == sum(r["v"] != "N" for r in rows)
    assert scan.latest["generated_at"] == "2026-12-08T22:00:00Z"
    assert all(d["generated_at"] == "2026-12-08T22:00:00Z" for d in scan.files.values())


def test_short_history_is_chart_only(scan):
    d = scan.inst("SHORT")
    assert d["advice"]["verdict"] == "FĂRĂ ANALIZĂ"
    assert len(d["bars"]["t"]) == 200 and d["overlays"]["ema20"][-1] is not None
    assert d["signals"] == d["figures"] == d["divergences"] == d["markers"] == []
    row = next(r for r in scan.latest["instruments"] if r["s"] == "SHORT")
    assert row["v"] == "N" and row["sc"] is None and row["cf"] == "" and row["d"] == LAST_DAY
    assert "SHORT" not in scan.latest["errors"]                         # too little history is not an error


# ------------------------------------------------------------------------------- the data-schema field lists

def doc_examples():
    """(latest example, inst example, FĂRĂ ANALIZĂ advice) as written in the data-schema doc."""
    text = SCHEMA_DOC.read_text("utf-8")

    def block(heading):
        found = re.compile(r"```json\n(.*?)\n```", re.S).search(text, text.index(f"## `{heading}`"))
        return json.loads(found.group(1))

    no_analysis = re.search(r"`advice` = `(\{.*?\})`", text).group(1)
    return block("web/data/latest.json"), block("web/data/inst/<slug>.json"), json.loads(no_analysis)


def check_fields(produced: dict, example: dict, where: str) -> None:
    documented = {k for k in example if k != "…"}       # "…" stands for "more of the same" in the doc
    missing, extra = documented - set(produced), set(produced) - documented
    assert not missing and not extra, f"{where}: missing {sorted(missing)}, not in the doc {sorted(extra)}"


def test_latest_json_has_exactly_the_documented_fields(scan):
    doc = doc_examples()[0]
    latest = scan.latest
    check_fields(latest, doc, "latest")
    check_fields(latest["mood"], doc["mood"], "mood")
    check_fields(latest["counts"], doc["counts"], "counts")
    assert latest["markets"] and latest["top"] and latest["instruments"]
    for row in latest["markets"]:
        check_fields(row, doc["markets"][0], f"markets {row['s']}")
        assert len(row["sp"]) == 30 and row["tr"] in (-1, 0, 1)
    for row in latest["instruments"]:
        check_fields(row, doc["instruments"][0], f"instruments {row['s']}")
    for row in latest["top"]:
        check_fields(row, doc["top"][0], f"top {row['s']}")
        check_fields(row["plan"], doc["top"][0]["plan"], f"top {row['s']} plan")
    assert set(latest["fx"]) == set(doc["fx"]) and latest["fx"]["EUR"] == 1.0
    assert latest["fx"]["USD"] == pytest.approx(scan.inst("EURUSD=X")["last"])


def test_inst_json_has_exactly_the_documented_fields(scan):
    _, doc, no_analysis = doc_examples()
    seen = Counter()
    for name, d in scan.files.items():
        check_fields(d, doc, name)
        for key in ("bars", "overlays", "panes", "levels", "mtf"):
            check_fields(d[key], doc[key], f"{name}.{key}")
        n = len(d["bars"]["t"])
        assert all(len(v) == n for v in [*d["bars"].values(), *d["overlays"].values(), *d["panes"].values()])
        levels = d["levels"]
        check_fields(levels["pivots"], doc["levels"]["pivots"], f"{name} pivots")
        check_fields(levels["prior"], doc["levels"]["prior"], f"{name} prior")
        for z in levels["zones"]:
            check_fields(z, doc["levels"]["zones"][0], f"{name} zone")
            seen["zones"] += 1
        if levels["fib"] is not None:
            check_fields(levels["fib"], doc["levels"]["fib"], f"{name} fib")
            check_fields(levels["fib"]["levels"], doc["levels"]["fib"]["levels"], f"{name} fib levels")
            seen["fib"] += 1
        for key in ("figures", "divergences", "markers"):
            for item in d[key]:
                check_fields(item, doc[key][0], f"{name} {key}")
                seen[key] += 1
        advice = d["advice"]
        if advice["verdict"] == "FĂRĂ ANALIZĂ":
            assert advice == no_analysis, name
            assert d["signals"] == d["figures"] == d["divergences"] == d["markers"] == []
            seen["no_analysis"] += 1
            continue
        check_fields(advice, doc["advice"], f"{name} advice")
        for c in advice["reasons_for"] + advice["reasons_against"]:
            check_fields(c, doc["advice"]["reasons_for"][0], f"{name} reason")
            check_fields(c["stats"], doc["advice"]["reasons_for"][0]["stats"], f"{name} reason stats")
            seen["reasons"] += 1
        if advice["plan"] is not None:
            check_fields(advice["plan"], doc["advice"]["plan"], f"{name} plan")
            seen["plan"] += 1
        for flag in advice["risk_flags"]:
            check_fields(flag, doc["advice"]["risk_flags"][0], f"{name} risk flag")
            seen["risk_flags"] += 1
        for s in d["signals"]:
            check_fields(s, doc["signals"][0], f"{name} signal")
            check_fields(s["stats"], doc["advice"]["reasons_for"][0]["stats"], f"{name} signal stats")
            seen["signals"] += 1
    for kind in ("zones", "fib", "figures", "divergences", "markers", "reasons", "plan", "risk_flags", "signals",
                 "no_analysis"):
        assert seen[kind], f"the scan wrote no {kind}, so their fields went unchecked"


def test_every_file_is_strict_compact_json_without_nan(scan):
    written = [scan.out / "latest.json", *(scan.out / "inst").glob("*.json"),
               scan.out / "kb" / "registry.json", scan.out / "kb" / "stats.json"]
    for path in written:
        text = path.read_text("utf-8")
        assert text == json.dumps(strict_json(path), ensure_ascii=False, separators=(",", ":")), path.name
    for path in (scan.out / "kb").glob("*.json"):
        strict_json(path)


def test_inst_values_follow_the_schema_conventions(scan):
    d = scan.inst("T0")
    times = d["bars"]["t"]
    assert all(t % 86400 == 0 for t in times)                       # midnight UTC of the session date
    assert times[-1] == int(pd.Timestamp(LAST_DAY, tz="UTC").timestamp())
    assert times == sorted(times) and len(set(times)) == len(times)
    for value in d["bars"]["c"][-5:] + d["overlays"]["ema20"][-5:]:
        assert value == float(f"{value:.6g}")                       # 6 significant digits
    assert d["mtf"]["W"] in (-1, 0, 1) and d["mtf"]["D"] in (-1, 0, 1)
    assert d["symbol"] == "T0" and d["class"] == "stock_us" and d["exchange"] == "US" and d["currency"] == "USD"
    assert d["last"] == d["bars"]["c"][-1]
    assert all(z["kind"] in ("S", "R") and z["lo"] <= z["hi"] for z in d["levels"]["zones"])
    row = next(r for r in scan.latest["instruments"] if r["s"] == "T0")
    assert row["l"] == d["last"] and row["d"] == LAST_DAY and row["sp"] == d["bars"]["c"][-30:]
    marker_window = times[-150]
    assert all(m["t"] >= marker_window for m in d["markers"])
    assert all(m["kind"] in ("candle", "figure", "divergence", "structure") for m in d["markers"])
    # the levels are the planning view for the next session: the last bar is the "previous day"
    assert d["levels"]["prior"]["pdc"] == d["last"] and d["levels"]["prior"]["pdh"] == d["bars"]["h"][-1]
    for name, f in scan.files.items():
        assert len(f["figures"]) <= 3 and len(f["divergences"]) <= 3, name
        assert len([z for z in f["levels"]["zones"] if z["kind"] == "S"]) <= 3, name
        assert len([z for z in f["levels"]["zones"] if z["kind"] == "R"]) <= 3, name


def test_a_plans_first_target_is_the_resistance_the_file_shows(scan):
    plans = 0
    for name, d in scan.files.items():
        plan = d["advice"]["plan"]
        if plan is None:
            continue
        plans += 1
        resistance = [z["lo"] for z in d["levels"]["zones"] if z["kind"] == "R"]
        assert plan["t1"] == (min(resistance) if resistance else plan["t1"]), name
        assert plan["stop"] < plan["entry"] == d["last"] < plan["t1"] < plan["t2"], name
    assert plans


def test_signals_are_sorted_by_family_then_edge(scan):
    order = {f: i for i, f in enumerate(signals.FAMILIES)}
    for name, d in scan.files.items():
        keys = [(order[s["family"]], -abs(s["stats"]["edge"])) for s in d["signals"]]
        assert keys == sorted(keys), name
        assert all(s["id"] in signals.BY_ID and s["dir"] == signals.BY_ID[s["id"]].direction for s in d["signals"])


def test_top_rows_are_tradable_liquid_buys_ranked_by_rank_value(scan):
    rows = {r["s"]: r for r in scan.latest["instruments"]}
    top = scan.latest["top"]
    assert len(top) <= config.TOP_N
    ranks: dict[str, list] = {}
    for t in top:
        row = rows[t["s"]]
        assert t["v"] == "B" and row["v"] == "B" and row["tr"] and row["lq"]
        assert (t["n"], t["c"], t["cur"], t["sc"], t["cf"], t["l"], t["ch"]) == \
               (row["n"], row["c"], row["cur"], row["sc"], row["cf"], row["l"], row["ch"])
        advice = scan.inst(t["s"])["advice"]
        plan = advice["plan"]
        assert t["plan"] == {"e": plan["entry"], "ea": plan["entry_alt"], "s": plan["stop"], "t1": plan["t1"],
                             "t2": plan["t2"]}
        assert t["rr"] == plan["rr1"] and t["hl"] == advice["headline_ro"]
        assert t["flags"] == [f["code"] for f in advice["risk_flags"]]
        ranks.setdefault(t["c"], []).append(advice["rank_value"])
    # the class-diversity rule may move a class's later picks down, never reorder a class
    assert all(r == sorted(r, reverse=True) for r in ranks.values())
    buys = [r["s"] for r in scan.latest["instruments"] if r["v"] == "B" and r["tr"] and r["lq"]]
    assert sorted(t["s"] for t in top) == sorted(buys)


def a_buy(rank_value: float, close: float) -> Advice:
    """A CUMPĂRĂ with a plan, as the consultant writes one."""
    plan = Plan(entry=close, entry_alt=None, stop=close * 0.95, t1=close * 1.1, t2=close * 1.2, rr1=2.0, rr2=4.0,
                risk_per_unit=close * 0.05, currency="USD", notes_ro=[])
    return Advice(verdict=BUY, score=80, confidence="ridicată", total=0.1, reasons_for=[], reasons_against=[],
                  plan=plan, sell_note_ro=None, risk_flags=[], rank_value=rank_value,
                  headline_ro="Test · trend în sus · risc/câștig 1:2")


def test_the_top_holds_only_the_tradable_liquid_buys_ranked_by_rank_value(tmp_path, monkeypatch):
    """Every instrument a buy: the thinly traded one and the context-only one stay out of the top whatever their
    rank_value, and the others come in rank_value order."""
    ranks = {"T0": 0.1, "T1": 0.3, "T2": 0.2, "T3": 0.05, "THIN": 0.9, "CTX": 0.8}
    thin = synthetic("THIN", n=300)
    thin["volume"] = 10.0                                       # about 1.000 USD traded a day
    universe = [stock(s) for s in ("T0", "T1", "T2", "T3", "THIN")] + [stock("CTX", tradable=False)]
    monkeypatch.setattr(pipeline, "pass2", lambda p, *a, **k: (a_buy(ranks[p.inst.symbol], p.last["close"]), []))
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", type("Store", (QuickStore,), {"frames": {"THIN": thin}}))
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    latest = strict_json(tmp_path / "latest.json")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert {r["v"] for r in rows.values()} == {"B"}
    assert rows["THIN"]["lq"] is False and rows["CTX"]["tr"] is False and rows["CTX"]["lq"] is True
    assert [t["s"] for t in latest["top"]] == ["T1", "T2", "T0", "T3"]
    assert strict_json(tmp_path / "inst" / "THIN.json")["liquid"] is False


# --------------------------------------------------------------------------------------- execution tips (E11)

def test_every_inst_payload_has_the_earnings_fields_and_every_top_row_ap_ed_ek(scan):
    for name, d in scan.files.items():
        assert "earnings_date" in d and isinstance(d["earnings_checked"], bool), name
    for t in scan.latest["top"]:
        d = scan.inst(t["s"])
        assert t["ap"] == pytest.approx(d["atr"] / d["last"] * 100, abs=0.011)
        assert t["ap"] == round(t["ap"], 2)
        assert t["ed"] == d["earnings_date"] and t["ek"] == d["earnings_checked"]


def test_the_calendar_feeds_the_earnings_and_macro_flags(scan):
    d = scan.inst("T0")
    assert d["earnings_date"] == (SCAN_DATE + timedelta(days=3)).isoformat() and d["earnings_checked"] is True
    flags = {f["code"]: f["text_ro"] for f in d["advice"]["risk_flags"]}
    assert flags["earnings"] == "Rezultate financiare în 3 zile: prețul poate sări"
    assert flags["macro"] == "Eveniment economic important: CPI"
    # an event concerns the instruments quoted in its currency; a London stock is quoted in pence, a part of GBP
    assert "macro" in {f["code"] for f in scan.inst("BTC-USD")["advice"]["risk_flags"]}
    london = {f["code"]: f["text_ro"] for f in scan.inst("X.L")["advice"]["risk_flags"]}
    assert london["macro"] == "Eveniment economic important: Decizia BoE"
    assert pipeline.events_of(CALENDAR, "GBp") == ["Decizia BoE"] and pipeline.events_of(CALENDAR, "EUR") == []


def test_a_symbol_checked_without_a_date_gets_null_and_true(scan):
    """The calendar maps a stock the complete earnings lookup did not find to (None, True): none within 28 days.
    A symbol the calendar does not name at all is unknown: (None, False)."""
    checked, unknown = scan.inst("T1"), scan.inst("T2")
    assert checked["earnings_date"] is None and checked["earnings_checked"] is True
    assert unknown["earnings_date"] is None and unknown["earnings_checked"] is False
    assert "earnings" not in {f["code"] for f in checked["advice"]["risk_flags"]}


def test_without_a_calendar_the_earnings_are_unknown():
    assert pipeline.earnings_of(None, "T0") == (None, False)
    assert pipeline.earnings_of({"earnings": {}}, "T0") == (None, False)
    assert pipeline.earnings_of({"earnings": {"T0": (date(2026, 12, 11), True)}}, "T0") == (date(2026, 12, 11), True)
    # a date found counts as checked, whatever the lookup said
    assert pipeline.earnings_of({"earnings": {"T0": (date(2026, 12, 11), False)}}, "T0") == (date(2026, 12, 11), True)
    assert pipeline.earnings_of({"earnings": {"T0": ("2026-12-11", False)}}, "T0") == (date(2026, 12, 11), True)


def a_pair(symbol: str, quote: str) -> Instrument:
    return Instrument(symbol, f"{symbol[:3]}/{symbol[3:6]}", "forex", "FX", quote, "", False)


def test_a_forex_pair_meets_the_events_of_both_its_currencies():
    calendar = {"events_today": {"USD": ["CPI m/m", "FOMC"], "EUR": ["Decizia BCE", "CPI m/m"], "JPY": ["BoJ"]}}
    # in the calendar's order, each title once
    assert pipeline.events_for(calendar, a_pair("USDJPY=X", "JPY")) == ["CPI m/m", "FOMC", "BoJ"]
    assert pipeline.events_for(calendar, a_pair("EURUSD=X", "USD")) == ["CPI m/m", "FOMC", "Decizia BCE"]
    assert pipeline.events_for(calendar, a_pair("EURRON=X", "RON")) == ["Decizia BCE", "CPI m/m"]
    assert pipeline.events_for(calendar, stock("T0")) == ["CPI m/m", "FOMC"]
    # US data moves USD/JPY although the pair is quoted in yen: the consultant flags it
    p = hand_pass1("USDJPY=X", {}, inst=a_pair("USDJPY=X", "JPY"))
    advice, _ = pipeline.pass2(p, {}, "LINIȘTE", {"EUR": 1.0}, {"events_today": {"USD": ["FOMC"]}})
    assert {f["code"]: f["text_ro"] for f in advice.risk_flags}["macro"] == "Eveniment economic important: FOMC"


def test_a_malformed_calendar_entry_spoils_only_its_own_field(tmp_path, monkeypatch):
    """The calendar comes from remote feeds (M3): a bare date, a pair with one item too many, a missing date that
    pandas gives as NaT (it passes for a datetime) or a list that is no list leaves that one value unknown, and the
    run goes on."""
    universe = [stock("T0"), stock("T1"), stock("T2"), stock("T3"), stock("T4"), a_pair("EURUSD=X", "USD")]
    calendar = {"earnings": {"T0": date(2026, 12, 11), "T1": (date(2026, 12, 11), True, "x"),
                             "T2": (SCAN_DATE + timedelta(days=2), True), "T3": (pd.NaT, False),
                             "T4": (pd.NaT, True)},
                "events_today": {"USD": None, "EUR": "Decizia BCE", "GBP": ["Decizia BoE", 7]}}
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW, calendar=calendar)
    assert summary["failed"] == 0 and summary["analysed"] == 6
    files = {s: strict_json(tmp_path / "inst" / f"{slug(s)}.json") for s in ("T0", "T1", "T2", "T3", "T4", "EURUSD=X")}
    assert [(files[s]["earnings_date"], files[s]["earnings_checked"]) for s in ("T0", "T1", "T2", "T3", "T4")] == \
           [(None, False), (None, False), ("2026-12-10", True), (None, False), (None, True)]
    assert pipeline.earnings_of({"earnings": {"T0": (pd.NaT, True)}}, "T0") == (None, True)
    assert pipeline.earnings_of({"earnings": {"T0": (float("nan"), False)}}, "T0") == (None, False)
    assert "earnings" in {f["code"] for f in files["T2"]["advice"]["risk_flags"]}
    assert not any(f["code"] == "macro" for d in files.values() for f in d["advice"]["risk_flags"])
    assert pipeline.earnings_of(["not", "a", "mapping"], "T0") == (None, False)
    assert pipeline.earnings_of({"earnings": {"T0": "2026-12-11"}}, "T0") == (None, False)
    assert pipeline.events_of(calendar, "GBp") == ["Decizia BoE"] and pipeline.events_of(calendar, "EUR") == []
    assert pipeline.events_of({"events_today": ["USD"]}, "USD") == []


# ------------------------------------------------------------------------------------------------ knowledge base

def test_the_kb_copies_every_knowledge_file(scan):
    names = sorted(p.name for p in KNOWLEDGE.glob("*.json"))
    assert names
    for name in names:
        assert (scan.out / "kb" / name).read_bytes() == (KNOWLEDGE / name).read_bytes(), name


def test_the_kb_copy_is_a_glob_so_new_files_need_no_code(tmp_path, monkeypatch):
    src = tmp_path / "knowledge"
    src.mkdir()
    (src / "execution.json").write_bytes('{"titlu": "Cum se tranzacționează"}'.encode())
    (src / "notes.txt").write_text("not a knowledge file", "utf-8")
    monkeypatch.setattr(output, "KNOWLEDGE", src)
    output.write_kb(tmp_path / "out", {})
    kb = tmp_path / "out" / "kb"
    assert (kb / "execution.json").read_bytes() == (src / "execution.json").read_bytes()
    assert not (kb / "notes.txt").exists()
    assert sorted(p.name for p in kb.iterdir()) == ["execution.json", "registry.json", "stats.json"]


def test_the_kb_registry_is_the_signal_registry_plus_the_neutral_candles(scan):
    reg = strict_json(scan.out / "kb" / "registry.json")
    by_id = {r["id"]: r for r in reg}
    assert len(by_id) == len(reg)
    expected = {s.id: {"id": s.id, "family": s.family, "direction": s.direction, "label_ro": s.label_ro}
                for s in signals.REGISTRY}
    neutral = {f"cdl_{m.id}": {"id": f"cdl_{m.id}", "family": "candles", "direction": 0, "label_ro": m.name_ro}
               for m in candles.PATTERNS.values() if m.direction == 0}
    assert neutral and by_id == {**expected, **neutral}
    patterns = [r["id"] for r in reg if r["id"][4:] in candles.PATTERNS]
    assert patterns == [f"cdl_{pid}" for pid in candles.PATTERNS]        # every pattern, in the candle module's order


def test_class_stats_report_the_pooled_rates_at_the_primary_horizon():
    h = config.PRIMARY_H
    strong = RawStats(n=200, wins=130, sum_ret=8.0, sumsq_ret=0.5, n_thin=25, exp_wins=100.0)
    weak = RawStats(n=50, wins=20, sum_ret=-0.5, sumsq_ret=0.3, n_thin=6, exp_wins=26.0)
    pool = {("stock_us", "macd_up", h): strong, ("stock_us", "macd_up", 5): strong,
            ("crypto", "macd_up", h): weak, ("crypto", "rsi_50_up", h): RawStats.zero()}
    base = {("stock_us", h): Baseline(n=20_000, up=10_500, down=9_400, sum_ret=20.0, sumsq_ret=80.0),
            ("crypto", h): Baseline(n=5_000, up=2_600, down=2_350, sum_ret=10.0, sumsq_ret=40.0)}
    stats = pipeline.class_stats(pool, base)
    assert set(stats) == {"macd_up"}                        # a signal with no occurrence anywhere is left out
    us, cr = stats["macd_up"]["stock_us"], stats["macd_up"]["crypto"]
    assert us == {"n": 200, "n_thin": 25, "win": 0.65, "base": 0.5, "edge": pytest.approx(0.15), "label": "credibil"}
    assert cr["win"] == 0.4 and cr["base"] == 0.52 and cr["edge"] == pytest.approx(-0.12) and cr["label"] == "zgomot"


def test_the_kb_stats_file_is_consistent(scan):
    stats = strict_json(scan.out / "kb" / "stats.json")
    assert stats
    for sid, per_class in stats.items():
        assert sid in signals.BY_ID
        for cls, s in per_class.items():
            assert cls in {i.cls for i in UNIVERSE if i.symbol != "SHORT"}
            assert set(s) == {"n", "n_thin", "win", "base", "edge", "label"}
            assert 0 < s["n_thin"] <= s["n"] and 0 <= s["win"] <= 1 and 0 <= s["base"] <= 1
            assert s["edge"] == pytest.approx(s["win"] - s["base"], abs=1e-5)
            assert s["label"] in ("credibil", "slab", "zgomot") and (s["label"] == "zgomot" or s["edge"] > 0)


def test_the_schema_doc_gives_the_kb_files_and_the_top_order_as_the_job_writes_them(scan):
    """The data-schema doc is the web's contract: it shows registry.json's and stats.json's fields (Învață reads
    both) and the class rule that orders the top list."""
    text = SCHEMA_DOC.read_text("utf-8")
    registry = json.loads(re.search(r"`registry\.json`: `(\[.*?\])`", text).group(1))
    stats = json.loads(re.search(r"`stats\.json`: `(\{.*?\})`", text).group(1))
    for row in strict_json(scan.out / "kb" / "registry.json"):
        check_fields(row, registry[0], f"registry {row['id']}")
    example = next(iter(next(iter(stats.values())).values()))
    written = strict_json(scan.out / "kb" / "stats.json")
    assert written
    for sid, per_class in written.items():
        for cls, s in per_class.items():
            check_fields(s, example, f"stats {sid} {cls}")
    cap = int(pipeline.TOP_HEAD * pipeline.TOP_CLASS_SHARE)
    assert f"at most {cap} of the first {pipeline.TOP_HEAD} from one class" in text


# -------------------------------------------------------------------------------------- failures stay contained

def test_one_failing_instrument_does_not_break_the_run(tmp_path, monkeypatch):
    universe = [stock("T0"), stock("BAD"), stock("FLAT"), stock("GONE"), stock("BROKE"), stock("NEW"), stock("EMPTY"),
                stock("T3")]
    flat = synthetic("FLAT")
    flat[["open", "high", "low", "close"]] = 50.0                  # no range at all: no ATR, so no advice
    new = synthetic("NEW", n=1, end="2026-12-09")                  # listed tomorrow: its only bar is not a closed one
    store = type("Store", (SeededStore,), {"frames": {"FLAT": flat, "BROKE": synthetic("T0"), "NEW": new,
                                                      "EMPTY": synthetic("EMPTY").iloc[:0]}})
    first, second = pipeline.pass1, pipeline.pass2

    def flaky_pass1(inst, df, tmp_dir, **kwargs):
        if inst.symbol == "BAD":
            raise RuntimeError("a bug in the analysis")
        return first(inst, df, tmp_dir, **kwargs)

    def flaky_pass2(p, *args, **kwargs):
        if p.inst.symbol == "BROKE":                               # pass 1 went through, with markers and figures
            raise KeyError("a bug in the advice")
        return second(p, *args, **kwargs)

    def without_gone(self, symbols, refresh=True):
        return {s: df for s, df in SeededStore.daily(self, symbols, refresh).items() if s != "GONE"}

    monkeypatch.setattr(store, "daily", without_gone)
    monkeypatch.setattr(pipeline, "pass1", flaky_pass1)
    monkeypatch.setattr(pipeline, "pass2", flaky_pass2)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", store)
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    latest = strict_json(tmp_path / "latest.json")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert [r["s"] for r in latest["instruments"]] == [i.symbol for i in universe]
    # without any data the liquidity is not judged: the list must not call GONE thinly traded
    assert rows["GONE"]["lq"] is True and rows["T0"]["lq"] is True
    assert latest["errors"].get("NEW") == jobs.NOT_CLOSED           # no row is FĂRĂ ANALIZĂ without its reason
    assert set(latest["errors"]) == {"BAD", "FLAT", "GONE", "BROKE", "NEW", "EMPTY"}
    assert "a bug in the analysis" in latest["errors"]["BAD"] and "a bug in the advice" in latest["errors"]["BROKE"]
    assert "ATR" in latest["errors"]["FLAT"]                       # consultant.advise refused it
    assert latest["errors"]["GONE"] == latest["errors"]["EMPTY"] == jobs.NO_DATA
    assert all(rows[s]["v"] == "N" for s in ("BAD", "FLAT", "GONE", "BROKE", "NEW", "EMPTY"))
    assert rows["T0"]["v"] != "N" and rows["T3"]["v"] != "N"
    assert summary["analysed"] == 2 and summary["errors"] == 6 and summary["failed"] == 6
    # most of it failed, but there was no analysis to keep: this one is written (and the command exits non-zero)
    assert summary["kept_previous"] is False
    bad = strict_json(tmp_path / "inst" / "BAD.json")              # the chart still shows
    assert len(bad["bars"]["c"]) == 400 and bad["advice"]["verdict"] == "FĂRĂ ANALIZĂ" and bad["signals"] == []
    assert strict_json(tmp_path / "inst" / "FLAT.json")["advice"]["verdict"] == "FĂRĂ ANALIZĂ"
    same, broke = strict_json(tmp_path / "inst" / "T0.json"), strict_json(tmp_path / "inst" / "BROKE.json")
    assert same["markers"] and broke["bars"] == same["bars"]       # the same bars: T0 shows markers
    assert broke["advice"]["verdict"] == "FĂRĂ ANALIZĂ"
    assert broke["signals"] == broke["figures"] == broke["divergences"] == broke["markers"] == []
    assert not (tmp_path / "inst" / "GONE.json").exists()          # no data at all: no file, an empty row
    assert rows["GONE"]["l"] is None and rows["GONE"]["sp"] == [] and rows["GONE"]["d"] is None
    assert not (tmp_path / "inst" / "NEW.json").exists() and rows["NEW"]["d"] is None


def test_a_file_that_cannot_be_finished_does_not_stop_the_run(tmp_path, monkeypatch):
    real = output.finish_inst

    def flaky(partial, **kwargs):
        if partial["symbol"] == "T1":
            raise OSError("disk hiccup")
        return real(partial, **kwargs)

    monkeypatch.setattr(output, "finish_inst", flaky)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0"), stock("T1"), stock("T2")])
    monkeypatch.setattr(jobs, "PriceStore", SeededStore)
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    latest = strict_json(tmp_path / "latest.json")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert "disk hiccup" in latest["errors"]["T1"] and rows["T1"]["v"] == "N" and rows["T1"]["sc"] is None
    assert not (tmp_path / "inst" / "T1.json").exists()
    assert (tmp_path / "inst" / "T0.json").exists() and (tmp_path / "inst" / "T2.json").exists()
    assert summary["analysed"] == 2 and "T1" not in summary["top"]


def test_a_kb_that_cannot_be_written_does_not_part_the_list_from_the_pages(tmp_path, monkeypatch, caplog):
    """The kb files are written before any instrument file is placed, and one that cannot be written (held by
    another program) is logged: the instrument files and latest.json still come out together, so the list never
    shows a verdict whose page is gone, and the command ends with its summary."""
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(f"T{i}") for i in range(5)])
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    kb = tree(tmp_path / "kb")
    seen = []

    def held(out_dir, stats):
        seen.append(strict_json(tmp_path / "inst" / "T0.json")["generated_at"])
        raise PermissionError("stats.json is held by another program")

    monkeypatch.setattr(output, "write_kb", held)
    monkeypatch.setattr(jobs, "PriceStore", a_store_without("T4"))          # 1 of 5: under the failure share
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False,
                        now=datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc))
    assert seen == ["2026-12-08T22:00:00Z"]                         # no instrument file had been replaced yet
    latest = strict_json(tmp_path / "latest.json")
    assert latest["generated_at"] == "2026-12-09T22:00:00Z" and latest["errors"] == {"T4": jobs.NO_DATA}
    assert {r["s"]: r["v"] for r in latest["instruments"]}["T4"] == "N" and not (tmp_path / "inst" / "T4.json").exists()
    assert {strict_json(p)["generated_at"] for p in (tmp_path / "inst").glob("*.json")} == {latest["generated_at"]}
    assert summary["analysed"] == 4 and tree(tmp_path / "kb") == kb
    assert "knowledge base" in caplog.text and "held by another program" in caplog.text


def test_a_listing_too_young_for_a_traded_value_is_not_called_illiquid(tmp_path, monkeypatch):
    """Under 20 closed bars there is no 20-day traded value, so the liquidity is not judged: the list and the page
    must not call the new listing thinly traded (the schema's `lq`), although pass 1 drew its chart."""
    frames = {"NEW": synthetic("NEW", n=15)}
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0"), stock("NEW")])
    monkeypatch.setattr(jobs, "PriceStore", type("Store", (QuickStore,), {"frames": frames}))
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    latest = strict_json(tmp_path / "latest.json")
    row, d = {r["s"]: r for r in latest["instruments"]}["NEW"], strict_json(tmp_path / "inst" / "NEW.json")
    assert row["v"] == "N" and len(d["bars"]["t"]) == 15 and "NEW" not in latest["errors"]
    assert row["lq"] is True and d["liquid"] is True
    assert "USD" in latest["fx"]                                    # a EUR rate it could have been judged with


def test_a_later_run_removes_the_files_it_did_not_rewrite(tmp_path, monkeypatch):
    """The local server writes every run into the same web/data. An instrument that gets no new file (no data at
    all, only a bar still forming, an analysis that failed without even its chart, a file that could not be
    finished) loses the last run's, whose verdict and plan its page would show as today's: the row says FĂRĂ
    ANALIZĂ, the reason is in latest.errors. An instrument outside this run's universe is not this run's to judge."""
    monkeypatch.setattr(jobs, "MAX_FAILED_SHARE", 1.0)          # four of five fail here: that rule has its own test
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    universe = [stock(s) for s in ("T0", "T1", "T2", "T3", "T4", "OUT")]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    before = {p.stem: strict_json(p) for p in (tmp_path / "inst").glob("*.json")}
    assert sorted(before) == ["OUT", "T0", "T1", "T2", "T3", "T4"]

    later = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)      # Wednesday 10:00 in New York: the session is open
    store = type("Store", (QuickStore,), {"frames": {"T2": synthetic("T2", n=1, end="2026-12-09")}})  # listed today

    def without_t1(self, symbols, refresh=True):
        return {s: df for s, df in SeededStore.daily(self, symbols, refresh).items() if s != "T1"}

    real_finish, real_pass1, real_chart = output.finish_inst, pipeline.pass1, pipeline.chart_only

    def finish(partial, **kwargs):
        if partial["symbol"] == "T3":
            raise OSError("disk hiccup")
        return real_finish(partial, **kwargs)

    def broken(name, real):
        def run(inst, df, tmp_dir, **kwargs):
            if inst.symbol == "T4":
                raise RuntimeError(f"{name} broke")
            return real(inst, df, tmp_dir, **kwargs)
        return run

    monkeypatch.setattr(store, "daily", without_t1)
    monkeypatch.setattr(jobs, "PriceStore", store)
    monkeypatch.setattr(output, "finish_inst", finish)
    monkeypatch.setattr(pipeline, "pass1", broken("pass1", real_pass1))
    monkeypatch.setattr(pipeline, "chart_only", broken("chart_only", real_chart))
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe[:5])      # a mini run: OUT is not in it
    summary = jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=later)
    latest = strict_json(tmp_path / "latest.json")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert sorted(p.stem for p in (tmp_path / "inst").glob("*.json")) == ["OUT", "T0"]
    assert strict_json(tmp_path / "inst" / "T0.json")["generated_at"] == "2026-12-09T15:00:00Z"
    assert strict_json(tmp_path / "inst" / "OUT.json") == before["OUT"]
    assert latest["errors"]["T1"] == jobs.NO_DATA and latest["errors"]["T2"] == jobs.NOT_CLOSED
    assert "disk hiccup" in latest["errors"]["T3"] and "pass1 broke" in latest["errors"]["T4"]
    assert all(rows[s]["v"] == "N" and rows[s]["sc"] is None for s in ("T1", "T2", "T3", "T4"))
    assert rows["T2"]["d"] is None and rows["T2"]["l"] is None             # its only bar is not a closed one
    assert summary["failed"] == 4 and summary["kept_previous"] is False


def test_a_full_run_drops_the_files_of_instruments_that_left_the_universe(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0"), stock("T1")])
    jobs.deep("full", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    (tmp_path / "inst" / "notes.txt").write_text("not an instrument file", "utf-8")
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0")])
    jobs.deep("full", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    assert sorted(p.name for p in (tmp_path / "inst").iterdir()) == ["T0.json", "notes.txt"]


def tree(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class RefusingStore(SeededStore):
    """Yahoo refusing every symbol on a cold cache."""

    def daily(self, symbols, refresh=True):
        self.errors = {s: "Yahoo a refuzat cererea" for s in symbols}
        return {}


def test_a_run_where_most_instruments_fail_keeps_the_previous_analysis(tmp_path, monkeypatch, capsys):
    """Spec §13: with more than 20% of the universe failing, the data source is broken rather than a few symbols.
    The folder keeps the last good analysis whole (latest.json, the instrument files and kb/, measured rates
    included), and the command exits non-zero, so the cloud workflow stops before it deploys."""
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(f"T{i}") for i in range(5)])
    monkeypatch.setattr(jobs, "PriceStore", SeededStore)
    command = ["deep", "--out", str(tmp_path), "--no-refresh", "--workers", "1"]
    assert jobs.main(command) == 0
    before = tree(tmp_path)
    assert "latest.json" in before and "inst/T4.json" in before and len(before["kb/stats.json"]) > 2
    monkeypatch.setattr(jobs, "PriceStore", RefusingStore)
    assert jobs.main(command) == jobs.FAILED_EXIT
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["kept_previous"] is True and summary["failed"] == 5 and summary["analysed"] == 0
    assert tree(tmp_path) == before


def test_a_fifth_of_the_universe_failing_is_still_published(tmp_path, monkeypatch, capsys):
    universe = [stock(f"T{i}") for i in range(4)] + [stock("GONE")]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    command = ["deep", "--out", str(tmp_path), "--no-refresh", "--workers", "1"]
    assert jobs.main(command) == 0

    def without_gone(self, symbols, refresh=True):
        return {s: df for s, df in SeededStore.daily(self, symbols, refresh).items() if s != "GONE"}

    monkeypatch.setattr(jobs, "PriceStore", type("Store", (QuickStore,), {"daily": without_gone}))
    assert jobs.main(command) == 0                                  # 1 of 5 is not more than 20%
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["failed"] == 1 and summary["kept_previous"] is False
    assert strict_json(tmp_path / "latest.json")["errors"] == {"GONE": jobs.NO_DATA}
    assert not (tmp_path / "inst" / "GONE.json").exists()
    assert [jobs.too_many_failures(f, t) for f, t in ((1, 5), (2, 5), (2, 10), (3, 10), (0, 0))] == \
           [False, True, False, True, False]


def a_store_without(*missing):
    """QuickStore with no bars at all for the `missing` symbols."""
    def daily(self, symbols, refresh=True):
        return {s: df for s, df in SeededStore.daily(self, symbols, refresh).items() if s not in missing}
    return type("Store", (QuickStore,), {"daily": daily})


def last_summary(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_a_failing_run_keeps_only_an_analysis_as_good_as_its_own(tmp_path, monkeypatch, capsys):
    """Over the failure share, the published analysis stays only when it has at least as many analysed instruments:
    a first run that Yahoo refused entirely (nothing to keep, so it was written) must not hold back a later run that
    analysed most of the universe, although that one too lost more than a fifth of it."""
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(f"T{i}") for i in range(5)])
    command = ["deep", "--out", str(tmp_path), "--no-refresh", "--workers", "1"]
    monkeypatch.setattr(jobs, "PriceStore", RefusingStore)
    assert jobs.main(command) == jobs.FAILED_EXIT
    summary = last_summary(capsys)
    assert summary["kept_previous"] is False and summary["analysed"] == 0
    monkeypatch.setattr(jobs, "PriceStore", a_store_without("T3", "T4"))
    assert jobs.main(command) == jobs.FAILED_EXIT                   # 2 of 5 failed: over a fifth, still
    summary = last_summary(capsys)
    assert summary["kept_previous"] is False and summary["failed"] == 2 and summary["analysed"] == 3
    assert strict_json(tmp_path / "latest.json")["counts"]["analysed"] == 3
    assert sorted(p.stem for p in (tmp_path / "inst").glob("*.json")) == ["T0", "T1", "T2"]
    before = tree(tmp_path)
    monkeypatch.setattr(jobs, "PriceStore", a_store_without("T2", "T3", "T4"))
    assert jobs.main(command) == jobs.FAILED_EXIT                   # poorer again: the 3 analysed stay
    summary = last_summary(capsys)
    assert summary["kept_previous"] is True and summary["analysed"] == 2 and tree(tmp_path) == before


def test_context_symbols_do_not_count_toward_the_failure_share(tmp_path, monkeypatch, capsys):
    """The share counts the universe's instruments only: a run that lost VIX and the EUR rates, but none of its
    instruments, is published (exit 0) with their reasons in latest.errors."""
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(f"T{i}") for i in range(5)])
    command = ["deep", "--out", str(tmp_path), "--no-refresh", "--workers", "1"]
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    assert jobs.main(command) == 0
    missing = ("^VIX", *jobs.FX_SYMBOLS)

    class Store(a_store_without(*missing)):
        def __init__(self, *_a, **_k):
            self.errors = dict.fromkeys(missing, "Yahoo a refuzat cererea")

    monkeypatch.setattr(jobs, "PriceStore", Store)
    assert jobs.main(command) == 0
    summary = last_summary(capsys)
    assert summary["failed"] == 0 and summary["kept_previous"] is False and summary["analysed"] == 5
    latest = strict_json(tmp_path / "latest.json")
    assert set(latest["errors"]) == set(missing) and latest["fx"] == {"EUR": 1.0}


def workflow_steps(name: str) -> list[str]:
    """The steps of a workflow's job, each as its lines (stripped, the item's "- " dropped, comments left out): the
    workflows are plain YAML, and the engine has no YAML parser among its dependencies."""
    lines = (ROOT / ".github" / "workflows" / name).read_text("utf-8").splitlines()
    at = next(i for i, line in enumerate(lines) if line.strip() == "steps:")
    steps: list[list[str]] = []
    indent = None
    for line in lines[at + 1:]:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        lead = len(line) - len(line.lstrip())
        indent = lead if indent is None else indent
        if lead < indent:
            break
        if lead == indent:
            steps.append([])
            text = text.removeprefix("- ")
        steps[-1].append(text)
    return ["\n".join(step) for step in steps]


def test_the_deep_workflow_keeps_the_price_cache_of_a_failed_scan():
    """`deep` exits with FAILED_EXIT when more than a fifth of the universe failed, so the workflow stops before the
    deploy. What the scan downloaded (5-year histories, yfinance's time zones) must still be saved, or a run Yahoo
    throttled leaves the next one a cold cache and the same throttling. actions/cache saves only after a successful
    job, so the restore and the save are separate steps, the save right after the scan and under !cancelled()."""
    steps = workflow_steps("deep.yml")
    scan = [i for i, s in enumerate(steps) if "python -m trader.jobs deep" in s]
    restore = [i for i, s in enumerate(steps) if s.startswith("uses: actions/cache/restore@v4")]
    save = [i for i, s in enumerate(steps) if s.startswith("uses: actions/cache/save@v4")]
    assert len(scan) == 1 and len(restore) == 1 and restore[0] < scan[0] and save == [scan[0] + 1]
    assert not any("actions/cache@" in s for s in steps)
    for i in restore + save:
        assert "var/cache/daily" in steps[i] and "var/cache/yf" in steps[i], steps[i]
        assert "key: daily-${{ github.run_id }}" in steps[i].splitlines(), steps[i]
    assert "restore-keys: daily-" in steps[restore[0]].splitlines()
    assert "if: ${{ !cancelled() }}" in steps[save[0]].splitlines()
    # a failed scan fails the job, and the deploy and its checks keep the default success(): it is not published
    assert not any(line.startswith(("if:", "continue-on-error:")) for line in steps[scan[0]].splitlines())
    later = steps[save[0] + 1:]
    assert any("wrangler" in s and "pages deploy" in s for s in later)
    assert not any(line.startswith("if:") for s in later for line in s.splitlines())


def test_finished_files_are_copied_across_drives_and_one_that_cannot_be_placed_is_dropped(tmp_path, monkeypatch):
    """A finished file is moved from the run's temporary folder into the output folder: copied when that is on
    another drive; when it cannot be placed at all, the old file goes too and the row says FĂRĂ ANALIZĂ."""
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0"), stock("T1"), stock("T2")])
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    real = fsutil.replace_with_retry

    def move(src, dst, timeout=2.0):
        if Path(src).parent.name == "done" and Path(dst).parent.name == "inst":     # temporary folder -> output
            if Path(dst).stem == "T1":
                raise OSError(errno.EXDEV, "not the same device")
            if Path(dst).stem == "T2":
                raise PermissionError("held by another program")
        return real(src, dst, timeout)

    monkeypatch.setattr(fsutil, "replace_with_retry", move)
    later = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=later)
    latest = strict_json(tmp_path / "latest.json")
    assert strict_json(tmp_path / "inst" / "T1.json")["generated_at"] == "2026-12-09T22:00:00Z"
    assert not (tmp_path / "inst" / "T2.json").exists()
    assert "held by another program" in latest["errors"]["T2"]
    assert {r["s"]: r["v"] for r in latest["instruments"]}["T2"] == "N"


def test_pass_1_works_in_var_tmp_and_a_later_run_sweeps_what_a_killed_run_left(tmp_path, monkeypatch, var_folder):
    """A run killed mid-way (the app closing: TerminateProcess) leaves its temporary folder behind; the next run
    removes such folders once they are hours old, and leaves a run still going alone."""
    root = var_folder / "tmp"
    killed, running = root / "trader-deep-killed", root / "trader-deep-running"
    for folder in (killed, running):
        folder.mkdir(parents=True)
        (folder / "T0.json").write_text("{}", "utf-8")
    hours_ago = time.time() - jobs.STALE_TMP_SECONDS - 60
    os.utime(killed, (hours_ago, hours_ago))
    seen = []
    real = pipeline.pass1

    def spy(inst, df, tmp_dir, **kwargs):
        seen.append(Path(tmp_dir))
        return real(inst, df, tmp_dir, **kwargs)

    monkeypatch.setattr(pipeline, "pass1", spy)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0")])
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    assert [p.parent.resolve() for p in seen] == [root.resolve()] and seen[0].name.startswith(jobs.TMP_PREFIX)
    assert sorted(p.name for p in root.iterdir()) == ["trader-deep-running"]  # the run's own folder is gone too


# ------------------------------------------------------------------------------------------ only closed bars

def moved(df, factor):
    """`df` with its last close `factor` times the close before it (0.95: a 5% fall), the bar's range holding it."""
    df = df.copy()
    at, close = df.index[-1], float(df["close"].iloc[-2]) * factor
    df.loc[at, ["close", "high", "low"]] = [close, max(float(df.loc[at, "high"]), close),
                                            min(float(df.loc[at, "low"]), close)]
    return df


# Tuesday 8 December, still trading at 15:00 UTC: the bar of a US stock, of the crypto's UTC day, of the indices that
# the mood and the market strip read (the S&P 500 falling 5%, VIX doubling) and of a EUR rate (the London day)
FORMING = {"T0": synthetic("T0", end="2026-12-08"), "BTC-USD": synthetic("BTC-USD", end="2026-12-08", days="D"),
           "^GSPC": moved(synthetic("^GSPC", end="2026-12-08"), 0.95),
           "^VIX": moved(synthetic("^VIX", end="2026-12-08"), 2.0),
           "EURUSD=X": moved(synthetic("EURUSD=X", end="2026-12-08"), 1.05)}


def closed_run(tmp_path, monkeypatch, now, frames, name):
    universe = [stock("T0"), Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True)]
    store = type("Store", (SeededStore,), {"frames": frames})
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", store)
    out = tmp_path / name
    jobs.deep("mini", out_dir=out, workers=1, refresh=False, now=now)
    latest = strict_json(out / "latest.json")
    return latest, {s: strict_json(out / "inst" / f"{slug(s)}.json") for s in ("T0", "BTC-USD")}


def without_time(d):
    return {k: v for k, v in d.items() if k != "generated_at"}


def test_the_bar_of_a_session_still_trading_is_left_out(tmp_path, monkeypatch):
    during = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)      # 10:00 in New York: the US session is open
    latest, files = closed_run(tmp_path, monkeypatch, during, FORMING, "during")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert rows["T0"]["d"] == "2026-12-07" and rows["BTC-USD"]["d"] == "2026-12-07"
    # everything, signals and statistics included, is what the closed bars alone give
    closed = {s: df.iloc[:-1] for s, df in FORMING.items()}
    closed_latest, without = closed_run(tmp_path, monkeypatch, during, closed, "closed")
    assert without_time(files["T0"]) == without_time(without["T0"])
    assert without_time(files["BTC-USD"]) == without_time(without["BTC-USD"])
    # so are the mood, the market strip and the EUR rates: a fall in a session still trading is no fall yet
    assert latest["mood"] == closed_latest["mood"] and "S&P 500 −5,0% azi" not in latest["mood"]["drivers"]
    assert latest["markets"] == closed_latest["markets"] and latest["fx"] == closed_latest["fx"]
    after = datetime(2026, 12, 8, 21, 30, tzinfo=timezone.utc)      # 16:30 in New York: the US bar is final
    latest, _ = closed_run(tmp_path, monkeypatch, after, FORMING, "after")
    rows = {r["s"]: r for r in latest["instruments"]}
    assert rows["T0"]["d"] == "2026-12-08" and rows["BTC-USD"]["d"] == "2026-12-07"   # crypto: the UTC day goes on
    assert latest["mood"]["level"] == "PERICOL" and "S&P 500 −5,0% azi" in latest["mood"]["drivers"]
    gspc = {m["s"]: m for m in latest["markets"]}["^GSPC"]
    assert gspc["l"] == output.r6(FORMING["^GSPC"]["close"].iloc[-1]) and gspc["ch"] == pytest.approx(-5.0)
    assert latest["fx"] == closed_latest["fx"]                      # forex: the London day goes on


# --------------------------------------------------------------------------------- the rules of the amendments

def test_volume_is_dropped_for_forex_and_indices(scan):
    assert set(scan.inst("^GSPC")["bars"]["v"]) == {0.0} and set(scan.inst("EURUSD=X")["bars"]["v"]) == {0.0}
    assert min(scan.inst("T0")["bars"]["v"]) > 0 and min(scan.inst("BTC-USD")["bars"]["v"]) > 0
    volume = [s["id"] for s in scan.inst("^GSPC")["signals"] if s["family"] == "volume"]
    assert volume == []


def test_forex_round_numbers_use_big_figures(scan):
    fx = Instrument("EURUSD=X", "EUR/USD", "forex", "FX", "USD", "", False)
    yen = Instrument("USDJPY=X", "USD/JPY", "forex", "FX", "JPY", "", False)
    assert pipeline.round_step(fx, 1.0873) == 0.01
    assert pipeline.round_step(yen, 156.37) == 1.0
    assert pipeline.round_step(stock("T0"), 1.0873) is None
    prior = scan.inst("EURUSD=X")["levels"]["prior"]
    assert prior["round_above"] - prior["round_below"] == pytest.approx(0.01)
    assert prior["round_below"] <= scan.inst("EURUSD=X")["last"] <= prior["round_above"]


def test_statistics_start_where_every_indicator_is_warm(tmp_path):
    assert pipeline.STATS_START == 461                              # the EMA 200's warm-up
    p = pipeline.pass1(stock("T0"), synthetic("T0"), tmp_path)
    assert p.ok and p.last["n_bars"] == 900
    for h in config.HORIZONS:                                       # bars with a forward return, from bar 461 on
        assert p.base[h].n == 900 - pipeline.STATS_START - h
    assert all(rs.n > 0 for rs in p.raw.values())
    short = pipeline.pass1(stock("SHORT"), synthetic("SHORT"), tmp_path)
    assert not short.ok and short.raw == {} and short.active == {} and short.detail_path.exists()


def gapless(symbol, days="D"):
    """Every bar opens exactly at the previous close, as the bars of a market that never closes do."""
    df = synthetic(symbol, days=days)
    df["open"] = df["close"].shift(1).fillna(df["open"])
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    return df


def test_markets_that_never_close_keep_their_candles(tmp_path):
    """An open equal to the previous close is a copied open on a session market (no body: the candle signals are
    off) but the normal case for crypto and forex, so those are evaluated with continuous=True."""
    frame = gapless("BTC-USD")
    crypto = pipeline.pass1(Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True), frame, tmp_path)
    session = pipeline.pass1(stock("T0"), frame, tmp_path)
    assert any(sid.startswith("cdl_") for sid in crypto.last_seen)
    assert not any(sid.startswith("cdl_") for sid in session.last_seen)
    week_days = gapless("EURUSD=X", days="B")                       # forex trades round the clock, Monday to Friday
    forex = pipeline.pass1(a_pair("EURUSD=X", "USD"), week_days, tmp_path)
    assert any(sid.startswith("cdl_") for sid in forex.last_seen)
    assert not any(sid.startswith("cdl_") for sid in pipeline.pass1(stock("T1"), week_days, tmp_path).last_seen)


def test_weekly_bars_are_monday_to_sunday_weeks():
    idx = pd.date_range("2026-11-02", "2026-11-15", freq="D")      # Monday 2 to Sunday 15 November, every day
    x = np.arange(len(idx), dtype=float) + 100
    df = pd.DataFrame({"open": x, "high": x + 1, "low": x - 1, "close": x + 0.5, "volume": 1.0}, index=idx)
    wk = pipeline.weekly_bars(df)
    assert len(wk) == 2
    assert wk["open"].tolist() == [100.0, 107.0] and wk["close"].tolist() == [106.5, 113.5]
    assert wk["volume"].tolist() == [7.0, 7.0]


def test_the_weekly_trend_needs_61_weeks_and_reads_them():
    """trend_state's 60-week warm-up reads 0 on the first 60 weekly bars: the 61st is the first with a trend."""
    df = make_ohlcv(5 * 70, seed=7, drift=0.004, vol=0.008)        # 70 weeks of a steady climb
    assert pipeline.weekly_trend(df) == 1                           # trend_state's default warm-up (200) would say 0
    assert pipeline.weekly_trend(df.iloc[:5 * 61]) == 1
    assert pipeline.weekly_trend(df.iloc[:5 * 60]) == 0
    assert pipeline.weekly_trend(df.iloc[:5 * 59]) == 0
    assert pipeline.WEEKLY_MIN_BARS == 61 and pipeline.WEEKLY_WARMUP == 60


def week_pivots_of(df, first, last):
    week = df.loc[first:last]
    return levels.pivot_points(float(week["high"].max()), float(week["low"].min()), float(week["close"].iloc[-1]))


def test_week_pivots_read_the_last_complete_week():
    us = stock("T0")
    df = synthetic("T0", end="2026-12-24")                          # business days up to Thursday 24 December 2026

    def week(first, last, frame=df):
        return pytest.approx(week_pivots_of(frame, first, last))

    # without the scan's clock: a Friday ends its week, a Wednesday does not
    assert pipeline.week_pivots(us, df.loc[:"2026-12-11"]) == week("2026-12-07", "2026-12-11")
    assert pipeline.week_pivots(us, df.loc[:"2026-12-23"]) == week("2026-12-14", "2026-12-18")
    # Friday 25 December is a holiday: on its evening run, and over the weekend, the week of the 21st is over
    assert pipeline.week_pivots(us, df, now=datetime(2026, 12, 25, 21, 30, tzinfo=timezone.utc)) == \
           week("2026-12-21", "2026-12-24")
    assert pipeline.week_pivots(us, df, now=datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)) == \
           week("2026-12-21", "2026-12-24")
    # on Thursday evening Friday's session is still to come, as far as anyone without a holiday calendar knows
    assert pipeline.week_pivots(us, df, now=datetime(2026, 12, 24, 22, 0, tzinfo=timezone.utc)) == \
           week("2026-12-14", "2026-12-18")
    assert pipeline.week_pivots(us, df) == week("2026-12-14", "2026-12-18")
    # crypto trades on Sunday too: its week ends then
    coin = Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True)
    every_day = synthetic("BTC-USD", end="2026-12-20", days="D")   # up to Sunday 20 December
    assert pipeline.week_pivots(coin, every_day) == week("2026-12-14", "2026-12-20", every_day)
    assert pipeline.week_pivots(coin, every_day.loc[:"2026-12-19"]) == week("2026-12-07", "2026-12-13", every_day)


def test_the_prior_levels_plan_the_next_session_with_the_last_complete_week_and_month(tmp_path):
    """The planning view: the last bar is the previous day and counts in the 52 weeks, while the previous week and
    month, which the page labels "săptămâna trecută", are the last complete ones, the week the pivots come from."""
    df = synthetic("T0")                                            # ends on Monday 7 December 2026
    df.iloc[-1, df.columns.get_loc("high")] = float(df["high"].max()) * 1.05      # a 52-week high on the last bar
    p = pipeline.pass1(stock("T0"), df, tmp_path, now=NOW)
    lv = json.loads(p.detail_path.read_text("utf-8"))["levels"]
    prior, last = lv["prior"], df.iloc[-1]

    def r6(*values):
        return tuple(output.r6(v) for v in values)

    def hlc(first, end):
        period = df.loc[first:end]
        return r6(period["high"].max(), period["low"].min(), period["close"].iloc[-1])

    assert r6(prior["pdh"], prior["pdl"], prior["pdc"]) == r6(last["high"], last["low"], last["close"])
    assert prior["h52"] == output.r6(last["high"])
    assert (prior["pwh"], prior["pwl"], prior["pwc"]) == hlc("2026-11-30", "2026-12-04")
    assert (prior["pmh"], prior["pml"], prior["pmc"]) == hlc("2026-11-01", "2026-11-30")
    assert lv["pivots"] == {k: output.r6(v) for k, v in week_pivots_of(df, "2026-11-30", "2026-12-04").items()}
    # Monday 30 November is November's last session: that evening, November is the previous month
    month_end = df.loc[:"2026-11-30"]
    p = pipeline.pass1(stock("T0"), month_end, tmp_path / "m",
                       now=datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc))
    prior = json.loads(p.detail_path.read_text("utf-8"))["levels"]["prior"]
    assert (prior["pmh"], prior["pml"], prior["pmc"]) == hlc("2026-11-01", "2026-11-30")
    assert (prior["pwh"], prior["pwl"], prior["pwc"]) == hlc("2026-11-23", "2026-11-27")
    friday = df.loc[:"2026-11-27"]
    p = pipeline.pass1(stock("T0"), friday, tmp_path / "f", now=datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc))
    prior = json.loads(p.detail_path.read_text("utf-8"))["levels"]["prior"]
    assert (prior["pmh"], prior["pml"], prior["pmc"]) == hlc("2026-10-01", "2026-10-31")
    assert (prior["pwh"], prior["pwl"], prior["pwc"]) == hlc("2026-11-23", "2026-11-27")


def period_hlc(df, first, last):
    period = df.loc[first:last]
    return tuple(output.r6(v) for v in (period["high"].max(), period["low"].min(), period["close"].iloc[-1]))


def test_a_month_that_ends_on_a_weekend_is_over_on_its_last_weekday(tmp_path):
    """Saturday 31 October 2026: October's last session is Friday the 30th, so that evening's scan plans with October
    as the previous month and the week of the 26th as the previous week, in a full analysis and a chart alike."""
    df = synthetic("T0", end="2026-10-30")
    now = datetime(2026, 10, 30, 21, 30, tzinfo=timezone.utc)       # 17:30 in New York: Friday's bar is final
    for name, run in (("full", pipeline.pass1), ("chart", pipeline.chart_only)):
        p = run(stock("T0"), df, tmp_path / name, now=now)
        prior = json.loads(p.detail_path.read_text("utf-8"))["levels"]["prior"]
        assert (prior["pmh"], prior["pml"], prior["pmc"]) == period_hlc(df, "2026-10-01", "2026-10-30"), name
        assert (prior["pwh"], prior["pwl"], prior["pwc"]) == period_hlc(df, "2026-10-26", "2026-10-30"), name


def test_the_deep_job_hands_its_clock_to_every_file(tmp_path, monkeypatch):
    """The scan's clock reaches pass 1, the chart-only file of a short history and the chart that a failed analysis
    falls back to. On the evening of Friday 25 December 2026, a holiday, the week of the 21st is over: the pivots and
    the previous week are those of 21-24 December (without the clock they would be those of 14-18 December)."""
    frames = {s: synthetic(s, end="2026-12-24") for s in ("T0", "SHORT", "BROKEN")}      # up to Thursday the 24th
    real = pipeline.pass1

    def broken(inst, df, tmp_dir, **kwargs):
        if inst.symbol == "BROKEN":
            raise RuntimeError("a bug in the analysis")
        return real(inst, df, tmp_dir, **kwargs)

    monkeypatch.setattr(pipeline, "pass1", broken)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(s) for s in frames])
    monkeypatch.setattr(jobs, "PriceStore", type("Store", (SeededStore,), {"frames": frames}))
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False,
              now=datetime(2026, 12, 25, 21, 30, tzinfo=timezone.utc))
    latest = strict_json(tmp_path / "latest.json")
    assert {r["s"]: r["v"] for r in latest["instruments"]}["T0"] != "N" and "a bug" in latest["errors"]["BROKEN"]
    for symbol, df in frames.items():
        d = strict_json(tmp_path / "inst" / f"{symbol}.json")
        prior = d["levels"]["prior"]
        assert (prior["pwh"], prior["pwl"], prior["pwc"]) == period_hlc(df, "2026-12-21", "2026-12-24"), symbol
        assert d["levels"]["pivots"] == \
               {k: output.r6(v) for k, v in week_pivots_of(df, "2026-12-21", "2026-12-24").items()}, symbol
    assert len(strict_json(tmp_path / "inst" / "SHORT.json")["bars"]["t"]) == LENGTHS["SHORT"]


def test_liquidity_is_measured_in_euro():
    london = Instrument("X.L", "London", "stock_eu", "LSE", "GBp", "GB", True)
    fx_to_eur = {"EUR": 1.0, "GBP": 1.16, "USD": 0.92}
    assert pipeline.is_liquid(london, 300e6, fx_to_eur)              # 300 M pence = 3,0 M GBP = 3,48 M EUR
    assert not pipeline.is_liquid(london, 150e6, fx_to_eur)          # 1,74 M EUR, under the 2 M EUR of stock_eu
    assert pipeline.is_liquid(london, 150e6, {"EUR": 1.0})           # no GBP rate: not judged
    assert not pipeline.is_liquid(stock("T0"), 4e6, fx_to_eur)       # 3,68 M EUR, under 5 M for US stocks
    assert pipeline.is_liquid(Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True), 0.0, fx_to_eur)
    assert not pipeline.is_liquid(stock("T0"), float("nan"), fx_to_eur)


def hand_pass1(symbol, raw, active=None, inst=None):
    return pipeline.Pass1(
        inst=inst or stock(symbol), ok=True, raw=raw,
        base={10: Baseline(n=500, up=260, down=230, sum_ret=1.0, sumsq_ret=2.0)},
        active=active or {}, support=None, resistance=None, zones_above=[], detail_path=None,
        last={"close": 100.0, "atr": 2.0, "chg_pct": 0.5, "traded_value_med20": 1e9, "weekly_trend": 0,
              "daily_trend": 0, "last_swing_low": None, "n_bars": 900},
        last_seen={sid: 1_764_547_200 for sid, _ in raw})


def test_pass2_shrinks_toward_the_class_pool_without_the_instrument_itself():
    a = hand_pass1("A", {("macd_up", 10): RawStats(n=30, wins=24, sum_ret=0.6, sumsq_ret=0.1, n_thin=8,
                                                   exp_wins=15.0)}, active={"macd_up": 0})
    b = hand_pass1("B", {("macd_up", 10): RawStats(n=50, wins=20, sum_ret=-0.2, sumsq_ret=0.2, n_thin=9,
                                                   exp_wins=25.0)})
    pool = pipeline.pools([a, b])
    assert pool[("stock_us", "macd_up", 10)].n == 80
    _, rows = pipeline.pass2(a, pool, "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    row = next(r for r in rows if r["id"] == "macd_up")
    assert row["stats"] == asdict(shrink(a.raw[("macd_up", 10)], b.raw[("macd_up", 10)], a.base[10], 10, 1))
    assert row["active"] is True and row["last_seen"] == 1_764_547_200
    assert [r["id"] for r in rows] == ["macd_up"]                    # only the signals that fired on this instrument


def test_the_ema_200_signals_do_not_vote_on_a_short_series():
    """The consultant leaves out the EMA 200's signals on a series shorter than EMA200_MIN_BARS: pass 2 must hand
    it the instrument's own number of closed bars."""
    strong = RawStats(n=200, wins=150, sum_ret=8.0, sumsq_ret=0.5, n_thin=30, exp_wins=100.0)
    for n_bars, votes in ((consultant.EMA200_MIN_BARS - 1, False), (consultant.EMA200_MIN_BARS, True)):
        p = hand_pass1("A", {("ema200_up", 10): strong}, active={"ema200_up": 0})
        p.last["n_bars"] = n_bars
        advice, _ = pipeline.pass2(p, pipeline.pools([p]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
        assert ("ema200_up" in {c.signal_id for c in advice.reasons_for}) is votes, n_bars


GOOD = SignalStats(n=40, n_eff=12, win=0.65, win_raw=0.66, base=0.5, edge=0.15, avg_ret=0.01, t=2.5,
                   label="credibil")


def test_a_candle_of_the_bar_before_last_still_counts_and_other_signals_do_not(tmp_path):
    """Candles (and figures) count for 2 bars, the other signals on the last bar only: pass 1 records a signal of
    the bar before last as 1 bar ago, the consultant takes the candle's vote, and the page marks only it active."""
    bars = synthetic("T1")[OHLCV]
    ev = signals.evaluate(signals.build_frame(bars, k=signals.PIVOT_K)[0])
    fired, family = ev.to_numpy(), {s.id: s.family for s in signals.REGISTRY}

    def stopped(t, rule):            # signals that fired on bar t and not on the bar after it
        return [sid for j, sid in enumerate(ev.columns) if fired[t, j] and not fired[t + 1, j] and rule(family[sid])]

    def candle(f):
        return f == "candles"

    def other(f):
        return f not in consultant.RECENT_FAMILIES

    t = max(t for t in range(len(bars) - 1) if stopped(t, candle) and stopped(t, other))
    pattern, plain = stopped(t, candle)[0], stopped(t, other)[0]
    p = pipeline.pass1(stock("T1"), bars.iloc[:t + 2], tmp_path)       # bar t is the one before last
    assert p.active[pattern] == 1 and p.active[plain] == 1
    votes = consultant.contributions(p.active, {pattern: GOOD, plain: GOOD}, signals.BY_ID, "Test",
                                     n_bars=p.last["n_bars"])
    assert [v.signal_id for v in votes] == [pattern]
    rows = {r["id"]: r for r in pipeline.signal_rows(p, {s.id: GOOD for s in signals.REGISTRY}, "Test")}
    assert rows[pattern]["active"] is True and rows[plain]["active"] is False


def test_last_seen_is_the_last_bar_each_signal_fired(tmp_path):
    bars = synthetic("T0")[OHLCV]
    p = pipeline.pass1(stock("T0"), bars, tmp_path)
    ev = signals.evaluate(signals.build_frame(bars, k=signals.PIVOT_K)[0])
    times = output.epoch_seconds(ev.index)
    bars_fired = {sid: np.flatnonzero(ev[sid].to_numpy()) for sid in ev.columns if ev[sid].any()}
    assert p.last_seen == {sid: int(times[at[-1]]) for sid, at in bars_fired.items()}
    assert sum(len(at) > 1 for at in bars_fired.values()) > 50          # most fired more than once


def test_the_file_shows_the_nearest_three_zones_on_each_side_and_pass1_keeps_every_zone_above(tmp_path):
    bars = synthetic("T3")[OHLCV]
    p = pipeline.pass1(stock("T3"), bars, tmp_path)
    frame, pivots = signals.build_frame(bars, k=signals.PIVOT_K)
    close = float(bars["close"].iloc[-1])
    zones = levels.sr_zones(bars, frame["atr14"], pivots)
    below = sorted((z for z in zones if close >= z.mid), key=lambda z: (-z.high, -z.low))     # nearest first
    above = sorted((z for z in zones if close < z.mid), key=lambda z: (z.low, z.high))
    assert len(below) > 3 and len(above) > 3                       # more than the file shows on either side
    shown = json.loads(p.detail_path.read_text("utf-8"))["levels"]["zones"]

    def bounds(zs):
        return sorted((output.r6(z.low), output.r6(z.high)) for z in zs)

    assert sorted((z["lo"], z["hi"]) for z in shown if z["kind"] == "S") == bounds(below[:3])
    assert sorted((z["lo"], z["hi"]) for z in shown if z["kind"] == "R") == bounds(above[:3])
    assert p.zones_above == above                                   # all of them: the plan's second target


def test_the_figures_are_ranked_as_of_the_last_bar(tmp_path, monkeypatch):
    """display_figures(now=last bar): a figure confirmed 10 bars ago is old news, and a figure still forming on the
    same pivots wins its group. Ranked as of the latest bar the figures name (display_figures' default), the old
    confirmation would pass for an active one."""
    bars = synthetic("T0")[OHLCV]
    n = len(bars)
    old = figures.Figure(kind="double_bottom", direction=1, state="confirmed",
                         points=[(n - 60, 90.0), (n - 45, 100.0), (n - 30, 90.2)],
                         neckline=(n - 60, 100.0, n - 10, 100.0), line2=None, target=110.0, confirmed_pos=n - 10,
                         name_ro="Dublu fund")
    forming = figures.Figure(kind="tri_sym", direction=0, state="forming",
                             points=[(n - 50, 98.0), (n - 40, 92.0), (n - 35, 97.0)],
                             neckline=(n - 50, 98.0, n - 35, 97.0), line2=(n - 40, 92.0, n - 35, 93.0), target=None,
                             confirmed_pos=None, name_ro="Triunghi simetric")
    assert [f.kind for f in figures.display_figures([old, forming], n=3)] == ["double_bottom"]
    monkeypatch.setattr(figures, "detect_figures", lambda *a, **k: [old, forming])
    p = pipeline.pass1(stock("T0"), bars, tmp_path)
    assert [f["kind"] for f in json.loads(p.detail_path.read_text("utf-8"))["figures"]] == ["tri_sym"]


def test_a_divergence_is_drawn_only_when_its_signal_fired(tmp_path, monkeypatch):
    """A divergence is drawn only where its signal fired (evaluate's warm-ups and data-quality gates applied): the
    same divergence with its signal gated off is not."""
    bars = synthetic("T0")[OHLCV]
    p = pipeline.pass1(stock("T0"), bars, tmp_path / "plain")
    drawn = json.loads(p.detail_path.read_text("utf-8"))["divergences"]
    assert drawn
    last = drawn[-1]
    known = int(np.flatnonzero(output.epoch_seconds(bars.index) == last["b"][0])[0]) + signals.PIVOT_K
    real = signals.evaluate

    def gated(frame, **kwargs):
        ev = real(frame, **kwargs)
        assert ev[last["kind"]].iat[known]
        ev.iloc[known, ev.columns.get_loc(last["kind"])] = False
        return ev

    monkeypatch.setattr(signals, "evaluate", gated)
    p = pipeline.pass1(stock("T0"), bars, tmp_path / "gated")
    assert last not in json.loads(p.detail_path.read_text("utf-8"))["divergences"]


def test_indicators_are_not_drawn_during_their_warm_up(scan):
    short = scan.inst("SHORT")                                      # 200 bars: under the EMA 200's warm-up
    assert short["overlays"]["ema200"] == [None] * 200
    for values, column in ((short["overlays"]["ema20"], "ema20"), (short["panes"]["rsi"], "rsi14")):
        w = ind.WARMUP[column]
        assert values[:w] == [None] * w and None not in values[w:], column


def test_the_last_swing_low_is_the_latest_known_pivot_low():
    pivots = [Pivot(pos=10, known_pos=15, price=90.0, kind="L"), Pivot(pos=20, known_pos=25, price=95.0, kind="L"),
              Pivot(pos=30, known_pos=35, price=120.0, kind="H"), Pivot(pos=40, known_pos=45, price=97.0, kind="L")]
    assert pipeline.last_swing_low(pivots, 40) == 95.0              # the high is no low, the low at 40 not known yet
    assert pipeline.last_swing_low(pivots, 46) == 97.0
    assert pipeline.last_swing_low(pivots[2:3], 46) is None


def test_a_young_instrument_does_not_deny_the_signals_it_showed(tmp_path):
    """A 300-bar stock is analysed, but none of its bars is in the statistics window (from STATS_START on): its rows
    show the dates its signals fired, so their sentence must not say they never appeared."""
    young = pipeline.pass1(stock("YOUNG"), synthetic("YOUNG", n=300), tmp_path)
    assert young.ok and young.raw == {} and young.last_seen
    _, rows = pipeline.pass2(young, pipeline.pools([young]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    assert rows and {r["stats"]["n"] for r in rows} == {0}
    assert {r["sentence"] for r in rows} == {pipeline.UNMEASURED_RO["short"].format(name="Test YOUNG")}
    assert not any("nu a mai apărut" in r["sentence"] for r in rows)
    grown = pipeline.pass1(stock("T0"), synthetic("T0"), tmp_path)    # a long history keeps the measured sentences
    _, rows = pipeline.pass2(grown, pipeline.pools([grown]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    assert all(r["sentence"].startswith("Pe Test T0, după „") for r in rows if r["stats"]["n"])
    for r in rows:                  # the history is long enough: a signal not measured fired too late or too early
        if not r["stats"]["n"]:
            reason = "recent" if grown.seen_ago[r["id"]] < config.PRIMARY_H else "before"
            assert r["sentence"] == pipeline.UNMEASURED_RO[reason].format(name="Test T0"), r["id"]


def evaluate_forcing(monkeypatch, fires: dict) -> None:
    """signals.evaluate with each signal of `fires` ({signal_id: bar positions}) firing on those bars only, and no
    other signal on the last two bars."""
    real = signals.evaluate

    def forced(frame, **kwargs):
        ev = real(frame, **kwargs)
        ev.iloc[-2:] = False
        for sid, bars in fires.items():
            ev[sid] = False
            ev.iloc[list(bars), ev.columns.get_loc(sid)] = True
        return ev

    monkeypatch.setattr(signals, "evaluate", forced)


def test_a_signal_never_measured_here_says_why_in_its_row_and_among_the_reasons(tmp_path, monkeypatch):
    """validation measures the bars from STATS_START on whose move PRIMARY_H days later is known. On a 900-bar
    history, a signal that fired only in the last 10 bars is not measured yet and one that fired only before
    STATS_START never will be: each says so, not "nu a mai apărut". One that votes through its class pool alone
    gives the advice's reason the sentence of its row."""
    h = config.PRIMARY_H
    evaluate_forcing(monkeypatch, {"macd_up": [-4, -1], "macd_dn": [100]})
    p = pipeline.pass1(stock("T0"), synthetic("T0")[OHLCV], tmp_path)
    assert ("macd_up", h) not in p.raw and ("macd_dn", h) not in p.raw
    assert p.active == {"macd_up": 0} and p.seen_ago["macd_up"] == 0 and p.seen_ago["macd_dn"] == 900 - 101
    # another stock gives the class pool a strong record of macd_up: here it votes with the pool's edge alone
    other = hand_pass1("B", {("macd_up", h): RawStats(n=200, wins=160, sum_ret=8.0, sumsq_ret=0.5, n_thin=30,
                                                      exp_wins=100.0)})
    advice, rows = pipeline.pass2(p, pipeline.pools([p, other]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    rows = {r["id"]: r for r in rows}
    recent = pipeline.UNMEASURED_RO["recent"].format(name="Test T0")
    assert [c.signal_id for c in advice.reasons_for] == ["macd_up"] and advice.reasons_for[0].stats["n"] == 0
    assert advice.reasons_for[0].sentence == rows["macd_up"]["sentence"] == recent
    assert rows["macd_dn"]["sentence"] == pipeline.UNMEASURED_RO["before"].format(name="Test T0")
    assert not any("nu a mai apărut" in r["sentence"] for r in rows.values())


def test_the_reason_a_signal_was_not_measured_follows_validations_window(tmp_path, monkeypatch):
    """At the edges of the window: with STATS_START + PRIMARY_H + 1 bars only the first bar of the window has a
    known move. A signal there is measured; one a bar later is too recent; one a bar earlier came before the
    window. One bar less, and the history is too short for any."""
    h, start = config.PRIMARY_H, pipeline.STATS_START
    evaluate_forcing(monkeypatch, {"macd_up": [start], "macd_dn": [start + 1], "rsi_50_up": [start - 1]})
    n = start + h + 1
    p = pipeline.pass1(stock("T0"), synthetic("T0", n=n)[OHLCV], tmp_path / "edge")
    assert p.raw[("macd_up", h)].n == 1 and ("macd_dn", h) not in p.raw and ("rsi_50_up", h) not in p.raw
    _, rows = pipeline.pass2(p, pipeline.pools([p]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    said = {r["id"]: r["sentence"] for r in rows}
    assert said["macd_up"].startswith("Pe Test T0, după „MACD trece peste linia de semnal”")
    assert said["macd_dn"] == pipeline.UNMEASURED_RO["recent"].format(name="Test T0")
    assert said["rsi_50_up"] == pipeline.UNMEASURED_RO["before"].format(name="Test T0")
    p = pipeline.pass1(stock("T0"), synthetic("T0", n=n - 1)[OHLCV], tmp_path / "short")
    assert not [key for key in p.raw if key[1] == h]                # shorter horizons still have a few
    _, rows = pipeline.pass2(p, pipeline.pools([p]), "LINIȘTE", {"EUR": 1.0, "USD": 0.92})
    assert {r["sentence"] for r in rows} == {pipeline.UNMEASURED_RO["short"].format(name="Test T0")}


def test_top_ranking_keeps_any_class_under_40_percent_of_the_first_ten():
    def entry(symbol, cls, rank):
        return SimpleNamespace(inst=stock(symbol, cls=cls), advice=SimpleNamespace(rank_value=rank, score=80))
    entries = [entry(f"U{i}", "stock_us", 1.0 - i / 100) for i in range(8)]
    entries += [entry(f"E{i}", "etf", 0.5 - i / 100) for i in range(6)]
    entries += [entry(f"C{i}", "crypto", 0.2 - i / 100) for i in range(4)]
    ranked = pipeline.rank_top(entries, key=lambda e: (e.inst, e.advice))
    head = Counter(e.inst.cls for e in ranked[:10])
    assert max(head.values()) <= 4
    assert [e.inst.symbol for e in ranked[:4]] == ["U0", "U1", "U2", "U3"]
    assert [e.inst.symbol for e in ranked] == ["U0", "U1", "U2", "U3", "E0", "E1", "E2", "E3", "C0", "C1",
                                               "U4", "U5", "U6", "U7", "E4", "E5", "C2", "C3"]
    many = [entry(f"S{i:02d}", "stock_us", 1.0 - i / 1000) for i in range(80)]
    assert len(pipeline.rank_top(many, key=lambda e: (e.inst, e.advice))) == config.TOP_N


# ------------------------------------------------------------------------------------------------ market mood

def mood_frames(drops=None, vix=15.0, vix_jump=None, falling=()):
    """Calm markets: the three indices in a steady climb and VIX flat at 15. `drops`: {symbol: the last day's move
    in %}; `vix`: VIX's level on every day; `vix_jump`: VIX's last-day move in %; `falling`: indices in a decline."""
    frames = {}
    for i, sym in enumerate(("^GSPC", "^NDX", "^GDAXI", "DX-Y.NYB", "^TNX", "BTC-USD")):
        frames[sym] = make_ohlcv(400, seed=60 + i, drift=-0.003 if sym in falling else 0.003, vol=0.004)
    for sym, move in (drops or {}).items():
        df = frames[sym]
        df.iloc[-1, df.columns.get_loc("close")] = df["close"].iloc[-2] * (1 + move / 100)
    fear = make_ohlcv(400, seed=70, drift=0.0, vol=0.01, base=vix)
    fear["close"] = vix
    if vix_jump is not None:
        fear.iloc[-1, fear.columns.get_loc("close")] = vix * (1 + vix_jump / 100)
    frames["^VIX"] = fear
    return frames


def test_calm_markets_read_liniste():
    mood = daily.market_mood(mood_frames())
    assert mood["level"] == "LINIȘTE"
    assert mood["text_ro"] and isinstance(mood["drivers"], list)
    assert any(d.startswith("S&P 500 ") and d.endswith(" azi") for d in mood["drivers"])
    assert "VIX 15,0" in mood["drivers"]


@pytest.mark.parametrize("case", [{"drops": {"^GSPC": -2.5}}, {"drops": {"^GDAXI": -3.0}}, {"vix": 31.0},
                                  {"vix_jump": 30.0}])
def test_a_fall_or_fear_reads_pericol(case):
    assert daily.market_mood(mood_frames(**case))["level"] == "PERICOL"


def test_an_index_drop_is_named_in_the_drivers():
    mood = daily.market_mood(mood_frames(drops={"^GSPC": -2.5}))
    assert "S&P 500 −2,5% azi" in mood["drivers"]
    assert "S&P 500" in mood["text_ro"]


@pytest.mark.parametrize("case", [{"vix": 22.0}, {"falling": ("^GDAXI",)}, {"drops": {"^GSPC": -1.5}, "vix": 21.0}])
def test_unease_reads_prudenta(case):
    assert daily.market_mood(mood_frames(**case))["level"] == "PRUDENȚĂ"


def test_a_us_event_today_or_tomorrow_reads_prudenta():
    """The calendar's events_today hold today's and tomorrow's events (the deep scan runs after the US close, for
    the next session), so the text does not pin the event on today."""
    mood = daily.market_mood(mood_frames(), events=["CPI m/m"])
    assert mood["level"] == "PRUDENȚĂ"
    assert mood["text_ro"].startswith("Prudență: azi sau mâine e un eveniment economic important în SUA (CPI m/m)")


def test_the_calendar_and_the_markets_reach_the_mood_and_the_market_strip(tmp_path, monkeypatch):
    """The deep job hands the mood the calendar's US events, and the market strip and the instrument files their
    daily trends (from pass 1 for an instrument of the universe, from the frame for the others)."""
    universe = [stock("T0"), Instrument("^GSPC", "S&P 500", "index", "INDEX", "USD", "US", False)]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", type("Store", (QuickStore,), {"frames": mood_frames()}))
    quiet = jobs.deep("mini", out_dir=tmp_path / "quiet", workers=1, refresh=False, now=NOW)
    busy = jobs.deep("mini", out_dir=tmp_path / "busy", workers=1, refresh=False, now=NOW,
                     calendar={"events_today": {"EUR": ["Decizia BCE"], "USD": ["FOMC"]}})
    assert quiet["mood"] == "LINIȘTE" and busy["mood"] == "PRUDENȚĂ"
    assert "azi sau mâine e un eveniment economic important în SUA (FOMC)" in \
           strict_json(tmp_path / "busy" / "latest.json")["mood"]["text_ro"]
    markets = {m["s"]: m for m in strict_json(tmp_path / "quiet" / "latest.json")["markets"]}
    assert markets["^GSPC"]["tr"] == 1 and markets["^NDX"]["tr"] == 1 and markets["^GDAXI"]["tr"] == 1
    assert strict_json(tmp_path / "quiet" / "inst" / "IDX_GSPC.json")["mtf"]["D"] == 1


def test_without_market_data_the_mood_is_prudenta():
    mood = daily.market_mood({})
    assert mood["level"] == "PRUDENȚĂ" and mood["text_ro"]


# ------------------------------------------------------------------------------- determinism and processes

def test_two_worker_processes_write_the_same_files_as_one(tmp_path, monkeypatch):
    universe = [stock("T0"), stock("T1"), Instrument("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", "", True)]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", SeededStore)
    jobs.deep("mini", out_dir=tmp_path / "one", workers=1, refresh=False, now=NOW, calendar=CALENDAR)
    jobs.deep("mini", out_dir=tmp_path / "two", workers=2, refresh=False, now=NOW, calendar=CALENDAR)
    one = sorted(p.relative_to(tmp_path / "one") for p in (tmp_path / "one").rglob("*.json"))
    two = sorted(p.relative_to(tmp_path / "two") for p in (tmp_path / "two").rglob("*.json"))
    assert one == two and len(one) > 3
    for rel in one:
        assert (tmp_path / "one" / rel).read_bytes() == (tmp_path / "two" / rel).read_bytes(), rel


def test_main_prints_the_summary_as_the_last_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock("T0")])
    monkeypatch.setattr(jobs, "PriceStore", SeededStore)
    assert jobs.main(["deep", "--universe", "mini", "--out", str(tmp_path), "--no-refresh", "--workers", "1"]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    summary = json.loads(last)
    assert summary["instruments"] == 1 and summary["analysed"] == 1 and summary["seconds"] >= 0
    assert summary["failed"] == 0 and summary["kept_previous"] is False
    assert (tmp_path / "latest.json").exists()


def test_the_command_line_runs_offline_and_prints_utf8(tmp_path):
    """`python -m trader.jobs deep --universe mini --out <dir> --no-refresh` on an empty cache: no network, every
    instrument without data, and Romanian text on a pipe that defaults to the Windows code page. With nothing to
    keep, the analysis is written all the same, and the exit code says the data did not update. The job's progress
    lines reach the log (under `-m` the module's own name would be __main__, outside the "trader" loggers)."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env.update(PYTHONPATH=str(ROOT / "engine"), TRADER_VAR=str(tmp_path / "var"))
    out = tmp_path / "data"
    done = subprocess.run([sys.executable, "-m", "trader.jobs", "deep", "--universe", "mini", "--out", str(out),
                           "--no-refresh", "--workers", "1"], env=env, capture_output=True, timeout=300)
    stderr = done.stderr.decode("utf-8", "replace")
    assert done.returncode == jobs.FAILED_EXIT, stderr
    summary = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    assert summary["instruments"] == 40 and summary["analysed"] == 0 and summary["mood"] == "PRUDENȚĂ"
    assert summary["failed"] == 40 and summary["kept_previous"] is False
    latest = strict_json(out / "latest.json")
    assert len(latest["instruments"]) == 40 and len(latest["errors"]) >= 40
    assert (out / "kb" / "registry.json").exists()
    assert "INFO trader.jobs: deep: pass 1 done" in stderr and "__main__" not in stderr


# ------------------------------------------------------------------------------- the score scale: saved totals, rescore

def test_a_full_run_saves_the_totals_of_the_analysed_instruments(tmp_path, monkeypatch, var_folder):
    """`deep --rescore` tunes SCORE_SCALE on what the last full run saved: the pass-2 total of every analysed
    instrument, with its class, tradability and liquidity, and no row for one without an analysis."""
    universe = [stock("T0"), stock("T1"), Instrument("^GSPC", "S&P 500", "index", "INDEX", "USD", "US", False),
                stock("T2"), stock("GONE")]
    monkeypatch.setattr(jobs, "load_universe", lambda mode: universe)
    monkeypatch.setattr(jobs, "PriceStore", a_store_without("GONE"))
    jobs.deep("full", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    saved = strict_json(var_folder / jobs.TOTALS_FILE)
    latest = strict_json(tmp_path / "latest.json")
    shown = {r["s"]: r for r in latest["instruments"]}
    rows = {r["s"]: r for r in saved["rows"]}
    assert saved["generated_at"] == latest["generated_at"] and saved["scale"] == config.SCORE_SCALE
    assert sorted(rows) == ["T0", "T1", "T2", "^GSPC"]                         # GONE has no data, so no row
    assert all(consultant.score_of(r["t"]) == shown[s]["sc"] for s, r in rows.items())     # what the score came from
    assert (rows["T0"]["c"], rows["T0"]["tr"]) == ("stock_us", True) and rows["^GSPC"]["tr"] is False
    assert all(isinstance(r["lq"], bool) for r in rows.values())


def test_only_a_published_full_run_saves_its_totals(tmp_path, monkeypatch, var_folder):
    monkeypatch.setattr(jobs, "load_universe", lambda mode: [stock(f"T{i}") for i in range(5)])
    monkeypatch.setattr(jobs, "PriceStore", QuickStore)
    jobs.deep("mini", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    assert not (var_folder / jobs.TOTALS_FILE).exists()                # a smaller universe would not do to tune on
    jobs.deep("full", out_dir=tmp_path, workers=1, refresh=False, now=NOW)
    before = (var_folder / jobs.TOTALS_FILE).read_bytes()
    assert len(strict_json(var_folder / jobs.TOTALS_FILE)["rows"]) == 5
    monkeypatch.setattr(jobs, "PriceStore", RefusingStore)             # Yahoo refuses everything: the analysis stays
    assert jobs.deep("full", out_dir=tmp_path, workers=1, refresh=False, now=NOW)["kept_previous"] is True
    assert (var_folder / jobs.TOTALS_FILE).read_bytes() == before


def test_rescore_counts_the_verdicts_of_each_scale_and_the_share_of_liquid_tradable_buys():
    def row(total, tradable=True, liquid=True):
        return {"s": "X", "c": "stock_us", "t": total, "tr": tradable, "lq": liquid}

    rows = [row(0.10), row(0.02), row(0.0), row(-0.10), row(0.10, liquid=False), row(0.10, tradable=False),
            row(None)]                                                  # a row without a total is left out
    table = {r["scale"]: r for r in jobs.rescore(rows, (0.03, 0.10))}
    # 0.02 is a buy at 0.03 (score 79) and a wait at 0.10 (score 60); the two buys that are not liquid and tradable
    # are counted as verdicts but not in the share
    assert table[0.03] == {"scale": 0.03, "buy": 4, "wait": 1, "sell": 1, "liquid_tradable": 4, "liquid_buy": 2,
                           "share": 0.5}
    assert table[0.10] == {"scale": 0.10, "buy": 3, "wait": 2, "sell": 1, "liquid_tradable": 4, "liquid_buy": 1,
                           "share": 0.25}
    assert jobs.rescore([], (0.06,)) == [{"scale": 0.06, "buy": 0, "wait": 0, "sell": 0, "liquid_tradable": 0,
                                          "liquid_buy": 0, "share": 0.0}]
    assert jobs.RESCORE_SCALES == (0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.1)


def test_rescore_reads_the_saved_totals_and_downloads_and_analyses_nothing(tmp_path, monkeypatch, capsys, var_folder):
    def refuse(*_a, **_k):
        raise AssertionError("--rescore must not download, analyse or write anything")

    monkeypatch.setattr(jobs, "PriceStore", refuse)
    monkeypatch.setattr(jobs, "load_universe", refuse)
    monkeypatch.setattr(jobs, "deep", refuse)
    command = ["deep", "--rescore", "--out", str(tmp_path / "data")]
    assert jobs.main(command) == jobs.FAILED_EXIT                      # nothing saved yet
    assert "no saved totals" in last_summary(capsys)["error"]
    # 21 instruments, all liquid and tradable: one total far over any scale, one that is a buy up to 0.06 (score 66)
    # and a wait from 0.07 (score 64), and 19 neutral ones: 2/21 = 9.5% up to 0.06, 1/21 = 4.8% from 0.07
    totals = [0.2, 0.02] + [0.0] * 19
    (var_folder / jobs.TOTALS_FILE).write_text(json.dumps({
        "generated_at": "2026-12-08T22:00:00Z", "scale": 0.06,
        "rows": [{"s": f"T{i}", "c": "stock_us", "t": t, "tr": True, "lq": True} for i, t in enumerate(totals)]}),
        "utf-8")
    assert jobs.main(command) == 0
    result = last_summary(capsys)["rescore"]
    assert result["generated_at"] == "2026-12-08T22:00:00Z" and result["scale"] == 0.06 and result["analysed"] == 21
    assert [r["scale"] for r in result["scales"]] == list(jobs.RESCORE_SCALES)
    assert {r["scale"]: r["liquid_buy"] for r in result["scales"]} == {s: 2 if s <= 0.06 else 1
                                                                       for s in jobs.RESCORE_SCALES}
    assert result["in_range"] == [0.03, 0.04, 0.05, 0.06]
    assert not (tmp_path / "data").exists()                            # no output folder was made
    (var_folder / jobs.TOTALS_FILE).write_text("{not json", "utf-8")
    assert jobs.main(command) == jobs.FAILED_EXIT and "no saved totals" in last_summary(capsys)["error"]
