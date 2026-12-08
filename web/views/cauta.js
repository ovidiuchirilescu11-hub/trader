// Caută: #/cauta?q=<text>. Live, diacritics-insensitive search over every instrument
// (lib/search.js), results with the same rows as Top (max 50). The query is mirrored in
// the URL so Back from an instrument returns to the results. Recent searches (the
// instruments opened from here) live in localStorage; every access is guarded.
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import { href, hrefQ, go, current } from "../lib/router.js";
import { plural } from "../lib/format.js";
import { chip, pageHead, sectionHead, empty } from "../lib/ui.js";
import { search, normalizeQuery } from "../lib/search.js";
import {
  instrumentRows, rowOptions, loadFlagTitles, rowsList, appendRows, trackAnchor, restoreAnchor,
} from "./top.js";

const MAX = 50;
const FIRST = 12; // while typing: rows drawn before the next paint; the rest follow in chunks
const RECENT_KEY = "trader.recent";
const RECENT_MAX = 8;
const EXAMPLES = ["Nvidia", "SAP", "aur", "bitcoin", "Banca Transilvania", "DAX", "petrol"];
const PLACEHOLDER = "Caută după nume sau simbol (ex. Nvidia, SAP, aur, bitcoin)";
const PLACEHOLDER_SHORT = "Nume sau simbol, ex. aur"; // narrow phones: the long one gets cut
const NARROW = "(max-width: 599.98px)";

// ---- recent searches (symbols opened from the results) ----------------------------------

function readRecent() {
  try {
    const a = JSON.parse(globalThis.localStorage?.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(a) ? a.filter((x) => typeof x === "string" && x).slice(0, RECENT_MAX) : [];
  } catch {
    return [];
  }
}

function addRecent(symbol) {
  try {
    const list = [symbol, ...readRecent().filter((x) => x !== symbol)].slice(0, RECENT_MAX);
    globalThis.localStorage?.setItem(RECENT_KEY, JSON.stringify(list));
  } catch { /* storage blocked or full: recents are a convenience */ }
}

function clearRecent() {
  try { globalThis.localStorage?.removeItem(RECENT_KEY); } catch { /* ignore */ }
}

// ---- view ------------------------------------------------------------------------------------

export async function render(container, route, ctx) {
  const rows = instrumentRows(ctx.latest);
  const bySym = new Map(rows.map((r) => [r.s, r]));
  const rowOpts = rowOptions(ctx);
  let results = [];
  let raf = 0;
  let urlTimer = 0;
  let job = null; // result rows still being appended (typing cancels them)
  // First render (Back, deep link): every row at once, so the app can restore the scroll
  // position on a page that is already full height.
  let initial = true;
  // Touch screens: focusing the field opens the keyboard over the results, so only when typing is next.
  const touch = !!globalThis.matchMedia?.("(hover: none)").matches;
  const focusField = () => { if (!touch) input.focus({ preventScroll: true }); };
  const narrow = globalThis.matchMedia?.(NARROW);

  const input = h("input", {
    class: "input cs-input", type: "search", id: "cs-q", value: route.query.q ?? "",
    placeholder: narrow?.matches ? PLACEHOLDER_SHORT : PLACEHOLDER,
    "aria-label": "Caută instrumente", "aria-controls": "cs-out",
    autocomplete: "off", autocorrect: "off", autocapitalize: "off", spellcheck: "false",
    enterkeyhint: "search",
  });
  const clearBtn = h("button", {
    class: "btn icon ghost cs-clear", type: "button", "aria-label": "Șterge textul",
    onClick: () => { setQuery(""); input.focus(); },
  }, icon("close"));
  const out = h("div", { class: "cs-out", id: "cs-out" });
  const status = h("p", { class: "sr-only", role: "status", "aria-live": "polite" });

  // URL mirror: replace (no new history step, no re-render), debounced while typing.
  function mirrorNow() {
    clearTimeout(urlTimer);
    urlTimer = 0;
    if (ctx.signal.aborted || current().name !== "cauta") return;
    go(hrefQ("cauta", [], { q: input.value.trim() || null }), { replace: true, silent: true });
  }
  function mirrorSoon() {
    clearTimeout(urlTimer);
    urlTimer = setTimeout(mirrorNow, 350);
  }

  function open(symbol) {
    mirrorNow();
    addRecent(symbol);
    go(href("i", symbol));
  }

  function list(items) {
    const el = rowsList(items, { whyColumn: false });
    job = appendRows(el, items, rowOpts, { first: initial ? items.length : FIRST });
    return el;
  }

  function idle() {
    results = [];
    const recent = readRecent().map((s) => bySym.get(s)).filter(Boolean);
    const examples = EXAMPLES.filter((e) => search(rows, e, { limit: 1 }).length);
    status.textContent = "";
    mount(out,
      recent.length
        ? h("section", { class: "section" },
          sectionHead("Căutări recente", {
            action: h("button", {
              class: "section-link cs-forget", type: "button",
              onClick: () => { clearRecent(); idle(); focusField(); },
            }, "Șterge istoricul"),
          }),
          list(recent))
        : null,
      examples.length
        ? h("section", { class: "section cs-examples" },
          sectionHead(recent.length ? "Exemple" : "Încearcă", {
            sub: recent.length ? null : "Caută după nume, simbol sau un cuvânt românesc: aur, petrol, dolar.",
          }),
          h("div", { class: "cluster" }, examples.map((e) => chip(e, { icon: "cauta", onClick: () => { setQuery(e); focusField(); } }))))
        : null,
      h("p", { class: "help desktop-only cs-tip" },
        "Sfat: apasă ", h("kbd", { class: "kbd" }, "/"), " sau ", h("kbd", { class: "kbd" }, "Ctrl"), " ", h("kbd", { class: "kbd" }, "K"),
        " oriunde în aplicație ca să ajungi direct aici."));
  }

  function run() {
    cancelAnimationFrame(raf);
    raf = 0;
    job?.cancel();
    job = null;
    const text = input.value.trim();
    clearBtn.hidden = !input.value;
    if (!normalizeQuery(text)) return idle();
    const all = search(rows, text, { limit: Infinity });
    results = all.slice(0, MAX);
    if (!results.length) {
      status.textContent = `Niciun rezultat pentru „${text}”`;
      return mount(out, h("div", { class: "card" }, empty({
        icon: "cauta",
        title: `Niciun rezultat pentru „${text}”`,
        text: "Verifică scrierea sau caută după simbol (de exemplu AAPL). Merg și cuvinte românești: aur, argint, petrol, dolar.",
      })));
    }
    const count = all.length > MAX
      ? `Primele ${MAX} din ${plural(all.length, "rezultat", "rezultate")}`
      : plural(all.length, "rezultat", "rezultate");
    status.textContent = `${count} pentru „${text}”`;
    mount(out,
      h("div", { class: "cs-meta" },
        h("p", { class: "cs-count" }, h("strong", null, count), ` pentru „${text}”`),
        h("p", { class: "cs-hint desktop-only" }, "Enter deschide primul rezultat")),
      list(results),
      all.length > MAX ? h("p", { class: "help center" }, "Scrie mai mult ca să restrângi lista.") : null);
  }

  function setQuery(text) {
    input.value = text;
    run();
    mirrorSoon();
  }

  input.addEventListener("input", () => {
    clearBtn.hidden = !input.value;
    if (!raf) raf = requestAnimationFrame(run);
    mirrorSoon();
  });
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "Enter") {
      e.preventDefault();
      if (raf) run();
      if (results[0]) open(results[0].s);
    } else if (e.key === "ArrowDown") {
      const first = out.querySelector("a.trow");
      if (first) { e.preventDefault(); first.focus(); }
    } else if (e.key === "Escape" && input.value) {
      e.preventDefault();
      setQuery("");
    }
  });
  // Keyboard walk through the results; opening one (click/Enter) records it as recent.
  out.addEventListener("keydown", (e) => {
    const a = e.target instanceof Element ? e.target.closest("a.trow") : null;
    if (!a) return;
    const links = [...out.querySelectorAll("a.trow")];
    const i = links.indexOf(a);
    if (e.key === "ArrowDown" && links[i + 1]) { e.preventDefault(); links[i + 1].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); (links[i - 1] ?? input).focus(); }
    else if (e.key === "Escape") { e.preventDefault(); input.focus(); }
  });
  out.addEventListener("click", (e) => {
    const a = e.target instanceof Element ? e.target.closest("a.trow") : null;
    if (!a?.dataset.s) return;
    mirrorNow();
    addRecent(a.dataset.s);
  });

  mount(container,
    pageHead("Caută", { sub: `${plural(rows.length, "instrument", "instrumente")}: acțiuni, ETF-uri, crypto, mărfuri, valute și indici.` }),
    h("div", { class: "cs-field", role: "search" },
      icon("cauta", { cls: "cs-field-ic" }),
      input,
      clearBtn),
    status,
    out);
  run();
  initial = false;
  loadFlagTitles(ctx, rowOpts, out);
  trackAnchor(out);
  restoreAnchor(out, ctx.signal);
  narrow?.addEventListener("change", (e) => { input.placeholder = e.matches ? PLACEHOLDER_SHORT : PLACEHOLDER; }, { signal: ctx.signal });

  // Autofocus. On touch screens only when empty: returning to results should not pop the keyboard.
  if (!input.value || !touch) {
    input.focus({ preventScroll: true });
    const end = input.value.length;
    try { input.setSelectionRange(end, end); } catch { /* not supported on this input type */ }
  }

  // Pending frame/timer must not fire after the view is left (a late URL mirror would
  // overwrite the next page's history entry): cleared on abort and by the cleanup.
  const stop = () => {
    cancelAnimationFrame(raf);
    clearTimeout(urlTimer);
    job?.cancel();
    raf = 0;
    urlTimer = 0;
  };
  ctx.signal.addEventListener("abort", stop, { once: true });
  return stop;
}
