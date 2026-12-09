"""The two market-data fetchers the radar is given: 15-minute bars and the day's movers.

Both go through code the deep scan already uses (``prices.PriceStore``, yfinance) and neither raises: a source that fails
gives an empty result, a log line and an entry in ``LiveFetchers.errors``, which the radar job prints in its summary.

``intraday(symbols)`` -> ``{symbol: frame}``: 15m bars of the last 5 days, regular session only (yfinance's default), a
tz-aware UTC index labelled by each bar's START. The bar still forming is KEPT, unlike ``PriceStore.intraday``, and the
rows are not repaired: the paper ledger and the radar drop what has not closed by the clock themselves, and the ledger
wants the feed's newest bar to prove that the one before it is complete and the broken rows to judge (paper.py,
"Contracts with the callers").

``movers()`` -> ``[symbol]``: the biggest movers of the day among the universe's tradable instruments, from Yahoo's
predefined screens (US stocks), biggest absolute change first.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping

import pandas as pd

from trader import fmt
from trader.data import prices
from trader.universe import build_universe

__all__ = ["INTERVAL", "PERIOD", "MOVER_SCREENS", "MOVERS_LIMIT", "SCREEN_SIZE", "LiveFetchers"]

log = logging.getLogger(__name__)

INTERVAL = "15m"
PERIOD = "5d"
MOVER_SCREENS = ("day_gainers", "day_losers", "most_actives")      # Yahoo's predefined screens
MOVERS_LIMIT = 15
SCREEN_SIZE = 25                                                   # rows asked of each screen
MOST_MISSING = 0.5                  # more than this share of the symbols without bars is worth a line in `errors`
NO_BARS = "lipsesc barele de 15 minute pentru {missing} din {total} simboluri"       # the numbers through fmt.num
NO_MOVERS = "lista de mișcări ale zilei nu a putut fi citită (Yahoo)"


def _no_bars(missing: int, total: int) -> str:
    return NO_BARS.format(missing=fmt.num(missing, 0), total=fmt.num(total, 0))


def _as_fetched(frame) -> pd.DataFrame | None:
    """The downloader's 15m frame as it came: a UTC index, one row per bar in order, and no row without a close or with
    nothing but a close (a quote, not a bar). The prices are NOT repaired: ``prices.clean`` would fill in a missing open,
    high or low, and the paper ledger wants to see a broken row to judge it (paper.py, "Contracts with the callers")."""
    if frame is None or not len(frame):
        return None
    try:
        frame = prices._drop_close_only(frame.set_axis(prices._normalize_index(frame.index, True), axis=0))
        frame = frame[frame["close"].notna().to_numpy()]
        frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    except Exception as exc:                            # one malformed frame must not sink the others
        log.warning("live: a 15m frame was unusable (%s: %s)", type(exc).__name__, exc)
        return None
    return frame if len(frame) else None


class _BarStore(prices.PriceStore):
    """A PriceStore that hands out intraday frames with the forming bar included and the rows as fetched (see the module
    docstring)."""

    def bars(self, symbols: list[str], interval: str, period: str) -> dict[str, pd.DataFrame]:
        self.yahoo = prices.YahooState()
        self.intraday_errors = {}
        got = self._call(symbols, self.intraday_errors, period=period, interval=interval) if symbols else {}
        return {symbol: frame for symbol in symbols if (frame := _as_fetched(got.get(symbol))) is not None}


def _yahoo_screen(name: str, **kwargs):
    """yfinance's predefined screener (absent from old versions: AttributeError, which the caller records)."""
    return prices._yf().screen(name, **kwargs)


class LiveFetchers:
    """The radar's ``fetch_intraday`` (``.intraday``) and ``fetch_movers`` (``.movers``), with one list of what went
    wrong. `downloader` and `screen` replace Yahoo (tests); `universe` is the set of symbols a mover must belong to (the
    committed snapshot plus the static instruments, tradable ones, without any network, when not given)."""

    def __init__(self, downloader: Callable | None = None, screen: Callable | None = None, universe=None,
                 limit: int = MOVERS_LIMIT):
        self._bars = _BarStore(downloader=downloader)
        self._screen = screen or _yahoo_screen
        self._universe = None if universe is None else frozenset(universe)
        self.limit = limit
        self.errors: list[str] = []

    def intraday(self, symbols, interval: str = INTERVAL, period: str = PERIOD) -> dict[str, pd.DataFrame]:
        wanted = [s for s in dict.fromkeys(symbols or ()) if isinstance(s, str) and s]
        if not wanted:
            return {}
        try:
            frames = self._bars.bars(wanted, interval, period)
        except Exception as exc:                        # the store does not raise; a bug here must not stop the radar
            log.warning("live: no intraday bars (%s: %s)", type(exc).__name__, exc)
            self.errors.append(_no_bars(len(wanted), len(wanted)))
            return {}
        missing = len(wanted) - len(frames)
        if missing > MOST_MISSING * len(wanted):
            self.errors.append(_no_bars(missing, len(wanted)))
        return frames

    def movers(self, *_ignored, **_also_ignored) -> list[str]:
        """Up to `limit` symbols: the gainers, losers and most active names of the day that the universe knows. The
        arguments the radar may pass are not needed, so they are ignored."""
        change: dict[str, float] = {}
        answered = 0
        for name in MOVER_SCREENS:
            try:
                answer = self._screen(name, count=SCREEN_SIZE)
                quotes = answer.get("quotes") if isinstance(answer, Mapping) else None
                if not isinstance(quotes, list):
                    raise ValueError("no quotes in the answer")
            except Exception as exc:
                log.warning("live: the %s screen failed (%s: %s)", name, type(exc).__name__, exc)
                continue
            answered += 1
            for quote in quotes:
                symbol = quote.get("symbol") if isinstance(quote, Mapping) else None
                if isinstance(symbol, str) and symbol:
                    pct = quote.get("regularMarketChangePercent")
                    size = abs(float(pct)) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else 0.0
                    change[symbol] = max(change.get(symbol, 0.0), size)
        if not answered:
            self.errors.append(NO_MOVERS)
            return []
        known = self._known()
        ranked = sorted((s for s in change if s in known), key=lambda s: (-change[s], s))
        return ranked[:self.limit]

    def _known(self) -> frozenset:
        if self._universe is None:
            # the committed snapshot and the static list: no network
            self._universe = frozenset(i.symbol for i in build_universe(online=False) if i.tradable)
        return self._universe
