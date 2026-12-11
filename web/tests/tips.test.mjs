// web/lib/tips.js, parts 1 to 3 (E3, E4, E5): settings, inputs, vehicle, prices, times, free cash, held risk, correlation, the one
// recommended size, the leverage decision and the tips catalogue with its screen composition. The cases are spec §3.9
// (fixtures/tips_cases.json):
// account 1.000 € with sub-accounts in EUR and USD, never the owner's real data.
//   case.settings  a settings object, or the name of one at the fixture's top level ("settingsOpt")
//   case.ctx       positions as ids of fixture.positions; live as the name "live";
//                  heldBars "uncorrelated": the candidate and VWCE.DE get the bars of patterns A
//                  and B below, whose correlation is exactly 0
//   case.kb_patch  merged over execution.json (a test-only knowledge base)
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  TIP_IDS, DEFAULT_KB, kbOf, execSettings, fromInst, fromTop, priceText, segments, localTime, marketTimes,
  xtbSymbol, vehicle, freeCash, heldRisk, correlation, recommendedSize, firstTradeUpdate, leverageAdvice,
  shortAdvice, orderSteps, timingTips, currencyTips, fractionalTip, taxTips, portfolioRow, instrumentTips, sizeLineData, ideaTip,
  portfolioTodo, positionTips, positionsSummary, promptLines, renderTip, viewCtx,
} from "../lib/tips.js";
import { price } from "../lib/format.js";
import { advisePosition, adviceExplain } from "../lib/positions.js";
import { posInfo } from "../views/pozitii.js";

const kb = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8"));
const F = JSON.parse(readFileSync(new URL("./fixtures/tips_cases.json", import.meta.url), "utf8"));
const NOW = Date.parse("2026-12-08T09:00:00Z");

const near = (got, want, msg, tol = 0.01) =>
  assert.ok(typeof got === "number" && Math.abs(got - want) <= tol + 1e-12, `${msg}: got ${got}, want ${want}`);
const same = (got, want, msg) => (typeof want === "number" ? near(got, want, msg) : assert.deepEqual(got, want, msg));

/** Daily bars from log returns: t0, t0 + 1 day, …; closes 100 · exp(cumulative sum), starting at 100. */
function barsFrom(returns, t0 = 1764547200) {
  const t = [t0];
  const c = [100];
  let sum = 0;
  returns.forEach((r, i) => {
    sum += r;
    t.push(t0 + (i + 1) * 86400);
    c.push(100 * Math.exp(sum));
  });
  return { t, c };
}
const A = Array.from({ length: 60 }, (_, i) => (i % 2 === 0 ? 0.01 : -0.01)); // +r, −r, +r, −r, …
const B = Array.from({ length: 60 }, (_, i) => (i % 4 < 2 ? 0.01 : -0.01)); // +r, +r, −r, −r, …

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const merged = (a, b) => {
  if (!isObj(a) || !isObj(b)) return b;
  const out = { ...a };
  for (const [k, v] of Object.entries(b)) out[k] = merged(a[k], v);
  return out;
};

function inputOf(c) {
  const i = c.input;
  return {
    flag_texts: {}, zones: [], bars: null, sell_note: null, ...i,
    atr_pct: i.atr_pct ?? (i.atr > 0 && i.last > 0 ? (i.atr / i.last) * 100 : null),
  };
}

/** {input, ctx, kb, expect} for a fixture case. */
function caseOf(id) {
  const c = F.cases[id];
  const x = c.ctx ?? {};
  const input = inputOf(c);
  const ctx = {
    settings: { ...(typeof c.settings === "string" ? F[c.settings] : c.settings ?? F.settings0) },
    positions: (x.positions ?? []).map((pid) => ({ ...F.positions[pid] })),
    latest: { ...F.latest, fx: F.fx },
    live: typeof x.live === "string" ? F[x.live] : x.live ?? null,
    scorecard: x.scorecard ?? null,
    now: NOW,
  };
  if (x.calc) ctx.calc = { ...x.calc };
  if (x.heldBars === "uncorrelated") {
    input.bars = barsFrom(A);
    ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", class: "etf", currency: "EUR", bars: barsFrom(B) }]]);
  }
  return { input, ctx, kb: c.kb_patch ? merged(kb, c.kb_patch) : kb, expect: c.expect };
}

// ---- the fixture and the knowledge base -----------------------------------------------------

test("the fixture holds the §3.9 cases on the example account (1.000 €, EUR and USD)", () => {
  assert.deepEqual(Object.keys(F.cases), [
    "ex1", "ex2", "ex3", "ex4", "ex5a", "ex5b", "ex6", "ex6b", "ex7", "ex8", "ex9", "ex10", "ex10b", "ex11",
    "ex12_15", "ex12_2", "ex12_5",
  ]);
  assert.equal(Date.parse(F.now), NOW);
  assert.deepEqual(F.settings0, { account: 1000, currency: "EUR", risk_pct: 1, acc_ccys: ["EUR", "USD"] });
  assert.deepEqual(F.settingsOpt, { ...F.settings0, cfd_ok: true, max_lev: 1.5, first_trade: "2026-08-01", cfd_ok_at: "2026-11-20" });
  assert.deepEqual(F.fx, { EUR: 1, USD: 1.087, GBP: 0.86, CHF: 0.94, SEK: 11.3, PLN: 4.25, RON: 5.347, NOK: 11.6 });
  for (const [id, c] of Object.entries(F.cases)) {
    assert.ok(Object.hasOwn(c.expect, "answer") && Object.hasOwn(c.expect, "primary"), `${id} carries its answer and primary (spec §6.1)`);
  }
});

test("the fixture's ex5a and ex5b are plan E5's AMD: held 2 at 180, ATR 4,87868, the sell note at 170,12", () => {
  assert.deepEqual(F.positions.p2, { id: "p2", symbol: "AMD", entry: 180, qty: 2, stop: 165, date: "2026-11-10" });
  assert.deepEqual(F.cases.ex5a.ctx.positions, ["p2"]);
  for (const id of ["ex5a", "ex5b"]) {
    const { input, expect } = F.cases[id];
    assert.equal(input.atr, 4.87868, id);
    // T12's sell note names last − ATR at the class precision
    assert.equal(input.sell_note, `Dacă o ai: ieși sau strânge stop-ul la ${price(input.last - input.atr, input.cls)}. Nu o cumpăra acum.`, id);
    assert.ok(input.sell_note.includes(" 170,12."), id);
    assert.equal(expect.answer, "NU_E_CAZUL", id);
    assert.equal(expect.primary, "plan", id);
  }
});

test("TIP_IDS lists every tip of execution.json, in the file's order", () => {
  assert.equal(TIP_IDS.length, 46);
  assert.deepEqual([...TIP_IDS], Object.keys(kb.tips));
});

// The Romanian copy (text_ro, *_ro, the unit line) lives only in execution.json.
function withoutCopy(x) {
  if (Array.isArray(x)) return x.map(withoutCopy);
  if (!isObj(x)) return x;
  return Object.fromEntries(Object.entries(x).filter(([k]) => k !== "unit" && !k.endsWith("_ro")).map(([k, v]) => [k, withoutCopy(v)]));
}

test("DEFAULT_KB pins the numbers and dates of execution.json; the Romanian copy stays in the file", () => {
  assert.deepEqual(Object.keys(DEFAULT_KB).sort(), ["costs", "financing", "hold", "loss_share", "stock_cfd", "thresholds"]);
  for (const section of Object.keys(DEFAULT_KB)) assert.deepEqual(DEFAULT_KB[section], withoutCopy(kb[section]), section);
  assert.deepEqual(withoutCopy(DEFAULT_KB), DEFAULT_KB, "no Romanian copy in DEFAULT_KB");
});

test("kbOf: the loaded sections win; missing sections and keys come from DEFAULT_KB", () => {
  const k = kbOf(kb);
  assert.equal(k.tips, kb.tips, "other sections are the loaded ones");
  assert.deepEqual(k.financing, kb.financing);
  const none = kbOf({});
  assert.deepEqual(none.thresholds, DEFAULT_KB.thresholds);
  assert.deepEqual(none.stock_cfd, DEFAULT_KB.stock_cfd);
  assert.equal(none.sessions, undefined);
  assert.deepEqual(kbOf(null).hold, DEFAULT_KB.hold);
  const part = kbOf({ thresholds: { risk_max_pct: 2 }, stock_cfd: { markup_pct: 0.05 }, financing: { rates: { "stock:EUR": [0.002, 0.00571] } } });
  assert.equal(part.thresholds.risk_max_pct, 2);
  assert.equal(part.thresholds.atr_pct_max, 2);
  assert.equal(part.stock_cfd.markup_pct, 0.05);
  assert.equal(part.stock_cfd.margin_assumed_pct, 50);
  assert.deepEqual(part.stock_cfd.min_value, DEFAULT_KB.stock_cfd.min_value, "a missing key comes from DEFAULT_KB");
  assert.equal(part.financing.as_of, DEFAULT_KB.financing.as_of);
  assert.deepEqual(part.financing.rates["stock:EUR"], [0.002, 0.00571]);
  // One level deep: a loaded map replaces the default map whole, so an entry it leaves out stays unknown
  // and the gates fail closed on it ("rate unknown", "min value unknown").
  assert.equal(part.financing.rates["stock:USD"], undefined, "a rate the loaded map leaves out");
  const noEur = { ...kb, stock_cfd: { ...kb.stock_cfd, min_value: { USD: 50, GBP: 100 } } };
  assert.equal(kbOf(noEur).stock_cfd.min_value.EUR, undefined, "a minimum value the loaded map leaves out");
  assert.deepEqual(kbOf(noEur).stock_cfd.min_value, { USD: 50, GBP: 100 });
  const noRate = { ...kb, financing: { ...kb.financing, rates: { ...kb.financing.rates, "stock:EUR": null } } };
  assert.equal(kbOf(noRate).financing.rates["stock:EUR"], null, "a rate set to null stays null");
  assert.deepEqual(kbOf(noRate).financing.rates["stock:USD"], kb.financing.rates["stock:USD"]);
  assert.deepEqual(kbOf({ costs: { buy_tax_pct: { ".PA": 0.4 } } }).costs.buy_tax_pct, { ".PA": 0.4 });
  assert.equal(kbOf({ costs: { buy_tax_pct: { ".PA": 0.4 } } }).costs.fx_conversion_pct, 0.5);
  assert.deepEqual(kbOf({ stock_cfd: { min_value: null } }).stock_cfd.min_value, DEFAULT_KB.stock_cfd.min_value,
    "a key of the wrong kind counts as missing");
  assert.equal(kbOf({ loss_share: { text_ro: "x" } }).loss_share.text_ro, "x", "keys DEFAULT_KB lacks are the loaded ones");
  assert.equal(kbOf({ thresholds: null }).thresholds.risk_max_pct, 1, "a broken section counts as missing");
  assert.equal(kbOf({ thresholds: { risk_max_pct: "2" } }).thresholds.risk_max_pct, 1, "a value of the wrong type counts as missing");
  assert.equal(DEFAULT_KB.thresholds.risk_max_pct, 1, "DEFAULT_KB unchanged");
  assert.deepEqual(kbOf(kbOf(kb)), kbOf(kb));
});

test("kb.execution(): /data/kb/execution.json, or {} while it cannot be loaded", async () => {
  const realFetch = globalThis.fetch;
  const kbm = await import("../lib/kb.js");
  try {
    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    assert.deepEqual(await kbm.execution(), {});
    globalThis.fetch = async (url) => (String(url) === "/data/kb/execution.json"
      ? new Response(JSON.stringify(kb), { status: 200, headers: { "content-type": "application/json" } })
      : new Response("not found", { status: 404 }));
    assert.deepEqual(await kbm.execution(), kb);
  } finally {
    globalThis.fetch = realFetch;
  }
});

// ---- settings -------------------------------------------------------------------------------

test("execSettings: absent keys take the defaults (CFDs off, no leverage, EUR and USD)", () => {
  const s = execSettings({ currency: "EUR" });
  assert.equal(s.cfd_ok, false);
  assert.equal(s.max_lev, 1);
  assert.equal(s.max_lev_eff, 1);
  assert.deepEqual(s.acc_ccys, ["EUR", "USD"]);
  assert.ok(s.heldCcys instanceof Set);
  assert.deepEqual([...s.heldCcys].sort(), ["EUR", "USD"]);
  assert.equal(s.first_trade, null);
  assert.equal(s.cfd_ok_at, null);
  assert.deepEqual(execSettings({}).acc_ccys, kb.default_acc_ccys);
});

test("execSettings: the main currency joins the sub-accounts; the cap counts only with CFDs on", () => {
  const s = execSettings({ currency: "RON", acc_ccys: ["USD"], cfd_ok: true, max_lev: 2 });
  assert.deepEqual([...s.heldCcys].sort(), ["RON", "USD"]);
  assert.equal(s.max_lev, 2);
  assert.equal(s.max_lev_eff, 2);
  const off = execSettings({ cfd_ok: false, max_lev: 2 });
  assert.equal(off.max_lev, 2);
  assert.equal(off.max_lev_eff, 1);
  const opt = execSettings(F.settingsOpt);
  assert.equal(opt.cfd_ok, true);
  assert.equal(opt.max_lev_eff, 1.5);
  assert.equal(opt.first_trade, "2026-08-01");
  assert.equal(opt.cfd_ok_at, "2026-11-20");
  assert.deepEqual(execSettings({ acc_ccys: kb.acc_ccy_choices }).acc_ccys, kb.acc_ccy_choices);
});

test("execSettings: an invalid value counts as absent, so it never opens CFDs or leverage", () => {
  const s = execSettings({ cfd_ok: "true", max_lev: 3, acc_ccys: [], first_trade: "2026-13-01", cfd_ok_at: 20261120 });
  assert.equal(s.cfd_ok, false);
  assert.equal(s.max_lev, 1);
  assert.equal(s.max_lev_eff, 1);
  assert.deepEqual(s.acc_ccys, ["EUR", "USD"]);
  assert.equal(s.first_trade, null);
  assert.equal(s.cfd_ok_at, null);
  assert.equal(execSettings({ cfd_ok: true, max_lev: true }).max_lev_eff, 1);
  assert.deepEqual(execSettings({ acc_ccys: ["USD", "usd", "USD", "BTC"] }).acc_ccys, ["USD"], "filtered and deduplicated");
  assert.deepEqual(execSettings({ acc_ccys: ["BTC"] }).acc_ccys, ["EUR", "USD"]);
  const none = execSettings(null);
  assert.equal(none.cfd_ok, false);
  assert.deepEqual([...none.heldCcys].sort(), ["EUR", "USD"]);
});

// ---- inputs ---------------------------------------------------------------------------------

const INPUT_KEYS = ["atr", "atr_pct", "bars", "cls", "confidence", "cur", "earnings", "exchange", "flag_texts", "flags", "last",
  "liquid", "name", "plan", "sell_note", "symbol", "tradable", "verdict", "zones"];

const TOP = {
  s: "NVDA", n: "Nvidia", c: "stock_us", cur: "USD", v: "B", cf: "R", l: 138, rr: 1.7,
  plan: { e: 138, ea: null, s: 129.922, t1: 151.733, t2: 166.273 }, flags: ["earnings"], ap: 2.93, ed: "2026-12-13", ek: true,
};
const ROW = { s: "NVDA", x: "US", tr: true, lq: true };

test("fromTop: a latest.top row with its instruments row", () => {
  const i = fromTop(TOP, ROW);
  assert.deepEqual(Object.keys(i).sort(), INPUT_KEYS);
  assert.equal(i.symbol, "NVDA");
  assert.equal(i.name, "Nvidia");
  assert.equal(i.cls, "stock_us");
  assert.equal(i.cur, "USD");
  assert.equal(i.verdict, "CUMPĂRĂ");
  assert.equal(i.confidence, "ridicată");
  assert.equal(i.exchange, "US");
  assert.equal(i.tradable, true);
  assert.equal(i.liquid, true);
  assert.equal(i.last, 138);
  assert.deepEqual(i.plan, { entry: 138, entry_alt: null, stop: 129.922, t1: 151.733, t2: 166.273, rr1: 1.7 });
  assert.equal(i.plan.stop, 129.922);
  assert.equal(i.atr_pct, 2.93);
  assert.deepEqual(i.flags, ["earnings"]);
  assert.deepEqual(i.earnings, { date: "2026-12-13", checked: true });
});

test("fromTop: without ap, ed and ek the ATR % and the earnings date are unknown", () => {
  const { ap, ed, ek, ...rest } = TOP;
  const i = fromTop(rest, ROW);
  assert.equal(i.atr_pct, null);
  assert.deepEqual(i.earnings, { date: null, checked: false });
});

test("fromTop: an ATR % that is not positive is unknown, as in fromInst, so it never reads as calm", () => {
  assert.equal(fromTop({ ...TOP, ap: 0 }, ROW).atr_pct, null, "ATR 0 (a flat or halted series)");
  assert.equal(fromTop({ ...TOP, ap: -3 }, ROW).atr_pct, null, "a negative ATR % (a writer bug)");
  assert.equal(fromTop({ ...TOP, ap: "2.93" }, ROW).atr_pct, null, "not a number");
  const inst = instOf(F.cases.ex1.input);
  assert.equal(fromInst({ ...inst, atr: 0 }).atr_pct, null, "the instrument page on the same data");
  assert.equal(fromInst({ ...inst, atr: -1.5 }).atr_pct, null);
});

test("fromTop: tradable from the top row, then the instruments row; codes become names", () => {
  assert.equal(fromTop({ ...TOP, tr: false }, ROW).tradable, false);
  assert.equal(fromTop(TOP, { ...ROW, tr: false }).tradable, false);
  const bare = fromTop(TOP, null);
  assert.equal(bare.tradable, true);
  assert.equal(bare.liquid, null, "unknown liquidity stays unknown");
  assert.equal(bare.exchange, null);
  const w = fromTop({ ...TOP, v: "W", cf: "", plan: null }, ROW);
  assert.equal(w.verdict, "AȘTEAPTĂ");
  assert.equal(w.confidence, "");
  assert.equal(w.plan, null);
  assert.equal(fromTop({ ...TOP, v: "S", cf: "M" }, ROW).verdict, "VINDE");
  assert.equal(fromTop({ ...TOP, v: "N", cf: "S" }, ROW).confidence, "scăzută");
  assert.equal(fromTop(null, ROW), null);
});

/** A case input written as an instrument JSON (schema v1). */
function instOf(i) {
  return {
    schema: 1, symbol: i.symbol, name: i.name, class: i.cls, currency: i.cur, exchange: i.exchange,
    tradable: i.tradable, liquid: i.liquid, last: i.last, atr: i.atr,
    earnings_date: i.earnings?.date ?? null, earnings_checked: i.earnings?.checked === true,
    bars: { t: [1764547200, 1764633600], o: [1, 2], h: [1, 2], l: [1, 2], c: [i.last * 0.99, i.last], v: [0, 0] },
    levels: { zones: [{ lo: i.last * 1.05, hi: i.last * 1.06, touches: 2, kind: "R" }] },
    advice: {
      verdict: i.verdict, confidence: i.confidence,
      plan: i.plan && { ...i.plan, rr2: 3.5, risk_per_unit: i.plan.entry - i.plan.stop, currency: i.cur, notes_ro: [] },
      risk_flags: i.flags.map((code) => ({ code, text_ro: `Textul pentru ${code}` })),
      sell_note_ro: i.sell_note ?? null,
    },
  };
}

test("fromInst: the instrument JSON as an Input (ex1)", () => {
  const { input } = F.cases.ex1;
  const i = fromInst(instOf(input));
  assert.deepEqual(Object.keys(i).sort(), INPUT_KEYS);
  near(i.atr_pct, 2.927, "atr_pct", 0.001);
  assert.equal(i.atr, 4.03904);
  assert.equal(i.verdict, "CUMPĂRĂ");
  assert.equal(i.confidence, "ridicată");
  assert.equal(i.cls, "stock_us");
  assert.equal(i.cur, "USD");
  assert.equal(i.exchange, "US");
  assert.equal(i.tradable, true);
  assert.equal(i.liquid, true);
  assert.deepEqual(i.plan, input.plan);
  assert.deepEqual(i.flags, []);
  assert.deepEqual(i.earnings, { date: "2027-01-17", checked: true });
});

test("fromInst: risk-flag codes with their texts, the sell note, the zones and the bars", () => {
  const inst = instOf({ ...F.cases.ex5a.input, flags: ["earnings", "volatil"] });
  const i = fromInst(inst);
  assert.deepEqual(i.flags, ["earnings", "volatil"]);
  assert.deepEqual(i.flag_texts, { earnings: "Textul pentru earnings", volatil: "Textul pentru volatil" });
  assert.equal(i.sell_note, F.cases.ex5a.input.sell_note);
  assert.equal(i.verdict, "VINDE");
  assert.equal(i.plan, null);
  assert.deepEqual(i.zones, inst.levels.zones);
  assert.deepEqual(i.bars, { t: inst.bars.t, c: inst.bars.c });
});

test("fromInst: FĂRĂ ANALIZĂ has no plan; unknown values stay unknown", () => {
  const i = fromInst({
    symbol: "SOL-USD", name: "Solana", class: "crypto", currency: "USD", last: 95,
    advice: { verdict: "FĂRĂ ANALIZĂ", score: null, confidence: "", plan: null, risk_flags: [] },
  });
  assert.equal(i.verdict, "FĂRĂ ANALIZĂ");
  assert.equal(i.confidence, "");
  assert.equal(i.plan, null);
  assert.equal(i.atr, null);
  assert.equal(i.atr_pct, null);
  assert.equal(i.liquid, null);
  assert.equal(i.exchange, null);
  assert.equal(i.tradable, true);
  assert.deepEqual(i.earnings, { date: null, checked: false });
  assert.equal(i.bars, null);
  assert.deepEqual(i.zones, []);
  assert.equal(i.sell_note, null);
  assert.equal(fromInst(null), null);
});

// ---- prices and English terms ---------------------------------------------------------------

test("priceText: the instrument page's price style", () => {
  assert.equal(priceText(138, "stock_us", "USD"), "$138,00");
  assert.equal(priceText(36.5, "stock_ro", "RON"), "36,50 lei");
  assert.equal(priceText(2650, "stock_eu", "GBp"), "2.650,00 GBp");
  assert.equal(priceText(372, "stock_eu", "EUR"), "372,00 €");
  assert.equal(priceText(1.087, "forex", "USD"), "1,0870");
  assert.equal(priceText(7297, "index", "USD"), "7.297,00");
  assert.equal(priceText(78, "stock_eu", "CHF"), "78,00 CHF");
  assert.equal(priceText(NaN, "stock_us", "USD"), "—");
  assert.equal(priceText(null, "stock_us", "USD"), "—");
});

test("segments: the English xStation terms are tagged for <span lang=\"en\">", () => {
  assert.deepEqual(segments("Pune un Buy Limit la $138,00, apoi mută Sell Stop-ul."), [
    { text: "Pune un " }, { text: "Buy Limit", lang: "en" }, { text: " la $138,00, apoi mută " },
    { text: "Sell Stop", lang: "en" }, { text: "-ul." },
  ]);
  assert.deepEqual(segments("Stop-ul e planul."), [{ text: "Stop-ul e planul." }]);
  assert.deepEqual(segments(""), []);
  assert.deepEqual(segments(null), []);
});

test("segments: a term counts only as a whole word, in any case", () => {
  const tagged = (s) => segments(s).filter((x) => x.lang === "en").map((x) => x.text);
  assert.deepEqual(segments("xBuy Limit și Buy Limitx"), [{ text: "xBuy Limit și Buy Limitx" }]);
  assert.deepEqual(tagged("ăBuy Limit, 1Sell Stop, 𝐀Buy Stop"), [], "a letter or digit before it");
  assert.deepEqual(segments("Buy Limit-ul"), [{ text: "Buy Limit", lang: "en" }, { text: "-ul" }]);
  assert.deepEqual(tagged("stop-loss-ul și take-profit-ul"), ["stop-loss", "take-profit"]);
  assert.deepEqual(tagged("SELL STOP, apoi trailing stop"), ["SELL STOP", "trailing stop"]);
  assert.deepEqual(segments("xtrailing stop-loss"), [{ text: "xtrailing " }, { text: "stop-loss", lang: "en" }],
    "a term inside a word that is not one still counts");
});

test("tips.js has no regex lookbehind: Safari before 16.4 (iOS 15.4–16.3) cannot parse one", () => {
  const src = readFileSync(new URL("../lib/tips.js", import.meta.url), "utf8");
  assert.equal(/\(\?<[=!]/.test(src), false, "the module would fail to load, and every screen that imports it");
});

// ---- session times --------------------------------------------------------------------------

const at = (day) => Date.parse(`${day}T09:00:00Z`);

test("marketTimes: the US session in Romanian time, also in the weeks the clocks change apart", () => {
  assert.deepEqual(marketTimes("US", at("2026-12-08"), kb), { open: "16:30", open30: "17:00", close: "23:00", us_data: "15:30" });
  assert.deepEqual(marketTimes("US", at("2027-03-16"), kb), { open: "15:30", open30: "16:00", close: "22:00", us_data: "14:30" });
  assert.equal(marketTimes("US", at("2026-10-28"), kb).open, "15:30");
  assert.equal(marketTimes("US", at("2027-11-02"), kb).open, "15:30");
});

test("marketTimes: European exchanges; null for an exchange without sessions", () => {
  assert.deepEqual(marketTimes("XETRA", at("2026-12-08"), kb), { open: "10:00", open30: "10:30", close: "18:30", us_data: "15:30" });
  assert.equal(marketTimes("LSE", at("2026-12-08"), kb).open, "10:00");
  assert.equal(marketTimes("BVB", at("2026-12-08"), kb), null);
  assert.equal(marketTimes("US", at("2026-12-08"), {}), null, "no sessions before the file loads");
});

test("localTime: an exchange of kb.sessions or an IANA zone, on today's Bucharest date", () => {
  assert.equal(localTime("US", "09:30", NOW, kb), "16:30");
  assert.equal(localTime(kb.us_data.tz, kb.us_data.time, NOW, kb), "15:30");
  assert.equal(localTime("America/New_York", "08:30", at("2027-03-16"), kb), "14:30");
  assert.equal(localTime("Europe/London", "08:00", NOW, kb), "10:00");
  // 22:30 UTC on 13 March is already 14 March in Bucharest, the day the US clocks move: 15:30
  assert.equal(localTime("US", "09:30", Date.parse("2027-03-13T22:30:00Z"), kb), "15:30");
  assert.equal(localTime("BVB", "10:00", NOW, kb), null);
  assert.equal(localTime("US", "9.30", NOW, kb), null);
});

// ---- XTB symbols and the vehicle ------------------------------------------------------------

test("xtbSymbol: the suffix rule for stocks and the pinned map for ETFs", () => {
  assert.equal(xtbSymbol("NVDA", "stock_us", kb), "NVDA.US");
  assert.equal(xtbSymbol("SAP.DE", "stock_eu", kb), "SAP.DE");
  assert.equal(xtbSymbol("SHEL.L", "stock_eu", kb), "SHEL.UK");
  assert.equal(xtbSymbol("MC.PA", "stock_eu", kb), "MC.FR");
  assert.equal(xtbSymbol("NESN.SW", "stock_eu", kb), "NESN.CH");
  assert.equal(xtbSymbol("BRK-B", "stock_us", kb), null);
  assert.equal(xtbSymbol("VWCE.DE", "etf", kb), "VWCE.DE");
  assert.equal(xtbSymbol("EXS1.DE", "etf", kb), "DAXEX.DE");
  assert.equal(xtbSymbol("IWDA.AS", "etf", kb), null);
  assert.equal(xtbSymbol("XYZ.DE", "etf", kb), null, "an ETF missing from the map");
  assert.equal(xtbSymbol("TLV.RO", "stock_ro", kb), null);
  assert.equal(xtbSymbol("ABC.XX", "stock_eu", kb), null, "an unmapped suffix");
  assert.equal(xtbSymbol("^GSPC", "index", kb), null);
});

const inp = (symbol, cls, tradable = true, extra = {}) =>
  ({ symbol, name: symbol, cls, cur: "EUR", tradable, liquid: true, verdict: "AȘTEAPTĂ", confidence: "", plan: null, flags: [], ...extra });
const vctx = (over = {}) => ({ settings: F.settings0, positions: [], latest: { ...F.latest, fx: F.fx }, now: NOW, ...over });
const veh = (i, ctx = vctx()) => {
  const v = vehicle(i, ctx, kb);
  return { kind: v.kind, listed: v.listed, tip_id: v.tip_id, xtb_symbol: v.xtb_symbol, proxies: v.proxies.map((p) => p.yahoo) };
};

test("vehicle: one case per branch of §3.10", () => {
  const real = (tip_id, xtb_symbol, listed = true) => ({ kind: "real", listed, tip_id, xtb_symbol, proxies: [] });
  assert.deepEqual(veh(inp("NVDA", "stock_us", true, { cur: "USD" })), real("veh_real_stock", "NVDA.US"));
  assert.deepEqual(veh(inp("SAP.DE", "stock_eu")), real("veh_real_stock", "SAP.DE"));
  assert.deepEqual(veh(inp("VWCE.DE", "etf")), real("veh_real_etf", "VWCE.DE"));
  assert.deepEqual(veh(inp("IWDA.AS", "etf")), real("veh_etf_other_listing", null, false));
  assert.deepEqual(veh(inp("4GLD.DE", "etf")), real("veh_real_etc", "4GLD.DE"));
  assert.deepEqual(veh(inp("CRUD.L", "etf", true, { cur: "USD" })), real("veh_real_etc_futures", "CRUD.UK"));
  assert.deepEqual(veh(inp("SGLN.L", "etf", true, { cur: "GBp" })), real("veh_etf_other_listing", null, false));
  const crypto = veh(inp("ETH-USD", "crypto", true, { cur: "USD" }), vctx({ settings: F.settingsOpt }));
  assert.deepEqual(crypto, { kind: "cfd_only", listed: false, tip_id: "veh_crypto", xtb_symbol: null, proxies: [] }, "crypto stays a CFD with CFDs on");
  assert.deepEqual(veh(inp("TLV.RO", "stock_ro", true, { cur: "RON" })),
    { kind: "none_at_broker", listed: false, tip_id: "veh_bvb", xtb_symbol: null, proxies: [] });
  assert.deepEqual(veh(inp("^TNX", "index", false, { cur: "USD" })),
    { kind: "inverse", listed: false, tip_id: "veh_inverse", xtb_symbol: null, proxies: ["IDTL.L"] });
  assert.deepEqual(veh(inp("EURUSD=X", "forex", false, { cur: "USD" })),
    { kind: "forex", listed: false, tip_id: "veh_forex", xtb_symbol: null, proxies: [] });
  assert.deepEqual(veh(inp("^VIX", "index", false, { cur: "USD" })),
    { kind: "context", listed: false, tip_id: "veh_context", xtb_symbol: null, proxies: [] });
  assert.deepEqual(veh(inp("XYZ", "stock_us", false, { cur: "USD" })).kind, "context", "a stock that is not tradable");
  assert.deepEqual(veh(inp("^GDAXI", "index", false)).proxies, ["EXS1.DE"]);
});

test("vehicle: a proxy carries its XTB symbol, note, verdict and currency", () => {
  const bz = vehicle(inp("BZ=F", "commodity", false, { cur: "USD" }), vctx(), kb);
  assert.equal(bz.kind, "proxy");
  assert.equal(bz.tip_id, "veh_proxy");
  assert.deepEqual(bz.proxies, [{ yahoo: "CRUD.L", xtb: "CRUD.UK", kind: "etc", note_ro: "petrol WTI, nu Brent", v: null, cur: null }]);
  const dax = vehicle(inp("^GDAXI", "index", false), vctx(), kb);
  assert.deepEqual(dax.proxies, [{ yahoo: "EXS1.DE", xtb: "DAXEX.DE", kind: "etf", note_ro: null, v: "W", cur: "EUR" }]);
});

test("vehicle: proxy order is the index currency when held, then the held currencies, then the kb order", () => {
  const gspc = inp("^GSPC", "index", false, { cur: "USD" });
  const order = (acc_ccys) => vehicle(gspc, vctx({ settings: { ...F.settings0, acc_ccys } }), kb).proxies.map((p) => p.yahoo);
  assert.deepEqual(order(["EUR", "USD"]), ["CSPX.L", "SXR8.DE", "VUAA.DE", "VUSA.L"]);
  assert.deepEqual(order(["EUR"]), ["SXR8.DE", "VUAA.DE", "CSPX.L", "VUSA.L"]);
  const first = vehicle(gspc, vctx(), kb).proxies[0];
  assert.equal(first.v, "W");
  assert.equal(first.cur, "USD");
  assert.equal(first.xtb, "CSPX.UK");
});

test("vehicle: the proxy in the index's own currency comes first whatever the kb order", () => {
  // The shipped kb already lists CSPX.L first, so this test-only kb lists it last.
  const byYahoo = Object.fromEntries(kb.proxies["^GSPC"].map((p) => [p.yahoo, p]));
  const cspxLast = ["SXR8.DE", "VUAA.DE", "VUSA.L", "CSPX.L"].map((y) => byYahoo[y]);
  const kbx = { ...kb, proxies: { ...kb.proxies, "^GSPC": cspxLast } };
  const gspc = inp("^GSPC", "index", false, { cur: "USD" });
  const order = (acc_ccys) => vehicle(gspc, vctx({ settings: { ...F.settings0, acc_ccys } }), kbx).proxies.map((p) => p.yahoo);
  assert.deepEqual(order(["EUR", "USD"]), ["CSPX.L", "SXR8.DE", "VUAA.DE", "VUSA.L"], "USD held: CSPX.L first");
  assert.deepEqual(order(["EUR"]), ["SXR8.DE", "VUAA.DE", "VUSA.L", "CSPX.L"], "USD not held: CSPX.L keeps its kb place");
});

// ---- free cash and held risk ----------------------------------------------------------------

const p1 = F.positions.p1;
const pctx = (positions, rows = [], over = {}) => ({
  settings: F.settings0, positions,
  latest: { ...F.latest, fx: F.fx, instruments: [...F.latest.instruments, ...rows] }, now: NOW, ...over,
});
const NVDA_ROW = { s: "NVDA", c: "stock_us", cur: "USD", l: 138, v: "B" };

test("freeCash: the account minus the real positions at their current value", () => {
  const r = freeCash(pctx([p1]), kb);
  near(r.real_open, 600, "real_open");
  near(r.cfd_margin, 0, "cfd_margin");
  near(r.free, 400, "free");
  assert.deepEqual(r.missing, []);
  near(freeCash(pctx([]), kb).free, 1000, "no positions");
  near(freeCash(pctx([p1], [], { calc: { account: 2000, risk: 1 } }), kb).free, 1400, "the calculator's account");
});

test("freeCash: a CFD position ties up its assumed margin (50% of the value)", () => {
  const cfd = { id: "p3", symbol: "NVDA", entry: 138, qty: 2, stop: 130, date: "2026-12-01", vehicle: "cfd" };
  const r = freeCash(pctx([p1, cfd], [NVDA_ROW]), kb);
  near(r.real_open, 600, "real_open");
  near(r.cfd_margin, 126.95, "cfd_margin");
  near(r.free, 273.05, "free");
  const eth = { id: "p4", symbol: "ETH-USD", entry: 1400, qty: 0.1, stop: 1300, date: "2026-12-01" };
  const c = freeCash(pctx([eth], [{ s: "ETH-USD", c: "crypto", cur: "USD", l: 1469 }]), kb);
  near(c.real_open, 0, "crypto is a CFD by class");
  near(c.cfd_margin, 67.57, "crypto margin");
  const stockMargin20 = merged(kb, { stock_cfd: { margin_assumed_pct: 20 } });
  near(freeCash(pctx([eth], [{ s: "ETH-USD", c: "crypto", cur: "USD", l: 1469 }]), stockMargin20).cfd_margin, 67.57,
    "crypto stays at 1:2 (classes.crypto.esma_max) when the stock-CFD margin changes");
  near(freeCash(pctx([p1, cfd], [NVDA_ROW]), stockMargin20).cfd_margin, 50.78, "a stock CFD follows it");
});

test("freeCash: a holding is valued from latest.instruments alone, so every screen frees the same cash", () => {
  // a failed run left VWCE.DE without a last close, while its loaded inst file says 190
  const failed = { fx: F.fx, instruments: [{ s: "VWCE.DE", c: "etf", cur: "EUR", l: null }] };
  const heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", class: "etf", currency: "EUR", last: 190 }]]);
  const azi = freeCash(pctx([p1], [], { latest: failed }), kb);
  near(azi.real_open, 600, "qty × entry");
  assert.deepEqual(freeCash(pctx([p1], [], { latest: failed, heldInsts }), kb), azi, "the instrument page frees the same");
  assert.equal(heldRisk(pctx([p1], [], { latest: failed, heldInsts }), kb).open_risk_acc, 10);
  const off = { id: "p10", symbol: "OFF.DE", entry: 50, qty: 2, stop: 45, date: "2026-11-20" };
  const offInst = new Map([["OFF.DE", { symbol: "OFF.DE", class: "stock_eu", currency: "EUR", last: 55 }]]);
  assert.deepEqual(freeCash(pctx([off], [], { heldInsts: offInst }), kb).missing, ["OFF.DE"], "no row: missing on every screen");
  assert.equal(heldRisk(pctx([off], [], { heldInsts: offInst }), kb).open_risk_acc, null);
  // one recommended quantity on Azi (no heldInsts) and on the instrument page (ex10)
  const { input, ctx } = caseOf("ex10");
  const latest = { ...ctx.latest, instruments: ctx.latest.instruments.map((r) => (r.s === "VWCE.DE" ? { ...r, l: null } : r)) };
  const page = recommendedSize(input, { ...ctx, latest, heldInsts: new Map([["VWCE.DE", { ...ctx.heldInsts.get("VWCE.DE"), last: 190 }]]) }, kb);
  const onAzi = recommendedSize(input, { ...ctx, latest, heldInsts: undefined }, kb);
  same(page.qty, 1.5, "qty");
  assert.equal(page.limited_by, "cash");
  assert.equal(onAzi.qty, page.qty, "Azi recommends the same quantity");
});

test("freeCash and heldRisk: a quantity or a price that is not positive counts as unknown", () => {
  const short5 = { id: "p11", symbol: "AMD", entry: 180, qty: -5, stop: 165, date: "2026-11-25" }; // saved outside the sheet
  const r = freeCash(pctx([p1, short5]), kb);
  assert.deepEqual(r.missing, ["AMD"]);
  near(r.real_open, 600, "real_open");
  near(r.free, 400, "never more than the account");
  const h = heldRisk(pctx([p1, short5]), kb);
  assert.equal(h.open_risk_acc, null, "the total-risk checks fail closed");
  assert.equal(h.by_symbol.AMD, null);
  assert.deepEqual(h.no_stop, []);
  assert.deepEqual(freeCash(pctx([{ ...p1, qty: 0 }]), kb).missing, ["VWCE.DE"], "qty 0");
  const rowAt = (l) => ({ latest: { fx: F.fx, instruments: [{ s: "VWCE.DE", c: "etf", cur: "EUR", l }] } });
  near(freeCash(pctx([p1], [], rowAt(0)), kb).real_open, 600, "a last close of 0: the entry counts");
  near(freeCash(pctx([p1], [], rowAt(-150)), kb).real_open, 600, "a negative last close: the entry counts");
  assert.deepEqual(freeCash(pctx([{ ...p1, entry: -150 }], [], rowAt(null)), kb).missing, ["VWCE.DE"], "no positive price at all");
  const { input, ctx } = caseOf("ex10");
  const s = recommendedSize(input, { ...ctx, positions: [...ctx.positions, short5] }, kb);
  same(s.qty, 1.5, "qty");
  assert.equal(s.limited_by, "cash", "the cash limit holds");
});

test("freeCash: an unconvertible position is listed in missing and left out", () => {
  const jp = { id: "p5", symbol: "7203.T", entry: 2800, qty: 10, stop: 2600, date: "2026-12-01" };
  const r = freeCash(pctx([p1, jp], [{ s: "7203.T", c: "stock_eu", cur: "JPY", l: 2850 }]), kb);
  assert.deepEqual(r.missing, ["7203.T"]);
  near(r.free, 400, "free");
  const unknown = { id: "p6", symbol: "NOROW", entry: 10, qty: 1, stop: 9, date: "2026-12-01" };
  assert.deepEqual(freeCash(pctx([unknown]), kb).missing, ["NOROW"], "no row, so no currency");
});

const TLV_ROW = { s: "TLV.RO", c: "stock_ro", cur: "RON", l: 36.5 };
const tlv = { id: "p13", symbol: "TLV.RO", entry: 36.5, qty: 100, stop: 34.9, date: "2026-12-04" }; // 3.650 lei ≈ 682,63 €
const snp = { id: "p14", symbol: "SNP.RO", entry: 0.8, qty: 1000, stop: 0.75, date: "2026-11-20" }; // no latest.instruments row

test("freeCash: a BVB holding sits at a Romanian broker, so the XTB account's free cash leaves it out", () => {
  const r = freeCash(pctx([p1, tlv], [TLV_ROW]), kb);
  near(r.real_open, 600, "real_open: VWCE.DE only");
  near(r.cfd_margin, 0, "cfd_margin");
  near(r.free, 400, "free");
  assert.deepEqual(r.missing, []);
  const noRow = freeCash(pctx([p1, snp]), kb);
  assert.deepEqual(noRow.missing, [], "without a row, the .RO suffix still marks it");
  near(noRow.free, 400, "free without a row");
  // a position saved as a CFD stays a CFD, as in spec §2.13 (crypto, then vehicle cfd, then stock_ro)
  near(freeCash(pctx([{ ...tlv, vehicle: "cfd" }], [TLV_ROW]), kb).cfd_margin, 3650 / 5.347 / 2, "CFD margin");
});

test("heldRisk: a BVB holding still counts in the open risk and the pace", () => {
  const h = heldRisk(pctx([p1, tlv], [TLV_ROW]), kb);
  near(h.by_symbol["TLV.RO"], 160 / 5.347, "TLV.RO: 100 × 1,60 lei");
  near(h.open_risk_acc, 10 + 160 / 5.347, "open_risk_acc");
  assert.equal(h.entries7, 1, "its date counts toward the pace");
  assert.equal(heldRisk(pctx([p1, snp]), kb).open_risk_acc, null, "a BVB holding that cannot be valued makes the total unknown");
});

test("recommendedSize: a BVB holding does not shrink an XTB size", () => {
  const { input } = caseOf("ex10");
  const s = recommendedSize(input, pctx([tlv], [TLV_ROW]), kb);
  near(s.free, 1000, "free: the whole XTB account");
  same(s.qty, 1.67, "qty");
  assert.equal(s.limited_by, "ideal");
  assert.equal(s.fits, true);
});

test("freeCash: without a current price the entry price counts", () => {
  const r = freeCash(pctx([p1], [], { latest: { fx: F.fx, instruments: [{ s: "VWCE.DE", c: "etf", cur: "EUR" }] } }), kb);
  near(r.real_open, 600, "qty × entry");
});

test("heldRisk: the open risk of held positions in the account currency", () => {
  const r = heldRisk(pctx([p1]), kb);
  near(r.open_risk_acc, 10, "open_risk_acc");
  assert.deepEqual(r.no_stop, []);
  assert.equal(r.entries7, 0);
  near(r.by_symbol["VWCE.DE"], 10, "by_symbol");
  const cfd = { id: "p3", symbol: "NVDA", entry: 138, qty: 2, stop: 130, date: "2026-11-01", vehicle: "cfd" };
  near(heldRisk(pctx([p1, cfd], [NVDA_ROW]), kb).open_risk_acc, 10 + 16 / 1.087, "a USD position converted");
  assert.equal(heldRisk(pctx([]), kb).open_risk_acc, 0);
  const above = heldRisk(pctx([{ ...p1, stop: 155 }, cfd], [NVDA_ROW]), kb); // VWCE.DE's stop above its last close
  near(above.open_risk_acc, 16 / 1.087, "a stop above the price counts 0, never less");
  assert.equal(above.by_symbol["VWCE.DE"], 0);
  const twice = heldRisk(pctx([p1, { ...p1, id: "p1b" }]), kb);
  near(twice.by_symbol["VWCE.DE"], 20, "two positions on one symbol add up");
  near(twice.open_risk_acc, 20, "open_risk_acc");
});

test("heldRisk: a position without a stop, or without a rate, makes the total unknown", () => {
  const x = { id: "p7", symbol: "X", entry: 10, qty: 1, stop: null, date: "2026-11-01" };
  const r = heldRisk(pctx([p1, x], [{ s: "X", c: "stock_us", cur: "USD", l: 11 }]), kb);
  assert.equal(r.open_risk_acc, null);
  assert.deepEqual(r.no_stop, ["X"]);
  assert.equal(r.by_symbol.X, null);
  near(r.by_symbol["VWCE.DE"], 10, "the others keep their risk");
  const jp = { id: "p5", symbol: "7203.T", entry: 2800, qty: 10, stop: 2600, date: "2026-12-01" };
  const noRate = heldRisk(pctx([p1, jp], [{ s: "7203.T", c: "stock_eu", cur: "JPY", l: 2850 }]), kb);
  assert.equal(noRate.open_risk_acc, null);
  assert.deepEqual(noRate.no_stop, [], "no_stop lists missing stops only, and the JPY position has one");
  assert.equal(noRate.by_symbol["7203.T"], null);
});

test("heldRisk: entries7 counts the positions dated in the last 7 Bucharest days", () => {
  const on = (id, date) => ({ ...p1, id, date });
  assert.equal(heldRisk(pctx([on("a", "2026-12-03"), on("b", "2026-12-05"), on("c", "2026-12-07")]), kb).entries7, 3);
  assert.equal(heldRisk(pctx([on("a", "2026-12-02"), on("b", "2026-12-01"), on("c", "x")]), kb).entries7, 1, "today − 6 counts, today − 7 does not");
});

test("Bucharest calendar days: at 22:30 UTC it is already the next day in Bucharest", () => {
  const late = Date.parse("2026-12-07T22:30:00Z"); // 00:30 on 8 December in Bucharest, still 7 December in UTC
  const on = (id, date) => ({ ...p1, id, date });
  assert.equal(heldRisk(pctx([on("a", "2026-12-01")], [], { now: late }), kb).entries7, 0, "8 Dec − 7 does not count");
  assert.equal(heldRisk(pctx([on("a", "2026-12-02")], [], { now: late }), kb).entries7, 1, "8 Dec − 6 counts");
  const { input, ctx } = caseOf("ex1");
  const s = recommendedSize({ ...input, earnings: { date: "2026-12-22", checked: true } }, { ...ctx, now: late }, kb);
  assert.equal(s.ed, 14, "14 days from 8 December");
  assert.equal(s.half, "rezultate");
  same(s.qty, 0.67, "qty");
});

// ---- correlation ----------------------------------------------------------------------------

test("correlation: identical bars 1, mirrored bars −1", () => {
  const a = barsFrom(B);
  near(correlation(a, a), 1, "identical", 1e-9);
  near(correlation(a, { t: a.t, c: a.c.map((x) => 1 / x) }), -1, "mirrored", 1e-9);
});

test("correlation: the alternating patterns A and B over 60 returns give 0", () => {
  near(correlation(barsFrom(A), barsFrom(B)), 0, "A vs B", 1e-9);
  near(correlation(barsFrom(A), barsFrom(B), { days: 60, minOverlap: 40 }), 0, "explicit options", 1e-9);
});

test("correlation: only the last `days` common returns count", () => {
  // 40 identical returns, then A against B: the last 60 returns are uncorrelated, the whole history is not
  const X = Array.from({ length: 40 }, (_, i) => 0.02 * Math.sin(0.9 * i));
  const a = barsFrom([...X, ...A]);
  const b = barsFrom([...X, ...B]);
  near(correlation(a, b), 0, "the last 60 returns are A vs B", 1e-9);
  near(correlation(a, b, { days: 60, minOverlap: 40 }), 0, "explicit options", 1e-9);
  const all = correlation(a, b, { days: 100 });
  assert.ok(all > 0.5, `all 100 returns move together: ${all}`);
});

test("correlation: null below the minimum overlap or without variation", () => {
  near(correlation(barsFrom(A.slice(0, 40)), barsFrom(B.slice(0, 40))), 0, "exactly 40 common returns are enough", 1e-9);
  assert.equal(correlation(barsFrom(A.slice(0, 39)), barsFrom(B.slice(0, 39))), null, "39 are not");
  assert.equal(correlation(barsFrom(A.slice(0, 30)), barsFrom(B.slice(0, 30))), null);
  assert.equal(correlation(barsFrom(A), { t: barsFrom(A).t.slice(0, 31), c: barsFrom(B).c.slice(0, 31) }), null, "30 common returns");
  const flat = barsFrom(new Array(60).fill(0));
  assert.equal(correlation(flat, barsFrom(A)), null);
  assert.equal(correlation(null, barsFrom(A)), null);
});

test("correlation: aligned on common timestamps, so weekend bars drop out", () => {
  const r7 = Array.from({ length: 90 }, (_, i) => 0.01 * Math.sin(i * 1.3));
  const rs = Array.from({ length: 90 }, (_, i) => 0.006 * Math.sin(i * 1.3) + 0.008 * Math.cos(i * 0.7));
  const all = barsFrom(r7); // 7 bars a week (crypto)
  const weekdays = (b) => {
    const keep = b.t.map((t) => new Date(t * 1000).getUTCDay()).map((d) => d >= 1 && d <= 5);
    return { t: b.t.filter((_, i) => keep[i]), c: b.c.filter((_, i) => keep[i]) };
  };
  const stock = weekdays(barsFrom(rs)); // weekdays only
  assert.ok(stock.t.length - 1 >= 40, "at least 40 common returns");
  const rho = correlation(all, stock);
  assert.ok(typeof rho === "number" && rho >= -1 && rho <= 1, `rho ${rho}`);
  assert.equal(rho, correlation(weekdays(all), stock), "the same as both series on weekdays only");
});

// ---- the recommended size -------------------------------------------------------------------

const SIZE_KEYS = ["verb", "reason", "ideal_qty", "V", "pct_acc", "loss", "qty", "value", "rec_loss", "half", "limited_by",
  "fit_qty", "half_qty", "free"];

for (const id of Object.keys(F.cases)) {
  test(`recommendedSize: ${id} gives the §3.9 numbers`, () => {
    const { input, ctx, kb: k, expect } = caseOf(id);
    const size = recommendedSize(input, ctx, k);
    if (Object.hasOwn(expect, "size")) {
      assert.equal(size, expect.size);
      return;
    }
    assert.ok(size, "a size");
    for (const key of SIZE_KEYS) if (Object.hasOwn(expect, key)) same(size[key], expect[key], key);
  });
}

test("recommendedSize: ex1 buys the ideal size, which fits", () => {
  const { input, ctx } = caseOf("ex1");
  const s = recommendedSize(input, ctx, kb);
  for (const [k, v] of Object.entries({ verb: "buy", reason: null, ideal_qty: 1.34, qty: 1.34, value: 170.12, rec_loss: 9.96,
    limited_by: "ideal", half: null, fit_qty: 7.87 })) same(s[k], v, k);
  near(s.stop_pct, 5.85, "stop_pct");
  near(s.risk_acc, 10, "risk_acc");
  assert.equal(s.step, 0.01);
  near(s.value_inst, 184.92, "value_inst");
  assert.equal(s.ed, 40);
  near(s.fit_value, 7.87 * 138 / 1.087, "fit_value");
  near(s.fit_loss, 7.87 * 8.078 / 1.087, "fit_loss");
  assert.equal(s.fits, true);
  assert.deepEqual(Object.keys(s).sort(), ["V", "ed", "fit_loss", "fit_qty", "fit_value", "fits", "free", "half", "half_qty", "half_sym",
    "ideal_qty", "limited_by", "loss", "pct_acc", "qty", "reason", "rec_loss", "risk_acc", "step", "stop_pct", "value", "value_inst",
    "verb"]);
});

test("recommendedSize: ex6 takes half before the earnings report, under the cash limit", () => {
  const { input, ctx } = caseOf("ex6");
  const s = recommendedSize(input, ctx, kb);
  for (const [k, v] of Object.entries({ ideal_qty: 2.77, fit_qty: 2, half_qty: 1.38, qty: 1.38, half: "rezultate", limited_by: "half",
    value: 276.0, rec_loss: 4.97 })) same(s[k], v, k);
  assert.equal(s.ed, 3);
  near(s.loss, 9.97, "loss at the ideal 2,77 (spec §3.4), not at the recommended 1,38");
  near(s.value_inst, 276, "value_inst of the recommended 1,38");
  assert.equal(s.fits, false, "the ideal 2,77 does not fit, whatever halves it");
  const sixB = caseOf("ex6b");
  const b = recommendedSize(sixB.input, sixB.ctx, kb);
  assert.equal(b.limited_by, "half");
  assert.equal(b.fits, true, "ex6b's ideal 0,49 fits, though the report halves it");
});

test("recommendedSize: the half reasons in order (earnings, PERICOL, correlation); ρ halves from 0,7", () => {
  const six = caseOf("ex6");
  const pericol6 = { ...six.ctx, latest: { ...six.ctx.latest, mood: { level: "PERICOL" } } };
  assert.equal(recommendedSize(six.input, pericol6, kb).half, "rezultate", "earnings before PERICOL");
  const ten = caseOf("ex10");
  const mix = (k) => barsFrom(A.map((r, i) => r + k * B[i])); // ρ(A, A + k·B) = 1 / √(1 + k²)
  const held = (bars) => ({ ...ten.ctx, heldInsts: new Map([["VWCE.DE", { symbol: "VWCE.DE", bars }]]) });
  const inputA = { ...ten.input, bars: barsFrom(A) };
  near(correlation(inputA.bars, mix(1.1)), 1 / Math.sqrt(2.21), "ρ for k = 1,1", 1e-9);
  near(correlation(inputA.bars, mix(1)), 1 / Math.sqrt(2), "ρ for k = 1", 1e-9);
  assert.equal(recommendedSize(inputA, held(mix(1.1)), kb).half, null, "ρ ≈ 0,673 keeps the size");
  assert.equal(recommendedSize(inputA, held(mix(1)), kb).half, "corelatie", "ρ ≈ 0,707 halves");
  const pericol10 = { ...held(mix(1)), latest: { ...ten.ctx.latest, mood: { level: "PERICOL" } } };
  assert.equal(recommendedSize(inputA, pericol10, kb).half, "pericol", "PERICOL before correlation");
});

test("recommendedSize: ex10 buys what fits in the free cash", () => {
  const { input, ctx } = caseOf("ex10");
  const s = recommendedSize(input, ctx, kb);
  for (const [k, v] of Object.entries({ qty: 1.5, limited_by: "cash", value: 399.0, rec_loss: 8.98, half: null })) same(s[k], v, k);
  assert.equal(s.fits, false);
});

test("recommendedSize: half in a PERICOL market (the newer mood wins)", () => {
  const { input, ctx } = caseOf("ex1");
  const s = recommendedSize(input, { ...ctx, latest: { ...ctx.latest, mood: { level: "PERICOL" } } }, kb);
  same(s.qty, 0.67, "qty");
  assert.equal(s.half, "pericol");
  assert.equal(s.limited_by, "half");
  const live = { updated_at: "2026-12-08T08:45:00Z", mood: { level: "PERICOL", t: "2026-12-08T08:30:00Z" } };
  assert.equal(recommendedSize(input, { ...ctx, live }, kb).half, "pericol", "live mood newer than the analysis");
  const old = { updated_at: "2026-12-07T10:00:00Z", mood: { level: "PERICOL", t: "2026-12-07T10:00:00Z" } };
  assert.equal(recommendedSize(input, { ...ctx, live: old }, kb).half, null, "the analysis is newer");
});

test("recommendedSize: half next to a correlated held position; unknown correlation keeps the size", () => {
  const { input, ctx } = caseOf("ex10");
  const corr = { ...ctx, heldInsts: new Map([["VWCE.DE", { symbol: "VWCE.DE", bars: barsFrom(A) }]]) };
  const s = recommendedSize(input, corr, kb);
  assert.equal(s.half, "corelatie");
  same(s.half_qty, 0.83, "half_qty");
  same(s.qty, 0.83, "qty");
  assert.equal(s.limited_by, "half");
  assert.equal(recommendedSize(input, { ...ctx, heldInsts: new Map() }, kb).half, null, "bars not loaded yet");
  assert.equal(recommendedSize(input, { ...ctx, heldInsts: undefined }, kb).half, null, "Azi skips it");
  const self = { ...ctx, positions: [{ ...p1, id: "p8", symbol: "SIE.DE", entry: 250, qty: 1, stop: 240 }],
    heldInsts: new Map([["SIE.DE", { symbol: "SIE.DE", bars: barsFrom(A) }]]) };
  assert.equal(recommendedSize(input, self, kb).half, null, "the same symbol is not a look-alike");
});

test("recommendedSize: the earnings date comes from the instrument, then live.earnings, then the flag", () => {
  const { input, ctx } = caseOf("ex1");
  const noDate = { ...input, earnings: { date: null, checked: false } };
  const live = (date) => ({ updated_at: "2026-12-08T08:45:00Z", earnings: [{ symbol: "NVDA", name: "Nvidia", date, time: "amc", eps_fc: 1 }] });
  const near2 = recommendedSize(noDate, { ...ctx, live: live("2026-12-10") }, kb);
  assert.equal(near2.ed, 2);
  assert.equal(near2.half, "rezultate");
  const far = recommendedSize(noDate, { ...ctx, live: live("2026-12-30") }, kb);
  assert.equal(far.ed, 22);
  assert.equal(far.half, null, "22 days: hold the full size");
  const several = {
    updated_at: "2026-12-08T08:45:00Z",
    earnings: [["NVDA", "2026-12-10"], ["NVDA", "2026-12-20"], ["NVDA", "2026-12-01"], ["AMD", "2026-12-09"]].map(([symbol, date]) => ({ symbol, date })),
  };
  assert.equal(recommendedSize(noDate, { ...ctx, live: several }, kb).ed, 2, "the nearest upcoming entry of the symbol, in any order");
  const edge = recommendedSize({ ...input, earnings: { date: "2026-12-22", checked: true } }, ctx, kb);
  assert.equal(edge.ed, 14);
  assert.equal(edge.half, "rezultate", "14 days still halves");
  assert.equal(recommendedSize({ ...input, earnings: { date: "2026-12-23", checked: true } }, ctx, kb).half, null);
  const flag = recommendedSize({ ...noDate, flags: ["earnings"] }, ctx, kb);
  assert.equal(flag.ed, null);
  assert.equal(flag.half, "rezultate");
  // the report day itself halves (the riskiest day); a report already out does not
  const reportDay = recommendedSize(noDate, { ...ctx, live: live("2026-12-08") }, kb);
  assert.equal(reportDay.ed, 0);
  assert.equal(reportDay.half, "rezultate", "the report is today");
  same(reportDay.qty, 0.67, "qty on the report day");
  // a date that has passed is not the next report: the instrument file is older than it, so it is ignored and nothing is halved
  for (const date of ["2026-12-07", "2026-12-05"]) {
    const out = recommendedSize({ ...input, earnings: { date, checked: true } }, ctx, kb);
    assert.equal(out.ed, null, date);
    assert.equal(out.half, null, `${date}: the report is out`);
    same(out.qty, 1.34, `${date}: qty`);
  }
  const pastOnly = recommendedSize(noDate, { ...ctx, live: live("2026-12-01") }, kb);
  assert.equal(pastOnly.ed, null, "a live.earnings entry in the past is not the next date");
  assert.equal(pastOnly.half, null);
});

const SHEL = {
  symbol: "SHEL.L", name: "Shell", cls: "stock_eu", cur: "GBp", exchange: "LSE", tradable: true, liquid: true,
  last: 2650, atr: 78.0231, atr_pct: 2.94, verdict: "CUMPĂRĂ", confidence: "ridicată",
  plan: { entry: 2650, entry_alt: null, stop: 2493.9538, t1: 2915.28, t2: 3196.16, rr1: 1.7 },
  flags: [], flag_texts: {}, earnings: { date: null, checked: false }, zones: [], bars: null, sell_note: null,
};

test("recommendedSize: the FX fee and the buy tax shrink what fits in the free cash", () => {
  const worth900 = { id: "p9", symbol: "VWCE.DE", entry: 150, qty: 6, stop: 147.5, date: "2026-11-20" }; // 900 €
  const ctx = pctx([worth900]);
  const s = recommendedSize(SHEL, ctx, kb);
  near(s.free, 100, "free");
  assert.equal(s.fit_qty, 3.21, "0,5% conversion and 0,5% UK tax included");
  near(s.V, 169.78, "V");
  const gbpHeld = { ...ctx, settings: { ...F.settings0, acc_ccys: ["EUR", "USD", "GBP"] } };
  assert.equal(recommendedSize(SHEL, gbpHeld, kb).fit_qty, 3.22, "no conversion with a GBP sub-account");
  const noTax = merged(kb, { costs: { buy_tax_pct: { ".L": 0 } } });
  assert.equal(recommendedSize(SHEL, gbpHeld, noTax).fit_qty, 3.24, "neither the fee nor the tax");
  const { input } = caseOf("ex1");
  const cspx = { ...input, symbol: "CSPX.L", name: "iShares Core S&P 500", cls: "etf", cur: "USD", exchange: "LSE" };
  assert.equal(recommendedSize(cspx, pctx([]), kb).fit_qty, 7.87, "a London ETF pays no buy tax: $1.087 / $138");
});

test("recommendedSize: fits counts the FX fee and the buy tax, so it agrees with the size", () => {
  // positions worth 830 € leave 170 €: V ≤ free alone would say the ideal 5,51 fits
  const worth830 = { id: "p12", symbol: "ABC.DE", entry: 83, qty: 10, stop: 80, date: "2026-11-20" };
  const s = recommendedSize(SHEL, pctx([worth830], [{ s: "ABC.DE", c: "etf", cur: "EUR", l: 83 }]), kb);
  near(s.free, 170, "free");
  near(s.V, 169.78, "V");
  same(s.ideal_qty, 5.51, "ideal_qty");
  same(s.fit_qty, 5.46, "fit_qty with the 0,5% conversion and the 0,5% UK tax");
  same(s.qty, 5.46, "qty");
  assert.equal(s.limited_by, "cash");
  assert.equal(s.fits, false, "it does not fit, as the size says");
});

test("recommendedSize: fit_share (J2) shares the free cash behind fit_qty, never above all of it", () => {
  const { input, ctx } = caseOf("ex10");
  const at = (fit_share) => recommendedSize(input, ctx, merged(kb, { thresholds: { fit_share } }));
  const half = at(0.5);
  same(half.fit_qty, 0.75, "200 € of the 400 € free");
  same(half.qty, 0.75, "qty");
  assert.equal(half.limited_by, "cash");
  assert.equal(half.fits, false);
  near(half.free, 400, "free stays the whole free cash");
  same(at(2).fit_qty, 1.5, "a share above 1 counts as 1: never more than the free cash");
  const one = caseOf("ex1");
  const tenth = recommendedSize(one.input, one.ctx, merged(kb, { thresholds: { fit_share: 0.1 } }));
  same(tenth.fit_qty, 0.78, "100 € = $108,70 for $138 a share");
  assert.equal(tenth.fits, false, "V 170,12 € > 10% of 1.000 €");
  assert.equal(tenth.limited_by, "cash");
});

test("recommendedSize: crypto and BVB are theoretical sizes", () => {
  const eth = recommendedSize(caseOf("ex2").input, caseOf("ex2").ctx, kb);
  assert.equal(eth.verb, "theoretical");
  assert.equal(eth.reason, "crypto");
  same(eth.qty, 0.0667, "qty");
  same(eth.value, 90.14, "value");
  assert.equal(eth.step, 0.0001);
  const tlv = recommendedSize(caseOf("ex3").input, caseOf("ex3").ctx, kb);
  assert.equal(tlv.verb, "theoretical");
  assert.equal(tlv.reason, "bvb");
  assert.equal(tlv.qty, 33);
  assert.equal(tlv.step, 1);
});

test("recommendedSize: none for context, proxy, inverse and forex, or without a plan, a valid stop or FX", () => {
  const { input, ctx } = caseOf("ex1");
  assert.equal(recommendedSize(caseOf("ex4").input, caseOf("ex4").ctx, kb), null, "^GSPC");
  const ctxOnly = (symbol, cls) => recommendedSize({ ...input, symbol, cls, tradable: false }, ctx, kb);
  assert.equal(ctxOnly("^VIX", "index"), null);
  assert.equal(ctxOnly("^TNX", "index"), null);
  assert.equal(ctxOnly("EURUSD=X", "forex"), null);
  assert.equal(recommendedSize({ ...input, plan: null }, ctx, kb), null);
  assert.equal(recommendedSize({ ...input, plan: { ...input.plan, stop: 139 } }, ctx, kb), null, "stop above the entry");
  assert.equal(recommendedSize({ ...input, plan: { ...input.plan, stop: null } }, ctx, kb), null, "no stop");
  assert.equal(recommendedSize(input, { ...ctx, latest: { ...ctx.latest, fx: { EUR: 1 } } }, kb), null, "no USD rate");
  assert.equal(recommendedSize(input, { ...ctx, settings: { ...ctx.settings, account: null } }, kb), null, "no account");
});

test("recommendedSize: the calculator's account and risk win over the settings", () => {
  const { input, ctx } = caseOf("ex1");
  const s = recommendedSize(input, { ...ctx, calc: { account: 2000, risk: 0.5 } }, kb);
  same(s.ideal_qty, 1.34, "same risk money: 0,5% of 2.000 €");
  near(s.pct_acc, 8.51, "pct_acc of the calculator's account");
  near(s.free, 2000, "free");
});

test("recommendedSize: below one step the quantity is 0", () => {
  const { input, ctx } = caseOf("ex1");
  const tiny = recommendedSize(input, { ...ctx, settings: { ...ctx.settings, account: 5 } }, kb);
  assert.equal(tiny.ideal_qty, 0);
  assert.equal(tiny.qty, 0);
  const noCash = recommendedSize(input, pctx([{ ...p1, qty: 8 }]), kb); // 1.200 € of positions on a 1.000 € account
  near(noCash.free, 0, "free");
  assert.equal(noCash.fit_qty, 0);
  assert.equal(noCash.qty, 0);
  assert.equal(noCash.limited_by, "cash");
});

// ---- first trade ----------------------------------------------------------------------------

test("firstTradeUpdate: the earliest position date, only when it moves first_trade back", () => {
  const two = [{ date: "2026-11-20" }, { date: "2026-10-01" }];
  assert.equal(firstTradeUpdate({}, two), "2026-10-01");
  assert.equal(firstTradeUpdate({ first_trade: "2026-09-01" }, two), null);
  assert.equal(firstTradeUpdate({ first_trade: "2026-11-01" }, [{ date: "2026-10-01" }]), "2026-10-01");
  assert.equal(firstTradeUpdate({ first_trade: "2026-10-01" }, [{ date: "2026-10-01" }]), null, "unchanged");
  assert.equal(firstTradeUpdate({}, [{ date: "x" }]), null);
  assert.equal(firstTradeUpdate({}, []), null);
  assert.equal(firstTradeUpdate({ first_trade: "nu" }, two), "2026-10-01", "an invalid first_trade counts as absent");
  // "nu" sorts after every ISO date, so only an invalid date that sorts first shows the check
  assert.equal(firstTradeUpdate({ first_trade: "2026-02-30" }, [{ date: "2026-10-01" }]), "2026-10-01", "not a calendar day");
  assert.equal(firstTradeUpdate(null, [{ date: "2026-02-30" }, { date: "2026-12-01" }]), "2026-12-01", "only real calendar days");
});

// ---- the leverage decision (E4) --------------------------------------------------------------

const NUM_TOP = ["V", "pct_acc", "loss", "free", "ideal_qty", "qty", "value", "rec_loss", "fit_qty", "half_qty", "exposure", "total_risk",
  "theme_risk", "gap", "gap_loss", "gap_R", "gap_loss_fit", "stop_pct"];
const NUM_CFD = ["fin_exp", "fin_max", "markup", "conv", "cost_max", "cost_R", "gain_t1", "cost_share", "thr", "min_value", "margin_min"];
const GATES = ["owner_cfd", "experience", "owner_lev", "probation", "credible", "events", "vol", "liquid", "portfolio", "theme", "pace",
  "min_size", "cost", "exposure", "margin"];
const OWNER = ["owner_cfd", "experience", "owner_lev", "probation"];

/** leverageAdvice of a fixture case; `edit(case)` may change {input, ctx, kb} first. */
function levOf(id, edit) {
  const c = caseOf(id);
  if (edit) edit(c);
  return leverageAdvice(c.input, c.ctx, c.kb);
}
const cloneKb = (c) => {
  c.kb = structuredClone(c.kb);
  return c.kb;
};
// The cases that halve the size (a report, PERICOL, a look-alike) have 400 € free, enough for the half; with 810 € in VWCE.DE (p1) only 190 € are
// free, which buys less than the half, so the halved size does not fit and the gates are consulted.
const tied = (c) => {
  c.ctx.positions = c.ctx.positions.map((p) => (p.id === "p1" ? { ...p, qty: 5.4 } : p));
};
const sentences = (t) => t.split(/(?<=[.!?])\s+/).filter(Boolean);

for (const id of Object.keys(F.cases)) {
  test(`leverageAdvice: ${id} gives the §3.9 answer and numbers`, () => {
    // `lev`: the figures of the leverage answer where they differ from the size's: a halved size is priced on the half (ex6, ex6b)
    const e = { ...F.cases[id].expect, ...F.cases[id].expect.lev };
    const r = levOf(id);
    assert.equal(r.answer, e.answer, "answer");
    assert.equal(r.primary, e.primary, "primary");
    if (Object.hasOwn(e, "clause")) assert.equal(r.clause, e.clause, "clause");
    if (Object.hasOwn(e, "failing")) assert.deepEqual(r.failing, e.failing, "failing");
    for (const k of ["visible", "tone", "title_ro", "text_ro", "first_ro"]) if (Object.hasOwn(e, k)) assert.equal(r[k], e[k], k);
    if (e.why_rows) assert.deepEqual(r.why.rows.map((x) => x.id), e.why_rows, "why rows");
    if (Object.hasOwn(e, "fits")) assert.equal(r.numbers.fits, e.fits, "fits");
    for (const k of NUM_TOP) if (Object.hasOwn(e, k)) same(r.numbers[k], e[k], k);
    for (const k of NUM_CFD) if (Object.hasOwn(e, k)) same(r.numbers.cfd[k], e[k], k);
    for (const k of ["half", "limited_by"]) if (Object.hasOwn(e, k)) assert.equal(r.numbers[k], e[k], k);
    if (e.proxy) for (const [k, v] of Object.entries(e.proxy)) same(r.numbers.proxy[k], v, `proxy.${k}`);
    assert.equal(r.title_ro, kb.levier.titles[r.answer], "the title of the answer");
  });
}

test("leverageAdvice: ex1 says no need, with the money, the why row and the calculation", () => {
  const r = levOf("ex1");
  assert.equal(r.why.kind, "fits");
  assert.equal(r.why.rows[0].label_ro, "Încape în banii tăi: 170,12 € din 1.000,00 € liberi (17% din cont).");
  assert.equal(r.first_ro, r.text_ro, "the whole short text is the visible part");
  near(r.numbers.cfd.cost_R, 0.17, "cost_R");
  near(r.numbers.gap_R, 1.71, "gap_R");
  assert.equal(r.checklist, null);
  assert.equal(r.cfd_ro, null);
  assert.deepEqual(r.calc_ro, [
    "Mărimea corectă: 1,34 acțiuni ≈ 170,12 € (17% din cont)",
    "Distanța până la stop: 5,9% · pierderea la stop: ~9,96 €, aceeași cu sau fără levier",
    "Bani liberi acum: 1.000,00 € (contul minus pozițiile reale deschise)",
    "Un CFD te-ar costa ~1,72 € în 20 de zile de bursă: finanțare ~1,13 €, adaos ~0,51 €, conversie ~0,08 €",
    "Câștigul posibil, dacă prețul ajunge la ținta 1: ~16,93 €; costul ar lua 10% din el (0,17 R)",
    "Scenariu rău: deschidere cu 10% mai jos → pierdere ~17,01 € (de 1,7 ori riscul plănuit)",
    "Estimări din tabelele XTB în vigoare la 7 dec 2026; XTB le schimbă săptămânal.",
  ]);
  assert.ok(!r.calc_ro.some((l) => l.includes("Garanție")), "no margin line while CFDs are off");
  const c = caseOf("ex1");
  assert.equal(r.numbers.fits, recommendedSize(c.input, c.ctx, kb).fits);
});

test("leverageAdvice: the calculation with CFDs on adds the financing, markup and margin lines; an old table is flagged", () => {
  // ex6 halves the size for the report: the calculation is the one of the halved position, the correct size (1,38, not 2,77)
  const r = levOf("ex6", tied);
  assert.deepEqual(r.calc_ro, [
    "Mărimea corectă: 1,38 acțiuni ≈ 276,00 € (28% din cont)",
    "Distanța până la stop: 1,8% · pierderea la stop: ~4,97 €, aceeași cu sau fără levier",
    "Bani liberi acum: 190,00 € (contul minus pozițiile reale deschise)",
    "Finanțare: ~0,75 € pe 14 nopți, ~1,49 € pe 28 de nopți",
    "Adaos XTB în preț: ~0,83 € (0,30% dus-întors)",
    "Garanție presupusă: ~138,00 € (50% din valoare; XTB cere 20–100% pe acțiuni, verifică în xStation, ⓘ)",
    "Câștigul posibil, dacă prețul ajunge la ținta 1: ~8,45 €; costul ar lua 27% din el (0,47 R)",
    "Scenariu rău: deschidere cu 10% mai jos → pierdere ~27,60 € (de 5,6 ori riscul plănuit)",
    "Estimări din tabelele XTB în vigoare la 7 dec 2026; XTB le schimbă săptămânal.",
  ]);
  const at = (iso) => (c) => { c.ctx.now = Date.parse(iso); };
  assert.equal(levOf("ex6", at("2027-03-01T09:00:00Z")).calc_ro.at(-1),
    "Estimări din tabelele XTB în vigoare la 7 dec 2026; XTB le schimbă săptămânal. (cifre posibil vechi)");
  assert.ok(!levOf("ex6", at("2027-02-04T09:00:00Z")).calc_ro.at(-1).includes("vechi"), "59 days after 7 dec");
  assert.ok(levOf("ex6", at("2027-02-06T09:00:00Z")).calc_ro.at(-1).includes("vechi"), "61 days after 7 dec");
});

test("leverageAdvice: crypto and BVB keep their theoretical numbers and stay hidden", () => {
  const eth = levOf("ex2");
  assert.equal(eth.visible, false);
  assert.equal(eth.tone, "warn");
  assert.equal(eth.text_ro, "La XTB nu există crypto fără levier: orice poziție e un CFD 1:2, care costă ~0,1% din valoare în fiecare noapte. Pentru tine, la început, crypto deloc.");
  assert.equal(eth.first_ro, "La XTB nu există crypto fără levier: orice poziție e un CFD 1:2, care costă ~0,1% din valoare în fiecare noapte.");
  assert.deepEqual(eth.failing, []);
  assert.equal(eth.calc_ro, null);
  const tlv = levOf("ex3");
  assert.equal(tlv.text_ro, "XTB nu oferă acțiuni de la Bursa de Valori București, deci levierul nu se pune.");
  assert.equal(tlv.calc_ro, null);
});

test("leverageAdvice: ex4 and ex9 explain the CFD minimum; a minimum unknown or within the size changes the sentence", () => {
  const r = levOf("ex4");
  assert.equal(r.why.rest_ro, "Fără levier: ETF-ul CSPX.L, pe pagina lui vezi verdictul și planul.");
  assert.equal(r.calc_ro, null);
  assert.deepEqual(r.failing, []);
  assert.equal(r.numbers.proxy.key, "US500");
  // a commodity has no contract in the table: the minimum is unknown
  const gold = levOf("ex4", (c) => {
    c.input = { ...c.input, symbol: "GC=F", name: "Aur", cur: "USD", cls: "commodity" };
  });
  assert.equal(gold.primary, "vehicle");
  assert.equal(gold.first_ro, "Aur nu se cumpără direct: la XTB ar fi un CFD, cu finanțare plătită în fiecare noapte.");
  assert.equal(gold.why.rest_ro, "Fără levier: ETC-ul 4GLD.DE, pe pagina lui vezi verdictul și planul.");
  assert.equal(gold.numbers.proxy.min_acc, null);
  // a minimum within the right size: the app simply does not propose CFDs on indices
  const bigAccount = levOf("ex4", (c) => {
    c.ctx.settings = { ...c.ctx.settings, account: 50000 };
  });
  assert.equal(bigAccount.first_ro, "S&P 500 nu se cumpără direct, iar aplicația nu propune CFD-uri pe indici și mărfuri, ci ETF-ul care îl urmărește.");
  near(bigAccount.numbers.proxy.min_acc, 1678.24, "min_acc");
  // no valid stop: the minimum cannot be priced against the right size
  const noStop = levOf("ex4", (c) => {
    c.input.plan = { ...c.input.plan, stop: null };
  });
  assert.equal(noStop.primary, "vehicle");
  assert.equal(noStop.first_ro, "S&P 500 nu se cumpără direct: la XTB ar fi un CFD, cu finanțare plătită în fiecare noapte.");
  // an EUR lot on an EUR account needs no rate
  const noFx = levOf("ex9", (c) => {
    c.ctx.latest = { ...c.ctx.latest, fx: { EUR: 1 } };
  });
  assert.equal(noFx.primary, "vehicle");
  near(noFx.numbers.proxy.min_acc, 1200, "min_acc");
  // a USD lot without a USD rate cannot be priced
  const noUsd = levOf("ex4", (c) => {
    c.ctx.latest = { ...c.ctx.latest, fx: { EUR: 1 } };
  });
  assert.equal(noUsd.first_ro, "S&P 500 nu se cumpără direct: la XTB ar fi un CFD, cu finanțare plătită în fiecare noapte.");
});

test("leverageAdvice: ex6 (cash tied up) names the events, then the cost and the margin; the full checklist is marked from the owner's side", () => {
  const r = levOf("ex6", tied);
  assert.equal(r.checklist.length, 15);
  assert.deepEqual(r.checklist.map((x) => x.id), GATES);
  assert.deepEqual(r.checklist.filter((x) => !x.ok).map((x) => x.id), ["events", "cost", "margin"]);
  for (const row of r.checklist) {
    assert.ok(row.cond_ro && !row.cond_ro.includes("{"), `${row.id}: ${row.cond_ro}`);
    assert.equal(typeof row.ok, "boolean");
  }
  assert.equal(r.checklist.find((x) => x.id === "cost").cond_ro, "Costul CFD-ului sub ~0,20 € în 20 de zile de bursă");
  assert.equal(r.checklist.find((x) => x.id === "exposure").cond_ro, "Expunerea totală sub limita ta (de 1,5 ori contul)");
  assert.equal(r.checklist.find((x) => x.id === "probation").cond_ro,
    "«Scor» (pe hârtie): cel puțin 30 de tranzacții pe acțiuni europa, cu rezultat mediu pozitiv");
  assert.deepEqual(r.why.rows.map((x) => x.label_ro), [
    "Rezultate financiare în 3 zile",
    "Un CFD ar costa ~2,32 € (27% din câștigul posibil)",
    "Banii liberi nu acoperă de 3 ori garanția",
  ]);
  assert.equal(r.why.rest_ro, "Fără levier: intră după raport sau acum cu cel mult jumătate (~0,95 acțiuni).");
  assert.equal(r.first_ro, "Compania își anunță rezultatele în 3 zile, cât ai ține poziția, iar prețul poate sări peste stop.");
  assert.deepEqual(r.why.extra_ro, [kb.levier.alt.fewer], "the cash does not even buy the half: fewer open positions would");
  assert.equal(r.cfd_ro, null);
});

test("leverageAdvice: ex6's text never names a quantity above the half", () => {
  const r = levOf("ex6", tied);
  const quantities = [r.text_ro, r.why.rest_ro, ...r.why.extra_ro]
    .flatMap((t) => [...t.matchAll(/~(\d+(?:,\d+)?) acțiuni/g)].map((m) => Number(m[1].replace(",", "."))));
  assert.ok(quantities.length >= 1);
  assert.ok(quantities.every((q) => q <= 1.38), quantities.join(", "));
});

test("leverageAdvice: ex10 is cost-first; its two-sentence reason leaves the alternative to \"De ce?\"", () => {
  const r = levOf("ex10");
  assert.equal(r.text_ro, "Un CFD ar costa ~3,73 € în 20 de zile de bursă, adică 22% din câștigul posibil, dacă prețul ajunge la ținta 1. Costul îl plătești în orice caz; câștigul nu e garantat.");
  assert.equal(r.first_ro, r.text_ro);
  assert.equal(r.why.rest_ro, "Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin.");
  assert.deepEqual(r.why.extra_ro, [kb.levier.alt.fewer], "the cash is tied up in an open position and limits the size");
  near(r.numbers.cfd.cost_share, 21.96, "cost_share");
  near(r.numbers.cfd.thr, 0.04, "thr", 1e-9);
  assert.equal(r.tone, "warn");
});

test("leverageAdvice: ex10b puts the owner first and the first other failing reason as the clause", () => {
  const r = levOf("ex10b");
  assert.equal(r.checklist, null, "no checklist while CFDs are off");
  assert.deepEqual(r.why.rows.map((x) => x.label_ro), [
    "CFD-urile sunt oprite (recomandat la început)",
    "Un CFD ar costa ~3,73 € (22% din câștigul posibil)",
  ]);
  assert.equal(r.first_ro, "Ești la început: CFD-urile sunt oprite, cum e recomandat, iar aici un CFD ar costa ~3,73 €.");
  assert.equal(r.why.rest_ro, "Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin.");
  assert.deepEqual(r.why.extra_ro, [kb.levier.alt.fewer]);
  // with CFDs off the exposure and the margin restate that CFDs are off: failing, but never a clause or a row
  assert.deepEqual(r.failing, ["owner_cfd", "experience", "owner_lev", "probation", "cost", "exposure", "margin"]);
  assert.equal(r.calc_ro.some((l) => l.includes("Garanție")), false);
  assert.equal(r.calc_ro.some((l) => l.startsWith("Un CFD te-ar costa ~3,73 €")), true);
});

test("leverageAdvice: ex11 is POATE only with the test knowledge base, and shows the CFD material", () => {
  const r = levOf("ex11");
  assert.equal(r.answer, "POATE");
  assert.deepEqual(r.checklist.map((x) => x.ok), Array(15).fill(true));
  assert.ok(r.text_ro.startsWith("Varianta recomandată rămâne fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €."));
  assert.equal(r.text_ro, "Varianta recomandată rămâne fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €. Regulile aplicației nu exclud aici un CFD, dar el costă ~0,47 € în 20 de zile de bursă și are riscuri în plus.");
  assert.equal(r.first_ro, r.text_ro);
  assert.equal(r.cfd_ro.lines[0], kb.loss_share.text_ro);
  assert.deepEqual(r.cfd_ro.lines.slice(1), [
    "La stop, pierderea rămâne ~9,99 €, ca fără levier.",
    "Dacă prețul se deschide cu 10% mai jos, pierzi ~44,42 € cu CFD-ul (de 4,4 ori riscul plănuit) și ~39,90 € fără levier.",
    "Garanția presupusă: ~88,84 € (50% din valoare; valoarea exactă o vezi în xStation, ⓘ).",
  ]);
  assert.equal(r.cfd_ro.steps.length, 5);
  assert.equal(r.cfd_ro.steps[0], "Încearcă întâi pașii în contul demo XTB.");
  assert.equal(r.cfd_ro.steps[1],
    "În xStation alege CFD-ul pe SIE.DE (nu acțiunea reală) și setează volumul la 1,67 acțiuni; verifică în fereastra ordinului că valoarea poziției e ~444,22 €. Dacă nu se potrivește, nu deschide.");
  assert.equal(r.cfd_ro.steps[2], "Atașează stop-loss la 260,02 € și take-profit la 276,17 € chiar pe ordin.");
  assert.equal(r.cfd_ro.steps[3], kb.levier.cfd_steps[3]);
  assert.equal(r.cfd_ro.steps[4], kb.levier.cfd_steps[4]);
  assert.equal(r.tone, "strong");
  assert.equal(r.visible, true);
  near(r.numbers.cfd.cost_R, 0.047, "cost_R", 0.001);
  assert.equal(r.numbers.fits, false);
  // the CFD lines never promise a gain
  for (const l of [...r.cfd_ro.lines, ...r.cfd_ro.steps, r.text_ro]) assert.ok(!/câștig sigur|profit garantat|fără risc|sigur crește|avantaj|vei câștiga|câștigi ~/i.test(l), l);
});

test("leverageAdvice: ex12 stays NU (risk) at 1,5%, 2% and 5%, even where the position fits", () => {
  for (const id of ["ex12_15", "ex12_2", "ex12_5"]) {
    const r = levOf(id);
    assert.equal(r.answer, "NU", id);
    assert.equal(r.primary, "risk", id);
    assert.deepEqual(r.failing, [], "risk ends the discussion before any gate");
    assert.equal(r.tone, "info");
  }
  const r = levOf("ex12_15");
  assert.equal(r.first_ro, "Cu 1,5% risc pe tranzacție, levierul nu se discută: planul tău e de cel mult 1%.");
  assert.equal(r.why.rest_ro, "Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin.");
  assert.equal(levOf("ex12_5").first_ro, "Cu 5% risc pe tranzacție, levierul nu se discută: planul tău e de cel mult 1%.");
  // the same 1,5% on ex1, where the position fits
  const fits = levOf("ex1", (c) => {
    c.ctx.calc = { account: 1000, risk: 1.5 };
  });
  assert.equal(fits.answer, "NU");
  assert.equal(fits.primary, "risk");
  assert.equal(fits.text_ro,
    "Cu 1,5% risc pe tranzacție, levierul nu se discută: planul tău e de cel mult 1%. Oricum, poziția (~26% din cont) încape în banii tăi liberi.");
  assert.equal(levOf("ex1", (c) => { c.ctx.calc = { account: 1000, risk: 1 }; }).answer, "NU_E_NEVOIE", "1% is allowed");
});

// ---- every gate on its own ------------------------------------------------------------------

const p1Edit = (patch) => (c) => {
  c.ctx.positions = c.ctx.positions.map((p) => (p.id === "p1" ? { ...p, ...patch } : p));
};
const setLatest = (patch) => (c) => {
  c.ctx.latest = { ...c.ctx.latest, ...patch };
};
const setLive = (patch) => (c) => {
  c.ctx.live = { ...c.ctx.live, ...patch };
};
const scoreOf = (patch) => (c) => {
  c.ctx.scorecard = { ...c.ctx.scorecard, by_class: { stock_eu: { ...c.ctx.scorecard.by_class.stock_eu, ...patch } } };
};
const settingsEdit = (patch) => (c) => {
  c.ctx.settings = { ...c.ctx.settings, ...patch };
};
const identicalBars = (c) => {
  c.ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", class: "etf", currency: "EUR", bars: c.input.bars }]]);
};
const threeEntries = (c) => {
  const base = c.ctx.positions[0];
  c.ctx.positions = [
    { ...base, id: "a", qty: 2, date: "2026-12-03" }, { ...base, id: "b", qty: 1, date: "2026-12-05" }, { ...base, id: "c", qty: 1, date: "2026-12-07" },
  ];
};
const addP2 = (c) => {
  c.ctx.positions.push({ id: "p2", symbol: "VWCE.DE", entry: 150, qty: 3.3333, stop: 150, date: "2026-11-20" });
};

// [label, edit of ex11, the expected primary]
const GATE_CASES = [
  ["cfd_ok false", settingsEdit({ cfd_ok: false }), "owner_cfd"],
  ["first_trade 2026-10-01", settingsEdit({ first_trade: "2026-10-01" }), "experience"],
  ["cfd_ok_at 2026-12-05", settingsEdit({ cfd_ok_at: "2026-12-05" }), "experience"],
  ["first_trade absent", (c) => { delete c.ctx.settings.first_trade; }, "experience"],
  ["cfd_ok_at absent", (c) => { delete c.ctx.settings.cfd_ok_at; }, "experience"],
  ["max_lev 1", settingsEdit({ max_lev: 1 }), "owner_lev"],
  ["no scorecard", (c) => { c.ctx.scorecard = null; }, "probation"],
  ["a scorecard without the class", (c) => { c.ctx.scorecard = { by_class: { stock_us: { n: 50, avg_r: 0.4 } } }; }, "probation"],
  ["n 29", scoreOf({ n: 29 }), "probation"],
  ["avg_r 0", scoreOf({ avg_r: 0 }), "probation"],
  ["avg_r unknown", scoreOf({ avg_r: null }), "probation"],
  ["confidence medie", (c) => { c.input.confidence = "medie"; }, "credible"],
  ["confidence unknown", (c) => { c.input.confidence = ""; }, "credible"],
  // a report within 14 days, the flag, PERICOL and a look-alike halve the size: the halved size must not fit the cash for the gates to be asked
  ["earnings 2026-12-20", (c) => { tied(c); c.input.earnings = { date: "2026-12-20", checked: true }; }, "events"],
  ["earnings today", (c) => { tied(c); c.input.earnings = { date: "2026-12-08", checked: true }; }, "events"],
  ["earnings in 28 days", (c) => { c.input.earnings = { date: "2027-01-05", checked: true }; }, "events"],
  ["earnings unknown, not checked", (c) => { c.input.earnings = { date: null, checked: false }; }, "events"],
  ["the earnings flag alone", (c) => { tied(c); c.input.earnings = { date: null, checked: true }; c.input.flags = ["earnings"]; }, "events"],
  ["flags macro", (c) => { c.input.flags = ["macro"]; }, "events"],
  ["calendar_ok_at 2026-12-06", setLive({ meta: { calendar_ok_at: "2026-12-06T00:00:00Z" } }), "events"],
  ["no calendar_ok_at", setLive({ meta: {} }), "events"],
  ["no live data", (c) => { c.ctx.live = null; }, "events"],
  ["a calendar_ok_at in the future", setLive({ meta: { calendar_ok_at: "2099-01-01T00:00:00Z" } }), "events"],
  ["an impact-3 EUR event tomorrow", setLive({ calendar: [{ id: "x", t: "2026-12-09T13:00:00Z", cur: "EUR", impact: 3 }] }), "events"],
  ["atr_pct 2.1", (c) => { c.input.atr_pct = 2.1; }, "vol"],
  ["flags volatil", (c) => { c.input.flags = ["volatil"]; }, "vol"],
  ["mood PERICOL", (c) => { tied(c); setLatest({ mood: { level: "PERICOL" } })(c); }, "vol"],
  ["no mood", setLatest({ mood: null }), "vol"],
  ["atr_pct null", (c) => { c.input.atr_pct = null; }, "vol"],
  ["liquid null", (c) => { c.input.liquid = null; }, "liquid"],
  ["liquid false", (c) => { c.input.liquid = false; }, "liquid"],
  ["flags illiquid", (c) => { c.input.flags = ["illiquid"]; }, "liquid"],
  ["p1 stop null", p1Edit({ stop: null }), "portfolio"],
  ["p1 stop 141.25 (open risk 35 €)", p1Edit({ stop: 141.25 }), "portfolio"],
  ["a position that cannot be valued", (c) => { c.ctx.positions.push({ id: "px", symbol: "ZZZ", entry: 10, qty: 1, stop: 9, date: "2026-11-01" }); }, "portfolio"],
  ["held bars identical to the candidate's, p1 stop 146.25 (open risk 15 €)", (c) => { tied(c); p1Edit({ stop: 146.25 })(c); identicalBars(c); }, "theme"],
  ["heldInsts missing VWCE.DE", (c) => { c.ctx.heldInsts = new Map(); }, "theme"],
  ["the candidate's bars missing", (c) => { c.input.bars = null; }, "theme"],
  ["p1 split into three positions in 7 days", (c) => {
    const base = c.ctx.positions[0];
    c.ctx.positions = [
      { ...base, id: "a", qty: 1.33, date: "2026-12-03" }, { ...base, id: "b", qty: 1.33, date: "2026-12-05" },
      { ...base, id: "c", qty: 1.34, date: "2026-12-07" },
    ];
  }, "pace"],
  ["stock_cfd.min_value.EUR 1000", (c) => { cloneKb(c).stock_cfd.min_value.EUR = 1000; }, "min_size"],
  ["stock_cfd.min_value without EUR", (c) => { delete cloneKb(c).stock_cfd.min_value.EUR; }, "min_size"],
  ["no stock:EUR rate", (c) => { delete cloneKb(c).financing.rates["stock:EUR"]; }, "cost"],
  ["a stock:EUR rate set to null", (c) => { cloneKb(c).financing.rates["stock:EUR"] = null; }, "cost"],
  ["no CFD financing row for the class", (c) => { delete cloneKb(c).classes.stock_eu.cfd_fin_by_ccy; }, "cost"],
  ["a plan without a first target", (c) => { c.input.plan = { ...c.input.plan, t1: null }; }, "cost"],
  ["a quote currency with no CFD row at all (CHF)", (c) => { c.input.cur = "CHF"; c.input.exchange = "SIX"; }, "min_size"],
  ["positions worth ~1.100 € (exposure 1,54)", addP2, "exposure"],
  ["a held CFD counts in the exposure (1,64 times the account)", (c) => {
    c.ctx.positions.push({ id: "c1", symbol: "VWCE.DE", entry: 150, qty: 4, stop: 147.5, date: "2026-11-20", vehicle: "cfd" });
  }, "exposure"],
  ["margin_assumed_pct 50", (c) => { cloneKb(c).stock_cfd.margin_assumed_pct = 50; }, "margin"],
];

test("leverageAdvice: ex11 is the all-clear base of the gate table", () => {
  const r = levOf("ex11");
  assert.equal(r.answer, "POATE");
  assert.deepEqual(r.failing, []);
});

for (const [label, edit, primary] of GATE_CASES) {
  test(`leverageAdvice gate: ${label} -> NU (${primary})`, () => {
    const r = levOf("ex11", edit);
    assert.equal(r.answer, "NU", "never POATE");
    assert.equal(r.primary, primary);
    assert.equal(r.failing[0], primary, "the first failing gate in table order");
    assert.equal(r.visible, true);
    assert.equal(r.tone, OWNER.includes(primary) ? "info" : "warn");
    assert.ok(r.text_ro && !r.text_ro.includes("{"), r.text_ro);
    assert.ok(sentences(r.text_ro).length <= 2, r.text_ro);
    if (!OWNER.includes(primary)) assert.equal(r.clause, null);
    if (primary === "owner_cfd") assert.equal(r.checklist, null, "no checklist while the CFDs are off");
    else {
      assert.equal(r.checklist.length, 15, "CFDs are on in the base");
      assert.equal(r.checklist.find((x) => x.id === primary).ok, false);
    }
    assert.ok(r.why.rows.some((x) => x.id === primary), "its row");
  });
}

test("leverageAdvice gates: one change breaks one gate (no collateral failures in the clean cases)", () => {
  for (const [label, primary] of [["confidence medie", "credible"], ["liquid false", "liquid"], ["atr_pct 2.1", "vol"], ["avg_r 0", "probation"],
    ["p1 stop 141.25 (open risk 35 €)", "portfolio"], ["stock_cfd.min_value.EUR 1000", "min_size"],
    ["margin_assumed_pct 50", "margin"], ["no stock:EUR rate", "cost"]]) {
    const edit = GATE_CASES.find((g) => g[0] === label)[1];
    assert.deepEqual(levOf("ex11", edit).failing, [primary], label);
  }
  assert.deepEqual(levOf("ex11", GATE_CASES.find((g) => g[0] === "a quote currency with no CFD row at all (CHF)")[1]).failing, ["min_size", "cost"]);
  // a lower leverage cap also lowers the exposure limit to 1, which a position of 1,04 times the account is above
  assert.deepEqual(levOf("ex11", settingsEdit({ max_lev: 1 })).failing, ["owner_lev", "exposure"]);
});

test("leverageAdvice gates: the experience gate counts 90 and 7 days, and says which one is missing", () => {
  const first = (patch) => levOf("ex11", settingsEdit(patch)).first_ro;
  assert.equal(first({ first_trade: "2026-10-01" }), "Ești la început: levierul se discută abia după 30 dec, la 3 luni de la prima poziție.");
  assert.equal(first({ cfd_ok_at: "2026-12-05" }), "Ai pornit CFD-urile pe 5 dec: aplicația le ia în calcul abia după 7 zile.");
  const none = levOf("ex11", (c) => { delete c.ctx.settings.first_trade; });
  assert.equal(none.first_ro, "Ești la început: levierul se discută abia la 3 luni după prima poziție salvată în aplicație.");
  assert.equal(none.why.rows[0].label_ro, "Încă nu au trecut 3 luni de la prima poziție salvată");
  assert.equal(levOf("ex11", settingsEdit({ cfd_ok_at: "2026-12-05" })).why.rows[0].label_ro, "Au trecut mai puțin de 7 zile de la pornirea CFD-urilor");
  // exactly 90 days and exactly 7 days pass
  assert.equal(levOf("ex11", settingsEdit({ first_trade: "2026-09-09", cfd_ok_at: "2026-12-01" })).answer, "POATE");
  assert.equal(levOf("ex11", settingsEdit({ first_trade: "2026-09-10" })).primary, "experience");
  assert.equal(levOf("ex11", settingsEdit({ cfd_ok_at: "2026-12-02" })).primary, "experience");
  // an owner primary with CFDs on keeps its own clause
  const lev1 = levOf("ex11", (c) => { settingsEdit({ max_lev: 1 })(c); c.input.confidence = "medie"; });
  assert.equal(lev1.primary, "owner_lev");
  assert.equal(lev1.clause, "credible");
  assert.equal(lev1.first_ro, "Ai ales fără levier în Setări, iar aici încrederea e doar medie.");
});

test("leverageAdvice gates: the reason sentences of the probation, trade and portfolio gates", () => {
  const first = (edit) => levOf("ex11", edit).first_ro;
  const firstTied = (edit) => levOf("ex11", (c) => { tied(c); edit(c); }).first_ro; // the cases that halve the size
  assert.equal(first((c) => { c.ctx.scorecard = null; }), "«Scor» nu are încă date, deci nu există dovezi că recomandările câștigă.");
  assert.equal(first(scoreOf({ n: 29 })), "În «Scor» sunt doar 29 tranzacții închise pe acțiuni europa; levierul se discută de la 30.");
  assert.equal(first(scoreOf({ avg_r: -0.05 })), "Pe 40 tranzacții cu acțiuni europa, rezultatul mediu din «Scor» e −0,05 R, nu pozitiv.");
  assert.equal(levOf("ex11", scoreOf({ n: 29, avg_r: 0.2 })).why.rows[0].label_ro,
    "«Scor» (pe hârtie), acțiuni europa: 29 tranzacții, 0,20 R în medie: prea puține ca dovadă");
  assert.equal(levOf("ex11", scoreOf({ avg_r: -0.05 })).why.rows[0].label_ro, "«Scor» (pe hârtie), acțiuni europa: rezultat mediu −0,05 R");
  assert.equal(first((c) => { c.input.confidence = "medie"; }), "Levierul se ia în calcul doar la încredere ridicată; aici încrederea e medie.");
  assert.equal(first((c) => { c.input.earnings = { date: null, checked: false }; }),
    "Nu știu când își anunță compania rezultatele, iar în ziua raportului prețul poate sări peste stop.");
  assert.equal(firstTied((c) => { c.input.earnings = { date: "2026-12-09", checked: true }; }),
    "Compania își anunță rezultatele mâine, cât ai ține poziția, iar prețul poate sări peste stop.");
  assert.equal(firstTied((c) => { c.input.earnings = { date: "2026-12-08", checked: true }; }),
    "Compania își anunță rezultatele azi, cât ai ține poziția, iar prețul poate sări peste stop.");
  assert.equal(first((c) => { c.input.earnings = { date: "2026-12-28", checked: true }; }),
    "Compania își anunță rezultatele în 20 de zile, cât ai ține poziția, iar prețul poate sări peste stop.");
  assert.equal(firstTied((c) => { c.input.flags = ["earnings"]; c.input.earnings = { date: null, checked: true }; }),
    "Compania își anunță rezultatele în curând, cât ai ține poziția, iar prețul poate sări peste stop.");
  assert.equal(first((c) => { c.input.flags = ["macro"]; }), "Azi sau mâine are loc un anunț economic important, iar prețul poate sări.");
  assert.equal(first(setLive({ meta: {} })), "Nu am calendarul economic de azi și mâine, deci nu știu dacă urmează un anunț important.");
  assert.equal(first((c) => { c.input.atr_pct = 2.1; }), "Se mișcă în medie 2,1% pe zi; levierul se discută doar sub 2%.");
  assert.equal(first((c) => { c.input.atr_pct = null; }), "Nu am volatilitatea zilnică; deschide instrumentul pentru calculul complet.");
  assert.equal(firstTied(setLatest({ mood: { level: "PERICOL" } })), "Piața e în PERICOL azi.");
  assert.equal(first(setLatest({ mood: null })), "Nu știu starea pieței de azi.");
  assert.equal(first((c) => { c.input.liquid = false; }), "Se tranzacționează puțin, deci ieșirea la prețul dorit poate fi grea.");
  assert.equal(first((c) => { c.input.liquid = null; }), "Nu știu cât de lichid e.");
  assert.equal(first(p1Edit({ stop: null })), "Ai poziții fără stop salvat, deci riscul total nu se poate calcula.");
  assert.equal(first(p1Edit({ stop: 135 })), "Cu această poziție, riscul deschis ar ajunge la ~7% din cont, peste 4%.");
  assert.equal(first((c) => { c.ctx.positions.push({ id: "px", symbol: "ZZZ", entry: 10, qty: 1, stop: 9, date: "2026-11-01" }); }),
    "Nu am putut calcula valoarea tuturor pozițiilor tale.");
  assert.equal(first((c) => { c.ctx.heldInsts = new Map(); }), "Nu am putut verifica dacă seamănă cu pozițiile tale.");
  assert.equal(firstTied((c) => { p1Edit({ stop: 146.25 })(c); identicalBars(c); }),
    "Seamănă cu VWCE.DE, deja în portofoliul tău: împreună ar risca ~3% din cont, peste 2%.");
  assert.equal(first(threeEntries), "Ai deschis deja 3 poziții noi în ultimele 7 zile; când tranzacționezi des, levierul face mai mult rău.");
});

test("leverageAdvice gates: the reason sentences of the CFD gates", () => {
  const first = (edit) => levOf("ex11", edit).first_ro;
  assert.equal(first((c) => { cloneKb(c).stock_cfd.min_value.EUR = 1000; }), "Cel mai mic CFD pe Siemens la XTB valorează ~1.000,00 €, peste mărimea corectă (~444,22 €).");
  assert.equal(first((c) => { delete cloneKb(c).stock_cfd.min_value.EUR; }), "Nu știu mărimea minimă a CFD-ului; verifică în xStation.");
  assert.equal(first((c) => { delete cloneKb(c).financing.rates["stock:EUR"]; }), "Nu știu costul de finanțare pentru acest CFD; verifică în xStation.");
  assert.equal(first(addP2), "Toate pozițiile ar ajunge la de 1,54 ori contul, peste limita ta de 1,5 ori.");
  assert.equal(first((c) => { cloneKb(c).stock_cfd.margin_assumed_pct = 50; }), "Banii liberi (400,00 €) nu acoperă de 3 ori garanția presupusă (~222,11 €).");
});

test("leverageAdvice gates: the minimum CFD value is in the quote currency (USD 50), not in the account currency", () => {
  const usd = (min) => levOf("ex11", (c) => {
    c.input = { ...c.input, symbol: "ABC", cls: "stock_us", cur: "USD", exchange: "US", plan: { entry: 100, entry_alt: null, stop: 80, t1: 130, t2: 160, rr1: 1.5 } };
    c.ctx.positions = [{ ...c.ctx.positions[0], qty: 6.4 }]; // 960 €, so 40 € free
    c.ctx.scorecard = { trades: 40, avg_r: 0.3, by_class: { stock_us: { n: 40, avg_r: 0.3 } } };
    cloneKb(c).stock_cfd.min_value.USD = min;
  });
  const r = usd(50);
  assert.equal(r.numbers.fits, false);
  near(r.numbers.V, 49.68, "V (54 USD)");
  assert.ok(!r.failing.includes("min_size"), "54 USD is not below 50 USD, though 49,68 € is below 50");
  assert.ok(usd(60).failing.includes("min_size"), "54 USD is below 60 USD");
});

test("leverageAdvice gates: the alternative follows the reason, with the PERICOL and correlation halves", () => {
  const r = levOf("ex11", (c) => { c.input.confidence = "medie"; });
  assert.equal(r.text_ro, "Levierul se ia în calcul doar la încredere ridicată; aici încrederea e medie. Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin.");
  // the half variants are for a halved size that the free cash cannot buy either (190 €: ~0,71 buys less than the half, ~0,83)
  const pericol = levOf("ex11", (c) => { tied(c); setLatest({ mood: { level: "PERICOL" } })(c); });
  assert.equal(pericol.first_ro, "Piața e în PERICOL azi.");
  assert.equal(pericol.why.rest_ro, "Fără levier: azi cel mult jumătate (~0,71 acțiuni), cu ordin limită.");
  const similar = levOf("ex11", (c) => { tied(c); p1Edit({ stop: 146.25 })(c); identicalBars(c); });
  assert.equal(similar.why.rest_ro, "Fără levier: cel mult jumătate (~0,71 acțiuni), pentru că seamănă cu VWCE.DE, deja în portofoliu.");
});

test("leverageAdvice: nothing left in cash -> the alternative says to skip the idea", () => {
  const r = levOf("ex10b", (c) => { c.ctx.positions[0] = { ...c.ctx.positions[0], qty: 8 }; }); // 1.200 € of positions
  assert.equal(r.numbers.fit_qty, 0);
  assert.equal(r.why.rest_ro, "Banii liberi nu ajung nici pentru cantitatea minimă (0,01 acțiuni): sari peste această idee.");
  assert.equal(r.answer, "NU");
});

// ---- precedence -----------------------------------------------------------------------------

test("leverageAdvice precedence: the verdict, then the vehicle kind, the stop, the rate, the risk, the fit", () => {
  // verdict and plan first
  const wait = levOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; });
  assert.equal(wait.answer, "NU_E_CAZUL");
  assert.equal(wait.primary, "plan");
  assert.equal(wait.text_ro, "Nu e momentul să intri, deci nici levierul nu se pune.");
  assert.equal(wait.visible, false);
  assert.equal(levOf("ex1", (c) => { c.input.verdict = "FĂRĂ ANALIZĂ"; c.input.plan = null; }).text_ro, "Fără analiză nu există plan, deci nici levier.");
  assert.equal(levOf("ex1", (c) => { c.input.plan = null; }).primary, "plan", "CUMPĂRĂ without a plan");
  assert.equal(levOf("ex2", (c) => { c.input.verdict = "VINDE"; }).primary, "plan", "the verdict comes before the kind");
  assert.equal(levOf("ex3", (c) => { c.input.verdict = "AȘTEAPTĂ"; }).primary, "plan");
  assert.equal(levOf("ex4", (c) => { c.input.verdict = "AȘTEAPTĂ"; }).answer, "NU_E_CAZUL", "a proxy at AȘTEAPTĂ is hidden");
  // kind: context, inverse, forex
  for (const [symbol, cls] of [["^VIX", "index"], ["^TNX", "index"], ["EURUSD=X", "forex"]]) {
    const r = levOf("ex1", (c) => { c.input = { ...c.input, symbol, cls, tradable: false }; });
    assert.equal(r.answer, "NU_E_CAZUL", symbol);
    assert.equal(r.primary, "kind", symbol);
    assert.equal(r.text_ro, "Nu se cumpără fără CFD; îl folosești doar ca să înțelegi piața.", symbol);
    assert.equal(r.visible, false, symbol);
  }
  // kind before stop
  const crypto = levOf("ex2", (c) => { c.input.plan = { ...c.input.plan, stop: 1500 }; });
  assert.equal(crypto.primary, "crypto");
  assert.equal(levOf("ex3", (c) => { c.input.plan = { ...c.input.plan, stop: 40 }; }).primary, "kind");
  // stop before the rate
  const stopFirst = levOf("ex1", (c) => {
    c.input.plan = { ...c.input.plan, stop: 140 };
    c.ctx.latest = { ...c.ctx.latest, fx: { EUR: 1 } };
  });
  assert.equal(stopFirst.answer, "NU");
  assert.equal(stopFirst.primary, "stop");
  assert.equal(stopFirst.text_ro, "Planul nu are un stop valid, iar fără stop nu se discută levier.");
  assert.equal(stopFirst.why.rest_ro, null, "one sentence");
  assert.equal(stopFirst.tone, "warn");
  assert.equal(stopFirst.visible, true);
  assert.equal(levOf("ex1", (c) => { c.input.plan = { ...c.input.plan, stop: null }; }).primary, "stop");
  assert.equal(levOf("ex1", (c) => { c.input.plan = { ...c.input.plan, stop: 138 }; }).primary, "stop", "a stop at the entry");
  // the rate
  const fx = levOf("ex1", (c) => { c.ctx.latest = { ...c.ctx.latest, fx: { EUR: 1 } }; });
  assert.equal(fx.answer, "NU_E_CAZUL");
  assert.equal(fx.primary, "fx");
  assert.equal(fx.visible, true);
  assert.equal(fx.tone, "info");
  assert.equal(fx.text_ro, "Nu am cursul de schimb, așa că nu pot calcula mărimea.");
  // the risk before the fit, the fit before the events
  assert.equal(levOf("ex1", (c) => { c.ctx.calc = { account: 1000, risk: 1.5 }; }).primary, "risk");
  const sixB = levOf("ex6b");
  assert.equal(sixB.answer, "NU_E_NEVOIE", "the report is in 5 days, but it fits");
  assert.equal(sixB.numbers.qty, 0.24);
  assert.equal(sixB.numbers.half, "rezultate");
  near(sixB.numbers.V, 90.52, "V: the halved position is the correct one (the ideal 0,49 would be 184,82)");
});

test("leverageAdvice: an ideal quantity of 0 is never \"no need\", and never POATE", () => {
  const tiny = levOf("ex11", (c) => { c.ctx.settings = { ...c.ctx.settings, account: 5 }; });
  assert.equal(tiny.numbers.ideal_qty, 0);
  assert.notEqual(tiny.answer, "NU_E_NEVOIE");
  assert.notEqual(tiny.answer, "POATE");
  assert.equal(tiny.failing.includes("min_size"), true, "no CFD of 0 €");
  assert.ok(!/[{}]|NaN/.test(tiny.text_ro), tiny.text_ro);
  assert.equal(tiny.why.rest_ro, "Cu riscul tău, cantitatea ar fi sub 0,01 acțiuni: prea mică pentru acest instrument.", "the risk, not the free cash, is what buys too little");
});

// ---- the data the answer reads ---------------------------------------------------------------

test("leverageAdvice: before T13 (no earnings date) an opted-in idea that does not fit fails on events", () => {
  const r = levOf("ex1", (c) => {
    c.input.earnings = { date: null, checked: false };
    c.ctx.settings = F.settingsOpt;
    c.ctx.positions = [{ id: "p9", symbol: "VWCE.DE", entry: 150, qty: 6, stop: 147.5, date: "2026-11-20" }]; // 900 €
  });
  assert.equal(r.numbers.fits, false);
  assert.ok(r.failing.includes("events"), r.failing.join());
  assert.equal(r.answer, "NU");
});

test("leverageAdvice: an earnings date from live.earnings counts, a checked-and-empty lookup passes, and an ETF has none", () => {
  const known = levOf("ex11", (c) => {
    tied(c);
    c.input.earnings = { date: null, checked: false };
    setLive({ earnings: [{ symbol: "SIE.DE", date: "2026-12-15", time: "bmo" }] })(c);
  });
  assert.equal(known.primary, "events");
  assert.equal(known.first_ro, "Compania își anunță rezultatele în 7 zile, cât ai ține poziția, iar prețul poate sări peste stop.");
  const far = levOf("ex11", (c) => {
    c.input.earnings = { date: null, checked: false };
    setLive({ earnings: [{ symbol: "SIE.DE", date: "2027-02-06", time: "bmo" }] })(c);
  });
  assert.equal(far.answer, "POATE");
  assert.equal(levOf("ex11", (c) => { c.input.earnings = { date: null, checked: true }; }).answer, "POATE", "checked, nothing in 28 days");
  assert.equal(levOf("ex11", (c) => { c.input.earnings = { date: "2027-01-06", checked: true }; }).answer, "POATE", "29 days");
  assert.equal(levOf("ex11", (c) => { c.input.earnings = { date: "2026-12-01", checked: true }; }).answer, "POATE", "the report is behind us");
  const etf = levOf("ex11", (c) => {
    c.input = { ...c.input, symbol: "ABC.DE", cls: "etf", cur: "EUR", exchange: "XETRA", earnings: { date: null, checked: false } };
    c.ctx.scorecard = { trades: 40, avg_r: 0.3, by_class: { etf: { n: 40, avg_r: 0.3 } } };
  });
  assert.equal(etf.answer, "POATE", "no earnings date to know for a fund");
});

test("leverageAdvice: the calendar is fresh for 36 hours and counts the impact-3 events of the quote currency, today and tomorrow", () => {
  const cal = (events, ok = "2026-12-07T21:00:00Z") => setLive({ meta: { calendar_ok_at: ok }, calendar: events });
  const ev = (t, cur = "EUR", impact = 3) => ({ id: t, t, cur, impact });
  assert.equal(levOf("ex11", cal([])).answer, "POATE");
  assert.equal(levOf("ex11", cal([ev("2026-12-08T13:30:00Z")])).primary, "events", "today");
  assert.equal(levOf("ex11", cal([ev("2026-12-09T13:30:00Z")])).primary, "events", "tomorrow");
  assert.equal(levOf("ex11", cal([ev("2026-12-10T13:30:00Z")])).answer, "POATE", "the day after");
  assert.equal(levOf("ex11", cal([ev("2026-12-08T13:30:00Z", "USD")])).answer, "POATE", "another currency");
  assert.equal(levOf("ex11", cal([ev("2026-12-08T13:30:00Z", "EUR", 2)])).answer, "POATE", "a lower impact");
  assert.equal(levOf("ex11", cal([ev("2026-12-08T13:30:00Z", "EUR", "3")])).primary, "events", "an impact written as text");
  assert.equal(levOf("ex11", cal([], "2026-12-06T21:01:00Z")).answer, "POATE", "35 hours 59 minutes old");
  assert.equal(levOf("ex11", cal([], "2026-12-06T21:00:00Z")).primary, "events", "36 hours old");
  assert.equal(levOf("ex11", setLive({ meta: { calendar_ok_at: "2026-12-08T06:00:00Z" }, calendar: null })).primary, "events", "no list");
  // a USD stock is judged on USD events
  const usd = (events) => levOf("ex11", (c) => {
    c.input = { ...c.input, symbol: "AMD", cls: "stock_us", cur: "USD", exchange: "US" };
    c.ctx.scorecard = { trades: 40, avg_r: 0.3, by_class: { stock_us: { n: 40, avg_r: 0.3 } } };
    cal(events)(c);
  });
  assert.equal(usd([]).failing.includes("events"), false);
  assert.equal(usd([ev("2026-12-08T13:30:00Z", "USD")]).failing.includes("events"), true);
  assert.equal(usd([ev("2026-12-08T13:30:00Z", "EUR")]).failing.includes("events"), false);
});

test("leverageAdvice: the mood is the newer of the live and the daily one", () => {
  assert.equal(levOf("ex11", (c) => { tied(c); setLive({ mood: { level: "PERICOL", t: "2026-12-08T08:00:00Z" } })(c); }).primary, "vol", "a newer live PERICOL");
  assert.equal(levOf("ex11", setLive({ mood: { level: "PERICOL", t: "2026-12-07T10:00:00Z" } })).answer, "POATE", "older than the daily analysis");
  const calmer = levOf("ex11", (c) => { setLatest({ mood: { level: "PERICOL" } })(c); setLive({ mood: { level: "LINIȘTE", t: "2026-12-08T08:00:00Z" } })(c); });
  assert.equal(calmer.answer, "POATE");
});

test("leverageAdvice: the threshold follows the scorecard, never above cost_max_r", () => {
  assert.equal(levOf("ex11").numbers.cfd.thr, 0.07, "avg 0,30 / 3 = 0,10, capped at 0,07");
  near(levOf("ex11", scoreOf({ avg_r: 0.12 })).numbers.cfd.thr, 0.04, "thr", 1e-9);
  assert.equal(levOf("ex11", scoreOf({ avg_r: -1 })).numbers.cfd.thr, 0.07, "no positive average: the plain limit");
  assert.equal(levOf("ex1").numbers.cfd.thr, 0.07, "no scorecard");
  // a cost of about 0,06 R separates the scorecard limit (0,04) from cost_max_r (0,07)
  const cheap = (c) => { cloneKb(c).financing.rates["stock:EUR"] = [0.003, 0]; };
  assert.equal(levOf("ex11", cheap).answer, "POATE");
  const edge = levOf("ex11", (c) => { cheap(c); scoreOf({ avg_r: 0.12 })(c); });
  assert.equal(edge.primary, "cost");
  assert.equal(edge.failing[0], "cost");
  near(edge.numbers.cfd.cost_R, 0.06, "cost_R", 0.005);
});

test("leverageAdvice: the financing nights and the conversion come from the knowledge base", () => {
  const r = levOf("ex1");
  assert.equal(r.numbers.cfd.key, "stock:USD");
  assert.equal(r.numbers.cfd.rate_long, 0.02367);
  assert.equal(r.numbers.cfd.nights_exp, 14);
  assert.equal(r.numbers.cfd.nights_max, 28);
  assert.equal(levOf("ex10").numbers.cfd.conv, 0, "the quote currency is the account currency");
  const gbp = levOf("ex11", (c) => {
    c.input = { ...c.input, symbol: "SHEL.L", cls: "stock_eu", cur: "GBp", exchange: "LSE" };
    c.input.plan = { entry: 2650, entry_alt: null, stop: 2493.9538, t1: 2915.28, t2: 3196.16, rr1: 1.7 };
  });
  assert.equal(gbp.numbers.cfd.key, "stock:GBP");
  assert.ok(gbp.numbers.cfd.conv > 0, "GBP against an EUR account");
  assert.equal(gbp.numbers.cfd.min_value, 100, "GBP 100");
});

// ---- carried over from the E3 review ----------------------------------------------------------

test("leverageAdvice: its `fits` agrees with the size when the FX fee and the buy tax apply", () => {
  const SHEL_INPUT = {
    symbol: "SHEL.L", name: "Shell", cls: "stock_eu", cur: "GBp", exchange: "LSE", tradable: true, liquid: true,
    last: 2650, atr: 78.0231, atr_pct: 2.94, verdict: "CUMPĂRĂ", confidence: "ridicată",
    plan: { entry: 2650, entry_alt: null, stop: 2493.9538, t1: 2915.28, t2: 3196.16, rr1: 1.7 },
    flags: [], flag_texts: {}, earnings: { date: null, checked: false }, zones: [], bars: null, sell_note: null,
  };
  // positions worth 830 € leave 170 €: V 169,78 € ≤ 170 €, but the 0,5% conversion and the 0,5% UK tax leave less than the ideal
  const ctx = pctx([{ id: "p12", symbol: "ABC.DE", entry: 83, qty: 10, stop: 80, date: "2026-11-20" }], [{ s: "ABC.DE", c: "etf", cur: "EUR", l: 83 }]);
  const size = recommendedSize(SHEL_INPUT, ctx, kb);
  assert.equal(size.fits, false);
  assert.equal(size.limited_by, "cash");
  const r = leverageAdvice(SHEL_INPUT, ctx, kb);
  assert.equal(r.numbers.fits, false, "V ≤ free is not enough");
  assert.equal(r.numbers.fits, size.fits);
  assert.equal(r.numbers.limited_by, size.limited_by);
  assert.notEqual(r.answer, "NU_E_NEVOIE");
  near(r.numbers.V, 169.78, "V");
  near(r.numbers.free, 170, "free");
  assert.equal(r.numbers.fit_qty, 5.46);
  // with a GBP sub-account and no UK tax, the same idea fits, and the answer says so
  const gbpCtx = { ...ctx, settings: { ...F.settings0, acc_ccys: ["EUR", "USD", "GBP"] } };
  const noTax = merged(kb, { costs: { buy_tax_pct: { ".L": 0 } } });
  assert.equal(recommendedSize(SHEL_INPUT, gbpCtx, noTax).fits, true);
  const fitting = leverageAdvice(SHEL_INPUT, gbpCtx, noTax);
  assert.equal(fitting.numbers.fits, true);
  assert.equal(fitting.answer, "NU_E_NEVOIE");
});

test("leverageAdvice: a BVB holding sits outside the XTB free cash, and closing it would free nothing", () => {
  const bvb = { id: "b1", symbol: "TLV.RO", entry: 36.5, qty: 500, stop: 34, date: "2026-11-01" };
  const row = { s: "TLV.RO", c: "stock_ro", cur: "RON", l: 36.5, v: "B" };
  const ex1 = caseOf("ex1");
  const r = leverageAdvice(ex1.input, pctx([bvb], [row]), kb);
  assert.equal(r.answer, "NU_E_NEVOIE");
  near(r.numbers.free, 1000, "a 3.400 € holding at another broker leaves the XTB cash as it is");
  // a trade that does not fit (a stop of 0,5% makes the right size 2.000 €): "fewer positions" only follows XTB positions
  const wide = (positions, rows) => {
    const c = caseOf("ex10b");
    c.input.plan = { ...c.input.plan, stop: 264.67 };
    return leverageAdvice(c.input, { ...c.ctx, positions, latest: { ...c.ctx.latest, instruments: [...c.ctx.latest.instruments, ...rows] } }, c.kb);
  };
  const onlyBvb = wide([bvb], [row]);
  assert.equal(onlyBvb.numbers.fits, false);
  assert.equal(onlyBvb.numbers.limited_by, "cash");
  assert.deepEqual(onlyBvb.why.extra_ro, [], "closing the BVB holding would free no XTB cash");
  assert.deepEqual(wide([F.positions.p1], []).why.extra_ro, [kb.levier.alt.fewer]);
  const none = wide([], []);
  assert.equal(none.numbers.fits, false, "2.000 € is more than the whole account");
  assert.deepEqual(none.why.extra_ro, []);
});

test("leverageAdvice: a loaded kb that leaves out a rate or a minimum value fails closed, whatever DEFAULT_KB holds (one level deep)", () => {
  const c = caseOf("ex11");
  const noEurRate = { ...c.kb, financing: { as_of: kb.financing.as_of, rates: { "stock:USD": kb.financing.rates["stock:USD"] } } };
  assert.equal(DEFAULT_KB.financing.rates["stock:EUR"] != null, true, "DEFAULT_KB has the row");
  const r = leverageAdvice(c.input, c.ctx, noEurRate);
  assert.equal(r.primary, "cost");
  assert.equal(r.first_ro, "Nu știu costul de finanțare pentru acest CFD; verifică în xStation.");
  const noEurMin = { ...c.kb, stock_cfd: { ...c.kb.stock_cfd, min_value: { USD: 50 } } };
  assert.equal(DEFAULT_KB.stock_cfd.min_value.EUR, 100);
  const m = leverageAdvice(c.input, c.ctx, noEurMin);
  assert.equal(m.primary, "min_size");
  assert.equal(m.first_ro, "Nu știu mărimea minimă a CFD-ului; verifică în xStation.");
});

// ---- properties -----------------------------------------------------------------------------

test("property: with the shipped costs, 28 nights and the markup cost more than 0,07 R of a 6% stop on every stock row", () => {
  const rows = Object.keys(kb.financing.rates).filter((k) => k.startsWith("stock:"));
  assert.ok(rows.length >= 4, rows.join());
  for (const k of rows) {
    const cost = (kb.financing.rates[k][0] * 28 + kb.stock_cfd.markup_pct) / 6;
    assert.ok(cost > kb.thresholds.cost_max_r, `${k}: ${cost} R`);
  }
});

test("property: with the shipped knowledge base POATE never occurs, for any stop up to 6% on any stock row", () => {
  const scorecard = (cls) => ({ trades: 200, avg_r: 1, by_class: { [cls]: { n: 200, avg_r: 1 } } });
  const kinds = [["stock_us", "USD", "US"], ["stock_eu", "EUR", "XETRA"], ["stock_eu", "GBp", "LSE"], ["stock_eu", "PLN", "WSE"], ["etf", "USD", "LSE"], ["etf", "EUR", "XETRA"]];
  const held = { id: "p9", symbol: "VWCE.DE", entry: 150, qty: 6, stop: 147.5, date: "2026-11-20" }; // 900 €: 100 € free
  let evaluated = 0;
  for (const [cls, cur, exchange] of kinds) {
    for (const [stopPct, positions] of [[0.5, []], [1, []], [2, []], [3, []], [4, []], [5, []], [6, []], [6, [held]]]) {
      const entry = cur === "GBp" ? 2650 : 100;
      const input = {
        symbol: cur === "GBp" ? "SHEL.L" : "ABC", name: "Exemplu", cls, cur, exchange, tradable: true, liquid: true, last: entry, atr: entry * 0.02, atr_pct: 2,
        verdict: "CUMPĂRĂ", confidence: "ridicată", flags: [], flag_texts: {}, zones: [], bars: positions.length ? barsFrom(A) : null, sell_note: null,
        earnings: { date: null, checked: true },
        plan: { entry, entry_alt: null, stop: entry * (1 - stopPct / 100), t1: entry * (1 + (stopPct * 1.7) / 100), t2: entry * (1 + (stopPct * 3) / 100), rr1: 1.7 },
      };
      const ctx = {
        settings: { ...F.settingsOpt, acc_ccys: ["EUR", "USD", "GBP", "PLN"] }, positions,
        latest: { ...F.latest, fx: F.fx, mood: { level: "LINIȘTE" } }, live: F.live, scorecard: scorecard(cls), now: NOW,
        heldInsts: new Map(positions.length ? [["VWCE.DE", { symbol: "VWCE.DE", bars: barsFrom(B) }]] : []),
      };
      const r = leverageAdvice(input, ctx, kb);
      assert.notEqual(r.answer, "POATE", `${cls} ${cur} ${stopPct}%`);
      if (r.numbers.fits === false) {
        evaluated += 1;
        assert.ok(r.failing.includes("cost"), `${cls} ${cur} ${stopPct}%: the cost gate fails (${r.failing.join()})`);
      }
    }
  }
  assert.ok(evaluated >= 10, `${evaluated} cases did not fit and reached the gates`);
});

// ---- robustness ----------------------------------------------------------------------------------

test("leverageAdvice: purity and unknown inputs - nothing is changed, and nothing throws", () => {
  const deepFreeze = (o) => {
    for (const v of Object.values(o)) if (v && typeof v === "object") deepFreeze(v);
    return Object.freeze(o);
  };
  for (const id of Object.keys(F.cases)) {
    const c = caseOf(id);
    const kbFrozen = deepFreeze(structuredClone(c.kb));
    const input = deepFreeze(structuredClone(c.input));
    const ctx = deepFreeze(structuredClone(c.ctx));
    const a = leverageAdvice(input, ctx, kbFrozen);
    const b = leverageAdvice(input, ctx, kbFrozen);
    assert.deepEqual(a, b, id);
    assert.deepEqual(a, leverageAdvice(c.input, c.ctx, c.kb), `${id}: frozen copies give the same answer`);
  }
  for (const input of [null, undefined, {}, [], "x", { plan: 5 }, { verdict: "CUMPĂRĂ", plan: { entry: "a" } }]) {
    for (const ctx of [undefined, null, {}, { settings: null, positions: "x", latest: 7 }]) {
      for (const k of [undefined, null, {}, kb]) {
        const r = leverageAdvice(input, ctx, k);
        assert.notEqual(r.answer, "POATE");
        assert.equal(typeof r.text_ro, "string");
        assert.equal(typeof r.visible, "boolean");
      }
    }
  }
});

test("leverageAdvice: without the loaded knowledge base the answer is the same and the texts are empty", () => {
  const c = caseOf("ex1");
  const loaded = leverageAdvice(c.input, c.ctx, kb);
  const bare = leverageAdvice(c.input, c.ctx, {});
  assert.equal(bare.answer, loaded.answer);
  assert.equal(bare.primary, loaded.primary);
  assert.equal(bare.text_ro, "");
  assert.equal(bare.title_ro, "");
  assert.equal(bare.numbers.V, loaded.numbers.V, "the size needs no file");
  assert.equal(bare.numbers.cfd.cost_max, null, "which financing row applies is in the file: unknown, so every CFD gate fails closed");
  const eleven = caseOf("ex11");
  const noFile = leverageAdvice(eleven.input, eleven.ctx, {});
  assert.equal(noFile.answer, "NU");
  assert.ok(noFile.failing.includes("cost"));
});

test("leverageAdvice: the output has the shape of spec §3.5", () => {
  const r = levOf("ex11");
  assert.deepEqual(Object.keys(r).sort(), ["answer", "calc_ro", "cfd_ro", "checklist", "clause", "failing", "first_ro", "numbers", "primary",
    "text_ro", "title_ro", "tone", "visible", "why"]);
  assert.deepEqual(Object.keys(r.why).sort(), ["extra_ro", "kind", "rest_ro", "rows"]);
  assert.deepEqual(Object.keys(r.numbers.cfd).sort(), ["conv", "cost_R", "cost_max", "cost_share", "fin_exp", "fin_max", "gain_t1", "key",
    "margin_min", "markup", "min_value", "nights_exp", "nights_max", "rate_long", "thr"].sort());
  for (const k of ["stop_pct", "atr_pct", "risk_acc", "ideal_qty", "V", "pct_acc", "loss", "free", "fits", "qty", "value", "rec_loss", "half",
    "fit_qty", "fit_value", "fit_loss", "cfd", "exposure", "total_risk", "theme_risk", "gap", "gap_loss", "gap_R", "gap_loss_fit"]) {
    assert.ok(Object.hasOwn(r.numbers, k), k);
  }
  assert.deepEqual(Object.keys(r.cfd_ro).sort(), ["lines", "steps"]);
  assert.equal(Object.hasOwn(levOf("ex1").numbers, "proxy"), false, "proxy only for a proxy");
  assert.equal(Object.hasOwn(levOf("ex4").numbers, "proxy"), true);
});

test("leverageAdvice: every text of every case keeps the copy rules", () => {
  const BANNED = /câștig sigur|profit garantat|fără risc|sigur crește|avantaj|vei câștiga|câștigi ~/i;
  for (const id of Object.keys(F.cases)) {
    const r = levOf(id);
    const texts = [r.title_ro, r.text_ro, r.first_ro, r.why.rest_ro, ...r.why.extra_ro, ...r.why.rows.map((x) => x.label_ro), ...(r.calc_ro ?? []),
      ...(r.checklist ?? []).map((x) => x.cond_ro), ...(r.cfd_ro ? [...r.cfd_ro.lines, ...r.cfd_ro.steps] : [])].filter(Boolean);
    for (const t of texts) {
      assert.ok(!/[{}]/.test(t), `${id}: ${t}`);
      assert.ok(!BANNED.test(t), `${id}: ${t}`);
      assert.ok(!/\bstopul\b|\bstopuri/i.test(t), `${id}: ${t}`);
      assert.ok(!/NaN|undefined|null/.test(t), `${id}: ${t}`);
    }
    assert.ok(sentences(r.text_ro).length <= 2, `${id}: ${r.text_ro}`);
    assert.ok(r.title_ro.split(/\s+/).length <= 6, r.title_ro);
  }
});

// ---- the tips catalogue (E5) -----------------------------------------------------------------

const dayPlus = (n) => new Date(Date.parse("2026-12-08T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
const sizeFor = (c) => recommendedSize(c.input, c.ctx, c.kb);
/** orderSteps of a fixture case, after `edit(case)`. */
function stepsOf(id, edit) {
  const c = caseOf(id);
  if (edit) edit(c);
  return orderSteps(c.input, sizeFor(c), c.ctx, c.kb);
}
/** timingTips of a fixture case, after `edit(case)`. */
function timingOf(id, edit) {
  const c = caseOf(id);
  if (edit) edit(c);
  return timingTips(c.input, sizeFor(c), c.ctx, c.kb);
}
const tipById = (tips, id) => tips.find((t) => t.id === id);
const nvdaHeld = { id: "h1", symbol: "NVDA", entry: 130, qty: 10, stop: 120, date: "2026-11-02" };

test("orderSteps: ex1 gives the five steps, exactly", () => {
  const r = stepsOf("ex1");
  assert.equal(r.title_ro, "Dacă hotărăști să intri:");
  assert.deepEqual(r.steps_ro, [
    "În xStation caută NVDA.US și alege acțiunea reală (STC), nu CFD-ul.",
    "Când poți urmări piața, după 17:00 (ora României), și doar dacă prețul e încă peste $129,92: Buy Limit (cumpărare la preț limită) la $138,00, pentru ~1,34 acțiuni, valabil doar azi.",
    "Imediat după execuție: Sell Stop (vânzare automată la un preț mai mic) la $129,92, pe toată cantitatea cumpărată.",
    "Seara, anulează Buy Limit-ul dacă nu s-a executat: verdictul și planul se refac în fiecare seară.",
    "La ținta 1 ($151,73), urmează «Pozițiile mele»: îți arată ce vinzi și unde muți Sell Stop-ul.",
  ]);
  assert.equal(r.note.id, "alerta_tinta");
  assert.equal(r.note.variant, "xstation", "no live data");
  assert.equal(r.note.text_ro, "Radarul pornește după publicarea online; până atunci pune în xStation o alertă de preț la $151,73 (o vezi doar în aplicația XTB).");
});

test("orderSteps: the target note says Telegram when the radar runs and the target alert is on", () => {
  const radar = (updated, alerts) => stepsOf("ex1", (c) => {
    c.ctx.live = { ...F.live, updated_at: updated };
    c.ctx.settings = { ...c.ctx.settings, alerts };
  }).note;
  const on = { telegram: true, types: ["target"] };
  assert.equal(radar("2026-12-08T08:50:00Z", on).variant, "radar", "10 minutes old");
  assert.equal(radar("2026-12-08T08:50:00Z", on).text_ro, "După ce adaugi poziția în «Pozițiile mele», aplicația te anunță pe Telegram când prețul ajunge la ținta 1 ($151,73).");
  assert.equal(radar("2026-12-08T07:59:00Z", on).variant, "xstation", "61 minutes old");
  assert.equal(radar("2026-12-08T08:50:00Z", { telegram: false, types: ["target"] }).variant, "xstation", "Telegram off");
  assert.equal(radar("2026-12-08T08:50:00Z", { telegram: true, types: ["entry"] }).variant, "xstation", "no target alerts");
  assert.equal(radar("2026-12-08T08:50:00Z", undefined).variant, "xstation", "no alert settings");
});

test("orderSteps: before a report the buy step is the earnings form, with half the size", () => {
  const r = stepsOf("ex6b");
  assert.equal(r.steps_ro[1], "Ideal, intri după raport (13 dec). Dacă intri înainte: după 17:00 (ora României), doar dacă prețul e încă peste $388,15, Buy Limit la $410,00, pentru cel mult ~0,24 acțiuni (jumătate), valabil doar azi.");
  const flagOnly = stepsOf("ex6b", (c) => { c.input.earnings = { date: null, checked: true }; });
  assert.ok(flagOnly.steps_ro[1].startsWith("Ideal, intri după raport (în curând). Dacă intri înainte:"), flagOnly.steps_ro[1]);
});

test("orderSteps: ex8 names the Frankfurt open and the retest price", () => {
  const r = stepsOf("ex8");
  assert.ok(r.steps_ro[1].includes("după 10:30 (ora României)"), r.steps_ro[1]);
  assert.ok(r.steps_ro[1].includes("la 372,00 € (sau la 356,87 €, dacă aștepți retestarea), pentru ~0,52 acțiuni"), r.steps_ro[1]);
  assert.equal(r.steps_ro[0], "În xStation caută ALV.DE și alege acțiunea reală (STC), nu CFD-ul.");
});

test("orderSteps: an unknown open time swaps the whole span, never „după după”", () => {
  for (const id of ["ex1", "ex6b"]) {
    const r = stepsOf(id, (c) => { c.input.exchange = "NOWHERE"; });
    const step = r.steps_ro[1];
    assert.equal(marketTimes("NOWHERE", NOW, kb), null);
    assert.ok(step.includes("după prima jumătate de oră de la deschidere"), step);
    assert.ok(!step.includes("după după") && !step.includes("(ora României)") && !step.includes("{"), step);
  }
});

test("orderSteps: the first step follows the vehicle (ETF, ETF at another listing, no XTB symbol)", () => {
  const etf = (patch) => stepsOf("ex1", (c) => { c.input = { ...c.input, cls: "etf", ...patch }; }).steps_ro[0];
  assert.equal(etf({ symbol: "CSPX.L", exchange: "LSE" }), "În xStation caută CSPX.UK și alege ETF-ul real, nu CFD-ul.");
  assert.equal(etf({ symbol: "IWDA.AS", exchange: "AMS" }), "Caută fondul după nume în xStation; dacă îl găsești doar pe altă bursă sau în altă monedă, nu folosi prețurile din acest plan.");
  const noSymbol = stepsOf("ex1", (c) => { c.input = { ...c.input, symbol: "BRK-B" }; });
  assert.equal(noSymbol.steps_ro[0], "În xStation caută numele companiei și alege acțiunea reală (STC), nu CFD-ul.");
});

test("orderSteps: none for crypto, BVB, a proxy, another verdict, no plan or no quantity", () => {
  for (const id of ["ex2", "ex3", "ex4", "ex5a"]) {
    const c = caseOf(id);
    assert.equal(orderSteps(c.input, recommendedSize(c.input, c.ctx, c.kb) ?? { qty: 1 }, c.ctx, c.kb), null, id);
  }
  assert.equal(stepsOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; }), null);
  assert.equal(stepsOf("ex1", (c) => { c.input.plan = null; }), null);
  const c = caseOf("ex1");
  assert.equal(orderSteps(c.input, { ...sizeFor(c), qty: 0 }, c.ctx, c.kb), null, "a quantity of 0");
  assert.equal(orderSteps(c.input, null, c.ctx, c.kb), null);
});

test("shortAdvice: VINDE held says IEȘI, PĂSTREAZĂ (with the raise only above the stop), or the action", () => {
  const iesi = shortAdvice(caseOf("ex5a").input, caseOf("ex5a").ctx, kb);
  assert.equal(iesi.id, "short_detinut");
  assert.equal(iesi.variant, "iesi");
  assert.equal(iesi.text_ro, "«Pozițiile mele» spune IEȘI: acolo vezi pașii la XTB. Nu deschide short.");
  assert.equal(iesi.title_ro, "Vinde ce ai, fără short");
  const keep = (edit) => {
    const c = caseOf("ex5a");
    c.input.confidence = "scăzută";
    if (edit) edit(c);
    return shortAdvice(c.input, c.ctx, kb);
  };
  assert.equal(keep().variant, "pastreaza");
  assert.equal(keep().text_ro, "«Pozițiile mele» spune PĂSTREAZĂ: păstrezi stop-ul la $165,00 sau îl ridici la $170,12. Nu deschide short.");
  const high = keep((c) => { c.ctx.positions = [{ ...c.ctx.positions[0], stop: 172 }]; });
  assert.equal(high.text_ro, "«Pozițiile mele» spune PĂSTREAZĂ: păstrezi stop-ul la $172,00. Nu deschide short.");
  assert.ok(!high.text_ro.includes("ridici"));
  const other = keep((c) => { c.ctx.positions = [{ ...c.ctx.positions[0], entry: 100, stop: 90, t1: 120 }]; });
  assert.equal(other.variant, "other");
  assert.equal(other.text_ro, "Urmează «Pozițiile mele» (IA PROFIT PARȚIAL): acolo vezi pașii la XTB. Nu deschide short.");
  // the most urgent of several held positions decides
  const two = keep((c) => { c.ctx.positions = [{ ...c.ctx.positions[0], id: "a", stop: 172 }, { ...c.ctx.positions[0], id: "b", stop: 176 }]; });
  assert.equal(two.variant, "iesi", "the stop of the second position was reached");
});

test("shortAdvice: VINDE not held is short_nu; any other verdict has no short row", () => {
  const nu = shortAdvice(caseOf("ex5b").input, caseOf("ex5b").ctx, kb);
  assert.equal(nu.id, "short_nu");
  assert.equal(nu.variant, undefined);
  assert.equal(nu.severity, "atenție");
  assert.equal(nu.title_ro, "Nu cumpăra, nu paria pe scădere");
  for (const verdict of ["CUMPĂRĂ", "AȘTEAPTĂ", "FĂRĂ ANALIZĂ"]) {
    const c = caseOf("ex5a");
    c.input.verdict = verdict;
    assert.equal(shortAdvice(c.input, c.ctx, kb), null, verdict);
  }
});

test("timingTips: rezultate is avertisment up to 14 days and atenție up to 28, none after", () => {
  const at = (n) => tipById(timingOf("ex1", (c) => { c.input.earnings = { date: dayPlus(n), checked: true }; }), "rezultate");
  const near = at(3);
  assert.equal(near.severity, "avertisment");
  assert.equal(near.variant, "buy_near");
  assert.equal(near.title_ro, "Rezultate financiare în 3 zile");
  assert.equal(near.text_ro, "În ziua raportului prețul poate sări peste stop, iar stop-ul nu mai limitează pierderea. Ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,67 acțiuni).");
  assert.equal(near.tier, 1);
  assert.equal(near.action_ro, "La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,67 acțiuni).");
  assert.equal(at(14).severity, "avertisment");
  assert.equal(at(14).variant, "buy_near");
  const far = at(15);
  assert.equal(far.severity, "atenție");
  assert.equal(far.variant, "buy_far");
  assert.ok(far.text_ro.includes("Înainte de 23 dec"), far.text_ro);
  assert.equal(far.title_ro, "Rezultate financiare în 15 zile");
  assert.equal(at(28).severity, "atenție");
  assert.equal(at(29), undefined);
  assert.equal(at(-1), undefined, "yesterday's report");
  assert.equal(at(0).title_ro, "Rezultate financiare azi");
  assert.equal(at(1).title_ro, "Rezultate financiare mâine");
  const flagOnly = tipById(timingOf("ex1", (c) => { c.input.flags = ["earnings"]; c.input.earnings = { date: null, checked: true }; }), "rezultate");
  assert.equal(flagOnly.severity, "avertisment");
  assert.equal(flagOnly.title_ro, "Rezultate financiare în curând");
  assert.equal(flagOnly.variant, "buy_near");
});

test("timingTips: rezultate for a held position is the held variant, and only for stocks", () => {
  const held = tipById(timingOf("ex1", (c) => {
    c.input.earnings = { date: dayPlus(3), checked: true };
    c.ctx.positions = [nvdaHeld];
  }), "rezultate");
  assert.equal(held.variant, "held");
  assert.equal(held.text_ro, "Înainte de raport (11 dec), ia în calcul să vinzi jumătate (5 acțiuni); dacă păstrezi tot, prețul poate sări peste stop.");
  assert.ok(held.text_ro.includes("vinzi jumătate"));
  const waiting = tipById(timingOf("ex1", (c) => {
    c.input.verdict = "AȘTEAPTĂ";
    c.input.plan = null;
    c.input.earnings = { date: dayPlus(3), checked: true };
    c.ctx.positions = [nvdaHeld];
  }), "rezultate");
  assert.equal(waiting.variant, "held", "held, whatever the verdict");
  assert.equal(tipById(timingOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; c.input.earnings = { date: dayPlus(3), checked: true }; }), "rezultate"), undefined,
    "not held and not CUMPĂRĂ: nothing to say");
  const etf = timingOf("ex1", (c) => { c.input = { ...c.input, cls: "etf", symbol: "CSPX.L", exchange: "LSE", flags: ["earnings"] }; });
  assert.equal(tipById(etf, "rezultate"), undefined, "a fund has no report");
});

test("timingTips: macro names the US data time in Romanian time, whatever the weeks of the year", () => {
  const usd = tipById(timingOf("ex1", (c) => { c.input.flags = ["macro"]; }), "macro");
  assert.equal(usd.variant, "usd");
  assert.equal(usd.severity, "atenție");
  assert.equal(usd.title_ro, "Anunț economic important în curând");
  assert.equal(usd.text_ro, "Datele americane apar de obicei la 15:30, ora României, și pot mișca prețul brusc. Nu intra chiar înainte de anunț.");
  assert.equal(usd.action_ro, "La XTB: nu pune ordinul chiar înainte de anunț; așteaptă să treacă.");
  const spring = tipById(timingOf("ex1", (c) => { c.input.flags = ["macro"]; c.ctx.now = Date.parse("2027-03-16T09:00:00Z"); }), "macro");
  assert.ok(spring.text_ro.includes("14:30, ora României"), spring.text_ro);
  const other = tipById(timingOf("ex8", (c) => { c.input.flags = ["macro"]; }), "macro");
  assert.equal(other.variant, "other");
  assert.equal(other.text_ro, "Anunțul poate mișca prețul brusc. Nu intra chiar înainte de el.");
  // no flag: an impact-3 event of the quote currency in a fresh calendar
  const live = (cur) => (c) => { c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur, impact: 3 }] }; };
  assert.ok(tipById(timingOf("ex1", live("USD")), "macro"));
  assert.equal(tipById(timingOf("ex1", live("EUR")), "macro"), undefined, "an event for another currency");
  assert.equal(tipById(timingOf("ex1"), "macro"), undefined);
  assert.equal(tipById(timingOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; c.input.flags = ["macro"]; }), "macro"), undefined, "not CUMPĂRĂ, not held");
});

test("timingTips: pericol at the PERICOL mood, deschidere with the exchange's times, ore_extinse for US stocks", () => {
  const pericol = tipById(timingOf("ex1", (c) => { c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; }), "pericol");
  assert.equal(pericol.title_ro, "Piața e în PERICOL azi");
  assert.equal(pericol.text_ro, "Dacă totuși intri, ia cel mult jumătate din mărime (~0,67 acțiuni) și folosește ordin limită. Levierul e exclus.");
  assert.equal(tipById(timingOf("ex1"), "pericol"), undefined);
  const open = tipById(timingOf("ex8"), "deschidere");
  assert.ok(open.text_ro.startsWith("Bursa din Frankfurt se deschide la 10:00, ora României"), open.text_ro);
  assert.ok(open.text_ro.includes("Nu cumpăra «la piață» până la 10:30"), open.text_ro);
  assert.equal(open.azi_ro, "Nu cumpăra «la piață» înainte de 10:30");
  assert.ok(tipById(timingOf("ex1"), "deschidere").text_ro.startsWith("Bursa americană se deschide la 16:30, ora României"));
  assert.equal(tipById(timingOf("ex1", (c) => { c.input.exchange = "NOWHERE"; }), "deschidere"), undefined, "no session, no time");
  assert.equal(tipById(timingOf("ex1"), "ore_extinse").text_ro,
    "În afara sesiunii principale (16:30–23:00, ora României) spread-urile sunt mai mari și prețul poate sări. Atunci un ordin «la piață» devine automat ordin limită.");
  assert.equal(tipById(timingOf("ex8"), "ore_extinse"), undefined, "US stocks only");
});

test("currencyTips: a sub-account in the quote currency, or the conversion paid twice", () => {
  const sub = currencyTips(caseOf("ex1").input, sizeFor(caseOf("ex1")), caseOf("ex1").ctx, kb);
  assert.equal(sub.length, 1);
  assert.equal(sub[0].id, "valuta_subcont");
  assert.equal(sub[0].title_ro, "Din subcontul în USD");
  assert.equal(sub[0].text_ro, "Cumperi din subcontul în USD, ca să nu plătești conversie la fiecare tranzacție. Schimbă banii rar, în sume mai mari și în zile lucrătoare (0,5%; în weekend 0,8%).");
  assert.equal(sub[0].azi_ro, "Din subcontul în USD");
  const ctx = pctx([]);
  const conv = currencyTips(SHEL, recommendedSize(SHEL, ctx, kb), ctx, kb);
  assert.equal(conv.length, 1);
  assert.equal(conv[0].id, "valuta_conversie");
  assert.equal(conv[0].severity, "atenție");
  assert.equal(conv[0].text_ro,
    "Nu ai subcont în GBP, așa că XTB schimbă banii la cumpărare și din nou la vânzare: ~1,70 € dus-întors, adică 17% din suma pe care o riști. Un subcont în GBP reduce costul: plătești conversia o singură dată, la transfer.");
  assert.equal(conv[0].title_ro, "Conversie 0,5% la cumpărare și vânzare");
  assert.equal(conv[0].azi_ro, "Conversie ~1% dus-întors");
  const eur = caseOf("ex8");
  assert.deepEqual(currencyTips(eur.input, sizeFor(eur), eur.ctx, kb), [], "EUR on an EUR account");
  const gbpSub = currencyTips(SHEL, recommendedSize(SHEL, { ...ctx, settings: { ...F.settings0, acc_ccys: ["EUR", "GBP"] } }, kb), { ...ctx, settings: { ...F.settings0, acc_ccys: ["EUR", "GBP"] } }, kb);
  assert.equal(gbpSub[0].id, "valuta_subcont", "with a GBP sub-account");
  const bvb = caseOf("ex3");
  assert.deepEqual(currencyTips(bvb.input, sizeFor(bvb), bvb.ctx, kb), [], "no sub-account tip for a share XTB does not have");
});

test("fractionalTip: a quantity under one share, for stocks and ETFs only", () => {
  const alv = caseOf("ex8");
  const t = fractionalTip(alv.input, sizeFor(alv), kb);
  assert.equal(t.id, "fractiuni");
  assert.equal(t.title_ro, "Cumperi o fracțiune de acțiune");
  assert.ok(t.text_ro.startsWith("Mărimea corectă e 0,52 acțiuni, sub o acțiune întreagă"), t.text_ro);
  assert.equal(t.azi_ro, "Fracțiune de acțiune: minimul îl vezi în xStation");
  const nvda = caseOf("ex1");
  assert.equal(fractionalTip(nvda.input, sizeFor(nvda), kb), null, "1,34 is above one share");
  const tlv = caseOf("ex3");
  assert.equal(fractionalTip(tlv.input, sizeFor(tlv), kb), null, "BVB: whole shares");
  const etf = fractionalTip({ ...alv.input, cls: "etf", symbol: "CSPX.L" }, { ...sizeFor(alv), qty: 0.3 }, kb);
  assert.equal(etf.title_ro, "Cumperi o fracțiune de unitate");
  assert.equal(fractionalTip(alv.input, { ...sizeFor(alv), qty: 0 }, kb), null);
  assert.equal(fractionalTip(alv.input, { ...sizeFor(alv), qty: 1 }, kb), null);
});

const MC = {
  symbol: "MC.PA", name: "LVMH", cls: "stock_eu", cur: "EUR", exchange: "PAR", tradable: true, liquid: true, last: 397, atr: 10.4766,
  atr_pct: 2.64, verdict: "CUMPĂRĂ", confidence: "ridicată", plan: { entry: 397, entry_alt: null, stop: 376.0468, t1: 432.55, t2: 468.1, rr1: 1.7 },
  flags: [], flag_texts: {}, earnings: { date: null, checked: false }, zones: [], bars: null, sell_note: null,
};

test("taxTips: the buy tax of a Paris share on the recommended position, and the tax note for real instruments", () => {
  const ctx = pctx([]);
  const tips = taxTips(MC, recommendedSize(MC, ctx, kb), ctx, kb);
  const tax = tipById(tips, "taxa_cumparare");
  assert.equal(tax.title_ro, "Taxă la cumpărare: 0,4%");
  assert.equal(tax.text_ro, "De obicei, la companiile cu sediul în Franța și valoare de peste 1 miliard €, se plătește la cumpărare o taxă de 0,4% din valoare (~0,75 €). Ține cont de ea în calcul.");
  assert.equal(tax.azi_ro, "Taxă la cumpărare: 0,4%");
  assert.ok(tipById(tips, "impozit"));
  const uk = taxTips(SHEL, recommendedSize(SHEL, ctx, kb), ctx, kb);
  assert.equal(tipById(uk, "taxa_cumparare").text_ro.startsWith("De obicei, la companiile cu sediul în Regatul Unit, se plătește la cumpărare o taxă de 0,5%"), true, "no size limit for the UK");
  const de = caseOf("ex8");
  assert.equal(tipById(taxTips(de.input, sizeFor(de), de.ctx, kb), "taxa_cumparare"), undefined, "no buy tax for a German share");
  const tlv = caseOf("ex3");
  assert.equal(tipById(taxTips(tlv.input, sizeFor(tlv), tlv.ctx, kb), "impozit"), undefined, "BVB: not at XTB");
  const vix = { ...caseOf("ex1").input, symbol: "^VIX", cls: "index", tradable: false };
  assert.deepEqual(taxTips(vix, null, caseOf("ex1").ctx, kb), []);
  const proxy = caseOf("ex4");
  assert.ok(tipById(taxTips(proxy.input, null, proxy.ctx, kb), "impozit"), "an index with ETFs");
  assert.ok(tipById(taxTips(caseOf("ex2").input, sizeFor(caseOf("ex2")), caseOf("ex2").ctx, kb), "impozit"), "crypto");
  assert.equal(taxTips(MC, null, ctx, kb).some((t) => t.id === "taxa_cumparare"), false, "no size, no amount");
});

// ---- „Portofoliul tău” -----------------------------------------------------------------------

/** portfolioRow of ex1 with these held positions (VWCE.DE rows are in the fixture's instruments). */
function rowOf1(positions, edit) {
  const c = caseOf("ex1");
  c.ctx.positions = positions;
  if (edit) edit(c);
  return portfolioRow(c.input, sizeFor(c), c.ctx, kb);
}
const vw = (patch) => ({ ...F.positions.p1, ...patch });
const itemIds = (row) => (row ? row.items.map((t) => t.id) : []);

test("portfolioRow: risc_total from 4% (atenție) and from 5% (avertisment), the trade's own 1% included", () => {
  // VWCE.DE: 4 units at 150; the stop sets the open risk: 29,04 € + this trade's 9,96 € = 3,9%
  assert.deepEqual(itemIds(rowOf1([vw({ stop: 142.74 })])), []);
  const warn = rowOf1([vw({ stop: 142.24 })]);
  assert.deepEqual(itemIds(warn), ["risc_total"]);
  assert.equal(warn.items[0].severity, "atenție");
  assert.equal(warn.items[0].title_ro, "Risc deschis: ~4,1% din cont");
  assert.equal(warn.items[0].text_ro, "Dacă s-ar atinge toate stop-urile, cu această poziție ai pierde ~4,1% din cont; ține totalul sub 4–5%.");
  assert.equal(warn.severity, "atenție");
  assert.equal(warn.title_ro, "Portofoliul tău");
  const alarm = rowOf1([vw({ stop: 139.74 })]);
  assert.equal(alarm.items[0].severity, "avertisment");
  assert.equal(alarm.items[0].title_ro, "Risc deschis: ~5,1% din cont");
  assert.equal(alarm.severity, "avertisment", "the row takes the highest severity");
});

test("portfolioRow: a share just over a limit never reads as the limit (4,04% is not \"~4%, peste 4%\")", () => {
  // 4 × 7,61 € = 30,44 € + this trade's 9,96 € = 40,40 € = 4,04% of 1.000 €
  const row = rowOf1([vw({ stop: 142.39 })]);
  assert.equal(row.items[0].id, "risc_total");
  assert.equal(row.items[0].title_ro, "Risc deschis: ~4,1% din cont");
  // the same over the 5% alarm: 4 × 10,06 € + 9,96 € = 5,02% reads 5,1%
  const alarm = rowOf1([vw({ stop: 139.94 })]);
  assert.equal(alarm.items[0].title_ro, "Risc deschis: ~5,1% din cont");
  assert.equal(alarm.items[0].severity, "avertisment");
});

test("portfolioRow: fara_stop, ritm, deja_detinut and cont_vechi, in the file's order", () => {
  const noStop = rowOf1([vw({ stop: null })]);
  assert.deepEqual(itemIds(noStop), ["fara_stop"]);
  assert.equal(noStop.items[0].title_ro, "Poziții fără stop salvat: 1");
  assert.equal(noStop.severity, "avertisment");
  assert.equal(rowOf1([vw({ id: "a", qty: 1, date: "2026-12-03" }), vw({ id: "b", qty: 1, date: "2026-12-05" })]), null, "2 entries in 7 days");
  const pace = rowOf1([vw({ id: "a", qty: 1, date: "2026-12-03" }), vw({ id: "b", qty: 1, date: "2026-12-05" }), vw({ id: "c", qty: 1, date: "2026-12-07" })]);
  assert.deepEqual(itemIds(pace), ["ritm"]);
  assert.equal(pace.items[0].title_ro, "3 poziții noi în 7 zile");
  assert.equal(pace.items[0].lesson, "greseli");
  const again = rowOf1([{ id: "n", symbol: "NVDA", entry: 130, qty: 1, stop: 120, date: "2026-11-02" }]);
  assert.deepEqual(itemIds(again), ["deja_detinut"]);
  assert.equal(again.items[0].text_ro, "Cumperi în plus doar dacă poziția e pe plus și riscul total pe ea, cu stop-ul mutat, rămâne sub 1%. Nu cumpăra în plus ca să faci medie la o pierdere.");
  const old = rowOf1([vw({ qty: 8 })]); // 1.200 € of real positions on a 1.000 € account
  assert.ok(itemIds(old).includes("cont_vechi"));
  const cont = old.items.find((t) => t.id === "cont_vechi");
  assert.equal(cont.href, "#/setari");
  assert.equal(cont.lesson, null);
  assert.ok(cont.text_ro.includes("contul din Setări (1.000,00 €)"), cont.text_ro);
  assert.ok(!itemIds(rowOf1([vw({ qty: 8, vehicle: "cfd" })])).includes("cont_vechi"), "a CFD position is not a real one");
  const bvb = { id: "b1", symbol: "TLV.RO", entry: 36.5, qty: 500, stop: 34, date: "2026-11-01" };
  assert.ok(!itemIds(rowOf1([bvb], (c) => { c.ctx.latest = { ...c.ctx.latest, instruments: [...c.ctx.latest.instruments, { s: "TLV.RO", c: "stock_ro", cur: "RON", l: 36.5 }] }; })).includes("cont_vechi"),
    "a BVB holding is not in the XTB account, so it never asks to raise it");
  const order = rowOf1([vw({ stop: null, qty: 8 }), { id: "n", symbol: "NVDA", entry: 130, qty: 1, stop: 120, date: "2026-12-05" }]);
  assert.deepEqual(itemIds(order), kb.portfolio.order.filter((id) => itemIds(order).includes(id)), "in the order of kb.portfolio.order");
});

test("portfolioRow: corelatie names the similar position and the risk they carry together", () => {
  const row = rowOf1([vw({ stop: 145 })], (c) => {
    c.input.bars = barsFrom(A);
    c.ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", bars: barsFrom(A) }]]);
  });
  const tip = row.items.find((t) => t.id === "corelatie");
  assert.equal(tip.title_ro, "Seamănă cu VWCE.DE, deja în portofoliu");
  assert.equal(tip.text_ro, "În ultimele 60 de zile de bursă s-au mișcat aproape la fel (corelație 1,00), iar împreună ai risca ~3% din cont. Ia jumătate din mărime sau alege altceva.");
  assert.ok(!itemIds(rowOf1([vw({ stop: 145 })], (c) => { c.input.bars = barsFrom(A); c.ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", bars: barsFrom(B) }]]); })).includes("corelatie"));
});

test("portfolioRow: only for CUMPĂRĂ of a real instrument, and null when nothing is wrong", () => {
  assert.equal(rowOf1([]), null);
  assert.equal(rowOf1([vw({ stop: null })], (c) => { c.input.verdict = "AȘTEAPTĂ"; }), null);
  const c = caseOf("ex2");
  c.ctx.positions = [vw({ stop: null })];
  assert.equal(portfolioRow(c.input, sizeFor(c), c.ctx, kb), null, "crypto");
});

test("portfolioTodo: positions without a stop are down, a heavy open risk or fast entries are warn", () => {
  const todo = (positions, edit) => {
    const c = caseOf("ex1");
    c.ctx.positions = positions;
    if (edit) edit(c);
    return portfolioTodo(c.ctx, kb);
  };
  const noStop = todo([vw({ stop: null })]);
  assert.equal(noStop.tone, "down");
  assert.ok(noStop.text_ro.includes("Poziții fără stop salvat: 1"), noStop.text_ro);
  assert.equal(todo([vw({ stop: 147.5 })]), null);
  const heavy = todo([vw({ stop: 141.5 })]); // 4 × 8,5 = 34 € = 3,4% ... plus another 1,5% below
  assert.equal(heavy, null, "3,4% is under 4%");
  const over = todo([vw({ stop: 140 })]); // 40 € = 4%: not above
  assert.equal(over, null);
  const above = todo([vw({ stop: 139.5 })]); // 42 € = 4,2%
  assert.equal(above.tone, "warn");
  assert.equal(above.text_ro, "Risc deschis: ~4,2% din cont");
  const alarm = todo([vw({ stop: 137 })]); // 52 € = 5,2%
  assert.equal(alarm.tone, "down");
  const both = todo([vw({ stop: null }), { id: "q", symbol: "SXR8.DE", entry: 700, qty: 0.1, stop: 304.6, date: "2026-11-01" }]); // the second risks 42 €
  assert.equal(both.text_ro, "Poziții fără stop salvat: 1 · Risc deschis: ~4,2% din cont");
  assert.equal(todo([vw({ id: "a", qty: 1, date: "2026-12-03" }), vw({ id: "b", qty: 1, date: "2026-12-05" }), vw({ id: "c", qty: 1, date: "2026-12-07" })]).text_ro, "3 poziții noi în 7 zile");
  assert.equal(todo([vw({ qty: 8 })]).text_ro, "Actualizează suma din Setări", "a stale account amount");
  assert.equal(todo([]), null);
});

// ---- the card of one instrument --------------------------------------------------------------

/** An instrument JSON from an Input, as /data/inst/<slug>.json holds it (so fromInst is exercised too). */
function instJson(i) {
  return {
    symbol: i.symbol, name: i.name, class: i.cls, currency: i.cur, exchange: i.exchange, tradable: i.tradable, liquid: i.liquid, last: i.last, atr: i.atr,
    bars: i.bars, levels: { zones: i.zones }, earnings_date: i.earnings?.date ?? null, earnings_checked: i.earnings?.checked ?? false,
    advice: {
      verdict: i.verdict, confidence: i.confidence, plan: i.plan ? { ...i.plan, currency: i.cur } : null,
      risk_flags: (i.flags ?? []).map((code) => ({ code, text_ro: code })), sell_note_ro: i.sell_note,
    },
  };
}
function cardOf(id, edit) {
  const c = caseOf(id);
  if (edit) edit(c);
  return { ...c, card: instrumentTips(instJson(c.input), c.ctx, c.kb) };
}
const ids = (tips) => tips.map((t) => t.id);

test("instrumentTips: ex1 is the vehicle, the leverage answer, the steps and one tip, with the rest behind „Mai multe sfaturi”", () => {
  const { card } = cardOf("ex1");
  assert.equal(card.vehicle.id, "veh_real_stock");
  assert.equal(card.vehicle.kind, "real");
  assert.equal(card.vehicle.xtb_symbol, "NVDA.US");
  assert.equal(card.leverage.answer, "NU_E_NEVOIE");
  assert.equal(card.short, null);
  assert.equal(card.size.qty, 1.34);
  assert.equal(card.steps.steps_ro.length, 5);
  assert.deepEqual(card.risk_actions, {});
  assert.deepEqual(card.pinned, []);
  assert.deepEqual(ids(card.tips), ["valuta_subcont"]);
  assert.deepEqual(ids(card.more), ["ordin_stop", "ordin_limita", "ordin_program", "fara_trailing", "deschidere", "ore_extinse", "impozit"]);
  assert.equal(card.portfolio, null);
  assert.equal(card.input.symbol, "NVDA");
  // an Input works as well as an instrument JSON
  const c = caseOf("ex1");
  assert.deepEqual(ids(instrumentTips(c.input, c.ctx, kb).more), ids(card.more));
  assert.equal(instrumentTips(null, c.ctx, kb), null);
});

test("instrumentTips: the consultant's earnings row gets the action line, and the tip is not repeated", () => {
  const six = cardOf("ex6b").card;
  assert.equal(six.risk_actions.earnings, "La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,24 acțiuni).");
  for (const list of [six.pinned, six.tips, six.more]) assert.ok(!ids(list).includes("rezultate"), "no rezultate");
  const sap = cardOf("ex6").card;
  assert.equal(sap.risk_actions.earnings, "La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~1,38 acțiuni).");
  for (const list of [sap.pinned, sap.tips, sap.more]) assert.ok(!ids(list).includes("rezultate"));
  const noFlag = cardOf("ex6", (c) => { c.input.flags = []; }).card;
  assert.deepEqual(ids(noFlag.pinned), ["rezultate"], "without the flag the tip is pinned");
  assert.equal(noFlag.pinned[0].severity, "avertisment");
  assert.deepEqual(noFlag.risk_actions, {});
  const macro = cardOf("ex1", (c) => { c.input.flags = ["macro"]; }).card;
  assert.equal(macro.risk_actions.macro, "La XTB: nu pune ordinul chiar înainte de anunț; așteaptă să treacă.");
  assert.ok(![...macro.tips, ...macro.more].some((t) => t.id === "macro"));
  const calendar = cardOf("ex1", (c) => { c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }] }; }).card;
  assert.ok(ids(calendar.tips).includes("macro"), "a calendar event has no consultant row: the tip itself shows");
  const held = cardOf("ex1", (c) => { c.input.flags = ["earnings"]; c.input.earnings = { date: dayPlus(3), checked: true }; c.ctx.positions = [nvdaHeld]; }).card;
  assert.ok(held.risk_actions.earnings.startsWith("Înainte de raport (11 dec)"), "a held position gets the held text under the row");
});

test("instrumentTips: tips are the two best tier-1 tips by severity then rank, the overflow goes to more", () => {
  // ALV.DE in a PERICOL market: pericol (atenție, rank 10) then fractiuni (info, 60)
  const { card } = cardOf("ex8", (c) => { c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; });
  assert.deepEqual(ids(card.tips), ["pericol", "fractiuni"]);
  // NVDA with PERICOL, a report in 20 days and a US announcement: pericol 10, rezultate 20 (atenție), macro 30 (atenție), valuta_subcont 70 (info)
  const three = cardOf("ex1", (c) => {
    c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } };
    c.input.earnings = { date: dayPlus(20), checked: true };
    c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }] };
  }).card;
  assert.deepEqual(ids(three.tips), ["pericol", "rezultate"]);
  assert.deepEqual(ids(three.more), ["ordin_stop", "macro", "ordin_limita", "ordin_program", "fara_trailing", "deschidere", "fractiuni", "ore_extinse", "valuta_subcont", "impozit"],
    "the tier-1 overflow and tier 2, by severity then rank (PERICOL halves the size to 0,67: a fraction)");
  assert.ok(three.tips.every((t) => t.tier === 1));
  assert.deepEqual(three.pinned, []);
});

test("instrumentTips: AȘTEAPTĂ shows the watch tip and the symbol, VINDE the short row, a held real position the stop reminder", () => {
  const wait = cardOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; c.input.confidence = "medie"; }).card;
  assert.equal(wait.steps, null);
  assert.deepEqual(ids(wait.tips), ["alerta_asteapta"]);
  assert.equal(wait.tips[0].text_ro, "Analiza se reface în fiecare seară; apasă ★ ca să-l urmărești.");
  assert.ok(ids(wait.more).includes("simbol_xtb"));
  assert.equal(wait.more.find((t) => t.id === "simbol_xtb").title_ro, "În xStation: NVDA.US");
  assert.ok(!ids(wait.more).includes("fara_trailing"));
  assert.equal(wait.leverage.answer, "NU_E_CAZUL");
  const level = cardOf("ex1", (c) => {
    c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null;
    c.input.zones = [{ lo: 150, hi: 152, kind: "R", touches: 3 }, { lo: 120, hi: 124, kind: "S", touches: 2 }];
  }).card;
  assert.equal(level.tips[0].text_ro, "Analiza se reface în fiecare seară; apasă ★ ca să-l urmărești. Dacă vrei să știi când prețul ajunge la $150,00 (cea mai apropiată rezistență), pune o alertă în xStation; o vezi doar în aplicația XTB.");
  const heldWait = cardOf("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; c.ctx.positions = [nvdaHeld]; }).card;
  assert.ok(ids(heldWait.more).includes("fara_trailing"), "a held real position");
  const sell = cardOf("ex5b").card;
  assert.equal(sell.short.id, "short_nu");
  assert.equal(sell.steps, null);
  assert.equal(sell.leverage.visible, false);
  assert.ok(ids(sell.more).includes("simbol_xtb"));
  assert.equal(cardOf("ex5a").card.short.variant, "iesi");
});

test("instrumentTips: crypto, BVB and proxies get their vehicle row, no steps, and the right extras", () => {
  const eth = cardOf("ex2").card;
  assert.equal(eth.vehicle.id, "veh_crypto");
  assert.equal(eth.vehicle.severity, "avertisment");
  assert.equal(eth.steps, null);
  assert.deepEqual(eth.pinned, [], "a vehicle row is not pinned");
  assert.equal(eth.leverage.visible, false);
  assert.ok(ids(eth.more).includes("impozit"));
  const tlv = cardOf("ex3").card;
  assert.equal(tlv.vehicle.id, "veh_bvb");
  assert.deepEqual(ids(tlv.tips), ["bvb_ordine"]);
  assert.equal(tlv.tips[0].text_ro, "Aplicația calculează pentru BVB acțiuni întregi (33 de acțiuni), în lei. La brokerul tău, folosește ordin limită, ca să controlezi prețul.");
  assert.equal(ids(tlv.more).includes("impozit"), false);
  const gspc = cardOf("ex4").card;
  assert.equal(gspc.vehicle.id, "veh_proxy");
  assert.equal(gspc.vehicle.title_ro, "Prin ETF: CSPX.L");
  assert.equal(gspc.vehicle.text_ro, "S&P 500 nu se cumpără direct, dar CSPX.L (la XTB: CSPX.UK) îl urmărește. Verdictul lui azi: AȘTEAPTĂ; planul și pașii îi găsești pe pagina lui.");
  assert.deepEqual(gspc.vehicle.proxies.map((p) => p.yahoo), ["CSPX.L", "SXR8.DE", "VUAA.DE", "VUSA.L"]);
  assert.equal(gspc.steps, null);
  assert.equal(gspc.size, null);
});

test("instrumentTips: every vehicle row has its own text, with the figures it needs", () => {
  const vehicleOf = (patch) => cardOf("ex1", (c) => { c.input = { ...c.input, ...patch }; c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; }).card.vehicle;
  assert.equal(vehicleOf({ symbol: "CSPX.L", cls: "etf", exchange: "LSE", cur: "USD" }).id, "veh_real_etf");
  const gold = vehicleOf({ symbol: "4GLD.DE", cls: "etf", exchange: "XETRA", cur: "EUR" });
  assert.equal(gold.id, "veh_real_etc");
  assert.equal(gold.text_ro, "Urmărește prețul aurului fără finanțarea zilnică a unui CFD (CFD-ul ar costa ~12,7% pe an). Fondul are doar un comision anual (TER), pe care îl vezi în fișa lui.");
  const oil = vehicleOf({ symbol: "CRUD.L", cls: "etf", exchange: "LSE", cur: "USD" });
  assert.equal(oil.id, "veh_real_etc_futures");
  assert.ok(oil.text_ro.includes("~15,7% pe an"), oil.text_ro);
  const other = vehicleOf({ symbol: "IWDA.AS", cls: "etf", exchange: "AMS", cur: "EUR" });
  assert.equal(other.id, "veh_etf_other_listing");
  assert.equal(other.listed, false);
  assert.ok(other.text_ro.includes("lista XTB din 24 nov 2026"), other.text_ro);
  const inverse = vehicleOf({ symbol: "^TNX", cls: "index", tradable: false, cur: "USD" });
  assert.equal(inverse.id, "veh_inverse");
  assert.equal(inverse.text_ro, "ETF-ul de obligațiuni IDTL.L se mișcă invers: când randamentul crește, prețul lui scade. Folosește randamentul doar ca context.");
  assert.equal(vehicleOf({ symbol: "^VIX", cls: "index", tradable: false }).id, "veh_context");
  assert.equal(vehicleOf({ symbol: "EURUSD=X", cls: "forex", tradable: false }).id, "veh_forex");
  const brent = vehicleOf({ symbol: "BZ=F", cls: "commodity", tradable: false, cur: "USD" });
  assert.equal(brent.id, "veh_proxy");
  assert.equal(brent.title_ro, "Prin ETC: CRUD.L");
  assert.ok(brent.text_ro.includes("(la XTB: CRUD.UK) (petrol WTI, nu Brent) îl urmărește"), brent.text_ro);
  assert.equal(vehicleOf({ symbol: "^GSPC", cls: "index", tradable: false, cur: "USD" }).text_ro.includes("Verdictul lui azi: AȘTEAPTĂ"), true);
  const unknown = vehicleOf({ symbol: "^FTSE", cls: "index", tradable: false, cur: "GBP" });
  assert.ok(unknown.text_ro.includes("Verdictul lui azi: necunoscut"), unknown.text_ro);
});

test("instrumentTips: a kb that is not loaded gives a card without texts, never an error", () => {
  const c = caseOf("ex1");
  const card = instrumentTips(c.input, c.ctx, {});
  assert.equal(card.vehicle, null);
  assert.deepEqual(card.tips, []);
  assert.deepEqual(card.more, []);
  assert.equal(card.steps, null, "the steps are the file's text");
  assert.equal(card.leverage.answer, "NU_E_NEVOIE");
});

// ---- Azi ---------------------------------------------------------------------------------------

const CODES = { "CUMPĂRĂ": "B", "AȘTEAPTĂ": "W", VINDE: "S", "FĂRĂ ANALIZĂ": "N" };
/** [top, row] of Azi for an Input. */
function topRow(i) {
  const top = {
    s: i.symbol, n: i.name, c: i.cls, cur: i.cur, l: i.last, v: CODES[i.verdict], cf: i.confidence === "ridicată" ? "R" : "M", ap: i.atr_pct, rr: i.plan?.rr1,
    plan: i.plan ? { e: i.plan.entry, ea: i.plan.entry_alt, s: i.plan.stop, t1: i.plan.t1, t2: i.plan.t2 } : null, flags: i.flags,
    ed: i.earnings?.date ?? null, ek: i.earnings?.checked ?? false,
  };
  return [top, { s: i.symbol, c: i.cls, cur: i.cur, l: i.last, x: i.exchange, tr: i.tradable, lq: i.liquid, v: top.v }];
}
function aziOf(id, edit) {
  const c = caseOf(id);
  if (edit) edit(c);
  const [top, row] = topRow(c.input);
  return { c, top, row, line: sizeLineData(top, row, c.ctx, kb), tip: ideaTip(top, row, c.ctx, kb) };
}

test("sizeLineData: one recommended quantity, with its risk, for a real instrument", () => {
  const { line, tip } = aziOf("ex1");
  assert.equal(line.verb, "buy");
  assert.equal(line.text_ro, "Cumperi ~1,34 acțiuni (risc 9,96 €)");
  assert.equal(line.icon, "pozitii");
  assert.equal(line.note_ro, null);
  assert.equal(tip.id, "valuta_subcont");
  assert.equal(tip.text_ro, "Din subcontul în USD");
  assert.equal(tip.severity, "info");
});

test("sizeLineData: limited by the free cash or halved before a report, the muted note says why", () => {
  assert.equal(aziOf("ex10").line.note_ro, " · limitat de banii liberi");
  assert.equal(aziOf("ex10").line.text_ro, "Cumperi ~1,5 acțiuni (risc 8,98 €)");
  const half = aziOf("ex6b");
  assert.equal(half.line.text_ro, "Cumperi ~0,24 acțiuni (risc 4,82 €)");
  assert.equal(half.line.note_ro, " · jumătate: rezultate financiare");
});

test("sizeLineData: crypto and BVB are theoretical, context is context, PERICOL halves and warns", () => {
  const eth = aziOf("ex2");
  assert.equal(eth.line.verb, "theoretical");
  assert.equal(eth.line.text_ro, "La XTB e doar CFD: sari peste (mărime teoretică ~0,0667 unități)");
  assert.equal(eth.line.icon, "warning");
  assert.equal(eth.tip, null);
  const tlv = aziOf("ex3");
  assert.equal(tlv.line.verb, "theoretical");
  assert.equal(tlv.line.text_ro, "Nu se poate la XTB (BVB): mărime teoretică ~33 de acțiuni");
  assert.equal(tlv.tip, null);
  const idx = aziOf("ex4");
  assert.equal(idx.line.verb, "context");
  assert.equal(idx.line.text_ro, "Doar pentru context: nu se cumpără direct");
  assert.equal(idx.tip, null);
  const danger = aziOf("ex1", (c) => { c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; });
  assert.equal(danger.line.text_ro, "Azi mai bine aștepți. Dacă totuși cumperi: ~0,67 acțiuni (risc 4,98 €, jumătate din mărime).");
  assert.equal(danger.line.icon, "warning");
  const tiny = aziOf("ex1", (c) => { c.ctx.settings = { ...c.ctx.settings, account: 5 }; });
  assert.equal(tiny.line.verb, "tiny");
  assert.equal(tiny.line.text_ro, "Cu riscul tău, cantitatea ar fi sub 0,01 acțiuni: prea mică pentru acest instrument.");
  const none = aziOf("ex1", (c) => { c.ctx.positions = [vw({ qty: 8 })]; });
  assert.equal(none.line.verb, "nofree");
  assert.equal(none.line.text_ro, "Banii liberi nu ajung nici pentru 0,01 acțiuni: sari peste.");
  assert.equal(none.tip, null, "no „cumperi mai puțin” (the leverage line) under „sari peste”");
  assert.equal(tiny.tip, null, "nor a tip about buying under „prea mică”");
  const noFx = aziOf("ex1", (c) => { c.ctx.latest = { ...c.ctx.latest, fx: { EUR: 1 } }; });
  assert.equal(noFx.line, null, "no rate, no size");
});

test("ideaTip: the first line that applies, never a link, and none for crypto, BVB or a context row", () => {
  // rezultate first, unless the card already shows the earnings chip
  const report = aziOf("ex1", (c) => { c.input.earnings = { date: dayPlus(20), checked: true }; });
  assert.equal(report.tip.id, "rezultate");
  assert.equal(report.tip.text_ro, "Rezultate financiare în 20 de zile: ideal intri după raport");
  assert.equal(report.tip.severity, "atenție");
  assert.notEqual(aziOf("ex6b").tip.id, "rezultate", "the earnings chip is on the card");
  // macro
  const macro = aziOf("ex1", (c) => { c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }] }; });
  assert.equal(macro.tip.id, "macro");
  assert.equal(macro.tip.text_ro, "Anunț economic important în curând: nu intra chiar înainte");
  assert.notEqual(aziOf("ex1", (c) => { c.input.flags = ["macro"]; c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }] }; }).tip.id, "macro");
  // the leverage line when the right size does not fit
  const wide = aziOf("ex10b");
  assert.equal(wide.tip.id, "levier");
  assert.equal(wide.tip.text_ro, "Nu încape tot: cumperi mai puțin");
  // then conversion, tax, fraction, sub-account, opening
  const gbp = aziOf("ex8", (c) => { c.input = { ...c.input, symbol: "SHEL.L", name: "Shell", cur: "GBp", exchange: "LSE", plan: SHEL.plan, last: 2650, atr: 78 }; });
  assert.equal(gbp.tip.id, "valuta_conversie");
  assert.equal(gbp.tip.text_ro, "Conversie ~1% dus-întors");
  assert.equal(aziOf("ex8", (c) => { c.input = { ...MC, atr: 10.4766 }; }).tip.id, "taxa_cumparare");
  assert.equal(aziOf("ex8").tip.id, "fractiuni");
  assert.equal(aziOf("ex8").tip.text_ro, "Fracțiune de acțiune: minimul îl vezi în xStation");
  const open = aziOf("ex8", (c) => { c.input.cur = "EUR"; c.input.plan = { ...c.input.plan, entry: 20, stop: 18, t1: 24, entry_alt: null }; c.input.last = 20; });
  assert.equal(open.tip.id, "deschidere");
  assert.equal(open.tip.text_ro, "Nu cumpăra «la piață» înainte de 10:30");
  for (const id of ["ex1", "ex6b", "ex8", "ex10b"]) {
    const t = aziOf(id).tip;
    assert.ok(t && !/href|http/i.test(t.text_ro), id);
  }
  assert.equal(aziOf("ex5a").tip, null, "not a buy");
});

test("ideaTip and sizeLineData: a row without a plan, a stop or a quantity says nothing wrong", () => {
  const noPlan = aziOf("ex1", (c) => { c.input.plan = null; });
  assert.equal(noPlan.line, null);
  assert.equal(noPlan.tip, null);
  assert.equal(sizeLineData(null, null, caseOf("ex1").ctx, kb), null);
  assert.equal(ideaTip(undefined, undefined, caseOf("ex1").ctx, kb), null);
});

// ---- „Copiază pentru Claude” --------------------------------------------------------------------

test("promptLines: ex1 gives the five lines of spec §5.6, with the currency on every price", () => {
  const c = caseOf("ex1");
  assert.deepEqual(promptLines(instrumentTips(instJson(c.input), c.ctx, kb), c.ctx, kb), [
    "- Instrument: acțiunea reală NVDA.US, fără levier, din subcontul în USD.",
    "- Levier: nu am nevoie. Poziția corectă, ~170,12 € (17% din cont), încape în banii liberi; la stop aș pierde ~9,96 € cu sau fără levier.",
    "- Cât aș cumpăra: ~1,34 acțiuni.",
    "- Ordine: după 17:00 (ora României), Buy Limit la 138,00 USD, valabil doar azi; imediat după execuție, Sell Stop la 129,92 USD pe toată cantitatea.",
    "- Setările mele: CFD-uri oprite, fără levier, subconturi EUR și USD.",
  ]);
});

test("promptLines: the settings, the earnings order, the retest price, the unknown open time and the Atenție lines", () => {
  const lines = (id, edit) => {
    const c = caseOf(id);
    if (edit) edit(c);
    return promptLines(instrumentTips(instJson(c.input), c.ctx, c.kb), c.ctx, c.kb);
  };
  assert.equal(lines("ex1", (c) => { c.ctx.settings = F.settingsOpt; }).at(-1),
    "- Setările mele: CFD-uri pornite (doar când trec verificările aplicației), expunere de cel mult 1,5 ori contul, subconturi EUR și USD.");
  assert.equal(lines("ex1", (c) => { c.ctx.settings = { ...F.settings0, cfd_ok: true, max_lev: 1 }; }).at(-1),
    "- Setările mele: CFD-uri pornite (doar când trec verificările aplicației), fără levier, subconturi EUR și USD.");
  assert.equal(lines("ex1", (c) => { c.ctx.settings = { ...F.settings0, acc_ccys: ["EUR", "USD", "GBP"] }; }).at(-1),
    "- Setările mele: CFD-uri oprite, fără levier, subconturi EUR, USD și GBP.");
  const six = lines("ex6b");
  assert.equal(six[2], "- Cât aș cumpăra: ~0,24 acțiuni (jumătate, din cauza rezultatelor financiare).");
  assert.equal(six[3], "- Ordine: ideal după raport; dacă intri înainte, după 17:00 (ora României), cel mult ~0,24 acțiuni (jumătate), Buy Limit la 410,00 USD, valabil doar azi; imediat după execuție, Sell Stop la 388,15 USD pe toată cantitatea.");
  assert.ok(lines("ex8")[3].includes("Buy Limit la 372,00 EUR (sau la 356,87 EUR, dacă aștepți retestarea)"), lines("ex8")[3]);
  assert.ok(lines("ex1", (c) => { c.input.exchange = "NOWHERE"; })[3].startsWith("- Ordine: după prima jumătate de oră de la deschidere, Buy Limit"));
  const warn = lines("ex1", (c) => { c.input.earnings = { date: dayPlus(3), checked: true }; });
  assert.ok(warn.some((l) => l.startsWith("- Atenție: Rezultate financiare în 3 zile. ")), warn.join("\n"));
  const many = lines("ex1", (c) => { c.input.earnings = { date: dayPlus(3), checked: true }; c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }] }; });
  assert.ok(many.filter((l) => l.startsWith("- Atenție:")).length <= 3);
  assert.equal(many.filter((l) => l.startsWith("- Atenție:")).length, 3);
  const eth = lines("ex2");
  assert.ok(eth[0].startsWith("- Instrument: La XTB, crypto e doar CFD. Nu cumperi monede reale"), eth[0]);
  assert.ok(eth[1].startsWith("- Levier: nu. La XTB nu există crypto fără levier"), eth[1]);
  assert.ok(!eth.some((l) => l.startsWith("- Cât aș cumpăra") || l.startsWith("- Ordine")), "no purchase for crypto");
  assert.equal(lines("ex5a")[1], "- Levier: Verdictul e VINDE: nu cumperi și nu deschizi short.");
  assert.deepEqual(promptLines(null, caseOf("ex1").ctx, kb), []);
  assert.deepEqual(promptLines({}, caseOf("ex1").ctx, kb), []);
});

// ---- Pozițiile mele ------------------------------------------------------------------------------

const LATEST0 = { ...F.latest, fx: F.fx };
const dateMinus = (n) => new Date(Date.parse("2026-12-08T12:00:00Z") - n * 86400000).toISOString().slice(0, 10);
/** An instrument JSON for a held position: pozitii.posInfo reads class, currency, last, ATR, bars, zones and the advice. */
const posInst = (o) => ({
  symbol: o.symbol, class: o.cls ?? "stock_us", currency: o.cur ?? "USD", last: o.last, atr: Object.hasOwn(o, "atr") ? o.atr : 4,
  bars: { t: [1764806400], c: [o.last] }, levels: { zones: [] },
  advice: { verdict: o.verdict ?? "CUMPĂRĂ", confidence: o.confidence ?? "ridicată", risk_flags: (o.flags ?? []).map((code) => ({ code, text_ro: code })) },
  earnings_date: o.ed ?? null, earnings_checked: false,
});
const posInfoOf = (p, o, settings = F.settings0) => posInfo(p, LATEST0, posInst({ symbol: p.symbol, ...o }), settings);
const posCtx = (p, settings = F.settings0, over = {}) => ({ settings, positions: [p], latest: LATEST0, now: NOW, ...over });
/** positionTips of a held position `p` whose instrument is described by `o`. */
const posTips = (p, o, settings = F.settings0, over = {}) => positionTips(posInfoOf(p, o, settings), posCtx(p, settings, over), kb);
const nvdaPos = (patch = {}) => ({ symbol: "NVDA", entry: 130, qty: 10, stop: 120, t1: 150, date: "2026-11-02", ...patch });

test("positionTips: IA PROFIT PARȚIAL shrinks the Sell Stop before it sells half, and never lowers a raised stop", () => {
  const low = posTips(nvdaPos(), { last: 151 });
  assert.deepEqual(ids(low), ["poz_partial"]);
  assert.equal(low[0].variant, "real_low");
  assert.equal(low[0].title_ro, "La XTB: vinde jumătate");
  assert.equal(low[0].text_ro, "Întâi micșorează Sell Stop-ul la 5 acțiuni și mută-l la $130,00, apoi vinde 5 acțiuni. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai.");
  const raised = posTips(nvdaPos({ stop: 135 }), { last: 151 });
  assert.equal(raised[0].variant, "real_raised");
  assert.equal(raised[0].text_ro, "Întâi micșorează Sell Stop-ul la 5 acțiuni, lăsat la $135,00, apoi vinde 5 acțiuni. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai.");
  assert.equal(posTips(nvdaPos({ stop: 130 }), { last: 151 })[0].variant, "real_raised", "130 is not below the entry");
  const cfd = posTips(nvdaPos({ vehicle: "cfd" }), { last: 151 });
  assert.equal(cfd[0].variant, "cfd");
  assert.equal(cfd[0].text_ro, "Închizi parțial 5 acțiuni din volum și muți stop-loss-ul poziției la $130,00.");
  assert.ok(ids(cfd).includes("poz_marja"), "a stock CFD can be closed by the broker");
  const bvb = posTips({ symbol: "TLV.RO", entry: 36.5, qty: 33, stop: 35, t1: 38, date: "2026-11-20" }, { cls: "stock_ro", cur: "RON", last: 39, atr: 0.8 });
  assert.equal(bvb[0].variant, "bvb");
  assert.equal(bvb[0].text_ro, "La brokerul tău, vinde 16 acțiuni și mută ordinul stop pentru rest la 36,50 lei.");
});

test("positionTips: IEȘI is the one row, with the cancel step before the sale", () => {
  const out = posTips(nvdaPos({ stop: 140 }), { last: 138 });
  assert.deepEqual(ids(out), ["poz_iesi"]);
  const t = out[0].text_ro;
  assert.ok(t.indexOf("Dacă Sell Stop-ul s-a executat deja") < t.indexOf("Altfel anulează întâi Sell Stop-ul"), t);
  assert.ok(t.indexOf("Altfel anulează întâi Sell Stop-ul") < t.indexOf("apoi vinde toată cantitatea (10 acțiuni)"), t);
  assert.equal(out[0].title_ro, "La XTB: vinde toată poziția");
  // the other rows are suppressed under IEȘI, even a missing stop or a report
  const noStop = posTips(nvdaPos({ stop: null }), { last: 120 });
  assert.deepEqual(ids(noStop), ["poz_iesi"]);
  const bvb = posTips({ symbol: "TLV.RO", entry: 36.5, qty: 33, stop: 35, date: "2026-11-20" }, { cls: "stock_ro", cur: "RON", last: 34, atr: 0.8 });
  assert.equal(bvb[0].variant, "bvb");
  assert.ok(bvb[0].text_ro.startsWith("La brokerul tău"), bvb[0].text_ro);
  assert.ok(bvb[0].text_ro.includes("(33 de acțiuni)"));
  const crypto = posTips({ symbol: "ETH-USD", entry: 1469, qty: 0.0667, stop: 1400, date: "2026-11-28" }, { cls: "crypto", last: 1390, atr: 100 });
  assert.equal(crypto[0].variant, "cfd");
  assert.equal(crypto[0].text_ro, "În xStation închizi poziția CFD; stop-loss-ul și take-profit-ul atașate dispar odată cu ea.");
});

test("positionTips: every sell how-to cancels or shrinks the Sell Stop before it sells", () => {
  const rows = [
    ...posTips(nvdaPos({ stop: 140 }), { last: 138 }), ...posTips(nvdaPos(), { last: 151 }), ...posTips(nvdaPos({ stop: 135 }), { last: 151 }),
    ...posTips({ symbol: "TLV.RO", entry: 36.5, qty: 33, stop: 35, date: "2026-11-20" }, { cls: "stock_ro", cur: "RON", last: 34, atr: 0.8 }),
  ];
  let checked = 0;
  for (const t of rows) {
    const first = Math.min(...["micșorează", "anulează"].map((w) => t.text_ro.indexOf(w)).filter((k) => k >= 0));
    if (first === Infinity) continue;
    assert.ok(first < t.text_ro.indexOf("vinde"), t.text_ro);
    checked += 1;
  }
  assert.equal(checked, 4);
});

test("positionTips: MUTĂ STOP-UL tells where to move the stop, by vehicle, and says there is no trailing stop on shares", () => {
  const info = (p, o) => posTips(p, o);
  // NVDA 130 -> 140, ATR 4, stop 120: a higher stop is suggested
  const real = info(nvdaPos({ t1: null }), { last: 140 });
  assert.equal(real[0].id, "poz_muta_stop");
  assert.equal(real[0].variant, "real");
  assert.match(real[0].text_ro, /^Modifici Sell Stop-ul existent în xStation, la \$\d+,\d\d; nu există trailing automat\.$/);
  assert.equal(info(nvdaPos({ t1: null, vehicle: "cfd" }), { last: 140 })[0].variant, "cfd_stock");
  assert.ok(info(nvdaPos({ t1: null, vehicle: "cfd" }), { last: 140 })[0].text_ro.endsWith("pe CFD-urile pe acțiuni nu există trailing stop."));
  const eth = info({ symbol: "ETH-USD", entry: 1400, qty: 0.1, stop: 1300, date: "2026-11-28" }, { cls: "crypto", last: 1600, atr: 60 });
  assert.equal(eth[0].variant, "cfd_crypto");
  assert.ok(eth[0].text_ro.includes("pe CFD-urile crypto poți folosi și trailing stop"));
  const bvb = info({ symbol: "TLV.RO", entry: 30, qty: 33, stop: 28, date: "2026-11-20" }, { cls: "stock_ro", cur: "RON", last: 40, atr: 0.8 });
  assert.equal(bvb[0].variant, "bvb");
  assert.match(bvb[0].text_ro, /^La brokerul tău, muți ordinul stop la \d+,\d\d lei\.$/);
});

test("positionTips: a position without a stop gets one, only when the default stop is below the price", () => {
  const out = posTips(nvdaPos({ stop: null, t1: null, entry: 130 }), { last: 140, atr: 4 });
  assert.deepEqual(ids(out), ["poz_muta_stop", "poz_pune_stop"], "the advice moves the stop, and the missing stop comes next");
  const pune = out.find((t) => t.id === "poz_pune_stop");
  assert.equal(pune.severity, "avertisment");
  assert.equal(pune.title_ro, "Pune stop-ul în xStation");
  assert.equal(pune.text_ro, "În xStation: Sell Stop la $122,00, pe toată cantitatea, apoi salvează-l aici.");
  assert.equal(posTips(nvdaPos({ stop: null, t1: null, vehicle: "cfd" }), { last: 140, atr: 4 }).find((t) => t.id === "poz_pune_stop").text_ro,
    "Pune stop-loss pe poziția CFD la $122,00, apoi salvează-l aici.");
  assert.ok(!ids(posTips(nvdaPos({ stop: null, t1: null }), { last: 140, atr: null })).includes("poz_pune_stop"), "no ATR, no stop to suggest");
  assert.ok(!ids(posTips(nvdaPos({ stop: 120, t1: null }), { last: 140, atr: 4 })).includes("poz_pune_stop"), "a stop is saved");
});

test("positionTips: a held CFD costs every night, with the amount so far", () => {
  const eth = posTips({ symbol: "ETH-USD", entry: 1469, qty: 0.0667, date: "2026-11-28", stop: 1306.17 }, { cls: "crypto", last: 1500, atr: 100 });
  assert.deepEqual(ids(eth), ["poz_cost_noapte"]);
  assert.equal(eth[0].title_ro, "Cost de ținere: ~0,89 €");
  assert.ok(eth[0].text_ro.includes("~0,09 €"), eth[0].text_ro);
  assert.equal(eth[0].text_ro, "Până acum, finanțarea a costat ~0,89 €; fiecare noapte costă ~0,09 €. Cu cât ții mai mult, cu atât costul mănâncă din rezultat.");
  assert.ok(!ids(eth).includes("poz_marja"), "crypto is a 1:2 CFD with no margin tip");
  const stock = posTips(nvdaPos({ t1: null, vehicle: "cfd", stop: 100, date: "2026-11-28" }), { last: 125, atr: 12 });
  assert.ok(ids(stock).includes("poz_marja") || ids(stock).includes("poz_cost_noapte"));
  assert.ok(stock.some((t) => t.id === "poz_marja"), "a stock CFD: the margin tip first");
  assert.equal(stock.find((t) => t.id === "poz_marja").title_ro, "Marja: XTB poate închide singur");
});

test("positionTips: no averaging down, the sale conversion, the report before a position, and the one-year tax", () => {
  assert.deepEqual(ids(posTips(nvdaPos({ t1: null, stop: 100 }), { last: 125, atr: 12 })), ["poz_fara_medie"], "in loss and holding");
  assert.deepEqual(ids(posTips(nvdaPos({ t1: null, stop: 100 }), { last: 135, atr: 12 })), [], "in profit and holding: nothing to add");
  const ron = { ...F.settings0, acc_ccys: ["EUR"] };
  const valuta = posTips(nvdaPos({ t1: null, stop: 80, entry: 90 }), { last: 100, atr: 12 }, ron);
  assert.deepEqual(ids(valuta), ["poz_valuta"]);
  assert.equal(valuta[0].text_ro, "Contul nu are USD, așa că XTB schimbă din nou banii la vânzare (~4,60 €).");
  const report = posTips(nvdaPos({ t1: null, stop: 80, entry: 90 }), { last: 100, atr: 12, flags: ["earnings"], ed: dayPlus(5) });
  assert.equal(report[0].id, "rezultate");
  assert.equal(report[0].variant, "held");
  assert.equal(report[0].text_ro, "Înainte de raport (13 dec), ia în calcul să vinzi jumătate (5 acțiuni); dacă păstrezi tot, prețul poate sări peste stop.");
  const tax = (days, last = 110) => posTips({ symbol: "AAA", entry: 100, qty: 3, stop: 95, t1: null, date: dateMinus(days) }, { last, atr: 8 });
  assert.deepEqual(ids(tax(334)), []);
  assert.deepEqual(ids(tax(335)), ["impozit_un_an"]);
  assert.equal(tax(335)[0].text_ro, "Peste 30 de zile împlinești un an cu poziția: XTB reține atunci 3% din câștig în loc de 6%. Nu păstra însă poziția doar pentru asta, dacă planul spune să ieși.");
  assert.deepEqual(ids(tax(364)), ["impozit_un_an"]);
  assert.ok(tax(364)[0].text_ro.startsWith("Peste 1 zi împlinești"), tax(364)[0].text_ro);
  assert.deepEqual(ids(tax(365)), []);
  assert.ok(!ids(tax(350, 98)).includes("impozit_un_an"), "only in profit");
});

test("positionTips: at most 2 rows, the action's how-to first, and nothing without advice", () => {
  const many = posTips(nvdaPos({ stop: null, vehicle: "cfd", t1: null }), { last: 140, atr: 4, flags: ["earnings"], ed: dayPlus(5) });
  assert.equal(many.length, 2);
  assert.equal(many[0].id, "poz_muta_stop", "the action first");
  assert.equal(many[1].id, "poz_pune_stop", "then the first of the others");
  assert.deepEqual(positionTips({ p: nvdaPos(), adv: null }, posCtx(nvdaPos()), kb), []);
  assert.deepEqual(positionTips(null, posCtx(nvdaPos()), kb), []);
  assert.deepEqual(positionTips({ p: nvdaPos(), adv: { action: "PĂSTREAZĂ" } }, posCtx(nvdaPos()), {}), [], "no knowledge base, no rows");
});

test("positionTips: a quantity is halved to the step of its class, the rest is what is left", () => {
  const partial = (qty, o) => posTips(nvdaPos({ qty }), { last: 151, ...o }).find((t) => t.id === "poz_partial").text_ro;
  assert.ok(partial(1.34).includes("la 0,67 acțiuni și mută-l la $130,00, apoi vinde 0,67 acțiuni"), partial(1.34));
  assert.ok(partial(0.49).includes("la 0,25 acțiuni și mută-l la $130,00, apoi vinde 0,24 acțiuni"), partial(0.49));
  assert.ok(partial(0.01).includes("apoi vinde 0,01 acțiuni"), "below two steps the whole quantity is sold");
  assert.ok(partial(1).includes("la 0,5 acțiuni") && partial(1).includes("apoi vinde 0,5 acțiuni"), partial(1));
  assert.ok(partial(25).includes("la 12,5 acțiuni") && partial(25).includes("apoi vinde 12,5 acțiuni"), partial(25));
  const bvb = posTips({ symbol: "TLV.RO", entry: 36.5, qty: 33, stop: 35, t1: 38, date: "2026-11-20" }, { cls: "stock_ro", cur: "RON", last: 39, atr: 0.8 });
  assert.ok(bvb[0].text_ro.includes("vinde 16 acțiuni"), "33 whole shares: 16 sold, 17 kept");
  const crypto = posTips({ symbol: "ETH-USD", entry: 1400, qty: 0.0667, stop: 1300, t1: 1450, date: "2026-11-28" }, { cls: "crypto", last: 1500, atr: 60 });
  assert.equal(crypto[0].text_ro, "Închizi parțial 0,0333 unități din volum și muți stop-loss-ul poziției la $1.400,00.");
});

test("positionsSummary: the open risk of the positions with a stop, and how many have none", () => {
  const vwce = (patch) => ({ id: "v", symbol: "VWCE.DE", entry: 150, qty: 4, stop: 147.5, date: "2026-11-20", ...patch });
  const info = (p) => posInfoOf(p, { cls: "etf", cur: "EUR", last: 150, atr: 3 });
  const sum = (ps) => positionsSummary(ps.map(info), posCtx(ps[0]), kb);
  assert.deepEqual(sum([vwce({})]), { tone: "flat", text_ro: "Risc total deschis: ~1% din cont" });
  assert.deepEqual(sum([vwce({ stop: 139.5 })]), { tone: "warn", text_ro: "Risc total deschis: ~4,2% din cont" });
  assert.deepEqual(sum([vwce({ stop: 137 })]), { tone: "down", text_ro: "Risc total deschis: ~5,2% din cont" });
  assert.deepEqual(sum([vwce({}), vwce({ id: "w", stop: null })]), { tone: "down", text_ro: "Risc total deschis: ~1% din cont · Poziții fără stop: 1" });
  assert.deepEqual(sum([vwce({ stop: null })]), { tone: "down", text_ro: "Poziții fără stop: 1" }, "no stop at all: no total to show");
  assert.equal(positionsSummary([], posCtx(vwce({})), kb), null);
  assert.equal(positionsSummary(null, posCtx(vwce({})), kb), null);
  assert.equal(positionsSummary([info(vwce({}))], posCtx(vwce({})), {}), null, "no knowledge base");
});

// ---- copy rules, coverage and no repetition -----------------------------------------------------------

const ui = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/ui.json", import.meta.url), "utf8"));
const BANNED = /câștig sigur|profit garantat|fără risc|sigur crește|avantaj|vei câștiga|câștigi ~/i;

/**
 * Every tip, step and prompt line the catalogue can write, from the fixture instruments, with `qty` units on every size and position
 * and `n` positions without a stop or opened this week (the file's ritm threshold is lowered so that n = 1 and 2 show too).
 */
function corpus(qty, n) {
  const K = merged(kb, { thresholds: { pace_tip_entries: 1 } });
  const out = [];
  const add = (label, x) => {
    for (const t of [x].flat()) if (t && typeof t === "object") out.push({ label, ...t });
  };
  const fake = (c) => ({ ...recommendedSize(c.input, c.ctx, K), qty, half_qty: qty, ideal_qty: qty, value: qty * 100, rec_loss: qty * 9, risk_acc: 10 });
  const scene = (id, edit) => {
    const c = caseOf(id);
    if (edit) edit(c);
    c.kb = K;
    return c;
  };
  const card = (c) => {
    const r = instrumentTips(instJson(c.input), c.ctx, K);
    add("card", [r.vehicle, r.short, ...r.pinned, ...r.tips, ...r.more, r.steps?.note, ...(r.portfolio?.items ?? [])]);
    for (const step of r.steps?.steps_ro ?? []) add("step", { id: "step", text_ro: step });
    for (const line of promptLines(r, c.ctx, K)) add("prompt", { id: "prompt", text_ro: line });
    return r;
  };
  const direct = (c) => {
    const size = fake(c);
    const r = orderSteps(c.input, size, c.ctx, K);
    add("direct", [r?.note, ...timingTips(c.input, size, c.ctx, K), ...currencyTips(c.input, size, c.ctx, K), fractionalTip(c.input, size, K), ...taxTips(c.input, size, c.ctx, K), ...(portfolioRow(c.input, size, c.ctx, K)?.items ?? [])]);
    for (const step of r?.steps_ro ?? []) add("step", { id: "step", text_ro: step });
  };
  const near = (c) => { c.input.earnings = { date: dayPlus(3), checked: true }; };
  const far = (c) => { c.input.earnings = { date: dayPlus(20), checked: true }; };
  const pericol = (c) => { c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; };
  const usd = [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "USD", impact: 3 }];
  for (const id of ["ex1", "ex2", "ex3", "ex4", "ex5a", "ex5b", "ex6b", "ex8", "ex10b"]) {
    card(scene(id));
    direct(scene(id));
  }
  for (const edit of [near, far, pericol, (c) => { c.ctx.live = { ...F.live, calendar: usd }; }, (c) => { c.ctx.positions = [nvdaHeld]; near(c); },
    (c) => { c.input.flags = ["macro"]; }, (c) => { c.input.exchange = "NOWHERE"; near(c); },
    (c) => { c.ctx.live = { ...F.live, updated_at: "2026-12-08T08:50:00Z" }; c.ctx.settings = { ...c.ctx.settings, alerts: { telegram: true, types: ["target"] } }; }]) {
    card(scene("ex1", edit));
    direct(scene("ex1", edit));
  }
  for (const edit of [(c) => { c.input.flags = ["macro"]; }, (c) => { c.ctx.live = { ...F.live, calendar: [{ id: "x", t: "2026-12-08T13:30:00Z", cur: "EUR", impact: 3 }] }; }]) {
    card(scene("ex8", edit));
    direct(scene("ex8", edit));
  }
  card(scene("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; c.input.zones = [{ lo: 150, hi: 152, kind: "R", touches: 3 }]; c.ctx.positions = [nvdaHeld]; }));
  card(scene("ex1", (c) => { c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; }));
  for (const patch of [{ symbol: "CSPX.L", cls: "etf", exchange: "LSE" }, { symbol: "4GLD.DE", cls: "etf", exchange: "XETRA", cur: "EUR" }, { symbol: "CRUD.L", cls: "etf", exchange: "LSE" },
    { symbol: "IWDA.AS", cls: "etf", exchange: "AMS", cur: "EUR" }, { symbol: "^TNX", cls: "index", tradable: false }, { symbol: "^VIX", cls: "index", tradable: false },
    { symbol: "EURUSD=X", cls: "forex", tradable: false }, { symbol: "BZ=F", cls: "commodity", tradable: false }]) {
    card(scene("ex1", (c) => { c.input = { ...c.input, ...patch }; c.input.verdict = "AȘTEAPTĂ"; c.input.plan = null; }));
  }
  for (const input of [SHEL, MC]) {
    const c = scene("ex8", (x) => { x.input = input; });
    card(c);
    direct(c);
  }
  // the held short, in each variant
  for (const [confidence, edit] of [["medie"], ["scăzută"], ["scăzută", (c) => { c.ctx.positions = [{ ...c.ctx.positions[0], entry: 100, stop: 90, t1: 120 }]; }]]) {
    const c = scene("ex5a", (x) => { x.input.confidence = confidence; if (edit) edit(x); });
    add("short", shortAdvice(c.input, c.ctx, K));
  }
  // the portfolio: n positions without a stop, n entries this week, risk, overlap, a duplicate and a stale account
  const nvda = (patch) => ({ id: "n", symbol: "NVDA", entry: 130, qty: 1, stop: 120, date: "2026-11-02", ...patch });
  for (const positions of [
    Array.from({ length: n }, (_, k) => vw({ id: `s${k}`, qty: 1, stop: null })), Array.from({ length: n }, (_, k) => vw({ id: `e${k}`, qty: 1, date: dayMinus(k % 6) })),
    [vw({ stop: 142.24 })], [vw({ stop: 139.74 })], [vw({ stop: 145 })], [nvda({})], [vw({ qty: 8 })],
  ]) {
    const c = scene("ex1", (x) => { x.ctx.positions = positions; x.input.bars = barsFrom(A); x.ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", bars: barsFrom(A) }]]); });
    direct(c);
  }
  // positions: one per row of §2.13, in each vehicle, with `qty` units
  // Bucharest shares are whole: 0,52 units is 1 share there
  const held = (p, o, settings) => add("position", posTips({ ...p, qty: o.cls === "stock_ro" ? Math.max(1, Math.round(qty)) : qty }, o, settings));
  const eth = { symbol: "ETH-USD", entry: 1469, stop: 1306.17, date: "2026-11-28" };
  const tlv = { symbol: "TLV.RO", entry: 36.5, stop: 35, date: "2026-11-20" };
  const bvb = { cls: "stock_ro", cur: "RON", atr: 0.8 };
  held(nvdaPos({ stop: 140 }), { last: 138 });
  held(nvdaPos(), { last: 151 });
  held(nvdaPos({ stop: 135 }), { last: 151 });
  held(nvdaPos({ vehicle: "cfd" }), { last: 151 });
  held({ ...tlv, t1: 38 }, { ...bvb, last: 39 });
  held({ ...tlv }, { ...bvb, last: 34 });
  held({ ...eth, vehicle: "cfd" }, { cls: "crypto", last: 1300, atr: 100 });
  held({ ...eth, t1: 1450 }, { cls: "crypto", last: 1500, atr: 60 });
  held({ ...eth }, { cls: "crypto", last: 1500, atr: 100 });
  held({ ...eth, entry: 1400, stop: 1300 }, { cls: "crypto", last: 1600, atr: 60 });
  held(nvdaPos({ t1: null }), { last: 140 });
  held(nvdaPos({ t1: null, vehicle: "cfd", stop: 100, date: "2026-11-28" }), { last: 125, atr: 12 });
  held(nvdaPos({ t1: null, vehicle: "cfd" }), { last: 140 });
  held({ ...tlv, entry: 30, stop: 28 }, { ...bvb, last: 40 });
  held(nvdaPos({ stop: null, t1: null }), { last: 140 });
  held(nvdaPos({ stop: null, t1: null, vehicle: "cfd" }), { last: 140 });
  held({ ...tlv, stop: null }, { ...bvb, last: 40 });
  held(nvdaPos({ t1: null, stop: 100 }), { last: 125, atr: 12 });
  held(nvdaPos({ t1: null, stop: 80, entry: 90 }), { last: 100, atr: 12 }, { ...F.settings0, acc_ccys: ["EUR"] });
  held(nvdaPos({ t1: null, stop: 80, entry: 90 }), { last: 100, atr: 12, flags: ["earnings"], ed: dayPlus(5) });
  held({ symbol: "AAA", entry: 100, stop: 95, t1: null, date: dateMinus(340) }, { last: 110, atr: 8 });
  return out;
}
const dayMinus = (k) => dateMinus(k);

test("copy rules: every tip, step and prompt line keeps them, with 1, 0,52 and 25 units and 1, 2 and 20 positions", () => {
  const seen = new Set();
  const texts = [];
  for (const qty of [1, 0.52, 25]) {
    for (const n of [1, 2, 20]) {
      for (const t of corpus(qty, n)) {
        const label = `${t.label} ${t.id}${t.variant ? `:${t.variant}` : ""} (qty ${qty}, n ${n})`;
        if (t.id && t.id !== "step" && t.id !== "prompt") seen.add(t.id + (t.variant ? `:${t.variant}` : ""));
        for (const field of ["title_ro", "text_ro", "azi_ro", "action_ro"]) {
          const v = t[field];
          if (typeof v !== "string" || !v) continue;
          assert.ok(!/[{}]/.test(v), `${label}: ${field}: ${v}`);
          assert.ok(!BANNED.test(v), `${label}: ${v}`);
          assert.ok(!/\bstopul\b|\bstopuri/i.test(v), `${label}: ${v}`);
          assert.ok(!/NaN|undefined|null|Infinity/.test(v), `${label}: ${v}`);
        }
        if (t.title_ro) assert.ok(t.title_ro.split(/\s+/).length <= 6, `${label}: title of ${t.title_ro.split(/\s+/).length} words: ${t.title_ro}`);
        if (t.text_ro) assert.ok(sentences(t.text_ro).length <= 2 || t.label === "prompt", `${label}: ${t.text_ro}`);
        texts.push(`${t.title_ro ?? ""} | ${t.text_ro ?? ""}`);
        assert.ok(t.label === "prompt" || t.label === "step" || (t.severity && Number.isInteger(t.tier) && Number.isInteger(t.rank)), `${label}: the tip shape`);
      }
    }
  }
  // every id and variant of the file is written somewhere
  const expected = Object.entries(kb.tips).flatMap(([id, t]) => (t.variants ? Object.keys(t.variants).map((v) => `${id}:${v}`) : [id]));
  assert.deepEqual(expected.filter((k) => !seen.has(k)), [], "tips never written by any scenario");
  // agreement of quantities and counts
  const all = texts.join("\n");
  assert.ok(/(?<![\d,.])1 acțiune(?!i)/.test(all), "1 acțiune");
  assert.ok(!/(?<![\d,.])1 acțiuni/.test(all), "never „1 acțiuni”");
  assert.ok(/(?<![\d,.])25 de acțiuni/.test(all), "25 de acțiuni");
  assert.ok(!/(?<![\d,.])25 acțiuni/.test(all), "never „25 acțiuni”");
  assert.ok(/(?<![\d,.])1 poziție nouă/.test(all), "1 poziție nouă");
  assert.ok(!/(?<![\d,.])1 poziții/.test(all));
  assert.ok(/(?<![\d,.])2 poziții noi/.test(all), "2 poziții noi");
  assert.ok(/(?<![\d,.])20 de poziții noi/.test(all), "20 de poziții noi");
  assert.ok(!/(?<![\d,.])20 poziții/.test(all), "never „20 poziții”");
  assert.ok(all.includes("Poziții fără stop salvat: 20"));
});

test("copy rules: the ritm title stays within 6 words for any count, with the file's own form below 20", () => {
  const ritm = (count) => {
    const positions = Array.from({ length: count }, (_, k) => vw({ id: `r${k}`, qty: 1, date: dateMinus(k % 6) }));
    const c = caseOf("ex1");
    c.ctx.positions = positions;
    return portfolioRow(c.input, sizeFor(c), c.ctx, kb).items.find((t) => t.id === "ritm").title_ro;
  };
  assert.equal(ritm(3), "3 poziții noi în 7 zile");
  assert.equal(ritm(19), "19 poziții noi în 7 zile");
  assert.equal(ritm(20), "20 de poziții noi într-o săptămână");
  assert.equal(ritm(25).split(/\s+/).length, 6);
});

test("renderTip: one tip of the file with the caller's values", () => {
  const t = renderTip("valuta_subcont", { ccy: "GBP" }, kb);
  assert.equal(t.title_ro, "Din subcontul în GBP");
  assert.equal(t.severity, "info");
  assert.equal(t.tier, 1);
  assert.equal(t.rank, 70);
  assert.equal(t.lesson, "valuta");
  assert.equal(renderTip("short_detinut", { action: "X" }, kb, "other").text_ro, "Urmează «Pozițiile mele» (X): acolo vezi pașii la XTB. Nu deschide short.");
  assert.equal(renderTip("short_detinut", {}, kb, "nope"), null);
  assert.equal(renderTip("nope", {}, kb), null);
  assert.equal(renderTip("cont_vechi", { account: "1.000,00 €" }, kb).href, "#/setari");
  assert.equal(renderTip("valuta_subcont", {}, {}), null, "no knowledge base");
});

test("no repetition: no tip sentence of a position equals the advice, its explanation or any text of ui.json", () => {
  const cases = JSON.parse(readFileSync(new URL("../../engine/tests/fixtures/position_cases.json", import.meta.url), "utf8"));
  const known = new Set();
  const walk = (x) => {
    if (typeof x === "string") sentences(x).forEach((s) => known.add(s));
    else if (x && typeof x === "object") Object.values(x).forEach(walk);
  };
  walk(ui);
  assert.ok(known.size > 20);
  let rows = 0;
  for (const c of cases) {
    const adv = advisePosition(c.pos, c.inst);
    const explain = adviceExplain(adv, c.pos.entry, c.inst.last, ui.position_actions);
    const mine = new Set([...known, ...sentences(adv.reason_ro), ...sentences(explain ?? "")]);
    for (const t of positionTips(posInfo(c.pos, LATEST0, c.inst, F.settings0), posCtx(c.pos), kb)) {
      rows += 1;
      for (const sentence of sentences(t.text_ro)) assert.ok(!mine.has(sentence), `${c.name}: ${t.id}: ${sentence}`);
    }
  }
  assert.ok(rows >= 5, `${rows} tip rows were compared`);
});

test("the catalogue never throws on odd inputs, whatever is missing", () => {
  const inputs = [null, undefined, {}, [], "x", 5, { plan: 5 }, { verdict: "CUMPĂRĂ", plan: { entry: "a" } }, { verdict: "VINDE", symbol: "X", cls: "stock_us", last: 10, atr: 1 },
    { verdict: "CUMPĂRĂ", cls: "stock_us", cur: "USD", plan: { entry: 10, stop: 9, t1: 12 }, symbol: "X", flags: "nope", earnings: 5 }, { symbol: "X", class: "stock_us", advice: 5 }];
  const ctxs = [undefined, null, {}, { settings: null, positions: "x", latest: 7, live: 3, now: "nope" },
    { settings: { account: "a", alerts: 5 }, positions: [null, 5, { symbol: "X" }, { symbol: "X", qty: "a", date: 5 }], latest: { instruments: "x", fx: 5 } }];
  const kbs = [undefined, null, {}, kb, { ...kb, tips: null, portfolio: 5, steps: { real: 3 } }];
  const sizes = [undefined, null, {}, { qty: "a" }, { qty: 1 }, { qty: 0.5, half_qty: null, value: NaN }];
  let calls = 0;
  for (const i of inputs) {
    for (const c of ctxs) {
      for (const k of kbs) {
        shortAdvice(i, c, k);
        instrumentTips(i, c, k);
        sizeLineData(i, i, c, k);
        ideaTip(i, i, c, k);
        portfolioTodo(c, k);
        positionTips(i, c, k);
        positionsSummary([i, { p: { stop: "a", qty: 1 } }, { p: { stop: 1, qty: 1, entry: 2 }, cur: "USD", last: 3 }], c, k);
        promptLines(i, c, k);
        promptLines({ input: i, vehicle: {}, leverage: {}, size: {}, steps: {}, tips: [{}], pinned: [5] }, c, k);
        for (const s of sizes) {
          orderSteps(i, s, c, k);
          timingTips(i, s, c, k);
          currencyTips(i, s, c, k);
          fractionalTip(i, s, k);
          taxTips(i, s, c, k);
          portfolioRow(i, s, c, k);
          calls += 6;
        }
        calls += 9;
      }
    }
  }
  assert.ok(calls > 10000, `${calls} calls`);
});

// ---- viewCtx: the views' app ctx -> the ctx of this module ------------------------------------------------------------

test("viewCtx: settings, positions, stars, the analysis and the live data of the app ctx, with the clock read once", () => {
  const app = {
    state: { settings: { account: 1000, currency: "EUR", risk_pct: 1 }, positions: [{ id: "p1", symbol: "AMD" }], stars: ["NVDA"] },
    latest: { generated_at: "2026-12-08T17:00:00Z" },
    live: { updated_at: "2026-12-08T09:00:00Z" },
  };
  const before = Date.now();
  const ctx = viewCtx(app);
  assert.deepEqual({ ...ctx, now: null }, {
    settings: app.state.settings, positions: app.state.positions, starred: ["NVDA"], latest: app.latest, live: app.live, now: null,
  });
  assert.ok(ctx.now >= before && ctx.now <= Date.now());
  // extra goes over it: the calculator's account and risk, the files of the held positions, a fixed clock
  const held = new Map([["AMD", null]]);
  const extra = viewCtx(app, { calc: { account: 2000, risk: 2 }, heldInsts: held, now: NOW });
  assert.deepEqual(extra.calc, { account: 2000, risk: 2 });
  assert.equal(extra.heldInsts, held);
  assert.equal(extra.now, NOW);
  // an app ctx with nothing in it still gives the safe shapes
  assert.deepEqual({ ...viewCtx({}), now: null }, { settings: {}, positions: [], starred: [], latest: null, live: null, now: null });
  assert.deepEqual({ ...viewCtx(null), now: null }, { settings: {}, positions: [], starred: [], latest: null, live: null, now: null });
});

// ---- review round 1 (E4 to E7): the money logic ----------------------------------------------------------------------------------------
// Each test names the finding it pins; ex11 is the all-clear base of the gate table, ex6b and ex1 the cases of Azi.

/** A held SIE.DE, the candidate's own symbol in ex11 (the row makes it valuable): last 266, stop 230 -> an open risk of 18 € (1,8%). */
const ownSie = (patch = {}) => (c) => {
  c.ctx.latest = { ...c.ctx.latest, instruments: [...c.ctx.latest.instruments, { s: "SIE.DE", c: "stock_eu", cur: "EUR", l: 266, v: "B" }] };
  c.ctx.positions.push({ id: "p5", symbol: "SIE.DE", entry: 250, qty: 0.5, stop: 230, date: "2026-10-01", ...patch });
};
/** ex11's candidate and its held VWCE.DE move alike (identical bars): the size is halved, "corelatie". */
const alike = (c) => {
  c.input.bars = barsFrom(A);
  c.ctx.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", class: "etf", currency: "EUR", bars: c.input.bars }]]);
};
/** … and 1,5 AMD (zero open risk, uncorrelated) tie up so much cash that not even the half (0,83) is bought: 0,59 fit. */
const alikeAndTight = (c) => {
  alike(c);
  p1Edit({ stop: 150 })(c);
  c.ctx.positions.push({ id: "p2", symbol: "AMD", entry: 175, qty: 1.5, stop: 175, date: "2026-11-01" });
  c.ctx.heldInsts.set("AMD", { symbol: "AMD", class: "stock_us", currency: "USD", bars: barsFrom(B) });
};

test("review 1: a halved size that the free cash buys is „no need”, worded on the half (ex11 next to a look-alike)", () => {
  const r = levOf("ex11", alike);
  assert.equal(r.numbers.half, "corelatie");
  assert.equal(r.numbers.fits, true, "the ideal 1,67 does not fit 400 €, the half 0,83 does");
  assert.equal(r.answer, "NU_E_NEVOIE", "never POATE: the CFD would be for a size nobody buys");
  assert.equal(r.text_ro, "Poziția corectă, ~220,78 € (22% din cont), încape în banii tăi liberi. Un CFD n-ar schimba pierderea la stop (~4,97 €); ar adăuga doar costuri, până la ~0,23 € în 20 de zile de bursă.");
  assert.equal(r.why.rows[0].label_ro, "Încape în banii tăi: 220,78 € din 400,00 € liberi (22% din cont).");
  near(r.numbers.V, 220.78, "V is the half's");
  near(r.numbers.loss, 4.97, "loss is the half's");
  assert.equal(r.numbers.qty, 0.83);
  assert.equal(levOf("ex11").answer, "POATE", "without the look-alike the base stays POATE");
});

test("review 1: POATE with a halved size prices the CFD on the half: calculation, lines and steps state the risk of the position without leverage", () => {
  const r = levOf("ex11", alikeAndTight);
  assert.equal(r.numbers.half, "corelatie");
  assert.equal(r.numbers.fit_qty, 0.59, "the half does not fit either");
  assert.equal(r.answer, "POATE");
  assert.equal(r.text_ro, "Varianta recomandată rămâne fără levier: cumperi cât încape, ~0,59 acțiuni (156,94 €), cu risc ~3,53 €. Regulile aplicației nu exclud aici un CFD, dar el costă ~0,23 € în 20 de zile de bursă și are riscuri în plus.");
  near(r.numbers.ideal_qty, 0.83, "the quantity the CFD is priced on");
  near(r.numbers.V, 220.78, "V");
  assert.equal(r.cfd_ro.lines[1], "La stop, pierderea rămâne ~4,97 €, ca fără levier.");
  assert.equal(r.cfd_ro.lines[2], "Dacă prețul se deschide cu 10% mai jos, pierzi ~22,08 € cu CFD-ul (de 4,4 ori riscul plănuit) și ~15,69 € fără levier.");
  assert.equal(r.cfd_ro.lines[3], "Garanția presupusă: ~44,16 € (50% din valoare; valoarea exactă o vezi în xStation, ⓘ).");
  assert.equal(r.cfd_ro.steps[1], "În xStation alege CFD-ul pe SIE.DE (nu acțiunea reală) și setează volumul la 0,83 acțiuni; verifică în fereastra ordinului că valoarea poziției e ~220,78 €. Dacă nu se potrivește, nu deschide.");
  assert.equal(r.calc_ro[0], "Mărimea corectă: 0,83 acțiuni ≈ 220,78 € (22% din cont)");
  assert.equal(r.calc_ro[1], "Distanța până la stop: 2,3% · pierderea la stop: ~4,97 €, aceeași cu sau fără levier");
  // nothing of the ideal size (1,67 shares, 444,22 €, a loss of 9,99 €) is left in any POATE line
  const all = [r.text_ro, ...r.calc_ro, ...r.cfd_ro.lines, ...r.cfd_ro.steps].join(" ");
  assert.doesNotMatch(all, /1,67|444,22|9,99/);
});

test("review 1: ex6 (a report in 3 days) halves the size, and the half fits 400 €: no need, on the half; with the cash tied up it is NU on the events", () => {
  const free = levOf("ex6");
  assert.equal(free.answer, "NU_E_NEVOIE");
  assert.equal(free.numbers.qty, 1.38);
  assert.match(free.text_ro, /^Poziția corectă, ~276,00 € \(28% din cont\)/);
  const tight = levOf("ex6", tied);
  assert.equal(tight.answer, "NU");
  assert.equal(tight.primary, "events");
});

test("review 1: the theme gate counts a position held in the candidate's own symbol as ρ = 1, adds its risk and names the symbol", () => {
  const r = levOf("ex11", ownSie());
  assert.equal(r.answer, "NU");
  assert.equal(r.primary, "theme");
  assert.deepEqual(r.failing, ["theme"]);
  near(r.numbers.theme_risk, 2.8, "the candidate's 9,99 € and the held 18 €");
  assert.equal(r.first_ro, "Seamănă cu SIE.DE, deja în portofoliul tău: împreună ar risca ~2,8% din cont, peste 2%.");
  // a small held position leaves the theme under 2%, as before
  const small = levOf("ex11", ownSie({ entry: 265, stop: 264 }));
  assert.equal(small.answer, "POATE");
  near(small.numbers.theme_risk, 1.1, "9,99 € and 0,50 €");
  // the held position's own risk unknown: the theme cannot be known
  assert.equal(levOf("ex11", ownSie({ stop: null })).failing.includes("theme"), true);
});

test("review 1: the total risk reads alike in the leverage reasons and in the portfolio row (5,04% is 5,1% in both)", () => {
  const c = caseOf("ex1");
  // AMD held 2 (last 175, stop 153,02): 40,44 € open; with the candidate's 9,96 € the total is 5,04% of 1.000 €
  c.ctx.positions = [{ id: "p2", symbol: "AMD", entry: 180, qty: 2, stop: 153.02, date: "2026-11-10" }, { id: "p3", symbol: "VWCE.DE", entry: 150, qty: 5.6, stop: 150, date: "2026-11-10" }];
  const r = instrumentTips(c.input, c.ctx, c.kb);
  near(r.leverage.numbers.total_risk, 5.04, "total_risk");
  assert.ok(r.leverage.why.rows.some((x) => x.label_ro === "Riscul deschis ar ajunge la 5,1% din cont"), r.leverage.why.rows.map((x) => x.label_ro).join(" | "));
  assert.ok(r.portfolio.items.some((t) => t.title_ro === "Risc deschis: ~5,1% din cont"), r.portfolio.items.map((t) => t.title_ro).join(" | "));
  // the same figure between the warning and the alarm: 4,04% reads 4,1% in both
  c.ctx.positions[0] = { ...c.ctx.positions[0], stop: 158.5 };
  const w = instrumentTips(c.input, c.ctx, c.kb);
  assert.ok(w.leverage.why.rows.some((x) => /4,1% din cont$/.test(x.label_ro)), w.leverage.why.rows.map((x) => x.label_ro).join(" | "));
  assert.ok(w.portfolio.items.some((t) => /~4,1% din cont$/.test(t.title_ro)));
});

test("review 1: the index-proxy sentence never shows the share of the account equal to the risk it is compared with", () => {
  const r = levOf("ex4", (c) => { c.ctx.settings = { ...c.ctx.settings, account: 5400 }; });
  near(r.numbers.proxy.min_pct, 1.02, "min_pct");
  assert.equal(r.first_ro, "S&P 500 nu se cumpără direct, iar cel mai mic CFD pe US500 la XTB valorează ~1.678,24 €: la stop ai pierde ~55,20 € (1,1% din cont), nu 1%.");
  assert.equal(levOf("ex4").numbers.proxy.min_pct > 1, true, "the base: a bigger share, which reads as such");
});

test("review 1: an earnings date that has passed is ignored: the live calendar's next one counts, else the date is unknown and the gate fails closed", () => {
  const c = caseOf("ex1");
  c.input.earnings = { date: "2026-09-10", checked: true };
  c.ctx.live = { ...F.live, earnings: [{ symbol: "NVDA", date: "2026-12-13" }] };
  const s = recommendedSize(c.input, c.ctx, c.kb);
  assert.equal(s.ed, 5, "the 13th, not 89 days ago");
  assert.equal(s.half, "rezultate");
  assert.ok(timingTips(c.input, s, c.ctx, c.kb).some((t) => t.id === "rezultate" && t.title_ro === "Rezultate financiare în 5 zile"));
  // nothing upcoming anywhere: unknown, and unchecked means the events gate fails
  const none = levOf("ex11", (d) => { d.input.earnings = { date: "2026-09-10", checked: false }; });
  assert.equal(none.primary, "events");
  assert.equal(none.first_ro, "Nu știu când își anunță compania rezultatele, iar în ziua raportului prețul poate sări peste stop.");
  assert.equal(recommendedSize({ ...c.input, earnings: { date: "2026-09-10", checked: false } }, { ...c.ctx, live: F.live }, c.kb).ed, null);
  // today and later still count
  assert.equal(recommendedSize({ ...c.input, earnings: { date: "2026-12-08", checked: true } }, c.ctx, c.kb).ed, 0);
});

/** [top, row] of Azi for BKNG (5.000 $), whose stop decides how small the quantity is. */
function bkng(stop, flags = []) {
  const c = caseOf("ex1");
  Object.assign(c.input, { symbol: "BKNG", name: "Booking", last: 5000, atr: 60, atr_pct: 1.2, flags, plan: { entry: 5000, entry_alt: null, stop, t1: 5500, t2: 6000, rr1: 1.7 } });
  const [top, row] = topRow(c.input);
  return { c, top, row, lev: leverageAdvice(c.input, c.ctx, c.kb), line: sizeLineData(top, row, c.ctx, c.kb), tip: ideaTip(top, row, c.ctx, c.kb) };
}

test("review 1: a quantity of 0 is blamed on what makes it 0: the risk, the free cash or the halving, in the line and in the answer alike", () => {
  // the risk buys less than a step (1.200 $ to the stop): 0, though 1.000 € are free
  const tiny = bkng(3800);
  assert.equal(tiny.line.verb, "tiny");
  assert.equal(tiny.line.text_ro, "Cu riscul tău, cantitatea ar fi sub 0,01 acțiuni: prea mică pentru acest instrument.");
  assert.equal(tiny.lev.why.rest_ro, tiny.line.text_ro);
  assert.equal(tiny.tip, null);
  // the ideal is 0,01 and its half rounds to 0: not a matter of cash (0,21 fit)
  const half = bkng(4100, ["earnings"]);
  assert.equal(half.lev.numbers.fit_qty, 0.21);
  assert.equal(half.lev.numbers.qty, 0);
  assert.equal(half.line.verb, "tiny");
  assert.equal(half.line.text_ro, "Jumătate din mărime ar ieși sub 0,01 acțiuni: prea puțin ca să intri acum.");
  assert.equal(half.lev.why.rest_ro, half.line.text_ro);
  assert.notEqual(half.lev.answer, "NU_E_NEVOIE", "a quantity of 0 is never „no need”, though the 0,01 would fit the cash");
  assert.equal(half.tip, null);
  // only the free cash can say "nofree": it buys less than a step
  const none = aziOf("ex1", (c) => { c.ctx.positions = [vw({ qty: 8 })]; });
  assert.equal(none.line.verb, "nofree");
  assert.equal(levOf("ex1", (c) => { c.ctx.positions = [vw({ qty: 8 })]; }).why.rest_ro, "Banii liberi nu ajung nici pentru cantitatea minimă (0,01 acțiuni): sari peste această idee.");
  assert.equal(none.tip, null);
});

test("review 1: with holdings that cannot be valued the free cash is overstated: it never says the position fits", () => {
  const c = caseOf("ex1");
  c.ctx.positions = [{ id: "p9", symbol: "OLD.DE", entry: 150, qty: 1, stop: 140, date: "2026-11-01" }]; // no row: it cannot be valued
  assert.deepEqual(freeCash(c.ctx, c.kb).missing, ["OLD.DE"]);
  const r = leverageAdvice(c.input, c.ctx, c.kb);
  assert.notEqual(r.answer, "NU_E_NEVOIE");
  assert.equal(r.answer, "NU");
  assert.equal(r.why.kind, "reasons");
  assert.ok(r.why.rows.some((x) => x.id === "portfolio" && x.label_ro === "Valoarea unor poziții nu se poate calcula"));
  assert.doesNotMatch(r.text_ro, /încape în banii tăi/);
  // valued again: the same idea is „no need”
  c.ctx.latest = { ...c.ctx.latest, instruments: [...c.ctx.latest.instruments, { s: "OLD.DE", c: "stock_eu", cur: "EUR", l: 150, v: "W" }] };
  assert.equal(leverageAdvice(c.input, c.ctx, c.kb).answer, "NU_E_NEVOIE");
});

test("review 1: every line of the card names one quantity, the recommended one (below the half when the free cash limits it)", () => {
  const c = caseOf("ex6b");
  c.ctx.positions = [{ id: "p9", symbol: "VWCE.DE", entry: 150, qty: 6.1, stop: 149, date: "2026-11-01" }]; // 915 €: 85 € are free
  c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } };
  const r = instrumentTips(c.input, c.ctx, c.kb);
  assert.deepEqual([r.size.half, r.size.qty, r.size.half_qty, r.size.limited_by], ["rezultate", 0.22, 0.24, "cash"]);
  assert.equal(r.risk_actions.earnings, "La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,22 acțiuni).");
  assert.match(r.steps.steps_ro[1], /pentru cel mult ~0,22 acțiuni/);
  const pericol = [...r.tips, ...r.more, ...r.pinned].find((t) => t.id === "pericol");
  assert.match(pericol.text_ro, /ia cel mult jumătate din mărime \(~0,22 acțiuni\)/);
  const [top, row] = topRow(c.input);
  assert.match(sizeLineData(top, row, c.ctx, c.kb).text_ro, /~0,22 acțiuni/);
  // not limited by the cash: the half
  const free = instrumentTips(c.input, { ...c.ctx, positions: [] }, c.kb);
  assert.equal(free.size.qty, 0.24);
  assert.equal(free.risk_actions.earnings, "La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,24 acțiuni).");
});

test("review 1: PERICOL words the size line whatever the reason of the halving (a report before it too)", () => {
  const calm = aziOf("ex6b");
  assert.equal(calm.line.text_ro, "Cumperi ~0,24 acțiuni (risc 4,82 €)");
  assert.equal(calm.line.note_ro, " · jumătate: rezultate financiare");
  const danger = aziOf("ex6b", (c) => { c.ctx.latest = { ...c.ctx.latest, mood: { level: "PERICOL" } }; });
  assert.equal(danger.c.ctx.latest.mood.level, "PERICOL");
  assert.equal(recommendedSize(danger.c.input, danger.c.ctx, kb).half, "rezultate", "the report comes first among the reasons");
  assert.equal(danger.line.text_ro, "Azi mai bine aștepți. Dacă totuși cumperi: ~0,24 acțiuni (risc 4,82 €, jumătate din mărime).");
  assert.equal(danger.line.icon, "warning");
  assert.equal(danger.line.note_ro, null);
  // the newer live mood decides, as everywhere
  const live = aziOf("ex6b", (c) => { c.ctx.live = { ...F.live, mood: { level: "PERICOL", t: "2026-12-08T08:00:00Z" } }; });
  assert.match(live.line.text_ro, /^Azi mai bine aștepți\./);
});
