"""Advice for the owner's positions (rules v3): the Python port of web/lib/positions.js, the source of truth.

The radar calls ``advise_position`` for every held position, to raise stop and target alerts that say exactly what the
Poziții view says. engine/tests/fixtures/position_cases.json pins both implementations, and a differential test runs the
real positions.js in node on a few hundred random positions. A change to the rules changes the JS, the fixture and this
module together.

What the port keeps from the JS, on purpose:

* JSON semantics. A position without a ``"t1"`` key was saved before v3 and aims at the lowest zone above the entry;
  ``"t1": None`` means the partial profit was taken and no target is left.
* ``advise_position`` returns None, not an action, when the position has no entry price or the instrument no last price
  (the app shows "lipsesc datele" there). "FĂRĂ ANALIZĂ" is a verdict, never an action: a caller skips such a position.
  Every other gap (no stop, no ATR, no bars, no zones, no analysis) still gets an action, as in the app. Nothing here
  raises on missing or malformed fields, and nothing changes its input.
* Staleness is the caller's decision: like advisePosition, the advice reads only the data it is given. (The app's view
  warns about an instrument file older than the daily analysis and hides its one-tap action.)
* Prices in the texts are written by ``trader.fmt.num``, which rounds the way format.js does, through a double: a
  computed stop of 22.794999999999998 (24.65 - 2 x 0.9275, meant as 22.795) reads "22,80" here as in the app, where
  rounding the decimal text exactly would give "22,79".
* JS number quirks. ``Math.max`` and ``-`` read null as 0: with an ATR but no stop (none stored, and 2 x ATR not under
  the entry), the trail starts from 0 and a move is measured from 0, as in the app. Absurd inputs (never a real price)
  give the same numbers too: rounding a price from about 1e19 up gives NaN, and ``Math.max(stop, null)`` reads a
  rounding that came back null as 0.

Where the port differs from the JS, on purpose (no real position reaches these):

* ``price_decimals`` gives 2 for anything that is not a finite number. priceDecimals runs Math.abs first, which reads
  text, booleans and one-element arrays as numbers (``priceDecimals("0.5", "crypto")`` is 4), although fmtPrice and
  roundPrice refuse the same values. The advice only ever asks it about numbers.
* A price from 1e21 up in a text: format.js writes it with an exponent ("1e+21"), trader.fmt with every digit (a
  documented trader.fmt difference). The numbers still match.
* Bars and zones that come as numpy arrays or pandas Series are read as lists, where Array.isArray refuses them (JSON
  never holds them, so the parity with the app is unchanged). A numpy datetime or timedelta is not a number.

Every number comes back as a float (or None), like a JS number. A call takes a fraction of a millisecond, even on an
instrument file with 400 daily bars.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import date

from trader import fmt
from trader.fmt import _js_exponent, _round_half_up, _shift          # the JS number arithmetic format.js rounds with

__all__ = ["ACTIONS", "price_decimals", "fmt_price", "round_price", "default_stop", "position_t1", "advise_position",
           "advice_explain"]

ACTIONS = ("IEȘI", "IA PROFIT PARȚIAL", "MUTĂ STOP-UL", "PĂSTREAZĂ")      # most urgent first

_ISO_DAY = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_EPOCH_DAY = date(1970, 1, 1).toordinal()
_INT_FLOAT = 2 ** 1023                                        # an int smaller than this in size is a finite double

_NO_STOP = "Pune un stop-loss la XTB și adaugă-l aici."
_EXIT_LOSS = ("Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: o pierdere mică, acceptată la timp, "
              "face parte din plan.")
_EXIT_GAIN = ("Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: stop-ul își face treaba și păstrează ce "
              "ai câștigat.")
_EXIT_TURNED = "Analiza zilnică s-a întors pe VINDE. Vinde poziția acum, fără să aștepți o revenire."
_PARTIAL_RAISED = ("Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate. Stop-ul e deja la "
                   "prețul de intrare sau mai sus: lasă-l unde e, ca restul să nu mai poată ajunge pe pierdere.")


# ------------------------------------------------------------------------------------------ JS values

def _num(x) -> float | None:
    """x as a float when it is a finite number (JS isNum: a bool, NaN or an infinity is not one), else None."""
    kind = type(x)
    if kind is float:
        return x if x - x == 0.0 else None
    if kind is int:
        try:
            return float(x)
        except OverflowError:                                 # beyond the largest double: Infinity in JS
            return None
    if x is None or kind is str:
        return None
    try:
        return float(x) if fmt.is_num(x) else None
    except (TypeError, ValueError, OverflowError):            # a type that passes for a number until float() reads it
        return None


def _seq(x) -> list | tuple | None:
    """x where JS has an array: a list or tuple as it is, a numpy array or pandas Series (anything whose .tolist() gives
    a list) as that list; else None, as Array.isArray refuses it. An array of datetimes or timedeltas is refused too:
    .tolist() would turn datetime64[ns] into nanosecond integers, which would pass for epoch seconds."""
    if isinstance(x, (list, tuple)):
        return x
    tolist = getattr(x, "tolist", None)
    if not callable(tolist) or getattr(getattr(x, "dtype", None), "kind", "") in ("m", "M"):
        return None
    try:
        x = tolist()
    except Exception:                                         # a foreign object's own tolist: not an array then
        return None
    return x if isinstance(x, (list, tuple)) else None


def _positive(x) -> float | None:
    v = _num(x)
    return v if v is not None and v > 0 else None


def _mapping(x) -> bool:
    return type(x) is dict or isinstance(x, Mapping)


def _get(obj, key):
    """obj[key] for a mapping, else None (``obj?.key`` in JS)."""
    return obj.get(key) if _mapping(obj) else None


def _text(x) -> str | None:
    return x if isinstance(x, str) else None


def _js_max(*xs: float) -> float:
    """Math.max: NaN as soon as one argument is NaN."""
    return math.nan if any(x != x for x in xs) else max(xs)


def _js_min(*xs: float) -> float:
    return math.nan if any(x != x for x in xs) else min(xs)


def _js_floor(v: float) -> float:
    return float(math.floor(v)) if math.isfinite(v) else v


# ------------------------------------------------------------------------------------------ prices

def price_decimals(x, cls=None) -> int:
    """Decimals for a price, the same as format.price(x, cls): without a class >= 1 -> 2, >= 0.01 -> 4, else 6;
    forex -> 4 below 20, else 2; any other class -> 2 from 1 up, below 1 four significant digits (at most 6 decimals).
    Zero, and anything that is not a number, -> 2."""
    v = _num(x)
    if v is None or v == 0:
        return 2
    a = abs(v)
    if cls is None or (isinstance(cls, str) and cls == ""):
        return 2 if a >= 1 else 4 if a >= 0.01 else 6
    if isinstance(cls, str) and cls == "forex":
        return 4 if a < 20 else 2
    if a >= 1:
        return 2
    return min(6, max(2, 3 - math.floor(math.log10(a))))


def fmt_price(x, cls=None) -> str:
    """A price in Romanian format with the class precision ("1,0860", "1.200,00"); "—" when it is not a number."""
    v = _num(x)
    return fmt.DASH if v is None else fmt.num(v, price_decimals(v, cls))


def round_price(x, cls=None, mode: str = "nearest") -> float | None:
    """A price rounded to the decimals fmt_price shows: "nearest" (half away from zero) or "down" (never above x; for
    stops, so a stored stop cannot end up over the suggested one). A float-noise tolerance keeps 103.19999999999999 at
    103.2. None when x is not a number."""
    v = _num(x)
    if v is None:
        return None
    d = price_decimals(v, cls)
    s = v * 10 ** d if _js_exponent(v) else _shift(v, d)
    if isinstance(mode, str) and mode == "down":
        r = _js_floor(s + 1e-7)
    else:
        r = 0.0 if s == 0 else math.copysign(_round_half_up(abs(s)), s)
    if not math.isfinite(r) or abs(r) >= 1e21:                # "1e+21e-2" and "Infinitye-2" are NaN in JS
        return math.nan
    return _shift(r, -d) + 0.0                                # + 0.0: JS writes -0 as "0"


# ------------------------------------------------------------------------------------------ stop and first target

def default_stop(entry, atr) -> float | None:
    """The stop when the owner gives none: 2 x ATR under the entry. None without a positive entry and ATR, and when that
    would not be above zero (an ATR of half the entry or more)."""
    e, a = _positive(entry), _positive(atr)
    if e is None or a is None:
        return None
    stop = e - 2 * a
    return stop if stop > 0 else None


def _valid_zones(zones) -> list[tuple[float, float]]:
    """(lo, hi) of the zones that have both bounds, in their order."""
    zones = _seq(zones)
    if zones is None:
        return []
    out = []
    for z in zones:
        if _mapping(z):
            lo, hi = _num(z.get("lo")), _num(z.get("hi"))
            if lo is not None and hi is not None:
                out.append((lo, hi))
    return out


def _first_target(entry: float, stop: float | None, zones: list[tuple[float, float]],
                  plan_t1: float | None) -> float | None:
    if plan_t1 is not None and plan_t1 > entry:
        return plan_t1
    los = sorted(lo for lo, _ in zones)
    if stop is not None and stop < entry:
        r0 = entry - stop
        reach = entry + r0
        return next((lo for lo in los if lo >= reach), entry + 2 * r0)
    return next((lo for lo in los if lo > entry), None)


def position_t1(*, entry=None, stop=None, zones=None, plan_t1=None) -> float | None:
    """The first target stored with a position when it is saved (v3), in order of preference:
    1. the plan's t1 (added from an instrument page), when above the entry;
    2. the lowest zone lo >= entry + R0, where R0 = entry - stop;
    3. entry + 2 x R0;
    4. when R0 is unknown (no stop, or a stop at or above the entry): the lowest zone above the entry, or None."""
    e = _positive(entry)
    if e is None:
        return None
    return _first_target(e, _num(stop), _valid_zones(zones), _num(plan_t1))


# ------------------------------------------------------------------------------------------ advice (rules v3)

def _day_epoch(day) -> int | None:
    """"2026-12-01" -> epoch seconds at 00:00 UTC of that date; None when it is not a valid date. Years 0-99 read as
    1900-1999, as Date.UTC reads them."""
    m = _ISO_DAY.fullmatch(day) if isinstance(day, str) else None
    if m is None:
        return None
    year, month, dd = (int(g) for g in m.groups())
    try:
        return (date(year + 1900 if year < 100 else year, month, dd).toordinal() - _EPOCH_DAY) * 86_400
    except ValueError:
        return None


def _highest_close_since(bars, day, last: float) -> float:
    """The highest daily close on or after the purchase date; the last price when no bar qualifies (bought after the
    last bar, or no valid date)."""
    start = _day_epoch(day)
    if start is None:
        return last
    times, closes = _seq(_get(bars, "t")), _seq(_get(bars, "c"))
    if times is None or closes is None:
        return last
    best = None
    for t, c in zip(times, closes):
        # _num skipped for what JSON bars hold (int seconds, finite float closes): the radar runs this on 400 bars.
        # An int too large for a double takes the slow path; a hugely negative one is simply before the start.
        if type(t) is not int or t >= _INT_FLOAT:
            t = _num(t)
            if t is None:
                continue
        if t < start:
            continue
        if type(c) is not float or c - c != 0.0:
            c = _num(c)
            if c is None:
                continue
        if best is None or c > best:
            best = c
    return last if best is None else best


def advise_position(pos, inst) -> dict | None:
    """Advice for one position, as advisePosition in web/lib/positions.js gives it.

    pos:  {symbol, entry, qty, date: "YYYY-MM-DD", stop: number | None, t1?: number | None}, as the app stores it. t1 is
          stored at save (None once the partial profit is taken); a position saved before v3 (no "t1" key) aims at the
          lowest zone above the entry.
    inst: the instrument JSON (schema v1): class, atr, last, bars {t, c}, levels.zones, advice {verdict, confidence}.
          bars.t are epoch seconds. bars.t, bars.c and levels.zones may also be numpy arrays or pandas Series; pos and
          inst themselves are mappings (a pandas row goes in as row.to_dict()).

    -> {action, stop_now, stop_suggested, target, pl_abs, pl_pct, reason_ro}: action is one of ACTIONS and target is t1.
    None when the position has no entry price or the instrument no last price: there is nothing to advise, so a caller
    (the radar) raises no stop or target alert for that position and goes on with the others. Without ATR there is no
    stop suggestion (stop_suggested None). Without a stored stop, stop_now is default_stop: None without ATR or when
    2 x ATR is not under the entry, and the advice then asks for a stop."""
    if not _mapping(pos) or not _mapping(inst):
        return None
    entry, last = _positive(pos.get("entry")), _positive(inst.get("last"))
    if entry is None or last is None:
        return None
    atr = _positive(inst.get("atr"))
    cls = inst.get("class")

    stored = _num(pos.get("stop"))
    stop_now = stored if stored is not None else default_stop(entry, atr)
    zones = _valid_zones(_get(inst.get("levels"), "zones"))
    t1 = _num(pos["t1"]) if "t1" in pos else _first_target(entry, None, zones, None)
    # Math.max and "-" read a missing stop as 0: with an ATR but no stop, the trail starts from 0 and so does a move
    stop_or_zero = 0.0 if stop_now is None else stop_now

    stop_suggested = None
    if atr is not None:
        highest = _highest_close_since(inst.get("bars"), pos.get("date"), last)
        support = None
        for lo, hi in zones:
            if hi < last and (support is None or hi > support[1]):
                support = (lo, hi)
        sup_stop = support[0] - 0.25 * atr if support is not None else -math.inf
        trail = _js_min(_js_max(stop_or_zero, highest - 2.5 * atr, sup_stop), last - 0.5 * atr)
        # stored as shown (class precision, rounded down) and never below the current stop
        shown = round_price(trail, cls, "down")
        stop_suggested = _js_max(stop_or_zero, 0.0 if shown is None else shown)    # Math.max reads null as 0

    advice = inst.get("advice")
    verdict, confidence = _text(_get(advice, "verdict")), _text(_get(advice, "confidence"))

    def px(x: float) -> str:
        return fmt_price(x, cls)

    if stop_now is not None and last <= stop_now:
        action = "IEȘI"
        if last < stop_now:
            reason = (f"Prețul a coborât sub stop-ul de la {px(stop_now)}. Dacă stop-ul era pus la XTB, poziția s-a "
                      "închis deja; altfel vinde acum.")
        else:
            reason = f"Prețul a atins stop-ul de la {px(stop_now)}."
    elif verdict == "VINDE" and confidence in ("ridicată", "medie"):
        action, reason = "IEȘI", "Analiza s-a întors: VINDE."
    elif t1 is not None and last >= t1:
        action = "IA PROFIT PARȚIAL"
        # the stop goes up to the entry, never down to it
        if stop_now is not None and stop_now >= entry:
            reason = f"Ținta de la {px(t1)} a fost atinsă: vinde jumătate. Păstrează stop-ul la {px(stop_now)}."
        else:
            reason = f"Ținta de la {px(t1)} a fost atinsă: vinde jumătate și mută stop-ul la prețul de intrare."
    elif stop_suggested is not None and stop_suggested - stop_or_zero >= 0.5 * atr:
        action, reason = "MUTĂ STOP-UL", f"Mută stop-ul la {px(stop_suggested)}."
    else:
        action = "PĂSTREAZĂ"
        keep = f"Păstrează stop-ul la {px(stop_now)}." if stop_now is not None else _NO_STOP
        if verdict == "FĂRĂ ANALIZĂ":
            reason = f"Nu există analiză nouă pentru acest instrument. {keep}"
        # VINDE with high or medium confidence is an exit (above); a low one, or none at all, is not a signal yet
        elif verdict == "VINDE" and confidence == "scăzută":
            reason = f"Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. {keep}"
        elif verdict == "VINDE":
            reason = f"Analiza arată VINDE, dar fără un nivel de încredere: încă nu e semnal de ieșire. {keep}"
        elif stop_now is not None:
            reason = f"Planul e valabil. Stop la {px(stop_now)}."
        else:
            reason = f"Planul e valabil. {keep}"

    qty = _num(pos.get("qty"))
    return {
        "action": action,
        "stop_now": stop_now,
        "stop_suggested": stop_suggested,
        "target": t1,
        "pl_abs": (last - entry) * qty if qty is not None else None,
        "pl_pct": (last / entry - 1) * 100,
        "reason_ro": reason,
    }


def advice_explain(adv, entry, last, kb_texts) -> str | None:
    """The explanation under an advice (adviceExplain in positions.js), for texts that go with it. An exit says why (the
    stop was reached, with a loss or protecting a gain, or the analysis turned to VINDE). A partial profit with the stop
    already at or above the entry says to leave the stop where it is (the kb text says to move it to the entry, which
    would lower it). Anything else: the kb text for the action (knowledge ui.json "position_actions"), or None.
    adv is an advise_position result."""
    if not _mapping(adv):
        return None
    stop_now, entry, last = _num(adv.get("stop_now")), _num(entry), _num(last)
    raised = stop_now is not None and entry is not None and stop_now >= entry
    action = _text(adv.get("action"))
    if action == "IEȘI":
        if stop_now is not None and last is not None and last <= stop_now:
            return _EXIT_GAIN if raised else _EXIT_LOSS
        return _EXIT_TURNED
    if action == "IA PROFIT PARȚIAL" and raised:
        return _PARTIAL_RAISED
    text = kb_texts.get(action) if _mapping(kb_texts) and action is not None else None
    return text if isinstance(text, str) and text else None
