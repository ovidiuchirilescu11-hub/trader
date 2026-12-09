"""The consultant: what to do with one instrument now.

It takes the signals active on the last closed bar, each with the statistics validation measured for it on this
instrument (how often the price went the signal's way over the next PRIMARY_H days, against how often it does after
any day), and turns them into what the owner reads: a verdict (CUMPĂRĂ, AȘTEAPTĂ or VINDE), a score from 0 to 100,
a confidence, the reasons for and against, a trading plan for a buy, a note for a sell, and the risk flags.

1. ``contributions``: each active signal votes direction x shrunk edge x reliability (1.0 credibil, 0.5 slab,
   0.15 zgomot). Only signals with a positive measured edge vote: a negative edge is no evidence to trade against
   the signal for a beginner app, so an edge at or under zero, NaN or missing casts no vote (it would count the
   other way, and such signals could add up to a buy whose reasons are bearish labels). Candle and figure signals
   stay active for 2 bars, the others for the last bar only. The signals read from the 200-day EMA are left out of a
   series shorter than EMA200_MIN_BARS.
2. ``combine``: one figure signal per direction counts (two figures drawn on the same pivots, such as an inverse
   head and shoulders and an ascending triangle, are one piece of evidence). So does one signal of each breakout
   group (BREAKOUT_GROUPS): a new 52-week high and a break of structure mostly come on the bar of a new 20-day high,
   so one breakout would vote in three families and back the verdict as three (a breakdown is the mirror). A
   family's votes are capped at FAMILY_CAP x its largest vote, since correlated signals must not stack. The families
   are added, then the weekly trend scales the total (x WEEKLY_WITH along it, x WEEKLY_AGAINST against it) and a
   PERICOL market damps a buy.
3. ``score_of``: 50 + 50 tanh(total / SCORE_SCALE). The verdict follows from BUY_SCORE and SELL_SCORE.
4. ``advise``: a buy needs a plan (``make_plan``) whose first target pays at least MIN_RR_T1 times the risk (less
   RR_EPS, so float rounding does not lose a plan priced at exactly 1:1,5), otherwise it waits under the "rr"
   flag. A price inside the lower half of a zone has that zone as its resistance, so its first target is at or
   under the price (rr1 <= 0) and it waits too. A buy whose stop would be at or under zero (an ATR of a third of
   the price or more) waits as well, under the "volatil" flag.

Every function is pure. The dataclasses keep raw floats; Task 13 writes ``dataclasses.asdict(advice)`` as the
``advice`` of the instrument JSON (docs/superpowers/specs/2026-12-07-data-schema.md). Numbers in Romanian text go
through trader.fmt, so they read as in the app: prices with the precision of the asset class, a decimal comma,
risk/reward as "1:2,2".
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass

from trader import config, fmt
from trader.analysis import indicators
from trader.analysis.levels import Zone
from trader.analysis.signals import Signal
from trader.validation import SignalStats, sentence_ro

__all__ = ["Contribution", "Plan", "Advice", "Context", "contributions", "combine", "score_of", "make_plan", "advise",
           "BUY", "WAIT", "SELL", "NO_ANALYSIS", "EMA200_MIN_BARS"]

BUY, WAIT, SELL, NO_ANALYSIS = "CUMPĂRĂ", "AȘTEAPTĂ", "VINDE", "FĂRĂ ANALIZĂ"
HIGH, MEDIUM, LOW = "ridicată", "medie", "scăzută"

RECENT_FAMILIES = frozenset({"candles", "figures"})     # these count when they fired on one of the last 2 bars
# A new 52-week extreme and a break of structure mostly come on the bar of a new 20-day extreme: one breakout in
# three families, which the family cap does not merge, so each group casts one vote. Each group is listed in registry
# order: of a tie, the first one counts.
BREAKOUT_GROUPS = (("donchian_up", "high52_break", "bos_up"), ("donchian_dn", "low52_break", "bos_dn"))
_BREAKOUT_OF = {sid: (group, place) for group, ids in enumerate(BREAKOUT_GROUPS) for place, sid in enumerate(ids)}
# The EMA 200 is unbiased after its warm-up (461 bars); 20 bars more give its signals a record worth reading.
EMA200_MIN_BARS = indicators.WARMUP["ema200"] + 20
DANGER = "PERICOL"
DANGER_BUY = 0.6           # a buy's total is multiplied by this in a PERICOL market
AGREE_MIN = 0.005          # a vote counts for the confidence above half a percentage point of edge
TOP_FOR, TOP_AGAINST = 4, 2
RR_CAP = 3.0               # rank_value counts the reward up to 3R
RR_EPS = 1e-9              # rr1 may miss MIN_RR_T1 by this much: float rounding of a plan at exactly 1:1,5
VOLATILE_ATR = 0.05        # "volatil": ATR above 5% of the price
EARNINGS_DAYS = 7          # "earnings": results within a week
TITLE_MAX = 80             # "macro": the event title, cut to 80 characters (the last an ellipsis)
TREND_RO = {1: "trend în sus", -1: "trend în jos", 0: "trend lateral"}


@dataclass
class Contribution:
    signal_id: str
    family: str
    direction: int          # +1 bullish, -1 bearish: the vote's sign too, as only a positive edge votes
    value: float            # direction * edge * reliability
    label_ro: str
    sentence: str           # validation.sentence_ro on this instrument
    stats: dict             # dataclasses.asdict(SignalStats)


@dataclass
class Plan:
    entry: float
    entry_alt: float | None     # a limit entry at the support's top, when the close is far above it
    stop: float
    t1: float
    t2: float
    rr1: float                  # (t1 - entry) / risk
    rr2: float                  # (t2 - entry) / risk
    risk_per_unit: float        # entry - stop, in the instrument's currency
    currency: str
    notes_ro: list[str]


@dataclass
class Advice:
    verdict: str                # "CUMPĂRĂ" | "AȘTEAPTĂ" | "VINDE" | "FĂRĂ ANALIZĂ" (Task 13 writes the last)
    score: int                  # 0..100
    confidence: str             # "ridicată" | "medie" | "scăzută"
    total: float
    reasons_for: list[Contribution]
    reasons_against: list[Contribution]
    plan: Plan | None           # only for CUMPĂRĂ
    sell_note_ro: str | None    # only for VINDE
    risk_flags: list[dict]      # {"code": str, "text_ro": str}
    rank_value: float
    headline_ro: str            # one short line for lists: "Ciocan · trend în sus · risc/câștig 1:2,2"


@dataclass
class Context:
    weekly_trend: int           # -1/0/1
    mood: str                   # "LINIȘTE" | "PRUDENȚĂ" | "PERICOL"
    liquid: bool
    tradable: bool
    earnings_in_days: int | None
    events_today: list[str]     # high-impact event titles for the instrument currency today/tomorrow
    news_negative_48h: bool
    asset_class: str            # Instrument.cls ("stock_us", "forex", ...): prices in texts get its precision


def _sign(x: float) -> int:
    """1, -1 or 0 as a plain int (NaN -> 0), for numpy scalars too: the weekly trend Task 13 reads from
    trend_state(...) is a numpy.int8, and numpy refuses (x > 0) - (x < 0) on its booleans."""
    return 1 if x > 0 else -1 if x < 0 else 0


def _positive(x) -> bool:
    """True for a finite number above zero (numpy scalars too); False for NaN, inf, None and anything else."""
    return bool(fmt.is_num(x) and x > 0)


def _flag(code: str, text_ro: str) -> dict:
    return {"code": code, "text_ro": text_ro}


def _plain(text: str, limit: int) -> str:
    """`text` from a remote feed as one line of plain text: the characters that do not print dropped (controls, and
    invisible marks such as a direction override or a zero-width space), whitespace runs (line breaks and tabs too)
    turned into one space and the ends trimmed. A text over `limit` characters keeps its first `limit` - 1, without
    a trailing space, and ends in an ellipsis."""
    text = " ".join("".join(ch for ch in text if ch.isprintable() or ch.isspace()).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _one_figure_per_direction(contribs: Iterable[Contribution]) -> list[Contribution]:
    """`contribs` with at most one figure signal per direction: the one with the largest |value| (the first of a
    tie). The others keep their order. Any iterable will do: it is read once, into a list."""
    contribs = list(contribs)
    best: dict[int, int] = {}
    for i, x in enumerate(contribs):
        if x.family == "figures":
            j = best.get(x.direction)
            if j is None or abs(x.value) > abs(contribs[j].value):
                best[x.direction] = i
    keep = set(best.values())
    return [x for i, x in enumerate(contribs) if x.family != "figures" or i in keep]


def _one_vote_per_breakout_group(contribs: Iterable[Contribution]) -> list[Contribution]:
    """`contribs` with at most one signal of each group of BREAKOUT_GROUPS: the one with the largest |value|; of a
    tie, the one that comes first in the registry, whatever the order of `contribs` (the members sit in different
    families, so the one kept moves the family caps and the confidence). The others keep their order. Any iterable
    will do: it is read once, into a list."""
    contribs = list(contribs)
    best: dict[int, tuple[tuple[float, int], int]] = {}      # group -> ((|value|, -place), index) of the one kept
    for i, x in enumerate(contribs):
        if x.signal_id in _BREAKOUT_OF:
            group, place = _BREAKOUT_OF[x.signal_id]
            key = (abs(x.value), -place)
            if group not in best or key > best[group][0]:
                best[group] = key, i
    keep = {i for _, i in best.values()}
    return [x for i, x in enumerate(contribs) if x.signal_id not in _BREAKOUT_OF or i in keep]


def _votes(contribs: Iterable[Contribution]) -> list[Contribution]:
    """The contributions that vote, in their order: those whose stats carry a positive edge (an edge at or under
    zero, NaN or missing casts no vote), and among them one figure signal per direction and one signal of each
    breakout group. The edge goes first, so a figure or a breakout signal without a vote never pushes out one with.
    Any iterable will do: it is read once."""
    voting = (x for x in contribs if _positive(x.stats.get("edge")))
    return _one_vote_per_breakout_group(_one_figure_per_direction(voting))


def contributions(active: Mapping[str, int], stats: Mapping[str, SignalStats], registry: Mapping[str, Signal],
                  name: str, horizon: int = config.PRIMARY_H, *, n_bars: int) -> list[Contribution]:
    """The votes of the active signals, in registry order.

    active: signal_id -> bars since it fired (0 = last bar). Candle and figure signals count if they fired in the
    last 2 bars, others only on the last bar. stats: signal_id -> its SignalStats at `horizon` on this instrument;
    a signal without stats, without a positive edge (at or under zero, or NaN: no vote), or missing from
    `registry` (signals.BY_ID) is left out.
    value = direction * stats.edge * RELIABILITY[stats.label]; the sentence speaks of `name` over `horizon` days.
    n_bars is the length of the daily series: below EMA200_MIN_BARS the signals that read the EMA 200 are left out.
    At most one figure signal per direction is kept, and one signal of each breakout group (BREAKOUT_GROUPS): the
    one with the largest |value|.
    """
    short = n_bars < EMA200_MIN_BARS
    out = []
    for sid, sig in registry.items():
        ago, st = active.get(sid), stats.get(sid)
        if ago is None or st is None or not _positive(st.edge):
            continue
        if not 0 <= ago < (2 if sig.family in RECENT_FAMILIES else 1):
            continue
        if short and "ema200" in sig.inputs:
            continue
        value = sig.direction * st.edge * config.RELIABILITY[st.label] + 0.0     # + 0.0 turns -0.0 into 0.0
        out.append(Contribution(sid, sig.family, sig.direction, value, sig.label_ro,
                                sentence_ro(name, sig.label_ro, st, horizon, sig.direction), asdict(st)))
    return _votes(out)


def combine(contribs: Iterable[Contribution], ctx: Context) -> float:
    """The total vote. Only contributions with a positive edge vote. Of those, one figure signal per direction
    counts, and so does one signal of each breakout group (the largest |value|; of a breakout tie, the first in the
    registry). For each family, if |sum| > FAMILY_CAP * max|member|, that family is scaled to the cap. The families
    are added. The total is multiplied by WEEKLY_WITH if sign(total) == weekly_trend != 0, by WEEKLY_AGAINST if
    weekly_trend == -sign(total) != 0, and by DANGER_BUY if it is positive and the mood is PERICOL."""
    families: dict[str, list[float]] = {}
    for x in _votes(contribs):
        families.setdefault(x.family, []).append(x.value)
    total = 0.0
    for values in families.values():
        s = sum(values)
        cap = config.FAMILY_CAP * max(abs(v) for v in values)
        total += s if abs(s) <= cap else math.copysign(cap, s)
    side, trend = _sign(total), _sign(ctx.weekly_trend)
    if side and trend == side:
        total *= config.WEEKLY_WITH
    elif side and trend == -side:
        total *= config.WEEKLY_AGAINST
    if total > 0 and ctx.mood == DANGER:
        total *= DANGER_BUY
    return total


def score_of(total: float, scale: float | None = None) -> int:
    """round(50 + 50 * tanh(total / scale)): 50 is neutral, 0 and 100 are the extremes. `scale` is
    config.SCORE_SCALE unless given (the rescore job tries other scales on the totals a run saved)."""
    return round(50 + 50 * math.tanh(total / (config.SCORE_SCALE if scale is None else scale)))


def make_plan(close: float, atr: float, support: Zone | None, resistance: Zone | None, zones_above: Sequence[Zone],
              last_swing_low: float | None, currency: str) -> Plan:
    """A long trade entered at the last close.

    stop: 0.25 ATR under the lower of the support zone's low and the last swing low (those that exist), or 2 ATR
    under the close without either; then kept within 1 to 3 ATR under the close. risk = close - stop.
    t1: the resistance zone's low, or close + 2R without a resistance (with a note saying so). A resistance close
    above the price gives a small rr1; one that holds the price in its lower half gives rr1 <= 0.
    t2: the lowest zone low above t1 + 0.5 ATR when it is within close + 5R, else max(close + 3R, t1 + R).
    entry_alt: the support's top when the close is more than 1.5 ATR above it and the stop is under the support's
    low (a limit order for a retest). A support low 3 ATR or more under the close holds the stop at close - 3 ATR,
    on or over that low, where a buy at the zone's top would sit just over, at or under its own stop: no entry_alt.
    With an ATR of a third of the price or more the stop can land at or under zero; advise() then waits.
    Prices are raw floats: only the texts round them. Raises ValueError without a finite close above zero and a
    positive ATR, or when the stop does not land under the close (an ATR under the float resolution of the close).
    """
    if not (_positive(close) and _positive(atr)):
        raise ValueError(f"a plan needs a finite close above zero and a positive ATR (close={close!r}, atr={atr!r})")
    close, atr = float(close), float(atr)
    floors = [float(support.low)] if support is not None else []
    if fmt.is_num(last_swing_low):
        floors.append(float(last_swing_low))
    stop = min(floors) - 0.25 * atr if floors else close - 2 * atr
    stop = min(max(stop, close - 3 * atr), close - atr)
    risk = close - stop
    if not risk > 0:
        raise ValueError(f"a plan needs a stop under the close (close={close!r}, atr={atr!r}, stop={stop!r})")
    notes = []
    if resistance is not None:
        t1 = float(resistance.low)
    else:
        t1 = close + 2 * risk
        notes.append("Fără rezistență deasupra: țintă calculată la 2R")
    nxt = min((float(z.low) for z in zones_above if z.low > t1 + 0.5 * atr), default=None)
    t2 = nxt if nxt is not None and nxt <= close + 5 * risk else max(close + 3 * risk, t1 + risk)
    entry_alt = (float(support.high) if support is not None and close - support.high > 1.5 * atr
                 and stop < support.low else None)
    return Plan(entry=close, entry_alt=entry_alt, stop=stop, t1=t1, t2=t2, rr1=(t1 - close) / risk,
                rr2=(t2 - close) / risk, risk_per_unit=risk, currency=currency, notes_ro=notes)


def _confidence(contribs: Sequence[Contribution], total: float) -> str:
    """How many families back the verdict: a family backs it when one of its votes has the total's sign and a size
    over AGREE_MIN, and its votes taken together have that sign too. >= 3 families with a credibil vote among
    those -> ridicată; >= 2 -> medie; else scăzută. `contribs` are the votes (_votes): a breakout group casts one,
    so it backs the verdict in one family at most."""
    side = _sign(total)
    net: dict[str, float] = {}
    for x in contribs:
        net[x.family] = net.get(x.family, 0.0) + x.value
    backing = [x for x in contribs
               if side and _sign(x.value) == side and abs(x.value) > AGREE_MIN and _sign(net[x.family]) == side]
    families = {x.family for x in backing}
    if len(families) >= 3 and any(x.stats.get("label") == "credibil" for x in backing):
        return HIGH
    return MEDIUM if len(families) >= 2 else LOW


def _risk_flags(close: float, atr: float, ctx: Context) -> list[dict]:
    flags = []
    days = ctx.earnings_in_days
    if days is not None and 0 <= days <= EARNINGS_DAYS:
        when = "azi" if days == 0 else "mâine" if days == 1 else f"în {days} zile"
        flags.append(_flag("earnings", f"Rezultate financiare {when}: prețul poate sări"))
    if ctx.events_today:                        # the first title, from a remote calendar: plain text, one line
        title = _plain(ctx.events_today[0], TITLE_MAX)
        flags.append(_flag("macro", f"Eveniment economic important: {title}" if title
                           else "Eveniment economic important"))
    if atr / close > VOLATILE_ATR:              # advise() has checked that the close is above zero
        flags.append(_flag("volatil", "Foarte volatil: mișcări zilnice mari"))
    if ctx.news_negative_48h:
        flags.append(_flag("news", "Știri negative recente"))
    if not ctx.liquid:
        flags.append(_flag("illiquid", "Se tranzacționează puțin: greu de cumpărat/vândut"))
    if not ctx.tradable:
        flags.append(_flag("not_tradable", "Doar pentru context: nu se cumpără direct"))
    return flags


def _headline(contribs: Sequence[Contribution], reasons_for: list[Contribution], weekly_trend: int,
              plan: Plan | None, too_close: bool) -> str:
    """The top reason's label, the weekly trend, then the risk/reward of a buy ("risc/câștig 1:2,2") or, for a buy
    held back by its target, "prea aproape de rezistență"; joined by " · "."""
    if reasons_for:
        lead = reasons_for[0].label_ro
    elif any(x.value for x in contribs):
        lead = "Semnale contradictorii"         # votes that cancel out
    else:
        lead = "Niciun semnal puternic"
    parts = [lead, TREND_RO[_sign(weekly_trend)]]
    if plan is not None:
        parts.append(f"risc/câștig {fmt.rr(plan.rr1)}")
    elif too_close:
        parts.append("prea aproape de rezistență")
    return " · ".join(parts)


def advise(name: str, close: float, atr: float, contribs: Iterable[Contribution], ctx: Context,
           support: Zone | None, resistance: Zone | None, zones_above: Sequence[Zone],
           last_swing_low: float | None, currency: str) -> Advice:
    """The advice for the instrument `name` at its last close.

    Only contributions with a positive edge vote: the others count for nothing here (not in the total, the family
    caps, the confidence, the reasons or the headline). Neither do the figure and breakout signals that combine()
    drops: one figure signal per direction votes, and one signal of each breakout group, so a breakout group counts
    as one family in the confidence.
    score >= BUY_SCORE -> CUMPĂRĂ, <= SELL_SCORE -> VINDE, else AȘTEAPTĂ. CUMPĂRĂ keeps its verdict and its plan
    only when the plan's stop is above zero and rr1 >= MIN_RR_T1 - RR_EPS. Otherwise it becomes AȘTEAPTĂ without a
    plan: under the "rr" flag for a small rr1; for a stop at or under zero (an ATR of a third of the price or more)
    the "volatil" flag, always raised then, says why. VINDE tells a holder where to tighten the stop (close - 1
    ATR), or only to get out when that is not above zero. The verdict of an illiquid or context-only instrument is
    kept with its flag, but its rank_value is 0; otherwise a buy ranks by total * min(rr1, 3).
    reasons_for: the top 4 votes with the total's sign, by |value|; reasons_against: the top 2 with the other sign.
    Raises ValueError (naming the instrument) without a finite close above zero and a positive ATR, or for a buy
    whose plan make_plan refuses.
    """
    if not (_positive(close) and _positive(atr)):
        raise ValueError(f"{name}: no advice without a finite close above zero and a positive ATR "
                         f"(close={close!r}, atr={atr!r})")
    contribs = _votes(contribs)
    total = combine(contribs, ctx)
    score = score_of(total)
    verdict = BUY if score >= config.BUY_SCORE else SELL if score <= config.SELL_SCORE else WAIT
    flags = []
    plan = None
    too_close = False
    if verdict == BUY:
        try:
            plan = make_plan(close, atr, support, resistance, zones_above, last_swing_low, currency)
        except ValueError as e:
            raise ValueError(f"{name}: {e}") from e
        if not plan.stop > 0:                   # the whole position, or more, at risk: no plan to offer
            verdict, plan = WAIT, None
        elif not plan.rr1 >= config.MIN_RR_T1 - RR_EPS:
            verdict, plan, too_close = WAIT, None, True
            flags.append(_flag("rr", f"Prea aproape de rezistență: risc/câștig mai slab de "
                                     f"{fmt.rr(config.MIN_RR_T1)}"))
    flags += _risk_flags(close, atr, ctx)
    side = _sign(total)
    ranked = sorted(contribs, key=lambda x: -abs(x.value))
    reasons_for = [x for x in ranked if side and _sign(x.value) == side][:TOP_FOR]
    reasons_against = [x for x in ranked if side and _sign(x.value) == -side][:TOP_AGAINST]
    rank_value = total * min(plan.rr1, RR_CAP) if plan is not None and ctx.tradable and ctx.liquid else 0.0
    sell_note = None
    if verdict == SELL:
        stop = close - atr
        sell_note = (f"Dacă o ai: ieși sau strânge stop-ul la {fmt.price(stop, ctx.asset_class)}. Nu o cumpăra acum."
                     if stop > 0 else "Dacă o ai: ieși. Nu o cumpăra acum.")
    return Advice(verdict=verdict, score=score, confidence=_confidence(contribs, total), total=total,
                  reasons_for=reasons_for, reasons_against=reasons_against, plan=plan, sell_note_ro=sell_note,
                  risk_flags=flags, rank_value=rank_value,
                  headline_ro=_headline(contribs, reasons_for, ctx.weekly_trend, plan, too_close))
