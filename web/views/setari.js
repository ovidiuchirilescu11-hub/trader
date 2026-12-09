// Setări (#/setari): account and risk, alerts, data freshness (+ manual scan in local mode),
// installing on the phone, about / logout. Every control saves on change via store.update;
// typed numbers are parsed to finite numbers first. Not a live view: nothing here depends on
// other changes while it is open. Phone/tablet: one column; from 1100px two columns. The same
// card elements are moved between the layouts, so the DOM order is always the visual order.
import { h, mount } from "../lib/dom.js";
import * as api from "../lib/api.js";
import * as store from "../lib/store.js";
import { href } from "../lib/router.js";
import { icon } from "../lib/icons.js";
import { num, int, money, plural, dateRo, timeRo, ago, isStale } from "../lib/format.js";
import { pageHead, card, banner, seg, chip, badge, confirm, toast } from "../lib/ui.js";
import { parseNum } from "../lib/positions.js";
import { ensureStyles, kbUi, h2Title } from "./pozitii.js";

export const needsLatest = false;

const VERSION = "0.2.0";
const CURRENCIES = [
  { value: "EUR", label: "EUR (€)" },
  { value: "RON", label: "RON (lei)" },
  { value: "USD", label: "USD ($)" },
];
const SUFFIX = { EUR: "€", RON: "lei", USD: "$" };
const ALERTS = [
  ["entry", "Preț de intrare atins", "O idee de cumpărare a ajuns la prețul de intrare din plan."],
  ["stop", "Stop atins", "O poziție de-a ta a atins stop-loss-ul (vine și în orele de liniște) sau analiza ei provizorie de azi a devenit VINDE."],
  ["target", "Țintă atinsă", "O poziție a ajuns la țintă: e momentul pentru profit parțial."],
  ["move", "Mișcare mare", "O poziție sau o idee de azi se mișcă neobișnuit de mult."],
  ["news", "Știri importante", "Știri care pot mișca prețul pozițiilor tale sau al ideilor de azi."],
  ["event", "Evenimente economice", "Cu 30 de minute înaintea anunțurilor mari: dobânzi, inflație, locuri de muncă."],
  ["trend", "Trend nou pe termen scurt", "Semnale rapide pe 15 minute și o oră. Risc mai mare."],
];
const POLL_MS = 5000;
const WIDE = "(min-width: 1100px)";

const pctText = (x) => `${num(x, 2).replace(/,?0+$/, "")}%`;
const amountText = (x) => num(x, Number.isInteger(x) ? 0 : 2);
const clampRisk = (x) => Math.min(2, Math.max(0.25, Math.round(x * 4) / 4));

/** Small "Salvat" flag next to a card title; save(mutator) updates settings and flashes it. */
function saver(ctx) {
  const el = h("span", { class: "st-saved", role: "status", "aria-live": "polite" });
  let timer = null;
  ctx.signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
  return {
    el,
    async save(mutate) {
      let ok = true;
      try {
        await store.update((d) => { mutate(d.settings); });
      } catch (e) {
        console.error(e);
        ok = false;
      }
      if (ctx.signal.aborted) return;
      const local = ok && store.pending();
      mount(el, icon(ok ? "check" : "warning", { size: 14 }), !ok ? "Nu s-a salvat" : local ? "Salvat pe acest dispozitiv" : "Salvat");
      el.classList.toggle("local", local);
      el.classList.toggle("err", !ok);
      el.classList.add("on");
      clearTimeout(timer);
      timer = setTimeout(() => el.classList.remove("on"), 2600);
    },
  };
}

// ---- account & risk ----------------------------------------------------------------------------

function accountCard(ctx) {
  const s = ctx.state.settings;
  const sv = saver(ctx);
  let account = s.account;
  let currency = s.currency;
  let risk = s.risk_pct;

  const suffix = h("span", { class: "input-suffix", "aria-hidden": "true" }, SUFFIX[currency]);
  const err = h("p", { class: "pz-err", id: "st-acc-err", hidden: true });
  const acc = h("input", {
    class: "input num", id: "st-acc", inputmode: "decimal", autocomplete: "off", value: amountText(account),
    "aria-describedby": "st-acc-help st-acc-err",
  });
  const riskOut = h("output", { class: "st-risk-val", for: "st-risk" }, pctText(risk));
  const range = h("input", {
    class: "range", type: "range", id: "st-risk", min: "0.25", max: "2", step: "0.25", value: String(clampRisk(risk)),
    "aria-describedby": "st-risk-help", "aria-valuetext": pctText(risk),
  });
  const explain = h("p", { class: "pz-preview", "aria-live": "polite" });
  const showExplain = () => {
    explain.classList.toggle("is-warn", risk > 1);
    mount(explain, "Dacă se atinge stop-ul, pierzi aproximativ ",
      h("strong", { class: "num" }, money((account * risk) / 100, currency)), " (mai mult doar dacă prețul sare peste stop).",
      risk > 1 ? " Peste 1% e mult pentru început: câteva pierderi la rând pot costa serios." : " Mărimea fiecărei poziții se calculează din acest risc.");
  };

  acc.addEventListener("input", () => {
    const v = parseNum(acc.value);
    err.hidden = true;
    acc.setAttribute("aria-invalid", "false");
    if (v > 0) {
      account = v;
      showExplain();
    }
  });
  acc.addEventListener("change", () => {
    const v = parseNum(acc.value);
    if (!(v > 0)) {
      err.hidden = false;
      err.textContent = "Scrie o sumă mai mare decât 0, de exemplu 1.000.";
      acc.setAttribute("aria-invalid", "true");
      return;
    }
    account = v;
    acc.value = amountText(v);
    showExplain();
    sv.save((st) => { st.account = v; });
  });
  range.addEventListener("input", () => {
    risk = Number(range.value);
    riskOut.textContent = pctText(risk);
    range.setAttribute("aria-valuetext", pctText(risk));
    showExplain();
  });
  range.addEventListener("change", () => {
    const v = Number(range.value);
    if (Number.isFinite(v)) sv.save((st) => { st.risk_pct = v; });
  });
  showExplain();

  return card({ cls: "st-card st-o-acc", title: "Cont", icon: "pozitii", sub: "Banii tăi la XTB și cât riști pe o tranzacție", action: sv.el },
    h("div", { class: "field" },
      h("label", { for: "st-acc" }, "Mărimea contului"),
      h("div", { class: "input-group" }, acc, suffix),
      h("p", { class: "help", id: "st-acc-help" }, "Valoarea totală a contului tău XTB: banii plus acțiunile și ETF-urile reale, la prețul de acum."),
      err),
    h("div", { class: "field" },
      h("span", { class: "label", id: "st-cur-l" }, "Moneda contului"),
      seg(CURRENCIES, currency, (v) => {
        currency = v;
        suffix.textContent = SUFFIX[v];
        showExplain();
        sv.save((st) => { st.currency = v; });
      }, { label: "Moneda contului", block: true })),
    h("div", { class: "field" },
      h("div", { class: "st-risk-head" }, h("label", { for: "st-risk" }, "Risc pe tranzacție"), riskOut),
      range,
      h("div", { class: "st-scale", "aria-hidden": "true" }, h("span", null, "0,25%"), h("span", { class: "st-scale-mid" }, "1%"), h("span", null, "2%")),
      h("p", { class: "help", id: "st-risk-help" }, "Cât din cont pierzi dacă se atinge stop-loss-ul (aproximativ). Recomandat la început: 1% sau mai puțin.")),
    explain);
}

// ---- alerts ----------------------------------------------------------------------------------------

function switchRow(id, title, desc, checked, onChange) {
  const input = h("input", {
    type: "checkbox", class: "switch", role: "switch", id, checked,
    "aria-describedby": desc ? `${id}-d` : null,
    onChange: (e) => onChange(e.target.checked),
  });
  return {
    input,
    el: h("label", { class: "switch-row", for: id },
      h("span", { class: "st-sw-text" },
        h("span", { class: "st-sw-title" }, title),
        desc ? h("span", { class: "help", id: `${id}-d` }, desc) : null),
      input),
  };
}

function alertsCard(ctx) {
  const a = ctx.state.settings.alerts;
  const sv = saver(ctx);
  const on = new Set(a.types);
  const types = ALERTS.map(([k, title, desc]) => switchRow(`st-al-${k}`, title, desc, on.has(k), (v) => {
    if (v) on.add(k);
    else on.delete(k);
    sv.save((st) => { st.alerts.types = ALERTS.map(([x]) => x).filter((x) => on.has(x)); });
  }));
  const from = h("input", { class: "input num", type: "time", id: "st-qf", value: a.quiet_from, required: true });
  const to = h("input", { class: "input num", type: "time", id: "st-qt", value: a.quiet_to, required: true });
  const saveQuiet = () => {
    const ok = (x) => /^\d{2}:\d{2}$/.test(x);
    if (ok(from.value) && ok(to.value)) sv.save((st) => { st.alerts.quiet_from = from.value; st.alerts.quiet_to = to.value; });
  };
  from.addEventListener("change", saveQuiet);
  to.addEventListener("change", saveQuiet);
  const box = h("div", { class: "st-switches" }, types.map((t) => t.el));
  const setEnabled = (v) => {
    box.classList.toggle("off", !v);
    for (const t of types) t.input.disabled = !v;
    from.disabled = !v;
    to.disabled = !v;
  };
  const master = switchRow("st-al-tg", "Alerte pe Telegram", "Mesaje pe telefon când se întâmplă ceva important.", a.telegram, (v) => {
    setEnabled(v);
    sv.save((st) => { st.alerts.telegram = v; });
  });
  setEnabled(a.telegram);

  return card({ cls: "st-card st-o-alerts", title: "Alerte", icon: "bell", sub: "Ce mesaje primești și când", action: sv.el },
    banner("info", "Le trimite radarul de 15 minute, care rulează în cloud. Le poți pregăti de acum.", { title: "Active după publicarea online." }),
    h("div", { class: "st-switches" }, master.el),
    h("div", { class: "st-sub" }, "Ce alerte primești"),
    box,
    h("div", { class: "field" },
      h("span", { class: "label" }, "Ore de liniște"),
      h("div", { class: "st-quiet" },
        h("div", { class: "field" }, h("label", { for: "st-qf", class: "help" }, "De la"), from),
        h("div", { class: "field" }, h("label", { for: "st-qt", class: "help" }, "Până la"), to)),
      h("p", { class: "help" }, "În acest interval nu primești mesaje, cu excepția stop-urilor atinse pe pozițiile tale.")));
}

// ---- data ------------------------------------------------------------------------------------------

function scanBlock(ctx) {
  const local = api.isLocal();
  const btn = h("button", { class: "btn primary", type: "button", disabled: !local }, icon("refresh"), "Actualizează acum");
  if (!local) {
    return [h("div", { class: "btn-row" }, btn),
      h("p", { class: "help" }, "Analiza rulează automat în fiecare seară, de luni până vineri, după închiderea burselor din SUA. Actualizarea manuală merge doar pe laptop, în modul local.")];
  }
  const status = h("div", { class: "st-scan", "aria-live": "polite" });
  let timer = null;
  let ticker = null;
  let started = 0;
  const stop = () => {
    clearTimeout(timer);
    clearInterval(ticker);
    timer = null;
    ticker = null;
  };
  ctx.signal.addEventListener("abort", stop, { once: true });

  const elapsed = () => {
    const s = Math.max(0, Math.round((Date.now() - started) / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const showRunning = () => {
    btn.disabled = true;
    const text = h("p", { class: "help" });
    const tick = () => { text.textContent = `Analiza rulează de ${elapsed()}. Durează câteva minute; poți folosi aplicația între timp.`; };
    tick();
    clearInterval(ticker);
    ticker = setInterval(tick, 1000);
    mount(status, h("div", { class: "progress indeterminate", role: "progressbar", "aria-label": "Analiza rulează" }, h("i")), text);
  };
  const showError = (msg) => {
    stop();
    btn.disabled = false;
    mount(status, banner("err", msg, { title: "Actualizarea nu a mers." }));
  };
  const showDone = (last) => {
    stop();
    btn.disabled = false;
    const bits = [];
    if (Number.isFinite(last?.analysed)) bits.push(`${plural(last.analysed, "instrument analizat", "instrumente analizate")}`);
    if (Number.isFinite(last?.seconds)) bits.push(`în ${Math.round(last.seconds / 60) || 1} min`);
    mount(status, h("p", { class: "pz-preview is-up" }, h("strong", null, "Gata: analiza nouă e încărcată."), bits.length ? ` ${bits.join(" ")}.` : ""));
    ctx.reloadData();
  };

  async function poll() {
    let s;
    try {
      s = await api.request("/api/scan", { timeout: 10000 });
    } catch (e) {
      if (!ctx.signal.aborted) showError(e?.offline ? "Serverul local nu răspunde. Pornește TRADER din nou de pe laptop." : "Nu pot citi starea analizei.");
      return;
    }
    if (ctx.signal.aborted) return;
    if (s?.running) {
      if (!ticker) showRunning();
      timer = setTimeout(poll, POLL_MS);
    } else if (s?.error) showError(`Analiza a eșuat: ${s.error}`);
    else showDone(s?.last);
  }

  btn.addEventListener("click", async () => {
    started = Date.now();
    showRunning();
    try {
      await api.request("/api/scan", { method: "POST", timeout: 15000 });
    } catch (e) {
      if (!ctx.signal.aborted) showError(e?.offline ? "Serverul local nu răspunde. Pornește TRADER din nou de pe laptop." : `Serverul nu a pornit analiza (eroare ${e?.status || "necunoscută"}).`);
      return;
    }
    if (!ctx.signal.aborted) timer = setTimeout(poll, POLL_MS);
  });

  // A scan started earlier (or from another window) is still running: show it.
  api.request("/api/scan", { timeout: 8000 }).then((s) => {
    if (s?.running && !ctx.signal.aborted && !timer) {
      started = Date.now();
      showRunning();
      timer = setTimeout(poll, POLL_MS);
    }
  }, () => {});

  return [h("div", { class: "btn-row" }, btn),
    h("p", { class: "help" }, "Pornește acum analiza completă pe acest laptop, în loc să aștepți rularea de seară."),
    status];
}

function dataCard(ctx) {
  const l = ctx.latest;
  const live = ctx.live;
  const c = l?.counts;
  const errors = l?.errors && typeof l.errors === "object" ? Object.entries(l.errors) : [];
  const stale = l && isStale(l.generated_at);
  const rows = [
    ["Analiza zilnică", l ? `${dateRo(l.generated_at)}, ${timeRo(l.generated_at)}` : "Încă nu există"],
  ];
  if (c) {
    rows.push(["Instrumente", `${int(c.total)}, din care ${int(c.analysed)} analizate`]);
    rows.push(["Verdicte", h("span", { class: "cluster gap-8" }, badge("B"), int(c.buy), badge("S"), int(c.sell))]);
    rows.push(["Fără date", errors.length ? plural(errors.length, "instrument", "instrumente") : "niciun instrument"]);
  }
  rows.push(["Radar", live?.updated_at ? `actualizat ${ago(live.updated_at)}` : "pornește după publicarea online"]);
  rows.push(["Pozițiile și setările", store.pending() ? "salvate doar pe acest dispozitiv" : "salvate"]);

  return card({ cls: "st-card st-o-data", title: "Date", icon: "clock", sub: "Cât de proaspătă e analiza" },
    stale ? banner("warn", "Analiza e mai veche decât ar trebui. Verifică după rularea de seară sau actualizează manual pe laptop.", { icon: "clock" }) : null,
    h("dl", { class: "kv st-kv" }, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    errors.length
      ? h("details", { class: "disclosure" },
        h("summary", { class: "small muted" }, "Vezi instrumentele fără date"),
        h("ul", { class: "small muted stack gap-4" }, errors.slice(0, 60).map(([sym, msg]) => h("li", null, h("strong", null, sym), ` — ${msg}`))))
      : null,
    scanBlock(ctx));
}

// ---- install ---------------------------------------------------------------------------------------

function installCard() {
  const nav = typeof navigator !== "undefined" ? navigator : {};
  const ua = nav.userAgent || "";
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && nav.maxTouchPoints > 1);
  const android = /Android/.test(ua);
  const standalone = window.matchMedia?.("(display-mode: standalone)").matches || nav.standalone === true;
  const blocks = [
    {
      key: "android", title: "Android (Chrome)", mine: android,
      steps: [
        "Deschide TRADER în Chrome.",
        ["Apasă meniul ", h("span", { class: "kbd" }, "⋮"), " din dreapta sus."],
        ["Alege ", h("strong", null, "„Adaugă pe ecranul de pornire”"), " (sau „Instalează aplicația”)."],
        "Confirmă. TRADER apare pe ecran și se deschide ca o aplicație.",
      ],
    },
    {
      key: "ios", title: "iPhone (Safari)", mine: ios,
      steps: [
        "Deschide TRADER în Safari.",
        ["Apasă ", h("strong", null, "Distribuie"), " (pătratul cu săgeată în sus, jos pe ecran)."],
        ["Alege ", h("strong", null, "„Adaugă pe ecranul principal”"), "."],
        "Apasă „Adaugă”, sus în dreapta.",
      ],
    },
  ].sort((x, y) => Number(y.mine) - Number(x.mine));
  return card({ cls: "st-card st-o-install", title: "Instalează pe telefon", icon: "phone", sub: "Ca o aplicație, cu pictogramă pe ecran" },
    standalone ? banner("info", "Rulezi deja TRADER ca aplicație instalată.", { icon: "check" }) : null,
    h("div", { class: "st-install" }, blocks.map((b) =>
      h("div", { class: ["st-os", b.mine && "mine"] },
        h("div", { class: "st-os-head" }, b.title, b.mine ? chip("Telefonul tău", { tone: "accent" }) : null),
        h("ol", null, b.steps.map((s) => h("li", null, s)))))),
    h("p", { class: "help" }, "Pe laptop deschizi TRADER din scurtătura din folderul Desktop\\TRADER."));
}

// ---- about -----------------------------------------------------------------------------------------

function aboutCard(ctx, ui) {
  const local = api.isLocal();
  const disclaimer = typeof ui.disclaimer === "string" && ui.disclaimer.trim() ? ui.disclaimer : ctx.kb.DEFAULT_DISCLAIMER;
  const logout = async () => {
    const ok = await confirm({
      title: "Ieși din TRADER?", text: "Pe acest dispozitiv va trebui să scrii din nou parola ca să intri.", ok: "Ieși", danger: true,
    });
    if (!ok) return;
    // forget this device's copy of the positions and settings first, then end the session
    store.reset?.();
    try {
      await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
    } catch {
      toast("Nu am putut contacta serverul; te scot oricum.", { kind: "err" });
    }
    location.href = "/login";
  };
  return card({ cls: "st-card st-o-about", title: "Despre", icon: "info" },
    h("dl", { class: "kv st-kv" },
      h("dt", null, "Versiunea"), h("dd", null, VERSION),
      h("dt", null, "Mod"), h("dd", null, local ? "local, pe acest laptop" : "online"),
      h("dt", null, "Formatul datelor"), h("dd", null, `schema ${ctx.latest?.schema ?? 1}`)),
    h("p", { class: "pz-preview" }, disclaimer),
    h("div", { class: "btn-row" },
      h("a", { class: "btn", href: href("invata") }, icon("invata"), "Învață să folosești aplicația"),
      local ? null : h("button", { class: "btn danger", type: "button", onClick: logout }, icon("logout"), "Ieși")));
}

export async function render(container, route, ctx) {
  ensureStyles();
  // the kb only adds the disclaimer text: if it arrives late, update just that paragraph
  const ui = await kbUi(ctx, (u) => {
    const p = container.querySelector(".st-o-about .pz-preview");
    if (p && typeof u.disclaimer === "string") p.textContent = u.disclaimer;
  });
  if (ctx.signal.aborted) return;
  const c = { acc: accountCard(ctx), alerts: alertsCard(ctx), data: dataCard(ctx), install: installCard(), about: aboutCard(ctx, ui) };
  // the cards sit right under the h1: h2 titles (card() makes h3), same look
  for (const el of Object.values(c)) h2Title(el);
  const grid = h("div", { class: "st-grid" });
  const mq = window.matchMedia?.(WIDE) ?? null;
  // Phone/tablet: one column in the order below. Wide: account, data, about | alerts, install.
  const arrange = () => {
    const wide = !!mq?.matches;
    const focused = grid.contains(document.activeElement) ? document.activeElement : null;
    if (wide) mount(grid, h("div", { class: "st-col" }, c.acc, c.data, c.about), h("div", { class: "st-col" }, c.alerts, c.install));
    else mount(grid, c.acc, c.alerts, c.data, c.install, c.about);
    grid.classList.toggle("is-wide", wide);
    if (focused?.isConnected && document.activeElement !== focused) focused.focus({ preventScroll: true });
  };
  arrange();
  mq?.addEventListener?.("change", arrange, { signal: ctx.signal });
  mount(container, pageHead("Setări", { sub: "Cont, risc, alerte și instalare pe telefon" }), grid);
}
