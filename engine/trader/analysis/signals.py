"""Signal registry: the analysis library turned into named, directional signals, evaluated bar by bar.

``build_frame`` runs every analysis module once on an instrument's daily bars; ``evaluate`` turns that frame into
one bool column per registry signal; ``REGISTRY`` is the single list that validation, the consultant and the web
app share. A signal is True on the bar where it becomes *known*, from rows <= that bar only, so running on data cut
at bar t reproduces the value at t (no lookahead).

Each signal has its own Romanian label (``label_ro``). A figure signal is labelled ``FIGURE_NAMES_RO[kind] +
" confirmat"``, followed by " în sus" / " în jos" when the kind has both an _up and a _down column (tri_asc,
tri_desc, tri_sym, rect); a one-way figure keeps " confirmat".

Warm-up
-------
Every Signal names the compute_all columns its rule depends on (``inputs``) and, in ``min_warmup``, the bars its
other dependencies need. ``evaluate`` forces the signal to False before
``effective_warmup = max(indicators.warmup_of(inputs), min_warmup)``:

* a rule that looks back adds that lookback to its inputs' warm-up (a cross also reads bar t-1: +1);
* candles: the EMA10 trend context of candles.py (24 bars), read up to ``bars`` bars back;
* structure: trend_state is 0 for its first 200 bars and a break is classified with trend[t-1] (201); a retested
  order block may come from a break up to 120 bars older (320); fair value gaps only need the ATR;
* figures: the ATR warm-up plus the 120-bar figure lifetime, so every live figure was judged with a warm ATR;
* divergences: the oscillator warm-up plus k + max_gap, so the first pivot of a pair lies past it too;
* levels: the ATR of the bar before (zones), of the 5 bars before (a Fibonacci bounce reads them) or a full year
  of history (52 weeks).

The pivot-based warm-ups assume the default pivot window ``k = config.PIVOT_K_DAILY``. A signal that reads
volume counts its warm-up from where volume really starts (see Data quality).

Level events
------------
* Zones (``sup_lo sup_hi res_lo res_hi``), rebuilt incrementally for every bar t from what was known at t-1:
  the pivots known by t-1 and at most 250 bars old, the close and the ATR of bar t-1. Support zones are made of
  pivot LOWS, resistance zones of pivot HIGHS. The support zones are grouped going down from close[t-1]. The
  first one starts at the highest pivot low below that close and takes in the pivot lows above the close that
  chain to it, so a zone that holds the close counts its touches on both sides. A zone takes in the next pivot
  while it is within 0.5 ATR of the one before and the zone stays within 1 ATR. A zone needs two pivots (two
  touches): a lone pivot is skipped, and the support is the nearest zone with at least two. The resistance is the
  mirror: pivot highs, going up from the close. A zone is widened around its middle to at least 0.25 ATR (the
  parameters of levels.sr_zones, which draws the zones on the chart).
* Fibonacci (``fib_dir fib_382 fib_500 fib_618``): ``levels.zigzag`` runs once; bar t uses the leg between the
  last two points confirmed by t (bisect on known_pos) through ``levels.fib_from_points``. A leg whose first point
  was confirmed during the ATR warm-up (bar < 62) is not used. fib_bounce fires on the bar that turns up from a
  38.2 / 50 / 61.8 level of an up leg, a level that held: its low comes within 0.25 ATR of the level, it closes
  above the level and in the upper half of its range (a bar with no range, high == low, does not turn), one of
  the 5 closes before it was above the level too (max(close[t-5 .. t-1]) > level), and none of the 5 bars
  before did the same. The bar that falls onto the level and closes in the lower half of its range does not
  fire; the bar that bounces off the level does; a price that hovers on the level fires once; a price that
  comes back over the level after 5 closes at or under it reclaims the level and does not fire. fib_reject is
  the mirror in a down leg: the high, a close below the level and in the lower half of its range, and
  min(close[t-5 .. t-1]) < level. Neither reads the open, so both work on forex bars.
* 52 weeks (``h52 l52``): highest high / lowest low of the 365 calendar days before the bar (the bar excluded),
  as ``levels.prior_levels`` computes them, and only once the frame holds a full year before the bar.
  high52_break / low52_break fire on the first close beyond that range, like the 20-day Donchian breakout, not on
  every close of a run of records.

Data quality
------------
``evaluate`` also turns signals off on the bars whose data cannot carry them, judged from rows <= t only:

* body: a bar has no body when its close lies within 5% of its range from its open: open == close or a fraction
  of a pip from it (Yahoo's daily forex bars), or a settlement-only futures bar. On a session market a bar that
  opens exactly at the previous close has no body either: the source copied the close into the open (Yahoo's
  ^FTSE in 2021-2025), so the body is the close-to-close move. A market that trades around the clock (crypto,
  forex: ``evaluate(frame, continuous=True)``) does open where it closed, so there only the first test counts.
  Where half of the last 20 bars have no body, every signal read from the candle's body is False: the candle
  patterns, the candles at a level and the rules that read the open (support_bounce, resistance_reject,
  vol_surge_up / vol_surge_dn);
* range: a bar is flat when high == low (a settlement-only futures bar: one price, not a traded range).
  fvg_up / fvg_dn are False where one of the gap's three bars is flat, and where half of the last 20 bars are
  flat: such bars leave a gap after almost every move;
* volume: a signal that reads volume (the volume family, the OBV divergences) is False where 3 or more of the
  last 21 bars traded thin: no volume, or under 5% of the median volume of the 60 bars before (Yahoo's continuous
  futures carry the expiring contract's volume for weeks before a roll). Isolated holidays without volume pass.
  It counts its warm-up from where volume really starts: the first bar that did not trade thin in the first full
  21-bar window with at most 2 thin bars, and it never fires before the last bar of that window. A stray print
  long before (^FCHI reports volume on alternate days in its first weeks) does not start the warm-up, and a frame
  without volume (forex, some indices) gives all False. An OBV divergence also reads the volume between its two
  pivots, up to 65 bars back, where that window does not reach: ``build_frame`` drops one whose first pivot
  traded thin (a swing the expiring contract printed) or where more than 2 bars from its first pivot to its
  second (both included) traded thin, so the change of OBV between them comes from traded volume.
"""
from __future__ import annotations

import bisect
import heapq
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from trader import config
from trader.analysis import candles, divergences, figures, levels, structure
from trader.analysis import indicators as ind
from trader.analysis.pivots import Pivot, known_pivots

__all__ = ["FAMILIES", "FAMILY_RO", "Signal", "REGISTRY", "BY_ID", "build_frame", "evaluate", "effective_warmup",
           "registry_json"]

FAMILIES = ("trend", "momentum", "volatility", "volume", "candles", "levels", "structure", "figures", "divergences")
FAMILY_RO = {"trend": "Trend", "momentum": "Momentum", "volatility": "Volatilitate", "volume": "Volum",
             "candles": "Lumânări", "levels": "Niveluri", "structure": "Structură", "figures": "Figuri",
             "divergences": "Divergențe"}

# Parameters of the analysis calls; the warm-ups below are derived from them.
PIVOT_K = config.PIVOT_K_DAILY      # swing pivot half-window
TREND_WARMUP = 200                  # trend_state(..., warmup=200): 0 for the first 200 bars
OB_MAX_AGE = 120                    # ob_retest(..., max_age=120)
DIV_MIN_GAP, DIV_MAX_GAP = 5, 60    # divergences(...): bars between the two pivots of a pair
ZONE_LOOKBACK = 250                 # zones: pivots at most 250 bars old
ZONE_TOL_ATR = 0.5                  # pivots within 0.5 ATR of each other merge into one zone
ZONE_MIN_ATR = 0.25                 # a zone is at least 0.25 ATR wide ...
ZONE_MAX_ATR = 1.0                  # ... and at most 1 ATR
ZONE_MIN_TOUCHES = 2                # a zone holds at least 2 pivots: a lone pivot is not a level
YEAR = "365D"                       # the 52-week window, in calendar days
YEAR_BARS = 252                     # about one year of a 5-day market: the 52-week signals' minimum warm-up
SQUEEZE_RECENT, SQUEEZE_LOOKBACK = 5, 120
SURGE_RVOL, SURGE_BODY_ATR = 2.0, 0.5
FIB_TOUCH_ATR = 0.25
FIB_QUIET = 5                       # a Fibonacci turn reads the 5 bars before it: the level held on one of their
                                    # closes, and none of them turned
CANDLE_NEAR_ATR = 0.5
# data quality (module docstring)
FLAT_BODY = 0.05                    # a bar has no body when |close - open| <= 5% of its range (high - low)
FLAT_WINDOW = 20                    # the body and range gates look at the last 20 bars, the bar itself included,
FLAT_SHARE = 0.5                    # and turn their signals off where half of them have no body (no range)
FVG_BARS = 3                        # a fair value gap is read from bars t-2 .. t: off when one of them is flat
THIN_VOLUME = 0.05                  # a bar trades thin without volume or under 5% of the usual volume:
THIN_LOOKBACK, THIN_HISTORY = 60, 20    # the median of the 60 bars before it, once 20 of them are known
THIN_WINDOW, THIN_MAX = 21, 2       # a volume signal allows at most 2 thin bars among the last 21; an OBV
                                    # divergence as many from its first pivot to its second, none on the first

_ATR_WARMUP = ind.WARMUP["atr14"]
_PIVOT_KNOWN = 2 * PIVOT_K + 1      # the first pivot is known at bar 2k at the earliest


@dataclass(frozen=True)
class Signal:
    id: str
    family: str
    direction: int                  # +1 bullish, -1 bearish
    label_ro: str
    inputs: tuple[str, ...] = ()    # compute_all (and OHLCV) columns the signal depends on
    min_warmup: int = 0             # bars needed by everything else (pivots, trend state, lookbacks)


# ------------------------------------------------------------------------------------- rule helpers

def _lag(x, k: int = 1):
    """`x` delayed by k bars (NaN before the start); a constant stays itself."""
    if not isinstance(x, np.ndarray):
        return x
    out = np.full(len(x), np.nan)
    if k < len(x):
        out[k:] = x[:len(x) - k]
    return out


def _cross_up(a: np.ndarray, b) -> np.ndarray:
    """a > b on this bar and a <= b on the bar before (False wherever a value is missing)."""
    return (a > b) & (_lag(a) <= _lag(b))


def _cross_down(a: np.ndarray, b) -> np.ndarray:
    return (a < b) & (_lag(a) >= _lag(b))


class _Ctx:
    """What the rules read: the frame's columns as numpy arrays, and `read`, the names of the columns read so
    far (the tests check them against Signal.inputs). `memo` keeps values that several rules share."""

    def __init__(self, frame: pd.DataFrame) -> None:
        self.n = len(frame)
        self.read: set[str] = set()
        self.memo: dict[str, np.ndarray] = {}
        self._pos = {name: i for i, name in enumerate(frame.columns)}
        # one conversion of the whole frame (bool columns become 0 / 1): a row per column
        self._data = np.ascontiguousarray(frame.to_numpy(dtype=float, na_value=np.nan).T)

    def col(self, name: str) -> np.ndarray:
        """A column as floats."""
        self.read.add(name)
        return self._data[self._pos[name]]

    def flag(self, name: str) -> np.ndarray:
        """A bool column."""
        self.read.add(name)
        return self._data[self._pos[name]] != 0

    def _operand(self, x):
        return self.col(x) if isinstance(x, str) else float(x)

    def xup(self, a: str, b) -> np.ndarray:
        """Column `a` crosses above `b` (a column name or a constant)."""
        return _cross_up(self.col(a), self._operand(b))

    def xdn(self, a: str, b) -> np.ndarray:
        """Column `a` crosses below `b`."""
        return _cross_down(self.col(a), self._operand(b))

    def flip(self, name: str, before: float, after: float) -> np.ndarray:
        """The column changes from `before` on the bar before to `after` on this bar."""
        d = self.col(name)
        return (_lag(d) == before) & (d == after)


# ---------------------------------------------------------------------------------------- registry

_Rule = Callable[[_Ctx], np.ndarray]
REGISTRY: list[Signal] = []
_RULES: dict[str, _Rule] = {}


def _add(family: str, sid: str, direction: int, label_ro: str, rule: _Rule, inputs: Sequence[str] = (),
         extra: int = 0, after: int = 0) -> None:
    """Register a signal. `extra`: bars the rule needs beyond the warm-up of its inputs (its lookback or its own
    smoothing); `after`: bars needed by its other dependencies."""
    inputs = tuple(inputs)
    min_warmup = max(ind.warmup_of(list(inputs)) + extra, after) if extra else after
    REGISTRY.append(Signal(sid, family, direction, label_ro, inputs, min_warmup))
    _RULES[sid] = rule


def _add_xup(family: str, sid: str, direction: int, label_ro: str, a: str, b) -> None:
    """A signal that is xup(a, b)."""
    _add(family, sid, direction, label_ro, lambda c: c.xup(a, b), [x for x in (a, b) if isinstance(x, str)],
         extra=1)


def _add_xdn(family: str, sid: str, direction: int, label_ro: str, a: str, b) -> None:
    """A signal that is xdn(a, b)."""
    _add(family, sid, direction, label_ro, lambda c: c.xdn(a, b), [x for x in (a, b) if isinstance(x, str)],
         extra=1)


def _column(name: str) -> _Rule:
    """A rule that is a bool column of the frame (an analysis module computed it)."""
    return lambda c: c.flag(name)


# --- trend

def _adx(c: _Ctx, sign: int) -> np.ndarray:
    pdi, ndi = c.col("pdi"), c.col("ndi")
    return c.xup("adx", 25) & ((pdi > ndi) if sign > 0 else (ndi > pdi))


_T = "trend"
_add_xup(_T, "ema20_50_up", +1, "EMA 20 trece peste EMA 50", "ema20", "ema50")
_add_xdn(_T, "ema20_50_dn", -1, "EMA 20 trece sub EMA 50", "ema20", "ema50")
_add_xup(_T, "ema200_up", +1, "Prețul trece peste media de 200 de zile", "close", "ema200")
_add_xdn(_T, "ema200_dn", -1, "Prețul trece sub media de 200 de zile", "close", "ema200")
_add_xup(_T, "golden_cross", +1, "Golden cross (SMA 50 peste SMA 200)", "sma50", "sma200")
_add_xdn(_T, "death_cross", -1, "Death cross (SMA 50 sub SMA 200)", "sma50", "sma200")
_add_xup(_T, "macd_up", +1, "MACD trece peste linia de semnal", "macd", "macd_signal")
_add_xdn(_T, "macd_dn", -1, "MACD trece sub linia de semnal", "macd", "macd_signal")
_add_xup(_T, "macd_zero_up", +1, "MACD trece peste zero", "macd", 0)
_add_xdn(_T, "macd_zero_dn", -1, "MACD trece sub zero", "macd", 0)
_add(_T, "adx_up", +1, "Începe un trend puternic în sus (ADX > 25)", lambda c: _adx(c, +1),
     ("adx", "pdi", "ndi"), extra=1)
_add(_T, "adx_dn", -1, "Începe un trend puternic în jos (ADX > 25)", lambda c: _adx(c, -1),
     ("adx", "pdi", "ndi"), extra=1)
_add(_T, "psar_up", +1, "Parabolic SAR se întoarce în sus", lambda c: c.flip("psar_dir", -1, 1), ("psar_dir",),
     extra=1)
_add(_T, "psar_dn", -1, "Parabolic SAR se întoarce în jos", lambda c: c.flip("psar_dir", 1, -1), ("psar_dir",),
     extra=1)
_add(_T, "supertrend_up", +1, "SuperTrend devine pozitiv", lambda c: c.flip("st_dir", -1, 1), ("st_dir",), extra=1)
_add(_T, "supertrend_dn", -1, "SuperTrend devine negativ", lambda c: c.flip("st_dir", 1, -1), ("st_dir",), extra=1)
_add_xup(_T, "ichimoku_up", +1, "Prețul iese peste norul Ichimoku", "close", "ich_top")
_add_xdn(_T, "ichimoku_dn", -1, "Prețul coboară sub norul Ichimoku", "close", "ich_bot")
_add_xup(_T, "tk_up", +1, "Tenkan trece peste Kijun (Ichimoku)", "ich_tenkan", "ich_kijun")
_add_xdn(_T, "tk_dn", -1, "Tenkan trece sub Kijun (Ichimoku)", "ich_tenkan", "ich_kijun")
_add_xup(_T, "aroon_up", +1, "Aroon: noile maxime domină", "aroon_up", "aroon_down")
_add_xup(_T, "aroon_dn", -1, "Aroon: noile minime domină", "aroon_down", "aroon_up")
_add_xup(_T, "vortex_up", +1, "Vortex se întoarce pozitiv", "vi_plus", "vi_minus")
_add_xup(_T, "vortex_dn", -1, "Vortex se întoarce negativ", "vi_minus", "vi_plus")


# --- momentum

def _turn_in_zone(c: _Ctx, k: str, d: str, sign: int) -> np.ndarray:
    """%K crosses %D upwards below 20 (sign +1) or downwards above 80 (sign -1)."""
    if sign > 0:
        return c.xup(k, d) & (c.col(k) < 20)
    return c.xdn(k, d) & (c.col(k) > 80)


_M = "momentum"
_add_xup(_M, "rsi_os_exit", +1, "RSI iese din zona de supravânzare (30)", "rsi14", 30)
_add_xdn(_M, "rsi_ob_exit", -1, "RSI iese din zona de supracumpărare (70)", "rsi14", 70)
_add_xup(_M, "rsi_50_up", +1, "RSI trece peste 50", "rsi14", 50)
_add_xdn(_M, "rsi_50_dn", -1, "RSI trece sub 50", "rsi14", 50)
_add(_M, "stoch_up", +1, "Stochastic se întoarce în sus din supravânzare",
     lambda c: _turn_in_zone(c, "stoch_k", "stoch_d", +1), ("stoch_k", "stoch_d"), extra=1)
_add(_M, "stoch_dn", -1, "Stochastic se întoarce în jos din supracumpărare",
     lambda c: _turn_in_zone(c, "stoch_k", "stoch_d", -1), ("stoch_k", "stoch_d"), extra=1)
_add(_M, "stochrsi_up", +1, "Stoch RSI se întoarce în sus",
     lambda c: _turn_in_zone(c, "stochrsi_k", "stochrsi_d", +1), ("stochrsi_k", "stochrsi_d"), extra=1)
_add(_M, "stochrsi_dn", -1, "Stoch RSI se întoarce în jos",
     lambda c: _turn_in_zone(c, "stochrsi_k", "stochrsi_d", -1), ("stochrsi_k", "stochrsi_d"), extra=1)
_add_xup(_M, "willr_up", +1, "Williams %R iese din supravânzare", "willr14", -80)
_add_xdn(_M, "willr_dn", -1, "Williams %R iese din supracumpărare", "willr14", -20)
_add_xup(_M, "cci_up", +1, "CCI revine peste −100", "cci20", -100)
_add_xdn(_M, "cci_dn", -1, "CCI coboară sub +100", "cci20", 100)
_add_xup(_M, "roc_up", +1, "ROC trece pe pozitiv", "roc10", 0)
_add_xdn(_M, "roc_dn", -1, "ROC trece pe negativ", "roc10", 0)
_add_xup(_M, "ao_up", +1, "Awesome Oscillator trece peste zero", "ao", 0)
_add_xdn(_M, "ao_dn", -1, "Awesome Oscillator trece sub zero", "ao", 0)
_add_xup(_M, "trix_up", +1, "TRIX trece peste semnal", "trix15", "trix_signal")
_add_xdn(_M, "trix_dn", -1, "TRIX trece sub semnal", "trix15", "trix_signal")
_add_xup(_M, "kst_up", +1, "KST trece peste semnal", "kst", "kst_signal")
_add_xdn(_M, "kst_dn", -1, "KST trece sub semnal", "kst", "kst_signal")
_add_xup(_M, "uo_up", +1, "Ultimate Oscillator iese din supravânzare", "uo", 30)
_add_xdn(_M, "uo_dn", -1, "Ultimate Oscillator iese din supracumpărare", "uo", 70)


# --- volatility

def _squeeze(c: _Ctx, sign: int) -> np.ndarray:
    """The band width touched its 120-bar minimum within the last 5 bars, and the close leaves the bands."""
    width = c.col("bb_width")
    squeezed = c.memo.get("squeezed")
    if squeezed is None:
        w = pd.Series(width)
        squeezed = (w.rolling(SQUEEZE_RECENT).min() <= w.rolling(SQUEEZE_LOOKBACK).min()).to_numpy()
        c.memo["squeezed"] = squeezed
    return squeezed & (c.xup("close", "bb_up") if sign > 0 else c.xdn("close", "bb_lo"))


def _donchian(c: _Ctx, sign: int) -> np.ndarray:
    """The close breaks the 20-bar channel of the bars before, and the close before did not break its own."""
    close = c.col("close")
    if sign > 0:
        upper = c.col("dc_up")
        return (close > _lag(upper)) & (_lag(close) <= _lag(upper, 2))
    lower = c.col("dc_lo")
    return (close < _lag(lower)) & (_lag(close) >= _lag(lower, 2))


_V = "volatility"
_add_xup(_V, "bb_lo_reentry", +1, "Prețul revine în benzile Bollinger de jos", "close", "bb_lo")
_add_xdn(_V, "bb_up_reentry", -1, "Prețul revine în benzile Bollinger de sus", "close", "bb_up")
_add(_V, "squeeze_up", +1, "Ieșire în sus după comprimarea volatilității", lambda c: _squeeze(c, +1),
     ("close", "bb_up", "bb_width"), extra=SQUEEZE_LOOKBACK - 1)
_add(_V, "squeeze_dn", -1, "Ieșire în jos după comprimarea volatilității", lambda c: _squeeze(c, -1),
     ("close", "bb_lo", "bb_width"), extra=SQUEEZE_LOOKBACK - 1)
_add_xup(_V, "keltner_up", +1, "Ieșire peste canalul Keltner", "close", "kc_up")
_add_xdn(_V, "keltner_dn", -1, "Ieșire sub canalul Keltner", "close", "kc_lo")
_add(_V, "donchian_up", +1, "Nou maxim de 20 de zile (breakout Donchian)", lambda c: _donchian(c, +1),
     ("close", "dc_up"), extra=2)
_add(_V, "donchian_dn", -1, "Nou minim de 20 de zile (breakdown Donchian)", lambda c: _donchian(c, -1),
     ("close", "dc_lo"), extra=2)


# --- volume

_OBV_EMA = 20
_OBV_EMA_WARMUP = ind.WARMUP[f"ema{_OBV_EMA}"]         # an EMA of span 20 needs 46 bars


def _obv(c: _Ctx, sign: int) -> np.ndarray:
    obv = c.col("obv")
    avg = c.memo.get("obv_ema")
    if avg is None:
        avg = c.memo["obv_ema"] = ind.ema(pd.Series(obv), _OBV_EMA).to_numpy()
    return _cross_up(obv, avg) if sign > 0 else _cross_down(obv, avg)


def _surge(c: _Ctx, sign: int) -> np.ndarray:
    """Relative volume >= 2 on a candle whose body is at least half an ATR, in the signal's direction."""
    o, close, atr = c.col("open"), c.col("close"), c.col("atr14")
    busy = c.col("rvol20") >= SURGE_RVOL
    if sign > 0:
        return busy & (close > o) & (close - o >= SURGE_BODY_ATR * atr)
    return busy & (close < o) & (o - close >= SURGE_BODY_ATR * atr)


_VOL = "volume"
_add(_VOL, "obv_up", +1, "OBV: volumul începe să susțină creșterea", lambda c: _obv(c, +1), ("obv",),
     extra=_OBV_EMA_WARMUP + 1)
_add(_VOL, "obv_dn", -1, "OBV: volumul începe să susțină scăderea", lambda c: _obv(c, -1), ("obv",),
     extra=_OBV_EMA_WARMUP + 1)
_add_xup(_VOL, "cmf_up", +1, "Chaikin Money Flow devine pozitiv", "cmf20", 0)
_add_xdn(_VOL, "cmf_dn", -1, "Chaikin Money Flow devine negativ", "cmf20", 0)
_add_xup(_VOL, "mfi_up", +1, "MFI iese din supravânzare", "mfi14", 20)
_add_xdn(_VOL, "mfi_dn", -1, "MFI iese din supracumpărare", "mfi14", 80)
_add(_VOL, "vol_surge_up", +1, "Volum de peste 2× media pe o lumânare mare verde", lambda c: _surge(c, +1),
     ("open", "close", "rvol20", "atr14"))
_add(_VOL, "vol_surge_dn", -1, "Volum de peste 2× media pe o lumânare mare roșie", lambda c: _surge(c, -1),
     ("open", "close", "rvol20", "atr14"))


# --- candles

_CANDLE_CONTEXT = ind.WARMUP[f"ema{candles.EMA_SPAN}"]   # candles.py judges the trend with its own EMA10
_DIRECTIONAL = [m for m in candles.PATTERNS.values() if m.direction != 0]
_BULL_CANDLES = tuple(f"cdl_{m.id}" for m in _DIRECTIONAL if m.direction > 0)
_BEAR_CANDLES = tuple(f"cdl_{m.id}" for m in _DIRECTIONAL if m.direction < 0)
_ANY_CANDLE_WARMUP = max(_CANDLE_CONTEXT + m.bars for m in _DIRECTIONAL)


def _candle_at_level(c: _Ctx, sign: int) -> np.ndarray:
    """Any candle pattern of the signal's direction at the zone in force. Bullish: the low lies within half an ATR
    of the support zone, on either side (support low - 0.5 ATR <= low <= support high + 0.5 ATR). Bearish, the
    mirror: resistance low - 0.5 ATR <= high <= resistance high + 0.5 ATR. A candle far beyond the zone is not
    at it."""
    near = CANDLE_NEAR_ATR * c.col("atr14")
    if sign > 0:
        low = c.col("low")
        names, at_level = _BULL_CANDLES, (low <= c.col("sup_hi") + near) & (low >= c.col("sup_lo") - near)
    else:
        high = c.col("high")
        names, at_level = _BEAR_CANDLES, (high >= c.col("res_lo") - near) & (high <= c.col("res_hi") + near)
    found = np.zeros(c.n, dtype=bool)
    for name in names:
        found |= c.flag(name)
    return found & at_level


for _m in _DIRECTIONAL:
    _add("candles", f"cdl_{_m.id}", _m.direction, _m.name_ro, _column(f"cdl_{_m.id}"),
         after=_CANDLE_CONTEXT + _m.bars)
del _m
# the zone in force at t is built with the ATR of the bar before (extra=1)
_add("candles", "cdl_bull_at_support", +1, "Formațiune de cumpărare pe suport", lambda c: _candle_at_level(c, +1),
     ("atr14",), extra=1, after=_ANY_CANDLE_WARMUP)
_add("candles", "cdl_bear_at_resistance", -1, "Formațiune de vânzare la rezistență",
     lambda c: _candle_at_level(c, -1), ("atr14",), extra=1, after=_ANY_CANDLE_WARMUP)


# --- levels

def _support_bounce(c: _Ctx) -> np.ndarray:
    """The low reaches the top of the support zone and a green candle closes above it."""
    top, close = c.col("sup_hi"), c.col("close")
    return (c.col("low") <= top) & (close > top) & (close > c.col("open"))


def _resistance_reject(c: _Ctx) -> np.ndarray:
    """The high reaches the bottom of the resistance zone and a red candle closes below it."""
    bottom, close = c.col("res_lo"), c.col("close")
    return (c.col("high") >= bottom) & (close < bottom) & (close < c.col("open"))


def _breakout_res(c: _Ctx) -> np.ndarray:
    """The close goes above the resistance zone, the close before was not above it."""
    top, close = c.col("res_hi"), c.col("close")
    return (close > top) & (_lag(close) <= top)


def _breakdown_sup(c: _Ctx) -> np.ndarray:
    """The close goes below the support zone, the close before was not below it."""
    bottom, close = c.col("sup_lo"), c.col("close")
    return (close < bottom) & (_lag(close) >= bottom)


def _fib_turn(c: _Ctx, sign: int) -> np.ndarray:
    """The price turns at a retracement level of the leg in force, a level that held. In an up leg (sign +1), for
    one of the 38.2 / 50 / 61.8 levels: the low comes within 0.25 ATR of the level, the close ends above it, and
    one of the FIB_QUIET closes before was above it too (max(close[t-5 .. t-1]) > level: a bar back over a level
    after 5 closes at or under it reclaims the level, it does not turn at it). The close lies in the upper half of
    the bar's range, and none of the FIB_QUIET bars before did the same. A bar with no range (high == low) does
    not turn. In a down leg, the mirror: the high, a close below the level, min(close[t-5 .. t-1]) < level, and
    the close in the lower half of the range."""
    lo, h, close = c.col("low"), c.col("high"), c.col("close")
    touch = FIB_TOUCH_ATR * c.col("atr14")
    earlier = np.array([_lag(close, k) for k in range(1, FIB_QUIET + 1)])   # the closes of bars t-1 .. t-5
    extreme = earlier.max(axis=0) if sign > 0 else earlier.min(axis=0)      # their highest (up leg) or lowest
    found = np.zeros(c.n, dtype=bool)
    for name in ("fib_382", "fib_500", "fib_618"):
        level = c.col(name)
        if sign > 0:                                                    # the level held: an earlier close above it
            found |= (lo <= level + touch) & (close > level) & (extreme > level)
        else:
            found |= (h >= level - touch) & (close < level) & (extreme < level)
    half = 0.5 * (h - lo)
    away = (close - lo >= half) if sign > 0 else (h - close >= half)     # the close in the half away from it
    turned = found & away & (h > lo) & (c.col("fib_dir") == sign)
    count = np.concatenate(([0], np.cumsum(turned)))                    # count[i]: turns among bars 0 .. i-1
    bars = np.arange(c.n)
    quiet = count[bars] == count[np.maximum(bars - FIB_QUIET, 0)]       # no turn on bars t-5 .. t-1
    return turned & quiet


_L = "levels"
# zones are built with the ATR of the bar before (extra=1) from pivots known by then; the bounce and the
# rejection read the candle's body (the open: see Data quality)
_add(_L, "support_bounce", +1, "Respingere de pe suport", _support_bounce, ("open", "low", "close", "atr14"),
     extra=1, after=_PIVOT_KNOWN)
_add(_L, "resistance_reject", -1, "Respingere de la rezistență", _resistance_reject,
     ("open", "high", "close", "atr14"), extra=1, after=_PIVOT_KNOWN)
_add(_L, "breakout_res", +1, "Ieșire peste rezistență", _breakout_res, ("atr14",), extra=1, after=_PIVOT_KNOWN)
_add(_L, "breakdown_sup", -1, "Ruptură sub suport", _breakdown_sup, ("atr14",), extra=1, after=_PIVOT_KNOWN)
# a turn also reads the 5 bars before: their closes, and their turns with their ATR (extra=FIB_QUIET)
_add(_L, "fib_bounce", +1, "Revenire de pe un nivel Fibonacci", lambda c: _fib_turn(c, +1), ("atr14",),
     extra=FIB_QUIET)
_add(_L, "fib_reject", -1, "Respingere de la un nivel Fibonacci", lambda c: _fib_turn(c, -1), ("atr14",),
     extra=FIB_QUIET)
# the first close beyond the range of the year before (a cross: the close before was not beyond its own)
_add(_L, "high52_break", +1, "Nou maxim de 52 de săptămâni", lambda c: c.xup("close", "h52"), ("close", "high"),
     after=YEAR_BARS + 1)
_add(_L, "low52_break", -1, "Nou minim de 52 de săptămâni", lambda c: c.xdn("close", "l52"), ("close", "low"),
     after=YEAR_BARS + 1)


# --- structure

def _trend_turn(c: _Ctx, state: int) -> np.ndarray:
    """The trend state becomes `state` (+1 from <= 0, -1 from >= 0)."""
    trend = c.col("trend")
    before = _lag(trend)
    return (trend == state) & ((before <= 0) if state > 0 else (before >= 0))


_BREAK_WARMUP = TREND_WARMUP + 1          # a break is classified with trend[t-1]
_S = "structure"
_add(_S, "bos_up", +1, "Rupere de structură în sus (BOS)", _column("bos_up"), after=_BREAK_WARMUP)
_add(_S, "bos_dn", -1, "Rupere de structură în jos (BOS)", _column("bos_down"), after=_BREAK_WARMUP)
_add(_S, "choch_up", +1, "Schimbare de caracter în sus (CHoCH)", _column("choch_up"), after=_BREAK_WARMUP)
_add(_S, "choch_dn", -1, "Schimbare de caracter în jos (CHoCH)", _column("choch_down"), after=_BREAK_WARMUP)
_add(_S, "fvg_up", +1, "Gol de valoare (FVG) în sus", _column("fvg_up"), ("atr14",), after=2)
_add(_S, "fvg_dn", -1, "Gol de valoare (FVG) în jos", _column("fvg_down"), ("atr14",), after=2)
_add(_S, "ob_bull", +1, "Retestare a unui order block de cumpărare", _column("ob_retest_bull"),
     after=TREND_WARMUP + OB_MAX_AGE)
_add(_S, "ob_bear", -1, "Retestare a unui order block de vânzare", _column("ob_retest_bear"),
     after=TREND_WARMUP + OB_MAX_AGE)
_add(_S, "trend_turn_up", +1, "Trendul devine ascendent", lambda c: _trend_turn(c, 1), after=_BREAK_WARMUP)
_add(_S, "trend_turn_dn", -1, "Trendul devine descendent", lambda c: _trend_turn(c, -1), after=_BREAK_WARMUP)


# --- figures: one signal per confirmation column of figures.py. A kind that confirms both ways (the triangles,
# the rectangle) names the way it broke in the label; a one-way figure keeps "<name> confirmat".

_FIGURE_COLUMNS = [(col, *col[4:].rsplit("_", 1)) for col in figures.SIGNAL_COLUMNS]   # (fig_<kind>_<way>, kind, way)
_TWO_WAY = ({kind for _, kind, way in _FIGURE_COLUMNS if way == "up"}
            & {kind for _, kind, way in _FIGURE_COLUMNS if way == "down"})
_WAY_RO = {"up": " în sus", "down": " în jos"}
for _col, _kind, _way in _FIGURE_COLUMNS:
    _add("figures", _col, 1 if _way == "up" else -1,
         figures.FIGURE_NAMES_RO[_kind] + " confirmat" + (_WAY_RO[_way] if _kind in _TWO_WAY else ""),
         _column(_col), ("atr14",), extra=figures.LOOKBACK)
del _col, _kind, _way


# --- divergences: the columns of divergences.py, each with the oscillator it reads

for _sid, _dir, _label, _osc in (
        ("div_rsi_bull", +1, "Divergență pozitivă RSI", "rsi14"),
        ("div_rsi_bear", -1, "Divergență negativă RSI", "rsi14"),
        ("div_rsi_hbull", +1, "Divergență ascunsă pozitivă RSI", "rsi14"),
        ("div_rsi_hbear", -1, "Divergență ascunsă negativă RSI", "rsi14"),
        ("div_macd_bull", +1, "Divergență pozitivă MACD", "macd_hist"),
        ("div_macd_bear", -1, "Divergență negativă MACD", "macd_hist"),
        ("div_obv_bull", +1, "Divergență pozitivă OBV", "obv"),
        ("div_obv_bear", -1, "Divergență negativă OBV", "obv")):
    _add("divergences", _sid, _dir, _label, _column(_sid), (_osc,), extra=PIVOT_K + DIV_MAX_GAP)
del _sid, _dir, _label, _osc

BY_ID: dict[str, Signal] = {s.id: s for s in REGISTRY}


def effective_warmup(sig: Signal) -> int:
    """The first bar on which `sig` may fire: max(indicators.warmup_of(inputs), min_warmup). For a signal that
    reads volume, evaluate() counts it from where volume really starts (module docstring, Data quality)."""
    return max(ind.warmup_of(list(sig.inputs)), sig.min_warmup)


_WARMUPS = {s.id: effective_warmup(s) for s in REGISTRY}

# Data quality (module docstring): the signals each gate turns off.
_VOLUME_COLUMNS = frozenset({"volume", "obv", "ad", "cmf20", "mfi14", "rvol20", "vol_sma20", "vwmacd",
                             "vwmacd_signal", "traded_value_med20"})
_GATED: dict[str, frozenset[str]] = {
    # read from the candle's body: the candle patterns and every rule that reads the open
    "body": frozenset(s.id for s in REGISTRY if s.family == "candles" or "open" in s.inputs),
    # read from the gaps between the bars' ranges
    "range": frozenset({"fvg_up", "fvg_dn"}),
    # read from volume: the volume family and the OBV divergences
    "volume": frozenset(s.id for s in REGISTRY if s.family == "volume" or _VOLUME_COLUMNS & set(s.inputs)),
}
_GATES_OF = {s.id: tuple(gate for gate, ids in _GATED.items() if s.id in ids) for s in REGISTRY}


def registry_json() -> list[dict]:
    """[{id, family, direction, label_ro}] in REGISTRY order (Task 13 writes it to web/data/kb/registry.json)."""
    return [{"id": s.id, "family": s.family, "direction": s.direction, "label_ro": s.label_ro} for s in REGISTRY]


# ------------------------------------------------------------------------------------- level state

class _KnownPrices:
    """Sorted prices of the pivots of one kind that are known and at most ZONE_LOOKBACK bars old, kept up to date
    as the bars advance."""

    def __init__(self, pivots: list[Pivot], kind: str) -> None:
        self._queue = sorted((p for p in pivots if p.kind == kind), key=lambda p: (p.known_pos, p.pos))
        self._next = 0
        self._ages: list[tuple[int, float]] = []          # heap of (pos, price): the oldest pivot first
        self.prices: list[float] = []

    def advance(self, u: int) -> None:
        """Take in the pivots known by bar u; drop those older than u - ZONE_LOOKBACK."""
        queue = self._queue
        while self._next < len(queue) and queue[self._next].known_pos <= u:
            p = queue[self._next]
            self._next += 1
            bisect.insort(self.prices, p.price)
            heapq.heappush(self._ages, (p.pos, p.price))
        while self._ages and self._ages[0][0] < u - ZONE_LOOKBACK:
            _, price = heapq.heappop(self._ages)
            del self.prices[bisect.bisect_left(self.prices, price)]


def _padded(lo: float, hi: float, min_width: float) -> tuple[float, float]:
    if hi - lo < min_width:
        mid = (lo + hi) / 2
        return mid - min_width / 2, mid + min_width / 2
    return lo, hi


def _support_zone(p: list[float], i: int, tol: float, max_width: float) -> tuple[float, float] | None:
    """(low, high) of the support among the sorted prices `p` (pivot lows), of which p[:i] lie below the close.

    The first zone is the one around the close: it starts at p[i-1], the highest price below the close, and takes
    in the prices above the close that chain to it (each within `tol` of the one before and within `max_width` of
    p[i-1]). Then, going down, a zone takes in the next price while it is within `tol` of the one before and
    within `max_width` of the zone's top; each next zone starts under the previous one. The first zone of at
    least ZONE_MIN_TOUCHES prices is the support."""
    if not i:
        return None
    lo = hi = i - 1
    while hi + 1 < len(p) and p[hi + 1] - p[hi] <= tol and p[hi + 1] - p[i - 1] <= max_width:
        hi += 1                                               # the zone holds the close
    while True:
        top = p[hi]
        while lo and p[lo] - p[lo - 1] <= tol and top - p[lo - 1] <= max_width:
            lo -= 1
        if hi - lo + 1 >= ZONE_MIN_TOUCHES:
            return p[lo], top
        if not lo:
            return None
        lo = hi = lo - 1                                      # too few touches: the next zone down


def _resistance_zone(p: list[float], i: int, tol: float, max_width: float) -> tuple[float, float] | None:
    """The mirror of _support_zone among the sorted pivot highs `p`, of which p[i:] lie above the close: the first
    zone starts at p[i] and takes in the prices below the close that chain to it, then the zones go up."""
    n = len(p)
    if i >= n:
        return None
    lo = hi = i
    while lo and p[lo] - p[lo - 1] <= tol and p[i] - p[lo - 1] <= max_width:
        lo -= 1                                               # the zone holds the close
    while True:
        bottom = p[lo]
        while hi + 1 < n and p[hi + 1] - p[hi] <= tol and p[hi + 1] - bottom <= max_width:
            hi += 1
        if hi - lo + 1 >= ZONE_MIN_TOUCHES:
            return bottom, p[hi]
        if hi + 1 == n:
            return None
        lo = hi = hi + 1                                      # too few touches: the next zone up


def _zones(bars: pd.DataFrame, atr: pd.Series, pivots: list[Pivot]) -> pd.DataFrame:
    """sup_lo sup_hi res_lo res_hi: the nearest support and resistance zones of at least two pivots in force at
    each bar t, built from the pivots known by t-1 and the close and ATR of bar t-1 (NaN when there is none). A
    zone may hold close[t-1]: its pivots on both sides of it count."""
    close = bars["close"].to_numpy(dtype=float).tolist()          # Python floats: fast in the loop below
    atr_values = np.asarray(atr, dtype=float).tolist()
    n = len(close)
    nan = (np.nan, np.nan)
    sup, res = [nan] * n, [nan] * n
    lows, highs = _KnownPrices(pivots, "L"), _KnownPrices(pivots, "H")
    for t in range(1, n):
        u = t - 1
        lows.advance(u)
        highs.advance(u)
        ref, a = close[u], atr_values[u]
        if not (a > 0 and ref == ref):                        # no ATR yet (or no close): no zones
            continue
        tol, min_width, max_width = ZONE_TOL_ATR * a, ZONE_MIN_ATR * a, ZONE_MAX_ATR * a
        zone = _support_zone(lows.prices, bisect.bisect_left(lows.prices, ref), tol, max_width)
        if zone:
            sup[t] = _padded(*zone, min_width)
        zone = _resistance_zone(highs.prices, bisect.bisect_right(highs.prices, ref), tol, max_width)
        if zone:
            res[t] = _padded(*zone, min_width)
    out = np.hstack((np.array(sup, dtype=float).reshape(n, 2), np.array(res, dtype=float).reshape(n, 2)))
    return pd.DataFrame(out, index=bars.index, columns=["sup_lo", "sup_hi", "res_lo", "res_hi"])


def _fibonacci(bars: pd.DataFrame, atr: pd.Series) -> pd.DataFrame:
    """fib_dir fib_382 fib_500 fib_618: the Fibonacci leg known at each bar (NaN when there is none)."""
    points = levels.zigzag(bars, atr)
    table = np.full((len(points) + 1, 4), np.nan)             # row m: the leg of the first m confirmed points
    for m in range(2, len(points) + 1):
        if points[m - 2].known_pos < _ATR_WARMUP:
            continue                                          # the leg started on a cold ATR
        fib = levels.fib_from_points(points[m - 2:m])
        table[m] = (fib.direction, fib.levels["38.2"], fib.levels["50"], fib.levels["61.8"])
    known = np.fromiter((p.known_pos for p in points), dtype=np.int64, count=len(points))
    confirmed = np.searchsorted(known, np.arange(len(bars)), side="right")   # points known by each bar
    return pd.DataFrame(table[confirmed], index=bars.index, columns=["fib_dir", "fib_382", "fib_500", "fib_618"])


def _year_range(bars: pd.DataFrame) -> pd.DataFrame:
    """h52 l52: highest high / lowest low of the 365 days before each bar, NaN until a full year is in the frame."""
    high = bars["high"].astype(float).rolling(YEAR, closed="left").max()
    low = bars["low"].astype(float).rolling(YEAR, closed="left").min()
    if len(bars):
        full_year = bars.index >= bars.index[0] + pd.Timedelta(YEAR)
        high, low = high.where(full_year), low.where(full_year)
    return pd.DataFrame({"h52": high, "l52": low}, index=bars.index)


def _thin(volume: np.ndarray) -> np.ndarray:
    """The bars that traded thin: no volume, or under THIN_VOLUME of the median volume of the THIN_LOOKBACK bars
    before (once THIN_HISTORY of them are known; before that, only no volume). From rows <= the bar."""
    volume = np.nan_to_num(np.asarray(volume, dtype=float), nan=0.0)
    usual = pd.Series(volume).rolling(THIN_LOOKBACK, min_periods=THIN_HISTORY).median().shift(1).to_numpy()
    return (volume <= 0) | (volume < THIN_VOLUME * usual)


def _traded_obv(divs: pd.DataFrame, pivots: list[Pivot], thin: np.ndarray) -> pd.DataFrame:
    """`divs` (divergences.divergences) without the OBV divergences that read thin volume: those whose first pivot
    traded thin (a swing the expiring contract printed) and those where more than THIN_MAX bars from the first
    pivot to the second (both included) traded thin, so the change of OBV between them would not come from traded
    volume. evaluate's volume gate reads the last 21 bars: they hold the second pivot, not the first (up to 65 bars
    back).

    A divergence pairs two consecutive pivots of one kind and sits on the bar where the second becomes known
    (divergences.py). known_pivots never confirms two pivots of a kind on the same bar, so that bar names the pair.
    The bars read are those up to the second pivot: no lookahead."""
    thin_before = np.concatenate(([0], np.cumsum(thin)))          # thin_before[i]: thin bars among 0 .. i-1
    for column, kind in (("div_obv_bull", "L"), ("div_obv_bear", "H")):
        swings = sorted((p for p in pivots if p.kind == kind), key=lambda p: (p.pos, p.known_pos))
        flags = divs[column].to_numpy(copy=True)
        for first, second in zip(swings, swings[1:]):
            if second.known_pos < len(flags) and (
                    thin[first.pos] or thin_before[second.pos + 1] - thin_before[first.pos] > THIN_MAX):
                flags[second.known_pos] = False
        divs[column] = flags
    return divs


# ------------------------------------------------------------------------------------------- frame

def build_frame(df: pd.DataFrame, k: int = PIVOT_K) -> tuple[pd.DataFrame, list[Pivot]]:
    """Run the analysis library once over an OHLCV frame (sorted, unique DatetimeIndex). Returns (frame, pivots).

    The frame holds the OHLCV columns, every compute_all column, the candle columns (``cdl_<id>``), the trend
    state (``trend``), bos_choch, fvg (with atr14) and ob_retest (with the frame's trend) columns, the figure
    confirmations (``fig_*``), the divergences (``div_*``; an OBV divergence needs traded volume between its
    pivots, see Data quality) and the level state described in the module docstring (``sup_lo sup_hi res_lo
    res_hi``, ``fib_dir fib_382 fib_500 fib_618``, ``h52 l52``). `pivots` are the swing pivots (window k)
    everything was built from.
    """
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError("build_frame needs an OHLCV frame with a DatetimeIndex (one row per bar)")
    bars = df[["open", "high", "low", "close", "volume"]]
    frame = ind.compute_all(bars)
    pivots = known_pivots(bars, k)
    frame["trend"] = structure.trend_state(frame, pivots, warmup=TREND_WARMUP)
    trend, atr = frame["trend"], frame["atr14"]
    divs = divergences.divergences(frame, pivots, min_gap=DIV_MIN_GAP, max_gap=DIV_MAX_GAP)
    parts = [
        candles.detect_all(bars),
        structure.bos_choch(bars, pivots, trend),
        structure.fvg(bars, atr),
        structure.ob_retest(bars, pivots, trend=trend, max_age=OB_MAX_AGE),
        figures.figure_signals(bars, atr, pivots),
        _traded_obv(divs, pivots, _thin(bars["volume"].to_numpy(dtype=float))),
        _zones(bars, atr, pivots),
        _fibonacci(bars, atr),
        _year_range(bars),
    ]
    return pd.concat([frame, *parts], axis=1), pivots


def _last(flags: np.ndarray, bars: int):
    """`flags` (as 0 / 1) rolling over the last `bars` bars, fewer at the start, the bar itself included."""
    return pd.Series(flags, dtype=float).rolling(bars, min_periods=1)


def _usable(ctx: _Ctx, continuous: bool, thin: np.ndarray) -> dict[str, np.ndarray]:
    """Per gate of _GATED, the bars whose data can carry its signals, judged from rows <= t only. `thin`: the
    bars that traded thin (_thin)."""
    o, h, lo, c = (ctx.col(x) for x in ("open", "high", "low", "close"))
    bodiless = np.abs(c - o) <= FLAT_BODY * (h - lo)
    if not continuous:
        bodiless |= o == _lag(c)                    # a session market's open copied from the previous close
    flat = h == lo
    return {"body": _last(bodiless, FLAT_WINDOW).mean().to_numpy() < FLAT_SHARE,
            "range": ((_last(flat, FLAT_WINDOW).mean().to_numpy() < FLAT_SHARE)
                      & (_last(flat, FVG_BARS).max().to_numpy() == 0)),
            "volume": _last(thin, THIN_WINDOW).sum().to_numpy() <= THIN_MAX}


def _volume_start(thin: np.ndarray) -> tuple[int, int]:
    """(first, opened): where volume really starts. `opened` is the first bar whose full THIN_WINDOW-bar window
    holds at most THIN_MAX thin bars, `first` the first bar of that window that did not trade thin; (n, n) when
    no window qualifies. A stray print before that window does not count. From rows <= opened only."""
    n = len(thin)
    count = np.concatenate(([0], np.cumsum(thin)))
    per_window = count[THIN_WINDOW:] - count[:-THIN_WINDOW]           # [i]: thin bars among i .. i + 20
    qualifies = np.flatnonzero(per_window <= THIN_MAX)
    if not len(qualifies):
        return n, n
    begin = int(qualifies[0])
    return begin + int(np.argmin(thin[begin:begin + THIN_WINDOW])), begin + THIN_WINDOW - 1


def evaluate(frame: pd.DataFrame, continuous: bool = False) -> pd.DataFrame:
    """bool DataFrame, one column per REGISTRY id (in REGISTRY order), on the frame's index.

    Each signal is False before its effective warm-up, counted from where volume really starts for a signal that
    reads volume, and on the bars where a data-quality gate turns it off (module docstring). `continuous`: the
    market trades around the clock (crypto, forex), so its bars open where the bar before closed; on a session
    market (the default) an open equal to the previous close is a copied one.
    """
    ctx = _Ctx(frame)
    thin = _thin(ctx.col("volume"))
    usable = _usable(ctx, continuous, thin)
    first_volume, volume_opened = _volume_start(thin)
    out = np.zeros((len(REGISTRY), ctx.n), dtype=bool)
    for i, sig in enumerate(REGISTRY):
        start = _WARMUPS[sig.id]
        if sig.id in _GATED["volume"]:
            # its indicators warm up on the bars with volume, from where volume really starts
            start = max(start + first_volume, volume_opened)
        if start < ctx.n:
            fired = np.asarray(_RULES[sig.id](ctx), dtype=bool)
            for gate in _GATES_OF[sig.id]:
                fired = fired & usable[gate]
            out[i, start:] = fired[start:]
    return pd.DataFrame(out.T, index=frame.index, columns=[s.id for s in REGISTRY])
