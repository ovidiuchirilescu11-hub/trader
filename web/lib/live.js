// Live prices in the app (M3 T10a): candles that move on the instrument chart (1m / 5m / 15m) and the live status
// lines of Azi, Pozițiile mele and the instrument page.
//
// - Pure helpers: mergeBars (a poll of /api/quote into the bars on the chart), applyTick (a crypto trade into the
//   last candle), coinbaseProduct, freshness (the honest label: "live", "întârziere ~N min", or the time of the last
//   price when nothing trades, a closed market).
// - Controllers with injectable timers, document and WebSocket, so node tests drive them without a browser:
//   createPoller (every 60 s while the page is visible, gives up after 3 failures in a row), createThrottle (at most
//   one call a second), createCoinbaseFeed (Coinbase Exchange's public ticker channel, reconnect with backoff) and
//   createLiveChart (the instrument chart's live timeframes: the poll, the feed, and what the label says).
// - A small quote store (rememberQuotes / quoteOf) fed by watchQuotes (/api/quotes, 20 symbols per request), and
//   liveSlot / refreshLive: placeholders a view drops into its cards, filled again whenever new quotes arrive.
// Nothing here touches window, document or WebSocket at import time. The live status is shown only: it never
// changes the owner's stored state.
import { h, mount } from "./dom.js";
import { pct, tone, partsRo, timeRo, dayTimeRo } from "./format.js";
import * as api from "./api.js";

export const LIVE_TFS = Object.freeze(["1m", "5m", "15m"]);
export const TF_STEP = Object.freeze({ "1m": 60, "5m": 300, "15m": 900 });
export const POLL_MS = 60_000;
export const MAX_FAILS = 3;
export const MAX_QUOTES = 20;                 // symbols per /api/quotes request (the server's limit)
export const MAX_LIVE_BARS = 1000;            // bars kept on a live chart (the server sends at most 400 per answer)
export const COINBASE_WS = "wss://ws-feed.exchange.coinbase.com";
export const TICK_MS = 1000;                  // at most one chart update a second from the Coinbase feed
export const RECONNECT_MS = Object.freeze([1000, 2000, 5000, 10_000, 30_000]);
export const XSTATION_NOTE = "Prețul exact pentru ordin îl vezi în xStation.";
export const LIVE_DOWN = "Prețul live nu e disponibil acum";
// Past its stated delay, a last trade older than this is no live price: the market is closed, or nothing trades.
// Five minutes cover the server's 60 s cache, the 60 s poll and a device clock a little off.
export const STALE_SLACK_SEC = 5 * 60;
// A bar or trade stamped further ahead of the device clock carries a wrong time: it never stays on the chart.
export const FUTURE_SLACK_SEC = 5 * 60;

const QUOTE_MAX_AGE_MS = 2 * POLL_MS + 15_000;   // a quote older than this is not "live" any more
const UNKNOWN_DELAY_MIN = 15;                    // the usual delay, when the server states none (as it assumes)
const finite = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);

/** True for the chart timeframes that poll /api/quote. */
export const isLiveTf = (tf) => LIVE_TFS.includes(tf);

// ---- bars --------------------------------------------------------------------------------------------------

/** {t, o, h, l, c, v} with valid entries only (numeric time and close), ascending, a repeated time: last copy wins. */
function cleanBars(b) {
  const t = Array.isArray(b?.t) ? b.t : [];
  const col = (k) => (Array.isArray(b?.[k]) ? b[k] : []);
  const [O, H, L, C, V] = ["o", "h", "l", "c", "v"].map(col);
  const idx = [];
  for (let i = 0; i < t.length; i++) if (finite(t[i]) !== null && finite(C[i]) !== null) idx.push(i);
  idx.sort((a, z) => t[a] - t[z] || a - z);
  const out = { t: [], o: [], h: [], l: [], c: [], v: [] };
  for (const i of idx) {
    const c = C[i];
    const o = finite(O[i]) ?? c;
    const row = [t[i], o, Math.max(finite(H[i]) ?? c, o, c), Math.min(finite(L[i]) ?? c, o, c), c, Math.max(0, finite(V[i]) ?? 0)];
    const n = out.t.length;
    const k = n && out.t[n - 1] === t[i] ? n - 1 : n;
    ["t", "o", "h", "l", "c", "v"].forEach((key, j) => { out[key][k] = row[j]; });
  }
  return out;
}

const KEYS = ["t", "o", "h", "l", "c", "v"];
const slice = (b, from, to) => Object.fromEntries(KEYS.map((k) => [k, b[k].slice(from, to)]));
const sameBar = (a, i, b, j) => KEYS.every((k) => a[k][i] === b[k][j]);
const pushBar = (out, b, i) => KEYS.forEach((k) => out[k].push(b[k][i]));
/** The bars up to `horizon` (epoch s); bars are sorted, so the cut is at the first one past it. */
const upTo = (b, horizon) => {
  const n = b.t.findIndex((t) => t > horizon);
  return n === -1 ? b : slice(b, 0, n);
};

/**
 * A poll of /api/quote merged into the bars on the chart. Pure: the inputs are not changed.
 * -> {bars, updates, reset, replaced}
 *   - the bars are merged by time: those the chart already has keep their values up to its last bar, which the
 *     answer's replaces; the answer adds the bars after it, and fills any bar the chart lacks between its first and
 *     its last (a hole). Older bars the chart never had are not added in front; trade-made bars after the answer's
 *     end stay;
 *   - `updates` lists the indices (in `bars`) that changed, in time order, ready for series.update(): the last bar
 *     and the new ones. An answer that ends before the chart (an older copy) or brings nothing -> no updates;
 *   - reset: the bars must be drawn again (series.update() can only touch the last bar). replaced: the chart's bars
 *     are gone, a new picture (nothing on the chart yet, a gap: the answer starts after the chart's last bar, the
 *     page slept; or another grid) -> the view goes back to the latest bars. Otherwise (a hole filled, a bar from
 *     the future dropped, the oldest bars trimmed) the owner's view stays where it is;
 *   - past `max` bars the oldest go, down to `keep` (80% of max): one redraw every few hours, not one a minute;
 *   - a bar stamped past nowSec + FUTURE_SLACK_SEC (a wrong clock upstream, a stray trade) is dropped, from the
 *     chart as from the answer: left on the chart it would make every later answer look older.
 */
export function mergeBars(cur, next, { max = MAX_LIVE_BARS, keep = Math.max(1, Math.floor(max * 0.8)), nowSec = Date.now() / 1000 } = {}) {
  const horizon = nowSec + FUTURE_SLACK_SEC;
  const drawn = cleanBars(cur);
  const a = upTo(drawn, horizon);
  const b = upTo(cleanBars(next), horizon);
  const cut = a.t.length < drawn.t.length;
  const trim = (x) => (x.t.length > max ? slice(x, x.t.length - Math.min(keep, max)) : x);
  const fresh = (x) => ({ bars: trim(x), updates: [], reset: true, replaced: true });
  if (!a.t.length) return b.t.length || cut ? fresh(b) : { bars: a, updates: [], reset: false, replaced: false };
  if (!b.t.length) return { bars: a, updates: [], reset: cut, replaced: false };
  const first = a.t[0];
  const lastT = a.t[a.t.length - 1];
  const known = new Set(a.t);
  // no time in common: a gap (the answer starts after the chart's last bar) or another grid -> a new picture
  if (b.t[0] > lastT || !b.t.some((t) => known.has(t))) return fresh(b);

  const out = { t: [], o: [], h: [], l: [], c: [], v: [] };
  let filled = false;
  let i = 0;
  let j = 0;
  while (i < a.t.length || j < b.t.length) {
    const ta = i < a.t.length ? a.t[i] : Infinity;
    const tb = j < b.t.length ? b.t[j] : Infinity;
    if (ta < tb) {
      pushBar(out, a, i++);                                      // only the chart has it (older, or trade-made)
    } else if (tb < ta) {
      if (tb > first) {                                          // a hole before the last bar, or a new bar after it
        pushBar(out, b, j);
        if (tb < lastT) filled = true;
      }
      j++;
    } else {
      pushBar(out, ta < lastT ? a : b, ta < lastT ? i : j);      // both: the chart's, but the answer's last bar
      i++;
      j++;
    }
  }
  if (filled || cut || out.t.length > max) return { bars: trim(out), updates: [], reset: true, replaced: false };
  const last = a.t.length - 1;
  const updates = [];
  for (let k = last; k < out.t.length; k++) if (k > last || !sameBar(out, k, a, last)) updates.push(k);
  return { bars: out, updates, reset: false, replaced: false };
}

/**
 * A trade (price at timeSec) folded into the bars of a `step`-second grid. Pure.
 * -> {bars, index, added}: the trade's bucket is the last bar's -> its close moves and its high/low stretch; the
 * next bucket -> a new bar there (open = high = low = close = price, volume 0, added). Nothing changes (index null)
 * for an earlier bucket (a late trade); a bucket further ahead (the socket came back before the poll: the next
 * answer brings the bars in between, a trade must not skip them); a trade stamped more than max(step,
 * FUTURE_SLACK_SEC) past nowSec (a wrong time); a price that is not a positive number; a bad time; no bars.
 */
export function applyTick(bars, price, timeSec, step, { nowSec = Date.now() / 1000 } = {}) {
  const p = finite(price);
  const t = finite(timeSec);
  const s = finite(step);
  const n = Array.isArray(bars?.t) ? bars.t.length : 0;
  const none = { bars, index: null, added: false };
  if (p === null || p <= 0 || t === null || s === null || s <= 0 || !n) return none;
  if (t > nowSec + Math.max(s, FUTURE_SLACK_SEC)) return none;
  const lastT = bars.t[n - 1];
  const start = Math.floor(t / s) * s;
  if (start < lastT || start > lastT + s) return none;
  const out = Object.fromEntries(KEYS.map((k) => [k, Array.isArray(bars[k]) ? [...bars[k]] : []]));
  if (start === lastT) {
    out.h[n - 1] = Math.max(finite(out.h[n - 1]) ?? p, p);
    out.l[n - 1] = Math.min(finite(out.l[n - 1]) ?? p, p);
    out.c[n - 1] = p;
    return { bars: out, index: n - 1, added: false };
  }
  out.t.push(start);
  out.o.push(p);
  out.h.push(p);
  out.l.push(p);
  out.c.push(p);
  out.v.push(0);
  return { bars: out, index: n, added: true };
}

// ---- labels ---------------------------------------------------------------------------------------------------

/** Coinbase Exchange product of a universe crypto symbol ("BTC-USD" -> "BTC-USD"), or null. */
export function coinbaseProduct(symbol, cls) {
  if (typeof symbol !== "string" || (cls != null && cls !== "crypto")) return null;
  const m = /^([A-Z0-9]{2,10})-USD$/.exec(symbol);
  return m ? `${m[1]}-USD` : null;
}

/** When the last price was traded: "azi, 14:32", or "vineri 11 dec, 23:00" on another day (Bucharest). */
function lastPriceWhen(tSec, nowMs) {
  const at = partsRo(tSec * 1000);
  const today = partsRo(nowMs);
  const same = at && today && at.year === today.year && at.month === today.month && at.day === today.day;
  return same ? `azi, ${timeRo(tSec * 1000)}` : dayTimeRo(tSec * 1000);
}

/**
 * How fresh a price is, honestly. -> {kind, text, when}
 *   "stale": its last trade (t, epoch s) is older than the delay plus STALE_SLACK_SEC: the market is closed or nothing
 *            trades -> "ultimul preț: vineri 11 dec, 23:00" (when: "vineri 11 dec, 23:00", or "azi, 14:32"); an
 *            unknown delay counts as 15 minutes. Never "live", for crypto neither;
 *   "live": crypto (Coinbase's feed on the chart; Yahoo's real-time crypto every minute on the status lines);
 *   "delayed": "întârziere ~N min" from the server's delayed_min, never under a minute (prices come once a minute);
 *              without a delay, "preț cu întârziere".
 * Without t the age is unknown, and only the delay speaks.
 */
export function freshness(cls, delayedMin, { t = null, now = Date.now() } = {}) {
  const d = finite(delayedMin);
  const at = finite(t);
  if (at !== null && now / 1000 - at > (d !== null && d >= 0 ? d : UNKNOWN_DELAY_MIN) * 60 + STALE_SLACK_SEC) {
    const when = lastPriceWhen(at, now);
    return { kind: "stale", text: `ultimul preț: ${when}`, when };
  }
  if (cls === "crypto") return { kind: "live", text: "live", when: null };
  if (d === null || d < 0) return { kind: "delayed", text: "preț cu întârziere", when: null };
  return { kind: "delayed", text: `întârziere ~${Math.max(1, Math.round(d))} min`, when: null };
}

// ---- throttle -------------------------------------------------------------------------------------------------

/**
 * fn at most once per `ms`: a call after a quiet spell runs at once; calls inside the window collapse into one call
 * with the latest arguments at its end. call.cancel() drops a waiting call.
 */
export function createThrottle(fn, ms = TICK_MS, timers = globalThis) {
  const now = timers.now ?? (() => Date.now());
  let last = -Infinity;
  let timer = null;
  let pending = null;
  const run = (args) => {
    last = now();
    fn(...args);
  };
  const call = (...args) => {
    const wait = last + ms - now();
    if (wait <= 0 && timer === null) {
      run(args);
      return;
    }
    pending = args;
    if (timer === null) {
      timer = timers.setTimeout(() => {
        timer = null;
        const a = pending;
        pending = null;
        if (a) run(a);
      }, Math.max(0, wait));
    }
  };
  call.cancel = () => {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
    pending = null;
  };
  return call;
}

// ---- polling ---------------------------------------------------------------------------------------------------

/**
 * Calls load() now (or after firstDelayMs) and then every intervalMs, but only while the page is visible (Page
 * Visibility API): hidden, the timer stops; shown again, it loads at once if a full interval has passed since the
 * last load, else when it does. maxFails failures in a row -> onGiveUp() once, and it stops for good (its
 * visibility listener removed). A success resets the count. Results that arrive after stop() are dropped.
 *   onData(value), onError(error, failsInARow), onGiveUp(error)
 * -> {start(), stop(), state() -> {running, fails, gaveUp}}
 */
export function createPoller({
  load, onData, onError, onGiveUp, intervalMs = POLL_MS, maxFails = MAX_FAILS,
  doc = globalThis.document, timers = globalThis, now = () => Date.now(), firstDelayMs = 0,
} = {}) {
  let timer = null;
  let inflight = false;
  let fails = 0;
  let stopped = true;
  let gaveUp = false;
  let lastStart = -Infinity;
  let seq = 0;
  const visible = () => !doc || doc.visibilityState !== "hidden";
  const clear = () => {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
  };
  const detach = () => {
    clear();
    doc?.removeEventListener?.("visibilitychange", onVisibility);
  };
  const schedule = (ms) => {
    clear();
    if (ms <= 0) tick();
    else timer = timers.setTimeout(() => { timer = null; tick(); }, ms);
  };

  async function tick() {
    if (stopped || gaveUp || inflight || !visible()) return;
    inflight = true;
    lastStart = now();
    const mine = ++seq;
    let value;
    let error;
    let ok = false;
    try {
      value = await load();
      ok = true;
    } catch (e) {
      error = e;
    }
    inflight = false;
    if (stopped || mine !== seq) return;
    if (ok) {
      fails = 0;
      onData?.(value);
    } else {
      fails += 1;
      onError?.(error, fails);
      if (fails >= maxFails) {
        gaveUp = true;
        detach();
        onGiveUp?.(error);
        return;
      }
    }
    if (visible() && !stopped) schedule(intervalMs);
  }

  function onVisibility() {
    if (stopped || gaveUp) return;
    if (!visible()) {
      clear();
      return;
    }
    if (timer === null && !inflight) schedule(lastStart + intervalMs - now());
  }

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      gaveUp = false;
      fails = 0;
      doc?.addEventListener?.("visibilitychange", onVisibility);
      if (visible()) schedule(firstDelayMs);
    },
    stop() {
      stopped = true;
      seq += 1;
      detach();
    },
    state: () => ({ running: !stopped && !gaveUp, fails, gaveUp }),
  };
}

// ---- Coinbase ticker feed --------------------------------------------------------------------------------------

/** A Coinbase time ("2026-12-08T14:58:20.068074Z") in epoch seconds; fractions past milliseconds are cut first. */
function tradeTime(text, fallbackMs) {
  const ms = typeof text === "string" ? Date.parse(text.replace(/(\.\d{3})\d+/, "$1")) : Number.NaN;
  return (Number.isFinite(ms) ? ms : fallbackMs) / 1000;
}

/**
 * The real-time price of one crypto product from Coinbase Exchange's public websocket (ticker channel, no key).
 * onPrice(price, epochSec) at most once per throttleMs (the latest trade wins). onState: "connecting", "live" (a
 * price arrived), "reconnecting" (the connection dropped: retried after backoffMs[0], [1] ... the last step
 * repeating; a price resets the steps), "unsupported" (Coinbase does not list the product, or no WebSocket: no
 * retries), "stopped".
 * -> {start(), stop()}
 */
export function createCoinbaseFeed({
  product, onPrice, onState, WebSocketImpl = globalThis.WebSocket, timers = globalThis, now = () => Date.now(),
  backoffMs = RECONNECT_MS, throttleMs = TICK_MS,
} = {}) {
  let ws = null;
  let attempt = 0;
  let retry = null;
  let active = false;
  let flowing = false;
  // arrow wrappers: a browser refuses window.setTimeout called on another object ("Illegal invocation")
  const clock = { setTimeout: (fn, ms) => timers.setTimeout(fn, ms), clearTimeout: (id) => timers.clearTimeout(id), now };
  const emit = createThrottle((p, t) => onPrice?.(p, t), throttleMs, clock);
  const state = (s) => onState?.(s);
  const drop = () => {
    if (!ws) return;
    const old = ws;
    ws = null;
    old.onopen = old.onmessage = old.onclose = old.onerror = null;
    try { old.close(); } catch { /* already closed */ }
  };

  function connect() {
    retry = null;
    if (!active) return;
    flowing = false;
    state("connecting");
    let sock;
    try {
      sock = new WebSocketImpl(COINBASE_WS);
    } catch {
      scheduleRetry();
      return;
    }
    ws = sock;
    sock.onopen = () => {
      sock.send(JSON.stringify({ type: "subscribe", product_ids: [product], channels: ["ticker"] }));
    };
    sock.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "error") {
        // "Failed to subscribe" / "<product> is not a valid product": retrying would not help
        active = false;
        drop();
        emit.cancel();
        state("unsupported");
        return;
      }
      if (msg.type !== "ticker" || msg.product_id !== product) return;
      const price = Number(msg.price);
      if (!Number.isFinite(price) || price <= 0) return;
      attempt = 0;
      if (!flowing) {
        flowing = true;
        state("live");
      }
      emit(price, tradeTime(msg.time, now()));
    };
    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null;
      scheduleRetry();
    };
    sock.onerror = () => {};     // a close follows
  }

  function scheduleRetry() {
    if (!active || retry !== null) return;
    const wait = backoffMs[Math.min(attempt, backoffMs.length - 1)];
    attempt += 1;
    state("reconnecting");
    retry = timers.setTimeout(connect, wait);
  }

  return {
    start() {
      if (active) return;
      if (typeof WebSocketImpl !== "function") {
        state("unsupported");
        return;
      }
      active = true;
      attempt = 0;
      connect();
    },
    stop() {
      if (!active && !ws && retry === null) return;
      active = false;
      if (retry !== null) timers.clearTimeout(retry);
      retry = null;
      emit.cancel();
      drop();
      state("stopped");
    },
  };
}

// ---- the instrument chart's live timeframes ---------------------------------------------------------------------

/**
 * The live timeframes of the instrument chart (1m / 5m / 15m), without the DOM. start(tf) draws an empty chart, then
 * polls load(tf) (/api/quote) every minute while the page is visible (createPoller): the first answer is drawn, the
 * later ones merged. For a crypto symbol Coinbase's ticker moves the last candle in real time (at most once a
 * second). The feed starts with an answer: back on screen after a minute or more, the catch-up answer comes first, so
 * no trade lands before the bars it would skip; after a shorter spell the bars are current and it resumes at once.
 *   draw(tf, bars | null), update(bars), tick(price, epochSec): the chart
 *   onView(view | null): what the label shows (null hides it): {state: "loading" | "down" | "data", gaveUp, fresh}.
 *     fresh is freshness() of the price shown: "live" only while Coinbase's trades arrive (an unlisted product, or a
 *     feed that is reconnecting, moves with the minute poll: "întârziere ~1 min"); the time of the last price when
 *     nothing trades (a closed market)
 *   onQuote({last, t, ch_pct, delayed_min}): every price, for the status lines
 * -> {start(tf), stop(), retry()}
 */
export function createLiveChart({
  symbol, cls, load, draw, update, tick, onView, onQuote,
  doc = globalThis.document, timers = globalThis, now = () => Date.now(), WebSocketImpl = globalThis.WebSocket,
  intervalMs = POLL_MS,
} = {}) {
  const product = coinbaseProduct(symbol, cls);
  let poller = null;
  let feed = null;
  let feedState = null;          // the Coinbase feed's last state; "unsupported" (an unlisted product) stays
  let tf = null;
  let hasData = false;
  let gaveUp = false;
  let delay = null;
  let prevClose = null;
  let lastT = null;              // when the last price shown was traded (epoch s)
  let lastDataAt = -Infinity;    // when the last answer arrived (ms)

  const view = (state) => onView?.({
    state, gaveUp,
    fresh: state === "data" ? freshness(feedState === "live" ? "crypto" : null, delay, { t: lastT, now: now() }) : null,
  });

  function startFeed() {
    if (!product || feed || gaveUp || feedState === "unsupported" || doc?.visibilityState === "hidden") return;
    feed = createCoinbaseFeed({
      product, WebSocketImpl, timers, now,
      onPrice: (price, t) => {
        tick?.(price, t);
        lastT = Math.floor(t);
        const ch = prevClose ? Math.floor((price / prevClose - 1) * 10000 + 0.5) / 100 : null;
        onQuote?.({ last: price, t: lastT, ch_pct: ch, delayed_min: delay });
      },
      onState: (s) => {
        const wasLive = feedState === "live";
        if (s === "stopped") feedState = feedState === "unsupported" ? feedState : null;
        else feedState = s;
        if (hasData && wasLive !== (feedState === "live")) view("data");
      },
    });
    feed.start();
  }

  function stopFeed() {
    const f = feed;
    feed = null;
    f?.stop();
  }

  function onVisibility() {
    if (doc.visibilityState === "hidden") stopFeed();
    else if (hasData && now() - lastDataAt < intervalMs) startFeed();     // else the catch-up answer starts it
  }

  function stop() {
    poller?.stop();
    poller = null;
    stopFeed();
    doc?.removeEventListener?.("visibilitychange", onVisibility);
    onView?.(null);
  }

  function start(next) {
    stop();
    tf = next;
    hasData = false;
    gaveUp = false;
    delay = null;
    prevClose = null;
    lastT = null;
    lastDataAt = -Infinity;
    draw?.(tf, null);
    view("loading");
    poller = createPoller({
      load: () => load(tf),
      onData: (q) => {
        delay = finite(q?.delayed_min);
        const ch = finite(q?.ch_pct);
        prevClose = ch !== null && ch > -100 && finite(q?.last) !== null ? q.last / (1 + ch / 100) : null;
        lastT = finite(q?.last_t) ?? lastT;
        lastDataAt = now();
        if (hasData) update?.(q);
        else {
          hasData = true;
          draw?.(tf, q);
        }
        if (finite(q?.last) !== null) onQuote?.({ last: q.last, t: finite(q.last_t), ch_pct: ch, delayed_min: delay });
        view("data");
        startFeed();
      },
      onError: () => {
        if (!hasData) view("down");
      },
      onGiveUp: () => {
        gaveUp = true;
        stopFeed();
        view("down");
      },
      doc, timers, now, intervalMs,
    });
    doc?.addEventListener?.("visibilitychange", onVisibility);
    poller.start();
  }

  return { start, stop, retry: () => { if (tf) start(tf); } };
}

// ---- quote store (/api/quotes) -----------------------------------------------------------------------------------

const QUOTES = new Map();

/** Keep {symbol: {last, t, ch_pct, delayed_min}} from /api/quotes (or the chart), stamped with their arrival. */
export function rememberQuotes(map, at = Date.now()) {
  if (!map || typeof map !== "object") return;
  for (const [symbol, q] of Object.entries(map)) {
    const last = finite(q?.last);
    if (last === null || last <= 0) continue;
    QUOTES.set(symbol, { last, t: finite(q.t), ch_pct: finite(q.ch_pct), delayed_min: finite(q.delayed_min), at });
  }
}

/** The symbol's live quote, or null when there is none younger than two polls. */
export function quoteOf(symbol, now = Date.now()) {
  const q = QUOTES.get(symbol);
  return q && now - q.at <= QUOTE_MAX_AGE_MS && now >= q.at ? { ...q } : null;
}

/** Forget every quote (tests). */
export function forgetQuotes() {
  QUOTES.clear();
}

/**
 * Poll /api/quotes for `symbols` (20 per request) every minute while the page is visible, remember the answers and
 * call onUpdate(); stops with `signal` (the view's) or stop(). When every symbol was quoted moments ago (another view),
 * the first request waits for the rest of that minute.
 */
export function watchQuotes(symbols, {
  signal, onUpdate, load = (list) => api.getQuotes(list), doc = globalThis.document, timers = globalThis,
  now = () => Date.now(), intervalMs = POLL_MS,
} = {}) {
  const list = [...new Set((Array.isArray(symbols) ? symbols : []).filter((s) => typeof s === "string" && s))];
  if (!list.length || signal?.aborted) return { stop() {} };
  const chunks = [];
  for (let i = 0; i < list.length; i += MAX_QUOTES) chunks.push(list.slice(i, i + MAX_QUOTES));
  const t0 = now();
  const ages = list.map((s) => QUOTES.get(s)?.at ?? -Infinity);
  const oldest = Math.min(...ages);
  const firstDelayMs = Number.isFinite(oldest) && t0 - oldest < intervalMs ? intervalMs - (t0 - oldest) : 0;
  const poller = createPoller({
    load: async () => {
      const out = {};
      for (const chunk of chunks) Object.assign(out, await load(chunk));
      return out;
    },
    onData: (data) => {
      rememberQuotes(data, now());
      onUpdate?.();
    },
    onGiveUp: () => onUpdate?.(),
    intervalMs, doc, timers, now, firstDelayMs,
  });
  poller.start();
  signal?.addEventListener?.("abort", () => poller.stop(), { once: true });
  return { stop: () => poller.stop() };
}

// ---- slots in the views ----------------------------------------------------------------------------------------

const SLOT_RENDER = new WeakMap();

/**
 * A placeholder for a live status line: render(el) fills it now (from the quotes already known) and again on every
 * refreshLive(root). The element is hidden while render leaves it empty. tag: "p" in cards, "span" inside a row.
 */
export function liveSlot(symbol, render, { tag = "p" } = {}) {
  ensureLiveStyles();
  const el = h(tag, { class: "live-st", "data-live": symbol, hidden: true });
  SLOT_RENDER.set(el, render);
  try {
    render(el);
  } catch (e) {
    console.error(e);
  }
  return el;
}

// planStatus code -> the line's tone
const STATUS_TONE = {
  stop: "down", exit: "down", invalid: "down", t1: "up", t2: "up", entry: "up",
  near_stop: "warn", no_stop: "warn", late: "warn", in_play: "flat", above: "flat",
};

/** "Poziția ta: " + the status text with a small first letter ("Poziția ta: a atins ținta 1 …"). */
export function statusText(status, prefix = "") {
  const text = status?.text_ro ?? "";
  return prefix && text ? prefix + text[0].toLowerCase() + text.slice(1) : text;
}

/**
 * Fill a live slot: "● LIVE  $131,00  +0,1%  întârziere ~1 min" and, under it, the status text of planStatus().
 * Without a live quote the slot is emptied and hidden. fmt(price) writes the price with its currency. subject:
 * "Poziția ta" where a plan or idea card speaks about the owner's position. compact: one quiet line for list rows
 * (Azi's positions), without the box. For crypto the tag already says "live": no second label.
 * A price that does not move now (its last trade is older than its delay allows: a closed market) is never "live":
 * "ULTIMUL PREȚ  $138,40  +0,5%  vineri 11 dec, 23:00", with a still dot, and the status reads at that price
 * („La ultimul preț: …”, „Poziția ta, la ultimul preț: …”). now: the clock (tests).
 */
export function fillLiveStatus(el, { quote, status = null, cls, fmt = (x) => String(x), compact = false, subject = "", now = Date.now() }) {
  if (!quote) {
    el.hidden = true;
    mount(el);
    return;
  }
  const t = status ? STATUS_TONE[status.code] ?? "flat" : "flat";
  const fresh = freshness(cls, quote.delayed_min, { t: quote.t, now });
  const stale = fresh.kind === "stale";
  let lead = subject ? `${subject}: ` : "";
  if (stale) lead = subject ? `${subject}, la ultimul preț: ` : "La ultimul preț: ";
  el.hidden = false;
  el.className = ["live-st", `is-${t}`, stale && "is-stale", compact && "compact"].filter(Boolean).join(" ");
  mount(el,
    h("span", { class: "live-tag" },
      h("span", { class: stale ? "dot" : ["dot", "live", fresh.kind === "live" ? "up" : "accent"], "aria-hidden": "true" }),
      stale ? "ultimul preț" : "live"),
    h("span", { class: "live-px num" }, fmt(quote.last)),
    quote.ch_pct != null ? h("span", { class: ["live-ch", "num", tone(quote.ch_pct)] }, pct(quote.ch_pct)) : null,
    fresh.kind === "live" ? null : h("span", { class: "live-fresh" }, stale ? fresh.when : fresh.text),
    status ? h("span", { class: "live-text" }, statusText(status, lead)) : null);
}

// The live lines' CSS, injected once (the views' own stylesheets stay untouched; M2 T9 moves it into styles.css).
const LIVE_CSS = `
/* ===== M3 T10a: live prices ===== */
.live-st { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin: 0; padding: 8px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--panel-2); font-size: 13px; line-height: 1.45; color: var(--text); }
.live-st[hidden] { display: none; }
.live-tag { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.live-px { font-weight: 700; color: var(--strong); font-variant-numeric: tabular-nums; }
.live-ch { font-size: 12px; font-weight: 650; font-variant-numeric: tabular-nums; }
.live-ch.up { color: var(--up); }
.live-ch.down { color: var(--down-text); }
.live-ch.flat { color: var(--muted); }
.live-fresh { font-size: 12px; color: var(--muted); }
.live-text { flex: 1 0 100%; font-weight: 600; color: var(--strong); }
.live-st.is-down { border-color: rgba(239, 83, 80, .45); }
.live-st.is-down .live-text { color: var(--down-text); }
.live-st.is-up { border-color: rgba(38, 166, 154, .4); }
.live-st.is-up .live-text { color: var(--up); }
.live-st.is-warn { border-color: rgba(245, 166, 35, .45); }
.live-st.is-warn .live-text { color: var(--warn); }
.inst-plan > .live-st { margin-bottom: 14px; }
@media (min-width: 900px) { .inst-side > .live-st { order: -1; } }
.live-st.compact { display: flex; margin-top: 4px; padding: 0; border: 0; background: none; gap: 2px 8px; font-size: 12px; }
.live-st.compact .live-text { font-weight: 600; }
.chart-live { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; min-height: 24px; font-size: 13px; line-height: 1.45; color: var(--muted); }
.chart-live[hidden] { display: none; }
.chart-live-fresh { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; color: var(--strong); }
.chart-live-down { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; color: var(--warn); }
.chart-live .btn { min-height: 32px; }
@media (max-width: 899.98px) {
  .chart-live { padding-inline: var(--gutter); }
  .chart-live .btn { min-height: 44px; }
}
`;

/** Inject LIVE_CSS once (browser only). */
export function ensureLiveStyles() {
  if (typeof document === "undefined" || document.getElementById("live-styles")) return;
  document.head.append(h("style", { id: "live-styles" }, LIVE_CSS));
}

/** Fill every live slot inside root again (new quotes arrived). */
export function refreshLive(root) {
  for (const el of root?.querySelectorAll?.("[data-live]") ?? []) {
    try {
      SLOT_RENDER.get(el)?.(el);
    } catch (e) {
      console.error(e);
    }
  }
}


// ---- provisional verdicts (live analysis, Level 3) -----------------------------------------------------------------

// The radar (every 15 minutes) writes prov[symbol] = {v, sc, cf, hl, t} for the symbols that trade, from the nightly
// statistics on today's forming bar, and drops an entry 45 minutes after it last computed it. Shown only while its time t
// is this recent: a bundle that stopped being renewed, or last night's, says nothing.
export const PROV_FRESH_MS = 90 * 60_000;
export const PROV_SYNC_MS = 60_000;
const PROV_FUTURE_MS = FUTURE_SLACK_SEC * 1000;
const PROV_NAME = Object.freeze({ B: "CUMPĂRĂ", W: "AȘTEAPTĂ", S: "VINDE" });

/**
 * The provisional verdict of `symbol` from the live bundle -> {code: "B"|"W"|"S", verdict: "CUMPĂRĂ"|…, score, confidence,
 * headline, t (ms)} or null: without an entry for the symbol, with a verdict that is not B/W/S or a score that is not a
 * number, and when t (ISO) is not from the current session (older than PROV_FRESH_MS, or ahead of the clock).
 */
export function provisionalFor(live, symbol, { now = Date.now() } = {}) {
  const prov = live?.prov;
  const p = prov && typeof prov === "object" && Object.hasOwn(prov, symbol) ? prov[symbol] : null;
  if (!p || typeof p !== "object") return null;
  const verdict = Object.hasOwn(PROV_NAME, p.v) ? PROV_NAME[p.v] : null;
  const score = finite(p.sc);
  const t = typeof p.t === "string" ? Date.parse(p.t) : NaN;
  if (!verdict || score === null || !Number.isFinite(t)) return null;
  if (now - t > PROV_FRESH_MS || t - now > PROV_FUTURE_MS) return null;
  return {
    code: p.v, verdict, score: Math.round(score), t,
    confidence: typeof p.cf === "string" ? p.cf : "", headline: typeof p.hl === "string" ? p.hl : "",
  };
}

/** "Acum, provizoriu: VINDE · scor 31 · se confirmă la închidere" (provisionalFor's answer). */
export const provisionalText = (p) => `Acum, provizoriu: ${p.verdict} · scor ${p.score} · se confirmă la închidere`;
