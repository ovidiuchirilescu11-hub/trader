// Execution tips („Cum se tranzacționează la XTB”): how to trade an instrument at XTB, computed in the
// browser from the owner's settings and positions (docs/superpowers/specs/2026-12-08-execution-tips-design.md).
// Pure ES module: no DOM, no fetch; `now` is injected (ctx.now, epoch ms).
// The facts and every Romanian text live in /data/kb/execution.json (engine/trader/knowledge/execution.json);
// DEFAULT_KB keeps its numbers, so the logic works before that file is loaded.
//
// Input: one instrument, from fromInst (instrument page) or fromTop (Azi):
//   {symbol, name, cls, cur, exchange, tradable, liquid (bool|null), last, atr, atr_pct (num|null),
//    verdict ("CUMPĂRĂ"|"AȘTEAPTĂ"|"VINDE"|"FĂRĂ ANALIZĂ"), confidence ("ridicată"|"medie"|"scăzută"|""),
//    plan: {entry, entry_alt, stop, t1, t2, rr1} | null, flags: [codes], flag_texts: {code: text_ro},
//    earnings: {date: "YYYY-MM-DD"|null, checked: bool}, zones: [], bars: {t: [], c: []} | null, sell_note: string|null}
// ctx: {settings, calc?: {account, risk}, positions, latest, live?, scorecard?,
//       heldInsts?: Map<symbol, inst | null | undefined>, starred?, now}
//   The account and the risk % come from ctx.calc when present (the calculator), else from settings.
// Unknown inputs never open leverage: unknown values come back as null, positions that cannot be valued
// are listed, invalid settings fall back to the safe defaults. Informational answers stay permissive.
import { price, partsRo, timeRo, toMs, verdictName, confName, fold, num, money, plural, shortDate, className } from "./format.js";
import { positionSize, qtyStep, unitOf, convert, amountText } from "./sizing.js";
import { trimNum, qtyText, stepText, nearestZones, pricer } from "./claude.js";
import { advisePosition, ACTIONS } from "./positions.js";

const fin = (x) => typeof x === "number" && Number.isFinite(x);
const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const arr = (x) => (Array.isArray(x) ? x : []);
const str = (x) => (typeof x === "string" ? x : "");
const own = (o, k) => (isObj(o) && typeof k === "string" && Object.hasOwn(o, k) ? o[k] : undefined);

function deepFreeze(o) {
  for (const v of Object.values(o)) if (v && typeof v === "object") deepFreeze(v);
  return Object.freeze(o);
}

/** Every tip id of execution.json `tips`, in the file's order (a test pins it to the file). */
export const TIP_IDS = Object.freeze([
  "veh_real_stock", "veh_real_etf", "veh_real_etc", "veh_real_etc_futures", "veh_etf_other_listing", "veh_proxy",
  "veh_inverse", "veh_context", "veh_forex", "veh_crypto", "veh_bvb", "short_detinut", "short_nu",
  "ordin_limita", "ordin_stop", "ordin_program", "fara_trailing", "ore_extinse", "simbol_xtb", "alerta_tinta", "alerta_asteapta",
  "deschidere", "rezultate", "macro", "pericol", "valuta_subcont", "valuta_conversie", "fractiuni", "bvb_ordine",
  "fara_stop", "risc_total", "corelatie", "ritm", "deja_detinut", "cont_vechi", "impozit", "impozit_un_an", "taxa_cumparare",
  "poz_iesi", "poz_partial", "poz_muta_stop", "poz_pune_stop", "poz_fara_medie", "poz_valuta", "poz_cost_noapte", "poz_marja",
]);

/**
 * The numbers and dates of execution.json's thresholds, hold, financing, costs, stock_cfd and loss_share
 * sections, used until the file is loaded. The Romanian copy of those sections stays only in the file.
 * A test pins every value to the file.
 */
export const DEFAULT_KB = deepFreeze({
  thresholds: {
    risk_max_pct: 1, atr_pct_max: 2.0, earnings_window_days: 28, earnings_half_days: 14, fit_share: 1.0,
    cost_max_r: 0.07, margin_cover: 3, probation_trades: 30, experience_days: 90, cooling_days: 7,
    total_risk_max_pct: 4, total_risk_warn_pct: 4, total_risk_alarm_pct: 5, theme_risk_max_pct: 2,
    corr_min: 0.7, corr_days: 60, corr_min_overlap: 40, pace_max_entries: 2, pace_tip_entries: 3,
    gap_stress_pct: 10, gap_stop_mult: 1.5, tax_long_days: 365, tax_hint_days: 30, stale_days: 60,
    max_lev_choices: [1, 1.5, 2], calendar_fresh_hours: 36, radar_fresh_minutes: 60,
  },
  hold: { expected_sessions: 10, max_sessions: 20, nights_per_session: 1.4 },
  financing: {
    as_of: "2026-12-07",
    rates: {
      "stock:USD": [0.02367, 0.00133], "stock:EUR": [0.01929, 0.00571], "stock:GBP": [0.02357, 0.00143],
      "stock:PLN": [0.02256, 0.00244], US500: [0.022194, 0.000028], US100: [0.022194, 0.000028],
      US30: [0.022194, 0.000028], US2000: [0.022194, 0.000028], DE40: [0.017903, 0.004319],
      EU50: [0.019292, 0.005708], FRA40: [0.019292, 0.005708], UK100: [0.023572, 0.001428],
      GOLD: [0.034694, 0.012528], SILVER: [0.038861, 0.016694], OIL: [0.043028, 0.020861],
      "OIL.WTI": [0.043028, 0.020861], NATGAS: [0.043028, 0.020861], EURUSD: [0.008456, -0.000125],
      CRYPTO: [0.097222, 0.027778], "24H7": [0.069444, 0.069444],
    },
  },
  costs: {
    commission_free_eur_month: 100000, commission_above_pct: 0.2, commission_above_min_eur: 10,
    fx_conversion_pct: 0.5, fx_transfer_weekend_pct: 0.8, cfd_auto_close_days: 365,
    buy_tax_pct: { ".L": 0.5, ".PA": 0.4, ".MI": 0.1, ".MC": 0.2 },
  },
  stock_cfd: {
    as_of: "2026-11-24", markup_pct: 0.30, pl_conversion_pct: 0.5, min_value: { USD: 50, EUR: 100, GBP: 100 }, margin_assumed_pct: 50,
  },
  loss_share: { pct: 79, as_of: "2026-12-08" },
});

// The defaults of the optional settings (pinned to execution.json default_acc_ccys and acc_ccy_choices by tests).
const DEFAULT_ACC_CCYS = Object.freeze(["EUR", "USD"]);
const ACC_CCY_CHOICES = Object.freeze(["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"]);

// ---- knowledge base -------------------------------------------------------------------------------

// A kb value's kind: "map" (a plain object), "list", or its typeof (null is "object", which no default has).
const kindOf = (x) => (isObj(x) ? "map" : Array.isArray(x) ? "list" : typeof x);

// A DEFAULT_KB section under the loaded one, one level deep: a loaded key wins when its value is of the
// default's kind, and a loaded map or list replaces the default one whole. A missing key, or a value of
// another kind, keeps the default; keys the default lacks are taken as loaded.
function mergeSection(base, over) {
  if (!isObj(over)) return base;
  const out = { ...base };
  for (const [k, v] of Object.entries(over)) if (!Object.hasOwn(base, k) || kindOf(v) === kindOf(base[k])) out[k] = v;
  return out;
}

const MERGED = new WeakSet();

/**
 * The loaded execution.json over DEFAULT_KB, section by section and one level deep. The file's keys
 * win, and its maps (financing.rates, stock_cfd.min_value, costs.buy_tax_pct) replace the default maps
 * whole, so a rate or a minimum value the file leaves out (or sets to null) stays unknown and the
 * gates fail closed on it. Missing sections and keys come from DEFAULT_KB; the other sections (tips,
 * sessions, proxies…) are the loaded ones. Accepts {} or null (file not loaded yet); a result passed
 * back in is returned as it is.
 */
export function kbOf(kb) {
  if (isObj(kb) && MERGED.has(kb)) return kb;
  const src = isObj(kb) ? kb : {};
  const out = { ...src };
  for (const section of Object.keys(DEFAULT_KB)) out[section] = mergeSection(DEFAULT_KB[section], src[section]);
  MERGED.add(out);
  return out;
}

// ---- dates ------------------------------------------------------------------------------------------

// "YYYY-MM-DD" naming a real calendar day -> its day number (days since 1970-01-01), else null.
function dayNum(iso) {
  if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const [y, m, d] = iso.split("-").map(Number);
  const t = new Date(0);
  t.setUTCFullYear(y, m - 1, d); // Date.UTC would turn the years 0–99 into 1900–1999
  if (y < 1 || t.getUTCFullYear() !== y || t.getUTCMonth() !== m - 1 || t.getUTCDate() !== d) return null;
  return Math.round(t.getTime() / 86400000);
}
const isIsoDate = (x) => dayNum(x) != null;

const nowOf = (ctx) => toMs(ctx?.now) ?? Date.now(); // injected; the clock only if a caller forgets it

// Today's Europe/Bucharest calendar day as a day number.
function todayNum(nowMs) {
  const p = partsRo(nowMs);
  return p ? Math.round(Date.UTC(p.year, p.month - 1, p.day) / 86400000) : null;
}

// ---- settings and inputs ----------------------------------------------------------------------------

/**
 * The optional CFD and sub-account settings with their defaults (spec §4.4):
 * -> {cfd_ok, max_lev, max_lev_eff, acc_ccys, heldCcys: Set, first_trade, cfd_ok_at}
 * An absent or invalid value takes the safe default: CFDs off, max_lev 1, sub-accounts EUR + USD, no
 * dates. max_lev_eff is max_lev only while CFDs are on. heldCcys = acc_ccys plus the main currency.
 */
export function execSettings(settings) {
  const s = isObj(settings) ? settings : {};
  const cfd_ok = s.cfd_ok === true;
  const max_lev = fin(s.max_lev) && DEFAULT_KB.thresholds.max_lev_choices.includes(s.max_lev) ? s.max_lev : 1;
  const picked = [...new Set(arr(s.acc_ccys).filter((c) => ACC_CCY_CHOICES.includes(c)))];
  const acc_ccys = picked.length ? picked : [...DEFAULT_ACC_CCYS];
  const main = str(s.currency) || "EUR";
  return {
    cfd_ok,
    max_lev,
    max_lev_eff: cfd_ok ? max_lev : 1,
    acc_ccys,
    heldCcys: new Set([...acc_ccys, unitOf(main).base]),
    first_trade: isIsoDate(s.first_trade) ? s.first_trade : null,
    cfd_ok_at: isIsoDate(s.cfd_ok_at) ? s.cfd_ok_at : null,
  };
}

// The account, the risk % and the account currency: the calculator's values win over the settings.
function accountOf(ctx) {
  const s = isObj(ctx?.settings) ? ctx.settings : {};
  const calc = isObj(ctx?.calc) ? ctx.calc : {};
  return {
    account: fin(calc.account) ? calc.account : fin(s.account) ? s.account : null,
    risk: fin(calc.risk) ? calc.risk : fin(s.risk_pct) ? s.risk_pct : null,
    ccy: str(s.currency) || "EUR",
  };
}

const finOrNull = (x) => (fin(x) ? x : null);
// A quantity, a price or an ATR % counts only when it is positive; anything else is unknown.
const positiveOrNull = (x) => (fin(x) && x > 0 ? x : null);

function planOf(p) {
  if (!isObj(p) || !fin(p.entry)) return null;
  return {
    entry: p.entry, entry_alt: finOrNull(p.entry_alt), stop: finOrNull(p.stop),
    t1: finOrNull(p.t1), t2: finOrNull(p.t2), rr1: finOrNull(p.rr1),
  };
}

const earningsOf = (date, checked) => ({ date: isIsoDate(date) ? date : null, checked: checked === true });
const barsOf = (b) => (isObj(b) && Array.isArray(b.t) && Array.isArray(b.c) ? { t: b.t, c: b.c } : null);

/** An instrument JSON (schema v1, /data/inst/<slug>.json) -> Input; null without an object. */
export function fromInst(inst) {
  if (!isObj(inst)) return null;
  const a = isObj(inst.advice) ? inst.advice : {};
  const last = finOrNull(inst.last);
  const atr = finOrNull(inst.atr);
  const flags = arr(a.risk_flags).filter((f) => isObj(f) && str(f.code));
  return {
    symbol: str(inst.symbol),
    name: str(inst.name) || str(inst.symbol),
    cls: str(inst.class) || null,
    cur: str(inst.currency) || str(a.plan?.currency) || null,
    exchange: str(inst.exchange) || null,
    tradable: inst.tradable !== false,
    liquid: typeof inst.liquid === "boolean" ? inst.liquid : null,
    last,
    atr,
    atr_pct: atr > 0 && last > 0 ? (atr / last) * 100 : null,
    verdict: verdictName(a.verdict),
    confidence: confName(a.confidence),
    plan: planOf(a.plan),
    flags: flags.map((f) => f.code),
    flag_texts: Object.fromEntries(flags.filter((f) => str(f.text_ro)).map((f) => [f.code, f.text_ro])),
    earnings: earningsOf(inst.earnings_date, inst.earnings_checked),
    zones: arr(inst.levels?.zones),
    bars: barsOf(inst.bars),
    sell_note: str(a.sell_note_ro) || null,
  };
}

/**
 * A latest.top row (Azi) with its latest.instruments row -> Input. Codes become names (v B/W/S/N,
 * cf R/M/S/""); exchange and liquid come from the instruments row; tradable unless top.tr or row.tr
 * is false; ATR % from top.ap and the earnings date from top.ed/ek (unknown until T13 writes them).
 * An ATR % that is not positive is unknown, as fromInst treats an ATR that is not positive.
 */
export function fromTop(top, row) {
  if (!isObj(top)) return null;
  const r = isObj(row) ? row : {};
  const p = top.plan;
  return {
    symbol: str(top.s),
    name: str(top.n) || str(top.s),
    cls: str(top.c) || str(r.c) || null,
    cur: str(top.cur) || str(r.cur) || null,
    exchange: str(r.x) || null,
    tradable: (top.tr ?? r.tr) !== false,
    liquid: typeof r.lq === "boolean" ? r.lq : null,
    last: fin(top.l) ? top.l : finOrNull(r.l),
    atr: null,
    atr_pct: positiveOrNull(top.ap),
    verdict: verdictName(top.v),
    confidence: confName(top.cf),
    plan: planOf(isObj(p) ? { entry: p.e, entry_alt: p.ea, stop: p.s, t1: p.t1, t2: p.t2, rr1: top.rr } : null),
    flags: arr(top.flags).filter((c) => str(c)),
    flag_texts: {},
    earnings: earningsOf(top.ed, top.ek),
    zones: [],
    bars: null,
    sell_note: null,
  };
}

/**
 * The ctx of this module from a view's app ctx ({state: {settings, positions, stars}, latest, live}); `extra` (calc, heldInsts,
 * scorecard) goes over it. The clock is read here, once per call, so that the functions below stay free of it.
 */
export function viewCtx(app, extra = {}) {
  const state = isObj(app?.state) ? app.state : {};
  return {
    settings: isObj(state.settings) ? state.settings : {},
    positions: arr(state.positions),
    starred: arr(state.stars),
    latest: app?.latest ?? null,
    live: app?.live ?? null,
    now: Date.now(),
    ...extra,
  };
}

// ---- prices and English terms -----------------------------------------------------------------------

/**
 * An instrument price in the instrument page's style: format.price for the class with the currency
 * sign ("$138,00", "36,50 lei", "2.650,00 GBp", "372,00 €"); forex and indices without a currency
 * ("1,0870", "7.297,00"); "—" when not a number.
 */
export function priceText(x, cls, cur) {
  if (!fin(x)) return "—";
  const s = price(Math.abs(x), cls);
  const sign = x < 0 ? "−" : "";
  if (cls === "forex" || cls === "index") return sign + s;
  switch (cur) {
    case "USD": return `${sign}$${s}`;
    case "EUR": return `${sign}${s} €`;
    case "RON": return `${sign}${s} lei`;
    case "GBP": return `${sign}£${s}`;
    case "GBp":
    case "GBX": return `${sign}${s} GBp`;
    default: return cur ? `${sign}${s} ${cur}` : sign + s;
  }
}

// English xStation terms, so the views can wrap them in <span lang="en"> (spec §2.1, §5.8).
const EN_TERMS = ["Buy Limit", "Sell Limit", "Buy Stop", "Sell Stop", "trailing stop", "stop-loss", "take-profit"];
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const EN_ALT = [...EN_TERMS].sort((a, b) => b.length - a.length).map(escapeRe).join("|"); // longest first
// Whole words in any case: no letter or digit may follow (the lookahead) or precede the term. The
// preceding one is checked by hand in segments(): Safari before 16.4 (iOS 15.4–16.3) cannot parse a
// regex lookbehind, and the module would then fail to load (a test keeps lookbehinds out of this file).
const EN_RE = new RegExp(`(?:${EN_ALT})(?![\\p{L}\\p{N}])`, "giu");
const ENDS_IN_WORD = /[\p{L}\p{N}]$/u;

/** A text -> [{text} | {text, lang: "en"}]: the English xStation terms ("Buy Limit", "Sell Stop"…) tagged. */
export function segments(text) {
  if (typeof text !== "string" || !text) return [];
  const out = [];
  const re = new RegExp(EN_RE); // its own lastIndex
  let at = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    // glued to a letter or digit before it (two code units, for one outside the BMP): not a whole word,
    // so search again from the next character, as the lookbehind would have
    if (ENDS_IN_WORD.test(text.slice(Math.max(0, m.index - 2), m.index))) {
      re.lastIndex = m.index + 1;
      continue;
    }
    if (m.index > at) out.push({ text: text.slice(at, m.index) });
    out.push({ text: m[0], lang: "en" });
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at) });
  return out;
}

// ---- session times ----------------------------------------------------------------------------------

const zoneFormats = new Map();

// The wall clock of zone tz at instant ms, written as if it were UTC. Throws RangeError for an unknown zone.
function wallClock(tz, ms) {
  let f = zoneFormats.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: tz, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric",
    });
    zoneFormats.set(tz, f);
  }
  const o = {};
  for (const p of f.formatToParts(new Date(ms))) if (p.type !== "literal") o[p.type] = Number(p.value);
  return Date.UTC(o.year, o.month - 1, o.day, o.hour === 24 ? 0 : o.hour, o.minute);
}

// The instant at which zone tz shows hh:mm on today's Bucharest date (two passes on the zone's
// offset, so the exchange's own daylight-saving dates count); null for an unknown zone or a bad time.
function zoneInstant(tz, hhmm, nowMs) {
  const m = typeof hhmm === "string" ? /^(\d{1,2}):(\d{2})$/.exec(hhmm) : null;
  const day = partsRo(nowMs);
  if (!m || !day || !str(tz)) return null;
  const [h, min] = [Number(m[1]), Number(m[2])];
  if (h > 23 || min > 59) return null;
  const want = Date.UTC(day.year, day.month - 1, day.day, h, min);
  try {
    let t = want;
    for (let pass = 0; pass < 2; pass++) t = want - (wallClock(tz, t) - t);
    return t;
  } catch {
    return null;
  }
}

/**
 * "HH:MM" in Europe/Bucharest for a local time of an exchange (a kb.sessions key) or of an IANA zone
 * (US data: kb.us_data.tz), on today's Bucharest date: localTime("US", "09:30", now, kb) -> "16:30",
 * or "15:30" in the weeks when the US and the EU change clocks on different dates. null when unknown.
 */
export function localTime(exchangeOrZone, hhmm, nowMs, kb) {
  const tz = own(kbOf(kb).sessions, exchangeOrZone)?.tz ?? exchangeOrZone;
  const t = zoneInstant(tz, hhmm, nowMs);
  return t == null ? null : timeRo(t);
}

/**
 * Today's session of an exchange in Romanian time: {open, open30 (open + 30 minutes), close,
 * us_data (when US data usually come out)}; null when the exchange is not in kb.sessions.
 */
export function marketTimes(exchange, nowMs, kb) {
  const K = kbOf(kb);
  const s = own(K.sessions, exchange);
  if (!isObj(s)) return null;
  const open = zoneInstant(s.tz, s.open, nowMs);
  const close = zoneInstant(s.tz, s.close, nowMs);
  if (open == null || close == null) return null;
  const us = isObj(K.us_data) ? zoneInstant(K.us_data.tz, K.us_data.time, nowMs) : null;
  return {
    open: timeRo(open), open30: timeRo(open + 30 * 60000), close: timeRo(close), us_data: us == null ? null : timeRo(us),
  };
}

// ---- XTB symbol and vehicle ---------------------------------------------------------------------------

const STOCKS = new Set(["stock_us", "stock_eu"]);

// "SHEL.L" -> ".L"; "NVDA" -> "".
function suffixOf(symbol) {
  const dot = str(symbol).lastIndexOf(".");
  return dot > 0 ? symbol.slice(dot) : "";
}

/**
 * The XTB symbol of a real share or ETF (spec §3.10), or null:
 * - ETF: kb.xtb_symbols.map[symbol] (EXS1.DE -> DAXEX.DE; null or missing -> null);
 * - stock: the base plus kb.xtb_suffix[Yahoo suffix] (SHEL.L -> SHEL.UK), when the suffix is mapped
 *   and the base has no "-" (BRK-B -> null).
 */
export function xtbSymbol(symbol, cls, kb) {
  if (!str(symbol)) return null;
  const K = kbOf(kb);
  if (cls === "etf") {
    const x = own(K.xtb_symbols?.map, symbol);
    return str(x) || null;
  }
  if (!STOCKS.has(cls)) return null;
  const suffix = suffixOf(symbol);
  const base = symbol.slice(0, symbol.length - suffix.length);
  const xs = own(K.xtb_suffix, suffix);
  return typeof xs === "string" && !base.includes("-") ? base + xs : null;
}

const rowIndex = new WeakMap();

// The latest.instruments row of a symbol (indexed once per list), or null.
function rowOf(latest, symbol) {
  const list = latest?.instruments;
  if (!Array.isArray(list)) return null;
  let idx = rowIndex.get(list);
  if (!idx) {
    idx = new Map(list.filter(isObj).map((r) => [r.s, r]));
    rowIndex.set(list, idx);
  }
  return idx.get(symbol) ?? null;
}

// The proxies of an index or commodity, with their verdict and currency from latest.instruments, in
// this order: quoted in the index's own currency when it is held, then in another held currency,
// then the kb order (a stable sort).
function proxyList(input, ctx, K) {
  const held = execSettings(ctx?.settings).heldCcys;
  const home = unitOf(input.cur).base;
  const rank = (p) => {
    const c = p.cur ? unitOf(p.cur).base : null;
    return c && held.has(c) ? (c === home ? 0 : 1) : 2;
  };
  return arr(own(K.proxies, input.symbol))
    .filter(isObj)
    .map((p) => {
      const row = rowOf(ctx?.latest, p.yahoo);
      return {
        yahoo: p.yahoo, xtb: p.xtb ?? null, kind: p.kind ?? null, note_ro: p.note_ro ?? null,
        v: row?.v ?? null, cur: row?.cur ?? null,
      };
    })
    .sort((a, b) => rank(a) - rank(b));
}

/**
 * How the instrument can be traded at XTB (spec §3.10):
 * -> {kind: "real"|"cfd_only"|"none_at_broker"|"proxy"|"inverse"|"forex"|"context", listed, tip_id,
 *     xtb_symbol, proxies: [{yahoo, xtb, kind, note_ro, v, cur}]}
 * listed is false for an ETF that XTB does not list under the app's symbol (and for every kind but real).
 * Crypto is always "cfd_only" in v1, whatever the settings say.
 */
export function vehicle(input, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const { symbol, cls } = i;
  const tr = i.tradable !== false;
  let kind = "context";
  let tip_id = "veh_context";
  let listed = false;
  if (cls === "stock_ro") [kind, tip_id] = ["none_at_broker", "veh_bvb"];
  else if (cls === "crypto") [kind, tip_id] = ["cfd_only", "veh_crypto"];
  else if (tr && STOCKS.has(cls)) [kind, tip_id, listed] = ["real", "veh_real_stock", true];
  else if (tr && cls === "etf") {
    const etc = own(K.etc, symbol);
    [kind, listed] = ["real", true];
    if (own(K.xtb_symbols?.map, symbol) === null) [tip_id, listed] = ["veh_etf_other_listing", false];
    else if (isObj(etc) && etc.futures) tip_id = "veh_real_etc_futures";
    else if (isObj(etc)) tip_id = "veh_real_etc";
    else tip_id = "veh_real_etf";
  } else if (!tr && arr(K.inverse).includes(symbol)) [kind, tip_id] = ["inverse", "veh_inverse"];
  else if (!tr && arr(own(K.proxies, symbol)).length) [kind, tip_id] = ["proxy", "veh_proxy"];
  else if (cls === "forex") [kind, tip_id] = ["forex", "veh_forex"];
  return {
    kind,
    listed,
    tip_id,
    xtb_symbol: kind === "real" ? xtbSymbol(symbol, cls, K) : null,
    proxies: kind === "proxy" || kind === "inverse" ? proxyList(i, ctx, K) : [],
  };
}

// ---- held positions ---------------------------------------------------------------------------------

const heldInst = (ctx, symbol) => (typeof ctx?.heldInsts?.get === "function" ? ctx.heldInsts.get(symbol) : null);

// Each saved position with its class, vehicle, value and open risk in the account currency. The
// price (the last close, else the entry), the class and the quote currency come from the position's
// latest.instruments row only, never from a loaded inst file, so Azi and the instrument page value a
// holding alike (one recommended quantity). Value and risk are null without a row or a rate, or with a
// quantity or price that is not positive (a position saved outside the app's sheets).
// The vehicle follows spec §2.13: crypto or vehicle "cfd" -> cfd; else class stock_ro -> bvb (also a
// ".RO" symbol, for a holding without a row): XTB has no BVB shares, so it sits at a Romanian broker.
function heldPositions(ctx) {
  const { ccy } = accountOf(ctx);
  const fx = ctx?.latest?.fx;
  return arr(ctx?.positions).filter(isObj).map((p) => {
    const symbol = str(p.symbol);
    const row = rowOf(ctx?.latest, symbol);
    const cls = str(row?.c) || null;
    const cur = str(row?.cur) || null;
    const qty = positiveOrNull(p.qty);
    const px = positiveOrNull(row?.l) ?? positiveOrNull(p.entry);
    const stop = finOrNull(p.stop);
    const known = qty != null && px != null && cur != null;
    const cfd = cls === "crypto" || p.vehicle === "cfd";
    return {
      p, symbol, cls, stop, cfd,
      bvb: !cfd && (cls === "stock_ro" || symbol.endsWith(".RO")),
      value: known ? convert(qty * px, cur, ccy, fx) : null,
      risk: known && stop != null ? convert(qty * Math.max(0, px - stop), cur, ccy, fx) : null,
    };
  });
}

/**
 * Cash of the XTB account not tied up in positions, in the account currency (spec §3.4):
 * -> {real_open, cfd_margin, free, missing: [symbol]}
 * Real positions count their value (qty × last close of latest.instruments, else the entry price); CFD
 * positions (crypto by class, or vehicle "cfd") count their assumed margin: 50% of the value
 * (stock_cfd.margin_assumed_pct; crypto 1:2). A position that cannot be valued (no latest.instruments
 * row or no rate, or a quantity or price that is not positive) is left out and listed in missing.
 * BVB holdings (class stock_ro, or a ".RO" symbol) sit at a Romanian broker, since XTB has no BVB
 * shares (spec §2.2 veh_bvb, §2.13), while settings.account is the XTB account (§4.4): they count in
 * none of real_open, cfd_margin or missing. heldRisk still counts their risk and their dates.
 * free = max(0, account − real_open − cfd_margin); null without an account.
 */
export function freeCash(ctx, kb) {
  const K = kbOf(kb);
  const { account } = accountOf(ctx);
  const cryptoLev = K.classes?.crypto?.esma_max; // 1:2 -> 50% margin
  const cryptoMargin = 100 / (fin(cryptoLev) && cryptoLev > 0 ? cryptoLev : 2);
  let real_open = 0;
  let cfd_margin = 0;
  const missing = [];
  for (const h of heldPositions(ctx)) {
    if (h.bvb) continue; // not in the XTB account
    if (h.value == null) missing.push(h.symbol);
    else if (h.cfd) cfd_margin += (h.value * (h.cls === "crypto" ? cryptoMargin : K.stock_cfd.margin_assumed_pct)) / 100;
    else real_open += h.value;
  }
  return { real_open, cfd_margin, free: fin(account) ? Math.max(0, account - real_open - cfd_margin) : null, missing };
}

/**
 * The risk of the positions already held, in the account currency:
 * -> {open_risk_acc | null, no_stop: [symbol], entries7, by_symbol: {symbol: risk_acc | null}}
 * Open risk = qty × max(0, (last ?? entry) − stop). It is null as soon as one position has no stop or
 * cannot be valued (as in freeCash). entries7 counts the positions dated within the last 7 Bucharest days.
 * Every position counts here, BVB holdings included: the risk and the pace are the owner's, wherever
 * a position is held (freeCash leaves BVB holdings out of the XTB cash only).
 * (kb is accepted for the same signature as freeCash; nothing here depends on it.)
 */
export function heldRisk(ctx, kb) {
  const today = todayNum(nowOf(ctx));
  let total = 0;
  let known = true;
  let entries7 = 0;
  const no_stop = [];
  const by_symbol = {};
  for (const h of heldPositions(ctx)) {
    if (h.stop == null) no_stop.push(h.symbol);
    if (h.risk == null) known = false;
    else total += h.risk;
    const before = Object.hasOwn(by_symbol, h.symbol) ? by_symbol[h.symbol] : 0;
    by_symbol[h.symbol] = before == null || h.risk == null ? null : before + h.risk;
    const d = dayNum(h.p.date);
    if (d != null && today != null && d >= today - 6) entries7 += 1;
  }
  return { open_risk_acc: known ? total : null, no_stop, entries7, by_symbol };
}

// ---- correlation ------------------------------------------------------------------------------------

function closesByTime(bars) {
  if (!isObj(bars) || !Array.isArray(bars.t) || !Array.isArray(bars.c)) return null;
  const m = new Map();
  for (let k = 0; k < bars.t.length && k < bars.c.length; k++) {
    if (fin(bars.t[k]) && fin(bars.c[k]) && bars.c[k] > 0) m.set(bars.t[k], bars.c[k]);
  }
  return m;
}

/**
 * Pearson correlation of the daily log returns of two bar series ({t, c}), aligned on the timestamps
 * both have (so crypto's weekend bars drop out), over the last `days` returns. null below `minOverlap`
 * common returns, without variation, or without bars.
 */
export function correlation(barsA, barsB, opts = {}) {
  const days = fin(opts?.days) ? Math.floor(opts.days) : 60;
  const minOverlap = fin(opts?.minOverlap) ? opts.minOverlap : 40;
  const a = closesByTime(barsA);
  const b = closesByTime(barsB);
  if (!a || !b) return null;
  const ts = [...a.keys()].filter((t) => b.has(t)).sort((x, y) => x - y);
  const ra = [];
  const rb = [];
  for (let k = 1; k < ts.length; k++) {
    ra.push(Math.log(a.get(ts[k]) / a.get(ts[k - 1])));
    rb.push(Math.log(b.get(ts[k]) / b.get(ts[k - 1])));
  }
  const n = Math.min(ra.length, Math.max(0, days));
  if (n < 2 || n < minOverlap) return null;
  const xa = ra.slice(ra.length - n);
  const xb = rb.slice(rb.length - n);
  const ma = xa.reduce((s, x) => s + x, 0) / n;
  const mb = xb.reduce((s, x) => s + x, 0) / n;
  let sab = 0;
  let saa = 0;
  let sbb = 0;
  for (let k = 0; k < n; k++) {
    const da = xa[k] - ma;
    const db = xb[k] - mb;
    sab += da * db;
    saa += da * da;
    sbb += db * db;
  }
  if (!(saa > 0 && sbb > 0)) return null;
  return Math.max(-1, Math.min(1, sab / Math.sqrt(saa * sbb)));
}

// The correlation of the candidate with each held symbol other than its own: [{symbol, rho | null}];
// rho is null while a held position's inst file (ctx.heldInsts) or the candidate's bars are missing.
function heldCorrelations(input, ctx, K) {
  const T = K.thresholds;
  const held = new Set(arr(ctx?.positions).filter(isObj).map((p) => str(p.symbol)));
  const symbols = [...held].filter((s) => s && s !== input.symbol);
  return symbols.map((symbol) => ({
    symbol,
    rho: correlation(input.bars, heldInst(ctx, symbol)?.bars, { days: T.corr_days, minOverlap: T.corr_min_overlap }),
  }));
}

// ---- market mood and earnings -------------------------------------------------------------------------

const MOODS = new Set(["liniste", "prudenta", "pericol"]);

// The market mood, the newer of live.mood and latest.mood: "liniste" | "prudenta" | "pericol" | null.
function moodOf(ctx) {
  const pick = (m) => (MOODS.has(fold(m?.level)) ? fold(m.level) : null);
  const fromLive = pick(ctx?.live?.mood);
  const fromLatest = pick(ctx?.latest?.mood);
  if (!fromLive) return fromLatest;
  if (!fromLatest) return fromLive;
  const tLive = toMs(ctx.live.mood.t ?? ctx.live.updated_at);
  const tLatest = toMs(ctx.latest.generated_at);
  return tLive != null && (tLatest == null || tLive >= tLatest) ? fromLive : fromLatest;
}

// The next earnings date: the instrument's own (T13) while it is today or later, else the nearest upcoming live.earnings entry
// for the symbol; null when unknown (the T12 `earnings` flag carries no date). A date that has passed is not the next one: the
// instrument file is older than it, so it is ignored and the next report counts as unknown (the events gate then fails closed).
function earningsDate(input, ctx) {
  const today = todayNum(nowOf(ctx));
  if (today == null) return null;
  const own = dayNum(input?.earnings?.date);
  if (own != null && own >= today) return input.earnings.date;
  let best = null;
  for (const e of arr(ctx?.live?.earnings)) {
    const d = isObj(e) && e.symbol === input?.symbol ? dayNum(e.date) : null;
    if (d != null && d >= today && (best == null || d < dayNum(best))) best = e.date;
  }
  return best;
}

// Bucharest calendar days from today to the next earnings date; null when unknown.
function earningsDays(input, ctx) {
  const d = dayNum(earningsDate(input, ctx));
  const today = todayNum(nowOf(ctx));
  return d == null || today == null ? null : d - today;
}

// ---- the recommended size ---------------------------------------------------------------------------

// Round down to a power-of-ten step (0,01; 0,0001; 1), tolerant of float noise like sizing.positionSize.
function floorStep(x, step) {
  if (!fin(x) || x <= 0) return 0;
  const f = 10 ** (step >= 1 ? 0 : Math.max(0, Math.round(-Math.log10(step))));
  return Math.floor(x * f + 1e-9) / f;
}

const SIZED = new Set(["real", "cfd_only", "none_at_broker"]);

/**
 * The one recommended quantity (spec §3.4), used by the calculator, the steps, Azi and the prompt:
 * -> {verb: "buy"|"theoretical", reason: null|"crypto"|"bvb", ideal_qty, V, loss, pct_acc, stop_pct,
 *     risk_acc, qty, value, rec_loss, half: null|"rezultate"|"pericol"|"corelatie", half_sym (the held symbol it moves with),
 *     limited_by: "ideal"|"cash"|"half", fits, fit_qty, fit_value, fit_loss, half_qty, free, step, value_inst, ed}
 * ideal_qty comes from the stop (sizing.positionSize, never capped by the account); qty is the smaller
 * of it and fit_qty, what the free cash (its fit_share, J2, never above 1) buys after the conversion fee
 * and the local buy tax, halved within 14 days of earnings (or with the `earnings` flag), in a PERICOL
 * market, or next to a held position that moves alike (correlation ≥ 0,7). Money is in the account
 * currency; value_inst = qty × entry in the quote currency; ed = days to the earnings date (null when
 * unknown). fits = fit_qty ≥ ideal_qty: the ideal size fits at the cost fit_qty counts, fee and tax
 * included. The leverage answer reads it rather than spec §3.4's V ≤ fit_share × free, which leaves
 * the fee and the tax out: it never says the size fits while the cash buys less.
 * Crypto and BVB get the same numbers as "theoretical"; context, proxy, inverse and forex get null, as
 * does a plan without an entry or a stop below it, a missing account or risk, or a missing FX rate.
 */
export function recommendedSize(input, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const { kind } = vehicle(i, ctx, K);
  const plan = i.plan;
  if (!SIZED.has(kind) || !isObj(plan) || !fin(plan.entry) || !fin(plan.stop)) return null;
  const { account, risk, ccy } = accountOf(ctx);
  const fx = ctx?.latest?.fx;
  const entry = plan.entry;
  const rpu = entry - plan.stop;
  const cur = i.cur;
  const step = qtyStep(i.cls);
  const size0 = positionSize({ account, accountCcy: ccy, riskPct: risk, riskPerUnit: rpu, entry, instCcy: cur, fx, step });
  if (!size0) return null;
  const toAcc = (x) => convert(x, cur, ccy, fx);

  const T = K.thresholds;
  const ideal_qty = size0.idealQty;
  const { free } = freeCash(ctx, K);
  const share = Math.min(1, T.fit_share); // applied here only; fits follows fit_qty
  const fxFee = execSettings(ctx?.settings).heldCcys.has(unitOf(cur).base) ? 0 : K.costs.fx_conversion_pct / 100;
  const buyTax = i.cls === "stock_eu" ? (finOrNull(own(K.costs.buy_tax_pct, suffixOf(i.symbol))) ?? 0) / 100 : 0;
  const fit_qty = floorStep(convert(free * share, ccy, cur, fx) / (entry * (1 + fxFee + buyTax)), step);
  const half_qty = floorStep(ideal_qty / 2, step);

  const ed = earningsDays(i, ctx);
  let half = null;
  let half_sym = null;
  if ((ed != null && ed >= 0 && ed <= T.earnings_half_days) || arr(i.flags).includes("earnings")) half = "rezultate";
  else if (moodOf(ctx) === "pericol") half = "pericol";
  else {
    const similar = heldCorrelations(i, ctx, K).filter((c) => c.rho != null && c.rho >= T.corr_min).sort((a, b) => b.rho - a.rho);
    if (similar.length) [half, half_sym] = ["corelatie", similar[0].symbol];
  }

  const capped = Math.min(ideal_qty, fit_qty);
  const qty = half ? Math.min(capped, half_qty) : capped;
  const limited_by = half && half_qty < capped ? "half" : fit_qty < ideal_qty ? "cash" : "ideal";
  const theoretical = kind === "cfd_only" ? "crypto" : kind === "none_at_broker" ? "bvb" : null;
  const V = toAcc(ideal_qty * entry);
  return {
    verb: theoretical ? "theoretical" : "buy",
    reason: theoretical,
    ideal_qty,
    V,
    loss: toAcc(ideal_qty * rpu),
    pct_acc: (V / account) * 100,
    stop_pct: (rpu / entry) * 100,
    risk_acc: size0.riskAmountAcc,
    qty,
    value: toAcc(qty * entry),
    rec_loss: toAcc(qty * rpu),
    half,
    half_sym,
    limited_by,
    fits: fit_qty >= ideal_qty,
    fit_qty,
    fit_value: toAcc(fit_qty * entry),
    fit_loss: toAcc(fit_qty * rpu),
    half_qty,
    free,
    step,
    value_inst: qty * entry,
    ed,
  };
}

// ---- the leverage decision --------------------------------------------------------------------------------
// leverageAdvice answers "is leverage worth it on this idea?" without judgement calls (spec §3). The order: the verdict and
// the vehicle, a valid stop, an exchange rate, the risk, "no need" when the right size fits in the free cash, then the 15
// gates in table order. The first failing gate gives NU, with its reason; POATE needs every gate to pass. An unknown input
// never passes a gate. The texts come from kb.levier; the numbers are formatted through format.js.

const GATE_IDS = Object.freeze([
  "owner_cfd", "experience", "owner_lev", "probation", "credible", "events", "vol", "liquid", "portfolio", "theme", "pace",
  "min_size", "cost", "exposure", "margin",
]);
const OWNER_GATES = new Set(["owner_cfd", "experience", "owner_lev", "probation"]);
// With the CFDs off these three only restate that they are off: never a clause and never a row (spec §3.5).
const CFD_ONLY_GATES = new Set(["min_size", "exposure", "margin"]);
// The kb.levier.reasons entry that holds a gate's cond_ro (its row in the checklist), and the label of a variant without its own.
const BASE_REASON = Object.freeze({
  experience: "experience.none", probation: "probation.none", events: "events.earnings", vol: "vol.atr", portfolio: "portfolio.nostop",
});
const EPS = 1e-9;
const FUTURE_SLACK_MS = 5 * 60_000;

const le = (a, b) => fin(a) && fin(b) && a <= b + EPS; // a ≤ b; a missing side or NaN never passes

// A template with its {placeholders} filled; a name without a value stays as written, so a test sees it.
function fill(template, vars) {
  if (typeof template !== "string") return "";
  return template.replace(/\{(\w+)\}/g, (m, k) => (Object.hasOwn(vars, k) && vars[k] != null ? String(vars[k]) : m));
}
const reasonText = (L, key, field) => str(own(own(L.reasons, key), field));
const altText = (L, key, vars) => fill(own(L.alt, key), vars);

// An unsigned share of the account ("17%"), a distance ("5,9%"): never the signed format.pct.
const pctOf = (x) => (fin(x) ? `${num(x, 0)}%` : "—");
const pct1 = (x) => (fin(x) ? `${num(x, 1)}%` : "—");
/**
 * A figure that the same sentence compares with a limit ("~4,1% din cont, peste 4%"): rounded as usual to d decimals, but never shown equal
 * to a limit it is over, so the two numbers cannot contradict each other (4,04 reads "4,1", not "4").
 */
function shown(x, d, ...limits) {
  if (!fin(x)) return "—";
  const f = 10 ** d;
  let r = Math.round(x * f + 1e-9) / f;
  for (const limit of limits) if (x > limit + EPS && r <= limit + EPS) r = Math.round((limit + 1 / f) * f) / f;
  return trimNum(r, d);
}
/**
 * The total open risk as the owner reads it ("4,1%"), the one way it is written in the leverage reasons, the portfolio row and the summary of
 * Pozițiile mele: rounded to a decimal, never shown equal to the gate (4%), the warning (4%) or the alarm (5%) it is over, so a figure like
 * 5,04 does not read "5%" in one row and "5,1%" in another.
 */
const totalRiskText = (x, T) => `${shown(x, 1, T.total_risk_max_pct, T.total_risk_warn_pct, T.total_risk_alarm_pct)}%`;
// "azi", "mâine", "în 3 zile", "în 20 de zile"
export const whenText = (days) => (days === 0 ? "azi" : days === 1 ? "mâine" : `în ${plural(days, "zi", "zile")}`);
const isoOfDay = (n) => new Date(n * 86400000).toISOString().slice(0, 10);

/**
 * The economic calendar for a currency: {fresh, event}. It is fresh while live.meta.calendar_ok_at is under
 * calendar_fresh_hours old (a clock a few minutes ahead is tolerated; a date further ahead is not fresh), and
 * `event` is true when it holds an impact-3 event of `base` today or tomorrow (Bucharest days).
 */
function calendarOf(ctx, base, K) {
  const live = ctx?.live;
  const at = toMs(live?.meta?.calendar_ok_at);
  const now = nowOf(ctx);
  const fresh = at != null && Array.isArray(live?.calendar) && now - at >= -FUTURE_SLACK_MS && now - at < K.thresholds.calendar_fresh_hours * 3600000;
  if (!fresh) return { fresh: false, event: false };
  const today = todayNum(now);
  const event = live.calendar.some((e) => {
    if (!isObj(e) || Number(e.impact) !== 3 || str(e.cur).toUpperCase() !== base) return false;
    const day = todayNum(toMs(e.t));
    return day != null && today != null && (day === today || day === today + 1);
  });
  return { fresh: true, event };
}

// The money held in positions of the XTB account, real shares and CFDs alike, at their value (BVB holdings sit elsewhere).
function xtbValue(ctx) {
  return heldPositions(ctx).reduce((sum, h) => (h.bvb || h.value == null ? sum : sum + h.value), 0);
}

// What the held positions mean for the candidate: the open risk, the cash, and the overlap with positions that move alike.
function portfolioFacts(i, ctx, K, size) {
  const T = K.thresholds;
  const { account } = accountOf(ctx);
  const held = heldRisk(ctx, K);
  const cash = freeCash(ctx, K);
  const loss = size.loss;
  const ok = fin(account) && account > 0;
  const corrs = heldCorrelations(i, ctx, K);
  const known = corrs.every((c) => c.rho != null);
  const similar = corrs.filter((c) => c.rho != null && c.rho >= T.corr_min);
  // a position already held in the candidate's own symbol moves exactly like it (ρ = 1): its risk counts in the theme and it is named
  if (heldFor(ctx, i.symbol).length) similar.unshift({ symbol: i.symbol, rho: 1 });
  similar.sort((a, b) => b.rho - a.rho);
  let theme_risk = null;
  if (ok && known && similar.length) {
    const open = similar.reduce((s, c) => (s == null || held.by_symbol[c.symbol] == null ? null : s + held.by_symbol[c.symbol]), 0);
    theme_risk = open == null ? null : ((loss + open) / account) * 100;
  }
  return {
    held, cash, similar, known, theme_risk,
    total_risk: ok && held.open_risk_acc != null ? ((held.open_risk_acc + loss) / account) * 100 : null,
  };
}

const CFD_KEYS = ["key", "rate_long", "nights_exp", "nights_max", "fin_exp", "fin_max", "markup", "conv", "cost_max", "cost_R", "gain_t1",
  "cost_share", "thr", "min_value", "margin_min"];
const NUMBER_KEYS = ["stop_pct", "atr_pct", "risk", "risk_acc", "ideal_qty", "V", "pct_acc", "loss", "free", "fits", "qty", "value", "rec_loss",
  "half", "limited_by", "half_qty", "fit_qty", "fit_value", "fit_loss", "exposure", "total_risk", "theme_risk", "gap", "gap_loss", "gap_R",
  "gap_loss_fit"];
const emptyNumbers = () => ({
  ...Object.fromEntries(NUMBER_KEYS.map((k) => [k, null])), cfd: Object.fromEntries(CFD_KEYS.map((k) => [k, null])),
});

// The numbers of the recommended size, as the answer reports them.
function sizeNumbers(i, ctx, size) {
  return {
    ...emptyNumbers(),
    stop_pct: size.stop_pct, atr_pct: positiveOrNull(i.atr_pct), risk: accountOf(ctx).risk, risk_acc: size.risk_acc, ideal_qty: size.ideal_qty,
    V: size.V, pct_acc: size.pct_acc, loss: size.loss, free: size.free, fits: size.fits, qty: size.qty, value: size.value,
    rec_loss: size.rec_loss, half: size.half, limited_by: size.limited_by, half_qty: size.half_qty, fit_qty: size.fit_qty,
    fit_value: size.fit_value, fit_loss: size.fit_loss,
  };
}

/**
 * The CFD alternative priced on the ideal position V (spec §3.4, §3.8): financing for the expected and the longest hold,
 * the markup, the P/L conversion, the cost against the loss at the stop and against the first target's gain, the
 * threshold, the smallest CFD and the assumed margin. A value that cannot be known (no financing row for the quote
 * currency, no first target) stays null, and the gates read null as a failure.
 */
function cfdNumbers(i, ctx, K, size) {
  const T = K.thresholds;
  const plan = i.plan;
  const base = unitOf(i.cur).base;
  const key = own(own(K.classes, i.cls)?.cfd_fin_by_ccy, base);
  const row = typeof key === "string" ? own(K.financing.rates, key) : undefined;
  const rate_long = Array.isArray(row) && fin(row[0]) ? row[0] : null;
  const nights_exp = Math.round(K.hold.expected_sessions * K.hold.nights_per_session);
  const nights_max = Math.round(K.hold.max_sessions * K.hold.nights_per_session);
  const { V, loss } = size;
  const nightly = rate_long == null ? null : (V * rate_long) / 100;
  const markup = (V * K.stock_cfd.markup_pct) / 100;
  const gain_t1 = fin(plan.t1) && plan.t1 > plan.entry ? (V * (plan.t1 - plan.entry)) / plan.entry : null;
  const conv = unitOf(accountOf(ctx).ccy).base === base ? 0 : gain_t1 == null ? null : (gain_t1 * K.stock_cfd.pl_conversion_pct) / 100;
  const fin_max = nightly == null ? null : nightly * nights_max;
  const cost_max = fin_max != null && conv != null && gain_t1 != null ? fin_max + markup + conv : null;
  const avg = own(own(ctx?.scorecard, "by_class"), i.cls)?.avg_r;
  return {
    key: typeof key === "string" ? key : null,
    rate_long, nights_exp, nights_max,
    fin_exp: nightly == null ? null : nightly * nights_exp,
    fin_max, markup, conv, cost_max, gain_t1,
    cost_R: cost_max != null && loss > 0 ? cost_max / loss : null,
    cost_share: cost_max != null && gain_t1 > 0 ? (cost_max / gain_t1) * 100 : null,
    thr: fin(avg) && avg > 0 ? Math.min(T.cost_max_r, avg / 3) : T.cost_max_r,
    min_value: positiveOrNull(own(K.stock_cfd.min_value, base)),
    margin_min: (V * K.stock_cfd.margin_assumed_pct) / 100,
  };
}

// The smallest CFD on an index at XTB against the right size (spec §3.6 `vehicle`):
// -> {V, stop_pct, risk_acc, proxy: {key, min_acc, min_loss, min_pct, x}}; every value null when it cannot be priced.
function proxyNumbers(i, ctx, K) {
  const { account, risk, ccy } = accountOf(ctx);
  const plan = i.plan;
  const key = own(K.cfd_map, i.symbol);
  const contract = own(K.cfd_contracts, key);
  const stopOk = fin(plan.entry) && plan.entry > 0 && fin(plan.stop) && plan.stop < plan.entry;
  const stop_pct = stopOk ? ((plan.entry - plan.stop) / plan.entry) * 100 : null;
  const risk_acc = fin(account) && fin(risk) && account > 0 && risk > 0 ? (account * risk) / 100 : null;
  const V = stop_pct != null && risk_acc != null ? risk_acc / (stop_pct / 100) : null;
  const lot = isObj(contract) ? contract.min_lots * contract.lot_value * plan.entry : null;
  const min_acc = fin(lot) && lot > 0 ? convert(lot, contract.lot_ccy, ccy, ctx?.latest?.fx) : null;
  const priced = min_acc != null && V != null;
  const min_loss = priced ? (min_acc * stop_pct) / 100 : null;
  return {
    V, stop_pct, risk_acc,
    proxy: { key: typeof key === "string" ? key : null, min_acc, min_loss, min_pct: priced ? (min_loss / account) * 100 : null, x: priced ? min_acc / V : null },
  };
}

/**
 * The position the leverage question is about: the ideal size, or half of it when a halving applies (the halved size is the correct one then,
 * and a CFD would be priced on it, not on the ideal one). The same fields as the size, for that quantity: ideal_qty, V, loss, pct_acc, and `fits`,
 * which says whether the free cash buys that quantity. The size itself is returned when nothing is halved.
 */
function wantedSize(size) {
  const q = size.half ? Math.min(size.ideal_qty, size.half_qty) : size.ideal_qty;
  if (!(q < size.ideal_qty)) return size;
  const k = size.ideal_qty > 0 ? q / size.ideal_qty : 0;
  return { ...size, ideal_qty: q, V: size.V * k, loss: size.loss * k, pct_acc: size.pct_acc * k, fits: size.fit_qty >= q };
}

// Everything the gates, the texts and the calculation of a real instrument read, computed once. `vars` holds every placeholder
// the kb.levier texts use, already formatted.
function leverageFacts(i, ctx, K, size, veh) {
  const T = K.thresholds;
  const acc = accountOf(ctx);
  const S = execSettings(ctx?.settings);
  const plan = i.plan;
  const cls = i.cls;
  const base = unitOf(i.cur).base;
  // the portfolio side keeps the ideal loss, as spec §3.4 defines total_risk and theme_risk; the position and the CFD are the wanted one
  const facts = portfolioFacts(i, ctx, K, size);
  const want = wantedSize(size);
  const numbers = {
    ...sizeNumbers(i, ctx, want),
    cfd: cfdNumbers(i, ctx, K, want),
    exposure: fin(acc.account) && acc.account > 0 ? (xtbValue(ctx) + want.V) / acc.account : null,
    total_risk: facts.total_risk,
    theme_risk: facts.theme_risk,
  };
  const gap = Math.max(T.gap_stress_pct, T.gap_stop_mult * want.stop_pct);
  const gap_loss = (want.V * gap) / 100;
  Object.assign(numbers, { gap, gap_loss, gap_R: want.loss > 0 ? gap_loss / want.loss : null, gap_loss_fit: (size.fit_value * gap) / 100 });
  const cfd = numbers.cfd;
  const m = (x) => money(x, acc.ccy);
  const vars = {
    name: i.name || i.symbol || "", risk: shown(acc.risk, 2, T.risk_max_pct), V: m(want.V), pct: pctOf(want.pct_acc), loss: m(want.loss), free: m(size.free),
    qty: qtyText(size.qty, cls), value: m(size.value), rec_loss: m(size.rec_loss), step: stepText(cls), ideal_qty: qtyText(want.ideal_qty, cls),
    cost_max: m(cfd.cost_max), cost_share: pctOf(cfd.cost_share), thr_money: m(cfd.thr * want.loss),
    sessions_max: plural(K.hold.max_sessions, "zi de bursă", "zile de bursă"),
    x: shown(numbers.exposure, 2, S.max_lev_eff), max: trimNum(S.max_lev_eff, 2), margin_min: m(cfd.margin_min), min_value_text: money(cfd.min_value, base),
    total_risk: totalRiskText(numbers.total_risk, T), theme_risk: `${shown(numbers.theme_risk, 1, T.theme_risk_max_pct)}%`, sym: facts.similar[0]?.symbol ?? "",
    n_poz: plural(facts.held.entries7, "poziție nouă", "poziții noi"), atr: `${shown(numbers.atr_pct, 1, T.atr_pct_max)}%`,
    conf: i.confidence || "necunoscută", class_name: className(cls).toLowerCase(),
    gap: pctOf(numbers.gap), gap_loss: m(numbers.gap_loss), gap_R: trimNum(numbers.gap_R, 1), gap_loss_fit: m(numbers.gap_loss_fit),
  };
  return { i, ctx, K, L: isObj(K.levier) ? K.levier : {}, S, acc, plan, cls, base, size: want, facts, numbers, cfd, vars, m, veh };
}

// events: earnings (stocks) and the economic calendar -> the failing reason, or null
function eventsFailure(g) {
  const { i, ctx, K, cls, base } = g;
  const flags = arr(i.flags);
  if (STOCKS.has(cls)) {
    const ed = earningsDays(i, ctx);
    if (ed != null && ed >= 0 && ed <= K.thresholds.earnings_window_days) return { key: "events.earnings", when: whenText(ed) };
    if (flags.includes("earnings")) return { key: "events.earnings", when: "în curând" };
    if (ed == null && i.earnings?.checked !== true) return { key: "events.unknown" };
  }
  if (flags.includes("macro")) return { key: "events.macro" };
  const cal = calendarOf(ctx, base, K);
  if (!cal.fresh) return { key: "events.calendar" };
  return cal.event ? { key: "events.macro" } : null;
}

/** The 15 gates: {gate id: {key: reasons entry, ...the values its texts use}} for the failing ones; a missing input fails. */
function gateFailures(g) {
  const { i, ctx, K, S, plan, cls, size, facts, numbers, cfd } = g;
  const T = K.thresholds;
  const out = {};
  const today = todayNum(nowOf(ctx));
  const flags = arr(i.flags);
  // owner
  if (!S.cfd_ok) out.owner_cfd = { key: "owner_cfd" };
  const trade = dayNum(S.first_trade);
  const switched = dayNum(S.cfd_ok_at);
  // CFDs switched on without a date count like a missing first trade: they have not cooled off
  if (today == null || trade == null || switched == null) out.experience = { key: "experience.none" };
  else if (today - trade < T.experience_days) out.experience = { key: "experience.recent", date_ro: shortDate(isoOfDay(trade + T.experience_days)) };
  else if (today - switched < T.cooling_days) out.experience = { key: "experience.cooling", date_ro: shortDate(S.cfd_ok_at) };
  if (!(S.max_lev_eff > 1)) out.owner_lev = { key: "owner_lev" };
  const score = own(own(ctx?.scorecard, "by_class"), cls);
  const n = fin(score?.n) ? score.n : null;
  const avg = fin(score?.avg_r) ? score.avg_r : null;
  if (n == null || avg == null) out.probation = { key: "probation.none" };
  else if (n < T.probation_trades) out.probation = { key: "probation.few", n, avg: num(avg, 2) };
  else if (avg <= 0) out.probation = { key: "probation.negative", n, avg: num(avg, 2) };
  // trade
  if (i.confidence !== "ridicată") out.credible = { key: "credible" };
  const events = eventsFailure(g);
  if (events) out.events = events;
  const atr = numbers.atr_pct;
  if (atr == null) out.vol = { key: "vol.unknown" };
  else if (!le(atr, T.atr_pct_max) || flags.includes("volatil")) out.vol = { key: "vol.atr" };
  else if (moodOf(ctx) === "pericol") out.vol = { key: "vol.pericol" };
  else if (moodOf(ctx) == null) out.vol = { key: "vol.mood" };
  if (flags.includes("illiquid") || i.liquid === false) out.liquid = { key: "liquid" };
  else if (i.liquid !== true) out.liquid = { key: "liquid.unknown" };
  // portfolio
  if (facts.held.no_stop.length) out.portfolio = { key: "portfolio.nostop" };
  else if (facts.held.open_risk_acc == null || facts.cash.missing.length) out.portfolio = { key: "portfolio.unknown" };
  else if (!le(facts.total_risk, T.total_risk_max_pct)) out.portfolio = { key: "portfolio.over" };
  if (!facts.known || (facts.similar.length && facts.theme_risk == null)) out.theme = { key: "theme.unknown" };
  else if (facts.similar.length && !le(facts.theme_risk, T.theme_risk_max_pct)) out.theme = { key: "theme" };
  if (facts.held.entries7 > T.pace_max_entries) out.pace = { key: "pace" };
  // CFD: the smallest CFD is compared with the position in the quote currency, where XTB states it
  if (cfd.min_value == null) out.min_size = { key: "min_size.unknown" };
  else if (!((size.ideal_qty * plan.entry) / unitOf(i.cur).factor >= cfd.min_value)) out.min_size = { key: "min_size" };
  if (cfd.cost_R == null) out.cost = { key: "cost.unknown" };
  else if (!le(cfd.cost_R, cfd.thr)) out.cost = { key: "cost" };
  if (!le(numbers.exposure, S.max_lev_eff)) out.exposure = { key: "exposure" };
  if (!le(T.margin_cover * cfd.margin_min, size.free)) out.margin = { key: "margin" };
  return out;
}

// "Calculul": the figures behind the answer (a real instrument at CUMPĂRĂ)
function calcLines(g) {
  const { K, L, S, size, numbers, cfd, vars, m, ctx } = g;
  const f = (key, extra) => fill(own(L.calc, key), { ...vars, ...extra });
  const convPart = fin(cfd.conv) && cfd.conv > 0 ? f("conv_part_ro", { conv: m(cfd.conv) }) : "";
  const nights = (n) => plural(n, "noapte", "nopți");
  const lines = [f("size_ro"), f("stop_ro", { stop_pct: pct1(size.stop_pct) }), f("free_ro")];
  if (S.cfd_ok) {
    if (cfd.fin_max != null) {
      lines.push(f("fin_on_ro", { fin_exp: m(cfd.fin_exp), nights_exp: nights(cfd.nights_exp), fin_max: m(cfd.fin_max), nights_max: nights(cfd.nights_max) }));
    }
    lines.push(f("markup_on_ro", { markup: m(cfd.markup), conv_part: convPart }), f("margin_on_ro"));
  } else if (cfd.cost_max != null) {
    lines.push(f("cost_off_ro", { fin_max: m(cfd.fin_max), markup: m(cfd.markup), conv_part: convPart }));
  }
  if (cfd.cost_max != null) lines.push(f("gain_ro", { gain_t1: m(cfd.gain_t1), cost_R: num(cfd.cost_R, 2) }));
  lines.push(f("stress_ro"));
  const stale = todayNum(nowOf(ctx)) - dayNum(K.financing.as_of) > K.thresholds.stale_days;
  lines.push(f("footer_ro", { financing_as_of: shortDate(K.financing.as_of, true) }) + (stale ? ` ${str(own(L.calc, "stale_ro"))}` : ""));
  return lines;
}

// POATE: what to know before choosing the CFD anyway, and its steps (kb.levier.cfd_steps)
function cfdMaterial(g) {
  const { K, L, i, plan, cls, size, vars, veh } = g;
  const lines = [str(K.loss_share.text_ro), ...arr(L.poate_lines).map((t) => fill(t, vars))];
  const v = {
    ...vars, xtb_symbol: veh.xtb_symbol ?? (i.name || i.symbol), V_inst: amountText(size.ideal_qty * plan.entry, i.cur),
    stop: priceText(plan.stop, cls, i.cur), t1: priceText(plan.t1, cls, i.cur),
  };
  return { lines, steps: arr(L.cfd_steps).map((t) => fill(t, v)) };
}

/**
 * Is leverage worth it on this idea? (spec §3.5, §3.6)
 * -> {answer: "NU_E_CAZUL"|"NU"|"NU_E_NEVOIE"|"POATE", primary, clause, failing: [gate ids], visible, tone: "info"|"warn"|"strong",
 *     title_ro, text_ro (≤ 2 sentences), first_ro (what the card shows), why: {kind: "fits"|"reasons", rows: [{id, label_ro}],
 *     rest_ro (the alternative sentence, shown in "De ce?"), extra_ro: [lines]}, checklist: [{id, ok, cond_ro}] | null (CFDs on, gates
 *     evaluated), calc_ro: [lines] | null ("Calculul"), cfd_ro: {lines, steps} | null (POATE), numbers}
 * primary: "plan" | "kind" | "crypto" | "vehicle" | "stop" | "fx" | "risk" | a gate id | null (POATE, NU_E_NEVOIE). Without kb.levier
 * (the file not loaded) the answer is the same and the texts are empty strings.
 * Every figure comes from the one recommended size (recommendedSize), so `fits` counts the conversion fee and the buy tax. When the size is
 * halved (a report, PERICOL, a look-alike) the halved quantity is the correct one: ideal_qty, V, pct_acc, loss and `fits` of the numbers, "no
 * need", the calculation and the CFD of POATE (its lines and steps) are all about the half. A quantity of 0 (the risk buys less than one step)
 * is never "no need", and neither is a position whose cash could not be worked out (a holding left out of the free cash).
 */
export function leverageAdvice(input, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const L = isObj(K.levier) ? K.levier : {};
  const acc = accountOf(ctx);
  const veh = vehicle(i, ctx, K);
  const plan = isObj(i.plan) ? i.plan : null;
  const buy = i.verdict === "CUMPĂRĂ" && plan != null;
  const size = buy ? recommendedSize(i, ctx, K) : null;

  let numbers = emptyNumbers();
  const done = (answer, primary, o = {}) => ({
    answer,
    primary,
    clause: o.clause ?? null,
    failing: o.failing ?? [],
    visible: answer === "NU_E_CAZUL" ? primary === "fx" : primary !== "crypto",
    tone: answer === "POATE" ? "strong" : answer === "NU" && !OWNER_GATES.has(primary) && primary !== "risk" && primary !== "vehicle" ? "warn" : "info",
    title_ro: str(own(L.titles, answer)),
    text_ro: o.text_ro ?? "",
    first_ro: o.first_ro ?? o.text_ro ?? "",
    why: { kind: o.why_kind ?? "reasons", rows: o.rows ?? [], rest_ro: o.rest_ro ?? null, extra_ro: o.extra_ro ?? [] },
    checklist: o.checklist ?? null,
    calc_ro: o.calc_ro ?? null,
    cfd_ro: o.cfd_ro ?? null,
    numbers,
  });
  const cazul = (primary, key) => done("NU_E_CAZUL", primary, { text_ro: str(own(own(L.texts, "cazul"), key)) });
  // a reason sentence, then the alternative that follows it
  const nu = (primary, first, rest, o = {}) => done("NU", primary, { ...o, first_ro: first, text_ro: `${first} ${rest ?? ""}`.trim(), rest_ro: rest ?? null });

  // 1. the verdict and the plan, then the kind of vehicle
  if (!buy) return cazul("plan", i.verdict === "AȘTEAPTĂ" ? "W" : i.verdict === "VINDE" ? "S" : "N");
  if (size) numbers = sizeNumbers(i, ctx, size);
  const kind = veh.kind;
  if (kind === "none_at_broker") return cazul("kind", "bvb");
  if (kind === "context" || kind === "inverse" || kind === "forex") return cazul("kind", "kind");
  if (kind === "cfd_only") return nu("crypto", reasonText(L, "crypto", "sentence_ro"), altText(L, "crypto", {}));
  if (kind === "proxy") {
    const px = proxyNumbers(i, ctx, K);
    const { proxy } = px;
    numbers = {
      ...emptyNumbers(), V: px.V, stop_pct: px.stop_pct, risk_acc: px.risk_acc, risk: acc.risk, atr_pct: positiveOrNull(i.atr_pct), proxy,
      pct_acc: px.V != null && fin(acc.account) ? (px.V / acc.account) * 100 : null,
    };
    const key = proxy.min_acc == null || px.V == null ? "vehicle.unknown" : proxy.min_acc > px.V ? "vehicle.min" : "vehicle.policy";
    const p1 = veh.proxies[0];
    const m = (x) => money(x, acc.ccy);
    const vars = {
      name: i.name || i.symbol, cfd_name: proxy.key ?? "", min_acc: m(proxy.min_acc), min_loss: m(proxy.min_loss),
      // compared with the risk in the same sentence: never "1,0% din cont, nu 1%"
      min_pct: fin(proxy.min_pct) ? `${shown(proxy.min_pct, 1, acc.risk)}%` : "—",
      risk: shown(acc.risk, 2, K.thresholds.risk_max_pct), etf_kind: str(p1?.kind).toUpperCase(), p1: str(p1?.yahoo),
    };
    return nu("vehicle", fill(reasonText(L, key, "sentence_ro"), vars), altText(L, "vehicle", vars));
  }

  // 2. the stop, the exchange rate, the risk (a real instrument from here on)
  if (!(fin(plan.entry) && fin(plan.stop) && plan.stop < plan.entry)) return done("NU", "stop", { text_ro: reasonText(L, "stop", "sentence_ro") });
  if (!size) return cazul("fx", "fx");
  const g = leverageFacts(i, ctx, K, size, veh);
  numbers = g.numbers;
  const { S, vars, facts } = g;
  const want = g.size; // the position the answer is about: the ideal size, halved when a halving applies
  const T = K.thresholds;
  // what to do without leverage: the real reason when the quantity is 0 (the risk buys less than a step, the cash does, or half of it does), else the
  // case of the halving; and "fewer positions" when XTB positions tie up the cash that limits the size
  const alt = size.ideal_qty <= 0 ? fill(TXT.size.tiny, vars)
    : size.fit_qty <= 0 ? altText(L, "nofree", vars)
      : size.qty <= 0 ? fill(TXT.size.halfzero, vars)
        : altText(L, size.half ?? "default", vars);
  const fewer = !want.fits && size.limited_by === "cash" && facts.cash.real_open + facts.cash.cfd_margin > 0 ? [altText(L, "fewer", vars)] : [];
  // "no need" says it fits, so the position must fit and every holding must have been valued (a holding left out of the free cash would overstate it)
  const fits = want.fits && want.ideal_qty > 0 && facts.cash.missing.length === 0;

  if (!le(acc.risk, T.risk_max_pct)) {
    const rest = fits ? altText(L, "risk_fits", vars) : alt;
    return nu("risk", fill(reasonText(L, "risk", "sentence_ro"), vars), rest, { calc_ro: calcLines(g), extra_ro: fits ? [] : fewer });
  }
  if (fits) {
    const text = fill(own(L.texts, g.cfd.cost_max == null ? "nu_e_nevoie_nocost" : "nu_e_nevoie"), vars);
    return done("NU_E_NEVOIE", null, {
      text_ro: text, why_kind: "fits", calc_ro: calcLines(g), rows: [{ id: "fits", label_ro: fill(own(L.why, "fits_ro"), vars) }],
    });
  }

  // 3. the gates, in table order
  const fails = gateFailures(g);
  const failing = GATE_IDS.filter((id) => fails[id]);
  const primary = failing[0] ?? null;
  const checklist = S.cfd_ok ? GATE_IDS.map((id) => ({ id, ok: !fails[id], cond_ro: fill(reasonText(L, BASE_REASON[id] ?? id, "cond_ro"), vars) })) : null;
  const calc_ro = calcLines(g);
  if (primary == null) {
    return done("POATE", null, { text_ro: fill(own(L.texts, "poate"), vars), failing, checklist, calc_ro, cfd_ro: cfdMaterial(g) });
  }

  const withVars = (id) => ({ ...vars, ...fails[id] });
  let first = fill(reasonText(L, fails[primary].key, "sentence_ro"), withVars(primary));
  // an owner reason is followed by the first other failing one: "…, iar aici {clause}."
  const clause = OWNER_GATES.has(primary) ? failing.find((id) => !OWNER_GATES.has(id) && (S.cfd_ok || !CFD_ONLY_GATES.has(id))) ?? null : null;
  if (clause) first = `${first.replace(/\.$/, "")}${fill(str(L.owner_clause), { clause: fill(reasonText(L, fails[clause].key, "clause_ro"), withVars(clause)) })}.`;
  const rowIds = S.cfd_ok ? failing : failing.filter((id) => id === "owner_cfd" || (!OWNER_GATES.has(id) && !CFD_ONLY_GATES.has(id)));
  const rows = rowIds.map((id) => ({
    id, label_ro: fill(reasonText(L, fails[id].key, "label_ro") || reasonText(L, BASE_REASON[id] ?? id, "label_ro"), withVars(id)),
  }));
  const reason = nu(primary, first, alt, { clause, failing, checklist, calc_ro, rows, extra_ro: fewer });
  // the cost reason is the one with two sentences: the alternative then waits in "De ce?"
  if (primary === "cost") reason.text_ro = first;
  return reason;
}

// ---- the tips catalogue (spec §2) ---------------------------------------------------------------------------
// Every Romanian text of a tip lives in execution.json (`tips.<id>`, `steps`, `portfolio`, `levier.azi_ro`); the functions below
// decide WHEN a tip applies and fill its placeholders: amounts through format.money, quote prices through priceText, quantities
// through claude.qtyText, counts through format.plural. The few fragments the file does not hold are in TXT.

const TXT = Object.freeze({
  soon: "în curând",
  unknown: "necunoscut",
  raise: " sau îl ridici la {sell_stop}",
  level: "Dacă vrei să știi când prețul ajunge la {level} (cea mai apropiată rezistență), pune o alertă în xStation; o vezi doar în aplicația XTB.",
  market_us: "Bursa americană",
  market_city: "Bursa din {city_ro}",
  // the same title as portfolio's ritm when "{n_poz} în 7 zile" would be longer than 6 words ("20 de poziții noi în 7 zile")
  ritm_long: "{n_poz} într-o săptămână",
  // Azi: the size line of an idea (spec §5.2)
  size: {
    context: "Doar pentru context: nu se cumpără direct",
    crypto: "La XTB e doar CFD: sari peste (mărime teoretică ~{qty})",
    bvb: "Nu se poate la XTB (BVB): mărime teoretică ~{qty}",
    pericol: "Azi mai bine aștepți. Dacă totuși cumperi: ~{qty} (risc {rec_loss}, jumătate din mărime).",
    buy: "Cumperi ~{qty} (risc {rec_loss})",
    cash: " · limitat de banii liberi",
    rezultate: " · jumătate: rezultate financiare",
    corelatie: " · jumătate: seamănă cu o poziție din portofoliu",
    tiny: "Cu riscul tău, cantitatea ar fi sub {step}: prea mică pentru acest instrument.",
    halfzero: "Jumătate din mărime ar ieși sub {step}: prea puțin ca să intri acum.",
    nofree: "Banii liberi nu ajung nici pentru {step}: sari peste.",
  },
});

const SEVERITIES = Object.freeze(["avertisment", "atenție", "info"]);
const sevRank = (s) => {
  const k = SEVERITIES.indexOf(s);
  return k < 0 ? SEVERITIES.length : k;
};
/** Severity first (avertisment, atenție, info), then the rank of the file. */
const byPriority = (a, b) => sevRank(a.severity) - sevRank(b.severity) || a.rank - b.rank;
const worst = (tips) => tips.reduce((w, t) => (sevRank(t.severity) < sevRank(w) ? t.severity : w), "info");

/**
 * A tip of execution.json with its placeholders filled:
 * {id, variant?, severity, tier, rank, title_ro, text_ro, lesson, href?, azi_ro?, action_ro?}.
 * `o.variant` picks one of the file's variants (its own title and text when it has them), `o.severity` and `o.title` override the
 * file's (the severity of rezultate and risc_total depends on the date and the level). null when the file lacks the tip or the variant.
 */
function tipOf(K, id, vars = {}, o = {}) {
  const t = own(K.tips, id);
  if (!isObj(t)) return null;
  const v = o.variant == null ? null : own(t.variants, o.variant);
  if (o.variant != null && !isObj(v)) return null;
  const f = (s) => fill(s, vars);
  const tip = {
    id,
    ...(o.variant == null ? {} : { variant: o.variant }),
    severity: o.severity ?? t.severity,
    tier: t.tier,
    rank: t.rank,
    title_ro: f(o.title ?? v?.title_ro ?? t.title_ro),
    text_ro: f(v?.text_ro ?? t.text_ro).trim(),
    lesson: t.lesson ?? null,
  };
  if (t.href) tip.href = t.href;
  if (t.azi_ro) tip.azi_ro = f(t.azi_ro);
  if (t.action_ro) tip.action_ro = f(t.action_ro);
  return tip;
}

/** A lesson of execution.json: {id, title_ro} | null (the views write „Lecția: {title_ro}” and link it). */
export function lessonOf(kb, id) {
  const l = arr(kbOf(kb).lessons).find((x) => isObj(x) && x.id === id);
  return l && str(l.title_ro) ? { id: l.id, title_ro: l.title_ro } : null;
}

/** One tip of the file rendered with the caller's values (tests and views that already hold them); null for an unknown id or variant. */
export function renderTip(id, vars, kb, variant = null) {
  return tipOf(kbOf(kb), id, isObj(vars) ? vars : {}, { variant });
}

const heldFor = (ctx, symbol) => (str(symbol) ? arr(ctx?.positions).filter((p) => isObj(p) && p.symbol === symbol) : []);
const isBuy = (i) => i.verdict === "CUMPĂRĂ";
const money0 = (ctx) => (x) => money(x, accountOf(ctx).ccy);

// Round down to the step, as floorStep, for a held quantity: {half, rest}. Below two steps the whole quantity is "half".
function halves(qty, cls) {
  if (!fin(qty) || qty <= 0) return { half: 0, rest: 0 };
  const step = qtyStep(cls);
  const decimals = step >= 1 ? 0 : Math.max(0, Math.round(-Math.log10(step)));
  const half = qty >= 2 * step - EPS ? floorStep(qty / 2, step) : qty;
  const f = 10 ** decimals;
  return { half, rest: Math.round((qty - half) * f) / f };
}

// "Bursa americană", "Bursa din Frankfurt"; null when the exchange has no session in the file
function marketOf(exchange, K) {
  const s = own(K.sessions, exchange);
  if (!isObj(s)) return null;
  return exchange === "US" ? TXT.market_us : fill(TXT.market_city, { city_ro: str(s.city_ro) });
}

// Earnings for the information tips (permissive): a known date within the window, or only the T12 flag -> {ed, date, flagOnly}, else null.
function earningsFacts(i, ctx, K) {
  const ed = earningsDays(i, ctx);
  const dated = ed != null && ed >= 0 && ed <= K.thresholds.earnings_window_days;
  if (!dated && !arr(i.flags).includes("earnings")) return null;
  return { ed: dated ? ed : null, date: dated ? earningsDate(i, ctx) : null, flagOnly: !dated };
}

// The radar runs when live.updated_at is fresh, Telegram alerts are on and the "target" alert type is chosen.
function radarOn(ctx, K) {
  const at = toMs(ctx?.live?.updated_at);
  const age = at == null ? null : nowOf(ctx) - at;
  const alerts = isObj(ctx?.settings?.alerts) ? ctx.settings.alerts : {};
  return age != null && age >= -FUTURE_SLACK_MS && age < K.thresholds.radar_fresh_minutes * 60000 && alerts.telegram === true
    && arr(alerts.types).includes("target");
}

// ---- short ----

/**
 * The short row (spec §2.4): VINDE and held -> short_detinut, its variant from the advice of the most urgent held position
 * (iesi, pastreaza, other); VINDE and not held -> short_nu; any other verdict -> null. The app never proposes opening a short.
 */
export function shortAdvice(input, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  if (i.verdict !== "VINDE") return null;
  const held = heldFor(ctx, i.symbol);
  const px = (x) => priceText(x, i.cls, i.cur);
  const inst = { class: i.cls, last: i.last, atr: i.atr, bars: i.bars, levels: { zones: arr(i.zones) }, advice: { verdict: i.verdict, confidence: i.confidence } };
  const urgent = held
    .map((p) => advisePosition(p, inst))
    .filter(Boolean)
    .sort((a, b) => ACTIONS.indexOf(a.action) - ACTIONS.indexOf(b.action))[0];
  if (!urgent) return tipOf(K, "short_nu");
  const variant = urgent.action === "IEȘI" ? "iesi" : urgent.action === "PĂSTREAZĂ" ? "pastreaza" : "other";
  // the consultant's sell-note level (last − 1 × ATR) is offered only above the stop that is already set
  const sellStop = fin(i.last) && positiveOrNull(i.atr) != null ? i.last - i.atr : null;
  const raise = sellStop != null && fin(urgent.stopNow) && sellStop > urgent.stopNow ? fill(TXT.raise, { sell_stop: px(sellStop) }) : "";
  return tipOf(K, "short_detinut", { action: urgent.action, stop_now: px(urgent.stopNow), raise }, { variant });
}

// ---- orders and steps ----

/**
 * "Dacă hotărăști să intri:" (spec §2.5): the five steps for a real share or ETF at CUMPĂRĂ with a recommended quantity above 0,
 * and the note about the target alert (alerta_tinta, "radar" when the radar runs and Telegram alerts the target, else "xstation").
 * -> {title_ro, steps_ro: [find, buy, stop, cancel, target], note: tip} | null (crypto, BVB, proxy, other verdicts, no quantity).
 * The buy step is the earnings form when the size is halved for the report; with the open time unknown the whole span
 * „după {open30} (ora României)” becomes „după prima jumătate de oră de la deschidere”.
 */
export function orderSteps(input, size, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const S = own(K.steps, "real");
  const plan = isObj(i.plan) ? i.plan : null;
  const veh = vehicle(i, ctx, K);
  if (!isBuy(i) || veh.kind !== "real" || !isObj(S) || !plan || !fin(plan.entry) || !fin(plan.stop) || !isObj(size) || !(size.qty > 0)) return null;
  const px = (x) => priceText(x, i.cls, i.cur);
  const symbol = veh.xtb_symbol;
  const find = i.cls === "etf" ? (symbol ? S.find_etf : S.find_other) : symbol ? S.find_stock : S.find_none;
  const earnings = size.half === "rezultate";
  const facts = earnings ? earningsFacts(i, ctx, K) : null;
  const times = marketTimes(i.exchange, nowOf(ctx), K);
  let buy = earnings ? S.buy_earnings : S.buy;
  const span = "după {open30} (ora României)";
  buy = times ? buy : str(buy).replace(span, str(S.buy_no_time));
  const vars = {
    xtb_symbol: symbol ?? "", open30: times?.open30 ?? "", stop: px(plan.stop), entry: px(plan.entry), qty: qtyText(size.qty, i.cls), t1: px(plan.t1),
    earnings_ro: facts?.date ? shortDate(facts.date) : TXT.soon,
    entry_alt_part: fin(plan.entry_alt) ? fill(S.entry_alt_part, { entry_alt: px(plan.entry_alt) }) : "",
  };
  return {
    title_ro: str(own(K.steps, "title_ro")),
    steps_ro: [fill(find, vars), fill(buy, vars), fill(S.stop, vars), fill(S.cancel, vars), fill(S.target, vars)],
    note: tipOf(K, "alerta_tinta", { t1: vars.t1 }, { variant: radarOn(ctx, K) ? "radar" : "xstation" }),
  };
}

// ---- timing ----

// The quantity of a halving line: the recommended quantity when a halving applies (it can be below the half when the free cash limits it), so
// the steps, the size line and the tips name one number; else the half the size would have.
const halfShown = (size) => (size?.half ? size.qty : size?.half_qty);

function rezultateTip(i, ctx, K, size, held) {
  if (!STOCKS.has(i.cls) || (!isBuy(i) && !held.length)) return null;
  const facts = earningsFacts(i, ctx, K);
  if (!facts) return null;
  const near = facts.flagOnly || facts.ed <= K.thresholds.earnings_half_days;
  const heldQty = held.reduce((s, p) => s + (positiveOrNull(p.qty) ?? 0), 0);
  const vars = {
    when: facts.flagOnly ? TXT.soon : whenText(facts.ed),
    date_ro: facts.flagOnly ? TXT.soon : shortDate(facts.date),
    half_qty: qtyText(halfShown(size), i.cls),
    half: qtyText(halves(heldQty, i.cls).half, i.cls),
  };
  return tipOf(K, "rezultate", vars, {
    variant: held.length ? "held" : near ? "buy_near" : "buy_far",
    severity: near ? "avertisment" : "atenție",
    title: facts.flagOnly ? own(K.tips, "rezultate")?.title_flag_ro : undefined,
  });
}

function macroTip(i, ctx, K, held) {
  if (!isBuy(i) && !held.length) return null;
  const base = unitOf(i.cur).base;
  if (!arr(i.flags).includes("macro") && !calendarOf(ctx, base, K).event) return null;
  return tipOf(K, "macro", { us_data: marketTimes("US", nowOf(ctx), K)?.us_data ?? "—" }, { variant: base === "USD" ? "usd" : "other" });
}

/**
 * The tips about the moment (spec §2.6), for a buy idea or a held position: rezultate (avertisment within 14 days or with only the
 * flag, atenție within 28; variants buy_near, buy_far, held), macro (a flag, or an impact-3 event of the quote currency today or
 * tomorrow in a fresh calendar; variants usd and other), pericol, deschidere and ore_extinse. Each carries its action_ro.
 */
export function timingTips(input, size, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const held = heldFor(ctx, i.symbol);
  const real = vehicle(i, ctx, K).kind === "real";
  const out = [];
  if (real) out.push(rezultateTip(i, ctx, K, size, held), macroTip(i, ctx, K, held));
  if (real && isBuy(i)) {
    const times = marketTimes(i.exchange, nowOf(ctx), K);
    if (isObj(size) && moodOf(ctx) === "pericol") out.push(tipOf(K, "pericol", { half_qty: qtyText(halfShown(size), i.cls) }));
    if (times) out.push(tipOf(K, "deschidere", { market: marketOf(i.exchange, K), open: times.open, open30: times.open30 }));
    const us = i.cls === "stock_us" && isObj(size) && size.qty > 0 ? marketTimes("US", nowOf(ctx), K) : null;
    if (us) out.push(tipOf(K, "ore_extinse", { us_open: us.open, us_close: us.close }));
  }
  return out.filter(Boolean);
}

// ---- currency, fractions, taxes ----

/**
 * The sub-account tips (spec §2.7) for a real instrument at CUMPĂRĂ: valuta_subcont when the quote currency has a sub-account that is
 * not the main currency; valuta_conversie when it has none (~1% round trip on the recommended position, against the money risked).
 */
export function currencyTips(input, size, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  if (!isBuy(i) || vehicle(i, ctx, K).kind !== "real") return [];
  const base = unitOf(i.cur).base;
  const S = execSettings(ctx?.settings);
  if (S.heldCcys.has(base)) {
    return base === unitOf(accountOf(ctx).ccy).base ? [] : [tipOf(K, "valuta_subcont", { ccy: base })].filter(Boolean);
  }
  if (!isObj(size) || !(size.qty > 0) || !fin(size.value)) return [];
  const fee = (2 * K.costs.fx_conversion_pct * size.value) / 100;
  return [tipOf(K, "valuta_conversie", { ccy: base, fee: money0(ctx)(fee), fee_share: pctOf(positiveOrNull(size.risk_acc) == null ? null : (fee / size.risk_acc) * 100) })].filter(Boolean);
}

/** A quantity below one whole share or unit of a stock or ETF (spec §2.8): fractiuni, else null. */
export function fractionalTip(input, size, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  if (!isBuy(i) || !isObj(size) || !(size.qty > 0 && size.qty < 1) || !(STOCKS.has(i.cls) || i.cls === "etf")) return null;
  return tipOf(K, "fractiuni", { qty: qtyText(size.qty, i.cls), unit_sg: STOCKS.has(i.cls) ? "acțiune" : "unitate" });
}

/**
 * Taxes and local costs (spec §2.12): impozit (real, proxy and crypto instruments; tier 2) and taxa_cumparare (a Paris, Milan, Madrid or
 * London stock: the buy tax of costs.buy_tax_pct on the recommended position).
 */
export function taxTips(input, size, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  const kind = vehicle(i, ctx, K).kind;
  const out = [];
  if (kind === "real" || kind === "proxy" || kind === "cfd_only") out.push(tipOf(K, "impozit"));
  const suffix = suffixOf(i.symbol);
  const rate = i.cls === "stock_eu" && kind === "real" ? finOrNull(own(K.costs.buy_tax_pct, suffix)) : null;
  if (rate != null && rate > 0 && isObj(size) && fin(size.value)) {
    out.push(tipOf(K, "taxa_cumparare", {
      pct: `${trimNum(rate, 1)}%`, amount: money0(ctx)((size.value * rate) / 100),
      country_ro: str(own(K.costs.buy_tax_country_ro, suffix)), big: str(own(K.costs.buy_tax_big_ro, suffix)),
    }));
  }
  return out.filter(Boolean);
}

// ---- the portfolio row ----

// "3 poziții noi în 7 zile"; "20 de poziții noi într-o săptămână" (the first form would be 7 words)
function ritmTip(K, n) {
  const n_poz = plural(n, "poziție nouă", "poziții noi");
  const tip = tipOf(K, "ritm", { n_poz });
  if (tip && tip.title_ro.split(/\s+/).length > 6) tip.title_ro = fill(TXT.ritm_long, { n_poz });
  return tip;
}

// The checks of „Portofoliul tău” that need no candidate (the held positions alone), or also the candidate's own risk, overlap and duplicate.
function portfolioTips(ctx, K, cand) {
  const T = K.thresholds;
  const acc = accountOf(ctx);
  const held = heldRisk(ctx, K);
  const m = money0(ctx);
  const items = {};
  if (held.no_stop.length) items.fara_stop = tipOf(K, "fara_stop", { n: held.no_stop.length });
  // the loss at the ideal size, as spec §3.4 defines total_risk and theme_risk (the same figures the leverage answer uses)
  const own_loss = fin(cand?.size?.loss) ? cand.size.loss : 0;
  // positions without a stop or a value are left out of the total (fara_stop and the summary say so)
  const openKnown = Object.values(held.by_symbol).filter(fin).reduce((a, b) => a + b, 0);
  const total = fin(acc.account) && acc.account > 0 ? ((openKnown + own_loss) / acc.account) * 100 : null;
  if (total != null && total > T.total_risk_warn_pct + EPS) {
    items.risc_total = tipOf(K, "risc_total", { total_risk: totalRiskText(total, T) }, { severity: total > T.total_risk_alarm_pct + EPS ? "avertisment" : "atenție" });
  }
  if (cand) {
    const similar = heldCorrelations(cand.input, ctx, K).filter((c) => c.rho != null && c.rho >= T.corr_min).sort((a, b) => b.rho - a.rho);
    if (similar.length && fin(acc.account) && acc.account > 0) {
      const open = similar.reduce((s, c) => s + (held.by_symbol[c.symbol] ?? 0), 0);
      items.corelatie = tipOf(K, "corelatie", { sym: similar[0].symbol, rho: num(similar[0].rho, 2), theme_risk: `${shown(((own_loss + open) / acc.account) * 100, 1, T.theme_risk_max_pct)}%` });
    }
  }
  if (held.entries7 >= T.pace_tip_entries) items.ritm = ritmTip(K, held.entries7);
  if (cand && isBuy(cand.input) && heldFor(ctx, cand.input.symbol).length) items.deja_detinut = tipOf(K, "deja_detinut", { risk: trimNum(acc.risk, 2) });
  const accountSetting = finOrNull(ctx?.settings?.account);
  if (accountSetting != null && freeCash(ctx, K).real_open > accountSetting) items.cont_vechi = tipOf(K, "cont_vechi", { account: m(accountSetting) });
  return items;
}

/** The items of „Portofoliul tău” in the file's order (kb.portfolio.order), the missing ones left out. */
const inOrder = (K, items) => arr(own(K.portfolio, "order")).map((id) => items[id]).filter(Boolean);

/**
 * One merged row for a buy idea (spec §2.11): fara_stop, risc_total (the held open risk plus this trade's, above 4% atenție, above 5%
 * avertisment), corelatie, ritm, deja_detinut, cont_vechi -> {severity, title_ro: "Portofoliul tău", items: [tip]} | null.
 * The row takes the highest severity of its items.
 */
export function portfolioRow(input, size, ctx, kb) {
  const K = kbOf(kb);
  const i = isObj(input) ? input : {};
  if (!isBuy(i) || vehicle(i, ctx, K).kind !== "real" || !isObj(size)) return null;
  const items = inOrder(K, portfolioTips(ctx, K, { input: i, size }));
  return items.length ? { severity: worst(items), title_ro: str(own(K.portfolio, "title_ro")), items } : null;
}

/**
 * Azi's „Pe scurt” line (spec §5.2): the held positions alone have no stop, risk above 4%, 3 or more entries in 7 days, or are worth more
 * than the account in Setări -> {tone: "warn" | "down" (an avertisment among them), text_ro: the titles joined by " · "} | null.
 */
export function portfolioTodo(ctx, kb) {
  const K = kbOf(kb);
  const all = portfolioTips(ctx, K, null);
  const items = inOrder(K, { fara_stop: all.fara_stop, risc_total: all.risc_total, ritm: all.ritm, cont_vechi: all.cont_vechi });
  if (!items.length) return null;
  return { tone: worst(items) === "avertisment" ? "down" : "warn", text_ro: items.map((t) => t.title_ro).join(" · ") };
}

// ---- one instrument: the card ---------------------------------------------------------------------------------

// The vehicle row: the tip of vehicle() with its kind, symbol and proxies (spec §2.2).
function vehicleRow(i, ctx, K, veh) {
  const base = unitOf(i.cur).base;
  const p1 = veh.proxies[0];
  const etc = own(K.etc, i.symbol);
  const cfdRow = isObj(etc) ? own(K.financing.rates, etc.cfd) : undefined;
  const cfdRate = Array.isArray(cfdRow) && fin(cfdRow[0]) ? cfdRow[0] : null;
  const vars = {
    name: i.name || i.symbol, etf_kind: str(p1?.kind).toUpperCase(), p1: str(p1?.yahoo), p1_xtb: str(p1?.xtb),
    p1_verdict: p1?.v ? verdictName(p1.v) : TXT.unknown, note: p1?.note_ro ? ` (${p1.note_ro})` : "",
    commodity_gen: str(etc?.commodity_gen_ro), cfd_year: cfdRate == null ? "—" : num(cfdRate * 365, 1),
    omi_as_of: K.xtb_symbols?.as_of ? shortDate(K.xtb_symbols.as_of, true) : "—", ccy: base,
  };
  const tip = tipOf(K, veh.tip_id, vars);
  return tip ? { ...tip, kind: veh.kind, listed: veh.listed, xtb_symbol: veh.xtb_symbol, proxies: veh.proxies } : null;
}

/**
 * Everything the instrument card shows (spec §2.14, §5.1), from an instrument JSON (or an Input already):
 * {input, vehicle (tip + kind, listed, xtb_symbol, proxies), leverage (leverageAdvice), short, size (recommendedSize), steps (orderSteps),
 *  portfolio (portfolioRow), risk_actions: {earnings?, macro?}, pinned, tips, more}
 * pinned: the avertisment tips (not the vehicle row), tips: up to 2 tier-1 tips by severity then rank, more: the rest (tier 2 and any
 * tier-1 overflow). When the consultant's own risk rows already show the `earnings` or `macro` flag the tip is not repeated: its action
 * line goes into risk_actions[code] (for a held position, the held text itself).
 */
export function instrumentTips(inst, ctx, kb) {
  const K = kbOf(kb);
  const input = isObj(inst) && typeof inst.cls === "string" && inst.advice === undefined ? inst : fromInst(inst);
  if (!input) return null;
  const veh = vehicle(input, ctx, K);
  const size = recommendedSize(input, ctx, K);
  const steps = orderSteps(input, size, ctx, K);
  const held = heldFor(ctx, input.symbol);
  const plan = isObj(input.plan) ? input.plan : {};
  const all = [...timingTips(input, size, ctx, K), ...currencyTips(input, size, ctx, K), fractionalTip(input, size, K), ...taxTips(input, size, ctx, K)];
  if (steps) {
    all.push(tipOf(K, "ordin_limita", { entry: priceText(plan.entry, input.cls, input.cur) }), tipOf(K, "ordin_stop"), tipOf(K, "ordin_program"));
  } else if (veh.kind === "real" && veh.xtb_symbol) {
    all.push(tipOf(K, "simbol_xtb", { xtb_symbol: veh.xtb_symbol }));
  }
  // the held real position needs the same reminder as a new one
  if (steps || (veh.kind === "real" && held.some((p) => p.vehicle !== "cfd"))) all.push(tipOf(K, "fara_trailing"));
  if (veh.kind === "none_at_broker" && isBuy(input) && isObj(size) && size.qty > 0) all.push(tipOf(K, "bvb_ordine", { qty: qtyText(size.qty, input.cls) }));
  if (veh.kind === "real" && input.verdict === "AȘTEAPTĂ") {
    const { resistance } = nearestZones(input.zones, input.last);
    const level = resistance ? (resistance.lo > input.last ? resistance.lo : resistance.hi) : null;
    const levelPart = level == null ? "" : fill(TXT.level, { level: priceText(level, input.cls, input.cur) });
    all.push(tipOf(K, "alerta_asteapta", { level_part: levelPart }));
  }
  const risk_actions = {};
  const shown = [];
  for (const tip of all.filter(Boolean)) {
    const flag = tip.id === "rezultate" ? "earnings" : tip.id === "macro" ? "macro" : null;
    if (flag && arr(input.flags).includes(flag)) {
      const line = tip.variant === "held" ? tip.text_ro : tip.action_ro;
      if (line) risk_actions[flag] = line;
    } else shown.push(tip);
  }
  const pinned = shown.filter((t) => t.severity === "avertisment").sort(byPriority);
  const tier1 = shown.filter((t) => t.severity !== "avertisment" && t.tier <= 1).sort(byPriority);
  const tier2 = shown.filter((t) => t.severity !== "avertisment" && t.tier > 1);
  return {
    input,
    vehicle: vehicleRow(input, ctx, K, veh),
    leverage: leverageAdvice(input, ctx, K),
    short: shortAdvice(input, ctx, K),
    size,
    steps,
    portfolio: portfolioRow(input, size, ctx, K),
    risk_actions,
    pinned,
    tips: tier1.slice(0, 2),
    more: [...tier1.slice(2), ...tier2].sort(byPriority),
  };
}

// ---- Azi: the size line and the tip line of an idea ----------------------------------------------------------------

/**
 * The size line of an idea card (spec §5.2): {verb: "buy"|"theoretical"|"context"|"tiny"|"nofree", icon, text_ro, note_ro|null}.
 * The one recommended quantity (recommendedSize), never a "Cumperi" for crypto, BVB or context instruments; null when no size can be
 * computed. A quantity of 0 says why: "tiny" when the risk buys less than a step or half of the size does, "nofree" only when the free cash
 * does. In a PERICOL market (whatever the reason of the halving) the size comes after „Azi mai bine aștepți”. note_ro is the muted tail, with
 * its own " · ".
 */
export function sizeLineData(top, row, ctx, kb) {
  const K = kbOf(kb);
  const i = fromTop(top, row);
  if (!i) return null;
  const line = (verb, icon, text, note = null) => ({ verb, icon, text_ro: text, note_ro: note });
  const kind = vehicle(i, ctx, K).kind;
  if (kind !== "real" && kind !== "cfd_only" && kind !== "none_at_broker") return line("context", "info", TXT.size.context);
  const size = recommendedSize(i, ctx, K);
  if (!size) return null;
  const m = money0(ctx);
  const vars = { qty: qtyText(size.qty, i.cls), rec_loss: m(size.rec_loss), step: stepText(i.cls) };
  if (size.verb === "theoretical") return line("theoretical", "warning", fill(size.reason === "crypto" ? TXT.size.crypto : TXT.size.bvb, vars));
  // a quantity of 0 says why: the risk buys less than a step, the free cash does, or half of the size does (the "tiny" verb)
  if (size.ideal_qty <= 0) return line("tiny", "info", fill(TXT.size.tiny, vars));
  if (size.qty <= 0) return size.fit_qty <= 0 ? line("nofree", "info", fill(TXT.size.nofree, vars)) : line("tiny", "info", fill(TXT.size.halfzero, vars));
  // PERICOL is the market's mood, whatever the reason of the halving (a report before it too): the size always comes after "Azi mai bine aștepți"
  if (moodOf(ctx) === "pericol") return line("buy", "warning", fill(TXT.size.pericol, vars));
  const note = size.limited_by === "cash" ? TXT.size.cash : size.half === "rezultate" ? TXT.size.rezultate : size.half === "corelatie" ? TXT.size.corelatie : null;
  return line("buy", "pozitii", fill(TXT.size.buy, vars), note);
}

/**
 * The one tip line of an idea card (spec §5.2): the first that applies of rezultate (not when the card already shows the earnings chip),
 * macro (not with the macro chip), "Nu încape tot: cumperi mai puțin" (the right size does not fit the free cash), valuta_conversie,
 * taxa_cumparare, fractiuni, valuta_subcont, deschidere -> {id, severity, text_ro} | null. Never a link (the card is one); crypto, BVB and
 * context rows get none (the size line says it), nor does a row without a quantity to buy (the size line says „sari peste”).
 */
export function ideaTip(top, row, ctx, kb) {
  const K = kbOf(kb);
  const i = fromTop(top, row);
  if (!i || !isBuy(i) || vehicle(i, ctx, K).kind !== "real") return null;
  const size = recommendedSize(i, ctx, K);
  // no quantity to buy: the size line says "sari peste" (or that it is too small), and a tip about buying less or when to buy would contradict it
  if (!size || !(size.qty > 0)) return null;
  const tips = [...timingTips(i, size, ctx, K), ...currencyTips(i, size, ctx, K), fractionalTip(i, size, K), ...taxTips(i, size, ctx, K)].filter(Boolean);
  const pick = (id) => tips.find((t) => t.id === id);
  const flags = arr(i.flags);
  const candidates = [
    flags.includes("earnings") ? null : pick("rezultate"),
    flags.includes("macro") ? null : pick("macro"),
    !size.fits && size.ideal_qty > 0 ? { id: "levier", severity: "info", azi_ro: str(own(K.levier, "azi_ro")) } : null,
    ...["valuta_conversie", "taxa_cumparare", "fractiuni", "valuta_subcont", "deschidere"].map(pick),
  ];
  const hit = candidates.find((t) => t && t.azi_ro);
  return hit ? { id: hit.id, severity: hit.severity, text_ro: hit.azi_ro } : null;
}

// ---- Pozițiile mele: how to do the advised action at XTB -----------------------------------------------------------

// cfd: crypto, or saved as a CFD; bvb: a Bucharest share (also a ".RO" symbol without a row); else real (spec §2.13)
function positionVehicle(p, cls) {
  if (cls === "crypto" || p.vehicle === "cfd") return "cfd";
  return cls === "stock_ro" || str(p.symbol).endsWith(".RO") ? "bvb" : "real";
}

// Bucharest days from the position's date to today; null without a valid date
function daysHeld(p, ctx) {
  const d = dayNum(p.date);
  const today = todayNum(nowOf(ctx));
  return d == null || today == null ? null : today - d;
}

/**
 * The how-to rows under a position's advice (spec §2.13), at most 2: the advised action's own how-to (poz_iesi, poz_partial, poz_muta_stop),
 * then the first of poz_pune_stop, rezultate, poz_marja, poz_cost_noapte, poz_fara_medie, poz_valuta, impozit_un_an that applies. Under IEȘI
 * only poz_iesi. `info` is pozitii.posInfo(). Every sale says first to cancel or shrink the Sell Stop; a raised stop is never lowered.
 */
export function positionTips(info, ctx, kb) {
  const K = kbOf(kb);
  const T = K.thresholds;
  const p = isObj(info?.p) ? info.p : null;
  const adv = info?.adv;
  if (!p || !adv) return [];
  const cls = info.cls ?? null;
  const cur = info.cur ?? null;
  const base = unitOf(cur).base;
  const vehicleKind = positionVehicle(p, cls);
  const px = (x) => priceText(x, cls, cur);
  const q = (x) => qtyText(x, cls);
  const acc = accountOf(ctx);
  const m = money0(ctx);
  const { half, rest } = halves(p.qty, cls);
  const stopNow = fin(adv.stopNow) ? adv.stopNow : null;
  const valueAcc = fin(info.last) && fin(p.qty) && cur ? convert(info.last * p.qty, cur, acc.ccy, ctx?.latest?.fx) : null;
  const tip = (id, vars, variant) => tipOf(K, id, vars, { variant });

  if (adv.action === "IEȘI") return [tip("poz_iesi", { qty: q(p.qty) }, vehicleKind)].filter(Boolean);

  const howto = {
    "IA PROFIT PARȚIAL": () => {
      const target = stopNow != null ? Math.max(stopNow, p.entry) : p.entry;
      const variant = vehicleKind === "real" ? (stopNow != null && stopNow >= p.entry ? "real_raised" : "real_low") : vehicleKind;
      return tip("poz_partial", { rest: q(rest), half: q(half), entry: px(p.entry), stop_now: px(stopNow), stop_target: px(target) }, variant);
    },
    "MUTĂ STOP-UL": () => tip("poz_muta_stop", { stop_new: px(adv.stopSuggested) },
      vehicleKind === "cfd" ? (cls === "crypto" ? "cfd_crypto" : "cfd_stock") : vehicleKind),
  }[adv.action]?.() ?? null;

  const nights = daysHeld(p, ctx);
  const cfdKey = cls === "crypto" ? own(own(K.classes, "crypto"), "cfd_fin") : own(own(own(K.classes, cls), "cfd_fin_by_ccy"), base);
  const cfdRate = typeof cfdKey === "string" && Array.isArray(own(K.financing.rates, cfdKey)) ? finOrNull(K.financing.rates[cfdKey][0]) : null;
  const perNight = cfdRate != null && valueAcc != null ? (valueAcc * cfdRate) / 100 : null;
  const input = info.inst ? fromInst(info.inst) : null;
  const profit = fin(adv.plAbs) ? adv.plAbs > 0 : fin(adv.plPct) && adv.plPct > 0;
  const loss = fin(adv.plAbs) ? adv.plAbs < 0 : fin(adv.plPct) && adv.plPct < 0;
  const quiet = adv.action === "PĂSTREAZĂ" || adv.action === "MUTĂ STOP-UL";
  const others = [
    () => (!fin(p.stop) && stopNow != null && fin(info.last) && stopNow < info.last ? tip("poz_pune_stop", { stop_now: px(stopNow) }, vehicleKind) : null),
    () => (input ? rezultateTip(input, ctx, K, null, [p]) : null),
    () => (vehicleKind === "cfd" && cls !== "crypto" ? tip("poz_marja") : null),
    () => (vehicleKind === "cfd" && perNight != null && nights != null && nights >= 0
      ? tip("poz_cost_noapte", { accrued: m(perNight * nights), per_night: m(perNight) }) : null),
    () => (loss && quiet ? tip("poz_fara_medie") : null),
    () => (vehicleKind === "real" && cur && !execSettings(ctx?.settings).heldCcys.has(base)
      ? tip("poz_valuta", { ccy: base, fee_sell: m(valueAcc == null ? null : (valueAcc * K.costs.fx_conversion_pct) / 100) }) : null),
    () => (profit && nights != null && nights >= T.tax_long_days - T.tax_hint_days && nights < T.tax_long_days
      ? tip("impozit_un_an", { n_zile: plural(T.tax_long_days - nights, "zi", "zile") }) : null),
  ];
  const rows = [howto, ...others.map((f) => f())].filter(Boolean);
  return rows.slice(0, 2);
}

/**
 * The line under the totals of Pozițiile mele (spec §5.3): the open risk of the positions that have a stop, and how many have none ->
 * {tone: "flat" | "warn" (above 4%) | "down" (above 5%, or a position without a stop), text_ro} | null. `infos` are pozitii.posInfo().
 */
export function positionsSummary(infos, ctx, kb) {
  const K = kbOf(kb);
  const T = K.thresholds;
  const list = arr(infos).filter((x) => isObj(x?.p));
  if (!list.length || !isObj(K.portfolio)) return null;
  const acc = accountOf(ctx);
  const fx = ctx?.latest?.fx;
  let total = 0;
  let known = true;
  let noStop = 0;
  for (const info of list) {
    const { p } = info;
    if (!fin(p.stop)) {
      noStop += 1;
      continue;
    }
    const price = fin(info.last) ? info.last : p.entry;
    const risk = fin(p.qty) && fin(price) && info.cur ? convert(p.qty * Math.max(0, price - p.stop), info.cur, acc.ccy, fx) : null;
    if (risk == null) known = false;
    else total += risk;
  }
  const pct = known && noStop < list.length && fin(acc.account) && acc.account > 0 ? (total / acc.account) * 100 : null;
  const parts = [];
  if (pct != null) parts.push(fill(K.portfolio.summary_ro, { total_risk: totalRiskText(pct, T) }));
  if (noStop) parts.push(fill(K.portfolio.nostop_ro, { n: noStop }));
  if (!parts.length) return null;
  const tone = noStop > 0 || (pct != null && pct > T.total_risk_alarm_pct + EPS) ? "down" : pct != null && pct > T.total_risk_warn_pct + EPS ? "warn" : "flat";
  return { tone, text_ro: parts.join(" · ") };
}

// ---- „Copiază pentru Claude” ------------------------------------------------------------------------------------------

/**
 * The lines of the section „Cum aș executa-o la XTB (sfaturile aplicației):” for one instrument (spec §5.6), from instrumentTips():
 * the instrument, the leverage answer, the quantity, the orders, the owner's settings, and up to 3 avertisment or atenție tips. Prices carry
 * their currency as claude.pricer writes them („138,00 USD”). The header line is the prompt's own.
 */
export function promptLines(result, ctx, kb) {
  const K = kbOf(kb);
  const r = isObj(result) ? result : {};
  const i = isObj(r.input) ? r.input : null;
  if (!i) return [];
  const m = money0(ctx);
  const P = pricer({ class: i.cls, currency: i.cur });
  const S = execSettings(ctx?.settings);
  const lines = [];
  const veh = r.vehicle;
  if (veh?.kind === "real") {
    const sym = veh.xtb_symbol ?? i.name;
    const what = i.cls === "etf" ? (veh.xtb_symbol ? `ETF-ul real ${sym}` : `fondul ${i.name} (caută-l după nume în xStation)`) : `acțiunea reală ${sym}`;
    const sub = [...(r.tips ?? []), ...(r.more ?? [])].find((t) => t.id === "valuta_subcont" || t.id === "valuta_conversie");
    const ccy = unitOf(i.cur).base;
    const from = sub?.id === "valuta_subcont" ? `, din subcontul în ${ccy}` : sub?.id === "valuta_conversie" ? `, cu conversie în ${ccy} la cumpărare și la vânzare` : "";
    lines.push(`- Instrument: ${what}, fără levier${from}.`);
  } else if (veh) lines.push(`- Instrument: ${veh.title_ro}. ${veh.text_ro}`);
  const lev = r.leverage;
  const n = lev?.numbers;
  if (lev?.answer === "NU_E_NEVOIE") {
    lines.push(`- Levier: nu am nevoie. Poziția corectă, ~${m(n.V)} (${pctOf(n.pct_acc)} din cont), încape în banii liberi; la stop aș pierde ~${m(n.loss)} cu sau fără levier.`);
  } else if (lev?.text_ro) lines.push(`- Levier: ${lev.answer === "NU" ? "nu. " : lev.answer === "POATE" ? "nu e exclus, dar nu e recomandat. " : ""}${lev.text_ro}`);
  const size = r.size;
  if (size?.verb === "buy" && size.qty > 0) {
    const why = size.limited_by === "cash" ? " (limitat de banii liberi)" : size.half === "rezultate" ? " (jumătate, din cauza rezultatelor financiare)" : size.half === "pericol" ? " (jumătate, piața e în PERICOL)" : size.half === "corelatie" ? " (jumătate, seamănă cu o poziție deținută)" : "";
    lines.push(`- Cât aș cumpăra: ~${qtyText(size.qty, i.cls)}${why}.`);
  }
  const steps = r.steps;
  const plan = isObj(i.plan) ? i.plan : null;
  if (steps && plan) {
    const S0 = own(K.steps, "real");
    const times = marketTimes(i.exchange, nowOf(ctx), K);
    const alt = fin(plan.entry_alt) ? ` (sau la ${P.withCcy(plan.entry_alt)}, dacă aștepți retestarea)` : "";
    const when = times ? `după ${times.open30} (ora României)` : str(own(S0, "buy_no_time"));
    const order = `Buy Limit la ${P.withCcy(plan.entry)}${alt}, valabil doar azi; imediat după execuție, Sell Stop la ${P.withCcy(plan.stop)} pe toată cantitatea.`;
    lines.push(size?.half === "rezultate"
      ? `- Ordine: ideal după raport; dacă intri înainte, ${when}, cel mult ~${qtyText(size.qty, i.cls)} (jumătate), ${order}`
      : `- Ordine: ${when}, ${order}`);
  }
  const accounts = S.acc_ccys.length > 1 ? `${S.acc_ccys.slice(0, -1).join(", ")} și ${S.acc_ccys.at(-1)}` : S.acc_ccys[0];
  const cfd = S.cfd_ok ? "CFD-uri pornite (doar când trec verificările aplicației)" : "CFD-uri oprite";
  const lever = S.max_lev_eff > 1 ? `expunere de cel mult ${trimNum(S.max_lev_eff, 2)} ori contul` : "fără levier";
  lines.push(`- Setările mele: ${cfd}, ${lever}, subconturi ${accounts}.`);
  for (const t of [...(r.pinned ?? []), ...(r.tips ?? [])].filter((x) => x.severity !== "info").slice(0, 3)) lines.push(`- Atenție: ${t.title_ro}. ${t.text_ro}`);
  return lines;
}

// ---- first trade ------------------------------------------------------------------------------------

/**
 * settings.first_trade after a position save: the earliest valid position date when first_trade is
 * absent (or invalid) or later than it; null when nothing changes.
 */
export function firstTradeUpdate(settings, positions) {
  let first = null;
  for (const p of arr(positions)) if (isObj(p) && isIsoDate(p.date) && (first == null || p.date < first)) first = p.date;
  if (first == null) return null;
  const stored = isObj(settings) && isIsoDate(settings.first_trade) ? settings.first_trade : null;
  return stored == null || stored > first ? first : null;
}
