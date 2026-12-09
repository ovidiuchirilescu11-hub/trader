"""File helpers shared by the local server, the engine's output writer and the live-data store.

Windows lets antivirus, the search indexer and OneDrive hold a file open for a moment, and a rename onto (or a read of)
a file that is open elsewhere then fails with PermissionError. Everything here that replaces or reads a file goes
through the retry below, and files are always read in full and closed at once so that a job's ``os.replace`` is
never blocked by a reader.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

_sleep = time.sleep    # one indirection, so that tests can run the backoff without waiting


def backoff_delays(timeout: float = 2.0) -> Iterator[float]:
    """Waits between attempts: 10 ms, doubling, none longer than 0.4 s, adding up to ``timeout`` seconds."""
    spent, delay = 0.0, 0.01
    while spent < timeout:
        step = min(delay, timeout - spent)
        yield step
        spent += step
        delay = min(delay * 2, 0.4)


def replace_with_retry(src, dst, timeout: float = 2.0) -> None:
    """``os.replace(src, dst)``, retrying PermissionError with exponential backoff for up to ``timeout`` seconds.

    Any other error (a missing source, a full disk) is not a matter of waiting and is raised at once.
    """
    for delay in (*backoff_delays(timeout), None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if delay is None:
                raise
            _sleep(delay)


def remove_with_retry(path, timeout: float = 2.0) -> None:
    """Delete ``path`` if it exists, retrying PermissionError (a reader holding it for a moment) for up to ``timeout``
    seconds. A missing file is fine; any other error is raised at once."""
    for delay in (*backoff_delays(timeout), None):
        try:
            Path(path).unlink(missing_ok=True)
            return
        except PermissionError:
            if delay is None:
                raise
            _sleep(delay)


def read_bytes(path, timeout: float = 0.5) -> bytes:
    """``Path.read_bytes()`` that waits out a moment of PermissionError (a job replacing the file right now)."""
    for delay in (*backoff_delays(timeout), None):
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if delay is None:
                raise
            _sleep(delay)


def write_bytes_atomic(path, data: bytes) -> None:
    """Write ``data`` to a temp file in the same folder, then rename it over ``path``.

    Readers see the old file or the new one, never half of it, and a crash leaves the old file in place. The folder is
    created if needed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        replace_with_retry(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_text_atomic(path, text: str) -> None:
    """``write_bytes_atomic`` for UTF-8 text; newlines are written as given (no CRLF translation on Windows)."""
    write_bytes_atomic(path, text.encode("utf-8"))


def json_safe(obj):
    """A copy of ``obj`` with every NaN and infinity replaced by None.

    JSON has no such numbers, and a browser's ``JSON.parse`` rejects the ``NaN`` that Python would write. Dicts, lists
    and tuples are followed recursively; the input itself is left alone.
    """
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {key: json_safe(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(value) for value in obj]
    return obj


def _json_default(obj):
    """``json.dumps`` fallback: numpy scalars and arrays (the engine works in numpy) become plain Python values.

    Anything else is a bug in the caller and raises TypeError, as ``json`` does by default.
    """
    if type(obj).__module__ == "numpy" and hasattr(obj, "tolist"):
        return json_safe(obj.tolist())
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def dumps_json(obj) -> str:
    """Compact, strict JSON text: NaN/infinity become null, non-ASCII stays readable."""
    return json.dumps(json_safe(obj), ensure_ascii=False, separators=(",", ":"), allow_nan=False, default=_json_default)


def write_json_atomic(path, obj) -> None:
    """``write_text_atomic`` of ``dumps_json(obj)``. Nothing is written when ``obj`` cannot be serialised."""
    write_text_atomic(path, dumps_json(obj))
