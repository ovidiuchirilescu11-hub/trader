import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {
  advisePosition, positionT1, ACTIONS, fxRate, convert, riskSize, floor2, priceDecimals, fmtPrice, roundPrice, inputNum,
  qtyWithUnits, parseNum, isoDateRo, searchInstruments, adviceExplain, positionsCount, positionsStatus, defaultStop,
} from "../lib/positions.js";

// Shared with the Python port (engine/trader/positions.py, M3): keep both implementations identical.
const cases = JSON.parse(fs.readFileSync(new URL("../../engine/tests/fixtures/position_cases.json", import.meta.url), "utf8"));

const near = (got, want, msg) => assert.ok(typeof got === "number" && Math.abs(got - want) < 1e-9, `${msg}: got ${got}, want ${want}`);

test("the shared fixture has at least 8 cases, reaches every action and pins every reason", () => {
  assert.ok(cases.length >= 8, `only ${cases.length} cases`);
  const seen = new Set(cases.map((c) => c.expect.action));
  for (const a of ACTIONS) assert.ok(seen.has(a), `no case for ${a}`);
  for (const c of cases) assert.equal(typeof c.expect.reason_ro, "string", `${c.name}: reason_ro missing`);
});

for (const c of cases) {
  test(`fixture: ${c.name}`, () => {
    const r = advisePosition(c.pos, c.inst);
    assert.ok(r, "advice expected");
    for (const [k, want] of Object.entries(c.expect)) {
      if (typeof want === "number") near(r[k], want, k);
      else assert.equal(r[k], want, k);
    }
  });
}

const byName = (part) => cases.find((c) => c.name.includes(part));

test("advice has exactly the contract keys", () => {
  const r = advisePosition(cases[0].pos, cases[0].inst);
  assert.deepEqual(Object.keys(r).sort(), ["action", "plAbs", "plPct", "reason_ro", "stopNow", "stopSuggested", "target"]);
});

test("prices in reasons use the thousands dot", () => {
  const pos = { symbol: "ASML.AS", entry: 1200, qty: 1, date: "2026-12-01", stop: 1120, t1: 1360 };
  const inst = { atr: 40, last: 1300, bars: { t: [1796083200], c: [1300] }, levels: { zones: [] }, advice: { verdict: "CUMPĂRĂ", confidence: "medie" } };
  const r = advisePosition(pos, inst); // trail 1300 - 100 = 1200 (cap 1280)
  assert.equal(r.action, "MUTĂ STOP-UL");
  assert.equal(r.reason_ro, "Mută stop-ul la 1.200,00.");
});

test("a hit stop wins over a VINDE flip (rule order)", () => {
  const c = byName("touched exactly");
  const r = advisePosition(c.pos, { ...c.inst, advice: { verdict: "VINDE", confidence: "ridicată" } });
  assert.equal(r.action, "IEȘI");
  assert.equal(r.reason_ro, "Prețul a atins stop-ul de la 48,00.");
});

test("a VINDE flip wins over a reached t1", () => {
  const c = byName("t1 reached");
  const r = advisePosition(c.pos, { ...c.inst, advice: { verdict: "VINDE", confidence: "medie" } });
  assert.equal(r.action, "IEȘI");
  assert.equal(r.reason_ro, "Analiza s-a întors: VINDE.");
});

test("VINDE without a confidence level is not an exit, and its text does not call the confidence low", () => {
  const c = byName("VINDE without a confidence level");
  const unknown = "Analiza arată VINDE, dar fără un nivel de încredere: încă nu e semnal de ieșire.";
  for (const advice of [{ verdict: "VINDE", confidence: "" }, { verdict: "VINDE", confidence: null }, { verdict: "VINDE" },
    { verdict: "VINDE", confidence: "foarte mare" }, { verdict: "VINDE", confidence: 5 }]) {
    const r = advisePosition(c.pos, { ...c.inst, advice });
    assert.equal(r.action, "PĂSTREAZĂ", JSON.stringify(advice));
    assert.equal(r.reason_ro, `${unknown} Păstrează stop-ul la 96,00.`, JSON.stringify(advice));
  }
  const noStop = advisePosition({ ...c.pos, stop: null }, { ...c.inst, atr: null, advice: { verdict: "VINDE" } });
  assert.equal(noStop.reason_ro, `${unknown} Pune un stop-loss la XTB și adaugă-l aici.`);
  // only a low confidence is called low
  const low = advisePosition(c.pos, { ...c.inst, advice: { verdict: "VINDE", confidence: "scăzută" } });
  assert.equal(low.reason_ro, "Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. Păstrează stop-ul la 96,00.");
});

test("missing advice or levels do not break the rules", () => {
  const c = byName("3xATR above the stop");
  const r = advisePosition(c.pos, { atr: c.inst.atr, last: c.inst.last, bars: c.inst.bars });
  assert.equal(r.action, "MUTĂ STOP-UL");
  near(r.target, 112, "the stored t1 is the target");
});

test("the suggested stop is never below the current stop, and a move stays below the price", () => {
  for (const c of cases) {
    const r = advisePosition(c.pos, c.inst);
    if (r.stopSuggested == null) continue;
    assert.ok(r.stopSuggested >= r.stopNow, `${c.name}: below the current stop`);
    if (r.action === "MUTĂ STOP-UL") assert.ok(r.stopSuggested < c.inst.last, `${c.name}: not below the price`);
  }
});

test("a moved forex stop keeps 4 decimals, stays below the price and does not flip the advice to IEȘI", () => {
  const c = byName("forex with a class");
  const r = advisePosition(c.pos, c.inst);
  assert.equal(r.stopSuggested, 1.086);
  const after = advisePosition({ ...c.pos, stop: r.stopSuggested }, c.inst);
  assert.notEqual(after.action, "IEȘI");
  assert.equal(after.reason_ro, "Planul e valabil. Stop la 1,0860.");
});

test("unusable inputs give null instead of a misleading action", () => {
  const c = cases[0];
  assert.equal(advisePosition(c.pos, null), null);
  assert.equal(advisePosition(null, c.inst), null);
  assert.equal(advisePosition(c.pos, { ...c.inst, last: null }), null);
  assert.equal(advisePosition(c.pos, { ...c.inst, last: 0 }), null);
  assert.equal(advisePosition({ ...c.pos, entry: null }, c.inst), null);
  assert.equal(advisePosition({ ...c.pos, entry: 0 }, c.inst), null);
  // a missing quantity still gets an action; only the absolute P/L is unknown
  const r = advisePosition({ ...c.pos, qty: null }, c.inst);
  assert.equal(r.action, "PĂSTREAZĂ");
  assert.equal(r.plAbs, null);
  near(r.plPct, 1, "plPct");
});

// ---- the default stop ------------------------------------------------------------------------

test("defaultStop: 2 x ATR under the entry; null without ATR, or when that would not be above zero", () => {
  assert.equal(defaultStop(100, 2), 96);
  near(defaultStop(1, 0.49), 0.02, "just above zero");
  assert.equal(defaultStop(1, 0.5), null); // exactly zero
  assert.equal(defaultStop(1, 0.6), null); // 1 - 2 x 0.6 = -0.2
  for (const [entry, atr] of [[null, 2], [0, 2], [100, null], [100, 0], [100, -1]]) assert.equal(defaultStop(entry, atr), null);
});

test("no stored stop and an ATR of half the entry or more: no stop at or below zero is quoted, a stop is asked for", () => {
  const pos = { symbol: "X", entry: 1, qty: 100, date: "2026-12-01", stop: null, t1: 2 };
  const inst = { class: "crypto", atr: 0.6, last: 1.1, bars: { t: [1796083200], c: [1.1] }, levels: { zones: [] }, advice: { verdict: "CUMPĂRĂ", confidence: "medie" } };
  for (const atr of [0.5, 0.6, 2]) {
    const r = advisePosition(pos, { ...inst, atr });
    assert.equal(r.action, "PĂSTREAZĂ", `atr ${atr}`);
    assert.equal(r.stopNow, null, `atr ${atr}`);
    assert.equal(r.reason_ro, "Planul e valabil. Pune un stop-loss la XTB și adaugă-l aici.", `atr ${atr}`);
  }
  const low = advisePosition(pos, { ...inst, advice: { verdict: "VINDE", confidence: "scăzută" } });
  assert.equal(low.reason_ro, "Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. Pune un stop-loss la XTB și adaugă-l aici.");
  // a stored stop is still the stop
  assert.equal(advisePosition({ ...pos, stop: 0.9 }, inst).reason_ro, "Planul e valabil. Stop la 0,9000.");
});

// ---- t1 at save time (v3) --------------------------------------------------------------------

test("positionT1: the plan's t1 first, then the lowest zone >= entry + R0, then entry + 2R0", () => {
  const zones = [{ lo: 103, hi: 104 }, { lo: 106, hi: 107 }, { lo: 112, hi: 113 }];
  assert.equal(positionT1({ entry: 100, stop: 96, zones, planT1: 110 }), 110);
  assert.equal(positionT1({ entry: 100, stop: 96, zones, planT1: 99 }), 106); // a plan t1 below the entry is ignored
  assert.equal(positionT1({ entry: 100, stop: 96, zones }), 106); // 103 < 100 + 4
  assert.equal(positionT1({ entry: 100, stop: 94, zones }), 106); // lo >= 106 (inclusive)
  assert.equal(positionT1({ entry: 100, stop: 96, zones: [{ lo: 101, hi: 102 }] }), 108); // no zone far enough: 2R0
  assert.equal(positionT1({ entry: 100, stop: 96, zones: [] }), 108);
});

test("positionT1: without R0 (no stop, or a stop at or above the entry) the lowest zone above the entry, or null", () => {
  const zones = [{ lo: 99, hi: 100.5 }, { lo: 103, hi: 104 }];
  assert.equal(positionT1({ entry: 100, stop: null, zones }), 103);
  assert.equal(positionT1({ entry: 100, stop: 100, zones }), 103);
  assert.equal(positionT1({ entry: 100, stop: 101, zones: [] }), null);
  assert.equal(positionT1({ entry: null, stop: 96, zones }), null);
});

test("IA PROFIT PARȚIAL needs a stored t1: null after the partial, a moved stop does not change it", () => {
  const c = byName("t1 reached");
  assert.equal(advisePosition({ ...c.pos, t1: null }, c.inst).action, "MUTĂ STOP-UL");
  assert.equal(advisePosition({ ...c.pos, stop: 99 }, c.inst).action, "IA PROFIT PARȚIAL");
});

test("IA PROFIT PARȚIAL never asks to lower a stop that is already at or above the entry", () => {
  const c = byName("t1 reached");
  const below = advisePosition({ ...c.pos, stop: 99 }, c.inst);
  assert.match(below.reason_ro, /mută stop-ul la prețul de intrare\.$/);
  for (const stop of [100, 103]) {
    const a = advisePosition({ ...c.pos, stop }, c.inst);
    assert.equal(a.action, "IA PROFIT PARȚIAL");
    assert.doesNotMatch(a.reason_ro, /prețul de intrare/);
    assert.match(a.reason_ro, new RegExp(`vinde jumătate\\. Păstrează stop-ul la ${stop},00\\.$`));
  }
});

// ---- texts the views show next to the advice ----------------------------------------------

// ui.json position_actions (kb): the general explanation of each action.
const KB = {
  "PĂSTREAZĂ": "Nimic important nu s-a schimbat. Lasă poziția să lucreze și păstrează stop-ul din plan.",
  "MUTĂ STOP-UL": "Prețul a urcat destul cât să poți ridica stop-ul la nivelul indicat.",
  "IA PROFIT PARȚIAL": "Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate, și mută stop-ul la prețul de intrare, ca restul să nu mai poată ajunge pe pierdere.",
  "IEȘI": "Prețul a atins stop-ul sau semnalele s-au întors clar în jos.",
};
const SOL = {
  class: "crypto", atr: 5.9, last: 95,
  bars: { t: [1795996800, 1796083200], c: [92, 95] }, levels: { zones: [] }, advice: { verdict: "FĂRĂ ANALIZĂ", confidence: "" },
};

test("adviceExplain: a partial profit with the stop already at or above the entry says to leave the stop", () => {
  const RAISED = "Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate. Stop-ul e deja la prețul de intrare sau mai sus: lasă-l unde e, ca restul să nu mai poată ajunge pe pierdere.";
  for (const stop of [75, 70]) {
    const pos = { symbol: "SOL-USD", entry: 70, qty: 2, date: "2026-11-01", stop, t1: 90 };
    const adv = advisePosition(pos, SOL);
    assert.equal(adv.action, "IA PROFIT PARȚIAL");
    assert.equal(adv.reason_ro, `Ținta de la 90,00 a fost atinsă: vinde jumătate. Păstrează stop-ul la ${stop},00.`);
    const text = adviceExplain(adv, pos.entry, SOL.last, KB);
    assert.equal(text, RAISED);
    assert.doesNotMatch(text, /mută stop-ul/);
  }
  // stop still under the entry: the kb text (move the stop up to the entry) is right
  const low = { symbol: "SOL-USD", entry: 70, qty: 2, date: "2026-11-01", stop: 65, t1: 90 };
  assert.equal(adviceExplain(advisePosition(low, SOL), low.entry, SOL.last, KB), KB["IA PROFIT PARȚIAL"]);
});

test("adviceExplain: an exit says why (stop reached, with or without a loss, or the analysis turned to VINDE)", () => {
  const atStop = { symbol: "SOL-USD", entry: 100, qty: 1, date: "2026-11-01", stop: 96, t1: 120 };
  assert.equal(adviceExplain(advisePosition(atStop, SOL), 100, SOL.last, KB),
    "Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: o pierdere mică, acceptată la timp, face parte din plan.");
  const raisedStop = { symbol: "SOL-USD", entry: 80, qty: 1, date: "2026-11-01", stop: 96, t1: 120 };
  assert.equal(adviceExplain(advisePosition(raisedStop, SOL), 80, SOL.last, KB),
    "Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: stop-ul își face treaba și păstrează ce ai câștigat.");
  const sell = { ...SOL, advice: { verdict: "VINDE", confidence: "medie" } };
  const pos = { symbol: "SOL-USD", entry: 80, qty: 1, date: "2026-11-01", stop: 70, t1: 120 };
  assert.equal(adviceExplain(advisePosition(pos, sell), 80, sell.last, KB),
    "Analiza zilnică s-a întors pe VINDE. Vinde poziția acum, fără să aștepți o revenire.");
});

test("adviceExplain: other actions use the kb text; nothing without advice or kb", () => {
  const keep = advisePosition({ symbol: "SOL-USD", entry: 90, qty: 1, date: "2026-11-01", stop: 80, t1: 120 }, SOL);
  assert.equal(keep.action, "PĂSTREAZĂ");
  assert.equal(adviceExplain(keep, 90, SOL.last, KB), KB["PĂSTREAZĂ"]);
  assert.equal(adviceExplain(keep, 90, SOL.last, {}), null);
  assert.equal(adviceExplain(keep, 90, SOL.last, undefined), null);
  assert.equal(adviceExplain(null, 90, SOL.last, KB), null);
});

test("positionsCount: Romanian singular and plural", () => {
  assert.equal(positionsCount(1), "o poziție");
  assert.equal(positionsCount(2), "2 poziții");
  assert.equal(positionsCount(19), "19 poziții");
  assert.equal(positionsCount(20), "20 de poziții");
  assert.equal(positionsCount(101), "101 poziții");
});

test("positionsStatus: things to do first, else missing and old data counted separately", () => {
  assert.equal(positionsStatus({ todo: 1 }), "La o poziție ai ceva de făcut azi");
  assert.equal(positionsStatus({ todo: 2, noData: 1 }), "La 2 poziții ai ceva de făcut azi");
  assert.equal(positionsStatus({ todo: 20 }), "La 20 de poziții ai ceva de făcut azi");
  assert.equal(positionsStatus({ noData: 1, old: 1 }), "La o poziție lipsesc datele, la o poziție datele sunt vechi: verifică în XTB.");
  assert.equal(positionsStatus({ noData: 2, old: 3 }), "La 2 poziții lipsesc datele, la 3 poziții datele sunt vechi: verifică în XTB.");
  assert.equal(positionsStatus({ noData: 1 }), "La o poziție lipsesc datele: verifică în XTB.");
  assert.equal(positionsStatus({ old: 2 }), "La 2 poziții datele sunt vechi: verifică în XTB.");
  assert.equal(positionsStatus({}), "Toate își urmează planul");
  assert.equal(positionsStatus({ todo: 0, noData: 0, old: 0 }), "Toate își urmează planul");
});

// ---- currency, sizing and input helpers used by the views ------------------------------

const fx = { EUR: 1, USD: 1.1, RON: 5, GBP: 0.85 };

test("fxRate: units per EUR, pence for GBp", () => {
  assert.equal(fxRate("EUR", {}), 1);
  assert.equal(fxRate("USD", fx), 1.1);
  near(fxRate("GBp", fx), 85, "GBp");
  assert.equal(fxRate("JPY", fx), null);
  assert.equal(fxRate("USD", { USD: 0 }), null);
});

test("convert between currencies through EUR", () => {
  near(convert(10, "EUR", "USD", fx), 11, "EUR->USD");
  near(convert(50, "RON", "EUR", fx), 10, "RON->EUR");
  near(convert(11, "USD", "RON", fx), 50, "USD->RON");
  near(convert(10, "EUR", "GBp", fx), 850, "EUR->GBp");
  assert.equal(convert(5, "USD", "USD", {}), 5);
  assert.equal(convert(1, "EUR", "JPY", fx), null);
  assert.equal(convert(null, "EUR", "USD", fx), null);
});

test("riskSize matches the sizing rules (risk % of the account, floor to 2 decimals)", () => {
  const usd = riskSize({ account: 1000, currency: "EUR", risk_pct: 1 }, { entry: 138.4, stop: 129.9, cur: "USD" }, fx);
  assert.equal(usd.riskAcc, 10);
  near(usd.riskInst, 11, "riskInst");
  assert.equal(usd.qty, 1.29);
  assert.equal(usd.capped, false);
  const ron = riskSize({ account: 5000, currency: "RON", risk_pct: 1 }, { entry: 50, stop: 48, cur: "EUR" }, fx);
  assert.equal(ron.riskAcc, 50);
  near(ron.riskInst, 10, "riskInst");
  assert.equal(ron.qty, 5);
  const pence = riskSize({ account: 1000, currency: "EUR", risk_pct: 1 }, { entry: 2500, stop: 2400, cur: "GBp" }, fx);
  near(pence.riskInst, 850, "riskInst"); // 10 EUR = 8.5 GBP = 850 pence
  assert.equal(pence.qty, 8.5);
  assert.equal(pence.capped, false);
  // a 20 p stop would mean 42.5 shares = 1,250 EUR, more than the account: capped to 34
  const tight = riskSize({ account: 1000, currency: "EUR", risk_pct: 1 }, { entry: 2500, stop: 2480, cur: "GBp" }, fx);
  assert.equal(tight.capped, true);
  assert.equal(tight.qty, 34);
});

test("riskSize caps the quantity at what the account can pay", () => {
  const r = riskSize({ account: 100, currency: "EUR", risk_pct: 2 }, { entry: 100, stop: 99.5, cur: "EUR" }, fx);
  assert.equal(r.capped, true);
  assert.equal(r.qty, 1);
  assert.equal(r.riskAcc, 2); // the budget
  near(r.lossAcc, 0.5, "actual loss at the stop after the cap");
  near(r.valueAcc, 100, "valueAcc");
});

test("riskSize reports the position value and the loss at the stop in the account currency", () => {
  const r = riskSize({ account: 1000, currency: "EUR", risk_pct: 1 }, { entry: 138.4, stop: 129.9, cur: "USD" }, fx);
  near(r.valueInst, 1.29 * 138.4, "valueInst");
  near(r.valueAcc, (1.29 * 138.4) / 1.1, "valueAcc");
  near(r.lossAcc, (1.29 * 8.5) / 1.1, "lossAcc");
});

test("riskSize returns null when it cannot be computed", () => {
  const s = { account: 1000, currency: "EUR", risk_pct: 1 };
  assert.equal(riskSize(s, { entry: 100, stop: 100, cur: "EUR" }, fx), null);
  assert.equal(riskSize(s, { entry: 100, stop: 105, cur: "EUR" }, fx), null);
  assert.equal(riskSize(s, { entry: 100, stop: 90, cur: "JPY" }, fx), null);
  assert.equal(riskSize(s, { entry: null, stop: 90, cur: "EUR" }, fx), null);
});

test("floor2", () => {
  assert.equal(floor2(1.2941), 1.29);
  assert.equal(floor2(0.29), 0.29); // 0.29 * 100 = 28.999999999999996
  assert.equal(floor2(0.57), 0.57); // 0.57 * 100 = 56.99999999999999
  assert.equal(floor2(42.5), 42.5);
  assert.equal(floor2(0.009), 0);
});

// Same decimals as format.price(x, cls) in the final foundation.
test("priceDecimals / fmtPrice: forex 4 decimals below 20, other classes 2 from 1 and 4 significant digits below 1", () => {
  assert.equal(fmtPrice(1.086, "forex"), "1,0860");
  assert.equal(fmtPrice(151.236, "forex"), "151,24");
  assert.equal(fmtPrice(138.4, "stock_us"), "138,40");
  assert.equal(fmtPrice(0.5, "crypto"), "0,5000");
  assert.equal(fmtPrice(0.012345, "crypto"), "0,01235");
  assert.equal(fmtPrice(0.0000123456, "crypto"), "0,000012");
  assert.equal(fmtPrice(1234.5, "stock_eu"), "1.234,50");
  assert.equal(fmtPrice(0.0123456), "0,0123"); // no class: the magnitude rule
  assert.equal(priceDecimals(19.99, "forex"), 4);
  assert.equal(priceDecimals(20, "forex"), 2);
});

test("roundPrice keeps the class precision: nearest by default, down for stops", () => {
  assert.equal(roundPrice(1.0864, "forex"), 1.0864);
  assert.equal(roundPrice(1.08645, "forex"), 1.0865);
  assert.equal(roundPrice(1.08649, "forex", "down"), 1.0864);
  assert.equal(roundPrice(1.0899, "forex", "down"), 1.0899); // stays below a 1.0900 price
  assert.equal(roundPrice(151.236, "forex"), 151.24);
  assert.equal(roundPrice(102.004, "stock_us"), 102);
  assert.equal(roundPrice(102.009, "stock_us", "down"), 102);
  assert.equal(roundPrice(108.2 - 5, "stock_us", "down"), 103.2); // float noise does not cost a tick
  assert.equal(roundPrice(0.012345, "crypto"), 0.01235);
  assert.equal(roundPrice(0.0123456), 0.0123);
  assert.equal(roundPrice(null), null);
});

test("inputNum shows a stored number exactly: an untouched field saves the same value", () => {
  for (const x of [1.079, 1.0712, 1.0873, 138.4, 1225, 0.012345, 47270.5, 2650, 36.08, 0.1 + 0.2]) {
    const s = inputNum(x);
    assert.ok(!s.includes("."), `${s} uses a decimal comma`);
    assert.equal(parseNum(s, x), Number(x.toPrecision(10)), `round trip of ${x} via "${s}"`);
  }
  assert.equal(inputNum(1.079), "1,079");
  assert.equal(inputNum(1225), "1225");
  assert.equal(inputNum(null), "");
});

test("qtyWithUnits: Romanian plural with 'de' for whole numbers from 20", () => {
  assert.equal(qtyWithUnits(1, "stock_us"), "1 acțiune");
  assert.equal(qtyWithUnits(1.58, "etf"), "1,58 unități");
  assert.equal(qtyWithUnits(34, "stock_eu"), "34 de acțiuni");
  assert.equal(qtyWithUnits(19, "stock_eu"), "19 acțiuni");
  assert.equal(qtyWithUnits(101, "stock_eu"), "101 acțiuni");
  assert.equal(qtyWithUnits(120, "stock_ro"), "120 de acțiuni");
  assert.equal(qtyWithUnits(1000, "stock_ro"), "1.000 de acțiuni");
  assert.equal(qtyWithUnits(805.63, "stock_ro"), "805,63 acțiuni");
  assert.equal(qtyWithUnits(0.13, "crypto"), "0,13 unități");
});

// Same contract as format.parseNum(str, hint?) in the final foundation.
test("parseNum: comma decimal, dot thousands, ambiguous lone dot resolved by the hint", () => {
  assert.equal(parseNum("138,40"), 138.4);
  assert.equal(parseNum("1,5"), 1.5);
  assert.equal(parseNum("1.234,56"), 1234.56);
  assert.equal(parseNum("1.234.567,89"), 1234567.89);
  assert.equal(parseNum("1.000"), 1000); // lone dot + exactly 3 digits: thousands without a hint
  assert.equal(parseNum("1.234", 1.5), 1.234); // ... else the reading closer to the hint
  assert.equal(parseNum("1.234", 1300), 1234);
  assert.equal(parseNum("2.500", 1000), 2500); // closer as a ratio, not as a difference
  assert.equal(parseNum("1.087", 1.087), 1.087);
  assert.equal(parseNum("1.234.567"), 1234567);
  assert.equal(parseNum("1.33"), 1.33);
  assert.equal(parseNum("0.125"), 0.125); // a leading 0 is never a thousands group
  assert.equal(parseNum("1234.567"), 1234.567); // nor is a 4-digit group
  assert.equal(parseNum("1.2345"), 1.2345);
});

test("parseNum: spaces, signs and invalid input", () => {
  assert.equal(parseNum(" 42 "), 42);
  assert.equal(parseNum(" 42 "), 42);
  assert.equal(parseNum("1 234,5"), 1234.5);
  assert.equal(parseNum("−5"), -5);
  assert.equal(parseNum("-2,5"), -2.5);
  assert.equal(parseNum("+5"), 5);
  assert.equal(parseNum(7.5), 7.5);
  assert.equal(parseNum("1,234.56"), null); // a dot after the decimal comma
  assert.equal(parseNum("12.34,5"), null); // thousands groups have 3 digits
  assert.equal(parseNum("1,2,3"), null);
  assert.equal(parseNum("1.23.456"), null);
  assert.equal(parseNum(""), null);
  assert.equal(parseNum("abc"), null);
  assert.equal(parseNum("12abc"), null);
  assert.equal(parseNum("1e3"), null);
  assert.equal(parseNum(null), null);
});

test("isoDateRo gives the Bucharest calendar date", () => {
  assert.equal(isoDateRo(Date.parse("2026-12-06T22:30:00Z")), "2026-12-07");
  assert.equal(isoDateRo(Date.parse("2026-07-01T20:59:00Z")), "2026-07-01");
  assert.equal(isoDateRo(Date.parse("2026-07-01T21:00:00Z")), "2026-07-02");
});

test("searchInstruments: symbol first, names without diacritics, Romanian aliases", () => {
  const rows = [
    { s: "NVDA", n: "Nvidia" }, { s: "NESN.SW", n: "Nestlé" }, { s: "TLV.RO", n: "Banca Transilvania" },
    { s: "4GLD.DE", n: "Xetra-Gold (aur fizic)" }, { s: "GC=F", n: "Aur" }, { s: "SNP.RO", n: "OMV Petrom" },
    { s: "BTC-USD", n: "Bitcoin" }, { s: "AMD", n: "Advanced Micro Devices" }, { s: "SAP.DE", n: "SAP" },
  ];
  assert.deepEqual(searchInstruments(rows, "nv").map((r) => r.s), ["NVDA"]);
  assert.deepEqual(searchInstruments(rows, "nestle").map((r) => r.s), ["NESN.SW"]);
  assert.deepEqual(searchInstruments(rows, "TRANSILVANIA").map((r) => r.s), ["TLV.RO"]);
  assert.equal(searchInstruments(rows, "aur")[0].s, "GC=F");
  assert.ok(searchInstruments(rows, "aur").some((r) => r.s === "4GLD.DE"));
  assert.equal(searchInstruments(rows, "sap")[0].s, "SAP.DE");
  assert.deepEqual(searchInstruments(rows, "bitcoin").map((r) => r.s), ["BTC-USD"]);
  assert.deepEqual(searchInstruments(rows, "  "), []);
  assert.equal(searchInstruments(rows, "a", 3).length, 3);
});
