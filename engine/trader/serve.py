"""Local server for laptop mode.

Serves ``web/`` plus the same ``/api/*`` routes the Cloudflare Pages Functions expose, backed by files under ``var/``
and ``web/data``. There is no login: the server only ever listens on 127.0.0.1.

    python -m trader.serve [--port N] [--open] [--radar] [--stop]

Without --port it takes the first usable port of 7862-7869 (another local Gradio app holds 7860 and other Gradio apps
7861 and up). A second launch finds the TRADER that is already running by asking it ``GET /api/ping``: the same code
means "just show its window", older code means "stop that one and take its place", and anything else is another
program, which is left alone.

The live layer keeps the same keys here as in the cloud, as ``var/kv/<key with ':' spelled '__'>.json`` (trader.store):
the owner's state is ``state:owner`` (``GET/PUT /api/state``; a ``var/state.json`` from before is moved there once, when
the server starts, and a state that exists but cannot be read is a 503, never the default state), and ``GET /api/live``
and ``GET /api/intra`` serve ``live:bundle``, which the radar writes, and ``GET /api/dayplan`` serves Planul zilei,
``{eu, us, recent}`` as in the cloud, from ``dayplan:eu``, ``dayplan:us`` and ``dayplan:ledger``, which the dayplan job
writes (``python -m trader.jobs dayplan`` on this laptop writes the same keys). With --radar a thread starts
``python -m trader.jobs radar`` every 15 minutes (at :01, :16, :31 and :46), one run at a time, as a subprocess like the
scan, and skips a slot while a scan is running. A job started here sends nothing to Telegram (see trader.jobs).
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.request
import webbrowser
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

from trader import config, fsutil
from trader.config import ROOT
from trader.store import LocalStore, StoreError

PORTS = tuple(range(7862, 7870))
DEFAULT_PORT = PORTS[0]
OWNER_KEY = "state:owner"            # var/kv/state__owner.json: where the radar reads the owner's positions and settings
BUNDLE_KEY = "live:bundle"           # var/kv/live__bundle.json: what the radar writes
DAYPLAN_KEYS = ("dayplan:eu", "dayplan:us", "dayplan:ledger")      # var/kv/dayplan__eu.json ...: what the dayplan job writes
DAYPLAN_RECENT = 10                  # rows of the paper ledger in GET /api/dayplan, as functions/api/dayplan.js
DAYPLAN_NOT_ACTIVATED = "neactivat"  # a ledger row of an order that never triggered: not a result, never in `recent`
STATE_UNREADABLE = ("Starea ta (pozițiile, stelele și setările) nu poate fi citită acum, așa că nu am schimbat nimic. "
                    "Încearcă din nou peste un minut.")
INTRA_MAX_SYMBOL = 40                # as functions/api/intra.js
RADAR_PERIOD = 15 * 60               # seconds between radar runs
RADAR_OFFSET = 60                    # ... which start a minute after the quarter hour, when its last bars are in
RADAR_FIRST_DELAY = 5.0              # seconds after the server starts until the first run
MAX_STATE_BYTES = 100 * 1024
MAX_STARS = 500
_DISCARD_LIMIT = 8 * 1024 * 1024     # most of an oversize request body we read off the socket before answering it
_PING_TIMEOUT = 1.0                  # seconds to wait for whatever answers on a port that is in use
_STOP_WAIT = 5.0                     # seconds an older TRADER gets to release its port
_LOG_LIMIT = 1_000_000               # serve.log is kept under about this many bytes (plus one serve.log.1)
_STATE_KEYS = frozenset({"v", "settings", "positions", "stars", "updated_at"})
_SETTING_CCYS = ("EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")   # the JS /^\d{4}-\d{2}-\d{2}$/: ASCII digits, nothing after
_EDGE = Path("Microsoft") / "Edge" / "Application" / "msedge.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)      # Windows: run a child without flashing a console

# An explicit table: the Windows registry can map .js to text/plain, and then the browser refuses ES modules.
_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".pdf": "application/pdf",
}


def _default_state() -> dict:
    return {"v": 1,
            "settings": {"account": 1000, "currency": "EUR", "risk_pct": 1.0,
                         "alerts": {"telegram": True, "quiet_from": "00:00", "quiet_to": "07:00",
                                    "types": ["entry", "stop", "target", "move", "news", "event", "trend"]}},
            "positions": [], "stars": [], "updated_at": None}


def _default_live() -> dict:
    return {"schema": 1, "radar": [], "market": [], "news": [], "calendar": [], "earnings": [], "mood": {}, "meta": {}}


def _dumps(obj) -> bytes:
    """JSON for a reply. Never NaN or infinity: a browser's JSON.parse rejects them."""
    return json.dumps(obj, ensure_ascii=False, default=str, allow_nan=False).encode("utf-8")


def _now_iso() -> str:
    """UTC time as ISO 8601 with milliseconds and a Z, the format of JavaScript's ``toISOString()``."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _reject_constant(name: str):
    raise ValueError(f"{name} is not allowed in JSON")


# ---- serve.log ----------------------------------------------------------------------------------------------------

_log_lock = threading.Lock()


def _rotate(path: Path, limit: int = _LOG_LIMIT) -> None:
    """Keep ``path`` under about ``limit`` bytes: copy it to ``<path>.1`` (replacing the old copy), then empty it.

    Emptied in place rather than renamed: under pythonw our own sys.stderr holds serve.log open, and Windows will not
    rename a file that is open.
    """
    try:
        if path.stat().st_size <= limit:
            return
        shutil.copyfile(path, path.with_name(path.name + ".1"))
        with open(path, "r+b") as f:
            f.truncate(0)
    except OSError:
        pass


def _log(var_dir: Path, message: str) -> None:
    """Append a line to var/serve.log. Never raises: logging must not take a request down."""
    try:
        with _log_lock:
            var_dir.mkdir(parents=True, exist_ok=True)
            path = var_dir / "serve.log"
            _rotate(path)
            with open(path, "a", encoding="utf-8", errors="backslashreplace") as f:
                f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}\n")
    except OSError:
        pass


# ---- which code is running ----------------------------------------------------------------------------------------

_VERSION_SKIP_DIRS = frozenset({"__pycache__", "node_modules", ".git"})
_VERSION_SKIP_FILES = frozenset({"thumbs.db", "desktop.ini", ".ds_store"})     # Explorer and macOS litter


def code_version(root: Path = ROOT) -> str:
    """12 hex digits that change whenever the code on disk changes.

    A hash of the relative paths, sizes and modification times of engine/trader/**/*.py, engine/pyproject.toml and
    web/**. web/data is left out: a scan rewrites it every day and that is not a new version of the program.
    """
    root = Path(root)
    entries = []

    def add(path: Path) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        entries.append(f"{path.relative_to(root).as_posix()}|{st.st_size}|{st.st_mtime_ns}")

    for base, suffix in ((root / "engine" / "trader", ".py"), (root / "web", "")):
        for here, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in _VERSION_SKIP_DIRS and not (d == "data" and Path(here) == root / "web")]
            for name in files:
                if name.endswith(suffix) and name.lower() not in _VERSION_SKIP_FILES:
                    add(Path(here) / name)
    add(root / "engine" / "pyproject.toml")
    return hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()[:12]


# ---- what a request may ask for -----------------------------------------------------------------------------------

_DEVICE = re.compile(r"(con(in\$|out\$)?|prn|aux|nul|(com|lpt)[0-9\u00b9\u00b2\u00b3])", re.IGNORECASE)


def _bad_part(part: str) -> bool:
    """True for a path segment that must never reach the file system.

    ``:`` is an NTFS alternate data stream (``ghid.pdf:Zone.Identifier``) or a drive letter; a trailing dot or space
    is trimmed by Windows, so ``index.html.`` would serve ``index.html``; control characters have no business in a
    file name; and CON, NUL, COM1 ... (with or without an extension) are devices, not files. ``.`` and ``..`` end in a
    dot, so they land here too.
    """
    if ":" in part or part[-1] in ". " or any(unicodedata.category(ch) == "Cc" for ch in part):
        return True
    return _DEVICE.fullmatch(part.split(".", 1)[0].rstrip(" ")) is not None


def _path_parts(path: str) -> list[str] | None:
    """The segments of a URL path (empty ones dropped, ``\\`` counted as a separator), or None if any is unsafe."""
    parts = [p for p in re.split(r"[/\\]", path) if p]
    return None if any(_bad_part(p) for p in parts) else parts


def _is(target: Path, check) -> bool:
    """``check(target)``, False when the file system refuses the question (e.g. a name too long for Linux)."""
    try:
        return check(target)
    except OSError:
        return False


def _safe_join(base: Path, parts: list[str]) -> Path | None:
    """``base/parts`` resolved, or None when it would land outside ``base`` (symlinks and junctions included)."""
    try:
        target = base.joinpath(*parts).resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    return target if target.is_relative_to(base) else None


_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?", re.IGNORECASE)


def _host_ok(value: str, port: int) -> bool:
    """A Host header that names this machine and, when it carries a port, this server's.

    A full match leaves no room for user info (``evil@127.0.0.1``), a trailing dot, a path or any other trick.
    """
    m = _HOST.fullmatch(value)
    return m is not None and (m.group(2) is None or int(m.group(2)) == port)


def _origin_ok(value: str, port: int) -> bool:
    """An Origin that is exactly this server, reached by one of its three local names."""
    return value in (f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}")


def _finite(x) -> bool:
    """A JSON number that is not NaN or ±Infinity (booleans are not numbers).

    An integer beyond the float range counts as infinite, as the cloud's JSON.parse reads it: math.isfinite would raise
    OverflowError on it (a 500 instead of the cloud's 400).
    """
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def _is_iso_date(x) -> bool:
    """``YYYY-MM-DD`` naming a real calendar day."""
    if not isinstance(x, str) or not _ISO_DATE.fullmatch(x):
        return False
    try:
        date.fromisoformat(x)
    except ValueError:
        return False
    return True


def _settings_problem(s: dict) -> str | None:
    """The optional settings keys of the execution tips, checked only when present; every other key is kept as it is.

    The same rules and messages as the cloud's ``settingsError`` (functions-lib/auth.js).
    """
    if "cfd_ok" in s and not isinstance(s["cfd_ok"], bool):
        return "settings.cfd_ok trebuie să fie true sau false"
    if "max_lev" in s and not (_finite(s["max_lev"]) and s["max_lev"] in (1, 1.5, 2)):
        return "settings.max_lev trebuie să fie 1, 1,5 sau 2"
    if "acc_ccys" in s:
        ccys = s["acc_ccys"]
        if not (isinstance(ccys, list) and 1 <= len(ccys) <= 8
                and all(isinstance(c, str) and c in _SETTING_CCYS for c in ccys) and len(set(ccys)) == len(ccys)):
            return "settings.acc_ccys trebuie să fie o listă de 1–8 monede diferite dintre " + ", ".join(_SETTING_CCYS)
    for key in ("first_trade", "cfd_ok_at"):
        if key in s and not _is_iso_date(s[key]):
            return f"settings.{key} trebuie să fie o dată AAAA-LL-ZZ"
    return None


def _position_problem(p) -> str | None:
    """One entry of ``positions``: id, symbol and date are text, entry and qty are finite numbers, stop is a finite
    number or null (and must be there), t1 is optional and, if given, a finite number or null, vehicle is optional and,
    if given, "real" or "cfd". Other keys are kept."""
    if not isinstance(p, dict):
        return "trebuie să fie un obiect"
    for key in ("id", "symbol", "date"):
        if not isinstance(p.get(key), str):
            return f"„{key}” trebuie să fie text"
    for key in ("entry", "qty"):
        if not _finite(p.get(key)):
            return f"„{key}” trebuie să fie un număr finit"
    if "stop" not in p or (p["stop"] is not None and not _finite(p["stop"])):
        return "„stop” trebuie să fie un număr finit sau null"
    if p.get("t1") is not None and not _finite(p["t1"]):
        return "„t1” trebuie să fie un număr finit sau null"
    if "vehicle" in p and not (isinstance(p["vehicle"], str) and p["vehicle"] in ("real", "cfd")):
        return "vehicle trebuie să fie real sau cfd"
    return None


def _state_problem(doc) -> str | None:
    """Why ``doc`` is not an acceptable owner state (the rules the cloud Functions apply too), or None."""
    if not isinstance(doc, dict):
        return "Starea trebuie să fie un obiect JSON"
    unknown = sorted(set(doc) - _STATE_KEYS)
    if unknown:
        return "Chei necunoscute: " + ", ".join(map(str, unknown))
    if not (_finite(doc.get("v")) and doc["v"] == 1):
        return "„v” trebuie să fie 1"
    if not isinstance(doc.get("settings"), dict):
        return "„settings” trebuie să fie un obiect"
    problem = _settings_problem(doc["settings"])
    if problem:
        return problem
    positions = doc.get("positions")
    if not isinstance(positions, list):
        return "„positions” trebuie să fie o listă"
    for i, p in enumerate(positions):
        problem = _position_problem(p)
        if problem:
            return f"positions[{i}]: {problem}"
    stars = doc.get("stars")
    if not isinstance(stars, list) or not all(isinstance(s, str) for s in stars):
        return "„stars” trebuie să fie o listă de texte"
    if len(stars) > MAX_STARS:
        return f"„stars” poate avea cel mult {MAX_STARS} elemente"
    return None


class _Unreadable(Exception):
    """The owner state is stored but cannot be read. That is no missing state: the default must not stand in for it, and
    nothing may be written over it (GET and PUT /api/state answer 503)."""


def _parse_object(text: str) -> dict:
    """The JSON object in `text`, strictly as a browser reads JSON (no NaN or Infinity); ValueError for anything else."""
    doc = json.loads(text, parse_constant=_reject_constant)
    if not isinstance(doc, dict):
        raise ValueError("not a JSON object")
    return doc


class _Reject(Exception):
    """Becomes a JSON error reply: ``{"error": message}`` with this status."""

    def __init__(self, status: int, message: str, allow: str | None = None):
        super().__init__(message)
        self.status, self.message, self.allow = status, message, allow


# ---- live prices (M3 T10a) ----------------------------------------------------------------------------------------
# GET /api/quote and GET /api/quotes, the laptop's twin of functions-lib/quote.js: recent bars and last prices from
# Yahoo's chart API. engine/tests/fixtures/yahoo_chart_cases.json keeps the two normalizations identical. Answers are
# kept 60 s in memory; Yahoo gets 10 s for the whole answer; any failure is a 503 whose reason stays in serve.log.

QUOTE_INTERVALS = {"1m": "1d", "5m": "5d", "15m": "1mo", "1d": "1y", "1wk": "5y"}    # interval -> range asked for
QUOTE_SUMMARY_RANGE = "1d"       # /api/quotes: 1d bars over 1d, where chartPreviousClose is the previous close
QUOTE_MAX_BARS = 400
QUOTE_MAX_SYMBOLS = 20
QUOTE_TTL = 60.0                 # seconds an answer is reused
QUOTE_TIMEOUT = 10.0             # seconds Yahoo gets for headers and body together
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
QUOTE_MSG = {
    "symbol": "Simbol invalid.",
    "interval": "Interval invalid: alege 1m, 5m, 15m, 1d sau 1wk.",
    "too_many": f"Cel mult {QUOTE_MAX_SYMBOLS} de simboluri odată.",
    "down": "Prețul live nu e disponibil acum. Încearcă din nou peste un minut.",
}
# The universe's spellings (NVDA, BRK-B, SAP.DE, ^GSPC, GC=F, EURUSD=X, DX-Y.NYB, BTC-USD); used with fullmatch.
_QUOTE_SYMBOL = re.compile(r"\^?[A-Z0-9][A-Z0-9.=-]{0,19}")
# Yahoo answers a client without a browser User-Agent with 429.
_YAHOO_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/158.0.0.0 Safari/537.36")
_QUOTE_MAX_BYTES = 4 * 1024 * 1024      # a chart answer for our ranges is under 300 KB
_QUOTE_STEP = {"1m": 60, "5m": 300, "15m": 900}
_DAY = 86400
# How late Yahoo shows each exchange (minutes), by meta.exchangeName: see functions-lib/quote.js DELAY_BY_EXCHANGE.
_DELAY_BY_EXCHANGE = {
    "NMS": 0, "NGM": 0, "NCM": 0, "NAS": 0, "NYQ": 0, "ASE": 0, "PCX": 0, "BTS": 0, "SNP": 0, "DJI": 0, "NIM": 0,
    "CCY": 0, "CCC": 0, "STO": 0,
    "CMX": 10, "NYM": 10, "CBT": 10, "CME": 10, "NYB": 20,
    "CXI": 15, "CGI": 15, "WCB": 15, "FGI": 15, "ZRH": 15, "HKG": 15, "OSA": 20, "JPX": 20,
    "GER": 15, "FRA": 15, "PAR": 15, "AMS": 15, "MIL": 15, "MCE": 15, "EBS": 15, "LSE": 15, "WSE": 15, "BVB": 15,
}
_DEFAULT_DELAY_MIN = 15
_MAX_STATED_DELAY_MIN = 120


class QuoteUnavailable(Exception):
    """Yahoo gave no usable answer. The reply is a 503 in Romanian; this message only goes to serve.log."""


def _num(x) -> float | None:
    """A finite number, or None. JSON true/false are not numbers here (Python counts bool as int; JavaScript does not),
    and neither is an integer past float range (JSON's 1 followed by 400 zeros: JavaScript reads Infinity)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        f = float(x)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _sig7(x: float) -> float:
    """7 significant digits, a tie rounded away from zero: exactly what JavaScript's ``Number(x.toPrecision(7))`` gives
    (Python's own formatting rounds a tie to even). Yahoo sends float32 values: 130.85 arrives as 130.85000610351562."""
    d = Decimal(x)
    if d == 0:
        return 0.0
    return float(d.quantize(Decimal(1).scaleb(d.adjusted() - 6), rounding=ROUND_HALF_UP))


def _round2(x: float) -> float | None:
    """Two decimals, halves up: the same IEEE steps as JavaScript's ``Math.floor(x * 100 + 0.5) / 100``. A result past
    float range (a ratio over a near-zero close) is None, as quote.js makes it null."""
    y = x * 100 + 0.5
    return math.floor(y) / 100 if math.isfinite(y) else None


def _whole_volume(v: float) -> int:
    """A whole volume; a sum past float range (two volumes near 1e308 in one bar) is 0, as in quote.js."""
    return math.floor(v + 0.5) if math.isfinite(v) else 0


def delay_minutes(meta) -> int:
    """Minutes Yahoo's prices for this meta block are late: Yahoo's own exchangeDataDelayedBy when it states one (0-120),
    else the exchange's from _DELAY_BY_EXCHANGE, else 0 for crypto and currencies, else 15."""
    meta = meta if isinstance(meta, dict) else {}
    stated = _num(meta.get("exchangeDataDelayedBy"))
    if stated is not None and 0 <= stated <= _MAX_STATED_DELAY_MIN:
        return math.floor(stated + 0.5)
    exchange = meta.get("exchangeName")
    exchange = exchange.upper() if isinstance(exchange, str) else ""
    if exchange in _DELAY_BY_EXCHANGE:
        return _DELAY_BY_EXCHANGE[exchange]
    if meta.get("instrumentType") in ("CRYPTOCURRENCY", "CURRENCY"):
        return 0
    return _DEFAULT_DELAY_MIN


def _bucket_of(interval: str, gmtoffset: float) -> Callable[[float], int]:
    """Start of the bar a time belongs to: multiples of the step in UTC intraday; midnight UTC of the exchange's date
    for 1d (the app's daily bars); the Monday of that date's week for 1wk."""
    step = _QUOTE_STEP.get(interval)
    if step:
        return lambda t: math.floor(t / step) * step
    weekly = interval == "1wk"

    def bucket(t: float) -> int:
        day = math.floor((t + gmtoffset) / _DAY)
        return (day - (day + 3) % 7 if weekly else day) * _DAY

    return bucket


def normalize_chart(payload, interval: str, range_: str) -> dict:
    """Yahoo's chart answer -> ``{t, o, h, l, c, v, last, last_t, ch_pct, delayed_min, src}``; the input is not changed.

    The rules of functions-lib/quote.js normalizeChart, step for step: entries without a numeric time or close are
    dropped, and so is one going back in time; each entry joins the bar of its time (Yahoo's "live" entry, stamped with
    the last trade, joins the bar it belongs to): first open, stretched high/low, last close, volumes added (a missing
    or negative one is 0); the 400 most recent bars; prices with 7 significant digits, whole volumes. ``last`` and
    ``last_t`` are regularMarketPrice / regularMarketTime, else the last close and entry; ``ch_pct`` is against
    previousClose (or chartPreviousClose over a 1-day range), else Yahoo's regularMarketChangePercent, else None.
    Raises QuoteUnavailable for Yahoo's error object, a malformed answer, or one with neither bars nor a price.
    """
    chart = payload.get("chart") if isinstance(payload, dict) else None
    results = chart.get("result") if isinstance(chart, dict) else None
    result = results[0] if isinstance(results, list) and results else None
    if not isinstance(result, dict) or chart.get("error") is not None:
        raise QuoteUnavailable("not a chart answer")
    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    times = result.get("timestamp") if isinstance(result.get("timestamp"), list) else []
    indicators = result.get("indicators") if isinstance(result.get("indicators"), dict) else {}
    quotes = indicators.get("quote")
    quote_ = quotes[0] if isinstance(quotes, list) and quotes and isinstance(quotes[0], dict) else {}

    def col(key: str) -> list:
        value = quote_.get(key)
        return value if isinstance(value, list) else []

    opens, highs, lows, closes, volumes = (col(k) for k in ("open", "high", "low", "close", "volume"))
    at = lambda values, i: _num(values[i]) if i < len(values) else None      # noqa: E731
    bucket = _bucket_of(interval, _num(meta.get("gmtoffset")) or 0.0)

    bars: list[dict] = []
    last_raw = None
    for i, raw_t in enumerate(times):
        t, c = _num(raw_t), at(closes, i)
        if t is None or c is None:
            continue
        start = bucket(t)
        prev = bars[-1] if bars else None
        if prev is not None and start < prev["t"]:
            continue
        o = at(opens, i)
        o = c if o is None else o
        h = at(highs, i)
        h = max(c if h is None else h, o, c)
        lo = at(lows, i)
        lo = min(c if lo is None else lo, o, c)
        v = max(0.0, at(volumes, i) or 0.0)
        if prev is not None and start == prev["t"]:
            prev["h"] = max(prev["h"], h)
            prev["l"] = min(prev["l"], lo)
            prev["c"] = c
            prev["v"] += v
        else:
            bars.append({"t": start, "o": o, "h": h, "l": lo, "c": c, "v": v})
        last_raw = t
    kept = bars[-QUOTE_MAX_BARS:]

    price = _num(meta.get("regularMarketPrice"))
    if price is None:
        price = kept[-1]["c"] if kept else None
    if price is None:
        raise QuoteUnavailable("no bars and no price")
    last = _sig7(price)
    stamp = _num(meta.get("regularMarketTime"))
    if stamp is None:
        stamp = last_raw
    prev_close = _num(meta.get("previousClose"))
    if prev_close is None and range_ == "1d":
        prev_close = _num(meta.get("chartPreviousClose"))
    stated = _num(meta.get("regularMarketChangePercent"))
    if prev_close is not None and prev_close > 0:
        ch_pct = _round2((last / prev_close - 1) * 100)
    elif stated is not None:
        ch_pct = _round2(stated)
    else:
        ch_pct = None
    return {
        "t": [b["t"] for b in kept],
        "o": [_sig7(b["o"]) for b in kept],
        "h": [_sig7(b["h"]) for b in kept],
        "l": [_sig7(b["l"]) for b in kept],
        "c": [_sig7(b["c"]) for b in kept],
        "v": [_whole_volume(b["v"]) for b in kept],
        "last": last,
        "last_t": None if stamp is None else math.floor(stamp),
        "ch_pct": ch_pct,
        "delayed_min": delay_minutes(meta),
        "src": "yahoo",
    }


def yahoo_chart_url(symbol: str, interval: str, range_: str) -> str:
    """Yahoo's chart URL: the symbol encoded into the path of the fixed host."""
    return f"{YAHOO_CHART}{quote(symbol, safe='')}?interval={quote(interval, safe='')}&range={quote(range_, safe='')}"


def fetch_yahoo_chart(symbol: str, interval: str, range_: str, *, timeout: float = QUOTE_TIMEOUT):
    """Yahoo's chart answer, parsed. Raises QuoteUnavailable for anything else, after ``timeout`` seconds at most.

    urllib's timeout applies to each network read, so the download runs on a daemon thread that is waited for
    ``timeout`` seconds in all: a reply that trickles in cannot hold a request thread for longer.
    TLS certificate verification stays on (urllib's default context).
    """
    request = urllib.request.Request(yahoo_chart_url(symbol, interval, range_),
                                     headers={"User-Agent": _YAHOO_UA, "Accept": "application/json"})
    outcome: dict = {}

    def download() -> None:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                body = resp.read(_QUOTE_MAX_BYTES + 1)
            if len(body) > _QUOTE_MAX_BYTES:
                raise QuoteUnavailable("answer over the size limit")
            outcome["payload"] = json.loads(body)
        except urllib.error.HTTPError as exc:
            exc.close()                         # the error is the reply: it holds the connection until closed
            outcome["error"] = QuoteUnavailable(f"HTTP {exc.code}")
        except Exception as exc:                # network, TLS, timeout, not JSON, too large
            outcome["error"] = exc if isinstance(exc, QuoteUnavailable) else QuoteUnavailable(f"{type(exc).__name__}: {exc}")

    worker = threading.Thread(target=download, name="yahoo-chart", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise QuoteUnavailable(f"no complete answer within {timeout:g} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["payload"]


class _Quotes:
    """Yahoo charts behind a small in-memory cache: one answer per (symbol, interval, range), reused for QUOTE_TTL
    seconds, at most ``max_entries`` of them (the oldest goes first). Failures are never kept. Thread-safe; two requests
    for the same chart at the same moment may both ask Yahoo, which is harmless.

    ``fetch(symbol, interval, range_)`` returns Yahoo's parsed answer (default: fetch_yahoo_chart); tests pass a fake.
    """

    def __init__(self, fetch: Callable | None = None, ttl: float = QUOTE_TTL, clock: Callable[[], float] | None = None,
                 max_entries: int = 256):
        self._fetch = fetch or fetch_yahoo_chart
        self._ttl = ttl
        self._clock = clock or time.monotonic
        self._max = max_entries
        self._lock = threading.Lock()
        self._kept: OrderedDict = OrderedDict()

    def chart(self, symbol: str, interval: str, range_: str) -> dict:
        """The normalized chart; raises QuoteUnavailable, also for an answer the normalization cannot read (a 503 for
        that symbol, never a 500 for the whole reply)."""
        key = (symbol, interval, range_)
        with self._lock:
            hit = self._kept.get(key)
            if hit is not None and 0 <= self._clock() - hit[0] < self._ttl:
                return hit[1]
        try:
            payload = self._fetch(symbol, interval, range_)
            data = normalize_chart(payload, interval, range_)
        except QuoteUnavailable:
            raise
        except Exception as exc:
            raise QuoteUnavailable(f"{type(exc).__name__}: {exc}") from exc
        with self._lock:
            self._kept.pop(key, None)
            self._kept[key] = (self._clock(), data)
            while len(self._kept) > self._max:
                self._kept.popitem(last=False)
        return data

    def summaries(self, symbols: list[str], deadline: float = QUOTE_TIMEOUT) -> tuple[dict, dict]:
        """``({symbol: {last, t, ch_pct, delayed_min}}, {symbol: reason})`` in the order of ``symbols``; the symbols
        that failed are only in the second dict.

        All symbols are asked at once (up to QUOTE_MAX_SYMBOLS, like the cloud's Promise.all), with one ``deadline``
        for the whole batch: a call still running then counts as failed. So the reply never takes much longer than one
        Yahoo call, well inside the app's 15 s (waves of calls would outlast it and show „Ești offline”).
        """
        def one(symbol: str):
            try:
                n = self.chart(symbol, "1d", QUOTE_SUMMARY_RANGE)
            except QuoteUnavailable as exc:
                return None, str(exc)
            return {"last": n["last"], "t": n["last_t"], "ch_pct": n["ch_pct"], "delayed_min": n["delayed_min"]}, None

        if not symbols:
            return {}, {}
        pool = ThreadPoolExecutor(max_workers=min(QUOTE_MAX_SYMBOLS, len(symbols)), thread_name_prefix="quotes")
        try:
            futures = [pool.submit(one, s) for s in symbols]
            wait(futures, timeout=deadline)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)       # a late call finishes on its own (it has its timeout)
        def outcome(f):
            if not f.done() or f.cancelled():
                return None, f"no answer within {deadline:g} s"
            exc = f.exception()
            return (None, f"{type(exc).__name__}: {exc}") if exc is not None else f.result()

        results = [outcome(f) for f in futures]
        ok = {s: r for s, (r, _) in zip(symbols, results) if r is not None}
        failed = {s: why for s, (r, why) in zip(symbols, results) if r is None}
        return ok, failed


# ---- background jobs ----------------------------------------------------------------------------------------------

def _python() -> str:
    """The interpreter for job subprocesses: python.exe, even when this server runs under pythonw.exe.

    A console-subsystem child with ``CREATE_NO_WINDOW`` has real (piped) standard streams and shows no window.
    """
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return str(exe)


def _job_env() -> dict[str, str]:
    """This process's environment plus UTF-8 for the child's pipes.

    A Windows code page cannot encode Romanian ă, ș, ț, and a job that prints them would crash; unbuffered output
    lets the log show progress as it happens.
    """
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}


def _scan_command(data_dir: Path) -> list[str]:
    """The deep scan as a command line: ``python -m trader.jobs deep --universe full --out <data folder>``."""
    return [_python(), "-m", "trader.jobs", "deep", "--universe", "full", "--out", str(data_dir)]


def _radar_command() -> list[str]:
    """The radar as a command line: ``python -m trader.jobs radar``."""
    return [_python(), "-m", "trader.jobs", "radar"]


def radar_delay(now: float) -> float:
    """Seconds from `now` (epoch seconds) to the next radar run: the next :01, :16, :31 or :46, strictly after `now`. An
    epoch second is a multiple of 900 exactly on :00, :15, :30 and :45, whatever the zone."""
    return ((now - RADAR_OFFSET) // RADAR_PERIOD + 1) * RADAR_PERIOD + RADAR_OFFSET - now


class _Job:
    """One background command at a time, run as a subprocess.

    A subprocess rather than a thread: its memory is freed when it ends, a crash cannot take the server down, every
    run uses the code on disk now, and nothing in it can trip over pythonw's missing standard streams. Its output goes
    to var/logs/<name>.log. ``argv`` is a list, or a function returning one (called at each start). M3's radar loop
    reuses this: ``while not stop.wait(900): job.start()``.
    """

    def __init__(self, name: str, argv, var_dir: Path, cwd: Path = ROOT):
        self.name = name
        self._argv = argv
        self._var_dir = Path(var_dir)
        self._cwd = Path(cwd)
        self._lock = threading.Lock()
        self._running = False
        self._proc: subprocess.Popen | None = None
        self._last: dict | None = None
        self._error: str | None = None

    def start(self) -> bool:
        """Start a run unless one is going; False means "already running" or "could not start" (see status)."""
        with self._lock:
            if self._running:
                return False
            self._running, self._error = True, None
        try:
            argv = [str(a) for a in (self._argv() if callable(self._argv) else self._argv)]
            log = self._open_log()
            try:
                proc = subprocess.Popen(argv, cwd=self._cwd, env=_job_env(), stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
            except BaseException:
                log.close()
                raise
        except Exception as exc:        # no such program, access denied, a bad working folder ...
            _log(self._var_dir, f"job {self.name} could not start\n{traceback.format_exc()}")
            with self._lock:
                self._running, self._error = False, f"Nu am putut porni „{self.name}”: {exc}"
            return False
        with self._lock:
            self._proc = proc
        threading.Thread(target=self._watch, args=(proc, log), name=f"job-{self.name}", daemon=True).start()
        return True

    def status(self) -> dict:
        with self._lock:
            return {"running": self._running, "last": self._last, "error": self._error}

    def stop(self) -> None:
        """End a run that is still going (the server is closing)."""
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _open_log(self):
        try:
            logs = self._var_dir / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            return open(logs / f"{self.name}.log", "w", encoding="utf-8", errors="backslashreplace")
        except OSError:
            return open(os.devnull, "w", encoding="utf-8")

    def _watch(self, proc: subprocess.Popen, log) -> None:
        """Copy the child's output into the log, wait for it, and record how it went."""
        last_out = [""]
        write_lock = threading.Lock()

        def pump(stream, is_stdout: bool) -> None:
            with stream:        # this thread is the only reader, so it closes the pipe too, when the child lets go of it
                for raw in iter(stream.readline, b""):
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    with contextlib.suppress(ValueError, OSError):      # the log may already be closed
                        with write_lock:
                            log.write(line + "\n")
                            log.flush()
                    if is_stdout and line.strip():
                        last_out[0] = line.strip()

        pumps = [threading.Thread(target=pump, args=(proc.stdout, True), daemon=True),
                 threading.Thread(target=pump, args=(proc.stderr, False), daemon=True)]
        for t in pumps:
            t.start()
        code = proc.wait()
        for t in pumps:
            t.join(timeout=5)       # a grandchild that inherited the pipes must not keep the job "running" forever
        with write_lock:
            log.close()
        try:
            summary = json.loads(last_out[0])
        except ValueError:
            summary = None
        last = fsutil.json_safe(summary) if isinstance(summary, dict) else {"exit": code}
        error = None if code == 0 else f"„{self.name}” a eșuat (cod {code}). Detalii în var\\logs\\{self.name}.log"
        with self._lock:
            self._last, self._error, self._proc, self._running = last, error, None, False


class _RadarLoop(threading.Thread):
    """Starts `job` shortly after the loop does and then at every radar slot (radar_delay), until it is stopped. A slot
    that finds the previous run still going is skipped (``_Job.start`` says no), so runs never overlap. A slot is skipped
    too while the `scan` job (the deep scan, started by the scan button) is running, and the skip is logged: the radar and
    the scan both write the store and both want the CPU and Yahoo's patience, and the next slot comes in 15 minutes."""

    def __init__(self, job: _Job, scan: _Job | None = None, clock: Callable[[], float] = time.time,
                 first_delay: float = RADAR_FIRST_DELAY):
        super().__init__(name="radar-loop", daemon=True)
        self.job, self._scan, self._clock, self._first_delay = job, scan, clock, first_delay
        self._halt = threading.Event()

    def run(self) -> None:
        delay = self._first_delay
        var_dir = getattr(self.job, "_var_dir", config.VAR)
        while not self._halt.wait(delay):
            try:
                if self._scan is not None and self._scan.status()["running"]:
                    _log(var_dir, "radar loop: this slot is skipped, a scan is running")
                else:
                    self.job.start()
            except Exception:                   # the loop must outlive one bad run
                _log(var_dir, f"radar loop: the start failed\n{traceback.format_exc()}")
            delay = radar_delay(self._clock())

    def stop(self) -> None:
        self._halt.set()


# ---- the server ---------------------------------------------------------------------------------------------------

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second socket bind a port that is already being served, which would defeat the
    # "already running" check in main() (verified on Python 3.14). POSIX wants it for quick restarts and stays safe.
    allow_reuse_address = os.name != "nt"
    # The default backlog of 5 refuses a burst of connections that arrives faster than the accept loop, and the service
    # worker precaches in bursts. Measured on Windows: 40 simultaneous clients, 7 of them got ECONNREFUSED.
    request_queue_size = 64

    def __init__(self, port: int, web_dir: Path, data_dir: Path, kb_dir: Path, var_dir: Path, version: str | None = None,
                 quote_fetch: Callable | None = None, quote_clock: Callable[[], float] | None = None):
        self.web_dir = Path(web_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.kb_dir = Path(kb_dir).resolve()
        self.var_dir = Path(var_dir).resolve()
        self.version = version or code_version()
        self.scan = _Job("scan", lambda: _scan_command(self.data_dir), self.var_dir)
        self.radar = _Job("radar", _radar_command, self.var_dir)       # started by the loop of --radar, see _serve
        self.quotes = _Quotes(fetch=quote_fetch, clock=quote_clock)
        self._state_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), _Handler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind() also does a reverse-DNS lookup (getfqdn) that can stall for seconds on some
        # networks (54 ms on the owner's laptop); nothing uses the name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def serve_forever(self, poll_interval: float = 0.02) -> None:
        # shutdown() (a launcher replacing this server) and Ctrl+C take effect within one poll; 50 wake-ups a second
        # cost nothing measurable, and the default of 0.5 s would make a restart feel sluggish.
        super().serve_forever(poll_interval)

    def server_close(self) -> None:
        super().server_close()
        self.scan.stop()        # a scan must not outlive the server that started it
        self.radar.stop()       # nor a radar run

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return    # the browser closed the connection mid-request: normal
        _log(self.var_dir, f"unhandled error for {client_address[0]}\n{traceback.format_exc()}")

    def _owner_store(self) -> LocalStore:
        """A store for each use, as the store module asks (one per request): it remembers the reads that failed."""
        return LocalStore(self.var_dir / "kv")

    def _stored_state(self, store: LocalStore) -> tuple[str, dict] | None:
        """(text, document) of the stored owner state; None when no state was ever stored (the default state then). One
        that is stored but cannot be read (the file, its JSON, the store) raises _Unreadable: it is no missing key. A
        ``var/state.json`` from before the radar, when this server kept the state there, moves into the store first, once."""
        try:
            text = store.get(OWNER_KEY)
            if text is None:
                text = self._migrate_state(store)
            return None if text is None else (text, _parse_object(text))
        except (StoreError, ValueError, RecursionError) as exc:
            raise _Unreadable(str(exc)) from exc

    def _migrate_state(self, store: LocalStore) -> str | None:
        """Move var/state.json into the store as ``state:owner``: its text, as it was written. The file stays as
        ``state.json.migrated``. One that cannot be read right now raises StoreError (nothing is shadowed by the default
        state meanwhile); one that is no JSON object is left where it is and not used, as the old server did."""
        legacy = self.var_dir / "state.json"
        try:
            text = fsutil.read_bytes(legacy).decode("utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StoreError(f"cannot read {legacy.name}: {exc}") from exc
        except UnicodeDecodeError:
            text = ""
        try:
            _parse_object(text)
        except (ValueError, RecursionError):
            _log(self.var_dir, f"{legacy.name} is not a readable JSON object; it was not moved into the store")
            return None
        store.put(OWNER_KEY, text)
        with contextlib.suppress(OSError):
            fsutil.replace_with_retry(legacy, legacy.with_name(legacy.name + ".migrated"))
        _log(self.var_dir, f"{legacy.name} moved into the store as {OWNER_KEY}")
        return text

    def migrate_state(self) -> None:
        """Move a var/state.json from before the store into it now, when the server starts, not at the first request: the
        radar reads ``state:owner`` and has to find the owner's positions and settings there on its very first run. Never
        raises; a state that cannot be read is reported by the requests that need it (503)."""
        try:
            with self._state_lock:
                self._stored_state(self._owner_store())
        except _Unreadable as exc:
            _log(self.var_dir, f"start: {OWNER_KEY} cannot be read ({exc})")
        except Exception:
            _log(self.var_dir, f"start: moving the old state failed\n{traceback.format_exc()}")

    def read_state(self) -> bytes:
        """The stored owner state, as written; the default state only when none was ever stored. _Unreadable when a state
        is stored but cannot be read."""
        with self._state_lock:
            found = self._stored_state(self._owner_store())
        return found[0].encode("utf-8") if found else _dumps(_default_state())

    def save_state(self, doc: dict, base: str | None) -> tuple[dict | None, str | None]:
        """Store ``doc`` as the owner state, unless the client edited an out-of-date copy.

        ``base`` is the ``updated_at`` the client last saw, or None if it did not say. Returns ``(None, new
        updated_at)`` when stored, or ``(the document stored now, None)`` on a conflict. The compare and the write
        happen under one lock, so two saves from the same base cannot both win. A stored state that cannot be read
        raises _Unreadable and nothing is written: a save must not replace what was never seen.
        """
        store = self._owner_store()
        with self._state_lock:
            found = self._stored_state(store)
            stored_at = found[1].get("updated_at") if found else None
            if base is not None and isinstance(stored_at, str) and stored_at and base != stored_at:
                return found[1], None
            stamp = _now_iso()
            store.put_json(OWNER_KEY, {**doc, "updated_at": stamp})
        return None, stamp

    def bundle(self) -> dict | None:
        """The live bundle the radar left in the store; None when there is none yet or it cannot be read (the app then
        shows that live data is not available yet)."""
        try:
            text = LocalStore(self.var_dir / "kv").get(BUNDLE_KEY)
            return None if text is None else _parse_object(text)
        except (StoreError, ValueError, RecursionError):
            return None


    def dayplan(self) -> dict:
        """What GET /api/dayplan answers, the shape of functions/api/dayplan.js: ``{"eu", "us", "recent"}``. eu and us are the
        plans of the dayplan job (a JSON object each, else None); recent is the last DAYPLAN_RECENT rows of the paper ledger
        (a list, oldest first) that were not "neactivat", newest first, [] without a ledger. A value that cannot be read, is
        no valid JSON or is of the wrong kind is logged (the key only) and left out: one bad key never hides the others."""
        store = LocalStore(self.var_dir / "kv")

        def read(key: str, kind: type, kind_name: str):
            try:
                text = store.get(key)
            except StoreError as exc:
                _log(self.var_dir, f"GET /api/dayplan: {key} cannot be read ({exc}); it is left out")
                return None
            if not text:
                return None
            try:
                value = json.loads(text, parse_constant=_reject_constant)
            except (ValueError, RecursionError):
                _log(self.var_dir, f"GET /api/dayplan: {key} is not valid JSON; it is left out")
                return None
            if not isinstance(value, kind):
                _log(self.var_dir, f"GET /api/dayplan: {key} is not {kind_name}; it is left out")
                return None
            return value

        eu, us = (read(key, dict, "a JSON object") for key in DAYPLAN_KEYS[:2])
        ledger = read(DAYPLAN_KEYS[2], list, "a list") or []
        recent: list = []
        for row in reversed(ledger):
            if len(recent) >= DAYPLAN_RECENT:
                break
            if isinstance(row, dict) and row.get("status") != DAYPLAN_NOT_ACTIVATED:
                recent.append(row)
        return {"eu": eu, "us": us, "recent": recent}


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    timeout = 60                     # a client that stalls mid-request must not hold its thread forever
    _started = False                 # response headers are out, so a late failure must not write a second reply
    _is_api = False                  # the request is for /api/*
    _body: bytes | None = b""        # the request body; None when it was over the size limit
    _raw_query = ""
    query: dict[str, list[str]] = {}     # the parsed query string, once per request

    def log_message(self, format, *args):
        """No access log: on the laptop this runs without a console."""

    def log_error(self, format, *args):
        if format.startswith("Request timed out"):
            return      # an idle connection the browser opened ahead of time, and then did not use
        _log(self.server.var_dir, f"{self.address_string()} {format % args}")

    def end_headers(self):
        self._started = True
        # The API is private and changes under the client's feet: never stored. Files may be kept but must be
        # revalidated, because they change while the owner works and the service worker's own fetches have to reach
        # this server instead of a heuristic cache.
        self.send_header("Cache-Control", "no-store" if self._is_api else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def do_GET(self):
        self._dispatch()

    do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_GET

    # ---- routing --------------------------------------------------------------------------------------------------

    def _dispatch(self) -> None:
        self._started = False
        self.query = {}
        target, _, rest = self.path.partition("?")
        path = unquote(target.split("#", 1)[0])
        self._is_api = path.startswith("/api/")
        try:
            self._body = self._take_body()
            if not self._from_this_machine():
                raise _Reject(403, "Acces interzis")
            self._raw_query = rest.split("#", 1)[0]
            try:
                self.query = parse_qs(self._raw_query, keep_blank_values=True, max_num_fields=64)
            except ValueError:
                raise _Reject(400, "Prea mulți parametri în adresă") from None
            if self._is_api:
                self._api(path)
            elif self.command in ("GET", "HEAD"):
                self._static(path)
            else:
                raise _Reject(405, "Metodă nepermisă", allow="GET, HEAD")
        except _Reject as reject:
            self._reply_json({"error": reject.message}, reject.status, reject.allow)
        except (ConnectionError, TimeoutError):
            self.close_connection = True    # the browser went away, or stalled for longer than the socket timeout
        except Exception:
            _log(self.server.var_dir, f"{self.command} {self.path} failed\n{traceback.format_exc()}")
            if self._started:
                self.close_connection = True
            else:
                self._reply_json({"error": "Eroare internă. Detalii în var/serve.log"}, 500)

    def _from_this_machine(self) -> bool:
        """Host and Origin must name this very server. Anything else is DNS rebinding or a cross-site request.

        This server has no login and holds the owner's positions, so it refuses a web page that points its own domain
        at 127.0.0.1 (the Host gives it away) and a page on another site or port that posts to it (the Origin does).
        A request without these headers (curl, a script, a same-origin GET) is fine.
        """
        port = self.server.server_port
        hosts = self.headers.get_all("Host") or []
        origins = self.headers.get_all("Origin") or []
        return (len(hosts) <= 1 and all(_host_ok(h, port) for h in hosts)
                and len(origins) <= 1 and all(_origin_ok(o, port) for o in origins))

    def _take_body(self) -> bytes | None:
        """Read the whole request body, or drain it when it is over the limit (then return None).

        Unread bytes make the OS reset the connection when it closes, and the browser then loses the reply.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise _Reject(400, "Antetul Content-Length este invalid") from None
        if length < 0:
            raise _Reject(400, "Antetul Content-Length este invalid")
        if length <= MAX_STATE_BYTES:
            return self.rfile.read(length)
        remaining = min(length, _DISCARD_LIMIT)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1 << 16))
            if not chunk:
                break
            remaining -= len(chunk)
        return None

    def _api(self, path: str) -> None:
        routes = {
            "/api/ping": {"GET": self._get_ping},
            "/api/state": {"GET": self._get_state, "PUT": self._put_state},
            "/api/live": {"GET": self._get_live},
            "/api/intra": {"GET": self._get_intra},
            "/api/dayplan": {"GET": self._get_dayplan},
            "/api/login": {"POST": self._ok},      # no login locally: the laptop is the owner
            "/api/logout": {"POST": self._ok},
            "/api/scan": {"GET": self._get_scan, "POST": self._post_scan},
            "/api/shutdown": {"POST": self._post_shutdown},
            "/api/quote": {"GET": self._get_quote},
            "/api/quotes": {"GET": self._get_quotes},
        }
        methods = routes.get(path)
        if methods is None:
            raise _Reject(404, "Nu există")
        handler = methods.get("GET" if self.command == "HEAD" else self.command)
        if handler is None:
            raise _Reject(405, "Metodă nepermisă", allow=", ".join(methods))
        handler()

    # ---- /api/* --------------------------------------------------------------------------------------------------

    def _get_ping(self) -> None:
        self._reply_json({"app": "trader", "version": self.server.version})

    def _post_shutdown(self) -> None:
        self._reply_json({"ok": True})
        # shutdown() blocks until serve_forever() has returned. A thread of its own lets this handler finish and
        # close its connection first, and keeps this working should the server ever stop being threaded.
        threading.Thread(target=self.server.shutdown).start()

    def _get_state(self) -> None:
        try:
            body = self.server.read_state()
        except _Unreadable as exc:
            _log(self.server.var_dir, f"GET /api/state: {OWNER_KEY} cannot be read ({exc})")
            raise _Reject(503, STATE_UNREADABLE) from None
        self._reply(200, body)

    def _put_state(self) -> None:
        if self._body is None:
            raise _Reject(400, f"Starea depășește {MAX_STATE_BYTES // 1024} KB")
        try:
            doc = json.loads(self._body.decode("utf-8"), parse_constant=_reject_constant)
            json.dumps(doc, allow_nan=False)    # 1e999 parses to infinity without going through parse_constant
        except (ValueError, RecursionError):    # ValueError covers bad UTF-8, malformed JSON, NaN and Infinity
            raise _Reject(400, "Corpul cererii nu este JSON valid (NaN și Infinity nu sunt permise)") from None
        problem = _state_problem(doc)
        if problem:
            raise _Reject(400, problem)
        base = self.headers.get("X-Base-Updated-At")
        try:
            conflict, stamp = self.server.save_state(doc, base.strip() if base is not None else None)
        except _Unreadable as exc:
            _log(self.server.var_dir, f"PUT /api/state: {OWNER_KEY} cannot be read ({exc}); nothing was written")
            raise _Reject(503, STATE_UNREADABLE) from None
        if conflict is not None:
            self._reply_json({"error": "conflict", "state": conflict}, 409)
        else:
            self._reply_json({"ok": True, "updated_at": stamp})

    def _get_live(self) -> None:
        """The radar's live bundle without `intra` (the 15m bars of the watchlist, which the app asks for one symbol at a
        time: GET /api/intra), or the empty bundle until the radar has run."""
        bundle = self.server.bundle()
        self._reply_json(_default_live() if bundle is None else {k: v for k, v in bundle.items() if k != "intra"})

    def _get_intra(self) -> None:
        """GET /api/intra?s=SYM: that symbol's 15m bars ({t, o, h, l, c, v}) from the live bundle; 404 when it has none."""
        symbol = self._param("s")
        if not symbol or len(symbol) > INTRA_MAX_SYMBOL:
            raise _Reject(400, "lipsește simbolul (s)")
        bundle = self.server.bundle()
        intra = bundle.get("intra") if bundle is not None else None
        bars = intra.get(symbol) if isinstance(intra, dict) else None
        if not isinstance(bars, dict):
            raise _Reject(404, "fără date")
        self._reply_json(bars)

    def _get_dayplan(self) -> None:
        """GET /api/dayplan: Planul zilei for Azi, {eu, us, recent} read from the local store (see _Server.dayplan)."""
        self._reply_json(self.server.dayplan())

    def _ok(self) -> None:
        self._reply_json({"ok": True})

    def _param(self, name: str) -> str:
        """The first value of a query parameter, or "" (the cloud's URLSearchParams.get works the same way)."""
        values = self.query.get(name)
        return values[0] if values else ""

    def _get_quote(self) -> None:
        """GET /api/quote?s=SYM&i=1m|5m|15m|1d|1wk: one symbol's recent bars (see normalize_chart)."""
        symbol, interval = self._param("s"), self._param("i")
        if not _QUOTE_SYMBOL.fullmatch(symbol):
            raise _Reject(400, QUOTE_MSG["symbol"])
        if interval not in QUOTE_INTERVALS:
            raise _Reject(400, QUOTE_MSG["interval"])
        try:
            data = self.server.quotes.chart(symbol, interval, QUOTE_INTERVALS[interval])
        except QuoteUnavailable as exc:
            _log(self.server.var_dir, f"quote {symbol} {interval}: {exc}")
            raise _Reject(503, QUOTE_MSG["down"]) from None
        self._reply_json(data)

    def _get_quotes(self) -> None:
        """GET /api/quotes?s=A,B,C (at most 20, duplicates asked once): {A: {last, t, ch_pct, delayed_min}, ...} in the
        order asked. A symbol that fails is left out; none answering is a 503."""
        symbols = list(dict.fromkeys(s.strip() for s in self._param("s").split(",") if s.strip()))
        if not symbols or not all(_QUOTE_SYMBOL.fullmatch(s) for s in symbols):
            raise _Reject(400, QUOTE_MSG["symbol"])
        if len(symbols) > QUOTE_MAX_SYMBOLS:
            raise _Reject(400, QUOTE_MSG["too_many"])
        ok, failed = self.server.quotes.summaries(symbols)
        for symbol, why in failed.items():
            _log(self.server.var_dir, f"quote {symbol} 1d: {why}")
        if not ok:
            raise _Reject(503, QUOTE_MSG["down"])
        self._reply_json(ok)

    def _get_scan(self) -> None:
        self._reply_json(self.server.scan.status())

    def _post_scan(self) -> None:
        self._reply_json({"started": self.server.scan.start()})

    # ---- static files and /data/* ---------------------------------------------------------------------------------

    def _static(self, path: str) -> None:
        parts = _path_parts(path)
        if parts is None:
            raise _Reject(404, "Nu există")
        if parts[:2] == ["data", "kb"]:
            # The knowledge files (current with the code even before a scan has run), then what only the deep job
            # writes: its exports in the data folder's kb/ (registry.json, stats.json).
            base, rest = self.server.kb_dir, parts[2:]
            own = _safe_join(base, rest)
            if rest and (own is None or not _is(own, Path.exists)):
                exported = _safe_join(self.server.data_dir / "kb", rest)
                if exported is not None and _is(exported, Path.is_file):
                    base = self.server.data_dir / "kb"
        elif parts[:1] == ["data"]:
            base, rest = self.server.data_dir, parts[1:]
        else:
            base, rest = self.server.web_dir, parts
        target = _safe_join(base, rest)
        if target is not None and _is(target, Path.is_dir):
            if parts and not path.endswith("/"):
                # '/dev' -> '/dev/', or the page's relative links would resolve against the parent folder. Built from
                # the cleaned segments so that '//dev' can never turn into a link to another host.
                location = "/" + "/".join(quote(p) for p in parts) + "/" + (f"?{self._raw_query}" if self._raw_query else "")
                self._start(301, "text/plain; charset=utf-8", 0, location=location)
                return
            target = _safe_join(base, [*rest, "index.html"])
        if target is None or not _is(target, Path.is_file):
            raise _Reject(404, "Nu există")
        ctype = _MIME.get(target.suffix.lower(), "application/octet-stream")
        try:
            if self.command == "HEAD":
                self._start(200, ctype, target.stat().st_size)
                return
            data = fsutil.read_bytes(target)    # in full, and closed at once: a job may be about to replace this file
        except OSError:
            raise _Reject(404, "Nu există") from None
        self._reply(200, data, ctype)

    # ---- replies --------------------------------------------------------------------------------------------------

    def _start(self, status: int, ctype: str, length: int, allow: str | None = None, location: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        if allow:
            self.send_header("Allow", allow)
        if location:
            self.send_header("Location", location)
        self.end_headers()

    def _reply(self, status: int, body: bytes, ctype: str = "application/json", allow: str | None = None) -> None:
        self._start(status, ctype, len(body), allow)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _reply_json(self, obj, status: int = 200, allow: str | None = None) -> None:
        self._reply(status, _dumps(obj), allow=allow)


def make_server(port: int = DEFAULT_PORT, web_dir: Path = ROOT / "web", data_dir: Path = config.WEB_DATA,
                kb_dir: Path = ROOT / "engine" / "trader" / "knowledge", var_dir: Path = config.VAR,
                *, version: str | None = None, quote_fetch: Callable | None = None,
                quote_clock: Callable[[], float] | None = None) -> ThreadingHTTPServer:
    """Build (but do not start) the local server, bound to 127.0.0.1 only. Port 0 picks a free port.

    ``version`` is what ``/api/ping`` reports; by default it is computed from the code on disk (``code_version``).
    ``quote_fetch(symbol, interval, range_)`` replaces the Yahoo call of /api/quote(s) and ``quote_clock`` the clock of
    their 60-second cache (tests).
    """
    return _Server(port, web_dir, data_dir, kb_dir, var_dir, version, quote_fetch, quote_clock)


# ---- opening the window -------------------------------------------------------------------------------------------

def find_edge(candidates: Iterable[Path] | None = None) -> Path | None:
    """The first existing msedge.exe among the candidates (default: the standard Program Files folders), or None."""
    if candidates is None:
        candidates = [Path(os.environ.get(name, default)) / _EDGE
                      for name, default in (("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                                            ("ProgramFiles", r"C:\Program Files"))]
    return next((p for p in candidates if p.is_file()), None)


def open_app(port: int) -> None:
    """Show the app in its own Edge window (no tabs, no address bar); fall back to the default browser."""
    url = f"http://127.0.0.1:{port}/"
    edge = find_edge()
    if edge is not None:
        try:
            # DEVNULL for all three: under pythonw there are no standard handles to inherit.
            subprocess.Popen([str(edge), f"--app={url}"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


# ---- starting, finding and stopping the server --------------------------------------------------------------------

class _NoPort(Exception):
    """None of the ports is usable."""


def _port_busy(port: int) -> bool:
    """True when something already holds 127.0.0.1:port (or the port may not be used at all).

    A bind attempt answers at once. Connecting would not: on Windows a connection to a closed port is refused only
    after about two seconds (measured here: 2.0 s per port), so the launcher never connects to a port it has not first
    seen to be in use.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if _Server.allow_reuse_address:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _call(port: int, method: str, path: str) -> dict | None:
    """The JSON object whatever listens on 127.0.0.1:port answers with, or None (not HTTP, not JSON, too slow)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=_PING_TIMEOUT)
    try:
        conn.request(method, path)
        with conn.getresponse() as resp:        # the reply owns the socket from here on, whether or not it is read to the end
            if resp.status != 200:
                return None
            data = json.loads(resp.read(64 * 1024))
        return data if isinstance(data, dict) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        conn.close()


def ping(port: int) -> dict | None:
    """``{"app": "trader", "version": ...}`` when a TRADER answers on the port, else None."""
    info = _call(port, "GET", "/api/ping")
    if info is not None and info.get("app") == "trader" and isinstance(info.get("version"), str):
        return info
    return None


def _shutdown(port: int) -> None:
    _call(port, "POST", "/api/shutdown")


def _wait_free(ports: Iterable[int], seconds: float) -> bool:
    """Wait until none of the ports is in use any more; False if they still are after ``seconds``."""
    deadline = time.monotonic() + seconds
    while any(_port_busy(p) for p in ports):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def _acquire(version: str, ports: Iterable[int]) -> tuple[_Server | None, int]:
    """Claim a port for this process, or find the TRADER that already serves this very code.

    Returns ``(server, port)`` with a bound server, or ``(None, port)`` when a TRADER with the same version is
    already answering on ``port``. A TRADER with older code is asked to shut down and its port is taken over; any other
    program on a port is left alone and the next port is tried. Raises _NoPort when no port is usable.
    """
    ports = tuple(ports)
    running, older = None, []
    for p in (p for p in ports if _port_busy(p)):
        info = ping(p)
        if info is None:
            continue                                  # some other program: not ours to touch
        if info["version"] == version:
            running = running if running is not None else p
        else:
            older.append(p)
    for p in older:
        _shutdown(p)
    if running is not None:
        return None, running
    _wait_free(older, _STOP_WAIT)
    for p in ports:
        try:
            server = make_server(p, version=version)
        except OSError as exc:
            _log(config.VAR, f"port {p} is not usable: {exc}")
            if exc.errno == errno.EADDRINUSE:
                info = ping(p)
                if info is not None and info["version"] == version:
                    return None, p                    # a twin that started a moment before us
            continue
        return server, server.server_address[1]
    raise _NoPort


def _stop(ports: Iterable[int]) -> int:
    """``--stop``: ask every TRADER on the ports to shut down."""
    found = [p for p in ports if _port_busy(p) and ping(p) is not None]
    if not found:
        print("TRADER nu ruleaza.")
        return 0
    for p in found:
        _shutdown(p)
    if _wait_free(found, _STOP_WAIT):
        print("TRADER a fost oprit.")
        return 0
    print("TRADER nu s-a oprit. Inchide-l din Task Manager (pythonw.exe) sau reporneste calculatorul.")
    return 1


def _windowless() -> bool:
    """True when nobody can see a console: started by pythonw.exe, i.e. by a double-click on the launcher."""
    return sys.stdout is None or sys.stderr is None or Path(sys.executable).name.lower() == "pythonw.exe"


def _message_box(text: str, title: str = "TRADER") -> None:
    """Show a Windows error dialog: a failed start under pythonw is otherwise invisible (no console, no window).

    Set TRADER_NO_DIALOG to skip it (tests, unattended runs).
    """
    if os.environ.get("TRADER_NO_DIALOG"):
        return
    try:
        import ctypes
        mb_ok, mb_iconerror, mb_setforeground, mb_topmost = 0x0, 0x10, 0x10000, 0x40000
        ctypes.windll.user32.MessageBoxW(None, text, title, mb_ok | mb_iconerror | mb_setforeground | mb_topmost)
    except Exception:       # not Windows, or no desktop session
        pass


def _fail(text: str, windowless: bool) -> None:
    """Report a failed start where the owner will see it: the log always, then a console or a dialog."""
    _log(config.VAR, text)
    if windowless:
        _message_box(text)
    else:
        print(text, file=sys.stderr)


def _attach_std_streams(var_dir: Path) -> None:
    """pythonw.exe (the no-console launcher) starts with sys.stdout and sys.stderr set to None.

    Any library that then writes to them (a progress bar, say) would crash, so point them at files: output is dropped
    and errors land in var/serve.log.
    """
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        try:
            var_dir.mkdir(parents=True, exist_ok=True)
            _rotate(var_dir / "serve.log")
            sys.stderr = open(var_dir / "serve.log", "a", encoding="utf-8", errors="backslashreplace", buffering=1)
        except OSError:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _serve(ports: tuple[int, ...], open_window: bool, windowless: bool, radar: bool = False) -> int:
    try:
        server, port = _acquire(code_version(), ports)
    except _NoPort:
        where = f"{ports[0]}-{ports[-1]}" if len(ports) > 1 else str(ports[0])
        _fail(f"TRADER nu a găsit niciun port liber ({where}). Închide programele care îl folosesc sau repornește "
              f"calculatorul. Detalii în var\\serve.log", windowless)
        return 1
    if server is None:                                # this very code is already running there: just show it
        if open_window:
            open_app(port)
        return 0
    with server:
        server.migrate_state()    # before the radar loop (and the window): the radar reads the owner's state from the store
        if open_window:
            open_app(port)    # the socket is already listening, so the window's first request waits in the queue
        print(f"TRADER ruleaza pe http://127.0.0.1:{port}/ (Ctrl+C pentru oprire)", flush=True)
        loop = _RadarLoop(server.radar, server.scan) if radar else None
        if loop is not None:
            loop.start()
        try:
            with contextlib.suppress(KeyboardInterrupt):
                server.serve_forever()
        finally:
            if loop is not None:
                loop.stop()
    return 0


def main(argv=None) -> int:
    windowless = _windowless()       # before the streams are replaced below
    _attach_std_streams(config.VAR)
    parser = argparse.ArgumentParser(prog="python -m trader.serve", description="TRADER: serverul local (doar 127.0.0.1).")
    parser.add_argument("--port", type=int, help=f"foloseste doar acest port (implicit: primul liber din {PORTS[0]}-{PORTS[-1]})")
    parser.add_argument("--open", action="store_true", dest="open_window", help="deschide aplicatia intr-o fereastra Edge")
    parser.add_argument("--radar", action="store_true", help="porneste radarul: il ruleaza la fiecare 15 minute")
    parser.add_argument("--stop", action="store_true", help="opreste TRADER daca ruleaza")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code:        # --help exits with 0; a bad option is a start that failed
            _fail("TRADER nu a putut porni: argumente nevalide. Detalii în var\\serve.log", windowless)
        raise
    ports = PORTS if args.port is None else (args.port,)
    try:
        return _stop(ports) if args.stop else _serve(ports, args.open_window, windowless, args.radar)
    except Exception:
        _log(config.VAR, "TRADER could not start\n" + traceback.format_exc())
        _fail("TRADER nu a putut porni serverul local. Detalii în var\\serve.log", windowless)
        return 1


if __name__ == "__main__":
    sys.exit(main())
