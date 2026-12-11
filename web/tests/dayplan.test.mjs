// Planul zilei (web/lib/dayplan.js, the card at the top of Azi): the words of a plan item, the Romanian number forms, the
// times in Bucharest, the states of the card (items, no items, no plan today, loading, not available), that nothing from
// the API is ever put in as HTML, and that Azi puts the card first.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import {
  dayPlanCard, itemLines, isStock, volumeText, timesText, paperText, newestPaper, rowParts, expectedAt, waitingText,
  planPhase, closedText, riskTotalText, missingSessions, refetchAt, watchDayPlan,
  NO_SETUP, UNAVAILABLE, RULES, RULES_TEXT, HOW_STEPS, DAY_RULE_TEXT, XTB_ORDER_WORDS, XTB_LIMIT_WORDS, SESSION_ENDED,
} from "../lib/dayplan.js";
import { arrange, refreshAzi } from "../views/azi.js";

const NOW = Date.parse("2026-12-10T08:00:00Z"); // Thursday 10 December 2026, 10:00 in Bucharest (UTC+2)
const MORNING = Date.parse("2026-12-10T07:00:00Z"); // 09:00 in Bucharest: the plans are not there yet
const iso = (ms) => new Date(ms).toISOString();

const EURUSD = {
  s: "EURUSD=X", xtb: "EURUSD", dir: "buy", order: "Buy Stop", entry: 1.0612, stop: 1.0588, target: 1.066,
  volume: 0.04, risk_eur: 9.2, gain_eur: 18.4, margin_eur: 131.2, stats: { n: 64, win: 0.406, avg_r: 0.18, pf: 1.31 },
};
const DE40 = {
  s: "^GDAXI", xtb: "DE40", dir: "sell", order: "Sell Stop", entry: 24350.5, stop: 24410, target: 24230,
  volume: 0.2, risk_eur: 10, gain_eur: 19.8, stats: { n: 101, win: 0.52, avg_r: 0.12, pf: null },
};
const SAP = {
  s: "SAP.DE", xtb: "SAP.DE", dir: "buy", order: "Buy Stop", entry: 187.5, stop: 184.2, target: 193.8,
  volume: 7, risk_eur: 23.1, gain_eur: 44.1, margin_eur: 262.4, stats: { n: 35, win: 0.571, avg_r: 0.2, pf: 1.5 },
};
const PAPER = { days: 7, since: "2026-12-01", trades: 9, wins: 4, eur: 34.2, avg_r: 0.31 };
const plan = (session, over = {}) => ({
  date: "2026-12-10", session,
  made_at: session === "eu" ? "2026-12-10T07:45:11Z" : "2026-12-10T14:12:40Z",
  entries_until: session === "eu" ? "2026-12-10T12:00:00Z" : "2026-12-10T17:00:00Z", // 14:00 / 19:00 in Bucharest
  close_by: session === "eu" ? "2026-12-10T16:15:00Z" : "2026-12-10T20:45:00Z", //       18:15 / 22:45
  items: [], skipped: [], paper: null, ...over,
});
const row = (i, status, eur) => ({ date: `2026-12-${String(9 - Math.floor(i / 2)).padStart(2, "0")}`, session: "eu", s: `S${i}`, xtb: `NAME${i}`, status, eur, r: eur / 9 });
const RECENT = [
  { ...row(0, "TP", 18.4), xtb: "EURUSD" }, row(1, "SL", -9.2), row(2, "închis la final", 3.7), row(3, "oprit — regula zilei", 0),
  row(4, "TP", 17), row(5, "SL", -9), row(6, "TP", 20),
];
const DATA = {
  eu: plan("eu", {
    items: [EURUSD, DE40, SAP], paper: PAPER,
    skipped: [
      { s: "^STOXX50E", xtb: "EU50", why: "fără avantaj măsurat pentru cumpărare: 40 de cazuri în istoric, +0,05R în medie după costuri (minim +0,10R)" },
      { s: "AIR.PA", xtb: "AIR.FR", why: "prea puține cazuri în istoric pentru vânzare: 12 (minim 30)" },
    ],
  }),
  us: plan("us", { skipped: [{ s: "^GSPC", xtb: "US500", why: "fără tendință clară: prețul e chiar pe media de 20 de zile" }], paper: { ...PAPER, trades: 3 } }),
  recent: RECENT,
};

/** Runs `fn(dom)` with the fake DOM installed. */
function withDom(fn) {
  const dom = installFakeDom();
  try {
    return fn(dom);
  } finally {
    dom.restore();
  }
}
const texts = (root, selector) => root.querySelectorAll(selector).map((el) => el.textContent);
const count = (root, ...selectors) => selectors.reduce((n, selector) => n + root.querySelectorAll(selector).length, 0);
const rowsOf = (root) => root.querySelector(".dp-recent").querySelectorAll("li");
const everything = (root) => [root, ...root.querySelectorAll("*")];
const fire = (el, type) => el.listeners.filter(([t]) => t === type).forEach(([, fn]) => fn());

// ---- the words of one item ---------------------------------------------------------------------------------

test("a buy item: name, verb and level, the order, the size and the history, in Romanian number form", () => {
  const t = itemLines(EURUSD);
  assert.equal(t.main, "EURUSD · CUMPĂRĂ peste 1,0612");
  assert.equal(t.order, "Ordin: Buy Stop la 1,0612 · SL 1,0588 · TP 1,0660");
  assert.equal(t.size, "Volum 0,04 loturi · risc ≈ 9 € · câștig posibil ≈ 18 € · marjă ≈ 131 €");
  assert.equal(t.history, "Istoric 2 ani: 64 de cazuri, 41% câștigătoare, +0,18R în medie după costuri");
  assert.deepEqual([t.name, t.verb, t.way, t.price, t.tone], ["EURUSD", "CUMPĂRĂ", "peste", "1,0612", "up"]);
});

test("a sell item says VINDE sub the level, with the Sell Stop order", () => {
  const t = itemLines(DE40);
  assert.equal(t.main, "DE40 · VINDE sub 24.350,5");
  assert.equal(t.order, "Ordin: Sell Stop la 24.350,5 · SL 24.410,0 · TP 24.230,0");
  assert.equal(t.size, "Volum 0,20 loturi · risc ≈ 10 € · câștig posibil ≈ 20 €");
  assert.equal(t.history, "Istoric 2 ani: 101 cazuri, 52% câștigătoare, +0,12R în medie după costuri");
  assert.equal(t.tone, "down");
  assert.ok(itemLines({ ...DE40, order: undefined }).order.startsWith("Ordin: Sell Stop la "), "the order name follows the direction when the plan has none");
});

test("stocks are counted in shares, everything else in lots (the names of every instrument of the engine's table)", () => {
  assert.equal(itemLines(SAP).size, "Volum 7 acțiuni · risc ≈ 23 € · câștig posibil ≈ 44 € · marjă ≈ 262 €");
  assert.equal(volumeText({ ...SAP, volume: 1 }), "1 acțiune");
  assert.equal(volumeText({ ...SAP, volume: 25 }), "25 de acțiuni");
  assert.equal(volumeText({ ...SAP, volume: 120 }), "120 de acțiuni");
  assert.equal(volumeText({ ...SAP, volume: 1200 }), "1.200 de acțiuni");
  assert.equal(volumeText({ ...EURUSD, volume: 1 }), "1,00 lot");
  assert.equal(volumeText({ ...EURUSD, volume: 1.5 }), "1,50 loturi");
  assert.equal(volumeText({ ...EURUSD, volume: 0.01 }), "0,01 loturi");
  // dayplan.py INSTRUMENTS, by XTB name
  const lots = ["DE40", "EU50", "UK100", "EURUSD", "GBPUSD", "AUDUSD", "USDJPY", "BITCOIN", "ETHEREUM", "US500", "US100"];
  const shares = ["SAP.DE", "SIE.DE", "ALV.DE", "DTE.DE", "AIR.FR", "MC.FR", "TTE.FR", "ASML.NL", "SAN.ES", "ENEL.IT",
    ...["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "NFLX", "AVGO", "JPM", "PLTR"].map((s) => `${s}.US`)];
  for (const xtb of lots) assert.equal(isStock({ xtb }), false, xtb);
  for (const xtb of shares) assert.equal(isStock({ xtb }), true, xtb);
  assert.equal(isStock({}), false);
  assert.equal(isStock(null), false);
});

test("prices keep the decimals of their instrument: pip for forex, 1 for indices and crypto, 2 for stocks, never fewer than the data", () => {
  const price = (s, entry, xtb = s) => itemLines({ ...EURUSD, s, xtb, entry, stop: 1, target: 2 }).price;
  assert.equal(price("EURUSD=X", 1.0612), "1,0612");
  assert.equal(price("EURUSD=X", 1.061), "1,0610", "trailing zeros are not lost");
  assert.equal(price("USDJPY=X", 156.12), "156,12");
  assert.equal(price("USDJPY=X", 156), "156,00");
  assert.equal(price("^GSPC", 6012.5), "6.012,5");
  assert.equal(price("^NDX", 21000), "21.000,0");
  assert.equal(price("BTC-USD", 98250.5), "98.250,5");
  assert.equal(price("AAPL", 187.5, "AAPL.US"), "187,50");
  assert.equal(price("ASML.AS", 1180, "ASML.NL"), "1.180,00");
  assert.equal(price("EURUSD=X", 1.06125), "1,06125", "a plan with more digits than the table shows them all");
  assert.equal(price("NEWTHING", 12.3456), "12,3456");
});

test("the percentages, R and euros: decimal comma, plus sign for gains, U+2212 for losses", () => {
  const history = (stats) => itemLines({ ...EURUSD, stats }).history;
  assert.equal(history({ n: 30, win: 0.5, avg_r: 0.1 }), "Istoric 2 ani: 30 de cazuri, 50% câștigătoare, +0,10R în medie după costuri");
  assert.equal(history({ n: 1, win: 1, avg_r: 1.234 }), "Istoric 2 ani: 1 caz, 100% câștigătoare, +1,23R în medie după costuri");
  assert.equal(history({ n: 2000, win: 0.3333, avg_r: -0.05 }), "Istoric 2 ani: 2.000 de cazuri, 33% câștigătoare, −0,05R în medie după costuri");
  assert.equal(history({ n: 64, win: 0.5, avg_r: 0.004 }), "Istoric 2 ani: 64 de cazuri, 50% câștigătoare, 0,00R în medie după costuri");
  assert.equal(history(undefined), null);
  assert.equal(history({ n: 64, win: 0.5 }), null, "without every figure the line is left out");
  const size = (over) => itemLines({ ...EURUSD, margin_eur: undefined, ...over }).size;
  assert.equal(size({ risk_eur: 9.5, gain_eur: 1234.4 }), "Volum 0,04 loturi · risc ≈ 10 € · câștig posibil ≈ 1.234 €");
  assert.equal(size({ risk_eur: undefined, gain_eur: undefined }), "Volum 0,04 loturi");
  assert.equal(size({ margin_eur: 1234.5 }), "Volum 0,04 loturi · risc ≈ 9 € · câștig posibil ≈ 18 € · marjă ≈ 1.235 €");
  assert.equal(size({ margin_eur: "131" }), "Volum 0,04 loturi · risc ≈ 9 € · câștig posibil ≈ 18 €", "a margin that is no number is left out");
});

test("an item that cannot be shown right gives no lines", () => {
  for (const bad of [
    null, "x", [], {}, { ...EURUSD, dir: "hold" }, { ...EURUSD, dir: undefined }, { ...EURUSD, entry: "1,0612" },
    { ...EURUSD, stop: NaN }, { ...EURUSD, target: Infinity }, { ...EURUSD, volume: 0 }, { ...EURUSD, volume: "0.04" },
    { ...EURUSD, xtb: "", s: undefined }, { ...EURUSD, xtb: undefined, s: undefined },
  ]) assert.equal(itemLines(bad), null, JSON.stringify(bad));
});

test("the times are Bucharest time, summer and winter", () => {
  assert.equal(timesText(plan("eu")), "Anulează ordinele neactivate la 14:00 · Închide tot la 18:15");
  assert.equal(timesText(plan("us")), "Anulează ordinele neactivate la 19:00 · Închide tot la 22:45");
  // 13:00 and 17:15 in Berlin in July: UTC+2 -> 11:00 and 15:15 UTC, and Bucharest is UTC+3
  assert.equal(timesText({ entries_until: "2026-07-09T11:00:00Z", close_by: "2026-07-09T15:15:00Z" }), "Anulează ordinele neactivate la 14:00 · Închide tot la 18:15");
  assert.equal(timesText({ entries_until: "2026-12-10T12:00:00Z" }), null);
  assert.equal(timesText({ entries_until: "nope", close_by: "2026-12-10T16:15:00Z" }), null);
  assert.equal(timesText(null), null);
});

// ---- the paper score ---------------------------------------------------------------------------------------------

test("the paper score line, in Romanian", () => {
  assert.equal(paperText(PAPER), "Pe hârtie, în ultimele 7 zile de bursă (de la 1 dec): 9 tranzacții, 4 câștigătoare, +34 €");
  assert.equal(paperText({ days: 20, since: "2026-11-12", trades: 1, wins: 1, eur: 18.4 }), "Pe hârtie, în ultimele 20 de zile de bursă (de la 12 nov): 1 tranzacție, 1 câștigătoare, +18 €");
  assert.equal(paperText({ days: 20, since: "2026-11-12", trades: 25, wins: 21, eur: -61.5 }), "Pe hârtie, în ultimele 20 de zile de bursă (de la 12 nov): 25 de tranzacții, 21 de câștigătoare, −62 €");
  assert.equal(paperText({ days: 3, since: "2026-12-07", trades: 3, wins: 0, eur: 0 }), "Pe hârtie, în ultimele 3 zile de bursă (de la 7 dec): 3 tranzacții, 0 câștigătoare, 0 €");
  assert.equal(paperText({ days: 20, since: "2026-11-12", trades: 0, wins: 0, eur: 0, avg_r: null }), "Pe hârtie, în ultimele 20 de zile de bursă (de la 12 nov): încă nicio tranzacție încheiată.");
  assert.equal(paperText({ days: 5, since: "2026-12-03", trades: 2, wins: 1, eur: 1234.5 }), "Pe hârtie, în ultimele 5 zile de bursă (de la 3 dec): 2 tranzacții, 1 câștigătoare, +1.235 €");
  assert.equal(paperText({ days: 1, since: "2026-12-09", trades: 1, wins: 0, eur: -8 }), "Pe hârtie, în ultima zi de bursă (de la 9 dec): 1 tranzacție, 0 câștigătoare, −8 €");
  assert.equal(paperText({ days: 0, since: null, trades: 0, wins: 0, eur: 0, avg_r: null }), "Pe hârtie: încă nicio tranzacție încheiată.", "no day covered yet: no span");
  assert.equal(paperText({ days: 20, trades: 2, wins: 1, eur: 5 }), "Pe hârtie, în ultimele 20 de zile de bursă: 2 tranzacții, 1 câștigătoare, +5 €", "a plan stored before `since` existed");
  assert.equal(paperText({ days: 4, since: "not a date", trades: 0 }), "Pe hârtie, în ultimele 4 zile de bursă: încă nicio tranzacție încheiată.");
  assert.equal(paperText(null), null);
  assert.equal(paperText({}), null);
  assert.equal(paperText([]), null);
});

test("the paper summary comes from the newest of the two plans that has one", () => {
  const eu = plan("eu", { paper: { ...PAPER, trades: 1 } });
  const us = plan("us", { paper: { ...PAPER, trades: 2 } });
  assert.equal(newestPaper({ eu, us }).trades, 2, "the US plan is made later in the day");
  assert.equal(newestPaper({ eu: { ...eu, made_at: "2026-12-11T07:45:00Z" }, us }).trades, 1, "by made_at, not by session");
  assert.equal(newestPaper({ eu, us: { ...us, paper: null } }).trades, 1, "a newer plan without a summary does not hide an older one");
  assert.equal(newestPaper({ eu: { ...eu, made_at: undefined }, us: { ...us, made_at: undefined } }).trades, 2, "a tie goes to the later session");
  assert.equal(newestPaper({ eu: null, us }).trades, 2);
  assert.equal(newestPaper({ eu: plan("eu"), us: plan("us") }), null);
  assert.equal(newestPaper(null), null);
});

test("a recent result: date, name, status and signed euros", () => {
  const text = (r) => { const p = rowParts(r); return p.prefix + p.amount; };
  assert.equal(text({ date: "2026-12-10", xtb: "EURUSD", status: "TP", eur: 18.4 }), "10 dec · EURUSD · TP · +18 €");
  assert.equal(text({ date: "2026-11-09", s: "AAPL", status: "SL", eur: -9.2 }), "9 nov · AAPL · SL · −9 €");
  assert.equal(text({ date: "2026-12-01", xtb: "DE40", status: "oprit — regula zilei", eur: 0 }), "1 dec · DE40 · oprit — regula zilei · 0 €");
  assert.deepEqual([18, -9, 0].map((eur) => rowParts({ date: "2026-12-10", xtb: "X", status: "TP", eur }).tone), ["up", "down", null]);
});

// ---- when a missing plan appears ---------------------------------------------------------------------------------------

test("the plan times are the job's start in Berlin and New York turned into Bucharest time, daylight saving included", () => {
  const at = (key, day) => iso(expectedAt(key, Date.parse(day)));
  // winter: Berlin 08:37 = 07:37 UTC, New York 09:07 = 14:07 UTC, plus the few minutes the job needs
  assert.equal(at("eu", "2026-12-10T07:00:00Z"), "2026-12-10T07:45:00.000Z");
  assert.equal(at("us", "2026-12-10T07:00:00Z"), "2026-12-10T14:15:00.000Z");
  // summer: both are an hour earlier in UTC
  assert.equal(at("eu", "2026-07-09T06:00:00Z"), "2026-07-09T06:45:00.000Z");
  assert.equal(at("us", "2026-07-09T06:00:00Z"), "2026-07-09T13:15:00.000Z");
  // the weeks when New York is on summer time and Europe is not (March and late October): Bucharest is 6 hours ahead
  assert.equal(at("eu", "2026-03-10T07:00:00Z"), "2026-03-10T07:45:00.000Z");
  assert.equal(at("us", "2026-03-10T07:00:00Z"), "2026-03-10T13:15:00.000Z");
  assert.equal(at("us", "2026-10-27T07:00:00Z"), "2026-10-27T13:15:00.000Z");
  // the Bucharest calendar day decides: 00:30 on Friday there is still Thursday 22:30 UTC
  assert.equal(at("eu", "2026-12-10T22:30:00Z"), "2026-12-11T07:45:00.000Z");
});

test("no plan yet: 'Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15.' in every season", () => {
  const both = (day) => waitingText(["eu", "us"], Date.parse(day));
  assert.equal(both("2026-12-10T07:00:00Z"), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15.");
  assert.equal(both("2026-07-09T06:00:00Z"), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15.");
  assert.equal(both("2026-03-10T07:00:00Z"), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 15:15.");
  assert.equal(both("2026-10-27T07:00:00Z"), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 15:15.");
  assert.equal(waitingText(["us"], MORNING), "Planul pentru SUA apare pe la 16:15.");
  assert.equal(waitingText(["eu"], MORNING), "Planul pentru Europa apare pe la 09:45.");
});

test("a plan missing at its market's open did not come today (no orders without a plan); none at the weekend", () => {
  // 09:30 and 09:50 are before the 10:00 Xetra open; 12:00 and 20:00 in Bucharest are after the opens
  assert.equal(waitingText(["eu", "us"], Date.parse("2026-12-10T07:30:00Z")), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15.", "09:30: not late yet");
  assert.equal(waitingText(["eu", "us"], Date.parse("2026-12-10T07:50:00Z")), "Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15.", "09:50: within the grace");
  assert.equal(waitingText(["eu", "us"], Date.parse("2026-12-10T10:00:00Z")), "Planul pentru Europa nu a venit azi, cel pentru SUA apare pe la 16:15. Fără plan, nu pune ordine.");
  assert.equal(waitingText(["eu"], Date.parse("2026-12-10T10:00:00Z")), "Planul pentru Europa nu a venit azi. Fără plan, nu pune ordine.");
  assert.equal(waitingText(["eu", "us"], Date.parse("2026-12-10T18:00:00Z")), "Planurile de azi nu au venit. Fără plan, nu pune ordine.");
  assert.equal(waitingText(["us"], Date.parse("2026-12-10T18:00:00Z")), "Planul pentru SUA nu a venit azi. Fără plan, nu pune ordine.");
  assert.equal(waitingText(["us"], Date.parse("2026-12-10T14:25:00Z")), "Planul pentru SUA apare pe la 16:15.", "16:25: not open yet, within the grace");
  assert.equal(waitingText(["us"], Date.parse("2026-12-10T14:31:00Z")), "Planul pentru SUA nu a venit azi. Fără plan, nu pune ordine.", "16:31: New York is open");
  for (const day of ["2026-12-12T09:00:00Z", "2026-12-13T09:00:00Z", "2026-12-12T22:30:00Z"]) {
    assert.equal(waitingText(["eu", "us"], Date.parse(day)), "Azi e weekend și nu se face plan. Următorul plan apare luni, pe la 09:45.", day);
  }
  // Friday 23:30 UTC is already Saturday in Bucharest
  assert.equal(waitingText(["eu", "us"], Date.parse("2026-12-11T22:30:00Z")), "Azi e weekend și nu se face plan. Următorul plan apare luni, pe la 09:45.");
});

// ---- the card ----------------------------------------------------------------------------------------------------------------

test("the card with plans: title, one block per session, the items, times, skipped, rules, score and steps", () => withDom(() => {
  const el = dayPlanCard(DATA, { now: NOW, open: new Set() });
  assert.equal(el.localName, "section");
  assert.ok(el.classes.includes("card"));
  const title = el.querySelector(".card-title");
  assert.equal(title.textContent, "Planul zilei · joi 10 dec");
  assert.equal(title.localName, "h3", "a card() title: Azi makes it an h2 (h2Title), the session names stay h3 under it");
  assert.deepEqual(texts(el, ".dp-session-title"), ["Europa", "SUA"]);
  assert.ok(el.querySelectorAll(".dp-session-title").every((t) => t.localName === "h3"));

  // Europa: three items in the plan's order
  const items = el.querySelectorAll(".dp-item");
  assert.equal(items.length, 3);
  assert.deepEqual(items.map((i) => i.querySelector(".dp-main").textContent), [
    "EURUSD · CUMPĂRĂ peste 1,0612", "DE40 · VINDE sub 24.350,5", "SAP.DE · CUMPĂRĂ peste 187,50",
  ]);
  assert.deepEqual(texts(items[0], ".dp-line"), [
    "Ordin: Buy Stop la 1,0612 · SL 1,0588 · TP 1,0660",
    "Volum 0,04 loturi · risc ≈ 9 € · câștig posibil ≈ 18 € · marjă ≈ 131 €",
    "Istoric 2 ani: 64 de cazuri, 41% câștigătoare, +0,18R în medie după costuri",
  ]);
  assert.deepEqual(texts(items[1], ".dp-line").slice(0, 2), [
    "Ordin: Sell Stop la 24.350,5 · SL 24.410,0 · TP 24.230,0", "Volum 0,20 loturi · risc ≈ 10 € · câștig posibil ≈ 20 €",
  ]);
  assert.equal(texts(items[2], ".dp-line")[1], "Volum 7 acțiuni · risc ≈ 23 € · câștig posibil ≈ 44 € · marjă ≈ 262 €");
  assert.equal(items[0].querySelector(".dp-dir").textContent, "CUMPĂRĂ");
  assert.ok(items[0].querySelector(".dp-dir").classes.includes("up"));
  assert.ok(items[1].querySelector(".dp-dir").classes.includes("down"));
  // the times of the session with items; the one without has none
  assert.deepEqual(texts(el, ".dp-times"), ["Anulează ordinele neactivate la 14:00 · Închide tot la 18:15"]);
  assert.deepEqual(texts(el, ".dp-risk"), ["Dacă se activează toate: risc total ≈ 42 €"], "9 + 10 + 23 EUR if all three fill");
  // SUA: nothing today
  assert.deepEqual(texts(el, ".dp-note"), [NO_SETUP]);
  assert.equal(NO_SETUP, "Azi nu: niciun setup cu avantaj măsurat. Nu tranzacționa doar ca să tranzacționezi.");

  // what was left out, per session, then the steps
  const details = el.querySelectorAll("details");
  assert.deepEqual(details.map((d) => d.querySelector("summary").textContent), [
    "De ce lipsesc altele (2)", "De ce lipsesc altele (1)", "Cum pui ordinul în XTB",
  ]);
  assert.deepEqual(texts(details[0], "li"), [
    "EU50 — fără avantaj măsurat pentru cumpărare: 40 de cazuri în istoric, +0,05R în medie după costuri (minim +0,10R)",
    "AIR.FR — prea puține cazuri în istoric pentru vânzare: 12 (minim 30)",
  ]);
  assert.deepEqual(texts(details[1], "li"), ["US500 — fără tendință clară: prețul e chiar pe media de 20 de zile"]);
  assert.deepEqual(details.map((d) => d.querySelector("summary").getAttribute("data-key")), ["dp-skip-eu", "dp-skip-us", "dp-how"]);
  assert.ok(details.every((d) => !d.hasAttribute("open")), "closed until the owner opens them");
  assert.deepEqual(texts(details[2], "li"), [
    "Caută instrumentul (numele din plan) și deschide un ordin nou în așteptare (pending).",
    "Pune prețul de intrare din plan și volumul din plan. XTB trebuie să arate Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE).",
    "Activează Stop Loss și Take Profit și scrie valorile din plan. Verifică că pierderea arătată la SL e cam 10 €; dacă e mai mare, micșorează volumul.",
    "Pune expirarea la ora de anulare din plan.",
    "Dacă XTB arată Buy Limit sau Sell Limit, prețul a trecut deja de nivel: nu pune ordinul.",
  ]);
  assert.equal(details[2].querySelector("ol").localName, "ol");
  assert.deepEqual(HOW_STEPS.length, 5);

  // the rules, exactly
  assert.equal(el.querySelector(".dp-rules").textContent,
    "Regulile tale: risc de cel mult 10 € pe tranzacție · închizi tot înainte de ora de final · primele 2–4 săptămâni doar în contul demo. După 2 pierderi sau −20 € azi, anulează ordinele rămase și nu mai pune planul SUA. Statistica e din trecut și nu garantează nimic.");
  assert.equal(el.querySelector(".dp-rules").getAttribute("role"), "note");
  assert.equal(RULES + RULES_TEXT, el.querySelector(".dp-rules").textContent);

  // the score: from the newer plan (SUA, 3 trades), then the 5 newest results of 7
  assert.equal(el.querySelector(".dp-score").textContent, "Pe hârtie, în ultimele 7 zile de bursă (de la 1 dec): 3 tranzacții, 4 câștigătoare, +34 €");
  assert.deepEqual(rowsOf(el).map((li) => li.textContent), [
    "9 dec · EURUSD · TP · +18 €", "9 dec · NAME1 · SL · −9 €", "8 dec · NAME2 · închis la final · +4 €",
    "8 dec · NAME3 · oprit — regula zilei · 0 €", "7 dec · NAME4 · TP · +17 €",
  ]);
  assert.deepEqual(rowsOf(el).map((li) => li.querySelector("span").classes.join("")), ["up", "down", "up", "", "up"]);
}));

test("the paper score uses the newest plan even when it is not today's", () => withDom(() => {
  const data = { eu: plan("eu", { date: "2026-12-09", paper: PAPER }), us: null, recent: [] };
  const el = dayPlanCard(data, { now: MORNING, open: new Set() });
  assert.equal(el.querySelector(".dp-score").textContent, "Pe hârtie, în ultimele 7 zile de bursă (de la 1 dec): 9 tranzacții, 4 câștigătoare, +34 €");
  assert.equal(el.querySelector(".dp-recent"), null, "no results yet: no list");
}));

test("no setup today: each session without items says so, with no times and no order lines", () => withDom(() => {
  const data = { eu: plan("eu", { skipped: [{ s: "^GDAXI", xtb: "DE40", why: "ATR indisponibil" }] }), us: plan("us"), recent: [] };
  const el = dayPlanCard(data, { now: NOW, open: new Set() });
  assert.deepEqual(texts(el, ".dp-note"), [NO_SETUP, NO_SETUP]);
  assert.equal(el.querySelectorAll(".dp-item").length, 0);
  assert.equal(el.querySelectorAll(".dp-times").length, 0);
  assert.deepEqual(texts(el, "summary"), ["De ce lipsesc altele (1)", "Cum pui ordinul în XTB"]);
  assert.equal(el.querySelector(".dp-score"), null, "no summary in the plans: no score line");
  assert.equal(el.querySelectorAll(".dp-rules").length, 1, "the rules are always there");
}));

test("no plan for today yet: the times they appear, never yesterday's plan", () => withDom(() => {
  const yesterday = (session) => plan(session, { date: "2026-12-09", items: [EURUSD] });
  for (const data of [{ eu: null, us: null, recent: [] }, { eu: yesterday("eu"), us: yesterday("us"), recent: [] }, {}]) {
    const el = dayPlanCard(data, { now: MORNING, open: new Set() });
    assert.deepEqual(texts(el, ".dp-wait"), ["Planul pentru Europa apare pe la 09:45, cel pentru SUA pe la 16:15."]);
    assert.equal(el.querySelectorAll(".dp-session").length, 0);
    assert.equal(el.querySelectorAll(".dp-item").length, 0);
    assert.equal(el.querySelector(".card-title").textContent, "Planul zilei · joi 10 dec");
    assert.equal(el.querySelectorAll(".dp-rules").length, 1);
    assert.deepEqual(texts(el, "summary"), ["Cum pui ordinul în XTB"]);
  }
}));

test("one session has its plan, the other is still to come", () => withDom(() => {
  const el = dayPlanCard({ eu: plan("eu", { items: [EURUSD] }), us: plan("us", { date: "2026-12-09" }), recent: [] }, { now: NOW, open: new Set() });
  assert.deepEqual(texts(el, ".dp-session-title"), ["Europa"]);
  assert.equal(el.querySelectorAll(".dp-item").length, 1);
  assert.deepEqual(texts(el, ".dp-wait"), ["Planul pentru SUA apare pe la 16:15."]);
}));

test("at the weekend the card says no plan is made", () => withDom(() => {
  const el = dayPlanCard({ eu: null, us: null, recent: [] }, { now: Date.parse("2026-12-12T09:00:00Z"), open: new Set() });
  assert.equal(el.querySelector(".card-title").textContent, "Planul zilei · sâmbătă 12 dec");
  assert.deepEqual(texts(el, ".dp-wait"), ["Azi e weekend și nu se face plan. Următorul plan apare luni, pe la 09:45."]);
}));

test("loading: a placeholder in the card, the rules and the steps already there", () => withDom(() => {
  const el = dayPlanCard(undefined, { now: NOW, open: new Set() });
  assert.equal(el.querySelectorAll(".skeleton").length, 3);
  assert.deepEqual(texts(el, ".sr-only"), ["Se încarcă planul zilei"]);
  assert.equal(count(el, ".dp-session", ".dp-wait"), 0);
  assert.equal(el.querySelectorAll(".dp-rules").length, 1);
  assert.deepEqual(texts(el, "summary"), ["Cum pui ordinul în XTB"]);
}));

test("not available: a short neutral note in the card, the rules and the steps still there, no score", () => withDom(() => {
  for (const data of [null, "x", 42, true, [] ]) {
    const el = dayPlanCard(data, { now: NOW, open: new Set() });
    assert.deepEqual(texts(el, ".dp-note"), [UNAVAILABLE], JSON.stringify(data));
    assert.equal(UNAVAILABLE, "Planul zilei nu se poate încărca acum. Încearcă din nou peste câteva minute.");
    assert.equal(el.querySelectorAll(".dp-rules").length, 1);
    assert.equal(el.querySelectorAll(".dp-paper").length, 0);
    assert.equal(count(el, ".dp-session", ".dp-wait", ".dp-item"), 0);
    assert.equal(el.querySelector(".card-title").textContent, "Planul zilei · joi 10 dec");
  }
}));

test("a plan the card cannot read never throws and never says 'no setup'", (t) => withDom(() => {
  const errors = [];
  t.mock.method(console, "error", (...args) => errors.push(args));
  // a plan whose items are all unreadable is not an empty plan
  const unreadable = dayPlanCard({ eu: plan("eu", { items: [{ s: "X" }, null, { ...EURUSD, entry: "1,06" }] }), us: null, recent: [] }, { now: NOW, open: new Set() });
  assert.deepEqual(texts(unreadable, ".dp-note"), ["Planul pentru Europa nu se poate citi acum.", "Planul pentru SUA apare pe la 16:15."]);
  assert.ok(!unreadable.textContent.includes(NO_SETUP));
  // one readable item among broken ones is still shown
  const mixed = dayPlanCard({ eu: plan("eu", { items: [{ s: "X" }, EURUSD, null], skipped: [null, { why: "x" }, { xtb: "A" }] }), us: null, recent: [null, {}, { status: "TP" }] }, { now: NOW, open: new Set() });
  assert.deepEqual(texts(mixed, ".dp-main"), ["EURUSD · CUMPĂRĂ peste 1,0612"]);
  assert.equal(mixed.querySelectorAll(".dp-skip").length, 0, "skipped lines without a name or a reason are left out");
  assert.equal(mixed.querySelectorAll(".dp-recent").length, 0);
  // a hostile object (a getter that throws) turns into the not-available note
  const hostile = { get eu() { throw new Error("boom"); } };
  const el = dayPlanCard(hostile, { now: NOW, open: new Set() });
  assert.deepEqual(texts(el, ".dp-note"), [UNAVAILABLE]);
  assert.equal(errors.length, 1);
  assert.equal(errors[0][0].message, "boom");
}));

test("what the owner opened stays open when the page is drawn again", () => withDom(() => {
  const open = new Set();
  let el = dayPlanCard(DATA, { now: NOW, open });
  const how = () => el.querySelectorAll("details").at(-1);
  assert.equal(how().hasAttribute("open"), false);
  how().open = true; // what the browser does when the owner taps the summary, then fires "toggle"
  fire(how(), "toggle");
  assert.deepEqual([...open], ["how"]);
  el = dayPlanCard(DATA, { now: NOW, open });
  assert.equal(how().hasAttribute("open"), true, "a redraw keeps it open");
  assert.equal(el.querySelectorAll("details")[0].hasAttribute("open"), false);
  el.querySelectorAll("details")[0].open = true;
  fire(el.querySelectorAll("details")[0], "toggle");
  assert.deepEqual([...open].sort(), ["how", "skip-eu"]);
  how().open = false;
  fire(how(), "toggle");
  assert.deepEqual([...open], ["skip-eu"]);
  el = dayPlanCard(DATA, { now: NOW, open });
  assert.deepEqual(el.querySelectorAll("details").map((d) => d.hasAttribute("open")), [true, false, false]);
}));

// ---- nothing from the API is markup ---------------------------------------------------------------------------------

test("every value goes in as text: tags and entities from the API stay visible text, no element is made from them", () => withDom(() => {
  const evil = "<img src=x onerror=alert(1)>";
  const data = {
    eu: plan("eu", {
      items: [{ ...EURUSD, xtb: evil, order: "<b>Buy Stop</b>", s: "EURUSD=X" }, { ...SAP, xtb: "A&amp;B.DE" }],
      skipped: [{ s: "^GDAXI", xtb: "<i>DE40</i>", why: "<script>alert(1)</script> &lt;b&gt;" }],
    }),
    us: null,
    recent: [{ date: "2026-12-09", xtb: "<u>X</u>", status: "<svg onload=alert(1)>", eur: 5 }],
  };
  const el = dayPlanCard(data, { now: NOW, open: new Set() });
  const text = el.textContent;
  for (const literal of [evil, "<b>Buy Stop</b>", "A&amp;B.DE", "<i>DE40</i>", "<script>alert(1)</script> &lt;b&gt;", "<u>X</u>", "<svg onload=alert(1)>"]) {
    assert.ok(text.includes(literal), `shown as written: ${literal}`);
  }
  const tags = new Set(everything(el).map((e) => e.localName));
  for (const tag of ["img", "b", "i", "u", "script", "style", "iframe", "a", "button", "input"]) assert.ok(!tags.has(tag), `no <${tag}> element`);
  // the only markup set from a string is the card icons' own svg paths, never anything from the data
  const withHtml = everything(el).filter((e) => e.html !== null);
  assert.ok(withHtml.length > 0 && withHtml.every((e) => e.localName === "svg"));
  assert.ok(withHtml.every((e) => !/alert|<img|<script/.test(e.html)));
  // and no attribute carries data: only fixed class names, keys and roles
  for (const e of everything(el)) {
    for (const [k, v] of e.attributes) assert.ok(!/alert|onerror|onload/.test(`${k}=${v}`), `${e.localName} ${k}`);
    assert.equal(e.listeners.filter(([t]) => t !== "toggle").length, 0);
  }
}));

test("the card's source has no way to make markup from a string", () => {
  const src = readFileSync(new URL("../lib/dayplan.js", import.meta.url), "utf8");
  assert.doesNotMatch(src, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|\bhtml\s*:/);
  assert.match(src, /import \{ h \} from "\.\/dom\.js"/);
});

// ---- Azi puts it first ------------------------------------------------------------------------------------------------------

test("Azi: Planul zilei is the first section on a phone and the first of the main column from 1100px", () => withDom((dom) => {
  const s = Object.fromEntries(["dayplan", "mood", "plan", "mkts", "changed", "top", "pos", "avoid", "cal"].map((k) => [k, dom.document.createElement("section")]));
  const narrow = arrange(s, false);
  assert.deepEqual(narrow, [s.dayplan, s.mood, s.plan, s.mkts, s.changed, s.top, s.pos, s.avoid, s.cal]);
  const wide = arrange(s, true);
  assert.deepEqual(wide.classes, ["azi-grid"]);
  assert.deepEqual(wide.querySelector(".azi-main").children, [s.dayplan, s.plan, s.top, s.pos, s.avoid]);
  assert.deepEqual(wide.querySelector(".azi-side").children, [s.mood, s.mkts, s.changed, s.cal]);
  // sections that are not there (null) leave no hole
  const some = arrange({ ...s, mkts: null, avoid: null, cal: null }, true);
  assert.deepEqual(some.querySelector(".azi-main").children, [s.dayplan, s.plan, s.top, s.pos]);
}));

test("Azi asks for the plan without waiting for it, and shows the card through dayPlanCard under an h2 title", () => {
  const src = readFileSync(new URL("../views/azi.js", import.meta.url), "utf8");
  assert.match(src, /import \{ dayPlanCard, watchDayPlan \} from "\.\.\/lib\/dayplan\.js"/);
  assert.match(src, /dayplan: h2Title\(dayPlanCard\(dayplan\)\)/);
  assert.match(src, /load: \(force\) => api\.getDayPlan\(force\)/);
  assert.match(src, /\n {2}plan\.refresh\(false\);/, "the first look is not awaited");
  assert.doesNotMatch(src, /await\s+(api\.getDayPlan|plan\.refresh\(false)/, "a slow plan must not hold the page back");
  assert.match(src, /dayplan: api\.lastDayPlan\(\)/, "a new render starts from the last answer, without a flash of the placeholder");
});

// ---- the clock of a plan: the entry window and the end of the session (Bucharest time) ---------------------------------------

const AT_1500 = Date.parse("2026-12-10T13:00:00Z"); // 15:00 in Bucharest: the Europe entry window (14:00) is shut, its session (18:15) is on
const AT_2330 = Date.parse("2026-12-10T21:30:00Z"); // 23:30 in Bucharest: both sessions are over (18:15 and 22:45)
const BOTH = {
  eu: plan("eu", { items: [EURUSD, DE40], paper: PAPER }),
  us: plan("us", { items: [SAP, { ...EURUSD, s: "GBPUSD=X", xtb: "GBPUSD" }] }),
  recent: [],
};
const CLOSED_EU = "Fereastra de intrare s-a închis la 14:00: nu mai pune aceste ordine.";
const CLOSED_US = "Fereastra de intrare s-a închis la 19:00: nu mai pune aceste ordine.";

test("planPhase: open until the entry window shuts, closed until the session ends, then ended (winter and summer)", () => {
  const eu = plan("eu");
  const at = (when) => planPhase(eu, Date.parse(when));
  assert.equal(at("2026-12-10T11:59:59Z"), "open");
  assert.equal(at("2026-12-10T12:00:00Z"), "closed", "14:00 in Bucharest");
  assert.equal(at("2026-12-10T16:14:59Z"), "closed");
  assert.equal(at("2026-12-10T16:15:00Z"), "ended", "18:15");
  const summer = { entries_until: "2026-07-09T11:00:00Z", close_by: "2026-07-09T15:15:00Z" }; // 14:00 and 18:15 in Bucharest (UTC+3)
  assert.equal(planPhase(summer, Date.parse("2026-07-09T10:59:00Z")), "open");
  assert.equal(planPhase(summer, Date.parse("2026-07-09T11:00:00Z")), "closed");
  assert.equal(planPhase({ entries_until: "nope", close_by: "2026-12-10T16:15:00Z" }, Date.parse("2026-12-11T00:00:00Z")), "open", "times that cannot be read: shown as they are");
  assert.equal(planPhase(null), "open");
  assert.equal(closedText(eu), CLOSED_EU);
  assert.equal(closedText(plan("us")), CLOSED_US);
  assert.equal(closedText({}), null);
  assert.equal(SESSION_ENDED, "Sesiunea s-a încheiat.");
});

test("at 15:00 in Bucharest the Europe orders are no longer to be placed and the US ones still are", () => withDom(() => {
  const el = dayPlanCard(BOTH, { now: AT_1500, open: new Set() });
  const [eu, us] = el.querySelectorAll(".dp-session");
  assert.deepEqual(texts(eu, ".dp-closed"), [CLOSED_EU, CLOSED_EU], "one notice for each item");
  assert.deepEqual(texts(eu, ".dp-main"), ["EURUSD · CUMPĂRĂ peste 1,0612", "DE40 · VINDE sub 24.350,5"], "the items stay named");
  const lines = texts(eu, ".dp-line");
  assert.ok(!lines.some((line) => line.startsWith("Ordin:") || line.startsWith("Volum")), "no order line and no size line");
  assert.ok(lines.some((line) => line.startsWith("Istoric 2 ani")), "the history stays");
  assert.deepEqual(texts(eu, ".dp-times"), ["Închide tot la 18:15"], "only what is still to do");
  assert.equal(eu.querySelectorAll(".dp-risk").length, 0, "no total risk for orders that can no longer be placed");
  assert.ok(!el.textContent.includes(SESSION_ENDED));
  assert.equal(us.querySelectorAll(".dp-closed").length, 0, "the US window (19:00) is still open");
  assert.deepEqual(texts(us, ".dp-times"), ["Anulează ordinele neactivate la 19:00 · Închide tot la 22:45"]);
  assert.equal(us.querySelectorAll(".dp-line").filter((n) => n.textContent.startsWith("Ordin:")).length, 2);
  assert.deepEqual(texts(us, ".dp-risk"), ["Dacă se activează amândouă: risc total ≈ 32 €"], "23,1 + 9,2");
}));

test("at 23:30 in Bucharest both sessions are over: the notices say so, nothing is left to do", () => withDom(() => {
  const el = dayPlanCard(BOTH, { now: AT_2330, open: new Set() });
  const [eu, us] = el.querySelectorAll(".dp-session");
  assert.deepEqual(texts(eu, ".dp-closed"), [CLOSED_EU, CLOSED_EU]);
  assert.deepEqual(texts(us, ".dp-closed"), [CLOSED_US, CLOSED_US]);
  assert.deepEqual(texts(el, ".dp-times"), [SESSION_ENDED, SESSION_ENDED]);
  assert.equal(el.querySelectorAll(".dp-risk").length, 0);
  assert.ok(!el.textContent.includes("Anulează ordinele") && !el.textContent.includes("Închide tot"));
  assert.equal(el.querySelectorAll(".dp-rules").length, 1, "the rules, the score and the steps are still there");
  assert.equal(texts(el, "summary").at(-1), "Cum pui ordinul în XTB");
  // a session that had no setup has nothing to end
  const empty = dayPlanCard({ eu: plan("eu"), us: plan("us"), recent: [] }, { now: AT_2330, open: new Set() });
  assert.equal(empty.querySelectorAll(".dp-times").length, 0);
  assert.deepEqual(texts(empty, ".dp-note"), [NO_SETUP, NO_SETUP]);
}));

// ---- the words of the steps and the rules, the total risk ---------------------------------------------------------------------------

test("the steps and the rules say what XTB must show and when to stop, in the sentences of the Telegram message", () => {
  assert.equal(XTB_ORDER_WORDS, "XTB trebuie să arate Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE).");
  assert.equal(XTB_LIMIT_WORDS, "Dacă XTB arată Buy Limit sau Sell Limit, prețul a trecut deja de nivel: nu pune ordinul.");
  assert.equal(HOW_STEPS.length, 5);
  assert.ok(HOW_STEPS[1].endsWith(XTB_ORDER_WORDS) && HOW_STEPS[4] === XTB_LIMIT_WORDS);
  assert.ok(!HOW_STEPS.join(" ").includes("sari peste"), "XTB turns a passed order into a limit order: it does not refuse it");
  assert.equal(DAY_RULE_TEXT, "După 2 pierderi sau −20 € azi, anulează ordinele rămase și nu mai pune planul SUA.");
  assert.ok(RULES_TEXT.includes(DAY_RULE_TEXT));
});

test("the total risk of a session: two items say 'amândouă', more say 'toate', one item or a missing figure say nothing", () => {
  assert.equal(riskTotalText([EURUSD, DE40]), "Dacă se activează amândouă: risc total ≈ 19 €");
  assert.equal(riskTotalText([EURUSD, DE40, SAP]), "Dacă se activează toate: risc total ≈ 42 €");
  assert.equal(riskTotalText([{ ...EURUSD, risk_eur: 10 }, { ...DE40, risk_eur: 10 }]), "Dacă se activează amândouă: risc total ≈ 20 €");
  assert.equal(riskTotalText([EURUSD]), null);
  assert.equal(riskTotalText([]), null);
  assert.equal(riskTotalText([EURUSD, { ...DE40, risk_eur: undefined }]), null, "a total that leaves one out would understate it");
  assert.equal(riskTotalText(null), null);
});

test("a plan whose items are not a list is unreadable, never 'no setup today'", () => withDom(() => {
  for (const items of ["x", null, undefined, 5, {}, { 0: EURUSD }]) {
    const el = dayPlanCard({ eu: { ...plan("eu"), items }, us: null, recent: [] }, { now: NOW, open: new Set() });
    assert.deepEqual(texts(el, ".dp-note"), ["Planul pentru Europa nu se poate citi acum.", "Planul pentru SUA apare pe la 16:15."], String(items));
    assert.ok(!el.textContent.includes(NO_SETUP), String(items));
  }
}));

// ---- a plan that is missing is looked for once more; the refresh button asks again ----------------------------------------------

test("missingSessions and refetchAt: one look a minute after the expected time of a plan that is missing", () => {
  const eu = plan("eu", { items: [EURUSD] });
  const us = plan("us");
  const when = (data, now) => {
    const at = refetchAt(data, Date.parse(now));
    return at === null ? null : iso(at);
  };
  assert.deepEqual(missingSessions({ eu, us: null }, NOW), ["us"]);
  assert.deepEqual(missingSessions({ eu: { ...eu, date: "2026-12-09" }, us }, NOW), ["eu"], "yesterday's plan is no plan");
  assert.deepEqual(missingSessions(null, NOW), []);
  assert.deepEqual(missingSessions(undefined, NOW), []);
  // 09:00 in Bucharest, nothing yet: Europe is expected at 09:45, so one look at 09:46 (07:46 UTC)
  assert.equal(when({ eu: null, us: null }, "2026-12-10T07:00:00Z"), "2026-12-10T07:46:00.000Z");
  // Europe is there; the US plan is expected at 16:15, so one look at 16:16 (14:16 UTC)
  assert.equal(when({ eu, us: null }, "2026-12-10T07:00:00Z"), "2026-12-10T14:16:00.000Z");
  // 10:00 and still nothing from Europe: that look has passed, the next one is the US one
  assert.equal(when({ eu: null, us: null }, "2026-12-10T08:00:00Z"), "2026-12-10T14:16:00.000Z");
  assert.equal(when({ eu, us }, "2026-12-10T07:00:00Z"), null, "nothing is missing");
  assert.equal(when({ eu, us: null }, "2026-12-10T15:00:00Z"), null, "the US look has passed: no loop");
  assert.equal(when(null, "2026-12-10T07:00:00Z"), null, "no answer at all: the refresh button is the way");
  assert.equal(when({ eu: null, us: null }, "2026-12-12T07:00:00Z"), null, "no plans at the weekend");
  // summer: 08:37 in Berlin is 06:37 UTC; expected at 09:45 in Bucharest (UTC+3), look at 09:46 = 06:46 UTC
  assert.equal(when({ eu: null, us: null }, "2026-07-09T05:00:00Z"), "2026-07-09T06:46:00.000Z");
});

test("watchDayPlan: asks, tells only what changed, and arranges one look at a missing plan, cleared when the page is left", async () => {
  const flush = () => new Promise((resolve) => setImmediate(resolve));
  const abort = new AbortController();
  let clock = Date.parse("2026-12-10T07:00:00Z");
  const timers = [];
  const cleared = [];
  const there = { eu: plan("eu", { items: [EURUSD] }), us: null, recent: [] };
  const answers = [{ eu: null, us: null, recent: [] }, there, structuredClone(there)];
  const asked = [];
  const told = [];
  const w = watchDayPlan({
    load: async (force) => {
      asked.push(force);
      return answers[Math.min(asked.length - 1, answers.length - 1)];
    },
    onChange: (d) => told.push(d),
    signal: abort.signal,
    initial: undefined,
    now: () => clock,
    setTimer: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    clearTimer: (id) => cleared.push(id),
  });
  assert.equal(w.current, undefined);
  assert.equal(await w.refresh(false), true, "the first answer is new");
  assert.deepEqual(asked, [false]);
  assert.equal(told.length, 1);
  assert.deepEqual(timers.map((t) => t.ms), [46 * 60_000], "from 09:00 to 09:46 in Bucharest");
  // 09:46: the timer fires, the page asks again (forced) and the Europe plan is there
  clock = Date.parse("2026-12-10T07:46:00Z");
  timers[0].fn();
  await flush();
  assert.deepEqual(asked, [false, true]);
  assert.equal(told.length, 2);
  assert.equal(w.current.eu.items.length, 1);
  assert.deepEqual(timers.map((t) => t.ms), [46 * 60_000, 6.5 * 3_600_000], "the next look: the US plan at 16:16, 6 h 30 min later");
  // the same answer again is no news; the timer is replaced, not doubled
  assert.equal(await w.refresh(true), false);
  assert.equal(told.length, 2);
  assert.deepEqual(cleared, [2]);
  assert.equal(timers.length, 3);
  // leaving the page clears the timer, and a late answer changes nothing
  abort.abort();
  assert.deepEqual(cleared, [2, 3]);
  answers.push({ eu: null, us: null, recent: [] });
  assert.equal(await w.refresh(true), false);
  assert.equal(told.length, 2);
});

test("watchDayPlan: a load that fails is no news and no crash", async () => {
  const w = watchDayPlan({ load: async () => { throw new Error("offline"); }, onChange: () => assert.fail("no news"), initial: null });
  assert.equal(await w.refresh(true), false);
  assert.equal(w.current, null);
});

test("the refresh button of Azi reloads the day plan too (forced) and says what is new", async () => {
  const calls = [];
  const ctx = {
    latest: { generated_at: "a" }, live: { updated_at: "x" },
    reloadData: async () => { calls.push("reload"); },
  };
  const plan = { refresh: async (force) => { calls.push(["plan", force]); return true; } };
  assert.deepEqual(await refreshAzi(ctx, plan), { analysis: false, live: false, plan: true });
  assert.deepEqual(calls, ["reload", ["plan", true]], "both are asked, the plan with force");
  ctx.reloadData = async () => { ctx.latest = { generated_at: "b" }; ctx.live = { updated_at: "y" }; };
  assert.deepEqual(await refreshAzi(ctx, { refresh: async () => false }), { analysis: true, live: true, plan: false });
  const src = readFileSync(new URL("../views/azi.js", import.meta.url), "utf8");
  assert.match(src, /news = await refreshAzi\(ctx, plan\)/, "the button runs it");
  assert.match(src, /load: \(force\) => api\.getDayPlan\(force\)/, "and the plan is asked through api.getDayPlan(force)");
});
