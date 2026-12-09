"""The market mood (spec §9.1): how risky today's market is for a new buy.

It reads the closed daily bars of the S&P 500, the Nasdaq 100 and the DAX (their trend states and the day's moves),
VIX (its level and the day's change), the dollar index, the US 10-year yield and Bitcoin (the day's moves, as
context), plus the high-impact US events of today and tomorrow (the calendar's ``events_today``, when the deep job
has one: the deep scan runs after the US close, so tomorrow's events are those the next session's buys meet):

* PERICOL when an index fell more than 2% on the day, VIX is over 30, or VIX jumped 25% or more;
* LINIȘTE when the three indices trend up and VIX is under 20, and no high-impact US event is due;
* PRUDENȚĂ otherwise, which includes a missing index or VIX: calm cannot be confirmed without them. The text says
  "azi sau mâine" for an event, as the calendar does not tell the two days apart.

The result is ``{"level", "text_ro", "drivers"}``: a Romanian sentence saying why, and short lines with the numbers
("S&P 500 −0,4% azi", "VIX 22,2"). The consultant damps buys in a PERICOL market.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Mapping

import pandas as pd

from trader import fmt
from trader.pipeline import daily_trend

__all__ = ["MOOD_SYMBOLS", "CALM", "CAUTION", "DANGER", "market_mood"]

log = logging.getLogger(__name__)

INDICES = (("^GSPC", "S&P 500"), ("^NDX", "Nasdaq 100"), ("^GDAXI", "DAX"))
VIX, DOLLAR, YIELD_10Y, BITCOIN = "^VIX", "DX-Y.NYB", "^TNX", "BTC-USD"
MOOD_SYMBOLS = tuple(s for s, _ in INDICES) + (VIX, DOLLAR, YIELD_10Y, BITCOIN)
CALM, CAUTION, DANGER = "LINIȘTE", "PRUDENȚĂ", "PERICOL"
INDEX_FALL = 2.0                # % in a day: more than this is PERICOL
VIX_FEAR = 30.0                 # VIX over this is PERICOL
VIX_JUMP = 25.0                 # % in a day: VIX up this much or more is PERICOL
VIX_CALM = 20.0                 # VIX under this, with the indices trending up, is LINIȘTE
DOLLAR_MOVE = 0.5               # % in a day: a dollar move worth naming
YIELD_MOVE = 0.10               # points in a day: a 10-year yield move worth naming
BITCOIN_MOVE = 3.0              # % in a day: a Bitcoin move worth naming
TITLE_MAX = 80


def _day(frame: pd.DataFrame | None) -> tuple[float | None, float | None]:
    """(last close, the last day's change in %) of a daily frame; None where there is no such number."""
    if frame is None or not len(frame):
        return None, None
    close = frame["close"].to_numpy(dtype=float)
    last = float(close[-1]) if math.isfinite(close[-1]) and close[-1] > 0 else None
    if last is None or len(close) < 2 or not (math.isfinite(close[-2]) and close[-2] > 0):
        return last, None
    return last, (last / close[-2] - 1) * 100


def _trend(frame: pd.DataFrame) -> int | None:
    try:
        return daily_trend(frame)
    except Exception as exc:                    # a broken context frame must not stop the deep job
        log.warning("mood: no trend for a market frame (%s: %s)", type(exc).__name__, exc)
        return None


def _plain(text) -> str:
    """A remote event title as one line of plain text: no control or invisible characters, one space between
    words, at most TITLE_MAX characters."""
    text = " ".join("".join(ch for ch in str(text) if ch.isprintable() or ch.isspace()).split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1].rstrip() + "…"


def market_mood(frames: Mapping[str, pd.DataFrame], events: Iterable[str] = ()) -> dict:
    """{'level', 'text_ro', 'drivers'} from the closed daily frames of MOOD_SYMBOLS (missing ones are allowed) and
    `events`, the titles of the high-impact US events of today and tomorrow."""
    drivers: list[str] = []
    danger: list[str] = []
    unease: list[str] = []
    for symbol, name in INDICES:
        frame = frames.get(symbol)
        _, change = _day(frame)
        if change is None:
            unease.append(f"lipsesc datele pentru {name}")
            continue
        drivers.append(f"{name} {fmt.pct(change)} azi")
        if change < -INDEX_FALL:
            danger.append(f"{name} a scăzut cu {fmt.num(-change, 1)}% azi")
        if _trend(frame) != 1:
            unease.append(f"{name} nu e pe trend în sus")
    vix, vix_change = _day(frames.get(VIX))
    if vix is None:
        unease.append("lipsesc datele pentru VIX")
    else:
        drivers.append(f"VIX {fmt.num(vix, 1)}")
        if vix > VIX_FEAR:
            danger.append(f"VIX e la {fmt.num(vix, 1)}, frică mare")
        elif vix >= VIX_CALM:
            unease.append(f"VIX e la {fmt.num(vix, 1)}, peste {fmt.num(VIX_CALM, 0)}")
        if vix_change is not None and vix_change >= VIX_JUMP:
            danger.append(f"VIX a sărit cu {fmt.num(vix_change, 0)}% azi")
    _, dollar = _day(frames.get(DOLLAR))
    if dollar is not None and abs(dollar) >= DOLLAR_MOVE:
        drivers.append(f"Dolarul {fmt.pct(dollar)} azi")
    yields = frames.get(YIELD_10Y)
    if yields is not None and len(yields) > 1:
        now, before = (float(x) for x in yields["close"].iloc[-2:].to_numpy()[::-1])
        if math.isfinite(now) and math.isfinite(before) and abs(now - before) >= YIELD_MOVE:
            drivers.append(f"Dobânda SUA la 10 ani {'urcă' if now > before else 'scade'}: {fmt.num(now, 2)}%")
    _, bitcoin = _day(frames.get(BITCOIN))
    if bitcoin is not None and abs(bitcoin) >= BITCOIN_MOVE:
        drivers.append(f"Bitcoin {fmt.pct(bitcoin)} azi")

    titles = [t for t in (_plain(e) for e in events) if t]
    if danger:
        level = DANGER
        text = f"Pericol: {'; '.join(danger)}. Cumpărările noi sunt riscante: protejează pozițiile și ai răbdare."
    elif titles or unease:
        level = CAUTION
        reasons = [f"azi sau mâine e un eveniment economic important în SUA ({titles[0]})"] if titles else []
        text = f"Prudență: {'; '.join(reasons + unease)}. Fii selectiv: mai puține poziții noi."
    else:
        level = CALM
        text = "Liniște: indicii principali sunt pe trend în sus, iar VIX e sub 20. Urmează planul obișnuit."
    return {"level": level, "text_ro": text, "drivers": drivers}
