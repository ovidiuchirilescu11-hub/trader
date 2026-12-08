"""Support / resistance zones, Fibonacci levels, pivot points and prior-period levels.

These levels are drawn on the chart and used to place stops (below support) and targets (at resistance), so
nothing here may look at the future. Everything is evaluated "as of" a bar (``upto``, default the last bar):

* swing pivots are used only once they are *known* (``Pivot.known_pos <= upto``);
* the ZigZag is a forward-only state machine: a swing is confirmed at the first bar where price has reversed
  by ``mult`` x the ATR *of that bar*, and carries that bar as its ``known_pos``; running it on data cut at
  ``upto`` gives exactly the prefix of the full run;
* previous-day / week / month / 52-week levels never include the bar being evaluated. The one deliberate
  exception is ``prior_levels(df, as_of="next")``, the planning view for the *next* session, in which the last
  bar counts as finished history.

ZigZag seeding. Once a swing is confirmed (say a high, at bar j), the opposite extreme (the next low) is not
simply started from the close of bar j: it starts from the best close since the confirmed swing, up to and
including bar j. With a constant threshold the two are the same bar. When the ATR shrinks during the leg, bar j
can close above a lower close seen earlier in the leg, and starting there would skip that low, so the swing
would no longer be the true extreme of its leg and the Fibonacci anchors built on it would be off. Only closes
up to bar j are read, so this adds no lookahead.

Positions are integer bar positions (0 = first row of the frame), as in ``Pivot.pos``. ``atr`` must be aligned
with ``df`` (same length), e.g. ``indicators.atr(df, 14)``.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple

import numpy as np
import pandas as pd

from trader.analysis.pivots import Pivot

__all__ = ["Zone", "FibSet", "ZigPoint", "sr_zones", "nearest", "zigzag", "fib_from_points", "fibonacci",
           "pivot_points", "round_numbers", "prior_levels"]

_MIN_ZONE_ATR = 0.25                    # a zone is never narrower than this many ATRs
_RETRACEMENTS = (("23.6", 0.236), ("38.2", 0.382), ("50", 0.5), ("61.8", 0.618), ("78.6", 0.786))
_EXTENSIONS = (("127.2", 1.272), ("161.8", 1.618))
_PRIOR_KEYS = ("pdh", "pdl", "pdc", "pwh", "pwl", "pwc", "pmh", "pml", "pmc", "h52", "l52",
               "round_above", "round_below")
_YEAR_DAYS = 365                        # the "52 weeks" window is calendar based: 7-day and 5-day markets alike
_NOISE = 1e-9                           # float noise tolerated when snapping a price onto a round number


# --------------------------------------------------------------------------------------- helpers

def _last_bar(n: int, upto: int | None) -> int:
    """Last bar that may be used: `upto` clamped to the frame (default: the last bar); -1 means none."""
    return n - 1 if upto is None else min(int(upto), n - 1)


def _atr_values(atr: pd.Series, n: int) -> np.ndarray:
    values = np.asarray(atr, dtype=float)
    if values.shape != (n,):
        raise ValueError(f"atr must be aligned with df ({n} bars), got shape {values.shape}")
    return values


# ------------------------------------------------------------------------------- S/R zones

@dataclass(frozen=True)
class Zone:
    low: float
    high: float
    touches: int        # number of pivots in the zone
    last_pos: int       # position of the most recent of those pivots

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2


def sr_zones(df: pd.DataFrame, atr: pd.Series, pivots: list[Pivot], upto: int | None = None,
             lookback: int = 250, tol_atr: float = 0.5, max_width_atr: float | None = 1.0) -> list[Zone]:
    """Support / resistance zones from the swing pivots known at bar `upto` (default: the last bar).

    Pivots with ``known_pos <= upto`` and ``pos >= upto - lookback`` (highs and lows alike) are sorted by price
    and merged into one zone while each next price is at most ``tol_atr * atr[upto]`` above the cluster's last
    price AND at most ``max_width_atr * atr[upto]`` above its first price. The width cap stops a slow grind of
    closely spaced pivots from becoming a single zone that spans the whole climb: it is cut into zones of at
    most that width (``None`` removes the cap and keeps the plain chain merge). A zone spans the lowest to the
    highest merged price, widened symmetrically to at least ``0.25 * atr[upto]``. ``touches`` counts the pivots
    and ``last_pos`` is the most recent one. Returns the zones sorted by low; an empty list when there is no
    pivot or ``atr[upto]`` is not positive (NaN during warm-up).

    ``tol_atr`` must be at least that minimum width (ValueError otherwise), so two zones kept apart by a gap
    wider than the tolerance can never overlap once padded. Neighbours split by the width cap rather than by a
    gap can touch, and a padded narrow zone can overlap the next one, by at most half the minimum width with
    the default parameters.
    """
    if tol_atr < _MIN_ZONE_ATR:
        raise ValueError(f"tol_atr must be at least the minimum zone width ({_MIN_ZONE_ATR} ATR), got {tol_atr}")
    values = _atr_values(atr, len(df))
    last = _last_bar(len(df), upto)
    if last < 0 or not values[last] > 0:
        return []
    ref = float(values[last])
    tol, min_width = tol_atr * ref, _MIN_ZONE_ATR * ref
    max_width = None if max_width_atr is None else max_width_atr * ref
    window = sorted((p for p in pivots if p.known_pos <= last and p.pos >= last - lookback),
                    key=lambda p: p.price)
    clusters: list[list[Pivot]] = []
    for p in window:
        if (clusters and p.price - clusters[-1][-1].price <= tol
                and (max_width is None or p.price - clusters[-1][0].price <= max_width)):
            clusters[-1].append(p)
        else:
            clusters.append([p])
    zones = []
    for members in clusters:
        low, high = members[0].price, members[-1].price
        if high - low < min_width:
            mid = (low + high) / 2
            low, high = mid - min_width / 2, mid + min_width / 2
        zones.append(Zone(low, high, len(members), max(p.pos for p in members)))
    return sorted(zones, key=lambda z: (z.low, z.high))


def nearest(zones: list[Zone], price: float) -> tuple[Zone | None, Zone | None]:
    """(support, resistance) around `price`; a side is None when no zone qualifies.

    Support is the zone with the highest ``high`` at or below the price, resistance the zone with the lowest
    ``low`` above it. A zone that contains the price counts as support when ``price >= mid`` and as resistance
    otherwise, and being the closest of its kind it is the one returned. Together these rules classify a zone
    as support exactly when ``price >= zone.mid``.
    """
    if not math.isfinite(price):
        return None, None
    support = resistance = None
    for z in zones:
        if price >= z.mid:
            if support is None or z.high > support.high:
                support = z
        elif resistance is None or z.low < resistance.low:
            resistance = z
    return support, resistance


# ------------------------------------------------------------------------- ZigZag, Fibonacci

@dataclass
class FibSet:
    start_pos: int
    start_price: float
    end_pos: int
    end_price: float
    direction: int                  # +1 swing up (retracements below end), -1 swing down
    levels: dict[str, float]        # "23.6","38.2","50","61.8","78.6","127.2","161.8"


class ZigPoint(NamedTuple):
    """A confirmed ZigZag swing. It is a plain tuple (``ZigPoint(0, 100.0, "L", 2) == (0, 100.0, "L", 2)``)
    with named fields."""
    pos: int            # bar of the swing extreme
    price: float        # its close
    kind: str           # "H" (swing high) or "L" (swing low)
    known_pos: int      # bar at which the swing was confirmed (>= pos): never use the swing before it


def zigzag(df: pd.DataFrame, atr: pd.Series, mult: float = 3.0, upto: int | None = None) -> list[ZigPoint]:
    """Confirmed swing points of a ZigZag on closes, as ``ZigPoint(pos, price, "H" | "L", known_pos)``.

    From bar 0 a running highest and lowest close are tracked. A high is confirmed at bar ``j`` once
    ``close[j] <= high - mult * atr[j]`` and a low once ``close[j] >= low + mult * atr[j]``: the threshold is
    the ATR of the confirming bar, never a later one, and ``known_pos = j``. Whichever side is confirmed first
    sets the direction (if both qualify on the same bar the older extreme comes first); afterwards the points
    alternate. After a swing is confirmed, the opposite extreme is tracked from the best close since that swing
    (with a constant threshold this is simply the confirming bar's close, see the module docstring). Bars
    without a positive ATR still update the running extremes but cannot confirm. The unconfirmed running
    extreme is not returned.

    Only bars up to `upto` (default: the last bar) are read, so the result is the prefix, by ``known_pos``, of
    the full run.
    """
    if not mult > 0:
        raise ValueError("mult must be positive")
    close = df["close"].to_numpy(dtype=float)
    n = len(close)
    atrs = _atr_values(atr, n).tolist()
    closes = close.tolist()
    points: list[ZigPoint] = []
    trend = 0                       # 0 nothing confirmed yet, +1 tracking a high, -1 tracking a low
    started = False
    hi_pos = lo_pos = 0
    hi_px = lo_px = math.nan
    for j in range(_last_bar(n, upto) + 1):
        c = closes[j]
        if c != c:                                  # missing close
            continue
        if not started:
            hi_pos = lo_pos = j
            hi_px = lo_px = c
            started = True
        else:
            if trend >= 0 and c > hi_px:
                hi_pos, hi_px = j, c
            if trend <= 0 and c < lo_px:
                lo_pos, lo_px = j, c
        threshold = mult * atrs[j]
        if not threshold > 0:                       # no ATR (NaN or flat market): nothing can be confirmed
            continue
        if trend == 0:
            high_ok = c <= hi_px - threshold
            low_ok = c >= lo_px + threshold
            if not (high_ok or low_ok):
                continue
            is_high = high_ok and (not low_ok or hi_pos < lo_pos)
        elif trend > 0:
            if c > hi_px - threshold:
                continue
            is_high = True
        else:
            if c < lo_px + threshold:
                continue
            is_high = False
        if is_high:
            points.append(ZigPoint(hi_pos, hi_px, "H", j))
            lo_pos = hi_pos + 1 + int(np.nanargmin(close[hi_pos + 1:j + 1]))
            lo_px = closes[lo_pos]
            trend = -1
        else:
            points.append(ZigPoint(lo_pos, lo_px, "L", j))
            hi_pos = lo_pos + 1 + int(np.nanargmax(close[lo_pos + 1:j + 1]))
            hi_px = closes[hi_pos]
            trend = 1
    return points


def fib_from_points(points: Sequence[tuple]) -> FibSet | None:
    """Fibonacci levels of the leg between the last two of the given ZigZag points.

    `points` are ``(pos, price, kind, known_pos)`` tuples (``ZigPoint`` or plain), oldest first. The leg runs
    from the second-to-last to the last point (low -> high is direction +1, high -> low is -1). Retracements
    sit back inside the leg, ``end - (end - start) * r``; extensions continue in the leg's direction past its
    end, ``end + (end - start) * (e - 1)``. None when fewer than two points are given.

    This is the cheap, per-bar way to get Fibonacci levels: the signals layer must run ``zigzag`` ONCE, and for
    each bar ``t`` pass the points confirmed by then (``known_pos <= t``, found by bisecting on ``known_pos``),
    instead of calling ``fibonacci(df, atr, upto=t)`` per bar, which repeats the whole ZigZag every time::

        pts = zigzag(df, atr)
        known = [p.known_pos for p in pts]
        fib_at = [fib_from_points(pts[:bisect_right(known, t)]) for t in range(len(df))]

    The result at ``t`` equals ``fibonacci(df, atr, upto=t)``: the ZigZag never revises a point once confirmed.
    """
    if len(points) < 2:
        return None
    (start_pos, start_price, start_kind, _), (end_pos, end_price, _, _) = points[-2], points[-1]
    span = end_price - start_price
    levels = {name: end_price - span * ratio for name, ratio in _RETRACEMENTS}
    levels.update({name: end_price + span * (ratio - 1) for name, ratio in _EXTENSIONS})
    return FibSet(start_pos, start_price, end_pos, end_price, 1 if start_kind == "L" else -1, levels)


def fibonacci(df: pd.DataFrame, atr: pd.Series, upto: int | None = None) -> FibSet | None:
    """Fibonacci levels of the most recent completed ZigZag leg (3 x ATR) known at bar `upto`.

    The leg runs between the last two confirmed ZigZag points (see ``fib_from_points`` for the level
    formulas); None when fewer than two points are confirmed. Every call runs the whole ZigZag from bar 0, so
    do not call it once per bar: run ``zigzag`` once and use ``fib_from_points`` on the points known at each
    bar (the recipe is in its docstring).
    """
    return fib_from_points(zigzag(df, atr, upto=upto))


# --------------------------------------------------------------------------- pivot points

def pivot_points(h: float, l: float, c: float) -> dict[str, float]:
    """Classic floor-trader pivots (P, R1-R3, S1-S3) and Camarilla levels (CR1-CR4, CS1-CS4) from a period's
    high, low and close."""
    p = (h + l + c) / 3
    rng = h - l
    out = {"P": p, "R1": 2 * p - l, "R2": p + rng, "R3": h + 2 * (p - l),
           "S1": 2 * p - h, "S2": p - rng, "S3": l - 2 * (h - p)}
    steps = [rng * 1.1 / div for div in (12, 6, 4, 2)]
    out.update({f"CR{i}": c + s for i, s in enumerate(steps, start=1)})
    out.update({f"CS{i}": c - s for i, s in enumerate(steps, start=1)})
    return out


# ------------------------------------------------------------------------- prior levels

def _period_rows(stamps: pd.DatetimeIndex, freq: str, current: bool) -> slice | None:
    """Rows of one calendar period (`freq` "W": Monday-Sunday weeks, "M": months) of a sorted, tz-naive index.

    `current`: the period that holds the last bar (from its first bar up to the last one). Otherwise the
    latest earlier period that has bars (periods without any bar are skipped), None if there is none.
    """
    periods = stamps.to_period(freq).asi8
    stop = len(periods) if current else int(np.searchsorted(periods, periods[-1], side="left"))
    if stop == 0:
        return None
    return slice(int(np.searchsorted(periods, periods[stop - 1], side="left")), stop)


def _checked_round_step(round_step: float) -> float:
    if not (math.isfinite(round_step) and round_step > 0):
        raise ValueError(f"round_step must be a positive finite number, got {round_step}")
    return float(round_step)


def round_numbers(price: float, round_step: float | None = None) -> tuple[float, float]:
    """The multiples of a round step just below and just above `price` (``below <= price <= above``).

    By default the step follows the price's scale: ``10**floor(log10(price)) / 10`` when the price starts with
    the digit 1 and ``/ 2`` otherwise (101 -> 100 / 110, 12 345 -> 12 000 / 13 000, 0.3 -> 0.3 / 0.35,
    1.2e-5 -> 1.2e-5 / 1.3e-5). `round_step` replaces that rule with a fixed step in price units, for markets
    whose psychological levels follow a convention rather than the price's scale: the forex "big figures",
    0.01 for EURUSD (1.0850 -> 1.08 / 1.09) or 1.0 for a JPY pair (156.37 -> 156 / 157). With either step a
    price on a multiple of the step is its own lower bound; float noise (0.3 / 0.05 is 5.999999999999999) never
    moves it down a step, and rounding never leaves the price outside its own bracket.

    Raises ValueError unless `price` is a positive finite number and `round_step`, when given, is one too.
    """
    if not (math.isfinite(price) and price > 0):
        raise ValueError(f"price must be a positive finite number, got {price}")
    if round_step is None:
        magnitude = 10.0 ** math.floor(math.log10(price))
        step = magnitude / (10 if price < magnitude * (2 - _NOISE) else 2)
    else:
        step = _checked_round_step(round_step)
    ratio = price / step
    k = round(ratio) if abs(ratio - round(ratio)) < _NOISE else math.floor(ratio)
    return min(k * step, price), max((k + 1) * step, price)


def prior_levels(df: pd.DataFrame, as_of: Literal["last", "next"] = "last",
                 round_step: float | None = None) -> dict[str, float]:
    """Reference levels from earlier periods. `df` needs a sorted DatetimeIndex (TypeError otherwise).

    ``as_of="last"`` (default) gives the levels in force when the last bar opened: that bar never contributes,
    so they can be used to judge it (e.g. close above ``h52``):

    * ``pdh pdl pdc``: high, low, close of the previous bar;
    * ``pwh pwl pwc`` / ``pmh pml pmc``: high, low, last close of the previous calendar week (Monday-Sunday) /
      month, i.e. the latest earlier period that has bars;
    * ``h52 l52``: highest high / lowest low of the 365 calendar days before the last bar, the last bar itself
      excluded (so a 7-day market and a 5-day market both mean 52 weeks; the whole frame when it is shorter);
    * ``round_below`` / ``round_above``: the multiples of a round step just below / above the last close, see
      ``round_numbers`` (a close on a round number is its own ``round_below``). `round_step` replaces the
      automatic step with a fixed one, e.g. 0.01 for the "big figures" of most forex pairs, 1.0 for a JPY pair.

    ``as_of="next"`` is the planning view for the next session: the last bar counts as finished history.
    ``pdh pdl pdc`` are the last bar's own values, ``pw*`` / ``pm*`` cover the week / month that contains the
    last bar (from its first bar up to the last one), and ``h52 l52`` include the last bar. The round numbers
    are the same in both views.

    Every key is always present; a level that cannot be computed yet (e.g. no previous month in the frame) is
    NaN. A `round_step` that is not a positive finite number raises ValueError, whatever the frame holds.
    """
    if as_of not in ("last", "next"):
        raise ValueError(f"as_of must be 'last' or 'next', got {as_of!r}")
    if round_step is not None:
        _checked_round_step(round_step)
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError("prior_levels needs a DataFrame with a DatetimeIndex (one row per bar date)")
    out = dict.fromkeys(_PRIOR_KEYS, math.nan)
    n = len(df)
    if n == 0:
        return out
    planning = as_of == "next"
    stamps = df.index.tz_localize(None) if df.index.tz is not None else df.index
    day = n - 1 if planning else n - 2
    if day >= 0:
        bar = df.iloc[day]
        out.update(pdh=float(bar["high"]), pdl=float(bar["low"]), pdc=float(bar["close"]))
    first = int(stamps.searchsorted(stamps[-1] - pd.Timedelta(days=_YEAR_DAYS), side="left"))
    year = df.iloc[first:n if planning else n - 1]
    if len(year):
        out.update(h52=float(year["high"].max()), l52=float(year["low"].min()))
    for prefix, freq in (("pw", "W"), ("pm", "M")):
        rows = _period_rows(stamps, freq, current=planning)
        if rows is not None:
            period = df.iloc[rows]
            out[prefix + "h"] = float(period["high"].max())
            out[prefix + "l"] = float(period["low"].min())
            out[prefix + "c"] = float(period["close"].iloc[-1])
    price = float(df["close"].iloc[-1])
    if math.isfinite(price) and price > 0:
        out["round_below"], out["round_above"] = round_numbers(price, round_step)
    return out
