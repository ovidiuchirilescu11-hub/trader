// POST /api/logout -> clears the session cookie and this site's HTTP cache and storage
// (localStorage, IndexedDB, Cache Storage, service worker) on the device.
import { cookieHeader, json } from "../../functions-lib/auth.js";

export async function onRequestPost() {
  return json({ ok: true }, 200, {
    "Set-Cookie": cookieHeader("", 0),
    "Clear-Site-Data": '"cache", "storage"',
  });
}
