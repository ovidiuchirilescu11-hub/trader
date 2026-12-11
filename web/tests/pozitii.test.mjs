// web/views/pozitii.js, the execution tips of E7: the how-to rows under a position's advice (positionExecTips, pure) and the loading of
// execution.json without blocking a page (kbExec). The advice itself (advisePosition) and the texts (tips.positionTips) have their own tests.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { positionExecTips, posInfo, kbExec } from "../views/pozitii.js";
import { kbOf, viewCtx } from "../lib/tips.js";

const kbRaw = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8"));
const kbx = kbOf(kbRaw);
const F = JSON.parse(readFileSync(new URL("./fixtures/tips_cases.json", import.meta.url), "utf8"));
const NOW = Date.parse(F.now);
const LATEST = { ...F.latest, fx: F.fx };

/** An instrument JSON for a held position, as pozitii.posInfo reads it. */
const instOf = (o) => ({
  symbol: o.symbol, class: o.cls ?? "stock_us", currency: o.cur ?? "USD", last: o.last, atr: 4,
  bars: { t: [1764806400], c: [o.last] }, levels: { zones: [] },
  advice: { verdict: "CUMPĂRĂ", confidence: "ridicată", risk_flags: [] }, earnings_date: null, earnings_checked: false,
});
const nvda = (patch = {}) => ({ id: "p1", symbol: "NVDA", entry: 130, qty: 10, stop: 120, t1: 150, date: "2026-11-02", ...patch });
const infoOf = (p, last) => posInfo(p, LATEST, instOf({ symbol: p.symbol, last }), F.settings0);
const rowsOf = (p, last, over = {}) => positionExecTips({ ...infoOf(p, last), ...over }, viewCtx({ latest: LATEST, state: { settings: F.settings0, positions: [p] } }, { now: NOW }), kbx);

test("positionExecTips: IA PROFIT PARȚIAL says to shrink the Sell Stop before selling half", () => {
  const rows = rowsOf(nvda(), 151);
  assert.ok(rows.length >= 1 && rows.length <= 2);
  assert.equal(rows[0].id, "poz_partial");
  assert.ok(rows[0].text_ro.startsWith("Întâi micșorează Sell Stop-ul la 5 acțiuni"), rows[0].text_ro);
  assert.deepEqual(Object.keys(rows[0]), ["id", "severity", "title_ro", "text_ro", "lesson"], "a row model, no more");
  assert.equal(rows[0].lesson, "ordine");
});

test("positionExecTips: IEȘI is the one row, with the cancel step before the sale", () => {
  const rows = rowsOf(nvda({ stop: 140 }), 138);
  assert.deepEqual(rows.map((r) => r.id), ["poz_iesi"]);
  const t = rows[0].text_ro;
  assert.ok(t.indexOf("Dacă Sell Stop-ul s-a executat deja") < t.indexOf("Altfel anulează întâi Sell Stop-ul"), t);
  assert.ok(t.indexOf("Altfel anulează întâi Sell Stop-ul") < t.indexOf("apoi vinde toată cantitatea (10 acțiuni)"), t);
});

test("positionExecTips: advice that may be out of date has no how-to, the facts about the position stay", () => {
  assert.deepEqual(rowsOf(nvda(), 151, { stale: true }), []);
  assert.deepEqual(rowsOf(nvda({ stop: 140 }), 138, { stale: true }), []);
  // MUTĂ STOP-UL on a position without a stop: the how-to goes, the reminder to put a stop stays
  const noStop = nvda({ stop: null, t1: 200 });
  assert.deepEqual(rowsOf(noStop, 135).map((r) => r.id), ["poz_muta_stop", "poz_pune_stop"]);
  assert.deepEqual(rowsOf(noStop, 135, { stale: true }).map((r) => r.id), ["poz_pune_stop"]);
});

test("positionExecTips: no advice, no knowledge base, no row", () => {
  const ctx = viewCtx({ latest: LATEST, state: { settings: F.settings0, positions: [nvda()] } }, { now: NOW });
  assert.deepEqual(positionExecTips({ ...infoOf(nvda(), 151), adv: null }, ctx, kbx), []);
  assert.deepEqual(positionExecTips(infoOf(nvda(), 151), ctx, kbOf({})), []);
  assert.deepEqual(positionExecTips(null, ctx, kbx), []);
});

test("kbExec: the file in time gives the knowledge base; late, the defaults first and the file through onLate; broken, the defaults only", async () => {
  const signal = new AbortController().signal;
  const ctxOf = (execution) => ({ signal, kb: { execution } });
  const inTime = await kbExec(ctxOf(async () => kbRaw), () => assert.fail("not late"), 200);
  assert.ok(inTime.tips.rezultate && inTime.levier);

  const late = [];
  const slow = await kbExec(ctxOf(() => new Promise((r) => setTimeout(() => r(kbRaw), 60))), (x) => late.push(x), 10);
  assert.equal(slow.tips, undefined, "the defaults carry the numbers only");
  assert.equal(slow.thresholds.risk_max_pct, 1);
  await new Promise((r) => setTimeout(r, 120));
  assert.equal(late.length, 1);
  assert.ok(late[0].tips.rezultate);

  const broken = await kbExec(ctxOf(() => Promise.reject(new Error("offline"))), () => assert.fail("nothing to show late"), 50);
  assert.equal(broken.tips, undefined);
  const none = await kbExec({ signal, kb: {} }, () => assert.fail("nothing to show late"), 50);
  assert.equal(none.tips, undefined);

  // a view that was left meanwhile is not drawn again
  const aborter = new AbortController();
  const gone = [];
  await kbExec({ signal: aborter.signal, kb: { execution: () => new Promise((r) => setTimeout(() => r(kbRaw), 40)) } }, (x) => gone.push(x), 5);
  aborter.abort();
  await new Promise((r) => setTimeout(r, 100));
  assert.deepEqual(gone, []);
});
