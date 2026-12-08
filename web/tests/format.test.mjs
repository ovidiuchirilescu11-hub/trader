import test from "node:test";
import assert from "node:assert/strict";
import { num, pct, price, money, verdictName, stripDiacritics, ago } from "../lib/format.js";
import {
  int, signedMoney, dateRo, shortDate, timeRo, dayTimeRo, confName, confCode, className, verdictCode,
  plural, fold, toMs, isStale, staleUntilText, trendName, tone, moodTone, parseNum,
} from "../lib/format.js";

test("num uses Romanian separators", () => {
  assert.equal(num(1234.5), "1.234,50");
  assert.equal(num(0.5, 1), "0,5");
  assert.equal(num(null), "—");
});
test("pct has sign and minus sign", () => {
  assert.equal(pct(2.13), "+2,1%");
  assert.equal(pct(-0.4), "−0,4%");
  assert.equal(pct(0), "0,0%");
});
test("price adapts decimals", () => {
  assert.equal(price(7297.123), "7.297,12");
  assert.equal(price(1.08734), "1,09");
  assert.equal(price(0.012345), "0,0123");
});
test("money", () => {
  assert.equal(money(1234.5, "EUR"), "1.234,50 €");
  assert.equal(money(10, "RON"), "10,00 lei");
  assert.equal(money(10, "USD"), "$10,00");
});
test("verdict names", () => {
  assert.equal(verdictName("B"), "CUMPĂRĂ");
  assert.equal(verdictName("S"), "VINDE");
});
test("strip diacritics for search", () => {
  assert.equal(stripDiacritics("Ștefan Țară Mâine"), "Stefan Tara Maine");
});
test("ago", () => {
  const now = Date.parse("2026-12-07T12:00:00Z");
  assert.equal(ago("2026-12-07T11:55:00Z", now), "acum 5 minute");
  assert.equal(ago("2026-12-07T10:00:00Z", now), "acum 2 ore");
});

// ---- extra coverage -------------------------------------------------------

test("num edge cases", () => {
  assert.equal(num(undefined), "—");
  assert.equal(num(NaN), "—");
  assert.equal(num(Infinity), "—");
  assert.equal(num("12"), "—", "strings are not numbers");
  assert.equal(num(-1234.567), "−1.234,57", "U+2212 minus and grouping");
  assert.equal(num(-0.001), "0,00", "no sign when it rounds to zero");
  assert.equal(num(1234567.891, 0), "1.234.568");
  assert.equal(num(1.005, 2), "1,01", "decimal rounding, not binary");
  assert.equal(num(999.999, 2), "1.000,00");
  assert.equal(int(1987), "1.987");
});

test("pct rounding and signs", () => {
  assert.equal(pct(0.04), "0,0%", "rounds to zero: no sign");
  assert.equal(pct(-0.04), "0,0%");
  assert.equal(pct(12.345, 2), "+12,35%");
  assert.equal(pct(-1234.5, 0), "−1.235%");
  assert.equal(pct(null), "—");
});

test("price edge cases", () => {
  assert.equal(price(0.00012345), "0,000123");
  assert.equal(price(25800), "25.800,00");
  assert.equal(price(1), "1,00");
  assert.equal(price(0), "0,00");
  assert.equal(price(-37.63), "−37,63");
  assert.equal(price(undefined), "—");
});

test("money in every currency", () => {
  assert.equal(money(1234.5, "GBP"), "£1.234,50");
  assert.equal(money(2650, "GBp"), "2.650,00 GBp");
  assert.equal(money(1234.5, "GBp"), "1.234,50 GBp");
  assert.equal(money(78, "CHF"), "78,00 CHF");
  assert.equal(money(151.2, "JPY"), "151,20 JPY");
  assert.equal(money(-10, "USD"), "−$10,00");
  assert.equal(money(-5.5, "EUR"), "−5,50 €");
  assert.equal(money(null, "EUR"), "—");
  assert.equal(money(3), "3,00");
});

test("signed money for profit and loss", () => {
  assert.equal(signedMoney(12.5, "EUR"), "+12,50 €");
  assert.equal(signedMoney(-3, "USD"), "−$3,00");
  assert.equal(signedMoney(0, "RON"), "0,00 lei");
});

test("dates are shown in Bucharest time", () => {
  assert.equal(dateRo("2026-12-07T21:35:12Z"), "luni, 7 decembrie 2026");
  // 22:30 UTC in December is 00:30 next day in Bucharest (UTC+2)
  assert.equal(dateRo("2026-12-07T22:30:00Z"), "marți, 8 decembrie 2026");
  // summer time (UTC+3)
  assert.equal(dateRo("2026-07-15T21:30:00Z"), "joi, 16 iulie 2026");
  // epoch seconds (daily bar = midnight UTC) and milliseconds
  assert.equal(dateRo(Date.UTC(2026, 11, 4) / 1000), "vineri, 4 decembrie 2026");
  assert.equal(dateRo(Date.UTC(2026, 11, 7, 12)), "luni, 7 decembrie 2026");
  assert.equal(dateRo("2026-12-04"), "vineri, 4 decembrie 2026");
  assert.equal(dateRo(null), "—");
  assert.equal(dateRo("not a date"), "—");
});

test("short date, time and day-time", () => {
  assert.equal(shortDate("2026-12-07T10:00:00Z"), "7 dec");
  assert.equal(shortDate("2026-12-07T22:30:00Z"), "8 dec");
  assert.equal(shortDate(Date.UTC(2026, 0, 2) / 1000), "2 ian");
  assert.equal(shortDate("2026-09-30T08:00:00Z", true), "30 sep 2026");
  assert.equal(timeRo("2026-12-07T14:45:00Z"), "16:45");
  assert.equal(timeRo("2026-07-15T14:45:00Z"), "17:45");
  assert.equal(timeRo("2026-12-07T22:05:00Z"), "00:05");
  assert.equal(dayTimeRo("2026-12-07T21:20:00Z"), "luni 7 dec, 23:20");
  assert.equal(timeRo(undefined), "—");
});

test("ago: every branch", () => {
  const now = Date.parse("2026-12-07T12:00:00Z");
  assert.equal(ago("2026-12-07T11:59:30Z", now), "chiar acum");
  assert.equal(ago("2026-12-07T12:05:00Z", now), "chiar acum", "future clamps to now");
  assert.equal(ago("2026-12-07T11:59:00Z", now), "acum 1 minut");
  assert.equal(ago("2026-12-07T11:35:00Z", now), "acum 25 de minute");
  assert.equal(ago("2026-12-07T11:00:00Z", now), "acum 1 oră");
  assert.equal(ago("2026-12-06T15:00:00Z", now), "acum 21 de ore");
  assert.equal(ago("2026-12-06T08:00:00Z", now), "ieri");
  assert.equal(ago("2026-12-04T08:00:00Z", now), "acum 3 zile");
  assert.equal(ago("2026-11-10T08:00:00Z", now), "acum 27 de zile");
  assert.equal(ago(null, now), "—");
});

test("Romanian plural uses 'de' from 20", () => {
  assert.equal(plural(1, "poziție", "poziții"), "1 poziție");
  assert.equal(plural(2, "poziție", "poziții"), "2 poziții");
  assert.equal(plural(19, "poziție", "poziții"), "19 poziții");
  assert.equal(plural(20, "poziție", "poziții"), "20 de poziții");
  assert.equal(plural(101, "poziție", "poziții"), "101 poziții");
  assert.equal(plural(1987, "instrument", "instrumente"), "1.987 de instrumente");
  assert.equal(plural(0, "poziție", "poziții"), "0 poziții");
});

test("codes to Romanian names", () => {
  assert.equal(verdictName("W"), "AȘTEAPTĂ");
  assert.equal(verdictName("N"), "FĂRĂ ANALIZĂ");
  assert.equal(verdictName("CUMPĂRĂ"), "CUMPĂRĂ", "full names pass through");
  assert.equal(verdictName(undefined), "FĂRĂ ANALIZĂ");
  assert.equal(verdictCode("AȘTEAPTĂ"), "W");
  assert.equal(verdictCode("vinde"), "S");
  assert.equal(verdictCode("B"), "B");
  assert.equal(verdictCode(""), "N");
  assert.equal(confName("R"), "ridicată");
  assert.equal(confName("M"), "medie");
  assert.equal(confName("S"), "scăzută");
  assert.equal(confName(""), "");
  assert.equal(confName(undefined), "");
  assert.equal(confCode("ridicată"), "R");
  assert.equal(confCode("M"), "M");
  assert.equal(className("stock_us"), "Acțiuni SUA");
  assert.equal(className("stock_eu"), "Acțiuni Europa");
  assert.equal(className("stock_ro"), "România");
  assert.equal(className("etf"), "ETF");
  assert.equal(className("index"), "Indici");
  assert.equal(className("commodity"), "Mărfuri");
  assert.equal(className("forex"), "Forex");
  assert.equal(className("crypto"), "Crypto");
  assert.equal(className("other"), "other");
  assert.equal(trendName(1), "în sus");
  assert.equal(trendName(-1), "în jos");
  assert.equal(trendName(0), "lateral");
});

test("tones", () => {
  assert.equal(tone(2), "up");
  assert.equal(tone(-0.3), "down");
  assert.equal(tone(0), "flat");
  assert.equal(tone(0.01), "flat", "rounds like pct(x, 1)");
  assert.equal(moodTone("LINIȘTE"), "up");
  assert.equal(moodTone("PRUDENȚĂ"), "warn");
  assert.equal(moodTone("PERICOL"), "down");
});

test("fold for diacritic- and case-insensitive search", () => {
  assert.equal(fold("  Țiriac ȘI Nestlé "), "tiriac si nestle");
  assert.equal(stripDiacritics("şţ ŞŢ"), "st ST", "cedilla variants too");
  assert.equal(stripDiacritics(null), "");
});

test("toMs accepts seconds, ms, ISO and dates", () => {
  assert.equal(toMs(1796342400), 1796342400000);
  assert.equal(toMs(1796342400000), 1796342400000);
  assert.equal(toMs("2026-12-04T00:00:00Z"), 1796342400000);
  assert.equal(toMs(new Date(1796342400000)), 1796342400000);
  assert.equal(toMs(""), null);
  assert.equal(toMs("x"), null);
});

test("stale data rule: 78 h for Friday/Saturday analyses, 30 h otherwise (Bucharest weekday of generated_at)", () => {
  const mon = "2026-12-07T21:35:00Z"; // Monday 23:35 Bucharest
  const fri = "2026-12-04T21:35:00Z"; // Friday 23:35 Bucharest
  const satEarly = "2026-12-04T22:30:00Z"; // Friday run that ended Saturday 00:30 Bucharest
  const thu = "2026-12-03T21:35:00Z"; // Thursday 23:35 Bucharest
  assert.equal(isStale(mon, Date.parse("2026-12-08T20:00:00Z")), false, "Tue evening, 22 h old");
  assert.equal(isStale(mon, Date.parse("2026-12-09T05:00:00Z")), true, "Wed morning, 31 h old");
  assert.equal(isStale(fri, Date.parse("2026-12-06T12:00:00Z")), false, "Sunday");
  assert.equal(isStale(fri, Date.parse("2026-12-07T08:00:00Z")), false, "Monday 10:00 Bucharest");
  assert.equal(isStale(fri, Date.parse("2026-12-07T10:00:00Z")), false, "Monday noon Bucharest, 60 h old");
  assert.equal(isStale(fri, Date.parse("2026-12-07T20:00:00Z")), false, "Monday 22:00 Bucharest, before the run");
  assert.equal(isStale(fri, Date.parse("2026-12-08T04:00:00Z")), true, "Tuesday morning: Monday's run failed (78,4 h)");
  assert.equal(isStale(satEarly, Date.parse("2026-12-07T20:00:00Z")), false, "Saturday-dated Friday run lasts the weekend");
  assert.equal(isStale(thu, Date.parse("2026-12-05T12:00:00Z")), true, "failed Friday: Thursday data flagged on Saturday");
  assert.equal(isStale(thu, Date.parse("2026-12-05T02:00:00Z")), false, "Thursday data is still fine 28,4 h later");
  assert.equal(isStale("2026-12-02T21:35:00Z", Date.parse("2026-12-06T12:00:00Z")), true, "Sunday, data from Wednesday");
  assert.equal(isStale(null, Date.now()), false, "no timestamp: nothing to say");
});

test("class-aware prices", () => {
  assert.equal(price(1.08734, "forex"), "1,0873", "EUR/USD");
  assert.equal(price(156.123, "forex"), "156,12", "USD/JPY");
  assert.equal(price(5.347, "forex"), "5,3470", "EUR/RON");
  assert.equal(price(19.99, "forex"), "19,9900");
  assert.equal(price(0.06453, "crypto"), "0,06453", "OP: 4 significant digits");
  assert.equal(price(0.5, "crypto"), "0,5000");
  assert.equal(price(0.012345, "crypto"), "0,01235");
  assert.equal(price(0.00001234567, "crypto"), "0,000012", "at most 6 decimals");
  assert.equal(price(47270.5, "crypto"), "47.270,50");
  assert.equal(price(7297.123, "index"), "7.297,12");
  assert.equal(price(1.33, "stock_ro"), "1,33");
  assert.equal(price(0, "forex"), "0,00");
  assert.equal(price(null, "forex"), "—");
  assert.equal(price(0.012345), "0,0123", "no class: magnitude rule");
  assert.equal(price(1.08734, ""), "1,09");
});

test("parseNum reads Romanian and pasted numbers", () => {
  const NBSP = String.fromCharCode(0xa0);
  const THIN = String.fromCharCode(0x2009);
  const MINUS = String.fromCharCode(0x2212);
  assert.equal(parseNum("1.234,56"), 1234.56);
  assert.equal(parseNum("1.000"), 1000);
  assert.equal(parseNum("1.085", 1.08), 1.085);
  assert.equal(parseNum("1.085", 900), 1085, "the hint picks the thousands reading too");
  assert.equal(parseNum("1.085"), 1085, "no hint: thousands");
  assert.equal(parseNum("0,5"), 0.5);
  assert.equal(parseNum("138.40"), 138.4);
  assert.equal(parseNum("1 234,5"), 1234.5);
  assert.equal(parseNum(`1${NBSP}234,5`), 1234.5);
  assert.equal(parseNum(`${THIN}12${THIN}345${NBSP}`), 12345);
  assert.equal(parseNum(`${MINUS}3,2`), -3.2);
  assert.equal(parseNum("-3,2"), -3.2);
  assert.equal(parseNum("+7"), 7);
  assert.equal(parseNum("abc"), null);
  assert.equal(parseNum(""), null);
  assert.equal(parseNum("   "), null);
  assert.equal(parseNum("-"), null);
  assert.equal(parseNum(","), null);
  assert.equal(parseNum(null), null);
  assert.equal(parseNum("1,2,3"), null, "more than one comma");
  assert.equal(parseNum("1.23.4"), null, "dots must separate groups of 3");
  assert.equal(parseNum("1,234.56"), null, "English order is rejected, not misread");
  assert.equal(parseNum("12.345.678,9"), 12345678.9);
  assert.equal(parseNum("1.234.567"), 1234567);
  assert.equal(parseNum("0.500"), 0.5, "a leading 0 cannot start a thousands group");
  assert.equal(parseNum(".5"), 0.5);
  assert.equal(parseNum("5,"), 5);
  assert.equal(parseNum("1e5"), null);
  assert.equal(parseNum(42.5), 42.5, "numbers pass through");
  assert.equal(parseNum(NaN), null);
});

test("lookups ignore inherited object keys", () => {
  assert.equal(verdictName("constructor"), "FĂRĂ ANALIZĂ");
  assert.equal(verdictCode("toString"), "N");
  assert.equal(confName("constructor"), "");
  assert.equal(confCode("hasOwnProperty"), "");
  assert.equal(className("toString"), "toString");
  assert.equal(className("__proto__"), "__proto__");
});

test("stale banner wording follows the weekday", () => {
  assert.equal(staleUntilText(Date.parse("2026-12-08T10:00:00Z")), "Analiza nouă vine în seara asta.");
  assert.equal(staleUntilText(Date.parse("2026-12-05T10:00:00Z")), "Analiza nouă vine luni seara.");
  assert.equal(staleUntilText(Date.parse("2026-12-06T10:00:00Z")), "Analiza nouă vine luni seara.");
});
