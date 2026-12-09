// Tests for functions-lib/quote.js and the routes functions/api/quote.js, functions/api/quotes.js (M3 T10a):
// validation, the Yahoo chart API call (URL, headers, 10 s timeout), the 60 s Cache API cache under a secret-derived
// key, 503 for every upstream failure without its text, and the auth middleware in front of both routes.
// Yahoo is never called: globalThis.fetch is a fake in every test.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHmac } from "node:crypto";
import {
  QUOTE_INTERVALS, SUMMARY_RANGE, MAX_BARS, MAX_SYMBOLS, QUOTE_TTL_SEC, UPSTREAM_TIMEOUT_MS, YAHOO_CHART,
  QUOTE_CACHE_ORIGIN, QUOTE_TAG_LABEL, QUOTE_MSG, SYMBOL_RE, delayMinutes, normalizeChart, chartUrl,
} from "./quote.js";
import { sha256hex, signSession } from "./auth.js";
import { fakeCaches, fakeKV } from "./fakes.mjs";
import { onRequest as middleware } from "../functions/_middleware.js";
import { onRequestGet as quoteGet } from "../functions/api/quote.js";
import { onRequestGet as quotesGet } from "../functions/api/quotes.js";

const BASE = "https://trader-test.pages.dev";
const SECRET = "q".repeat(64);
const FIXTURE = JSON.parse(readFileSync(new URL("../engine/tests/fixtures/yahoo_chart_cases.json", import.meta.url), "utf8"));
const CASES = FIXTURE.charts;
const byName = (part) => CASES.find((c) => c.name.includes(part));
const NVDA_1M = byName("1m, Nasdaq");
const SAP_1M = byName("1m, Xetra");
const EURUSD = byName("currencies are real time");
const GOLD = byName("COMEX gold");
const NOT_FOUND = byName("unknown symbol");
const TAG = createHmac("sha256", SECRET).update(QUOTE_TAG_LABEL).digest("hex").slice(0, 16);

const env = (over = {}) => ({ TRADER_KV: fakeKV(), AUTH_SECRET: SECRET, ...over });
const req = (path, init = {}) => new Request(BASE + path, init);
const getQuote = (path, e = env()) => quoteGet({ request: req(path), env: e });
const getQuotes = (path, e = env()) => quotesGet({ request: req(path), env: e });

// globalThis.fetch and globalThis.caches are replaced for one test and restored afterwards.
function useGlobal(t, name, value) {
  const had = Object.hasOwn(globalThis, name);
  const previous = globalThis[name];
  if (value === undefined) delete globalThis[name];
  else globalThis[name] = value;
  t.after(() => {
    if (had) globalThis[name] = previous;
    else delete globalThis[name];
  });
}

/**
 * A fake Yahoo: `answer(url, init)` returns what the upstream sends (a payload object -> 200 JSON, a Response,
 * an Error to throw, or "hang"). Records every call.
 */
function yahoo(t, answer) {
  const calls = [];
  useGlobal(t, "fetch", async (input, init = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url);
    calls.push({ url, init });
    const out = await answer(url, init);
    if (out instanceof Error) throw out;
    if (out === "hang") {
      return new Promise((_, reject) => init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
    }
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out), { status: 200, headers: { "content-type": "application/json" } });
  });
  return calls;
}

/** Payload for a symbol: the fixture with that symbol by default. */
const payloadFor = (url) => {
  const sym = decodeURIComponent(url.pathname.split("/").pop());
  const c = { NVDA: NVDA_1M, "SAP.DE": SAP_1M, "EURUSD=X": EURUSD, "GC=F": GOLD }[sym];
  return c ? c.payload : NOT_FOUND.payload;
};

async function assertDown(res) {
  assert.equal(res.status, 503);
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.deepEqual(await res.json(), { error: QUOTE_MSG.down });
}

// ================================================================ constants and pure helpers

test("limits: five intervals with their ranges, 400 bars, 20 symbols, 60 s cache, 10 s timeout", () => {
  assert.deepEqual(QUOTE_INTERVALS, { "1m": "1d", "5m": "5d", "15m": "1mo", "1d": "1y", "1wk": "5y" });
  assert.equal(SUMMARY_RANGE, "1d");
  assert.equal(MAX_BARS, 400);
  assert.equal(MAX_SYMBOLS, 20);
  assert.equal(QUOTE_TTL_SEC, 60);
  assert.equal(UPSTREAM_TIMEOUT_MS, 10_000);
  assert.equal(YAHOO_CHART, "https://query1.finance.yahoo.com/v8/finance/chart/");
  assert.equal(QUOTE_CACHE_ORIGIN, "https://quote-cache.trader.invalid");
  assert.match(QUOTE_MSG.down, /^Prețul live nu e disponibil acum\./);
  // s and t with a cedilla (U+015E, U+015F, U+0162, U+0163) are wrong: comma-below ș and ț only
  for (const text of Object.values(QUOTE_MSG)) assert.doesNotMatch(text, /[ŞşŢţ]/, "comma-below ș and ț only");
});

test("symbols: the universe's spellings pass, anything else is refused", () => {
  const ok = ["NVDA", "BRK-B", "SAP.DE", "VOLV-B.ST", "4GLD.DE", "^GSPC", "^STOXX50E", "DX-Y.NYB", "GC=F", "EURUSD=X",
    "BTC-USD", "RENDER-USD", "TLV.RO", "A"];
  for (const s of ok) assert.ok(SYMBOL_RE.test(s), s);
  const bad = ["", "nvda", "Nvda", "^", "^^GSPC", "-ABC", ".DE", "=X", "NV DA", "NVDA/../x", "NVDA%2F", "A".repeat(21),
    "__proto__", "NVDA\n", "ÎNV", "NVDA,AAPL", "NVDA?x", "NVDA#", "😀"];
  for (const s of bad) assert.ok(!SYMBOL_RE.test(s), JSON.stringify(s));
});

test("chartUrl: Yahoo's chart API on the fixed host, the symbol encoded, the interval's range", () => {
  assert.equal(chartUrl("NVDA", "1m", "1d"), "https://query1.finance.yahoo.com/v8/finance/chart/NVDA?interval=1m&range=1d");
  assert.equal(chartUrl("^GSPC", "15m", "1mo"), "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?interval=15m&range=1mo");
  assert.equal(chartUrl("GC=F", "1d", "1d"), "https://query1.finance.yahoo.com/v8/finance/chart/GC%3DF?interval=1d&range=1d");
});

for (const c of CASES.filter((x) => !x.error)) {
  test(`normalize (shared fixture): ${c.name}`, () => {
    assert.deepEqual(normalizeChart(c.payload, c.interval, c.range), c.expect);
  });
}

test("normalize (shared fixture): Yahoo's error object is a failure, never data", () => {
  assert.throws(() => normalizeChart(NOT_FOUND.payload, "1m", "1d"), (e) => e.status === 503 && e.message === QUOTE_MSG.down);
});

for (const d of FIXTURE.delays) {
  test(`delay (shared fixture): ${JSON.stringify(d.meta)} -> ${d.delayed_min} min`, () => {
    assert.equal(delayMinutes(d.meta), d.delayed_min);
  });
}

test("normalize: malformed answers are failures", () => {
  const down = (e) => e.status === 503;
  for (const bad of [null, 7, "x", [], {}, { chart: null }, { chart: { result: [] } }, { chart: { result: [null] } },
    { chart: { result: [{ meta: {} }], error: { code: "x" } } }, { chart: { result: "x" } }]) {
    assert.throws(() => normalizeChart(bad, "1m", "1d"), down, JSON.stringify(bad));
  }
  // no bars and no price: nothing to show
  assert.throws(() => normalizeChart({ chart: { result: [{ meta: {}, timestamp: [], indicators: { quote: [{}] } }] } }, "1m", "1d"), down);
});

test("normalize: odd values are skipped, ranges sanitized, input untouched", () => {
  const payload = {
    chart: {
      result: [{
        meta: { exchangeName: "NMS", regularMarketPrice: 12 },
        timestamp: [600, "660", 720, 780, 840, 900, 600, null],
        indicators: {
          quote: [{
            open: [10, 10, null, 11, 12, "x", 1, 1],
            high: [9, 10, 11, null, 13, 14, 1, 1],          // a high under the open/close is stretched
            low: [11, 10, 10, 10, null, 13, 1, 1],         // a low over the open/close is stretched
            close: [10.5, 10, 10.5, 11.5, 12.5, 13.5, 1, 1],
            volume: [-5, 10, null, 7.4, "9", 2, 1, 1],
          }],
        },
      }],
    },
  };
  const copy = structuredClone(payload);
  const n = normalizeChart(payload, "1m", "1d");
  assert.deepEqual(payload, copy, "input not mutated");
  // "660" is not a number; the 600 after 900 goes back in time; null time dropped
  assert.deepEqual(n.t, [600, 720, 780, 840, 900]);
  assert.deepEqual(n.o, [10, 10.5, 11, 12, 13.5]);       // a missing open is the close
  assert.deepEqual(n.h, [10.5, 11, 11.5, 13, 14]);
  assert.deepEqual(n.l, [10, 10, 10, 12, 13]);
  assert.deepEqual(n.c, [10.5, 10.5, 11.5, 12.5, 13.5]);
  assert.deepEqual(n.v, [0, 0, 7, 0, 2]);                // negative and non-numeric volumes count as 0
  assert.equal(n.last, 12);
  assert.equal(n.last_t, 900);                           // no regularMarketTime: the last accepted entry
  assert.equal(n.ch_pct, null);                          // no previous close and no change from Yahoo
});

test("normalize: JSON true/false are no price, time or volume (serve.py has the same test)", () => {
  const n = normalizeChart({
    chart: { result: [{
      meta: { exchangeName: "NMS", regularMarketPrice: true, regularMarketTime: true, gmtoffset: true },
      timestamp: [600, true, 720],
      indicators: { quote: [{ open: [true, 1, 2], high: [1, 1, 2], low: [1, 1, 2], close: [1, true, 2], volume: [true, 1, 3] }] },
    }] },
  }, "1m", "1d");
  assert.deepEqual(n.t, [600, 720]);
  assert.deepEqual(n.o, [1, 2]);
  assert.deepEqual(n.v, [0, 3]);
  assert.deepEqual([n.last, n.last_t], [2, 720]);
});

test("normalize: at most 400 bars, the most recent ones", () => {
  const ts = Array.from({ length: 1000 }, (_, i) => 1_796_688_000 + i * 60);
  const col = ts.map((_, i) => 100 + i / 100);
  const n = normalizeChart({
    chart: { result: [{ meta: { exchangeName: "CCC" }, timestamp: ts, indicators: { quote: [{ open: col, high: col, low: col, close: col, volume: col }] } }] },
  }, "1m", "1d");
  assert.equal(n.t.length, 400);
  assert.equal(n.t[0], ts[600]);
  assert.equal(n.t[399], ts[999]);
  assert.equal(n.c.length, 400);
  assert.equal(n.last, 109.99);                          // no regularMarketPrice: the last close
});

test("normalize: 5m buckets, and a change from Yahoo's percent when there is no previous close", () => {
  const n = normalizeChart({
    chart: { result: [{
      meta: { exchangeName: "GER", regularMarketPrice: 10.4, regularMarketChangePercent: -1.234, regularMarketTime: 1_000_123 },
      timestamp: [999_900, 1_000_123],
      indicators: { quote: [{ open: [10, 10.4], high: [10.2, 10.4], low: [9.9, 10.4], close: [10.1, 10.4], volume: [5, 0] }] },
    }] },
  }, "5m", "5d");
  // 1_000_123 is 223 s into the 5-minute bar that starts at 999_900: one bar
  assert.deepEqual([n.t, n.o, n.h, n.l, n.c, n.v], [[999_900], [10], [10.4], [9.9], [10.4], [5]]);
  assert.equal(n.last_t, 1_000_123);
  assert.equal(n.ch_pct, -1.23);                         // 5 days of bars: chartPreviousClose is not yesterday's close
  assert.equal(n.delayed_min, 15);
});

// ================================================================ GET /api/quote

test("quote: missing or invalid symbol or interval -> 400 in Romanian, Yahoo never called", async (t) => {
  const calls = yahoo(t, () => NVDA_1M.payload);
  useGlobal(t, "caches", fakeCaches());
  const cases = [
    ["/api/quote", QUOTE_MSG.symbol], ["/api/quote?s=&i=1m", QUOTE_MSG.symbol], ["/api/quote?s=nvda&i=1m", QUOTE_MSG.symbol],
    ["/api/quote?s=NVDA%2F..%2Fx&i=1m", QUOTE_MSG.symbol], ["/api/quote?s=NVDA", QUOTE_MSG.interval],
    ["/api/quote?s=NVDA&i=2m", QUOTE_MSG.interval], ["/api/quote?s=NVDA&i=1M", QUOTE_MSG.interval],
    ["/api/quote?s=NVDA&i=", QUOTE_MSG.interval], ["/api/quote?s=NVDA&i=__proto__", QUOTE_MSG.interval],
  ];
  for (const [path, msg] of cases) {
    const res = await getQuote(path);
    assert.equal(res.status, 400, path);
    assert.equal(res.headers.get("cache-control"), "no-store");
    assert.deepEqual(await res.json(), { error: msg }, path);
  }
  assert.equal(calls.length, 0);
});

test("quote: one Yahoo chart call with a browser User-Agent; the answer is the normalized bars", async (t) => {
  const calls = yahoo(t, payloadFor);
  useGlobal(t, "caches", fakeCaches());
  const res = await getQuote("/api/quote?s=NVDA&i=1m");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "no-store");
  assert.deepEqual(await res.json(), NVDA_1M.expect);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url.href, "https://query1.finance.yahoo.com/v8/finance/chart/NVDA?interval=1m&range=1d");
  const headers = new Headers(calls[0].init.headers);
  assert.match(headers.get("user-agent"), /^Mozilla\/5\.0 .*Chrome\//);   // a bare client gets 429 from Yahoo
  assert.ok(calls[0].init.signal, "the call can be aborted");
});

test("quote: every interval asks Yahoo for its own range", async (t) => {
  const calls = yahoo(t, () => NVDA_1M.payload);
  useGlobal(t, "caches", fakeCaches());
  for (const [interval, range] of Object.entries(QUOTE_INTERVALS)) {
    assert.equal((await getQuote(`/api/quote?s=NVDA&i=${interval}`)).status, 200, interval);
    assert.equal(calls.at(-1).url.searchParams.get("interval"), interval);
    assert.equal(calls.at(-1).url.searchParams.get("range"), range);
  }
});

test("quote: cached for 60 s under a key only this project can compute, per symbol and interval", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const calls = yahoo(t, payloadFor);
  const clock = t.mock.timers;
  clock.enable({ apis: ["Date"], now: 1_796_742_200_000 });
  const first = await (await getQuote("/api/quote?s=NVDA&i=1m")).json();
  clock.tick(59_000);
  const second = await (await getQuote("/api/quote?s=NVDA&i=1m")).json();
  assert.deepEqual(second, first);
  assert.equal(calls.length, 1, "served from the cache within 60 s");
  const keys = [...caches.store.keys()];
  assert.deepEqual(keys, [`${QUOTE_CACHE_ORIGIN}/${TAG}/chart/1m/NVDA`]);
  assert.match(caches.store.get(keys[0]).headers["cache-control"], /max-age=60/);

  await getQuote("/api/quote?s=NVDA&i=5m");
  await getQuote("/api/quote?s=SAP.DE&i=1m");
  assert.equal(calls.length, 3, "another interval or symbol is another entry");

  clock.tick(1_500);                                     // 60,5 s after the first answer
  await getQuote("/api/quote?s=NVDA&i=1m");
  assert.equal(calls.length, 4, "an entry older than 60 s is not used");
});

test("quote: the cache key changes with AUTH_SECRET; without it no shared cache is touched", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const calls = yahoo(t, payloadFor);
  await getQuote("/api/quote?s=NVDA&i=1m", env({ AUTH_SECRET: "z".repeat(64) }));
  const other = createHmac("sha256", "z".repeat(64)).update(QUOTE_TAG_LABEL).digest("hex").slice(0, 16);
  assert.deepEqual([...caches.store.keys()], [`${QUOTE_CACHE_ORIGIN}/${other}/chart/1m/NVDA`]);
  caches.calls.length = 0;
  const res = await getQuote("/api/quote?s=NVDA&i=1m", env({ AUTH_SECRET: undefined }));
  assert.equal(res.status, 200);
  assert.deepEqual(caches.calls, []);
  assert.equal(calls.length, 2);
});

test("quote: a broken or missing Cache API never breaks the answer", async (t) => {
  yahoo(t, payloadFor);
  useGlobal(t, "caches", fakeCaches("throw"));
  assert.equal((await getQuote("/api/quote?s=NVDA&i=1m")).status, 200);
  useGlobal(t, "caches", undefined);
  assert.equal((await getQuote("/api/quote?s=NVDA&i=1m")).status, 200);
});

test("quote: a stored entry that is not fresh JSON of ours is ignored", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const calls = yahoo(t, payloadFor);
  const key = `${QUOTE_CACHE_ORIGIN}/${TAG}/chart/1m/NVDA`;
  caches.store.set(key, { body: '{"planted":1}', headers: { "x-quote-at": String(Date.now() + 3_600_000) } });  // from the future
  assert.deepEqual(await (await getQuote("/api/quote?s=NVDA&i=1m")).json(), NVDA_1M.expect);
  caches.store.set(key, { body: '{"planted":1}', headers: {} });                                             // no stamp
  assert.deepEqual(await (await getQuote("/api/quote?s=NVDA&i=1m")).json(), NVDA_1M.expect);
  assert.equal(calls.length, 2);
});

test("quote: Yahoo failures -> 503 in Romanian, never the upstream text, never cached", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const secretish = "upstream says: rate limited <html>SECRET-UPSTREAM-TEXT</html>";
  const answers = [
    new TypeError("network down " + secretish),
    new Response(secretish, { status: 429 }),
    new Response(secretish, { status: 500 }),
    new Response(JSON.stringify(NOT_FOUND.payload), { status: 404 }),
    new Response(secretish, { status: 200 }),                                  // not JSON (a consent page)
    new Response("{}", { status: 200 }),
    NOT_FOUND.payload,
    new Response(JSON.stringify(NVDA_1M.payload), { status: 302, headers: { Location: "https://evil.example/" } }),
  ];
  for (const answer of answers) {
    yahoo(t, () => answer);
    const res = await getQuote("/api/quote?s=NVDA&i=1m");
    const text = await res.clone().text();
    assert.doesNotMatch(text, /SECRET-UPSTREAM|rate limited|network down|Not Found|delisted/);
    await assertDown(res);
  }
  assert.equal(caches.store.size, 0, "failures are not cached");
});

test("quote: Yahoo gets 10 s, headers and body included, then 503", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let called;
  const reached = new Promise((r) => { called = r; });
  yahoo(t, () => { called(); return "hang"; });
  const pending = getQuote("/api/quote?s=NVDA&i=1m");
  await reached;
  t.mock.timers.tick(UPSTREAM_TIMEOUT_MS - 1);
  let settled = false;
  pending.then(() => { settled = true; });
  await new Promise((r) => setImmediate(r));
  assert.equal(settled, false, "still waiting at 9,999 s");
  t.mock.timers.tick(1);
  await assertDown(await pending);

  // headers on time, but a body that never ends
  let bodyReached;
  const bodyStarted = new Promise((r) => { bodyReached = r; });
  yahoo(t, (_url, init) => new Response(new ReadableStream({
    start(ctl) {
      ctl.enqueue(new TextEncoder().encode('{"chart":'));
      bodyReached();
      init.signal.addEventListener("abort", () => ctl.error(new DOMException("aborted", "AbortError")));
    },
  }), { status: 200 }));
  const slow = getQuote("/api/quote?s=NVDA&i=1m");
  await bodyStarted;
  t.mock.timers.tick(UPSTREAM_TIMEOUT_MS);
  await assertDown(await slow);
});

test("quote: an oversized answer is cut off at 4 MiB, never read whole (a Worker has 128 MB)", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  const MiB = new Uint8Array(1024 * 1024).fill(0x20);
  let pulled = 0;
  const endless = (limit) => new ReadableStream({
    pull(ctl) {
      if (pulled >= limit) {
        ctl.close();
        return;
      }
      pulled += 1;
      ctl.enqueue(MiB);
    },
  });
  yahoo(t, () => new Response(endless(64), { status: 200 }));
  await assertDown(await getQuote("/api/quote?s=NVDA&i=1m"));
  assert.ok(pulled <= 6, `${pulled} MiB pulled from a 64 MiB answer`);
  // a declared length over the limit is refused before reading
  pulled = 0;
  yahoo(t, () => new Response(endless(64), { status: 200, headers: { "content-length": String(64 * 1024 * 1024) } }));
  await assertDown(await getQuote("/api/quote?s=NVDA&i=1m"));
  assert.ok(pulled <= 1, `${pulled} MiB pulled`);
  // an answer under the limit is read whole (this one is no chart: 503 all the same)
  pulled = 0;
  yahoo(t, () => new Response(endless(3), { status: 200 }));
  await assertDown(await getQuote("/api/quote?s=NVDA&i=1m"));
  assert.equal(pulled, 3);
  // a normal chart still arrives
  yahoo(t, payloadFor);
  assert.deepEqual(await (await getQuote("/api/quote?s=NVDA&i=1m")).json(), NVDA_1M.expect);
});

// ================================================================ GET /api/quotes

test("quotes: last price, time, day change and delay for each symbol, in the order asked", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  const calls = yahoo(t, payloadFor);
  const res = await getQuotes(`/api/quotes?s=${encodeURIComponent("GC=F,EURUSD=X")}`);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("cache-control"), "no-store");
  const body = await res.json();
  assert.deepEqual(Object.keys(body), ["GC=F", "EURUSD=X"]);
  assert.deepEqual(body["GC=F"], GOLD.summary);
  assert.deepEqual(body["EURUSD=X"], EURUSD.summary);
  assert.equal(calls.length, 2);
  for (const c of calls) {
    assert.equal(c.url.searchParams.get("interval"), "1d");
    assert.equal(c.url.searchParams.get("range"), SUMMARY_RANGE);       // so chartPreviousClose is the previous close
  }
});

test("quotes: duplicates asked once; empty, invalid or more than 20 symbols -> 400 without Yahoo", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  const calls = yahoo(t, payloadFor);
  const dup = await (await getQuotes("/api/quotes?s=GC%3DF,GC%3DF,,GC%3DF")).json();
  assert.deepEqual(Object.keys(dup), ["GC=F"]);
  assert.equal(calls.length, 1);
  const many = Array.from({ length: 21 }, (_, i) => `S${i}`).join(",");
  const twenty = Array.from({ length: 20 }, (_, i) => `S${i}`).join(",");
  const cases = [["/api/quotes", QUOTE_MSG.symbol], ["/api/quotes?s=", QUOTE_MSG.symbol], ["/api/quotes?s=,", QUOTE_MSG.symbol],
    ["/api/quotes?s=NVDA,nvda", QUOTE_MSG.symbol], [`/api/quotes?s=${many}`, QUOTE_MSG.tooMany]];
  for (const [path, msg] of cases) {
    const res = await getQuotes(path);
    assert.equal(res.status, 400, path);
    assert.deepEqual(await res.json(), { error: msg }, path);
  }
  assert.equal(calls.length, 1);
  assert.equal((await getQuotes(`/api/quotes?s=${twenty}`)).status, 503, "20 is allowed (none of them exists here)");
  assert.equal(calls.length, 21);
});

test("quotes: a symbol that fails is left out; all failing -> 503", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  yahoo(t, (url) => (url.pathname.endsWith("/NVDA") ? new Response("boom", { status: 500 }) : payloadFor(url)));
  const body = await (await getQuotes(`/api/quotes?s=NVDA,${encodeURIComponent("GC=F")}`)).json();
  assert.deepEqual(body, { "GC=F": GOLD.summary });
  yahoo(t, () => new Response("<html>SECRET-UPSTREAM-TEXT</html>", { status: 429 }));
  const res = await getQuotes("/api/quotes?s=NVDA,AAPL");
  assert.doesNotMatch(await res.clone().text(), /SECRET-UPSTREAM/);
  await assertDown(res);
});

test("quotes: the whole answer is cached for 60 s (one Cache API read and write per request)", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const calls = yahoo(t, payloadFor);
  t.mock.timers.enable({ apis: ["Date"], now: 1_796_742_200_000 });
  const q = `/api/quotes?s=${encodeURIComponent("GC=F,EURUSD=X")}`;
  const first = await (await getQuotes(q)).json();
  caches.calls.length = 0;
  const second = await (await getQuotes(`/api/quotes?s=${encodeURIComponent("EURUSD=X,GC=F")}`)).json();
  assert.equal(calls.length, 2, "the same set in another order is the same entry");
  assert.deepEqual(Object.keys(second), ["EURUSD=X", "GC=F"], "keys follow the request");
  assert.deepEqual(second, { "EURUSD=X": first["EURUSD=X"], "GC=F": first["GC=F"] });
  assert.deepEqual(caches.calls.map(([op]) => op), ["match"]);
  assert.deepEqual([...caches.store.keys()], [`${QUOTE_CACHE_ORIGIN}/${TAG}/quotes/${encodeURIComponent("EURUSD=X,GC=F")}`]);
  t.mock.timers.tick(61_000);
  await getQuotes(q);
  assert.equal(calls.length, 4);
});

test("quotes: an answer with a failed symbol is not cached", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  yahoo(t, (url) => (url.pathname.endsWith("/NVDA") ? new Response("x", { status: 500 }) : payloadFor(url)));
  await getQuotes(`/api/quotes?s=NVDA,${encodeURIComponent("GC=F")}`);
  assert.equal(caches.store.size, 0);
});

test("quotes: at most 20 symbols means at most 22 subrequests (cache read + 20 calls + cache write)", async (t) => {
  const caches = fakeCaches();
  useGlobal(t, "caches", caches);
  const calls = yahoo(t, () => GOLD.payload);
  const twenty = Array.from({ length: 20 }, (_, i) => `S${i}`).join(",");
  assert.equal((await getQuotes(`/api/quotes?s=${twenty}`)).status, 200);
  assert.equal(calls.length + caches.calls.length, 22);
});

// ================================================================ behind the auth middleware

async function authEnv() {
  return { TRADER_KV: fakeKV(), AUTH_SALT: "s4lt", AUTH_PASSWORD_HASH: await sha256hex("s4lt" + "good-pass"), AUTH_SECRET: SECRET };
}

function throughMiddleware(e, path, headers = {}) {
  const request = req(path, { headers });
  const handler = new URL(request.url).pathname === "/api/quotes" ? quotesGet : quoteGet;
  const ctx = { request, env: e, params: {}, data: {}, waitUntil() {} };
  return middleware({ ...ctx, next: async () => handler(ctx) });
}

test("auth: without a session both routes answer 401 and never call Yahoo", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  const calls = yahoo(t, payloadFor);
  const e = await authEnv();
  const expired = `__Host-trader_s=${await signSession(e, 1, Date.now() - 2 * 86400_000)}`;
  for (const path of ["/api/quote?s=NVDA&i=1m", "/api/quotes?s=NVDA"]) {
    for (const headers of [{}, { Accept: "text/html" }, { Cookie: "__Host-trader_s=forged.token" }, { Cookie: expired }]) {
      const res = await throughMiddleware(e, path, headers);
      assert.equal(res.status, 401, `${path} ${JSON.stringify(headers)}`);
      assert.deepEqual(await res.json(), { error: "auth" });
    }
  }
  assert.equal(calls.length, 0);
});

test("auth: with a session the routes answer, never stored by the browser", async (t) => {
  useGlobal(t, "caches", fakeCaches());
  yahoo(t, payloadFor);
  const e = await authEnv();
  const cookie = `__Host-trader_s=${await signSession(e)}`;
  const one = await throughMiddleware(e, "/api/quote?s=NVDA&i=1m", { Cookie: cookie });
  assert.equal(one.status, 200);
  assert.equal(one.headers.get("cache-control"), "no-store");
  assert.equal(one.headers.get("x-content-type-options"), "nosniff");
  const many = await throughMiddleware(e, "/api/quotes?s=NVDA", { Cookie: cookie });
  assert.equal(many.status, 200);
  assert.equal(many.headers.get("cache-control"), "no-store");
  // the summary needs only the meta block: the price, its time, the change from the previous close and the delay
  assert.deepEqual(await many.json(), { NVDA: NVDA_1M.summary });
});
