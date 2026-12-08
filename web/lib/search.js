// Instrument search: pure matching and ranking (no DOM, safe in node). Used by every
// search in the app. Case- and diacritics-insensitive (format.fold). Ranking, best first:
//   alias ("aur" -> GC=F) > exact symbol > exact word of the name > symbol prefix >
//   name or word prefix > substring.
// Same tier: sub-rank, then tradable before context-only (tr === false), then the shorter
// symbol, then A-Z.
import { fold } from "./format.js";

const freeze = (o) => Object.freeze(Object.fromEntries(Object.entries(o).map(([k, v]) => [k, Object.freeze(v)])));

/**
 * Everyday words (Romanian, plus the usual English names) -> symbols, best first. Keys are
 * folded queries. Every target exists in the universe (checked by the tests).
 */
export const ALIASES = freeze({
  aur: ["GC=F"], gold: ["GC=F"],
  argint: ["SI=F"], silver: ["SI=F"],
  petrol: ["CL=F"], oil: ["CL=F", "BZ=F"],
  gaze: ["NG=F"], "natural gas": ["NG=F"],
  bitcoin: ["BTC-USD"], ethereum: ["ETH-USD"], ripple: ["XRP-USD"],
  dolar: ["DX-Y.NYB"],
  euro: ["EURUSD=X", "EURRON=X"], "euro dolar": ["EURUSD=X"], "eur usd": ["EURUSD=X"],
  leu: ["EURRON=X"], ron: ["EURRON=X"], lei: ["EURRON=X", "USDRON=X"],
  "euro leu": ["EURRON=X", "USDRON=X"], "dolar leu": ["USDRON=X"],
  franc: ["USDCHF=X", "EURCHF=X"], yen: ["USDJPY=X"], lira: ["USDTRY=X"], zloty: ["EURPLN=X"],
  "s&p": ["^GSPC"], "s&p 500": ["^GSPC"], "s&p500": ["^GSPC"], sp500: ["^GSPC"], "sp 500": ["^GSPC"],
  nasdaq: ["^NDX"], dax: ["^GDAXI"],
  google: ["GOOGL", "GOOG"], facebook: ["META"],
  bt: ["TLV.RO"],
});

/** Match tiers (lower is better). */
export const TIER = Object.freeze({ ALIAS: 0, EXACT: 1, NAME_WORD: 2, PREFIX: 3, WORD: 4, SUBSTRING: 5 });

const ALIAS_PREFIX_MIN = 3; // "bitc" already finds Bitcoin through its alias
const FLAT_MIN = 4; // punctuation-free name matching ("mcdonalds" -> McDonald's) from 4 letters
const WORDS = /[^a-z0-9&]+/;
// Symbol without punctuation, "&" kept: "s&p" must not become "sp" and match SPG, SPGI, ...
const compact = (s) => s.replace(/[^a-z0-9&]/g, "");
// Name without punctuation or spaces: "mcdonald's" -> "mcdonalds", "s&p 500" -> "sp500".
const flat = (s) => s.replace(/[^a-z0-9]/g, "");

/** Search key for a query: folded (no diacritics, lower case, single spaces); "" when empty. */
export function normalizeQuery(q) {
  return fold(q ?? "");
}

function entry(row) {
  const sym = fold(row.s);
  const bare = sym.replace(/^\^/, "");
  const name = fold(row.n);
  const words = name.split(WORDS).filter(Boolean);
  return {
    row,
    sym,
    bare,
    base: bare.split(/[.=\-]/)[0],
    compact: compact(bare),
    name,
    words,
    phrase: ` ${words.join(" ")} `,
    flat: flat(name),
    ctx: row.tr === false ? 1 : 0,
  };
}

const indexCache = new WeakMap();
function indexOf(rows) {
  let idx = indexCache.get(rows);
  if (!idx) {
    idx = rows.filter((r) => r && typeof r.s === "string" && r.s).map(entry);
    indexCache.set(rows, idx);
  }
  return idx;
}

function aliasTargets(q) {
  const exact = new Map((Object.hasOwn(ALIASES, q) ? ALIASES[q] : []).map((s, i) => [s, i]));
  const prefix = new Set();
  if (q.length >= ALIAS_PREFIX_MIN) {
    for (const [k, syms] of Object.entries(ALIASES)) {
      if (k !== q && !k.includes(" ") && k.startsWith(q)) for (const s of syms) prefix.add(s);
    }
  }
  return { exact, prefix };
}

function parseQuery(text) {
  const words = text.split(WORDS).filter(Boolean);
  return {
    text,
    compact: compact(text),
    words,
    phrase: words.length ? ` ${words.join(" ")} ` : "",
    flat: flat(text),
    alias: aliasTargets(text),
  };
}

// [tier, sub-rank] for one entry, or null when it does not match.
function rankOf(e, q) {
  const a = q.alias.exact.get(e.row.s);
  if (a !== undefined) return [TIER.ALIAS, a];
  const t = q.text;
  if (e.sym === t || e.bare === t) return [TIER.EXACT, 0];
  if (e.base === t || (q.compact && e.compact === q.compact)) return [TIER.EXACT, 1];
  if (e.name === t) return [TIER.NAME_WORD, 0];
  if (q.phrase && e.phrase.includes(q.phrase)) return [TIER.NAME_WORD, e.phrase.startsWith(q.phrase) ? 1 : 2];
  if (e.sym.startsWith(t) || e.bare.startsWith(t) || (q.compact.length >= 2 && e.compact.startsWith(q.compact))) return [TIER.PREFIX, 0];
  if (e.name.startsWith(t)) return [TIER.WORD, 0];
  if (q.words.length && q.words.every((w) => e.words.some((x) => x.startsWith(w)))) return [TIER.WORD, 1];
  if (q.flat.length >= FLAT_MIN && e.flat.startsWith(q.flat)) return [TIER.WORD, 2];
  if (q.alias.prefix.has(e.row.s)) return [TIER.WORD, 3];
  if (e.sym.includes(t)) return [TIER.SUBSTRING, 0];
  if (e.name.includes(t)) return [TIER.SUBSTRING, 1];
  if (q.flat.length >= FLAT_MIN && e.flat.includes(q.flat)) return [TIER.SUBSTRING, 2];
  return null;
}

/**
 * Rows matching the query, best first. rows: [{s, n, tr?, ...}] (the index is cached per
 * array). Returns the original row objects; empty or punctuation-only query -> [].
 */
export function search(rows, query, { limit = 50 } = {}) {
  if (!Array.isArray(rows)) return [];
  const text = normalizeQuery(query);
  if (!text || !/[a-z0-9]/.test(text)) return [];
  const q = parseQuery(text);
  const hits = [];
  for (const e of indexOf(rows)) {
    const r = rankOf(e, q);
    if (r) hits.push({ e, tier: r[0], sub: r[1] });
  }
  hits.sort((a, b) => a.tier - b.tier || a.sub - b.sub || a.e.ctx - b.e.ctx ||
    a.e.sym.length - b.e.sym.length || (a.e.sym < b.e.sym ? -1 : a.e.sym > b.e.sym ? 1 : 0));
  const n = Number.isFinite(limit) ? Math.max(0, limit) : hits.length;
  return hits.slice(0, n).map((x) => x.e.row);
}
