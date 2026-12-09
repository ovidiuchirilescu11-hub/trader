import test from "node:test";
import assert from "node:assert/strict";

let n = 0;
const fresh = () => import(`../lib/store.js?case=${++n}`);

// All test files may share one process (`node --test web/tests/`): restore what we mock.
const realFetch = globalThis.fetch;
test.after(() => {
  globalThis.fetch = realFetch;
  delete globalThis.localStorage;
});

function memoryStorage(init = {}) {
  const m = new Map(Object.entries(init));
  const ls = {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    map: m,
  };
  Object.defineProperty(globalThis, "localStorage", { value: ls, configurable: true, writable: true });
  return ls;
}

// Fake /api/state server. `doc === undefined` -> 404 (static dev server); `down` -> network error.
function server({ doc, down = false, failPut = false } = {}) {
  const s = { doc, puts: [] };
  globalThis.fetch = async (url, opts = {}) => {
    if (down) throw new TypeError("Failed to fetch");
    if (url !== "/api/state") return new Response("", { status: 404 });
    if (opts.method === "PUT") {
      s.puts.push(JSON.parse(opts.body));
      if (failPut) throw new TypeError("Failed to fetch");
      s.doc = { ...JSON.parse(opts.body), updated_at: "2026-12-07T12:00:00Z" };
      return new Response(JSON.stringify(s.doc), { status: 200 });
    }
    if (s.doc === undefined) return new Response("", { status: 404 });
    return new Response(JSON.stringify(s.doc), { status: 200 });
  };
  return s;
}

test("get() works before load and returns the schema default", async () => {
  memoryStorage();
  const store = await fresh();
  const st = store.get();
  assert.equal(st.v, 1);
  assert.equal(st.settings.account, 1000);
  assert.equal(st.settings.currency, "EUR");
  assert.equal(st.settings.risk_pct, 1);
  assert.equal(st.settings.alerts.quiet_from, "00:00");
  assert.deepEqual(st.positions, []);
  assert.deepEqual(st.stars, []);
});

test("load: server doc wins, is normalized and mirrored", async () => {
  const ls = memoryStorage();
  server({ doc: { v: 1, settings: { account: 2500, currency: "RON" }, positions: [{ symbol: "NVDA", entry: 130, qty: 2 }], stars: ["NVDA", "NVDA", 7], junk: 1 } });
  const store = await fresh();
  const st = await store.load();
  assert.equal(st.settings.account, 2500);
  assert.equal(st.settings.currency, "RON");
  assert.equal(st.settings.risk_pct, 1, "missing fields get defaults");
  assert.ok(st.settings.alerts.types.includes("stop"));
  assert.deepEqual(st.stars, ["NVDA"], "deduped, strings only");
  assert.equal("junk" in st, false, "unknown top-level keys dropped");
  assert.ok(st.positions[0].id, "positions get an id");
  assert.equal(st.positions[0].stop, null);
  assert.equal(JSON.parse(ls.getItem("trader.state")).settings.account, 2500);
  assert.equal(store.pending(), false);
});

test("load: no server state and no mirror -> default", async () => {
  memoryStorage();
  server({});
  const store = await fresh();
  const st = await store.load();
  assert.equal(st.settings.account, 1000);
});

test("load: server unreachable -> local mirror", async () => {
  memoryStorage({ "trader.state": JSON.stringify({ v: 1, settings: { account: 777 }, positions: [], stars: ["GC=F"] }) });
  server({ down: true });
  const store = await fresh();
  const st = await store.load();
  assert.equal(st.settings.account, 777);
  assert.deepEqual(st.stars, ["GC=F"]);
});

test("update is optimistic, notifies, mirrors and PUTs a clean doc", async () => {
  const ls = memoryStorage();
  const srv = server({ doc: { v: 1, settings: { account: 1000, currency: "EUR", risk_pct: 1 }, positions: [], stars: [] } });
  const store = await fresh();
  await store.load();
  const seen = [];
  const off = store.onChange((s) => seen.push(s.stars.slice()));
  const p = store.update((d) => { d.stars.push("NVDA"); d.extra = "nope"; });
  assert.deepEqual(store.get().stars, ["NVDA"], "visible before the server answers");
  assert.deepEqual(seen, [["NVDA"]]);
  await p;
  assert.equal(srv.puts.length, 1);
  assert.deepEqual(Object.keys(srv.puts[0]).sort(), ["positions", "settings", "stars", "updated_at", "v"]);
  assert.equal(typeof srv.puts[0].updated_at, "string");
  assert.deepEqual(JSON.parse(ls.getItem("trader.state")).stars, ["NVDA"]);
  assert.equal(store.pending(), false);
  off();
  await store.update((d) => { d.stars = []; });
  assert.equal(seen.length, 1, "unsubscribed");
});

test("a failed PUT keeps the change locally and syncs it on the next load", async () => {
  memoryStorage();
  let srv = server({ doc: { v: 1, settings: {}, positions: [], stars: [] }, failPut: true });
  let store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.account = 4321; });
  assert.equal(store.get().settings.account, 4321);
  assert.equal(store.pending(), true);
  // app restarts, server reachable again but still holds the old doc
  srv = server({ doc: { v: 1, settings: { account: 1000 }, positions: [], stars: [] } });
  store = await fresh();
  const st = await store.load();
  assert.equal(st.settings.account, 4321, "local unsynced change wins");
  await store.flush();
  assert.equal(srv.puts.length, 1);
  assert.equal(srv.puts[0].settings.account, 4321);
  assert.equal(store.pending(), false);
});

test("quick successive updates coalesce into ordered PUTs ending with the latest doc", async () => {
  memoryStorage();
  const srv = server({ doc: { v: 1, settings: {}, positions: [], stars: [] } });
  const store = await fresh();
  await store.load();
  await Promise.all([
    store.update((d) => { d.stars.push("A"); }),
    store.update((d) => { d.stars.push("B"); }),
    store.update((d) => { d.stars.push("C"); }),
  ]);
  assert.deepEqual(store.get().stars, ["A", "B", "C"]);
  assert.deepEqual(srv.puts.at(-1).stars, ["A", "B", "C"]);
  assert.ok(srv.puts.length <= 3);
});

test("toggleStar adds and removes", async () => {
  memoryStorage();
  server({});
  const store = await fresh();
  await store.load();
  await store.toggleStar("GC=F");
  assert.equal(store.isStarred("GC=F"), true);
  await store.toggleStar("GC=F");
  assert.equal(store.isStarred("GC=F"), false);
});

test("a broken localStorage never breaks the store", async () => {
  Object.defineProperty(globalThis, "localStorage", {
    get() { throw new Error("SecurityError"); }, configurable: true,
  });
  server({ down: true });
  const store = await fresh();
  const st = await store.load();
  assert.equal(st.settings.account, 1000);
  await store.update((d) => { d.stars.push("NVDA"); });
  assert.deepEqual(store.get().stars, ["NVDA"]);
  delete globalThis.localStorage;
});

// Capture console.warn while fn runs.
async function warnings(fn) {
  const seen = [];
  const orig = console.warn;
  console.warn = (...a) => seen.push(a.map(String).join(" "));
  try { await fn(); } finally { console.warn = orig; }
  return seen;
}

test("settings numbers must be finite: strings and NaN keep the old value and warn", async () => {
  memoryStorage();
  server({ doc: { v: 1, settings: { account: 2000, risk_pct: 1.5 }, positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: 120 }], stars: [] } });
  const store = await fresh();
  await store.load();
  const w = await warnings(() => store.update((d) => {
    d.settings.account = "5000";
    d.settings.risk_pct = NaN;
    d.positions[0].stop = "x";
  }));
  const st = store.get();
  assert.equal(st.settings.account, 2000);
  assert.equal(st.settings.risk_pct, 1.5);
  assert.equal(st.positions[0].stop, 120, "an invalid stop keeps the old one");
  assert.equal(w.length, 3, w.join("\n"));
  await store.update((d) => { d.settings.account = 2500.5; d.settings.risk_pct = 0.25; d.positions[0].stop = null; });
  assert.equal(store.get().settings.account, 2500.5);
  assert.equal(store.get().settings.risk_pct, 0.25);
  assert.equal(store.get().positions[0].stop, null, "null stop is allowed");
});

test("update() refuses new or changed positions the server would reject", async () => {
  memoryStorage();
  server({ doc: { v: 1, settings: {}, positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: 120, date: "2026-12-01" }], stars: [] } });
  const store = await fresh();
  await store.load();
  const before = JSON.stringify(store.get());
  const bad = [
    (d) => { d.positions[0].entry = "131,5"; },
    (d) => { d.positions[0].qty = NaN; },
    (d) => { d.positions[0].entry = null; },
    (d) => { d.positions.push({ id: "p2", symbol: "SAP.DE", entry: "abc", qty: 3, stop: null }); },
    (d) => { d.positions.push({ id: "p3", symbol: "SAP.DE", qty: 3 }); },
    (d) => { d.positions.push({ symbol: "SAP.DE", entry: 190, qty: 3 }); },
    (d) => { d.positions.push({ id: "", symbol: "SAP.DE", entry: 190, qty: 3 }); },
    (d) => { d.positions.push({ id: "p4", symbol: "", entry: 190, qty: 3 }); },
  ];
  for (const m of bad) await assert.rejects(store.update(m), { message: "poziție invalidă" });
  assert.equal(JSON.stringify(store.get()), before, "nothing changed");
  assert.equal(store.pending(), false);
});

test("update() refuses a vehicle the server would reject: nothing is sent and the server keeps the position", async () => {
  memoryStorage();
  const p1 = { id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: 120, date: "2026-12-01" };
  const srv = server({ doc: { v: 1, settings: {}, positions: [p1], stars: [], updated_at: T1 } });
  const store = await fresh();
  await store.load();
  const before = JSON.stringify(store.get());
  // One-line slips such as `cb.checked && "cfd"` (false), null or "CFD": a position like that would be left out of the
  // PUT body, and the server would store the document without it.
  for (const vehicle of [null, true, false, "CFD", "", 1]) {
    await assert.rejects(store.update((d) => { d.positions[0].vehicle = vehicle; }), { message: "poziție invalidă" }, `changed: ${vehicle}`);
    await assert.rejects(store.update((d) => { d.positions.push({ id: "p2", symbol: "SAP.DE", entry: 190, qty: 3, stop: null, vehicle }); }),
      { message: "poziție invalidă" }, `new: ${vehicle}`);
  }
  assert.equal(JSON.stringify(store.get()), before, "nothing changed");
  assert.equal(store.pending(), false);
  assert.equal(srv.puts.length, 0, "nothing sent");
  assert.deepEqual(srv.doc.positions, [p1], "the server copy is intact");
  await store.update((d) => {
    d.positions[0].vehicle = "cfd";
    d.positions.push({ id: "p2", symbol: "SAP.DE", entry: 190, qty: 3, stop: null, vehicle: "real" });
  });
  assert.deepEqual(srv.puts.at(-1).positions.map((p) => [p.id, p.vehicle]), [["p1", "cfd"], ["p2", "real"]], "real and cfd are sent");
  await store.update((d) => { delete d.positions[0].vehicle; d.positions[1].vehicle = undefined; });
  assert.deepEqual(srv.doc.positions.map((p) => [p.id, "vehicle" in p]), [["p1", false], ["p2", false]], "an absent vehicle (a real position) is fine");
});

test("normalize: date defaults to today in Bucharest, an invalid t1 is dropped, stars unique and capped", async () => {
  memoryStorage();
  server({});
  const store = await fresh();
  await store.load();
  const w = await warnings(() => store.update((d) => {
    d.positions.push({ id: "p1", symbol: "NVDA", entry: 130, qty: 2, t1: "156" });
    d.positions.push({ id: "p2", symbol: "AAPL", entry: 340, qty: 1, t1: 360.5, stop: null, date: "2026-12-01" });
    d.stars = [...Array.from({ length: 520 }, (_, i) => `S${i}`), "S1", "S2"];
  }));
  const [p1, p2] = store.get().positions;
  assert.match(p1.date, /^\d{4}-\d{2}-\d{2}$/);
  const now = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Bucharest" }).format(new Date());
  assert.equal(p1.date, now, "today in Bucharest");
  assert.equal("t1" in p1, false, "invalid t1 dropped");
  assert.equal(p1.stop, null);
  assert.equal(p2.t1, 360.5);
  assert.equal(p2.date, "2026-12-01");
  assert.equal(store.get().stars.length, 500);
  assert.equal(new Set(store.get().stars).size, 500);
  assert.ok(w.length >= 2, w.join("\n"));
});

test("stored invalid positions stay on this device, are listed and never sent", async () => {
  memoryStorage({
    "trader.state": JSON.stringify({ v: 1, settings: {}, stars: [], positions: [
      { id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: null, date: "2026-12-01" },
      { id: "old", symbol: "KO", entry: null, qty: 3, stop: null, date: "2026-11-01" },
    ] }),
  });
  const srv = scriptedServer({ v: 1, settings: {}, positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: null, date: "2026-12-01" }], stars: [], updated_at: T1 }, []);
  const store = await fresh();
  const w = await warnings(() => store.loadLocal());
  assert.equal(w.length, 1, "warned once");
  assert.deepEqual(store.invalid().map((p) => p.id), ["old"]);
  assert.match(store.invalid()[0].problem, /prețul de intrare/);
  await store.load();
  assert.deepEqual(store.get().positions.map((p) => p.id), ["p1", "old"], "kept after the server doc replaced the mirror");
  await store.toggleStar("NVDA");
  assert.deepEqual(srv.puts[0].body.positions.map((p) => p.id), ["p1"], "never sent");
  assert.deepEqual(store.get().positions.map((p) => p.id), ["p1", "old"]);
  assert.equal(store.pending(), false);
  await store.update((d) => { d.positions = d.positions.filter((p) => p.id !== "old"); });
  assert.deepEqual(store.invalid(), [], "the owner can delete it");
});

test("onChange({signal}) unsubscribes when the signal aborts", async () => {
  memoryStorage();
  server({});
  const store = await fresh();
  await store.load();
  const ac = new AbortController();
  let calls = 0;
  store.onChange(() => { calls += 1; }, { signal: ac.signal });
  await store.toggleStar("NVDA");
  ac.abort();
  await store.toggleStar("AAPL");
  assert.equal(calls, 1);
  let late = 0;
  store.onChange(() => { late += 1; }, { signal: ac.signal });
  await store.toggleStar("MSFT");
  assert.equal(late, 0, "an already aborted signal never subscribes");
});

test("loadLocal reads the mirror synchronously, load() reconciles later", async () => {
  memoryStorage({ "trader.state": JSON.stringify({ v: 1, settings: { account: 777 }, positions: [], stars: ["GC=F"] }) });
  const srv = server({ doc: { v: 1, settings: { account: 888 }, positions: [], stars: ["GC=F"], updated_at: "2026-12-07T10:00:00Z" } });
  let fetches = 0;
  const realFetch = globalThis.fetch;
  globalThis.fetch = (...a) => { fetches += 1; return realFetch(...a); };
  const store = await fresh();
  const st = store.loadLocal();
  assert.equal(st.settings.account, 777);
  assert.equal(fetches, 0, "no network for the first paint");
  const seen = [];
  store.onChange((s) => seen.push(s.settings.account));
  await store.load();
  assert.equal(store.get().settings.account, 888, "server wins when nothing is pending");
  assert.deepEqual(seen, [888]);
  assert.equal(srv.puts.length, 0);
});

// Device A starts from server doc v1, saves offline (pending); meanwhile device B saves v2.
async function offlineEditsThenReload({ v1, v2, edit }) {
  memoryStorage();
  let srv = server({ doc: v1, failPut: true });
  let store = await fresh();
  await store.load();
  await edit(store);
  assert.equal(store.pending(), true);
  srv = server({ doc: v2 });
  store = await fresh();
  await store.load();
  return { store, srv };
}

test("merge on load: local edits and deletions win, other devices' additions survive", async () => {
  const v1 = {
    v: 1, settings: { account: 1000 }, updated_at: "2026-12-07T10:00:00Z", stars: ["NVDA", "GC=F"],
    positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2 }, { id: "p2", symbol: "SAP.DE", entry: 190, qty: 1 }],
  };
  const v2 = {
    v: 1, settings: { account: 999 }, updated_at: "2026-12-07T11:00:00Z", stars: ["NVDA", "GC=F", "AAPL"],
    positions: [{ id: "p1", symbol: "NVDA", entry: 128, qty: 2 }, { id: "p2", symbol: "SAP.DE", entry: 190, qty: 1 },
      { id: "p4", symbol: "TLV.RO", entry: 36, qty: 10 }],
  };
  const { store, srv } = await offlineEditsThenReload({
    v1, v2,
    edit: async (s) => {
      await s.update((d) => {
        d.positions[0].entry = 131; // edit p1
        d.positions.splice(1, 1); // delete p2
        d.positions.push({ id: "p3", symbol: "ASML.AS", entry: 1180, qty: 0.5 }); // add p3
        d.settings.account = 5000;
      });
      await s.toggleStar("GC=F"); // un-star
      await s.toggleStar("SAP.DE"); // star
    },
  });
  const st = store.get();
  const byId = Object.fromEntries(st.positions.map((p) => [p.id, p]));
  assert.equal(byId.p1.entry, 131, "local edit wins on the same id");
  assert.equal(byId.p2, undefined, "local deletion is not resurrected");
  assert.equal(byId.p3.symbol, "ASML.AS", "local addition kept");
  assert.equal(byId.p4.symbol, "TLV.RO", "other device's addition kept");
  assert.deepEqual([...st.stars].sort(), ["AAPL", "NVDA", "SAP.DE"], "union minus local un-stars");
  assert.equal(st.settings.account, 5000, "settings: local");
  assert.equal(srv.puts.length, 1, "merged document pushed");
  assert.deepEqual(srv.puts[0].positions.map((p) => p.id).sort(), ["p1", "p3", "p4"]);
  assert.equal(store.pending(), false);
});

test("merge on load keeps other devices' edits and deletions of positions this device didn't touch", async () => {
  const v1 = {
    v: 1, settings: {}, updated_at: "2026-12-07T10:00:00Z", stars: ["NVDA"],
    positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: null }, { id: "p5", symbol: "KO", entry: 70, qty: 3 }],
  };
  const v2 = {
    v: 1, settings: {}, updated_at: "2026-12-07T11:00:00Z", stars: [],
    positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: 125 }],
  };
  const { store } = await offlineEditsThenReload({
    v1, v2, edit: (s) => s.update((d) => { d.settings.risk_pct = 0.5; }),
  });
  const st = store.get();
  assert.equal(st.positions.length, 1, "p5 deleted elsewhere stays deleted");
  assert.equal(st.positions[0].stop, 125, "p1 edited elsewhere keeps that edit");
  assert.deepEqual(st.stars, [], "un-starred elsewhere stays un-starred");
  assert.equal(st.settings.risk_pct, 0.5);
});

test("no merge when the server did not change since the pending edits started", async () => {
  const v1 = { v: 1, settings: {}, updated_at: "2026-12-07T10:00:00Z", stars: [], positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2 }] };
  const { store, srv } = await offlineEditsThenReload({
    v1, v2: v1, edit: (s) => s.update((d) => { d.positions = []; d.stars = ["AAPL"]; }),
  });
  assert.deepEqual(store.get().positions, []);
  assert.deepEqual(store.get().stars, ["AAPL"]);
  assert.equal(srv.puts.length, 1);
});

test("pending changes saved before merge bookkeeping existed merge as union", async () => {
  memoryStorage({
    "trader.state": JSON.stringify({ v: 1, settings: { account: 3000 }, stars: ["NVDA"], positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2 }] }),
    "trader.state.dirty": "1",
  });
  const srv = server({ doc: { v: 1, settings: { account: 1000 }, updated_at: "2026-12-07T11:00:00Z", stars: ["AAPL"],
    positions: [{ id: "p9", symbol: "KO", entry: 70, qty: 1 }] } });
  const store = await fresh();
  await store.load();
  const st = store.get();
  assert.deepEqual(st.positions.map((p) => p.id).sort(), ["p1", "p9"]);
  assert.deepEqual([...st.stars].sort(), ["AAPL", "NVDA"]);
  assert.equal(st.settings.account, 3000);
  assert.equal(srv.puts.length, 1);
});

// Scripted /api/state: GET returns `doc`; each PUT takes the next scripted reply.
function scriptedServer(doc, putReplies) {
  const s = { doc, puts: [] };
  globalThis.fetch = async (url, opts = {}) => {
    if (url !== "/api/state") return new Response("", { status: 404 });
    if (opts.method === "PUT") {
      s.puts.push({ base: opts.headers?.["X-Base-Updated-At"], body: JSON.parse(opts.body) });
      const r = putReplies.shift() ?? { status: 200, body: { ok: true, updated_at: "2026-12-07T23:59:00Z" } };
      return new Response(JSON.stringify(r.body), { status: r.status });
    }
    if (s.doc === undefined) return new Response("", { status: 404 });
    return new Response(JSON.stringify(s.doc), { status: 200 });
  };
  return s;
}

const T1 = "2026-12-07T10:00:00Z";
const T2 = "2026-12-07T11:00:00Z";
const T3 = "2026-12-07T12:00:00Z";
const T4 = "2026-12-07T13:00:00Z";
const v1 = {
  v: 1, settings: { account: 1000 }, updated_at: T1, stars: ["NVDA", "GC=F"],
  positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2 }, { id: "p2", symbol: "SAP.DE", entry: 190, qty: 1 }],
};
const v2 = {
  v: 1, settings: { account: 999 }, updated_at: T2, stars: ["NVDA", "GC=F", "AAPL"],
  positions: [{ id: "p1", symbol: "NVDA", entry: 128, qty: 2 }, { id: "p2", symbol: "SAP.DE", entry: 190, qty: 1 },
    { id: "p4", symbol: "TLV.RO", entry: 36, qty: 10 }],
};
const conflict = (state) => ({ status: 409, body: { error: "conflict", state } });

test("PUT sends X-Base-Updated-At; a 409 merges onto the server doc and retries once", async () => {
  memoryStorage();
  const srv = scriptedServer(v1, [conflict(v2), { status: 200, body: { ok: true, updated_at: T3 } }]);
  const store = await fresh();
  await store.load();
  const reasons = [];
  store.onChange((_s, info) => reasons.push(info.reason));
  await store.update((d) => {
    d.positions[0].entry = 131;
    d.positions.splice(1, 1);
    d.positions.push({ id: "p3", symbol: "ASML.AS", entry: 1180, qty: 0.5 });
    d.stars = ["NVDA", "SAP.DE"]; // un-star GC=F, star SAP.DE
    d.settings.account = 5000;
  });
  assert.equal(srv.puts.length, 2);
  assert.equal(srv.puts[0].base, T1, "first PUT is based on the doc we loaded");
  assert.equal(srv.puts[1].base, T2, "retry is based on the doc the 409 returned");
  const body = srv.puts[1].body;
  const byId = Object.fromEntries(body.positions.map((p) => [p.id, p]));
  assert.deepEqual(Object.keys(byId).sort(), ["p1", "p3", "p4"]);
  assert.equal(byId.p1.entry, 131, "local edit wins on the same id");
  assert.equal(byId.p4.symbol, "TLV.RO", "the other device's position survives");
  assert.deepEqual([...body.stars].sort(), ["AAPL", "NVDA", "SAP.DE"]);
  assert.equal(body.settings.account, 5000);
  assert.equal(store.pending(), false);
  assert.deepEqual(store.get().positions.map((p) => p.id).sort(), ["p1", "p3", "p4"], "merged state is shown");
  assert.ok(reasons.includes("merge"), "listeners hear about the merge");
  assert.equal(store.get().updated_at, T3);
  await store.toggleStar("MSFT");
  assert.equal(srv.puts[2].base, T3, "the success updated_at is the next base");
});

test("a second conflict keeps the changes pending; the next flush tries again", async () => {
  memoryStorage();
  const v3 = { ...v2, updated_at: T3, stars: ["NVDA"] };
  const srv = scriptedServer(v1, [conflict(v2), conflict(v3)]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.risk_pct = 0.5; });
  assert.equal(srv.puts.length, 2);
  assert.equal(store.pending(), true, "two conflicts in a row: still pending");
  assert.equal(store.get().settings.risk_pct, 0.5);
  const v4 = { ...v3, updated_at: T4 };
  const srv2 = scriptedServer(v4, [conflict(v4), { status: 200, body: { ok: true, updated_at: "2026-12-07T14:00:00Z" } }]);
  assert.equal(await store.flush(), true);
  assert.equal(srv2.puts[0].base, T2, "still based on the last doc merged in");
  assert.equal(srv2.puts[1].base, T4);
  assert.equal(srv2.puts[1].body.settings.risk_pct, 0.5);
  assert.deepEqual(srv2.puts[1].body.stars, ["NVDA"], "the newest server stars are kept");
  assert.equal(store.pending(), false);
});

test("X-Base-Updated-At is empty when no server document was ever seen", async () => {
  memoryStorage();
  const srv = scriptedServer(undefined, [{ status: 200, body: { ok: true, updated_at: T1 } }]);
  const store = await fresh();
  await store.load();
  await store.toggleStar("NVDA");
  assert.equal(srv.puts[0].base, "");
  await store.toggleStar("AAPL");
  assert.equal(srv.puts[1].base, T1);
});

test("a 400 stops retries until the next local change and keeps the server's message", async () => {
  memoryStorage();
  const srv = scriptedServer(v1, [
    { status: 400, body: { error: "positions[0].stop must be a number or null" } },
    { status: 200, body: { ok: true, updated_at: T2 } },
  ]);
  const store = await fresh();
  await store.load();
  const reasons = [];
  store.onChange((_s, info) => reasons.push(info.reason));
  await store.toggleStar("AAPL");
  assert.equal(srv.puts.length, 1);
  assert.equal(store.saveError(), "positions[0].stop must be a number or null");
  assert.ok(reasons.includes("save-error"));
  assert.equal(store.pending(), true);
  assert.equal(await store.flush(), false);
  await store.flush();
  assert.equal(srv.puts.length, 1, "no retry without a new local change");
  await store.toggleStar("MSFT");
  assert.equal(srv.puts.length, 2, "the next local change retries");
  assert.equal(store.saveError(), null, "cleared after a successful save");
  assert.equal(store.pending(), false);
});

test("a body that would fail the server's validation is not sent", async () => {
  memoryStorage();
  const srv = scriptedServer(v1, []);
  const store = await fresh();
  await store.load();
  const note = "x".repeat(2000);
  await store.update((d) => {
    for (let i = 0; i < 60; i++) d.positions.push({ id: `n${i}`, symbol: "KO", entry: 70, qty: 1, stop: null, note });
  });
  assert.equal(srv.puts.length, 0);
  assert.match(store.saveError(), /100 KB/);
  assert.equal(store.pending(), true);
});

test("merge keeps the server's settings when they didn't change on this device", async () => {
  const v2acc = { ...v1, updated_at: T2, settings: { account: 7777, currency: "RON" } };
  const { store, srv } = await offlineEditsThenReload({
    v1, v2: v2acc, edit: (s) => s.toggleStar("AAPL"),
  });
  assert.equal(store.get().settings.account, 7777, "the other device's account change survives");
  assert.equal(store.get().settings.currency, "RON");
  assert.ok(store.get().stars.includes("AAPL"));
  assert.equal(srv.puts.at(-1).settings.account, 7777);
});

test("a star then un-star, or an edit changed back, cancels out", async () => {
  const v2 = {
    ...v1, updated_at: T2, stars: ["NVDA"], // the other device un-starred GC=F
    positions: [{ id: "p1", symbol: "NVDA", entry: 130, qty: 2, stop: 125 }, { id: "p2", symbol: "SAP.DE", entry: 190, qty: 1 }],
  };
  const { store } = await offlineEditsThenReload({
    v1, v2,
    edit: async (s) => {
      await s.toggleStar("AAPL");
      await s.toggleStar("AAPL");
      await s.toggleStar("GC=F");
      await s.toggleStar("GC=F");
      await s.update((d) => { d.positions[0].qty = 5; });
      await s.update((d) => { d.positions[0].qty = 2; });
      await s.update((d) => { d.settings.risk_pct = 2; });
      await s.update((d) => { d.settings.risk_pct = 1; });
    },
  });
  const st = store.get();
  assert.deepEqual(st.stars, ["NVDA"], "no star change recorded here; the other device's un-star stays");
  assert.equal(st.positions.find((p) => p.id === "p1").stop, 125, "p1 unchanged here: the other device's edit wins");
});

test("a save reply without updated_at does not use the local edit time as base", async () => {
  memoryStorage();
  const srv = scriptedServer(v1, [{ status: 200, body: { ok: true } }]);
  const store = await fresh();
  await store.load();
  await store.toggleStar("AAPL");
  assert.equal(store.pending(), false);
  await store.toggleStar("MSFT");
  assert.equal(srv.puts[1].base, "", "unknown server version -> empty base, never the local clock");
});

test("reset() forgets state, pending changes and bookkeeping; in-flight saves are ignored", async () => {
  const ls = memoryStorage();
  let release;
  const s = { puts: 0 };
  globalThis.fetch = async (url, opts = {}) => {
    if (url !== "/api/state") return new Response("", { status: 404 });
    if (opts.method === "PUT") {
      s.puts += 1;
      await new Promise((r) => { release = r; });
      return new Response(JSON.stringify({ ok: true, updated_at: T3 }), { status: 200 });
    }
    return new Response(JSON.stringify(v1), { status: 200 });
  };
  const store = await fresh();
  await store.load();
  const reasons = [];
  store.onChange((_s, info) => reasons.push(info.reason));
  const saving = store.toggleStar("AAPL");
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(s.puts, 1);
  store.reset();
  assert.deepEqual(store.get().stars, []);
  assert.deepEqual(store.get().positions, []);
  assert.equal(store.pending(), false);
  assert.equal(ls.getItem("trader.state"), null);
  assert.equal(ls.getItem("trader.state.meta"), null);
  assert.equal(ls.getItem("trader.state.dirty"), null);
  release();
  await saving;
  assert.deepEqual(store.get().stars, [], "the in-flight result was ignored");
  assert.equal(store.get().updated_at, null);
  assert.equal(ls.getItem("trader.state"), null, "nothing written back");
  assert.ok(reasons.includes("reset"));
});

// ---- optional owner settings (cfd_ok, max_lev, acc_ccys, first_trade, cfd_ok_at) --------------

test("normalize(null) is still exactly the default document: no optional setting is inserted", async () => {
  const { normalize, defaultState } = await fresh();
  assert.deepEqual(normalize(null), defaultState());
});

test("normalize: an invalid max_lev keeps the previous valid value, or is dropped when there is none", async () => {
  const { normalize } = await fresh();
  let kept;
  const w1 = await warnings(() => { kept = normalize({ settings: { max_lev: 3 } }, { settings: { max_lev: 1.5 } }); });
  assert.equal(kept.settings.max_lev, 1.5);
  assert.equal(w1.length, 1, w1.join("\n"));
  let dropped;
  const w2 = await warnings(() => { dropped = normalize({ settings: { max_lev: 3 } }); });
  assert.equal("max_lev" in dropped.settings, false);
  assert.equal(w2.length, 1, w2.join("\n"));
  let invalidPrev;
  const w3 = await warnings(() => { invalidPrev = normalize({ settings: { max_lev: true } }, { settings: { max_lev: 5 } }); });
  assert.equal("max_lev" in invalidPrev.settings, false, "an invalid previous value is not kept either");
  assert.equal(w3.length, 1, w3.join("\n"));
});

test("normalize: acc_ccys is filtered to the allowed codes and deduplicated, in order", async () => {
  const { normalize } = await fresh();
  assert.deepEqual(normalize({ settings: { acc_ccys: ["USD", "usd", "USD", "EUR"] } }).settings.acc_ccys, ["USD", "EUR"]);
  assert.deepEqual(normalize({ settings: { acc_ccys: ["BTC", "RON", 1, null] } }).settings.acc_ccys, ["RON"]);
  const prev = { settings: { acc_ccys: ["EUR", "USD"] } };
  const w = await warnings(() => {
    assert.deepEqual(normalize({ settings: { acc_ccys: ["btc"] } }, prev).settings.acc_ccys, ["EUR", "USD"], "nothing left: the previous list");
    assert.deepEqual(normalize({ settings: { acc_ccys: "EUR" } }, prev).settings.acc_ccys, ["EUR", "USD"], "not a list: the previous list");
  });
  assert.equal(w.length, 2, w.join("\n"));
});

test("normalize never inserts an optional setting: absent stays absent, even when the previous document has it", async () => {
  const { normalize } = await fresh();
  const out = normalize({ v: 1, settings: { account: 1000 }, positions: [], stars: [] }, { settings: { cfd_ok: true } });
  assert.equal("cfd_ok" in out.settings, false);
  const all = { cfd_ok: true, max_lev: 2, acc_ccys: ["EUR", "USD", "RON"], first_trade: "2026-08-01", cfd_ok_at: "2026-11-20" };
  const none = normalize({ settings: { account: 1000 } }, { settings: { account: 1000, ...all } }).settings;
  for (const key of Object.keys(all)) assert.equal(key in none, false, key);
  const undef = normalize({ settings: { account: 1000, max_lev: undefined, cfd_ok_at: undefined } }, { settings: all }).settings;
  assert.equal("max_lev" in undef || "cfd_ok_at" in undef, false, "undefined counts as absent");
});

test("normalize keeps valid optional settings as they are, next to unknown keys", async () => {
  const { normalize } = await fresh();
  const all = { cfd_ok: false, max_lev: 1, acc_ccys: ["RON", "EUR"], first_trade: "2026-08-01", cfd_ok_at: "2026-11-20", note: "x" };
  const w = await warnings(() => {
    const s = normalize({ settings: { account: 2000, ...all } }).settings;
    for (const [key, value] of Object.entries(all)) assert.deepEqual(s[key], value, key);
    assert.equal(s.account, 2000);
  });
  assert.deepEqual(w, []);
});

const ok = (at) => ({ status: 200, body: { ok: true, updated_at: at } });
const ownerDoc = (settings, at) => ({ v: 1, settings, positions: [], stars: [], updated_at: at });

test("a stale phone does not bring CFDs back: on a 409 the settings merge per key", async () => {
  memoryStorage();
  const srv = scriptedServer(ownerDoc({ account: 1000, cfd_ok: true, max_lev: 2 }, T1), [
    conflict(ownerDoc({ account: 1000, cfd_ok: false }, T2)), ok(T3),
  ]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.risk_pct = 0.5; });
  assert.equal(srv.puts.length, 2);
  const sent = srv.puts[1].body.settings;
  assert.equal(sent.cfd_ok, false, "turned off on the other device: stays off");
  assert.equal("max_lev" in sent, false, "deleted on the other device: stays deleted");
  assert.equal(sent.risk_pct, 0.5, "the change made here is kept");
  assert.equal(store.get().settings.cfd_ok, false, "the merged settings are shown");
  assert.equal(store.pending(), false);
});

test("both sides changed cfd_ok: the merge keeps CFDs off and drops cfd_ok_at", async () => {
  memoryStorage();
  const srv = scriptedServer(ownerDoc({ account: 1000 }, T1), [conflict(ownerDoc({ account: 1000, cfd_ok: false }, T2)), ok(T3)]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.cfd_ok = true; d.settings.cfd_ok_at = "2026-12-08"; });
  const sent = srv.puts[1].body.settings;
  assert.equal(sent.cfd_ok, false);
  assert.equal("cfd_ok_at" in sent, false);
});

test("both sides changed max_lev: the merge keeps the lower", async () => {
  memoryStorage();
  const on = { account: 1000, cfd_ok: true, cfd_ok_at: "2026-11-20" };
  const srv = scriptedServer(ownerDoc({ ...on, max_lev: 1.5 }, T1), [conflict(ownerDoc({ ...on, max_lev: 1 }, T2)), ok(T3)]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.max_lev = 2; });
  const sent = srv.puts[1].body.settings;
  assert.equal(sent.max_lev, 1);
  assert.equal(sent.cfd_ok, true, "unchanged on both sides");
  assert.equal(sent.cfd_ok_at, "2026-11-20", "kept while CFDs stay on");
});

// One save that meets a 409: the server held `was`, this device edits its settings with `edit`, and the conflict
// brings `theirs`. Returns the settings of the retried PUT.
async function settingsAfterConflict(was, edit, theirs) {
  memoryStorage();
  const srv = scriptedServer(ownerDoc(was, T1), [conflict(ownerDoc(theirs, T2)), ok(T3)]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { edit(d.settings); });
  assert.equal(srv.puts.length, 2, "one conflict, one retry");
  return srv.puts[1].body.settings;
}

// The safer value must win whichever side holds it: the mirrors of the two tests above, with the safer value here.
test("both sides changed max_lev, the lower one here: the merge keeps it", async () => {
  const on = { account: 1000, cfd_ok: true, cfd_ok_at: "2026-11-20" };
  const sent = await settingsAfterConflict({ ...on, max_lev: 1.5 }, (s) => { s.max_lev = 1; }, { ...on, max_lev: 2 });
  assert.equal(sent.max_lev, 1);
});

test("both sides changed cfd_ok, switched off here: CFDs stay off and the other device's cfd_ok_at goes", async () => {
  const sent = await settingsAfterConflict({ account: 1000 }, (s) => { s.cfd_ok = false; },
    { account: 1000, cfd_ok: true, cfd_ok_at: "2026-12-07" });
  assert.equal(sent.cfd_ok, false);
  assert.equal("cfd_ok_at" in sent, false);
});

test("both sides switched CFDs on: the later cfd_ok_at wins (the longer cooling-off), whichever side set it", async () => {
  for (const [here, there] of [["2026-12-07", "2026-12-08"], ["2026-12-08", "2026-12-07"]]) {
    const sent = await settingsAfterConflict({ account: 1000 }, (s) => { s.cfd_ok = true; s.cfd_ok_at = here; },
      { account: 1000, cfd_ok: true, cfd_ok_at: there });
    assert.equal(sent.cfd_ok, true);
    assert.equal(sent.cfd_ok_at, "2026-12-08", `here ${here}, there ${there}`);
  }
});

test("max_lev deleted on one side and raised on the other: the merge keeps the default 1", async () => {
  const on = { account: 1000, cfd_ok: true, cfd_ok_at: "2026-11-20" };
  // The other device switched CFDs off and on again (Setări deletes max_lev when switching off).
  const deletedThere = await settingsAfterConflict({ ...on, max_lev: 1.5 }, (s) => { s.max_lev = 2; }, { ...on, cfd_ok_at: "2026-12-01" });
  assert.equal(deletedThere.max_lev, 1);
  const deletedHere = await settingsAfterConflict({ ...on, max_lev: 1.5 }, (s) => { delete s.max_lev; }, { ...on, max_lev: 2 });
  assert.equal(deletedHere.max_lev, 1);
});

test("cfd_ok deleted here and switched on elsewhere: CFDs do not come on", async () => {
  const sent = await settingsAfterConflict({ account: 1000, cfd_ok: false }, (s) => { delete s.cfd_ok; },
    { account: 1000, cfd_ok: true, cfd_ok_at: "2026-12-08" });
  assert.notEqual(sent.cfd_ok, true);
  assert.equal("cfd_ok_at" in sent, false);
});

test("a key deleted on both sides stays deleted: the merge inserts no default", async () => {
  // Both devices switched CFDs off the way Setări does: cfd_ok false, max_lev and cfd_ok_at deleted.
  const off = (s) => { s.cfd_ok = false; delete s.max_lev; delete s.cfd_ok_at; };
  const sent = await settingsAfterConflict({ account: 1000, cfd_ok: true, max_lev: 2, cfd_ok_at: "2026-11-20" }, off,
    { account: 1000, cfd_ok: false });
  assert.equal(sent.cfd_ok, false);
  assert.equal("max_lev" in sent, false, "not written back as 1");
  assert.equal("cfd_ok_at" in sent, false);
  const gone = await settingsAfterConflict({ account: 1000, cfd_ok: true }, (s) => { delete s.cfd_ok; }, { account: 1000 });
  assert.equal("cfd_ok" in gone, false, "not written back as false");
});

test("CFDs switched off elsewhere drop the cfd_ok_at this device set, whichever side changed it", async () => {
  memoryStorage();
  const srv = scriptedServer(ownerDoc({ account: 1000, cfd_ok: true, cfd_ok_at: "2026-11-20" }, T1), [
    conflict(ownerDoc({ account: 1000, cfd_ok: false }, T2)), ok(T3),
  ]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.cfd_ok_at = "2026-12-08"; });
  const sent = srv.puts[1].body.settings;
  assert.equal(sent.cfd_ok, false);
  assert.equal("cfd_ok_at" in sent, false);
});

test("settings changed only elsewhere are taken key by key; keys changed here win", async () => {
  memoryStorage();
  const srv = scriptedServer(ownerDoc({ account: 1000, currency: "EUR", risk_pct: 1 }, T1), [
    conflict(ownerDoc({ account: 3000, currency: "RON", risk_pct: 0.5, acc_ccys: ["RON", "EUR"] }, T2)), ok(T3),
  ]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.account = 2500; d.settings.first_trade = "2026-12-01"; });
  const sent = srv.puts[1].body.settings;
  assert.equal(sent.account, 2500, "changed on both sides: this device's value");
  assert.equal(sent.currency, "EUR", "the amount entered here keeps this device's currency, not the one chosen elsewhere");
  assert.equal(sent.risk_pct, 0.5, "changed elsewhere only");
  assert.deepEqual(sent.acc_ccys, ["RON", "EUR"], "added elsewhere");
  assert.equal(sent.first_trade, "2026-12-01", "added here");
});

// An amount only means something in its currency: a per-key mix would size every position on a sum neither device held.
test("on a 409 account and currency merge as one unit: this device's pair when either changed here, else the server's", async () => {
  const was = { account: 5000, currency: "RON" };
  const laptop = { account: 1000, currency: "EUR" }; // the other device switched to EUR and entered the same money in euros
  const amountHere = await settingsAfterConflict(was, (s) => { s.account = 5500; }, laptop);
  assert.deepEqual([amountHere.account, amountHere.currency], [5500, "RON"], "the amount changed here keeps its currency");
  const currencyHere = await settingsAfterConflict(was, (s) => { s.currency = "EUR"; }, { account: 5500, currency: "RON" });
  assert.deepEqual([currencyHere.account, currencyHere.currency], [5000, "EUR"], "the currency changed here keeps its amount");
  const neither = await settingsAfterConflict(was, (s) => { s.risk_pct = 0.5; }, laptop);
  assert.deepEqual([neither.account, neither.currency, neither.risk_pct], [1000, "EUR", 0.5], "unchanged here: the server's pair, whole");
});

test("merge on load: an account changed offline is never paired with the currency another device chose", async () => {
  const { store, srv } = await offlineEditsThenReload({
    v1: ownerDoc({ account: 5000, currency: "RON" }, T1),
    v2: ownerDoc({ account: 1000, currency: "EUR" }, T2),
    edit: (s) => s.update((d) => { d.settings.account = 5500; }),
  });
  assert.equal(srv.puts.length, 1, "merged document pushed");
  assert.deepEqual([srv.puts[0].settings.account, srv.puts[0].settings.currency], [5500, "RON"]);
  assert.deepEqual([store.get().settings.account, store.get().settings.currency], [5500, "RON"], "the app shows the same pair");
  assert.equal(store.pending(), false);
});

test("the per-key merge treats keys like __proto__ and constructor as plain keys", async () => {
  memoryStorage();
  const base = JSON.parse('{"account": 1000, "__proto__": {"x": 1}}');
  const remote = JSON.parse('{"account": 1000, "__proto__": {"x": 2}, "constructor": "elsewhere"}');
  const srv = scriptedServer(ownerDoc(base, T1), [conflict(ownerDoc(remote, T2)), ok(T3)]);
  const store = await fresh();
  await store.load();
  await store.update((d) => { d.settings.risk_pct = 0.5; });
  const sent = srv.puts[1].body.settings;
  assert.deepEqual(sent.__proto__, { x: 2 }, "changed elsewhere only: the server's value, as an own key");
  assert.equal(sent.constructor, "elsewhere");
  assert.equal(Object.getPrototypeOf(store.get().settings), Object.prototype);
  assert.equal(sent.risk_pct, 0.5);
});

test("old bookkeeping (all pending) keeps today's whole-settings rule", async () => {
  memoryStorage({
    "trader.state": JSON.stringify({ v: 1, settings: { account: 3000, cfd_ok: true, max_lev: 2 }, stars: [], positions: [] }),
    "trader.state.dirty": "1",
  });
  const srv = server({ doc: { v: 1, settings: { account: 1000, cfd_ok: false }, updated_at: T2, stars: [], positions: [] } });
  const store = await fresh();
  await store.load();
  assert.equal(srv.puts.length, 1);
  assert.equal(srv.puts[0].settings.account, 3000);
  assert.equal(srv.puts[0].settings.cfd_ok, true);
  assert.equal(srv.puts[0].settings.max_lev, 2);
});
