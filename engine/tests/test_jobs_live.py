"""The live jobs (M3 task 9): the radar command, the crypto job, and what the nightly deep job does with the store, the
calendar and Telegram. Nothing here touches the network or Telegram: prices, the calendar, yfinance, the radar module and
the bot are all fakes, and the store is a LocalStore in a temporary folder (or a copy of it that fails on cue).

The deep job's analysis itself is tested in test_pipeline.py; here pass 2 is replaced by a fake that decides the verdicts
(so the picks of each class are known) and records the calendar it was given.
"""
from __future__ import annotations

import json
import re
import sys
import types
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from conftest import make_ohlcv
from trader import config, jobs, notify, paper, pipeline
from trader.consultant import BUY, Advice, Plan
from trader.data import calendar as cal
from trader.data import live as live_data
from trader.data import prices
from trader.store import LocalStore, StoreError
from trader.universe import Instrument
from trader.validation import SignalStats

NOW = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)        # Tuesday, 22:00 in Bucharest: not quiet hours
NIGHT = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)      # 01:30 in Bucharest: quiet hours (00:00 to 07:00)
TODAY = "2026-12-08"                                            # the scan's date: the run's, not the last bar's
LAST_BAR = "2026-12-07"
BASES = {"EURUSD=X": 1.08, "EURGBP=X": 0.86, "EURCHF=X": 0.94, "EURSEK=X": 11.3, "EURPLN=X": 4.25, "EURRON=X": 5.0,
         "EURNOK=X": 11.6, "^VIX": 18.0, "^TNX": 4.2}
BASE_URL = "https://trader-test.pages.dev"


@pytest.fixture(autouse=True)
def var_folder(tmp_path, monkeypatch):
    """The jobs' temporary folders and the laptop store live under config.VAR: a folder of the test's own."""
    monkeypatch.setattr(config, "VAR", tmp_path / "var")
    monkeypatch.setattr(config, "WEB_DATA", tmp_path / "web-data")
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TRADER_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "var"


def last_line(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def stored(store, key):
    return store.get_json(key)


# ------------------------------------------------------------------------------------------------ fakes

def inst(symbol, cls="stock_us", exchange="US", currency="USD", tradable=True):
    return Instrument(symbol, f"Test {symbol}", cls, exchange, currency, "", tradable)


UNIVERSE = [
    inst("US1"), inst("US2"), inst("US3"),
    inst("EU1", "stock_eu", "XETRA", "EUR"), inst("EU2", "stock_eu", "XETRA", "EUR"),
    inst("RO1", "stock_ro", "BVB", "RON"),
    inst("BTC-USD", "crypto", "CRYPTO", "USD"),
    Instrument("^GSPC", "S&P 500", "index", "INDEX", "USD", "US", False),
]
RANK = {"BTC-USD": 6.0, "RO1": 5.0, "EU1": 4.0, "EU2": 3.0, "US1": 2.0, "US2": 1.0}      # the picks, best first; US3 waits
WEEK = [
    {"id": "ff-1", "t": "2026-12-09T13:30:00Z", "title": "CPI m/m", "cur": "USD", "impact": 3, "name_ro": "Inflația în SUA (CPI)"},
    {"id": "ff-2", "t": "2026-12-09T09:00:00Z", "title": "Retail Sales", "cur": "USD", "impact": 2, "name_ro": None},
    {"id": "ff-3", "t": "2026-12-12T13:30:00Z", "title": "Core PPI", "cur": "USD", "impact": 3, "name_ro": None},
    {"id": "ff-4", "t": "2026-12-08T11:00:00Z", "title": "BoE Rate Decision", "cur": "GBP", "impact": 3, "name_ro": None},
]


def bars(symbol, n=300, end=LAST_BAR):
    start = pd.bdate_range(end=end, periods=n)[0]
    return make_ohlcv(n, seed=zlib.crc32(symbol.encode()) % 100_000, vol=0.018, base=BASES.get(symbol, 100.0),
                      start=str(start.date()))


class SeededStore:
    """The price store: 300 deterministic bars a symbol, ending the Monday before the scan (`end`)."""
    missing: frozenset = frozenset()
    end: str = LAST_BAR

    def __init__(self, *_a, **_k):
        self.errors = {}

    def daily(self, symbols, refresh=True):
        return {s: bars(s, end=self.end) for s in symbols if s not in self.missing}


class FakeBot:
    """notify.Telegram without the network: remembers what was sent, and answers ok."""

    def __init__(self, ok=True, configured=True):
        self.sent, self.ok, self.configured = [], ok, configured

    def enabled(self):
        return self.configured

    def send(self, text, silent=False):
        self.sent.append((text, silent))
        return self.ok


class FlakyStore(LocalStore):
    """A LocalStore whose reads and writes of the named keys raise StoreError, as a KV that is down does."""

    def __init__(self, root, bad_reads=(), bad_writes=()):
        super().__init__(root)
        self.bad_reads, self.bad_writes, self.puts, self.gets = set(bad_reads), set(bad_writes), [], []

    def get(self, key):
        self.gets.append(key)
        if key in self.bad_reads:
            self._failed_reads.add(key)
            raise StoreError(f"cannot read {key!r} (a test made it fail)")
        return super().get(key)

    def put(self, key, value):
        if key in self.bad_writes:
            raise StoreError(f"cannot write {key!r} (a test made it fail)")
        self.puts.append(key)
        super().put(key, value)


def fake_pass2(world):
    """Verdicts by RANK (every symbol in it is a buy), plans around the close, and an "earnings" flag when the calendar
    puts the report within a week. Every call is recorded: (symbol, the earnings entry the calendar had for it)."""

    def pass2(p, pool, mood, fx_to_eur, calendar=None, *, scan_date=None):
        symbol = p.inst.symbol
        day, checked = pipeline.earnings_of(calendar, symbol)
        world.pass2_calls.append((symbol, day, checked, calendar))
        flags = []
        if day is not None and (day - scan_date).days <= 7:
            flags = [{"code": "earnings", "text_ro": f"Rezultate financiare în {(day - scan_date).days} zile"}]
        if symbol not in RANK:
            return Advice("AȘTEAPTĂ", 50, "medie", 0.0, [], [], None, None, flags, 0.0, "Fără semnal clar"), []
        close = p.last["close"]
        plan = Plan(close, None, close * 0.95, close * 1.08, close * 1.15, 1.6, 3.0, close * 0.05, p.inst.currency, [])
        return Advice(BUY, 80, "ridicată", 0.1, [], [], plan, None, flags, RANK[symbol], "Semnal de cumpărare"), []

    return pass2


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A deep job with every outside thing faked, and knobs on the SimpleNamespace it returns."""
    w = SimpleNamespace(
        universe=list(UNIVERSE), pass2_calls=[], lookups=[], downloads=[], bot=FakeBot(), out=tmp_path / "out",
        store=LocalStore(config.VAR / "kv"), week=WEEK, eu_dates={"EU1": date(2026, 12, 10)},
        nasdaq={"2026-12-11": [{"symbol": "US1", "name": "Test US1", "time": "time-after-hours", "epsForecast": "$1.20"}]},
        down_days=set(), clock_step=1.0)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: w.universe)
    monkeypatch.setattr(jobs, "PriceStore", SeededStore)
    monkeypatch.setattr(jobs.pipeline, "pass2", fake_pass2(w))

    def nasdaq(url, headers=None):
        day = url.split("date=")[1]
        if day in w.down_days:
            raise OSError(f"Nasdaq is down on {day}")
        return {"data": {"rows": w.nasdaq.get(day)}}

    def next_earnings(symbol, today=None):
        w.lookups.append(symbol)
        return w.eu_dates.get(symbol)

    def download(symbols, start=None, period=None, interval="1d", errors=None, state=None):
        w.downloads.append((list(symbols), period, interval))
        return {s: bars(s) for s in symbols}

    monkeypatch.setattr(cal, "http_get_json", nasdaq)
    monkeypatch.setattr(cal, "fetch_week", lambda *a, **k: list(w.week))
    monkeypatch.setattr(cal, "yf_next_earnings", next_earnings)
    monkeypatch.setattr(prices, "yf_download", download)

    def run(now=NOW, store=None, bot=None, **kwargs):
        ticks = iter(range(1, 10_000))
        live = jobs.Live(store=store or w.store, telegram=w.bot if bot is None else bot, base_url=BASE_URL,
                         clock=lambda: next(ticks) * w.clock_step, **kwargs)
        return jobs.deep("mini", out_dir=w.out, workers=1, now=now, live=live)

    w.run = run
    w.latest = lambda: json.loads((w.out / "latest.json").read_text("utf-8"))
    w.inst = lambda symbol: json.loads((w.out / "inst" / f"{symbol}.json").read_text("utf-8"))
    return w


OWNER = {"v": 1, "settings": {"account": 1000, "currency": "EUR", "risk_pct": 1.0,
                              "alerts": {"telegram": True, "quiet_from": "00:00", "quiet_to": "07:00",
                                         "types": ["entry", "stop", "target", "move", "news", "event", "trend"]}},
         "positions": [{"id": "p1", "symbol": "US3", "entry": 100.0, "qty": 1.0, "date": "2026-12-01", "stop": None}],
         "stars": ["EU2", "GC=F"], "updated_at": "2026-12-08T10:00:00.000Z"}


def owner(**changes):
    doc = json.loads(json.dumps(OWNER))
    for key, value in changes.items():
        if key == "alerts":
            doc["settings"]["alerts"].update(value)
        else:
            doc[key] = value
    return doc


# ------------------------------------------------------------------------------------- the calendar of the deep job

def test_the_calendar_gives_each_us_stock_its_earliest_date_or_a_checked_none(world):
    world.nasdaq = {"2026-12-11": [{"symbol": "US1", "time": "time-after-hours", "epsForecast": None}],
                    "2026-12-22": [{"symbol": "US1", "time": "", "epsForecast": None},
                                   {"symbol": "US2", "time": "", "epsForecast": None}]}
    calendar, problems = jobs.build_calendar(UNIVERSE, NOW)
    assert problems == {}
    assert calendar["earnings"] == {"US1": (date(2026, 12, 11), True), "US2": (date(2026, 12, 22), True),
                                    "US3": (None, True)}               # only US stocks; US3 reports in none of the 28 days
    assert pipeline.earnings_of(calendar, "US3") == (None, True) and pipeline.earnings_of(calendar, "EU1") == (None, False)


def test_a_ticker_is_matched_the_way_nasdaq_and_yahoo_both_spell_it(world):
    world.nasdaq = {"2026-12-10": [{"symbol": "BRK/B", "time": ""}], "2026-12-11": [{"symbol": "bf.b", "time": ""}]}
    calendar, _ = jobs.build_calendar([inst("BRK-B"), inst("BF-B")], NOW)
    assert calendar["earnings"] == {"BRK-B": (date(2026, 12, 10), True), "BF-B": (date(2026, 12, 11), True)}


def test_the_earnings_window_is_28_days_and_the_weekdays_only(world, monkeypatch):
    asked = []
    real = cal.earnings_window
    monkeypatch.setattr(cal, "earnings_window", lambda days=14, fetch=None, today=None: (asked.append((days, today)), real(days, fetch, today))[1])
    jobs.build_calendar(UNIVERSE, NOW)
    assert asked == [(28, NOW.date())]


@pytest.mark.parametrize("down", [{"2026-12-10"}, {"2026-12-09", "2026-12-10"}, {f"2026-12-{d:02d}" for d in range(8, 32)}])
def test_a_window_with_a_failed_day_is_no_answer_and_every_us_stock_stays_unchecked(world, down):
    """earnings_window skips a day it cannot fetch without a word. US1 reports on the 11th, a day that did come back, but
    the 10th did not: a stock reporting on the 10th would look like one with no report in 28 days."""
    world.down_days = down
    calendar, problems = jobs.build_calendar(UNIVERSE, NOW)
    assert calendar["earnings"] == {} and problems == {"earnings": jobs.EARNINGS_FAILED}
    assert pipeline.earnings_of(calendar, "US1") == (None, False)


def test_an_empty_window_is_a_failure_too(world):
    world.nasdaq = {}
    assert jobs.build_calendar(UNIVERSE, NOW)[1] == {"earnings": jobs.EARNINGS_FAILED}


def test_the_events_are_the_impact_3_ones_of_today_and_tomorrow_in_bucharest(world):
    world.nasdaq = {"2026-12-11": [{"symbol": "US1"}]}
    calendar, problems = jobs.build_calendar(UNIVERSE, NOW)
    assert problems == {}
    assert calendar["events_today"] == {"USD": ["Inflația în SUA (CPI)"], "GBP": ["BoE Rate Decision"]}     # Romanian name, else the feed's
    late = datetime(2026, 12, 8, 22, 30, tzinfo=timezone.utc)                 # 00:30 on the 9th in Bucharest: today is the 9th
    calendar, _ = jobs.build_calendar(UNIVERSE, late)
    assert calendar["events_today"] == {"USD": ["Inflația în SUA (CPI)"]}      # the 8th is over; the 10th has none; the 12th is far


def test_without_events_the_macro_problem_is_recorded_and_no_title_is_invented(world):
    world.week = []
    calendar, problems = jobs.build_calendar(UNIVERSE, NOW)
    assert problems == {"macro": jobs.MACRO_FAILED} and calendar["events_today"] == {}


def test_a_universe_without_us_stocks_reads_the_events_only(world, monkeypatch):
    monkeypatch.setattr(cal, "earnings_window", lambda *a, **k: pytest.fail("no US stock, no Nasdaq calendar"))
    calendar, problems = jobs.build_calendar([inst("BTC-USD", "crypto"), inst("EU1", "stock_eu")], NOW)
    assert problems == {} and calendar["earnings"] == {} and "USD" in calendar["events_today"]


# ---------------------------------------------------------------------------------------- the nightly deep job

def test_the_nightly_run_gives_pass_2_the_calendar_and_asks_yfinance_for_the_eu_picks(world):
    summary = world.run()
    by_symbol = {}
    for symbol, day, checked, calendar in world.pass2_calls:
        by_symbol.setdefault(symbol, []).append((day, checked))
    assert by_symbol["US1"] == [(date(2026, 12, 11), True)]                    # Nasdaq's date, from the 28-day window
    assert by_symbol["US2"] == [(None, True)] and by_symbol["US3"] == [(None, True)]
    assert by_symbol["BTC-USD"] == [(None, False)] and by_symbol["RO1"] == [(None, False)]      # nothing covers them
    assert by_symbol["EU1"] == [(None, False), (date(2026, 12, 10), True)]    # asked after the ranking, pass 2 run again
    assert by_symbol["EU2"] == [(None, False)]                                 # yfinance knew none: it stays unchecked
    assert world.lookups == ["EU1", "EU2"]                                     # the stock_eu rows of the top, no others
    assert all(c["events_today"] == {"USD": ["Inflația în SUA (CPI)"], "GBP": ["BoE Rate Decision"]}
               for _s, _d, _c, c in world.pass2_calls)
    eu1 = world.inst("EU1")
    assert (eu1["earnings_date"], eu1["earnings_checked"]) == ("2026-12-10", True)      # the file agrees with the calendar
    assert [f["code"] for f in eu1["advice"]["risk_flags"]] == ["earnings"]               # ... and with the flag
    top = {row["s"]: row for row in world.latest()["top"]}
    assert (top["EU1"]["ed"], top["EU1"]["ek"], top["EU1"]["flags"]) == ("2026-12-10", True, ["earnings"])
    assert (top["US1"]["ed"], top["US1"]["ek"]) == ("2026-12-11", True) and top["EU2"]["ek"] is False
    assert world.latest()["mood"]["level"] != "LINIȘTE" and "Inflația în SUA (CPI)" in world.latest()["mood"]["text_ro"]
    assert world.latest()["errors"] == {} and summary["errors"] == 0 and (world.out / "kb" / "execution.json").exists()
    markets = {m["s"]: m["n"] for m in world.latest()["markets"]}                      # the EU re-run leaves the strip alone
    assert list(markets) == list(jobs.MARKET_SYMBOLS) and markets["^GSPC"] == "S&P 500"


def test_the_eu_lookups_share_a_budget_of_60_seconds(world):
    """The clock moves 1 s a call here and the budget is 1.5 s: the second lookup finds it spent."""
    summary = world.run(eu_budget_s=1.5)
    assert world.lookups == ["EU1"]
    assert [c[1:3] for c in world.pass2_calls if c[0] == "EU1"] == [(None, False), (date(2026, 12, 10), True)]
    assert [c[1:3] for c in world.pass2_calls if c[0] == "EU2"] == [(None, False)]
    assert jobs.EU_EARNINGS_BUDGET_S == 60.0 and summary["live"]["plans"] > 0


def test_no_eu_pick_in_the_top_means_no_lookup(world):
    world.universe = [i for i in UNIVERSE if i.cls != "stock_eu"]
    world.run()
    assert world.lookups == []


def test_a_failed_calendar_is_recorded_and_the_analysis_files_are_still_written(world):
    world.down_days = {f"2026-12-{d:02d}" for d in range(8, 32)}
    world.week = []
    summary = world.run()
    latest = world.latest()
    assert latest["errors"] == {"earnings": jobs.EARNINGS_FAILED, "macro": jobs.MACRO_FAILED}
    assert (world.out / "inst" / "US1.json").exists() and latest["counts"]["analysed"] == len(UNIVERSE)
    us1 = world.inst("US1")
    assert (us1["earnings_date"], us1["earnings_checked"]) == (None, False)    # unchecked, never "no earnings"
    assert world.inst("EU1")["earnings_checked"] is True                       # yfinance still answered
    assert summary["failed"] == 0 and summary["errors"] == 2                   # not instruments: the run is not "failed"
    assert world.bot.sent                                                      # and the summary still went out


def test_a_run_with_a_given_calendar_does_not_read_one(world, monkeypatch):
    monkeypatch.setattr(cal, "fetch_week", lambda *a, **k: pytest.fail("the caller gave the calendar"))
    given = {"earnings": {"US2": (date(2026, 12, 9), True)}, "events_today": {}}
    live = jobs.Live(store=world.store, telegram=world.bot, eu_budget_s=60.0)
    jobs.deep("mini", out_dir=world.out, workers=1, now=NOW, calendar=given, live=live)
    assert [c[1:3] for c in world.pass2_calls if c[0] == "US2"] == [(date(2026, 12, 9), True)]
    assert given == {"earnings": {"US2": (date(2026, 12, 9), True)}, "events_today": {}}        # not changed by the EU dates
    assert [c[1:3] for c in world.pass2_calls if c[0] == "EU1"][-1] == (date(2026, 12, 10), True)


# ----------------------------------------------------------------------- scan:plans, the paper ledger, scorecard.json

def test_scan_plans_holds_the_top_the_key_markets_and_what_the_owner_and_the_ledger_hold(world, monkeypatch):
    rates = {"cdl_hammer": {"stock_us": {"n": 412, "n_thin": 160, "win": 0.56, "base": 0.53, "edge": 0.03, "label": "slab"}}}
    monkeypatch.setattr(jobs.pipeline, "class_stats", lambda pool, base_pool, *a, **k: rates)
    world.store.put_json("state:owner", owner())
    world.run()
    plans = stored(world.store, "scan:plans")
    latest = world.latest()
    assert set(plans) == {"date", "top", "plans", "stats"}                       # the Task 9 shape, and the class statistics
    assert plans["stats"] == json.loads((world.out / "kb" / "stats.json").read_text("utf-8")) == rates   # = kb/stats.json
    assert plans["date"] == TODAY
    assert plans["top"] == latest["top"] and [r["s"] for r in plans["top"]] == ["BTC-USD", "RO1", "EU1", "EU2", "US1", "US2"]
    # the top, the market strip's symbols that were analysed (^GSPC), the owner's position (US3) and stars (EU2; GC=F has no file)
    assert sorted(plans["plans"]) == ["BTC-USD", "EU1", "EU2", "RO1", "US1", "US2", "US3", "^GSPC"]
    row = plans["plans"]["EU1"]
    assert set(row) == {"s", "n", "c", "cur", "plan", "atr", "last", "prev_close", "verdict", "conf", "zones", "sc", "stats"}
    doc = world.inst("EU1")
    assert row["sc"] == doc["advice"]["score"] and isinstance(row["stats"], dict)          # the nightly score, the statistics
    assert (row["s"], row["n"], row["c"], row["cur"]) == ("EU1", "Test EU1", "stock_eu", "EUR")
    assert row["verdict"] == "CUMPĂRĂ" and row["conf"] == "ridicată"       # spelled as positions.advise_position reads them
    assert row["plan"] == {"e": doc["advice"]["plan"]["entry"], "ea": None, "s": doc["advice"]["plan"]["stop"],
                           "t1": doc["advice"]["plan"]["t1"], "t2": doc["advice"]["plan"]["t2"]}
    assert (row["atr"], row["last"]) == (doc["atr"], doc["last"]) and row["prev_close"] == doc["bars"]["c"][-2]
    assert row["zones"] == doc["levels"]["zones"]
    waiting = plans["plans"]["US3"]
    assert (waiting["verdict"], waiting["conf"], waiting["plan"]) == ("AȘTEAPTĂ", "medie", None)
    assert plans["plans"]["^GSPC"]["plan"] is None


def test_the_ledger_queues_the_picks_on_the_runs_date_and_is_updated_with_that_date(world, monkeypatch):
    log, real_queue, real_update = [], paper.queue_picks, paper.update_daily
    monkeypatch.setattr(paper, "queue_picks", lambda ledger, top, scan_date, *a, **k: (log.append(("queue", scan_date, [r["s"] for r in top])), real_queue(ledger, top, scan_date, *a, **k))[1])
    monkeypatch.setattr(paper, "update_daily", lambda ledger, b, verdicts, today, **k: (log.append(("update", today, k["now"], k["data_ok"], sorted(b), verdicts["BTC-USD"])), real_update(ledger, b, verdicts, today, **k))[1])
    world.run()
    pending = ["BTC-USD", "RO1", "EU1", "EU2", "US1"]                                           # 5 picks a night, the best first
    assert log == [("queue", TODAY, pending + ["US2"]), ("update", TODAY, NOW, True, sorted(pending), "B")]
    ledger = stored(world.store, paper.LEDGER_KEY)
    assert [p["symbol"] for p in ledger["pending"]] == pending
    assert {p["scan_date"] for p in ledger["pending"]} == {TODAY} != {LAST_BAR}               # never the last bar's date
    assert [e[0] for e in ledger["equity"]] == [TODAY]
    assert world.downloads == [(sorted(pending), "6mo", "1d")]                                  # the ledger's symbols, as given


def test_the_ledger_sees_the_bars_as_the_source_gave_them_not_the_repaired_ones(world, monkeypatch):
    """PriceStore repairs rows (paper.py: Contracts with the callers); the ledger's bars come from the downloader."""
    seen = {}
    real = paper.update_daily

    def spy(ledger, b, verdicts, today, **kw):
        seen.update(b)
        return real(ledger, b, verdicts, today, **kw)

    monkeypatch.setattr(paper, "update_daily", spy)
    broken = bars("US1")
    broken.iloc[-1, broken.columns.get_loc("open")] = float("nan")
    monkeypatch.setattr(prices, "yf_download", lambda symbols, **kw: {"US1": broken} if "US1" in symbols else {})
    world.run()
    assert list(seen) == ["US1"] and pd.isna(seen["US1"]["open"].iloc[-1])


def data_ok_of(monkeypatch):
    """The data_ok that paper.update_daily is given, of each run."""
    seen, real = [], paper.update_daily
    monkeypatch.setattr(paper, "update_daily", lambda ledger, b, v, today, **k: (seen.append(k["data_ok"]), real(ledger, b, v, today, **k))[1])
    return seen


def test_a_bad_price_day_for_the_ledgers_own_symbols_is_not_a_reason_to_close_a_trade(world, monkeypatch):
    seen = data_ok_of(monkeypatch)
    monkeypatch.setattr(prices, "yf_download", lambda symbols, **kw: {})                   # Yahoo gave none of the 5
    world.run()
    assert seen == [False]
    monkeypatch.setattr(prices, "yf_download", lambda symbols, **kw: {s: bars(s) for s in symbols[:3]})    # 3 of 5: more than half
    world.run()
    assert seen == [False, True]


def test_data_ok_means_at_least_half_of_the_runs_price_fetches_were_fresh(world, monkeypatch):
    seen = data_ok_of(monkeypatch)

    class Stale(SeededStore):
        extra = 0                                         # symbols past half of the run that failed to refresh

        def daily(self, symbols, refresh=True):
            out = super().daily(symbols, refresh)
            self.errors = {s: "Yahoo nu a răspuns" for s in list(symbols)[-(len(symbols) // 2 + self.extra):]}   # market context only
            return out

    monkeypatch.setattr(jobs, "PriceStore", Stale)
    world.run()
    Stale.extra = 1
    world.run()
    assert seen == [True, False]


def test_the_scorecard_file_has_trades_avg_r_and_by_class_next_to_the_benchmark(world):
    world.run()
    card = json.loads((world.out / "scorecard.json").read_text("utf-8"))
    assert card["schema"] == 1 and card["generated_at"] == "2026-12-08T20:00:00Z"
    for key in ("trades", "avg_r", "by_class", "win_rate", "equity", "bench", "recent", "skipped", "short_term"):
        assert key in card, key
    assert card["trades"] == 0 and card["avg_r"] is None and card["by_class"] == {} and card["open"] == 0
    assert card["equity"] == [[TODAY, 10000.0]] and card["bench"] == [[TODAY, 10000.0]]    # ^GSPC rebased at the first date


def test_an_existing_ledger_is_carried_on_not_restarted(world):
    ledger = paper.new_ledger()
    ledger["capital"] = 12345.0
    world.store.put_json(paper.LEDGER_KEY, ledger)
    world.run()
    saved = stored(world.store, paper.LEDGER_KEY)
    assert saved["capital"] == 12345.0 and len(saved["pending"]) == 5
    world.run()                                                  # the same night again: nothing more is queued
    assert len(stored(world.store, paper.LEDGER_KEY)["pending"]) == 5


def test_paper_events_reach_the_feed_capped_at_important_and_detected_now(world, monkeypatch):
    split = {"id": "paper:US1:2026-12-01:split_check:2026-12-08", "type": "split_check", "symbol": "US1", "name": "Test US1",
             "t": "2026-12-08", "severity": "urgent", "title_ro": "Paper trading: US1 – Posibil split - verifică manual",
             "text_ro": "…", "link": "#/scor", "px": 12.5}
    closed = {"id": "paper:US2:2026-12-01:closed", "type": "closed", "symbol": "US2", "name": "Test US2",
              "t": "2026-12-08T14:45:00Z", "severity": "important", "title_ro": "Paper trading: US2 închis", "text_ro": "…",
              "link": "#/scor"}
    monkeypatch.setattr(paper, "update_daily", lambda *a, **k: [dict(split), dict(closed)])
    older = {"id": "NVDA:entry:2026-12-08", "t": "2026-12-08T14:45:00Z", "type": "entry", "symbol": "NVDA", "severity": "important"}
    stale_copy = {**split, "t": "2026-12-07T20:00:00Z", "severity": "important"}
    world.store.put_json("live:bundle", {"schema": 1, "updated_at": "2026-12-08T19:52:00Z", "radar": [older, stale_copy],
                                         "market": [{"s": "^GSPC"}], "meta": {"radar_ok_at": "2026-12-08T19:52:00Z", "seen": {"a": "b"}}})
    summary = world.run()
    bundle = stored(world.store, "live:bundle")
    assert summary["live"]["feed"] == 2
    assert [e["id"] for e in bundle["radar"]] == [older["id"], split["id"], closed["id"]]      # the same id replaced, not repeated
    fed_split, fed_closed = bundle["radar"][1:]
    assert (fed_split["severity"], fed_split["t"]) == ("important", "2026-12-08T20:00:00Z")      # never urgent; found now
    assert (fed_closed["severity"], fed_closed["t"]) == ("important", "2026-12-08T14:45:00Z")
    assert fed_split["held"] is False and fed_split["starred"] is False and fed_split["px"] == 12.5
    assert bundle["updated_at"] == "2026-12-08T19:52:00Z" and bundle["market"] == [{"s": "^GSPC"}]    # the radar's own fields stay
    assert bundle["meta"] == {"radar_ok_at": "2026-12-08T19:52:00Z", "seen": {"a": "b"}}
    world.run()
    assert [e["id"] for e in stored(world.store, "live:bundle")["radar"]] == [older["id"], split["id"], closed["id"]]


def test_the_feed_keeps_the_newest_300_and_a_missing_bundle_is_made(world, monkeypatch):
    events = [{"id": f"e{i}", "type": "closed", "symbol": "US1", "t": "2026-12-08T10:00:00Z", "severity": "info"} for i in range(5)]
    monkeypatch.setattr(paper, "update_daily", lambda *a, **k: events)
    world.run()                                                  # no bundle yet: one with just these events
    bundle = stored(world.store, "live:bundle")
    assert [e["id"] for e in bundle["radar"]] == [f"e{i}" for i in range(5)] and bundle["schema"] == 1
    assert bundle["market"] == bundle["news"] == bundle["calendar"] == bundle["earnings"] == [] and bundle["meta"] == {}
    old = [{"id": f"old{i}", "t": f"2026-12-0{1 + i % 7}T10:00:00Z", "severity": "info"} for i in range(400)]
    world.store.put_json("live:bundle", {"schema": 1, "radar": old, "meta": {}})
    world.run()
    radar = stored(world.store, "live:bundle")["radar"]
    assert len(radar) == jobs.FEED_MAX == 300 and {f"e{i}" for i in range(5)} <= {e["id"] for e in radar}   # the new ones stay
    kept = [e["t"][:10] for e in radar if e["id"].startswith("old")]
    assert "2026-12-01" not in kept and kept.count("2026-12-07") == sum(e["t"].startswith("2026-12-07") for e in old)   # the oldest go


def test_a_bundle_that_cannot_be_read_is_not_written_and_the_failure_is_recorded(world, monkeypatch):
    monkeypatch.setattr(paper, "update_daily", lambda *a, **k: [{"id": "e1", "type": "closed", "symbol": "US1", "t": "2026-12-08", "severity": "info"}])
    world.store.put_json("live:bundle", {"schema": 1, "radar": [{"id": "keep-me"}], "meta": {"seen": {"x": "y"}}})
    before = (config.VAR / "kv" / "live__bundle.json").read_bytes()
    store = FlakyStore(config.VAR / "kv", bad_reads={"live:bundle"})
    summary = world.run(store=store)
    assert "live:bundle" not in store.puts and "live:bundle" in world.latest()["errors"]
    assert (config.VAR / "kv" / "live__bundle.json").read_bytes() == before                  # byte for byte
    assert summary["live"]["feed"] == 0 and paper.LEDGER_KEY in store.puts          # the other steps went on


# ------------------------------------------------------------------------------------------- Telegram, the summary

def test_the_summary_goes_out_with_a_note_after_the_crypto_and_ro_picks(world):
    world.store.put_json("state:owner", owner())
    summary = world.run()
    [(text, silent)] = world.bot.sent
    assert silent is False and summary["live"]["telegram"] == "sent"
    assert "<b>Test BTC-USD (BTC-USD)</b> (la XTB: doar CFD) · scor 80/100" in text
    assert "<b>Test RO1 (RO1)</b> (nu la XTB) · scor 80/100" in text
    assert "<b>Test EU1 (EU1)</b> · scor 80/100" in text                        # a share XTB offers: no note
    assert "risc/câștig 1:1,6" in text and "câștig/risc" not in text
    assert f'<a href="{BASE_URL}/">Deschide în TRADER</a>' in text
    assert text.index("BTC-USD") < text.index("RO1") < text.index("EU1")


def test_the_summary_is_silent_in_the_owners_quiet_hours(world):
    world.store.put_json("state:owner", owner(alerts={"quiet_from": "22:00", "quiet_to": "23:00"}))
    assert world.run()["live"]["telegram"] == "silent" and world.bot.sent[0][1] is True     # 22:00 local is in 22:00-23:00
    world.bot.sent.clear()
    world.store.put_json("state:owner", owner(alerts={"quiet_from": "00:00", "quiet_to": "07:00"}))
    assert world.run(now=NOW)["live"]["telegram"] == "sent" and world.bot.sent[0][1] is False
    world.bot.sent.clear()
    assert world.run(now=NIGHT)["live"]["telegram"] == "silent" and world.bot.sent[0][1] is True     # 01:30, by notify.quiet_now


def test_no_summary_when_the_owner_switched_telegram_off(world):
    world.store.put_json("state:owner", owner(alerts={"telegram": False}))
    summary = world.run()
    assert world.bot.sent == [] and summary["live"]["telegram"] == "off" and world.latest()["errors"] == {}
    assert (world.out / "latest.json").exists() and stored(world.store, "scan:plans")["top"]       # everything else went on


def test_an_owner_who_never_saved_gets_the_default_settings_and_the_summary(world):
    assert stored(world.store, "state:owner") is None
    assert world.run()["live"]["telegram"] == "sent"
    world.bot.sent.clear()
    world.store.put_json("state:owner", {"v": 1, "settings": {"account": 500}, "positions": [], "stars": []})       # no alerts key
    assert world.run()["live"]["telegram"] == "sent"


def test_a_bot_that_is_not_configured_is_no_error(world):
    summary = world.run(bot=FakeBot(configured=False))
    assert summary["live"]["telegram"] == "no_bot" and world.latest()["errors"] == {} and world.bot.sent == []


def test_a_summary_telegram_refuses_is_recorded_and_nothing_else_is_lost(world):
    summary = world.run(bot=FakeBot(ok=False))
    assert summary["live"]["telegram"] == "failed"
    assert world.latest()["errors"] == {"telegram": "mesajul zilnic nu a putut fi trimis pe Telegram"}
    assert (world.out / "latest.json").exists() and stored(world.store, paper.LEDGER_KEY)["pending"] and (world.out / "scorecard.json").exists()


def test_a_bot_that_raises_is_recorded_too(world):
    class Exploding(FakeBot):
        def send(self, text, silent=False):
            raise RuntimeError("the network is gone")

    summary = world.run(bot=Exploding())
    assert summary["live"]["telegram"] == "failed" and "RuntimeError: the network is gone" in world.latest()["errors"]["telegram"]


def test_the_summary_texts_follow_the_house_rules():
    top = [{"s": "BTC-USD", "n": "Bitcoin", "c": "crypto", "cur": "USD", "v": "B", "sc": 80, "rr": 2.2,
            "plan": {"e": 100.0, "s": 95.0, "t1": 110.0}}]
    plain = notify.format_daily_summary({"top": top}, BASE_URL)
    noted = notify.format_daily_summary({"top": top}, BASE_URL, suffixes={"BTC-USD": "(la XTB: doar CFD)", "OTHER": "x"})
    assert "<b>Bitcoin (BTC-USD)</b> · scor 80/100" in plain and "(la XTB" not in plain
    assert "<b>Bitcoin (BTC-USD)</b> (la XTB: doar CFD) · scor 80/100" in noted and "x" not in noted.split("scor")[1]
    assert notify.format_daily_summary({"top": top}, BASE_URL, suffixes="nonsense") == plain
    assert jobs.SUMMARY_NOTES == {"crypto": "(la XTB: doar CFD)", "stock_ro": "(nu la XTB)"}


CEDILLA = "".join(chr(code) for code in (0x15F, 0x163, 0x15E, 0x162))       # the wrong s and t, with a cedilla


def test_romanian_texts_use_comma_below_diacritics_and_risc_before_castig():
    """ș and ț (U+0219, U+021B), never the cedilla forms (U+015F, U+0163); "risc/câștig", never "câștig/risc"."""
    here = Path(jobs.__file__).parent
    sources = [here / "jobs.py", here / "serve.py", here / "notify.py", here / "data" / "live.py"]
    for path in sources + [Path(__file__)]:
        assert not any(c in path.read_text("utf-8") for c in CEDILLA), path.name
    for path in sources:
        assert "câștig/risc" not in path.read_text("utf-8"), path.name


# ---------------------------------------------------------------- reads and writes of the store that fail (binding rules)

def snapshot(store, *keys):
    return {key: store.get(key) for key in keys}


def test_a_ledger_that_cannot_be_read_is_never_rewritten_and_the_paper_step_is_skipped(world):
    world.store.put_json(paper.LEDGER_KEY, {**paper.new_ledger(), "capital": 777.0})
    before = (config.VAR / "kv" / "paper__ledger.json").read_bytes()
    store = FlakyStore(config.VAR / "kv", bad_reads={paper.LEDGER_KEY})
    summary = world.run(store=store)
    assert (config.VAR / "kv" / "paper__ledger.json").read_bytes() == before                  # byte for byte
    assert paper.LEDGER_KEY not in store.puts and world.downloads == []                         # not even the bars were fetched
    assert summary["live"]["paper"] is None and summary["live"]["scorecard"] is False
    assert not (world.out / "scorecard.json").exists() and "paper:ledger" in world.latest()["errors"]
    assert "scan:plans" in store.puts and world.bot.sent and (world.out / "latest.json").exists()    # the rest went on


def test_an_owner_state_that_cannot_be_read_sends_no_message_and_is_not_defaulted(world):
    world.store.put_json("state:owner", owner())
    before = (config.VAR / "kv" / "state__owner.json").read_bytes()
    store = FlakyStore(config.VAR / "kv", bad_reads={"state:owner"})
    summary = world.run(store=store)
    assert world.bot.sent == [] and summary["live"]["telegram"] == "unknown_settings"           # its alert settings are unknown
    assert "state:owner" in world.latest()["errors"] and "state:owner" not in store.puts
    assert (config.VAR / "kv" / "state__owner.json").read_bytes() == before
    plans = stored(world.store, "scan:plans")["plans"]
    assert "US3" not in plans and "BTC-USD" in plans                                            # the owner's symbols are unknown too


def test_a_stored_value_that_is_no_object_is_not_trusted_either(world):
    (config.VAR / "kv").mkdir(parents=True, exist_ok=True)
    (config.VAR / "kv" / "paper__ledger.json").write_text("[1, 2]", "utf-8")
    world.run()
    assert (config.VAR / "kv" / "paper__ledger.json").read_text("utf-8") == "[1, 2]"
    assert world.latest()["errors"]["paper:ledger"] == "valoarea din magazin nu este un obiect JSON"


@pytest.mark.parametrize("key, other", [("scan:plans", "paper:ledger"), ("paper:ledger", "scan:plans")])
def test_a_write_that_fails_is_recorded_and_the_other_steps_and_all_the_files_still_happen(world, key, other):
    store = FlakyStore(config.VAR / "kv", bad_writes={key})
    summary = world.run(store=store)
    assert key in world.latest()["errors"] and other in store.puts
    assert (world.out / "latest.json").exists() and (world.out / "inst" / "US1.json").exists()
    assert summary["failed"] == 0 and world.bot.sent and summary["live"]["telegram"] == "sent"
    assert (world.out / "scorecard.json").exists() == (key != "paper:ledger")                # no card for an unsaved ledger


def test_a_run_over_the_failure_share_does_nothing_live(world, monkeypatch):
    monkeypatch.setattr(SeededStore, "missing", frozenset(s.symbol for s in UNIVERSE[:4]))
    summary = world.run()
    assert summary["failed"] == 4 and jobs.too_many_failures(4, len(UNIVERSE))
    assert summary["live"] == {"skipped": "prea multe instrumente fără date"}
    assert world.bot.sent == [] and world.downloads == [] and not list((config.VAR / "kv").glob("*.json"))
    assert not (world.out / "scorecard.json").exists()


# ----------------------------------------------------------------------------------------------- the command line

def test_the_deep_command_runs_the_live_steps_unless_it_is_offline(world, monkeypatch, capsys):
    monkeypatch.setattr(jobs.notify.Telegram, "from_env", classmethod(lambda cls, var_dir=None: world.bot))
    monkeypatch.setenv("TRADER_BASE_URL", f" {BASE_URL} ")
    assert jobs.main(["deep", "--universe", "mini", "--out", str(world.out), "--workers", "1", "--telegram"]) == 0
    summary = last_line(capsys)
    assert summary["live"]["telegram"] == "sent" and summary["live"]["plans"] > 0 and summary["failed"] == 0
    assert f'href="{BASE_URL}/"' in world.bot.sent[0][0]                                          # TRADER_BASE_URL, trimmed
    assert (config.VAR / "kv" / "scan__plans.json").exists() and (config.VAR / "kv" / "paper__ledger.json").exists()


def test_the_offline_run_reads_no_calendar_and_keeps_no_store_and_sends_nothing(world, monkeypatch, capsys):
    for name in ("http_get_json", "fetch_week", "yf_next_earnings"):
        monkeypatch.setattr(cal, name, lambda *a, **k: pytest.fail("a download in an offline run"))
    monkeypatch.setattr(jobs.notify.Telegram, "from_env", classmethod(lambda cls, var_dir=None: pytest.fail("a bot")))
    assert jobs.main(["deep", "--out", str(world.out), "--no-refresh", "--workers", "1"]) == 0
    assert "live" not in last_line(capsys) and (world.out / "latest.json").exists()
    assert not (config.VAR / "kv").exists() and not (world.out / "scorecard.json").exists() and world.downloads == []


@pytest.mark.parametrize("command", [["deep", "--out", "OUT"], ["crypto"], ["radar"]])
def test_on_github_actions_without_the_store_the_job_fails_before_doing_anything(world, monkeypatch, capsys, command):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")                  # and no Cloudflare variable (conftest cleared them)
    monkeypatch.setattr(jobs, "load_universe", lambda mode: pytest.fail("the job must stop before the universe"))
    command = [str(world.out) if c == "OUT" else c for c in command]
    assert jobs.main(command) == jobs.STORE_FAILED_EXIT == 2
    out = last_line(capsys)
    assert out["job"] == command[0] and "CF_ACCOUNT_ID" in out["error"] and "KV_NAMESPACE_ID" in out["error"]
    assert not world.out.exists() and not (config.VAR / "kv").exists()
    for secret in ("CLOUDFLARE_API_TOKEN=", "Bearer "):
        assert secret not in out["error"]


def test_the_variable_names_the_jobs_read_are_the_ones_the_workflows_pass():
    """store.from_env, notify.Telegram.from_env and the base URL, against deep.yml, radar.yml and crypto.yml."""
    root = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    from trader import store as kv
    needs = {"deep": {*kv.ENV_VARS, notify.ENV_TOKEN, notify.ENV_CHAT, "TRADER_BASE_URL"},
             "radar": {*kv.ENV_VARS, notify.ENV_TOKEN, notify.ENV_CHAT, "TRADER_BASE_URL"},
             "crypto": set(kv.ENV_VARS)}
    for name, variables in needs.items():
        text = (root / f"{name}.yml").read_text("utf-8")
        for variable in variables:
            assert f"      {variable}: ${{{{ secrets." in text, (name, variable)
    assert "python -m trader.jobs deep --universe full --out web/data" in (root / "deep.yml").read_text("utf-8")
    assert "python -m trader.jobs radar" in (root / "radar.yml").read_text("utf-8")
    assert "python -m trader.jobs crypto" in (root / "crypto.yml").read_text("utf-8")


@pytest.mark.parametrize("name", ["radar", "crypto"])
def test_the_radar_and_crypto_workflows_start_from_the_nightly_price_cache_and_never_save_it(name):
    """The radar reads its daily bars from the PriceStore cache without the network; deep.yml is what saves it."""
    root = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    text, deep = (root / f"{name}.yml").read_text("utf-8"), (root / "deep.yml").read_text("utf-8")
    restore = ("      - uses: actions/cache/restore@v4\n        with:\n          path: |\n            var/cache/daily\n"
               "            var/cache/yf\n          key: daily-${{ github.run_id }}\n          restore-keys: daily-\n")
    assert restore in text and restore in deep                                  # the same step as deep.yml's
    assert "actions/cache/save" not in text and "actions/cache@" not in text    # read-only
    assert text.index("pip install") < text.index(restore) < text.index(f"python -m trader.jobs {name}")


# ------------------------------------------------------------------------------------------------------- the radar

@pytest.fixture
def fake_radar(monkeypatch):
    """A trader.radar module in sys.modules (the real one comes with task 8) that records how it was called."""
    calls = []
    result = {"events": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "alerts_sent": 1, "watch": ["AAA", "BBB"], "errors": ["news: timeout"]}
    module = types.ModuleType("trader.radar")

    def run(store, fetch_intraday, fetch_movers, telegram, now=None, universe=None):
        calls.append(SimpleNamespace(store=store, intraday=fetch_intraday, movers=fetch_movers, telegram=telegram, now=now,
                                     universe=universe, frames=fetch_intraday(["AAA"]), movers_list=fetch_movers()))
        return result

    module.run = run
    monkeypatch.setitem(sys.modules, "trader.radar", module)
    return SimpleNamespace(calls=calls, set_result=lambda r: result.clear() or result.update(r))


class FakeFetchers:
    def __init__(self):
        self.errors = ["no 15m bars for 3 of 4 symbols"]
        self.asked = []

    def intraday(self, symbols, interval="15m", period="5d"):
        self.asked.append(("intraday", list(symbols), interval, period))
        return {"AAA": "frame"}

    def movers(self, *args, **kwargs):
        self.asked.append(("movers", args, kwargs))
        return ["MOVER"]


def test_the_radar_command_runs_the_radar_with_the_store_the_fetchers_and_telegram(fake_radar, monkeypatch, capsys):
    fetchers = FakeFetchers()
    monkeypatch.setattr(live_data, "LiveFetchers", lambda: fetchers)
    assert jobs.main(["radar"]) == 0
    [call] = fake_radar.calls
    assert isinstance(call.store, LocalStore) and call.store.root == config.VAR / "kv"          # store.from_env on the laptop
    assert isinstance(call.telegram, notify.Telegram) and not call.telegram.enabled()           # from the environment, var/
    assert call.now.tzinfo is not None and abs((datetime.now(timezone.utc) - call.now).total_seconds()) < 60
    assert call.universe is None                                                                # the radar's own default
    assert call.frames == {"AAA": "frame"} and call.movers_list == ["MOVER"]                    # the fetchers it was handed
    assert fetchers.asked == [("intraday", ["AAA"], "15m", "5d"), ("movers", (), {})]
    summary = last_line(capsys)
    assert {k: summary[k] for k in ("job", "events", "alerts_sent", "watch")} == {"job": "radar", "events": 3, "alerts_sent": 1, "watch": 2}
    assert summary["errors"] == ["news: timeout", "no 15m bars for 3 of 4 symbols"] and "seconds" in summary


def test_the_radar_exits_0_whatever_its_sub_steps_did(fake_radar, monkeypatch, capsys):
    monkeypatch.setattr(live_data, "LiveFetchers", FakeFetchers)
    fake_radar.set_result({"events": 0, "alerts_sent": 0, "watch": 0, "errors": [f"step {i} failed" for i in range(5)]})
    assert jobs.main(["radar"]) == 0
    assert last_line(capsys)["errors"][:5] == [f"step {i} failed" for i in range(5)]
    fake_radar.set_result({})                                    # nothing usable back: still no crash, still 0
    assert jobs.main(["radar"]) == 0 and last_line(capsys)["events"] is None


def test_a_store_error_that_gets_out_of_the_radar_fails_the_job(fake_radar, monkeypatch, capsys):
    monkeypatch.setattr(live_data, "LiveFetchers", FakeFetchers)
    monkeypatch.setitem(sys.modules, "trader.radar", types.SimpleNamespace(run=lambda *a, **k: (_ for _ in ()).throw(StoreError("KV is down"))))
    assert jobs.main(["radar"]) == jobs.STORE_FAILED_EXIT
    assert last_line(capsys) == {"job": "radar", "error": "StoreError: KV is down"}


def test_the_radar_module_is_imported_only_when_the_radar_runs(monkeypatch):
    monkeypatch.setitem(sys.modules, "trader.radar", None)       # as if radar.py did not exist yet
    with pytest.raises(ImportError):
        jobs.radar()                                             # only now does it look for the module ...
    source = Path(jobs.__file__).read_text("utf-8")
    assert "from trader import radar" not in source and "import trader.radar" not in source       # ... not at the top


# ------------------------------------------------------------------------------------------------ the fetchers

def quarter_frame(last_start, n=12):
    index = pd.date_range(end=last_start, periods=n, freq="15min", tz="UTC")
    close = pd.Series(range(n), index=index, dtype=float) + 100.0
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close + 0.5, "volume": 1000.0}, index=index)


def test_the_intraday_fetcher_keeps_the_bar_that_is_still_forming():
    """PriceStore.intraday drops it; the ledger wants it there (the feed's newest bar proves the one before is complete)."""
    forming = pd.Timestamp.now(tz="UTC").floor("15min")
    asked = []

    def downloader(symbols, start, period, interval):
        asked.append((list(symbols), period, interval))
        out = {s: quarter_frame(forming) for s in symbols if s != "GONE"}
        out["AAA"].iloc[-3, out["AAA"].columns.get_loc("open")] = float("nan")          # a broken row: the ledger judges it
        out["AAA"] = pd.concat([out["AAA"], out["AAA"].iloc[[-1]]])                     # and a repeated last row
        return out

    fetchers = live_data.LiveFetchers(downloader=downloader)
    frames = fetchers.intraday(["AAA", "BBB", "AAA", "GONE"])
    assert asked == [(["AAA", "BBB", "GONE"], "5d", "15m")] and sorted(frames) == ["AAA", "BBB"]      # once each, 5 days of 15m
    assert frames["AAA"].index[-1] == forming and frames["AAA"].index.tz is not None                 # UTC, labelled by the START
    assert frames["AAA"].index.is_unique and len(frames["AAA"]) == 12 and pd.isna(frames["AAA"]["open"].iloc[-3])   # as fetched
    dropped = prices.PriceStore(downloader=downloader).intraday(["AAA"])["AAA"]
    assert dropped.index[-1] == forming - pd.Timedelta(minutes=15)
    assert fetchers.errors == []                                                                     # 1 of 3 missing is normal


def test_the_intraday_fetcher_says_so_when_most_symbols_have_no_bars_and_never_raises():
    fetchers = live_data.LiveFetchers(downloader=lambda symbols, start, period, interval: {})
    assert fetchers.intraday(["A", "B", "C"]) == {} and fetchers.errors == [live_data.NO_BARS.format(missing='3', total='3')]
    assert fetchers.intraday([]) == {} and fetchers.intraday(None) == {} and len(fetchers.errors) == 1

    def refuses(symbols, start, period, interval):
        raise ConnectionError("Yahoo refused")

    broken = live_data.LiveFetchers(downloader=refuses)
    assert broken.intraday(["A", "B"]) == {} and broken.errors == [live_data.NO_BARS.format(missing='2', total='2')]


def screen_of(rows):
    def screen(name, count=None):
        if isinstance(rows.get(name), Exception):
            raise rows[name]
        return {"quotes": rows.get(name, [])}
    return screen


def quote(symbol, pct):
    return {"symbol": symbol, "regularMarketChangePercent": pct}


def test_the_movers_are_the_biggest_known_ones_without_repeats():
    rows = {"day_gainers": [quote("NVDA", 6.0), quote("PENNY", 80.0), quote("AAPL", 3.1)],
            "day_losers": [quote("TSLA", -7.5), quote("AAPL", -1.0)],
            "most_actives": [quote("NVDA", 0.5), quote("MSFT", 0.2), {"symbol": None}, "junk", quote("AMD", None)]}
    fetchers = live_data.LiveFetchers(screen=screen_of(rows), universe={"NVDA", "AAPL", "TSLA", "MSFT", "AMD"}, limit=3)
    assert fetchers.movers() == ["TSLA", "NVDA", "AAPL"]          # by size of the move, PENNY is not in the universe
    assert live_data.LiveFetchers(screen=screen_of(rows), universe={"NVDA", "AAPL", "TSLA", "MSFT", "AMD"}).movers(["x"], now=1) \
        == ["TSLA", "NVDA", "AAPL", "MSFT", "AMD"]                # whatever the radar passes is ignored
    assert fetchers.errors == []


def test_a_failing_screen_costs_only_its_own_movers_and_all_failing_is_an_error():
    rows = {"day_gainers": [quote("NVDA", 6.0)], "day_losers": RuntimeError("429"), "most_actives": [quote("MSFT", 1.0)]}
    fetchers = live_data.LiveFetchers(screen=screen_of(rows), universe={"NVDA", "MSFT"})
    assert fetchers.movers() == ["NVDA", "MSFT"] and fetchers.errors == []
    every = {name: RuntimeError("down") for name in live_data.MOVER_SCREENS}
    dead = live_data.LiveFetchers(screen=screen_of(every), universe={"NVDA"})
    assert dead.movers() == [] and dead.errors == [live_data.NO_MOVERS]
    odd = live_data.LiveFetchers(screen=lambda name, count=None: {"quotes": "nope"}, universe={"NVDA"})
    assert odd.movers() == [] and odd.errors == [live_data.NO_MOVERS]


def test_the_default_universe_is_the_tradable_instruments_of_the_snapshot_and_the_static_list(monkeypatch):
    monkeypatch.setattr(live_data, "build_universe", lambda online=True: (_ for _ in ()).throw(AssertionError("online")) if online else
                        [inst("KEEP"), inst("NOT", tradable=False)])
    fetchers = live_data.LiveFetchers(screen=screen_of({"day_gainers": [quote("KEEP", 2.0), quote("NOT", 9.0), quote("NEW", 5.0)]}))
    assert fetchers.movers() == ["KEEP"]


def test_the_default_fetchers_use_yahoo_through_the_price_modules_yfinance(monkeypatch):
    asked = []
    fake = types.SimpleNamespace(screen=lambda name, **kw: asked.append((name, kw)) or {"quotes": []})
    monkeypatch.setattr(prices, "_yf", lambda: fake)
    assert live_data.LiveFetchers(universe=set()).movers() == [] and [a[0] for a in asked] == list(live_data.MOVER_SCREENS)
    assert asked[0][1] == {"count": live_data.SCREEN_SIZE}
    monkeypatch.setattr(prices, "_yf", lambda: types.SimpleNamespace())          # an old yfinance: no screen()
    old = live_data.LiveFetchers(universe=set())
    assert old.movers() == [] and old.errors == [live_data.NO_MOVERS]


# ------------------------------------------------------------------------------------------------- the crypto job

CRYPTO = [inst(s, "crypto", "CRYPTO") for s in ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD")] + \
         [Instrument(s, s, "forex", "FX", "USD", "", False) for s in ("EURUSD=X", "GBPUSD=X", "USDJPY=X")] + \
         [Instrument(s, s, "commodity", "NYMEX", "USD", "", False) for s in ("GC=F", "CL=F", "SI=F")]
OLD_ROW = {"s": "X", "n": "old", "c": "crypto", "cur": "USD", "plan": None, "atr": 1.0, "last": 1.0, "prev_close": 1.0,
           "verdict": "AȘTEAPTĂ", "conf": "medie", "zones": []}


@pytest.fixture
def crypto_world(world, monkeypatch):
    world.universe = list(CRYPTO)
    monkeypatch.setitem(sys.modules, "trader.radar", None)       # the crypto job must not need the radar
    return world


def seed_plans(world, symbols=("BTC-USD", "GC=F", "NVDA")):
    world.store.put_json("scan:plans", {"date": "2026-12-08", "top": [{"s": "NVDA"}, {"s": "BTC-USD", "plan": "the old top row"}],
                                       "plans": {s: {**OLD_ROW, "s": s} for s in symbols},
                                       "stats": {"cdl_hammer": {"stock_us": {"n": 1}}}})


def test_the_crypto_job_writes_its_groups_an_index_and_the_matching_plan_rows(crypto_world):
    w = crypto_world
    seed_plans(w)
    summary = jobs.crypto(now=NOW, workers=1, store=w.store)
    assert summary["instruments"] == summary["analysed"] == 10 and summary["failed"] == 0
    assert summary["groups"] == jobs.CRYPTO_GROUPS == 16 and summary["plans"] == 2 and summary["store_failed"] is False
    assert summary["errors"] == {}
    groups = [stored(w.store, f"inst:grp:{n}") for n in range(jobs.CRYPTO_GROUPS)]              # 16 keys, empty ones too
    assert stored(w.store, f"inst:grp:{jobs.CRYPTO_GROUPS}") is None                            # and no more
    members = [sorted(g) for g in groups]
    assert sorted(s for g in members for s in g) == sorted(i.symbol for i in CRYPTO) and max(map(len, members)) == 1
    index = stored(w.store, "inst:index")
    assert index == {s: n for n, g in enumerate(members) for s in g}                           # {symbol: group}, as the doc says
    order = sorted(i.symbol for i in CRYPTO)
    assert all(index[s] == k % jobs.CRYPTO_GROUPS for k, s in enumerate(order))                # dealt round-robin: a symbol keeps its group
    doc = groups[index["BTC-USD"]]["BTC-USD"]
    assert doc["schema"] == 1 and doc["symbol"] == "BTC-USD" and doc["class"] == "crypto" and len(doc["bars"]["c"]) == 300
    assert doc["generated_at"] == "2026-12-08T20:00:00Z" and doc["advice"]["verdict"] == "CUMPĂRĂ"
    plans = stored(w.store, "scan:plans")
    assert plans["plans"]["BTC-USD"] == {**jobs.plan_row(doc), "stats": {}} and plans["plans"]["BTC-USD"]["verdict"] == "CUMPĂRĂ"
    assert plans["plans"]["GC=F"]["s"] == "GC=F" and plans["plans"]["GC=F"]["verdict"] == "AȘTEAPTĂ" and plans["plans"]["GC=F"] != OLD_ROW
    assert plans["plans"]["NVDA"] == {**OLD_ROW, "s": "NVDA"}                                  # not a crypto row: untouched
    assert plans["top"] == [{"s": "NVDA"}, {"s": "BTC-USD", "plan": "the old top row"}]        # the top stays the nightly one
    assert set(plans) == {"date", "top", "plans", "stats"} and plans["date"] == "2026-12-08"   # as the nightly scan wrote it
    assert plans["stats"] == {"cdl_hammer": {"stock_us": {"n": 1}}}                             # the nightly statistics stay too


def test_the_crypto_job_leaves_web_data_and_the_temporary_folders_alone(crypto_world, monkeypatch):
    w = crypto_world
    jobs.crypto(now=NOW, workers=1, store=w.store)
    assert not config.WEB_DATA.exists() and not w.out.exists()
    assert not list((config.VAR / "tmp").glob("*"))                                            # its own folder is gone too
    assert w.bot.sent == [] and w.downloads == [] and not (config.VAR / "kv" / "paper__ledger.json").exists()


def test_the_crypto_job_reads_only_the_events_calendar(crypto_world, monkeypatch):
    monkeypatch.setattr(cal, "earnings_window", lambda *a, **k: pytest.fail("no stocks here"))
    jobs.crypto(now=NOW, workers=1, store=crypto_world.store)
    assert {c[3]["events_today"]["USD"][0] for c in crypto_world.pass2_calls} == {"Inflația în SUA (CPI)"}
    assert crypto_world.lookups == []


def test_the_crypto_job_creates_no_scan_plans_and_an_instrument_without_a_file_leaves_its_group(crypto_world, monkeypatch):
    w = crypto_world
    monkeypatch.setattr(SeededStore, "missing", frozenset({"SOL-USD"}))                        # 1 of 10: under the failure share
    summary = jobs.crypto(now=NOW, workers=1, store=w.store)
    assert summary["failed"] == 1 and summary["kept_previous"] is False and summary["plans"] == 0
    assert stored(w.store, "scan:plans") is None                                               # the nightly scan makes it
    assert "SOL-USD" not in stored(w.store, "inst:index")
    assert all("SOL-USD" not in (stored(w.store, f"inst:grp:{n}") or {}) for n in range(jobs.CRYPTO_GROUPS))
    assert sum(len(stored(w.store, f"inst:grp:{n}")) for n in range(jobs.CRYPTO_GROUPS)) == 9


def test_a_crypto_scan_over_the_failure_share_writes_nothing_and_exits_1(crypto_world, monkeypatch, capsys):
    w = crypto_world
    seed_plans(w)
    w.store.put_json("inst:grp:0", {"BTC-USD": {"old": True}})
    before = snapshot(w.store, "scan:plans", "inst:grp:0", "inst:index")
    monkeypatch.setattr(SeededStore, "missing", frozenset(i.symbol for i in CRYPTO[:3]))        # 3 of 10
    assert jobs.main(["crypto", "--workers", "1"]) == jobs.FAILED_EXIT
    out = last_line(capsys)
    assert out["kept_previous"] is True and out["failed"] == 3 and out["groups"] == 0 and out["plans"] == 0
    assert snapshot(w.store, "scan:plans", "inst:grp:0", "inst:index") == before                # the stored copies stay


def test_a_scan_plans_that_cannot_be_read_is_never_rewritten_by_the_crypto_job(crypto_world):
    w = crypto_world
    seed_plans(w)
    before = (config.VAR / "kv" / "scan__plans.json").read_bytes()
    store = FlakyStore(config.VAR / "kv", bad_reads={"scan:plans"})
    summary = jobs.crypto(now=NOW, workers=1, store=store)
    assert (config.VAR / "kv" / "scan__plans.json").read_bytes() == before and "scan:plans" not in store.puts
    assert "scan:plans" in summary["errors"] and summary["groups"] == jobs.CRYPTO_GROUPS and summary["plans"] == 0
    assert summary["store_failed"] is False                                                     # a read, not a failed write


def test_a_crypto_write_that_fails_is_reported_and_fails_the_job(crypto_world, capsys):
    w = crypto_world
    seed_plans(w)
    store = FlakyStore(config.VAR / "kv", bad_writes={"inst:grp:3"})
    summary = jobs.crypto(now=NOW, workers=1, store=store)
    assert summary["store_failed"] is True and summary["groups"] == jobs.CRYPTO_GROUPS - 1 and "inst:grp:3" in summary["errors"]
    assert "inst:index" in store.puts and "scan:plans" in store.puts                            # the rest was still written


def test_the_crypto_command_prints_its_summary_and_exits_0(crypto_world, capsys):
    seed_plans(crypto_world)
    assert jobs.main(["crypto", "--workers", "1"]) == 0
    out = last_line(capsys)
    assert out["job"] == "crypto" and out["groups"] == 16 and out["plans"] == 2 and out["store_failed"] is False
    assert (config.VAR / "kv" / "inst__index.json").exists() and (config.VAR / "kv" / "inst__grp__0.json").exists()
    assert (config.VAR / "kv" / "inst__grp__15.json").exists() and not (config.VAR / "kv" / "inst__grp__16.json").exists()


def test_sixteen_groups_keep_a_group_near_500_kb_and_the_route_admits_every_number():
    """An instrument file is about 125 KB (400 daily bars, overlays, panes, signals). The 69 instruments of the real
    fx_crypto universe, in 8 groups, were about 1 MB a group; in 16 they are 4 or 5 each. functions/api/inst/[grp].js
    admits two digits, and nothing in functions/ or web/ knows the number of groups."""
    from trader.universe import load_universe
    symbols = [i.symbol for i in load_universe("fx_crypto")]
    sizes = [list(jobs.crypto_groups(symbols).values()).count(n) for n in range(jobs.CRYPTO_GROUPS)]
    assert jobs.CRYPTO_GROUPS == 16 and 60 <= len(symbols) <= 80 and sum(sizes) == len(symbols)
    assert max(sizes) - min(sizes) <= 1 and max(sizes) <= -(-len(symbols) // jobs.CRYPTO_GROUPS)      # as even as can be
    assert max(sizes) * 125 <= 640                                                    # KB: about 500, never a megabyte
    root = Path(__file__).resolve().parents[2]
    route = (root / "functions" / "api" / "inst" / "[grp].js").read_text("utf-8")
    pattern = re.search(r"/\^(.+?)\$/\.test\(grp\)", route)
    assert pattern is not None and all(re.fullmatch(pattern.group(1), str(n)) for n in range(jobs.CRYPTO_GROUPS))
    for folder in ("functions", "functions-lib", "web"):                              # nothing else knows the group keys
        for path in (root / folder).rglob("*.js"):
            if "vendor" not in path.parts and "node_modules" not in path.parts and path.name != "[grp].js":
                assert "inst:grp" not in path.read_text("utf-8"), path


# ================================================================================================ the jobs review fixes

# 1. the radar keeps out of the nightly deep job's window

def cron_triggers(path: Path) -> set[tuple[int, int, int]]:
    """{(weekday 0=Sunday .. 6, hour, minute)} of every schedule of a workflow (the plain cron forms used here)."""
    def expand(field, lo, hi):
        out = set()
        for part in field.split(","):
            step = int(part.split("/")[1]) if "/" in part else 1
            part = part.split("/")[0]
            first, last = (lo, hi) if part == "*" else map(int, part.split("-")) if "-" in part else (int(part),) * 2
            out |= set(range(first, last + 1, step))
        return out

    found = set()
    for expression in re.findall(r'- cron: "([^"]+)"', path.read_text("utf-8")):
        minute, hour, day, month, weekday = expression.split()
        assert day == month == "*", expression
        found |= {(d % 7, h, m) for d in expand(weekday, 0, 7) for h in expand(hour, 0, 23) for m in expand(minute, 0, 59)}
    return found


def test_the_radar_never_arrives_while_the_nightly_deep_job_is_pending():
    """The workflows share the concurrency group trader-state: one run goes, ONE waits, and a newer run replaces the one
    that waits. deep is at 21:20 on weekdays; after the 21:07 radar (12 minutes at most) nothing else may be triggered
    until 23:07, or a radar run could cancel a deep that is waiting for the 21:07 radar to finish."""
    root = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    radar, crypto, deep = (cron_triggers(root / f"{name}.yml") for name in ("radar", "crypto", "deep"))
    assert deep == {(d, 21, 20) for d in range(1, 6)}
    window = lambda t: 21 * 60 + 7 < t[1] * 60 + t[2] < 23 * 60 + 7                      # strictly after 21:07, before 23:07
    for name, triggers in (("radar", radar), ("crypto", crypto)):
        assert not [t for t in triggers if 1 <= t[0] <= 5 and window(t)], name           # nothing on a weekday night
    assert {(d, 21, 7) for d in range(1, 6)} <= radar                                    # the last radar before deep
    # every 15 minutes otherwise: all weekday slots outside the window, and all the weekend's
    slots = {(d, h, m) for d in range(7) for h in range(24) for m in (7, 22, 37, 52)}
    assert radar == {t for t in slots if not (1 <= t[0] <= 5 and window(t))}
    assert crypto == {(d, h, 5) for d in range(7) for h in range(0, 24, 4)}
    for name in ("radar", "crypto", "deep"):                                             # the premise: one group, no cancelling
        text = (root / f"{name}.yml").read_text("utf-8")
        assert "group: trader-state" in text and "cancel-in-progress: false" in text, name
    assert "never be replaced" in (root / "radar.yml").read_text("utf-8")                # and the file says why


# 2. local jobs send nothing to Telegram

FAKE_TOKEN, FAKE_CHAT = "123456:not-a-real-token", "424242"


@pytest.fixture
def telegram_env(monkeypatch):
    """Token and chat in the environment and in var/telegram.json (made-up values), and no real network: a bot that sends
    is recorded instead."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", FAKE_CHAT)
    config.VAR.mkdir(parents=True, exist_ok=True)
    (config.VAR / "telegram.json").write_text(json.dumps({"token": FAKE_TOKEN, "chat_id": FAKE_CHAT}), "utf-8")
    sent = []
    monkeypatch.setattr(notify.Telegram, "send", lambda self, text, silent=False: sent.append((text, silent)) or True)
    return sent


@pytest.mark.parametrize("github, force, expected", [(None, False, False), ("false", False, False), ("1", False, False),
                                                     ("", False, False), (None, True, True), ("true", False, True),
                                                     (" TRUE ", False, True), ("true", True, True)])
def test_the_bot_exists_only_in_the_cloud_or_when_forced(telegram_env, monkeypatch, github, force, expected):
    if github is not None:
        monkeypatch.setenv("GITHUB_ACTIONS", github)
    bot = jobs._telegram(force)
    assert isinstance(bot, notify.Telegram) and bot.enabled() is expected          # the token is in the environment either way


def test_the_deep_job_on_the_laptop_sends_no_summary_whatever_the_environment_holds(world, telegram_env, capsys):
    out = ["--universe", "mini", "--out", str(world.out), "--workers", "1"]
    assert jobs.main(["deep", *out]) == 0                                              # no GITHUB_ACTIONS, no flag
    assert telegram_env == [] and last_line(capsys)["live"]["telegram"] == "no_bot"
    assert (world.out / "latest.json").exists() and stored(world.store, "scan:plans")["top"]     # everything else ran
    assert jobs.main(["deep", *out, "--telegram"]) == 0                                # forced, for a manual test
    assert len(telegram_env) == 1 and last_line(capsys)["live"]["telegram"] == "sent"


def test_the_deep_job_in_the_cloud_sends_its_summary_without_a_flag(world, telegram_env, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(jobs.kv, "from_env", lambda: world.store)                      # (in the cloud this is KVStore)
    assert jobs.main(["deep", "--universe", "mini", "--out", str(world.out), "--workers", "1"]) == 0
    assert len(telegram_env) == 1 and last_line(capsys)["live"]["telegram"] == "sent"


def test_the_radar_on_the_laptop_gets_a_bot_without_a_token(fake_radar, telegram_env, monkeypatch):
    monkeypatch.setattr(live_data, "LiveFetchers", FakeFetchers)
    assert jobs.main(["radar"]) == 0                                                   # the radar loop of serve --radar
    assert jobs.main(["radar", "--telegram"]) == 0
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(jobs.kv, "from_env", lambda: LocalStore(config.VAR / "kv"))
    assert jobs.main(["radar"]) == 0
    assert [call.telegram.enabled() for call in fake_radar.calls] == [False, True, True]
    assert all(isinstance(call.telegram, notify.Telegram) for call in fake_radar.calls)         # never None: the radar asks it


def test_the_crypto_job_has_no_bot_at_all(crypto_world, telegram_env, monkeypatch):
    monkeypatch.setattr(jobs, "_telegram", lambda *a: pytest.fail("the crypto job sends nothing"))
    jobs.crypto(now=NOW, workers=1, store=crypto_world.store)
    assert telegram_env == []


# 3. a scan before the close must not use up the nightly run's picks

def pick(symbol, price):
    """A latest.top row, as paper.queue_picks wants it."""
    return {"s": symbol, "n": symbol, "c": "stock_us", "cur": "USD", "v": "B", "sc": 70, "cf": "M",
            "plan": {"e": price, "ea": None, "s": price * 0.95, "t1": price * 1.05, "t2": price * 1.10}}


def us_rows(bar, *extra):
    """Instrument rows (latest.instruments): US stocks whose newest closed bar is `bar`, and `extra` rows."""
    return [{"s": f"S{i}", "c": "stock_us", "d": bar, "v": "B"} for i in range(3)] + list(extra)


def pending_of(ledger, day=None):
    return [p["symbol"] for p in ledger["pending"] if day is None or p["scan_date"] == day]


def test_a_manual_scan_before_the_us_close_does_not_use_up_the_nightlys_picks(tmp_path, monkeypatch):
    """The reviewer's repro (a nightly of D-1, a manual scan on D at 15:00 UTC with the same closed bars, the nightly of D):
    the manual scan used to queue the next five picks of last night's top under D, and the quota of five a scan date then
    left nothing for the nightly run's own picks."""
    monkeypatch.setattr(prices, "yf_download", lambda symbols, **kw: {})                  # no new bars: picks stay pending
    store, ledger = LocalStore(tmp_path / "kv"), paper.new_ledger()
    last_night = [pick(f"S{i}", 100 + i) for i in range(10)]
    night1 = datetime(2026, 12, 8, 21, 20, tzinfo=timezone.utc)
    manual = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    night2 = datetime(2026, 12, 9, 21, 20, tzinfo=timezone.utc)
    jobs._paper_step(store, ledger, last_night, us_rows("2026-12-08"), night1, True)
    assert pending_of(ledger) == ["S0", "S1", "S2", "S3", "S4"] and ledger["queue_bar"] == "2026-12-08"
    jobs._paper_step(store, ledger, last_night, us_rows("2026-12-08"), manual, True)       # the same closed bars, a day later
    assert pending_of(ledger) == ["S0", "S1", "S2", "S3", "S4"]                          # nothing from the stale top
    tonight = [pick(f"N{i}", 200 + i) for i in range(10)]
    jobs._paper_step(store, ledger, tonight, us_rows("2026-12-09"), night2, True)          # new bars: its own five
    assert pending_of(ledger, "2026-12-09") == ["N0", "N1", "N2", "N3", "N4"] and ledger["queue_bar"] == "2026-12-09"
    for rows in (us_rows("2026-12-09"), us_rows("2026-12-08")):                          # the same bar again, or an older one
        jobs._paper_step(store, ledger, [pick("Z1", 50)], rows, night2 + timedelta(hours=1), True)
    assert "Z1" not in pending_of(ledger) and ledger["queue_bar"] == "2026-12-09"
    assert stored(store, paper.LEDGER_KEY)["queue_bar"] == "2026-12-09"                  # kept in the ledger itself


def test_the_bar_is_the_newest_one_of_the_us_stocks_the_last_market_to_close(tmp_path):
    early = {"s": "EU1", "c": "stock_eu", "d": "2026-12-09", "v": "W"}                 # Europe has closed on D, the US has not
    assert jobs._queue_bar(us_rows("2026-12-08", early)) == "2026-12-08"
    assert jobs._queue_bar([early, {"s": "BTC-USD", "c": "crypto", "d": "2026-12-08"}]) == "2026-12-09"     # no US stock: all
    assert jobs._queue_bar([{"s": "X", "c": "stock_us", "d": None}, {"s": "Y", "c": "stock_us"}]) is None
    assert jobs._queue_bar([]) is None


def test_the_afternoon_scan_with_european_bars_still_leaves_the_nightlys_picks_alone(tmp_path, monkeypatch):
    """Between the European close and the US close a manual scan sees new bars for Europe but not for the US."""
    monkeypatch.setattr(prices, "yf_download", lambda symbols, **kw: {})
    store, ledger = LocalStore(tmp_path / "kv"), paper.new_ledger()
    jobs._paper_step(store, ledger, [pick("S0", 100)], us_rows("2026-12-08"), datetime(2026, 12, 8, 21, 20, tzinfo=timezone.utc), True)
    europe = {"s": "EU1", "c": "stock_eu", "d": "2026-12-09", "v": "W"}
    jobs._paper_step(store, ledger, [pick("S0", 100), pick("S7", 107)], us_rows("2026-12-08", europe),
                     datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc), True)
    assert pending_of(ledger) == ["S0"]


def test_the_nightly_run_stores_its_bar_in_the_ledger_and_a_rerun_on_the_same_bars_queues_nothing(world):
    world.run()
    ledger = stored(world.store, paper.LEDGER_KEY)
    assert ledger["queue_bar"] == LAST_BAR and pending_of(ledger) == ["BTC-USD", "RO1", "EU1", "EU2", "US1"]
    world.run(now=datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc))                      # a manual scan the next afternoon
    ledger = stored(world.store, paper.LEDGER_KEY)
    assert pending_of(ledger) == ["BTC-USD", "RO1", "EU1", "EU2", "US1"]                 # the sixth pick (US2) is not queued
    SeededStore.end = "2026-12-08"                                                       # the nightly of the 9th: a new bar
    try:
        world.run(now=datetime(2026, 12, 9, 21, 20, tzinfo=timezone.utc))
    finally:
        SeededStore.end = LAST_BAR
    ledger = stored(world.store, paper.LEDGER_KEY)
    assert ledger["queue_bar"] == "2026-12-08" and "US2" in pending_of(ledger, "2026-12-09")


# 4. what the owner and the ledger hold keeps its plans when their read fails

PREVIOUS_ROW = {"s": "X", "n": "old", "c": "stock_us", "cur": "USD", "plan": None, "atr": 1.0, "last": 1.0, "prev_close": 1.0,
                "verdict": "AȘTEAPTĂ", "conf": "medie", "zones": []}


def seed_previous_plans(world, top=("EU1",), symbols=("EU1", "^GSPC", "US3"), as_list=False):
    rows = {s: {**PREVIOUS_ROW, "s": s} for s in symbols}
    world.store.put_json("scan:plans", {"date": "2026-12-07", "top": [{"s": s} for s in top],
                                       "plans": list(rows.values()) if as_list else rows, "stats": {}})


@pytest.mark.parametrize("bad", ["state:owner", "paper:ledger"])
def test_an_unreadable_owner_state_or_ledger_keeps_the_symbols_the_last_scan_carried_for_them(world, bad):
    """US3 is the owner's position and no top pick: when what the owner holds cannot be read, its plan must not vanish."""
    world.store.put_json("state:owner", owner(positions=[], stars=[]))                 # (readable: it holds nothing)
    seed_previous_plans(world)
    store = FlakyStore(config.VAR / "kv", bad_reads={bad})
    world.run(store=store)
    plans = stored(world.store, "scan:plans")["plans"]
    assert "US3" in plans and plans["US3"]["s"] == "US3" and "BTC-USD" in plans         # a fresh row, not yesterday's
    assert plans["US3"] != {**PREVIOUS_ROW, "s": "US3"} and bad in world.latest()["errors"]
    assert store.gets.count("scan:plans") == 1


def test_the_same_without_a_failed_read_carries_nothing_and_does_not_even_read_the_old_scan(world):
    world.store.put_json("state:owner", owner(positions=[], stars=[]))
    seed_previous_plans(world)
    store = FlakyStore(config.VAR / "kv")
    world.run(store=store)
    assert "US3" not in stored(world.store, "scan:plans")["plans"] and "scan:plans" not in store.gets


def test_what_the_last_scan_showed_in_its_top_or_its_market_strip_is_not_carried(world):
    seed_previous_plans(world, top=("US3",), symbols=("US3", "^GSPC", "^VIX", "US2"), as_list=True)     # a list of rows too
    world.run(store=FlakyStore(config.VAR / "kv", bad_reads={"state:owner"}))
    plans = stored(world.store, "scan:plans")["plans"]
    assert "US3" not in plans and "US2" in plans                                         # US2 is in tonight's top anyway
    assert jobs._carried({"top": [{"s": "A"}], "plans": [{"s": "A"}, {"s": "B"}, {"s": "^GSPC"}, "junk", {"n": 1}]}) == ["B"]
    assert jobs._carried({"top": [{"s": "A"}], "plans": {"A": {}, "B": {}, "^VIX": {}}}) == ["B"]
    assert [jobs._carried(x) for x in (None, [], {}, {"plans": 3, "top": 4}, jobs._UNREADABLE)] == [[]] * 5


def test_an_unreadable_old_scan_is_not_rewritten_when_the_owner_state_cannot_be_read_either(world):
    seed_previous_plans(world)
    before = (config.VAR / "kv" / "scan__plans.json").read_bytes()
    store = FlakyStore(config.VAR / "kv", bad_reads={"state:owner", "scan:plans"})
    summary = world.run(store=store)
    assert (config.VAR / "kv" / "scan__plans.json").read_bytes() == before and "scan:plans" not in store.puts   # byte for byte
    assert {"state:owner", "scan:plans"} <= set(world.latest()["errors"]) and summary["live"]["plans"] == 0
    assert paper.LEDGER_KEY in store.puts and (world.out / "latest.json").exists() and world.bot.sent == []    # the rest ran


# --------------------------------------------------------------------- the exact statistics in the rows of scan:plans

KNOWN_STATS = {"cdl_hammer": SignalStats(40, 12.0, 0.61, 0.6, 0.5, 0.11, 0.004, 2.5, "credibil"),
               "rsi_oversold": SignalStats(25, 8.0, 0.55, 0.52, 0.5, 0.05, 0.001, 1.2, "slab"),
               "macd_cross_dn": SignalStats(30, 9.0, 0.45, 0.4, 0.5, -0.05, -0.002, -1.1, "zgomot")}   # no edge: left out


def test_the_rows_of_scan_plans_carry_the_statistics_pass_2_handed_to_the_consultant(world, monkeypatch):
    asked = []

    def signal_stats(p, pool):
        asked.append(p.inst.symbol)
        return KNOWN_STATS

    class Short(SeededStore):
        def daily(self, symbols, refresh=True):
            return {**super().daily(symbols, refresh), "US3": bars("US3", n=120)}       # too short for an analysis: chart only
    monkeypatch.setattr(jobs.pipeline, "signal_stats", signal_stats)
    monkeypatch.setattr(jobs, "PriceStore", Short)
    world.store.put_json("state:owner", owner())
    world.run()
    plans = stored(world.store, "scan:plans")
    wanted = pipeline.stats_to_json(KNOWN_STATS)
    assert set(wanted) == {"cdl_hammer", "rsi_oversold"}                         # only a positive edge can vote
    assert wanted["cdl_hammer"] == [40, 12.0, 0.61, 0.6, 0.5, 0.11, 0.004, 2.5, "c"]
    analysed = {s: row["stats"] for s, row in plans["plans"].items() if "stats" in row}
    assert len(analysed) >= 7 and all(own == wanted for own in analysed.values())
    assert "US3" in plans["plans"] and "stats" not in plans["plans"]["US3"]      # a symbol without an analysis has none
    assert plans["plans"]["US3"]["verdict"] == "FĂRĂ ANALIZĂ"
    assert "US3" not in asked and set(asked) >= {"EU1", "^GSPC"}                 # asked only for the rows that are written
    assert pipeline.stats_from_json(plans["plans"]["EU1"]["stats"]).keys() == wanted.keys()


def test_the_crypto_job_puts_its_own_statistics_into_the_rows_it_rewrites(crypto_world, monkeypatch):
    monkeypatch.setattr(jobs.pipeline, "signal_stats", lambda p, pool: KNOWN_STATS)
    seed_plans(crypto_world)
    jobs.crypto(now=NOW, workers=1, store=crypto_world.store)
    plans = stored(crypto_world.store, "scan:plans")
    assert plans["plans"]["BTC-USD"]["stats"] == plans["plans"]["GC=F"]["stats"] == pipeline.stats_to_json(KNOWN_STATS)
    assert "stats" not in plans["plans"]["NVDA"]                                 # not a crypto row: untouched
