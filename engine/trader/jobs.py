"""Jobs for the command line: ``python -m trader.jobs deep --universe full --out web/data [--no-refresh]``.

The local server runs them as subprocesses and shows the last line of their standard output, a JSON summary; the
cloud workflows run them the same way.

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
   run's verdict and plan as today's (a full run also drops the files of instruments that left the universe);
8. a summary: ``{"instruments", "analysed", "buy", "sell", "errors", "failed", "kept_previous", "mood", "top",
   "seconds"}``.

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
import json
import logging
import math
import multiprocessing
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from trader import config, daily, fmt, fsutil, output, pipeline, sessions
from trader.consultant import BUY, NO_ANALYSIS
from trader.data.prices import PriceStore
from trader.universe import Instrument, load_universe, slug, static_instruments

__all__ = ["MARKET_SYMBOLS", "FX_SYMBOLS", "MAX_FAILED_SHARE", "FAILED_EXIT", "deep", "main", "too_many_failures"]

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


def deep(universe_mode: str = "full", out_dir: Path = config.WEB_DATA, workers: int | None = None,
         refresh: bool = True, *, now: datetime | None = None, calendar: Mapping | None = None) -> dict:
    """The deep scan (module docstring) into `out_dir`. Returns the summary.

    workers: pass-1 processes (None: default_workers(); 1: no subprocess). refresh: download new prices (False:
    the cache only). now: the scan's clock, a time with a zone (default: now); it decides which bars are closed and
    which weeks and months are over, stamps the files (generated_at) and dates the calendar. calendar: the earnings
    and the high-impact events of today and tomorrow (see pipeline.earnings_of); without one, both are unknown.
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
        mood = daily.market_mood({s: closed[s] for s in daily.MOOD_SYMBOLS if s in closed},
                                 events=pipeline.events_of(calendar, "USD"))

        # pass 2, and every finished file in the temporary folder: whether they replace the published ones is
        # decided once the whole universe is known
        finished = Path(tmp) / "done"
        done = []
        for inst in insts:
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
            done.append((inst, last, advice, liquid, earnings_date, checked, file))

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
        if not keep:
            _write_kb(out_dir, pipeline.class_stats(pool, pipeline.base_pools(passes)))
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
        if not keep:
            output.write_latest(out_dir / "latest.json", latest)
    return {"instruments": counts["total"], "analysed": counts["analysed"], "buy": counts["buy"],
            "sell": counts["sell"], "errors": len(errors), "failed": sum(i.symbol in errors for i in insts),
            "kept_previous": keep, "mood": mood["level"], "top": [t["s"] for t in top],
            "seconds": round(time.perf_counter() - started, 1)}


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m trader.jobs deep [--universe full|mini|fx_crypto] [--out DIR] [--workers N] [--no-refresh]``.
    Prints the summary as one JSON line, the last line of standard output. Exits with FAILED_EXIT when more than
    MAX_FAILED_SHARE of the universe failed (the previous analysis was kept, or there was none as good to keep)."""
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
                           help="doar prețurile din cache, fără descărcare")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    trader_log = logging.getLogger("trader")
    level = trader_log.level
    trader_log.setLevel(logging.INFO)
    try:
        summary = deep(args.universe, out_dir=args.out, workers=args.workers, refresh=args.refresh)
    finally:
        trader_log.setLevel(level)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return FAILED_EXIT if too_many_failures(summary["failed"], summary["instruments"]) else 0


if __name__ == "__main__":
    sys.exit(main())
