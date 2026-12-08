import test from "node:test";
import assert from "node:assert/strict";
import { positionSize } from "../lib/sizing.js";

const fx = { EUR: 1, USD: 1.1, RON: 5, GBP: 0.85 };
test("risk 1% of 1000 EUR on a USD stock", () => {
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 8.5, entry: 138.4, instCcy: "USD", fx });
  assert.equal(r.riskAmountAcc, 10);
  assert.ok(Math.abs(r.riskAmountInst - 11) < 1e-9);
  assert.equal(r.qty, 1.29);            // floor2(11 / 8.5)
  assert.equal(r.capped, false);
});
test("account in RON", () => {
  const r = positionSize({ account: 5000, accountCcy: "RON", riskPct: 1, riskPerUnit: 2, entry: 50, instCcy: "EUR", fx });
  assert.equal(r.riskAmountAcc, 50);    // 1% of 5000 lei
  assert.ok(Math.abs(r.riskAmountInst - 10) < 1e-9);  // 50 lei = 10 EUR
  assert.equal(r.qty, 5);
});
test("pence instruments", () => {
  // entry 1250 p (plan text: 2500 p). At 2500 p, 42.5 shares cost £1.062,50 ≈ 1.250 € > the 1.000 € account,
  // so the cap contract (next test) gives 34; that case is covered by "pence position larger than the account".
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 20, entry: 1250, instCcy: "GBp", fx });
  assert.ok(Math.abs(r.riskAmountInst - 850) < 1e-9);  // 10 EUR = 8.5 GBP = 850 pence
  assert.equal(r.qty, 42.5);
});
test("capped when position value exceeds the account", () => {
  const r = positionSize({ account: 100, accountCcy: "EUR", riskPct: 2, riskPerUnit: 0.5, entry: 100, instCcy: "EUR", fx });
  assert.equal(r.capped, true);
  assert.equal(r.qty, 1);
});

// ---- additional cases ---------------------------------------------------------------

import { convert, rate, unitOf, amountText, parseNum } from "../lib/sizing.js";

test("pence position larger than the account is capped at what the account can pay", () => {
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 20, entry: 2500, instCcy: "GBp", fx });
  assert.equal(r.idealQty, 42.5);       // 850 p / 20 p
  assert.equal(r.capped, true);         // 42.5 × £25 = £1.062,50 ≈ 1.250 € > 1.000 €
  assert.equal(r.maxQty, 34);           // 1.000 € = 85.000 p; 85.000 / 2.500
  assert.equal(r.qty, 34);
  assert.ok(Math.abs(r.valueAcc - 1000) < 1e-9);
  assert.ok(Math.abs(r.lossAcc - 8) < 1e-9);   // 34 × 20 p = 680 p = 8 €
});

test("value and loss at the stop are reported for the final quantity", () => {
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 8.5, entry: 138.4, instCcy: "USD", fx });
  assert.ok(Math.abs(r.valueInst - 1.29 * 138.4) < 1e-9);
  assert.ok(Math.abs(r.valueAcc - (1.29 * 138.4) / 1.1) < 1e-9);
  assert.ok(Math.abs(r.lossInst - 1.29 * 8.5) < 1e-9);
  assert.ok(r.lossAcc <= r.riskAmountAcc);      // rounding down never risks more than chosen
  assert.equal(r.maxQty, 7.94);                 // 1.100 $ / 138,4
});

test("rounding down keeps exact hundredths despite binary noise", () => {
  // 1.15 * 100 = 114.99999999999999 in floating point; the result must stay 1.15, not 1.14
  const r = positionSize({ account: 100, accountCcy: "EUR", riskPct: 1.15, riskPerUnit: 1, entry: 10, instCcy: "EUR", fx });
  assert.equal(r.qty, 1.15);
  const r2 = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 3, entry: 50, instCcy: "EUR", fx });
  assert.equal(r2.qty, 3.33);           // 10 / 3 = 3.333… -> 3.33
});

test("not capped when the position fits exactly", () => {
  const r = positionSize({ account: 100, accountCcy: "EUR", riskPct: 1, riskPerUnit: 1, entry: 100, instCcy: "EUR", fx });
  assert.equal(r.qty, 1);
  assert.equal(r.capped, false);
});

test("US cents (USX) convert through USD", () => {
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 50, entry: 1000, instCcy: "USX", fx });
  assert.ok(Math.abs(r.riskAmountInst - 1100) < 1e-9);  // 10 € = 11 $ = 1.100 cents
  assert.equal(r.qty, 22);
});

test("invalid input or an unknown currency rate -> null", () => {
  const base = { account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 8.5, entry: 138.4, instCcy: "USD", fx };
  assert.equal(positionSize({ ...base, riskPerUnit: 0 }), null);
  assert.equal(positionSize({ ...base, entry: -1 }), null);
  assert.equal(positionSize({ ...base, account: NaN }), null);
  assert.equal(positionSize({ ...base, riskPct: null }), null);
  assert.equal(positionSize({ ...base, instCcy: "JPY" }), null);       // no JPY rate in fx
  assert.equal(positionSize({ ...base, fx: null }), null);
  assert.equal(positionSize(), null);
});

test("currency helpers", () => {
  assert.deepEqual(unitOf("GBp"), { base: "GBP", factor: 100 });
  assert.deepEqual(unitOf("USD"), { base: "USD", factor: 1 });
  assert.equal(rate("EUR", {}), 1);
  assert.equal(rate("GBp", fx), 85);
  assert.equal(rate("CHF", fx), null);
  assert.equal(convert(10, "EUR", "EUR", null), 10);
  assert.ok(Math.abs(convert(50, "RON", "USD", fx) - 11) < 1e-9);
  assert.equal(convert(10, "EUR", "XYZ", fx), null);
  assert.equal(amountText(850, "GBp"), "£8,50");
  assert.equal(amountText(10, "USD"), "$10,00");
  assert.equal(amountText(10, "EUR"), "10,00 €");
});

test("numbers typed the Romanian way", () => {
  assert.equal(parseNum("1.000"), 1000);                 // single dot + 3 digits: thousands
  assert.equal(parseNum("1.234.567"), 1234567);
  assert.equal(parseNum("1.234,56"), 1234.56);
  assert.equal(parseNum("0,5"), 0.5);
  assert.equal(parseNum(",5"), 0.5);
  assert.equal(parseNum("2.5"), 2.5);                     // any other single dot: decimal
  assert.equal(parseNum("138.40"), 138.4);
  assert.equal(parseNum("0.500"), 0.5);                   // "0." is never a thousands group
  assert.equal(parseNum(" 1\u00a0000 "), 1000);      // NBSP
  assert.equal(parseNum("1\u202f234,5"), 1234.5);    // narrow no-break space
  assert.equal(parseNum("1\u2009000"), 1000);        // thin space
  assert.equal(parseNum("\u22123,5"), -3.5);         // U+2212 minus
  assert.equal(parseNum("-3.5"), -3.5);
  assert.equal(parseNum("138,40"), 138.4);
  assert.equal(parseNum(12), 12);
  assert.equal(parseNum(NaN), null);
  assert.equal(parseNum(""), null);
  assert.equal(parseNum("  "), null);
  assert.equal(parseNum("-"), null);
  assert.equal(parseNum("abc"), null);
  assert.equal(parseNum("12a"), null);
  assert.equal(parseNum("1,2,3"), null);                  // several commas
  assert.equal(parseNum("1.23.4"), null);                 // dots that do not group by 3
  assert.equal(parseNum("1,234.56"), null);               // comma before the dot: not Romanian
  assert.equal(parseNum(null), null);
});

test("an ambiguous single dot follows the hint", () => {
  assert.equal(parseNum("2.650", 2650), 2650);            // pence price near 2.650
  assert.equal(parseNum("1.050", 1.04), 1.05);            // EUR/USD-like price near 1,04
  assert.equal(parseNum("138.400", 138), 138.4);
  assert.equal(parseNum("1.000", 1.34), 1);               // quantity near 1,34
  assert.equal(parseNum("1.000", 900), 1000);
  assert.equal(parseNum("1.000", null), 1000);            // no hint: thousands
  assert.equal(parseNum("1.234.567", 1.2), 1234567);      // not ambiguous: the hint is ignored
  assert.equal(parseNum("2,5", 2500), 2.5);
});

// ---- quantity step by asset class (XTB fractional shares, BVB whole shares, crypto) -----------

import { qtyStep, qtyDecimals } from "../lib/sizing.js";

test("quantity step by class", () => {
  assert.equal(qtyStep("crypto"), 0.0001);
  assert.equal(qtyStep("stock_us"), 0.01);
  assert.equal(qtyStep("stock_eu"), 0.01);
  assert.equal(qtyStep("etf"), 0.01);
  assert.equal(qtyStep("stock_ro"), 1);
  assert.equal(qtyStep(undefined), 0.01);
  assert.equal(qtyDecimals("crypto"), 4);
  assert.equal(qtyDecimals("stock_us"), 2);
  assert.equal(qtyDecimals("stock_ro"), 0);
});

test("crypto is sized in steps of 0,0001", () => {
  // BTC at 47.270 € with a 5% stop: 1% of 1.000 € = 10 €; 10 / 2.363,50 = 0,00423 -> 0,0042
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 47270 * 0.05, entry: 47270, instCcy: "EUR", fx, step: qtyStep("crypto") });
  assert.equal(r.qty, 0.0042);
  assert.equal(r.step, 0.0001);
});

test("Bucharest stocks are sized in whole shares", () => {
  // SNP at 1,33 lei, stop 0,06 lei away: 10 € = 50 lei; 50 / 0,06 = 833,3 -> 833 shares
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 0.06, entry: 1.33, instCcy: "RON", fx, step: qtyStep("stock_ro") });
  assert.equal(r.qty, 833);
  assert.ok(Number.isInteger(r.qty) && Number.isInteger(r.maxQty));
});

test("a size under the step comes out as 0 (nothing to buy)", () => {
  // 50 lei of risk, 60 lei per share to the stop: 0,83 of a share, and BVB has no fractions
  const r = positionSize({ account: 1000, accountCcy: "EUR", riskPct: 1, riskPerUnit: 60, entry: 190, instCcy: "RON", fx, step: 1 });
  assert.equal(r.qty, 0);
  assert.equal(r.lossAcc, 0);
});

// ---- position record (position advice v3, rule 1): plan target and a default stop ------------

import { priceDecimals, defaultStop, positionRecord } from "../lib/sizing.js";

test("price decimals by class (forex under 20 keeps 4)", () => {
  assert.equal(priceDecimals(129.92, "stock_us"), 2);
  assert.equal(priceDecimals(1.07, "forex"), 4);
  assert.equal(priceDecimals(149.4, "forex"), 2);
  assert.equal(priceDecimals(0.0103, "crypto"), 4);
  assert.equal(priceDecimals(0.0012, "crypto"), 6);
});

test("default stop: 2 × ATR under the entry, rounded down", () => {
  assert.equal(defaultStop(138, 4.03904, "stock_us"), 129.92);     // 129,92192 -> 129,92
  assert.equal(defaultStop(1.087, 0.00741998, "forex"), 1.0721);   // 1,07216 -> 1,0721 (4 decimals)
  assert.equal(defaultStop(151.2, 0.9, "forex"), 149.4);           // USD/JPY: 2 decimals
  assert.equal(defaultStop(0.0123, 0.001, "crypto"), 0.0103);      // under 1: 4 decimals
  assert.equal(defaultStop(2650, 78.0231, "stock_eu"), 2493.95);   // pence: 2.493,9538 -> 2.493,95
  assert.equal(defaultStop(10, 6, "stock_us"), null);              // it would be under zero
  assert.equal(defaultStop(138, null, "stock_us"), null);          // no ATR
});

test("a new position keeps the plan's first target and always gets a stop when it can", () => {
  const plan = { entry: 138, stop: 129.92, t1: 151.73 };
  const typed = positionRecord({ id: "p1", symbol: "NVDA", entry: 138, qty: 1.34, date: "2026-12-07", stop: 130, plan, atr: 4.03904, cls: "stock_us" });
  assert.deepEqual(typed, { id: "p1", symbol: "NVDA", entry: 138, qty: 1.34, date: "2026-12-07", stop: 130, t1: 151.73 });
  const empty = positionRecord({ id: "p2", symbol: "NVDA", entry: 140, qty: 1, date: "2026-12-07", stop: null, plan, atr: 4.03904, cls: "stock_us" });
  assert.equal(empty.stop, 131.92);                                // 140 − 8,07808 = 131,92192 -> 131,92
  assert.equal(empty.t1, 151.73);
  const noPlan = positionRecord({ id: "p3", symbol: "MSFT", entry: 500, qty: 0.5, date: "2026-12-01", stop: null, plan: null, atr: 11.27, cls: "stock_us" });
  assert.equal(noPlan.t1, null);
  assert.equal(noPlan.stop, 477.46);                               // 500 − 22,54
  const noAtr = positionRecord({ id: "p4", symbol: "XYZ", entry: 10, qty: 1, date: "2026-12-01", stop: null, plan: { t1: null }, atr: null, cls: "stock_us" });
  assert.equal(noAtr.stop, null);
  assert.equal(noAtr.t1, null);
});
