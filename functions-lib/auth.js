// Shared helpers for the Pages Functions in functions/ (imported with relative paths; Pages bundles them).
// Runs in the Workers runtime and in Node 24 (tests): only WebCrypto, TextEncoder, atob/btoa, Request/Response.
//
// Free-plan budget is 10 ms CPU per request, so everything here is cheap:
// one SHA-256 or one HMAC per request and no parsing of large KV values.

// "__Host-": the browser only accepts it with Secure, Path=/ and no Domain, so a sibling
// <hash>.<project>.pages.dev deployment cannot plant or overwrite it.
export const SESSION_COOKIE = "__Host-trader_s";
const COOKIE_NAME = SESSION_COOKIE;
const DAY_MS = 86400 * 1000;
const MIN_SECRET_LEN = 32; // AUTH_SECRET is 32 random bytes as hex (64 chars); refuse anything weak or missing
const MAX_TOKEN_LEN = 512; // a real token is ~95 chars
const MAX_PASSWORD_LEN = 256;
const B64URL_RE = /^[A-Za-z0-9_-]+$/;
const COOKIE_VALUE_RE = /^[A-Za-z0-9._-]*$/;

const encoder = new TextEncoder();
const decoder = new TextDecoder();

// ------------------------------------------------------------------ hashing

function toHex(bytes) {
  let out = "";
  for (const b of bytes) out += b.toString(16).padStart(2, "0");
  return out;
}

/** SHA-256 of the UTF-8 encoding of `text`, as lowercase hex. */
export async function sha256hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", encoder.encode(String(text)));
  return toHex(new Uint8Array(digest));
}

/**
 * Constant-time string comparison. Always walks the longer string, so the time
 * does not depend on where the first difference is. Non-strings are never equal.
 */
export function timingSafeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const len = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < len; i++) {
    // charCodeAt past the end is NaN; NaN | 0 === 0
    diff |= (a.charCodeAt(i) | 0) ^ (b.charCodeAt(i) | 0);
  }
  return diff === 0;
}

/**
 * hex(SHA-256(AUTH_SALT + password)) === AUTH_PASSWORD_HASH, compared in constant time.
 * Fails closed (false) when the secrets are missing or malformed. Surrounding whitespace in the
 * stored secrets and an upper-case hash are tolerated (copy/paste accidents).
 */
export async function checkPassword(password, env) {
  if (typeof password !== "string" || password.length === 0 || password.length > MAX_PASSWORD_LEN) return false;
  const salt = typeof env?.AUTH_SALT === "string" ? env.AUTH_SALT.trim() : "";
  const want = typeof env?.AUTH_PASSWORD_HASH === "string" ? env.AUTH_PASSWORD_HASH.trim().toLowerCase() : "";
  if (salt.length === 0 || !/^[0-9a-f]{64}$/.test(want)) return false;
  return timingSafeEqual(await sha256hex(salt + password), want);
}

// ------------------------------------------------------------------ sessions

function b64urlEncode(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64urlDecode(text) {
  // callers check B64URL_RE first; a length of 1 mod 4 is never valid base64
  if (text.length % 4 === 1) throw new Error("bad base64url length");
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function sessionSecret(env) {
  const secret = typeof env?.AUTH_SECRET === "string" ? env.AUTH_SECRET : "";
  return secret.length >= MIN_SECRET_LEN ? secret : null;
}

// The imported HMAC key is kept per isolate (one importKey instead of one per request/cookie).
// Keyed by the secret itself, so a rotated AUTH_SECRET is picked up at once; a failed import is not kept.
let hmacKeyCache = { secret: null, promise: null };

function hmacKey(secret) {
  if (hmacKeyCache.secret !== secret) {
    const promise = crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
      "sign",
      "verify",
    ]);
    hmacKeyCache = { secret, promise };
    promise.catch(() => {
      if (hmacKeyCache.promise === promise) hmacKeyCache = { secret: null, promise: null };
    });
  }
  return hmacKeyCache.promise;
}

let secretTagCache = { secret: null, label: null, promise: null };

/**
 * First 16 hex characters of HMAC-SHA256(AUTH_SECRET, label): a stable tag that only this project can
 * compute, used to namespace shared cache keys (other tenants cannot derive it from the public code).
 * Computed once per isolate (with the cached HMAC key) and recomputed at once when the secret changes.
 * Resolves with null when AUTH_SECRET is missing or too short.
 */
export function secretTag(env, label) {
  const secret = sessionSecret(env);
  if (!secret) return Promise.resolve(null);
  if (secretTagCache.secret !== secret || secretTagCache.label !== label) {
    const promise = hmacKey(secret)
      .then((key) => crypto.subtle.sign("HMAC", key, encoder.encode(String(label))))
      .then((mac) => toHex(new Uint8Array(mac)).slice(0, 16));
    secretTagCache = { secret, label, promise };
    promise.catch(() => {
      if (secretTagCache.promise === promise) secretTagCache = { secret: null, label: null, promise: null };
    });
  }
  return secretTagCache.promise;
}

/**
 * Session token: "<b64url(JSON {u:'owner',exp})>.<b64url(HMAC-SHA256(AUTH_SECRET, payloadB64))>".
 * Throws if AUTH_SECRET is missing or shorter than 32 characters (fail closed).
 */
export async function signSession(env, days = 180, now = Date.now()) {
  const secret = sessionSecret(env);
  if (!secret) throw new Error("AUTH_SECRET is missing or too short");
  const exp = now + days * DAY_MS;
  const payloadB64 = b64urlEncode(encoder.encode(JSON.stringify({ u: "owner", exp })));
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(secret), encoder.encode(payloadB64));
  return `${payloadB64}.${b64urlEncode(new Uint8Array(sig))}`;
}

/** true only for a well-formed, correctly signed, unexpired owner token. Never throws. */
export async function verifySession(token, env, now = Date.now()) {
  try {
    if (typeof token !== "string" || token.length === 0 || token.length > MAX_TOKEN_LEN) return false;
    const secret = sessionSecret(env);
    if (!secret) return false;
    const parts = token.split(".");
    if (parts.length !== 2) return false;
    const [payloadB64, sigB64] = parts;
    if (!B64URL_RE.test(payloadB64) || !B64URL_RE.test(sigB64)) return false;
    const sig = b64urlDecode(sigB64);
    // HMAC-SHA256 is 32 bytes; also refuse non-canonical encodings of it (one token, one spelling)
    if (sig.length !== 32 || b64urlEncode(sig) !== sigB64) return false;
    const valid = await crypto.subtle.verify("HMAC", await hmacKey(secret), sig, encoder.encode(payloadB64));
    if (!valid) return false;
    const payload = JSON.parse(decoder.decode(b64urlDecode(payloadB64)));
    return (
      payload !== null &&
      typeof payload === "object" &&
      payload.u === "owner" &&
      typeof payload.exp === "number" &&
      Number.isFinite(payload.exp) &&
      now < payload.exp
    );
  } catch {
    return false;
  }
}

// ------------------------------------------------------------------ cookies

/** "__Host-trader_s=<token>; Max-Age=<n>; Path=/; HttpOnly; Secure; SameSite=Lax" (no Domain, ever). */
export function cookieHeader(token, maxAgeSec) {
  const value = String(token ?? "");
  if (!COOKIE_VALUE_RE.test(value)) throw new TypeError("invalid cookie value");
  const maxAge = Math.max(0, Math.floor(Number(maxAgeSec) || 0));
  return `${COOKIE_NAME}=${value}; Max-Age=${maxAge}; Path=/; HttpOnly; Secure; SameSite=Lax`;
}

/** Every value of the named cookie in the request's Cookie header (a browser can send several). */
export function readCookies(request, name = COOKIE_NAME) {
  const header = request?.headers?.get("Cookie");
  if (!header) return [];
  const values = [];
  for (const part of header.split(";")) {
    const eq = part.indexOf("=");
    if (eq !== -1 && part.slice(0, eq).trim() === name) values.push(part.slice(eq + 1).trim());
  }
  return values;
}

/** First value of the named cookie, or null when absent. */
export function readCookie(request, name = COOKIE_NAME) {
  return readCookies(request, name)[0] ?? null;
}

// ------------------------------------------------------------------ public paths

// Reachable without a session, and nothing else: the self-contained login page (Pages serves login.html
// at /login and 308-redirects /login.html there), the login endpoint, and what browsers fetch without
// cookies (the web manifest and its icons). Not /404.html: without that file Pages answers it with the
// app shell (index.html, 200), and with it Pages redirects to /404, which needs a session anyway.
export const PUBLIC_PATHS = Object.freeze(["/login", "/login.html", "/manifest.webmanifest", "/api/login"]);
export const PUBLIC_PREFIXES = Object.freeze(["/icons/"]);

// Only image files directly inside /icons/: no subfolders, percent-escapes, backslashes or dot-dot.
const PUBLIC_ICON_RE = /^\/icons\/[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}\.(?:png|svg|ico|webp|jpe?g|gif)$/;

/** Exact match on the public list; everything else needs a session. */
export function isPublic(pathname) {
  if (typeof pathname !== "string") return false;
  if (PUBLIC_PATHS.includes(pathname)) return true;
  return PUBLIC_ICON_RE.test(pathname) && !pathname.includes("..");
}

// ------------------------------------------------------------------ data defaults and validation

function deepFreeze(value) {
  for (const inner of Object.values(value)) {
    if (inner !== null && typeof inner === "object") deepFreeze(inner);
  }
  return Object.freeze(value);
}

/** Owner state when KV has none yet (data-schema doc, "Owner state"). Frozen: never mutate, copy it. */
export const DEFAULT_STATE = deepFreeze({
  v: 1,
  settings: {
    account: 1000,
    currency: "EUR",
    risk_pct: 1.0,
    alerts: {
      telegram: true,
      quiet_from: "00:00",
      quiet_to: "07:00",
      types: ["entry", "stop", "target", "move", "news", "event", "trend"],
    },
  },
  positions: [],
  stars: [],
  updated_at: null,
});

/** Live bundle when KV has none yet (the web app shows "not available yet"). */
export const DEFAULT_LIVE = '{"schema":1,"radar":[],"market":[],"news":[],"calendar":[],"earnings":[],"mood":{},"meta":{}}';

const STATE_KEYS = new Set(["v", "settings", "positions", "stars", "updated_at"]);
const REQUIRED_STATE_KEYS = ["v", "settings", "positions", "stars"];
export const MAX_STARS = 500;

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

const isFiniteNumber = (value) => typeof value === "number" && Number.isFinite(value);
const isNonEmptyString = (value) => typeof value === "string" && value.length > 0;

// Optional owner settings (the execution tips). Absent means the default, which only the web app applies:
// nothing is added to DEFAULT_STATE. The same rules live in web/lib/statecheck.js and engine/trader/serve.py.
const SETTING_CCYS = ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"];
const MAX_LEVS = [1, 1.5, 2];
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/** "YYYY-MM-DD" naming a real calendar day, years 0001–9999 (what Python's date.fromisoformat accepts). */
function isIsoDate(x) {
  if (typeof x !== "string" || !ISO_DATE_RE.test(x)) return false;
  const [y, m, d] = x.split("-").map(Number);
  const day = new Date(0);
  day.setUTCFullYear(y, m - 1, d); // a UTC round trip; Date.UTC would turn the years 0–99 into 1900–1999
  return y >= 1 && day.getUTCFullYear() === y && day.getUTCMonth() === m - 1 && day.getUTCDate() === d;
}

const isCcyList = (v) =>
  Array.isArray(v) && v.length >= 1 && v.length <= 8 && v.every((c) => SETTING_CCYS.includes(c)) && new Set(v).size === v.length;

/** Error message for the first invalid optional settings key, or null. Only the keys that are present are checked. */
function settingsError(s) {
  if (Object.hasOwn(s, "cfd_ok") && typeof s.cfd_ok !== "boolean") return "settings.cfd_ok trebuie să fie true sau false";
  if (Object.hasOwn(s, "max_lev") && !(isFiniteNumber(s.max_lev) && MAX_LEVS.includes(s.max_lev))) {
    return "settings.max_lev trebuie să fie 1, 1,5 sau 2";
  }
  if (Object.hasOwn(s, "acc_ccys") && !isCcyList(s.acc_ccys)) {
    return `settings.acc_ccys trebuie să fie o listă de 1–8 monede diferite dintre ${SETTING_CCYS.join(", ")}`;
  }
  for (const key of ["first_trade", "cfd_ok_at"]) {
    if (Object.hasOwn(s, key) && !isIsoDate(s[key])) return `settings.${key} trebuie să fie o dată AAAA-LL-ZZ`;
  }
  return null;
}

function positionError(p) {
  if (!isPlainObject(p)) return "trebuie să fie un obiect";
  if (!isNonEmptyString(p.id)) return "id trebuie să fie un text";
  if (!isNonEmptyString(p.symbol)) return "symbol trebuie să fie un text";
  if (!isFiniteNumber(p.entry)) return "entry trebuie să fie un număr";
  if (!isFiniteNumber(p.qty)) return "qty trebuie să fie un număr";
  if (p.stop !== null && !isFiniteNumber(p.stop)) return "stop trebuie să fie un număr sau null";
  if (typeof p.date !== "string") return "date trebuie să fie un text";
  // optional: the plan's first target, stored when the position is added from an instrument page
  if (Object.hasOwn(p, "t1") && p.t1 !== null && !isFiniteNumber(p.t1)) return "t1 trebuie să fie un număr sau null";
  // optional: "cfd" for a CFD; absent means the real share or ETF
  if (Object.hasOwn(p, "vehicle") && p.vehicle !== "real" && p.vehicle !== "cfd") return "vehicle trebuie să fie real sau cfd";
  return null;
}

/**
 * Error message (Romanian, shown to the owner) for an invalid state document, or null when valid.
 * Required: v === 1, settings object, positions (objects with non-empty string id and symbol, finite
 * entry and qty, stop finite or null, date string, optional t1 finite or null, optional vehicle "real" or
 * "cfd"), stars (at most 500 strings). Optional: updated_at (string or null; the server overwrites it).
 * Optional settings keys, checked only when present: cfd_ok (boolean), max_lev (1, 1.5 or 2), acc_ccys
 * (1–8 distinct codes of SETTING_CCYS), first_trade and cfd_ok_at (YYYY-MM-DD dates). Any other top-level
 * key is rejected; other keys inside settings or a position are kept as they are.
 */
export function validateState(obj) {
  if (!isPlainObject(obj)) return "documentul trebuie să fie un obiect JSON";
  for (const key of Object.keys(obj)) {
    if (!STATE_KEYS.has(key)) return `cheie necunoscută: ${key.slice(0, 40)}`;
  }
  for (const key of REQUIRED_STATE_KEYS) {
    if (!Object.hasOwn(obj, key)) return `lipsește cheia: ${key}`;
  }
  if (obj.v !== 1) return "v trebuie să fie 1";
  if (!isPlainObject(obj.settings)) return "settings trebuie să fie un obiect";
  const se = settingsError(obj.settings);
  if (se) return se;
  if (!Array.isArray(obj.positions)) return "positions trebuie să fie o listă";
  for (let i = 0; i < obj.positions.length; i++) {
    const error = positionError(obj.positions[i]);
    if (error) return `positions[${i}]: ${error}`;
  }
  if (!Array.isArray(obj.stars)) return "stars trebuie să fie o listă";
  if (obj.stars.length > MAX_STARS) return `stars poate avea cel mult ${MAX_STARS} simboluri`;
  if (!obj.stars.every((s) => typeof s === "string")) return "stars trebuie să conțină doar texte";
  if (Object.hasOwn(obj, "updated_at") && obj.updated_at !== null && typeof obj.updated_at !== "string") {
    return "updated_at trebuie să fie un text sau null";
  }
  return null;
}

// ------------------------------------------------------------------ responses and bodies

const JSON_CONTENT_TYPE = "application/json; charset=utf-8";

/** Response for an already-serialized JSON string (raw KV values are passed through untouched). */
export function rawJson(text, status = 200, headers = {}) {
  const h = new Headers({ "content-type": JSON_CONTENT_TYPE, "cache-control": "no-store" });
  new Headers(headers).forEach((value, key) => h.set(key, value));
  return new Response(text, { status, headers: h });
}

/** JSON response with `application/json; charset=utf-8` and `cache-control: no-store`. */
export function json(data, status = 200, headers = {}) {
  return rawJson(JSON.stringify(data), status, headers);
}

/**
 * The request body as UTF-8 text, or null when it is larger than maxBytes. A declared Content-Length
 * over the limit is refused without reading; otherwise reading stops as soon as the limit is passed.
 */
export async function readBodyText(request, maxBytes) {
  const declared = Number(request.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > maxBytes) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      try {
        await reader.cancel();
      } catch {
        // ignore: we are refusing the body anyway
      }
      return null;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return decoder.decode(bytes);
}
