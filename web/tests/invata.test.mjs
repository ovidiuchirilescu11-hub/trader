// web/views/invata.js, the tab „Cum tranzacționezi” (E9): the lessons of execution.json, the topic card of the Ghid tab and the deep links
// #/invata/executie/<lesson id> that the „Lecția: …” links of the execution tips use. The tips are rendered by lib/tiprow.js, on a fake DOM.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { executieTopic, panelExecutie, panelGhid } from "../views/invata.js";
import { tipRow } from "../lib/tiprow.js";
import { lessonOf, kbOf, segments } from "../lib/tips.js";
import { parse } from "../lib/router.js";

const raw = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8"));
const glossary = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/glossary.json", import.meta.url), "utf8"));

async function onFakeDom(fn) {
  const dom = installFakeDom();
  const had = { CSS: Object.hasOwn(globalThis, "CSS"), raf: Object.hasOwn(globalThis, "requestAnimationFrame") };
  globalThis.CSS = { escape: (s) => String(s) }; // revealItem asks the browser to escape an id
  globalThis.requestAnimationFrame = (f) => f();
  try {
    return await fn();
  } finally {
    if (!had.CSS) delete globalThis.CSS;
    if (!had.raf) delete globalThis.requestAnimationFrame;
    dom.restore();
  }
}

const textOf = (el) => el.textContent.replace(/\s+/g, " ").trim();
// the fake DOM has no descendant combinator: a chain of compound selectors, each one inside the elements the one before found
const find = (root, ...chain) => chain.reduce((level, sel) => level.flatMap((el) => el.querySelectorAll(sel)), [root]);
const ctxOf = (exec, more = {}) => ({ kb: { execution: async () => exec, ...more }, signal: new AbortController().signal });
const routeOf = (...params) => ({ name: "invata", params: ["executie", ...params], query: {} });
const lessonsOnScreen = (nodes) => nodes.querySelectorAll("details.kb-item");

// ---- the numbers the Ghid tab and the links rely on ----------------------------------------------------------------------------

test("executieTopic: the real file has 14 lessons, the first is „levier”", () => {
  const t = executieTopic(raw);
  assert.equal(t.count, "14 lecții");
  assert.equal(t.ids.length, 14);
  assert.equal(t.ids[0], "levier");
  assert.deepEqual(t.ids, raw.lessons.map((l) => l.id), "the file's order");
  assert.equal(new Set(t.ids).size, 14, "no id twice");
  for (const id of t.ids) assert.match(id, /^[a-z-]+$/, `${id}: a plain word, safe in a link and in an element id`);
});

test("executieTopic: no lessons, one lesson and half-written lessons", () => {
  assert.deepEqual(executieTopic({}), { count: null, ids: [] });
  assert.deepEqual(executieTopic(null), { count: null, ids: [] });
  assert.deepEqual(executieTopic({ lessons: "nu" }), { count: null, ids: [] });
  assert.deepEqual(executieTopic({ lessons: [{ id: "a", title_ro: "A" }] }), { count: "1 lecție", ids: ["a"] });
  const t = executieTopic({ lessons: [{ id: "a", title_ro: "A" }, { id: "", title_ro: "B" }, { id: "c" }, null, { id: 7, title_ro: "D" }, { id: "e", title_ro: "E" }] });
  assert.deepEqual(t, { count: "2 lecții", ids: ["a", "e"] }, "a lesson needs an id and a title");
});

test("every lesson the execution tips can link to is one of the lessons of the tab", () => {
  const shown = new Set(executieTopic(raw).ids);
  const linked = new Set(Object.values(raw.tips).map((t) => t.lesson).filter((l) => l != null));
  assert.ok(linked.size >= 10, "the tips do use the lessons");
  for (const id of linked) {
    assert.ok(shown.has(id), `a tip links to the lesson „${id}”, which the tab does not show`);
    assert.ok(lessonOf(raw, id), `${id}: lessonOf finds it, so the tip row gets its link`);
  }
  // and no tip names a lesson twice over: a tip has one lesson or none
  for (const [id, tip] of Object.entries(raw.tips)) assert.ok(tip.lesson === null || typeof tip.lesson === "string", id);
});

// ---- the tab -------------------------------------------------------------------------------------------------------------------

test("panelExecutie: the summary card, then the 14 lessons in the file's order, each a closed item with its own id", () => {
  return onFakeDom(async () => {
    const out = await panelExecutie(ctxOf(raw), routeOf());
    const sum = out.nodes.querySelector(".learn-exec-sum");
    assert.equal(textOf(sum), raw.summary_ro);
    assert.match(textOf(sum), /^Pe scurt: pentru stilul tău/);
    const items = lessonsOnScreen(out.nodes);
    assert.equal(items.length, 14);
    assert.deepEqual(items.map((el) => el.getAttribute("id")), raw.lessons.map((l) => `kb-${l.id}`));
    assert.deepEqual(items.map((el) => textOf(el.querySelector(".kb-title"))), raw.lessons.map((l) => l.title_ro));
    assert.ok(items.every((el) => !el.open), "all closed until a deep link opens one");
    assert.equal(textOf(out.nodes.querySelector(".learn-count")), "14 lecții");
    assert.equal(textOf(out.nodes.querySelector("h2.section-title")), "Lecțiile", "an h2 above the lessons' h3");
    assert.equal(typeof out.after, "function");
  });
});

test("panelExecutie: a lesson shows its summary, its sections with their headings, and its glossary terms as links", () => {
  return onFakeDom(async () => {
    const out = await panelExecutie(ctxOf(raw), routeOf());
    const lesson = raw.lessons.find((l) => l.id === "levier");
    const item = out.nodes.querySelector("#kb-levier");
    assert.ok(item.classes.includes("kb-item"));
    assert.equal(textOf(item.querySelector(".learn-lesson-sum")), lesson.summary_ro);
    const blocks = item.querySelectorAll(".kb-block");
    assert.deepEqual(blocks.map((b) => textOf(b.querySelector("h3.kb-h"))), lesson.sections.map((s) => s.h_ro));
    assert.deepEqual(blocks.map((b) => textOf(b.querySelector("p"))), lesson.sections.map((s) => s.p_ro));
    const chips = find(item, ".learn-terms", "a.chip");
    assert.deepEqual(chips.map((c) => c.textContent), lesson.terms);
    assert.deepEqual(chips.map((c) => c.getAttribute("href")), lesson.terms.map((t) => `#/invata/glosar?q=${encodeURIComponent(t)}`));
    assert.equal(item.querySelector(".learn-terms").getAttribute("role"), "group");
    assert.ok(find(item, "summary", ".learn-lesson-ic")[0], "the icon leads the title");
  });
});

test("panelExecutie: every glossary link of every lesson names a term of the glossary", () => {
  return onFakeDom(async () => {
    const out = await panelExecutie(ctxOf(raw), routeOf());
    const known = new Set(glossary.map((g) => g.term));
    const links = find(out.nodes, ".learn-terms", "a.chip");
    assert.ok(links.length >= 30);
    for (const a of links) {
      const r = parse(a.getAttribute("href"));
      assert.deepEqual([r.name, r.params], ["invata", ["glosar"]]);
      assert.ok(known.has(r.query.q), `„${r.query.q}” is not a term of the glossary`);
      assert.equal(r.query.q, a.textContent);
    }
  });
});

test("panelExecutie: the English terms of xStation are spans in English, as in the tips: in the paragraphs, the headings and the glossary chips", () => {
  return onFakeDom(async () => {
    const out = await panelExecutie(ctxOf(raw), routeOf());
    const ordine = out.nodes.querySelector("#kb-ordine");
    const en = ordine.querySelectorAll('span[lang="en"]').map((s) => s.textContent);
    assert.ok(en.includes("Buy Limit") && en.includes("Sell Stop"), en.join(" | "));
    assert.ok(en.every((t) => /^(buy limit|sell limit|buy stop|sell stop|trailing stop|stop-loss|take-profit)$/i.test(t)), en.join(" | "));
    // the words around them are still there, in one paragraph
    assert.match(textOf(ordine), /Buy Limit/);

    // a heading and a chip are read by a screen reader like the text around them: „Trailing stop” is English, the other headings are not
    const spans = (el) => el.querySelectorAll('span[lang="en"]').map((s) => s.textContent);
    const lesson = raw.lessons.find((l) => l.id === "ordine");
    const heads = find(ordine, ".kb-block", "h3.kb-h");
    assert.deepEqual(heads.map(textOf), lesson.sections.map((s) => s.h_ro), "the heading is the same text");
    assert.deepEqual(heads.map(spans), [[], [], [], [], ["Trailing stop"], [], []]);
    const chips = find(ordine, ".learn-terms", "a.chip");
    assert.deepEqual(chips.map(textOf), lesson.terms, "the chip is the same text");
    assert.deepEqual(chips.map(spans), [[], [], ["Stop-loss"], ["Take-profit"], ["Trailing stop"], ["Buy Limit", "Sell Limit"], ["Sell Stop"]]);
    assert.equal(chips[5].getAttribute("href"), "#/invata/glosar?q=Buy%20Limit%20%2F%20Sell%20Limit", "and the link asks the glossary for the whole term, not for the spans");

    // every lesson: the headings and the chips mark exactly the English words that the tips mark in the same text
    const enWords = (text) => segments(text).filter((s) => s.lang).map((s) => s.text);
    let marked = 0;
    for (const l of raw.lessons) {
      const item = out.nodes.querySelector(`#kb-${l.id}`);
      const h = find(item, ".kb-block", "h3.kb-h").map(spans);
      const c = find(item, ".learn-terms", "a.chip").map(spans);
      assert.deepEqual(h, l.sections.map((s) => enWords(s.h_ro)), `${l.id}: headings`);
      assert.deepEqual(c, l.terms.map(enWords), `${l.id}: chips`);
      marked += h.flat().length + c.flat().length;
    }
    assert.ok(marked >= 5, `${marked} English words in the headings and the chips of the file: the check is not empty`);
  });
});

test("panelExecutie: what the file says is put in as text, never as markup", () => {
  return onFakeDom(async () => {
    const evil = "<img src=x onerror=alert(1)>";
    const exec = {
      summary_ro: `Pe scurt ${evil}`,
      lessons: [{
        id: "x-1", title_ro: `<b>Titlu</b> ${evil}`, summary_ro: evil,
        sections: [{ h_ro: "<i>Antet</i>", p_ro: `${evil} Buy Limit <script>1</script>` }],
        terms: ["<u>Termen</u>"],
      }],
    };
    const out = await panelExecutie(ctxOf(exec), routeOf());
    for (const tag of ["img", "b", "i", "u", "script"]) assert.equal(out.nodes.querySelector(tag), null, tag);
    assert.equal(textOf(out.nodes.querySelector(".learn-exec-sum")), `Pe scurt ${evil}`);
    assert.equal(textOf(out.nodes.querySelector(".kb-title")), `<b>Titlu</b> ${evil}`);
    assert.equal(textOf(out.nodes.querySelector(".kb-h")), "<i>Antet</i>");
    assert.equal(textOf(find(out.nodes, ".learn-terms", "a.chip")[0]), "<u>Termen</u>");
    assert.equal(find(out.nodes, ".learn-terms", "a.chip")[0].getAttribute("href"), "#/invata/glosar?q=%3Cu%3ETermen%3C%2Fu%3E");
  });
});

test("panelExecutie: without lessons (the file did not load) the tab says so instead of staying empty", () => {
  return onFakeDom(async () => {
    for (const exec of [{}, null, { lessons: [] }, { lessons: [{ id: "", title_ro: "" }] }]) {
      const out = await panelExecutie(ctxOf(exec), routeOf());
      assert.equal(out.nodes, undefined, "a plain node, not {nodes, after}");
      assert.match(textOf(out), /Nu am putut încărca lecțiile/);
      assert.equal(lessonsOnScreen(out).length, 0);
    }
    // a lesson without sections or terms is just its title and summary
    const out = await panelExecutie(ctxOf({ lessons: [{ id: "a", title_ro: "A", summary_ro: "S" }] }), routeOf());
    assert.equal(lessonsOnScreen(out.nodes).length, 1);
    assert.equal(out.nodes.querySelector(".learn-exec-sum"), null, "no summary card without a summary");
    assert.equal(out.nodes.querySelector(".learn-terms"), null);
  });
});

// ---- the deep links ----------------------------------------------------------------------------------------------------------------

test("a deep link #/invata/executie/<id> opens that lesson, scrolls to it and puts the focus on its title", () => {
  return onFakeDom(async () => {
    for (const lesson of raw.lessons) {
      const route = parse(`#/invata/executie/${lesson.id}`);
      assert.deepEqual(route.params, ["executie", lesson.id]);
      const out = await panelExecutie(ctxOf(raw), route);
      out.after();
      const open = lessonsOnScreen(out.nodes).filter((el) => el.open);
      assert.deepEqual(open.map((el) => el.getAttribute("id")), [`kb-${lesson.id}`], `${lesson.id}: exactly this one is open`);
      assert.equal(textOf(open[0].querySelector(".kb-title")), lesson.title_ro);
      assert.ok(open[0].scrolledTo, `${lesson.id}: scrolled to`);
      assert.equal(globalThis.document.activeElement, open[0].querySelector("summary"));
    }
    // no lesson in the route, or one that does not exist: nothing opens, nothing breaks
    for (const id of [undefined, "", "nu-exista"]) {
      const out = await panelExecutie(ctxOf(raw), routeOf(...(id === undefined ? [] : [id])));
      out.after();
      assert.equal(lessonsOnScreen(out.nodes).filter((el) => el.open).length, 0, JSON.stringify(id));
    }
  });
});

test("every „Lecția: …” link of every tip opens the lesson it names, in the tab, with the same title", () => {
  return onFakeDom(async () => {
    const kb = kbOf(raw);
    let checked = 0;
    for (const [id, tip] of Object.entries(raw.tips)) {
      if (!tip.lesson) continue;
      const row = tipRow({ id, severity: tip.severity, title_ro: "T", text_ro: "t", lesson: tip.lesson }, kb);
      const link = row.querySelector("a.tip-lesson");
      assert.ok(link, `${id}: the row has its lesson link`);
      const route = parse(link.getAttribute("href"));
      assert.deepEqual([route.name, route.params[0]], ["invata", "executie"], id);
      const out = await panelExecutie(ctxOf(raw), route);
      out.after();
      const open = lessonsOnScreen(out.nodes).filter((el) => el.open);
      assert.equal(open.length, 1, `${id}: one lesson opens`);
      assert.equal(open[0].getAttribute("id"), `kb-${tip.lesson}`, id);
      assert.equal(link.textContent, `Lecția: ${textOf(open[0].querySelector(".kb-title"))}`, `${id}: the link names the lesson that opens`);
      checked += 1;
    }
    assert.ok(checked >= 40, `${checked} tips with a lesson`);
  });
});

// ---- the Ghid tab -----------------------------------------------------------------------------------------------------------------

test("panelGhid: the topic card „Cum tranzacționezi” leads the topics, links to the tab and counts the lessons", () => {
  return onFakeDom(async () => {
    const none = async () => ({});
    const ctx = ctxOf(raw, { ui: none, patterns: none, indicators: none, signals: none, events: none, newsCategories: none, glossary: async () => glossary });
    const nodes = await panelGhid(ctx);
    const root = Array.isArray(nodes) ? nodes : [nodes];
    const cards = root.flatMap((n) => (n && typeof n === "object" && n.querySelectorAll ? n.querySelectorAll("a.learn-topic") : []));
    assert.ok(cards.length >= 6);
    const first = cards[0];
    assert.equal(first.getAttribute("href"), "#/invata/executie");
    assert.equal(textOf(first.querySelector(".learn-topic-title")), "Cum tranzacționezi");
    assert.equal(textOf(first.querySelector(".learn-topic-count")), "14 lecții");
    assert.equal(textOf(first.querySelector(".learn-topic-desc")), "Acțiune reală sau CFD, levier, ordine, ore, valută și taxe la XTB.");
    assert.deepEqual(cards.map((c) => c.getAttribute("href")).slice(0, 3), ["#/invata/executie", "#/invata/lumanari", "#/invata/indicatori"]);
    // without the file the card is still there, without a count
    const bare = await panelGhid(ctxOf({}, { ui: none, patterns: none, indicators: none, signals: none, events: none, newsCategories: none, glossary: async () => [] }));
    const card = (Array.isArray(bare) ? bare : [bare]).flatMap((n) => (n && n.querySelectorAll ? n.querySelectorAll("a.learn-topic") : []))[0];
    assert.equal(card.getAttribute("href"), "#/invata/executie");
    assert.equal(card.querySelector(".learn-topic-count"), null);
  });
});
