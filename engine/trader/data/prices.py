"""Price data: yfinance download with retries and a one-parquet-file-per-symbol daily cache.

OHLCV convention used everywhere: float64 columns open, high, low, close, volume. A daily index is
tz-naive, normalized to midnight (the exchange-local date), sorted and unique; an intraday index
is tz-aware UTC. The store always hands out indexes in nanosecond resolution, so epoch arithmetic
gives the same numbers on every pandas version (yfinance itself returns seconds or microseconds).

Yahoo's failure mode is silence: yfinance swallows network and rate-limit errors per ticker and
returns empty frames. `yf_download` therefore judges a batch by its result (and by what yfinance
logged about the tickers), and a `YahooState` carries what a run has learnt about Yahoo's mood from
one call to the next, so that a rate limit costs a handful of requests instead of thousands.
"""
from __future__ import annotations

import atexit
import gc
import inspect
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from trader import config

log = logging.getLogger(__name__)

FIELDS = ("open", "high", "low", "close", "volume")
BATCH_SIZE = 100                    # symbols per yf.download call
THREADS = True                      # yf.download threads: True = one per CPU core; an int sets the count
RETRY_DELAYS = (2, 4, 8)            # seconds slept before retry 1, 2 and 3 of a failing batch
MIN_BATCH_FOR_PROBE = 5             # from this size up, a mostly-empty answer is checked against the canaries
CANARIES = ("^GSPC", "AAPL", "EURUSD=X")    # an index, a stock, a currency pair: Yahoo "answers" if any one does
CANARY = CANARIES[0]                # the one asked first (and alone, to warm up yfinance's caches)
WARM_UP = True                      # one single-symbol call before the first threaded batch of a run
PAUSE_DOWN = 30                     # seconds to wait, once Yahoo looks rate-limited, before probing it again
MAX_FAILED_BATCHES = 2              # consecutive failed batches that end a run, whatever the canaries say
SINGLE_PACE = 0.3                   # seconds before each single-symbol retry
MAX_SINGLE_RETRIES = 50             # single-symbol retries per run
OVERLAP_DAYS = 10                   # incremental refresh starts this many days before the last cached bar
ADJUST_TOLERANCE = 1e-4             # cached vs fresh close at one date: more than this = history re-adjusted
TRIM_EXTRA_DAYS = 30                # the cache keeps HISTORY_YEARS plus this many days
# A full re-download is accepted when it reaches back as far as a healthy one does: it must start within
# REDOWNLOAD_SLACK_DAYS of the later of the cache's first bar and HISTORY_YEARS before the download's own last
# bar (see _reaches_back). A healthy 5y download starts on the first session on or after that date: 0 to 3 days
# after it (measured on 133 symbols over about 30 exchanges; a listing younger than 5 years is judged by its own
# first bar instead); 15 leaves room for a holiday cluster and for a last bar that is a few days old.
REDOWNLOAD_SLACK_DAYS = 15
# A refused re-download keeps the cache as it is, so the symbol stops updating. Once the cache's last bar is more
# than this many days behind the download's, that is worse than a shorter history: the download is taken.
STALE_CACHE_DAYS = 10
STALE_TEMP_SECONDS = 3600           # a cache temp file older than this belongs to a run that died

# Why a symbol has no (fresh) data; these strings end up in PriceStore.errors and in the job report.
ERR_DEAD = "date inexistente / delistat"
ERR_RATE = "limită de cereri"
ERR_NET = "eroare rețea"
ERR_DOWN = "Yahoo nu răspunde (limită de cereri)"          # skipped: Yahoo stopped answering earlier in the run
ERR_DOWN_NET = "Yahoo nu răspunde (eroare rețea)"          # ... and what failed was the network, not a rate limit
ERR_UNCACHED = "lipsă din cache"
ERR_BAD = "date neutilizabile"
ERR_WRITE = "scriere cache eșuată"
ERR_READJUST = "istoric reajustat, redescărcarea completă a eșuat"


def _slug(symbol: str) -> str:
    """'^GSPC' -> 'IDX_GSPC', 'GC=F' -> 'GC_F', 'EURUSD=X' -> 'EURUSD_X'; other characters are kept.
    Same rule as trader.universe.slug (Task 8) - to be deduplicated."""
    return symbol.replace("^", "IDX_").replace("=", "_")


def _unique(symbols) -> list[str]:
    return list(dict.fromkeys(s for s in symbols if s))


def _is_intraday(interval: str) -> bool:
    return interval[-1:] in ("m", "h")          # 15m, 90m, 1h; but not 1d, 1wk, 1mo


def _interval_delta(interval: str) -> pd.Timedelta | None:
    m = re.fullmatch(r"(\d+)([mh])", interval)
    if m is None:
        return None
    return pd.Timedelta(minutes=int(m[1])) if m[2] == "m" else pd.Timedelta(hours=int(m[1]))


def _utcnow() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def _normalize_index(idx, intraday: bool) -> pd.DatetimeIndex:
    """Daily: tz-naive midnight of the exchange-local date. Intraday: tz-aware UTC. Always unit 'ns'."""
    idx = pd.DatetimeIndex(idx)
    if intraday:
        idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    else:
        if idx.tz is not None:
            idx = idx.tz_localize(None)         # keeps the exchange's wall clock, hence its calendar date
        idx = idx.normalize()
    return idx.as_unit("ns").rename(None)


def _empty() -> pd.DataFrame:
    return pd.DataFrame({c: np.array([], dtype="float64") for c in FIELDS}, index=pd.DatetimeIndex([]))


def _numbers(s: pd.Series) -> np.ndarray:
    try:
        return s.to_numpy(dtype="float64")
    except (TypeError, ValueError):                     # strings, mixed objects, nullable dtypes with NA
        return pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)


def _drop_close_only(df: pd.DataFrame) -> pd.DataFrame:
    """Rows that have a close but no open, high and low at all are phantom rows (a pre-market quote Yahoo
    files under today's date), not bars; turning them into flat bars would invent a doji with no volume."""
    columns = {str(c).strip().lower(): c for c in df.columns}
    ohl = [columns[c] for c in ("open", "high", "low") if c in columns]
    if not ohl:                                         # a source without open/high/low: nothing to judge by
        return df
    try:
        keep = ~np.isnan(df[ohl].to_numpy(dtype="float64")).all(axis=1)
    except (TypeError, ValueError):                     # strings, nullable dtypes with NA
        keep = df[ohl].notna().any(axis=1).to_numpy()
    return df if keep.all() else df[keep]


def _drop_future(df: pd.DataFrame) -> pd.DataFrame:
    """Daily rows dated later than tomorrow (UTC) are bogus: an exchange can be a day ahead of UTC, no more.
    One bar dated 2099 would anchor the 5-year trim, the incremental start date and every later merge."""
    limit = _utcnow()
    limit = (limit.tz_convert("UTC").tz_localize(None) if limit.tzinfo is not None else limit).normalize()
    keep = df.index <= limit + pd.Timedelta(days=1)
    return df if keep.all() else df[keep]


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Sort, drop duplicate index (keep last), drop rows with NaN/<=0 close, fill NaN volume with 0 and
    repair open/high/low: a missing (NaN or <=0) open becomes the previous bar's close (the bar's own
    close for the first bar), a missing high/low is rebuilt from open and close, and
    high >= max(open, close) >= min(open, close) >= low is enforced."""
    if df is None or len(df) == 0:
        return _empty()
    names = [str(c).strip().lower() for c in df.columns]
    if names != list(df.columns):
        df = df.set_axis(names, axis=1)
    if "close" not in names:
        return _empty()
    if df.index.has_duplicates:                         # later rows win (deduplicated before sorting, so
        df = df[~df.index.duplicated(keep="last")]      # that does not depend on the sort being stable)
    if not df.index.is_monotonic_increasing:
        df = df.sort_index()

    def col(name: str) -> np.ndarray:
        return _numbers(df[name]) if name in names else np.full(len(df), np.nan)

    def positive(a: np.ndarray) -> np.ndarray:
        return np.where(np.isfinite(a) & (a > 0), a, np.nan)

    close = col("close")
    keep = np.isfinite(close) & (close > 0)
    close = close[keep]
    previous_close = np.concatenate(([np.nan], close[:-1]))
    open_ = positive(col("open")[keep])
    open_ = np.where(np.isnan(open_), previous_close, open_)
    open_ = np.where(np.isnan(open_), close, open_)                         # first bar: nothing before it
    high = np.fmax(np.fmax(open_, close), positive(col("high")[keep]))      # fmax/fmin skip NaN
    low = np.fmin(np.fmin(open_, close), positive(col("low")[keep]))
    volume = np.nan_to_num(col("volume")[keep], nan=0.0, posinf=0.0, neginf=0.0)
    block = np.vstack((open_, high, low, close, volume))                    # one float64 block, columns contiguous
    return pd.DataFrame(block.T, index=df.index[keep], columns=list(FIELDS))


# ------------------------------------------------------------------------------------ yfinance

_YF = None
_YF_LOCK = threading.Lock()


def _yf():
    """The yfinance module, loaded on first use. Its sqlite caches (ticker time zones, cookies) live in
    config.CACHE_YF and survive between runs: a known time zone saves one request per ticker, and a
    cache that already exists cannot be raced into 'database is locked' by the first threaded batch."""
    global _YF
    with _YF_LOCK:
        if _YF is None:
            import yfinance
            # yfinance leaves one sqlite connection per worker thread open; collecting them at exit
            # releases the files (Windows keeps them locked, and the cache dir undeletable, otherwise)
            atexit.register(gc.collect)
            cache = config.CACHE_YF
            try:
                cache.mkdir(parents=True, exist_ok=True)
                if not os.access(cache, os.R_OK | os.W_OK):
                    raise PermissionError(f"{cache} is not readable and writable")
            except OSError as exc:                      # a read-only checkout, a file in the way...
                cache = Path(tempfile.mkdtemp(prefix="trader-yf-"))
                log.warning("yfinance cache dir %s is unusable (%r): using the throw-away %s; the run goes on "
                            "but pays one more request per ticker", config.CACHE_YF, exc, cache)
            yfinance.set_tz_cache_location(str(cache))
            _YF = yfinance
        return _YF


@dataclass
class YahooState:
    """What one run (a PriceStore.daily() or intraday() call) has learnt about Yahoo. Passed from
    download to download so that a rate limit found in one batch is respected by all that follow."""
    warmed: bool = False            # yfinance's sqlite caches were initialised by a single-symbol call
    suspect: bool = False           # the last batch looked rate-limited: pause and probe before sending more
    gave_up: bool = False           # nothing more is sent in this run (the probe failed, or batches kept failing)
    single_retries: int = 0         # single-symbol retries used so far (capped at MAX_SINGLE_RETRIES)
    failed_batches: int = 0         # consecutive batches that brought nothing and blamed Yahoo (MAX_FAILED_BATCHES);
                                    # a batch that brought anything at all resets the count
    cause: str | None = None        # what the failed batches reported, ERR_NET or ERR_RATE (None: no idea)


_RANK = {ERR_DEAD: 1, ERR_NET: 2, ERR_RATE: 3}


_RATE_WORDS = ("ratelimit", "too many requests", "rate limit", "rate-limit")
_DEAD_WORDS = ("delisted", "no data found", "no price data", "no timezone", "not found")


def _classify(text: str) -> str:
    """yfinance's error text for a ticker -> ERR_RATE, ERR_DEAD or (anything else, e.g. 'database is
    locked', timeouts, connection resets) ERR_NET."""
    t = text.lower()
    if any(w in t for w in _RATE_WORDS) or re.search(r"\b429\b", t):
        return ERR_RATE
    if any(w in t for w in _DEAD_WORDS) or re.search(r"\b404\b", t):
        return ERR_DEAD
    return ERR_NET


def _exception_reason(exc: BaseException) -> str:
    category = _classify(f"{type(exc).__name__}: {exc}")
    if category == ERR_DEAD:                            # an exception is never evidence that a ticker is dead,
        category = ERR_NET                              # whatever its text says ("symbol not found")
    return f"{category}: {type(exc).__name__}: {exc}"


def _category(why: str | None) -> str | None:
    """The ERR_* category a reason text starts with ('eroare rețea: ValueError: ...' -> ERR_NET)."""
    for category in (ERR_RATE, ERR_NET, ERR_DEAD):
        if why is not None and (why == category or why.startswith(category + ":")):
            return category
    return None


class _YfErrorTap(logging.Filter):
    """yfinance swallows per-ticker exceptions and only logs them ("['A', 'B']: YFRateLimitError(...)" and
    "$A: possibly delisted; ..."). While active, this filter on its logger reads those lines into
    {SYMBOL: category} without changing where yfinance's output goes.

    It only sees what the 'yfinance' logger lets through: the logger must be enabled for ERROR (the
    default). An application that sets it to CRITICAL silences the tap; detection then falls back to the
    canaries alone, which is slower to react and cannot tell a rate limit from a network error."""
    _MANY = re.compile(r"^\[(?P<symbols>.*?)\]:\s*(?P<error>.+)$")
    _ONE = re.compile(r"^\$?(?P<symbol>[^\s:\[\]$]+):\s*(?P<error>.+)$")

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._logger = logging.getLogger("yfinance")
        self.by_symbol: dict[str, str] = {}

    def __enter__(self):
        self._logger.addFilter(self)
        return self

    def __exit__(self, *exc_info):
        self._logger.removeFilter(self)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            try:
                text = record.getMessage()
            except Exception:
                return True
            for line in text.splitlines():
                line = line.strip()
                m = self._MANY.match(line)
                if m:
                    symbols = re.findall(r"""['"]([^'"]+)['"]""", m["symbols"])
                else:
                    m = self._ONE.match(line)
                    symbols = [m["symbol"]] if m else []
                if not symbols:
                    continue
                category = _classify(m["error"])
                with self._lock:
                    for s in symbols:
                        s = s.upper()
                        if _RANK[category] > _RANK.get(self.by_symbol.get(s), 0):
                            self.by_symbol[s] = category
        return True

    def reasons_for(self, symbols: list[str]) -> dict[str, str]:
        with self._lock:
            return {s: self.by_symbol[s.upper()] for s in symbols if s.upper() in self.by_symbol}


def _tidy(part: pd.DataFrame, intraday: bool) -> pd.DataFrame | None:
    """One ticker's columns from yf.download -> normalized OHLCV rows, or None when there is no priced row."""
    part = part.set_axis([str(c).strip().lower() for c in part.columns], axis=1)
    if part.columns.has_duplicates:
        part = part.loc[:, ~part.columns.duplicated()]
    if "close" not in part.columns:
        return None
    part = _drop_close_only(part).reindex(columns=list(FIELDS))
    try:
        part = part.astype("float64")
    except (TypeError, ValueError):
        part = part.apply(pd.to_numeric, errors="coerce")
    part = part[part["close"].notna().to_numpy()]       # the union index pads tickers with NaN rows
    if part.empty:
        return None
    part.index = _normalize_index(part.index, intraday)
    return part


def _split(raw, symbols: list[str], intraday: bool) -> dict[str, pd.DataFrame]:
    """yf.download(group_by='ticker') output -> {requested symbol: frame}; symbols without data are left out."""
    if not isinstance(raw, pd.DataFrame) or raw.shape[1] == 0:
        return {}
    requested = {s.upper(): s for s in symbols}         # yfinance upper-cases tickers
    out: dict[str, pd.DataFrame] = {}
    if isinstance(raw.columns, pd.MultiIndex):          # (Ticker, Price), also for a single ticker
        names = [str(n).lower() for n in raw.columns.names]
        level = names.index("ticker") if "ticker" in names else 0
        for key in raw.columns.get_level_values(level).unique():
            sym = requested.get(str(key).upper())
            if sym is None:
                continue
            frame = _tidy(raw.xs(key, axis=1, level=level), intraday)
            if frame is not None:
                out[sym] = frame
    elif len(symbols) == 1:                             # flat columns: older yfinance, single ticker
        frame = _tidy(raw, intraday)
        if frame is not None:
            out[symbols[0]] = frame
    return out


def _fetch(yf, batch: list[str], kw: dict, intraday: bool) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """One yf.download call -> (frames of the tickers that came back with data, why the others did not,
    as far as yfinance said so in its log)."""
    with _YfErrorTap() as tap:
        raw = yf.download(batch, group_by="ticker", auto_adjust=True, progress=False, ignore_tz=not intraday,
                          threads=THREADS if len(batch) > 1 else False, **kw)
    frames = _split(raw, batch, intraday)
    return frames, {s: why for s, why in tap.reasons_for(batch).items() if s not in frames}


def _probe(yf, symbol: str) -> bool:
    try:
        return bool(_fetch(yf, [symbol], {"interval": "1d", "period": "5d"}, False)[0])
    except Exception:
        return False


def _service_answers(yf) -> bool:
    """Does Yahoo answer at all? The canaries are asked one after the other and one reply is enough: a single
    symbol can be missing for reasons of its own, and that must not end a run."""
    return any(_probe(yf, symbol) for symbol in CANARIES)


def _mostly(reasons: dict[str, str], missing: list[str], category: str) -> bool:
    return bool(missing) and 2 * sum(_category(reasons.get(s)) == category for s in missing) >= len(missing)


def _half_gone(batch: list[str], missing: list[str]) -> bool:
    """Half or more of the batch did not come back: a service problem. A few missing tickers are not (a
    ticker of its own, or a light throttling that the single-symbol retries get around)."""
    return bool(missing) and 2 * len(missing) >= len(batch)


def _canaries_silent(yf, batch: list[str], missing: list[str]) -> bool:
    """Half or more of a sizeable batch is missing and nothing says why: is Yahoo failing silently, or are the
    tickers dead? Yahoo is failing when none of the canaries answers either."""
    return len(batch) >= MIN_BATCH_FOR_PROBE and _half_gone(batch, missing) and not _service_answers(yf)


@dataclass
class _Batch:
    frames: dict[str, pd.DataFrame]
    reasons: dict[str, str]
    down: bool = False          # Yahoo is failing: the run pauses before it sends more
    raised: bool = False        # every attempt raised: nothing at all is known about these tickers


def _fetch_with_retries(yf, batch: list[str], kw: dict, intraday: bool) -> _Batch:
    """One batch, with the retry policy. A batch that raises is sent again after 2, 4 and 8 s. When half or more
    of it is missing and yfinance's own log says that Yahoo refuses most of those tickers (a rate limit), it is
    not sent again: it is reported `down` at once and the run pauses before the next one. A few refused tickers
    in an otherwise good batch are not service trouble: they are left to the paced single-symbol retries.
    When a sizeable batch comes back mostly empty and no canary answers, Yahoo is failing silently: after each
    pause the canaries are asked first, and only an answering service gets the batch again. A partial answer
    from a failing service is kept as it is."""
    attempts = len(RETRY_DELAYS) + 1
    reasons: dict[str, str] = {}
    probe_first = answered = False
    error: Exception | None = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(RETRY_DELAYS[attempt - 1])
            if probe_first and not _service_answers(yf):
                continue
        try:
            frames, reasons = _fetch(yf, batch, kw, intraday)
        except Exception as exc:
            log.warning("yfinance batch of %d failed (attempt %d/%d): %r", len(batch), attempt + 1, attempts, exc)
            probe_first, error = False, exc                 # an exception says nothing about the service
            continue
        answered = True
        missing = [s for s in batch if s not in frames]
        if _half_gone(batch, missing) and _mostly(reasons, missing, ERR_RATE):
            log.warning("yfinance: Yahoo refuses %d of %d tickers (rate limit): the batch is not sent again",
                        len(missing), len(batch))
            return _Batch(frames, reasons, down=True)
        if not _canaries_silent(yf, batch, missing):
            return _Batch(frames, reasons)
        log.warning("yfinance: %d of %d tickers without data and no canary answers (attempt %d/%d)",
                    len(missing), len(batch), attempt + 1, attempts)
        if frames:
            return _Batch(frames, reasons, down=True)
        probe_first = True
    if not answered:                                        # nothing but exceptions
        why = _exception_reason(error)
        return _Batch({}, {s: why for s in batch}, raised=True)
    return _Batch({}, reasons, down=probe_first)


def _give_up(state: YahooState, why: str) -> None:
    state.gave_up = True
    log.error("Yahoo does not answer (%s): the remaining symbols of this run are skipped", why)


def _down_reason(state: YahooState) -> str:
    return ERR_DOWN_NET if state.cause == ERR_NET else ERR_DOWN


def _ready(yf, state: YahooState) -> bool:
    """May the next batch be sent? After a suspected rate limit: only if, after a long pause, a canary
    answers; if none does, the run gives up and every remaining batch is skipped."""
    if state.gave_up:
        return False
    if state.suspect:
        time.sleep(PAUSE_DOWN)
        if not _service_answers(yf):
            _give_up(state, "no canary answers after a pause")
            return False
        state.suspect = False
    elif WARM_UP and not state.warmed:
        state.warmed = True
        _probe(yf, CANARY)              # one thread creates yfinance's sqlite tables before the pool starts
    return True


def _note_batch(state: YahooState, blamed: bool, brought: bool, reasons: dict[str, str],
                missing: list[str]) -> None:
    """After a batch that blamed Yahoo (`blamed`), remember what it blamed: the label of the symbols skipped
    later. Count the consecutive failed batches: those that blamed Yahoo and brought nothing (`brought`: not
    one ticker came back); a batch that brought something resets the count, however many of its tickers
    were refused. The second failure ends the run even if a canary still answers: a service that serves the
    canaries but refuses every real batch is not going to recover within this run."""
    if blamed:
        for category in (ERR_NET, ERR_RATE):
            if _mostly(reasons, missing, category):
                state.cause = category
                break
    if not blamed or brought:
        state.failed_batches = 0
        return
    state.failed_batches += 1
    if state.failed_batches >= MAX_FAILED_BATCHES and not state.gave_up:
        _give_up(state, f"{state.failed_batches} batches in a row failed")


def _retry_singly(yf, batch: list[str], got: dict[str, pd.DataFrame], reasons: dict[str, str], kw: dict,
                  intraday: bool, state: YahooState) -> None:
    """One more try, alone, for the tickers of a batch that did not come back. Paced and capped per run;
    stops as soon as Yahoo starts refusing."""
    for sym in batch:
        if sym in got:
            continue
        if state.suspect or state.single_retries >= MAX_SINGLE_RETRIES:
            break
        state.single_retries += 1
        time.sleep(SINGLE_PACE)
        try:
            frames, why = _fetch(yf, [sym], kw, intraday)
        except Exception as exc:
            log.warning("yfinance %s failed: %r", sym, exc)
            reasons[sym] = _exception_reason(exc)
            if _category(reasons[sym]) == ERR_RATE:
                state.suspect = True
            continue
        got.update(frames)
        if sym not in frames and sym in why:
            reasons[sym] = why[sym]
            if why[sym] == ERR_RATE:
                state.suspect = True


def _log_missing(batch: list[str], missing: list[str], errors: dict[str, str]) -> None:
    if not missing:
        return
    counts: dict[str, int] = {}
    for s in missing:
        counts[errors[s]] = counts.get(errors[s], 0) + 1
    log.log(logging.INFO if set(counts) == {ERR_DEAD} else logging.WARNING,
            "yfinance: %d of %d symbols without data (%s)", len(missing), len(batch),
            ", ".join(f"{why}: {n}" for why, n in counts.items()))


def yf_download(symbols, start=None, period=None, interval="1d", errors: dict | None = None,
                state: YahooState | None = None) -> dict[str, pd.DataFrame]:
    """yfinance.download in batches of 100; {symbol: normalized OHLCV frame}. `start` ('YYYY-MM-DD') wins
    over `period` ('5y', '5d', ...). Symbols without data are absent from the result; if `errors` is
    given, it receives {symbol: reason} for each of them: ERR_DEAD, ERR_RATE, ERR_NET (with the exception
    when yf.download itself raised) or, for symbols that were never asked, ERR_DOWN / ERR_DOWN_NET.

    A batch that raises or is swallowed by Yahoo is retried with backoff; the tickers still missing from
    a healthy answer get one paced single-symbol attempt each (at most MAX_SINGLE_RETRIES per run). `state`
    carries a run's knowledge of Yahoo's health from call to call: once the service looks rate-limited,
    each further batch waits PAUSE_DOWN seconds and probes the canaries first; when none answers, or when
    MAX_FAILED_BATCHES batches in a row brought nothing at all, all remaining symbols are skipped."""
    symbols = _unique(symbols)
    errors = {} if errors is None else errors
    state = YahooState() if state is None else state
    if not symbols:
        return {}
    if state.gave_up:
        errors.update({s: _down_reason(state) for s in symbols})
        return {}
    yf = _yf()
    intraday = _is_intraday(interval)
    kw: dict = {"interval": interval}
    if start:
        kw["start"] = start
    elif period:
        kw["period"] = period
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), BATCH_SIZE):
        batch = symbols[i:i + BATCH_SIZE]
        if not _ready(yf, state):
            errors.update({s: _down_reason(state) for s in symbols[i:]})
            break
        result = _fetch_with_retries(yf, batch, kw, intraday)
        got, reasons = result.frames, result.reasons
        if result.down:
            state.suspect = True
        else:
            _retry_singly(yf, batch, got, reasons, kw, intraday, state)
        missing = [s for s in batch if s not in got]
        blamed = result.down or (result.raised and not got)         # (a raise that the single retries got around: no)
        _note_batch(state, blamed, bool(got), reasons, missing)
        for s in missing:
            errors[s] = reasons.get(s) or (_down_reason(state) if result.down else ERR_DEAD)
        _log_missing(batch, missing, errors)
        out.update(got)
        if state.gave_up:                               # this batch was the second failure in a row
            errors.update({s: _down_reason(state) for s in symbols[i + BATCH_SIZE:]})
            break
    return out


# ------------------------------------------------------------------------------------- store


def _adjustment_changed(old: pd.DataFrame, new: pd.DataFrame) -> bool:
    """True when a fresh download cannot be the continuation of the cache. With auto_adjust=True every split
    or dividend rescales all earlier bars, which an incremental refresh would leave stale in the cache; and
    a download that shares no date with the cache (ticker reused, long gap) is not a continuation at all.
    Closes are bit-identical between fetches of one date, so the tolerance can be tiny."""
    shared = old.index.intersection(new.index)
    if shared.empty:
        return True
    day = shared.min()                                  # the oldest shared bar is settled, not a live one
    return abs(new["close"].at[day] / old["close"].at[day] - 1.0) > ADJUST_TOLERANCE


def _reaches_back(full: pd.DataFrame, cached: pd.DataFrame) -> bool:
    """Is a full re-download as long as the cache it is meant to replace? Yahoo sometimes answers a 5y request
    with a few weeks only; accepting that would throw away years of history, and the incremental runs that
    follow would never bring it back.

    The yardstick is where a healthy download starts: HISTORY_YEARS before its own last bar, or at the cache's
    first bar when the cache is shorter than that (a young listing). It is not the cache's first bar alone: a
    cache that lags by L days begins L days before a current download does, and measured from there a healthy
    download would be refused for good once L passed the slack."""
    expected = max(cached.index[0], full.index[-1] - pd.DateOffset(years=config.HISTORY_YEARS))
    return full.index[0] <= expected + pd.Timedelta(days=REDOWNLOAD_SLACK_DAYS)


def _cache_is_stale(full: pd.DataFrame, cached: pd.DataFrame) -> bool:
    """Is the cache's last bar more than STALE_CACHE_DAYS behind the download's (the symbol has stopped updating)?"""
    return full.index[-1] - cached.index[-1] > pd.Timedelta(days=STALE_CACHE_DAYS)


def _trim(df: pd.DataFrame) -> pd.DataFrame:
    """Keep HISTORY_YEARS (+30 days) of rows, counted back from the last bar."""
    if df.empty:
        return df
    cutoff = df.index[-1] - pd.DateOffset(years=config.HISTORY_YEARS) - pd.Timedelta(days=TRIM_EXTRA_DAYS)
    return df[df.index >= cutoff]


def _accepts(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


class PriceStore:
    """Daily bars cached as parquet (one file per symbol); intraday bars are fetched on demand."""

    def __init__(self, cache_dir: Path = config.CACHE_DAILY, downloader=None):
        """downloader(symbols, start, period, interval) -> {symbol: frame}; default `yf_download`. A
        downloader that also takes `errors` (an out-dict for {symbol: reason}) and `state` (a YahooState)
        is given them; the plain four-argument form works too."""
        self.cache_dir = Path(cache_dir)
        self._download = downloader or yf_download
        self._extras = {name for name in ("errors", "state") if _accepts(self._download, name)}
        self.errors: dict[str, str] = {}                # symbol -> why daily() has no fresh data for it
        self.intraday_errors: dict[str, str] = {}       # symbol -> why intraday() has no data for it
        self.yahoo = YahooState()                       # Yahoo's health as seen by the latest daily()/intraday()
        self.summary: dict[str, int | bool] = {}        # counters of the latest daily() run, see daily()

    # -- public

    def daily(self, symbols: list[str], refresh: bool = True) -> dict[str, pd.DataFrame]:
        """Cached daily bars. With refresh, cached symbols are re-downloaded from (last cached date - 10
        days) and the rest for HISTORY_YEARS; new rows win, rows with NaN/<=0 close are dropped, the file
        is saved (trimmed to HISTORY_YEARS + 30 days). A symbol whose download fails keeps its cached
        frame (and gets an entry in `errors` saying why); symbols with no rows at all are left out. If
        Yahoo stops answering, the rest of the run is skipped (see `yahoo`).

        `summary` describes the run: symbols (asked for), cached (had a file), refreshed (got new data),
        readjusted (full re-downloads triggered because the price adjustment changed: a count that jumps
        for FX, crypto or indices points at a false positive), readjust_refused (re-downloads that came
        back truncated and were not used), readjust_shortened (truncated too, but taken, because the cache
        had fallen more than STALE_CACHE_DAYS behind: a frozen symbol is worse than a short one), errors,
        single_retries, gave_up."""
        symbols = _unique(symbols)
        self.yahoo = YahooState()
        self.summary = {"symbols": len(symbols), "cached": 0, "refreshed": 0, "readjusted": 0,
                        "readjust_refused": 0, "readjust_shortened": 0, "errors": 0, "single_retries": 0,
                        "gave_up": False}
        for s in symbols:
            self.errors.pop(s, None)
        if refresh:
            self._sweep_temp_files()
        cached = {}
        for s in symbols:
            df = self._read(s)
            if df is not None:
                cached[s] = df
        self.summary["cached"] = len(cached)
        fresh = self._refresh(symbols, cached) if refresh else {}
        out = {}
        for s in symbols:
            df = fresh.get(s, cached.get(s))
            if df is None:
                self.errors.setdefault(s, ERR_DEAD if refresh else ERR_UNCACHED)
            else:
                out[s] = df
        self.summary.update(refreshed=len(fresh), errors=sum(s in self.errors for s in symbols),
                            single_retries=self.yahoo.single_retries, gave_up=self.yahoo.gave_up)
        log.info("prices: %(symbols)d symbols, %(cached)d cached, %(refreshed)d refreshed, %(readjusted)d "
                 "re-downloaded in full after a price re-adjustment, %(errors)d with errors", self.summary)
        return out

    def intraday(self, symbols: list[str], interval: str = "15m", period: str = "5d") -> dict[str, pd.DataFrame]:
        """Intraday bars straight from the downloader (no cache), tz-aware UTC index, without the bar that is
        still forming. Symbols without data are left out and listed in `intraday_errors`."""
        symbols = _unique(symbols)
        self.yahoo = YahooState()
        for s in symbols:
            self.intraday_errors.pop(s, None)
        got = self._call(symbols, self.intraday_errors, period=period, interval=interval) if symbols else {}
        delta, now = _interval_delta(interval), _utcnow()
        out = {}
        for s in symbols:
            frame = self._prepared(got, s, self.intraday_errors, intraday=True)
            if frame is not None and delta is not None:
                frame = frame[frame.index + delta <= now]           # a bar is final once its interval is over
                if frame.empty:
                    self.intraday_errors.setdefault(s, ERR_DEAD)
                    frame = None
            if frame is not None:
                out[s] = frame
        return out

    # -- download side

    def _call(self, symbols: list[str], errors: dict[str, str], *, start=None, period=None,
              interval="1d") -> dict[str, pd.DataFrame]:
        """One downloader call; an exception becomes an error entry for each symbol instead of propagating."""
        reasons: dict[str, str] = {}
        extras = {}
        if "errors" in self._extras:
            extras["errors"] = reasons
        if "state" in self._extras:
            extras["state"] = self.yahoo
        try:
            got = self._download(list(symbols), start=start, period=period, interval=interval, **extras) or {}
        except Exception as exc:
            for s in symbols:
                errors[s] = _exception_reason(exc)
            return {}
        for s in symbols:
            if s not in got and s in reasons:
                errors[s] = reasons[s]
        return got

    @staticmethod
    def _prepared(got: dict, symbol: str, errors: dict[str, str], intraday: bool = False) -> pd.DataFrame | None:
        """The downloader's frame for `symbol`, normalized and cleaned; None (with a reason in `errors`
        unless the call itself already recorded one) when there is no usable row. Never raises."""
        try:
            frame = got.get(symbol)
            if frame is not None and len(frame):
                frame = _drop_close_only(frame.set_axis(_normalize_index(frame.index, intraday), axis=0))
                frame = clean(frame if intraday else _drop_future(frame))      # (intraday: see intraday())
                if len(frame):
                    return frame
        except Exception as exc:                        # one malformed frame must not sink the others
            errors[symbol] = f"{ERR_BAD}: {type(exc).__name__}: {exc}"
        errors.setdefault(symbol, ERR_DEAD)
        return None

    def _refresh(self, symbols: list[str], cached: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
        """Download and merge; returns (and saves) the frames that got new data."""
        groups: dict[str | None, list[str]] = {}        # start date of the request (None: full history) -> symbols
        for s in symbols:
            start = None
            if s in cached:
                start = (cached[s].index.max() - pd.Timedelta(days=OVERLAP_DAYS)).strftime("%Y-%m-%d")
            groups.setdefault(start, []).append(s)
        # the big incremental groups first and the never-seen symbols (mostly dead tickers) last, so that
        # a rate limit in the middle of the run costs the least valuable requests
        order = sorted(groups, key=lambda k: (k is None, -len(groups[k]), k or ""))
        full_history = f"{config.HISTORY_YEARS}y"
        fresh: dict[str, pd.DataFrame] = {}
        readjusted: dict[str, bool] = {}                # symbol -> True: no date in common with the cache
        for start in order:
            group = groups[start]
            got = self._call(group, self.errors, start=start, period=None if start else full_history)
            for s in group:
                new = self._prepared(got, s, self.errors)
                if new is None:
                    continue
                if s not in cached:
                    fresh[s] = new
                elif _adjustment_changed(cached[s], new):
                    readjusted[s] = cached[s].index.intersection(new.index).empty
                else:
                    fresh[s] = clean(pd.concat([cached[s], new]))       # new rows come last, so they win
        if readjusted:                                  # history changed under us: start over, all together
            self.summary["readjusted"] = len(readjusted)
            log.info("prices: %d symbols re-downloaded in full after a price re-adjustment: %s%s", len(readjusted),
                     ", ".join(list(readjusted)[:10]), ", ..." if len(readjusted) > 10 else "")
            got = self._call(list(readjusted), self.errors, period=full_history)
            for s, unrelated in readjusted.items():
                full = self._prepared(got, s, self.errors)
                if full is None:                        # keep the consistent old cache, retry next run
                    self.errors[s] = f"{ERR_READJUST}: {self.errors[s]}"
                    continue
                if not unrelated and not _reaches_back(full, cached[s]):
                    # (a download that shares no date with the cache replaces it whatever its length: the
                    # old bars belong to something else. One that overlaps must also be as long.)
                    if not _cache_is_stale(full, cached[s]):
                        self.summary["readjust_refused"] += 1
                        self.errors[s] = (f"{ERR_READJUST}: istoric incomplet, începe la {full.index[0].date()} "
                                          f"iar cache-ul la {cached[s].index[0].date()}")
                        log.warning("prices: %s: the full re-download starts at %s but the cache at %s; cache kept",
                                    s, full.index[0].date(), cached[s].index[0].date())
                        continue
                    # A refusal that goes on while the cache falls behind freezes the symbol for good: the
                    # shorter history is better than none, and a later full download restores the rest.
                    self.summary["readjust_shortened"] += 1
                    log.warning("prices: %s: the full re-download starts at %s but the cache at %s; the cache's last "
                                "bar (%s) is more than %d days behind %s, so the shorter history is taken",
                                s, full.index[0].date(), cached[s].index[0].date(), cached[s].index[-1].date(),
                                STALE_CACHE_DAYS, full.index[-1].date())
                fresh[s] = full
        for s in fresh:
            fresh[s] = _trim(fresh[s])
            self._write(s, fresh[s])
        return fresh

    # -- cache side

    def _path(self, symbol: str) -> Path:
        return self.cache_dir / f"{_slug(symbol)}.parquet"

    def _read(self, symbol: str) -> pd.DataFrame | None:
        path = self._path(symbol)
        if not path.exists():
            return None
        try:
            import pyarrow.parquet as pq                # (pd.read_parquet is 4x slower per small file)
            df = pq.read_table(path).to_pandas()[list(FIELDS)].astype("float64")
            df.index = _normalize_index(df.index, False)
            df = _drop_future(df)                       # (a cache written before future rows were refused)
            if df.index.has_duplicates or not df.index.is_monotonic_increasing:
                df = clean(df)
        except Exception as exc:                        # corrupt or foreign file: treat as not cached
            log.warning("unreadable cache file %s: %r", path, exc)
            return None
        return df if len(df) else None

    def _sweep_temp_files(self) -> None:
        """Delete the temp files an interrupted run left behind (their names are random, so nothing would
        ever overwrite them). One that is being written right now is seconds old, not an hour."""
        cutoff = time.time() - STALE_TEMP_SECONDS
        try:
            for path in self.cache_dir.glob("*.tmp"):
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _write(self, symbol: str, df: pd.DataFrame) -> None:
        path = self._path(symbol)
        tmp = None
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")      # unique: no clash between runs
            tmp = Path(name)
            with os.fdopen(fd, "wb") as handle:
                pq.write_table(pa.Table.from_pandas(df), handle)
            os.replace(tmp, path)                       # atomic: a crash never leaves a half-written cache file
            tmp = None
        except Exception as exc:
            self.errors[symbol] = f"{ERR_WRITE}: {type(exc).__name__}: {exc}"
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
