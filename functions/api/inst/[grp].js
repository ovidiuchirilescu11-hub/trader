// GET /api/inst/<n> -> KV "inst:grp:<n>" (crypto/forex/commodity group), GET /api/inst/index -> KV "inst:index".
// Raw KV strings, never parsed.
import { json, rawJson } from "../../../functions-lib/auth.js";

export async function onRequestGet({ env, params }) {
  const grp = String(params?.grp ?? "");
  let key;
  if (grp === "index") key = "inst:index";
  else if (/^[0-9]{1,2}$/.test(grp)) key = `inst:grp:${grp}`;
  else return json({ error: "grup invalid" }, 400);

  const raw = await env.TRADER_KV.get(key);
  return raw ? rawJson(raw) : json({ error: "fără date" }, 404);
}
