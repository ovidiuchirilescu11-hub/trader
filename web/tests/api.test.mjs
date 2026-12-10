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

test("getDayPlan: normalizes the answer, is cached for a minute and refetches when forced", async () => {
  const api = await fresh();
  const calls = mockFetch({
    "/api/dayplan": { body: { eu: { date: "2026-12-10", items: [{ s: "A" }], skipped: "x" }, us: null, recent: [{ s: "A" }] } },
  });
  assert.equal(api.lastDayPlan(), undefined, "nothing known before the first answer");
  const a = await api.getDayPlan();
  assert.equal(a.us, null);
  assert.equal(a.eu.items.length, 1);
  assert.deepEqual(a.eu.skipped, [], "a list that is not a list becomes []");
  assert.equal(a.eu.paper, null, "a missing summary is null");
  assert.equal(a.recent.length, 1);
  assert.equal(await api.getDayPlan(), a, "cached");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "/api/dayplan");
  assert.equal(calls[0].opts.cache, "no-cache");
  await api.getDayPlan(true);
  assert.equal(calls.length, 2, "force refetches");
  assert.equal(api.lastDayPlan().eu.date, "2026-12-10");
});

test("getDayPlan: items that are not a list are kept as they came, never turned into an empty plan", async () => {
  for (const items of ["x", null, 5, {}, { 0: { s: "A" } }]) {
    const api = await fresh();
    mockFetch({ "/api/dayplan": { body: { eu: { date: "2026-12-10", items }, us: { date: "2026-12-10" }, recent: [] } } });
    const got = await api.getDayPlan();
    assert.deepEqual(got.eu.items, items, `eu.items ${JSON.stringify(items)} stays as it is`);
    assert.equal(Array.isArray(got.eu.items), false, "so the card can tell a damaged plan from an empty one");
    assert.equal("items" in got.us && got.us.items !== undefined, false, "a plan without items is not given []");
  }
  const api = await fresh();
  mockFetch({ "/api/dayplan": { body: { eu: { date: "2026-12-10", items: [] }, us: null, recent: [] } } });
  assert.deepEqual((await api.getDayPlan()).eu.items, [], "an empty list is an empty plan");
});

test("getDayPlan: no plan yet is empty but readable; a request that fails is null, never a rejection", async () => {
  let api = await fresh();
  mockFetch({ "/api/dayplan": { body: { eu: null, us: null, recent: [] } } });
  assert.deepEqual(await api.getDayPlan(), { eu: null, us: null, recent: [] });
  const failing = [
    {}, // 404
    { "/api/dayplan": { status: 500, body: { error: "server" } } },
    { "/api/dayplan": { body: "<html>not json</html>" } },
    { "/api/dayplan": { body: [] } },
    { "/api/dayplan": { body: "null" } },
  ];
  for (const routes of failing) {
    api = await fresh();
    mockFetch(routes);
    assert.equal(await api.getDayPlan(), null, JSON.stringify(routes));
    assert.equal(api.lastDayPlan(), undefined);
  }
  api = await fresh();
  mockFetch(() => new TypeError("Failed to fetch"));
  assert.equal(await api.getDayPlan(), null);
  assert.equal(api.isOffline(), true, "a dead network still marks the app offline");
});

test("getDayPlan: a failed refresh keeps the last good answer", async () => {
  const api = await fresh();
  mockFetch({ "/api/dayplan": { body: { eu: { date: "2026-12-10" }, us: null, recent: [] } } });
  const good = await api.getDayPlan();
  assert.equal(good.eu.date, "2026-12-10");
  mockFetch({ "/api/dayplan": { status: 503, body: { error: "server" } } });
  assert.equal(await api.getDayPlan(true), good);
  assert.equal(api.lastDayPlan(), good);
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

// ---- live prices (M3 T10a) ----------------------------------------------------------------------------------

const BARS = { t: [1796741940], o: [130.38], h: [130.81], l: [130.15], c: [130.7696], v: [1032952], last: 131, last_t: 1796742130, ch_pct: 0.1, delayed_min: 0, src: "yahoo" };

test("getQuote asks /api/quote for one symbol and interval, never from the HTTP cache", async () => {
  const api = await fresh();
  const calls = mockFetch((url) => (url.startsWith("/api/quote?") ? { body: BARS } : null));
  assert.deepEqual(await api.getQuote("^GSPC", "1m"), BARS);
  assert.equal(calls[0].url, "/api/quote?s=%5EGSPC&i=1m");
  assert.equal(calls[0].opts.cache, "no-store");
  await api.getQuote("GC=F", "15m");
  assert.equal(calls[1].url, "/api/quote?s=GC%3DF&i=15m");
  assert.equal(calls.length, 2, "never memoized: every poll asks");
});

test("getQuote rejects a 503 with the server's Romanian message, and an answer without bars", async () => {
  const api = await fresh();
  mockFetch(() => ({ status: 503, body: { error: "Prețul live nu e disponibil acum. Încearcă din nou peste un minut." } }));
  await assert.rejects(api.getQuote("NVDA", "1m"), (e) => e.status === 503 && /disponibil/.test(e.data.error));
  assert.equal(api.isOffline(), false, "a 503 is not the device being offline");
  for (const body of [{ t: "x" }, [], { o: [1] }]) {
    mockFetch(() => ({ body }));
    await assert.rejects(api.getQuote("NVDA", "1m"), (e) => e.name === "ApiError", JSON.stringify(body));
  }
});

test("getQuotes asks /api/quotes once for the list; an empty list asks nothing", async () => {
  const api = await fresh();
  const answer = { "GC=F": { last: 3808.7, t: 1796741547, ch_pct: 0.63, delayed_min: 10 } };
  const calls = mockFetch((url) => (url.startsWith("/api/quotes?") ? { body: answer } : null));
  assert.deepEqual(await api.getQuotes(["GC=F", "^GSPC"]), answer);
  assert.equal(calls[0].url, "/api/quotes?s=GC%3DF,%5EGSPC");
  assert.equal(calls[0].opts.cache, "no-store");
  assert.deepEqual(await api.getQuotes([]), {});
  assert.equal(calls.length, 1);
  mockFetch(() => ({ body: [1, 2] }));
  await assert.rejects(api.getQuotes(["NVDA"]), (e) => e.name === "ApiError");
});

test("a live-price poll that times out does not mark the app offline (a slow Yahoo is not a dead connection)", async (t) => {
  const api = await fresh();
  t.mock.timers.enable({ apis: ["setTimeout"] });
  globalThis.fetch = (_url, opts = {}) => new Promise((_resolve, reject) => {
    opts.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  });
  const one = api.getQuote("NVDA", "1m");
  const many = api.getQuotes(["NVDA", "AAPL"]);
  t.mock.timers.tick(15_000);
  await assert.rejects(one, (e) => e.name === "ApiError" && e.offline === false && /lentă/.test(e.message));
  await assert.rejects(many, (e) => e.name === "ApiError" && e.offline === false);
  assert.equal(api.isOffline(), false);
  // the device without a network is still offline, live prices or not
  mockFetch(() => new TypeError("Failed to fetch"));
  await assert.rejects(api.getQuotes(["NVDA"]), (e) => e.offline === true);
  assert.equal(api.isOffline(), true);
  // and any other request that times out still says so
  globalThis.fetch = (_url, opts = {}) => new Promise((_resolve, reject) => {
    opts.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  });
  api.markOffline(false);
  const data = api.request("/data/latest.json", { timeout: 50 });
  t.mock.timers.tick(50);
  await assert.rejects(data, (e) => e.offline === true);
  assert.equal(api.isOffline(), true);
});

test("getLive: prov (the radar's provisional verdicts) is always an object", async () => {
  const entry = { v: "W", sc: 50, cf: "S", hl: "Niciun semnal puternic", t: "2026-12-08T15:30:00Z" };
  let api = await fresh();
  mockFetch({ "/api/live": { body: { schema: 1, radar: [{ id: 1 }], prov: { NVDA: entry } } } });
  assert.deepEqual((await api.getLive()).prov, { NVDA: entry });
  for (const prov of [undefined, null, [entry], "x", 3]) {
    api = await fresh();
    mockFetch({ "/api/live": { body: { schema: 1, radar: [{ id: 1 }], prov } } });
    assert.deepEqual((await api.getLive()).prov, {}, `prov: ${JSON.stringify(prov)}`);
  }
  api = await fresh();
  mockFetch({ "/api/live": { body: { schema: 1, prov: { NVDA: entry } } } });
  assert.equal(await api.getLive(), null, "a bundle with only verdicts in it is still \"not available yet\"");
});
