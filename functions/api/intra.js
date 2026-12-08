// GET /api/intra?s=SYM: one symbol's 15m bars from KV "live:intra" ({symbol: bars}, <= 300 KB).
import { json } from "../../functions-lib/auth.js";

const MAX_SYMBOL_LEN = 40;

export async function onRequestGet({ request, env }) {
  const symbol = new URL(request.url).searchParams.get("s");
  if (!symbol || symbol.length > MAX_SYMBOL_LEN) return json({ error: "lipsește simbolul (s)" }, 400);

  const raw = await env.TRADER_KV.get("live:intra");
  if (!raw) return json({ error: "fără date" }, 404);
  let all;
  try {
    all = JSON.parse(raw);
  } catch {
    console.error("[intra] live:intra is not valid JSON");
    return json({ error: "server" }, 500);
  }
  // own keys only: "__proto__", "constructor" etc. are not symbols
  const bars = all !== null && typeof all === "object" && Object.hasOwn(all, symbol) ? all[symbol] : null;
  if (bars === null || typeof bars !== "object") return json({ error: "fără date" }, 404);
  return json(bars);
}
