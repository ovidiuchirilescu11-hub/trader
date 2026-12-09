import test from "node:test";
import assert from "node:assert/strict";
import {
  resampleWeekly, weekStart, buildMarkers, declutterMarkers, tickLabel, crosshairLabel, precisionFor, touchesRo,
  rsiTicks, ariaLabel, legendItems, layoutBandLabels, segmentPoints, supertrend, weeklyOverlays, rsi, macd,
  bandsPrimitive, createInstrumentChart,
} from "../lib/chart.js";

const day = 86400;

test("weekly resample", () => {
  const day = 86400;
  const mon = Date.parse("2026-11-30T00:00:00Z") / 1000;            // Monday
  const t = [0, 1, 2, 3, 4, 7, 8].map(i => mon + i * day);          // Mon..Fri, next Mon, Tue
  const bars = { t, o: [1,2,3,4,5,6,7], h: [2,3,4,9,6,7,8], l: [0,1,2,3,4,5,6], c: [2,3,4,5,6,7,8], v: [1,1,1,1,1,1,1] };
  const w = resampleWeekly(bars);
  assert.deepEqual(w.t, [mon, mon + 7 * day]);
  assert.deepEqual(w.o, [1, 6]); assert.deepEqual(w.h, [9, 8]);
  assert.deepEqual(w.l, [0, 5]); assert.deepEqual(w.c, [6, 8]); assert.deepEqual(w.v, [5, 2]);
});

test("weekly resample keys a week that starts mid-week by its Monday", () => {
  const mon = Date.parse("2026-11-30T00:00:00Z") / 1000;            // Monday
  const t = [2, 3, 4, 7].map(i => mon + i * day);                   // Wed, Thu, Fri, next Mon
  const w = resampleWeekly({ t, o: [10, 11, 12, 13], h: [11, 15, 13, 14], l: [9, 10, 8, 12], c: [11, 12, 13, 14], v: [5, 5, 5, 5] });
  assert.deepEqual(w.t, [mon, mon + 7 * day]);
  assert.deepEqual(w.o, [10, 13]); assert.deepEqual(w.h, [15, 14]);
  assert.deepEqual(w.l, [8, 12]); assert.deepEqual(w.c, [13, 14]); assert.deepEqual(w.v, [15, 5]);
});

test("weekly resample handles null volume (sum of known values, null when none)", () => {
  const mon = Date.parse("2026-11-30T00:00:00Z") / 1000;
  const t = [0, 1, 2, 7, 8].map(i => mon + i * day);
  const bars = { t, o: [1, 1, 1, 1, 1], h: [1, 1, 1, 1, 1], l: [1, 1, 1, 1, 1], c: [1, 1, 1, 1, 1], v: [null, 4, null, null, null] };
  assert.deepEqual(resampleWeekly(bars).v, [4, null]);
  const noVolume = resampleWeekly({ t, o: bars.o, h: bars.h, l: bars.l, c: bars.c });
  assert.deepEqual(noVolume.v, [null, null]);
});

test("weekly resample: Sunday belongs to the week that started on Monday; unsorted and duplicate days are cleaned", () => {
  const mon = Date.parse("2026-11-30T00:00:00Z") / 1000;
  const sun = mon + 6 * day;
  assert.equal(weekStart(sun), mon);
  assert.equal(weekStart(mon + 7 * day), mon + 7 * day);
  assert.equal(weekStart(mon + 3 * day + 3600 * 15), mon);         // intraday time keeps the same week
  const t = [mon + 7 * day, sun, mon, mon];                          // next Mon, Sun, Mon (duplicate)
  const w = resampleWeekly({ t, o: [7, 6, 1, 2], h: [7, 6, 1, 3], l: [7, 6, 1, 2], c: [7, 6, 1, 2.5], v: [1, 1, 1, 1] });
  assert.deepEqual(w.t, [mon, mon + 7 * day]);
  assert.deepEqual(w.o, [2, 7]);                                     // duplicate Monday: the last copy wins
  assert.deepEqual(w.c, [6, 7]); assert.deepEqual(w.v, [2, 1]);
});

test("weekly resample of empty input", () => {
  assert.deepEqual(resampleWeekly({ t: [], o: [], h: [], l: [], c: [], v: [] }), { t: [], o: [], h: [], l: [], c: [], v: [] });
  assert.deepEqual(resampleWeekly(null), { t: [], o: [], h: [], l: [], c: [], v: [] });
});

test("markers: shapes by kind/dir, 18-char labels, sorted, at most 40, snapped to bars", () => {
  const t0 = Date.parse("2026-11-02T00:00:00Z") / 1000;              // Monday
  const times = Array.from({ length: 60 }, (_, i) => t0 + i * day);
  const list = [
    { t: times[5], kind: "structure", id: "bos_up", label: "Rupere de structură în sus (BOS)", dir: 1 },
    { t: times[2], kind: "candle", id: "hammer", label: "Ciocan", dir: 1 },
    { t: times[3], kind: "candle", id: "shooting_star", label: "Stea căzătoare", dir: -1 },
    { t: times[4], kind: "divergence", id: "div_rsi_bear", label: "Divergență negativă RSI", dir: -1 },
    { t: times[4] + 3600, kind: "figure", id: "double_bottom", label: "Dublu fund", dir: 1 },
    { t: times[6], kind: "structure", id: "choch_down", label: "Schimbare de caracter", dir: -1 },
  ];
  const m = buildMarkers(list, times);
  assert.deepEqual(m.map(x => x.time), [times[2], times[3], times[4], times[4], times[5], times[6]]);
  assert.deepEqual(m[0], { time: times[2], shape: "arrowUp", position: "belowBar", color: "#26a69a", text: "Ciocan" });
  assert.deepEqual(m[1], { time: times[3], shape: "arrowDown", position: "aboveBar", color: "#ef5350", text: "Stea căzătoare" });
  // circles use the light blue (#5b8cff, 5.7:1 on the chart background) and sit above / below by direction,
  // structure markers included (inside the bar they covered the candle bodies)
  assert.deepEqual([m[2].shape, m[2].position, m[2].color], ["circle", "aboveBar", "#5b8cff"]);
  assert.deepEqual([m[3].shape, m[3].position], ["circle", "belowBar"]);
  assert.deepEqual([m[4].shape, m[4].position, m[4].color], ["circle", "belowBar", "#5b8cff"]);
  assert.deepEqual([m[5].shape, m[5].position], ["circle", "aboveBar"]);
  assert.equal(m[4].text, "Rupere de structu…");
  assert.equal(m[4].text.length, 18);

  const many = times.map((t, i) => ({ t, kind: "candle", label: "x" + i, dir: 1 }));
  const kept = buildMarkers(many, times);
  assert.equal(kept.length, 40);
  assert.equal(kept[0].time, times[20]);                             // the 40 most recent
  assert.equal(kept[39].time, times[59]);

  assert.deepEqual(buildMarkers([{ t: t0 - 5 * day, kind: "candle", label: "vechi", dir: 1 }], times), []);
  assert.deepEqual(buildMarkers(null, times), []);
  assert.deepEqual(buildMarkers("oops", times), []);
  assert.deepEqual(buildMarkers([null, 3, { t: "x" }], times), []);
});

test("marker labels that would overlap a more recent label are blanked, whichever side of the bars they are on", () => {
  const mk = (time, position, y, text = "abcdefghij") => ({ time, shape: "circle", position, color: "#5b8cff", text, y });
  const list = [
    mk(10, "belowBar", 300), mk(12, "belowBar", 300), mk(12, "aboveBar", 100),
    mk(30, "belowBar", 300), mk(30, "belowBar", 300, "stacked"),                 // stacked: the second sits 30 px lower
    mk(40, "aboveBar", 200, "Stea căzătoare"), mk(42, "belowBar", 205, "Engulfing de cump…"), // above vs below a higher bar
    mk(50, "belowBar", null),                                                     // cannot be placed: keeps its text
  ];
  const ks = [];
  const at = (px) => (m, k) => { ks.push(k); return m.y === null ? null : { x: m.time * px, y: m.y + k * 30 }; };
  const out = declutterMarkers(list, at(8), (s) => s.length * 6, { textH: 12 });   // 8 px per bar, 6 px per character
  assert.deepEqual(out.map(m => m.text), ["", "abcdefghij", "abcdefghij", "abcdefghij", "stacked", "", "Engulfing de cump…", "abcdefghij"]);
  assert.deepEqual(ks, [0, 0, 0, 0, 1, 0, 0, 0]);                    // place in the stack of the same bar and side
  assert.equal(list[0].text, "abcdefghij");                          // input untouched
  assert.equal(out[0].shape, "circle");                              // the shape stays
  assert.ok(declutterMarkers(list, at(60), (s) => s.length * 6).every(m => m.text)); // zoomed in: everything fits
});

test("markers on the weekly chart move to the week containing them", () => {
  const mon = Date.parse("2026-11-30T00:00:00Z") / 1000;
  const weeks = [mon - 7 * day, mon];
  const m = buildMarkers([{ t: mon + 3 * day, kind: "candle", label: "Ciocan", dir: 1 },
                          { t: mon - 3 * day, kind: "structure", label: "BOS", dir: 1 }], weeks, { weekly: true });
  assert.deepEqual(m.map(x => x.time), [mon - 7 * day, mon]);
});

test("Romanian tick marks and crosshair dates", () => {
  const t = Date.parse("2026-12-07T00:00:00Z") / 1000;
  assert.equal(tickLabel(t, 2), "7 dec");                            // day of month
  assert.equal(tickLabel(Date.parse("2026-01-05T00:00:00Z") / 1000, 0), "ian 2026");   // year
  assert.equal(tickLabel(Date.parse("2026-03-02T00:00:00Z") / 1000, 1), "mar");        // month
  assert.equal(tickLabel(Date.parse("2026-01-02T00:00:00Z") / 1000, 1), "ian 2026");   // January month mark carries the year
  assert.equal(tickLabel(Date.parse("2026-09-01T00:00:00Z") / 1000, 1), "sept");
  assert.equal(crosshairLabel(Date.parse("2026-12-04T00:00:00Z") / 1000, "D"), "vin, 4 dec 2026");
  assert.equal(crosshairLabel(Date.parse("2026-11-30T00:00:00Z") / 1000, "W"), "săpt. 30 nov 2026");
  assert.equal(crosshairLabel(Date.parse("2026-12-06T00:00:00Z") / 1000, "D"), "dum, 6 dec 2026");
  assert.equal(crosshairLabel(null, "D"), "");
});

test("price-axis decimals follow the ATR", () => {
  assert.equal(precisionFor({ atr: 4.04, last: 138 }), 2);           // stocks
  assert.equal(precisionFor({ atr: 0.0074, last: 1.087 }), 4);       // EUR/USD
  assert.equal(precisionFor({ atr: 2398, last: 47270 }), 2);         // never fewer than 2
  assert.equal(precisionFor({ atr: 0.025, last: 1.33 }), 3);
  assert.equal(precisionFor({ last: 1.087 }), 3);                    // no ATR: 1% of the price
  assert.equal(precisionFor({ atr: 1e-9 }), 6);                      // never more than 6
  assert.equal(precisionFor(null), 2);
});

test("touch counts in Romanian", () => {
  assert.equal(touchesRo(1), "1 atingere");
  assert.equal(touchesRo(4), "4 atingeri");
  assert.equal(touchesRo(19), "19 atingeri");
  assert.equal(touchesRo(20), "20 de atingeri");
  assert.equal(touchesRo(101), "101 atingeri");
  assert.equal(touchesRo(120), "120 de atingeri");
});

test("RSI axis: no tick labels (only the 30/70 guide labels and the value, which ticks would collide with)", () => {
  assert.deepEqual(rsiTicks([0, 40, 80]), ["", "", ""]);
  assert.deepEqual(rsiTicks([0, 50, 100]), ["", "", ""]);
  assert.deepEqual(rsiTicks([]), []);
});

test("accessible name of the chart", () => {
  const inst = { symbol: "AAPL", name: "Apple", last: 1234.5, currency: "USD", atr: 20 };
  assert.equal(ariaLabel(inst), "Grafic zilnic AAPL – Apple: ultimul preț 1.234,50 USD");
  assert.equal(ariaLabel(inst, "W"), "Grafic săptămânal AAPL – Apple: ultimul preț 1.234,50 USD");
  assert.equal(ariaLabel({ symbol: "EURUSD=X", name: "EUR/USD", last: 1.087, atr: 0.0074, currency: "USD" }),
    "Grafic zilnic EURUSD=X – EUR/USD: ultimul preț 1,0870 USD");
  assert.equal(ariaLabel({ symbol: "X" }), "Grafic zilnic X");
  assert.equal(ariaLabel(null), "Grafic zilnic");
});

test("legend lists the active overlays that have values", () => {
  const all = { ema: true, bb: true, ichimoku: true, supertrend: true };
  const shown = { ema20: true, ema50: true, ema200: true, bb: true, ich: true, st: true };
  assert.deepEqual(legendItems(all, shown).map(i => i.label), ["EMA 20", "EMA 50", "EMA 200", "Bollinger", "Ichimoku", "SuperTrend"]);
  assert.deepEqual(legendItems(all, shown).map(i => i.short), ["20", "50", "200", "BB", "Ichi", "ST"]);
  assert.deepEqual(legendItems(all, shown)[0].colors, ["#f5a623"]);
  // weekly: no EMA 200, no Ichimoku
  assert.deepEqual(legendItems(all, { ...shown, ema200: false, ich: false }).map(i => i.label), ["EMA 20", "EMA 50", "Bollinger", "SuperTrend"]);
  assert.deepEqual(legendItems({ ema: true }, shown).map(i => i.label), ["EMA 20", "EMA 50", "EMA 200"]);
  assert.deepEqual(legendItems({}, shown), []);
  assert.deepEqual(legendItems(null, null), []);
});

test("band labels: only on-screen bands, pushed apart, kept below the legend and above the bottom", () => {
  const coord = (p) => 200 - p;                                      // price 150 -> y 50
  const items = [
    { lo: 150, hi: 160, label: "A" },                                // y 40..50 -> 45
    { lo: 152, hi: 152, label: "B" },                                // y 48: collides with A
    { lo: 300, hi: 300, label: "C" },                                // off screen (y -100)
    { lo: -50, hi: 190, label: "D" },                                // y 10..250: visible part 10..200 -> 105
    { lo: 5, hi: 5, label: "E" },                                    // y 195: too close to the bottom
    { lo: 100, hi: 120 },                                            // no label
  ];
  const rows = layoutBandLabels(items, coord, 200);
  assert.deepEqual(rows.map(r => [r.text, r.y]), [["A", 45], ["B", 62], ["D", 105], ["E", 190]]);
  const below = layoutBandLabels(items, coord, 200, { top: 40 });    // a 40 px legend on top
  assert.deepEqual(below.map(r => [r.text, r.y]), [["A", 50], ["B", 67], ["D", 105], ["E", 190]]);
  assert.deepEqual(layoutBandLabels("x", coord, 200), []);
  assert.deepEqual(layoutBandLabels([{ lo: 1, hi: 2, label: "N" }], () => null, 200), []);
});

test("drawing segments: ends snap to bars; an end past the data keeps the slope", () => {
  const t0 = Date.parse("2026-11-02T00:00:00Z") / 1000;
  const times = Array.from({ length: 10 }, (_, i) => t0 + i * day);  // t0 .. t9
  const t9 = times[9];
  assert.deepEqual(segmentPoints([times[2], 10], [times[5], 16], times), [{ time: times[2], value: 10 }, { time: times[5], value: 16 }]);
  // ends 5 days after the last bar: moved to it, price interpolated (7/12 of the way)
  const after = segmentPoints([times[2], 10], [t9 + 5 * day, 22], times);
  assert.equal(after[1].time, t9);
  assert.ok(Math.abs(after[1].value - (10 + 12 * 7 / 12)) < 1e-9);
  assert.deepEqual(segmentPoints([t9 + 5 * day, 22], [times[2], 10], times), after); // either order
  // starts before the first bar
  const before = segmentPoints([t0 - 4 * day, 0], [times[4], 8], times);
  assert.deepEqual(before, [{ time: t0, value: 4 }, { time: times[4], value: 8 }]);
  // weekly: ends move to their week; the price is interpolated at the data's own last day
  const mon = weekStart(t0);
  const weeks = [mon, mon + 7 * day];
  const w = segmentPoints([times[1], 10], [t9 + 5 * day, 22], weeks, { weekly: true, first: t0, last: t9 });
  assert.deepEqual(w.map(p => p.time), [mon, mon + 7 * day]);
  assert.ok(Math.abs(w[1].value - (10 + 12 * 8 / 13)) < 1e-9);
  // nothing to draw
  assert.equal(segmentPoints([t9 + day, 1], [t9 + 9 * day, 2], times), null); // entirely after the data
  assert.equal(segmentPoints([times[3], 1], [times[3] + 3600, 2], times), null); // collapses onto one bar
  assert.equal(segmentPoints([times[3], 1], [times[3], 2], times), null);
  assert.equal(segmentPoints("x", [times[3], 2], times), null);
  assert.equal(segmentPoints([times[1], 1], [times[3], 2], []), null);
});

// Reference from the engine: trader.analysis.indicators.supertrend(df, 10, 3.0) on these bars (bar 23 has no data).
const ST_REF = {
  h: [101.5,106.95327126658141,112.12965969487566,116.76949768042002,117.84647772654215,120.78172314840056,122.65490975887299,123.41174704373086,120.26735368286228,118.90531754398259,116.67249859387123,113.76989785694197,107.6401601450776,104.15248757845806,100.78590190158685,97.8118962626378,92.6775550844573,91.19019155188549,90.70445788202827,91.31272979844319,90.23936305606351,93.03917911832134,96.80027413973295,null,103.67052103241933,109.10277410214398,114.57215978558068,119.8007933280511,121.7257587769382,125.7154558222071,128.7839995819453,130.80277802400116,128.90844843922088,128.70687578430812,127.47276802722284,125.34503116757546,119.71813273435161,116.4300107368478,112.94727983168744,109.54865451479907],
  l: [98.8,102.6532712665814,106.22965969487565,111.96949768042002,114.24647772654214,115.58172314840056,118.55490975887298,117.71174704373085,115.76735368286228,115.50531754398258,111.67249859387121,107.16989785694197,104.9401601450776,99.85248757845805,94.88590190158685,93.0118962626378,89.07755508445729,85.99019155188549,86.60445788202826,85.61272979844318,85.73936305606351,89.63917911832134,91.80027413973293,null,100.97052103241933,104.80277410214397,108.67215978558067,115.0007933280511,118.1257587769382,120.5154558222071,124.6839995819453,125.10277802400115,124.40844843922086,125.30687578430813,122.47276802722283,118.74503116757546,117.01813273435161,112.1300107368478,107.04727983168743,104.74865451479907],
  c: [100,104.75327126658141,109.22965969487565,113.16949768042002,116.34647772654215,118.58172314840056,119.75490975887298,119.81174704373086,118.76735368286228,116.70531754398259,113.77249859387122,110.16989785694197,106.1401601450776,101.95248757845806,97.88590190158685,94.21189626263781,91.1775550844573,88.99019155188549,87.80445788202826,87.71272979844319,88.73936305606351,90.83917911832134,93.90027413973294,null,102.17052103241933,106.90277410214398,111.67215978558067,116.2007933280511,120.2257587769382,123.5154558222071,125.8839995819453,127.20277802400116,127.40844843922086,126.50687578430814,124.57276802722284,121.74503116757546,118.21813273435161,114.2300107368478,110.04727983168743,105.94865451479907],
  line: [92.05,95.42728988660697,98.5283599244104,102.52137649133796,103.98007464253168,105.76196037279112,108.1971232608245,108.1971232608245,108.1971232608245,108.1971232608245,108.1971232608245,108.1971232608245,120.09781802679427,116.31568144198891,112.837752081826,110.37576311653775,105.8853376064214,103.65719582165318,103.44476172481919,103.44476172481919,102.85850916872417,102.85850916872417,102.85850916872417,null,116.55630413960115,116.55630413960115,116.55630413960115,116.55630413960115,103.35369632175917,106.5536904989653,110.24784766310621,111.40524129704599,111.40524129704599,111.40524129704599,111.40524129704599,111.40524129704599,111.40524129704599,111.40524129704599,126.60647903097379,123.68652138922329],
  dir: [1,1,1,1,1,1,1,1,1,1,1,1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,null,-1,-1,-1,-1,1,1,1,1,1,1,1,1,1,1,-1,-1],
};

test("SuperTrend(10, 3) matches the engine, flips and the restart after a bar without data included", () => {
  const s = supertrend(ST_REF.h, ST_REF.l, ST_REF.c, 10, 3);
  assert.deepEqual(s.dir, ST_REF.dir);
  assert.equal(s.line.length, ST_REF.line.length);
  s.line.forEach((v, i) => {
    if (ST_REF.line[i] === null) assert.equal(v, null, `bar ${i}`);
    else assert.ok(Math.abs(v - ST_REF.line[i]) < 1e-9, `bar ${i}: ${v} vs ${ST_REF.line[i]}`);
  });
  assert.deepEqual(supertrend([], [], []), { line: [], dir: [] });
});

test("weekly overlays: EMA 20/50, Bollinger 20/2 and SuperTrend with their warm-up hidden", () => {
  const n = 80;
  const c = Array.from({ length: n }, (_, i) => 100 + 10 * Math.sin(i / 6) + i * 0.2);
  const w = weeklyOverlays({ h: c.map(x => x + 2), l: c.map(x => x - 2), c });
  const firstValue = (a) => a.findIndex(v => v !== null);
  assert.equal(firstValue(w.ema20), 19);
  assert.equal(firstValue(w.ema50), 49);
  assert.equal(firstValue(w.bbUp), 19);
  assert.equal(firstValue(w.bbLo), 19);
  assert.equal(firstValue(w.st), 9);
  assert.ok(w.st.slice(9).every(v => v !== null));
  assert.ok(w.stDir.slice(9).every(d => d === 1 || d === -1));
  // Bollinger = mean ± 2 population standard deviations of the last 20 closes
  const win = c.slice(60, 80), mean = win.reduce((a, b) => a + b) / 20;
  const sd = Math.sqrt(win.reduce((a, b) => a + (b - mean) ** 2, 0) / 20);
  assert.ok(Math.abs(w.bbUp[79] - (mean + 2 * sd)) < 1e-9 && Math.abs(w.bbLo[79] - (mean - 2 * sd)) < 1e-9);
  assert.deepEqual(weeklyOverlays(null), { ema20: [], ema50: [], bbUp: [], bbLo: [], st: [], stDir: [] });
});

test("weekly RSI and MACD helpers", () => {
  const up = Array.from({ length: 40 }, (_, i) => 100 + i);
  const r = rsi(up, 14);
  assert.equal(r.length, 40);
  assert.equal(r[0], null);
  assert.equal(r[13], null);                                         // warm-up hidden
  assert.equal(r[14], 100);
  assert.equal(r[39], 100);
  const flat = macd(Array(60).fill(50));
  assert.equal(flat.macd[24], null);
  assert.equal(flat.macd[25], 0);
  assert.equal(flat.signal[32], null);
  assert.equal(flat.signal[33], 0);
  assert.equal(flat.hist[59], 0);
  const withGap = rsi([1, 2, null, 3, 4], 2);
  assert.equal(withGap[2], null);
  assert.equal(withGap.length, 5);
});

test("bandsPrimitive is a plain ISeriesPrimitive", () => {
  let updates = 0;
  const p = bandsPrimitive([{ lo: 1, hi: 2, color: "rgba(38,166,154,.12)", label: "Suport" }]);
  assert.equal(typeof p.paneViews, "function");
  const views = p.paneViews();
  assert.ok(views.length >= 1);
  assert.equal(views[0].zOrder(), "bottom");                         // bands behind the candles
  assert.equal(views[1].zOrder(), "top");                            // labels above the indicator / figure lines
  p.attached({ series: { priceToCoordinate: (x) => 100 - x }, chart: {}, requestUpdate: () => updates++ });
  p.setBands([]);
  assert.equal(updates, 1);
  assert.deepEqual(p.bands(), []);
  p.setInsets({ top: 30 });
  assert.equal(updates, 2);
  p.setInsets({ top: 30 });                                          // unchanged: no repaint
  assert.equal(updates, 2);
  p.setBands("oops");
  assert.deepEqual(p.bands(), []);
  p.detached();
});

test("chart.js does not need a browser at import time", () => {
  assert.equal(typeof globalThis.window, "undefined");
  assert.equal(typeof globalThis.LightweightCharts, "undefined");
  assert.equal(typeof createInstrumentChart, "function");
  assert.throws(() => createInstrumentChart({}), /LightweightCharts/);
});

/* ---------------------------------------------------------------------------------------------
 * The handle, driven through opts.lib with a small fake of Lightweight Charts
 * ------------------------------------------------------------------------------------------- */

function fakeLib() {
  const charts = [];
  const makeSeries = (chart, type, options, pane) => {
    const s = {
      type, pane, o: { visible: true, ...options }, data: [], lines: [], primitives: [], scale: {}, sets: 0, updates: [],
      setData(d) { s.data = Array.isArray(d) ? [...d] : d; s.sets += 1; },
      // like Lightweight Charts: only the last bar can change, and a new bar must come after it
      update(d) {
        const last = s.data[s.data.length - 1];
        assert.ok(!last || d.time >= last.time, `Cannot update oldest data (${d.time} < ${last?.time})`);
        if (last && d.time === last.time) s.data[s.data.length - 1] = d; else s.data.push(d);
        s.updates.push(d);
      },
      applyOptions(o) { Object.assign(s.o, o); },
      options: () => s.o,
      priceScale: () => ({ applyOptions(o) { Object.assign(s.scale, o); } }),
      createPriceLine(o) { const l = { o: { ...o }, applyOptions(x) { Object.assign(l.o, x); } }; s.lines.push(l); return l; },
      removePriceLine(l) { const i = s.lines.indexOf(l); assert.ok(i >= 0, "removing an unknown price line"); s.lines.splice(i, 1); },
      priceLines: () => s.lines.slice(),
      attachPrimitive(p) { s.primitives.push(p); p.attached?.({ chart, series: s, requestUpdate() {} }); },
      priceToCoordinate: (p) => 1000 - p,
      seriesType: () => type,
    };
    return s;
  };
  const lib = {
    CandlestickSeries: "Candlestick", LineSeries: "Line", HistogramSeries: "Histogram",
    LineStyle: { Solid: 0, Dotted: 1, Dashed: 2, LargeDashed: 3, SparseDotted: 4 },
    CrosshairMode: { Normal: 0, Magnet: 1 },
    ColorType: { Solid: "solid" },
    createChart(container, options) {
      const state = { width: container.clientWidth - 60, range: null, ts: { barSpacing: 6, ...options.timeScale }, size: new Set(), ranges: new Set(), factors: new Map() };
      const chart = {
        options, state, series: [], removed: false,
        addSeries(type, o = {}, pane = 0) { const s = makeSeries(chart, type, o, pane); chart.series.push(s); return s; },
        removeSeries(s) { const i = chart.series.indexOf(s); assert.ok(i >= 0, "removing an unknown series"); chart.series.splice(i, 1); },
        panes() {
          const used = [...new Set(chart.series.map((s) => s.pane))].sort((a, b) => a - b);
          return used.map((p) => ({
            setStretchFactor: (f) => state.factors.set(p, f),
            getStretchFactor: () => state.factors.get(p) ?? 1,
            getSeries: () => chart.series.filter((s) => s.pane === p),
          }));
        },
        timeScale: () => ({
          width: () => state.width,
          getVisibleLogicalRange: () => state.range,
          setVisibleLogicalRange(r) { state.range = { ...r }; for (const f of state.ranges) f(state.range); },
          applyOptions: (o) => Object.assign(state.ts, o),
          options: () => state.ts,
          fitContent() { state.fitted = true; },
          subscribeSizeChange: (f) => state.size.add(f),
          unsubscribeSizeChange: (f) => state.size.delete(f),
          subscribeVisibleLogicalRangeChange: (f) => state.ranges.add(f),
          unsubscribeVisibleLogicalRangeChange: (f) => state.ranges.delete(f),
        }),
        remove() { chart.removed = true; },
        resize(width) { container.clientWidth = width; state.width = width - 60; for (const f of state.size) f(state.width, 400); },
      };
      charts.push(chart);
      return chart;
    },
    createSeriesMarkers(series, initial) {
      const api = { list: initial, setMarkers(m) { api.list = m; } };
      series.markersApi = api;
      return api;
    },
  };
  return { lib, charts };
}

function fakeContainer(width = 800) {
  const attrs = {};
  return {
    clientWidth: width, style: {}, attrs,
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    setAttribute: (k, v) => { attrs[k] = String(v); },
    removeAttribute: (k) => { delete attrs[k]; },
  };
}

function businessDays(n, end = "2026-12-04") {
  const out = [];
  for (let t = Date.parse(`${end}T00:00:00Z`) / 1000; out.length < n; t -= day) {
    const wd = new Date(t * 1000).getUTCDay();
    if (wd !== 0 && wd !== 6) out.push(t);
  }
  return out.reverse();
}

function makeInst({ n = 400, symbol = "TEST", name = "Test Corp", last } = {}) {
  const t = businessDays(n);
  const c = t.map((_, i) => 100 + 10 * Math.sin(i / 15) + i * 0.05);
  if (last !== undefined) c[n - 1] = last;
  const o = c.map((x, i) => (i ? c[i - 1] : x));
  const series = (f) => t.map((_, i) => f(i));
  const L = c[n - 1];
  const far = t[n - 1] + 10 * day; // after the last bar
  return {
    symbol, name, currency: "USD", last: L, atr: 2.5,
    bars: { t, o, h: series((i) => Math.max(c[i], o[i]) + 1), l: series((i) => Math.min(c[i], o[i]) - 1), c, v: series((i) => 1000 + (i % 7) * 100) },
    overlays: {
      ema20: series((i) => c[i] + 0.5), ema50: series((i) => c[i] - 0.5), ema200: series((i) => (i < 199 ? null : c[i] - 2)),
      bb_up: series((i) => (i < 19 ? null : c[i] + 3)), bb_lo: series((i) => (i < 19 ? null : c[i] - 3)),
      st: series((i) => c[i] - 4), st_dir: series((i) => (i % 50 < 25 ? 1 : -1)),
      ich_a: series((i) => (i < 51 ? null : c[i] + 1)), ich_b: series((i) => (i < 77 ? null : c[i] - 1)),
    },
    panes: { rsi: series((i) => 50 + 20 * Math.sin(i / 9)), macd: series((i) => Math.sin(i / 12)), macd_signal: series((i) => Math.sin((i - 3) / 12)), macd_hist: series(() => 0.1) },
    levels: {
      zones: [{ lo: L - 5, hi: L - 4, touches: 4, kind: "S" }, { lo: L + 6, hi: L + 7, touches: 2, kind: "R" }],
      fib: { start: [t[n - 120], L - 20], end: [t[n - 10], L + 5], dir: 1,
             levels: { "23.6": L - 1, "38.2": L - 2, "50": L - 3, "61.8": L - 4, "78.6": L - 5, "127.2": L + 8, "161.8": L + 12 } },
    },
    figures: [
      { kind: "double_bottom", name_ro: "Dublu fund", dir: 1, state: "confirmed",
        points: [[t[n - 70], 95], [t[n - 50], 105], [t[n - 30], 95.5]], neckline: [t[n - 70], 105, t[n - 10], 105], line2: null, target: 115 },
      { kind: "tri_sym", name_ro: "Triunghi simetric", dir: 0, state: "forming",
        points: [[t[n - 38], 109], [t[n - 30], 100]], neckline: [t[n - 40], 110, far, 104], line2: [t[n - 40], 98, far, 102], target: null },
    ],
    divergences: [{ kind: "div_rsi_bull", label_ro: "Divergență pozitivă RSI", a: [t[n - 40], 96], b: [t[n - 14], 95] }],
    markers: [{ t: t[n - 1], kind: "candle", label: "Ciocan", dir: 1 }, { t: t[n - 25], kind: "structure", label: "BOS", dir: 1 }],
    advice: { verdict: "CUMPĂRĂ", plan: { entry: L, entry_alt: L - 3, stop: L - 6, t1: L + 6, t2: L + 12 } },
  };
}

const ALL_ON = { ema: true, bb: true, ichimoku: true, supertrend: true, levels: true, fib: true, figures: true, markers: true, plan: true };

// The chart's clock (live bars stamped past it are a wrong time): after every bar these tests draw, unless set.
const LATER = () => Date.parse("2026-12-20T00:00:00Z");

function setup({ width = 800, panes = { rsi: true, macd: true }, now = LATER } = {}) {
  const { lib, charts } = fakeLib();
  const box = fakeContainer(width);
  const handle = createInstrumentChart(box, { lib, overlays: ALL_ON, panes, now });
  const chart = charts[0];
  const candles = () => chart.series.find((s) => s.type === "Candlestick");
  const priceLine = (color, width = 1.5) => chart.series.find((s) => s.type === "Line" && s.pane === 0 && s.o.color === color && s.o.lineWidth === width);
  return { handle, chart, box, candles, priceLine };
}

test("handle: plan, Fibonacci and figure-target price lines have their titles, styles and colours", () => {
  const { handle, candles } = setup();
  handle.setData(makeInst());
  const got = Object.fromEntries(candles().lines.map((l) => [l.o.title, [l.o.color, l.o.lineStyle, l.o.axisLabelVisible]]));
  assert.deepEqual(got, {
    "Fib 23,6%": ["#b388ff", 2, false], "Fib 38,2%": ["#b388ff", 2, true], "Fib 50%": ["#b388ff", 2, true],
    "Fib 61,8%": ["#b388ff", 2, true], "Fib 78,6%": ["#b388ff", 2, false], "Fib 127,2%": ["#b388ff", 2, false],
    "Fib 161,8%": ["#b388ff", 2, false],
    "Țintă figură": ["#e0e0e0", 2, true],                             // the forming triangle has no target
    "Intrare": ["#2962ff", 0, true], "Intrare alt.": ["#2962ff", 1, true], "Stop": ["#ef5350", 2, true],
    "Țintă 1": ["#26a69a", 2, true], "Țintă 2": ["#26a69a", 2, true],
  });
  assert.equal(candles().lines.length, 13);
  const narrow = setup({ width: 390 });                              // phones: no fib labels on the price axis
  narrow.handle.setData(makeInst());
  assert.ok(narrow.candles().lines.filter((l) => l.o.title.startsWith("Fib")).every((l) => l.o.axisLabelVisible === false));
});

test("handle: setData, setOverlays and setPanes do not accumulate series, price lines or markers", () => {
  const { handle, chart, candles } = setup();
  const inst = makeInst();
  handle.setData(inst);
  const count = () => [chart.series.length, candles().lines.length, candles().markersApi.list.length, chart.panes().length];
  const first = count();
  assert.deepEqual(first.slice(1), [13, 2, 3]);
  handle.setData(inst);
  assert.deepEqual(count(), first);
  handle.setData(inst, { tf: "W" });
  handle.setData(inst, { tf: "D" });
  assert.deepEqual(count(), first);
  handle.setOverlays({ fib: false, plan: false, figures: false, markers: false });
  assert.equal(candles().lines.length, 0);
  assert.deepEqual(candles().markersApi.list, []);
  handle.setOverlays({ fib: true, plan: true, figures: true, markers: true });
  assert.deepEqual(count(), first);
  handle.setPanes({ macd: false });
  handle.setPanes({ macd: true });
  assert.deepEqual(count(), first);
});

test("handle: FĂRĂ ANALIZĂ, missing advice and malformed fields do not throw", () => {
  const { handle, candles } = setup();
  const base = makeInst();
  const fara = { ...base, advice: { verdict: "FĂRĂ ANALIZĂ", score: null, plan: null }, levels: { zones: [], fib: null, pivots: {} },
                 figures: [], divergences: [], markers: [] };
  assert.doesNotThrow(() => handle.setData(fara));
  assert.equal(candles().lines.length, 0);
  const broken = {
    ...base, advice: null, overlays: null, panes: 7,
    levels: { zones: "x", fib: { levels: 5 } },
    figures: [{ points: "zz", neckline: [1, 2], line2: "x", state: "confirmed", target: "high" }, null, 4],
    divergences: 3, markers: "oops",
  };
  assert.doesNotThrow(() => handle.setData(broken));
  assert.equal(candles().lines.length, 0);
  assert.deepEqual(candles().markersApi.list, []);
  assert.doesNotThrow(() => handle.setData({ ...base, levels: null, figures: null, divergences: null, markers: null, advice: { plan: "no" } }));
  assert.doesNotThrow(() => handle.setData({ ...base, bars: { t: "x" } }));
  assert.doesNotThrow(() => handle.setData(null));
  assert.doesNotThrow(() => handle.setData({}));
  assert.doesNotThrow(() => handle.setData(base, { tf: "W" }));
});

test("handle: the weekly view computes EMA 20/50, Bollinger and SuperTrend, hides EMA 200 and Ichimoku; available()", () => {
  const { handle, priceLine } = setup();
  const inst = makeInst();
  assert.deepEqual(handle.available(), { ema: false, bb: false, ich: false, st: false }); // no data yet
  handle.setData(inst);
  assert.deepEqual(handle.available(), { ema: true, bb: true, ich: true, st: true });
  handle.setData(inst, { tf: "W" });
  assert.deepEqual(handle.available(), { ema: true, bb: true, ich: false, st: true });
  const ema200 = priceLine("#b388ff"), ichA = priceLine("rgba(38,166,154,.4)", 1), ichB = priceLine("rgba(239,83,80,.4)", 1);
  for (const s of [ema200, ichA, ichB]) {
    assert.equal(s.o.visible, false);
    assert.deepEqual(s.data, []);
  }
  const ema20 = priceLine("#f5a623"), ema50 = priceLine("#2962ff"), bbUp = priceLine("#5d6675", 1);
  const stUp = priceLine("#26a69a"), stDown = priceLine("#ef5350");
  const weeks = ema20.data.length;
  assert.ok(weeks > 70 && weeks < 90, `weeks: ${weeks}`);
  const firstValue = (s) => s.data.findIndex((d) => "value" in d);
  assert.equal(firstValue(ema20), 19);
  assert.equal(firstValue(ema50), 49);
  assert.equal(firstValue(bbUp), 19);
  assert.equal(Math.min(...[stUp, stDown].map(firstValue).filter((i) => i >= 0)), 9);
  for (const s of [ema20, ema50, bbUp, stUp, stDown]) assert.equal(s.o.visible, true);
  handle.setOverlays({ ema: false });
  assert.equal(ema20.o.visible, false);
  assert.deepEqual(handle.available(), { ema: true, bb: true, ich: false, st: true }); // availability, not the toggle
  handle.setData(inst);
  assert.equal(ema200.o.visible, false);                             // the toggle is still off
  handle.setOverlays({ ema: true, ichimoku: true });
  assert.equal(ema200.o.visible, true);
  assert.equal(ichA.o.visible, true);
  assert.equal(ema200.data.length, inst.bars.t.length);
});

test("handle: figures draw their points, neckline and line2; ends past the last bar keep their slope", () => {
  const { handle, chart } = setup();
  const inst = makeInst();
  const t = inst.bars.t, n = t.length, far = t[n - 1] + 10 * day;
  handle.setData(inst);
  const segs = chart.series.filter((s) => s.type === "Line" && s.o.color === "#e0e0e0");
  assert.equal(segs.length, 6);                                      // double bottom 2 + neckline; triangle 1 + neckline + line2
  for (const s of segs) assert.equal(s.o.lineWidth, 1.5);
  const starting = (time, value) => segs.find((s) => s.data[0].time === time && s.data[0].value === value);
  const frac = (t[n - 1] - t[n - 40]) / (far - t[n - 40]);
  const upper = starting(t[n - 40], 110), lower = starting(t[n - 40], 98);
  assert.equal(upper.data[1].time, t[n - 1]);
  assert.ok(Math.abs(upper.data[1].value - (110 - 6 * frac)) < 1e-9);
  assert.equal(lower.data[1].time, t[n - 1]);
  assert.ok(Math.abs(lower.data[1].value - (98 + 4 * frac)) < 1e-9);
  const divs = chart.series.filter((s) => s.type === "Line" && s.o.color === "#b388ff" && s.o.lineWidth === 1);
  assert.equal(divs.length, 1);
  assert.equal(divs[0].o.lineStyle, 2);
  handle.setData({ ...inst, figures: [{ ...inst.figures[1], line2: null }] });
  assert.equal(chart.series.filter((s) => s.o.color === "#e0e0e0").length, 2); // no line2: leg + neckline only
  handle.setData({ ...inst, figures: [{ ...inst.figures[1], line2: undefined }] });
  assert.equal(chart.series.filter((s) => s.o.color === "#e0e0e0").length, 2);
});

test("handle: pane heights survive a 1Z/1S switch; panes are rebuilt only when their set changes", () => {
  const { handle, chart } = setup();
  const inst = makeInst();
  handle.setData(inst);
  const factors = () => chart.panes().map((p) => +p.getStretchFactor().toFixed(2));
  assert.deepEqual(factors(), [0.56, 0.22, 0.22]);
  const rsiSeries = chart.panes()[1].getSeries()[0];
  assert.equal(rsiSeries.o.priceFormat.tickmarksFormatter, rsiTicks);
  assert.ok(rsiSeries.scale.scaleMargins.top >= 0.2);
  chart.panes()[1].setStretchFactor(0.4);                            // the owner drags the separator
  handle.setData(inst, { tf: "W" });
  handle.setData(inst, { tf: "D" });
  assert.equal(chart.panes()[1].getStretchFactor(), 0.4);
  assert.equal(chart.panes()[1].getSeries()[0], rsiSeries);          // same series, data refreshed in place
  assert.equal(rsiSeries.data.length, inst.bars.t.length);
  handle.setPanes({ macd: false });
  assert.deepEqual(factors(), [0.78, 0.22]);
  handle.setPanes({ rsi: false });
  assert.deepEqual(factors(), [1]);
});

test("handle: role and aria-label name the instrument; destroy restores the container", () => {
  const { handle, box } = setup();
  assert.equal(box.attrs.role, "img");
  handle.setData(makeInst({ symbol: "AAPL", name: "Apple", last: 1234.5 }));
  assert.equal(box.attrs["aria-label"], "Grafic zilnic AAPL – Apple: ultimul preț 1.234,50 USD");
  handle.setData(makeInst({ symbol: "AAPL", name: "Apple", last: 1234.5 }), { tf: "W" });
  assert.equal(box.attrs["aria-label"], "Grafic săptămânal AAPL – Apple: ultimul preț 1.234,50 USD");
  handle.destroy();
  assert.equal(box.attrs.role, undefined);
  assert.equal(box.attrs["aria-label"], undefined);
  assert.doesNotThrow(() => { handle.setData(makeInst()); handle.setOverlays({ fib: false }); handle.setPanes({ macd: false }); handle.fit(); handle.destroy(); });
});

test("handle: the default view and the room after the last bar follow the width (phone rotation)", () => {
  const { handle, chart } = setup({ width: 800 });
  const inst = makeInst();
  handle.setData(inst);
  const n = inst.bars.t.length;
  assert.equal(chart.state.ts.rightOffsetPixels, 72);
  assert.equal(chart.state.range.from, n - 160 - 0.5);
  chart.resize(390);                                                 // 330 px pane: 15% = 49.5 -> 50 px
  assert.equal(chart.state.ts.rightOffsetPixels, 50);
  chart.state.range = { from: 10, to: 100 };                         // browsing history
  chart.resize(800);
  assert.equal(chart.state.ts.rightOffsetPixels, 72);
  assert.deepEqual(chart.state.range, { from: 10, to: 100 });        // the view is kept
});

test("handle: chart options: 12 px text, whole tick labels only, Romanian candle prices", () => {
  const { handle, chart, candles } = setup();
  assert.equal(chart.options.layout.fontSize, 12);
  assert.equal(chart.options.rightPriceScale.entireTextOnly, true);  // no tick label cut in half at a pane edge
  handle.setData(makeInst());
  const fmt = candles().o.priceFormat;
  assert.equal(fmt.type, "custom");
  assert.equal(fmt.formatter(1234.5), "1.234,50");
  assert.equal(fmt.formatter(-1234.5), "−1.234,50");
  assert.equal(fmt.formatter(-0.001), "0,00");
  assert.equal(fmt.minMove, 0.01);
});

test("handle: no indicator panes without bars", () => {
  const { handle, chart } = setup({ panes: { rsi: true, macd: true } });
  const paneSeries = () => chart.series.filter((s) => s.pane > 0).length;
  handle.setData(null);
  assert.equal(chart.panes().length, 1);
  assert.equal(paneSeries(), 0);
  handle.setPanes({ rsi: true, macd: true });
  assert.equal(paneSeries(), 0);
  handle.setData(makeInst());
  assert.equal(chart.panes().length, 3);
  handle.setData({ symbol: "X", bars: { t: [] } });
  assert.equal(chart.panes().length, 1);
  assert.equal(paneSeries(), 0);
});

test("handle: the legend lives in the container; destroy removes it and restores the container's position", () => {
  const { lib } = fakeLib();
  const el = () => {
    const e = { style: {}, children: [], attrs: {}, offsetHeight: 20, scrollWidth: 100,
      setAttribute(k, v) { e.attrs[k] = String(v); }, append(...n) { e.children.push(...n); },
      replaceChildren(...n) { e.children = n; }, remove() { e.removed = true; } };
    return e;
  };
  const box = { ...fakeContainer(800), ownerDocument: { createElement: el, createTextNode: (t) => ({ t }) } };
  box.appendChild = (n) => { box.child = n; };
  const realGCS = globalThis.getComputedStyle;
  globalThis.getComputedStyle = () => ({ position: "static" });
  try {
    const handle = createInstrumentChart(box, { lib, overlays: ALL_ON });
    assert.equal(box.style.position, "relative");                    // the legend is positioned inside it
    handle.setData(makeInst());
    assert.equal(box.child.className, "chart-legend");
    assert.equal(box.child.style.display, "block");
    assert.equal(box.child.attrs["aria-hidden"], "true");
    handle.setOverlays({ ema: false, bb: false, ichimoku: false, supertrend: false });
    assert.equal(box.child.style.display, "none");                   // nothing to list
    handle.destroy();
    assert.equal(box.child.removed, true);
    assert.equal(box.style.position, undefined);                     // the original inline value is back
  } finally {
    if (realGCS) globalThis.getComputedStyle = realGCS; else delete globalThis.getComputedStyle;
  }
});

/* ---------------------------------------------------------------------------------------------
 * Live timeframes (M3 T10a): 1m / 5m / 15m bars from /api/quote, updated in place
 * ------------------------------------------------------------------------------------------- */

/** n bars of `step` seconds from `start` (epoch s), a gentle wave around 130. */
function minuteBars(n, start = Date.parse("2026-12-08T14:30:00Z") / 1000, step = 60) {
  const t = [], o = [], h = [], l = [], c = [], v = [];
  for (let i = 0; i < n; i++) {
    const close = 130 + Math.sin(i / 10);
    const open = i ? c[i - 1] : close;
    t.push(start + i * step); o.push(open); c.push(close);
    h.push(Math.max(open, close) + 0.2); l.push(Math.min(open, close) - 0.2); v.push(1000 + i);
  }
  return { t, o, h, l, c, v };
}

test("handle: 1m/5m/15m draw the live bars with times on the axis; the daily overlays stay off", () => {
  const { handle, chart, candles, box } = setup();
  const inst = makeInst({ symbol: "NVDA", name: "Nvidia" });
  handle.setData(inst);
  assert.equal(candles().lines.length, 13);
  const b = minuteBars(120);
  handle.setData(inst, { tf: "1m", bars: b });
  assert.equal(chart.state.ts.timeVisible, true);
  assert.deepEqual(candles().data.map((d) => d.time), b.t);
  assert.deepEqual(candles().data.at(-1), { time: b.t[119], open: b.o[119], high: b.h[119], low: b.l[119], close: b.c[119] });
  assert.equal(candles().lines.length, 0, "no plan, Fibonacci or figure-target lines");
  assert.deepEqual(candles().markersApi.list, [], "no daily signal markers");
  assert.deepEqual(candles().primitives[0].bands(), [], "no support/resistance bands");
  assert.equal(chart.series.filter((s) => s.o.color === "#e0e0e0").length, 0, "no figure drawings");
  assert.equal(chart.series.filter((s) => s.o.color === "#b388ff" && s.o.lineWidth === 1).length, 0, "no divergence lines");
  assert.deepEqual(handle.available(), { ema: true, bb: true, ich: false, st: true });   // computed from the live bars
  assert.match(box.attrs["aria-label"], /^Grafic de 1 minut NVDA – Nvidia: ultimul preț 1\d\d,\d\d USD$/);
  assert.equal(chart.panes()[1].getSeries()[0].data.length, 120, "RSI from the live bars");
  handle.setOverlays({ plan: true, levels: true, fib: true, figures: true, markers: true });
  assert.equal(candles().lines.length, 0, "switching the daily overlays on does not draw them on a live timeframe");
  handle.setData(inst, { tf: "D" });
  assert.equal(chart.state.ts.timeVisible, false);
  assert.equal(candles().lines.length, 13, "back on 1Z the daily overlays return");
  assert.equal(candles().data.length, inst.bars.t.length);
});

test("handle: switching to a live timeframe and back accumulates nothing", () => {
  const { handle, chart, candles } = setup();
  const inst = makeInst();
  handle.setData(inst);
  const count = () => [chart.series.length, candles().lines.length, candles().markersApi.list.length, chart.panes().length];
  const first = count();
  for (const tf of ["1m", "5m", "15m"]) handle.setData(inst, { tf, bars: minuteBars(80) });
  handle.setData(inst, { tf: "W" });
  handle.setData(inst, { tf: "D" });
  assert.deepEqual(count(), first);
});

test("handle: a poll moves the last candle and appends new ones in place; a gap redraws everything", () => {
  const { handle, chart, candles } = setup();
  const volume = () => chart.series.find((s) => s.type === "Histogram" && s.pane === 0);
  const inst = makeInst();
  const b = minuteBars(100);
  handle.setData(inst, { tf: "1m", bars: b });
  const sets = candles().sets;
  const next = minuteBars(102);                                      // two more minutes, and the old last one moved
  next.c[99] += 0.5;
  next.h[99] = Math.max(next.h[99], next.c[99]);
  handle.update(next);
  assert.equal(candles().sets, sets, "no full redraw");
  assert.deepEqual(candles().updates.map((d) => d.time), [b.t[99], next.t[100], next.t[101]]);
  assert.equal(candles().data.at(-3).close, next.c[99]);
  assert.equal(volume().updates.length, 3);
  assert.equal(chart.panes()[1].getSeries()[0].data.length, 102, "indicators follow the new bars");
  handle.update(next);
  assert.equal(candles().updates.length, 3, "the same answer again changes nothing");
  handle.update(minuteBars(5, next.t[101] + 3600));                  // the page slept for an hour
  assert.equal(candles().sets, sets + 1);
  assert.equal(candles().data.length, 5);
  handle.setData(inst, { tf: "D" });
  const daily = candles().data.length;
  handle.update(minuteBars(3));                                      // not on a live timeframe: ignored
  assert.equal(candles().data.length, daily);
});

test("handle: a crypto trade moves the last candle; the next minute opens a new one", () => {
  const { handle, candles } = setup();
  const b = minuteBars(10);
  handle.setData(makeInst(), { tf: "1m", bars: b });
  const last = b.t[9];
  handle.tick(b.c[9] + 5, last + 30);
  assert.deepEqual(candles().updates.at(-1), { time: last, open: b.o[9], high: b.c[9] + 5, low: b.l[9], close: b.c[9] + 5 });
  handle.tick(99, last + 61);
  assert.deepEqual(candles().updates.at(-1), { time: last + 60, open: 99, high: 99, low: 99, close: 99 });
  const n = candles().updates.length;
  handle.tick(98, last - 600);                                       // a late trade
  handle.tick(Number.NaN, last + 70);
  handle.tick(-1, last + 70);
  assert.equal(candles().updates.length, n);
  handle.update(minuteBars(12));                                     // the next poll still lines up
  assert.equal(candles().data.at(-1).time, b.t[0] + 11 * 60);
});

test("handle: a trade far past the bars (the socket was back first) waits for the poll, which draws every minute", () => {
  const b = minuteBars(100);
  const end = b.t[99] + 120 * 60;                                    // the tab was hidden for two hours
  const { handle, candles } = setup({ now: () => (end + 90) * 1000 });
  handle.setData(makeInst(), { tf: "1m", bars: b });
  handle.tick(131, end + 5);                                         // a trade lands before the catch-up answer
  handle.update(minuteBars(221));                                    // the catch-up answer: every minute through `end`
  const times = candles().data.map((d) => d.time);
  assert.equal(times.length, 221);
  assert.ok(times.every((t, i) => !i || t - times[i - 1] === 60), "no minute missing");
  assert.equal(times.at(-1), end + 60);
  handle.tick(132, end + 75);
  assert.equal(candles().data.at(-1).close, 132, "trades move the last candle again");
});

test("handle: a hole the chart has is filled by the next poll, without moving the owner's view", () => {
  const b = minuteBars(100);
  const { handle, chart, candles } = setup({ now: () => (b.t[99] + 600) * 1000 });
  const holed = { ...b };
  for (const k of ["t", "o", "h", "l", "c", "v"]) holed[k] = [...b[k].slice(0, 95), ...b[k].slice(97)];   // 2 minutes missing
  handle.setData(makeInst(), { tf: "1m", bars: holed });
  chart.state.range = { from: 40.5, to: 80.5 };                     // the owner looks back in time
  const before = candles().data[80].time;
  const sets = candles().sets;
  handle.update(minuteBars(101));
  assert.equal(candles().sets, sets + 1, "redrawn: a bar before the last cannot be added in place");
  assert.deepEqual(candles().data.map((d) => d.time), minuteBars(101).t);
  assert.deepEqual(chart.state.range, { from: 40.5, to: 80.5 }, "the bars in view did not move");
  assert.equal(candles().data[80].time, before);
});

test("handle: past the bar cap the oldest bars go without moving the view, once every 200 bars (not every poll)", () => {
  const start = Date.parse("2026-12-08T00:00:00Z") / 1000;
  const { handle, chart, candles } = setup({ now: () => (start + 1100 * 60) * 1000 });
  handle.setData(makeInst(), { tf: "1m", bars: minuteBars(1000, start) });
  chart.state.range = { from: 500.5, to: 560.5 };                   // the owner scrolled back
  const timeAt = (i) => candles().data[i].time;
  const left = timeAt(501);
  const sets = candles().sets;
  handle.update(minuteBars(400, start + 601 * 60));                  // one more minute: 1001 bars
  assert.equal(candles().data.length, 800, "down to 80% of the cap");
  assert.equal(candles().sets, sets + 1);
  assert.equal(timeAt(Math.ceil(chart.state.range.from)), left, "the same bars stay in view");
  assert.equal(chart.state.range.to - chart.state.range.from, 60);
  for (let k = 2; k <= 5; k++) handle.update(minuteBars(400, start + (600 + k) * 60));
  assert.equal(candles().sets, sets + 1, "the next polls update in place");
  assert.equal(candles().data.length, 804);
  // at the live edge the newest bar stays in view, with the same zoom
  const edge = setup({ now: () => (start + 1100 * 60) * 1000 });
  edge.handle.setData(makeInst(), { tf: "1m", bars: minuteBars(1000, start) });
  const r = edge.chart.state.range;
  edge.handle.update(minuteBars(400, start + 601 * 60));
  assert.deepEqual(edge.chart.state.range, { from: r.from - 200, to: r.to - 200 });   // 200 bars fewer, the new one in view
  assert.equal(edge.candles().data.at(-1).time, start + 1000 * 60);
});

test("handle: a 15m chart groups trades by 15 minutes; the default view shows the latest bars", () => {
  const { handle, chart, candles } = setup();
  const b = minuteBars(400, Date.parse("2026-12-01T00:00:00Z") / 1000, 900);
  handle.setData(makeInst(), { tf: "15m", bars: b });
  assert.equal(chart.state.range.from, 400 - 104 - 0.5);
  const last = b.t[399];
  handle.tick(131, last + 899);
  assert.equal(candles().updates.at(-1).time, last);
  handle.tick(131, last + 900);
  assert.equal(candles().updates.at(-1).time, last + 900);
  chart.state.range = { from: 1, to: 50 };
  handle.resetView();
  assert.equal(chart.state.range.from, 401 - 104 - 0.5, "resetView: back to the latest bars, bars kept");
  assert.equal(candles().data.length, 401);
});

test("intraday times on the axis and the crosshair are Bucharest times", () => {
  const t = Date.parse("2026-12-08T14:45:00Z") / 1000;
  assert.equal(tickLabel(t, 3), "16:45");
  assert.equal(tickLabel(t + 30, 4), "16:45:30");
  assert.equal(tickLabel(Date.parse("2026-07-08T14:45:00Z") / 1000, 3), "17:45");   // summer time
  assert.equal(crosshairLabel(t, "1m"), "mar, 8 dec, 16:45");
  assert.equal(crosshairLabel(t, "15m"), "mar, 8 dec, 16:45");
  assert.equal(tickLabel(Date.parse("2026-12-07T00:00:00Z") / 1000, 2), "7 dec");  // daily marks as before
  assert.equal(ariaLabel({ symbol: "X", last: 2, atr: 0.5 }, "5m"), "Grafic de 5 minute X: ultimul preț 2,00");
  assert.equal(ariaLabel({ symbol: "X" }, "15m"), "Grafic de 15 minute X");
  assert.equal(ariaLabel({ symbol: "X" }, "1m"), "Grafic de 1 minut X");
});
