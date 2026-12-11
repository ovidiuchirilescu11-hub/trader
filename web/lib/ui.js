// UI components of the design system (markup + behaviour). Styling lives in styles.css.
// Every helper returns a DOM node; nothing here touches the document at import time.
import { h } from "./dom.js";
import { icon } from "./icons.js";
import { pct, verdictCode, verdictName, confCode, confName, tone } from "./format.js";

const lc = (s) => String(s).toLowerCase();

// ---- data atoms -------------------------------------------------------------------

/** Verdict badge: badge("B") / badge("CUMPĂRĂ") -> <span class="badge b">CUMPĂRĂ</span>. */
export function badge(verdict, { lg = false } = {}) {
  const c = verdictCode(verdict);
  return h("span", { class: ["badge", lc(c), lg && "lg"] }, verdictName(c));
}

/** Confidence dots (3 = ridicată, 2 = medie, 1 = scăzută); label: true adds the word. */
export function conf(code, { label = false } = {}) {
  const c = confCode(code);
  const name = confName(c);
  const text = name ? `Încredere ${name}` : "Încredere necalculată";
  const dots = h("span", { class: ["conf", c && lc(c)], role: "img", "aria-label": text, title: text },
    h("i"), h("i"), h("i"));
  if (!label) return dots;
  return h("span", { class: "conf-wrap" }, dots, h("span", { class: "conf-label" }, name || "—"));
}

const RING_R = 19;
const RING_C = 2 * Math.PI * RING_R;

/** Score ring 0-100 colored by verdict. size in px (default 44). */
export function scoreRing(score, verdict = "N", { size = 44 } = {}) {
  const c = verdictCode(verdict);
  const s = typeof score === "number" && Number.isFinite(score) ? Math.max(0, Math.min(100, Math.round(score))) : null;
  return h("svg", {
    class: ["score-ring", lc(c)], viewBox: "0 0 44 44", width: size, height: size,
    role: "img", "aria-label": s == null ? "Fără scor" : `Scor ${s} din 100`,
  },
  h("circle", { class: "track", cx: 22, cy: 22, r: RING_R }),
  s == null ? null : h("circle", {
    class: "arc", cx: 22, cy: 22, r: RING_R, transform: "rotate(-90 22 22)",
    "stroke-dasharray": `${((RING_C * s) / 100).toFixed(2)} ${RING_C.toFixed(2)}`,
  }),
  h("text", { x: 22, y: 22, "text-anchor": "middle", "dominant-baseline": "central" }, s == null ? "—" : String(s)));
}

/**
 * Sparkline of closes. tone: "up" | "down" | "flat" (default: last >= first -> up).
 * Decorative (aria-hidden): show the numbers as text next to it.
 */
export function spark(values, { width = 96, height = 28, tone: t, area = true } = {}) {
  const pts = (Array.isArray(values) ? values : []).map((v, i) => [i, v]).filter(([, v]) => typeof v === "number" && Number.isFinite(v));
  if (pts.length < 2) return h("span", { class: "spark spark-empty", style: { width: `${width}px`, height: `${height}px` }, "aria-hidden": "true" });
  const n = (Array.isArray(values) ? values.length : pts.length) - 1 || 1;
  const ys = pts.map(([, v]) => v);
  const min = Math.min(...ys);
  const max = Math.max(...ys);
  const span = max - min || 1;
  const W = 100;
  const H = 30;
  const pad = 2;
  const xy = pts.map(([i, v]) => [(i / n) * W, pad + (1 - (v - min) / span) * (H - 2 * pad)]);
  const line = xy.map(([x, y], k) => `${k ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join("");
  const dir = t ?? (ys[ys.length - 1] >= ys[0] ? "up" : "down");
  return h("svg", {
    class: ["spark", dir], viewBox: `0 0 ${W} ${H}`, width, height, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false",
  },
  area ? h("path", { class: "area", d: `${line}L${xy[xy.length - 1][0].toFixed(2)} ${H}L${xy[0][0].toFixed(2)} ${H}Z` }) : null,
  h("path", { class: "line", d: line }));
}

/** Percent change pill: chg(2.1) -> "+2,1%" on green. */
export function chg(x, { d = 1, lg = false } = {}) {
  return h("span", { class: ["chg", tone(x), lg && "lg"] }, pct(x, d));
}

const SYM_STRIP = /^\^/;
/** Monogram tile for a symbol, tinted by asset class (no external logos). */
export function symIcon(symbol, cls, { size } = {}) {
  const base = String(symbol || "?").replace(SYM_STRIP, "").split(/[.=]/)[0].split("-")[0] || "?";
  const text = base.slice(0, base.length <= 4 ? 4 : 3);
  return h("span", { class: ["sym-ic", size], "data-c": cls || null, "data-len": text.length, "aria-hidden": "true" }, text);
}

/** Pill chip. Clickable when onClick is given (then a toggle button with aria-pressed). */
export function chip(label, { on = false, onClick, icon: ic, tone: t, title, href } = {}) {
  const kids = [ic ? icon(ic, { size: 14 }) : null, label];
  const cls = ["chip", on && "on", t];
  if (href) return h("a", { class: cls, href, title, "aria-current": on ? "true" : null }, kids);
  if (!onClick) return h("span", { class: cls, title }, kids);
  return h("button", { class: cls, type: "button", title, "aria-pressed": on ? "true" : "false", onClick }, kids);
}

/** Small colored dot: dot("up"|"down"|"warn"|"accent", {live:true}). */
export function dot(t = "", { live = false } = {}) {
  return h("span", { class: ["dot", t, live && "live"], "aria-hidden": "true" });
}

// ---- layout pieces -------------------------------------------------------------------

/** Page header: title (h1), optional sub line, actions (nodes) and back link (href). */
export function pageHead(title, { sub, actions, back, eyebrow } = {}) {
  return h("header", { class: "page-head" },
    h("div", { class: "page-head-main" },
      back ? h("a", { class: "btn icon ghost page-back", href: back, "aria-label": "Înapoi" }, icon("chevron-left")) : null,
      h("div", { class: "page-head-text" },
        eyebrow ? h("div", { class: "eyebrow" }, eyebrow) : null,
        h("h1", { class: "page-title" }, title),
        sub ? h("p", { class: "page-sub" }, sub) : null)),
    actions ? h("div", { class: "page-actions" }, actions) : null);
}

/** Section header: title (h2) with an optional link/action on the right. */
export function sectionHead(title, { sub, action, href, actionLabel = "Vezi tot" } = {}) {
  const right = action ?? (href ? h("a", { class: "section-link", href }, actionLabel, icon("chevron-right", { size: 16 })) : null);
  return h("div", { class: "section-head" },
    h("div", { class: "section-head-text" }, h("h2", { class: "section-title" }, title), sub ? h("p", { class: "section-sub" }, sub) : null),
    right);
}

/** Card with optional head: card({title, sub, icon, action, tone, cls, tag}, ...children). */
export function card({ title, sub, icon: ic, action, tone: t, cls, tag = "section", id } = {}, ...children) {
  const head = title || action
    ? h("div", { class: "card-head" },
      h("div", { class: "card-head-text" },
        title ? h("h3", { class: "card-title" }, ic ? icon(ic, { size: 18 }) : null, title) : null,
        sub ? h("p", { class: "card-sub" }, sub) : null),
      action ?? null)
    : null;
  return h(tag, { class: ["card", t && `tone-${t}`, cls], id }, head, children);
}

/** Stat: label above value. tone colors the value ("up", "down", "warn", "accent"). */
export function stat(label, value, { sub, tone: t, lg = false } = {}) {
  return h("div", { class: ["stat", lg && "lg"] },
    h("div", { class: "stat-label" }, label),
    h("div", { class: ["stat-value", "num", t] }, value),
    sub ? h("div", { class: "stat-sub" }, sub) : null);
}

const BANNER_ICON = { info: "info", warn: "warning", err: "warning" };

/** Banner: kind "info" | "warn" | "err"; action {label, onClick} or {label, href}. */
export function banner(kind, text, { title, action, icon: ic } = {}) {
  let act = null;
  if (action) {
    act = action.href
      ? h("a", { class: "btn ghost banner-act", href: action.href }, action.label)
      : h("button", { class: "btn ghost banner-act", type: "button", onClick: action.onClick }, action.label);
  }
  return h("div", { class: ["banner", kind], role: kind === "err" ? "alert" : "status" },
    icon(ic ?? BANNER_ICON[kind] ?? "info"),
    h("div", { class: "banner-text" }, title ? h("strong", null, title) : null, title ? " " : null, text),
    act);
}

/** Empty state: icon + title + text + optional action ({label, href} | {label, onClick} | Node). */
export function empty({ icon: ic = "info", title, text, action } = {}) {
  let act = null;
  if (action) {
    if (typeof Node !== "undefined" && action instanceof Node) act = action;
    else if (action.href) act = h("a", { class: ["btn", action.primary !== false && "primary"], href: action.href }, action.label);
    else act = h("button", { class: ["btn", action.primary !== false && "primary"], type: "button", onClick: action.onClick }, action.label);
  }
  return h("div", { class: "empty" },
    h("div", { class: "empty-ic" }, icon(ic, { size: 24 })),
    title ? h("div", { class: "empty-title" }, title) : null,
    text ? h("p", { class: "empty-text" }, text) : null,
    act);
}

/** Skeletons: "view" (page), "card", "list" (rows), "lines". */
export function skeleton(kind = "card", { rows = 4 } = {}) {
  const line = (w, cls = "sk-line") => h("div", { class: ["skeleton", cls], style: { width: w } });
  if (kind === "lines") return h("div", { class: "stack gap-8", "aria-hidden": "true" }, line("90%"), line("75%"), line("60%"));
  if (kind === "list") {
    return h("div", { class: "list", "aria-hidden": "true" }, Array.from({ length: rows }, () =>
      h("div", { class: "row" }, h("div", { class: "skeleton sk-circle", style: { width: "36px", height: "36px" } }),
        h("div", { class: "row-main stack gap-8" }, line("40%"), line("65%")),
        h("div", { class: "skeleton sk-line", style: { width: "56px" } }))));
  }
  if (kind === "view") {
    return h("div", { class: "sk-view", "aria-busy": "true", "aria-label": "Se încarcă" },
      h("div", { class: "stack gap-8" }, line("min(320px, 60%)", "sk-title"), line("min(220px, 40%)")),
      h("div", { class: "skeleton sk-card" }),
      h("div", { class: "grid-2" }, h("div", { class: "skeleton sk-card" }), h("div", { class: "skeleton sk-card" })));
  }
  return h("div", { class: "card stack gap-12", "aria-hidden": "true" }, line("40%", "sk-title"), line("90%"), line("80%"), line("55%"));
}

/**
 * Segmented control (radio group). options: [{value, label}] or strings.
 * `disabled`: the group and every button get aria-disabled="true" (not `disabled`, so the checked button stays focusable and a screen
 * reader can say why), clicks and arrow keys do nothing, and `describedBy` (an element id) is set as aria-describedby on the group
 * and on every button. Without `disabled`, `describedBy` is ignored.
 */
export function seg(options, value, onChange, { label, block = false, disabled = false, describedBy } = {}) {
  const opts = options.map((o) => (typeof o === "object" ? o : { value: o, label: String(o) }));
  const buttons = [];
  const why = disabled && describedBy ? describedBy : null;
  const select = (i, focus) => {
    buttons.forEach((b, k) => {
      b.setAttribute("aria-checked", k === i ? "true" : "false");
      b.tabIndex = k === i ? 0 : -1;
    });
    if (focus) buttons[i].focus();
    onChange?.(opts[i].value);
  };
  opts.forEach((o, i) => {
    const on = o.value === value;
    buttons.push(h("button", {
      type: "button", role: "radio", "aria-checked": on ? "true" : "false", tabindex: on ? 0 : -1,
      "aria-disabled": disabled ? "true" : null, "aria-describedby": why,
      onClick: () => { if (!disabled && buttons[i].getAttribute("aria-checked") !== "true") select(i, false); },
      onKeyDown: (e) => {
        if (disabled) return;
        const d = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
        if (!d) return;
        e.preventDefault();
        select((i + d + opts.length) % opts.length, true);
      },
    }, o.label));
  });
  if (!opts.some((o) => o.value === value) && buttons[0]) buttons[0].tabIndex = 0;
  return h("div", {
    class: ["seg", block && "block"], role: "radiogroup", "aria-label": label,
    "aria-disabled": disabled ? "true" : null, "aria-describedby": why,
  }, buttons);
}

/**
 * Tabs. items: [{value, label, href?}]. With href the tabs are links (route-driven);
 * otherwise buttons calling onChange(value).
 */
export function tabs(items, value, onChange, { label } = {}) {
  return h("div", { class: "tabs", role: "tablist", "aria-label": label },
    items.map((it) => {
      const on = it.value === value;
      const attrs = { class: ["tab", on && "on"], role: "tab", "aria-selected": on ? "true" : "false" };
      return it.href
        ? h("a", { ...attrs, href: it.href }, it.label)
        : h("button", { ...attrs, type: "button", onClick: () => onChange?.(it.value) }, it.label);
    }));
}

// ---- overlays: sheet / confirm / toast -------------------------------------------------

const stack = [];
let seq = 0;
let popInstalled = false;
const FOCUSABLE = [
  "a[href]", "area[href]", "button:not([disabled])", 'input:not([disabled]):not([type="hidden"])',
  "select:not([disabled])", "textarea:not([disabled])", "summary", '[contenteditable]:not([contenteditable="false"])',
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

function setInert(on) {
  const app = document.getElementById("app");
  if (app) app.inert = on;
  document.documentElement.classList.toggle("sheet-open", on);
}

function installPop() {
  if (popInstalled) return;
  popInstalled = true;
  // Back button/gesture closes the top sheet (each sheet adds a same-URL history entry).
  window.addEventListener("popstate", () => {
    const want = history.state?.trSheet;
    for (let i = stack.length - 1; i >= 0; i--) {
      if (stack[i].id === want) break;
      stack[i].finish();
    }
  });
}

const reduceMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/**
 * Bottom sheet on phone, centered modal from 900px. Focus is trapped inside, Esc, the
 * backdrop, the close button and the Back button close it.
 *   const s = openSheet({title, content, actions, wide, onClose});
 *   await s.close();      // resolves once closed (await it before navigating)
 * Plain "#/..." links inside the sheet already close it first, then navigate.
 * content/actions: Node | string | array. Returns {el, body, close, closed}.
 */
export function openSheet({ title, content, actions, wide = false, onClose, label } = {}) {
  installPop();
  const id = `sheet${++seq}`;
  const titleId = `${id}-title`;
  let resolveClosed;
  const closed = new Promise((r) => { resolveClosed = r; });
  let done = false;

  const body = h("div", { class: "sheet-body" }, content);
  const panel = h("div", {
    class: ["sheet", wide && "wide"], role: "dialog", "aria-modal": "true", tabindex: "-1",
    "aria-labelledby": title ? titleId : null, "aria-label": title ? null : label || "Fereastră",
  },
  h("div", { class: "sheet-handle", "aria-hidden": "true" }),
  h("div", { class: "sheet-head" },
    h("h2", { class: "sheet-title", id: titleId }, title || ""),
    h("button", { class: "btn icon ghost", type: "button", "aria-label": "Închide", onClick: () => api.close() }, icon("close"))),
  body,
  actions ? h("div", { class: "sheet-foot" }, actions) : null);
  const root = h("div", { class: "sheet-root" }, h("div", { class: "sheet-backdrop", onClick: () => api.close() }), panel);
  const prevFocus = document.activeElement;

  // In-app links inside the sheet: close it (its history entry) first, then navigate.
  panel.addEventListener("click", (e) => {
    const a = e.target.closest?.("a[href]");
    const href = a?.getAttribute("href");
    if (!href || !href.startsWith("#/") || e.defaultPrevented) return;
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    api.close().then(() => { location.hash = href; });
  });

  const onKey = (e) => {
    if (stack[stack.length - 1] !== api) return;
    if (e.key === "Escape") {
      e.preventDefault();
      api.close();
    } else if (e.key === "Tab") {
      const f = [...panel.querySelectorAll(FOCUSABLE)].filter((x) => x.offsetParent !== null || x === document.activeElement);
      if (!f.length) { e.preventDefault(); panel.focus(); return; }
      const first = f[0];
      const last = f[f.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === panel)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  };

  const api = {
    id, el: panel, body, closed,
    close() {
      if (done) return closed;
      if (history.state?.trSheet === id) {
        history.back(); // popstate -> finish()
        setTimeout(() => api.finish(), 400); // safety net
      } else api.finish();
      return closed;
    },
    finish() {
      if (done) return;
      done = true;
      const i = stack.indexOf(api);
      if (i >= 0) stack.splice(i, 1);
      document.removeEventListener("keydown", onKey, true);
      const remove = () => root.remove();
      if (reduceMotion()) remove();
      else {
        root.classList.add("closing");
        setTimeout(remove, 200);
      }
      if (!stack.length) setInert(false);
      if (prevFocus && typeof prevFocus.focus === "function" && document.contains(prevFocus)) prevFocus.focus({ preventScroll: true });
      try { onClose?.(); } finally { resolveClosed(); }
    },
  };

  stack.push(api);
  document.body.append(root);
  setInert(true);
  document.addEventListener("keydown", onKey, true);
  history.pushState({ ...(history.state || {}), trSheet: id }, "");
  requestAnimationFrame(() => panel.focus({ preventScroll: true }));
  return api;
}

/** Close every open sheet without touching history (used on route changes). */
export function closeAllSheets() {
  for (const s of [...stack].reverse()) s.finish();
}

/** Confirmation dialog -> Promise<boolean>. */
export function confirm({ title = "Ești sigur?", text, ok = "Confirmă", cancel = "Renunță", danger = false } = {}) {
  let answer = false;
  let sheet;
  const finish = async (v) => {
    answer = v;
    await sheet.close();
  };
  sheet = openSheet({
    title,
    content: text ? h("p", { class: "lead" }, text) : null,
    actions: [
      h("button", { class: "btn ghost", type: "button", onClick: () => finish(false) }, cancel),
      h("button", { class: ["btn", danger ? "danger" : "primary"], type: "button", onClick: () => finish(true) }, ok),
    ],
  });
  return sheet.closed.then(() => answer);
}

let toastRoot = null;
let toastCurrent = null;
const TOAST_ICON = { info: "info", ok: "check", err: "warning" };

/** Toast message. kind: "info" | "ok" | "err"; action: {label, onClick}. Returns dismiss(). */
export function toast(message, { kind = "info", timeout = 3200, action } = {}) {
  if (!toastRoot || !document.body.contains(toastRoot)) {
    toastRoot = h("div", { class: "toasts", role: "status", "aria-live": "polite" });
    document.body.append(toastRoot);
  }
  toastCurrent?.();
  const el = h("div", { class: ["toast", kind] },
    icon(TOAST_ICON[kind] ?? "info"),
    h("span", { class: "toast-msg" }, message),
    action ? h("button", { class: "toast-act", type: "button", onClick: () => { dismiss(); action.onClick?.(); } }, action.label) : null);
  let timer = null;
  function dismiss() {
    if (timer) clearTimeout(timer);
    if (toastCurrent === dismiss) toastCurrent = null;
    if (!el.isConnected) return;
    el.classList.add("leaving");
    setTimeout(() => el.remove(), reduceMotion() ? 0 : 180);
  }
  toastRoot.append(el);
  toastCurrent = dismiss;
  if (timeout > 0) timer = setTimeout(dismiss, action ? Math.max(timeout, 6000) : timeout);
  return dismiss;
}
