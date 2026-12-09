// Owner-state validation: a pure mirror of the server's PUT /api/state rules (serve.py and
// the cloud Functions). The store checks every body with it before sending, so a save can
// never be rejected with 400 for something the client could have caught.
//   v === 1; settings is an object; positions: objects with non-empty string id and symbol,
//   finite entry and qty, stop present (finite or null), date a string, optional t1 (finite
//   or null), optional vehicle ("real" or "cfd"); stars: at most 500 strings; no unknown
//   top-level keys; at most 100 KB.
//   Optional settings keys, checked only when present: cfd_ok (boolean), max_lev (1, 1.5 or 2),
//   acc_ccys (1–8 distinct codes of SETTING_CCYS), first_trade and cfd_ok_at (YYYY-MM-DD days).
//   An optional settings key or a vehicle set to undefined counts as absent: JSON drops it
//   before the server sees it.

export const MAX_STARS = 500;
export const MAX_BYTES = 100 * 1024;
export const TOP_KEYS = Object.freeze(["v", "settings", "positions", "stars", "updated_at"]);
export const SETTING_CCYS = Object.freeze(["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"]);

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const finite = (x) => typeof x === "number" && Number.isFinite(x);
const nonEmpty = (x) => typeof x === "string" && x.length > 0;

/** "YYYY-MM-DD" naming a real calendar day, years 0001–9999 (as the servers accept). */
function isIsoDate(x) {
  if (typeof x !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(x)) return false;
  const [y, m, d] = x.split("-").map(Number);
  const day = new Date(0);
  day.setUTCFullYear(y, m - 1, d); // a UTC round trip; Date.UTC would turn the years 0–99 into 1900–1999
  return y >= 1 && day.getUTCFullYear() === y && day.getUTCMonth() === m - 1 && day.getUTCDate() === d;
}

const isCcyList = (v) =>
  Array.isArray(v) && v.length >= 1 && v.length <= 8 && v.every((c) => SETTING_CCYS.includes(c)) && new Set(v).size === v.length;

// The optional settings keys: [valid(value), the owner's message].
const SETTING_RULES = Object.freeze({
  cfd_ok: [(v) => typeof v === "boolean", "Setări: alegerea pentru CFD-uri nu e validă"],
  max_lev: [(v) => finite(v) && [1, 1.5, 2].includes(v), "Setări: levierul maxim trebuie să fie 1, 1,5 sau 2"],
  acc_ccys: [isCcyList, "Setări: lista de subconturi nu e validă"],
  first_trade: [isIsoDate, "Setări: data nu e validă"],
  cfd_ok_at: [isIsoDate, "Setări: data nu e validă"],
});

/**
 * What is wrong with one optional settings value (Romanian, for the owner), or null when the
 * server would accept it. Keys other than cfd_ok, max_lev, acc_ccys, first_trade and cfd_ok_at → null.
 */
export function settingProblem(key, value) {
  if (!Object.hasOwn(SETTING_RULES, key)) return null;
  const [valid, message] = SETTING_RULES[key];
  return valid(value) ? null : message;
}

/** The first problem among the optional settings keys present in `s`, or null. */
export function settingsProblem(s) {
  for (const key of Object.keys(SETTING_RULES)) {
    if (!Object.hasOwn(s, key) || s[key] === undefined) continue;
    const problem = settingProblem(key, s[key]);
    if (problem) return problem;
  }
  return null;
}

/** What is wrong with one position (Romanian), or null when the server would accept it. */
export function positionProblem(p) {
  if (!isObj(p)) return "o poziție nu e un obiect";
  if (!nonEmpty(p.id)) return "o poziție nu are id";
  const name = nonEmpty(p.symbol) ? p.symbol : null;
  if (!name) return `poziția ${p.id} nu are simbol`;
  if (!finite(p.entry)) return `${name}: prețul de intrare lipsește sau nu e un număr`;
  if (!finite(p.qty)) return `${name}: cantitatea lipsește sau nu e un număr`;
  if (!Object.hasOwn(p, "stop") || !(p.stop === null || finite(p.stop))) return `${name}: stop-ul trebuie să fie un număr sau gol`;
  if (typeof p.date !== "string") return `${name}: data lipsește`;
  if (Object.hasOwn(p, "t1") && !(p.t1 === null || finite(p.t1))) return `${name}: ținta trebuie să fie un număr sau goală`;
  if (p.vehicle !== undefined && p.vehicle !== "real" && p.vehicle !== "cfd") return `${name}: tipul poziției trebuie să fie real sau CFD`;
  return null;
}

/** True when the server would accept this position. */
export function isValidPosition(p) {
  return positionProblem(p) === null;
}

function byteLength(s) {
  return typeof TextEncoder === "function" ? new TextEncoder().encode(s).length : s.length;
}

/** What is wrong with a whole PUT body (Romanian), or null when the server would accept it. */
export function stateProblem(doc) {
  if (!isObj(doc)) return "documentul nu e un obiect";
  const unknown = Object.keys(doc).filter((k) => !TOP_KEYS.includes(k));
  if (unknown.length) return `câmp necunoscut: ${unknown.join(", ")}`;
  if (doc.v !== 1) return "versiunea documentului trebuie să fie 1";
  if (!isObj(doc.settings)) return "setările lipsesc";
  const sp = settingsProblem(doc.settings);
  if (sp) return sp;
  if (!Array.isArray(doc.positions)) return "lista de poziții lipsește";
  for (const p of doc.positions) {
    const problem = positionProblem(p);
    if (problem) return problem;
  }
  if (!Array.isArray(doc.stars)) return "lista de favorite lipsește";
  if (doc.stars.length > MAX_STARS) return `prea multe favorite (cel mult ${MAX_STARS})`;
  if (doc.stars.some((s) => typeof s !== "string")) return "favoritele trebuie să fie simboluri";
  if (Object.hasOwn(doc, "updated_at") && !(doc.updated_at === null || typeof doc.updated_at === "string")) return "updated_at nu e text";
  if (byteLength(JSON.stringify(doc)) > MAX_BYTES) return "documentul depășește 100 KB";
  return null;
}

/** True when the server would accept this PUT body. */
export function isValidState(doc) {
  return stateProblem(doc) === null;
}
