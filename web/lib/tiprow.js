// One execution tip as a row of a card (spec §5.1, §5.8), shared by the instrument page and Pozițiile mele: a severity icon, the
// title (an avertisment carries the visible label „Important” and a screen-reader prefix), the text with the English xStation terms
// marked lang="en", and the link „Lecția: …” to its lesson. The look belongs to the views (.tip-row … in instrument.css and in the
// STYLES of pozitii.js); this file only builds the markup.
import { h } from "./dom.js";
import { icon } from "./icons.js";
import { href } from "./router.js";
import { segments, lessonOf } from "./tips.js";

const TXT = Object.freeze({ important: "Important", lesson: "Lecția: ", settings: "Deschide Setări" });
const TONE = Object.freeze({ info: "is-info", "atenție": "is-warn", avertisment: "is-strong" });
const ICON = Object.freeze({ info: "info", "atenție": "warning", avertisment: "warning" });
const sevOf = (s) => (Object.hasOwn(TONE, s) ? s : "info");
// The lessons live in the Învață tab „executie”, which E9 adds: until it exists a lesson link would open nothing, so none is shown (set true with E9).
const LESSON_LINKS = false;

/** A text as DOM nodes with the English terms of xStation in <span lang="en"> (a screen reader then says them in English). */
export function textNodes(text) {
  return segments(text).map((s) => (s.lang ? h("span", { lang: s.lang }, s.text) : s.text));
}

// The title line: an avertisment gets the visible „Important” (hidden from a screen reader) and the same word as a spoken prefix.
function titleLine(title, sev) {
  if (!title && sev !== "avertisment") return null;
  return h("p", { class: "tip-title" },
    sev === "avertisment" ? [h("span", { class: "tip-imp", "aria-hidden": "true" }, TXT.important), h("span", { class: "sr-only" }, `${TXT.important}: `)] : null,
    textNodes(title));
}

// The lesson link, with the lesson's own title, or the link a tip carries (Setări); null when the tip has neither.
function links(tip, kb, lessons) {
  const lesson = lessons && tip.lesson ? lessonOf(kb, tip.lesson) : null;
  return [
    lesson ? h("a", { class: "tip-lesson", href: href("invata", "executie", lesson.id), "data-key": `lesson:${tip.id}` }, TXT.lesson, lesson.title_ro) : null,
    typeof tip.href === "string" && tip.href ? h("a", { class: "tip-lesson", href: tip.href, "data-key": `link:${tip.id}` }, TXT.settings) : null,
  ];
}

/**
 * A tip {id, severity, title_ro, text_ro, lesson, href?} -> div.tip-row.is-info|is-warn|is-strong (info, atenție, avertisment).
 * `kb` is the execution.json (for the lesson titles); `cls` adds a class; `extra` is more content for the end of the body (the proxy
 * chips); `lessons` shows the „Lecția: …” link (not before E9). null without a tip.
 */
export function tipRow(tip, kb, { cls, extra, lessons = LESSON_LINKS } = {}) {
  if (tip == null || typeof tip !== "object") return null;
  const sev = sevOf(tip.severity);
  return h("div", { class: ["tip-row", TONE[sev], cls], "data-tip": tip.id },
    icon(ICON[sev], { size: 18 }),
    h("div", { class: "tip-body" },
      titleLine(tip.title_ro, sev),
      tip.text_ro ? h("p", { class: "tip-text" }, textNodes(tip.text_ro)) : null,
      links(tip, kb, lessons),
      extra));
}

/**
 * The merged „Portofoliul tău” row {severity, title_ro, items: [tip]}: one icon and title (the highest severity of its items), then one
 * paragraph per item with its own title in bold (`lessons` as for tipRow). null without items.
 */
export function tipGroup(group, kb, { cls, lessons = LESSON_LINKS } = {}) {
  const items = Array.isArray(group?.items) ? group.items.filter((t) => t && typeof t === "object") : [];
  if (!items.length) return null;
  const sev = sevOf(group.severity);
  return h("div", { class: ["tip-row", "tip-group", TONE[sev], cls], "data-tip": "portofoliu" },
    icon(ICON[sev], { size: 18 }),
    h("div", { class: "tip-body" },
      titleLine(group.title_ro, sev),
      h("ul", { class: "tip-items" }, items.map((t) => h("li", { "data-tip": t.id },
        h("strong", null, textNodes(t.title_ro)), t.text_ro ? [" ", textNodes(t.text_ro)] : null, links(t, kb, lessons))))));
}
