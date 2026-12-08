// Advice for the owner's positions (rules v3), plus the small pure helpers the Azi /
// Pozițiile mele / Setări views share (prices, currency conversion, risk-based size, number
// input, symbol search). Pure functions: no DOM, safe in node.
// advisePosition() is ported to Python in M3 (engine/trader/positions.py);
// engine/tests/fixtures/position_cases.json (with reason_ro) keeps both identical.
import { num, plural, partsRo, fold } from "./format.js";

/** Position actions, most urgent first. */
export const ACTIONS = ["IEȘI", "IA PROFIT PARȚIAL", "MUTĂ STOP-UL", "PĂSTREAZĂ"];

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const isPos = (x) => isNum(x) && x > 0;

// ---- prices ---------------------------------------------------------------------------------

/**
 * Decimals for a price, the same as format.price(x, cls): without a class >= 1 -> 2,
 * >= 0.01 -> 4, else 6; forex -> 4 below 20, else 2; other classes -> 2 from 1 up, below 1
 * four significant digits (at most 6 decimals).
 */
export function priceDecimals(x, cls) {
  const a = Math.abs(x);
  if (!isNum(a) || a === 0) return 2;
  if (cls == null || cls === "") return a >= 1 ? 2 : a >= 0.01 ? 4 : 6;
  if (cls === "forex") return a < 20 ? 4 : 2;
  if (a >= 1) return 2;
  return Math.min(6, Math.max(2, 3 - Math.floor(Math.log10(a))));
}

/** A price in Romanian format with the class precision ("1,0860", "1.200,00"). */
export function fmtPrice(x, cls) {
  return num(x, priceDecimals(x, cls));
}

// x * 10^d without binary noise for ordinary decimals ("1.005e2" = 100.5 exactly).
const scaleUp = (x, d) => (/e/i.test(String(x)) ? x * 10 ** d : Number(`${x}e${d}`));

/**
 * Round a price to the class precision (the decimals fmtPrice shows): "nearest" (half away
 * from zero) or "down" (never above x; for stops, so a stored stop can't end up over the
 * suggested one). A float-noise tolerance keeps 103.19999999999999 at 103.2.
 */
export function roundPrice(x, cls, mode = "nearest") {
  if (!isNum(x)) return null;
  const d = priceDecimals(x, cls);
  const s = scaleUp(x, d);
  const r = mode === "down" ? Math.floor(s + 1e-7) : Math.sign(s) * Math.round(Math.abs(s));
  return Number(`${r}e-${d}`);
}

/**
 * A stored number for an input field, exactly (no display rounding), with a decimal comma:
 * an untouched field saves the same value. 10 significant digits drop float noise only.
 */
export function inputNum(x) {
  if (!isNum(x)) return "";
  let s = String(Number(x.toPrecision(10)));
  if (/e/i.test(s)) s = x.toFixed(12).replace(/0+$/, "").replace(/\.$/, "");
  return s.replace(".", ",");
}

// ---- advice (rules v3) ------------------------------------------------------------------------

// "2026-12-01" -> epoch seconds at 00:00 UTC of that date (null when not a valid date).
function dayEpoch(date) {
  const m = typeof date === "string" ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(date) : null;
  if (!m) return null;
  const ms = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const d = new Date(ms);
  if (d.getUTCMonth() !== Number(m[2]) - 1 || d.getUTCDate() !== Number(m[3])) return null;
  return ms / 1000;
}

// Highest daily close on or after the purchase date; the last price when no bar qualifies
// (bought after the last bar, or no/invalid date).
function highestCloseSince(bars, date, last) {
  const from = dayEpoch(date);
  const t = Array.isArray(bars?.t) ? bars.t : [];
  const c = Array.isArray(bars?.c) ? bars.c : [];
  let best = null;
  if (from != null) {
    for (let i = 0; i < t.length && i < c.length; i++) {
      if (isNum(t[i]) && t[i] >= from && isNum(c[i]) && (best == null || c[i] > best)) best = c[i];
    }
  }
  return best ?? last;
}

const validZones = (zones) => (Array.isArray(zones) ? zones : []).filter((z) => z && isNum(z.lo) && isNum(z.hi));

/**
 * The default stop when the owner gives none: 2 x ATR below the entry. Null without ATR, and
 * when that would not be above zero (an ATR of half the entry or more).
 */
export function defaultStop(entry, atr) {
  if (!isPos(entry) || !isPos(atr)) return null;
  const stop = entry - 2 * atr;
  return stop > 0 ? stop : null;
}

/**
 * The first target stored with a position when it is saved (v3), in order of preference:
 * 1. the plan's t1 (added from an instrument page), when above the entry;
 * 2. the lowest zone lo >= entry + R0, where R0 = entry - stop;
 * 3. entry + 2·R0;
 * 4. when R0 is unknown (no stop, or a stop at or above the entry): the lowest zone above
 *    the entry, or null.
 */
export function positionT1({ entry, stop, zones, planT1 } = {}) {
  if (!isPos(entry)) return null;
  if (isNum(planT1) && planT1 > entry) return planT1;
  const los = validZones(zones).map((z) => z.lo).sort((a, b) => a - b);
  const r0 = isNum(stop) && stop < entry ? entry - stop : null;
  if (r0 != null) return los.find((lo) => lo >= entry + r0) ?? entry + 2 * r0;
  return los.find((lo) => lo > entry) ?? null;
}

/**
 * Advice for one position.
 *   pos:  {symbol, entry, qty, date: "YYYY-MM-DD", stop: number|null, t1?: number|null}
 *         t1 is stored at save (null once the partial profit is taken); a position saved
 *         before v3 (no t1 key) uses the lowest zone above the entry.
 *   inst: instrument JSON (schema v1): class, atr, last, bars{t,c}, levels.zones, advice{verdict, confidence}
 * -> {action, stopNow, stopSuggested, target, plAbs, plPct, reason_ro}; target is t1. Null when
 *    the position has no entry price or the instrument no last price. Without ATR there is no
 *    stop suggestion (stopSuggested null). Without a stored stop, stopNow is defaultStop(): null
 *    without ATR or when 2 x ATR is not under the entry, and the advice then asks for a stop.
 */
export function advisePosition(pos, inst) {
  if (!pos || !inst) return null;
  const { entry } = pos;
  const { last } = inst;
  if (!isPos(entry) || !isPos(last)) return null;
  const atr = isPos(inst.atr) ? inst.atr : null;
  const cls = inst.class;
  const px = (x) => fmtPrice(x, cls);

  const stopNow = isNum(pos.stop) ? pos.stop : defaultStop(entry, atr);
  const zones = validZones(inst.levels?.zones);
  const t1 = pos.t1 === undefined ? positionT1({ entry, stop: null, zones }) : isNum(pos.t1) ? pos.t1 : null;

  let stopSuggested = null;
  if (atr != null) {
    const highestClose = highestCloseSince(inst.bars, pos.date, last);
    let support = null;
    for (const z of zones) if (z.hi < last && (support == null || z.hi > support.hi)) support = z;
    const supStop = support ? support.lo - 0.25 * atr : -Infinity;
    const trail = Math.min(Math.max(stopNow, highestClose - 2.5 * atr, supStop), last - 0.5 * atr);
    // stored as shown (class precision, rounded down) and never below the current stop
    stopSuggested = Math.max(stopNow, roundPrice(trail, cls, "down"));
  }

  const verdict = inst.advice?.verdict;
  const confidence = inst.advice?.confidence;
  let action;
  let reason;
  if (stopNow != null && last <= stopNow) {
    action = "IEȘI";
    reason = last < stopNow
      ? `Prețul a coborât sub stop-ul de la ${px(stopNow)}. Dacă stop-ul era pus la XTB, poziția s-a închis deja; altfel vinde acum.`
      : `Prețul a atins stop-ul de la ${px(stopNow)}.`;
  } else if (verdict === "VINDE" && (confidence === "ridicată" || confidence === "medie")) {
    action = "IEȘI";
    reason = "Analiza s-a întors: VINDE.";
  } else if (t1 != null && last >= t1) {
    action = "IA PROFIT PARȚIAL";
    // the stop goes up to the entry, never down to it
    reason = stopNow != null && stopNow >= entry
      ? `Ținta de la ${px(t1)} a fost atinsă: vinde jumătate. Păstrează stop-ul la ${px(stopNow)}.`
      : `Ținta de la ${px(t1)} a fost atinsă: vinde jumătate și mută stop-ul la prețul de intrare.`;
  } else if (stopSuggested != null && stopSuggested - stopNow >= 0.5 * atr) {
    action = "MUTĂ STOP-UL";
    reason = `Mută stop-ul la ${px(stopSuggested)}.`;
  } else {
    action = "PĂSTREAZĂ";
    const keep = stopNow != null ? `Păstrează stop-ul la ${px(stopNow)}.` : "Pune un stop-loss la XTB și adaugă-l aici.";
    if (verdict === "FĂRĂ ANALIZĂ") reason = `Nu există analiză nouă pentru acest instrument. ${keep}`;
    // VINDE with high or medium confidence is an exit (above); a low one, or none at all, is not a signal yet
    else if (verdict === "VINDE" && confidence === "scăzută") reason = `Analiza arată VINDE, dar cu încredere scăzută: încă nu e semnal de ieșire. ${keep}`;
    else if (verdict === "VINDE") reason = `Analiza arată VINDE, dar fără un nivel de încredere: încă nu e semnal de ieșire. ${keep}`;
    else reason = stopNow != null ? `Planul e valabil. Stop la ${px(stopNow)}.` : `Planul e valabil. ${keep}`;
  }

  return {
    action,
    stopNow,
    stopSuggested,
    target: t1,
    plAbs: isNum(pos.qty) ? (last - entry) * pos.qty : null,
    plPct: (last / entry - 1) * 100,
    reason_ro: reason,
  };
}

// ---- texts next to the advice -------------------------------------------------------------------

/**
 * The explanation under an advice. An exit says why (the stop was reached, with a loss or
 * protecting a gain, or the analysis turned to VINDE). A partial profit with the stop already
 * at or above the entry says to leave the stop where it is (the kb text says to move it to the
 * entry, which would lower it). Anything else: the kb text for the action (kb ui.json
 * position_actions), or null.
 */
export function adviceExplain(adv, entry, last, kbTexts) {
  if (!adv) return null;
  const raised = adv.stopNow != null && isNum(entry) && adv.stopNow >= entry;
  if (adv.action === "IEȘI") {
    if (adv.stopNow != null && isNum(last) && last <= adv.stopNow) {
      return raised
        ? "Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: stop-ul își face treaba și păstrează ce ai câștigat."
        : "Prețul a ajuns la stop. Vinde acum, fără să aștepți o revenire: o pierdere mică, acceptată la timp, face parte din plan.";
    }
    return "Analiza zilnică s-a întors pe VINDE. Vinde poziția acum, fără să aștepți o revenire.";
  }
  if (adv.action === "IA PROFIT PARȚIAL" && raised) {
    return "Prețul a atins prima țintă. Vinde o parte din poziție, de exemplu jumătate. Stop-ul e deja la prețul de intrare sau mai sus: lasă-l unde e, ca restul să nu mai poată ajunge pe pierdere.";
  }
  const t = kbTexts?.[adv.action];
  return typeof t === "string" && t ? t : null;
}

/** "o poziție", "2 poziții", "20 de poziții". */
export function positionsCount(n) {
  return n === 1 ? "o poziție" : plural(n, "poziție", "poziții");
}

/**
 * The line under the number of positions: how many need something done today; else how many
 * have no data and how many have old data (counted separately); else all is well.
 */
export function positionsStatus({ todo = 0, noData = 0, old = 0 } = {}) {
  if (todo > 0) return `La ${positionsCount(todo)} ai ceva de făcut azi`;
  const parts = [];
  if (noData > 0) parts.push(`la ${positionsCount(noData)} lipsesc datele`);
  if (old > 0) parts.push(`la ${positionsCount(old)} datele sunt vechi`);
  if (!parts.length) return "Toate își urmează planul";
  const s = `${parts.join(", ")}: verifică în XTB.`;
  return s[0].toUpperCase() + s.slice(1);
}

// ---- currency ---------------------------------------------------------------------------

/** Units of `cur` per 1 EUR from latest.fx ("GBp" = pence = GBP x 100); null when unknown. */
export function fxRate(cur, fx) {
  if (cur === "EUR") return 1;
  const r = cur === "GBp" || cur === "GBX" ? (isPos(fx?.GBP) ? fx.GBP * 100 : null) : fx?.[cur];
  return isPos(r) ? r : null;
}

/** Convert an amount between currencies through EUR; null when a rate is missing. */
export function convert(amount, from, to, fx) {
  if (!isNum(amount)) return null;
  if (from === to) return amount;
  const a = fxRate(from, fx);
  const b = fxRate(to, fx);
  return a && b ? (amount / a) * b : null;
}

// ---- sizing -------------------------------------------------------------------------------

/** Round down to 2 decimals (fractional shares at XTB), tolerant of float noise (0.29 -> 0.29). */
export function floor2(x) {
  return Math.floor(x * 100 + 1e-6) / 100;
}

/**
 * Quantity for a buy plan so that hitting the stop loses at most risk_pct of the account.
 *   settings: {account, currency, risk_pct}; plan: {entry, stop, cur}; fx: latest.fx
 * -> {qty, riskAcc (budget), riskInst, valueInst, valueAcc, lossAcc (loss at the stop for qty), capped}
 *    or null (no valid plan or missing exchange rate). When the position would cost more than
 *    the account, qty is capped to what the account can pay (capped = true).
 */
export function riskSize(settings, plan, fx) {
  const { account, currency, risk_pct: riskPct } = settings ?? {};
  const { entry, stop, cur } = plan ?? {};
  if (!isPos(account) || !isPos(riskPct) || !isPos(entry) || !isNum(stop) || !(entry > stop)) return null;
  const riskAcc = (account * riskPct) / 100;
  const riskInst = convert(riskAcc, currency, cur, fx);
  const accountInst = convert(account, currency, cur, fx);
  if (riskInst == null || accountInst == null) return null;
  const perUnit = entry - stop;
  let qty = floor2(riskInst / perUnit);
  let capped = false;
  if (qty * entry > accountInst) {
    qty = floor2(accountInst / entry);
    capped = true;
  }
  const valueInst = qty * entry;
  return {
    qty,
    riskAcc,
    riskInst,
    valueInst,
    valueAcc: convert(valueInst, cur, currency, fx),
    lossAcc: convert(qty * perUnit, cur, currency, fx),
    capped,
  };
}

/** "1,29" / "5" / "42,5": a quantity with at most 2 decimals, no trailing zeros. */
export function qtyText(q) {
  if (!isNum(q)) return "—";
  return num(q, Math.abs(q) < 0.01 && q !== 0 ? 6 : 2).replace(/,?0+$/, "");
}

/**
 * "1 acțiune", "1,58 unități", "34 de acțiuni": a quantity with its unit (stocks: acțiuni,
 * anything else: unități), with "de" for whole numbers ending in 00 or 20–99 (Romanian rule).
 */
export function qtyWithUnits(q, cls) {
  const stock = typeof cls === "string" && cls.startsWith("stock");
  if (q === 1) return `1 ${stock ? "acțiune" : "unitate"}`;
  const r = Math.abs(q) % 100;
  const de = Number.isInteger(q) && Math.abs(q) >= 20 && (r === 0 || r >= 20);
  return `${qtyText(q)} ${de ? "de " : ""}${stock ? "acțiuni" : "unități"}`;
}

// ---- form input ---------------------------------------------------------------------------

/**
 * Number typed by a person (same contract as format.parseNum(str, hint?)):
 * - spaces (also NBSP and thin spaces) are ignored; "-", "−" or "+" may lead;
 * - "." and ",": the dots group thousands (by 3), the comma is the decimal mark ("1.234,56");
 * - only ",": decimal mark ("138,40");
 * - only ".": thousands when several dots separate groups of 3 ("1.234.567"), or a lone dot
 *   followed by exactly 3 digits ("1.000"). That lone-dot case is ambiguous: with a numeric
 *   hint (e.g. the last price) the reading closer to the hint wins (closer as a ratio).
 *   Otherwise the dot is a decimal point ("1.33", "0.125", "1234.567").
 * Empty or invalid input -> null.
 */
export function parseNum(s, hint) {
  if (typeof s === "number") return Number.isFinite(s) ? s : null;
  if (typeof s !== "string") return null;
  let t = s.replace(/[\s   ]/g, "");
  let sign = "";
  if (/^[-−]/.test(t)) {
    sign = "-";
    t = t.slice(1);
  } else if (t.startsWith("+")) {
    t = t.slice(1);
  }
  if (!t || !/^[\d.,]+$/.test(t)) return null;
  let norm;
  if (t.includes(".") && t.includes(",")) {
    const m = /^(\d{1,3}(?:\.\d{3})+),(\d*)$/.exec(t);
    if (!m) return null;
    norm = `${m[1].replace(/\./g, "")}.${m[2]}`;
  } else if (t.includes(",")) {
    if (t.indexOf(",") !== t.lastIndexOf(",")) return null;
    norm = t.replace(",", ".");
  } else if (t.indexOf(".") !== t.lastIndexOf(".")) {
    if (!/^\d{1,3}(?:\.\d{3})+$/.test(t)) return null;
    norm = t.replace(/\./g, "");
  } else if (/^[1-9]\d{0,2}\.\d{3}$/.test(t)) {
    const thousands = Number(t.replace(".", ""));
    const decimal = Number(t);
    const ref = isPos(Math.abs(hint)) ? Math.abs(hint) : null;
    const dist = (x) => Math.abs(Math.log(x / ref));
    norm = String(ref != null && dist(decimal) < dist(thousands) ? decimal : thousands);
  } else {
    norm = t;
  }
  if (!/^(\d+\.?\d*|\.\d+)$/.test(norm)) return null;
  const v = Number(sign + norm);
  return Number.isFinite(v) ? v : null;
}

/** "YYYY-MM-DD" of an instant on the Bucharest calendar (default: now). */
export function isoDateRo(ms = Date.now()) {
  const p = partsRo(ms);
  if (!p) return null;
  return `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`;
}

// ---- symbol search (same idea as Caută) -----------------------------------------------------

const ALIASES = {
  aur: "GC=F", argint: "SI=F", petrol: "CL=F", bitcoin: "BTC-USD", ethereum: "ETH-USD",
  dolar: "DX-Y.NYB", euro: "EURUSD=X",
};

/**
 * Rows of latest.instruments matching a query on symbol or name, ignoring case and
 * diacritics, best first: exact symbol, Romanian alias (aur -> GC=F), symbol prefix,
 * name prefix, a word of the name, anywhere in the name, anywhere in the symbol.
 */
export function searchInstruments(rows, query, limit = 8) {
  const q = fold(query);
  if (!q || !Array.isArray(rows)) return [];
  const alias = ALIASES[q] ?? null;
  const hits = [];
  rows.forEach((r, i) => {
    if (!r || typeof r.s !== "string") return;
    const sym = fold(r.s);
    const base = sym.replace(/^\^/, "").split(/[.=]/)[0];
    const name = fold(r.n);
    let score = null;
    if (sym === q || base === q) score = 0;
    else if (alias === r.s) score = 1;
    else if (sym.startsWith(q) || base.startsWith(q)) score = 2;
    else if (name.startsWith(q)) score = 3;
    else if (name.split(/[^a-z0-9]+/).some((w) => w.startsWith(q))) score = 4;
    else if (name.includes(q)) score = 5;
    else if (sym.includes(q)) score = 6;
    if (score != null) hits.push({ r, score, i });
  });
  hits.sort((a, b) => a.score - b.score || a.i - b.i);
  return hits.slice(0, limit).map((x) => x.r);
}
