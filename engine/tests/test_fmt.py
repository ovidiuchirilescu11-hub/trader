"""Shared Romanian formatting (trader.fmt): the same rules as web/lib/format.js, so alerts, the consultant's sentences
and the radar's texts show the same numbers as the app. Cases marked "format.js" are the ones web/tests/format.test.mjs
pins; the rest document the edges of the same rules."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from trader import fmt
from trader.fmt import date_ro, is_num, money, num, pct, price, rr

UTC = timezone.utc


# ------------------------------------------------------------------------------------------ surface

def test_public_api():
    assert set(fmt.__all__) == {"MINUS", "DASH", "is_num", "num", "price", "pct", "money", "rr", "date_ro"}
    assert fmt.MINUS == chr(0x2212) and fmt.DASH == chr(0x2014)          # the real minus sign and the em dash
    assert fmt.MINUS != "-" and fmt.DASH != "-"


def test_romanian_text_uses_comma_below_letters():
    # ș and ț with a comma below (U+0219, U+021B), never the cedilla forms (U+015F, U+0163)
    text = Path(fmt.__file__).read_text(encoding="utf-8")
    cedilla = "".join(chr(code) for code in (0x15F, 0x163, 0x15E, 0x162))
    assert not any(ch in text for ch in cedilla)


# ------------------------------------------------------------------------------------------ is_num

@pytest.mark.parametrize("x", [0, 1, -1, 0.0, -0.5, 1e300, 12, np.float64(1.5), np.float32(2.5), np.int64(7), np.int32(-3)])
def test_is_num_accepts_finite_numbers(x):
    assert is_num(x) is True


@pytest.mark.parametrize("x", [None, "", "12", "1.5", True, False, np.bool_(True), float("nan"), float("inf"),
                               float("-inf"), np.float64("nan"), [], {}, (1,), object(), 10 ** 400, pd.NA])
def test_is_num_rejects_everything_else(x):
    assert is_num(x) is False


# ------------------------------------------------------------------------------------------ num

@pytest.mark.parametrize("x,d,expected", [
    # format.js
    (1234.5, 2, "1.234,50"), (0.5, 1, "0,5"), (-1234.567, 2, "−1.234,57"), (-0.001, 2, "0,00"),
    (1234567.891, 0, "1.234.568"), (1.005, 2, "1,01"), (999.999, 2, "1.000,00"), (1987, 0, "1.987"),
    # ties go away from zero, on the decimal text rather than on the binary value
    (0.125, 2, "0,13"), (2.675, 2, "2,68"), (2.5, 0, "3"), (-2.5, 0, "−3"), (-1.005, 2, "−1,01"), (0.5, 0, "1"),
    (1.45, 1, "1,5"), (1.35, 1, "1,4"), (8.345, 2, "8,35"), (1.0049999, 2, "1,00"), (0.045, 2, "0,05"),
    # shapes
    (0, 2, "0,00"), (12, 2, "12,00"), (-0.0, 2, "0,00"), (999, 2, "999,00"), (1000, 2, "1.000,00"),
    (100000, 0, "100.000"), (123456789.123, 3, "123.456.789,123"), (1e15, 2, "1.000.000.000.000.000,00"),
    (0.000001, 6, "0,000001"), (1e-7, 2, "0,00"), (-1e-7, 2, "0,00"), (-0.4, 0, "0"), (-0.5, 0, "−1"),
    (7297.123, 2, "7.297,12"), (-37.63, 2, "−37,63"), (5, 0, "5"), (1e21, 0, "1.000.000.000.000.000.000.000"),
])
def test_num(x, d, expected):
    assert num(x, d) == expected


def test_num_default_is_two_decimals():
    assert num(1234.5) == "1.234,50" and num(3) == "3,00"


@pytest.mark.parametrize("x", [None, float("nan"), float("inf"), float("-inf"), "12", "", True, False, [], {}, object(),
                               10 ** 400, np.nan, pd.NA])
def test_num_gives_a_dash_for_anything_that_is_not_a_finite_number(x):
    assert num(x) == "—" and num(x, 0) == "—"


def test_num_clamps_the_number_of_decimals():
    assert num(1.5, -1) == "2" and num(1.5, 0) == "2"
    assert num(1.5, 25) == "1,50000000000000000000"                  # 20 decimals at most
    assert num(1.2345, 2.9) == "1,23"                                  # truncated like `d | 0` in format.js


def test_num_accepts_numpy_numbers():
    assert num(np.float64(1234.5)) == "1.234,50"
    assert num(np.int64(82), 0) == "82"
    assert num(np.float32(0.5), 1) == "0,5"


def test_num_never_shows_a_minus_on_zero():
    assert [num(-0.004), num(0.004), num(-0.0), num(0.0)] == ["0,00"] * 4


def test_astronomically_large_values_still_format_with_the_right_sign():
    big, small = num(1e300), num(-1e300)
    assert big.startswith("1.000.000") and big.endswith(",00") and not big.startswith("−")
    assert small == "−" + big
    assert pct(1e300).startswith("+1.000.000") and pct(-1e300).startswith("−1.000.000")
    assert money(1e300, "USD").startswith("$1.000.000") and price(-1e300, "crypto").startswith("−1.000.000")


# ------------------------------------------------------------------------------------------ price

@pytest.mark.parametrize("x,cls,expected", [
    # format.js, class-aware prices
    (1.08734, "forex", "1,0873"), (156.123, "forex", "156,12"), (5.347, "forex", "5,3470"), (19.99, "forex", "19,9900"),
    (0.06453, "crypto", "0,06453"), (0.5, "crypto", "0,5000"), (0.012345, "crypto", "0,01235"),
    (0.00001234567, "crypto", "0,000012"), (47270.5, "crypto", "47.270,50"), (7297.123, "index", "7.297,12"),
    (1.33, "stock_ro", "1,33"), (0, "forex", "0,00"), (None, "forex", "—"),
    # format.js, no class: the magnitude rule (>= 1: 2 decimals, >= 0.01: 4, else 6)
    (0.012345, None, "0,0123"), (1.08734, "", "1,09"), (1.08734, None, "1,09"), (7297.123, None, "7.297,12"),
    (0.012345, "", "0,0123"), (0.0099, "", "0,009900"), (0.5, "", "0,5000"), (0.00012345, "", "0,000123"),
    (5.347, "", "5,35"),                                       # an empty class is no class: the magnitude rule
    (0.00012345, None, "0,000123"), (25800, None, "25.800,00"), (1, None, "1,00"), (0, None, "0,00"),
    (-37.63, None, "−37,63"), (None, None, "—"), (0.0099, None, "0,009900"), (0.01, None, "0,0100"),
])
def test_price_matches_the_app(x, cls, expected):
    assert price(x, cls) == expected


def test_price_without_a_class_argument():
    assert price(7297.123) == "7.297,12" and price(0.012345) == "0,0123"


@pytest.mark.parametrize("x,expected", [(1.08734, "1,0873"), (1.2, "1,2000"), (0.8, "0,8000"), (19.9999, "19,9999"),
                                        (20, "20,00"), (20.0001, "20,00"), (156.123, "156,12"), (1234.5678, "1.234,57"),
                                        (0.00123, "0,0012"), (-1.08734, "−1,0873"), (-156.123, "−156,12")])
def test_forex_has_four_decimals_below_twenty_and_two_from_there(x, expected):
    assert price(x, "forex") == expected


def test_forex_boundary_behaves_like_the_app():
    # below 20 means four decimals, even when the rounded text then reads 20,0000
    assert price(19.99999, "forex") == "20,0000"


@pytest.mark.parametrize("x,expected", [
    (1, "1,00"), (1.5, "1,50"), (99.999, "100,00"), (0.99999, "1,0000"),            # the last one: as in the app
    (0.5523, "0,5523"), (0.1, "0,1000"), (0.06453, "0,06453"), (0.01, "0,01000"), (0.012345, "0,01235"),
    (0.001, "0,001000"), (0.0001, "0,000100"), (0.00001234567, "0,000012"), (1e-7, "0,000000"),
    (-0.06453, "−0,06453"), (-0.5523, "−0,5523"), (-47270.5, "−47.270,50"), (0.9, "0,9000"), (0.0571, "0,05710"),
])
@pytest.mark.parametrize("cls", ["crypto", "stock_us", "stock_eu", "stock_ro", "etf", "index", "commodity", "other"])
def test_other_classes_use_two_decimals_from_one_up_and_four_significant_digits_below(cls, x, expected):
    assert price(x, cls) == expected


def test_price_accepts_numpy_numbers():
    assert price(np.float64(0.06453), "crypto") == "0,06453"
    assert price(np.float32(1.08734), "forex") == "1,0873"


@pytest.mark.parametrize("cls", [None, "", "forex", "crypto"])
def test_price_gives_a_dash_for_non_numbers(cls):
    for bad in (None, float("nan"), float("inf"), "1.5", True, 10 ** 400):
        assert price(bad, cls) == "—"


# ------------------------------------------------------------------------------------------ pct

@pytest.mark.parametrize("x,d,expected", [
    # format.js
    (2.13, 1, "+2,1%"), (-0.4, 1, "−0,4%"), (0, 1, "0,0%"), (0.04, 1, "0,0%"), (-0.04, 1, "0,0%"),
    (12.345, 2, "+12,35%"), (-1234.5, 0, "−1.235%"),
    # the examples from the brief
    (0.6, 1, "+0,6%"), (-1.2, 1, "−1,2%"),
    # more
    (0.05, 1, "+0,1%"), (-0.05, 1, "−0,1%"), (100, 1, "+100,0%"), (1234.56, 1, "+1.234,6%"), (-0.95, 1, "−1,0%"),
    (0.0, 1, "0,0%"), (-0.0, 1, "0,0%"), (5, 0, "+5%"), (0.4, 0, "0%"), (0.5, 0, "+1%"), (-0.5, 0, "−1%"),
])
def test_pct_is_signed(x, d, expected):
    assert pct(x, d) == expected


def test_pct_defaults_to_one_decimal():
    assert pct(2.13) == "+2,1%" and pct(-0.4) == "−0,4%"


@pytest.mark.parametrize("x", [None, float("nan"), float("inf"), "2.5", True, 10 ** 400])
def test_pct_gives_a_dash_for_non_numbers(x):
    assert pct(x) == "—"


# ------------------------------------------------------------------------------------------ money

@pytest.mark.parametrize("x,cur,expected", [
    # format.js
    (1234.5, "EUR", "1.234,50 €"), (10, "RON", "10,00 lei"), (10, "USD", "$10,00"), (1234.5, "GBP", "£1.234,50"),
    (2650, "GBp", "2.650,00 GBp"), (1234.5, "GBp", "1.234,50 GBp"), (78, "CHF", "78,00 CHF"),
    (151.2, "JPY", "151,20 JPY"), (-10, "USD", "−$10,00"), (-5.5, "EUR", "−5,50 €"), (None, "EUR", "—"),
    (3, None, "3,00"),
    # more
    (1234.5, "GBX", "1.234,50 GBX"), (0, "EUR", "0,00 €"), (-0.001, "USD", "$0,00"), (1234.5, "", "1.234,50"),
    (-1234.5, "GBP", "−£1.234,50"), (-1234.5, "RON", "−1.234,50 lei"), (999.999, "EUR", "1.000,00 €"),
    (0.5523, "USD", "$0,55"), (0.004, "EUR", "0,00 €"),          # without a class an amount is shown to the cent
    (1e6, "USD", "$1.000.000,00"), (float("nan"), "USD", "—"), ("5", "USD", "—"),
])
def test_money(x, cur, expected):
    assert money(x, cur) == expected


@pytest.mark.parametrize("x,cur,cls,expected", [
    (0.06453, "USD", "crypto", "$0,06453"), (1.08734, "USD", "forex", "$1,0873"), (156.123, "JPY", "forex", "156,12 JPY"),
    (0.5523, "USD", "", "$0,55"), (0.5523, "USD", None, "$0,55"), (47270.5, "USD", "crypto", "$47.270,50"),
    (0, "USD", "crypto", "$0,00"), (-0.06453, "USD", "crypto", "−$0,06453"), (2650, "GBp", "stock_eu", "2.650,00 GBp"),
    (1234.5, "EUR", "stock_eu", "1.234,50 €"), (32.1, "RON", "stock_ro", "32,10 lei"), (0.0571, "USD", "crypto", "$0,05710"),
    (5.347, "RON", "forex", "5,3470 lei"), (-1.08734, "USD", "forex", "−$1,0873"), (None, "USD", "crypto", "—"),
    (0.5, "EUR", "other", "0,5000 €"), (1.5, "GBP", "index", "£1,50"),
])
def test_money_with_a_class_shows_the_price_decimals_of_that_class(x, cur, cls, expected):
    assert money(x, cur, cls) == expected


@pytest.mark.parametrize("cls", ["forex", "crypto", "stock_us", "index", "other"])
@pytest.mark.parametrize("x", [0, 0.00012345, 0.012345, 0.06453, 0.5, 1, 1.08734, 19.99, 20, 156.123, 7297.123, 47270.5])
def test_money_and_price_agree_on_the_number(x, cls):
    assert money(x, "CHF", cls) == f"{price(x, cls)} CHF"
    assert money(-x, "CHF", cls) == (f"−{price(x, cls)} CHF" if x else "0,00 CHF")


def test_money_with_numpy_numbers():
    assert money(np.float64(1234.5), "EUR") == "1.234,50 €"
    assert money(np.float64(0.06453), "USD", "crypto") == "$0,06453"


# ------------------------------------------------------------------------------------------ rr

@pytest.mark.parametrize("x,expected", [
    (2.2, "1:2,2"), (2.0, "1:2,0"), (2, "1:2,0"), (1.5, "1:1,5"), (3.04, "1:3,0"), (0.8, "1:0,8"), (10, "1:10,0"),
    (2.25, "1:2,3"), (2.35, "1:2,4"), (1234.56, "1:1.234,6"), (0, "1:0,0"),
    (None, "—"), (float("nan"), "—"), (float("inf"), "—"), ("2.2", "—"), (True, "—"),
])
def test_rr_is_one_unit_risked_to_win_x(x, expected):
    assert rr(x) == expected


def test_rr_with_numpy():
    assert rr(np.float64(2.165)) == "1:2,2"


# ------------------------------------------------------------------------------------------ date_ro

@pytest.mark.parametrize("value,expected", [
    # format.js
    ("2026-12-07T21:35:12Z", "luni, 7 decembrie 2026"),
    ("2026-12-07T22:30:00Z", "marți, 8 decembrie 2026"),                  # 00:30 next day in Bucharest (UTC+2)
    ("2026-07-15T21:30:00Z", "joi, 16 iulie 2026"),                       # summer time (UTC+3)
    (1796342400, "vineri, 4 decembrie 2026"),                             # epoch seconds, a daily bar
    (1796342400000, "vineri, 4 decembrie 2026"),                          # epoch milliseconds
    (631195200, "luni, 1 ianuarie 1990"), (631195200000, "luni, 1 ianuarie 1990"),     # 6.3e11 ms: still milliseconds
    ("631195200000", "luni, 1 ianuarie 1990"),
    (100000000000, "sâmbătă, 3 martie 1973"),                            # 1e11 is where seconds turn into milliseconds
    (99999999, "sâmbătă, 3 martie 1973"),                                 # ...and just below it these are seconds
    ("2026-12-04", "vineri, 4 decembrie 2026"),
    (None, "—"), ("not a date", "—"),
    # more
    ("2026-12-07T21:59:59Z", "luni, 7 decembrie 2026"), ("2026-12-07T22:00:00Z", "marți, 8 decembrie 2026"),
    ("2026-07-15T20:59:59Z", "miercuri, 15 iulie 2026"), ("2026-07-15T21:00:00Z", "joi, 16 iulie 2026"),
    ("2026-12-07T12:00:00+02:00", "luni, 7 decembrie 2026"), ("2026-12-07T23:30:00-05:00", "marți, 8 decembrie 2026"),
    ("2026-12-07T10:00:00", "luni, 7 decembrie 2026"),                    # no zone: UTC
    ("2026-12-07T22:30:00", "marți, 8 decembrie 2026"),
    ("2026-01-02T09:00:00+00:00", "vineri, 2 ianuarie 2026"), ("  2026-12-07T21:35:12Z  ", "luni, 7 decembrie 2026"),
    ("1796342400", "vineri, 4 decembrie 2026"), ("1796342400000", "vineri, 4 decembrie 2026"),
    ("", "—"), ("   ", "—"), ("2026-13-45", "—"), (True, "—"), (False, "—"), ([], "—"), (float("nan"), "—"),
    (float("inf"), "—"), (10 ** 30, "—"),
])
def test_date_ro(value, expected):
    assert date_ro(value) == expected


def test_date_ro_epoch_milliseconds_and_seconds():
    t = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert date_ro(int(t.timestamp())) == "luni, 7 decembrie 2026"
    assert date_ro(int(t.timestamp() * 1000)) == "luni, 7 decembrie 2026"
    assert date_ro(float(t.timestamp())) == "luni, 7 decembrie 2026"
    late = datetime(2026, 12, 7, 22, 30, tzinfo=UTC)
    assert date_ro(int(late.timestamp())) == date_ro(int(late.timestamp() * 1000)) == "marți, 8 decembrie 2026"


def test_date_ro_numpy_epochs():
    # bar timestamps come out of numpy arrays
    assert date_ro(np.int64(1796342400)) == "vineri, 4 decembrie 2026"
    assert date_ro(np.int64(1796342400000)) == "vineri, 4 decembrie 2026"
    assert date_ro(np.float64(1796342400.0)) == "vineri, 4 decembrie 2026"
    assert date_ro(np.array([1796342400], dtype="int64")[0]) == "vineri, 4 decembrie 2026"
    assert date_ro(np.float64("nan")) == "—"


def test_date_ro_epochs_work_the_same_on_every_operating_system():
    # datetime.fromtimestamp refuses values before 1970 and after the year 3000 on Windows; plain arithmetic does not
    assert date_ro(-43200) == "miercuri, 31 decembrie 1969"
    assert date_ro(0) == "joi, 1 ianuarie 1970"
    assert date_ro(-86400 * 365 * 100) == "marți, 25 ianuarie 1870"                          # a century before the epoch
    assert date_ro(99999999999) == "miercuri, 16 noiembrie 5138"                              # the largest second-valued epoch
    assert date_ro("99999999999") == "miercuri, 16 noiembrie 5138"
    assert date_ro(-62135596800 + 43200) == "luni, 1 ianuarie 1"                              # year 1, at noon UTC (a Monday)
    assert date_ro(-43200.5) == "miercuri, 31 decembrie 1969"


def test_date_ro_never_raises_at_the_ends_of_the_calendar():
    # 9999-12-31 23:59:59 UTC is 253402300799 seconds, so as a number it is written in milliseconds; in Bucharest it is
    # already year 10000, which a datetime cannot hold
    assert date_ro(253402300799000) == "—"
    assert date_ro(datetime.max) == "—" and date_ro(datetime.max.replace(tzinfo=UTC)) == "—"
    assert date_ro(253402300799000 - 86400000) == "vineri, 31 decembrie 9999"                # the last day that fits
    assert date_ro("9999-12-31T21:59:59Z") == "vineri, 31 decembrie 9999"                    # 23:59:59 in Bucharest
    assert date_ro("9999-12-31T22:00:00Z") == "—"                                             # midnight: year 10000
    assert date_ro(datetime.min) == "luni, 1 ianuarie 1"
    for beyond in (3e14, -1e14, 1e17, -1e17, 10 ** 30, -(10 ** 30), 2 ** 70):
        assert date_ro(beyond) == "—", beyond
    # pandas' own limits (checked against format.js): the very last hours of its range have a Bucharest clock that pandas
    # cannot write down, which is an em dash here, but never an error
    assert date_ro(pd.Timestamp.max) in ("—", "sâmbătă, 12 aprilie 2262")
    assert date_ro(pd.Timestamp.max - pd.Timedelta(days=1)) == "vineri, 11 aprilie 2262"
    assert date_ro(pd.Timestamp.min) == "marți, 21 septembrie 1677"


def test_date_ro_datetimes():
    assert date_ro(datetime(2026, 12, 7, 21, 35, 12, tzinfo=UTC)) == "luni, 7 decembrie 2026"
    assert date_ro(datetime(2026, 12, 7, 22, 30, tzinfo=UTC)) == "marți, 8 decembrie 2026"
    assert date_ro(datetime(2026, 12, 7, 21, 35)) == "luni, 7 decembrie 2026"                 # naive means UTC
    assert date_ro(datetime(2026, 12, 7, 22, 30)) == "marți, 8 decembrie 2026"
    new_york = datetime(2026, 12, 7, 17, 30, tzinfo=ZoneInfo("America/New_York"))             # 22:30 UTC
    assert date_ro(new_york) == "marți, 8 decembrie 2026"
    bucharest = datetime(2026, 12, 7, 23, 59, tzinfo=ZoneInfo("Europe/Bucharest"))
    assert date_ro(bucharest) == "luni, 7 decembrie 2026"
    assert date_ro(datetime(2026, 12, 8, 0, 0, tzinfo=ZoneInfo("Europe/Bucharest"))) == "marți, 8 decembrie 2026"


def test_date_ro_plain_dates_are_calendar_dates():
    assert date_ro(date(2026, 12, 4)) == "vineri, 4 decembrie 2026"
    assert date_ro(date(2026, 1, 1)) == "joi, 1 ianuarie 2026"


def test_date_ro_pandas_timestamps():
    assert date_ro(pd.Timestamp("2026-12-07 22:30", tz="UTC")) == "marți, 8 decembrie 2026"
    assert date_ro(pd.Timestamp("2026-12-07 21:30")) == "luni, 7 decembrie 2026"             # naive means UTC
    assert date_ro(pd.NaT) == "—"
    assert date_ro(np.datetime64("2026-12-07")) == "—"                                        # not supported, not a crash


def test_date_ro_follows_the_daylight_saving_switches():
    # Bucharest goes to UTC+3 on Sunday 2026-03-29 at 03:00 and back to UTC+2 on Sunday 2026-10-25 at 04:00
    assert date_ro("2026-03-28T21:59:59Z") == "sâmbătă, 28 martie 2026"             # 23:59:59 (UTC+2)
    assert date_ro("2026-03-28T22:00:00Z") == "duminică, 29 martie 2026"            # 00:00 (UTC+2)
    assert date_ro("2026-03-29T20:59:59Z") == "duminică, 29 martie 2026"            # 23:59:59 (UTC+3)
    assert date_ro("2026-03-29T21:00:00Z") == "luni, 30 martie 2026"                # 00:00 (UTC+3)
    assert date_ro("2026-10-24T20:59:59Z") == "sâmbătă, 24 octombrie 2026"          # 23:59:59 (UTC+3)
    assert date_ro("2026-10-24T21:00:00Z") == "duminică, 25 octombrie 2026"
    assert date_ro("2026-10-25T21:59:59Z") == "duminică, 25 octombrie 2026"         # 23:59:59 (UTC+2)
    assert date_ro("2026-10-25T22:00:00Z") == "luni, 26 octombrie 2026"


def test_every_weekday_and_month_has_its_romanian_name():
    week = [date_ro(datetime(2026, 12, 7 + i, 12, tzinfo=UTC)).split(",")[0] for i in range(7)]      # Monday first
    assert week == ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"]
    months = [date_ro(datetime(2026, m, 15, 12, tzinfo=UTC)).split()[2] for m in range(1, 13)]
    assert months == ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
                      "septembrie", "octombrie", "noiembrie", "decembrie"]


def test_date_ro_day_is_not_zero_padded_and_year_is_four_digits():
    assert date_ro("2026-03-01T12:00:00Z") == "duminică, 1 martie 2026"
    assert date_ro("2026-03-09T12:00:00Z") == "luni, 9 martie 2026"
    assert date_ro("2026-03-31T12:00:00Z") == "marți, 31 martie 2026"


def test_a_sequence_of_days_never_skips_or_repeats():
    start = datetime(2026, 1, 1, 12, tzinfo=UTC)
    names = [date_ro(start + timedelta(days=i)) for i in range(365)]
    assert len(set(names)) == 365 and names[0] == "joi, 1 ianuarie 2026" and names[-1] == "joi, 31 decembrie 2026"
