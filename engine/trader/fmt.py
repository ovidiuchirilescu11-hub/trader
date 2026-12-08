"""Romanian number, price, percent, money and date formatting, shared by everything that writes text for the owner
(Telegram alerts, the consultant's sentences, the radar's texts).

The rules are the ones in web/lib/format.js, so a message and the app show the same thing:

* dot for thousands, comma for decimals, U+2212 for minus, and rounding of the decimal text half away from zero
  (1.005 -> "1,01", where binary rounding would give "1,00");
* anything that is not a finite number shows as an em dash;
* a negative value that rounds to zero carries no sign;
* dates and times are Europe/Bucharest.

Known differences from format.js (about 150,000 inputs were fuzzed against it). A real price, percent or timestamp (ISO
text with a zone, or epoch) never reaches any of them:

* Numbers from 1e21 up. format.js ends in exponent notation ("1e+21"); here the digits are written out in full.
* A decimal tie below 1e-6, such as num(5e-7, 6) or num(1.5e-7, 7). format.js cannot shift the decimal point of text like
  "5e-7", so it falls back to the binary value and gives "0,000000" (and "0,0000001"); here a tie goes up like every
  other tie: "0,000001" (and "0,0000002").
* A float written with 16-17 significant digits within 1e-14 of a rounding tie (1.4649999999999999), and a request for more
  than 15 significant digits. format.js parses the shifted text back into a double, which can land on the tie and round
  up ("1,47"), or change the last digits; here the decimal text is rounded exactly ("1,46").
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
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from trader import config

__all__ = ["MINUS", "DASH", "is_num", "num", "price", "pct", "money", "rr", "date_ro"]

MINUS = chr(0x2212)         # the real minus sign (U+2212), as in the app; it is not the hyphen on the keyboard
DASH = chr(0x2014)          # the em dash (U+2014), shown where there is no number

_SEPARATORS = str.maketrans({",": ".", ".": ","})          # '1,234.50' -> '1.234,50'
_PRECISE = Context(prec=60)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_WEEKDAYS = ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică")      # date.weekday(): Monday = 0
_MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
           "septembrie", "octombrie", "noiembrie", "decembrie")


def is_num(x) -> bool:
    """True for a finite int or float (numpy scalars included). bool, str, None, NaN, inf and pd.NA are not numbers."""
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        return False
    try:
        return math.isfinite(x)
    except (OverflowError, ValueError):                      # an int too large for a float
        return False


# ------------------------------------------------------------------------------------------ numbers

def _rounded(x, d: int) -> tuple[Decimal, str]:
    """(x rounded half up to `d` decimals, the digits of |x| rounded so, grouped with '.' and with a ',' decimal).
    The rounding works on the shortest decimal text of the float, so 1.005 rounds to 1.01 like the app does."""
    try:
        q = Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP, context=_PRECISE)
    except InvalidOperation:                                 # absurdly large values: plain float formatting
        q = Decimal(f"{float(x):.{d}f}")
    return q, format(abs(q), f",.{d}f").translate(_SEPARATORS)


def _decimals(d) -> int:
    return max(0, min(20, int(d)))


def num(x, d: int = 2) -> str:
    """1234.5 -> '1.234,50'; -1234.567 -> '−1.234,57'; None, NaN, inf, text -> '—'. `d` is clamped to 0..20."""
    if not is_num(x):
        return DASH
    q, text = _rounded(x, _decimals(d))
    return MINUS + text if q < 0 else text


def _price_decimals(a: float, cls) -> int:
    """Decimals for a price of magnitude `a` > 0, the rule of format.js `price(x, cls)`:
    no class -> 2 from 1 up, 4 from 0.01, else 6; forex -> 4 below 20 and 2 above; any other class -> 2 from 1 up and,
    below 1, four significant digits (at most 6 decimals)."""
    if not cls:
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
    q, text = _rounded(x, _decimals(d))
    if q == 0:                                                # rounds to zero: no sign
        return f"{text}%"
    return ("+" if q > 0 else MINUS) + f"{text}%"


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
