// Pozițiile mele (#/pozitii): totals, one card per position with the advice, and the add/edit
// sheet. Also exports what Azi and Setări share: instrument loading, position figures, the
// action badge, the sheet, focus helpers and this task's styles (see ensureStyles).
//
// selfManaged: the app never re-renders this view for store changes. The view follows the
// store itself (store.onChange with ctx.signal) and redraws in place, keeping scroll and focus.
import { h, mount } from "../lib/dom.js";
import * as api from "../lib/api.js";
import * as store from "../lib/store.js";
import { href, go } from "../lib/router.js";
import { icon } from "../lib/icons.js";
import { num, price, pct, money, signedMoney, shortDate, className, plural, toMs, tone as toneOf } from "../lib/format.js";
import { badge, chg, symIcon, pageHead, sectionHead, card, stat, empty, openSheet, confirm, toast } from "../lib/ui.js";
import {
  advisePosition, ACTIONS, convert, floor2, roundPrice, parseNum, isoDateRo, searchInstruments, inputNum, qtyText,
  positionT1, defaultStop, adviceExplain, positionsStatus,
} from "../lib/positions.js";
import { liveSlot, refreshLive, quoteOf, watchQuotes, fillLiveStatus } from "../lib/live.js";
import { planStatus, statusOpts } from "../lib/planstatus.js";
import * as tips from "../lib/tips.js";
import { tipRow } from "../lib/tiprow.js";

export const selfManaged = true;

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
/** The classes whose positions can be saved as a CFD (the sheets of Pozițiile mele and of the instrument page offer the box for these). */
export const CFD_CLASSES = new Set(["stock_us", "stock_eu", "etf"]);
const ADVICE_HOWTO = new Set(["poz_iesi", "poz_partial", "poz_muta_stop"]); // the rows that carry out the advised action
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pctText = (x) => `${num(x, 2).replace(/,?0+$/, "")}%`;

// ---- shared with Azi / Setări ---------------------------------------------------------------

export const ACTION_TONE = { "IEȘI": "down", "IA PROFIT PARȚIAL": "up", "MUTĂ STOP-UL": "accent", "PĂSTREAZĂ": "grey" };

/** Action badge: IEȘI red, IA PROFIT PARȚIAL green, MUTĂ STOP-UL blue, PĂSTREAZĂ grey. */
export function actionBadge(action) {
  return h("span", { class: ["badge", ACTION_TONE[action] ?? "grey"] }, action ?? "FĂRĂ DATE");
}

/**
 * kb ui.json without letting a slow network block the page: waits up to `wait` ms, then
 * resolves with {} and calls onLate(ui) once the file arrives (the view redraws itself).
 */
export async function kbUi(ctx, onLate, wait = 1500) {
  const p = ctx.kb.ui();
  const u = await Promise.race([p, new Promise((r) => setTimeout(() => r(null), wait))]);
  if (u) return u;
  p.then((v) => {
    if (v && Object.keys(v).length && !ctx.signal.aborted) onLate?.(v);
  });
  return {};
}

/**
 * execution.json (tips.kbOf) without letting a slow network block the page: waits up to `wait` ms, then gives the defaults (the numbers
 * only, no texts) and calls onLate(kbx) once the file arrives (the view redraws itself). The execution tips show nothing until then.
 */
export async function kbExec(ctx, onLate, wait = 1500) {
  const p = Promise.resolve(ctx.kb.execution?.()).catch(() => null);
  const x = await Promise.race([p, new Promise((r) => setTimeout(() => r(null), wait))]);
  if (x) return tips.kbOf(x);
  p.then((v) => {
    if (v && Object.keys(v).length && !ctx.signal.aborted) onLate?.(tips.kbOf(v));
  });
  return tips.kbOf({});
}

/** Run fn(reason) on every store change until the view is left (a save error changes nothing). */
export function onStore(ctx, fn) {
  const off = store.onChange((_state, info) => {
    if (!ctx.signal.aborted && info?.reason !== "save-error") fn(info?.reason);
  }, { signal: ctx.signal });
  ctx.signal.addEventListener("abort", () => off?.(), { once: true });
}

/**
 * store.update() that reports a refused change right away: rejects with the store's error
 * (Error("poziție invalidă")), else resolves once the change is applied on this device. The
 * save to the server goes on in the background (the app shows a banner if it fails).
 */
export async function commit(mutator) {
  let failed = null;
  Promise.resolve(store.update(mutator)).catch((e) => { failed = e ?? new Error("salvare eșuată"); });
  await sleep(0);
  if (failed) throw failed;
}

/** Keyboard focus before a redraw: data-key / id of the focused element and its position card. */
export function captureFocus(container) {
  const a = document.activeElement;
  if (!a || a === document.body || !container.contains(a)) return null;
  return { key: a.dataset?.key ?? null, id: a.id || null, card: a.closest?.("[data-pz]")?.dataset.pz ?? null };
}

/** Put focus back on the same element after a redraw (else on its card), never on <body>. */
export function restoreFocus(container, ref) {
  if (!ref || container.contains(document.activeElement)) return;
  let el = (ref.key && container.querySelector(`[data-key="${CSS.escape(ref.key)}"]`))
    || (ref.id && container.querySelector(`#${CSS.escape(ref.id)}`)) || null;
  if (!el && ref.card) {
    el = container.querySelector(`[data-pz="${CSS.escape(ref.card)}"]`);
    el?.setAttribute("tabindex", "-1");
  }
  el?.focus({ preventScroll: true });
}

/** Focus an element after a sheet or dialog closed, scrolling it into view if needed. */
export function focusEl(el) {
  if (!el) return;
  if (!el.matches("a[href], button, input, [tabindex]")) el.setAttribute("tabindex", "-1");
  el.focus({ preventScroll: true });
  el.scrollIntoView?.({ block: "nearest" });
}

/**
 * card() titles are h3. A card that is a top-level block of its page (right under the h1)
 * gets an h2 instead, so the heading order stays valid; .card-title keeps the same look.
 */
export function h2Title(cardEl) {
  const t = cardEl?.querySelector(":scope > .card-head .card-title");
  if (t && t.tagName === "H3") t.replaceWith(h("h2", { class: t.className }, ...t.childNodes));
  return cardEl;
}

// Instrument files, memoized per analysis (generated_at) so redraws are synchronous.
const memo = { gen: undefined, map: new Map() };
const RETRY_MS = 60_000;
// An instrument file this much older than latest.json comes from an earlier analysis.
const OLDER_MS = 6 * 3_600_000;
const olderThan = (a, b) => toMs(a) != null && toMs(b) != null && toMs(a) < toMs(b) - OLDER_MS;

function memoFor(gen) {
  if (memo.gen !== gen) {
    memo.gen = gen;
    memo.map = new Map();
  }
  return memo.map;
}

async function fetchInst(symbol, gen) {
  let d = await Promise.resolve(api.getInst(symbol)).catch(() => null);
  // a file kept from before the latest analysis: read it once more from the server
  if (d && gen && olderThan(d.generated_at, gen)) {
    const fresh = await api.request(`/data/inst/${encodeURIComponent(api.slug(symbol))}.json`, { timeout: 25000 }).catch(() => null);
    if (fresh && typeof fresh === "object") d = fresh;
  }
  return d && typeof d === "object" ? d : null;
}

const usable = (e) => e && (e.inst || Date.now() - e.at < RETRY_MS);

/** Map symbol -> inst | null (unavailable) | undefined (not loaded yet). */
export function instsNow(symbols, gen) {
  const m = memoFor(gen);
  return new Map(symbols.map((s) => [s, usable(m.get(s)) ? m.get(s).inst : undefined]));
}

/** Symbols still loading in a map from instsNow(). */
export const pending = (insts) => [...insts].filter(([, v]) => v === undefined).map(([s]) => s);

/** Load instrument files in parallel (memoized; failures retried after a minute). */
export async function loadInsts(symbols, gen) {
  const m = memoFor(gen);
  await Promise.all(symbols.filter((s) => !usable(m.get(s))).map(async (s) => {
    const inst = await fetchInst(s, gen);
    memoFor(gen).set(s, { inst, at: Date.now() });
  }));
}

const CUR_PREFIX = { USD: "$", GBP: "£" };
const CUR_SUFFIX = { EUR: "€", RON: "lei" };

/** Currency label of a price field: "$", "£", "€", "lei", or the code ("GBp" = pence, "CHF"). */
export const curSign = (c) => CUR_PREFIX[c] ?? CUR_SUFFIX[c] ?? c ?? "";

/** An instrument price with its currency, decimals as price(x, cls): "$138,40", "1,3300 lei", "2.512,00 GBp". */
export function px(x, cur, cls) {
  const s = price(x, cls);
  if (s === "—" || !cur) return s;
  if (CUR_PREFIX[cur]) return s.startsWith("−") ? `−${CUR_PREFIX[cur]}${s.slice(1)}` : `${CUR_PREFIX[cur]}${s}`;
  return `${s} ${CUR_SUFFIX[cur] ?? cur}`;
}

const DAY_MS = 86_400_000;

// "YYYY-MM-DD" of the last daily bar. +12 h maps a bar stamped at any exchange-local midnight
// (UTC−11 … UTC+12) to its own day.
function lastBarDay(inst) {
  const t = Array.isArray(inst?.bars?.t) ? inst.bars.t : [];
  const s = t[t.length - 1];
  return isNum(s) ? new Date(s * 1000 + DAY_MS / 2).toISOString().slice(0, 10) : null;
}

/**
 * What the views show for one position: names, last price, advice, P/L and values in the
 * instrument currency and in the account currency (null when an exchange rate is missing).
 * inst: instrument JSON, null (unavailable) or undefined (still loading).
 * stale: the instrument file is older than the daily analysis (or its last bar older than the
 * daily list's), so the advice may be out of date.
 */
export function posInfo(p, latest, inst, settings) {
  const row = api.findInstrument(latest, p.symbol);
  const fx = latest?.fx ?? { EUR: 1 };
  const acc = settings.currency;
  const adv = inst ? advisePosition(p, inst) : null;
  const cur = inst?.currency ?? row?.cur ?? null;
  const last = isNum(inst?.last) ? inst.last : isNum(row?.l) ? row.l : null;
  const ok = isNum(p.entry) && p.entry > 0 && isNum(p.qty);
  const plAbs = adv?.plAbs ?? (ok && last != null ? (last - p.entry) * p.qty : null);
  const plPct = adv?.plPct ?? (ok && last != null ? (last / p.entry - 1) * 100 : null);
  const valueInst = ok && last != null ? last * p.qty : null;
  const costInst = ok ? p.entry * p.qty : null;
  const toAcc = (x) => (x == null || !cur ? null : convert(x, cur, acc, fx));
  const day = inst ? lastBarDay(inst) : null;
  const stale = !!adv && (olderThan(inst.generated_at, latest?.generated_at) || (day != null && typeof row?.d === "string" && day < row.d));
  return {
    p, row, inst, adv, cur, last, acc, day, stale,
    loading: inst === undefined,
    noData: inst !== undefined && !adv,
    name: inst?.name ?? row?.n ?? p.symbol,
    cls: inst?.class ?? row?.c ?? null,
    chg: isNum(inst?.chg_pct) ? inst.chg_pct : row?.ch ?? null,
    verdict: inst?.advice?.verdict ?? row?.v ?? null,
    plAbs, plPct, valueInst, costInst,
    plAcc: toAcc(plAbs), valueAcc: toAcc(valueInst), costAcc: toAcc(costInst),
  };
}

/** The warning for a position whose data is older than the daily analysis. */
export function staleText(info) {
  const when = info.day ? ` (ultimul preț din ${shortDate(info.day)})` : "";
  return `Date vechi pentru ${info.p.symbol}${when}: sfatul poate fi depășit. Verifică în XTB.`;
}

/**
 * What to do at XTB for the advice of a position (spec §5.3), as row models {id, severity, title_ro, text_ro, lesson}: at most 2 (the
 * advised action's own how-to first, under IEȘI only that one), from tips.positionTips. Pure: no DOM. `info` is posInfo(), `ctx` the
 * tips ctx (tips.viewCtx) and `kbx` tips.kbOf(execution.json).
 */
export function positionExecTips(info, ctx, kbx) {
  // advice that may be out of date has no one-tap action (quickAction), and no how-to to carry it out either
  const rows = tips.positionTips(info, ctx, kbx).filter((t) => !(info?.stale && ADVICE_HOWTO.has(t.id)));
  return rows.map(({ id, severity, title_ro, text_ro, lesson }) => ({ id, severity, title_ro, text_ro, lesson }));
}

/** Most urgent first: IEȘI … PĂSTREAZĂ, then old data, then no data (or still loading). */
export function byUrgency(a, b) {
  const r = (x) => (!x.adv ? ACTIONS.length + 1 : x.stale ? ACTIONS.length : ACTIONS.indexOf(x.adv.action));
  return r(a) - r(b);
}

/** P/L in the account currency when convertible, else in the instrument currency. */
export function plMoney(info) {
  if (info.plAcc != null) return signedMoney(info.plAcc, info.acc);
  return info.plAbs != null ? signedMoney(info.plAbs, info.cur) : "—";
}

/**
 * The live line of a position (M3 T10a): its live price and what that means by the advice rules (planStatus), on
 * the cards here and, compact, on Azi's position rows. Filled again whenever new quotes arrive; shown only, nothing
 * is stored (the daily advice and its one-tap actions stay as they are).
 */
export function positionLive(info, { compact = false } = {}) {
  const { p, inst, cls, cur } = info;
  return liveSlot(p.symbol, (el) => {
    const quote = quoteOf(p.symbol);
    const status = quote ? planStatus(inst?.advice?.plan ?? null, p, quote.last, cls, statusOpts(inst)) : null;
    fillLiveStatus(el, { quote, status, cls, fmt: (x) => px(x, cur, cls), compact });
  }, { tag: compact ? "span" : "p" });
}

/**
 * Poll /api/quotes for `symbols` while the view is open (watchQuotes), and fill the live lines inside `root` with
 * each answer. Call it again whenever the list may have changed: it restarts only when it did. -> {update(symbols)}
 */
export function liveQuotes(ctx, root) {
  let key = null;
  let watcher = null;
  return {
    update(symbols) {
      const list = [...new Set(symbols)];
      const next = list.join(",");
      if (next === key) return;
      key = next;
      watcher?.stop();
      watcher = watchQuotes(list, { signal: ctx.signal, onUpdate: () => refreshLive(root()) });
    },
  };
}

// ---- add / edit sheet ----------------------------------------------------------------------

let fieldSeq = 0;

function field(label, input, { help, suffix, id } = {}) {
  const err = h("p", { class: "pz-err", id: `${id}-err`, hidden: true });
  const warn = h("p", { class: "pz-warn", id: `${id}-warn`, hidden: true });
  const helpEl = help ? h("p", { class: "help", id: `${id}-help` }, help) : null;
  input.setAttribute("aria-describedby", [helpEl && `${id}-help`, `${id}-warn`, `${id}-err`].filter(Boolean).join(" "));
  // suffix: currency label, updated when an instrument is picked (hidden while empty)
  const suf = suffix != null ? h("span", { class: "input-suffix", "aria-hidden": "true" }, suffix) : null;
  const el = h("div", { class: "field" },
    h("label", { for: id }, label),
    suf ? h("div", { class: "input-group" }, input, suf) : input,
    helpEl, warn, err);
  return {
    el, input, helpEl, suf,
    error(msg) {
      err.hidden = !msg;
      err.textContent = msg || "";
      input.setAttribute("aria-invalid", msg ? "true" : "false");
    },
    warn(msg) {
      warn.hidden = !msg;
      warn.textContent = msg || "";
    },
  };
}

const rowFor = (latest, s) => api.findInstrument(latest, s) ?? { s, n: s };

/**
 * Add a position (pos = null) or edit one.
 *   preset: fields to pre-fill. Editing: {qty, stop, t1} (after a partial sale: t1 = null).
 *           Adding: {symbol, entry, qty, stop, t1} (from an instrument page: t1 = the plan's t1).
 *   intro:  a short note shown at the top.
 *   onSaved(id, {added}): called once the sheet has closed after a successful save (the view
 *           moves focus to the position there; the element that opened the sheet may be gone).
 * Saved positions always carry a stop (an empty field saves 2 × ATR under the entry, when the
 * instrument has an ATR) and their first target t1 (positions.js rules v3).
 */
export function openPositionSheet(ctx, { pos = null, preset = null, intro = null, onSaved = null } = {}) {
  ensureStyles();
  const latest = ctx.latest;
  const settings = store.get().settings;
  const rows = latest?.instruments ?? [];
  const editing = !!pos;
  const has = (k) => preset != null && Object.hasOwn(preset, k);
  const id = `pz${++fieldSeq}`;
  const today = isoDateRo();
  const presetSym = !editing && typeof preset?.symbol === "string" && preset.symbol ? preset.symbol : null;
  let pick = editing ? rowFor(latest, pos.symbol) : presetSym ? rowFor(latest, presetSym) : null;
  let inst = null;
  let instP = null; // getInst() of the current pick
  let entryAuto = null; // the last price we filled in, replaced when another instrument is picked
  let busy = false;

  const lastPrice = () => (isNum(inst?.last) ? inst.last : isNum(pick?.l) ? pick.l : null);
  const cls = () => inst?.class ?? pick?.c;
  const atr = () => (isNum(inst?.atr) && inst.atr > 0 ? inst.atr : null);
  // What an empty stop field saves: 2 × ATR under the entry, rounded down to the price precision.
  const autoStop = (entry) => {
    const s = defaultStop(entry, atr());
    return s > 0 ? roundPrice(s, cls(), "down") : null;
  };
  // The first target saved with the position (rules v3). An edit keeps the stored one while it
  // is still above the entry, and keeps null once the partial profit was taken.
  const targetFor = (entry, stop) => {
    const zones = inst?.levels?.zones;
    if (!editing) return positionT1({ entry, stop, zones, planT1: preset?.t1 });
    if (has("t1")) return isNum(preset.t1) ? preset.t1 : null;
    if (pos.t1 === null) return null;
    if (isNum(pos.t1) && pos.t1 > entry) return pos.t1;
    return positionT1({ entry, stop, zones });
  };

  const entryF = field("Preț de intrare", h("input", {
    class: "input num", id: `${id}-entry`, inputmode: "decimal", autocomplete: "off", placeholder: "ex. 138,40",
    value: inputNum(has("entry") ? preset.entry : pos?.entry),
  }), { id: `${id}-entry`, suffix: curSign(pick?.cur), help: "Prețul plătit pe o unitate, ca în XTB." });
  const qtyF = field("Cantitate", h("input", {
    class: "input num", id: `${id}-qty`, inputmode: "decimal", autocomplete: "off", placeholder: "ex. 1,5",
    value: inputNum(has("qty") ? preset.qty : pos?.qty),
  }), { id: `${id}-qty`, help: "Câte acțiuni sau unități ai (se pot și fracțiuni)." });
  const dateF = field("Data cumpărării", h("input", {
    class: "input", id: `${id}-date`, type: "date", max: today, value: pos?.date ?? today,
  }), { id: `${id}-date` });
  const stopF = field("Stop-loss (opțional)", h("input", {
    class: "input num", id: `${id}-stop`, inputmode: "decimal", autocomplete: "off", placeholder: "opțional",
    value: inputNum(has("stop") ? preset.stop : pos?.stop),
  }), { id: `${id}-stop`, suffix: curSign(pick?.cur), help: "Stop-ul pus la XTB." });
  const preview = h("p", { class: "pz-preview", "aria-live": "polite", hidden: true });
  const formErr = h("div", { class: "banner err", role: "alert", hidden: true });
  // With CFDs on in Setări, a share or ETF can have been bought as a CFD: the position then keeps vehicle "cfd" (spec §5.3). The box
  // shows for these classes only, so it follows the picked instrument.
  const cfdOn = tips.execSettings(settings).cfd_ok;
  const cfdBox = cfdOn ? h("input", { class: "check", id: `${id}-cfd`, type: "checkbox", checked: pos?.vehicle === "cfd" }) : null;
  const cfdRow = cfdOn ? h("label", { class: "pz-cfd", for: `${id}-cfd`, hidden: true }, cfdBox, "E un CFD (nu acțiunea reală)") : null;
  const cfdShown = () => cfdOn && CFD_CLASSES.has(cls());

  // instrument picker
  const pickErr = h("p", { class: "pz-err", id: `${id}-sym-err`, hidden: true });
  const results = h("div", { class: "list pz-results", id: `${id}-res`, "aria-label": "Rezultate" });
  const hint = h("p", { class: "help pz-res-hint" });
  const search = h("input", {
    class: "input", id: `${id}-sym`, type: "search", autocomplete: "off", spellcheck: "false", enterkeyhint: "search",
    placeholder: "Caută: Nvidia, SAP, aur, bitcoin…", "aria-describedby": `${id}-sym-err`, "aria-controls": `${id}-res`,
    onInput: () => showResults(),
    onKeyDown: (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        results.querySelector("button")?.focus();
      } else if (e.key === "Enter") {
        e.preventDefault();
        const first = searchInstruments(rows, search.value, 1)[0];
        if (first) choose(first);
      }
    },
  });
  const pickBox = h("div", { class: "pz-pick" });

  function suggestions() {
    const seen = new Set();
    const out = [];
    for (const s of [...(latest?.top ?? []).slice(0, 5).map((t) => t.s), ...store.get().stars]) {
      const r = api.findInstrument(latest, s);
      if (r && !seen.has(r.s)) {
        seen.add(r.s);
        out.push(r);
      }
    }
    return out.slice(0, 8);
  }

  function resultRow(r) {
    return h("button", {
      class: "row compact", type: "button", onClick: () => choose(r),
      onKeyDown: (e) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const sib = e.key === "ArrowDown" ? e.currentTarget.nextElementSibling : e.currentTarget.previousElementSibling;
        (sib ?? (e.key === "ArrowUp" ? search : null))?.focus();
      },
    },
    symIcon(r.s, r.c, { size: "sm" }),
    h("span", { class: "row-main" },
      h("span", { class: "row-title" }, h("span", null, r.s)),
      h("span", { class: "row-sub" }, `${r.n} · ${className(r.c)}`)),
    h("span", { class: "row-end" }, h("span", { class: "row-value" }, px(r.l, r.cur, r.c))));
  }

  function showResults() {
    const q = search.value.trim();
    const list = q ? searchInstruments(rows, q, 8) : suggestions();
    hint.textContent = q
      ? (list.length ? "" : "Niciun instrument găsit. Încearcă simbolul (ex. NVDA) sau alt nume.")
      : (list.length ? "Sugestii: ideile de azi și instrumentele urmărite." : "");
    hint.hidden = !hint.textContent;
    mount(results, list.map(resultRow));
    results.hidden = !list.length;
  }

  function renderPick() {
    if (!pick) {
      mount(pickBox,
        h("div", { class: "field" },
          h("label", { for: `${id}-sym` }, "Instrument"),
          search, pickErr, hint, results));
      showResults();
      return;
    }
    mount(pickBox,
      h("div", { class: "field" },
        h("span", { class: "label" }, "Instrument"),
        h("div", { class: "pz-picked" },
          symIcon(pick.s, pick.c),
          h("div", { class: "row-main" },
            h("div", { class: "row-title" }, h("span", null, pick.s)),
            h("div", { class: "row-sub" }, [pick.n !== pick.s ? pick.n : null, className(pick.c)].filter(Boolean).join(" · "))),
          h("div", { class: "row-end" },
            h("span", { class: "row-value" }, px(pick.l, pick.cur, pick.c)),
            h("span", { class: "small muted" }, "preț acum")),
          editing ? null : h("button", {
            class: "btn ghost", type: "button",
            onClick: () => {
              pick = null;
              inst = null;
              instP = null;
              renderPick();
              search.focus();
              update();
            },
          }, "Schimbă"))));
  }

  function loadInst(s) {
    instP = Promise.resolve(api.getInst(s)).catch(() => null).then((d) => {
      if (pick?.s === s) {
        inst = d && typeof d === "object" ? d : null;
        update();
      }
      return d;
    });
    return instP;
  }

  function choose(r) {
    pick = r;
    inst = null;
    pickErr.hidden = true;
    entryF.suf.textContent = curSign(r.cur);
    stopF.suf.textContent = curSign(r.cur);
    if (!entryF.input.value.trim() || entryF.input.value === entryAuto) {
      entryAuto = inputNum(roundPrice(r.l, r.c));
      entryF.input.value = entryAuto;
    }
    renderPick();
    update();
    entryF.input.focus();
    entryF.input.select?.();
    loadInst(r.s);
  }

  function readForm() {
    const last = lastPrice();
    const entry = parseNum(entryF.input.value, last ?? undefined);
    return {
      entry,
      qty: parseNum(qtyF.input.value),
      date: dateF.input.value.trim(),
      stopRaw: stopF.input.value.trim(),
      stop: parseNum(stopF.input.value, isNum(entry) ? entry : last ?? undefined),
      last,
    };
  }

  // Live feedback: stop help, "Prețul pare greșit", a stop over the price, the loss and target.
  function update() {
    const v = readForm();
    const c = cls();
    const cur = pick?.cur;
    if (cfdRow) cfdRow.hidden = !cfdShown();
    entryF.warn(isNum(v.entry) && v.entry > 0 && isNum(v.last) && Math.abs(v.entry / v.last - 1) > 0.5
      ? `Prețul pare greșit: e foarte departe de prețul actual (${px(v.last, cur, c)}). Verifică cifrele și moneda.`
      : null);
    const auto = v.entry > 0 ? autoStop(v.entry) : null;
    stopF.helpEl.textContent = "Stop-ul pus la XTB. Dacă îl lași gol, aplicația folosește un stop la 2 × ATR (mișcarea medie zilnică) sub intrare"
      + (auto != null && !v.stopRaw ? `: ${px(auto, cur, c)}.` : ".");
    stopF.warn(v.stopRaw && v.stop > 0 && isNum(v.last) && v.stop >= v.last
      ? `Stop-ul e peste prețul actual (${px(v.last, cur, c)}): la XTB s-ar fi executat deja. Verifică cifra.`
      : null);
    const stop = v.stopRaw ? v.stop : auto;
    if (!pick || !(v.entry > 0) || !(v.qty > 0) || !(stop > 0)) {
      preview.hidden = true;
      return;
    }
    preview.hidden = false;
    preview.classList.remove("is-warn", "is-up");
    const t1 = targetFor(v.entry, stop);
    const target = isNum(t1) ? [" Ținta pentru profit parțial: ", h("strong", null, px(t1, cur, c)), "."] : null;
    if (stop >= v.entry) {
      preview.classList.add("is-up");
      mount(preview, "Stop-ul e la sau peste prețul de intrare: poziția nu mai poate ieși pe pierdere.", target);
      return;
    }
    const lossInst = (v.entry - stop) * v.qty;
    const lossAcc = convert(lossInst, cur, settings.currency, latest?.fx ?? { EUR: 1 });
    const share = lossAcc != null && settings.account > 0 ? (lossAcc / settings.account) * 100 : null;
    const over = share != null && share > settings.risk_pct * 1.05;
    if (over) preview.classList.add("is-warn");
    mount(preview,
      v.stopRaw ? "Dacă se atinge stop-ul, " : ["Cu stop-ul la 2 × ATR (", h("strong", null, px(stop, cur, c)), "), "],
      "pierzi ~", h("strong", null, lossAcc != null ? money(lossAcc, settings.currency) : money(lossInst, cur)),
      share != null ? [" (", h("strong", null, `${num(share, share < 10 ? 1 : 0)}%`), " din cont)"] : null,
      over ? `. E peste riscul tău de ${pctText(settings.risk_pct)} pe tranzacție.` : ".",
      v.stopRaw ? null : " Pune același stop la XTB.",
      target);
  }

  for (const f of [entryF, qtyF, stopF]) f.input.addEventListener("input", () => { f.error(null); update(); });
  dateF.input.addEventListener("input", () => dateF.error(null));

  function showFormError(msg) {
    formErr.hidden = !msg;
    if (msg) mount(formErr, icon("warning"), h("div", { class: "banner-text" }, msg));
  }

  function validate() {
    const v = readForm();
    let bad = null;
    const mark = (f, msg) => {
      f.error(msg);
      if (msg && !bad) bad = f.input;
    };
    if (!pick) {
      pickErr.hidden = false;
      pickErr.textContent = "Alege instrumentul din listă.";
      bad = search;
    }
    mark(entryF, v.entry > 0 ? null : "Scrie prețul de intrare, de exemplu 138,40.");
    mark(qtyF, v.qty > 0 ? null : "Scrie cantitatea, de exemplu 1,5.");
    let dateMsg = null;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v.date)) dateMsg = "Alege data cumpărării.";
    else if (v.date > today) dateMsg = "Data nu poate fi în viitor.";
    mark(dateF, dateMsg);
    mark(stopF, v.stopRaw && !(v.stop > 0) ? "Stop-ul trebuie să fie un preț mai mare decât 0 (sau lasă câmpul gol)." : null);
    showFormError(bad ? "Verifică câmpurile marcate." : null);
    if (bad) {
      bad.focus();
      return null;
    }
    // finite numbers only reach the store
    return { symbol: pick.s, entry: v.entry, qty: v.qty, date: v.date, stop: v.stopRaw ? v.stop : null };
  }

  async function save() {
    if (busy) return;
    const v = validate();
    if (!v) return;
    busy = true;
    saveBtn.disabled = true;
    let pid = editing ? pos.id : null;
    try {
      // the default stop and the target need the instrument file (ATR, zones)
      if (!inst && instP) await Promise.race([instP, sleep(5000)]);
      const stop = v.stop ?? autoStop(v.entry);
      const rec = { symbol: v.symbol, entry: v.entry, qty: v.qty, date: v.date, stop: stop ?? null, t1: targetFor(v.entry, stop) ?? null };
      // ticked: the key is set; unticked: the key goes; a box that is not offered (CFDs off, another class) leaves it as it is
      const asCfd = cfdShown() ? cfdBox.checked : null;
      if (asCfd) rec.vehicle = "cfd";
      if (!editing) pid = store.newId();
      await commit((d) => {
        if (!editing) d.positions.push({ id: pid, ...rec });
        else {
          const p = d.positions.find((x) => x.id === pos.id);
          if (p) {
            Object.assign(p, rec);
            if (asCfd === false) delete p.vehicle;
          }
        }
        // the first position fixes the date the CFD rules count their 3 months from (settings.first_trade)
        const first = tips.firstTradeUpdate(d.settings, d.positions);
        if (first != null) d.settings.first_trade = first;
      });
    } catch (e) {
      console.error(e);
      showFormError(e?.message === "poziție invalidă"
        ? "Poziția nu a putut fi salvată: instrumentul, prețul sau cantitatea nu sunt valide. Verifică-le și încearcă din nou."
        : "Poziția nu a putut fi salvată. Încearcă din nou.");
      formErr.scrollIntoView?.({ block: "nearest" });
      return;
    } finally {
      busy = false;
      saveBtn.disabled = false;
    }
    await sheet.close();
    toast(editing ? `Poziția ${v.symbol} a fost actualizată.` : `Poziția ${v.symbol} a fost adăugată.`, { kind: "ok" });
    onSaved?.(pid, { added: !editing });
  }

  const saveBtn = h("button", { class: "btn primary", type: "button", onClick: save }, icon("check"), editing ? "Salvează" : "Adaugă poziția");
  const sheet = openSheet({
    title: editing ? `Editează poziția ${pos.symbol}` : "Adaugă o poziție",
    content: h("form", {
      class: "stack gap-16 pz-form", novalidate: true,
      onSubmit: (e) => { e.preventDefault(); save(); },
    },
    intro ? h("p", { class: "pz-preview pz-intro" }, intro) : null,
    pickBox,
    h("div", { class: "pz-grid" }, entryF.el, qtyF.el),
    h("div", { class: "pz-grid" }, dateF.el, stopF.el),
    cfdRow,
    preview,
    formErr,
    h("button", { type: "submit", hidden: true, tabindex: "-1", "aria-hidden": "true" })),
    actions: [
      h("button", { class: "btn ghost", type: "button", onClick: () => sheet.close() }, "Renunță"),
      saveBtn,
    ],
  });
  if (pick && !editing && !entryF.input.value) {
    entryAuto = inputNum(roundPrice(pick.l, pick.c));
    entryF.input.value = entryAuto;
  }
  renderPick();
  update();
  if (pick) loadInst(pick.s);
  requestAnimationFrame(() => (editing && has("qty") ? qtyF.input : pick ? entryF.input : search).focus({ preventScroll: true }));
  return sheet;
}

// ---- quick actions ("I did it") -----------------------------------------------------------------

async function removePosition(info, { sold = false, onDone } = {}) {
  const s = info.p.symbol;
  const ok = await confirm(sold
    ? { title: `Ai vândut tot ${s}?`, text: "Poziția se șterge din aplicație. Fă asta după ce ai vândut-o la XTB.", ok: "Da, am vândut", cancel: "Încă nu" }
    : { title: `Ștergi poziția ${s}?`, text: "Poziția dispare din listă și nu mai primești sfaturi pentru ea. Nu se poate anula.", ok: "Șterge", danger: true });
  if (!ok) return;
  try {
    await commit((d) => { d.positions = d.positions.filter((x) => x.id !== info.p.id); });
  } catch (e) {
    console.error(e);
    toast("Poziția nu a putut fi ștearsă. Încearcă din nou.", { kind: "err" });
    return;
  }
  toast(sold ? `Poziția ${s} a fost închisă.` : `Poziția ${s} a fost ștearsă.`, { kind: "ok" });
  onDone?.();
}

async function moveStop(info) {
  const { p, adv, cur, cls } = info;
  const before = isNum(p.stop) ? p.stop : null;
  const next = adv.stopSuggested; // already at the price precision, rounded down, under the price
  const setStop = (v) => commit((d) => {
    const x = d.positions.find((y) => y.id === p.id);
    if (x) x.stop = v;
  });
  try {
    await setStop(next);
  } catch (e) {
    console.error(e);
    toast("Stop-ul nu a putut fi salvat. Încearcă din nou.", { kind: "err" });
    return;
  }
  toast(`Stop-ul pentru ${p.symbol} e acum ${px(next, cur, cls)}.`, {
    kind: "ok", action: { label: "Anulează", onClick: () => setStop(before).catch((e) => console.error(e)) },
  });
}

function soldHalf(ctx, info, onSaved) {
  const { p, adv, cur, cls } = info;
  const half = p.qty >= 0.02 ? floor2(p.qty / 2) : Number((p.qty / 2).toPrecision(6));
  // the stop goes up to the entry, never down to it: a stop already at or above it stays
  const keep = isNum(adv?.stopNow) && adv.stopNow >= p.entry;
  const stop = keep ? adv.stopNow : p.entry;
  const first = "După ce ai vândut jumătate la XTB, păstrează aici cantitatea rămasă. ";
  openPositionSheet(ctx, {
    pos: p,
    preset: { qty: half > 0 ? half : p.qty, stop, t1: null },
    intro: keep
      ? `${first}Stop-ul rămâne la ${px(stop, cur, cls)}: restul poziției nu mai poate ieși pe pierdere.`
      : `${first}Stop-ul trece la prețul de intrare, ca restul poziției să nu mai poată ieși pe pierdere. `
        + `Mută și la XTB stop-ul la prețul de intrare (${px(p.entry, cur, cls)}).`,
    onSaved,
  });
}

function quickAction(ctx, info, hooks) {
  if (info.stale) return null; // the advice may be out of date: no one-tap action
  const btn = (k, label, onClick) => h("button", {
    class: "btn", type: "button", "data-k": k, "data-key": `${info.p.id}-${k}`, onClick,
  }, icon("check"), label);
  switch (info.adv?.action) {
    case "MUTĂ STOP-UL": return btn("move", "Am mutat stop-ul", () => moveStop(info));
    case "IA PROFIT PARȚIAL": return btn("half", "Am vândut jumătate", () => soldHalf(ctx, info, hooks.saved));
    case "IEȘI": return btn("sold", "Am vândut tot", () => removePosition(info, { sold: true, onDone: hooks.removed }));
    default: return null;
  }
}

// ---- view -----------------------------------------------------------------------------------

function totalsCard(infos, settings) {
  const acc = settings.currency;
  const counted = infos.filter((x) => x.valueAcc != null && x.costAcc != null);
  const missing = infos.filter((x) => !counted.includes(x)).map((x) => x.p.symbol);
  const value = counted.reduce((s, x) => s + x.valueAcc, 0);
  const cost = counted.reduce((s, x) => s + x.costAcc, 0);
  const pl = value - cost;
  const plp = cost > 0 ? (pl / cost) * 100 : null;
  const todo = infos.filter((x) => x.adv && !x.stale && x.adv.action !== "PĂSTREAZĂ");
  const exits = todo.filter((x) => x.adv.action === "IEȘI").length;
  const noData = infos.filter((x) => x.noData).length;
  const old = infos.filter((x) => x.stale).length;
  const t = toneOf(plp);
  let sub;
  if (infos.some((x) => x.loading)) sub = "Se calculează sfaturile…";
  else {
    const text = positionsStatus({ todo: todo.length, noData, old });
    const tone = todo.length ? (exits ? "is-down" : "is-accent") : noData || old ? "is-warn" : null;
    sub = tone ? h("span", { class: ["pz-urgent", tone] }, text) : text;
  }
  return card({ cls: "pz-totals" },
    h("div", { class: "pz-totals-grid" },
      stat("Valoare acum", counted.length ? money(value, acc) : "—", { lg: true, sub: counted.length ? `Investit: ${money(cost, acc)}` : null }),
      stat("Profit / pierdere", counted.length ? signedMoney(pl, acc) : "—", {
        lg: true, tone: t === "flat" ? null : t, sub: plp != null ? `${pct(plp, 1)} față de cât ai plătit` : null,
      }),
      stat("Poziții", String(infos.length), { lg: true, sub })),
    h("p", { class: "help mt-12" },
      `Sume în ${acc === "RON" ? "lei" : acc}, la cursul valutar din analiza zilnică.`,
      missing.length ? ` Fără ${missing.join(", ")}: lipsește prețul sau cursul valutar.` : ""));
}

function stopCell(info) {
  const { adv, p, cur, cls } = info;
  if (!adv) return stat("Stop sugerat", "—");
  switch (adv.action) {
    case "MUTĂ STOP-UL": return stat("Stop sugerat", px(adv.stopSuggested, cur, cls), { tone: "accent", sub: `acum ${price(adv.stopNow, cls)}` });
    case "IA PROFIT PARȚIAL":
      return adv.stopNow != null && adv.stopNow >= p.entry
        ? stat("Stop sugerat", "neschimbat", { sub: `rămâne ${price(adv.stopNow, cls)}` })
        : stat("Stop sugerat", px(p.entry, cur, cls), { tone: "accent", sub: "la prețul de intrare" });
    case "IEȘI": return stat("Stop sugerat", "—", { sub: "ieși din poziție" });
    default: return stat("Stop sugerat", "neschimbat", { sub: adv.stopNow != null ? `rămâne ${price(adv.stopNow, cls)}` : "pune un stop la XTB" });
  }
}

// One position's card (exported for its test); drawn again at every render of the page, with nothing kept from the drawing before.
export function positionCard(ctx, info, ui, hooks, tx) {
  const { p, adv, cur, cls } = info;
  if (info.loading) return h("div", { class: "skeleton sk-card pz-sk", "data-pz": p.id }, h("span", { class: "sr-only" }, `Se încarcă ${p.symbol}`));
  const tone = info.plPct == null ? "flat" : toneOf(info.plPct);
  const action = adv?.action;
  // why this exit; a partial profit whose stop is already up says to leave it (not the kb text)
  const explain = adviceExplain(adv, p.entry, info.last, ui?.position_actions);
  const stopTxt = adv?.stopNow != null ? px(adv.stopNow, cur, cls) : isNum(p.stop) ? px(p.stop, cur, cls) : "—";
  const target = adv?.target ?? null;
  let targetSub = null;
  if (target != null) targetSub = info.last ? `${pct((target / info.last - 1) * 100)} de acum` : null;
  else if (p.t1 === null) targetSub = "profit parțial luat";
  else if (adv) targetSub = "fără țintă calculată";
  const k = (x) => `${p.id}-${x}`;
  const execRows = positionExecTips(info, tx.ctx, tx.kb);
  const seen = new Set(); // the lessons this card already links: one „Lecția: …” link per lesson, on the first row that has it
  return h("article", { class: "card pz-card", id: `pz-${p.id}`, "data-pz": p.id, "aria-label": `Poziția ${p.symbol}` },
    h("div", { class: "pz-head" },
      h("a", { class: "pz-id", href: href("i", p.symbol), "data-k": "open", "data-key": k("open") },
        symIcon(p.symbol, cls),
        h("span", { class: "row-main" },
          h("span", { class: "row-title" }, h("span", null, p.symbol), info.verdict ? badge(info.verdict) : null),
          h("span", { class: "row-sub" }, [info.name !== p.symbol ? info.name : null, className(cls)].filter(Boolean).join(" · ")))),
      h("div", { class: "pz-pl" },
        h("span", { class: ["pz-pl-abs", tone] }, plMoney(info)),
        info.plPct != null ? chg(info.plPct) : null)),
    adv
      ? h("div", { class: ["pz-advice", `is-${ACTION_TONE[action]}`] },
        h("div", { class: "pz-advice-top" }, actionBadge(action), h("strong", { class: "pz-reason" }, adv.reason_ro)),
        explain ? h("p", { class: "pz-explain" }, explain) : null,
        info.stale ? h("p", { class: "pz-stale" }, icon("clock", { size: 16 }), h("span", null, staleText(info))) : null,
        quickAction(ctx, info, hooks))
      : h("div", { class: "pz-advice is-warn" },
        h("strong", { class: "pz-reason" }, "Nu am date pentru acest instrument."),
        h("p", { class: "pz-explain" }, "Lipsește analiza detaliată pentru acest instrument, așa că nu pot calcula stop-ul și ținta. Verifică poziția direct în XTB.")),
    // how to carry the advice out at XTB (spec §5.3), under the advice
    execRows.length ? h("div", { class: "pz-exec" }, execRows.map((row) => tipRow(row, tx.kb, { seen }))) : null,
    positionLive(info),
    h("div", { class: "stats pz-stats" },
      stat("Cantitate × intrare", `${qtyText(p.qty)} × ${px(p.entry, cur, cls)}`, { sub: p.date ? `cumpărat pe ${shortDate(p.date, true)}` : null }),
      stat("Preț acum", px(info.last, cur, cls), { sub: info.chg != null ? `${pct(info.chg)} azi` : null }),
      stat("Stop acum", stopTxt, { tone: "down", sub: !isNum(p.stop) && adv?.stopNow != null ? "presupus: 2 × ATR sub intrare" : null }),
      stopCell(info),
      stat("Țintă", target != null ? px(target, cur, cls) : "—", { tone: target != null ? "up" : null, sub: targetSub }),
      stat("Valoare", info.valueAcc != null ? money(info.valueAcc, info.acc) : info.valueInst != null ? money(info.valueInst, cur) : "—",
        { sub: info.valueAcc != null && cur !== info.acc && info.valueInst != null ? money(info.valueInst, cur) : null })),
    h("div", { class: "pz-foot" },
      h("button", {
        class: "btn ghost", type: "button", "data-k": "edit", "data-key": k("edit"),
        onClick: () => openPositionSheet(ctx, { pos: p, onSaved: hooks.saved }),
      }, icon("edit"), "Editează"),
      h("button", {
        class: "btn ghost", type: "button", "data-k": "del", "data-key": k("del"),
        onClick: () => removePosition(info, { onDone: hooks.removed }),
      }, icon("trash"), "Șterge"),
      h("a", { class: "btn ghost pz-chart", href: href("i", p.symbol), "data-k": "chart", "data-key": k("chart") }, "Grafic", icon("chevron-right"))));
}

function legendCard(ui, open) {
  const acts = ui?.position_actions ?? {};
  if (!Object.keys(acts).length) return null;
  return h("details", { class: "card disclosure pz-legend", open: open || null },
    h("summary", { class: "pz-legend-sum", "data-key": "pz-legend" }, icon("help", { size: 18 }), "Ce înseamnă fiecare sfat"),
    h("dl", { class: "pz-legend-list" }, ACTIONS.filter((a) => acts[a]).map((a) => [
      h("dt", null, actionBadge(a)), h("dd", null, acts[a])])),
    h("p", { class: "pz-legend-note" }, "Cum execuți la XTB: vânzările și stop-urile le faci în xStation; aplicația nu trimite ordine."));
}

function focusDeepLink(container, route) {
  const id = route.query?.p;
  if (!id) return;
  go(href("pozitii"), { replace: true, silent: true });
  const el = container.querySelector(`#pz-${CSS.escape(id)}`);
  if (!el) return;
  el.scrollIntoView({ block: "center" });
  el.classList.add("pz-flash");
}

export async function render(container, route, ctx) {
  ensureStyles();
  const latest = ctx.latest;
  const gen = latest?.generated_at ?? null;
  const view = { ui: {}, kbx: tips.kbOf({}), insts: new Map(), seq: 0 };
  // after a sheet or dialog: the page may have been swapped by an app re-render meanwhile
  const root = () => (container.isConnected ? container : document.getElementById("view") ?? container);
  const hooks = {
    saved(pid, { added = false } = {}) {
      const cardEl = pid ? root().querySelector(`[data-pz="${CSS.escape(pid)}"]`) : null;
      if (!cardEl) return;
      focusEl(added ? cardEl : cardEl.querySelector('[data-k="edit"]') ?? cardEl);
    },
    removed() {
      focusEl(root().querySelector("#pz-list-h") ?? root().querySelector('[data-key="pz-add-empty"]'));
    },
  };
  const add = () => openPositionSheet(ctx, { onSaved: hooks.saved });
  const live = liveQuotes(ctx, root);           // live lines of the cards (M3 T10a)

  // what the tips read: the owner state, the analysis, the files of the positions (view.insts) and the execution knowledge base
  let tx = { ctx: null, kb: tips.kbOf({}) };

  function listSection(positions, infos) {
    const head = sectionHead(plural(positions.length, "poziție", "poziții"), { sub: "Cele la care ai ceva de făcut sunt primele." });
    const title = head.querySelector("h2");
    if (title) {
      title.id = "pz-list-h";
      title.setAttribute("tabindex", "-1");
    }
    return h("section", { class: "section", "aria-labelledby": "pz-list-h" },
      head, h("div", { class: "pz-list" }, infos.map((x) => positionCard(ctx, x, view.ui, hooks, tx))));
  }

  function emptyCard() {
    const el = card({ cls: "pz-empty" }, empty({
      icon: "pozitii",
      title: "Nicio poziție încă",
      text: "Adaugă ce ai cumpărat la XTB. Aplicația îți spune zilnic ce să faci cu fiecare: păstrează, mută stop-ul, ia profit parțial sau ieși.",
      action: { label: "Adaugă o poziție", onClick: add },
    }));
    el.querySelector(".empty .btn")?.setAttribute("data-key", "pz-add-empty");
    return el;
  }

  function draw() {
    const state = ctx.state;
    const positions = state.positions;
    const infos = positions.map((p) => posInfo(p, latest, view.insts.get(p.symbol), state.settings)).sort(byUrgency);
    tx = { ctx: tips.viewCtx(ctx, { heldInsts: view.insts }), kb: view.kbx };
    const risk = positions.length ? tips.positionsSummary(infos, tx.ctx, tx.kb) : null;
    const keep = captureFocus(container);
    mount(container,
      pageHead("Pozițiile mele", {
        sub: "Profit sau pierdere și ce faci azi cu fiecare poziție",
        actions: positions.length
          ? h("button", { class: "btn primary", type: "button", "data-key": "pz-add", onClick: add }, icon("plus"), h("span", null, "Adaugă"))
          : null,
      }),
      positions.length
        ? [totalsCard(infos, state.settings), risk ? h("p", { class: ["pz-risk", risk.tone !== "flat" && `is-${risk.tone}`] }, risk.text_ro) : null, listSection(positions, infos)]
        : emptyCard(),
      legendCard(view.ui, !positions.length));
    restoreFocus(container, keep);
  }

  async function sync() {
    const seq = ++view.seq;
    const symbols = [...new Set(ctx.state.positions.map((p) => p.symbol))];
    live.update(symbols);
    view.insts = instsNow(symbols, gen);
    draw();
    if (!pending(view.insts).length) return;
    await loadInsts(symbols, gen);
    if (ctx.signal.aborted || seq !== view.seq) return;
    view.insts = instsNow(symbols, gen);
    draw();
  }

  [view.ui, view.kbx] = await Promise.all([
    kbUi(ctx, (u) => {
      view.ui = u;
      draw();
    }),
    kbExec(ctx, (x) => {
      view.kbx = x;
      draw();
    }),
  ]);
  if (ctx.signal.aborted) return;
  onStore(ctx, sync);
  await sync();
  if (!ctx.signal.aborted) focusDeepLink(container, route);
}

// ---- styles ---------------------------------------------------------------------------------
// This task's CSS. The shared styles.css is frozen while the foundation review fixes land, so
// the block is injected once from here; it moves verbatim to the end of styles.css in Task 9.

export function ensureStyles() {
  if (typeof document === "undefined" || document.getElementById("t6-styles")) return;
  document.head.append(h("style", { id: "t6-styles" }, STYLES));
}

const STYLES = `
/* ===== M2 Task 6: Azi, Poziții, Setări ===== */

/* ---- Azi. Phone/tablet: the sections in spec order, one column (azi.js builds the DOM in
   that order). From 1100px azi.js builds a main + a side column. ---- */
.azi-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(320px, 380px); gap: var(--section-gap); align-items: start; }
.azi-main, .azi-side { display: flex; flex-direction: column; gap: var(--section-gap); min-width: 0; }
.azi-o-top, .azi-o-avoid, .azi-o-cal, .azi-o-changed, .azi-o-pos { scroll-margin-top: 16px; }
.row-sub.azi-wrap { white-space: normal; overflow: visible; text-overflow: clip; }

/* header */
.azi-date { display: block; }
.azi-fresh { display: flex; align-items: flex-start; gap: 8px; margin-top: 4px; font-size: 13px; color: var(--muted); }
.azi-fresh > .dot { margin-top: 6px; }
.azi-refresh.spin .ic { animation: azi-spin .8s linear infinite; }
@keyframes azi-spin { to { transform: rotate(360deg); } }

/* onboarding */
.azi-steps { list-style: none; margin: 0; padding: 0; counter-reset: azi-step; display: grid; gap: 10px; }
.azi-steps > li { counter-increment: azi-step; display: grid; grid-template-columns: 26px minmax(0, 1fr); gap: 10px; align-items: start; font-size: 14px; line-height: 1.5; color: var(--text); }
.azi-steps > li::before { content: counter(azi-step); display: grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; background: var(--accent-bg); color: var(--accent-text); font-size: 12px; font-weight: 700; }
@media (min-width: 900px) {
  .azi-steps { grid-auto-flow: column; grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: repeat(var(--rows, 4), auto); gap: 12px 32px; }
}

/* mood */
.card.azi-mood { display: flex; flex-direction: column; gap: 14px; }
.azi-mood-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.azi-mood-h { display: flex; flex-direction: column; gap: 2px; margin: 0; font: inherit; }
.azi-mood-level { display: block; font-size: 28px; line-height: 1.1; font-weight: 800; letter-spacing: .02em; }
.azi-mood-level.is-up { color: var(--up); }
.azi-mood-level.is-warn { color: var(--warn); }
.azi-mood-level.is-down { color: var(--down-text); }
.azi-mood-ic { display: grid; place-items: center; flex: none; width: 44px; height: 44px; border-radius: 14px; }
.azi-mood-ic.is-up { background: var(--up-bg); color: var(--up); }
.azi-mood-ic.is-warn { background: var(--warn-bg); color: var(--warn); }
.azi-mood-ic.is-down { background: var(--down-bg); color: var(--down-text); }
.azi-meter { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 4px; }
.azi-meter-seg { display: flex; flex-direction: column; gap: 6px; font-size: 11px; font-weight: 650; color: var(--muted); }
.azi-meter-seg > i { display: block; height: 6px; border-radius: 3px; }
.azi-meter-seg.is-up > i { background: rgba(38, 166, 154, .22); }
.azi-meter-seg.is-warn > i { background: rgba(245, 166, 35, .22); }
.azi-meter-seg.is-down > i { background: rgba(239, 83, 80, .22); }
.azi-meter-seg.on { color: var(--strong); }
.azi-meter-seg.on.is-up > i { background: var(--up); }
.azi-meter-seg.on.is-warn > i { background: var(--warn); }
.azi-meter-seg.on.is-down > i { background: var(--down); }
.azi-mood-text { font-size: 15px; line-height: 1.5; color: var(--strong); }
.azi-drivers { gap: 6px; }
.azi-mood-help { padding-top: 12px; border-top: 1px solid var(--border); font-size: 13px; line-height: 1.5; color: var(--muted); }

/* "Pe scurt" */
.azi-plan > .card-head { margin-bottom: 10px; }
.azi-todos { display: flex; flex-direction: column; margin: 0 -16px -16px; }
.azi-todo { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 64px; padding: 12px 16px; border: 0; border-top: 1px solid var(--border); background: none; color: inherit; font: inherit; text-align: left; text-decoration: none; }
.azi-todo:last-child { border-radius: 0 0 var(--radius) var(--radius); }
a.azi-todo, button.azi-todo { cursor: pointer; transition: background-color .12s; }
a.azi-todo:hover, button.azi-todo:hover { background: var(--hover); text-decoration: none; }
a.azi-todo:active, button.azi-todo:active { background: var(--pressed); }
.azi-todo-ic { display: grid; place-items: center; flex: none; width: 36px; height: 36px; border-radius: 10px; background: var(--panel-3); color: var(--muted); }
.azi-todo-ic.is-up { background: var(--up-bg); color: var(--up); }
.azi-todo-ic.is-down { background: var(--down-bg); color: var(--down-text); }
.azi-todo-ic.is-warn { background: var(--warn-bg); color: var(--warn); }
.azi-todo-ic.is-accent { background: var(--accent-bg); color: var(--accent-text); }
.azi-todo-text { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.azi-todo-title { font-size: 11px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.azi-todo-desc { font-size: 14px; line-height: 1.45; color: var(--strong); }
.azi-todo-sk { width: 70%; margin-top: 5px; }

/* markets: hscroll tiles on phone, a watchlist-style list in the desktop side column */
.azi-mkt { width: 148px; }
.azi-mkt-foot { gap: 8px; margin-top: 2px; }
.azi-side .azi-mkts { display: flex; flex-direction: column; gap: 0; margin: 0; padding: 0; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius); background: var(--panel); }
.azi-side .azi-mkt { width: auto; display: grid; grid-template-columns: minmax(0, 1fr) auto 126px; align-items: center; gap: 10px; padding: 8px 14px; border: 0; border-radius: 0; background: none; }
.azi-side .azi-mkt + .azi-mkt { border-top: 1px solid var(--border); }
.azi-side .azi-mkt:hover { background: var(--hover); }
.azi-side .azi-mkt-foot { display: grid; grid-template-columns: 64px 52px; align-items: center; gap: 10px; margin: 0; }
.azi-side .azi-mkt .tile-name { font-size: 13px; color: var(--text); }
.azi-side .azi-mkt .tile-value { font-size: 13px; font-weight: 650; text-align: right; }
.azi-side .azi-mkt .chg { justify-self: end; padding: 1px 6px; font-size: 12px; }

/* radar & calendar rows */
.azi-ev, .azi-calrow { align-items: flex-start; }
.azi-ev.is-down { box-shadow: inset 3px 0 0 var(--down); }
.azi-ev.is-warn { box-shadow: inset 3px 0 0 var(--warn); }
.azi-ev.is-accent { box-shadow: inset 3px 0 0 var(--accent); }
.azi-ev-time { flex: none; width: 46px; padding-top: 2px; font-size: 12px; font-weight: 650; color: var(--muted); }
.azi-ev-title { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 14px; font-weight: 650; line-height: 1.35; color: var(--strong); }
.azi-imp { font-size: 12px; letter-spacing: 1px; color: var(--border-strong); }
.azi-imp > .on { color: #c98a1f; }
.azi-imp.hi > .on { color: var(--warn); }
.chip.azi-cur { min-height: 20px; padding: 0 6px; font-size: 11px; }
.card.azi-off { padding: 14px 16px; }
.azi-off-row { display: flex; align-items: flex-start; gap: 12px; font-size: 14px; line-height: 1.5; color: var(--text); }
.azi-off-row > p { padding-top: 5px; }
.azi-off-ic { display: grid; place-items: center; flex: none; width: 32px; height: 32px; border-radius: 10px; background: var(--accent-bg); color: var(--accent-text); }

/* buy ideas */
.azi-ideas { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(min(272px, 100%), 1fr)); }
.card.azi-idea { display: flex; flex-direction: column; gap: 12px; container-type: inline-size; }
.azi-idea-head { display: flex; align-items: center; gap: 12px; min-width: 0; }
.azi-idea-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-top: -4px; }
.azi-idea-conf { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); white-space: nowrap; }
.azi-idea-hl { font-size: 13px; line-height: 1.45; color: var(--muted); }
.azi-cells { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; overflow: hidden; border: 1px solid var(--border); border-radius: 10px; background: var(--border); }
@container (min-width: 440px) { .azi-cells { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
.azi-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 8px 10px; background: var(--panel-2); }
.azi-cell-label { font-size: 11px; font-weight: 600; color: var(--muted); }
.azi-cell-value { font-size: 14px; font-weight: 650; color: var(--strong); overflow: hidden; text-overflow: ellipsis; }
.azi-cell-value.up { color: var(--up); }
.azi-cell-value.down { color: var(--down-text); }
.azi-cell-value.accent { color: var(--accent-text); }
.azi-cell-sub { font-size: 11px; color: var(--muted); }
.azi-size { display: flex; align-items: flex-start; gap: 8px; font-size: 13px; line-height: 1.45; color: var(--text); }
.azi-size > .ic { flex: none; margin-top: 1px; color: var(--muted); }
.azi-size strong { color: var(--strong); }
.azi-size.is-warn > .ic { color: var(--warn); }
.azi-tip { display: flex; align-items: flex-start; gap: 8px; font-size: 13px; line-height: 1.45; color: var(--muted); }
.azi-tip > .ic { flex: none; margin-top: 1px; color: var(--accent-text); }
.azi-tip.is-warn { color: var(--text); }
.azi-tip.is-warn > .ic { color: var(--warn); }

/* positions & avoid rows */
.azi-posrow, .azi-avoid { align-items: flex-start; }
.azi-reason { display: flex; align-items: flex-start; gap: 6px; color: var(--text); }
.azi-reason > .ic { flex: none; margin-top: 2px; color: var(--warn); }

/* ---- Pozițiile mele ---- */
.pz-totals-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.pz-totals-grid > .stat:first-child { grid-column: 1 / -1; }
@media (min-width: 640px) {
  .pz-totals-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .pz-totals-grid > .stat:first-child { grid-column: auto; }
}
.pz-urgent { font-weight: 650; }
.pz-urgent.is-down { color: var(--down-text); }
.pz-urgent.is-accent { color: var(--accent-text); }
.pz-urgent.is-warn { color: var(--warn); }
#pz-list-h:focus { outline: none; }
#pz-list-h:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
.pz-list { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(min(400px, 100%), 1fr)); align-items: start; }
.card.pz-card { display: flex; flex-direction: column; gap: 14px; scroll-margin: 16px; container-type: inline-size; }
.pz-card:focus { outline: none; }
.pz-card:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.pz-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; min-width: 0; }
.pz-id { display: flex; align-items: center; gap: 12px; min-width: 0; min-height: 44px; color: inherit; }
.pz-id:hover { text-decoration: none; }
.pz-id:hover .row-title > span:first-child { text-decoration: underline; text-underline-offset: 2px; }
.pz-pl { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; flex: none; text-align: right; }
.pz-pl-abs { font-size: 18px; font-weight: 700; line-height: 1.2; color: var(--strong); font-variant-numeric: tabular-nums; white-space: nowrap; }
.pz-pl-abs.up { color: var(--up); }
.pz-pl-abs.down { color: var(--down-text); }
.pz-advice { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; padding: 12px 14px; border-left: 3px solid var(--border-strong); border-radius: 0 10px 10px 0; background: var(--panel-2); }
.pz-advice.is-down { border-left-color: var(--down); background: linear-gradient(90deg, rgba(239, 83, 80, .12), rgba(239, 83, 80, .02) 75%), var(--panel-2); }
.pz-advice.is-up { border-left-color: var(--up); background: linear-gradient(90deg, rgba(38, 166, 154, .12), rgba(38, 166, 154, .02) 75%), var(--panel-2); }
.pz-advice.is-accent { border-left-color: var(--accent); background: linear-gradient(90deg, rgba(41, 98, 255, .14), rgba(41, 98, 255, .02) 75%), var(--panel-2); }
.pz-advice.is-warn { border-left-color: var(--warn); }
.pz-advice-top { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.pz-reason { font-size: 14px; font-weight: 650; line-height: 1.4; color: var(--strong); }
.pz-explain { font-size: 13px; line-height: 1.5; color: var(--muted); }
.pz-stale { display: flex; align-items: flex-start; gap: 6px; font-size: 13px; font-weight: 600; line-height: 1.45; color: var(--warn); }
.pz-stale > .ic { flex: none; margin-top: 1px; }
.pz-advice > .btn { margin-top: 2px; }
/* how to carry the advice out at XTB: the rows of lib/tiprow.js (the same look as on the instrument page, until the styles are merged) */
.pz-exec { display: flex; flex-direction: column; gap: 8px; }
.pz-exec .tip-row { display: flex; gap: 10px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--panel-2); }
.pz-exec .tip-row > .ic { flex: none; margin-top: 2px; color: var(--accent-text); }
.pz-exec .tip-row.is-warn { border-color: rgba(245, 166, 35, .32); background: var(--warn-bg); }
.pz-exec .tip-row.is-warn > .ic, .pz-exec .tip-row.is-strong > .ic { color: var(--warn); }
.pz-exec .tip-row.is-strong { border-color: var(--warn); background: var(--warn-bg); }
.pz-exec .tip-body { flex: 1 1 auto; min-width: 0; font-size: 13px; line-height: 1.5; color: var(--text); }
.pz-exec .tip-body p { margin: 0; }
.pz-exec .tip-title { font-weight: 650; color: var(--strong); }
.pz-exec .tip-title + .tip-text { margin-top: 2px; }
.pz-exec .tip-imp { display: inline-block; margin-right: 8px; padding: 1px 6px; border-radius: 6px; background: var(--warn); color: #1a1205; font-size: 11px; font-weight: 750; letter-spacing: .04em; text-transform: uppercase; vertical-align: 1px; }
.pz-exec .tip-lesson { position: relative; display: inline-block; margin-top: 2px; padding: 4px 0; font-size: 13px; font-weight: 600; }
.pz-exec .tip-lesson::after { content: ""; position: absolute; inset: -8px -6px; }
.pz-risk { margin: 0; padding: 10px 12px; border-left: 3px solid var(--border-strong); border-radius: 0 8px 8px 0; background: var(--panel-2); font-size: 13px; font-weight: 600; line-height: 1.45; color: var(--text); }
.pz-risk.is-warn { border-left-color: var(--warn); color: var(--warn); }
.pz-risk.is-down { border-left-color: var(--down); color: var(--down-text); }
.pz-cfd { display: flex; align-items: center; gap: 10px; min-height: 44px; font-size: 14px; color: var(--text); cursor: pointer; }
.pz-cfd[hidden] { display: none; }
.stats.pz-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; }
@container (min-width: 480px) { .stats.pz-stats { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.pz-foot { display: flex; align-items: center; gap: 4px; margin: 0 -8px -8px; padding-top: 8px; border-top: 1px solid var(--border); }
.pz-chart { margin-left: auto; }
.skeleton.pz-sk { height: 400px; }
.pz-sk:focus { outline: none; }
.pz-flash { animation: pz-flash 2.2s var(--ease); }
@keyframes pz-flash { 0%, 45% { box-shadow: 0 0 0 2px var(--accent); } 100% { box-shadow: 0 0 0 2px transparent; } }
.card.pz-legend { padding: 0 16px; }
.pz-legend > summary { font-weight: 650; color: var(--strong); min-height: 52px; }
.pz-legend > summary > .ic { color: var(--muted); }
.pz-legend-list { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 12px 16px; margin: 4px 0 16px; align-items: start; }
.pz-legend-list > dt { padding-top: 1px; }
.pz-legend-list > dd { margin: 0; font-size: 13px; line-height: 1.5; color: var(--text); }
.pz-legend-note { margin: 0 0 16px; padding-top: 12px; border-top: 1px solid var(--border); font-size: 13px; line-height: 1.5; color: var(--muted); }
@media (max-width: 599.98px) {
  .pz-legend-list { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  .pz-legend-list > dd + dt { margin-top: 10px; }
}

/* add / edit sheet */
.pz-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 12px; }
.pz-form .input-suffix:empty { display: none; }
.pz-form .input-group:has(> .input-suffix:empty) > .input { border-radius: var(--radius-sm); }
.pz-err { font-size: 12px; line-height: 1.4; color: var(--down-text); }
.pz-warn { font-size: 12px; line-height: 1.4; color: var(--warn); }
.pz-results { max-height: min(320px, 42vh); overflow-y: auto; }
.pz-results .row { min-height: 52px; }
.pz-picked { display: flex; align-items: center; gap: 12px; min-width: 0; padding: 10px 12px; border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--panel-2); }
.pz-preview { padding: 10px 12px; border-left: 3px solid var(--accent); border-radius: 0 8px 8px 0; background: var(--panel-2); font-size: 13px; line-height: 1.5; color: var(--text); }
.pz-preview.is-warn { border-left-color: var(--warn); }
.pz-preview.is-up { border-left-color: var(--up); }
.pz-preview strong { color: var(--strong); }

/* ---- Setări. Phone/tablet: one column; from 1100px setari.js moves the cards into two
   columns (the DOM follows the on-screen order). ---- */
.st-grid { display: flex; flex-direction: column; gap: var(--section-gap); min-width: 0; }
.st-grid.is-wide { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }
.st-col { display: flex; flex-direction: column; gap: var(--section-gap); min-width: 0; }
.card.st-card { display: flex; flex-direction: column; gap: 16px; }
.st-card > .card-head { margin-bottom: 0; }
.st-saved { display: inline-flex; align-items: center; gap: 4px; flex: none; font-size: 12px; font-weight: 650; color: var(--up); white-space: nowrap; opacity: 0; transition: opacity .2s; }
.st-saved.on { opacity: 1; }
.st-saved.local { color: var(--warn); }
.st-saved.err { color: var(--down-text); }
/* 44px touch targets on the phone (the shared seg/range controls are 40px / 28px tall) */
@media (max-width: 899.98px) {
  .st-o-acc .seg > button { min-height: 44px; }
  .st-o-acc .range { height: 44px; }
}
.st-risk-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.st-risk-val { font-size: 20px; font-weight: 700; color: var(--strong); font-variant-numeric: tabular-nums; }
.st-scale { position: relative; height: 16px; margin-top: -2px; font-size: 12px; line-height: 16px; color: var(--muted); font-variant-numeric: tabular-nums; }
.st-scale > span { position: absolute; top: 0; left: 0; }
.st-scale > span:last-child { left: auto; right: 0; }
/* 1% sits at (1 - 0.25) / (2 - 0.25) of the track; the thumb centre travels between 8px and 100% - 8px */
.st-scale > .st-scale-mid { left: calc(8px + (100% - 16px) * .4286); transform: translateX(-50%); }
.st-switches { display: flex; flex-direction: column; }
.st-switches.off .st-sw-text { opacity: .5; }
.st-sw-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 8px 0; }
.st-sw-title { font-weight: 650; color: var(--strong); }
.st-sub { font-size: 12px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.st-quiet { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.kv.st-kv > dd { white-space: normal; }
.st-scan { display: flex; flex-direction: column; gap: 10px; }
.st-install { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
@media (min-width: 640px) { .st-install { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.st-os { padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px; background: var(--panel-2); }
.st-os.mine { border-color: rgba(41, 98, 255, .5); }
.st-os-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-weight: 650; color: var(--strong); }
.st-os > ol { margin: 10px 0 0; padding-left: 20px; display: grid; gap: 6px; font-size: 14px; line-height: 1.45; }
.st-os .kbd { margin: 0 2px; }
`;
