/*
 * TRADER — instrument chart, drawn with TradingView Lightweight Charts 5.3.0 (standalone build,
 * vendor/lightweight-charts.standalone.production.js, global `LightweightCharts`, Apache-2.0).
 *
 * Nothing here touches `LightweightCharts`, `window` or `document` at import time: node imports the pure
 * helpers for unit tests and drives createInstrumentChart() with a fake library through `opts.lib`.
 *
 * Timeframes: 1Z (D) and 1S (W) draw the daily analysis with its overlays; 1m / 5m / 15m (M3 T10a) draw the live
 * bars of /api/quote, updated in place (update(), tick()), with the indicators computed from those bars and none of
 * the daily overlays (levels, Fibonacci, figures, signals, plan lines).
 */

import { num as roNum, partsRo } from "./format.js";
import { LIVE_TFS, TF_STEP, MAX_LIVE_BARS, mergeBars, applyTick } from "./live.js";

const DAY = 86400;
const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
const FONT_PX = 12; // design-system minimum for every text the chart draws

const C = {
  up: "#26a69a", down: "#ef5350", bg: "#11161d", grid: "#1a212b", text: "#8a93a3", border: "#232b37",
  faint: "#5d6675", accent: "#2962ff", warn: "#f5a623", violet: "#b388ff", figure: "#e0e0e0",
  circle: "#5b8cff", // circle markers: their text is drawn in this colour; 5.7:1 on the background (#2962ff: 3.7:1)
  volUp: "rgba(38,166,154,.35)", volDown: "rgba(239,83,80,.35)",
  zoneS: "rgba(38,166,154,.12)", zoneR: "rgba(239,83,80,.12)",
  zoneSEdge: "rgba(38,166,154,.32)", zoneREdge: "rgba(239,83,80,.32)",
  ichA: "rgba(38,166,154,.4)", ichB: "rgba(239,83,80,.4)",
  histUp: "rgba(38,166,154,.6)", histDown: "rgba(239,83,80,.6)",
  labelBg: "rgba(17,22,29,.82)", legendBg: "rgba(17,22,29,.78)", crosshairLabel: "#2a3240",
};

const MONTHS = ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sept", "oct", "nov", "dec"];
const WEEKDAYS = ["dum", "lun", "mar", "mie", "joi", "vin", "sâm"];

const OVERLAYS = { ema: true, bb: false, ichimoku: false, supertrend: false, levels: true, fib: true, figures: true, markers: true, plan: true };
const PANES = { rsi: true, macd: false };
const VISIBLE_BARS = { D: 160, W: 104, "1m": 120, "5m": 120, "15m": 104 };
const LIVE = new Set(LIVE_TFS);
const TF_NAME = { D: "zilnic", W: "săptămânal", "1m": "de 1 minut", "5m": "de 5 minute", "15m": "de 15 minute" };
const tfOf = (tf) => (LIVE.has(tf) || tf === "W" ? tf : "D");
const RIGHT_PX = { share: 0.15, min: 48, max: 72 }; // empty room right of the last bar, under the price-line titles
const PANE_SHARE = 0.22;
const CANDLE_TOP = 0.05; // candle price-scale top margin without a legend
const MAX_MARKERS = 40;
const MARKER_CHARS = 18;
const NARROW_PX = 560;
const KEY_FIB = new Set(["38.2", "50", "61.8"]);
const TARGET_STATES = new Set(["confirmed", "forming"]);
const LABEL_H = 16;   // left label pill height (px)
const LABEL_GAP = 17; // minimum vertical distance between two left labels (px)
const RSI_GUIDES = [70, 30];

const finite = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const list = (x) => (Array.isArray(x) ? x : []);
const isObject = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

/* ----------------------------------------------------------------------------------------------
 * Pure helpers
 * -------------------------------------------------------------------------------------------- */

/** Monday 00:00 UTC of the week containing epoch-seconds `t` (1970-01-01 was a Thursday). */
export function weekStart(t) {
  const d = Math.floor(t / DAY);
  return (d - ((((d + 3) % 7) + 7) % 7)) * DAY;
}

/** Indices of `t` in ascending time order, invalid times dropped, duplicates collapsed (last copy wins). */
function orderIndex(t) {
  const idx = [];
  for (let i = 0; i < t.length; i++) if (finite(t[i]) !== null) idx.push(i);
  idx.sort((a, b) => t[a] - t[b] || a - b);
  const out = [];
  for (const i of idx) {
    if (out.length && t[out[out.length - 1]] === t[i]) out[out.length - 1] = i;
    else out.push(i);
  }
  return out;
}

/** Daily bars sorted and de-duplicated; `pick(arr)` re-aligns any array that was aligned with the input. */
function cleanBars(bars) {
  const t = list(bars?.t);
  const idx = orderIndex(t);
  const pick = (a) => idx.map((i) => (Array.isArray(a) ? a[i] : null));
  return { t: idx.map((i) => t[i]), o: pick(bars?.o), h: pick(bars?.h), l: pick(bars?.l), c: pick(bars?.c), v: pick(bars?.v), pick };
}

/** Daily {t,o,h,l,c,v} -> weekly bars keyed by the Monday of each week (Monday-start weeks). */
export function resampleWeekly(bars) {
  const b = cleanBars(bars);
  const w = { t: [], o: [], h: [], l: [], c: [], v: [] };
  let k = -1;
  for (let i = 0; i < b.t.length; i++) {
    const key = weekStart(b.t[i]);
    if (k < 0 || w.t[k] !== key) {
      k = w.t.push(key) - 1;
      w.o.push(null); w.h.push(null); w.l.push(null); w.c.push(null); w.v.push(null);
    }
    const o = finite(b.o[i]), h = finite(b.h[i]), l = finite(b.l[i]), c = finite(b.c[i]), v = finite(b.v[i]);
    if (w.o[k] === null && o !== null) w.o[k] = o;
    if (h !== null && (w.h[k] === null || h > w.h[k])) w.h[k] = h;
    if (l !== null && (w.l[k] === null || l < w.l[k])) w.l[k] = l;
    if (c !== null) w.c[k] = c;
    if (v !== null) w.v[k] = (w.v[k] ?? 0) + v;
  }
  return w;
}

/** Exponential moving average (seeded with the first value, like pandas ewm(adjust=False)); nulls stay null. */
function ema(values, span) {
  const a = 2 / (span + 1);
  let e = null;
  return values.map((x) => {
    const v = finite(x);
    if (v === null) return null;
    e = e === null ? v : e + a * (v - e);
    return e;
  });
}

/** Hide the first `k` values that exist (warm-up): they become null. */
function warm(values, k) {
  let seen = 0;
  return values.map((v) => (v === null ? null : ++seen > k ? v : null));
}

/** RSI with Wilder smoothing; the first `period` values are hidden (warm-up). Used for the weekly pane. */
export function rsi(closes, period = 14) {
  const out = new Array(closes.length).fill(null);
  const a = 1 / period;
  let prev = null, gain = null, loss = null, count = 0;
  for (let i = 0; i < closes.length; i++) {
    const c = finite(closes[i]);
    if (c === null) continue;
    if (prev !== null) {
      const d = c - prev, g = Math.max(d, 0), l = Math.max(-d, 0);
      if (gain === null) { gain = g; loss = l; } else { gain += a * (g - gain); loss += a * (l - loss); }
      if (++count >= period) out[i] = loss === 0 ? (gain === 0 ? 50 : 100) : 100 - 100 / (1 + gain / loss);
    }
    prev = c;
  }
  return out;
}

/** MACD(fast, slow, signal) with warm-up values hidden. Used for the weekly pane. */
export function macd(closes, fast = 12, slow = 26, signal = 9) {
  const f = ema(closes, fast), s = ema(closes, slow);
  let seen = 0;
  const line = closes.map((_, i) => (f[i] === null || s[i] === null ? null : ++seen >= slow ? f[i] - s[i] : null));
  const sigRaw = ema(line, signal);
  let seenSig = 0;
  const sig = line.map((v, i) => (v === null ? null : ++seenSig >= signal ? sigRaw[i] : null));
  const hist = line.map((v, i) => (v === null || sig[i] === null ? null : v - sig[i]));
  return { macd: line, signal: sig, hist };
}

/** Bollinger bands: SMA(n) ± k population standard deviations; null until n values (or with a gap in the window). */
function bollinger(values, n = 20, k = 2) {
  const up = new Array(values.length).fill(null), lo = new Array(values.length).fill(null);
  for (let i = n - 1; i < values.length; i++) {
    let sum = 0, ok = true;
    for (let j = i - n + 1; j <= i; j++) {
      const v = finite(values[j]);
      if (v === null) { ok = false; break; }
      sum += v;
    }
    if (!ok) continue;
    const mean = sum / n;
    let ss = 0;
    for (let j = i - n + 1; j <= i; j++) ss += (values[j] - mean) ** 2;
    const sd = Math.sqrt(ss / n);
    up[i] = mean + k * sd;
    lo[i] = mean - k * sd;
  }
  return { up, lo };
}

/** pandas `ewm(alpha, adjust=False).mean()` with its default NaN handling (ignore_na=False), on NaN-coded input. */
function ewmPandas(vals, alpha) {
  const out = new Array(vals.length).fill(NaN);
  let w = NaN, oldWt = 1;
  for (let i = 0; i < vals.length; i++) {
    const x = vals[i];
    const obs = x === x;
    if (w === w) {
      oldWt *= 1 - alpha;
      if (obs) {
        if (w !== x) w = (oldWt * w + alpha * x) / (oldWt + alpha);
        oldWt = 1;
      }
    } else if (obs) {
      w = x;
    }
    out[i] = w;
  }
  return out;
}

/**
 * SuperTrend(n, mult) exactly as the engine computes it (engine/trader/analysis/indicators.py supertrend):
 * ATR = Wilder rma of the true range (first bar: high - low); final bands are carried; the direction starts
 * at +1 and flips when the close breaks the previous final band; bars without data are null and the bands
 * restart after them. Returns {line, dir} (null = no value). No warm-up is hidden here.
 */
export function supertrend(high, low, close, n = 10, mult = 3) {
  const m = close.length;
  const nan = (x) => finite(x) ?? NaN;
  const h = high.map(nan), l = low.map(nan), cl = close.map(nan);
  const tr = h.map((hi, i) => {
    const spans = [hi - l[i]];
    if (i > 0) spans.push(Math.abs(hi - cl[i - 1]), Math.abs(l[i] - cl[i - 1]));
    const known = spans.filter((x) => x === x);
    return known.length ? Math.max(...known) : NaN;
  });
  const atr = ewmPandas(tr, 1 / n);
  const basicUp = new Array(m), basicDn = new Array(m);
  for (let i = 0; i < m; i++) {
    const hl2 = (h[i] + l[i]) / 2;
    basicUp[i] = hl2 + mult * atr[i];
    basicDn[i] = hl2 - mult * atr[i];
  }
  const line = new Array(m).fill(NaN), dir = new Array(m).fill(NaN);
  if (m) {
    let finalUp = basicUp[0], finalDn = basicDn[0], d = 1;
    line[0] = finalDn;
    dir[0] = finalDn === finalDn ? d : NaN;
    for (let i = 1; i < m; i++) {
      const prevUp = finalUp, prevDn = finalDn;
      if (!(basicUp[i] >= prevUp && cl[i - 1] <= prevUp)) finalUp = basicUp[i];
      if (!(basicDn[i] <= prevDn && cl[i - 1] >= prevDn)) finalDn = basicDn[i];
      if (cl[i] > prevUp) d = 1;
      else if (cl[i] < prevDn) d = -1;
      line[i] = d === 1 ? finalDn : finalUp;
      dir[i] = line[i] === line[i] ? d : NaN;
    }
  }
  const out = (a) => a.map((x) => (x === x ? x : null));
  return { line: out(line), dir: out(dir) };
}

/**
 * Overlays computed from weekly bars (the engine only sends daily ones): EMA 20/50, Bollinger 20/2 and
 * SuperTrend(10, 3). Warm-up is hidden the way the weekly RSI/MACD panes hide it: a value appears once the
 * indicator's window is full (EMA n from bar n-1, Bollinger from bar 19, SuperTrend once its 10-bar ATR is).
 * EMA 200 and Ichimoku are not computed: ~80 weeks of data cannot fill them.
 */
export function weeklyOverlays(w) {
  const h = list(w?.h), l = list(w?.l), c = list(w?.c);
  const bb = bollinger(c, 20, 2);
  const s = supertrend(h, l, c, 10, 3);
  const st = warm(s.line, 9);
  return {
    ema20: warm(ema(c, 20), 19), ema50: warm(ema(c, 50), 49),
    bbUp: bb.up, bbLo: bb.lo,
    st, stDir: s.dir.map((d, i) => (st[i] === null ? null : d)),
  };
}

/** Largest bar time <= t (null when t is before the first bar). `times` ascending. */
function snapTime(times, t) {
  const n = times.length;
  if (!n || t < times[0]) return null;
  if (t >= times[n - 1]) return times[n - 1];
  let lo = 0, hi = n - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t) lo = mid; else hi = mid - 1;
  }
  return times[lo];
}

/** Index of `t` in ascending `times` (exact match), or -1. */
function indexOfTime(times, t) {
  let lo = 0, hi = times.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] === t) return mid;
    if (times[mid] < t) lo = mid + 1; else hi = mid - 1;
  }
  return -1;
}

/**
 * A drawing segment [t, price] -> [t, price] as two line points on the bar times. An end before the first
 * or after the last bar (`first`/`last`: the data's own time range) moves to that bar with its price
 * interpolated along the segment, so the slope is kept; on the weekly chart each end moves to its week.
 * Null when the segment is malformed, entirely outside the data, or collapses onto one bar.
 */
export function segmentPoints(a, b, times, { weekly = false, first = times?.[0], last = times?.[times.length - 1] } = {}) {
  if (!list(times).length) return null;
  let ta = finite(a?.[0]), pa = finite(a?.[1]), tb = finite(b?.[0]), pb = finite(b?.[1]);
  if (ta === null || pa === null || tb === null || pb === null || ta === tb) return null;
  if (ta > tb) [ta, pa, tb, pb] = [tb, pb, ta, pa];
  if (tb < first || ta > last) return null;
  const at = (t) => pa + ((pb - pa) * (t - ta)) / (tb - ta);
  const [t1, p1] = ta < first ? [first, at(first)] : [ta, pa];
  const [t2, p2] = tb > last ? [last, at(last)] : [tb, pb];
  const x1 = snapTime(times, weekly ? weekStart(t1) : t1), x2 = snapTime(times, weekly ? weekStart(t2) : t2);
  if (x1 === null || x2 === null || x1 === x2) return null;
  return [{ time: x1, value: p1 }, { time: x2, value: p2 }];
}

function shorten(s, max = MARKER_CHARS) {
  const str = String(s ?? "");
  return str.length > max ? str.slice(0, max - 1).trimEnd() + "…" : str;
}

/**
 * Engine markers -> Lightweight Charts series markers: candle dir 1 = green arrow below the bar,
 * dir -1 = red arrow above; everything else is a light-blue circle below (dir 1) or above the bar.
 * Times snap to the bar (week on the weekly chart); result is time-sorted and keeps the 40 most recent.
 */
export function buildMarkers(markers, times, { weekly = false } = {}) {
  if (!list(times).length) return [];
  const out = [];
  for (const m of list(markers)) {
    const raw = finite(m?.t);
    if (raw === null) continue;
    const time = snapTime(times, weekly ? weekStart(raw) : raw);
    if (time === null) continue;
    const dir = m.dir > 0 ? 1 : m.dir < 0 ? -1 : 0;
    const candle = m.kind === "candle" && dir !== 0;
    out.push({
      time,
      shape: candle ? (dir > 0 ? "arrowUp" : "arrowDown") : "circle",
      position: dir > 0 ? "belowBar" : "aboveBar",
      color: candle ? (dir > 0 ? C.up : C.down) : C.circle,
      text: shorten(m.label),
    });
  }
  out.sort((a, b) => a.time - b.time);
  return out.slice(-MAX_MARKERS);
}

/**
 * Blank the text of markers whose label box would overlap the label of a more recent marker, whichever
 * side of the bars either sits on (the shapes stay). markers: time-sorted; at(m, k) -> {x, y}, the centre
 * of m's label in px (k = its place in the stack of markers with the same time and position), or null
 * when it cannot be placed; measure(text) -> label width in px; textH: label height in px.
 */
export function declutterMarkers(markers, at, measure, { textH = FONT_PX, gapX = 6, gapY = 2 } = {}) {
  const out = markers.map((m) => ({ ...m }));
  const stack = new Map();
  const centre = out.map((m) => {
    const key = `${m.time}|${m.position}`;
    const k = stack.get(key) ?? 0;
    stack.set(key, k + 1);
    return at(m, k);
  });
  const kept = []; // [left, right, top, bottom] of the labels kept so far
  for (let i = out.length - 1; i >= 0; i--) {
    const m = out[i], c = centre[i];
    if (!m.text || !c) continue;
    const half = measure(m.text) / 2 + gapX / 2, halfH = textH / 2 + gapY / 2;
    const box = [c.x - half, c.x + half, c.y - halfH, c.y + halfH];
    if (kept.some((b) => box[0] < b[1] && box[1] > b[0] && box[2] < b[3] && box[3] > b[2])) m.text = "";
    else kept.push(box);
  }
  return out;
}

const pad2 = (n) => String(n).padStart(2, "0");

/**
 * Time-axis labels in Romanian, on the Bucharest clock: day marks "7 dec", month marks "mar", year (and January)
 * marks "ian 2026", and on the live timeframes times "16:45" (with seconds "16:45:30"). Daily bars sit at midnight
 * UTC, which is the same date in Bucharest.
 */
export function tickLabel(time, type) {
  const t = finite(time);
  if (t === null) return null;
  const p = partsRo(t * 1000);
  if (!p) return null;
  const m = p.month - 1;
  if (type === 0 || (type === 1 && m === 0)) return `${MONTHS[m]} ${p.year}`;
  if (type === 1) return MONTHS[m];
  if (type === 2) return `${p.day} ${MONTHS[m]}`;
  if (type === 3) return `${pad2(p.hour)}:${pad2(p.minute)}`;
  if (type === 4) return `${pad2(p.hour)}:${pad2(p.minute)}:${pad2(new Date(t * 1000).getUTCSeconds())}`;
  return null;
}

/** Crosshair date: "vin, 4 dec 2026" (daily), "săpt. 30 nov 2026" (weekly) or "mar, 8 dec, 16:45" (live, Bucharest). */
export function crosshairLabel(time, tf) {
  const t = finite(time);
  if (t === null) return "";
  if (LIVE.has(tf)) {
    const p = partsRo(t * 1000);
    return p ? `${WEEKDAYS[p.weekday]}, ${p.day} ${MONTHS[p.month - 1]}, ${pad2(p.hour)}:${pad2(p.minute)}` : "";
  }
  const d = new Date(t * 1000);
  const date = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  return tf === "W" ? `săpt. ${date}` : `${WEEKDAYS[d.getUTCDay()]}, ${date}`;
}

/** Decimals for the price axis: enough to show ATR-sized moves (2 for stocks, 4 for EUR/USD, …). */
export function precisionFor(inst) {
  const atr = finite(inst?.atr), last = finite(inst?.last);
  const ref = atr !== null && atr > 0 ? atr : last ? Math.abs(last) * 0.01 : null;
  if (!ref) return 2;
  return Math.min(6, Math.max(2, Math.ceil(-Math.log10(ref)) + 1));
}

const priceFormat = (prec) => ({ type: "custom", minMove: 10 ** -prec, formatter: (p) => roNum(p, prec) });

/** "1 atingere", "4 atingeri", "20 de atingeri" (Romanian plural with "de" from 20). */
export function touchesRo(n) {
  if (n === 1) return "1 atingere";
  const r = n % 100;
  return `${n} ${r === 0 || r >= 20 ? "de atingeri" : "atingeri"}`;
}

/**
 * RSI axis tick labels: none. The axis shows the 30/70 guide labels and the current value only: on a ~100 px
 * phone pane 10 RSI points are ~8 px, so any tick label (80, 50, 0 …) ends up under a guide label, and the
 * library pushes a guide label onto the next tick whenever the value comes close to it. Grid lines stay.
 */
export function rsiTicks(prices) {
  return prices.map(() => "");
}

/** Accessible name of the chart: "Grafic zilnic AAPL – Apple: ultimul preț 1.234,50 USD" ("Grafic de 1 minut …"). */
export function ariaLabel(inst, tf = "D") {
  const symbol = inst?.symbol ? String(inst.symbol) : "";
  const name = inst?.name ? String(inst.name) : "";
  const last = finite(inst?.last);
  let s = `Grafic ${TF_NAME[tfOf(tf)]}`;
  if (symbol) s += ` ${symbol}`;
  if (name && name !== symbol) s += ` – ${name}`;
  if (last !== null) s += `: ultimul preț ${roNum(last, precisionFor(inst))}${inst?.currency ? ` ${inst.currency}` : ""}`;
  return s;
}

/**
 * Legend entries for the active overlays that have something on screen. flags: the overlay toggles;
 * shown: {ema20, ema50, ema200, bb, ich, st} = the line has values on the current timeframe.
 * Each entry: {key, label, short, colors} (short = abbreviated label for narrow charts).
 */
export function legendItems(flags, shown) {
  const out = [];
  if (flags?.ema) {
    for (const [key, n, color] of [["ema20", 20, C.warn], ["ema50", 50, C.accent], ["ema200", 200, C.violet]]) {
      if (shown?.[key]) out.push({ key, label: `EMA ${n}`, short: String(n), colors: [color] });
    }
  }
  if (flags?.bb && shown?.bb) out.push({ key: "bb", label: "Bollinger", short: "BB", colors: [C.faint] });
  if (flags?.ichimoku && shown?.ich) out.push({ key: "ich", label: "Ichimoku", short: "Ichi", colors: [C.up, C.down] });
  if (flags?.supertrend && shown?.st) out.push({ key: "st", label: "SuperTrend", short: "ST", colors: [C.up, C.down] });
  return out;
}

/**
 * Positions of the left-side band labels: only bands/lines on screen get one (centred on their visible
 * part), sorted top-down and pushed apart to `gap` px, kept below `top` (e.g. a legend) and above the
 * bottom edge. items: [{lo, hi, label, labelColor?}]; coord(price) -> y px or null; height: pane px.
 */
export function layoutBandLabels(items, coord, height, { top = 0, labelH = LABEL_H, gap = LABEL_GAP } = {}) {
  const rows = [];
  for (const b of list(items)) {
    if (!b?.label) continue;
    const y1 = coord(b.hi), y2 = coord(b.lo);
    if (finite(y1) === null || finite(y2) === null) continue;
    const yTop = Math.max(0, Math.min(y1, y2)), yBottom = Math.min(height, Math.max(y1, y2));
    if (yTop > yBottom) continue;
    rows.push({ y: (yTop + yBottom) / 2, text: String(b.label), color: b.labelColor || C.text });
  }
  rows.sort((a, b) => a.y - b.y);
  const minY = top + labelH / 2 + 2, maxY = height - labelH / 2 - 2;
  for (let i = 0; i < rows.length; i++) {
    const floor = i === 0 ? minY : rows[i - 1].y + gap;
    if (rows[i].y < floor) rows[i].y = floor;
  }
  for (let i = rows.length - 1; i >= 0; i--) {
    const ceiling = i === rows.length - 1 ? maxY : rows[i + 1].y - gap;
    if (rows[i].y > ceiling) rows[i].y = ceiling;
  }
  return rows;
}

/* ----------------------------------------------------------------------------------------------
 * Primitives
 * -------------------------------------------------------------------------------------------- */

const LABEL_FONT = `500 ${FONT_PX}px ${FONT}`;

/**
 * ISeriesPrimitive drawing horizontal translucent bands across the full pane width, behind the candles.
 * bands: [{lo, hi, color, label, labelColor?, edge?}] — `label` is drawn at the left in small text,
 * `edge` (optional) is a 1px line color for the band's top and bottom; an item without `color` draws
 * only its label (used for level names). Labels are laid out by layoutBandLabels().
 * Extra methods: setBands(next), bands(), setInsets({top}) (keeps labels below e.g. a legend).
 */
export function bandsPrimitive(bands = []) {
  let items = list(bands);
  let insetTop = 0;
  let series = null;
  let requestUpdate = null;

  const coord = (price) => {
    const p = finite(price);
    return p === null || !series ? null : series.priceToCoordinate(p);
  };

  const fillRenderer = {
    draw(target) {
      if (!series || !items.length) return;
      target.useBitmapCoordinateSpace(({ context: ctx, bitmapSize, verticalPixelRatio: vr }) => {
        for (const b of items) {
          if (!b?.color) continue;
          const y1 = coord(b.hi), y2 = coord(b.lo);
          if (y1 === null || y2 === null) continue;
          const top = Math.round(Math.min(y1, y2) * vr);
          const height = Math.max(1, Math.round(Math.max(y1, y2) * vr) - top);
          ctx.fillStyle = b.color;
          ctx.fillRect(0, top, bitmapSize.width, height);
          if (b.edge) {
            const lw = Math.max(1, Math.round(vr));
            ctx.fillStyle = b.edge;
            ctx.fillRect(0, top, bitmapSize.width, lw);
            if (height > lw) ctx.fillRect(0, top + height - lw, bitmapSize.width, lw);
          }
        }
      });
    },
  };

  const labelRenderer = {
    draw(target) {
      if (!series || !items.length) return;
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const rows = layoutBandLabels(items, coord, mediaSize.height, { top: insetTop });
        if (!rows.length) return;
        ctx.font = LABEL_FONT;
        ctx.textBaseline = "middle";
        for (const r of rows) {
          const w = Math.ceil(ctx.measureText(r.text).width) + 10;
          const top = Math.round(r.y - LABEL_H / 2);
          ctx.fillStyle = C.labelBg;
          ctx.beginPath();
          if (ctx.roundRect) ctx.roundRect(4, top, w, LABEL_H, 3); else ctx.rect(4, top, w, LABEL_H);
          ctx.fill();
          ctx.fillStyle = r.color;
          ctx.fillText(r.text, 9, top + LABEL_H / 2 + 0.5);
        }
      });
    },
  };

  const views = [
    { zOrder: () => "bottom", renderer: () => fillRenderer },
    { zOrder: () => "top", renderer: () => labelRenderer }, // above the indicator and figure lines
  ];

  return {
    attached(param) { series = param.series; requestUpdate = param.requestUpdate; },
    detached() { series = null; requestUpdate = null; },
    updateAllViews() {},
    paneViews: () => views,
    setBands(next) { items = list(next); if (requestUpdate) requestUpdate(); },
    bands: () => items,
    setInsets({ top = 0 } = {}) {
      if (top === insetTop) return;
      insetTop = top;
      if (requestUpdate) requestUpdate();
    },
  };
}

/** Small caption in the top-left corner of a pane ("RSI 14"). */
function paneLabel(text) {
  const renderer = {
    draw(target) {
      target.useMediaCoordinateSpace(({ context: ctx }) => {
        ctx.font = `${FONT_PX}px ${FONT}`;
        ctx.textBaseline = "top";
        ctx.fillStyle = C.text;
        ctx.fillText(text, 8, 6);
      });
    },
  };
  const views = [{ zOrder: () => "top", renderer: () => renderer }];
  return { paneViews: () => views };
}

/* ----------------------------------------------------------------------------------------------
 * Chart
 * -------------------------------------------------------------------------------------------- */

function lineData(times, values) {
  return times.map((time, i) => {
    const v = finite(values?.[i]);
    return v === null ? { time } : { time, value: v };
  });
}

/** Bar i as a candle (open defaults to the close; high/low cover open and close), or whitespace without a close. */
function candleAt(b, i) {
  const time = b.t[i], c = finite(b.c[i]);
  if (c === null) return { time };
  const o = finite(b.o[i]) ?? c;
  const h = Math.max(finite(b.h[i]) ?? -Infinity, o, c);
  const l = Math.min(finite(b.l[i]) ?? Infinity, o, c);
  return { time, open: o, high: h, low: l, close: c };
}

/** Bar i's volume bar, coloured by the candle's direction (whitespace without a close or a volume). */
function volumeAt(b, i) {
  const time = b.t[i], c = finite(b.c[i]), v = finite(b.v?.[i]);
  if (c === null || v === null) return { time };
  const o = finite(b.o[i]) ?? c;
  return { time, value: v, color: c >= o ? C.volUp : C.volDown };
}

function toCandles(b) {
  const candles = [], volume = [];
  let anyVolume = false;
  for (let i = 0; i < b.t.length; i++) {
    candles.push(candleAt(b, i));
    const vol = volumeAt(b, i);
    if (vol.value > 0) anyVolume = true;
    volume.push(vol);
  }
  return { candles, volume: anyVolume ? volume : [] };
}

/** Empty room (px) right of the last bar so the newest candles are not hidden under the price-line titles. */
const rightPx = (width) => Math.round(Math.min(RIGHT_PX.max, Math.max(RIGHT_PX.min, width * RIGHT_PX.share)));

const anyValue = (...arrays) => arrays.some((a) => list(a).some((v) => finite(v) !== null));

const swatch = (colors) => (colors.length > 1 ? `linear-gradient(90deg, ${colors[0]} 50%, ${colors[1]} 50%)` : colors[0]);

/**
 * createInstrumentChart(container, {overlays?, panes?, visibleBars?: {D, W, 1m, 5m, 15m}, lib?, now?}) -> ChartHandle
 *   setData(inst, {tf: "D"|"W"})  bars + volume; W = weekly bars resampled from the daily ones
 *   setData(inst, {tf: "1m"|"5m"|"15m", bars})  the live bars of /api/quote ({t, o, h, l, c, v}); times on the
 *                                 axis (Bucharest clock); no levels, Fibonacci, figures, signals or plan lines
 *   update(bars)                  a new poll on a live timeframe: mergeBars(); the last candle and new ones go
 *                                 through series.update(); a filled hole, a bar from the future or the oldest bars
 *                                 trimmed redraw with the owner's view kept; a gap redraws from the latest bars;
 *                                 overlays and panes follow
 *   tick(price, epochSec)         a trade (Coinbase): the last candle moves, or the next one opens (applyTick)
 *   now() -> ms                   (opts.now) the clock that tells a wrong future time on live bars; Date.now
 *   setOverlays(flags)            {ema, bb, ichimoku, supertrend, levels, fib, figures, markers, plan}
 *   setPanes({rsi, macd})         indicator panes below the price pane
 *   available() -> {ema, bb, ich, st}  which line overlays the current timeframe can show (they have data):
 *                                 daily = the engine's series; weekly and live = EMA 20/50, Bollinger and
 *                                 SuperTrend computed from the bars shown, so there ich is false (EMA 200 is
 *                                 hidden too)
 *   resetView() · fit() · destroy() · chart (the Lightweight Charts IChartApi)
 * The container gets role="img" and an aria-label naming the instrument and its last price; a small legend
 * of the active overlays sits in the top-left corner of the price pane (HTML, pointer-events: none).
 */
export function createInstrumentChart(container, opts = {}) {
  const LW = opts.lib || globalThis.LightweightCharts;
  if (!LW || typeof LW.createChart !== "function") {
    throw new Error("LightweightCharts nu este încărcat (vendor/lightweight-charts.standalone.production.js)");
  }
  const { CandlestickSeries, LineSeries, HistogramSeries, LineStyle, CrosshairMode, ColorType } = LW;
  const nowSec = () => (typeof opts.now === "function" ? opts.now() : Date.now()) / 1000;

  const st = {
    inst: null, tf: "D", live: false, bars: null, pick: null, rawFirst: null, rawLast: null, prec: 2,
    destroyed: false, pendingView: false, room: 0, candleData: [],
    flags: { ...OVERLAYS, ...(opts.overlays || {}) },
    panes: { ...PANES, ...(opts.panes || {}) },
    visibleBars: { ...VISIBLE_BARS, ...(opts.visibleBars || {}) },
    shown: { ema20: false, ema50: false, ema200: false, bb: false, ich: false, st: false },
    narrow: false,
  };
  const isNarrow = () => {
    const w = container.clientWidth || 0;
    return w > 0 && w < NARROW_PX;
  };
  st.narrow = isNarrow();
  st.room = rightPx(container.clientWidth || 0);

  const chart = LW.createChart(container, {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: C.bg },
      textColor: C.text,
      fontSize: FONT_PX,
      fontFamily: FONT,
      attributionLogo: true,
      panes: { separatorColor: C.border, separatorHoverColor: "rgba(41,98,255,.3)", enableResize: true },
    },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    crosshair: {
      mode: CrosshairMode.Magnet,
      vertLine: { color: C.faint, labelBackgroundColor: C.crosshairLabel },
      horzLine: { color: C.faint, labelBackgroundColor: C.crosshairLabel },
    },
    rightPriceScale: { borderColor: C.border, entireTextOnly: true }, // no tick label cut in half at a pane edge
    timeScale: {
      borderColor: C.border,
      rightOffsetPixels: st.room,
      lockVisibleTimeRangeOnResize: true,
      tickMarkFormatter: tickLabel,
    },
    localization: { locale: "ro-RO", timeFormatter: (t) => crosshairLabel(t, st.tf) },
    handleScroll: { vertTouchDrag: false }, // vertical swipes scroll the page on phones
  });

  // Volume first so the candles draw on top of it; it lives on its own overlay scale at the bottom.
  const volume = chart.addSeries(HistogramSeries, {
    priceScaleId: "", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false,
  });
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });

  const candles = chart.addSeries(CandlestickSeries, {
    upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down,
    borderVisible: true, borderUpColor: C.up, borderDownColor: C.down,
    priceFormat: priceFormat(2),
    autoscaleInfoProvider: autoscale,
  });
  // The markers plugin already reserves pixel room above/below the bars (autoScale), so the candle
  // scale only needs small margins; the bottom one keeps the lowest candles mostly above the volume.
  // The top one grows to the legend's height while the legend is shown (see renderLegend).
  let candleTop = -1;
  const setCandleTop = (top) => {
    if (Math.abs(top - candleTop) < 0.005) return;
    candleTop = top;
    candles.priceScale().applyOptions({ scaleMargins: { top, bottom: 0.1 } });
  };
  setCandleTop(CANDLE_TOP);

  const line = (color, extra = {}) => chart.addSeries(LineSeries, {
    color, lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...extra,
  });
  const dotted = { lineWidth: 1, lineStyle: LineStyle.Dotted };
  const ov = {
    ichA: line(C.ichA, { lineWidth: 1 }), ichB: line(C.ichB, { lineWidth: 1 }),
    bbUp: line(C.faint, dotted), bbLo: line(C.faint, dotted),
    ema200: line(C.violet), ema50: line(C.accent), ema20: line(C.warn),
    stUp: line(C.up), stDown: line(C.down),
  };

  const bands = bandsPrimitive([]);
  candles.attachPrimitive(bands);
  const markers = LW.createSeriesMarkers(candles, []);

  const lines = { fib: [], plan: [], target: [] };
  let drawings = { figures: [], divergences: [] };
  const panesNow = { key: null, rsi: null, macd: null }; // macd: {hist, line, signal}

  // Accessibility: the chart is one image for assistive technology; its name is set by setData().
  const prevRole = container.getAttribute?.("role") ?? null;
  const prevLabel = container.getAttribute?.("aria-label") ?? null;
  container.setAttribute?.("role", "img");
  container.setAttribute?.("aria-label", "Grafic");

  // Legend of the active overlays (HTML over the top-left corner of the price pane).
  const doc = container.ownerDocument || globalThis.document || null;
  let legend = null;
  let prevPosition = null; // the container's inline position, when we had to change it (restored by destroy)
  if (doc && typeof doc.createElement === "function" && typeof container.appendChild === "function") {
    if (globalThis.getComputedStyle && globalThis.getComputedStyle(container).position === "static") {
      prevPosition = container.style.position;
      container.style.position = "relative";
    }
    legend = doc.createElement("div");
    legend.className = "chart-legend";
    legend.setAttribute("aria-hidden", "true");
    legend.style.cssText = "position:absolute;left:6px;top:6px;z-index:3;pointer-events:none;display:none;box-sizing:border-box;"
      + `padding:2px 6px;border-radius:4px;background:${C.legendBg};color:${C.text};font:${FONT_PX}px/16px ${FONT};`
      + "white-space:nowrap;overflow:hidden";
    container.appendChild(legend);
  }

  /* ---- price lines ---- */

  function clearLines(group) {
    for (const l of lines[group]) candles.removePriceLine(l);
    lines[group] = [];
  }
  function addLine(group, price, title, color, lineStyle, axisLabelVisible = true) {
    const p = finite(price);
    if (p === null) return;
    lines[group].push(candles.createPriceLine({ price: p, title, color, lineStyle, lineWidth: 1, axisLabelVisible }));
  }

  /* ---- autoscale: keep the plan (and figure targets) in view while the latest bars are on screen ---- */

  function plan() {
    const p = st.inst?.advice?.plan;
    return isObject(p) ? p : null;
  }
  function extraPrices() {
    const n = st.bars ? st.bars.t.length : 0;
    if (!n || !st.inst || st.live) return []; // live timeframes draw no plan or targets: the candles get the height
    const range = chart.timeScale().getVisibleLogicalRange();
    if (range && range.to < n - 1.5) return []; // browsing history: let the candles use the full height
    const out = [];
    const p = st.flags.plan ? plan() : null;
    if (p) for (const k of ["entry", "entry_alt", "stop", "t1", "t2"]) out.push(finite(p[k]));
    if (st.flags.figures) for (const f of list(st.inst.figures)) if (TARGET_STATES.has(f?.state)) out.push(finite(f.target));
    return out.filter((v) => v !== null);
  }
  function autoscale(base) {
    const res = base();
    if (!res || !res.priceRange) return res;
    const extra = extraPrices();
    if (!extra.length) return res;
    let { minValue, maxValue } = res.priceRange;
    for (const p of extra) { if (p < minValue) minValue = p; if (p > maxValue) maxValue = p; }
    return { ...res, priceRange: { minValue, maxValue } };
  }
  const refreshAutoscale = () => candles.applyOptions({ autoscaleInfoProvider: autoscale });

  /* ---- line overlays ---- */

  function loadOverlays() {
    const T = st.bars.t;
    let src;
    if (st.tf !== "D") { // weekly and live bars: computed here (the engine sends daily series only)
      const w = weeklyOverlays(st.bars);
      src = { ema20: w.ema20, ema50: w.ema50, ema200: [], bbUp: w.bbUp, bbLo: w.bbLo, ichA: [], ichB: [], st: w.st, stDir: w.stDir };
    } else {
      const o = isObject(st.inst?.overlays) ? st.inst.overlays : {};
      const p = st.pick;
      src = {
        ema20: p(o.ema20), ema50: p(o.ema50), ema200: p(o.ema200), bbUp: p(o.bb_up), bbLo: p(o.bb_lo),
        ichA: p(o.ich_a), ichB: p(o.ich_b), st: p(o.st), stDir: p(o.st_dir),
      };
    }
    for (const k of ["ema20", "ema50", "ema200", "bbUp", "bbLo", "ichA", "ichB"]) {
      ov[k].setData(src[k].length ? lineData(T, src[k]) : []);
    }
    const side = (want) => T.map((time, i) => {
      const v = finite(src.st[i]);
      return v !== null && Math.sign(finite(src.stDir[i]) ?? 0) === want ? { time, value: v } : { time };
    });
    ov.stUp.setData(src.st.length ? side(1) : []);
    ov.stDown.setData(src.st.length ? side(-1) : []);
    st.shown = {
      ema20: anyValue(src.ema20), ema50: anyValue(src.ema50), ema200: anyValue(src.ema200),
      bb: anyValue(src.bbUp, src.bbLo), ich: anyValue(src.ichA, src.ichB), st: anyValue(src.st),
    };
  }

  function applyOverlayVisibility() {
    const f = st.flags, computed = st.tf !== "D";
    const visible = {
      ema20: f.ema, ema50: f.ema, ema200: f.ema && !computed, bbUp: f.bb, bbLo: f.bb,
      ichA: f.ichimoku && !computed, ichB: f.ichimoku && !computed, stUp: f.supertrend, stDown: f.supertrend,
    };
    for (const [k, s] of Object.entries(ov)) s.applyOptions({ visible: !!visible[k] });
  }

  function available() {
    const s = st.shown;
    return { ema: s.ema20 || s.ema50 || s.ema200, bb: s.bb, ich: s.ich, st: s.st };
  }

  /* ---- legend ---- */

  function legendNodes(items, mode) {
    const nodes = [];
    const text = (t) => doc.createTextNode(t);
    const chip = (colors, label) => {
      const span = doc.createElement("span");
      const sw = doc.createElement("span");
      sw.style.cssText = `display:inline-block;width:10px;height:3px;border-radius:2px;margin-right:4px;vertical-align:middle;background:${swatch(colors)}`;
      span.append(sw, text(label));
      return span;
    };
    if (mode === "short") {
      const emas = items.filter((i) => i.key.startsWith("ema"));
      const rest = items.filter((i) => !i.key.startsWith("ema"));
      const groups = [];
      if (emas.length) {
        const g = doc.createElement("span");
        g.append(text("EMA"));
        for (const e of emas) g.append(text(" "), chip(e.colors, e.short));
        groups.push(g);
      }
      for (const r of rest) groups.push(chip(r.colors, r.short));
      groups.forEach((g, i) => { if (i) nodes.push(text(" · ")); nodes.push(g); });
    } else {
      items.forEach((it, i) => { if (i) nodes.push(text(" · ")); nodes.push(chip(it.colors, it.label)); });
    }
    return nodes;
  }

  function renderLegend() {
    if (!legend) return;
    const items = st.inst ? legendItems(st.flags, st.shown) : [];
    if (!items.length) {
      legend.style.display = "none";
      bands.setInsets({ top: 0 });
      setCandleTop(CANDLE_TOP);
      return;
    }
    const maxWidth = Math.max(80, (chart.timeScale().width() || container.clientWidth || 0) - 12);
    legend.style.display = "block";
    legend.style.maxWidth = `${maxWidth}px`;
    for (const mode of ["full", "short", "wrap"]) {
      legend.replaceChildren(...legendNodes(items, mode === "wrap" ? "short" : mode));
      legend.style.whiteSpace = mode === "wrap" ? "normal" : "nowrap";
      if (mode === "wrap" || legend.scrollWidth <= maxWidth) break;
    }
    // Keep the legend's strip free: band labels start below it, and the price scale's top margin covers it,
    // so candles and the autoscaled plan / target lines (and their titles) never sit under the legend.
    const strip = 6 + (legend.offsetHeight || 20);
    bands.setInsets({ top: strip });
    const paneHeight = chart.paneSize?.(0)?.height || 0;
    setCandleTop(paneHeight > 0 ? Math.min(0.3, Math.max(CANDLE_TOP, (strip + 4) / paneHeight)) : CANDLE_TOP);
  }

  /* ---- levels, drawings, markers, plan ---- */

  // The daily overlays (levels, Fibonacci, figures, signals, plan) belong to the daily analysis: 1Z and 1S only.
  const dailyOnly = (flag) => !!flag && !st.live;

  function renderLevels() {
    const items = [];
    if (dailyOnly(st.flags.levels)) {
      for (const z of list(st.inst?.levels?.zones)) {
        const lo = finite(z?.lo), hi = finite(z?.hi);
        if (lo === null || hi === null) continue;
        const support = String(z.kind).toUpperCase() === "S";
        const touches = finite(z.touches);
        items.push({
          lo: Math.min(lo, hi), hi: Math.max(lo, hi),
          color: support ? C.zoneS : C.zoneR,
          edge: support ? C.zoneSEdge : C.zoneREdge,
          label: (support ? "Suport" : "Rezistență") + (touches ? ` · ${touchesRo(touches)}` : ""),
          labelColor: support ? C.up : C.down,
        });
      }
    }
    clearLines("fib");
    const fib = dailyOnly(st.flags.fib) ? st.inst?.levels?.fib : null;
    if (isObject(fib) && isObject(fib.levels)) {
      for (const [key, value] of Object.entries(fib.levels)) {
        const price = finite(value);
        if (price === null) continue;
        const title = `Fib ${String(key).replace(".", ",")}%`;
        const key3 = KEY_FIB.has(key);
        const onAxis = key3 && !st.narrow; // phones: no fib labels on the crowded price axis
        addLine("fib", price, title, C.violet, LineStyle.Dashed, onAxis);
        // A price line shows its title only together with its axis label, so the other levels are named
        // on the left; on phones only the three key levels get a name there.
        if (!onAxis && (key3 || !st.narrow)) items.push({ lo: price, hi: price, color: null, label: title, labelColor: C.violet });
      }
    }
    bands.setBands(items);
  }

  function segment(a, b, color, lineStyle, lineWidth) {
    const pts = segmentPoints(a, b, st.bars.t, { weekly: st.tf === "W", first: st.rawFirst, last: st.rawLast });
    if (!pts) return null;
    const s = chart.addSeries(LineSeries, {
      color, lineWidth, lineStyle, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
    });
    s.setData(pts);
    return s;
  }

  function renderDrawings() {
    for (const s of [...drawings.figures, ...drawings.divergences]) chart.removeSeries(s);
    drawings = { figures: [], divergences: [] };
    if (st.bars && st.bars.t.length && st.inst && !st.live) {
      for (const f of list(st.inst.figures)) {
        const pts = list(f?.points);
        for (let i = 1; i < pts.length; i++) drawings.figures.push(segment(pts[i - 1], pts[i], C.figure, LineStyle.Solid, 1.5));
        // neckline = the neckline of a double / H&S or the upper boundary of a triangle, rectangle or flag;
        // line2 = the lower boundary of those (null otherwise). Both are [t0, p0, t1, p1].
        for (const edge of [list(f?.neckline), list(f?.line2)]) {
          if (edge.length >= 4) drawings.figures.push(segment([edge[0], edge[1]], [edge[2], edge[3]], C.figure, LineStyle.Solid, 1.5));
        }
      }
      for (const d of list(st.inst.divergences)) drawings.divergences.push(segment(d?.a, d?.b, C.violet, LineStyle.Dashed, 1));
      drawings.figures = drawings.figures.filter(Boolean);
      drawings.divergences = drawings.divergences.filter(Boolean);
    }
    applyDrawingVisibility();
  }

  function applyDrawingVisibility() {
    for (const s of drawings.figures) s.applyOptions({ visible: !!st.flags.figures });
    // There is no separate divergence flag: divergence lines belong to the signals ("Semnale" = markers).
    for (const s of drawings.divergences) s.applyOptions({ visible: !!st.flags.markers });
    clearLines("target");
    if (dailyOnly(st.flags.figures)) {
      for (const f of list(st.inst?.figures)) {
        if (TARGET_STATES.has(f?.state)) addLine("target", f.target, "Țintă figură", C.figure, LineStyle.Dashed);
      }
    }
  }

  // Marker texts use the chart font; measured once per label to find colliding texts.
  let measureCtx;
  const textWidth = new Map();
  const measure = (text) => {
    let w = textWidth.get(text);
    if (w === undefined) {
      if (measureCtx === undefined) measureCtx = doc?.createElement?.("canvas")?.getContext?.("2d") ?? null;
      if (measureCtx) measureCtx.font = `${FONT_PX}px ${FONT}`;
      w = measureCtx ? measureCtx.measureText(text).width : text.length * 7;
      textWidth.set(text, w);
    }
    return w;
  };
  const barSpacing = () => {
    const ts = chart.timeScale();
    const r = ts.getVisibleLogicalRange();
    return r && r.to > r.from && ts.width() > 0 ? ts.width() / (r.to - r.from) : ts.options().barSpacing;
  };

  // Label centre of a marker the way the markers plugin places it: shape size f = bar spacing clamped to
  // 12..30 px, margin 3 px; the text sits past the shape (above the high / below the low) and every marker
  // stacked on the same bar side moves the next one by 1.2 font + f + margin.
  const labelAt = (T, bars) => {
    const spacing = barSpacing();
    const f = 2 * Math.floor(Math.ceil(Math.min(30, Math.max(12, spacing))) / 2), r = 3, e = FONT_PX;
    return (m, k) => {
      const i = indexOfTime(T, m.time), bar = bars[i];
      if (!bar || bar.high === undefined) return null;
      const above = m.position === "aboveBar";
      const y = candles.priceToCoordinate(above ? bar.high : bar.low);
      if (finite(y) === null) return null;
      const step = k * (1.2 * e + f + r);
      return { x: i * spacing, y: above ? y - f - 0.6 * e - step : y + f + r + 0.6 * e + step };
    };
  };

  function renderMarkers() {
    const T = st.bars ? st.bars.t : [];
    const marks = dailyOnly(st.flags.markers) ? buildMarkers(st.inst?.markers, T, { weekly: st.tf === "W" }) : [];
    markers.setMarkers(marks.length ? declutterMarkers(marks, labelAt(T, st.candleData), measure) : marks);
  }

  // Scrolling and zooming move the labels (the price scale autoscales too): re-check collisions once the
  // chart has redrawn, at most once per frame. Without frames (node) it runs at once.
  let markerFrame = 0;
  const scheduleMarkers = () => {
    const raf = globalThis.requestAnimationFrame;
    if (!raf) { if (!st.destroyed && st.inst) renderMarkers(); return; }
    if (markerFrame || st.destroyed) return;
    markerFrame = raf(() => raf(() => { markerFrame = 0; if (!st.destroyed && st.inst) renderMarkers(); }));
  };
  const onRange = () => {
    if (!st.destroyed && st.inst && st.flags.markers) scheduleMarkers();
  };
  chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);

  function renderPlan() {
    clearLines("plan");
    const p = dailyOnly(st.flags.plan) ? plan() : null;
    if (!p) return;
    addLine("plan", p.entry, "Intrare", C.accent, LineStyle.Solid);
    addLine("plan", p.entry_alt, "Intrare alt.", C.accent, LineStyle.Dotted);
    addLine("plan", p.stop, "Stop", C.down, LineStyle.Dashed);
    addLine("plan", p.t1, "Țintă 1", C.up, LineStyle.Dashed);
    addLine("plan", p.t2, "Țintă 2", C.up, LineStyle.Dashed);
  }

  /* ---- indicator panes (RSI, MACD) ---- */

  function paneValues() {
    if (st.tf !== "D") { // weekly and live bars: computed from the bars shown
      const m = macd(st.bars.c);
      return { rsi: rsi(st.bars.c), macd: m.macd, signal: m.signal, hist: m.hist };
    }
    const p = isObject(st.inst?.panes) ? st.inst.panes : {};
    return { rsi: st.pick(p.rsi), macd: st.pick(p.macd), signal: st.pick(p.macd_signal), hist: st.pick(p.macd_hist) };
  }

  /**
   * (Re)create the pane series only when the set of panes changes, so heights the user dragged survive.
   * Without bars (setData(null), no instrument yet) there are no indicator panes at all.
   */
  function buildPanes() {
    const hasBars = !!(st.bars && st.bars.t.length);
    const want = { rsi: hasBars && !!st.panes.rsi, macd: hasBars && !!st.panes.macd };
    const key = `${want.rsi ? "rsi" : ""}|${want.macd ? "macd" : ""}`;
    if (key === panesNow.key) return;
    const old = [panesNow.rsi, panesNow.macd?.hist, panesNow.macd?.line, panesNow.macd?.signal].filter(Boolean);
    for (const s of old) chart.removeSeries(s);
    panesNow.rsi = null;
    panesNow.macd = null;
    const base = { priceLineVisible: false, crosshairMarkerVisible: false };
    let pane = 1;
    if (want.rsi) {
      const s = chart.addSeries(LineSeries, {
        ...base, color: C.violet, lineWidth: 1.5, lastValueVisible: true,
        priceFormat: {
          type: "custom", minMove: 0.1, tickmarksFormatter: rsiTicks,
          formatter: (p) => roNum(p, Math.abs(p - Math.round(p)) < 1e-6 ? 0 : 1),
        },
        autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }),
      }, pane);
      for (const level of RSI_GUIDES) {
        s.createPriceLine({
          price: level, color: C.faint, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true,
          axisLabelColor: C.border, axisLabelTextColor: C.text, title: "",
        });
      }
      // Room above 100 for the caption and below 0 for the tick labels, which a short phone pane would clip.
      s.priceScale().applyOptions({ scaleMargins: { top: 0.2, bottom: 0.15 } });
      s.attachPrimitive(paneLabel("RSI 14"));
      panesNow.rsi = s;
      pane += 1;
    }
    if (want.macd) {
      const hist = chart.addSeries(HistogramSeries, { ...base, lastValueVisible: false }, pane);
      const lineS = chart.addSeries(LineSeries, { ...base, color: C.accent, lineWidth: 1.5, lastValueVisible: true }, pane);
      const signal = chart.addSeries(LineSeries, { ...base, color: C.warn, lineWidth: 1.5, lastValueVisible: true }, pane);
      hist.priceScale().applyOptions({ scaleMargins: { top: 0.2, bottom: 0.08 } });
      hist.attachPrimitive(paneLabel("MACD 12 26 9"));
      panesNow.macd = { hist, line: lineS, signal };
    }
    panesNow.key = key;
    const panes = chart.panes();
    const extra = panes.length - 1;
    panes.forEach((p, i) => p.setStretchFactor(i === 0 ? 1 - PANE_SHARE * extra : PANE_SHARE));
  }

  function fillPanes() {
    const T = st.bars ? st.bars.t : [];
    const values = T.length ? paneValues() : null;
    if (panesNow.rsi) panesNow.rsi.setData(values ? lineData(T, values.rsi) : []);
    if (panesNow.macd) {
      const { hist, line: lineS, signal } = panesNow.macd;
      const fmt = priceFormat(st.prec);
      for (const s of [hist, lineS, signal]) s.applyOptions({ priceFormat: fmt });
      hist.setData(values ? T.map((time, i) => {
        const v = finite(values.hist[i]);
        return v === null ? { time } : { time, value: v, color: v >= 0 ? C.histUp : C.histDown };
      }) : []);
      lineS.setData(values ? lineData(T, values.macd) : []);
      signal.setData(values ? lineData(T, values.signal) : []);
    }
  }

  /* ---- view ---- */

  /**
   * Default view: the last 160 daily / 104 weekly / 120 one- and five-minute / 104 fifteen-minute bars, plus
   * `rightPx` of empty room after the last bar.
   */
  function resetView() {
    const n = st.bars ? st.bars.t.length : 0;
    if (!n) return;
    const ts = chart.timeScale();
    const width = ts.width();
    if (!(container.clientWidth > 0) || !(width > 0)) { st.pendingView = true; return; }
    st.pendingView = false;
    const count = Math.min(n, Math.max(10, st.visibleBars[st.tf] || VISIBLE_BARS[st.tf]));
    st.room = rightPx(width);
    const spacing = Math.max(0.5, (width - st.room) / count);
    ts.applyOptions({ rightOffsetPixels: st.room });
    ts.setVisibleLogicalRange({ from: n - count - 0.5, to: n - 0.5 + st.room / spacing });
  }

  const onSize = () => {
    if (st.destroyed) return;
    const narrow = isNarrow();
    if (narrow !== st.narrow) {
      st.narrow = narrow;
      if (st.inst) renderLevels();
    }
    if (st.pendingView && container.clientWidth > 0) {
      // First real size (the container was hidden): the library applies its own initial right offset
      // during this resize, so set the default view on the next frame, after it.
      st.pendingView = false;
      (globalThis.requestAnimationFrame || setTimeout)(() => { if (!st.destroyed) resetView(); });
    } else {
      // Phone rotation: keep the room after the last bar in pixels. With the latest bar on screen the
      // library re-anchors it with the new room; while browsing history the visible range is kept.
      const ts = chart.timeScale();
      const width = ts.width();
      const room = rightPx(width);
      if (width > 0 && room !== st.room) {
        const range = ts.getVisibleLogicalRange();
        const n = st.bars ? st.bars.t.length : 0;
        const atEnd = !range || range.to >= n - 1;
        st.room = room;
        ts.applyOptions({ rightOffsetPixels: room });
        if (range && !atEnd) ts.setVisibleLogicalRange(range);
      }
      onRange(); // the visible range is kept on resize, so the bar spacing (and the marker labels) move
    }
    renderLegend();
  };
  chart.timeScale().subscribeSizeChange(onSize);

  // Dragging the separator below the price pane changes its height but not the chart's: keep the legend's
  // strip (the price scale's top margin) right then too.
  let paneObserver = null;
  const observePane = () => {
    if (paneObserver || typeof globalThis.ResizeObserver !== "function") return;
    const el = chart.panes()[0]?.getHTMLElement?.();
    if (!el) return;
    paneObserver = new globalThis.ResizeObserver(() => { if (!st.destroyed) renderLegend(); });
    paneObserver.observe(el);
  };
  observePane();

  /* ---- handle ---- */

  /** The aria-label; on a live timeframe it names the last live price. */
  function label() {
    const n = st.bars ? st.bars.t.length : 0;
    const last = st.live && n ? finite(st.bars.c[n - 1]) : null;
    container.setAttribute?.("aria-label", ariaLabel(last !== null ? { ...st.inst, last } : st.inst, st.tf));
  }

  /** Candles and volume from st.bars (a full redraw). */
  function drawBars() {
    const data = toCandles(st.bars);
    st.candleData = data.candles;
    st.hasVolume = data.volume.length > 0;
    candles.setData(data.candles);
    volume.setData(data.volume);
  }

  function setData(inst, { tf = "D", bars = null } = {}) {
    if (st.destroyed) return;
    st.inst = isObject(inst) ? inst : null;
    st.tf = tfOf(tf);
    st.live = LIVE.has(st.tf);
    const daily = cleanBars(st.inst?.bars);
    if (st.live) {
      const b = cleanBars(bars);
      st.bars = { t: b.t, o: b.o, h: b.h, l: b.l, c: b.c, v: b.v };
    } else {
      st.bars = st.tf === "W" ? resampleWeekly(st.inst?.bars) : daily;
    }
    st.pick = daily.pick;
    st.rawFirst = daily.t.length ? daily.t[0] : null;
    st.rawLast = daily.t.length ? daily.t[daily.t.length - 1] : null;
    st.prec = precisionFor(st.inst);
    st.narrow = isNarrow();
    chart.timeScale().applyOptions({ timeVisible: st.live, secondsVisible: false });
    candles.applyOptions({ priceFormat: priceFormat(st.prec) });
    drawBars();
    loadOverlays();
    applyOverlayVisibility();
    renderLevels();
    renderDrawings();
    renderMarkers();
    renderPlan();
    buildPanes();
    fillPanes();
    refreshAutoscale();
    resetView();
    renderLegend();
    label();
    observePane();
    scheduleMarkers(); // labels again once the new view and price scale are drawn
  }

  /**
   * After a redraw of a live timeframe, the same bars stay in view: with the latest bar in view it stays there, the
   * zoom unchanged (as the library scrolls for a new bar); a view back in time keeps the bar at its right edge in place.
   */
  function keepView(range, old, next) {
    const oldN = old.t.length;
    const n = next.t.length;
    let shift = n - oldN;
    if (range.to < oldN - 1) {
      const i = Math.max(0, Math.min(oldN - 1, Math.round(range.to)));
      let j = n - 1;
      while (j > 0 && next.t[j] > old.t[i]) j -= 1;                 // the same time (or the one before it) now
      shift = j - i;
    }
    chart.timeScale().setVisibleLogicalRange({ from: range.from + shift, to: range.to + shift });
  }

  /**
   * A live timeframe drawn again from scratch (see mergeBars): a gap since the last poll (a new picture, from the
   * latest bars), or a filled hole, a bar from the future dropped, the oldest bars trimmed, a bar the library would
   * not take (the owner's view kept: keep = the bars the view was on).
   */
  function redrawLive(bars, { keep = null } = {}) {
    const range = keep?.t.length ? chart.timeScale().getVisibleLogicalRange() : null;
    st.bars = bars;
    drawBars();
    loadOverlays();
    buildPanes();
    fillPanes();
    if (range && bars.t.length) keepView(range, keep, bars);
    else resetView();
    renderLegend();
    label();
  }

  /** A new poll of /api/quote on a live timeframe (see mergeBars): the last candle moves, new ones are added. */
  function update(bars) {
    if (st.destroyed || !st.live || !st.bars) return;
    const before = st.bars;
    const m = mergeBars(before, bars, { max: MAX_LIVE_BARS, nowSec: nowSec() });
    if (m.reset) {
      redrawLive(m.bars, { keep: m.replaced ? null : before });
      return;
    }
    if (!m.updates.length) return;
    st.bars = m.bars;
    try {
      for (const i of m.updates) {
        candles.update(candleAt(st.bars, i));
        if (st.hasVolume) volume.update(volumeAt(st.bars, i));
      }
    } catch {
      redrawLive(st.bars, { keep: before }); // the library refused a bar (out of order): draw everything again
      return;
    }
    loadOverlays();
    fillPanes();
    renderLegend();
    label();
  }

  /** A trade on a live timeframe (the Coinbase feed, at most once a second): see applyTick. */
  function tick(price, epochSec) {
    if (st.destroyed || !st.live || !st.bars || !st.bars.t.length) return;
    const before = st.bars;
    const r = applyTick(before, price, epochSec, TF_STEP[st.tf], { nowSec: nowSec() });
    if (r.index === null) return;
    st.bars = r.bars;
    try {
      candles.update(candleAt(st.bars, r.index));
      if (r.added && st.hasVolume) volume.update(volumeAt(st.bars, r.index));
    } catch {
      redrawLive(st.bars, { keep: before });
    }
  }

  function setOverlays(flags = {}) {
    if (st.destroyed) return;
    st.flags = { ...st.flags, ...flags };
    if (!st.inst || !st.bars) return;
    applyOverlayVisibility();
    renderLevels();
    applyDrawingVisibility();
    renderMarkers();
    renderPlan();
    refreshAutoscale();
    renderLegend();
    scheduleMarkers(); // the plan / target lines can change the price scale
  }

  function setPanes(flags = {}) {
    if (st.destroyed) return;
    st.panes = { ...st.panes, ...flags };
    buildPanes();
    fillPanes();
  }

  function fit() {
    if (!st.destroyed) chart.timeScale().fitContent();
  }

  function destroy() {
    if (st.destroyed) return;
    st.destroyed = true;
    chart.timeScale().unsubscribeSizeChange(onSize);
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    paneObserver?.disconnect();
    chart.remove();
    legend?.remove();
    if (prevPosition !== null) container.style.position = prevPosition;
    if (prevRole === null) container.removeAttribute?.("role"); else container.setAttribute?.("role", prevRole);
    if (prevLabel === null) container.removeAttribute?.("aria-label"); else container.setAttribute?.("aria-label", prevLabel);
  }

  return {
    chart, setData, update, tick, setOverlays, setPanes, available, fit, destroy,
    resetView: () => { if (!st.destroyed) resetView(); },
  };
}
