"""Market structure ("smart money" concepts): trend state, break of structure (BOS), change of
character (CHoCH), fair value gaps (FVG) and order blocks (OB).

No lookahead
------------
* Per-bar outputs (`trend_state`, `bos_choch`, `fvg`, `ob_retest`) use rows <= t for the value at t,
  so computing them on data truncated at bar t reproduces the value at t. The trend warm-up is counted
  from the first bar of the frame, so it is prefix-stable too.
* A swing pivot is used only once it is known: `trend_state` from its `known_pos`, the break rules from
  `known_pos + 1` (the level has to be known on the previous bar for a close to *cross* it).
* The list helpers (`open_fvgs`, `order_blocks`) describe the picture as seen at bar `upto`, from rows
  <= upto only; `upto` is an integer position (negative counts from the end) and defaults to the last bar.
* Per-bar inputs (`trend`, `atr`) have one value per bar of df; a Series must carry df's index.

Definitions
-----------
* BOS / CHoCH: the close crosses the last known swing high (low). With the trend of the previous bar
  up or flat (down or flat) that is a BOS, against it a CHoCH. Every swing level fires at most once.
* Order block: for a bullish BOS at bar t, the last bearish candle (close < open) between the broken
  swing and t-1; its zone is that candle's [low, high]. Bearish blocks mirror this. A block becomes
  active after its BOS bar and is *mitigated* by the first later bar that reaches it (low <= top for a
  bullish block, high >= bot for a bearish one). CHoCH breaks create no order block.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from trader.analysis import indicators as ind
from trader.analysis.pivots import Pivot

__all__ = ["trend_state", "bos_choch", "fvg", "open_fvgs", "order_blocks", "ob_retest"]


# --------------------------------------------------------------------------------------------- helpers

def _by_known(pivots: list[Pivot], kind: str) -> list[Pivot]:
    """Pivots of one kind in the order they become known."""
    return sorted((p for p in pivots if p.kind == kind), key=lambda p: (p.known_pos, p.pos))


def _resolve_upto(upto: int | None, n: int) -> int:
    if upto is None:
        return n - 1
    u = int(upto)
    if u < 0:
        u += n
    if not 0 <= u < n:
        raise IndexError(f"upto={upto} is outside a frame of {n} bars")
    return u


def _per_bar(values, df: pd.DataFrame, name: str) -> np.ndarray:
    """One float per bar of df. A Series must carry df's index; other array-likes are taken by position."""
    if isinstance(values, pd.Series) and not values.index.equals(df.index):
        raise ValueError(f"{name} must be indexed like df (same index, same order)")
    arr = np.asarray(values, dtype=float)
    if arr.shape != (len(df),):
        raise ValueError(f"{name} must have one value per bar of df ({len(df)}), got shape {arr.shape}")
    return arr


def _trend_array(trend, df: pd.DataFrame) -> np.ndarray | None:
    """`trend` as floats in {-1, 0, 1} (sign of the value, NaN -> 0); None stays None."""
    if trend is None:
        return None
    return np.sign(np.nan_to_num(_per_bar(trend, df, "trend")))


def _trend_inputs(df: pd.DataFrame) -> pd.DataFrame:
    """The columns trend_state reads, computed exactly as indicators.compute_all computes them (same
    functions, same inputs) but without the other ~70 indicators."""
    d = df[["high", "low", "close"]].astype(float)
    close = d["close"]
    with np.errstate(divide="ignore", invalid="ignore"):
        cols = {"close": df["close"], "ema20": ind.ema(close, 20), "ema50": ind.ema(close, 50),
                "ema200": ind.ema(close, 200), "adx": ind.adx(d)[0]}
    return pd.DataFrame(cols, index=df.index).replace([np.inf, -np.inf], np.nan)


def _default_trend(df: pd.DataFrame, pivots: list[Pivot]) -> pd.Series:
    """trend_state(compute_all(df), pivots) at a fraction of the cost (identical result)."""
    return trend_state(_trend_inputs(df), pivots)


def _latest_known(pivots: list[Pivot], kind: str, n: int, lag: int) -> tuple[np.ndarray, list[Pivot]]:
    """For every bar t, the index into `ref` of the latest swing of `kind` (greatest pos) among those with
    known_pos <= t - lag, or -1 when there is none yet. Returns (index per bar, ref)."""
    ref = _by_known(pivots, kind)
    if not ref:
        return np.full(n, -1, dtype=np.int64), ref
    known = np.fromiter((p.known_pos for p in ref), dtype=np.int64, count=len(ref))
    pos = np.fromiter((p.pos for p in ref), dtype=np.int64, count=len(ref))
    # running "argmax of pos": index of the latest swing among the first i+1 known ones
    newest = pos > np.concatenate(([np.iinfo(np.int64).min], np.maximum.accumulate(pos)[:-1]))
    best = np.maximum.accumulate(np.where(newest, np.arange(len(ref)), 0))
    count = np.searchsorted(known, np.arange(n) - lag, side="right")      # swings known by t - lag
    return np.where(count > 0, best[np.maximum(count - 1, 0)], -1), ref


def _swing_direction(pivots: list[Pivot], kind: str, n: int) -> np.ndarray:
    """Per bar t: +1 when the latest known (known_pos <= t) swing of `kind` is above the one before it,
    -1 when below, 0 when equal or when fewer than two are known."""
    ev_t: list[int] = []
    ev_v: list[int] = []
    last = prev = None
    for p in _by_known(pivots, kind):
        if last is None or p.pos > last.pos:
            prev, last = last, p
        elif p.pos < last.pos and (prev is None or p.pos > prev.pos):
            prev = p
        else:
            continue                                   # older than the two latest swings: nothing changes
        v = 0 if prev is None else int(last.price > prev.price) - int(last.price < prev.price)
        if ev_t and ev_t[-1] == p.known_pos:
            ev_v[-1] = v
        else:
            ev_t.append(p.known_pos)
            ev_v.append(v)
    if not ev_t:
        return np.zeros(n, dtype=np.int64)
    j = np.searchsorted(np.asarray(ev_t), np.arange(n), side="right") - 1
    return np.where(j >= 0, np.asarray(ev_v)[np.maximum(j, 0)], 0)


def _gaps(hi: np.ndarray, lo: np.ndarray,
          floor: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(up, down, top, bot) per bar for the three-candle gap that ends on that bar. With `floor` (per bar),
    a gap counts only if top - bot >= floor; a NaN floor drops the gap."""
    hi2 = np.concatenate((np.full(2, np.nan), hi[:-2]))[:len(hi)]
    lo2 = np.concatenate((np.full(2, np.nan), lo[:-2]))[:len(lo)]
    up = lo > hi2
    down = hi < lo2
    top = np.where(up, lo, np.where(down, lo2, np.nan))
    bot = np.where(up, hi2, np.where(down, hi, np.nan))
    if floor is not None:
        with np.errstate(invalid="ignore"):
            big = (top - bot) >= floor
        up, down = up & big, down & big
        top, bot = np.where(big, top, np.nan), np.where(big, bot, np.nan)
    return up, down, top, bot


def _breaks(df: pd.DataFrame, pivots: list[Pivot], trend: np.ndarray) -> dict[int, tuple]:
    """Close-crosses of the last known swing levels, first cross per level only.

    Returns {+1: (bars, swing_pos, is_bos), -1: (...)}: the event bars, the pos of the swing that was
    broken and whether the break is a BOS (else a CHoCH)."""
    n = len(df)
    close = df["close"].to_numpy(dtype=float)
    prev_close = np.concatenate(([np.nan], close[:-1]))
    prev_trend = np.concatenate(([0.0], trend[:-1]))
    out = {}
    for direction, kind in ((1, "H"), (-1, "L")):
        idx, ref = _latest_known(pivots, kind, n, lag=1)
        level = np.full(n, np.nan)
        has = idx >= 0
        if ref:
            level[has] = np.fromiter((p.price for p in ref), dtype=float, count=len(ref))[idx[has]]
        if direction == 1:
            cross = (close > level) & (prev_close <= level)
        else:
            cross = (close < level) & (prev_close >= level)
        bars = np.flatnonzero(cross)
        if bars.size:
            swing = idx[bars]
            first = np.concatenate(([True], swing[1:] != swing[:-1]))   # each level fires once
            bars, swing = bars[first], swing[first]
            swing_pos = np.fromiter((ref[i].pos for i in swing), dtype=np.int64, count=len(swing))
        else:
            swing_pos = np.zeros(0, dtype=np.int64)
        is_bos = prev_trend[bars] * direction >= 0     # trend[t-1] not against the break
        out[direction] = (bars, swing_pos, is_bos)
    return out


def _blocks(df: pd.DataFrame, pivots: list[Pivot], trend: np.ndarray) -> list[dict]:
    """Every order block of the frame: {'pos','dir','top','bot','bos_pos'}, in BOS order per direction.
    A candle that would serve two breaks of the same direction is kept once (its first break)."""
    o = df["open"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    hi = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    ix = np.arange(len(df))
    last_opposite = {1: np.maximum.accumulate(np.where(c < o, ix, -1)),     # last bearish candle so far
                     -1: np.maximum.accumulate(np.where(c > o, ix, -1))}    # last bullish candle so far
    blocks = []
    for direction, (bars, swing_pos, is_bos) in _breaks(df, pivots, trend).items():
        seen = set()
        for t, sp in zip(bars[is_bos].tolist(), swing_pos[is_bos].tolist()):
            j = int(last_opposite[direction][t - 1])
            if j < sp or j in seen:            # no opposite candle since the swing, or already a block
                continue
            seen.add(j)
            blocks.append({"pos": j, "dir": direction, "top": float(hi[j]), "bot": float(lo[j]), "bos_pos": t})
    return blocks


# ----------------------------------------------------------------------------------------- public API

def trend_state(df_ind: pd.DataFrame, pivots: list[Pivot], warmup: int = 200) -> pd.Series:
    """int8 per bar: +1 up, -1 down, 0 range. Needs close, ema20, ema50, ema200, adx (from compute_all).

    score = sign(close-ema50) + sign(ema20-ema50) + sign(ema50-ema200) + swing term, where the swing term
    is +1 when the last two known swing highs AND the last two known swing lows are both rising, -1 when
    both are falling, else 0 ('known' = known_pos <= t, 'last' = greatest pos). The state is +1 when
    score >= 3, -1 when score <= -3, else 0; with adx < 15 (or NaN) only |score| == 4 counts.
    A NaN input makes its sign term 0.

    The first `warmup` bars of the frame are 0: the EMAs (seeded with the first close) and ADX are still
    warming up there, so their alignment is noise. Use warmup=0 on short frames such as tests.
    """
    missing = [col for col in ("close", "ema20", "ema50", "ema200", "adx") if col not in df_ind.columns]
    if missing:
        raise KeyError(f"trend_state needs columns {missing}; run indicators.compute_all first")
    if warmup < 0:
        raise ValueError(f"warmup must be >= 0, got {warmup}")
    n = len(df_ind)

    def col(name: str) -> np.ndarray:
        return df_ind[name].to_numpy(dtype=float)

    close, e20, e50, e200, adx = (col(name) for name in ("close", "ema20", "ema50", "ema200", "adx"))
    with np.errstate(invalid="ignore"):
        score = (np.nan_to_num(np.sign(close - e50)) + np.nan_to_num(np.sign(e20 - e50))
                 + np.nan_to_num(np.sign(e50 - e200)))
    hi_dir = _swing_direction(pivots, "H", n)
    lo_dir = _swing_direction(pivots, "L", n)
    score = score + np.where((hi_dir == 1) & (lo_dir == 1), 1, np.where((hi_dir == -1) & (lo_dir == -1), -1, 0))
    state = np.where(score >= 3, 1, np.where(score <= -3, -1, 0))
    weak = ~(adx >= 15)                                  # adx < 15 or NaN
    state = np.where(weak & (np.abs(score) != 4), 0, state)
    state[:warmup] = 0                                   # counted from the frame start: prefix-stable
    return pd.Series(state.astype(np.int8), index=df_ind.index, name="trend")


def bos_choch(df: pd.DataFrame, pivots: list[Pivot], trend: pd.Series) -> pd.DataFrame:
    """bool columns bos_up, bos_down, choch_up, choch_down.

    At bar t, SH / SL are the last known swing high / low (known_pos <= t-1, the greatest pos).
    bos_up: close[t] > SH and close[t-1] <= SH and trend[t-1] >= 0; choch_up: the same cross with
    trend[t-1] == -1. bos_down / choch_down mirror this below SL (bos when trend[t-1] <= 0, choch when
    trend[t-1] == +1). Each swing level fires at most once. `trend` has one value per bar of df (e.g.
    from trend_state; a Series must carry df's index, otherwise ValueError); NaN counts as 0.
    """
    n = len(df)
    tr = _trend_array(trend, df)
    cols = {name: np.zeros(n, dtype=bool) for name in ("bos_up", "bos_down", "choch_up", "choch_down")}
    for direction, (bars, _, is_bos) in _breaks(df, pivots, tr).items():
        suffix = "up" if direction == 1 else "down"
        cols[f"bos_{suffix}"][bars[is_bos]] = True
        cols[f"choch_{suffix}"][bars[~is_bos]] = True
    return pd.DataFrame(cols, index=df.index)


def fvg(df: pd.DataFrame, atr: pd.Series | None = None, min_size_atr: float = 0.25) -> pd.DataFrame:
    """Three-candle fair value gaps: bool fvg_up (low[t] > high[t-2]) and fvg_down (high[t] < low[t-2]),
    with the gap bounds at the bar where it formed (up: bot = high[t-2], top = low[t]; down:
    top = low[t-2], bot = high[t]); fvg_top / fvg_bot are NaN on the other bars.

    With `atr` (one value per bar of df, e.g. compute_all's atr14), a gap counts only if
    top - bot >= min_size_atr * atr[t]; a NaN atr drops it. Without `atr` every gap counts."""
    floor = None if atr is None else min_size_atr * _per_bar(atr, df, "atr")
    up, down, top, bot = _gaps(df["high"].to_numpy(dtype=float), df["low"].to_numpy(dtype=float), floor)
    return pd.DataFrame({"fvg_up": up, "fvg_down": down, "fvg_top": top, "fvg_bot": bot}, index=df.index)


def open_fvgs(df: pd.DataFrame, upto: int | None = None, max_age: int = 60, atr: pd.Series | None = None,
              min_size_atr: float = 0.25) -> list[dict]:
    """Gaps formed at pos in [upto - max_age, upto] and still unfilled at `upto`, sorted by pos:
    [{'pos', 'dir' (+1 up / -1 down), 'top', 'bot'}]. An up gap is filled once a later low (bars
    pos+1 .. upto) reaches its bot; a down gap once a later high reaches its top. `atr` / `min_size_atr`
    apply the minimum-size rule of fvg (atr has one value per bar of df)."""
    n = len(df)
    floor = None if atr is None else min_size_atr * _per_bar(atr, df, "atr")
    if n == 0:
        return []
    upto = _resolve_upto(upto, n)
    start = max(upto - max_age, 0)
    hi = df["high"].to_numpy(dtype=float)[:upto + 1]
    lo = df["low"].to_numpy(dtype=float)[:upto + 1]
    up, down, top, bot = _gaps(hi, lo, None if floor is None else floor[:upto + 1])
    # suffix extremes over [i, upto] for the fill checks (NaN-tolerant)
    low_after = np.fmin.accumulate(lo[::-1])[::-1]
    high_after = np.fmax.accumulate(hi[::-1])[::-1]
    out = []
    for t in (np.flatnonzero((up | down)[start:]) + start).tolist():
        if up[t]:
            filled = t < upto and low_after[t + 1] <= bot[t]
        else:
            filled = t < upto and high_after[t + 1] >= top[t]
        if not filled:
            out.append({"pos": t, "dir": 1 if up[t] else -1, "top": float(top[t]), "bot": float(bot[t])})
    return out


def order_blocks(df: pd.DataFrame, pivots: list[Pivot], upto: int | None = None, max_age: int = 120,
                 trend: pd.Series | None = None) -> list[dict]:
    """Order blocks as seen at bar `upto` (default: the last bar), sorted by pos.

    For each bos_up (bos_down) event at a bar t <= upto, the block is the last bearish (bullish) candle in
    [pos of the broken swing, t-1]: {'pos', 'dir' (+1 bullish / -1 bearish), 'top' (its high), 'bot' (its
    low), 'mitigated', 'bos_pos' (t, the bar from which the block is known)}. 'mitigated' is True once a
    bar in (t, upto] reached the zone (low <= top for a bullish block, high >= bot for a bearish one).
    Only blocks with pos >= upto - max_age are returned.

    One candle is never two blocks of the same direction. That case arises when a swing confirmed only
    after a first break sits at or before that break's block candle, and no opposite candle follows the
    block before the next break: both breaks would pick the same candle. It is returned once, with the
    first break as its bos_pos (and its mitigation counted from there).

    `trend` (optional, one value per bar of df, e.g. the frame's trend column; a Series must carry df's
    index) classifies the breaks; when omitted it is trend_state(compute_all(df[:upto+1]), pivots),
    computed with only the indicators it needs.
    """
    n = len(df)
    tr = _trend_array(trend, df)
    if n == 0:
        return []
    upto = _resolve_upto(upto, n)
    d = df.iloc[:upto + 1]
    tr = _default_trend(d, pivots).to_numpy(dtype=float) if tr is None else tr[:upto + 1]
    hi = d["high"].to_numpy(dtype=float)
    lo = d["low"].to_numpy(dtype=float)
    low_after = np.fmin.accumulate(lo[::-1])[::-1]       # min low over [i, upto]
    high_after = np.fmax.accumulate(hi[::-1])[::-1]
    out = []
    for b in _blocks(d, pivots, tr):
        if b["pos"] < upto - max_age:
            continue
        t = b["bos_pos"]
        if t >= upto:
            mitigated = False
        elif b["dir"] == 1:
            mitigated = bool(low_after[t + 1] <= b["top"])
        else:
            mitigated = bool(high_after[t + 1] >= b["bot"])
        out.append({"pos": b["pos"], "dir": b["dir"], "top": b["top"], "bot": b["bot"],
                    "mitigated": mitigated, "bos_pos": t})
    return sorted(out, key=lambda b: (b["pos"], b["dir"]))


def ob_retest(df: pd.DataFrame, pivots: list[Pivot], trend: pd.Series | None = None,
              max_age: int | None = 120) -> pd.DataFrame:
    """bool ob_retest_bull / ob_retest_bear.

    ob_retest_bull at t: low[t] <= top of a bullish block whose BOS bar is before t and which is still
    unmitigated, and close[t] > top. ob_retest_bear mirrors it (high[t] >= bot of an unmitigated bearish
    block and close[t] < bot). The first bar that reaches a block mitigates it, so each block can fire
    only on its first touch, and only if that bar closes back outside the zone.

    A block expires when it gets too old, measured at the retest bar: it can only be touched while
    t - pos <= max_age (None: never expires). So the blocks live at t are those of
    order_blocks(upto=t-1, max_age=max_age) that are unmitigated and have t - pos <= max_age.

    Equivalent to rebuilding the blocks at every bar: a block's BOS at bar b uses rows <= b and pivots
    known by b-1, the block is looked at only from b+1, and blocks do not interact, so the value at t
    depends on rows <= t only. `trend` as in order_blocks (default: trend_state(compute_all(df), pivots),
    computed with only the indicators it needs).
    """
    n = len(df)
    tr = _trend_array(trend, df)
    if tr is None:
        tr = _default_trend(df, pivots).to_numpy(dtype=float)
    hi = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    hit = {1: np.zeros(n, dtype=bool), -1: np.zeros(n, dtype=bool)}
    for b in _blocks(df, pivots, tr):
        start = b["bos_pos"] + 1
        stop = n if max_age is None else min(n, b["pos"] + max_age + 1)   # last bar it may be touched: pos+max_age
        if b["dir"] == 1:
            touches = np.flatnonzero(lo[start:stop] <= b["top"])
        else:
            touches = np.flatnonzero(hi[start:stop] >= b["bot"])
        if touches.size:
            t = start + int(touches[0])                                   # first touch mitigates the block
            closed_outside = close[t] > b["top"] if b["dir"] == 1 else close[t] < b["bot"]
            if closed_outside:
                hit[b["dir"]][t] = True
    return pd.DataFrame({"ob_retest_bull": hit[1], "ob_retest_bear": hit[-1]}, index=df.index)
