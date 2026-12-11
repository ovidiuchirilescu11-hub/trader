// TRADER app shell: navigation (rail + tab bar), routing, view loading, banners, footer.
//
// View contract (web/views/<name>.js):
//   export async function render(container, route, ctx)   // required
//   export const live = true;          // optional: re-render on state/live-data changes
//   export const needsLatest = false;  // optional: render even when latest.json is missing
//   export const selfManaged = true;   // optional: the view follows store changes itself
//                                      // (store.onChange); the app never re-renders it for them
// render() may return a cleanup function (called when the view is replaced or left).
// First render of a page: container is attached and starts with a loading skeleton; replace
// it with mount(container, ...). Re-renders of the same page (live updates, query changes,
// refresh()) render into a fresh, detached, empty container that is swapped in when render
// resolves: no skeleton, no fade, scroll kept, and focus restored to the element with the
// same id or data-key. Query elements inside `container`, not the document.
// ctx = {latest, state, live, kb, signal, refresh(), reloadData(), setTitle(text)}:
//   latest/state/live are live getters (always current); latest is non-null unless the view
//   opted out with needsLatest = false; kb is lib/kb.js; signal aborts when the view is
//   replaced or left; refresh() re-renders the view; reloadData() refetches latest + live and
//   re-renders when the analysis changed. For partial updates without re-rendering use
//   store.onChange(fn, {signal: ctx.signal}).
import { h, mount } from "./lib/dom.js";
import * as api from "./lib/api.js";
import * as store from "./lib/store.js";
import * as kb from "./lib/kb.js";
import * as router from "./lib/router.js";
import { icon, LOGO } from "./lib/icons.js";
import { dateRo, timeRo, dayTimeRo, isStale, staleUntilText, plural } from "./lib/format.js";
import { banner, empty, skeleton, openSheet, closeAllSheets, toast, pageHead, dot } from "./lib/ui.js";

const NAV = [
  { name: "azi", label: "Azi", title: "Ce să faci azi", icon: "azi", tab: true },
  { name: "top", label: "Top", title: "Top oportunități", icon: "top", tab: true },
  { name: "stiri", label: "Știri", title: "Știri și calendar", icon: "stiri", tab: true },
  { name: "cauta", label: "Caută", title: "Caută", icon: "cauta", tab: true },
  { name: "scor", label: "Scor", title: "Scorul recomandărilor", icon: "scor", desc: "Cum s-au descurcat recomandările aplicației" },
  { name: "pozitii", label: "Poziții", doc: "Pozițiile mele", title: "Pozițiile mele", icon: "pozitii", desc: "Profit sau pierdere și ce faci cu fiecare" },
  { name: "invata", label: "Învață", title: "Învață", icon: "invata", desc: "Lumânări, indicatori, evenimente, glosar" },
  { name: "setari", label: "Setări", title: "Setări", icon: "setari", desc: "Cont, risc, CFD-uri și levier, alerte, instalare pe telefon" },
];
const BY_NAME = Object.fromEntries(NAV.map((n) => [n.name, n]));
const MORE = new Set(NAV.filter((n) => !n.tab).map((n) => n.name));
const VIEW_FILE = {
  azi: "azi", top: "top", i: "instrument", stiri: "stiri", cauta: "cauta",
  scor: "scor", pozitii: "pozitii", invata: "invata", setari: "setari",
};
const DEV_VIEWS = { "dev-ui": "./dev/showcase.js" };
const NO_DATA_OK = new Set(["invata", "setari", "dev-ui"]);
const REFRESH_EVERY = 5 * 60_000;

const $ = (id) => document.getElementById(id);
const els = {};

const S = {
  latest: null, // the analysis on screen
  pendingLatest: null, // a newer analysis, shown after the user taps "Actualizează"
  latestError: null,
  live: null,
  disclaimer: null,
  route: null,
  mod: null, // module of the mounted view
  mounted: null, // route name of the mounted view
  key: null,
  seq: 0,
  cleanup: null, // cleanup of the mounted view
  abort: null, // AbortController of the mounted view
  lastTab: null,
  lastRefresh: 0,
  refreshing: null,
};
const scrollPos = new Map();

// ---- navigation chrome -------------------------------------------------------------

function navLink(item, { rail = false } = {}) {
  return h("a", {
    class: "nav-item", href: router.href(item.name), "data-nav": item.name,
    title: rail && item.doc ? item.doc : null,
  },
  h("span", { class: "nav-pill" }, icon(item.icon, { size: 22 })),
  h("span", { class: "nav-label" }, item.label));
}

function renderRail() {
  mount(els.rail,
    h("a", { class: "rail-logo", href: router.href("azi"), "aria-label": "TRADER, pagina Azi", html: LOGO }),
    NAV.slice(0, 4).map((n) => navLink(n, { rail: true })),
    h("div", { class: "rail-sep", role: "presentation" }),
    NAV.slice(4, 7).map((n) => navLink(n, { rail: true })),
    h("div", { class: "rail-spacer" }),
    navLink(NAV[7], { rail: true }));
}

function renderTabbar() {
  mount(els.tabbar,
    NAV.filter((n) => n.tab).map((n) => navLink(n)),
    h("button", {
      class: "nav-item", type: "button", "data-nav": "more", "aria-haspopup": "dialog", "aria-expanded": "false",
      onClick: openMore,
    }, h("span", { class: "nav-pill" }, icon("more", { size: 22 })), h("span", { class: "nav-label" }, "Mai mult")));
}

function setActiveNav(name) {
  if (BY_NAME[name]) S.lastTab = name;
  // Instrument pages keep the tab they were opened from (Top when opened directly).
  const shown = BY_NAME[name] ? name : name === "i" ? S.lastTab ?? "top" : null;
  for (const el of document.querySelectorAll("[data-nav]")) {
    const n = el.dataset.nav;
    const on = n === shown || (n === "more" && MORE.has(shown));
    el.classList.toggle("on", on);
    if (el.tagName === "A") {
      if (n === name) el.setAttribute("aria-current", "page");
      else el.removeAttribute("aria-current");
    }
  }
}

function openMore() {
  const btn = els.tabbar.querySelector('[data-nav="more"]');
  btn?.setAttribute("aria-expanded", "true");
  const cur = S.route?.name;
  const l = S.latest;
  const sheet = openSheet({
    title: "Mai mult",
    content: [
      h("nav", { class: "menu", "aria-label": "Alte secțiuni" }, NAV.filter((n) => !n.tab).map((item) =>
        h("a", {
          class: ["menu-item", cur === item.name && "on"], href: router.href(item.name),
          "aria-current": cur === item.name ? "page" : null,
          onClick: async (e) => {
            e.preventDefault();
            await sheet.close();
            location.hash = router.href(item.name);
          },
        },
        h("span", { class: "menu-ic" }, icon(item.icon)),
        h("span", { class: "menu-text" }, h("span", { class: "menu-title" }, item.title), h("span", { class: "menu-desc" }, item.desc)),
        icon("chevron-right", { cls: "row-chev" })))),
      l ? h("p", { class: "help mt-12" }, `Analiza zilnică: ${dateRo(l.generated_at)}, ${timeRo(l.generated_at)}`) : null,
    ],
    onClose: () => btn?.setAttribute("aria-expanded", "false"),
  });
}

// ---- banners & footer ----------------------------------------------------------------

// Banners are re-mounted only when their content changes, so screen readers don't
// re-announce them on every periodic refresh.
let bannerKey = null;
function renderBanners() {
  const l = S.latest;
  const items = [];
  if (api.isOffline() && l) {
    items.push({
      kind: "err", icon: "wifi-off", title: "Ești offline.", text: `Vezi datele salvate din ${dateRo(l.generated_at)}.`,
      action: { label: "Reîncearcă", onClick: () => refresh({ user: true }) },
    });
  }
  const saveErr = store.saveError();
  if (saveErr) items.push({ kind: "err", icon: "warning", text: `Nu am putut salva modificările: ${saveErr}` });
  if (S.pendingLatest) {
    items.push({
      kind: "info", icon: "refresh", title: "A sosit analiza nouă.",
      text: `Analiza din ${dayTimeRo(S.pendingLatest.generated_at)} e gata.`,
      action: { label: "Actualizează", onClick: adoptLatest },
    });
  } else if (l && isStale(l.generated_at)) {
    items.push({ kind: "warn", icon: "clock", text: `Datele sunt din ${dateRo(l.generated_at)}. ${staleUntilText()}` });
  }
  const key = JSON.stringify(items.map((b) => [b.kind, b.title ?? "", b.text]));
  if (key === bannerKey) return;
  bannerKey = key;
  mount(els.banners, items.map((b) => banner(b.kind, b.text, { title: b.title, icon: b.icon, action: b.action })));
}

let footKey = null;
function renderFooter() {
  const l = S.latest;
  const tone = api.isOffline() ? "down" : l && isStale(l.generated_at) ? "warn" : "up";
  const disclaimer = S.disclaimer ?? kb.DEFAULT_DISCLAIMER;
  const key = JSON.stringify([l?.generated_at ?? null, l?.counts?.analysed ?? null, tone, disclaimer]);
  if (key === footKey) return;
  footKey = key;
  mount(els.foot,
    l ? h("div", { class: "foot-data" },
      h("span", { class: "foot-when" }, dot(tone), `Analiza zilnică: ${dateRo(l.generated_at)}, ${timeRo(l.generated_at)}`),
      h("span", { class: "foot-count" }, plural(l.counts.analysed, "instrument analizat", "instrumente analizate"))) : null,
    h("p", null, disclaimer));
}

function renderChrome() {
  renderBanners();
  renderFooter();
}

/** Show the analysis that arrived in the background (the "Actualizează" button). */
function adoptLatest() {
  if (!S.pendingLatest) return;
  S.latest = S.pendingLatest;
  S.pendingLatest = null;
  S.latestError = null;
  renderChrome();
  renderCurrent();
}

// ---- views ------------------------------------------------------------------------------

const viewPath = (name) => DEV_VIEWS[name] ?? `./views/${VIEW_FILE[name]}.js`;

const modCache = new Map();
function loadView(name) {
  if (!modCache.has(name)) {
    const p = import(viewPath(name));
    modCache.set(name, p);
    p.catch(() => modCache.delete(name));
  }
  return modCache.get(name);
}

// Why did a view module fail to import? Only a 404 for the view file itself means the
// view doesn't exist yet; a syntax error or a broken dependency is a real failure.
async function probeView(name) {
  try {
    const res = await fetch(new URL(viewPath(name), import.meta.url), { method: "HEAD", cache: "no-store" });
    return res.status === 404 ? "missing" : "present";
  } catch {
    return "unreachable";
  }
}

function titleFor(route) {
  if (route.name === "i") return route.params[0] || "Instrument";
  if (route.name === "dev-ui") return "Sistem de design";
  return BY_NAME[route.name]?.title ?? "TRADER";
}

function docTitle(route) {
  if (route.name === "i") return route.params[0] || "Instrument";
  if (route.name === "dev-ui") return "Sistem de design";
  const n = BY_NAME[route.name];
  return n ? n.doc ?? n.label : "TRADER";
}

const setTitle = (t) => { document.title = t ? `TRADER · ${t}` : "TRADER"; };

function makeCtx(signal) {
  return {
    get latest() { return S.latest; },
    get state() { return store.get(); },
    get live() { return S.live; },
    kb,
    signal,
    refresh: () => renderCurrent(),
    reloadData: () => refresh({ quiet: true }),
    setTitle,
  };
}

function stateCard(route, opts) {
  return [
    pageHead(titleFor(route), { sub: route.name === "azi" ? dateRo(Date.now()) : undefined }),
    h("section", { class: "card state-card" }, empty(opts)),
  ];
}

function renderWip(host, route) {
  const t = titleFor(route);
  mount(host, stateCard(route, {
    icon: "tool",
    title: `Secțiunea „${t}” e în lucru`,
    text: "Apare într-o versiune următoare a aplicației. Între timp, folosește celelalte secțiuni din meniu.",
    action: route.name === "azi" ? null : { label: "Mergi la Azi", href: router.href("azi"), primary: false },
  }));
}

function renderNoData(host, route) {
  const e = S.latestError;
  const retry = { label: "Reîncearcă", onClick: () => refresh({ user: true }) };
  let opts;
  if (e?.offline) {
    opts = { icon: "wifi-off", title: "Nu am putut încărca analiza", text: "Verifică conexiunea la internet și încearcă din nou.", action: retry };
  } else if (e?.status === 404) {
    opts = api.isLocal()
      ? { icon: "clock", title: "Încă nu există o analiză", text: "Pornește prima analiză din Setări → Date, apoi revino aici.", action: { label: "Deschide Setări", href: router.href("setari") } }
      : { icon: "clock", title: "Încă nu există o analiză", text: "Prima analiză apare după rularea de seară (luni–vineri, după închiderea burselor din SUA)." };
  } else {
    opts = { icon: "warning", title: "Analiza nu a putut fi citită", text: "Datele primite par incomplete. Încearcă din nou peste câteva minute.", action: retry };
  }
  mount(host, stateCard(route, opts));
}

function details(err) {
  return h("details", { class: "disclosure muted small state-card" },
    h("summary", null, "Detalii tehnice"),
    h("pre", { class: "small", style: { whiteSpace: "pre-wrap", margin: 0 } }, String(err?.stack || err)));
}

function renderCrash(host, route, err) {
  mount(host,
    stateCard(route, {
      icon: "warning",
      title: "Ceva n-a mers la afișarea paginii",
      text: "Încearcă din nou. Dacă se repetă, închide și redeschide aplicația.",
      action: { label: "Reîncearcă", onClick: () => renderCurrent() },
    }),
    details(err));
}

async function renderLoadError(host, route, err, seq) {
  const kind = await probeView(route.name);
  if (seq !== S.seq) return;
  if (kind === "missing") return renderWip(host, route);
  if (kind === "unreachable") {
    return mount(host, stateCard(route, {
      icon: "wifi-off",
      title: "Pagina nu e disponibilă offline",
      text: "Deschide-o o dată când ai internet, ca să rămână salvată pe dispozitiv.",
      action: { label: "Reîncarcă", onClick: () => location.reload() },
    }));
  }
  console.warn(`Pagina „${titleFor(route)}” nu s-a putut încărca:`, err);
  // A failed module import stays failed until the page reloads, so retry = reload.
  return mount(host,
    stateCard(route, {
      icon: "warning",
      title: "Pagina nu s-a putut încărca",
      text: "Încearcă din nou. Dacă se repetă, închide și redeschide aplicația.",
      action: { label: "Reîncearcă", onClick: () => location.reload() },
    }),
    details(err));
}

// Tear down the mounted view: abort its signal, run its cleanup.
function teardown() {
  S.abort?.abort();
  S.abort = null;
  const c = S.cleanup;
  S.cleanup = null;
  if (typeof c === "function") {
    try { c(); } catch (e) { console.error(e); }
  }
}

const canRender = (mod, route) =>
  !!mod && typeof mod.render === "function" && (!!S.latest || mod.needsLatest === false || NO_DATA_OK.has(route.name));

function captureFocus() {
  const a = document.activeElement;
  if (!a || a === document.body || !els.view.contains(a)) return null;
  const ref = a.id ? { id: a.id } : a.dataset?.key ? { key: a.dataset.key } : null;
  if (ref && typeof a.selectionStart === "number") ref.sel = [a.selectionStart, a.selectionEnd];
  return ref;
}

function restoreFocus(ref, host) {
  if (!ref) return;
  const el = host.querySelector(ref.id ? `#${CSS.escape(ref.id)}` : `[data-key="${CSS.escape(ref.key)}"]`);
  if (!el || typeof el.focus !== "function") return;
  el.focus({ preventScroll: true });
  if (ref.sel && typeof el.setSelectionRange === "function") {
    try { el.setSelectionRange(ref.sel[0], ref.sel[1]); } catch { /* not a text field */ }
  }
}

// Same page again: render detached, then swap in place (scroll + focus kept).
async function renderInPlace(seq, mod, route) {
  const ac = new AbortController();
  const host = h("div", { class: "view-host no-anim" });
  let out;
  try {
    out = await mod.render(host, route, makeCtx(ac.signal));
  } catch (e) {
    ac.abort();
    if (seq !== S.seq) return;
    console.error(e);
    teardown();
    const crashHost = h("div", { class: "view-host no-anim" });
    mount(els.view, crashHost);
    S.mod = mod;
    S.mounted = pageKey(route);
    renderCrash(crashHost, route, e);
    return;
  }
  if (seq !== S.seq) {
    ac.abort();
    if (typeof out === "function") out();
    return;
  }
  const y = window.scrollY;
  const focusRef = captureFocus();
  teardown();
  mount(els.view, host);
  S.mod = mod;
  S.mounted = pageKey(route);
  S.abort = ac;
  S.cleanup = typeof out === "function" ? out : null;
  window.scrollTo(0, y);
  restoreFocus(focusRef, host);
}

// A page is its route name + params: #/i/NVDA -> #/i/AAPL is a new mount, not a re-render.
const pageKey = (route) => [route.name, ...route.params].join("/");

async function renderView(route, { keepScroll = false, restore = null, focus = false } = {}) {
  const seq = ++S.seq;
  const samePage = keepScroll && S.mounted === pageKey(route);
  if (!samePage) teardown();
  const slow = samePage ? null : setTimeout(() => {
    if (seq === S.seq) mount(els.view, h("div", { class: "view-host" }, skeleton("view")));
  }, 150);
  let mod = null;
  let loadErr = null;
  try {
    mod = await loadView(route.name);
  } catch (e) {
    loadErr = e;
  }
  clearTimeout(slow);
  if (seq !== S.seq) return;
  if (samePage && !loadErr && canRender(mod, route)) return renderInPlace(seq, mod, route);
  if (samePage) teardown();

  S.mod = mod;
  S.mounted = pageKey(route);
  const host = h("div", { class: "view-host" });
  mount(els.view, host);
  if (!keepScroll) window.scrollTo(0, restore ?? 0);
  if (focus) els.view.focus({ preventScroll: true });

  if (loadErr) return renderLoadError(host, route, loadErr, seq);
  if (typeof mod.render !== "function") return renderWip(host, route);
  if (!canRender(mod, route)) return renderNoData(host, route);

  mount(host, skeleton("view"));
  const ac = new AbortController();
  S.abort = ac;
  try {
    const out = await mod.render(host, route, makeCtx(ac.signal));
    if (seq !== S.seq) {
      ac.abort();
      if (typeof out === "function") out();
      return;
    }
    S.cleanup = typeof out === "function" ? out : null;
    if (restore != null) window.scrollTo(0, restore);
  } catch (e) {
    if (seq !== S.seq) return;
    console.error(e);
    renderCrash(host, route, e);
  }
}

function renderCurrent() {
  if (!S.route) return;
  // Re-read the hash: views may have updated the query with router.go(..., {silent: true}).
  const r = router.current();
  if (r.name === S.route.name && r.params.join("/") === S.route.params.join("/")) S.route = r;
  return renderView(S.route, { keepScroll: true });
}

const newKey = () => "k" + Math.random().toString(36).slice(2, 10);

function onRoute(route) {
  const known = BY_NAME[route.name] || route.name === "i" || DEV_VIEWS[route.name];
  if (!known) return router.go(router.href("azi"), { replace: true });
  if (route.name === "i" && !route.params[0]) return router.go(router.href("top"), { replace: true });

  closeAllSheets();
  const prev = S.route;
  const samePage = !!prev && prev.name === route.name && prev.params.join("/") === route.params.join("/");
  // A waiting analysis is taken on the next move to another page, so lists and detail
  // pages never show different days.
  if (S.pendingLatest && !samePage) {
    S.latest = S.pendingLatest;
    S.pendingLatest = null;
    S.latestError = null;
    renderChrome();
  }

  // Scroll memory per history entry: Back restores where you were.
  if (S.key) scrollPos.set(S.key, window.scrollY);
  let key = history.state?.trKey;
  const restore = key && scrollPos.has(key) && !samePage ? scrollPos.get(key) : null;
  if (!key) {
    key = newKey();
    history.replaceState({ ...(history.state || {}), trKey: key }, "");
  }
  S.key = key;
  S.route = route;
  setActiveNav(route.name);
  setTitle(docTitle(route));
  return renderView(route, { keepScroll: samePage, restore, focus: !samePage && !!prev });
}

// ---- data refresh -------------------------------------------------------------------------

function flushPending() {
  if (store.pending()) store.flush().catch((e) => console.error(e));
}

/**
 * Refetch latest + live, push pending state changes, update banners. A new analysis is not
 * swapped in under the reader: it waits behind the "A sosit analiza nouă" banner (quiet:
 * adopt it and re-render now). An unchanged analysis keeps the same latest object.
 */
function refresh({ user = false, quiet = false } = {}) {
  flushPending();
  if (S.refreshing) return S.refreshing;
  S.refreshing = (async () => {
    const prevLive = S.live?.updated_at ?? null;
    let fresh = null;
    try {
      fresh = await api.getLatest(true);
      S.latestError = null;
    } catch (e) {
      S.latestError = e;
      if (user) toast(e?.offline ? "Încă nu ai conexiune la internet." : "Nu am putut actualiza datele.", { kind: "err" });
    }
    S.live = await api.getLive(true);
    S.lastRefresh = Date.now();
    let rerender = false;
    if (fresh) {
      if (!S.latest) {
        S.latest = fresh;
        rerender = true;
      } else if (fresh.generated_at === S.latest.generated_at) {
        S.pendingLatest = null;
      } else if (quiet) {
        S.latest = fresh;
        S.pendingLatest = null;
        rerender = true;
      } else {
        S.pendingLatest = fresh;
      }
    }
    renderChrome();
    if (rerender) renderCurrent();
    else if (S.mod?.live === true && (S.live?.updated_at ?? null) !== prevLive) renderCurrent();
    else if (user && !S.latestError && !S.pendingLatest) toast("Datele sunt la zi.", { kind: "ok" });
  })().finally(() => { S.refreshing = null; });
  return S.refreshing;
}

// Banners follow every state change (save errors). Views: live views re-render on every
// state change; any view re-renders when another device's save was merged in or the server
// state replaced the local copy at boot; views that follow the store themselves
// (selfManaged) are never re-rendered for state changes.
let storeQueued = false;
function onStoreChange(_state, info) {
  const reason = info?.reason;
  renderBanners();
  if (reason === "save-error" || reason === "reset" || S.mod?.selfManaged === true) return;
  if (!(S.mod?.live === true || reason === "merge" || reason === "load") || storeQueued) return;
  storeQueued = true;
  queueMicrotask(() => {
    storeQueued = false;
    renderCurrent();
  });
}

function onKey(e) {
  if (e.defaultPrevented || document.documentElement.classList.contains("sheet-open")) return;
  const t = e.target;
  const typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
  const toSearch = ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey)) ||
    (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey);
  if (toSearch) {
    e.preventDefault();
    location.hash = router.href("cauta");
  }
}

const withTimeout = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(() => r(null), ms))]);

// ---- boot -----------------------------------------------------------------------------------

async function boot() {
  els.rail = $("rail");
  els.tabbar = $("tabbar");
  els.banners = $("banners");
  els.view = $("view");
  els.foot = $("foot");
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  renderRail();
  renderTabbar();
  $("skip")?.addEventListener("click", (e) => {
    e.preventDefault();
    els.view.focus();
  });

  // State: paint from this device's copy now; reconcile with the server in the background.
  store.loadLocal();
  store.onChange(onStoreChange);
  store.load().catch((e) => console.error(e));

  const [latest, live] = await Promise.allSettled([api.getLatest(), withTimeout(api.getLive(), 3000)]);
  if (latest.status === "fulfilled") S.latest = latest.value;
  else S.latestError = latest.reason;
  S.live = live.status === "fulfilled" ? live.value : null;
  S.lastRefresh = Date.now();
  renderChrome();
  kb.disclaimer().then((d) => { S.disclaimer = d; renderFooter(); });

  api.onNetChange(renderChrome);
  window.addEventListener("online", () => refresh());
  window.addEventListener("offline", () => api.markOffline(true));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    flushPending();
    if (Date.now() - S.lastRefresh > REFRESH_EVERY) refresh();
  });
  setInterval(() => {
    if (document.visibilityState === "visible") refresh();
  }, REFRESH_EVERY);
  document.addEventListener("keydown", onKey);

  // Offline support (web/sw.js), registered once the first view is on screen. "?nosw" skips it
  // and removes one registered before (debugging).
  if ("serviceWorker" in navigator) {
    if (new URLSearchParams(location.search).has("nosw")) {
      navigator.serviceWorker.getRegistrations().then((rs) => Promise.all(rs.map((r) => r.unregister()))).catch(() => {});
    } else {
      setTimeout(() => navigator.serviceWorker.register("/sw.js").catch(() => {}), 1000);
    }
  }

  router.start(onRoute);
}

window.TRADER = { api, store, router, refresh };
boot().catch((e) => {
  console.error(e);
  mount(document.getElementById("view"), h("div", { class: "card state-card" },
    empty({ icon: "warning", title: "Aplicația nu a pornit", text: "Reîncarcă pagina. Dacă se repetă, verifică conexiunea.", action: { label: "Reîncarcă", onClick: () => location.reload() } })));
});
