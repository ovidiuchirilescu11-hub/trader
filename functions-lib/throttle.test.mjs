// Tests for functions-lib/throttle.js (login throttle on the Cache API + in-memory counter, no KV).
import test from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import {
  LOGIN_MAX_FAILURES,
  LOGIN_WINDOW_SEC,
  THROTTLE_ORIGIN,
  THROTTLE_TAG_LABEL,
  beginLoginAttempt,
  getLoginFailures,
  ipBucket,
  loginFailed,
  loginSucceeded,
  resetLoginMemory,
  throttleCacheKey,
} from "./throttle.js";
import { fakeCaches } from "./fakes.mjs";

const ENV = { AUTH_SECRET: "k".repeat(64) };

// The expected key, computed independently of auth.js: first 16 hex of HMAC-SHA256(secret, "login-throttle").
const tagOf = (secret) =>
  createHmac("sha256", Buffer.from(secret, "utf8")).update(THROTTLE_TAG_LABEL, "utf8").digest("hex").slice(0, 16);
const keyFor = (bucket, secret = ENV.AUTH_SECRET) =>
  `${THROTTLE_ORIGIN}/${tagOf(secret)}/__login_fail/${encodeURIComponent(bucket)}`;

// Installs `value` as globalThis.caches (undefined = none) for one test, with a fresh in-memory counter.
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

/** One failed login: begin (must not be blocked) + failed. Returns the attempt. */
async function fail(bucket, env = ENV, now = Date.now()) {
  const attempt = await beginLoginAttempt(bucket, env, now);
  assert.equal(attempt.blocked, false, `attempt on ${bucket} unexpectedly blocked`);
  await loginFailed(bucket, attempt.failures, env, now);
  return attempt;
}

test("limits: 10 failures per 15 minutes; fixed host and tag label", () => {
  assert.equal(LOGIN_MAX_FAILURES, 10);
  assert.equal(LOGIN_WINDOW_SEC, 900);
  assert.equal(THROTTLE_ORIGIN, "https://login-throttle.trader.invalid");
  assert.equal(THROTTLE_TAG_LABEL, "login-throttle");
});

test("ipBucket: full IPv4 address, IPv6 grouped by /64", () => {
  const table = {
    "1.2.3.4": "1.2.3.4",
    " 10.0.0.1 ": "10.0.0.1",
    "2001:db8:abcd:12:1:2:3:4": "2001:db8:abcd:12::/64",
    "2001:db8:abcd:12::5": "2001:db8:abcd:12::/64",
    "2001:DB8:ABCD:0012:ffff::1": "2001:db8:abcd:12::/64",
    "2001:0db8:abcd:0012:0000:0000:0000:0001": "2001:db8:abcd:12::/64",
    "2001:db8:abcd:13::1": "2001:db8:abcd:13::/64",
    "2001:db8::1": "2001:db8:0:0::/64",
    "::1": "0:0:0:0::/64",
    "fe80::1%eth0": "fe80:0:0:0::/64",
    "64:ff9b::192.0.2.1": "64:ff9b:0:0::/64",
    "::ffff:1.2.3.4": "1.2.3.4",
    "0:0:0:0:0:ffff:102:304": "1.2.3.4",
    "": "unknown",
    unknown: "unknown",
  };
  for (const [ip, want] of Object.entries(table)) assert.equal(ipBucket(ip), want, ip);
  assert.equal(ipBucket(undefined), "unknown");
  assert.equal(ipBucket(null), "unknown");
  // malformed input still yields a bounded, deterministic bucket
  assert.equal(ipBucket("1:2:3::4::5"), "1:2:3::4::5");
  assert.ok(ipBucket("x".repeat(500)).length <= 64);
});

// ---------------------------------------------------------------- the secret-derived cache key

test("cache key: <origin>/<16-hex HMAC tag>/__login_fail/<bucket>, no other secret material", async () => {
  const secrets = [ENV.AUTH_SECRET, "0123456789abcdef".repeat(4), "s3cr3t-pass-phrase-".repeat(3)];
  for (const secret of secrets) {
    const key = await throttleCacheKey("1.2.3.4", { AUTH_SECRET: secret });
    const tag = tagOf(secret);
    assert.match(tag, /^[0-9a-f]{16}$/);
    assert.equal(key, `https://login-throttle.trader.invalid/${tag}/__login_fail/1.2.3.4`);
    // without the tag only fixed text and the bucket are left: nothing else depends on the secret
    assert.equal(key.replace(tag, "<k>"), "https://login-throttle.trader.invalid/<k>/__login_fail/1.2.3.4");
    // the secret itself never appears (not even an 8-character slice), nor more of the MAC than 16 hex
    for (let i = 0; i + 8 <= secret.length; i++) assert.ok(!key.includes(secret.slice(i, i + 8)), secret);
    const mac = createHmac("sha256", Buffer.from(secret, "utf8")).update(THROTTLE_TAG_LABEL, "utf8").digest("hex");
    assert.ok(!key.includes(mac.slice(0, 17)));
  }
  assert.equal(
    await throttleCacheKey("2001:db8:1:2::/64", ENV),
    `https://login-throttle.trader.invalid/${tagOf(ENV.AUTH_SECRET)}/__login_fail/2001%3Adb8%3A1%3A2%3A%3A%2F64`,
  );
});

test("two secrets give different keys and separate counters; unsecreted keys are ignored", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const A = { AUTH_SECRET: "a".repeat(64) };
  const B = { AUTH_SECRET: "b".repeat(64) };
  const keyA = await throttleCacheKey("1.2.3.4", A);
  const keyB = await throttleCacheKey("1.2.3.4", B);
  assert.notEqual(keyA, keyB);
  assert.notEqual(tagOf(A.AUTH_SECRET), tagOf(B.AUTH_SECRET));
  assert.equal(keyA.replace(tagOf(A.AUTH_SECRET), ""), keyB.replace(tagOf(B.AUTH_SECRET), "")); // only the tag differs
  await fail("1.2.3.4", A);
  resetLoginMemory(); // as seen from another isolate
  assert.equal(await getLoginFailures("1.2.3.4", A), 1);
  assert.equal(await getLoginFailures("1.2.3.4", B), 0);
  // values planted without the right tag (e.g. by another tenant running the public code) are never read
  caches.store.set("https://login-throttle.trader.invalid/__login_fail/9.9.9.9", { body: "99", headers: {} });
  caches.store.set(`https://login-throttle.trader.invalid/${"0".repeat(16)}/__login_fail/9.9.9.9`, { body: "99", headers: {} });
  assert.equal(await getLoginFailures("9.9.9.9", A), 0);
});

test("the tag is computed once per isolate and switches at once when the secret changes", async (t) => {
  const sign = t.mock.method(crypto.subtle, "sign");
  const first = { AUTH_SECRET: `${"c".repeat(64)}-tag-once` };
  const second = { AUTH_SECRET: `${"d".repeat(64)}-tag-once` };
  for (let i = 0; i < 5; i++) {
    assert.equal(await throttleCacheKey(`1.1.1.${i}`, first), keyFor(`1.1.1.${i}`, first.AUTH_SECRET));
  }
  assert.equal(sign.mock.callCount(), 1);
  assert.equal(await throttleCacheKey("1.1.1.1", second), keyFor("1.1.1.1", second.AUTH_SECRET));
  assert.equal(sign.mock.callCount(), 2);
  assert.equal(await throttleCacheKey("1.1.1.1", first), keyFor("1.1.1.1", first.AUTH_SECRET));
  assert.equal(sign.mock.callCount(), 3);
});

test("without AUTH_SECRET no shared key is used; the memory counter still throttles", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  for (const env of [{}, { AUTH_SECRET: "" }, { AUTH_SECRET: "too-short" }, undefined]) {
    assert.equal(await throttleCacheKey("1.2.3.4", env), null);
  }
  for (let i = 0; i < LOGIN_MAX_FAILURES; i++) await fail("8.8.8.8", {});
  assert.deepEqual(await beginLoginAttempt("8.8.8.8", {}), { failures: 10, blocked: true });
  await loginSucceeded("8.8.8.8", 10, {});
  assert.deepEqual(caches.calls, []); // nothing read, written or deleted in the shared cache
});

// ---------------------------------------------------------------- counting

test("sequential failures are counted under the tagged key, then the bucket is blocked", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const key = keyFor("1.2.3.4");
  for (let i = 0; i < LOGIN_MAX_FAILURES; i++) {
    const attempt = await fail("1.2.3.4");
    assert.equal(attempt.failures, i);
    assert.equal(caches.store.get(key).body, String(i + 1));
    assert.equal(caches.store.get(key).headers["cache-control"], "max-age=900");
  }
  const blocked = await beginLoginAttempt("1.2.3.4", ENV);
  assert.deepEqual(blocked, { failures: 10, blocked: true });
  assert.equal(caches.store.get(key).body, "10"); // a refused attempt writes nothing
  assert.equal(await getLoginFailures("1.2.3.4", ENV), 10); // ...and gives its reservation back
  assert.ok(caches.calls.every(([, k]) => k === key));
});

test("a successful login resets the bucket (cache delete only when there was a count)", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  const first = await beginLoginAttempt("4.4.4.4", ENV);
  await loginSucceeded("4.4.4.4", first.failures, ENV);
  assert.ok(!caches.calls.some(([op]) => op === "delete"));
  for (let i = 0; i < 3; i++) await fail("4.4.4.4");
  const attempt = await beginLoginAttempt("4.4.4.4", ENV);
  assert.equal(attempt.failures, 3);
  await loginSucceeded("4.4.4.4", attempt.failures, ENV);
  assert.ok(caches.calls.some(([op, k]) => op === "delete" && k === keyFor("4.4.4.4")));
  assert.equal(caches.store.has(keyFor("4.4.4.4")), false);
  assert.equal(await getLoginFailures("4.4.4.4", ENV), 0);
});

test("IPv6 /64 buckets share one tagged key", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  await fail(ipBucket("2001:db8:1:2::a"));
  assert.deepEqual([...caches.store.keys()], [keyFor("2001:db8:1:2::/64")]);
  resetLoginMemory(); // as seen from another isolate: only the cache knows
  assert.equal(await getLoginFailures(ipBucket("2001:db8:1:2::b"), ENV), 1);
  assert.equal(await getLoginFailures(ipBucket("2001:db8:1:3::a"), ENV), 0);
});

test("a count written by another isolate (cache only) is honoured", async (t) => {
  const caches = fakeCaches();
  useCaches(t, caches);
  caches.store.set(keyFor("5.6.7.8"), { body: "7", headers: {} });
  assert.equal((await beginLoginAttempt("5.6.7.8", ENV)).failures, 7);
  caches.store.set(keyFor("5.6.7.9"), { body: "10", headers: {} });
  assert.deepEqual(await beginLoginAttempt("5.6.7.9", ENV), { failures: 10, blocked: true });
  caches.store.set(keyFor("5.6.7.10"), { body: "garbage", headers: {} });
  assert.equal((await beginLoginAttempt("5.6.7.10", ENV)).failures, 0);
});

test("parallel attempts are all counted: the slot is reserved before the first await", async (t) => {
  for (const cache of [fakeCaches(), undefined]) {
    await t.test(cache ? "with the Cache API" : "memory only", async (tt) => {
      useCaches(tt, cache);
      // two calls without awaiting in between already see each other
      const [a, b] = await Promise.all([beginLoginAttempt("6.6.6.5", ENV), beginLoginAttempt("6.6.6.5", ENV)]);
      assert.deepEqual([a.failures, b.failures], [0, 1]);

      const attempts = await Promise.all(Array.from({ length: 50 }, () => beginLoginAttempt("6.6.6.6", ENV)));
      const going = attempts.filter((x) => !x.blocked);
      assert.equal(going.length, LOGIN_MAX_FAILURES); // 50 guesses at once: only 10 get to the password
      assert.deepEqual(going.map((x) => x.failures).sort((x, y) => x - y), [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
      assert.equal(await getLoginFailures("6.6.6.6", ENV), 10); // the 40 refused ones gave their slot back
      await Promise.all(going.map((x) => loginFailed("6.6.6.6", x.failures, ENV)));
      assert.equal(await getLoginFailures("6.6.6.6", ENV), 10);
      assert.equal((await beginLoginAttempt("6.6.6.6", ENV)).blocked, true);
    });
  }
});

test("the slot is taken synchronously, before beginLoginAttempt's first await", async (t) => {
  useCaches(t, fakeCaches());
  const pending = beginLoginAttempt("7.7.7.6", ENV); // not awaited
  const seen = getLoginFailures("7.7.7.6", ENV); // reads the in-memory count right away
  assert.equal(await seen, 1);
  assert.equal((await pending).failures, 0);
});

test("the window restarts at each failure; refused attempts do not extend it", async (t) => {
  useCaches(t, undefined);
  const t0 = Date.UTC(2026, 11, 8, 9);
  for (let i = 0; i < LOGIN_MAX_FAILURES; i++) await fail("9.9.9.9", ENV, t0 + i * 1000);
  const last = t0 + 9000;
  assert.equal((await beginLoginAttempt("9.9.9.9", ENV, last + 600_000)).blocked, true); // 10 min later
  assert.equal((await beginLoginAttempt("9.9.9.9", ENV, last + 899_999)).blocked, true);
  const after = await beginLoginAttempt("9.9.9.9", ENV, last + 900_000); // 15 min after the LAST failure
  assert.deepEqual(after, { failures: 0, blocked: false });
});

// ---------------------------------------------------------------- failure modes

test("a throwing cache never throws out of the throttle; memory keeps counting", async (t) => {
  const caches = fakeCaches("throw");
  useCaches(t, caches);
  for (let i = 0; i < LOGIN_MAX_FAILURES; i++) await fail("1.1.1.1");
  assert.deepEqual(await beginLoginAttempt("1.1.1.1", ENV), { failures: 10, blocked: true });
  await loginSucceeded("1.1.1.1", 10, ENV);
  assert.equal(await getLoginFailures("1.1.1.1", ENV), 0);
  assert.ok(caches.calls.length >= 20);
});

test("a cache that silently drops writes is backed by the memory counter", async (t) => {
  useCaches(t, fakeCaches("drop"));
  for (let i = 0; i < LOGIN_MAX_FAILURES; i++) await fail("2.2.2.2");
  assert.equal((await beginLoginAttempt("2.2.2.2", ENV)).blocked, true);
});

test("a caches global whose getter throws is treated as no cache", async (t) => {
  const had = Object.getOwnPropertyDescriptor(globalThis, "caches");
  Object.defineProperty(globalThis, "caches", {
    configurable: true,
    get() {
      throw new Error("no cache here");
    },
  });
  resetLoginMemory();
  t.after(() => {
    delete globalThis.caches;
    if (had) Object.defineProperty(globalThis, "caches", had);
    resetLoginMemory();
  });
  await fail("3.3.3.3");
  assert.equal(await getLoginFailures("3.3.3.3", ENV), 1);
});

test("the in-memory counter is bounded (least recently failed buckets evicted)", async (t) => {
  useCaches(t, undefined);
  for (let i = 0; i < 1100; i++) await fail(`10.0.${i >> 8}.${i & 255}`);
  assert.equal(await getLoginFailures("10.0.0.0", ENV), 0); // evicted
  assert.equal(await getLoginFailures(`10.0.${1099 >> 8}.${1099 & 255}`, ENV), 1); // kept
});
