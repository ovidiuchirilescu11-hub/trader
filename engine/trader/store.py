"""Where the live layer keeps its few JSON documents: plain files on the laptop, Cloudflare KV in the cloud.

The keys are live:bundle, scan:plans, state:owner, paper:ledger, inst:grp:<n> and inst:index. Both backends answer to
the one ``Store`` interface and behave the same way:

* they accept the same keys: non-empty, at most 512 bytes of UTF-8, not "." or ".." (path steps, not names), and
  without a path separator, a control character or any of < > " | ? * (Windows forbids those in file names). Length
  is the one exception: LocalStore refuses a key too long for a file name, over 237 bytes once ':' is spelled '__'
  (see LocalStore). The live keys are all under 20 bytes;
* an operation that fails or is refused raises ``StoreError`` (``TypeError`` when a key or value is not a str);
* a key whose last read failed is not written: once ``get`` or ``get_json`` of a key has raised StoreError, ``put`` of
  that key raises StoreError too, until a read of it succeeds (finding it missing counts). A caller that carries on
  with a default therefore never writes it over a value it could not read. A store remembers this for as long as it
  exists, so a job makes a new one for each run;
* ``writes`` counts the successful puts, the figure the KV free tier allows 1,000 of a day.

``from_env()`` picks the backend. The Cloudflare API token never appears in an exception, a repr or a log record.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import quote

import requests

from . import config, fsutil

log = logging.getLogger(__name__)

KV_API = "https://api.cloudflare.com/client/v4"
ENV_VARS = ("CF_ACCOUNT_ID", "KV_NAMESPACE_ID", "CLOUDFLARE_API_TOKEN")     # all three set: the cloud (KVStore)
MAX_KEY_BYTES = 512                        # Cloudflare KV's key limit, applied to both backends
# A file name holds 255 bytes (ext4; 255 UTF-16 units on NTFS). Less ".json" and the ".XXXXXXXX.tmp" that the atomic
# write's temp file adds, that leaves 237 bytes for a key once ':' is spelled '__'
MAX_LOCAL_KEY_BYTES = 255 - len(".json") - len(".XXXXXXXX.tmp")
MAX_VALUE_BYTES = 25 * 1024 * 1024         # Cloudflare KV's value limit (25 MiB)
TIMEOUT_S = 20                             # per HTTP request
RETRY_DELAYS_S = (1, 2, 4)                 # the waits before the 2nd, 3rd and 4th attempt
# After a call that never reached the API, KVStore fails every call at once for UNREACHABLE_PAUSE_S: that covers the
# rest of a 12-minute radar job and is over before the next 15-minute run of a process that keeps running. Only a call
# that spent UNREACHABLE_MIN_COST_S or more on its attempts opens the pause (four connect timeouts and the waits take
# 87 s). Attempts that all fail fast (a DNS blip, a refused connection) cost little more than the 7 s of waits, so the
# next call tries again: the network may be back by then.
UNREACHABLE_PAUSE_S = 600
UNREACHABLE_MIN_COST_S = 30
# Worth another attempt, like a 429 or a 5xx: the connection failed, dropped or timed out (requests' or plain OS
# errors). A body that broke off after the status line (ChunkedEncodingError) is tried again too, as an answer (_call)
_TRANSIENT = (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)
_BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")     # RFC 6750 b64token: no space, quote, line break or non-ASCII
# What else Windows forbids in a file name (':' is spelled '__'; separators and control characters are refused)
_NOT_IN_WINDOWS_NAMES = frozenset('<>"|?*')
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")         # half of a UTF-16 pair: a str can hold one, UTF-8 cannot


class StoreError(Exception):
    """A store operation failed or was refused. ``status`` is the HTTP status when the KV API answered with one."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@runtime_checkable
class Store(Protocol):
    """A text key/value store; ``get_json``/``put_json`` read and write the values as JSON."""

    writes: int

    def get(self, key: str) -> str | None: ...
    def put(self, key: str, value: str) -> None: ...
    def get_json(self, key: str, default=None): ...
    def put_json(self, key: str, obj) -> None: ...


def _key_problem(key: str) -> str | None:
    try:
        size = len(key.encode("utf-8"))
    except UnicodeEncodeError:
        return "it is not valid Unicode text"
    if size == 0:
        return "it is empty"
    if size > MAX_KEY_BYTES:
        return f"it is {size} bytes long, more than {MAX_KEY_BYTES}"
    if key in (".", ".."):
        return "'.' and '..' are path steps, not names"
    if "/" in key or "\\" in key:
        return "it contains a path separator"
    if any(unicodedata.category(ch) == "Cc" for ch in key):
        return "it contains a control character"
    if not _NOT_IN_WINDOWS_NAMES.isdisjoint(key):
        return 'it contains one of < > " | ? *, which Windows forbids in file names'
    return None


def _check_key(key: str) -> str:
    """``key`` when both backends accept it, else StoreError. These rules alone keep a key inside its folder or URL."""
    if not isinstance(key, str):
        raise TypeError(f"a store key is a str, not {type(key).__name__}")
    problem = _key_problem(key)
    if problem:
        raise StoreError(f"invalid store key {key!r}: {problem}")
    return key


def _check_value(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"a store value is a str, not {type(value).__name__}")
    return value


def _decode(data: bytes, key: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StoreError(f"the value of {key!r} is not UTF-8 text ({exc.reason} at byte {exc.start})") from exc


class _TextStore:
    """What both backends share: JSON on top of the ``get`` and ``put`` that each of them defines, and the keys whose
    last read failed, which ``put`` refuses to write (see the module docstring)."""

    def __init__(self):
        self.writes = 0
        self._failed_reads: set[str] = set()

    def get_json(self, key: str, default=None):
        """The parsed JSON value of ``key``, or ``default`` when the key is missing.

        A value that does not parse is a StoreError: invalid JSON (an empty value too), and valid JSON past the
        parser's limits, nested too deep (RecursionError) or holding an integer of over 4,300 digits (ValueError).
        Like any read that fails, it leaves the key unwritable until a read of it succeeds.
        """
        text = self.get(key)
        if text is None:
            return default
        with self._reading(key):
            try:
                return json.loads(text)
            except (ValueError, RecursionError) as exc:      # json.JSONDecodeError is a ValueError
                raise StoreError(f"the value of {key!r} cannot be read as JSON: {exc}") from exc

    def put_json(self, key: str, obj) -> None:
        """Store ``obj`` as compact, strict JSON (``fsutil.dumps_json``: NaN and infinity become null).

        A lone surrogate, which ``json.loads`` makes of any JSON whose producer split an emoji's surrogate pair, has no
        UTF-8 bytes: it is written as its ``\\uXXXX`` escape, which reads back as the same string in Python and in a
        browser. Outside strings JSON is ASCII, so only string text is touched; every other character stays itself.
        """
        # One caveat: a high and a low surrogate side by side read back as the one character that pair encodes
        self.put(key, _LONE_SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", fsutil.dumps_json(obj)))

    @contextlib.contextmanager
    def _reading(self, key: str):
        """Wraps a read of the valid ``key``: remembers whether it failed, so that ``_check_writable`` can refuse."""
        try:
            yield
        except BaseException:
            self._failed_reads.add(key)
            raise
        self._failed_reads.discard(key)

    def _check_writable(self, key: str) -> None:
        if key in self._failed_reads:
            raise StoreError(f"not writing {key!r}: its last read failed, so this value could replace data that was "
                             "never read (a default in its place); it can be written again once a read of it succeeds")


class LocalStore(_TextStore):
    """One file per key, ``<root>/<key with ':' spelled '__'>.json``, written atomically and read through fsutil.

    ``root`` defaults to ``config.VAR / "kv"``, looked up when the store is made. Two keys that KV keeps apart can share
    a file here: "a:b" and "a__b" anywhere, and keys that differ only in letter case on Windows. The live keys are
    lower case and use ':' alone, so theirs never do.

    The file system adds its own limits. A key over MAX_LOCAL_KEY_BYTES (237) once ':' is spelled '__' is refused
    before any IO: its file name would not fit. Windows also caps a whole path at 260 characters unless long paths are
    enabled; past that a put fails and a get finds nothing, so keys must stay short under a deep root.
    """

    def __init__(self, root: Path | None = None):
        super().__init__()
        self.root = Path(root) if root is not None else config.VAR / "kv"

    def _path(self, key: str) -> Path:
        stem = _check_key(key).replace(":", "__")
        size = len(stem.encode("utf-8"))
        if size > MAX_LOCAL_KEY_BYTES:
            raise StoreError(f"invalid store key {key!r} for local files: too long for a file name ({size} bytes once "
                             f"':' is spelled '__', at most {MAX_LOCAL_KEY_BYTES})")
        return self.root / (stem + ".json")

    def get(self, key: str) -> str | None:
        path = self._path(key)
        with self._reading(key):
            try:
                data = fsutil.read_bytes(path)
            except FileNotFoundError:
                return None
            except OSError as exc:
                raise StoreError(f"cannot read {key!r} from {path}: {exc}") from exc
            return _decode(data, key)

    def put(self, key: str, value: str) -> None:
        path = self._path(key)
        self._check_writable(key)
        try:
            fsutil.write_text_atomic(path, _check_value(value))
        except (OSError, UnicodeError) as exc:
            raise StoreError(f"cannot write {key!r} to {path}: {exc}") from exc
        self.writes += 1


class KVStore(_TextStore):
    """Cloudflare Workers KV through its REST API: the GitHub Actions jobs write it, the Pages Functions read it.

    ``session`` is anything requests-like (``.get``/``.put`` returning objects with ``status_code``, ``text`` and
    ``content``); ``sleep`` waits out the backoff and ``clock`` (in seconds) times the pause below. A GET of a missing
    key is None. A 429, a 5xx, a failed or dropped connection and a timeout are tried again after 1, 2 and 4 s; any
    other failure is a StoreError at once. A redirect is one of those, never followed: requests would send a PUT again
    without its body after a 301, and as a GET after a 302 or 303.

    When no attempt of a call got an answer (each one failed to connect or timed out) and the call spent at least
    UNREACHABLE_MIN_COST_S on them, the API counts as unreachable: for UNREACHABLE_PAUSE_S after that, every call is a
    StoreError at once, with no request and no wait, so an outage costs a radar job one call's 87 s instead of its 12
    minutes. Attempts that all failed fast (a DNS blip, a refused connection) open no pause: the next call tries again.
    Nor does a body that broke off mid-download, however slowly: its status line and headers were the API's answer.

    The token stays out of every message (redacted, should a server echo it) and out of the repr. Errors are raised
    after the ``except`` block, so they never chain the requests exception, whose request carries the Authorization
    header.
    """

    def __init__(self, account_id: str, namespace_id: str, token: str, session=None, sleep=time.sleep,
                 clock=time.monotonic):
        account_id, namespace_id, token = account_id.strip(), namespace_id.strip(), token.strip()
        if not (account_id and namespace_id):
            raise ValueError("KVStore needs a Cloudflare account id and a KV namespace id")
        if not _BEARER_TOKEN.fullmatch(token):
            # Such a token would make requests raise an error that prints the whole "Bearer ..." header value
            raise ValueError("the Cloudflare API token is empty or has a character a bearer token cannot have "
                             "(a space, quote, line break or non-ASCII letter); check the secret")
        self.account_id, self.namespace_id = account_id, namespace_id
        self._token = token
        self._auth = {"Authorization": f"Bearer {token}"}
        self._values_url = (f"{KV_API}/accounts/{quote(account_id, safe='')}"
                            f"/storage/kv/namespaces/{quote(namespace_id, safe='')}/values/")
        self._session = session if session is not None else requests.Session()
        self._sleep, self._clock = sleep, clock
        self._unreachable_until = float("-inf")     # the clock reading before which calls fail at once
        super().__init__()

    def __repr__(self) -> str:
        return f"KVStore(account_id={self.account_id!r}, namespace_id={self.namespace_id!r}, writes={self.writes})"

    def get(self, key: str) -> str | None:
        url = self._url(key)
        with self._reading(key):
            response = self._call("GET", key, url)
            # .content, not .text: the API answers application/octet-stream, whose charset requests would have to guess
            return None if response is None else _decode(response.content, key)

    def put(self, key: str, value: str) -> None:
        url = self._url(key)
        self._check_writable(key)
        try:
            body = _check_value(value).encode("utf-8")
        except UnicodeError as exc:
            raise StoreError(f"cannot write {key!r}: {exc}") from exc
        if len(body) > MAX_VALUE_BYTES:
            raise StoreError(f"the value for {key!r} is {len(body):,} bytes; Cloudflare KV takes at most 25 MiB")
        self._call("PUT", key, url, body)
        self.writes += 1

    def _url(self, key: str) -> str:
        return self._values_url + quote(_check_key(key), safe="")

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "***")

    def _call(self, method: str, key: str, url: str, body: bytes | None = None):
        """The response of a successful call, or None for a GET of a missing key; StoreError once retrying is over."""
        started = self._clock()
        if started < self._unreachable_until:
            raise StoreError(f"KV {method} {key!r} not tried: Cloudflare KV could not be reached on an earlier call, "
                             f"so calls fail at once for {UNREACHABLE_PAUSE_S // 60} minutes after it", None)
        answered = False
        for attempt, delay in enumerate((*RETRY_DELAYS_S, None), start=1):
            status, retry = None, False
            try:
                # allow_redirects=False: a 3xx is a failure like any other status (see the class docstring)
                if method == "GET":
                    response = self._session.get(url, headers=self._auth, timeout=TIMEOUT_S, allow_redirects=False)
                else:
                    response = self._session.put(url, data=body, timeout=TIMEOUT_S, allow_redirects=False,
                                                 headers={**self._auth, "Content-Type": "text/plain; charset=utf-8"})
            except requests.exceptions.ChunkedEncodingError as exc:
                # The status line and headers came, so the API answered; only its body broke off. Worth another
                # attempt, but no sign of an API that cannot be reached
                answered, reason, retry = True, f"{type(exc).__name__}: {exc}", True
            except _TRANSIENT as exc:
                reason, retry = f"{type(exc).__name__}: {exc}", True
            except requests.RequestException as exc:
                reason = f"{type(exc).__name__}: {exc}"
            else:
                answered, status = True, response.status_code
                if 200 <= status < 300:
                    return response
                if status == 404 and method == "GET":
                    return None
                # Redact all of the text before cutting it: a token cut in two would no longer match, and leak its
                # start. Only the first 1,000 characters are then split into words, never all of a large error page
                snippet = " ".join(self._redact(response.text)[:1000].split())[:200]
                reason = f"HTTP {status}: {snippet}" if snippet else f"HTTP {status}"
                retry = status == 429 or 500 <= status <= 599
            if not retry or delay is None:
                now = self._clock()
                if retry and not answered and now - started >= UNREACHABLE_MIN_COST_S:
                    # Out of attempts, each one failed to connect or timed out, and they took long: unreachable
                    self._unreachable_until = now + UNREACHABLE_PAUSE_S
                tries = f" after {attempt} attempts" if attempt > 1 else ""
                raise StoreError(self._redact(f"KV {method} {key!r} failed{tries}: {reason}"), status)
            log.warning("%s", self._redact(f"KV {method} {key!r}: {reason}; trying again in {delay} s"))
            self._sleep(delay)


def from_env() -> Store:
    """KVStore when CF_ACCOUNT_ID, KV_NAMESPACE_ID and CLOUDFLARE_API_TOKEN are all set, else ``LocalStore()``.

    A blank value counts as unset. When only some are set, a warning names the missing variables (never a value)
    before the store falls back to local files. On GitHub Actions (GITHUB_ACTIONS=true) nothing falls back, since the
    runner's disk goes with the job: the job would stay green while KV went stale and the radar lost its alert dedupe.
    There a missing or blank variable is a StoreError naming it. A token that cannot be a bearer token raises
    ValueError (see KVStore).
    """
    values = {name: os.environ.get(name, "").strip() for name in ENV_VARS}
    missing = [name for name, value in values.items() if not value]
    if not missing:
        return KVStore(values["CF_ACCOUNT_ID"], values["KV_NAMESPACE_ID"], values["CLOUDFLARE_API_TOKEN"])
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true":
        raise StoreError(f"Cloudflare KV is not configured ({', '.join(missing)} missing or blank); a GitHub Actions "
                         "job cannot keep its data in local files, which go with the runner")
    if len(missing) < len(ENV_VARS):
        log.warning("Cloudflare KV is not fully configured (%s missing or blank); using local files instead",
                    ", ".join(missing))
    return LocalStore()
