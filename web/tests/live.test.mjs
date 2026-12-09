// web/lib/live.js (M3 T10a): merging polled bars into the chart, folding crypto ticks into the last candle, the
// Coinbase product of a symbol, the freshness label, the one-per-second throttle, polling only while the page is
// visible (and giving up after 3 failures), the Coinbase ticker feed with reconnect backoff, and the quote store.
// Everything runs on fake timers, a fake document and a fake WebSocket: no network, no browser.
import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import {
  LIVE_TFS, TF_STEP, POLL_MS, MAX_FAILS, MAX_QUOTES, MAX_LIVE_BARS, COINBASE_WS, TICK_MS, RECONNECT_MS, XSTATION_NOTE,
  LIVE_DOWN, STALE_SLACK_SEC, FUTURE_SLACK_SEC, isLiveTf, mergeBars, applyTick, coinbaseProduct, freshness, statusText,
  createThrottle, createPoller, createCoinbaseFeed, createLiveChart, rememberQuotes, quoteOf, forgetQuotes, watchQuotes,
  fillLiveStatus, provisionalFor, provisionalText, PROV_FRESH_MS, PROV_SYNC_MS,
} from "../lib/live.js";
import { installFakeDom } from "./fakedom.mjs";

// Tuesday 8 December 2026, 17:00 in Bucharest; Saturday 12 December 12:00, with NVDA's last trade at Friday's close
const NOW = Date.parse("2026-12-08T15:00:00Z");
const SATURDAY = Date.parse("2026-12-12T10:00:00Z");
const FRIDAY_CLOSE = Date.parse("2026-12-11T21:00:00Z") / 1000;

// ---- fakes ------------------------------------------------------------------------------------------------

/** Timers on a virtual clock: advance(ms) runs what falls due, in time order. */
function fakeTimers(start = 1_000_000) {
  let now = start;
  let seq = 0;
  const due = new Map();
  return {
    now: () => now,
    setTimeout(fn, ms = 0) {
      const id = ++seq;
      due.set(id, { at: now + Math.max(0, ms), fn });
      return id;
    },
    clearTimeout(id) { due.delete(id); },
    pending: () => due.size,
    nextIn: () => (due.size ? Math.min(...[...due.values()].map((d) => d.at)) - now : null),
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...due.entries()].sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!next || next[1].at > end) break;
        due.delete(next[0]);
        now = next[1].at;
        next[1].fn();
        await flush();
      }
      now = end;
      await flush();
    },
  };
}

const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };

function fakeDoc(state = "visible") {
  const listeners = new Set();
  return {
    visibilityState: state,
    listeners,
    addEventListener(type, fn) { if (type === "visibilitychange") listeners.add(fn); },
    removeEventListener(type, fn) { if (type === "visibilitychange") listeners.delete(fn); },
    async set(next) {
      this.visibilityState = next;
      for (const fn of [...listeners]) fn();
      await flush();
    },
  };
}

class FakeSocket {
  static all = [];
  constructor(url) {
    this.url = url;
    this.sent = [];
    this.closed = false;
    FakeSocket.all.push(this);
  }
  send(text) { this.sent.push(JSON.parse(text)); }
  close() {
    if (this.closed) return;
    this.closed = true;
    this.onclose?.({ code: 1000 });
  }
  // server side
  open() { this.onopen?.({}); }
  message(obj) { this.onmessage?.({ data: typeof obj === "string" ? obj : JSON.stringify(obj) }); }
  drop() {
    this.closed = true;
    this.onclose?.({ code: 1006 });
  }
}

const bars = (t, c, extra = {}) => ({
  t, o: extra.o ?? c, h: extra.h ?? c.map((x) => x + 1), l: extra.l ?? c.map((x) => x - 1), c, v: extra.v ?? c.map(() => 10),
});
const ticker = (price, time = "2026-12-08T14:58:20.068074Z", product = "BTC-USD") => ({
  type: "ticker", product_id: product, price: String(price), time, side: "buy", last_size: "0.01",
});

// ---- constants ----------------------------------------------------------------------------------------------

test("constants: three live timeframes polled every minute, 3 failures, 20 quotes, Coinbase's feed", () => {
  assert.deepEqual([...LIVE_TFS], ["1m", "5m", "15m"]);
  assert.deepEqual({ ...TF_STEP }, { "1m": 60, "5m": 300, "15m": 900 });
  assert.equal(POLL_MS, 60_000);
  assert.equal(MAX_FAILS, 3);
  assert.equal(MAX_QUOTES, 20);
  assert.ok(MAX_LIVE_BARS >= 400);
  assert.equal(COINBASE_WS, "wss://ws-feed.exchange.coinbase.com");
  assert.equal(TICK_MS, 1000);
  assert.ok(RECONNECT_MS.length >= 3 && RECONNECT_MS.every((ms, i) => i === 0 || ms >= RECONNECT_MS[i - 1]));
  assert.equal(XSTATION_NOTE, "Prețul exact pentru ordin îl vezi în xStation.");
  assert.equal(LIVE_DOWN, "Prețul live nu e disponibil acum");
  assert.equal(STALE_SLACK_SEC, 300);
  assert.equal(FUTURE_SLACK_SEC, 300);
  assert.ok(isLiveTf("1m") && isLiveTf("15m") && !isLiveTf("D") && !isLiveTf("W") && !isLiveTf("1h") && !isLiveTf(undefined));
});

// ---- mergeBars ---------------------------------------------------------------------------------------------------

test("mergeBars: nothing on screen yet -> draw everything", () => {
  const next = bars([60, 120], [1, 2]);
  const r = mergeBars(null, next);
  assert.equal(r.reset, true);
  assert.equal(r.replaced, true, "a new picture: the view starts at the latest bars");
  assert.deepEqual(r.bars, next);
  assert.notEqual(r.bars.t, next.t, "a copy, never the input");
});

test("mergeBars: the same window with a moved last candle -> only that candle is updated", () => {
  const cur = bars([60, 120, 180], [1, 2, 3]);
  const next = bars([60, 120, 180], [1, 2, 3.5], { o: [1, 2, 3], h: [2, 3, 4], l: [0, 1, 2.5], v: [10, 10, 25] });
  const r = mergeBars(cur, next);
  assert.equal(r.reset, false);
  assert.equal(r.replaced, false);
  assert.deepEqual(r.updates, [2]);
  assert.deepEqual(r.bars, { t: [60, 120, 180], o: [1, 2, 3], h: [2, 3, 4], l: [0, 1, 2.5], c: [1, 2, 3.5], v: [10, 10, 25] });
});

test("mergeBars: new candles are appended after the updated last one", () => {
  const cur = bars([60, 120, 180], [1, 2, 3]);
  const next = bars([120, 180, 240, 300], [2, 3.2, 4, 5]);           // the server's window moved on
  const r = mergeBars(cur, next);
  assert.equal(r.reset, false);
  assert.deepEqual(r.updates, [2, 3, 4]);
  assert.deepEqual(r.bars.t, [60, 120, 180, 240, 300]);
  assert.deepEqual(r.bars.c, [1, 2, 3.2, 4, 5]);
});

test("mergeBars: an unchanged answer updates nothing", () => {
  const cur = bars([60, 120], [1, 2]);
  const r = mergeBars(cur, bars([60, 120], [1, 2]));
  assert.deepEqual([r.reset, r.updates], [false, []]);
  assert.deepEqual(r.bars, cur);
});

test("mergeBars: an older answer (it ends before the chart) changes nothing", () => {
  const cur = bars([60, 120, 180], [1, 2, 3]);
  const r = mergeBars(cur, bars([0, 60, 120], [0, 1, 9]));
  assert.deepEqual([r.reset, r.updates], [false, []]);
  assert.deepEqual(r.bars, cur);
});

test("mergeBars: a gap (the page slept) or another grid -> everything is redrawn", () => {
  const cur = bars([60, 120, 180], [1, 2, 3]);
  const gap = mergeBars(cur, bars([3600, 3660], [7, 8]));
  assert.equal(gap.reset, true);
  assert.equal(gap.replaced, true);
  assert.deepEqual(gap.bars.t, [3600, 3660]);
  const grid = mergeBars(cur, bars([90, 150, 210], [1, 2, 3]));
  assert.equal(grid.reset, true);
  assert.equal(grid.replaced, true);
  assert.deepEqual(grid.bars.t, [90, 150, 210]);
});

test("mergeBars: a hole on the chart (a trade opened a later bar first) is filled: every polled time stays", () => {
  const cur = bars([60, 120, 300], [1, 2, 5]);                       // 180 and 240 missing
  const r = mergeBars(cur, bars([60, 120, 180, 240, 300, 360], [1, 2, 3, 4, 5.5, 6]));
  assert.equal(r.reset, true, "a bar before the last one cannot be inserted in place: redrawn");
  assert.equal(r.replaced, false, "the owner's view is kept");
  assert.deepEqual(r.bars.t, [60, 120, 180, 240, 300, 360]);
  assert.deepEqual(r.bars.c, [1, 2, 3, 4, 5.5, 6]);
});

test("mergeBars: an answer that ends before a trade-made last bar still brings the bars the chart lacks", () => {
  const cur = bars([60, 120, 240], [1, 2, 4]);                       // 240 opened by a trade; 180 never arrived
  const r = mergeBars(cur, bars([60, 120, 180], [1, 2, 3]));
  assert.equal(r.reset, true);
  assert.equal(r.replaced, false);
  assert.deepEqual(r.bars.t, [60, 120, 180, 240]);
  assert.deepEqual(r.bars.c, [1, 2, 3, 4], "the trade-made bar after the answer stays");
  // older bars the chart never had are not added in front (only holes are filled)
  const older = mergeBars(cur, bars([0, 60, 120, 180], [0, 1, 2, 3]));
  assert.deepEqual(older.bars.t, [60, 120, 180, 240]);
});

test("mergeBars: past the cap the oldest bars go down to 80% of it: one redraw every few hours, the view kept", () => {
  const cur = bars([60, 120, 180, 240, 300], [1, 2, 3, 4, 5]);
  const r = mergeBars(cur, bars([300, 360], [5, 6]), { max: 5 });
  assert.equal(r.reset, true);
  assert.equal(r.replaced, false, "the owner's view is kept");
  assert.deepEqual(r.bars.t, [180, 240, 300, 360]);                  // 6 bars > 5: the 4 most recent
  const next = mergeBars(r.bars, bars([360, 420], [6.5, 7]), { max: 5 });
  assert.equal(next.reset, false, "back under the cap: updated in place, no redraw");
  assert.deepEqual(next.updates, [3, 4]);
  assert.deepEqual(mergeBars(cur, bars([300, 360], [5, 6]), { max: 5, keep: 3 }).bars.t, [240, 300, 360]);
});

test("mergeBars: a bar stamped in the future (a wrong clock upstream) leaves the chart with the next answer", () => {
  const now = 1_796_742_000;
  const cur = bars([now - 120, now - 60, now + 86_400], [1, 2, 99]);   // a day ahead: every later poll looked older
  const r = mergeBars(cur, bars([now - 60, now], [2, 3]), { nowSec: now + 10 });
  assert.equal(r.reset, true);
  assert.equal(r.replaced, false);
  assert.deepEqual(r.bars.t, [now - 120, now - 60, now]);
  assert.deepEqual(r.bars.c, [1, 2, 3]);
  // an answer's own bar from the future never reaches the chart
  const s = mergeBars(bars([now - 60], [2]), bars([now - 60, now, now + 3600], [2, 3, 9]), { nowSec: now + 10 });
  assert.deepEqual(s.bars.t, [now - 60, now]);
  // a bar a little ahead of a slow device clock is no wrong time
  const ok = mergeBars(bars([now - 60], [2]), bars([now - 60, now], [2, 3]), { nowSec: now - FUTURE_SLACK_SEC });
  assert.deepEqual([ok.reset, ok.updates], [false, [1]]);
});

test("mergeBars: inputs are never changed; malformed bars are cleaned", () => {
  const cur = bars([60, 120, 180], [1, 2, 3]);
  const next = { t: [180, null, 240, 240, "x"], o: [3, 1, 4, 4.1, 1], h: [4, 1, 5, 5.1, 1], l: [2, 1, 3, 3.1, 1], c: [3.3, 1, 4, 4.2, 1], v: [1, 1, 1, 2, 1] };
  const before = [structuredClone(cur), structuredClone(next)];
  const r = mergeBars(cur, next);
  assert.deepEqual([cur, next], before);
  assert.deepEqual(r.bars.t, [60, 120, 180, 240]);
  assert.deepEqual(r.bars.c, [1, 2, 3.3, 4.2]);                       // a duplicate time: the last copy wins
  for (const bad of [undefined, null, 7, {}, { t: "x" }, { t: [1], c: ["y"] }]) {
    assert.doesNotThrow(() => mergeBars(bad, bad));
    assert.deepEqual(mergeBars(cur, bad).bars, cur);
  }
});

// ---- applyTick ---------------------------------------------------------------------------------------------------

test("applyTick: a trade inside the last candle moves its close and stretches its range", () => {
  const cur = bars([120, 180], [2, 3], { h: [3, 3.5], l: [1, 2.5] });
  const up = applyTick(cur, 4, 200, 60);
  assert.deepEqual([up.index, up.added], [1, false]);
  assert.deepEqual([up.bars.h[1], up.bars.l[1], up.bars.c[1], up.bars.o[1]], [4, 2.5, 4, 3]);
  const down = applyTick(up.bars, 2, 239.9, 60);
  assert.deepEqual([down.bars.h[1], down.bars.l[1], down.bars.c[1]], [4, 2, 2]);
  assert.deepEqual(cur.c, [2, 3], "input untouched");
});

test("applyTick: a trade in the next bucket opens a new candle on the grid", () => {
  const cur = bars([120, 180], [2, 3]);
  const r = applyTick(cur, 3.7, 251, 60);
  assert.deepEqual([r.index, r.added], [2, true]);
  assert.deepEqual(r.bars.t, [120, 180, 240]);
  assert.deepEqual([r.bars.o[2], r.bars.h[2], r.bars.l[2], r.bars.c[2], r.bars.v[2]], [3.7, 3.7, 3.7, 3.7, 0]);
  assert.deepEqual(applyTick(cur, 3.7, 1000, 900).bars.t, [120, 180, 900]);
});

test("applyTick: a trade two buckets or more past the last bar waits for the next poll (never a hole)", () => {
  const cur = bars([120, 180], [2, 3]);
  for (const t of [300, 311, 180 + 120 * 60]) {
    assert.deepEqual(applyTick(cur, 3.7, t, 60), { bars: cur, index: null, added: false }, String(t));
  }
});

test("applyTick: a trade stamped past the clock (a wrong time) is ignored, even in the next bucket", () => {
  const cur = bars([900], [1]);
  assert.equal(applyTick(cur, 2, 1850, 900, { nowSec: 900 }).index, null, "16 minutes ahead of the clock");
  assert.equal(applyTick(cur, 2, 1850, 900, { nowSec: 1500 }).index, 1, "on time: the next 15 minutes open");
  assert.equal(applyTick(bars([60], [1]), 2, 130, 60, { nowSec: 130 - FUTURE_SLACK_SEC }).index, 1, "a slow device clock is no wrong time");
});

test("applyTick: late trades, bad prices and empty charts change nothing", () => {
  const cur = bars([120, 180], [2, 3]);
  for (const [price, t] of [[4, 100], [0, 200], [-1, 200], [Number.NaN, 200], ["4", 200], [4, Number.NaN], [4, null]]) {
    const r = applyTick(cur, price, t, 60);
    assert.deepEqual([r.index, r.added, r.bars], [null, false, cur], `${price} @ ${t}`);
  }
  assert.equal(applyTick(bars([], []), 4, 200, 60).index, null);
  assert.equal(applyTick(null, 4, 200, 60).index, null);
  assert.equal(applyTick(cur, 4, 200, 0).index, null);
});

// ---- Coinbase product, freshness ---------------------------------------------------------------------------------

test("coinbaseProduct: <BASE>-USD from the universe's crypto symbols, nothing else", () => {
  assert.equal(coinbaseProduct("BTC-USD", "crypto"), "BTC-USD");
  assert.equal(coinbaseProduct("ETH-USD"), "ETH-USD");
  assert.equal(coinbaseProduct("RENDER-USD", "crypto"), "RENDER-USD");
  for (const [s, cls] of [["NVDA", "stock_us"], ["BRK-B", "stock_us"], ["EURUSD=X", "forex"], ["DX-Y.NYB", "index"],
    ["BTC-USD", "stock_us"], ["btc-usd", "crypto"], ["BTC-EUR", "crypto"], ["-USD", "crypto"], ["B-USD", "crypto"],
    ["BTC-USDT", "crypto"], [null, "crypto"], [42, "crypto"], ["BTC-USD\n", "crypto"]]) {
    assert.equal(coinbaseProduct(s, cls), null, `${s} ${cls}`);
  }
});

test("freshness: live for crypto, otherwise the delay in minutes (never under a minute: prices come every minute)", () => {
  const f = (cls, d, age = 30) => freshness(cls, d, { t: NOW / 1000 - age, now: NOW });
  assert.deepEqual(f("crypto", 0), { kind: "live", text: "live", when: null });
  assert.equal(f("crypto", 15).text, "live");
  assert.deepEqual(f("stock_us", 0), { kind: "delayed", text: "întârziere ~1 min", when: null });
  assert.equal(f("stock_eu", 15, 15 * 60).text, "întârziere ~15 min");
  assert.equal(f("commodity", 10).text, "întârziere ~10 min");
  assert.equal(f("stock_eu", 14.6).text, "întârziere ~15 min");
  assert.equal(f("stock_eu", null).text, "preț cu întârziere");
  assert.equal(f("stock_eu", -3).text, "preț cu întârziere");
  // without the time of the last trade only the delay speaks
  assert.equal(freshness("stock_us", 0, { now: NOW }).text, "întârziere ~1 min");
  assert.equal(freshness("crypto", 0).kind, "live");
});

test("freshness: a last trade older than its delay plus 5 minutes is the last price, never live (a closed market)", () => {
  // Saturday noon: NVDA's last trade was Friday's close (23:00 in Bucharest)
  assert.deepEqual(freshness("stock_us", 0, { t: FRIDAY_CLOSE, now: SATURDAY }),
    { kind: "stale", text: "ultimul preț: vineri 11 dec, 23:00", when: "vineri 11 dec, 23:00" });
  assert.equal(freshness("crypto", 0, { t: FRIDAY_CLOSE, now: SATURDAY }).kind, "stale", "a crypto price that stopped too");
  // the limit is the delay plus five minutes (the server's cache, the poll and some clock drift)
  const at = (cls, d, age) => freshness(cls, d, { t: NOW / 1000 - age, now: NOW }).kind;
  assert.equal(at("stock_us", 0, STALE_SLACK_SEC), "delayed");
  assert.equal(at("stock_us", 0, STALE_SLACK_SEC + 1), "stale");
  assert.equal(at("stock_eu", 15, 15 * 60 + STALE_SLACK_SEC), "delayed");
  assert.equal(at("stock_eu", 15, 15 * 60 + STALE_SLACK_SEC + 1), "stale");
  assert.equal(at("stock_eu", null, 15 * 60), "delayed", "an unknown delay counts as the usual 15 minutes");
  assert.equal(at("stock_us", 0, -120), "delayed", "a time a little ahead of the device clock is not old");
  // earlier the same day: "azi, 14:32"
  assert.equal(freshness("stock_ro", 15, { t: Date.parse("2026-12-08T12:32:00Z") / 1000, now: NOW }).text, "ultimul preț: azi, 14:32");
});

test("fillLiveStatus: a live quote -> the LIVE tag, the price, its change, its delay and the status", () => {
  const dom = installFakeDom();
  try {
    const el = globalThis.document.createElement("p");
    const status = { code: "entry", severity: "important", text_ro: "A intrat în zona de cumpărare: la sau sub intrarea din plan (138,40)." };
    fillLiveStatus(el, { quote: { last: 138.2, t: NOW / 1000 - 40, ch_pct: 0.5, delayed_min: 0 }, status, cls: "stock_us", fmt: (x) => `$${x}`, now: NOW });
    assert.equal(el.hidden, false);
    assert.equal(el.querySelector(".live-tag").textContent, "live");
    assert.deepEqual(el.querySelector(".live-tag").querySelector(".dot").classes, ["dot", "live", "accent"]);
    assert.equal(el.querySelector(".live-px").textContent, "$138.2");
    assert.equal(el.querySelector(".live-fresh").textContent, "întârziere ~1 min");
    assert.equal(el.querySelector(".live-text").textContent, status.text_ro);
    assert.deepEqual(el.classes, ["live-st", "is-up"]);
    fillLiveStatus(el, { quote: { last: 138.2, t: NOW / 1000 - 40, ch_pct: 0.5, delayed_min: 0 }, status, cls: "stock_us", subject: "Poziția ta", now: NOW });
    assert.equal(el.querySelector(".live-text").textContent, "Poziția ta: a intrat în zona de cumpărare: la sau sub intrarea din plan (138,40).");
    fillLiveStatus(el, { quote: null, status, cls: "stock_us" });
    assert.equal(el.hidden, true);
    assert.equal(el.textContent, "");
  } finally {
    dom.restore();
  }
});

test("fillLiveStatus: a price from a closed market is the last price, with its time; never live, never a delay", () => {
  const dom = installFakeDom();
  try {
    const el = globalThis.document.createElement("p");
    // Saturday: NVDA at Friday's close, which is the plan's entry
    const status = { code: "entry", severity: "important", text_ro: "A intrat în zona de cumpărare: la sau sub intrarea din plan (138,40)." };
    const quote = { last: 138.4, t: FRIDAY_CLOSE, ch_pct: 0.5, delayed_min: 0 };
    fillLiveStatus(el, { quote, status, cls: "stock_us", fmt: (x) => `$${x}`, now: SATURDAY });
    assert.doesNotMatch(el.textContent, /live|întârziere/i);
    assert.equal(el.querySelector(".live-tag").textContent, "ultimul preț");
    assert.deepEqual(el.querySelector(".live-tag").querySelector(".dot").classes, ["dot"], "a still dot: nothing moves");
    assert.equal(el.querySelector(".live-fresh").textContent, "vineri 11 dec, 23:00");
    assert.equal(el.querySelector(".live-text").textContent,
      "La ultimul preț: a intrat în zona de cumpărare: la sau sub intrarea din plan (138,40).");
    assert.ok(el.classes.includes("is-stale"));
    fillLiveStatus(el, { quote, status, cls: "stock_us", subject: "Poziția ta", now: SATURDAY });
    assert.equal(el.querySelector(".live-text").textContent,
      "Poziția ta, la ultimul preț: a intrat în zona de cumpărare: la sau sub intrarea din plan (138,40).");
    // a crypto price that stopped is no "live" either
    fillLiveStatus(el, { quote: { ...quote, last: 46000 }, cls: "crypto", now: SATURDAY });
    assert.equal(el.querySelector(".live-tag").textContent, "ultimul preț");
    assert.equal(el.querySelector(".live-text"), null);
  } finally {
    dom.restore();
  }
});

test("statusText: a plan or idea card that speaks about the owner's position says so", () => {
  const s = { code: "t1", severity: "important", text_ro: "A atins ținta 1 (137,00): vinde jumătate." };
  assert.equal(statusText(s), "A atins ținta 1 (137,00): vinde jumătate.");
  assert.equal(statusText(s, "Poziția ta: "), "Poziția ta: a atins ținta 1 (137,00): vinde jumătate.");
  assert.equal(statusText({ text_ro: "Sub stop-ul de la 96,00: ieșire." }, "Poziția ta: "), "Poziția ta: sub stop-ul de la 96,00: ieșire.");
  assert.equal(statusText(null, "Poziția ta: "), "");
  assert.equal(statusText({ text_ro: "" }, "Poziția ta: "), "");
});

// ---- createThrottle --------------------------------------------------------------------------------------------

test("throttle: the first call at once, then at most one per second with the latest arguments", async () => {
  const clock = fakeTimers();
  const seen = [];
  const call = createThrottle((x) => seen.push([x, clock.now()]), 1000, clock);
  call(1);
  call(2);
  call(3);
  assert.deepEqual(seen, [[1, 1_000_000]]);
  await clock.advance(999);
  assert.equal(seen.length, 1);
  await clock.advance(1);
  assert.deepEqual(seen, [[1, 1_000_000], [3, 1_001_000]]);
  await clock.advance(5000);
  assert.equal(seen.length, 2, "nothing more without new calls");
  call(4);
  assert.deepEqual(seen.at(-1), [4, 1_006_000], "a call after a quiet second runs at once");
  call(5);
  call.cancel();
  await clock.advance(2000);
  assert.equal(seen.length, 3, "cancel drops the waiting call");
});

// ---- createPoller -------------------------------------------------------------------------------------------------

function poller(opts = {}) {
  const clock = fakeTimers();
  const doc = opts.doc ?? fakeDoc();
  const calls = [];
  const got = [];
  const errors = [];
  let gaveUp = 0;
  let answer = opts.answer ?? ((n) => ({ n }));
  const p = createPoller({
    load: async () => {
      calls.push(clock.now());
      const out = answer(calls.length);
      if (out instanceof Error) throw out;
      return out;
    },
    onData: (d) => got.push(d),
    onError: (e, fails) => errors.push([e.message, fails]),
    onGiveUp: () => { gaveUp += 1; },
    doc, timers: clock, now: clock.now, firstDelayMs: opts.firstDelayMs ?? 0,
  });
  return { p, clock, doc, calls, got, errors, setAnswer: (f) => { answer = f; }, gaveUp: () => gaveUp };
}

test("poller: loads at once, then every 60 s while the page is visible", async () => {
  const s = poller();
  s.p.start();
  await s.clock.advance(0);
  assert.deepEqual(s.calls, [1_000_000]);
  await s.clock.advance(59_999);
  assert.equal(s.calls.length, 1);
  await s.clock.advance(1);
  await s.clock.advance(60_000);
  assert.deepEqual(s.calls, [1_000_000, 1_060_000, 1_120_000]);
  assert.deepEqual(s.got.map((d) => d.n), [1, 2, 3]);
});

test("poller: nothing while hidden; back on screen it loads at once when a minute has passed", async () => {
  const s = poller();
  s.p.start();
  await s.clock.advance(0);
  await s.doc.set("hidden");
  await s.clock.advance(10 * 60_000);
  assert.equal(s.calls.length, 1, "no requests while hidden");
  assert.equal(s.clock.pending(), 0, "no timer left running");
  await s.doc.set("visible");
  assert.equal(s.calls.length, 2, "an overdue load runs at once");
  await s.clock.advance(60_000);
  assert.equal(s.calls.length, 3);
});

test("poller: back on screen within the minute, it waits for the rest of it", async () => {
  const s = poller();
  s.p.start();
  await s.clock.advance(0);
  await s.clock.advance(20_000);
  await s.doc.set("hidden");
  await s.clock.advance(10_000);
  await s.doc.set("visible");
  assert.equal(s.calls.length, 1);
  await s.clock.advance(29_999);
  assert.equal(s.calls.length, 1);
  await s.clock.advance(1);
  assert.deepEqual(s.calls, [1_000_000, 1_060_000]);
});

test("poller: a page that starts hidden waits until it is shown", async () => {
  const s = poller({ doc: fakeDoc("hidden") });
  s.p.start();
  await s.clock.advance(5 * 60_000);
  assert.equal(s.calls.length, 0);
  await s.doc.set("visible");
  assert.equal(s.calls.length, 1);
});

test("poller: 3 failures in a row -> it gives up once and stops for good", async () => {
  const s = poller({ answer: () => new Error("503") });
  s.p.start();
  await s.clock.advance(0);
  await s.clock.advance(60_000);
  assert.deepEqual(s.errors, [["503", 1], ["503", 2]]);
  assert.equal(s.gaveUp(), 0);
  await s.clock.advance(60_000);
  assert.deepEqual(s.errors.at(-1), ["503", 3]);
  assert.equal(s.gaveUp(), 1);
  assert.equal(s.p.state().gaveUp, true);
  await s.clock.advance(10 * 60_000);
  await s.doc.set("hidden");
  await s.doc.set("visible");
  assert.equal(s.calls.length, 3, "no more requests, not even when the page is shown again");
  assert.equal(s.doc.listeners.size, 0, "the visibility listener is removed");
  assert.equal(s.gaveUp(), 1);
});

test("poller: a success resets the failure count", async () => {
  const s = poller({ answer: (n) => (n === 3 ? { n } : new Error("x")) });
  s.p.start();
  for (let i = 0; i < 5; i++) await s.clock.advance(i ? 60_000 : 0);
  // fail, fail, ok, fail, fail: never 3 in a row
  assert.deepEqual(s.errors.map(([, f]) => f), [1, 2, 1, 2]);
  assert.equal(s.gaveUp(), 0);
  assert.equal(s.p.state().running, true);
});

test("poller: stop() ends it; an answer that arrives after stop is dropped", async () => {
  const s = poller();
  let release;
  s.setAnswer(() => new Promise((r) => { release = r; }));
  s.p.start();
  await s.clock.advance(0);
  s.p.stop();
  release({ late: true });
  await flush();
  assert.deepEqual(s.got, []);
  await s.clock.advance(5 * 60_000);
  assert.equal(s.calls.length, 1);
  assert.equal(s.doc.listeners.size, 0);
});

test("poller: firstDelayMs postpones the first load (quotes fetched moments ago elsewhere)", async () => {
  const s = poller({ firstDelayMs: 25_000 });
  s.p.start();
  await s.clock.advance(24_999);
  assert.equal(s.calls.length, 0);
  await s.clock.advance(1);
  assert.equal(s.calls.length, 1);
});

// ---- createCoinbaseFeed ------------------------------------------------------------------------------------------

function feed(opts = {}) {
  FakeSocket.all = [];
  const clock = fakeTimers();
  const prices = [];
  const states = [];
  const f = createCoinbaseFeed({
    product: opts.product ?? "BTC-USD",
    onPrice: (p, t) => prices.push([p, t, clock.now()]),
    onState: (s) => states.push(s),
    WebSocketImpl: FakeSocket, timers: clock, now: clock.now,
  });
  return { f, clock, prices, states, socket: () => FakeSocket.all.at(-1) };
}

test("coinbase: subscribes to the ticker channel of the one product, on Coinbase's feed only", () => {
  const s = feed();
  s.f.start();
  const ws = s.socket();
  assert.equal(ws.url, "wss://ws-feed.exchange.coinbase.com");
  ws.open();
  assert.deepEqual(ws.sent, [{ type: "subscribe", product_ids: ["BTC-USD"], channels: ["ticker"] }]);
});

test("coinbase: prices reach the chart at most once a second, the latest one winning", async () => {
  const s = feed();
  s.f.start();
  const ws = s.socket();
  ws.open();
  ws.message({ type: "subscriptions", channels: [{ name: "ticker", product_ids: ["BTC-USD"] }] });
  ws.message(ticker(46768.6, "2026-12-08T14:58:20.068074Z"));
  ws.message(ticker(46769.69, "2026-12-08T14:58:20.106292Z"));
  ws.message(ticker(46770, "2026-12-08T14:58:20.5Z"));
  assert.deepEqual(s.prices.map(([p]) => p), [46768.6]);
  assert.equal(s.prices[0][1], Date.parse("2026-12-08T14:58:20.068074Z") / 1000);
  await s.clock.advance(1000);
  assert.deepEqual(s.prices.map(([p]) => p), [46768.6, 46770]);
  assert.equal(s.states.at(-1), "live");
});

test("coinbase: other products, other message types and broken messages are ignored", () => {
  const s = feed();
  s.f.start();
  const ws = s.socket();
  ws.open();
  ws.message(ticker(3100, undefined, "ETH-USD"));
  ws.message({ type: "heartbeat", product_id: "BTC-USD" });
  ws.message({ type: "ticker", product_id: "BTC-USD", price: "abc" });
  ws.message({ type: "ticker", product_id: "BTC-USD", price: "-5" });
  ws.message("{not json");
  ws.message("null");
  assert.deepEqual(s.prices, []);
  ws.message({ type: "ticker", product_id: "BTC-USD", price: "46000", time: "garbage" });
  assert.equal(s.prices.length, 1);
  assert.equal(s.prices[0][1], s.clock.now() / 1000, "a missing or bad time is the time of arrival");
});

test("coinbase: a product Coinbase does not list -> unsupported, closed, never retried", async () => {
  const s = feed({ product: "GRAM-USD" });
  s.f.start();
  const ws = s.socket();
  ws.open();
  ws.message({ type: "error", message: "Failed to subscribe", reason: "GRAM-USD is not a valid product" });
  assert.equal(ws.closed, true);
  assert.equal(s.states.at(-1), "unsupported");
  await s.clock.advance(10 * 60_000);
  assert.equal(FakeSocket.all.length, 1);
});

test("coinbase: a dropped connection reconnects with a growing backoff, reset by a price", async () => {
  const s = feed();
  s.f.start();
  s.socket().open();
  s.socket().drop();
  assert.equal(s.states.at(-1), "reconnecting");
  await s.clock.advance(RECONNECT_MS[0] - 1);
  assert.equal(FakeSocket.all.length, 1);
  await s.clock.advance(1);
  assert.equal(FakeSocket.all.length, 2);
  s.socket().drop();                                   // fails again before any price
  await s.clock.advance(RECONNECT_MS[1] - 1);
  assert.equal(FakeSocket.all.length, 2);
  await s.clock.advance(1);
  assert.equal(FakeSocket.all.length, 3);
  for (let i = 0; i < RECONNECT_MS.length + 3; i++) {  // the wait never grows past the last step
    s.socket().drop();
    await s.clock.advance(RECONNECT_MS.at(-1));
  }
  const before = FakeSocket.all.length;
  s.socket().open();
  s.socket().message(ticker(1));
  s.socket().drop();
  await s.clock.advance(RECONNECT_MS[0]);
  assert.equal(FakeSocket.all.length, before + 1, "after a price the first, short wait applies again");
});

test("coinbase: stop() closes the socket, cancels a waiting reconnect and silences late events", async () => {
  const s = feed();
  s.f.start();
  const ws = s.socket();
  ws.open();
  ws.drop();
  s.f.stop();
  await s.clock.advance(10 * 60_000);
  assert.equal(FakeSocket.all.length, 1);
  const s2 = feed();
  s2.f.start();
  const ws2 = s2.socket();
  ws2.open();
  s2.f.stop();
  assert.equal(ws2.closed, true);
  ws2.message(ticker(5));
  await s2.clock.advance(5000);
  assert.deepEqual(s2.prices, []);
  assert.equal(s2.states.at(-1), "stopped");
});

test("coinbase: without WebSocket support it says so and does nothing", () => {
  const states = [];
  const f = createCoinbaseFeed({ product: "BTC-USD", onPrice() {}, onState: (x) => states.push(x), WebSocketImpl: null });
  f.start();
  assert.deepEqual(states, ["unsupported"]);
});

// ---- createLiveChart: the instrument chart's live timeframes ---------------------------------------------------------

/** An /api/quote answer: 5 one-minute bars ending at the clock's minute, the last trade `age` seconds ago. */
function quoteAnswer(nowMs, { age = 30, last = 46_000, delayed = 0, lastT } = {}) {
  const end = Math.floor(nowMs / 60_000) * 60;
  const t = [4, 3, 2, 1, 0].map((k) => end - k * 60);
  return { ...bars(t, t.map(() => last)), last, last_t: lastT ?? Math.floor(nowMs / 1000) - age, ch_pct: 1.2, delayed_min: delayed, src: "yahoo" };
}

function liveRig({ symbol = "BTC-USD", cls = "crypto", start = NOW, answer } = {}) {
  FakeSocket.all = [];
  const clock = fakeTimers(start);
  const doc = fakeDoc();
  const views = [];
  const quotes = [];
  const chart = { draws: [], updates: [], ticks: [] };
  let reply = answer ?? (() => quoteAnswer(clock.now()));
  let calls = 0;
  const ctl = createLiveChart({
    symbol, cls,
    load: async (tf) => {
      calls += 1;
      const out = await reply(calls, tf);
      if (out instanceof Error) throw out;
      return out;
    },
    draw: (tf, b) => chart.draws.push([tf, b]),
    update: (b) => chart.updates.push(b),
    tick: (price, t) => chart.ticks.push([price, t]),
    onView: (v) => views.push(v),
    onQuote: (q) => quotes.push(q),
    doc, timers: clock, now: clock.now, WebSocketImpl: FakeSocket,
  });
  return {
    ctl, clock, doc, views, quotes, chart,
    calls: () => calls, view: () => views.at(-1), socket: () => FakeSocket.all.at(-1), setAnswer: (f) => { reply = f; },
  };
}

test("live chart: an empty chart and „Se încarcă” first, then the bars and the freshness of their price", async () => {
  const s = liveRig({ symbol: "NVDA", cls: "stock_us" });
  s.ctl.start("5m");
  assert.deepEqual(s.chart.draws, [["5m", null]]);
  assert.deepEqual(s.view(), { state: "loading", gaveUp: false, fresh: null });
  await s.clock.advance(0);
  assert.equal(s.chart.draws.length, 2);
  assert.equal(s.chart.draws[1][0], "5m");
  assert.deepEqual(s.view(), { state: "data", gaveUp: false, fresh: { kind: "delayed", text: "întârziere ~1 min", when: null } });
  assert.deepEqual(s.quotes.at(-1), { last: 46_000, t: Math.floor(NOW / 1000) - 30, ch_pct: 1.2, delayed_min: 0 });
  await s.clock.advance(60_000);
  assert.equal(s.chart.updates.length, 1, "later answers are merged, not drawn again");
  assert.equal(FakeSocket.all.length, 0, "no Coinbase feed for a stock");
  s.ctl.stop();
  assert.equal(s.view(), null, "stop hides the line");
  await s.clock.advance(5 * 60_000);
  assert.equal(s.calls(), 2);
});

test("live chart: a closed market's last bars are labelled with the time of the last price, never live", async () => {
  const s = liveRig({ symbol: "NVDA", cls: "stock_us", start: SATURDAY, answer: () => quoteAnswer(SATURDAY, { lastT: FRIDAY_CLOSE, last: 138.4 }) });
  s.ctl.start("1m");
  await s.clock.advance(0);
  assert.deepEqual(s.view().fresh, { kind: "stale", text: "ultimul preț: vineri 11 dec, 23:00", when: "vineri 11 dec, 23:00" });
  assert.equal(s.quotes.at(-1).t, FRIDAY_CLOSE, "the status lines get the time of that price too");
});

test("live chart: crypto is „live” only while Coinbase's trades arrive; an unlisted product stays on the minute poll", async () => {
  const gram = liveRig({ symbol: "GRAM-USD" });
  gram.ctl.start("1m");
  await gram.clock.advance(0);
  assert.equal(gram.view().fresh.text, "întârziere ~1 min", "before the first trade: the price of the poll");
  gram.socket().open();
  gram.socket().message({ type: "error", message: "Failed to subscribe", reason: "GRAM-USD is not a valid product" });
  await gram.clock.advance(60_000);
  assert.deepEqual(gram.view().fresh, { kind: "delayed", text: "întârziere ~1 min", when: null });
  await gram.doc.set("hidden");
  await gram.doc.set("visible");
  await gram.clock.advance(60_000);
  assert.equal(FakeSocket.all.length, 1, "an unlisted product is never asked again");

  const btc = liveRig();
  btc.ctl.start("1m");
  await btc.clock.advance(0);
  btc.socket().open();
  btc.socket().message(ticker(46_768.6, new Date(NOW).toISOString()));
  assert.deepEqual(btc.view().fresh, { kind: "live", text: "live", when: null });
  assert.deepEqual(btc.chart.ticks.at(-1), [46_768.6, NOW / 1000]);
  assert.deepEqual(btc.quotes.at(-1), { last: 46_768.6, t: NOW / 1000, ch_pct: 2.89, delayed_min: 0 });   // vs the previous close
  btc.socket().drop();
  assert.equal(btc.view().fresh.text, "întârziere ~1 min", "reconnecting: the minute poll moves the chart");
  await btc.clock.advance(RECONNECT_MS[0]);
  btc.socket().open();
  btc.socket().message(ticker(46_770, new Date(NOW + 1000).toISOString()));
  assert.equal(btc.view().fresh.kind, "live");
});

test("live chart: back on screen after a while, the feed waits for the catch-up poll (no trade before its bars)", async () => {
  let release = null;
  const s = liveRig();
  s.ctl.start("1m");
  await s.clock.advance(0);
  assert.equal(FakeSocket.all.length, 1, "the feed starts with the first answer");
  await s.doc.set("hidden");
  assert.equal(s.socket().closed, true, "hidden: the socket closes");
  await s.clock.advance(10 * 60_000);
  s.setAnswer(() => new Promise((r) => { release = () => r(quoteAnswer(s.clock.now())); }));
  await s.doc.set("visible");
  assert.equal(s.calls(), 2, "the poller asks at once");
  assert.equal(FakeSocket.all.length, 1, "no trade may land before the bars it would skip");
  release();
  await flush();
  assert.equal(s.chart.updates.length, 1);
  assert.equal(FakeSocket.all.length, 2, "the feed resumes with the catch-up answer");
});

test("live chart: back on screen within the minute, the feed resumes at once", async () => {
  const s = liveRig();
  s.ctl.start("1m");
  await s.clock.advance(0);
  await s.doc.set("hidden");
  await s.clock.advance(10_000);
  await s.doc.set("visible");
  assert.equal(FakeSocket.all.length, 2);
  assert.equal(s.calls(), 1, "the bars are current: no catch-up poll yet");
});

test("live chart: failures show the message; after 3 in a row polling stops, with a retry", async () => {
  const s = liveRig({ answer: () => new Error("503") });
  s.ctl.start("15m");
  await s.clock.advance(0);
  assert.deepEqual(s.view(), { state: "down", gaveUp: false, fresh: null });
  await s.clock.advance(2 * 60_000);
  assert.deepEqual(s.view(), { state: "down", gaveUp: true, fresh: null });
  await s.clock.advance(10 * 60_000);
  assert.equal(s.calls(), 3);
  s.setAnswer(() => quoteAnswer(s.clock.now()));
  s.ctl.retry();
  await s.clock.advance(0);
  assert.equal(s.view().state, "data");
  assert.equal(s.chart.draws.at(-1)[0], "15m", "the retry keeps the timeframe");
});

// ---- quote store and watchQuotes --------------------------------------------------------------------------------

test("quotes: remembered with their arrival time; too old ones are not live any more", () => {
  forgetQuotes();
  rememberQuotes({ NVDA: { last: 131, t: 1796742130, ch_pct: 0.1, delayed_min: 0 }, BAD: { last: "x" }, NEG: { last: -1 } }, 1_000_000);
  assert.deepEqual(quoteOf("NVDA", 1_000_000 + 60_000), { last: 131, t: 1796742130, ch_pct: 0.1, delayed_min: 0, at: 1_000_000 });
  assert.equal(quoteOf("BAD", 1_000_000), null);
  assert.equal(quoteOf("NEG", 1_000_000), null);
  assert.equal(quoteOf("NVDA", 1_000_000 + 3 * POLL_MS), null);
  assert.equal(quoteOf("AAPL", 1_000_000), null);
  rememberQuotes(null);
  rememberQuotes("x");
  forgetQuotes();
  assert.equal(quoteOf("NVDA", 1_000_000), null);
});

test("watchQuotes: 20 symbols per request, results remembered, stops with the view", async () => {
  forgetQuotes();
  const clock = fakeTimers();
  const doc = fakeDoc();
  const asked = [];
  const ctl = new AbortController();
  let updates = 0;
  const symbols = Array.from({ length: 25 }, (_, i) => `S${i}`);
  watchQuotes([...symbols, "S0", null, ""], {
    signal: ctl.signal, doc, timers: clock, now: clock.now,
    load: async (list) => {
      asked.push(list);
      return Object.fromEntries(list.map((s, i) => [s, { last: 10 + i, t: 1, ch_pct: 0, delayed_min: 15 }]));
    },
    onUpdate: () => { updates += 1; },
  });
  await clock.advance(0);
  assert.deepEqual(asked.map((l) => l.length), [20, 5]);
  assert.equal(new Set(asked.flat()).size, 25);
  assert.equal(updates, 1);
  assert.equal(quoteOf("S24", clock.now()).last, 14);
  ctl.abort();
  await clock.advance(5 * 60_000);
  assert.equal(asked.length, 2, "nothing after the view is left");
});

test("watchQuotes: symbols quoted moments ago wait for the rest of the minute", async () => {
  forgetQuotes();
  const clock = fakeTimers();
  rememberQuotes({ NVDA: { last: 1, t: 1, ch_pct: 0, delayed_min: 0 } }, clock.now() - 45_000);
  const asked = [];
  const w = watchQuotes(["NVDA"], { doc: fakeDoc(), timers: clock, now: clock.now, load: async (l) => { asked.push(l); return {}; } });
  await clock.advance(14_999);
  assert.equal(asked.length, 0);
  await clock.advance(1);
  assert.equal(asked.length, 1);
  w.stop();
  const none = watchQuotes([], { doc: fakeDoc(), timers: clock, now: clock.now, load: async () => assert.fail("no symbols, no request") });
  none.stop();
});

// ---- the only outside origin ----------------------------------------------------------------------------------------

test("the web app talks to one outside origin only: Coinbase's websocket feed", () => {
  const root = new URL("../", import.meta.url);
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const p = new URL(name, dir);
      if (statSync(p).isDirectory()) {
        if (!["vendor", "data", "tests", "dev"].includes(name)) walk(new URL(`${name}/`, dir));
      } else if (name.endsWith(".js")) files.push(p);
    }
  };
  walk(root);
  const found = new Set();
  for (const f of files) {
    for (const m of readFileSync(f, "utf8").matchAll(/wss?:\/\/[^\s"'`)]+/g)) found.add(m[0]);
    assert.doesNotMatch(readFileSync(f, "utf8"), /new\s+WebSocket\(\s*(?!WebSocketImpl|Impl)/, `${f.pathname}: sockets go through createCoinbaseFeed`);
  }
  assert.deepEqual([...found], ["wss://ws-feed.exchange.coinbase.com"]);
});

// ---- provisional verdicts (live analysis, Level 3) -------------------------------------------------------------------

const PROV_NOW = Date.parse("2026-12-08T15:37:00Z");
const provBundle = (over = {}, symbol = "NVDA") => ({
  prov: { [symbol]: { v: "S", sc: 31, cf: "M", hl: "Semnale slabe · trend în jos", t: "2026-12-08T15:30:00Z", ...over } },
});

test("provisionalFor: the verdict of the day in progress, in the words of the confirmed one", () => {
  const p = provisionalFor(provBundle(), "NVDA", { now: PROV_NOW });
  assert.deepEqual(p, { code: "S", verdict: "VINDE", score: 31, confidence: "M", headline: "Semnale slabe · trend în jos",
    t: Date.parse("2026-12-08T15:30:00Z") });
  assert.equal(provisionalText(p), "Acum, provizoriu: VINDE · scor 31 · se confirmă la închidere");
  assert.equal(provisionalFor(provBundle({ v: "B" }), "NVDA", { now: PROV_NOW }).verdict, "CUMPĂRĂ");
  assert.equal(provisionalFor(provBundle({ v: "W", sc: 49.6 }), "NVDA", { now: PROV_NOW }).verdict, "AȘTEAPTĂ");
  assert.equal(provisionalFor(provBundle({ sc: 49.6 }), "NVDA", { now: PROV_NOW }).score, 50, "a whole score, as the ring shows it");
  assert.equal(provisionalFor(provBundle({ cf: 7, hl: null }), "NVDA", { now: PROV_NOW }).confidence, "");
});

test("provisionalFor: only while its time is from the current session", () => {
  const at = (ms) => new Date(PROV_NOW - ms).toISOString();
  assert.ok(provisionalFor(provBundle({ t: at(PROV_FRESH_MS) }), "NVDA", { now: PROV_NOW }), "90 minutes old: still the session");
  assert.equal(provisionalFor(provBundle({ t: at(PROV_FRESH_MS + 1000) }), "NVDA", { now: PROV_NOW }), null);
  assert.equal(provisionalFor(provBundle({ t: "2026-12-07T20:45:00Z" }), "NVDA", { now: PROV_NOW }), null, "last night's");
  assert.ok(provisionalFor(provBundle({ t: at(-FUTURE_SLACK_SEC * 1000) }), "NVDA", { now: PROV_NOW }), "a clock a little off");
  assert.equal(provisionalFor(provBundle({ t: at(-FUTURE_SLACK_SEC * 1000 - 1000) }), "NVDA", { now: PROV_NOW }), null);
  assert.ok(provisionalFor(provBundle({ t: new Date(Date.now() - 60_000).toISOString() }), "NVDA"), "now is the device clock");
});

test("provisionalFor: nothing for a symbol without an entry, or for an entry that is not a verdict", () => {
  const now = { now: PROV_NOW };
  assert.equal(provisionalFor(provBundle(), "AAPL", now), null);
  for (const live of [null, undefined, {}, { prov: null }, { prov: [] }, { prov: "x" }]) {
    assert.equal(provisionalFor(live, "NVDA", now), null);
  }
  for (const bad of [{ v: "N" }, { v: "VINDE" }, { v: undefined }, { sc: "31" }, { sc: NaN }, { sc: null }, { t: "garbage" },
    { t: undefined }, { t: 1796744200 }]) {
    assert.equal(provisionalFor(provBundle(bad), "NVDA", now), null, JSON.stringify(bad));
  }
  for (const entry of [null, 3, "S", []]) assert.equal(provisionalFor({ prov: { NVDA: entry } }, "NVDA", now), null);
  for (const key of ["constructor", "toString", "__proto__", "hasOwnProperty"]) {
    assert.equal(provisionalFor({ prov: {} }, key, now), null, "an inherited property is no symbol");
  }
  assert.equal(PROV_SYNC_MS, 60_000);
});
