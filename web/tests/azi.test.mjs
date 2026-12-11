// Azi's card „Pe scurt” (E7, review round 1), on a fake DOM: only an idea that is bought as it is at XTB (a real share or ETF) is counted and
// named „cea mai bună”, and a warning about the portfolio comes before „Oportunități”. The clock is the fixture's day (1.000 €, EUR and USD).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { kbOf, viewCtx } from "../lib/tips.js";
import { planCard } from "../views/azi.js";

const kb = kbOf(JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8")));
const F = JSON.parse(readFileSync(new URL("./fixtures/tips_cases.json", import.meta.url), "utf8"));
const NOW = Date.parse(F.now);

// the rows of latest.top: a real share, a crypto (only a CFD at XTB) and a BVB share (none at XTB), the last two with the higher scores
const NVDA = { s: "NVDA", n: "Nvidia", c: "stock_us", cur: "USD", l: 138, v: "B", cf: "R", sc: 71, plan: { e: 138, s: 129.92, t1: 151.73 }, flags: [] };
const ETH = { s: "ETH-USD", n: "Ethereum", c: "crypto", cur: "USD", l: 3000, v: "B", cf: "R", sc: 90, plan: { e: 3000, s: 2800, t1: 3300 }, flags: [] };
const TLV = { s: "TLV.RO", n: "Banca Transilvania", c: "stock_ro", cur: "RON", l: 36.5, v: "B", cf: "R", sc: 80, plan: { e: 36.5, s: 34.9, t1: 39.7 }, flags: [] };
// VWCE.DE held: 4 × 150 € = 600 €; the stop decides the open risk
const held = (patch = {}) => ({ id: "p1", symbol: "VWCE.DE", entry: 150, qty: 4, stop: 147.5, date: "2026-11-20", ...patch });

/** The lines of „Pe scurt” as [{title, text, tone}], in their order. */
function linesOf({ top, positions = [], mood = null }) {
  const dom = installFakeDom();
  try {
    const latest = { ...F.latest, fx: F.fx, top, mood };
    const ctx = { state: { settings: F.settings0, positions, stars: [] }, latest, live: null };
    const tx = { ctx: viewCtx(ctx, { now: NOW }), kb };
    const card = planCard(ctx, { infos: [], avoid: [], mood, calendar: [], onSaved() {}, tx });
    return card.querySelectorAll(".azi-todo").map((el) => ({
      title: el.querySelector(".azi-todo-title").textContent,
      text: el.querySelector(".azi-todo-desc")?.textContent ?? "",
      tone: /is-(\w+)/.exec(el.querySelector(".azi-todo-ic").className)?.[1],
    }));
  } finally {
    dom.restore();
  }
}
const ideas = (args) => linesOf(args).find((l) => l.title === "Oportunități");

test("Pe scurt: only the ideas bought as they are at XTB are counted, and the best is one of them", () => {
  // the crypto (90) and the BVB share (80) score higher, but their own cards say to skip them
  assert.equal(ideas({ top: [ETH, TLV, NVDA] }).text, "1 idee de cumpărare, cu plan complet. Cea mai bună: NVDA (scor 71).");
  assert.equal(ideas({ top: [NVDA, ETH, TLV] }).text, "1 idee de cumpărare, cu plan complet. Cea mai bună: NVDA (scor 71).");
  const two = { ...NVDA, s: "AMD", n: "AMD", sc: 65 };
  assert.equal(ideas({ top: [ETH, two, NVDA] }).text, "2 idei de cumpărare, cu plan complet. Cea mai bună: AMD (scor 65).", "the first real one, as before");
  assert.equal(ideas({ top: [ETH, TLV, NVDA], mood: { level: "PRUDENȚĂ" } }).text.endsWith(" Piața cere prudență: alege mai puține."), true);
});

test("Pe scurt: crypto and BVB ideas alone are not ideas to buy", () => {
  assert.equal(ideas({ top: [ETH, TLV] }).text, "Nicio idee de cumpărat direct azi: cele din listă sunt doar pentru context.");
  assert.equal(ideas({ top: [ETH, TLV] }).tone, "muted");
  assert.equal(ideas({ top: [] }).text, "Nicio idee nouă de cumpărare azi. Nu forța o intrare.");
  assert.equal(ideas({ top: [ETH, NVDA], mood: { level: "PERICOL" } }).text, "Piața e în PERICOL: mai bine nu deschizi poziții noi azi.");
});

test("Pe scurt: a warning about the portfolio (orange or red) comes before „Oportunități”; without one the order is the old one", () => {
  const titles = (args) => linesOf(args).map((l) => l.title);
  // a position without a stop: red
  const red = linesOf({ top: [NVDA], positions: [held({ stop: null })] });
  assert.deepEqual(red.map((l) => l.title), ["Pozițiile tale", "Portofoliul tău", "Oportunități", "De evitat"]);
  assert.equal(red[1].tone, "down");
  assert.equal(red[1].text, "Poziții fără stop salvat: 1");
  // an open risk of 4,2%: orange
  const orange = linesOf({ top: [NVDA], positions: [held({ stop: 139.5 })] });
  assert.deepEqual(orange.map((l) => l.title), ["Pozițiile tale", "Portofoliul tău", "Oportunități", "De evitat"]);
  assert.equal(orange[1].tone, "warn");
  assert.equal(orange[1].text, "Risc deschis: ~4,2% din cont");
  // nothing to say about the portfolio: no line, the order is the old one
  assert.deepEqual(titles({ top: [NVDA], positions: [held()] }), ["Pozițiile tale", "Oportunități", "De evitat"]);
  assert.deepEqual(titles({ top: [NVDA] }), ["Pozițiile tale", "Oportunități"]);
});
