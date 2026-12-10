// Data access. Never touches window/location/navigator at import time (node imports slug()).
//
// Offline detection: a fetch that throws (or times out) marks the app offline; so does a
// response carrying the header `X-Trader-Offline: 1`, which the service worker adds when
// it answers from its cache after a network failure. Any normal network response clears it.

/** Same rule as the Python engine: "^" -> "IDX_", "=" -> "_", everything else kept. */
export function slug(symbol) {
  return String(symbol).replaceAll("^", "IDX_").replaceAll("=", "_");
}

export class ApiError extends Error {
  /** data: the parsed JSON error body when there is one (e.g. 409 {error, state}). */
  constructor(message, { status = 0, offline = false, cause, data = null } = {}) {
    super(message, cause ? { cause } : undefined);
    this.name = "ApiError";
    this.status = status;
    this.offline = offline;
    this.data = data;
  }
}

// ---- network status ---------------------------------------------------------

let offline = false;
const netListeners = new Set();

function setOffline(v) {
  if (offline === v) return;
  offline = v;
  for (const fn of netListeners) {
    try { fn(v); } catch (e) { console.error(e); }
  }
}

/** True when the last request failed at the network level or came from the offline cache. */
export function isOffline() {
  return offline;
}

/** Subscribe to offline/online changes; returns an unsubscribe function. */
export function onNetChange(fn) {
  netListeners.add(fn);
  return () => netListeners.delete(fn);
}

/** Mark the app offline/online from outside (e.g. window "offline"/"online" events). */
export function markOffline(v = true) {
  setOffline(Boolean(v));
}

/** True when served from this laptop (local mode: no login, local scan available). */
export function isLocal() {
  if (typeof location === "undefined") return false;
  return location.hostname === "127.0.0.1" || location.hostname === "localhost";
}

// The login page is served at /login (Cloudflare Pages maps it to /login.html too).
const LOGIN_PATH = /^\/login(\.html)?\/?$/;

let redirecting = false;
function toLogin() {
  if (redirecting || typeof location === "undefined") return;
  if (LOGIN_PATH.test(String(location.pathname || ""))) return;
  redirecting = true;
  location.href = "/login?next=" + encodeURIComponent(location.hash || "");
}

/**
 * Low-level JSON request with the app's rules: timeout, offline tracking, 401 -> login.
 * Resolves with the parsed JSON body; rejects with ApiError. On 401 it never settles
 * (the page is navigating to the login form). offlineOnTimeout: false for the live prices,
 * whose server waits on Yahoo: running past the timeout there is a slow upstream, not a dead
 * connection, so it rejects without marking the app offline (a failed fetch still does).
 */
export async function request(path, { method = "GET", body, timeout = 20000, cache = "no-cache", headers, offlineOnTimeout = true } = {}) {
  const ctl = typeof AbortController === "function" ? new AbortController() : null;
  // The timeout covers the whole exchange: headers and body.
  const timer = ctl ? setTimeout(() => ctl.abort(), timeout) : null;
  const opts = { method, cache, credentials: "same-origin", signal: ctl?.signal };
  if (body !== undefined || headers) {
    opts.headers = { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...(headers || {}) };
  }
  if (body !== undefined) opts.body = typeof body === "string" ? body : JSON.stringify(body);
  const netError = (e) => {
    const slow = e?.name === "AbortError";
    const offlineNow = !slow || offlineOnTimeout;
    if (offlineNow) setOffline(true);
    return new ApiError(slow ? "Conexiunea e prea lentă." : "Fără conexiune la internet.", { offline: offlineNow, cause: e });
  };
  try {
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw netError(e);
    }
    if (res.status === 401) {
      toLogin();
      return new Promise(() => {});
    }
    const fromCache = res.headers?.get?.("x-trader-offline") === "1";
    const navOffline = typeof navigator !== "undefined" && navigator.onLine === false;
    setOffline(fromCache || navOffline);
    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch (e) { if (e?.name === "AbortError") throw netError(e); }
      throw new ApiError(`Eroare HTTP ${res.status}`, { status: res.status, data });
    }
    try {
      return await res.json();
    } catch (e) {
      if (e?.name === "AbortError" || ctl?.signal.aborted) throw netError(e);
      throw new ApiError("Răspuns invalid de la server.", { status: res.status, cause: e });
    }
  } finally {
    if (timer) clearTimeout(timer);
  }
}

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const arr = (x) => (Array.isArray(x) ? x : []);

// ---- latest.json --------------------------------------------------------------

function normalizeLatest(d) {
  if (!isObj(d)) throw new ApiError("Fișierul de analiză e invalid.");
  d.schema ??= 1;
  d.markets = arr(d.markets);
  d.top = arr(d.top);
  d.instruments = arr(d.instruments);
  d.mood = isObj(d.mood) ? d.mood : null;
  d.fx = isObj(d.fx) ? { EUR: 1, ...d.fx } : { EUR: 1 };
  const ins = d.instruments;
  d.counts = {
    total: ins.length,
    analysed: ins.filter((r) => r && r.v && r.v !== "N").length,
    buy: ins.filter((r) => r && r.v === "B").length,
    sell: ins.filter((r) => r && r.v === "S").length,
    ...(isObj(d.counts) ? d.counts : {}),
  };
  d.errors = isObj(d.errors) ? d.errors : {};
  return d;
}

let latestP = null;
let latestVal = null;

/**
 * The daily summary (/data/latest.json), memoized. force = true refetches (revalidates).
 * Rejects with ApiError when unavailable; a failed refresh keeps the previous value memoized.
 * Same generated_at -> the previous object is returned (identity kept); a new generated_at
 * also empties the instrument cache so detail pages show the new analysis.
 */
export function getLatest(force = false) {
  if (latestP && !force) return latestP;
  const p = request("/data/latest.json", { timeout: 25000 }).then(normalizeLatest).then((v) => {
    if (latestVal && v.generated_at === latestVal.generated_at) return latestVal;
    if (latestVal) clearInstCache();
    latestVal = v;
    return v;
  });
  latestP = p;
  p.catch(() => {
    if (latestP === p) latestP = latestVal ? Promise.resolve(latestVal) : null;
  });
  return p;
}

const indexCache = new WeakMap();

/** Row of latest.instruments for a symbol (indexed once per latest object), or null. */
export function findInstrument(latest, symbol) {
  if (!latest || !Array.isArray(latest.instruments)) return null;
  let idx = indexCache.get(latest);
  if (!idx) {
    idx = new Map(latest.instruments.filter(Boolean).map((r) => [r.s, r]));
    indexCache.set(latest, idx);
  }
  return idx.get(symbol) ?? null;
}

// ---- instrument detail --------------------------------------------------------

const INST_MAX = 40;
const instCache = new Map();

/** Forget every memoized instrument file (done automatically when a new analysis arrives). */
export function clearInstCache() {
  instCache.clear();
}

/** Instrument detail (/data/inst/<slug>.json), memoized per symbol for the session; null if unavailable. */
export function getInst(symbol) {
  if (!symbol) return Promise.resolve(null);
  const key = String(symbol);
  if (instCache.has(key)) {
    const p = instCache.get(key);
    instCache.delete(key); // refresh LRU position
    instCache.set(key, p);
    return p;
  }
  const p = request(`/data/inst/${encodeURIComponent(slug(key))}.json`, { timeout: 25000 }).then(
    (d) => (isObj(d) ? d : null),
    () => null,
  );
  instCache.set(key, p);
  p.then((v) => {
    if (v === null && instCache.get(key) === p) instCache.delete(key);
  });
  while (instCache.size > INST_MAX) instCache.delete(instCache.keys().next().value);
  return p;
}

// ---- live bundle ----------------------------------------------------------------

const LIVE_LISTS = ["radar", "market", "news", "calendar", "earnings"];
const LIVE_TTL = 60_000;
let liveP = null;
let liveAt = 0;

function normalizeLive(d) {
  if (!isObj(d)) return null;
  for (const k of LIVE_LISTS) d[k] = arr(d[k]);
  d.mood = isObj(d.mood) ? d.mood : {};
  d.meta = isObj(d.meta) ? d.meta : {};
  d.prov = isObj(d.prov) ? d.prov : {}; // provisional verdicts {symbol: {v, sc, cf, hl, t}} (live analysis, Level 3)
  const empty = LIVE_LISTS.every((k) => d[k].length === 0) && Object.keys(d.mood).length === 0;
  return empty ? null : d;
}

/** Live bundle (/api/live) or null when missing/empty ("not available yet"). Cached for 60 s. */
export function getLive(force = false) {
  if (liveP && !force && Date.now() - liveAt < LIVE_TTL) return liveP;
  liveAt = Date.now();
  liveP = request("/api/live", { timeout: 12000 }).then(normalizeLive, () => null);
  return liveP;
}

// ---- day plan (Planul zilei) ---------------------------------------------------------

const DAYPLAN_TTL = 60_000;
let dayPlanP = null;
let dayPlanAt = 0;
let dayPlanLast; // the last good answer; undefined until there is one

// `items` is left as the API sent it: a plan whose items are not a list is a damaged plan, and turning that into [] would make
// the card say "no setup today" about a plan that may have had one (the card shows it as unreadable instead).
function normalizeDayPlan(d) {
  if (!isObj(d)) return null;
  const plan = (p) => (isObj(p) ? { ...p, skipped: arr(p.skipped), paper: isObj(p.paper) ? p.paper : null } : null);
  return { eu: plan(d.eu), us: plan(d.us), recent: arr(d.recent) };
}

/**
 * The day plan (/api/dayplan): {eu, us, recent}, each plan an object or null (none yet), recent the last paper
 * results (newest first). Cached for 60 s, never rejects: when the request fails the last good answer is kept, and
 * null means the plan cannot be read at all ("not available", unlike {eu: null, us: null, recent: []}: no plan yet).
 */
export function getDayPlan(force = false) {
  if (dayPlanP && !force && Date.now() - dayPlanAt < DAYPLAN_TTL) return dayPlanP;
  dayPlanAt = Date.now();
  dayPlanP = request("/api/dayplan", { timeout: 12000 }).then(normalizeDayPlan, () => null).then((v) => {
    if (v) dayPlanLast = v;
    return v ?? dayPlanLast ?? null;
  });
  return dayPlanP;
}

/** The last good answer of getDayPlan(), or undefined before the first: a redraw can show it without waiting. */
export function lastDayPlan() {
  return dayPlanLast;
}

// ---- live prices (M3 T10a) ---------------------------------------------------------

/**
 * One symbol's recent bars for the live chart (/api/quote?s=&i=1m|5m|15m|1d|1wk):
 * {t, o, h, l, c, v, last, last_t, ch_pct, delayed_min, src}. Never memoized nor kept in the HTTP cache: every
 * poll asks. Rejects with ApiError (a 503 carries the server's Romanian message in data.error); running past the
 * timeout is a slow Yahoo, never „Ești offline”.
 */
export async function getQuote(symbol, interval) {
  const d = await request(`/api/quote?s=${encodeURIComponent(symbol)}&i=${encodeURIComponent(interval)}`, {
    timeout: 15000, cache: "no-store", offlineOnTimeout: false,
  });
  if (!isObj(d) || !Array.isArray(d.t) || !Array.isArray(d.c)) throw new ApiError("Răspuns invalid de la server.");
  return d;
}

/**
 * Last price, its time, the day change and the delay of up to 20 symbols (/api/quotes?s=A,B):
 * {SYM: {last, t, ch_pct, delayed_min}}; a symbol the server could not price is missing. [] -> {} without a request.
 * Running past the timeout is a slow Yahoo, never „Ești offline”.
 */
export async function getQuotes(symbols) {
  const list = arr(symbols).filter((s) => typeof s === "string" && s);
  if (!list.length) return {};
  const d = await request(`/api/quotes?s=${list.map(encodeURIComponent).join(",")}`, {
    timeout: 15000, cache: "no-store", offlineOnTimeout: false,
  });
  if (!isObj(d)) throw new ApiError("Răspuns invalid de la server.");
  return d;
}

// ---- knowledge base ---------------------------------------------------------------

const kbCache = new Map();

/** Knowledge-base file (/data/kb/<name>.json), memoized; null when missing. */
export function getKB(name) {
  if (kbCache.has(name)) return kbCache.get(name);
  const p = request(`/data/kb/${encodeURIComponent(name)}.json`, { timeout: 20000 }).catch((e) => {
    if (e?.status !== 404) kbCache.delete(name); // retry later unless the file is really missing
    return null;
  });
  kbCache.set(name, p);
  return p;
}

// ---- owner state ----------------------------------------------------------------------

/** GET /api/state -> the stored document, or null when the server has none/is unreachable. */
export async function getState() {
  try {
    const d = await request("/api/state", { timeout: 12000 });
    return isObj(d) ? d : null;
  } catch {
    return null;
  }
}

/**
 * PUT /api/state (replaces the whole document) with optimistic concurrency: the header
 * X-Base-Updated-At carries the updated_at of the server document this one was based on
 * ("" if none was ever seen). Resolves with {ok: true, updated_at}. Rejects with ApiError;
 * on a conflict (someone saved in between) status is 409 and data = {error: "conflict",
 * state: <current server document>}.
 */
export async function putState(doc, { base } = {}) {
  return request("/api/state", {
    method: "PUT", body: doc, timeout: 15000, headers: { "X-Base-Updated-At": base ?? "" },
  });
}
