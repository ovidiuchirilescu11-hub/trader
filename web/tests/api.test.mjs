import test from "node:test";
import assert from "node:assert/strict";

// api.js must be importable without a browser (no window/location access at import time).
let n = 0;
const fresh = () => import(`../lib/api.js?case=${++n}`);

// All test files may share one process (`node --test web/tests/`): restore what we mock.
const realFetch = globalThis.fetch;
test.after(() => {
  globalThis.fetch = realFetch;
  delete globalThis.location;
});

function mockFetch(routes) {
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    calls.push({ url: String(url), opts });
    const r = typeof routes === "function" ? routes(String(url), opts) : routes[String(url)];
    if (r instanceof Error) throw r;
    if (!r) return new Response("not found", { status: 404 });
    const { status = 200, body = {}, headers = {} } = r;
    return new Response(typeof body === "string" ? body : JSON.stringify(body), {
      status, headers: { "content-type": "application/json", ...headers },
    });
  };
  return calls;
}

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));

test("getLatest fetches without cache, memoizes and normalizes", async () => {
  const api = await fresh();
  const calls = mockFetch({ "/data/latest.json": { body: { schema: 1, generated_at: "2026-12-07T21:35:12Z" } } });
  const a = await api.getLatest();
  const b = await api.getLatest();
  assert.equal(calls.length, 1, "memoized");
  assert.equal(calls[0].opts.cache, "no-cache");
  assert.equal(a, b);
  assert.deepEqual(a.top, []);
  assert.deepEqual(a.instruments, []);
  assert.deepEqual(a.markets, []);
  assert.equal(a.fx.EUR, 1);
  await api.getLatest(true);
  assert.equal(calls.length, 2, "force refetches");
});

test("network failure marks offline; a later success clears it", async () => {
  const api = await fresh();
  mockFetch(() => new TypeError("Failed to fetch"));
  await assert.rejects(api.getLatest(), (e) => e.offline === true);
  assert.equal(api.isOffline(), true);
  mockFetch({ "/data/latest.json": { body: { schema: 1 } } });
  await api.getLatest(true);
  assert.equal(api.isOffline(), false);
});

test("forced refresh failure keeps the previous value for later calls", async () => {
  const api = await fresh();
  mockFetch({ "/data/latest.json": { body: { schema: 1, generated_at: "A" } } });
  await api.getLatest();
  mockFetch(() => new TypeError("Failed to fetch"));
  await assert.rejects(api.getLatest(true));
  assert.equal((await api.getLatest()).generated_at, "A");
});

test("responses served from the service-worker cache count as offline", async () => {
  const api = await fresh();
  mockFetch({ "/data/latest.json": { body: { schema: 1 }, headers: { "x-trader-offline": "1" } } });
  await api.getLatest();
  assert.equal(api.isOffline(), true);
});

test("HTTP 401 redirects to the login page with the current hash", async () => {
  const api = await fresh();
  globalThis.location = { hash: "#/i/GC%3DF", href: "http://x/#/i/GC%3DF", pathname: "/", hostname: "trader.pages.dev" };
  mockFetch({ "/api/state": { status: 401, body: { error: "auth" } } });
  const p = api.getState();
  const outcome = await Promise.race([p.then(() => "settled", () => "settled"), tick().then(() => "pending")]);
  assert.equal(outcome, "pending", "the caller never sees a result");
  assert.equal(location.href, "/login?next=" + encodeURIComponent("#/i/GC%3DF"));
  delete globalThis.location;
});

test("no redirect loop when already on the login page (/login or /login.html)", async () => {
  for (const pathname of ["/login", "/login.html", "/login/"]) {
    const api = await fresh();
    globalThis.location = { hash: "", href: `http://x${pathname}`, pathname, hostname: "trader.pages.dev" };
    mockFetch({ "/api/state": { status: 401, body: { error: "auth" } } });
    api.getState();
    await tick();
    assert.equal(location.href, `http://x${pathname}`, pathname);
  }
  delete globalThis.location;
});

test("getInst uses the slug, memoizes hits and retries misses", async () => {
  const api = await fresh();
  const calls = mockFetch({ "/data/inst/IDX_GSPC.json": { body: { symbol: "^GSPC" } } });
  assert.equal((await api.getInst("^GSPC")).symbol, "^GSPC");
  await api.getInst("^GSPC");
  assert.equal(calls.length, 1);
  assert.equal(await api.getInst("NOPE"), null);
  assert.equal(await api.getInst("NOPE"), null);
  assert.equal(calls.length, 3, "a miss is not memoized");
  assert.equal(await api.getInst(""), null);
});

test("getLive: null when missing or empty, the bundle otherwise", async () => {
  let api = await fresh();
  mockFetch({});
  assert.equal(await api.getLive(), null);
  api = await fresh();
  mockFetch({ "/api/live": { body: { schema: 1, radar: [], market: [], news: [], calendar: [], earnings: [], mood: {}, meta: {} } } });
  assert.equal(await api.getLive(), null);
  api = await fresh();
  mockFetch({ "/api/live": { body: { schema: 1, radar: [{ id: 1 }], news: [] } } });
  const live = await api.getLive();
  assert.equal(live.radar.length, 1);
  assert.deepEqual(live.calendar, [], "missing lists default to []");
});

test("getKB: memoized, null when missing", async () => {
  const api = await fresh();
  const calls = mockFetch({ "/data/kb/ui.json": { body: { disclaimer: "x" } } });
  assert.equal((await api.getKB("ui")).disclaimer, "x");
  await api.getKB("ui");
  assert.equal(await api.getKB("glossary"), null);
  assert.equal(await api.getKB("glossary"), null);
  assert.equal(calls.length, 2, "both the hit and the 404 are memoized");
});

test("state: GET null when unavailable, PUT returns the stored doc or throws", async () => {
  const api = await fresh();
  const calls = mockFetch((url, opts) => {
    if (url !== "/api/state") return null;
    if (opts.method === "PUT") {
      const doc = JSON.parse(opts.body);
      return doc.evil ? { status: 400, body: { error: "bad" } } : { body: { ...doc, updated_at: "2026-12-07T10:00:00Z" } };
    }
    return null;
  });
  assert.equal(await api.getState(), null);
  const stored = await api.putState({ v: 1, stars: ["NVDA"] });
  assert.equal(stored.updated_at, "2026-12-07T10:00:00Z");
  const put = calls.find((c) => c.opts.method === "PUT");
  assert.equal(put.opts.headers["Content-Type"], "application/json");
  await assert.rejects(api.putState({ evil: 1 }), (e) => e.status === 400);
});

test("isLocal checks the hostname only when called", async () => {
  const api = await fresh();
  assert.equal(api.isLocal(), false, "no location in node");
  globalThis.location = { hostname: "127.0.0.1", hash: "" };
  assert.equal(api.isLocal(), true);
  globalThis.location = { hostname: "localhost", hash: "" };
  assert.equal(api.isLocal(), true);
  globalThis.location = { hostname: "trader-ab12.pages.dev", hash: "" };
  assert.equal(api.isLocal(), false);
  delete globalThis.location;
});

test("findInstrument indexes latest by symbol", async () => {
  const api = await fresh();
  const latest = { instruments: [{ s: "NVDA", n: "Nvidia" }, { s: "GC=F", n: "Aur" }] };
  assert.equal(api.findInstrument(latest, "GC=F").n, "Aur");
  assert.equal(api.findInstrument(latest, "XYZ"), null);
  assert.equal(api.findInstrument(null, "NVDA"), null);
});

test("a new analysis empties the instrument cache; the same one keeps the latest object", async () => {
  const api = await fresh();
  let gen = "2026-12-07T21:35:00Z";
  let advice = "old";
  const calls = mockFetch((url) => {
    if (url === "/data/latest.json") return { body: { schema: 1, generated_at: gen } };
    if (url === "/data/inst/NVDA.json") return { body: { symbol: "NVDA", advice } };
    return null;
  });
  const first = await api.getLatest();
  assert.equal((await api.getInst("NVDA")).advice, "old");
  const same = await api.getLatest(true);
  assert.equal(same, first, "unchanged generated_at -> same object");
  await api.getInst("NVDA");
  assert.equal(calls.filter((c) => c.url.startsWith("/data/inst/")).length, 1, "still cached");
  gen = "2026-12-08T21:35:00Z";
  advice = "new";
  const next = await api.getLatest(true);
  assert.notEqual(next, first);
  assert.equal((await api.getInst("NVDA")).advice, "new", "refetched after the new analysis");
});

test("the timeout also covers reading the body", async () => {
  const api = await fresh();
  globalThis.fetch = async (_url, opts = {}) => ({
    ok: true, status: 200, headers: new Headers(),
    json: () => new Promise((_resolve, reject) => {
      opts.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    }),
  });
  const started = Date.now();
  await assert.rejects(api.request("/slow.json", { timeout: 60 }), (e) => e.offline === true);
  assert.ok(Date.now() - started < 2000);
  assert.equal(api.isOffline(), true);
});
