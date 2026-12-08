"""Position advice v3 (trader.positions), the Python port of web/lib/positions.js, which stays the source of truth.

* the shared fixture engine/tests/fixtures/position_cases.json, case by case, reason_ro included;
* the unit tests of web/tests/positions.test.mjs, ported;
* the decisions of the v3 amendment (docs/superpowers/plans/2026-12-07-m2-web-app.md);
* what the radar relies on: the advice is pure, fast and never raises;
* a differential run: node executes the real positions.js (positions_oracle.mjs) on the fixture cases, the same without
  a stop, and a few hundred random positions, and every result must match, numbers to 1e-9 and texts exactly. Skipped
  when node is not installed, except in CI, where that fails.
"""
from __future__ import annotations

import copy
import json
import math
import random
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from conftest import require_node
from trader import positions
from trader.positions import (ACTIONS, advice_explain, advise_position, default_stop, fmt_price, position_t1,
                              price_decimals, round_price)

HERE = Path(__file__).parent
CASES = json.loads((HERE / "fixtures" / "position_cases.json").read_text(encoding="utf-8"))
ORACLE = HERE / "positions_oracle.mjs"
UI_KB = json.loads((HERE.parent / "trader" / "knowledge" / "ui.json").read_text(encoding="utf-8"))["position_actions"]
CONTRACT = {"action", "stop_now", "stop_suggested", "target", "pl_abs", "pl_pct", "reason_ro"}
SNAKE = {"stopNow": "stop_now", "stopSuggested": "stop_suggested", "plAbs": "pl_abs", "plPct": "pl_pct"}
DAY = 86_400
T0 = 1_795_996_800                       # 2026-11-30 00:00 UTC, the first bar of the fixture

# ui.json position_actions as web/tests/positions.test.mjs pins them: the general explanation of each action
KB = {
    "PĂSTREAZĂ": "Nimic important nu s-a schimbat. Lasă poziția să lucreze și păstrează stop-ul din plan.",
    "MUTĂ STOP-UL": "Prețul a urcat destul cât să poți ridica stop-ul la nivelul indicat.",
    "IA PROFIT PARȚIAL": "Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate, și mută stop-ul "
                         "la prețul de intrare, ca restul să nu mai poată ajunge pe pierdere.",
    "IEȘI": "Prețul a atins stop-ul sau semnalele s-au întors clar în jos.",
}
LOSS = ("Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: o pierdere mică, acceptată la timp, face "
        "parte din plan.")
GAIN = ("Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: stop-ul își face treaba și păstrează ce ai "
        "câștigat.")
TURNED = "Analiza zilnică s-a întors pe VINDE. Vinde poziția acum, fără să aștepți o revenire."
RAISED = ("Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate. Stop-ul e deja la prețul de "
          "intrare sau mai sus: lasă-l unde e, ca restul să nu mai poată ajunge pe pierdere.")
SOL = {"class": "crypto", "atr": 5.9, "last": 95, "bars": {"t": [1795996800, 1796083200], "c": [92, 95]},
       "levels": {"zones": []}, "advice": {"verdict": "FĂRĂ ANALIZĂ", "confidence": ""}}


def by_name(part: str) -> dict:
    return next(c for c in CASES if part in c["name"])


def near(got, want) -> bool:
    """The `near` of the JS tests: a number within 1e-9."""
    return isinstance(got, float) and abs(got - want) < 1e-9


# ------------------------------------------------------------------------------------------ the shared fixture

def test_the_fixture_reaches_every_action_and_pins_every_reason():
    assert len(CASES) == 27
    assert {c["expect"]["action"] for c in CASES} == set(ACTIONS)
    assert all(isinstance(c["expect"]["reason_ro"], str) for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_fixture_case(case):
    got = advise_position(case["pos"], case["inst"])
    assert got is not None
    for key, want in case["expect"].items():
        name = SNAKE.get(key, key)
        if isinstance(want, (int, float)):
            assert near(got[name], want), f"{name}: got {got[name]!r}, want {want!r}"
        else:
            assert got[name] == want, name


# ------------------------------------------------------------------------------------------ the JS tests, ported

def test_actions_most_urgent_first():
    assert ACTIONS == ("IEȘI", "IA PROFIT PARȚIAL", "MUTĂ STOP-UL", "PĂSTREAZĂ")


def test_advice_has_exactly_the_contract_keys():
    assert set(advise_position(CASES[0]["pos"], CASES[0]["inst"])) == CONTRACT


def test_prices_in_reasons_use_the_thousands_dot():
    pos = {"symbol": "ASML.AS", "entry": 1200, "qty": 1, "date": "2026-12-01", "stop": 1120, "t1": 1360}
    inst = {"atr": 40, "last": 1300, "bars": {"t": [1796083200], "c": [1300]}, "levels": {"zones": []},
            "advice": {"verdict": "CUMPĂRĂ", "confidence": "medie"}}
    got = advise_position(pos, inst)                                     # trail 1300 - 100 = 1200 (cap 1280)
    assert got["action"] == "MUTĂ STOP-UL"
    assert got["reason_ro"] == "Mută stop-ul la 1.200,00."


def test_a_hit_stop_wins_over_a_vinde_flip():
    c = by_name("touched exactly")
    got = advise_position(c["pos"], {**c["inst"], "advice": {"verdict": "VINDE", "confidence": "ridicată"}})
    assert (got["action"], got["reason_ro"]) == ("IEȘI", "Prețul a atins stop-ul de la 48,00.")


def test_a_vinde_flip_wins_over_a_reached_t1():
    c = by_name("t1 reached")
    got = advise_position(c["pos"], {**c["inst"], "advice": {"verdict": "VINDE", "confidence": "medie"}})
    assert (got["action"], got["reason_ro"]) == ("IEȘI", "Analiza s-a întors: VINDE.")


def test_vinde_without_a_confidence_level_is_not_an_exit_and_its_text_does_not_call_the_confidence_low():
    c = by_name("VINDE without a confidence level")
    unknown = "Analiza arată VINDE, dar fără un nivel de încredere: încă nu e semnal de ieșire."
    for advice in ({"verdict": "VINDE", "confidence": ""}, {"verdict": "VINDE", "confidence": None},
                   {"verdict": "VINDE"}, {"verdict": "VINDE", "confidence": "foarte mare"},
                   {"verdict": "VINDE", "confidence": 5}):
        got = advise_position(c["pos"], {**c["inst"], "advice": advice})
        assert (got["action"], got["reason_ro"]) == ("PĂSTREAZĂ", f"{unknown} Păstrează stop-ul la 96,00."), advice
    no_stop = advise_position({**c["pos"], "stop": None}, {**c["inst"], "atr": None, "advice": {"verdict": "VINDE"}})
    assert no_stop["reason_ro"] == f"{unknown} Pune un stop-loss la XTB și adaugă-l aici."
    # only a low confidence is called low
    low = advise_position(c["pos"], {**c["inst"], "advice": {"verdict": "VINDE", "confidence": "scăzută"}})
    assert low["reason_ro"] == ("Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. Păstrează "
                                "stop-ul la 96,00.")


def test_missing_advice_or_levels_do_not_break_the_rules():
    c = by_name("3xATR above the stop")
    got = advise_position(c["pos"], {"atr": c["inst"]["atr"], "last": c["inst"]["last"], "bars": c["inst"]["bars"]})
    assert got["action"] == "MUTĂ STOP-UL"
    assert near(got["target"], 112)                                      # the stored t1 is the target


def test_the_suggested_stop_is_never_below_the_current_stop_and_a_move_stays_below_the_price():
    for c in CASES:
        got = advise_position(c["pos"], c["inst"])
        if got["stop_suggested"] is None:
            continue
        stop_now = 0.0 if got["stop_now"] is None else got["stop_now"]          # JS compares a null stop as 0
        assert got["stop_suggested"] >= stop_now, c["name"]
        if got["action"] == "MUTĂ STOP-UL":
            assert got["stop_suggested"] < c["inst"]["last"], c["name"]


def test_a_moved_forex_stop_keeps_4_decimals_stays_below_the_price_and_does_not_flip_to_iesi():
    c = by_name("forex with a class")
    got = advise_position(c["pos"], c["inst"])
    assert got["stop_suggested"] == 1.086
    after = advise_position({**c["pos"], "stop": got["stop_suggested"]}, c["inst"])
    assert after["action"] != "IEȘI"
    assert after["reason_ro"] == "Planul e valabil. Stop la 1,0860."


def test_unusable_inputs_give_none_instead_of_a_misleading_action():
    c = CASES[0]
    assert advise_position(c["pos"], None) is None
    assert advise_position(None, c["inst"]) is None
    for last in (None, 0):
        assert advise_position(c["pos"], {**c["inst"], "last": last}) is None
    for entry in (None, 0):
        assert advise_position({**c["pos"], "entry": entry}, c["inst"]) is None
    # an instrument without a last price at all (not in the scan yet, a failed fetch): None, as positions.js gives null.
    # "FĂRĂ ANALIZĂ" is a verdict, never an action; the radar skips the position and the app shows "lipsesc datele"
    pos = {"symbol": "X", "entry": 100, "qty": 1, "stop": 96, "t1": 108}
    assert advise_position(pos, {"class": "stock_us", "atr": 2}) is None
    assert advise_position(pos, {}) is None
    assert "FĂRĂ ANALIZĂ" not in ACTIONS
    # a missing quantity still gets an action; only the absolute P/L is unknown
    got = advise_position({**c["pos"], "qty": None}, c["inst"])
    assert got["action"] == "PĂSTREAZĂ" and got["pl_abs"] is None and near(got["pl_pct"], 1)


def test_position_t1_the_plan_first_then_the_lowest_zone_from_entry_plus_r0_then_entry_plus_2r0():
    zones = [{"lo": 103, "hi": 104}, {"lo": 106, "hi": 107}, {"lo": 112, "hi": 113}]
    assert position_t1(entry=100, stop=96, zones=zones, plan_t1=110) == 110
    assert position_t1(entry=100, stop=96, zones=zones, plan_t1=99) == 106       # a plan t1 below the entry is ignored
    assert position_t1(entry=100, stop=96, zones=zones) == 106                   # 103 < 100 + 4
    assert position_t1(entry=100, stop=94, zones=zones) == 106                   # lo >= 106 (inclusive)
    assert position_t1(entry=100, stop=96, zones=[{"lo": 101, "hi": 102}]) == 108    # no zone far enough: 2R0
    assert position_t1(entry=100, stop=96, zones=[]) == 108


def test_position_t1_without_r0_the_lowest_zone_above_the_entry_or_none():
    zones = [{"lo": 99, "hi": 100.5}, {"lo": 103, "hi": 104}]
    assert position_t1(entry=100, stop=None, zones=zones) == 103
    assert position_t1(entry=100, stop=100, zones=zones) == 103
    assert position_t1(entry=100, stop=101, zones=[]) is None
    assert position_t1(entry=None, stop=96, zones=zones) is None
    assert position_t1() is None


def test_partial_profit_needs_a_stored_t1_and_a_moved_stop_does_not_change_it():
    c = by_name("t1 reached")
    assert advise_position({**c["pos"], "t1": None}, c["inst"])["action"] == "MUTĂ STOP-UL"
    assert advise_position({**c["pos"], "stop": 99}, c["inst"])["action"] == "IA PROFIT PARȚIAL"


def test_partial_profit_never_asks_to_lower_a_stop_already_at_or_above_the_entry():
    c = by_name("t1 reached")
    assert advise_position({**c["pos"], "stop": 99}, c["inst"])["reason_ro"].endswith(
        "mută stop-ul la prețul de intrare.")
    for stop in (100, 103):
        got = advise_position({**c["pos"], "stop": stop}, c["inst"])
        assert got["action"] == "IA PROFIT PARȚIAL"
        assert "prețul de intrare" not in got["reason_ro"]
        assert got["reason_ro"].endswith(f"vinde jumătate. Păstrează stop-ul la {stop},00.")


def test_advice_explain_a_partial_profit_with_the_stop_at_or_above_the_entry_says_to_leave_the_stop():
    for stop in (75, 70):
        pos = {"symbol": "SOL-USD", "entry": 70, "qty": 2, "date": "2026-11-01", "stop": stop, "t1": 90}
        adv = advise_position(pos, SOL)
        assert adv["action"] == "IA PROFIT PARȚIAL"
        assert adv["reason_ro"] == f"Ținta de la 90,00 a fost atinsă: vinde jumătate. Păstrează stop-ul la {stop},00."
        text = advice_explain(adv, pos["entry"], SOL["last"], KB)
        assert text == RAISED and "mută stop-ul" not in text
    # stop still under the entry: the kb text (move the stop up to the entry) is right
    low = {"symbol": "SOL-USD", "entry": 70, "qty": 2, "date": "2026-11-01", "stop": 65, "t1": 90}
    assert advice_explain(advise_position(low, SOL), 70, SOL["last"], KB) == KB["IA PROFIT PARȚIAL"]


def test_advice_explain_an_exit_says_why():
    at_stop = {"symbol": "SOL-USD", "entry": 100, "qty": 1, "date": "2026-11-01", "stop": 96, "t1": 120}
    assert advice_explain(advise_position(at_stop, SOL), 100, SOL["last"], KB) == LOSS
    raised = {"symbol": "SOL-USD", "entry": 80, "qty": 1, "date": "2026-11-01", "stop": 96, "t1": 120}
    assert advice_explain(advise_position(raised, SOL), 80, SOL["last"], KB) == GAIN
    sell = {**SOL, "advice": {"verdict": "VINDE", "confidence": "medie"}}
    pos = {"symbol": "SOL-USD", "entry": 80, "qty": 1, "date": "2026-11-01", "stop": 70, "t1": 120}
    assert advice_explain(advise_position(pos, sell), 80, sell["last"], KB) == TURNED


def test_advice_explain_other_actions_use_the_kb_text_and_nothing_without_advice_or_kb():
    pos = {"symbol": "SOL-USD", "entry": 90, "qty": 1, "date": "2026-11-01", "stop": 80, "t1": 120}
    keep = advise_position(pos, SOL)
    assert keep["action"] == "PĂSTREAZĂ"
    assert advice_explain(keep, 90, SOL["last"], KB) == KB["PĂSTREAZĂ"]
    assert advice_explain(keep, 90, SOL["last"], {}) is None
    assert advice_explain(keep, 90, SOL["last"], None) is None
    assert advice_explain(None, 90, SOL["last"], KB) is None


def test_price_decimals_and_fmt_price_follow_the_class():
    # forex: 4 decimals below 20; other classes: 2 from 1 up and 4 significant digits below 1; no class: magnitude
    assert fmt_price(1.086, "forex") == "1,0860"
    assert fmt_price(151.236, "forex") == "151,24"
    assert fmt_price(138.4, "stock_us") == "138,40"
    assert fmt_price(0.5, "crypto") == "0,5000"
    assert fmt_price(0.012345, "crypto") == "0,01235"
    assert fmt_price(0.0000123456, "crypto") == "0,000012"
    assert fmt_price(1234.5, "stock_eu") == "1.234,50"
    assert fmt_price(0.0123456) == "0,0123"
    assert price_decimals(19.99, "forex") == 4
    assert price_decimals(20, "forex") == 2


def test_round_price_keeps_the_class_precision_nearest_by_default_down_for_stops():
    assert round_price(1.0864, "forex") == 1.0864
    assert round_price(1.08645, "forex") == 1.0865
    assert round_price(1.08649, "forex", "down") == 1.0864
    assert round_price(1.0899, "forex", "down") == 1.0899                  # stays below a 1.0900 price
    assert round_price(151.236, "forex") == 151.24
    assert round_price(102.004, "stock_us") == 102
    assert round_price(102.009, "stock_us", "down") == 102
    assert round_price(108.2 - 5, "stock_us", "down") == 103.2              # float noise does not cost a tick
    assert round_price(0.012345, "crypto") == 0.01235
    assert round_price(0.0123456) == 0.0123
    assert round_price(None) is None


# ------------------------------------------------------------------------------------------ exact boundaries
# The fixture never puts a zone bottom or a plan t1 exactly at the entry, and random prices never land on these values.

def test_a_zone_bottom_or_a_plan_t1_exactly_at_the_entry_is_not_a_target():
    assert position_t1(entry=100, stop=None, zones=[{"lo": 100, "hi": 101}, {"lo": 103, "hi": 104}]) == 103
    assert position_t1(entry=100, stop=96, zones=[], plan_t1=100) == 108
    # a position saved before v3 whose lowest zone starts at the entry: the target is the next zone up, so a price
    # between the two is no reason to sell half at breakeven
    pos = {"symbol": "X", "entry": 103.5, "qty": 1, "date": "2026-12-01", "stop": 101}
    inst = {"atr": 2, "last": 104, "bars": {"t": [T0 + DAY * i for i in range(5)], "c": [100, 101, 102, 103, 104]},
            "levels": {"zones": [{"lo": 103.5, "hi": 104.5}, {"lo": 106, "hi": 107}]},
            "advice": {"verdict": "CUMPĂRĂ", "confidence": "medie"}}
    adv = advise_position(pos, inst)
    assert (adv["action"], adv["target"], adv["reason_ro"]) == ("PĂSTREAZĂ", 106, "Planul e valabil. Stop la 101,00.")


def test_the_precision_steps_at_exactly_1_and_0_01_without_a_class():
    assert price_decimals(1) == 2 and price_decimals(0.01) == 4
    assert fmt_price(1) == "1,00" and fmt_price(0.01) == "0,0100"


def test_a_stop_rounded_down_forgives_float_noise_up_to_1e_7_of_a_tick_and_no_more():
    assert round_price(103.199999995, "stock_us", "down") == 103.19          # 5e-7 of a tick under 103.20
    assert round_price(103.1999999995, "stock_us", "down") == 103.2          # 5e-8 of a tick under: noise


# ------------------------------------------------------------------------------------------ the port's own edges

def test_default_stop_is_two_atr_under_the_entry_and_never_at_or_below_zero():
    assert default_stop(100, 2) == 96
    assert near(default_stop(1, 0.49), 0.02)                              # just above zero
    assert default_stop(1, 0.5) is None                                   # exactly zero
    assert default_stop(1, 0.6) is None                                   # 1 - 2 x 0.6 = -0.2
    for entry, atr in [(None, 2), (0, 2), (100, None), (100, 0), (100, -1), ("100", 2), (True, 2)]:
        assert default_stop(entry, atr) is None


def test_without_a_stored_stop_an_atr_of_half_the_entry_or_more_quotes_no_stop_and_asks_for_one():
    pos = {"symbol": "X", "entry": 1, "qty": 100, "date": "2026-12-01", "stop": None, "t1": 2}
    inst = {"class": "crypto", "atr": 0.6, "last": 1.1, "bars": {"t": [1796083200], "c": [1.1]},
            "levels": {"zones": []}, "advice": {"verdict": "CUMPĂRĂ", "confidence": "medie"}}
    for atr in (0.5, 0.6, 2):
        got = advise_position(pos, {**inst, "atr": atr})
        assert (got["action"], got["stop_now"]) == ("PĂSTREAZĂ", None), atr
        assert got["reason_ro"] == "Planul e valabil. Pune un stop-loss la XTB și adaugă-l aici.", atr
    low = advise_position(pos, {**inst, "advice": {"verdict": "VINDE", "confidence": "scăzută"}})
    assert low["reason_ro"] == ("Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. Pune un "
                                "stop-loss la XTB și adaugă-l aici.")
    # a stored stop is still the stop
    assert advise_position({**pos, "stop": 0.9}, inst)["reason_ro"] == "Planul e valabil. Stop la 0,9000."


def test_price_decimals_does_not_coerce_what_is_not_a_number():
    # a deliberate difference: priceDecimals runs Math.abs first, which reads "0.5", true and [0.5] as numbers
    # (priceDecimals("0.5", "crypto") is 4), although fmtPrice("0.5") is "—" and roundPrice("0.5") is null in the same
    # file. Here anything that is not a finite number gets 2 decimals; the advice only ever asks about numbers.
    for x, cls in [("0.5", "crypto"), (True, "forex"), ([0.5], "crypto"), ("0.001", None), ("1.5", "forex")]:
        assert price_decimals(x, cls) == 2, (x, cls)
    assert fmt_price("0.5") == "—" and round_price("0.5") is None


def test_a_price_one_float_step_under_a_tie_reads_as_in_the_app():
    # 24.65 - 2 x 0.9275 is 22.794999999999998 in binary, written for 22.795. The app rounds the shifted value as a
    # double and shows "22,80"; rounding the decimal text exactly would say "22,79". The owner must read one number.
    assert fmt_price(22.794999999999998, "stock_us") == "22,80"
    assert fmt_price(444.84499999999997, "stock_us") == "444,85"
    pos = {"symbol": "X", "entry": 24.65, "qty": 1, "date": "2026-12-01", "stop": None, "t1": 30}
    inst = {"atr": 0.9275, "last": 25, "bars": {"t": [1796083200], "c": [25]}, "levels": {"zones": []},
            "advice": {"verdict": "CUMPĂRĂ", "confidence": "medie"}}
    assert advise_position(pos, inst)["reason_ro"] == "Planul e valabil. Stop la 22,80."


def test_a_tie_just_above_1e_6_rounds_on_the_decimal_text_as_in_js():
    # 3.5e-6 is a little under 0.0000035 in binary; JS still writes it as "0.0000035" and rounds that text up
    assert fmt_price(3.5e-6, "crypto") == "0,000004"
    assert round_price(3.5e-6, "crypto") == 0.000004
    assert round_price(3.5e-6, "crypto", "down") == 0.000003


def test_of_two_zones_with_the_same_top_the_first_listed_is_the_support():
    pos = {"symbol": "X", "entry": 100, "qty": 1, "date": "2026-12-01", "stop": 96, "t1": 120}
    inst = {"atr": 2, "last": 106, "bars": {"t": [1796083200], "c": [104]},
            "advice": {"verdict": "CUMPĂRĂ", "confidence": "medie"}}
    first = advise_position(pos, {**inst, "levels": {"zones": [{"lo": 101, "hi": 103}, {"lo": 102, "hi": 103}]}})
    assert (first["stop_suggested"], first["reason_ro"]) == (100.5, "Mută stop-ul la 100,50.")      # 101 - 0.25 x ATR
    swapped = advise_position(pos, {**inst, "levels": {"zones": [{"lo": 102, "hi": 103}, {"lo": 101, "hi": 103}]}})
    assert swapped["stop_suggested"] == 101.5


def test_bars_that_are_not_finite_numbers_do_not_count():
    # a null close, NaN or infinite floats (bars a caller built from a frame without cleaning them) and an integer past
    # the largest double (JSON 1e400 is Infinity in JS) are skipped, as in the app; each would otherwise lift the trail
    c = by_name("3xATR above the stop")
    clean = advise_position(c["pos"], c["inst"])
    assert clean["stop_suggested"] == 102
    times, closes = c["inst"]["bars"]["t"], c["inst"]["bars"]["c"]
    for t, close in [(T0 + DAY, None), (T0 + DAY, math.nan), (T0 + DAY, math.inf), (10 ** 400, 500.0),
                     (math.inf, 500.0), (T0 + DAY, 10 ** 400), (T0 + DAY, True), (T0 + DAY, "500")]:
        bars = {"t": [*times, t], "c": [*closes, close]}
        assert advise_position(c["pos"], {**c["inst"], "bars": bars}) == clean, (t, close)


ARRAY_LIKES = {"numpy": np.array, "numpy object": lambda xs: np.array(xs, dtype=object), "pandas": pd.Series}


def test_bars_and_zones_from_numpy_or_pandas_count_like_lists():
    # the radar builds bars from its frames: an array or a Series must not be dropped without a word, which lowers the
    # suggested stop (here a MUTĂ STOP-UL to 103 would quietly become PĂSTREAZĂ)
    pos = {"symbol": "X", "entry": 100, "qty": 1, "date": "2026-11-30", "stop": 98.5, "t1": 115}
    inst = {"class": "stock_us", "atr": 2, "last": 104}
    t, c = [T0 + DAY * i for i in range(5)], [100, 110, 112, 106, 104]
    want = advise_position(pos, {**inst, "bars": {"t": t, "c": c}})
    assert (want["action"], want["reason_ro"]) == ("MUTĂ STOP-UL", "Mută stop-ul la 103,00.")
    for name, kind in ARRAY_LIKES.items():
        assert advise_position(pos, {**inst, "bars": {"t": kind(t), "c": kind(c)}}) == want, name
    # every fixture case, its bars and zones handed over as arrays or Series
    for case in CASES:
        want = advise_position(case["pos"], case["inst"])
        bars, zones = case["inst"]["bars"], case["inst"]["levels"]["zones"]
        for name, kind in ARRAY_LIKES.items():
            inst = {**case["inst"], "bars": {"t": kind(bars["t"]), "c": kind(bars["c"])},
                    "levels": {"zones": pd.Series(zones, dtype=object) if name == "pandas" else np.array(zones, object)}}
            assert advise_position(case["pos"], inst) == want, (case["name"], name)
    zones = [{"lo": 103, "hi": 104}, {"lo": 106, "hi": 107}]
    for kind in (lambda xs: np.array(xs, dtype=object), lambda xs: pd.Series(xs, dtype=object)):
        assert position_t1(entry=100, stop=96, zones=kind(zones)) == 106


def test_bar_times_have_to_be_epoch_seconds_not_datetimes_or_timedeltas():
    # as in the instrument JSON. A datetime64[ns] array would turn into nanosecond integers (.tolist()), and
    # timedelta64[ns] passes for an integer in numpy: either way every bar, even those before the purchase, would count
    c = by_name("3xATR above the stop")
    closes = c["inst"]["bars"]["c"]
    no_bars = advise_position(c["pos"], {**c["inst"], "bars": None})
    assert no_bars != advise_position(c["pos"], c["inst"])                 # the bars decide this case
    times = pd.to_datetime(c["inst"]["bars"]["t"], unit="s")
    since_epoch = times - pd.Timestamp("1970-01-01")
    for t in (times, times.to_numpy(), times.to_numpy().astype("datetime64[ns]"), since_epoch,
              since_epoch.to_numpy().astype("timedelta64[ns]"), list(since_epoch.to_numpy()),
              list(since_epoch.to_numpy().astype("timedelta64[ns]")), pd.Series(times)):
        assert advise_position(c["pos"], {**c["inst"], "bars": {"t": t, "c": closes}}) == no_bars, repr(t)


def test_a_position_saved_before_v3_is_not_one_whose_partial_was_taken():
    # no "t1" key (saved before v3): the lowest zone above the entry; "t1": null (half already sold): no target
    c = by_name("older position without t1 or stop")
    assert "t1" not in c["pos"]
    assert advise_position(c["pos"], c["inst"])["target"] == 103.5
    assert advise_position({**c["pos"], "t1": None}, c["inst"])["target"] is None


# ------------------------------------------------------------------------------------------ the v3 decisions

def test_partial_profit_fires_when_the_price_is_at_the_stored_t1():
    c = by_name("t1 reached")
    assert advise_position({**c["pos"], "t1": c["inst"]["last"]}, c["inst"])["action"] == "IA PROFIT PARȚIAL"
    assert advise_position({**c["pos"], "t1": 108.51}, c["inst"])["action"] != "IA PROFIT PARȚIAL"


def test_after_selling_half_there_is_no_second_partial_and_the_stop_never_drops():
    # "Am vândut jumătate" (the Poziții view) saves stop = max(stop, entry) and t1 = null
    rng = random.Random(7)
    seen = 0
    for _ in range(1500):
        pos, inst = _random_position(rng)
        adv = advise_position(pos, inst)
        if adv is None or adv["action"] != "IA PROFIT PARȚIAL":
            continue
        seen += 1
        entry = float(pos["entry"])
        stop = adv["stop_now"] if adv["stop_now"] is not None and adv["stop_now"] >= entry else entry
        after = advise_position({**pos, "stop": stop, "t1": None}, inst)
        assert after["action"] != "IA PROFIT PARȚIAL" and after["target"] is None
        assert after["stop_now"] == stop >= entry
        assert after["stop_suggested"] is None or after["stop_suggested"] >= stop
    assert seen >= 30


def test_non_tradable_instruments_get_the_same_advice_and_never_a_buy():
    for c in CASES:
        plain = advise_position(c["pos"], c["inst"])
        for tradable in (False, True):
            assert advise_position(c["pos"], {**c["inst"], "tradable": tradable}) == plain
        assert plain["action"] in ACTIONS and "cumpăr" not in plain["reason_ro"].lower()


def test_staleness_is_left_to_the_caller_as_in_the_app():
    # the app's view warns about an instrument file older than the daily analysis and hides the quick action;
    # advisePosition itself reads only the data it is given, and so does the port
    c = by_name("3xATR above the stop")
    old = {**c["inst"], "generated_at": "2026-11-01T21:30:00Z"}
    assert advise_position(c["pos"], old) == advise_position(c["pos"], c["inst"])


# ------------------------------------------------------------------------------------------ what the radar relies on

WEIRD = [None, True, False, 0, -1, -0.0, 1e308, -1e308, 5e-324, math.nan, math.inf, -math.inf, "", "abc", "96", [],
         [1, 2], {}, {"lo": 1}, (1,), 10 ** 400, np.float64(1.5), np.float64("nan"), np.int64(3), pd.NA, object(),
         # numpy registers timedelta64 as an integer: float() refuses most units and reads nanoseconds as a count
         np.timedelta64(5, "s"), np.timedelta64("NaT", "s"), np.timedelta64(5, "ns"), np.datetime64("2026-12-01"),
         np.array([1.5, 2.5]), pd.Series([1.5]), pd.Timestamp("2026-12-01")]


def _mangle(rng: random.Random, x):
    """x with some values, at any depth, swapped for odd ones, and some keys dropped."""
    if rng.random() < 0.12:
        return rng.choice(WEIRD)
    if isinstance(x, dict):
        return {k: _mangle(rng, v) for k, v in x.items() if rng.random() > 0.05}
    if isinstance(x, list):
        return [_mangle(rng, v) for v in x]
    return x


def test_malformed_input_never_raises():
    rng = random.Random(11)
    actions = set()
    for i in range(3000):
        case = CASES[i % len(CASES)]
        adv = advise_position(_mangle(rng, case["pos"]), _mangle(rng, case["inst"]))
        if adv is not None:
            assert set(adv) == CONTRACT and adv["action"] in ACTIONS and isinstance(adv["reason_ro"], str)
        actions.add(adv and adv["action"])
        text = advice_explain(adv, rng.choice([*WEIRD, 100]), rng.choice([*WEIRD, 95]),
                              rng.choice([KB, None, "x", {}, {"IEȘI": 5}]))
        assert text is None or isinstance(text, str)
    assert actions == {None, *ACTIONS}


@pytest.mark.parametrize("x", WEIRD)
def test_the_helpers_never_raise(x):
    for cls in (None, "forex", "crypto", x):
        assert isinstance(price_decimals(x, cls), int)
        assert isinstance(fmt_price(x, cls), str)
        for mode in ("nearest", "down"):
            r = round_price(x, cls, mode)
            assert r is None or isinstance(r, float)
    assert default_stop(x, 2) is None or default_stop(x, 2) == x - 4
    default_stop(100, x)
    position_t1(entry=x, stop=x, zones=x, plan_t1=x)
    position_t1(entry=100, stop=x, zones=[x, {"lo": x, "hi": x}, {"lo": 101, "hi": x}], plan_t1=x)
    advice_explain(x, x, x, x)


def test_the_advice_is_pure():
    for c in CASES:
        pos, inst = copy.deepcopy(c["pos"]), copy.deepcopy(c["inst"])
        first = advise_position(pos, inst)
        assert (pos, inst) == (c["pos"], c["inst"])
        assert advise_position(pos, inst) == first
        advice_explain(first, pos["entry"], inst["last"], UI_KB)
        assert first == advise_position(pos, inst)


def test_fast_enough_for_the_radar():
    # the radar advises every held position each 15 minutes, on instrument files with 400 daily bars and their zones
    c = by_name("3xATR above the stop")
    n = 400
    bars = {"t": [T0 - DAY * (n - 1 - i) for i in range(n)],
            "c": [round(100 + 5 * math.sin(i / 9), 2) for i in range(n)]}
    zones = [{"lo": 80 + 2 * i, "hi": 81 + 2 * i, "touches": 3, "kind": "S"} for i in range(20)]
    inst = {**c["inst"], "bars": bars, "levels": {"zones": zones}}
    pos = {**c["pos"], "date": _iso(T0 - DAY * n)}                     # bought before the first bar: all 400 count
    assert advise_position(pos, inst) is not None
    rounds = []
    for _ in range(20):                                       # the best round counts: a busy machine slows only some
        start = time.perf_counter()
        for _ in range(50):
            advise_position(pos, inst)
        rounds.append((time.perf_counter() - start) / 50)
    assert min(rounds) < 1e-3, f"{min(rounds) * 1e6:.0f} µs per call"


def test_romanian_text_uses_comma_below_letters():
    # ș and ț with a comma below (U+0219, U+021B), never the cedilla forms (U+015F, U+0163)
    text = Path(positions.__file__).read_text(encoding="utf-8")
    cedilla = "".join(chr(code) for code in (0x15F, 0x163, 0x15E, 0x162))
    assert not any(ch in text for ch in cedilla)


# ------------------------------------------------------------------------------------------ the real positions.js

MISSING = object()                       # a key left out (a position saved before v3 has no "t1")
CLASSES = [None, "", "stock_us", "stock_eu", "stock_ro", "etf", "index", "commodity", "forex", "crypto"]
ODD_CLASSES = [0, False, [], {}, "FOREX"]          # JSON a class could hold by mistake: the "any other class" rule
# ties, class boundaries, float noise, and the edges of JS's exponent notation (below 1e-6, from 1e21)
EDGE_PRICES = [0, -0.0, 1e-7, 5e-7, 9.9e-7, 1e-6, 1.5e-6, 2.5e-6, 3.5e-6, 4.5e-6, 5.5e-6, 6.5e-6, 7.5e-6, 8.5e-6,
               9.5e-6, 1.23456e-5, 0.0005, 0.001, 0.01, 0.012345, 0.0123456, 0.1, 0.5, 0.99999, 1, 1.005, 1.0864,
               1.08645, 1.08649, 1.0899, 2.675, 19.99, 19.99995, 20, 102.004, 102.009, 108.2 - 5, 22.794999999999998,
               444.84499999999997, 1234.5, 151.236, 99999.995, -1.005, -0.0001, -96.5]
# rounding gives NaN in JS from about 1e19; not written with fmtPrice, since format.js writes these with an exponent
# ("1e+21") where trader.fmt writes every digit (a documented trader.fmt difference)
HUGE_PRICES = [1e19, 5e19, 1e20, 5e20, 1e21, 1e22, 1e300, -1e21]
# a piece of every text advisePosition can write; the random positions must reach them all
BRANCHES = [
    "Prețul a coborât sub stop-ul de la ", "Prețul a atins stop-ul de la ", "Analiza s-a întors: VINDE.",
    "a fost atinsă: vinde jumătate. Păstrează stop-ul la ",
    "a fost atinsă: vinde jumătate și mută stop-ul la prețul de intrare.", "Mută stop-ul la ",
    "Nu există analiză nouă pentru acest instrument. Păstrează stop-ul la ",
    "Nu există analiză nouă pentru acest instrument. Pune un stop-loss la XTB și adaugă-l aici.",
    "dar cu încredere scăzută: încă nu e semnal de ieșire. Păstrează stop-ul la ",
    "dar cu încredere scăzută: încă nu e semnal de ieșire. Pune un stop-loss la XTB și adaugă-l aici.",
    "dar fără un nivel de încredere: încă nu e semnal de ieșire. Păstrează stop-ul la ",
    "dar fără un nivel de încredere: încă nu e semnal de ieșire. Pune un stop-loss la XTB și adaugă-l aici.",
    "Planul e valabil. Stop la ", "Planul e valabil. Pune un stop-loss la XTB și adaugă-l aici.",
]


def _sig(x: float, digits: int = 6) -> float:
    """x with `digits` significant digits, like the prices the engine writes."""
    return float(f"{x:.{digits}g}")


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def _present(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not MISSING}


def _random_position(rng: random.Random) -> tuple:
    """A held position and its instrument file: prices of every size and class, with the gaps and oddities real data
    has mixed in (no stop or t1, no ATR, null closes, bad dates, malformed zones, missing analysis)."""
    entry = _sig(rng.choice([0.0004, 0.03, 0.6, 1.1, 8, 45, 180, 1300, 42000]) * rng.uniform(0.7, 1.4),
                 rng.choice([3, 4, 5, 6]))
    # now and then an ATR of half the entry or more (a wild coin), which leaves no default stop
    atr = _sig(entry * (rng.uniform(0.003, 0.08) if rng.random() < 0.9 else rng.uniform(0.5, 1.2)),
               rng.choice([2, 3, 4, 6]))
    last = _sig(entry * (1 + rng.uniform(-0.15, 0.25)))
    stop = rng.choice([_sig(entry - rng.uniform(0.5, 3) * atr), _sig(entry - rng.uniform(0.5, 3) * atr),
                       entry - 2 * atr, entry, _sig(entry + rng.uniform(0.1, 2) * atr), last, None, MISSING, "96"])
    t1 = rng.choice([MISSING, None, _sig(entry * rng.uniform(1.01, 1.3)), last, _sig(last * rng.uniform(0.9, 1)),
                     "108"])
    if isinstance(stop, float) and stop < entry and rng.random() < 0.3:
        t1 = entry + 2 * (entry - stop)                                  # the 2R0 target, float noise included
    n = rng.choice([0, 1, 5, 20, 60])
    t = [T0 + DAY * i for i in range(n)]
    c, p = [], entry * rng.uniform(0.9, 1.1)
    for _ in range(n):
        p = max(p + rng.gauss(0, atr), entry / 100)
        c.append(rng.choice([_sig(p)] * 18 + [None, "1"]))
    if n and rng.random() < 0.1:
        c = c[:rng.randrange(n)]                                         # fewer closes than times
    some_day = _iso(rng.choice(t)) if t else "2026-12-01"
    day = rng.choice([some_day, some_day, _iso(T0 - 10 * DAY), _iso(T0 + (n + 3) * DAY), "2026-02-30", "2026-13-01",
                      "2026-1-01", "", "2026-12-01T00:00:00", "2026-12-01\n", "２０２６-１２-０１", "0026-12-01",
                      "0000-12-01", None, MISSING, T0])
    if c and rng.random() < 0.05:                                        # JSON integers past the largest double:
        t[-1] = 10 ** 400                                                # Infinity in JS, so not a number there
        c[rng.randrange(len(c))] = 10 ** 400
    zones = []
    for _ in range(rng.randint(0, 5)):
        lo = _sig(entry * rng.uniform(0.8, 1.3))
        hi = _sig(lo + entry * rng.uniform(0.001, 0.02))
        zones.append({"lo": lo, "hi": hi, "touches": 2, "kind": rng.choice("SR")})
    if zones and rng.random() < 0.3:                                     # a twin: same top, another bottom
        twin = rng.choice(zones)
        zones.insert(rng.randrange(len(zones) + 1), {**twin, "lo": _sig(twin["lo"] * rng.uniform(0.98, 0.999))})
    if rng.random() < 0.15:
        zones.append(rng.choice([{"lo": None, "hi": entry}, {"lo": "1", "hi": 2}, None, "zone", {},
                                 {"lo": last, "hi": last}]))
    advice = {"verdict": rng.choice(["CUMPĂRĂ", "AȘTEAPTĂ", "VINDE", "VINDE", "FĂRĂ ANALIZĂ", None, "vinde"]),
              "confidence": rng.choice(["ridicată", "medie", "scăzută", "", None])}
    pos = _present({
        "symbol": "X", "date": day, "stop": stop, "t1": t1,
        "entry": rng.choice([entry] * 24 + [None, 0, -5, "100", MISSING]),
        "qty": rng.choice([_sig(rng.uniform(0.01, 500), 4), 1, 10_000, None, MISSING, "3", 0]),
    })
    inst = _present({
        "class": rng.choice([*CLASSES, *CLASSES, *ODD_CLASSES, MISSING]),
        "atr": rng.choice([atr] * 20 + [None, 0, -1, "2", MISSING]),
        "last": rng.choice([last] * 24 + [None, 0, MISSING]),
        "bars": rng.choice([{"t": t, "c": c}] * 8 + [None, MISSING, {"t": "x", "c": c}]),
        "levels": rng.choice([{"zones": zones}] * 8 + [None, MISSING, {"zones": "x"}]),
        "advice": rng.choice([advice] * 8 + [None, MISSING]),
        "tradable": rng.choice([True, False, MISSING]),
    })
    if rng.random() < 0.01:
        pos = rng.choice([None, [], "x", 5])
    if rng.random() < 0.01:
        inst = rng.choice([None, [], "x", 5])
    return pos, inst


def _prices(rng: random.Random) -> list[float]:
    xs = list(EDGE_PRICES)
    for _ in range(300):
        a = _sig(10 ** rng.uniform(-5, 5), rng.randint(2, 8))
        b = _sig(a * rng.uniform(0.001, 0.05), rng.randint(2, 6))
        xs += [a, a - 2 * b, a + 2 * (a - b)]          # typed prices, default stops and 2R0 targets, with float noise
    return xs


def _t1_input(rng: random.Random) -> dict:
    entry = rng.choice([_sig(rng.uniform(1, 500))] * 6 + [None, 0])
    base = entry or 100
    zones = [{"lo": _sig(base * rng.uniform(0.95, 1.3)), "hi": _sig(base * 1.31)} for _ in range(rng.randint(0, 4))]
    if rng.random() < 0.2:
        zones.append(rng.choice([{"lo": None, "hi": 1}, "zone", None]))
    return _present({"entry": entry, "zones": rng.choice([zones, zones, None, MISSING]),
                     "stop": rng.choice([_sig(base * rng.uniform(0.9, 0.99)), base, _sig(base * 1.02), None, MISSING]),
                     "planT1": rng.choice([_sig(base * rng.uniform(0.9, 1.3)), None, MISSING])})


def _field(obj, key):
    return obj.get(key) if isinstance(obj, dict) else None


def _py(call: list):
    """One oracle call, run on the port."""
    name, *args = call
    if name == "advisePosition":
        return advise_position(*args)
    if name == "explain":
        pos, inst, kb = args
        return advice_explain(advise_position(pos, inst), _field(pos, "entry"), _field(inst, "last"), kb)
    if name == "positionT1":
        o = args[0]
        return position_t1(entry=o.get("entry"), stop=o.get("stop"), zones=o.get("zones"), plan_t1=o.get("planT1"))
    helpers = {"priceDecimals": price_decimals, "fmtPrice": fmt_price, "roundPrice": round_price,
               "defaultStop": default_stop}
    return helpers[name](*args)


def _same(got, want) -> bool:
    """A port result equals the JS one: texts exactly, numbers within 1e-9 (absolute, as `near` in the JS tests: on a
    large price a whole tick is a difference); NaN and infinities are null in JSON."""
    if isinstance(got, float) and not math.isfinite(got):
        got = None
    if isinstance(want, dict):
        want = {SNAKE.get(k, k): v for k, v in want.items()}
        return isinstance(got, dict) and got.keys() == want.keys() and all(_same(got[k], want[k]) for k in want)
    if want is None or isinstance(want, str):
        return got == want
    return isinstance(got, (int, float)) and not isinstance(got, bool) and abs(got - want) <= 1e-9


def test_the_differential_comparison_is_absolute():
    assert _same(0.1 + 0.2, 0.3) and _same(83_330_000.0, 83_330_000) and _same(None, None) and _same("a", "a")
    assert not _same(83_330_000.05, 83_330_000.0)                       # a relative 1e-9 would let 0.083 through
    assert not _same(1e7 + 0.01, 1e7) and not _same(1.0 + 2e-9, 1.0)
    assert not _same(True, 1) and not _same("1", 1) and not _same(None, 0)
    assert _same({"action": "IEȘI", "stop_now": 96.0}, {"action": "IEȘI", "stopNow": 96})
    assert not _same({"action": "IEȘI", "stop_now": 96.01}, {"action": "IEȘI", "stopNow": 96})


def test_without_node_the_differential_check_fails_in_ci_and_is_skipped_elsewhere(monkeypatch):
    # require_node (conftest.py) guards this check and the one against format.js in test_fmt.py
    def outcome() -> str:                # caught here, so that a skip where a failure is due fails this test
        try:
            require_node()
        except pytest.fail.Exception:
            return "fails"
        except pytest.skip.Exception:
            return "skipped"
        return "runs"

    monkeypatch.setattr(shutil, "which", lambda name: None)
    seen = {}
    for value in ("true", "1", "", "false", None):
        if value is None:
            monkeypatch.delenv("CI", raising=False)
        else:
            monkeypatch.setenv("CI", value)
        seen[value] = outcome()
    assert seen == {"true": "fails", "1": "fails", "": "skipped", "false": "skipped", None: "skipped"}


def test_the_port_matches_web_lib_positions_js():
    node = require_node()
    rng = random.Random(20261208)
    fixture = [(c["pos"], c["inst"]) for c in CASES]
    # each fixture case again without a stop: with no ATR, and with an ATR as large as the entry (no default stop)
    no_stop = [({**pos, "stop": None}, {**inst, "atr": atr}) for pos, inst in fixture for atr in (None, pos["entry"])]
    calls = []
    for pos, inst in fixture + no_stop + [_random_position(rng) for _ in range(600)]:
        kb = rng.choice([UI_KB, UI_KB, KB, {}, None, {"PĂSTREAZĂ": ""}, {"MUTĂ STOP-UL": 5}])
        calls += [["advisePosition", pos, inst], ["explain", pos, inst, kb]]
    for x in _prices(rng):
        cls = rng.choice([*CLASSES, *ODD_CLASSES])
        calls += [["priceDecimals", x, cls], ["fmtPrice", x, cls], ["roundPrice", x, cls, "nearest"],
                  ["roundPrice", x, cls, "down"]]
    for x in HUGE_PRICES:
        calls += [["priceDecimals", x, "stock_us"], ["roundPrice", x, None, "nearest"],
                  ["roundPrice", x, "crypto", "down"]]
    for _ in range(100):
        calls.append(["defaultStop", rng.choice([_sig(rng.uniform(1, 500)), None, 0, -3, "100"]),
                      rng.choice([_sig(rng.uniform(0.01, 20)), _sig(rng.uniform(0.01, 20)), None, 0, -1])])
    calls += [["positionT1", _t1_input(rng)] for _ in range(300)]
    payload = json.dumps(calls, allow_nan=False)
    calls = json.loads(payload)                                          # the port reads exactly what node reads

    done = subprocess.run([node, str(ORACLE)], input=payload, capture_output=True, text=True, encoding="utf-8",
                          timeout=120, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    expected = json.loads(done.stdout)
    assert len(expected) == len(calls)
    got = [_py(call) for call in calls]
    wrong = [(call, g, w) for call, g, w in zip(calls, got, expected) if not _same(g, w)]
    assert not wrong, f"{len(wrong)} of {len(calls)} calls differ from positions.js, the first ones: {wrong[:3]}"

    # the positions went through every rule and every text (those for a VINDE without a stop are rare among the random
    # ones: the fixture cases without a stop reach them)
    advices = [g for call, g in zip(calls, got) if call[0] == "advisePosition"]
    reasons = [a["reason_ro"] for a in advices if a is not None]
    assert not [b for b in BRANCHES if not any(b in r for r in reasons)]
    assert None in advices
    # an ATR but no stop (none stored, and 2 x ATR is not under the entry): the trail still runs, from a stop of 0
    assert any(a["stop_now"] is None and a["stop_suggested"] is not None for a in advices if a is not None)
    explained = {g for call, g in zip(calls, got) if call[0] == "explain"}
    assert {LOSS, GAIN, TURNED, RAISED, None, UI_KB["PĂSTREAZĂ"], UI_KB["MUTĂ STOP-UL"],
            UI_KB["IA PROFIT PARȚIAL"]} <= explained
