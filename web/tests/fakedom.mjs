// A small stand-in for the browser DOM, for node tests only: enough for web/lib/dom.js (h, mount), the live status
// lines of web/lib/live.js and the live slots of the views. installFakeDom() puts `document` and `Node` on
// globalThis and returns restore(), which takes them away again (the test files may share one process).
//
// Selectors: one compound selector ("p", ".a.b", "#id", "[data-live]", "[data-live=\"NVDA\"]", "p.live-st"), optionally
// after ":scope > " (direct children only).
//
// <template> is there for web/lib/icons.js icon(): setting its innerHTML to ONE element ("<svg ...>...</svg>") puts that
// element, with its attributes and inner markup (.html), in .content; cloneNode() copies it. Nothing else is parsed.

export class FakeNode {
  constructor() {
    this.parentNode = null;
    this.childNodes = [];
  }

  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }

  get children() {
    return this.childNodes.filter((c) => c instanceof FakeElement);
  }

  get firstElementChild() {
    return this.children[0] ?? null;
  }

  appendChild(node) {
    this.append(node);
    return node;
  }

  append(...nodes) {
    const list = flatten(nodes);
    for (const n of list) adopt(this, n);
    this.childNodes.push(...list);
  }

  prepend(...nodes) {
    const list = flatten(nodes);
    for (const n of list) adopt(this, n);
    this.childNodes.unshift(...list);
  }

  replaceChildren(...nodes) {
    const list = flatten(nodes);
    for (const c of this.childNodes) c.parentNode = null;
    this.childNodes = [];
    this.append(...list);
  }

  after(...nodes) {
    const p = this.parentNode;
    if (!p) return;
    const list = flatten(nodes);
    for (const n of list) adopt(p, n);
    p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...list);
  }

  remove() {
    detach(this);
  }
}

export class FakeText extends FakeNode {
  constructor(text) {
    super();
    this.data = String(text);
  }

  get textContent() {
    return this.data;
  }
}

export class FakeFragment extends FakeNode {}

export class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.localName = String(tag).toLowerCase();
    this.tagName = this.localName.toUpperCase();
    this.attributes = new Map();
    this.dataset = {};
    this.listeners = [];
    this.style = { setProperty(k, v) { this[k] = v; } };
    this.html = null;
  }

  setAttribute(k, v) { this.attributes.set(k, String(v)); }

  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }

  removeAttribute(k) { this.attributes.delete(k); }

  hasAttribute(k) { return this.attributes.has(k); }

  // like the browser's: setting it replaces the children with one text (none for "")
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }

  set textContent(v) { this.replaceChildren(v == null || v === "" ? null : String(v)); }

  get className() { return this.getAttribute("class") ?? ""; }

  set className(v) { this.setAttribute("class", v); }

  get classes() { return this.className.split(/\s+/).filter(Boolean); }

  get hidden() { return this.hasAttribute("hidden"); }

  set hidden(v) {
    if (v) this.setAttribute("hidden", "");
    else this.removeAttribute("hidden");
  }

  get id() { return this.getAttribute("id") ?? ""; }

  set innerHTML(html) {
    this.replaceChildren();
    this.html = String(html);
  }

  // the few Element methods the views under test call: classList, focus (the last one focused is document.activeElement) and contains
  get classList() {
    const el = this;
    const set = (list) => el.setAttribute("class", list.join(" "));
    return {
      contains: (c) => el.classes.includes(c),
      add: (...cs) => set([...new Set([...el.classes, ...cs])]),
      remove: (...cs) => set(el.classes.filter((c) => !cs.includes(c))),
      toggle(c, force) {
        const on = force ?? !el.classes.includes(c);
        if (on) this.add(c);
        else this.remove(c);
        return on;
      },
    };
  }

  focus() {
    if (globalThis.document) globalThis.document.activeElement = this;
  }

  scrollIntoView(options) { this.scrolledTo = options ?? true; }

  contains(node) {
    for (let n = node; n; n = n.parentNode) if (n === this) return true;
    return false;
  }

  addEventListener(type, fn) { this.listeners.push([type, fn]); }

  removeEventListener(type, fn) { this.listeners = this.listeners.filter(([t, f]) => t !== type || f !== fn); }

  matches(selector) {
    return compile(selector)(this);
  }

  querySelectorAll(selector) {
    const scoped = /^:scope\s*>\s*/.exec(selector);
    const test = compile(scoped ? selector.slice(scoped[0].length) : selector);
    if (scoped) return this.children.filter(test);
    const out = [];
    const walk = (node) => {
      for (const c of node.children) {
        if (test(c)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  cloneNode(deep = false) {
    const copy = new FakeElement(this.localName);
    for (const [k, v] of this.attributes) copy.attributes.set(k, v);
    copy.html = this.html;
    if (deep) for (const c of this.childNodes) copy.append(c instanceof FakeElement ? c.cloneNode(true) : new FakeText(c.data));
    return copy;
  }
}

/** <template>: innerHTML takes ONE element (icons: an <svg ...>...</svg>) and puts it in .content. */
export class FakeTemplate extends FakeElement {
  constructor() {
    super("template");
    this.content = new FakeFragment();
  }

  set innerHTML(html) {
    const m = /^\s*<([a-z][a-z0-9]*)\b([^>]*)>([\s\S]*)<\/\1>\s*$/i.exec(String(html));
    const root = new FakeElement(m ? m[1] : "div");
    if (m) {
      for (const a of m[2].matchAll(/([\w:-]+)="([^"]*)"/g)) root.setAttribute(a[1], a[2]);
      root.html = m[3];
    }
    this.content.replaceChildren(root);
  }
}

function detach(n) {
  const p = n.parentNode;
  if (!p) return;
  const i = p.childNodes.indexOf(n);
  if (i >= 0) p.childNodes.splice(i, 1);
  n.parentNode = null;
}

function adopt(parent, n) {
  detach(n);
  n.parentNode = parent;
}

function flatten(nodes) {
  const out = [];
  for (const n of nodes) {
    if (n == null) continue;
    if (n instanceof FakeFragment) {
      out.push(...n.childNodes);
      for (const c of n.childNodes) c.parentNode = null;
      n.childNodes = [];
    } else {
      out.push(n instanceof FakeNode ? n : new FakeText(n));
    }
  }
  return out;
}

/** A compound selector -> element test: tag, #id, .class (several), [attr] and [attr="value"]. */
function compile(selector) {
  // an attribute value may hold dots and hashes ("[id=\"kb-a.b\"]"): cut the [...] parts out before looking for .class and #id
  const s = selector.trim();
  const bare = s.replace(/\[[^\]]*\]/g, "");
  const tag = /^[a-z][a-z0-9-]*/i.exec(bare)?.[0]?.toLowerCase() ?? null;
  const id = /#([\w-]+)/.exec(bare)?.[1] ?? null;
  const classes = [...bare.matchAll(/\.([\w-]+)/g)].map((m) => m[1]);
  const attrs = [...s.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)].map((m) => [m[1], m[2]]);
  return (el) => el instanceof FakeElement
    && (!tag || el.localName === tag)
    && (id === null || el.getAttribute("id") === id)
    && classes.every((c) => el.classes.includes(c))
    && attrs.every(([k, v]) => (v === undefined ? el.hasAttribute(k) : el.getAttribute(k) === v));
}

/** Put a fake `document` (and `Node`) on globalThis. -> {document, restore()} */
export function installFakeDom() {
  const had = { document: Object.hasOwn(globalThis, "document"), Node: Object.hasOwn(globalThis, "Node") };
  const prev = { document: globalThis.document, Node: globalThis.Node };
  const head = new FakeElement("head");
  const body = new FakeElement("body");
  const document = {
    head, body, visibilityState: "visible", activeElement: null,
    createElement: (tag) => (String(tag).toLowerCase() === "template" ? new FakeTemplate() : new FakeElement(tag)),
    createElementNS: (_ns, tag) => new FakeElement(tag),
    createTextNode: (text) => new FakeText(text),
    createDocumentFragment: () => new FakeFragment(),
    getElementById: (id) => [head, body].flatMap((root) => root.querySelectorAll(`[id="${id}"]`))[0] ?? null,
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.document = document;
  globalThis.Node = FakeNode;
  return {
    document,
    restore() {
      for (const k of ["document", "Node"]) {
        if (had[k]) globalThis[k] = prev[k];
        else delete globalThis[k];
      }
    },
  };
}
