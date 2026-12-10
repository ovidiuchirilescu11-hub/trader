// PWA pieces: the service worker's precache list matches web/, its caching rules behave as
// documented (run in a vm sandbox against fake fetch/caches/timers/clock), the manifest and icon
// files agree, and the login and 404 pages only use public assets.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import vm from "node:vm";
import { inflateSync } from "node:zlib";
import { LOGO } from "../lib/icons.js";

const WEB = new URL("../", import.meta.url);
const read = (rel) => readFileSync(new URL(rel, WEB), "utf8");
const SW_SRC = read("sw.js");
const ORIGIN = "https://trader.test";

// ---- sandbox ------------------------------------------------------------------------------

function res(body = "", { status = 200, headers = {}, type = "basic", redirected = false } = {}) {
  const r = new Response([204, 304].includes(status) || status < 200 ? null : body, { status: Math.max(status, 200), headers });
  Object.defineProperty(r, "status", { value: status });
  Object.defineProperty(r, "type", { value: type });
  Object.defineProperty(r, "redirected", { value: redirected });
  return r;
}

class FakeCache {
  constructor() { this.map = new Map(); this.puts = 0; }
  key(req) { return new URL(typeof req === "string" ? req : req.url, ORIGIN).href; }
  async match(req) {
    const hit = this.map.get(this.key(req));
    return hit ? new Response(hit.body, { status: hit.status, headers: hit.headers }) : undefined;
  }
  async put(req, response) {
    const body = await response.text();
    const k = this.key(req);
    this.map.delete(k); // like the Cache API: a new write goes to the end
    this.map.set(k, { body, status: response.status, headers: [...response.headers] });
    this.puts += 1;
  }
  async keys() { return [...this.map.keys()].map((u) => new Request(u)); }
  async delete(req) { return this.map.delete(this.key(req)); }
  paths() { return [...this.map.keys()].map((u) => new URL(u).pathname).sort(); }
  body(path) { return this.map.get(new URL(path, ORIGIN).href)?.body; }
}

class FakeCaches {
  constructor() { this.stores = new Map(); }
  async open(name) {
    if (!this.stores.has(name)) this.stores.set(name, new FakeCache());
    return this.stores.get(name);
  }
  async keys() { return [...this.stores.keys()]; }
  async delete(name) { return this.stores.delete(name); }
}

/**
 * Fresh worker: routes maps a path to a Response factory (or an Error to throw, or "hang").
 * `caches` and `clock` can be shared to simulate the worker being stopped and started again.
 */
function loadWorker(routes = {}, { caches = new FakeCaches(), clock = { now: 1_765_000_000_000 }, src = SW_SRC } = {}) {
  const calls = [];
  const net = { down: false };
  const fetch = async (input, init = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, ORIGIN);
    calls.push({ path: url.pathname, input, init });
    if (net.down) throw new TypeError("Failed to fetch");
    const route = routes[url.pathname];
    const out = typeof route === "function" ? route() : route;
    if (out instanceof Error) throw out;
    if (out === "hang") return new Promise(() => {});
    return out ?? res("missing", { status: 404 });
  };
  // Timers: the 8 s network limit only fires when a test says so; anything shorter runs at once.
  const held = [];
  const setTimeoutFake = (fn, ms) => {
    if (ms >= 5000) {
      const t = { fn, ms, cleared: false };
      held.push(t);
      return t;
    }
    return setImmediate(fn);
  };
  const clearTimeoutFake = (t) => {
    if (t && typeof t === "object" && "cleared" in t) t.cleared = true;
    else clearImmediate(t);
  };
  const listeners = {};
  const w = { calls, net, caches, clock, listeners, skipped: false, claimed: false };
  const self = {
    location: new URL(`${ORIGIN}/sw.js`),
    navigator: { onLine: true },
    addEventListener: (type, fn) => { listeners[type] = fn; },
    skipWaiting: () => { w.skipped = true; return Promise.resolve(); },
    clients: { claim: () => { w.claimed = true; return Promise.resolve(); } },
  };
  w.self = self;
  w.ctx = vm.createContext({
    self, caches, fetch, Request, Response, Headers, URL, console,
    Date: { now: () => clock.now },
    setTimeout: setTimeoutFake, clearTimeout: clearTimeoutFake,
  });
  vm.runInContext(src, w.ctx, { filename: "sw.js" });
  w.get = (name) => vm.runInContext(name, w.ctx);
  w.fireTimeouts = () => { for (const t of held.splice(0)) if (!t.cleared) t.fn(); };
  w.cache = () => caches.open(w.get("CACHE"));
  return w;
}

const tick = () => new Promise((r) => setImmediate(r));

async function settle(waits) {
  let seen = -1;
  while (seen !== waits.length) {
    seen = waits.length;
    await Promise.allSettled(waits);
    await tick();
  }
}

/** Dispatch a fetch event -> {handled, response: Promise|undefined, done(): all waitUntil settled}. */
function dispatch(w, request) {
  const waits = [];
  let response;
  w.listeners.fetch({
    request,
    respondWith: (p) => { response = Promise.resolve(p); },
    waitUntil: (p) => { waits.push(Promise.resolve(p)); },
  });
  return {
    handled: response !== undefined,
    response,
    done: async () => { if (response) await response.catch(() => {}); await settle(waits); },
  };
}

async function lifecycle(w, type) {
  const waits = [];
  w.listeners[type]({ waitUntil: (p) => waits.push(Promise.resolve(p)) });
  await settle(waits);
}

const get = (path, init) => new Request(new URL(path, ORIGIN), init);
const nav = (path) => ({ url: new URL(path, ORIGIN).href, method: "GET", mode: "navigate", cache: "default", headers: new Headers() });
const offlineHeader = (r) => r.headers.get("x-trader-offline");

/** Whether a promise is still pending after the microtask queue and one macrotask have run. */
async function pending(promise) {
  let done = false;
  promise.then(() => { done = true; }, () => { done = true; });
  await tick();
  await tick();
  return !done;
}

// ---- precache list ------------------------------------------------------------------------

function filesUnder(rel) {
  const dir = new URL(rel, WEB);
  if (!existsSync(dir)) return [];
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = new URL(name, dir);
    if (statSync(p).isDirectory()) out.push(...filesUnder(`${rel}${name}/`));
    else out.push(`/${rel}${name}`);
  }
  return out;
}

test("every precached file exists in web/", () => {
  const w = loadWorker();
  const listed = [...w.get("SHELL"), ...w.get("WARM").filter((p) => !p.startsWith("/data/"))];
  for (const path of listed) {
    const file = path === "/" ? "index.html" : path.slice(1);
    assert.ok(existsSync(new URL(file, WEB)), `${path} is precached by web/sw.js but web/${file} does not exist`);
  }
});

test("every file under web/lib/, web/views/ and web/icons/ is precached", () => {
  const shell = new Set(loadWorker().get("SHELL"));
  for (const path of [...filesUnder("lib/"), ...filesUnder("views/"), ...filesUnder("icons/")]) {
    assert.ok(shell.has(path), `web${path} is not precached: add "${path}" to SHELL in web/sw.js`);
  }
});

test("the shell list never includes paths that must not be cached", () => {
  const w = loadWorker();
  const never = w.get("NEVER");
  for (const path of [...w.get("SHELL"), ...w.get("WARM")]) {
    assert.ok(!never.some((n) => path === n || path.startsWith(n + "/")), path);
  }
  assert.match(w.get("CACHE"), /^trader-shell-v\d+$/);
});

test("the offline header is the one lib/api.js reads", () => {
  assert.equal(loadWorker().get("OFFLINE_HEADER").toLowerCase(), "x-trader-offline");
  assert.match(read("lib/api.js"), /get\?\.\("x-trader-offline"\) === "1"/);
});

// ---- lifecycle ----------------------------------------------------------------------------

test("install saves each file on its own: one missing file does not block the rest", async () => {
  const routes = {};
  const w0 = loadWorker();
  for (const p of [...w0.get("SHELL"), ...w0.get("WARM")]) routes[p] = () => res(`body ${p}`);
  routes["/styles.css"] = () => res("gone", { status: 404 });
  routes["/lib/ui.js"] = () => new TypeError("Failed to fetch");
  const w = loadWorker(routes);
  await lifecycle(w, "install");
  assert.equal(w.skipped, true, "skipWaiting on install");
  const cached = (await w.cache()).paths();
  assert.ok(!cached.includes("/styles.css") && !cached.includes("/lib/ui.js"));
  for (const p of [...w.get("SHELL"), ...w.get("WARM")]) {
    if (p !== "/styles.css" && p !== "/lib/ui.js") assert.ok(cached.includes(p), `${p} precached`);
  }
  assert.ok(w.calls.every((c) => c.init.cache === "no-cache"), "precache revalidates with the server");
});

test("activate drops older trader-shell caches only, then claims the open pages", async () => {
  const w = loadWorker();
  await w.caches.open("trader-shell-v0");
  await w.caches.open("other-app");
  await w.cache();
  await lifecycle(w, "activate");
  assert.deepEqual((await w.caches.keys()).sort(), ["other-app", w.get("CACHE")].sort());
  assert.equal(w.claimed, true);
});

// ---- routing ------------------------------------------------------------------------------

test("requests that must never be cached are not intercepted", () => {
  const w = loadWorker();
  const untouched = [
    get("/data/latest.json", { method: "POST", body: "{}" }),
    get("/api/state"), get("/api/state", { method: "PUT", body: "{}" }),
    get("/api/login", { method: "POST", body: "{}" }), get("/api/logout", { method: "POST" }),
    get("/api/scan"), get("/api/intra?s=AAPL"), get("/sw.js"), get("/login.html"), get("/ghid.pdf"),
    get("/api/inst/3"), get("/api/dayplan"), new Request("https://cdn.example/lib.js"),
    nav("/login.html"), nav("/login"), nav("/dev/chart.html"), nav("/404.html"),
  ];
  for (const r of untouched) assert.equal(dispatch(w, r).handled, false, `${r.method} ${r.url} (${r.mode})`);
  const handled = [
    nav("/"), nav("/index.html"), get("/app.js"), get("/styles.css"), get("/lib/ui.js"), get("/views/azi.js"),
    get("/icons/icon.svg"), get("/vendor/lightweight-charts.standalone.production.js"), get("/manifest.webmanifest"),
    get("/data/latest.json"), get("/api/live"), get("/data/kb/ui.json"), get("/data/inst/AAPL.json"),
  ];
  for (const r of handled) assert.equal(dispatch(w, r).handled, true, `${r.method} ${r.url}`);
});

test("live prices are never cached: /api/quote and /api/quotes go straight to the network", async () => {
  const w = loadWorker({ "/api/quote": () => res('{"t":[1]}'), "/api/quotes": () => res('{"NVDA":{"last":1}}') });
  const never = w.get("NEVER");
  assert.ok(never.includes("/api/quote") && never.includes("/api/quotes"), "both live-price routes are in NEVER");
  for (const r of [get("/api/quote?s=NVDA&i=1m"), get("/api/quote"), get("/api/quotes?s=NVDA,AAPL"), get("/api/quote/x")]) {
    assert.equal(dispatch(w, r).handled, false, r.url);
  }
  assert.deepEqual((await w.cache()).paths(), []);
});

test("the day plan is never cached: /api/dayplan goes straight to the network, and its card code is precached", async () => {
  const w = loadWorker({ "/api/dayplan": () => res('{"eu":null,"us":null,"recent":[]}') });
  assert.ok(w.get("NEVER").includes("/api/dayplan"), "in NEVER");
  for (const r of [get("/api/dayplan"), get("/api/dayplan?now=1"), get("/api/dayplan/x")]) assert.equal(dispatch(w, r).handled, false, r.url);
  assert.deepEqual((await w.cache()).paths(), []);
  assert.ok(w.get("SHELL").includes("/lib/dayplan.js"), "the card's code is part of the shell");
  assert.equal(dispatch(w, get("/lib/dayplan.js")).handled, true);
});

test("NEVER wins over the data rules: /api/quote stays out of the cache even if /api/ became a data prefix", () => {
  const src = SW_SRC.replace('const DATA_PREFIXES = ["/data/inst/", "/data/kb/"];', 'const DATA_PREFIXES = ["/data/inst/", "/data/kb/", "/api/"];');
  assert.notEqual(src, SW_SRC, "the DATA_PREFIXES line changed: update this test");
  const w = loadWorker({}, { src });
  assert.equal(dispatch(w, get("/api/quote?s=NVDA&i=1m")).handled, false);
  assert.equal(dispatch(w, get("/api/quotes?s=NVDA")).handled, false);
  assert.equal(dispatch(w, get("/api/dayplan")).handled, false);
  assert.equal(dispatch(w, get("/api/other")).handled, true, "the modified worker does treat /api/ as data");
});

// ---- network first ------------------------------------------------------------------------

test("data online: the network answer is returned as is and saved", async () => {
  const w = loadWorker({ "/data/latest.json": () => res('{"v":2}') });
  const d = dispatch(w, get("/data/latest.json"));
  const r = await d.response;
  assert.equal(await r.text(), '{"v":2}');
  assert.equal(offlineHeader(r), null);
  await d.done();
  assert.equal((await w.cache()).body("/data/latest.json"), '{"v":2}');
  assert.equal(w.calls[0].init.cache, "no-cache", "revalidates with the server");
});

test("data offline: the saved copy comes back marked X-Trader-Offline: 1", async () => {
  const w = loadWorker({ "/data/latest.json": () => res('{"v":1}', { headers: { "Content-Type": "application/json" } }) });
  await dispatch(w, get("/data/latest.json")).done();
  w.net.down = true;
  const r = await dispatch(w, get("/data/latest.json")).response;
  assert.equal(r.status, 200);
  assert.equal(offlineHeader(r), "1");
  assert.equal(r.headers.get("content-type"), "application/json", "original headers kept");
  assert.equal(await r.text(), '{"v":1}');
});

test("offline with nothing saved: the request fails like a network error", async () => {
  const w = loadWorker();
  w.net.down = true;
  await assert.rejects(dispatch(w, get("/api/live")).response);
});

test("instrument detail is network first: a new analysis shows at once, the saved copy only offline", async () => {
  let file = { body: '{"verdict":"CUMPĂRĂ"}', etag: '"day1"' };
  const w = loadWorker({ "/data/inst/NVDA.json": () => res(file.body, { headers: { ETag: file.etag } }) });
  await dispatch(w, get("/data/inst/NVDA.json")).done();
  file = { body: '{"verdict":"VINDE"}', etag: '"day2"' }; // the evening job published a new analysis
  const d = dispatch(w, get("/data/inst/NVDA.json"));
  const r = await d.response;
  assert.equal(await r.text(), '{"verdict":"VINDE"}', "the new analysis, not the saved one");
  assert.equal(offlineHeader(r), null);
  await d.done();
  w.net.down = true;
  const off = await dispatch(w, get("/data/inst/NVDA.json")).response;
  assert.equal(offlineHeader(off), "1");
  assert.equal((await off.json()).verdict, "VINDE");
});

test("never saved: 401, 404, 500, redirected or non-basic answers", async () => {
  const bad = [
    res("auth", { status: 401 }), res("nope", { status: 404 }), res("boom", { status: 500 }),
    res("<login>", { redirected: true }), res("x", { type: "cors" }), res("x", { type: "opaque" }),
    res("", { status: 204 }),
  ];
  for (const answer of bad) {
    const w = loadWorker({ "/data/kb/ui.json": () => answer });
    const d = dispatch(w, get("/data/kb/ui.json"));
    await d.response;
    await d.done();
    assert.deepEqual((await w.cache()).paths(), [], `status ${answer.status}, type ${answer.type}, redirected ${answer.redirected}`);
  }
});

test("a 5xx answer falls back to the saved copy (marked offline), or passes through", async () => {
  let answer = () => res("v1");
  const w = loadWorker({ "/app.js": () => answer() });
  await dispatch(w, get("/app.js")).done();
  answer = () => res("bad gateway", { status: 502 });
  const r = await dispatch(w, get("/app.js")).response;
  assert.equal(await r.text(), "v1");
  assert.equal(offlineHeader(r), "1");
  const fresh = loadWorker({ "/app.js": () => res("bad gateway", { status: 502 }) });
  assert.equal((await dispatch(fresh, get("/app.js")).response).status, 502);
});

test("a network slower than 8 s gives way to the saved copy", async () => {
  let answer = () => res("v1");
  const w = loadWorker({ "/data/latest.json": () => answer() });
  await dispatch(w, get("/data/latest.json")).done();
  answer = () => "hang";
  const d = dispatch(w, get("/data/latest.json"));
  assert.ok(await pending(d.response), "waits for the network first");
  assert.equal(w.get("NET_TIMEOUT_MS"), 8000);
  w.fireTimeouts();
  const r = await d.response;
  assert.equal(await r.text(), "v1");
  assert.equal(offlineHeader(r), "1");
});

test("a dead network costs one 8 s wait: for 30 s saved copies then answer after a 0.5 s grace", async () => {
  let hang = false;
  const routes = {};
  for (const p of ["/app.js", "/lib/ui.js", "/data/latest.json", "/data/inst/NVDA.json"]) {
    routes[p] = () => (hang ? "hang" : res(`saved ${p}`));
  }
  const w = loadWorker(routes);
  for (const p of Object.keys(routes)) await dispatch(w, get(p)).done();
  hang = true;
  const first = dispatch(w, get("/app.js"));
  assert.ok(await pending(first.response), "the first request waits for the network");
  w.fireTimeouts();
  assert.equal(offlineHeader(await first.response), "1");
  for (const p of ["/lib/ui.js", "/data/latest.json", "/data/inst/NVDA.json"]) {
    const d = dispatch(w, get(p));
    assert.ok(!(await pending(d.response)), `${p} answers without the 8 s wait while the network counts as down`);
    assert.equal(w.get("DOWN_GRACE_MS"), 500);
    const r = await d.response;
    assert.equal(await r.text(), `saved ${p}`);
    assert.equal(offlineHeader(r), "1");
  }
  assert.equal(w.calls.filter((c) => c.path === "/lib/ui.js").length, 2, "the request still goes out behind");
  assert.equal(w.get("DOWN_HOLD_MS"), 30_000);
  w.clock.now += 30_001;
  const late = dispatch(w, get("/lib/ui.js"));
  assert.ok(await pending(late.response), "30 s later the network is tried first again");
  w.fireTimeouts();
  assert.equal(offlineHeader(await late.response), "1");
});

test("within the spell a network that answers at once still wins, and ends the spell", async () => {
  let body = "v1";
  let hang = false;
  const w = loadWorker({ "/data/latest.json": () => (hang ? "hang" : res(body, { headers: { ETag: `"${body}"` } })) });
  await dispatch(w, get("/data/latest.json")).done();
  w.net.down = true;
  assert.equal(offlineHeader(await dispatch(w, get("/data/latest.json")).response), "1", "failure noted");
  w.net.down = false;
  body = "v2";
  const r = await dispatch(w, get("/data/latest.json")).response;
  assert.equal(await r.text(), "v2", "the network is back: the new data, not the saved copy");
  assert.equal(offlineHeader(r), null);
  hang = true; // the spell is over, so a hung request waits for the full 8 s limit again
  const d = dispatch(w, get("/data/latest.json"));
  assert.ok(await pending(d.response));
  w.fireTimeouts();
  assert.equal(offlineHeader(await d.response), "1");
});

test("an expired session right after an offline spell still reaches the page as a 401", async () => {
  let answer = () => res('{"verdict":"CUMPĂRĂ"}');
  const w = loadWorker({ "/data/inst/NVDA.json": () => answer() });
  await dispatch(w, get("/data/inst/NVDA.json")).done();
  w.net.down = true;
  await dispatch(w, get("/data/inst/NVDA.json")).response; // offline: saved copy, spell starts
  w.net.down = false;
  answer = () => res('{"error":"auth"}', { status: 401 });
  const d = dispatch(w, get("/data/inst/NVDA.json"));
  assert.equal((await d.response).status, 401);
  await d.done();
  assert.deepEqual(await w.caches.keys(), [], "and the saved copies are gone");
});

test("an unchanged file is not rewritten (same ETag, or same Last-Modified + length)", async () => {
  for (const headers of [{ ETag: '"abc"' }, { "Last-Modified": "Mon, 07 Dec 2026 10:00:00 GMT", "Content-Length": "2" }]) {
    let body = "v1";
    let h = headers;
    const w = loadWorker({ "/lib/ui.js": () => res(body, { headers: h }) });
    await dispatch(w, get("/lib/ui.js")).done();
    await dispatch(w, get("/lib/ui.js")).done();
    const cache = await w.cache();
    assert.equal(cache.puts, 1, `same version not rewritten (${Object.keys(headers)})`);
    body = "v2";
    h = headers.ETag ? { ETag: '"def"' } : { ...headers, "Last-Modified": "Mon, 07 Dec 2026 11:00:00 GMT" };
    await dispatch(w, get("/lib/ui.js")).done();
    assert.equal(cache.puts, 2);
    assert.equal(cache.body("/lib/ui.js"), "v2");
  }
});

test("at most 100 instrument files are kept: the most recently written ones", async () => {
  const etag = {};
  const routes = {};
  for (let i = 0; i < 106; i++) routes[`/data/inst/S${i}.json`] = () => res(`{"i":${i}}`, { headers: { ETag: `"${etag[i] ?? i}"` } });
  const w = loadWorker(routes);
  const instPaths = async () => (await w.cache()).paths().filter((p) => p.startsWith("/data/inst/"));
  for (let i = 0; i < 105; i++) {
    w.clock.now += 1000;
    await dispatch(w, get(`/data/inst/S${i}.json`)).done();
  }
  let kept = await instPaths();
  assert.equal(w.get("INST_MAX"), 100);
  assert.equal(kept.length, 100);
  assert.ok(!kept.includes("/data/inst/S4.json") && kept.includes("/data/inst/S5.json"), "the 5 oldest went");
  etag[5] = "new analysis"; // rewritten: S5 is now the newest, so S6 is the next to go
  w.clock.now += 1000;
  await dispatch(w, get("/data/inst/S5.json")).done();
  w.clock.now += 1000;
  await dispatch(w, get("/data/inst/S105.json")).done();
  kept = await instPaths();
  assert.equal(kept.length, 100);
  assert.ok(kept.includes("/data/inst/S5.json") && !kept.includes("/data/inst/S6.json"));
});

// ---- the session ends ----------------------------------------------------------------------------

test("a 401 for data reaches the page and deletes every saved copy", async () => {
  for (const path of ["/data/latest.json", "/data/inst/NVDA.json", "/data/kb/ui.json", "/api/live"]) {
    let answer = () => res("{}");
    const w = loadWorker({ [path]: () => answer(), "/app.js": () => res("app") });
    await dispatch(w, get("/app.js")).done();
    await dispatch(w, get(path)).done();
    await w.caches.open("trader-shell-v0");
    await w.caches.open("other-app");
    answer = () => res('{"error":"auth"}', { status: 401 });
    const d = dispatch(w, get(path));
    const r = await d.response;
    assert.equal(r.status, 401, `${path}: the page sees the 401 (and goes to the login page)`);
    assert.equal(offlineHeader(r), null);
    await d.done();
    assert.deepEqual(await w.caches.keys(), ["other-app"], `${path}: saved copies deleted`);
  }
});

test("the home page sent to the login page deletes every saved copy; /index.html's own redirect does not", async () => {
  const w = loadWorker({ "/": () => res("", { status: 302, type: "opaqueredirect" }), "/app.js": () => res("app") });
  await dispatch(w, get("/app.js")).done();
  const d = dispatch(w, nav("/"));
  assert.equal((await d.response).type, "opaqueredirect", "the redirect reaches the browser as is");
  await d.done();
  assert.deepEqual(await w.caches.keys(), []);
  // Cloudflare Pages answers /index.html with a redirect to "/": not a sign of a lost session.
  const w2 = loadWorker({ "/index.html": () => res("", { status: 308, type: "opaqueredirect" }), "/app.js": () => res("app") });
  await dispatch(w2, get("/app.js")).done();
  await dispatch(w2, nav("/index.html")).done();
  assert.deepEqual((await w2.cache()).paths(), ["/app.js"]);
});

// ---- navigations ----------------------------------------------------------------------------

test("page navigation: the browser's own request goes out; the page is saved as /", async () => {
  const w = loadWorker({ "/": () => res("<html>v2</html>", { headers: { ETag: '"p2"' } }) });
  const request = nav("/");
  const d = dispatch(w, request);
  const r = await d.response;
  assert.equal(await r.text(), "<html>v2</html>");
  assert.equal(w.calls[0].input, request, "same request object (keeps redirect: manual)");
  assert.deepEqual(w.calls[0].init, {});
  await d.done();
  assert.equal((await w.cache()).body("/"), "<html>v2</html>");
});

test("page navigation offline: the saved page (/ or /index.html), marked offline", async () => {
  const w = loadWorker({ "/index.html": () => res("<html>shell</html>") });
  await lifecycle(w, "install");
  w.net.down = true;
  const r = await dispatch(w, nav("/index.html")).response;
  assert.equal(await r.text(), "<html>shell</html>");
  assert.equal(offlineHeader(r), "1");
});

test("an online page load refreshes the saved shell in the background", async () => {
  const routes = { "/": () => res("<html></html>") };
  const w0 = loadWorker();
  for (const p of w0.get("SHELL")) if (p !== "/") routes[p] = () => res(`body ${p}`);
  const w = loadWorker(routes);
  await dispatch(w, nav("/")).done();
  const cached = (await w.cache()).paths();
  for (const p of w.get("SHELL")) assert.ok(cached.includes(p), `${p} refreshed`);
});

test("the 15-minute shell refresh is remembered across worker restarts", async () => {
  const routes = { "/": () => res("<html></html>") };
  for (const p of loadWorker().get("SHELL")) if (p !== "/") routes[p] = () => res(`body ${p}`);
  const caches = new FakeCaches();
  const clock = { now: 1_765_000_000_000 };
  const refreshed = async (minutesLater) => {
    clock.now += minutesLater * 60_000;
    const w = loadWorker(routes, { caches, clock }); // the idle worker was stopped: a new one starts
    await dispatch(w, nav("/")).done();
    return w.calls.some((c) => c.path === "/lib/ui.js");
  };
  assert.equal(await refreshed(0), true, "first page load: refresh");
  assert.equal(await refreshed(5), false, "5 minutes later, new worker: no refresh");
  assert.equal(await refreshed(11), true, "16 minutes after the first: refresh again");
});

// ---- manifest and icons -------------------------------------------------------------------------
// The app icon is the "T-triangle" monogram, drawn by tools/make_icons.py: a white T that is also a
// hammer candle, next to the green buy triangle, on a dark tile.

function pngSize(rel) {
  const b = readFileSync(new URL(rel, WEB));
  assert.equal(b.subarray(1, 4).toString("latin1"), "PNG", `${rel} is a PNG`);
  return [b.readUInt32BE(16), b.readUInt32BE(20), b[25]];
}

/** Decodes an 8-bit RGB/RGBA PNG (what tools/make_icons.py writes) -> {w, h, px: RGBA bytes}. */
function decodePng(buf) {
  assert.equal(buf.subarray(0, 8).toString("latin1"), "\x89PNG\r\n\x1a\n", "PNG signature");
  let ihdr;
  const idat = [];
  for (let pos = 8; pos < buf.length;) {
    const len = buf.readUInt32BE(pos);
    const kind = buf.toString("latin1", pos + 4, pos + 8);
    if (kind === "IHDR") ihdr = buf.subarray(pos + 8, pos + 8 + len);
    else if (kind === "IDAT") idat.push(buf.subarray(pos + 8, pos + 8 + len));
    else if (kind === "IEND") break;
    pos += 12 + len;
  }
  const [w, h, depth, type, interlace] = [ihdr.readUInt32BE(0), ihdr.readUInt32BE(4), ihdr[8], ihdr[9], ihdr[12]];
  assert.ok(depth === 8 && (type === 2 || type === 6) && interlace === 0, "8-bit RGB or RGBA, not interlaced");
  const bpp = type === 6 ? 4 : 3;
  const stride = w * bpp;
  const raw = inflateSync(Buffer.concat(idat));
  assert.equal(raw.length, h * (stride + 1), "image data size");
  const px = Buffer.alloc(w * h * 4, 255);
  let prev = Buffer.alloc(stride);
  for (let y = 0; y < h; y++) {
    const filter = raw[y * (stride + 1)];
    assert.ok(filter <= 4, `PNG filter ${filter}`);
    const row = Buffer.from(raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1)));
    for (let i = 0; i < stride; i++) {
      const a = i >= bpp ? row[i - bpp] : 0;
      const b = prev[i];
      const c = i >= bpp ? prev[i - bpp] : 0;
      const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c);
      row[i] = (row[i] + [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter]) & 255;
    }
    for (let x = 0; x < w; x++) row.copy(px, (y * w + x) * 4, x * bpp, x * bpp + bpp);
    prev = row;
  }
  return { w, h, px };
}

/** The frames of an .ico file: [{size, png}] (PNG-compressed frames, as tools/make_icons.py writes them). */
function icoFrames(rel) {
  const ico = readFileSync(new URL(rel, WEB));
  assert.deepEqual([ico.readUInt16LE(0), ico.readUInt16LE(2)], [0, 1], `${rel} is an icon file`);
  return Array.from({ length: ico.readUInt16LE(4) }, (_, i) => {
    const d = 6 + 16 * i;
    const [w, h, bytes, offset] = [ico[d] || 256, ico[d + 1] || 256, ico.readUInt32LE(d + 8), ico.readUInt32LE(d + 12)];
    assert.equal(w, h, `${rel}: square frames`);
    return { size: w, png: ico.subarray(offset, offset + bytes) };
  });
}

/** The design tokens of web/styles.css (:root), e.g. TOKENS["--bg"] === "#0b0f14". */
const TOKENS = Object.fromEntries([...read("styles.css").match(/:root\s*\{([^}]*)\}/)[1].matchAll(/(--[\w-]+):\s*([^;]+);/g)]
  .map((m) => [m[1], m[2].trim()]));
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const hex = (c) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
/** Colour `top` at opacity `alpha` composited over `under` (RGB arrays). */
const over = (top, alpha, under) => top.map((v, k) => v * alpha + under[k] * (1 - alpha));

/** Every colour of the icon: the app's tokens and the few shades derived from them. */
const PALETTE = (() => {
  const [r, g, b, alpha] = TOKENS["--accent-bg"].match(/[\d.]+/g).map(Number);
  return {
    tile: TOKENS["--bg"],
    glow: hex(over([r, g, b], alpha, rgb(TOKENS["--bg"]))), // the tile's top glow: --accent-bg over --bg
    ink: TOKENS["--strong"], // the T
    inkLow: "#e1e7ee", // the T's wick tip, a whisper darker
    up: TOKENS["--up"], // the buy triangle
    upTop: "#2ebaac", // its gradient, centred on --up
    upLow: "#1e9288",
  };
})();

/** The art of an SVG, element by element: gradients (with their stops) and shapes, whitespace-normalised. */
const parts = (svg) => [...svg.matchAll(/<(linearGradient|radialGradient)\b[\s\S]*?<\/\1>|<(?:rect|path|circle|ellipse|line|polyline|polygon)\b[^>]*\/>/g)]
  .map((m) => m[0].replace(/>\s+</g, "><").replace(/\s+/g, " "));
const viewBox = (svg) => svg.match(/<svg\b[^>]*\sviewBox="([^"]*)"/)[1];
/** All the markup inside an <svg> element, without its <title>, whitespace-normalised. */
const inner = (svg) => svg.slice(svg.indexOf(">", svg.indexOf("<svg")) + 1, svg.lastIndexOf("</svg>"))
  .replace(/<title>[\s\S]*?<\/title>/, "").replace(/>\s+</g, "><").replace(/\s+/g, " ").trim();
/** The only elements the icon art uses: gradients and plain shapes. A wrapper or a reference (a <g> with a
 * transform, opacity or filter, <use>, <mask>, <clipPath>, <filter>, <image>) changes the picture where
 * parts() cannot see it. */
const ART_TAGS = new Set(["svg", "title", "defs", "linearGradient", "radialGradient", "stop", "rect", "path"]);
const tags = (svg) => [...svg.matchAll(/<([A-Za-z][\w:.-]*)/g)].map((m) => m[1]);
/** What the <svg> element itself may carry: size and labels. An opacity, filter, transform or style there
 * changes the art as well. */
const SVG_ATTRS = new Set(["xmlns", "class", "viewBox", "width", "height", "aria-hidden", "focusable", "role", "aria-label"]);
const svgAttrs = (svg) => [...svg.match(/^<svg\b([^>]*)>/)[1].matchAll(/([^\s=]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?/g)]
  .map((m) => m[1]);

/** The logo inlined in login.html / 404.html (their first <svg>). */
function inlineLogo(file) {
  const html = read(file);
  const start = html.indexOf("<svg");
  return html.slice(start, html.indexOf("</svg>", start) + "</svg>".length);
}

test("manifest: valid JSON with the app's identity, and icons that exist at their sizes", () => {
  const m = JSON.parse(read("manifest.webmanifest"));
  assert.equal(m.name, "TRADER");
  assert.equal(m.short_name, "TRADER");
  assert.equal(m.lang, "ro");
  assert.equal(m.start_url, "/#/azi");
  assert.equal(m.scope, "/");
  assert.equal(m.display, "standalone");
  assert.equal(m.background_color, "#0b0f14");
  assert.equal(m.theme_color, "#0b0f14");
  assert.deepEqual(m.icons.map((i) => `${i.purpose} ${i.sizes}`).sort(),
    ["any 192x192", "any 512x512", "maskable 192x192", "maskable 512x512"], "any and maskable, each at 192 and 512");
  for (const icon of m.icons) {
    const [w, h, colorType] = pngSize(icon.src.slice(1));
    assert.equal(`${w}x${h}`, icon.sizes, icon.src);
    assert.equal(icon.type, "image/png", icon.src);
    // any: the rounded tile with transparent corners (RGBA); maskable: full-bleed and opaque (RGB)
    assert.equal(colorType, icon.purpose === "maskable" ? 2 : 6, `${icon.src}: colour type`);
  }
});

test("icon files: apple-touch-icon is 180x180 without alpha, favicons exist", () => {
  const [w, h, colorType] = pngSize("icons/apple-touch-icon.png");
  assert.deepEqual([w, h, colorType], [180, 180, 2], "180x180 RGB (no transparency)");
  assert.deepEqual(pngSize("icons/favicon-32.png").slice(0, 2), [32, 32]);
  for (const f of ["icons/icon.svg", "icons/favicon.svg"]) assert.match(read(f), /^<svg[^>]+viewBox=/);
});

test("icon art: the T-triangle monogram, in the app's own colours", () => {
  assert.equal(PALETTE.glow, "#101c3a", "the glow is --accent-bg over --bg");
  assert.equal(hex(rgb(PALETTE.upTop).map((v, k) => (v + rgb(PALETTE.upLow)[k]) / 2)), PALETTE.up, "the triangle's gradient is centred on --up");
  const allowed = new Set(Object.values(PALETTE));
  const art = {
    "icons/icon.svg": read("icons/icon.svg"),
    "icons/favicon.svg": read("icons/favicon.svg"),
    "lib/icons.js LOGO": LOGO,
    "login.html logo": inlineLogo("login.html"),
    "404.html logo": inlineLogo("404.html"),
  };
  for (const [name, svg] of Object.entries(art)) {
    assert.deepEqual(tags(svg).filter((t) => !ART_TAGS.has(t)), [],
      `${name}: only gradients and plain shapes (no <g>, <use>, <mask>, <clipPath>, <filter>, <image>)`);
    assert.deepEqual(svgAttrs(svg).filter((a) => !SVG_ATTRS.has(a)), [], `${name}: the <svg> element itself only sizes and labels the art`);
    const colours = [...svg.matchAll(/\b(?:fill|stroke|stop-color)="([^"]+)"/g)].map((m) => m[1].toLowerCase())
      .filter((c) => c !== "none" && !c.startsWith("url(#"));
    assert.ok(colours.length > 0, `${name}: colours`);
    for (const c of colours) assert.ok(allowed.has(c), `${name}: ${c} is not one of the icon's colours`);
  }
  const icon = art["icons/icon.svg"];
  const stops = (id) => [...icon.match(new RegExp(`<(linear|radial)Gradient id="${id}"[\\s\\S]*?</\\1Gradient>`))[0]
    .matchAll(/stop-color="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(stops("tr-bg"), [PALETTE.glow, PALETTE.tile], "the tile: --bg, lit from the top by --accent-bg");
  assert.deepEqual(stops("tr-ink"), [PALETTE.ink, PALETTE.inkLow], "the T: white");
  assert.deepEqual(stops("tr-up"), [PALETTE.upTop, PALETTE.upLow], "the triangle: --up");
  assert.deepEqual([...icon.matchAll(/<path fill="url\(#tr-(\w+)\)"/g)].map((m) => m[1]), ["ink", "up"], "the T, then the triangle");
});

test("favicon.svg: the flat vector mark on the 16 px grid, never a pixel-hinted grid", () => {
  const fav = read("icons/favicon.svg");
  assert.match(fav, /^<svg[^>]+viewBox="0 0 16 16"/);
  assert.doesNotMatch(fav, /crispEdges/i, "crispEdges shows stair steps in 2x tabs");
  assert.deepEqual([...fav.matchAll(/<path fill="(#\w+)"/g)].map((m) => m[1]), [PALETTE.ink, PALETTE.up], "a --strong T and an --up triangle");
});

test("maskable icons keep the art inside the 80 % safe circle", () => {
  for (const n of [192, 512]) {
    const { w, px } = decodePng(readFileSync(new URL(`icons/maskable-${n}.png`, WEB)));
    assert.equal(w, n);
    let brightest = 0;
    for (let y = 0; y < n; y++) {
      for (let x = 0; x < n; x++) {
        if (Math.hypot(x + 0.5 - n / 2, y + 0.5 - n / 2) <= 0.4 * n) continue;
        const i = (y * n + x) * 4;
        brightest = Math.max(brightest, px[i], px[i + 1], px[i + 2]);
      }
    }
    assert.ok(brightest < 70, `maskable-${n}.png: only the tile outside the safe circle (brightest ${brightest})`);
  }
});

test("trader.ico: the hand-tuned grids at 16/24/32/48 px, pixel for pixel; the rounded tile at 64/128/256", () => {
  const frames = icoFrames("../launcher/trader.ico");
  assert.deepEqual(frames.map((f) => f.size), [16, 24, 32, 48, 64, 128, 256]);
  const grids = JSON.parse(readFileSync(new URL("../tools/icon_grids.json", WEB), "utf8"));
  assert.deepEqual(Object.keys(grids), ["16", "24", "32", "48"]);
  const LEVEL = { W: 1, V: 0.75, w: 0.5, v: 0.25, G: 1, H: 0.75, g: 0.5, h: 0.25 };
  for (const { size: n, png } of frames) {
    const { w, h, px } = decodePng(png);
    assert.deepEqual([w, h], [n, n], `${n} px frame`);
    assert.equal(px[3], 0, `${n} px frame: transparent corner (rounded tile)`);
    assert.equal(px[((n >> 1) * n + (n >> 1)) * 4 + 3], 255, `${n} px frame: opaque centre`);
    if (!grids[n]) continue;
    // Never a resampled render: every glyph pixel is the grid's colour at the grid's coverage, over
    // the tile (which fades from --accent-bg over --bg at the top to --bg at the bottom).
    for (let y = 0; y < n; y++) {
      const tile = over(rgb(PALETTE.tile), (y + 0.5) / n, rgb(PALETTE.glow));
      for (let x = 0; x < n; x++) {
        const c = grids[n][y][x];
        const got = [...px.subarray((y * n + x) * 4, (y * n + x) * 4 + 4)];
        if (c === ".") {
          assert.ok(Math.max(...got.slice(0, 3)) < 100, `${n} px (${x},${y}): tile only, got ${got}`);
          continue;
        }
        const want = over(rgb("WVwv".includes(c) ? PALETTE.ink : PALETTE.up), LEVEL[c], tile);
        const off = Math.max(255 - got[3], ...want.map((v, k) => Math.abs(got[k] - v)));
        assert.ok(off <= 2, `${n} px (${x},${y}) '${c}': got ${got}, want ${want.map(Math.round)}`);
      }
    }
  }
  assert.ok(frames.find((f) => f.size === 32).png.equals(readFileSync(new URL("icons/favicon-32.png", WEB))),
    "favicon-32.png is the hand-tuned 32 px frame, byte for byte");
});

// ---- login and 404 pages --------------------------------------------------------------------------

/** Every same-origin URL a page loads or links to (attributes and CSS url()). */
function references(html) {
  const refs = [...html.matchAll(/\s(?:src|href|action|poster|data)\s*=\s*"([^"]*)"/g)].map((m) => m[1]);
  refs.push(...[...html.matchAll(/url\(\s*['"]?([^'")]+)/g)].map((m) => m[1]));
  return refs.filter((u) => !/^(data:|#|https?:\/\/www\.w3\.org\/)/.test(u));
}

const PUBLIC = (u) => u === "/manifest.webmanifest" || u.startsWith("/icons/");

test("login.html only uses public assets and carries its own CSS and JS", () => {
  const html = read("login.html");
  for (const u of references(html)) assert.ok(PUBLIC(u), `login.html references ${u}, which needs a session`);
  assert.doesNotMatch(html, /<script[^>]+src=/, "no external scripts");
  assert.doesNotMatch(html, /<link[^>]+rel="stylesheet"/, "no external stylesheets");
  assert.match(html, /autocomplete="current-password"/);
  assert.match(html, /fetch\("\/api\/login"/);
});

test("login.html and 404.html carry the smoke-test page marker and none of the app shell", () => {
  // The post-deploy smoke test recognises these pages by data-page and rejects the app shell
  // (id="app"), which Cloudflare Pages would serve instead if a page were missing.
  for (const [file, page] of [["login.html", "login"], ["404.html", "404"]]) {
    const html = read(file);
    assert.match(html, new RegExp(`<(?:html|body)\\b[^>]*\\sdata-page="${page}"`), `${file}: data-page="${page}" on <html> or <body>`);
    assert.doesNotMatch(html, /\sid=["']app["']/, `${file} must not contain the app shell (id="app")`);
  }
  const shell = read("index.html");
  assert.match(shell, /\sid="app"/, "the app shell is the page with id=\"app\"");
  assert.doesNotMatch(shell, /\sdata-page=/, "the app shell has no page marker");
});

test("login.html and 404.html stay on the type scale and radii of the design system", () => {
  const SIZES = new Set([12, 13, 14, 16, 20, 28, 36]);
  for (const file of ["login.html", "404.html"]) {
    const css = read(file).match(/<style>([\s\S]*?)<\/style>/)[1];
    for (const m of css.matchAll(/font(?:-size)?:\s*(?:\d+\s+)?(\d+)px/g)) {
      assert.ok(SIZES.has(Number(m[1])), `${file}: font size ${m[1]}px is off the scale`);
    }
    for (const m of css.matchAll(/border-radius:\s*([^;]+);/g)) {
      assert.ok(["12px", "8px", "50%"].includes(m[1].trim()), `${file}: radius ${m[1]} (use 12px or 8px)`);
    }
  }
});

test("the logo inlined in login.html and 404.html is icons/icon.svg: same view, gradients and shapes", () => {
  const icon = read("icons/icon.svg");
  const art = parts(icon);
  assert.equal(art.length, 8, "icon.svg: four gradients, the tile, its rim, the T and the triangle");
  assert.match(inlineLogo("login.html"), /^<svg class="logo"/, "login.html: the logo is the page's first <svg>");
  for (const file of ["login.html", "404.html"]) {
    const logo = inlineLogo(file);
    assert.equal(viewBox(logo), viewBox(icon), `${file} logo: viewBox`);
    assert.deepEqual(parts(logo), art, `${file} logo: paste the gradients and shapes from web/icons/icon.svg`);
    assert.equal(inner(logo), inner(icon), `${file} logo: icon.svg's markup as it is, with nothing around or between its elements`);
  }
});

test("the in-app logo (lib/icons.js LOGO) is the mark of icons/icon.svg, without the tile", () => {
  const icon = read("icons/icon.svg");
  const mark = parts(icon).filter((p) => !p.startsWith("<rect") && !/ id="[\w-]+-(?:bg|rim)"/.test(p));
  assert.equal(mark.length, 4, "the T and the triangle, with their gradients");
  assert.deepEqual(parts(LOGO), mark, "LOGO: paste the T and the triangle (and their gradients) from web/icons/icon.svg");
  const tileless = inner(icon).replace(/<(radialGradient|linearGradient) id="[\w-]+-(?:bg|rim)"[\s\S]*?<\/\1>|<rect\b[^>]*\/>/g, "");
  assert.equal(inner(LOGO), tileless, "LOGO: icon.svg's markup without the tile, with nothing around or between its elements");
  assert.match(LOGO, /^<svg class="logo" viewBox="64 64 384 384" [^>]*aria-hidden="true"/);
});

test("404.html is static, self-contained and in Romanian", () => {
  const html = read("404.html");
  for (const u of references(html)) assert.ok(PUBLIC(u) || u === "/", `404.html references ${u}`);
  assert.doesNotMatch(html, /<script/i, "no scripts");
  assert.match(html, /Pagina nu există/);
  assert.match(html, /<a class="go" href="\/">Înapoi la TRADER<\/a>/);
});

// ---- login page logic ---------------------------------------------------------------------------

function loginPure() {
  const html = read("login.html");
  const src = html.slice(html.indexOf("// login-pure:start"), html.indexOf("// login-pure:end"));
  assert.ok(src.includes("function nextTarget") && src.includes("function retryMinutes"), "marked functions in login.html");
  return vm.runInNewContext(`${src}; ({ nextTarget, retryMinutes, minutesRo })`, { URLSearchParams });
}

test("login next: app routes from ?next= or the page fragment, everything else goes home", () => {
  const go = loginPure().nextTarget;
  const q = (next) => "?next=" + encodeURIComponent(next);
  const cases = [
    [q("#/top"), "", "/#/top"],
    [q("#/i/NVDA?tf=W"), "", "/#/i/NVDA?tf=W"],
    [q("/"), "#/i/NVDA", "/#/i/NVDA"],              // middleware next + fragment kept by the browser
    ["", "#/i/NVDA", "/#/i/NVDA"],
    [q("#/azi"), "#/top", "/#/azi"],                 // ?next= wins
    ["", "", "/"],
    [q("/top"), "", "/"],
    [q("/\t/evil.example"), "", "/"],
    [q("/\n/evil.example"), "", "/"],
    [q("/\\evil.example"), "", "/"],
    [q("\\\\evil.example"), "", "/"],
    [q("//evil.example"), "", "/"],
    [q("https://evil.example/#/top"), "", "/"],
    [q("javascript:alert(1)"), "", "/"],
    [q(" #/top"), "", "/"],
    [q("\t#/top"), "", "/"],
    ["?next=%2F%09%2Fevil.example", "", "/"],
    ["", "#//evil.example", "/#//evil.example"],     // only a fragment on "/": the router opens Azi
    ["", "#javascript:alert(1)", "/"],
    [q("//evil.example"), "#https://evil.example", "/"],
  ];
  for (const [search, hash, want] of cases) {
    assert.equal(go(search, hash), want, JSON.stringify({ search, hash }));
  }
});

test("login next: whatever the input, the browser stays on this origin at /", () => {
  const go = loginPure().nextTarget;
  const nasty = ["#//evil.example", "#/\t/evil", "#/\n//evil", "#/\\evil", "#/%0a//evil", "#/..//evil",
    "#/@evil.example", "#/ x", "#/ /evil", "#/\\\\evil.example"];
  for (const next of nasty) {
    for (const [search, hash] of [["?next=" + encodeURIComponent(next), ""], ["", next]]) {
      const url = new URL(go(search, hash), ORIGIN);
      assert.equal(url.origin, ORIGIN, next);
      assert.equal(url.pathname, "/", next);
    }
  }
});

test("login 429: the wait comes from Retry-After (seconds or a date), worded in Romanian", () => {
  const { retryMinutes, minutesRo } = loginPure();
  const now = Date.UTC(2026, 11, 8, 10, 0, 0);
  assert.equal(retryMinutes("900", now), 15);
  assert.equal(retryMinutes("61", now), 2);
  assert.equal(retryMinutes("0", now), 1);
  assert.equal(retryMinutes(new Date(now + 20 * 60_000).toUTCString(), now), 20);
  for (const odd of [null, undefined, "", "soon"]) assert.equal(retryMinutes(odd, now), 15, String(odd));
  assert.equal(minutesRo(1), "1 minut");
  assert.equal(minutesRo(2), "2 minute");
  assert.equal(minutesRo(15), "15 minute");
  assert.equal(minutesRo(19), "19 minute");
  assert.equal(minutesRo(20), "20 de minute");
  assert.equal(minutesRo(45), "45 de minute");
  assert.equal(minutesRo(101), "101 minute");
  assert.equal(minutesRo(120), "120 de minute");
});
