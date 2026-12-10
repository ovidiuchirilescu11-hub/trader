// Route tests for functions/ (Pages Functions) with fakes for KV, the Cache API and the Pages router.
// Run: node --test "web/tests/*.test.mjs" "functions-lib/*.test.mjs"
import test from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { sha256hex, signSession, verifySession, DEFAULT_STATE, DEFAULT_LIVE } from "./auth.js";
import { THROTTLE_ORIGIN, THROTTLE_TAG_LABEL, resetLoginMemory } from "./throttle.js";
import { fakeCaches, fakeKV, forbiddenKV } from "./fakes.mjs";
import { onRequest as middleware } from "../functions/_middleware.js";
import { onRequestPost as login } from "../functions/api/login.js";
import { onRequestPost as logout } from "../functions/api/logout.js";
import { onRequestGet as stateGet, onRequestPut as statePut } from "../functions/api/state.js";
import { onRequestGet as liveGet } from "../functions/api/live.js";
import { onRequestGet as intraGet } from "../functions/api/intra.js";
import * as dayplanRoute from "../functions/api/dayplan.js";
import { onRequestGet as instGet } from "../functions/api/inst/[grp].js";
import { onRequest as scan } from "../functions/api/scan.js";
import { onRequestGet as quoteGet } from "../functions/api/quote.js";
import { onRequestGet as quotesGet } from "../functions/api/quotes.js";

const BASE = "https://trader-test.pages.dev";
const DAY_MS = 86400 * 1000;
const JSON_TYPE = "application/json; charset=utf-8";
const PRIVATE_CACHE = "private, max-age=0, must-revalidate";
const HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8";
const SECRET = "k".repeat(64); // makeEnv()'s AUTH_SECRET
// Throttle cache key for a bucket under makeEnv()'s secret (tag computed independently of auth.js).
const THROTTLE_KEY_BASE = `${THROTTLE_ORIGIN}/${createHmac("sha256", SECRET).update(THROTTLE_TAG_LABEL).digest("hex").slice(0, 16)}/__login_fail/`;

async function makeEnv(kvInit = {}) {
  return {
    TRADER_KV: fakeKV(kvInit),
    AUTH_SALT: "s4lt",
    AUTH_PASSWORD_HASH: await sha256hex("s4lt" + "good-pass"),
    AUTH_SECRET: SECRET,
  };
}

function makeCtx(path, init = {}, env = {}, { params = {}, next } = {}) {
  const calls = { next: 0 };
  const ctx = {
    request: new Request(BASE + path, init),
    env,
    params,
    data: {},
    waitUntil() {},
    next: async (...args) => {
      calls.next += 1;
      return next ? next(...args) : new Response("ok");
    },
  };
  return { ctx, calls };
}

// Installs `value` as globalThis.caches (undefined = none) for one test, with a fresh throttle memory.
function useCaches(t, value) {
  const had = Object.hasOwn(globalThis, "caches");
  const previous = globalThis.caches;
  if (value === undefined) delete globalThis.caches;
  else globalThis.caches = value;
  resetLoginMemory();
  t.after(() => {
    if (had) globalThis.caches = previous;
    else delete globalThis.caches;
    resetLoginMemory();
  });
}

function assertSecurityHeaders(res) {
  assert.equal(res.headers.get("x-content-type-options"), "nosniff");
  assert.equal(res.headers.get("referrer-policy"), "same-origin");
  assert.equal(res.headers.get("x-frame-options"), "DENY");
  assert.equal(res.headers.get("x-robots-tag"), "noindex, nofollow");
}

function assertJsonHeaders(res) {
  assert.equal(res.headers.get("content-type"), JSON_TYPE);
  assert.equal(res.headers.get("cache-control"), "no-store");
}

const sessionToken = (env, ...args) => signSession(env, ...args);
const sessionCookie = async (env, ...args) => `__Host-trader_s=${await sessionToken(env, ...args)}`;
const loginReq = (password, ip = "1.2.3.4", extra = {}) => ({
  method: "POST",
  headers: { "Content-Type": "application/json", ...(ip ? { "CF-Connecting-IP": ip } : {}), ...extra },
  body: JSON.stringify({ password }),
});
const putReq = (body, headers = {}) => ({
  method: "PUT",
  headers: { "Content-Type": "application/json", ...headers },
  body: typeof body === "string" ? body : JSON.stringify(body),
});
const validState = (over = {}) => ({
  v: 1,
  settings: { account: 2500, currency: "EUR", risk_pct: 1.0, alerts: { telegram: false } },
  positions: [{ id: "p1", symbol: "ASML.AS", entry: 1180.0, qty: 0.5, date: "2026-12-01", stop: null }],
  stars: ["NVDA", "GC=F"],
  ...over,
});

// ================================================================ a small model of the Pages router
// Functions first (by method; a method without a handler falls through), then the static asset server:
// exact files, `.html` files 308-redirected to their extension-less URL, and for unknown paths either
// /404.html (status 404) or, without one, the SPA fallback /index.html with status 200.

const HTML = "text/html; charset=utf-8";
const ASSETS = {
  "/index.html": [HTML, "<!doctype html><title>TRADER app shell</title>"],
  "/login.html": [HTML, "<!doctype html><title>TRADER login</title>"],
  "/app.js": ["text/javascript; charset=utf-8", "console.log('app')"],
  "/styles.css": ["text/css; charset=utf-8", "body{}"],
  "/manifest.webmanifest": ["application/manifest+json", '{"name":"TRADER"}'],
  "/icons/icon-192.png": ["image/png", "PNG-BYTES"],
  "/data/latest.json": ["application/json", '{"top":["SECRET-PICKS"]}'],
  "/vendor/x.js": ["text/javascript; charset=utf-8", "vendor()"],
};

function assetServer(request, { with404 = false } = {}) {
  const files = with404 ? { ...ASSETS, "/404.html": [HTML, "<!doctype html><title>404</title>"] } : ASSETS;
  const { pathname } = new URL(request.url);
  const send = (status, [type, body]) =>
    new Response(request.method === "HEAD" ? null : body, {
      status,
      headers: { "Content-Type": type, "Cache-Control": "public, max-age=0, must-revalidate" },
    });
  if (pathname.endsWith(".html") && files[pathname]) {
    return new Response(null, { status: 308, headers: { Location: pathname === "/index.html" ? "/" : pathname.slice(0, -5) } });
  }
  if (files[pathname]) return send(200, files[pathname]);
  const page = pathname === "/" ? "/index.html" : `${pathname}.html`;
  if (files[page]) return send(200, files[page]);
  if (files["/404.html"]) return send(404, files["/404.html"]);
  return send(200, files["/index.html"]);
}

const FUNCTIONS = {
  "/api/login": { POST: login },
  "/api/logout": { POST: logout },
  "/api/state": { GET: stateGet, PUT: statePut },
  "/api/live": { GET: liveGet },
  "/api/intra": { GET: intraGet },
  "/api/dayplan": { GET: dayplanRoute.onRequestGet }, // the module exports no other handler (tested below)
  "/api/scan": { "*": scan },
  "/api/quote": { GET: quoteGet },
  "/api/quotes": { GET: quotesGet },
};

function findFunction(method, pathname) {
  const parts = pathname.split("/");
  if (parts.length === 4 && parts[1] === "api" && parts[2] === "inst" && parts[3] !== "") {
    return method === "GET" ? { handler: instGet, params: { grp: decodeURIComponent(parts[3]) } } : null;
  }
  const route = FUNCTIONS[pathname];
  const handler = route && (route[method] || route["*"]);
  return handler ? { handler, params: {} } : null;
}

async function pages(env, path, init = {}, { with404 = false } = {}) {
  const request = new Request(BASE + path, init);
  const fn = findFunction(request.method, new URL(request.url).pathname);
  const handlerCtx = { request, env, params: fn?.params ?? {}, data: {}, waitUntil() {}, next: undefined };
  return middleware({
    ...handlerCtx,
    next: async () => (fn ? fn.handler(handlerCtx) : assetServer(request, { with404 })),
  });
}

// ================================================================ middleware

test("middleware: /api/state without a cookie -> 401 JSON, next() not called", async () => {
  const env = await makeEnv();
  const { ctx, calls } = makeCtx("/api/state", { headers: { Accept: "text/html" } }, env);
  const res = await middleware(ctx);
  assert.equal(res.status, 401);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { error: "auth" });
  assertSecurityHeaders(res);
  assert.equal(calls.next, 0);
});

test("middleware: a page without a cookie -> 302 straight to /login (no .html hop)", async () => {
  const env = await makeEnv();
  const { ctx, calls } = makeCtx("/", { headers: { Accept: HTML_ACCEPT } }, env);
  const res = await middleware(ctx);
  assert.equal(res.status, 302);
  assert.equal(res.headers.get("location"), "/login?next=%2F");
  assert.equal(res.headers.get("cache-control"), "no-store");
  assertSecurityHeaders(res);
  assert.equal(calls.next, 0);
});

test("middleware: the redirect keeps path and query in next=", async () => {
  const env = await makeEnv();
  const { ctx } = makeCtx("/index.html?tab=radar&x=1", { headers: { Accept: "text/html" } }, env);
  const res = await middleware(ctx);
  assert.equal(res.status, 302);
  assert.equal(res.headers.get("location"), "/login?next=" + encodeURIComponent("/index.html?tab=radar&x=1"));
});

test("middleware: next= never becomes a protocol-relative (open) redirect", async () => {
  const env = await makeEnv();
  for (const path of ["//evil.example/x", "/\\evil.example/x", "///evil.example/x"]) {
    const { ctx } = makeCtx(path, { headers: { Accept: "text/html" } }, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 302, path);
    const location = new URL(res.headers.get("location"), BASE);
    assert.equal(location.pathname, "/login");
    assert.equal(location.searchParams.get("next"), "/evil.example/x", path);
  }
});

test("middleware: a valid cookie passes through, with private caching for files and no-store for the API", async () => {
  const env = await makeEnv();
  const cookie = await sessionCookie(env);
  const cases = [
    ["/", PRIVATE_CACHE],
    ["/data/latest.json", PRIVATE_CACHE],
    ["/app.js", PRIVATE_CACHE],
    ["/api/state", "no-store"],
    ["/api/live", "no-store"],
  ];
  for (const [path, cacheControl] of cases) {
    const { ctx, calls } = makeCtx(path, { headers: { Cookie: `x=1; ${cookie}`, Accept: "*/*" } }, env, {
      next: async () => new Response("ok", { headers: { "Cache-Control": "public, max-age=0, must-revalidate" } }),
    });
    const res = await middleware(ctx);
    assert.equal(res.status, 200, path);
    assert.equal(await res.text(), "ok");
    assert.equal(res.headers.get("cache-control"), cacheControl, path);
    assertSecurityHeaders(res);
    assert.equal(calls.next, 1);
  }
});

test("middleware: /data/* without a cookie -> 401 even for an HTML Accept", async () => {
  const env = await makeEnv();
  const { ctx, calls } = makeCtx("/data/latest.json", { headers: { Accept: "text/html" } }, env);
  const res = await middleware(ctx);
  assert.equal(res.status, 401);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { error: "auth" });
  assertSecurityHeaders(res);
  assert.equal(calls.next, 0);
});

test("middleware: non-HTML requests for protected files -> 401", async () => {
  const env = await makeEnv();
  for (const headers of [{ Accept: "*/*" }, { Accept: "text/css,*/*;q=0.1" }, {}]) {
    const { ctx, calls } = makeCtx("/app.js", { headers }, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 401, JSON.stringify(headers));
    assert.deepEqual(await res.json(), { error: "auth" });
    assert.equal(calls.next, 0);
  }
});

test("middleware: the exact public paths pass without a cookie and keep their own caching", async () => {
  const env = await makeEnv();
  const cases = [
    ["/login", "GET", "text/html; charset=utf-8"],
    ["/login.html", "GET", "text/html; charset=utf-8"],
    ["/manifest.webmanifest", "GET", "application/manifest+json"],
    ["/icons/icon-192.png", "GET", "image/png"],
    ["/icons/icon.svg", "HEAD", "image/svg+xml"],
  ];
  for (const [path, method, type] of cases) {
    const { ctx, calls } = makeCtx(path, { method }, env, {
      next: async () => new Response(null, { headers: { "Content-Type": type, "Cache-Control": "public, max-age=0, must-revalidate" } }),
    });
    const res = await middleware(ctx);
    assert.equal(res.status, 200, path);
    assert.equal(res.headers.get("content-type"), type);
    assert.equal(res.headers.get("cache-control"), "public, max-age=0, must-revalidate", path);
    assertSecurityHeaders(res);
    assert.equal(calls.next, 1, path);
  }
  // the login endpoint is public too, and API responses are never stored
  const { ctx, calls } = makeCtx("/api/login", { method: "POST", body: "{}", headers: { Origin: BASE } }, env, {
    next: async () => new Response('{"ok":true}', { headers: { "Content-Type": JSON_TYPE } }),
  });
  const res = await middleware(ctx);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.equal(calls.next, 1);
});

test("middleware: paths removed from the public list need a session", async () => {
  const env = await makeEnv();
  for (const path of ["/login.css", "/login.js", "/login.anything", "/vendor/x.js", "/favicon.ico", "/icons/__x__", "/icons/x.json"]) {
    const { ctx, calls } = makeCtx(path, { headers: { Accept: "*/*" } }, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 401, path);
    assert.equal(calls.next, 0, path);
  }
});

test("middleware: a public path answering with HTML (SPA fallback) becomes a JSON 404", async () => {
  const env = await makeEnv();
  const html = () => new Response("<!doctype html><title>app shell</title>", { headers: { "Content-Type": "text/html; charset=utf-8" } });
  for (const path of ["/api/login", "/icons/__x__.png", "/manifest.webmanifest"]) {
    for (const method of ["GET", "HEAD"]) {
      const { ctx } = makeCtx(path, { method }, env, { next: async () => html() });
      const res = await middleware(ctx);
      assert.equal(res.status, 404, `${method} ${path}`);
      assertJsonHeaders(res);
      assertSecurityHeaders(res);
      assert.deepEqual(await res.json(), { error: "not_found" });
    }
  }
  // /icons/* serves images only
  const { ctx } = makeCtx("/icons/x.png", {}, env, {
    next: async () => new Response("not an image", { headers: { "Content-Type": "text/plain" } }),
  });
  assert.equal((await middleware(ctx)).status, 404);
  // but redirects and 304s from the asset server pass untouched
  const { ctx: ctx2 } = makeCtx("/icons/x.png", {}, env, { next: async () => new Response(null, { status: 304 }) });
  assert.equal((await middleware(ctx2)).status, 304);
});

test("middleware: encoded traversal through the icons prefix is not public", async () => {
  const env = await makeEnv();
  for (const path of ["/icons/..%2fdata/latest.json", "/icons/..%2Fapi/state", "/icons/%2e%2e/data/latest.json"]) {
    const { ctx, calls } = makeCtx(path, { headers: { Accept: "*/*" } }, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 401, path);
    assert.equal(calls.next, 0, path);
  }
});

test("middleware: bad, tampered, expired, foreign or old-name cookies -> 401", async () => {
  const env = await makeEnv();
  const good = await sessionToken(env);
  const [payload, sig] = good.split(".");
  const cookies = [
    "__Host-trader_s=",
    "__Host-trader_s=garbage",
    `__Host-trader_s=${payload}.${sig.slice(0, -2)}${sig.at(-2) === "A" ? "B" : "A"}${sig.at(-1)}`,
    `__Host-trader_s=${await sessionToken(env, 1, Date.now() - 2 * DAY_MS)}`,
    `__Host-trader_s=${await sessionToken({ AUTH_SECRET: "z".repeat(64) })}`,
    `trader_s=${good}`,
    `other=${good}`,
  ];
  for (const cookie of cookies) {
    const { ctx, calls } = makeCtx("/api/state", { headers: { Cookie: cookie } }, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 401, cookie);
    assert.equal(calls.next, 0, cookie);
  }
});

test("middleware: with several session cookies, any valid one is enough", async () => {
  const env = await makeEnv();
  const good = await sessionToken(env);
  const planted = await sessionToken({ AUTH_SECRET: "p".repeat(64) });
  const pass = [
    `__Host-trader_s=${planted}; __Host-trader_s=${good}`,
    `__Host-trader_s=${good}; __Host-trader_s=${planted}`,
    `__Host-trader_s=garbage; a=1; __Host-trader_s=${good}`,
  ];
  for (const cookie of pass) {
    const { ctx, calls } = makeCtx("/api/state", { headers: { Cookie: cookie } }, env);
    assert.equal((await middleware(ctx)).status, 200, cookie);
    assert.equal(calls.next, 1);
  }
  const fail = [
    `__Host-trader_s=${planted}; __Host-trader_s=garbage`,
    // at most 4 values are checked (bounded CPU)
    `${Array.from({ length: 4 }, () => `__Host-trader_s=${planted}`).join("; ")}; __Host-trader_s=${good}`,
  ];
  for (const cookie of fail) {
    const { ctx, calls } = makeCtx("/api/state", { headers: { Cookie: cookie } }, env);
    assert.equal((await middleware(ctx)).status, 401);
    assert.equal(calls.next, 0);
  }
});

test("middleware: keeps the status and headers of next()'s response", async () => {
  const env = await makeEnv();
  const cookie = await sessionCookie(env);
  const { ctx } = makeCtx("/x", { headers: { Cookie: cookie } }, env, {
    next: async () => new Response("made", { status: 201, headers: { "X-A": "1", "Content-Type": "text/plain" } }),
  });
  const res = await middleware(ctx);
  assert.equal(res.status, 201);
  assert.equal(res.headers.get("x-a"), "1");
  assert.equal(res.headers.get("content-type"), "text/plain");
  assert.equal(await res.text(), "made");
  assertSecurityHeaders(res);

  // Responses with immutable headers (e.g. redirects from the asset server) must also get the headers.
  const { ctx: ctx2 } = makeCtx("/login.html", {}, env, { next: async () => Response.redirect(BASE + "/login", 308) });
  const res2 = await middleware(ctx2);
  assert.equal(res2.status, 308);
  assert.equal(res2.headers.get("location"), BASE + "/login");
  assertSecurityHeaders(res2);
});

test("middleware: an internal error -> 500 {error: server} without details", async (t) => {
  const logged = t.mock.method(console, "error", () => {});
  const env = await makeEnv();
  const cookie = await sessionCookie(env);
  const { ctx } = makeCtx("/api/state", { headers: { Cookie: cookie } }, env, {
    next: async () => {
      throw new Error("boom: secret-detail");
    },
  });
  const res = await middleware(ctx);
  assert.equal(res.status, 500);
  const text = await res.text();
  assert.deepEqual(JSON.parse(text), { error: "server" });
  assert.ok(!text.includes("boom") && !text.includes("secret-detail"));
  assert.equal(res.headers.get("cache-control"), "no-store");
  assertSecurityHeaders(res);
  assert.equal(logged.mock.callCount(), 1);
  // Even a broken env (no KV, no secrets) never leaks anything and fails closed.
  const { ctx: ctx2, calls } = makeCtx("/api/state", { headers: { Cookie: cookie } }, undefined);
  const res2 = await middleware(ctx2);
  assert.equal(res2.status, 401);
  assert.equal(calls.next, 0);
});

test("middleware: cross-origin state-changing requests are refused", async () => {
  const env = await makeEnv();
  const cookie = await sessionCookie(env);
  const cases = [
    ["/api/login", { method: "POST", body: "{}", headers: { Origin: "https://evil.example" } }],
    ["/api/state", { method: "PUT", body: "{}", headers: { Origin: "https://evil.example", Cookie: cookie } }],
    ["/api/logout", { method: "POST", headers: { Origin: "null", Cookie: cookie } }],
    ["/api/state", { method: "PUT", body: "{}", headers: { Origin: "http://trader-test.pages.dev", Cookie: cookie } }],
  ];
  for (const [path, init] of cases) {
    const { ctx, calls } = makeCtx(path, init, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 403, `${init.method} ${path} from ${init.headers.Origin}`);
    assert.deepEqual(await res.json(), { error: "origin" });
    assertSecurityHeaders(res);
    assert.equal(calls.next, 0);
  }
  // Same-origin writes and cross-origin reads are not affected by the Origin check.
  const ok = [
    ["/api/state", { method: "PUT", body: "{}", headers: { Origin: BASE, Cookie: cookie } }],
    ["/api/state", { method: "PUT", body: "{}", headers: { Cookie: cookie } }],
    ["/api/state", { headers: { Origin: "https://evil.example", Cookie: cookie } }],
  ];
  for (const [path, init] of ok) {
    const { ctx, calls } = makeCtx(path, init, env);
    const res = await middleware(ctx);
    assert.equal(res.status, 200);
    assert.equal(calls.next, 1);
  }
});

// ================================================================ Pages model: SPA fallback and fall-through

test("pages: without a session no public path returns the app shell (GET and HEAD)", async () => {
  const env = await makeEnv();
  const paths = ["/api/login", "/icons/__x__.png", "/icons/__x__", "/404.html", "/login.anything", "/login.css", "/vendor/x.js", "/favicon.ico", "/nope"];
  for (const with404 of [false, true]) {
    for (const method of ["GET", "HEAD"]) {
      for (const path of paths) {
        for (const accept of [HTML_ACCEPT, "*/*"]) {
          const res = await pages(env, path, { method, headers: { Accept: accept } }, { with404 });
          const type = res.headers.get("content-type") || "";
          const label = `${method} ${path} (${accept.slice(0, 9)}, 404.html=${with404}) -> ${res.status} ${type}`;
          assert.ok(!(res.status === 200 && type.startsWith("text/html")), label);
          assert.ok([302, 401, 404].includes(res.status), label);
          assertSecurityHeaders(res);
          if (method === "GET") assert.ok(!(await res.text()).includes("app shell"), label);
        }
      }
    }
  }
});

test("pages: GET /api/login falls through to the SPA fallback and becomes a JSON 404", async () => {
  const env = await makeEnv();
  for (const method of ["GET", "HEAD"]) {
    const res = await pages(env, "/api/login", { method, headers: { Accept: HTML_ACCEPT } });
    assert.equal(res.status, 404, method);
    assertJsonHeaders(res);
  }
  const res = await pages(env, "/icons/__x__.png", { headers: { Accept: "image/*" } });
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "not_found" });
});

test("pages: the public login page, manifest and icons are served", async () => {
  const env = await makeEnv();
  for (const method of ["GET", "HEAD"]) {
    const page = await pages(env, "/login", { method, headers: { Accept: HTML_ACCEPT } });
    assert.equal(page.status, 200, method);
    assert.match(page.headers.get("content-type"), /^text\/html/);
    if (method === "GET") assert.match(await page.text(), /TRADER login/);
    const manifest = await pages(env, "/manifest.webmanifest", { method });
    assert.equal(manifest.status, 200);
    assert.equal(manifest.headers.get("content-type"), "application/manifest+json");
    const icon = await pages(env, "/icons/icon-192.png", { method });
    assert.equal(icon.status, 200);
    assert.equal(icon.headers.get("content-type"), "image/png");
  }
  const hop = await pages(env, "/login.html?next=%2F", { headers: { Accept: HTML_ACCEPT } });
  assert.equal(hop.status, 308);
  assert.equal(hop.headers.get("location"), "/login");
});

test("pages: /404.html is not public (without a 404 page Pages answers it with the app shell)", async () => {
  const env = await makeEnv();
  // the leak this prevents: with no web/404.html the asset server answers /404.html with index.html, 200
  const leak = assetServer(new Request(`${BASE}/404.html`));
  assert.equal(leak.status, 200);
  assert.match(await leak.text(), /app shell/);
  for (const with404 of [false, true]) {
    for (const method of ["GET", "HEAD"]) {
      const page = await pages(env, "/404.html", { method, headers: { Accept: HTML_ACCEPT } }, { with404 });
      assert.equal(page.status, 302, `${method} 404.html=${with404}`);
      assert.equal(page.headers.get("location"), "/login?next=%2F404.html");
      const other = await pages(env, "/404.html", { method, headers: { Accept: "*/*" } }, { with404 });
      assert.equal(other.status, 401, `${method} 404.html=${with404}`);
    }
  }
  // with a session the owner gets what the asset server answers (the 404 page's redirect, or the app)
  const cookie = await sessionCookie(env);
  assert.equal((await pages(env, "/404.html", { headers: { Cookie: cookie } }, { with404: true })).status, 308);
  assert.equal((await pages(env, "/404.html", { headers: { Cookie: cookie } })).status, 200);
});

test("pages: protected files and pages need a session; with one, unknown pages get the app", async () => {
  const env = await makeEnv();
  const data = await pages(env, "/data/latest.json", { headers: { Accept: HTML_ACCEPT } });
  assert.equal(data.status, 401);
  assert.ok(!(await data.text()).includes("SECRET-PICKS"));
  const home = await pages(env, "/", { headers: { Accept: HTML_ACCEPT } });
  assert.equal(home.status, 302);
  assert.equal(home.headers.get("location"), "/login?next=%2F");

  const cookie = await sessionCookie(env);
  const withSession = await pages(env, "/data/latest.json", { headers: { Cookie: cookie } });
  assert.equal(withSession.status, 200);
  assert.match(await withSession.text(), /SECRET-PICKS/);
  assert.equal(withSession.headers.get("cache-control"), PRIVATE_CACHE);
  const spa = await pages(env, "/some/page", { headers: { Cookie: cookie, Accept: HTML_ACCEPT } });
  assert.equal(spa.status, 200);
  assert.match(await spa.text(), /app shell/);
  assert.equal(spa.headers.get("cache-control"), PRIVATE_CACHE);
});

// ================================================================ login / logout (no KV, Cache API throttle)

test("login: wrong password -> 401 and a 15-minute failure counter in the Cache API, no KV", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const { ctx } = makeCtx("/api/login", loginReq("bad-pass"), env);
  const res = await login(ctx);
  assert.equal(res.status, 401);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { error: "parolă greșită" });
  assert.equal(res.headers.get("set-cookie"), null);
  const entry = caches.store.get(`${THROTTLE_KEY_BASE}1.2.3.4`);
  assert.equal(entry.body, "1");
  assert.equal(entry.headers["cache-control"], "max-age=900");
  const { ctx: ctx2 } = makeCtx("/api/login", loginReq("bad-again"), env);
  assert.equal((await login(ctx2)).status, 401);
  assert.equal(caches.store.get(`${THROTTLE_KEY_BASE}1.2.3.4`).body, "2");
});

test("login: 10 failures -> 429 with Retry-After, even with the right password", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  for (let i = 0; i < 10; i++) {
    const { ctx } = makeCtx("/api/login", loginReq(`bad-${i}`), env);
    assert.equal((await login(ctx)).status, 401, `attempt ${i + 1}`);
  }
  for (const password of ["bad-pass", "good-pass"]) {
    const { ctx } = makeCtx("/api/login", loginReq(password), env);
    const res = await login(ctx);
    assert.equal(res.status, 429, password);
    assert.equal(res.headers.get("retry-after"), "900");
    assertJsonHeaders(res);
    assert.deepEqual(await res.json(), { error: "prea multe încercări" });
    assert.equal(res.headers.get("set-cookie"), null);
  }
  assert.equal(caches.store.get(`${THROTTLE_KEY_BASE}1.2.3.4`).body, "10");
  // another IP is not affected
  const { ctx } = makeCtx("/api/login", loginReq("good-pass", "5.6.7.8"), env);
  assert.equal((await login(ctx)).status, 200);
});

test("login: IPv6 addresses in the same /64 share one counter", async (t) => {
  useCaches(t, fakeCaches());
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  for (let i = 1; i <= 10; i++) {
    const { ctx } = makeCtx("/api/login", loginReq("bad-pass", `2001:db8:1:2::${i.toString(16)}`), env);
    assert.equal((await login(ctx)).status, 401);
  }
  const { ctx: same } = makeCtx("/api/login", loginReq("good-pass", "2001:db8:1:2:ffff:ffff:ffff:ffff"), env);
  assert.equal((await login(same)).status, 429);
  const { ctx: other } = makeCtx("/api/login", loginReq("good-pass", "2001:db8:1:3::1"), env);
  assert.equal((await login(other)).status, 200);
});

test("login: 50 parallel wrong guesses count as 50 (only 10 reach the password check)", async (t) => {
  useCaches(t, fakeCaches());
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const digests = t.mock.method(crypto.subtle, "digest"); // one SHA-256 per password check
  const results = await Promise.all(
    Array.from({ length: 50 }, (_, i) => login(makeCtx("/api/login", loginReq(`guess-${i}`), env).ctx)),
  );
  const statuses = results.map((r) => r.status);
  assert.equal(statuses.filter((s) => s === 401).length, 10);
  assert.equal(statuses.filter((s) => s === 429).length, 40);
  assert.equal(digests.mock.callCount(), 10);
  assert.ok(results.filter((r) => r.status === 429).every((r) => r.headers.get("retry-after") === "900"));
  // the right password is refused as well until the window has passed
  assert.equal((await login(makeCtx("/api/login", loginReq("good-pass"), env).ctx)).status, 429);
});

test("login: the production URL and preview deployments share one counter", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const hosts = ["https://trader-test.pages.dev", "https://3f2a1b9c.trader-test.pages.dev"];
  for (let i = 0; i < 10; i++) {
    const request = new Request(`${hosts[i % 2]}/api/login`, loginReq("bad-pass"));
    assert.equal((await login({ request, env })).status, 401);
  }
  resetLoginMemory(); // as seen from another isolate: only the shared cache entry is left
  for (const host of hosts) {
    const request = new Request(`${host}/api/login`, loginReq("good-pass"));
    assert.equal((await login({ request, env })).status, 429, host);
  }
  assert.deepEqual([...caches.store.keys()], [`${THROTTLE_KEY_BASE}1.2.3.4`]);
});

test("login: right password -> 200 with a valid 180-day __Host- cookie", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const { ctx } = makeCtx("/api/login", loginReq("good-pass"), env);
  const res = await login(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { ok: true });
  const setCookie = res.headers.get("set-cookie");
  assert.ok(setCookie.startsWith("__Host-trader_s="), setCookie);
  for (const flag of ["HttpOnly", "Secure", "SameSite=Lax", "Path=/", "Max-Age=15552000"]) {
    assert.ok(setCookie.split("; ").includes(flag), `${flag} in ${setCookie}`);
  }
  assert.ok(!/domain=/i.test(setCookie));
  const token = setCookie.split(";")[0].slice("__Host-trader_s=".length);
  assert.equal(await verifySession(token, env), true);
  assert.equal(await verifySession(token, env, Date.now() + 179 * DAY_MS), true);
  assert.equal(await verifySession(token, env, Date.now() + 181 * DAY_MS), false);
  // no counter to clear: only the lookup happened
  assert.deepEqual(caches.calls.map(([op]) => op), ["match"]);
});

test("login: right password after failures deletes the counter", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  for (let i = 0; i < 3; i++) {
    const { ctx } = makeCtx("/api/login", loginReq("bad-pass"), env);
    await login(ctx);
  }
  const { ctx } = makeCtx("/api/login", loginReq("good-pass"), env);
  assert.equal((await login(ctx)).status, 200);
  assert.equal(caches.store.has(`${THROTTLE_KEY_BASE}1.2.3.4`), false);
  assert.ok(caches.calls.some(([op, key]) => op === "delete" && key === `${THROTTLE_KEY_BASE}1.2.3.4`));
  // the counter starts again from zero
  const { ctx: again } = makeCtx("/api/login", loginReq("bad-pass"), env);
  await login(again);
  assert.equal(caches.store.get(`${THROTTLE_KEY_BASE}1.2.3.4`).body, "1");
});

test("login: a throwing cache never turns a login into a 500; memory still throttles", async (t) => {
  useCaches(t, fakeCaches("throw"));
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const { ctx } = makeCtx("/api/login", loginReq("good-pass"), env);
  assert.equal((await login(ctx)).status, 200);
  for (let i = 0; i < 10; i++) {
    const { ctx: bad } = makeCtx("/api/login", loginReq("bad-pass"), env);
    assert.equal((await login(bad)).status, 401);
  }
  const { ctx: locked } = makeCtx("/api/login", loginReq("good-pass"), env);
  const res = await login(locked);
  assert.equal(res.status, 429);
  assert.equal(res.headers.get("retry-after"), "900");
});

test("login: without the Cache API the in-memory counter throttles", async (t) => {
  useCaches(t, undefined);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  for (let i = 0; i < 10; i++) {
    const { ctx } = makeCtx("/api/login", loginReq("bad-pass", "7.7.7.7"), env);
    assert.equal((await login(ctx)).status, 401);
  }
  const { ctx } = makeCtx("/api/login", loginReq("good-pass", "7.7.7.7"), env);
  assert.equal((await login(ctx)).status, 429);
});

test("login: malformed requests -> 400 without touching the throttle", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const bodies = ["{not json", "", "null", "[]", '"good-pass"', "{}", '{"password":123}', '{"password":""}', '{"pass":"good-pass"}'];
  for (const body of bodies) {
    const { ctx } = makeCtx("/api/login", { method: "POST", body, headers: { "CF-Connecting-IP": "1.2.3.4" } }, env);
    const res = await login(ctx);
    assert.equal(res.status, 400, body);
    assertJsonHeaders(res);
    assert.equal(typeof (await res.json()).error, "string");
  }
  assert.deepEqual(caches.calls, []);
});

test("login: an oversized body -> 413", async (t) => {
  useCaches(t, fakeCaches());
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const { ctx } = makeCtx("/api/login", loginReq("x".repeat(10_000)), env);
  assert.equal((await login(ctx)).status, 413);
});

test("login: requests without CF-Connecting-IP share the 'unknown' bucket", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  const { ctx } = makeCtx("/api/login", loginReq("bad-pass", null), env);
  assert.equal((await login(ctx)).status, 401);
  assert.equal(caches.store.get(`${THROTTLE_KEY_BASE}unknown`).body, "1");
});

test("login: without AUTH_SECRET it still fails closed and never touches the shared cache", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  t.mock.method(console, "error", () => {});
  const env = { ...(await makeEnv()), TRADER_KV: forbiddenKV() };
  delete env.AUTH_SECRET;
  const bad = await pages(env, "/api/login", loginReq("bad-pass"));
  assert.equal(bad.status, 401);
  const good = await pages(env, "/api/login", loginReq("good-pass"));
  assert.equal(good.status, 500); // no session can be signed: never a 200
  assert.deepEqual(await good.json(), { error: "server" });
  assert.equal(good.headers.get("set-cookie"), null);
  assert.deepEqual(caches.calls, []); // no secret, no shared key
});

test("logout clears the cookie and the site's cache and storage", async () => {
  const env = await makeEnv();
  const { ctx } = makeCtx("/api/logout", { method: "POST" }, env);
  const res = await logout(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { ok: true });
  assert.equal(res.headers.get("set-cookie"), "__Host-trader_s=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax");
  assert.equal(res.headers.get("clear-site-data"), '"cache", "storage"');
});

// ================================================================ state

test("state: GET returns the default document when KV is empty", async () => {
  const env = await makeEnv();
  const { ctx } = makeCtx("/api/state", {}, env);
  const res = await stateGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), JSON.parse(JSON.stringify(DEFAULT_STATE)));
  assert.deepEqual(env.TRADER_KV.gets, ["state:owner"]);
});

test("state: GET returns the stored string unchanged", async () => {
  const stored = JSON.stringify(validState({ updated_at: "2026-12-01T00:00:00.000Z" }));
  const env = await makeEnv({ "state:owner": stored });
  const { ctx } = makeCtx("/api/state", {}, env);
  const res = await stateGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.equal(await res.text(), stored);
});

test("state: PUT without X-Base-Updated-At stores the doc and returns {ok, updated_at}", async () => {
  const env = await makeEnv({ "state:owner": JSON.stringify(validState({ updated_at: "2026-12-01T00:00:00.000Z" })) });
  const doc = validState({ updated_at: "1999-01-01T00:00:00.000Z" });
  const before = Date.now();
  const { ctx } = makeCtx("/api/state", putReq(doc), env);
  const res = await statePut(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  const body = await res.json();
  assert.deepEqual(Object.keys(body).sort(), ["ok", "updated_at"]);
  assert.equal(body.ok, true);
  assert.match(body.updated_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
  assert.ok(Date.parse(body.updated_at) >= before - 1000 && Date.parse(body.updated_at) <= Date.now() + 1000);
  assert.deepEqual(env.TRADER_KV.gets, []); // no header: no read needed
  assert.equal(env.TRADER_KV.puts.length, 1);
  assert.equal(env.TRADER_KV.puts[0].key, "state:owner");
  assert.equal(env.TRADER_KV.puts[0].options, undefined);
  assert.deepEqual(JSON.parse(env.TRADER_KV.map.get("state:owner")), { ...doc, updated_at: body.updated_at });
});

test("state: PUT validation errors -> 400 and nothing stored", async () => {
  const env = await makeEnv();
  const bad = [
    [{ ...validState(), evil: 1 }, /evil/],
    [{ v: 1, settings: {}, positions: [] }, /stars/],
    [validState({ v: 2 }), /\bv\b/],
    [validState({ positions: [{ id: "p1", symbol: "X", entry: "10", qty: 1, date: "", stop: null }] }), /entry/],
    [validState({ positions: [{ id: "p1", symbol: "X", entry: 10, qty: 1, date: null, stop: null }] }), /date/],
    [validState({ positions: [{ id: "p1", symbol: "X", entry: 10, qty: 1, date: "" }] }), /stop/],
    [validState({ stars: Array.from({ length: 501 }, (_, i) => `S${i}`) }), /stars/],
    [validState({ stars: ["NVDA", 3] }), /stars/],
    [[], null],
    [null, null],
    ["x", null],
    [42, null],
  ];
  for (const [doc, re] of bad) {
    const { ctx } = makeCtx("/api/state", putReq(JSON.stringify(doc)), env);
    const res = await statePut(ctx);
    assert.equal(res.status, 400, JSON.stringify(doc).slice(0, 80));
    assertJsonHeaders(res);
    const body = await res.json();
    assert.equal(typeof body.error, "string");
    if (re) assert.match(body.error, re);
  }
  assert.deepEqual(env.TRADER_KV.puts, []);
});

test("state: PUT with an invalid optional setting -> 400 naming the key; valid ones are stored as sent", async () => {
  const env = await makeEnv();
  const res = await statePut(makeCtx("/api/state", putReq(validState({ settings: { max_lev: 3 } })), env).ctx);
  assert.equal(res.status, 400);
  assertJsonHeaders(res);
  assert.match((await res.json()).error, /max_lev/);
  assert.deepEqual(env.TRADER_KV.puts, []);

  const settings = { ...validState().settings, cfd_ok: true, max_lev: 1.5, acc_ccys: ["EUR", "USD"], first_trade: "2026-08-01", cfd_ok_at: "2026-11-20" };
  const positions = [{ ...validState().positions[0], vehicle: "cfd" }];
  const ok = await statePut(makeCtx("/api/state", putReq(validState({ settings, positions })), env).ctx);
  assert.equal(ok.status, 200);
  const stored = JSON.parse(env.TRADER_KV.map.get("state:owner"));
  assert.deepEqual(stored.settings, settings);
  assert.deepEqual(stored.positions, positions);
});

test("state: optional t1 is stored; non-finite numbers in the JSON body (1e999) are rejected", async () => {
  const position = (fields) =>
    `{"id":"p1","symbol":"NVDA","entry":${fields.entry ?? "120"},"qty":1,"date":"2026-12-01","stop":null${fields.t1 === undefined ? "" : `,"t1":${fields.t1}`}}`;
  const body = (fields) => `{"v":1,"settings":{},"positions":[${position(fields)}],"stars":[]}`;
  for (const [fields, re] of [
    [{ t1: "1e999" }, /t1/],
    [{ t1: '"150"' }, /t1/],
    [{ t1: "{}" }, /t1/],
    [{ entry: "1e999" }, /entry/],
    [{ entry: "-1e999" }, /entry/],
  ]) {
    const env = await makeEnv();
    const res = await statePut(makeCtx("/api/state", putReq(body(fields)), env).ctx);
    assert.equal(res.status, 400, JSON.stringify(fields));
    assert.match((await res.json()).error, re);
    assert.deepEqual(env.TRADER_KV.puts, []);
  }
  for (const t1 of ["151.2", "null", undefined]) {
    const env = await makeEnv();
    const res = await statePut(makeCtx("/api/state", putReq(body({ t1 })), env).ctx);
    assert.equal(res.status, 200, String(t1));
    const stored = JSON.parse(env.TRADER_KV.map.get("state:owner")).positions[0];
    if (t1 === undefined) assert.equal(Object.hasOwn(stored, "t1"), false);
    else assert.equal(stored.t1, JSON.parse(t1));
  }
});

test("state: PUT with invalid JSON -> 400", async () => {
  const env = await makeEnv();
  for (const body of ["{not json", "", '{"v":1']) {
    const { ctx } = makeCtx("/api/state", putReq(body), env);
    const res = await statePut(ctx);
    assert.equal(res.status, 400, body);
    assert.equal(typeof (await res.json()).error, "string");
  }
  assert.deepEqual(env.TRADER_KV.puts, []);
});

test("state: PUT larger than 100 KB -> 413 and nothing stored", async () => {
  const env = await makeEnv();
  const big = validState({ settings: { blob: "x".repeat(100 * 1024) } });
  const { ctx } = makeCtx("/api/state", putReq(big), env);
  const res = await statePut(ctx);
  assert.equal(res.status, 413);
  assertJsonHeaders(res);
  assert.equal(typeof (await res.json()).error, "string");
  // the limit counts bytes: 60,000 two-byte characters are 120,000 bytes
  const { ctx: ctx2 } = makeCtx("/api/state", putReq(validState({ settings: { note: "ă".repeat(60_000) } })), env);
  assert.equal((await statePut(ctx2)).status, 413);
  // a declared Content-Length over the limit is refused up front
  const { ctx: ctx3 } = makeCtx("/api/state", putReq(validState(), { "Content-Length": String(200 * 1024) }), env);
  assert.equal((await statePut(ctx3)).status, 413);
  assert.deepEqual(env.TRADER_KV.puts, []);
  // just under the limit is fine
  const near = validState({ settings: { blob: "y".repeat(100 * 1024 - 300) } });
  assert.ok(JSON.stringify(near).length <= 100 * 1024);
  const { ctx: ctx4 } = makeCtx("/api/state", putReq(near), env);
  assert.equal((await statePut(ctx4)).status, 200);
});

test("state: X-Base-Updated-At equal to the stored stamp -> saved", async () => {
  const T1 = "2026-12-07T10:00:00.000Z";
  const env = await makeEnv({ "state:owner": JSON.stringify(validState({ updated_at: T1 })) });
  const { ctx } = makeCtx("/api/state", putReq(validState({ stars: ["AAPL"] }), { "X-Base-Updated-At": T1 }), env);
  const res = await statePut(ctx);
  assert.equal(res.status, 200);
  const { updated_at } = await res.json();
  assert.notEqual(updated_at, T1);
  assert.deepEqual(JSON.parse(env.TRADER_KV.map.get("state:owner")).stars, ["AAPL"]);
  assert.deepEqual(env.TRADER_KV.gets, ["state:owner"]);
});

test("state: a stale or empty X-Base-Updated-At -> 409 with the stored doc, nothing written", async () => {
  const T1 = "2026-12-07T10:00:00.000Z";
  const stored = JSON.stringify(validState({ stars: ["SERVER"], updated_at: T1 }));
  for (const base of ["2026-12-01T00:00:00.000Z", "", "garbage"]) {
    const env = await makeEnv({ "state:owner": stored });
    const { ctx } = makeCtx("/api/state", putReq(validState({ stars: ["LOCAL"] }), { "X-Base-Updated-At": base }), env);
    const res = await statePut(ctx);
    assert.equal(res.status, 409, JSON.stringify(base));
    assertJsonHeaders(res);
    const text = await res.text();
    assert.equal(text, `{"error":"conflict","state":${stored}}`);
    assert.deepEqual(JSON.parse(text).state, JSON.parse(stored));
    assert.deepEqual(env.TRADER_KV.puts, []);
    assert.equal(env.TRADER_KV.map.get("state:owner"), stored);
  }
});

test("state: a 409 over a damaged stored text carries state: null (always valid JSON)", async (t) => {
  const logged = t.mock.method(console, "error", () => {});
  const T1 = "2026-12-07T10:00:00.000Z";
  // the tail looks like a stamp written by this server, but the text before it is damaged
  const damaged = `{"v":1,"settings":{BROKEN,"positions":[],"stars":[],"updated_at":"${T1}"}`;
  assert.throws(() => JSON.parse(damaged));
  const env = await makeEnv({ "state:owner": damaged });
  const res = await statePut(
    makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": "2026-01-01T00:00:00.000Z" }), env).ctx,
  );
  assert.equal(res.status, 409);
  assertJsonHeaders(res);
  assert.deepEqual(JSON.parse(await res.text()), { error: "conflict", state: null });
  assert.equal(env.TRADER_KV.map.get("state:owner"), damaged); // nothing written
  assert.equal(logged.mock.callCount(), 1);
  assert.ok(!String(logged.mock.calls[0].arguments).includes("BROKEN"));
  // the matching stamp still lets the owner replace the damaged text
  const env2 = await makeEnv({ "state:owner": damaged });
  const ok = await statePut(makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": T1 }), env2).ctx);
  assert.equal(ok.status, 200);
  assert.doesNotThrow(() => JSON.parse(env2.TRADER_KV.map.get("state:owner")));
});

test("state: X-Base-Updated-At is accepted when nothing (or no stamp) is stored", async (t) => {
  const cases = [
    {},
    { "state:owner": JSON.stringify(validState({ updated_at: null })) },
    { "state:owner": JSON.stringify(validState()) },
  ];
  for (const kv of cases) {
    const env = await makeEnv(kv);
    const { ctx } = makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": "" }), env);
    assert.equal((await statePut(ctx)).status, 200, JSON.stringify(kv));
    assert.equal(env.TRADER_KV.puts.length, 1);
  }
  // an unreadable stored doc is replaced (and logged without its content)
  const logged = t.mock.method(console, "error", () => {});
  const env = await makeEnv({ "state:owner": "{broken" });
  const { ctx } = makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": "2026-01-01T00:00:00.000Z" }), env);
  assert.equal((await statePut(ctx)).status, 200);
  assert.equal(logged.mock.callCount(), 1);
  assert.ok(!String(logged.mock.calls[0].arguments).includes("{broken"));
});

test("state: the stored doc always ends with the server's updated_at (read back without a full parse)", async () => {
  const env = await makeEnv();
  // the client sends updated_at first: the server still writes it as the last key
  const body = '{"updated_at":"1999-01-01T00:00:00.000Z","v":1,"settings":{},"positions":[],"stars":["A"]}';
  const res = await statePut(makeCtx("/api/state", putReq(body), env).ctx);
  assert.equal(res.status, 200);
  const { updated_at } = await res.json();
  const stored = env.TRADER_KV.map.get("state:owner");
  assert.ok(stored.endsWith(`,"updated_at":"${updated_at}"}`), stored);
  assert.deepEqual(Object.keys(JSON.parse(stored)), ["v", "settings", "positions", "stars", "updated_at"]);
});

test("state: a stored doc in another layout is still compared correctly (full-parse fallback)", async () => {
  const T1 = "2026-12-07T10:00:00.000Z";
  const layouts = [
    // updated_at not last
    `{"updated_at":"${T1}","v":1,"settings":{},"positions":[],"stars":[]}`,
    // a decoy at the end inside a string value (escaped quotes) must not be taken for the stamp
    `{"v":1,"settings":{"note":",\\"updated_at\\":\\"2000-01-01T00:00:00.000Z\\"}"},"positions":[],"stars":[],"updated_at":"${T1}","zz":"\\"}"}`,
    // trailing whitespace
    `{"v":1,"settings":{},"positions":[],"stars":[],"updated_at":"${T1}"}\n`,
    // a nested updated_at at the very end is not the document's stamp
    `{"v":1,"settings":{},"positions":[],"stars":[],"updated_at":"${T1}","zz":{"updated_at":"2000-01-01T00:00:00.000Z"}}`,
  ];
  for (const stored of layouts) {
    assert.equal(JSON.parse(stored).updated_at, T1);
    const env = await makeEnv({ "state:owner": stored });
    const ok = await statePut(makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": T1 }), env).ctx);
    assert.equal(ok.status, 200, stored);
    const env2 = await makeEnv({ "state:owner": stored });
    const conflict = await statePut(makeCtx("/api/state", putReq(validState(), { "X-Base-Updated-At": "2000-01-01T00:00:00.000Z" }), env2).ctx);
    assert.equal(conflict.status, 409, stored);
    assert.deepEqual((await conflict.json()).state, JSON.parse(stored));
  }
});

test("state: two devices -> the second save with an old base gets 409, then succeeds after merging", async () => {
  const env = await makeEnv();
  const first = await stateGet(makeCtx("/api/state", {}, env).ctx);
  const base0 = (await first.json()).updated_at ?? "";
  // laptop saves
  const laptop = await statePut(makeCtx("/api/state", putReq(validState({ stars: ["NVDA"] }), { "X-Base-Updated-At": base0 }), env).ctx);
  assert.equal(laptop.status, 200);
  const base1 = (await laptop.json()).updated_at;
  // phone still has base0
  const phone = await statePut(makeCtx("/api/state", putReq(validState({ stars: ["AAPL"] }), { "X-Base-Updated-At": base0 }), env).ctx);
  assert.equal(phone.status, 409);
  const { state } = await phone.json();
  assert.equal(state.updated_at, base1);
  // phone merges and retries with the stamp it just received
  const retry = await statePut(
    makeCtx("/api/state", putReq(validState({ stars: [...state.stars, "AAPL"] }), { "X-Base-Updated-At": state.updated_at }), env).ctx,
  );
  assert.equal(retry.status, 200);
  assert.deepEqual(JSON.parse(env.TRADER_KV.map.get("state:owner")).stars, ["NVDA", "AAPL"]);
});

// ================================================================ live

test("live: default bundle when KV is empty", async () => {
  const env = await makeEnv();
  const { ctx } = makeCtx("/api/live", {}, env);
  const res = await liveGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.equal(await res.text(), DEFAULT_LIVE);
  assert.deepEqual(env.TRADER_KV.gets, ["live:bundle"]);
});

test("live: the stored bundle is passed through byte for byte", async () => {
  const stored = '{"schema":1, "updated_at":"2026-12-08T14:45:07Z","radar":[{"title_ro":"NVDA a atins prețul de intrare (138,40)"}]}\n';
  const env = await makeEnv({ "live:bundle": stored });
  const { ctx } = makeCtx("/api/live", {}, env);
  const res = await liveGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.equal(await res.text(), stored);
});

// ================================================================ intra

const INTRA = {
  NVDA: { t: [1, 2], o: [10, 11], h: [12, 13], l: [9, 10], c: [11, 12], v: [100, 200] },
  "GC=F": { t: [3], o: [1], h: [2], l: [0.5], c: [1.5], v: [7] },
};

test("intra: missing or empty s -> 400", async () => {
  const env = await makeEnv({ "live:intra": JSON.stringify(INTRA) });
  for (const path of ["/api/intra", "/api/intra?s=", "/api/intra?x=NVDA"]) {
    const { ctx } = makeCtx(path, {}, env);
    const res = await intraGet(ctx);
    assert.equal(res.status, 400, path);
    assertJsonHeaders(res);
    assert.equal(typeof (await res.json()).error, "string");
  }
  assert.deepEqual(env.TRADER_KV.gets, []);
});

test("intra: unknown symbol or no data -> 404", async () => {
  const env = await makeEnv({ "live:intra": JSON.stringify(INTRA) });
  for (const s of ["AAPL", "nvda", "__proto__", "constructor", "toString", "hasOwnProperty"]) {
    const { ctx } = makeCtx(`/api/intra?s=${encodeURIComponent(s)}`, {}, env);
    const res = await intraGet(ctx);
    assert.equal(res.status, 404, s);
    assertJsonHeaders(res);
    assert.deepEqual(await res.json(), { error: "fără date" });
  }
  const empty = await makeEnv();
  const { ctx } = makeCtx("/api/intra?s=NVDA", {}, empty);
  const res = await intraGet(ctx);
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "fără date" });
});

test("intra: a known symbol returns just its bars", async () => {
  const env = await makeEnv({ "live:intra": JSON.stringify(INTRA) });
  for (const s of ["NVDA", "GC=F"]) {
    const { ctx } = makeCtx(`/api/intra?s=${encodeURIComponent(s)}`, {}, env);
    const res = await intraGet(ctx);
    assert.equal(res.status, 200, s);
    assertJsonHeaders(res);
    assert.deepEqual(await res.json(), INTRA[s]);
  }
  assert.deepEqual(env.TRADER_KV.gets, ["live:intra", "live:intra"]);
});

test("intra: corrupt stored data -> 500 without details", async (t) => {
  t.mock.method(console, "error", () => {});
  const env = await makeEnv({ "live:intra": '{"NVDA": [broken' });
  const { ctx } = makeCtx("/api/intra?s=NVDA", {}, env);
  const res = await intraGet(ctx);
  assert.equal(res.status, 500);
  assert.deepEqual(await res.json(), { error: "server" });
});

// ================================================================ inst

test("inst: a group number returns the raw KV string", async () => {
  const stored = '{"group":3,"items":[{"s":"BTC-USD","n":"Bitcoin"}]}';
  const env = await makeEnv({ "inst:grp:3": stored, "inst:grp:12": "[12]" });
  const { ctx } = makeCtx("/api/inst/3", {}, env, { params: { grp: "3" } });
  const res = await instGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.equal(await res.text(), stored);
  const { ctx: ctx2 } = makeCtx("/api/inst/12", {}, env, { params: { grp: "12" } });
  assert.equal(await (await instGet(ctx2)).text(), "[12]");
});

test("inst: 'index' returns inst:index", async () => {
  const stored = '{"BTC-USD":3,"EURUSD=X":5}';
  const env = await makeEnv({ "inst:index": stored });
  const { ctx } = makeCtx("/api/inst/index", {}, env, { params: { grp: "index" } });
  const res = await instGet(ctx);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.equal(await res.text(), stored);
  assert.deepEqual(env.TRADER_KV.gets, ["inst:index"]);
});

test("inst: invalid group names -> 400 without a KV read", async () => {
  const env = await makeEnv({ "inst:grp:3": "{}" });
  for (const grp of ["x", "123", "", "-1", "3a", "1.5", " 3", "index2", "../3", "Index"]) {
    const { ctx } = makeCtx(`/api/inst/${encodeURIComponent(grp)}`, {}, env, { params: { grp } });
    const res = await instGet(ctx);
    assert.equal(res.status, 400, JSON.stringify(grp));
    assertJsonHeaders(res);
    assert.equal(typeof (await res.json()).error, "string");
  }
  assert.deepEqual(env.TRADER_KV.gets, []);
});

test("inst: a missing group or index -> 404", async () => {
  const env = await makeEnv();
  for (const grp of ["7", "index"]) {
    const { ctx } = makeCtx(`/api/inst/${grp}`, {}, env, { params: { grp } });
    const res = await instGet(ctx);
    assert.equal(res.status, 404, grp);
    assert.deepEqual(await res.json(), { error: "fără date" });
  }
});

// ================================================================ dayplan

const PLAN_EU = {
  date: "2026-12-10", session: "eu", made_at: "2026-12-10T07:45:11Z",
  entries_until: "2026-12-10T12:00:00Z", close_by: "2026-12-10T16:15:00Z",
  items: [{
    s: "EURUSD=X", xtb: "EURUSD", dir: "buy", order: "Buy Stop", entry: 1.0612, stop: 1.0588, target: 1.066,
    volume: 0.04, risk_eur: 9.37, gain_eur: 18.74, stats: { n: 64, win: 0.406, avg_r: 0.18, pf: 1.31 },
  }],
  skipped: [{ s: "^GDAXI", xtb: "DE40", why: "fără tendință clară: prețul e chiar pe media de 20 de zile" }],
  paper: { days: 20, trades: 9, wins: 4, eur: 34.2, avg_r: 0.31 },
};
const PLAN_US = {
  date: "2026-12-10", session: "us", made_at: "2026-12-10T14:12:40Z",
  entries_until: "2026-12-10T17:00:00Z", close_by: "2026-12-10T20:45:00Z",
  items: [], skipped: [], paper: null,
};
/** A ledger row like the engine writes it (dayplan.py _row); status "neactivat" never traded. */
const ledgerRow = (n, status) => ({
  date: `2026-11-${String(10 + Math.floor(n / 2)).padStart(2, "0")}`, session: n % 2 ? "us" : "eu", s: `S${n}`, xtb: `X${n}`,
  dir: "buy", entry: 10, stop: 9, target: 12, volume: 1, risk_eur: 9, status,
  r: status === "TP" ? 2 : status === "SL" ? -1 : 0, eur: status === "TP" ? 18 : status === "SL" ? -9 : 0,
  fill: null, exit: null, fill_at: null, done_at: null,
});
const dayplanReq = async (env) => dayplanRoute.onRequestGet(makeCtx("/api/dayplan", {}, env).ctx);

test("dayplan: nothing stored -> both plans null and no rows; the three keys are read, nothing is written", async () => {
  const env = await makeEnv();
  const res = await dayplanReq(env);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assert.deepEqual(await res.json(), { eu: null, us: null, recent: [] });
  assert.deepEqual([...env.TRADER_KV.gets].sort(), ["dayplan:eu", "dayplan:ledger", "dayplan:us"]);
  assert.deepEqual([env.TRADER_KV.puts, env.TRADER_KV.deletes], [[], []]);
});

test("dayplan: the plans come back as stored; recent is the last 10 traded rows, newest first, never 'neactivat'", async () => {
  const statuses = ["neactivat", "TP", "SL", "închis la final", "oprit — regula zilei"];
  const ledger = Array.from({ length: 24 }, (_, n) => ledgerRow(n, statuses[n % statuses.length]));
  const env = await makeEnv({
    "dayplan:eu": JSON.stringify(PLAN_EU), "dayplan:us": JSON.stringify(PLAN_US), "dayplan:ledger": JSON.stringify(ledger),
  });
  const res = await dayplanReq(env);
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  const body = await res.json();
  assert.deepEqual(body.eu, PLAN_EU);
  assert.deepEqual(body.us, PLAN_US);
  const traded = ledger.filter((row) => row.status !== "neactivat");
  assert.equal(traded.length, 19);
  assert.deepEqual(body.recent, traded.slice(-10).reverse(), "the rows as stored, the 10 newest, newest first");
  assert.ok(body.recent.every((row) => row.status !== "neactivat"));
  assert.equal(body.recent[0].s, "S23");
});

test("dayplan: a short ledger gives what it has; a ledger of unactivated orders gives none", async () => {
  const short = [ledgerRow(0, "neactivat"), ledgerRow(1, "TP"), ledgerRow(2, "SL")];
  let env = await makeEnv({ "dayplan:ledger": JSON.stringify(short) });
  assert.deepEqual((await (await dayplanReq(env)).json()).recent, [short[2], short[1]]);
  env = await makeEnv({ "dayplan:ledger": JSON.stringify([ledgerRow(0, "neactivat"), ledgerRow(1, "neactivat")]) });
  assert.deepEqual((await (await dayplanReq(env)).json()).recent, []);
  env = await makeEnv({ "dayplan:ledger": "[]" });
  assert.deepEqual((await (await dayplanReq(env)).json()).recent, []);
});

test("dayplan: one damaged value is left out and logged by key, the others still come back", async (t) => {
  const errors = [];
  t.mock.method(console, "error", (...args) => errors.push(args.join(" ")));
  const env = await makeEnv({ "dayplan:eu": '{"date": "SECRET-TEXT", broken', "dayplan:us": JSON.stringify(PLAN_US), "dayplan:ledger": "SECRET-TEXT" });
  const res = await dayplanReq(env);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { eu: null, us: PLAN_US, recent: [] });
  assert.equal(errors.length, 2);
  assert.match(errors[0], /dayplan:eu/);
  assert.match(errors[1], /dayplan:ledger/);
  assert.ok(errors.every((line) => !line.includes("SECRET-TEXT")), "the stored text never reaches the log");
});

test("dayplan: JSON of the wrong kind is left out too (plans are objects, the ledger is a list)", async (t) => {
  t.mock.method(console, "error", () => {});
  for (const bad of ["[1,2]", "null", "42", '"text"', "true"]) {
    const env = await makeEnv({ "dayplan:eu": bad, "dayplan:us": bad });
    assert.deepEqual(await (await dayplanReq(env)).json(), { eu: null, us: null, recent: [] }, bad);
  }
  for (const bad of ["{}", '{"rows":[]}', "null", "7", '"x"']) {
    const env = await makeEnv({ "dayplan:ledger": bad });
    assert.deepEqual((await (await dayplanReq(env)).json()).recent, [], bad);
  }
  // rows that are not objects are skipped, the rest is kept
  const row = ledgerRow(1, "TP");
  const env = await makeEnv({ "dayplan:ledger": JSON.stringify([null, 5, "x", [1], row, null]) });
  assert.deepEqual((await (await dayplanReq(env)).json()).recent, [row]);
});

test("dayplan: a failing KV is the middleware's 500 {error: server}, never a half answer", async (t) => {
  const errors = [];
  t.mock.method(console, "error", (...args) => errors.push(args.join(" ")));
  const env = await makeEnv();
  env.TRADER_KV.get = async () => {
    throw new Error("KV down");
  };
  const res = await pages(env, "/api/dayplan", { headers: { Cookie: await sessionCookie(env) } });
  assert.equal(res.status, 500);
  assertJsonHeaders(res);
  assertSecurityHeaders(res);
  assert.deepEqual(await res.json(), { error: "server" });
  assert.equal(errors.length, 1);
  assert.match(errors[0], /\/api\/dayplan/);
});

// ================================================================ scan

test("scan: only available locally", async () => {
  const env = await makeEnv();
  for (const method of ["GET", "POST"]) {
    const { ctx } = makeCtx("/api/scan", { method }, env);
    const res = await scan(ctx);
    assert.equal(res.status, 404);
    assertJsonHeaders(res);
    assert.deepEqual(await res.json(), { error: "doar local" });
  }
});

// ================================================================ end to end through the Pages model

test("e2e: without a session nothing reads KV and no data leaks", async (t) => {
  useCaches(t, fakeCaches());
  // the live-price routes would call Yahoo: any outgoing request fails the test
  t.mock.method(globalThis, "fetch", async (input) => assert.fail(`no request may leave without a session: ${input}`));
  const env = await makeEnv({
    "state:owner": JSON.stringify(validState({ stars: ["PRIVATE-STAR"], updated_at: "2026-12-07T10:00:00.000Z" })),
    "live:bundle": '{"schema":1,"radar":["PRIVATE-RADAR"]}',
    "live:intra": JSON.stringify(INTRA),
    "inst:grp:3": '{"PRIVATE":1}',
    "inst:index": '{"PRIVATE":1}',
    "dayplan:eu": JSON.stringify({ ...PLAN_EU, date: "PRIVATE-PLAN" }),
    "dayplan:ledger": JSON.stringify([{ ...ledgerRow(1, "TP"), s: "PRIVATE-ROW" }]),
  });
  const requests = [
    ["/api/state", {}],
    ["/api/state", putReq(validState())],
    ["/api/live", {}],
    ["/api/intra?s=NVDA", {}],
    ["/api/inst/3", {}],
    ["/api/inst/index", {}],
    ["/api/dayplan", {}],
    ["/api/dayplan", { headers: { Accept: HTML_ACCEPT } }],
    ["/api/logout", { method: "POST" }],
    ["/api/scan", {}],
    ["/api/quote?s=NVDA&i=1m", {}],
    ["/api/quote?s=NVDA&i=1m", { headers: { Accept: HTML_ACCEPT } }],
    ["/api/quotes?s=NVDA,AAPL", {}],
    ["/data/latest.json", { headers: { Accept: HTML_ACCEPT } }],
    ["/", { headers: { Accept: HTML_ACCEPT } }],
    ["/app.js", {}],
    ["/api/login", { headers: { Accept: HTML_ACCEPT } }],
    ["/api/login", loginReq("bad-pass")],
  ];
  for (const [path, init] of requests) {
    const res = await pages(env, path, init);
    assert.ok([302, 401, 404].includes(res.status), `${init.method || "GET"} ${path} -> ${res.status}`);
    assert.ok(!/PRIVATE|SECRET-PICKS|app shell/.test(await res.text()), path);
    assertSecurityHeaders(res);
  }
  assert.deepEqual(env.TRADER_KV.gets, []);
  assert.deepEqual(env.TRADER_KV.puts, []);
  assert.deepEqual(env.TRADER_KV.deletes, []);
});

test("e2e: with a session /api/dayplan answers {eu, us, recent}; no other method reaches it", async (t) => {
  useCaches(t, fakeCaches());
  const env = await makeEnv({
    "dayplan:eu": JSON.stringify(PLAN_EU),
    "dayplan:ledger": JSON.stringify([ledgerRow(1, "TP"), ledgerRow(2, "neactivat")]),
  });
  const cookie = await sessionCookie(env);
  const res = await pages(env, "/api/dayplan", { headers: { Cookie: cookie } });
  assert.equal(res.status, 200);
  assertJsonHeaders(res);
  assertSecurityHeaders(res);
  assert.deepEqual(await res.json(), { eu: PLAN_EU, us: null, recent: [ledgerRow(1, "TP")] });
  assert.equal(env.TRADER_KV.gets.length, 3);

  // the module exports a GET handler only, so the Pages router sends every other method on to the app shell
  assert.deepEqual(Object.keys(dayplanRoute), ["onRequestGet"]);
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    const other = await pages(env, "/api/dayplan", { method, headers: { Cookie: cookie, Origin: BASE }, body: "{}" });
    assert.match(other.headers.get("content-type"), /^text\/html/, method);
    assert.match(await other.text(), /app shell/, method);
  }
  assert.equal(env.TRADER_KV.gets.length, 3, "no other method read KV");
  assert.deepEqual([env.TRADER_KV.puts, env.TRADER_KV.deletes], [[], []]);
});

test("e2e: log in, read and save state with the concurrency header, log out", async (t) => {
  useCaches(t, fakeCaches());
  const env = await makeEnv();
  const bad = await pages(env, "/api/login", loginReq("nope", "9.9.9.9", { Origin: BASE }));
  assert.equal(bad.status, 401);
  assertSecurityHeaders(bad);

  const res = await pages(env, "/api/login", loginReq("good-pass", "9.9.9.9", { Origin: BASE }));
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("cache-control"), "no-store");
  const cookie = res.headers.get("set-cookie").split(";")[0];
  assert.ok(cookie.startsWith("__Host-trader_s="));
  // the login path never touched KV
  assert.deepEqual([env.TRADER_KV.gets, env.TRADER_KV.puts, env.TRADER_KV.deletes], [[], [], []]);

  const state = await pages(env, "/api/state", { headers: { Cookie: cookie } });
  assert.equal(state.status, 200);
  assert.equal(state.headers.get("cache-control"), "no-store");
  const doc = await state.json();
  assert.deepEqual(doc, JSON.parse(JSON.stringify(DEFAULT_STATE)));

  const saved = await pages(env, "/api/state", putReq({ ...doc, stars: ["NVDA"] }, { Cookie: cookie, Origin: BASE, "X-Base-Updated-At": doc.updated_at ?? "" }));
  assert.equal(saved.status, 200);
  const { ok, updated_at } = await saved.json();
  assert.equal(ok, true);
  const stale = await pages(env, "/api/state", putReq({ ...doc, stars: ["AAPL"] }, { Cookie: cookie, Origin: BASE, "X-Base-Updated-At": "" }));
  assert.equal(stale.status, 409);
  assert.equal((await stale.json()).state.updated_at, updated_at);

  const page = await pages(env, "/", { headers: { Cookie: cookie, Accept: HTML_ACCEPT } });
  assert.equal(page.status, 200);
  assert.match(await page.text(), /app shell/);
  assert.equal(page.headers.get("cache-control"), PRIVATE_CACHE);

  const out = await pages(env, "/api/logout", { method: "POST", headers: { Cookie: cookie, Origin: BASE } });
  assert.equal(out.status, 200);
  assert.match(out.headers.get("set-cookie"), /^__Host-trader_s=; Max-Age=0;/);
  assert.equal(out.headers.get("clear-site-data"), '"cache", "storage"');
});
