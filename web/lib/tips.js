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
import { price, partsRo, timeRo, toMs, verdictName, confName, fold } from "./format.js";
import { positionSize, qtyStep, unitOf, convert } from "./sizing.js";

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

// The next earnings date: the instrument's own (T13), else the nearest upcoming live.earnings entry
// for the symbol; null when unknown (the T12 `earnings` flag carries no date).
function earningsDate(input, ctx) {
  if (isIsoDate(input?.earnings?.date)) return input.earnings.date;
  const today = todayNum(nowOf(ctx));
  let best = null;
  for (const e of arr(ctx?.live?.earnings)) {
    const d = isObj(e) && e.symbol === input?.symbol ? dayNum(e.date) : null;
    if (d != null && today != null && d >= today && (best == null || d < dayNum(best))) best = e.date;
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
 *     risk_acc, qty, value, rec_loss, half: null|"rezultate"|"pericol"|"corelatie",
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
  if ((ed != null && ed >= 0 && ed <= T.earnings_half_days) || arr(i.flags).includes("earnings")) half = "rezultate";
  else if (moodOf(ctx) === "pericol") half = "pericol";
  else if (heldCorrelations(i, ctx, K).some((c) => c.rho != null && c.rho >= T.corr_min)) half = "corelatie";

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
