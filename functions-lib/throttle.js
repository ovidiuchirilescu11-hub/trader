// Login throttle: at most 10 failed logins per IP bucket per 15 minutes, WITHOUT any KV operation
// (failed logins must never spend the KV write quota that the radar and state saves need).
//
// Best effort by design (the password is ~79 random bits; this only slows down guessing):
// - the Cache API (caches.default) holds a counter per bucket under
//   https://login-throttle.trader.invalid/<k>/__login_fail/<bucket>, where <k> is the first 16 hex chars of
//   HMAC-SHA256(AUTH_SECRET, "login-throttle"). The fixed host lets the production URL and every
//   <hash>.<project>.pages.dev deployment share one counter; <k> keeps other tenants (all of *.pages.dev may
//   be one zone) from reading or planting these keys. Without AUTH_SECRET no shared key is used (memory only;
//   login cannot succeed then anyway). The cache is per Cloudflare data center and is not replicated.
// - an in-memory Map per isolate is kept as well. An attempt is counted there synchronously, before the
//   first await, so parallel guesses see each other (50 at once are 50, not 1). It also covers runtimes
//   without `caches` and caches that silently drop writes. The count used is the larger of the two.
// None of these functions throws: a broken cache never turns a login into a 500.
//
// Flow (functions/api/login.js): beginLoginAttempt -> blocked ? 429 : check the password ->
// loginSucceeded | loginFailed.
import { secretTag } from "./auth.js";

export const LOGIN_MAX_FAILURES = 10;
export const LOGIN_WINDOW_SEC = 900;
export const THROTTLE_ORIGIN = "https://login-throttle.trader.invalid";
export const THROTTLE_TAG_LABEL = "login-throttle";

const WINDOW_MS = LOGIN_WINDOW_SEC * 1000;
const MEMORY_MAX_BUCKETS = 1000;
const memory = new Map(); // bucket -> { count, until }; count includes attempts still in flight

function v4ToHextets(dotted) {
  const octets = dotted.split(".").map(Number);
  if (octets.length !== 4 || octets.some((o) => !Number.isInteger(o) || o < 0 || o > 255)) return null;
  return [((octets[0] << 8) | octets[1]).toString(16), ((octets[2] << 8) | octets[3]).toString(16)];
}

/**
 * Throttle bucket for a client IP: the full address for IPv4, the /64 network for IPv6
 * (one subscriber usually owns a whole /64, so rotating addresses inside it does not help).
 * IPv4-mapped IPv6 (::ffff:a.b.c.d) counts as the IPv4 address.
 */
export function ipBucket(ip) {
  const raw = String(ip ?? "").trim().toLowerCase().slice(0, 64);
  if (!raw) return "unknown";
  if (!raw.includes(":")) return raw;
  const addr = raw.split("%")[0]; // drop a zone id (fe80::1%eth0)
  const halves = addr.split("::");
  if (halves.length > 2) return addr;
  const toGroups = (part) => {
    const out = [];
    for (const g of part ? part.split(":") : []) {
      if (g.includes(".")) {
        const pair = v4ToHextets(g);
        if (!pair) return null;
        out.push(...pair);
      } else out.push(g);
    }
    return out;
  };
  const head = toGroups(halves[0]);
  const tail = halves.length === 2 ? toGroups(halves[1]) : [];
  if (!head || !tail) return addr;
  const fill = halves.length === 2 ? 8 - head.length - tail.length : 0;
  if (fill < 0) return addr;
  const groups = [...head, ...Array(fill).fill("0"), ...tail];
  if (groups.length !== 8 || !groups.every((g) => /^[0-9a-f]{1,4}$/.test(g))) return addr;
  const hex = groups.map((g) => parseInt(g, 16));
  if (hex.slice(0, 5).every((n) => n === 0) && hex[5] === 0xffff) {
    return [hex[6] >> 8, hex[6] & 255, hex[7] >> 8, hex[7] & 255].join(".");
  }
  return `${hex.slice(0, 4).map((n) => n.toString(16)).join(":")}::/64`;
}

// ------------------------------------------------------------------ in-memory counter (per isolate)

function liveEntry(bucket, now) {
  const entry = memory.get(bucket);
  if (entry && entry.until > now) return entry;
  if (entry) memory.delete(bucket);
  return null;
}

function storeEntry(bucket, entry) {
  memory.delete(bucket); // re-insert at the end: Map order = least recently touched first
  memory.set(bucket, entry);
  while (memory.size > MEMORY_MAX_BUCKETS) memory.delete(memory.keys().next().value);
}

/** Synchronously counts one attempt; returns the count before it. */
function reserve(bucket, now) {
  const entry = liveEntry(bucket, now);
  if (entry) {
    entry.count += 1;
    return entry.count - 1;
  }
  storeEntry(bucket, { count: 1, until: now + WINDOW_MS });
  return 0;
}

/** Gives back a reservation (an attempt refused by the limit is not a guess). */
function release(bucket, now) {
  const entry = liveEntry(bucket, now);
  if (!entry) return;
  entry.count -= 1;
  if (entry.count <= 0) memory.delete(bucket);
}

// ------------------------------------------------------------------ shared counter (Cache API)

function cacheStore() {
  try {
    return globalThis.caches?.default ?? null;
  } catch {
    return null;
  }
}

/**
 * Cache API key of a bucket: <THROTTLE_ORIGIN>/<k>/__login_fail/<bucket>, with <k> from secretTag().
 * null without AUTH_SECRET (then no shared key is read or written: memory only).
 */
export async function throttleCacheKey(bucket, env) {
  const tag = await secretTag(env, THROTTLE_TAG_LABEL);
  return tag ? `${THROTTLE_ORIGIN}/${tag}/__login_fail/${encodeURIComponent(bucket)}` : null;
}

/** Runs op(cache, key) when a cache and a key exist; never throws (best effort). */
async function withCacheKey(bucket, env, op, fallback) {
  const cache = cacheStore();
  if (!cache) return fallback;
  try {
    const key = await throttleCacheKey(bucket, env);
    return key ? await op(cache, key) : fallback;
  } catch {
    return fallback; // the in-memory count still applies
  }
}

const cachedCount = (bucket, env) =>
  withCacheKey(bucket, env, async (cache, key) => {
    const hit = await cache.match(key);
    return hit ? parseInt(await hit.text(), 10) || 0 : 0;
  }, 0);

// ------------------------------------------------------------------ public API

/**
 * Starts a login attempt. The attempt is counted in memory synchronously, before the first await, so
 * concurrent attempts in this isolate see each other. Resolves with {failures, blocked}: failures counts
 * earlier attempts (memory, including ones still in flight, or the shared cache, whichever is larger);
 * blocked = failures >= 10, in which case the reservation is given back.
 */
export async function beginLoginAttempt(bucket, env, now = Date.now()) {
  const before = reserve(bucket, now); // synchronous: must stay before any await
  const failures = Math.max(before, await cachedCount(bucket, env));
  const blocked = failures >= LOGIN_MAX_FAILURES;
  if (blocked) release(bucket, now);
  return { failures, blocked };
}

/**
 * Records a failed attempt started with beginLoginAttempt (already counted in memory): restarts the
 * 15-minute window and writes the shared counter. Returns the stored count.
 */
export async function loginFailed(bucket, failures, env, now = Date.now()) {
  const entry = liveEntry(bucket, now);
  const count = Math.max(entry ? entry.count : 0, (Number(failures) || 0) + 1);
  storeEntry(bucket, { count, until: now + WINDOW_MS });
  await withCacheKey(bucket, env, (cache, key) =>
    cache.put(key, new Response(String(count), { headers: { "Cache-Control": `max-age=${LOGIN_WINDOW_SEC}` } })),
  );
  return count;
}

/** A successful login resets the bucket (the cache entry is deleted only when there was a count). */
export async function loginSucceeded(bucket, failures, env) {
  memory.delete(bucket);
  if (!(Number(failures) > 0)) return;
  await withCacheKey(bucket, env, (cache, key) => cache.delete(key));
}

/** Current count without starting an attempt (tests and diagnostics). */
export async function getLoginFailures(bucket, env, now = Date.now()) {
  const entry = liveEntry(bucket, now);
  return Math.max(entry ? entry.count : 0, await cachedCount(bucket, env));
}

/** Test helper: forget every in-memory counter. */
export function resetLoginMemory() {
  memory.clear();
}
