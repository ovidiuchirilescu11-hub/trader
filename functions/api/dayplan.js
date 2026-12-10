// GET /api/dayplan: "Planul zilei" for the Azi page -> {eu, us, recent}.
// eu, us: the plan of each session (KV "dayplan:eu" / "dayplan:us", written by the engine's dayplan job), or null
// when there is none or its text is not a JSON object. recent: the last 10 rows of the paper ledger (KV
// "dayplan:ledger", a list, oldest first) that were not "neactivat", newest first; [] when there is no ledger or it is
// not a list. A damaged value is logged (the key only) and left out: one bad key never hides the others.
import { json } from "../../functions-lib/auth.js";

const KEYS = ["dayplan:eu", "dayplan:us", "dayplan:ledger"];
const RECENT = 10;
const NOT_ACTIVATED = "neactivat";

const isObject = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

/** The parsed value of a raw KV text, or undefined when there is none or it is not valid JSON. */
function parse(raw, key) {
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    console.error(`[dayplan] ${key} is not valid JSON; it is left out`);
    return undefined;
  }
}

function plan(raw, key) {
  const value = parse(raw, key);
  if (value === undefined) return null;
  if (isObject(value)) return value;
  console.error(`[dayplan] ${key} is not a JSON object; it is left out`);
  return null;
}

function recentRows(raw, key) {
  const value = parse(raw, key);
  if (value === undefined) return [];
  if (!Array.isArray(value)) {
    console.error(`[dayplan] ${key} is not a list; it is left out`);
    return [];
  }
  const out = [];
  for (let i = value.length - 1; i >= 0 && out.length < RECENT; i--) {
    if (isObject(value[i]) && value[i].status !== NOT_ACTIVATED) out.push(value[i]);
  }
  return out;
}

export async function onRequestGet({ env }) {
  const [eu, us, ledger] = await Promise.all(KEYS.map((key) => env.TRADER_KV.get(key)));
  return json({ eu: plan(eu, KEYS[0]), us: plan(us, KEYS[1]), recent: recentRows(ledger, KEYS[2]) });
}
