// "Copiază pentru Claude": a Romanian prompt with the owner's profile, the instrument's analysis,
// the plan with the computed position size, key levels, news/events and a closing question,
// ready to paste into any Claude chat. Pure: no DOM, safe in node.
import { num, price, pct, plural, dateRo, shortDate, trendName, verdictCode, verdictName, confName, className } from "./format.js";
import { positionSize, amountText, qtyStep, qtyDecimals } from "./sizing.js";

const fin = (x) => typeof x === "number" && Number.isFinite(x);
const arr = (x) => (Array.isArray(x) ? x : []);
const str = (x) => (typeof x === "string" ? x.trim() : "");

/** Romanian number without useless decimals: 1 -> "1", 0.5 -> "0,5", 1000 -> "1.000". */
export function trimNum(x, d = 2) {
  return num(x, d).replace(/,(\d*?)0+$/, (_, k) => (k ? `,${k}` : ""));
}

/** Unit noun for a quantity of this asset class: "acțiuni" for stocks, "unități" otherwise. */
export function unitWord(qty, cls) {
  const stock = typeof cls === "string" && cls.startsWith("stock");
  if (qty === 1) return stock ? "acțiune" : "unitate";
  // Romanian puts "de" after whole numbers ending in 20–99 or 00 (but never after decimals: "42,5 acțiuni").
  const de = Number.isInteger(qty) && qty >= 20 && (qty % 100 === 0 || qty % 100 >= 20);
  return (de ? "de " : "") + (stock ? "acțiuni" : "unități");
}

/** "1,37 acțiuni", "25 de acțiuni", "0,0042 unități": the decimals of the class's quantity step. */
export function qtyText(qty, cls) {
  return `${trimNum(qty, qtyDecimals(cls))} ${unitWord(qty, cls)}`;
}

/** The smallest quantity that can be bought, in words: "0,01 acțiuni", "1 acțiune", "0,0001 unități". */
export function stepText(cls) {
  return qtyText(qtyStep(cls), cls);
}

/** "1,34 acțiuni cumpărate", "1 acțiune cumpărată" (both nouns are feminine). */
export function boughtText(qty, cls) {
  return `${qtyText(qty, cls)} ${qty === 1 ? "cumpărată" : "cumpărate"}`;
}

/**
 * Price formatter for an instrument: format.price with the asset class (the class-aware forex
 * rule lives there), plus the quote currency or unit for the prompt.
 */
export function pricer(inst) {
  const cls = inst?.class;
  const cur = inst?.currency || "";
  const p = (x) => price(x, cls);
  const withCcy = (x) => {
    if (!fin(x)) return "—";
    if (cls === "forex") return p(x);
    if (cls === "index") return `${p(x)} puncte`;
    return cur ? `${p(x)} ${cur}` : p(x);
  };
  return { p, withCcy };
}

/** Nearest support (below or around the price) and resistance (above or around) among the zones. */
export function nearestZones(zones, last) {
  let sup = null;
  let res = null;
  for (const z of arr(zones)) {
    const lo = Math.min(z?.lo, z?.hi);
    const hi = Math.max(z?.lo, z?.hi);
    if (!fin(lo) || !fin(hi) || !fin(last)) continue;
    const kind = String(z.kind ?? "").toUpperCase();
    const isSup = kind === "S" || (kind !== "R" && hi <= last);
    if (isSup && lo <= last && (!sup || hi > sup.hi)) sup = { ...z, lo, hi };
    if (!isSup && hi >= last && (!res || lo < res.lo)) res = { ...z, lo, hi };
  }
  return { support: sup, resistance: res };
}

function zoneText(z, last, P) {
  const parts = [];
  if (fin(z.touches)) parts.push(plural(z.touches, "atingere", "atingeri"));
  if (fin(last) && last > 0) {
    if (z.lo <= last && last <= z.hi) parts.push("prețul e în zonă");
    else parts.push(`${pct(((z.lo > last ? z.lo : z.hi) / last - 1) * 100)} față de preț`);
  }
  return `${P.p(z.lo)}–${P.p(z.hi)}${parts.length ? ` (${parts.join(", ")})` : ""}`;
}

function when(x) {
  const s = shortDate(x);
  return s === "—" ? "" : s;
}

function newsLine(n) {
  if (typeof n === "string") return n.trim();
  const title = str(n?.title) || str(n?.title_ro);
  if (!title) return "";
  const d = when(n.t ?? n.date);
  const cat = str(n.label_ro);
  const src = str(n.source);
  return `${d ? `${d}: ` : ""}${cat ? `[${cat}] ` : ""}${title}${src ? ` (${src})` : ""}`;
}

function eventLine(e) {
  if (typeof e === "string") return e.trim();
  const name = str(e?.name_ro) || str(e?.title) || str(e?.text_ro);
  if (!name) return "";
  const d = when(e.t ?? e.date);
  const cur = str(e.cur);
  const stars = fin(e.impact) && e.impact > 0 ? ` (importanță ${e.impact}/3)` : "";
  return `${d ? `${d}: ` : ""}${name}${cur ? ` · ${cur}` : ""}${stars}`;
}

function reasonLines(list, numbered) {
  return arr(list).map((r, i) => {
    const label = str(r?.label_ro) || "Semnal";
    const tag = str(r?.stats?.label);
    const sentence = str(r?.sentence);
    const head = `${numbered ? `${i + 1}.` : "-"} ${label}${tag ? ` [${tag}]` : ""}`;
    return sentence ? `${head}: ${sentence}` : head;
  });
}

/**
 * The prompt (Romanian). Inputs:
 *   inst        instrument JSON (schema v1)
 *   settings    {account, currency, risk_pct} (the owner's settings, or the calculator's values)
 *   latestDate  date of the last bar ("2026-12-04" or epoch seconds)
 *   news        live news items linked to the symbol ({t, title, source, label_ro} or strings)
 *   events      upcoming events ({t|date, name_ro|title, cur, impact} or strings)
 *   fx          latest.fx (optional: without it the size is computed only when currencies match)
 *   positions   the owner's open positions on this symbol (optional)
 */
export function buildPrompt({ inst, settings, latestDate, news = [], events = [], fx = null, positions = [] } = {}) {
  const i = inst ?? {};
  const s = settings ?? {};
  const a = i.advice ?? {};
  const P = pricer(i);
  const cur = i.currency || "";
  const acc = fin(s.account) ? s.account : null;
  const accCcy = s.currency || "EUR";
  const risk = fin(s.risk_pct) ? s.risk_pct : null;
  const code = verdictCode(a.verdict);
  const name = i.name && i.symbol && i.name !== i.symbol ? `${i.name} (${i.symbol})` : i.name || i.symbol || "instrument";
  const out = [];

  out.push(
    "Ești consultantul meu de trading. Sunt începător, tranzacționez pe XTB doar acțiuni și ETF-uri reale " +
    "(și crypto cumpărat direct), fără levier, " +
    `stil swing (zile–săptămâni). Contul meu: ${acc != null ? trimNum(acc, 2) : "—"} ${accCcy}; ` +
    `risc maxim pe tranzacție: ${risk != null ? trimNum(risk, 2) : "—"}%.`);

  // ---- the analysis --------------------------------------------------------------
  const asOf = dateRo(latestDate);
  out.push("", `Analiza automată a aplicației mele (TRADER) pentru ${name}, pe prețurile de închidere${asOf !== "—" ? ` din ${asOf}` : ""}:`);
  const listed = !["forex", "index", "crypto", "commodity"].includes(i.class);
  const quoted = cur && i.class !== "forex" && i.class !== "index";
  const kind = [
    className(i.class),
    listed && i.exchange ? `bursa ${i.exchange}` : "",
    quoted ? `prețuri în ${cur === "GBp" ? "pence (GBp)" : cur}` : "",
  ].filter(Boolean);
  if (kind.length) out.push(`- Instrument: ${kind.join(", ")}${i.tradable === false ? " (nu se cumpără direct, e doar pentru context)" : ""}`);
  out.push(`- Preț: ${P.withCcy(i.last)}${fin(i.chg_pct) ? ` (${pct(i.chg_pct)} în ultima zi)` : ""}`);
  const W = i.mtf?.W;
  const D = i.mtf?.D;
  if (fin(W) || fin(D)) {
    out.push(`- Trend: ${[fin(W) ? `săptămânal ${trendName(W)}` : "", fin(D) ? `zilnic ${trendName(D)}` : ""].filter(Boolean).join(", ")}`);
  }
  if (code === "N") {
    out.push("- Verdict: FĂRĂ ANALIZĂ (nu există destul istoric ca semnalele să poată fi verificate)");
  } else {
    const conf = confName(a.confidence);
    out.push(`- Verdict: ${verdictName(code)}${fin(a.score) ? `, scor ${Math.round(a.score)} din 100` : ""}${conf ? `, încredere ${conf}` : ""}`);
  }
  if (str(a.headline_ro) && code !== "N") out.push(`- Pe scurt: ${str(a.headline_ro)}`);

  if (code !== "N") {
    out.push("", "De ce:");
    const why = reasonLines(a.reasons_for, true);
    out.push(...(why.length ? why : ["- niciun semnal puternic"]));
    out.push("", "Împotrivă:");
    const against = reasonLines(a.reasons_against, false);
    out.push(...(against.length ? against : ["- nimic important"]));
    if ([...arr(a.reasons_for), ...arr(a.reasons_against)].some((r) => str(r?.stats?.label))) {
      out.push("(În paranteze: cât de solid a fost semnalul în trecut. credibil = clar peste întâmplare; " +
        "slab = avantaj mic sau puține cazuri; zgomot = nu se deosebește de întâmplare.)");
    }
  }
  out.push("", "Riscuri:");
  const flags = arr(a.risk_flags).map((f) => str(f?.text_ro)).filter(Boolean);
  out.push(...(flags.length ? flags.map((f) => `- ${f}`) : ["- niciunul semnalat"]));

  // ---- plan and size -------------------------------------------------------------
  const plan = a.plan;
  if (plan && fin(plan.entry)) {
    const dist = (x) => (fin(x) && fin(plan.entry) && plan.entry !== 0 ? ` (${pct((x / plan.entry - 1) * 100)})` : "");
    out.push("", "Planul aplicației:");
    out.push(`- Intrare: ${P.withCcy(plan.entry)}${fin(plan.entry_alt) ? ` (sau la retestare: ${P.p(plan.entry_alt)})` : ""}`);
    if (fin(plan.stop)) out.push(`- Stop-loss: ${P.withCcy(plan.stop)}${dist(plan.stop)}`);
    if (fin(plan.t1)) out.push(`- Ținta 1: ${P.withCcy(plan.t1)}${dist(plan.t1)}`);
    if (fin(plan.t2)) out.push(`- Ținta 2: ${P.withCcy(plan.t2)}${dist(plan.t2)}`);
    if (fin(plan.rr1)) out.push(`- Risc/câștig: 1:${num(plan.rr1, 1)} la ținta 1${fin(plan.rr2) ? ` (1:${num(plan.rr2, 1)} la ținta 2)` : ""}`);
    for (const n of arr(plan.notes_ro).map(str).filter(Boolean)) out.push(`- Notă: ${n}`);
    const rpu = fin(plan.risk_per_unit) ? plan.risk_per_unit : fin(plan.stop) ? plan.entry - plan.stop : null;
    const size = acc != null && risk != null && i.tradable !== false
      ? positionSize({ account: acc, accountCcy: accCcy, riskPct: risk, riskPerUnit: rpu, entry: plan.entry, instCcy: plan.currency || cur, fx, step: qtyStep(i.class) })
      : null;
    if (i.tradable === false) {
      out.push("- Nu îl pot cumpăra direct (fără levier); îl urmăresc doar pentru context.");
    } else if (size && !(size.qty > 0)) {
      out.push(`- La riscul meu, cantitatea ar ieși sub ${stepText(i.class)}, prea puțin ca să o pot cumpăra.`);
    } else if (size) {
      const instCcy = plan.currency || cur;
      const value = instCcy === accCcy
        ? amountText(size.valueAcc, accCcy)
        : `${amountText(size.valueInst, instCcy)} / ${amountText(size.valueAcc, accCcy)}`;
      out.push(`- Mărimea calculată pentru riscul meu: ~${qtyText(size.qty, i.class)} (≈ ${value}); ` +
        `dacă se atinge stop-ul pierd ~${amountText(size.lossAcc, accCcy)}` +
        `${size.capped ? " (limitată de banii din cont: mărimea ideală ar costa mai mult decât am)" : ""}`);
    } else if (acc != null && risk != null) {
      out.push(`- Suma pe care o pot risca: ${amountText((acc * risk) / 100, accCcy)} (${trimNum(risk, 2)}% din cont)`);
    }
  } else if (code === "S") {
    out.push("", "Planul aplicației: nu recomandă cumpărarea acum.");
    if (str(a.sell_note_ro)) out.push(`- ${str(a.sell_note_ro)}`);
  } else if (code === "W") {
    out.push("", "Planul aplicației: niciunul deocamdată (verdictul e AȘTEAPTĂ).");
  }

  // ---- positions already held ------------------------------------------------------
  const held = arr(positions).filter((p) => fin(p?.qty) && fin(p?.entry));
  if (held.length) {
    out.push("", held.length === 1 ? "Am deja o poziție:" : "Am deja aceste poziții:");
    for (const p of held) {
      const d = when(p.date);
      out.push(`- ${boughtText(p.qty, i.class)} la ${P.withCcy(p.entry)}${d ? ` pe ${d}` : ""}` +
        `${fin(p.stop) ? `, stop la ${P.p(p.stop)}` : ", fără stop setat"}`);
    }
  }

  // ---- key levels ----------------------------------------------------------------------
  const lv = i.levels ?? {};
  const levelLines = [];
  const { support, resistance } = nearestZones(lv.zones, i.last);
  if (support) levelLines.push(`- Suportul cel mai apropiat: ${zoneText(support, i.last, P)}`);
  if (resistance) levelLines.push(`- Rezistența cea mai apropiată: ${zoneText(resistance, i.last, P)}`);
  const fl = lv.fib?.levels;
  if (fl) {
    const keys = [["38.2", "38,2%"], ["50", "50%"], ["61.8", "61,8%"]].filter(([k]) => fin(fl[k]));
    if (keys.length) {
      const dir = lv.fib.dir > 0 ? " (pe ultima mișcare în sus)" : lv.fib.dir < 0 ? " (pe ultima mișcare în jos)" : "";
      levelLines.push(`- Fibonacci${dir}: ${keys.map(([k, l]) => `${l} la ${P.p(fl[k])}`).join(" · ")}`);
    }
  }
  const pr = lv.prior ?? {};
  if (fin(pr.h52) || fin(pr.l52)) {
    levelLines.push(`- Ultimele 52 de săptămâni: maxim ${P.p(pr.h52)}, minim ${P.p(pr.l52)}`);
  }
  if (levelLines.length) out.push("", "Niveluri cheie:", ...levelLines);

  // ---- news and events (live layer) ---------------------------------------------------------
  const newsLines = arr(news).map(newsLine).filter(Boolean).slice(0, 6);
  if (newsLines.length) out.push("", "Știri recente:", ...newsLines.map((l) => `- ${l}`));
  const eventLines = arr(events).map(eventLine).filter(Boolean).slice(0, 6);
  if (eventLines.length) out.push("", "Evenimente apropiate:", ...eventLines.map((l) => `- ${l}`));
  if (!newsLines.length && !eventLines.length) {
    out.push("", `Știri și calendar: aplicația nu le are încă. Dacă poți, verifică știrile recente despre ${name} înainte să-mi răspunzi.`);
  }

  out.push("", "Ce părere ai? Ce ar trebui să fac acum și ce ar trebui să urmăresc în zilele următoare? " +
    "Răspunde-mi pe scurt, în română, pe înțelesul unui începător.");
  return out.join("\n");
}
