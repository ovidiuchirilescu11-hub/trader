// The live lines in the views (M3 T10a): the instrument page follows the live price for a buy plan or for a position
// the owner holds (also without a plan: AȘTEAPTĂ, VINDE, FĂRĂ ANALIZĂ), and the functions other in-flight tasks edit
// next (execution tips E6/E7) stay free of the live code: the lines are attached by their callers.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { planLive, followQuotes, provisionalLine } from "../views/instrument.js";
import { rememberQuotes, forgetQuotes } from "../lib/live.js";

const NOW_S = () => Math.floor(Date.now() / 1000);
const POSITION = { id: "p1", symbol: "BTC-USD", entry: 47_000, qty: 0.1, date: "2026-12-01", stop: 45_500, t1: 52_000 };
const PLAN = { entry: 47_270, entry_alt: 46_900, stop: 43_000, t1: 52_000, t2: 55_000 };

/** The instrument view's state, as render() builds it: BTC-USD at AȘTEAPTĂ, so without a buy plan. */
function view({ positions = [], plan = null } = {}) {
  const advice = { verdict: plan ? "CUMPĂRĂ" : "AȘTEAPTĂ", confidence: "medie", plan };
  return {
    symbol: "BTC-USD",
    ctx: { state: { positions }, signal: new AbortController().signal },
    a: advice,
    inst: { symbol: "BTC-USD", class: "crypto", tradable: true, atr: 2400, levels: { zones: [] }, advice },
    P: { money: (x) => `$${x}` },
    onQuote: null,
  };
}

test("instrument page: a held symbol without a buy plan still shows its live position status", () => {
  const dom = installFakeDom();
  forgetQuotes();
  try {
    rememberQuotes({ "BTC-USD": { last: 45_600, t: NOW_S() - 20, ch_pct: -1.2, delayed_min: 0 } });
    const held = planLive(view({ positions: [POSITION] }));
    assert.equal(held.hidden, false);
    assert.equal(held.querySelector(".live-text").textContent, "Poziția ta: aproape de stop: 45.500,00, doar 0,2% sub prețul de acum.");
    assert.deepEqual(held.classes, ["live-st", "is-warn"]);
    // no plan and nothing held: nothing to check the price against, the line stays hidden
    assert.equal(planLive(view()).hidden, true);
    // a buy plan without a position: the plan's status
    const planned = planLive(view({ plan: PLAN }));
    assert.equal(planned.hidden, false);
    assert.match(planned.querySelector(".live-text").textContent, /^A intrat în zona de cumpărare/);
  } finally {
    forgetQuotes();
    dom.restore();
  }
});

test("instrument page: the live price is followed for a plan or a held position, also one added while it is open", () => {
  const calls = [];
  const watch = (symbols, opts) => {
    calls.push([symbols, typeof opts.onUpdate]);
    return { stop: () => calls.push("stop") };
  };
  const v = view();
  v.onQuote = () => {};
  const follow = followQuotes(v, { watch });
  follow.sync();
  assert.deepEqual(calls, [], "no plan and nothing held: no requests");
  v.ctx.state.positions.push(POSITION);                              // „Adaugă la pozițiile mele” on this page
  follow.sync();
  assert.deepEqual(calls, [[["BTC-USD"], "function"]]);
  follow.sync();
  assert.equal(calls.length, 1, "started once");
  follow.stop();
  assert.equal(calls.at(-1), "stop");
  followQuotes(view({ plan: PLAN }), { watch }).sync();
  assert.deepEqual(calls.at(-1), [["BTC-USD"], "function"], "a plan is followed from the start");
  const gone = view({ plan: PLAN });
  gone.ctx.signal = AbortSignal.abort();
  followQuotes(gone, { watch }).sync();
  assert.equal(calls.length, 3, "a page already left follows nothing");
});

test("the functions the execution-tips tasks edit next stay free of the live code (their callers attach it)", () => {
  const STAY_OUT = {
    "azi.js": ["ideaCard", "sizeLine", "planCard"],
    "instrument.js": ["execCard", "planCard", "calculator", "calcResult", "risksBlock", "openAddPosition"],
  };
  for (const [file, names] of Object.entries(STAY_OUT)) {
    const text = readFileSync(new URL(`../views/${file}`, import.meta.url), "utf8");
    for (const name of names) {
      const start = text.search(new RegExp(`\\n(?:async )?function ${name}\\(`));
      if (start === -1) continue;                                    // not written yet
      const next = text.slice(start + 1).search(/\n(?:export )?(?:async )?function |\nconst |\nlet /);
      const body = next === -1 ? text.slice(start) : text.slice(start, start + 1 + next);
      assert.doesNotMatch(body, /Live\(|liveSlot|quoteOf|planStatus|fillLiveStatus|watchQuotes/, `${file}: ${name}`);
    }
  }
});

test("instrument page: the provisional verdict shows under the confirmed one, only while it is from the current session", () => {
  const dom = installFakeDom();
  try {
    const ago = (ms) => new Date(Date.now() - ms).toISOString();
    const entry = (t) => ({ v: "S", sc: 31, cf: "M", hl: "Semnale slabe", t });
    const intervals = [];
    let cleared = null;
    const timers = { setInterval: (fn, ms) => { intervals.push([fn, ms]); return 7; }, clearInterval: (id) => { cleared = id; } };
    const stop = new AbortController();
    const v = { symbol: "BTC-USD", syncers: [], ctx: { live: { prov: { "BTC-USD": entry(ago(5 * 60_000)) } }, signal: stop.signal } };
    const el = provisionalLine(v, { timers });
    assert.equal(el.hidden, false);
    assert.equal(el.textContent, "Acum, provizoriu: VINDE · scor 31 · se confirmă la închidere");
    assert.deepEqual(el.classes, ["inst-prov"]);
    // the entry goes (the radar drops it after the session) or ages: the store's syncers and the minute timer re-read it
    const fresh = v.ctx.live;
    v.ctx.live = { prov: {} };
    v.syncers[0]();
    assert.equal(el.hidden, true);
    assert.equal(el.textContent, "");
    v.ctx.live = fresh;
    intervals[0][0]();
    assert.equal(el.hidden, false);
    assert.equal(intervals[0][1], 60_000);
    v.ctx.live = { prov: { "BTC-USD": entry(ago(3 * 3600_000)) } };           // last session's: nothing
    v.syncers[0]();
    assert.equal(el.hidden, true);
    stop.abort();
    assert.equal(cleared, 7, "the timer ends with the page");
    // another symbol, or no live bundle at all
    assert.equal(provisionalLine({ ...v, symbol: "AAPL", ctx: { live: fresh } }, { timers }).hidden, true);
    assert.equal(provisionalLine({ ...v, ctx: { live: null } }, { timers }).hidden, true);
  } finally {
    dom.restore();
  }
});

test("instrument page: the provisional line is attached to the verdict by headerView, not by the plan, risk or position code", () => {
  const src = readFileSync(new URL("../views/instrument.js", import.meta.url), "utf8");
  assert.match(src, /verdictStrip\(code, a, provisionalLine\(v\)\)/);
  for (const name of ["planCard", "execCard", "calculator", "calcResult", "risksBlock", "openAddPosition"]) {
    const m = src.match(new RegExp(`\\nfunction ${name}\\([\\s\\S]*?\\n}\\n`));
    if (m) assert.ok(!/provisional/i.test(m[0]), `${name} stays free of the provisional line`);
  }
});
