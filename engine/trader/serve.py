"""Local server for laptop mode.

Serves ``web/`` plus the same ``/api/*`` routes the Cloudflare Pages Functions expose, backed by files under ``var/``
and ``web/data``. There is no login: the server only ever listens on 127.0.0.1.

    python -m trader.serve [--port N] [--open] [--stop]

Without --port it takes the first usable port of 7862-7869 (another local Gradio app holds 7860 and other Gradio apps
7861 and up). A second launch finds the TRADER that is already running by asking it ``GET /api/ping``: the same code
means "just show its window", older code means "stop that one and take its place", and anything else is another
program, which is left alone.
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
import webbrowser
from collections.abc import Iterable
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

from trader import config, fsutil
from trader.config import ROOT

PORTS = tuple(range(7862, 7870))
DEFAULT_PORT = PORTS[0]
MAX_STATE_BYTES = 100 * 1024
MAX_STARS = 500
_DISCARD_LIMIT = 8 * 1024 * 1024     # most of an oversize request body we read off the socket before answering it
_PING_TIMEOUT = 1.0                  # seconds to wait for whatever answers on a port that is in use
_STOP_WAIT = 5.0                     # seconds an older TRADER gets to release its port
_LOG_LIMIT = 1_000_000               # serve.log is kept under about this many bytes (plus one serve.log.1)
_STATE_KEYS = frozenset({"v", "settings", "positions", "stars", "updated_at"})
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
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _position_problem(p) -> str | None:
    """One entry of ``positions``: id, symbol and date are text, entry and qty are finite numbers, stop is a finite
    number or null (and must be there), t1 is optional and, if given, a finite number or null. Other keys are kept."""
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


def _read_object(path: Path) -> tuple[bytes, dict] | None:
    """(bytes, parsed) of a file that holds one JSON object, or None.

    None covers a missing or unreadable file, one that is not an object, one with NaN or Infinity in it, and one a job
    is in the middle of writing. The file is read in full and closed at once, so a job's ``os.replace`` never waits
    for us.
    """
    try:
        raw = fsutil.read_bytes(path)
        doc = json.loads(raw, parse_constant=_reject_constant)
    except (OSError, ValueError, RecursionError):
        return None
    return (raw, doc) if isinstance(doc, dict) else None


class _Reject(Exception):
    """Becomes a JSON error reply: ``{"error": message}`` with this status."""

    def __init__(self, status: int, message: str, allow: str | None = None):
        super().__init__(message)
        self.status, self.message, self.allow = status, message, allow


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


# ---- the server ---------------------------------------------------------------------------------------------------

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second socket bind a port that is already being served, which would defeat the
    # "already running" check in main() (verified on Python 3.14). POSIX wants it for quick restarts and stays safe.
    allow_reuse_address = os.name != "nt"
    # The default backlog of 5 refuses a burst of connections that arrives faster than the accept loop, and the service
    # worker precaches in bursts. Measured on Windows: 40 simultaneous clients, 7 of them got ECONNREFUSED.
    request_queue_size = 64

    def __init__(self, port: int, web_dir: Path, data_dir: Path, kb_dir: Path, var_dir: Path, version: str | None = None):
        self.web_dir = Path(web_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.kb_dir = Path(kb_dir).resolve()
        self.var_dir = Path(var_dir).resolve()
        self.version = version or code_version()
        self.scan = _Job("scan", lambda: _scan_command(self.data_dir), self.var_dir)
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

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return    # the browser closed the connection mid-request: normal
        _log(self.var_dir, f"unhandled error for {client_address[0]}\n{traceback.format_exc()}")

    def read_state(self) -> bytes:
        path = self.var_dir / "state.json"
        with self._state_lock:
            found = _read_object(path)
        if found is None:
            if path.exists():
                _log(self.var_dir, f"{path.name} is not a readable JSON object; serving the default state")
            return _dumps(_default_state())
        return found[0]

    def save_state(self, doc: dict, base: str | None) -> tuple[dict | None, str | None]:
        """Store ``doc`` as the owner state, unless the client edited an out-of-date copy.

        ``base`` is the ``updated_at`` the client last saw, or None if it did not say. Returns ``(None, new
        updated_at)`` when stored, or ``(the document stored now, None)`` on a conflict. The compare and the write
        happen under one lock, so two saves from the same base cannot both win.
        """
        path = self.var_dir / "state.json"
        with self._state_lock:
            found = _read_object(path)
            stored_at = found[1].get("updated_at") if found else None
            if base is not None and isinstance(stored_at, str) and stored_at and base != stored_at:
                return found[1], None
            stamp = _now_iso()
            fsutil.write_json_atomic(path, {**doc, "updated_at": stamp})
        return None, stamp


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
            "/api/login": {"POST": self._ok},      # no login locally: the laptop is the owner
            "/api/logout": {"POST": self._ok},
            "/api/scan": {"GET": self._get_scan, "POST": self._post_scan},
            "/api/shutdown": {"POST": self._post_shutdown},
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
        self._reply(200, self.server.read_state())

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
        conflict, stamp = self.server.save_state(doc, base.strip() if base is not None else None)
        if conflict is not None:
            self._reply_json({"error": "conflict", "state": conflict}, 409)
        else:
            self._reply_json({"ok": True, "updated_at": stamp})

    def _get_live(self) -> None:
        found = _read_object(self.server.var_dir / "live.json")
        self._reply(200, found[0] if found else _dumps(_default_live()))

    def _ok(self) -> None:
        self._reply_json({"ok": True})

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
            base, rest = self.server.kb_dir, parts[2:]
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
                *, version: str | None = None) -> ThreadingHTTPServer:
    """Build (but do not start) the local server, bound to 127.0.0.1 only. Port 0 picks a free port.

    ``version`` is what ``/api/ping`` reports; by default it is computed from the code on disk (``code_version``).
    """
    return _Server(port, web_dir, data_dir, kb_dir, var_dir, version)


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


def _serve(ports: tuple[int, ...], open_window: bool, windowless: bool) -> int:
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
        if open_window:
            open_app(port)    # the socket is already listening, so the window's first request waits in the queue
        print(f"TRADER ruleaza pe http://127.0.0.1:{port}/ (Ctrl+C pentru oprire)", flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0


def main(argv=None) -> int:
    windowless = _windowless()       # before the streams are replaced below
    _attach_std_streams(config.VAR)
    parser = argparse.ArgumentParser(prog="python -m trader.serve", description="TRADER: serverul local (doar 127.0.0.1).")
    parser.add_argument("--port", type=int, help=f"foloseste doar acest port (implicit: primul liber din {PORTS[0]}-{PORTS[-1]})")
    parser.add_argument("--open", action="store_true", dest="open_window", help="deschide aplicatia intr-o fereastra Edge")
    parser.add_argument("--stop", action="store_true", help="opreste TRADER daca ruleaza")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code:        # --help exits with 0; a bad option is a start that failed
            _fail("TRADER nu a putut porni: argumente nevalide. Detalii în var\\serve.log", windowless)
        raise
    ports = PORTS if args.port is None else (args.port,)
    try:
        return _stop(ports) if args.stop else _serve(ports, args.open_window, windowless)
    except Exception:
        _log(config.VAR, "TRADER could not start\n" + traceback.format_exc())
        _fail("TRADER nu a putut porni serverul local. Detalii în var\\serve.log", windowless)
        return 1


if __name__ == "__main__":
    sys.exit(main())
