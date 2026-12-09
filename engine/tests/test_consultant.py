import itertools
import json
import math
from dataclasses import asdict

import numpy as np
import pytest

from trader import config
from trader.analysis import indicators
from trader.analysis.levels import Zone
from trader.analysis.signals import BY_ID, REGISTRY
from trader.consultant import (AGREE_MIN, BREAKOUT_GROUPS, EMA200_MIN_BARS, RECENT_FAMILIES, Context, Contribution,
                               advise, combine, contributions, make_plan, score_of)
from trader.validation import SignalStats, sentence_ro

CTX = Context(weekly_trend=1, mood="LINIȘTE", liquid=True, tradable=True, earnings_in_days=None,
              events_today=[], news_negative_48h=False, asset_class="stock_us")


def c(fam, val, label="credibil"):
    # the edge that gives this value: only a signal with a positive measured edge votes
    return Contribution(f"s_{fam}_{val}", fam, 1 if val > 0 else -1, val, "x", "y",
                        {"label": label, "edge": abs(val) / config.RELIABILITY[label]})


# ---------------------------------------------------------------------------------- the plan's tests

def test_family_cap_limits_correlated_signals():
    many = [c("momentum", 0.03) for _ in range(5)]
    assert combine(many, Context(**{**CTX.__dict__, "weekly_trend": 0})) == pytest.approx(0.045)


def test_weekly_context_multipliers():
    base = [c("trend", 0.03)]
    with_trend = combine(base, CTX)
    against = combine(base, Context(**{**CTX.__dict__, "weekly_trend": -1}))
    assert with_trend == pytest.approx(0.03 * 1.15)
    assert against == pytest.approx(0.03 * 0.7)


def test_score_mapping():
    assert score_of(0.0) == 50
    assert score_of(10.0) == 100
    assert score_of(-10.0) == 0


def test_score_of_takes_the_scale_given_and_the_configured_one_by_default():
    # a wider scale reads the same total as a weaker signal: 0.02 is 50 + 50 tanh(0.667) = 79 at 0.03, 60 at 0.10
    assert score_of(0.02, 0.03) == 79 and score_of(0.02, 0.10) == 60
    assert score_of(0.02) == score_of(0.02, config.SCORE_SCALE)


def test_plan_invariants():
    sup = Zone(low=95.0, high=97.0, touches=3, last_pos=10)
    res = Zone(low=115.0, high=117.0, touches=2, last_pos=20)
    p = make_plan(100.0, 2.0, sup, res, [res, Zone(130.0, 131.0, 2, 30)], 96.0, "USD")
    assert p.stop < p.entry < p.t1 < p.t2
    assert p.entry - p.stop >= 2.0 - 1e-9 and p.entry - p.stop <= 6.0 + 1e-9
    assert p.rr1 == pytest.approx((p.t1 - p.entry) / (p.entry - p.stop))


def test_no_resistance_targets_2r():
    p = make_plan(100.0, 2.0, None, None, [], None, "USD")
    assert p.stop == pytest.approx(96.0)
    assert p.t1 == pytest.approx(108.0)
    assert any("2R" in n for n in p.notes_ro)


def test_buy_downgraded_when_rr_too_small():
    sup = Zone(low=95.0, high=97.0, touches=3, last_pos=10)
    res = Zone(low=101.0, high=102.0, touches=2, last_pos=20)
    contribs = [c("trend", 0.05), c("momentum", 0.05), c("candles", 0.05)]
    a = advise("X", 100.0, 2.0, contribs, CTX, sup, res, [res], 96.0, "USD")
    assert a.verdict == "AȘTEAPTĂ"
    assert any(f["code"] == "rr" for f in a.risk_flags)


def test_strong_agreement_gives_buy_with_high_confidence():
    contribs = [c("trend", 0.05), c("momentum", 0.04), c("candles", 0.04), c("volume", -0.01, "slab")]
    a = advise("X", 100.0, 2.0, contribs, CTX, Zone(95, 97, 3, 1), Zone(115, 117, 2, 2), [], 96.0, "USD")
    assert a.verdict == "CUMPĂRĂ" and a.confidence == "ridicată"
    assert a.plan is not None and a.rank_value > 0
    assert len(a.reasons_for) == 3 and len(a.reasons_against) == 1


def test_sell_note():
    contribs = [c("trend", -0.05), c("momentum", -0.05), c("structure", -0.05)]
    a = advise("X", 100.0, 2.0, contribs, Context(**{**CTX.__dict__, "weekly_trend": -1}),
               None, None, [], None, "USD")
    assert a.verdict == "VINDE" and "Dacă o ai" in a.sell_note_ro


def test_flags():
    ctx = Context(**{**CTX.__dict__, "earnings_in_days": 3, "liquid": False})
    a = advise("X", 100.0, 8.0, [c("trend", 0.05)], ctx, None, None, [], None, "USD")
    codes = {f["code"] for f in a.risk_flags}
    assert {"earnings", "illiquid", "volatil"} <= codes
    assert a.rank_value == 0


# ---------------------------------------------------------------------------------- helpers

SUP = Zone(95.0, 97.0, 3, 10)
RES = Zone(115.0, 117.0, 2, 20)          # with SUP and a swing low at 96: stop 94.5, risk 5.5, rr1 15 / 5.5 = 2.73
BUY = [c("trend", 0.05), c("momentum", 0.04), c("candles", 0.04)]
SELL = [c("trend", -0.05), c("momentum", -0.05), c("structure", -0.05)]


def ctx_with(**changes):
    return Context(**{**CTX.__dict__, **changes})


def contrib(sid, fam, val, label_ro="x", label="credibil"):
    # a registry signal, with the family and the direction it has there
    assert (BY_ID[sid].family, BY_ID[sid].direction) == (fam, 1 if val > 0 else -1)
    return Contribution(sid, fam, 1 if val > 0 else -1, val, label_ro, "y",
                        {"label": label, "edge": abs(val) / config.RELIABILITY[label]})


def stat(edge, label="credibil", n=40):
    return SignalStats(n=n, n_eff=12.0, win=0.54 + edge, win_raw=0.6, base=0.54, edge=edge, avg_ret=0.01, t=2.5,
                       label=label)


def vote(sid, edge, label="credibil"):
    """The Contribution that contributions() would make for the registry signal `sid` with this edge, built by hand
    so that edges at or under zero can reach combine() and advise() too."""
    sig = BY_ID[sid]
    return Contribution(sid, sig.family, sig.direction, sig.direction * edge * config.RELIABILITY[label] + 0.0,
                        sig.label_ro, "y", asdict(stat(edge, label)))


def buy_advice(contribs=BUY, ctx=CTX, close=100.0, atr=2.0, support=SUP, resistance=RES, zones_above=(),
               swing=96.0):
    return advise("X", close, atr, contribs, ctx, support, resistance, list(zones_above), swing, "USD")


# ---------------------------------------------------------------------------------- contributions

def test_contribution_is_direction_times_edge_times_reliability():
    stats = {"rsi_50_up": stat(0.04), "rsi_50_dn": stat(0.02, "slab"), "bos_up": stat(0.03, "zgomot")}
    out = contributions({"rsi_50_up": 0, "rsi_50_dn": 0, "bos_up": 0}, stats, BY_ID, "Nvidia", n_bars=1000)
    by_id = {x.signal_id: x for x in out}
    assert by_id["rsi_50_up"].value == pytest.approx(0.04)
    assert by_id["rsi_50_dn"].value == pytest.approx(-0.01)       # bearish, slab: -1 * 0.02 * 0.5
    assert by_id["bos_up"].value == pytest.approx(0.0045)         # bullish, zgomot: +1 * 0.03 * 0.15
    up = by_id["rsi_50_up"]
    assert (up.family, up.direction, up.label_ro) == ("momentum", 1, BY_ID["rsi_50_up"].label_ro)
    assert up.stats == asdict(stats["rsi_50_up"])
    assert up.sentence == sentence_ro("Nvidia", up.label_ro, stats["rsi_50_up"], config.PRIMARY_H, 1)


def test_contribution_sentence_uses_the_horizon():
    out = contributions({"macd_up": 0}, {"macd_up": stat(0.03)}, BY_ID, "Nvidia", horizon=5, n_bars=1000)
    assert "peste 5 zile" in out[0].sentence


def test_candles_and_figures_count_on_the_last_two_bars_the_rest_on_the_last():
    active = {"cdl_hammer": 1, "fig_double_bottom_up": 1, "cdl_engulfing_bull": 2, "rsi_50_up": 1, "macd_up": 0}
    stats = {sid: stat(0.03) for sid in active}
    ids = {x.signal_id for x in contributions(active, stats, BY_ID, "X", n_bars=1000)}
    assert ids == {"cdl_hammer", "fig_double_bottom_up", "macd_up"}


def test_signals_without_stats_or_registry_entry_are_left_out():
    active = {"macd_up": 0, "rsi_50_up": 0, "not_a_signal": 0}
    stats = {"macd_up": stat(0.03), "not_a_signal": stat(0.03)}
    assert [x.signal_id for x in contributions(active, stats, BY_ID, "X", n_bars=1000)] == ["macd_up"]


# ---------------------------------------------------------------------------------- only a positive edge votes

@pytest.mark.parametrize("sids, weekly, trend_ro", [
    (("rsi_50_dn", "cdl_doji_gravestone", "bos_dn", "div_macd_bear"), 1, "trend în sus"),
    (("rsi_50_up", "cdl_hammer", "bos_up", "div_macd_bull"), -1, "trend în jos"),
], ids=["bearish_signals_make_no_buy", "bullish_signals_make_no_sell"])
def test_signals_with_a_negative_edge_cast_no_vote(sids, weekly, trend_ro):
    # the smoke run: bearish signals that did worse than usual on the instrument (zgomot, a negative edge) voted up
    # and added up to a CUMPĂRĂ 73 headed by "RSI trece sub 50" and "Doji piatră funerară"
    poor = [vote(sid, edge, "zgomot") for sid, edge in zip(sids, (-0.06, -0.05, -0.04, -0.04))]
    assert all(x.value * x.direction < 0 for x in poor)             # each one a vote the other way, once
    a = buy_advice(poor, ctx_with(weekly_trend=weekly))
    assert (a.verdict, a.score, a.total, a.confidence) == ("AȘTEAPTĂ", 50, 0.0, "scăzută")
    assert a.reasons_for == [] and a.reasons_against == []
    assert a.headline_ro == f"Niciun semnal puternic · {trend_ro}"


def test_signals_with_a_negative_edge_never_show_as_reasons_or_in_the_headline():
    good = [vote("macd_up", 0.02, "zgomot"), vote("rsi_50_up", 0.02, "slab")]            # +0.003, +0.01
    poor = [vote("rsi_50_dn", -0.08, "zgomot"), vote("cdl_doji_gravestone", -0.06, "zgomot"),   # +0.012, +0.009
            vote("cdl_hammer", -0.06, "zgomot")]                                          # -0.009
    a = buy_advice(good + poor)
    # once, this was a CUMPĂRĂ 69 headed by "RSI trece sub 50", with "Ciocan" as a reason against
    assert a.verdict == "AȘTEAPTĂ" and a.total == pytest.approx(0.013 * config.WEEKLY_WITH)
    assert [r.signal_id for r in a.reasons_for] == ["rsi_50_up", "macd_up"] and a.reasons_against == []
    assert a.headline_ro == "RSI trece peste 50 · trend în sus"


def test_a_signal_with_a_positive_edge_votes_as_before():
    # bearish or bullish, credibil or zgomot, however small the edge: it votes direction x edge x reliability
    stats = {"macd_dn": stat(0.04), "rsi_50_dn": stat(0.02, "slab"), "bos_dn": stat(1e-6, "zgomot")}
    out = contributions({sid: 0 for sid in stats}, stats, BY_ID, "X", n_bars=1000)
    assert {x.signal_id: x.value for x in out} == pytest.approx({"macd_dn": -0.04, "rsi_50_dn": -0.01,
                                                                  "bos_dn": -1.5e-7})
    a = advise("X", 100.0, 2.0, out, ctx_with(weekly_trend=-1), None, None, [], None, "USD")
    assert a.total == pytest.approx(-(0.04 + 0.01 + 1.5e-7) * config.WEEKLY_WITH)
    assert a.verdict == "VINDE" and [r.signal_id for r in a.reasons_for] == ["macd_dn", "rsi_50_dn", "bos_dn"]


@pytest.mark.parametrize("junk", [
    vote("rsi_50_dn", -0.3, "zgomot"),           # a negative edge: it would vote +0.045 in a capped family
    vote("cdl_doji_gravestone", -0.3, "zgomot"),  # ... or as a third family, with the top |value|
    Contribution("cdl_hammer", "candles", 1, 0.045, "Ciocan", "y", {"label": "credibil", "edge": 0.0}),
    Contribution("cdl_hammer", "candles", 1, 0.045, "Ciocan", "y", {"label": "credibil", "edge": math.nan}),
    Contribution("cdl_hammer", "candles", 1, 0.045, "Ciocan", "y", {"label": "credibil", "edge": None}),
    Contribution("cdl_hammer", "candles", 1, 0.045, "Ciocan", "y", {"label": "credibil"}),
], ids=["negative_in_a_capped_family", "negative_as_a_third_family", "zero", "nan", "none", "missing"])
def test_a_vote_without_a_positive_edge_changes_nothing(junk):
    # not the total, not a family's cap, not the confidence, not the reasons, not the headline
    base = [vote("macd_up", 0.05), vote("rsi_50_up", 0.04), vote("stoch_up", 0.04)]    # momentum capped at 0.06
    assert combine(base, CTX) == pytest.approx((0.05 + 0.06) * config.WEEKLY_WITH)
    assert combine(base + [junk], CTX) == combine([junk] + base, CTX) == combine(base, CTX)
    alone = buy_advice(base)
    assert alone.verdict == "CUMPĂRĂ" and alone.confidence == "medie"
    assert buy_advice(base + [junk]) == buy_advice([junk] + base) == alone


def test_contributions_leave_out_signals_without_a_positive_edge():
    stats = {"macd_up": stat(0.03), "rsi_50_dn": stat(-0.03, "zgomot"), "bos_up": stat(0.0, "zgomot"),
             "cdl_hammer": stat(math.nan, "zgomot"),
             "fig_tri_asc_up": stat(0.01, "zgomot"), "fig_hs_bottom_up": stat(-0.05, "zgomot")}
    out = contributions({sid: 0 for sid in stats}, stats, BY_ID, "X", n_bars=1000)
    # the inverse head and shoulders would have voted -0.0075 and, as the larger figure, pushed out the triangle
    assert [x.signal_id for x in out] == ["macd_up", "fig_tri_asc_up"]


# ---------------------------------------------------------------------------------- amendment 1: one figure

def test_one_figure_signal_per_direction_with_the_largest_contribution():
    # an inverse head and shoulders and an ascending triangle drawn on the same pivots confirm together
    active = {"fig_hs_bottom_up": 0, "fig_tri_asc_up": 0, "fig_double_bottom_up": 1, "fig_double_top_down": 0}
    stats = {"fig_hs_bottom_up": stat(0.03), "fig_tri_asc_up": stat(0.05), "fig_double_bottom_up": stat(0.02),
             "fig_double_top_down": stat(0.01)}
    out = contributions(active, stats, BY_ID, "X", n_bars=1000)
    assert sorted(x.signal_id for x in out) == ["fig_double_top_down", "fig_tri_asc_up"]


def test_combine_counts_one_figure_per_direction():
    ctx = ctx_with(weekly_trend=0)
    two_up = [contrib("fig_hs_bottom_up", "figures", 0.03), contrib("fig_tri_asc_up", "figures", 0.05)]
    assert combine(two_up, ctx) == pytest.approx(0.05)                 # not the family cap, 1.5 x 0.05
    up_and_down = [contrib("fig_tri_asc_up", "figures", 0.05), contrib("fig_double_top_down", "figures", -0.02)]
    assert combine(up_and_down, ctx) == pytest.approx(0.03)


def test_advice_holds_one_figure_per_direction():
    contribs = [c("trend", 0.05), contrib("fig_hs_bottom_up", "figures", 0.044),
                contrib("fig_tri_asc_up", "figures", 0.045)]
    a = buy_advice(contribs)
    assert [r.signal_id for r in a.reasons_for] == ["s_trend_0.05", "fig_tri_asc_up"]
    assert a.total == pytest.approx((0.05 + 0.045) * config.WEEKLY_WITH)


def test_of_two_figures_with_the_same_value_the_first_counts():
    hs, tri = vote("fig_hs_bottom_up", 0.04), vote("fig_tri_asc_up", 0.04)
    for first, second in ((hs, tri), (tri, hs)):
        a = buy_advice([c("trend", 0.05), first, second])
        assert [r.signal_id for r in a.reasons_for] == ["s_trend_0.05", first.signal_id]
    # contributions() reads the registry in its order, where the triangle comes before the head and shoulders
    active, stats = {"fig_hs_bottom_up": 0, "fig_tri_asc_up": 0}, {"fig_hs_bottom_up": stat(0.04),
                                                                     "fig_tri_asc_up": stat(0.04)}
    assert [x.signal_id for x in contributions(active, stats, BY_ID, "X", n_bars=1000)] == ["fig_tri_asc_up"]


# ---------------------------------------------------------------------------------- amendment 2: ema200 history

def test_ema200_signals_need_461_plus_20_bars():
    assert EMA200_MIN_BARS == indicators.WARMUP["ema200"] + 20 == 481
    active = {"ema200_up": 0, "ema200_dn": 0, "golden_cross": 0}
    stats = {sid: stat(0.03) for sid in active}
    short = {x.signal_id for x in contributions(active, stats, BY_ID, "X", n_bars=480)}
    enough = {x.signal_id for x in contributions(active, stats, BY_ID, "X", n_bars=481)}
    assert short == {"golden_cross"}                                   # SMA 200, not EMA 200: unaffected
    assert enough == set(active)


# ---------------------------------------------------------------------------------- amendment 3: inside a zone

def test_price_in_the_lower_half_of_a_zone_meets_resistance_and_waits():
    res = Zone(99.0, 101.5, 3, 40)                  # the close (100) sits in its lower half: it is the resistance
    p = make_plan(100.0, 2.0, SUP, res, [res], 96.0, "USD")
    assert p.t1 == 99.0 and p.rr1 <= 0
    a = buy_advice(resistance=res, zones_above=[res])
    assert a.score >= config.BUY_SCORE and a.verdict == "AȘTEAPTĂ"
    assert {"code": "rr", "text_ro": "Prea aproape de rezistență: risc/câștig mai slab de 1:1,5"} in a.risk_flags
    assert a.plan is None and a.rank_value == 0
    assert a.headline_ro == "x · trend în sus · prea aproape de rezistență"


# ---------------------------------------------------------------------------------- amendment 4: headline wording

def test_headline_reads_risk_to_reward_with_a_decimal_comma():
    contribs = [contrib("cdl_engulfing_bull", "candles", 0.05, "Engulfing de cumpărare"),
                contrib("macd_up", "trend", 0.04, "MACD trece peste linia de semnal")]
    a = buy_advice(contribs)
    assert a.plan.rr1 == pytest.approx(15 / 5.5)
    assert a.headline_ro == "Engulfing de cumpărare · trend în sus · risc/câștig 1:2,7"
    assert "câștig/risc" not in a.headline_ro


def test_headline_without_a_plan():
    sell = advise("X", 100.0, 2.0, SELL, ctx_with(weekly_trend=-1), None, None, [], None, "USD")
    quiet = advise("X", 100.0, 2.0, [], ctx_with(weekly_trend=0), None, None, [], None, "USD")
    split = advise("X", 100.0, 2.0, [c("trend", 0.03), c("momentum", -0.03)], ctx_with(weekly_trend=0),
                   None, None, [], None, "USD")
    assert sell.headline_ro == "x · trend în jos"
    assert quiet.verdict == "AȘTEAPTĂ" and quiet.headline_ro == "Niciun semnal puternic · trend lateral"
    assert split.total == 0 and split.headline_ro == "Semnale contradictorii · trend lateral"


def test_headline_of_a_buy_held_back_by_a_near_resistance():
    votes = [vote("cdl_engulfing_bull", 0.05), vote("macd_up", 0.04), vote("rsi_50_up", 0.04)]
    near = Zone(101.0, 102.0, 2, 20)                # stop 94,5, risk 5,5: the first target pays 1 / 5,5 = 0,18 R
    a = buy_advice(votes, resistance=near, zones_above=[near])
    assert a.score >= config.BUY_SCORE and a.verdict == "AȘTEAPTĂ" and a.plan is None and a.rank_value == 0
    assert a.headline_ro == "Engulfing de cumpărare · trend în sus · prea aproape de rezistență"
    assert a.risk_flags == [{"code": "rr", "text_ro": "Prea aproape de rezistență: risc/câștig mai slab de 1:1,5"}]


# ---------------------------------------------------------------------------------- amendment 5: breakout groups

# A new 52-week extreme and a break of structure mostly come on the bar of a new 20-day extreme: one breakout in three
# families (volatility, levels, structure), which the family cap cannot merge. Listed in registry order.
UP_BREAKOUT = ("donchian_up", "high52_break", "bos_up")
DOWN_BREAKOUT = ("donchian_dn", "low52_break", "bos_dn")


def test_the_signals_the_consultant_names_are_in_the_final_registry():
    position = {s.id: i for i, s in enumerate(REGISTRY)}
    # the breakout groups: one per direction, three families, in registry order (a tie goes to the first)
    assert BREAKOUT_GROUPS == (UP_BREAKOUT, DOWN_BREAKOUT)
    for group, direction in zip(BREAKOUT_GROUPS, (1, -1)):
        assert [(BY_ID[sid].family, BY_ID[sid].direction) for sid in group] == [
            ("volatility", direction), ("levels", direction), ("structure", direction)]
        assert sorted(group, key=position.__getitem__) == list(group)
    # the families counted over the last 2 bars, among them the figures (one per direction)
    assert RECENT_FAMILIES == {"candles", "figures"} and RECENT_FAMILIES <= {s.family for s in REGISTRY}
    # the signals held back on a short series: those that declare the EMA 200 among their inputs
    assert {s.id for s in REGISTRY if "ema200" in s.inputs} == {"ema200_up", "ema200_dn"}


@pytest.mark.parametrize("ids", [
    UP_BREAKOUT[:2], UP_BREAKOUT[::2], UP_BREAKOUT[1:], UP_BREAKOUT,
    DOWN_BREAKOUT[:2], DOWN_BREAKOUT[::2], DOWN_BREAKOUT[1:], DOWN_BREAKOUT,
], ids=["up_20d_52w", "up_20d_bos", "up_52w_bos", "up_all", "down_20d_52w", "down_20d_bos", "down_52w_bos",
        "down_all"])
def test_breakout_signals_that_fire_together_cast_one_vote(ids):
    edges = dict(zip(ids, (0.05, 0.04, 0.03)))
    side = BY_ID[ids[0]].direction
    out = contributions({sid: 0 for sid in ids}, {sid: stat(e) for sid, e in edges.items()}, BY_ID, "X",
                        n_bars=1000)
    assert [x.signal_id for x in out] == [ids[0]]
    votes = [vote(sid, e) for sid, e in edges.items()]
    assert combine(votes, ctx_with(weekly_trend=0)) == pytest.approx(side * 0.05)
    a = advise("X", 100.0, 2.0, votes, ctx_with(weekly_trend=side), SUP, RES, [], 96.0, "USD")
    assert a.total == pytest.approx(side * 0.05 * config.WEEKLY_WITH)
    assert [r.signal_id for r in a.reasons_for] == [ids[0]] and a.reasons_against == []


@pytest.mark.parametrize("group", [UP_BREAKOUT, DOWN_BREAKOUT], ids=["up", "down"])
def test_the_breakout_signal_with_the_largest_vote_counts(group):
    for strongest in group:
        edges = {sid: 0.05 if sid == strongest else 0.03 for sid in group}
        out = contributions({sid: 0 for sid in group}, {sid: stat(e) for sid, e in edges.items()}, BY_ID, "X",
                            n_bars=1000)
        assert [x.signal_id for x in out] == [strongest]
        votes = [vote(sid, e) for sid, e in edges.items()]
        for order in (votes, votes[::-1]):
            assert [r.signal_id for r in buy_advice(order).reasons_for] == [strongest]
    # the largest |value|, not the largest edge: a zgomot edge of 0,2 votes 0,03, under a credibil 0,04
    votes = [vote(group[0], 0.06, "slab"), vote(group[1], 0.04), vote(group[2], 0.2, "zgomot")]
    assert [round(abs(x.value), 6) for x in votes] == [0.03, 0.04, 0.03]
    assert combine(votes, ctx_with(weekly_trend=0)) == pytest.approx(votes[1].value)
    assert [r.signal_id for r in buy_advice(votes).reasons_for] == [group[1]]


@pytest.mark.parametrize("group, other_level", [(UP_BREAKOUT, "breakout_res"), (DOWN_BREAKOUT, "breakdown_sup")],
                         ids=["up", "down"])
def test_a_tie_between_breakout_signals_goes_to_the_first_in_the_registry(group, other_level):
    # the members sit in different families, so the one kept moves the family caps: whatever the order of the
    # votes, a tie goes to the member listed first in the registry (the 20-day one, then the 52-week one)
    side = BY_ID[group[0]].direction
    level = vote(other_level, 0.04)                   # another vote of the levels family, where the 52-week one sits
    tied = [vote(sid, 0.04) for sid in group]
    ctx = ctx_with(weekly_trend=0)
    for order in itertools.permutations(tied):
        votes = [*order, level]
        assert combine(votes, ctx) == pytest.approx(side * 0.08)            # 20-day (volatility) + the level
        assert [r.signal_id for r in buy_advice(votes).reasons_for if r.signal_id in group] == [group[0]]
    for order in itertools.permutations(tied[1:]):
        assert combine([*order, level], ctx) == pytest.approx(side * 0.06)  # the 52-week one: levels capped
    out = contributions({sid: 0 for sid in group}, {sid: stat(0.04) for sid in group}, BY_ID, "X", n_bars=1000)
    assert [x.signal_id for x in out] == [group[0]]


def test_a_breakout_group_counts_as_one_family_for_the_confidence():
    # one 20-day breakout voted in three families and reached "ridicată" on its own
    breakout = [vote("donchian_up", 0.05), vote("high52_break", 0.04), vote("bos_up", 0.03)]
    alone = buy_advice(breakout)
    assert alone.verdict == "CUMPĂRĂ" and alone.confidence == "scăzută"
    assert alone.total == pytest.approx(0.05 * config.WEEKLY_WITH)
    assert buy_advice(breakout + [vote("macd_up", 0.04)]).confidence == "medie"
    assert buy_advice(breakout + [vote("macd_up", 0.04), vote("rsi_50_up", 0.04)]).confidence == "ridicată"
    down = [vote("donchian_dn", 0.05), vote("low52_break", 0.04), vote("bos_dn", 0.03)]
    sell = advise("X", 100.0, 2.0, down, ctx_with(weekly_trend=-1), None, None, [], None, "USD")
    assert sell.verdict == "VINDE" and sell.confidence == "scăzută"


def test_the_two_breakout_groups_vote_apart():
    # each direction keeps its own member: the strongest up signal does not push out the down group's
    votes = [vote("donchian_up", 0.05), vote("high52_break", 0.03), vote("low52_break", 0.04), vote("bos_dn", 0.02)]
    assert combine(votes, ctx_with(weekly_trend=0)) == pytest.approx(0.05 - 0.04)
    stats = {"donchian_up": stat(0.02), "high52_break": stat(0.03), "bos_up": stat(0.01),
             "donchian_dn": stat(0.01), "low52_break": stat(0.02), "bos_dn": stat(0.04)}
    out = contributions({sid: 0 for sid in stats}, stats, BY_ID, "X", n_bars=1000)
    assert [x.signal_id for x in out] == ["high52_break", "bos_dn"]


def test_a_breakout_signal_without_a_positive_edge_never_pushes_out_one_with():
    # the largest |value| is a 20-day high that did worse than usual on the instrument: it casts no vote
    poor = vote("donchian_up", -0.3, "zgomot")                                       # -0.045
    votes = [poor, vote("high52_break", 0.01, "zgomot"), vote("bos_up", 0.005)]      # +0.0015, +0.005
    ctx = ctx_with(weekly_trend=0)
    assert combine(votes, ctx) == combine(votes[::-1], ctx) == pytest.approx(0.005)
    assert [r.signal_id for r in buy_advice(votes).reasons_for] == ["bos_up"]


# ---------------------------------------------------------------------------------- prices in texts

@pytest.mark.parametrize("cls, close, atr, stop", [
    ("forex", 1.0873, 0.006, "1,0813"),            # a forex rate below 20: 4 decimals
    ("forex", 156.123, 1.2, "154,92"),             # above 20: 2 decimals
    ("stock_us", 100.0, 2.0, "98,00"),
    ("stock_eu", 1234.5, 20.0, "1.214,50"),
    ("crypto", 0.06453, 0.003, "0,06153"),         # below 1: four significant digits
    ("crypto", 1.0, 0.75, "0,2500"),               # an ATR of 3/4 of the price still leaves a stop above zero
])
def test_sell_note_writes_the_stop_with_the_class_precision(cls, close, atr, stop):
    a = advise("X", close, atr, SELL, ctx_with(weekly_trend=-1, asset_class=cls), None, None, [], None, "USD")
    assert a.verdict == "VINDE"
    assert a.sell_note_ro == f"Dacă o ai: ieși sau strânge stop-ul la {stop}. Nu o cumpăra acum."


def test_owner_texts_of_a_forex_sell():
    votes = [vote("macd_dn", 0.05), vote("rsi_50_dn", 0.05), vote("cdl_engulfing_bear", 0.04)]
    a = advise("EUR/USD", 1.0873, 0.006, votes, ctx_with(weekly_trend=-1, asset_class="forex"), None, None, [], None,
               "USD")
    assert a.verdict == "VINDE" and a.plan is None
    assert a.sell_note_ro == "Dacă o ai: ieși sau strânge stop-ul la 1,0813. Nu o cumpăra acum."
    assert a.headline_ro == "MACD trece sub linia de semnal · trend în jos"


@pytest.mark.parametrize("close, atr", [(0.0001, 4.0), (1.0, 1.0), (0.05, 0.3)])
def test_sell_note_names_no_stop_at_or_under_zero(close, atr):
    # a coin that lost most of its price within days: close - 1 ATR is at or under zero, no price to tighten to
    a = advise("X", close, atr, SELL, ctx_with(weekly_trend=-1, asset_class="crypto"), None, None, [], None, "USD")
    assert a.verdict == "VINDE"
    assert a.sell_note_ro == "Dacă o ai: ieși. Nu o cumpăra acum."


# ---------------------------------------------------------------------------------- verdict, plan, rank

def test_not_tradable_keeps_the_verdict_and_the_plan_but_never_ranks():
    a = buy_advice(ctx=ctx_with(tradable=False))
    assert a.verdict == "CUMPĂRĂ" and a.plan is not None
    assert a.rank_value == 0
    assert {"code": "not_tradable", "text_ro": "Doar pentru context: nu se cumpără direct"} in a.risk_flags
    assert all(f["code"] != "illiquid" for f in a.risk_flags)


def test_only_a_buy_carries_a_plan():
    buy = buy_advice()
    sell = buy_advice(SELL, ctx_with(weekly_trend=-1))
    wait = buy_advice([c("trend", 0.005)])
    assert buy.verdict == "CUMPĂRĂ" and buy.plan is not None and buy.sell_note_ro is None
    assert sell.verdict == "VINDE" and sell.plan is None and sell.rank_value == 0
    assert wait.verdict == "AȘTEAPTĂ" and wait.plan is None and wait.sell_note_ro is None and wait.rank_value == 0


def test_rank_value_is_total_times_rr_capped_at_3():
    a = buy_advice()
    assert a.rank_value == pytest.approx(a.total * a.plan.rr1)
    far = buy_advice(resistance=Zone(140.0, 141.0, 2, 5))
    assert far.plan.rr1 > 3 and far.rank_value == pytest.approx(far.total * 3)


def test_rr1_of_exactly_1_5_is_enough():
    a = advise("X", 100.0, 2.0, BUY, CTX, None, Zone(106.0, 107.0, 2, 1), [], None, "USD")    # stop 96, risk 4
    assert a.plan.rr1 == 1.5 and a.verdict == "CUMPĂRĂ"


def test_a_plan_of_exactly_1_5_is_not_lost_to_float_rounding():
    # stop 97,6 (2 ATR under 100), risk 2,4, first target 103,6 = 100 + 1,5 x 2,4; in floats rr1 = 1.499999999999994
    a = advise("X", 100.0, 1.2, BUY, CTX, None, Zone(103.6, 104.0, 2, 1), [], None, "USD")
    assert a.verdict == "CUMPĂRĂ" and a.plan.rr1 < 1.5
    assert a.headline_ro == "x · trend în sus · risc/câștig 1:1,5"
    short = advise("X", 100.0, 1.2, BUY, CTX, None, Zone(103.5999, 104.0, 2, 1), [], None, "USD")
    assert short.verdict == "AȘTEAPTĂ"              # 1,49996 R: the tolerance only absorbs float rounding


@pytest.mark.parametrize("close, atr, swing", [
    (0.5, 0.3, None),           # 2 ATR under the close: -0.10
    (1.0, 0.4, 0.1),            # 0.25 ATR under the swing low: exactly 0
])
def test_a_buy_whose_stop_is_not_above_zero_waits(close, atr, swing):
    # an ATR of a third of the price or more can put the stop at or under zero: the whole position, or more, at risk
    a = advise("X", close, atr, BUY, ctx_with(asset_class="crypto"), None, None, [], swing, "USD")
    assert a.score >= config.BUY_SCORE and a.verdict == "AȘTEAPTĂ"
    assert a.plan is None and a.rank_value == 0
    assert a.risk_flags == [{"code": "volatil", "text_ro": "Foarte volatil: mișcări zilnice mari"}]    # the reason
    assert a.headline_ro == "x · trend în sus"
    above = advise("X", 1.0, 0.4, BUY, ctx_with(asset_class="crypto"), None, None, [], 0.1001, "USD")
    assert above.verdict == "CUMPĂRĂ" and 0 < above.plan.stop < 0.001


def _total_for(score):
    """The total that score_of maps to exactly `score`."""
    return config.SCORE_SCALE * math.atanh((score - 50) / 50)


@pytest.mark.parametrize("score, verdict", [
    (config.BUY_SCORE, "CUMPĂRĂ"), (config.BUY_SCORE - 1, "AȘTEAPTĂ"),
    (config.SELL_SCORE + 1, "AȘTEAPTĂ"), (config.SELL_SCORE, "VINDE"),
])
def test_verdict_thresholds(score, verdict):
    a = buy_advice([c("trend", _total_for(score))], ctx_with(weekly_trend=0))
    assert a.score == score and a.verdict == verdict


def test_score_rounds_to_the_nearest_integer():
    assert score_of(_total_for(64.6)) == 65 and score_of(_total_for(35.6)) == 36


def test_confidence_levels():
    def conf(contribs, ctx=CTX):
        return buy_advice(contribs, ctx).confidence

    assert conf(BUY) == "ridicată"
    assert conf(SELL, ctx_with(weekly_trend=-1)) == "ridicată"
    assert conf([c("trend", 0.05, "slab"), c("momentum", 0.04, "slab"), c("candles", 0.04, "zgomot")]) == "medie"
    assert conf([c("trend", 0.05), c("momentum", 0.04)]) == "medie"
    assert conf([c("trend", 0.08)]) == "scăzută"
    # a family counts with a member above 0.005 ...
    assert conf([c("trend", 0.08), c("momentum", 0.004), c("candles", 0.004)]) == "scăzută"
    # ... and only when its members, together, side with the verdict
    split = [c("momentum", 0.02), c("momentum", -0.03)]
    assert conf([c("trend", 0.05), c("candles", 0.04)] + split) == "medie"
    # a credibil vote against the verdict does not make it "ridicată"
    assert conf([c("trend", 0.05, "slab"), c("momentum", 0.04, "slab"), c("candles", 0.04, "slab"),
                 c("volume", -0.01)]) == "medie"


def test_a_vote_of_exactly_agree_min_backs_no_verdict():
    assert AGREE_MIN == 0.005
    at = buy_advice([c("trend", 0.08), c("momentum", AGREE_MIN), c("candles", AGREE_MIN)])
    above = buy_advice([c("trend", 0.08), c("momentum", 0.0051), c("candles", 0.0051)])
    assert at.verdict == above.verdict == "CUMPĂRĂ"
    assert at.confidence == "scăzută" and above.confidence == "ridicată"


def test_reasons_top_four_for_and_top_two_against():
    contribs = [c("trend", 0.01), c("momentum", 0.05), c("candles", 0.02), c("levels", 0.04), c("structure", 0.03),
                c("volume", -0.004), c("volatility", -0.02), c("divergences", -0.01)]
    a = buy_advice(contribs)
    assert [r.value for r in a.reasons_for] == [0.05, 0.04, 0.03, 0.02]
    assert [r.value for r in a.reasons_against] == [-0.02, -0.01]


# ---------------------------------------------------------------------------------- combine

def test_weekly_trend_and_danger_multipliers_follow_the_sign():
    down, up = [c("trend", -0.03)], [c("trend", 0.03)]
    assert combine(down, ctx_with(weekly_trend=-1)) == pytest.approx(-0.03 * 1.15)
    assert combine(down, ctx_with(weekly_trend=1)) == pytest.approx(-0.03 * 0.7)
    assert combine(down, ctx_with(weekly_trend=0, mood="PERICOL")) == pytest.approx(-0.03)   # only buys are damped
    assert combine(up, ctx_with(weekly_trend=0, mood="PERICOL")) == pytest.approx(0.03 * 0.6)
    assert combine(up, ctx_with(mood="PERICOL")) == pytest.approx(0.03 * 1.15 * 0.6)
    assert combine([], CTX) == 0.0


def test_family_cap_applies_per_family():
    contribs = [c("momentum", 0.03)] * 3 + [c("trend", 0.02)] * 2 + [c("candles", -0.01)]
    # momentum 0.09 -> 1.5 x 0.03; trend 0.04 -> 1.5 x 0.02; candles alone
    assert combine(contribs, ctx_with(weekly_trend=0)) == pytest.approx(0.045 + 0.03 - 0.01)


def test_family_cap_with_votes_of_both_signs():
    # the cap is 1.5 x the largest |vote| (0.05), whichever its sign: -0.08 -> -0.075
    mixed = [c("momentum", 0.01), c("momentum", -0.05), c("momentum", -0.04)]
    assert combine(mixed, ctx_with(weekly_trend=0)) == pytest.approx(-0.075)


def test_a_figure_without_a_positive_edge_never_pushes_out_one_with():
    # a bullish figure that did worse than usual here casts no vote, though its |value| is the larger one
    good, poor = vote("fig_tri_asc_up", 0.01, "zgomot"), vote("fig_hs_bottom_up", -0.05, "zgomot")
    assert abs(poor.value) > abs(good.value)
    ctx = ctx_with(weekly_trend=0)
    assert combine([good, poor], ctx) == combine([poor, good], ctx) == pytest.approx(0.0015)
    assert [r.signal_id for r in buy_advice([poor, c("trend", 0.05), good]).reasons_for] == ["s_trend_0.05",
                                                                                             "fig_tri_asc_up"]


@pytest.mark.parametrize("weekly, trend_ro, factor", [
    (np.int8(1), "trend în sus", config.WEEKLY_WITH),
    (np.int8(0), "trend lateral", 1.0),
    (np.int8(-1), "trend în jos", config.WEEKLY_AGAINST),
], ids=["up", "flat", "down"])
def test_numpy_scalars_from_the_pipeline(weekly, trend_ro, factor):
    # Task 13 reads the weekly trend as trend_state(...).iloc[-1], a numpy.int8; an edge from numpy is a numpy float
    votes = [contrib("macd_up", "trend", np.float64(0.05)), contrib("rsi_50_up", "momentum", np.float64(0.04)),
             contrib("cdl_hammer", "candles", np.float64(0.04))]
    ctx = ctx_with(weekly_trend=weekly)
    assert combine(votes, ctx) == pytest.approx(0.13 * factor)
    a = buy_advice(votes, ctx)
    assert a.verdict == "CUMPĂRĂ" and a.confidence == "ridicată"
    assert [r.signal_id for r in a.reasons_for] == ["macd_up", "rsi_50_up", "cdl_hammer"]
    assert a.headline_ro == f"x · {trend_ro} · risc/câștig 1:2,7"
    json.dumps(asdict(a), allow_nan=False)


def test_votes_may_come_from_a_generator():
    votes = [c("trend", 0.05), contrib("fig_hs_bottom_up", "figures", 0.03), contrib("fig_tri_asc_up", "figures", 0.05),
             c("momentum", 0.04)]
    assert combine((x for x in votes), CTX) == combine(votes, CTX)
    assert buy_advice(x for x in votes) == buy_advice(votes)
    assert buy_advice(x for x in BUY).verdict == "CUMPĂRĂ"


# ---------------------------------------------------------------------------------- plan

def test_plan_stop_is_clamped_to_one_to_three_atr():
    far = make_plan(100.0, 2.0, Zone(80.0, 82.0, 2, 1), None, [], None, "USD")
    near = make_plan(100.0, 2.0, Zone(99.5, 99.8, 2, 1), None, [], None, "USD")
    assert far.stop == pytest.approx(94.0) and near.stop == pytest.approx(98.0)


def test_plan_stop_goes_under_the_lower_of_support_and_swing_low():
    assert make_plan(100.0, 2.0, Zone(96.0, 97.0, 2, 1), None, [], 95.0, "USD").stop == pytest.approx(94.5)
    assert make_plan(100.0, 2.0, None, None, [], 95.0, "USD").stop == pytest.approx(94.5)


def test_plan_second_target():
    res = Zone(104.0, 105.0, 2, 1)
    zones = [res, Zone(104.6, 106.0, 2, 2), Zone(110.0, 111.0, 2, 3)]
    p = make_plan(100.0, 2.0, None, res, zones, None, "USD")                  # stop 96, risk 4
    assert p.t1 == 104.0 and p.t2 == 110.0          # the next zone low above t1 + 0.5 ATR, within 5R
    assert p.rr2 == pytest.approx((110.0 - 100.0) / 4.0)
    assert p.notes_ro == []
    beyond = make_plan(100.0, 2.0, None, res, [res, Zone(121.0, 122.0, 2, 3)], None, "USD")
    assert beyond.t2 == pytest.approx(112.0)        # past 5R (120): max(close + 3R, t1 + R)


def test_plan_second_target_is_the_nearest_zone_within_5r():
    res = Zone(104.0, 105.0, 2, 1)                  # stop 96, risk 4: 5R reaches 120
    zones = [res, Zone(108.0, 109.0, 2, 2), Zone(112.0, 113.0, 2, 3)]
    assert make_plan(100.0, 2.0, None, res, zones, None, "USD").t2 == 108.0
    assert make_plan(100.0, 2.0, None, res, [res, Zone(118.0, 119.0, 2, 2)], None, "USD").t2 == 118.0     # 4.5R
    far = Zone(140.0, 141.0, 2, 1)                  # t1 at 10R: t2 is t1 + R, never under t1
    p = make_plan(100.0, 2.0, None, far, [far], None, "USD")
    assert p.t1 == 140.0 and p.t2 == pytest.approx(144.0)


def test_plan_second_target_boundaries():
    res = Zone(104.0, 105.0, 2, 1)                  # stop 96, risk 4: 5R reaches exactly 120; t1 + 0,5 ATR is 105
    assert make_plan(100.0, 2.0, None, res, [res, Zone(120.0, 121.0, 2, 2)], None, "USD").t2 == 120.0
    assert make_plan(100.0, 2.0, None, res, [res, Zone(120.01, 121.0, 2, 2)], None, "USD").t2 == pytest.approx(112.0)
    # a zone exactly 0,5 ATR above t1 is too close to be the second target: past it, the next one is
    assert make_plan(100.0, 2.0, None, res, [res, Zone(105.0, 106.0, 2, 2)], None, "USD").t2 == pytest.approx(112.0)
    assert make_plan(100.0, 2.0, None, res, [res, Zone(105.01, 106.0, 2, 2)], None, "USD").t2 == 105.01


def test_alternative_entry_at_a_distant_support():
    p = make_plan(100.0, 2.0, Zone(95.0, 96.123456, 3, 1), None, [], None, "EUR")
    assert p.entry == 100.0 and p.entry_alt == 96.123456     # raw float: only the texts are rounded
    assert p.stop == pytest.approx(94.5)                     # 0.25 ATR under the support, so under the retest too
    assert p.currency == "EUR" and p.risk_per_unit == pytest.approx(p.entry - p.stop)
    assert make_plan(100.0, 2.0, Zone(95.0, 97.0, 3, 1), None, [], None, "EUR").entry_alt is None
    # 4 ATR down, the stop is held 3 ATR under the close (94), over the support: a buy at 92 would be under its stop
    assert make_plan(100.0, 2.0, Zone(90.0, 92.0, 3, 1), None, [], None, "EUR").entry_alt is None
    # just under 3 ATR, that stop lands inside the zone, cents under its top; or exactly on its low, not under it
    assert make_plan(100.0, 2.0, Zone(93.0, 94.05, 3, 1), None, [], None, "EUR").entry_alt is None
    assert make_plan(100.0, 2.0, Zone(94.0, 95.0, 3, 1), None, [], None, "EUR").entry_alt is None


def test_a_retest_entry_is_always_above_the_stop():
    offered = 0
    for i in range(80):                             # support tops from 10 ATR under the close up to it
        top = 80.0 + 0.25 * i
        for width in (0.1, 1.0, 2.5):
            for swing in (None, top - width - 1.0, top + 0.5):
                p = make_plan(100.0, 2.0, Zone(top - width, top, 2, 1), None, [], swing, "USD")
                assert p.entry_alt is None or p.stop < p.entry_alt < p.entry
                offered += p.entry_alt is not None
    assert offered > 0
    a = advise("X", 150.0, 3.0, BUY, CTX, Zone(138.0, 139.5, 3, 1), Zone(170.0, 171.0, 2, 2), [], 138.5, "USD")
    assert a.verdict == "CUMPĂRĂ" and a.plan.stop == pytest.approx(141.0) and a.plan.entry_alt is None


@pytest.mark.parametrize("atr", [0.0, -1.0, float("nan")])
def test_plan_needs_a_positive_atr(atr):
    with pytest.raises(ValueError):
        make_plan(100.0, atr, None, None, [], None, "USD")


@pytest.mark.parametrize("close, atr", [(100.0, 1e-15), (1e17, 1.0)])
def test_plan_needs_an_atr_that_moves_the_close(close, atr):
    # a positive ATR under the float resolution of the close leaves no room for a stop: close - atr == close
    with pytest.raises(ValueError, match="stop"):
        make_plan(close, atr, None, None, [], None, "USD")
    with pytest.raises(ValueError, match="Nvidia"):
        advise("Nvidia", close, atr, BUY, CTX, None, None, [], None, "USD")


@pytest.mark.parametrize("close, atr", [(100.0, float("nan")), (100.0, 0.0), (float("inf"), 2.0)])
def test_advice_needs_a_finite_close_and_a_positive_atr(close, atr):
    with pytest.raises(ValueError, match="Nvidia"):
        advise("Nvidia", close, atr, SELL, ctx_with(weekly_trend=-1), None, None, [], None, "USD")


@pytest.mark.parametrize("close", [0.0, -2.5, math.nan, math.inf])
def test_a_close_that_is_not_above_zero_is_refused(close):
    # as for a bad ATR: Task 13 catches the ValueError for the instrument and writes FĂRĂ ANALIZĂ
    with pytest.raises(ValueError, match="close"):
        make_plan(close, 2.0, None, None, [], None, "USD")
    for votes, ctx in ((BUY, CTX), (SELL, ctx_with(weekly_trend=-1)), ([], CTX)):
        with pytest.raises(ValueError, match="Nvidia"):
            advise("Nvidia", close, 2.0, votes, ctx, None, None, [], None, "USD")


# ---------------------------------------------------------------------------------- risk flags

def test_risk_flag_texts():
    ctx = ctx_with(earnings_in_days=5, events_today=["Decizia de dobândă a Fed", "Inflația din SUA"],
                   news_negative_48h=True, liquid=False, tradable=False)
    a = advise("X", 100.0, 6.0, [], ctx, None, None, [], None, "USD")
    assert a.risk_flags == [
        {"code": "earnings", "text_ro": "Rezultate financiare în 5 zile: prețul poate sări"},
        {"code": "macro", "text_ro": "Eveniment economic important: Decizia de dobândă a Fed"},
        {"code": "volatil", "text_ro": "Foarte volatil: mișcări zilnice mari"},
        {"code": "news", "text_ro": "Știri negative recente"},
        {"code": "illiquid", "text_ro": "Se tranzacționează puțin: greu de cumpărat/vândut"},
        {"code": "not_tradable", "text_ro": "Doar pentru context: nu se cumpără direct"},
    ]


@pytest.mark.parametrize("title, shown", [
    ("Decizia de dobândă a Fed", "Decizia de dobândă a Fed"),
    ("  Decizia\tde\r\ndobândă \u00a0 a Fed\n", "Decizia de dobândă a Fed"),
    ("Deci\x00zia de\x07 dobândă\x1b a Fed\x7f\x9b", "Decizia de dobândă a Fed"),
    ("\u202eDecizia de\u200b dobândă a Fed\ufeff", "Decizia de dobândă a Fed"),
    ("x" * 80, "x" * 80),
    ("x" * 81, "x" * 79 + "…"),
    ("Discursul președintelui Rezervei Federale la simpozionul de la Jackson Hole despre inflație și dobânzi",
     "Discursul președintelui Rezervei Federale la simpozionul de la Jackson Hole des…"),
    ("x" * 78 + " yyy", "x" * 78 + "…"),
], ids=["plain", "whitespace", "controls", "invisible_marks", "80_chars", "81_chars", "long", "no_space_before_cut"])
def test_the_macro_flag_shows_the_event_title_as_plain_text(title, shown):
    # the title comes from a remote calendar: one line, nothing that does not print, at most 80 characters
    a = advise("X", 100.0, 2.0, [], ctx_with(events_today=[title, "Inflația din SUA"]), None, None, [], None, "USD")
    assert a.risk_flags == [{"code": "macro", "text_ro": f"Eveniment economic important: {shown}"}]
    assert len(shown) <= 80


def test_the_macro_flag_without_a_readable_title():
    a = advise("X", 100.0, 2.0, [], ctx_with(events_today=["\x00 \t\u200b\n"]), None, None, [], None, "USD")
    assert a.risk_flags == [{"code": "macro", "text_ro": "Eveniment economic important"}]


@pytest.mark.parametrize("days, text", [
    (0, "Rezultate financiare azi: prețul poate sări"),
    (1, "Rezultate financiare mâine: prețul poate sări"),
    (7, "Rezultate financiare în 7 zile: prețul poate sări"),
])
def test_earnings_flag_wording(days, text):
    a = advise("X", 100.0, 2.0, [], ctx_with(earnings_in_days=days), None, None, [], None, "USD")
    assert a.risk_flags == [{"code": "earnings", "text_ro": text}]


@pytest.mark.parametrize("days", [None, 8, -1])
def test_no_flags_on_a_quiet_instrument(days):
    # ATR at exactly 5% of the price is not "volatil"
    a = advise("X", 100.0, 5.0, [], ctx_with(earnings_in_days=days), None, None, [], None, "USD")
    assert a.risk_flags == []


# ---------------------------------------------------------------------------------- JSON shape

def test_advice_serialises_to_the_schema_fields():
    active = {"cdl_engulfing_bull": 0, "macd_up": 0, "rsi_50_up": 0}
    contribs = contributions(active, {sid: stat(0.05) for sid in active}, BY_ID, "Nvidia", n_bars=1200)
    a = advise("Nvidia", 138.4, 4.2, contribs, CTX, Zone(128.0, 130.0, 3, 1), Zone(156.8, 158.0, 2, 2), [],
               129.0, "USD")
    d = json.loads(json.dumps(asdict(a), ensure_ascii=False, allow_nan=False))
    assert d["verdict"] == "CUMPĂRĂ" and isinstance(d["score"], int)
    assert set(d) == {"verdict", "score", "confidence", "total", "reasons_for", "reasons_against", "plan",
                      "sell_note_ro", "risk_flags", "rank_value", "headline_ro"}
    assert set(d["plan"]) == {"entry", "entry_alt", "stop", "t1", "t2", "rr1", "rr2", "risk_per_unit", "currency",
                              "notes_ro"}
    assert set(d["reasons_for"][0]) == {"signal_id", "family", "direction", "value", "label_ro", "sentence", "stats"}
    assert set(d["reasons_for"][0]["stats"]) == {"n", "n_eff", "win", "win_raw", "base", "edge", "avg_ret", "t",
                                                 "label"}
