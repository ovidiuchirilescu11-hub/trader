"""Jobs for the command line: ``python -m trader.jobs deep --universe full --out web/data [--no-refresh]``,
``python -m trader.jobs crypto``, ``python -m trader.jobs radar`` and ``python -m trader.jobs dayplan``.

The local server runs them as subprocesses and shows the last line of their standard output, a JSON summary; the
cloud workflows run them the same way. The store (``store.from_env``: Cloudflare KV in the cloud, ``var/kv`` on the
laptop) comes from the environment. On GitHub Actions a store that is not configured is a StoreError, and the job fails
with STORE_FAILED_EXIT before it does anything else. Telegram (``notify.Telegram.from_env``) is only there in the cloud
(GITHUB_ACTIONS=true) or with ``--telegram``, for a manual test: a job on the laptop, such as the scan button or the
radar loop of ``serve --radar``, sends nothing, so the cloud is the one sender and no alert goes out twice.

``radar`` runs ``trader.radar.run`` with the fetchers of ``trader.data.live`` and exits 0 whatever its sub-steps did
(they record their failures in ``meta.errors``); ``dayplan [--session eu|us]`` makes the day's plan (``trader.dayplan``) and the paper ledger, see ``dayplan``;
``crypto`` runs the deep scan on the ``fx_crypto`` universe into a
temporary folder (web/data is left alone) and writes ``inst:grp:<n>`` (CRYPTO_GROUPS groups) and ``inst:index`` to the
store, and the matching rows of ``scan:plans``; see ``deep`` for what the nightly run adds when it has a store (``Live``).

``deep``, the daily deep scan:

1. the universe (``load_universe``);
2. the daily prices of the universe plus the market context (the mood's symbols, the market strip and the EUR
   rates), through ``PriceStore.daily``; every frame is cut to its closed bars (``sessions.closed_daily``);
3. pass 1 for every instrument, in a pool of spawned worker processes (in the job's own process with one worker),
   in a temporary folder under ``var/tmp`` (a folder that a killed run left there is swept away by a later run);
4. the class pools of the statistics;
5. the market mood;
6. pass 2 for every instrument, and its finished file, still in the temporary folder;
7. the files: ``<out>/kb/`` (the knowledge base, the signal registry and the measured class rates: none of it hangs
   on an instrument file, and one that cannot be written is logged without stopping the rest), then
   ``<out>/inst/<slug>.json`` and, last, ``<out>/latest.json``, so a reader that sees the new summary finds the new
   instruments. An instrument of the universe that got no new file loses its old one, which would show the last
   run's verdict and plan as today's (a full run also drops the files of instruments that left the universe). A full
   run also saves the pass-2 totals of the analysed instruments to ``var/last_totals.json`` (TOTALS_FILE);
8. a summary: ``{"instruments", "analysed", "buy", "sell", "errors", "failed", "kept_previous", "mood", "top",
   "seconds"}``.

``deep --rescore`` downloads and analyses nothing: from the saved totals it prints, for each of the RESCORE_SCALES, the
verdicts the score alone would give and the share of the liquid tradable instruments that score as a buy (the one
SCORE_SCALE is tuned on, see ``rescore``).

With a ``Live`` (the command line gives one unless ``--no-refresh``, the offline run) the job also, before pass 2, reads
the earnings of the US stocks (``calendar.earnings_window``, 28 days) and the high-impact events of today and tomorrow
(``calendar.fetch_week``); after the ranking it looks up the earnings of the ``stock_eu`` rows of the top
(``calendar.yf_next_earnings``, 60 s in all) and runs pass 2 again for the dates it found. A run over the failure share
does nothing else. Otherwise, once the instrument files are final and before latest.json, it queues the paper picks (only from bars newer than the last queue's: the
ledger's ``queue_bar``) and updates the ledger (``paper:ledger``, the run's date is the scan date), writes
``<out>/scorecard.json``, ``scan:plans`` and the paper events of the day into the live bundle's feed, and sends the
Telegram summary (never when the owner's alerts are off, silently in quiet hours). Each of those steps fails alone: the failure goes to ``latest.errors`` and the
analysis files are still written.

An instrument whose data or analysis fails goes to ``latest.errors`` and is written as FĂRĂ ANALIZĂ (with its chart
when there are bars); the run goes on. When more than MAX_FAILED_SHARE of the universe's instruments fail
(``failed``; a market-context symbol does not count), as when Yahoo refuses a cold cache, the data source is broken
rather than a few symbols: an output folder whose analysis has at least as many analysed instruments keeps it whole
(``kept_previous``) instead of publishing a poorer one, and the command exits with FAILED_EXIT either way, so the
cloud workflow stops before it deploys. The files follow docs/superpowers/specs/2026-12-07-data-schema.md.
"""
from __future__ import annotations

import argparse
import errno
import html
import importlib
import json
import logging
import math
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from trader import config, daily, fmt, fsutil, notify, output, paper, pipeline, sessions
from trader import dayplan as dp
from trader import store as kv
from trader.consultant import BUY, NO_ANALYSIS, score_of
from trader.data import calendar as cal
from trader.data import live as live_data
from trader.data import prices
from trader.data.prices import PriceStore
from trader.store import StoreError
from trader.universe import Instrument, load_universe, slug, static_instruments

__all__ = ["MARKET_SYMBOLS", "FX_SYMBOLS", "MAX_FAILED_SHARE", "FAILED_EXIT", "STORE_FAILED_EXIT", "Live",
           "build_calendar", "plan_row", "crypto_groups", "deep", "rescore", "crypto", "radar", "main",
           "too_many_failures", "TOTALS_FILE", "RESCORE_SCALES"]

log = logging.getLogger("trader.jobs")     # not __name__: under `python -m` that is "__main__", outside "trader"

# the market strip of latest.json, in this order
MARKET_SYMBOLS = ("^GSPC", "^NDX", "^GDAXI", "^STOXX50E", "^VIX", "GC=F", "CL=F", "DX-Y.NYB", "EURUSD=X", "^TNX",
                  "BTC-USD", "ETH-USD")
# latest.fx: units of each currency per 1 EUR, from these pairs
FX_SYMBOLS = ("EURUSD=X", "EURGBP=X", "EURCHF=X", "EURSEK=X", "EURPLN=X", "EURRON=X", "EURNOK=X")
MAX_WORKERS = 8
TASKS_PER_WORKER = 200          # a worker process is replaced after this many instruments (bounds its memory)
STALL_SECONDS = 600             # no pass-1 result for this long: the pool is stuck, the rest are errors
MAX_FAILED_SHARE = 0.2          # more of the universe failing than this: keep the previous analysis (spec §13)
FAILED_EXIT = 1                 # the exit code of a run over MAX_FAILED_SHARE
TMP_PREFIX = "trader-deep-"     # the run's temporary folder, under config.VAR / "tmp"
STALE_TMP_SECONDS = 6 * 3600    # such a folder this old belongs to a run that was killed (a run takes minutes)
NO_DATA = "date inexistente"
NOT_CLOSED = "nicio zi de tranzacționare încheiată încă"
STALLED = "analiza nu s-a terminat (procesul de lucru s-a oprit)"
TOTALS_FILE = "last_totals.json"    # under config.VAR: the pass-2 totals of the last full scan, for `deep --rescore`
RESCORE_SCALES = tuple(round(0.03 + 0.01 * k, 2) for k in range(8))     # 0.03, 0.04, ... 0.10
RESCORE_SHARE = (0.05, 0.10)    # the share of liquid tradable instruments scoring as a buy that SCORE_SCALE aims for


def default_workers() -> int:
    """One worker per CPU core but one, at most MAX_WORKERS."""
    return max(1, min((os.cpu_count() or 2) - 1, MAX_WORKERS))


def too_many_failures(failed: int, total: int) -> bool:
    """More than MAX_FAILED_SHARE of the `total` instruments failed: the data source is broken, not a few symbols."""
    return failed > MAX_FAILED_SHARE * total


def _utc(now) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError(f"the scan's clock must carry a time zone (UTC), not {now!r}")
    return now.astimezone(timezone.utc)


def _fx(closed: Mapping[str, pd.DataFrame]) -> dict[str, float]:
    """{"EUR": 1.0, "USD": ..., ...}: units of each currency per 1 EUR, from the last closed bar of FX_SYMBOLS."""
    fx = {"EUR": 1.0}
    for symbol in FX_SYMBOLS:
        frame = closed.get(symbol)
        if frame is not None and len(frame):
            rate = float(frame["close"].iloc[-1])
            if math.isfinite(rate) and rate > 0:
                fx[symbol[3:6]] = rate
    return fx


def _sweep_tmp(root: Path) -> None:
    """Delete the temporary folders that killed runs left in `root` (a TerminateProcess skips every clean-up): the
    TMP_PREFIX ones older than STALE_TMP_SECONDS. A run still going writes into its own all the time."""
    cutoff = time.time() - STALE_TMP_SECONDS
    try:
        for path in root.glob(TMP_PREFIX + "*"):
            try:
                if path.is_dir() and path.stat().st_mtime < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass
    except OSError:
        pass


def _pass1_all(tasks: Sequence[tuple], workers: int | None) -> dict[str, tuple]:
    """symbol -> (Pass1 | None, error | None) for every task. One worker (or one task): in this process. More: a pool
    of spawned processes running pipeline.pass1_task; a pool that delivers nothing for STALL_SECONDS (a worker that
    died or hangs) is stopped, and the instruments it still owed are errors."""
    workers = default_workers() if workers is None else max(int(workers), 1)
    if workers == 1 or len(tasks) < 2:
        return {task[0].symbol: pipeline.pass1_task(task)[1:] for task in tasks}
    out: dict[str, tuple] = {}
    pool = multiprocessing.get_context("spawn").Pool(processes=min(workers, len(tasks)),
                                                     maxtasksperchild=TASKS_PER_WORKER)
    try:
        results = pool.imap_unordered(pipeline.pass1_task, tasks, chunksize=1)
        for _ in tasks:
            try:
                symbol, p, error = results.next(timeout=STALL_SECONDS)
            except multiprocessing.TimeoutError:
                log.error("deep: no pass-1 result for %d s; %d instruments left unanalysed", STALL_SECONDS,
                          len(tasks) - len(out))
                break
            out[symbol] = (p, error)
    finally:
        if len(out) == len(tasks):
            pool.close()
        else:
            pool.terminate()
        pool.join()
    for task in tasks:
        out.setdefault(task[0].symbol, (None, STALLED))
    return out


def _market_rows(closed: Mapping[str, pd.DataFrame], results: Mapping[str, tuple],
                 known: Mapping[str, Instrument]) -> list[dict]:
    rows = []
    for symbol in MARKET_SYMBOLS:
        frame = closed.get(symbol)
        if frame is None or not len(frame):
            continue
        p = results.get(symbol, (None, None))[0]
        try:
            trend = p.last["daily_trend"] if p is not None else pipeline.daily_trend(frame)
            rows.append(output.market_row(symbol, known[symbol].name if symbol in known else symbol, frame, trend))
        except Exception as exc:                # one market row never stops the run
            log.warning("deep: no market row for %s (%s)", symbol, pipeline.failure(exc))
    return rows


def _liquid(inst: Instrument, p, fx_to_eur: Mapping[str, float]) -> bool:
    """The liquidity the row and the file show: pass 2's (pipeline.is_liquid) for an analysed instrument. One without
    an analysis is judged only when it has a traded value; otherwise it is not judged (True, as is_liquid does
    without a EUR rate), so an instrument without data is not listed as thinly traded."""
    traded = (p.last if p is not None else {}).get("traded_value_med20", math.nan)
    if (p is not None and p.ok) or fmt.is_num(traded):
        return pipeline.is_liquid(inst, traded, fx_to_eur)
    return True


def _publish(file: Path, target: Path) -> None:
    """Move a finished instrument file into the output folder: a rename (atomic, as fsutil.write_json_atomic's), or
    an atomic copy when the output folder is on another drive than the temporary one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        fsutil.replace_with_retry(file, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        fsutil.write_bytes_atomic(target, fsutil.read_bytes(file))


def _remove(path: Path) -> None:
    """Delete an instrument file this run did not rewrite: its verdict and plan are another day's."""
    try:
        fsutil.remove_with_retry(path)
    except OSError as exc:
        log.warning("deep: could not remove the old %s (%s)", path.name, exc)


def _published_analysed(latest: Path) -> int | None:
    """counts.analysed of the analysis published at `latest` (latest.json); None when there is none, or it cannot be
    read."""
    try:
        analysed = json.loads(fsutil.read_bytes(latest).decode("utf-8"))["counts"]["analysed"]
    except (OSError, ValueError, LookupError, TypeError):
        return None
    return analysed if isinstance(analysed, int) and not isinstance(analysed, bool) else None


def _write_kb(out_dir: Path, stats: Mapping) -> None:
    """output.write_kb; a failure (a kb file held by another program) is logged and the run goes on: the knowledge
    base hangs on no instrument file, so the instruments and latest.json still come out together."""
    try:
        output.write_kb(out_dir, stats)
    except Exception as exc:
        log.error("deep: the knowledge base in %s was not updated (%s: %s)", Path(out_dir) / "kb",
                  type(exc).__name__, exc)


def _write_totals(done: Sequence[tuple], generated_at: str) -> None:
    """Save the pass-2 totals of a full scan to config.VAR / TOTALS_FILE, so that SCORE_SCALE can be tuned with
    ``deep --rescore`` without downloading or analysing anything again. One row per analysed instrument:
    {"s": symbol, "c": class, "t": total, "tr": tradable, "lq": liquid}. A failure is logged and the run goes on."""
    rows = [{"s": inst.symbol, "c": inst.cls, "t": advice.total, "tr": bool(inst.tradable), "lq": bool(liquid)}
            for inst, _last, advice, liquid, *_ in done if advice.verdict != NO_ANALYSIS]
    try:
        fsutil.write_json_atomic(Path(config.VAR) / TOTALS_FILE,
                                 {"generated_at": generated_at, "scale": config.SCORE_SCALE, "rows": rows})
    except Exception as exc:
        log.warning("deep: the totals were not saved (%s: %s)", type(exc).__name__, exc)


def rescore(rows: Iterable[Mapping], scales: Iterable[float] = RESCORE_SCALES) -> list[dict]:
    """The calibration table of SCORE_SCALE from saved totals (`_write_totals` rows), one row per scale:
    {"scale", "buy", "wait", "sell", "liquid_tradable", "liquid_buy", "share"}.

    buy, wait and sell count the verdicts the score alone gives (score >= BUY_SCORE: CUMPĂRĂ, <= SELL_SCORE: VINDE);
    the plan's risk/reward gate, which turns some of those buys into AȘTEAPTĂ, is not replayed, as a plan exists only
    for the buys of the scale the run used. share is liquid_buy / liquid_tradable, the number SCORE_SCALE is tuned on
    (RESCORE_SHARE); 0 when no instrument is liquid and tradable."""
    totals = [(float(r["t"]), bool(r.get("tr")) and bool(r.get("lq"))) for r in rows if fmt.is_num(r.get("t"))]
    table = []
    for scale in scales:
        scored = [(score_of(t, scale), eligible) for t, eligible in totals]
        buys = [eligible for score, eligible in scored if score >= config.BUY_SCORE]
        sells = sum(score <= config.SELL_SCORE for score, _ in scored)
        liquid_tradable = sum(eligible for _, eligible in scored)
        table.append({"scale": scale, "buy": len(buys), "wait": len(scored) - len(buys) - sells, "sell": sells,
                      "liquid_tradable": liquid_tradable, "liquid_buy": sum(buys),
                      "share": round(sum(buys) / liquid_tradable, 4) if liquid_tradable else 0.0})
    return table


# ------------------------------------------------------------------------------- live: store, calendar, Telegram

STORE_FAILED_EXIT = 2           # the store is not configured (GitHub Actions) or failed: nothing was done or written
EARNINGS_DAYS = 28              # the window of the US earnings, the one the app's "no earnings within 28 days" means
EU_EARNINGS_BUDGET_S = 60.0     # all the yfinance lookups for the EU rows of the top, together
# inst:grp:0 .. inst:grp:15. An instrument file is about 125 KB: 69 instruments in 16 groups are about 540 KB a group,
# where 8 groups were about 1 MB (the route admits two digits: functions/api/inst/[grp].js)
CRYPTO_GROUPS = 16
PLANS_KEY, OWNER_KEY, BUNDLE_KEY, INDEX_KEY = "scan:plans", "state:owner", "live:bundle", "inst:index"
PAPER_PERIOD = "6mo"            # daily history asked for the ledger's symbols: their witness rows and split checks
FEED_MAX = 300                  # events kept in the live bundle's radar list
# knowledge/execution.json: classes[cls].vehicle "cfd_only" and "none_at_broker"; written after a pick's name
SUMMARY_NOTES = {"crypto": "(la XTB: doar CFD)", "stock_ro": "(nu la XTB)"}
EARNINGS_FAILED = ("calendarul rezultatelor financiare (Nasdaq) nu s-a citit complet: rezultatele acțiunilor "
                   "americane rămân necunoscute")
MACRO_FAILED = "calendarul economic (ForexFactory) nu s-a putut citi: evenimentele zilei rămân necunoscute"
_ISO = "%Y-%m-%dT%H:%M:%SZ"
_UNREADABLE = object()          # _load: the key could not be read (which is not the same as a missing key)
_FAILED = object()              # _attempt: the step failed


@dataclass
class Live:
    """What the nightly deep job uses besides prices: the store (``scan:plans``, ``paper:ledger``, ``state:owner``,
    ``live:bundle``), the owner's bot, the app's address for the message's link, and the clock that times the budget of
    the EU earnings lookups."""
    store: kv.Store
    telegram: notify.Telegram | None = None
    base_url: str = ""
    clock: Callable[[], float] = time.monotonic
    eu_budget_s: float = EU_EARNINGS_BUDGET_S


def _telegram(force: bool = False) -> notify.Telegram:
    """The owner's bot, but only in the cloud: on GitHub Actions (GITHUB_ACTIONS=true), or when `force` is set (``--telegram``,
    for a manual test). A job on the laptop (the scan button, the radar loop of ``serve --radar``) gets a bot with no token,
    whatever the environment or var/telegram.json hold: the cloud's radar and nightly scan are the only senders, so no
    alert goes out twice (their sent logs are not shared)."""
    cloud = os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
    return notify.Telegram.from_env(config.VAR) if cloud or force else notify.Telegram(None, None)


def _problem(exc: BaseException) -> str:
    """One line for latest.errors: the exception's type and message, at most pipeline.ERROR_MAX characters."""
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text if len(text) <= pipeline.ERROR_MAX else text[:pipeline.ERROR_MAX - 1] + "…"


def _attempt(errors: dict, key: str, step: Callable, *args):
    """``step(*args)``, or _FAILED after a failure, which goes to ``errors[key]``: no extra step may stop the others, or
    the analysis files, and a store that is down must not cost the day's analysis."""
    try:
        return step(*args)
    except Exception as exc:
        errors[key] = _problem(exc)
        log.error("deep: %s: %s", key, errors[key])
        return _FAILED


def _load(store: kv.Store, key: str, errors: dict, kind: type = dict):
    """The JSON object (or, with ``kind=list``, the JSON list) stored under `key`: None when the key is missing,
    _UNREADABLE (the reason goes to ``errors[key]``) when the read failed or the value is not of that kind. A failed read
    is not a missing key: a default must never stand in for a value that could not be read, so the caller skips what
    depends on it and does not write it."""
    try:
        doc = store.get_json(key, None)
    except StoreError as exc:
        errors[key] = _problem(exc)
        return _UNREADABLE
    if doc is not None and not isinstance(doc, kind):
        errors[key] = "valoarea din magazin nu este un obiect JSON" if kind is dict else "valoarea din magazin nu este o listă JSON"
        return _UNREADABLE
    return doc


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _read_inst(folder: Path, symbol: str) -> dict | None:
    """The instrument file of `symbol` under `folder`/inst, or None when there is none or it cannot be read."""
    try:
        doc = json.loads(fsutil.read_bytes(Path(folder) / "inst" / f"{slug(symbol)}.json").decode("utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def plan_row(doc: Mapping) -> dict:
    """The ``scan:plans`` row of an instrument file: what the radar needs of the nightly analysis. `plan` is the top
    row's ``{e, ea, s, t1, t2}`` (only for CUMPĂRĂ, else None); `verdict` and `conf` are spelled as the file spells them
    ("CUMPĂRĂ", "ridicată"), because positions.advise_position reads them so; `zones` are the file's nearest zones;
    `prev_close` is the close before the last bar and `sc` the score of the analysis. The deep job adds ``stats`` to the rows
    of the instruments it analysed (``_write_plans``)."""
    advice, bars, levels = _dict(doc.get("advice")), _dict(doc.get("bars")), _dict(doc.get("levels"))
    plan = advice.get("plan") if advice.get("verdict") == BUY and isinstance(advice.get("plan"), Mapping) else None
    closes = bars.get("c") if isinstance(bars.get("c"), list) else []
    return {"s": doc.get("symbol"), "n": doc.get("name"), "c": doc.get("class"), "cur": doc.get("currency"),
            "plan": None if plan is None else {"e": plan.get("entry"), "ea": plan.get("entry_alt"), "s": plan.get("stop"),
                                               "t1": plan.get("t1"), "t2": plan.get("t2")},
            "atr": doc.get("atr"), "last": doc.get("last"), "prev_close": closes[-2] if len(closes) > 1 else None,
            "verdict": advice.get("verdict"), "conf": advice.get("confidence"), "sc": advice.get("score"),
            "zones": levels["zones"] if isinstance(levels.get("zones"), list) else []}


# the calendar

class _Watched:
    """``calendar.http_get_json`` that remembers the failures ``earnings_window`` swallows (it skips a day that cannot be
    fetched), so that a window with a hole in it is not taken for a complete one."""

    def __init__(self, fetch: Callable):
        self._fetch = fetch
        self.failures: list[BaseException] = []

    def __call__(self, *args, **kwargs):
        try:
            return self._fetch(*args, **kwargs)
        except Exception as exc:
            self.failures.append(exc)
            raise


def _us_key(symbol) -> str:
    """A ticker as Nasdaq and Yahoo may differ on it (BRK.B, BRK/B, BRK-B)."""
    return re.sub(r"[./]", "-", str(symbol or "").strip().upper())


def _iso_day(text) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _utc_time(text) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def build_calendar(insts: Sequence[Instrument], now: datetime) -> tuple[dict, dict[str, str]]:
    """``({"earnings": {symbol: (date | None, True)}, "events_today": {currency: [titles]}}, problems)``: the deep job's
    calendar input (see pipeline.earnings_of) and what went wrong getting it, as ``{key: text}`` for latest.errors.

    earnings: only when `insts` holds US stocks. ``calendar.earnings_window(days=28)`` reads the weekdays only (about
    52 s), and a day that fails is skipped without a word, so a window with a failed day, or an empty one, is no answer:
    every US stock stays unchecked (not in the mapping) and "earnings" says so. From a complete window each US stock
    is (its earliest date, True), or (None, True): checked, and none within 28 days.
    events_today: the impact-3 events of ``calendar.fetch_week()`` that fall today or tomorrow in Europe/Bucharest, by
    currency, with their Romanian names when the knowledge base has them. An empty answer is a failure: "macro".
    """
    calendar: dict = {"earnings": {}, "events_today": {}}
    problems: dict[str, str] = {}
    us = [i.symbol for i in insts if i.cls == "stock_us"]
    if us:
        watched = _Watched(cal.http_get_json)
        try:
            rows = cal.earnings_window(days=EARNINGS_DAYS, fetch=watched, today=now.date())
        except Exception as exc:                  # earnings_window does not raise; a stand-in might
            rows, watched.failures = [], [exc]
        if rows and not watched.failures:
            first: dict[str, str] = {}
            for row in rows:                      # sorted by date: the first row of a symbol is its earliest
                first.setdefault(_us_key(row.get("symbol")), row.get("date"))
            calendar["earnings"] = {s: (_iso_day(first.get(_us_key(s))), True) for s in us}
        else:
            problems["earnings"] = EARNINGS_FAILED
    try:
        events = cal.fetch_week()
    except Exception as exc:
        log.warning("deep: the economic calendar failed (%s: %s)", type(exc).__name__, exc)
        events = []
    if not events:
        problems["macro"] = MACRO_FAILED
    tz = ZoneInfo(config.TZ_DISPLAY)
    today = now.astimezone(tz).date()
    days = {today, today + timedelta(days=1)}
    for event in events:
        if not isinstance(event, Mapping) or event.get("impact") != 3:
            continue
        when, title, currency = _utc_time(event.get("t")), event.get("name_ro") or event.get("title"), event.get("cur")
        if when is None or when.astimezone(tz).date() not in days:
            continue
        if isinstance(title, str) and title.strip() and isinstance(currency, str) and currency:
            titles = calendar["events_today"].setdefault(currency, [])
            if title not in titles:
                titles.append(title)
    return calendar, problems


def _candidates(done: Sequence[tuple]) -> list[tuple]:
    """The picks among the rows of `done` (inst, last, advice, liquid, earnings_date, checked, file), as rank_top wants
    them: (inst, advice, last, earnings_date, checked)."""
    return [(inst, advice, last, earnings_date, checked)
            for inst, last, advice, liquid, earnings_date, checked, _file in done
            if advice.verdict == BUY and advice.plan is not None and inst.tradable and liquid]


def _eu_earnings(symbols: Sequence[str], today: date, live: Live) -> dict[str, date]:
    """``calendar.yf_next_earnings`` for each symbol while the budget lasts (`live.eu_budget_s` for all of them): the
    dates it found. A symbol it knows nothing of stays unchecked: yfinance cannot say that none is coming."""
    started, found = live.clock(), {}
    for symbol in symbols:
        if live.clock() - started >= live.eu_budget_s:
            log.warning("deep: the EU earnings budget (%.0f s) ran out before %s", live.eu_budget_s, symbol)
            break
        day = cal.yf_next_earnings(symbol, today=today)
        if day is not None:
            found[symbol] = day
    return found


# what the nightly run does with the store and Telegram

def _queue_bar(rows: Sequence[Mapping]) -> str | None:
    """The newest closed daily bar (an ISO date) of the US stocks among the instrument `rows`: the last market to close
    each day, so a manual scan before its close still sees the previous day's bar and the nightly run sees a new one.
    Without US stocks, the newest of all rows; None when no row has a bar."""
    days = [r["d"] for r in rows if r.get("c") == "stock_us" and isinstance(r.get("d"), str)]
    days = days or [r["d"] for r in rows if isinstance(r.get("d"), str)]
    return max(days) if days else None


def _paper_step(store: kv.Store, ledger: dict, top: list[dict], rows: list[dict], now: datetime,
                data_ok: bool) -> list[dict]:
    """Queue the picks, take the new daily bars into the ledger and save it; returns the events of the update.

    The scan date is the RUN's date, never the last bar's (so a crypto entry cannot fill at an open that came before
    its pick). The picks are queued only from bars that are new: the ledger keeps `queue_bar`, the newest closed daily bar
    (_queue_bar) of the scan that last queued, and a scan on the same bar or an older one queues nothing. Otherwise a
    manual scan in the afternoon, which sees the same bars as last night's, would queue the next five picks of that same
    top under today's date, and the quota of five a scan date would leave nothing for the nightly run's own picks.
    The bars are fetched here as the source gives them, for the ledger's open trades and pending picks only:
    PriceStore repairs rows (an open, a high, a low), and the ledger wants to see the broken ones. That fetch failing
    for more than half of those symbols is a bad data day too (`data_ok` False: no trade closes for lack of data)."""
    today = now.date().isoformat()
    bar, queued = _queue_bar(rows), ledger.get("queue_bar")
    if bar is None or not isinstance(queued, str) or bar > queued:
        paper.queue_picks(ledger, top, today)
        if bar is not None:
            ledger["queue_bar"] = bar
    wanted = sorted({t["symbol"] for t in ledger["trades"] if t.get("status") == "open"}
                    | {p["symbol"] for p in ledger["pending"]})
    bars = prices.yf_download(wanted, period=PAPER_PERIOD, interval="1d") if wanted else {}
    if wanted and len(bars) * 2 < len(wanted):
        data_ok = False
    events = paper.update_daily(ledger, bars, {r["s"]: r["v"] for r in rows}, today, now=now, data_ok=data_ok)
    store.put_json(paper.LEDGER_KEY, ledger)
    return events


def _write_scorecard(out_dir: Path, ledger: dict, benchmark, generated_at: str) -> None:
    card = paper.scorecard(ledger, benchmark)                 # trades, avg_r and by_class are among its keys
    fsutil.write_json_atomic(Path(out_dir) / "scorecard.json",
                             {"schema": output.SCHEMA, "generated_at": generated_at, **card})


def _feed_event(event: Mapping, now: datetime) -> dict:
    """A paper event as the Azi feed shows it: detected now (its date is the bar's), never urgent (they concern the virtual
    ledger, not the owner's money), and with the booleans every radar event carries."""
    out = dict(event)
    if len(str(out.get("t") or "")) <= 10:
        out["t"] = now.strftime(_ISO)
    if out.get("severity") == "urgent":
        out["severity"] = "important"
    out["held"], out["starred"] = bool(out.get("held")), bool(out.get("starred"))
    return out


def _forward_events(store: kv.Store, events: list[dict], now: datetime, errors: dict) -> int:
    """Put the paper events (fara_date, possible splits, ...) into the live bundle's radar list, as the radar does with its
    own, so that the owner sees them. A bundle that cannot be read is left alone; there may be none yet (the radar has not
    run), then a bundle with just these events is made. An event with an id already in the list replaces it. The list
    keeps the FEED_MAX newest. Returns how many events went in."""
    bundle = _load(store, BUNDLE_KEY, errors)
    if bundle is _UNREADABLE:
        return 0
    bundle = bundle if bundle is not None else {"schema": output.SCHEMA, "radar": [], "market": [], "news": [],
                                                  "calendar": [], "earnings": [], "mood": {}, "meta": {}}
    fresh = [_feed_event(e, now) for e in events]
    ids = {e.get("id") for e in fresh}
    radar = [e for e in bundle.get("radar") or [] if isinstance(e, dict) and e.get("id") not in ids] + fresh
    if len(radar) > FEED_MAX:
        newest = {id(e) for e in sorted(radar, key=lambda e: str(e.get("t") or ""), reverse=True)[:FEED_MAX]}
        radar = [e for e in radar if id(e) in newest]
    store.put_json(BUNDLE_KEY, {**bundle, "radar": radar})
    return len(fresh)


def _carried(previous) -> list[str]:
    """The symbols a stored scan:plans carried for the owner and the ledger: those of its rows that are neither in its top
    nor in the market strip, which every scan includes anyway. [] for a scan:plans that is missing or unreadable."""
    if not isinstance(previous, dict):
        return []
    rows, top = previous.get("plans"), previous.get("top")
    symbols = list(rows) if isinstance(rows, dict) else [r.get("s") for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else []
    shown = {r.get("s") for r in top if isinstance(r, dict)} if isinstance(top, list) else set()
    return [s for s in symbols if isinstance(s, str) and s not in shown and s not in MARKET_SYMBOLS]


def _write_plans(store: kv.Store, out_dir: Path, latest: dict, today: str, symbols: Sequence, stats: dict,
                 row_stats: Callable[[str], dict | None] | None = None) -> int:
    """``scan:plans`` = {date, top (latest.top), plans: {symbol: plan_row}, stats}: a row for each symbol that has a file
    under `out_dir`, and the class statistics, the very object that is <out>/kb/stats.json. `row_stats(symbol)` gives
    the exact statistics pass 2 handed to the consultant for that instrument (``pipeline.stats_to_json``): they go into
    its row as ``stats``, and the radar's provisional verdict is built from them, so on the same bars it is the nightly
    verdict. A row without ``stats`` (no analysis) gets no provisional verdict. Returns the number of rows."""
    plans = {}
    for symbol in dict.fromkeys(s for s in symbols if isinstance(s, str) and s):
        doc = _read_inst(out_dir, symbol)
        if doc is not None:
            plans[symbol] = plan_row(doc)
            own = row_stats(symbol) if row_stats is not None else None
            if own is not None:
                plans[symbol]["stats"] = own
    store.put_json(PLANS_KEY, {"date": today, "top": latest["top"], "plans": plans, "stats": stats})
    return len(plans)


def _send_summary(live: Live, state, latest: dict, now: datetime, errors: dict) -> str:
    """The daily Telegram summary: "sent", "silent" (quiet hours), "off" (the owner switched Telegram off), "no_bot"
    (nothing configured), "unknown_settings" (``state:owner`` could not be read, so nobody knows whether to send) or
    "failed" (Telegram did not take it). The picks of a class that XTB does not offer as shares get a note."""
    bot = live.telegram
    if bot is None or not bot.enabled():
        return "no_bot"
    if state is _UNREADABLE:
        return "unknown_settings"
    prefs = _dict(_dict(_dict(state).get("settings")).get("alerts"))
    if prefs.get("telegram") is False:
        return "off"
    notes = {row["s"]: SUMMARY_NOTES[row["c"]] for row in latest["top"] if row.get("c") in SUMMARY_NOTES}
    text = notify.format_daily_summary(latest, live.base_url, suffixes=notes)
    silent = notify.quiet_now(prefs, now)
    if bot.send(text, silent=silent):
        return "silent" if silent else "sent"
    errors["telegram"] = "mesajul zilnic nu a putut fi trimis pe Telegram"
    return "failed"


def _live_extras(live: Live, *, now: datetime, out_dir: Path, latest: dict, rows: list[dict], frames: Mapping,
                 data_ok: bool, stats: dict, errors: dict[str, str],
                 row_stats: Callable[[str], dict | None] | None = None) -> dict:
    """What the nightly run does with the store and Telegram once its files are final (module docstring). Every step is
    on its own: a failure goes to `errors` and the others still run. A key that could not be read is not written, and
    the steps that depend on it are skipped: no paper step without the ledger, no message without the owner's alert
    settings (are they on, and when is it night). Returns what was done, for the summary."""
    store, today, top = live.store, now.date().isoformat(), latest["top"]
    report: dict = {"paper": None, "scorecard": False, "plans": 0, "feed": 0, "telegram": "off"}
    state = _load(store, OWNER_KEY, errors)
    ledger = _load(store, paper.LEDGER_KEY, errors)
    if ledger is not _UNREADABLE:
        ledger = paper.new_ledger() if ledger is None else ledger
        events = _attempt(errors, paper.LEDGER_KEY, _paper_step, store, ledger, top, rows, now, data_ok)
        if events is not _FAILED:
            report["paper"] = {"open": sum(t.get("status") == "open" for t in ledger["trades"]),
                               "pending": len(ledger["pending"]), "events": len(events)}
            report["scorecard"] = _attempt(errors, "scorecard", _write_scorecard, out_dir, ledger, frames.get("^GSPC"),
                                           latest["generated_at"]) is not _FAILED
            if events:
                fed = _attempt(errors, BUNDLE_KEY, _forward_events, store, events, now, errors)
                report["feed"] = 0 if fed is _FAILED else fed
    symbols = [row["s"] for row in top] + list(MARKET_SYMBOLS)           # + what the owner and the ledger hold
    if isinstance(state, dict):
        symbols += [p.get("symbol") for p in state.get("positions") or [] if isinstance(p, dict)]
        symbols += list(state.get("stars") or [])
    if isinstance(ledger, dict):
        symbols += [t.get("symbol") for t in ledger.get("trades") or [] if t.get("status") == "open"]
        symbols += [p.get("symbol") for p in ledger.get("pending") or []]
    previous = None
    if state is _UNREADABLE or ledger is _UNREADABLE:
        # what the owner or the ledger hold is unknown tonight, and their positions must not lose their plans: the symbols
        # the last scan carried for them stay. If that scan:plans cannot be read either, it is not rewritten (its reason
        # is in `errors`): a write over a value that was never read could drop them for good.
        previous = _load(store, PLANS_KEY, errors)
        symbols += _carried(previous)
    if previous is not _UNREADABLE:
        plans = _attempt(errors, PLANS_KEY, _write_plans, store, out_dir, latest, today, symbols, stats, row_stats)
        report["plans"] = 0 if plans is _FAILED else plans
    sent = _attempt(errors, "telegram", _send_summary, live, state, latest, now, errors)
    report["telegram"] = "failed" if sent is _FAILED else sent
    return report


def deep(universe_mode: str = "full", out_dir: Path = config.WEB_DATA, workers: int | None = None,
         refresh: bool = True, *, now: datetime | None = None, calendar: Mapping | None = None,
         live: Live | None = None, stats_sink: dict | None = None) -> dict:
    """The deep scan (module docstring) into `out_dir`. Returns the summary.

    workers: pass-1 processes (None: default_workers(); 1: no subprocess). refresh: download new prices (False:
    the cache only). now: the scan's clock, a time with a zone (default: now); it decides which bars are closed and
    which weeks and months are over, stamps the files (generated_at) and dates the calendar. calendar: the earnings
    and the high-impact events of today and tomorrow (see pipeline.earnings_of); without one, both are unknown, unless
    `live` is given: then they are read (build_calendar). live: the store and Telegram of the nightly run (see the
    module docstring); None: the files only, offline, as the tests and `--no-refresh` run it. stats_sink: a dict that
    receives ``{symbol: pipeline.stats_to_json(...)}`` for every instrument that got an analysis (for a small
    universe: the crypto job puts them into the rows of scan:plans it rewrites).
    """
    started = time.perf_counter()
    now = _utc(now)
    out_dir = Path(out_dir)
    insts = list(load_universe(universe_mode))
    known = {i.symbol: i for i in static_instruments()} | {i.symbol: i for i in insts}
    context = tuple(dict.fromkeys(daily.MOOD_SYMBOLS + MARKET_SYMBOLS + FX_SYMBOLS))
    symbols = list(dict.fromkeys([i.symbol for i in insts] + list(context)))
    log.info("deep: %d instruments, %d symbols with the market context", len(insts), len(symbols))

    store = PriceStore()
    frames = store.daily(symbols, refresh=refresh)
    wanted = set(symbols)
    errors = {s: str(why) for s, why in dict(getattr(store, "errors", None) or {}).items() if s in wanted}
    data_ok = len(errors) * 2 <= len(symbols)           # at least half of the run's price fetches are fresh
    closed: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        frame = frames.get(symbol)
        if frame is None:
            continue
        try:
            closed[symbol] = sessions.closed_daily(frame, known.get(symbol) or {"symbol": symbol}, now)
        except Exception as exc:
            errors[symbol] = pipeline.failure(exc)
    for inst in insts:
        frame = frames.get(inst.symbol)
        if frame is None or not len(frame):
            errors.setdefault(inst.symbol, NO_DATA)
        elif not len(closed.get(inst.symbol, ())):         # every bar still forming: a listing on its first day
            errors.setdefault(inst.symbol, NOT_CLOSED)
    fx = _fx(closed)
    fx_to_eur = {currency: 1.0 / rate for currency, rate in fx.items()}
    for currency in sorted({pipeline.base_currency(i.currency) for i in insts if i.cls in config.LIQ_MIN}
                           - set(fx_to_eur)):
        log.warning("deep: no EUR rate for %s, so the liquidity of its instruments is not judged", currency)

    generated_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_root = Path(config.VAR) / "tmp"
    _sweep_tmp(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=TMP_PREFIX, dir=tmp_root, ignore_cleanup_errors=True) as tmp:
        tasks = [(inst, closed[inst.symbol], tmp, now) for inst in insts if len(closed.get(inst.symbol, ()))]
        results = _pass1_all(tasks, workers)
        log.info("deep: pass 1 done for %d instruments in %.0f s", len(results), time.perf_counter() - started)
        passes = [p for inst in insts if (p := results.get(inst.symbol, (None, None))[0]) is not None]
        pool = pipeline.pools(passes)
        if calendar is None and live is not None:
            calendar, problems = build_calendar(insts, now)
            errors.update(problems)                 # the files are still written: those instruments stay unchecked
        mood = daily.market_mood({s: closed[s] for s in daily.MOOD_SYMBOLS if s in closed},
                                 events=pipeline.events_of(calendar, "USD"))

        # pass 2, and every finished file in the temporary folder: whether they replace the published ones is
        # decided once the whole universe is known
        finished = Path(tmp) / "done"

        def finish(inst, calendar):
            """Pass 2 and the finished file of one instrument, in `finished`: its row of `done`."""
            p, error = results.get(inst.symbol, (None, None))
            advice, signal_rows, file = pipeline.no_analysis(), [], None
            if p is not None and p.ok:
                try:
                    advice, signal_rows = pipeline.pass2(p, pool, mood["level"], fx_to_eur, calendar,
                                                         scan_date=now.date())
                except Exception as exc:        # e.g. advise's ValueError for a flat series (no ATR)
                    error = pipeline.failure(exc)
            last = p.last if p is not None else {}
            liquid = _liquid(inst, p, fx_to_eur)
            day, checked = pipeline.earnings_of(calendar, inst.symbol)
            earnings_date = day.isoformat() if day else None
            if p is not None and p.detail_path is not None:
                try:
                    partial = json.loads(fsutil.read_bytes(p.detail_path).decode("utf-8"))
                    output.write_inst(finished, slug(inst.symbol), output.finish_inst(
                        partial, generated_at=generated_at, liquid=liquid, earnings_date=earnings_date,
                        earnings_checked=checked, advice=advice, signal_rows=signal_rows))
                    file = finished / f"{slug(inst.symbol)}.json"
                except Exception as exc:        # no file for it, the run goes on: the row says FĂRĂ ANALIZĂ
                    error, advice = pipeline.failure(exc), pipeline.no_analysis()
            if error:
                errors[inst.symbol] = error
                log.warning("deep: %s: %s", inst.symbol, error)
            return inst, last, advice, liquid, earnings_date, checked, file

        done = [finish(inst, calendar) for inst in insts]
        if live is not None:
            # the EU names of the top have no Nasdaq date: ask yfinance, within the budget, and run pass 2 again for
            # each date found, so that the flag, the file and the row agree
            eu = [c[0].symbol for c in pipeline.rank_top(_candidates(done), key=lambda c: c[:2])
                  if c[0].cls == "stock_eu"]
            found = _eu_earnings(eu, now.date(), live) if eu else {}
            if found:
                dates = calendar.get("earnings") if isinstance(calendar, Mapping) else None
                calendar = {**(calendar if isinstance(calendar, Mapping) else {}),
                            "earnings": {**(dates if isinstance(dates, Mapping) else {}),
                                         **{s: (day, True) for s, day in found.items()}}}
                done = [finish(row[0], calendar) if row[0].symbol in found else row for row in done]

        # over the failure share, the published analysis stays when it is no poorer than this one (a first run that
        # Yahoo refused entirely must not hold back every later one)
        failed = sum(i.symbol in errors for i in insts)
        over = too_many_failures(failed, len(insts))
        analysed = sum(advice.verdict != NO_ANALYSIS for _, _, advice, *_ in done)
        published = _published_analysed(out_dir / "latest.json") if over else None
        keep = published is not None and published >= analysed
        if over:
            log.error("deep: %d of %d instruments failed, more than %.0f%%: %s", failed, len(insts),
                      MAX_FAILED_SHARE * 100,
                      f"{out_dir} keeps the previous analysis ({published} analysed, this one {analysed})" if keep
                      else "there is no analysis as good to keep, so this one is written")
        analysed_symbols = {row[0].symbol for row in done if row[2].verdict != NO_ANALYSIS}

        def stats_of(symbol: str) -> dict | None:
            """What pass 2 handed to the consultant for `symbol` (pipeline.signal_stats), as JSON; None for an
            instrument without an analysis."""
            p = results.get(symbol, (None, None))[0]
            if symbol not in analysed_symbols or p is None or not p.ok:
                return None
            return pipeline.stats_to_json(pipeline.signal_stats(p, pool))

        if stats_sink is not None:
            stats_sink.update({s: own for s in analysed_symbols if (own := stats_of(s)) is not None})
        stats = None
        if not keep:
            stats = pipeline.class_stats(pool, pipeline.base_pools(passes))
            _write_kb(out_dir, stats)
            if universe_mode == "full":             # a smaller universe's totals would not do to tune the scale
                _write_totals(done, generated_at)
        rows, candidates = [], []
        for inst, last, advice, liquid, earnings_date, checked, file in done:
            if not keep:
                target = out_dir / "inst" / f"{slug(inst.symbol)}.json"
                if file is not None:
                    try:
                        _publish(file, target)
                    except Exception as exc:    # its old file goes too: the row says FĂRĂ ANALIZĂ
                        errors[inst.symbol] = pipeline.failure(exc)
                        log.warning("deep: %s: %s", inst.symbol, errors[inst.symbol])
                        advice, file = pipeline.no_analysis(), None
                if file is None:
                    _remove(target)
            rows.append(output.instrument_row(inst, last, advice, liquid))
            if advice.verdict == BUY and advice.plan is not None and inst.tradable and liquid:
                candidates.append((inst, advice, last, earnings_date, checked))
        if not keep and universe_mode == "full":
            # the files of instruments that left the universe (a smaller universe run into the same folder, such
            # as `--universe mini`, leaves the full one's files alone)
            current = {slug(i.symbol) for i in insts}
            for path in sorted((out_dir / "inst").glob("*.json")):
                if path.stem not in current:
                    _remove(path)

        top = [output.top_row(inst, last, advice, earnings_date, checked)
               for inst, advice, last, earnings_date, checked in pipeline.rank_top(candidates, key=lambda c: c[:2])]
        counts = {"total": len(rows), "analysed": sum(r["v"] != "N" for r in rows),
                  "buy": sum(r["v"] == "B" for r in rows), "sell": sum(r["v"] == "S" for r in rows)}
        latest = {"schema": output.SCHEMA, "generated_at": generated_at, "mood": mood,
                  "fx": {currency: output.r6(rate) for currency, rate in fx.items()},
                  "markets": _market_rows(closed, results, known), "top": top, "instruments": rows,
                  "counts": counts, "errors": dict(sorted(errors.items()))}
        report = None
        if live is not None and not over:            # a run over the failure share is not published: nothing goes out
            report = _live_extras(live, now=now, out_dir=out_dir, latest=latest, rows=rows, frames=frames,
                                  data_ok=data_ok, stats=output._stats_file(stats), errors=errors,   # = kb/stats.json
                                  row_stats=stats_of)
            latest["errors"] = dict(sorted(errors.items()))      # with what the extra steps could not do
        if not keep:
            output.write_latest(out_dir / "latest.json", latest)
    summary = {"instruments": counts["total"], "analysed": counts["analysed"], "buy": counts["buy"],
               "sell": counts["sell"], "errors": len(errors), "failed": sum(i.symbol in errors for i in insts),
               "kept_previous": keep, "mood": mood["level"], "top": [t["s"] for t in top],
               "seconds": round(time.perf_counter() - started, 1)}
    if live is not None:
        summary["live"] = report if report is not None else {"skipped": "prea multe instrumente fără date"}
    return summary


def crypto_groups(symbols: Iterable[str]) -> dict[str, int]:
    """{symbol: group number}: the sorted symbols dealt round-robin over the CRYPTO_GROUPS groups of the store, so that a
    symbol keeps its group (the universe changes a few times a year) and the groups are as even as they can be."""
    return {symbol: k % CRYPTO_GROUPS for k, symbol in enumerate(sorted(symbols))}


def crypto(*, now: datetime | None = None, workers: int | None = None, refresh: bool = True,
           store: kv.Store | None = None) -> dict:
    """The crypto job (every 4 hours): the deep scan of the ``fx_crypto`` universe (crypto, forex, commodities) into a
    temporary folder, so web/data stays as the nightly deploy left it, then to the store: ``inst:grp:0`` .. ``inst:grp:15``
    ({symbol: instrument file}, the universe's sorted symbols dealt round-robin, so a symbol keeps its group), ``inst:index``
    ({symbol: group}) and the matching rows of the stored ``scan:plans`` (a row is a symbol already in it; the top and the
    other rows stay). An instrument without a file this run is left out of its group, never shown with an older day's
    advice. A scan over the failure share writes nothing (``kept_previous``: the stored copies are no worse); a
    ``scan:plans`` that cannot be read is not written. The calendar is the week's events only (no US stocks here).

    Returns ``{"job", "instruments", "analysed", "failed", "kept_previous", "store_failed", "groups", "plans", "errors",
    "seconds"}``; `store_failed` is true when a write to the store failed."""
    started = time.perf_counter()
    now = _utc(now)
    store = kv.from_env() if store is None else store
    insts = list(load_universe("fx_crypto"))
    calendar, errors = build_calendar(insts, now)
    summary: dict = {"job": "crypto", "kept_previous": False, "store_failed": False, "groups": 0, "plans": 0}
    tmp_root = Path(config.VAR) / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=TMP_PREFIX + "crypto-", dir=tmp_root, ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "data"
        sink: dict[str, dict] = {}
        scan = deep("fx_crypto", out_dir=out, workers=workers, refresh=refresh, now=now, calendar=calendar,
                    stats_sink=sink)
        summary.update({k: scan[k] for k in ("instruments", "analysed", "failed")})
        if too_many_failures(scan["failed"], scan["instruments"]):
            summary["kept_previous"] = True
            log.error("crypto: %d of %d instruments failed, more than %.0f%%: the stored copies stay", scan["failed"],
                      scan["instruments"], MAX_FAILED_SHARE * 100)
        else:
            group_of = crypto_groups(i.symbol for i in insts)
            docs = {s: doc for s in group_of if (doc := _read_inst(out, s)) is not None}
            groups = [{s: doc for s, doc in docs.items() if group_of[s] == n} for n in range(CRYPTO_GROUPS)]
            writes = [_attempt(errors, f"inst:grp:{n}", store.put_json, f"inst:grp:{n}", members)
                      for n, members in enumerate(groups)]
            writes.append(_attempt(errors, INDEX_KEY, store.put_json, INDEX_KEY, {s: group_of[s] for s in docs}))
            summary["groups"] = sum(w is not _FAILED for w in writes[:-1])
            plans = _load(store, PLANS_KEY, errors)                 # None: no nightly scan yet; _UNREADABLE: hands off
            if isinstance(plans, dict) and isinstance(plans.get("plans"), dict):
                matching = [s for s in docs if s in plans["plans"]]
                for s in matching:
                    plans["plans"][s] = plan_row(docs[s])
                    if sink.get(s) is not None:                         # with this run's statistics, as the nightly rows
                        plans["plans"][s]["stats"] = sink[s]
                if matching:
                    writes.append(_attempt(errors, PLANS_KEY, store.put_json, PLANS_KEY, plans))
                    summary["plans"] = len(matching) if writes[-1] is not _FAILED else 0
            summary["store_failed"] = any(w is _FAILED for w in writes)
    summary.update({"errors": errors, "seconds": round(time.perf_counter() - started, 1)})
    return summary


def radar(*, now: datetime | None = None, store: kv.Store | None = None, telegram: notify.Telegram | None = None,
          fetchers: live_data.LiveFetchers | None = None, force_telegram: bool = False) -> dict:
    """The 15-minute radar: ``trader.radar.run(store, fetch_intraday, fetch_movers, telegram, now=now)`` with the real
    fetchers (``trader.data.live``). Returns its summary, ``{"job", "events", "alerts_sent", "watch", "errors",
    "seconds"}``, lists counted; the errors are the radar's own and the fetchers'. What the radar's sub-steps do wrong goes
    to ``meta.errors`` and does not fail the job; a StoreError does (see main). ``trader.radar`` is imported here, not at
    the top, so that the other jobs run without it. The bot is real only in the cloud or with `force_telegram` (_telegram);
    on the laptop the radar gets one with no token and sends nothing."""
    started = time.perf_counter()
    now = _utc(now)
    store = kv.from_env() if store is None else store
    telegram = _telegram(force_telegram) if telegram is None else telegram
    fetchers = live_data.LiveFetchers() if fetchers is None else fetchers
    result = importlib.import_module("trader.radar").run(store, fetchers.intraday, fetchers.movers, telegram, now=now)
    result = result if isinstance(result, Mapping) else {}

    def count(value):
        return len(value) if isinstance(value, (list, tuple, set, dict)) else value

    problems = result.get("errors")
    problems = list(problems) if isinstance(problems, (list, tuple)) else []
    return {"job": "radar", "events": count(result.get("events")), "alerts_sent": count(result.get("alerts_sent")),
            "watch": count(result.get("watch")), "errors": [str(e)[:pipeline.ERROR_MAX] for e in problems + fetchers.errors],
            "seconds": round(time.perf_counter() - started, 1)}


DAYPLAN_NO_DATA = "datele de preț nu s-au putut citi: planul zilei nu s-a putut face"


class _NoData(Exception):
    """Less than half of the plan's instruments have price data: Yahoo (or the network) is down, not a few symbols."""


def _dayplan_rows(source, entries: Sequence[dict], ledger: list, now: datetime, errors: dict) -> list[dict]:
    """The new ledger rows: the entries that are due (``dp.due_entries``: the items of the stored plans and of
    ``dayplan:pending``, EVAL_DELAY after the exit time of their plan, with no ledger row yet), each plan's day simulated on
    the real hourly bars. A plan whose bars cannot be read adds no rows and leaves its items waiting in ``dayplan:pending``
    for a later run (they are parked there before their plan is replaced); an item still without bars NO_DATA_DAYS after
    its plan's exit time gets a final "fără date" row."""
    groups: dict[tuple, list[dict]] = {}
    for entry in dp.due_entries(entries, ledger, now):
        groups.setdefault((entry["date"], entry["session"]), []).append(entry)
    rows: list[dict] = []
    for (day, session), group in sorted(groups.items()):
        found: list[dict] = []
        try:
            first = date.fromisoformat(day) - timedelta(days=1)
            frames, problems = source.hourly(sorted({e["item"]["s"] for e in group}), first.isoformat())
            errors.update({f"{session}:{symbol}": why for symbol, why in problems.items()})
            found = dp.evaluate({"date": day, "session": session}, [e["item"] for e in group], frames)
        except Exception as exc:                        # one plan's bars must not cost the rows of the others
            errors[f"{session}:{day}"] = _problem(exc)
            log.error("dayplan: the plan of %s %s cannot be evaluated: %s", session, day, errors[f"{session}:{day}"])
        rows += found
        have = {row["s"] for row in found}
        rows += dp.no_data_rows([e for e in group if e["item"]["s"] not in have], now)
    return rows


def _dayplan_rates(session: str, source, errors: dict) -> dict:
    """The daily bars of the EUR rates (``dp.RATE_SYMBOLS``), the only daily bars the plan reads: a rate whose refresh
    reported an error is left out (it may be days old), and a source that fails leaves the plan with the EUR instruments."""
    symbols = list(dp.RATE_SYMBOLS.values())
    try:
        frames, problems = source.daily(symbols)
    except Exception as exc:
        errors[f"{session}:rates"] = _problem(exc)
        log.error("dayplan: the EUR rates: %s", errors[f"{session}:rates"])
        return {}
    errors.update({f"{session}:{symbol}": why for symbol, why in problems.items() if symbol in symbols})
    return {symbol: frame for symbol, frame in frames.items() if symbol not in problems}


def _dayplan_plan(session: str, now: datetime, source, paper, notes: dict, errors: dict) -> dict:
    """The plan of `session` from the hourly bars of its instruments (the levels, the stats and the price check all come
    from them) and the daily bars of the EUR rates, with ``dp.make_plan``. A symbol without data is a skipped line; fewer
    than half of the instruments with hourly bars is _NoData."""
    instruments = dp.plan_instruments(session)
    hourly, problems = source.hourly([i.symbol for i in instruments])
    names = {i.symbol for i in instruments}
    errors.update({f"{session}:{symbol}": why for symbol, why in problems.items() if symbol in names})
    if 2 * sum(1 for i in instruments if i.symbol in hourly) < len(instruments):
        raise _NoData(DAYPLAN_NO_DATA)
    daily = _dayplan_rates(session, source, errors)
    today = now.astimezone(ZoneInfo(dp.SESSIONS[session].tz)).date()
    return dp.make_plan(session, now, daily=daily, hourly=hourly, errors=problems, earnings=source.earnings(today),
                        paper=paper, notes=notes)


def _lost(errors: dict, message: str) -> None:
    """Items of an old plan that cannot be kept for the paper ledger: a clear entry in errors["parking"] and in the log.
    Today's plan is published all the same."""
    errors["parking"] = f"{errors['parking']}; {message}" if "parking" in errors else message
    log.error("dayplan: %s", message)


def dayplan(session: str | None = None, *, now: datetime | None = None, store: kv.Store | None = None,
            telegram: notify.Telegram | None = None, source=None, force_telegram: bool = False) -> dict:
    """The day's plan (``trader.dayplan``): before the session opens, 0-2 setups to place at XTB as pending orders.

    In order: (1) what is due is evaluated: the items of the stored plans (``dayplan:eu``, ``dayplan:us``) and of
    ``dayplan:pending`` that are EVAL_DELAY past the exit time of their plan, simulated on the real hourly bars; (2) the new
    rows are written to ``dayplan:ledger`` (a ledger that cannot be read is neither used nor written); (3)
    ``dayplan:pending`` is written: what still waits, plus the items of the plan that today's replaces and that have no
    ledger row yet, so no item is lost with the old plan; (4) only then is the plan of `session` ("eu", or "us"; by default
    "eu" before 12:00 in Berlin) built, with the paper score of the last 20 days, and written to ``dayplan:eu`` or
    ``dayplan:us``; (5) the Telegram message, only in the cloud or with `force_telegram` (_telegram): a run on the laptop
    sends nothing.

    The plan is published (written and sent) only BEFORE its session opens: a run after the open, late or by hand, still
    evaluates but writes no plan, sends nothing and logs "plan întârziat, nepublicat" (the summary says `late`, and counts
    the items the plan would have had). No plan is made at the weekend, and none when the price data is down (_NoData: a
    short warning goes out instead). When the old plan's items cannot be parked (the pending list or the old plan cannot be
    read, or the pending list cannot be written) today's plan is published all the same, and the loss is a clear entry in
    ``errors["parking"]`` and in the log (a failed write also sets `store_failed`). Each step fails alone, its failure goes
    to ``errors``. Returns ``{"job", "session", "date", "weekend", "late", "published", "items", "skipped", "analysed",
    "eligible", "candidates", "ledger_added", "ledger_rows", "pending", "parked", "telegram", "data_failed",
    "store_failed", "errors", "seconds"}``; `source` is ``dp.LiveSource()`` unless a test gives its own."""
    started = time.perf_counter()
    now = _utc(now)
    session = dp.default_session(now) if session is None else session
    store = kv.from_env() if store is None else store
    telegram = _telegram(force_telegram) if telegram is None else telegram
    source = dp.LiveSource() if source is None else source
    errors: dict[str, str] = {}
    today = now.astimezone(ZoneInfo(dp.SESSIONS[session].tz)).date()
    notes: dict = {}
    writes: list = []
    ledger = _load(store, dp.LEDGER_KEY, errors, list)
    pending = _load(store, dp.PENDING_KEY, errors, list)
    stored = {key: _load(store, dp.plan_key(key), errors) for key in dp.PLAN_ORDER}
    parked_before = pending if isinstance(pending, list) else []
    waiting = dp.merge_entries(parked_before, *(dp.entries_of(plan) for plan in stored.values() if isinstance(plan, dict)))
    added, paper, shown = 0, None, ledger
    if ledger is not _UNREADABLE:                                               # (1) and (2)
        ledger = shown = [] if ledger is None else ledger
        rows = _attempt(errors, "ledger", _dayplan_rows, source, waiting, ledger, now, errors)
        if rows is not _FAILED and rows:
            merged = dp.merge_ledger(ledger, rows)
            wrote = _attempt(errors, dp.LEDGER_KEY, store.put_json, dp.LEDGER_KEY, merged)
            writes.append(wrote)
            shown, added = merged, len(rows)
            if wrote is not _FAILED:
                ledger = merged                                                 # what the store holds now
        paper = dp.paper_summary(shown, today)
    done = set() if ledger is _UNREADABLE else {dp.ledger_key(row) for row in ledger if isinstance(row, Mapping)}
    weekday = today.weekday() < 5
    late = weekday and now >= dp.session_open(today, session)
    plan = None
    data_failed = False
    if weekday:
        try:
            plan = _dayplan_plan(session, now, source, paper, notes, errors)
        except _NoData as exc:
            data_failed, errors["plan"] = True, str(exc)
        except Exception as exc:
            data_failed, errors["plan"] = True, _problem(exc)
            log.error("dayplan: %s", errors["plan"])
    publish = plan is not None and not late
    if late:
        log.warning("dayplan: plan întârziat, nepublicat (sesiunea %s s-a deschis la %s UTC, acum e %s UTC)", session,
                    dp.session_open(today, session).strftime("%H:%M"), now.strftime("%H:%M"))
    parked: list[dict] = []                                                     # (3)
    old = stored[session]
    if publish:
        if old is _UNREADABLE:
            _lost(errors, f"planul vechi {dp.plan_key(session)} nu s-a putut citi: pozițiile lui neevaluate nu se pot păstra")
        elif isinstance(old, dict) and old.get("date") != today.isoformat():
            parked = [e for e in dp.entries_of(old) if dp.entry_key(e) not in done]
    kept = [e for e in dp.merge_entries(parked_before) if dp.entry_key(e) not in done]
    new_pending = dp.merge_entries(kept, parked)
    where = f"din planul {old.get('date')} {session}" if isinstance(old, dict) else f"din planul vechi {session}"
    if pending is _UNREADABLE:
        if parked:
            _lost(errors, f"lista {dp.PENDING_KEY} nu s-a putut citi: {len(parked)} poziții {where} nu se pot păstra")
    elif new_pending != (pending or []):
        wrote = _attempt(errors, dp.PENDING_KEY, store.put_json, dp.PENDING_KEY, new_pending)
        writes.append(wrote)
        if wrote is _FAILED and parked:
            _lost(errors, f"lista {dp.PENDING_KEY} nu s-a putut scrie: {len(parked)} poziții {where} nu se păstrează")
    sent = "off"                                                                # (4) and (5)
    if publish:
        key = dp.plan_key(session)
        writes.append(_attempt(errors, key, store.put_json, key, plan))
        text = dp.format_message(plan)
    elif data_failed and not late:
        text = f"{dp.message_head(session, today)}\n{DAYPLAN_NO_DATA[0].upper()}{DAYPLAN_NO_DATA[1:]}."
    else:
        text = None                                     # the weekend, or a late run: nothing to say
    if text is not None and telegram.enabled():
        delivered = _attempt(errors, "telegram", telegram.send, html.escape(text, quote=False))
        sent = "sent" if delivered is True else "failed"
    return {"job": "dayplan", "session": session, "date": today.isoformat(), "weekend": not weekday, "late": late,
            "published": publish, "items": None if plan is None else len(plan["items"]),
            "skipped": None if plan is None else len(plan["skipped"]), "analysed": notes.get("analysed", 0),
            "eligible": notes.get("eligible", []), "candidates": notes.get("candidates"), "ledger_added": added,
            "ledger_rows": None if shown is _UNREADABLE else len(shown),
            "pending": None if pending is _UNREADABLE else len(new_pending), "parked": len(parked), "telegram": sent,
            "data_failed": data_failed, "store_failed": any(w is _FAILED for w in writes), "errors": errors,
            "seconds": round(time.perf_counter() - started, 1)}


TELEGRAM_HELP = ("trimite pe Telegram și de pe acest calculator (doar pentru probe manuale; în cloud merge singur, "
                 "iar local nu se trimite nimic)")


def _rescore_command(args: argparse.Namespace) -> tuple[dict, int]:
    """``deep --rescore``: the calibration table (`rescore`) of the totals the last full scan saved. Exits with
    FAILED_EXIT when there are none (or they cannot be read)."""
    path = Path(config.VAR) / TOTALS_FILE
    try:
        saved = json.loads(fsutil.read_bytes(path).decode("utf-8"))
        rows = list(saved["rows"])
        table = rescore(rows)
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as exc:
        return {"job": "deep", "error": f"no saved totals to rescore in {path} ({_problem(exc)}): "
                                        f"run `deep --universe full` first"}, FAILED_EXIT
    low, high = RESCORE_SHARE
    return {"job": "deep", "rescore": {"generated_at": saved.get("generated_at"), "scale": saved.get("scale"),
                                       "analysed": len(rows), "scales": table,
                                       "in_range": [r["scale"] for r in table if low <= r["share"] <= high]}}, 0


def _deep_command(args: argparse.Namespace) -> tuple[dict, int]:
    if args.rescore:        # nothing is downloaded, analysed or written: no store, no Telegram
        return _rescore_command(args)
    live = None
    if args.refresh:        # --no-refresh is the offline run: no calendar, no store, no Telegram, nothing sent
        live = Live(kv.from_env(), _telegram(args.telegram), os.environ.get("TRADER_BASE_URL", "").strip())
    summary = deep(args.universe, out_dir=args.out, workers=args.workers, refresh=args.refresh, live=live)
    return summary, FAILED_EXIT if too_many_failures(summary["failed"], summary["instruments"]) else 0


def _crypto_command(args: argparse.Namespace) -> tuple[dict, int]:
    summary = crypto(workers=args.workers, refresh=args.refresh)
    return summary, FAILED_EXIT if summary["kept_previous"] else STORE_FAILED_EXIT if summary["store_failed"] else 0


def _radar_command(args: argparse.Namespace) -> tuple[dict, int]:
    return radar(force_telegram=args.telegram), 0


def _dayplan_command(args: argparse.Namespace) -> tuple[dict, int]:
    summary = dayplan(args.session, force_telegram=args.telegram)
    return summary, STORE_FAILED_EXIT if summary["store_failed"] else FAILED_EXIT if summary["data_failed"] else 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m trader.jobs deep [--universe full|mini|fx_crypto] [--out DIR] [--workers N] [--no-refresh]``,
    ``python -m trader.jobs deep --rescore`` (the calibration table of the saved totals: see `rescore`),
    ``python -m trader.jobs crypto [--workers N] [--no-refresh]``, ``python -m trader.jobs radar`` and
    ``python -m trader.jobs dayplan [--session eu|us] [--telegram]``.
    Prints the summary as one JSON line, the last line of standard output. Exits with FAILED_EXIT when more than
    MAX_FAILED_SHARE of the universe failed (the previous analysis was kept, or there was none as good to keep), and with
    STORE_FAILED_EXIT when the store is not configured (GitHub Actions without the Cloudflare secrets: the job does
    nothing), when the radar's run raises a StoreError, or when the crypto job or the day's plan could not write to it. The
    radar exits 0 otherwise, whatever its sub-steps did; the day's plan exits with FAILED_EXIT when the price data is down."""
    for stream in (sys.stdout, sys.stderr):     # Romanian text on a Windows console (cp1252) would crash print()
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m trader.jobs",
                                     description="TRADER: lucrările motorului de analiză.")
    jobs = parser.add_subparsers(dest="job", required=True, metavar="JOB")
    deep_args = jobs.add_parser("deep", help="analiza zilnică completă: latest.json, inst/*.json și kb/")
    deep_args.add_argument("--universe", choices=("full", "mini", "fx_crypto"), default="full",
                           help="instrumentele analizate (implicit: full)")
    deep_args.add_argument("--out", type=Path, default=config.WEB_DATA, help="dosarul în care se scriu datele")
    deep_args.add_argument("--workers", type=int, default=None, help="procese de lucru (implicit: nucleele - 1)")
    deep_args.add_argument("--no-refresh", dest="refresh", action="store_false",
                           help="doar prețurile din cache, fără descărcare (rulare offline: fără calendar, fără "
                                "magazin, fără Telegram)")
    deep_args.add_argument("--telegram", action="store_true", help=TELEGRAM_HELP)
    deep_args.add_argument("--rescore", action="store_true",
                           help="nu descarcă și nu analizează nimic: din totalurile salvate de ultima rulare completă "
                                "(var/last_totals.json) arată, pentru scările 0,03 ... 0,10, verdictele și cota "
                                "instrumentelor lichide cu scor de cumpărare")
    crypto_args = jobs.add_parser("crypto", help="analiza crypto, forex și mărfuri, scrisă în magazin (grupurile inst:grp)")
    crypto_args.add_argument("--workers", type=int, default=None, help="procese de lucru (implicit: nucleele - 1)")
    crypto_args.add_argument("--no-refresh", dest="refresh", action="store_false",
                             help="doar prețurile din cache, fără descărcare")
    radar_args = jobs.add_parser("radar", help="radarul de 15 minute: alerte și datele live")
    radar_args.add_argument("--telegram", action="store_true", help=TELEGRAM_HELP)
    dayplan_args = jobs.add_parser("dayplan", help="planul zilei: 0-2 ordine de pus la XTB înainte de deschidere, plus jurnalul "
                                                   "pe hârtie")
    dayplan_args.add_argument("--session", choices=dp.PLAN_ORDER, default=None,
                              help="eu sau us (implicit: eu înainte de ora 12:00 la Berlin, altfel us)")
    dayplan_args.add_argument("--telegram", action="store_true", help=TELEGRAM_HELP)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    trader_log = logging.getLogger("trader")
    level = trader_log.level
    trader_log.setLevel(logging.INFO)
    command = {"deep": _deep_command, "crypto": _crypto_command, "radar": _radar_command, "dayplan": _dayplan_command}[args.job]
    try:
        summary, code = command(args)
    except StoreError as exc:               # no store (or a broken one): nothing saves the job's data, so it fails
        log.error("%s: %s", args.job, exc)
        summary, code = {"job": args.job, "error": _problem(exc)}, STORE_FAILED_EXIT
    finally:
        trader_log.setLevel(level)
    print(json.dumps(fsutil.json_safe(summary), ensure_ascii=False), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
