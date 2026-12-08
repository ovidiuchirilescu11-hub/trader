// Știri (placeholder until M3): news, the economic calendar and the 15-minute radar need the
// online publish (the live bundle). Until then the page explains what will appear here and
// sends the reader to the lessons about events and news categories.
// Styles: injected once as <style id="stiri-styles"> (the shared styles.css stays untouched).
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import { pageHead, sectionHead } from "../lib/ui.js";
import { href } from "../lib/router.js";

export const needsLatest = false;

function feature(ic, title, text) {
  return h("div", { class: "card ph-feature" },
    h("span", { class: "ph-feature-ic" }, icon(ic, { size: 20 })),
    h("div", null, h("h3", { class: "ph-feature-title" }, title), h("p", { class: "ph-feature-text" }, text)));
}

export async function render(container) {
  ensureStyles();
  mount(container,
    pageHead("Știri și calendar", { sub: "Știrile despre instrumentele tale și evenimentele economice ale săptămânii." }),
    h("section", { class: "card ph-card" },
      h("div", { class: "ph-hero", "aria-hidden": "true" },
        icon("stiri", { size: 36 }),
        h("span", { class: "ph-hero-badge" }, icon("clock", { size: 16 }))),
      h("div", { class: "ph-body" },
        h("h2", { class: "ph-title" }, "Știrile apar după publicarea online"),
        h("p", { class: "ph-text" }, "Știrile, calendarul economic și radarul de 15 minute se actualizează singure doar când aplicația rulează online. Până atunci, poți învăța ce înseamnă fiecare eveniment economic și fiecare tip de știre."),
        h("div", { class: "btn-row ph-actions" },
          h("a", { class: "btn primary", href: href("invata", "evenimente") }, icon("calendar", { size: 18 }), "Evenimente economice"),
          h("a", { class: "btn", href: href("invata", "stiri") }, icon("stiri", { size: 18 }), "Categorii de știri")))),
    h("section", { class: "section" },
      sectionHead("Ce vei vedea aici"),
      h("div", { class: "grid-3" },
        feature("calendar", "Calendarul economic", "Anunțurile zilei și ale săptămânii (inflație, dobânzi, locuri de muncă), cu importanța lor și ce înseamnă pentru piață."),
        feature("stiri", "Știrile, explicate", "Știrile despre instrumentele tale și despre piață, cu efectul probabil asupra prețului și ce poți face."),
        feature("zap", "Radarul de 15 minute", "La fiecare 15 minute, aplicația verifică piața și semnalează mișcările bruște care contează pentru tine."))));
}

function ensureStyles() {
  if (document.getElementById("stiri-styles")) return;
  document.head.append(h("style", { id: "stiri-styles" }, PLACEHOLDER_CSS));
}

// Same rules as in scor.js: each placeholder carries its own copy, so either can be replaced alone.
const PLACEHOLDER_CSS = `
.ph-card { display: flex; flex-direction: column; align-items: center; gap: 20px; padding: 32px 20px; text-align: center; }
.ph-hero {
  position: relative; display: grid; place-items: center; flex: none; width: 96px; height: 96px; border-radius: 28px;
  border: 1px solid rgba(41, 98, 255, .45); color: var(--accent-text);
  background: radial-gradient(circle at 30% 25%, rgba(41, 98, 255, .38), rgba(41, 98, 255, .08) 72%);
  box-shadow: 0 0 0 8px rgba(41, 98, 255, .06);
}
.ph-hero > .ic { width: 36px; height: 36px; }
.ph-hero-badge {
  position: absolute; right: -6px; bottom: -6px; display: grid; place-items: center; width: 32px; height: 32px;
  border: 2px solid var(--panel); border-radius: 50%; background: var(--panel-3); color: var(--warn);
}
.ph-body { display: flex; flex-direction: column; gap: 10px; max-width: 62ch; }
.ph-title { color: var(--strong); font-size: 20px; font-weight: 700; line-height: 1.3; }
.ph-text { color: var(--text); font-size: 15px; line-height: 1.55; }
.ph-actions { justify-content: center; margin-top: 6px; }
.ph-feature { display: flex; align-items: flex-start; gap: 14px; }
.ph-feature-ic { display: grid; place-items: center; flex: none; width: 40px; height: 40px; border-radius: 12px; background: var(--panel-3); color: var(--accent-text); }
.ph-feature-title { margin-bottom: 4px; color: var(--strong); font-size: 15px; font-weight: 650; }
.ph-feature-text { color: var(--muted); font-size: 14px; line-height: 1.5; }
@media (max-width: 639.98px) {
  .ph-actions > .btn { flex: 1 1 100%; }
}
@media (min-width: 900px) {
  .ph-card { flex-direction: row; gap: 32px; padding: 32px; text-align: left; }
  .ph-actions { justify-content: flex-start; }
}
`;
