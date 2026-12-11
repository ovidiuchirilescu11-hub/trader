// TRADER service worker: keeps the app shell and the last data so the app opens offline
// (read-only), and marks every answer it gives from its cache instead of the network with
// "X-Trader-Offline: 1" (lib/api.js turns that into the offline banner).
//
// Same-origin GET requests only, all network first (8 s at most, then the saved copy):
//   page  "/" and "/index.html" navigations              the saved page when offline
//   shell SHELL files + /lib/ /views/ /icons/ /vendor/    the saved copy when offline
//   data  /data/latest.json, /data/inst/*, /data/kb/*, /api/live
// Network first everywhere: a new analysis or a deploy shows at once (never yesterday's verdict),
// and a 401 reaches the page. After a network failure or a timeout the network counts as down for
// 30 s: requests then get 0.5 s, and if the network has not answered by then the saved copy does
// (the request still runs in the background; its first answer ends the spell). So a dead
// connection costs one 8 s wait, not one per request, and a network that is back wins at once.
// Everything else goes straight to the network and is never stored: /api/state, /api/login,
// /api/logout, /api/scan, /api/intra, the live prices (/api/quote, /api/quotes: a saved copy would
// show an old price as live), the day plan (/api/dayplan: its orders are for one day, a saved copy
// could show a plan that was replaced), the login page, non-GET requests, other origins.
// Only plain 200 answers are stored: a 302 to the login page, a 401, a redirected answer or an
// error page never ends up in the cache. When the server says the session is over (401 for data,
// or "/" redirected to the login page) every saved copy is deleted: the second line of defence
// behind lib/purge.js, which the logout flow calls.
//
// Deploys need no change here; bump VERSION only to drop everything saved on the devices.
// New files under web/lib/, web/views/ or web/icons/ must be added to SHELL (web/tests/sw.test.mjs checks).

const VERSION = "v1";
const CACHE = `trader-shell-${VERSION}`;
const CACHE_PREFIX = "trader-shell-";

/** Saved on install, each file on its own (one missing file never blocks the install). */
const SHELL = [
  "/",
  "/index.html",
  "/styles.css",
  "/app.js",
  "/lib/api.js",
  "/lib/chart.js",
  "/lib/claude.js",
  "/lib/dayplan.js",
  "/lib/dom.js",
  "/lib/format.js",
  "/lib/icons.js",
  "/lib/kb.js",
  "/lib/live.js",
  "/lib/patterns-svg.js",
  "/lib/planstatus.js",
  "/lib/positions.js",
  "/lib/purge.js",
  "/lib/router.js",
  "/lib/search.js",
  "/lib/sizing.js",
  "/lib/statecheck.js",
  "/lib/store.js",
  "/lib/tiprow.js",
  "/lib/tips.js",
  "/lib/ui.js",
  "/views/azi.js",
  "/views/cauta.js",
  "/views/instrument.css",
  "/views/instrument.js",
  "/views/invata.js",
  "/views/pozitii.js",
  "/views/scor.js",
  "/views/setari.js",
  "/views/stiri.js",
  "/views/top.js",
  "/vendor/lightweight-charts.standalone.production.js",
  "/icons/icon.svg",
  "/icons/favicon.svg",
  "/icons/favicon-32.png",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/maskable-192.png",
  "/icons/maskable-512.png",
  "/icons/apple-touch-icon.png",
  "/manifest.webmanifest",
];
/** Also saved on install, so the very first visit already leaves something to read offline. */
const WARM = ["/data/latest.json"];

const SHELL_PREFIXES = ["/lib/", "/views/", "/icons/", "/vendor/"];
const DATA_PATHS = ["/data/latest.json", "/api/live"];
const DATA_PREFIXES = ["/data/inst/", "/data/kb/"];
const NEVER = [
  "/api/state", "/api/login", "/api/logout", "/api/scan", "/api/intra", "/api/quote", "/api/quotes", "/api/dayplan",
  "/login.html", "/login", "/sw.js",
];

const OFFLINE_HEADER = "X-Trader-Offline";
const NET_TIMEOUT_MS = 8000;            // network first: past this, answer with a saved copy if any
const DOWN_HOLD_MS = 30_000;            // after a failure/timeout, saved copies answer quickly this long...
const DOWN_GRACE_MS = 500;              // ...unless the network answers within this (it came back)
const PRECACHE_PARALLEL = 3;
const INST_PREFIX = "/data/inst/";
const INST_MAX = 100;                   // saved instrument files kept (most recently written)
const SAVED_HEADER = "X-Trader-Saved";  // write time of a saved instrument file
const REFRESH_DELAY_MS = 3000;          // shell refresh after an online page load...
const REFRESH_EVERY_MS = 15 * 60_000;   // ...at most this often
const REFRESH_STAMP = "/__sw/shell-refreshed"; // cache entry holding the last refresh time
const MATCH = { ignoreVary: true };

const shellSet = new Set(SHELL);
let downUntil = 0;     // network failed or hung recently: saved copies answer quickly until then
let refreshing = null;

const networkDown = () => Date.now() < downUntil;
const noteDown = () => { downUntil = Date.now() + DOWN_HOLD_MS; };
const noteUp = () => { downUntil = 0; };
const pathOf = (key) => new URL(typeof key === "string" ? key : key.url, self.location.href).pathname;

// ---- routing ----------------------------------------------------------------------------

const under = (path, base) => path === base || path.startsWith(base + "/");

/** "page" | "shell" | "data" | null (null = not handled: straight to the network). */
function routeOf(request) {
  if (request.method !== "GET") return null;
  if (request.cache === "only-if-cached" && request.mode !== "same-origin") return null;
  let url;
  try {
    url = new URL(request.url);
  } catch {
    return null;
  }
  if (url.origin !== self.location.origin) return null;
  const path = url.pathname;
  if (NEVER.some((p) => under(path, p))) return null;
  if (request.mode === "navigate") return path === "/" || path === "/index.html" ? "page" : null;
  if (DATA_PATHS.includes(path) || DATA_PREFIXES.some((p) => path.startsWith(p))) return "data";
  if (shellSet.has(path) || SHELL_PREFIXES.some((p) => path.startsWith(p))) return "shell";
  return null;
}

/** Only plain, same-origin 200 answers are worth keeping. */
function cacheable(res) {
  return !!res && res.status === 200 && res.type === "basic" && !res.redirected;
}

/** The server says the session is over: data refused (401), or "/" sent to the login page. */
function endsSession(request, res) {
  const path = pathOf(request);
  if (res.status === 401) return path.startsWith("/data/") || path === "/api/live";
  return request.mode === "navigate" && path === "/" && res.type === "opaqueredirect";
}

/** A saved answer, marked so the page knows it is looking at offline data. */
function markOffline(res) {
  const headers = new Headers(res.headers);
  headers.set(OFFLINE_HEADER, "1");
  return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
}

// ---- cache helpers ----------------------------------------------------------------------

/** The saved copy for `key` (or `alt`); undefined when there is none or storage is unavailable. */
async function saved(key, alt) {
  try {
    const cache = await caches.open(CACHE);
    return (await cache.match(key, MATCH)) || (alt ? await cache.match(alt, MATCH) : undefined);
  } catch {
    return undefined;
  }
}

/** Delete every saved copy (all trader-shell-* caches). */
async function purgeCaches() {
  const names = await caches.keys();
  await Promise.all(names.filter((n) => n.startsWith(CACHE_PREFIX)).map((n) => caches.delete(n)));
}

/** Same file version: equal ETags, or (no ETags) equal Last-Modified and Content-Length. */
function sameVersion(a, b) {
  const tag = (r) => r.headers.get("ETag");
  if (tag(a) || tag(b)) return tag(a) === tag(b);
  const lm = a.headers.get("Last-Modified");
  const len = a.headers.get("Content-Length");
  return !!lm && !!len && lm === b.headers.get("Last-Modified") && len === b.headers.get("Content-Length");
}

/**
 * Save a good answer unless the saved copy is already that version. Skipping identical writes
 * matters: Chromium drops the old entry before writing the new one, so a write cut short (app
 * closed, worker stopped) would lose a file that the offline app needs. Instrument files carry
 * their write time and only the INST_MAX newest are kept.
 */
async function store(cache, key, res) {
  const old = await cache.match(key, MATCH);
  if (old && sameVersion(old, res)) {
    res.body?.cancel().catch(() => {});
    return;
  }
  if (!pathOf(key).startsWith(INST_PREFIX)) {
    await cache.put(key, res);
    return;
  }
  const headers = new Headers(res.headers);
  headers.set(SAVED_HEADER, String(Date.now()));
  await cache.put(key, new Response(res.body, { status: res.status, statusText: res.statusText, headers }));
  await trimInst(cache);
}

/** Keep only the INST_MAX most recently written instrument files. */
async function trimInst(cache) {
  const keys = (await cache.keys()).filter((r) => pathOf(r).startsWith(INST_PREFIX));
  if (keys.length <= INST_MAX) return;
  const aged = await Promise.all(keys.map(async (r) => {
    const hit = await cache.match(r, MATCH);
    return [r, Number(hit?.headers.get(SAVED_HEADER)) || 0];
  }));
  aged.sort((a, b) => a[1] - b[1]);
  await Promise.all(aged.slice(0, aged.length - INST_MAX).map(([r]) => cache.delete(r, MATCH)));
}

/**
 * Fetch every URL on its own and store the good answers; resolves with the number that failed.
 * A few at a time: the page keeps free connections, and small servers (Python's http.server on
 * Windows refuses connections past a backlog of 5) are not flooded.
 */
async function precache(urls) {
  const cache = await caches.open(CACHE);
  const queue = [...urls];
  let failed = 0;
  const worker = async () => {
    for (let url = queue.shift(); url !== undefined; url = queue.shift()) {
      try {
        const res = await fetch(url, { cache: "no-cache", credentials: "same-origin" });
        if (!cacheable(res)) throw new Error(`${url}: HTTP ${res.status}`);
        await store(cache, url, res);
      } catch {
        failed += 1;
      }
    }
  };
  await Promise.all(Array.from({ length: PRECACHE_PARALLEL }, worker));
  return failed;
}

/**
 * After an online page load, re-save the whole shell (views not opened since a deploy included),
 * at most every REFRESH_EVERY_MS. The time is kept in the cache: an idle worker is stopped and
 * restarted often, so a variable would forget it.
 */
function refreshShell() {
  refreshing ??= (async () => {
    const cache = await caches.open(CACHE);
    const last = Number(await (await cache.match(REFRESH_STAMP))?.text()) || 0;
    if (Date.now() - last < REFRESH_EVERY_MS) return;
    await cache.put(REFRESH_STAMP, new Response(String(Date.now())));
    await new Promise((r) => setTimeout(r, REFRESH_DELAY_MS));
    await precache(SHELL);
  })().catch(() => {}).finally(() => { refreshing = null; });
  return refreshing;
}

/**
 * Network request whose good answer is also stored under `key` (default: the request).
 * Navigations keep the browser's request (a 302 to the login page must reach the page as is);
 * everything else revalidates with the server, so the cache never hides a newer file.
 */
function fromNetwork(event, request, key) {
  const net = (request.mode === "navigate" ? fetch(request) : fetch(request, { cache: "no-cache" })).then(
    (res) => {
      noteUp();
      return res;
    },
    (err) => {
      noteDown();
      throw err;
    },
  );
  event.waitUntil(net.then((res) => {
    if (endsSession(request, res)) return purgeCaches();
    if (!cacheable(res)) return undefined;
    const copy = res.clone(); // before the page starts reading the body
    return caches.open(CACHE).then((c) => store(c, key ?? request, copy));
  }).catch(() => {}));
  return net;
}

const TIMEOUT = Symbol("timeout");
function within(promise, ms) {
  let timer;
  const limit = new Promise((_, reject) => { timer = setTimeout(() => reject(TIMEOUT), ms); });
  return Promise.race([promise, limit]).finally(() => clearTimeout(timer));
}

// ---- strategy -----------------------------------------------------------------------------

async function networkFirst(event, kind) {
  const request = event.request;
  const key = kind === "page" ? "/" : request;
  const alt = kind === "page" ? "/index.html" : undefined;
  const net = fromNetwork(event, request, key);
  if (networkDown()) { // failed or hung moments ago: no new 8 s wait, the saved copy answers...
    const copy = await saved(key, alt);
    if (copy) {
      // ...unless the network answers at once: it is back, and its answer (a new analysis, a
      // 401 for an expired session) must win over the saved copy.
      const quick = await within(net, DOWN_GRACE_MS).catch(() => null);
      if (quick && quick.status < 500) return quick;
      event.waitUntil(net.catch(() => {})); // the request finishes behind and ends the spell
      return markOffline(copy);
    }
  }
  let res;
  try {
    res = await within(net, NET_TIMEOUT_MS);
  } catch (err) {
    if (err === TIMEOUT) noteDown();
    const copy = await saved(key, alt);
    if (copy) {
      event.waitUntil(net.catch(() => {})); // a late answer still refreshes the cache
      return markOffline(copy);
    }
    if (err === TIMEOUT) return net; // nothing saved: keep waiting for the network
    throw err;
  }
  if (res.status >= 500) { // the server is down behind the CDN: a saved copy beats an error page
    const copy = await saved(key, alt);
    if (copy) return markOffline(copy);
  }
  if (kind === "page" && cacheable(res)) event.waitUntil(refreshShell());
  return res;
}

// ---- lifecycle ----------------------------------------------------------------------------

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(precache([...SHELL, ...WARM]));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter((n) => n.startsWith(CACHE_PREFIX) && n !== CACHE).map((n) => caches.delete(n)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const kind = routeOf(event.request);
  if (kind) event.respondWith(networkFirst(event, kind));
});
