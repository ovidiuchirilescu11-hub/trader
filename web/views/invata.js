// Învață: the knowledge-base browser. Route #/invata/<tab>[/<item>][?q=…&f=…].
// Tabs: ghid · executie · lumanari · indicatori · semnale · evenimente · stiri · glosar.
// Every explanation comes from /data/kb/*.json (lib/kb.js); this file only adds headings, the
// grouping and the signal titles (the engine registry's label_ro, plan M1 Task 10).
//
// Deep links other views can use:
//   #/invata/executie/<lesson id>      opens that lesson of „Cum tranzacționezi” (e.g. #/invata/executie/ordine); the
//                                      „Lecția: …” links of the execution tips (lib/tiprow.js) use it
//   #/invata/lumanari/<pattern id>     opens that pattern (e.g. #/invata/lumanari/hammer)
//   #/invata/indicatori/<key>, #/invata/semnale/<signal id>, #/invata/evenimente/<key>,
//   #/invata/stiri/<key>               open and scroll to that item
//   #/invata/glosar?q=<text>           glossary filtered by a term
//
// Styles: the view's CSS (LEARN_CSS below) is injected once as <style id="learn-styles">, so the
// shared styles.css stays untouched; it only uses the design-system tokens.
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import { fold, stripDiacritics, plural, moodTone } from "../lib/format.js";
import { pageHead, sectionHead, card, tabs, chip, empty, skeleton, openSheet, badge, conf } from "../lib/ui.js";
import { href, hrefQ, go } from "../lib/router.js";
import { textNodes } from "../lib/tiprow.js";
import { PATTERN_SHAPES, PATTERN_DIR, renderPatternSvg } from "../lib/patterns-svg.js";

export const needsLatest = false;

const TABS = [
  { key: "ghid", label: "Cum folosești aplicația" },
  { key: "executie", label: "Cum tranzacționezi" },
  { key: "lumanari", label: "Lumânări" },
  { key: "indicatori", label: "Indicatori" },
  { key: "semnale", label: "Semnale" },
  { key: "evenimente", label: "Evenimente economice" },
  { key: "stiri", label: "Categorii de știri" },
  { key: "glosar", label: "Glosar" },
];

// Families of indicators and signals, in the engine's order (plan M1 Task 10, FAMILY_RO).
const FAMILY = {
  trend: { label: "Trend", desc: "Încotro merge prețul și cât de puternic." },
  momentum: { label: "Momentum", desc: "Cât de repede urcă sau coboară prețul și când a mers prea departe." },
  volatility: { label: "Volatilitate", desc: "Cât de mult se mișcă prețul de la o zi la alta." },
  volume: { label: "Volum", desc: "Cât de mult se tranzacționează: arată dacă mișcarea prețului are susținere." },
  candles: { label: "Lumânări", desc: "Modele de lumânări apărute într-un loc important." },
  levels: { label: "Niveluri", desc: "Prețuri la care piața s-a oprit sau s-a întors în trecut." },
  structure: { label: "Structură", desc: "Ordinea vârfurilor și a minimelor: cum se construiește un trend." },
  figures: { label: "Figuri", desc: "Forme mari pe grafic, care se conturează în câteva săptămâni." },
  divergences: { label: "Divergențe", desc: "Când prețul și un indicator nu mai spun același lucru." },
};
const FAMILY_ORDER = Object.keys(FAMILY);

// Signal titles and directions: the label_ro of each signal in the engine registry.
const SIGNALS = {
  ema20_50_up: ["EMA 20 trece peste EMA 50", 1], ema20_50_dn: ["EMA 20 trece sub EMA 50", -1],
  ema200_up: ["Prețul trece peste media de 200 de zile", 1], ema200_dn: ["Prețul trece sub media de 200 de zile", -1],
  golden_cross: ["Golden cross (SMA 50 peste SMA 200)", 1], death_cross: ["Death cross (SMA 50 sub SMA 200)", -1],
  macd_up: ["MACD trece peste linia de semnal", 1], macd_dn: ["MACD trece sub linia de semnal", -1],
  macd_zero_up: ["MACD trece peste zero", 1], macd_zero_dn: ["MACD trece sub zero", -1],
  adx_up: ["Începe un trend puternic în sus (ADX > 25)", 1], adx_dn: ["Începe un trend puternic în jos (ADX > 25)", -1],
  psar_up: ["Parabolic SAR se întoarce în sus", 1], psar_dn: ["Parabolic SAR se întoarce în jos", -1],
  supertrend_up: ["SuperTrend devine pozitiv", 1], supertrend_dn: ["SuperTrend devine negativ", -1],
  ichimoku_up: ["Prețul iese peste norul Ichimoku", 1], ichimoku_dn: ["Prețul coboară sub norul Ichimoku", -1],
  tk_up: ["Tenkan trece peste Kijun (Ichimoku)", 1], tk_dn: ["Tenkan trece sub Kijun (Ichimoku)", -1],
  aroon_up: ["Aroon: noile maxime domină", 1], aroon_dn: ["Aroon: noile minime domină", -1],
  vortex_up: ["Vortex se întoarce pozitiv", 1], vortex_dn: ["Vortex se întoarce negativ", -1],
  rsi_os_exit: ["RSI iese din zona de supravânzare (30)", 1], rsi_ob_exit: ["RSI iese din zona de supracumpărare (70)", -1],
  rsi_50_up: ["RSI trece peste 50", 1], rsi_50_dn: ["RSI trece sub 50", -1],
  stoch_up: ["Stochastic se întoarce în sus din supravânzare", 1], stoch_dn: ["Stochastic se întoarce în jos din supracumpărare", -1],
  stochrsi_up: ["Stoch RSI se întoarce în sus", 1], stochrsi_dn: ["Stoch RSI se întoarce în jos", -1],
  willr_up: ["Williams %R iese din supravânzare", 1], willr_dn: ["Williams %R iese din supracumpărare", -1],
  cci_up: ["CCI revine peste −100", 1], cci_dn: ["CCI coboară sub +100", -1],
  roc_up: ["ROC trece pe pozitiv", 1], roc_dn: ["ROC trece pe negativ", -1],
  ao_up: ["Awesome Oscillator trece peste zero", 1], ao_dn: ["Awesome Oscillator trece sub zero", -1],
  trix_up: ["TRIX trece peste semnal", 1], trix_dn: ["TRIX trece sub semnal", -1],
  kst_up: ["KST trece peste semnal", 1], kst_dn: ["KST trece sub semnal", -1],
  uo_up: ["Ultimate Oscillator iese din supravânzare", 1], uo_dn: ["Ultimate Oscillator iese din supracumpărare", -1],
  bb_lo_reentry: ["Prețul revine în benzile Bollinger de jos", 1], bb_up_reentry: ["Prețul revine în benzile Bollinger de sus", -1],
  squeeze_up: ["Ieșire în sus după comprimarea volatilității", 1], squeeze_dn: ["Ieșire în jos după comprimarea volatilității", -1],
  keltner_up: ["Ieșire peste canalul Keltner", 1], keltner_dn: ["Ieșire sub canalul Keltner", -1],
  donchian_up: ["Nou maxim de 20 de zile (breakout Donchian)", 1], donchian_dn: ["Nou minim de 20 de zile (breakdown Donchian)", -1],
  obv_up: ["OBV: volumul începe să susțină creșterea", 1], obv_dn: ["OBV: volumul începe să susțină scăderea", -1],
  cmf_up: ["Chaikin Money Flow devine pozitiv", 1], cmf_dn: ["Chaikin Money Flow devine negativ", -1],
  mfi_up: ["MFI iese din supravânzare", 1], mfi_dn: ["MFI iese din supracumpărare", -1],
  vol_surge_up: ["Volum de peste 2× media pe o lumânare mare verde", 1], vol_surge_dn: ["Volum de peste 2× media pe o lumânare mare roșie", -1],
  cdl_bull_at_support: ["Formațiune de cumpărare pe suport", 1], cdl_bear_at_resistance: ["Formațiune de vânzare la rezistență", -1],
  support_bounce: ["Respingere de pe suport", 1], resistance_reject: ["Respingere de la rezistență", -1],
  breakout_res: ["Ieșire peste rezistență", 1], breakdown_sup: ["Ruptură sub suport", -1],
  fib_bounce: ["Revenire de pe un nivel Fibonacci", 1], fib_reject: ["Respingere de la un nivel Fibonacci", -1],
  high52_break: ["Nou maxim de 52 de săptămâni", 1], low52_break: ["Nou minim de 52 de săptămâni", -1],
  bos_up: ["Rupere de structură în sus (BOS)", 1], bos_dn: ["Rupere de structură în jos (BOS)", -1],
  choch_up: ["Schimbare de caracter în sus (CHoCH)", 1], choch_dn: ["Schimbare de caracter în jos (CHoCH)", -1],
  fvg_up: ["Gol de valoare (FVG) în sus", 1], fvg_dn: ["Gol de valoare (FVG) în jos", -1],
  ob_bull: ["Retestare a unui order block de cumpărare", 1], ob_bear: ["Retestare a unui order block de vânzare", -1],
  trend_turn_up: ["Trendul devine ascendent", 1], trend_turn_dn: ["Trendul devine descendent", -1],
  div_rsi_bull: ["Divergență pozitivă RSI", 1], div_rsi_bear: ["Divergență negativă RSI", -1],
  div_rsi_hbull: ["Divergență ascunsă pozitivă RSI", 1], div_rsi_hbear: ["Divergență ascunsă negativă RSI", -1],
  div_macd_bull: ["Divergență pozitivă MACD", 1], div_macd_bear: ["Divergență negativă MACD", -1],
  div_obv_bull: ["Divergență pozitivă OBV", 1], div_obv_bear: ["Divergență negativă OBV", -1],
};
const FIGURE_DIR = {
  double_top: -1, double_bottom: 1, tri_asc: 1, tri_desc: -1, tri_sym: 0, rect: 0,
  flag_bull: 1, flag_bear: -1, hs_top: -1, hs_bottom: 1,
};

const PATTERN_GROUPS = [
  [1, "Dintr-o singură lumânare"], [2, "Din două lumânări"], [3, "Din trei lumânări"], [5, "Din cinci lumânări"],
];
const PATTERN_FILTERS = [
  { key: "", label: "Toate" }, { key: "b", label: "De cumpărare", dir: 1 },
  { key: "s", label: "De vânzare", dir: -1 }, { key: "n", label: "Indecizie", dir: 0 },
];
const CONTEXT_RO = { down: "Apare în trend descendent", up: "Apare în trend ascendent", none: "Apare în orice trend" };
const IMPORTANCE = {
  3: ["Impact mare", "Anunțurile care mișcă cel mai des și cel mai puternic piețele."],
  2: ["Impact mediu", "Pot mișca vizibil moneda și bursa țării respective."],
  1: ["Impact mic", "Contează mai puțin; mișcă piața doar la surprize mari."],
};
const NEWS_SCOPES = {
  macro: ["Economie și politică", "Inflație, dobânzi, comerț, conflicte: știri care mișcă toată piața."],
  company: ["Companii", "Rezultate, prognoze, procese, conducere: știri despre o singură firmă."],
  crypto: ["Crypto", "Știri care mișcă monedele digitale."],
  sector: ["Sectoare", "Știri care mișcă un sector întreg, de exemplu petrolul."],
  market: ["Bursa de la București", "Știri despre piața românească."],
};
const NEWS_FILTERS = [
  { key: "", label: "Toate" }, { key: "p", label: "Pozitive", dir: 1 },
  { key: "m", label: "Negative", dir: -1 }, { key: "x", label: "Mixte", dir: 0 },
];
const NEWS_DIR = { 1: ["Pozitiv", "up", "arrow-up"], [-1]: ["Negativ", "down", "arrow-down"], 0: ["Mixt", "ghost", null] };
const ROUTE_NAMES = {
  Azi: "azi", Top: "top", "Știri": "stiri", "Caută": "cauta", Scor: "scor",
  "Pozițiile mele": "pozitii", "Învață": "invata", "Setări": "setari",
};
// Short names of the risk flags, the same as on Azi (to be shared); the explanations come from ui.json.
const FLAG_SHORT = {
  earnings: "Rezultate financiare curând", macro: "Eveniment economic", volatil: "Volatil", news: "Știri negative",
  illiquid: "Lichiditate mică", rr: "Aproape de rezistență", not_tradable: "Doar context",
};
const BOTH_WAYS = '<svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M4 12h16M8 8l-4 4 4 4M16 8l4 4-4 4"/></svg>';

// ---- small building blocks ---------------------------------------------------------------

const asList = (x) => (Array.isArray(x) ? x : x && typeof x === "object" ? Object.values(x) : []);
const byName = (a, b) => String(a).localeCompare(String(b), "ro");
const smooth = () => (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

/** Direction chip for patterns: De cumpărare / De vânzare / Indecizie. */
function dirChip(d) {
  if (d > 0) return chip("De cumpărare", { tone: "up", icon: "arrow-up" });
  if (d < 0) return chip("De vânzare", { tone: "down", icon: "arrow-down" });
  return chip("Indecizie", { tone: "ghost" });
}

/** Compact direction mark (arrow in a tinted square) at the start of a signal row. */
function dirMark(d) {
  const [cls, text] = d > 0 ? ["up", "De cumpărare"] : d < 0 ? ["down", "De vânzare"] : ["flat", "În oricare direcție"];
  return h("span", { class: ["kb-mark", cls], title: text },
    d ? icon(d > 0 ? "arrow-up" : "arrow-down", { size: 16 }) : h("span", { class: "kb-mark-ic", html: BOTH_WAYS }),
    h("span", { class: "sr-only" }, `${text}: `));
}

/** A labelled paragraph inside an explanation. */
function block(label, text, ic) {
  if (!text) return null;
  return h("div", { class: "kb-block" },
    h("h3", { class: "kb-h" }, ic ? icon(ic, { size: 14 }) : null, label),
    h("p", null, text));
}

/** The tip at the end of an explanation. */
function tip(text, label = "Sfat") {
  return text ? h("p", { class: "note kb-tip" }, h("strong", null, `${label}: `), text) : null;
}

/** Expandable row (native <details>): keyboard and screen-reader friendly by default. */
function item({ id, title, lead, end, body }) {
  return h("details", { class: "kb-item", id: id ? `kb-${id}` : null },
    h("summary", { class: "kb-sum" },
      lead ?? null,
      h("span", { class: "kb-main" },
        h("span", { class: "kb-title" }, title),
        end ? h("span", { class: "kb-end" }, end) : null),
      icon("chevron-down", { cls: "kb-chev", size: 18 })),
    h("div", { class: "kb-body" }, body));
}

/** Chip label with a count: "Toate 61". */
const counted = (label, n) => [label, h("span", { class: "chip-n" }, String(n))];

/**
 * A row of toggle chips built once (so keyboard focus survives a pick); set(key) only updates
 * the pressed state. options: [{key, label, n}].
 */
function filterChips(options, label, onPick) {
  const buttons = options.map((o) => {
    const b = chip(counted(o.label, o.n), { onClick: () => onPick(o.key) });
    b.dataset.key = o.key;
    return b;
  });
  return {
    el: h("div", { class: "chips", role: "group", "aria-label": label }, buttons),
    set(key) {
      for (const b of buttons) {
        const on = b.dataset.key === key;
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      }
    },
  };
}

/** Text with every match of q (diacritics- and case-insensitive) wrapped in <mark>. */
function highlight(text, q) {
  const t = String(text ?? "");
  const needle = stripDiacritics(q).toLowerCase().trim();
  const hay = stripDiacritics(t).toLowerCase();
  if (!needle || hay.length !== t.length) return t;
  const out = [];
  let from = 0;
  for (let i = hay.indexOf(needle); i >= 0; i = hay.indexOf(needle, i + needle.length)) {
    if (i > from) out.push(t.slice(from, i));
    out.push(h("mark", null, t.slice(i, i + needle.length)));
    from = i + needle.length;
  }
  if (from < t.length) out.push(t.slice(from));
  return out;
}

/** Search box with a magnifier icon. onInput is debounced and stops once the view is left. */
function searchBox({ value = "", placeholder, label, onInput, signal }) {
  let timer = null;
  const input = h("input", {
    class: "input", type: "search", value, placeholder, "aria-label": label,
    autocomplete: "off", spellcheck: "false", enterkeyhint: "search",
    onInput: (e) => {
      clearTimeout(timer);
      const v = e.target.value;
      timer = setTimeout(() => { if (!signal?.aborted) onInput(v); }, 120);
    },
  });
  signal?.addEventListener("abort", () => clearTimeout(timer), { once: true });
  return { el: h("div", { class: "learn-search" }, icon("cauta", { size: 18, cls: "learn-search-ic" }), input), input };
}

/** Mirror the view state (filter, search) in the URL without re-rendering. */
function mirror(tab, query, signal) {
  if (!signal?.aborted) go(hrefQ("invata", [tab], query), { silent: true });
}

/** Open (and scroll to) the item of a deep link such as #/invata/indicatori/rsi. */
function revealItem(root, id) {
  if (!id) return;
  const el = root.querySelector(`#kb-${CSS.escape(id)}`);
  if (!el) return;
  el.open = true;
  requestAnimationFrame(() => {
    el.scrollIntoView({ block: "start" });
    el.querySelector("summary")?.focus({ preventScroll: true });
  });
}

/**
 * Long lists split into sections: "Sari la" chips on narrow screens, the sections, and a sticky
 * index beside them from 1100px. groups: [{key, label, desc, count, items, extra}].
 */
function sections(groups, { jump = true } = {}) {
  const goTo = (key) => document.getElementById(`fam-${key}`)?.scrollIntoView({ block: "start", behavior: smooth() });
  const many = groups.length > 1;
  return [
    jump && many ? h("nav", { class: "chips learn-jump", "aria-label": "Sari la o secțiune" }, groups.map((g) =>
      h("button", { class: "chip", type: "button", onClick: () => goTo(g.key) }, counted(g.label, g.items.length)))) : null,
    h("div", { class: ["learn-layout", many && "with-aside"] },
      h("div", { class: "learn-main" }, groups.map(({ key, label, desc, items, count, extra }) =>
        h("section", { class: "section learn-family", id: `fam-${key}` },
          sectionHead(label, { sub: desc, action: count ? h("span", { class: "learn-count" }, count) : null }),
          extra ?? null,
          h("div", { class: "kb-list" }, items)))),
      many ? h("nav", { class: "learn-aside", "aria-label": "Pe această pagină" },
        h("p", { class: "learn-aside-title" }, "Pe această pagină"),
        h("ul", null, groups.map((g) => h("li", null,
          h("button", { class: "learn-aside-link", type: "button", onClick: () => goTo(g.key) },
            h("span", null, g.label), h("span", { class: "learn-aside-n num" }, String(g.items.length))))))) : null),
  ];
}

function loadFailed(what) {
  return h("section", { class: "card" }, empty({
    icon: "warning", title: `Nu am putut încărca ${what}`,
    text: "Verifică conexiunea și încearcă din nou.", action: { label: "Reîncarcă", onClick: () => location.reload() },
  }));
}

// ---- tab: Cum folosești aplicația ------------------------------------------------------

/** Onboarding step text with „Azi”, „Top”… turned into links to those screens. */
function linkify(text) {
  return String(text).split(/(„[^”]+”)/).map((part) => {
    const m = /^„([^”]+)”$/.exec(part);
    const route = m && ROUTE_NAMES[m[1]];
    return route ? ["„", h("a", { href: href(route) }, m[1]), "”"] : part;
  });
}

async function headOk(url, signal) {
  try {
    const r = await fetch(url, { method: "HEAD", cache: "no-store", signal });
    return r.ok;
  } catch {
    return false;
  }
}

function pdfCard() {
  return h("section", { class: "card tone-accent learn-pdf" },
    h("span", { class: "learn-pdf-ic" }, icon("invata", { size: 26 })),
    h("div", { class: "learn-pdf-text" },
      h("h3", { class: "card-title" }, "Ghidul de day trading (PDF)"),
      h("p", { class: "card-sub" }, "Ghidul complet, de citit pe îndelete: regula de 1% și mărimea poziției, tipurile de ordine, lumânările, știrile, psihologia, checklist-ul dinaintea fiecărei tranzacții și taxele în România.")),
    h("a", { class: "btn primary", href: "/ghid.pdf", target: "_blank", rel: "noopener" }, icon("external", { size: 18 }), "Deschide ghidul"));
}

function topicCard(tab, ic, title, count, text) {
  return h("a", { class: "card learn-topic", href: href("invata", tab) },
    h("span", { class: "learn-topic-ic" }, icon(ic, { size: 22 })),
    h("span", { class: "learn-topic-text" },
      h("span", { class: "learn-topic-title" }, title),
      count ? h("span", { class: "learn-topic-count" }, count) : null,
      h("span", { class: "learn-topic-desc" }, text)),
    icon("chevron-right", { cls: "row-chev" }));
}

function labelList(entries, renderLabel) {
  return h("dl", { class: "learn-labels" }, entries.map(([k, text]) =>
    h("div", { class: "learn-label" }, h("dt", null, renderLabel(k)), h("dd", null, text))));
}

/** The tab „Cum folosești aplicația” (ghid): the PDF, the routine, the topics (one card per tab) and the meaning of the labels. */
export async function panelGhid(ctx) {
  const [ui, pats, inds, sigs, evs, news, gl, exec] = await Promise.all([
    ctx.kb.ui(), ctx.kb.patterns(), ctx.kb.indicators(), ctx.kb.signals(), ctx.kb.events(), ctx.kb.newsCategories(),
    ctx.kb.glossary(), ctx.kb.execution(),
  ]);
  const steps = asList(ui.onboarding).filter((s) => typeof s === "string" && s);
  const pdfSlot = h("div", { class: "learn-pdf-slot" });
  headOk("/ghid.pdf", ctx.signal).then((ok) => {
    if (ok && !ctx.signal.aborted) mount(pdfSlot, pdfCard());
  });
  const nSignals = Object.keys(sigs).filter((k) => k !== "figures").length;
  const nFigures = Object.keys(sigs.figures ?? {}).length;
  const count = (n, one, many, suffix = "") => (n ? `${plural(n, one, many)}${suffix}` : null);
  const ref = [
    ["Verdictele", "Ce îți spune aplicația despre fiecare instrument.", ui.verdicts, (k) => badge(k)],
    ["Încrederea", "Câte tipuri diferite de semnale susțin verdictul.", ui.confidence, (k) => conf(k, { label: true })],
    ["Cât de credibil e un semnal", "Cum a funcționat semnalul în trecut, pe același instrument.", ui.labels, (k) => h("strong", null, k)],
    ["Starea pieței", "Cum arată bursa în ansamblu, pe ecranul Azi.", ui.moods, (k) => chip(k, { tone: moodTone(k) })],
    ["Avertismentele de risc", "Ce înseamnă semnele de atenție de pe Azi și de pe pagina instrumentului.", ui.risk_flags,
      (k) => chip(FLAG_SHORT[k] ?? k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " "), { tone: "warn", icon: "warning" })],
    ["Ce faci cu o poziție", "Sfatul zilnic pentru fiecare poziție deschisă.", ui.position_actions, (k) => h("strong", null, k)],
  ].filter(([, , obj]) => obj && typeof obj === "object" && Object.keys(obj).length);

  return [pdfSlot, h("div", { class: "learn-ghid" },
    steps.length ? card({ title: "Rutina ta, pas cu pas", sub: "Ce faci în aplicație, de la starea pieței până la ordinul din XTB.", icon: "check", cls: "learn-g-steps" },
      h("ol", { class: "learn-steps" }, steps.map((s, i) =>
        h("li", { class: "learn-step" }, h("span", { class: "learn-step-n", "aria-hidden": "true" }, String(i + 1)), h("p", null, linkify(s)))))) : null,
    h("section", { class: "section learn-g-topics" },
      sectionHead("Ce poți învăța aici", { sub: "Lecții scurte, cu exemple, de citit oricând." }),
      h("div", { class: "learn-topics" },
        topicCard("executie", "tool", "Cum tranzacționezi", executieTopic(exec).count, "Acțiune reală sau CFD, levier, ordine, ore, valută și taxe la XTB."),
        topicCard("lumanari", "candles", "Lumânări", count(Object.keys(pats).length, "model", "modele", ", cu desen"), "Ce spun formele lumânărilor despre cumpărători și vânzători."),
        topicCard("indicatori", "activity", "Indicatori", count(Object.keys(inds).length, "indicator", "indicatori"), "RSI, MACD, mediile mobile și ceilalți indicatori de pe grafic."),
        topicCard("semnale", "zap", "Semnale", nSignals ? `${plural(nSignals, "semnal", "semnale")}${nFigures ? ` și ${plural(nFigures, "figură", "figuri")}` : ""}` : null, "Ce a observat aplicația când îți dă un motiv de cumpărare sau de vânzare."),
        topicCard("evenimente", "calendar", "Evenimente economice", count(asList(evs).length, "eveniment", "evenimente"), "Inflație, dobânzi, locuri de muncă: anunțurile care mișcă piețele."),
        topicCard("stiri", "stiri", "Categorii de știri", count(asList(news).length, "categorie", "categorii"), "Cum mișcă prețul fiecare tip de știre și ce poți face."),
        topicCard("glosar", "help", "Glosar", count(asList(gl).length, "termen", "termeni"), "Termenii de bursă, explicați pe scurt."))),
    ref.length ? h("section", { class: "section learn-g-labels" },
      sectionHead("Ce înseamnă etichetele din aplicație", { sub: "Verdicte, încredere, starea pieței: apasă pe un rând ca să vezi explicațiile." }),
      h("div", { class: "kb-list" }, ref.map(([title, sub, obj, renderLabel]) => item({
        title: [h("span", { class: "kb-title-main" }, title), h("span", { class: "kb-sub" }, sub)],
        body: labelList(Object.entries(obj), renderLabel),
      })))) : null)];
}

// ---- tab: Cum tranzacționezi -----------------------------------------------------------------

// The lessons of execution.json (kb.execution().lessons), in the file's order: a lesson needs an id and a title.
const lessonsOf = (exec) => asList(exec?.lessons).filter((l) => l && typeof l === "object" && typeof l.id === "string" && l.id && typeof l.title_ro === "string" && l.title_ro);

/**
 * What the Ghid tab's topic card and the deep links need from execution.json: {count: "14 lecții" | null, ids: [lesson ids]}, in the
 * file's order. Every „Lecția: …” link of the execution tips goes to one of these ids (#/invata/executie/<id>).
 */
export function executieTopic(kbExecution) {
  const lessons = lessonsOf(kbExecution);
  return { count: lessons.length ? plural(lessons.length, "lecție", "lecții") : null, ids: lessons.map((l) => l.id) };
}

// One lesson: its summary, its sections (a heading and a paragraph each) and its glossary terms as links to the glossary. The English
// terms of xStation (Buy Limit, Sell Stop…) are marked lang="en" like in the tips, in the summary, the headings, the paragraphs and the
// glossary chips alike (the link to the glossary keeps the plain term); every text is put in as text.
function lessonBody(lesson) {
  const parts = asList(lesson.sections).filter((x) => x && typeof x === "object" && typeof x.p_ro === "string" && x.p_ro);
  const terms = asList(lesson.terms).filter((t) => typeof t === "string" && t.trim());
  return [
    typeof lesson.summary_ro === "string" && lesson.summary_ro ? h("p", { class: "learn-lesson-sum" }, textNodes(lesson.summary_ro)) : null,
    parts.map((x) => h("div", { class: "kb-block" },
      typeof x.h_ro === "string" && x.h_ro ? h("h3", { class: "kb-h" }, textNodes(x.h_ro)) : null,
      h("p", null, textNodes(x.p_ro)))),
    terms.length ? h("div", { class: "learn-terms", role: "group", "aria-label": "Termeni din glosar pentru această lecție" },
      h("span", { class: "learn-terms-label", "aria-hidden": "true" }, "În glosar"),
      terms.map((t) => chip(textNodes(t), { href: hrefQ("invata", ["glosar"], { q: t }) }))) : null,
  ];
}

/** #/invata/executie[/<lesson id>]: the summary of the tab, then the lessons; a lesson id in the route opens it and scrolls to it. */
export async function panelExecutie(ctx, route) {
  const exec = await ctx.kb.execution();
  const lessons = lessonsOf(exec);
  if (!lessons.length) return loadFailed("lecțiile");
  const summary = typeof exec.summary_ro === "string" ? exec.summary_ro : "";
  const root = h("div", { class: "learn-stack" },
    summary ? card({ cls: "learn-exec-sum", tone: "accent" }, h("p", { class: "learn-exec-sum-text" }, textNodes(summary))) : null,
    sections([{
      key: "lectii", label: "Lecțiile", desc: "Apasă pe o lecție ca să o citești.", count: executieTopic(exec).count,
      items: lessons.map((l) => item({ id: l.id, title: l.title_ro, lead: icon("tool", { size: 20, cls: "learn-lesson-ic" }), body: lessonBody(l) })),
    }], { jump: false }));
  return { nodes: root, after: () => revealItem(root, route.params[1]) };
}

// ---- tab: Lumânări ---------------------------------------------------------------------------

const ANATOMY = `<svg class="learn-anatomy-svg" viewBox="0 0 320 172" role="img" aria-label="O lumânare verde și una roșie, cu maximul, minimul, deschiderea, închiderea, corpul și fitilurile marcate">
<g stroke="#5d6675" stroke-width="1" stroke-dasharray="2 3" fill="none">
<path d="M80 20h17M80 54h6M80 122h6M80 158h17M240 20h-17M240 54h-6M240 122h-6M240 158h-17"/>
<path d="M141 35h-38M179 35h38M141 88h-27M179 88h27M141 140h-38M179 140h38"/></g>
<g stroke-width="1.6" stroke-linecap="round"><path stroke="#26a69a" d="M100 18v142"/><path stroke="#ef5350" d="M220 18v142"/></g>
<rect x="86" y="54" width="28" height="68" rx="2" fill="#26a69a"/><rect x="206" y="54" width="28" height="68" rx="2" fill="#ef5350"/>
<g font-size="11" fill="#8a93a3" font-weight="600"><g text-anchor="end"><text x="76" y="24">Maxim</text><text x="76" y="58">Închidere</text><text x="76" y="126">Deschidere</text><text x="76" y="162">Minim</text></g>
<g text-anchor="start"><text x="244" y="24">Maxim</text><text x="244" y="58">Deschidere</text><text x="244" y="126">Închidere</text><text x="244" y="162">Minim</text></g></g>
<g font-size="11.5" fill="#d6dbe3" font-weight="700" text-anchor="middle"><text x="160" y="39">fitil</text><text x="160" y="92">corp</text><text x="160" y="144">fitil</text></g>
</svg>`;

const swatch = (inner) => `<svg viewBox="0 0 28 16" width="28" height="16" aria-hidden="true" focusable="false">${inner}</svg>`;

/** The key of the pattern diagrams, always shown above the grid. */
function diagramKey() {
  return h("ul", { class: "learn-key", "aria-label": "Cum citești desenele" },
    h("li", null, h("span", { html: swatch('<rect x="8" y="3" width="12" height="10" rx="1.5" fill="#5d6675"/>') }), "lumânările dinainte (trendul)"),
    h("li", null, h("span", { html: swatch('<rect x="1" y="1" width="26" height="14" rx="4" fill="#2962ff" fill-opacity=".14" stroke="#2962ff" stroke-opacity=".45"/>') }), "modelul"),
    h("li", null, h("span", { html: swatch('<path d="M2 8h24" stroke="#d6dbe3" stroke-opacity=".75" stroke-dasharray="3 2.5"/>') }), "nivelul de referință"));
}

/** "Cum citești o lumânare": open by default on wide screens, closed on phones; the choice is remembered. */
function anatomyCard() {
  let open = window.matchMedia?.("(min-width: 900px)").matches ?? true;
  try {
    const saved = localStorage.getItem("trader.learn.anatomy");
    if (saved) open = saved === "open";
  } catch { /* storage blocked */ }
  return h("details", {
    class: "card learn-anatomy disclosure", open,
    onToggle: (e) => { try { localStorage.setItem("trader.learn.anatomy", e.currentTarget.open ? "open" : "closed"); } catch { /* ignore */ } },
  },
  h("summary", { class: "card-title" }, icon("candles", { size: 18 }), "Cum citești o lumânare"),
  h("div", { class: "learn-anatomy-in" },
    h("div", { class: "learn-anatomy-fig", html: ANATOMY }),
    h("div", { class: "learn-anatomy-text" },
      h("p", null, "Fiecare lumânare arată o perioadă (pe graficul zilnic, o zi): prețul de deschidere, cel de închidere, maximul și minimul."),
      h("p", null, h("strong", { class: "up" }, "Verde"), ": prețul s-a închis mai sus decât s-a deschis. ", h("strong", { class: "down-text" }, "Roșie"),
        ": s-a închis mai jos. Corpul e distanța dintre deschidere și închidere, iar fitilurile arată cât de sus și cât de jos a ajuns prețul."),
      h("p", null, "În desenele de mai jos, lumânările gri arată ce făcea prețul înainte, banda albastră marchează modelul, iar linia punctată arată nivelul de referință (de exemplu, minimele egale sau mijlocul unui corp)."))));
}

function patternDetail(id, p) {
  const s = PATTERN_SHAPES[id];
  return h("div", { class: "pat-detail" },
    h("div", { class: "pat-detail-fig" },
      h("div", { class: "pat-big", html: renderPatternSvg(id, { width: 320, height: 200, title: `Desenul modelului ${p.name_ro}` }) }),
      h("div", { class: "cluster pat-tags" },
        dirChip(PATTERN_DIR[id] ?? 0),
        s ? chip(plural(s.pattern, "lumânare", "lumânări")) : null,
        s ? chip(CONTEXT_RO[s.context] ?? CONTEXT_RO.none, { tone: "ghost" }) : null),
      p.name_en ? h("p", { class: "pat-en" }, "În engleză: ", h("span", { lang: "en" }, p.name_en)) : null),
    h("div", { class: "kb-blocks" },
      block("Cum arată", p.look_ro, "candles"),
      block("Ce înseamnă", p.means_ro, "info"),
      block("Cum îl confirmi", p.confirm_ro, "check"),
      tip(p.tip_ro)));
}

/** Bottom sheet (modal on desktop) with one pattern; Anterior/Următorul browse the visible list. */
function openPattern(list, start, pats) {
  let i = Math.max(0, start);
  const counter = h("span", { class: "pat-count num", "aria-live": "polite" });
  const prev = h("button", { class: "btn ghost", type: "button", onClick: () => show(i - 1) }, icon("chevron-left", { size: 18 }), "Anterior");
  const next = h("button", { class: "btn ghost", type: "button", onClick: () => show(i + 1) }, "Următorul", icon("chevron-right", { size: 18 }));
  const sheet = openSheet({ title: pats[list[i]].name_ro, content: [], actions: [prev, counter, next], wide: true });
  sheet.el.classList.add("pat-sheet");
  sheet.el.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); show(i - 1); }
    if (e.key === "ArrowRight") { e.preventDefault(); show(i + 1); }
  });
  function show(k) {
    if (k < 0 || k >= list.length) return;
    i = k;
    const id = list[i];
    sheet.el.querySelector(".sheet-title").textContent = pats[id].name_ro;
    mount(sheet.body, patternDetail(id, pats[id]));
    sheet.body.scrollTop = 0;
    counter.textContent = `${i + 1} din ${list.length}`;
    const focused = document.activeElement;
    prev.disabled = i === 0;
    next.disabled = i === list.length - 1;
    // A focused button that just became disabled would drop focus to <body>, and the arrow keys with it.
    if ((focused === prev || focused === next) && focused.disabled) {
      const other = focused === prev ? next : prev;
      (other.disabled ? sheet.el : other).focus();
    }
  }
  show(i);
  return sheet;
}

/** Ids in the order the grid shows them: by group (1, 2, 3, 5 candles), then knowledge-base order. */
function inGroupOrder(list) {
  return PATTERN_GROUPS.flatMap(([n]) => list.filter((id) => (PATTERN_SHAPES[id]?.pattern ?? 1) === n));
}

function patternCard(id, p, onOpen) {
  const d = PATTERN_DIR[id] ?? 0;
  const dirText = d > 0 ? "model de cumpărare" : d < 0 ? "model de vânzare" : "model de indecizie";
  return h("button", {
    class: "pat-card", type: "button", "aria-haspopup": "dialog", "data-id": id,
    "aria-label": `${p.name_ro}, ${dirText}. Deschide explicația.`, onClick: () => onOpen(id),
  },
  h("span", { class: "pat-fig", html: renderPatternSvg(id) }),
  h("span", { class: "pat-name" }, p.name_ro),
  h("span", { class: "pat-dir" }, dirChip(d)),
  h("span", { class: "pat-look" }, p.look_ro));
}

async function panelLumanari(ctx, route) {
  const pats = await ctx.kb.patterns();
  const ids = Object.keys(pats).filter((id) => pats[id]?.name_ro);
  if (!ids.length) return loadFailed("modelele de lumânări");

  const st = { f: PATTERN_FILTERS.some((x) => x.key === route.query.f) ? route.query.f : "", q: route.query.q ?? "" };
  let current = [];
  const results = h("div", { class: "pat-results" });
  const status = h("p", { class: "sr-only", role: "status" });
  const chipsNav = filterChips(
    PATTERN_FILTERS.map((x) => ({ ...x, n: ids.filter((id) => x.dir == null || (PATTERN_DIR[id] ?? 0) === x.dir).length })),
    "Filtrează după direcție", (key) => { st.f = key; update(); });
  const keyOf = (id) => fold(`${pats[id].name_ro} ${pats[id].name_en ?? ""} ${id.replace(/_/g, " ")}`);
  const matches = (id) => {
    const want = PATTERN_FILTERS.find((x) => x.key === st.f);
    if (want?.dir != null && (PATTERN_DIR[id] ?? 0) !== want.dir) return false;
    const q = fold(st.q);
    return !q || keyOf(id).includes(q);
  };
  const search = searchBox({
    value: st.q, placeholder: "Caută un model: ciocan, doji, engulfing…", label: "Caută un model de lumânări",
    onInput: (v) => { st.q = v; update(); }, signal: ctx.signal,
  });

  function update() {
    mirror("lumanari", { f: st.f, q: st.q.trim() }, ctx.signal);
    chipsNav.set(st.f);
    current = inGroupOrder(ids.filter(matches));
    status.textContent = current.length ? plural(current.length, "model găsit", "modele găsite") : "Niciun model găsit";
    if (!current.length) {
      mount(results, h("section", { class: "card" }, empty({
        icon: "cauta", title: "Niciun model nu se potrivește",
        text: "Încearcă alt cuvânt sau alege „Toate”.",
        action: { label: "Arată toate modelele", onClick: () => { st.f = ""; st.q = ""; search.input.value = ""; update(); search.input.focus(); } },
      })));
      return;
    }
    const list = current;
    const onOpen = (id) => openPattern(list, list.indexOf(id), pats);
    mount(results, PATTERN_GROUPS.map(([n, title]) => {
      const group = list.filter((id) => (PATTERN_SHAPES[id]?.pattern ?? 1) === n);
      if (!group.length) return null;
      return h("section", { class: "section" },
        sectionHead(title, { action: h("span", { class: "learn-count" }, plural(group.length, "model", "modele")) }),
        h("div", { class: "pat-grid" }, group.map((id) => patternCard(id, pats[id], onOpen))));
    }));
  }
  update();

  return {
    nodes: [anatomyCard(), h("div", { class: "learn-tools" }, chipsNav.el, search.el), diagramKey(), status, results],
    after: () => {
      const id = route.params[1];
      if (!id || !pats[id]) return;
      const list = current.includes(id) ? current : inGroupOrder(ids);
      openPattern(list, list.indexOf(id), pats);
    },
  };
}

// ---- tab: Indicatori -------------------------------------------------------------------------

function groupByFamily(entries, familyOf) {
  const map = new Map();
  for (const e of entries) {
    const f = familyOf(e) || "other";
    if (!map.has(f)) map.set(f, []);
    map.get(f).push(e);
  }
  const order = [...FAMILY_ORDER, ...[...map.keys()].filter((k) => !FAMILY[k])];
  return order.filter((k) => map.has(k)).map((k) => ({
    key: k, label: FAMILY[k]?.label ?? "Altele", desc: FAMILY[k]?.desc ?? "", entries: map.get(k),
  }));
}

async function panelIndicatori(ctx, route) {
  const inds = await ctx.kb.indicators();
  const entries = Object.entries(inds).filter(([, x]) => x?.name_ro);
  if (!entries.length) return loadFailed("indicatorii");
  const groups = groupByFamily(entries, ([, x]) => x.family).map((g) => ({
    ...g,
    count: plural(g.entries.length, "indicator", "indicatori"),
    items: g.entries.map(([key, x]) => item({
      id: key, title: x.name_ro,
      body: [
        block("Ce este", x.what_ro, "info"),
        block("Cum îl citești", x.read_ro, "activity"),
        block("Semnale", x.signals_ro, "zap"),
        tip(x.tip_ro),
      ],
    })),
  }));
  const root = h("div", { class: "learn-stack" },
    h("p", { class: "learn-intro" }, "Indicatorii sunt calcule făcute din prețuri și din volum. Fiecare răspunde la o întrebare: încotro merge prețul, cât de repede, cât de mult se mișcă și cât de mult se tranzacționează. Apasă pe un indicator ca să vezi ce este, cum îl citești și ce semnale dă."),
    sections(groups));
  return { nodes: root, after: () => revealItem(root, route.params[1]) };
}

// ---- tab: Semnale ----------------------------------------------------------------------------

async function panelSemnale(ctx, route) {
  const [sigs, ui] = await Promise.all([ctx.kb.signals(), ctx.kb.ui()]);
  const entries = Object.entries(sigs).filter(([k, x]) => k !== "figures" && x?.explain_ro);
  if (!entries.length) return loadFailed("semnalele");
  const firstClause = (t) => String(t).split(/[:.]/)[0];
  const groups = groupByFamily(entries, ([, x]) => x.family).map((g) => ({
    ...g,
    count: plural(g.entries.length, "semnal", "semnale"),
    items: g.entries.map(([id, x]) => {
      const [title, d] = SIGNALS[id] ?? [firstClause(x.explain_ro), 0];
      return item({ id, lead: dirMark(d), title, body: h("p", { class: "kb-text" }, x.explain_ro) });
    }),
    extra: g.key === "candles"
      ? h("p", { class: "help" }, "Modelele de lumânări de cumpărare și de vânzare sunt și ele semnale (cele de indecizie, ca doji, nu). Le găsești, cu desen, la ", h("a", { href: href("invata", "lumanari") }, "Lumânări"), ".")
      : null,
  }));

  const figs = Object.entries(sigs.figures ?? {}).filter(([, x]) => x?.name_ro);
  if (figs.length) {
    const fig = {
      key: "figures", label: FAMILY.figures.label, desc: FAMILY.figures.desc, count: plural(figs.length, "figură", "figuri"),
      items: figs.map(([kind, x]) => item({
        id: kind, lead: dirMark(FIGURE_DIR[kind] ?? 0), title: x.name_ro,
        body: [
          h("p", { class: "kb-text" }, x.explain_ro),
          x.target_ro ? h("p", { class: "note kb-tip" }, h("strong", null, "Ținta: "), x.target_ro.replace(/^Ținta\s*=\s*/, "")) : null,
        ],
      })),
    };
    const at = groups.findIndex((g) => FAMILY_ORDER.indexOf(g.key) > FAMILY_ORDER.indexOf("figures"));
    groups.splice(at < 0 ? groups.length : at, 0, fig);
  }

  const labels = Object.entries(ui.labels ?? {});
  const root = h("div", { class: "learn-stack" },
    h("p", { class: "learn-intro" }, "Un semnal e un lucru precis pe care aplicația îl vede pe grafic: o medie care trece peste alta, un preț care iese peste o rezistență, o figură care se confirmă. Fiecare semnal e un motiv de cumpărare sau de vânzare."),
    labels.length ? card({ title: "Cum evaluează aplicația un semnal", sub: "Pe istoricul fiecărui instrument, aplicația numără de câte ori a funcționat semnalul și îi dă o etichetă.", icon: "target" },
      labelList(labels, (k) => chip(k, { tone: k === "credibil" ? "up" : k === "slab" ? "warn" : "ghost" }))) : null,
    sections(groups));
  return { nodes: root, after: () => revealItem(root, route.params[1]) };
}

// ---- tab: Evenimente economice ----------------------------------------------------------------

function stars(n) {
  const k = Math.max(1, Math.min(3, Number(n) || 1));
  return h("span", { class: "learn-stars", role: "img", "aria-label": `Importanță ${k} din 3`, title: IMPORTANCE[k][0] },
    [1, 2, 3].map((i) => icon(i <= k ? "star-filled" : "star", { size: 14, cls: i <= k ? "on" : "" })));
}

async function panelEvenimente(ctx, route) {
  const evs = asList(await ctx.kb.events()).filter((e) => e?.name_ro);
  if (!evs.length) return loadFailed("evenimentele economice");
  const level = (e) => Math.max(1, Math.min(3, Number(e.importance) || 1));
  const sorted = [...evs].sort((a, b) => level(b) - level(a) || byName(a.name_ro, b.name_ro));
  const groups = [3, 2, 1].map((imp) => ({ imp, list: sorted.filter((e) => level(e) === imp) })).filter((g) => g.list.length)
    .map(({ imp, list }) => ({
      key: `imp-${imp}`, label: IMPORTANCE[imp][0], desc: IMPORTANCE[imp][1], count: plural(list.length, "eveniment", "evenimente"),
      items: list.map((e) => {
        // Central-bank decisions and speeches have no forecast: their texts read "peste" as a
        // hawkish tone and "sub" as a dovish one, so the headings say so.
        const tone = /^Ton\b/.test(e.above_ro ?? "");
        return item({
          id: e.key,
          lead: stars(e.importance),
          title: e.name_ro,
          end: chip(e.currency === "ALL" ? "Global" : e.currency || "—", { tone: "ghost", title: e.currency === "ALL" ? "Contează pentru toate monedele" : `Moneda: ${e.currency}` }),
          body: [
            block("Ce este", e.what_ro, "info"),
            block("De ce contează", e.why_ro, "target"),
            h("div", { class: "learn-split" },
              block(tone ? "Dacă iese peste așteptări (ton mai dur)" : "Dacă iese peste așteptări", e.above_ro, "arrow-up"),
              block(tone ? "Dacă iese sub așteptări (ton mai blând)" : "Dacă iese sub așteptări", e.below_ro, "arrow-down")),
            tip(e.learn_ro, "De reținut"),
          ],
        });
      }),
    }));
  const root = h("div", { class: "learn-stack" },
    h("p", { class: "learn-intro" }, "Calendarul economic are anunțuri programate (inflația, dobânzile, locurile de muncă) care pot mișca brusc prețurile. Piața reacționează la surpriză: la diferența dintre cifra publicată și prognoză."),
    sections(groups));
  return { nodes: root, after: () => revealItem(root, route.params[1]) };
}

// ---- tab: Categorii de știri -------------------------------------------------------------------

function strength(n) {
  const k = Math.max(1, Math.min(3, Number(n) || 1));
  const text = k === 3 ? "impact mare" : k === 2 ? "impact mediu" : "impact mic";
  return h("span", { class: "learn-strength" },
    h("span", { class: "learn-bars", "aria-hidden": "true" }, [1, 2, 3].map((i) => h("i", { class: i <= k ? "on" : null }))),
    h("span", null, text));
}

async function panelStiri(ctx, route) {
  const cats = asList(await ctx.kb.newsCategories()).filter((c) => c?.label_ro);
  if (!cats.length) return loadFailed("categoriile de știri");
  const st = { f: NEWS_FILTERS.some((x) => x.key === route.query.f) ? route.query.f : "" };
  const results = h("div", { class: "learn-results" });
  const dirOf = (c) => Math.sign(Number(c.direction) || 0);
  const chipsNav = filterChips(
    NEWS_FILTERS.map((x) => ({ ...x, n: cats.filter((c) => x.dir == null || dirOf(c) === x.dir).length })),
    "Filtrează după efectul asupra prețului", (key) => { st.f = key; update(); });

  function update() {
    mirror("stiri", { f: st.f }, ctx.signal);
    chipsNav.set(st.f);
    const want = NEWS_FILTERS.find((x) => x.key === st.f);
    const visible = cats.filter((c) => want?.dir == null || dirOf(c) === want.dir);
    const scopes = [...Object.keys(NEWS_SCOPES), ...new Set(visible.map((c) => c.scope).filter((s) => !NEWS_SCOPES[s]))];
    const groups = scopes.map((scope) => {
      const list = visible.filter((c) => c.scope === scope)
        .sort((a, b) => (Number(b.strength) || 0) - (Number(a.strength) || 0) || byName(a.label_ro, b.label_ro));
      const [label, desc] = NEWS_SCOPES[scope] ?? ["Altele", ""];
      return {
        key: `scope-${scope}`, label, desc, count: plural(list.length, "categorie", "categorii"),
        items: list.map((c) => {
          const [text, tone, ic] = NEWS_DIR[dirOf(c)];
          return item({
            id: c.key, title: c.label_ro,
            end: [chip(text, { tone, icon: ic }), strength(c.strength)].map((el, k) => (k === 0 && el.classList.add("learn-dir"), el)),
            body: [
              block("Ce înseamnă", c.means_ro, "info"),
              block("Cum mișcă prețul", c.impact_ro, "activity"),
              tip(c.action_ro, "Ce poți face"),
            ],
          });
        }),
      };
    }).filter((g) => g.items.length);
    mount(results, sections(groups, { jump: false }));
  }
  update();

  const root = h("div", { class: "learn-stack" },
    h("p", { class: "learn-intro" }, "Aplicația citește titlurile știrilor și le încadrează într-una dintre aceste categorii. Pentru fiecare vezi ce înseamnă, cum mișcă de obicei prețul și ce poți face."),
    chipsNav.el,
    results);
  return { nodes: root, after: () => revealItem(root, route.params[1]) };
}

// ---- tab: Glosar -----------------------------------------------------------------------------

async function panelGlosar(ctx, route) {
  const terms = asList(await ctx.kb.glossary()).filter((t) => t?.term && t?.def_ro).sort((a, b) => byName(a.term, b.term));
  if (!terms.length) return loadFailed("glosarul");
  const st = { q: route.query.q ?? "" };
  const list = h("div", { class: "learn-stack gl-wrap" });
  const status = h("p", { class: "learn-count gl-count", role: "status" });
  const letterOf = (t) => stripDiacritics(t.term.trim()[0] ?? "#").toUpperCase();
  const search = searchBox({
    value: st.q, placeholder: "Caută un termen: stop-loss, ETF, levier…", label: "Caută în glosar",
    onInput: (v) => { st.q = v; update(); }, signal: ctx.signal,
  });
  const entry = (t) => h("div", { class: "gl-item" }, h("dt", null, highlight(t.term, st.q)), h("dd", null, highlight(t.def_ro, st.q)));

  function update() {
    mirror("glosar", { q: st.q.trim() }, ctx.signal);
    const q = fold(st.q);
    if (!q) {
      status.textContent = plural(terms.length, "termen", "termeni");
      const letters = [...new Set(terms.map(letterOf))];
      mount(list,
        h("nav", { class: "chips gl-letters", "aria-label": "Sari la literă" }, letters.map((l) =>
          h("button", { class: "chip", type: "button", onClick: () => document.getElementById(`gl-${l}`)?.scrollIntoView({ block: "start", behavior: smooth() }) }, l))),
        h("div", { class: "card gl-card" }, letters.map((l) =>
          h("section", { class: "gl-group", id: `gl-${l}`, "aria-label": `Litera ${l}` },
            h("h3", { class: "gl-letter", "aria-hidden": "true" }, l),
            h("dl", { class: "gl-list" }, terms.filter((t) => letterOf(t) === l).map(entry))))));
      return;
    }
    const starts = (t) => fold(t.term).startsWith(q);
    const inTerm = terms.filter((t) => fold(t.term).includes(q)).sort((a, b) => Number(starts(b)) - Number(starts(a)));
    const inDef = terms.filter((t) => !inTerm.includes(t) && fold(t.def_ro).includes(q));
    const found = [...inTerm, ...inDef];
    status.textContent = found.length ? plural(found.length, "termen găsit", "termeni găsiți") : "Niciun termen găsit";
    mount(list, found.length
      ? h("div", { class: "card gl-card" }, h("dl", { class: "gl-list gl-found" }, found.map(entry)))
      : h("section", { class: "card" }, empty({
        icon: "cauta", title: `Nu am găsit „${st.q.trim()}”`, text: "Încearcă un cuvânt mai scurt sau altă formă a lui.",
        action: { label: "Arată tot glosarul", onClick: () => { st.q = ""; search.input.value = ""; update(); search.input.focus(); } },
      })));
  }
  update();

  return h("div", { class: "learn-stack" }, h("div", { class: "learn-tools" }, search.el, status), list);
}

// ---- view ------------------------------------------------------------------------------------

const PANELS = {
  ghid: panelGhid, executie: panelExecutie, lumanari: panelLumanari, indicatori: panelIndicatori, semnale: panelSemnale,
  evenimente: panelEvenimente, stiri: panelStiri, glosar: panelGlosar,
};

/** Keep the active tab visible in the horizontally scrolling tab bar (phone). */
function centerActiveTab(bar) {
  requestAnimationFrame(() => {
    const on = bar.querySelector(".tab.on");
    if (!on || bar.scrollWidth <= bar.clientWidth) return;
    const left = on.getBoundingClientRect().left - bar.getBoundingClientRect().left + bar.scrollLeft;
    bar.scrollLeft = Math.max(0, left - (bar.clientWidth - on.offsetWidth) / 2);
  });
}

export async function render(container, route, ctx) {
  ensureStyles();
  const asked = route.params[0];
  const tab = TABS.find((t) => t.key === asked) ?? TABS[0];
  if (asked && tab.key !== asked) go(href("invata", tab.key), { replace: true, silent: true });
  ctx.setTitle(`Învață · ${tab.label}`);

  const bar = tabs(TABS.map((t) => ({ value: t.key, label: t.label, href: href("invata", t.key) })), tab.key, null, { label: "Secțiunile din Învață" });
  bar.classList.add("learn-tabs");
  const panel = h("div", { class: "learn-panel", role: "tabpanel", "aria-label": tab.label }, skeleton("list", { rows: 5 }));
  mount(container,
    pageHead("Învață", { sub: "Lecții scurte despre grafice, semnale și știri, explicate pe înțelesul tuturor." }),
    bar,
    panel);
  centerActiveTab(bar);

  const out = await PANELS[tab.key](ctx, route);
  if (ctx.signal.aborted) return;
  const isView = out && typeof out === "object" && !Array.isArray(out) && "nodes" in out;
  mount(panel, isView ? out.nodes : out);
  if (isView) out.after?.();
}

// ---- styles ----------------------------------------------------------------------------------

function ensureStyles() {
  if (document.getElementById("learn-styles")) return;
  document.head.append(h("style", { id: "learn-styles" }, LEARN_CSS));
}

const LEARN_CSS = `
.learn-tabs { margin-top: -4px; }
.learn-panel, .learn-stack, .pat-results, .learn-main { display: flex; flex-direction: column; gap: var(--section-gap); min-width: 0; }
.learn-panel mark { padding: 0 1px; border-radius: 3px; background: rgba(245, 166, 35, .3); color: var(--strong); }
.learn-intro { max-width: 75ch; color: var(--text); font-size: 15px; line-height: 1.55; }
.learn-count { flex: none; color: var(--muted); font-size: 13px; font-weight: 600; white-space: nowrap; }
.chip-n { color: var(--muted); font-variant-numeric: tabular-nums; }
.chip.on .chip-n { color: var(--accent-text); }

/* filters + search */
.learn-tools { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.learn-search { position: relative; min-width: 0; }
.learn-search .input { padding-left: 40px; }
.learn-search-ic { position: absolute; top: 50%; left: 12px; transform: translateY(-50%); color: var(--muted); pointer-events: none; }
@media (min-width: 900px) {
  .learn-tools { flex-direction: row; align-items: center; justify-content: space-between; gap: 16px; }
  .learn-tools > .learn-search { flex: 0 1 360px; }
}

/* routine, topics, pdf, label reference (tab: Cum folosești aplicația) */
.learn-ghid { display: grid; gap: var(--section-gap); min-width: 0; }
.learn-pdf-slot:empty { display: none; }
.learn-steps { display: flex; flex-direction: column; gap: 14px; margin: 0; padding: 0; list-style: none; }
.learn-step { position: relative; display: flex; align-items: flex-start; gap: 12px; }
.learn-step:not(:last-child)::before { content: ""; position: absolute; top: 30px; bottom: -12px; left: 13.5px; width: 1px; background: var(--border-strong); }
.learn-step-n {
  position: relative; display: grid; place-items: center; flex: none; width: 28px; height: 28px;
  border: 1px solid rgba(41, 98, 255, .45); border-radius: 50%; background: var(--accent-bg); color: var(--accent-text);
  font-size: 13px; font-weight: 700; font-variant-numeric: tabular-nums;
}
.learn-step > p { padding-top: 3px; color: var(--text); font-size: 14px; line-height: 1.55; }
.learn-topics { display: grid; gap: 10px; grid-template-columns: minmax(0, 1fr); }
a.card.learn-topic { display: flex; align-items: center; gap: 14px; padding: 12px 10px 12px 14px; color: var(--text); }
a.card.learn-topic:hover { text-decoration: none; }
.learn-topic-ic { display: grid; place-items: center; flex: none; width: 44px; height: 44px; border-radius: 12px; background: var(--accent-bg); color: var(--accent-text); }
.learn-topic-text { display: flex; flex: 1 1 auto; flex-direction: column; gap: 1px; min-width: 0; }
.learn-topic-title { color: var(--strong); font-size: 15px; font-weight: 650; line-height: 1.3; }
.learn-topic-count { color: var(--accent-text); font-size: 12px; font-weight: 600; }
.learn-topic-desc { color: var(--muted); font-size: 13px; line-height: 1.4; }
.learn-pdf { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 16px; }
.learn-pdf-ic { display: grid; place-items: center; flex: none; width: 52px; height: 52px; border-radius: 14px; background: rgba(41, 98, 255, .22); color: var(--accent-text); }
.learn-pdf-text { flex: 1 1 200px; min-width: 0; }
.learn-pdf-text .card-sub { margin-top: 4px; line-height: 1.5; }
.learn-labels { display: flex; flex-direction: column; gap: 14px; margin: 0; }
.learn-label { display: grid; gap: 6px; min-width: 0; }
.learn-label > dt { display: flex; align-items: center; min-height: 24px; }
.learn-label > dd { max-width: 75ch; margin: 0; color: var(--text); font-size: 14px; line-height: 1.55; }
@media (min-width: 640px) {
  .learn-label { grid-template-columns: 220px minmax(0, 1fr); gap: 16px; align-items: start; }
}
@media (min-width: 640px) and (max-width: 1099.98px) {
  .learn-topics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 639.98px) {
  .learn-pdf > .btn { flex: 1 1 100%; }
}
@media (min-width: 1100px) {
  .learn-ghid { grid-template-columns: minmax(0, 7fr) minmax(0, 5fr); grid-template-areas: "steps topics" "labels topics"; align-items: start; }
  .learn-g-steps { grid-area: steps; }
  .learn-g-topics { grid-area: topics; }
  .learn-g-labels { grid-area: labels; }
}

/* candle anatomy */
.learn-anatomy > summary { margin: -6px 0; }
.learn-anatomy-in { display: grid; gap: 16px; margin-top: 12px; }
.learn-anatomy-fig { display: flex; justify-content: center; padding: 12px 8px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg); }
.learn-anatomy-svg { display: block; width: 100%; max-width: 320px; height: auto; font-family: var(--font); }
.learn-anatomy-text { display: flex; flex-direction: column; gap: 10px; max-width: 72ch; color: var(--text); font-size: 14px; line-height: 1.55; }
.learn-anatomy-text .down-text { color: var(--down-text); }
.learn-key { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: -4px 0 0; padding: 0; color: var(--muted); font-size: 13px; list-style: none; }
.learn-key li { display: flex; align-items: center; gap: 8px; }
.learn-key li > span { display: inline-flex; flex: none; }
@media (min-width: 900px) {
  .learn-anatomy-in { grid-template-columns: 360px minmax(0, 1fr); align-items: center; gap: 28px; }
}

/* pattern grid + pattern sheet */
.pat-grid { display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.pat-card {
  display: flex; flex-direction: column; align-items: stretch; gap: 6px; min-width: 0; padding: 8px 8px 12px;
  border: 1px solid var(--border); border-radius: var(--radius); background: var(--panel); color: var(--text);
  font: inherit; text-align: left; cursor: pointer; transition: border-color .15s, background-color .15s;
}
.pat-card:hover { border-color: var(--border-strong); background: var(--hover); }
.pat-card:active { background: var(--pressed); }
.pat-fig { display: block; margin-bottom: 4px; overflow: hidden; border-radius: 8px; background: var(--bg); }
.pat-fig svg, .pat-big svg { display: block; width: 100%; height: auto; }
.pat-name { padding: 0 4px; color: var(--strong); font-size: 14px; font-weight: 650; line-height: 1.3; }
.pat-dir { display: flex; padding: 0 4px; }
.pat-look {
  display: -webkit-box; padding: 0 4px; overflow: hidden; color: var(--muted); font-size: 13px; line-height: 1.45;
  -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3;
}
.pat-detail { display: grid; gap: 16px; min-width: 0; }
.pat-big { overflow: hidden; border: 1px solid var(--border); border-radius: 10px; background: var(--bg); }
.pat-tags { margin-top: 12px; }
.pat-en { margin-top: 10px; color: var(--muted); font-size: 13px; }
.pat-en > span { color: var(--text); font-weight: 600; }
.kb-blocks { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.pat-sheet .sheet-foot { align-items: center; justify-content: space-between; }
.pat-count { flex: none; min-width: 72px; color: var(--muted); font-size: 13px; text-align: center; }
@media (min-width: 640px) {
  .pat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
}
@media (min-width: 900px) {
  .pat-detail { grid-template-columns: 300px minmax(0, 1fr); gap: 24px; align-items: start; }
}
@media (min-width: 1100px) {
  .pat-grid { grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
  .pat-look { -webkit-line-clamp: 4; line-clamp: 4; }
}

/* expandable lists (indicators, signals, events, news categories, label reference) */
.kb-list { min-width: 0; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius); background: var(--panel); }
.kb-item + .kb-item { border-top: 1px solid var(--border); }
.kb-item[open] { background: var(--panel-2); }
.kb-sum { display: flex; align-items: center; gap: 12px; min-height: 56px; padding: 10px 12px 10px 16px; list-style: none; cursor: pointer; transition: background-color .12s; }
.kb-sum::-webkit-details-marker { display: none; }
.kb-sum:hover { background: var(--hover); }
.kb-item[open] > .kb-sum:hover { background: var(--panel-3); }
.kb-sum:focus-visible { outline-offset: -2px; }
.kb-main { display: flex; flex: 1 1 auto; flex-direction: column; align-items: flex-start; gap: 6px; min-width: 0; }
.kb-title { min-width: 0; color: var(--strong); font-size: 14px; font-weight: 600; line-height: 1.35; }
.kb-title-main { display: block; }
.kb-sub { display: block; margin-top: 2px; color: var(--muted); font-size: 13px; font-weight: 400; }
.kb-end { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.kb-chev { flex: none; color: var(--muted); transition: transform .15s; }
.kb-item[open] > .kb-sum .kb-chev { transform: rotate(180deg); }
.kb-body { display: flex; flex-direction: column; gap: 14px; padding: 4px 16px 18px; }
.kb-h { display: flex; align-items: center; gap: 6px; margin: 0 0 4px; color: var(--muted); font-size: 12px; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
.kb-block > p, .kb-text { max-width: 75ch; color: var(--text); font-size: 14px; line-height: 1.55; }
.kb-tip { max-width: 75ch; font-size: 14px; }
.kb-item .note { background: var(--panel-3); }
.kb-mark { display: grid; place-items: center; flex: none; width: 28px; height: 28px; border-radius: 8px; }
.kb-mark .ic { width: 16px; height: 16px; }
.kb-mark-ic { display: grid; }
.kb-mark.up { background: var(--up-bg); color: var(--up); }
.kb-mark.down { background: var(--down-bg); color: var(--down-text); }
.kb-mark.flat { background: var(--grey-bg); color: #c5ccd7; }
.learn-stars { display: inline-flex; flex: none; gap: 1px; color: var(--muted); }
.learn-stars .ic.on { color: var(--warn); }
.learn-strength { display: inline-flex; align-items: center; gap: 6px; min-width: 96px; color: var(--muted); font-size: 12px; white-space: nowrap; }
.learn-dir { justify-content: center; min-width: 84px; }
.learn-bars { display: inline-flex; align-items: flex-end; gap: 2px; height: 12px; }
.learn-bars > i { display: block; width: 3px; border-radius: 1px; background: var(--panel-3); box-shadow: inset 0 0 0 1px var(--border-strong); }
.learn-bars > i:nth-child(1) { height: 5px; }
.learn-bars > i:nth-child(2) { height: 8px; }
.learn-bars > i:nth-child(3) { height: 12px; }
.learn-bars > i.on { background: var(--text); box-shadow: none; }
.learn-split { display: grid; gap: 14px; }
@media (min-width: 640px) {
  .kb-main { flex-direction: row; align-items: center; gap: 12px; }
  .kb-title { flex: 1 1 auto; }
  .kb-end { flex: none; flex-wrap: nowrap; }
  .learn-split { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
}

/* sections with a "Sari la" row (narrow) or a sticky index (wide) */
.learn-layout { display: grid; gap: 24px; min-width: 0; }
.learn-family { scroll-margin-top: 16px; }
.learn-aside { display: none; }
.learn-aside-title { margin: 0 0 8px 10px; color: var(--muted); font-size: 12px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; }
.learn-aside ul { display: flex; flex-direction: column; gap: 2px; margin: 0; padding: 0; list-style: none; }
.learn-aside-link {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; min-height: 36px; padding: 0 10px;
  border: 0; border-radius: 8px; background: none; color: var(--text); font-size: 14px; text-align: left;
}
.learn-aside-link:hover { background: var(--panel-2); color: var(--strong); }
.learn-aside-n { color: var(--muted); font-size: 12px; }
@media (min-width: 1100px) {
  .learn-layout.with-aside { grid-template-columns: minmax(0, 1fr) 220px; gap: 32px; align-items: start; }
  .learn-aside { display: block; position: sticky; top: 24px; }
  .learn-jump { display: none; }
}

/* Cum tranzacționezi: the summary card, the lead line of a lesson and its glossary links */
.learn-exec-sum-text { max-width: 75ch; margin: 0; color: var(--strong); font-size: 15px; font-weight: 550; line-height: 1.55; }
.learn-lesson-sum { max-width: 75ch; margin: 0; color: var(--strong); font-size: 14px; font-weight: 600; line-height: 1.55; }
.learn-lesson-ic { flex: none; color: var(--accent-text); }
.learn-terms { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.learn-terms-label { margin-right: 2px; color: var(--muted); font-size: 12px; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
.learn-terms .chip { min-height: 32px; }
@media (max-width: 899.98px) { .learn-terms .chip { min-height: 40px; } }

/* glossary */
.gl-letters .chip { justify-content: center; min-width: 44px; }
.gl-card { padding-block: 4px; }
.gl-group { padding: 14px 0; scroll-margin-top: 16px; }
.gl-group + .gl-group { border-top: 1px solid var(--border); }
.gl-letter { margin: 0 0 8px; color: var(--accent-text); font-size: 20px; font-weight: 700; line-height: 1.2; }
.gl-list { display: grid; gap: 14px 32px; grid-template-columns: minmax(0, 1fr); margin: 0; }
.gl-found { padding: 12px 0; }
.gl-item { min-width: 0; }
.gl-item > dt { color: var(--strong); font-size: 15px; font-weight: 650; line-height: 1.35; }
.gl-item > dd { max-width: 75ch; margin: 2px 0 0; color: var(--text); font-size: 14px; line-height: 1.55; }
@media (min-width: 1100px) {
  .gl-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
`;
