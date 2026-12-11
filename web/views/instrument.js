// Instrument view: #/i/<symbol>?tf=W|1m|5m|15m (1Z, the daily analysis, without tf; the live timeframes
// 1m/5m/15m poll /api/quote, M3 T10a). The app's main screen: the verdict at a glance, the
// chart, what the consultant says (reasons with their measured history), the trade plan with a
// position calculator, the actions (copy for Claude, add to my positions, watch), every signal,
// the price levels, figures/divergences and (from M3) news and events.
// Phone (< 900px): one column (consultant, plan, actions after the chart). 900-1279px: chart +
// details | right column. >= 1280px: quick list | chart + details | right column. The right column
// is sticky, scrolls on its own and shows the plan, the actions, then the consultant.
import { h, mount } from "../lib/dom.js";
import { icon } from "../lib/icons.js";
import * as api from "../lib/api.js";
import * as store from "../lib/store.js";
import { href, hrefQ, go } from "../lib/router.js";
import {
  num, pct, plural, shortDate, className, confName, verdictCode, verdictName, trendName, trendArrow, partsRo, toMs, money,
} from "../lib/format.js";
import { badge, conf, scoreRing, chg, symIcon, chip, dot, card, stat, banner, empty, seg, openSheet, toast } from "../lib/ui.js";
import { createInstrumentChart } from "../lib/chart.js";
import {
  convert, amountText, parseNum, unitOf, qtyDecimals, defaultStop, positionRecord,
} from "../lib/sizing.js";
import { buildPrompt, pricer, qtyText, stepText, boughtText, trimNum, nearestZones } from "../lib/claude.js";
import {
  isLiveTf, createLiveChart, rememberQuotes, quoteOf, watchQuotes, liveSlot, refreshLive, fillLiveStatus,
  ensureLiveStyles, XSTATION_NOTE, LIVE_DOWN, provisionalFor, provisionalText, PROV_SYNC_MS,
} from "../lib/live.js";
import { planStatus, statusOpts } from "../lib/planstatus.js";
import * as tips from "../lib/tips.js";
import { tipRow, tipGroup, textNodes } from "../lib/tiprow.js";
import { captureFocus, restoreFocus, loadInsts, instsNow, CFD_CLASSES } from "./pozitii.js";

// The view follows the store itself (stars, positions, settings: see watchStore), so the shell
// must not re-render it on store load or merge (that would rebuild the chart and lose the zoom).
export const selfManaged = true;

const FAMILY_ORDER = ["trend", "momentum", "volatility", "volume", "candles", "levels", "structure", "figures", "divergences"];
const FAMILY_RO = {
  trend: "Trend", momentum: "Momentum", volatility: "Volatilitate", volume: "Volum", candles: "Lumânări",
  levels: "Niveluri", structure: "Structură", figures: "Figuri", divergences: "Divergențe",
};
const LABEL_TONE = { credibil: "up", slab: "warn" };
const OVERLAYS = [
  ["ema", "Medii"], ["bb", "Bollinger"], ["ichimoku", "Ichimoku"], ["supertrend", "SuperTrend"],
  ["levels", "Niveluri"], ["fib", "Fibonacci"], ["figures", "Figuri"], ["markers", "Semnale"], ["plan", "Plan"],
];
const PANES = [["rsi", "RSI"], ["macd", "MACD"]];
// Overlays whose availability depends on the timeframe: key in chart.available().
const AVAIL_KEY = { ema: "ema", bb: "bb", ichimoku: "ich", supertrend: "st" };
const ALL_AVAILABLE = { ema: true, bb: true, ich: true, st: true };
const DEFAULT_FLAGS = {
  phone: {
    overlays: { ema: true, bb: false, ichimoku: false, supertrend: false, levels: true, fib: false, figures: true, markers: true, plan: true },
    panes: { rsi: false, macd: false },
  },
  desktop: {
    overlays: { ema: true, bb: false, ichimoku: false, supertrend: false, levels: true, fib: true, figures: true, markers: true, plan: true },
    panes: { rsi: true, macd: false },
  },
};
const FLAGS_KEY = "trader.chart.v1";
const PHONE_BARS = { D: 90, W: 78, "1m": 90, "5m": 90, "15m": 78 };
// The timeframe switch (M3 T10a): three live timeframes polled from /api/quote, then the daily analysis (default).
// A live answer holds the 400 most recent bars of Yahoo's range (1 day, 5 days, a month): on a market that trades
// around the clock 400 minutes are under 7 hours, so the titles promise the bars, and the range only as a limit.
const TF_OPTIONS = [
  { value: "1m", label: "1m", title: "1 minut: o lumânare pe minut, cele mai recente 400 (cel mult o zi)" },
  { value: "5m", label: "5m", title: "5 minute: o lumânare la 5 minute, cele mai recente 400 (cel mult 5 zile)" },
  { value: "15m", label: "15m", title: "15 minute: o lumânare la 15 minute, cele mai recente 400 (cel mult o lună)" },
  { value: "D", label: "1Z", title: "Zilnic: o lumânare pe zi, cu analiza zilnică" },
  { value: "W", label: "1S", title: "Săptămânal: o lumânare pe săptămână" },
];
const TF_NAME = { "1m": "de 1 minut", "5m": "de 5 minute", "15m": "de 15 minute", D: "zilnic", W: "săptămânal" };
const tfOf = (tf) => (TF_OPTIONS.some((o) => o.value === tf) ? tf : "D");
// Overlays of the daily analysis: shown on 1Z and 1S only.
const DAILY_ONLY = new Set(["levels", "fib", "figures", "markers", "plan"]);
const FAMILY_SHOW = 5;
const PHONE_MQ = "(max-width: 899.98px)";
const PSEUDO_EXCHANGES = new Set(["FX", "CRYPTO", "INDEX", "CCY"]);
const STALE_DAYS = 5;
const LIVE_SOON = "Disponibil după publicarea online (radar).";

const PRICE_WARN = 0.5; // an entry more than 50% away from the last price is probably a typo
const RISK_SAVE = { min: 0.25, max: 2 }; // risk % that can be saved in the settings
const NOT_DIRECT = (name) => `Planul e doar pentru context. Cum ai putea urmări ${name} fără CFD vezi în cardul «Cum se tranzacționează la XTB».`;
const CALC_DEBOUNCE_MS = 150; // the execution card follows the calculator after this pause (spec §5.1)
const SIZED_KINDS = new Set(["real", "cfd_only", "none_at_broker"]); // the vehicle kinds that get a recommended quantity
const CSS_HREF = new URL("./instrument.css", import.meta.url).href;

const fin = (x) => typeof x === "number" && Number.isFinite(x);
const arr = (x) => (Array.isArray(x) ? x : []);
const isObjOf = (x) => (x != null && typeof x === "object" && !Array.isArray(x) ? x : {}); // a kb section, {} when it is missing
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// ---- stylesheet ------------------------------------------------------------------------------

// The view's styles live next to it (views/instrument.css) and load with the first render.
let cssReady = null;
function ensureStyles() {
  if (cssReady) return cssReady;
  cssReady = new Promise((resolve) => {
    if ([...document.querySelectorAll('link[rel="stylesheet"]')].some((l) => l.href === CSS_HREF)) {
      resolve();
      return;
    }
    const link = h("link", { rel: "stylesheet", href: CSS_HREF });
    link.addEventListener("load", () => resolve(), { once: true });
    link.addEventListener("error", () => {
      link.remove();
      cssReady = null; // try again on the next render
      resolve();
    }, { once: true });
    document.head.append(link);
  });
  return cssReady;
}

// ---- small formatting helpers -------------------------------------------------------------

/** Prices of this instrument: format.price for the class, currency sign as in the rest of the app. */
function uiPricer(inst) {
  const base = pricer(inst);
  const cur = inst.currency;
  const plain = inst.class === "forex" || inst.class === "index";
  const money = (x) => {
    if (!fin(x)) return "—";
    const s = base.p(Math.abs(x));
    const sign = x < 0 ? "−" : "";
    if (plain) return sign + s;
    switch (cur) {
      case "USD": return `${sign}$${s}`;
      case "EUR": return `${sign}${s} €`;
      case "RON": return `${sign}${s} lei`;
      case "GBP": return `${sign}£${s}`;
      case "GBp":
      case "GBX": return `${sign}${s} GBp`;
      default: return cur ? `${sign}${s} ${cur}` : sign + s;
    }
  };
  return { ...base, money };
}

/** Validation stats as percentages: {win, base, edge, n, label}. Engine values are fractions. */
function statPct(st) {
  if (!st || typeof st !== "object") return { win: null, base: null, edge: null, n: null, label: null };
  const scale = st.win_raw > 1 || st.base > 1 ? 1 : 100;
  const v = (x) => (fin(x) ? x * scale : null);
  return { win: v(st.win_raw ?? st.win), base: v(st.base), edge: v(st.edge), n: fin(st.n) ? st.n : null, label: st.label || null };
}

/** Edge in percentage points: "+11,4 pp", "−2,0 pp". */
function ppText(x) {
  const r = Math.round(x * 10) / 10;
  if (r === 0) return "0,0 pp";
  return `${r > 0 ? "+" : "−"}${num(Math.abs(r), 1)} pp`;
}

/** The edge as a small colored pill (wraps as one piece). */
function ppPill(x) {
  const t = x > 0.05 ? "up" : x < -0.05 ? "down" : "flat";
  return h("span", { class: ["pp", t], title: "Avantajul față de o zi oarecare, în puncte procentuale" }, ppText(x));
}

const dirOf = (x) => (x > 0 ? 1 : x < 0 ? -1 : 0);
const toneOf = (d) => (d > 0 ? "up" : d < 0 ? "down" : "flat");

function lastBarTime(inst, row) {
  const t = arr(inst?.bars?.t);
  for (let i = t.length - 1; i >= 0; i--) if (fin(t[i])) return t[i];
  return row?.d ?? null;
}

function todayIso() {
  const p = partsRo(Date.now());
  return `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`;
}

// ---- chart toggles (persisted per layout) -------------------------------------------------------

function readAll() {
  try {
    const v = JSON.parse(globalThis.localStorage?.getItem(FLAGS_KEY) || "null");
    return v && typeof v === "object" && !Array.isArray(v) ? v : {};
  } catch {
    return {};
  }
}

function loadFlags(layout) {
  const def = DEFAULT_FLAGS[layout];
  const saved = readAll()[layout];
  const pick = (defs, src) => Object.fromEntries(Object.keys(defs).map((k) => [k, typeof src?.[k] === "boolean" ? src[k] : defs[k]]));
  return { overlays: pick(def.overlays, saved?.overlays), panes: pick(def.panes, saved?.panes) };
}

function saveFlags(layout, flags) {
  try {
    const all = readAll();
    all[layout] = flags;
    globalThis.localStorage?.setItem(FLAGS_KEY, JSON.stringify(all));
  } catch { /* private mode or full storage: the toggles just won't be remembered */ }
}

// ---- live layer (M3) ----------------------------------------------------------------------------

function liveNews(live, symbol) {
  return arr(live?.news).filter((n) => arr(n?.symbols).includes(symbol)).slice(0, 6);
}

function liveEvents(live, inst) {
  const base = unitOf(inst.currency).base;
  const when = { bmo: " (înainte de deschidere)", amc: " (după închidere)" };
  const earnings = arr(live?.earnings).filter((e) => e?.symbol === inst.symbol)
    .map((e) => ({ date: e.date, name_ro: `Rezultate financiare${when[e.time] ?? ""}` }));
  const macro = arr(live?.calendar).filter((e) => e?.cur === base && e?.impact >= 2);
  return [...earnings, ...macro].slice(0, 6);
}

// ---- shared bits ----------------------------------------------------------------------------------

function labelChip(label, ui) {
  if (!label) return null;
  return chip(label, { tone: LABEL_TONE[label], title: ui.labels?.[label] });
}

function dirMark(d, { title } = {}) {
  const t = d > 0 ? "spre creștere" : d < 0 ? "spre scădere" : "neutru";
  return h("span", { class: ["dir-mark", toneOf(d)], role: "img", "aria-label": title ?? t, title: title ?? t }, d > 0 ? "↑" : d < 0 ? "↓" : "↔");
}

function starButton(v, { labelled = false } = {}) {
  const b = h("button", {
    class: ["btn", labelled ? "" : "icon ghost", "star"], type: "button",
    onClick: () => {
      const was = store.isStarred(v.symbol);
      // The state (and this view) updates at once; the save to the server follows.
      store.toggleStar(v.symbol).catch((e) => toast(`Nu am putut salva: ${e?.message || "eroare necunoscută"}.`, { kind: "err" }));
      toast(was ? "Nu mai urmărești instrumentul." : "Îl urmărești. Apare în lista „Urmărite”.", { kind: "ok" });
    },
  });
  const sync = () => {
    const on = store.isStarred(v.symbol);
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
    const text = on ? "Urmărit" : "Urmărește";
    if (labelled) mount(b, icon(on ? "star-filled" : "star"), text);
    else {
      mount(b, icon(on ? "star-filled" : "star"));
      b.setAttribute("aria-label", text);
      b.title = on ? "Nu mai urmări" : "Urmărește";
    }
  };
  sync();
  v.syncers.push(sync);
  return b;
}

// ---- header ---------------------------------------------------------------------------------------

function verdictStrip(code, a, extra = null) {
  const c = code.toLowerCase();
  const confN = confName(a.confidence);
  const headline = code === "N" ? (a.headline_ro || "Date insuficiente pentru analiză") : a.headline_ro;
  return h("div", { class: ["inst-verdict", c] },
    scoreRing(a.score, code, { size: 52 }),
    h("div", { class: "inst-verdict-text" },
      h("div", { class: "inst-verdict-top" },
        badge(code, { lg: true }),
        code === "N" ? null : h("span", { class: "conf-wrap" }, conf(a.confidence), confN ? `Încredere ${confN}` : "Încredere necalculată")),
      headline ? h("p", { class: "inst-headline" }, headline) : null,
      extra));
}

/**
 * The provisional verdict under the confirmed one (live analysis, Level 3): "Acum, provizoriu: VINDE · scor 31 · se
 * confirmă la închidere". The radar writes it every 15 minutes for the symbols that trade (live.prov); it shows only
 * while its time is from the current session (provisionalFor), and is read again every minute and whenever the stored
 * state changes, so it appears and goes away on its own. The confirmed verdict above it stays the verdict.
 */
export function provisionalLine(v, { timers = globalThis } = {}) {
  const el = h("p", { class: "inst-prov", hidden: true });
  const sync = () => {
    const p = provisionalFor(v.ctx.live, v.symbol);
    el.hidden = !p;
    mount(el, p ? provisionalText(p) : "");
  };
  sync();
  v.syncers?.push(sync);
  const timer = timers.setInterval?.(sync, PROV_SYNC_MS);
  v.ctx.signal?.addEventListener?.("abort", () => timers.clearInterval?.(timer), { once: true });
  return el;
}

function headerView(v) {
  const { inst, a, P, code } = v;
  const lastT = v.lastT;
  const sep = () => h("span", { class: "sep", "aria-hidden": "true" }, "·");
  const exch = inst.exchange && !PSEUDO_EXCHANGES.has(String(inst.exchange).toUpperCase()) ? inst.exchange : null;
  const genMs = toMs(v.ctx.latest?.generated_at);
  const lastMs = toMs(lastT);
  const stale = genMs != null && lastMs != null && genMs - lastMs > STALE_DAYS * 86400_000;
  const back = h("button", {
    class: "btn icon ghost inst-back phone-only", type: "button", "aria-label": "Înapoi",
    onClick: () => { if (history.length > 1) history.back(); else location.hash = href("top"); },
  }, icon("chevron-left"));

  return h("header", { class: "inst-head" },
    h("div", { class: "inst-id" },
      back,
      symIcon(inst.symbol, inst.class),
      h("div", { class: "inst-id-text" },
        h("h1", { class: "inst-name" }, inst.name || inst.symbol),
        h("div", { class: "inst-meta" },
          h("span", { class: "inst-sym" }, inst.symbol),
          exch ? [sep(), h("span", null, exch)] : null,
          sep(),
          chip(className(inst.class)),
          inst.tradable === false ? chip("doar pentru context", { tone: "ghost", title: v.ui.risk_flags?.not_tradable }) : null)),
      starButton(v)),
    h("div", { class: "inst-quote" },
      h("span", { class: "inst-price num" }, P.money(inst.last)),
      fin(inst.chg_pct) ? chg(inst.chg_pct, { lg: true }) : null,
      h("span", { class: "inst-asof" },
        lastT != null ? `date din ${shortDate(lastT)}` : "",
        inst.currency === "GBp" ? " · prețuri în pence" : ""),
      stale ? chip("date vechi", { tone: "warn", icon: "clock", title: "Ultimul preț e mai vechi de câteva zile: instrumentul poate fi suspendat sau fără tranzacții." }) : null),
    verdictStrip(code, a, provisionalLine(v)));
}

// ---- chart card ----------------------------------------------------------------------------------

function chartCard(v) {
  const { inst } = v;
  const box = h("div", { class: "chart-box" });
  // the freshness label of the live timeframes, or "Prețul live nu e disponibil acum"
  const liveLine = h("div", { class: "chart-live", hidden: true, "aria-live": "polite" });
  const label = () => `Grafic ${TF_NAME[v.tf]} cu lumânări pentru ${inst.name || inst.symbol}`;
  const chips = new Map();

  // 1Z / 1S draw the daily analysis; 1m / 5m / 15m the live bars (liveChart), without the daily overlays.
  const showTf = () => {
    if (!v.chart) return;
    if (isLiveTf(v.tf)) v.live?.start(v.tf);
    else {
      v.live?.stop();
      v.chart.setData(inst, { tf: v.tf });
    }
    syncAvailability();
  };

  const tfSeg = seg(TF_OPTIONS.map(({ value, label: text }) => ({ value, label: text })), v.tf, (next) => {
    v.tf = tfOf(next);
    showTf();
    box.setAttribute("aria-label", label());
    go(hrefQ("i", [v.symbol], { tf: v.tf === "D" ? null : v.tf }), { silent: true });
    v.refreshList?.();
  }, { label: "Interval de timp" });
  tfSeg.querySelectorAll("button").forEach((b, i) => { b.title = TF_OPTIONS[i].title; b.setAttribute("aria-label", TF_OPTIONS[i].title); });

  const toggle = (group, key, text) => {
    const b = chip(text, {
      on: v.flags[group][key],
      onClick: () => {
        if (b.getAttribute("aria-disabled") === "true") {
          toast(`${text}: ${b.dataset.why || "disponibil doar pe graficul zilnic (1Z)"}.`);
          return;
        }
        const on = b.getAttribute("aria-pressed") !== "true";
        b.setAttribute("aria-pressed", String(on));
        b.classList.toggle("on", on);
        v.flags[group][key] = on;
        saveFlags(v.layout, v.flags);
        if (group === "overlays") v.chart?.setOverlays({ [key]: on });
        else v.chart?.setPanes({ [key]: on });
      },
    });
    chips.set(key, b);
    return b;
  };

  function syncAvailability() {
    const av = v.chart?.available?.() ?? ALL_AVAILABLE;
    const live = isLiveTf(v.tf);
    for (const [key, b] of chips) {
      let why = null;
      if (live && DAILY_ONLY.has(key)) why = "disponibil doar pe 1Z și 1S";
      else if (AVAIL_KEY[key] && av[AVAIL_KEY[key]] === false) why = "disponibil doar pe graficul zilnic (1Z)";
      if (why) {
        b.setAttribute("aria-disabled", "true");
        b.title = why[0].toUpperCase() + why.slice(1);
        b.dataset.why = why;
      } else {
        b.removeAttribute("aria-disabled");
        b.removeAttribute("title");
        delete b.dataset.why;
      }
    }
  }

  const reset = h("button", {
    class: "btn icon ghost sm chart-reset", type: "button", title: "Vederea inițială a graficului", "aria-label": "Vederea inițială a graficului",
    // live timeframes keep their bars: only the view goes back to the latest ones
    onClick: () => (isLiveTf(v.tf) ? v.chart?.resetView() : v.chart?.setData(inst, { tf: v.tf })),
  }, icon("refresh"));

  const bar = h("div", { class: "chart-bar", role: "toolbar", "aria-label": "Opțiuni grafic" },
    tfSeg,
    h("span", { class: "chart-sep", "aria-hidden": "true" }),
    OVERLAYS.map(([k, t]) => toggle("overlays", k, t)),
    h("span", { class: "chart-sep", "aria-hidden": "true" }),
    PANES.map(([k, t]) => toggle("panes", k, t)),
    reset);

  ensureLiveStyles();
  const el = h("section", { class: "card inst-chart", "aria-label": "Grafic" }, bar, liveLine, box, mtfStrip(inst.mtf));

  v.initChart = () => {
    if (!arr(inst.bars?.t).length) {
      box.classList.add("chart-empty");
      mount(box, empty({ icon: "candles", title: "Nu există prețuri pentru grafic", text: "Datele de preț lipsesc pentru acest instrument." }));
      return;
    }
    try {
      v.chart = createInstrumentChart(box, {
        overlays: { ...v.flags.overlays }, panes: { ...v.flags.panes },
        visibleBars: v.layout === "phone" ? PHONE_BARS : undefined,
      });
      v.live = liveChart(v, liveLine, syncAvailability);
      showTf();
      box.setAttribute("role", "img");
      box.setAttribute("aria-label", label());
    } catch (e) {
      console.error(e);
      v.chart = null;
      box.classList.add("chart-empty");
      mount(box, empty({ icon: "warning", title: "Graficul nu a putut fi afișat", text: "Restul analizei e mai jos. Reîncarcă pagina ca să încerci din nou." }));
    }
  };
  return el;
}

/**
 * The live timeframes of the chart (M3 T10a): createLiveChart (web/lib/live.js) drives the polling, Coinbase's feed
 * for crypto and the chart; this draws its label: „Se încarcă prețul live…”, how fresh the price is with the xStation
 * note, or „Prețul live nu e disponibil acum” (with „Reîncearcă” once polling stopped after three failures). Every
 * price also feeds the live status line. onBars() runs when the chart's bars change shape (the overlay chips follow).
 * -> {start(tf), stop(), retry()}
 */
function liveChart(v, line, onBars) {
  const ctl = createLiveChart({
    symbol: v.symbol, cls: v.inst.class,
    load: (tf) => api.getQuote(v.symbol, tf),
    draw: (tf, bars) => {
      v.chart?.setData(v.inst, { tf, bars });
      onBars?.();
    },
    update: (bars) => v.chart?.update(bars),
    tick: (price, t) => v.chart?.tick(price, t),
    onQuote: (q) => {
      rememberQuotes({ [v.symbol]: q });
      v.onQuote?.();
    },
    onView: (view) => showLive(line, view, () => ctl.retry()),
  });
  return ctl;
}

// The label's dot: green and pulsing for a real-time price, accent for a delayed one, still for the last price.
const LIVE_DOT = { live: ["dot", "live", "up"], delayed: ["dot", "live", "accent"], stale: ["dot"] };

function showLive(line, view, retry) {
  if (!view) {
    line.hidden = true;
    mount(line);
    return;
  }
  line.hidden = false;
  if (view.state === "loading") {
    mount(line, h("span", null, "Se încarcă prețul live…"));
  } else if (view.state === "down") {
    mount(line,
      h("span", { class: "chart-live-down" }, icon("warning", { size: 16 }), `${LIVE_DOWN}.`),
      view.gaveUp ? h("button", { class: "btn ghost sm", type: "button", onClick: retry }, icon("refresh"), "Reîncearcă") : null);
  } else {
    mount(line,
      h("span", { class: "chart-live-fresh" }, h("span", { class: LIVE_DOT[view.fresh.kind], "aria-hidden": "true" }), view.fresh.text),
      h("span", null, XSTATION_NOTE));
  }
}

const hasPlanOf = (v) => !!(v.a?.plan && fin(v.a.plan.entry));
const heldPosition = (v) => v.ctx.state.positions.find((p) => p.symbol === v.symbol) ?? null;

/**
 * The instrument page's live status line (M3 T10a): the live price against the buy plan, or against the owner's
 * position on this symbol. render() puts it under the plan card's title; without a plan (AȘTEAPTĂ, VINDE, FĂRĂ
 * ANALIZĂ) above the actions, where it shows only while the owner holds the symbol. An instrument that is only for
 * context gets the price without a status (its plan is no buy).
 */
export function planLive(v) {
  return liveSlot(v.symbol, (el) => {
    const pos = heldPosition(v);
    const plan = hasPlanOf(v) ? v.a.plan : null;
    const quote = plan || pos ? quoteOf(v.symbol) : null;
    const status = quote && (pos || v.inst.tradable !== false)
      ? planStatus(plan, pos, quote.last, v.inst.class, statusOpts(v.inst))
      : null;
    fillLiveStatus(el, { quote, status, cls: v.inst.class, fmt: (x) => v.P.money(x), subject: pos ? "Poziția ta" : "" });
  });
}

/**
 * Follow the page's symbol on /api/quotes (watchQuotes) while there is something to check its price against: the
 * buy plan, or a position the owner holds, also one added while the page is open. sync() again whenever the
 * positions change; it starts once. -> {sync(), stop()}
 */
export function followQuotes(v, { watch = watchQuotes } = {}) {
  let watcher = null;
  return {
    sync() {
      if (watcher || v.ctx.signal?.aborted || !(hasPlanOf(v) || heldPosition(v))) return;
      watcher = watch([v.symbol], { signal: v.ctx.signal, onUpdate: () => v.onQuote?.() });
    },
    stop: () => watcher?.stop(),
  };
}

function mtfStrip(mtf) {
  const item = (name, t) => h("span", { class: ["mtf-item", fin(t) ? toneOf(t) : "flat"] },
    h("span", { class: "mtf-tf" }, name),
    h("b", null, fin(t) ? `${trendArrow(t)} ${trendName(t)}` : "—"));
  const W = mtf?.W;
  const D = mtf?.D;
  const aligned = fin(W) && fin(D) && W !== 0 && W === D;
  return h("div", { class: "mtf", role: "group", "aria-label": "Trendul pe intervale de timp" },
    h("span", { class: "mtf-label" }, "Trend"),
    item("Săptămânal", W),
    h("span", { class: "sep", "aria-hidden": "true" }, "·"),
    item("Zilnic", D),
    aligned ? h("span", { class: "mtf-note" }, "aliniate") : fin(W) && fin(D) && W !== D ? h("span", { class: "mtf-note" }, "în dezacord") : null);
}

// ---- consultant ----------------------------------------------------------------------------------

function winBar(st, d) {
  const w = clamp(st.win, 0, 100);
  const b = clamp(st.base, 0, 100);
  const word = d < 0 ? "mai jos" : "mai sus";
  return h("div", { class: "wbar" },
    h("div", {
      class: "wbar-track", role: "img",
      "aria-label": `Prețul a fost ${word} în ${Math.round(w)}% din cazuri, față de ${Math.round(b)}% de obicei`,
    },
    h("i", { class: ["wbar-fill", d < 0 ? "down" : "up"], style: { width: `${w}%` } }),
    h("b", { class: "wbar-base", style: { left: `${b}%` }, title: `De obicei: ${Math.round(b)}%` })),
    h("span", { class: "wbar-text" }, h("strong", null, `${Math.round(w)}%`), `, de obicei ${Math.round(b)}%`),
    fin(st.edge) ? ppPill(st.edge) : null);
}

function reasonItem(r, v) {
  const st = statPct(r?.stats);
  const d = dirOf(r?.direction ?? 0);
  return h("li", { class: "rs-item" },
    h("div", { class: "rs-head" },
      dirMark(d),
      h("span", { class: "rs-label" }, r?.label_ro || "Semnal"),
      labelChip(st.label, v.ui)),
    r?.sentence ? h("p", { class: "rs-text" }, r.sentence) : null,
    st.win != null && st.base != null ? winBar(st, d) : null);
}

function reasonsBlock(title, list, kind, v) {
  const items = arr(list);
  return h("section", { class: ["rs", kind] },
    h("h4", { class: "rs-title" }, title, items.length ? h("span", { class: "rs-count" }, String(items.length)) : null),
    items.length
      ? h("ol", { class: "rs-list" }, items.map((r) => reasonItem(r, v)))
      : h("p", { class: "rs-none" }, kind === "for" ? "Niciun semnal puternic." : "Niciun semnal important împotrivă."));
}

// The line under a risk row that says what to do at XTB (spec §5.1): `actions` is instrumentTips().risk_actions, by flag code.
const riskAct = (text) => (text ? h("p", { class: "risk-act" }, textNodes(text)) : null);

function risksBlock(flags, ui, code, actions = {}) {
  const list = arr(flags).filter((f) => f && (f.text_ro || f.code));
  return h("section", { class: "rs risks" },
    h("h4", { class: "rs-title" }, "Riscuri", list.length ? h("span", { class: "rs-count warn" }, String(list.length)) : null),
    list.length
      ? h("ul", { class: "risk-list" }, list.map((f) => h("li", { class: "risk", "data-code": f.code ?? null },
        icon("warning", { size: 18 }),
        h("div", { class: "risk-text" },
          h("strong", null, f.text_ro || f.code),
          ui.risk_flags?.[f.code] ? h("p", { class: "risk-why" }, ui.risk_flags[f.code]) : null,
          riskAct(Object.hasOwn(actions, f.code) ? actions[f.code] : null)))))
      : h("p", { class: "rs-none" }, code === "N"
        ? "Riscurile nu au fost evaluate: nu există analiză pentru acest instrument."
        : "Niciun risc special semnalat."));
}

// The action lines follow the calculator and the owner's positions: set them again under the rows that are already on the page.
function syncRiskActions(root, actions) {
  for (const li of root?.querySelectorAll?.("li.risk[data-code]") ?? []) {
    li.querySelector(".risk-act")?.remove();
    const code = li.getAttribute("data-code");
    const line = riskAct(Object.hasOwn(actions ?? {}, code) ? actions[code] : null);
    if (line) li.querySelector(".risk-text")?.append(line);
  }
}

function howToRead(v) {
  const confN = confName(v.a.confidence);
  const confText = confN ? v.ui.confidence?.[confN] : null;
  return h("details", { class: "disclosure how" },
    h("summary", null, icon("help", { size: 18 }), "Cum citești statisticile"),
    h("div", { class: "how-body" },
      h("p", null, "Procentul spune de câte ori, în trecut, prețul a mers în direcția semnalului în următoarele 10 zile de tranzacționare. Linia albă din bară e procentul obișnuit, pentru o zi oarecare. Avantajul, în puncte procentuale (pp), e diferența dintre ele, calculată prudent când cazurile sunt puține."),
      h("dl", { class: "how-labels" }, ["credibil", "slab", "zgomot"].map((k) => [
        h("dt", null, labelChip(k, v.ui)),
        h("dd", null, v.ui.labels?.[k] ?? ""),
      ])),
      confText ? h("p", null, h("strong", null, `Încredere ${confN}: `), confText) : null));
}

function consultantCard(v) {
  const { a, code, ui } = v;
  const explain = ui.verdicts?.[verdictName(code)];
  const tone = code === "B" ? "up" : code === "S" ? "down" : undefined;
  const body = [];
  if (code === "S" && a.sell_note_ro) {
    body.push(h("div", { class: "sell-note" }, icon("warning", { size: 20 }),
      h("div", null, h("strong", null, "Ce faci acum"), h("p", null, a.sell_note_ro))));
  }
  if (explain) body.push(h("p", { class: "consult-explain" }, explain));
  if (code === "N") {
    body.push(h("p", { class: "note" }, h("strong", null, a.headline_ro || "Date insuficiente pentru analiză"), ". ",
      "Graficul și nivelurile de preț rămân utile ca să vezi unde se află prețul, dar nu există semnale verificate."));
  } else {
    body.push(reasonsBlock("De ce", a.reasons_for, "for", v));
    body.push(reasonsBlock("Împotrivă", a.reasons_against, "against", v));
  }
  body.push(risksBlock(a.risk_flags, ui, code, v.tips?.risk_actions));
  if (code !== "N") body.push(howToRead(v));
  const el = card({ title: "Ce spune consultantul", icon: "activity", tone, cls: "inst-consult" }, body);
  v.consultEl = el; // the execution card sets the action lines under its risk rows again (syncRiskActions)
  return el;
}

// ---- plan + calculator ---------------------------------------------------------------------------

const SUBTITLE = Object.freeze({
  real: "Vezi mai jos cum îl execuți la XTB",
  cfd_only: "La XTB e doar CFD: doar ca informație",
  none_at_broker: "Nu se poate la XTB: doar ca informație",
  context: "Doar pentru context: nu se cumpără direct",
});

/** The plan card's sub-line by the vehicle kind (tips.vehicle().kind) and the tradable flag (spec §5.1). */
export function planSubtitle(kind, tradable) {
  return tradable !== false && Object.hasOwn(SUBTITLE, kind) ? SUBTITLE[kind] : SUBTITLE.context;
}

// "jumătate, pentru că …": why the recommended quantity is half of the ideal one
function halfReason(size) {
  if (size.half === "pericol") return "jumătate, pentru că piața e în PERICOL";
  if (size.half === "corelatie") return `jumătate, pentru că seamănă cu ${size.half_sym}`;
  return `jumătate, pentru că raportul e ${fin(size.ed) && size.ed >= 0 ? tips.whenText(size.ed) : "în curând"}`;
}

/**
 * The calculator's lines for one recommended size (tips.recommendedSize, a quantity above 0), spec §5.1:
 * -> {main, secondary|null (why it is less than the ideal one), loss, banner|null (the ideal size does not fit the free cash)}.
 * The value shows the quote currency too when it differs from the account's. A theoretical size (crypto, BVB) never says "cumperi".
 */
export function calcText(size, instCcy, accCcy, cls) {
  const qty = `~${qtyText(size.qty, cls)}`;
  let main;
  if (size.reason === "crypto") main = `Mărime teoretică ${qty} (la XTB: doar CFD).`;
  else if (size.reason === "bvb") main = `Mărime teoretică ${qty} (nu se poate la XTB).`;
  else {
    const value = instCcy === accCcy || !fin(size.value_inst)
      ? amountText(size.value, accCcy)
      : `${amountText(size.value_inst, instCcy)} / ${amountText(size.value, accCcy)}`;
    main = `Cumperi ${qty} (≈ ${value}).`;
  }
  const ideal = `Ideal ar fi ~${qtyText(size.ideal_qty, cls)}`;
  let secondary = null;
  if (size.limited_by === "cash") secondary = `${ideal}; încap ~${qtyText(size.fit_qty, cls)} în banii liberi (${money(size.free, accCcy)}).`;
  else if (size.limited_by === "half") secondary = `${ideal}; ${halfReason(size)}.`;
  // the quantity is the screen's one number: it is fit_qty unless a halving makes it smaller
  const banner = size.fits || size.verb === "theoretical"
    ? null
    : `Nu încape toată mărimea ideală în banii tăi liberi (${money(size.free, accCcy)}): cumperi ${qty}. Nu e nevoie de levier: e în regulă să riști mai puțin.`;
  return { main, secondary, loss: `Dacă se atinge stop-ul pierzi ~${amountText(size.rec_loss, accCcy)}.`, banner };
}

/** Why there is no quantity to show (null when there is one): the risk buys less than a step, or the free cash (or half of it) does not. */
export function calcBlocked(size, cls) {
  const step = stepText(cls);
  if (!(size.ideal_qty > 0)) return `La riscul ales, cantitatea ar ieși sub ${step}, prea puțin ca să poți cumpăra. Nu mări riscul doar ca să intri; alege alt instrument.`;
  if (size.qty > 0) return null;
  return size.fit_qty > 0 ? `Jumătate din mărime ar ieși sub ${step}: prea puțin ca să intri acum.` : `Banii liberi nu ajung nici pentru ${step}: sari peste.`;
}

// A text with one figure in bold ("~1,34 acțiuni"): the text is data, so it is built as text nodes.
function emph(text, figure) {
  const at = text.indexOf(figure);
  return at < 0 ? text : [text.slice(0, at), h("strong", null, figure), text.slice(at + figure.length)];
}

function rrView(plan, P) {
  const e = plan.entry;
  const risk = fin(plan.stop) ? e - plan.stop : null;
  const r1 = fin(plan.t1) ? plan.t1 - e : null;
  const r2 = fin(plan.t2) && fin(plan.t1) ? plan.t2 - plan.t1 : null;
  if (!(risk > 0) || !(r1 > 0)) return null;
  const total = risk + r1 + (r2 > 0 ? r2 : 0);
  const w = (x) => `${(x / total) * 100}%`;
  const p = (x) => pct((x / e - 1) * 100);
  return h("div", { class: "rr" },
    h("div", { class: "rr-bar", "aria-hidden": "true" },
      h("i", { class: "rr-risk", style: { width: w(risk) }, title: `Risc: până la stop ${P.money(plan.stop)}` }),
      h("i", { class: "rr-t1", style: { width: w(r1) }, title: `Câștig până la ținta 1: ${P.money(plan.t1)}` }),
      r2 > 0 ? h("i", { class: "rr-t2", style: { width: w(r2) }, title: `Până la ținta 2: ${P.money(plan.t2)}` }) : null),
    h("p", { class: "rr-text" },
      "Riști ", h("strong", { class: "down" }, p(plan.stop).replace("−", "")),
      " ca să câștigi ", h("strong", { class: "up" }, p(plan.t1).replace("+", "")),
      r2 > 0 ? [" ", h("span", { class: "nw" }, "(ținta 1)"), " sau ", h("strong", { class: "up" }, p(plan.t2).replace("+", "")), " ", h("span", { class: "nw" }, "(ținta 2).")] : "."));
}

// The tips ctx of the view as the owner is now: his state, the account and the risk of the calculator (the values it works with, else the last
// valid ones) and the files of the other positions held. The calculator, the pre-fill of „Am cumpărat” and the card all build theirs here, so the
// recommended size (tips.recommendedSize) is one and the same wherever it is read.
const tipsCtx = (v, calc = { account: v.calc.account, risk: v.calc.risk }) => tips.viewCtx(v.ctx, { calc, heldInsts: v.heldInsts });

function calcResult(v, acc, risk) {
  const plan = v.a.plan;
  const settings = v.ctx.state.settings;
  const accCcy = settings.currency || "EUR";
  const instCcy = plan.currency || v.inst.currency;
  const rpu = fin(plan.risk_per_unit) ? plan.risk_per_unit : fin(plan.stop) ? plan.entry - plan.stop : null;
  const cls = v.inst.class;
  v.calc.size = null;
  if (!(rpu > 0) || !(plan.entry > 0)) return h("p", { class: "calc-hint" }, "Planul nu are un stop valid, așa că nu pot calcula mărimea.");
  if (!(acc > 0)) return h("p", { class: "calc-hint" }, "Scrie cât ai în cont ca să vezi cât să cumperi.");
  if (!(risk > 0 && risk <= 100)) return h("p", { class: "calc-hint" }, "Alege riscul pe tranzacție, de exemplu 1%.");
  // The one recommended quantity, as the steps and Azi show it: the ideal size, the free cash, a halving (tips.recommendedSize).
  const size = tips.recommendedSize(v.input, tipsCtx(v, { account: acc, risk }), v.kbx);
  // The inputs are valid at this point, so no result means a missing exchange rate.
  if (!size) return h("p", { class: "calc-hint" }, `Nu am cursul de schimb pentru ${unitOf(instCcy).base || "moneda instrumentului"}, așa că nu pot calcula mărimea.`);
  v.calc.size = { qty: size.qty };
  const tooMuch = risk > 2 ? h("p", { class: "note warn" }, "Peste 2% pe tranzacție e mult pentru un începător: câteva pierderi la rând pot scădea repede contul.") : null;
  const blocked = calcBlocked(size, cls);
  if (blocked) return [h("p", { class: "note warn" }, blocked), tooMuch];
  const t = calcText(size, instCcy, accCcy, cls);
  return [
    h("p", { class: "calc-main" }, emph(t.main, `~${qtyText(size.qty, cls)}`)),
    t.secondary ? h("p", { class: "calc-second" }, t.secondary) : null,
    h("p", { class: "calc-loss" }, emph(t.loss, `~${amountText(size.rec_loss, accCcy)}`)),
    t.banner ? banner("warn", t.banner) : null,
    tooMuch,
  ];
}

/**
 * The calculator „Cât să cumperi”. It works out the same recommended size as the card „Cum se tranzacționează la XTB”, so it follows the same
 * triggers: the owner's typing, the store (v.syncers) and the files of the held positions (v.redrawExec calls v.recalc before the card is drawn).
 * `v.calc.size` (the pre-fill of „Am cumpărat”) is the quantity it shows.
 */
export function calculator(v) {
  const s = v.ctx.state.settings;
  const accCcy = s.currency || "EUR";
  const suffix = { EUR: "€", RON: "lei", USD: "$" }[accCcy] ?? accCcy;
  const out = h("div", { class: "calc-out", "aria-live": "polite" });
  const accIn = h("input", {
    class: "input num", id: "calc-acc", inputmode: "decimal", autocomplete: "off", enterkeyhint: "done",
    "aria-describedby": "calc-help", value: trimNum(v.calc.account, 2),
  });
  const riskIn = h("input", {
    class: "input num", id: "calc-risk", inputmode: "decimal", autocomplete: "off", enterkeyhint: "done",
    "aria-describedby": "calc-help calc-save-hint", value: trimNum(v.calc.risk, 2),
  });
  const save = h("button", { class: "btn ghost sm calc-save", type: "button", hidden: true }, icon("check"), "Salvează în setări");
  const saveHint = h("p", { class: "help calc-save-hint", id: "calc-save-hint", hidden: true });

  const update = () => {
    const acc = parseNum(accIn.value);
    const risk = parseNum(riskIn.value);
    const accOk = acc != null && acc > 0;
    const riskOk = risk != null && risk > 0 && risk <= 100;
    accIn.setAttribute("aria-invalid", String(!accOk && accIn.value.trim() !== ""));
    riskIn.setAttribute("aria-invalid", String(!riskOk && riskIn.value.trim() !== ""));
    if (accOk) v.calc.account = acc;
    if (riskOk) v.calc.risk = risk;
    mount(out, calcResult(v, accOk ? acc : null, riskOk ? risk : null));
    // Saving is offered only for a risk the settings accept; any risk can still be tried here once.
    const cur = v.ctx.state.settings;
    const changed = accOk && riskOk && (acc !== cur.account || risk !== cur.risk_pct);
    const savable = riskOk && risk >= RISK_SAVE.min && risk <= RISK_SAVE.max;
    save.hidden = !(changed && savable);
    saveHint.hidden = !(changed && !savable);
    saveHint.textContent = changed && !savable ? "Ca să-l salvezi în setări, riscul trebuie să fie între 0,25% și 2%." : "";
  };
  save.addEventListener("click", () => {
    const { account, risk } = v.calc;
    save.hidden = true;
    store.update((d) => {
      d.settings.account = account;
      d.settings.risk_pct = risk;
    }).catch((e) => {
      save.hidden = false;
      toast(`Nu am putut salva în setări: ${e?.message || "eroare necunoscută"}.`, { kind: "err" });
    });
    toast(`Salvat în setări: cont ${trimNum(account, 2)} ${suffix}, risc ${trimNum(risk, 2)}%.`, { kind: "ok" });
  });
  const onInput = () => {
    update();
    notifyCalc(v);
  };
  accIn.addEventListener("input", onInput);
  riskIn.addEventListener("input", onInput);
  v.recalc = update;
  v.syncers.push(update);
  update();

  return h("section", { class: "calc", "aria-labelledby": "calc-title" },
    h("h4", { class: "calc-title", id: "calc-title" }, "Cât să cumperi"),
    h("div", { class: "calc-fields" },
      h("div", { class: "field" },
        h("label", { for: "calc-acc" }, "Contul tău"),
        h("div", { class: "input-group" }, accIn, h("span", { class: "input-suffix" }, suffix))),
      h("div", { class: "field" },
        h("label", { for: "calc-risk" }, "Risc pe tranzacție"),
        h("div", { class: "input-group" }, riskIn, h("span", { class: "input-suffix" }, "%")))),
    out,
    h("div", { class: "calc-foot" },
      h("p", { class: "help", id: "calc-help" }, "Valorile din setări, modificabile aici doar pentru acest calcul."),
      save,
      saveHint));
}

function planCard(v) {
  const { a, P } = v;
  const plan = a.plan;
  const e = plan.entry;
  const kind = tips.vehicle(v.input, tips.viewCtx(v.ctx), v.kbx).kind;
  // a quantity can be worked out for a real share or ETF, and for crypto and BVB as a theoretical one; the rest is context only
  const direct = v.inst.tradable !== false && SIZED_KINDS.has(kind);
  // at XTB crypto is only a CFD and BVB shares do not exist: the plan starts with that, as a warning
  const warnTitle = kind === "cfd_only" || kind === "none_at_broker" ? v.tips?.vehicle?.title_ro : null;
  const d = (x) => (fin(x) && fin(e) && e !== 0 ? pct((x / e - 1) * 100) : undefined);
  const notes = arr(plan.notes_ro).filter((n) => typeof n === "string" && n.trim());
  return card({
    title: "Planul de tranzacționare", icon: "target", cls: "inst-plan",
    sub: planSubtitle(kind, v.inst.tradable),
  },
    warnTitle ? banner("warn", warnTitle) : null,
    rrView(plan, P),
    h("div", { class: "stats boxed plan-stats" },
      stat("Intrare", P.money(e), {
        sub: fin(plan.entry_alt) ? ["sau la retestare: ", h("span", { class: "nw" }, P.money(plan.entry_alt))] : "la prețul de închidere",
      }),
      stat("Stop-loss", P.money(plan.stop), { tone: "down", sub: d(plan.stop) }),
      stat("Țintă 1", P.money(plan.t1), { tone: "up", sub: d(plan.t1) }),
      fin(plan.t2) ? stat("Țintă 2", P.money(plan.t2), { tone: "up", sub: d(plan.t2) }) : null,
      stat("Risc/câștig", fin(plan.rr1) ? `1:${num(plan.rr1, 1)}` : "—", {
        tone: "accent", sub: fin(plan.rr2) ? `1:${num(plan.rr2, 1)} la ținta 2` : "la ținta 1",
      })),
    notes.length ? h("ul", { class: "plan-notes" }, notes.map((n) => h("li", null, n))) : null,
    direct ? calculator(v) : h("p", { class: "note warn plan-context" }, NOT_DIRECT(v.inst.name || v.inst.symbol)));
}

// ---- how to trade it at XTB (spec §2.14, §5.1) ----------------------------------------------------------

const EXEC = Object.freeze({
  title: "Cum se tranzacționează la XTB",
  why: "De ce?",
  calc: "Calculul",
  more: "Mai multe sfaturi",
  unavailable: "Sfaturile de execuție nu s-au putut încărca acum. Reîncarcă pagina peste câteva minute.",
});
// the badge colour of the leverage answer's title: grey (info), orange (warn), red (strong: the one answer that is not a plain no)
const LEV_BADGE = Object.freeze({ info: "grey", warn: "warn", strong: "down" });

// The tips for the owner as he is now: settings, positions, the calculator's account and risk, the files of the other positions held.
function refreshTips(v) {
  v.tips = tips.instrumentTips(v.input, tipsCtx(v), v.kbx);
  return v.tips;
}

// The execution card follows the calculator: its lines depend on the account and the risk typed there (after a pause, not per key).
function notifyCalc(v) {
  clearTimeout(v.calcTimer);
  v.calcTimer = setTimeout(() => v.onCalc.forEach((fn) => fn()), CALC_DEBOUNCE_MS);
}

/**
 * The files of the other positions the owner holds (v.heldInsts, memoized per analysis by pozitii.js), for the correlation of this
 * idea with them: what is loaded already is used now, the rest is fetched without blocking, and the card is drawn again when it arrives.
 */
function syncHeldInsts(v) {
  const gen = v.ctx.latest?.generated_at ?? null;
  const symbols = [...new Set(v.ctx.state.positions.map((p) => p.symbol))].filter((s) => s !== v.symbol).sort();
  const key = symbols.join(",");
  v.heldInsts = instsNow(symbols, gen);
  if (key === v.heldKey) return;
  v.heldKey = key;
  if (!symbols.length) return;
  loadInsts(symbols, gen).then(() => {
    if (v.ctx.signal?.aborted || v.heldKey !== key) return;
    v.heldInsts = instsNow(symbols, gen);
    v.redrawExec?.();
  }).catch(() => {});
}

// A <details> whose open state survives the card's redraws (v.execOpen, by key). The key is on the summary: that is where the focus is.
function execDetails(v, key, label, ...body) {
  const el = h("details", { class: ["disclosure", "exec-details", key], open: v.execOpen.has(key) || null },
    h("summary", { "data-key": key }, label),
    h("div", { class: "exec-details-body" }, body));
  el.addEventListener("toggle", () => {
    if (el.open) v.execOpen.add(key);
    else v.execOpen.delete(key);
  });
  return el;
}

// One chip per proxy of an index or a commodity, with its verdict of today.
function proxyChips(veh) {
  const list = arr(veh.proxies);
  if (!list.length) return null;
  return h("div", { class: "exec-proxies" }, list.map((p) => h("a", {
    class: "chip exec-proxy", href: href("i", p.yahoo), "data-key": `proxy:${p.yahoo}`,
  }, p.yahoo, p.v ? badge(p.v) : null)));
}

// „De ce?”: the owner-side reasons (spec §3.7), with the checklist of the 15 conditions when CFDs are on.
function whyBlock(v, lev, L) {
  const w = lev.why;
  const W = isObjOf(L.why);
  const parts = [];
  const rows = arr(w.rows).filter((r) => r?.label_ro); // without the knowledge base the texts are empty: no empty rows
  if (w.kind === "fits") {
    for (const r of rows) {
      parts.push(h("p", { class: "exec-reason is-ok" }, icon("check", { size: 16 }), h("span", { class: "sr-only" }, W.fits_label_ro ?? "motiv"), h("span", null, textNodes(r.label_ro))));
    }
  } else {
    if (w.rest_ro) parts.push(h("p", null, textNodes(w.rest_ro)));
    if (rows.length) {
      parts.push(
        h("p", { class: "exec-sub" }, W.reasons_title_ro ?? "Motive să nu folosești levier:"),
        h("ul", { class: "exec-reasons" }, rows.map((r) => h("li", { "data-gate": r.id }, icon("info", { size: 16 }), h("span", null, textNodes(r.label_ro))))));
    }
    for (const t of arr(w.extra_ro).filter(Boolean)) parts.push(h("p", null, textNodes(t)));
  }
  if (arr(lev.checklist).length) {
    // neutral on purpose: a condition that is not met is information, not an error
    parts.push(
      h("p", { class: "exec-sub" }, W.checklist_title_ro ?? "Ce ar trebui să fie adevărat ca levierul să aibă sens"),
      h("ul", { class: "exec-checklist" }, lev.checklist.map((c) => h("li", { class: c.ok ? "is-met" : "is-unmet", "data-gate": c.id },
        icon(c.ok ? "check" : "close", { size: 16 }),
        h("span", { class: "sr-only" }, c.ok ? W.met_ro ?? "îndeplinit" : W.unmet_ro ?? "nu"),
        h("span", null, textNodes(c.cond_ro))))));
  }
  return parts.length ? execDetails(v, "exec-why", EXEC.why, parts) : null;
}

// The leverage answer (spec §3.5): its title as a badge in the answer's tone, the first sentence, then the disclosures.
function leverageBlock(v, lev) {
  const L = isObjOf(v.kbx.levier);
  const calc = arr(lev.calc_ro).filter(Boolean);
  const cfd = lev.cfd_ro;
  return h("div", { class: ["exec-lev", `is-${lev.tone}`], "data-answer": lev.answer },
    h("p", { class: "lev-line" },
      lev.title_ro ? h("span", { class: ["badge", "lev-title", LEV_BADGE[lev.tone] ?? "grey"] }, lev.title_ro) : null,
      lev.answer === "POATE" && L.poate_label_ro ? h("span", { class: "lev-label" }, L.poate_label_ro) : null,
      lev.title_ro ? " " : null,
      textNodes(lev.first_ro)),
    whyBlock(v, lev, L),
    calc.length ? execDetails(v, "exec-calc", EXEC.calc, h("ul", { class: "exec-lines" }, calc.map((line) => h("li", null, textNodes(line))))) : null,
    cfd ? execDetails(v, "exec-cfd", L.cfd_title_ro ?? "Dacă alegi totuși CFD-ul",
      arr(cfd.lines).map((t) => h("p", null, textNodes(t))),
      h("ol", { class: "exec-cfd-steps" }, arr(cfd.steps).map((t) => h("li", null, textNodes(t))))) : null);
}

// The five steps of a real buy and the note about the target alert (`seen`: the lessons the card already links, see tiprow.js).
function stepsBlock(v, steps, seen) {
  return h("div", { class: "exec-steps" },
    h("p", { class: "exec-steps-title" }, textNodes(steps.title_ro)),
    h("ol", { class: "exec-steps-list" }, arr(steps.steps_ro).map((s) => h("li", null, textNodes(s)))),
    steps.note ? tipRow(steps.note, v.kbx, { cls: "exec-note", seen }) : null);
}

// The rows of the card in the order of spec §2.14: the warnings first, the vehicle, the leverage answer, the short row, the steps, the
// portfolio row, two tips, and the rest behind „Mai multe sfaturi”. One Set of lessons for the whole card, new at every drawing and filled
// in this order (the array below is built left to right): each lesson has one „Lecția: …” link, on the first row that has it.
function execRows(v) {
  const r = v.tips;
  const kb = v.kbx;
  const warn = r.portfolio?.severity === "avertisment";
  const seen = new Set();
  const rows = [
    ...r.pinned.map((t) => tipRow(t, kb, { seen })),
    warn ? tipGroup(r.portfolio, kb, { seen }) : null,
    r.vehicle ? tipRow(r.vehicle, kb, { cls: "exec-vehicle", extra: proxyChips(r.vehicle), seen }) : null,
    r.leverage?.visible && r.leverage.first_ro ? leverageBlock(v, r.leverage) : null, // no text without the knowledge base
    r.short ? tipRow(r.short, kb, { cls: "exec-short", seen }) : null,
    r.steps ? stepsBlock(v, r.steps, seen) : null,
    !warn && r.portfolio ? tipGroup(r.portfolio, kb, { seen }) : null,
    ...r.tips.map((t) => tipRow(t, kb, { seen })),
    r.more.length ? execDetails(v, "exec-more", `${EXEC.more} (${r.more.length})`, r.more.map((t) => tipRow(t, kb, { seen }))) : null,
  ].filter(Boolean);
  return rows.length ? rows : [h("p", { class: "note" }, EXEC.unavailable)];
}

/**
 * The card „Cum se tranzacționează la XTB” (every verdict, every kind of instrument): drawn again when the owner's state changes
 * (v.syncers), when the calculator is used (v.onCalc) and when the files of the held positions arrive (v.redrawExec, which has the calculator
 * work out its size again first: it and the card never show two sizes). A redraw keeps the open „details” (v.execOpen) and the focus, and
 * sets the action lines under the consultant's risk rows again.
 */
export function execCard(v) {
  const body = h("div", { class: "exec-body" });
  const el = card({ title: EXEC.title, icon: "tool", cls: "inst-exec" }, body);
  const draw = () => {
    const keep = captureFocus(el);
    refreshTips(v);
    mount(body, execRows(v));
    syncRiskActions(v.consultEl, v.tips.risk_actions);
    restoreFocus(el, keep);
  };
  draw();
  v.syncers.push(draw);
  v.onCalc.push(draw);
  // the held files arrived: the calculator (and the pre-fill) are worked out again before the card, so none shows another size
  v.redrawExec = () => {
    v.recalc?.();
    draw();
  };
  return el;
}

// ---- actions ----------------------------------------------------------------------------------------

function promptText(v) {
  const settings = { ...v.ctx.state.settings, account: v.calc.account, risk_pct: v.calc.risk };
  return buildPrompt({
    inst: v.inst, settings, latestDate: v.lastT, fx: v.ctx.latest?.fx,
    news: liveNews(v.ctx.live, v.symbol), events: liveEvents(v.ctx.live, v.inst),
    positions: v.ctx.state.positions.filter((p) => p.symbol === v.symbol),
  });
}

function legacyCopy(ta) {
  try {
    ta.focus();
    ta.select();
    return document.execCommand("copy");
  } catch {
    return false;
  }
}

function showPrompt(v, { failed = false } = {}) {
  const ta = h("textarea", { class: "input prompt-text", rows: 14, spellcheck: "false", "aria-label": "Textul pentru Claude", value: promptText(v) });
  const sheet = openSheet({
    title: "Text pentru Claude",
    wide: true,
    content: [
      h("p", { class: "help prompt-help" }, failed
        ? "Nu am putut copia automat. Apasă „Copiază” sau selectează textul și copiază-l."
        : "Acesta e textul pe care îl copiezi. Îl poți completa înainte să-l lipești în Claude."),
      ta,
    ],
    actions: [
      h("button", { class: "btn ghost", type: "button", onClick: () => sheet.close() }, "Închide"),
      h("button", {
        class: "btn primary", type: "button",
        onClick: async () => {
          let ok = false;
          try {
            await navigator.clipboard.writeText(ta.value);
            ok = true;
          } catch {
            ok = legacyCopy(ta);
          }
          if (ok) {
            await sheet.close();
            toast("Copiat. Lipește în Claude pe telefon.", { kind: "ok" });
          } else {
            ta.focus();
            ta.select();
            toast("Selectează textul și copiază-l manual.", { kind: "err" });
          }
        },
      }, icon("copy"), "Copiază"),
    ],
  });
  if (failed) requestAnimationFrame(() => { ta.focus(); ta.select(); });
}

async function copyForClaude(v) {
  const text = promptText(v);
  try {
    if (!navigator.clipboard?.writeText) throw new Error("no clipboard");
    await navigator.clipboard.writeText(text);
    toast("Copiat. Lipește în Claude pe telefon.", { kind: "ok" });
  } catch {
    showPrompt(v, { failed: true });
  }
}

function field(id, label, input, help) {
  if (help) input.setAttribute("aria-describedby", `${id}-help`);
  return h("div", { class: "field" }, h("label", { for: id }, label), input, help ? h("p", { class: "help", id: `${id}-help` }, help) : null);
}

function openAddPosition(v) {
  const { inst, P } = v;
  const plan = v.a.plan;
  const settings = v.ctx.state.settings;
  const accCcy = settings.currency || "EUR";
  const fmt = (x) => (fin(x) ? P.p(x) : "");
  const qty0 = v.calc.size?.qty > 0 ? v.calc.size.qty : null;
  const qtyEx = { crypto: "ex. 0,005", stock_ro: "ex. 100" }[inst.class] ?? "ex. 1,5";
  const gbp = inst.currency === "GBp";
  const mk = (id, value, extra = {}) => h("input", { class: "input num", id, inputmode: "decimal", autocomplete: "off", value, ...extra });
  const fEntry = mk("pos-entry", fmt(inst.last), { "aria-describedby": gbp ? "pos-entry-warn pos-entry-help" : "pos-entry-warn" });
  const fQty = mk("pos-qty", qty0 ? trimNum(qty0, qtyDecimals(inst.class)) : "", { placeholder: qtyEx });
  const fDate = h("input", { class: "input", id: "pos-date", type: "date", value: todayIso(), max: todayIso() });
  const fStop = mk("pos-stop", fmt(plan?.stop), { placeholder: "opțional" });
  const autoStop = fin(inst.atr) && inst.atr > 0;
  const atr2 = "2\u00a0×\u00a0ATR"; // "2 × ATR", never split over two lines
  const stopHelp = [
    plan?.stop ? "Din plan; îl poți schimba." : null,
    autoStop ? `Dacă îl lași gol, aplicația pune un stop calculat din volatilitate (${atr2}) sub prețul de intrare.` : null,
  ].filter(Boolean).join(" ") || "Opțional.";
  // With CFDs on in Setări, a share or ETF can have been bought as a CFD: the position then keeps vehicle "cfd" (spec §5.1).
  const fCfd = tips.execSettings(settings).cfd_ok && CFD_CLASSES.has(inst.class)
    ? h("input", { class: "check", id: "pos-cfd", type: "checkbox" })
    : null;
  const err = h("p", { class: "form-err", role: "alert" });
  const preview = h("p", { class: "note pos-preview" });
  const entryWarn = h("p", { class: "field-warn", id: "pos-entry-warn", hidden: true });

  // Prices use the last price as the hint for an ambiguous "1.234" (thousands or decimals).
  // Stop: null only when the field is empty (then the 2 × ATR stop is saved); text that is not a
  // number reads as NaN, so it is reported instead of being silently replaced.
  const read = () => ({
    entry: parseNum(fEntry.value, inst.last), qty: parseNum(fQty.value),
    date: fDate.value, stop: fStop.value.trim() === "" ? null : (parseNum(fStop.value, inst.last) ?? NaN),
  });
  const updatePreview = () => {
    const f = read();
    const far = f.entry > 0 && fin(inst.last) && inst.last > 0 && Math.abs(f.entry / inst.last - 1) > PRICE_WARN;
    entryWarn.hidden = !far;
    entryWarn.textContent = far ? `Prețul pare greșit: e foarte departe de ultimul preț (${P.money(inst.last)}). Verifică virgula și zerourile.` : "";
    const instCcy = plan?.currency || inst.currency;
    if (f.entry > 0 && f.qty > 0) {
      const value = amountText(f.entry * f.qty, instCcy);
      // An empty stop field is saved as the 2 × ATR stop: show it, and the loss it would mean.
      const auto = f.stop === null ? defaultStop(f.entry, inst.atr, inst.class) : null;
      const stop = f.stop ?? auto;
      const loss = stop > 0 && stop < f.entry
        ? positionLoss({ ...f, stop }, instCcy, accCcy, v.ctx.latest?.fx)
        : null;
      mount(preview, "Valoare: ", h("strong", null, value), ".",
        auto != null ? [` Stop calculat (${atr2}): `, h("strong", null, P.money(auto)), "."] : null,
        loss != null ? [" Dacă se atinge stop-ul pierzi ", h("strong", null, `~${amountText(loss, accCcy)}`), "."] : null);
      preview.hidden = false;
    } else preview.hidden = true;
  };
  for (const el of [fEntry, fQty, fStop]) el.addEventListener("input", updatePreview);
  updatePreview();

  let saving = false;
  const addBtn = h("button", { class: "btn primary", type: "button", onClick: () => submit() }, icon("plus"), "Adaugă");
  const submit = async () => {
    if (saving) return;
    const f = read();
    const bad = [];
    fEntry.setAttribute("aria-invalid", String(!(f.entry > 0)));
    fQty.setAttribute("aria-invalid", String(!(f.qty > 0)));
    fDate.setAttribute("aria-invalid", String(!/^\d{4}-\d{2}-\d{2}$/.test(f.date)));
    fStop.setAttribute("aria-invalid", String(f.stop !== null && !(f.stop > 0 && f.entry > 0 && f.stop < f.entry)));
    if (!(f.entry > 0)) bad.push("prețul de intrare");
    if (!(f.qty > 0)) bad.push("cantitatea");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(f.date)) bad.push("data");
    if (bad.length) {
      err.textContent = `Completează ${bad.join(", ")}.`;
      return;
    }
    if (Number.isNaN(f.stop)) {
      err.textContent = "Stop-loss-ul nu e un număr valid. Corectează-l sau lasă-l gol.";
      return;
    }
    if (f.stop !== null && !(f.stop > 0 && f.stop < f.entry)) {
      err.textContent = "Stop-loss-ul trebuie să fie sub prețul de intrare (sau lasă-l gol).";
      return;
    }
    err.textContent = "";
    // Position advice v3, rule 1: keep the plan's first target; an empty stop becomes entry − 2 × ATR.
    const pos = positionRecord({
      id: store.newId(), symbol: inst.symbol, entry: f.entry, qty: f.qty, date: f.date, stop: f.stop,
      plan, atr: inst.atr, cls: inst.class,
    });
    if (fCfd?.checked) pos.vehicle = "cfd";
    saving = true;
    addBtn.disabled = true;
    mount(addBtn, "Se salvează…");
    try {
      // The store validates the position as well and rejects with an Error ("poziție invalidă"). The first position fixes the
      // date the CFD rules count their 3 months from (settings.first_trade).
      await store.update((d) => {
        d.positions.push(pos);
        const first = tips.firstTradeUpdate(d.settings, d.positions);
        if (first != null) d.settings.first_trade = first;
      });
    } catch (e) {
      err.textContent = `Poziția nu a fost salvată: ${e?.message || "eroare necunoscută"}.`;
      saving = false;
      addBtn.disabled = false;
      mount(addBtn, icon("plus"), "Adaugă");
      return;
    }
    await sheet.close();
    toast("Poziția a fost adăugată.", { kind: "ok", action: { label: "Vezi pozițiile", onClick: () => { location.hash = href("pozitii"); } } });
  };

  const sheet = openSheet({
    title: "Adaugă la pozițiile mele",
    content: h("form", { class: "stack gap-16 pos-form", novalidate: true, onSubmit: (e) => { e.preventDefault(); submit(); } },
      h("div", { class: "sym" }, symIcon(inst.symbol, inst.class),
        h("div", { class: "row-main" },
          h("div", { class: "row-title" }, inst.name || inst.symbol),
          h("div", { class: "row-sub" }, `${inst.symbol} · ultimul preț ${P.money(inst.last)}`))),
      h("div", { class: "grid-2 pos-grid" },
        h("div", { class: "field" },
          h("label", { for: "pos-entry" }, "Preț de intrare"), fEntry, entryWarn,
          gbp ? h("p", { class: "help", id: "pos-entry-help" }, "În pence, ca la bursă.") : null),
        field("pos-qty", "Cantitate", fQty, qty0 ? "Calculată pentru riscul tău." : null),
        field("pos-date", "Data cumpărării", fDate),
        field("pos-stop", "Stop-loss", fStop, stopHelp)),
      fCfd ? h("label", { class: "pos-cfd", for: "pos-cfd" }, fCfd, "E un CFD (nu acțiunea reală)") : null,
      preview,
      err,
      h("button", { type: "submit", hidden: true, tabindex: "-1", "aria-hidden": "true" })),
    actions: [
      h("button", { class: "btn ghost", type: "button", onClick: () => sheet.close() }, "Renunță"),
      addBtn,
    ],
  });
}

/** What hitting the stop costs, in the account currency (null when a rate is unknown). */
function positionLoss(f, instCcy, accCcy, fx) {
  return convert((f.entry - f.stop) * f.qty, instCcy, accCcy, fx);
}

function heldNote(v) {
  const held = v.ctx.state.positions.filter((p) => p.symbol === v.symbol);
  if (!held.length) return null;
  const cls = v.inst.class;
  const f = 10 ** qtyDecimals(cls);
  const qty = Math.round(held.reduce((sum, p) => sum + (fin(p.qty) ? p.qty : 0), 0) * f) / f;
  const first = held[0];
  return h("p", { class: "note held-note" },
    held.length === 1
      ? fin(first.qty)
        ? ["Ai această poziție: ", h("strong", null, boughtText(first.qty, cls)), ` la ${v.P.money(first.entry)}. `]
        : [`Ai această poziție, cumpărată la ${v.P.money(first.entry)}. `]
      : ["Ai ", h("strong", null, plural(held.length, "poziție", "poziții")), ` pe ${v.symbol} (${qtyText(qty, cls)} în total). `],
    h("a", { href: href("pozitii") }, "Vezi ce faci în „Pozițiile mele”"), ".");
}

function actionsCard(v) {
  const held = h("div", { class: "held-slot" });
  const syncHeld = () => mount(held, heldNote(v));
  syncHeld();
  v.syncers.push(syncHeld);
  return h("section", { class: "card inst-actions", "aria-label": "Ce poți face" },
    h("div", { class: "copy-row" },
      h("button", { class: "btn primary copy-btn", type: "button", onClick: () => copyForClaude(v) }, icon("copy"), "Copiază pentru Claude"),
      h("button", { class: "btn ghost sm view-prompt", type: "button", onClick: () => showPrompt(v) }, "Vezi textul")),
    h("p", { class: "help copy-help" }, "Pune analiza, planul și profilul tău într-un text pentru Claude, ca să ceri o a doua părere."),
    h("div", { class: "actions-row" },
      v.inst.tradable === false ? null
        : h("button", { class: "btn add-btn", type: "button", onClick: () => openAddPosition(v) }, icon("plus"), "Adaugă la pozițiile mele"),
      starButton(v, { labelled: true })),
    held);
}

// ---- signals ----------------------------------------------------------------------------------------

function explainFor(s, kb) {
  const id = String(s?.id ?? "");
  const sk = kb.signals?.[id];
  if (sk?.explain_ro) return h("p", { class: "sig-explain" }, sk.explain_ro);
  if (id.startsWith("cdl_")) {
    const p = kb.patterns?.[id.slice(4)];
    if (p && (p.means_ro || p.confirm_ro)) {
      return h("div", { class: "sig-explain" },
        p.means_ro ? h("p", null, p.means_ro) : null,
        p.confirm_ro ? h("p", null, h("strong", null, "Confirmare: "), p.confirm_ro) : null);
    }
  }
  const figs = kb.signals?.figures;
  const fig = figs?.[id] ?? figs?.[id.replace(/^fig_/, "")];
  if (fig?.explain_ro) return h("p", { class: "sig-explain" }, fig.explain_ro);
  return null;
}

function sigStats(st, d) {
  if (st.win == null || st.n == null) return h("span", { class: "sig-stats" }, "fără statistică");
  // Three pieces that wrap as units: "↑ 55% din 24 de cazuri," "de obicei 51%" [+2,2 pp]
  return h("span", { class: "sig-stats" },
    h("span", { class: "nw" }, h("span", { class: "sig-win" }, `${d < 0 ? "↓" : "↑"} ${Math.round(st.win)}%`),
      ` din ${plural(st.n, "caz", "cazuri")}${st.base != null ? "," : ""}`),
    st.base != null ? h("span", { class: "nw" }, `de obicei ${Math.round(st.base)}%`) : null,
    fin(st.edge) ? ppPill(st.edge) : null);
}

function sigRow(s, v) {
  const st = statPct(s?.stats);
  const d = dirOf(s?.dir ?? 0);
  return h("details", { class: ["disclosure", "sig", s?.active && "is-active"] },
    h("summary", null,
      dirMark(d),
      h("span", { class: "sig-main" },
        h("span", { class: "sig-name" },
          s?.active ? h("span", { class: "sig-on", title: "Activ acum" }, dot("up"), h("span", { class: "sr-only" }, "Activ acum: ")) : null,
          s?.label_ro || s?.id || "Semnal"),
        sigStats(st, d)),
      labelChip(st.label, v.ui)),
    h("div", { class: "sig-body" },
      explainFor(s, v.kb),
      s?.sentence ? h("p", { class: "sig-sentence" }, s.sentence) : null,
      fin(s?.last_seen) ? h("p", { class: "sig-seen" }, `Ultima dată: ${shortDate(s.last_seen, true)}`) : null));
}

function sigGroup(title, list, v, { active = false } = {}) {
  const rows = list.map((s) => sigRow(s, v));
  const extra = active ? 0 : rows.length - FAMILY_SHOW;
  if (extra > 0) rows.slice(FAMILY_SHOW).forEach((r) => { r.hidden = true; });
  const more = extra > 0 ? h("button", {
    class: "btn ghost sm sig-more", type: "button",
    onClick: (e) => {
      rows.forEach((r) => { r.hidden = false; });
      e.currentTarget.remove();
    },
  }, `Arată toate (${rows.length})`, icon("chevron-down", { size: 16 })) : null;
  return h("section", { class: ["sig-group", active && "is-active"] },
    h("h4", { class: "sig-group-title" }, active ? dot("up", { live: true }) : null, title, h("span", { class: "sig-count" }, String(rows.length))),
    h("div", { class: "sig-list" }, rows),
    more);
}

function signalsCard(v) {
  const list = arr(v.inst.signals).filter(Boolean);
  const name = v.inst.name || v.symbol;
  if (!list.length) {
    return card({ title: "Toate semnalele", icon: "zap", cls: "inst-signals" },
      empty({
        icon: "zap", title: "Niciun semnal",
        text: v.code === "N" ? "Nu există destul istoric ca semnalele să fie calculate." : `Niciun semnal nu a apărut încă pe ${name}.`,
      }));
  }
  const active = list.filter((s) => s.active);
  const rest = list.filter((s) => !s.active);
  const fams = [...FAMILY_ORDER, ...new Set(rest.map((s) => s.family).filter((f) => !FAMILY_ORDER.includes(f)))];
  const groups = fams.map((f) => [f, rest.filter((s) => s.family === f)]).filter(([, l]) => l.length);
  return card({
    title: "Toate semnalele", icon: "zap", cls: "inst-signals",
    sub: `${plural(list.length, "semnal găsit", "semnale găsite")} pe ${name}, ${active.length === 1 ? "1 activ" : `${active.length} active`} acum`,
  },
  h("p", { class: "help sig-legend" }, "↑ semnal de creștere, ↓ de scădere. Procentul arată de câte ori a mers prețul în direcția semnalului în 10 zile. Atinge un semnal ca să afli ce înseamnă."),
  active.length ? sigGroup("Active acum", active, v, { active: true }) : null,
  groups.map(([f, l]) => sigGroup(FAMILY_RO[f] ?? f, l, v)));
}

// ---- levels -------------------------------------------------------------------------------------------

/**
 * Price ladder: rows high -> low with the current price inserted where it belongs.
 * rows: [{name, sub?, tone, lo, hi, cls?}] (a single price has lo === hi); the distance is
 * measured to the nearest edge; "sub" is a small second line under the name (e.g. "4 atingeri").
 */
function ladder(rows, last, P, { caption } = {}) {
  const list = rows.filter((r) => fin(r.lo) && fin(r.hi)).sort((x, y) => y.hi - x.hi || y.lo - x.lo);
  if (!list.length) return null;
  const nowRow = () => h("tr", { class: "lad-now" },
    h("td", null, h("span", { class: "lad-now-mark", "aria-hidden": "true" }, "▸"), "Prețul acum"),
    h("td", { class: "r num" }, P.p(last)),
    h("td", { class: "r" }, ""));
  const trs = [];
  let shown = !fin(last);
  for (const r of list) {
    const pos = r.lo > last ? 1 : r.hi < last ? -1 : 0;
    if (!shown && pos < 0) {
      trs.push(nowRow());
      shown = true;
    }
    const dist = !fin(last) || last === 0 ? "" : pos === 0 ? "în zonă" : pct(((pos > 0 ? r.lo : r.hi) / last - 1) * 100);
    trs.push(h("tr", { class: r.cls },
      h("td", { class: ["lad-name", r.tone] }, r.name, r.sub ? h("span", { class: "lad-sub" }, r.sub) : null),
      h("td", { class: "r num" }, r.lo === r.hi ? P.p(r.lo) : [P.p(r.lo), h("span", { class: "lad-dash" }, "–"), P.p(r.hi)]),
      h("td", { class: ["r", "num", "lad-dist"] }, dist)));
  }
  if (!shown) trs.push(nowRow());
  return h("div", { class: "table-wrap" },
    h("table", { class: "table lad" },
      caption ? h("caption", { class: "sr-only" }, caption) : null,
      h("thead", null, h("tr", null,
        h("th", { scope: "col" }, "Nivel"), h("th", { scope: "col", class: "r" }, "Preț"), h("th", { scope: "col", class: "r" }, "Distanță"))),
      h("tbody", null, trs)));
}

function lvBlock(title, sub, body, cls) {
  if (!body) return null;
  return h("section", { class: ["lv-block", cls] }, h("h4", { class: "lv-title" }, title), sub ? h("p", { class: "lv-sub" }, sub) : null, body);
}

function levelsCard(v) {
  const { inst, P } = v;
  const lv = inst.levels ?? {};
  const last = inst.last;

  const zones = arr(lv.zones).map((z) => {
    const lo = Math.min(z?.lo, z?.hi);
    const hi = Math.max(z?.lo, z?.hi);
    const sup = String(z?.kind ?? "").toUpperCase() === "S";
    const n = z?.touches;
    const sub = fin(n) ? plural(n, "atingere", "atingeri") : null;
    return { name: sup ? "Suport" : "Rezistență", sub, tone: sup ? "up" : "down", lo, hi };
  });
  const { support, resistance } = nearestZones(lv.zones, last);
  const zoneSub = [
    support ? `Cel mai apropiat suport: ${P.p(support.lo)}–${P.p(support.hi)}` : null,
    resistance ? `cea mai apropiată rezistență: ${P.p(resistance.lo)}–${P.p(resistance.hi)}` : null,
  ].filter(Boolean).join("; ");

  const fib = lv.fib;
  const fibRows = fib?.levels ? Object.entries(fib.levels).map(([k, val]) => {
    const key = ["38.2", "50", "61.8"].includes(k);
    const ext = Number(k) > 100;
    return { name: `${String(k).replace(".", ",")}%${ext ? " (extensie)" : ""}`, tone: key ? "accent" : "", cls: key ? "lad-key" : null, lo: val, hi: val };
  }) : [];
  const fibSub = fib && Array.isArray(fib.start) && Array.isArray(fib.end)
    ? `Pe ultima mișcare ${fib.dir > 0 ? "în sus" : "în jos"}: de la ${P.p(fib.start[1])} (${shortDate(fib.start[0], true)}) la ${P.p(fib.end[1])} (${shortDate(fib.end[0], true)}). Cele mai urmărite: 38,2%, 50% și 61,8%.`
    : null;

  const pv = lv.pivots ?? {};
  const pivotRows = [["R3", "R3"], ["R2", "R2"], ["R1", "R1"], ["P", "P (pivot)"], ["S1", "S1"], ["S2", "S2"], ["S3", "S3"]]
    .filter(([k]) => fin(pv[k]))
    .map(([k, name]) => ({ name, tone: k.startsWith("R") ? "down" : k.startsWith("S") ? "up" : "accent", lo: pv[k], hi: pv[k] }));

  const pr = lv.prior ?? {};
  const priorRows = [
    ["h52", "Maxim 52 de săptămâni", "down"], ["l52", "Minim 52 de săptămâni", "up"],
    ["pdh", "Maximul zilei anterioare", ""], ["pdl", "Minimul zilei anterioare", ""], ["pdc", "Închiderea anterioară", ""],
    ["pwh", "Maximul săptămânii trecute", ""], ["pwl", "Minimul săptămânii trecute", ""],
  ].filter(([k]) => fin(pr[k])).map(([k, name, tone]) => ({ name, tone, lo: pr[k], hi: pr[k] }));

  const blocks = [
    lvBlock("Suport și rezistență", zoneSub || "Zone în care prețul s-a întors de mai multe ori.", ladder(zones, last, P, { caption: "Zone de suport și rezistență" }), "lv-zones"),
    lvBlock("Fibonacci", fibSub, ladder(fibRows, last, P, { caption: "Niveluri Fibonacci" }), "lv-fib"),
    lvBlock("Puncte pivot", "Din maximul, minimul și închiderea săptămânii trecute.", ladder(pivotRows, last, P, { caption: "Puncte pivot" }), "lv-pivots"),
    lvBlock("Alte niveluri urmărite", null, ladder(priorRows, last, P, { caption: "Maxime și minime anterioare" }), "lv-prior"),
  ].filter(Boolean);

  return card({ title: "Niveluri de preț", icon: "sliders", cls: "inst-levels", sub: "De sus în jos, ca pe axa graficului" },
    blocks.length ? h("div", { class: "lv-grid" }, blocks) : h("p", { class: "muted" }, "Nu există niveluri calculate pentru acest instrument."));
}

// ---- figures & divergences -----------------------------------------------------------------------

function figuresCard(v) {
  const { inst, P, kb } = v;
  const figs = arr(inst.figures).filter(Boolean);
  const divs = arr(inst.divergences).filter(Boolean);
  const last = inst.last;
  const rows = [];
  for (const f of figs) {
    const k = kb.signals?.figures?.[f.kind] ?? {};
    const confirmed = f.state === "confirmed";
    const tgt = fin(f.target) ? `${P.money(f.target)}${fin(last) && last ? ` (${pct((f.target / last - 1) * 100)})` : ""}` : null;
    rows.push(h("details", { class: "disclosure fig" },
      h("summary", null,
        dirMark(dirOf(f.dir)),
        h("span", { class: "fig-main" },
          h("span", { class: "fig-name" }, f.name_ro || k.name_ro || f.kind),
          h("span", { class: "fig-sub" }, tgt ? `Țintă ${tgt}` : "Fără țintă calculată")),
        chip(confirmed ? "confirmat" : "în formare", { tone: confirmed ? "up" : "warn" })),
      h("div", { class: "fig-body" },
        k.explain_ro ? h("p", null, k.explain_ro) : null,
        k.target_ro ? h("p", { class: "muted" }, k.target_ro) : null,
        !confirmed ? h("p", { class: "muted" }, "În formare: figura nu e încă terminată; ținta contează doar după confirmare.") : null)));
  }
  for (const d of divs) {
    const kind = String(d.kind ?? "");
    const dd = /bull$/.test(kind) ? 1 : /bear$/.test(kind) ? -1 : 0;
    const a = Array.isArray(d.a) ? d.a[0] : null;
    const b = Array.isArray(d.b) ? d.b[0] : null;
    const k = kb.signals?.[kind];
    rows.push(h("details", { class: "disclosure fig" },
      h("summary", null,
        dirMark(dd),
        h("span", { class: "fig-main" },
          h("span", { class: "fig-name" }, d.label_ro || kind),
          h("span", { class: "fig-sub" }, fin(a) && fin(b) ? `Între ${shortDate(a)} și ${shortDate(b, true)}` : "Divergență")),
        chip("divergență", { tone: "accent" })),
      h("div", { class: "fig-body" }, k?.explain_ro ? h("p", null, k.explain_ro) : h("p", { class: "muted" }, "Prețul și indicatorul merg în direcții diferite."))));
  }
  return card({ title: "Figuri și divergențe", icon: "candles", cls: "inst-figs" },
    rows.length
      ? h("div", { class: "fig-list" }, rows)
      : h("p", { class: "muted" }, v.code === "N" ? "Nu există destul istoric pentru figuri și divergențe." : "Nicio figură de preț și nicio divergență acum."));
}

function liveCards(v) {
  return h("div", { class: "grid-2 inst-live" },
    card({ title: "Știri", icon: "stiri", cls: "inst-news" },
      h("p", { class: "live-soon" }, icon("clock", { size: 16 }), LIVE_SOON),
      h("p", { class: "help" }, `Aici vor apărea știrile despre ${v.inst.name || v.symbol}, cu ce pot însemna pentru preț.`)),
    card({ title: "Evenimente", icon: "calendar", cls: "inst-events" },
      h("p", { class: "live-soon" }, icon("clock", { size: 16 }), LIVE_SOON),
      h("p", { class: "help" }, "Rezultate financiare și anunțuri economice care pot mișca prețul.")));
}

// ---- desktop quick list -------------------------------------------------------------------------------

function quickList(v) {
  const nav = h("nav", { class: "inst-list", "aria-label": "Schimbă instrumentul" });
  const render = () => {
    const latest = v.ctx.latest;
    const stars = v.ctx.state.stars;
    const item = (r) => {
      const on = r.s === v.symbol;
      return h("a", {
        class: ["il-row", on && "on"], href: hrefQ("i", [r.s], { tf: v.tf === "W" ? "W" : null }), "aria-current": on ? "page" : null,
      },
      symIcon(r.s, r.c, { size: "sm" }),
      h("span", { class: "il-main" },
        h("span", { class: "il-top" }, h("span", { class: "il-sym" }, r.s), fin(r.ch) ? chg(r.ch) : null),
        h("span", { class: "il-sub" }, h("span", { class: "il-name" }, r.n || ""), r.v ? badge(r.v) : null)));
    };
    const starRows = stars.map((s) => api.findInstrument(latest, s) ?? { s, n: "" });
    const top = arr(latest?.top);
    mount(nav,
      h("h2", { class: "il-head" }, icon("star", { size: 16 }), "Urmărite"),
      starRows.length ? h("div", { class: "il-group" }, starRows.map(item)) : h("p", { class: "il-empty" }, "Apasă steaua ca să urmărești un instrument."),
      h("h2", { class: "il-head" }, icon("top", { size: 16 }), "Top oportunități"),
      top.length ? h("div", { class: "il-group" }, top.map(item)) : h("p", { class: "il-empty" }, "Nicio oportunitate azi."),
      h("a", { class: "il-all", href: href("top") }, "Toată lista", icon("chevron-right", { size: 16 })));
  };
  render();
  v.refreshList = render;
  v.syncers.push(render);
  return nav;
}

// ---- loading & error ---------------------------------------------------------------------------------

/** Header from the latest.json row, shown while the detail loads (and when it is missing). */
function quickHead(symbol, row) {
  const P = row ? uiPricer({ class: row.c, currency: row.cur }) : null;
  return h("header", { class: "inst-head" },
    h("div", { class: "inst-id" },
      symIcon(symbol, row?.c),
      h("div", { class: "inst-id-text" },
        h("h1", { class: "inst-name" }, row?.n || symbol),
        row ? h("div", { class: "inst-meta" },
          h("span", { class: "inst-sym" }, symbol),
          row.c ? [h("span", { class: "sep", "aria-hidden": "true" }, "·"), chip(className(row.c))] : null) : null)),
    row && fin(row.l) ? h("div", { class: "inst-quote" },
      h("span", { class: "inst-price num" }, P.money(row.l)),
      fin(row.ch) ? chg(row.ch, { lg: true }) : null,
      row.d ? h("span", { class: "inst-asof" }, `date din ${shortDate(row.d)}`) : null) : null);
}

function loadingView(symbol, row) {
  return h("div", { class: "inst is-loading", "aria-busy": "true", "aria-label": "Se încarcă analiza" },
    quickHead(symbol, row),
    h("section", { class: "card inst-chart" }, h("div", { class: "chart-box skeleton" })),
    h("div", { class: "inst-side" },
      h("div", { class: "card stack gap-12" }, ...["40%", "90%", "80%", "60%"].map((w) => h("div", { class: "skeleton sk-line", style: { width: w } })))));
}

function errorView(symbol, row, ctx, v) {
  const offline = api.isOffline() || (typeof navigator !== "undefined" && navigator.onLine === false);
  const opts = offline
    ? { icon: "wifi-off", title: "Nu am putut încărca analiza", text: "Verifică conexiunea la internet și încearcă din nou." }
    : row
      ? { icon: "warning", title: "Analiza nu a putut fi încărcată", text: `Fișierul cu detaliile pentru ${symbol} lipsește sau e incomplet. Încearcă din nou peste câteva minute.` }
      : { icon: "cauta", title: `Nu găsesc „${symbol}”`, text: "Instrumentul nu e în lista analizată. Caută-l după nume sau simbol." };
  return h("div", { class: "inst" },
    v ? quickList(v) : null,
    quickHead(symbol, row),
    h("div", { class: "inst-error" },
      card({ cls: "state-card" }, empty({
        ...opts,
        action: h("div", { class: "btn-row" },
          h("button", { class: "btn primary", type: "button", onClick: () => ctx.refresh() }, icon("refresh"), "Reîncearcă"),
          h("a", { class: "btn", href: href("cauta") }, icon("cauta"), "Caută")),
      }))));
}

// ---- view ----------------------------------------------------------------------------------------------

/**
 * Keep the view in sync with the owner state (stars, positions, settings) until the view is
 * left: the subscription ends on abort and in the returned cleanup, whichever comes first.
 */
function watchStore(v, ctx, extra = () => {}) {
  const off = store.onChange(() => v.syncers.forEach((fn) => fn()));
  let done = false;
  const cleanup = () => {
    if (done) return;
    done = true;
    off();
    extra();
  };
  ctx.signal.addEventListener("abort", cleanup, { once: true });
  return cleanup;
}

const within = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(r, ms))]);

// From 900px the right column (plan, actions, consultant) scrolls on its own: a re-render of the
// same instrument (new analysis, "Reîncearcă") puts it back where the owner left it.
let sideScroll = { symbol: null, top: 0 };

function keepSideScroll(side, symbol) {
  if (sideScroll.symbol !== symbol) sideScroll = { symbol, top: 0 };
  const top = sideScroll.top;
  // The shell may build the view off-screen and swap it in afterwards: a detached element
  // cannot scroll, so then the position is restored on the next frame, once it is in the page.
  if (side.isConnected) side.scrollTop = top;
  else requestAnimationFrame(() => { side.scrollTop = top; });
  side.addEventListener("scroll", () => { sideScroll = { symbol, top: side.scrollTop }; }, { passive: true });
}

export async function render(container, route, ctx) {
  const symbol = route.params[0];
  const tf = tfOf(route.query?.tf);
  const row = api.findInstrument(ctx.latest, symbol);
  const layout = typeof matchMedia === "function" && matchMedia(PHONE_MQ).matches ? "phone" : "desktop";
  const data = Promise.all([api.getInst(symbol), ctx.kb.ui(), ctx.kb.signals(), ctx.kb.patterns(), ctx.kb.execution()]);
  await within(ensureStyles(), 2000);
  if (ctx.signal.aborted) return undefined;
  mount(container, loadingView(symbol, row));

  const [inst, ui, signals, patterns, execution] = await data;
  if (ctx.signal.aborted) return undefined;

  const settings = ctx.state.settings;
  const v = {
    ctx, symbol, tf, layout, ui: ui ?? {}, kb: { signals: signals ?? {}, patterns: patterns ?? {} },
    flags: loadFlags(layout), chart: null, syncers: [], refreshList: null, initChart: null, live: null, onQuote: null,
    calc: { account: settings.account, risk: settings.risk_pct, size: null },
    // execution tips: the kb over its defaults, the redraw hooks of the calculator, the open disclosures, the held files
    kbx: tips.kbOf(execution), onCalc: [], execOpen: new Set(), heldInsts: new Map(), heldKey: null, calcTimer: null,
    tips: null, consultEl: null, redrawExec: null, recalc: null,
  };
  if (!inst) {
    mount(container, errorView(symbol, row, ctx, v));
    return watchStore(v, ctx);
  }

  v.inst = inst;
  v.a = inst.advice ?? { verdict: "FĂRĂ ANALIZĂ", score: null, confidence: "", reasons_for: [], reasons_against: [], plan: null, risk_flags: [] };
  v.code = verdictCode(v.a.verdict);
  v.P = uiPricer(inst);
  v.lastT = lastBarTime(inst, row);
  ctx.setTitle(`${inst.symbol}${inst.name && inst.name !== inst.symbol ? ` · ${inst.name}` : ""}`);

  // The execution tips (spec §5.1): the instrument as tips.js reads it, the files of the other positions held (what is loaded
  // already is used now, the rest arrives later and draws the card again), then the tips the consultant and plan cards use.
  v.input = tips.fromInst(inst);
  syncHeldInsts(v);
  v.syncers.push(() => syncHeldInsts(v)); // before execCard's own redraw
  refreshTips(v);

  // The live status line (M3 T10a) goes under the plan card's title; without a plan, above the actions (it shows
  // while the owner holds the symbol). Attached here: planCard belongs to the execution-tips tasks.
  const live = planLive(v);
  const plan = hasPlanOf(v) ? planCard(v) : null;
  const head = plan?.querySelector(":scope > .card-head");
  if (head) head.after(live);
  else plan?.prepend(live);
  // DOM order is the phone reading order (consultant, plan, how to trade it, actions); from 900px the CSS puts
  // the plan, the execution card and the actions first in the right column.
  const side = h("div", { class: "inst-side" },
    consultantCard(v),
    plan,
    plan ? null : live,
    execCard(v),
    actionsCard(v));
  mount(container,
    h("div", { class: ["inst", `v-${v.code.toLowerCase()}`] },
      quickList(v),
      headerView(v),
      chartCard(v),
      side,
      h("div", { class: "inst-rest" },
        signalsCard(v),
        levelsCard(v),
        figuresCard(v),
        liveCards(v))));
  keepSideScroll(side, symbol);

  // Live prices (M3 T10a): the status line follows /api/quotes (and the live chart's own prices) for the plan or the
  // owner's position, and the position when it changes. Shown only: nothing is stored.
  v.onQuote = () => refreshLive(container);
  const quotes = followQuotes(v);
  v.syncers.push(v.onQuote, quotes.sync);
  v.initChart();
  quotes.sync();
  return watchStore(v, ctx, () => {
    quotes.stop();
    v.live?.stop();
    v.chart?.destroy();
    v.chart = null;
    clearTimeout(v.calcTimer);
  });
}
