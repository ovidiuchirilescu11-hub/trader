import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { search, normalizeQuery, ALIASES } from "../lib/search.js";

const syms = (rows) => rows.map((r) => r.s);

const ROWS = [
  { s: "ZZZ", n: "Nimic de găsit" },
  { s: "KSA", n: "Kasapi Imobiliare" },        // name substring "sap"
  { s: "XSAP", n: "Xetra Partners" },          // symbol substring "sap"
  { s: "ABC", n: "Big Sapphire Corp" },        // name word prefix "sap…"
  { s: "SAPR", n: "Sapiens International" },   // symbol prefix
  { s: "QSP", n: "Global SAP Partners" },      // exact word of the name
  { s: "SAP.DE", n: "SAP" },                   // exact base symbol (SAP + exchange suffix)
  { s: "SAP", n: "SAP SE ADR" },               // exact symbol
  { s: "SPG", n: "Simon Property Group" },     // must not match "s&p"
  { s: "GC=F", n: "Gold Futures", c: "commodity", tr: false },
  { s: "4GLD.DE", n: "Xetra-Gold (aur fizic)", c: "etf" },
  { s: "NDA.DE", n: "Aurubis", c: "stock_eu" },
  { s: "SI=F", n: "Silver Futures", c: "commodity", tr: false },
  { s: "CL=F", n: "Crude Oil WTI", c: "commodity", tr: false },
  { s: "BTC-USD", n: "BTC USD", c: "crypto" },
  { s: "ETH-USD", n: "ETH USD", c: "crypto" },
  { s: "DX-Y.NYB", n: "US Dollar Index", c: "index", tr: false },
  { s: "EURUSD=X", n: "EUR/USD", c: "forex", tr: false },
  { s: "EURRON=X", n: "EUR/RON", c: "forex", tr: false },
  { s: "^GSPC", n: "S&P 500", c: "index", tr: false },
  { s: "^NDX", n: "Nasdaq 100", c: "index", tr: false },
  { s: "^GDAXI", n: "DAX Performance Index", c: "index", tr: false },
  { s: "TLV.RO", n: "Banca Transilvania", c: "stock_ro" },
  { s: "SCM.RO", n: "Ștefan cel Mare Construcții", c: "stock_ro" },
  { s: "BRD.RO", n: "BRD - Groupe Société Générale", c: "stock_ro" },
  { s: "MCD", n: "McDonald's", c: "stock_us" },
];

test("ranking: exact symbol > exact name word > symbol prefix > word prefix > substring", () => {
  assert.deepEqual(syms(search(ROWS, "sap")), ["SAP", "SAP.DE", "QSP", "SAPR", "ABC", "XSAP", "KSA"]);
});

test("same tier: tradable before context-only, then the shorter symbol", () => {
  const rows = [
    { s: "AZ=F", n: "Zinc futures", tr: false },
    { s: "ZETC.L", n: "Zinc ETC", tr: true },
    { s: "ZN", n: "Zinc Corp" },
  ];
  assert.deepEqual(syms(search(rows, "zinc")), ["ZN", "ZETC.L", "AZ=F"], "all three: name starts with the word");
});

test("case and surrounding spaces do not matter", () => {
  assert.deepEqual(syms(search(ROWS, "  SaP ")), syms(search(ROWS, "sap")));
  assert.equal(search(ROWS, "TLV.RO")[0].s, "TLV.RO");
});

test("Romanian aliases put their instrument first", () => {
  assert.deepEqual(syms(search(ROWS, "aur")), ["GC=F", "4GLD.DE", "NDA.DE"], "alias > exact word > name prefix");
  assert.equal(search(ROWS, "argint")[0].s, "SI=F");
  assert.equal(search(ROWS, "petrol")[0].s, "CL=F");
  assert.equal(search(ROWS, "Bitcoin")[0].s, "BTC-USD");
  assert.equal(search(ROWS, "ethereum")[0].s, "ETH-USD");
  assert.equal(search(ROWS, "dolar")[0].s, "DX-Y.NYB");
  assert.deepEqual(syms(search(ROWS, "euro")).slice(0, 2), ["EURUSD=X", "EURRON=X"], "alias order kept");
  assert.equal(search(ROWS, "leu")[0].s, "EURRON=X");
  assert.equal(search(ROWS, "RON")[0].s, "EURRON=X");
  assert.equal(search(ROWS, "s&p")[0].s, "^GSPC");
  assert.equal(search(ROWS, "nasdaq")[0].s, "^NDX");
  assert.equal(search(ROWS, "dax")[0].s, "^GDAXI");
});

test("alias map covers the spec's words", () => {
  for (const k of ["aur", "argint", "petrol", "gaze", "bitcoin", "ethereum", "dolar", "euro", "leu", "ron", "s&p", "nasdaq", "dax"]) {
    assert.ok(Array.isArray(ALIASES[k]) && ALIASES[k].length, k);
  }
  assert.deepEqual(ALIASES.gaze, ["NG=F"]);
  for (const k of Object.keys(ALIASES)) assert.equal(normalizeQuery(k), k, `key "${k}" is a folded query`);
  assert.throws(() => { ALIASES.aur.push("X"); }, TypeError, "frozen");
});

test("alias whose instrument is missing is ignored", () => {
  assert.deepEqual(search(ROWS, "gaze"), [], "NG=F is not in the rows");
});

test("a typed prefix of an alias finds its instrument", () => {
  assert.ok(syms(search(ROWS, "bitc")).includes("BTC-USD"));
  assert.ok(syms(search(ROWS, "argi")).includes("SI=F"));
  assert.deepEqual(search(ROWS, "ar").map((r) => r.s).includes("SI=F"), false, "needs 3 letters");
});

test("'&' stays part of the query: s&p does not become sp", () => {
  const out = syms(search(ROWS, "s&p", { limit: Infinity }));
  assert.equal(out[0], "^GSPC");
  assert.ok(!out.includes("SPG"), "SPG only shares the letters");
});

test("names match without their punctuation", () => {
  assert.deepEqual(syms(search(ROWS, "mcdonalds")), ["MCD"]);
  assert.deepEqual(syms(search(ROWS, "McDonald's")), ["MCD"]);
  assert.deepEqual(syms(search(ROWS, "xetragold")), ["4GLD.DE"]);
});

test("diacritics-insensitive both ways", () => {
  assert.deepEqual(syms(search(ROWS, "stefan")), ["SCM.RO"], "stefan matches Ștefan");
  assert.deepEqual(syms(search(ROWS, "ȘTEFAN")), ["SCM.RO"]);
  assert.deepEqual(syms(search(ROWS, "ştefan")), ["SCM.RO"], "cedilla ş matches comma-below Ș");
  assert.deepEqual(syms(search(ROWS, "constructii")), ["SCM.RO"]);
  assert.deepEqual(syms(search(ROWS, "société")), ["BRD.RO"]);
  assert.deepEqual(syms(search(ROWS, "societe")), ["BRD.RO"]);
});

test("symbols without punctuation and index carets", () => {
  assert.equal(search(ROWS, "btcusd")[0].s, "BTC-USD");
  assert.equal(search(ROWS, "eurusd")[0].s, "EURUSD=X");
  assert.equal(search(ROWS, "gspc")[0].s, "^GSPC");
  assert.equal(search(ROWS, "^gspc")[0].s, "^GSPC");
  assert.equal(search(ROWS, "btc")[0].s, "BTC-USD", "base symbol before the dash");
});

test("multi-word queries match words in any order", () => {
  assert.deepEqual(syms(search(ROWS, "banca trans")), ["TLV.RO"]);
  assert.deepEqual(syms(search(ROWS, "transilvania banca")), ["TLV.RO"]);
});

test("empty or meaningless query -> no results", () => {
  assert.deepEqual(search(ROWS, ""), []);
  assert.deepEqual(search(ROWS, "   "), []);
  assert.deepEqual(search(ROWS, null), []);
  assert.deepEqual(search(ROWS, undefined), []);
  assert.deepEqual(search(ROWS, "."), [], "punctuation only");
  assert.deepEqual(search(ROWS, "&"), []);
  assert.deepEqual(search(null, "sap"), []);
  assert.deepEqual(search(ROWS, "qqqxyz"), []);
});

test("limit: 50 by default, configurable, Infinity for all", () => {
  const many = Array.from({ length: 80 }, (_, i) => ({ s: `A${String(i).padStart(3, "0")}`, n: `Alpha ${i}` }));
  assert.equal(search(many, "a").length, 50);
  assert.equal(search(many, "a", { limit: 5 }).length, 5);
  assert.equal(search(many, "a", { limit: Infinity }).length, 80);
  assert.deepEqual(syms(search(many, "a", { limit: 3 })), ["A000", "A001", "A002"], "same tier: alphabetical");
});

test("rows without a symbol are skipped; results are the original row objects", () => {
  const rows = [null, { n: "Fără simbol" }, { s: "", n: "Gol" }, { s: "NVDA", n: "Nvidia", v: "B" }];
  const out = search(rows, "nvidia");
  assert.equal(out.length, 1);
  assert.equal(out[0], rows[3]);
});

test("normalizeQuery folds", () => {
  assert.equal(normalizeQuery("  Țară  Mâine "), "tara maine");
  assert.equal(normalizeQuery(null), "");
});

// ---- the real universe (~2,060 instruments, as engine/trader/universe.py builds it) ----------

function loadUniverse() {
  const read = (f) => JSON.parse(readFileSync(new URL(`../../engine/trader/${f}`, import.meta.url), "utf8"));
  const seen = new Map();
  for (const i of [...read("universe_fallback.json"), ...read("universe_static.json")]) {
    if (!seen.has(i.symbol)) seen.set(i.symbol, i); // first wins, stocks before static
  }
  return [...seen.values()].map((i) => ({ s: i.symbol, n: i.name, c: i.cls, tr: i.tradable }));
}
const U = loadUniverse();
const first = (q, n = 1) => syms(search(U, q)).slice(0, n);
const rank = (q, s) => syms(search(U, q, { limit: Infinity })).indexOf(s);

test("universe: every alias target exists", () => {
  assert.ok(U.length > 2000, `universe has ${U.length} instruments`);
  const have = new Set(U.map((r) => r.s));
  for (const [k, targets] of Object.entries(ALIASES)) {
    for (const s of targets) assert.ok(have.has(s), `${k} -> ${s} is not in the universe`);
  }
});

test("universe: aliases, in their order", () => {
  for (const q of ["s&p", "sp500", "sp 500", "s&p500", "s&p 500"]) assert.deepEqual(first(q), ["^GSPC"], q);
  for (const q of ["euro dolar", "eur usd", "eur/usd"]) assert.deepEqual(first(q), ["EURUSD=X"], q);
  assert.deepEqual(first("euro", 2), ["EURUSD=X", "EURRON=X"]);
  assert.deepEqual(first("lei", 2), ["EURRON=X", "USDRON=X"]);
  assert.deepEqual(first("euro leu", 2), ["EURRON=X", "USDRON=X"]);
  assert.deepEqual(first("dolar leu"), ["USDRON=X"]);
  assert.deepEqual(first("google", 2), ["GOOGL", "GOOG"]);
  assert.deepEqual(first("facebook"), ["META"]);
  assert.deepEqual(first("gold"), ["GC=F"]);
  assert.deepEqual(first("silver"), ["SI=F"]);
  assert.deepEqual(first("oil", 2), ["CL=F", "BZ=F"]);
  assert.deepEqual(first("bt"), ["TLV.RO"]);
  assert.deepEqual(first("franc", 2), ["USDCHF=X", "EURCHF=X"]);
  assert.deepEqual(first("yen"), ["USDJPY=X"]);
  assert.deepEqual(first("lira"), ["USDTRY=X"]);
  assert.deepEqual(first("zloty"), ["EURPLN=X"], "USDPLN=X is not in the universe");
  assert.deepEqual(first("natural gas"), ["NG=F"]);
  assert.deepEqual(first("Natural  Gas"), ["NG=F"], "case and spacing folded");
  assert.deepEqual(first("ripple"), ["XRP-USD"]);
  assert.equal(rank("euro", "USDRON=X"), -1, "multi-word aliases are not prefix-matched");
});

test("universe: s&p returns S&P instruments only, not SP… symbols", () => {
  const out = search(U, "s&p", { limit: Infinity });
  assert.equal(out[0].s, "^GSPC");
  for (const r of out) assert.ok(normalizeQuery(r.n).includes("s&p"), `${r.s} (${r.n})`);
});

test("universe: an exact word of the name beats a symbol or word prefix", () => {
  assert.deepEqual(first("ing"), ["INGA.AS"], "ING Group before Ingredion (INGR)");
  assert.deepEqual(first("cac", 2), ["CAC.PA", "^FCHI"], "the two CAC 40 instruments");
  assert.equal(first("aur")[0], "GC=F");
  for (const etc of ["4GLD.DE", "SGLN.L", "PHAU.L"]) {
    assert.ok(rank("aur", etc) < rank("aur", "NDA.DE"), `${etc} before Aurubis`);
  }
  assert.equal(first("petrol")[0], "CL=F");
  for (const etc of ["BRNT.L", "CRUD.L"]) {
    for (const co of ["MPC", "OXY"]) assert.ok(rank("petrol", etc) < rank("petrol", co), `${etc} before ${co}`);
  }
});

test("universe: names without punctuation", () => {
  assert.deepEqual(first("mcdonalds"), ["MCD"]);
  assert.deepEqual(first("cocacola"), ["KO"]);
});
