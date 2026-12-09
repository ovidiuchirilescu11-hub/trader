"""Live prices on the laptop (M3 T10a): GET /api/quote and GET /api/quotes in trader.serve, the local twin of
functions-lib/quote.js.

Yahoo is never called: the routes get a fake upstream through make_server(quote_fetch=...), and the real fetcher is
pointed at a local HTTP server. engine/tests/fixtures/yahoo_chart_cases.json is shared with the node tests, so the
laptop and the cloud turn the same Yahoo answers into the same bars.
"""
from __future__ import annotations

import contextlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from trader import serve
from trader.serve import make_server

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "yahoo_chart_cases.json").read_text("utf-8"))
CASES = FIXTURE["charts"]


def case(part):
    return next(c for c in CASES if part in c["name"])


NVDA_1M = case("1m, Nasdaq")
SAP_1M = case("1m, Xetra")
EURUSD = case("currencies are real time")
GOLD = case("COMEX gold")
OVERFLOW = case("numbers past float range")
NOT_FOUND = case("unknown symbol")
BY_SYMBOL = {"NVDA": NVDA_1M, "SAP.DE": SAP_1M, "EURUSD=X": EURUSD, "GC=F": GOLD, "BAD": OVERFLOW}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """No test may write into the owner's var/ or pop a dialog."""
    monkeypatch.setattr(serve.config, "VAR", tmp_path / "config-var")
    monkeypatch.setenv("TRADER_NO_DIALOG", "1")


class Upstream:
    """A fake Yahoo for the server: records (symbol, interval, range) and answers from `answer`."""

    def __init__(self, answer=None):
        self.calls = []
        self.answer = answer or (lambda symbol, interval, range_: BY_SYMBOL.get(symbol, NOT_FOUND)["payload"])
        self.lock = threading.Lock()

    def __call__(self, symbol, interval, range_):
        with self.lock:
            self.calls.append((symbol, interval, range_))
        out = self.answer(symbol, interval, range_)
        if isinstance(out, BaseException):
            raise out
        return out


@contextlib.contextmanager
def running(tmp_path, upstream, clock=None):
    web = tmp_path / "web"
    web.mkdir(exist_ok=True)
    (web / "index.html").write_text("<!doctype html><title>T</title>", "utf-8")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    kb = tmp_path / "kb"
    kb.mkdir(exist_ok=True)
    var = tmp_path / "var"
    var.mkdir(exist_ok=True)
    srv = make_server(0, web, data, kb, var, quote_fetch=upstream, quote_clock=clock)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", var
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(10)


def get(base, path):
    """(status, headers, parsed JSON) for success and for HTTP errors alike."""
    try:
        with urllib.request.urlopen(base + path, timeout=30) as r:
            return r.status, r.headers, json.loads(r.read())
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers, json.loads(e.read())


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


# ---- the shared normalization ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("c", [c for c in CASES if not c.get("error")], ids=lambda c: c["name"][:60])
def test_normalize_matches_the_shared_fixture(c):
    assert serve.normalize_chart(c["payload"], c["interval"], c["range"]) == c["expect"]


def test_normalize_refuses_yahoos_error_object():
    with pytest.raises(serve.QuoteUnavailable):
        serve.normalize_chart(NOT_FOUND["payload"], "1m", "1d")


@pytest.mark.parametrize("d", FIXTURE["delays"], ids=lambda d: json.dumps(d["meta"]))
def test_delay_matches_the_shared_fixture(d):
    assert serve.delay_minutes(d["meta"]) == d["delayed_min"]


@pytest.mark.parametrize("bad", [None, 7, "x", [], {}, {"chart": None}, {"chart": {"result": []}}, {"chart": {"result": [None]}},
                                 {"chart": {"result": [{"meta": {}}], "error": {"code": "x"}}}, {"chart": {"result": "x"}},
                                 {"chart": {"result": [{"meta": {}, "timestamp": [], "indicators": {"quote": [{}]}}]}}])
def test_normalize_refuses_malformed_answers(bad):
    with pytest.raises(serve.QuoteUnavailable):
        serve.normalize_chart(bad, "1m", "1d")


def test_normalize_skips_odd_values_like_the_js():
    """The same payload as the node test "odd values are skipped": both sides must agree."""
    payload = {"chart": {"result": [{
        "meta": {"exchangeName": "NMS", "regularMarketPrice": 12},
        "timestamp": [600, "660", 720, 780, 840, 900, 600, None],
        "indicators": {"quote": [{
            "open": [10, 10, None, 11, 12, "x", 1, 1],
            "high": [9, 10, 11, None, 13, 14, 1, 1],
            "low": [11, 10, 10, 10, None, 13, 1, 1],
            "close": [10.5, 10, 10.5, 11.5, 12.5, 13.5, 1, 1],
            "volume": [-5, 10, None, 7.4, "9", 2, 1, 1],
        }]},
    }]}}
    copy = json.loads(json.dumps(payload))
    n = serve.normalize_chart(payload, "1m", "1d")
    assert payload == copy
    assert n["t"] == [600, 720, 780, 840, 900]
    assert n["o"] == [10, 10.5, 11, 12, 13.5]
    assert n["h"] == [10.5, 11, 11.5, 13, 14]
    assert n["l"] == [10, 10, 10, 12, 13]
    assert n["c"] == [10.5, 10.5, 11.5, 12.5, 13.5]
    assert n["v"] == [0, 0, 7, 0, 2]
    assert (n["last"], n["last_t"], n["ch_pct"], n["delayed_min"]) == (12, 900, None, 0)


def test_normalize_booleans_are_not_numbers():
    """Python's True is an int; JSON true is no price, time or volume (the JS side never sees it as a number)."""
    payload = {"chart": {"result": [{
        "meta": {"exchangeName": "NMS", "regularMarketPrice": True, "regularMarketTime": True, "gmtoffset": True},
        "timestamp": [600, True, 720],
        "indicators": {"quote": [{"open": [True, 1, 2], "high": [1, 1, 2], "low": [1, 1, 2], "close": [1, True, 2],
                                  "volume": [True, 1, 3]}]},
    }]}}
    n = serve.normalize_chart(payload, "1m", "1d")
    assert n["t"] == [600, 720]
    assert n["o"] == [1, 2]
    assert n["v"] == [0, 3]
    assert (n["last"], n["last_t"]) == (2, 720)


def test_normalize_keeps_the_400_most_recent_bars():
    ts = [1_796_688_000 + i * 60 for i in range(1000)]
    col = [100 + i / 100 for i in range(1000)]
    n = serve.normalize_chart({"chart": {"result": [{"meta": {"exchangeName": "CCC"}, "timestamp": ts, "indicators": {
        "quote": [{"open": col, "high": col, "low": col, "close": col, "volume": col}]}}]}}, "1m", "1d")
    assert len(n["t"]) == len(n["c"]) == 400
    assert (n["t"][0], n["t"][-1]) == (ts[600], ts[999])
    assert n["last"] == 109.99


def test_seven_significant_digits_round_half_up_like_javascript():
    """JS toPrecision(7) rounds a tie away from zero; Python's own formatting would round it to even."""
    assert serve._sig7(12345.625) == 12345.63      # exactly representable: a true tie at 7 digits
    assert serve._sig7(-12345.625) == -12345.63
    assert serve._sig7(130.85000610351562) == 130.85
    assert serve._sig7(46676.71875) == 46676.72
    assert serve._sig7(0.023456789) == 0.02345679


def test_messages_are_the_clouds_with_comma_below_letters():
    """The laptop answers in the same words as functions-lib/quote.js, with ș and ț (never the cedilla forms)."""
    js = (Path(__file__).resolve().parents[2] / "functions-lib" / "quote.js").read_text("utf-8")
    js = js.replace("${MAX_SYMBOLS}", str(serve.QUOTE_MAX_SYMBOLS))
    cedilla = {chr(0x15E), chr(0x15F), chr(0x162), chr(0x163)}
    for key, text in serve.QUOTE_MSG.items():
        assert f'"{text}"' in js or f"`{text}`" in js, key
        assert not set(text) & cedilla, key


# ---- GET /api/quote --------------------------------------------------------------------------------------------------

def test_quote_returns_the_normalized_chart(tmp_path):
    up = Upstream()
    with running(tmp_path, up) as (base, _):
        status, headers, body = get(base, "/api/quote?s=NVDA&i=1m")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Type"] == "application/json"
    assert body == NVDA_1M["expect"]
    assert up.calls == [("NVDA", "1m", "1d")]


def test_every_interval_asks_for_its_own_range(tmp_path):
    up = Upstream()
    with running(tmp_path, up) as (base, _):
        for interval in ("1m", "5m", "15m", "1d", "1wk"):
            assert get(base, f"/api/quote?s=NVDA&i={interval}")[0] == 200
    assert up.calls == [("NVDA", "1m", "1d"), ("NVDA", "5m", "5d"), ("NVDA", "15m", "1mo"), ("NVDA", "1d", "1y"),
                        ("NVDA", "1wk", "5y")]


@pytest.mark.parametrize("path, message", [
    ("/api/quote", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=&i=1m", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=nvda&i=1m", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=NVDA%0A&i=1m", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=NVDA%2F..%2Fx&i=1m", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=" + "A" * 21 + "&i=1m", serve.QUOTE_MSG["symbol"]),
    ("/api/quote?s=NVDA", serve.QUOTE_MSG["interval"]),
    ("/api/quote?s=NVDA&i=2m", serve.QUOTE_MSG["interval"]),
    ("/api/quote?s=NVDA&i=1M", serve.QUOTE_MSG["interval"]),
])
def test_quote_validation_is_a_romanian_400_without_calling_yahoo(tmp_path, path, message):
    up = Upstream()
    with running(tmp_path, up) as (base, _):
        status, _, body = get(base, path)
    assert (status, body) == (400, {"error": message})
    assert up.calls == []


def test_universe_spellings_are_accepted(tmp_path):
    up = Upstream(lambda *_: GOLD["payload"])
    with running(tmp_path, up) as (base, _):
        for symbol in ("BRK-B", "SAP.DE", "VOLV-B.ST", "4GLD.DE", "^GSPC", "^STOXX50E", "DX-Y.NYB", "GC=F", "EURUSD=X", "BTC-USD"):
            q = urllib.parse.quote(symbol, safe="")
            assert get(base, f"/api/quote?s={q}&i=1d")[0] == 200, symbol
    assert [c[0] for c in up.calls][-1] == "BTC-USD"


@pytest.mark.parametrize("answer", [
    OSError("network down SECRET-UPSTREAM-TEXT"),
    TimeoutError("SECRET-UPSTREAM-TEXT"),
    serve.QuoteUnavailable("HTTP 429 SECRET-UPSTREAM-TEXT"),
    ValueError("not JSON SECRET-UPSTREAM-TEXT"),
    {"chart": {"result": None, "error": {"code": "Not Found", "description": "SECRET-UPSTREAM-TEXT"}}},
    "<html>SECRET-UPSTREAM-TEXT</html>",
    {},
])
def test_yahoo_failures_are_a_romanian_503_without_the_upstream_text(tmp_path, answer):
    up = Upstream(lambda *_: answer)
    with running(tmp_path, up) as (base, var):
        status, _, body = get(base, "/api/quote?s=NVDA&i=1m")
        assert (status, body) == (503, {"error": serve.QUOTE_MSG["down"]})
        # not cached: the next request asks again
        get(base, "/api/quote?s=NVDA&i=1m")
    assert len(up.calls) == 2
    assert "quote NVDA 1m" in (var / "serve.log").read_text("utf-8")      # the reason stays in the log


def test_quote_is_cached_for_60_seconds_per_symbol_and_interval(tmp_path):
    up = Upstream()
    clock = Clock()
    with running(tmp_path, up, clock) as (base, _):
        first = get(base, "/api/quote?s=NVDA&i=1m")[2]
        clock.now += 59.9
        assert get(base, "/api/quote?s=NVDA&i=1m")[2] == first
        assert len(up.calls) == 1
        get(base, "/api/quote?s=NVDA&i=5m")
        get(base, "/api/quote?s=SAP.DE&i=1m")
        assert len(up.calls) == 3
        clock.now += 0.2                                 # 60,1 s after the first answer
        get(base, "/api/quote?s=NVDA&i=1m")
        assert len(up.calls) == 4


def test_the_cache_holds_a_bounded_number_of_answers():
    up = Upstream(lambda *_: GOLD["payload"])
    quotes = serve._Quotes(fetch=up, clock=Clock(), max_entries=3)
    for symbol in ("A", "B", "C", "D"):
        quotes.chart(symbol, "1d", "1d")
    quotes.chart("A", "1d", "1d")                        # the oldest entry went: asked again
    quotes.chart("D", "1d", "1d")                        # still there
    assert [c[0] for c in up.calls] == ["A", "B", "C", "D", "A"]


def test_api_quote_only_answers_get(tmp_path):
    with running(tmp_path, Upstream()) as (base, _):
        req = urllib.request.Request(base + "/api/quote?s=NVDA&i=1m", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        e.value.close()
    assert e.value.code == 405


# ---- GET /api/quotes -------------------------------------------------------------------------------------------------

def test_quotes_answer_each_symbol_in_the_order_asked(tmp_path):
    up = Upstream()
    with running(tmp_path, up) as (base, _):
        status, headers, body = get(base, "/api/quotes?s=GC%3DF,EURUSD%3DX")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert list(body) == ["GC=F", "EURUSD=X"]
    assert body == {"GC=F": GOLD["summary"], "EURUSD=X": EURUSD["summary"]}
    assert sorted(up.calls) == [("EURUSD=X", "1d", "1d"), ("GC=F", "1d", "1d")]


def test_quotes_ask_duplicates_once_and_validate(tmp_path):
    up = Upstream()
    twenty = ",".join(f"S{i}" for i in range(20))
    with running(tmp_path, up) as (base, _):
        assert list(get(base, "/api/quotes?s=GC%3DF,GC%3DF,,GC%3DF")[2]) == ["GC=F"]
        assert len(up.calls) == 1
        for path, message in [("/api/quotes", "symbol"), ("/api/quotes?s=", "symbol"), ("/api/quotes?s=,", "symbol"),
                              ("/api/quotes?s=NVDA,nvda", "symbol"), (f"/api/quotes?s={twenty},S20", "too_many")]:
            assert get(base, path)[:3:2] == (400, {"error": serve.QUOTE_MSG[message]}), path
        assert len(up.calls) == 1
        assert get(base, f"/api/quotes?s={twenty}")[0] == 503       # twenty is allowed; none of them exists here
    assert len(up.calls) == 21


def test_quotes_leave_out_a_symbol_that_fails_and_503_when_all_do(tmp_path):
    def answer(symbol, interval, range_):
        return OSError("boom") if symbol == "NVDA" else BY_SYMBOL[symbol]["payload"]

    with running(tmp_path, Upstream(answer)) as (base, _):
        assert get(base, "/api/quotes?s=NVDA,GC%3DF")[2] == {"GC=F": GOLD["summary"]}
    with running(tmp_path, Upstream(lambda *_: OSError("SECRET-UPSTREAM-TEXT"))) as (base, _):
        status, _, body = get(base, "/api/quotes?s=NVDA,AAPL")
    assert (status, body) == (503, {"error": serve.QUOTE_MSG["down"]})


def test_quotes_ask_every_symbol_at_once():
    """Like the cloud's Promise.all: 20 slow symbols take one call's time, not four waves of six (which, at Yahoo's
    10 s each, would outlast the app's 15 s and show „Ești offline”)."""
    def slow(symbol, interval, range_):
        time.sleep(0.4)
        return GOLD["payload"]

    quotes = serve._Quotes(fetch=slow, clock=Clock())
    started = time.monotonic()
    ok, failed = quotes.summaries([f"S{i}" for i in range(20)])
    assert time.monotonic() - started < 1.2                  # four waves of six: 1,6 s
    assert (len(ok), failed) == (20, {})


def test_quotes_have_one_deadline_for_the_whole_batch():
    """A call still running at the deadline counts as failed; the others answer, in the order asked."""
    release = threading.Event()

    def answer(symbol, interval, range_):
        if symbol == "HANG":
            release.wait(5)
        return BY_SYMBOL.get(symbol, GOLD)["payload"]

    quotes = serve._Quotes(fetch=answer, clock=Clock())
    started = time.monotonic()
    try:
        ok, failed = quotes.summaries(["GC=F", "HANG", "EURUSD=X"], deadline=0.3)
    finally:
        release.set()
    assert time.monotonic() - started < 1.5
    assert ok == {"GC=F": GOLD["summary"], "EURUSD=X": EURUSD["summary"]}
    assert list(ok) == ["GC=F", "EURUSD=X"]
    assert list(failed) == ["HANG"]
    assert serve.QUOTE_TIMEOUT == 10.0                       # the default deadline: one call's timeout


def test_numbers_past_float_range_are_answered_like_the_cloud(tmp_path):
    """Python reads a 401-digit JSON number as an int that float() refuses; JavaScript reads Infinity. Both drop it."""
    up = Upstream()
    with running(tmp_path, up) as (base, _):
        assert get(base, "/api/quote?s=BAD&i=1m")[::2] == (200, OVERFLOW["expect"])
        assert get(base, "/api/quotes?s=GC%3DF,BAD")[::2] == (200, {"GC=F": GOLD["summary"], "BAD": OVERFLOW["summary"]})


def test_an_answer_that_breaks_the_normalization_is_a_503_and_spares_the_other_symbols(tmp_path, monkeypatch):
    """Whatever goes wrong with one Yahoo answer is that symbol's 503, never a 500 for the whole list."""
    real = serve.normalize_chart

    def breaking(payload, interval, range_):
        if payload.get("marker") == "BAD":
            raise OverflowError("cannot convert float infinity to integer")
        return real(payload, interval, range_)

    monkeypatch.setattr(serve, "normalize_chart", breaking)
    up = Upstream(lambda symbol, *_: {"marker": "BAD"} if symbol == "BAD" else BY_SYMBOL[symbol]["payload"])
    with running(tmp_path, up) as (base, var):
        assert get(base, "/api/quote?s=BAD&i=1m")[::2] == (503, {"error": serve.QUOTE_MSG["down"]})
        assert get(base, "/api/quotes?s=GC%3DF,BAD")[::2] == (200, {"GC=F": GOLD["summary"]})
        assert get(base, "/api/quotes?s=BAD")[::2] == (503, {"error": serve.QUOTE_MSG["down"]})
    log = (var / "serve.log").read_text("utf-8")
    assert "quote BAD 1m: OverflowError" in log and "quote BAD 1d: OverflowError" in log
    assert "Traceback" not in log


def test_quotes_use_the_same_60_second_cache(tmp_path):
    up = Upstream()
    clock = Clock()
    with running(tmp_path, up, clock) as (base, _):
        get(base, "/api/quotes?s=GC%3DF,EURUSD%3DX")
        clock.now += 30
        get(base, "/api/quotes?s=EURUSD%3DX,GC%3DF")
        assert len(up.calls) == 2
        clock.now += 31
        get(base, "/api/quotes?s=GC%3DF")
        assert len(up.calls) == 3


# ---- the real fetcher, against a local stand-in for Yahoo -------------------------------------------------------------

class _FakeYahoo(BaseHTTPRequestHandler):
    seen: list = []
    mode = "ok"

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("User-Agent"), self.headers.get("Accept")))
        if self.mode == "trickle":
            # headers at once, then a byte every 0,15 s: each read is quick, only the whole answer is slow
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "20")
            self.end_headers()
            try:
                for _ in range(20):
                    self.wfile.write(b" ")
                    time.sleep(0.15)
            except OSError:
                pass
            return
        if self.mode == "slow":
            time.sleep(1.5)
        if self.mode == "429":
            body = b"<html>rate limited</html>"
            self.send_response(429)
        elif self.mode == "big":
            body = b'{"chart": "' + b"x" * (serve._QUOTE_MAX_BYTES + 10) + b'"}'
            self.send_response(200)
        else:
            body = json.dumps(NVDA_1M["payload"]).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


@pytest.fixture
def fake_yahoo(monkeypatch):
    _FakeYahoo.seen = []
    _FakeYahoo.mode = "ok"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeYahoo)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setattr(serve, "YAHOO_CHART", f"http://127.0.0.1:{srv.server_address[1]}/v8/finance/chart/")
    yield _FakeYahoo
    srv.shutdown()
    srv.server_close()
    t.join(10)


def test_the_yahoo_url_is_the_chart_api_with_the_symbol_encoded():
    assert serve.yahoo_chart_url("^GSPC", "15m", "1mo") == \
        "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?interval=15m&range=1mo"
    assert serve.yahoo_chart_url("GC=F", "1d", "1d") == "https://query1.finance.yahoo.com/v8/finance/chart/GC%3DF?interval=1d&range=1d"


def test_the_fetcher_sends_a_browser_user_agent_and_parses_the_answer(fake_yahoo):
    payload = serve.fetch_yahoo_chart("^GSPC", "1m", "1d")
    assert payload == NVDA_1M["payload"]
    path, agent, accept = fake_yahoo.seen[0]
    assert path == "/v8/finance/chart/%5EGSPC?interval=1m&range=1d"
    assert agent.startswith("Mozilla/5.0 ") and "Chrome/" in agent      # a bare client gets 429 from Yahoo
    assert accept == "application/json"


def test_an_http_error_from_yahoo_is_unavailable(fake_yahoo):
    fake_yahoo.mode = "429"
    with pytest.raises(serve.QuoteUnavailable):
        serve.fetch_yahoo_chart("NVDA", "1m", "1d")


def test_an_oversize_answer_is_unavailable(fake_yahoo):
    fake_yahoo.mode = "big"
    with pytest.raises(serve.QuoteUnavailable):
        serve.fetch_yahoo_chart("NVDA", "1m", "1d")


def test_yahoo_gets_the_timeout_for_the_whole_answer(fake_yahoo):
    fake_yahoo.mode = "slow"
    started = time.monotonic()
    with pytest.raises(serve.QuoteUnavailable):
        serve.fetch_yahoo_chart("NVDA", "1m", "1d", timeout=0.4)
    assert time.monotonic() - started < 1.2


def test_a_reply_that_trickles_in_is_cut_off_at_the_timeout(fake_yahoo):
    """urllib's timeout covers each read, and a byte every 0,15 s never trips it: the whole answer gets `timeout`."""
    fake_yahoo.mode = "trickle"
    started = time.monotonic()
    with pytest.raises(serve.QuoteUnavailable):
        serve.fetch_yahoo_chart("NVDA", "1m", "1d", timeout=0.5)
    assert time.monotonic() - started < 1.2                  # the whole reply would take 3 s


def test_the_default_timeout_is_ten_seconds():
    assert serve.QUOTE_TIMEOUT == 10.0
    assert serve.QUOTE_TTL == 60.0
    assert (serve.QUOTE_MAX_BARS, serve.QUOTE_MAX_SYMBOLS) == (400, 20)
