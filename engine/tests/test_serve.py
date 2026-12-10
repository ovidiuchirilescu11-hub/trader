import contextlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import require_node

from trader import fsutil, output, serve
from trader.serve import make_server


@pytest.fixture
def server(tmp_path):
    web = tmp_path / "web"; web.mkdir(); (web / "index.html").write_text("<!doctype html><title>T</title>", "utf-8")
    data = tmp_path / "data"; (data / "inst").mkdir(parents=True)
    (data / "latest.json").write_text('{"schema":1}', "utf-8")
    kb = tmp_path / "kb"; kb.mkdir(); (kb / "ui.json").write_text('{"x":1}', "utf-8")
    var = tmp_path / "var"; (var / "kv").mkdir(parents=True)
    srv = make_server(0, web, data, kb, var)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", var
    srv.shutdown()
    srv.server_close()


@contextlib.contextmanager
def http_error():
    """Expect urllib to raise HTTPError; hand it out like pytest.raises does and close it afterwards.

    An HTTPError is the reply itself and holds its connection open until it is closed ("-W error" turns the
    ResourceWarning for one that was merely dropped into a failure of whichever test happens to be running at the time).
    """
    with pytest.raises(urllib.error.HTTPError) as e:
        yield e
    e.value.close()


def get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        e.close()               # nothing here reads an error's body
        raise


def test_static_and_data(server):
    base, _ = server
    s, h, body = get(base + "/")
    assert s == 200 and b"<title>T</title>" in body
    s, h, body = get(base + "/data/latest.json")
    assert json.loads(body)["schema"] == 1 and "no-cache" in h["Cache-Control"]
    s, h, body = get(base + "/data/kb/ui.json")
    assert json.loads(body) == {"x": 1}


def test_the_deep_jobs_kb_exports_are_served_next_to_the_knowledge_files(server):
    """registry.json and stats.json exist only where the deep job writes them, in the data folder's kb/ (with its
    copy of the knowledge files): Învață reads them from /data/kb/ as on the site. A knowledge file is still served
    from the knowledge folder, current with the code even when the last scan's copy is older."""
    base, var = server
    data = var.parent / "data"
    output.write_kb(data, {"macd_up": {"stock_us": {"n": 40, "n_thin": 12, "win": 0.6, "base": 0.5, "edge": 0.1,
                                                    "label": "credibil"}}})
    (data / "kb" / "ui.json").write_text('{"x":"the copy of the last scan"}', "utf-8")
    registry = json.loads(get(base + "/data/kb/registry.json")[2])
    assert registry == output.registry_export()
    assert json.loads(get(base + "/data/kb/stats.json")[2])["macd_up"]["stock_us"]["label"] == "credibil"
    assert json.loads(get(base + "/data/kb/ui.json")[2]) == {"x": 1}
    with http_error() as e:
        get(base + "/data/kb/nowhere.json")
    assert e.value.code == 404


def test_path_traversal_blocked(server):
    base, _ = server
    with http_error() as e:
        get(base + "/data/../../secret.txt")
    assert e.value.code == 404


def test_state_roundtrip_and_validation(server):
    base, var = server
    s, _, body = get(base + "/api/state")
    assert json.loads(body)["settings"]["risk_pct"] == 1.0
    doc = {"v": 1, "settings": {"account": 2000, "currency": "RON", "risk_pct": 0.5}, "positions": [], "stars": ["NVDA"]}
    req = urllib.request.Request(base + "/api/state", data=json.dumps(doc).encode(), method="PUT",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        stored = json.loads(r.read())
    # The plan read the stored document out of this reply. Since the cloud-parity change the reply is
    # {"ok": true, "updated_at": ...}, and the stored document is read back with a GET.
    assert stored["ok"] is True and "updated_at" in stored
    assert json.loads(get(base + "/api/state")[2])["settings"]["account"] == 2000
    assert json.loads((var / STATE).read_text("utf-8"))["stars"] == ["NVDA"]
    bad = urllib.request.Request(base + "/api/state", data=b'{"evil":1}', method="PUT")
    with http_error() as e:
        urllib.request.urlopen(bad)
    assert e.value.code == 400


def test_live_default(server):
    base, _ = server
    s, _, body = get(base + "/api/live")
    assert json.loads(body)["radar"] == []


# ---------------------------------------------------------------------------------------------------------------------
# Everything below goes beyond the plan's four tests.
# ---------------------------------------------------------------------------------------------------------------------

DEFAULT_STATE = {
    "v": 1,
    "settings": {"account": 1000, "currency": "EUR", "risk_pct": 1.0,
                 "alerts": {"telegram": True, "quiet_from": "00:00", "quiet_to": "07:00",
                            "types": ["entry", "stop", "target", "move", "news", "event", "trend"]}},
    "positions": [], "stars": [], "updated_at": None,
}
DEFAULT_LIVE = {"schema": 1, "radar": [], "market": [], "news": [], "calendar": [], "earnings": [], "mood": {}, "meta": {}}
POSITION = {"id": "p1", "symbol": "ASML.AS", "entry": 1180.0, "qty": 0.5, "date": "2026-12-01", "stop": None}
SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                    "Content-Security-Policy": "frame-ancestors 'none'"}
OLD, NEW = "0ld0ld0ld0ld", "5ame5ame5ame"
STATE = Path("kv") / "state__owner.json"          # where /api/state keeps the owner's state (key state:owner)
BUNDLE = Path("kv") / "live__bundle.json"         # what /api/live and /api/intra serve (key live:bundle)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """No test may write into the owner's var/, pop a dialog, or start the real deep scan (it downloads market data)."""
    monkeypatch.setattr(serve.config, "VAR", tmp_path / "config-var")
    monkeypatch.setenv("TRADER_NO_DIALOG", "1")
    monkeypatch.setattr(serve, "_scan_command", lambda data_dir: [sys.executable, "-c", "raise SystemExit('a test started the real deep scan')"])


def raw(base, target, method="GET", body=None, headers=None):
    """Send the request-target exactly as written (urllib and friends may normalise '..' away).

    Returns (status, response, body).
    """
    host, _, port = base.removeprefix("http://").partition(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        conn.request(method, target, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, r, r.read()
    finally:
        conn.close()


def send(base, path, method, payload=None, raw_body=None, headers=None):
    """urllib request that returns (status, parsed JSON) for success and for HTTP errors alike."""
    data = raw_body if raw_body is not None else (None if payload is None else json.dumps(payload).encode())
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        with e:                 # an error is the reply and holds its connection until it is closed
            return e.code, json.loads(e.read())


def state_doc(**changes):
    doc = {"v": 1, "settings": {"account": 2000, "currency": "RON", "risk_pct": 0.5}, "positions": [dict(POSITION)], "stars": ["NVDA", "GC=F"]}
    doc.update(changes)
    return doc


def put(base, doc=None, base_stamp=None, raw_body=None):
    """PUT /api/state, optionally with the X-Base-Updated-At header. Returns (status, parsed reply)."""
    headers = {"X-Base-Updated-At": base_stamp} if base_stamp is not None else None
    return send(base, "/api/state", "PUT", payload=doc, raw_body=raw_body, headers=headers)


def raw_request(port, head: bytes) -> bytes:
    """Send hand-written request bytes (for things http.client will not let us do) and read the whole reply."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
        conn.sendall(head)
        reply = b""
        while chunk := conn.recv(65536):
            reply += chunk
    return reply


def wait_scan_idle(base, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, status = send(base, "/api/scan", "GET")
        if not status["running"]:
            return status
        time.sleep(0.02)
    raise AssertionError("the scan never finished")


def free_ports(n):
    """n different ports that nothing is using right now."""
    socks = [socket.socket() for _ in range(n)]
    try:
        for s in socks:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def listening(port):
    """True when something accepts connections on 127.0.0.1:port.

    Not serve._port_busy: that binds the port for a moment, and a server that tries to bind it in that very moment fails
    (measured: about one start in a hundred when polled every 50 ms, which made the launch tests fail now and then). The
    short timeout keeps a port with nothing on it cheap: Windows takes about 2 s to refuse a connection.
    """
    with socket.socket() as s:
        s.settimeout(0.1)
        try:
            s.connect(("127.0.0.1", port))
        except OSError:
            return False
    return True


def wait_up(port, timeout=15.0):
    """The ping answer once a TRADER is up on the port."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if listening(port):
            info = serve.ping(port)
            if info:
                return info
        time.sleep(0.05)
    log = serve.config.VAR / "serve.log"
    says = log.read_text("utf-8", errors="replace")[-1500:] if log.exists() else "(there is no serve.log)"
    raise AssertionError(f"no TRADER came up on port {port}; serve.log says:\n{says}")


class Running:
    """A server running on a thread the way main() runs it: its socket is closed when serve_forever returns."""

    def __init__(self, srv):
        self.srv, self.port = srv, srv.server_address[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        with self.srv:
            self.srv.serve_forever()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.srv.shutdown()
        self.thread.join(10)


class Foreign:
    """Some other program's listener: 'silent' accepts connections and never answers; the others answer HTTP."""

    BODIES = {
        "html": b"<html><body>Not found</body></html>",
        "other-app": b'{"app": "otherapp", "version": "1"}',
        "no-version": b'{"app": "trader"}',
        "version-not-text": b'{"app": "trader", "version": 3}',
        "not-an-object": b'["trader", "0123456789ab"]',
        "stubborn-trader": b'{"app": "trader", "version": "0ld0ld0ld0ld"}',      # says it is TRADER, ignores shutdown
    }

    def __init__(self, kind):
        self.httpd = None
        self.requests = []          # (method, path) of everything it was asked: what did TRADER say to a stranger?
        if kind == "silent":
            self.sock = socket.socket()
            self.sock.bind(("127.0.0.1", 0))
            self.sock.listen(5)
            self.port = self.sock.getsockname()[1]
            return
        body, requests = self.BODIES[kind], self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.command, self.path))
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
        else:
            self.sock.close()


class Site:
    """Folders to serve from, and servers, foreign listeners and launches built on them."""

    def __init__(self, root, make):
        self._make = make
        self.web, self.data, self.kb, self.var = (root / name for name in ("web", "data", "kb", "var"))
        for folder in (self.web, self.data, self.kb, self.var):
            folder.mkdir(parents=True)
        (self.web / "index.html").write_text("<!doctype html><title>T</title>", "utf-8")
        self.running, self.foreign = [], []

    def server(self, port=0, version=OLD):
        return self._make(port, self.web, self.data, self.kb, self.var, version=version)

    def start(self, port=0, version=OLD):
        r = Running(self.server(port, version))
        self.running.append(r)
        return r

    def listener(self, kind):
        f = Foreign(kind)
        self.foreign.append(f)
        return f

    def close(self):
        for r in self.running:
            r.stop()
        for f in self.foreign:
            f.close()


@pytest.fixture
def site(tmp_path, monkeypatch):
    s = Site(tmp_path / "site", serve.make_server)
    real = serve.make_server
    monkeypatch.setattr(serve, "make_server", lambda port=0, **kw: real(port, s.web, s.data, s.kb, s.var, **kw))
    monkeypatch.setattr(serve, "_PING_TIMEOUT", 0.4)
    monkeypatch.setattr(serve, "_STOP_WAIT", 3.0)
    yield s
    s.close()


# ---- static files, data and path safety -----------------------------------------------------------------------------

@pytest.mark.parametrize("target", [
    "/data/%2e%2e/%2e%2e/secret.txt",       # encoded '..' twice, as in the plan's note
    "/data/%2e%2e/secret.txt",              # these next ones land on a file that really exists, so only the guard stops them
    "/data/../secret.txt",
    "/data/..%2fsecret.txt",
    "/data/..%5csecret.txt",
    "/data/%2e%2e%5csecret.txt",
    "/data/kb/%2e%2e/secret.txt",
    "/%2e%2e/secret.txt",
    "/../secret.txt",
    "/data/C:/Windows/win.ini",             # drive letters replace the base directory when joined on Windows
    "/C:/Windows/win.ini",
    "/data/%2fWindows/win.ini",
    "/data/%00.json",
    "/data/%c0%ae%c0%ae/secret.txt",        # overlong UTF-8 for '..'
    "/%ZZ", "/" + "a" * 300,
])
def test_encoded_traversal_and_odd_paths_are_404(server, target):
    base, var = server
    (var.parent / "secret.txt").write_text("top secret", "utf-8")     # sits next to web/, data/, kb/ and var/
    assert raw(base, "/data/latest.json")[0] == 200                   # the server works, so the 404 below is the guard
    status, _, body = raw(base, target)
    assert status == 404 and b"top secret" not in body


UNSAFE_PARTS = [
    # NTFS alternate data streams and the '::$DATA' spelling of the main stream
    "/ghid.pdf:Zone.Identifier", "/ghid.pdf::$DATA", "/app.js:hidden", "/app.js::$DATA",
    "/data/latest.json:stream", "/data/kb/ui.json::$DATA", "/dev/index.html:x",
    # Windows trims trailing dots and spaces, so these would name real files
    "/index.html.", "/index.html..", "/index.html%20", "/index.html%20%20", "/index.html.%20", "/app.js.",
    "/data/latest.json.", "/data/kb/ui.json%20", "/dev./index.html", "/dev%20/index.html",
    # device names, with or without an extension
    "/nul", "/NUL", "/nul.txt", "/con", "/con.json", "/aux", "/AUX.pdf", "/prn", "/com1", "/COM9.js", "/lpt1",
    "/lpt9.txt", "/com0", "/conin$", "/CONOUT$", "/nul.tar.gz", "/nul%20.txt", "/COM%C2%B9", "/data/nul",
    "/data/kb/prn.json", "/dev/aux",
    # control characters
    "/a%01b", "/%1f", "/%7f", "/line%0Abreak", "/tab%09", "/index%0d.html", "/%c2%85",
    # '.' and '..' as a segment
    "/%2e", "/%2e%2e", "/dev/%2e", "/dev/%2e%2e/app.js",
]


@pytest.mark.parametrize("target", UNSAFE_PARTS)
def test_unsafe_path_segments_are_404(server, target):
    base, var = server
    web = var.parent / "web"
    (web / "ghid.pdf").write_bytes(b"%PDF-1.4 fake")
    (web / "app.js").write_text("export const x = 1;", "utf-8")
    (web / "dev").mkdir()
    (web / "dev" / "index.html").write_text("<p>dev</p>", "utf-8")
    if os.name == "nt":                     # real NTFS streams, so that an unguarded server would hand them out
        for name, content in (("app.js:hidden", "ads-secret"), ("ghid.pdf:Zone.Identifier", "ads-secret")):
            with contextlib.suppress(OSError):
                (web / name.split(":")[0]).with_name(name).write_text(content, "utf-8")
    status, _, body = raw(base, target)
    assert status == 404 and b"ads-secret" not in body


@pytest.mark.parametrize("part", [
    # a drive letter or an NTFS stream
    "a:b", "ghid.pdf:Zone.Identifier", "ghid.pdf::$DATA", "C:", ":x",
    # a name Windows would trim, and the dot segments
    "index.html.", "index.html ", "index.html.. ", "dir.", "x ", ".", "..",
    # control characters: C0, DEL and C1
    "a\x00b", "a\x01b", "a\x1fb", "\x7f", "a\x85b", "tab\there", "new\nline", "cr\rx",
    # devices, in any case, with an extension, with a space before it, and the superscript digits
    "nul", "NUL", "Nul.txt", "con", "CON.json", "prn", "aux", "AUX.tar.gz", "com1", "COM9.js", "com0", "lpt1",
    "LPT9.txt", "conin$", "CONOUT$", "COM¹", "lpt².txt", "nul .txt",
])
def test_the_segment_rule_itself_rejects(part):
    """The rule on its own, because on disk these names cannot be told apart from 'not found': no such file exists
    (Windows cannot even create most of them), so the 404 would come with or without the rule."""
    assert serve._bad_part(part) is True
    assert serve._path_parts("/ok/" + part) is None


@pytest.mark.parametrize("part", [
    "index.html", "my file.txt", "a.b.c.js", "console.js", "nullable.json", "com10.txt", "lpt.txt", "auxiliary.json",
    "prn_data.json", ".hidden", "ă-î-ș-ț.txt", "v2.0.1.json", "nul-ish.txt", "con-fig", "COM", "LPT", "x y", "x.y z", "a;b", "a%b",
])
def test_the_segment_rule_lets_ordinary_names_through(part):
    assert serve._bad_part(part) is False
    assert serve._path_parts("/ok/" + part) == ["ok", part]


def test_path_segments_are_split_on_both_slashes_and_empty_ones_are_dropped():
    assert serve._path_parts("/") == [] and serve._path_parts("") == []
    assert serve._path_parts("/a//b\\c/") == ["a", "b", "c"]
    assert serve._path_parts("/a/b\\nul") is None and serve._path_parts("\\\\server\\share\\x:y") is None


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot create a file name with a control character")
def test_a_file_with_a_control_character_in_its_name_is_not_served(server):
    base, var = server
    (var.parent / "web" / "a\x01b.txt").write_text("odd", "utf-8")
    (var.parent / "web" / "plain.txt").write_text("plain", "utf-8")
    assert get(base + "/plain.txt")[2] == b"plain"
    assert raw(base, "/a%01b.txt")[0] == 404


@pytest.mark.parametrize("name", [
    "my file.txt", "a.b.c.js", "console.js", "nullable.json", "com10.txt", "lpt.txt", "auxiliary.json", "prn_data.json",
    ".hidden.txt", "ă-î-ș-ț.txt", "v2.0.1.json", "data-2026.12.json", "nul-ish.txt",
])
def test_ordinary_file_names_are_still_served(server, name):
    base, var = server
    (var.parent / "web" / name).write_text("ok", "utf-8")
    assert get(base + "/" + urllib.request.quote(name))[2] == b"ok"


def test_a_link_out_of_the_web_folder_is_not_followed(server):
    base, var = server
    outside = var.parent / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret", "utf-8")
    link = var.parent / "web" / "j"
    if os.name == "nt":                     # a junction needs no administrator rights
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, text=True)
        if made.returncode != 0:
            pytest.skip("cannot create a junction here")
    else:
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:
            pytest.skip("cannot create a symlink here")
    try:
        status, _, body = raw(base, "/j/secret.txt")
        assert status == 404 and b"top secret" not in body
    finally:
        if os.path.islink(link):
            os.unlink(link)                 # a symlink (POSIX): removes the link itself
        else:
            os.rmdir(link)                  # a junction (Windows): removes the link itself, never what it points to


@pytest.mark.parametrize("name, ctype, text", [
    ("index.html", "text/html", True),
    ("app.js", "text/javascript", True),
    ("lib.mjs", "text/javascript", True),
    ("style.css", "text/css", True),
    ("notes.txt", "text/plain", True),
    ("manifest.webmanifest", "application/manifest+json", False),
    ("icon.svg", "image/svg+xml", False),
    ("data.json", "application/json", False),
    ("icon.png", "image/png", False),
    ("favicon.ico", "image/x-icon", False),
    ("guide.pdf", "application/pdf", False),
    ("blob.xyz", "application/octet-stream", False),
])
def test_static_mime_types(server, name, ctype, text):
    base, var = server
    (var.parent / "web" / name).write_bytes(b"x")
    status, headers, body = get(base + "/" + name)
    assert status == 200 and body == b"x"
    assert headers["Content-Type"].split(";")[0].strip() == ctype
    assert ("charset=utf-8" in headers["Content-Type"].lower()) is text


def test_nested_files_directory_index_query_and_percent_encoding(server):
    base, var = server
    web = var.parent / "web"
    (web / "dev").mkdir()
    (web / "dev" / "chart.html").write_text("<p>chart</p>", "utf-8")
    (web / "dev" / "index.html").write_text("<p>dev</p>", "utf-8")
    (web / "café.txt").write_text("ok", "utf-8")
    assert get(base + "/dev/chart.html")[2] == b"<p>chart</p>"
    assert get(base + "/dev/")[2] == b"<p>dev</p>"
    assert get(base + "/index.html?v=3")[0] == 200
    assert get(base + "/caf%C3%A9.txt")[2] == b"ok"


@pytest.mark.parametrize("target, location", [
    ("/dev", "/dev/"),
    ("/dev?x=1&y=2", "/dev/?x=1&y=2"),
    ("/%2fdev", "/dev/"),                       # '//dev' must never become a link to another host
    ("/%5cdev", "/dev/"),
    ("/data", "/data/"),
    ("/data/inst", "/data/inst/"),
    ("/data/kb", "/data/kb/"),
    ("/data/kb/sub", "/data/kb/sub/"),
    ("/my%20dir", "/my%20dir/"),
])
def test_a_folder_without_its_trailing_slash_is_redirected(server, target, location):
    base, var = server
    (var.parent / "web" / "dev").mkdir()
    (var.parent / "web" / "dev" / "index.html").write_text("<p>dev</p>", "utf-8")
    (var.parent / "web" / "my dir").mkdir()
    (var.parent / "kb" / "sub").mkdir()
    status, r, body = raw(base, target)
    assert status == 301 and r.getheader("Location") == location and body == b""
    assert not r.getheader("Location").startswith("//")
    status, r, body = raw(base, target, "HEAD")
    assert status == 301 and r.getheader("Location") == location
    if target == "/dev":
        assert get(base + location)[2] == b"<p>dev</p>"


def test_a_missing_folder_or_a_file_is_not_redirected(server):
    base, var = server
    (var.parent / "web" / "app.js").write_text("x", "utf-8")
    assert raw(base, "/nowhere")[0] == 404
    assert raw(base, "/app.js")[0] == 200
    assert raw(base, "/%2fevil.example")[0] == 404          # no folder of that name: nothing to redirect to


def test_unknown_routes_and_wrong_methods(server):
    base, _ = server
    status, _, body = raw(base, "/api/nope")
    assert status == 404 and json.loads(body)["error"]
    assert raw(base, "/nope.js")[0] == 404
    assert raw(base, "/data/inst/missing.json")[0] == 404
    status, r, _ = raw(base, "/api/login")
    assert status == 405 and "POST" in r.getheader("Allow")
    status, r, _ = raw(base, "/api/state", "POST")
    assert status == 405 and "PUT" in r.getheader("Allow")
    status, r, body = raw(base, "/api/shutdown")
    assert status == 405 and "POST" in r.getheader("Allow")
    assert raw(base, "/index.html", "PUT", body=b"x")[0] == 405


@pytest.mark.parametrize("method", ["OPTIONS", "DELETE", "PATCH"])
def test_other_methods_get_a_json_405_with_an_allow_header(server, method):
    base, _ = server
    status, r, body = raw(base, "/api/state", method)
    assert status == 405 and r.getheader("Content-Type") == "application/json" and r.getheader("Allow") == "GET, PUT"
    assert json.loads(body)["error"]
    status, r, body = raw(base, "/index.html", method)
    assert status == 405 and r.getheader("Allow") == "GET, HEAD"


def test_head_sends_headers_without_a_body(server):
    base, _ = server
    status, r, body = raw(base, "/index.html", "HEAD")
    assert status == 200 and body == b"" and int(r.getheader("Content-Length")) == len(b"<!doctype html><title>T</title>")
    status, r, body = raw(base, "/api/state", "HEAD")
    assert status == 200 and body == b"" and int(r.getheader("Content-Length")) > 0


def test_binds_to_loopback_only(tmp_path):
    srv = make_server(0, tmp_path, tmp_path, tmp_path, tmp_path)
    try:
        assert srv.server_address[0] == "127.0.0.1"
        assert srv.daemon_threads is True
    finally:
        srv.server_close()


def test_forty_clients_at_the_same_instant_all_get_in(server):
    """The service worker precaches in bursts. With the default listen backlog of 5, 7 of 40 simultaneous clients were
    refused (ECONNREFUSED) when this was measured on Windows."""
    base, _ = server
    barrier, results = threading.Barrier(40), []

    def client():
        barrier.wait()
        try:
            results.append(raw(base, "/index.html")[0])
        except OSError as exc:
            results.append(type(exc).__name__)

    threads = [threading.Thread(target=client) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert results == [200] * 40


def test_a_burst_that_arrives_before_the_server_accepts_anything_is_queued(tmp_path):
    """The same thing made deterministic: 40 clients connect and send their request while nobody is accepting yet.

    Only the listen backlog can hold them. (With a backlog of 5 only five get in, and every other connect takes about
    two seconds to fail on Windows, hence the short timeout and the early exit.)
    """
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<p>T</p>", "utf-8")
    srv = make_server(0, web, tmp_path, tmp_path, tmp_path / "var")
    port = srv.server_address[1]
    clients, serving = [], False
    try:
        for i in range(40):
            conn = socket.socket()
            conn.settimeout(1.0)
            clients.append(conn)
            try:
                conn.connect(("127.0.0.1", port))
            except OSError as exc:
                pytest.fail(f"client {i + 1} of 40 was turned away before the server accepted anything: {exc!r}")
            conn.sendall(f"GET /index.html HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        serving = True
        for conn in clients:
            conn.settimeout(15)
            reply = b""
            while chunk := conn.recv(65536):
                reply += chunk
            assert reply.startswith(b"HTTP/1.0 200") and reply.endswith(b"<p>T</p>")
    finally:
        for conn in clients:
            conn.close()
        if serving:                 # shutdown() would wait forever for a serve_forever() that never started
            srv.shutdown()
        srv.server_close()


def test_a_served_file_is_closed_before_its_reply_is_sent_so_a_job_can_replace_it(server, monkeypatch):
    """A job rewrites web/data files while the app may be downloading them. Streaming a file kept it open for as long
    as the client took, and Windows refuses to rename over an open file. So the file is read in full and closed first.

    Checked at the moment the reply is produced rather than with a slow client, because Windows swallows 200 MB from a
    client that never reads (measured), so only a 1 GB file would make a real transfer stall. (Elsewhere a replace
    never fails, so there this only shows that the reply still carries one whole version of the file.)
    """
    base, var = server
    target = var.parent / "web" / "data.json"
    target.write_text('{"v": "old"}', "utf-8")
    replacement = var.parent / "web" / "data.json.new"
    replacement.write_text('{"v": "new"}', "utf-8")
    outcome, real_reply = [], serve._Handler._reply

    def reply_after_a_job_replaced_the_file(self, status, body, *args, **kwargs):
        if not outcome and self.path == "/data.json":
            try:
                os.replace(replacement, target)
                outcome.append("replaced")
            except PermissionError as exc:
                outcome.append(f"blocked by an open handle: {exc}")
        return real_reply(self, status, body, *args, **kwargs)

    monkeypatch.setattr(serve._Handler, "_reply", reply_after_a_job_replaced_the_file)
    status, _, body = raw(base, "/data.json")
    assert outcome == ["replaced"]
    assert status == 200 and json.loads(body) == {"v": "old"}                  # the client got one whole, consistent version
    assert json.loads(target.read_text("utf-8")) == {"v": "new"}               # and the next request gets the new one


# ---- response headers -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("method, target", [
    ("GET", "/index.html"), ("GET", "/data/latest.json"), ("HEAD", "/index.html"), ("GET", "/nope.txt"),
    ("GET", "/dev"), ("GET", "/api/state"), ("PUT", "/api/state"), ("GET", "/api/nope"), ("POST", "/api/state"),
    ("DELETE", "/api/state"), ("OPTIONS", "/"), ("GET", "/api/ping"), ("GET", "/api/state?x=1"),
    ("BREW", "/"),                               # a method the server does not know: answered by http.server itself
])
def test_every_reply_carries_the_security_headers(server, method, target):
    base, var = server
    (var.parent / "web" / "dev").mkdir()
    status, r, _ = raw(base, target, method)
    for name, value in SECURITY_HEADERS.items():
        assert r.getheader(name) == value, (method, target, status, name)


def test_the_api_is_no_store_and_files_are_no_cache(server):
    base, var = server
    api = [("GET", "/api/state"), ("GET", "/api/live"), ("GET", "/api/scan"), ("GET", "/api/ping"),
           ("POST", "/api/login"), ("POST", "/api/logout"), ("PUT", "/api/state"), ("GET", "/api/nope"),
           ("DELETE", "/api/state"), ("GET", "/api/shutdown")]
    for method, path in api:
        status, r, _ = raw(base, path, method)
        assert r.getheader("Cache-Control") == "no-store", (method, path, status)
    for path in ("/index.html", "/data/latest.json", "/nope.txt", "/dev"):
        status, r, _ = raw(base, path)
        assert r.getheader("Cache-Control") == "no-cache", (path, status)
    status, r, _ = raw(base, "/api/state", headers={"Host": "evil.example"})      # refused requests are no-store too
    assert status == 403 and r.getheader("Cache-Control") == "no-store"


# ---- who may talk to the server -------------------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "LocalHost", "LOCALHOST", "[::1]",
                                  "127.0.0.1:{port}", "localhost:{port}", "LOCALHOST:{port}", "[::1]:{port}"])
def test_host_values_that_name_this_server_are_accepted(server, host):
    base, _ = server
    port = int(base.rsplit(":", 1)[1])
    assert raw(base, "/api/state", headers={"Host": host.format(port=port)})[0] == 200


@pytest.mark.parametrize("host", [
    "evil.example", "evil.example:{port}", "127.0.0.1.evil.example", "localhost.evil.example",
    "localhost.", "localhost.:{port}", "127.0.0.1.",
    "evil@127.0.0.1", "evil@127.0.0.1:{port}", "user:pass@127.0.0.1:{port}", "evil.example@localhost",
    "127.0.0.1:{port}@evil.example", "127.0.0.1:{other}", "localhost:{other}", "[::1]:{other}",
    "127.0.0.1:", "127.0.0.1:x", "127.0.0.1:{port}/x", "127.1", "0.0.0.0", "[::ffff:127.0.0.1]", "2130706433", " ", "",
])
def test_every_other_host_value_is_refused(server, host):
    base, _ = server
    port = int(base.rsplit(":", 1)[1])
    status, _, body = raw(base, "/api/state", headers={"Host": host.format(port=port, other=port + 1)})
    assert status == 403 and json.loads(body)["error"]


@pytest.mark.parametrize("origin", ["http://127.0.0.1:{port}", "http://localhost:{port}", "http://[::1]:{port}"])
def test_an_origin_that_is_exactly_this_server_is_accepted(server, origin):
    base, var = server
    port = int(base.rsplit(":", 1)[1])
    headers = {"Origin": origin.format(port=port)}
    assert raw(base, "/api/logout", "POST", headers=headers)[0] == 200
    assert raw(base, "/api/state", headers=headers)[0] == 200


@pytest.mark.parametrize("origin", [
    "http://127.0.0.1:{other}", "http://localhost:{other}",                  # another port: another program
    "https://127.0.0.1:{port}", "https://localhost:{port}",                  # another scheme
    "http://127.0.0.1", "http://localhost",                                  # no port
    "HTTP://127.0.0.1:{port}", "http://LOCALHOST:{port}", "http://127.0.0.1:{port}/",
    "http://user@127.0.0.1:{port}", "http://127.0.0.1:{port}.evil.example", "http://evil.example",
    "http://evil.example:{port}", "null", "file://", "chrome-extension://abc", " ", "",
])
def test_every_other_origin_is_refused_for_reads_and_writes(server, origin):
    base, var = server
    port = int(base.rsplit(":", 1)[1])
    headers = {"Origin": origin.format(port=port, other=port + 1)}
    assert raw(base, "/api/logout", "POST", headers=headers)[0] == 403
    assert raw(base, "/api/state", headers=headers)[0] == 403
    status, _, _ = raw(base, "/api/state", "PUT", body=json.dumps(state_doc()).encode(), headers=headers)
    assert status == 403
    assert not (var / STATE).exists()


def test_a_request_with_two_host_or_two_origin_headers_is_refused(server):
    base, _ = server
    port = int(base.rsplit(":", 1)[1])
    own = f"127.0.0.1:{port}"
    hosts = raw_request(port, f"GET /api/state HTTP/1.0\r\nHost: {own}\r\nHost: evil.example\r\n\r\n".encode())
    origins = raw_request(port, f"GET /api/state HTTP/1.0\r\nHost: {own}\r\nOrigin: http://{own}\r\nOrigin: http://{own}\r\n\r\n".encode())
    ok = raw_request(port, f"GET /api/state HTTP/1.0\r\nHost: {own}\r\nOrigin: http://{own}\r\n\r\n".encode())
    assert hosts.startswith(b"HTTP/1.0 403") and origins.startswith(b"HTTP/1.0 403") and ok.startswith(b"HTTP/1.0 200")


# ---- which program is running: ping, version, shutdown ----------------------------------------------------------------

def test_ping_names_the_app_and_its_code_version(server):
    base, _ = server
    status, reply = send(base, "/api/ping", "GET")
    assert status == 200 and reply["app"] == "trader" and set(reply) == {"app", "version"}
    assert re.fullmatch(r"[0-9a-f]{12}", reply["version"])
    assert reply["version"] == serve.code_version()


def test_the_reply_to_a_launcher_request_is_closed_whatever_it_said(site, monkeypatch):
    """http.client hands the socket over to the reply. One that is neither read to the end nor closed keeps it open until
    the garbage collector happens to find it, and "-W error" then fails whichever test is running at that moment."""
    replies, real = [], http.client.HTTPConnection.getresponse

    def spy(conn):
        reply = real(conn)
        replies.append(reply)
        return reply

    monkeypatch.setattr(http.client.HTTPConnection, "getresponse", spy)
    port = site.start().port
    wait_up(port)
    assert serve.ping(port)["app"] == "trader"                         # 200 and JSON we use
    assert serve._call(port, "GET", "/api/nope") is None               # 404, body never read
    assert serve._call(port, "DELETE", "/api/state") is None           # 405, body never read
    for kind in ("html", "not-an-object"):                             # 200, but nothing we can use
        assert serve.ping(site.listener(kind).port) is None
    assert len(replies) >= 6 and all(r.closed for r in replies)


def test_the_version_is_whatever_the_server_was_built_with(tmp_path):
    srv = make_server(0, tmp_path, tmp_path, tmp_path, tmp_path, version="abcdef012345")
    try:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        assert send(f"http://127.0.0.1:{srv.server_address[1]}", "/api/ping", "GET")[1]["version"] == "abcdef012345"
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_code_version_follows_the_code_but_not_the_data(tmp_path):
    root = tmp_path / "repo"
    files = {
        "engine/trader/a.py": "x = 1\n", "engine/trader/sub/b.py": "y = 2\n", "engine/pyproject.toml": "[project]\n",
        "web/index.html": "<p>", "web/lib/x.js": "export {}", "web/data/latest.json": "{}", "web/data/inst/n.json": "{}",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, "utf-8")
    v0 = serve.code_version(root)
    assert re.fullmatch(r"[0-9a-f]{12}", v0) and serve.code_version(root) == v0

    # Every step is judged against the version just before it: the changes pile up, so comparing with the first version
    # would pass every later step whatever the code did (a mutation test found exactly that).
    def changed(action, why):
        before = serve.code_version(root)
        action()
        assert serve.code_version(root) != before, f"the version did not change when {why}"

    def untouched(action, why):
        before = serve.code_version(root)
        action()
        assert serve.code_version(root) == before, f"the version changed when {why}"

    def one_second_later(path):
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

    # not part of the program: scan output, compiled caches, other file types under engine/trader, folder litter
    untouched(lambda: (root / "web/data/latest.json").write_text('{"scanned": true}', "utf-8"), "a scan rewrote latest.json")
    untouched(lambda: (root / "web/data/inst/new.json").write_text("{}", "utf-8"), "a scan added an instrument file")
    untouched(lambda: one_second_later(root / "web/data/inst/n.json"), "only the mtime of scan output moved")
    untouched(lambda: (root / "engine/trader/__pycache__").mkdir() or (root / "engine/trader/__pycache__/a.pyc").write_bytes(b"1"), "Python compiled a module")
    untouched(lambda: (root / "engine/trader/knowledge").mkdir() or (root / "engine/trader/knowledge/x.json").write_text("{}", "utf-8"), "a knowledge file changed")
    untouched(lambda: (root / "web/Thumbs.db").write_bytes(b"1") or (root / "web/lib/desktop.ini").write_bytes(b"1"), "Explorer left litter")
    # the program itself
    changed(lambda: (root / "engine/trader/a.py").write_text("x = 100\n", "utf-8"), "a module changed")
    changed(lambda: one_second_later(root / "engine/trader/a.py"), "only the mtime of a module moved")
    changed(lambda: (root / "engine/trader/sub/new.py").write_text("", "utf-8"), "a module was added")
    changed(lambda: (root / "engine/trader/sub/b.py").unlink(), "a module was removed")
    changed(lambda: one_second_later(root / "engine/pyproject.toml"), "pyproject.toml was touched (same size, new mtime)")
    changed(lambda: (root / "engine/pyproject.toml").write_text("[project]\nname = 'x'\n", "utf-8"), "pyproject.toml changed")
    changed(lambda: (root / "web/lib/x.js").write_text("export {x}", "utf-8"), "a web file changed")
    changed(lambda: one_second_later(root / "web/lib/x.js"), "only the mtime of a web file moved")
    changed(lambda: (root / "web/styles.css").write_text("", "utf-8"), "a web file was added")
    changed(lambda: (root / "web/index.html").unlink(), "a web file was removed")


def test_a_tree_without_code_still_has_a_version(tmp_path):
    assert re.fullmatch(r"[0-9a-f]{12}", serve.code_version(tmp_path / "nothing-here"))


def test_shutdown_answers_first_then_stops_the_server(site):
    running = site.start()
    assert wait_up(running.port)["version"] == OLD
    assert send(running.base, "/api/shutdown", "POST") == (200, {"ok": True})
    running.thread.join(10)
    assert not running.thread.is_alive()
    assert not serve._port_busy(running.port)                 # the socket is closed, the port is free again


def test_shutdown_needs_post_and_a_local_origin(site):
    running = site.start()
    port = running.port
    assert raw(running.base, "/api/shutdown")[0] == 405
    assert raw(running.base, "/api/shutdown", "POST", headers={"Origin": "https://evil.example"})[0] == 403
    assert raw(running.base, "/api/shutdown", "POST", headers={"Host": "evil.example"})[0] == 403
    assert raw(running.base, "/api/shutdown", "POST", headers={"Origin": f"http://127.0.0.1:{port + 1}"})[0] == 403
    assert running.thread.is_alive() and serve.ping(port)["version"] == OLD                # still up after all of that
    assert raw(running.base, "/api/shutdown", "POST", headers={"Origin": f"http://127.0.0.1:{port}"})[0] == 200
    running.thread.join(10)
    assert not running.thread.is_alive()


# ---- starting: finding a port, the TRADER that is already there, and other programs -----------------------------------

def test_a_free_port_is_taken_in_order(site):
    p1, p2 = free_ports(2)
    server, port = serve._acquire(NEW, (p1, p2))
    try:
        assert port == p1 and server.server_address[1] == p1 and server.version == NEW
    finally:
        server.server_close()


def test_the_same_code_already_running_is_found_not_duplicated(site):
    p1, p2 = free_ports(2)
    site.start(p2, version=NEW)                         # on the second port: the first was taken by something else once
    assert serve._acquire(NEW, (p1, p2)) == (None, p2)  # and the free first port is not used to start a twin
    assert not serve._port_busy(p1)


def test_older_code_is_shut_down_and_its_port_taken_over(site):
    p1, p2 = free_ports(2)
    old = site.start(p1, version=OLD)
    wait_up(p1)
    server, port = serve._acquire(NEW, (p1, p2))
    try:
        assert port == p1 and server.version == NEW
        old.thread.join(10)
        assert not old.thread.is_alive()
    finally:
        server.server_close()


@pytest.mark.parametrize("kind", ["silent", "html", "other-app", "no-version", "version-not-text", "not-an-object"])
def test_another_program_on_a_port_is_left_alone_and_the_next_port_is_used(site, kind):
    other = site.listener(kind)
    free = free_ports(1)[0]
    server, port = serve._acquire(NEW, (other.port, free))
    try:
        assert port == free
        assert serve._port_busy(other.port)                  # still there, untouched
        # and all it was ever sent is the question "are you TRADER?" -- never a shutdown, never a write
        assert set(other.requests) <= {("GET", "/api/ping")}, other.requests
    finally:
        server.server_close()


def test_a_trader_that_will_not_stop_is_skipped_after_the_wait(site, monkeypatch):
    monkeypatch.setattr(serve, "_STOP_WAIT", 0.5)
    stubborn = site.listener("stubborn-trader")
    free = free_ports(1)[0]
    started = time.monotonic()
    server, port = serve._acquire(NEW, (stubborn.port, free))
    try:
        assert port == free and 0.4 <= time.monotonic() - started < 5
        assert ("POST", "/api/shutdown") in stubborn.requests        # it was asked, politely, and ignored us
        assert stubborn.requests.count(("POST", "/api/shutdown")) == 1
    finally:
        server.server_close()


def test_a_twin_that_won_the_race_for_the_port_is_found_when_the_bind_fails(site, monkeypatch):
    p1, p2 = free_ports(2)
    site.start(p1, version=NEW)
    monkeypatch.setattr(serve, "_port_busy", lambda port: False)      # the pre-check saw nothing; the bind then fails
    assert serve._acquire(NEW, (p1, p2)) == (None, p1)


def test_a_port_that_may_not_be_used_is_skipped(site, monkeypatch):
    p1, p2 = free_ports(2)
    real = serve.make_server

    def make(port=0, **kw):
        if port == p1:
            raise PermissionError(13, "excluded port range")
        return real(port, **kw)

    monkeypatch.setattr(serve, "make_server", make)
    server, port = serve._acquire(NEW, (p1, p2))
    try:
        assert port == p2
    finally:
        server.server_close()
    assert "port %d is not usable" % p1 in (serve.config.VAR / "serve.log").read_text("utf-8")


def test_no_usable_port_raises(site):
    a, b = site.listener("html"), site.listener("silent")
    with pytest.raises(serve._NoPort):
        serve._acquire(NEW, (a.port, b.port))


def test_probing_never_connects_to_a_port_that_is_not_in_use(monkeypatch):
    """Connecting to a closed port takes about 2 s on Windows, so a free port is recognised by binding instead."""
    ports = free_ports(8)
    connects = []
    monkeypatch.setattr(serve, "_call", lambda port, method, path: connects.append(port))
    started = time.monotonic()
    server, port = serve._acquire(NEW, ports)
    try:
        assert port == ports[0] and connects == []                 # seven free ports were looked at without a connect
        assert serve._stop(ports) == 0
        assert connects == [port]                                  # only the one port in use (our own server) was asked
        assert time.monotonic() - started < 1.5
    finally:
        server.server_close()


# ---- main(): launching, replacing, stopping, failing ------------------------------------------------------------------

def run_main(argv):
    result = []
    thread = threading.Thread(target=lambda: result.append(serve.main(argv)), daemon=True)
    thread.start()
    return thread, result


def test_a_second_launch_of_the_same_code_just_opens_the_window(site, monkeypatch):
    """Double-clicking the launcher twice must not fail or start a twin: the second run only shows the window."""
    p1, p2 = free_ports(2)
    monkeypatch.setattr(serve, "PORTS", (p1, p2))
    site.start(p1, version=serve.code_version())
    opened = []
    monkeypatch.setattr(serve, "open_app", opened.append)
    thread, result = run_main(["--open"])
    thread.join(10)
    assert result == [0] and opened == [p1]
    assert serve._port_busy(p1) and not serve._port_busy(p2)                    # still one server, and no twin on the next port
    thread, result = run_main([])
    thread.join(10)
    assert result == [0] and opened == [p1]                                      # without --open it shows nothing


def test_a_foreign_listener_on_the_first_port_moves_trader_to_the_next(site, monkeypatch):
    other = site.listener("silent")
    free = free_ports(1)[0]
    monkeypatch.setattr(serve, "PORTS", (other.port, free))
    opened = []
    monkeypatch.setattr(serve, "open_app", opened.append)
    thread, result = run_main(["--open"])
    try:
        assert wait_up(free)["version"] == serve.code_version()
        assert opened == [free]
    finally:
        send(f"http://127.0.0.1:{free}", "/api/shutdown", "POST")
    thread.join(10)
    assert result == [0] and serve._port_busy(other.port)


def test_launching_newer_code_replaces_the_older_trader(site, monkeypatch):
    p1, p2 = free_ports(2)
    monkeypatch.setattr(serve, "PORTS", (p1, p2))
    old = site.start(p1, version=OLD)
    wait_up(p1)
    thread, result = run_main([])
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            info = listening(p1) and serve.ping(p1)         # (not a bind probe: it could make the new server's own bind fail)
            if info and info["version"] == serve.code_version():
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the new TRADER never took over the port")
        old.thread.join(10)
        assert not old.thread.is_alive() and not serve._port_busy(p2)
    finally:
        send(f"http://127.0.0.1:{p1}", "/api/shutdown", "POST")
    thread.join(10)
    assert result == [0]


def test_stop_asks_every_trader_to_shut_down_and_leaves_others_alone(site, monkeypatch, capsys):
    p1, p2, p3 = free_ports(3)
    other = site.listener("html")
    monkeypatch.setattr(serve, "PORTS", (p1, p2, other.port, p3))
    a, b = site.start(p1, version=OLD), site.start(p2, version=NEW)
    wait_up(p1), wait_up(p2)
    assert serve.main(["--stop"]) == 0
    assert "oprit" in capsys.readouterr().out
    for running in (a, b):
        running.thread.join(10)
        assert not running.thread.is_alive()
    assert serve._port_busy(other.port) and not serve._port_busy(p1) and not serve._port_busy(p2)
    assert other.requests and set(other.requests) <= {("GET", "/api/ping")}, other.requests     # the stranger was only asked
    assert serve.main(["--stop"]) == 0                                       # nothing left: not an error
    assert "nu ruleaza" in capsys.readouterr().out


def test_stop_reports_a_trader_that_does_not_stop(site, monkeypatch, capsys):
    monkeypatch.setattr(serve, "_STOP_WAIT", 0.5)
    stubborn = site.listener("stubborn-trader")
    monkeypatch.setattr(serve, "PORTS", (stubborn.port,))
    assert serve.main(["--stop"]) == 1
    assert "nu s-a oprit" in capsys.readouterr().out


def test_stop_with_an_explicit_port_touches_only_that_port(site, monkeypatch):
    p1, p2 = free_ports(2)
    a, b = site.start(p1, version=OLD), site.start(p2, version=OLD)
    wait_up(p1), wait_up(p2)
    assert serve.main(["--stop", "--port", str(p1)]) == 0
    a.thread.join(10)
    assert not a.thread.is_alive() and b.thread.is_alive() and serve.ping(p2)


@pytest.fixture
def boxes(monkeypatch):
    shown = []
    monkeypatch.setattr(serve, "_message_box", lambda text, title="TRADER": shown.append(text))
    return shown


CRASH_TEXT = "TRADER nu a putut porni serverul local. Detalii în var\\serve.log"


def test_an_unexpected_crash_at_startup_shows_a_romanian_dialog_and_logs_the_traceback(site, monkeypatch, boxes):
    def crash(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(serve, "_windowless", lambda: True)
    monkeypatch.setattr(serve, "_serve", crash)
    assert serve.main([]) == 1
    assert boxes == [CRASH_TEXT]
    log = (serve.config.VAR / "serve.log").read_text("utf-8")
    assert "RuntimeError: boom" in log and "TRADER could not start" in log and CRASH_TEXT in log


def test_a_crash_while_binding_that_is_not_a_port_problem_is_reported_the_same_way(site, monkeypatch, boxes):
    def boom(port=0, **kwargs):
        raise RuntimeError("boom while binding")        # an OSError would only mean "this port is not usable"

    monkeypatch.setattr(serve, "make_server", boom)
    monkeypatch.setattr(serve, "PORTS", tuple(free_ports(2)))
    monkeypatch.setattr(serve, "_windowless", lambda: True)
    assert serve.main([]) == 1
    assert boxes == [CRASH_TEXT]
    assert "RuntimeError: boom while binding" in (serve.config.VAR / "serve.log").read_text("utf-8")


def test_with_a_console_a_failed_start_is_printed_not_boxed(site, monkeypatch, boxes, capsys):
    def crash(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(serve, "_windowless", lambda: False)
    monkeypatch.setattr(serve, "_serve", crash)
    assert serve.main([]) == 1
    assert boxes == [] and CRASH_TEXT in capsys.readouterr().err
    assert "RuntimeError: boom" in (serve.config.VAR / "serve.log").read_text("utf-8")      # the log is kept either way


def test_no_usable_port_shows_a_dialog_that_says_which_ports(site, monkeypatch, boxes):
    a, b = site.listener("html"), site.listener("other-app")
    monkeypatch.setattr(serve, "PORTS", (a.port, b.port))
    monkeypatch.setattr(serve, "_windowless", lambda: True)
    assert serve.main([]) == 1
    [text] = boxes
    assert text.startswith("TRADER nu a găsit niciun port liber") and f"{a.port}-{b.port}" in text and "serve.log" in text
    assert text in (serve.config.VAR / "serve.log").read_text("utf-8")
    assert serve.main(["--port", str(a.port)]) == 1 and f"({a.port})" in boxes[-1]      # an explicit port is named alone


def test_bad_command_line_options_are_reported_too(monkeypatch, boxes):
    monkeypatch.setattr(serve, "_windowless", lambda: True)
    with pytest.raises(SystemExit) as exit_info:
        serve.main(["--bogus"])
    assert exit_info.value.code == 2 and len(boxes) == 1 and "argumente nevalide" in boxes[0]
    with pytest.raises(SystemExit) as exit_info:
        serve.main(["--help"])
    assert exit_info.value.code == 0 and len(boxes) == 1                  # --help is not a failure


def test_windowless_means_pythonw(monkeypatch):
    assert serve._windowless() is False                                   # pytest has real streams
    monkeypatch.setattr(sys, "stdout", None)
    assert serve._windowless() is True
    monkeypatch.undo()
    monkeypatch.setattr(sys, "executable", str(Path("C:/venv/Scripts/pythonw.exe")))
    assert serve._windowless() is True


def test_message_box_uses_the_windows_dialog_unless_told_not_to(monkeypatch):
    import ctypes
    calls = []
    fake = types.SimpleNamespace(user32=types.SimpleNamespace(MessageBoxW=lambda *args: calls.append(args) or 1))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    serve._message_box("x")                                               # TRADER_NO_DIALOG is set for every test
    assert calls == []
    monkeypatch.delenv("TRADER_NO_DIALOG")
    serve._message_box("Detalii în var\\serve.log")
    [(hwnd, text, title, flags)] = calls
    assert hwnd is None and text == "Detalii în var\\serve.log" and title == "TRADER" and flags & 0x10      # MB_ICONERROR
    monkeypatch.delattr(ctypes, "windll")
    serve._message_box("without Windows this must not raise")


def test_main_opens_the_window_then_serves_until_ctrl_c(monkeypatch):
    events, port = [], free_ports(1)[0]

    class FakeServer:
        server_address = ("127.0.0.1", port)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append("closed")

        def migrate_state(self):
            events.append("state migrated")

        def serve_forever(self):
            events.append("serving")
            raise KeyboardInterrupt

    monkeypatch.setattr(serve, "make_server", lambda p, **kw: FakeServer())
    monkeypatch.setattr(serve, "open_app", lambda p: events.append(f"open:{p}"))
    assert serve.main(["--port", str(port), "--open"]) == 0
    assert events == ["state migrated", f"open:{port}", "serving", "closed"]


# ---- /api/state and /api/live ---------------------------------------------------------------------------------------

def test_api_replies_are_json(server):
    base, _ = server
    for method, path in [("GET", "/api/state"), ("GET", "/api/live"), ("GET", "/api/scan"), ("GET", "/api/ping"),
                         ("POST", "/api/login"), ("POST", "/api/logout")]:
        status, r, _ = raw(base, path, method)
        assert status == 200, (method, path)
        assert r.getheader("Content-Type") == "application/json", (method, path)


def test_state_default_matches_the_schema_doc(server):
    base, _ = server
    assert send(base, "/api/state", "GET") == (200, DEFAULT_STATE)


def test_state_get_serves_the_stored_file(server):
    base, var = server
    (var / STATE).write_text('{"v": 1, "stars": ["GC=F"]}', "utf-8")
    assert send(base, "/api/state", "GET") == (200, {"v": 1, "stars": ["GC=F"]})


# A state that is stored but cannot be read is no missing state (binding, M3 plan, store amendments): GET and PUT answer 503
# and nothing is written, so the default state never replaces the owner's positions.
UNREADABLE = {"half a file": "{half a file", "NaN": '{"v": 1, "settings": {"account": NaN}}', "not an object": "[1, 2]",
              "empty": ""}


@pytest.mark.parametrize("stored", list(UNREADABLE), ids=list(UNREADABLE))
def test_a_stored_state_that_cannot_be_read_is_a_503_and_is_never_replaced(server, stored):
    base, var = server
    (var / STATE).write_text(UNREADABLE[stored], "utf-8")
    status, reply = send(base, "/api/state", "GET")
    assert status == 503 and reply == {"error": serve.STATE_UNREADABLE}
    assert "ș" in serve.STATE_UNREADABLE and "ț" in serve.STATE_UNREADABLE          # comma-below, as everywhere
    for base_stamp in (None, "2020-01-01T00:00:00.000Z"):
        assert put(base, state_doc(), base_stamp=base_stamp) == (503, {"error": serve.STATE_UNREADABLE})
    assert (var / STATE).read_text("utf-8") == UNREADABLE[stored]
    assert "state:owner cannot be read" in (var / "serve.log").read_text("utf-8")


def test_a_state_that_the_disk_will_not_give_is_a_503_too(server):
    base, var = server
    (var / STATE).mkdir()                                         # a folder where the file should be: reading raises OSError
    assert send(base, "/api/state", "GET")[0] == 503
    assert put(base, state_doc())[0] == 503
    assert (var / STATE).is_dir()


def test_only_a_missing_state_gets_the_default(server):
    base, var = server
    assert send(base, "/api/state", "GET") == (200, DEFAULT_STATE)
    assert not (var / STATE).exists()                             # serving the default stores nothing


def test_a_state_from_before_the_store_is_moved_in_once(server):
    """var/state.json was where this server kept the state until the radar needed it in the store (state:owner)."""
    base, var = server
    old = json.dumps({**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"})
    (var / "state.json").write_text(old, "utf-8")
    assert send(base, "/api/state", "GET") == (200, json.loads(old))
    assert (var / STATE).read_text("utf-8") == old                # the text as it was written
    assert not (var / "state.json").exists() and (var / "state.json.migrated").read_text("utf-8") == old
    (var / "state.json").write_text('{"v": 1, "stars": ["LATER"]}', "utf-8")     # a file that turns up later is not used
    assert send(base, "/api/state", "GET") == (200, json.loads(old))
    assert (var / "state.json").exists()


def test_a_save_before_any_read_migrates_the_old_state_first(server):
    base, var = server
    (var / "state.json").write_text(json.dumps({**state_doc(stars=["OLD"]), "updated_at": "2020-01-01T00:00:00.000Z"}), "utf-8")
    status, reply = put(base, state_doc(stars=["NEW"]), base_stamp="1999-01-01T00:00:00.000Z")     # not the stored stamp
    assert status == 409 and reply["state"]["stars"] == ["OLD"]                # the compare saw the old state
    assert put(base, state_doc(stars=["NEW"]), base_stamp="2020-01-01T00:00:00.000Z")[0] == 200
    assert json.loads((var / STATE).read_text("utf-8"))["stars"] == ["NEW"]


def test_an_old_state_file_that_is_not_json_is_left_alone_and_the_default_is_served(server):
    base, var = server
    (var / "state.json").write_text("{half a file", "utf-8")
    assert send(base, "/api/state", "GET") == (200, DEFAULT_STATE)
    assert (var / "state.json").read_text("utf-8") == "{half a file" and not (var / STATE).exists()
    assert "state.json is not a readable JSON object" in (var / "serve.log").read_text("utf-8")


def test_state_put_stores_the_document_and_replies_with_ok_and_the_new_stamp(server):
    base, var = server
    status, reply = put(base, state_doc(updated_at="1999-01-01T00:00:00.000Z"))
    assert status == 200 and set(reply) == {"ok", "updated_at"} and reply["ok"] is True
    stamp = reply["updated_at"]
    assert stamp != "1999-01-01T00:00:00.000Z"                              # the client's own stamp is not trusted
    moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)    # ISO, UTC, ms, trailing Z
    assert abs((datetime.now(timezone.utc) - moment).total_seconds()) < 60
    stored = json.loads((var / STATE).read_text("utf-8"))
    assert stored == {**state_doc(), "updated_at": stamp}
    assert send(base, "/api/state", "GET") == (200, stored)
    assert not list((var / "kv").glob("*.tmp"))                              # the atomic write leaves nothing behind
    status, reply2 = put(base, state_doc(stars=[]))                          # PUT replaces, it does not merge
    assert status == 200 and json.loads((var / STATE).read_text("utf-8"))["stars"] == []


# One fixture drives the three validators: this server, functions-lib/auth.js (cloud) and web/lib/statecheck.js.
OWNER_CASES = json.loads((Path(__file__).parent / "fixtures" / "owner_state_cases.json").read_text("utf-8"))


def _as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _named(cases) -> dict:
    """{test id: document} from (id, document) pairs; the ids must be unique, or a case would silently vanish."""
    named = dict(cases)
    assert len(named) == len(cases), "two owner-state cases got the same test id"
    return named


OWNER_GOOD_DOCS = _named(
    [(f"optional settings {_as_json(s)}", state_doc(settings=s)) for s in OWNER_CASES["settings_valid"]]
    + [(f"position vehicle {_as_json(v)}", state_doc(positions=[{**POSITION, "vehicle": v}])) for v in OWNER_CASES["vehicle_valid"]])
OWNER_BAD_DOCS = _named(
    [(f"settings.{c['key']} = {_as_json(c['settings'][c['key']])}", state_doc(settings=c["settings"]))
     for c in OWNER_CASES["settings_invalid"]]
    + [(f"position vehicle = {_as_json(v)}", state_doc(positions=[{**POSITION, "vehicle": v}])) for v in OWNER_CASES["vehicle_invalid"]])

GOOD_DOCS = {
    "the plan's example": state_doc(),
    "empty lists": state_doc(positions=[], stars=[]),
    "updated_at as text": state_doc(updated_at="2026-01-01T00:00:00.000Z"),
    "updated_at null": state_doc(updated_at=None),
    "a stop price": state_doc(positions=[{**POSITION, "stop": 1100.5}]),
    "whole numbers": state_doc(positions=[{**POSITION, "entry": 1180, "qty": 2, "stop": 1100}]),
    "negative stop is still a finite number": state_doc(positions=[{**POSITION, "stop": -1}]),
    "a first target (t1)": state_doc(positions=[{**POSITION, "t1": 1300.5}]),
    "a whole-number t1": state_doc(positions=[{**POSITION, "t1": 1300}]),
    "t1 may be null": state_doc(positions=[{**POSITION, "t1": None}]),
    "t1 next to a stop": state_doc(positions=[{**POSITION, "stop": 1100, "t1": 1300}]),
    "extra keys inside a position and settings": state_doc(positions=[{**POSITION, "note": "x"}], settings={"anything": [1, 2]}),
    "exactly 500 stars": state_doc(stars=[f"S{i}" for i in range(500)]),
    "two positions": state_doc(positions=[POSITION, {**POSITION, "id": "p2", "symbol": "NVDA"}]),
    "v written as 1.0": json.loads('{"v": 1.0, "settings": {}, "positions": [], "stars": []}'),
    **OWNER_GOOD_DOCS,
}


# Explicit ids: pytest would replace a name longer than 100 characters with "name<index>", which shifts with the table.
@pytest.mark.parametrize("name", list(GOOD_DOCS), ids=list(GOOD_DOCS))
def test_state_put_accepts_a_document_of_the_right_shape(server, name):
    base, var = server
    status, reply = put(base, GOOD_DOCS[name])
    assert status == 200 and reply["ok"] is True, reply


def without(*keys):
    doc = state_doc()
    for key in keys:
        del doc[key]
    return doc


def bad_positions():
    cases = {}
    for field, value in [("id", 5), ("id", None), ("symbol", 5), ("symbol", None), ("entry", "1180"), ("entry", None),
                         ("entry", True), ("qty", "0.5"), ("qty", None), ("qty", False), ("date", 20261201), ("date", None),
                         ("stop", "5"), ("stop", True), ("stop", [1]),
                         ("t1", "1300"), ("t1", ""), ("t1", True), ("t1", [1]), ("t1", {})]:
        cases[f"position {field}={value!r}"] = state_doc(positions=[{**POSITION, field: value}])
    for field in ("id", "symbol", "entry", "qty", "date", "stop"):
        cases[f"position without {field}"] = state_doc(positions=[{k: v for k, v in POSITION.items() if k != field}])
    cases["second position is bad"] = state_doc(positions=[POSITION, {**POSITION, "entry": None}])
    return cases


BAD_DOCS = {
    "no v": without("v"), "v is 2": state_doc(v=2), "v is 0": state_doc(v=0), "v is text": state_doc(v="1"),
    "v is true": state_doc(v=True), "v is null": state_doc(v=None), "v is a list": state_doc(v=[1]),
    "no settings": without("settings"), "settings is a list": state_doc(settings=[]), "settings is null": state_doc(settings=None),
    "settings is text": state_doc(settings="s"),
    "no positions": without("positions"), "positions is an object": state_doc(positions={}), "positions is text": state_doc(positions="p"),
    "positions is null": state_doc(positions=None), "a position is a number": state_doc(positions=[1]),
    "a position is null": state_doc(positions=[None]), "a position is a list": state_doc(positions=[[]]),
    "no stars": without("stars"), "stars is text": state_doc(stars="NVDA"), "stars is null": state_doc(stars=None),
    "a star is a number": state_doc(stars=[1]), "a star is null": state_doc(stars=[None]), "501 stars": state_doc(stars=["S"] * 501),
    "an unknown key": state_doc(evil=1), "only an unknown key": {"evil": 1}, "an empty document": {},
    **bad_positions(),
    **OWNER_BAD_DOCS,
}
BAD_BODIES = {
    "empty": b"", "not json": b"not json", "bad utf-8": b"\xff\xfe\x00", "trailing comma": b'{"v": 1,}',
    "a list": b"[1]", "a string": b'"s"', "null": b"null", "a number": b"42",
    "NaN": b'{"v": 1, "settings": {"x": NaN}, "positions": [], "stars": []}',
    "Infinity": b'{"v": 1, "settings": {"x": Infinity}, "positions": [], "stars": []}',
    "-Infinity": b'{"v": 1, "settings": {"x": -Infinity}, "positions": [], "stars": []}',
    "NaN as v": b'{"v": NaN, "settings": {}, "positions": [], "stars": []}',
    "1e999 in settings": b'{"v": 1, "settings": {"account": 1e999}, "positions": [], "stars": []}',
    "-1e999 in settings": b'{"v": 1, "settings": {"account": -1e999}, "positions": [], "stars": []}',
    "1e999 as an entry": b'{"v": 1, "settings": {}, "positions": [{"id": "p", "symbol": "S", "entry": 1e999, "qty": 1, "date": "d", "stop": null}], "stars": []}',
    "NaN as a stop": b'{"v": 1, "settings": {}, "positions": [{"id": "p", "symbol": "S", "entry": 1, "qty": 1, "date": "d", "stop": NaN}], "stars": []}',
    "NaN as t1": b'{"v": 1, "settings": {}, "positions": [{"id": "p", "symbol": "S", "entry": 1, "qty": 1, "date": "d", "stop": null, "t1": NaN}], "stars": []}',
    "1e999 as t1": b'{"v": 1, "settings": {}, "positions": [{"id": "p", "symbol": "S", "entry": 1, "qty": 1, "date": "d", "stop": null, "t1": 1e999}], "stars": []}',
    # json.loads keeps a 401-digit integer as an int, JSON.parse (the cloud) reads it as Infinity
    "a 401-digit max_lev": b'{"v": 1, "settings": {"max_lev": 1' + b"0" * 400 + b'}, "positions": [], "stars": []}',
    "a 401-digit entry": b'{"v": 1, "settings": {}, "positions": [{"id": "p", "symbol": "S", "entry": 1' + b"0" * 400
                         + b', "qty": 1, "date": "d", "stop": null}], "stars": []}',
    "nested deep enough to overflow the parser's stack": b"[" * 40000 + b"]" * 40000,
}


@pytest.mark.parametrize("name", list(BAD_DOCS), ids=list(BAD_DOCS))
def test_state_put_rejects_a_document_of_the_wrong_shape(server, name):
    base, var = server
    status, reply = put(base, BAD_DOCS[name])
    assert status == 400 and reply["error"], reply
    assert not (var / STATE).exists()


@pytest.mark.parametrize("name", list(BAD_BODIES))
def test_state_put_rejects_bad_bodies(server, name):
    base, var = server
    status, reply = put(base, raw_body=BAD_BODIES[name])
    assert status == 400 and reply["error"]
    assert not (var / STATE).exists()


def test_a_rejected_put_leaves_the_stored_state_alone(server):
    base, var = server
    assert put(base, state_doc())[0] == 200
    before = (var / STATE).read_bytes()
    for bad in (BAD_DOCS["v is 2"], BAD_DOCS["a position is null"]):
        assert put(base, bad)[0] == 400
    assert put(base, raw_body=BAD_BODIES["NaN"])[0] == 400
    assert (var / STATE).read_bytes() == before


def test_the_error_names_what_is_wrong(server):
    base, _ = server
    assert "„v”" in put(base, BAD_DOCS["v is 2"])[1]["error"]
    assert "positions[1]" in put(base, BAD_DOCS["second position is bad"])[1]["error"]
    assert "„entry”" in put(base, BAD_DOCS["second position is bad"])[1]["error"]
    assert "evil" in put(base, BAD_DOCS["an unknown key"])[1]["error"]
    assert "500" in put(base, BAD_DOCS["501 stars"])[1]["error"]


def test_every_owner_state_case_of_the_shared_fixture_is_in_the_tables():
    assert all(GOOD_DOCS[name] is doc for name, doc in OWNER_GOOD_DOCS.items())
    assert all(BAD_DOCS[name] is doc for name, doc in OWNER_BAD_DOCS.items())
    assert len(OWNER_GOOD_DOCS) == len(OWNER_CASES["settings_valid"]) + len(OWNER_CASES["vehicle_valid"])
    assert len(OWNER_BAD_DOCS) == len(OWNER_CASES["settings_invalid"]) + len(OWNER_CASES["vehicle_invalid"])


def test_the_owner_state_errors_name_the_key_with_the_cloud_messages():
    for case in OWNER_CASES["settings_invalid"]:
        problem = serve._state_problem(state_doc(settings=case["settings"]))
        assert problem and f"settings.{case['key']}" in problem, case
    for vehicle in OWNER_CASES["vehicle_invalid"]:
        problem = serve._state_problem(state_doc(positions=[POSITION, {**POSITION, "id": "p2", "vehicle": vehicle}]))
        assert problem == "positions[1]: vehicle trebuie să fie real sau cfd", vehicle
    assert serve._state_problem(state_doc(settings={"cfd_ok": 1})) == "settings.cfd_ok trebuie să fie true sau false"
    assert serve._state_problem(state_doc(settings={"max_lev": 3})) == "settings.max_lev trebuie să fie 1, 1,5 sau 2"
    assert serve._state_problem(state_doc(settings={"acc_ccys": []})) == (
        "settings.acc_ccys trebuie să fie o listă de 1–8 monede diferite dintre EUR, USD, RON, GBP, CHF, PLN, SEK, NOK")
    assert serve._state_problem(state_doc(settings={"first_trade": "2026-02-29"})) == (
        "settings.first_trade trebuie să fie o dată AAAA-LL-ZZ")
    assert serve._state_problem(state_doc(settings={"cfd_ok_at": "2026-1-05"})) == (
        "settings.cfd_ok_at trebuie să fie o dată AAAA-LL-ZZ")


def test_an_integer_beyond_the_float_range_is_not_finite_as_in_the_cloud():
    """The cloud's JSON.parse reads such an integer as Infinity and rejects it; math.isfinite would raise OverflowError
    on it here (a 500 and a traceback instead of the 400)."""
    huge = 10 ** 400
    assert serve._state_problem(state_doc(settings={"max_lev": huge})) == "settings.max_lev trebuie să fie 1, 1,5 sau 2"
    assert serve._state_problem(state_doc(v=huge)) == "„v” trebuie să fie 1"
    for key, rule in [("entry", "un număr finit"), ("qty", "un număr finit"), ("stop", "un număr finit sau null"),
                      ("t1", "un număr finit sau null")]:
        assert serve._state_problem(state_doc(positions=[{**POSITION, key: -huge}])) == f"positions[0]: „{key}” trebuie să fie {rule}"


@pytest.mark.parametrize("day", ["2024-02-29", "2026-12-31", "0001-01-01", "0099-12-31", "9999-12-31"])
def test_a_real_calendar_day_is_a_date(day):
    assert serve._is_iso_date(day)


@pytest.mark.parametrize("day", ["2026-02-29", "2026-04-31", "2026-00-10", "2026-12-00", "0000-01-01", "2026-12-08T00:00:00Z",
                                 " 2026-12-08", "2026-12-08\n", "+02026-12-08", "20261208", "2026-W50-2",
                                 "２０２６-１２-０８", "٢٠٢٦-١٢-٠٨",
                                 pytest.param(None, id="null"), pytest.param(20261208, id="a number"),
                                 pytest.param(["2026-12-08"], id="a list")])
def test_anything_else_is_not_a_date(day):
    """The JS mirrors test ``/^\\d{4}-\\d{2}-\\d{2}$/``: ASCII digits only and nothing after the day, not even a newline."""
    assert not serve._is_iso_date(day)


def test_state_put_limit_is_100_kb(server):
    base, var = server

    def doc_of_size(n):
        head, tail = b'{"v": 1, "settings": {}, "positions": [], "stars": ["', b'"]}'
        return head + b"x" * (n - len(head) - len(tail)) + tail

    assert put(base, raw_body=doc_of_size(100 * 1024))[0] == 200
    before = (var / STATE).read_bytes()
    status, reply = put(base, raw_body=doc_of_size(100 * 1024 + 1))
    assert status == 400 and reply["error"]
    assert (var / STATE).read_bytes() == before


def test_oversize_body_is_read_off_the_socket_so_the_reply_survives(server):
    """Closing a socket that still holds unread request bytes makes Windows reset it, and a client that reads late
    then loses the whole reply (measured: 1 MB and 3 MB bodies, ConnectionReset/Aborted with 0 bytes received)."""
    base, var = server
    port = int(base.rsplit(":", 1)[1])
    body = b'{"stars": ["' + b"x" * (2 * 1024 * 1024) + b'"]}'
    head = f"PUT /api/state HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Length: {len(body)}\r\n\r\n".encode()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
        conn.sendall(head + body)
        time.sleep(0.3)                  # a slow client: the reply and the close are already on their way
        reply = b""
        while chunk := conn.recv(65536):
            reply += chunk
    assert reply.startswith(b"HTTP/1.0 400") and b'"error"' in reply
    assert not (var / STATE).exists()


def test_state_is_written_to_a_temp_file_and_renamed_into_place(server, monkeypatch):
    base, var = server
    renames, real_replace = [], os.replace

    def spy(src, dst):
        renames.append((Path(src), Path(dst), Path(src).read_text("utf-8")))     # what the temp file held at rename time
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    assert put(base, state_doc())[0] == 200
    [(src, dst, content)] = renames
    assert dst.resolve() == (var / STATE).resolve()
    assert src != dst and src.parent.resolve() == (var / "kv").resolve()         # same folder, so the rename is atomic
    assert json.loads(content)["stars"] == ["NVDA", "GC=F"]                      # complete before it went live


def test_state_is_saved_through_the_store_and_fsutil(server, monkeypatch):
    base, var = server
    written = []
    real = fsutil.write_text_atomic
    monkeypatch.setattr(fsutil, "write_text_atomic", lambda path, text: (written.append(Path(path).name), real(path, text))[1])
    assert put(base, state_doc())[0] == 200
    assert written == ["state__owner.json"]                                      # state:owner, as the radar reads it


def test_state_save_failure_is_a_500_that_is_logged_and_leaves_no_temp_file(server, monkeypatch):
    """A failed WRITE is a server error (500); only a failed read is the 503 of the binding store rule."""
    base, var = server

    def disk_full(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(fsutil, "write_text_atomic", disk_full)
    status, reply = put(base, state_doc())
    assert status == 500 and reply["error"]
    assert not list((var / "kv").glob("*.tmp")) and not (var / STATE).exists()
    assert "/api/state" in (var / "serve.log").read_text("utf-8")


def test_first_run_with_no_var_folder_and_no_web_folder(tmp_path):
    """A fresh clone has neither var/ (git-ignored, created on demand) nor, for a moment, anything to serve."""
    var = tmp_path / "not" / "created" / "yet"
    srv = make_server(0, tmp_path / "no-web", tmp_path / "no-data", tmp_path / "no-kb", var)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert send(base, "/api/state", "GET") == (200, DEFAULT_STATE)
        assert send(base, "/api/live", "GET") == (200, DEFAULT_LIVE)
        assert raw(base, "/")[0] == 404 and raw(base, "/data/latest.json")[0] == 404
        assert not var.exists()                                                  # reading creates nothing
        status, reply = put(base, state_doc(stars=["NVDA"]))
        assert status == 200 and json.loads((var / STATE).read_text("utf-8"))["stars"] == ["NVDA"]
        assert send(base, "/api/state", "GET")[1]["updated_at"] == reply["updated_at"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_live_default_is_complete_and_the_job_output_is_served_when_valid(server):
    base, var = server
    assert send(base, "/api/live", "GET") == (200, DEFAULT_LIVE)
    (var / BUNDLE).write_text('{"schema": 1, "radar": [{"symbol": "NVDA"}]}', "utf-8")
    assert send(base, "/api/live", "GET") == (200, {"schema": 1, "radar": [{"symbol": "NVDA"}]})
    (var / BUNDLE).write_text('{"schema": 1, "radar": [], "intra": {"NVDA": {"t": [1]}}}', "utf-8")   # served without intra
    assert send(base, "/api/live", "GET") == (200, {"schema": 1, "radar": []})
    (var / BUNDLE).write_text('{"schema": 1, "radar": [{"sym', "utf-8")    # a job caught mid-write
    assert send(base, "/api/live", "GET") == (200, DEFAULT_LIVE)
    (var / BUNDLE).write_text('{"schema": 1, "radar": NaN}', "utf-8")      # strict JSON only reaches the browser
    assert send(base, "/api/live", "GET") == (200, DEFAULT_LIVE)


def test_replies_are_never_nan(tmp_path):
    with pytest.raises(ValueError):
        serve._dumps({"x": float("nan")})
    with pytest.raises(ValueError):
        serve._dumps([float("inf")])
    assert serve._dumps({"mood": "PRUDENȚĂ"}) == '{"mood": "PRUDENȚĂ"}'.encode("utf-8")


# ---- optimistic concurrency: X-Base-Updated-At ------------------------------------------------------------------------

def test_a_save_from_a_stale_copy_is_a_409_with_the_stored_document(server):
    base, var = server
    first = put(base, state_doc(stars=["A"]))[1]["updated_at"]
    second = put(base, state_doc(stars=["B"]), base_stamp=first)
    assert second[0] == 200 and second[1]["updated_at"] != first
    stored = json.loads((var / STATE).read_text("utf-8"))
    status, reply = put(base, state_doc(stars=["C"]), base_stamp=first)         # still working from the first copy
    assert status == 409 and reply == {"error": "conflict", "state": stored}
    assert json.loads((var / STATE).read_text("utf-8")) == stored        # the conflicting save changed nothing
    assert stored["stars"] == ["B"]


def test_a_save_from_the_current_copy_goes_through(server):
    base, var = server
    (var / STATE).write_text(json.dumps({**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"}), "utf-8")
    status, reply = put(base, state_doc(stars=["NEW"]), base_stamp="2020-01-01T00:00:00.000Z")
    assert status == 200 and reply["updated_at"] > "2020-01-01T00:00:00.000Z"
    assert json.loads((var / STATE).read_text("utf-8"))["stars"] == ["NEW"]


def test_a_save_without_the_header_is_always_accepted(server):
    base, var = server
    (var / STATE).write_text(json.dumps({**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"}), "utf-8")
    status, reply = put(base, state_doc(stars=["NO HEADER"]))
    assert status == 200 and json.loads((var / STATE).read_text("utf-8"))["stars"] == ["NO HEADER"]


@pytest.mark.parametrize("header", ["", "null", "2020-01-01T00:00:00Z", "2019-01-01T00:00:00.000Z", "2020-01-01T00:00:00.000z"])
def test_any_other_value_of_the_header_is_a_conflict(server, header):
    base, var = server
    stored = {**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"}
    (var / STATE).write_text(json.dumps(stored), "utf-8")
    status, reply = put(base, state_doc(stars=["X"]), base_stamp=header)
    assert status == 409 and reply["state"] == stored


def test_the_header_is_ignored_when_nothing_is_stored_yet(server):
    base, var = server
    assert put(base, state_doc(), base_stamp="2020-01-01T00:00:00.000Z")[0] == 200      # no file at all
    (var / STATE).write_text(json.dumps(state_doc(updated_at=None)), "utf-8")
    assert put(base, state_doc(), base_stamp="2020-01-01T00:00:00.000Z")[0] == 200      # a document never saved by a client
    (var / STATE).write_text(json.dumps(state_doc()), "utf-8")
    assert put(base, state_doc(), base_stamp="2020-01-01T00:00:00.000Z")[0] == 200      # ... or without a stamp at all
    # (a state that is stored but unreadable is not "nothing stored": 503, see test_a_stored_state_that_cannot_be_read...)


def test_the_header_is_checked_after_the_body_is_validated(server):
    base, var = server
    stored = {**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"}
    (var / STATE).write_text(json.dumps(stored), "utf-8")
    assert put(base, BAD_DOCS["v is 2"], base_stamp="1999-01-01T00:00:00.000Z")[0] == 400


def test_two_saves_from_the_same_copy_cannot_both_win(server):
    base, var = server
    first = put(base, state_doc())[1]["updated_at"]
    results, barrier = [], threading.Barrier(8)

    def save(i):
        barrier.wait()
        results.append(put(base, state_doc(stars=[f"S{i}"]), base_stamp=first)[0])

    threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(results) == [200] + [409] * 7
    assert len(json.loads((var / STATE).read_text("utf-8"))["stars"]) == 1


# ---- login, logout, scan --------------------------------------------------------------------------------------------

def test_login_and_logout_always_succeed_locally(server):
    base, _ = server
    assert send(base, "/api/login", "POST") == (200, {"ok": True})
    assert send(base, "/api/login", "POST", {"password": "anything"}) == (200, {"ok": True})
    assert send(base, "/api/logout", "POST") == (200, {"ok": True})


def test_scan_status_shape_when_idle(server):
    base, _ = server
    assert send(base, "/api/scan", "GET") == (200, {"running": False, "last": None, "error": None})


def test_the_scan_command_is_the_deep_job_for_the_full_universe_into_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    assert serve._scan_command(tmp_path / "data") == [
        str(tmp_path / "python.exe"), "-m", "trader.jobs", "deep", "--universe", "full", "--out", str(tmp_path / "data")]
    srv = make_server(0, tmp_path, tmp_path / "data", tmp_path, tmp_path)
    try:
        assert srv.scan._argv() == serve._scan_command(Path(tmp_path / "data").resolve())      # what POST /api/scan runs
    finally:
        srv.server_close()


def test_jobs_run_under_python_exe_even_when_the_server_runs_under_pythonw(tmp_path, monkeypatch):
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    assert serve._python() == str(tmp_path / "pythonw.exe")                 # no python.exe beside it: keep what we have
    (tmp_path / "python.exe").write_bytes(b"")
    assert serve._python() == str(tmp_path / "python.exe")


def py(code):
    return [sys.executable, "-c", code]


def wait_job(job, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = job.status()
        if not status["running"]:
            return status
        time.sleep(0.02)
    raise AssertionError("the job never finished")


@pytest.fixture
def jobs(tmp_path):
    made = []

    def make(argv, name="scan", cwd=None):
        job = serve._Job(name, argv, tmp_path / "var", cwd or tmp_path)
        made.append(job)
        return job

    yield make
    for job in made:
        job.stop()


def test_a_job_that_prints_json_reports_it_as_last(jobs, tmp_path):
    job = jobs(py("import sys; print('progress 1'); print('warning', file=sys.stderr); print('{\"instruments\": 3, \"ratio\": NaN}')"))
    assert job.status() == {"running": False, "last": None, "error": None}
    assert job.start() is True
    assert wait_job(job) == {"running": False, "last": {"instruments": 3, "ratio": None}, "error": None}


def test_the_last_line_must_come_from_stdout_and_be_json(jobs):
    job = jobs(py("import sys; print('{\"n\": 1}'); print('a warning after the summary', file=sys.stderr)"))
    job.start()
    assert wait_job(job)["last"] == {"n": 1}                                  # stderr never replaces the summary
    job = jobs(py("print('{\"n\": 1}'); print('all done')"))
    job.start()
    assert wait_job(job) == {"running": False, "last": {"exit": 0}, "error": None}     # last line is not JSON
    job = jobs(py("print('[1, 2]')"))
    job.start()
    assert wait_job(job)["last"] == {"exit": 0}                               # JSON, but not a summary object
    job = jobs(py("pass"))
    job.start()
    assert wait_job(job)["last"] == {"exit": 0}                               # no output at all


def test_a_failing_job_sets_error_and_keeps_what_it_printed(jobs, tmp_path):
    job = jobs(py("import sys; print('{\"done\": 2, \"failed\": 1}'); print('Traceback...', file=sys.stderr); sys.exit(3)"), name="scan")
    job.start()
    status = wait_job(job)
    assert status["running"] is False and status["last"] == {"done": 2, "failed": 1}
    assert "scan" in status["error"] and "3" in status["error"] and "var\\logs\\scan.log" in status["error"]
    job = jobs(py("import sys; print('no summary'); sys.exit(7)"))
    job.start()
    status = wait_job(job)
    assert status["last"] == {"exit": 7} and "7" in status["error"]


def test_a_job_that_cannot_be_started_resets_the_running_flag(jobs, tmp_path):
    job = jobs([str(tmp_path / "no-such-program.exe")])
    assert job.start() is False
    status = job.status()
    assert status["running"] is False and status["error"] and "scan" in status["error"]
    assert "could not start" in (tmp_path / "var" / "serve.log").read_text("utf-8")
    broken = jobs(lambda: 1 / 0)                                               # even a failing argv function must not wedge it
    assert broken.start() is False and broken.status()["running"] is False
    good = jobs(py("print('{}')"))
    assert good.start() is True and wait_job(good)["error"] is None


def test_only_one_run_at_a_time_and_the_next_one_starts_fresh(jobs, tmp_path):
    release = tmp_path / "release"
    job = jobs(py(f"import pathlib, time\nend = time.time() + 120\n"                    # (a killed test run must not leave it polling for ever)
                  f"while not pathlib.Path(r'{release}').exists() and time.time() < end: time.sleep(0.02)\nprint('{{\"run\": 1}}')"))
    assert job.start() is True
    assert job.status() == {"running": True, "last": None, "error": None}
    assert job.start() is False                                                # already going
    release.write_text("go")
    assert wait_job(job)["last"] == {"run": 1}
    assert job.start() is True                                                 # a finished job can be run again
    status = job.status()
    assert status["running"] is True and status["error"] is None and status["last"] == {"run": 1}
    wait_job(job)


def test_the_argv_function_is_called_for_every_start(jobs):
    calls = []

    def argv():
        calls.append(1)
        return py("print('{}')")

    job = jobs(argv)
    job.start()
    wait_job(job)
    job.start()
    wait_job(job)
    assert len(calls) == 2


def test_job_output_goes_to_its_log_in_utf8_and_each_run_starts_a_new_log(jobs, tmp_path):
    job = jobs(py("import sys; print('rând 1: ă î ș ț'); print('eroare: ț', file=sys.stderr); print('{\"n\": 1}')"), name="radar")
    job.start()
    wait_job(job)
    log = tmp_path / "var" / "logs" / "radar.log"
    lines = log.read_text("utf-8").splitlines()
    assert "rând 1: ă î ș ț" in lines and "eroare: ț" in lines and '{"n": 1}' in lines
    job = jobs(py("print('second run')"), name="radar")
    job.start()
    wait_job(job)
    assert log.read_text("utf-8").splitlines() == ["second run"]


def test_a_job_runs_in_the_repo_folder_with_our_environment_plus_utf8(jobs, tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_TEST_MARKER", "present")
    cwd = tmp_path / "workdir"
    cwd.mkdir()
    job = jobs(py("import json, os; print(json.dumps({'cwd': os.getcwd(), 'marker': os.environ.get('TRADER_TEST_MARKER'), "
                  "'utf8': os.environ.get('PYTHONUTF8'), 'unbuffered': os.environ.get('PYTHONUNBUFFERED')}))"), cwd=cwd)
    job.start()
    last = wait_job(job)["last"]
    assert os.path.samefile(last["cwd"], cwd)
    assert (last["marker"], last["utf8"], last["unbuffered"]) == ("present", "1", "1")


def test_a_job_is_started_without_a_console_window(jobs, tmp_path, monkeypatch):
    seen, real = [], subprocess.Popen

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(serve.subprocess, "Popen", spy)
    job = jobs(py("print('{}')"))
    job.start()
    wait_job(job)
    [kwargs] = seen
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.PIPE
    if os.name == "nt":
        assert kwargs["creationflags"] == 0x08000000


def test_the_pipes_of_a_finished_job_are_closed(jobs, monkeypatch):
    """Merely dropped, they are closed by the garbage collector some time later, with a ResourceWarning."""
    started, real = [], subprocess.Popen

    def spy(*args, **kwargs):
        started.append(real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(serve.subprocess, "Popen", spy)
    for code in ("import sys; print('{}'); print('a warning', file=sys.stderr)", "import sys; sys.exit(3)"):
        job = jobs(py(code))
        job.start()
        wait_job(job)
    assert len(started) == 2
    assert all(p.stdout.closed and p.stderr.closed for p in started)


def test_a_running_job_is_ended_when_it_is_stopped(jobs, tmp_path):
    job = jobs(py("import time; print('started', flush=True); time.sleep(60)"))
    job.start()
    time.sleep(0.5)
    started = time.monotonic()
    job.stop()
    status = wait_job(job, timeout=10)
    assert time.monotonic() - started < 8 and status["error"] and status["last"] == {"exit": status["last"]["exit"]}
    job.stop()                                                                 # stopping an idle job is a no-op


def test_scan_runs_in_the_background_one_at_a_time(server, monkeypatch, tmp_path):
    base, _ = server
    release = tmp_path / "release"
    monkeypatch.setattr(serve, "_scan_command", lambda data_dir: py(
        f"import pathlib, sys, time\nend = time.time() + 120\n"                       # (a killed test run must not leave it polling for ever)
        f"while not pathlib.Path(r'{release}').exists() and time.time() < end: time.sleep(0.02)\n"
        "print('{\"instruments\": 3}')"))
    assert send(base, "/api/scan", "POST") == (200, {"started": True})
    assert send(base, "/api/scan", "GET") == (200, {"running": True, "last": None, "error": None})
    assert send(base, "/api/scan", "POST") == (200, {"started": False})          # one scan at a time
    release.write_text("go")
    assert wait_scan_idle(base) == {"running": False, "last": {"instruments": 3}, "error": None}
    assert send(base, "/api/scan", "POST") == (200, {"started": True})           # and a finished one can be repeated
    wait_scan_idle(base)


def test_scan_gets_the_data_folder_to_write_into(server, monkeypatch, tmp_path):
    base, var = server
    seen = []

    def command(data_dir):
        seen.append(data_dir)
        return py("print('{}')")

    monkeypatch.setattr(serve, "_scan_command", command)
    send(base, "/api/scan", "POST")
    wait_scan_idle(base)
    assert [Path(p).resolve() for p in seen] == [(var.parent / "data").resolve()]


def test_a_scan_that_fails_is_reported_and_its_output_is_in_the_log(server, monkeypatch):
    base, var = server
    monkeypatch.setattr(serve, "_scan_command", lambda data_dir: py(
        "import sys; print('progress'); print('No module named trader.jobs', file=sys.stderr); sys.exit(1)"))
    assert send(base, "/api/scan", "POST") == (200, {"started": True})
    status = wait_scan_idle(base)
    assert status["running"] is False and status["last"] == {"exit": 1} and status["error"]
    assert "No module named trader.jobs" in (var / "logs" / "scan.log").read_text("utf-8")
    assert send(base, "/api/scan", "POST") == (200, {"started": True})            # a failure does not wedge the button
    wait_scan_idle(base)


def test_a_scan_that_cannot_start_is_reported_by_status(server, monkeypatch, tmp_path):
    base, _ = server
    monkeypatch.setattr(serve, "_scan_command", lambda data_dir: [str(tmp_path / "nothing.exe")])
    assert send(base, "/api/scan", "POST") == (200, {"started": False})
    status = send(base, "/api/scan", "GET")[1]
    assert status["running"] is False and status["error"]


def test_closing_the_server_ends_a_scan_that_is_still_running(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "_scan_command", lambda data_dir: py("import time; time.sleep(60)"))
    srv = make_server(0, tmp_path, tmp_path, tmp_path, tmp_path)
    assert srv.scan.start() is True
    time.sleep(0.5)
    proc = srv.scan._proc
    srv.server_close()
    assert proc.poll() is not None


# ---- the request: query string, timeout, log --------------------------------------------------------------------------

def test_the_query_string_is_parsed_once_for_every_handler(server, monkeypatch):
    base, _ = server
    seen = []

    def spy(self):
        seen.append(self.query)
        self._reply_json({"ok": True})

    monkeypatch.setattr(serve._Handler, "_get_ping", spy)
    assert raw(base, "/api/ping?s=NVDA&s=AMD&k=&x=a%20b&u=%C8%99")[0] == 200
    assert raw(base, "/api/ping")[0] == 200
    assert seen == [{"s": ["NVDA", "AMD"], "k": [""], "x": ["a b"], "u": ["ș"]}, {}]
    too_many = "&".join(f"k{i}=1" for i in range(100))
    status, _, body = raw(base, "/api/ping?" + too_many)
    assert status == 400 and json.loads(body)["error"]


def test_a_stalled_client_is_dropped_after_the_socket_timeout(server, monkeypatch):
    base, var = server
    port = int(base.rsplit(":", 1)[1])
    assert serve._Handler.timeout == 60                                    # the real setting; shortened for this test
    monkeypatch.setattr(serve._Handler, "timeout", 0.4)
    with socket.create_connection(("127.0.0.1", port), timeout=10) as idle:                # connects and says nothing
        assert idle.recv(10) == b""                                                        # the server hung up on us
    with socket.create_connection(("127.0.0.1", port), timeout=10) as half:                # promises a body, sends a byte
        half.sendall(f"PUT /api/state HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 50\r\n\r\n{{".encode())
        assert half.recv(10) == b""
    assert raw(base, "/api/ping")[0] == 200                                                # the server itself is fine
    assert not (var / STATE).exists()
    assert "timed out" not in ((var / "serve.log").read_text("utf-8") if (var / "serve.log").exists() else "")


def test_log_keeps_working_with_text_that_utf8_cannot_encode(tmp_path):
    serve._log(tmp_path, "undecodable file name: bad \udcff name")            # a lone surrogate, as such a name gives
    serve._log(tmp_path, "and the next line")
    text = (tmp_path / "serve.log").read_text("utf-8")
    assert "bad \\udcff name" in text and "and the next line" in text


def test_log_is_rotated_in_place_even_while_something_holds_it_open(tmp_path):
    log = tmp_path / "serve.log"
    log.write_bytes(b"x" * 1_200_000)
    with open(log, "a", encoding="utf-8") as holder:                          # like sys.stderr under pythonw
        serve._log(tmp_path, "after the rotation")
        holder.write("a late line from stderr\n")
        holder.flush()
    assert (tmp_path / "serve.log.1").stat().st_size == 1_200_000
    now = log.read_text("utf-8")
    assert len(now) < 10_000 and "after the rotation" in now and "a late line from stderr" in now
    serve._log(tmp_path, "small again")                                       # under the limit: no second rotation
    assert (tmp_path / "serve.log.1").stat().st_size == 1_200_000


def test_stderr_file_uses_backslashreplace(tmp_path):
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.stdout = sys.stderr = None\n"
        "from trader import serve\n"
        "serve._attach_std_streams(Path(sys.argv[1]))\n"
        "sys.stderr.write('lone surrogate: \\udcff\\n')\n"
        "sys.stderr.flush()\n"
    )
    engine = str(Path(serve.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": engine + os.pathsep + os.environ.get("PYTHONPATH", "")}
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "var")], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "lone surrogate: \\udcff" in (tmp_path / "var" / "serve.log").read_text("utf-8")


# ---- launching ------------------------------------------------------------------------------------------------------

def test_find_edge_picks_the_first_candidate_that_exists(tmp_path):
    first, second = tmp_path / "a" / "msedge.exe", tmp_path / "b" / "msedge.exe"
    for p in (first, second):
        p.parent.mkdir()
        p.write_bytes(b"")
    assert serve.find_edge([tmp_path / "missing.exe", second, first]) == second
    assert serve.find_edge([tmp_path / "missing.exe"]) is None


def test_open_app_starts_edge_in_app_mode(monkeypatch):
    edge, launched = Path("C:/edge/msedge.exe"), []
    monkeypatch.setattr(serve, "find_edge", lambda: edge)
    monkeypatch.setattr(serve.subprocess, "Popen", lambda cmd, **kwargs: launched.append(cmd))
    monkeypatch.setattr(serve.webbrowser, "open", lambda url: pytest.fail("fell back to the default browser"))
    serve.open_app(7862)
    assert launched == [[str(edge), "--app=http://127.0.0.1:7862/"]]


@pytest.mark.parametrize("edge_exists", [False, True], ids=["no-edge", "edge-will-not-start"])
def test_open_app_falls_back_to_the_default_browser(monkeypatch, edge_exists):
    opened = []

    def popen(cmd, **kwargs):
        raise OSError("cannot start")

    monkeypatch.setattr(serve, "find_edge", lambda: Path("C:/edge/msedge.exe") if edge_exists else None)
    monkeypatch.setattr(serve.subprocess, "Popen", popen)
    monkeypatch.setattr(serve.webbrowser, "open", opened.append)
    serve.open_app(7862)
    assert opened == ["http://127.0.0.1:7862/"]


def test_stdout_and_stderr_survive_the_no_console_launcher(tmp_path):
    """pythonw.exe starts with sys.stdout and sys.stderr set to None; libraries that print would crash the scan."""
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.stdout = sys.stderr = None\n"
        "from trader import serve\n"
        "serve._attach_std_streams(Path(sys.argv[1]))\n"
        "print('to stdout')\n"
        "print('to stderr', file=sys.stderr)\n"
        "sys.stdout.flush()\n"
    )
    engine = str(Path(serve.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": engine + os.pathsep + os.environ.get("PYTHONPATH", "")}
    var = tmp_path / "var"
    done = subprocess.run([sys.executable, "-c", code, str(var)], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "to stderr" in (var / "serve.log").read_text("utf-8")


# ---- the radar: /api/intra, the bundle without intra, and the --radar loop (M3 task 9) -----------------------------------

INTRA = {"t": [1796741100, 1796742000], "o": [1.0, 2.0], "h": [1.5, 2.5], "l": [0.5, 1.5], "c": [1.2, 2.2], "v": [10, 20]}


def test_intra_serves_one_symbols_bars_from_the_live_bundle(server):
    base, var = server
    (var / BUNDLE).write_text(json.dumps({"schema": 1, "radar": [], "intra": {"NVDA": INTRA, "^GSPC": {**INTRA, "v": [1, 2]}}}), "utf-8")
    assert send(base, "/api/intra?s=NVDA", "GET") == (200, INTRA)
    assert send(base, "/api/intra?s=%5EGSPC", "GET") == (200, {**INTRA, "v": [1, 2]})     # ^GSPC, percent-encoded
    for symbol in ("NOPE", "__proto__", "radar", "nvda"):                                  # own keys of intra only
        assert send(base, f"/api/intra?s={symbol}", "GET") == (404, {"error": "fără date"}), symbol
    for target in ("/api/intra", "/api/intra?s=", "/api/intra?x=NVDA", "/api/intra?s=" + "A" * 41):
        assert send(base, target, "GET") == (400, {"error": "lipsește simbolul (s)"}), target
    assert raw(base, "/api/intra?s=NVDA", "POST")[0] == 405


@pytest.mark.parametrize("bundle", [None, '{"schema": 1, "radar": []}', '{"schema": 1, "intra": []}',
                                    '{"schema": 1, "intra": {"NVDA": [1, 2]}}', '{"intra": {"NVDA": {"t": [1]}', '[1]'])
def test_intra_is_a_404_without_bars_for_the_symbol(server, bundle):
    base, var = server
    if bundle is not None:
        (var / BUNDLE).write_text(bundle, "utf-8")
    assert send(base, "/api/intra?s=NVDA", "GET") == (404, {"error": "fără date"})


def test_live_leaves_out_intra_and_changes_nothing_else(server):
    base, var = server
    bundle = {"schema": 1, "updated_at": "2026-12-09T10:01:00Z", "radar": [{"id": "a", "title_ro": "Țintă atinsă"}],
              "market": [], "news": [], "calendar": [], "earnings": [], "mood": {"level": "PRUDENȚĂ"}, "meta": {"errors": []},
              "intra": {"NVDA": INTRA}}
    (var / BUNDLE).write_text(json.dumps(bundle), "utf-8")
    status, reply = send(base, "/api/live", "GET")
    assert status == 200 and reply == {k: v for k, v in bundle.items() if k != "intra"}
    assert json.loads((var / BUNDLE).read_text("utf-8")) == bundle                        # the file keeps its intra


def test_radar_runs_are_a_minute_after_each_quarter_hour():
    quarter = 1_800_000_000 - 1_800_000_000 % 900                 # an epoch second on :00, :15, :30 or :45 (UTC)
    assert [serve.radar_delay(quarter + s) for s in (0, 59, 60, 61, 899)] == [60, 1, 900, 899, 61]      # never 0: no double run
    for offset in range(0, 7200, 37):
        slot = quarter + offset + serve.radar_delay(quarter + offset)
        moment = datetime.fromtimestamp(slot, tz=timezone.utc)
        assert (moment.minute, moment.second) in ((1, 0), (16, 0), (31, 0), (46, 0))
        assert 0 < serve.radar_delay(quarter + offset) <= 900


def test_the_radar_command_is_the_radar_job_under_python_exe():
    assert serve._radar_command() == [serve._python(), "-m", "trader.jobs", "radar"]


class FakeJob:
    def __init__(self, failures=0):
        self.starts, self.failures = 0, failures

    def start(self):
        self.starts += 1
        if self.starts <= self.failures:
            raise RuntimeError("could not start")
        return True


def test_the_radar_loop_starts_the_job_at_every_slot_and_survives_a_bad_start():
    job = FakeJob(failures=1)
    just_before_a_slot = 1_800_000_000 - 1_800_000_000 % 900 + serve.RADAR_OFFSET - 0.02     # so every wait is 20 ms
    loop = serve._RadarLoop(job, clock=lambda: just_before_a_slot, first_delay=0.01)
    loop.start()
    deadline = time.time() + 10
    while job.starts < 4 and time.time() < deadline:
        time.sleep(0.01)
    loop.stop()
    loop.join(5)
    assert job.starts >= 4 and not loop.is_alive()
    assert "radar loop: the start failed" in (serve.config.VAR / "serve.log").read_text("utf-8")
    starts = job.starts
    time.sleep(0.1)
    assert job.starts == starts                                   # stopped means stopped


def test_the_radar_loop_waits_for_the_first_slot_not_for_a_quarter_hour_from_nothing():
    job = FakeJob()
    loop = serve._RadarLoop(job, clock=lambda: 0.0, first_delay=3600)       # a first run an hour away: nothing yet
    loop.start()
    time.sleep(0.2)
    loop.stop()
    loop.join(5)
    assert job.starts == 0 and not loop.is_alive()


def test_the_server_has_a_radar_job_that_a_closing_server_ends(tmp_path):
    srv = make_server(0, tmp_path / "w", tmp_path / "d", tmp_path / "k", tmp_path / "var")
    stopped = []
    try:
        assert srv.radar.name == "radar" and srv.radar.status() == {"running": False, "last": None, "error": None}
        srv.radar.stop = lambda: stopped.append("radar")
    finally:
        srv.server_close()
    assert stopped == ["radar"]


def test_the_radar_flag_starts_the_loop_and_stops_it_with_the_server(monkeypatch):
    events, port = [], free_ports(1)[0]

    class FakeServer:
        server_address = ("127.0.0.1", port)
        radar = object()
        scan = object()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append("closed")

        def migrate_state(self):
            events.append("state migrated")

        def serve_forever(self):
            events.append("serving")
            raise KeyboardInterrupt

    class FakeLoop:
        def __init__(self, job, scan):
            events.append(("loop for", job is FakeServer.radar, scan is FakeServer.scan))   # it is told about the scan job

        def start(self):
            events.append("loop started")

        def stop(self):
            events.append("loop stopped")

    monkeypatch.setattr(serve, "make_server", lambda p, **kw: FakeServer())
    monkeypatch.setattr(serve, "_RadarLoop", FakeLoop)
    assert serve.main(["--port", str(port), "--radar"]) == 0
    # the old state is in the store before the radar's first run can read it
    assert events == ["state migrated", ("loop for", True, True), "loop started", "serving", "loop stopped", "closed"]
    events.clear()
    assert serve.main(["--port", str(port)]) == 0                  # without the flag there is no loop
    assert events == ["state migrated", "serving", "closed"]


class FakeScan:
    """The scan job as the loop sees it: status() says whether a scan is running."""

    def __init__(self, running):
        self.running, self.asked = running, 0

    def status(self):
        self.asked += 1
        return {"running": self.running, "last": None, "error": None}


def test_the_radar_loop_skips_a_slot_while_a_scan_runs_and_logs_it():
    """The local scan (the scan button) and the radar both write the store and both use Yahoo: they must not overlap."""
    job, scan = FakeJob(), FakeScan(running=True)
    just_before_a_slot = 1_800_000_000 - 1_800_000_000 % 900 + serve.RADAR_OFFSET - 0.02
    loop = serve._RadarLoop(job, scan, clock=lambda: just_before_a_slot, first_delay=0.01)
    loop.start()
    deadline = time.time() + 10
    while scan.asked < 3 and time.time() < deadline:
        time.sleep(0.01)
    assert job.starts == 0 and scan.asked >= 3                    # three slots came and went: no radar run
    log = (serve.config.VAR / "serve.log").read_text("utf-8")
    assert log.count("radar loop: this slot is skipped, a scan is running") >= 3
    scan.running = False                                          # the scan is over: the next slot runs the radar
    while job.starts < 2 and time.time() < deadline:
        time.sleep(0.01)
    loop.stop()
    loop.join(5)
    assert job.starts >= 2 and not loop.is_alive()


def test_the_old_state_is_moved_into_the_store_when_the_server_starts_not_at_the_first_request(tmp_path):
    """The radar reads state:owner (var/kv/state__owner.json): with only var/state.json it would find no owner, no positions
    and no alert settings until the first /api/state request."""
    var = tmp_path / "var"
    var.mkdir()
    old = json.dumps({**state_doc(), "updated_at": "2020-01-01T00:00:00.000Z"})
    (var / "state.json").write_text(old, "utf-8")
    srv = make_server(0, tmp_path / "w", tmp_path / "d", tmp_path / "k", var)
    try:
        assert not (var / STATE).exists()                         # nothing moves while the server is only built
        srv.migrate_state()                                       # what _serve does first
        assert (var / STATE).read_text("utf-8") == old and (var / "state.json.migrated").read_text("utf-8") == old
        assert not (var / "state.json").exists()
        srv.migrate_state()                                       # once: nothing more happens
        assert (var / STATE).read_text("utf-8") == old
    finally:
        srv.server_close()


def test_starting_with_a_state_that_cannot_be_read_does_not_crash_and_leaves_everything_alone(tmp_path):
    var = tmp_path / "var"
    (var / "kv").mkdir(parents=True)
    (var / STATE).write_text("{half a file", "utf-8")             # stored but unreadable: 503s for the requests, no crash here
    (var / "state.json").write_text("{}", "utf-8")
    srv = make_server(0, tmp_path / "w", tmp_path / "d", tmp_path / "k", var)
    try:
        srv.migrate_state()
    finally:
        srv.server_close()
    assert (var / STATE).read_text("utf-8") == "{half a file" and (var / "state.json").exists()
    assert "state:owner cannot be read" in (var / "serve.log").read_text("utf-8")


# ---- GET /api/dayplan: Planul zilei, the laptop's twin of functions/api/dayplan.js ---------------------------------------------

DAYPLAN_FILES = {"dayplan:eu": "dayplan__eu.json", "dayplan:us": "dayplan__us.json", "dayplan:ledger": "dayplan__ledger.json"}
PLAN_EU = {"date": "2026-12-10", "session": "eu", "made_at": "2026-12-10T07:45:11Z", "entries_until": "2026-12-10T12:00:00Z",
           "close_by": "2026-12-10T16:15:00Z", "skipped": [], "paper": {"days": 7, "since": "2026-12-01", "trades": 9, "eur": 34.2},
           "items": [{"s": "EURUSD=X", "xtb": "EURUSD", "dir": "buy", "entry": 1.0612, "stop": 1.0588, "target": 1.066, "volume": 0.04,
                      "risk_eur": 9.37, "gain_eur": 18.74, "margin_eur": 131.2, "stats": {"n": 64, "halves": [0.2, 0.16]}}]}
PLAN_US = {"date": "2026-12-10", "session": "us", "items": [], "skipped": [], "paper": None}


def ledger_row(n: int, status: str) -> dict:
    return {"date": f"2026-11-{10 + n // 2:02d}", "session": "us" if n % 2 else "eu", "s": f"S{n}", "xtb": f"X{n}", "status": status,
            "r": {"TP": 2.0, "SL": -1.0}.get(status, 0.0), "eur": {"TP": 18.0, "SL": -9.0}.get(status, 0.0)}


def put_dayplan(var: Path, stored: dict) -> None:
    for key, text in stored.items():
        (var / "kv" / DAYPLAN_FILES[key]).write_text(text, "utf-8")


def test_dayplan_is_empty_but_complete_until_the_job_has_run(server):
    base, var = server
    assert send(base, "/api/dayplan", "GET") == (200, {"eu": None, "us": None, "recent": []})
    status, r, _ = raw(base, "/api/dayplan")
    assert status == 200 and r.getheader("Content-Type") == "application/json" and r.getheader("Cache-Control") == "no-store"
    assert raw(base, "/api/dayplan", "POST")[0] == 405 and raw(base, "/api/dayplan", "PUT")[0] == 405


def test_dayplan_serves_the_plans_as_stored_and_the_last_ten_traded_rows_newest_first(server):
    base, var = server
    statuses = ["neactivat", "TP", "SL", "închis la final", "oprit — regula zilei"]
    ledger = [ledger_row(n, statuses[n % len(statuses)]) for n in range(24)]
    put_dayplan(var, {"dayplan:eu": json.dumps(PLAN_EU), "dayplan:us": json.dumps(PLAN_US), "dayplan:ledger": json.dumps(ledger)})
    status, body = send(base, "/api/dayplan", "GET")
    traded = [row for row in ledger if row["status"] != "neactivat"]
    assert status == 200 and body["eu"] == PLAN_EU and body["us"] == PLAN_US and set(body) == {"eu", "us", "recent"}
    assert len(traded) == 19 and body["recent"] == traded[-10:][::-1] and body["recent"][0]["s"] == "S23"
    assert all(row["status"] != "neactivat" for row in body["recent"])
    (var / "kv" / DAYPLAN_FILES["dayplan:ledger"]).write_text(json.dumps([ledger_row(0, "neactivat"), ledger_row(1, "neactivat")]), "utf-8")
    assert send(base, "/api/dayplan", "GET")[1]["recent"] == []                       # only orders that never triggered: nothing to show
    (var / "kv" / DAYPLAN_FILES["dayplan:ledger"]).write_text(json.dumps([ledger_row(0, "neactivat"), ledger_row(1, "TP"), ledger_row(2, "SL")]), "utf-8")
    assert [row["s"] for row in send(base, "/api/dayplan", "GET")[1]["recent"]] == ["S2", "S1"]


def test_dayplan_leaves_out_a_damaged_value_logs_its_key_and_still_serves_the_others(server):
    base, var = server
    put_dayplan(var, {"dayplan:eu": '{"date": "SECRET-TEXT", broken', "dayplan:us": json.dumps(PLAN_US), "dayplan:ledger": "SECRET-TEXT"})
    assert send(base, "/api/dayplan", "GET") == (200, {"eu": None, "us": PLAN_US, "recent": []})
    log = (var / "serve.log").read_text("utf-8")
    assert "dayplan:eu is not valid JSON" in log and "dayplan:ledger is not valid JSON" in log and "SECRET-TEXT" not in log
    put_dayplan(var, {"dayplan:eu": "[1, 2]", "dayplan:us": "null", "dayplan:ledger": '{"rows": []}'})        # valid JSON of the wrong kind
    assert send(base, "/api/dayplan", "GET") == (200, {"eu": None, "us": None, "recent": []})
    log = (var / "serve.log").read_text("utf-8")
    assert "dayplan:eu is not a JSON object" in log and "dayplan:ledger is not a list" in log
    put_dayplan(var, {"dayplan:eu": '{"a": NaN}', "dayplan:us": "", "dayplan:ledger": json.dumps([None, 5, "x", [1], ledger_row(1, "TP"), None])})
    assert send(base, "/api/dayplan", "GET") == (200, {"eu": None, "us": None, "recent": [ledger_row(1, "TP")]})    # NaN is no JSON; rows that are no objects go


def test_dayplan_answers_what_the_cloud_function_answers(server):
    node = require_node()
    base, var = server
    ledger = [ledger_row(n, ["neactivat", "TP", "SL", "închis la final", "oprit — regula zilei"][n % 5]) for n in range(24)]
    cases = [
        {},
        {"dayplan:eu": json.dumps(PLAN_EU), "dayplan:us": json.dumps(PLAN_US), "dayplan:ledger": json.dumps(ledger)},
        {"dayplan:ledger": json.dumps(ledger[:3])},
        {"dayplan:ledger": json.dumps([ledger_row(0, "neactivat"), ledger_row(2, "neactivat")]), "dayplan:us": json.dumps(PLAN_US)},
        {"dayplan:eu": '{"date": "x", broken', "dayplan:us": json.dumps(PLAN_US), "dayplan:ledger": "not json"},
        {"dayplan:eu": "[1, 2]", "dayplan:us": "null", "dayplan:ledger": "{}"},
        {"dayplan:eu": "42", "dayplan:us": '"text"', "dayplan:ledger": "7"},
        {"dayplan:ledger": json.dumps([None, 5, "x", [1], ledger_row(1, "TP"), None, {"status": "SL", "eur": -1}])},
        {"dayplan:eu": "", "dayplan:us": "{}", "dayplan:ledger": "[]"},
    ]
    done = subprocess.run([node, str(Path(__file__).with_name("dayplan_oracle.mjs"))], input=json.dumps(cases), text=True,
                          encoding="utf-8", capture_output=True, timeout=60, check=True)
    cloud = json.loads(done.stdout)
    assert len(cloud) == len(cases)
    for index, (stored, expected) in enumerate(zip(cases, cloud)):
        for key, name in DAYPLAN_FILES.items():
            path = var / "kv" / name
            if key in stored:
                path.write_text(stored[key], "utf-8")
            elif path.exists():
                path.unlink()
        assert send(base, "/api/dayplan", "GET") == (200, expected), (index, stored)
