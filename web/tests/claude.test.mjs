import test from "node:test";
import assert from "node:assert/strict";
import { buildPrompt } from "../lib/claude.js";

const inst = { symbol: "NVDA", name: "Nvidia", currency: "USD", last: 138.4, chg_pct: 2.1, mtf: { W: 1, D: 1 },
  advice: { verdict: "CUMPĂRĂ", score: 82, confidence: "ridicată",
    reasons_for: [{ label_ro: "Engulfing de cumpărare", sentence: "Pe Nvidia, după „Engulfing de cumpărare”, prețul a fost mai sus în 61% din 38 de cazuri." }],
    reasons_against: [], risk_flags: [{ code: "earnings", text_ro: "Rezultate financiare în 5 zile" }],
    plan: { entry: 138.4, stop: 129.9, t1: 156.8, t2: 165, rr1: 2.2, risk_per_unit: 8.5, currency: "USD", notes_ro: [] } },
  levels: { zones: [{ lo: 130.4, hi: 132.4, kind: "S", touches: 4 }], fib: null } };

test("prompt contains profile, verdict, reasons, plan and a question", () => {
  const p = buildPrompt({ inst, settings: { account: 1000, currency: "EUR", risk_pct: 1 }, latestDate: "2026-12-04" });
  for (const s of ["XTB", "1.000", "1%", "Nvidia (NVDA)", "CUMPĂRĂ", "82", "Engulfing de cumpărare",
                   "Rezultate financiare în 5 zile", "129,90", "156,80", "1:2,2", "Ce ar trebui să fac"]) {
    assert.ok(p.includes(s), `missing: ${s}`);
  }
});

// ---- additional cases ---------------------------------------------------------------

import { trimNum, qtyText, nearestZones } from "../lib/claude.js";
import { price } from "../lib/format.js";

const settings = { account: 1000, currency: "EUR", risk_pct: 1 };
const stock = { ...inst, class: "stock_us", exchange: "US" };
const fx = { EUR: 1, USD: 1.1, RON: 5, GBP: 0.85 };

test("with fx the prompt carries the computed position size", () => {
  const p = buildPrompt({ inst: stock, settings, latestDate: "2026-12-04", fx });
  assert.ok(p.includes("~1,29 acțiuni"), p);                 // floor2(11 $ / 8,5 $)
  assert.ok(p.includes("$178,54 / 162,31 €"), p);            // 1,29 × 138,40 $
  assert.ok(p.includes("pierd ~9,97 €"), p);
  assert.ok(p.includes("vineri, 4 decembrie 2026"));
});

test("without fx and different currencies it states the amount at risk instead", () => {
  const p = buildPrompt({ inst, settings: { account: 5000, currency: "RON", risk_pct: 0.5 }, latestDate: "2026-12-04" });
  assert.ok(p.includes("Contul meu: 5.000 RON"));
  assert.ok(p.includes("risc maxim pe tranzacție: 0,5%"));
  assert.ok(p.includes("25,00 lei"), p);
  assert.ok(!p.includes("Mărimea calculată"));
});

test("nearest support and resistance, Fibonacci key levels, held positions, news and events", () => {
  const i2 = { ...stock, levels: { zones: [
    { lo: 120, hi: 122, kind: "S", touches: 3 }, { lo: 130.4, hi: 132.4, kind: "S", touches: 4 },
    { lo: 150, hi: 152, kind: "R", touches: 2 }, { lo: 160, hi: 161, kind: "R", touches: 21 }],
    fib: { dir: 1, levels: { "23.6": 150, "38.2": 136.8, "50": 130.6, "61.8": 124.4 } } } };
  const p = buildPrompt({
    inst: i2, settings, latestDate: "2026-12-04",
    positions: [{ symbol: "NVDA", entry: 120, qty: 2, date: "2026-11-20", stop: 110 }],
    news: [{ t: "2026-12-06T10:00:00Z", title: "Nvidia beats estimates", source: "Reuters", label_ro: "Rezultate peste așteptări" }],
    events: [{ date: "2026-12-11", name_ro: "Rezultate financiare" }, { t: "2026-12-10T13:30:00Z", name_ro: "Inflația în SUA (CPI)", cur: "USD", impact: 3 }],
  });
  assert.ok(p.includes("Suportul cel mai apropiat: 130,40–132,40 (4 atingeri, −4,3% față de preț)"), p);
  assert.ok(p.includes("Rezistența cea mai apropiată: 150,00–152,00"), p);
  assert.ok(p.includes("38,2% la 136,80 · 50% la 130,60 · 61,8% la 124,40"), p);
  assert.ok(p.includes("2 acțiuni cumpărate la 120,00 USD pe 20 nov, stop la 110,00"), p);
  assert.ok(p.includes("6 dec: [Rezultate peste așteptări] Nvidia beats estimates (Reuters)"), p);
  assert.ok(p.includes("11 dec: Rezultate financiare"), p);
  assert.ok(p.includes("Inflația în SUA (CPI) · USD (importanță 3/3)"), p);
});

test("VINDE carries the sell note; FĂRĂ ANALIZĂ has no reasons", () => {
  const sell = { ...inst, advice: { verdict: "VINDE", score: 22, confidence: "medie", reasons_for: [], reasons_against: [],
    risk_flags: [], plan: null, sell_note_ro: "Dacă o ai: ieși sau strânge stop-ul la 131,20. Nu o cumpăra acum." } };
  const ps = buildPrompt({ inst: sell, settings, latestDate: "2026-12-04" });
  assert.ok(ps.includes("Verdict: VINDE, scor 22 din 100, încredere medie"));
  assert.ok(ps.includes("strânge stop-ul la 131,20"));
  const none = { symbol: "SOL-USD", name: "Solana", class: "crypto", currency: "USD", last: 95, chg_pct: -3.8,
    advice: { verdict: "FĂRĂ ANALIZĂ", score: null, confidence: "", reasons_for: [], reasons_against: [], plan: null, risk_flags: [] } };
  const pn = buildPrompt({ inst: none, settings, latestDate: "2026-12-04" });
  assert.ok(pn.includes("FĂRĂ ANALIZĂ"));
  assert.ok(!pn.includes("De ce:"));
  assert.ok(pn.includes("Ce ar trebui să fac"));
  assert.ok(pn.includes("Crypto, prețuri în USD"));
});

test("pence prices and forex rates are labelled correctly", () => {
  const shel = { symbol: "SHEL.L", name: "Shell", class: "stock_eu", exchange: "LSE", currency: "GBp", last: 2650, atr: 40, advice: {} };
  assert.ok(buildPrompt({ inst: shel, settings, latestDate: "2026-12-04" }).includes("Preț: 2.650,00 GBp"));
  const eur = { symbol: "EURUSD=X", name: "EUR/USD", class: "forex", exchange: "FX", currency: "USD", last: 1.087, atr: 0.0045, tradable: false, advice: {} };
  const pe = buildPrompt({ inst: eur, settings, latestDate: "2026-12-04" });
  assert.ok(pe.split("\n").includes(`- Preț: ${price(1.087, "forex")}`), pe);   // rate, no currency
  assert.ok(!pe.includes("bursa FX"));
  assert.ok(pe.includes("nu se cumpără direct"));
});

test("number and quantity wording", () => {
  assert.equal(trimNum(1), "1");
  assert.equal(trimNum(0.5), "0,5");
  assert.equal(trimNum(1000), "1.000");
  assert.equal(trimNum(1.25), "1,25");
  assert.equal(qtyText(1, "stock_us"), "1 acțiune");
  assert.equal(qtyText(1.37, "stock_us"), "1,37 acțiuni");
  assert.equal(qtyText(25, "stock_eu"), "25 de acțiuni");
  assert.equal(qtyText(42.5, "stock_eu"), "42,5 acțiuni");
  assert.equal(qtyText(101, "stock_us"), "101 acțiuni");
  assert.equal(qtyText(1, "etf"), "1 unitate");
  assert.equal(qtyText(0.25, "crypto"), "0,25 unități");
});

test("a zone around the price counts as the nearest one", () => {
  const z = nearestZones([{ lo: 99, hi: 101, kind: "S" }, { lo: 90, hi: 92, kind: "S" }, { lo: 110, hi: 112, kind: "R" }], 100);
  assert.equal(z.support.lo, 99);
  assert.equal(z.resistance.lo, 110);
  assert.deepEqual(nearestZones([], 100), { support: null, resistance: null });
});

// ---- review fixes ---------------------------------------------------------------------------

test("instruments that can't be bought directly get no size in the prompt", () => {
  const idx = { ...inst, symbol: "^GSPC", name: "S&P 500", class: "index", tradable: false };
  const p = buildPrompt({ inst: idx, settings, latestDate: "2026-12-04", fx });
  assert.ok(p.includes("- Nu îl pot cumpăra direct (fără levier); îl urmăresc doar pentru context."), p);
  assert.ok(!p.includes("Mărimea calculată"), p);
  assert.ok(!p.includes("Suma pe care o pot risca"), p);
  assert.ok(p.includes("- Stop-loss: 129,90"), p);              // the plan itself stays, as context
});

test("risk/reward is written risk first: Risc/câștig 1:X", () => {
  const p = buildPrompt({ inst: { ...inst, advice: { ...inst.advice, plan: { ...inst.advice.plan, rr2: 3.1 } } }, settings, latestDate: "2026-12-04" });
  assert.ok(p.includes("- Risc/câștig: 1:2,2 la ținta 1 (1:3,1 la ținta 2)"), p);
  assert.ok(!/câștig\/risc/i.test(p.replace(inst.advice.headline_ro ?? "", "")), p);
});

test("crypto sizes use 4 decimals; a size under the step is said plainly", () => {
  const btc = { symbol: "BTC-EUR", name: "Bitcoin", class: "crypto", currency: "EUR", last: 47270, tradable: true,
    advice: { verdict: "CUMPĂRĂ", score: 75, confidence: "medie", reasons_for: [], reasons_against: [], risk_flags: [],
      plan: { entry: 47270, stop: 44906.5, t1: 52000, rr1: 2, risk_per_unit: 2363.5, currency: "EUR", notes_ro: [] } } };
  assert.ok(buildPrompt({ inst: btc, settings, latestDate: "2026-12-04", fx }).includes("~0,0042 unități"));
  const tiny = buildPrompt({ inst: btc, settings: { account: 100, currency: "EUR", risk_pct: 0.1 }, latestDate: "2026-12-04", fx });
  assert.ok(tiny.includes("cantitatea ar ieși sub 0,0001 unități"), tiny);   // 0,10 € / 2.363,50 € = 0,00004 < 0,0001
});

test("the prompt explains the reliability tags and asks to check the news when there are none", () => {
  const withTags = { ...inst, advice: { ...inst.advice, reasons_for: [{ ...inst.advice.reasons_for[0], stats: { label: "credibil" } }] } };
  const p = buildPrompt({ inst: withTags, settings, latestDate: "2026-12-04" });
  assert.ok(p.includes("Engulfing de cumpărare [credibil]"), p);
  assert.ok(p.includes("(În paranteze: cât de solid a fost semnalul în trecut. credibil = clar peste întâmplare; slab = avantaj mic sau puține cazuri; zgomot = nu se deosebește de întâmplare.)"), p);
  assert.ok(p.includes("Știri și calendar: aplicația nu le are încă. Dacă poți, verifică știrile recente despre Nvidia (NVDA) înainte să-mi răspunzi."), p);
  const withNews = buildPrompt({ inst: withTags, settings, latestDate: "2026-12-04", news: [{ title: "Nvidia beats", source: "Reuters" }] });
  assert.ok(!withNews.includes("Știri și calendar: aplicația nu le are încă"));
  const noTags = buildPrompt({ inst, settings, latestDate: "2026-12-04" });
  assert.ok(!noTags.includes("(În paranteze:"));                 // nothing in brackets to explain
});

test("the profile mentions crypto bought directly", () => {
  const p = buildPrompt({ inst, settings, latestDate: "2026-12-04" });
  assert.ok(p.includes("doar acțiuni și ETF-uri reale (și crypto cumpărat direct), fără levier, stil swing"), p);
  assert.ok(!p.includes("platformă"), p);
});

test("quantities follow the class step", () => {
  assert.equal(qtyText(0.0042, "crypto"), "0,0042 unități");
  assert.equal(qtyText(833, "stock_ro"), "833 de acțiuni");
  assert.equal(qtyText(1.34, "stock_us"), "1,34 acțiuni");
});
