"""The JSON files the web app reads: the instrument files, latest.json and the knowledge-base exports.

The shapes are docs/superpowers/specs/2026-12-07-data-schema.md (schema 1); this module only shapes values and
writes files, the analysis happens in trader.pipeline. Conventions, as in the schema doc:

* times are epoch seconds UTC; a daily bar sits at midnight UTC of its session date;
* prices, indicator values and the other measured numbers keep 6 significant digits (``r6``); `ap` (ATR as % of
  the close) keeps 2 decimals;
* NaN and infinity become null, and every file is written compact and atomically (``fsutil.write_json_atomic``),
  so a reader sees the old file or the new one, never half of one.

``inst_payload`` builds the part of an instrument file that pass 1 knows (prices, indicators, levels, figures,
markers); ``finish_inst`` adds what pass 2 decides (liquidity, earnings, advice, signals) in the schema's order.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from trader import fsutil
from trader.analysis import candles, signals
from trader.analysis import indicators as ind
from trader.consultant import NO_ANALYSIS, Advice

__all__ = ["SCHEMA", "BARS", "KNOWLEDGE", "NO_DATA_RO", "VERDICT_CODE", "CONFIDENCE_CODE", "r6", "epoch_seconds",
           "inst_payload", "finish_inst", "advice_json", "no_analysis_json", "instrument_row", "top_row", "market_row",
           "registry_export", "write_inst", "write_latest", "write_kb"]

SCHEMA = 1
BARS = 400                      # daily bars in an instrument file
KNOWLEDGE = Path(__file__).resolve().parent / "knowledge"
NO_DATA_RO = "Date insuficiente pentru analiză"
VERDICT_CODE = {"CUMPĂRĂ": "B", "AȘTEAPTĂ": "W", "VINDE": "S", NO_ANALYSIS: "N"}
CONFIDENCE_CODE = {"ridicată": "R", "medie": "M", "scăzută": "S", "": ""}
SPARK = 30                      # closes in a sparkline
# payload key -> compute_all column; the values before a column's warm-up (indicators.WARMUP) are written as null
OVERLAYS = {"ema20": "ema20", "ema50": "ema50", "ema200": "ema200", "bb_up": "bb_up", "bb_lo": "bb_lo", "st": "st",
            "st_dir": "st_dir", "ich_a": "ich_a", "ich_b": "ich_b"}
PANES = {"rsi": "rsi14", "macd": "macd", "macd_signal": "macd_signal", "macd_hist": "macd_hist"}
_PLAN_NUMBERS = ("entry", "entry_alt", "stop", "t1", "t2", "rr1", "rr2", "risk_per_unit")


# ------------------------------------------------------------------------------------------------- numbers

def r6(x) -> float | None:
    """`x` with 6 significant digits, or None when it is not a finite number (None, NaN, inf, text)."""
    if x is None or isinstance(x, (bool, str)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return float(f"{v:.6g}") if math.isfinite(v) else None


def _values(values: Iterable) -> list[float | None]:
    return [r6(v) for v in np.asarray(values, dtype=float).tolist()]


def epoch_seconds(index: pd.DatetimeIndex) -> np.ndarray:
    """Epoch seconds (int64) of each bar's date at midnight UTC, whatever the index's unit or zone."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)              # the bar's wall-clock date is its session date
    return ((idx.normalize() - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).to_numpy(dtype=np.int64)


def _column(frame: pd.DataFrame, name: str, window: slice) -> list:
    values = frame[name].to_numpy(dtype=float, copy=True)
    values[:ind.WARMUP.get(name, 0)] = np.nan                    # an indicator still carrying its seed is not drawn
    return _values(values[window])


# ------------------------------------------------------------------------------------------ instrument file

def _point(times: np.ndarray, pos: int, price: float) -> list:
    return [int(times[int(pos)]), r6(price)]


def _line(times: np.ndarray, line) -> list | None:
    if line is None:
        return None
    p0, y0, p1, y1 = line
    return [*_point(times, p0, y0), *_point(times, p1, y1)]


def _zones(zones: Sequence, close: float) -> list[dict]:
    """A zone is support ("S") when the close is at or above its middle, as levels.nearest classifies it."""
    return [{"lo": r6(z.low), "hi": r6(z.high), "touches": int(z.touches), "kind": "S" if close >= z.mid else "R"}
            for z in zones]


def _fib(fib, times: np.ndarray) -> dict | None:
    if fib is None:
        return None
    return {"start": _point(times, fib.start_pos, fib.start_price), "end": _point(times, fib.end_pos, fib.end_price),
            "dir": int(fib.direction), "levels": {k: r6(v) for k, v in fib.levels.items()}}


def _figures(figs: Sequence, times: np.ndarray) -> list[dict]:
    return [{"kind": f.kind, "name_ro": f.name_ro, "dir": int(f.direction), "state": f.state,
             "points": [_point(times, pos, price) for pos, price in f.points],
             "neckline": _line(times, f.neckline), "line2": _line(times, f.line2), "target": r6(f.target)}
            for f in figs]


def _divergences(divs: Sequence[Mapping], times: np.ndarray) -> list[dict]:
    return [{"kind": d["kind"], "label_ro": signals.BY_ID[d["kind"]].label_ro,
             "a": _point(times, d["a_pos"], d["a_price"]), "b": _point(times, d["b_pos"], d["b_price"])} for d in divs]


def _markers(markers: Sequence[tuple], times: np.ndarray) -> list[dict]:
    return [{"t": int(times[pos]), "kind": kind, "id": mid, "label": label, "dir": int(direction)}
            for pos, kind, mid, label, direction in markers]


def inst_payload(inst, frame: pd.DataFrame, *, zones: Sequence, fib, pivots: Mapping, prior: Mapping,
                 figures: Sequence, divergences: Sequence[Mapping], markers: Sequence[tuple], mtf: Mapping,
                 bars: int = BARS) -> dict:
    """The instrument file without what pass 2 adds (see finish_inst).

    `frame` is the instrument's compute_all frame over its closed daily bars (OHLCV and indicator columns); the
    file holds its last `bars` bars, and the overlays and panes are aligned with them. `zones` (levels.Zone),
    `fib` (levels.FibSet or None), `figures` (figures.Figure) and `divergences` (divergences.latest_divergences
    dicts) carry bar positions in `frame`; `markers` are (position, kind, id, label, direction) tuples.
    """
    times = epoch_seconds(frame.index)
    window = slice(max(len(frame) - bars, 0), len(frame))
    close = frame["close"].to_numpy(dtype=float)
    last = float(close[-1]) if len(close) else math.nan
    chg = (last / close[-2] - 1) * 100 if len(close) > 1 and close[-2] > 0 else None
    overlays = {key: _column(frame, col, window) for key, col in OVERLAYS.items()}
    overlays["st_dir"] = [None if v is None else int(v) for v in overlays["st_dir"]]
    return {
        "symbol": inst.symbol, "name": inst.name, "class": inst.cls, "currency": inst.currency,
        "exchange": inst.exchange, "tradable": bool(inst.tradable),
        "last": r6(last), "chg_pct": r6(chg), "atr": r6(frame["atr14"].iloc[-1]) if len(frame) else None,
        "bars": {"t": [int(t) for t in times[window]],
                 **{key: _values(frame[col].to_numpy(dtype=float)[window])
                    for key, col in (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"), ("v", "volume"))}},
        "overlays": overlays,
        "panes": {key: _column(frame, col, window) for key, col in PANES.items()},
        "levels": {"zones": _zones(zones, last), "fib": _fib(fib, times),
                   "pivots": {k: r6(v) for k, v in pivots.items()}, "prior": {k: r6(v) for k, v in prior.items()}},
        "figures": _figures(figures, times),
        "divergences": _divergences(divergences, times),
        "markers": _markers(markers, times),
        "mtf": {"W": int(mtf["W"]), "D": int(mtf["D"])},
    }


def _stats(stats: Mapping) -> dict:
    return {key: (value if key == "label" else int(value) if key == "n" else r6(value))
            for key, value in stats.items()}


def no_analysis_json() -> dict:
    """The advice of a FĂRĂ ANALIZĂ instrument, exactly as the schema doc writes it."""
    return {"verdict": NO_ANALYSIS, "score": None, "confidence": "", "reasons_for": [], "reasons_against": [],
            "plan": None, "risk_flags": [], "headline_ro": NO_DATA_RO}


def advice_json(advice: Advice) -> dict:
    """`dataclasses.asdict(advice)` with its numbers rounded; a FĂRĂ ANALIZĂ advice is no_analysis_json()."""
    if advice.verdict == NO_ANALYSIS:
        return no_analysis_json()
    out = asdict(advice)
    out["total"], out["rank_value"] = r6(out["total"]), r6(out["rank_value"])
    for key in ("reasons_for", "reasons_against"):
        for c in out[key]:
            c["value"], c["stats"] = r6(c["value"]), _stats(c["stats"])
    if out["plan"] is not None:
        out["plan"].update({key: r6(out["plan"][key]) for key in _PLAN_NUMBERS})
    return out


def finish_inst(partial: Mapping, *, generated_at: str, liquid: bool, earnings_date: str | None,
                earnings_checked: bool, advice: Advice, signal_rows: Sequence[Mapping]) -> dict:
    """The complete instrument file, in the schema's key order: `partial` (inst_payload) plus pass 2's answer.
    A FĂRĂ ANALIZĂ file lists no signals, figures, divergences or markers."""
    analysed = advice.verdict != NO_ANALYSIS
    head = ("symbol", "name", "class", "currency", "exchange", "tradable")
    return {
        "schema": SCHEMA, "generated_at": generated_at, **{key: partial[key] for key in head},
        "liquid": bool(liquid), "last": partial["last"], "chg_pct": partial["chg_pct"], "atr": partial["atr"],
        "earnings_date": earnings_date, "earnings_checked": bool(earnings_checked),
        **{key: partial[key] for key in ("bars", "overlays", "panes", "levels")},
        **{key: partial[key] if analysed else [] for key in ("figures", "divergences", "markers")},
        "mtf": partial["mtf"],
        "advice": advice_json(advice),
        "signals": [{**row, "stats": _stats(row["stats"])} for row in signal_rows] if analysed else [],
    }


# --------------------------------------------------------------------------------------------- latest.json

def instrument_row(inst, last: Mapping, advice: Advice, liquid: bool) -> dict:
    """One row of latest.instruments. `last` is Pass1.last ({} when there is no data at all)."""
    return {"s": inst.symbol, "n": inst.name, "c": inst.cls, "x": inst.exchange, "cur": inst.currency,
            "l": r6(last.get("close")), "ch": r6(last.get("chg_pct")), "v": VERDICT_CODE[advice.verdict],
            "sc": advice.score if advice.verdict != NO_ANALYSIS else None,
            "cf": CONFIDENCE_CODE.get(advice.confidence, "") if advice.verdict != NO_ANALYSIS else "",
            "tr": bool(inst.tradable), "lq": bool(liquid), "sp": _values(last.get("spark", ())),
            "d": last.get("date")}


def top_row(inst, last: Mapping, advice: Advice, earnings_date: str | None, earnings_checked: bool) -> dict:
    """One row of latest.top: a buy with its plan. `ap` is the ATR as % of the close, with 2 decimals."""
    plan = advice.plan
    close, atr = last["close"], last["atr"]
    return {"s": inst.symbol, "n": inst.name, "c": inst.cls, "cur": inst.currency, "v": VERDICT_CODE[advice.verdict],
            "sc": advice.score, "cf": CONFIDENCE_CODE.get(advice.confidence, ""), "l": r6(close),
            "ch": r6(last.get("chg_pct")), "rr": r6(plan.rr1), "hl": advice.headline_ro,
            "plan": {"e": r6(plan.entry), "ea": r6(plan.entry_alt), "s": r6(plan.stop), "t1": r6(plan.t1),
                     "t2": r6(plan.t2)},
            "flags": [f["code"] for f in advice.risk_flags],
            "ap": round(atr / close * 100, 2), "ed": earnings_date, "ek": bool(earnings_checked)}


def market_row(symbol: str, name: str, frame: pd.DataFrame, trend: int) -> dict:
    """One row of latest.markets from a closed daily frame: last close, the day's change in %, the daily trend."""
    close = frame["close"].to_numpy(dtype=float)
    chg = (close[-1] / close[-2] - 1) * 100 if len(close) > 1 and close[-2] > 0 else None
    return {"s": symbol, "n": name, "l": r6(close[-1]), "ch": r6(chg), "tr": int(trend), "sp": _values(close[-SPARK:])}


# ------------------------------------------------------------------------------------------ knowledge base

def registry_export() -> list[dict]:
    """[{id, family, direction, label_ro}]: the signal registry in its order, with every candle pattern of
    candles.PATTERNS in that module's order (the neutral ones, direction 0, are not signals but Învață shows them),
    followed by the registry's other candle signals."""
    registry = {row["id"]: row for row in signals.registry_json()}
    patterns = [registry.get(f"cdl_{m.id}") or {"id": f"cdl_{m.id}", "family": "candles", "direction": int(m.direction),
                                                 "label_ro": m.name_ro} for m in candles.PATTERNS.values()]
    out, placed = [], False
    for row in registry.values():
        if row["family"] == "candles" and row["id"][4:] in candles.PATTERNS:
            if not placed:
                out += patterns
                placed = True
            continue
        out.append(row)
    return out


def _stats_file(stats: Mapping) -> dict:
    return {sid: {cls: {key: (value if key in ("label", "n", "n_thin") else r6(value)) for key, value in s.items()}
                  for cls, s in per_class.items()} for sid, per_class in stats.items()}


def write_kb(out_dir: Path, stats: Mapping) -> None:
    """`<out_dir>/kb/`: a byte copy of every knowledge/*.json (a glob, so a new file needs no code), the registry
    (registry_export) and the measured class rates (`stats`, pipeline.class_stats)."""
    kb = Path(out_dir) / "kb"
    for src in sorted(KNOWLEDGE.glob("*.json")):
        fsutil.write_bytes_atomic(kb / src.name, fsutil.read_bytes(src))
    fsutil.write_json_atomic(kb / "registry.json", registry_export())
    fsutil.write_json_atomic(kb / "stats.json", _stats_file(stats))


# ------------------------------------------------------------------------------------------------- writers

def write_inst(path_dir: Path, slug: str, payload: Mapping) -> None:
    """`<path_dir>/<slug>.json`, compact (separators=(',',':')), NaN as null, atomically."""
    fsutil.write_json_atomic(Path(path_dir) / f"{slug}.json", payload)


def write_latest(path: Path, latest: Mapping) -> None:
    fsutil.write_json_atomic(Path(path), latest)
