// GET/PUT /api/state: the owner's settings, positions and stars (KV "state:owner", max 100 KB).
//
// PUT contract (optimistic concurrency):
// - request header `X-Base-Updated-At: <updated_at the client last received from the server, or empty>`;
// - the stored doc has an updated_at, the header is present and differs -> 409
//   {"error":"conflict","state":<stored doc, or null if the stored text is damaged>}, nothing written
//   (the client merges and retries);
// - no header -> accepted (backward compatible);
// - success -> {"ok":true,"updated_at":"<iso>"} (the server stamps updated_at).
import { DEFAULT_STATE, json, rawJson, readBodyText, validateState } from "../../functions-lib/auth.js";

const KEY = "state:owner";
const MAX_BYTES = 100 * 1024;

export async function onRequestGet({ env }) {
  const raw = await env.TRADER_KV.get(KEY);
  return rawJson(raw || JSON.stringify(DEFAULT_STATE)); // stored string as is, never re-serialized
}

// onRequestPut always writes updated_at as the LAST key, so the stamp of a stored doc is read from its
// tail without parsing up to 100 KB of JSON (10 ms CPU budget). Anything else falls back to a full parse.
const STAMP_TAIL_RE = /,"updated_at":"([0-9TZ:.+-]{10,40})"\}$/;

/** updated_at of the stored doc, or null when there is none (no doc, no stamp, or unreadable doc). */
function storedUpdatedAt(raw) {
  if (!raw) return null;
  const tail = STAMP_TAIL_RE.exec(raw.slice(-80));
  if (tail) return tail[1];
  try {
    const stored = JSON.parse(raw);
    return stored !== null && typeof stored === "object" && typeof stored.updated_at === "string" && stored.updated_at
      ? stored.updated_at
      : null;
  } catch {
    console.error("[state] stored state:owner is not valid JSON; it will be replaced");
    return null;
  }
}

function isJsonObjectText(raw) {
  try {
    const value = JSON.parse(raw);
    return value !== null && typeof value === "object" && !Array.isArray(value);
  } catch {
    console.error("[state] stored state:owner is not valid JSON; the conflict reply carries state: null");
    return false;
  }
}

export async function onRequestPut({ request, env }) {
  const text = await readBodyText(request, MAX_BYTES);
  if (text === null) return json({ error: "documentul depășește 100 KB" }, 413);
  let doc;
  try {
    doc = JSON.parse(text);
  } catch {
    return json({ error: "JSON invalid" }, 400);
  }
  const error = validateState(doc);
  if (error) return json({ error }, 400);

  const base = request.headers.get("X-Base-Updated-At");
  if (base !== null) {
    const raw = await env.TRADER_KV.get(KEY);
    const storedAt = storedUpdatedAt(raw);
    if (storedAt !== null && base.trim() !== storedAt) {
      // Conflicts are rare, so the stored text is parsed here before it is embedded: the 409 body must
      // always be valid JSON, even when the stored text is damaged ("state": null then).
      return rawJson(`{"error":"conflict","state":${isJsonObjectText(raw) ? raw : "null"}}`, 409);
    }
  }

  const updatedAt = new Date().toISOString();
  delete doc.updated_at; // re-added last: see STAMP_TAIL_RE
  doc.updated_at = updatedAt;
  await env.TRADER_KV.put(KEY, JSON.stringify(doc));
  return json({ ok: true, updated_at: updatedAt });
}
