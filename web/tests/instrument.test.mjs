// The instrument page's execution tips (E6): the calculator's texts for the one recommended size, the plan card's sub-line, and the card
// „Cum se tranzacționează la XTB” built on a fake DOM from the cases of fixtures/tips_cases.json (1.000 €, sub-accounts EUR and USD).
// The clock is fixed to the fixture's day, so dates and session times never depend on when the tests run.
import test, { mock } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { kbOf, recommendedSize } from "../lib/tips.js";
import { h } from "../lib/dom.js";
import { calcText, calcBlocked, planSubtitle, execCard, calculator } from "../views/instrument.js";

const kb = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8"));
const F = JSON.parse(readFileSync(new URL("./fixtures/tips_cases.json", import.meta.url), "utf8"));
const NOW = Date.parse(F.now);

/** {input, ctx} of a fixture case, as the tips tests build them (a tips ctx, not the app's). */
function caseOf(id) {
  const c = F.cases[id];
  const x = c.ctx ?? {};
  const i = c.input;
  return {
    input: { flag_texts: {}, zones: [], bars: null, sell_note: null, ...i, atr_pct: i.atr_pct ?? (i.atr > 0 && i.last > 0 ? (i.atr / i.last) * 100 : null) },
    ctx: {
      settings: { ...(typeof c.settings === "string" ? F[c.settings] : c.settings ?? F.settings0) },
      positions: (x.positions ?? []).map((pid) => ({ ...F.positions[pid] })),
      latest: { ...F.latest, fx: F.fx },
      live: typeof x.live === "string" ? F[x.live] : x.live ?? null,
      scorecard: x.scorecard ?? null,
      now: NOW,
    },
  };
}

const sizeOf = (id) => {
  const { input, ctx } = caseOf(id);
  return { size: recommendedSize(input, ctx, kb), input };
};

// ---- calcText, calcBlocked, planSubtitle -----------------------------------------------------------------

test("calcText: ex1 buys the ideal size, with the quote value next to the account's", () => {
  const { size, input } = sizeOf("ex1");
  assert.deepEqual(calcText(size, "USD", "EUR", "stock_us"), {
    main: "Cumperi ~1,34 acțiuni (≈ $184,92 / 170,12 €).",
    secondary: null,
    loss: "Dacă se atinge stop-ul pierzi ~9,96 €.",
    banner: null,
  });
  assert.equal(input.cur, "USD");
  // the same currency: one amount
  assert.equal(calcText({ ...size, value_inst: size.value }, "EUR", "EUR", "stock_us").main, "Cumperi ~1,34 acțiuni (≈ 170,12 €).");
});

test("calcText: a theoretical size (crypto, BVB) is never a buy", () => {
  const eth = sizeOf("ex2").size;
  assert.equal(calcText(eth, "USD", "EUR", "crypto").main, "Mărime teoretică ~0,0667 unități (la XTB: doar CFD).");
  const bvb = sizeOf("ex3").size;
  assert.equal(calcText(bvb, "RON", "EUR", "stock_ro").main, "Mărime teoretică ~33 de acțiuni (nu se poate la XTB).");
  for (const size of [eth, bvb]) {
    const t = calcText({ ...size, fits: false, limited_by: "cash", fit_qty: size.ideal_qty / 2 }, "USD", "EUR", "crypto");
    assert.equal(t.banner, null, "no „cumperi” and no „levier” for a size that cannot be bought");
    assert.doesNotMatch(t.main, /Cumperi/);
  }
});

test("calcText: ex10 is limited by the free cash, and says so twice (the line and the banner)", () => {
  const { size } = sizeOf("ex10");
  const t = calcText(size, "EUR", "EUR", "stock_eu");
  assert.equal(t.main, "Cumperi ~1,5 acțiuni (≈ 399,00 €).");
  assert.equal(t.secondary, "Ideal ar fi ~1,67 acțiuni; încap ~1,5 acțiuni în banii liberi (400,00 €).");
  assert.equal(t.banner, "Nu încape toată mărimea ideală în banii tăi liberi (400,00 €): cumperi ~1,5 acțiuni. Nu e nevoie de levier: e în regulă să riști mai puțin.");
});

test("calcText: a halved size says why (the report, PERICOL, a position that moves alike)", () => {
  const six = sizeOf("ex6b").size;
  assert.equal(calcText(six, "USD", "EUR", "stock_us").secondary, "Ideal ar fi ~0,49 acțiuni; jumătate, pentru că raportul e în 5 zile.");
  assert.equal(calcText({ ...six, ed: null }, "USD", "EUR", "stock_us").secondary, "Ideal ar fi ~0,49 acțiuni; jumătate, pentru că raportul e în curând.");
  assert.equal(calcText({ ...six, ed: 0 }, "USD", "EUR", "stock_us").secondary, "Ideal ar fi ~0,49 acțiuni; jumătate, pentru că raportul e azi.");
  assert.equal(calcText({ ...six, half: "pericol" }, "USD", "EUR", "stock_us").secondary, "Ideal ar fi ~0,49 acțiuni; jumătate, pentru că piața e în PERICOL.");
  assert.equal(calcText({ ...six, half: "corelatie", half_sym: "VWCE.DE" }, "USD", "EUR", "stock_us").secondary,
    "Ideal ar fi ~0,49 acțiuni; jumătate, pentru că seamănă cu VWCE.DE.");
});

test("calcBlocked: no quantity at all says why, and a quantity says nothing", () => {
  const { size } = sizeOf("ex1");
  assert.equal(calcBlocked(size, "stock_us"), null);
  assert.equal(calcBlocked({ ...size, ideal_qty: 0, qty: 0 }, "stock_us"),
    "La riscul ales, cantitatea ar ieși sub 0,01 acțiuni, prea puțin ca să poți cumpăra. Nu mări riscul doar ca să intri; alege alt instrument.");
  assert.equal(calcBlocked({ ...size, qty: 0, fit_qty: 0 }, "stock_us"), "Banii liberi nu ajung nici pentru 0,01 acțiuni: sari peste.");
  assert.equal(calcBlocked({ ...size, qty: 0, half_qty: 0 }, "stock_us"), "Jumătate din mărime ar ieși sub 0,01 acțiuni: prea puțin ca să intri acum.");
});

test("planSubtitle: by the vehicle kind; anything that is not tradable, or has no row of its own, is context", () => {
  assert.equal(planSubtitle("real", true), "Vezi mai jos cum îl execuți la XTB");
  assert.equal(planSubtitle("cfd_only", true), "La XTB e doar CFD: doar ca informație");
  assert.equal(planSubtitle("none_at_broker", true), "Nu se poate la XTB: doar ca informație");
  assert.equal(planSubtitle("proxy", false), "Doar pentru context: nu se cumpără direct");
  assert.equal(planSubtitle("real", false), "Doar pentru context: nu se cumpără direct");
  for (const kind of ["inverse", "forex", "context", "constructor", undefined]) {
    assert.equal(planSubtitle(kind, true), "Doar pentru context: nu se cumpără direct", String(kind));
  }
});

// ---- the card on a fake DOM ------------------------------------------------------------------------------

/** The instrument view's state for one fixture case, as render() builds it before the cards. */
function viewOf(id, { calc } = {}) {
  const { input, ctx } = caseOf(id);
  return {
    symbol: input.symbol,
    input,
    kbx: kbOf(kb),
    ctx: { state: { settings: ctx.settings, positions: ctx.positions, stars: [] }, latest: ctx.latest, live: ctx.live, signal: new AbortController().signal },
    calc: { account: ctx.settings.account, risk: ctx.settings.risk_pct, size: null, ...calc },
    syncers: [], onCalc: [], execOpen: new Set(), heldInsts: new Map(), tips: null, consultEl: null, redrawExec: null,
  };
}

/** Run fn on a fake DOM and a clock fixed to the fixture's day. */
function onFakeDom(fn) {
  const dom = installFakeDom();
  mock.timers.enable({ apis: ["Date"], now: NOW });
  try {
    return fn();
  } finally {
    mock.timers.reset();
    dom.restore();
  }
}

const textOf = (el) => el.textContent.replace(/\s+/g, " ").trim();
// the fake DOM has no descendant combinator: a chain of compound selectors, each one inside the elements the one before found
const find = (root, ...chain) => chain.reduce((level, sel) => level.flatMap((el) => el.querySelectorAll(sel)), [root]);
const one = (root, ...chain) => find(root, ...chain)[0] ?? null;
const all = (el, sel) => el.querySelectorAll(sel);

test("execCard, ex1: the vehicle, the leverage answer with its reasons and figures, the five steps", () => {
  onFakeDom(() => {
    const v = viewOf("ex1");
    const card = execCard(v);
    assert.ok(card.classes.includes("inst-exec"));
    assert.equal(textOf(card.querySelector(".card-title")), "Cum se tranzacționează la XTB");
    assert.equal(textOf(one(card, ".exec-vehicle", ".tip-title")), "Acțiunea reală, fără levier");

    const lev = card.querySelector(".exec-lev");
    assert.equal(lev.getAttribute("data-answer"), "NU_E_NEVOIE");
    assert.equal(textOf(lev.querySelector(".lev-title")), "Levier: nu ai nevoie");
    assert.match(textOf(lev.querySelector(".lev-line")), /^Levier: nu ai nevoie Poziția corectă, ~170,12 € \(17% din cont\), încape în banii tăi liberi\./);
    const why = lev.querySelector("details.exec-why");
    assert.equal(one(why, ".exec-reason", ".sr-only").textContent, "motiv", "the check icon has a word");
    assert.equal(find(why, ".exec-reason", "span")[1].textContent, "Încape în banii tăi: 170,12 € din 1.000,00 € liberi (17% din cont).");
    const calc = textOf(lev.querySelector("details.exec-calc"));
    assert.match(calc, /Mărimea corectă/);
    assert.doesNotMatch(calc, /Garanție/, "no margin line while CFDs are off");

    const steps = find(card, ".exec-steps-list", "li");
    assert.equal(steps.length, 5);
    assert.equal(textOf(steps[0]), "În xStation caută NVDA.US și alege acțiunea reală (STC), nu CFD-ul.");
    assert.equal(textOf(card.querySelector(".exec-steps-title")), "Dacă hotărăști să intri:");
    // the English terms of xStation are marked for a screen reader
    const en = all(card, "span[lang=\"en\"]").map((s) => s.textContent);
    assert.ok(en.includes("Buy Limit") && en.includes("Sell Stop"), en.join(" | "));
    // a lesson link says which lesson it is and opens it in Învață → Cum tranzacționezi
    const link = all(card, "a.tip-lesson")[0];
    assert.match(link.textContent, /^Lecția: /);
    assert.match(link.getAttribute("href"), /^#\/invata\/executie\//);
    assert.deepEqual([v.syncers.length, v.onCalc.length, typeof v.redrawExec], [1, 1, "function"], "it follows the store, the calculator and the held files");
  });
});

// The „Lecția: …” links (E9 review): five order tips used to say „Lecția: Ordinele în xStation” one under the other.
const lessonLinks = (card) => all(card, "a.tip-lesson").filter((a) => a.getAttribute("data-key").startsWith("lesson:"));

test("execCard: no lesson is linked twice on a card, on every case of the fixture, and every lesson of a shown tip is still linked", () => {
  onFakeDom(() => {
    let repeated = 0;
    for (const id of Object.keys(F.cases)) {
      const v = viewOf(id);
      const card = execCard(v);
      const hrefs = lessonLinks(card).map((a) => a.getAttribute("href"));
      assert.deepEqual(hrefs, [...new Set(hrefs)], `${id}: ${hrefs.join(" ")}`);
      // the tips the card shows (the model of refreshTips) and the lessons they carry
      const t = v.tips;
      const lessons = [...t.pinned, t.vehicle, t.short, t.steps?.note, ...(t.portfolio?.items ?? []), ...t.tips, ...t.more].filter(Boolean).map((x) => x.lesson).filter(Boolean);
      if (lessons.length > new Set(lessons).size) repeated += 1;
      assert.deepEqual([...hrefs].sort(), [...new Set(lessons)].map((l) => `#/invata/executie/${l}`).sort(), `${id}: one link for each lesson`);
    }
    assert.ok(repeated >= 5, `${repeated} cases of the fixture have rows that share a lesson: the check is not empty`);
  });
});

test("execCard, ex1: „Ordinele în xStation” is linked from the first row that has it; the rows after it keep their text and lose the link; a redraw gives the same", () => {
  onFakeDom(() => {
    const v = viewOf("ex1");
    const card = execCard(v);
    const links = () => lessonLinks(card).map((a) => [a.getAttribute("data-key"), a.getAttribute("href")]);
    const expected = [
      ["lesson:veh_real_stock", "#/invata/executie/cfd-sau-real"],
      ["lesson:alerta_tinta", "#/invata/executie/ordine"], // the note under the five steps comes before the order tips
      ["lesson:valuta_subcont", "#/invata/executie/valuta"],
      ["lesson:deschidere", "#/invata/executie/momentul"],
      ["lesson:impozit", "#/invata/executie/impozit"],
    ];
    assert.deepEqual(links(), expected);
    assert.match(textOf(one(card, "[data-tip=\"alerta_tinta\"]", "a.tip-lesson")), /^Lecția: /);
    for (const id of ["ordin_stop", "ordin_limita", "ordin_program", "fara_trailing", "ore_extinse"]) {
      const row = one(card, `[data-tip="${id}"]`);
      assert.ok(row && textOf(one(row, ".tip-text")), `${id} is still a row with its text`);
      assert.equal(find(row, "a.tip-lesson").length, 0, `${id} has no second link`);
    }
    // a redraw (the owner changes a setting, the calculator moves) builds a new Set: the same links, on the same rows
    v.redrawExec();
    assert.deepEqual(links(), expected);
    v.redrawExec();
    assert.deepEqual(links(), expected);
  });
});

test("execCard, TLV.RO: the two rows about the BVB share one link to „bvb”", () => {
  onFakeDom(() => {
    const links = lessonLinks(execCard(viewOf("ex3"))).map((a) => [a.getAttribute("data-key"), a.getAttribute("href")]);
    assert.deepEqual(links, [["lesson:veh_bvb", "#/invata/executie/bvb"]]);
  });
});

test("execCard, ETH: a warning first, no leverage block, no steps (at XTB crypto is only a CFD)", () => {
  onFakeDom(() => {
    const card = execCard(viewOf("ex2"));
    const veh = card.querySelector(".exec-vehicle");
    const title = veh.querySelector(".tip-title");
    assert.equal(title.textContent, "ImportantImportant: La XTB, crypto e doar CFD");
    assert.equal(title.querySelector(".tip-imp").textContent, "Important", "a visible label, hidden from a screen reader");
    assert.equal(title.querySelector(".tip-imp").getAttribute("aria-hidden"), "true");
    assert.equal(title.querySelector(".sr-only").textContent, "Important: ", "and the same word spoken");
    assert.ok(veh.classes.includes("is-strong"));
    assert.equal(card.querySelector(".exec-lev"), null);
    assert.equal(card.querySelector(".exec-steps"), null);
  });
});

test("execCard, TLV.RO: XTB has no BVB shares; the plan's size stays a theoretical one", () => {
  onFakeDom(() => {
    const card = execCard(viewOf("ex3"));
    assert.match(textOf(one(card, ".exec-vehicle", ".tip-title")), /XTB nu are acțiuni BVB$/);
    assert.equal(card.querySelector(".exec-lev"), null);
    assert.equal(card.querySelector(".exec-steps"), null);
  });
});

test("execCard, AMD at VINDE: the short row, no leverage block, no steps", () => {
  onFakeDom(() => {
    const none = execCard(viewOf("ex5b"));
    assert.equal(textOf(one(none, ".exec-short", ".tip-title")), "Nu cumpăra, nu paria pe scădere");
    assert.equal(none.querySelector(".exec-lev"), null);
    assert.equal(none.querySelector(".exec-steps"), null);
    const held = execCard(viewOf("ex5a"));
    assert.match(textOf(one(held, ".exec-short", ".tip-text")), /^«Pozițiile mele» spune IEȘI/);
  });
});

test("execCard, ex6b: the report's action line goes under the consultant's risk row, and follows the calculator", () => {
  onFakeDom(() => {
    const v = viewOf("ex6b");
    v.consultEl = h("div", null, h("ul", null, h("li", { class: "risk", "data-code": "earnings" }, h("div", { class: "risk-text" }, h("strong", null, "Rezultate financiare în curând")))));
    const card = execCard(v);
    const line = () => all(v.consultEl, ".risk-act").map((p) => p.textContent);
    assert.deepEqual(line(), ["La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,24 acțiuni)."]);
    assert.equal(all(card, "[data-tip=\"rezultate\"]").length, 0, "not repeated in the card");
    assert.match(textOf(find(card, ".exec-steps-list", "li")[1]), /^Ideal, intri după raport \(13 dec\)\./);
    // a bigger account: the same line again, once, with the new half
    v.calc.account = 2000;
    v.onCalc[0]();
    assert.deepEqual(line(), ["La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,49 acțiuni)."]);
  });
});

test("execCard: a redraw keeps the disclosures the owner opened", () => {
  onFakeDom(() => {
    const v = viewOf("ex1");
    const card = execCard(v);
    assert.equal(card.querySelector("details.exec-why").hasAttribute("open"), false);
    v.execOpen.add("exec-why");
    v.redrawExec();
    assert.equal(card.querySelector("details.exec-why").hasAttribute("open"), true);
    assert.equal(card.querySelector("details.exec-calc").hasAttribute("open"), false);
    assert.equal(card.querySelector("summary[data-key=\"exec-why\"]").textContent, "De ce?", "the key is on the summary, where the focus is");
  });
});

test("execCard, CFDs on (ex10b's owner): the checklist marks every condition with an icon and a word, never a colour alone", () => {
  onFakeDom(() => {
    const v = viewOf("ex10"); // CFDs on and the right size does not fit: the gates are asked (ex6's halved size fits, so it has no checklist)
    v.ctx.state.settings = { ...F.settingsOpt };
    const card = execCard(v);
    const rows = find(card, ".exec-checklist", "li");
    assert.equal(rows.length, 15);
    for (const li of rows) {
      const word = li.querySelector(".sr-only").textContent;
      assert.ok(word === "îndeplinit" || word === "nu", word);
      assert.equal(li.classes.includes("is-met"), word === "îndeplinit");
    }
  });
});

test("execCard: texts of the knowledge base are text, never markup", () => {
  onFakeDom(() => {
    const v = viewOf("ex1");
    v.kbx = kbOf({ ...kb, tips: { ...kb.tips, veh_real_stock: { ...kb.tips.veh_real_stock, title_ro: "<img src=x onerror=alert(1)> Titlu" } } });
    const card = execCard(v);
    assert.equal(textOf(one(card, ".exec-vehicle", ".tip-title")), "<img src=x onerror=alert(1)> Titlu");
    assert.equal(all(card, "img").length, 0);
  });
});

test("execCard: without the knowledge base it says so instead of staying empty", () => {
  onFakeDom(() => {
    const v = viewOf("ex1");
    v.kbx = kbOf({});
    const card = execCard(v);
    assert.match(textOf(card.querySelector(".exec-body")), /^Sfaturile de execuție nu s-au putut încărca/);
  });
});

// ---- the calculator and the card show one size (review round 1) ---------------------------------------------------

/** Daily bars from log returns, as the tips tests build them: 100 · exp(cumulative sum). */
function barsFrom(returns, t0 = 1764547200) {
  const t = [t0];
  const c = [100];
  let sum = 0;
  returns.forEach((r, i) => {
    sum += r;
    t.push(t0 + (i + 1) * 86400);
    c.push(100 * Math.exp(sum));
  });
  return { t, c };
}
const ALIKE = barsFrom(Array.from({ length: 60 }, (_, i) => (i % 2 === 0 ? 0.01 : -0.01)));

/** The view of ex11 (Siemens, 1.000 €, 400 € free) with what calcResult reads of the plan card, and the bars of the candidate. */
function viewWithCalculator() {
  const v = viewOf("ex11");
  const { plan, cur, cls } = v.input;
  v.a = { plan: { entry: plan.entry, stop: plan.stop, currency: cur } };
  v.inst = { class: cls, currency: cur };
  v.input = { ...v.input, bars: ALIKE };
  return v;
}

/** What the three places say about the quantity: the calculator's line, the pre-fill of „Am cumpărat”, the buy step of the card. */
function sizesOf(calc, card, v) {
  return {
    calc: /~([\d,]+) acțiuni/.exec(textOf(calc.querySelector(".calc-main")))?.[1] ?? null,
    prefill: v.calc.size?.qty ?? null,
    step: /pentru ~([\d,]+) acțiuni/.exec(textOf(find(card, ".exec-steps-list", "li")[1]))?.[1] ?? null,
  };
}

test("calculator and card: one recommended size, whatever redraws them (the held files arrive, the store changes)", () => {
  onFakeDom(() => {
    const v = viewWithCalculator();
    const calc = calculator(v);
    const card = execCard(v);
    // the files of the held positions are not loaded yet: no look-alike is known, the cash (400 €) buys 1,5
    assert.deepEqual(sizesOf(calc, card, v), { calc: "1,5", prefill: 1.5, step: "1,5" });
    // they arrive: the candidate moves like VWCE.DE, so the size is halved, in the calculator and the pre-fill as in the card
    v.heldInsts = new Map([["VWCE.DE", { symbol: "VWCE.DE", class: "etf", currency: "EUR", bars: ALIKE }]]);
    v.redrawExec();
    assert.deepEqual(sizesOf(calc, card, v), { calc: "0,83", prefill: 0.83, step: "0,83" });
    assert.match(textOf(calc.querySelector(".calc-second")), /jumătate, pentru că seamănă cu VWCE\.DE/);
    // the store changes (a bigger holding ties up cash: 190 € are free, which buys 0,71): every syncer runs, as watchStore runs them
    v.ctx.state.positions = v.ctx.state.positions.map((p) => ({ ...p, qty: 5.4 }));
    v.syncers.forEach((fn) => fn());
    assert.deepEqual(sizesOf(calc, card, v), { calc: "0,71", prefill: 0.71, step: "0,71" });
    // and back
    v.ctx.state.positions = v.ctx.state.positions.map((p) => ({ ...p, qty: 4 }));
    v.heldInsts = new Map();
    v.syncers.forEach((fn) => fn());
    assert.deepEqual(sizesOf(calc, card, v), { calc: "1,5", prefill: 1.5, step: "1,5" });
  });
});

test("calculator and card: the pre-fill is the quantity the calculator shows, and none when it shows none", () => {
  onFakeDom(() => {
    const v = viewWithCalculator();
    const calc = calculator(v);
    execCard(v);
    assert.equal(v.calc.size.qty, 1.5);
    // no cash at all: the calculator says so and the pre-fill is gone, also when only the store changed
    v.ctx.state.positions = v.ctx.state.positions.map((p) => ({ ...p, qty: 8 })); // 1.200 € of VWCE.DE
    v.syncers.forEach((fn) => fn());
    assert.equal(v.calc.size.qty, 0);
    assert.match(textOf(calc.querySelector(".note")), /^Banii liberi nu ajung nici pentru 0,01 acțiuni: sari peste\./);
  });
});
