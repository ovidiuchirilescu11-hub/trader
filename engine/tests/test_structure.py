import numpy as np
import pandas as pd
import pytest

from conftest import frame_from_rows, make_ohlcv
from trader.analysis import indicators as ind
from trader.analysis.pivots import Pivot, known_pivots, pivots_known_by
from trader.analysis.structure import (_default_trend, _trend_inputs, bos_choch, fvg, ob_retest, open_fvgs,
                                       order_blocks, trend_state)


def stair_up(n_steps=8):
    """Up legs of green candles and pull-backs of red candles, each step 5 points higher."""
    rows, p = [], 100.0
    for _ in range(n_steps):
        for q in np.linspace(p, p + 10, 6):
            rows.append((q - 0.3, q + 0.4, q - 0.4, q))     # bullish
        for q in np.linspace(p + 10, p + 5, 4):
            rows.append((q + 0.3, q + 0.4, q - 0.4, q))     # bearish
        p += 5
    return frame_from_rows(rows)


def test_trend_state_up_on_staircase():
    df = stair_up()
    di = ind.compute_all(df)
    ts = trend_state(di, known_pivots(df, k=2), warmup=0)            # 80 bars: shorter than the warm-up
    assert ts.iloc[-1] == 1
    # rows are (open, high, low, close, volume): frame_from_rows adds the volume column
    down = frame_from_rows([(o, h, l, c) for (o, h, l, c, _v) in reversed(list(df.itertuples(index=False, name=None)))])
    dd = ind.compute_all(down)
    assert trend_state(dd, known_pivots(down, k=2), warmup=0).iloc[-1] == -1


def test_bos_up_fires_on_breaking_last_swing_high():
    df = stair_up()
    di = ind.compute_all(df)
    piv = known_pivots(df, k=2)
    ts = trend_state(di, piv, warmup=0)
    ev = bos_choch(df, piv, ts)
    assert ev["bos_up"].sum() >= 3
    assert not ev["bos_down"].iloc[-10:].any()


def test_fvg_detection():
    rows = [(100, 101, 99, 100.5), (101, 106, 100.8, 105.5), (106, 108, 103, 107)]   # low[2]=103 > high[0]=101
    df = frame_from_rows(rows)
    f = fvg(df)
    assert bool(f["fvg_up"].iloc[2])
    assert f["fvg_bot"].iloc[2] == 101 and f["fvg_top"].iloc[2] == 103
    assert open_fvgs(df)[0]["dir"] == 1


def test_order_blocks_have_bounds():
    df = stair_up()
    obs = order_blocks(df, known_pivots(df, k=2))
    assert obs and all(o["top"] >= o["bot"] for o in obs)


def test_structure_no_lookahead():
    df = make_ohlcv(300, seed=9, vol=0.02)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=5)
    full = bos_choch(df, piv, trend_state(di, piv))
    dc = df.iloc[:220]
    dic = ind.compute_all(dc)
    pc = known_pivots(dc, k=5)
    cut = bos_choch(dc, pc, trend_state(dic, pc))
    pd.testing.assert_series_equal(full.iloc[219], cut.iloc[219], check_names=False)


# ------------------------------------------------------------------------------------------- helpers

AXIS = 200.0


def mirror(df: pd.DataFrame, axis: float = AXIS) -> pd.DataFrame:
    """Price mirror image (p -> axis - p): every bullish structure becomes the bearish one."""
    return pd.DataFrame({"open": axis - df["open"], "high": axis - df["low"], "low": axis - df["high"],
                         "close": axis - df["close"], "volume": df["volume"]}, index=df.index)


def mirror_pivots(pivots: list[Pivot], axis: float = AXIS) -> list[Pivot]:
    return [Pivot(p.pos, p.known_pos, axis - p.price, "L" if p.kind == "H" else "H") for p in pivots]


def flat_trend(df: pd.DataFrame, values=None) -> pd.Series:
    vals = np.zeros(len(df)) if values is None else np.asarray(values)
    return pd.Series(vals, index=df.index).astype("int8")


def with_rally(rows: list[tuple], n: int, step: float) -> list[tuple]:
    """Append n strong candles moving `step` per bar from the last close."""
    rows = list(rows)
    p = rows[-1][3]
    for _ in range(n):
        o, c = p, p + step
        rows.append((o, max(o, c) + 0.4, min(o, c) - 0.4, c))
        p = c
    return rows


def rows_of(df: pd.DataFrame) -> list[tuple]:
    return list(df[["open", "high", "low", "close"]].itertuples(index=False, name=None))


def assert_last_bar_reproduced(full, at_cut, cuts):
    """Dense lookahead check: for every cut c, at_cut(c) is computed from inputs truncated at bar c-1
    (rows < c, pivots known by c-1) and its last row must equal full's row c-1."""
    def same(a, b) -> bool:
        return a.equals(b) if isinstance(a, pd.Series) else a == b      # Series.equals: NaN-aware

    bad = [c - 1 for c in cuts if not same(at_cut(c).iloc[-1], full.iloc[c - 1])]
    assert not bad, f"value changes once later bars are added (lookahead) at bars {bad[:10]}"


def random_case(n, seed, k=5):
    """(df, indicators, pivots, trend) for a random walk. Sliced indicators equal recomputed ones
    (indicators are prefix-exact), so dense checks can slice them instead of recomputing."""
    df = make_ohlcv(n, seed=seed, vol=0.02)
    di = ind.compute_all(df)
    piv = known_pivots(df, k=k)
    return df, di, piv, trend_state(di, piv)


# ---------------------------------------------------------------------------------------- trend_state

def test_trend_state_scoring_and_adx_gate():
    idx = pd.bdate_range("2024-01-01", periods=6)
    # every EMA term is +1 -> score 3 until both swing pairs are known and rising (bar 3) -> score 4
    di = pd.DataFrame({"close": 11.0, "ema20": 10.5, "ema50": 10.0, "ema200": 9.0,
                       "adx": [20.0, 10.0, np.nan, 10.0, np.nan, 30.0]}, index=idx)
    piv = [Pivot(0, 2, 10.0, "H"), Pivot(0, 2, 5.0, "L"), Pivot(1, 3, 11.0, "H"), Pivot(1, 3, 6.0, "L")]
    ts = trend_state(di, piv, warmup=0)
    assert ts.dtype == np.int8
    assert ts.tolist() == [1, 0, 0, 1, 1, 1]          # weak ADX (< 15 or NaN) needs |score| == 4
    # the mirror image is a down-trend
    dm = pd.DataFrame({"close": 9.0, "ema20": 9.5, "ema50": 10.0, "ema200": 11.0, "adx": di["adx"]}, index=idx)
    assert trend_state(dm, mirror_pivots(piv, 20.0), warmup=0).tolist() == [-1, 0, 0, -1, -1, -1]


def test_trend_state_swing_term_needs_both_pairs_and_known_pivots():
    idx = pd.bdate_range("2024-01-01", periods=5)
    di = pd.DataFrame({"close": 10.0, "ema20": 10.0, "ema50": 10.0, "ema200": 10.0, "adx": 30.0}, index=idx)
    rising = [Pivot(0, 1, 10.0, "H"), Pivot(0, 1, 5.0, "L"), Pivot(1, 2, 11.0, "H"), Pivot(1, 2, 6.0, "L")]
    # EMA terms are 0, so the swing term alone (|score| <= 1) never makes a trend
    assert trend_state(di, rising, warmup=0).tolist() == [0] * 5
    di2 = di.assign(close=11.0, ema20=10.5, ema200=9.5)                     # EMA terms +3
    assert trend_state(di2, rising, warmup=0).tolist() == [1] * 5           # strong ADX: 3 is enough
    # highs rising but lows falling -> swing term 0, and a falling pair alone does not subtract
    mixed = [Pivot(0, 1, 10.0, "H"), Pivot(0, 1, 6.0, "L"), Pivot(1, 2, 11.0, "H"), Pivot(1, 2, 5.0, "L")]
    di3 = di2.assign(adx=5.0)                                                # weak ADX: needs 4
    assert trend_state(di3, mixed, warmup=0).tolist() == [0] * 5
    assert trend_state(di3, rising, warmup=0).tolist() == [0, 0, 1, 1, 1]   # known only from bar 2


def test_trend_state_warmup_zeroes_the_first_bars():
    _, di, piv, gated = random_case(420, 9)                  # default warmup=200
    raw = trend_state(di, piv, warmup=0)
    assert (raw.iloc[:200] != 0).sum() > 50                   # the seeded EMAs / ADX "trend" from bar 1 ...
    assert not gated.iloc[:200].any()                        # ... which the warm-up hides
    pd.testing.assert_series_equal(gated.iloc[200:], raw.iloc[200:])
    w50 = trend_state(di, piv, warmup=50)
    assert not w50.iloc[:50].any()
    pd.testing.assert_series_equal(w50.iloc[50:], raw.iloc[50:])
    b = int(np.flatnonzero(raw.to_numpy())[5])               # a bar with a raw state: pin the boundary
    assert trend_state(di, piv, warmup=b + 1).iloc[b] == 0   # bars 0 .. warmup-1 are gated
    assert trend_state(di, piv, warmup=b).iloc[b] == raw.iloc[b] != 0
    assert not trend_state(di, piv, warmup=10_000).any()     # longer than the frame: all 0


@pytest.mark.parametrize("n", [150, 700])
def test_default_trend_is_the_compute_all_trend(n):
    df = make_ohlcv(n, seed=4, vol=0.02)
    piv = known_pivots(df, k=5)
    full = ind.compute_all(df)
    lean = _trend_inputs(df)
    pd.testing.assert_frame_equal(lean, full[list(lean.columns)], check_exact=True)   # bit for bit
    ts = trend_state(full, piv)
    pd.testing.assert_series_equal(_default_trend(df, piv), ts)
    # so the default-trend paths of order_blocks / ob_retest give what an explicit compute_all trend gives
    assert order_blocks(df, piv, max_age=n) == order_blocks(df, piv, max_age=n, trend=ts)
    assert order_blocks(df, piv, upto=n // 2, max_age=n) == order_blocks(df, piv, upto=n // 2, max_age=n, trend=ts)
    pd.testing.assert_frame_equal(ob_retest(df, piv), ob_retest(df, piv, trend=ts))


@pytest.mark.parametrize("seed", [9, 21])
def test_trend_state_no_lookahead(seed):
    df, di, piv, full = random_case(420, seed)
    assert set(full.unique()) <= {-1, 0, 1} and (full != 0).sum() > 50
    for cut in (60, 150, 233, 340, 419):                     # end to end: everything recomputed on the cut
        dc = df.iloc[:cut]
        part = trend_state(ind.compute_all(dc), known_pivots(dc, k=5))
        pd.testing.assert_series_equal(full.iloc[:cut], part)
    assert_last_bar_reproduced(full, lambda c: trend_state(di.iloc[:c], pivots_known_by(piv, c - 1)),
                               range(1, len(df) + 1))


# -------------------------------------------------------------------------------------------- bos/choch

def bos_frame():
    closes = [10.0, 11.0, 11.8, 11.0, 10.5, 11.5, 12.3, 11.6, 12.4, 11.0, 12.0, 12.7, 12.2]
    rows = [(c, c + 0.2, c - 0.2, c) for c in closes]
    rows[2] = (11.8, 12.0, 11.6, 11.8)
    rows[8] = (12.4, 12.5, 12.2, 12.4)
    df = frame_from_rows(rows)
    piv = [Pivot(2, 4, 12.0, "H"), Pivot(8, 10, 12.5, "H")]
    trend = flat_trend(df, [0] * 10 + [-1, 1, 1])       # flips on the break bar: the rule reads trend[t-1]
    return df, piv, trend


def test_bos_choch_each_level_fires_once_and_trend_picks_the_kind():
    df, piv, trend = bos_frame()
    ev = bos_choch(df, piv, trend)
    assert list(ev.columns) == ["bos_up", "bos_down", "choch_up", "choch_down"]
    assert all(dt == bool for dt in ev.dtypes)
    assert list(np.flatnonzero(ev["bos_up"])) == [6]        # bar 8 re-crosses 12.0: the level already fired
    assert list(np.flatnonzero(ev["choch_up"])) == [11]     # new level 12.5 broken while trend[t-1] == -1
    assert not ev["bos_down"].any() and not ev["choch_down"].any()
    # mirror image: the same breaks downwards
    evm = bos_choch(mirror(df), mirror_pivots(piv), flat_trend(df, -trend.to_numpy()))
    assert list(np.flatnonzero(evm["bos_down"])) == [6]
    assert list(np.flatnonzero(evm["choch_down"])) == [11]
    assert not evm["bos_up"].any() and not evm["choch_up"].any()


def test_bos_needs_the_level_known_on_the_previous_bar():
    df, piv, trend = bos_frame()
    late = [Pivot(2, 6, 12.0, "H")]                          # known only at bar 6: usable from bar 7
    ev = bos_choch(df, late, trend)
    assert list(np.flatnonzero(ev["bos_up"])) == [8]


def test_choch_on_trend_reversal():
    down = mirror(stair_up(), 250.0)                         # 150 -> 105, lower highs and lower lows
    df = frame_from_rows(with_rally(rows_of(down), 10, 3.0))
    piv = known_pivots(df, k=2)
    ts = trend_state(ind.compute_all(df), piv, warmup=0)    # 90 bars: shorter than the warm-up
    ev = bos_choch(df, piv, ts)
    assert ts.iloc[79] == -1
    assert not ev["choch_up"].iloc[:80].any()
    ups = np.flatnonzero((ev["bos_up"] | ev["choch_up"]).to_numpy()[80:]) + 80
    assert len(ups) >= 1 and ev["choch_up"].iloc[ups[0]]    # the first break up after the down-trend is a CHoCH
    # mirror: an up-trend broken downwards
    dfm = mirror(df, 300.0)
    pm = known_pivots(dfm, k=2)
    evm = bos_choch(dfm, pm, trend_state(ind.compute_all(dfm), pm, warmup=0))
    dns = np.flatnonzero((evm["bos_down"] | evm["choch_down"]).to_numpy()[80:]) + 80
    assert len(dns) >= 1 and evm["choch_down"].iloc[dns[0]]


@pytest.mark.parametrize("seed", [9, 14])
def test_bos_choch_no_lookahead_prefix(seed):
    df, di, piv, ts = random_case(400, seed)
    full = bos_choch(df, piv, ts)
    assert full.to_numpy().sum() >= 5
    for cut in (120, 260, 399):
        dc = df.iloc[:cut]
        pc = known_pivots(dc, k=5)
        part = bos_choch(dc, pc, trend_state(ind.compute_all(dc), pc))
        pd.testing.assert_frame_equal(full.iloc[:cut], part)
    assert_last_bar_reproduced(full, lambda c: bos_choch(df.iloc[:c], pivots_known_by(piv, c - 1), ts.iloc[:c]),
                               range(1, len(df) + 1))


# --------------------------------------------------------------------------------------------- FVG

def fvg_rows():
    return [(100, 101, 99, 100.5), (101, 106, 100.8, 105.5), (106, 108, 103, 107),   # up gap [101, 103] at 2
            (107, 107.5, 102, 102.5),         # low 102 enters the gap but stays above its bottom
            (102.5, 103, 100.9, 101.5)]       # low 100.9 <= 101: filled


def test_fvg_columns_and_down_gap():
    df = frame_from_rows(fvg_rows())
    f = fvg(df)
    assert list(f.columns) == ["fvg_up", "fvg_down", "fvg_top", "fvg_bot"]
    assert f["fvg_up"].tolist() == [False, False, True, False, False]
    assert not f["fvg_down"].any()
    assert f["fvg_top"].isna().sum() == 4
    fm = fvg(mirror(df))
    assert fm["fvg_down"].tolist() == [False, False, True, False, False]
    assert fm["fvg_top"].iloc[2] == pytest.approx(AXIS - 101) and fm["fvg_bot"].iloc[2] == pytest.approx(AXIS - 103)


def test_open_fvgs_fill_logic():
    df = frame_from_rows(fvg_rows())
    assert open_fvgs(df, upto=3) == [{"pos": 2, "dir": 1, "top": 103.0, "bot": 101.0}]   # partial fill: open
    assert open_fvgs(df) == []                                                           # filled at bar 4
    assert open_fvgs(df, upto=1) == []                                                   # not formed yet
    assert open_fvgs(df, upto=3, max_age=0) == []                                        # older than max_age
    assert len(open_fvgs(df, upto=3, max_age=1)) == 1
    assert open_fvgs(df, upto=-2) == open_fvgs(df, upto=3)                               # negative = from the end
    with pytest.raises(IndexError):
        open_fvgs(df, upto=5)
    dm = mirror(df)
    gaps = open_fvgs(dm, upto=3)
    assert [(g["pos"], g["dir"]) for g in gaps] == [(2, -1)]
    assert gaps[0]["top"] == pytest.approx(AXIS - 101) and gaps[0]["bot"] == pytest.approx(AXIS - 103)
    assert open_fvgs(dm) == []


def test_fvg_min_size_in_atr_units():
    df = frame_from_rows(fvg_rows())                          # one up gap [101, 103] at bar 2: size 2

    def atr(v):
        return pd.Series(v, index=df.index, dtype=float)

    pd.testing.assert_frame_equal(fvg(df, atr=atr(8.0)), fvg(df))          # floor 0.25 * 8 = 2: kept (>=)
    small = fvg(df, atr=atr(16.0))                                          # floor 4 > 2: not a gap
    assert not small[["fvg_up", "fvg_down"]].to_numpy().any()
    assert small[["fvg_top", "fvg_bot"]].isna().all().all()
    assert fvg(df, atr=atr(16.0), min_size_atr=0.125)["fvg_up"].iloc[2]    # floor 2 again
    assert fvg(df, atr=atr([1e9, 1e9, 8.0, 1e9, 1e9]))["fvg_up"].iloc[2]   # the ATR of the gap bar counts
    assert not fvg(df, atr=atr(np.nan))["fvg_up"].any()                     # unknown size: not counted
    # open_fvgs applies the same rule
    assert open_fvgs(df, upto=3, atr=atr(8.0)) == open_fvgs(df, upto=3) != []
    assert open_fvgs(df, upto=3, atr=atr(16.0)) == []
    # down gaps (mirror image, also of size 2)
    dm = mirror(df)
    assert fvg(dm, atr=atr(8.0))["fvg_down"].iloc[2] and not fvg(dm, atr=atr(16.0))["fvg_down"].any()
    assert len(open_fvgs(dm, upto=3, atr=atr(8.0))) == 1 and open_fvgs(dm, upto=3, atr=atr(16.0)) == []


def test_open_fvgs_no_lookahead():
    df = make_ohlcv(400, seed=5, vol=0.03)
    atr = ind.atr(df)
    hits = sized = 0
    for upto in range(2, len(df)):
        full = open_fvgs(df, upto=upto, max_age=80)
        assert full == open_fvgs(df.iloc[:upto + 1], max_age=80), upto
        big = open_fvgs(df, upto=upto, max_age=80, atr=atr)
        assert big == open_fvgs(df.iloc[:upto + 1], max_age=80, atr=atr.iloc[:upto + 1]), upto
        hits += len(full)
        sized += len(big)
    assert hits > 50 and 0 < sized < hits
    for f, at_cut in ((fvg(df), lambda c: fvg(df.iloc[:c])),
                      (fvg(df, atr=atr), lambda c: fvg(df.iloc[:c], atr=atr.iloc[:c]))):
        assert_last_bar_reproduced(f, at_cut, range(1, len(df) + 1))
    raw, sized_f = fvg(df), fvg(df, atr=atr)
    assert 0 < sized_f["fvg_up"].sum() < raw["fvg_up"].sum()


# ------------------------------------------------------------------------------------- order blocks

OB_ROWS = [
    (10.0, 10.5, 9.5, 10.2),
    (10.2, 11.0, 10.0, 10.8),
    (10.8, 12.0, 10.6, 11.5),     # 2: swing high 12.0
    (11.5, 11.8, 11.0, 11.2),
    (11.2, 11.4, 10.4, 10.6),     # 4: last bearish candle before the break -> bullish OB [10.4, 11.4]
    (10.6, 11.9, 10.5, 11.8),
    (11.8, 12.8, 11.7, 12.6),     # 6: close breaks 12.0 -> bos_up
    (12.6, 13.0, 12.2, 12.9),
    (12.9, 13.1, 11.8, 12.0),     # 8: pulls back, still above the block
    (12.0, 12.2, 11.3, 11.9),     # 9: low 11.3 <= 11.4 and close 11.9 > 11.4 -> retest
    (11.9, 12.0, 11.2, 11.6),     # 10: second touch: the block is already mitigated
]
OB_PIVOTS = [Pivot(2, 4, 12.0, "H")]


def test_order_blocks_mitigated_flag():
    df = frame_from_rows(OB_ROWS)
    tr = flat_trend(df)
    assert order_blocks(df, OB_PIVOTS, upto=5, trend=tr) == []           # no break yet
    (ob,) = order_blocks(df, OB_PIVOTS, upto=8, trend=tr)
    assert (ob["pos"], ob["dir"], ob["top"], ob["bot"], ob["mitigated"]) == (4, 1, 11.4, 10.4, False)
    assert ob["bos_pos"] == 6
    assert order_blocks(df, OB_PIVOTS, upto=6, trend=tr)[0]["mitigated"] is False
    assert order_blocks(df, OB_PIVOTS, upto=9, trend=tr)[0]["mitigated"] is True
    assert order_blocks(df, OB_PIVOTS, trend=tr)[0]["mitigated"] is True
    assert order_blocks(df, OB_PIVOTS, upto=8, max_age=3, trend=tr) == []     # pos 4 < 8 - 3
    assert len(order_blocks(df, OB_PIVOTS, upto=8, max_age=4, trend=tr)) == 1
    # a CHoCH (trend[t-1] == -1) is not a BOS, so it creates no order block
    assert order_blocks(df, OB_PIVOTS, trend=flat_trend(df, [-1] * len(df))) == []
    # bearish mirror: the last bullish candle before the break down
    (obm,) = order_blocks(mirror(df), mirror_pivots(OB_PIVOTS), upto=8, trend=tr)
    assert (obm["pos"], obm["dir"], obm["mitigated"]) == (4, -1, False)
    assert obm["top"] == pytest.approx(AXIS - 10.4) and obm["bot"] == pytest.approx(AXIS - 11.4)
    assert order_blocks(mirror(df), mirror_pivots(OB_PIVOTS), upto=9, trend=tr)[0]["mitigated"] is True


def test_order_blocks_one_candle_is_one_block():
    rows = [(10.2, 10.6, 10.0, 10.4),     # 0: swing high A 10.6 (known at bar 1)
            (10.3, 10.5, 10.1, 10.45),
            (11.0, 11.5, 10.0, 10.2),     # 2: bearish -> block; its high is swing B 11.5, confirmed only at bar 5
            (10.2, 11.1, 10.1, 11.0),     # 3: close 11.0 breaks A -> bos_up, block = bar 2
            (11.0, 11.3, 10.9, 11.2),     # 4: (low 10.9 reaches the block: mitigated)
            (11.2, 11.45, 11.1, 11.4),
            (11.4, 11.9, 11.3, 11.8)]     # 6: close 11.8 breaks B -> bos_up; last bearish in [2, 5] is bar 2 again
    df = frame_from_rows(rows)
    piv = [Pivot(0, 1, 10.6, "H"), Pivot(2, 5, 11.5, "H")]
    tr = flat_trend(df)
    assert list(np.flatnonzero(bos_choch(df, piv, tr)["bos_up"])) == [3, 6]
    obs = order_blocks(df, piv, trend=tr)
    assert [(b["pos"], b["dir"], b["bos_pos"], b["mitigated"]) for b in obs] == [(2, 1, 3, True)]
    obm = order_blocks(mirror(df), mirror_pivots(piv), trend=tr)
    assert [(b["pos"], b["dir"], b["bos_pos"]) for b in obm] == [(2, -1, 3)]


def test_order_blocks_default_trend_and_staircase_blocks():
    df = stair_up()
    piv = known_pivots(df, k=2)
    obs = order_blocks(df, piv)
    ts = trend_state(ind.compute_all(df), piv)
    assert obs == order_blocks(df, piv, trend=ts)
    bear = (df["close"] < df["open"]).to_numpy()
    assert all(o["dir"] == 1 and bear[o["pos"]] and o["pos"] < o["bos_pos"] for o in obs)
    assert [o["pos"] for o in obs] == sorted(o["pos"] for o in obs)


def test_order_blocks_no_lookahead():
    df, _, piv, tr = random_case(500, 11)
    seen = 0
    for upto in (200, 310, 420, 499):                         # end to end: default trend, cut pivots
        dc = df.iloc[:upto + 1]
        full = order_blocks(df, piv, upto=upto, trend=tr)
        assert full == order_blocks(dc, known_pivots(dc, k=5))
        seen += len(full)
    assert seen > 0
    mitigated = 0
    for upto in range(len(df)):                               # dense: every bar
        full = order_blocks(df, piv, upto=upto, trend=tr)
        assert full == order_blocks(df.iloc[:upto + 1], pivots_known_by(piv, upto), trend=tr.iloc[:upto + 1]), upto
        mitigated += sum(b["mitigated"] for b in full)
    assert mitigated > 0


def test_ob_retest_fires_on_first_touch_only():
    df = frame_from_rows(OB_ROWS)
    tr = flat_trend(df)
    r = ob_retest(df, OB_PIVOTS, trend=tr)
    assert list(r.columns) == ["ob_retest_bull", "ob_retest_bear"]
    assert list(np.flatnonzero(r["ob_retest_bull"])) == [9]
    assert not r["ob_retest_bear"].any()
    rm = ob_retest(mirror(df), mirror_pivots(OB_PIVOTS), trend=tr)
    assert list(np.flatnonzero(rm["ob_retest_bear"])) == [9]
    assert not rm["ob_retest_bull"].any()
    # a touch that closes inside the block mitigates it without a signal; the next touch does not count
    rows = OB_ROWS[:9] + [(12.0, 12.1, 11.0, 11.3), (11.3, 12.0, 11.2, 11.9)]
    df2 = frame_from_rows(rows)
    assert not ob_retest(df2, OB_PIVOTS, trend=tr).to_numpy().any()


def test_bos_bar_cannot_touch_its_own_block():
    rows = list(OB_ROWS)
    rows[6] = (11.8, 12.8, 11.3, 12.6)        # the breaking candle itself dips into the block [10.4, 11.4]
    df = frame_from_rows(rows)
    tr = flat_trend(df)
    assert order_blocks(df, OB_PIVOTS, upto=8, trend=tr)[0]["mitigated"] is False
    assert list(np.flatnonzero(ob_retest(df, OB_PIVOTS, trend=tr)["ob_retest_bull"])) == [9]


def test_ob_retest_max_age_is_measured_at_the_retest_bar():
    df = frame_from_rows(OB_ROWS)
    tr = flat_trend(df)

    def bull(max_age):
        return list(np.flatnonzero(ob_retest(df, OB_PIVOTS, trend=tr, max_age=max_age)["ob_retest_bull"]))

    assert bull(None) == bull(120) == bull(5) == [9]          # block at pos 4 retested at bar 9: age 5
    assert bull(4) == []                                      # expired after bar 8, before the first touch


@pytest.mark.parametrize("max_age", [None, 120, 20])
def test_ob_retest_matches_the_live_order_blocks(max_age):
    """At every bar t, ob_retest fires exactly when a block of order_blocks(upto=t-1) is live (unmitigated,
    t - pos <= max_age) and bar t retests it, so it sees only blocks known by t-1."""
    df, _, piv, tr = random_case(400, 7)
    r = ob_retest(df, piv, trend=tr, max_age=max_age)
    lo, hi, c = (df[x].to_numpy() for x in ("low", "high", "close"))
    for t in range(1, len(df)):
        known = order_blocks(df, piv, upto=t - 1, max_age=len(df) if max_age is None else max_age, trend=tr)
        live = [b for b in known if not b["mitigated"] and (max_age is None or t - b["pos"] <= max_age)]
        bull = any(b["dir"] == 1 and lo[t] <= b["top"] < c[t] for b in live)
        bear = any(b["dir"] == -1 and c[t] < b["bot"] <= hi[t] for b in live)
        assert (bull, bear) == (r["ob_retest_bull"].iloc[t], r["ob_retest_bear"].iloc[t]), t
    assert r.to_numpy().any()
    if max_age is not None:                                  # expiry only ever removes signals
        assert not (r.to_numpy() & ~ob_retest(df, piv, trend=tr, max_age=None).to_numpy()).any()


def test_ob_retest_no_lookahead():
    df, _, piv, tr = random_case(600, 7)
    full = ob_retest(df, piv)
    assert full.to_numpy().sum() >= 2
    for cut in (180, 300, 450, 599):                          # end to end: default trend, cut pivots
        dc = df.iloc[:cut]
        pd.testing.assert_frame_equal(full.iloc[:cut], ob_retest(dc, known_pivots(dc, k=5)))
    assert_last_bar_reproduced(full, lambda c: ob_retest(df.iloc[:c], pivots_known_by(piv, c - 1), trend=tr.iloc[:c]),
                               range(1, len(df) + 1))


# ------------------------------------------------------------------------------------------- smoke

@pytest.mark.parametrize("n", [0, 1, 2, 3])
def test_smoke_tiny_frames_nan_indicators_and_bad_inputs(n):
    df = make_ohlcv(5, seed=1).iloc[:n]
    piv: list[Pivot] = []
    di = ind.compute_all(df)
    ts = trend_state(di, piv)
    assert ts.dtype == np.int8 and ts.index.equals(df.index) and not ts.any()
    # NaN indicators: their sign terms are 0 and ADX counts as weak, so the state is 0
    nan_di = di.assign(ema20=np.nan, ema50=np.nan, ema200=np.nan, adx=np.nan)
    assert not trend_state(nan_di, piv, warmup=0).any()
    for out, width in ((bos_choch(df, piv, ts), 4), (fvg(df), 4), (fvg(df, atr=di["atr14"]), 4),
                       (ob_retest(df, piv), 2), (ob_retest(df, piv, trend=ts, max_age=None), 2)):
        assert out.shape == (n, width) and out.index.equals(df.index)
    assert order_blocks(df, piv) == [] and order_blocks(df, piv, trend=ts) == []
    assert all(set(g) == {"pos", "dir", "top", "bot"} for g in open_fvgs(df) + open_fvgs(df, atr=di["atr14"]))
    # error paths
    with pytest.raises(KeyError):
        trend_state(df, piv)                                  # indicator columns missing
    with pytest.raises(ValueError):
        trend_state(di, piv, warmup=-1)
    wrong_len = pd.Series(np.zeros(n + 1))
    for call in (lambda: bos_choch(df, piv, wrong_len), lambda: order_blocks(df, piv, trend=wrong_len),
                 lambda: ob_retest(df, piv, trend=wrong_len), lambda: fvg(df, atr=wrong_len),
                 lambda: open_fvgs(df, atr=wrong_len), lambda: bos_choch(df, piv, np.zeros(n + 1))):
        with pytest.raises(ValueError):
            call()
    if n:                                                     # same length, other index labels (M2)
        shifted = ts.set_axis(df.index + pd.Timedelta(days=1))
        for call in (lambda: bos_choch(df, piv, shifted), lambda: order_blocks(df, piv, trend=shifted),
                     lambda: ob_retest(df, piv, trend=shifted), lambda: fvg(df, atr=shifted.astype(float)),
                     lambda: open_fvgs(df, atr=shifted.astype(float))):
            with pytest.raises(ValueError):
                call()
        assert bos_choch(df, piv, ts.to_numpy()).equals(bos_choch(df, piv, ts))   # arrays: by position
        with pytest.raises(IndexError):
            open_fvgs(df, upto=n)
