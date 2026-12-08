"""Signal validation: what did the price do after this signal, in the past, on this instrument?

For every (instrument, signal, horizon) we count the occurrences, the wins and the sums of the
forward returns (`RawStats`), next to the same record taken over *all* bars of the instrument
(`Baseline`). `shrink` turns that into the numbers the app shows and scores with: a win rate pulled
towards what the asset class saw, the edge over the instrument's own baseline, a Welch t-statistic
that accounts for overlapping windows, and a reliability label.

Everything is direction-adjusted. For a bearish signal a "win" is a fall and the average return is
the return of being short, so a positive edge always means "the signal was right". The baseline
stores the raw returns of the instrument and is adjusted when it is read.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from trader import config


@dataclass
class RawStats:
    """Counts for one (instrument, signal, horizon); mergeable into a class pool by addition: start the pool
    from `RawStats.zero()` and `add` each instrument's record. In a pool, (wins - exp_wins) / n is the
    signal's edge over what its instruments did anyway, so it carries no trace of how strongly those
    instruments drifted or how often the signal fired on which of them.

    exp_wins has no default and is keyword-only: a record built by hand must say what the instrument's
    own rates would have given, because a silent 0 would turn the pool edge into the whole win rate."""
    n: int = 0              # occurrences with a valid forward return
    wins: int = 0           # direction-adjusted return > 0
    sum_ret: float = 0.0    # sum of direction-adjusted returns
    sumsq_ret: float = 0.0  # sum of squared returns
    n_thin: int = 0         # occurrences at least `horizon` bars apart, picked greedily: their windows don't overlap
    exp_wins: float = field(kw_only=True)   # wins expected from the instrument's own rate: n * up-rate (down if bearish)

    @classmethod
    def zero(cls) -> "RawStats":
        """An empty record, to start a class pool from (a fresh object on every call)."""
        return cls(n=0, wins=0, sum_ret=0.0, sumsq_ret=0.0, n_thin=0, exp_wins=0.0)

    def add(self, other: "RawStats") -> None:
        self.n += other.n
        self.wins += other.wins
        self.sum_ret += other.sum_ret
        self.sumsq_ret += other.sumsq_ret
        self.n_thin += other.n_thin
        self.exp_wins += other.exp_wins


@dataclass
class Baseline:
    """What happened after *any* bar of the instrument, per horizon. Raw returns, not direction-adjusted.
    Mergeable into a class-wide baseline by addition: start from `Baseline.zero()` and `add` each one.
    No field has a default, so a hand-built baseline must state every count."""
    n: int              # bars with a valid forward return
    up: int             # bars whose forward return is > 0
    down: int           # bars whose forward return is < 0 (a flat bar is neither up nor down)
    sum_ret: float
    sumsq_ret: float

    @classmethod
    def zero(cls) -> "Baseline":
        """An empty baseline, to start a class-wide one from (a fresh object on every call)."""
        return cls(n=0, up=0, down=0, sum_ret=0.0, sumsq_ret=0.0)

    def add(self, other: "Baseline") -> None:
        self.n += other.n
        self.up += other.up
        self.down += other.down
        self.sum_ret += other.sum_ret
        self.sumsq_ret += other.sumsq_ret


@dataclass
class SignalStats:
    n: int              # occurrences on this instrument
    n_eff: float        # n_thin: occurrences whose windows don't overlap (what the t-test and the label lean on)
    win: float          # shrunk win rate (for scoring)
    win_raw: float      # observed win rate on this instrument (for the sentence)
    base: float         # baseline rate of the same event (up-rate, or down-rate for bearish signals)
    edge: float         # win - base
    avg_ret: float      # mean direction-adjusted forward return
    t: float            # Welch t of the signal's returns against the baseline's
    label: str          # "credibil" | "slab" | "zgomot"


def forward_returns(close: pd.Series, horizons=config.HORIZONS) -> pd.DataFrame:
    """Return after h bars from each bar's close: close.shift(-h) / close - 1. The last h bars are NaN."""
    return pd.DataFrame({h: close.shift(-h) / close - 1.0 for h in horizons}, index=close.index)


def _signal_matrix(signals: pd.DataFrame) -> np.ndarray:
    """(bars, signals) bool matrix. NaN means "no signal" (a bare astype(bool) would make it True)."""
    m = signals.to_numpy()
    if m.dtype != bool:
        m = np.where(pd.isna(m), False, m).astype(bool)
    return m


def _thin_counts(occ: np.ndarray, h: int) -> list[int]:
    """For each row of the (signals, bars) bool matrix `occ`: how many occurrences are left when they
    are thinned greedily to at least h bars apart (take the first one, skip everything less than h
    bars after it, take the next, and so on), i.e. how many forward windows do not overlap.

    One searchsorted over all rows gives every occurrence its jump target (the first occurrence h or
    more bars later); the chains are then followed in Python, at most bars / h steps each. A jump
    that runs past the end of its row lands at or beyond that row's `end`, which stops the chain.
    """
    step = max(h, 1)
    m, bars = occ.shape
    rows, cols = np.nonzero(occ)                       # row-major: by signal, then by bar
    out = [0] * m
    if rows.size == 0:
        return out
    keys = rows * bars + cols                          # strictly increasing across rows, so one search serves all
    nxt = np.searchsorted(keys, keys + step, side="left").tolist()
    ends = np.searchsorted(rows, np.arange(m), side="right").tolist()
    start = 0
    for j, end in enumerate(ends):
        i, count = start, 0
        while i < end:
            count += 1
            i = nxt[i]
        out[j] = count
        start = end
    return out


def raw_stats(signals: pd.DataFrame, fwd: pd.DataFrame, directions: dict[str, int]
              ) -> tuple[dict[tuple[str, int], RawStats], dict[int, Baseline]]:
    """Count wins and sum returns after every signal, for every horizon in `fwd`.

    `signals` is a bool frame (one column per signal, true on the bar where the signal is known) and
    `fwd` the matching `forward_returns` frame; both must have the same index. r_adj = r * direction and
    a win is r_adj > 0. Bars without a finite forward return are skipped. Every (signal, horizon)
    gets an entry, with n = 0 when the signal never fired; its n_thin is the number of occurrences left
    after greedy thinning to at least h bars apart, and its exp_wins is n times the instrument's own
    rate of the signal's kind of event (up/N, or strict down/N for a bearish signal) over the baseline
    bars. The baseline, per horizon, covers all bars with a valid forward return (up and down are
    strict, so a flat window is neither) and is not direction-adjusted.

    The work is a few matrix products over the whole signal matrix plus one searchsorted per horizon
    for the thinned counts, so it stays cheap for a hundred signals over a thousand bars.
    """
    if not signals.index.equals(fwd.index):
        raise ValueError(f"signals and fwd must cover the same bars ({len(signals)} vs {len(fwd)} rows)")
    ids = list(signals.columns)
    try:
        dirs = np.array([directions[sid] for sid in ids], dtype=np.float64)
    except KeyError as e:
        raise KeyError(f"no direction for signal {e.args[0]!r}") from None
    sig_bars = _signal_matrix(signals)                                    # (bars, signals) bool
    sig = sig_bars.astype(np.float64)
    sig_rows = np.ascontiguousarray(sig_bars.T)                           # (signals, bars), for the thinning

    raw: dict[tuple[str, int], RawStats] = {}
    base: dict[int, Baseline] = {}
    for col in fwd.columns:
        h = int(col)
        r = fwd[col].to_numpy(dtype=np.float64)
        valid = np.isfinite(r)
        r0 = np.where(valid, r, 0.0)                                      # invalid bars add nothing anywhere
        up, down = r0 > 0, r0 < 0
        base[h] = Baseline(n=int(np.count_nonzero(valid)), up=int(np.count_nonzero(up)),
                           down=int(np.count_nonzero(down)), sum_ret=float(r0.sum()), sumsq_ret=float(r0 @ r0))
        # one product gives, for every signal: occurrences, up-moves, down-moves, sum r, sum r^2
        feats = np.column_stack((valid, up, down, r0, r0 * r0))           # (bars, 5), float64
        n, n_up, n_down, s1, s2 = feats.T @ sig                           # each (signals,)
        wins = np.where(dirs > 0, n_up, np.where(dirs < 0, n_down, 0.0))
        # the wins to expect if the signal did no better than the instrument does after any bar
        own_rate = np.where(dirs > 0, base[h].up, np.where(dirs < 0, base[h].down, 0.0)) / max(base[h].n, 1)
        cols = (np.rint(n).astype(np.int64).tolist(), np.rint(wins).astype(np.int64).tolist(),
                (dirs * s1 + 0.0).tolist(),                               # + 0.0 turns -0.0 into 0.0
                (dirs * dirs * s2).tolist(), _thin_counts(sig_rows & valid, h), (n * own_rate).tolist())
        for sid, n_i, wins_i, sum_i, sumsq_i, thin_i, exp_i in zip(ids, *cols):
            raw[(sid, h)] = RawStats(n=n_i, wins=wins_i, sum_ret=sum_i, sumsq_ret=sumsq_i, n_thin=thin_i,
                                     exp_wins=exp_i)
    return raw, base


def _mean_var(n: int, s1: float, s2: float) -> tuple[float, float]:
    """Mean and sample variance (ddof=1) from a count, a sum and a sum of squares."""
    mean = s1 / n
    return mean, max((s2 - n * mean * mean) / (n - 1), 0.0)


def _welch_t(raw: RawStats, base: Baseline, horizon: int, direction: int) -> float:
    """Welch t of the signal's direction-adjusted returns against the instrument's baseline.

    The h-bar windows overlap, so a sample is worth fewer observations than it has bars. The signal's
    occurrences count as n_thin of them (the non-overlapping ones; at least 1), the baseline's bars as
    N / h (at least 2); the means still use every occurrence. Ported from BTCSemnal analytics._t_stat.
    0.0 when there are fewer than 3 occurrences or no spread to measure against.
    """
    if raw.n < 3 or base.n < 2:
        return 0.0
    mean_s, var_s = _mean_var(raw.n, raw.sum_ret, raw.sumsq_ret)
    mean_b, var_b = _mean_var(base.n, base.sum_ret, base.sumsq_ret)
    mean_b *= direction                                   # the variance does not change with the sign
    # Welch counts the signal's own bars twice (they are part of the baseline), so a signal interleaved at
    # random comes out conservative: sd(t) about 0.55 at 10% density. Subtracting the shared part (the
    # nested-sample variance) would fix that but blows up for dense signals, so we stay on the safe side:
    # with ~130 signals tested per instrument, conservatism is what multiple testing calls for.
    se = math.sqrt(var_s / max(raw.n_thin, 1) + var_b / max(base.n / horizon, 2.0))
    t = (mean_s - mean_b) / se if se > 0 else 0.0
    return t if math.isfinite(t) else 0.0


def shrink(raw: RawStats, pool: RawStats, base: Baseline, horizon: int, direction: int,
           k: int = config.SHRINK_K) -> SignalStats:
    """The instrument's record for a signal, shrunk towards what the asset class saw.

    `pool` is the class's records summed: start from `RawStats.zero()` and `add` each instrument's
    record (`RawStats.zero()` itself stands for "no pool").
    base_rate is the instrument's own rate of the event: its up-rate, or its strict down-rate for a
    bearish signal. pool_edge = (pool.wins - pool.exp_wins) / pool.n is how much better than their own
    rates the class's instruments did after this signal (0 for an empty pool). The prior is base_rate +
    pool_edge, clipped to [0, 1]. Shrinking towards that, not towards the pool's raw win rate, keeps the
    instrument's drift out of the edge (a strong stock is not pulled down, a weak one not pulled up),
    and since exp_wins is summed instrument by instrument, the pool edge does not depend on which
    instruments the signal happens to fire on more often.

    win = (wins + k * prior) / (n + k) and edge = win - base_rate, so a signal that never fired gets
    exactly the pool's edge. An instrument without a baseline borrows the class's own rate
    (pool.exp_wins / pool.n), or 0.5 when the pool is empty too.
    Labels: "credibil" needs n_thin >= CREDIBLE_N_EFF, t >= CREDIBLE_T and a positive edge; "slab"
    needs t >= WEAK_T and a positive edge; everything else is "zgomot" (noise).
    """
    pool_edge = (pool.wins - pool.exp_wins) / pool.n if pool.n > 0 else 0.0
    if base.n > 0:
        base_rate = (base.down if direction < 0 else base.up) / base.n
    else:
        base_rate = pool.exp_wins / pool.n if pool.n > 0 else 0.5
    prior = min(max(base_rate + pool_edge, 0.0), 1.0)
    weight = raw.n + k
    win = (raw.wins + k * prior) / weight if weight else prior
    edge = win - base_rate
    t = _welch_t(raw, base, horizon, direction)
    if raw.n_thin >= config.CREDIBLE_N_EFF and t >= config.CREDIBLE_T and edge > 0:
        label = "credibil"
    elif t >= config.WEAK_T and edge > 0:
        label = "slab"
    else:
        label = "zgomot"
    return SignalStats(
        n=raw.n, n_eff=float(raw.n_thin), win=win, win_raw=raw.wins / raw.n if raw.n else 0.0,
        base=base_rate, edge=edge, avg_ret=raw.sum_ret / raw.n if raw.n else 0.0, t=t, label=label)


def _pct(x: float) -> int:
    """Whole-number percent, halves rounded up (round() would turn 12.5 into 12). The epsilon absorbs
    float noise such as 0.285 * 100 = 28.499999999999996."""
    return int(math.floor(x * 100 + 0.5 + 1e-9))


def _count_ro(n: int, one: str, many: str) -> str:
    """'1 caz', '5 cazuri', '38 de cazuri'. Romanian puts "de" before the noun when the last two digits
    of the number are 20..99 or 00, so '100 de cazuri' but '119 cazuri'."""
    if n == 1:
        return f"1 {one}"
    last2 = n % 100
    de = n > 0 and (last2 == 0 or last2 >= 20)
    return f"{n} de {many}" if de else f"{n} {many}"


def sentence_ro(symbol_name: str, label_ro: str, st: SignalStats, horizon: int, direction: int) -> str:
    """The plain-language statement shown to the user. It reports the rate actually observed on this
    instrument (`win_raw`), never the shrunk one, and the usual rate for any day (`base`)."""
    if st.n == 0:
        return f"Semnal rar: nu a mai apărut pe {symbol_name}; statistica vine din restul pieței."
    way = "jos" if direction < 0 else "sus"
    return (f"Pe {symbol_name}, după „{label_ro}”, prețul a fost mai {way} peste {_count_ro(horizon, 'zi', 'zile')} "
            f"în {_pct(st.win_raw)}% din {_count_ro(st.n, 'caz', 'cazuri')} (de obicei: {_pct(st.base)}%).")
