from conftest import frame_from_rows, make_ohlcv
from trader.analysis.pivots import Pivot, known_pivots, pivots_known_by


def zigzag_frame():
    # highs peak at bar 5 (value 20) and bar 15 (value 22); lows trough at bar 10 (value 5)
    highs = [10, 11, 12, 13, 14, 20, 14, 13, 12, 11, 9, 11, 12, 13, 14, 22, 14, 13, 12, 11, 10, 10, 10]
    lows = [h - 3 for h in highs]
    lows[10] = 5
    rows = [(h - 1, h, l, h - 1.5) for h, l in zip(highs, lows)]
    return frame_from_rows(rows)


def test_known_pivots_finds_peaks_and_troughs_with_known_delay():
    df = zigzag_frame()
    piv = known_pivots(df, k=3)
    highs = [p for p in piv if p.kind == "H"]
    lows = [p for p in piv if p.kind == "L"]
    assert [p.pos for p in highs] == [5, 15]
    assert [p.price for p in highs] == [20, 22]
    assert 10 in [p.pos for p in lows]
    assert all(p.known_pos == p.pos + 3 for p in piv)
    assert isinstance(highs[0], Pivot)


def test_pivots_known_by_respects_delay():
    df = zigzag_frame()
    piv = known_pivots(df, k=3)
    assert [p.pos for p in pivots_known_by(piv, 7) if p.kind == "H"] == []   # bar 5 known at 8
    assert [p.pos for p in pivots_known_by(piv, 8) if p.kind == "H"] == [5]


def test_no_pivot_in_last_k_bars():
    df = make_ohlcv(200, seed=3)
    piv = known_pivots(df, k=5)
    assert all(p.pos <= len(df) - 1 - 5 for p in piv)
