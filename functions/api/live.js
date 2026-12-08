// GET /api/live: the radar's live bundle (KV "live:bundle"), returned verbatim without parsing.
import { DEFAULT_LIVE, rawJson } from "../../functions-lib/auth.js";

export async function onRequestGet({ env }) {
  const raw = await env.TRADER_KV.get("live:bundle");
  return rawJson(raw || DEFAULT_LIVE);
}
