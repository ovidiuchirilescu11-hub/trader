import math

import numpy as np
import pandas as pd
import pytest

from conftest import make_ohlcv
from trader import config
from trader.validation import (Baseline, RawStats, SignalStats, forward_returns, raw_stats, sentence_ro, shrink)


def test_forward_returns_shape():
    close = pd.Series([100.0, 110.0, 121.0, 133.1])
    fr = forward_returns(close, horizons=(1, 2))
    assert fr[1].iloc[0] == pytest.approx(0.10)
    assert np.isnan(fr[2].iloc[-1])


def test_random_signal_has_no_credible_edge():
    df = make_ohlcv(3000, seed=41, drift=0.0, vol=0.01)
    rng = np.random.default_rng(1)
    sig = pd.DataFrame({"rand": rng.random(len(df)) < 0.05}, index=df.index)
    fr = forward_returns(df["close"])
    raw, base = raw_stats(sig, fr, {"rand": 1})
    st = shrink(raw[("rand", 10)], RawStats.zero(), base[10], 10, 1)
    assert st.label != "credibil"
    assert abs(st.edge) < 0.06


def test_planted_edge_is_detected():
    n = 3000
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2012-01-02", periods=n)
    sig_mask = rng.random(n) < 0.08
    rets = rng.normal(0, 0.01, n)
    for i in np.where(sig_mask)[0]:
        rets[i + 1:i + 11] += 0.004          # after the signal, drift up for 10 bars
    close = pd.Series(100 * np.exp(np.cumsum(rets[:n])), index=idx)
    sig = pd.DataFrame({"good": sig_mask}, index=idx)
    raw, base = raw_stats(sig, forward_returns(close), {"good": 1})
    st = shrink(raw[("good", 10)], RawStats.zero(), base[10], 10, 1)
    assert st.label == "credibil" and st.edge > 0.1


def test_shrinkage_pulls_small_samples_to_pool():
    base = Baseline(n=1000, up=500, down=500, sum_ret=0.0, sumsq_ret=1.0)
    small = RawStats(n=2, wins=2, sum_ret=0.04, sumsq_ret=0.001, exp_wins=1.0)
    pool = RawStats(n=1000, wins=550, sum_ret=1.0, sumsq_ret=1.0, exp_wins=500.0)   # 55% where its instruments' own rates say 50%
    st = shrink(small, pool, base, 10, 1)
    assert 0.55 < st.win < 0.6          # (2 + 20*0.55)/22 = 0.5909
    assert st.label == "zgomot"


def test_bearish_direction_uses_down_rate():
    base = Baseline(n=100, up=60, down=40, sum_ret=0.0, sumsq_ret=1.0)
    st = shrink(RawStats(n=50, wins=30, sum_ret=0.2, sumsq_ret=0.1, exp_wins=20.0), RawStats.zero(), base, 10, -1)
    assert st.base == pytest.approx(0.40)


def test_sentence_ro():
    st = shrink(RawStats(n=38, wins=23, sum_ret=0.5, sumsq_ret=0.2, exp_wins=20.52), RawStats.zero(),
                Baseline(n=1000, up=540, down=460, sum_ret=1, sumsq_ret=1), 10, 1)
    s = sentence_ro("NVDA", "Ciocan", st, 10, 1)
    assert s.startswith("Pe NVDA, după „Ciocan”, prețul a fost mai sus peste 10 zile în ")
    assert "din 38 de cazuri" in s and "(de obicei: 54%)" in s


# ---------------------------------------------------------------------------------------------
# Additional tests (beyond the binding ones above)
# ---------------------------------------------------------------------------------------------

def mk_raw(n, n_thin, wins, mean, sd, exp_wins=0.0):
    """RawStats whose direction-adjusted sample has exactly this mean and sample sd (ddof=1). exp_wins only
    matters once the record is added to a pool, so these instrument-level records leave it at 0."""
    return RawStats(n=n, wins=wins, sum_ret=n * mean, sumsq_ret=(n - 1) * sd ** 2 + n * mean ** 2, n_thin=n_thin,
                    exp_wins=exp_wins)


def mk_base(n, up, mean, sd, flat=0):
    """Raw baseline with this mean and sample sd; `flat` bars are neither up nor down."""
    return Baseline(n=n, up=up, down=n - up - flat, sum_ret=n * mean, sumsq_ret=(n - 1) * sd ** 2 + n * mean ** 2)


def mk_pool(n, wins, exp_wins):
    """A class pool: `wins` of `n` occurrences, where the instruments' own rates alone would have given `exp_wins`."""
    return RawStats(n=n, wins=wins, sum_ret=1.0, sumsq_ret=1.0, exp_wins=float(exp_wins))


def naive_thin(positions, h):
    """Greedy thinning, the slow obvious way: keep an occurrence only if it is >= h bars after the last kept one."""
    last, count = None, 0
    for p in positions:
        if last is None or p - last >= h:
            last, count = p, count + 1
    return count


def naive_reference(signals, fwd, directions):
    """Plain per-column pandas implementation of raw_stats, used to check the vectorised one."""
    out, base = {}, {}
    for h in fwd.columns:
        r = fwd[h]
        ok = np.isfinite(r)
        base[h] = (int(ok.sum()), int((r[ok] > 0).sum()), int((r[ok] < 0).sum()),
                   float(r[ok].sum()), float((r[ok] ** 2).sum()))
        for sid in signals.columns:
            sel = signals[sid].astype(bool) & ok
            adj = r[sel] * directions[sid]
            own_rate = (base[h][1] if directions[sid] > 0 else base[h][2]) / max(base[h][0], 1)
            out[(sid, h)] = (int(sel.sum()), int((adj > 0).sum()), float(adj.sum()), float((adj ** 2).sum()),
                             naive_thin(np.flatnonzero(sel.to_numpy()), h), float(sel.sum()) * own_rate)
    return out, base


def check_against_reference(raw, base, ref_raw, ref_base):
    assert set(raw) == set(ref_raw) and set(base) == set(ref_base)
    for key, (n, wins, s1, s2, thin, exp) in ref_raw.items():
        got = raw[key]
        assert (got.n, got.wins, got.n_thin) == (n, wins, thin), key
        assert got.exp_wins == pytest.approx(exp, rel=1e-9, abs=1e-12), key
        assert got.sum_ret == pytest.approx(s1, rel=1e-9, abs=1e-12), key
        assert got.sumsq_ret == pytest.approx(s2, rel=1e-9, abs=1e-12), key
    for h, (n, up, down, s1, s2) in ref_base.items():
        got = base[h]
        assert (got.n, got.up, got.down) == (n, up, down), h
        assert got.sum_ret == pytest.approx(s1, rel=1e-9, abs=1e-12), h
        assert got.sumsq_ret == pytest.approx(s2, rel=1e-9, abs=1e-12), h


def test_label_thresholds_live_in_config():
    assert (config.CREDIBLE_N_EFF, config.CREDIBLE_T, config.WEAK_T) == (10, 2.0, 1.0)     # the label tests assume these


# ---- forward_returns --------------------------------------------------------------------------

def test_forward_returns_default_horizons_and_nan_tail():
    close = pd.Series(np.linspace(100.0, 130.0, 40), index=pd.bdate_range("2023-01-02", periods=40))
    fr = forward_returns(close)
    assert list(fr.columns) == list(config.HORIZONS)
    assert fr.index.equals(close.index)
    for h in config.HORIZONS:
        assert int(fr[h].isna().sum()) == h and fr[h].iloc[-h:].isna().all()
        assert fr[h].iloc[0] == pytest.approx(close.iloc[h] / close.iloc[0] - 1)


# ---- RawStats.add / Baseline.add --------------------------------------------------------------

def test_rawstats_add_merges_into_pool_in_place():
    pool = RawStats.zero()
    a = RawStats(n=3, wins=2, sum_ret=0.05, sumsq_ret=0.002, n_thin=2, exp_wins=1.5)
    b = RawStats(n=7, wins=4, sum_ret=-0.01, sumsq_ret=0.004, n_thin=3, exp_wins=3.25)
    assert pool.add(a) is None
    pool.add(b)
    assert (pool.n, pool.wins, pool.n_thin) == (10, 6, 5)
    assert pool.sum_ret == pytest.approx(0.04) and pool.sumsq_ret == pytest.approx(0.006)
    assert pool.exp_wins == pytest.approx(4.75)
    assert (a.n, a.wins, a.sum_ret, a.sumsq_ret, a.n_thin, a.exp_wins) == (3, 2, 0.05, 0.002, 2, 1.5)   # the merged-in side is untouched
    assert (b.n, b.wins, b.sum_ret, b.sumsq_ret, b.n_thin, b.exp_wins) == (7, 4, -0.01, 0.004, 3, 3.25)


def test_baseline_add_merges_into_class_baseline_in_place():
    pool = Baseline.zero()
    a = Baseline(n=100, up=55, down=40, sum_ret=1.5, sumsq_ret=0.5)
    b = Baseline(n=300, up=140, down=150, sum_ret=-0.5, sumsq_ret=1.5)
    assert pool.add(a) is None
    pool.add(b)
    assert (pool.n, pool.up, pool.down) == (400, 195, 190)
    assert pool.sum_ret == pytest.approx(1.0) and pool.sumsq_ret == pytest.approx(2.0)
    assert (a.n, a.up, a.down, a.sum_ret, a.sumsq_ret) == (100, 55, 40, 1.5, 0.5)         # untouched
    assert (b.n, b.up, b.down, b.sum_ret, b.sumsq_ret) == (300, 140, 150, -0.5, 1.5)


def test_rawstats_requires_exp_wins():
    """No silent default: a pool built by hand must say what its instruments' own rates would have given, because
    exp_wins = 0 would make the pool edge equal the pool's whole win rate."""
    with pytest.raises(TypeError, match="exp_wins"):
        RawStats(n=10, wins=6, sum_ret=0.1, sumsq_ret=0.01, n_thin=4)
    with pytest.raises(TypeError, match="exp_wins"):
        RawStats()
    with pytest.raises(TypeError, match="exp_wins"):
        RawStats(10, 6, 0.1, 0.01, 4)                           # positionally too: the field is keyword-only
    rs = RawStats(n=10, wins=6, sum_ret=0.1, sumsq_ret=0.01, exp_wins=5.0)
    assert rs.n_thin == 0                                       # the other fields keep their defaults


def test_baseline_requires_every_count():
    with pytest.raises(TypeError, match="down"):
        Baseline(n=100, up=60, sum_ret=0.0, sumsq_ret=1.0)
    with pytest.raises(TypeError):
        Baseline()


def test_zero_gives_fresh_neutral_accumulators():
    a, b = RawStats.zero(), RawStats.zero()
    assert a == RawStats(n=0, wins=0, sum_ret=0.0, sumsq_ret=0.0, n_thin=0, exp_wins=0.0) and a is not b
    a.add(mk_pool(10, wins=6, exp_wins=5))
    assert (a.n, a.wins, a.exp_wins) == (10, 6, 5.0) and b == RawStats.zero()     # b did not move with a
    x, y = Baseline.zero(), Baseline.zero()
    assert x == Baseline(n=0, up=0, down=0, sum_ret=0.0, sumsq_ret=0.0) and x is not y
    x.add(Baseline(n=10, up=6, down=3, sum_ret=1.0, sumsq_ret=2.0))
    assert (x.n, x.up, x.down) == (10, 6, 3) and y == Baseline.zero()
    # starting a pool from zero gives the record itself, and adding zero to a record changes nothing
    rec = RawStats(n=7, wins=4, sum_ret=0.2, sumsq_ret=0.05, n_thin=3, exp_wins=3.5)
    acc = RawStats.zero()
    acc.add(rec)
    assert acc == rec
    rec.add(RawStats.zero())
    assert rec == RawStats(n=7, wins=4, sum_ret=0.2, sumsq_ret=0.05, n_thin=3, exp_wins=3.5)


def test_records_survive_pickling_and_copying():
    """raw_stats results cross process boundaries in the deep scan's worker pool."""
    import copy
    import pickle
    rs = RawStats(n=7, wins=4, sum_ret=0.2, sumsq_ret=0.05, n_thin=3, exp_wins=3.5)
    bs = Baseline(n=100, up=55, down=40, sum_ret=1.5, sumsq_ret=0.5)
    for obj in (rs, bs, RawStats.zero(), Baseline.zero()):
        assert pickle.loads(pickle.dumps(obj)) == obj and copy.deepcopy(obj) == obj and copy.copy(obj) == obj


# ---- raw_stats --------------------------------------------------------------------------------

def test_raw_stats_has_a_key_for_every_signal_and_horizon_even_when_never_fired():
    idx = pd.bdate_range("2023-01-02", periods=60)
    close = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.01, 60))), index=idx)
    fr = forward_returns(close, horizons=(5, 10))
    sig = pd.DataFrame({"fired": [i % 7 == 0 for i in range(60)], "never": [False] * 60}, index=idx)
    raw, base = raw_stats(sig, fr, {"fired": 1, "never": -1})
    assert set(raw) == {("fired", 5), ("fired", 10), ("never", 5), ("never", 10)}
    assert raw[("never", 5)] == RawStats.zero() and raw[("never", 10)] == RawStats.zero()
    assert math.copysign(1.0, raw[("never", 5)].sum_ret) == 1.0       # a bearish -1 * 0.0 must not become "-0.0"
    assert raw[("fired", 5)].n > 0
    assert set(base) == {5, 10}
    assert base[5].n == 55 and base[10].n == 50          # only bars with a valid forward return


def test_raw_stats_keys_and_counts_are_plain_python_types():
    idx = pd.bdate_range("2023-01-02", periods=40)
    close = pd.Series(np.linspace(100, 120, 40), index=idx)
    sig = pd.DataFrame({"a": np.arange(40) % 3 == 0}, index=idx)
    raw, base = raw_stats(sig, forward_returns(close, horizons=(5,)), {"a": 1})
    (key,) = raw
    (h,) = base
    assert type(key[1]) is int and type(h) is int and h == 5
    rs = raw[key]
    assert type(rs.n) is int and type(rs.wins) is int and type(rs.n_thin) is int
    assert type(rs.sum_ret) is float and type(rs.sumsq_ret) is float and type(rs.exp_wins) is float
    b = base[5]
    assert all(type(v) is int for v in (b.n, b.up, b.down)) and type(b.sum_ret) is float


def test_direction_minus_one_adjusts_returns():
    close = pd.Series([100.0, 110.0, 99.0, 108.9, 98.01, 107.811])      # +10%, -10%, +10%, -10%, +10%, (tail)
    fr = forward_returns(close, horizons=(1,))
    sig = pd.DataFrame({"bull": [True] * 6, "bear": [True] * 6})
    raw, base = raw_stats(sig, fr, {"bull": 1, "bear": -1})
    bull, bear = raw[("bull", 1)], raw[("bear", 1)]
    assert (bull.n, bull.wins) == (5, 3) and (bear.n, bear.wins) == (5, 2)
    assert bull.sum_ret == pytest.approx(0.10) and bear.sum_ret == pytest.approx(-0.10)
    assert bull.sumsq_ret == pytest.approx(0.05) and bear.sumsq_ret == pytest.approx(0.05)
    # the baseline is the raw, direction-independent record of the instrument
    assert (base[1].n, base[1].up, base[1].down) == (5, 3, 2)
    assert base[1].sum_ret == pytest.approx(0.10) and base[1].sumsq_ret == pytest.approx(0.05)


def test_baseline_counts_up_down_and_flat_bars_separately():
    close = pd.Series([100.0, 100.0, 100.0, 101.0, 101.0, 99.0, 99.0, 99.0, 100.0])
    fr = forward_returns(close, horizons=(2,))           # 0.0, 0.01, 0.01, -0.0198, -0.0198, 0.0, 0.0101 + 2 NaN
    raw, base = raw_stats(pd.DataFrame({"s": [True] * 9}), fr, {"s": 1})
    assert (base[2].n, base[2].up, base[2].down) == (7, 3, 2)           # two flat windows are neither
    raw_bear, _ = raw_stats(pd.DataFrame({"s": [True] * 9}), fr, {"s": -1})
    assert raw[("s", 2)].wins == base[2].up and raw_bear[("s", 2)].wins == base[2].down


def test_exp_wins_is_n_times_the_instruments_own_event_rate():
    close = pd.Series([100.0, 110.0, 99.0, 108.9, 98.01, 107.811])      # +10%, -10%, +10%, -10%, +10%, (tail)
    fr = forward_returns(close, horizons=(1,))
    two = [True, True, False, False, False, False]
    sig = pd.DataFrame({"bull_all": [True] * 6, "bear_all": [True] * 6, "bull_two": two, "bear_two": two})
    raw, base = raw_stats(sig, fr, {"bull_all": 1, "bear_all": -1, "bull_two": 1, "bear_two": -1})
    assert (base[1].n, base[1].up, base[1].down) == (5, 3, 2)           # it rose after 3 of 5 bars and fell after 2
    assert raw[("bull_all", 1)].exp_wins == pytest.approx(5 * 3 / 5)
    assert raw[("bear_all", 1)].exp_wins == pytest.approx(5 * 2 / 5)
    assert raw[("bull_two", 1)].exp_wins == pytest.approx(2 * 3 / 5)    # on two bars, 3/5 of them would win anyway
    assert raw[("bear_two", 1)].exp_wins == pytest.approx(2 * 2 / 5)


@pytest.mark.parametrize("direction", [1, -1])
def test_a_signal_on_every_bar_wins_exactly_as_often_as_the_instrument_does_anyway(direction):
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2019-01-01", periods=1250)
    close = pd.Series(np.round(100 * np.exp(np.cumsum(rng.normal(0, 0.002, 1250)))), index=idx)     # whole-unit prices: many flat windows
    raw, base = raw_stats(pd.DataFrame({"all": np.ones(1250, dtype=bool)}, index=idx),
                          forward_returns(close, horizons=(5, 10, 20)), {"all": direction})
    assert (base[10].n - base[10].up - base[10].down) / base[10].n > 0.3
    for h in (5, 10, 20):
        assert raw[("all", h)].wins == pytest.approx(raw[("all", h)].exp_wins, abs=1e-9)


def test_raw_stats_skips_bars_without_forward_return():
    idx = pd.bdate_range("2023-01-02", periods=30)
    close = pd.Series(np.linspace(100, 130, 30), index=idx)
    fr = forward_returns(close, horizons=(5,))
    mask = np.zeros(30, dtype=bool)
    mask[[0, 10, 26, 28, 29]] = True                      # the last three have no forward return at h=5
    raw, base = raw_stats(pd.DataFrame({"s": mask}, index=idx), fr, {"s": 1})
    assert raw[("s", 5)].n == 2 and raw[("s", 5)].wins == 2 and raw[("s", 5)].n_thin == 2
    assert base[5].n == 25
    only_tail = np.zeros(30, dtype=bool)
    only_tail[27:] = True
    raw2, _ = raw_stats(pd.DataFrame({"s": only_tail}, index=idx), fr, {"s": 1})
    assert raw2[("s", 5)] == RawStats.zero()


def test_raw_stats_ignores_non_finite_forward_returns():
    close = pd.Series([100.0, 0.0, 50.0, 60.0, 70.0, 80.0, 90.0])      # a zero price makes an infinite return
    fr = forward_returns(close, horizons=(1,))
    assert fr[1].iloc[0] == -1.0 and np.isinf(fr[1].iloc[1])
    raw, base = raw_stats(pd.DataFrame({"s": [True] * 7}), fr, {"s": 1})
    assert raw[("s", 1)].n == base[1].n == 5               # bars 0, 2, 3, 4, 5; the inf at bar 1 and the NaN tail are skipped
    assert math.isfinite(raw[("s", 1)].sum_ret) and math.isfinite(base[1].sumsq_ret)


def test_raw_stats_matches_naive_reference():
    rng = np.random.default_rng(11)
    n = 500
    idx = pd.bdate_range("2020-01-01", periods=n)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.015, n))), index=idx)
    close.iloc[100] = np.nan                              # a hole in the middle: invalid returns at 100 and at 100-h
    dens = [0.0, 0.02, 0.05, 0.1, 0.3, 0.5, 0.9, 1.0]
    sig = pd.DataFrame({f"s{i}": rng.random(n) < p for i, p in enumerate(dens)}, index=idx)
    directions = {f"s{i}": (1 if i % 2 == 0 else -1) for i in range(len(dens))}
    fr = forward_returns(close, horizons=(1, 5, 10, 20))
    raw, base = raw_stats(sig, fr, directions)
    check_against_reference(raw, base, *naive_reference(sig, fr, directions))


def test_raw_stats_realistic_shape_runs_and_matches_reference():
    rng = np.random.default_rng(12)
    n, m = 1250, 130
    idx = pd.bdate_range("2019-01-01", periods=n)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n))), index=idx)
    sig = pd.DataFrame(rng.random((n, m)) < rng.uniform(0.0, 0.2, m), index=idx,
                       columns=[f"sig{i:03d}" for i in range(m)])
    directions = {c: (1 if i % 3 else -1) for i, c in enumerate(sig.columns)}
    fr = forward_returns(close)
    raw, base = raw_stats(sig, fr, directions)
    assert len(raw) == m * len(config.HORIZONS) and set(base) == set(config.HORIZONS)
    ref_raw, ref_base = naive_reference(sig.iloc[:, :12], fr, directions)
    check_against_reference({k: v for k, v in raw.items() if k in ref_raw}, base, ref_raw, ref_base)


def test_raw_stats_nan_in_signal_frame_is_not_a_signal():
    idx = pd.bdate_range("2023-01-02", periods=30)
    close = pd.Series(np.linspace(100, 130, 30), index=idx)
    vals = np.array([1.0, np.nan, 0.0, 1.0] + [0.0] * 26)
    raw, _ = raw_stats(pd.DataFrame({"s": vals}, index=idx), forward_returns(close, horizons=(5,)), {"s": 1})
    assert raw[("s", 5)].n == 2                            # bars 0 and 3; the NaN bar is not "True"


def test_raw_stats_rejects_misaligned_frames_and_missing_directions():
    idx = pd.bdate_range("2023-01-02", periods=30)
    close = pd.Series(np.linspace(100, 130, 30), index=idx)
    fr = forward_returns(close, horizons=(5,))
    ok = pd.DataFrame({"s": [True] * 30}, index=idx)
    with pytest.raises(ValueError):
        raw_stats(ok.iloc[:-1], fr, {"s": 1})
    with pytest.raises(ValueError):
        raw_stats(ok.set_axis(idx + pd.Timedelta(days=1)), fr, {"s": 1})
    with pytest.raises(KeyError, match="no direction"):
        raw_stats(ok, fr, {})


def test_raw_stats_handles_no_signals_and_no_bars():
    idx = pd.bdate_range("2023-01-02", periods=30)
    close = pd.Series(np.linspace(100, 130, 30), index=idx)
    raw, base = raw_stats(pd.DataFrame(index=idx), forward_returns(close, horizons=(5,)), {})
    assert raw == {} and base[5].n == 25
    nothing = close.iloc[:0]
    raw, base = raw_stats(pd.DataFrame({"s": np.zeros(0, dtype=bool)}, index=nothing.index),
                          forward_returns(nothing, horizons=(5,)), {"s": 1})
    assert raw[("s", 5)] == RawStats.zero() and base[5] == Baseline.zero()


# ---- n_thin: occurrences whose forward windows do not overlap ---------------------------------

@pytest.mark.parametrize("h, expected", [(1, 7), (3, 3), (5, 2), (9, 2), (10, 1)])
def test_n_thin_takes_the_first_occurrence_then_skips_everything_closer_than_h(h, expected):
    idx = pd.bdate_range("2023-01-02", periods=40)
    close = pd.Series(np.linspace(100, 130, 40), index=idx)
    mask = np.isin(np.arange(40), [0, 1, 2, 3, 4, 5, 9])
    raw, _ = raw_stats(pd.DataFrame({"s": mask}, index=idx), forward_returns(close, horizons=(h,)), {"s": 1})
    assert raw[("s", h)].n == 7 and raw[("s", h)].n_thin == expected
    # h=3 keeps bars 0, 3, 9; h=5 keeps 0, 5; h=9 keeps 0, 9; h=10 keeps only 0


def test_n_thin_of_a_signal_on_every_bar_is_the_number_of_back_to_back_windows():
    rng = np.random.default_rng(5)
    idx = pd.bdate_range("2019-01-01", periods=1250)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1250))), index=idx)
    raw, base = raw_stats(pd.DataFrame({"s": np.ones(1250, dtype=bool)}, index=idx),
                          forward_returns(close, horizons=(10,)), {"s": 1})
    assert raw[("s", 10)].n == base[10].n == 1240
    assert raw[("s", 10)].n_thin == 124                    # bars 0, 10, 20, ... 1230


def test_n_thin_ignores_occurrences_that_have_no_valid_forward_return():
    idx = pd.bdate_range("2023-01-02", periods=40)
    close = pd.Series(np.linspace(100, 130, 40), index=idx)
    close.iloc[12] = np.nan                               # h=5: bars 7 and 12 lose their forward return
    mask = np.isin(np.arange(40), [2, 7, 12, 13, 14, 20])
    raw, _ = raw_stats(pd.DataFrame({"s": mask}, index=idx), forward_returns(close, horizons=(5,)), {"s": 1})
    assert raw[("s", 5)].n == 4                            # bars 2, 13, 14, 20
    assert raw[("s", 5)].n_thin == 3                       # 2, 13, 20 (14 is only one bar after 13); the invalid 7 and 12 never anchor a window


# ---- shrink -----------------------------------------------------------------------------------

def test_shrink_formula_and_fields():
    base = mk_base(1000, up=550, mean=0.0, sd=0.04)                       # this instrument went up 55% of the time
    pool = mk_pool(1000, wins=600, exp_wins=500)                          # class: up 60% after the signal, where its own rates say 50%
    raw = mk_raw(30, n_thin=8, wins=21, mean=0.02, sd=0.05)
    st = shrink(raw, pool, base, 10, 1)
    assert isinstance(st, SignalStats)
    assert st.n == 30 and st.n_eff == 8.0                                 # n_eff is the non-overlapping count
    assert st.win_raw == pytest.approx(0.7)
    assert st.base == pytest.approx(0.55)
    assert st.win == pytest.approx((21 + 20 * (0.55 + 0.10)) / 50)        # prior = own base rate + pool edge (600 - 500) / 1000
    assert st.edge == pytest.approx(st.win - 0.55)
    assert st.avg_ret == pytest.approx(0.02)
    assert shrink(raw, pool, base, 10, 1, k=0).win == pytest.approx(0.7)                       # k = 0: no shrinkage
    assert shrink(raw, pool, base, 10, 1, k=1_000_000).win == pytest.approx(0.65, abs=1e-4)    # huge k: the prior


def test_shrink_bearish_prior_uses_the_instruments_down_rate():
    base = mk_base(1000, up=550, mean=0.0, sd=0.04, flat=50)              # up 55%, down 40%, flat 5%
    pool = mk_pool(1000, wins=650, exp_wins=500)                          # class: fell 65% of the time after the signal, 50% by its own rates
    st = shrink(RawStats.zero(), pool, base, 10, -1)
    assert st.base == pytest.approx(0.40)
    assert st.win == pytest.approx(0.40 + 0.15)                           # n = 0: all weight on the prior
    assert st.edge == pytest.approx(0.15)


def test_without_a_pool_the_prior_is_the_instruments_own_rate():
    base = mk_base(100, up=60, mean=0.0, sd=0.03, flat=10)                # up 60%, down 30%, flat 10%
    bull = RawStats(n=4, wins=4, sum_ret=0.1, sumsq_ret=0.01, exp_wins=4 * 0.6)
    bear = RawStats(n=4, wins=4, sum_ret=0.1, sumsq_ret=0.01, exp_wins=4 * 0.3)
    assert shrink(bull, RawStats.zero(), base, 10, 1).win == pytest.approx((4 + 20 * 0.6) / 24)
    assert shrink(bear, RawStats.zero(), base, 10, -1).win == pytest.approx((4 + 20 * 0.3) / 24)


def test_a_pool_that_only_reflects_drift_gives_no_edge():
    base = mk_base(1000, up=300, mean=0.0, sd=0.04)                       # a weak stock: up 30% of the time
    pool = mk_pool(5000, wins=2750, exp_wins=2750)                        # the class's stocks rose 55% of the time, signal or not
    raw = mk_raw(10, n_thin=4, wins=3, mean=0.01, sd=0.04)
    leaky = (3 + 20 * 0.55) / 30 - 0.30                                   # shrinking to the pool's raw rate: a +0.17 "edge" for a weak stock
    assert leaky > 0.15
    st = shrink(raw, pool, base, 10, 1)
    assert st.win == pytest.approx((3 + 20 * 0.30) / 30) and st.edge == pytest.approx(0.0, abs=1e-12)


def test_pool_edge_ignores_which_instruments_the_signal_fires_on():
    """The signal does exactly what each instrument does anyway (no edge anywhere), but it fires mostly on the
    strong stock. Set against the pooled baseline rate the pool would show +0.23; instrument by instrument it is 0."""
    strong = RawStats(n=800, wins=640, sum_ret=1.0, sumsq_ret=1.0, exp_wins=800 * 0.8)    # its stock rises 80% of the time
    weak = RawStats(n=100, wins=20, sum_ret=1.0, sumsq_ret=1.0, exp_wins=100 * 0.2)       # this one 20%
    pool = RawStats.zero()
    pool.add(strong)
    pool.add(weak)
    assert pool.wins / pool.n - (0.8 + 0.2) / 2 == pytest.approx(0.2333, abs=1e-3)       # raw pooled rate vs pooled baseline rate
    st = shrink(RawStats.zero(), pool, mk_base(1000, up=500, mean=0.0, sd=0.04), 10, 1)
    assert st.edge == pytest.approx(0.0, abs=1e-12)


def test_a_never_fired_signal_gets_exactly_the_pool_edge_whatever_the_drift():
    pool = mk_pool(5000, wins=2900, exp_wins=2600)                        # pool edge (2900 - 2600) / 5000 = +0.06
    for up in (300, 520, 800):                                            # a weak, an average and a strong instrument
        st = shrink(RawStats.zero(), pool, mk_base(1000, up=up, mean=0.0, sd=0.04), 10, 1)
        assert st.edge == pytest.approx(0.06) and st.win == pytest.approx(up / 1000 + 0.06)
        assert st.n == 0 and st.n_eff == 0.0 and st.t == 0.0 and st.label == "zgomot"


def test_without_a_baseline_the_class_rate_stands_in_for_it():
    no_base = Baseline.zero()
    pool = mk_pool(1000, wins=580, exp_wins=520)                          # class: 52% by its own rates, 58% after the signal
    st = shrink(RawStats.zero(), pool, no_base, 10, 1)
    assert st.base == pytest.approx(0.52)
    assert st.win == pytest.approx(0.58) and st.edge == pytest.approx(0.06)
    st = shrink(mk_raw(10, n_thin=5, wins=7, mean=0.02, sd=0.03), pool, no_base, 10, 1)
    assert st.win == pytest.approx((7 + 20 * 0.58) / 30) and st.t == 0.0           # no baseline, no t
    bear = shrink(RawStats.zero(), mk_pool(1000, wins=500, exp_wins=430), no_base, 10, -1)    # a bearish pool already counts falls
    assert bear.base == pytest.approx(0.43) and bear.edge == pytest.approx(0.07)


def test_without_any_baseline_or_pool_the_neutral_half_is_used():
    st = shrink(mk_raw(10, n_thin=5, wins=7, mean=0.02, sd=0.03), RawStats.zero(), Baseline.zero(), 10, 1)
    assert st.base == 0.5 and st.win == pytest.approx((7 + 20 * 0.5) / 30) and st.t == 0.0
    st = shrink(RawStats.zero(), RawStats.zero(), Baseline.zero(), 10, -1)
    assert st.base == 0.5 and st.win == 0.5 and st.edge == 0.0


def test_k_zero_means_no_shrinkage_and_never_divides_by_zero():
    base = mk_base(1000, up=600, mean=0.0, sd=0.04)
    pool = mk_pool(1000, wins=650, exp_wins=550)                          # pool edge +0.10
    raw = mk_raw(40, n_thin=10, wins=30, mean=0.02, sd=0.05)
    st = shrink(raw, pool, base, 10, 1, k=0)
    assert st.win == pytest.approx(0.75) and st.win_raw == pytest.approx(0.75)
    st0 = shrink(RawStats.zero(), pool, base, 10, 1, k=0)                      # n = 0 and k = 0: weight 0
    assert st0.win == pytest.approx(0.60 + 0.10) and st0.win_raw == 0.0
    assert shrink(RawStats.zero(), RawStats.zero(), base, 10, 1, k=0).win == pytest.approx(0.60)


def test_prior_is_clipped_to_the_unit_interval():
    pool = mk_pool(1000, wins=800, exp_wins=500)                          # pool edge +0.30
    st = shrink(RawStats.zero(), pool, mk_base(1000, up=900, mean=0.0, sd=0.04), 10, 1)
    assert st.win == 1.0 and st.edge == pytest.approx(0.10)
    pool_neg = mk_pool(1000, wins=200, exp_wins=500)                      # pool edge -0.30
    st = shrink(RawStats.zero(), pool_neg, mk_base(1000, up=100, mean=0.0, sd=0.04), 10, 1)
    assert st.win == 0.0 and st.edge == pytest.approx(-0.10)


def test_bearish_baseline_counts_only_real_falls_not_flat_windows():
    base = mk_base(100, up=50, mean=0.0, sd=0.03, flat=20)                # 20 windows with no change at all
    assert shrink(RawStats.zero(), RawStats.zero(), base, 10, 1).base == pytest.approx(0.50)
    assert shrink(RawStats.zero(), RawStats.zero(), base, 10, -1).base == pytest.approx(0.30)       # not (100 - 50) / 100


# ---- the t-statistic and the labels -----------------------------------------------------------

def test_t_matches_welch_reference_on_the_actual_samples():
    df = make_ohlcv(1500, seed=7, drift=0.0004, vol=0.012)
    rng = np.random.default_rng(5)
    sig = pd.DataFrame({"s": rng.random(len(df)) < 0.1}, index=df.index)
    fr = forward_returns(df["close"])
    r = fr[10].dropna()
    fired = sig["s"].loc[r.index].to_numpy()
    for d in (1, -1):
        raw, base = raw_stats(sig, fr, {"s": d})
        st = shrink(raw[("s", 10)], RawStats.zero(), base[10], 10, d)
        x = r.to_numpy()[fired] * d
        b = r.to_numpy() * d
        n_thin = naive_thin(np.flatnonzero(fired), 10)
        assert st.n_eff == n_thin and n_thin < len(x)         # the windows of this signal do overlap
        se = math.sqrt(x.var(ddof=1) / max(n_thin, 1) + b.var(ddof=1) / max(len(b) / 10, 2))
        assert st.t == pytest.approx((x.mean() - b.mean()) / se, rel=1e-9)
        assert st.avg_ret == pytest.approx(x.mean(), rel=1e-9)


def test_t_is_zero_below_three_samples_or_without_spread():
    base = mk_base(1000, up=500, mean=0.001, sd=0.04)
    assert shrink(mk_raw(2, 2, 2, 0.05, 0.01), RawStats.zero(), base, 10, 1).t == 0.0
    assert shrink(mk_raw(3, 3, 3, 0.05, 0.01), RawStats.zero(), base, 10, 1).t != 0.0
    flat_base = Baseline(n=100, up=0, down=0, sum_ret=0.0, sumsq_ret=0.0)         # a dead instrument: no movement at all
    flat = RawStats(n=10, wins=0, sum_ret=0.0, sumsq_ret=0.0, n_thin=2, exp_wins=0.0)
    st = shrink(flat, RawStats.zero(), flat_base, 10, 1)
    assert st.t == 0.0 and st.label == "zgomot"


SE20 = math.sqrt(0.04 ** 2 / 20 + 0.04 ** 2 / 200)      # signal term n_thin = 20, baseline term N/h = 2000/10 = 200


@pytest.mark.parametrize("n, n_thin, wins, mean, t, label", [
    # n_thin = 20, N/h = 200: se = 0.009381, the baseline mean is 0.005
    (200, 20, 130, 0.030, 2.6650, "credibil"),
    (200, 20, 130, 0.005 + 2.01 * SE20, 2.01, "credibil"),         # just above t = 2
    (200, 20, 130, 0.005 + 1.99 * SE20, 1.99, "slab"),             # just below t = 2
    (200, 20, 130, 0.020, 1.5990, "slab"),
    (200, 20, 130, 0.005 + 1.01 * SE20, 1.01, "slab"),             # just above t = 1
    (200, 20, 130, 0.005 + 0.99 * SE20, 0.99, "zgomot"),           # just below t = 1
    (200, 20, 130, 0.008, 0.3198, "zgomot"),
    (200, 20, 80, 0.030, 2.6650, "zgomot"),                        # t is high but the win rate is below the baseline's: no edge, no credit
    # the independent occurrences, not the raw count, decide how sure we are
    (100, 10, 65, 0.035, 2.3146, "credibil"),                      # n_thin = 10 exactly: enough
    (100, 9, 65, 0.035, 2.2010, "slab"),                           # n_thin = 9: t is fine but the sample is too small to call it credible
    (200, 50, 130, 0.020, 2.3717, "credibil"),                     # 200 occurrences of which 50 are independent: t 2.37, where n / h = 20 would say 1.60
    (200, 0, 130, 0.030, 0.6234, "zgomot"),                        # an unknown n_thin counts as one observation
])
def test_label_thresholds_and_t_values(n, n_thin, wins, mean, t, label):
    base = mk_base(2000, up=1000, mean=0.005, sd=0.04)
    st = shrink(mk_raw(n, n_thin, wins, mean, 0.04), RawStats.zero(), base, 10, 1)
    assert st.t == pytest.approx(t, abs=1e-3)
    assert st.label == label, (st.t, st.edge, st.n_eff)


def test_negative_t_is_never_credible():
    base = mk_base(2000, up=1000, mean=0.005, sd=0.04)
    st = shrink(mk_raw(300, 30, 200, -0.03, 0.04), RawStats.zero(), base, 10, 1)      # wins a lot, but loses money
    assert st.t < -2 and st.label == "zgomot"


def test_baseline_term_uses_the_overlap_of_the_horizon():
    base = mk_base(2000, up=1000, mean=0.005, sd=0.04)
    raw = mk_raw(200, 20, 130, 0.03, 0.04)
    t5 = shrink(raw, RawStats.zero(), base, 5, 1).t
    t20 = shrink(raw, RawStats.zero(), base, 20, 1).t
    assert t5 == pytest.approx(0.025 / math.sqrt(0.0016 / 20 + 0.0016 / 400), rel=1e-9)
    assert t20 == pytest.approx(0.025 / math.sqrt(0.0016 / 20 + 0.0016 / 100), rel=1e-9)
    assert t5 > t20 > 0                                                       # longer windows overlap more: less sure


def test_bearish_planted_edge_is_detected():
    n = 3000
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2012-01-02", periods=n)
    sig_mask = rng.random(n) < 0.08
    rets = rng.normal(0, 0.01, n)
    for i in np.where(sig_mask)[0]:
        rets[i + 1:i + 11] -= 0.004          # after the signal, drift down for 10 bars
    close = pd.Series(100 * np.exp(np.cumsum(rets)), index=idx)
    sig = pd.DataFrame({"bad": sig_mask}, index=idx)
    raw, base = raw_stats(sig, forward_returns(close), {"bad": -1})
    st = shrink(raw[("bad", 10)], RawStats.zero(), base[10], 10, -1)
    assert st.label == "credibil" and st.edge > 0.1 and st.avg_ret > 0
    # read the other way round it is no edge at all
    raw_up, _ = raw_stats(sig, forward_returns(close), {"bad": 1})
    st_up = shrink(raw_up[("bad", 10)], RawStats.zero(), base[10], 10, 1)
    assert st_up.label == "zgomot" and st_up.edge < 0


# ---- S1: the instrument's drift must not leak into the edge ------------------------------------

def test_instrument_drift_does_not_leak_into_the_edge():
    """60 random walks with drifts from falling to rising and a signal that is pure noise. Shrinking each
    towards its own baseline plus the pool's edge leaves edges that are noise, uncorrelated with how often the
    instrument went up; shrinking towards the pool's raw win rate would make weak stocks look like buys."""
    rng = np.random.default_rng(31)
    t_bars = 1250
    idx = pd.bdate_range("2019-01-01", periods=t_bars)
    per_inst = []                                                   # (raw of the sparse signal, baseline)
    pool_sparse, pool_common = RawStats.zero(), RawStats.zero()
    for drift in np.linspace(-0.0015, 0.0025, 60):
        close = pd.Series(100 * np.exp(np.cumsum(rng.normal(drift, 0.012, t_bars))), index=idx)
        sig = pd.DataFrame({"sparse": rng.random(t_bars) < 0.03, "common": rng.random(t_bars) < 0.25}, index=idx)
        raw, base = raw_stats(sig, forward_returns(close, horizons=(10,)), {"sparse": 1, "common": 1})
        per_inst.append((raw[("sparse", 10)], base[10]))
        pool_sparse.add(raw[("sparse", 10)])
        pool_common.add(raw[("common", 10)])
    up_rates = np.array([b.up / b.n for _, b in per_inst])
    assert up_rates.min() < 0.4 < 0.7 < up_rates.max()             # the instruments really differ
    edges = [shrink(r, pool_sparse, b, 10, 1).edge for r, b in per_inst]
    assert abs(np.corrcoef(edges, up_rates)[0, 1]) < 0.3
    # a signal that never fired on an instrument: its edge is the pool's edge, the same for strong and weak stocks
    never = [shrink(RawStats.zero(), pool_common, b, 10, 1).edge for _, b in per_inst]
    assert max(never) - min(never) < 1e-9
    assert abs(never[0]) < 0.01


def test_pool_edge_is_not_biased_by_a_state_signal_that_follows_the_drift():
    """'Close above its 50-bar SMA' on 60 random walks with very different drifts. It fires far more often on rising
    instruments, yet says nothing about the next 10 bars once an instrument's drift is known: no edge on any of them.
    Pooled naively (the pool's win rate against the pooled baseline rate) it still shows an edge of +0.05 to +0.07
    (40 seeds), because its occurrences pile up on instruments that went up anyway. Summed instrument by instrument
    the pool edge is about 0 (-0.009 to +0.005 over the same seeds)."""
    rng = np.random.default_rng(200)
    t_bars = 1250
    idx = pd.bdate_range("2019-01-01", periods=t_bars)
    pool, bases = RawStats.zero(), []
    for drift in np.linspace(-0.002, 0.003, 60):
        close = pd.Series(100 * np.exp(np.cumsum(rng.normal(drift, 0.012, t_bars))), index=idx)
        sig = pd.DataFrame({"above": (close > close.rolling(50).mean()).to_numpy()}, index=idx)
        raw, base = raw_stats(sig, forward_returns(close, horizons=(10,)), {"above": 1})
        pool.add(raw[("above", 10)])
        bases.append(base[10])
    pooled_up_rate = sum(b.up for b in bases) / sum(b.n for b in bases)
    naive_edge = pool.wins / pool.n - pooled_up_rate
    pool_edge = (pool.wins - pool.exp_wins) / pool.n
    assert naive_edge > 0.04                                        # the scenario really has the bias ...
    assert abs(pool_edge) < 0.02                                    # ... and the pool edge is free of it
    never = [shrink(RawStats.zero(), pool, b, 10, 1).edge for b in bases]
    assert max(never) - min(never) < 1e-9 and abs(never[0]) < 0.02


# ---- S3: flat bars -----------------------------------------------------------------------------

@pytest.mark.parametrize("direction", [1, -1])
def test_signal_on_every_bar_has_no_edge_even_when_many_windows_are_flat(direction):
    """A stale price: a good share of the 10-day windows end exactly where they started. A signal that fires on
    every bar can have no edge, for the up side or the down side."""
    rng = np.random.default_rng(7)
    t_bars = 1250
    idx = pd.bdate_range("2019-01-01", periods=t_bars)
    close = pd.Series(np.round(100 * np.exp(np.cumsum(rng.normal(0, 0.002, t_bars)))), index=idx)     # whole-unit prices
    raw, base = raw_stats(pd.DataFrame({"all": np.ones(t_bars, dtype=bool)}, index=idx),
                          forward_returns(close, horizons=(10,)), {"all": direction})
    b = base[10]
    assert (b.n - b.up - b.down) / b.n > 0.3                        # the scenario really is full of flat windows
    st = shrink(raw[("all", 10)], RawStats.zero(), b, 10, direction)
    assert abs(st.edge) < 0.01
    assert st.base == pytest.approx((b.up if direction > 0 else b.down) / b.n)


# ---- S2: the t-statistic must be neither inflated nor needlessly timid -------------------------

CAL_H = 10


def iid_signal(p):
    return lambda rng, t_bars: rng.random(t_bars) < p


def persistent_signal(p, mean_run):
    """Random on/off signal that stays on (or off) for a while, like a trend or volatility state: geometric
    run lengths, mean `mean_run` bars on, overall density p."""
    def make(rng, t_bars):
        runs = t_bars // 2 + 2
        on = rng.geometric(1 / mean_run, runs)
        off = rng.geometric(p / (mean_run * (1 - p)), runs)
        lengths = np.empty(2 * runs, dtype=np.int64)
        lengths[0::2], lengths[1::2] = off, on
        return np.repeat(np.tile([False, True], runs), lengths)[:t_bars]
    return make


def validated_signals(make_signal, seed, planted=0.0, n_inst=200, t_bars=1250):
    """One signal on `n_inst` driftless random walks, run through raw_stats and shrink at h = 10. `planted` adds
    that much return to each of the h bars after every signal bar. Returns the SignalStats of every instrument."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2019-01-01", periods=t_bars)
    out = []
    for _ in range(n_inst):
        sig = make_signal(rng, t_bars)
        rets = rng.normal(0.0, 0.01, t_bars)
        if planted:
            rets[1:] += planted * np.convolve(sig.astype(float), np.ones(CAL_H))[:t_bars - 1]
        close = pd.Series(100 * np.exp(np.cumsum(rets)), index=idx)
        raw, base = raw_stats(pd.DataFrame({"s": sig}, index=idx), forward_returns(close, horizons=(CAL_H,)), {"s": 1})
        out.append(shrink(raw[("s", CAL_H)], RawStats.zero(), base[CAL_H], CAL_H, 1))
    return out


@pytest.mark.parametrize("mean_run", [3, 8, 20])
def test_t_is_calibrated_for_persistent_signals_without_edge(mean_run):
    """200 instruments x 1250 bars, a random signal at 10% density that stays on for a few bars at a time, no edge:
    t should look like a standard normal (sd about 1, a few percent at or above 2). Measured over seeds 11-13:
    sd 0.83-0.85 / 0.93-1.05 / 0.95-1.00 and 0.5-3.5% at or above 2 for runs of about 3 / 8 / 20 bars. The old
    n / h formula gave sd 0.52-0.54 for runs of 3 (it is the shorter runs that tell the two apart)."""
    ts = np.array([s.t for s in validated_signals(persistent_signal(0.10, mean_run), seed=11)])
    assert 0.7 <= ts.std(ddof=1) <= 1.4
    assert np.mean(ts >= 2) <= 0.08


def test_t_is_conservative_but_not_degenerate_for_iid_random_signals():
    """A signal that flips on and off independently on each bar: its bars are spread over the whole series and are
    part of the baseline, which Welch's independent-samples formula counts twice, so t comes out timid but safe.
    Measured over seeds 11-14: sd 0.54-0.59 and nothing at or above 2. The old n / h formula gave sd 0.28."""
    ts = np.array([s.t for s in validated_signals(iid_signal(0.10), seed=11)])
    assert 0.45 <= ts.std(ddof=1) <= 1.4
    assert np.mean(ts >= 2) <= 0.08


def test_a_planted_edge_is_still_credible_after_thinning():
    stats = validated_signals(iid_signal(0.10), seed=11, planted=0.003)
    assert np.mean([s.label == "credibil" for s in stats]) >= 0.9
    assert all(s.edge > 0 for s in stats) and min(s.n_eff for s in stats) >= config.CREDIBLE_N_EFF


# ---- sentence_ro ------------------------------------------------------------------------------

SENT_BASE = Baseline(n=1000, up=540, down=460, sum_ret=1.0, sumsq_ret=1.0)


def sent(n, wins=None, direction=1, name="NVDA", label="Ciocan", horizon=10):
    wins = n // 2 if wins is None else wins
    own = n * (0.54 if direction > 0 else 0.46)                          # what SENT_BASE's own rates would give
    st = shrink(RawStats(n=n, wins=wins, sum_ret=0.1 * n, sumsq_ret=0.01 * n, exp_wins=own), RawStats.zero(),
                SENT_BASE, horizon, direction)
    return sentence_ro(name, label, st, horizon, direction)


@pytest.mark.parametrize("n, count", [
    (1, "1 caz"), (2, "2 cazuri"), (5, "5 cazuri"), (19, "19 cazuri"),
    (20, "20 de cazuri"), (21, "21 de cazuri"), (38, "38 de cazuri"), (99, "99 de cazuri"), (100, "100 de cazuri"),
    # Romanian puts "de" by the last two digits: 101-119 -> no "de", 120 -> "de"
    (101, "101 cazuri"), (119, "119 cazuri"), (120, "120 de cazuri"), (1000, "1000 de cazuri"), (1005, "1005 cazuri"),
])
def test_sentence_ro_plural_forms(n, count):
    assert f" din {count} (de obicei: 54%)." in sent(n)


def test_sentence_ro_exact_text_and_direction():
    st = shrink(RawStats(n=38, wins=23, sum_ret=0.5, sumsq_ret=0.2, exp_wins=20.52), RawStats.zero(), SENT_BASE, 10, 1)
    assert sentence_ro("NVDA", "Ciocan", st, 10, 1) == (
        "Pe NVDA, după „Ciocan”, prețul a fost mai sus peste 10 zile în 61% din 38 de cazuri (de obicei: 54%).")
    st_bear = shrink(RawStats(n=38, wins=23, sum_ret=0.5, sumsq_ret=0.2, exp_wins=17.48), RawStats.zero(), SENT_BASE, 10, -1)
    assert sentence_ro("NVDA", "Stea căzătoare", st_bear, 10, -1) == (
        "Pe NVDA, după „Stea căzătoare”, prețul a fost mai jos peste 10 zile în 61% din 38 de cazuri (de obicei: 46%).")


def test_sentence_ro_bearish_usual_rate_is_the_real_down_rate():
    flat_base = Baseline(n=1000, up=400, down=300, sum_ret=1.0, sumsq_ret=1.0)       # 30% of the windows are flat
    st = shrink(RawStats(n=38, wins=23, sum_ret=0.5, sumsq_ret=0.2, exp_wins=11.4), RawStats.zero(), flat_base, 10, -1)
    assert "(de obicei: 30%)" in sentence_ro("NVDA", "Stea căzătoare", st, 10, -1)


def test_sentence_ro_uses_the_raw_rate_not_the_shrunk_one():
    st = shrink(RawStats(n=5, wins=5, sum_ret=0.1, sumsq_ret=0.01, exp_wins=2.7), mk_pool(1000, wins=500, exp_wins=500),
                SENT_BASE, 10, 1)
    assert st.win < 0.7                                                     # shrunk towards the prior
    s = sentence_ro("NVDA", "Ciocan", st, 10, 1)
    assert "în 100% din 5 cazuri" in s


def test_sentence_ro_rounds_half_up_to_whole_percent():
    def with_rates(win_raw, base):
        return SignalStats(n=40, n_eff=4.0, win=win_raw, win_raw=win_raw, base=base, edge=0.0, avg_ret=0.0, t=0.0,
                           label="zgomot")
    assert "în 13% din" in sentence_ro("X", "y", with_rates(0.125, 0.5), 10, 1)         # 12.5 -> 13 (not banker's 12)
    assert "în 29% din" in sentence_ro("X", "y", with_rates(0.285, 0.5), 10, 1)         # 28.499999999999996 in floats
    assert "(de obicei: 46%)" in sentence_ro("X", "y", with_rates(0.5, 0.455), 10, 1)   # 45.5 -> 46
    assert "în 0% din" in sentence_ro("X", "y", with_rates(0.0, 0.5), 10, 1)
    assert "în 100% din" in sentence_ro("X", "y", with_rates(1.0, 0.5), 10, 1)


def test_sentence_ro_horizon_phrase_follows_romanian_numerals():
    assert " peste 5 zile " in sent(38, horizon=5)
    assert " peste 10 zile " in sent(38, horizon=10)
    assert " peste 20 de zile " in sent(38, horizon=20)
    assert " peste 1 zi " in sent(38, horizon=1)


def test_sentence_ro_when_the_signal_never_fired():
    st = shrink(RawStats.zero(), mk_pool(500, wins=300, exp_wins=250), SENT_BASE, 10, 1)
    assert sentence_ro("NVDA", "Ciocan", st, 10, 1) == (
        "Semnal rar: nu a mai apărut pe NVDA; statistica vine din restul pieței.")
    assert sentence_ro("BRD", "Ciocan", st, 10, -1).startswith("Semnal rar: nu a mai apărut pe BRD;")
