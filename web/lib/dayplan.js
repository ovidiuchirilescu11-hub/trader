// Planul zilei: the card at the top of Azi (web/views/azi.js). Today's pending orders from the engine's dayplan job
// (GET /api/dayplan -> {eu, us, recent}, see functions/api/dayplan.js), each with the figures to type into XTB, then the
// owner's rules, the paper score and the steps to place an order.
// Every value from the API goes in as text (h() children, never markup). Numbers use the Romanian forms of format.js
// (decimal comma), every time is shown in Europe/Bucharest. dayPlanCard never throws: a plan it cannot read becomes
// the short "not available" note, so the rest of Azi is never affected.
import { h } from "./dom.js";
import { icon } from "./icons.js";
import { card, skeleton } from "./ui.js";
import { num, plural, timeRo, weekdayRo, shortDate, partsRo, toMs } from "./format.js";
import { isoDateRo } from "./positions.js";

const isObj = (x) => x != null && typeof x === "object" && !Array.isArray(x);
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const isText = (x) => typeof x === "string" && x !== "";

// ---- fixed texts ---------------------------------------------------------------------------

export const NO_SETUP = "Azi nu: niciun setup cu avantaj măsurat. Nu tranzacționa doar ca să tranzacționezi.";
export const UNAVAILABLE = "Planul zilei nu se poate încărca acum. Încearcă din nou peste câteva minute.";
export const RULES = "Regulile tale:";
// The same sentence as the Telegram message (dayplan.py DAY_RULE_TEXT: apply_day_rule in words; U+2212 is the minus sign).
export const DAY_RULE_TEXT = "După 2 pierderi sau −20 € azi, anulează ordinele rămase și nu mai pune planul SUA.";
export const RULES_TEXT = ` risc de cel mult 10 € pe tranzacție · închizi tot înainte de ora de final · primele 2–4 săptămâni doar în contul demo. ${DAY_RULE_TEXT} Statistica e din trecut și nu garantează nimic.`;
export const HOW_TITLE = "Cum pui ordinul în XTB";
// XTB does not refuse a pending order whose price has already been passed: it turns it into a LIMIT order, which fills at
// once at the current price. The two sentences are those of the Telegram message (dayplan.py XTB_ORDERS_TEXT).
export const XTB_ORDER_WORDS = "XTB trebuie să arate Buy Stop (la CUMPĂRĂ) sau Sell Stop (la VINDE).";
export const XTB_LIMIT_WORDS = "Dacă XTB arată Buy Limit sau Sell Limit, prețul a trecut deja de nivel: nu pune ordinul.";
export const HOW_STEPS = [
  "Caută instrumentul (numele din plan) și deschide un ordin nou în așteptare (pending).",
  `Pune prețul de intrare din plan și volumul din plan. ${XTB_ORDER_WORDS}`,
  "Activează Stop Loss și Take Profit și scrie valorile din plan. Verifică că pierderea arătată la SL e cam 10 €; dacă e mai mare, micșorează volumul.",
  "Pune expirarea la ora de anulare din plan.",
  XTB_LIMIT_WORDS,
];
export const SESSION_ENDED = "Sesiunea s-a încheiat.";

// The sessions in display order. `at` is when the cloud job starts, as the clock on the wall of its own city
// (cron/worker.js: 08:37 Berlin, 09:07 New York); the job needs a few minutes before the plan is in KV.
const SESSIONS = [
  { key: "eu", label: "Europa", zone: "Europe/Berlin", at: [8, 37], open: [9, 0] },
  { key: "us", label: "SUA", zone: "America/New_York", at: [9, 7], open: [9, 30] },
];
const MADE_AFTER_MIN = 8;
const LATE_AFTER_MIN = 30; // a plan still missing this long after its time "has not appeared yet"
const RECENT_ROWS = 5;

const DIR = {
  buy: { verb: "CUMPĂRĂ", way: "peste", order: "Buy Stop", tone: "up" },
  sell: { verb: "VINDE", way: "sub", order: "Sell Stop", tone: "down" },
};

// ---- number and text helpers -----------------------------------------------------------------

/** "9 €", "+34 €", "−12 €": whole euros (the figures of a plan are approximate), with a plus sign when asked. */
function eur(x, { plus = false } = {}) {
  const s = num(x, 0);
  return `${plus && x > 0 && s !== "0" ? "+" : ""}${s} €`;
}

/** num() with an explicit plus for positive values: "+0,18"; a value that rounds to zero stays "0,00". */
function signed(x, d) {
  const s = num(x, d);
  return x > 0 && /[1-9]/.test(s) ? `+${s}` : s;
}

const decimalsIn = (x) => /\.(\d+)$/.exec(String(x))?.[1].length ?? 0;

/**
 * Decimals of the prices of a plan item, as in the engine's table (dayplan.py Instr.decimals) and its Telegram text:
 * forex the pip (the yen pairs 2), indices and crypto 1, stocks 2; never fewer than the numbers themselves carry (at most 6).
 */
function decimalsOf(item) {
  const s = String(item.s ?? "");
  const own = s.endsWith("=X") ? (s.includes("JPY") ? 2 : 4) : s.startsWith("^") || s.endsWith("-USD") ? 1 : 2;
  return Math.max(own, Math.min(6, Math.max(decimalsIn(item.entry), decimalsIn(item.stop), decimalsIn(item.target))));
}

/**
 * A stock CFD, whose volume is a number of shares (everything else is in lots). XTB names stock CFDs TICKER.XX (SAP.DE,
 * AIR.FR, AAPL.US); indices (DE40), forex (EURUSD) and crypto (BITCOIN) have no market suffix. The plan items carry no
 * flag for it (dayplan.py keeps it in its own table), so the name decides.
 */
export function isStock(item) {
  return /\.[A-Za-z]{2}$/.test(String(item?.xtb ?? item?.s ?? ""));
}

/** "7 acțiuni", "1 acțiune", "0,04 loturi", "1,00 lot": shares are whole, lots show two decimals. */
export function volumeText(item) {
  const v = item.volume;
  return isStock(item) ? plural(v, "acțiune", "acțiuni") : `${num(v, 2)} ${v === 1 ? "lot" : "loturi"}`;
}

function historyText(stats) {
  if (!isObj(stats) || !isNum(stats.n) || !isNum(stats.win) || !isNum(stats.avg_r)) return null;
  return `Istoric 2 ani: ${plural(stats.n, "caz", "cazuri")}, ${num(stats.win * 100, 0)}% câștigătoare, ${signed(stats.avg_r, 2)}R în medie după costuri`;
}

// ---- one plan item -----------------------------------------------------------------------------

function validItem(item) {
  return isObj(item) && Object.hasOwn(DIR, item.dir) && isText(item.xtb ?? item.s)
    && isNum(item.entry) && isNum(item.stop) && isNum(item.target) && isNum(item.volume) && item.volume > 0;
}

/**
 * The words of one item: name, verb ("CUMPĂRĂ peste" / "VINDE sub"), entry price, and the order, size and history
 * lines (the first two also as the parts they are joined from with " · "). null when the item cannot be shown.
 */
export function itemLines(item) {
  if (!validItem(item)) return null;
  const dir = DIR[item.dir];
  const p = (x) => num(x, decimalsOf(item));
  const name = String(item.xtb ?? item.s);
  const orderParts = [`Ordin: ${isText(item.order) ? item.order : dir.order} la ${p(item.entry)}`, `SL ${p(item.stop)}`, `TP ${p(item.target)}`];
  const sizeParts = [`Volum ${volumeText(item)}`];
  if (isNum(item.risk_eur)) sizeParts.push(`risc ≈ ${eur(item.risk_eur)}`);
  if (isNum(item.gain_eur)) sizeParts.push(`câștig posibil ≈ ${eur(item.gain_eur)}`);
  if (isNum(item.margin_eur)) sizeParts.push(`marjă ≈ ${eur(item.margin_eur)}`);
  return {
    name, verb: dir.verb, way: dir.way, tone: dir.tone, price: p(item.entry),
    main: `${name} · ${dir.verb} ${dir.way} ${p(item.entry)}`,
    orderParts, order: orderParts.join(" · "),
    sizeParts, size: sizeParts.join(" · "),
    history: historyText(item.stats),
  };
}

/** The two halves of the times line, in Bucharest time, or null without both times. */
function timesParts(plan) {
  const until = toMs(plan?.entries_until);
  const close = toMs(plan?.close_by);
  if (until == null || close == null) return null;
  return [`Anulează ordinele neactivate la ${timeRo(until)}`, `Închide tot la ${timeRo(close)}`];
}

/** "Anulează ordinele neactivate la 14:00 · Închide tot la 18:15" (Bucharest time), or null without both times. */
export function timesText(plan) {
  return timesParts(plan)?.join(" · ") ?? null;
}

/**
 * Where a plan is in its day at `now`: "open" (orders may still be placed), "closed" (after entries_until: the entry window
 * is shut, what is open runs until close_by) or "ended" (after close_by). A plan whose times cannot be read is "open": it
 * is shown as it is, as it always was.
 */
export function planPhase(plan, now = Date.now()) {
  const until = toMs(plan?.entries_until);
  const close = toMs(plan?.close_by);
  if (until == null || close == null) return "open";
  return now >= close ? "ended" : now >= until ? "closed" : "open";
}

/** "Fereastra de intrare s-a închis la 14:00: nu mai pune aceste ordine." (Bucharest time), or null without the time. */
export function closedText(plan) {
  const until = toMs(plan?.entries_until);
  return until == null ? null : `Fereastra de intrare s-a închis la ${timeRo(until)}: nu mai pune aceste ordine.`;
}

/**
 * "Dacă se activează amândouă: risc total ≈ 20 €": what the items of a session risk together if they all fill; null for
 * fewer than two items, or when one of them has no risk figure (a total that leaves one out would understate it).
 */
export function riskTotalText(items) {
  if (!Array.isArray(items) || items.length < 2 || !items.every((i) => isNum(i?.risk_eur))) return null;
  return `Dacă se activează ${items.length === 2 ? "amândouă" : "toate"}: risc total ≈ ${eur(items.reduce((sum, i) => sum + i.risk_eur, 0))}`;
}

// ---- paper score ----------------------------------------------------------------------------------

/**
 * "Pe hârtie, în ultimele 7 zile de bursă (de la 3 dec): 9 tranzacții, 4 câștigătoare, +34 €", or null without a summary.
 * `days` is the real number of trading days the paper ledger covers (dayplan.py paper_summary) and `since` the first of them
 * (a plan stored before it existed has none: no "de la"); with no day covered yet the line has no span at all.
 */
export function paperText(paper) {
  if (!isObj(paper) || !isNum(paper.days)) return null;
  const since = toMs(paper.since) == null ? "" : ` (de la ${shortDate(paper.since)})`;
  const span = paper.days < 1 ? "" : paper.days === 1 ? " în ultima zi de bursă" : ` în ultimele ${plural(paper.days, "zi", "zile")} de bursă`;
  const head = paper.days < 1 ? "Pe hârtie:" : `Pe hârtie,${span}${since}:`;
  if (!isNum(paper.trades) || paper.trades < 1) return `${head} încă nicio tranzacție încheiată.`;
  const parts = [plural(paper.trades, "tranzacție", "tranzacții")];
  if (isNum(paper.wins)) parts.push(plural(paper.wins, "câștigătoare", "câștigătoare"));
  if (isNum(paper.eur)) parts.push(eur(paper.eur, { plus: true }));
  return `${head} ${parts.join(", ")}`;
}

/** The `paper` summary of the newest of the two plans that has one (the later session on a tie), or null. */
export function newestPaper(data) {
  let best = null;
  let bestAt = -Infinity;
  for (const s of SESSIONS) {
    const plan = data?.[s.key];
    if (!isObj(plan) || !isObj(plan.paper)) continue;
    const at = toMs(plan.made_at) ?? -Infinity;
    if (at >= bestAt) {
      best = plan.paper;
      bestAt = at;
    }
  }
  return best;
}

function validRow(row) {
  return isObj(row) && isText(row.status) && isNum(row.eur) && isText(row.xtb ?? row.s) && toMs(row.date) != null;
}

/** A ledger row as the card shows it: prefix "10 dec · EURUSD · TP · ", amount "+18 €" and its tone ("up" | "down" | null). */
export function rowParts(row) {
  const amount = eur(row.eur, { plus: true });
  return { prefix: `${shortDate(row.date)} · ${row.xtb ?? row.s} · ${row.status} · `, amount, tone: row.eur > 0 ? "up" : row.eur < 0 ? "down" : null };
}

// ---- when a missing plan appears ---------------------------------------------------------------------

const zoneFormats = new Map();

/** The wall clock of `zone` at an instant, read as if it were UTC (so two of them subtract to an offset). */
function wallClock(zone, ms) {
  let f = zoneFormats.get(zone);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric",
    });
    zoneFormats.set(zone, f);
  }
  const o = {};
  for (const x of f.formatToParts(new Date(ms))) if (x.type !== "literal") o[x.type] = Number(x.value);
  return Date.UTC(o.year, o.month - 1, o.day, o.hour % 24, o.minute);
}

/** The instant at which the clock in `zone` shows year-month-day hh:mm. */
function zonedMs(zone, y, mo, d, hh, mm) {
  const want = Date.UTC(y, mo - 1, d, hh, mm);
  let t = want - (wallClock(zone, want) - want);
  t = want - (wallClock(zone, t) - t); // the offset at the first guess, in case daylight saving changes in between
  return t;
}

/** When the plan of a session ("eu" | "us") is expected today (Bucharest calendar), as epoch ms: the job's start plus a few minutes. */
export function expectedAt(key, now = Date.now()) {
  const s = SESSIONS.find((x) => x.key === key);
  const p = partsRo(now);
  return zonedMs(s.zone, p.year, p.month, p.day, s.at[0], s.at[1]) + MADE_AFTER_MIN * 60_000;
}

/**
 * What to say for the sessions (keys) that have no plan for today yet: "Planul pentru Europa apare pe la 09:45, cel pentru
 * SUA pe la 16:15." The times are the job's start in Berlin and New York turned into Bucharest time (daylight saving
 * included). A plan that is that late is "not here yet". Once its market has opened, it will not come that day (the job
 * publishes nothing after the open), so the card says so and warns against orders without a plan. At the weekend no
 * plans are made.
 */
export function waitingText(missing, now = Date.now()) {
  const p = partsRo(now);
  if (p.weekday === 0 || p.weekday === 6) {
    return `Azi e weekend și nu se face plan. Următorul plan apare luni, pe la ${timeRo(expectedAt("eu", now))}.`;
  }
  const info = missing.map((key) => {
    const s = SESSIONS.find((x) => x.key === key), at = expectedAt(key, now);
    const opened = now >= zonedMs(s.zone, p.year, p.month, p.day, s.open[0], s.open[1]);
    return { label: s.label, time: timeRo(at), gone: opened, late: opened || now > at + LATE_AFTER_MIN * 60_000 };
  });
  const says = (x) => (x.gone ? "nu a venit azi" : x.late ? "încă nu a apărut" : `apare pe la ${x.time}`);
  const warn = info.some((x) => x.gone) ? " Fără plan, nu pune ordine." : "";
  if (info.length === 1) return `Planul pentru ${info[0].label} ${says(info[0])}.${warn}`;
  if (info.every((x) => x.gone)) return `Planurile de azi nu au venit.${warn}`;
  if (info.every((x) => x.late && !x.gone)) return "Planurile de azi încă nu au apărut.";
  if (info.every((x) => !x.late)) return `Planul pentru ${info[0].label} apare pe la ${info[0].time}, cel pentru ${info[1].label} pe la ${info[1].time}.`;
  return `Planul pentru ${info[0].label} ${says(info[0])}, cel pentru ${info[1].label} ${says(info[1])}.${warn}`;
}

const REFETCH_AFTER_MS = 60_000; // one look at the API this long after a missing plan was due

/** The sessions whose plan of today (Bucharest calendar) is not in `data` yet; none when `data` is no answer at all. */
export function missingSessions(data, now = Date.now()) {
  if (!isObj(data)) return [];
  const today = isoDateRo(now);
  return SESSIONS.filter((s) => !(isObj(data[s.key]) && data[s.key].date === today)).map((s) => s.key);
}

/**
 * When to look at the API again for a plan that is missing: a minute after the earliest expected time (expectedAt) that is
 * still ahead, among the sessions with no plan today; null when nothing is missing, all of those times have passed, or it
 * is the weekend. Each missing plan so gets ONE look; a plan that is late after that waits for the refresh button.
 */
export function refetchAt(data, now = Date.now()) {
  const p = partsRo(now);
  if (p.weekday === 0 || p.weekday === 6) return null;
  const ahead = missingSessions(data, now).map((key) => expectedAt(key, now) + REFETCH_AFTER_MS).filter((at) => at > now);
  return ahead.length ? Math.min(...ahead) : null;
}

const sameData = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Keeps the data of the card fresh. refresh(force) asks `load(force)` (api.getDayPlan) and calls onChange(data) only when
 * the answer differs from the last one; it resolves with whether it did, and never rejects. After every answer it arranges
 * the next look at a missing plan (refetchAt): one timer, replaced each time, cleared when `signal` aborts. The timer and
 * the clock can be given, for tests.
 */
export function watchDayPlan({ load, onChange, signal, initial, now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout }) {
  let last = initial;
  let timer = null;
  function arrange() {
    if (timer !== null) clearTimer(timer);
    timer = null;
    if (signal?.aborted) return;
    const at = refetchAt(last, now());
    if (at !== null) timer = setTimer(() => { timer = null; refresh(true); }, Math.max(0, at - now()));
  }
  async function refresh(force = true) {
    let data;
    try {
      data = await load(force);
    } catch {
      return false;
    }
    if (signal?.aborted) return false;
    const changed = !sameData(data, last);
    if (changed) {
      last = data;
      onChange(data);
    }
    arrange();
    return changed;
  }
  signal?.addEventListener("abort", () => timer !== null && clearTimer(timer), { once: true });
  return { refresh, get current() { return last; } };
}

// ---- the card ------------------------------------------------------------------------------------------

/** Which <details> are open, by key: a redraw (or a new render of Azi) keeps what the owner opened. */
export const OPEN_DETAILS = new Set();

function disclosure(open, key, label, ...content) {
  const el = h("details", { class: "disclosure dp-more", open: open.has(key) },
    h("summary", { "data-key": `dp-${key}` }, label), content);
  el.addEventListener("toggle", () => (el.open ? open.add(key) : open.delete(key)));
  return el;
}

/** "a · b · c" where a line wraps only between the parts. */
function chunks(parts) {
  return parts.flatMap((part, i) => [i ? " · " : null, h("span", { class: "dp-chunk" }, part)]);
}

/** One item. `closed`: the text that replaces its order and size lines once the entry window is shut (nothing to place). */
function itemBlock(item, closed) {
  const t = itemLines(item);
  return h("li", { class: ["dp-item", `is-${t.tone}`] },
    h("p", { class: "dp-main" }, h("strong", null, t.name), " · ", h("span", { class: ["dp-dir", t.tone] }, t.verb), ` ${t.way} `, h("span", { class: "num" }, t.price)),
    closed
      ? h("p", { class: "dp-line dp-closed" }, closed)
      : [h("p", { class: "dp-line" }, chunks(t.orderParts)), h("p", { class: "dp-line" }, chunks(t.sizeParts))],
    t.history ? h("p", { class: "dp-line dp-hist" }, t.history) : null);
}

function sessionBlock(s, plan, open, now) {
  const raw = plan.items;
  const items = Array.isArray(raw) ? raw.filter(validItem) : [];
  const skipped = (Array.isArray(plan.skipped) ? plan.skipped : []).filter((x) => isObj(x) && isText(x.why) && isText(x.xtb ?? x.s));
  const kids = [h("h3", { class: "dp-session-title" }, s.label)];
  if (items.length) {
    // Past the entry window nothing is left to place; past close_by the session is over (Bucharest time, like the plan's times)
    const phase = planPhase(plan, now);
    const closed = phase === "open" ? null : closedText(plan);
    kids.push(h("ol", { class: "dp-items" }, items.map((item) => itemBlock(item, closed))));
    const total = phase === "open" ? riskTotalText(items) : null;
    if (total) kids.push(h("p", { class: "dp-risk" }, total));
    const times = timesParts(plan);
    if (phase === "ended") kids.push(h("p", { class: "dp-times dp-ended" }, icon("clock", { size: 16 }), h("span", null, SESSION_ENDED)));
    else if (times) kids.push(h("p", { class: "dp-times" }, icon("clock", { size: 16 }), h("span", null, chunks(phase === "closed" ? times.slice(1) : times))));
  } else if (Array.isArray(raw) && raw.length === 0) {
    kids.push(h("p", { class: "dp-note" }, NO_SETUP));
  } else {
    // there are items, but none can be read: never say "no setup today" about a plan that may have one
    kids.push(h("p", { class: "dp-note" }, `Planul pentru ${s.label} nu se poate citi acum.`));
  }
  if (skipped.length) {
    kids.push(disclosure(open, `skip-${s.key}`, `De ce lipsesc altele (${skipped.length})`,
      h("ul", { class: "dp-skip" }, skipped.map((x) => h("li", null, `${x.xtb ?? x.s} — ${x.why}`)))));
  }
  return h("div", { class: "dp-session" }, kids);
}

function bodyOf(data, now, open) {
  if (data === undefined) return [h("p", { class: "sr-only" }, "Se încarcă planul zilei"), skeleton("lines")];
  if (!isObj(data)) return [h("p", { class: "dp-note" }, UNAVAILABLE)];
  const today = isoDateRo(now);
  const out = [];
  const missing = [];
  for (const s of SESSIONS) {
    const plan = data[s.key];
    if (isObj(plan) && plan.date === today) out.push(sessionBlock(s, plan, open, now));
    else missing.push(s.key);
  }
  if (missing.length) out.push(h("p", { class: "dp-note dp-wait" }, waitingText(missing, now)));
  return out;
}

function paperBlock(data) {
  if (!isObj(data)) return null;
  const line = paperText(newestPaper(data));
  const rows = (Array.isArray(data.recent) ? data.recent : []).filter(validRow).slice(0, RECENT_ROWS);
  if (!line && !rows.length) return null;
  return h("div", { class: "dp-paper" },
    line ? h("p", { class: "dp-score" }, line) : null,
    rows.length ? h("ul", { class: "dp-recent" }, rows.map((row) => {
      const r = rowParts(row);
      return h("li", null, r.prefix, h("span", { class: r.tone }, r.amount));
    })) : null);
}

function build(data, now, open) {
  return card({ cls: "dp-card", icon: "calendar", title: `Planul zilei · ${weekdayRo(now)} ${shortDate(now)}` },
    h("div", { class: "dp-body" }, bodyOf(data, now, open)),
    h("div", { class: "dp-rules", role: "note" }, h("strong", null, RULES), RULES_TEXT),
    paperBlock(data),
    disclosure(open, "how", HOW_TITLE, h("ol", { class: "dp-steps" }, HOW_STEPS.map((step) => h("li", null, step)))));
}

/**
 * The card. data: what api.getDayPlan() resolved with: undefined = still loading, null (or anything that is not an
 * object) = the plan could not be loaded, else {eu, us, recent}. A session shows only when its plan is dated today in
 * Bucharest. The rules, the steps and (with data) the paper score are always there. The title is an h3 like every card():
 * Azi turns it into an h2 (h2Title), the session names are h3 under it.
 */
export function dayPlanCard(data, { now = Date.now(), open = OPEN_DETAILS } = {}) {
  try {
    return build(data, now, open);
  } catch (e) {
    console.error(e);
    return build(null, now, open);
  }
}
