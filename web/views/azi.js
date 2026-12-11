// Azi (#/azi, home): what to do today. Planul zilei (today's pending orders, first), market
// mood, a short to-do summary, market tiles, radar changes, today's buy ideas with plan and
// size, the owner's positions with their advice, what to avoid and today's calendar.
// Phone/tablet: one column in the order of the spec; from 1100px: a main column (Planul zilei,
// to-do, ideas, positions, avoid) and a side column (mood, markets, radar, calendar). The DOM
// is built in the on-screen order of the current width (arrange).
//
// selfManaged: store changes redraw the view in place (scroll and focus kept), the app never
// re-renders it for them. live: the app re-renders it in place when new radar data arrives;
// focusable elements carry a data-key so focus survives that.
import { h, mount } from "../lib/dom.js";
import * as api from "../lib/api.js";
import { href, hrefQ } from "../lib/router.js";
import { icon } from "../lib/icons.js";
import {
  num, price, pct, plural, dateRo, dayTimeRo, timeRo, shortDate, ago, isStale, moodTone, verdictName,
  confName, toMs, tone as toneOf,
} from "../lib/format.js";
import { badge, conf, scoreRing, spark, chg, symIcon, chip, dot, pageHead, sectionHead, card, banner, empty, toast } from "../lib/ui.js";
import { isoDateRo, qtyText } from "../lib/positions.js";
import * as tips from "../lib/tips.js";
import {
  ensureStyles, kbUi, kbExec, onStore, instsNow, pending, loadInsts, posInfo, byUrgency, actionBadge, plMoney, px, staleText,
  openPositionSheet, captureFocus, restoreFocus, focusEl, h2Title, positionLive, liveQuotes,
} from "./pozitii.js";
import { liveSlot, quoteOf, fillLiveStatus } from "../lib/live.js";
import { planStatus, statusOpts } from "../lib/planstatus.js";
import { dayPlanCard, watchDayPlan } from "../lib/dayplan.js";

export const selfManaged = true;
export const live = true;

const ONB_KEY = "trader.onboarding.done";
const MAX_WATCH = 30;
const WIDE = "(min-width: 1100px)";
const FLAG_SHORT = {
  earnings: "Rezultate financiare în curând", macro: "Eveniment economic", volatil: "Volatil", news: "Știri negative",
  illiquid: "Lichiditate mică", rr: "Aproape de rezistență", not_tradable: "Doar context",
};
const AVOID_FLAGS = ["earnings", "news"];
const AVOID_FALLBACK = {
  earnings: "Rezultate financiare în curând: prețul poate sări mult, chiar peste stop.",
  news: "Știri negative recente: citește-le înainte să decizi.",
};
const SEVERITY = {
  urgent: { tone: "down", label: "URGENT" },
  important: { tone: "warn", label: "IMPORTANT" },
  info: { tone: "accent", label: null },
};
const LEVELS = [["LINIȘTE", "up", "Liniște"], ["PRUDENȚĂ", "warn", "Prudență"], ["PERICOL", "down", "Pericol"]];

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const lsGet = (k) => { try { return globalThis.localStorage?.getItem(k) ?? null; } catch { return null; } };
const lsSet = (k, v) => { try { globalThis.localStorage?.setItem(k, v); } catch { /* private mode */ } };
const reduceMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
/** Instruments marked tradable: false (indices, VIX, …) are shown for context only. */
const isTradable = (latest, t) => t?.tr !== false && api.findInstrument(latest, t?.s)?.tr !== false;

/** "A", "A și B", "A, B și C". */
function listRo(items) {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} și ${items[items.length - 1]}`;
}

function scrollToId(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "start" });
  const title = el.querySelector("h2");
  if (title) {
    title.setAttribute("tabindex", "-1");
    title.focus({ preventScroll: true });
  }
}

/** The live mood when it is newer than the daily analysis (M3), else the daily one. */
function pickMood(latest, live) {
  const lm = live?.mood;
  if (lm?.level && toMs(lm.t) != null && toMs(lm.t) > (toMs(latest.generated_at) ?? 0)) return lm;
  return latest.mood?.level ? latest.mood : null;
}

const skRow = (key) => h("div", { class: "row", "data-key": key, tabindex: key ? "-1" : null },
  h("span", { class: "sr-only" }, "Se încarcă poziția"),
  h("div", { class: "skeleton sk-circle", style: { width: "36px", height: "36px" }, "aria-hidden": "true" }),
  h("div", { class: "row-main stack gap-8", "aria-hidden": "true" },
    h("div", { class: "skeleton sk-line", style: { width: "40%" } }),
    h("div", { class: "skeleton sk-line", style: { width: "70%" } })));

// ---- header & onboarding ------------------------------------------------------------------

/**
 * What the refresh button does: reloads the analysis and the radar (ctx.reloadData) and asks for Planul zilei again
 * (plan.refresh(true), which is api.getDayPlan(true)), both at once; the card redraws itself when the plan changed.
 * Resolves with what is new: {analysis, live, plan}.
 */
export async function refreshAzi(ctx, plan) {
  const before = ctx.latest?.generated_at;
  const liveBefore = ctx.live?.updated_at ?? null;
  const [, planChanged] = await Promise.all([ctx.reloadData(), plan.refresh(true)]);
  return {
    analysis: ctx.latest?.generated_at !== before,
    live: (ctx.live?.updated_at ?? null) !== liveBefore,
    plan: planChanged,
  };
}

function header(ctx, redraw, plan) {
  const latest = ctx.latest;
  const live = ctx.live;
  const now = Date.now();
  const parts = [`Analiza zilnică: ${dayTimeRo(latest.generated_at)}`];
  if (live?.updated_at) parts.push(`Radar: ${ago(live.updated_at, now)}`);
  let busy = false;
  // not disabled while busy: a disabled button would drop keyboard focus
  const btn = h("button", {
    class: "btn icon ghost azi-refresh", type: "button", "data-key": "azi-refresh",
    title: "Verifică dacă au apărut date noi", "aria-label": "Verifică dacă au apărut date noi",
    onClick: async () => {
      if (busy) return;
      busy = true;
      btn.setAttribute("aria-busy", "true");
      btn.classList.add("spin");
      let news;
      try {
        news = await refreshAzi(ctx, plan);
      } finally {
        busy = false;
        btn.removeAttribute("aria-busy");
        btn.classList.remove("spin");
      }
      // a new analysis (or new radar data, live view) re-renders the view (app.js); a new plan has redrawn the card already
      if (ctx.signal.aborted || news.analysis) return;
      if (news.live) return redraw();
      if (api.isOffline()) toast("Ești offline: vezi datele salvate.", { kind: "err" });
      else toast(news.plan ? "Planul zilei s-a actualizat." : "Datele sunt la zi.", { kind: "ok" });
    },
  }, icon("refresh"));
  return pageHead("Ce să faci azi", {
    sub: [
      h("span", { class: "azi-date" }, cap(dateRo(now))),
      h("span", { class: "azi-fresh" }, dot(isStale(latest.generated_at, now) ? "warn" : "up"), parts.join(" · ")),
    ],
    actions: btn,
  });
}

function onboarding(ui) {
  const steps = Array.isArray(ui.onboarding) ? ui.onboarding.filter((s) => typeof s === "string") : [];
  if (!steps.length || lsGet(ONB_KEY) === "1") return null;
  const close = () => {
    lsSet(ONB_KEY, "1");
    el.remove();
    document.getElementById("view")?.focus({ preventScroll: true });
  };
  const el = card({
    cls: "azi-onb", tone: "accent", icon: "help", title: "Bun venit! Așa folosești TRADER",
    sub: "Câțiva pași simpli, o dată pe zi.",
    action: h("button", { class: "btn icon ghost", type: "button", "aria-label": "Închide ghidul", onClick: close }, icon("close")),
  },
  h("ol", { class: "azi-steps", style: { "--rows": Math.ceil(steps.length / 2) } }, steps.map((s) => h("li", null, s))),
  h("div", { class: "btn-row mt-16" },
    h("button", { class: "btn primary", type: "button", onClick: close }, "Am înțeles"),
    h("a", { class: "btn ghost", href: href("invata") }, "Învață mai mult", icon("chevron-right"))));
  return el;
}

// ---- mood -----------------------------------------------------------------------------------

function moodCard(mood, ui) {
  if (!mood) {
    return card({ cls: "azi-o-mood", title: "Starea pieței", icon: "activity" },
      h("p", { class: "muted" }, "Starea pieței nu e disponibilă în analiza de azi."));
  }
  const t = moodTone(mood.level);
  const drivers = Array.isArray(mood.drivers) ? mood.drivers.filter((d) => typeof d === "string") : [];
  const explain = ui.moods?.[mood.level];
  return card({ cls: "azi-mood azi-o-mood", tone: t },
    h("div", { class: "azi-mood-top" },
      h("h2", { class: "azi-mood-h" },
        h("span", { class: "eyebrow" }, "Starea pieței azi"), " ",
        h("span", { class: ["azi-mood-level", `is-${t}`] }, mood.level)),
      h("span", { class: ["azi-mood-ic", `is-${t}`] }, icon(t === "up" ? "check" : "warning", { size: 22 }))),
    h("div", { class: "azi-meter", role: "img", "aria-label": `Scara: liniște, prudență, pericol. Azi: ${String(mood.level).toLowerCase()}.` },
      LEVELS.map(([k, tn, label]) => h("div", { class: ["azi-meter-seg", `is-${tn}`, k === mood.level && "on"] }, h("i"), h("span", null, label)))),
    mood.text_ro ? h("p", { class: "azi-mood-text" }, mood.text_ro) : null,
    drivers.length ? h("div", { class: "cluster azi-drivers" }, drivers.map((d) => chip(d))) : null,
    explain ? h("p", { class: "azi-mood-help" }, explain) : null);
}

// ---- "Pe scurt": today's to-do --------------------------------------------------------------

function todo({ key, ic, tone, title, text, href: link, onClick, busy = false }) {
  const kids = [
    h("span", { class: ["azi-todo-ic", `is-${tone}`] }, icon(ic, { size: 18 })),
    h("span", { class: "azi-todo-text" },
      h("span", { class: "azi-todo-title" }, title),
      busy ? h("span", { class: "skeleton sk-line azi-todo-sk" }, h("span", { class: "sr-only" }, "Se încarcă")) : h("span", { class: "azi-todo-desc" }, text)),
    link || onClick ? icon("chevron-right", { cls: "row-chev" }) : null,
  ];
  if (link) return h("a", { class: "azi-todo", href: link, "data-key": key }, kids);
  if (onClick) return h("button", { class: "azi-todo", type: "button", "data-key": key, onClick }, kids);
  return h("div", { class: "azi-todo" }, kids);
}

// "Nimic de făcut …" for positions that only keep their plan. all: every position is one of them.
function keepText(keep, all) {
  const syms = keep.map((x) => x.p.symbol);
  if (keep.length === 1) return `Nimic de făcut la ${syms[0]}: își urmează planul.`;
  if (!all) {
    return keep.length <= 4
      ? `Nimic de făcut la ${listRo(syms)}: își urmează planul.`
      : `Nimic de făcut la celelalte ${plural(keep.length, "poziție", "poziții")}: își urmează planul.`;
  }
  return keep.length === 2
    ? "Nimic de făcut: ambele poziții își urmează planul."
    : `Nimic de făcut: toate cele ${plural(keep.length, "poziție", "poziții")} își urmează planul.`;
}

// The positions line says the same as the cards: actions first, then old data, then no data.
function positionsTodo(ctx, infos, onSaved) {
  const n = ctx.state.positions.length;
  const base = { key: "todo-pos", ic: "pozitii", title: "Pozițiile tale" };
  if (!n) {
    return todo({
      ...base, tone: "muted", text: "Nu ai poziții înregistrate. Adaugă-le ca să primești sfaturi zilnice.",
      onClick: () => openPositionSheet(ctx, { onSaved }),
    });
  }
  if (infos.some((x) => x.loading)) return todo({ ...base, tone: "muted", busy: true, href: href("pozitii") });
  const syms = (xs) => xs.map((x) => x.p.symbol);
  const advised = infos.filter((x) => x.adv && !x.stale);
  const of = (a) => advised.filter((x) => x.adv.action === a);
  const exit = of("IEȘI");
  const take = of("IA PROFIT PARȚIAL");
  const move = of("MUTĂ STOP-UL");
  const keep = of("PĂSTREAZĂ");
  const stale = infos.filter((x) => x.stale);
  const none = infos.filter((x) => x.noData);
  const parts = [];
  if (exit.length) parts.push(`Ieși din ${listRo(syms(exit))}.`);
  if (take.length) parts.push(`Ia profit parțial din ${listRo(syms(take))}: vinde jumătate${take.length > 1 ? " din fiecare" : ""}.`);
  if (move.length) parts.push(`Mută stop-ul: ${listRo(move.map((x) => `${x.p.symbol} la ${px(x.adv.stopSuggested, x.cur, x.cls)}`))}.`);
  if (!parts.length && keep.length) parts.push(keepText(keep, keep.length === n));
  if (stale.length) parts.push(`Date vechi pentru ${listRo(syms(stale))}: sfatul poate fi depășit, verifică în XTB.`);
  if (none.length) parts.push(`Verifică ${listRo(syms(none))} direct în XTB: nu am date pentru ${none.length === 1 ? "el" : "ele"}.`);
  const tone = exit.length ? "down" : take.length ? "up" : move.length ? "accent" : stale.length || none.length ? "warn" : "up";
  return todo({ ...base, tone, text: parts.join(" "), href: href("pozitii") });
}

/**
 * An idea that is bought as it is at XTB: a real share or ETF (tips.vehicle kind „real”). Crypto (only a CFD at XTB) and BVB shares (none at XTB)
 * stay in the list for information, and their own card says to skip them, so „Pe scurt” neither counts them nor names one as the best.
 */
const isBuyable = (latest, t, tx) => isTradable(latest, t)
  && tips.vehicle(tips.fromTop(t, api.findInstrument(latest, t?.s)), tx.ctx, tx.kb).kind === "real";

function ideasTodo(latest, mood, tx) {
  const top = latest.top ?? [];
  const buyable = top.filter((t) => isBuyable(latest, t, tx));
  const level = mood?.level;
  let buy;
  if (level === "PERICOL") {
    buy = { tone: "down", text: "Piața e în PERICOL: mai bine nu deschizi poziții noi azi." };
  } else if (!buyable.length) {
    buy = {
      tone: "muted",
      text: top.length ? "Nicio idee de cumpărat direct azi: cele din listă sunt doar pentru context." : "Nicio idee nouă de cumpărare azi. Nu forța o intrare.",
    };
  } else {
    const best = buyable[0];
    buy = {
      tone: "up",
      text: `${plural(buyable.length, "idee", "idei")} de cumpărare, cu plan complet. Cea mai bună: ${best.s}${isNum(best.sc) ? ` (scor ${best.sc})` : ""}.`
        + (level === "PRUDENȚĂ" ? " Piața cere prudență: alege mai puține." : ""),
    };
  }
  return todo({ key: "todo-top", ic: "top", title: "Oportunități", ...buy, onClick: () => scrollToId("azi-top") });
}

/**
 * The card „Pe scurt”: the lines of what to do today, in the order of importance. The portfolio as a whole (spec §5.2: positions without a stop,
 * the open risk, the pace, a stale account amount) comes before „Oportunități” when it is a warning (orange or red), since opening new positions is
 * what it is about; any other tone keeps the order positions, ideas, portfolio. `tx` = {ctx: tips ctx, kb: tips.kbOf(execution)}.
 */
export function planCard(ctx, { infos, avoid, mood, calendar, onSaved, tx }) {
  const state = ctx.state;
  const ideas = ideasTodo(ctx.latest, mood, tx);
  const portfolio = tips.portfolioTodo(tx.ctx, tx.kb);
  const port = portfolio ? todo({ key: "todo-port", ic: "warning", tone: portfolio.tone, title: "Portofoliul tău", text: portfolio.text_ro }) : null;
  const warns = portfolio?.tone === "warn" || portfolio?.tone === "down";
  const lines = [positionsTodo(ctx, infos, onSaved), ...(warns ? [port, ideas] : [ideas, port])].filter(Boolean);

  // avoid
  if (state.positions.length || state.stars.length) {
    const base = { key: "todo-avoid", title: "De evitat" };
    if (!avoid) lines.push(todo({ ...base, ic: "warning", tone: "muted", busy: true }));
    else if (!avoid.length) lines.push(todo({ ...base, ic: "check", tone: "up", text: "Nimic de evitat printre pozițiile și instrumentele urmărite." }));
    else {
      const txt = avoid.map((a) => `${a.s} (${a.reasons.map((r) => r.short).join(", ")})`);
      lines.push(todo({ ...base, ic: "warning", tone: "warn", text: `Atenție la ${listRo(txt)}.`, onClick: () => scrollToId("azi-avoid") }));
    }
  }

  // calendar (live)
  if (calendar.length) {
    const first = calendar[0];
    lines.push(todo({
      key: "todo-cal", ic: "calendar", tone: "warn", title: "Calendar",
      text: `${plural(calendar.length, "anunț important", "anunțuri importante")} azi. Primul: ${first.name_ro || first.title} la ${timeRo(first.t)}.`,
      onClick: () => scrollToId("azi-cal"),
    }));
  }

  return card({ cls: "azi-plan azi-o-plan", title: "Pe scurt", icon: "check", sub: "Ce ai de făcut azi, în ordinea importanței" },
    h("div", { class: "azi-todos" }, lines));
}

// ---- markets ------------------------------------------------------------------------------------

function marketsSection(latest) {
  const mk = (latest.markets ?? []).filter((m) => m && m.s);
  if (!mk.length) return null;
  return h("section", { class: "section azi-o-mkts", "aria-labelledby": "azi-mkts-h" },
    h("div", { class: "section-head" }, h("h2", { class: "section-title", id: "azi-mkts-h" }, "Piețele")),
    h("div", { class: "hscroll azi-mkts" }, mk.map((m) => {
      const c = api.findInstrument(latest, m.s)?.c;
      return h("a", {
        class: "tile azi-mkt", href: href("i", m.s), "data-key": `mkt-${m.s}`,
        "aria-label": `${m.n}: ${price(m.l, c)}, ${pct(m.ch)} azi`,
      },
      h("span", { class: "tile-name" }, m.n),
      h("span", { class: "tile-value" }, price(m.l, c)),
      h("span", { class: "spread azi-mkt-foot" }, chg(m.ch), spark(m.sp, { width: 56, height: 22, area: false })));
    })));
}

// ---- radar ---------------------------------------------------------------------------------------

function eventTime(t) {
  const ms = toMs(t);
  if (ms == null) return "";
  return isoDateRo(ms) === isoDateRo() ? timeRo(ms) : `${shortDate(ms)}, ${timeRo(ms)}`;
}

function changedSection(live) {
  const head = sectionHead("Ce s-a schimbat", { sub: live ? "Ultimele semnale ale radarului de 15 minute" : null });
  const wrap = (...kids) => h("section", { class: "section azi-o-changed", id: "azi-changed" }, head, kids);
  const off = (ic, text) => card({ cls: "azi-off" },
    h("div", { class: "azi-off-row" }, h("span", { class: "azi-off-ic" }, icon(ic, { size: 18 })), h("p", null, text)));
  if (!live) return wrap(off("zap", "Radarul de 15 minute pornește după publicarea online. Până atunci vezi analiza zilnică."));
  const events = (Array.isArray(live.radar) ? live.radar : [])
    .filter((e) => e && typeof e.title_ro === "string")
    .sort((a, b) => (toMs(b.t) ?? 0) - (toMs(a.t) ?? 0))
    .slice(0, 20);
  if (!events.length) return wrap(off("check", "Nimic nou de la ultima analiză. Radarul verifică piața la fiecare 15 minute."));
  return wrap(h("div", { class: "list azi-events" }, events.map((e, i) => {
    const sev = SEVERITY[e.severity] ?? SEVERITY.info;
    // in-app links only ("#/i/NVDA"); anything else is rendered as plain text
    const link = typeof e.link === "string" && /^#\/[\w%./=?&-]*$/.test(e.link) ? e.link : null;
    return h(link ? "a" : "div", { class: ["row", "azi-ev", `is-${sev.tone}`], href: link, "data-key": link ? `ev-${e.id ?? i}` : null },
      h("span", { class: "azi-ev-time num" }, eventTime(e.t)),
      h("span", { class: "row-main" },
        h("span", { class: "azi-ev-title" }, sev.label ? h("span", { class: ["badge", sev.tone] }, sev.label) : null, e.title_ro),
        e.text_ro ? h("span", { class: "row-sub azi-wrap" }, e.text_ro) : null),
      link ? icon("chevron-right", { cls: "row-chev" }) : null);
  })));
}

// ---- buy ideas ------------------------------------------------------------------------------------

function planCell(label, value, { sub, tone } = {}) {
  return h("div", { class: "azi-cell" },
    h("span", { class: "azi-cell-label" }, label),
    h("span", { class: ["azi-cell-value", "num", tone] }, value),
    sub ? h("span", { class: "azi-cell-sub num" }, sub) : null);
}

// The size line of an idea (spec §5.2): the one recommended quantity of tips.sizeLineData, never a "Cumperi" for crypto, BVB or an
// instrument that is only context; in PERICOL the size comes after "Azi mai bine aștepți". `tx` = {ctx: tips ctx, kb: tips.kbOf(execution)}.
function sizeLine(t, tx) {
  const d = tips.sizeLineData(t, api.findInstrument(tx.ctx.latest, t.s), tx.ctx, tx.kb);
  if (!d) return null;
  const quiet = d.verb === "context" || d.verb === "tiny" || d.verb === "nofree";
  return h("p", { class: ["azi-size", quiet && "muted", d.icon === "warning" && "is-warn"] },
    icon(d.icon, { size: 16 }),
    h("span", null, d.text_ro, d.note_ro ? h("span", { class: "muted" }, d.note_ro) : null));
}

// One tip line under the size (spec §5.2). Text only: the card is a link, so a link inside it would be a link in a link.
function tipLine(t, tx) {
  const tip = tips.ideaTip(t, api.findInstrument(tx.ctx.latest, t.s), tx.ctx, tx.kb);
  if (!tip) return null;
  const strong = tip.severity !== "info";
  return h("p", { class: ["azi-tip", strong && "is-warn"], "data-tip": tip.id },
    icon(strong ? "warning" : "info", { size: 16 }), h("span", null, tip.text_ro));
}

/**
 * The live line of a buy idea (M3 T10a): the live price against the plan; for an idea the owner already holds,
 * against the position (the advice rules). An instrument that is only for context gets the price, no status.
 */
function ideaLive(t, ctx) {
  return liveSlot(t.s, (el) => {
    const quote = quoteOf(t.s);
    const pos = ctx.state.positions.find((p) => p.symbol === t.s) ?? null;
    const inst = pos ? instsNow([t.s], ctx.latest?.generated_at ?? null).get(t.s) ?? null : null;
    const opts = inst ? statusOpts(inst) : { atr: isNum(t.ap) && isNum(t.l) ? (t.ap / 100) * t.l : null };
    const status = quote && (pos || isTradable(ctx.latest, t)) ? planStatus(t.plan, pos, quote.last, t.c, opts) : null;
    fillLiveStatus(el, { quote, status, cls: t.c, fmt: (x) => px(x, t.cur, t.c), subject: pos ? "Poziția ta" : "" });
  });
}

/** An idea card with its live line at the end (attached here: ideaCard belongs to the execution-tips tasks). */
function ideaWithLive(t, ctx, ui, tx) {
  const el = ideaCard(t, ctx, ui, tx);
  el.append(ideaLive(t, ctx));
  return el;
}

function ideaCard(t, ctx, ui, tx) {
  const plan = t.plan ?? {};
  const rel = (x) => (isNum(x) && isNum(plan.e) && plan.e > 0 ? pct((x / plan.e - 1) * 100) : null);
  const flags = (Array.isArray(t.flags) ? t.flags : []).filter((f) => Object.hasOwn(FLAG_SHORT, f));
  const confWord = confName(t.cf);
  const held = ctx.state.positions.some((p) => p.symbol === t.s);
  return h("a", { class: "card azi-idea", href: href("i", t.s), "data-key": `idea-${t.s}` },
    h("div", { class: "azi-idea-head" },
      symIcon(t.s, t.c),
      h("span", { class: "row-main" },
        h("span", { class: "row-title" }, h("span", null, t.s)),
        h("span", { class: "row-sub" }, t.n)),
      scoreRing(t.sc, t.v ?? "B", { size: 44 })),
    h("div", { class: "azi-idea-meta" },
      badge(t.v ?? "B"),
      confWord ? h("span", { class: "azi-idea-conf" }, conf(t.cf), `încredere ${confWord}`) : null,
      held ? chip("Ai deja poziție", { tone: "accent", icon: "pozitii" }) : null,
      flags.map((f) => chip(FLAG_SHORT[f], { tone: "warn", icon: "warning", title: ui.risk_flags?.[f] }))),
    t.hl ? h("p", { class: "azi-idea-hl" }, t.hl) : null,
    h("div", { class: "azi-cells" },
      planCell("Intrare", px(plan.e, t.cur, t.c), { sub: isNum(plan.ea) ? `sau ${price(plan.ea, t.c)}` : null }),
      planCell("Stop", px(plan.s, t.cur, t.c), { sub: rel(plan.s), tone: "down" }),
      planCell("Țintă 1", px(plan.t1, t.cur, t.c), { sub: rel(plan.t1), tone: "up" }),
      planCell("Risc/câștig", isNum(t.rr) ? `1:${num(t.rr, 1)}` : "—", { tone: "accent" })),
    sizeLine(t, tx),
    tipLine(t, tx));
}

function topSection(ctx, mood, ui, tx) {
  const latest = ctx.latest;
  const top = (latest.top ?? []).slice(0, 5);
  const danger = mood?.level === "PERICOL";
  const head = sectionHead("Oportunități azi", {
    sub: "Idei de cumpărare cu plan complet. Atinge una pentru grafic și motive.",
    href: latest.top?.length ? href("top") : null, actionLabel: "Vezi toate",
  });
  const warn = danger
    ? banner("warn", ui.moods?.PERICOL ?? "Cumpărările noi sunt riscante. Protejează pozițiile existente și ai răbdare.", { title: "Piața e în PERICOL." })
    : null;
  const body = top.length
    ? h("div", { class: "azi-ideas" }, top.map((t) => ideaWithLive(t, ctx, ui, tx)))
    : card({}, empty({
      icon: "top", title: "Nicio oportunitate azi",
      text: "Analiza n-a găsit idei de cumpărare cu un plan bun. Nu forța o intrare: revino după analiza de mâine seară.",
    }));
  return h("section", { class: "section azi-o-top", id: "azi-top" }, head, warn, body);
}

// ---- positions ------------------------------------------------------------------------------------

function posRow(x) {
  let sub = x.adv?.reason_ro ?? "Nu am date pentru acest instrument. Verifică poziția direct în XTB.";
  if (x.stale) sub = staleText(x);
  return h("a", { class: "row azi-posrow", href: hrefQ("pozitii", [], { p: x.p.id }), "data-key": `pos-${x.p.id}` },
    symIcon(x.p.symbol, x.cls),
    h("span", { class: "row-main" },
      h("span", { class: "row-title" }, h("span", null, x.p.symbol), actionBadge(x.adv?.action)),
      h("span", { class: ["row-sub", "azi-wrap", x.stale && "azi-reason"] }, x.stale ? icon("clock", { size: 14 }) : null, sub),
      positionLive(x, { compact: true })),
    h("span", { class: "row-end desktop-only azi-pos-px" },
      h("span", { class: "row-value" }, `acum ${px(x.last, x.cur, x.cls)}`),
      h("span", { class: "small muted num" }, `${qtyText(x.p.qty)} × ${px(x.p.entry, x.cur, x.cls)}`)),
    h("span", { class: "row-end" },
      h("span", { class: ["row-value", toneOf(x.plPct)] }, plMoney(x)),
      x.plPct != null ? chg(x.plPct) : null),
    icon("chevron-right", { cls: "row-chev" }));
}

function positionsSection(ctx, infos, onSaved) {
  const head = sectionHead("Pozițiile tale", {
    sub: "Profitul sau pierderea și ce faci azi cu fiecare",
    ...(infos.length ? { href: href("pozitii"), actionLabel: "Toate" } : {}),
  });
  let body;
  if (infos.length) body = h("div", { class: "list" }, infos.map((x) => (x.loading ? skRow(`pos-${x.p.id}`) : posRow(x))));
  else {
    body = card({}, empty({
      icon: "pozitii", title: "Nicio poziție încă",
      text: "Adaugă ce ai cumpărat la XTB. Primești zilnic un sfat pentru fiecare: păstrează, mută stop-ul, ia profit sau ieși.",
      action: { label: "Adaugă o poziție", onClick: () => openPositionSheet(ctx, { onSaved }) },
    }));
    body.querySelector(".empty .btn")?.setAttribute("data-key", "azi-add");
  }
  return h("section", { class: "section azi-o-pos", id: "azi-pos" }, head, body);
}

// ---- avoid ------------------------------------------------------------------------------------------

function avoidList(ctx, insts, ui) {
  const latest = ctx.latest;
  const state = ctx.state;
  const held = new Set(state.positions.map((p) => p.symbol));
  const out = [];
  for (const s of [...new Set([...held, ...state.stars])]) {
    const inst = insts.get(s) ?? null;
    const row = api.findInstrument(latest, s);
    const topRow = (latest.top ?? []).find((t) => t.s === s);
    const verdict = inst?.advice?.verdict ?? (row ? verdictName(row.v) : null);
    const confidence = inst?.advice?.confidence ?? confName(row?.cf);
    const reasons = [];
    if (verdict === "VINDE") {
      const c = confidence ? ` (încredere ${confidence})` : "";
      reasons.push({
        short: "analiza spune VINDE",
        text: held.has(s) ? `Analiza spune VINDE${c}. Urmează sfatul din „Pozițiile mele”.` : `Analiza spune VINDE${c}: nu o cumpăra acum.`,
      });
    }
    const flags = new Map();
    for (const f of Array.isArray(inst?.advice?.risk_flags) ? inst.advice.risk_flags : []) {
      if (f && AVOID_FLAGS.includes(f.code) && !flags.has(f.code)) flags.set(f.code, typeof f.text_ro === "string" ? f.text_ro : null);
    }
    for (const c of Array.isArray(topRow?.flags) ? topRow.flags : []) if (AVOID_FLAGS.includes(c) && !flags.has(c)) flags.set(c, null);
    for (const [code, text] of flags) {
      reasons.push({ short: FLAG_SHORT[code].toLowerCase(), text: text || AVOID_FALLBACK[code], help: ui.risk_flags?.[code] });
    }
    if (reasons.length) out.push({ s, row, inst, held: held.has(s), reasons });
  }
  return out;
}

function avoidSection(avoid) {
  if (!avoid?.length) return null;
  return h("section", { class: "section azi-o-avoid", id: "azi-avoid" },
    sectionHead("De evitat azi", { sub: "Dintre pozițiile tale și instrumentele urmărite" }),
    h("div", { class: "list" }, avoid.map((a) =>
      h("a", { class: "row azi-avoid", href: href("i", a.s), "data-key": `avoid-${a.s}` },
        symIcon(a.s, a.inst?.class ?? a.row?.c),
        h("span", { class: "row-main" },
          h("span", { class: "row-title" }, h("span", null, a.s),
            chip(a.held ? "Ai poziție" : "Urmărit", { tone: a.held ? "accent" : "ghost" })),
          a.reasons.map((r) => h("span", { class: "row-sub azi-wrap azi-reason", title: r.help ?? null }, icon("warning", { size: 14 }), r.text))),
        icon("chevron-right", { cls: "row-chev" })))));
}

// ---- calendar (live) ------------------------------------------------------------------------------

function todayCalendar(live) {
  const list = Array.isArray(live?.calendar) ? live.calendar : [];
  const today = isoDateRo();
  return list
    .filter((e) => e && (e.impact ?? 0) >= 2 && toMs(e.t) != null && isoDateRo(toMs(e.t)) === today)
    .sort((a, b) => toMs(a.t) - toMs(b.t));
}

// ForexFactory values ("-0.3%", "52.1") -> Romanian: decimal comma, minus sign U+2212.
const roValue = (v) => String(v).replace(/(\d)\.(\d)/g, "$1,$2").replace(/(^|[^\d])-(?=\d)/g, "$1−");

function calendarSection(items) {
  if (!items.length) return null;
  return h("section", { class: "section azi-o-cal", id: "azi-cal" },
    sectionHead("Calendar azi", { sub: "Anunțuri economice importante (ora României)", href: href("stiri"), actionLabel: "Tot calendarul" }),
    h("div", { class: "list" }, items.map((e) => {
      const imp = Math.max(1, Math.min(3, Math.round(e.impact)));
      const meta = [e.forecast ? `Prognoză ${roValue(e.forecast)}` : null, e.previous ? `Anterior ${roValue(e.previous)}` : null].filter(Boolean).join(" · ");
      return h("div", { class: "row azi-calrow" },
        h("span", { class: "azi-ev-time num" }, timeRo(e.t)),
        h("span", { class: "row-main" },
          h("span", { class: "azi-ev-title" },
            e.cur ? h("span", { class: "chip azi-cur" }, e.cur) : null,
            h("span", { class: ["azi-imp", imp === 3 && "hi"], role: "img", "aria-label": imp === 3 ? "Impact mare" : "Impact mediu" },
              h("span", { class: "on" }, "★".repeat(imp)), "★".repeat(3 - imp)),
            e.name_ro || e.title),
          meta ? h("span", { class: "row-sub" }, meta) : null));
    })));
}

// ---- page -------------------------------------------------------------------------------------------

/**
 * The sections in on-screen order. Planul zilei comes first in both layouts: one column on phone and tablet; from
 * 1100px a main column (it, the to-do, ideas, positions, avoid) and a side column.
 */
export function arrange(s, wide) {
  return wide
    ? h("div", { class: "azi-grid" },
      h("div", { class: "azi-main" }, s.dayplan, s.plan, s.top, s.pos, s.avoid),
      h("div", { class: "azi-side" }, s.mood, s.mkts, s.changed, s.cal))
    : [s.dayplan, s.mood, s.plan, s.mkts, s.changed, s.top, s.pos, s.avoid, s.cal];
}

function page(ctx, { ui, kbx, insts, redraw, wide, onSaved, dayplan, plan }) {
  const latest = ctx.latest;
  // what the execution tips read: the owner state, the analysis, the live data, the files of the positions and starred symbols
  const tx = { ctx: tips.viewCtx(ctx, { heldInsts: insts }), kb: kbx };
  const live = ctx.live;
  const state = ctx.state;
  const mood = pickMood(latest, live);
  const infos = state.positions.map((p) => posInfo(p, latest, insts.get(p.symbol), state.settings)).sort(byUrgency);
  const avoid = pending(insts).length ? null : avoidList(ctx, insts, ui);
  const calendar = todayCalendar(live);
  const s = {
    // top-level cards get an h2 title (card() makes h3), so the heading order is valid
    dayplan: h2Title(dayPlanCard(dayplan)), // never throws: a plan it cannot show becomes its own short note
    mood: h2Title(moodCard(mood, ui)),
    plan: h2Title(planCard(ctx, { infos, avoid, mood, calendar, onSaved, tx })),
    mkts: marketsSection(latest),
    changed: changedSection(live),
    top: topSection(ctx, mood, ui, tx),
    pos: positionsSection(ctx, infos, onSaved),
    avoid: avoidSection(avoid),
    cal: calendarSection(calendar),
  };
  return [header(ctx, redraw, plan), h2Title(onboarding(ui)), arrange(s, wide)];
}

export async function render(container, route, ctx) {
  ensureStyles();
  const gen = ctx.latest.generated_at ?? null;
  // dayplan: undefined while Planul zilei loads (its card shows a placeholder), null when it cannot be loaded
  const view = { ui: {}, kbx: tips.kbOf({}), insts: new Map(), seq: 0, dayplan: api.lastDayPlan(), drawn: false };
  const mq = window.matchMedia?.(WIDE) ?? null;
  // after the sheet: the page may have been swapped by an app re-render meanwhile
  const root = () => (container.isConnected ? container : document.getElementById("view") ?? container);
  const onSaved = (pid) => focusEl(root().querySelector(`[data-key="pos-${CSS.escape(pid)}"]`));
  const draw = () => {
    const keep = captureFocus(container);
    mount(container, page(ctx, { ui: view.ui, kbx: view.kbx, insts: view.insts, redraw: draw, wide: !!mq?.matches, onSaved, dayplan: view.dayplan, plan }));
    restoreFocus(container, keep);
    view.drawn = true;
  };
  // Planul zilei: asked beside the page and never awaited (a slow or failed answer cannot hold the view back: the card says
  // so itself); a new answer redraws the page once it is on screen. The refresh button asks again (refreshAzi), and a plan
  // that is still missing is looked for once more a minute after its expected time (watchDayPlan).
  const plan = watchDayPlan({
    load: (force) => api.getDayPlan(force),
    onChange: (d) => {
      view.dayplan = d;
      if (view.drawn) draw();
    },
    signal: ctx.signal,
    initial: view.dayplan,
  });

  // live lines (M3 T10a): today's ideas and the owner's positions
  const live = liveQuotes(ctx, root);

  plan.refresh(false);

  async function sync() {
    const seq = ++view.seq;
    const state = ctx.state;
    live.update([...(ctx.latest.top ?? []).slice(0, 5).map((t) => t.s), ...state.positions.map((p) => p.symbol)]);
    const watch = [...new Set([...state.positions.map((p) => p.symbol), ...state.stars])].slice(0, MAX_WATCH);
    view.insts = instsNow(watch, gen);
    draw();
    if (!pending(view.insts).length) return;
    await loadInsts(watch, gen);
    if (ctx.signal.aborted || seq !== view.seq) return;
    view.insts = instsNow(watch, gen);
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
  mq?.addEventListener?.("change", draw, { signal: ctx.signal });
  onStore(ctx, sync);
  await sync();
}
