// Owner-state validation: a pure mirror of the server's PUT /api/state rules (serve.py and
// the cloud Functions). The store checks every body with it before sending, so a save can
// never be rejected with 400 for something the client could have caught.
//   v === 1; settings is an object; positions: objects with non-empty string id and symbol,
//   finite entry and qty, stop present (finite or null), date a string, optional t1 (finite
//   or null); stars: at most 500 strings; no unknown top-level keys; at most 100 KB.

export const MAX_STARS = 500;
export const MAX_BYTES = 100 * 1024;
export const TOP_KEYS = Object.freeze(["v", "settings", "positions", "stars", "updated_at"]);

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const finite = (x) => typeof x === "number" && Number.isFinite(x);
const nonEmpty = (x) => typeof x === "string" && x.length > 0;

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
