import test from "node:test";
import assert from "node:assert/strict";
import {
  instrumentRows, selectRows, readFilters, filtersQuery, countText, priceText, headlineReasons, recGroup,
} from "../views/top.js";

const syms = (rows) => rows.map((r) => r.s);
const F = (o = {}) => ({ c: "", v: "B", o: "rec", ...o });

// ---- instrumentRows ---------------------------------------------------------------------------

test("instrumentRows merges the top fields, ranks, dedupes and caches per latest", () => {
  const latest = {
    top: [
      { s: "B2", v: "B", sc: 70, rr: 2.5, hl: "x · risc/câștig 1:2,5", flags: ["earnings"] },
      { s: "B1", v: "B", sc: 90, rr: 1.8 },
      { s: "ONLYTOP", n: "Doar în top", v: "B", sc: 66, rr: 1.6 },
      { s: "B2", v: "B", sc: 1 }, // repeated symbol: the first rank wins
    ],
    instruments: [
      { s: "B1", n: "Unu", c: "stock_us", v: "B", sc: 90, sp: [1, 2] },
      { s: "B2", n: "Doi", c: "etf", v: "B", sc: 70, sp: [3, 4] },
      { s: "W1", n: "Trei", c: "crypto", v: "W", sc: 50 },
      { s: "B1", n: "Duplicat", c: "dup", v: "B" },
      null,
      { n: "fără simbol" },
    ],
  };
  const rows = instrumentRows(latest);
  assert.deepEqual(syms(rows), ["B1", "B2", "W1", "ONLYTOP"], "instrument order, top-only row appended, duplicates dropped");
  const [b1, b2, w1, onlyTop] = rows;
  assert.equal(b2._rank, 1);
  assert.equal(b1._rank, 2);
  assert.equal(onlyTop._rank, 3);
  assert.equal(w1._rank, undefined);
  assert.equal(w1, latest.instruments[2], "rows outside the top are the original objects");
  assert.equal(b2.rr, 2.5);
  assert.deepEqual(b2.flags, ["earnings"]);
  assert.deepEqual(b2.sp, [3, 4], "sparkline kept from the instrument row");
  assert.equal(b2.c, "etf");
  assert.equal(b1.n, "Unu", "the duplicate instrument row is ignored");
  assert.equal(instrumentRows(latest), rows, "cached per latest object");
  assert.notEqual(instrumentRows({ ...latest }), rows, "a new latest object is merged again");
  assert.deepEqual(instrumentRows(null), []);
  assert.deepEqual(instrumentRows({}), []);
});

// ---- selectRows ----------------------------------------------------------------------------------

const ROWS = [
  { s: "TOP2", c: "stock_us", v: "B", sc: 70, ch: 1.0, rr: 3.1, _rank: 2, tr: true, lq: true },
  { s: "TOP1", c: "stock_eu", v: "B", sc: 80, ch: -2.0, rr: 1.7, _rank: 1, tr: true, lq: true },
  { s: "B90", c: "stock_us", v: "B", sc: 90, ch: 4.0, tr: true, lq: true },
  { s: "B75", c: "etf", v: "B", sc: 75, ch: null, tr: true, lq: true },
  { s: "BIDX", c: "index", v: "B", sc: 95, ch: 0.5, tr: false, lq: true },
  { s: "BILLQ", c: "stock_ro", v: "B", sc: 92, ch: 0.1, tr: true, lq: false },
  { s: "S30", c: "stock_us", v: "S", sc: 30, ch: -1.0, tr: true, lq: true },
  { s: "S05", c: "stock_us", v: "S", sc: 5, ch: 2.0, tr: true, lq: true },
  { s: "SFX", c: "forex", v: "S", sc: 1, ch: 0.2, tr: false, lq: true },
  { s: "W50", c: "crypto", v: "W", sc: 50, ch: 0.3, tr: true, lq: true },
  { s: "N1", c: "crypto", v: "N", sc: null, ch: 1.5, tr: true, lq: true },
];

test("recGroup: top picks, then tradable and liquid, then context-only or illiquid", () => {
  const g = Object.fromEntries(ROWS.map((r) => [r.s, recGroup(r)]));
  assert.deepEqual([g.TOP1, g.TOP2, g.B90, g.B75, g.BIDX, g.BILLQ, g.SFX], [0, 0, 1, 1, 2, 2, 2]);
});

test("Recomandare, CUMPĂRĂ: top order first, then score; context-only and illiquid last", () => {
  assert.deepEqual(syms(selectRows(ROWS, F())), ["TOP1", "TOP2", "B90", "B75", "BIDX", "BILLQ"]);
});

test("Recomandare, VINDE: the lowest score (strongest sell) first", () => {
  assert.deepEqual(syms(selectRows(ROWS, F({ v: "S" }))), ["S05", "S30", "SFX"]);
});

test("Recomandare, Toate: FĂRĂ ANALIZĂ last within its group", () => {
  const out = syms(selectRows(ROWS, F({ v: "all" })));
  assert.deepEqual(out.slice(0, 2), ["TOP1", "TOP2"]);
  assert.deepEqual(out.slice(2, 8), ["B90", "B75", "W50", "S30", "S05", "N1"]);
  assert.deepEqual(out.slice(8), ["BIDX", "BILLQ", "SFX"]);
});

test("class filter", () => {
  assert.deepEqual(syms(selectRows(ROWS, F({ c: "stock_us" }))), ["TOP2", "B90"]);
  assert.deepEqual(syms(selectRows(ROWS, F({ c: "crypto", v: "all" }))), ["W50", "N1"]);
  assert.deepEqual(selectRows(ROWS, F({ c: "commodity" })), []);
});

test("Scor: high to low, missing scores last", () => {
  assert.deepEqual(syms(selectRows(ROWS, F({ v: "all", o: "score" }))),
    ["BIDX", "BILLQ", "B90", "TOP1", "B75", "TOP2", "W50", "S30", "S05", "SFX", "N1"]);
});

test("Variație azi: high to low, missing changes last", () => {
  assert.deepEqual(syms(selectRows(ROWS, F({ o: "chg" }))), ["B90", "TOP2", "BIDX", "BILLQ", "TOP1", "B75"]);
});

test("Risc/câștig: best ratio first, rows without one after, by rank then score", () => {
  assert.deepEqual(syms(selectRows(ROWS, F({ o: "rr" }))), ["TOP2", "TOP1", "BIDX", "BILLQ", "B90", "B75"]);
});

test("selectRows leaves its input untouched", () => {
  const copy = syms(ROWS);
  selectRows(ROWS, F({ v: "all", o: "score" }));
  assert.deepEqual(syms(ROWS), copy);
});

// ---- filters <-> URL -------------------------------------------------------------------------------

test("readFilters: valid values pass, anything else falls back to the defaults", () => {
  assert.deepEqual(readFilters(), { c: "", v: "B", o: "rec" });
  assert.deepEqual(readFilters({}), { c: "", v: "B", o: "rec" });
  assert.deepEqual(readFilters({ c: "stock_us", v: "S", o: "score" }), { c: "stock_us", v: "S", o: "score" });
  assert.deepEqual(readFilters({ c: "crypto", v: "all", o: "rr" }), { c: "crypto", v: "all", o: "rr" });
  assert.deepEqual(readFilters({ c: "nope", v: "X", o: "zzz" }), { c: "", v: "B", o: "rec" });
  assert.deepEqual(readFilters({ c: "__proto__", v: "b", o: "REC" }), { c: "", v: "B", o: "rec" }, "case-sensitive codes");
});

test("filtersQuery omits the defaults, so the default list is plain #/top", () => {
  assert.deepEqual(filtersQuery({ c: "", v: "B", o: "rec" }), { c: null, v: null, o: null });
  assert.deepEqual(filtersQuery({ c: "crypto", v: "all", o: "chg" }), { c: "crypto", v: "all", o: "chg" });
  assert.deepEqual(filtersQuery({ c: "", v: "W", o: "rec" }), { c: null, v: "W", o: null });
  assert.deepEqual(readFilters(filtersQuery({ c: "index", v: "S", o: "rr" })), { c: "index", v: "S", o: "rr" }, "round trip");
});

// ---- count line ----------------------------------------------------------------------------------

test("countText: Romanian plural rules for every verdict", () => {
  const de = { 0: "0", 1: "1", 2: "2", 19: "19", 20: "20 de", 21: "21 de", 100: "100 de", 101: "101", 119: "119",
    120: "120 de", 132: "132 de", 1000: "1.000 de", 1001: "1.001" };
  for (const [n, lead] of Object.entries(de)) {
    const k = Number(n);
    const one = k === 1;
    assert.equal(countText(k, "B", 1987), `${lead} ${one ? "oportunitate" : "oportunități"} din 1.987 analizate`, `B ${n}`);
    assert.equal(countText(k, "S", 1987), `${lead} ${one ? "semnal" : "semnale"} de vânzare din 1.987 analizate`, `S ${n}`);
    assert.equal(countText(k, "W", 1987), `${lead} ${one ? "instrument" : "instrumente"} în așteptare din 1.987 analizate`, `W ${n}`);
  }
});

test("countText: Toate, all analysed or not", () => {
  assert.equal(countText(39, "all", 39), "39 de instrumente analizate");
  assert.equal(countText(1, "all", 1), "1 instrument analizat");
  assert.equal(countText(40, "all", 39), "40 de instrumente, din care 39 analizate");
  assert.equal(countText(2043, "all", 1987), "2.043 de instrumente, din care 1.987 analizate");
  assert.equal(countText(2, "all", 1), "2 instrumente, din care 1 analizat");
  assert.equal(countText(0, "B", 1), "0 oportunități din 1 analizat");
});

// ---- price ----------------------------------------------------------------------------------------

test("priceText: class decimals, currency placed like format.money; indices and forex bare", () => {
  assert.equal(priceText({ l: 7297.1, c: "index", cur: "USD" }), "7.297,10");
  assert.equal(priceText({ l: 1.08734, c: "forex", cur: "USD" }), "1,0873");
  assert.equal(priceText({ l: 151.2, c: "forex", cur: "JPY" }), "151,20");
  assert.equal(priceText({ l: 36.5, c: "stock_ro", cur: "RON" }), "36,50 lei");
  assert.equal(priceText({ l: 138.4, c: "stock_us", cur: "USD" }), "$138,40");
  assert.equal(priceText({ l: 1225, c: "stock_eu", cur: "EUR" }), "1.225,00 €");
  assert.equal(priceText({ l: 2650, c: "stock_eu", cur: "GBp" }), "2.650,00 GBp");
  assert.equal(priceText({ l: 78, c: "stock_eu", cur: "CHF" }), "78,00 CHF");
  assert.equal(priceText({ l: 0.012345, c: "crypto", cur: "USD" }), "$0,01235");
  assert.equal(priceText({ l: 12, c: "etf" }), "12,00", "no currency known");
  assert.equal(priceText({ l: null, c: "stock_us", cur: "USD" }), "—");
  assert.equal(priceText(null), "—");
});

// ---- headline ---------------------------------------------------------------------------------------

test("headlineReasons drops the ratio part in either word order", () => {
  assert.equal(headlineReasons("Engulfing pe suport · trend în sus · risc/câștig 1:2,2"), "Engulfing pe suport · trend în sus");
  assert.equal(headlineReasons("Engulfing pe suport · trend în sus · câștig/risc 1:2,2"), "Engulfing pe suport · trend în sus");
  assert.equal(headlineReasons("Ieșire din triunghi · castig / risc 1:3"), "Ieșire din triunghi", "no diacritics, spaces");
  assert.equal(headlineReasons("Risc/câștig 1:2 · MACD în sus"), "MACD în sus", "anywhere in the line");
  assert.equal(headlineReasons("Doar un motiv"), "Doar un motiv");
  assert.equal(headlineReasons(null), "");
});
