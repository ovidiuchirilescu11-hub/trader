// web/views/setari.js, the parts of E8 (spec §5.4): the sub-account chips, the opt-in to CFDs with its five points and the segment for the
// maximum leverage. The pure helpers are tested directly; the cards run on a fake DOM with the real store (offline: a save stays on this device),
// so what the owner taps ends in the validators and the merge of lib/store.js. ui.seg()'s `disabled` option has its test at the end.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import {
  ccyChips, toggleCcy, cfdUnlockDate, applyCfdSwitch, cfdOnToast, cfdChecklist, cfdCard, accountCard,
} from "../views/setari.js";
import { kbOf, leverageAdvice, instrumentTips } from "../lib/tips.js";
import { settingProblem, stateProblem } from "../lib/statecheck.js";
import { seg } from "../lib/ui.js";
import * as store from "../lib/store.js";

const raw = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8"));
const F = JSON.parse(readFileSync(new URL("./fixtures/tips_cases.json", import.meta.url), "utf8"));
const kbx = kbOf(raw);
const T = raw.settings_ro;
const NOW = Date.parse("2026-12-08T09:00:00Z");

// ---- the pure helpers --------------------------------------------------------------------------------------------------------

test("ccyChips: the main currency is locked and on, the sub-accounts of the settings are on, in the file's order", () => {
  const eur = ccyChips({ currency: "EUR" }, kbx);
  assert.equal(eur.length, 8);
  assert.deepEqual(eur.map((c) => c.code), raw.acc_ccy_choices);
  assert.deepEqual(eur[0], { code: "EUR", on: true, locked: true });
  assert.deepEqual(eur.find((c) => c.code === "USD"), { code: "USD", on: true, locked: false }, "EUR and USD while acc_ccys is absent");
  assert.equal(eur.find((c) => c.code === "RON").on, false);
  assert.equal(eur.filter((c) => c.locked).length, 1);

  const ron = ccyChips({ currency: "RON", acc_ccys: ["USD"] }, kbx);
  assert.deepEqual(ron.find((c) => c.code === "RON"), { code: "RON", on: true, locked: true });
  assert.deepEqual(ron.find((c) => c.code === "USD"), { code: "USD", on: true, locked: false });
  assert.deepEqual(ron.find((c) => c.code === "EUR"), { code: "EUR", on: false, locked: false });
});

test("ccyChips: a bad acc_ccys reads as the default, and without the file the eight codes of the validators are offered", () => {
  for (const acc_ccys of [[], "EUR", [7], ["XXX"], null]) {
    assert.deepEqual(ccyChips({ currency: "EUR", acc_ccys }, kbx).filter((c) => c.on).map((c) => c.code), ["EUR", "USD"], JSON.stringify(acc_ccys));
  }
  assert.deepEqual(ccyChips({ currency: "USD" }, kbOf({})).map((c) => c.code), ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"]);
  assert.deepEqual(ccyChips({}, kbOf(null)).filter((c) => c.on).map((c) => c.code), ["EUR", "USD"]);
  // a code the validators would refuse is never offered
  assert.deepEqual(ccyChips({ currency: "EUR" }, { acc_ccy_choices: ["EUR", "JPY", "USD"] }).map((c) => c.code), ["EUR", "USD"]);
});

test("toggleCcy: switches a sub-account, never the main currency; with no other sub-account left, the list is the main currency alone", () => {
  assert.deepEqual(toggleCcy(["EUR", "USD"], "USD", "EUR", kbx), ["EUR"]);
  assert.deepEqual(toggleCcy(["EUR"], "GBP", "EUR", kbx), ["EUR", "GBP"]);
  assert.equal(toggleCcy(["EUR"], "EUR", "EUR", kbx), null, "the main currency is locked");
  assert.deepEqual(toggleCcy(["USD"], "USD", "EUR", kbx), ["EUR"], "the last sub-account gives way to the main account, never to an empty list");
  assert.equal(toggleCcy(["EUR", "USD"], "EUR", "EUR", kbx), null);
  assert.equal(toggleCcy(["EUR"], "JPY", "EUR", kbx), null, "a code that is not on offer");
  // a client whose main account is in RON and who has no other sub-account says so: ["RON"] (the tips then count the conversion)
  assert.deepEqual(toggleCcy(["EUR"], "EUR", "RON", kbx), ["RON"]);
  assert.deepEqual(toggleCcy(["EUR", "USD"], "EUR", "RON", kbx), ["USD"], "another sub-account left: nothing is added");
  assert.deepEqual(toggleCcy(["RON"], "EUR", "RON", kbx), ["EUR", "RON"], "and back: the main stays in the list, in the file's order");
  assert.deepEqual(toggleCcy(["RON"], "RON", "RON", kbx), null, "the main currency is still locked");
  // nothing to keep when the main currency is not one the file offers: refused, as before
  assert.equal(toggleCcy(["USD"], "USD", "JPY", kbx), null);
});

test("toggleCcy: the list comes back in the file's order, and every list it gives is one the validators accept", () => {
  assert.deepEqual(toggleCcy(["GBP", "EUR"], "USD", "EUR", kbx), ["EUR", "USD", "GBP"]);
  assert.deepEqual(toggleCcy(["NOK", "USD"], "RON", "EUR", kbx), ["USD", "RON", "NOK"]);
  assert.deepEqual(toggleCcy(["EUR", "EUR", "USD"], "RON", "EUR", kbx), ["EUR", "USD", "RON"], "a duplicate is dropped");
  for (const main of ["EUR", "RON", "USD"]) {
    let list = ["EUR", "USD"];
    for (const code of [...raw.acc_ccy_choices, ...raw.acc_ccy_choices]) {
      const next = toggleCcy(list, code, main, kbx);
      if (next === null) continue;
      assert.equal(settingProblem("acc_ccys", next), null, `${main}: ${next}`);
      list = next;
    }
  }
});

test("cfdUnlockDate: the later of first_trade + 90 days and today + 7 days (Bucharest)", () => {
  assert.equal(cfdUnlockDate({ first_trade: "2026-11-01" }, NOW, kbx), "2027-01-30");
  assert.equal(cfdUnlockDate({ first_trade: "2026-08-01" }, NOW, kbx), "2026-12-15");
  assert.equal(cfdUnlockDate({}, NOW, kbx), null, "no position yet");
  assert.equal(cfdUnlockDate({ first_trade: "2026-11-01" }, NOW), "2027-01-30", "the numbers of the file are the defaults of tips.js");
  // exactly 90 days from the first trade is the last day that still waits for the 7: 2026-09-09 + 90 = 2026-12-08 < 2026-12-15
  assert.equal(cfdUnlockDate({ first_trade: "2026-09-09" }, NOW, kbx), "2026-12-15");
  // the day in Bucharest, not in UTC: at 22:30 UTC on 7 December it is already 8 December there
  assert.equal(cfdUnlockDate({ first_trade: "2026-01-01" }, Date.parse("2026-12-07T22:30:00Z"), kbx), "2026-12-15");
  assert.equal(cfdUnlockDate({ first_trade: "2026-01-01" }, Date.parse("2026-12-07T21:30:00Z"), kbx), "2026-12-14");
});

test("cfdUnlockDate: an invalid first_trade or instant gives no date", () => {
  for (const first_trade of ["2026-13-01", "2026-02-30", "01.11.2026", "", null, 20261101]) {
    assert.equal(cfdUnlockDate({ first_trade }, NOW, kbx), null, String(first_trade));
  }
  assert.equal(cfdUnlockDate({ first_trade: "2026-11-01" }, NaN, kbx), null);
  assert.equal(cfdUnlockDate({ first_trade: "2026-11-01" }, "azi", kbx), null);
  assert.equal(cfdUnlockDate(null, NOW, kbx), null);
  assert.equal(cfdUnlockDate({ first_trade: "9999-12-31" }, NOW, kbx), null, "past the year 9999 it is not a date any more");
});

// The date the toast promises must be the day the „experience” gate of tips.js lets the owner through: the same case as plan E4's ex11
// (settingsOpt: CFDs on, 1,5×), with the dates changed. The held VWCE.DE is bigger (qty 5,4, the `tied` of tips.test.mjs), so the free cash
// never buys the whole size: the answer stays „NU” and the gates are listed on every date, however far from the fixture's day.
function experienceFails(settings, nowMs) {
  const c = F.cases.ex11;
  const input = { flag_texts: {}, zones: [], bars: null, sell_note: null, ...c.input, atr_pct: (c.input.atr / c.input.last) * 100 };
  const ctx = {
    settings: { ...F.settingsOpt, ...settings },
    positions: c.ctx.positions.map((id) => ({ ...F.positions[id], ...(id === "p1" ? { qty: 5.4 } : {}) })),
    latest: { ...F.latest, fx: F.fx }, live: F.live, scorecard: c.ctx.scorecard, now: nowMs,
  };
  return leverageAdvice(input, ctx, raw).failing.includes("experience");
}
const noon = (iso) => Date.parse(`${iso}T12:00:00Z`);
const dayBefore = (iso) => new Date(noon(iso) - 86400000).toISOString().slice(0, 10);

test("cfdUnlockDate agrees with the „experience” gate of the leverage decision, on the day and the day before", () => {
  const today = "2026-12-08";
  for (const first_trade of ["2026-11-01", "2026-10-01", "2026-09-10", "2026-09-09", "2026-08-01", "2025-01-01", "2026-12-01"]) {
    const unlock = cfdUnlockDate({ first_trade }, NOW, kbx);
    const switched = { first_trade, cfd_ok_at: today };
    assert.equal(experienceFails(switched, NOW), true, `${first_trade}: not on the day of the switch`);
    assert.equal(experienceFails(switched, noon(unlock)), false, `${first_trade}: ${unlock} passes`);
    assert.equal(experienceFails(switched, noon(dayBefore(unlock))), true, `${first_trade}: ${dayBefore(unlock)} still waits`);
  }
});

test("applyCfdSwitch: on saves cfd_ok and today (Bucharest) as cfd_ok_at; off saves false and removes max_lev and cfd_ok_at", () => {
  const on = applyCfdSwitch({ account: 1000, first_trade: "2026-11-01" }, true, NOW);
  assert.deepEqual(on, { account: 1000, first_trade: "2026-11-01", cfd_ok: true, cfd_ok_at: "2026-12-08" });
  assert.equal(applyCfdSwitch({}, true, Date.parse("2026-12-07T22:30:00Z")).cfd_ok_at, "2026-12-08", "winter: UTC+2");
  assert.equal(applyCfdSwitch({}, true, Date.parse("2026-12-07T21:30:00Z")).cfd_ok_at, "2026-12-07");
  assert.equal(applyCfdSwitch({}, true, Date.parse("2026-07-31T21:30:00Z")).cfd_ok_at, "2026-08-01", "summer: UTC+3");
  assert.equal(applyCfdSwitch({}, true, Date.parse("2026-07-31T20:30:00Z")).cfd_ok_at, "2026-07-31");
  assert.equal("cfd_ok_at" in applyCfdSwitch({}, true, NaN), false, "no date it cannot name");

  const off = applyCfdSwitch({ account: 1000, cfd_ok: true, max_lev: 2, cfd_ok_at: "2026-12-01", acc_ccys: ["EUR"] }, false, NOW);
  assert.deepEqual(off, { account: 1000, cfd_ok: false, acc_ccys: ["EUR"] });
  // what it saves is a document the owner-state validators accept, and the store keeps it as it is
  for (const settings of [on, off]) {
    const doc = store.normalize({ v: 1, settings: { ...store.defaultState().settings, ...settings }, positions: [], stars: [] });
    assert.equal(stateProblem(doc), null);
    for (const k of ["cfd_ok", "cfd_ok_at", "max_lev"]) assert.equal(doc.settings[k], settings[k], k);
  }
});

test("cfdOnToast: the unlock date in the file's sentence, or the sentence without a date while there is no first position", () => {
  assert.equal(cfdOnToast({ first_trade: "2026-11-01" }, NOW, T, kbx),
    "CFD-urile sunt pornite. Aplicația îți arată un CFD doar ca variantă, când trec toate verificările, și nu înainte de 30 ian.");
  assert.equal(cfdOnToast({ first_trade: "2026-08-01" }, NOW, T, kbx), T.toast_on.replace("{date_ro}", "15 dec"));
  assert.equal(cfdOnToast({}, NOW, T, kbx), T.toast_on_nofirst);
  assert.doesNotMatch(cfdOnToast({}, NOW, T, kbx), /\{/);
  // a file without the sentence gives no toast, never the word "undefined"
  assert.equal(cfdOnToast({ first_trade: "2026-11-01" }, NOW, {}, kbx), "");
  assert.equal(cfdOnToast({}, NOW, { toast_on: "x" }, kbx), "");
  assert.equal(cfdOnToast({}, NOW, null, kbx), "");
});

test("execution.json: the five points and the three leverage choices the card is built from", () => {
  assert.equal(T.sheet_checks.length, 5);
  assert.deepEqual(T.seg_options.map((o) => o.value), [1, 1.5, 2]);
  assert.deepEqual(T.seg_options.map((o) => o.value), kbx.thresholds.max_lev_choices);
});

// ---- the five points ------------------------------------------------------------------------------------------------

const fire = (el, type, extra = {}) => Promise.all(el.listeners.filter(([t]) => t === type).map(([, fn]) => fn({ type, target: el, ...extra })));

async function onFakeDom(fn) {
  const dom = installFakeDom();
  try {
    return await fn();
  } finally {
    dom.restore();
  }
}

test("cfdChecklist: one labelled checkbox per point; complete only when every one is ticked; firstUnticked is the first one left", () => {
  return onFakeDom(async () => {
    let changes = 0;
    const list = cfdChecklist(T.sheet_checks, () => { changes += 1; });
    assert.equal(list.boxes.length, 5);
    const labels = list.el.querySelectorAll("label");
    assert.deepEqual(labels.map((l) => l.textContent), T.sheet_checks, "the file's words, as text");
    assert.deepEqual(labels.map((l) => l.getAttribute("for")), list.boxes.map((b) => b.getAttribute("id")));
    assert.ok(list.boxes.every((b) => b.getAttribute("type") === "checkbox"));
    assert.equal(list.complete(), false);
    assert.equal(list.firstUnticked(), list.boxes[0]);
    for (const [i, box] of list.boxes.entries()) {
      box.checked = true;
      await fire(box, "change");
      assert.equal(list.complete(), i === 4, `after ${i + 1} ticks`);
      assert.equal(list.firstUnticked(), list.boxes[i + 1] ?? null);
    }
    assert.equal(changes, 5);
    list.boxes[2].checked = false;
    assert.equal(list.complete(), false);
    assert.equal(list.firstUnticked(), list.boxes[2]);
  });
});

// ---- the cards, with the real store ----------------------------------------------------------------------------------

/** Runs fn(ctx) on a fake DOM and a store that starts from the default state plus `settings`; nothing reaches a server. */
async function inApp(settings, fn) {
  const dom = installFakeDom();
  const realFetch = globalThis.fetch;
  const had = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const files = new Map();
  Object.defineProperty(globalThis, "localStorage", {
    value: { getItem: (k) => (files.has(k) ? files.get(k) : null), setItem: (k, v) => files.set(k, String(v)), removeItem: (k) => files.delete(k) },
    configurable: true, writable: true,
  });
  globalThis.fetch = async () => new Response("", { status: 404 }); // a static server: every save stays pending on this device
  const ac = new AbortController();
  try {
    store.reset();
    await store.update((d) => { d.settings = { ...store.defaultState().settings, ...settings }; });
    return await fn({ get state() { return store.get(); }, signal: ac.signal });
  } finally {
    ac.abort(); // the "Salvat" flag's timer
    store.reset();
    dom.restore();
    globalThis.fetch = realFetch;
    if (had) Object.defineProperty(globalThis, "localStorage", had);
    else delete globalThis.localStorage;
  }
}

// openSheet, the toast and the clock of the card: the sheet's own closing (Esc, backdrop, Back) all end in onClose
function fakeIo() {
  const said = [];
  const sheets = [];
  return {
    said, sheets,
    io: {
      now: () => NOW,
      say: (message, opts) => said.push({ message, opts }),
      sheet: (o) => {
        const s = {
          o, closed: false,
          async close() {
            if (s.closed) return;
            s.closed = true;
            o.onClose?.();
          },
        };
        sheets.push(s);
        return s;
      },
    },
  };
}

const byId = (root, id) => root.querySelector(`[id="${id}"]`);
const radios = (card) => card.querySelectorAll('[role="radio"]');
const checkedLabel = (card) => radios(card).find((b) => b.getAttribute("aria-checked") === "true")?.textContent;

test("cfdCard: while CFDs are off the switch is off, the segment is inactive and says why", async () => {
  await inApp({}, async (ctx) => {
    const { io } = fakeIo();
    const card = cfdCard(ctx, kbx, io);
    assert.equal(card.querySelector(".card-title").textContent, "CFD-uri și levier");
    assert.equal(card.querySelector(".card-sub").textContent, T.card_sub);
    assert.ok(card.classes.includes("st-o-cfd"));
    const sw = byId(card, "st-cfd");
    assert.ok(!sw.checked);
    assert.equal(byId(card, "st-cfd-d").textContent, T.switch_help);
    const group = card.querySelector('[role="radiogroup"]');
    assert.equal(group.getAttribute("aria-label"), T.seg_label);
    assert.equal(group.getAttribute("aria-disabled"), "true");
    assert.equal(group.getAttribute("aria-describedby"), "st-lev-dis");
    assert.equal(byId(card, "st-lev-dis").textContent, T.seg_disabled);
    assert.equal(byId(card, "st-lev-dis").hidden, false);
    assert.equal(byId(card, "st-lev-help").textContent, T.seg_help);
    assert.deepEqual(radios(card).map((b) => b.textContent), ["Fără levier", "1:1,5", "1:2"]);
    assert.ok(radios(card).every((b) => b.getAttribute("aria-disabled") === "true"));
    assert.equal(checkedLabel(card), "Fără levier");
  });
});

test("cfdCard: the switch opens the sheet; nothing is saved until all five points are ticked and the button is pressed", async () => {
  await inApp({ first_trade: "2026-11-01" }, async (ctx) => {
    const { io, said, sheets } = fakeIo();
    const card = cfdCard(ctx, kbx, io);
    const sw = byId(card, "st-cfd");
    sw.checked = true;
    await fire(sw, "change");
    assert.equal(sheets.length, 1);
    assert.equal(ctx.state.settings.cfd_ok, undefined, "opening the sheet saves nothing");
    const { title, content, actions } = sheets[0].o;
    assert.equal(title, "Înainte să pornești CFD-urile");
    assert.equal(content[0].textContent, T.sheet_intro);
    const [cancel, ok] = actions;
    assert.equal(cancel.textContent, "Renunță");
    assert.equal(ok.textContent, "Pornește CFD-urile");
    const boxes = content[1].querySelectorAll('[type="checkbox"]');
    assert.equal(boxes.length, 5);
    const help = content[2];
    assert.equal(help.getAttribute("id"), "st-cfd-help");
    assert.equal(help.textContent, "Bifează toate cele 5 ca să poți porni.");

    // inactive, still a button the keyboard reaches, and described by the line that says why
    assert.equal(ok.getAttribute("aria-disabled"), "true");
    assert.equal(ok.getAttribute("aria-describedby"), "st-cfd-help");
    assert.equal(ok.hasAttribute("disabled"), false);
    // pressing it with a point left only moves the focus to the first one left
    await fire(ok, "click");
    assert.equal(globalThis.document.activeElement, boxes[0]);
    assert.equal(ctx.state.settings.cfd_ok, undefined);
    assert.equal(sheets[0].closed, false);
    for (const box of boxes.slice(0, 4)) {
      box.checked = true;
      await fire(box, "change");
    }
    assert.equal(ok.getAttribute("aria-disabled"), "true", "four of five");
    await fire(ok, "click");
    assert.equal(globalThis.document.activeElement, boxes[4], "the one left");
    assert.equal(ctx.state.settings.cfd_ok, undefined);
    assert.deepEqual(said, []);

    boxes[4].checked = true;
    await fire(boxes[4], "change");
    assert.equal(ok.hasAttribute("aria-disabled"), false);
    assert.equal(ok.hasAttribute("aria-describedby"), false);
    assert.equal(help.hidden, true);
    await fire(ok, "click");
    const s = ctx.state.settings;
    assert.equal(s.cfd_ok, true);
    assert.equal(s.cfd_ok_at, "2026-12-08");
    assert.equal(s.max_lev, undefined);
    assert.equal(sheets[0].closed, true);
    assert.ok(sw.checked, "the switch stays on");
    assert.equal(said.length, 1);
    assert.equal(said[0].message, cfdOnToast(s, NOW, T, kbx));
    assert.match(said[0].message, /nu înainte de 30 ian\.$/);
    // the segment is active now, on „Fără levier”
    const group = card.querySelector('[role="radiogroup"]');
    assert.equal(group.hasAttribute("aria-disabled"), false);
    assert.equal(group.hasAttribute("aria-describedby"), false);
    assert.equal(byId(card, "st-lev-dis").hidden, true);
    assert.equal(checkedLabel(card), "Fără levier");
    assert.equal(stateProblem(JSON.parse(globalThis.localStorage.getItem("trader.state"))), null, "the saved document is a valid one");
  });
});

test("cfdCard: without a first position the toast has no date", async () => {
  await inApp({}, async (ctx) => {
    const { io, said, sheets } = fakeIo();
    const card = cfdCard(ctx, kbx, io);
    const sw = byId(card, "st-cfd");
    sw.checked = true;
    await fire(sw, "change");
    for (const box of sheets[0].o.content[1].querySelectorAll('[type="checkbox"]')) {
      box.checked = true;
      await fire(box, "change");
    }
    await fire(sheets[0].o.actions[1], "click");
    assert.equal(ctx.state.settings.cfd_ok, true);
    assert.deepEqual(said.map((x) => x.message), [T.toast_on_nofirst]);
  });
});

test("cfdCard: leaving the sheet any other way puts the switch back off, saves nothing and gives the switch the focus", async () => {
  await inApp({}, async (ctx) => {
    const { io, said, sheets } = fakeIo();
    const card = cfdCard(ctx, kbx, io);
    const sw = byId(card, "st-cfd");
    // „Renunță”
    sw.checked = true;
    await fire(sw, "change");
    globalThis.document.activeElement = null;
    await fire(sheets[0].o.actions[0], "click");
    assert.equal(sheets[0].closed, true);
    assert.equal(sw.checked, false);
    assert.equal(globalThis.document.activeElement, sw);
    // Esc, the backdrop and Back end in the sheet's own close(): the same onClose, even with every point ticked
    sw.checked = true;
    await fire(sw, "change");
    for (const box of sheets[1].o.content[1].querySelectorAll('[type="checkbox"]')) box.checked = true;
    globalThis.document.activeElement = null;
    await sheets[1].close();
    assert.equal(sw.checked, false);
    assert.equal(globalThis.document.activeElement, sw);
    assert.equal(ctx.state.settings.cfd_ok, undefined);
    assert.equal(ctx.state.settings.cfd_ok_at, undefined);
    assert.deepEqual(said, []);
    assert.equal(sheets.length, 2);
  });
});

test("cfdCard: choosing 1,5 or 2 saves max_lev and shows the toast; the switch off removes max_lev and cfd_ok_at", async () => {
  await inApp({ cfd_ok: true, cfd_ok_at: "2026-11-20", first_trade: "2026-08-01" }, async (ctx) => {
    const { io, said } = fakeIo();
    const card = cfdCard(ctx, kbx, io);
    const sw = byId(card, "st-cfd");
    assert.ok(sw.checked);
    assert.equal(card.querySelector('[role="radiogroup"]').hasAttribute("aria-disabled"), false);
    assert.equal(byId(card, "st-lev-dis").hidden, true);
    await fire(radios(card)[1], "click");
    assert.equal(ctx.state.settings.max_lev, 1.5);
    assert.equal(said.length, 1);
    assert.equal(said[0].message, T.seg_toast);
    await fire(radios(card)[2], "click");
    assert.equal(ctx.state.settings.max_lev, 2);
    assert.equal(said.length, 2);
    await fire(radios(card)[0], "click");
    assert.equal(ctx.state.settings.max_lev, 1);
    assert.equal(said.length, 2, "„Fără levier” needs no warning");
    await fire(radios(card)[2], "click");

    sw.checked = false;
    await fire(sw, "change");
    const s = ctx.state.settings;
    assert.equal(s.cfd_ok, false);
    assert.equal("max_lev" in s, false);
    assert.equal("cfd_ok_at" in s, false);
    assert.equal(s.first_trade, "2026-08-01", "the first trade stays");
    const group = card.querySelector('[role="radiogroup"]');
    assert.equal(group.getAttribute("aria-disabled"), "true");
    assert.equal(byId(card, "st-lev-dis").hidden, false);
    assert.equal(checkedLabel(card), "Fără levier");
    assert.equal(stateProblem(JSON.parse(globalThis.localStorage.getItem("trader.state"))), null);
  });
});

test("cfdCard: a segment that stays on an old value while CFDs are off shows „Fără levier”", async () => {
  await inApp({ cfd_ok: false, max_lev: 2 }, async (ctx) => {
    const card = cfdCard(ctx, kbx, fakeIo().io);
    assert.equal(checkedLabel(card), "Fără levier");
    assert.equal(card.querySelector('[role="radiogroup"]').getAttribute("aria-disabled"), "true");
  });
});

test("cfdCard: without the knowledge base there is no switch to turn on; the card says the texts are missing", async () => {
  await inApp({}, async (ctx) => {
    const without = (patch) => kbOf({ settings_ro: { ...T, ...patch } });
    const none = [
      kbOf({}), kbOf(null), without({ sheet_checks: [] }), without({ seg_options: [] }),
      without({ sheet_checks: T.sheet_checks.slice(0, 4) }), // a consent with a point missing is none
      without({ sheet_checks: [...T.sheet_checks.slice(0, 4), 7] }), without({ sheet_checks: [...T.sheet_checks.slice(0, 4), "  "] }),
      without({ seg_options: T.seg_options.map((o) => ({ ...o, value: 3 })) }), without({ seg_options: T.seg_options.slice(0, 2) }),
      without({ seg_options: [T.seg_options[1], T.seg_options[0], T.seg_options[2]] }),
    ];
    for (const kb of none) {
      const card = cfdCard(ctx, kb, fakeIo().io);
      assert.equal(byId(card, "st-cfd"), null);
      assert.equal(card.querySelector('[role="radiogroup"]'), null);
      assert.equal(card.querySelector(".card-title").textContent, "CFD-uri și levier");
      assert.match(card.textContent, /nu s-au încărcat/);
    }
    // more points than five are fine: every one is a box to tick
    const more = cfdCard(ctx, without({ sheet_checks: [...T.sheet_checks, "Încă un punct."] }), fakeIo().io);
    assert.ok(byId(more, "st-cfd"));
  });
});

// ---- the sub-accounts in the „Cont” card -----------------------------------------------------------------------------

const chipRow = (card) => card.querySelector(".st-ccys");
const chipOf = (card, code) => chipRow(card).querySelectorAll(".chip").find((c) => c.getAttribute("data-ccy") === code);
const pressed = (card) => chipRow(card).querySelectorAll(".chip").filter((c) => c.getAttribute("aria-pressed") === "true").map((c) => c.getAttribute("data-ccy"));

test("accountCard: the chips of the sub-accounts; the main currency is locked and says so", async () => {
  await inApp({}, async (ctx) => {
    const { el, setKb } = accountCard(ctx, kbx, fakeIo().io);
    assert.equal(el.querySelector(".st-ccys-field").hidden, false);
    assert.equal(el.querySelector('[id="st-ccy-l"]').textContent, "Subconturile tale la XTB");
    assert.equal(el.querySelector('[id="st-ccy-help"]').textContent, T.ccy_help);
    assert.equal(chipRow(el).getAttribute("aria-labelledby"), "st-ccy-l");
    assert.deepEqual(chipRow(el).querySelectorAll(".chip").map((c) => c.getAttribute("data-ccy")), raw.acc_ccy_choices);
    assert.deepEqual(pressed(el), ["EUR", "USD"]);
    const main = chipOf(el, "EUR");
    assert.equal(main.getAttribute("aria-disabled"), "true");
    assert.match(main.textContent, /EUR contul principal/);
    assert.equal(chipOf(el, "USD").hasAttribute("aria-disabled"), false);
    assert.equal(typeof setKb, "function");
  });
});

test("accountCard: tapping a chip saves acc_ccys in the file's order; the locked main chip does nothing and says nothing", async () => {
  await inApp({}, async (ctx) => {
    const { io, said } = fakeIo();
    const { el } = accountCard(ctx, kbx, io);
    await fire(chipOf(el, "GBP"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["EUR", "USD", "GBP"]);
    assert.deepEqual(pressed(el), ["EUR", "USD", "GBP"]);
    await fire(chipOf(el, "USD"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["EUR", "GBP"]);
    assert.deepEqual(said, []);
    // the main currency does not move, and no toast either: its lock icon and „contul principal” already say why
    await fire(chipOf(el, "EUR"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["EUR", "GBP"]);
    assert.deepEqual(pressed(el), ["EUR", "GBP"]);
    assert.deepEqual(said, [], "no „Păstrează cel puțin un subcont.” for a chip that is locked");
    // the last sub-account unticked (main RON, the list does not hold the main): the list becomes the main alone, not a refusal
    await store.update((d) => { d.settings.currency = "RON"; d.settings.acc_ccys = ["GBP"]; });
    const again = accountCard(ctx, kbx, io).el;
    assert.deepEqual(pressed(again), ["RON", "GBP"]);
    await fire(chipOf(again, "GBP"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["RON"]);
    assert.deepEqual(pressed(again), ["RON"]);
    assert.deepEqual(said, [], "the owner has no other sub-account: that is an answer, not a mistake");
    assert.equal(stateProblem(JSON.parse(globalThis.localStorage.getItem("trader.state"))), null);
    // and the main chip is still locked when it is the only one
    await fire(chipOf(again, "RON"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["RON"]);
    assert.deepEqual(said, []);
  });
});

// A RON-only client (E8 review): with EUR as the only other sub-account she could not untick it, so the tips went on assuming a EUR
// sub-account and never showed the conversion cost of a EUR share such as ALV.DE.
test("accountCard: a RON account with no other sub-account can say so, and the tips then show the conversion cost of a EUR share", async () => {
  await inApp({ currency: "RON", account: 5000, acc_ccys: ["EUR"] }, async (ctx) => {
    const c = F.cases.ex8; // ALV.DE: CUMPĂRĂ, quoted in EUR
    const input = { flag_texts: {}, zones: [], bars: null, sell_note: null, ...c.input, atr_pct: (c.input.atr / c.input.last) * 100 };
    const tipsNow = () => {
      const r = instrumentTips(input, { settings: ctx.state.settings, positions: [], latest: { ...F.latest, fx: F.fx }, live: null, scorecard: null, now: NOW }, raw);
      return [...r.pinned, ...r.tips, ...r.more];
    };
    const { io, said } = fakeIo();
    const { el } = accountCard(ctx, kbx, io);
    assert.deepEqual(pressed(el), ["EUR", "RON"]);
    assert.deepEqual(tipsNow().filter((t) => t.id.startsWith("valuta")).map((t) => t.id), ["valuta_subcont"], "with a EUR sub-account there is nothing to convert");

    await fire(chipOf(el, "EUR"), "click");
    assert.deepEqual(ctx.state.settings.acc_ccys, ["RON"]);
    assert.deepEqual(pressed(el), ["RON"]);
    assert.deepEqual(said, []);
    assert.equal(stateProblem(JSON.parse(globalThis.localStorage.getItem("trader.state"))), null);
    const conv = tipsNow().filter((t) => t.id.startsWith("valuta"));
    assert.deepEqual(conv.map((t) => t.id), ["valuta_conversie"]);
    assert.match(conv[0].text_ro, /^Nu ai subcont în EUR, așa că XTB schimbă banii la cumpărare și din nou la vânzare: ~9,75 lei dus-întors/);
    assert.equal(conv[0].severity, "atenție");

    await fire(chipOf(el, "EUR"), "click"); // and she can add the sub-account again
    assert.deepEqual(ctx.state.settings.acc_ccys, ["EUR", "RON"]);
    assert.deepEqual(tipsNow().filter((t) => t.id.startsWith("valuta")).map((t) => t.id), ["valuta_subcont"]);
  });
});

test("accountCard: changing the main currency moves the lock; the field fills in when the file arrives late", async () => {
  await inApp({}, async (ctx) => {
    const { el } = accountCard(ctx, kbx, fakeIo().io);
    const eur = chipOf(el, "EUR");
    assert.equal(eur.getAttribute("aria-disabled"), "true");
    const currency = el.querySelector('[role="radiogroup"]');
    await fire(currency.querySelectorAll('[role="radio"]')[1], "click"); // RON
    assert.equal(ctx.state.settings.currency, "RON");
    assert.equal(chipOf(el, "EUR").hasAttribute("aria-disabled"), false, "EUR is a sub-account now");
    assert.equal(chipOf(el, "RON").getAttribute("aria-disabled"), "true");
    assert.deepEqual(pressed(el), ["EUR", "USD", "RON"]);

    const late = accountCard(ctx, kbOf({}), fakeIo().io);
    assert.equal(late.el.querySelector(".st-ccys-field").hidden, true, "no texts, no field");
    assert.equal(late.el.querySelector(".st-ccys"), null, "the chips are not in the card yet");
    late.setKb(kbx);
    assert.equal(late.el.querySelector(".st-ccys-field").hidden, false);
    assert.equal(chipRow(late.el).querySelectorAll(".chip").length, 8);
    late.setKb(kbOf({})); // a file without the texts changes nothing
    assert.equal(late.el.querySelector(".st-ccys-field").hidden, false);
  });
});

// ---- ui.seg() ----------------------------------------------------------------------------------------------------------------

const OPTIONS = [{ value: 1, label: "Fără levier" }, { value: 1.5, label: "1:1,5" }, { value: 2, label: "1:2" }];

test("ui.seg disabled: the group and every button are aria-disabled and described, the checked one stays focusable, clicks and keys do nothing", () => {
  return onFakeDom(async () => {
    const picked = [];
    const el = seg(OPTIONS, 1, (v) => picked.push(v), { label: "Levier", disabled: true, describedBy: "de-ce" });
    const buttons = el.querySelectorAll("button");
    assert.equal(el.getAttribute("role"), "radiogroup");
    assert.equal(el.getAttribute("aria-disabled"), "true");
    assert.equal(el.getAttribute("aria-describedby"), "de-ce");
    assert.ok(buttons.every((b) => b.getAttribute("aria-disabled") === "true" && b.getAttribute("aria-describedby") === "de-ce"));
    assert.deepEqual(buttons.map((b) => b.getAttribute("tabindex")), ["0", "-1", "-1"], "the checked one is in the tab order");
    assert.ok(buttons.every((b) => !b.hasAttribute("disabled")), "aria-disabled, not disabled");
    let prevented = false;
    for (const b of buttons) await fire(b, "click");
    await fire(buttons[0], "keydown", { key: "ArrowRight", preventDefault() { prevented = true; } });
    await fire(buttons[0], "keydown", { key: "ArrowLeft", preventDefault() { prevented = true; } });
    assert.deepEqual(picked, []);
    assert.equal(prevented, false);
    assert.deepEqual(buttons.map((b) => b.getAttribute("aria-checked")), ["true", "false", "false"]);
  });
});

test("ui.seg enabled: no aria-disabled, describedBy is ignored, a click picks the option", () => {
  return onFakeDom(async () => {
    const picked = [];
    const el = seg(OPTIONS, 1, (v) => picked.push(v), { label: "Levier", describedBy: "de-ce" });
    const buttons = el.querySelectorAll("button");
    assert.equal(el.hasAttribute("aria-disabled"), false);
    assert.equal(el.hasAttribute("aria-describedby"), false);
    assert.ok(buttons.every((b) => !b.hasAttribute("aria-disabled") && !b.hasAttribute("aria-describedby")));
    await fire(buttons[1], "click");
    assert.deepEqual(picked, [1.5]);
    assert.equal(buttons[1].getAttribute("aria-checked"), "true");
    assert.equal(buttons[0].getAttribute("aria-checked"), "false");
    // the old call without options still works
    assert.equal(seg(["a", "b"], "a", null).querySelectorAll("button").length, 2);
  });
});
