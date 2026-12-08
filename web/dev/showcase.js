// Design-system showcase at #/dev-ui: every component, rendered with fixture data when
// available. Used for visual QA (headless screenshots at 390x844 and 1440x900).
import { h, mount } from "../lib/dom.js";
import { icon, ICON_NAMES } from "../lib/icons.js";
import {
  num, int, price, pct, money, signedMoney, dateRo, shortDate, timeRo, dayTimeRo, ago, plural,
  className, CLASS_CODES, confName, verdictName, parseNum,
} from "../lib/format.js";
import { findInstrument } from "../lib/api.js";
import {
  badge, conf, scoreRing, spark, chg, symIcon, chip, dot, pageHead, sectionHead, card, stat, banner,
  empty, skeleton, seg, tabs, openSheet, confirm, toast,
} from "../lib/ui.js";
import { href } from "../lib/router.js";

export const needsLatest = false;

const TOKENS = ["--bg", "--panel", "--panel-2", "--panel-3", "--border", "--border-strong", "--text", "--strong",
  "--muted", "--faint", "--up", "--down", "--accent", "--accent-text", "--warn", "--up-bg", "--down-bg", "--accent-bg", "--warn-bg"];

const SAMPLE = [
  { s: "NVDA", n: "Nvidia", c: "stock_us", cur: "USD", l: 138.4, ch: 2.13, v: "B", sc: 82, cf: "R", sp: [120, 122, 121, 125, 127, 126, 130, 133, 131, 136, 138.4] },
  { s: "SAP.DE", n: "SAP", c: "stock_eu", cur: "EUR", l: 190.2, ch: -0.4, v: "W", sc: 55, cf: "S", sp: [195, 194, 196, 192, 191, 193, 190, 189, 191, 190.2] },
  { s: "TLV.RO", n: "Banca Transilvania", c: "stock_ro", cur: "RON", l: 36.5, ch: 0, v: "S", sc: 24, cf: "M", sp: [38, 37.8, 37.2, 37.5, 36.9, 36.4, 36.8, 36.5] },
  { s: "SOL-USD", n: "Solana", c: "crypto", cur: "USD", l: 95.04, ch: 5.8, v: "N", sc: null, cf: "", sp: [80, 84, 83, 88, 90, 92, 95] },
];

function section(title, sub, ...children) {
  return h("section", { class: "section" }, sectionHead(title, { sub }), children);
}

function swatches() {
  const cs = getComputedStyle(document.documentElement);
  return h("div", { class: "swatches" }, TOKENS.map((t) => {
    const v = cs.getPropertyValue(t).trim();
    return h("div", { class: "swatch" }, h("i", { style: { background: `var(${t})` } }), h("b", null, t), h("span", { class: "num" }, v));
  }));
}

function typeScale() {
  const sizes = [[36, "text-36"], [28, "text-28"], [20, "text-20"], [16, "text-16"], [14, "text-14"], [13, "text-13"], [12, "text-12"]];
  return card({ title: "Scara tipografică", sub: "12 · 13 · 14 · 16 · 20 · 28 · 36 px, cifre tabulare" },
    h("div", { class: "stack gap-8" }, sizes.map(([px, cls]) =>
      h("div", { class: "spread" },
        h("span", { class: [cls, "strong", "ellipsis", "num"] }, px >= 20 ? `Țintă ${num(1234.5)}` : "Șase țări își împart câștigul: 1.234,50 €"),
        h("span", { class: "muted num small" }, `${px} px`)))));
}

function instrumentRow(r) {
  return h("a", { class: "row", href: href("i", r.s) },
    symIcon(r.s, r.c),
    h("div", { class: "row-main" },
      h("div", { class: "row-title" }, h("span", null, r.s), badge(r.v)),
      h("div", { class: "row-sub" }, `${r.n} · ${className(r.c)}`)),
    h("div", { class: "desktop-only" }, spark(r.sp, { width: 88, height: 28 })),
    h("div", { class: "row-end" }, h("span", { class: "row-value" }, price(r.l, r.c)), chg(r.ch)),
    h("div", { class: "desktop-only" }, scoreRing(r.sc, r.v, { size: 40 })),
    icon("chevron-right", { cls: "row-chev" }));
}

function table(rows) {
  return h("div", { class: "card", style: { padding: "0" } },
    h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", null, h("tr", null, h("th", null, "Simbol"), h("th", null, "Nume"), h("th", null, "Clasă"),
        h("th", { class: "r" }, "Preț"), h("th", { class: "r" }, "Azi"), h("th", null, "Verdict"), h("th", { class: "r" }, "Scor"), h("th", null, "Încredere"))),
      h("tbody", null, rows.map((r) => h("tr", { class: "click", onClick: () => { location.hash = href("i", r.s); } },
        h("td", { class: "strong" }, r.s), h("td", null, r.n), h("td", { class: "muted" }, className(r.c)),
        h("td", { class: "r" }, price(r.l, r.c)), h("td", { class: ["r", r.ch > 0 ? "up" : r.ch < 0 ? "down" : "muted"] }, pct(r.ch)),
        h("td", null, badge(r.v)), h("td", { class: "r strong" }, r.sc ?? "—"), h("td", null, conf(r.cf, { label: true }))))))));
}

function formsCard() {
  const riskOut = h("span", { class: "strong num" }, "1,00%");
  return card({ title: "Formulare", sub: "Controale de 44px pe telefon, 40px pe desktop" },
    h("div", { class: "grid-2" },
      h("div", { class: "field" }, h("label", { for: "dv-acc" }, "Mărimea contului"),
        h("div", { class: "input-group" }, h("input", { class: "input num", id: "dv-acc", inputmode: "decimal", value: "1.000" }), h("span", { class: "input-suffix" }, "€")),
        h("p", { class: "help" }, "Suma pe care o ai la XTB pentru tranzacții.")),
      h("div", { class: "field" }, h("label", { for: "dv-cur" }, "Moneda contului"),
        h("select", { class: "select", id: "dv-cur", value: "RON" }, ["EUR", "RON", "USD"].map((c) => h("option", { value: c }, c)))),
      h("div", { class: "field" },
        h("div", { class: "spread" }, h("label", { for: "dv-risk", class: "label" }, "Risc pe tranzacție"), riskOut),
        h("input", { class: "range", id: "dv-risk", type: "range", min: "0.25", max: "2", step: "0.25", value: "1",
          onInput: (e) => { riskOut.textContent = `${num(Number(e.target.value))}%`; } }),
        h("p", { class: "help" }, "Cât pierzi cel mult dacă se atinge stop-loss-ul.")),
      h("div", { class: "field" }, h("label", { for: "dv-note" }, "Notă"),
        h("input", { class: "input", id: "dv-note", placeholder: "ex. intru doar dacă închide peste 140", "aria-invalid": "false" }))),
    h("div", { class: "mt-12" },
      h("label", { class: "switch-row" }, h("span", null, h("span", { class: "strong" }, "Alerte pe Telegram"), h("span", { class: "help", style: { display: "block" } }, "Active după publicarea online")),
        h("input", { type: "checkbox", class: "switch", role: "switch", checked: true })),
      h("label", { class: "switch-row" }, h("span", { class: "strong" }, "Ore de liniște (00:00–07:00)"),
        h("input", { type: "checkbox", class: "switch", role: "switch" }))));
}

function overlaysCard() {
  const openDemoSheet = () => {
    const s = openSheet({
      title: "Adaugă la pozițiile mele",
      content: h("div", { class: "stack gap-16" },
        h("div", { class: "row compact", style: { padding: "0" } }, symIcon("NVDA", "stock_us"),
          h("div", { class: "row-main" }, h("div", { class: "row-title" }, "Nvidia"), h("div", { class: "row-sub" }, "NVDA · Acțiuni SUA"))),
        h("div", { class: "grid-2" },
          h("div", { class: "field" }, h("label", { for: "dv-e" }, "Preț de intrare"), h("input", { class: "input num", id: "dv-e", value: "138,40", inputmode: "decimal" })),
          h("div", { class: "field" }, h("label", { for: "dv-q" }, "Cantitate"), h("input", { class: "input num", id: "dv-q", value: "1,29", inputmode: "decimal" }))),
        h("p", { class: "note" }, "Dacă se atinge stop-ul la ", h("strong", null, "129,90 $"), " pierzi aproximativ ", h("strong", null, "10,00 €"), ".")),
      actions: [
        h("button", { class: "btn ghost", type: "button", onClick: () => s.close() }, "Renunță"),
        h("button", { class: "btn primary", type: "button", onClick: async () => { await s.close(); toast("Poziția a fost adăugată.", { kind: "ok" }); } }, "Salvează"),
      ],
    });
  };
  return card({ title: "Suprapuneri", sub: "Foaie de jos pe telefon, fereastră centrată pe desktop; Esc închide" },
    h("div", { class: "btn-row" },
      h("button", { class: "btn primary", type: "button", onClick: openDemoSheet }, icon("plus"), "Deschide foaia"),
      h("button", { class: "btn danger", type: "button", onClick: async () => {
        const ok = await confirm({ title: "Ștergi poziția?", text: "Poziția NVDA va dispărea din listă. Nu se poate anula.", ok: "Șterge", danger: true });
        toast(ok ? "Poziția a fost ștearsă." : "Nimic nu s-a schimbat.", { kind: ok ? "ok" : "info" });
      } }, icon("trash"), "Confirmare"),
      h("button", { class: "btn", type: "button", onClick: () => toast("Copiat. Lipește în Claude pe telefon.", { kind: "ok" }) }, icon("copy"), "Toast"),
      h("button", { class: "btn ghost", type: "button", onClick: () => toast("A sosit analiza nouă.", { kind: "info", action: { label: "Actualizează", onClick: () => {} } }) }, "Toast cu acțiune"),
      h("button", { class: "btn ghost", type: "button", onClick: () => toast("Nu am putut salva.", { kind: "err" }) }, "Toast eroare")));
}

function formatCard() {
  const now = Date.now();
  const rows = [
    ["num(1234.5)", num(1234.5)], ["int(1987)", int(1987)], ["price(7297.123)", price(7297.123)],
    ["price(0.012345)", price(0.012345)], ["price(1.08734, forex)", price(1.08734, "forex")],
    ["price(0.06453, crypto)", price(0.06453, "crypto")], ["parseNum('1.234,56')", num(parseNum("1.234,56"))],
    ["parseNum('1.085', 1.08)", num(parseNum("1.085", 1.08), 3)], ["pct(2.13)", pct(2.13)], ["pct(-0.4)", pct(-0.4)],
    ["money(1234.5, EUR)", money(1234.5, "EUR")], ["money(10, RON)", money(10, "RON")], ["money(10, USD)", money(10, "USD")],
    ["money(2650, GBp)", money(2650, "GBp")], ["signedMoney(-12.5, EUR)", signedMoney(-12.5, "EUR")],
    ["dateRo(now)", dateRo(now)], ["shortDate(now)", shortDate(now)], ["timeRo(now)", timeRo(now)],
    ["dayTimeRo(now)", dayTimeRo(now)], ["ago(−2 h)", ago(now - 7.2e6, now)], ["plural(132, …)", plural(132, "oportunitate", "oportunități")],
    ["verdictName / confName", `${verdictName("W")} · ${confName("M")}`],
  ];
  return card({ title: "Formatare românească", sub: "web/lib/format.js" },
    h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", null, h("code", null, k)), h("dd", null, v)])));
}

export async function render(container, route, ctx) {
  const latest = ctx.latest;
  const rows = latest?.instruments?.length
    ? [...(latest.top ?? []).slice(0, 3).map((t) => latest.instruments.find((r) => r.s === t.s) ?? t),
      ...latest.instruments.filter((r) => r.v !== "B").slice(0, 3)]
    : SAMPLE;
  const markets = latest?.markets?.length ? latest.markets : SAMPLE.map((r) => ({ s: r.s, n: r.n, l: r.l, ch: r.ch, sp: r.sp }));
  const mood = latest?.mood ?? { level: "PRUDENȚĂ", text_ro: "Piața e nervoasă: VIX peste 20.", drivers: ["VIX 22,2"] };
  const t0 = latest?.top?.[0];
  let starOn = false;
  const starBtn = h("button", {
    class: "btn icon star", type: "button", "aria-label": "Urmărește", "aria-pressed": "false",
    onClick: () => {
      starOn = !starOn;
      starBtn.classList.toggle("on", starOn);
      starBtn.setAttribute("aria-pressed", String(starOn));
      mount(starBtn, icon(starOn ? "star-filled" : "star"));
    },
  }, icon("star"));

  mount(container,
    pageHead("Sistem de design", {
      eyebrow: "Pentru verificare vizuală",
      sub: "Toate componentele din styles.css și lib/ui.js, cu date de test.",
      actions: [starBtn, h("button", { class: "btn icon ghost", type: "button", "aria-label": "Reîmprospătează", onClick: () => ctx.refresh() }, icon("refresh"))],
    }),

    banner("info", "Pagină internă pentru verificarea interfeței. Nu apare în meniu.", { title: "Info." }),

    section("Culori", "Tokeni CSS din :root", swatches()),

    h("div", { class: "grid-2" }, typeScale(), formatCard()),

    section("Butoane", "Principal, secundar, fantomă, pericol, pictogramă, dezactivat",
      card({},
        h("div", { class: "stack gap-12" },
          h("div", { class: "btn-row" },
            h("button", { class: "btn primary", type: "button" }, icon("copy"), "Copiază pentru Claude"),
            h("button", { class: "btn", type: "button" }, icon("plus"), "Adaugă la poziții"),
            h("button", { class: "btn ghost", type: "button" }, "Vezi tot", icon("chevron-right")),
            h("button", { class: "btn danger", type: "button" }, icon("trash"), "Șterge"),
            h("button", { class: "btn", type: "button", disabled: true }, "Dezactivat")),
          h("div", { class: "btn-row" },
            h("button", { class: "btn icon", type: "button", "aria-label": "Copiază" }, icon("copy")),
            h("button", { class: "btn icon ghost", type: "button", "aria-label": "Informații" }, icon("info")),
            h("button", { class: "btn icon star on", type: "button", "aria-label": "Urmărit" }, icon("star-filled")),
            h("button", { class: "btn sm", type: "button" }, "Mic"),
            h("button", { class: "btn sm primary", type: "button" }, icon("refresh"), "Actualizează acum")),
          h("button", { class: "btn primary block phone-only", type: "button" }, "Buton pe toată lățimea")))),

    section("Verdict, scor, încredere", "Culoarea nu e singurul indiciu: textul și numărul de puncte spun același lucru",
      card({},
        h("div", { class: "stack gap-16" },
          h("div", { class: "cluster" }, badge("B"), badge("W"), badge("S"), badge("N"), badge("B", { lg: true }), badge("S", { lg: true })),
          h("div", { class: "cluster" },
            h("span", { class: "badge down" }, "IEȘI"), h("span", { class: "badge up" }, "IA PROFIT PARȚIAL"),
            h("span", { class: "badge accent" }, "MUTĂ STOP-UL"), h("span", { class: "badge grey" }, "PĂSTREAZĂ"), h("span", { class: "badge warn" }, "ATENȚIE")),
          h("div", { class: "cluster gap-16" },
            scoreRing(82, "B"), scoreRing(55, "W"), scoreRing(24, "S"), scoreRing(null, "N"), scoreRing(91, "B", { size: 64 })),
          h("div", { class: "cluster gap-16" }, conf("R", { label: true }), conf("M", { label: true }), conf("S", { label: true }), conf("", { label: true })),
          h("div", { class: "cluster" }, chg(2.13), chg(-0.4), chg(0), chg(5.27, { lg: true }), h("span", { class: "up strong" }, "+12,50 €"), h("span", { class: "down strong" }, "−3,20 €")),
          h("div", { class: "cluster gap-16" },
            spark(SAMPLE[0].sp), spark(SAMPLE[1].sp), spark([5, 5, 5, 5], { tone: "flat" }), spark([1]),
            h("span", { class: "cluster gap-8 small muted" }, dot("up"), "activ", dot("warn"), "atenție", dot("down"), "ieșire", dot("up", { live: true }), "live")),
          h("div", { class: "cluster" }, CLASS_CODES.map((c) => symIcon({ stock_us: "NVDA", stock_eu: "SAP.DE", stock_ro: "TLV.RO", etf: "VWCE.DE", index: "^GSPC", commodity: "GC=F", forex: "EURUSD=X", crypto: "BTC-USD" }[c], c))),
          h("div", { class: "cluster" }, symIcon("AAPL", "stock_us", { size: "sm" }), symIcon("ASML.AS", "stock_eu", { size: "lg" }))))),

    section("Cipuri, control segmentat, file", null,
      card({},
        h("div", { class: "stack gap-16" },
          h("div", { class: "chips" }, chip("Toate", { on: true, onClick: () => {} }), CLASS_CODES.map((c) => chip(className(c), { onClick: () => {} }))),
          h("div", { class: "cluster" }, chip("credibil", { tone: "up" }), chip("slab", { tone: "warn" }), chip("zgomot"), chip("doar context", { tone: "ghost" }),
            chip("Rezultate în 5 zile", { tone: "down", icon: "warning" }), chip("Fed mâine", { tone: "accent", icon: "calendar" })),
          h("div", { class: "cluster" },
            seg([{ value: "B", label: "CUMPĂRĂ" }, { value: "S", label: "VINDE" }, { value: "W", label: "AȘTEAPTĂ" }, { value: "", label: "Toate" }], "B", () => {}, { label: "Verdict" }),
            seg(["1S", "1Z"], "1Z", () => {}, { label: "Interval" })),
          tabs([{ value: "app", label: "Cum folosești aplicația" }, { value: "lum", label: "Lumânări" }, { value: "ind", label: "Indicatori" },
            { value: "sem", label: "Semnale" }, { value: "glo", label: "Glosar" }], "lum", () => {}, { label: "Secțiuni" })))),

    section("Bannere și note", null,
      h("div", { class: "stack gap-8" },
        banner("info", "Radarul de 15 minute pornește după publicarea online."),
        banner("warn", "Datele sunt din vineri, 4 decembrie 2026. Analiza nouă vine luni seara.", { icon: "clock" }),
        banner("err", "Vezi datele salvate din luni, 7 decembrie 2026.", { title: "Ești offline.", icon: "wifi-off", action: { label: "Reîncearcă", onClick: () => toast("Încă nu ai conexiune.", { kind: "err" }) } }),
        h("div", { class: "grid-2" },
          h("p", { class: "note up" }, h("strong", null, "De ce: "), "Engulfing de cumpărare pe suport; prețul a fost mai sus peste 10 zile în 61% din 38 de cazuri."),
          h("p", { class: "note warn" }, h("strong", null, "Atenție: "), "Rezultate financiare în 5 zile: prețul poate sări.")))),

    section("Carduri", "Simplu, cu ton (dispoziția pieței), clicabil",
      h("div", { class: "grid-3" },
        card({ title: "Dispoziția pieței", icon: "activity", tone: mood.level === "LINIȘTE" ? "up" : mood.level === "PERICOL" ? "down" : "warn",
          action: h("span", { class: ["chip", mood.level === "LINIȘTE" ? "up" : mood.level === "PERICOL" ? "down" : "warn"] }, mood.level) },
        h("p", { class: "prose" }, mood.text_ro),
        h("div", { class: "cluster mt-12" }, (mood.drivers ?? []).map((d) => chip(d)))),
        card({ title: "Pozițiile tale", icon: "pozitii", action: h("a", { class: "section-link", href: href("pozitii") }, "Toate", icon("chevron-right", { size: 16 })) },
          empty({ icon: "pozitii", title: "Nicio poziție încă", text: "Adaugă ce ai cumpărat la XTB ca să primești sfaturi.", action: { label: "Adaugă o poziție", onClick: () => {} } })),
        h("a", { class: "card", href: href("i", t0?.s ?? "NVDA") },
          h("div", { class: "spread" }, h("div", { class: "sym" }, symIcon(t0?.s ?? "NVDA", t0?.c ?? "stock_us"),
            h("div", { class: "row-main" }, h("div", { class: "row-title" }, t0?.s ?? "NVDA"), h("div", { class: "row-sub" }, t0?.n ?? "Nvidia"))),
          scoreRing(t0?.sc ?? 82, "B")),
          h("p", { class: "muted mt-12" }, t0?.hl ?? "Engulfing de cumpărare · trend în sus · risc/câștig 1:2,2"),
          h("div", { class: "stats mt-12" },
            stat("Intrare", price(t0?.plan?.e ?? 138.4)), stat("Stop-loss", price(t0?.plan?.s ?? 129.9), { tone: "down" }),
            stat("Țintă 1", price(t0?.plan?.t1 ?? 156.8), { tone: "up" }), stat("Câștig/risc", `1:${num(t0?.rr ?? 2.2, 1)}`))))),

    section("Statistici și valori", null,
      h("div", { class: "grid-2" },
        card({ title: "Plan de tranzacționare", sub: "Valorile folosesc cifre tabulare și separatori românești" },
          h("div", { class: "stats boxed" },
            stat("Intrare", money(138.4, "USD"), { sub: "sau la retestare: 131,90 $" }),
            stat("Stop-loss", money(129.9, "USD"), { tone: "down", sub: "−6,1%" }),
            stat("Țintă 1", money(156.8, "USD"), { tone: "up", sub: "+13,3%" }),
            stat("Țintă 2", money(165, "USD"), { tone: "up", sub: "+19,2%" }),
            stat("Câștig/risc", "1:2,2", { tone: "accent" }))),
        card({ title: "Niveluri", sub: "Listă cheie–valoare" },
          h("div", { class: "spread" }, stat("Preț", price(138.4), { lg: true, sub: "date din 4 dec" }), chg(2.13, { lg: true })),
          h("hr", { class: "mt-12" }),
          h("dl", { class: "kv mt-12" },
            h("dt", null, "Maxim 52 de săptămâni"), h("dd", null, price(152.89)),
            h("dt", null, "Minim 52 de săptămâni"), h("dd", null, price(86.62)),
            h("dt", null, "Suport (4 atingeri)"), h("dd", null, `${price(130.4)} – ${price(132.4)}`),
            h("dt", null, "Rezistență"), h("dd", null, price(156.8)))))),

    section("Piețe", "Bandă derulabilă orizontal (telefon: până la margini)",
      h("div", { class: "hscroll" }, markets.map((m) =>
        h("a", { class: "tile", href: href("i", m.s) },
          h("span", { class: "tile-name" }, m.n),
          h("span", { class: "tile-value" }, price(m.l, findInstrument(latest, m.s)?.c)),
          h("div", { class: "spread" }, chg(m.ch), spark(m.sp, { width: 56, height: 22, area: false })))))),

    section("Listă de instrumente", "Rânduri cu stări hover/active; pe desktop apar grafic și scor",
      h("div", { class: "list" }, rows.map(instrumentRow))),

    section("Tabel", "Antet lipicios, numere aliniate la dreapta; se derulează în interior pe telefon", table(rows)),

    formsCard(),

    section("Încărcare, gol, progres", null,
      h("div", { class: "grid-2" },
        skeleton("card"),
        card({}, empty({ icon: "cauta", title: "Nicio oportunitate pentru filtrele alese", text: "Încearcă altă clasă de active sau alege „Toate”." }))),
      skeleton("list", { rows: 2 }),
      card({ title: "Progres" }, h("div", { class: "stack gap-12" },
        h("div", { class: "progress", style: { "--p": "40%" }, role: "progressbar", "aria-valuenow": "40", "aria-valuemin": "0", "aria-valuemax": "100" }, h("i")),
        h("div", { class: "progress indeterminate", role: "progressbar", "aria-label": "Se lucrează" }, h("i")),
        h("details", { class: "disclosure" }, h("summary", { class: "strong" }, "Ce înseamnă „credibil”?"),
          h("p", { class: "prose muted" }, "Semnalul a apărut de destule ori și rezultatul diferă clar de întâmplare (t ≥ 2)."))))),

    overlaysCard(),

    section("Pictograme", `${ICON_NAMES.length} pictograme SVG, contur 1,8, currentColor`,
      h("div", { class: "icon-grid" }, ICON_NAMES.map((n) => h("div", { class: "icon-cell" }, icon(n, { size: 24 }), n)))),
  );
}
