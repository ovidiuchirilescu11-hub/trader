// Top oportunități: #/top?c=<class>&v=<verdict>&o=<sort>.
// Filters update the list in place and are mirrored in the URL (replace, no re-render),
// so Back from an instrument returns to the same filters and row. Pages of 100 rows
// ("Arată mai multe"), appended in chunks; off-screen rows skip layout (content-visibility).
// Also exports the instrument row and list helpers used by Caută.
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import { href, hrefQ, go } from "../lib/router.js";
import { num, int, price, money, plural, className, shortDate, toMs, fold } from "../lib/format.js";
import { badge, conf, spark, chg, symIcon, chip, pageHead, seg, empty, openSheet } from "../lib/ui.js";

/** Class filters in display order (after "Toate"). */
export const CLASS_FILTERS = ["stock_us", "stock_eu", "stock_ro", "etf", "crypto", "commodity", "forex", "index"];
const CONTEXT_ONLY = new Set(["index", "commodity", "forex"]);
const BARE_RATE = new Set(["index", "forex"]); // index points and exchange rates: no currency sign
const VERDICTS = [
  { value: "B", label: "CUMPĂRĂ" }, { value: "S", label: "VINDE" },
  { value: "W", label: "AȘTEAPTĂ" }, { value: "all", label: "Toate" },
];
const SORTS = [
  { value: "rec", label: "Recomandare" }, { value: "score", label: "Scor" },
  { value: "chg", label: "Variație azi" }, { value: "rr", label: "Risc/câștig" },
];
const DEFAULTS = Object.freeze({ c: "", v: "B", o: "rec" });
const PAGE = 100;
const STALE_MS = 7 * 86_400_000; // last daily bar more than a week before the analysis
const STALE_TEXT = "Ultima zi cu prețuri e mai veche de o săptămână; datele pot fi depășite.";
const REC_TEXT = "Întâi ideile alese de analiză: semnal puternic și raport risc/câștig bun (contează până la 1:3). " +
  "Un scor mai mic poate sta mai sus dacă ținta e mai departe față de stop. Urmează celelalte instrumente, după scor.";
// Short labels for risk flags (the long explanations come from kb ui.json risk_flags).
const FLAG_LABEL = new Map([
  ["earnings", "Rezultate curând"], ["macro", "Eveniment economic"], ["volatil", "Volatil"],
  ["news", "Știri negative"], ["illiquid", "Lichiditate mică"], ["rr", "Aproape de rezistență"],
]);

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const isAnalysed = (r) => !!r.v && r.v !== "N";
const textOf = (x) => (typeof x === "string" && x ? x : null);

// ---- data -------------------------------------------------------------------------------

/** Route query -> filters {c, v, o}; unknown values fall back to the defaults. */
export function readFilters(q = {}) {
  return {
    c: CLASS_FILTERS.includes(q.c) ? q.c : DEFAULTS.c,
    v: VERDICTS.some((x) => x.value === q.v) ? q.v : DEFAULTS.v,
    o: SORTS.some((x) => x.value === q.o) ? q.o : DEFAULTS.o,
  };
}

/** Filters -> route query (defaults omitted, so the default list is plain #/top). */
export function filtersQuery(f) {
  return { c: f.c || null, v: f.v === DEFAULTS.v ? null : f.v, o: f.o === DEFAULTS.o ? null : f.o };
}

const rowsCache = new WeakMap();

/**
 * latest.instruments with the top-list fields (hl, rr, plan, flags) merged in and
 * `_rank` (1-based) on rows that are in latest.top. Cached per latest object.
 */
export function instrumentRows(latest) {
  if (!latest) return [];
  let rows = rowsCache.get(latest);
  if (rows) return rows;
  const top = Array.isArray(latest.top) ? latest.top : [];
  const rank = new Map();
  top.forEach((t, i) => { if (t?.s && !rank.has(t.s)) rank.set(t.s, i); });
  const seen = new Set();
  rows = [];
  for (const r of Array.isArray(latest.instruments) ? latest.instruments : []) {
    if (!r || typeof r.s !== "string" || !r.s || seen.has(r.s)) continue;
    seen.add(r.s);
    const i = rank.get(r.s);
    rows.push(i === undefined ? r : { ...r, ...top[i], sp: r.sp ?? top[i].sp, _rank: i + 1 });
  }
  top.forEach((t, i) => {
    if (t?.s && !seen.has(t.s)) {
      seen.add(t.s);
      rows.push({ ...t, _rank: i + 1 });
    }
  });
  rowsCache.set(latest, rows);
  return rows;
}

/**
 * "Recomandare" groups: 0 = top picks (in the analysis' order), 1 = the others, tradable
 * and liquid, 2 = context-only (not buyable directly) or illiquid.
 */
export function recGroup(r) {
  if (r._rank) return 0;
  return r.tr === false || CONTEXT_ONLY.has(r.c) || r.lq === false ? 2 : 1;
}

// Numbers first (dir 1 = descending, -1 = ascending), missing values last.
function cmpNum(x, y, dir) {
  const nx = isNum(x);
  const ny = isNum(y);
  if (nx && ny) return x === y ? 0 : (x < y ? 1 : -1) * dir;
  return nx === ny ? 0 : nx ? -1 : 1;
}
const cmpSym = (a, b) => (a.s < b.s ? -1 : a.s > b.s ? 1 : 0);
const cmpRank = (a, b) => cmpNum(a._rank, b._rank, -1);

/**
 * Rows matching filters f, sorted:
 *  rec   = by recGroup: top picks in their order, then score (VINDE: lowest score first =
 *          strongest sell) within the other two groups
 *  score = score high -> low; chg = today's change high -> low;
 *  rr    = risc/câștig, best first (1:3 before 1:2: more possible gain per unit of risk).
 * Missing values sort last.
 */
export function selectRows(rows, f) {
  const out = rows.filter((r) => (!f.c || r.c === f.c) && (f.v === "all" || r.v === f.v));
  const scoreDir = f.v === "S" ? -1 : 1;
  const cmp = {
    rec: (a, b) => recGroup(a) - recGroup(b) || cmpRank(a, b) || cmpNum(a.sc, b.sc, scoreDir) || cmpSym(a, b),
    score: (a, b) => cmpNum(a.sc, b.sc, 1) || cmpRank(a, b) || cmpSym(a, b),
    chg: (a, b) => cmpNum(a.ch, b.ch, 1) || cmpNum(a.sc, b.sc, 1) || cmpSym(a, b),
    rr: (a, b) => cmpNum(a.rr, b.rr, 1) || cmpRank(a, b) || cmpNum(a.sc, b.sc, 1) || cmpSym(a, b),
  }[f.o] ?? ((a, b) => cmpRank(a, b) || cmpSym(a, b));
  return out.sort(cmp);
}

const analysedText = (a) => (a === 1 ? "1 analizat" : `${int(a)} analizate`);

/** "132 de oportunități din 1.987 analizate" (wording follows the verdict filter). */
export function countText(n, v, analysed) {
  const of = ` din ${analysedText(analysed)}`;
  if (v === "B") return plural(n, "oportunitate", "oportunități") + of;
  if (v === "S") return plural(n, "semnal de vânzare", "semnale de vânzare") + of;
  if (v === "W") return plural(n, "instrument în așteptare", "instrumente în așteptare") + of;
  if (n === analysed) return plural(n, "instrument analizat", "instrumente analizate");
  return `${plural(n, "instrument", "instrumente")}, din care ${analysedText(analysed)}`;
}

/**
 * Last price: format.price decimals for the class, with the currency placed the way
 * format.money places it ("$138,40", "1.225,00 €", "36,50 lei", "2.650,00 GBp").
 * Index points and exchange rates are bare numbers.
 */
export function priceText(r) {
  if (!isNum(r?.l)) return "—";
  const s = price(r.l, r.c);
  if (BARE_RATE.has(r.c) || typeof r.cur !== "string" || !r.cur) return s;
  return money(1, r.cur).replace("1,00", () => s);
}

// The headline's ratio part, in either wording ("risc/câștig 1:x", older "câștig/risc 1:x").
const RR_PART = /^(risc\s*\/\s*c[aâ][sșş]tig|c[aâ][sșş]tig\s*\/\s*risc)\b/i;

/** Headline without its "risc/câștig 1:x" part (the row shows the ratio from `rr`). */
export function headlineReasons(hl) {
  return String(hl ?? "").split(/\s+·\s+/).map((p) => p.trim())
    .filter((p) => p && !RR_PART.test(p)).join(" · ");
}

// ---- row ---------------------------------------------------------------------------------

/** Shared row options for a render: {genMs, stars}; loadFlagTitles() adds flagTitles. */
export function rowOptions(ctx) {
  return { genMs: toMs(ctx.latest?.generated_at), stars: new Set(ctx.state?.stars ?? []) };
}

/** Risk-flag explanations from kb ui.json become chip tooltips (loaded without blocking). */
export function loadFlagTitles(ctx, rowOpts, root) {
  ctx.kb.ui().then((u) => {
    const risk = u?.risk_flags;
    if (ctx.signal.aborted || !risk || typeof risk !== "object") return;
    rowOpts.flagTitles = risk;
    for (const el of root.querySelectorAll("[data-flag]")) {
      const t = textOf(risk[el.dataset.flag]);
      if (t) el.title = t;
    }
  }, () => {});
}

/**
 * Instrument row (phone: card; >= 1100px: table row). Taps open #/i/<symbol>.
 * r: a row from instrumentRows(); opts: rowOptions(ctx), with flagTitles once loaded.
 */
export function instrumentRow(r, { genMs = null, stars = null, flagTitles = null } = {}) {
  const v = r.v || "N";
  const top = !!r._rank;
  const ctxOnly = r.tr === false || CONTEXT_ONLY.has(r.c);
  const lastBar = toMs(r.d);
  const stale = genMs != null && lastBar != null && genMs - lastBar > STALE_MS;
  const rr = isNum(r.rr) ? `1:${num(r.rr, 1)}` : null; // risc/câștig: risk 1 to win rr
  const reasons = !top ? "" : rr ? headlineReasons(r.hl) : String(r.hl ?? "").trim();
  const headline = top && !!(reasons || rr);
  const flags = new Set(top && Array.isArray(r.flags) ? r.flags.filter((x) => FLAG_LABEL.has(x)) : []);
  if (r.lq === false && !ctxOnly) flags.add("illiquid");
  const flagChip = (code, label, tone, ic) => h("span", {
    class: ["chip", tone], "data-flag": code, title: textOf(flagTitles?.[code]),
  }, ic ? icon(ic, { size: 12 }) : null, label);

  // has-* classes pick the size estimate used while the row is off-screen (see styles.css).
  return h("a", {
    class: ["trow", headline && "has-why", flags.size && "has-flags", (ctxOnly || stale) && "has-extra"],
    href: href("i", r.s), "data-s": r.s,
  },
    symIcon(r.s, r.c),
    h("span", { class: "trow-sym" },
      h("span", { class: "trow-sym-text" }, r.s),
      stars?.has(r.s) ? icon("star-filled", { size: 13, cls: "trow-star", label: "Urmărit" }) : null),
    h("span", { class: "trow-name" }, r.n || r.s),
    h("span", { class: "trow-spark" }, spark(r.sp, { width: 64, height: 28 })),
    h("span", { class: "trow-px num" }, priceText(r)),
    h("span", { class: "trow-chg" }, h("span", { class: "sr-only" }, "azi "), chg(r.ch)),
    h("span", { class: "trow-foot" },
      h("span", { class: "trow-v" }, badge(v)),
      h("span", { class: "trow-sc" },
        h("span", { class: "trow-sc-label" }, "Scor"),
        h("b", { class: "num" }, isNum(r.sc) ? String(Math.round(r.sc)) : "—"),
        v === "N" ? null : conf(r.cf)),
      h("span", { class: "trow-tags" },
        h("span", { class: "chip" }, className(r.c) || "—"),
        ctxOnly ? flagChip("not_tradable", "doar context", "ghost") : null,
        stale ? h("span", { class: "chip warn", title: STALE_TEXT }, `date din ${shortDate(lastBar)}`) : null),
      headline || flags.size
        ? h("span", { class: "trow-why" },
          headline
            ? h("span", { class: "trow-hl" },
              reasons,
              rr ? h("span", { class: "trow-hl-rr" }, reasons ? " · " : "",
                h("span", { class: "nowrap" }, "risc/câștig ", h("b", { class: "num" }, rr))) : null)
            : null,
          [...flags].map((x) => flagChip(x, FLAG_LABEL.get(x), "warn", "warning")))
        : null,
      h("span", { class: "trow-rr num" }, rr ? [h("span", { class: "sr-only" }, "risc/câștig "), rr] : h("span", { "aria-hidden": "true" }, "—"))),
    icon("chevron-right", { size: 16, cls: "trow-chev" }));
}

/**
 * Append instrumentRow()s for `items` to listEl: `first` rows now, the rest in chunks on the
 * next frames, so a tap or a keystroke paints quickly on a phone (sync: all now).
 * before(i) may return a node to insert before item i (a separator).
 * Returns {firstEl, flush() (finish now), cancel()}.
 */
export function appendRows(listEl, items, rowOpts, { first = 12, chunk = 24, sync = false, before } = {}) {
  let i = 0;
  let firstEl = null;
  let raf = 0;
  let timer = 0;
  const step = (n) => {
    const frag = document.createDocumentFragment();
    for (const end = Math.min(items.length, i + n); i < end; i++) {
      const extra = before?.(i);
      if (extra) frag.append(extra);
      const el = instrumentRow(items[i], rowOpts);
      firstEl ??= el;
      frag.append(el);
    }
    listEl.append(frag);
  };
  const stop = () => {
    cancelAnimationFrame(raf);
    clearTimeout(timer);
    raf = 0;
    timer = 0;
  };
  // Next chunk after the next paint (a frame callback alone runs before it) and as its own
  // task, so taps and keystrokes are handled between chunks.
  const schedule = () => {
    raf = requestAnimationFrame(() => {
      raf = 0;
      timer = setTimeout(() => {
        timer = 0;
        step(chunk);
        if (i < items.length) schedule();
      }, 0);
    });
  };
  step(sync ? items.length : first);
  if (i < items.length) schedule();
  return {
    get firstEl() { return firstEl; },
    flush() {
      stop();
      step(items.length - i);
    },
    cancel: stop,
  };
}

/**
 * Empty list container for instrumentRow()s, with the desktop column headings (hidden on
 * phone). Columns without data in `rows` are dropped: "Motiv" (needs top picks; whyColumn:
 * false puts the headline under the row instead) and "Risc/câștig".
 */
export function rowsList(rows, { whyColumn = true } = {}) {
  const why = whyColumn && rows.some((r) => r._rank);
  const rr = rows.some((r) => isNum(r.rr));
  return h("div", { class: ["list", "trows", !why && "no-why", !rr && "no-rr"] },
    h("div", { class: "trow trow-head", "aria-hidden": "true" },
      h("span", { class: "th-inst" }, "Instrument"),
      h("span", { class: "th-cls" }, "Clasă"),
      why ? h("span", { class: "th-why" }, "Motiv") : null,
      h("span", { class: "th-spark" }, "30 de zile"),
      h("span", { class: "th-px" }, "Preț"),
      h("span", { class: "th-chg" }, "Azi"),
      h("span", { class: "th-v" }, "Verdict"),
      h("span", { class: "th-sc" }, "Scor"),
      rr ? h("span", { class: "th-rr", title: "Raport risc/câștig: 1:2 înseamnă că riști 1 ca să câștigi 2" }, "Risc/câștig") : null));
}

// ---- Back lands on the opened row ----------------------------------------------------------
// Off-screen rows only have estimated heights (content-visibility), so restoring the saved
// scroll position alone can be off by a few rows. Remember which row was opened, and where it
// was on screen, then put it back there when the same history entry renders again (once).

const anchor = { key: null, s: null, top: 0 };

/** Record the row opened from `root` (call once per render, on the list's parent). */
export function trackAnchor(root) {
  root.addEventListener("click", (e) => {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return; // new tab/window
    const a = e.target instanceof Element ? e.target.closest("a.trow") : null;
    if (!a?.dataset.s) return;
    Object.assign(anchor, { key: history.state?.trKey ?? null, s: a.dataset.s, top: a.getBoundingClientRect().top });
  });
}

/** The symbol opened from this history entry when we are coming back to it, else null. */
export function returningTo() {
  return anchor.s && anchor.key === (history.state?.trKey ?? null) ? anchor.s : null;
}

/** After the app restored the scroll position, line the opened row up exactly (one shot). */
export function restoreAnchor(root, signal) {
  const s = returningTo();
  if (!s) return;
  const { top } = anchor;
  anchor.s = null;
  requestAnimationFrame(() => {
    if (signal?.aborted) return;
    const el = [...root.querySelectorAll("a.trow")].find((a) => a.dataset.s === s);
    if (el) window.scrollBy(0, el.getBoundingClientRect().top - top);
  });
}

// ---- help sheet ---------------------------------------------------------------------------

// Glossary entry for the ratio, under its current or its former name.
const RR_TERM = /^raport (risc\/castig|castig\/risc)$/;

/** "Cum citești lista": verdicts, score, confidence and chips, from the knowledge base. Resolves with the sheet. */
async function openHelp(kb, signal) {
  const [ui, glossary] = await Promise.all([kb.ui().catch(() => null), kb.glossary().catch(() => null)]);
  if (signal?.aborted) return null; // left the page while the texts were loading
  const u = ui ?? {};
  const v = u.verdicts ?? {};
  const c = u.confidence ?? {};
  const risk = u.risk_flags ?? {};
  const rrDef = (Array.isArray(glossary) ? glossary : []).find((e) => RR_TERM.test(fold(e?.term)))?.def_ro;
  const term = (label, text) => (textOf(text) ? [h("dt", null, label), h("dd", null, text)] : null);
  const strong = (t) => h("span", { class: "strong" }, t);
  const confTerm = (code, name) => h("span", { class: "conf-wrap" }, conf(code), strong(`Încredere ${name}`));
  const warnChip = (...kids) => h("span", { class: "chip warn" }, kids);
  return openSheet({
    title: "Cum citești lista",
    content: h("dl", { class: "tr-help" },
      term(strong("Recomandare"), REC_TEXT),
      term(badge("B"), v["CUMPĂRĂ"]),
      term(badge("W"), v["AȘTEAPTĂ"]),
      term(badge("S"), v["VINDE"]),
      term(badge("N"), v["FĂRĂ ANALIZĂ"]),
      term(strong("Scor"),
        "De la 0 la 100. Cu cât e mai mare, cu atât semnalele care au funcționat în trecut pe instrument sunt mai pozitive."),
      term(confTerm("R", "ridicată"), c["ridicată"]),
      term(confTerm("M", "medie"), c["medie"]),
      term(confTerm("S", "scăzută"), c["scăzută"]),
      term(strong("Risc/câștig"), textOf(rrDef) ??
        "Raportul dintre cât pierzi dacă se atinge stop-ul și cât poți câștiga până la prima țintă. 1:2 înseamnă că riști 1 ca să câștigi 2."),
      term(h("span", { class: "chip ghost" }, "doar context"), risk.not_tradable),
      [...FLAG_LABEL].map(([code, label]) => term(warnChip(icon("warning", { size: 12 }), label), risk[code])),
      term(warnChip("date din …"), STALE_TEXT)),
  });
}

// ---- view -----------------------------------------------------------------------------------

// "Arată mai multe" survives Back: remembered per history entry and filter set.
const memo = { key: "", shown: PAGE };
const entryKey = (f) => `${history.state?.trKey ?? ""}|${f.c}|${f.v}|${f.o}`;

export async function render(container, route, ctx) {
  const latest = ctx.latest;
  const rows = instrumentRows(latest);
  const rowOpts = rowOptions(ctx);
  const analysedAll = isNum(latest.counts?.analysed) ? latest.counts.analysed : rows.filter(isAnalysed).length;
  let f = readFilters(route.query);
  let job = null; // rows of the current page still being appended
  let helpBusy = false; // a double tap must not open two sheets
  ctx.signal.addEventListener("abort", () => job?.cancel(), { once: true });

  // ---- controls
  const chipEls = new Map();
  const chips = h("div", { class: "chips tr-classes", role: "group", "aria-label": "Clasa de active" },
    [["", "Toate"], ...CLASS_FILTERS.map((c) => [c, className(c)])].map(([c, label]) => {
      const el = chip(label, { on: f.c === c, onClick: () => apply({ c }) });
      chipEls.set(c, el);
      return el;
    }));
  const makeSeg = () => seg(VERDICTS, f.v, (v) => apply({ v }), { label: "Verdict", block: true });
  let segEl = makeSeg();
  // Native select (keeps 16px text: no iOS zoom) laid invisibly over a compact button.
  const sortLabel = (o) => SORTS.find((x) => x.value === o)?.label ?? "";
  const sortValue = h("span", { class: "tr-sort-value" }, sortLabel(f.o));
  const sortSel = h("select", {
    class: "tr-sort-select", id: "tr-sort", value: f.o,
    onChange: (e) => apply({ o: e.target.value }),
  }, SORTS.map((o) => h("option", { value: o.value }, o.label)));
  const rrOption = sortSel.querySelector('option[value="rr"]');
  const countEl = h("p", { class: "tr-count", "aria-live": "polite" });
  const results = h("div", { class: "tr-results" });

  function syncChips() {
    for (const [c, el] of chipEls) {
      el.classList.toggle("on", c === f.c);
      el.setAttribute("aria-pressed", c === f.c ? "true" : "false");
    }
  }

  function syncSort() {
    sortSel.value = f.o;
    sortValue.textContent = sortLabel(f.o);
  }

  // After a programmatic change (reset): rebuild the seg (it keeps its own state) and the select.
  function syncControls() {
    syncChips();
    const next = makeSeg();
    segEl.replaceWith(next);
    segEl = next;
    syncSort();
  }

  function revealChip() {
    const el = chipEls.get(f.c);
    if (!el || chips.scrollWidth <= chips.clientWidth) return;
    const left = el.offsetLeft - chips.offsetLeft;
    if (left < chips.scrollLeft || left + el.offsetWidth > chips.scrollLeft + chips.clientWidth) {
      chips.scrollLeft = Math.max(0, left - 16);
    }
  }

  const mirror = () => go(hrefQ("top", [], filtersQuery(f)), { replace: true, silent: true });

  // ---- list
  function emptyState() {
    if (!rows.length) {
      return empty({ icon: "clock", title: "Încă nu există instrumente analizate", text: "Lista apare după prima analiză zilnică." });
    }
    if (!f.c && f.v === "B") {
      return empty({
        icon: "top", title: "Azi nu există oportunități de cumpărare",
        text: "Niciun instrument nu are acum semnale destul de puternice. Uită-te la cele în așteptare sau revino după următoarea analiză.",
        action: { label: "Vezi instrumentele în așteptare", onClick: () => apply({ v: "W" }, { sync: true }) },
      });
    }
    return empty({
      icon: "filter", title: "Nicio oportunitate pentru filtrele alese",
      text: "Încearcă altă clasă de active sau alege „Toate”.",
      action: { label: "Resetează filtrele", onClick: () => apply({ ...DEFAULTS }, { sync: true }) },
    });
  }

  // Separator where a "Recomandare" group starts (not above the first row).
  function separator(list, i) {
    if (f.o !== "rec" || i === 0) return null;
    const g = recGroup(list[i]);
    if (g === recGroup(list[i - 1])) return null;
    const text = g === 2 ? "Doar pentru context sau cu lichiditate mică, după scor"
      : f.v === "B" ? "Alte semnale de cumpărare, după scor" : "Celelalte instrumente, după scor";
    return h("div", { class: "trow-sep" }, text);
  }

  // restore: returning to this history entry (Back) -> same number of rows, all at once,
  // so the app's scroll restoration finds them.
  function renderList(restore) {
    job?.cancel();
    job = null;
    let list = selectRows(rows, f);
    // The ratio exists only for top picks: no sorting by it when none is listed.
    const hasRR = list.some((r) => isNum(r.rr));
    rrOption.disabled = !hasRR;
    if (!hasRR && f.o === "rr") {
      f = { ...f, o: DEFAULTS.o };
      syncSort();
      list = selectRows(rows, f);
      mirror();
    }
    const scope = f.c ? rows.filter((r) => r.c === f.c && isAnalysed(r)).length : analysedAll;
    const text = countText(list.length, f.v, scope);
    const cut = text.indexOf(" ");
    mount(countEl, h("strong", null, text.slice(0, cut)), text.slice(cut));
    if (!list.length) {
      mount(results, h("div", { class: "card tr-empty" }, emptyState()));
      return;
    }

    const listEl = rowsList(list);
    const moreText = h("p", { class: "tr-more-text" });
    const moreBtn = h("button", { class: "btn", type: "button", onClick: () => addRows(PAGE, { focusNew: true }) }, "Arată mai multe");
    const more = h("div", { class: "tr-more" }, moreText, moreBtn);
    let shown = 0;

    function addRows(n, { focusNew = false, sync = false } = {}) {
      job?.flush(); // the previous page finishes first, so rows stay in order
      const start = shown;
      shown = Math.min(list.length, shown + n);
      job = appendRows(listEl, list.slice(start, shown), rowOpts, { sync, before: (k) => separator(list, start + k) });
      memo.key = entryKey(f);
      memo.shown = shown;
      more.hidden = shown >= list.length;
      mount(moreText, `Afișate ${int(shown)} din ${int(list.length)}`);
      if (focusNew) job.firstEl?.focus({ preventScroll: true });
    }

    mount(results, listEl, more);
    addRows(restore && memo.key === entryKey(f) ? Math.max(PAGE, memo.shown) : PAGE, { sync: restore });
  }

  function apply(change, { sync = false } = {}) {
    const next = readFilters({ ...f, ...change });
    if (next.c === f.c && next.v === f.v && next.o === f.o) return;
    f = next;
    if (sync) syncControls();
    else {
      syncChips();
      syncSort();
    }
    renderList(false);
    mirror();
  }

  async function showHelp() {
    if (helpBusy) return;
    helpBusy = true;
    try {
      const sheet = await openHelp(ctx.kb, ctx.signal);
      if (sheet) await sheet.closed;
    } finally {
      helpBusy = false;
    }
  }

  mount(container,
    pageHead("Top oportunități", {
      sub: "Ideile din analiza zilnică. Atinge un rând pentru grafic și plan.",
      actions: h("button", {
        class: "btn icon ghost", type: "button", "aria-label": "Cum citești lista", title: "Cum citești lista",
        onClick: showHelp,
      }, icon("help")),
    }),
    h("div", { class: "tr-filters" },
      chips,
      h("div", { class: "tr-bar" },
        segEl,
        countEl,
        h("div", { class: "tr-sort" },
          h("label", { class: "tr-sort-label", for: "tr-sort" }, "Ordonează după"),
          h("span", { class: "tr-sort-btn" },
            icon("sliders", { size: 16 }), sortValue, icon("chevron-down", { size: 16, cls: "tr-sort-chev" }), sortSel)))),
    results);

  renderList(memo.key === entryKey(f) || !!returningTo());
  revealChip();
  loadFlagTitles(ctx, rowOpts, container);
  trackAnchor(results);
  restoreAnchor(results, ctx.signal);
}
