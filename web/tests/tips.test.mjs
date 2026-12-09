// web/lib/tips.js, part 1 (E3): settings, inputs, vehicle, prices, times, free cash, held risk,
// correlation and the one recommended size. The cases are spec §3.9 (fixtures/tips_cases.json):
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
  xtbSymbol, vehicle, freeCash, heldRisk, correlation, recommendedSize, firstTradeUpdate,
} from "../lib/tips.js";
import { price } from "../lib/format.js";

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
  assert.deepEqual(Object.keys(s).sort(), ["V", "ed", "fit_loss", "fit_qty", "fit_value", "fits", "free", "half", "half_qty",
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
  for (const [date, ed] of [["2026-12-07", -1], ["2026-12-05", -3]]) {
    const out = recommendedSize({ ...input, earnings: { date, checked: true } }, ctx, kb);
    assert.equal(out.ed, ed, date);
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
