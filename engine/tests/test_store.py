"""Tests for trader.store: one Store interface over local files (var/kv) and Cloudflare KV (REST API).

KVStore runs over fake requests-like sessions: ``FakeSession`` answers from a script and records every call, ``FakeKV``
keeps values like a real namespace. A few tests drive a real requests.Session whose transport (``LocalTransport``,
``RedirectingTransport``) answers on the spot. No test touches the network or really sleeps or waits (the backoff and
the clock are injected; on a ``Clock`` time passes only through the backoff and the ``Slow`` answers of a script).
TOKEN is a made-up value; the tests check that it never reaches an exception, a repr or a log record. One test starts
a child pytest run, to see what conftest clears before collection.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import shutil
import subprocess
import sys
import tracemalloc
from urllib.parse import unquote

import pytest
import requests

from trader import config, fsutil, store

TOKEN = "test-token-not-a-real-secret_0123456789"
ACCOUNT = "0123456789abcdef0123456789abcdef"
NAMESPACE = "fedcba9876543210fedcba9876543210"
VALUES_URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/storage/kv/namespaces/{NAMESPACE}/values/"
CF_VARS = ("CF_ACCOUNT_ID", "KV_NAMESPACE_ID", "CLOUDFLARE_API_TOKEN")
MIB = 1024 * 1024


class FakeResponse:
    """The parts of a requests.Response that KVStore reads."""

    def __init__(self, status: int = 200, body: str | bytes = b"", text: str | None = None):
        self.status_code = status
        self.content = body if isinstance(body, bytes) else body.encode("utf-8")
        self.text = self.content.decode("utf-8", "replace") if text is None else text


START = 1000.0                      # what a Clock reads before anything happens


class Clock:
    """The clock and the sleep of a KVStore: time passes only through the backoff and the Slow answers of a script."""

    def __init__(self):
        self.now, self.slept = START, []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Slow:
    """A scripted answer, or failure, that comes `seconds` after the request on the session's Clock."""

    def __init__(self, seconds: float, answer):
        self.seconds, self.answer = seconds, answer


def timed_out():
    """A connect timeout: the attempt spends the request's whole 20 s timeout before it fails."""
    return Slow(store.TIMEOUT_S, requests.ConnectTimeout("connect timed out"))


class FakeSession:
    """requests-like session: records each call and answers with the next scripted response (or raises it)."""

    def __init__(self, *script, clock: Clock | None = None):
        self.script, self.calls, self.clock = list(script), [], clock

    def get(self, url, **kwargs):
        return self._answer("GET", url, kwargs)

    def put(self, url, **kwargs):
        return self._answer("PUT", url, kwargs)

    def _answer(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        answer = self.script.pop(0)
        if isinstance(answer, Slow):
            self.clock.now += answer.seconds
            answer = answer.answer
        if isinstance(answer, BaseException):
            raise answer
        return answer


class FakeKV(FakeSession):
    """A namespace in memory: PUT keeps the body, GET returns it or 404, like the real values endpoint."""

    def __init__(self):
        super().__init__()
        self.values = {}

    def _answer(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        key = unquote(url.rsplit("/", 1)[1])
        if method == "PUT":
            self.values[key] = kwargs["data"]
            return FakeResponse(200, '{"success":true,"errors":[],"messages":[],"result":{}}')
        return FakeResponse(200, self.values[key]) if key in self.values else FakeResponse(404)


class FlakyKV(FakeKV):
    """FakeKV whose GETs of the keys in `failing` fail at once, as when the API's name does not resolve for a moment."""

    def __init__(self):
        super().__init__()
        self.failing = set()

    def _answer(self, method, url, kwargs):
        if method == "GET" and unquote(url.rsplit("/", 1)[1]) in self.failing:
            self.calls.append((method, url, kwargs))
            raise requests.ConnectionError("Failed to resolve 'api.cloudflare.com'")
        return super()._answer(method, url, kwargs)


class LocalTransport(requests.adapters.BaseAdapter):
    """A requests transport that answers on the spot: a real Session prepares each request, nothing leaves the machine."""

    def __init__(self, body: bytes):
        super().__init__()
        self.body, self.sent = body, []

    def send(self, request, **kwargs):
        self.sent.append((request, kwargs))
        response = requests.Response()
        response.status_code, response.url, response.request = 200, request.url, request
        response._content = self.body
        response.headers["Content-Type"] = "application/octet-stream"          # what the KV values endpoint sends
        return response

    def close(self):
        pass


class RedirectingTransport(requests.adapters.BaseAdapter):
    """A requests transport that answers the first request with `status` and a Location back to it, then 200s."""

    def __init__(self, status: int):
        super().__init__()
        self.status, self.sent = status, []

    def send(self, request, **kwargs):
        self.sent.append((request.method, request.body))
        response = requests.Response()
        response.status_code = self.status if len(self.sent) == 1 else 200
        response.url, response.request, response._content = request.url, request, b"{}"
        response.headers["Location"] = request.url
        return response

    def close(self):
        pass


def no_sleep(seconds):
    pytest.fail(f"unexpected retry (sleep {seconds})")


def make_kv(*script, clock: Clock | None = None):
    """A KVStore over a FakeSession answering `script`, with that session and the list of backoff sleeps.

    Without a `clock` the store reads the real one, which barely moves while the test runs: no call of such a store is
    slow enough to pause it (see the unreachable tests).
    """
    if clock is None:
        session, slept = FakeSession(*script), []
        return store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=slept.append), session, slept
    session = FakeSession(*script, clock=clock)
    kv_store = store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=clock.sleep, clock=clock)
    return kv_store, session, clock.slept


@pytest.fixture(params=["local", "kv"])
def any_store(request, tmp_path):
    """Each backend in turn: the interface promises the same behaviour from both."""
    if request.param == "local":
        return store.LocalStore(tmp_path / "kv")
    return store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=FakeKV(), sleep=no_sleep)


# ------------------------------------------------------------------------------------------ both backends

def test_both_backends_satisfy_the_store_protocol(any_store):
    assert isinstance(any_store, store.Store)


def test_round_trip_keeps_romanian_text_and_newlines_exactly(any_store):
    text = "Piața e nervoasă: ÎȘȚĂÂ îșțăâ, „prudență”\r\nrând 2\n"
    any_store.put("live:bundle", text)
    any_store.put("inst:grp:3", "alt grup")
    assert any_store.get("live:bundle") == text
    assert any_store.get("inst:grp:3") == "alt grup"
    any_store.put("live:bundle", "al doilea")                   # a second put replaces the value
    assert any_store.get("live:bundle") == "al doilea"
    assert any_store.writes == 3


def test_missing_key_is_none_and_get_json_returns_the_default(any_store):
    assert any_store.get("state:owner") is None
    assert any_store.get_json("state:owner") is None
    assert any_store.get_json("state:owner", default={"positions": []}) == {"positions": []}


def test_put_json_is_compact_keeps_diacritics_and_turns_nan_into_null(any_store):
    any_store.put_json("scan:plans", {"mood": "PRUDENȚĂ", "v": [1.5, float("nan"), {"k": float("-inf")}], "n": None})
    assert any_store.get("scan:plans") == '{"mood":"PRUDENȚĂ","v":[1.5,null,{"k":null}],"n":null}'
    assert any_store.get_json("scan:plans") == {"mood": "PRUDENȚĂ", "v": [1.5, None, {"k": None}], "n": None}


NOT_JSON = {
    "broken": "{not json",
    "empty": "",                                    # an empty value is a broken document, not a missing key
    "nested-deeper-than-the-parser-goes": "[" * 200_000 + "]" * 200_000,      # valid JSON; json raises RecursionError
    "integer-longer-than-int-takes": "1" * 5000,    # valid JSON; int() takes at most 4,300 digits (ValueError)
}


@pytest.mark.parametrize("text", list(NOT_JSON.values()), ids=list(NOT_JSON))
def test_get_json_of_a_value_it_cannot_parse_is_a_store_error(any_store, text):
    any_store.put("paper:ledger", text)
    with pytest.raises(store.StoreError) as info:
        any_store.get_json("paper:ledger", default={"trades": []})
    assert info.value.status is None
    assert "paper:ledger" in str(info.value)


@pytest.fixture(params=["local", "kv"])
def flaky_store(request, tmp_path, monkeypatch):
    """(store, failing) for each backend: reads of the keys in the set `failing` fail, writes still work.

    Local: the file stays locked past fsutil's retry. KV: each attempt fails at once to resolve the API's name (a DNS
    blip), so the call costs only its 7 s of backoff, too little to pause KV.
    """
    if request.param == "kv":
        session = FlakyKV()
        return store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=lambda seconds: None), session.failing
    failing, real = set(), fsutil.read_bytes

    def read_bytes(path, *args, **kwargs):
        if pathlib.Path(path).name in {key.replace(":", "__") + ".json" for key in failing}:
            raise PermissionError(13, "held by another process")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(fsutil, "read_bytes", read_bytes)
    return store.LocalStore(tmp_path / "kv"), failing


def test_a_key_whose_read_failed_is_not_written_until_a_read_of_it_succeeds(flaky_store):
    # A radar run whose read of the ledger failed for a moment carries on with get_json's default. Writing that back
    # with the run's new pick would wipe the paper history, so the store refuses it
    backend, failing = flaky_store
    backend.put_json("paper:ledger", {"trades": [{"s": f"T{n}", "r": 1.5} for n in range(40)]})
    saved = backend.get("paper:ledger")
    failing.add("paper:ledger")
    with pytest.raises(store.StoreError, match="paper:ledger"):
        backend.get_json("paper:ledger", default={"trades": []})
    failing.clear()                                             # the network is back, or the file unlocked
    with pytest.raises(store.StoreError, match="paper:ledger") as info:
        backend.put_json("paper:ledger", {"trades": [{"s": "NVDA", "r": None}]})
    assert info.value.status is None and backend.writes == 1
    backend.put_json("live:bundle", {"schema": 1})              # other keys are written as usual
    assert backend.get("paper:ledger") == saved                 # untouched; and this read, which succeeds...
    backend.put_json("paper:ledger", {"trades": []})            # ...lets the key be written again
    assert backend.writes == 3 and backend.get_json("paper:ledger") == {"trades": []}


def test_a_read_that_finds_the_key_missing_is_a_read_that_succeeded(flaky_store):
    backend, failing = flaky_store
    failing.add("scan:plans")
    with pytest.raises(store.StoreError, match="scan:plans"):
        backend.get("scan:plans")
    failing.clear()
    with pytest.raises(store.StoreError, match="scan:plans"):
        backend.put("scan:plans", "{}")
    assert backend.get("scan:plans") is None                    # nothing there to lose
    backend.put("scan:plans", "{}")
    assert backend.writes == 1


def test_a_value_that_cannot_be_read_as_json_is_not_overwritten_either(any_store):
    # No store writes such a value, but a person editing the file might: it stays for them to repair
    any_store.put("paper:ledger", '{"trades": [{"s": "NVDA"},')
    with pytest.raises(store.StoreError):
        any_store.get_json("paper:ledger", default={"trades": []})
    with pytest.raises(store.StoreError, match="paper:ledger"):
        any_store.put_json("paper:ledger", {"trades": []})
    assert any_store.get("paper:ledger") == '{"trades": [{"s": "NVDA"},' and any_store.writes == 1


def test_keys_and_values_must_be_text(any_store):
    with pytest.raises(TypeError):
        any_store.get(b"live:bundle")
    with pytest.raises(TypeError):
        any_store.put("live:bundle", b"bytes")
    assert any_store.writes == 0


def test_a_value_that_utf8_cannot_encode_is_a_store_error(any_store):
    with pytest.raises(store.StoreError, match="live:bundle"):
        any_store.put("live:bundle", "titlu trunchiat \ud83d")   # half of an emoji's surrogate pair
    assert any_store.get("live:bundle") is None
    assert any_store.writes == 0


def test_put_json_writes_a_lone_surrogate_as_an_escape_that_reads_back_the_same(any_store):
    # json.loads makes one of any JSON whose producer split an emoji's surrogate pair; UTF-8 has no bytes for it
    title = json.loads('"Rally \\ud83d"')
    obj = {"news": [{"title": title, "src": "Piața"}], "seen": {"k\udfff": 1}, "mood": "PRUDENȚĂ 😀"}
    any_store.put_json("live:bundle", obj)
    assert any_store.get("live:bundle") == ('{"news":[{"title":"Rally \\ud83d","src":"Piața"}],'
                                            '"seen":{"k\\udfff":1},"mood":"PRUDENȚĂ 😀"}')
    assert any_store.get_json("live:bundle") == obj
    assert any_store.writes == 1


BAD_KEYS = {
    "empty": "",
    "slash": "inst/grp",
    "backslash": "inst\\grp",
    "dot": ".",
    "dot-dot": "..",                          # requests turns ".../values/.." into the namespace URL itself
    "newline": "live:\nbundle",
    "tab": "live\t",
    "nul": "live\x00",
    "del": "live\x7f",
    "c1-control": "live\x85",
    "513-bytes": "k" * 513,
    "513-bytes-of-utf8": "ă" * 256 + "k",     # 257 characters, 513 bytes
    "lone-surrogate": "live\udc80",
    # Windows forbids these in file names, so LocalStore could not hold such a key; KV refuses it too
    "less-than": "live<",
    "greater-than": "live>",
    "double-quote": 'live"',
    "pipe": "live|bundle",
    "question-mark": "live?",
    "asterisk": "inst:grp:*",
}


@pytest.mark.parametrize("key", list(BAD_KEYS.values()), ids=list(BAD_KEYS))
def test_both_backends_refuse_the_same_bad_keys_before_any_io(tmp_path, key):
    kv_store, session, _ = make_kv()
    local = store.LocalStore(tmp_path)
    for s in (local, kv_store):
        with pytest.raises(store.StoreError, match="store key"):
            s.get(key)
        with pytest.raises(store.StoreError, match="store key"):
            s.get_json(key)
        with pytest.raises(store.StoreError, match="store key"):
            s.put(key, "x")
        with pytest.raises(store.StoreError, match="store key"):
            s.put_json(key, {"a": 1})
    assert session.calls == []
    assert list(tmp_path.iterdir()) == []
    assert local.writes == kv_store.writes == 0


def test_kv_accepts_keys_up_to_512_bytes_of_utf8():
    kv_store, session, _ = make_kv(FakeResponse(200, "a"), FakeResponse(200, "b"))
    assert kv_store.get("k" * 512) == "a"
    assert kv_store.get("ă" * 256) == "b"                       # 256 characters, 512 bytes
    assert len(session.calls) == 2


def test_local_refuses_a_key_too_long_for_a_file_name_before_any_io(tmp_path, monkeypatch):
    # A file name holds 255 bytes; ".json" and the 13 characters of the atomic write's temp file leave 237 for the key
    opened = []

    def missing(path):
        opened.append(pathlib.Path(path).name)
        raise FileNotFoundError(path)

    # Fake reads: real ones under tmp_path would run into Windows' 260-character path limit first
    monkeypatch.setattr(fsutil, "read_bytes", missing)
    local = store.LocalStore(tmp_path)
    longest = ["k" * 237, "k" * 235 + ":", "ă" * 118 + "k"]       # 237 bytes once ':' is spelled '__'
    too_long = ["k" * 238, "k" * 236 + ":", "ă" * 119]            # 238 bytes
    assert [local.get(key) for key in longest] == [None, None, None]
    assert opened == [key.replace(":", "__") + ".json" for key in longest]
    for key in too_long:
        with pytest.raises(store.StoreError, match="too long for a file name"):
            local.get(key)
        with pytest.raises(store.StoreError, match="too long for a file name"):
            local.put_json(key, {"a": 1})
    assert len(opened) == 3 and list(tmp_path.iterdir()) == [] and local.writes == 0
    kv_store, _, _ = make_kv(*[FakeResponse(200, "v") for _ in too_long])
    assert [kv_store.get(key) for key in too_long] == ["v", "v", "v"]       # KV itself takes up to 512 bytes


# --------------------------------------------------------------------------------------------- LocalStore

def test_local_files_are_named_after_the_key_with_colons_spelled_as_double_underscores(tmp_path):
    local = store.LocalStore(tmp_path)
    local.put("inst:grp:3", "x")
    local.put("C:evil", "y")                                    # a drive letter becomes plain text, not a path
    local.put("..hidden", "z")                                  # only "." and ".." themselves are path steps
    assert sorted(p.name for p in tmp_path.iterdir()) == ["..hidden.json", "C__evil.json", "inst__grp__3.json"]
    assert (tmp_path / "inst__grp__3.json").read_bytes() == b"x"


def test_local_default_root_is_var_kv_looked_up_when_the_store_is_made(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VAR", tmp_path)
    assert store.LocalStore().root == tmp_path / "kv"


def test_local_reading_a_missing_key_creates_nothing(tmp_path):
    assert store.LocalStore(tmp_path / "kv").get("live:bundle") is None
    assert list(tmp_path.iterdir()) == []


def test_local_read_rides_out_a_briefly_locked_file(tmp_path, monkeypatch):
    local = store.LocalStore(tmp_path)
    local.put("live:bundle", "v")
    real, failures, slept = pathlib.Path.read_bytes, [PermissionError("held by the indexer")] * 2, []

    def flaky(self):
        if failures:
            raise failures.pop()
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", flaky)
    monkeypatch.setattr(fsutil, "_sleep", slept.append)
    assert local.get("live:bundle") == "v"
    assert slept == [0.01, 0.02]                                # fsutil's retry, not a one-shot read


def test_local_file_that_stays_locked_is_a_store_error_not_a_missing_key(tmp_path, monkeypatch):
    # Read as missing, the ledger would come back as the caller's default, and the next put_json would replace it
    local = store.LocalStore(tmp_path)
    local.put_json("paper:ledger", {"trades": [{"s": "NVDA"}]})

    def locked(self):
        raise PermissionError(13, "held by another process")

    monkeypatch.setattr(pathlib.Path, "read_bytes", locked)
    monkeypatch.setattr(fsutil, "_sleep", lambda seconds: None)
    with pytest.raises(store.StoreError, match="paper:ledger") as info:
        local.get_json("paper:ledger", default={"trades": []})
    assert info.value.status is None


def test_local_write_failure_is_a_store_error_and_keeps_the_old_value(tmp_path, monkeypatch):
    local = store.LocalStore(tmp_path)
    local.put("state:owner", "old")

    def locked(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(fsutil.os, "replace", locked)
    monkeypatch.setattr(fsutil, "_sleep", lambda seconds: None)
    with pytest.raises(store.StoreError, match="state:owner") as info:
        local.put("state:owner", "new")
    assert info.value.status is None
    assert local.get("state:owner") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["state__owner.json"]     # the atomic write left no temp file
    assert local.writes == 1


def test_local_value_that_is_not_utf8_is_a_store_error(tmp_path):
    (tmp_path / "live__bundle.json").write_bytes(b"Bucure\xbati")        # saved in a legacy code page
    with pytest.raises(store.StoreError, match="live:bundle"):
        store.LocalStore(tmp_path).get("live:bundle")


# ------------------------------------------------------------------------------------------------ KVStore

def test_kv_get_calls_the_values_url_with_the_key_encoded_and_the_bearer_token():
    kv_store, session, slept = make_kv(FakeResponse(200, '{"radar":[]}'))
    assert kv_store.get("live:bundle") == '{"radar":[]}'
    [(method, url, kwargs)] = session.calls
    assert (method, url) == ("GET", VALUES_URL + "live%3Abundle")
    assert kwargs["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert kwargs["timeout"] == 20
    assert slept == []


def test_kv_url_encodes_every_reserved_character_of_the_key():
    kv_store, session, _ = make_kv(FakeResponse(200))
    kv_store.get("inst:grp:3 #%&+ș")                            # "?" is refused, like the rest that Windows forbids
    assert session.calls[0][1] == VALUES_URL + "inst%3Agrp%3A3%20%23%25%26%2B%C8%99"


def test_kv_ids_are_encoded_too_so_they_cannot_reach_another_api_path():
    session = FakeSession(FakeResponse(200))
    store.KVStore("acc/../x", "ns?a", TOKEN, session=session, sleep=no_sleep).get("k")
    assert session.calls[0][1] == ("https://api.cloudflare.com/client/v4/accounts/acc%2F..%2Fx"
                                   "/storage/kv/namespaces/ns%3Fa/values/k")


def test_kv_get_decodes_the_bytes_as_utf8_whatever_text_guessed():
    # The values endpoint sends application/octet-stream, for which requests guesses the charset of .text
    kv_store, _, _ = make_kv(FakeResponse(200, "Piața", text="PiaÈ›a"))
    assert kv_store.get("live:bundle") == "Piața"


def test_kv_value_that_is_not_utf8_is_a_store_error():
    kv_store, _, _ = make_kv(FakeResponse(200, b"Bucure\xbati"))
    with pytest.raises(store.StoreError, match="live:bundle"):
        kv_store.get("live:bundle")


def test_kv_missing_key_is_none_without_retrying():
    not_found = '{"success":false,"errors":[{"code":10009,"message":"get: \'key not found\'"}]}'
    kv_store, session, slept = make_kv(FakeResponse(404, not_found), FakeResponse(404, not_found))
    assert kv_store.get("state:owner") is None
    assert kv_store.get_json("state:owner", default={"positions": []}) == {"positions": []}
    assert len(session.calls) == 2 and slept == []


def test_kv_put_sends_the_value_as_utf8_text_plain():
    kv_store, session, slept = make_kv(FakeResponse(200, '{"success":true,"errors":[],"messages":[],"result":{}}'))
    kv_store.put("state:owner", "Poziții: ÎȘȚ")
    [(method, url, kwargs)] = session.calls
    assert (method, url) == ("PUT", VALUES_URL + "state%3Aowner")
    assert kwargs["data"] == "Poziții: ÎȘȚ".encode("utf-8")
    assert kwargs["headers"] == {"Authorization": f"Bearer {TOKEN}", "Content-Type": "text/plain; charset=utf-8"}
    assert kwargs["timeout"] == 20
    assert kv_store.writes == 1 and slept == []


def test_kv_requests_leave_a_real_requests_session_as_built():
    # requests prepares the URL itself (quoting, dot segments): the key must arrive encoded exactly once
    session, transport = requests.Session(), LocalTransport("Piața București".encode("utf-8"))
    session.mount("https://", transport)
    kv_store = store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=no_sleep)
    assert kv_store.get("live:bundle") == "Piața București"
    kv_store.put("state:owner", "Poziții")
    (get, get_options), (put, put_options) = transport.sent
    assert (get.method, get.url) == ("GET", VALUES_URL + "live%3Abundle")
    assert (put.method, put.url) == ("PUT", VALUES_URL + "state%3Aowner")
    assert get.headers["Authorization"] == put.headers["Authorization"] == f"Bearer {TOKEN}"
    assert put.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert put.body == "Poziții".encode("utf-8")
    assert get_options["timeout"] == put_options["timeout"] == 20
    session.close()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("method", ["PUT", "GET"])
def test_kv_takes_a_redirect_as_a_failure_and_does_not_follow_it(method, status):
    # requests would send a 301'd PUT again without its body, and turn a 302'd or 303'd one into a GET that "succeeds"
    session, transport = requests.Session(), RedirectingTransport(status)
    session.mount("https://", transport)
    kv_store = store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=no_sleep)
    with pytest.raises(store.StoreError) as info:
        kv_store.put("state:owner", '{"positions":[1]}') if method == "PUT" else kv_store.get("state:owner")
    assert info.value.status == status
    assert [sent_method for sent_method, _ in transport.sent] == [method]
    assert kv_store.writes == 0
    session.close()


RETRYABLE = [
    pytest.param(lambda: FakeResponse(429), id="429"),
    pytest.param(lambda: FakeResponse(500), id="500"),
    pytest.param(lambda: FakeResponse(502, "<html><h1>502 Bad gateway</h1></html>"), id="502"),
    pytest.param(lambda: FakeResponse(503), id="503"),
    pytest.param(lambda: requests.ConnectionError("connection reset by peer"), id="connection-error"),
    pytest.param(lambda: requests.Timeout("read timed out (20 s)"), id="timeout"),
    pytest.param(lambda: requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead"),
                 id="broken-body"),
    pytest.param(lambda: ConnectionResetError(10054, "reset by the remote host"), id="os-reset"),
    pytest.param(lambda: TimeoutError("timed out"), id="os-timeout"),
]


@pytest.mark.parametrize("failure", RETRYABLE)
def test_kv_retries_a_transient_failure_after_one_second(failure):
    kv_store, session, slept = make_kv(failure(), FakeResponse(200, "v"))
    assert kv_store.get("live:bundle") == "v"
    assert slept == [1]
    assert len(session.calls) == 2


@pytest.mark.parametrize("status", [201, 204])
def test_kv_takes_any_2xx_answer_to_a_put_as_a_success(status):
    kv_store, session, slept = make_kv(FakeResponse(status))
    kv_store.put("live:bundle", "v")
    assert kv_store.writes == 1 and len(session.calls) == 1 and slept == []


@pytest.mark.parametrize("method, status", [("PUT", s) for s in (400, 401, 403, 404, 409, 413)]
                         + [("GET", s) for s in (400, 401, 403, 409)])
def test_kv_fails_at_once_on_any_other_status(method, status):
    kv_store, session, slept = make_kv(FakeResponse(status, '{"success":false}'))
    with pytest.raises(store.StoreError) as info:
        kv_store.put("live:bundle", "v") if method == "PUT" else kv_store.get("live:bundle")
    assert info.value.status == status
    assert slept == [] and [m for m, _, _ in session.calls] == [method]
    assert kv_store.writes == 0


def test_kv_waits_1_2_4_seconds_between_four_attempts_then_gives_up_with_the_last_status():
    kv_store, session, slept = make_kv(FakeResponse(503), requests.ConnectionError("reset"), requests.Timeout("slow"),
                                       FakeResponse(500, "<html>Internal Server Error</html>"))
    with pytest.raises(store.StoreError) as info:
        kv_store.put("live:bundle", "v")
    assert info.value.status == 500
    assert "500" in str(info.value) and "4 attempts" in str(info.value)
    assert slept == [1, 2, 4]
    assert [(method, kwargs["data"]) for method, _, kwargs in session.calls] == [("PUT", b"v")] * 4
    assert kv_store.writes == 0


def test_kv_recovers_on_the_fourth_attempt():
    kv_store, _, slept = make_kv(FakeResponse(503), requests.ConnectionError("reset"), requests.Timeout("slow"),
                                 FakeResponse(200))
    kv_store.put("live:bundle", "v")
    assert slept == [1, 2, 4]
    assert kv_store.writes == 1


def test_kv_unreachable_after_all_attempts_has_no_status_and_no_chained_request():
    unreachable = [requests.ConnectionError("Failed to resolve 'api.cloudflare.com'") for _ in range(4)]
    kv_store, _, slept = make_kv(*unreachable)
    with pytest.raises(store.StoreError) as info:
        kv_store.get("live:bundle")
    exc = info.value
    assert exc.status is None
    assert "ConnectionError" in str(exc) and "Failed to resolve" in str(exc)
    assert exc.__cause__ is None and exc.__context__ is None        # a requests error keeps the request and its headers
    assert slept == [1, 2, 4]


def test_kv_that_could_not_be_reached_is_left_alone_for_a_while():
    # Each attempt waited 20 s to connect: at 87 s a call, a radar run's calls would eat its 12-minute budget
    clock = Clock()
    kv_store, session, slept = make_kv(*[timed_out() for _ in range(8)], clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts") as info:
        kv_store.get("scan:plans")
    assert info.value.status is None and slept == [1, 2, 4] and len(session.calls) == 4
    assert clock.now == START + 4 * 20 + 7
    clock.now += store.UNREACHABLE_PAUSE_S - 1
    for call in (lambda: kv_store.get("state:owner"), lambda: kv_store.get_json("paper:ledger", default={}),
                 lambda: kv_store.put("live:bundle", "{}")):
        with pytest.raises(store.StoreError, match="not tried") as info:
            call()
        assert info.value.status is None
    assert len(session.calls) == 4 and slept == [1, 2, 4] and kv_store.writes == 0     # no request, no wait
    clock.now += 1                                                      # the pause is over: the next call tries
    with pytest.raises(store.StoreError, match="4 attempts"):
        kv_store.get("scan:plans")
    assert len(session.calls) == 8


def test_kv_that_could_not_be_reached_on_a_put_is_left_alone_too():
    clock = Clock()
    kv_store, session, _ = make_kv(*[timed_out() for _ in range(4)], FakeResponse(200, "v"), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts"):
        kv_store.put("live:bundle", "{}")
    with pytest.raises(store.StoreError, match="not tried"):
        kv_store.get("state:owner")
    assert len(session.calls) == 4 and kv_store.writes == 0


@pytest.mark.parametrize("seconds", [0, 5.5], ids=["at-once", "29-s-in-all"])
def test_kv_whose_attempts_all_failed_fast_is_tried_again_on_the_next_call(seconds):
    # A DNS blip or a refused connection fails each attempt at once, so the call costs little more than its 7 s of
    # backoff. Leaving KV alone for 10 minutes after it would turn those seconds into the lost writes of the whole run
    clock = Clock()
    blip = [Slow(seconds, requests.ConnectionError("Failed to resolve 'api.cloudflare.com'")) for _ in range(4)]
    kv_store, session, slept = make_kv(*blip, FakeResponse(200, "v"), FakeResponse(200), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts"):
        kv_store.get("scan:plans")
    assert clock.now == START + 4 * seconds + 7 and slept == [1, 2, 4]
    assert kv_store.get("state:owner") == "v"                          # the network is back: the next calls go out
    kv_store.put("live:bundle", "{}")
    assert len(session.calls) == 6 and kv_store.writes == 1


def test_kv_is_left_alone_after_a_call_that_spent_30_s_without_an_answer():
    clock = Clock()
    refused = [Slow(5.75, requests.ConnectionError("connection refused")) for _ in range(4)]
    kv_store, session, _ = make_kv(*refused, FakeResponse(200, "v"), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts"):
        kv_store.get("scan:plans")
    assert store.UNREACHABLE_MIN_COST_S == 30
    assert clock.now == START + 30                                     # 4 attempts of 5.75 s and 7 s of backoff
    with pytest.raises(store.StoreError, match="not tried"):
        kv_store.get("state:owner")
    assert len(session.calls) == 4


@pytest.mark.parametrize("answered", [0, 3], ids=["first-attempt", "last-attempt"])
def test_kv_that_answered_even_with_an_error_is_tried_again_on_the_next_call(answered):
    # A 503 is the API answering; only an API that never answered is left alone, however long the call took
    clock = Clock()
    script = [timed_out() for _ in range(4)]
    script[answered] = FakeResponse(503)
    kv_store, session, slept = make_kv(*script, FakeResponse(200, "v"), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts") as info:
        kv_store.get("live:bundle")
    assert info.value.status == (503 if answered == 3 else None)       # the status of the last attempt
    assert clock.now == START + 3 * 20 + 7
    assert kv_store.get("live:bundle") == "v"
    assert len(session.calls) == 5 and slept == [1, 2, 4]


def test_kv_failure_that_is_not_retried_never_leaves_kv_alone():
    # A broken body is no sign of an unreachable API, even after a slow download
    clock = Clock()
    kv_store, session, slept = make_kv(Slow(40, requests.exceptions.ContentDecodingError("bad gzip")),
                                       FakeResponse(200, "v"), clock=clock)
    with pytest.raises(store.StoreError, match="ContentDecodingError"):
        kv_store.get("live:bundle")
    assert kv_store.get("live:bundle") == "v"
    assert len(session.calls) == 2 and slept == []


def test_kv_whose_body_broke_off_on_every_attempt_is_tried_again_on_the_next_call():
    # The status line and headers came: the API answered, only the body broke off. Still worth another attempt
    clock = Clock()
    broken = [Slow(10, requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead")) for _ in range(4)]
    kv_store, session, slept = make_kv(*broken, FakeResponse(200, "v"), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts") as info:
        kv_store.get("live:bundle")
    assert info.value.status is None and "ChunkedEncodingError" in str(info.value) and slept == [1, 2, 4]
    assert clock.now - START >= store.UNREACHABLE_MIN_COST_S          # slow enough to pause KV, had it not answered
    assert kv_store.get("live:bundle") == "v" and len(session.calls) == 5


def test_kv_does_not_write_back_a_default_after_a_read_that_failed_fast():
    # The review's radar run: a DNS blip fails the ledger read in 7 s, too fast to pause KV, and the run carries on
    # with the default. Its write of that default must not go out, while KV itself stays usable for the other keys
    clock = Clock()
    blip = [requests.ConnectionError("Failed to resolve 'api.cloudflare.com'") for _ in range(4)]
    kv_store, session, slept = make_kv(*blip, FakeResponse(200, '{"schema":1}'), FakeResponse(200), clock=clock)
    with pytest.raises(store.StoreError, match="4 attempts"):
        kv_store.get_json("paper:ledger", default={"trades": []})
    with pytest.raises(store.StoreError, match="paper:ledger") as info:
        kv_store.put_json("paper:ledger", {"trades": [{"s": "NVDA"}]})
    assert info.value.status is None
    assert len(session.calls) == 4 and slept == [1, 2, 4]               # no request for the refused write
    assert kv_store.get_json("live:bundle") == {"schema": 1}
    kv_store.put_json("live:bundle", {"schema": 1})
    assert kv_store.writes == 1 and [m for m, _, _ in session.calls] == ["GET"] * 5 + ["PUT"]


def test_kv_other_request_errors_are_store_errors_without_retry():
    kv_store, session, slept = make_kv(requests.exceptions.InvalidURL("Invalid URL"))
    with pytest.raises(store.StoreError) as info:
        kv_store.get("live:bundle")
    assert info.value.status is None
    assert info.value.__cause__ is None and info.value.__context__ is None
    assert slept == [] and len(session.calls) == 1


def test_kv_403_raises_with_its_status_and_without_the_token():
    body = '{"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[],"result":null}'
    kv_store, session, slept = make_kv(FakeResponse(403, body))
    with pytest.raises(store.StoreError) as info:
        kv_store.put("live:bundle", "v")
    exc = info.value
    assert exc.status == 403
    assert "403" in str(exc) and "Authentication error" in str(exc)    # the reason Cloudflare gave
    assert TOKEN not in str(exc) and TOKEN not in repr(exc)
    assert slept == [] and len(session.calls) == 1
    assert kv_store.writes == 0


def test_kv_redacts_the_token_when_a_server_or_proxy_echoes_it(caplog):
    echo = f"proxy says: Authorization: Bearer {TOKEN}"
    kv_store, _, slept = make_kv(FakeResponse(502, echo), requests.ConnectionError(echo), FakeResponse(429, echo),
                                 FakeResponse(400, echo))
    with caplog.at_level(logging.DEBUG, logger="trader.store"):
        with pytest.raises(store.StoreError) as info:
            kv_store.put("live:bundle", "v")
    assert info.value.status == 400 and slept == [1, 2, 4]
    assert TOKEN not in str(info.value) and "Bearer ***" in str(info.value)
    records = [r for r in caplog.records if r.name == "trader.store"]
    assert len(records) == 3                                      # one warning per retry
    assert all(TOKEN not in r.getMessage() and TOKEN not in repr(r.args) for r in records)


@pytest.mark.parametrize("failures, waits", [
    pytest.param([requests.exceptions.InvalidHeader(f"Invalid header value b'Bearer {TOKEN}'")], [], id="not-retried"),
    pytest.param([requests.ConnectionError(f"proxy says: Authorization: Bearer {TOKEN}") for _ in range(4)], [1, 2, 4],
                 id="retried-to-the-end"),
])
def test_kv_redacts_the_token_from_the_requests_error_that_ends_a_call(failures, waits):
    # That error's text becomes the StoreError's message, which a job may copy into the live bundle's meta.errors
    kv_store, session, slept = make_kv(*failures)
    with pytest.raises(store.StoreError) as info:
        kv_store.get("live:bundle")
    assert info.value.status is None and slept == waits and len(session.calls) == len(failures)
    assert TOKEN not in str(info.value) and TOKEN not in repr(info.value)
    assert "Bearer ***" in str(info.value)


@pytest.mark.parametrize("start", [150, 162, 175, 192], ids=lambda start: f"token-at-{start}")
def test_kv_redacts_an_echoed_token_that_the_200_character_snippet_would_cut(start, caplog):
    # The error keeps the first 200 characters of the body; a token cut there would no longer match, and leak its start
    echo = " Authorization: Bearer "
    body = "y" * (start - len(echo)) + echo + TOKEN + " (echoed by a proxy)"
    kv_store, _, slept = make_kv(FakeResponse(502, body), FakeResponse(403, body))
    with caplog.at_level(logging.DEBUG, logger="trader.store"):
        with pytest.raises(store.StoreError) as info:
            kv_store.put("live:bundle", "v")
    assert info.value.status == 403 and slept == [1]
    texts = [str(info.value), repr(info.value)] + [r.getMessage() for r in caplog.records if r.name == "trader.store"]
    assert len(texts) == 3 and all("Bearer ***" in text for text in texts)
    assert not [text for text in texts for n in range(8, len(TOKEN) + 1) if TOKEN[:n] in text]


@pytest.mark.parametrize("pad", ["y", " "], ids=["after-text", "after-spaces"])
@pytest.mark.parametrize("start", [900, 962, 980, 999, 1000, 1100], ids=lambda start: f"token-at-{start}")
def test_kv_redacts_an_echoed_token_where_the_window_of_the_snippet_ends(pad, start, caplog):
    # Only the first 1,000 characters of the body are collapsed into the snippet. After spaces that collapse to
    # nothing, a token that the window cuts would reach the snippet, and leak its start, unless redacted first
    echo = "Authorization: Bearer "
    body = pad * (start - len(echo)) + echo + TOKEN + " (echoed by a proxy)"
    kv_store, _, _ = make_kv(FakeResponse(502, body), FakeResponse(403, body))
    with caplog.at_level(logging.DEBUG, logger="trader.store"):
        with pytest.raises(store.StoreError) as info:
            kv_store.put("live:bundle", "v")
    texts = [str(info.value), repr(info.value)] + [r.getMessage() for r in caplog.records if r.name == "trader.store"]
    assert len(texts) == 3
    assert not [text for text in texts for n in range(8, len(TOKEN) + 1) if TOKEN[:n] in text]
    if pad == " " and start < 1000:
        assert "Bearer *" in str(info.value)                    # the echo did reach the snippet


def test_kv_reads_only_the_start_of_a_large_error_page_for_its_message():
    # Splitting all of a large page into words to keep 200 characters took about 18 times its size in memory, and
    # seconds of CPU, on each of the 4 attempts
    body = "Service Unavailable " * (MIB // 20) + f"Authorization: Bearer {TOKEN}"
    kv_store, session, slept = make_kv(*[FakeResponse(503, body) for _ in range(4)])
    tracing = tracemalloc.is_tracing()                          # e.g. under PYTHONTRACEMALLOC; start() is then a no-op
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before = tracemalloc.get_traced_memory()[0]
        with pytest.raises(store.StoreError) as info:
            kv_store.get("live:bundle")
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        if not tracing:
            tracemalloc.stop()
    assert len(session.calls) == 4 and slept == [1, 2, 4]
    assert peak < 2 * len(body)                                 # the redacted copy of the text, and little else
    message = str(info.value)
    assert message.startswith("KV GET 'live:bundle' failed after 4 attempts: HTTP 503: Service Unavailable Service")
    assert len(message) < 300 and TOKEN not in message


def test_kv_repr_names_the_namespace_but_not_the_token():
    kv_store, _, _ = make_kv()
    assert repr(kv_store).startswith("KVStore(") and NAMESPACE in repr(kv_store)
    assert TOKEN not in repr(kv_store) and TOKEN not in str(kv_store)


def test_kv_refuses_values_over_25_mib_before_sending_anything():
    assert store.MAX_VALUE_BYTES == 25 * MIB
    kv_store, session, _ = make_kv(FakeResponse(200))
    with pytest.raises(store.StoreError, match="live:bundle"):
        kv_store.put("live:bundle", "x" * (25 * MIB + 1))
    with pytest.raises(store.StoreError, match="live:bundle"):
        kv_store.put("live:bundle", "ă" * (25 * MIB // 2 + 1))          # the limit counts UTF-8 bytes, not characters
    assert session.calls == [] and kv_store.writes == 0
    kv_store.put("live:bundle", "x" * (25 * MIB))                       # exactly 25 MiB still goes
    assert len(session.calls[0][2]["data"]) == 25 * MIB
    assert kv_store.writes == 1


def test_kv_writes_counts_successful_puts_only():
    kv_store, _, _ = make_kv(FakeResponse(200), FakeResponse(403), FakeResponse(503), FakeResponse(200),
                             FakeResponse(200, "x"))
    kv_store.put("live:bundle", "1")
    with pytest.raises(store.StoreError):
        kv_store.put("live:bundle", "2")
    kv_store.put("scan:plans", "3")                                     # one put, two HTTP calls
    kv_store.get("live:bundle")
    assert kv_store.writes == 2


def test_kv_strips_whitespace_around_its_settings():
    session = FakeSession(FakeResponse(200, "v"))
    kv_store = store.KVStore(f" {ACCOUNT}\n", f"\t{NAMESPACE} ", f"{TOKEN}\r\n", session=session, sleep=no_sleep)
    kv_store.get("live:bundle")
    [(_, url, kwargs)] = session.calls
    assert url == VALUES_URL + "live%3Abundle"
    assert kwargs["headers"] == {"Authorization": f"Bearer {TOKEN}"}


@pytest.mark.parametrize("account, namespace, token", [
    ("", NAMESPACE, TOKEN),
    (ACCOUNT, "  ", TOKEN),
    (ACCOUNT, NAMESPACE, ""),
    (ACCOUNT, NAMESPACE, "two words"),
    (ACCOUNT, NAMESPACE, "line\nbreak"),        # requests would print the whole header value in its error
    (ACCOUNT, NAMESPACE, 'quo"ted'),
    (ACCOUNT, NAMESPACE, "țară"),
], ids=["no-account", "blank-namespace", "no-token", "space", "line-break", "quote", "non-ascii"])
def test_kv_refuses_settings_it_cannot_use_without_echoing_the_token(account, namespace, token):
    with pytest.raises(ValueError) as info:
        store.KVStore(account, namespace, token, session=FakeSession())
    if token.strip():
        assert token not in str(info.value) and token not in repr(info.value)


# ----------------------------------------------------------------------------------------------- from_env

def set_cf_env(monkeypatch, account, namespace, token, ci=False):
    """Set the Cloudflare variables that are not None, and GITHUB_ACTIONS=true when `ci`.

    The rest stay unset: conftest starts every test without any of the four, wherever the suite runs.
    """
    for name, value in zip(CF_VARS, (account, namespace, token)):
        if value is not None:
            monkeypatch.setenv(name, value)
    if ci:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")


# What the environment around the suite may hold: ci.yml runs it on a GitHub runner, which sets GITHUB_ACTIONS=true, and
# a laptop set up for the cloud may export the Cloudflare variables
AMBIENT_ENV = {
    "github-runner": {"GITHUB_ACTIONS": "true"},
    "laptop-set-up-for-kv": dict.fromkeys(CF_VARS, "exported-in-the-shell"),
}


@pytest.fixture(scope="class", params=list(AMBIENT_ENV))
def ambient_env(request):
    """Sets AMBIENT_ENV's variables for the whole class, before each test's own fixtures (class fixtures come first)."""
    with pytest.MonkeyPatch.context() as mp:
        for name, value in AMBIENT_ENV[request.param].items():
            mp.setenv(name, value)
        yield


@pytest.mark.usefixtures("ambient_env")
class TestEachTestStartsWithoutTheCloudSettingsAroundTheSuite:
    """On the ci runner from_env would refuse local files; with the laptop's settings it would make a real KVStore."""

    def test_none_of_the_four_variables_is_set(self):
        assert [name for name in ("GITHUB_ACTIONS", *CF_VARS) if name in os.environ] == []

    def test_from_env_keeps_the_data_in_local_files(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "VAR", tmp_path)
        local = store.from_env()
        assert type(local) is store.LocalStore              # checked before the put: a KVStore would go online
        local.put_json("live:bundle", {"schema": 1})
        assert (tmp_path / "kv" / "live__bundle.json").read_bytes() == b'{"schema":1}'


# A test module for a child pytest run: what runs before any test (module code at collection, session and module
# fixtures) records the cloud settings it sees and the store from_env() picks
CHILD_PROBE = '''
import os

import pytest

from trader import store

CLOUD = ("GITHUB_ACTIONS", "CF_ACCOUNT_ID", "KV_NAMESPACE_ID", "CLOUDFLARE_API_TOKEN")
AT_COLLECTION = [name for name in CLOUD if name in os.environ]


def cloud_settings_and_store():
    return [name for name in CLOUD if name in os.environ], type(store.from_env()).__name__


@pytest.fixture(scope="session")
def session_view():
    return cloud_settings_and_store()


@pytest.fixture(scope="module")
def module_view():
    return cloud_settings_and_store()


def test_collection_saw_no_cloud_settings():
    assert AT_COLLECTION == []


def test_session_and_module_fixtures_saw_no_cloud_settings(session_view, module_view):
    assert session_view == module_view == ([], "LocalStore")
'''


def test_what_runs_before_each_test_does_not_see_the_cloud_settings_either(tmp_path):
    # no_cloud_env clears them for each test, but module code and session and module fixtures run before it. A child
    # pytest run with this conftest, started with what a GitHub runner and a laptop set up for KV export, shows that
    # those see the laptop's empty environment too
    shutil.copy(pathlib.Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")       # keeps the child out of other configs
    (tmp_path / "test_probe.py").write_text(CHILD_PROBE, encoding="utf-8")
    engine = pathlib.Path(store.__file__).resolve().parents[1]
    env = {**os.environ, "GITHUB_ACTIONS": "true", **dict.fromkeys(CF_VARS, "exported-in-the-shell"),
           "PYTHONPATH": str(engine)}
    child = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                           cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    assert child.returncode == 0, child.stdout + child.stderr
    assert "2 passed" in child.stdout


@pytest.mark.parametrize("ci", [False, True], ids=["laptop", "github-actions"])
def test_from_env_picks_kv_when_all_three_variables_are_set(monkeypatch, ci):
    set_cf_env(monkeypatch, f" {ACCOUNT} ", NAMESPACE, f"{TOKEN}\n", ci=ci)
    kv_store = store.from_env()
    assert isinstance(kv_store, store.KVStore)
    assert (kv_store.account_id, kv_store.namespace_id) == (ACCOUNT, NAMESPACE)
    assert TOKEN not in repr(kv_store)


@pytest.mark.parametrize("env", [
    (None, None, None),
    ("", "", ""),
    (ACCOUNT, NAMESPACE, None),
    (ACCOUNT, None, TOKEN),
    (None, NAMESPACE, TOKEN),
    ("   ", NAMESPACE, TOKEN),
    (ACCOUNT, "\t", TOKEN),
    (ACCOUNT, NAMESPACE, " \r\n "),
], ids=["none", "all-empty", "no-token", "no-namespace", "no-account", "blank-account", "blank-namespace",
        "blank-token"])
def test_from_env_falls_back_to_local_files(monkeypatch, tmp_path, env):
    monkeypatch.setattr(config, "VAR", tmp_path)
    set_cf_env(monkeypatch, *env)
    local = store.from_env()
    assert type(local) is store.LocalStore
    assert local.root == tmp_path / "kv"


def test_from_env_names_the_missing_variables_of_a_half_configured_kv(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(config, "VAR", tmp_path)
    set_cf_env(monkeypatch, None, " ", TOKEN)
    with caplog.at_level(logging.WARNING, logger="trader.store"):
        assert type(store.from_env()) is store.LocalStore
    assert "CF_ACCOUNT_ID" in caplog.text and "KV_NAMESPACE_ID" in caplog.text
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("env", [(None, None, None), ("", "", ""), (ACCOUNT, " ", TOKEN)],
                         ids=["none", "all-blank", "blank-namespace"])
def test_from_env_on_github_actions_fails_instead_of_using_files_the_runner_throws_away(monkeypatch, tmp_path, env):
    # Falling back there would keep the job green while KV went stale and the alert dedupe was lost every run
    monkeypatch.setattr(config, "VAR", tmp_path)
    set_cf_env(monkeypatch, *env, ci=True)
    with pytest.raises(store.StoreError, match="KV_NAMESPACE_ID") as info:
        store.from_env()
    assert info.value.status is None
    assert TOKEN not in str(info.value) and ACCOUNT not in str(info.value)
    assert list(tmp_path.iterdir()) == []


def test_from_env_is_quiet_on_a_laptop_without_any_cloudflare_settings(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(config, "VAR", tmp_path)
    set_cf_env(monkeypatch, None, None, None)
    with caplog.at_level(logging.DEBUG, logger="trader.store"):
        store.from_env()
    assert [r for r in caplog.records if r.name == "trader.store"] == []


# ---- proposed by the final review: pin what the guard's own tests leave open ---------------------------------------

def test_a_failed_read_stays_in_force_however_the_rest_of_the_run_goes(flaky_store):
    # The review's radar run once more: the DNS blip passes, the run's other reads and writes succeed, and its paper
    # step writes the default ledger, or retries a refused write. Neither may wipe the history
    backend, failing = flaky_store
    backend.put_json("paper:ledger", {"trades": [{"s": "T1", "r": 1.5}]})
    saved = backend.get("paper:ledger")
    failing.add("paper:ledger")
    with pytest.raises(store.StoreError, match="paper:ledger"):
        backend.get_json("paper:ledger", default={"trades": []})
    failing.clear()
    assert backend.get_json("live:bundle") is None              # a read of another key succeeds...
    backend.put_json("live:bundle", {"schema": 1})
    for _ in range(2):                                          # ...and the ledger stays unwritable, retry or not
        with pytest.raises(store.StoreError, match="paper:ledger"):
            backend.put_json("paper:ledger", {"trades": []})
    assert backend.get("paper:ledger") == saved and backend.writes == 2


@pytest.mark.parametrize("backend", ["local", "kv"])
def test_a_value_that_is_not_utf8_is_not_overwritten_either(backend, tmp_path):
    # E.g. state__owner.json saved by hand in a legacy code page: a read that fails like any other
    if backend == "local":
        kv_store = store.LocalStore(tmp_path / "kv")
        (tmp_path / "kv").mkdir()
        (tmp_path / "kv" / "state__owner.json").write_bytes(b'{"n": "\xe2"}')
    else:
        session = FakeKV()
        session.values["state:owner"] = b'{"n": "\xe2"}'
        kv_store = store.KVStore(ACCOUNT, NAMESPACE, TOKEN, session=session, sleep=no_sleep)
    with pytest.raises(store.StoreError, match="not UTF-8"):
        kv_store.get_json("state:owner", default={})
    with pytest.raises(store.StoreError, match="state:owner"):
        kv_store.put_json("state:owner", {})
    assert kv_store.writes == 0
