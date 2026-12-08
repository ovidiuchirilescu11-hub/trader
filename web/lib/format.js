// Romanian formatting helpers. Pure functions: no DOM, no window, safe in node.
// Numbers: thousands dot, decimal comma, minus sign U+2212. Times: Europe/Bucharest.

const MINUS = "\u2212";
const DASH = "—";
const TZ = "Europe/Bucharest";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// Round half away from zero in decimal (1.005 -> 1.01), via exponent strings.
function roundAbs(x, d) {
  const a = Math.abs(x);
  const r = Number(Math.round(Number(`${a}e${d}`)) + `e-${d}`);
  return Number.isFinite(r) ? r : Number(a.toFixed(d));
}

function group(intPart) {
  return intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
}

// "1234.5", 2 -> "1.234,50" (absolute value, no sign)
function digits(abs, d) {
  const [i, f] = abs.toFixed(d).split(".");
  return f ? `${group(i)},${f}` : group(i);
}

/** 1234.5 -> "1.234,50"; null/undefined/NaN -> "—". Negative numbers use U+2212. */
export function num(x, d = 2) {
  if (!isNum(x)) return DASH;
  d = Math.max(0, Math.min(20, d | 0));
  const r = roundAbs(x, d);
  const s = digits(r, d);
  return x < 0 && r !== 0 ? MINUS + s : s;
}

/** Whole number with thousands dot: 1987 -> "1.987". */
export function int(x) {
  return num(x, 0);
}

/**
 * Price with decimals that fit the instrument.
 * Without cls (magnitude rule): >= 1 -> 2, >= 0.01 -> 4, else 6.
 * With cls: forex -> 4 decimals below 20 (EUR/USD 1,0873), else 2 (USD/JPY 156,12);
 * any other class -> 2 decimals from 1 up, below 1 four significant digits (max 6 decimals).
 */
export function price(x, cls) {
  if (!isNum(x)) return DASH;
  const a = Math.abs(x);
  if (a === 0) return num(0, 2);
  if (cls == null || cls === "") return num(x, a >= 1 ? 2 : a >= 0.01 ? 4 : 6);
  if (cls === "forex") return num(x, a < 20 ? 4 : 2);
  if (a >= 1) return num(x, 2);
  return num(x, Math.min(6, Math.max(2, 3 - Math.floor(Math.log10(a)))));
}

// A '.'-only number with groups of 3 after the first group ("1.234.567").
const DOT_GROUPS = /^[1-9]\d{0,2}(\.\d{3})+$/;

/**
 * Parse a number typed the Romanian way (or pasted): "1.234,56" -> 1234.56, "0,5" -> 0.5,
 * "1 234,5" -> 1234.5, "−3,2" -> -3.2, "138.40" -> 138.4, "1.000" -> 1000. Spaces (incl. NBSP
 * and thin spaces) are ignored; '-' or U+2212 may lead. With both '.' and ',', '.' groups
 * thousands and ',' is the decimal comma. A single '.' followed by exactly 3 digits is
 * ambiguous ("1.085"): with a numeric hint the reading closer to it (log ratio) wins,
 * otherwise it groups thousands. Empty or invalid input -> null.
 */
export function parseNum(str, hint) {
  if (typeof str === "number") return Number.isFinite(str) ? str : null;
  if (str == null) return null;
  let s = String(str).replace(/\s+/g, "");
  let sign = 1;
  if (s.startsWith("-") || s.startsWith(MINUS)) {
    sign = -1;
    s = s.slice(1);
  } else if (s.startsWith("+")) s = s.slice(1);
  if (!/^[\d.,]+$/.test(s) || !/\d/.test(s)) return null;
  const dots = s.split(".").length - 1;
  const commas = s.split(",").length - 1;
  let v;
  if (commas > 1) return null;
  if (dots && commas) {
    const [intPart, frac] = s.split(",");
    if (!DOT_GROUPS.test(intPart) || !/^\d*$/.test(frac)) return null;
    v = Number(`${intPart.replaceAll(".", "")}.${frac || "0"}`);
  } else if (commas === 1) {
    const [i, f] = s.split(",");
    v = Number(`${i || "0"}.${f || "0"}`);
  } else if (dots > 1) {
    if (!DOT_GROUPS.test(s)) return null;
    v = Number(s.replaceAll(".", ""));
  } else if (dots === 1) {
    const [i, f] = s.split(".");
    const asDecimal = Number(`${i || "0"}.${f || "0"}`);
    if (f.length === 3 && /^[1-9]\d{0,2}$/.test(i)) {
      const asThousands = Number(i + f);
      const hv = isNum(hint) && hint !== 0 ? Math.abs(hint) : null;
      v = hv != null && Math.abs(Math.log(asDecimal / hv)) < Math.abs(Math.log(asThousands / hv)) ? asDecimal : asThousands;
    } else v = asDecimal;
  } else v = Number(s);
  return Number.isFinite(v) ? sign * v : null;
}

/** 2.13 -> "+2,1%"; -0.4 -> "−0,4%"; values that round to zero -> "0,0%". */
export function pct(x, d = 1) {
  if (!isNum(x)) return DASH;
  const r = roundAbs(x, d);
  const s = `${digits(r, d)}%`;
  if (r === 0) return s;
  return (x > 0 ? "+" : MINUS) + s;
}

function withCurrency(sign, s, cur) {
  switch (cur) {
    case "EUR": return `${sign}${s} €`;
    case "RON": return `${sign}${s} lei`;
    case "USD": return `${sign}$${s}`;
    case "GBP": return `${sign}£${s}`;
    default: return cur ? `${sign}${s} ${cur}` : `${sign}${s}`; // GBp (pence) -> "1.234,50 GBp"
  }
}

/** EUR "1.234,50 €", RON "1.234,50 lei", USD "$1.234,50", GBP "£1.234,50", other "1.234,50 CHF" (GBp -> "1.234,50 GBp"). */
export function money(x, cur) {
  if (!isNum(x)) return DASH;
  const r = roundAbs(x, 2);
  return withCurrency(x < 0 && r !== 0 ? MINUS : "", digits(r, 2), cur);
}

/** Profit/loss: "+12,50 €", "−$3,00", "0,00 lei". */
export function signedMoney(x, cur) {
  if (!isNum(x)) return DASH;
  const r = roundAbs(x, 2);
  const sign = r === 0 ? "" : x > 0 ? "+" : MINUS;
  return withCurrency(sign, digits(r, 2), cur);
}

/** Romanian plural with "de" from 20: "1 poziție", "5 poziții", "25 de poziții". */
export function plural(n, one, many) {
  const a = Math.abs(n);
  if (a === 1) return `${int(n)} ${one}`;
  const r = a % 100;
  const de = a >= 20 && (r === 0 || r >= 20);
  return `${int(n)} ${de ? "de " : ""}${many}`;
}

// ---- time -----------------------------------------------------------------

const WEEKDAYS = ["duminică", "luni", "marți", "miercuri", "joi", "vineri", "sâmbătă"];
const MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
  "septembrie", "octombrie", "noiembrie", "decembrie"];
const MONTHS_SHORT = ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "nov", "dec"];

/** Epoch seconds | epoch ms | ISO string | "YYYY-MM-DD" | Date -> epoch ms (or null). */
export function toMs(x) {
  if (x == null || x === "") return null;
  if (x instanceof Date) return Number.isNaN(x.getTime()) ? null : x.getTime();
  if (typeof x === "number") {
    if (!Number.isFinite(x)) return null;
    return Math.abs(x) < 1e11 ? x * 1000 : x;
  }
  if (typeof x === "string") {
    if (/^\d+(\.\d+)?$/.test(x)) return toMs(Number(x));
    const t = Date.parse(x);
    return Number.isNaN(t) ? null : t;
  }
  return null;
}

let dtf = null;
/** Calendar parts in Bucharest: {year, month (1-12), day, hour, minute, weekday (0 = Sunday)}. */
export function partsRo(x) {
  const ms = toMs(x);
  if (ms == null) return null;
  dtf ??= new Intl.DateTimeFormat("en-US", {
    timeZone: TZ, year: "numeric", month: "numeric", day: "numeric",
    hour: "numeric", minute: "numeric", hourCycle: "h23",
  });
  const o = {};
  for (const p of dtf.formatToParts(new Date(ms))) if (p.type !== "literal") o[p.type] = Number(p.value);
  if (o.hour === 24) o.hour = 0;
  o.weekday = new Date(Date.UTC(o.year, o.month - 1, o.day)).getUTCDay();
  return o;
}

const pad2 = (n) => String(n).padStart(2, "0");

/** "luni, 7 decembrie 2026" (Bucharest calendar date). */
export function dateRo(x) {
  const p = partsRo(x);
  return p ? `${WEEKDAYS[p.weekday]}, ${p.day} ${MONTHS[p.month - 1]} ${p.year}` : DASH;
}

/** "7 dec" (or "7 dec 2026" with withYear). */
export function shortDate(x, withYear = false) {
  const p = partsRo(x);
  if (!p) return DASH;
  return `${p.day} ${MONTHS_SHORT[p.month - 1]}${withYear ? ` ${p.year}` : ""}`;
}

/** "16:45" (Bucharest). */
export function timeRo(x) {
  const p = partsRo(x);
  return p ? `${pad2(p.hour)}:${pad2(p.minute)}` : DASH;
}

/** "luni 7 dec, 23:20": compact day + time, used for freshness lines. */
export function dayTimeRo(x) {
  const p = partsRo(x);
  return p ? `${WEEKDAYS[p.weekday]} ${p.day} ${MONTHS_SHORT[p.month - 1]}, ${pad2(p.hour)}:${pad2(p.minute)}` : DASH;
}

/** "luni" */
export function weekdayRo(x) {
  const p = partsRo(x);
  return p ? WEEKDAYS[p.weekday] : DASH;
}

// Whole calendar days between two instants, counted on the Bucharest calendar.
function dayIndex(ms) {
  const p = partsRo(ms);
  return Math.round(Date.UTC(p.year, p.month - 1, p.day) / 86400000);
}

/** "chiar acum", "acum 5 minute", "acum 1 oră", "acum 2 ore", "ieri", "acum 3 zile". */
export function ago(iso, now = Date.now()) {
  const t = toMs(iso);
  if (t == null) return DASH;
  const diff = now - t;
  if (diff < 60_000) return "chiar acum";
  const min = Math.floor(diff / 60_000);
  if (min < 60) return `acum ${plural(min, "minut", "minute")}`;
  const hours = Math.floor(min / 60);
  if (hours < 24) return `acum ${plural(hours, "oră", "ore")}`;
  const days = Math.max(1, dayIndex(now) - dayIndex(t));
  return days === 1 ? "ieri" : `acum ${plural(days, "zi", "zile")}`;
}

/**
 * Data freshness rule, keyed on the Bucharest weekday of generated_at: an analysis made on
 * Friday or Saturday (the Friday run can end after midnight) must last the weekend -> 78 h;
 * any other day -> 30 h. A failed Friday run is therefore flagged during the weekend.
 */
export function isStale(generatedAt, now = Date.now()) {
  const t = toMs(generatedAt);
  if (t == null) return false;
  const wd = partsRo(t).weekday;
  return now - t > (wd === 5 || wd === 6 ? 78 : 30) * 3_600_000;
}

/** Second sentence of the stale banner: when the next analysis is due. */
export function staleUntilText(now = Date.now()) {
  const wd = partsRo(now).weekday;
  return wd === 6 || wd === 0 ? "Analiza nouă vine luni seara." : "Analiza nouă vine în seara asta.";
}

// ---- codes -> Romanian ----------------------------------------------------

const VERDICTS = { B: "CUMPĂRĂ", W: "AȘTEAPTĂ", S: "VINDE", N: "FĂRĂ ANALIZĂ" };
const VERDICT_BY_KEY = { CUMPARA: "B", ASTEAPTA: "W", VINDE: "S", "FARA ANALIZA": "N" };
const CONF = { R: "ridicată", M: "medie", S: "scăzută" };
const CONF_BY_KEY = { ridicata: "R", medie: "M", scazuta: "S" };
const CLASSES = {
  stock_us: "Acțiuni SUA", stock_eu: "Acțiuni Europa", stock_ro: "România", etf: "ETF",
  index: "Indici", commodity: "Mărfuri", forex: "Forex", crypto: "Crypto",
};

/** Verdict code (B/W/S/N) or full name -> code. Unknown -> "N". */
export function verdictCode(x) {
  if (typeof x === "string" && Object.hasOwn(VERDICTS, x)) return x;
  const k = stripDiacritics(String(x ?? "")).trim().toUpperCase();
  return Object.hasOwn(VERDICT_BY_KEY, k) ? VERDICT_BY_KEY[k] : "N";
}

/** B -> "CUMPĂRĂ", W -> "AȘTEAPTĂ", S -> "VINDE", N -> "FĂRĂ ANALIZĂ" (full names pass through). */
export function verdictName(code) {
  return VERDICTS[verdictCode(code)];
}

/** Confidence code (R/M/S/"") or name -> code. */
export function confCode(x) {
  if (typeof x === "string" && Object.hasOwn(CONF, x)) return x;
  const k = fold(x);
  return Object.hasOwn(CONF_BY_KEY, k) ? CONF_BY_KEY[k] : "";
}

/** R -> "ridicată", M -> "medie", S -> "scăzută", "" -> "". */
export function confName(code) {
  const c = confCode(code);
  return c ? CONF[c] : "";
}

/** Asset class code -> Romanian label ("stock_us" -> "Acțiuni SUA"). Unknown codes pass through. */
export function className(c) {
  if (typeof c === "string" && Object.hasOwn(CLASSES, c)) return CLASSES[c];
  return c == null ? "" : String(c);
}

/** All class codes in display order. */
export const CLASS_CODES = Object.keys(CLASSES);

/** Trend value 1 / -1 / 0 -> "în sus" / "în jos" / "lateral". */
export function trendName(t) {
  return t > 0 ? "în sus" : t < 0 ? "în jos" : "lateral";
}

/** Trend value -> arrow glyph. */
export function trendArrow(t) {
  return t > 0 ? "↑" : t < 0 ? "↓" : "↔";
}

/** Sign of a percent change as shown with pct(x, 1): "up" | "down" | "flat". */
export function tone(x) {
  if (!isNum(x)) return "flat";
  const r = roundAbs(x, 1);
  return r === 0 ? "flat" : x > 0 ? "up" : "down";
}

/** Market mood level -> tone: LINIȘTE "up", PRUDENȚĂ "warn", PERICOL "down". */
export function moodTone(level) {
  const k = fold(level);
  return k === "liniste" ? "up" : k === "pericol" ? "down" : "warn";
}

// ---- text -----------------------------------------------------------------

/** "Ștefan Țară Mâine" -> "Stefan Tara Maine" (case kept). */
export function stripDiacritics(s) {
  if (s == null) return "";
  return String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}

/** Search key: no diacritics, lower case, trimmed, single spaces. */
export function fold(s) {
  return stripDiacritics(s).toLowerCase().trim().replace(/\s+/g, " ");
}
