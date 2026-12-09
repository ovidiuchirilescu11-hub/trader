// web/lib/planstatus.js (M3 T10a, live analysis Level 2): what the live price means for a held position or for a
// buy plan, by the rules of web/lib/positions.js. Every position case of the shared fixture
// (engine/tests/fixtures/position_cases.json) is replayed over a sweep of prices: the live status must agree with
// advisePosition at that price, never contradict it.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { advisePosition } from "../lib/positions.js";
import { planStatus, statusOpts, STATUS_CODES } from "../lib/planstatus.js";

const cases = JSON.parse(fs.readFileSync(new URL("../../engine/tests/fixtures/position_cases.json", import.meta.url), "utf8"));
const byName = (part) => cases.find((c) => c.name.includes(part));
const HELD_CODES = new Set(["stop", "exit", "t1", "t2", "near_stop", "no_stop", "in_play"]);
const SEVERITIES = new Set(["urgent", "important", "info"]);

const NVDA = { entry: 138.4, entry_alt: 135.2, stop: 129.9, t1: 156.8, t2: 165.0 };
const TOP = { e: 138.4, ea: 135.2, s: 129.9, t1: 156.8, t2: 165.0 };   // the same plan, as latest.json top rows carry it

function check(r) {
  assert.ok(r && typeof r === "object", "a status");
  assert.deepEqual(Object.keys(r).sort(), ["code", "severity", "text_ro"]);
  assert.ok(STATUS_CODES.includes(r.code), r.code);
  assert.ok(SEVERITIES.has(r.severity), r.severity);
  assert.equal(typeof r.text_ro, "string");
  assert.ok(r.text_ro.length > 10);
  assert.doesNotMatch(r.text_ro, /[ŞşŢţ]/, "comma-below ș and ț only (no cedilla forms)");
  assert.doesNotMatch(r.text_ro, /NaN|undefined|null|—/);
  return r;
}

// ---- held positions: the shared fixture, price by price ------------------------------------------------------------

for (const c of cases) {
  test(`held (fixture): ${c.name}`, () => {
    const base = advisePosition(c.pos, c.inst);
    const opts = statusOpts(c.inst);
    const stop = base.stopNow;
    const t1 = base.target;
    const atr = c.inst.atr ?? 1;
    // tonight's plan, after a dip: its targets sit under the position's entry (and so under its t1)
    const e = c.pos.entry;
    const lower = { entry: e * 0.8, stop: e * 0.7, t1: e * 0.9, t2: e * 0.95 };
    const prices = new Set([c.inst.last, c.pos.entry, c.pos.entry * 0.5, c.pos.entry * 1.5]);
    if (stop != null) for (const d of [-1, -0.01, 0, 0.01, 0.25 * atr, 0.5 * atr, 0.51 * atr, atr]) prices.add(stop + d);
    if (t1 != null) for (const d of [-0.01, 0, 0.01, 1]) prices.add(t1 + d);
    for (const price of [...prices].filter((p) => p > 0)) {
      const adv = advisePosition(c.pos, { ...c.inst, last: price });
      const r = check(planStatus(null, c.pos, price, c.inst.class, opts));
      const at = `price ${price}`;
      assert.deepEqual(planStatus(lower, c.pos, price, c.inst.class, opts), r, `${at}: a plan under the entry changes nothing`);
      assert.ok(HELD_CODES.has(r.code), `${at}: ${r.code}`);
      // never contradict advisePosition at this price
      if (adv.action === "IEȘI") {
        assert.equal(r.code, adv.stopNow != null && price <= adv.stopNow ? "stop" : "exit", at);
        assert.equal(r.severity, "urgent", at);
        assert.match(r.text_ro, /ieși/i, at);
      } else if (adv.action === "IA PROFIT PARȚIAL") {
        assert.equal(r.code, "t1", at);
        assert.match(r.text_ro, /vinde jumătate/, at);
      } else {
        assert.ok(["near_stop", "t2", "in_play", "no_stop"].includes(r.code), `${at}: ${r.code} while the advice is ${adv.action}`);
        assert.doesNotMatch(r.text_ro, /ieși|vinde|cumpăr/i, `${at}: no order the advice does not give`);
        assert.equal(r.code === "no_stop", adv.stopNow == null, at);
      }
    }
  });
}

test("held: below the stop -> urgent exit, worded like the advice", () => {
  const c = byName("close is below the stop");
  const r = planStatus(null, c.pos, 95.5, c.inst.class, statusOpts(c.inst));
  assert.deepEqual(r, {
    code: "stop", severity: "urgent",
    text_ro: "Sub stop-ul de la 96,00: ieșire. Dacă stop-ul era pus la XTB, poziția s-a închis deja; altfel vinde acum.",
  });
  const at = planStatus(null, c.pos, 96, c.inst.class, statusOpts(c.inst));
  assert.deepEqual(at, { code: "stop", severity: "urgent", text_ro: "A atins stop-ul de la 96,00: ieșire." });
});

test("held: the analysis turned to VINDE -> exit, whatever the price (sell half is never said then)", () => {
  const c = byName("VINDE with medium confidence");
  for (const price of [99, 104, 110]) {
    assert.deepEqual(planStatus(null, c.pos, price, c.inst.class, statusOpts(c.inst)),
      { code: "exit", severity: "urgent", text_ro: "Analiza s-a întors: VINDE. Ieși din poziție." }, String(price));
  }
});

test("held: t1 reached -> sell half, and what to do with the stop", () => {
  const c = byName("partial profit wins over the stop move");
  assert.deepEqual(planStatus(null, c.pos, 108.5, c.inst.class, statusOpts(c.inst)), {
    code: "t1", severity: "important",
    text_ro: "A atins ținta 1 (108,00): vinde jumătate și mută stop-ul la prețul de intrare.",
  });
  const raised = byName("t1 hit after a trailing move");
  assert.deepEqual(planStatus(null, raised.pos, 108.2, raised.inst.class, statusOpts(raised.inst)), {
    code: "t1", severity: "important",
    text_ro: "A atins ținta 1 (108,00): vinde jumătate. Păstrează stop-ul la 103,00.",
  });
});

test("held: near the stop = within half an ATR of it (the advice's own unit)", () => {
  const c = byName("hold: the plan is still valid");   // stop 96, ATR 2
  const opts = statusOpts(c.inst);
  assert.deepEqual(planStatus(null, c.pos, 96.8, c.inst.class, opts), {
    code: "near_stop", severity: "important",
    text_ro: "Aproape de stop: 96,00, doar 0,8% sub prețul de acum.",
  });
  assert.equal(planStatus(null, c.pos, 97, c.inst.class, opts).code, "near_stop", "exactly 0,5 × ATR counts");
  assert.equal(planStatus(null, c.pos, 97.01, c.inst.class, opts).code, "in_play");
  // without an ATR there is no "near": only the stop itself
  assert.equal(planStatus(null, c.pos, 96.2, c.inst.class, { ...opts, atr: null }).code, "in_play");
});

test("held: between the stop and t1; past the plan's second target", () => {
  const c = byName("hold: the plan is still valid");
  assert.deepEqual(planStatus(null, c.pos, 101, c.inst.class, statusOpts(c.inst)),
    { code: "in_play", severity: "info", text_ro: "Între stop (96,00) și ținta 1 (108,00)." });
  const after = byName("after the partial");              // t1 null, stop at the entry, last 110
  assert.deepEqual(planStatus({ entry: 100, stop: 96, t1: 104, t2: 109 }, after.pos, 110, after.inst.class, statusOpts(after.inst)),
    { code: "t2", severity: "info", text_ro: "A atins ținta 2 din plan (109,00)." });
  assert.deepEqual(planStatus(null, after.pos, 110, after.inst.class, statusOpts(after.inst)),
    { code: "in_play", severity: "info", text_ro: "Deasupra stop-ului de la 100,00." });
});

test("held: tonight's plan t2 under the position's own t1 is no „ținta 2” (the advice keeps the plan)", () => {
  // NVDA bought at 130 (t1 156,80, stop 125); after a dip tonight's plan is 120 / 112 / 128 / 133
  const pos = { symbol: "NVDA", entry: 130, qty: 2, date: "2026-12-01", stop: 125, t1: 156.8 };
  const plan = { entry: 120, stop: 112, t1: 128, t2: 133 };
  const opts = { atr: 4, verdict: "CUMPĂRĂ", confidence: "medie" };
  const adv = advisePosition(pos, { class: "stock_us", last: 133.5, atr: 4, advice: { verdict: "CUMPĂRĂ", confidence: "medie" } });
  assert.equal(adv.action, "PĂSTREAZĂ");
  assert.deepEqual(planStatus(plan, pos, 133.5, "stock_us", opts),
    { code: "in_play", severity: "info", text_ro: "Între stop (125,00) și ținta 1 (156,80)." });
  // after the partial (no t1 left, the stop at the entry): only a t2 above the entry speaks
  const after = { ...pos, t1: null, stop: 130 };
  assert.equal(planStatus({ ...plan, t2: 129 }, after, 140, "stock_us", opts).code, "in_play");
  assert.equal(planStatus({ ...plan, t2: 130 }, after, 140, "stock_us", opts).code, "in_play");
  assert.deepEqual(planStatus({ ...plan, t2: 138 }, after, 140, "stock_us", opts),
    { code: "t2", severity: "info", text_ro: "A atins ținta 2 din plan (138,00)." });
});

test("held: no stop at all -> ask for one, as the advice does", () => {
  const c = byName("atr null and no stored stop");
  assert.deepEqual(planStatus(null, c.pos, 101, c.inst.class, statusOpts(c.inst)), {
    code: "no_stop", severity: "important", text_ro: "Fără stop: pune un stop-loss la XTB și adaugă-l aici.",
  });
});

test("held: an older position without a stop uses the 2 × ATR stop of the advice", () => {
  const c = byName("older position without t1 or stop");   // entry 100, ATR 2: stop 96, t1 103.5 from the zones
  const opts = statusOpts(c.inst);
  assert.equal(planStatus(null, c.pos, 95.9, c.inst.class, opts).code, "stop");
  assert.equal(planStatus(null, c.pos, 103.5, c.inst.class, opts).code, "t1");
  assert.match(planStatus(null, c.pos, 103.5, c.inst.class, opts).text_ro, /ținta 1 \(103,50\)/);
});

test("held: prices keep the class precision (forex: 4 decimals)", () => {
  const c = byName("forex with a class");
  const r = planStatus(null, c.pos, 1.0665, c.inst.class, statusOpts(c.inst));
  assert.equal(r.code, "stop");
  assert.match(r.text_ro, /1,0670/);
});

test("held: a position wins over the plan (the owner holds it: no buy texts)", () => {
  const pos = { symbol: "NVDA", entry: 130, qty: 2, date: "2026-12-01", stop: 125, t1: 150 };
  const r = planStatus(NVDA, pos, 137, "stock_us", { atr: 4.2 });
  assert.equal(r.code, "in_play");
  assert.doesNotMatch(r.text_ro, /cumpăr/);
});

// ---- buy plans (no position) -----------------------------------------------------------------------------------

test("plan: the price at or under the entry (and clear of the stop) -> the buying zone", () => {
  for (const plan of [NVDA, TOP]) {
    assert.deepEqual(planStatus(plan, null, 137.9, "stock_us", { atr: 4.2 }), {
      code: "entry", severity: "important",
      text_ro: "A intrat în zona de cumpărare: la sau sub intrarea din plan (138,40).",
    });
    assert.equal(planStatus(plan, null, 138.4, "stock_us", { atr: 4.2 }).code, "entry");
  }
});

test("plan: above the entry -> how risk/reward looks from here", () => {
  assert.deepEqual(planStatus(NVDA, null, 140.9, "stock_us", { atr: 4.2 }), {
    code: "above", severity: "info",
    text_ro: "Peste intrarea din plan (138,40): risc/câștig acum 1:1,4.",
  });
  assert.deepEqual(planStatus({ ...NVDA, t1: null, t2: null }, null, 140.9, "stock_us", {}),
    { code: "above", severity: "info", text_ro: "Peste intrarea din plan (138,40)." });
});

test("plan: near the stop, at or under the stop, past t1 and past t2", () => {
  assert.deepEqual(planStatus(NVDA, null, 131.9, "stock_us", { atr: 4.2 }), {
    code: "near_stop", severity: "important",
    text_ro: "Aproape de stop-ul planului (129,90): intrarea e riscantă acum.",
  });
  assert.equal(planStatus(NVDA, null, 132.1, "stock_us", { atr: 4.2 }).code, "entry");
  assert.deepEqual(planStatus(NVDA, null, 129.9, "stock_us", { atr: 4.2 }), {
    code: "invalid", severity: "important",
    text_ro: "Sub stop-ul planului (129,90): planul nu mai e valabil. Nu cumpăra acum.",
  });
  assert.deepEqual(planStatus(NVDA, null, 156.8, "stock_us", {}),
    { code: "late", severity: "info", text_ro: "Peste ținta 1 (156,80): e târziu pentru intrarea din plan." });
  assert.deepEqual(planStatus(NVDA, null, 170, "stock_us", {}), {
    code: "t2", severity: "info", text_ro: "Peste ținta 2 (165,00): mișcarea din plan s-a consumat. Nu cumpăra acum.",
  });
});

test("plan: crypto and pence prices are written with their precision", () => {
  const btc = { entry: 47270, stop: 44900, t1: 52000, t2: 55000 };
  assert.match(planStatus(btc, null, 46800, "crypto", { atr: 2400 }).text_ro, /47\.270,00/);
  const sol = { entry: 0.8345, stop: 0.79, t1: 0.95 };
  assert.match(planStatus(sol, null, 0.82, "crypto", {}).text_ro, /0,8345/);
});

// ---- nothing to say ----------------------------------------------------------------------------------------------

test("no status without a usable price, plan or position", () => {
  const pos = byName("hold: the plan is still valid").pos;
  for (const price of [null, undefined, 0, -5, Number.NaN, "101", Infinity]) {
    assert.equal(planStatus(NVDA, pos, price, "stock_us", {}), null, String(price));
  }
  assert.equal(planStatus(null, null, 100, "stock_us", {}), null);
  for (const bad of [{}, { entry: null, stop: 5 }, { entry: 10, stop: 12 }, { e: "x", s: 1 }, "plan", 7]) {
    assert.equal(planStatus(bad, null, 100, "stock_us", {}), null, JSON.stringify(bad));
  }
  // a position without an entry price is not held: the plan speaks
  assert.equal(planStatus(NVDA, { entry: null, qty: 1 }, 137, "stock_us", {}).code, "entry");
  assert.doesNotThrow(() => planStatus(NVDA, null, 137, "stock_us"));
});

test("statusOpts takes what advisePosition reads from the instrument file", () => {
  const inst = {
    atr: 4.2, levels: { zones: [{ lo: 1, hi: 2 }] }, bars: { t: [1], c: [2] },
    advice: { verdict: "CUMPĂRĂ", confidence: "medie", plan: NVDA }, class: "stock_us",
  };
  assert.deepEqual(statusOpts(inst), { atr: 4.2, zones: [{ lo: 1, hi: 2 }], bars: { t: [1], c: [2] }, verdict: "CUMPĂRĂ", confidence: "medie" });
  assert.deepEqual(statusOpts(null), { atr: null, zones: [], bars: null, verdict: null, confidence: null });
});

test("the status changes nothing it is given", () => {
  const c = byName("t1 reached");
  const before = structuredClone([c.pos, c.inst, NVDA]);
  planStatus(NVDA, c.pos, 108.5, c.inst.class, statusOpts(c.inst));
  planStatus(NVDA, null, 137, "stock_us", statusOpts(c.inst));
  assert.deepEqual([c.pos, c.inst, NVDA], before);
});
