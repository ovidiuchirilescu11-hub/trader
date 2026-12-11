"""The instrument universe: every symbol the engine scans (about 2,000).

* Non-stock instruments (UCITS ETFs/ETCs, indices, commodity futures, forex, crypto) are curated in
  ``universe_static.json``.
* Stocks are scraped from Wikipedia index-constituent pages (``fetch_index_members``). A committed snapshot
  of that scrape, ``universe_fallback.json``, keeps offline runs and CI working.
* ``load_universe`` caches the full build in ``var/universe.json`` for 30 days.

All symbols are Yahoo Finance tickers.
"""
from __future__ import annotations

import dataclasses
import functools
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from trader import config

CLASSES = ("stock_us", "stock_eu", "stock_ro", "etf", "index", "commodity", "forex", "crypto")

_HERE = Path(__file__).resolve().parent
_STATIC_PATH = _HERE / "universe_static.json"
_FALLBACK_PATH = _HERE / "universe_fallback.json"

# Symbols that no longer trade (taken private or delisted) but can still sit on a stale Wikipedia page, in the
# committed snapshot or in a cached build. They are dropped everywhere the universe is built or read.
DELISTED = frozenset({"ECV.DE"})        # Encavis: taken private, no prices any more
MAX_AGE_DAYS = 30                      # var/universe.json is rebuilt when older than this
_FX_CRYPTO = ("crypto", "forex", "commodity")


@dataclass(frozen=True)
class Instrument:
    symbol: str          # Yahoo ticker
    name: str            # display name
    cls: str             # one of CLASSES
    exchange: str        # short code: US, XETRA, LSE, PAR, ..., CME, FX, CRYPTO, INDEX
    currency: str        # quote currency as Yahoo reports it ("GBp" = pence, "USX" = US cents)
    country: str         # ISO-2, "" when not applicable
    tradable: bool       # real-buyable at XTB (False = context / analysis proxy only)


_FIELDS = tuple(f.name for f in dataclasses.fields(Instrument))

# The 40-symbol mini universe: offline, deterministic, at least one of every class.
MINI = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "JPM", "XOM", "JNJ", "KO", "AMD",
    "SAP.DE", "SIE.DE", "ASML.AS", "MC.PA", "NESN.SW", "SHEL.L", "AIR.PA", "ALV.DE",
    "TLV.RO", "SNP.RO",
    "VWCE.DE", "CSPX.L", "EQQQ.DE", "4GLD.DE",
    "^GSPC", "^NDX", "^GDAXI", "^VIX",
    "GC=F", "CL=F", "SI=F",
    "EURUSD=X", "EURRON=X", "USDJPY=X",
    "BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD",
]

# The mini universe's stocks are hardcoded so that it needs neither the network nor the big snapshot.
_MINI_STOCKS = {
    "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "Nvidia", "AMZN": "Amazon", "GOOGL": "Alphabet (Google)",
    "META": "Meta Platforms", "TSLA": "Tesla", "JPM": "JPMorgan Chase", "XOM": "Exxon Mobil",
    "JNJ": "Johnson & Johnson", "KO": "Coca-Cola", "AMD": "AMD",
    "SAP.DE": "SAP", "SIE.DE": "Siemens", "ASML.AS": "ASML Holding", "MC.PA": "LVMH",
    "NESN.SW": "Nestlé", "SHEL.L": "Shell", "AIR.PA": "Airbus", "ALV.DE": "Allianz",
    "TLV.RO": "Banca Transilvania", "SNP.RO": "OMV Petrom",
}


def slug(symbol: str) -> str:
    """File-system-safe key: '^GSPC' -> 'IDX_GSPC', 'GC=F' -> 'GC_F', 'EURUSD=X' -> 'EURUSD_X'; other chars kept."""
    s = symbol.strip()
    if s.startswith("^"):
        s = "IDX_" + s[1:]
    return s.replace("=", "_")


# ------------------------------------------------------------------------------------------ stocks by market

# Yahoo suffix -> (class, exchange, currency, country)
_MARKETS = {
    "":    ("stock_us", "US",    "USD", "US"),
    ".DE": ("stock_eu", "XETRA", "EUR", "DE"),
    ".PA": ("stock_eu", "PAR",   "EUR", "FR"),
    ".L":  ("stock_eu", "LSE",   "GBp", "GB"),
    ".AS": ("stock_eu", "AMS",   "EUR", "NL"),
    ".MC": ("stock_eu", "BME",   "EUR", "ES"),
    ".MI": ("stock_eu", "MIL",   "EUR", "IT"),
    ".SW": ("stock_eu", "SIX",   "CHF", "CH"),
    ".ST": ("stock_eu", "STO",   "SEK", "SE"),
    ".WA": ("stock_eu", "WSE",   "PLN", "PL"),
    ".RO": ("stock_ro", "BVB",   "RON", "RO"),
}
_SUFFIXES = tuple(s for s in _MARKETS if s)
_SYMBOL_RE = re.compile(r"[A-Z0-9]{1,10}(-[A-Z0-9]{1,4})*(\.[A-Z]{1,2})?")


def _suffix_of(symbol: str) -> str:
    return next((s for s in _SUFFIXES if symbol.endswith(s)), "")


def _stock(symbol: str, name: str) -> Instrument:
    """A stock Instrument; class, exchange, currency and country follow from the Yahoo suffix."""
    cls, exchange, currency, country = _MARKETS[_suffix_of(symbol)]
    return Instrument(symbol, name or symbol, cls, exchange, currency, country, True)


# ------------------------------------------------------------------------------------------ Wikipedia scrape

# Wikimedia answers a bare browser User-Agent from a script with HTTP 429; a descriptive one is let through.
_UA = "Mozilla/5.0 (compatible; TRADER-universe/0.1; personal market-analysis tool)"
_PAUSE = 1.0                           # seconds between Wikipedia requests (be polite)
_TICKER_HEADERS = ("ticker", "symbol", "ticker symbol", "stock symbol", "simbol bursa")
_NAME_HEADERS = ("company", "security", "name", "companie", "company name")


@dataclass(frozen=True)
class _Source:
    label: str
    suffix: str                        # Yahoo suffix of the index's home market ("" = US)
    pages: tuple = ()                  # (wikipedia language, page title), tried in order
    min_rows: int = 1                  # fewer parsed rows than this = the page changed = failed
    listing: tuple = ()                # curated (symbol, name) pairs instead of a page


# WIG20: no Wikipedia page carries Yahoo-style tickers (the English page lists names only, the es/fr pages
# GPW long codes such as PKNORLEN), so the constituents are curated here (Dec 2026, all checked on Yahoo).
# Review when the index is reshuffled (quarterly).
_WIG20 = (
    ("PKO.WA", "PKO Bank Polski"), ("PKN.WA", "PKN Orlen"), ("PEO.WA", "Bank Pekao"),
    ("KGH.WA", "KGHM Polska Miedź"), ("PZU.WA", "PZU"), ("LPP.WA", "LPP"),
    ("EBP.WA", "Erste Bank Polska (fost Santander Bank Polska)"), ("ALE.WA", "Allegro"),
    ("CDR.WA", "CD Projekt"), ("DNP.WA", "Dino Polska"), ("MBK.WA", "mBank"), ("ZAB.WA", "Żabka Group"),
    ("ALR.WA", "Alior Bank"), ("KTY.WA", "Grupa Kęty"), ("TPE.WA", "Tauron Polska Energia"),
    ("PGE.WA", "PGE"), ("BDX.WA", "Budimex"), ("KRU.WA", "Kruk"), ("PCO.WA", "Pepco Group"),
    ("MDV.WA", "Modivo"),
)

SOURCES = (
    _Source("S&P 500", "", (("en", "List_of_S%26P_500_companies"),), 450),
    _Source("S&P 400", "", (("en", "List_of_S%26P_400_companies"),), 350),
    _Source("S&P 600", "", (("en", "List_of_S%26P_600_companies"),), 500),
    _Source("DAX", ".DE", (("en", "DAX"),), 35),
    _Source("MDAX", ".DE", (("en", "MDAX"),), 40),
    _Source("CAC 40", ".PA", (("en", "CAC_40"),), 35),
    _Source("FTSE 100", ".L", (("en", "FTSE_100_Index"),), 90),
    _Source("AEX", ".AS", (("en", "AEX_index"),), 20),
    _Source("IBEX 35", ".MC", (("en", "IBEX_35"),), 30),
    _Source("FTSE MIB", ".MI", (("en", "FTSE_MIB"),), 35),
    _Source("SMI", ".SW", (("en", "Swiss_Market_Index"),), 18),
    _Source("OMXS30", ".ST", (("en", "OMX_Stockholm_30"),), 25),
    _Source("WIG20", ".WA", listing=_WIG20),
    _Source("BET", ".RO", (("en", "BET_Index"), ("ro", "Indicele_Bursei_de_Valori_Bucure%C8%99ti")), 12),
)


def _warn(msg: str) -> None:
    print(f"WARNING universe: {msg}", file=sys.stderr)


def _clean(cell: object) -> str:
    """Cell text without footnote markers like [1], non-breaking spaces or NaN."""
    if cell is None or (isinstance(cell, float) and cell != cell):
        return ""
    s = re.sub(r"\[[^\]]*\]", "", str(cell)).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _header(col: object) -> str:
    """Normalised header text; a MultiIndex header (a 'changes' table's 'Added | Ticker') never matches."""
    if isinstance(col, tuple):
        col = " | ".join(str(c) for c in col)
    return _clean(col).lower().replace("ă", "a").replace("ș", "s").replace("ş", "s")


def _normalise_ticker(raw: object, suffix: str) -> str | None:
    """Wikipedia cell -> Yahoo symbol, or None. 'BVB: TLV' -> 'TLV.RO', 'BT.A' -> 'BT-A.L', 'BP.' -> 'BP.L',
    'BRK.B' -> 'BRK-B' (US). A ticker that already carries a known suffix keeps it: 'AIR.PA' in the DAX list
    stays 'AIR.PA' and is never doubled to 'AIR-PA.DE'."""
    s = _clean(raw).upper()
    if ":" in s:
        s = s.rsplit(":", 1)[1].strip()
    parts = s.split()
    if not parts:
        return None
    # 'VOLV B' -> 'VOLV-B'; 'TLV Arhivat in 31 decembrie ...' -> 'TLV'
    s = f"{parts[0]}-{parts[1]}" if len(parts) > 1 and len(parts[1]) == 1 else parts[0]
    s = s.rstrip(".")
    base, own = s, suffix
    if suffix:
        sfx = next((x for x in _SUFFIXES if s.endswith(x) and len(s) > len(x)), "")
        if sfx:
            base, own = s[: -len(sfx)], sfx
        elif re.search(r"\.[A-Z]{2,}$", s):    # a suffix we do not cover (.BR, .LS, ...): not ours
            return None
    sym = base.replace(".", "-") + own
    if not re.search(r"[A-Z]", base) or not _SYMBOL_RE.fullmatch(sym):    # a pure number is a table total, not a ticker
        return None
    return sym


def _members_from_html(html: str, suffix: str) -> list[Instrument]:
    """Instruments from the table that has a ticker/symbol column (the one yielding most rows wins)."""
    best: list[Instrument] = []
    for df in pd.read_html(io.StringIO(html)):
        heads = [_header(c) for c in df.columns]
        tcol = next((i for i, h in enumerate(heads) if h in _TICKER_HEADERS), None)
        if tcol is None:
            continue
        ncol = next((i for i, h in enumerate(heads) if h in _NAME_HEADERS), None)
        rows: dict[str, Instrument] = {}
        for _, row in df.iterrows():
            sym = _normalise_ticker(row.iloc[tcol], suffix)
            if sym and sym not in rows:
                rows[sym] = _stock(sym, _clean(row.iloc[ncol]) if ncol is not None else "")
        if len(rows) > len(best):
            best = list(rows.values())
    return best


def _get(url: str, tries: int = 3) -> str:
    """GET with a descriptive User-Agent; retries 429/5xx (honouring Retry-After) and network errors."""
    err: Exception | None = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            err = exc
            if exc.code not in (429, 500, 502, 503, 504):
                break
            retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
            time.sleep(min(int(retry_after) if retry_after.isdigit() else 3 * (attempt + 1), 20))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            err = exc
            time.sleep(2 * (attempt + 1))
    assert err is not None
    raise err


def _fetch_source(src: _Source) -> list[Instrument]:
    if src.listing:
        return [_stock(sym, name) for sym, name in src.listing]
    problems = []
    for lang, title in src.pages:
        try:
            rows = _members_from_html(_get(f"https://{lang}.wikipedia.org/wiki/{title}"), src.suffix)
        except Exception as exc:                       # network, HTTP error, no tables, parse error
            problems.append(f"{lang}:{title}: {type(exc).__name__}: {exc}")
            continue
        if len(rows) >= src.min_rows:
            return rows
        problems.append(f"{lang}:{title}: only {len(rows)} rows (expected >= {src.min_rows})")
    raise RuntimeError("; ".join(problems))


def _scrape() -> tuple[list[Instrument], list[_Source]]:
    """(members, failed sources). One broken page is warned about and skipped, never fatal."""
    members: list[Instrument] = []
    failed: list[_Source] = []
    seen: set[str] = set()
    for k, src in enumerate(SOURCES):
        if k and not src.listing:
            time.sleep(_PAUSE)
        try:
            rows = _fetch_source(src)
        except Exception as exc:
            _warn(f"{src.label} failed ({exc})")
            failed.append(src)
            continue
        fresh = [i for i in rows if i.symbol not in seen]
        seen.update(i.symbol for i in fresh)
        members += fresh
    return members, failed


def fetch_index_members() -> list[Instrument]:
    """Stocks of all index sources, deduped by symbol (first wins). Needs the network."""
    return _scrape()[0]


# ------------------------------------------------------------------------------------------ files and building

def _read_instruments(path: Path) -> list[Instrument]:
    out = []
    for d in json.loads(path.read_text(encoding="utf-8")):
        inst = Instrument(**{k: d[k] for k in _FIELDS})
        if inst.cls not in CLASSES:
            raise ValueError(f"{path.name}: unknown class {inst.cls!r} for {inst.symbol}")
        out.append(inst)
    return out


def _write_instruments(path: Path, items: list[Instrument]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps([dataclasses.asdict(i) for i in items], ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


@functools.lru_cache(maxsize=1)
def _static() -> tuple[Instrument, ...]:
    return tuple(_read_instruments(_STATIC_PATH))


def static_instruments() -> list[Instrument]:
    """ETFs/ETCs, indices, commodities, forex and crypto, from universe_static.json."""
    return list(_static())


def _snapshot() -> list[Instrument]:
    """The committed copy of the last full Wikipedia scrape."""
    try:
        return _read_instruments(_FALLBACK_PATH)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _warn(f"cannot read {_FALLBACK_PATH.name} ({exc}); stocks are missing")
        return []


def _dedupe(items) -> list[Instrument]:
    seen: set[str] = set()
    out = []
    for inst in items:
        if inst.symbol not in seen and inst.symbol not in DELISTED:
            seen.add(inst.symbol)
            out.append(inst)
    return out


class _Built(list):
    """What build_universe returns: a plain list that also knows whether every source was fetched fresh."""
    complete: bool = True


def build_universe(online: bool = True) -> list[Instrument]:
    """Stocks + static instruments, deduped by symbol (first wins).

    Online: the Wikipedia scrape; a source that fails (or parses to implausibly few rows) is patched from the
    committed snapshot, market by market. Offline, or if the scrape blows up: the snapshot alone."""
    members: list[Instrument] = []
    complete = False
    if online:
        try:
            members, failed = _scrape()
            complete = not failed
            if failed:
                holes = {_MARKETS[s.suffix][:2] for s in failed}      # (class, exchange) groups to patch
                members += [i for i in _snapshot() if (i.cls, i.exchange) in holes]
        except Exception as exc:
            _warn(f"online build failed ({type(exc).__name__}: {exc}); using the bundled snapshot")
            members, complete = [], False
    if not members:
        members = _snapshot()
    result = _Built(_dedupe(members + static_instruments()))
    result.complete = complete
    return result


def _mini() -> list[Instrument]:
    static = {i.symbol: i for i in static_instruments()}
    out = []
    for sym in MINI:
        if sym in static:
            out.append(static[sym])
        elif sym in _MINI_STOCKS:
            out.append(_stock(sym, _MINI_STOCKS[sym]))
        else:
            raise KeyError(f"MINI symbol {sym} is in neither universe_static.json nor the mini stock list")
    return out


def _cached_full(path: Path) -> list[Instrument] | None:
    try:
        if time.time() - path.stat().st_mtime > MAX_AGE_DAYS * 86400:
            return None
        return [i for i in _read_instruments(path) if i.symbol not in DELISTED] or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load_universe(mode: str = "full") -> list[Instrument]:
    """'full': var/universe.json while younger than 30 days, else a fresh build_universe() saved there
    (a build that had to fall back on the snapshot is not saved, so the next run retries the network).
    'mini': the 40 symbols of MINI, offline. 'fx_crypto': crypto, forex and commodity instruments."""
    if mode == "mini":
        return _mini()
    if mode == "fx_crypto":
        return [i for i in static_instruments() if i.cls in _FX_CRYPTO]
    if mode != "full":
        raise ValueError(f"unknown universe mode {mode!r} (full, mini, fx_crypto)")
    path = config.VAR / "universe.json"
    cached = _cached_full(path)
    if cached is not None:
        return cached
    built = build_universe()
    if getattr(built, "complete", True):
        _write_instruments(path, list(built))
    return list(built)
