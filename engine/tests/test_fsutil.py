import json
import os
import pathlib
import threading
import time

import pytest

from trader import fsutil


def test_backoff_starts_at_10_ms_doubles_and_adds_up_to_the_timeout():
    delays = list(fsutil.backoff_delays(2.0))
    assert delays[:6] == [0.01, 0.02, 0.04, 0.08, 0.16, 0.32]
    assert max(delays) == 0.4                                  # one wait never grows past 0.4 s
    assert sum(delays) == pytest.approx(2.0)
    assert list(fsutil.backoff_delays(0.015)) == [0.01, pytest.approx(0.005)]
    assert list(fsutil.backoff_delays(0)) == []


def test_replace_with_retry_rides_out_permission_errors(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a.json"
    src.write_text("new", "utf-8")
    dst.write_text("old", "utf-8")
    real, failures, slept = os.replace, [PermissionError("held by the indexer")] * 3, []

    def flaky(s, d):
        if failures:
            raise failures.pop()
        return real(s, d)

    monkeypatch.setattr(fsutil.os, "replace", flaky)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    fsutil.replace_with_retry(src, dst)
    assert dst.read_text("utf-8") == "new" and not src.exists()
    assert slept == [0.01, 0.02, 0.04]                         # exponential, starting at 10 ms


def test_replace_with_retry_gives_up_after_the_timeout(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a.json"
    src.write_text("new", "utf-8")
    calls, slept = [], []

    def always_locked(s, d):
        calls.append((s, d))
        raise PermissionError("locked")

    monkeypatch.setattr(fsutil.os, "replace", always_locked)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    with pytest.raises(PermissionError):
        fsutil.replace_with_retry(src, dst, timeout=0.1)
    assert sum(slept) == pytest.approx(0.1)                    # waited the whole budget, no more
    assert len(calls) == len(slept) + 1                        # one final attempt after the last wait


def test_replace_with_retry_does_not_retry_other_errors(tmp_path, monkeypatch):
    slept = []

    def missing(s, d):
        raise FileNotFoundError(s)

    monkeypatch.setattr(fsutil.os, "replace", missing)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    with pytest.raises(FileNotFoundError):
        fsutil.replace_with_retry(tmp_path / "nope", tmp_path / "x")
    assert slept == []


def test_remove_with_retry_rides_out_permission_errors_and_accepts_a_missing_file(tmp_path, monkeypatch):
    target = tmp_path / "a.json"
    target.write_text("old", "utf-8")
    real, failures, slept = pathlib.Path.unlink, [PermissionError("held by a reader")] * 2, []

    def flaky(self, missing_ok=False):
        if failures:
            raise failures.pop()
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(pathlib.Path, "unlink", flaky)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    fsutil.remove_with_retry(target)
    assert not target.exists() and slept == [0.01, 0.02]
    fsutil.remove_with_retry(target)                           # already gone: nothing to do, no error
    assert slept == [0.01, 0.02]


def test_remove_with_retry_gives_up_after_the_timeout(tmp_path, monkeypatch):
    slept = []

    def locked(self, missing_ok=False):
        raise PermissionError("locked")

    monkeypatch.setattr(pathlib.Path, "unlink", locked)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    with pytest.raises(PermissionError):
        fsutil.remove_with_retry(tmp_path / "a.json", timeout=0.1)
    assert sum(slept) == pytest.approx(0.1)


def test_write_bytes_atomic_creates_folders_replaces_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "deep" / "er" / "f.bin"
    fsutil.write_bytes_atomic(target, b"one")
    fsutil.write_bytes_atomic(target, b"two\r\n\x00")
    assert target.read_bytes() == b"two\r\n\x00"
    assert [p.name for p in target.parent.iterdir()] == ["f.bin"]


def test_write_goes_through_a_complete_temp_file_in_the_same_folder(tmp_path, monkeypatch):
    target = tmp_path / "x.json"
    renames, real = [], os.replace

    def spy(src, dst):
        renames.append((pathlib.Path(src), pathlib.Path(dst), pathlib.Path(src).read_bytes()))
        return real(src, dst)

    monkeypatch.setattr(fsutil.os, "replace", spy)
    fsutil.write_bytes_atomic(target, b"payload")
    [(src, dst, content)] = renames
    assert dst == target and src != dst and src.parent == dst.parent       # same folder: the rename is atomic
    assert content == b"payload"                                           # complete before it went live


def test_a_failed_replace_keeps_the_old_file_and_removes_the_temp_file(tmp_path, monkeypatch):
    target = tmp_path / "x.json"
    target.write_text("old", "utf-8")

    def locked(s, d):
        raise PermissionError("locked")

    monkeypatch.setattr(fsutil.os, "replace", locked)
    monkeypatch.setattr(fsutil, "_sleep", lambda s: None)
    with pytest.raises(PermissionError):
        fsutil.write_text_atomic(target, "new")
    assert target.read_text("utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_write_text_atomic_is_utf8_and_keeps_newlines_as_they_are(tmp_path):
    target = tmp_path / "t.txt"
    fsutil.write_text_atomic(target, "Piața e nervoasă\nrând 2\n")
    assert target.read_bytes() == "Piața e nervoasă\nrând 2\n".encode("utf-8")     # LF stays LF on Windows too


def test_json_safe_turns_nan_and_infinity_into_none_recursively():
    original = {"a": float("nan"), "b": [1.5, float("inf"), (float("-inf"), {"c": float("nan")})], "d": "x", "e": None, "f": True}
    assert fsutil.json_safe(original) == {"a": None, "b": [1.5, None, [None, {"c": None}]], "d": "x", "e": None, "f": True}
    assert original["a"] != original["a"]                      # the input itself is untouched (still NaN)


def test_write_json_atomic_is_compact_keeps_unicode_and_never_writes_nan(tmp_path):
    target = tmp_path / "x.json"
    fsutil.write_json_atomic(target, {"mood": "PRUDENȚĂ", "v": [1, float("nan"), {"k": float("inf")}], "n": None})
    text = target.read_text("utf-8")
    assert text == '{"mood":"PRUDENȚĂ","v":[1,null,{"k":null}],"n":null}'
    json.loads(text, parse_constant=lambda name: pytest.fail(f"{name} in the output"))      # strict, like JSON.parse


def test_write_json_atomic_understands_numpy_scalars(tmp_path):
    np = pytest.importorskip("numpy")
    target = tmp_path / "x.json"
    fsutil.write_json_atomic(target, {"a": np.float32("nan"), "b": np.int64(5), "c": np.float64(1.5), "d": np.bool_(True)})
    assert json.loads(target.read_text("utf-8")) == {"a": None, "b": 5, "c": 1.5, "d": True}


def test_write_json_atomic_refuses_what_it_cannot_serialise_and_leaves_the_file_alone(tmp_path):
    target = tmp_path / "x.json"
    target.write_text('{"keep": 1}', "utf-8")
    with pytest.raises(TypeError):
        fsutil.write_json_atomic(target, {"a": object()})
    assert target.read_text("utf-8") == '{"keep": 1}'
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_read_bytes_retries_a_file_that_is_briefly_locked(tmp_path, monkeypatch):
    target = tmp_path / "x.bin"
    target.write_bytes(b"data")
    real, failures, slept = pathlib.Path.read_bytes, [PermissionError("locked")] * 2, []

    def flaky(self):
        if failures:
            raise failures.pop()
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", flaky)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    assert fsutil.read_bytes(target) == b"data"
    assert slept == [0.01, 0.02]
    with pytest.raises(FileNotFoundError):                     # a missing file is an answer, not a reason to wait
        fsutil.read_bytes(tmp_path / "missing")
    assert slept == [0.01, 0.02]


def test_a_polling_reader_never_sees_a_partial_file_while_writers_race(tmp_path):
    """Atomicity, not throughput: whatever a reader gets is one complete document, and no temp file is left behind.

    The reader pauses between reads like a real one (a request handler). A reader that re-opens the file in a tight
    loop can keep Windows from renaming over it for seconds (measured: median 347 ms, 2 of 25 writes out of the 2 s
    budget); how the retry copes with a locked file is tested with injected failures above, so a writer's own
    PermissionError is not asserted here.
    """
    target = tmp_path / "state.json"
    fsutil.write_json_atomic(target, {"n": 0, "pad": "x" * 50_000})
    stop, read_problems, seen, written = threading.Event(), [], set(), []

    def writer(k):
        for i in range(20):
            try:
                fsutil.write_json_atomic(target, {"n": k * 100 + i, "pad": "x" * 50_000})
                written.append(1)
            except PermissionError:
                pass

    def reader():
        while not stop.is_set():
            try:
                doc = json.loads(fsutil.read_bytes(target))
                if len(doc["pad"]) != 50_000:
                    read_problems.append("truncated document")
                seen.add(doc["n"])
            except Exception as exc:
                read_problems.append(repr(exc))
            time.sleep(0.01)

    reader_thread = threading.Thread(target=reader)
    writers = [threading.Thread(target=writer, args=(k,)) for k in range(3)]
    for t in [reader_thread, *writers]:
        t.start()
    for t in writers:
        t.join(60)
    stop.set()
    reader_thread.join(10)
    assert read_problems == []
    assert len(seen) >= 2                                       # the reader really did observe the file changing
    assert len(written) >= 45                                   # nearly all of the 60 writes went through
    assert json.loads(target.read_bytes())["n"] in {k * 100 + i for k in range(3) for i in range(20)}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]
