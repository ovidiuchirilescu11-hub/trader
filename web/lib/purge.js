// Removes everything TRADER saved on this device, so after logout nobody can read the analysis,
// the positions or the settings from the phone or the laptop, online or offline.
//
// Logout flow (Setări → "Ieși"), in this order:
//   const ok = await fetch("/api/logout", { method: "POST", credentials: "same-origin" })
//     .then((res) => res.ok, () => false);  // true only for a 2xx; a network error is not ok
//   await store.reset();                    // positions, stars and settings held in memory
//   await purgeLocalData();                 // always: saved copies, service worker, storage
//   if (ok) location.replace("/login");
//   else toast("Nu am putut ieși din cont. Conectează-te la internet și apasă din nou „Ieși”.", { kind: "err" });
// Go to the login page only after a confirmed logout. Only the server can end the session (the
// cookie is HttpOnly), so after a failed POST it stays valid for up to 180 days: showing the
// login page would look logged out, yet the next person to open TRADER online on this device
// would be let in. So a failed logout stays on Setări with that message until "Ieși" succeeds.
// setari.js must import this module statically (import { purgeLocalData } from
// "../lib/purge.js"): after a successful logout the cookie is gone, so a lazy import() of
// /lib/purge.js at that point would get a 401 instead of the code.
// The server's logout answer also carries Clear-Site-Data; this covers browsers without it
// (Safari before 17). web/sw.js also deletes its saved copies by itself when the server answers
// a data request with 401.
// Never touches window/location/navigator at import time (node imports it in tests).

export const CACHE_PREFIX = "trader-shell-";

/**
 * Unregister the service workers of this site (first, so none of them saves anything again),
 * delete every trader-shell-* cache, clear localStorage and sessionStorage. Never throws; each
 * step runs even when another one fails. `env` defaults to the page's global object (tests pass
 * a fake one).
 */
export async function purgeLocalData(env = globalThis) {
  try {
    const regs = await env.navigator.serviceWorker.getRegistrations();
    await Promise.all(regs.map((r) => Promise.resolve().then(() => r.unregister()).catch(() => false)));
  } catch { /* no service worker support */ }
  try {
    const names = await env.caches.keys();
    await Promise.all(names.filter((n) => String(n).startsWith(CACHE_PREFIX))
      .map((n) => Promise.resolve().then(() => env.caches.delete(n)).catch(() => false)));
  } catch { /* no Cache Storage (old browser, private mode, file://) */ }
  try { env.localStorage.clear(); } catch { /* storage blocked or missing */ }
  try { env.sessionStorage.clear(); } catch { /* storage blocked or missing */ }
}
