// Post-deploy smoke test of the password wall, with unauthenticated requests only (no dependencies).
// It catches a deploy that left out functions/ and would publish the whole site.
//
//   node tools/smoke_deploy.mjs https://<project>.pages.dev
//
// Exit code: 0 = every check passed, 1 = a check failed, 2 = bad usage.
// Env: SMOKE_ATTEMPTS (default 3) and SMOKE_DELAY_MS (default 10000) retry a failing round,
// because a fresh deployment can take a few seconds to reach the production URL.
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8";

const isHtml = (res) => (res.headers.get("content-type") || "").toLowerCase().startsWith("text/html");
const isHtml200 = (res) => res.status === 200 && isHtml(res);

// web/login.html carries data-page="login" on a stable element; the app shell (index.html) has id="app".
export const LOGIN_MARKER_RE = /\bdata-page\s*=\s*["']login["']/i;
export const APP_SHELL_RE = /\bid\s*=\s*["']app["']/i;

function redirectsToLogin(res, base) {
  const location = res.headers.get("location");
  if (res.status !== 302 || !location) return false;
  const target = new URL(location, base);
  return target.origin === base.origin && target.pathname === "/login";
}

const notHtml200 = (path) => ({ name: `${path} is not 200 text/html`, path, accept: HTML_ACCEPT, pass: (res) => !isHtml200(res) });

export const CHECKS = Object.freeze([
  { name: "/data/latest.json -> 401", path: "/data/latest.json", accept: "application/json", pass: (res) => res.status === 401 },
  { name: "/api/state -> 401", path: "/api/state", accept: "application/json", pass: (res) => res.status === 401 },
  { name: "/ -> 302 to /login", path: "/", accept: HTML_ACCEPT, pass: redirectsToLogin },
  { ...notHtml200("/api/login"), name: "GET /api/login is not 200 text/html" },
  notHtml200("/icons/__x__"),
  notHtml200("/icons/__x__.png"),
  notHtml200("/404.html"),
  {
    name: '/login -> 200 text/html login page (data-page="login", no id="app")',
    path: "/login",
    accept: HTML_ACCEPT,
    readBody: true,
    pass: (res, _base, text) => isHtml200(res) && LOGIN_MARKER_RE.test(text) && !APP_SHELL_RE.test(text),
  },
]);

async function runCheck(check, base, fetchImpl) {
  const url = new URL(check.path, base).href;
  try {
    const res = await fetchImpl(url, { method: "GET", redirect: "manual", headers: { Accept: check.accept } });
    let text = "";
    if (check.readBody) text = await res.text();
    else {
      try {
        await res.body?.cancel();
      } catch {
        // the body is not needed
      }
    }
    const ok = Boolean(check.pass(res, base, text));
    const location = res.headers.get("location");
    let detail = `${res.status} ${res.headers.get("content-type") || "-"}${location ? ` -> ${location}` : ""}`;
    if (check.readBody) {
      detail += `, login marker: ${LOGIN_MARKER_RE.test(text) ? "yes" : "NO"}, app shell: ${APP_SHELL_RE.test(text) ? "YES" : "no"}`;
    }
    return { name: check.name, ok, detail };
  } catch (err) {
    return { name: check.name, ok: false, detail: `request failed: ${err?.message || err}` };
  }
}

/**
 * Runs every check against baseUrl. A failing round is retried (attempts, delayMs).
 * Resolves with {ok, results: [{name, ok, detail}]}; never rejects for HTTP or network errors.
 */
export async function runSmoke(baseUrl, { fetchImpl = globalThis.fetch, attempts = 3, delayMs = 10_000, log = () => {} } = {}) {
  const base = new URL(baseUrl);
  let results = [];
  for (let attempt = 1; attempt <= Math.max(1, attempts); attempt++) {
    results = [];
    for (const check of CHECKS) results.push(await runCheck(check, base, fetchImpl));
    if (results.every((r) => r.ok)) break;
    if (attempt < attempts) {
      log(`attempt ${attempt} failed, retrying in ${delayMs} ms`);
      await new Promise((done) => setTimeout(done, delayMs));
    }
  }
  return { ok: results.every((r) => r.ok), results };
}

export async function main(argv, env = process.env) {
  const baseUrl = argv[0];
  if (!baseUrl || !/^https?:\/\/[^/]/i.test(baseUrl)) {
    console.error("usage: node tools/smoke_deploy.mjs <base_url>   (e.g. https://trader-abcd.pages.dev)");
    return 2;
  }
  const attempts = Number(env.SMOKE_ATTEMPTS) || 3;
  const delayMs = env.SMOKE_DELAY_MS !== undefined && env.SMOKE_DELAY_MS !== "" ? Number(env.SMOKE_DELAY_MS) : 10_000;
  const { ok, results } = await runSmoke(baseUrl, { attempts, delayMs, log: (m) => console.log(m) });
  for (const r of results) console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}  (${r.detail})`);
  console.log(ok ? "smoke test passed" : "smoke test FAILED: the site may be online without the password wall");
  return ok ? 0 : 1;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  process.exitCode = await main(process.argv.slice(2));
}
