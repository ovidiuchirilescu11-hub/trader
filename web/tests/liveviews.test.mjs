// The live lines in the views (M3 T10a): the instrument page follows the live price for a buy plan or for a position
// the owner holds (also without a plan: AȘTEAPTĂ, VINDE, FĂRĂ ANALIZĂ), and the functions other in-flight tasks edit
// next (execution tips E6/E7) stay free of the live code: the lines are attached by their callers.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { installFakeDom } from "./fakedom.mjs";
import { planLive, followQuotes } from "../views/instrument.js";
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
