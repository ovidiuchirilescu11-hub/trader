"""Romanian number, price, percent, money and date formatting, shared by everything that writes text for the owner
(Telegram alerts, the consultant's sentences, the radar's texts).

The rules are the ones in web/lib/format.js, so a message and the app show the same thing:

* dot for thousands, comma for decimals, U+2212 for minus;
* rounding half away from zero done the way format.js does it: the decimal point moves in the shortest text of the
  number, which is read back as a double, rounded half up and moved back. So 1.005 -> "1,01", where binary rounding
  would give "1,00". A value computed one float step under a tie goes up as in the app: a default stop of
  24.65 - 2 x 0.9275 is 22.794999999999998, whose shifted text 2279.4999999999998 reads back as 2279.5, so "22,80"
  (rounding the decimal text exactly would give "22,79");
* anything that is not a finite number shows as an em dash;
* a negative value that rounds to zero carries no sign;
* dates and times are Europe/Bucharest.

Known differences from format.js. engine/tests/test_fmt.py has node run format.js on a few thousand prices, values
computed from them and near-ties, and num, pct, money and price write the same text for every one. A price, percent or
timestamp as typed, read from data (ISO text with a zone, or epoch) or computed from them never reaches any of these:

* Numbers from 1e21 up. format.js ends in exponent notation ("1e+21"); here the digits are written out in full.
* pct with decimals that are not a whole number from 0 to 20. num clamps them in both; format.js's pct uses them as
  given (and throws a RangeError below 0 or above 100), here pct clamps them as num does.
* Date-time text without a zone ("2026-12-07T23:30:00"). Here it is UTC; a browser reads it as the device's local time.
  A bare date ("2026-12-07") is UTC in both.
* Text that is not ISO ("Dec 7, 2026", "2026/12/07"). A browser guesses at many of these; here they show as an em dash.
* Years before 100. format.js finds the weekday through Date.UTC, which reads year 1 as 1901, so it names the wrong one.
* Years before 1 and beyond 9999, and the last two hours of 9999 (already year 10000 in Bucharest). A Python date cannot
  hold them, so it is an em dash here; format.js shows a date (a wrong one before year 1), and throws a RangeError past
  year 275760.
"""
from __future__ import annotations

import math
import numbers
import re
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Context, Decimal
from zoneinfo import ZoneInfo

from trader import config

__all__ = ["MINUS", "DASH", "is_num", "num", "price", "pct", "money", "rr", "date_ro"]

MINUS = chr(0x2212)         # the real minus sign (U+2212), as in the app; it is not the hyphen on the keyboard
DASH = chr(0x2014)          # the em dash (U+2014), shown where there is no number

_SEPARATORS = str.maketrans({",": ".", ".": ","})          # '1,234.50' -> '1.234,50'
_EXACT = Context(prec=400)                                 # room for any double: 309 integer digits and 20 decimals
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_WEEKDAYS = ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică")      # date.weekday(): Monday = 0
_MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
           "septembrie", "octombrie", "noiembrie", "decembrie")


def is_num(x) -> bool:
    """True for a finite int or float (numpy scalars included). bool, str, None, NaN, inf, pd.NA and numpy times are not
    numbers: numpy registers timedelta64 as an integer, though float() refuses most units and reads nanoseconds as a
    bare count."""
    if isinstance(x, bool) or not isinstance(x, numbers.Real) or getattr(getattr(x, "dtype", None), "kind", "") == "m":
        return False
    try:
        return math.isfinite(x)
    except (OverflowError, ValueError, TypeError):           # an int too large for a float; a value float() refuses
        return False


# ------------------------------------------------------------------------------------------ numbers

def _js_exponent(x: float) -> bool:
    """True when JS writes x with an exponent ("1e+21", "5e-7"), so that the text "<x>e<d>" does not parse."""
    a = abs(x)
    return a >= 1e21 or 0 < a < 1e-6


def _shift(x: float, d: int) -> float:
    """Number(`${x}e${d}`) for a finite x: x times 10^d, read from the decimal text of x (1.005, 2 -> 100.5, not
    100.49999999999999). repr gives the same shortest digits JS writes, and float() reads decimal text correctly
    rounded, as Number() does."""
    digits, _, exp = repr(x).partition("e")
    return float(f"{digits}e{int(exp or 0) + d}")


def _round_half_up(v: float) -> float:
    """Math.round for v >= 0: the nearest integer, a tie going up."""
    if not math.isfinite(v):
        return v
    f = math.floor(v)
    return float(f + 1 if v - f >= 0.5 else f)


def _to_fixed(a: float, d: int) -> Decimal:
    """a.toFixed(d) for 0 <= a < 1e21: the exact binary value of a, rounded to d decimals with a tie going up."""
    return Decimal(a).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP, context=_EXACT)


def _round_abs(x: float, d: int) -> float:
    """|x| rounded to d decimals as format.js roundAbs does it, the one rounding behind every number written here. The
    decimal point moves in the shortest text of |x|, which is read back as a double, rounded half up and moved back:
    1.005 -> 100.5 -> 101 -> 1.01. Reading it back can land on a tie the text is not on: 22.794999999999998 -> 2279.5
    -> 22.8. Where JS writes |x| with an exponent the shifted text does not parse, and format.js takes the binary value
    rounded by toFixed (5e-7 to 6 decimals is 0, as 5e-7 is a little under the tie); from 1e21 up |x| stays as it is."""
    a = abs(x)
    if not _js_exponent(a):
        n = _round_half_up(_shift(a, d))
        if n < 1e21:                                          # "1e+21e-2" does not parse either
            return _shift(n, -d)
    return a if a >= 1e21 else float(_to_fixed(a, d))


def _digits(r: float, d: int) -> str:
    """r >= 0 with d decimals, grouped with '.' and with a ',' decimal: 1234.5, 2 -> '1.234,50'. These are the digits
    r.toFixed(d) writes, so a double too large for d exact decimals keeps its own (1234567890123456.78 is
    1234567890123456.75 in binary); from 1e21 up, where JS writes an exponent, the digits of its shortest text."""
    q = _to_fixed(r, d) if r < 1e21 else Decimal(repr(r)).quantize(Decimal(1).scaleb(-d), context=_EXACT)
    return format(q, f",.{d}f").translate(_SEPARATORS)


def _decimals(d) -> int:
    return max(0, min(20, int(d)))


def num(x, d: int = 2) -> str:
    """1234.5 -> '1.234,50'; -1234.567 -> '−1.234,57'; None, NaN, inf, text -> '—'. `d` is clamped to 0..20."""
    if not is_num(x):
        return DASH
    d = _decimals(d)
    r = _round_abs(float(x), d)
    text = _digits(r, d)
    return MINUS + text if x < 0 and r != 0 else text


def _price_decimals(a: float, cls) -> int:
    """Decimals for a price of magnitude `a` > 0, the rule of format.js `price(x, cls)`:
    no class -> 2 from 1 up, 4 from 0.01, else 6; forex -> 4 below 20 and 2 above; any other class -> 2 from 1 up and,
    below 1, four significant digits (at most 6 decimals)."""
    if cls is None or (isinstance(cls, str) and cls == ""):         # only these are no class, as in format.js
        return 2 if a >= 1 else 4 if a >= 0.01 else 6
    if cls == "forex":
        return 4 if a < 20 else 2
    if a >= 1:
        return 2
    return min(6, max(2, 3 - math.floor(math.log10(a))))


def price(x, cls=None) -> str:
    """A price with the decimals that suit its asset class: 'forex' 1.08734 -> '1,0873' (156.123 -> '156,12'); any other
    class 156.123 -> '156,12' and 0.06453 -> '0,06453'. Without a class the magnitude decides (1.08734 -> '1,09')."""
    if not is_num(x):
        return DASH
    a = abs(float(x))
    return num(x, 2 if a == 0 else _price_decimals(a, cls))


def pct(x, d: int = 1) -> str:
    """Signed percent: 0.6 -> '+0,6%', -1.2 -> '−1,2%'; a value that rounds to zero -> '0,0%' without a sign."""
    if not is_num(x):
        return DASH
    d = _decimals(d)
    r = _round_abs(float(x), d)
    text = f"{_digits(r, d)}%"
    if r == 0:                                                # rounds to zero: no sign
        return text
    return ("+" if x > 0 else MINUS) + text


def _with_currency(sign: str, s: str, cur) -> str:
    if cur == "EUR":
        return f"{sign}{s} €"
    if cur == "RON":
        return f"{sign}{s} lei"
    if cur == "USD":
        return f"{sign}${s}"
    if cur == "GBP":
        return f"{sign}£{s}"
    return f"{sign}{s} {cur}" if cur else f"{sign}{s}"        # CHF '78,00 CHF'; pence 'GBp' '1.234,50 GBp'


def money(x, cur, cls=None) -> str:
    """An amount with its currency: EUR '1.234,50 €', RON '1.234,50 lei', USD '$1.234,50', GBP '£1.234,50', pence
    '1.234,50 GBp', any other code after the number ('78,00 CHF'). A negative amount puts the minus first ('−$10,00').
    Without `cls` the amount is shown to the cent. Pass the asset class for an instrument's price and it gets the
    decimals of `price(x, cls)` ('$0,06453' for a cheap coin, '$1,0873' for a forex rate)."""
    if not is_num(x):
        return DASH
    text = price(x, cls) if cls else num(x, 2)
    sign = MINUS if text.startswith(MINUS) else ""
    return _with_currency(sign, text.removeprefix(MINUS), cur)


def rr(x) -> str:
    """Risk/reward the way the app writes it, risk first: 2.2 -> '1:2,2' (risk 1 to win 2.2)."""
    return DASH if not is_num(x) else f"1:{num(x, 1)}"


# ------------------------------------------------------------------------------------------ dates

def _bucharest_date(x) -> date | None:
    """The Europe/Bucharest calendar date of `x`, or None when `x` is not a point in time. Accepts a datetime (naive
    means UTC), a plain date (kept as it is), epoch seconds or milliseconds (as a number or digits), and ISO text."""
    if x is None:
        return None
    if isinstance(x, datetime):
        if x != x:                                            # pandas NaT
            return None
        dt = x if x.tzinfo is not None else x.replace(tzinfo=timezone.utc)
    elif isinstance(x, date):
        return x
    elif isinstance(x, numbers.Real):
        if not is_num(x):                                     # a bool, NaN, inf
            return None
        try:                                                  # not fromtimestamp: on Windows it refuses dates before 1970
            dt = _EPOCH + timedelta(seconds=float(x / 1000 if abs(x) >= 1e11 else x))
        except OverflowError:                                 # beyond year 9999 or before year 1
            return None
    elif isinstance(x, str):
        text = x.strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            return _bucharest_date(float(text))
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    else:
        return None
    tz = ZoneInfo(config.TZ_DISPLAY)
    try:
        return dt.astimezone(tz).date()
    except (OverflowError, ValueError):                       # the last hours of 9999 are already year 10000 in Bucharest
        return None


def date_ro(dt) -> str:
    """'luni, 7 decembrie 2026' on the Bucharest calendar; '—' when `dt` is not a point in time."""
    d = _bucharest_date(dt)
    if d is None:
        return DASH
    return f"{_WEEKDAYS[d.weekday()]}, {d.day} {_MONTHS[d.month - 1]} {d.year}"
