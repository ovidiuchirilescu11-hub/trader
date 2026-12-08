import test from "node:test";
import assert from "node:assert/strict";
import { parse, href } from "../lib/router.js";
import { slug } from "../lib/api.js";
import { hrefQ } from "../lib/router.js";

test("parse routes", () => {
  assert.deepEqual(parse(""), { name: "azi", params: [], query: {} });
  assert.deepEqual(parse("#/i/NVDA?tf=W"), { name: "i", params: ["NVDA"], query: { tf: "W" } });
  assert.deepEqual(parse("#/i/GC%3DF"), { name: "i", params: ["GC=F"], query: {} });
});
test("href encodes", () => {
  assert.equal(href("i", "GC=F"), "#/i/GC%3DF");
});
test("slug mirrors python", () => {
  assert.equal(slug("^GSPC"), "IDX_GSPC");
  assert.equal(slug("EURUSD=X"), "EURUSD_X");
  assert.equal(slug("SAP.DE"), "SAP.DE");
});

// ---- extra coverage -------------------------------------------------------

test("parse tolerates odd input", () => {
  assert.deepEqual(parse("#/"), { name: "azi", params: [], query: {} });
  assert.deepEqual(parse("#"), { name: "azi", params: [], query: {} });
  assert.deepEqual(parse(undefined), { name: "azi", params: [], query: {} });
  assert.deepEqual(parse("#/top?c=stock_us&v=B&o=score"),
    { name: "top", params: [], query: { c: "stock_us", v: "B", o: "score" } });
  assert.deepEqual(parse("#/Invata/lumanari/"), { name: "invata", params: ["lumanari"], query: {} });
  assert.deepEqual(parse("#/i/GC=F"), { name: "i", params: ["GC=F"], query: {} }, "unencoded '=' still works");
  assert.deepEqual(parse("#/i/%E0%A4%A"), { name: "i", params: ["%E0%A4%A"], query: {} }, "bad escapes do not throw");
  assert.deepEqual(parse("#/cauta?q=aur%20fizic&flag"), { name: "cauta", params: [], query: { q: "aur fizic", flag: "" } });
  assert.deepEqual(parse("#/cauta?q=a+b"), { name: "cauta", params: [], query: { q: "a b" } });
  assert.deepEqual(parse("#/x?__proto__=1&constructor=2"), { name: "x", params: [], query: {} });
});

test("href and parse round-trip every symbol shape", () => {
  for (const s of ["^GSPC", "GC=F", "EURUSD=X", "BTC-USD", "SAP.DE", "4GLD.DE", "DX-Y.NYB", "BRK B"]) {
    assert.deepEqual(parse(href("i", s)).params, [s], s);
  }
  assert.equal(href("azi"), "#/azi");
  assert.equal(href("invata", "lumanari"), "#/invata/lumanari");
});

test("hrefQ builds a query string and skips empty values", () => {
  assert.equal(hrefQ("top", [], { c: "stock_us", v: "B", o: "score" }), "#/top?c=stock_us&v=B&o=score");
  assert.equal(hrefQ("i", ["GC=F"], { tf: "W" }), "#/i/GC%3DF?tf=W");
  assert.equal(hrefQ("top", [], { c: "", v: null, o: undefined }), "#/top");
  assert.equal(hrefQ("cauta", [], { q: "aur fizic & co" }), "#/cauta?q=aur%20fizic%20%26%20co");
  assert.equal(hrefQ("top"), "#/top");
  assert.deepEqual(parse(hrefQ("cauta", [], { q: "Ștefan = 1?" })).query, { q: "Ștefan = 1?" });
});

test("slug keeps other characters", () => {
  assert.equal(slug("GC=F"), "GC_F");
  assert.equal(slug("BTC-USD"), "BTC-USD");
  assert.equal(slug("DX-Y.NYB"), "DX-Y.NYB");
  assert.equal(slug("^STOXX50E"), "IDX_STOXX50E");
});
