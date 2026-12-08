// Tiny DOM helpers. h() builds elements (HTML and SVG), mount() replaces content.

const SVG_NS = "http://www.w3.org/2000/svg";
const SVG_TAGS = new Set([
  "svg", "g", "path", "circle", "ellipse", "line", "polyline", "polygon", "rect", "text", "tspan",
  "defs", "linearGradient", "radialGradient", "stop", "clipPath", "mask", "pattern", "use", "symbol", "marker",
]);
// Set as DOM properties after children exist (a <select>'s value needs its options).
const PROPS = new Set(["value", "checked", "selected", "indeterminate", "defaultValue"]);
// Attributes that navigate or load: their values go through safeUrl().
const URL_ATTRS = new Set(["href", "src", "action", "formaction", "xlink:href", "poster", "data"]);
// Attributes that carry markup: never set through h() (safeUrl can't vet HTML).
const DROP_ATTRS = new Set(["srcdoc"]);
const SAFE_SCHEMES = new Set(["http", "https", "mailto", "tel"]);
const codePoint = (n) => (Number.isInteger(n) && n >= 0 && n <= 0x10ffff ? String.fromCodePoint(n) : "");

/**
 * URL allow-list for href/src/action/formaction: "#…", relative URLs, http:, https:, mailto:
 * and tel: pass unchanged (trimmed); anything else -> "#". The scheme is checked the way a
 * browser would read it, so "javascript:", "data:", "vbscript:" and variants hidden with
 * case, whitespace, control/zero-width characters or HTML entities are all refused.
 */
export function safeUrl(u) {
  if (u == null) return "#";
  const s = String(u).trim();
  const probe = s
    .replace(/&#x([0-9a-f]+);?/gi, (_, x) => codePoint(parseInt(x, 16)))
    .replace(/&#(\d+);?/g, (_, d) => codePoint(Number(d)))
    .replace(/&colon;?/gi, ":")
    .replace(/&(?:tab|newline);?/gi, "")
    .replace(/[\s\p{Cc}\p{Cf}\p{Z}]/gu, "");
  const m = /^([a-z][a-z\d+.-]*):/i.exec(probe);
  if (!m) return s;
  return SAFE_SCHEMES.has(m[1].toLowerCase()) ? s : "#";
}

function isAttrs(x) {
  return x != null && typeof x === "object" && !Array.isArray(x) && !(typeof Node !== "undefined" && x instanceof Node);
}

function add(el, child) {
  if (child == null || child === false || child === true) return;
  if (Array.isArray(child)) {
    for (const c of child) add(el, c);
  } else if (typeof child === "object" && typeof Node !== "undefined" && child instanceof Node) {
    el.appendChild(child);
  } else {
    el.appendChild(document.createTextNode(String(child)));
  }
}

/**
 * h("a", {class: ["row", on && "on"], href, onClick, "aria-label": "…", style: {color: "red", "--p": "40%"}}, "text", node, [more])
 * - attrs may be omitted: h("p", "text")
 * - class: string or array (falsy entries dropped); style: object (custom properties allowed) or string
 * - on<Event>: listener (onClick -> "click"); ref: fn(el) called after creation
 * - html: trusted markup set as innerHTML (icons only, never data)
 * - aria-* / data-*: booleans become "true"/"false"; other attrs: true -> "", false/null -> omitted
 * - href/src/action/formaction/poster/data pass through safeUrl() (javascript:, data:, ... become "#")
 * - on* given as a string (onclick: "...") and srcdoc are dropped with a console warning
 * - value/checked/selected: set as properties after children are appended
 * - children: string | number | Node | array | null | false
 */
export function h(tag, attrs, ...children) {
  if (!isAttrs(attrs)) {
    if (attrs !== undefined) children.unshift(attrs);
    attrs = {};
  }
  const svg = SVG_TAGS.has(tag);
  const el = svg ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  const props = [];
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "ref" || k === "html") continue;
    if (k.startsWith("aria-") || k.startsWith("data-")) {
      if (v != null) el.setAttribute(k, String(v));
      continue;
    }
    if (v == null || v === false) continue;
    if (k === "class" || k === "className") {
      const c = Array.isArray(v) ? v.filter(Boolean).join(" ") : String(v);
      if (c) el.setAttribute("class", c);
    } else if (k === "style") {
      if (typeof v === "string") el.style.cssText = v;
      else {
        for (const [p, val] of Object.entries(v)) {
          if (val == null || val === false) continue;
          if (p.includes("-")) el.style.setProperty(p, String(val));
          else el.style[p] = val;
        }
      }
    } else if (/^on/i.test(k)) {
      if (typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
      else console.warn(`h(): ${k} must be a function; string handlers are ignored.`);
    } else if (DROP_ATTRS.has(k.toLowerCase())) {
      console.warn(`h(): ${k} is not allowed; ignored.`);
    } else if (k === "dataset" && typeof v === "object") {
      Object.assign(el.dataset, v);
    } else if (!svg && PROPS.has(k)) {
      props.push([k, v]);
    } else if (URL_ATTRS.has(k.toLowerCase())) {
      el.setAttribute(k, safeUrl(v));
    } else {
      el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  if (attrs.html != null) el.innerHTML = attrs.html;
  add(el, children);
  for (const [k, v] of props) el[k] = v;
  if (typeof attrs.ref === "function") attrs.ref(el);
  return el;
}

/** DocumentFragment from children (same rules as h). */
export function frag(...children) {
  const f = document.createDocumentFragment();
  add(f, children);
  return f;
}

/** Replace el's content with nodes (strings/arrays/null allowed). Returns el. */
export function mount(el, ...nodes) {
  const f = document.createDocumentFragment();
  add(f, nodes);
  el.replaceChildren(f);
  return el;
}

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

/** HTML-escape for template strings. */
export function esc(s) {
  return s == null ? "" : String(s).replace(/[&<>"']/g, (c) => ESC[c]);
}

/** querySelector / querySelectorAll shorthands. */
export const qs = (sel, root = document) => root.querySelector(sel);
export const qsa = (sel, root = document) => [...root.querySelectorAll(sel)];
