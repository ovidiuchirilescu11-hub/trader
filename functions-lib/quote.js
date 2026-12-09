// Live prices for the web app (M3 T10a): GET /api/quote (one symbol's recent bars) and GET /api/quotes (last price,
// day change and delay of up to 20 symbols), served from Yahoo's chart API, query1.finance.yahoo.com/v8/finance/chart.
// engine/trader/serve.py answers the same routes on the laptop; engine/tests/fixtures/yahoo_chart_cases.json keeps
// the two normalizations identical.
//
// - Only symbols spelled like the universe's (SYMBOL_RE: NVDA, SAP.DE, ^GSPC, GC=F, EURUSD=X, BTC-USD ...) and the
//   five intervals of QUOTE_INTERVALS are asked for. Checking the symbol against the universe itself would mean
//   parsing latest.json on every call, past the 10 ms CPU budget; the host is fixed and the symbol encoded, so a
//   symbol can only ever name a Yahoo chart.
// - Yahoo gets UPSTREAM_TIMEOUT_MS (10 s) for headers and body together. Any failure (network, timeout, an HTTP
//   error, a page that is not chart JSON, Yahoo's own error object) is a 503 with a Romanian message; what Yahoo
//   said is never passed on.
// - Answers are kept 60 s in the Cache API (caches.default, best effort, per Cloudflare data center) under
//   https://quote-cache.trader.invalid/<k>/..., where <k> is the first 16 hex characters of
//   HMAC-SHA256(AUTH_SECRET, "quote-cache"), the scheme of functions-lib/throttle.js: other tenants of the shared
//   *.pages.dev zone can neither read nor plant these entries. Without AUTH_SECRET nothing shared is read or
//   written. Cache calls share the 50-subrequest budget of a free Worker with fetch(), so /api/quotes caches its
//   whole answer: one read, at most 20 Yahoo calls, one write.
// - Both routes sit behind functions/_middleware.js like every /api path: no session, no answer (401).
import { json, rawJson, secretTag, readBodyText } from "./auth.js";

/** Interval -> the range of bars asked for (Yahoo returns at most what the range holds; MAX_BARS are kept). */
export const QUOTE_INTERVALS = Object.freeze({ "1m": "1d", "5m": "5d", "15m": "1mo", "1d": "1y", "1wk": "5y" });
/** /api/quotes asks for 1d bars over 1d: there chartPreviousClose is the previous session's close. */
export const SUMMARY_RANGE = "1d";
export const MAX_BARS = 400;
export const MAX_SYMBOLS = 20;
export const QUOTE_TTL_SEC = 60;
export const UPSTREAM_TIMEOUT_MS = 10_000;
export const YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/";
export const QUOTE_CACHE_ORIGIN = "https://quote-cache.trader.invalid";
export const QUOTE_TAG_LABEL = "quote-cache";
/** The universe's spellings: NVDA, BRK-B, SAP.DE, ^GSPC, GC=F, EURUSD=X, DX-Y.NYB, BTC-USD (upper case only). */
export const SYMBOL_RE = /^\^?[A-Z0-9][A-Z0-9.=-]{0,19}$/;
export const QUOTE_MSG = Object.freeze({
  symbol: "Simbol invalid.",
  interval: "Interval invalid: alege 1m, 5m, 15m, 1d sau 1wk.",
  tooMany: `Cel mult ${MAX_SYMBOLS} de simboluri odată.`,
  down: "Prețul live nu e disponibil acum. Încearcă din nou peste un minut.",
});

// Yahoo answers a client without a browser User-Agent with 429.
const UPSTREAM_HEADERS = Object.freeze({
  "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
  Accept: "application/json",
});
// A chart answer for our ranges is under 300 KB; a larger one (a misrouted page, a broken answer) is refused while
// it is read, never held whole in a Worker's 128 MB.
const MAX_UPSTREAM_BYTES = 4 * 1024 * 1024;
const STEP_SEC = Object.freeze({ "1m": 60, "5m": 300, "15m": 900 });
const DAY_SEC = 86400;

// How late Yahoo shows each exchange (minutes), by meta.exchangeName. Measured on 2026-12-08 against the quotes'
// regularMarketTime during the sessions, and Yahoo's help page for the ones that were closed. When Yahoo states a
// delay itself (meta.exchangeDataDelayedBy) that wins; an unknown exchange counts as 15 minutes, the usual delay.
const DELAY_BY_EXCHANGE = Object.freeze({
  // real time: US exchanges and their indices, currencies, crypto, Nasdaq Stockholm
  NMS: 0, NGM: 0, NCM: 0, NAS: 0, NYQ: 0, ASE: 0, PCX: 0, BTS: 0, SNP: 0, DJI: 0, NIM: 0, CCY: 0, CCC: 0, STO: 0,
  // US futures (ICE US softs are 20; its dollar index is 10, shown as the larger)
  CMX: 10, NYM: 10, CBT: 10, CME: 10, NYB: 20,
  // index providers and European / Asian exchanges
  CXI: 15, CGI: 15, WCB: 15, FGI: 15, ZRH: 15, HKG: 15, OSA: 20, JPX: 20,
  GER: 15, FRA: 15, PAR: 15, AMS: 15, MIL: 15, MCE: 15, EBS: 15, LSE: 15, WSE: 15, BVB: 15,
});
const DEFAULT_DELAY_MIN = 15;
const MAX_STATED_DELAY_MIN = 120;

/** Error with the HTTP status and the Romanian message the client gets. */
export class QuoteError extends Error {
  constructor(status, message) {
    super(message);
    this.name = "QuoteError";
    this.status = status;
  }
}

const down = () => new QuoteError(503, QUOTE_MSG.down);
const isObject = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
// 7 significant digits: Yahoo sends float32 values (130.85 arrives as 130.85000610351562); cents of a 46.000 $ coin stay.
const sig7 = (x) => Number(x.toPrecision(7));
// Two decimals, halves up; serve.py computes math.floor(x * 100 + 0.5) / 100, the same IEEE steps. A result past float
// range (a ratio over a near-zero close) is null, on both sides.
const round2 = (x) => {
  const r = Math.floor(x * 100 + 0.5) / 100;
  return Number.isFinite(r) ? r : null;
};
// A whole volume; a sum past float range (two volumes near 1e308 in one bar) is 0, on both sides.
const wholeVolume = (v) => (Number.isFinite(v) ? Math.floor(v + 0.5) : 0);

/** Minutes Yahoo's prices for this meta block are late (see DELAY_BY_EXCHANGE). */
export function delayMinutes(meta) {
  const stated = meta?.exchangeDataDelayedBy;
  if (typeof stated === "number" && Number.isFinite(stated) && stated >= 0 && stated <= MAX_STATED_DELAY_MIN) {
    return Math.floor(stated + 0.5);
  }
  const exchange = typeof meta?.exchangeName === "string" ? meta.exchangeName.toUpperCase() : "";
  if (Object.hasOwn(DELAY_BY_EXCHANGE, exchange)) return DELAY_BY_EXCHANGE[exchange];
  if (meta?.instrumentType === "CRYPTOCURRENCY" || meta?.instrumentType === "CURRENCY") return 0;
  return DEFAULT_DELAY_MIN;
}

/**
 * Start of the bar a time belongs to. Intraday: multiples of the step in UTC (Yahoo's own grid). 1d: midnight UTC
 * of the exchange's calendar date (the app's daily bars). 1wk: the Monday of that date's week (chart.js weekStart).
 */
function bucketOf(interval, gmtoffset) {
  const step = STEP_SEC[interval];
  if (step) return (t) => Math.floor(t / step) * step;
  const weekly = interval === "1wk";
  return (t) => {
    const day = Math.floor((t + gmtoffset) / DAY_SEC);
    return (weekly ? day - ((((day + 3) % 7) + 7) % 7) : day) * DAY_SEC;
  };
}

/**
 * Yahoo's chart answer -> {t, o, h, l, c, v, last, last_t, ch_pct, delayed_min, src}. Pure; the input is not changed.
 * - Entries without a numeric time or close are dropped, and so is one that goes back in time.
 * - Every entry lands in the bar of its time (bucketOf): Yahoo's "live" entry, stamped with the time of the last
 *   trade, joins the bar it belongs to. Open is the first entry's, high/low stretch over the entries and the open
 *   and close, close is the last entry's, volumes add up (a missing or negative one counts as 0).
 * - At most MAX_BARS bars, the most recent. Prices keep 7 significant digits, volumes are whole.
 * - last / last_t: meta.regularMarketPrice / regularMarketTime, else the last close and the last entry's time.
 * - ch_pct: against meta.previousClose, or chartPreviousClose over a 1-day range (over longer ranges that is the
 *   close before the first bar); else Yahoo's regularMarketChangePercent; else null. Two decimals.
 * Throws QuoteError(503) for Yahoo's error object, a malformed answer, or one without bars and without a price.
 */
export function normalizeChart(payload, interval, range) {
  const chart = isObject(payload) ? payload.chart : null;
  const result = isObject(chart) && Array.isArray(chart.result) ? chart.result[0] : null;
  if (!isObject(result) || (chart.error !== null && chart.error !== undefined)) throw down();
  const meta = isObject(result.meta) ? result.meta : {};
  const times = Array.isArray(result.timestamp) ? result.timestamp : [];
  const quote = isObject(result.indicators) && Array.isArray(result.indicators.quote) && isObject(result.indicators.quote[0])
    ? result.indicators.quote[0]
    : {};
  const col = (k) => (Array.isArray(quote[k]) ? quote[k] : []);
  const [O, H, L, C, V] = ["open", "high", "low", "close", "volume"].map(col);
  const bucket = bucketOf(interval, num(meta.gmtoffset) ?? 0);

  const bars = [];
  let lastRaw = null;
  for (let i = 0; i < times.length; i++) {
    const t = num(times[i]);
    const c = num(C[i]);
    if (t === null || c === null) continue;
    const start = bucket(t);
    const prev = bars[bars.length - 1];
    if (prev && start < prev.t) continue;
    const o = num(O[i]) ?? c;
    const h = Math.max(num(H[i]) ?? c, o, c);
    const l = Math.min(num(L[i]) ?? c, o, c);
    const v = Math.max(0, num(V[i]) ?? 0);
    if (prev && start === prev.t) {
      prev.h = Math.max(prev.h, h);
      prev.l = Math.min(prev.l, l);
      prev.c = c;
      prev.v += v;
    } else {
      bars.push({ t: start, o, h, l, c, v });
    }
    lastRaw = t;
  }
  const kept = bars.slice(-MAX_BARS);

  const price = num(meta.regularMarketPrice) ?? (kept.length ? kept[kept.length - 1].c : null);
  if (price === null) throw down();
  const last = sig7(price);
  const stamp = num(meta.regularMarketTime) ?? lastRaw;
  const prevClose = num(meta.previousClose) ?? (range === "1d" ? num(meta.chartPreviousClose) : null);
  const stated = num(meta.regularMarketChangePercent);
  let chPct = null;
  if (prevClose !== null && prevClose > 0) chPct = round2((last / prevClose - 1) * 100);
  else if (stated !== null) chPct = round2(stated);

  return {
    t: kept.map((b) => b.t),
    o: kept.map((b) => sig7(b.o)),
    h: kept.map((b) => sig7(b.h)),
    l: kept.map((b) => sig7(b.l)),
    c: kept.map((b) => sig7(b.c)),
    v: kept.map((b) => wholeVolume(b.v)),
    last,
    last_t: stamp === null ? null : Math.floor(stamp),
    ch_pct: chPct,
    delayed_min: delayMinutes(meta),
    src: "yahoo",
  };
}

/** Yahoo's chart URL for a symbol (encoded into the path of the fixed host). */
export function chartUrl(symbol, interval, range) {
  return `${YAHOO_CHART}${encodeURIComponent(symbol)}?interval=${encodeURIComponent(interval)}&range=${encodeURIComponent(range)}`;
}

/**
 * One chart from Yahoo, normalized. The timeout covers the response headers and the body. The body is read up to
 * MAX_UPSTREAM_BYTES (auth.js readBodyText: a larger declared length is refused unread, a longer stream cancelled).
 * Every failure is QuoteError(503); nothing of what Yahoo sent travels in it.
 */
export async function fetchChart(symbol, interval, range, { fetchImpl = globalThis.fetch, timeoutMs = UPSTREAM_TIMEOUT_MS } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    let text;
    try {
      const res = await fetchImpl(chartUrl(symbol, interval, range), { headers: UPSTREAM_HEADERS, signal: ctl.signal });
      if (!res.ok) {
        res.body?.cancel().catch(() => {});
        throw down();
      }
      text = await readBodyText(res, MAX_UPSTREAM_BYTES);
      if (text === null) res.body?.cancel().catch(() => {});      // refused unread: let the connection go
    } catch {
      throw down();
    }
    if (text === null) throw down();
    let payload;
    try {
      payload = JSON.parse(text);
    } catch {
      throw down();
    }
    return normalizeChart(payload, interval, range);
  } finally {
    clearTimeout(timer);
  }
}

// ------------------------------------------------------------------ cache (best effort, never throws)

function cacheStore() {
  try {
    return globalThis.caches?.default ?? null;
  } catch {
    return null;
  }
}

/** Cache API key for `path` under this project's secret tag; null without AUTH_SECRET (or when that fails). */
async function cacheKey(env, path) {
  try {
    const tag = await secretTag(env, QUOTE_TAG_LABEL);
    return tag ? `${QUOTE_CACHE_ORIGIN}/${tag}/${path}` : null;
  } catch {
    return null;
  }
}

/** The stored text when it is ours and younger than QUOTE_TTL_SEC, else null. */
async function cacheGet(key, now) {
  const cache = key ? cacheStore() : null;
  if (!cache) return null;
  try {
    const hit = await cache.match(key);
    if (!hit) return null;
    const at = Number(hit.headers.get("X-Quote-At"));
    if (!Number.isFinite(at) || at > now || now - at >= QUOTE_TTL_SEC * 1000) return null;
    return await hit.text();
  } catch {
    return null;
  }
}

async function cachePut(key, text, now) {
  const cache = key ? cacheStore() : null;
  if (!cache) return;
  try {
    await cache.put(key, new Response(text, {
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": `max-age=${QUOTE_TTL_SEC}`,
        "X-Quote-At": String(now),
      },
    }));
  } catch {
    // best effort: the answer goes out anyway
  }
}

// ------------------------------------------------------------------ routes

const fail = (e) => (e instanceof QuoteError ? json({ error: e.message }, e.status) : json({ error: QUOTE_MSG.down }, 503));

/** GET /api/quote?s=SYM&i=1m|5m|15m|1d|1wk -> the normalized chart (see normalizeChart). */
export async function handleQuote(request, env) {
  const params = new URL(request.url).searchParams;
  const symbol = params.get("s") ?? "";
  const interval = params.get("i") ?? "";
  if (!SYMBOL_RE.test(symbol)) return json({ error: QUOTE_MSG.symbol }, 400);
  if (!Object.hasOwn(QUOTE_INTERVALS, interval)) return json({ error: QUOTE_MSG.interval }, 400);

  const key = await cacheKey(env, `chart/${interval}/${encodeURIComponent(symbol)}`);
  const hit = await cacheGet(key, Date.now());
  if (hit !== null) return rawJson(hit);
  try {
    const text = JSON.stringify(await fetchChart(symbol, interval, QUOTE_INTERVALS[interval]));
    await cachePut(key, text, Date.now());
    return rawJson(text);
  } catch (e) {
    return fail(e);
  }
}

/** The /api/quotes line of one symbol: {last, t, ch_pct, delayed_min}. */
const summary = (n) => ({ last: n.last, t: n.last_t, ch_pct: n.ch_pct, delayed_min: n.delayed_min });

/**
 * GET /api/quotes?s=A,B,C (at most 20, duplicates asked once) -> {A: {last, t, ch_pct, delayed_min}, ...} in the
 * order asked. A symbol whose call fails is left out (and the answer is then not cached); none answering -> 503.
 */
export async function handleQuotes(request, env) {
  const raw = new URL(request.url).searchParams.get("s") ?? "";
  const symbols = [...new Set(raw.split(",").map((s) => s.trim()).filter(Boolean))];
  if (!symbols.length || !symbols.every((s) => SYMBOL_RE.test(s))) return json({ error: QUOTE_MSG.symbol }, 400);
  if (symbols.length > MAX_SYMBOLS) return json({ error: QUOTE_MSG.tooMany }, 400);

  const key = await cacheKey(env, `quotes/${encodeURIComponent([...symbols].sort().join(","))}`);
  const hit = await cacheGet(key, Date.now());
  if (hit !== null) {
    // the entry holds the same set in another order: answer in this request's order
    try {
      const stored = JSON.parse(hit);
      const ordered = {};
      for (const s of symbols) if (Object.hasOwn(stored, s)) ordered[s] = stored[s];
      return json(ordered);
    } catch {
      // not ours after all: ask Yahoo
    }
  }
  const results = await Promise.all(symbols.map((s) => fetchChart(s, "1d", SUMMARY_RANGE).then(summary, () => null)));
  const out = {};
  symbols.forEach((s, i) => {
    if (results[i]) out[s] = results[i];
  });
  if (!Object.keys(out).length) return json({ error: QUOTE_MSG.down }, 503);
  const text = JSON.stringify(out);
  if (results.every(Boolean)) await cachePut(key, text, Date.now());
  return rawJson(text);
}
