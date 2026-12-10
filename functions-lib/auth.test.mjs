// Unit tests for functions-lib/auth.js (run: node --test "functions-lib/*.test.mjs").
import test from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import {
  sha256hex,
  timingSafeEqual,
  checkPassword,
  signSession,
  verifySession,
  cookieHeader,
  readCookie,
  readCookies,
  SESSION_COOKIE,
  PUBLIC_PATHS,
  PUBLIC_PREFIXES,
  isPublic,
  DEFAULT_STATE,
  DEFAULT_LIVE,
  MAX_STARS,
  validateState,
  json,
  rawJson,
  readBodyText,
} from "./auth.js";

const SECRET = "k".repeat(64);
const DAY_MS = 86400 * 1000;
const NOW = Date.UTC(2026, 11, 7, 12, 0, 0);

async function makeEnv(over = {}) {
  return {
    AUTH_SALT: "s4lt",
    AUTH_PASSWORD_HASH: await sha256hex("s4lt" + "good-pass"),
    AUTH_SECRET: SECRET,
    ...over,
  };
}

const b64url = (buf) => Buffer.from(buf).toString("base64url");
const decodePart = (part) => JSON.parse(Buffer.from(part, "base64url").toString("utf8"));

// Builds a token exactly as the contract describes, independently of auth.js (node:crypto HMAC).
function craftToken(payloadObjOrText, secret = SECRET) {
  const text = typeof payloadObjOrText === "string" ? payloadObjOrText : JSON.stringify(payloadObjOrText);
  const payloadB64 = b64url(Buffer.from(text, "utf8"));
  const sig = createHmac("sha256", Buffer.from(secret, "utf8")).update(payloadB64, "utf8").digest();
  return `${payloadB64}.${b64url(sig)}`;
}

// ---------------------------------------------------------------- sha256hex

test("sha256hex matches the FIPS 180-2 'abc' vector", async () => {
  assert.equal(await sha256hex("abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
});

test("sha256hex of the empty string and of UTF-8 text", async () => {
  assert.equal(await sha256hex(""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  const text = "parolă șî țâ €";
  assert.equal(await sha256hex(text), createHash("sha256").update(text, "utf8").digest("hex"));
  assert.match(await sha256hex(text), /^[0-9a-f]{64}$/);
});

// ---------------------------------------------------------------- timingSafeEqual

test("timingSafeEqual: equal, different, different lengths, non-strings", () => {
  assert.equal(timingSafeEqual("abc", "abc"), true);
  assert.equal(timingSafeEqual("", ""), true);
  assert.equal(timingSafeEqual("abc", "abd"), false);
  assert.equal(timingSafeEqual("abc", "Abc"), false);
  assert.equal(timingSafeEqual("abc", "abcd"), false);
  assert.equal(timingSafeEqual("abcd", "abc"), false);
  assert.equal(timingSafeEqual("", "a"), false);
  assert.equal(timingSafeEqual("a\u0000", "a"), false);
  assert.equal(timingSafeEqual(undefined, "a"), false);
  assert.equal(timingSafeEqual(null, null), false);
  assert.equal(timingSafeEqual(123, "123"), false);
});

// ---------------------------------------------------------------- checkPassword

test("checkPassword accepts only the right password", async () => {
  const env = await makeEnv();
  assert.equal(await checkPassword("good-pass", env), true);
  assert.equal(await checkPassword("good-pas", env), false);
  assert.equal(await checkPassword("good-pass ", env), false);
  assert.equal(await checkPassword("GOOD-PASS", env), false);
  assert.equal(await checkPassword("", env), false);
  assert.equal(await checkPassword(undefined, env), false);
  assert.equal(await checkPassword(12345, env), false);
  assert.equal(await checkPassword({ toString: () => "good-pass" }, env), false);
});

test("checkPassword fails closed when the secrets are missing", async () => {
  const env = await makeEnv();
  assert.equal(await checkPassword("good-pass", { ...env, AUTH_PASSWORD_HASH: undefined }), false);
  assert.equal(await checkPassword("good-pass", { ...env, AUTH_PASSWORD_HASH: "" }), false);
  assert.equal(await checkPassword("good-pass", { ...env, AUTH_SALT: undefined }), false);
  assert.equal(await checkPassword("good-pass", {}), false);
  assert.equal(await checkPassword("good-pass", undefined), false);
  // The hash of the empty salt + password must not be accepted when the salt is missing.
  const noSalt = { AUTH_PASSWORD_HASH: await sha256hex("good-pass"), AUTH_SECRET: SECRET };
  assert.equal(await checkPassword("good-pass", noSalt), false);
});

test("checkPassword tolerates an upper-case or whitespace-padded stored hash", async () => {
  const env = await makeEnv();
  const padded = { ...env, AUTH_SALT: " s4lt\n", AUTH_PASSWORD_HASH: `  ${env.AUTH_PASSWORD_HASH.toUpperCase()}\n` };
  assert.equal(await checkPassword("good-pass", padded), true);
  assert.equal(await checkPassword("bad-pass", padded), false);
});

// ---------------------------------------------------------------- sessions

test("signSession produces <b64url payload>.<b64url HMAC> with u=owner and exp", async () => {
  const env = await makeEnv();
  const token = await signSession(env, 180, NOW);
  assert.match(token, /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}$/);
  const [payloadB64] = token.split(".");
  assert.deepEqual(decodePart(payloadB64), { u: "owner", exp: NOW + 180 * DAY_MS });
  // Same bytes as an independent node:crypto implementation of the contract.
  assert.equal(token, craftToken({ u: "owner", exp: NOW + 180 * DAY_MS }));
});

test("signSession defaults to 180 days from now", async () => {
  const env = await makeEnv();
  const before = Date.now();
  const token = await signSession(env);
  const { exp } = decodePart(token.split(".")[0]);
  assert.ok(exp >= before + 180 * DAY_MS && exp <= Date.now() + 180 * DAY_MS);
});

test("verifySession accepts a fresh token until it expires", async () => {
  const env = await makeEnv();
  const token = await signSession(env, 1, NOW);
  assert.equal(await verifySession(token, env, NOW), true);
  assert.equal(await verifySession(token, env, NOW + DAY_MS - 1), true);
  assert.equal(await verifySession(token, env, NOW + DAY_MS), false);
  assert.equal(await verifySession(token, env, NOW + DAY_MS + 1), false);
  assert.equal(await verifySession(token, env, NOW + 400 * DAY_MS), false);
  assert.equal(await verifySession(await signSession(env), env), true);
});

test("verifySession rejects a tampered payload", async () => {
  const env = await makeEnv();
  const token = await signSession(env, 1, NOW);
  const [payloadB64, sig] = token.split(".");
  const longer = b64url(Buffer.from(JSON.stringify({ u: "owner", exp: NOW + 9999 * DAY_MS })));
  assert.equal(await verifySession(`${longer}.${sig}`, env, NOW), false);
  const flipped = (payloadB64[0] === "A" ? "B" : "A") + payloadB64.slice(1);
  assert.equal(await verifySession(`${flipped}.${sig}`, env, NOW), false);
});

test("verifySession rejects a tampered or foreign signature", async () => {
  const env = await makeEnv();
  const token = await signSession(env, 1, NOW);
  const [payloadB64, sig] = token.split(".");
  const flipped = sig.slice(0, -2) + (sig.at(-2) === "A" ? "B" : "A") + sig.at(-1);
  assert.equal(await verifySession(`${payloadB64}.${flipped}`, env, NOW), false);
  const other = (await signSession(env, 2, NOW)).split(".")[1];
  assert.equal(await verifySession(`${payloadB64}.${other}`, env, NOW), false);
  // Signed with another secret.
  const foreign = await signSession({ AUTH_SECRET: "z".repeat(64) }, 1, NOW);
  assert.equal(await verifySession(foreign, env, NOW), false);
  // Non-canonical base64url of the right signature bytes (the last char carries 2 unused bits).
  const last = sig.at(-1);
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  const twin = alphabet[alphabet.indexOf(last) ^ 1];
  assert.equal(Buffer.from(sig.slice(0, -1) + twin, "base64url").equals(Buffer.from(sig, "base64url")), true);
  assert.equal(await verifySession(`${payloadB64}.${sig.slice(0, -1)}${twin}`, env, NOW), false);
});

test("verifySession checks the payload content even when the signature is valid", async () => {
  const env = await makeEnv();
  assert.equal(await verifySession(craftToken({ u: "owner", exp: NOW + DAY_MS }), env, NOW), true);
  assert.equal(await verifySession(craftToken({ u: "admin", exp: NOW + DAY_MS }), env, NOW), false);
  assert.equal(await verifySession(craftToken({ exp: NOW + DAY_MS }), env, NOW), false);
  assert.equal(await verifySession(craftToken({ u: "owner", exp: String(NOW + DAY_MS) }), env, NOW), false);
  assert.equal(await verifySession(craftToken({ u: "owner" }), env, NOW), false);
  assert.equal(await verifySession(craftToken("not json"), env, NOW), false);
  assert.equal(await verifySession(craftToken("null"), env, NOW), false);
  assert.equal(await verifySession(craftToken("[1,2]"), env, NOW), false);
});

test("verifySession returns false for garbage and never throws", async () => {
  const env = await makeEnv();
  const good = await signSession(env, 1, NOW);
  const garbage = [
    "", "abc", ".", "a.", ".b", "a.b", "a.b.c", `${good}.x`, `${good} `, ` ${good}`,
    "!!!.???", "a b.c", "x".repeat(5000) + "." + good.split(".")[1],
    undefined, null, 123, {}, [], good.replace(".", "_"),
  ];
  for (const g of garbage) {
    assert.equal(await verifySession(g, env, NOW), false, `token ${JSON.stringify(g)?.slice(0, 40)}`);
  }
  // Broken env: no secret, short secret, no env at all.
  assert.equal(await verifySession(good, {}, NOW), false);
  assert.equal(await verifySession(good, { AUTH_SECRET: "" }, NOW), false);
  assert.equal(await verifySession(good, undefined, NOW), false);
  assert.equal(await verifySession(good, { AUTH_SECRET: "short" }, NOW), false);
});

test("the imported HMAC key is reused per secret and replaced when the secret changes", async (t) => {
  const importKey = t.mock.method(crypto.subtle, "importKey");
  const envA = { AUTH_SECRET: "a".repeat(64) + "-cache-test" };
  const envB = { AUTH_SECRET: "b".repeat(64) + "-cache-test" };
  const tokenA = await signSession(envA, 1, NOW);
  for (let i = 0; i < 5; i++) assert.equal(await verifySession(tokenA, envA, NOW), true);
  assert.equal(importKey.mock.callCount(), 1); // one import for one sign + five verifies
  // a rotated secret takes over at once: old tokens fail, new ones verify
  assert.equal(await verifySession(tokenA, envB, NOW), false);
  const tokenB = await signSession(envB, 1, NOW);
  assert.equal(await verifySession(tokenB, envB, NOW), true);
  assert.equal(await verifySession(tokenB, envA, NOW), false);
  assert.equal(await verifySession(tokenA, envA, NOW), true);
  assert.equal(importKey.mock.callCount(), 3); // imports only when the secret changes: A, B, A
});

test("signSession refuses a missing or weak AUTH_SECRET", async () => {
  await assert.rejects(signSession({}, 1, NOW));
  await assert.rejects(signSession({ AUTH_SECRET: "" }, 1, NOW));
  await assert.rejects(signSession({ AUTH_SECRET: "too-short-secret" }, 1, NOW));
  await assert.rejects(signSession(undefined, 1, NOW));
});

// ---------------------------------------------------------------- cookies

test("cookieHeader builds the __Host- session cookie with all flags and no Domain", () => {
  assert.equal(SESSION_COOKIE, "__Host-trader_s");
  assert.equal(
    cookieHeader("abc.def-_", 15552000),
    "__Host-trader_s=abc.def-_; Max-Age=15552000; Path=/; HttpOnly; Secure; SameSite=Lax",
  );
  assert.equal(cookieHeader("", 0), "__Host-trader_s=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax");
  // __Host- prefix rules: Secure, Path=/ and never a Domain attribute
  const parts = cookieHeader("x", 1).split("; ");
  assert.ok(parts.includes("Secure") && parts.includes("Path=/"));
  assert.ok(!parts.some((p) => p.toLowerCase().startsWith("domain=")));
});

test("cookieHeader refuses values that could inject cookie attributes", () => {
  assert.throws(() => cookieHeader("a; Domain=evil.example", 10));
  assert.throws(() => cookieHeader("a\r\nSet-Cookie: x=1", 10));
});

test("readCookie finds the named cookie", () => {
  const req = (cookie) => new Request("https://t.example/", cookie === undefined ? {} : { headers: { Cookie: cookie } });
  assert.equal(readCookie(req(undefined)), null);
  assert.equal(readCookie(req("")), null);
  assert.equal(readCookie(req("a=1; __Host-trader_s=tok.en; b=2")), "tok.en");
  assert.equal(readCookie(req("__Host-trader_s=v1;b=2")), "v1");
  assert.equal(readCookie(req("x__Host-trader_s=evil; __Host-trader_s=good")), "good");
  assert.equal(readCookie(req("__Host-trader_sx=evil")), null);
  assert.equal(readCookie(req("trader_s=old-name")), null);
  assert.equal(readCookie(req("other=1")), null);
  assert.equal(readCookie(req("__Host-trader_s=")), "");
  assert.equal(readCookie(req("a=1; b=2"), "b"), "2");
  assert.equal(readCookie(req("__Host-trader_s=a=b")), "a=b");
});

test("readCookies returns every value of the cookie, in order", () => {
  const req = (cookie) => new Request("https://t.example/", cookie === undefined ? {} : { headers: { Cookie: cookie } });
  assert.deepEqual(readCookies(req(undefined)), []);
  assert.deepEqual(readCookies(req("other=1")), []);
  assert.deepEqual(readCookies(req("__Host-trader_s=a; x=1; __Host-trader_s=b")), ["a", "b"]);
  assert.deepEqual(readCookies(req("trader_s=a; __Host-trader_s=b")), ["b"]);
  assert.deepEqual(readCookies(req("a=1; a=2"), "a"), ["1", "2"]);
});

// ---------------------------------------------------------------- public paths

test("public path lists are exact", () => {
  assert.deepEqual([...PUBLIC_PATHS].sort(), ["/api/login", "/login", "/login.html", "/manifest.webmanifest"]);
  assert.deepEqual([...PUBLIC_PREFIXES], ["/icons/"]);
  assert.ok(Object.isFrozen(PUBLIC_PATHS) && Object.isFrozen(PUBLIC_PREFIXES));
});

test("isPublic table", () => {
  const table = {
    "/login": true,
    "/login.html": true,
    // no public 404 page: without web/404.html Pages answers it with the app shell
    "/404.html": false,
    "/api/login": true,
    "/manifest.webmanifest": true,
    "/icons/icon-192.png": true,
    "/icons/icon.svg": true,
    "/icons/maskable-512.png": true,
    "/icons/apple-touch-icon.png": true,
    "/icons/favicon.svg": true,
    "/icons/x.ico": true,
    "/icons/x.webp": true,
    // removed from the public list: the login page is self-contained
    "/login.css": false,
    "/login.js": false,
    "/login.anything": false,
    "/favicon.ico": false,
    "/vendor/x.js": false,
    "/vendor/lightweight-charts.standalone.production.js": false,
    "/404": false,
    // icons: images only, directly inside /icons/
    "/icons/__x__": false,
    "/icons/x.json": false,
    "/icons/x.html": false,
    "/icons/x.js": false,
    "/icons/sub/x.png": false,
    "/icons/.png": false,
    "/icons/a..png": false,
    "/": false,
    "/index.html": false,
    "/app.js": false,
    "/styles.css": false,
    "/sw.js": false,
    "/api/state": false,
    "/api/live": false,
    "/api/dayplan": false,
    "/api/logout": false,
    "/api/login/x": false,
    "/api/login/": false,
    "/api/inst/3": false,
    "/data/latest.json": false,
    "/data/inst/NVDA.json": false,
    "/icons": false,
    "/vendor": false,
    "/loginx": false,
    "/login/": false,
    "/LOGIN.HTML": false,
    "/ICONS/icon-192.png": false,
    // traversal / encoding tricks must never be treated as public
    "/icons/../data/latest.json": false,
    "/icons/..%2fdata/latest.json": false,
    "/icons/..%2Fdata/latest.json": false,
    "/icons/%2e%2e/data/latest.json": false,
    "/vendor/..\\data\\latest.json": false,
    "/login.html%00": false,
    "/icons//x.png": false,
    "//login.html": false,
    "/login..css": false,
    "": false,
    "login.html": false,
  };
  for (const [path, want] of Object.entries(table)) assert.equal(isPublic(path), want, path);
  assert.equal(isPublic(undefined), false);
  assert.equal(isPublic(null), false);
});

// ---------------------------------------------------------------- defaults

test("DEFAULT_STATE is the schema-doc default and cannot be mutated", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(DEFAULT_STATE)), {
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
  assert.ok(Object.isFrozen(DEFAULT_STATE));
  assert.ok(Object.isFrozen(DEFAULT_STATE.settings.alerts.types));
  assert.ok(Object.isFrozen(DEFAULT_STATE.positions));
  assert.equal(validateState(JSON.parse(JSON.stringify(DEFAULT_STATE))), null);
});

test("DEFAULT_LIVE is the exact empty live bundle string", () => {
  assert.equal(
    DEFAULT_LIVE,
    '{"schema":1,"radar":[],"market":[],"news":[],"calendar":[],"earnings":[],"mood":{},"meta":{}}',
  );
  assert.equal(JSON.parse(DEFAULT_LIVE).schema, 1);
});

// ---------------------------------------------------------------- validateState

const POSITION = Object.freeze({ id: "p1", symbol: "ASML.AS", entry: 1180.0, qty: 0.5, date: "2026-12-01", stop: null });
const validDoc = (over = {}) => ({
  v: 1,
  settings: { account: 2500, currency: "EUR", risk_pct: 0.5, alerts: {} },
  positions: [{ ...POSITION }],
  stars: ["NVDA", "GC=F"],
  ...over,
});
const withPosition = (over) => validDoc({ positions: [{ ...POSITION, ...over }] });

test("validateState accepts valid documents", () => {
  assert.equal(validateState(validDoc()), null);
  assert.equal(validateState(validDoc({ updated_at: "2026-12-07T10:00:00.000Z" })), null);
  assert.equal(validateState(validDoc({ updated_at: null })), null);
  assert.equal(validateState({ v: 1, settings: {}, positions: [], stars: [] }), null);
  assert.equal(validateState(withPosition({ stop: 1100.5, qty: 0, entry: 0.0001 })), null);
  assert.equal(validateState(withPosition({ date: "" })), null);
  assert.equal(validateState(withPosition({ note: "extra position fields are kept" })), null);
  // optional t1 (the plan's first target): finite number or null
  assert.equal(validateState(withPosition({ t1: 1310.25 })), null);
  assert.equal(validateState(withPosition({ t1: null })), null);
  assert.equal(validateState(withPosition({ t1: 0 })), null);
  assert.equal(validateState(validDoc({ stars: Array.from({ length: MAX_STARS }, (_, i) => `S${i}`) })), null);
  assert.equal(MAX_STARS, 500);
});

test("validateState requires v === 1, settings, positions and stars", () => {
  for (const bad of [null, undefined, [], [1], "x", 1, true]) {
    const msg = validateState(bad);
    assert.equal(typeof msg, "string", JSON.stringify(bad));
    assert.ok(msg.length > 0);
  }
  assert.equal(typeof validateState({}), "string");
  for (const key of ["v", "settings", "positions", "stars"]) {
    const doc = validDoc();
    delete doc[key];
    assert.equal(validateState(doc), `lipsește cheia: ${key}`, `missing ${key}`);
  }
  for (const v of [2, 0, "1", null, 1.5]) assert.match(validateState(validDoc({ v })), /\bv\b/, `v=${v}`);
  for (const settings of [[], null, "x", 1]) assert.match(validateState(validDoc({ settings })), /settings/);
  for (const positions of [{}, null, "[]"]) assert.match(validateState(validDoc({ positions })), /positions/);
  for (const stars of ["NVDA", null, {}]) assert.match(validateState(validDoc({ stars })), /stars/);
  for (const updated_at of [1, {}, true]) assert.match(validateState(validDoc({ updated_at })), /updated_at/);
});

test("validateState rejects unknown top-level keys", () => {
  assert.match(validateState(validDoc({ evil: 1 })), /evil/);
  assert.match(validateState(Object.assign(JSON.parse('{"__proto__": {"x": 1}}'), validDoc())), /__proto__/);
  assert.match(validateState(validDoc({ constructor: 1 })), /constructor/);
});

test("validateState checks every position", () => {
  const cases = [
    [{ id: "" }, /id/],
    [{ id: 7 }, /id/],
    [{ id: undefined }, /id/],
    [{ symbol: "" }, /symbol/],
    [{ symbol: null }, /symbol/],
    [{ entry: "1180" }, /entry/],
    [{ entry: null }, /entry/],
    [{ entry: Infinity }, /entry/],
    [{ entry: NaN }, /entry/],
    [{ qty: "0.5" }, /qty/],
    [{ qty: undefined }, /qty/],
    [{ stop: "1100" }, /stop/],
    [{ stop: undefined }, /stop/],
    [{ stop: -Infinity }, /stop/],
    [{ date: null }, /date/],
    [{ date: 20261201 }, /date/],
    [{ t1: "1310" }, /t1/],
    [{ t1: Infinity }, /t1/],
    [{ t1: NaN }, /t1/],
    [{ t1: undefined }, /t1/],
    [{ t1: {} }, /t1/],
  ];
  for (const [over, re] of cases) assert.match(validateState(withPosition(over)), re, JSON.stringify(over));
  assert.match(validateState(validDoc({ positions: [{ ...POSITION }, "p2"] })), /positions\[1\]/);
  assert.match(validateState(validDoc({ positions: [null] })), /positions\[0\]/);
  assert.match(validateState(validDoc({ positions: [[]] })), /positions\[0\]/);
});

test("validateState allows at most 500 stars, all strings", () => {
  assert.match(validateState(validDoc({ stars: Array.from({ length: MAX_STARS + 1 }, (_, i) => `S${i}`) })), /stars/);
  assert.match(validateState(validDoc({ stars: ["NVDA", 1] })), /stars/);
  assert.match(validateState(validDoc({ stars: ["NVDA", null] })), /stars/);
});

test("validateState does not echo huge keys back", () => {
  const msg = validateState({ ["k".repeat(5000)]: 1 });
  assert.equal(typeof msg, "string");
  assert.ok(msg.length < 200);
});

// ---------------------------------------------------------------- optional owner settings and the position vehicle
// One fixture drives the three validators: this one (cloud), web/lib/statecheck.js and engine/trader/serve.py.

const OWNER_CASES = JSON.parse(readFileSync(new URL("../engine/tests/fixtures/owner_state_cases.json", import.meta.url)));
const settingsDoc = (settings) => ({ v: 1, settings, positions: [], stars: [] });

test("validateState accepts every valid optional-settings case of the shared fixture", () => {
  for (const settings of OWNER_CASES.settings_valid) {
    assert.equal(validateState(settingsDoc(settings)), null, JSON.stringify(settings));
  }
});

test("validateState rejects every invalid optional-settings case and names the key", () => {
  for (const { settings, key } of OWNER_CASES.settings_invalid) {
    const msg = validateState(settingsDoc(settings));
    assert.equal(typeof msg, "string", JSON.stringify(settings));
    assert.ok(msg.includes(`settings.${key}`), `${JSON.stringify(settings)} -> ${msg}`);
  }
});

test("validateState checks the optional position vehicle", () => {
  for (const vehicle of OWNER_CASES.vehicle_valid) assert.equal(validateState(withPosition({ vehicle })), null, vehicle);
  for (const vehicle of OWNER_CASES.vehicle_invalid) {
    assert.match(validateState(withPosition({ vehicle })) ?? "", /vehicle/, JSON.stringify(vehicle));
  }
});

test("the optional-settings and vehicle messages are the spec's", () => {
  const msg = (settings) => validateState(settingsDoc(settings));
  assert.equal(msg({ cfd_ok: 1 }), "settings.cfd_ok trebuie să fie true sau false");
  assert.equal(msg({ max_lev: 3 }), "settings.max_lev trebuie să fie 1, 1,5 sau 2");
  assert.equal(
    msg({ acc_ccys: [] }),
    "settings.acc_ccys trebuie să fie o listă de 1–8 monede diferite dintre EUR, USD, RON, GBP, CHF, PLN, SEK, NOK",
  );
  assert.equal(msg({ first_trade: "2026-02-29" }), "settings.first_trade trebuie să fie o dată AAAA-LL-ZZ");
  assert.equal(msg({ cfd_ok_at: "2026-1-05" }), "settings.cfd_ok_at trebuie să fie o dată AAAA-LL-ZZ");
  assert.equal(validateState(withPosition({ vehicle: "CFD" })), "positions[0]: vehicle trebuie să fie real sau cfd");
});

test("the dates are real calendar days, years 0001–9999 as in Python's date.fromisoformat", () => {
  for (const day of ["2024-02-29", "2026-12-31", "0001-01-01", "0099-12-31", "9999-12-31"]) {
    assert.equal(validateState(settingsDoc({ first_trade: day })), null, day);
  }
  const notDays = [
    "2026-02-29", "2026-04-31", "2026-00-10", "2026-12-00", "0000-01-01", "2026-12-08T00:00:00Z", " 2026-12-08", "2026-12-08\n",
    "+02026-12-08", "20261208", "2026-W50-2", "２０２６-１２-０８", "٢٠٢٦-١٢-٠٨",
  ];
  for (const day of notDays) {
    assert.match(validateState(settingsDoc({ cfd_ok_at: day })) ?? "", /settings\.cfd_ok_at/, JSON.stringify(day));
  }
});

// ---------------------------------------------------------------- responses

test("json() builds a no-store JSON response", async () => {
  const res = json({ a: 1, t: "ă" });
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.deepEqual(await res.json(), { a: 1, t: "ă" });
});

test("json() takes a status and extra headers that override the defaults", async () => {
  const res = json({ error: "x" }, 418, { "X-Extra": "1", "Cache-Control": "private", "Set-Cookie": "a=b" });
  assert.equal(res.status, 418);
  assert.equal(res.headers.get("x-extra"), "1");
  assert.equal(res.headers.get("cache-control"), "private");
  assert.equal(res.headers.get("set-cookie"), "a=b");
  const res2 = json([1], 201, new Headers({ "X-From-Headers": "yes" }));
  assert.equal(res2.status, 201);
  assert.equal(res2.headers.get("x-from-headers"), "yes");
});

test("rawJson() passes the text through unchanged", async () => {
  const text = '{"schema":1,  "t":"prețul ațintă"}\n';
  const res = rawJson(text);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.equal(await res.text(), text);
});

// ---------------------------------------------------------------- readBodyText

test("readBodyText reads bodies up to the byte limit", async () => {
  const post = (body, headers = {}) => new Request("https://t.example/", { method: "POST", body, headers });
  assert.equal(await readBodyText(post("hello"), 5), "hello");
  assert.equal(await readBodyText(post("hello!"), 5), null);
  assert.equal(await readBodyText(new Request("https://t.example/"), 5), "");
  // limit is in bytes, not characters: "ă" is 2 bytes in UTF-8
  assert.equal(await readBodyText(post("ăăă"), 6), "ăăă");
  assert.equal(await readBodyText(post("ăăă"), 5), null);
  // a declared Content-Length over the limit is refused without reading the body
  assert.equal(await readBodyText(post("hi", { "Content-Length": "999999" }), 100), null);
});

test("readBodyText caps a streamed body without Content-Length", async () => {
  let pulls = 0;
  const stream = new ReadableStream({
    pull(controller) {
      pulls += 1;
      if (pulls > 1000) controller.close();
      else controller.enqueue(new Uint8Array(1024).fill(97));
    },
  });
  const req = new Request("https://t.example/", { method: "POST", body: stream, duplex: "half" });
  assert.equal(req.headers.get("content-length"), null);
  assert.equal(await readBodyText(req, 4096), null);
  assert.ok(pulls < 50, `stopped reading early (pulls=${pulls})`);
});
