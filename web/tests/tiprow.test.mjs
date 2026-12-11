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

test("tipRow: no lesson link while the Învață tab has no lessons (E9), and none for a tip without one", () => {
  onFakeDom(() => {
    const tip = { id: "poz_iesi", severity: "info", title_ro: "T", text_ro: "t", lesson: "ordine" };
    assert.equal(tipRow(tip, kb).querySelector("a"), null, "a link would lead to a tab that is not there");
    assert.doesNotMatch(tipRow(tip, kb).textContent, /Lecția/);
    assert.equal(tipGroup({ severity: "info", title_ro: "x", items: [tip] }, kb).querySelector("a"), null);
    // a link of the tip's own (Setări) is not a lesson and stays
    const settings = tipRow({ id: "cont_vechi", severity: "atenție", title_ro: "Actualizează suma din Setări", text_ro: "t", lesson: "greseli", href: "#/setari" }, kb);
    assert.deepEqual(settings.querySelectorAll("a").map((a) => a.getAttribute("href")), ["#/setari"]);
  });
});

test("tipRow: the lesson link, once lessons are on, names its lesson and goes to it; a tip with no lesson has no link", () => {
  onFakeDom(() => {
    const row = tipRow({ id: "poz_iesi", severity: "info", title_ro: "T", text_ro: "t", lesson: "ordine" }, kb, { lessons: true });
    const link = row.querySelector("a.tip-lesson");
    assert.equal(link.textContent, "Lecția: Ordinele în xStation");
    assert.equal(link.getAttribute("href"), "#/invata/executie/ordine");
    assert.equal(link.getAttribute("data-key"), "lesson:poz_iesi", "a redraw can put the focus back on it");
    assert.equal(tipRow({ id: "x", severity: "info", title_ro: "T", lesson: null }, kb, { lessons: true }).querySelector("a"), null);
    assert.equal(tipRow({ id: "x", severity: "info", title_ro: "T", lesson: "nu-exista" }, kb, { lessons: true }).querySelector("a"), null);
    // Setări tips have no lesson but a link of their own
    const settings = tipRow({ id: "cont_vechi", severity: "atenție", title_ro: "Actualizează suma din Setări", text_ro: "t", lesson: null, href: "#/setari" }, kb, { lessons: true });
    assert.equal(settings.querySelector("a.tip-lesson").getAttribute("href"), "#/setari");
    assert.equal(settings.querySelector("a.tip-lesson").textContent, "Deschide Setări");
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
    }, kb, { lessons: true });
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
