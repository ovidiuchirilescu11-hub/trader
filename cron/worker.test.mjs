import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import worker, { CRONS, due } from "./worker.js";

const REPO = "owner/repo";                                              // a made-up repository: the worker gets its own from env.GH_REPO

// A tiny matcher for the plain cron forms used here: *, n, a-b, */n and lists of them.
function field(spec, value) {
  return spec.split(",").some((part) => {
    const [range, step] = part.split("/");
    const [lo, hi] = range === "*" ? [0, 99] : range.includes("-") ? range.split("-").map(Number) : [Number(range), Number(range)];
    return value >= lo && value <= hi && (value - (range === "*" ? 0 : lo)) % Number(step || 1) === 0;
  });
}
const fires = (cron, d) => {
  const [m, h, dom, mon, dow] = cron.split(" ");
  return field(m, d.getUTCMinutes()) && field(h, d.getUTCHours()) && field(dom, d.getUTCDate()) &&
    field(mon, d.getUTCMonth() + 1) && field(dow, d.getUTCDay());
};

const SUNDAY = Date.UTC(2026, 11, 6);                                  // Sunday 2026-12-06 00:00 UTC
const week = [];                                                        // every dispatch of one week
for (let i = 0; i < 7 * 24 * 60; i++) {
  const t = SUNDAY + i * 60000, d = new Date(t);
  for (const cron of CRONS.filter((c) => fires(c, d))) {
    for (const workflow of due(cron, t)) week.push({ workflow, day: d.getUTCDay(), hour: d.getUTCHours(), minute: d.getUTCMinutes() });
  }
}
const slots = (workflow) => new Set(week.filter((r) => r.workflow === workflow).map((r) => `${r.day} ${r.hour}:${r.minute}`));
const isWeekday = (day) => day >= 1 && day <= 5;
const inDeepWindow = (hour, minute) => 21 * 60 + 7 < hour * 60 + minute && hour * 60 + minute < 23 * 60 + 7;

test("wrangler.toml has the worker's cron triggers", () => {
  const toml = readFileSync(new URL("./wrangler.toml", import.meta.url), "utf8");
  assert.deepEqual(JSON.parse(toml.match(/^crons = (\[.*\])$/m)[1]), CRONS);
});

test("deep runs at 21:20 on weekdays only", () => {
  assert.deepEqual(slots("deep.yml"), new Set([1, 2, 3, 4, 5].map((d) => `${d} 21:20`)));
});

test("the radar runs every 15 minutes, except while the nightly deep job may wait", () => {
  const expected = new Set();
  for (let day = 0; day < 7; day++) for (let hour = 0; hour < 24; hour++) for (const minute of [7, 22, 37, 52]) {
    if (!(isWeekday(day) && inDeepWindow(hour, minute))) expected.add(`${day} ${hour}:${minute}`);
  }
  assert.deepEqual(slots("radar.yml"), expected);
  for (let day = 1; day <= 5; day++) assert.ok(slots("radar.yml").has(`${day} 21:7`));   // the last radar before deep
});

test("crypto runs every 4 hours at :05, never in the deep window", () => {
  const expected = new Set();
  for (let day = 0; day < 7; day++) for (let hour = 0; hour < 24; hour += 4) expected.add(`${day} ${hour}:5`);
  assert.deepEqual(slots("crypto.yml"), expected);
  assert.ok(!week.some((r) => r.workflow !== "deep.yml" && isWeekday(r.day) && inDeepWindow(r.hour, r.minute)));
});

// dayplan.yml starts at 08:37 in Berlin and 09:07 in New York, on weekdays, whatever those are in UTC.
function dayplanSlots(sundayUtc) {                                       // every dispatch of dayplan.yml in the week from that Sunday
  const found = [];
  for (let i = 0; i < 7 * 24 * 60; i++) {
    const t = sundayUtc + i * 60000, d = new Date(t);
    for (const cron of CRONS.filter((c) => fires(c, d))) {
      if (due(cron, t).includes("dayplan.yml")) found.push(`${d.getUTCDay()} ${d.getUTCHours()}:${d.getUTCMinutes()}`);
    }
  }
  return new Set(found);
}
const everyWeekday = (...times) => new Set([1, 2, 3, 4, 5].flatMap((day) => times.map((time) => `${day} ${time}`)));

test("dayplan starts at 08:37 Berlin and 09:07 New York time on weekdays: winter week (2026-12-07)", () => {
  assert.deepEqual(dayplanSlots(Date.UTC(2026, 11, 6)), everyWeekday("7:37", "14:7"));          // CET (UTC+1), EST (UTC-5)
});

test("dayplan starts at 08:37 Berlin and 09:07 New York time on weekdays: summer week (2027-06-07)", () => {
  assert.deepEqual(dayplanSlots(Date.UTC(2027, 5, 6)), everyWeekday("6:37", "13:7"));           // CEST (UTC+2), EDT (UTC-4)
});

test("dayplan follows each zone's own daylight saving: New York on summer time, Berlin not yet (2027-03-15)", () => {
  assert.deepEqual(dayplanSlots(Date.UTC(2027, 2, 14)), everyWeekday("7:37", "13:7"));          // CET (UTC+1), EDT (UTC-4)
});

test("dayplan comes with the radar, never replaces it, and is not due at other times, at the weekend or on other crons", () => {
  const monday = (hour, minute) => Date.UTC(2026, 11, 7, hour, minute);
  assert.deepEqual(due(CRONS[0], monday(7, 37)), ["radar.yml", "dayplan.yml"]);
  assert.deepEqual(due(CRONS[0], monday(14, 7)), ["radar.yml", "dayplan.yml"]);
  assert.deepEqual(due(CRONS[0], monday(8, 37)), ["radar.yml"]);                                 // 09:37 in Berlin: the radar only
  assert.deepEqual(due(CRONS[0], monday(7, 22)), ["radar.yml"]);
  assert.deepEqual(due(CRONS[0], Date.UTC(2026, 11, 12, 7, 37)), ["radar.yml"]);                 // Saturday
  assert.deepEqual(due(CRONS[0], Date.UTC(2026, 11, 13, 14, 7)), ["radar.yml"]);                 // Sunday
  assert.deepEqual(due(CRONS[2], monday(14, 5)), ["crypto.yml"]);
  assert.deepEqual(due(CRONS[1], monday(21, 20)), ["deep.yml"]);
});

test("a dayplan slot is never in the deep window and never makes the radar's own slot disappear", () => {
  for (const sunday of [Date.UTC(2026, 11, 6), Date.UTC(2027, 5, 6), Date.UTC(2027, 2, 14)]) {
    for (const slot of dayplanSlots(sunday)) {
      const [day, time] = slot.split(" "), [hour, minute] = time.split(":").map(Number);
      assert.ok(isWeekday(Number(day)) && !inDeepWindow(hour, minute) && minute !== 22, slot);
      assert.ok(due(CRONS[0], sunday + ((Number(day) * 24 + hour) * 60 + minute) * 60000).includes("radar.yml"), slot);
    }
  }
});

function fakeFetch(statuses) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(null, { status: statuses[Math.min(calls.length, statuses.length) - 1] });
  };
  return calls;
}
const MONDAY_2120 = Date.UTC(2026, 11, 7, 21, 20);

test("scheduled() dispatches the due workflow on main", async () => {
  const calls = fakeFetch([204]);
  await worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, { GH_TOKEN: "tok-123", GH_REPO: REPO });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, `https://api.github.com/repos/${REPO}/actions/workflows/deep.yml/dispatches`);
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.headers.authorization, "Bearer tok-123");
  assert.deepEqual(JSON.parse(calls[0].init.body), { ref: "main" });
});

test("a refused dispatch fails loudly without the token, a 5xx is retried", async () => {
  fakeFetch([401]);
  await assert.rejects(worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, { GH_TOKEN: "tok-123", GH_REPO: REPO, RETRY_MS: 0 }),
    (error) => /deep\.yml: GitHub answered 401/.test(error.message) && !error.message.includes("tok-123"));
  const calls = fakeFetch([502, 204]);
  await worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, { GH_TOKEN: "tok-123", GH_REPO: REPO, RETRY_MS: 0 });
  assert.equal(calls.length, 2);
});

test("the radar and dayplan are both dispatched, and a refused radar does not keep dayplan from starting", async () => {
  const slot = Date.UTC(2026, 11, 7, 7, 37);                              // Monday 08:37 in Berlin
  let calls = fakeFetch([204, 204]);
  await worker.scheduled({ cron: CRONS[0], scheduledTime: slot }, { GH_TOKEN: "tok-123", GH_REPO: REPO });
  assert.deepEqual(calls.map((c) => c.url.split("/workflows/")[1]), ["radar.yml/dispatches", "dayplan.yml/dispatches"]);
  assert.deepEqual(JSON.parse(calls[1].init.body), { ref: "main" });       // no input: the job picks the plan by the Berlin clock
  calls = fakeFetch([401, 204]);
  await assert.rejects(worker.scheduled({ cron: CRONS[0], scheduledTime: slot }, { GH_TOKEN: "tok-123", GH_REPO: REPO, RETRY_MS: 0 }),
    (error) => /radar\.yml: GitHub answered 401/.test(error.message));
  assert.deepEqual(calls.map((c) => c.url.split("/workflows/")[1]), ["radar.yml/dispatches", "dayplan.yml/dispatches"]);
});

test("nothing is dispatched on a weekend deep slot, and there is no web page", async () => {
  const calls = fakeFetch([204]);
  await worker.scheduled({ cron: CRONS[1], scheduledTime: Date.UTC(2026, 11, 12, 21, 20) }, { GH_TOKEN: "x", GH_REPO: REPO });
  assert.equal(calls.length, 0);
  assert.equal((await worker.fetch(new Request("https://example.test/"))).status, 404);
});

test("the repository comes from env.GH_REPO: it is in the dispatch URL, and nothing is dispatched without it", async () => {
  let calls = fakeFetch([204]);
  await worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, { GH_TOKEN: "tok-123", GH_REPO: "someone/else" });
  assert.equal(calls[0].url, "https://api.github.com/repos/someone/else/actions/workflows/deep.yml/dispatches");
  for (const env of [{ GH_TOKEN: "tok-123" }, { GH_TOKEN: "tok-123", GH_REPO: "" }, { GH_TOKEN: "tok-123", GH_REPO: "   " }, { GH_TOKEN: "tok-123", GH_REPO: 5 }]) {
    calls = fakeFetch([204]);
    await assert.rejects(worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, env), { message: "GH_REPO missing" }, JSON.stringify(env));
    assert.equal(calls.length, 0, "nothing was dispatched");
  }
  calls = fakeFetch([204, 204]);
  await assert.rejects(worker.scheduled({ cron: CRONS[0], scheduledTime: Date.UTC(2026, 11, 7, 7, 37) }, { GH_TOKEN: "tok-123" }), /GH_REPO missing/);
  assert.equal(calls.length, 0, "neither the radar nor dayplan");
  for (const bad of ["repo", "a/b/c", "a b/c", "/repo", "owner/"]) {
    calls = fakeFetch([204]);
    await assert.rejects(worker.scheduled({ cron: CRONS[1], scheduledTime: MONDAY_2120 }, { GH_TOKEN: "tok-123", GH_REPO: bad }), /GH_REPO must look like owner\/name/, bad);
    assert.equal(calls.length, 0, bad);
  }
});

test("the public files name no repository: the worker has no REPO constant, and wrangler.toml tells which two secrets to set", () => {
  const code = readFileSync(new URL("./worker.js", import.meta.url), "utf8");
  assert.doesNotMatch(code, /export const REPO\b/);
  assert.doesNotMatch(code, /["'`][\w.-]+\/[\w.-]+["'`]\s*;/, "no owner/name string in the code");
  assert.match(code, /env\.GH_REPO/);
  const toml = readFileSync(new URL("./wrangler.toml", import.meta.url), "utf8");
  assert.match(toml, /GH_TOKEN/);
  assert.match(toml, /GH_REPO/);
  assert.doesNotMatch(toml, /github\.com/);
});
