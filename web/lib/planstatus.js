// Live plan and position status (M3 T10a, live analysis Level 2): what the live price means right now for a position
// the owner holds, or for a buy plan, by the rules of web/lib/positions.js. Pure: no DOM, nothing stored.
//
// The daily verdict stays on closed candles; this only places the live price against the levels the daily analysis
// set (stop, entry, targets). For a held position the decision is advisePosition's own at the live price, so the
// live line can never contradict the advice rules: a stop is an exit, t1 is "sell half", a VINDE with medium or high
// confidence is an exit. The trailing-stop move (MUTĂ STOP-UL) is left to the daily advice: it rests on daily closes.
import { advisePosition, fmtPrice } from "./positions.js";
import { num } from "./format.js";

/** Every code planStatus returns. */
export const STATUS_CODES = Object.freeze([
  // a position the owner holds
  "stop", "exit", "t1", "t2", "near_stop", "no_stop", "in_play",
  // a buy plan
  "invalid", "late", "entry", "above",
]);

// Near the stop: within half an ATR of it, the unit positions.js uses for its stop moves.
const NEAR_STOP_ATR = 0.5;

const finite = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);

/** A plan in either shape: instrument JSON advice.plan {entry, entry_alt, stop, t1, t2} or latest.top {e, ea, s, t1, t2}. */
function planOf(p) {
  if (!p || typeof p !== "object") return null;
  const entry = finite(p.entry ?? p.e);
  const stop = finite(p.stop ?? p.s);
  if (entry === null || stop === null || !(entry > stop)) return null;
  return { entry, stop, t1: finite(p.t1), t2: finite(p.t2) };
}

/** What advisePosition reads from an instrument file, for planStatus's opts. */
export function statusOpts(inst) {
  return {
    atr: finite(inst?.atr),
    zones: Array.isArray(inst?.levels?.zones) ? inst.levels.zones : [],
    bars: inst?.bars ?? null,
    verdict: inst?.advice?.verdict ?? null,
    confidence: inst?.advice?.confidence ?? null,
  };
}

const status = (code, severity, text_ro) => ({ code, severity, text_ro });

function heldStatus(plan, position, price, cls, opts) {
  const px = (x) => fmtPrice(x, cls);
  const atr = finite(opts.atr);
  const adv = advisePosition(position, {
    class: cls, last: price, atr, bars: opts.bars, levels: { zones: Array.isArray(opts.zones) ? opts.zones : [] },
    advice: { verdict: opts.verdict, confidence: opts.confidence },
  });
  if (!adv) return null;
  const stop = adv.stopNow;
  if (adv.action === "IEȘI") {
    if (stop != null && price <= stop) {
      return status("stop", "urgent", price < stop
        ? `Sub stop-ul de la ${px(stop)}: ieșire. Dacă stop-ul era pus la XTB, poziția s-a închis deja; altfel vinde acum.`
        : `A atins stop-ul de la ${px(stop)}: ieșire.`);
    }
    return status("exit", "urgent", "Analiza s-a întors: VINDE. Ieși din poziție.");
  }
  if (adv.action === "IA PROFIT PARȚIAL") {
    // the stop goes up to the entry, never down to it (positions.js)
    return status("t1", "important", stop != null && stop >= position.entry
      ? `A atins ținta 1 (${px(adv.target)}): vinde jumătate. Păstrează stop-ul la ${px(stop)}.`
      : `A atins ținta 1 (${px(adv.target)}): vinde jumătate și mută stop-ul la prețul de intrare.`);
  }
  if (stop == null) return status("no_stop", "important", "Fără stop: pune un stop-loss la XTB și adaugă-l aici.");
  if (atr !== null && atr > 0 && price - stop <= NEAR_STOP_ATR * atr) {
    return status("near_stop", "important", `Aproape de stop: ${px(stop)}, doar ${num(((price - stop) / price) * 100, 1)}% sub prețul de acum.`);
  }
  // The plan's second target speaks for a held position only after the partial profit (no t1 left: before it, t1
  // comes first), and only above the entry: tonight's plan may be a new one, lower than the position (after a dip).
  if (adv.target == null && plan?.t2 != null && plan.t2 > position.entry && price >= plan.t2) {
    return status("t2", "info", `A atins ținta 2 din plan (${px(plan.t2)}).`);
  }
  return status("in_play", "info", adv.target != null
    ? `Între stop (${px(stop)}) și ținta 1 (${px(adv.target)}).`
    : `Deasupra stop-ului de la ${px(stop)}.`);
}

function planOnlyStatus(plan, price, cls, opts) {
  const px = (x) => fmtPrice(x, cls);
  const atr = finite(opts.atr);
  if (price <= plan.stop) {
    return status("invalid", "important", `Sub stop-ul planului (${px(plan.stop)}): planul nu mai e valabil. Nu cumpăra acum.`);
  }
  if (plan.t2 !== null && price >= plan.t2) {
    return status("t2", "info", `Peste ținta 2 (${px(plan.t2)}): mișcarea din plan s-a consumat. Nu cumpăra acum.`);
  }
  if (plan.t1 !== null && price >= plan.t1) {
    return status("late", "info", `Peste ținta 1 (${px(plan.t1)}): e târziu pentru intrarea din plan.`);
  }
  if (atr !== null && atr > 0 && price - plan.stop <= NEAR_STOP_ATR * atr) {
    return status("near_stop", "important", `Aproape de stop-ul planului (${px(plan.stop)}): intrarea e riscantă acum.`);
  }
  if (price <= plan.entry) {
    return status("entry", "important", `A intrat în zona de cumpărare: la sau sub intrarea din plan (${px(plan.entry)}).`);
  }
  if (plan.t1 === null) return status("above", "info", `Peste intrarea din plan (${px(plan.entry)}).`);
  const rr = (plan.t1 - price) / (price - plan.stop);
  return status("above", "info", `Peste intrarea din plan (${px(plan.entry)}): risc/câștig acum 1:${num(rr, 1)}.`);
}

/**
 * The live status of a position or a plan at `price`. -> {code, text_ro, severity} or null.
 *   plan:     the instrument's buy plan (advice.plan, or a latest.top row's plan), or null
 *   position: the owner's position {entry, qty, date, stop, t1}, or null; with a valid entry it wins over the plan
 *   price:    the live price; cls: the instrument class (price precision, as in the daily advice)
 *   opts:     statusOpts(inst): {atr, zones, bars, verdict, confidence}, all optional
 * severity: "urgent" | "important" | "info" (the radar's words). Codes, most urgent first:
 *   held:  stop (price <= stop: exit), exit (the analysis says VINDE, medium/high confidence), t1 (sell half),
 *          no_stop (there is no stop), near_stop (within 0,5 × ATR of the stop), t2 (past the plan's second target,
 *          once the partial profit is taken, and only a t2 above the entry), in_play (between the stop and t1);
 *   plan:  invalid (at or under the plan's stop), t2 and late (past t2 / t1: too late), near_stop, entry (at or under
 *          the entry: the buying zone), above (over the entry, with the risk/reward from here).
 * Null without a positive price, or with neither a held position nor a valid plan (entry above the stop).
 */
export function planStatus(plan, position, price, cls, opts = {}) {
  const p = finite(price);
  if (p === null || p <= 0) return null;
  const o = opts && typeof opts === "object" ? opts : {};
  const clean = planOf(plan);
  if (position && typeof position === "object" && finite(position.entry) !== null && position.entry > 0) {
    return heldStatus(clean, position, p, cls, o);
  }
  return clean ? planOnlyStatus(clean, p, cls, o) : null;
}
