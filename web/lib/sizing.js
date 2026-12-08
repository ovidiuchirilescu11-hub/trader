// Position sizing and currency helpers. Pure functions: no DOM, safe in node.
//
// fx is latest.fx: units of each currency per 1 EUR ({EUR: 1, USD: 1.087, RON: 5.347, …}).
// Some exchanges quote in a sub-unit: "GBp"/"GBX" = pence (GBP × 100, London), "USX" = US cents,
// "ZAc" = South African cents, "ILA" = Israeli agorot. Amounts in those are converted through
// their main currency.
import { money } from "./format.js";

const SUBUNITS = {
  GBp: ["GBP", 100], GBX: ["GBP", 100], USX: ["USD", 100], ZAc: ["ZAR", 100], ZAC: ["ZAR", 100], ILA: ["ILS", 100],
};

const fin = (x) => typeof x === "number" && Number.isFinite(x);

/**
 * Smallest quantity that can be bought, by asset class: crypto 0,0001; Bucharest stocks (BVB)
 * whole shares; other stocks and ETFs 0,01 (XTB fractional shares).
 */
export function qtyStep(cls) {
  if (cls === "crypto") return 0.0001;
  if (cls === "stock_ro") return 1;
  return 0.01;
}

/** Decimals that match the class's quantity step (crypto 4, BVB 0, others 2). */
export function qtyDecimals(cls) {
  return stepDecimals(qtyStep(cls));
}

const stepDecimals = (step) => (step >= 1 ? 0 : Math.max(0, Math.round(-Math.log10(step))));

// Round down to the step (a power of ten). The epsilon absorbs binary noise such as
// 128.99999999999997 for an exact 129, so an exact result is never cut by one step.
function floorTo(x, decimals) {
  const f = 10 ** decimals;
  return Math.floor(x * f + 1e-9) / f;
}

/** Quote currency -> {base, factor}: "GBp" -> {base: "GBP", factor: 100}, "USD" -> {base: "USD", factor: 1}. */
export function unitOf(cur) {
  const s = SUBUNITS[cur];
  if (s) return { base: s[0], factor: s[1] };
  return { base: String(cur ?? "").toUpperCase(), factor: 1 };
}

/** Units of `cur` per 1 EUR (sub-units included: GBp = GBP × 100), or null when the rate is unknown. */
export function rate(cur, fx) {
  const { base, factor } = unitOf(cur);
  if (!base) return null;
  const r = base === "EUR" ? 1 : fx?.[base];
  return fin(r) && r > 0 ? r * factor : null;
}

/** Convert an amount between two currencies through EUR; null when a rate is missing. */
export function convert(amount, from, to, fx) {
  if (!fin(amount)) return null;
  if (from === to) return amount;
  const a = rate(from, fx);
  const b = rate(to, fx);
  return a && b ? (amount / a) * b : null;
}

/**
 * How much to buy so that hitting the stop loses at most riskPct % of the account.
 *   account, accountCcy   the trading account (accountCcy "EUR" | "RON" | "USD")
 *   riskPct               risk per trade in percent (1 = 1%)
 *   riskPerUnit, entry    plan values in the instrument currency (entry − stop, entry price)
 *   instCcy, fx           instrument quote currency and latest.fx
 *   step                  smallest tradable quantity (qtyStep(class); default 0,01)
 * -> {riskAmountAcc, riskAmountInst, qty, valueInst, valueAcc, capped, maxQty,
 *     idealQty, lossInst, lossAcc, step}
 * qty is rounded down to the step; 0 means less than one step (too little to buy). No leverage:
 * when the ideal position costs more than the account, capped = true and qty = maxQty (the most
 * the account can pay for).
 * lossInst/lossAcc: what hitting the stop costs with the final qty (≤ the risk amount).
 * Returns null when an input is missing or not positive, or a currency rate is unknown.
 */
export function positionSize({ account, accountCcy = "EUR", riskPct, riskPerUnit, entry, instCcy, fx, step = 0.01 } = {}) {
  if (![account, riskPct, riskPerUnit, entry, step].every((x) => fin(x) && x > 0)) return null;
  const dec = stepDecimals(step);
  const riskAmountAcc = (account * riskPct) / 100;
  const riskAmountInst = convert(riskAmountAcc, accountCcy, instCcy, fx);
  const accountInst = convert(account, accountCcy, instCcy, fx);
  if (riskAmountInst == null || accountInst == null) return null;

  const idealQty = floorTo(riskAmountInst / riskPerUnit, dec);
  const maxQty = floorTo(accountInst / entry, dec);
  const idealValueAcc = convert(idealQty * entry, instCcy, accountCcy, fx);
  const capped = idealValueAcc > account * (1 + 1e-9);
  const qty = capped ? maxQty : idealQty;
  const valueInst = qty * entry;
  const lossInst = qty * riskPerUnit;
  return {
    riskAmountAcc,
    riskAmountInst,
    qty,
    valueInst,
    valueAcc: convert(valueInst, instCcy, accountCcy, fx),
    capped,
    maxQty,
    idealQty,
    lossInst,
    lossAcc: convert(lossInst, instCcy, accountCcy, fx),
    step,
  };
}

/**
 * Decimals of a price as format.price shows it: 2 from 1 up, 4 from 0,01, otherwise 6; forex
 * rates under 20 (EUR/USD 1,0870) always get 4.
 */
export function priceDecimals(x, cls) {
  const a = Math.abs(x);
  if (cls === "forex" && a < 20) return 4;
  return a >= 1 ? 2 : a >= 0.01 ? 4 : 6;
}

/**
 * Stop 2 × ATR under the entry, rounded down to the price's decimals (a little more room, never
 * less). null when there is no ATR or the stop would not be above zero.
 */
export function defaultStop(entry, atr, cls) {
  if (!(fin(entry) && entry > 0 && fin(atr) && atr > 0)) return null;
  const raw = entry - 2 * atr;
  if (!(raw > 0)) return null;
  const stop = floorTo(raw, priceDecimals(raw, cls));
  return stop > 0 ? stop : null;
}

/**
 * The position saved by "Adaugă la pozițiile mele" (position advice v3, rule 1): the typed values,
 * the plan's first target (null without one) and, when no stop was typed, defaultStop().
 */
export function positionRecord({ id, symbol, entry, qty, date, stop = null, plan = null, atr = null, cls } = {}) {
  return {
    id, symbol, entry, qty, date,
    stop: fin(stop) ? stop : defaultStop(entry, atr, cls),
    t1: fin(plan?.t1) ? plan.t1 : null,
  };
}

/** Money in a quote currency; sub-units are shown in the main unit (85000 GBp -> "£850,00"). */
export function amountText(x, cur) {
  const { base, factor } = unitOf(cur);
  if (factor === 1) return money(x, cur);
  return money(fin(x) ? x / factor : x, base);
}

/**
 * Parse a number typed by a Romanian user (local until format.parseNum lands; same contract).
 * - Spaces are ignored (NBSP and thin spaces too); "-" or "−" make it negative.
 * - "." and ",": the dots group thousands, the comma is the decimal mark ("1.234,56").
 * - Only ",": decimal mark ("0,5"). Several commas are invalid.
 * - Only ".": thousands when several dots separate groups of 3 ("1.234.567") or when a single
 *   dot is followed by exactly 3 digits ("1.000"). That single-dot case is ambiguous: with a
 *   numeric hint (e.g. the last price) the reading closer to the hint wins ("2.650" near 2650 ->
 *   2650, "1.050" near 1.04 -> 1.05). A leading "0." is always decimal ("0.500" -> 0.5).
 *   Any other single dot is a decimal point ("2.5", "138.40").
 * Returns null for empty or invalid input.
 */
export function parseNum(s, hint) {
  if (typeof s === "number") return Number.isFinite(s) ? s : null;
  if (typeof s !== "string") return null;
  let t = s.replace(/\s+/g, "");
  let neg = false;
  if (t[0] === "-" || t[0] === "−") {
    neg = true;
    t = t.slice(1);
  }
  if (!t) return null;
  let v;
  const dot = t.includes(".");
  const comma = t.includes(",");
  if (dot && comma) {
    if (!/^\d{1,3}(\.\d{3})*,\d*$/.test(t)) return null;
    v = Number(t.replace(/\./g, "").replace(",", "."));
  } else if (comma) {
    if (!/^(\d+,\d*|,\d+)$/.test(t)) return null;
    v = Number(t.replace(",", "."));
  } else if (dot) {
    if (/^\d{1,3}(\.\d{3}){2,}$/.test(t)) {
      v = Number(t.replace(/\./g, ""));
    } else if (/^[1-9]\d{0,2}\.\d{3}$/.test(t)) {
      const thousands = Number(t.replace(".", ""));
      const decimal = Number(t);
      v = fin(hint) && Math.abs(decimal - hint) < Math.abs(thousands - hint) ? decimal : thousands;
    } else if (/^(\d+\.\d*|\.\d+)$/.test(t)) {
      v = Number(t);
    } else return null;
  } else {
    if (!/^\d+$/.test(t)) return null;
    v = Number(t);
  }
  if (!Number.isFinite(v)) return null;
  return neg ? -v : v;
}
