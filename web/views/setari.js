// Setări (#/setari): account and risk (with the XTB sub-accounts), CFDs and leverage, alerts, data
// freshness (+ manual scan in local mode), installing on the phone, about / logout. Every control
// saves on change via store.update, so the owner-state validators and the per-key merge see every
// value; typed numbers are parsed to finite numbers first. Not a live view: nothing here depends on
// other changes while it is open. Phone/tablet: one column; from 1100px two columns. The same
// card elements are moved between the layouts, so the DOM order is always the visual order.
//
// The Romanian texts of the sub-accounts and of the CFD card are kb.settings_ro of execution.json
// (kbExec: the page waits for it a moment, and the two parts that need it fill in when it arrives).
// Without it the CFD switch is not offered: the five points the owner must tick are part of the file.
import { h, mount } from "../lib/dom.js";
import * as api from "../lib/api.js";
import * as store from "../lib/store.js";
import { href } from "../lib/router.js";
import { icon } from "../lib/icons.js";
import { num, int, money, plural, dateRo, timeRo, ago, isStale, shortDate, partsRo } from "../lib/format.js";
import { pageHead, card, banner, seg, chip, badge, confirm, toast, openSheet } from "../lib/ui.js";
import { parseNum } from "../lib/positions.js";
import { SETTING_CCYS } from "../lib/statecheck.js";
import { execSettings, kbOf } from "../lib/tips.js";
import { ensureStyles, kbUi, kbExec, h2Title } from "./pozitii.js";

export const needsLatest = false;

const VERSION = "0.2.0";
const CURRENCIES = [
  { value: "EUR", label: "EUR (€)" },
  { value: "RON", label: "RON (lei)" },
  { value: "USD", label: "USD ($)" },
];
const SUFFIX = { EUR: "€", RON: "lei", USD: "$" };
const ALERTS = [
  ["entry", "Preț de intrare atins", "O idee de cumpărare a ajuns la prețul de intrare din plan."],
  ["stop", "Stop atins", "O poziție de-a ta a atins stop-loss-ul (vine și în orele de liniște) sau analiza ei provizorie de azi a devenit VINDE."],
  ["target", "Țintă atinsă", "O poziție a ajuns la țintă: e momentul pentru profit parțial."],
  ["move", "Mișcare mare", "O poziție sau o idee de azi se mișcă neobișnuit de mult."],
  ["news", "Știri importante", "Știri care pot mișca prețul pozițiilor tale sau al ideilor de azi."],
  ["event", "Evenimente economice", "Cu 30 de minute înaintea anunțurilor mari: dobânzi, inflație, locuri de muncă."],
  ["trend", "Trend nou pe termen scurt", "Semnale rapide pe 15 minute și o oră. Risc mai mare."],
];
const POLL_MS = 5000;
const WIDE = "(min-width: 1100px)";

const pctText = (x) => `${num(x, 2).replace(/,?0+$/, "")}%`;
const amountText = (x) => num(x, Number.isInteger(x) ? 0 : 2);
const clampRisk = (x) => Math.min(2, Math.max(0.25, Math.round(x * 4) / 4));

/** Small "Salvat" flag next to a card title; save(mutator) updates settings and flashes it. */
function saver(ctx) {
  const el = h("span", { class: "st-saved", role: "status", "aria-live": "polite" });
  let timer = null;
  ctx.signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
  return {
    el,
    async save(mutate) {
      let ok = true;
      try {
        await store.update((d) => { mutate(d.settings); });
      } catch (e) {
        console.error(e);
        ok = false;
      }
      if (ctx.signal.aborted) return;
      const local = ok && store.pending();
      mount(el, icon(ok ? "check" : "warning", { size: 14 }), !ok ? "Nu s-a salvat" : local ? "Salvat pe acest dispozitiv" : "Salvat");
      el.classList.toggle("local", local);
      el.classList.toggle("err", !ok);
      el.classList.add("on");
      clearTimeout(timer);
      timer = setTimeout(() => el.classList.remove("on"), 2600);
    },
  };
}

// ---- sub-accounts and CFDs: the pure parts (spec §5.4) ----------------------------------------------

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const pad2 = (n) => String(n).padStart(2, "0");

/** The sub-account codes on offer: kbx.acc_ccy_choices, in the file's order, limited to the codes the owner-state validators accept. */
function ccyChoices(kbx) {
  const list = Array.isArray(kbx?.acc_ccy_choices) ? kbx.acc_ccy_choices.filter((c) => SETTING_CCYS.includes(c)) : [];
  return list.length ? [...new Set(list)] : [...SETTING_CCYS];
}

/**
 * The sub-account chips: [{code, on, locked}] in kbx.acc_ccy_choices order. A chip is on for each code of settings.acc_ccys
 * (EUR and USD while the key is absent) and for the main currency, which is also the locked one.
 */
export function ccyChips(settings, kbx) {
  const held = execSettings(settings).heldCcys;
  const main = (isObj(settings) && typeof settings.currency === "string" && settings.currency) || "EUR";
  return ccyChoices(kbx).map((code) => ({ code, on: held.has(code) || code === main, locked: code === main }));
}

/**
 * The sub-account list after the owner taps a chip: the codes in the file's order. null (refused) for the main currency
 * (locked) and for a code that is not on offer. Settings.acc_ccys holds 1 to 8 codes, so when nothing else would be left the list
 * becomes [main]: „only the main account”, which is how a client with no other sub-account says so (a RON-only one: ["RON"]).
 */
export function toggleCcy(list, code, mainCcy, kbx) {
  const choices = ccyChoices(kbx);
  if (!choices.includes(code) || code === mainCcy) return null;
  const have = new Set(Array.isArray(list) ? list.filter((c) => choices.includes(c)) : []);
  if (have.has(code)) have.delete(code);
  else have.add(code);
  if (!have.size && choices.includes(mainCcy)) have.add(mainCcy);
  return have.size ? choices.filter((c) => have.has(c)) : null;
}

// The Bucharest calendar day of an instant as "YYYY-MM-DD"; null for a bad instant.
function dayIso(nowMs) {
  const p = partsRo(nowMs);
  return p ? `${p.year}-${pad2(p.month)}-${pad2(p.day)}` : null;
}

// Days since 1970-01-01 of a valid "YYYY-MM-DD" (UTC arithmetic: no daylight-saving drift); setUTCFullYear keeps the years 0–99.
function dayCount(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  const t = new Date(0);
  t.setUTCFullYear(y, m - 1, d);
  return Math.round(t.getTime() / 86400000);
}

/**
 * The first day the app may show a CFD once the owner switches them on today (Bucharest): the later of first_trade + 90 days
 * and today + 7 days, "YYYY-MM-DD". The same two rules as the „experience” gate of tips.js (kbx.thresholds.experience_days and
 * cooling_days; a test checks the two against each other). null without a valid first_trade, or for a bad instant.
 */
export function cfdUnlockDate(settings, nowMs, kbx) {
  const first = execSettings(settings).first_trade;
  const today = dayIso(nowMs);
  if (first == null || today == null) return null;
  const T = kbOf(kbx).thresholds;
  const day = new Date(Math.max(dayCount(first) + T.experience_days, dayCount(today) + T.cooling_days) * 86400000);
  const iso = day.toISOString();
  return /^\d{4}-/.test(iso) ? iso.slice(0, 10) : null; // a year past 9999 is not a date the validators know
}

/**
 * Switches CFDs on or off in a settings draft (what the switch saves). On: cfd_ok and, as the start of the 7 days of
 * cooling-off, cfd_ok_at = today (Bucharest). Off: cfd_ok false, and max_lev and cfd_ok_at are removed.
 */
export function applyCfdSwitch(settings, on, nowMs) {
  if (on) {
    settings.cfd_ok = true;
    const day = dayIso(nowMs);
    if (day) settings.cfd_ok_at = day;
  } else {
    settings.cfd_ok = false;
    delete settings.max_lev;
    delete settings.cfd_ok_at;
  }
  return settings;
}

/**
 * The toast after switching CFDs on: kb.settings_ro.toast_on with its {date_ro}, or toast_on_nofirst while there is no first
 * position. "" when the file has no such text (nothing is shown then).
 */
export function cfdOnToast(settings, nowMs, T, kbx) {
  const date = cfdUnlockDate(settings, nowMs, kbx);
  const text = date ? T?.toast_on : T?.toast_on_nofirst;
  return typeof text === "string" ? text.replace("{date_ro}", () => (date ? shortDate(date) : "")) : "";
}

const CFD_POINTS = 5; // the points the owner ticks before CFDs are switched on (spec §5.4): never fewer
const LEV_CHOICES = [1, 1.5, 2]; // settings.max_lev

/**
 * kb.settings_ro as the card needs it, or null when the file is not loaded, or its five points to tick or its three leverage
 * choices are not all there as text: without them the switch is not offered (a consent with a point missing is none). The
 * other texts are plain strings; one that is not a string reads as empty.
 */
function settingsTexts(kbx) {
  const s = kbx?.settings_ro;
  if (!isObj(s)) return null;
  const checks = Array.isArray(s.sheet_checks) ? s.sheet_checks : [];
  const options = Array.isArray(s.seg_options) ? s.seg_options : [];
  if (checks.length < CFD_POINTS || !checks.every((x) => typeof x === "string" && x.trim())) return null;
  if (options.length !== LEV_CHOICES.length
    || !options.every((o, i) => isObj(o) && o.value === LEV_CHOICES[i] && typeof o.label === "string" && o.label)) return null;
  const out = { sheet_checks: [...checks], seg_options: options.map((o) => ({ value: o.value, label: o.label })) };
  for (const [k, v] of Object.entries(s)) if (typeof v === "string") out[k] = v;
  return out;
}

/**
 * The points the owner must tick before CFDs are switched on: {el, boxes, complete(), firstUnticked()}. Each text (from
 * kb.settings_ro.sheet_checks) is the label of a checkbox; onChange runs after every tick.
 */
export function cfdChecklist(texts, onChange) {
  const boxes = texts.map((_, i) => h("input", { type: "checkbox", id: `st-cfd-chk${i}`, onChange: () => onChange?.() }));
  const el = h("div", { class: "st-cfd-checks" }, texts.map((text, i) =>
    h("label", { class: "st-cfd-check", for: `st-cfd-chk${i}` }, boxes[i], h("span", null, text))));
  return {
    el, boxes,
    complete: () => boxes.every((b) => b.checked === true),
    firstUnticked: () => boxes.find((b) => b.checked !== true) ?? null,
  };
}

// ---- account & risk ----------------------------------------------------------------------------

/** The card „Cont”: account, currency, the XTB sub-accounts (once the texts are there), risk. -> {el, setKb(kbx)}. `io.say` replaces the toast (tests). */
export function accountCard(ctx, kbx, io = {}) {
  const s = ctx.state.settings;
  const sv = saver(ctx);
  const say = io.say ?? toast;
  let account = s.account;
  let currency = s.currency;
  let risk = s.risk_pct;

  const suffix = h("span", { class: "input-suffix", "aria-hidden": "true" }, SUFFIX[currency]);
  const err = h("p", { class: "pz-err", id: "st-acc-err", hidden: true });
  const acc = h("input", {
    class: "input num", id: "st-acc", inputmode: "decimal", autocomplete: "off", value: amountText(account),
    "aria-describedby": "st-acc-help st-acc-err",
  });
  const riskOut = h("output", { class: "st-risk-val", for: "st-risk" }, pctText(risk));
  const range = h("input", {
    class: "range", type: "range", id: "st-risk", min: "0.25", max: "2", step: "0.25", value: String(clampRisk(risk)),
    "aria-describedby": "st-risk-help", "aria-valuetext": pctText(risk),
  });
  const explain = h("p", { class: "pz-preview", "aria-live": "polite" });
  const showExplain = () => {
    explain.classList.toggle("is-warn", risk > 1);
    mount(explain, "Dacă se atinge stop-ul, pierzi aproximativ ",
      h("strong", { class: "num" }, money((account * risk) / 100, currency)), " (mai mult doar dacă prețul sare peste stop).",
      risk > 1 ? " Peste 1% e mult pentru început: câteva pierderi la rând pot costa serios." : " Mărimea fiecărei poziții se calculează din acest risc.");
  };

  acc.addEventListener("input", () => {
    const v = parseNum(acc.value);
    err.hidden = true;
    acc.setAttribute("aria-invalid", "false");
    if (v > 0) {
      account = v;
      showExplain();
    }
  });
  acc.addEventListener("change", () => {
    const v = parseNum(acc.value);
    if (!(v > 0)) {
      err.hidden = false;
      err.textContent = "Scrie o sumă mai mare decât 0, de exemplu 1.000.";
      acc.setAttribute("aria-invalid", "true");
      return;
    }
    account = v;
    acc.value = amountText(v);
    showExplain();
    sv.save((st) => { st.account = v; });
  });
  range.addEventListener("input", () => {
    risk = Number(range.value);
    riskOut.textContent = pctText(risk);
    range.setAttribute("aria-valuetext", pctText(risk));
    showExplain();
  });
  range.addEventListener("change", () => {
    const v = Number(range.value);
    if (Number.isFinite(v)) sv.save((st) => { st.risk_pct = v; });
  });
  showExplain();

  // The XTB sub-accounts (chips). Their texts come from execution.json: the field stays hidden until setKb has them.
  let texts = null;
  const ccySlot = h("div", { class: "field st-ccys-field", hidden: true });
  const chipsRow = h("div", { class: "st-ccys", role: "group", "aria-labelledby": "st-ccy-l", "aria-describedby": "st-ccy-help" });
  const toggle = (code) => {
    if (code === currency) return; // the main currency does not move: its lock icon and „contul principal” already say why, so no toast
    const next = toggleCcy(execSettings(ctx.state.settings).acc_ccys, code, currency, kbx);
    if (!next) {
      if (texts.ccy_last) say(texts.ccy_last); // only a main currency that is not on offer leaves nothing to keep
      return;
    }
    sv.save((st) => { st.acc_ccys = next; });
    drawChips();
  };
  const drawChips = () => {
    const had = chipsRow.contains(document.activeElement) ? document.activeElement.getAttribute("data-ccy") : null;
    mount(chipsRow, ccyChips({ ...ctx.state.settings, currency }, kbx).map((c) => {
      const el = chip([c.code, c.locked ? [" ", h("span", { class: "st-ccy-note" }, texts.ccy_main)] : null],
        { on: c.on, onClick: () => toggle(c.code), icon: c.locked ? "lock" : undefined });
      el.setAttribute("data-ccy", c.code);
      if (c.locked) el.setAttribute("aria-disabled", "true"); // stays focusable: the note says why it does not move
      return el;
    }));
    if (had) chipsRow.querySelector(`[data-ccy="${had}"]`)?.focus({ preventScroll: true });
  };
  const setKb = (kx) => {
    const t = settingsTexts(kx);
    if (!t) return;
    kbx = kx;
    texts = t;
    mount(ccySlot,
      h("span", { class: "label", id: "st-ccy-l" }, t.ccy_label),
      chipsRow,
      h("p", { class: "help", id: "st-ccy-help" }, t.ccy_help));
    drawChips();
    ccySlot.hidden = false;
  };
  setKb(kbx);

  const el = card({ cls: "st-card st-o-acc", title: "Cont", icon: "pozitii", sub: "Banii tăi la XTB și cât riști pe o tranzacție", action: sv.el },
    h("div", { class: "field" },
      h("label", { for: "st-acc" }, "Mărimea contului"),
      h("div", { class: "input-group" }, acc, suffix),
      h("p", { class: "help", id: "st-acc-help" }, "Valoarea totală a contului tău XTB: banii plus acțiunile și ETF-urile reale, la prețul de acum."),
      err),
    h("div", { class: "field" },
      h("span", { class: "label", id: "st-cur-l" }, "Moneda contului"),
      seg(CURRENCIES, currency, (v) => {
        currency = v;
        suffix.textContent = SUFFIX[v];
        showExplain();
        sv.save((st) => { st.currency = v; });
        if (texts) drawChips(); // the locked chip follows the main currency
      }, { label: "Moneda contului", block: true })),
    ccySlot,
    h("div", { class: "field" },
      h("div", { class: "st-risk-head" }, h("label", { for: "st-risk" }, "Risc pe tranzacție"), riskOut),
      range,
      h("div", { class: "st-scale", "aria-hidden": "true" }, h("span", null, "0,25%"), h("span", { class: "st-scale-mid" }, "1%"), h("span", null, "2%")),
      h("p", { class: "help", id: "st-risk-help" }, "Cât din cont pierzi dacă se atinge stop-loss-ul (aproximativ). Recomandat la început: 1% sau mai puțin.")),
    explain);
  return { el, setKb };
}

// ---- CFDs and leverage ----------------------------------------------------------------------------

const CFD_FALLBACK = { title: "CFD-uri și levier", missing: "Explicațiile pentru această secțiune nu s-au încărcat. Verifică conexiunea și reîncarcă pagina." };

/**
 * The card „CFD-uri și levier” (spec §5.4): the switch „Accept CFD-uri” (turning it on opens the sheet with the five points to
 * tick), then the segment „Levier maxim pe tot contul”, which stays inactive while CFDs are off. Everything is saved through
 * saver → store.update. `io` replaces the sheet, the toast and the clock (tests).
 */
export function cfdCard(ctx, kbx, io = {}) {
  const T = settingsTexts(kbx);
  const sv = saver(ctx);
  if (!T) {
    return card({ cls: "st-card st-o-cfd", title: CFD_FALLBACK.title, icon: "sliders", action: sv.el }, h("p", { class: "help" }, CFD_FALLBACK.missing));
  }
  const sheet = io.sheet ?? openSheet;
  const say = io.say ?? toast;
  const now = io.now ?? Date.now;
  const settingsNow = () => execSettings(ctx.state.settings);

  const sw = switchRow("st-cfd", T.switch_title, T.switch_help, settingsNow().cfd_ok, (on) => (on ? askFirst() : turnOff()));
  const segSlot = h("div", { class: "st-lev-slot" });
  const whyOff = h("p", { class: "help", id: "st-lev-dis" }, T.seg_disabled);

  // the segment is rebuilt whenever the switch changes (ui.seg has no setter); the switch is never rebuilt
  const drawSeg = () => {
    const S = settingsNow();
    whyOff.hidden = S.cfd_ok;
    mount(segSlot, seg(T.seg_options, S.cfd_ok ? S.max_lev : 1, (v) => {
      sv.save((st) => { st.max_lev = v; });
      if (v > 1 && T.seg_toast) say(T.seg_toast, { timeout: 8000 });
    }, { label: T.seg_label, block: true, disabled: !S.cfd_ok, describedBy: "st-lev-dis" }));
  };
  const follow = () => {
    sw.input.checked = settingsNow().cfd_ok;
    drawSeg();
  };

  function turnOff() {
    sv.save((st) => { applyCfdSwitch(st, false, now()); });
    follow();
  }

  // Turning on: the sheet. Esc, the backdrop, Back and „Renunță” all end in onClose, which puts the switch back off and saves nothing.
  function askFirst() {
    let confirmed = false;
    const list = cfdChecklist(T.sheet_checks, () => refresh());
    const help = h("p", { class: "help", id: "st-cfd-help" }, T.sheet_help);
    const ok = h("button", {
      class: "btn primary st-cfd-ok", type: "button", "aria-disabled": "true", "aria-describedby": "st-cfd-help",
      onClick: async () => {
        const open = list.firstUnticked();
        if (open) {
          open.focus();
          return;
        }
        confirmed = true;
        const at = now();
        sv.save((st) => { applyCfdSwitch(st, true, at); }); // the new state is in the store at once; the save to the server goes on
        await opened.close();
        follow();
        const message = settingsNow().cfd_ok ? cfdOnToast(ctx.state.settings, at, T, kbx) : "";
        if (message) say(message, { timeout: 9000 });
      },
    }, T.sheet_ok);
    // the button is inactive (aria-disabled, still focusable) until every point is ticked, and says why
    const refresh = () => {
      const done = list.complete();
      if (done) {
        ok.removeAttribute("aria-disabled");
        ok.removeAttribute("aria-describedby");
      } else {
        ok.setAttribute("aria-disabled", "true");
        ok.setAttribute("aria-describedby", "st-cfd-help");
      }
      help.hidden = done;
    };
    const opened = sheet({
      title: T.sheet_title,
      content: [h("p", { class: "lead" }, T.sheet_intro), list.el, help],
      actions: [h("button", { class: "btn ghost", type: "button", onClick: () => opened.close() }, T.sheet_cancel), ok],
      onClose: () => {
        if (confirmed) return;
        sw.input.checked = false;
        sw.input.focus({ preventScroll: true });
      },
    });
    refresh();
  }

  drawSeg();
  return card({ cls: "st-card st-o-cfd", title: T.card_title || CFD_FALLBACK.title, icon: "sliders", sub: T.card_sub, action: sv.el },
    h("div", { class: "st-switches" }, sw.el),
    h("div", { class: "field" },
      h("span", { class: "label", id: "st-lev-l" }, T.seg_label),
      segSlot,
      whyOff,
      h("p", { class: "help", id: "st-lev-help" }, T.seg_help)));
}

// ---- alerts ----------------------------------------------------------------------------------------

function switchRow(id, title, desc, checked, onChange) {
  const input = h("input", {
    type: "checkbox", class: "switch", role: "switch", id, checked,
    "aria-describedby": desc ? `${id}-d` : null,
    onChange: (e) => onChange(e.target.checked),
  });
  return {
    input,
    el: h("label", { class: "switch-row", for: id },
      h("span", { class: "st-sw-text" },
        h("span", { class: "st-sw-title" }, title),
        desc ? h("span", { class: "help", id: `${id}-d` }, desc) : null),
      input),
  };
}

function alertsCard(ctx) {
  const a = ctx.state.settings.alerts;
  const sv = saver(ctx);
  const on = new Set(a.types);
  const types = ALERTS.map(([k, title, desc]) => switchRow(`st-al-${k}`, title, desc, on.has(k), (v) => {
    if (v) on.add(k);
    else on.delete(k);
    sv.save((st) => { st.alerts.types = ALERTS.map(([x]) => x).filter((x) => on.has(x)); });
  }));
  const from = h("input", { class: "input num", type: "time", id: "st-qf", value: a.quiet_from, required: true });
  const to = h("input", { class: "input num", type: "time", id: "st-qt", value: a.quiet_to, required: true });
  const saveQuiet = () => {
    const ok = (x) => /^\d{2}:\d{2}$/.test(x);
    if (ok(from.value) && ok(to.value)) sv.save((st) => { st.alerts.quiet_from = from.value; st.alerts.quiet_to = to.value; });
  };
  from.addEventListener("change", saveQuiet);
  to.addEventListener("change", saveQuiet);
  const box = h("div", { class: "st-switches" }, types.map((t) => t.el));
  const setEnabled = (v) => {
    box.classList.toggle("off", !v);
    for (const t of types) t.input.disabled = !v;
    from.disabled = !v;
    to.disabled = !v;
  };
  const master = switchRow("st-al-tg", "Alerte pe Telegram", "Mesaje pe telefon când se întâmplă ceva important.", a.telegram, (v) => {
    setEnabled(v);
    sv.save((st) => { st.alerts.telegram = v; });
  });
  setEnabled(a.telegram);

  return card({ cls: "st-card st-o-alerts", title: "Alerte", icon: "bell", sub: "Ce mesaje primești și când", action: sv.el },
    banner("info", "Le trimite radarul de 15 minute, care rulează în cloud. Le poți pregăti de acum.", { title: "Active după publicarea online." }),
    h("div", { class: "st-switches" }, master.el),
    h("div", { class: "st-sub" }, "Ce alerte primești"),
    box,
    h("div", { class: "field" },
      h("span", { class: "label" }, "Ore de liniște"),
      h("div", { class: "st-quiet" },
        h("div", { class: "field" }, h("label", { for: "st-qf", class: "help" }, "De la"), from),
        h("div", { class: "field" }, h("label", { for: "st-qt", class: "help" }, "Până la"), to)),
      h("p", { class: "help" }, "În acest interval nu primești mesaje, cu excepția stop-urilor atinse pe pozițiile tale.")));
}

// ---- data ------------------------------------------------------------------------------------------

function scanBlock(ctx) {
  const local = api.isLocal();
  const btn = h("button", { class: "btn primary", type: "button", disabled: !local }, icon("refresh"), "Actualizează acum");
  if (!local) {
    return [h("div", { class: "btn-row" }, btn),
      h("p", { class: "help" }, "Analiza rulează automat în fiecare seară, de luni până vineri, după închiderea burselor din SUA. Actualizarea manuală merge doar pe laptop, în modul local.")];
  }
  const status = h("div", { class: "st-scan", "aria-live": "polite" });
  let timer = null;
  let ticker = null;
  let started = 0;
  const stop = () => {
    clearTimeout(timer);
    clearInterval(ticker);
    timer = null;
    ticker = null;
  };
  ctx.signal.addEventListener("abort", stop, { once: true });

  const elapsed = () => {
    const s = Math.max(0, Math.round((Date.now() - started) / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const showRunning = () => {
    btn.disabled = true;
    const text = h("p", { class: "help" });
    const tick = () => { text.textContent = `Analiza rulează de ${elapsed()}. Durează câteva minute; poți folosi aplicația între timp.`; };
    tick();
    clearInterval(ticker);
    ticker = setInterval(tick, 1000);
    mount(status, h("div", { class: "progress indeterminate", role: "progressbar", "aria-label": "Analiza rulează" }, h("i")), text);
  };
  const showError = (msg) => {
    stop();
    btn.disabled = false;
    mount(status, banner("err", msg, { title: "Actualizarea nu a mers." }));
  };
  const showDone = (last) => {
    stop();
    btn.disabled = false;
    const bits = [];
    if (Number.isFinite(last?.analysed)) bits.push(`${plural(last.analysed, "instrument analizat", "instrumente analizate")}`);
    if (Number.isFinite(last?.seconds)) bits.push(`în ${Math.round(last.seconds / 60) || 1} min`);
    mount(status, h("p", { class: "pz-preview is-up" }, h("strong", null, "Gata: analiza nouă e încărcată."), bits.length ? ` ${bits.join(" ")}.` : ""));
    ctx.reloadData();
  };

  async function poll() {
    let s;
    try {
      s = await api.request("/api/scan", { timeout: 10000 });
    } catch (e) {
      if (!ctx.signal.aborted) showError(e?.offline ? "Serverul local nu răspunde. Pornește TRADER din nou de pe laptop." : "Nu pot citi starea analizei.");
      return;
    }
    if (ctx.signal.aborted) return;
    if (s?.running) {
      if (!ticker) showRunning();
      timer = setTimeout(poll, POLL_MS);
    } else if (s?.error) showError(`Analiza a eșuat: ${s.error}`);
    else showDone(s?.last);
  }

  btn.addEventListener("click", async () => {
    started = Date.now();
    showRunning();
    try {
      await api.request("/api/scan", { method: "POST", timeout: 15000 });
    } catch (e) {
      if (!ctx.signal.aborted) showError(e?.offline ? "Serverul local nu răspunde. Pornește TRADER din nou de pe laptop." : `Serverul nu a pornit analiza (eroare ${e?.status || "necunoscută"}).`);
      return;
    }
    if (!ctx.signal.aborted) timer = setTimeout(poll, POLL_MS);
  });

  // A scan started earlier (or from another window) is still running: show it.
  api.request("/api/scan", { timeout: 8000 }).then((s) => {
    if (s?.running && !ctx.signal.aborted && !timer) {
      started = Date.now();
      showRunning();
      timer = setTimeout(poll, POLL_MS);
    }
  }, () => {});

  return [h("div", { class: "btn-row" }, btn),
    h("p", { class: "help" }, "Pornește acum analiza completă pe acest laptop, în loc să aștepți rularea de seară."),
    status];
}

function dataCard(ctx) {
  const l = ctx.latest;
  const live = ctx.live;
  const c = l?.counts;
  const errors = l?.errors && typeof l.errors === "object" ? Object.entries(l.errors) : [];
  const stale = l && isStale(l.generated_at);
  const rows = [
    ["Analiza zilnică", l ? `${dateRo(l.generated_at)}, ${timeRo(l.generated_at)}` : "Încă nu există"],
  ];
  if (c) {
    rows.push(["Instrumente", `${int(c.total)}, din care ${int(c.analysed)} analizate`]);
    rows.push(["Verdicte", h("span", { class: "cluster gap-8" }, badge("B"), int(c.buy), badge("S"), int(c.sell))]);
    rows.push(["Fără date", errors.length ? plural(errors.length, "instrument", "instrumente") : "niciun instrument"]);
  }
  rows.push(["Radar", live?.updated_at ? `actualizat ${ago(live.updated_at)}` : "pornește după publicarea online"]);
  rows.push(["Pozițiile și setările", store.pending() ? "salvate doar pe acest dispozitiv" : "salvate"]);

  return card({ cls: "st-card st-o-data", title: "Date", icon: "clock", sub: "Cât de proaspătă e analiza" },
    stale ? banner("warn", "Analiza e mai veche decât ar trebui. Verifică după rularea de seară sau actualizează manual pe laptop.", { icon: "clock" }) : null,
    h("dl", { class: "kv st-kv" }, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    errors.length
      ? h("details", { class: "disclosure" },
        h("summary", { class: "small muted" }, "Vezi instrumentele fără date"),
        h("ul", { class: "small muted stack gap-4" }, errors.slice(0, 60).map(([sym, msg]) => h("li", null, h("strong", null, sym), ` — ${msg}`))))
      : null,
    scanBlock(ctx));
}

// ---- install ---------------------------------------------------------------------------------------

function installCard() {
  const nav = typeof navigator !== "undefined" ? navigator : {};
  const ua = nav.userAgent || "";
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && nav.maxTouchPoints > 1);
  const android = /Android/.test(ua);
  const standalone = window.matchMedia?.("(display-mode: standalone)").matches || nav.standalone === true;
  const blocks = [
    {
      key: "android", title: "Android (Chrome)", mine: android,
      steps: [
        "Deschide TRADER în Chrome.",
        ["Apasă meniul ", h("span", { class: "kbd" }, "⋮"), " din dreapta sus."],
        ["Alege ", h("strong", null, "„Adaugă pe ecranul de pornire”"), " (sau „Instalează aplicația”)."],
        "Confirmă. TRADER apare pe ecran și se deschide ca o aplicație.",
      ],
    },
    {
      key: "ios", title: "iPhone (Safari)", mine: ios,
      steps: [
        "Deschide TRADER în Safari.",
        ["Apasă ", h("strong", null, "Distribuie"), " (pătratul cu săgeată în sus, jos pe ecran)."],
        ["Alege ", h("strong", null, "„Adaugă pe ecranul principal”"), "."],
        "Apasă „Adaugă”, sus în dreapta.",
      ],
    },
  ].sort((x, y) => Number(y.mine) - Number(x.mine));
  return card({ cls: "st-card st-o-install", title: "Instalează pe telefon", icon: "phone", sub: "Ca o aplicație, cu pictogramă pe ecran" },
    standalone ? banner("info", "Rulezi deja TRADER ca aplicație instalată.", { icon: "check" }) : null,
    h("div", { class: "st-install" }, blocks.map((b) =>
      h("div", { class: ["st-os", b.mine && "mine"] },
        h("div", { class: "st-os-head" }, b.title, b.mine ? chip("Telefonul tău", { tone: "accent" }) : null),
        h("ol", null, b.steps.map((s) => h("li", null, s)))))),
    h("p", { class: "help" }, "Pe laptop deschizi TRADER din scurtătura din folderul Desktop\\TRADER."));
}

// ---- about -----------------------------------------------------------------------------------------

function aboutCard(ctx, ui) {
  const local = api.isLocal();
  const disclaimer = typeof ui.disclaimer === "string" && ui.disclaimer.trim() ? ui.disclaimer : ctx.kb.DEFAULT_DISCLAIMER;
  const logout = async () => {
    const ok = await confirm({
      title: "Ieși din TRADER?", text: "Pe acest dispozitiv va trebui să scrii din nou parola ca să intri.", ok: "Ieși", danger: true,
    });
    if (!ok) return;
    // forget this device's copy of the positions and settings first, then end the session
    store.reset?.();
    try {
      await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
    } catch {
      toast("Nu am putut contacta serverul; te scot oricum.", { kind: "err" });
    }
    location.href = "/login";
  };
  return card({ cls: "st-card st-o-about", title: "Despre", icon: "info" },
    h("dl", { class: "kv st-kv" },
      h("dt", null, "Versiunea"), h("dd", null, VERSION),
      h("dt", null, "Mod"), h("dd", null, local ? "local, pe acest laptop" : "online"),
      h("dt", null, "Formatul datelor"), h("dd", null, `schema ${ctx.latest?.schema ?? 1}`)),
    h("p", { class: "pz-preview" }, disclaimer),
    h("div", { class: "btn-row" },
      h("a", { class: "btn", href: href("invata") }, icon("invata"), "Învață să folosești aplicația"),
      local ? null : h("button", { class: "btn danger", type: "button", onClick: logout }, icon("logout"), "Ieși")));
}

export async function render(container, route, ctx) {
  ensureStyles();
  ensureExecStyles();
  // The kb files only add texts. ui.json: the disclaimer; if it arrives late, update just that paragraph. execution.json:
  // the sub-account chips and the CFD card; if it arrives late, the chips are filled in and the CFD card is swapped.
  let cards = null;
  let accCard = null;
  let lateKbx = null;
  const swapExec = (kx) => {
    accCard.setKb(kx);
    const next = h2Title(cfdCard(ctx, kx));
    cards.cfd.replaceWith(next);
    cards.cfd = next;
  };
  const [ui, kbx] = await Promise.all([
    kbUi(ctx, (u) => {
      const p = container.querySelector(".st-o-about .pz-preview");
      if (p && typeof u.disclaimer === "string") p.textContent = u.disclaimer;
    }),
    kbExec(ctx, (kx) => (cards ? swapExec(kx) : (lateKbx = kx))),
  ]);
  if (ctx.signal.aborted) return;
  accCard = accountCard(ctx, kbx);
  const c = { acc: accCard.el, cfd: cfdCard(ctx, kbx), alerts: alertsCard(ctx), data: dataCard(ctx), install: installCard(), about: aboutCard(ctx, ui) };
  cards = c;
  // the cards sit right under the h1: h2 titles (card() makes h3), same look
  for (const el of Object.values(c)) h2Title(el);
  const grid = h("div", { class: "st-grid" });
  const mq = window.matchMedia?.(WIDE) ?? null;
  // Phone/tablet: one column in the order below. Wide: account, CFDs, data, about | alerts, install.
  const arrange = () => {
    const wide = !!mq?.matches;
    const focused = grid.contains(document.activeElement) ? document.activeElement : null;
    if (wide) mount(grid, h("div", { class: "st-col" }, c.acc, c.cfd, c.data, c.about), h("div", { class: "st-col" }, c.alerts, c.install));
    else mount(grid, c.acc, c.cfd, c.alerts, c.data, c.install, c.about);
    grid.classList.toggle("is-wide", wide);
    if (focused?.isConnected && document.activeElement !== focused) focused.focus({ preventScroll: true });
  };
  arrange();
  mq?.addEventListener?.("change", arrange, { signal: ctx.signal });
  mount(container, pageHead("Setări", { sub: "Cont, risc, CFD-uri și levier, alerte și instalare pe telefon" }), grid);
  if (lateKbx) swapExec(lateKbx); // the file arrived while the page was being built
}

// ---- styles (the sub-accounts and the CFD card; E13 moves them into styles.css) --------------------------

function ensureExecStyles() {
  if (typeof document === "undefined" || document.getElementById("st-exec-styles")) return;
  document.head.append(h("style", { id: "st-exec-styles" }, EXEC_CSS));
}

const EXEC_CSS = `
/* sub-accounts: chips that wrap (the shared .chips row scrolls sideways and bleeds to the screen edge) */
.st-ccys { display: flex; flex-wrap: wrap; gap: 8px; }
.st-ccys .chip { min-height: 44px; padding: 0 14px; gap: 6px; font-size: 13px; }
.st-ccys .chip[aria-disabled="true"] { cursor: default; }
.st-ccy-note { font-size: 11px; font-weight: 600; color: var(--muted); }
.st-ccys .chip.on .st-ccy-note { color: var(--accent-text); }
/* the leverage segment while CFDs are off: dimmed, still focusable, explained by #st-lev-dis */
.st-o-cfd .seg[aria-disabled="true"] { opacity: .55; }
.st-o-cfd .seg[aria-disabled="true"] > button { cursor: not-allowed; }
@media (max-width: 899.98px) { .st-o-cfd .seg > button { min-height: 44px; } }
/* the sheet: five points to tick, then a button that is inactive until all are ticked */
.st-cfd-checks { display: flex; flex-direction: column; margin: 8px 0 4px; }
.st-cfd-check { display: flex; align-items: flex-start; gap: 12px; min-height: 44px; padding: 10px 0; color: var(--text); font-size: 14px; line-height: 1.45; cursor: pointer; }
.st-cfd-check + .st-cfd-check { border-top: 1px solid var(--border); }
.st-cfd-check > input { flex: none; width: 22px; height: 22px; margin: 1px 0 0; accent-color: var(--accent); }
.sheet .btn.st-cfd-ok[aria-disabled="true"] { pointer-events: auto; } /* a tap on it moves the focus to the first point left */
`;
