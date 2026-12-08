// Tests for tools/smoke_deploy.mjs (post-deploy check of the password wall), with fake fetches and
// with the real CLI against local HTTP servers.
import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { CHECKS, main, runSmoke } from "../tools/smoke_deploy.mjs";

const BASE = "https://trader-test.pages.dev";
const SCRIPT = fileURLToPath(new URL("../tools/smoke_deploy.mjs", import.meta.url));
const HTML = "text/html; charset=utf-8";
const JSON_TYPE = "application/json; charset=utf-8";

// What a correctly protected deployment answers without a session: [status, content-type, body, headers].
function protectedSite(path) {
  switch (path) {
    case "/data/latest.json":
    case "/api/state":
      return [401, JSON_TYPE, '{"error":"auth"}'];
    case "/":
      return [302, null, "", { Location: "/login?next=%2F" }];
    case "/api/login":
      return [404, JSON_TYPE, '{"error":"not_found"}'];
    case "/icons/__x__":
      return [302, null, "", { Location: "/login?next=%2Ficons%2F__x__" }];
    case "/icons/__x__.png":
      return [404, JSON_TYPE, '{"error":"not_found"}'];
    case "/404.html":
      return [302, null, "", { Location: "/login?next=%2F404.html" }];
    case "/login":
      return [200, HTML, LOGIN_PAGE];
    default:
      return [404, JSON_TYPE, "{}"];
  }
}

const LOGIN_PAGE = '<!doctype html><html lang="ro"><body data-page="login"><form><input type="password"></form></body></html>';
const APP_SHELL = '<!doctype html><html lang="ro"><body><div id="app"></div><script type="module" src="/app.js"></script></body></html>';

// A deploy that left out functions/ (login.html present): static files, and the SPA fallback for the rest.
function openSite(path) {
  if (path === "/data/latest.json") return [200, "application/json", '{"top":["SECRET"]}'];
  if (path === "/login") return [200, HTML, LOGIN_PAGE];
  return [200, HTML, APP_SHELL];
}

// A protected deploy whose login.html is missing: /login falls back to the app shell.
const noLoginPage = (path) => (path === "/login" ? [200, HTML, APP_SHELL] : protectedSite(path));

function fakeFetch(site, seen = []) {
  return async (url, init) => {
    seen.push({ url, init });
    const [status, type, body, extra = {}] = site(new URL(url).pathname);
    return new Response(status === 302 ? null : body, { status, headers: { ...(type ? { "Content-Type": type } : {}), ...extra } });
  };
}

test("the checks cover the wall's key promises", () => {
  assert.deepEqual(
    CHECKS.map((c) => c.path),
    ["/data/latest.json", "/api/state", "/", "/api/login", "/icons/__x__", "/icons/__x__.png", "/404.html", "/login"],
  );
});

test("a protected deployment passes; requests are unauthenticated and never follow redirects", async () => {
  const seen = [];
  const { ok, results } = await runSmoke(BASE, { fetchImpl: fakeFetch(protectedSite, seen), attempts: 1 });
  assert.equal(ok, true, JSON.stringify(results));
  assert.equal(results.length, CHECKS.length);
  assert.ok(results.every((r) => r.ok && typeof r.detail === "string"));
  assert.equal(seen.length, CHECKS.length);
  for (const { url, init } of seen) {
    assert.ok(url.startsWith(`${BASE}/`), url);
    assert.equal(init.redirect, "manual");
    assert.equal(init.method, "GET");
    assert.ok(init.headers.Accept);
    assert.equal(init.headers.Cookie, undefined);
    assert.equal(init.credentials, undefined);
  }
});

test("a deployment without functions/ fails every wall check", async () => {
  const { ok, results } = await runSmoke(BASE, { fetchImpl: fakeFetch(openSite), attempts: 1 });
  assert.equal(ok, false);
  const failed = results.filter((r) => !r.ok).map((r) => r.name);
  assert.deepEqual(failed, [
    "/data/latest.json -> 401",
    "/api/state -> 401",
    "/ -> 302 to /login",
    "GET /api/login is not 200 text/html",
    "/icons/__x__ is not 200 text/html",
    "/icons/__x__.png is not 200 text/html",
    "/404.html is not 200 text/html",
  ]);
  assert.match(results.find((r) => r.name.startsWith("/data")).detail, /^200 application\/json/);
});

test("/login must be the login page (data-page=\"login\"), never the app shell", async () => {
  const { ok, results } = await runSmoke(BASE, { fetchImpl: fakeFetch(noLoginPage), attempts: 1 });
  assert.equal(ok, false);
  const failed = results.filter((r) => !r.ok);
  assert.equal(failed.length, 1);
  assert.match(failed[0].name, /^\/login -> 200 text\/html login page/);
  assert.match(failed[0].detail, /login marker: NO, app shell: YES/);

  const variants = [
    ['<body data-page="login">', true],
    ["<body data-page='login'>", true],
    ['<main DATA-PAGE = "login">', true],
    ['<body data-page="login"><div id="app"></div>', false], // marker but also the app shell
    ['<div id="app"></div>', false],
    ["<title>TRADER</title>", false], // no marker
    ['<body data-page="dashboard">', false],
    // the word "login" alone is not the marker (the app shell links to it)
    ['<title>login</title><a href="/login">Intră</a>', false],
    ['<form action="/api/login" data-form="login">', false],
  ];
  for (const [body, want] of variants) {
    const site = (path) => (path === "/login" ? [200, HTML, body] : protectedSite(path));
    assert.equal((await runSmoke(BASE, { fetchImpl: fakeFetch(site), attempts: 1 })).ok, want, body);
  }
  // the marker in a non-HTML or non-200 answer is not enough
  for (const answer of [[200, "text/plain", LOGIN_PAGE], [404, HTML, LOGIN_PAGE]]) {
    const site = (path) => (path === "/login" ? answer : protectedSite(path));
    assert.equal((await runSmoke(BASE, { fetchImpl: fakeFetch(site), attempts: 1 })).ok, false, String(answer.slice(0, 2)));
  }
});

test("the root must redirect to this site's /login", async () => {
  for (const location of ["https://evil.example/login", "/login.html?next=%2F", "/elsewhere"]) {
    const site = (path) => (path === "/" ? [302, null, "", { Location: location }] : protectedSite(path));
    const { ok, results } = await runSmoke(BASE, { fetchImpl: fakeFetch(site), attempts: 1 });
    assert.equal(ok, false, location);
    assert.deepEqual(results.filter((r) => !r.ok).map((r) => r.name), ["/ -> 302 to /login"]);
  }
  const absolute = (path) => (path === "/" ? [302, null, "", { Location: `${BASE}/login?next=%2F` }] : protectedSite(path));
  assert.equal((await runSmoke(BASE, { fetchImpl: fakeFetch(absolute), attempts: 1 })).ok, true);
});

test("network errors are failures, not crashes", async () => {
  const failing = async () => {
    throw new TypeError("fetch failed");
  };
  const { ok, results } = await runSmoke(BASE, { fetchImpl: failing, attempts: 1 });
  assert.equal(ok, false);
  assert.ok(results.every((r) => !r.ok && /request failed: fetch failed/.test(r.detail)));
});

test("a failing round is retried", async () => {
  let round = 0;
  const flaky = async (url, init) => {
    if (new URL(url).pathname === "/data/latest.json") round += 1;
    return fakeFetch(round === 1 ? openSite : protectedSite)(url, init);
  };
  const logs = [];
  const { ok } = await runSmoke(BASE, { fetchImpl: flaky, attempts: 2, delayMs: 0, log: (m) => logs.push(m) });
  assert.equal(ok, true);
  assert.equal(round, 2);
  assert.equal(logs.length, 1);
});

test("paths are resolved from the site root even when the base URL has a path", async () => {
  const seen = [];
  await runSmoke(`${BASE}/some/page/`, { fetchImpl: fakeFetch(protectedSite, seen), attempts: 1 });
  assert.deepEqual(seen.map((s) => s.url), CHECKS.map((c) => `${BASE}${c.path}`));
});

test("main() refuses a missing or non-http base URL with exit code 2", async (t) => {
  const errors = t.mock.method(console, "error", () => {});
  assert.equal(await main([]), 2);
  assert.equal(await main(["trader-test.pages.dev"]), 2);
  assert.equal(await main(["ftp://x"]), 2);
  assert.equal(errors.mock.callCount(), 3);
});

// ---------------------------------------------------------------- the real CLI against local servers

function serve(site) {
  return new Promise((resolve) => {
    const server = createServer((req, res) => {
      const [status, type, body, extra = {}] = site(new URL(req.url, "http://localhost").pathname);
      res.writeHead(status, { ...(type ? { "Content-Type": type } : {}), ...extra });
      res.end(status === 302 ? "" : body);
    });
    server.listen(0, "127.0.0.1", () => resolve(server));
  });
}

function runCli(args) {
  return new Promise((resolve) => {
    execFile(
      process.execPath,
      [SCRIPT, ...args],
      { env: { ...process.env, SMOKE_ATTEMPTS: "1", SMOKE_DELAY_MS: "0" }, timeout: 30_000 },
      (error, stdout, stderr) => resolve({ code: error ? error.code : 0, stdout, stderr }),
    );
  });
}

test("CLI: exit 0 for a protected site, 1 for an open one, 2 without a URL", async (t) => {
  const good = await serve(protectedSite);
  const bad = await serve(openSite);
  t.after(() => {
    good.close();
    bad.close();
  });
  const pass = await runCli([`http://127.0.0.1:${good.address().port}`]);
  assert.equal(pass.code, 0, pass.stdout + pass.stderr);
  assert.equal((pass.stdout.match(/^PASS /gm) || []).length, CHECKS.length);
  assert.match(pass.stdout, /smoke test passed/);

  const fail = await runCli([`http://127.0.0.1:${bad.address().port}`]);
  assert.equal(fail.code, 1, fail.stdout + fail.stderr);
  assert.match(fail.stdout, /^FAIL {2}\/data\/latest\.json -> 401/m);
  assert.match(fail.stdout, /smoke test FAILED/);

  const usage = await runCli([]);
  assert.equal(usage.code, 2);
  assert.match(usage.stderr, /usage: node tools\/smoke_deploy\.mjs <base_url>/);
});
