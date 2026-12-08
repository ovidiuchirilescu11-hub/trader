// Scor (placeholder until M3): the paper-trading scorecard (spec §9.7) starts with the first
// recommendations tracked after the online publish. Until then the page explains how it works
// and previews what it will measure, without inventing numbers.
// Styles: injected once as <style id="scor-styles"> (the shared styles.css stays untouched).
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import { pageHead, sectionHead, card, stat } from "../lib/ui.js";
import { href, hrefQ } from "../lib/router.js";

export const needsLatest = false;

const RULES = [
  "În fiecare seară, primele 5 idei CUMPĂRĂ sunt „cumpărate” pe bani virtuali la deschiderea următoare, cu stop-ul și țintele din plan.",
  "Riscul e mereu același: 1% dintr-un cont virtual de 10.000 € pe fiecare tranzacție.",
  "La prima țintă se vinde jumătate, iar stop-ul urcă la prețul de intrare.",
  "Tranzacția se închide la stop, la a doua țintă, când verdictul devine VINDE sau după 20 de zile de bursă.",
];

// [label, glossary search]: the terms the scorecard uses, explained in Învață → Glosar.
const TERMS = [
  ["Paper trading", "Paper trading"], ["Rata de câștig", "Win rate"], ["R (unitatea de risc)", "R (unitate"],
  ["Expectanța", "Expectanță"], ["Drawdown", "Drawdown"],
];

export async function render(container) {
  ensureStyles();
  mount(container,
    pageHead("Scorul recomandărilor", { sub: "Cât de bine au ieșit recomandările aplicației, măsurat cinstit." }),
    h("section", { class: "card ph-card" },
      h("div", { class: "ph-hero", "aria-hidden": "true" },
        icon("scor", { size: 36 }),
        h("span", { class: "ph-hero-badge" }, icon("clock", { size: 16 }))),
      h("div", { class: "ph-body" },
        h("h2", { class: "ph-title" }, "Scorul pornește după publicarea online"),
        h("p", { class: "ph-text" }, "Aplicația își urmărește singură recomandările pe bani virtuali și îți arată sincer câte au ieșit bine."),
        h("p", { class: "ph-text" }, "Primele rezultate apar după publicarea online, odată cu primele recomandări urmărite. Până atunci nu există nimic de măsurat, așa că deocamdată nu vezi cifre aici."))),
    h("div", { class: "grid-2" },
      card({ title: "Cum se calculează", icon: "target" },
        h("ol", { class: "ph-steps" }, RULES.map((r, i) =>
          h("li", { class: "ph-step" }, h("span", { class: "ph-step-n", "aria-hidden": "true" }, String(i + 1)), h("p", null, r))))),
      card({ title: "Ce vei vedea aici", icon: "activity" },
        h("div", { class: "stats boxed" },
          stat("Tranzacții", "—"), stat("Rata de câștig", "—"), stat("Rezultat mediu", "—", { sub: "în R" }), stat("Scăderea maximă", "—")),
        h("p", { class: "ph-note" }, "Plus evoluția contului virtual față de indicele S&P 500, rezultatele pe clase de active și pe nivel de încredere, și separat semnalele scurte ale radarului."))),
    h("section", { class: "section" },
      sectionHead("Termenii, pe scurt", { sub: "Îi găsești explicați în glosar." }),
      h("div", { class: "chips" }, TERMS.map(([label, q]) =>
        h("a", { class: "chip", href: hrefQ("invata", ["glosar"], { q }) }, icon("help", { size: 14 }), label))),
      h("p", { class: "ph-note" }, "Vrei să înveți între timp? ", h("a", { href: href("invata") }, "Deschide Învață"), ".")));
}

function ensureStyles() {
  if (document.getElementById("scor-styles")) return;
  document.head.append(h("style", { id: "scor-styles" }, PLACEHOLDER_CSS));
}

// The .ph-card/.ph-hero rules are the same as in stiri.js: each placeholder carries its own copy,
// so either can be replaced alone in M3.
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
.ph-steps { display: flex; flex-direction: column; gap: 14px; margin: 0; padding: 0; list-style: none; }
.ph-step { position: relative; display: flex; align-items: flex-start; gap: 12px; }
.ph-step:not(:last-child)::before { content: ""; position: absolute; top: 30px; bottom: -12px; left: 13.5px; width: 1px; background: var(--border-strong); }
.ph-step-n {
  display: grid; place-items: center; flex: none; width: 28px; height: 28px; border: 1px solid rgba(41, 98, 255, .45);
  border-radius: 50%; background: var(--accent-bg); color: var(--accent-text); font-size: 13px; font-weight: 700;
}
.ph-step > p { padding-top: 3px; color: var(--text); font-size: 14px; line-height: 1.55; }
.ph-note { margin-top: 12px; color: var(--muted); font-size: 13px; line-height: 1.5; }
@media (min-width: 900px) {
  .ph-card { flex-direction: row; gap: 32px; padding: 32px; text-align: left; }
}
`;
