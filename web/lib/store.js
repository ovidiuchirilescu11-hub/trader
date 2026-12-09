// Owner state (settings, positions, stars): server document mirrored in localStorage.
// Updates are optimistic: the new state is visible (and listeners run) immediately, then
// PUT /api/state follows. If the PUT fails the change stays on this device ("pending")
// and is pushed on the next successful load/flush. No browser access at import time.
//
// Boot: loadLocal() (sync, from the mirror) for the first paint, then load() reconciles
// with the server in the background. Pending changes are the difference between the local
// state and the server document they started from (kept in the sync bookkeeping), so a
// star then un-star, or an edit changed back, cancels out. When the server document
// changed meanwhile (load, or a 409 on PUT) the pending changes are merged onto it:
//   positions: by id; positions added/edited here win, positions deleted here stay deleted,
//              the server's version is kept for everything this device didn't change
//   stars:     server stars + stars added here − stars removed here
//   settings:  per key; a key changed here keeps this device's value, every other key takes
//              the server's. account and currency count as one key: both come from the same
//              device. When both sides changed cfd_ok, max_lev or cfd_ok_at to different
//              values the safer value wins, and cfd_ok_at goes whenever the merged cfd_ok is
//              not true.
//              (Pending changes from before this bookkeeping: this device's settings, whole.)
//
// Every PUT body passes the server's validation (statecheck.js). Positions already stored
// with invalid data stay on this device only (store.invalid()) and are never sent. A 400
// stops retries until the next local change; store.saveError() holds the server's message.
import * as api from "./api.js";
import { partsRo } from "./format.js";
import { isValidPosition, positionProblem, settingProblem, stateProblem, MAX_STARS, SETTING_CCYS } from "./statecheck.js";

const KEY = "trader.state";
const DIRTY_KEY = "trader.state.dirty";
const META_KEY = "trader.state.meta";
const CURRENCIES = ["EUR", "RON", "USD"];
const ALERT_TYPES = ["entry", "stop", "target", "move", "news", "event", "trend"];
// Optional settings (execution tips): absent means the default, which only tips.js applies.
const OPTIONAL_SETTINGS = ["cfd_ok", "max_lev", "acc_ccys", "first_trade", "cfd_ok_at"];

/** Default document, as in the data schema. */
export function defaultState() {
  return {
    v: 1,
    settings: {
      account: 1000,
      currency: "EUR",
      risk_pct: 1.0,
      alerts: { telegram: true, quiet_from: "00:00", quiet_to: "07:00", types: [...ALERT_TYPES] },
    },
    positions: [],
    stars: [],
    updated_at: null,
  };
}

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const finite = (x) => typeof x === "number" && Number.isFinite(x);
const nonEmpty = (x) => typeof x === "string" && x.length > 0;
const str = (x) => (typeof x === "string" ? x : null);
const hhmm = (x, d) => (typeof x === "string" && /^\d{2}:\d{2}$/.test(x) ? x : d);

/** New position id. */
export function newId() {
  return "p" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

// Today on the Bucharest calendar, YYYY-MM-DD (default purchase date).
function todayRo() {
  const p = partsRo(Date.now());
  return `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`;
}

// JSON with sorted keys: comparisons that don't depend on property order.
function stable(x) {
  if (Array.isArray(x)) return `[${x.map(stable).join(",")}]`;
  if (isObj(x)) return `{${Object.keys(x).sort().map((k) => `${JSON.stringify(k)}:${stable(x[k])}`).join(",")}}`;
  return JSON.stringify(x) ?? "null";
}

// Numbers must be finite numbers: a string, NaN or an out-of-range value keeps the old
// value (and warns), so a bad input can never corrupt the saved document.
function numSetting(obj, key, ok, old, label) {
  if (obj[key] === undefined) return old;
  const v = obj[key];
  if (finite(v) && ok(v)) return v;
  console.warn(`Stare: ${label} trebuie să fie un număr valid; rămâne ${old}.`, v);
  return old;
}

function posNum(p, key, old) {
  const v = p[key];
  if (v === undefined) return old?.[key] ?? null;
  if (v === null || finite(v)) return v;
  const keep = old?.[key] ?? null;
  console.warn(`Stare: ${key} pentru ${p.symbol} trebuie să fie un număr; rămâne ${keep}.`, v);
  return keep;
}

function normPosition(p, oldById) {
  if (!isObj(p) || !nonEmpty(p.symbol)) return null;
  const id = nonEmpty(p.id) ? p.id : newId();
  const old = oldById.get(id);
  const out = {
    ...p,
    id,
    symbol: p.symbol,
    entry: posNum(p, "entry", old),
    qty: posNum(p, "qty", old),
    date: typeof p.date === "string" ? p.date : typeof old?.date === "string" ? old.date : todayRo(),
    stop: posNum(p, "stop", old),
  };
  if (Object.hasOwn(out, "t1") && !(out.t1 === null || finite(out.t1))) {
    console.warn(`Stare: ținta (t1) pentru ${p.symbol} nu e un număr; o scot.`, out.t1);
    delete out.t1;
  }
  return out;
}

// The optional settings in `out` (a copy of s): an absent key stays absent (never read from
// prev); acc_ccys is first filtered to the allowed codes and deduplicated, in order; a valid
// value is kept; an invalid one takes prev's value when that is valid, otherwise it is dropped.
function optionalSettings(out, s, ps) {
  for (const k of OPTIONAL_SETTINGS) {
    let v = Object.hasOwn(s, k) ? s[k] : undefined;
    if (v === undefined) {
      delete out[k];
      continue;
    }
    if (k === "acc_ccys" && Array.isArray(v)) v = [...new Set(v.filter((c) => SETTING_CCYS.includes(c)))];
    if (settingProblem(k, v) === null) {
      out[k] = v;
      continue;
    }
    const old = Object.hasOwn(ps, k) ? ps[k] : undefined;
    if (old !== undefined && settingProblem(k, old) === null) {
      console.warn(`Stare: setarea ${k} nu e validă; rămâne ${JSON.stringify(old)}.`, s[k]);
      out[k] = Array.isArray(old) ? [...old] : old;
    } else {
      console.warn(`Stare: setarea ${k} nu e validă; o scot.`, s[k]);
      delete out[k];
    }
  }
  return out;
}

/**
 * Any input -> a valid state document with only the schema's top-level keys.
 * prev (optional): the document being replaced; its values are kept for invalid numbers
 * and invalid optional settings (an absent optional setting is never taken from it).
 * Guarantees: date is a string (today in Bucharest when missing), stop is a number or null,
 * an invalid t1 is dropped, stars are unique and at most 500, the optional settings
 * (cfd_ok, max_lev, acc_ccys, first_trade, cfd_ok_at) are absent or valid. Positions with an
 * invalid entry/qty are kept as they are (see invalid()).
 */
export function normalize(doc, prev) {
  const def = defaultState();
  const base = isObj(prev) ? prev : def;
  const ps = isObj(base.settings) ? base.settings : def.settings;
  const pa = isObj(ps.alerts) ? ps.alerts : def.settings.alerts;
  const d = isObj(doc) ? doc : {};
  const s = isObj(d.settings) ? d.settings : {};
  const a = isObj(s.alerts) ? s.alerts : {};
  const oldById = new Map((Array.isArray(base.positions) ? base.positions : []).filter(isObj).map((p) => [p.id, p]));
  let stars = Array.isArray(d.stars) ? [...new Set(d.stars.filter((x) => nonEmpty(x)))] : [];
  if (stars.length > MAX_STARS) {
    console.warn(`Stare: cel mult ${MAX_STARS} de favorite; le păstrez pe primele.`);
    stars = stars.slice(0, MAX_STARS);
  }
  return {
    v: 1,
    settings: optionalSettings({
      ...s,
      account: numSetting(s, "account", (x) => x > 0, finite(ps.account) ? ps.account : def.settings.account, "suma din cont"),
      currency: CURRENCIES.includes(s.currency) ? s.currency : CURRENCIES.includes(ps.currency) ? ps.currency : def.settings.currency,
      risk_pct: numSetting(s, "risk_pct", (x) => x > 0 && x <= 100, finite(ps.risk_pct) ? ps.risk_pct : def.settings.risk_pct, "riscul (%)"),
      alerts: {
        ...a,
        telegram: typeof a.telegram === "boolean" ? a.telegram : typeof pa.telegram === "boolean" ? pa.telegram : def.settings.alerts.telegram,
        quiet_from: hhmm(a.quiet_from, hhmm(pa.quiet_from, def.settings.alerts.quiet_from)),
        quiet_to: hhmm(a.quiet_to, hhmm(pa.quiet_to, def.settings.alerts.quiet_to)),
        types: Array.isArray(a.types) ? a.types.filter((t) => typeof t === "string")
          : Array.isArray(pa.types) ? [...pa.types] : def.settings.alerts.types,
      },
    }, s, ps),
    positions: Array.isArray(d.positions) ? d.positions.map((p) => normPosition(p, oldById)).filter(Boolean) : [],
    stars,
    updated_at: str(d.updated_at),
  };
}

// ---- localStorage (every access guarded: private mode, quota, blocked storage) -------

function lsGet(k) {
  try { return globalThis.localStorage?.getItem(k) ?? null; } catch { return null; }
}
function lsSet(k, v) {
  try { globalThis.localStorage?.setItem(k, v); } catch { /* ignore */ }
}
function lsDel(k) {
  try { globalThis.localStorage?.removeItem(k); } catch { /* ignore */ }
}
function readJSON(k) {
  const raw = lsGet(k);
  if (!raw) return null;
  try { return JSON.parse(raw); } catch { return null; }
}
function mirror() {
  lsSet(KEY, JSON.stringify(state));
}
function setDirty(v) {
  dirty = v;
  if (v) lsSet(DIRTY_KEY, "1");
  else lsDel(DIRTY_KEY);
}

// Sync bookkeeping, persisted next to the mirror:
//   server_at  updated_at of the server document the local state is based on; sent as
//              X-Base-Updated-At with every PUT (optimistic concurrency)
//   base_at    server_at when the current set of pending changes started
//   base_doc   that document (settings, positions, stars): pending = diff(local, base_doc)
//   all        pending changes from before this bookkeeping existed: merges then treat every
//              local position, star and the settings as changed here
function emptyMeta(serverAt) {
  return { server_at: serverAt ?? null, base_at: null, base_doc: null, all: false };
}
const shapedDoc = (d) => isObj(d) && isObj(d.settings) && Array.isArray(d.positions) && Array.isArray(d.stars);
function readMeta() {
  const m = readJSON(META_KEY);
  if (!isObj(m)) return null;
  return {
    server_at: str(m.server_at),
    base_at: str(m.base_at),
    base_doc: shapedDoc(m.base_doc) ? m.base_doc : null,
    all: m.all === true,
  };
}
function saveMeta() {
  lsSet(META_KEY, JSON.stringify(meta));
}
const snapshot = (d) => structuredClone({ settings: d.settings, positions: d.positions, stars: d.stars });

// ---- state ------------------------------------------------------------------------------

let state = normalize(null);
let dirty = false;
let rev = 0;
let meta = emptyMeta(null);
let localLoaded = false;
let hasMirror = false;
let epoch = 0; // bumped by reset(): results of requests started before are ignored
let saving = null;
let saveErr = null;
let blocked = false; // after a 400: no retries until the next local change
const warned = new Set();
const listeners = new Set();

// Listeners get (state, {reason}); reason: "local" | "load" | "update" | "merge" |
// "save-error" (saveError() changed) | "reset".
function emit(reason) {
  for (const fn of [...listeners]) {
    try { fn(state, { reason }); } catch (e) { console.error(e); }
  }
}

function warnInvalid() {
  for (const p of state.positions) {
    const problem = positionProblem(p);
    if (problem && !warned.has(p.id)) {
      warned.add(p.id);
      console.warn(`Poziție păstrată doar pe acest dispozitiv (nu se trimite la server): ${problem}.`);
    }
  }
}

function setSaveError(message) {
  saveErr = message;
  blocked = true;
  emit("save-error");
}
function clearSaveError() {
  if (saveErr === null) return;
  saveErr = null;
  emit("save-error");
}

/** Read the state mirrored on this device (sync; no network). Use it for the first paint. */
export function loadLocal() {
  const before = stable(state);
  const local = readJSON(KEY);
  hasMirror = isObj(local);
  state = hasMirror ? normalize(local) : normalize(null);
  dirty = hasMirror && lsGet(DIRTY_KEY) === "1";
  meta = readMeta() ?? emptyMeta(null);
  if (dirty && !meta.base_doc) meta.all = true;
  localLoaded = true;
  warnInvalid();
  if (stable(state) !== before) emit("local");
  return state;
}

const isNewer = (a, b) => {
  if (!a) return false;
  if (!b) return true;
  const ta = Date.parse(a);
  const tb = Date.parse(b);
  return Number.isFinite(ta) && (!Number.isFinite(tb) || ta > tb);
};

// What this device changed since its pending changes started.
function pendingDiff(local, m) {
  if (m.all || !m.base_doc) {
    return {
      touched: new Set(local.positions.map((p) => p.id)), deleted: new Set(),
      starred: new Set(local.stars), unstarred: new Set(), settings: true,
    };
  }
  const base = m.base_doc;
  const baseById = new Map(base.positions.filter(isObj).map((p) => [p.id, stable(p)]));
  const localIds = new Set(local.positions.map((p) => p.id));
  const bs = new Set(base.stars);
  const ls = new Set(local.stars);
  return {
    touched: new Set(local.positions.filter((p) => baseById.get(p.id) !== stable(p)).map((p) => p.id)),
    deleted: new Set([...baseById.keys()].filter((id) => !localIds.has(id))),
    starred: new Set([...ls].filter((s) => !bs.has(s))),
    unstarred: new Set([...bs].filter((s) => !ls.has(s))),
    settings: stable(local.settings) !== stable(base.settings),
  };
}

// When both sides changed one of these keys to different values, the safer value wins. The same change on both sides
// is kept as it is: a key both deleted stays deleted (no default is written that no device holds).
const SAFER = {
  cfd_ok: (here, there) => here === true && there === true,
  max_lev: (here, there) => Math.min(here ?? 1, there ?? 1),
  cfd_ok_at: (here, there) => [here, there].filter((x) => typeof x === "string").sort().at(-1), // the later day
};

const own = (o, k) => (Object.hasOwn(o, k) ? o[k] : undefined);

// An amount only means something in its currency, so these two merge as one key.
const ACCOUNT_PAIR = ["account", "currency"];

// Settings, key by key against the document the pending changes started from: a key changed
// here keeps this device's value, every other key takes the server's (undefined = deleted).
// account and currency come from one device: this one when either changed here, otherwise the
// server. Taken apart, one device's amount could meet the other device's currency (5500 RON
// read as 5500 EUR), and every size and risk share would be off without a warning.
// Keys come from stored data, so they are read as own properties only and the result is built
// with fromEntries (an assignment to "__proto__" would change the prototype instead).
function mergeSettings(local, remote, base) {
  const changedHere = (k) => stable(own(local, k)) !== stable(own(base, k));
  const pairHere = ACCOUNT_PAIR.some((k) => changedHere(k));
  const merged = [];
  for (const k of new Set([...Object.keys(local), ...Object.keys(remote), ...Object.keys(base)])) {
    const [mine, theirs, was] = [own(local, k), own(remote, k), own(base, k)];
    const here = ACCOUNT_PAIR.includes(k) ? pairHere : changedHere(k);
    const there = stable(theirs) !== stable(was);
    const differ = here && there && stable(mine) !== stable(theirs); // changed on both sides, not the same way
    const v = differ && Object.hasOwn(SAFER, k) ? SAFER[k](mine, theirs) : here ? mine : theirs;
    if (v !== undefined) merged.push([k, v]);
  }
  const out = Object.fromEntries(merged);
  if (out.cfd_ok !== true) delete out.cfd_ok_at; // no cooling-off date while CFDs are off, whichever side switched them
  return out;
}

// base: the server document the pending changes started from (meta.base_doc), or null with
// the old bookkeeping (meta.all): then the settings are this device's if they changed here.
function merge(local, remote, d, base) {
  const mine = new Map(local.positions.map((p) => [p.id, p]));
  const positions = [];
  const seen = new Set();
  for (const p of remote.positions) {
    if (d.deleted.has(p.id)) continue;
    positions.push(d.touched.has(p.id) && mine.has(p.id) ? mine.get(p.id) : p);
    seen.add(p.id);
  }
  for (const p of local.positions) {
    if (d.touched.has(p.id) && !seen.has(p.id)) positions.push(p);
  }
  const stars = [...new Set([...remote.stars, ...d.starred])].filter((s) => !d.unstarred.has(s)).slice(0, MAX_STARS);
  const settings = !d.settings ? remote.settings
    : base ? mergeSettings(local.settings, remote.settings, base.settings) : local.settings;
  return { v: 1, settings, positions, stars, updated_at: local.updated_at };
}

// Positions that the server would reject stay on this device across reconciliations.
function withLocalOnly(next, prev) {
  const ids = new Set(next.positions.map((p) => p.id));
  const extra = prev.positions.filter((p) => !isValidPosition(p) && !ids.has(p.id));
  return extra.length ? { ...next, positions: [...next.positions, ...extra] } : next;
}

// Put this device's pending changes on top of a server document (load or 409 conflict);
// the server document becomes the new base. Listeners run if the state changed.
function mergeOnto(serverDoc) {
  const before = stable(state);
  const remote = normalize(serverDoc, state);
  state = withLocalOnly(merge(state, remote, pendingDiff(state, meta), meta.all ? null : meta.base_doc), state);
  meta = { server_at: remote.updated_at, base_at: remote.updated_at, base_doc: snapshot(remote), all: false };
  rev += 1;
  mirror();
  saveMeta();
  if (stable(state) !== before) emit("merge");
}

/**
 * Reconcile with the server: its document wins unless this device holds unsynced changes;
 * then those are kept (merged with what other devices saved meanwhile) and pushed.
 * Falls back to the local mirror, then the default. Listeners run only if the state changed.
 */
export async function load() {
  if (!localLoaded) loadLocal();
  const ep = epoch;
  const before = stable(state);
  const remote = await api.getState();
  if (ep !== epoch) return state;
  if (remote) {
    const remoteAt = str(remote.updated_at);
    if (dirty && hasMirror) {
      if (isNewer(remoteAt, meta.all ? null : meta.base_at)) mergeOnto(remote);
      else {
        meta = { ...meta, server_at: remoteAt ?? meta.server_at };
        saveMeta();
      }
      await flush();
    } else {
      state = withLocalOnly(normalize(remote, state), state);
      meta = emptyMeta(remoteAt);
      hasMirror = true;
      mirror();
      saveMeta();
      setDirty(false);
      warnInvalid();
      if (stable(state) !== before) emit("load");
    }
  } else if (stable(state) !== before) {
    emit("load");
  }
  return state;
}

/** Current state (treat as read-only; change it with update()). Never null. */
export function get() {
  return state;
}

/** True when this device has changes the server has not stored yet. */
export function pending() {
  return dirty;
}

/** Stored positions the server would reject (shown, kept on this device, never sent). */
export function invalid() {
  return state.positions.filter((p) => !isValidPosition(p)).map((p) => ({ ...p, problem: positionProblem(p) }));
}

/** The server's message when it rejected the last save (400), or null. */
export function saveError() {
  return saveErr;
}

// update() refuses new or changed positions the server would reject. normalize() keeps a bad vehicle as it is (dropping
// it would turn a CFD into a real position), and sendable() would then leave the position out of every PUT: the server
// would lose it.
function assertPositions(doc, prev) {
  if (!Array.isArray(doc.positions)) return;
  const before = new Map(prev.positions.map((p) => [p.id, stable(p)]));
  for (const p of doc.positions) {
    if (isObj(p) && nonEmpty(p.id) && before.get(p.id) === stable(p)) continue; // untouched
    if (!(isObj(p) && nonEmpty(p.id) && nonEmpty(p.symbol) && finite(p.entry) && finite(p.qty))
      || (p.vehicle !== undefined && p.vehicle !== "real" && p.vehicle !== "cfd")) {
      throw new Error("poziție invalidă");
    }
  }
}

/**
 * Apply mutator(draft) (mutate the draft or return a new doc), show it right away,
 * then save. Resolves with the new state once the save attempt is over (never rejects
 * for network reasons: failures leave the change pending on this device).
 * Throws Error("poziție invalidă") (and changes nothing) when a new or changed position
 * lacks a non-empty string id/symbol or a finite entry/qty, or has a vehicle other than
 * "real" or "cfd" (an absent vehicle means real): parse input with format.parseNum and
 * create ids with newId(). Other bad numbers keep their old value.
 */
export async function update(mutator) {
  const prev = state;
  const draft = structuredClone(state);
  let out = mutator(draft);
  if (out && typeof out.then === "function") out = await out;
  const doc = isObj(out) ? out : draft;
  assertPositions(doc, prev);
  const next = normalize(doc, prev);
  next.updated_at = new Date().toISOString();
  if (!dirty) meta = { ...meta, base_at: meta.server_at, base_doc: snapshot(prev), all: false };
  state = next;
  rev += 1;
  hasMirror = true;
  blocked = false;
  mirror();
  saveMeta();
  setDirty(true);
  emit("update");
  await flush();
  return state;
}

// The PUT body: only what the server accepts.
const sendable = (d) => ({ v: 1, settings: d.settings, positions: d.positions.filter(isValidPosition), stars: d.stars, updated_at: d.updated_at });

/**
 * Push pending changes to the server (coalesces concurrent calls). Resolves true when synced.
 * Each PUT sends X-Base-Updated-At (the server version the state is based on). On 409 the
 * pending changes are merged onto the server's current document and the PUT is retried
 * once; a second conflict leaves them pending for the next flush. A 400 (or a body that
 * would fail validation) sets saveError() and stops retries until the next local change.
 */
export function flush() {
  if (saving) return saving;
  if (!dirty || blocked) return Promise.resolve(!dirty);
  const ep = epoch;
  saving = (async () => {
    let merged = false;
    try {
      while (dirty && ep === epoch) {
        const sent = rev;
        const body = sendable(state);
        const problem = stateProblem(body);
        if (problem) {
          setSaveError(problem);
          return false;
        }
        let res;
        try {
          res = await api.putState(body, { base: meta.server_at ?? "" });
        } catch (e) {
          if (ep !== epoch) return false;
          if (e?.status === 409) {
            if (!merged && isObj(e.data?.state)) {
              merged = true;
              mergeOnto(e.data.state);
              continue;
            }
            return false; // conflicted again: stays pending, retried on the next flush
          }
          if (e?.status === 400) {
            setSaveError(nonEmpty(e.data?.error) ? e.data.error : "serverul a refuzat documentul (400)");
            return false;
          }
          // offline, or a static server without the API (404/405/501): stays pending, quietly
          if (!e?.offline && ![404, 405, 501].includes(e?.status)) console.warn("Starea nu a putut fi salvată:", e);
          return false;
        }
        if (ep !== epoch) return false;
        const at = str(res?.updated_at);
        if (rev === sent) {
          if (at) state.updated_at = at;
          meta = emptyMeta(at);
          mirror();
          saveMeta();
          setDirty(false);
          clearSaveError();
        } else {
          // A newer local change arrived during the PUT: the server now holds what we sent,
          // so that is the base of the remaining changes (no false conflict with ourselves).
          meta = { ...meta, server_at: at ?? meta.server_at, base_at: at ?? meta.base_at, base_doc: snapshot(body), all: false };
          saveMeta();
        }
      }
      return !dirty;
    } finally {
      if (ep === epoch) saving = null;
    }
  })();
  return saving;
}

/**
 * Forget everything (logout): in-memory state, pending changes, bookkeeping, the copies in
 * localStorage, and in-flight saves (their results are ignored). Listeners get "reset".
 */
export function reset() {
  epoch += 1;
  saving = null;
  state = normalize(null);
  dirty = false;
  rev = 0;
  meta = emptyMeta(null);
  saveErr = null;
  blocked = false;
  hasMirror = false;
  localLoaded = false;
  warned.clear();
  lsDel(KEY);
  lsDel(DIRTY_KEY);
  lsDel(META_KEY);
  emit("reset");
}

/**
 * Subscribe to state changes: fn(state, {reason}) with reason "local" | "load" | "update" |
 * "merge" (another device's save was merged in) | "save-error" | "reset". Returns an
 * unsubscribe function. Pass {signal} (e.g. the view's ctx.signal) to unsubscribe
 * automatically when it aborts.
 */
export function onChange(fn, { signal } = {}) {
  if (signal?.aborted) return () => {};
  listeners.add(fn);
  const off = () => listeners.delete(fn);
  signal?.addEventListener("abort", off, { once: true });
  return off;
}

// ---- small conveniences -------------------------------------------------------------------

/** Is the symbol starred (watched)? */
export function isStarred(symbol) {
  return state.stars.includes(symbol);
}

/** Star/unstar a symbol. Resolves with the new state. */
export function toggleStar(symbol) {
  return update((d) => {
    const i = d.stars.indexOf(symbol);
    if (i >= 0) d.stars.splice(i, 1);
    else d.stars.push(symbol);
  });
}
