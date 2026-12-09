"""The deep scan's work per instrument, in two passes.

Pass 1 (``pass1``: one instrument at a time, in the job's worker processes) turns the instrument's closed daily bars
into the signal frame, the signals of every bar, what the price did after each of them (``validation.raw_stats``),
the levels a plan needs, and the instrument file without its advice. That file goes to a temporary folder
(``detail_path``), so the process pool does not ship about 100 KB per instrument back to the job. The statistics add
up across instruments, and the job sums them into one pool per asset class (``pools``).

Pass 2 (``pass2``: in the job's process, once the pools exist) shrinks every signal's record on the instrument
towards its class pool *without the instrument itself* (leave-one-out: in a small class such as forex, the indices,
the ETFs or the BVB the instrument's own record would otherwise count twice), and asks the consultant for the advice.

Rules from the reviews (docs/superpowers/plans/2026-12-07-m1-engine-core.md, the amendments for Tasks 10-13):

* only closed bars: the job hands pass1 the frame ``sessions.closed_daily`` left, so signals and statistics never see
  a bar that is still forming;
* forex and index volume is dropped (set to 0): a forex pair has no traded volume, and an index's is not volume
  anyone traded, so the volume family stays silent there and the chart shows none;
* signals: ``evaluate(frame, continuous=True)`` for the markets that trade around the clock (crypto, forex);
* statistics only from the bar where every indicator the registry reads is warm (STATS_START: the 461 bars of the
  EMA 200), for the baseline and the signals alike;
* levels: ``levels.sr_zones`` at the last bar and ``levels.nearest`` for the plan's support and resistance; the
  prior-period levels in the planning view for the next session (``as_of="next"``: the last bar is the previous
  day, the 52 weeks include it), with the previous week and month the last complete ones, as the app labels them;
  forex round numbers on the big figures (``round_step``); the pivot points of that same previous week
  (``week_pivots``). A week or month is complete once no bar of it can come any more: by the scan's clock when the
  job has one (``sessions.unfinished_from``, so a Friday holiday does not hold back the week before it), else when
  the last bar is its last trading day;
* figures: ``figures.display_figures(figs, n=3, now=last bar)``;
* the weekly trend: Monday-to-Sunday weeks (W-SUN), and ``trend_state`` with a 60-week warm-up (the default of 200
  would read 0 on anything shorter than about four years), so it reads 0 until the 61st week;
* a signal's sentence is the same in its row of the page and among the advice's reasons (``signal_sentence``); one
  that fired on the instrument without a measured occurrence says why (``unmeasured_ro``), where
  validation.sentence_ro would say it never appeared.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from trader import config, consultant, fmt, fsutil, output, sessions
from trader.analysis import candles, divergences, figures, levels, signals, structure
from trader.analysis import indicators as ind
from trader.analysis.levels import Zone
from trader.analysis.pivots import Pivot, known_pivots
from trader.consultant import NO_ANALYSIS, Advice, Context
from trader.universe import CLASSES, Instrument, slug
from trader.validation import Baseline, RawStats, SignalStats, forward_returns, raw_stats, sentence_ro, shrink

__all__ = ["Pass1", "pass1", "chart_only", "pass1_task", "pools", "base_pools", "pass2", "no_analysis", "rank_top",
           "class_stats", "signal_stats", "stats_to_json", "stats_from_json", "is_liquid", "base_currency",
           "earnings_of", "events_of", "events_for", "round_step", "week_pivots", "weekly_bars", "weekly_trend",
           "daily_trend", "failure", "signal_rows", "signal_sentence", "unmeasured_ro", "STATS_START",
           "UNMEASURED_RO"]

log = logging.getLogger(__name__)

OHLCV = ["open", "high", "low", "close", "volume"]
NO_VOLUME = frozenset({"forex", "index"})           # their volume is dropped
AROUND_THE_CLOCK = frozenset({"crypto", "forex"})   # evaluate(..., continuous=True)
# statistics start where every indicator the registry reads is warm: the EMA 200 (461 bars)
STATS_START = ind.warmup_of(sorted({col for s in signals.REGISTRY for col in s.inputs}))
WEEKLY_WARMUP = 60              # trend_state's warm-up on weekly bars: its first 60 values read 0
WEEKLY_MIN_BARS = WEEKLY_WARMUP + 1     # weekly bars the weekly trend needs: the first one past the warm-up
WEEKLY_PIVOT_K = 3              # swing pivots on weekly bars
FOREX_BIG_FIGURE = 20.0         # forex round numbers: steps of 0.01 under this price, of 1.0 from it up
ZONES_EACH_SIDE = 3             # zones in the file: the nearest 3 under the price and the nearest 3 over it
FIGURES_SHOWN = 3
DIVERGENCES_SHOWN = 3
MARKER_BARS = 150               # markers and divergences of the last 150 bars
STRUCTURE_MARKERS = frozenset({"bos_up", "bos_dn", "choch_up", "choch_dn"})
# a quote in a currency's hundredth: Yahoo's London prices are pence, US futures in cents report "USX"
SUBUNITS = {"GBp": ("GBP", 0.01), "USX": ("USD", 0.01)}
TOP_HEAD, TOP_CLASS_SHARE = 10, 0.4     # at most 40% of the first 10 top picks from one class
DIRECTIONS = {s.id: s.direction for s in signals.REGISTRY}
_FAMILY_ORDER = {family: i for i, family in enumerate(signals.FAMILIES)}
_PIVOT_KEYS = tuple(levels.pivot_points(1.0, 1.0, 1.0))
ERROR_MAX = 300                 # characters of an error message in latest.errors
_PAIR = re.compile(r"[A-Z]{6}=X")     # a forex pair's Yahoo symbol: EURUSD=X is EUR against USD
# The sentence of a signal that fired on the instrument but never where its record is measured (the bars from
# STATS_START on whose move PRIMARY_H days later is known), by the reason (unmeasured_ro): validation.sentence_ro's
# "nu a mai apărut" would deny the date the row shows.
UNMEASURED_RO = {
    "short": ("A apărut pe {name}, dar istoricul e prea scurt ca să fie măsurat aici; "
              "statistica vine din restul pieței."),
    "recent": ("A apărut pe {name} prea de curând: nu a trecut încă destul timp ca să se vadă ce a urmat; "
               "statistica vine din restul pieței."),
    "before": "A apărut pe {name} doar înainte de perioada măsurată aici; statistica vine din restul pieței.",
}


def _marker_of(sig: signals.Signal) -> tuple[str, str] | None:
    """(kind, id) of the chart marker a signal draws, or None: candle patterns (id without "cdl_"), figure
    confirmations (the figure kind), divergences and the structure breaks."""
    if sig.family == "candles":
        return ("candle", sig.id[4:]) if sig.id[4:] in candles.PATTERNS else None
    if sig.family == "figures":
        return "figure", sig.id[4:].rsplit("_", 1)[0]
    if sig.family == "divergences":
        return "divergence", sig.id
    return ("structure", sig.id) if sig.id in STRUCTURE_MARKERS else None


# (column in evaluate's frame, kind, id, label, direction), in registry order
_MARKERS = [(j, *found, s.label_ro, s.direction) for j, s in enumerate(signals.REGISTRY) if (found := _marker_of(s))]
_MARKER_COLUMNS = np.array([m[0] for m in _MARKERS], dtype=np.int64)


@dataclass
class Pass1:
    inst: Instrument
    ok: bool                        # False: too little history, or the analysis failed: chart only, FĂRĂ ANALIZĂ
    raw: dict                       # (signal_id, horizon) -> RawStats, the signals that fired in the statistics window
    base: dict                      # horizon -> Baseline
    active: dict[str, int]          # signal_id -> bars ago (0 = the last bar, 1 = the one before)
    last: dict                      # close, atr, chg_pct, traded_value_med20, weekly_trend, daily_trend,
                                    # last_swing_low, n_bars (closed bars), date (ISO, last bar), spark (30 closes)
    support: Zone | None
    resistance: Zone | None
    zones_above: list[Zone]         # every zone over the price (close under its middle), lowest first
    detail_path: Path | None        # the instrument file without advice and signals, written by pass1
    last_seen: dict[str, int] = field(default_factory=dict)    # signal_id -> epoch seconds of the last bar it fired
    seen_ago: dict[str, int] = field(default_factory=dict)     # signal_id -> bars since that bar (0 = the last bar)


# --------------------------------------------------------------------------------------------- small rules

def prepared(inst: Instrument, df: pd.DataFrame) -> pd.DataFrame:
    """The OHLCV columns as floats; the volume of a forex pair or an index set to 0 (it is no traded volume)."""
    bars = df[OHLCV].astype(float)
    return bars.assign(volume=0.0) if inst.cls in NO_VOLUME else bars


def round_step(inst: Instrument, close: float) -> float | None:
    """The round-number step for prior_levels: a forex pair's big figure (0.01 under 20, 1.0 from 20 up: EURUSD
    1.08 / 1.09, USDJPY 156 / 157); None (the price's own scale) for everything else."""
    if inst.cls != "forex":
        return None
    return 0.01 if close < FOREX_BIG_FIGURE else 1.0


def weekly_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Monday-to-Sunday weekly bars (W-SUN, right for 7-day markets and the same as W-FRI for 5-day ones): first
    open, highest high, lowest low, last close, summed volume. Weeks without a bar are left out."""
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df[list(agg)].resample("W-SUN").agg(agg).dropna()


def weekly_trend(df: pd.DataFrame) -> int:
    """The trend state (+1 / -1 / 0) of the weekly bars at the last one; 0 with fewer than WEEKLY_MIN_BARS (61)
    weeks, as trend_state's 60-week warm-up reads 0 on the first 60."""
    wk = weekly_bars(df)
    if len(wk) < WEEKLY_MIN_BARS:
        return 0
    state = structure.trend_state(ind.compute_all(wk), known_pivots(wk, k=WEEKLY_PIVOT_K), warmup=WEEKLY_WARMUP)
    return int(state.iloc[-1])


def daily_trend(df: pd.DataFrame) -> int:
    """The daily trend state at the last bar, as build_frame computes its ``trend`` column (0 on an empty frame)."""
    if not len(df):
        return 0
    bars = df[OHLCV].astype(float)
    state = structure.trend_state(ind.compute_all(bars), known_pivots(bars, k=signals.PIVOT_K),
                                  warmup=signals.TREND_WARMUP)
    return int(state.iloc[-1])


def _period_end(inst: Instrument, day: date, freq: str) -> date:
    """The last day of `day`'s week (Monday to Sunday, freq "W") or month ("M") that can have a bar of `inst`: the
    Sunday or the month's last day for crypto, which trades every day; the Friday or the month's last weekday for
    the others."""
    if freq == "W":
        end = day + timedelta(days=6 - day.weekday())
    else:
        end = (pd.Timestamp(day) + pd.offsets.MonthEnd(0)).date()
    while inst.cls != "crypto" and end.weekday() > 4:
        end -= timedelta(days=1)
    return end


def _period_complete(inst: Instrument, day: date, freq: str, now=None) -> bool:
    """True when no bar of the week ("W") or month ("M") of `day`, the last closed bar's date, can come any more.

    With the scan's clock `now`: the earliest bar that may still be forming (sessions.unfinished_from) is dated after
    the period's last trading day, so a week whose Friday is a holiday is complete on that Friday's evening run and
    over the weekend. Without it: `day` is the period's last trading day (or later). Holidays are not known, so a
    run on the eve of one still reads the period as unfinished."""
    end = _period_end(inst, day, freq)
    if now is None:
        return day >= end
    return sessions.unfinished_from(inst, now) > end


def _bar_date(stamp) -> date:
    """A bar's session date: its wall-clock date, whether the index carries a zone or not."""
    return pd.Timestamp(stamp).date()


def _prior(inst: Instrument, bars: pd.DataFrame, close: float, now=None) -> dict[str, float]:
    """levels.prior_levels for the next session: the planning view (as_of="next": the last bar is the previous day,
    the 52 weeks include it, the round numbers bracket its close; big figures for forex), except that the previous
    week and month (pw*, pm*) are the last complete ones (_period_complete): the week or month of the last bar
    once it is over, else the one before it, as the app labels them ("săptămâna trecută") and as week_pivots
    reads them."""
    out = levels.prior_levels(bars, as_of="next", round_step=round_step(inst, close))
    if not len(bars):
        return out
    day = _bar_date(bars.index[-1])
    unfinished = [prefix for prefix, freq in (("pw", "W"), ("pm", "M")) if not _period_complete(inst, day, freq, now)]
    if unfinished:
        before = levels.prior_levels(bars, as_of="last")
        for prefix in unfinished:
            out.update({prefix + x: before[prefix + x] for x in "hlc"})
    return out


def _pivots(prior: Mapping[str, float]) -> dict[str, float]:
    """The pivot points of the previous week of `prior` (_prior); NaN when there is no such week."""
    hlc = (prior["pwh"], prior["pwl"], prior["pwc"])
    if not all(math.isfinite(x) for x in hlc):
        return dict.fromkeys(_PIVOT_KEYS, math.nan)
    return levels.pivot_points(*hlc)


def week_pivots(inst: Instrument, bars: pd.DataFrame, now=None) -> dict[str, float]:
    """Classic and Camarilla pivot points of the last complete week before the next session: the week of the last
    bar once it is over (_period_complete, by the scan's clock `now` when there is one; without it, when the last
    bar is a Friday, or a Sunday for crypto, which trades every day), else the week before. NaN when there is no
    such week."""
    if not len(bars):
        return dict.fromkeys(_PIVOT_KEYS, math.nan)
    return _pivots(_prior(inst, bars, float(bars["close"].iloc[-1]), now))


def last_swing_low(pivots: Sequence[Pivot], n: int) -> float | None:
    """The price of the latest pivot low known by the last bar, or None."""
    lows = [p for p in pivots if p.kind == "L" and p.known_pos <= n - 1]
    return float(max(lows, key=lambda p: p.pos).price) if lows else None


def base_currency(currency: str) -> str:
    """The currency a quote's unit belongs to: "GBp" (pence) -> "GBP", "USX" (cents) -> "USD"."""
    return SUBUNITS.get(currency, (currency, 1.0))[0]


def is_liquid(inst: Instrument, traded_value: float, fx_to_eur: Mapping[str, float]) -> bool:
    """True for a class without a liquidity floor (config.LIQ_MIN); otherwise the median daily traded value of the
    last 20 bars, converted to EUR (`fx_to_eur`: EUR per unit of a currency; pence and cents are a hundredth of
    theirs), must reach the class's floor. Without a EUR rate for the currency it is not judged: True, and a log
    line. No traded value (NaN) is not liquid."""
    floor = config.LIQ_MIN.get(inst.cls)
    if floor is None:
        return True
    currency, unit = SUBUNITS.get(inst.currency, (inst.currency, 1.0))
    rate = fx_to_eur.get(currency)
    if not (fmt.is_num(rate) and rate > 0):
        log.info("%s: no EUR rate for %s, so its liquidity is not judged", inst.symbol, currency)
        return True
    value = traded_value * unit * rate
    return bool(fmt.is_num(value) and value >= floor)


def _as_date(value) -> date | None:
    """A calendar date from a date, a datetime (its date) or an ISO text; None for anything else, a missing value
    included (pandas' NaT passes for a datetime, and its date() is NaT again)."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _part(calendar, key: str) -> Mapping:
    """calendar[key] when both are mappings, else an empty one: a badly shaped calendar is no calendar."""
    found = calendar.get(key) if isinstance(calendar, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def earnings_of(calendar: Mapping | None, symbol: str) -> tuple[date | None, bool]:
    """(next earnings date or None, checked) from the deep job's calendar input:
    ``{"earnings": {symbol: (date | None, checked)}, "events_today": {currency: [titles]}}``.
    A date found counts as checked. A symbol the calendar does not name, or no calendar at all, is unknown:
    (None, False). (None, True) means the lookup covered 28 days and found none. An entry that is not a
    (date, checked) pair is unknown too, with a log line: one bad entry of a remote calendar must not stop the job."""
    entry = _part(calendar, "earnings").get(symbol)
    if entry is None:
        return None, False
    if not (isinstance(entry, (tuple, list)) and len(entry) == 2):
        log.warning("%s: the calendar's earnings entry %r is not a (date, checked) pair; its earnings are unknown",
                    symbol, entry)
        return None, False
    day, checked = entry
    day = _as_date(day)
    return day, bool(checked) or day is not None


def _titles(value) -> list[str]:
    """The titles of a calendar list: its text items (anything but a list or a tuple of them gives none)."""
    return [t for t in value if isinstance(t, str)] if isinstance(value, (list, tuple)) else []


def events_of(calendar: Mapping | None, currency: str) -> list[str]:
    """The high-impact event titles of today and tomorrow for an instrument quoted in `currency` (pence and cents
    count as their currency)."""
    return _titles(_part(calendar, "events_today").get(base_currency(currency)))


def events_for(calendar: Mapping | None, inst: Instrument) -> list[str]:
    """The high-impact event titles of today and tomorrow that concern `inst`: those of its quote currency
    (events_of), and for a forex pair those of both its currencies (USDJPY=X: USD and JPY), in the calendar's order,
    each title once."""
    if inst.cls != "forex" or not _PAIR.fullmatch(inst.symbol):
        return events_of(calendar, inst.currency)
    legs = {inst.symbol[:3], inst.symbol[3:6]}
    out: list[str] = []
    for currency, titles in _part(calendar, "events_today").items():
        if currency in legs:
            for title in _titles(titles):
                if title not in out:
                    out.append(title)
    return out


def failure(exc: BaseException) -> str:
    """The line latest.errors keeps for an instrument whose analysis raised."""
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    text = text if len(text) <= ERROR_MAX else text[:ERROR_MAX - 1] + "…"
    return f"analiza a eșuat: {text}"


# ------------------------------------------------------------------------------------------------ pass 1

def _last(frame: pd.DataFrame, bars: pd.DataFrame, daily: int, swing_low: float | None) -> dict:
    close = frame["close"].to_numpy(dtype=float)
    n = len(close)
    return {"close": float(close[-1]), "atr": float(frame["atr14"].iloc[-1]),
            "chg_pct": (close[-1] / close[-2] - 1) * 100 if n > 1 else None,
            "traded_value_med20": float(frame["traded_value_med20"].iloc[-1]),
            "weekly_trend": weekly_trend(bars), "daily_trend": int(daily), "last_swing_low": swing_low,
            "n_bars": n, "date": frame.index[-1].strftime("%Y-%m-%d"), "spark": close[-output.SPARK:].tolist()}


def _write(tmp_dir, inst: Instrument, payload: dict) -> Path:
    path = Path(tmp_dir) / f"{slug(inst.symbol)}.json"
    fsutil.write_json_atomic(path, payload)
    return path


def _markers(fired: np.ndarray, n: int) -> list[tuple]:
    """(position, kind, id, label, direction) of the marker signals fired on the last MARKER_BARS bars, by bar and
    then in registry order."""
    start = max(n - MARKER_BARS, 0)
    hits = np.argwhere(fired[start:, _MARKER_COLUMNS])                  # sorted by bar, then by marker
    return [(start + int(row), *_MARKERS[k][1:]) for row, k in hits]


def _divergences(frame: pd.DataFrame, pivots: list[Pivot], ev: pd.DataFrame) -> list[dict]:
    """The last DIVERGENCES_SHOWN divergences whose second pivot lies in the last MARKER_BARS bars and whose signal
    fired (evaluate's warm-ups and gates, and build_frame's OBV filter, applied): those the statistics measured."""
    n = len(frame)
    found = divergences.latest_divergences(frame, pivots, last_n=n * 8 + 8, min_gap=signals.DIV_MIN_GAP,
                                           max_gap=signals.DIV_MAX_GAP)
    shown = []
    for d in found:
        known = d["b_pos"] + signals.PIVOT_K                            # known_pivots: a pivot is known k bars later
        if d["b_pos"] >= n - MARKER_BARS and known < n and bool(ev[d["kind"]].iat[known]):
            shown.append(d)
    return shown[-DIVERGENCES_SHOWN:]


def pass1(inst: Instrument, df: pd.DataFrame, tmp_dir, *, now=None) -> Pass1:
    """Pass 1 over `df`, the instrument's closed daily bars (sessions.closed_daily).

    Writes the instrument file without advice and signals to ``tmp_dir/<slug>.json`` (``detail_path``). With fewer
    than config.MIN_BARS_FULL bars it is chart_only: ok=False, FĂRĂ ANALIZĂ. `now` is the scan's clock (a time
    with a zone, or None): it tells whether the last bar's week and month are over (_prior, week_pivots).
    - raw, base: validation.raw_stats from STATS_START on, the signals that never fired there left out;
    - active: the signals of the last two bars; last_seen and seen_ago: every signal that ever fired, with its last
      bar's time and how many bars ago that was;
    - support, resistance: levels.nearest over levels.sr_zones at the last bar; zones_above: the zones over the
      price, for the plan's second target;
    - weekly_trend: weekly_trend(); daily_trend: the frame's trend at the last bar; last_swing_low: the latest
      pivot low (k=5) known by the last bar, else None.
    """
    bars = prepared(inst, df)
    if len(bars) < config.MIN_BARS_FULL:
        return chart_only(inst, bars, tmp_dir, now=now)
    frame, pivots = signals.build_frame(bars, k=signals.PIVOT_K)
    ev = signals.evaluate(frame, continuous=inst.cls in AROUND_THE_CLOCK)
    n = len(frame)
    fired = ev.to_numpy()
    times = output.epoch_seconds(frame.index)

    start = min(STATS_START, n)
    raw, base = raw_stats(ev.iloc[start:], forward_returns(frame["close"]).iloc[start:], DIRECTIONS)
    raw = {key: rs for key, rs in raw.items() if rs.n}
    active: dict[str, int] = {}
    for ago in (0, 1):
        for j in np.flatnonzero(fired[n - 1 - ago]):
            active.setdefault(str(ev.columns[j]), ago)
    ever = fired.any(axis=0)
    latest_bar = n - 1 - np.argmax(fired[::-1], axis=0)
    last_seen = {str(sid): int(times[latest_bar[j]]) for j, sid in enumerate(ev.columns) if ever[j]}
    seen_ago = {str(sid): int(n - 1 - latest_bar[j]) for j, sid in enumerate(ev.columns) if ever[j]}

    atr = frame["atr14"]
    close = float(frame["close"].iloc[-1])
    zones = levels.sr_zones(bars, atr, pivots)
    support, resistance = levels.nearest(zones, close)
    below = sorted((z for z in zones if close >= z.mid), key=lambda z: (-z.high, -z.low))
    above = sorted((z for z in zones if close < z.mid), key=lambda z: (z.low, z.high))
    shown = sorted(below[:ZONES_EACH_SIDE] + above[:ZONES_EACH_SIDE], key=lambda z: (z.low, z.high))
    last = _last(frame, bars, int(frame["trend"].iloc[-1]), last_swing_low(pivots, n))
    prior = _prior(inst, bars, close, now)
    payload = output.inst_payload(
        inst, frame, zones=shown, fib=levels.fibonacci(bars, atr), pivots=_pivots(prior), prior=prior,
        figures=figures.display_figures(figures.detect_figures(bars, atr, pivots), n=FIGURES_SHOWN, now=n - 1),
        divergences=_divergences(frame, pivots, ev), markers=_markers(fired, n),
        mtf={"W": last["weekly_trend"], "D": last["daily_trend"]})
    return Pass1(inst=inst, ok=True, raw=raw, base=base, active=active, last=last, support=support,
                 resistance=resistance, zones_above=above, detail_path=_write(tmp_dir, inst, payload),
                 last_seen=last_seen, seen_ago=seen_ago)


def chart_only(inst: Instrument, df: pd.DataFrame, tmp_dir, *, now=None) -> Pass1:
    """Pass 1 without the analysis: the bars, overlays, panes, pivot points, prior levels and trends of the file,
    ok=False (FĂRĂ ANALIZĂ). For a short history, and for an instrument whose analysis failed. `now`: as for
    pass1."""
    bars = prepared(inst, df)
    if not len(bars):
        raise ValueError(f"{inst.symbol}: no closed daily bar")
    frame = ind.compute_all(bars)
    close = float(frame["close"].iloc[-1])
    last = _last(frame, bars, daily_trend(bars), last_swing_low(known_pivots(bars, k=signals.PIVOT_K), len(frame)))
    prior = _prior(inst, bars, close, now)
    payload = output.inst_payload(inst, frame, zones=[], fib=None, pivots=_pivots(prior), prior=prior, figures=[],
                                  divergences=[], markers=[], mtf={"W": last["weekly_trend"], "D": last["daily_trend"]})
    return Pass1(inst=inst, ok=False, raw={}, base={}, active={}, last=last, support=None, resistance=None,
                 zones_above=[], detail_path=_write(tmp_dir, inst, payload))


def pass1_task(task: tuple) -> tuple[str, Pass1 | None, str | None]:
    """The job's worker function (at module level, so a spawned process can import it): pass1 for one
    (instrument, closed frame, temporary folder, the scan's clock). When the analysis raises, the chart alone
    (chart_only) comes back with the error; when that fails too, None. Returns (symbol, Pass1 | None, error | None)."""
    inst, df, tmp_dir, now = task
    try:
        return inst.symbol, pass1(inst, df, tmp_dir, now=now), None
    except Exception as exc:                    # one instrument never stops the run
        error = failure(exc)
    try:
        return inst.symbol, chart_only(inst, df, tmp_dir, now=now), error
    except Exception:
        return inst.symbol, None, error


# ------------------------------------------------------------------------------------------------- pools

def pools(results: Iterable[Pass1]) -> dict[tuple[str, str, int], RawStats]:
    """(class, signal_id, horizon) -> the sum of the instruments' RawStats, each pool started from RawStats.zero().
    Only analysed instruments (ok) count."""
    out: dict[tuple[str, str, int], RawStats] = {}
    for p in results:
        if p.ok:
            for (sid, h), rs in p.raw.items():
                out.setdefault((p.inst.cls, sid, h), RawStats.zero()).add(rs)
    return out


def base_pools(results: Iterable[Pass1]) -> dict[tuple[str, int], Baseline]:
    """(class, horizon) -> the sum of the instruments' baselines, each started from Baseline.zero()."""
    out: dict[tuple[str, int], Baseline] = {}
    for p in results:
        if p.ok:
            for h, b in p.base.items():
                out.setdefault((p.inst.cls, h), Baseline.zero()).add(b)
    return out


def _without(pool: RawStats | None, own: RawStats) -> RawStats:
    """The class pool minus the instrument's own record (the stats are additive): a leave-one-out pool."""
    if pool is None or pool.n - own.n <= 0:
        return RawStats.zero()
    return RawStats(n=pool.n - own.n, wins=pool.wins - own.wins, sum_ret=pool.sum_ret - own.sum_ret,
                    sumsq_ret=pool.sumsq_ret - own.sumsq_ret, n_thin=pool.n_thin - own.n_thin,
                    exp_wins=pool.exp_wins - own.exp_wins)


def _label(n_thin: int, t: float, edge: float) -> str:
    """The reliability label, with validation.shrink's thresholds, of an edge measured with `t` and `n_thin`."""
    if n_thin >= config.CREDIBLE_N_EFF and t >= config.CREDIBLE_T and edge > 0:
        return "credibil"
    return "slab" if t >= config.WEAK_T and edge > 0 else "zgomot"


def class_stats(pool: Mapping, base_pool: Mapping, horizon: int = config.PRIMARY_H) -> dict:
    """{signal_id: {class: {n, n_thin, win, base, edge, label}}} at `horizon`, for the knowledge base (Învață):
    win = the pooled win rate, base = the rate the same instruments had after any bar (exp_wins / n, so a class's
    drift does not count as edge), edge = win - base. The label needs a positive edge and validation's t (of the
    pooled returns against the pooled baseline). Classes where a signal never fired are left out."""
    out: dict[str, dict] = {}
    for sig in signals.REGISTRY:
        per_class = {}
        for cls in CLASSES:
            rs = pool.get((cls, sig.id, horizon))
            if rs is None or rs.n <= 0:
                continue
            win, base = rs.wins / rs.n, rs.exp_wins / rs.n
            t = shrink(rs, RawStats.zero(), base_pool.get((cls, horizon)) or Baseline.zero(), horizon,
                       sig.direction).t
            per_class[cls] = {"n": rs.n, "n_thin": rs.n_thin, "win": win, "base": base, "edge": win - base,
                              "label": _label(rs.n_thin, t, win - base)}
        if per_class:
            out[sig.id] = per_class
    return out


# ------------------------------------------------------------------------------------------------ pass 2

def no_analysis() -> Advice:
    """The advice of an instrument without an analysis (output writes it as the schema's FĂRĂ ANALIZĂ dict)."""
    return Advice(verdict=NO_ANALYSIS, score=None, confidence="", total=0.0, reasons_for=[], reasons_against=[],
                  plan=None, sell_note_ro=None, risk_flags=[], rank_value=0.0, headline_ro=output.NO_DATA_RO)


def unmeasured_ro(name: str, n_bars: int, ago: int | None) -> str:
    """The sentence of a signal that fired on `name` without a measured occurrence. validation measures the bars
    from STATS_START on whose move PRIMARY_H days later is known, so there are three reasons:

    * "short": no bar is measured at all (n_bars - PRIMARY_H <= STATS_START, a young instrument);
    * "recent": the signal's last bar is one of the last PRIMARY_H (`ago`, the bars since it fired, under
      PRIMARY_H), so what followed it is not known yet;
    * "before": otherwise it fired only before STATS_START, since once in between it would have been measured.

    `ago` None (not known, as in a Pass1 built by hand) gives "before" once the history is long enough."""
    h = config.PRIMARY_H
    if n_bars - h <= STATS_START:
        reason = "short"
    elif ago is not None and ago < h:
        reason = "recent"
    else:
        reason = "before"
    return UNMEASURED_RO[reason].format(name=name)


def signal_sentence(p: Pass1, sig: signals.Signal, st: SignalStats, name: str) -> str:
    """What the instrument page says of a signal, in its row (signal_rows) and among the advice's reasons alike:
    validation.sentence_ro of its record on this instrument at PRIMARY_H, or, without a measured occurrence here,
    why not (unmeasured_ro) instead of sentence_ro's "nu a mai apărut", which the row's date would belie."""
    if st.n:
        return sentence_ro(name, sig.label_ro, st, config.PRIMARY_H, sig.direction)
    return unmeasured_ro(name, p.last["n_bars"], p.seen_ago.get(sig.id))


def signal_rows(p: Pass1, stats: Mapping[str, SignalStats], name: str) -> list[dict]:
    """Every registry signal that ever fired on the instrument, for the instrument page, sorted by family (in
    signals.FAMILIES order) and then by |edge|, largest first (ties in registry order). `active`: it fired on the
    last bar (a candle or a figure: on one of the last 2). The sentence is signal_sentence's."""
    rows = []
    for sig in signals.REGISTRY:
        seen = p.last_seen.get(sig.id)
        if seen is None:
            continue
        st, ago = stats[sig.id], p.active.get(sig.id)
        recent = 2 if sig.family in consultant.RECENT_FAMILIES else 1
        rows.append({"id": sig.id, "family": sig.family, "dir": sig.direction, "label_ro": sig.label_ro,
                     "active": ago is not None and ago < recent, "last_seen": seen,
                     "sentence": signal_sentence(p, sig, st, name), "stats": asdict(st)})
    rows.sort(key=lambda r: (_FAMILY_ORDER[r["family"]], -abs(r["stats"]["edge"])))
    return rows


def signal_stats(p: Pass1, pool: Mapping) -> dict[str, SignalStats]:
    """Every signal's record on the instrument at PRIMARY_H, shrunk towards its class pool minus the instrument itself:
    what pass2 hands to the consultant. The deep job publishes it (stats_to_json) in the instrument's row of
    scan:plans, and the radar rebuilds it for the provisional verdict, so the two cannot differ."""
    h = config.PRIMARY_H
    base = p.base.get(h) or Baseline.zero()
    stats = {}
    for sig in signals.REGISTRY:
        own = p.raw.get((sig.id, h)) or RawStats.zero()
        stats[sig.id] = shrink(own, _without(pool.get((p.inst.cls, sig.id, h)), own), base, h, sig.direction)
    return stats


_LABEL_CODE = {"credibil": "c", "slab": "s", "zgomot": "z"}
_CODE_LABEL = {code: label for label, code in _LABEL_CODE.items()}


def stats_to_json(stats: Mapping[str, SignalStats]) -> dict[str, list]:
    """The per-signal statistics of an instrument (signal_stats) as compact JSON: ``{signal_id: [n, n_eff, win, win_raw,
    base, edge, avg_ret, t, label]}`` with the label as one letter (c, s, z). The numbers are written as they are, so
    stats_from_json gives back the very same values (JSON keeps a float exactly; NaN comes back as NaN). Only a signal
    with a positive edge is written: the consultant lets nothing else vote (consultant.contributions), so a signal that
    is missing votes exactly as one with no edge does, and every verdict, score and headline is the same."""
    out = {}
    for sid, st in stats.items():
        code = _LABEL_CODE.get(st.label)
        if code is not None and fmt.is_num(st.edge) and st.edge > 0:
            out[sid] = [int(st.n), float(st.n_eff), float(st.win), float(st.win_raw), float(st.base), float(st.edge),
                        float(st.avg_ret), float(st.t), code]
    return out


def stats_from_json(doc) -> dict[str, SignalStats] | None:
    """The inverse of stats_to_json: {signal_id: SignalStats}. None when `doc` is not a mapping (no statistics were
    published); an entry that is not a row of nine values, or whose label is unknown, is left out."""
    if not isinstance(doc, Mapping):
        return None
    out = {}
    for sid, row in doc.items():
        if not (isinstance(sid, str) and isinstance(row, (list, tuple)) and len(row) == 9):
            continue
        label = _CODE_LABEL.get(row[8])
        if label is None:
            continue
        try:
            n, n_eff, win, win_raw, base, edge, avg_ret, t = (math.nan if x is None else float(x) for x in row[:8])
            out[sid] = SignalStats(n=int(n), n_eff=n_eff, win=win, win_raw=win_raw, base=base, edge=edge,
                                   avg_ret=avg_ret, t=t, label=label)
        except (TypeError, ValueError, OverflowError):
            continue
    return out


def pass2(p: Pass1, pool: Mapping, mood, fx_to_eur: Mapping[str, float], calendar: Mapping | None = None, *,
          scan_date: date | None = None) -> tuple[Advice, list[dict]]:
    """The advice and the signal list (signal_rows) of an instrument after pass 1.

    `pool` is pools() over every analysed instrument, this one included: each signal's record is shrunk at
    PRIMARY_H towards the class pool minus the instrument itself. `mood` is the market mood level (or the mood
    dict). `fx_to_eur`: EUR per unit of each currency, for the liquidity floor (is_liquid). `calendar`:
    ``{"earnings": {symbol: (date | None, checked)}, "events_today": {currency: [titles]}}`` (see earnings_of); the
    earnings date counts its days from `scan_date` (the run's date, default today in UTC) and events_today is read
    for the instrument's currency, both currencies of a forex pair (events_for), so the consultant raises its
    earnings and macro flags. Without a calendar both are unknown.

    An instrument without an analysis (ok=False) gets no_analysis() and no signals. consultant.advise raises
    ValueError without a finite close above zero and a positive ATR: the job writes that instrument as FĂRĂ ANALIZĂ.
    A reason's sentence is its signal's row sentence (signal_sentence).
    """
    if not p.ok:
        return no_analysis(), []
    h = config.PRIMARY_H
    name = p.inst.name or p.inst.symbol
    stats = signal_stats(p, pool)
    # a signal that votes through its class pool alone (no measured occurrence here) would read "nu a mai apărut"
    # among the reasons (consultant's sentence_ro) and say why it was not measured in its row
    contribs = [replace(c, sentence=signal_sentence(p, signals.BY_ID[c.signal_id], stats[c.signal_id], name))
                for c in consultant.contributions(p.active, stats, signals.BY_ID, name, h, n_bars=p.last["n_bars"])]
    day, _ = earnings_of(calendar, p.inst.symbol)
    today = scan_date or datetime.now(timezone.utc).date()
    ctx = Context(weekly_trend=p.last["weekly_trend"], mood=mood.get("level") if isinstance(mood, Mapping) else mood,
                  liquid=is_liquid(p.inst, p.last["traded_value_med20"], fx_to_eur), tradable=bool(p.inst.tradable),
                  earnings_in_days=(day - today).days if day else None,
                  events_today=events_for(calendar, p.inst), news_negative_48h=False,
                  asset_class=p.inst.cls)
    advice = consultant.advise(name, p.last["close"], p.last["atr"], contribs, ctx, p.support, p.resistance,
                               p.zones_above, p.last["last_swing_low"], p.inst.currency)
    return advice, signal_rows(p, stats, name)


def rank_top(entries: Iterable, key: Callable = lambda e: e, n: int | None = None) -> list:
    """The "Top oportunități" order: by rank_value (then score, then symbol), with at most TOP_CLASS_SHARE of the
    first TOP_HEAD rows from one class; a pick held back by that rule keeps its place among the rows after them.
    `key(entry)` gives (Instrument, Advice). At most `n` (config.TOP_N) entries."""
    def order(entry):
        inst, advice = key(entry)
        return -advice.rank_value, -(advice.score or 0), inst.symbol

    cap = int(TOP_HEAD * TOP_CLASS_SHARE)
    head, rest, count = [], [], Counter()
    for entry in sorted(entries, key=order):
        cls = key(entry)[0].cls
        if len(head) < TOP_HEAD and count[cls] < cap:
            head.append(entry)
            count[cls] += 1
        else:
            rest.append(entry)
    return (head + rest)[:config.TOP_N if n is None else n]
