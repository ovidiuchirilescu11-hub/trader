"""Chart figures: double top / bottom, triangles, rectangle, flags, head and shoulders.

Figures are built from *known* swing pivots and followed bar by bar by one scanner, so whatever is reported at
bar t uses only rows <= t and pivots with ``known_pos <= t`` (no lookahead). ``figure_signals`` and
``detect_figures`` run the same scanner, always with ``LOOKBACK``: the figures drawn on the chart are exactly the
ones whose confirmations are validated as signals. ``display_figures`` then picks the few worth drawing.

The scanner, at each bar t
--------------------------
1. Every live (forming) figure is updated with bar t. It *confirms* on its first close beyond its breakout
   line (neckline or boundary, extended to bar t). A double or a head-and-shoulders *fails* on a close more
   than 0.5*A beyond its extreme. A figure *expires* (silently disappears) once its first point is more than
   ``LOOKBACK`` bars old; a triangle also at its apex; a rectangle also once its boundaries, extended to bar
   t, stop being parallel (width at t outside 0.6..1/0.6 of the width at its first pivot); a flag also when
   20 flag bars pass without a breakout, or as soon as the flag gives back more than 50% of its impulse.
2. When pivots become known at t, the detectors look for figures *completed at t* (whose last pivot became
   known at t), with A = ATR[t]. Each pivot set is therefore judged once, on its completion bar, and among
   the candidate sets the most recent qualifying one wins.
3. A new figure replaces the forming figure of its group (one at a time per group: each double, each
   head-and-shoulders, each flag direction, and one "consolidation" shared by the triangles and the rectangle,
   whose pivot set is refitted as new pivots arrive). It never reuses a pivot of a confirmed or failed figure
   of its group, so the same figure is never reported, or confirmed, twice. The new figure is updated with
   bar t as well, so a breakout during the k-bar pivot delay confirms on the completion bar; a candidate
   that already expired on its completion bar is dropped and replaces nothing.

Rules (A = ATR at the evaluation bar, "the line at t" = the line extended to bar t)
---------------------------------------------------------------------------------
* double_bottom: known lows L1, L2 8-60 bars apart with |L1 - L2| <= 0.6A and no bar low between them below
  min(L1, L2). The neckline H is the highest known high between them, with H - max(L1, L2) >= 2A.
  Confirm on close > H, target H + (H - min(L1, L2)); fail on close < min(L1, L2) - 0.5A.
  double_top is the mirror.
* Triangles and rectangle: the most recent known pivots of both kinds (within lookback, at most 10), with
  >= 2 highs and >= 2 lows that interleave. Least-squares lines go through the highs and through the lows,
  and every pivot lies within 1.0A of its line. The set starts with the most recent pivots and grows
  backwards while it still qualifies, so the figure keeps as many touches as possible.
  - tri_asc: |slope_high| <= 0.05A and slope_low >= 0.1A (slopes per bar);
  - tri_desc: slope_high <= -0.1A and |slope_low| <= 0.05A;
  - tri_sym: slope_high <= -0.05A and slope_low >= 0.05A;
  - every triangle: 0 < width at the last pivot < 60% of the width at the first pivot, and the apex (where
    the lines meet) still ahead of the evaluation bar. Its boundaries are the fitted lines;
  - rect: |slope| <= 0.05A for both fitted lines, and parallel sides: the fitted lines are 0.6 to 1/0.6
    times as far apart at the last pivot as at the first. Its boundaries are the fitted lines shifted out
    (same slopes) to the most extreme high / low of the bars from the first to the last pivot; their mean
    distance, the width, is 2A..8A, and every touch lies within 25% of the width from its boundary.
  Confirm up on close > upper boundary at t, down on close < lower boundary at t, both ways for every kind
  (the direction becomes the break direction). Target = the broken boundary at t +- the initial width
  (triangles: the width at the first pivot, capped at the pattern's range = highest pivot high - lowest
  pivot low) or the width (rectangle).
* flag_bull: a known high P that tops an impulse of >= 3A over <= 10 bars (P minus the lowest low of the 10
  bars before it, P being the highest bar of that leg). The flag is made of the 5-20 bars between P and the
  bar under test: the least-squares lines of their highs and of their lows both slope <= 0, and the flag
  gives back at most 50% of the impulse. The channel is those lines shifted out (same slopes) to the flag's
  most extreme high and low; it is narrower than 50% of the impulse. Confirm on close > upper channel line
  at t, target = that line + the impulse. flag_bear is the mirror.
* hs_top: known highs LS < Head < RS (RS the latest) with Head > max(LS, RS) + 0.5A and |LS - RS| <= 1.0A,
  Head the highest bar of the pattern and each shoulder the highest bar of its own leg. The neckline joins
  the lowest known low between LS and Head and the lowest known low between Head and RS, and each shoulder
  stands >= 0.5A above it. Confirm on close < neckline at t, target = neckline at t - (Head - neckline under
  the head); fail on close > Head + 0.5A. hs_bottom is the mirror.

Drawing (``Figure``): ``points`` are the key pivots in time order (for a flag: impulse start, pole top, end
of the flag on its opposite line). Triangles, rectangles and flags carry both boundaries: ``neckline`` is the
upper one and ``line2`` the lower one. Doubles and head-and-shoulders carry their neckline only (``line2`` is
None). Lines run from the first point (a flag: the pole) to the confirmation / failure bar, or to ``upto``
while forming. A forming rectangle or symmetric triangle has no direction and no target yet. A failed figure
keeps its geometry but has no target.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .pivots import Pivot

__all__ = ["Figure", "FIGURE_NAMES_RO", "SIGNAL_COLUMNS", "LOOKBACK", "detect_figures", "display_figures",
           "figure_signals"]

FIGURE_NAMES_RO = {
    "double_top": "Dublu vârf", "double_bottom": "Dublu fund", "tri_asc": "Triunghi ascendent",
    "tri_desc": "Triunghi descendent", "tri_sym": "Triunghi simetric", "rect": "Dreptunghi (consolidare)",
    "flag_bull": "Steag de cumpărare", "flag_bear": "Steag de vânzare", "hs_top": "Cap și umeri",
    "hs_bottom": "Cap și umeri inversat",
}

SIGNAL_COLUMNS = (
    "fig_double_bottom_up", "fig_double_top_down", "fig_tri_asc_up", "fig_tri_asc_down", "fig_tri_desc_up",
    "fig_tri_desc_down", "fig_tri_sym_up", "fig_tri_sym_down", "fig_rect_up", "fig_rect_down",
    "fig_flag_bull_up", "fig_flag_bear_down", "fig_hs_top_down", "fig_hs_bottom_up",
)

LOOKBACK = 120            # bars: pivots older than this are not used, figures older than this expire

# Thresholds in ATR units (A) unless noted.
DOUBLE_TOL = 0.6          # |L1 - L2|, |H1 - H2|
DOUBLE_GAP = (8, 60)      # bars between the two bottoms / tops
DOUBLE_HEIGHT = 2.0       # neckline distance from the nearer bottom / top
FAIL_BUFFER = 0.5         # a forming double / H&S fails on a close this far beyond its extreme
FLAT = 0.05               # |slope| per bar of a flat side (triangles, rectangle)
TRI_STEEP = 0.1           # slope per bar of the sloped side of an ascending / descending triangle
SYM_SLOPE = 0.05          # minimum slope per bar of both sides of a symmetric triangle
CONVERGE = 0.6            # triangle: width at the last pivot < 60% of the width at the first pivot;
                          # rectangle: that ratio stays within CONVERGE..1/CONVERGE (parallel sides)
FIT_TOL = 1.0             # every pivot of a triangle / rectangle lies within 1.0 A of its fitted line
MAX_SET = 10              # at most 10 pivots per triangle / rectangle
RECT_WIDTH = (2.0, 8.0)   # rectangle width (mean distance between its boundaries)
RECT_TOUCH = 0.25         # every rectangle touch lies within 25% of the width from its boundary (fraction)
FLAG_IMPULSE = 3.0        # minimum impulse
FLAG_POLE_BARS = 10       # the impulse spans at most 10 bars
FLAG_BARS = (5, 20)       # flag length in bars
FLAG_WIDTH = 0.5          # channel width < 50% of the impulse (fraction of the impulse)
FLAG_RETRACE = 0.5        # the flag gives back at most 50% of the impulse (fraction of the impulse)
HS_HEAD = 0.5             # head beyond both shoulders
HS_SHOULDERS = 1.0        # |LS - RS|
HS_NECK_GAP = 0.5         # each shoulder stands at least this far beyond the neckline
ACTIVE_BARS = 2           # display: a figure confirmed on the last 2 bars is "active" (the advice cites it)

_GROUP = {"double_bottom": "double_bottom", "double_top": "double_top", "hs_top": "hs_top",
          "hs_bottom": "hs_bottom", "tri_asc": "consolidation", "tri_desc": "consolidation",
          "tri_sym": "consolidation", "rect": "consolidation", "flag_bull": "flag_bull", "flag_bear": "flag_bear"}
_COLUMN = {(name[4:].rsplit("_", 1)[0], 1 if name.endswith("_up") else -1): i
           for i, name in enumerate(SIGNAL_COLUMNS)}


@dataclass
class Figure:
    kind: str            # double_top double_bottom tri_asc tri_desc tri_sym rect flag_bull flag_bear hs_top hs_bottom
    direction: int       # expected breakout direction (+1/-1); tri_sym/rect get the break direction once confirmed (0 while forming)
    state: str           # "forming" | "confirmed" | "failed"
    points: list[tuple[int, float]]      # key pivot (pos, price) for drawing
    neckline: tuple[int, float, int, float] | None   # (pos, price, pos, price); triangles, rectangles, flags: upper boundary
    line2: tuple[int, float, int, float] | None      # lower boundary of triangles, rectangles, flags; None otherwise
    target: float | None                 # measured move
    confirmed_pos: int | None
    name_ro: str


# ------------------------------------------------------------------------------------------- lines
# A line is (x0, y0, slope): y(x) = y0 + slope * (x - x0), x in bar positions.

def _at(line: tuple[float, float, float], x: float) -> float:
    return line[1] + line[2] * (x - line[0])


def _fit(xs, ys) -> tuple[float, float, float]:
    """Least-squares line through the points (plain Python, so results never depend on array layout)."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sxy = 0.0
    for x, y in zip(xs, ys):
        dx = x - mx
        sxx += dx * dx
        sxy += dx * (y - my)
    return mx, my, (sxy / sxx if sxx > 0 else 0.0)


def _segment(line: tuple[float, float, float], start: int, end: int) -> tuple[int, float, int, float]:
    return start, _at(line, start), end, _at(line, end)


def _key(p: Pivot) -> tuple[int, str]:
    return p.pos, p.kind


# ---------------------------------------------------------------------------------- tracked figures

class _Track:
    """A pivot-based figure followed by the scanner (internal, mutable)."""
    __slots__ = ("kind", "group", "keys", "points", "first", "direction", "up", "dn", "height",
                 "fail_lo", "fail_hi", "apex", "width0", "state", "end", "broke")

    def __init__(self, kind, keys, points, direction, up, dn, height, fail_lo=None, fail_hi=None, apex=None,
                 width0=None):
        self.kind = kind
        self.group = _GROUP[kind]
        self.keys = keys                # pivots used, as (pos, kind)
        self.points = points            # [(pos, price)] in time order
        self.first = points[0][0]
        self.direction = direction      # expected direction, 0 = either way
        self.up = up                    # line whose upward break confirms (or None)
        self.dn = dn                    # line whose downward break confirms (or None)
        self.height = height            # measured move
        self.fail_lo = fail_lo          # fails on close < fail_lo - FAIL_BUFFER * A
        self.fail_hi = fail_hi          # fails on close > fail_hi + FAIL_BUFFER * A
        self.apex = apex                # triangles expire at the apex
        self.width0 = width0            # rectangle: width at the first point (it expires once no longer parallel)
        self.state = "forming"          # forming | confirmed | failed | expired | replaced
        self.end = None                 # bar of the confirmation / failure
        self.broke = 0                  # break direction once confirmed


class _Flag:
    """A flag pole followed by the scanner; its channel is refitted on every bar (internal, mutable)."""
    __slots__ = ("kind", "group", "keys", "sign", "pole", "extreme", "base_pos", "base", "impulse", "first",
                 "state", "valid", "top", "bottom", "last", "end")

    def __init__(self, kind, keys, sign, pole, extreme, base_pos, base, impulse):
        self.kind = kind
        self.group = _GROUP[kind]
        self.keys = keys
        self.sign = sign                # +1 bull flag, -1 bear flag
        self.pole = pole                # position of the pole top (bottom for a bear flag)
        self.extreme = extreme          # its price
        self.base_pos = base_pos        # start of the impulse
        self.base = base
        self.impulse = impulse
        self.first = base_pos
        self.state = "forming"          # forming | confirmed | expired | replaced
        self.valid = False              # the flag qualifies on the current bar
        self.top = self.bottom = None   # channel lines of the last valid evaluation
        self.last = None                # last flag bar of that evaluation
        self.end = None


# ------------------------------------------------------------------------------------------ scanner

class _Scanner:
    def __init__(self, df: pd.DataFrame, atr, pivots: list[Pivot], lookback: int = LOOKBACK):
        n = len(df)
        a = np.asarray(atr, dtype=float)
        if a.shape != (n,):
            raise ValueError("atr must be aligned with df")
        self.high = df["high"].to_numpy(dtype=float).tolist()
        self.low = df["low"].to_numpy(dtype=float).tolist()
        self.close = df["close"].to_numpy(dtype=float).tolist()
        self.atr = a.tolist()
        self.lookback = int(lookback)
        self.queue = sorted(pivots, key=lambda p: (p.known_pos, p.pos, p.kind))
        self.qi = 0
        self.hpos: list[int] = []           # known highs, sorted by pos (positions, pivots)
        self.highs: list[Pivot] = []
        self.lpos: list[int] = []           # known lows, sorted by pos
        self.lows: list[Pivot] = []
        self.live: dict[str, _Track | _Flag] = {}     # group -> its forming figure
        self.tracks: list[_Track | _Flag] = []         # every figure ever registered, in order
        self.used: dict[str, set] = {g: set() for g in set(_GROUP.values())}
        self.signals = np.zeros((n, len(SIGNAL_COLUMNS)), dtype=bool)

    def run(self, upto: int) -> "_Scanner":
        for t in range(upto + 1):
            for g in list(self.live):
                f = self.live[g]
                self._update(f, t)
                if f.state != "forming":
                    del self.live[g]
            new = self._learn(t)
            if new:
                a = self.atr[t]
                if a > 0:                           # also skips a NaN ATR
                    for f in self._detect(t, a, new):
                        self._register(f, t)
        return self

    # -- bookkeeping

    def _learn(self, t: int) -> list[Pivot]:
        """Add the pivots that become known at bar t; return them."""
        new = []
        q = self.queue
        while self.qi < len(q) and q[self.qi].known_pos <= t:
            p = q[self.qi]
            self.qi += 1
            if not 0 <= p.pos <= t:                 # a pivot is never known before its own bar
                continue
            pos_list, piv_list = (self.hpos, self.highs) if p.kind == "H" else (self.lpos, self.lows)
            i = bisect.bisect_right(pos_list, p.pos)
            pos_list.insert(i, p.pos)
            piv_list.insert(i, p)
            new.append(p)
        return new

    def _register(self, f, t: int) -> None:
        g = f.group
        if f.keys & self.used[g]:
            return
        self._update(f, t)                          # the completion bar may already confirm it
        if f.state == "expired":                    # dead on arrival: keep the current figure of the group
            return
        old = self.live.pop(g, None)
        if old is not None:
            old.state = "replaced"
        self.tracks.append(f)
        if f.state == "forming":
            self.live[g] = f

    def _confirm(self, f, t: int, direction: int) -> None:
        f.state = "confirmed"
        f.end = t
        if isinstance(f, _Track):
            f.broke = direction
        self.used[f.group] |= f.keys
        col = _COLUMN.get((f.kind, direction))
        if col is not None:
            self.signals[t, col] = True

    def _envelope(self, up, dn, lo: int, hi: int):
        """`up` and `dn` shifted out (same slopes) to the most extreme high / low of bars lo..hi (inclusive)."""
        high, low = self.high, self.low
        rise = max(high[x] - _at(up, x) for x in range(lo, hi + 1))
        drop = max(_at(dn, x) - low[x] for x in range(lo, hi + 1))
        return (up[0], up[1] + rise, up[2]), (dn[0], dn[1] - drop, dn[2])

    # -- per-bar updates

    def _update(self, f, t: int) -> None:
        if isinstance(f, _Flag):
            self._update_flag(f, t)
            return
        if t - f.first > self.lookback or (f.apex is not None and t >= f.apex) or \
                (f.width0 is not None and not CONVERGE <= (_at(f.up, t) - _at(f.dn, t)) / f.width0 <= 1 / CONVERGE):
            f.state = "expired"                     # too old, past the apex, or a rectangle turned wedge / fan
            return
        c = self.close[t]
        if f.up is not None and c > _at(f.up, t):
            self._confirm(f, t, 1)
        elif f.dn is not None and c < _at(f.dn, t):
            self._confirm(f, t, -1)
        else:
            buffer = FAIL_BUFFER * self.atr[t]
            if (f.fail_lo is not None and c < f.fail_lo - buffer) or \
                    (f.fail_hi is not None and c > f.fail_hi + buffer):
                f.state = "failed"
                f.end = t
                self.used[f.group] |= f.keys

    def _update_flag(self, f: _Flag, t: int) -> None:
        """The flag is the bars pole+1 .. t-1; bar t is the one that may break out of it."""
        f.valid = False
        m = t - 1 - f.pole
        if m > FLAG_BARS[1]:
            f.state = "expired"                     # 20 flag bars without a breakout
            return
        if m < FLAG_BARS[0]:
            return
        lo, hi = f.pole + 1, t - 1                  # the flag bars, inclusive
        if f.sign > 0:
            retrace = f.extreme - min(self.low[lo:hi + 1])
        else:
            retrace = max(self.high[lo:hi + 1]) - f.extreme
        if retrace > FLAG_RETRACE * f.impulse:
            f.state = "expired"                     # the pull-back only gets deeper: not a flag any more
            return
        xs = range(lo, hi + 1)
        top = _fit(xs, self.high[lo:hi + 1])
        bottom = _fit(xs, self.low[lo:hi + 1])
        eps = 1e-9 * f.impulse
        if f.sign > 0 and (top[2] > eps or bottom[2] > eps):
            return
        if f.sign < 0 and (top[2] < -eps or bottom[2] < -eps):
            return
        top, bottom = self._envelope(top, bottom, lo, hi)
        if max(_at(top, lo) - _at(bottom, lo), _at(top, hi) - _at(bottom, hi)) >= FLAG_WIDTH * f.impulse:
            return
        f.valid = True
        f.top, f.bottom, f.last = top, bottom, hi
        c = self.close[t]
        if f.sign > 0 and c > _at(top, t):
            self._confirm(f, t, 1)
        elif f.sign < 0 and c < _at(bottom, t):
            self._confirm(f, t, -1)

    # -- detectors (figures completed at bar t)

    def _detect(self, t: int, a: float, new: list[Pivot]) -> list:
        found = [self._double(t, a, new, bottom=True), self._double(t, a, new, bottom=False),
                 self._head_shoulders(t, a, new, top=True), self._head_shoulders(t, a, new, top=False),
                 self._consolidation(t, a)]
        found += [self._pole(p, a) for p in new]
        return [f for f in found if f is not None]

    def _double(self, t: int, a: float, new: list[Pivot], bottom: bool) -> _Track | None:
        ext = self.lows if bottom else self.highs            # the two bottoms (tops)
        mid, mpos = (self.highs, self.hpos) if bottom else (self.lows, self.lpos)
        if len(ext) < 2 or not mid:
            return None
        p2 = ext[-1]
        fresh = p2.known_pos == t                             # the usual case: the second bottom just became known
        if not fresh and not any(p.pos < p2.pos for p in new):
            return None                                       # no new pivot can complete a double here
        kind = "double_bottom" if bottom else "double_top"
        s = -1.0 if bottom else 1.0                           # s * price grows towards the extreme
        bars = self.low if bottom else self.high
        used = self.used[kind]
        lim = t - self.lookback
        for i in range(len(ext) - 2, -1, -1):                 # most recent first bottom (top) first
            p1 = ext[i]
            gap = p2.pos - p1.pos
            if gap < DOUBLE_GAP[0]:
                continue
            if gap > DOUBLE_GAP[1] or p1.pos < lim:
                break
            if abs(p1.price - p2.price) > DOUBLE_TOL * a:
                continue
            j0, j1 = bisect.bisect_right(mpos, p1.pos), bisect.bisect_left(mpos, p2.pos)
            if j0 >= j1:
                continue
            neck = min(mid[j0:j1], key=lambda p: s * p.price)
            if not fresh and max(p1.known_pos, neck.known_pos) != t:
                continue
            if min(s * p1.price, s * p2.price) - s * neck.price < DOUBLE_HEIGHT * a:
                continue
            between = bars[p1.pos + 1:p2.pos]
            if (min(between) < min(p1.price, p2.price)) if bottom else (max(between) > max(p1.price, p2.price)):
                continue
            keys = frozenset((_key(p1), _key(neck), _key(p2)))
            if keys & used:
                continue
            line = (float(p1.pos), neck.price, 0.0)
            extreme = min(p1.price, p2.price) if bottom else max(p1.price, p2.price)
            return _Track(kind, keys, [(p1.pos, p1.price), (neck.pos, neck.price), (p2.pos, p2.price)],
                          direction=1 if bottom else -1, up=line if bottom else None, dn=None if bottom else line,
                          height=abs(neck.price - extreme),
                          fail_lo=extreme if bottom else None, fail_hi=None if bottom else extreme)
        return None

    def _head_shoulders(self, t: int, a: float, new: list[Pivot], top: bool) -> _Track | None:
        ext = self.highs if top else self.lows                # shoulders and head
        mid, mpos = (self.lows, self.lpos) if top else (self.highs, self.hpos)
        if len(ext) < 3 or len(mid) < 2:
            return None
        rs = ext[-1]
        fresh = rs.known_pos == t                             # the usual case: the right shoulder just became known
        if not fresh and not any(p.pos < rs.pos for p in new):
            return None                                       # no new pivot can complete a figure here
        kind = "hs_top" if top else "hs_bottom"
        s = 1.0 if top else -1.0                              # s * price grows towards the head
        bars = self.high if top else self.low
        used = self.used[kind]
        lim = t - self.lookback
        for hi in range(len(ext) - 2, 0, -1):                 # most recent head first
            head = ext[hi]
            if head.pos < lim:
                break
            if s * (head.price - rs.price) <= HS_HEAD * a:
                continue
            j2, j3 = bisect.bisect_right(mpos, head.pos), bisect.bisect_left(mpos, rs.pos)
            if j2 >= j3:
                continue
            n2 = min(mid[j2:j3], key=lambda p: s * p.price)
            for li in range(hi - 1, -1, -1):                  # most recent left shoulder first
                ls = ext[li]
                if ls.pos < lim:
                    break
                if abs(ls.price - rs.price) > HS_SHOULDERS * a or s * (head.price - ls.price) <= HS_HEAD * a:
                    continue
                j0, j1 = bisect.bisect_right(mpos, ls.pos), bisect.bisect_left(mpos, head.pos)
                if j0 >= j1:
                    continue
                n1 = min(mid[j0:j1], key=lambda p: s * p.price)
                pts = (ls, n1, head, n2, rs)
                if not fresh and max(p.known_pos for p in pts) != t:
                    continue
                pattern, leg1, leg2 = bars[ls.pos:rs.pos + 1], bars[ls.pos:n1.pos + 1], bars[n2.pos:rs.pos + 1]
                if top and (max(pattern) > head.price or max(leg1) > ls.price or max(leg2) > rs.price):
                    continue
                if not top and (min(pattern) < head.price or min(leg1) < ls.price or min(leg2) < rs.price):
                    continue
                neck = (float(n1.pos), n1.price, (n2.price - n1.price) / (n2.pos - n1.pos))
                if min(s * (ls.price - _at(neck, ls.pos)), s * (rs.price - _at(neck, rs.pos))) < HS_NECK_GAP * a:
                    continue
                keys = frozenset(_key(p) for p in pts)
                if keys & used:
                    continue
                return _Track(kind, keys, [(p.pos, p.price) for p in pts], direction=-1 if top else 1,
                              up=None if top else neck, dn=neck if top else None,
                              height=s * (head.price - _at(neck, head.pos)),
                              fail_lo=None if top else head.price, fail_hi=head.price if top else None)
        return None

    def _consolidation(self, t: int, a: float) -> _Track | None:
        lim = t - self.lookback
        recent = (self.highs[bisect.bisect_left(self.hpos, lim):][-MAX_SET:]
                  + self.lows[bisect.bisect_left(self.lpos, lim):][-MAX_SET:])
        if len(recent) < 4:
            return None
        recent = sorted(recent, key=lambda p: (p.pos, p.kind))[-MAX_SET:]
        used = self.used["consolidation"]
        best = None
        has_new = False
        for s in range(len(recent) - 1, -1, -1):               # grow the set backwards from the newest pivot
            p = recent[s]
            if _key(p) in used:
                break
            has_new = has_new or p.known_pos == t
            if not has_new or len(recent) - s < 4:
                continue
            f = self._fit_consolidation(recent[s:], a, t)
            if f is not None:
                best = f
            elif best is not None:
                break
        return best

    def _fit_consolidation(self, pivots: list[Pivot], a: float, t: int) -> _Track | None:
        hs = [p for p in pivots if p.kind == "H"]
        ls = [p for p in pivots if p.kind == "L"]
        if len(hs) < 2 or len(ls) < 2:
            return None
        if not (ls[0].pos < hs[-1].pos and hs[0].pos < ls[-1].pos):      # highs and lows interleave
            return None
        up = _fit([p.pos for p in hs], [p.price for p in hs])
        dn = _fit([p.pos for p in ls], [p.price for p in ls])
        tol = FIT_TOL * a
        if any(abs(p.price - _at(up, p.pos)) > tol for p in hs) or \
                any(abs(p.price - _at(dn, p.pos)) > tol for p in ls):
            return None
        x0, x1 = pivots[0].pos, pivots[-1].pos
        w0 = _at(up, x0) - _at(dn, x0)
        w1 = _at(up, x1) - _at(dn, x1)
        su, sd = up[2], dn[2]
        kind, apex, height, width0 = None, None, w0, None
        if 0 < w1 < CONVERGE * w0:
            if abs(su) <= FLAT * a and sd >= TRI_STEEP * a:
                kind = "tri_asc"
            elif su <= -TRI_STEEP * a and abs(sd) <= FLAT * a:
                kind = "tri_desc"
            elif su <= -SYM_SLOPE * a and sd >= SYM_SLOPE * a:
                kind = "tri_sym"
            if kind is not None:
                apex = x0 + w0 / (sd - su)
                if apex <= t:                       # the lines already met: nothing left to break out of
                    return None
                # a line extended back past its first touch can make w0 wider than anything price did:
                # the measured move never exceeds the pattern's own range
                height = min(w0, max(p.price for p in hs) - min(p.price for p in ls))
        if kind is None and abs(su) <= FLAT * a and abs(sd) <= FLAT * a \
                and w0 > 0 and w1 > 0 and CONVERGE <= w1 / w0 <= 1 / CONVERGE:      # flat, parallel sides
            env_up, env_dn = self._envelope(up, dn, x0, x1)
            e0 = _at(env_up, x0) - _at(env_dn, x0)
            width = (e0 + _at(env_up, x1) - _at(env_dn, x1)) / 2
            reach = RECT_TOUCH * width
            if RECT_WIDTH[0] * a <= width <= RECT_WIDTH[1] * a \
                    and all(_at(env_up, p.pos) - p.price <= reach for p in hs) \
                    and all(p.price - _at(env_dn, p.pos) <= reach for p in ls):
                kind, up, dn, height, width0 = "rect", env_up, env_dn, width, e0
        if kind is None:
            return None
        direction = {"tri_asc": 1, "tri_desc": -1}.get(kind, 0)
        return _Track(kind, frozenset(_key(p) for p in pivots), [(p.pos, p.price) for p in pivots],
                      direction, up, dn, height, apex=apex, width0=width0)

    def _pole(self, p: Pivot, a: float) -> _Flag | None:
        lo = max(0, p.pos - FLAG_POLE_BARS)
        if lo >= p.pos:
            return None
        if p.kind == "H":
            leg = self.low[lo:p.pos]
            base = min(leg)
            base_pos = lo + leg.index(base)
            if max(self.high[base_pos:p.pos]) > p.price:
                return None
            kind, sign, impulse = "flag_bull", 1, p.price - base
        else:
            leg = self.high[lo:p.pos]
            base = max(leg)
            base_pos = lo + leg.index(base)
            if min(self.low[base_pos:p.pos]) < p.price:
                return None
            kind, sign, impulse = "flag_bear", -1, base - p.price
        if impulse < FLAG_IMPULSE * a:
            return None
        return _Flag(kind, frozenset([_key(p)]), sign, p.pos, p.price, base_pos, base, impulse)


# ----------------------------------------------------------------------------------------- output

def _figure(f, upto: int) -> Figure:
    if isinstance(f, _Flag):
        end = f.end if f.state == "confirmed" else upto
        edge, other = (f.top, f.bottom) if f.sign > 0 else (f.bottom, f.top)
        return Figure(kind=f.kind, direction=f.sign, state=f.state,
                      points=[(f.base_pos, f.base), (f.pole, f.extreme), (f.last, _at(other, f.last))],
                      neckline=_segment(f.top, f.pole, end), line2=_segment(f.bottom, f.pole, end),
                      target=_at(edge, end) + f.sign * f.impulse,
                      confirmed_pos=f.end if f.state == "confirmed" else None, name_ro=FIGURE_NAMES_RO[f.kind])
    if f.state == "confirmed":
        end, d = f.end, f.broke
    elif f.state == "failed":
        end, d = f.end, f.direction
    else:
        end, d = upto, f.direction
    line = f.dn if (d < 0 and f.dn is not None) or f.up is None else f.up
    target = _at(line, end) + d * f.height if f.state != "failed" and d != 0 else None
    if f.group == "consolidation":
        neckline, line2 = _segment(f.up, f.first, end), _segment(f.dn, f.first, end)
    else:
        neckline, line2 = _segment(line, f.first, end), None
    return Figure(kind=f.kind, direction=d, state=f.state, points=list(f.points), neckline=neckline,
                  line2=line2, target=target, confirmed_pos=f.end if f.state == "confirmed" else None,
                  name_ro=FIGURE_NAMES_RO[f.kind])


def detect_figures(df: pd.DataFrame, atr: pd.Series, pivots: list[Pivot], upto: int | None = None,
                   lookback: int = LOOKBACK) -> list[Figure]:
    """Figures visible at bar `upto` (default last), from pivots known by upto, within `lookback` bars.

    The scanner always runs with LOOKBACK, exactly as for `figure_signals`, so every confirmed figure shown has
    its signal; `lookback` only filters what is shown: the figures whose first point is at most `lookback` bars
    before `upto` and that are forming (a flag only while it currently qualifies), confirmed or failed. Ordered
    by the bar on which each figure was completed.
    """
    n = len(df)
    upto = n - 1 if upto is None else min(int(upto), n - 1)
    if upto < 0:
        return []
    scanner = _Scanner(df, atr, pivots).run(upto)
    oldest = upto - lookback
    out = []
    for f in scanner.tracks:
        if f.first < oldest:
            continue
        if f.state == "forming":
            visible = f.valid if isinstance(f, _Flag) else True
        else:
            visible = f.state in ("confirmed", "failed")
        if visible:
            out.append(_figure(f, upto))
    return out


def _last_bar(f: Figure) -> int:
    """The latest bar a figure refers to (its "now" while forming)."""
    bars = [p for p, _ in f.points]
    bars += [line[2] for line in (f.neckline, f.line2) if line is not None]
    if f.confirmed_pos is not None:
        bars.append(f.confirmed_pos)
    return max(bars)


def display_figures(figs: list[Figure], n: int = 3, now: int | None = None) -> list[Figure]:
    """The figures worth drawing, for the payload: at most `n`, most recent first, no overlapping duplicates.

    `now` is the payload's last bar (default: the latest bar the figures refer to, which is only exact when
    something is forming). A figure's span runs from its first point to its confirmation bar, or to its last
    point when it is not confirmed. A figure confirmed on the last 2 bars (now - 1 or now) is *active*: the
    advice cites it.
    1. A failed figure is dropped when its span overlaps the span of a figure that did not fail.
    2. The others are grouped by overlapping span or shared points (transitively).
    3. Each group keeps its best figure: active, then forming, then older confirmed, then failed; ties go to
       the most recent (latest span end), then the largest (longest span, tallest price range, most points).
       An active figure only gives way to an active figure of its own direction: a group whose best figure is
       active also keeps the best active figure of the other direction.
    4. The `n` best kept figures (same order) are returned, most recent first (latest span end, then start).
    Pure: the figures are not changed and the signals are not affected.
    """
    if n <= 0 or not figs:
        return []
    if now is None:
        now = max(_last_bar(f) for f in figs)
    spans = []
    for f in figs:
        pos = [p for p, _ in f.points] or [now]
        end = f.confirmed_pos if f.state == "confirmed" and f.confirmed_pos is not None else max(pos)
        spans.append((min(pos), end))
    m = len(figs)

    def overlap(i: int, j: int) -> bool:
        return spans[i][0] <= spans[j][1] and spans[j][0] <= spans[i][1]

    alive = [f.state != "failed" for f in figs]
    keep = [i for i in range(m) if alive[i] or not any(alive[j] and overlap(i, j) for j in range(m))]
    parent = {i: i for i in keep}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    points = {i: set(figs[i].points) for i in keep}
    for x, i in enumerate(keep):
        for j in keep[x + 1:]:
            if overlap(i, j) or points[i] & points[j]:
                parent[root(i)] = root(j)
    groups: dict[int, list[int]] = {}
    for i in keep:
        groups.setdefault(root(i), []).append(i)

    def rank(f: Figure) -> int:
        if f.state == "confirmed":
            active = f.confirmed_pos is not None and f.confirmed_pos >= now - (ACTIVE_BARS - 1)
            return 3 if active else 1
        return 2 if f.state == "forming" else 0

    def preference(i: int) -> tuple:
        f, (start, end) = figs[i], spans[i]
        prices = [p for _, p in f.points] or [0.0]
        return rank(f), end, end - start, max(prices) - min(prices), len(f.points), start, i

    chosen = []
    for members in groups.values():
        best = max(members, key=preference)
        chosen.append(best)
        if rank(figs[best]) == 3:
            others = [i for i in members if rank(figs[i]) == 3 and figs[i].direction != figs[best].direction]
            if others:
                chosen.append(max(others, key=preference))
    chosen = sorted(chosen, key=preference, reverse=True)[:n]
    chosen.sort(key=lambda i: (spans[i][1], spans[i][0], i), reverse=True)
    return [figs[i] for i in chosen]


def figure_signals(df: pd.DataFrame, atr: pd.Series, pivots: list[Pivot]) -> pd.DataFrame:
    """bool columns fig_<kind>_up / fig_<kind>_down for the confirmation bar of each figure. Fixed column set (always present):
    fig_double_bottom_up, fig_double_top_down, fig_tri_asc_up, fig_tri_asc_down, fig_tri_desc_up, fig_tri_desc_down,
    fig_tri_sym_up, fig_tri_sym_down, fig_rect_up, fig_rect_down, fig_flag_bull_up, fig_flag_bear_down, fig_hs_top_down, fig_hs_bottom_up.
    Computed incrementally: at each bar t only pivots known by t; a figure confirms at the FIRST close beyond its
    neckline/boundary after the figure is complete (all its pivots known). Each figure confirms at most once."""
    scanner = _Scanner(df, atr, pivots)
    if len(df):
        scanner.run(len(df) - 1)
    return pd.DataFrame(scanner.signals, index=df.index, columns=list(SIGNAL_COLUMNS))
