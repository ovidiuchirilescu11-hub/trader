import test from "node:test";
import assert from "node:assert/strict";
import { safeUrl, h, esc } from "../lib/dom.js";

const ch = (n) => String.fromCharCode(n);
const TAB = ch(9);
const LF = ch(10);
const NUL = ch(0);
const NBSP = ch(0xa0);
const ZWSP = ch(0x200b);

test("safeUrl keeps fragments, relative URLs and the allowed schemes", () => {
  for (const u of ["#", "#/azi", "#/i/GC%3DF", "/login.html?next=%23%2Fazi", "views/top.js", "./a", "../b",
    "?q=1", "https://example.com/a?b=c#d", "HTTP://EXAMPLE.COM", "http://127.0.0.1:7862/", "mailto:a@b.ro",
    "tel:+40712345678", "path/to:thing", ""]) {
    assert.equal(safeUrl(u), u, u);
  }
  assert.equal(safeUrl("  #/top  "), "#/top", "trimmed");
});

test("safeUrl refuses script, data and other schemes, including obfuscated ones", () => {
  const bad = [
    "javascript:alert(1)", "JavaScript:alert(1)", "JAVASCRIPT:alert(1)", " javascript:alert(1)",
    `${TAB}javascript:alert(1)`, `java${TAB}script:alert(1)`, `java${LF}script:alert(1)`,
    `${NUL}javascript:alert(1)`, `java${NUL}script:alert(1)`, `${NBSP}javascript:alert(1)`,
    `java${ZWSP}script:alert(1)`, "javascript&colon;alert(1)", "javascript&#58;alert(1)",
    "javascript&#x3A;alert(1)", "&#106;avascript:alert(1)", "jav&#x09;ascript:alert(1)",
    "java&Tab;script:alert(1)", "data:text/html;base64,PHNjcmlwdD4=", "DATA:image/svg+xml,<svg/>",
    "vbscript:msgbox(1)", "ftp://example.com/f", "blob:https://example.com/uuid", "file:///C:/x",
  ];
  for (const u of bad) assert.equal(safeUrl(u), "#", JSON.stringify(u));
  assert.equal(safeUrl(null), "#");
  assert.equal(safeUrl(undefined), "#");
});

test("h() passes href, src, action and formaction through safeUrl", () => {
  const made = [];
  const fakeEl = (tag) => {
    const el = {
      tag, attrs: {}, children: [], style: { setProperty() {} }, dataset: {},
      setAttribute(k, v) { this.attrs[k] = v; },
      addEventListener() {},
      appendChild(c) { this.children.push(c); },
    };
    made.push(el);
    return el;
  };
  globalThis.document = {
    createElement: fakeEl,
    createElementNS: (_ns, tag) => fakeEl(tag),
    createTextNode: (t) => ({ text: t }),
  };
  try {
    assert.equal(h("a", { href: "javascript:alert(1)" }).attrs.href, "#");
    assert.equal(h("a", { href: "#/i/NVDA" }).attrs.href, "#/i/NVDA");
    assert.equal(h("a", { href: "https://finance.yahoo.com/quote/NVDA" }).attrs.href, "https://finance.yahoo.com/quote/NVDA");
    assert.equal(h("img", { src: "data:image/png;base64,AAAA" }).attrs.src, "#");
    assert.equal(h("form", { action: " javascript:void(0)" }).attrs.action, "#");
    assert.equal(h("button", { formaction: "vbscript:x" }).attrs.formaction, "#");
    assert.equal(h("use", { href: "#icon" }).attrs.href, "#icon");
    assert.equal(h("a", { title: "javascript:alert(1)" }).attrs.title, "javascript:alert(1)", "other attributes untouched");
    assert.equal(h("video", { poster: "javascript:alert(1)" }).attrs.poster, "#");
    assert.equal(h("video", { poster: "img/p.png" }).attrs.poster, "img/p.png");
    assert.equal(h("object", { data: "data:text/html,<script>alert(1)</script>" }).attrs.data, "#");
    // string handlers and srcdoc are dropped with a warning
    const warned = [];
    const orig = console.warn;
    console.warn = (...a) => warned.push(a.join(" "));
    let listened = 0;
    try {
      const el = h("button", { onclick: "alert(1)", onMouseOver: "x()", onClick: () => {} });
      assert.equal(el.attrs.onclick, undefined);
      assert.equal(el.attrs.onMouseOver, undefined);
      const ifr = h("iframe", { srcdoc: "<script>alert(1)</script>" });
      assert.equal(ifr.attrs.srcdoc, undefined);
      listened = warned.length;
    } finally {
      console.warn = orig;
    }
    assert.equal(listened, 3, warned.join("\n"));
  } finally {
    delete globalThis.document;
  }
});

test("esc escapes HTML", () => {
  assert.equal(esc(`<a href="x">'&'</a>`), "&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;");
  assert.equal(esc(null), "");
});
