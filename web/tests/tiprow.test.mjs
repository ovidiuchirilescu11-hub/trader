// web/lib/tiprow.js: one execution tip as a row (the instrument page and Pozițiile mele share it), on a fake DOM. The rules it keeps are
// spec §5.8: a visible „Important” plus a spoken one for an avertisment, the English xStation terms in lang="en", a lesson link that names
// its lesson, and every text of the knowledge base put in as text.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { tipRow, tipGroup, textNodes } from "../lib/tiprow.js";
import { kbOf } from "../lib/tips.js";

const kb = kbOf(JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url), "utf8")));

function onFakeDom(fn) {
  const dom = installFakeDom();
  try {
    return fn();
  } finally {
    dom.restore();
  }
}
const text = (node) => (typeof node === "string" ? node : node.textContent);

test("textNodes: the English terms of xStation are spans in English, the rest is plain text", () => {
  onFakeDom(() => {
    const nodes = textNodes("Buy Limit-ul și Sell Stop (vânzare automată)");
    assert.deepEqual(nodes.map(text), ["Buy Limit", "-ul și ", "Sell Stop", " (vânzare automată)"]);
    assert.deepEqual(nodes.map((n) => (typeof n === "string" ? null : n.getAttribute("lang"))), ["en", null, "en", null]);
    assert.deepEqual(textNodes(""), []);
    assert.deepEqual(textNodes(null), []);
  });
});

test("tipRow: an avertisment carries the visible label and the spoken one, an atenție and an info do not", () => {
  onFakeDom(() => {
    const row = tipRow({ id: "rezultate", severity: "avertisment", title_ro: "Rezultate financiare în curând", text_ro: "Nu intra chiar înainte.", lesson: "momentul" }, kb);
    assert.deepEqual(row.classes, ["tip-row", "is-strong"]);
    assert.equal(row.getAttribute("data-tip"), "rezultate");
    const title = row.querySelector(".tip-title");
    assert.equal(title.querySelector(".tip-imp").textContent, "Important");
    assert.equal(title.querySelector(".tip-imp").getAttribute("aria-hidden"), "true");
    assert.equal(title.querySelector(".sr-only").textContent, "Important: ");
    assert.equal(row.querySelector(".tip-text").textContent, "Nu intra chiar înainte.");

    const warn = tipRow({ id: "x", severity: "atenție", title_ro: "T", text_ro: "t" }, kb);
    assert.deepEqual(warn.classes, ["tip-row", "is-warn"]);
    assert.equal(warn.querySelector(".tip-imp"), null);
    assert.equal(warn.querySelector(".sr-only"), null);
    assert.deepEqual(tipRow({ id: "x", severity: "info", title_ro: "T", text_ro: "t" }, kb).classes, ["tip-row", "is-info"]);
    assert.deepEqual(tipRow({ id: "x", severity: "oricare", title_ro: "T" }, kb).classes, ["tip-row", "is-info"], "an unknown severity reads as info");
    assert.equal(tipRow(null, kb), null);
    assert.equal(tipRow("text", kb), null);
  });
});

test("tipRow: the lesson link names its lesson and goes to it; a tip with no lesson has no link", () => {
  onFakeDom(() => {
    const row = tipRow({ id: "poz_iesi", severity: "info", title_ro: "T", text_ro: "t", lesson: "ordine" }, kb);
    const link = row.querySelector("a.tip-lesson");
    assert.equal(link.textContent, "Lecția: Ordinele în xStation");
    assert.equal(link.getAttribute("href"), "#/invata/executie/ordine");
    assert.equal(link.getAttribute("data-key"), "lesson:poz_iesi", "a redraw can put the focus back on it");
    assert.equal(tipRow({ id: "x", severity: "info", title_ro: "T", lesson: null }, kb).querySelector("a"), null);
    assert.equal(tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "nu-exista" }, kb).querySelector("a"), null, "no link to a lesson the file does not hold");
    assert.equal(tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "ordine" }, kbOf({})).querySelector("a"), null, "nor before the file is loaded");
    // Setări tips have no lesson but a link of their own
    const settings = tipRow({ id: "cont_vechi", severity: "atenție", title_ro: "Actualizează suma din Setări", text_ro: "t", lesson: null, href: "#/setari" }, kb);
    assert.equal(settings.querySelector("a.tip-lesson").getAttribute("href"), "#/setari");
    assert.equal(settings.querySelector("a.tip-lesson").textContent, "Deschide Setări");
    // a tip with both has both, the lesson first
    const both = tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "greseli", href: "#/setari" }, kb);
    assert.deepEqual(both.querySelectorAll("a").map((a) => a.getAttribute("href")), ["#/invata/executie/greseli", "#/setari"]);
  });
});

test("tipRow: a lesson id that is not a plain word is encoded in the link, never read as part of the route", () => {
  onFakeDom(() => {
    const odd = kbOf({ lessons: [{ id: "a/b?c=d#e", title_ro: "Lecție ciudată" }] });
    const link = tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "a/b?c=d#e" }, odd).querySelector("a.tip-lesson");
    assert.equal(link.getAttribute("href"), "#/invata/executie/a%2Fb%3Fc%3Dd%23e");
    assert.equal(link.textContent, "Lecția: Lecție ciudată");
  });
});

test("tipRow: what the knowledge base says is put in as text, never as markup", () => {
  onFakeDom(() => {
    const row = tipRow({ id: "x", severity: "info", title_ro: "<b>Titlu</b>", text_ro: "<img src=x onerror=alert(1)> și Buy Stop" }, kb);
    assert.equal(row.querySelector(".tip-title").textContent, "<b>Titlu</b>");
    assert.equal(row.querySelector(".tip-text").textContent, "<img src=x onerror=alert(1)> și Buy Stop");
    assert.equal(row.querySelector("img"), null);
    assert.equal(row.querySelector("b"), null);
    assert.equal(row.querySelector("span[lang=\"en\"]").textContent, "Buy Stop");
  });
});

test("tipRow: extra content (the proxy chips) ends the body", () => {
  onFakeDom(() => {
    const extra = tipRow({ id: "veh_proxy", severity: "info", title_ro: "T", text_ro: "t", lesson: "ordine" }, kb, { cls: "exec-vehicle", extra: document.createElement("div") });
    assert.ok(extra.classes.includes("exec-vehicle"));
    assert.equal(extra.querySelector(".tip-body").children.at(-1).localName, "div");
  });
});

test("tipGroup: one row, the highest severity, one line per item with its own title", () => {
  onFakeDom(() => {
    const group = tipGroup({
      severity: "avertisment", title_ro: "Portofoliul tău",
      items: [
        { id: "fara_stop", severity: "avertisment", title_ro: "Poziții fără stop salvat: 1", text_ro: "Pune Sell Stop în xStation.", lesson: "ordine" },
        { id: "ritm", severity: "atenție", title_ro: "3 poziții noi în 7 zile", text_ro: "Lasă-o pentru săptămâna viitoare.", lesson: "greseli" },
      ],
    }, kb);
    assert.deepEqual(group.classes, ["tip-row", "tip-group", "is-strong"]);
    assert.equal(group.querySelector(".tip-title").querySelector(".tip-imp").textContent, "Important");
    const items = group.querySelectorAll("li");
    assert.deepEqual(items.map((li) => li.getAttribute("data-tip")), ["fara_stop", "ritm"]);
    assert.equal(items[0].querySelector("strong").textContent, "Poziții fără stop salvat: 1");
    assert.match(items[1].textContent, /^3 poziții noi în 7 zile Lasă-o/);
    assert.equal(items[1].querySelector("a.tip-lesson").getAttribute("href"), "#/invata/executie/greseli");
    assert.equal(tipGroup({ severity: "info", title_ro: "x", items: [] }, kb), null);
    assert.equal(tipGroup(null, kb), null);
  });
});

// ---- one link per lesson on a card (`seen`) ----------------------------------------------------------------------------------

const lessonLinks = (el) => el.querySelectorAll("a.tip-lesson").filter((a) => a.getAttribute("data-key").startsWith("lesson:"));

test("tipRow with `seen`: a lesson is linked once per card, by the first row that has it; a Setări link is not a lesson", () => {
  onFakeDom(() => {
    const seen = new Set();
    const a = tipRow({ id: "ordin_stop", severity: "info", title_ro: "A", text_ro: "t", lesson: "ordine" }, kb, { seen });
    const b = tipRow({ id: "ordin_limita", severity: "info", title_ro: "B", text_ro: "t", lesson: "ordine", href: "#/setari" }, kb, { seen });
    const c = tipRow({ id: "ritm", severity: "info", title_ro: "C", text_ro: "t", lesson: "greseli" }, kb, { seen });
    assert.deepEqual(lessonLinks(a).map((x) => x.getAttribute("href")), ["#/invata/executie/ordine"]);
    assert.deepEqual(lessonLinks(b), [], "„Ordinele în xStation” is already linked above");
    assert.deepEqual(b.querySelectorAll("a.tip-lesson").map((x) => x.textContent), ["Deschide Setări"], "but the link the tip carries stays");
    assert.deepEqual(lessonLinks(c).map((x) => x.getAttribute("href")), ["#/invata/executie/greseli"]);
    assert.deepEqual([...seen], ["ordine", "greseli"], "the card remembers the lessons in display order");
    // a tip whose lesson the file does not hold, or that has none, links nothing and takes nothing from the card
    const odd = tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "nu-exista" }, kb, { seen });
    const none = tipRow({ id: "y", severity: "info", title_ro: "T", lesson: null }, kb, { seen });
    assert.equal(odd.querySelector("a"), null);
    assert.equal(none.querySelector("a"), null);
    assert.equal(seen.size, 2);
  });
});

test("tipRow with `seen`: every card starts with its own Set, and without one every row links its lesson", () => {
  onFakeDom(() => {
    const tip = { id: "ordin_stop", severity: "info", title_ro: "A", text_ro: "t", lesson: "ordine" };
    assert.equal(lessonLinks(tipRow(tip, kb, { seen: new Set() })).length, 1);
    assert.equal(lessonLinks(tipRow(tip, kb, { seen: new Set() })).length, 1, "a redraw builds a new Set: the first row has its link again");
    assert.equal(lessonLinks(tipRow(tip, kb)).length, 1);
    assert.equal(lessonLinks(tipRow(tip, kb, {})).length, 1, "no Set, no memory: a row on its own always links its lesson");
    const shared = new Set();
    tipRow(tip, kb, { seen: shared });
    assert.equal(lessonLinks(tipRow(tip, kb, { seen: shared })).length, 0);
  });
});

test("tipGroup with `seen`: its items share the card's Set, before and after the rows around it", () => {
  onFakeDom(() => {
    const items = [
      { id: "fara_stop", severity: "avertisment", title_ro: "Poziții fără stop salvat: 1", text_ro: "Pune Sell Stop în xStation.", lesson: "ordine" },
      { id: "ritm", severity: "atenție", title_ro: "3 poziții noi în 7 zile", text_ro: "t", lesson: "greseli" },
      { id: "risc_total", severity: "atenție", title_ro: "Risc total", text_ro: "t", lesson: "greseli" },
    ];
    const group = { severity: "avertisment", title_ro: "Portofoliul tău", items };
    // the group first: its first item with each lesson keeps the link, and a row below it does not repeat „Ordinele în xStation”
    const seen = new Set();
    const g = tipGroup(group, kb, { seen });
    assert.deepEqual(g.querySelectorAll("li").map((li) => lessonLinks(li).map((a) => a.getAttribute("data-key"))), [["lesson:fara_stop"], ["lesson:ritm"], []]);
    const below = tipRow({ id: "ordin_stop", severity: "info", title_ro: "A", text_ro: "t", lesson: "ordine" }, kb, { seen });
    assert.deepEqual(lessonLinks(below), []);
    // a row first: the group keeps no second link to it
    const above = new Set();
    tipRow({ id: "ordin_stop", severity: "info", title_ro: "A", text_ro: "t", lesson: "ordine" }, kb, { seen: above });
    const g2 = tipGroup(group, kb, { seen: above });
    assert.deepEqual(g2.querySelectorAll("li").map((li) => lessonLinks(li).length), [0, 1, 0]);
    // no Set: every item links its lesson, as before
    assert.deepEqual(tipGroup(group, kb).querySelectorAll("li").map((li) => lessonLinks(li).length), [1, 1, 1]);
  });
});
