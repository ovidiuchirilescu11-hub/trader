// PWA pieces: the service worker's precache list matches web/, its caching rules behave as
// documented (run in a vm sandbox against fake fetch/caches/timers/clock), the manifest and icon
// files agree, and the login and 404 pages only use public assets.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import vm from "node:vm";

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
function loadWorker(routes = {}, { caches = new FakeCaches(), clock = { now: 1_765_000_000_000 } } = {}) {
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
  vm.runInContext(SW_SRC, w.ctx, { filename: "sw.js" });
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

test("every file under web/lib/ and web/views/ is precached", () => {
  const shell = new Set(loadWorker().get("SHELL"));
  for (const path of [...filesUnder("lib/"), ...filesUnder("views/")]) {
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
    get("/api/inst/3"), new Request("https://cdn.example/lib.js"),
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

function pngSize(rel) {
  const b = readFileSync(new URL(rel, WEB));
  assert.equal(b.subarray(1, 4).toString("latin1"), "PNG", `${rel} is a PNG`);
  return [b.readUInt32BE(16), b.readUInt32BE(20), b[25]];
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
  assert.ok(m.icons.some((i) => i.purpose === "maskable"), "a maskable icon");
  for (const icon of m.icons) {
    const [w, h] = pngSize(icon.src.slice(1));
    assert.equal(`${w}x${h}`, icon.sizes, icon.src);
  }
});

test("icon files: apple-touch-icon is 180x180 without alpha, favicons exist", () => {
  const [w, h, colorType] = pngSize("icons/apple-touch-icon.png");
  assert.deepEqual([w, h, colorType], [180, 180, 2], "180x180 RGB (no transparency)");
  assert.deepEqual(pngSize("icons/favicon-32.png").slice(0, 2), [32, 32]);
  for (const f of ["icons/icon.svg", "icons/favicon.svg"]) assert.match(read(f), /^<svg[^>]+viewBox=/);
  const ico = readFileSync(new URL("../launcher/trader.ico", WEB));
  assert.equal(ico.readUInt16LE(2), 1, "icon file");
  const sizes = Array.from({ length: ico.readUInt16LE(4) }, (_, i) => ico[6 + 16 * i] || 256);
  assert.deepEqual(sizes, [16, 24, 32, 48, 64, 128, 256]);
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

test("the logo inlined in login.html and 404.html matches icons/icon.svg", () => {
  const shapes = (svg) => [...svg.matchAll(/<(?:rect|path)\b[^>]*\/>/g)].map((m) => m[0].replace(/\s+/g, " "));
  const icon = shapes(read("icons/icon.svg"));
  assert.ok(icon.length >= 8, "icon.svg shapes");
  const login = read("login.html");
  const logo = login.slice(login.indexOf('<svg class="logo"'), login.indexOf("</svg>", login.indexOf('<svg class="logo"')));
  assert.deepEqual(shapes(logo), icon, "login.html logo: paste the shapes from web/icons/icon.svg");
  const page404 = read("404.html");
  assert.deepEqual(shapes(page404.slice(page404.indexOf("<svg"), page404.indexOf("</svg>"))), icon, "404.html logo");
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
