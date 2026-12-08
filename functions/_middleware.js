// Guards every path (static files included) with the session cookie. Only the exact public list in
// functions-lib/auth.js (login page, login endpoint, manifest, icons) is reachable without one.
// Adds security and cache headers to every response.
import { isPublic, json, readCookies, verifySession } from "../functions-lib/auth.js";

const SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "same-origin",
  "X-Frame-Options": "DENY",
  "X-Robots-Tag": "noindex, nofollow",
};
const PRIVATE_CACHE = "private, max-age=0, must-revalidate";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
// Public paths allowed to answer with HTML. Any other public path answering HTML is Pages' SPA fallback
// (index.html for unknown paths) or its 404.html, and becomes a JSON 404, so the app shell never leaks.
const PUBLIC_HTML_PATHS = new Set(["/login", "/login.html"]);
const MAX_SESSION_COOKIES = 4;
const MAX_NEXT_LEN = 2048;

const contentType = (res) => (res.headers.get("Content-Type") || "").toLowerCase();

function publicResponseAllowed(path, res) {
  const type = contentType(res);
  if (type.startsWith("text/html") && !PUBLIC_HTML_PATHS.has(path)) return false;
  // /icons/* serves images only (redirects, 304s and errors carry no file and pass)
  if (path.startsWith("/icons/") && res.status >= 200 && res.status < 300 && !type.startsWith("image/")) return false;
  return true;
}

async function hasSession(request, env) {
  for (const token of readCookies(request).slice(0, MAX_SESSION_COOKIES)) {
    if (token && (await verifySession(token, env))) return true; // any valid one is enough
  }
  return false;
}

// Returns [response, kind]; kind is "public" (from next(), public path), "protected" (from next(),
// valid session) or "generated" (made here).
async function guard(context) {
  const { request, env } = context;
  const url = new URL(request.url); // WHATWG parsing already resolved "." / ".." segments
  const path = url.pathname;

  // CSRF defence in depth (the cookie is also SameSite=Lax): a browser always sends Origin on
  // cross-origin POST/PUT/DELETE; same-origin calls and non-browser clients pass.
  const origin = request.headers.get("Origin");
  if (origin !== null && UNSAFE_METHODS.has(request.method) && origin !== url.origin) {
    return [json({ error: "origin" }, 403), "generated"];
  }

  if (isPublic(path)) {
    const res = await context.next();
    if (!publicResponseAllowed(path, res)) return [json({ error: "not_found" }, 404), "generated"];
    return [res, "public"];
  }

  if (await hasSession(request, env)) return [await context.next(), "protected"];

  const accept = request.headers.get("Accept") || "";
  if (path.startsWith("/api/") || path.startsWith("/data/") || !accept.includes("text/html")) {
    return [json({ error: "auth" }, 401), "generated"];
  }
  // Collapse leading slashes so "next" can never be a protocol-relative URL ("//evil.example").
  let target = (path + url.search).replace(/^\/+/, "/");
  if (target.length > MAX_NEXT_LEN) target = "/";
  const redirect = new Response(null, {
    status: 302,
    headers: { Location: "/login?next=" + encodeURIComponent(target) },
  });
  return [redirect, "generated"];
}

function finalize(res, kind, path) {
  const out = new Response(res.body, res); // responses from next() can have immutable headers
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) out.headers.set(name, value);
  if (path.startsWith("/api/") || kind === "generated") out.headers.set("Cache-Control", "no-store");
  else if (kind === "protected") out.headers.set("Cache-Control", PRIVATE_CACHE);
  return out;
}

export async function onRequest(context) {
  let path = "?";
  try {
    path = new URL(context.request.url).pathname;
    const [res, kind] = await guard(context);
    return finalize(res, kind, path);
  } catch (err) {
    // Log only the error type and a short message (never request bodies, cookies or secrets).
    console.error(`[middleware] ${context.request?.method} ${path}: ${err?.name}: ${String(err?.message).slice(0, 200)}`);
    return finalize(json({ error: "server" }, 500), "generated", path);
  }
}
