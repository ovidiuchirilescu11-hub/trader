# Sfaturi de execuție („Cum se tranzacționează la XTB”): design spec

Date: 2026-12-08 · Status: final (after the safety, correctness, UX and integration reviews) · Repo path: `docs/superpowers/specs/2026-12-08-execution-tips-design.md` · Plan: `docs/superpowers/plans/2026-12-08-execution-tips.md`

Related: `docs/superpowers/specs/2026-12-07-trader-design.md` (§8 consultant, §9.3 positions, §10 screens, §15 non-goals), `docs/superpowers/specs/2026-12-07-data-schema.md`, `docs/superpowers/plans/2026-12-07-m1-engine-core.md` (T12, T13), `docs/superpowers/plans/2026-12-07-m2-web-app.md` (T9 and amendments), `docs/superpowers/plans/2026-12-07-m3-live.md` (T4, T6, T8, T9, T10), `engine/trader/sessions.py` (branch `m3-t6`).

The owner asked (in Romanian): "vreau în această aplicație și tips-uri… să-mi spui dacă la vreo acțiune merită să folosesc leverage sau altceva… chestii de genul". This spec adds, for every instrument, an answer to **how to trade it at XTB**: the real share or ETF, a CFD, or nothing; leverage yes or no, with the money involved; short yes or no; which orders to place and when; which currency sub-account to use; fractional shares; BVB and crypto specifics; overlap with positions already held; and a general tax note.

`[F12]` points to a fact in Appendix A. `[J3]` points to a judgment threshold: a design choice anchored on cited evidence, not a regulatory number (also Appendix A).

---

## 0. What the reviews changed

The draft was reviewed through four lenses. Every critical and important issue is applied; Appendix D maps each issue to its resolution. The main changes:

1. **XTB's minimum CFD sizes are checked.** The smallest index CFD at XTB is worth about 565–1.700 € [F45], five times the right size for a 1.000 € account. The draft's only reachable POATE case (a DAX CFD) cannot be sized correctly, so it is gone. Index, commodity and forex pages now answer with that fact and point to the real ETF/ETC.
2. **POATE cannot occur with today's costs.** The cost gate now prices the plan's full time limit (28 nights), the 0,30% markup and the 0,5% P/L conversion. Then no stock or ETF CFD passes for any stop the plan can produce (§3.1, proved by a property test). The branch stays, tested with a synthetic knowledge base, so the answer stays right if costs change.
3. **New hard gates:**
   - `risk` (at most 1% per trade, also for the calculator's one-off value);
   - `experience` (90 days since the first saved position, plus a 7-day cooling-off after CFDs are switched on);
   - `portfolio`, `theme` and `pace`;
   - `min_size`;
   - `vehicle` (nothing unlevered to buy).

   Missing inputs fail closed for leverage. Informational tips keep permissive fallbacks.
4. **Crypto in v1 is always „sari peste”.** There are no crypto CFD steps, whatever the settings. The copy no longer claims crypto „încape fără levier”: at XTB every crypto position is a 1:2 CFD [F3].
5. **One recommended quantity everywhere.** It is the smaller of the ideal size and what fits in the free cash, halved before earnings, in a PERICOL market or next to a correlated position. Crypto and BVB show „Mărime teoretică…”, never „Cumperi”.
6. **Safer execution steps.** The Buy Limit is placed only while the owner can watch, valid for today only, and cancelled in the evening. Every sell how-to cancels or shrinks the Sell Stop first (XTB refuses the sale otherwise [F48]). A raised stop is never lowered.
7. **Proxies are real XTB symbols.** They are `{yahoo, xtb}` pairs checked against XTB's instrument table of 24.11.2026 [F47]. An index page links the ETF and shows the ETF's own verdict; it never translates the index plan into ETF levels.
8. **Times come from IANA time zones.** The US open is 15:30, not 16:30, Romanian time in the weeks when the US and the EU change clocks on different dates [F52].
9. **UX:**
   - the checklist is written from the owner's side (no red ✗ on safe states);
   - tips have tiers and screen budgets;
   - nothing repeats what the consultant already shows;
   - „stop-ul” is spelled one way;
   - accessibility rules are added.
10. **Integration:**
    - settings merge per key on a 409, and the safer CFD value wins;
    - `normalize()` never inserts keys;
    - a docs task (E0) amends T13, M3 T8/T9/T10 and M2 T9 before they start;
    - the earnings and macro data now have a producer.

---

## 1. Purpose and principles

**Purpose.** The consultant (spec §8) says *what* to do: CUMPĂRĂ, AȘTEAPTĂ or VINDE, the plan, the position action. This feature says *how to do it at XTB*. It covers every instrument and verdict, and it answers the leverage question case by case, with the reason and the money involved.

**Principles.**

1. **Honest and conservative.** For this owner the default vehicle is the real share or ETF, without leverage. That is the agreed plan for the first months, and the evidence supports it [F12, F34, J1]. The app still answers the leverage question and shows why, instrument by instrument; it never just says "no".
2. **Never promise gains.**
   - Texts talk about risks, costs and past behaviour.
   - Targets are plan levels, not expected outcomes.
   - Tests forbid a list of phrases (§2.1).
3. **Explain why, in plain Romanian.** Each tip has a title of at most 6 words, 1–2 sentences, and a link to a lesson in Învață.
4. **Leverage never enlarges risk.**
   - Size always comes from the stop: qty = (account × risk %) ÷ (entry − stop) [F35].
   - Leverage is discussed only to fit a correctly sized position into the cash, never to make it bigger.
   - A risk above 1% ends the discussion (gate `risk`).
5. **Hard gates, not just warnings.** Warnings alone do not change behaviour; hard limits do [F40]. So:
   - the leverage answer is deterministic;
   - CFDs are off by default;
   - switching them on needs an explicit confirmation;
   - a CFD is considered only 90 days after the first saved position and 7 days after switching on;
   - missing data fails closed.
6. **Dated facts.** Broker numbers live in one knowledge-base file, with an `as_of` date and a source each. Facts that are unverified, or that change per ticker or per day, are shown as „verifică în xStation (ⓘ)” with no number.
7. **Owner data stays private.** Every owner-dependent answer is computed in the browser (`web/lib/tips.js`). The public deep scan never reads `state:owner`.
8. **Never contradict the consultant.**
   - Tips never change the verdict, score, plan, position action, `reason_ro` or `adviceExplain()`.
   - A tip adds only the XTB mechanics, never the what or the why already on screen.
   - An ETF named as a proxy is shown with its own verdict.
9. **One number.** One recommended quantity, with its reason, appears in the calculator, the steps, Azi and the prompt. The ideal size is a secondary line.

**What the owner sees.**
- **Instrument page:** a card „Cum se tranzacționează la XTB” with the vehicle, the leverage answer (when it applies), the short answer (VINDE), „Dacă hotărăști să intri:” steps and at most 2 more tips.
- **Azi:** one size line and at most one tip line per idea card, plus one „Portofoliul tău” line in „Pe scurt”.
- **Pozițiile mele:** how to perform the advised action at XTB (at most 2 rows), plus a total-risk line.
- **Setări:** the sub-accounts the owner holds (in „Cont”), and a „CFD-uri și levier” card (off by default).
- **Învață:** a tab „Cum tranzacționezi” with 14 lessons.
- **„Copiază pentru Claude”:** a section with these tips and a corrected profile line.

---

## 2. The tips catalogue

### 2.1 Tip shape and copy rules

```
{ id, severity: "info" | "atenție" | "avertisment", tier: 0 | 1 | 2, rank: int,
  title_ro (≤ 6 words), text_ro (1–2 sentences) | variants: {key: {title_ro?, text_ro}},
  lesson: lesson id | null, href?: route, azi_ro?: short Azi form, action_ro?: line under a consultant risk row }
```

**Tiers.** Tier 0 is a fixed slot: the vehicle row, the short row, the steps note, the portfolio items and the position rows. Tier 1 tips are visible within the screen budget (§2.14). Tier 2 tips sit in „Mai multe sfaturi”.

**Where texts live and how they render**
- Texts live in `engine/trader/knowledge/execution.json` → `tips.<id>` as templates with `{placeholders}`. `web/lib/tips.js` fills them.
- A placeholder counts as one word in the 6-word title rule.

**Formatting** (enforced by tests)
- **Amounts in the account currency:** `format.money(x, accCcy)`, e.g. „170,12 €”, „$138,00”.
- **Amounts in a quote currency with a sub-unit:** `sizing.amountText` („£26,50”).
- **Instrument prices in the UI:** the instrument page's price style („$138,00”, „36,50 lei”, „2.650,00 GBp”), reproduced in `tips.priceText(x, cls, cur)`.
- **Instrument prices in the Claude prompt:** `claude.pricer(inst).withCcy` („138,00 USD”).
- **Unsigned shares of the account:** `num(x, 0) + "%"` („17%”). Stop and ATR distances: `num(x, 1) + "%"` („5,9%”). `format.pct()` (signed) is never used for unsigned shares.
- **Counts:** `format.plural()` („3 zile”, „20 de zile de bursă”). Quantities: `claude.qtyText(qty, cls)` („1 acțiune”, „0,52 acțiuni”, „25 de acțiuni”, „0,0667 unități”).

**Spelling and wording** (enforced by tests)
- Always „stop-ul”, „stop-uri”, „Sell Stop-ul”. Never „stopul” or „stopuri”.
- Quotation marks „…” at the first level, « » only when nested. Buttons are imperative („Pornește”, „Renunță”).
- Leverage notation:
  - 1:x only for the broker's leverage („1:5”, „1:2”);
  - the owner's cap in words („de 1,5 ori contul”), except the Setări segment labels.
- English xStation terms are glossed the first time they appear on a card. Examples:
  - „Buy Limit (cumpărare la preț limită)”;
  - „Sell Stop (vânzare automată la un preț mai mic)”.

  Views wrap them in `<span lang="en">` (`tips.segments()`).

**Forbidden phrases**
- Banned: „câștig sigur”, „profit garantat”, „fără risc”, „sigur crește”.
- Also forbidden in tips and leverage copy: „avantaj”, „vei câștiga”, „câștigi ~”.

**Severity and tone**
- Severity drives the tone: info → neutral, atenție → warn, avertisment → down plus a visible label „Important” and an sr-only prefix „Important:”.
- Leverage answers have their own tone (§3.6).

**Trigger notation**
- `v`: verdict; `cls`: class; `tr`: tradable; `held`: the owner has a position on the symbol.
- `kind`: the vehicle kind (§3.10).
- `base`: the main currency of the quote (`unitOf(cur).base`).
- `heldCcys`: `settings.acc_ccys` ∪ {`settings.currency`}.
- `ed`: days to the earnings date (Europe/Bucharest calendar days).
- `size`: the recommended size (§3.4).

### 2.2 Vehicle (the first row of the card)

| id | Trigger | Sev | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|
| `veh_real_stock` | `kind = real`, cls ∈ {stock_us, stock_eu} | info | Acțiunea reală, fără levier | O cumperi cu banii tăi și o deții: nu plătești finanțare peste noapte și XTB nu ți-o poate închide automat, ca la un CFD. În xStation alege acțiunea reală (STC), nu CFD-ul cu același nume. | cfd-sau-real | F1 F6 F9 F21 |
| `veh_real_etf` | `kind = real`, cls = etf, not an ETC, listed at XTB | info | ETF-ul real, fără levier | Cumperi unități ale fondului, ca pe o acțiune, fără finanțarea zilnică a unui CFD; fondul are doar un comision anual (TER), pe care îl vezi în fișa lui. Nu alege CFD-ul cu același nume. | cfd-sau-real | F1 F9 |
| `veh_real_etc` | ETC on gold or silver (`kb.etc`), listed | info | ETC-ul real, fără levier | Urmărește prețul {commodity_gen} fără finanțarea zilnică a unui CFD (CFD-ul ar costa ~{cfd_year}% pe an). Fondul are doar un comision anual (TER), pe care îl vezi în fișa lui. | cfd-sau-real | F10 |
| `veh_real_etc_futures` | ETC on oil (`kb.etc[..].futures`), listed | info | ETC pe petrol, cu limite | Urmărește contracte futures pe petrol, nu prețul zilei, și poate rămâne în urmă pe termen lung. E totuși fără finanțarea zilnică a unui CFD (~{cfd_year}% pe an); fondul are un comision anual (TER). | cfd-sau-real | F10 |
| `veh_etf_other_listing` | tradable ETF whose `kb.xtb_symbols` entry is null | atenție | Alt simbol sau altă bursă | Nu am găsit acest ETF la XTB cu simbolul din aplicație (lista XTB din {omi_as_of}). Caută fondul după nume; dacă apare pe altă bursă sau în altă monedă, nivelurile din plan nu se potrivesc 1:1. | cfd-sau-real | F47 |
| `veh_proxy` | `kind = proxy` | info | Prin {etf_kind}: {p1} | {name} nu se cumpără direct, dar {p1} (la XTB: {p1_xtb}){note} îl urmărește. Verdictul lui azi: {p1_verdict}; planul și pașii îi găsești pe pagina lui. | cfd-sau-real | F8 F10 F47 |
| `veh_inverse` | `kind = inverse` (^TNX) | atenție | Randamentul nu se cumpără direct | ETF-ul de obligațiuni {p1} se mișcă invers: când randamentul crește, prețul lui scade. Folosește randamentul doar ca context. | cfd-sau-real | F47 |
| `veh_context` | `kind = context` | atenție | Doar context, nu-l tranzacționa | Nu are un ETF sau o acțiune reală în aplicație, iar la XTB ar fi un CFD cu finanțare în fiecare noapte. Îl folosești doar ca să înțelegi piața. | cfd-sau-real | F1 F9 |
| `veh_forex` | `kind = forex` | info | Cursul valutar e doar context | La XTB, valutele se tranzacționează doar prin CFD, cu levier. Dacă ai nevoie de dolari pentru acțiuni americane, schimbă bani în subcontul în USD, într-o zi lucrătoare. | valuta | F1 F14 |
| `veh_crypto` | `kind = cfd_only` (always, in v1) | avertisment | La XTB, crypto e doar CFD | Nu cumperi monede reale, ci un CFD cu levier fix 1:2, care costă ~0,1% din valoare în fiecare noapte (~35% pe an). Pentru tine, la început: sari peste. | crypto | F3 F11 |
| `veh_bvb` | `kind = none_at_broker` | avertisment | XTB nu are acțiuni BVB | Pentru Bursa de Valori București îți trebuie cont la un broker român. Până atunci, folosește analiza doar ca informație. | bvb | F21 |

**`veh_proxy` details**
- **Placeholders:**
  - `{etf_kind}` is „ETF” or „ETC”, from `kb.proxies[..].kind`;
  - `{note}` is „ (petrol WTI, nu Brent)” for BZ=F, and empty otherwise;
  - `{p1_verdict}` is `verdictName(latest.instruments[p1].v)`, or „necunoscut”.
- **Chips:** the card shows one chip per proxy, linking to `href("i", yahoo)` and carrying a verdict badge.
- **Proxy order:**
  1. a proxy quoted in the index's own currency, if that currency is in `heldCcys`;
  2. other proxies quoted in a currency in `heldCcys`;
  3. the kb order.

  So ^GSPC with a USD sub-account shows CSPX.L first.
- **What the index page never does:** it shows no steps, no quantity and no levels for the ETF. The M2 rule „Non-tradable instruments never show «Cumperi ~x»” stays exactly as it is.

**`veh_real_etc` placeholders:** `{commodity_gen}` is „aurului” or „argintului”, and `{cfd_year}` comes from the commodity CFD row: GOLD 12,7, SILVER 14,2, OIL.WTI and OIL 15,7.

### 2.3 Leverage

The block's title, text, „De ce?” and „Calculul” come from the decision function (§3).
- **Hidden** on the instrument card when the answer is NU_E_CAZUL, and for crypto: there the vehicle row already answers the question.
- **Shown** otherwise as the title plus the first sentence, with the rest behind disclosures.
- **On Azi** it appears only when the position does not fit („Nu încape tot: cumperi mai puțin”, also for POATE).

### 2.4 Short

| id | Trigger | Sev | title_ro | text_ro (variants) | Lesson | Facts |
|---|---|---|---|---|---|---|
| `short_detinut` | `v = VINDE && held`; the variant comes from `advisePosition(pos, inst).action` of the most urgent held position | info | Vinde ce ai, fără short | **iesi:** „«Pozițiile mele» spune IEȘI: acolo vezi pașii la XTB. Nu deschide short.” **pastreaza:** „«Pozițiile mele» spune PĂSTREAZĂ: păstrezi stop-ul la {stop_now}{raise}. Nu deschide short.” **other:** „Urmează «Pozițiile mele» ({action}): acolo vezi pașii la XTB. Nu deschide short.” | short | F19 |
| `short_nu` | `v = VINDE && !held` | atenție | Nu cumpăra, nu paria pe scădere | La XTB, pariul pe scădere (short) se face doar prin CFD: pierderea poate depăși cu mult suma plănuită și poate goli contul, iar fiecare noapte costă. Pentru tine: aștepți. | short | F19 F43 F7 |

- `{raise}` is „ sau îl ridici la {sell_stop}” only when `sell_stop` (last − 1 × ATR, the consultant's sell-note level) is above `stop_now`.
- The leverage block is hidden for VINDE.

### 2.5 Orders, steps and alerts

**Steps** (`steps.real`). Shown when `v = CUMPĂRĂ`, `kind = real` and a recommended quantity > 0. Heading: „Dacă hotărăști să intri:”. An ordered list:

1. `find`:
   - stock: „În xStation caută {xtb_symbol} și alege acțiunea reală (STC), nu CFD-ul.”
   - ETF/ETC: „În xStation caută {xtb_symbol} și alege ETF-ul real, nu CFD-ul.”
   - no symbol: „În xStation caută numele companiei și alege acțiunea reală (STC), nu CFD-ul.”
   - other listing: „Caută fondul după nume în xStation; dacă îl găsești doar pe altă bursă sau în altă monedă, nu folosi prețurile din acest plan.”
2. `buy`:
   - normal: „Când poți urmări piața, după {open30} (ora României), și doar dacă prețul e încă peste {stop}: Buy Limit (cumpărare la preț limită) la {entry}{entry_alt_part}, pentru ~{qty}, valabil doar azi.”
   - earnings within 14 days or the `earnings` flag: „Ideal, intri după raport ({earnings_ro}). Dacă intri înainte: după {open30} (ora României), doar dacă prețul e încă peste {stop}, Buy Limit la {entry}, pentru cel mult ~{qty} (jumătate), valabil doar azi.”
   - open time unknown: the whole span „după {open30} (ora României)” becomes `buy_no_time`, „după prima jumătate de oră de la deschidere”, so the step never reads „după după”.
3. `stop`: „Imediat după execuție: Sell Stop (vânzare automată la un preț mai mic) la {stop}, pe toată cantitatea cumpărată.”
4. `cancel`: „Seara, anulează Buy Limit-ul dacă nu s-a executat: verdictul și planul se refac în fiecare seară.”
5. `target`: „La ținta 1 ({t1}), urmează «Pozițiile mele»: îți arată ce vinzi și unde muți Sell Stop-ul.”

Placeholders and limits:
- `{entry_alt_part}` is „ (sau la {entry_alt}, dacă aștepți retestarea)” when the plan has `entry_alt`.
- `{qty}` is the recommended quantity (§3.4).
- `{earnings_ro}` is the date in `shortDate()` style, or „în curând” with the flag only.
- No steps for crypto, BVB, context, proxy or forex.
- The xStation expiry option („valabil doar azi”) is marked „verifică în xStation” until confirmed; step 4 covers the case where it is not available.

**Tips**

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `ordin_limita` | steps shown | info | 2 | De ce ordin limită | Un ordin «la piață» poate ieși mai scump decât prețul afișat, iar la acțiunile reale poate trece chiar peste banii din cont, cu dobândă penalizatoare. Buy Limit-ul nu plătește mai mult de {entry}, dar s-ar putea să nu se execute: nu alerga după preț. | ordine | F7 F42 |
| `ordin_stop` | steps shown | atenție | 2 | Stop-ul e un ordin separat | La acțiunile și ETF-urile reale, XTB nu atașează stop-ul la cumpărare. Fără Sell Stop-ul pus imediat după execuție, o zi proastă te poate costa mult peste plan. | ordine | F23 |
| `ordin_program` | steps shown | info | 2 | Ordinele, doar cu bursa deschisă | Ordinele pe acțiuni și ETF-uri reale se pun sau se modifică doar cu bursa deschisă sau în pre-deschidere. Pune Buy Limit-ul când poți urmări piața, ca să pui Sell Stop-ul imediat după execuție. | ordine | F23 |
| `fara_trailing` | steps shown, or a held real position | info | 2 | Stop-ul îl muți tu | XTB nu are trailing stop pe acțiuni și ETF-uri. Când aplicația spune MUTĂ STOP-UL, modifici manual Sell Stop-ul. | ordine | F22 |
| `ore_extinse` | steps shown, cls = stock_us | info | 2 | Lasă tranzacționarea 24/5 oprită | În afara sesiunii principale ({us_open}–{us_close}, ora României) spread-urile sunt mai mari și prețul poate sări. Atunci un ordin «la piață» devine automat ordin limită. | momentul | F24 F26 |
| `simbol_xtb` | `kind = real`, no steps shown (AȘTEAPTĂ, VINDE, FĂRĂ ANALIZĂ) | info | 2 | În xStation: {xtb_symbol} | Caută {xtb_symbol} sau numele instrumentului și verifică să fie varianta reală (STC), nu CFD-ul cu același nume. | ordine | F21 F47 |
| `alerta_tinta` | steps shown (a note under the list) | info | 0 | Ținta 1: cum afli | **radar:** „După ce adaugi poziția în «Pozițiile mele», aplicația te anunță pe Telegram când prețul ajunge la ținta 1 ({t1}).” **xstation:** „Radarul pornește după publicarea online; până atunci pune în xStation o alertă de preț la {t1} (o vezi doar în aplicația XTB).” | ordine | F23 |
| `alerta_asteapta` | `v = AȘTEAPTĂ && kind = real` (the watch tip) | info | 1 | Revii când devine CUMPĂRĂ | Analiza se reface în fiecare seară; apasă ★ ca să-l urmărești. {level_part} | ordine | F23 |

- **`alerta_tinta` variants:**
  - **radar:** when the radar runs (`live.updated_at` is less than 1 hour old), Telegram alerts are on and `target` is among the alert types;
  - **xstation:** otherwise.
- **`alerta_asteapta`:** `{level_part}` is „Dacă vrei să știi când prețul ajunge la {level} (cea mai apropiată rezistență), pune o alertă în xStation; o vezi doar în aplicația XTB.” when `nearestZones()` finds a resistance. Otherwise it is empty.
- **Session times** (`{open30}`, `{us_open}`, `{us_close}`): the exchange's local times from `kb.sessions`, converted to Europe/Bucharest for the injected `now` (§4.3).

### 2.6 Timing

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `deschidere` | `v = CUMPĂRĂ`, `kind = real`, exchange in `kb.sessions` | info | 2 | Fără ordin la piață la deschidere | {market} se deschide la {open}, ora României, iar prima jumătate de oră e cea mai agitată. Nu cumpăra «la piață» până la {open30}; cu Buy Limit, prețul îl alegi tu. | momentul | F24 F37 F52 |
| `rezultate` | stock_us or stock_eu, (`v = CUMPĂRĂ` or held), and a known earnings date with 0 ≤ ed ≤ 28, or the `earnings` flag | avertisment if ed ≤ 14 or flag only; atenție if 15–28 | 1 (pinned when avertisment) | Rezultate financiare {when} (flag only: „Rezultate financiare în curând”) | **buy_near:** „În ziua raportului prețul poate sări peste stop, iar stop-ul nu mai limitează pierderea. Ideal intri după raport; dacă intri înainte, cel mult jumătate (~{half_qty}).” **buy_far:** „Poți intra, dar raportul pică în perioada în care ai ține poziția. Înainte de {date_ro}, ieși sau vinde jumătate, ca un salt de preț să nu te prindă cu toată poziția.” **held:** „Înainte de raport ({date_ro}), ia în calcul să vinzi jumătate ({half}); dacă păstrezi tot, prețul poate sări peste stop.” | momentul | F36 |
| `macro` | the `macro` flag, or an impact-3 event in `live.calendar` for `base` today or tomorrow; and (`v = CUMPĂRĂ` or held) | atenție | 1 | Anunț economic important în curând | **usd:** „Datele americane apar de obicei la {us_data}, ora României, și pot mișca prețul brusc. Nu intra chiar înainte de anunț.” **other:** „Anunțul poate mișca prețul brusc. Nu intra chiar înainte de el.” | momentul | F37 F52 |
| `pericol` | mood PERICOL && `v = CUMPĂRĂ` (instrument page only; Azi's size line already says it) | atenție | 1 | Piața e în PERICOL azi | Dacă totuși intri, ia cel mult jumătate din mărime (~{half_qty}) și folosește ordin limită. Levierul e exclus. | momentul | — |

- **`deschidere`:** `{market}` is „Bursa americană” or „Bursa din {city_ro}” (Frankfurt, Paris, Amsterdam, Londra, Madrid, Milano, Zürich, Stockholm, Varșovia). On the instrument page it is tier 2, because step 2 already gives the time. On Azi it can be the idea's single line (`azi_ro`: „Nu cumpăra «la piață» înainte de {open30}”).
- **Earnings sources** (`rezultate`, information only, so permissive):
  1. `inst.earnings_date`;
  2. a `live.earnings` entry for the symbol;
  3. the T12 `earnings` flag (≤ 7 days, no date).
- **Placeholders:**
  - `{when}`: „azi”, „mâine”, „în {n} zile” (through `plural`);
  - `{date_ro}`: `shortDate(date)`.
- **Instrument page, `rezultate` and `macro`:** when the consultant's risk row already shows the `earnings` or `macro` flag, the tip is not repeated. Its `action_ro` line goes under that row instead:
  - earnings: „La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~{half_qty}).”
  - macro: „La XTB: nu pune ordinul chiar înainte de anunț; așteaptă să treacă.”
- **Azi, `rezultate`:** skipped when the card already shows the earnings chip.
- **Windows:**
  - the 28-day window is 20 sessions (the plan's time limit) × 7/5;
  - the 14-day line is the expected hold of 10 sessions × 7/5 [J4].

### 2.7 Currency sub-account

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `valuta_subcont` | `kind = real`, `base ∈ heldCcys`, `base ≠ settings.currency` | info | 1 | Din subcontul în {ccy} | Cumperi din subcontul în {ccy}, ca să nu plătești conversie la fiecare tranzacție. Schimbă banii rar, în sume mai mari și în zile lucrătoare (0,5%; în weekend 0,8%). | valuta | F14 |
| `valuta_conversie` | `kind = real`, `base ∉ heldCcys` | atenție | 1 | Conversie 0,5% la cumpărare și vânzare | Nu ai subcont în {ccy}, așa că XTB schimbă banii la cumpărare și din nou la vânzare: ~{fee} dus-întors, adică {fee_share} din suma pe care o riști. Un subcont în {ccy} reduce costul: plătești conversia o singură dată, la transfer. | valuta | F14 |

- `{fee}` = 1% × the value of the recommended position.
- `{fee_share}` = `num(fee ÷ risk_acc × 100, 0) + "%"`.
- Example: a GBp stock with 169,78 € of value and a 10 € risk pays ~1,70 € = 17%.
- Azi forms:
  - `valuta_subcont`: „Din subcontul în {ccy}”;
  - `valuta_conversie`: „Conversie ~1% dus-întors”.

### 2.8 Fractional shares

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `fractiuni` | `0 < size.qty < 1`, cls ∈ {stock_us, stock_eu, etf} | info | 1 | Cumperi o fracțiune de {unit_sg} | Mărimea corectă e {qty}, sub o {unit_sg} întreagă: XTB oferă fracțiuni pe multe acțiuni și ETF-uri, iar minimul pe ordin îl vezi în xStation. Fracțiunile nu au drept de vot și nu sunt acoperite de fondul de compensare până la o {unit_sg} întreagă. | fractiuni | F17 F18 F51 |

`{unit_sg}` is „acțiune” for stocks and „unitate” otherwise. The minimum order value differs per instrument [F51], so the app shows no number.

### 2.9 BVB

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `bvb_ordine` | cls = stock_ro, `v = CUMPĂRĂ` | info | 1 | La BVB: acțiuni întregi, ordin limită | Aplicația calculează pentru BVB acțiuni întregi ({qty}), în lei. La brokerul tău, folosește ordin limită, ca să controlezi prețul. | bvb | F21 |

### 2.10 Crypto

In v1, crypto always gets `veh_crypto` („sari peste”), whatever `cfd_ok` is.
- There are no steps and no CFD recipe.
- The size line and the calculator say „Mărime teoretică …”.
- Held crypto positions get the CFD how-tos and `poz_cost_noapte` (§2.13).
- The leverage answer is NU (`crypto`), hidden on the card because the vehicle row says it.
- A crypto CFD path, if it is ever added, must go through the full gate list (§7).

### 2.11 „Portofoliul tău” (one merged row)

These six checks render as **one row** titled „Portofoliul tău”.
- **Instrument page:** CUMPĂRĂ only.
- **Azi:** once, in „Pe scurt” (`portfolioTodo`), never per idea card.
- **Poziții:** the total-risk part appears as a line under the totals card.
- **Severity:** the highest among its items. Items are listed in the table's order.

| id | Trigger | Sev | Item title_ro | Item text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|
| `fara_stop` | any held position with `stop = null` | avertisment | Poziții fără stop salvat: {n} | Riscul lor nu are limită: pune Sell Stop în xStation și salvează-l în «Pozițiile mele». | ordine | F23 |
| `risc_total` | open risk of held positions + this trade's risk > 4% (atenție) or > 5% (avertisment) | atenție / avertisment | Risc deschis: ~{total_risk} din cont | Dacă s-ar atinge toate stop-urile, cu această poziție ai pierde ~{total_risk} din cont; ține totalul sub 4–5%. | corelatie | J6 |
| `corelatie` | correlation with a held position ≥ 0,7 (§4.3) | atenție | Seamănă cu {sym}, deja în portofoliu | În ultimele 60 de zile de bursă s-au mișcat aproape la fel (corelație {rho}), iar împreună ai risca ~{theme_risk} din cont. Ia jumătate din mărime sau alege altceva. | corelatie | F39 J6 |
| `ritm` | ≥ 3 held positions dated in the last 7 days | atenție | {n_poz} în 7 zile | Cine tranzacționează des pierde de obicei mai mult, nu mai puțin. Dacă ideea nu e foarte bună, las-o pentru săptămâna viitoare. | greseli | F40 J7 |
| `deja_detinut` | `v = CUMPĂRĂ && held` | atenție | O ai deja | Cumperi în plus doar dacă poziția e pe plus și riscul total pe ea, cu stop-ul mutat, rămâne sub {risk}%. Nu cumpăra în plus ca să faci medie la o pierdere. | greseli | F40 |
| `cont_vechi` | value of open **real** positions > `settings.account` | atenție | Actualizează suma din Setări | Pozițiile tale reale valorează mai mult decât contul din Setări ({account}), deci mărimile ar fi greșite. Scrie acolo valoarea totală a contului, bani plus acțiuni reale: contul înseamnă banii tăi, nu valoarea expusă prin levier. | (href Setări) | — |

`{n_poz}` = `plural(n, "poziție nouă", "poziții noi")`.

### 2.12 Taxes and local costs (general only)

| id | Trigger | Sev | Tier | title_ro | text_ro | Lesson | Facts |
|---|---|---|---|---|---|---|---|
| `impozit` | `kind ∈ {real, proxy, cfd_only}` | info | 2 | Impozitul se reține automat | Pe fiecare câștig, XTB reține 6% (sub un an) sau 3% (de la un an), după regulile din 2026. Dividendele din străinătate le declari tu în Declarația unică, până la 25 mai, iar CASS doar dacă venitul din afara salariului trece de 24.300 lei pe an (nu e consultanță fiscală). | impozit | F28 F29 F30 F31 |
| `impozit_un_an` | held, in profit, held 335–364 days | info | 0 | Aproape un an: impozit mai mic | Peste {n_zile} împlinești un an cu poziția: XTB reține atunci 3% din câștig în loc de 6%. Nu păstra însă poziția doar pentru asta, dacă planul spune să ieși. | impozit | F28 |
| `taxa_cumparare` | cls = stock_eu, `kind = real`, suffix ∈ {.L, .PA, .MI, .MC} | info | 1 | Taxă la cumpărare: {pct} | De obicei, la companiile cu sediul în {country_ro}{big}, se plătește la cumpărare o taxă de {pct} din valoare (~{amount}). Ține cont de ea în calcul. | costuri | F15 |

**`taxa_cumparare` placeholders**
- `{pct}` is 0,5% (.L), 0,4% (.PA), 0,1% (.MI) or 0,2% (.MC).
- `{country_ro}` is Regatul Unit, Franța, Italia or Spania.
- `{big}` is „ și valoare de peste 1 miliard €” (.PA, .MC), „ și valoare de peste 500 de milioane €” (.MI), or empty (.L).

The loss-offset point („pierderile, de regulă, nu se scad”) lives only in the `impozit` lesson, hedged, because it is a medium-confidence fact [F28].

### 2.13 Pozițiile mele (how to do the advised action at XTB)

These rows sit under the existing advice block and never alter it (§5.3).

**Position vehicle:**
- class crypto → `cfd`;
- `positions[].vehicle === "cfd"` → `cfd`;
- class stock_ro → `bvb`;
- else → `real`.

Each how-to has one variant per vehicle:
- **stop levels:** `stop_target = max(adv.stopNow, p.entry)`, so a raised stop is never lowered;
- **`half`:** `floorStep(qty ÷ 2, qtyStep(cls))` when qty ≥ 2 × step, else the whole quantity;
- **`rest`:** qty − half.

| id | Trigger | Sev | title_ro | text_ro by variant | Lesson | Facts |
|---|---|---|---|---|---|---|
| `poz_iesi` | action IEȘI | atenție | La XTB: vinde toată poziția | **real:** „Dacă Sell Stop-ul s-a executat deja, poziția e închisă: apasă «Am vândut tot». Altfel anulează întâi Sell Stop-ul (altfel XTB arată «Lipsă acoperire la acțiuni»), apoi vinde toată cantitatea ({qty}); aici contează viteza, nu prețul exact.” **cfd:** „În xStation închizi poziția CFD; stop-loss-ul și take-profit-ul atașate dispar odată cu ea.” **bvb:** „La brokerul tău, anulează întâi ordinul stop, dacă l-ai pus, apoi vinde toată poziția ({qty}).” | ordine | F23 F48 |
| `poz_partial` | action IA PROFIT PARȚIAL | info | La XTB: vinde jumătate | **real, stopNow < entry:** „Întâi micșorează Sell Stop-ul la {rest} și mută-l la {entry}, apoi vinde {half}. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai.” **real, stopNow ≥ entry:** „Întâi micșorează Sell Stop-ul la {rest}, lăsat la {stop_now}, apoi vinde {half}. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai.” **cfd:** „Închizi parțial {half} din volum și muți stop-loss-ul poziției la {stop_target}.” **bvb:** „La brokerul tău, vinde {half} și mută ordinul stop pentru rest la {stop_target}.” | ordine | F23 F48 |
| `poz_muta_stop` | action MUTĂ STOP-UL | info | La XTB: modifici Sell Stop-ul | **real:** „Modifici Sell Stop-ul existent în xStation, la {stop_new}; nu există trailing automat.” **cfd crypto:** „Modifici stop-loss-ul poziției la {stop_new}; pe CFD-urile crypto poți folosi și trailing stop.” **cfd stock:** „Modifici stop-loss-ul poziției la {stop_new}; pe CFD-urile pe acțiuni nu există trailing stop.” **bvb:** „La brokerul tău, muți ordinul stop la {stop_new}.” | ordine | F22 |
| `poz_pune_stop` | `p.stop = null`, `adv.stopNow` finite and below last, action ≠ IEȘI | avertisment | Pune stop-ul în xStation | **real:** „În xStation: Sell Stop la {stop_now}, pe toată cantitatea, apoi salvează-l aici.” **cfd:** „Pune stop-loss pe poziția CFD la {stop_now}, apoi salvează-l aici.” **bvb:** „La brokerul tău, pune un ordin stop la {stop_now}, dacă îl oferă; altfel urmărește nivelul zilnic. Apoi salvează-l aici.” | ordine | F23 |
| `poz_fara_medie` | P/L < 0 and action ∈ {PĂSTREAZĂ, MUTĂ STOP-UL} | info | Nu face medie în jos | Nu cumpăra în plus ca să cobori prețul mediu și nu adăuga bani ca să salvezi poziția. Stop-ul e planul. | greseli | F40 |
| `poz_valuta` | real, `base ∉ heldCcys` | info | La vânzare: încă 0,5% conversie | Contul nu are {ccy}, așa că XTB schimbă din nou banii la vânzare (~{fee_sell}). | valuta | F14 |
| `poz_cost_noapte` | vehicle cfd | atenție | Cost de ținere: ~{accrued} | Până acum, finanțarea a costat ~{accrued}; fiecare noapte costă ~{per_night}. Cu cât ții mai mult, cu atât costul mănâncă din rezultat. | crypto | F9 F11 |
| `poz_marja` | vehicle cfd, not crypto | atenție | Marja: XTB poate închide singur | Sub 50% nivel de marjă, XTB îți închide automat pozițiile, începând cu cea mai mare pierdere, fără să fie obligat să te anunțe. Verifică nivelul marjei în xStation. | protectie | F6 |
| `rezultate` (held) / `impozit_un_an` | as in §2.6 and §2.12 | | | | | |

**Order and limits**
- **Under IEȘI:** only `poz_iesi` is shown. `rezultate`, `poz_pune_stop` and `poz_fara_medie` are suppressed.
- **Other actions:** at most 2 rows. First the action's how-to, then the highest-severity other row, in this order: `poz_pune_stop`, `rezultate`, `poz_marja`, `poz_cost_noapte`, `poz_fara_medie`, `poz_valuta`, `impozit_un_an`.

**Placeholders**
- `{fee_sell}` = 0,5% × the current value.
- `{accrued}` = value × the CFD's long rate × nights since `p.date`. The rate is CRYPTO 0,097222% for crypto, or `stock:{ccy}` for stock CFDs.
- `{per_night}` = value × that rate.

**Not yet checked:** the „cfd” and „bvb” wordings, and the exact xStation labels, are marked „verifică în xStation” until checked (Appendix A, unverified).

### 2.14 Screen budgets and ordering

- **Instrument card (`execCard`), top to bottom:**
  1. pinned avertisment tips (those that are not vehicle rows);
  2. the vehicle row;
  3. the leverage block (title + first sentence; hidden for NU_E_CAZUL and crypto);
  4. the short row (VINDE);
  5. the steps and their note (CUMPĂRĂ, real);
  6. at most **2 tier-1 tips**, by rank;
  7. `details` „Mai multe sfaturi ({n})” with the rest.
- **By verdict:**
  - AȘTEAPTĂ and FĂRĂ ANALIZĂ: the vehicle row, `alerta_asteapta`, and „Mai multe sfaturi”.
  - VINDE: the vehicle row, the short row, and „Mai multe sfaturi”.
- **Azi:** one size line plus at most one tip line per idea, and one portfolio line in „Pe scurt”.
- **Poziții:** at most 2 rows per position, and one total-risk line.
- **Ordering inside a tier:** severity (avertisment > atenție > info), then `rank`.

---

## 3. The leverage decision

### 3.1 The insight it encodes

With stop-based sizing, the money lost at the stop is `account × risk %`, whatever the leverage [F35]. Leverage changes only the cash tied up as margin, and it adds:

1. **financing** every night on the full position value, even when the position is no bigger than the cash [F9, F10];
2. **a bigger gap loss** for the part of the position that would not fit without leverage: V × gap instead of free × gap [F35, F36];
3. **margin pressure:**
   - below 100% margin level, XTB blocks new orders;
   - below 80%, it warns;
   - below 50%, it closes positions automatically, largest loss first, without having to notify the owner;
   - real shares do not count as CFD margin [F6].

So the honest answer to "merită levier?" is "nu ai nevoie" (the correct size fits in the free cash) or "nu" (a gate fails). POATE needs a correctly sized position that does not fit **and** every gate passing.

**With XTB's costs of 07.12.2026, POATE cannot occur for this owner.** Three reasons:
- **Stock and ETF CFDs:** for the 28 nights of the plan's time limit, the cheapest row costs 0,01929% × 28 + 0,30% markup = 0,84% of the value. The `vol` gate and T12's stop clamp (≤ 3 × ATR) cap the stop at 6%. So the cost is ≥ 0,14 R, above the 0,07 R threshold.
- **Margin:** an assumed 50% margin and a 3× cover need free cash ≥ 1,5 × V. That never holds when V does not fit.
- **Index CFDs:** they are not proposed at all (§3.2). XTB's smallest DE40 position is ~1.200 € [F45]. On a 1.000 € account, a 1% risk at a typical index stop calls for ~240 €.

A property test pins all of this. The POATE branch stays, tested with a synthetic knowledge base, so the answer stays right if costs, the account or the plan horizon change.

### 3.2 Scope by vehicle kind

| Vehicle kind (§3.10) | Verdict CUMPĂRĂ with a plan | Other verdicts |
|---|---|---|
| `real` (stock_us, stock_eu, etf at XTB) | full decision (§3.5) | NU_E_CAZUL (hidden) |
| `cfd_only` (crypto) | NU, primary `crypto` (hidden on the card; in the prompt) | NU_E_CAZUL (hidden) |
| `proxy` (index or commodity with an ETF/ETC at XTB) | NU, primary `vehicle` (shown: the CFD minimum) | NU_E_CAZUL (hidden) |
| `none_at_broker` (BVB) | NU_E_CAZUL (hidden; the vehicle row says it) | NU_E_CAZUL (hidden) |
| `context`, `inverse`, `forex` | NU_E_CAZUL (hidden) | NU_E_CAZUL (hidden) |

The app never proposes a CFD on an index, a commodity, forex or crypto.

### 3.3 Inputs and their sources

The leverage function fails closed on every missing input. Information-only tips may fall back (§2.6).

| Input | Instrument page | Azi (idea card) | Missing → leverage | Missing → info tips |
|---|---|---|---|---|
| verdict, confidence | `inst.advice.verdict/confidence` | `top.v`, `top.cf` | NU_E_CAZUL | no tip |
| plan entry / entry_alt / stop / t1 / t2 | `inst.advice.plan` | `top.plan.{e, ea, s, t1, t2}` | NU_E_CAZUL | no steps |
| symbol, class, quote currency, exchange | `inst.symbol/class/currency/exchange` | `top.s/c/cur`, `latest.instruments[].x` | — | no session tip |
| tradable, liquid | `inst.tradable/liquid` | `latest.instruments[].tr/lq` | `liquid` ✗ | treated as true |
| ATR % | `inst.atr / inst.last × 100` | `top.ap` (**new**, T13) | `vol` ✗ | — |
| risk flags | `inst.advice.risk_flags[].code` | `top.flags` | — | — |
| earnings date | `inst.earnings_date` + `inst.earnings_checked` (**new**, T13); then `live.earnings` | `top.ed` + `top.ek` (**new**, T13); then `live.earnings` | stocks: `events` ✗ („Nu știu data rezultatelor”) | `earnings` flag only |
| macro events | `macro` flag; `live.calendar` when `live.meta.calendar_ok_at` is < 36 h old | same | `events` ✗ („Nu am calendarul economic”) | flag only |
| account, account currency, risk % | `settings`, or the calculator's live values (`v.calc`) | `settings` | — | — |
| cfd_ok, max_lev, acc_ccys, first_trade, cfd_ok_at | `settings` (**optional keys**, §4.4) | same | defaults: false / 1 / ["EUR","USD"] / absent / absent → owner gates ✗ | defaults |
| positions | `state.positions` | same | [] | [] |
| position values | `qty × latest.instruments[].l` (entry price without a row), converted with `latest.fx`; CFD positions count their assumed margin | same | unconvertible → `portfolio` ✗ | excluded and listed |
| FX | `latest.fx` | same | NU_E_CAZUL („Nu am cursul de schimb…”) | no size |
| mood | the newer of `live.mood.level` and `latest.mood.level` | same | `vol` ✗ | LINIȘTE |
| held positions' bars (correlation) | their inst files (`pozitii.loadInsts`) | — (Azi skips it) | `theme` ✗ while unknown | no `corelatie` tip |
| scorecard | `/data/scorecard.json` `by_class[cls]` (M3 T9 writes it, M3 T10 reads it) | same | `probation` ✗ | — |
| thresholds, financing, contracts | `kb/execution.json` (§4.2) | same | `tips.DEFAULT_KB` | same |
| now | injected epoch ms | same | — | — |

### 3.4 Derived quantities and the recommended size

```
rpu        = entry − stop                         stop_pct = rpu / entry × 100
risk_acc   = account × risk_pct / 100
size0      = sizing.positionSize({account, accountCcy, riskPct, riskPerUnit: rpu, entry, instCcy, fx, step: qtyStep(cls)})
ideal_qty  = size0.idealQty                       (never the whole-account cap)
V          = convert(ideal_qty × entry, instCcy → accCcy)        loss = convert(ideal_qty × rpu, instCcy → accCcy)
real_open  = Σ real positions qty × (row.l ?? entry), converted
cfd_margin = Σ CFD positions value × stock_cfd.margin_assumed_pct/100 (crypto: 50%)
free       = max(0, account − real_open − cfd_margin)
fits       = V ≤ fit_share × free                  (fit_share = 1.0) [J2]
fx_fee     = base ∈ heldCcys ? 0 : costs.fx_conversion_pct/100
buy_tax    = cls = stock_eu ? costs.buy_tax_pct[suffix]/100 : 0
fit_qty    = floorStep(convert(free → instCcy) / (entry × (1 + fx_fee + buy_tax)), step)
half_qty   = floorStep(ideal_qty / 2, step)
half       = "rezultate" if (0 ≤ ed ≤ 14 or the earnings flag) | "pericol" if mood = PERICOL | "corelatie" if a held ρ ≥ 0,7 | null
qty (recommended) = min(ideal_qty, fit_qty), then min(that, half_qty) when half ≠ null
limited_by = "half" | "cash" | "ideal"
CFD row    = kb.classes[cls].cfd_fin_by_ccy[base]          (real kind only; e.g. stock:USD)
nights_exp = round(hold.expected_sessions × 7/5) = 14      nights_max = round(hold.max_sessions × 7/5) = 28
fin_exp    = V × rate_long/100 × nights_exp                fin_max = V × rate_long/100 × nights_max
markup     = V × stock_cfd.markup_pct/100 (0,30%)
gain_t1    = V × (t1 − entry)/entry
conv       = base ≠ accCcy ? gain_t1 × stock_cfd.pl_conversion_pct/100 (0,5%) : 0
cost_max   = fin_max + markup + conv                       cost_R = cost_max / loss      cost_share = cost_max / gain_t1
thr        = min(cost_max_r, by_class.avg_r / 3)           (cost_max_r = 0,07; 0,07 when no scorecard) [J4]
min_value  = stock_cfd.min_value[base]                     (USD 50, EUR 100, GBP 100; else unknown) [F46, J11]
margin_min = V × stock_cfd.margin_assumed_pct/100          (50%) [J9]
max_lev_eff= cfd_ok ? max_lev : 1                          exposure = (real_open + V) / account
gap        = max(gap_stress_pct, 1,5 × stop_pct)           (10% or more) [J8]
gap_loss   = V × gap/100    gap_R = gap_loss / loss         gap_loss_fit = fit_value × gap/100
total_risk = (Σ held open risk + loss) / account × 100      (held open risk = qty × max(0, (last ?? entry) − stop), converted)
theme_risk = (loss + Σ open risk of held positions with ρ ≥ 0,7) / account × 100
entries7   = held positions dated within the last 7 Bucharest days
```

For a crypto or BVB instrument, `recommendedSize()` returns the same numbers with `verb: "theoretical"` and a reason. Context, proxy, inverse and forex instruments get no size (`verb: "context"`).

### 3.5 Gates and precedence

**Answers decided before any gate:**
1. Verdict ≠ CUMPĂRĂ or no plan → **NU_E_CAZUL**.
2. `kind ∈ {context, inverse, forex, none_at_broker}` → **NU_E_CAZUL**.
3. `kind = cfd_only` → **NU**, primary `crypto`.
4. `kind = proxy` → **NU**, primary `vehicle`.

**`real` kind:**
1. The stop is not finite or not below the entry → **NU**, primary `stop` (one sentence).
2. The size cannot be computed (missing FX) → **NU_E_CAZUL** („Nu am cursul de schimb…”).
3. `risk_pct > thresholds.risk_max_pct` (1), from settings or the calculator → **NU**, primary `risk`.
4. `fits` → **NU_E_NEVOIE**.
5. Every gate below is evaluated. The first failing gate in table order is `primary` → **NU**.
6. Nothing fails → **POATE**.

| # | id | Group | Passes when | Fails closed when |
|---|---|---|---|---|
| 1 | `owner_cfd` | owner | `settings.cfd_ok === true` | — |
| 2 | `experience` | owner | `first_trade` ≥ 90 days ago **and** `cfd_ok_at` ≥ 7 days ago | either key absent |
| 3 | `owner_lev` | owner | `max_lev_eff > 1` | — |
| 4 | `probation` | owner | the scorecard's `by_class[cls]` has n ≥ 30 and `avg_r > 0` | no scorecard, no class entry, `avg_r` null |
| 5 | `credible` | trade | confidence = ridicată | — |
| 6 | `events` | trade | stocks: earnings date known and outside 0–28 days, or checked with none in 28 days; no `earnings` flag. All: no `macro` flag, and a fresh calendar has no impact-3 event for `base` today or tomorrow | stock date unknown; calendar not fresh |
| 7 | `vol` | trade | ATR % ≤ 2,0, no `volatil` flag, mood known and ≠ PERICOL | ATR or mood unknown |
| 8 | `liquid` | trade | `liquid === true`, no `illiquid` flag | unknown |
| 9 | `portfolio` | portfolio | no held position without a stop, every position value known, `total_risk` ≤ 4% | — |
| 10 | `theme` | portfolio | for every held position, the correlation is known; if ρ ≥ 0,7, `theme_risk` ≤ 2% | a held position's correlation unknown |
| 11 | `pace` | portfolio | `entries7` ≤ 2 | — |
| 12 | `min_size` | CFD | `V ≥ min_value` | min value unknown |
| 13 | `cost` | CFD | rate known and `cost_R ≤ thr` | rate unknown |
| 14 | `exposure` | CFD | `exposure ≤ max_lev_eff` | — |
| 15 | `margin` | CFD | `free ≥ margin_cover × margin_min` (3×) | — |

**Clause.** When `primary` is an owner gate, the first failing non-owner gate becomes the clause appended to the owner sentence (§3.6). With `cfd_ok` false, `min_size`, `exposure` and `margin` are never used as the clause, and never listed as rows: they only restate that CFDs are off.

**Removed from the draft:**
- `hold`: it compared two constants.
- `rr`: T12 guarantees rr1 ≥ 1,5 for CUMPĂRĂ. A test asserts the invariant instead.

**Output:**

```
{ answer: "NU_E_CAZUL" | "NU" | "NU_E_NEVOIE" | "POATE",
  primary: "plan" | "kind" | "crypto" | "vehicle" | "stop" | "fx" | "risk" | gate id | null,
  clause: gate id | null, failing: [gate ids], visible: bool, tone: "info" | "warn" | "strong",
  title_ro, text_ro (≤ 2 sentences), first_ro, why: {kind: "fits" | "reasons", rows: [{id, label_ro}]},
  checklist: [{id, ok, cond_ro}] | null (only when cfd_ok is true), calc_ro: string[] | null,
  cfd_ro: {lines: string[], steps: string[]} | null (POATE only),
  numbers: {stop_pct, atr_pct, risk_acc, ideal_qty, V, pct_acc, loss, free, fits, qty, value, rec_loss, half,
            fit_qty, fit_value, fit_loss, cfd: {key, rate_long, nights_exp, nights_max, fin_exp, fin_max, markup,
            conv, cost_max, cost_R, gain_t1, cost_share, thr, min_value, margin_min}, exposure, total_risk,
            theme_risk, gap, gap_loss, gap_R, gap_loss_fit, proxy?: {key, min_acc, min_loss, min_pct, x}} }
```

### 3.6 Copy per answer (exact)

**Tone and visibility**

| Answer | Tone | Visible on the card |
|---|---|---|
| NU_E_NEVOIE | info | yes |
| NU with an owner primary (`owner_cfd`, `experience`, `owner_lev`, `probation`) or `risk` | info | yes |
| NU with `vehicle` | info | yes |
| NU with `stop`, a trade, portfolio or CFD gate | warn | yes |
| NU `crypto` | warn | no (the vehicle row says it) |
| POATE | strong: a distinct border and the label „Variantă cu riscuri” | yes |
| NU_E_CAZUL | info | no, except primary `fx` |

**Titles:** „Levier: nu ai nevoie”, „Levier: nu”, „Levier: nu e exclus” (POATE), „Levier: nu e cazul”.

**NU_E_NEVOIE**
> Poziția corectă, ~{V} ({pct} din cont), încape în banii tăi liberi. Un CFD n-ar schimba pierderea la stop (~{loss}); ar adăuga doar costuri, până la ~{cost_max} în {sessions_max}.

`{sessions_max}` = `plural(hold.max_sessions, "zi de bursă", "zile de bursă")` („20 de zile de bursă”). When the financing rate is unknown, the second sentence ends „…; ar adăuga doar costuri în fiecare noapte.”

**NU.** `text_ro` is the reason sentence (with its clause) plus one more sentence:
- **when it does not fit:** the alternative, from the table below;
- **`risk` and it fits:** „Oricum, poziția (~{pct} din cont) încape în banii tăi liberi.”;
- **`stop`:** nothing more (one sentence);
- **`crypto`:** „Pentru tine, la început, crypto deloc.”;
- **`vehicle`:** „Fără levier: {etf_kind}-ul {p1}, pe pagina lui vezi verdictul și planul.”

| Case | Alternative sentence |
|---|---|
| default | Fără levier: cumperi cât încape, ~{qty} ({value}), cu risc ~{rec_loss}; e în regulă să riști mai puțin. |
| half = rezultate | Fără levier: intră după raport sau acum cu cel mult jumătate (~{qty}). |
| half = pericol | Fără levier: azi cel mult jumătate (~{qty}), cu ordin limită. |
| half = corelatie | Fără levier: cel mult jumătate (~{qty}), pentru că seamănă cu {sym}, deja în portofoliu. |
| fit_qty = 0 | Banii liberi nu ajung nici pentru cantitatea minimă ({step}): sari peste această idee. |

When positions are open and the trade does not fit, „De ce?” adds: „Cu mai puține poziții deschise, poziția corectă ar încăpea fără levier.”

**Reasons.** Each gate has four strings:
- `sentence_ro`, used when it is primary;
- `clause_ro`, appended after an owner sentence as „…, iar aici {clause}.”;
- `label_ro`, a row in „Motive să nu folosești levier”;
- `cond_ro`, a row in the full checklist.

| id | sentence_ro | clause_ro | label_ro | cond_ro |
|---|---|---|---|---|
| `crypto` | La XTB nu există crypto fără levier: orice poziție e un CFD 1:2, care costă ~0,1% din valoare în fiecare noapte. | — | — | — |
| `vehicle` (CFD minimum known and > V) | {name} nu se cumpără direct, iar cel mai mic CFD pe {cfd_name} la XTB valorează ~{min_acc}: la stop ai pierde ~{min_loss} ({min_pct} din cont), nu {risk}%. | — | — | — |
| `vehicle` (minimum unknown) | {name} nu se cumpără direct: la XTB ar fi un CFD, cu finanțare plătită în fiecare noapte. | — | — | — |
| `vehicle` (minimum ≤ V) | {name} nu se cumpără direct, iar aplicația nu propune CFD-uri pe indici și mărfuri, ci ETF-ul care îl urmărește. | — | — | — |
| `stop` | Planul nu are un stop valid, iar fără stop nu se discută levier. | — | — | — |
| `risk` | Cu {risk}% risc pe tranzacție, levierul nu se discută: planul tău e de cel mult 1%. | — | — | — |
| `owner_cfd` | Ești la început: CFD-urile sunt oprite, cum e recomandat. | — | CFD-urile sunt oprite (recomandat la început) | Ai pornit CFD-urile în Setări |
| `experience` (no `first_trade`) | Ești la început: levierul se discută abia la 3 luni după prima poziție salvată în aplicație. | — | Încă nu au trecut 3 luni de la prima poziție salvată | Cel puțin 3 luni de la prima poziție și 7 zile de la pornirea CFD-urilor |
| `experience` (too recent) | Ești la început: levierul se discută abia după {date_ro}, la 3 luni de la prima poziție. | — | (same) | (same) |
| `experience` (cooling-off) | Ai pornit CFD-urile pe {date_ro}: aplicația le ia în calcul abia după 7 zile. | — | Au trecut mai puțin de 7 zile de la pornirea CFD-urilor | (same) |
| `owner_lev` | Ai ales fără levier în Setări. | — | Ai ales fără levier | Ai ales un levier maxim peste 1:1 |
| `probation` (no scorecard) | «Scor» nu are încă date, deci nu există dovezi că recomandările câștigă. | — | «Scor» nu are încă date | «Scor» (pe hârtie): cel puțin 30 de tranzacții pe {class_name}, cu rezultat mediu pozitiv |
| `probation` (n < 30) | În «Scor» sunt doar {n} tranzacții închise pe {class_name}; levierul se discută de la 30. | — | «Scor» (pe hârtie), {class_name}: {n} tranzacții, {avg} R în medie: prea puține ca dovadă | (same) |
| `probation` (avg ≤ 0) | Pe {n} tranzacții cu {class_name}, rezultatul mediu din «Scor» e {avg} R, nu pozitiv. | — | «Scor» (pe hârtie), {class_name}: rezultat mediu {avg} R | (same) |
| `credible` | Levierul se ia în calcul doar la încredere ridicată; aici încrederea e {conf}. | încrederea e doar {conf} | Încrederea e {conf}, nu ridicată | Încredere ridicată |
| `events` (earnings known) | Compania își anunță rezultatele {when}, cât ai ține poziția, iar prețul poate sări peste stop. | compania își anunță rezultatele {when} | Rezultate financiare {when} | Fără rezultate în următoarele 28 de zile; fără anunț economic azi sau mâine |
| `events` (earnings unknown) | Nu știu când își anunță compania rezultatele, iar în ziua raportului prețul poate sări peste stop. | nu știu data rezultatelor | Nu știu data rezultatelor | (same) |
| `events` (macro) | Azi sau mâine are loc un anunț economic important, iar prețul poate sări. | azi sau mâine e un anunț economic important | Anunț economic azi sau mâine | (same) |
| `events` (calendar unknown) | Nu am calendarul economic de azi și mâine, deci nu știu dacă urmează un anunț important. | nu am calendarul economic | Nu am calendarul economic | (same) |
| `vol` (ATR) | Se mișcă în medie {atr} pe zi; levierul se discută doar sub 2%. | se mișcă {atr} pe zi | Se mișcă {atr} pe zi | Se mișcă sub 2% pe zi, iar piața nu e în PERICOL |
| `vol` (PERICOL) | Piața e în PERICOL azi. | piața e în PERICOL | Piața e în PERICOL | (same) |
| `vol` (unknown ATR, Azi) | Nu am volatilitatea zilnică; deschide instrumentul pentru calculul complet. | nu am volatilitatea | Nu am volatilitatea | (same) |
| `vol` (unknown mood) | Nu știu starea pieței de azi. | nu știu starea pieței | Nu știu starea pieței | (same) |
| `liquid` | Se tranzacționează puțin, deci ieșirea la prețul dorit poate fi grea. | se tranzacționează puțin | Se tranzacționează puțin | Se tranzacționează destul |
| `liquid` (unknown) | Nu știu cât de lichid e. | nu știu lichiditatea | Nu știu lichiditatea | (same) |
| `portfolio` (no stop) | Ai poziții fără stop salvat, deci riscul total nu se poate calcula. | ai poziții fără stop | Ai poziții fără stop | Risc deschis total sub 4%, toate pozițiile cu stop |
| `portfolio` (over) | Cu această poziție, riscul deschis ar ajunge la ~{total_risk} din cont, peste 4%. | riscul deschis ar ajunge la {total_risk} | Riscul deschis ar ajunge la {total_risk} din cont | (same) |
| `portfolio` (value unknown) | Nu am putut calcula valoarea tuturor pozițiilor tale. | nu știu valoarea tuturor pozițiilor | Valoarea unor poziții nu se poate calcula | (same) |
| `theme` | Seamănă cu {sym}, deja în portofoliul tău: împreună ar risca ~{theme_risk} din cont, peste 2%. | seamănă cu {sym}, deja în portofoliu | Seamănă cu {sym}, deja în portofoliu | Nu seamănă cu pozițiile tale (sau riscul comun e sub 2%) |
| `theme` (unknown) | Nu am putut verifica dacă seamănă cu pozițiile tale. | nu am verificat asemănarea cu pozițiile tale | Nu am verificat asemănarea cu pozițiile tale | (same) |
| `pace` | Ai deschis deja {n_poz} în ultimele 7 zile; când tranzacționezi des, levierul face mai mult rău. | ai deschis {n_poz} în 7 zile | {n_poz} în 7 zile | Cel mult 2 poziții noi în ultimele 7 zile |
| `min_size` | Cel mai mic CFD pe {name} la XTB valorează ~{min_value_text}, peste mărimea corectă (~{V}). | cel mai mic CFD e prea mare | Cel mai mic CFD e prea mare | Cel mai mic CFD încape în mărimea corectă |
| `min_size` (unknown) | Nu știu mărimea minimă a CFD-ului; verifică în xStation. | nu știu mărimea minimă a CFD-ului | Nu știu mărimea minimă a CFD-ului | (same) |
| `cost` | Un CFD ar costa ~{cost_max} în {sessions_max}, adică {cost_share} din câștigul posibil, dacă prețul ajunge la ținta 1. Costul îl plătești în orice caz; câștigul nu e garantat. | un CFD ar costa ~{cost_max} | Un CFD ar costa ~{cost_max} ({cost_share} din câștigul posibil) | Costul CFD-ului sub ~{thr_money} în {sessions_max} |
| `cost` (unknown) | Nu știu costul de finanțare pentru acest CFD; verifică în xStation. | nu știu costul CFD-ului | Nu știu costul CFD-ului | (same) |
| `exposure` | Toate pozițiile ar ajunge la de {x} ori contul, peste limita ta de {max} ori. | expunerea ar trece de limita ta | Expunerea ar ajunge la de {x} ori contul | Expunerea totală sub limita ta (de {max} ori contul) |
| `margin` | Banii liberi ({free}) nu acoperă de 3 ori garanția presupusă (~{margin_min}). | banii liberi nu acoperă garanția de 3 ori | Banii liberi nu acoperă de 3 ori garanția | Bani liberi pentru de 3 ori garanția |

The `cost` sentence is the only reason with two sentences. When it is primary, the alternative sentence moves into „De ce?”.

**Placeholders**
- `{pct}`, `{total_risk}`, `{theme_risk}`, `{cost_share}`: `num(x, 0) + "%"`.
- `{atr}`, `{min_pct}`: `num(x, 1) + "%"`.
- `{x}`, `{max}`: `trimNum(x, 2)` („1,04”, „1,5”).
- `{thr_money}` = thr × loss, in money.
- `{class_name}`: `format.className(cls)`, in lower case.
- `{avg}`: `num(avg_r, 2)`.

**POATE**
> Varianta recomandată rămâne fără levier: cumperi cât încape, ~{qty} ({value}), cu risc ~{rec_loss}. Regulile aplicației nu exclud aici un CFD, dar el costă ~{cost_max} în {sessions_max} și are riscuri în plus.

The CFD material sits only inside the collapsed `details` „Dacă alegi totuși CFD-ul”, after the disclosures:
1. `loss_share.text_ro`: „79% dintre conturile de retail pierd bani pe CFD-uri la XTB (cifra afișată de XTB în decembrie 2026). Sub 50% nivel de marjă, XTB îți închide automat pozițiile și nu e obligat să te anunțe.”
2. „La stop, pierderea rămâne ~{loss}, ca fără levier.”
3. „Dacă prețul se deschide cu {gap} mai jos, pierzi ~{gap_loss} cu CFD-ul (de {gap_R} ori riscul plănuit) și ~{gap_loss_fit} fără levier.”
4. „Garanția presupusă: ~{margin_min} (50% din valoare; valoarea exactă o vezi în xStation, ⓘ).”
5. The CFD steps:
   0. „Încearcă întâi pașii în contul demo XTB.”
   1. „În xStation alege CFD-ul pe {xtb_symbol} (nu acțiunea reală) și setează volumul la {ideal_qty}; verifică în fereastra ordinului că valoarea poziției e ~{V_inst}. Dacă nu se potrivește, nu deschide.”
   2. „Atașează stop-loss la {stop} și take-profit la {t1} chiar pe ordin.”
   3. „Verifică în xStation (ⓘ) garanția cerută și finanțarea pe noapte.”
   4. „Seara, verifică nivelul marjei: sub 50%, XTB închide singur pozițiile.”

The real/ETF steps stay the main steps. Azi shows „Nu încape tot: cumperi mai puțin” for POATE too.

**NU_E_CAZUL** (prompt only, except `fx`)
- AȘTEAPTĂ: „Nu e momentul să intri, deci nici levierul nu se pune.”
- VINDE: „Verdictul e VINDE: nu cumperi și nu deschizi short.”
- FĂRĂ ANALIZĂ: „Fără analiză nu există plan, deci nici levier.”
- context, inverse, forex: „Nu se cumpără fără CFD; îl folosești doar ca să înțelegi piața.”
- BVB: „XTB nu oferă acțiuni de la Bursa de Valori București, deci levierul nu se pune.”
- fx: „Nu am cursul de schimb, așa că nu pot calcula mărimea.”

### 3.7 „De ce?” and „Calculul”

**„De ce?”** (a `details` element)
- **NU_E_NEVOIE:** one row with a check icon and the sr-only label „motiv”: „Încape în banii tăi: {V} din {free} liberi ({pct} din cont).”
- **NU:** the remaining sentence of `text_ro`, then „Motive să nu folosești levier:” and the `label_ro` of each failing gate (neutral info icon, never a red ✗), then the extra lines.
  - With `cfd_ok` false: the rows are `owner_cfd` plus the failing gates among `credible`, `events`, `vol`, `liquid`, `portfolio`, `theme`, `pace` and `cost`.
  - With `cfd_ok` true: every failing gate, then the block „Ce ar trebui să fie adevărat ca levierul să aibă sens”. It lists all 15 `cond_ro` rows, each marked with the icon `check` (sr-only „îndeplinit”) or `close` (sr-only „nu”), in a neutral colour.
- **POATE:** the checklist, all rows marked as met.

**„Calculul”** (a `details` element; real kind, CUMPĂRĂ). Money in the account currency:
- „Mărimea corectă: {ideal_qty} ≈ {V} ({pct} din cont)”
- „Distanța până la stop: {stop_pct} · pierderea la stop: ~{loss}, aceeași cu sau fără levier”
- „Bani liberi acum: {free} (contul minus pozițiile reale deschise)”
- With `cfd_ok` false: „Un CFD te-ar costa ~{cost_max} în {sessions_max}: finanțare ~{fin_max}, adaos ~{markup}{conv_part}”. `{conv_part}` is „, conversie ~{conv}” when conv > 0. No margin figure appears.
- With `cfd_ok` true, these lines instead:
  - „Finanțare: ~{fin_exp} pe {nights_exp}, ~{fin_max} pe {nights_max}”
  - „Adaos XTB în preț: ~{markup} (0,30% dus-întors){conv_part}”
  - „Garanție presupusă: ~{margin_min} (50% din valoare; XTB cere 20–100% pe acțiuni, verifică în xStation, ⓘ)”
- „Câștigul posibil, dacă prețul ajunge la ținta 1: ~{gain_t1}; costul ar lua {cost_share} din el ({cost_R} R)”
- „Scenariu rău: deschidere cu {gap} mai jos → pierdere ~{gap_loss} (de {gap_R} ori riscul plănuit)”
- Footer: „Estimări din tabelele XTB în vigoare la {financing_as_of}; XTB le schimbă săptămânal.” When `now − as_of` > 60 days, it adds „(cifre posibil vechi)”.

`{nights_exp}` and `{nights_max}` go through `plural(n, "noapte", "nopți")` („14 nopți”, „28 de nopți”). `{cost_R}` is `num(x, 2)`.

### 3.8 Financing-cost estimate

Rates are % of the position value per night, as `[long, short]`, positive = the owner pays. They come from XTB's swap tables in force from 07.12.2026 [F10, F11].
- **Charged every night, weekends included, on the full position value** [F9].
- **Stock and ETF CFDs:** 0,30% round-trip markup [F13, F46], plus 0,5% conversion of the P/L when the CFD's currency differs from the account's [F14, F46].
- **Which rows are used where:**
  - the gate uses only the `stock:*` rows;
  - the commodity rows feed the ETC vehicle text;
  - the other rows feed the lessons.

| Key | Instruments | Long %/night | ≈ long %/year | Short %/night |
|---|---|---|---|---|
| `stock:USD` | US stocks, USD ETFs | 0,02367 | 8,6 | 0,00133 |
| `stock:EUR` | EUR-listed stocks and ETFs | 0,01929 | 7,0 | 0,00571 |
| `stock:GBP` | UK stocks, GBP/GBp ETFs | 0,02357 | 8,6 | 0,00143 |
| `stock:PLN` | Warsaw stocks | 0,02256 | 8,2 | 0,00244 |
| `US500` `US100` `US30` `US2000` | US index CFDs | 0,022194 | 8,1 | 0,000028 |
| `DE40` | DAX | 0,017903 | 6,5 | 0,004319 |
| `EU50` `FRA40` | Euro Stoxx 50, CAC 40 | 0,019292 | 7,0 | 0,005708 |
| `UK100` | FTSE 100 | 0,023572 | 8,6 | 0,001428 |
| `GOLD` | gold | 0,034694 | 12,7 | 0,012528 |
| `SILVER` | silver | 0,038861 | 14,2 | 0,016694 |
| `OIL.WTI` `OIL` `NATGAS` | oil, gas | 0,043028 | 15,7 | 0,020861 |
| `EURUSD` | EUR/USD | 0,008456 | 3,1 | −0,000125 (credit) |
| `CRYPTO` | crypto CFDs | 0,097222 | 35,5 | 0,027778 |

CHF, SEK, NOK and DKK stocks have no row. For them `cost` fails closed („verifică în xStation”).

### 3.9 Worked examples

**Common settings, unless stated:**
- account 1.000 €, risk 1%, `acc_ccys` [EUR, USD], `cfd_ok` false, `max_lev` 1;
- no positions, mood LINIȘTE, no scorecard;
- fixture `latest.fx` (USD 1,087, RON 5,347, GBP 0,86);
- `now` = 2026-12-08 09:00 UTC.

Every number was computed with a scratch prototype of §3.4–3.5 that uses the real `web/lib/sizing.js` and `web/lib/format.js`. The plan pins them as test expectations.

| # | Case (data) | Vehicle | Answer (primary) | Key numbers | Other tips |
|---|---|---|---|---|---|
| 1 | NVDA CUMPĂRĂ ridicată (fixture levels: 138,00 $, ATR 2,93%, stop 129,922, t1 151,733); the `earnings` flag removed; `earnings_date` 2027-01-17, checked | `veh_real_stock` | NU_E_NEVOIE | qty 1,34 ≈ 170,12 € (17%); loss 9,96 €; CFD: fin_exp 0,56 €, fin_max 1,13 €, markup 0,51 €, conv 0,08 €, cost_max 1,72 € (0,17 R, 10% of the 16,93 € T1 gain); gap 10% → 17,01 € (1,7 R) | steps (US, after 17:00); `valuta_subcont` (USD); `alerta_tinta`; tier 2: `deschidere`, `ore_extinse`, `ordin_*`, `fara_trailing`, `impozit` |
| 2 | ETH-USD CUMPĂRĂ ridicată (fixture: 1.469, stop 1.306,17 = 11,1%) | `veh_crypto` (avertisment) | NU (`crypto`), hidden | theoretical 0,0667 unități ≈ 90,14 € | no steps; calculator and Azi: „Mărime teoretică ~0,0667 unități (la XTB: doar CFD)” |
| 3 | TLV.RO CUMPĂRĂ ridicată (36,50 lei, stop 34,9025) | `veh_bvb` (avertisment) | NU_E_CAZUL, hidden | theoretical 33 de acțiuni ≈ 225,27 € | `bvb_ordine`; calculator: „Mărime teoretică ~33 de acțiuni (nu se poate la XTB)” |
| 4 | ^GSPC CUMPĂRĂ (constructed: 7.297, stop 7.057 = 3,3%) | `veh_proxy` „Prin ETF: CSPX.L” (XTB CSPX.UK), with its own verdict (fixture: AȘTEAPTĂ) | NU (`vehicle`) | right size 304,04 €; smallest US500 CFD 0,005 × 50 $ × 7.297 = 1.824,25 $ ≈ 1.678,24 € (5,5×); at the stop it loses ~55,20 € (5,5% of the account) | chips CSPX.L, SXR8.DE, VUAA.DE, VUSA.L; no steps |
| 5a | AMD VINDE medie, **held** | `veh_real_stock` | NU_E_CAZUL, hidden | — | `short_detinut` (variant iesi); Poziții: IEȘI + `poz_iesi` |
| 5b | AMD VINDE medie, **not held** | `veh_real_stock` | NU_E_CAZUL, hidden | — | `short_nu` |
| 6 | SAP.DE (constructed: 200,00 €, ATR 1,2%, stop 196,40 = 1,8%, t1 206,12; earnings 2026-12-11 = 3 days, flag; one position worth 600 € with 10 € open risk; `cfd_ok` true, `max_lev` 1,5, `first_trade` 2026-08-01, `cfd_ok_at` 2026-11-20; scorecard stock_eu n 34, avg 0,12 R; calendar fresh, none) | `veh_real_stock` | NU (`events`); also failing `cost`, `margin` | ideal 2,77 ≈ 554 € > 400 € free; recommended 1,38 (half) ≈ 276,00 €, risk 4,97 €; cost_max 4,65 € (0,47 R > thr 0,04; 27% of the T1 gain); exposure 1,15× | `rezultate` (avertisment, pinned); step 2 „Ideal, intri după raport…” |
| 6b | TSLA fixture (410,00 $, stop 388,153 = 5,3%; the `earnings` flag „în 5 zile”, `earnings_date` 2026-12-13) | `veh_real_stock` | NU_E_NEVOIE | ideal 0,49 ≈ 184,82 € (18%); recommended 0,24 (half) ≈ 90,52 €, risk 4,82 €; cost_max 1,86 € | the consultant's earnings row gets the action line; step 2 „Ideal, intri după raport (13 dec)…” |
| 7 | Extreme ATR (constructed: 40,00 $, ATR 7%, `volatil`, stop 2×ATR = 14%) | `veh_real_stock` | NU_E_NEVOIE | 1,94 ≈ 71,39 € (7%); gap max(10, 21) = 21% → 14,99 € (1,5 R) | the consultant's `volatil` row |
| 8 | ALV.DE fixture (medie; 372,00 €, stop 353,088 = 5,1%, entry_alt 356,87) | `veh_real_stock` | NU_E_NEVOIE | 0,52 ≈ 193,44 € (19%); cost_max 1,63 € | `fractiuni`; steps with „(sau la 356,87 €, dacă aștepți retestarea)”; Frankfurt 10:00 → after 10:30 |
| 9 | ^GDAXI CUMPĂRĂ (constructed: 24.000, stop 3 × ATR = 4,2%) | `veh_proxy` „Prin ETF: EXS1.DE” (XTB DAXEX.DE) | NU (`vehicle`) | right size 238,10 €; smallest DE40 CFD 0,002 × 25 € × 24.000 = 1.200,00 € (5,0×); loss at the stop ~50,40 € (5,0%) | — |
| 10 | SIE.DE (constructed: 266,00 €, ATR 1,5%, stop 1,5 × ATR = 2,25%; earnings in 60 days, checked; settings, position and scorecard as in 6) | `veh_real_stock` | NU (`cost`); also `margin` | ideal 1,67 ≈ 444,22 € > 400 € free; recommended = fit 1,50 ≈ 399,00 €, risk 8,98 €; cost_max 3,73 € (fin_max 2,40 + markup 1,33; 0,37 R > thr 0,04; 22% of the T1 gain); margin 222,11 € × 3 > 400 € | steps with ~1,5 acțiuni |
| 10b | 10 with the defaults (`cfd_ok` false, no scorecard) | `veh_real_stock` | NU (`owner_cfd`, clause `cost`) | as in 10; thr 0,07 | — |
| 11 | 10 with a **test-only** kb (stock:EUR long 0,002, markup 0,05%, margin 20%) and scorecard stock_eu n 40, avg 0,30 R | `veh_real_stock` | **POATE** | cost_max 0,47 € (0,047 R ≤ 0,07); margin 88,84 € × 3 ≤ 400 €; exposure 1,04×; gap 10% → 44,42 € with the CFD vs 39,90 € without | CFD lines and steps under „Dacă alegi totuși CFD-ul” |
| 12 | 11 with the calculator's risk at 1,5%, 2% or 5% | — | NU (`risk`) every time, never POATE | ideal 2,50 / 3,34 / 8,35 acțiuni | — |

**Property** (shipped kb): for every `stock:*` row, 28 nights plus the 0,30% markup cost ≥ 0,84% of the value. The cost is ≥ 0,14 R for any stop ≤ 6%, so `vol` and `cost` never pass together.

**Rendered: Example 1, leverage block**
> **Levier: nu ai nevoie**
> Poziția corectă, ~170,12 € (17% din cont), încape în banii tăi liberi. Un CFD n-ar schimba pierderea la stop (~9,96 €); ar adăuga doar costuri, până la ~1,72 € în 20 de zile de bursă.
> ▸ De ce? — Încape în banii tăi: 170,12 € din 1.000,00 € liberi (17% din cont).

**Rendered: Example 1, steps**
> **Dacă hotărăști să intri:**
> 1. În xStation caută NVDA.US și alege acțiunea reală (STC), nu CFD-ul.
> 2. Când poți urmări piața, după 17:00 (ora României), și doar dacă prețul e încă peste $129,92: Buy Limit (cumpărare la preț limită) la $138,00, pentru ~1,34 acțiuni, valabil doar azi.
> 3. Imediat după execuție: Sell Stop (vânzare automată la un preț mai mic) la $129,92, pe toată cantitatea cumpărată.
> 4. Seara, anulează Buy Limit-ul dacă nu s-a executat: verdictul și planul se refac în fiecare seară.
> 5. La ținta 1 ($151,73), urmează «Pozițiile mele»: îți arată ce vinzi și unde muți Sell Stop-ul.
>
> Radarul pornește după publicarea online; până atunci pune în xStation o alertă de preț la $151,73 (o vezi doar în aplicația XTB).

**Rendered: Example 4, leverage block**
> **Levier: nu**
> S&P 500 nu se cumpără direct, iar cel mai mic CFD pe US500 la XTB valorează ~1.678,24 €: la stop ai pierde ~55,20 € (5,5% din cont), nu 1%.

**Rendered: Example 6**
> **Rezultate financiare în 3 zile** (Important) — În ziua raportului prețul poate sări peste stop, iar stop-ul nu mai limitează pierderea. Ideal intri după raport; dacă intri înainte, cel mult jumătate (~1,38 acțiuni).
> **Levier: nu** — Compania își anunță rezultatele în 3 zile, cât ai ține poziția, iar prețul poate sări peste stop.
> ▸ De ce? — Fără levier: intră după raport sau acum cu cel mult jumătate (~1,38 acțiuni). Motive să nu folosești levier: Rezultate financiare în 3 zile · Un CFD ar costa ~4,65 € (27% din câștigul posibil) · Banii liberi nu acoperă de 3 ori garanția. Then the full checklist, because `cfd_ok` is true.

**Rendered: Example 10b**
> **Levier: nu** — Ești la început: CFD-urile sunt oprite, cum e recomandat, iar aici un CFD ar costa ~3,73 €.
> ▸ De ce? — Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin. Cu mai puține poziții deschise, poziția corectă ar încăpea fără levier. Motive să nu folosești levier: CFD-urile sunt oprite (recomandat la început) · Un CFD ar costa ~3,73 € (22% din câștigul posibil).

### 3.10 Vehicle and short decisions (deterministic)

```
vehicle(input, ctx, kb):
  cls = stock_ro                                  → kind "none_at_broker"   (veh_bvb)
  cls = crypto                                    → kind "cfd_only"         (veh_crypto, always in v1)
  tr && cls ∈ {stock_us, stock_eu}                → kind "real"             (veh_real_stock)
  tr && cls = etf:
      kb.xtb_symbols.map[symbol] === null         → kind "real", listed false (veh_etf_other_listing)
      symbol ∈ kb.etc && kb.etc[symbol].futures   → kind "real"             (veh_real_etc_futures)
      symbol ∈ kb.etc                             → kind "real"             (veh_real_etc)
      otherwise                                   → kind "real"             (veh_real_etf)
  !tr && symbol ∈ kb.inverse                      → kind "inverse"          (veh_inverse)
  !tr && kb.proxies[symbol]                       → kind "proxy"            (veh_proxy)
  cls = forex                                     → kind "forex"            (veh_forex)
  otherwise                                       → kind "context"          (veh_context)

xtbSymbol(symbol, cls, kb):
  etf: kb.xtb_symbols.map[symbol] (null → none)
  stock: base + kb.xtb_suffix[yahoo suffix] when the suffix is mapped and the base has no "-"; else none

short(input, ctx):
  v = VINDE &&  held → short_detinut (variant from advisePosition of the most urgent held position)
  v = VINDE && !held → short_nu
  The app never proposes opening a short (spec §15).
```

---

## 4. Data contract

### 4.1 Engine (T12, T13, M3 T9)

**T12's contract does not change** (`engine/trader/consultant.py` on `m1-t12`: `Advice`, `Plan`, `Context`). The tips use its outputs as they are: plan, confidence, the risk-flag codes, `sell_note_ro`, and the stop clamp of 1–3 × ATR.

**T13 adds three facts.** The plan text is amended in E0, before T13 starts.

| Field | Where | Value | Producer |
|---|---|---|---|
| `earnings_date` | inst payload, top level | ISO `YYYY-MM-DD` (exchange-local) or null | T13 output, from the calendar input |
| `earnings_checked` | inst payload, top level | true when the lookup covered 28 days (so null means "none in 28 days"), or when a date was found; else false | same |
| `ap` | each `latest.top[]` row | `round(atr / close × 100, 2)` | T13 `latest.top` writer |
| `ed`, `ek` | each `latest.top[]` row | the same as `earnings_date` and `earnings_checked` | same |

**The E0 amendment for T13 also covers:**
- **`latest.top` fields:** restate `cur`, `flags` and `plan.ea`. They are in the data-schema doc and used by `azi.js`, but missing from T13's contract text.
- **The calendar input:** an optional `calendar` argument to `pass2`: `{earnings: {symbol: (date | None, checked: bool)}, events_today: {ccy: [titles]}}`. It feeds `Context.earnings_in_days` and `events_today`, so T12's `earnings` and `macro` flags can fire.
- **The knowledge-base copy:** it must stay a `knowledge/*.json` glob, so `execution.json` is copied automatically.

**M3 T9 produces the calendar data.** The deep job, amended in E0:
1. **Before pass2**, it fetches `earnings_window` for the next 28 calendar days (weekdays; ~50 s; failures are recorded in `errors`).
   - A US stock in the map gets its date, with `checked: true`.
   - A US stock not in a complete map gets `(None, true)`.
   - Anything else gets `(None, false)`.
2. **Also before pass2**, it fetches `fetch_week()` and fills `events_today` with impact-3 events per currency for today and tomorrow (Europe/Bucharest).
3. **After ranking**, for every `stock_eu` row in `top` (at most 50), it calls `yf_next_earnings(symbol)` within a 60 s budget. A found date is stored with `checked: true`, and pass2 is run again for that instrument, so its flag agrees.
4. **The Telegram daily summary** marks crypto picks „(la XTB: doar CFD)” and BVB picks „(nu la XTB)”.

**Fallbacks before T13 and M3 T9 land**
- The earnings date is unknown, so `events` fails closed for stocks. Only the `earnings` flag drives `rezultate`.
- ATR % on Azi is unknown, so `vol` fails closed.
- These fallbacks only matter for leverage. With the defaults, the answer is already decided by `owner_cfd`.

**The data-schema doc gains:**
- `earnings_date`, `earnings_checked`;
- `top[].ap`, `top[].ed`, `top[].ek`;
- `kb/execution.json`;
- the optional owner-settings keys and the per-key merge rule (§4.4).

**`web/dev/make_fixtures.py`**
- writes the new fields, with earnings texts that agree with the dates (NVDA and TSLA: date = generation date + 5, flag „în 5 zile”);
- applies T12's `volatil` rule (ATR/close > 5%);
- forces ^GSPC to CUMPĂRĂ, for the proxy screenshot.

### 4.2 Knowledge base: `engine/trader/knowledge/execution.json`

Owner-agnostic facts and Romanian templates. Every number has a source and a date. The full facts block is in the plan (task E1).

| Key | Content |
|---|---|
| `as_of`, `sources` | „2026-12-08”; fee table 24.11.2026, swaps 07.12.2026, stock-CFD margin table 24.11.2026, CFD spec 20.11.2026, stock-CFD spec 24.11.2026, OMI spec 24.11.2026, T&C 30.11.2026, the XTB help pages behind F48–F50, ESMA Decision 2018/796, Laws 239/2025 and 141/2025 |
| `thresholds` | `risk_max_pct` 1, `atr_pct_max` 2.0, `earnings_window_days` 28, `earnings_half_days` 14, `fit_share` 1.0, `cost_max_r` 0.07, `margin_cover` 3, `probation_trades` 30, `experience_days` 90, `cooling_days` 7, `total_risk_max_pct` 4, `total_risk_warn_pct` 4, `total_risk_alarm_pct` 5, `theme_risk_max_pct` 2, `corr_min` 0.7, `corr_days` 60, `corr_min_overlap` 40, `pace_max_entries` 2, `pace_tip_entries` 3, `gap_stress_pct` 10, `gap_stop_mult` 1.5, `tax_long_days` 365, `tax_hint_days` 30, `stale_days` 60, `max_lev_choices` [1, 1.5, 2], `calendar_fresh_hours` 36, `radar_fresh_minutes` 60 |
| `hold` | `expected_sessions` 10, `max_sessions` 20, `nights_per_session` 1.4 |
| `classes` | per class: `vehicle` (real, none_at_broker, cfd_only, context), `esma_max`, `cfd_fin_by_ccy` (stock_us, stock_eu, etf) |
| `financing` | `as_of` 2026-12-07, `unit`, `rates` (the §3.8 table, plus `24H7` [0.069444, 0.069444]) |
| `costs` | `commission_free_eur_month` 100000, `commission_above_pct` 0.2, `commission_above_min_eur` 10, `fx_conversion_pct` 0.5, `fx_transfer_weekend_pct` 0.8, `buy_tax_pct` {.L 0.5, .PA 0.4, .MI 0.1, .MC 0.2}, `buy_tax_country_ro`, `buy_tax_big_ro`, `cfd_auto_close_days` 365 |
| `stock_cfd` | `as_of` 2026-11-24, `markup_pct` 0.30, `pl_conversion_pct` 0.5, `min_value` {USD 50, EUR 100, GBP 100}, `margin_assumed_pct` 50 |
| `cfd_contracts` | `as_of` 2026-11-20; per CFD: `lot_value`, `lot_ccy`, `min_lots`, `lot_step` for DE40, EU50, FRA40, UK100, US100, US30, US500 [F45] |
| `cfd_map` | index and commodity symbol → CFD name (^GSPC US500, ^NDX US100, ^DJI US30, ^RUT US2000, ^GDAXI DE40, ^STOXX50E EU50, ^FCHI FRA40, ^FTSE UK100, GC=F GOLD, SI=F SILVER, CL=F OIL.WTI, BZ=F OIL, NG=F NATGAS, EURUSD=X EURUSD) |
| `proxies` | symbol → `[{yahoo, xtb, kind, note_ro?}]`, checked against XTB's OMI table [F47] (plan E1) |
| `inverse` | ["^TNX"] |
| `etc` | ETF symbol → `{cfd, commodity_gen_ro?, futures?}` for the 7 universe ETCs (4GLD.DE, SGLN.L, PHAU.L, PHAG.L, SSLN.L, CRUD.L, BRNT.L) |
| `xtb_symbols` | `as_of` 2026-11-24, `map`: each of the 61 universe ETFs → XTB symbol or null [F47, F53] |
| `xtb_suffix` | "" .US, .DE .DE, .PA .FR, .L .UK, .AS .NL, .MC .ES, .MI .IT, .SW .CH, .ST .SE, .WA .PL [F47] |
| `sessions` | exchange → `{tz, open, close, city_ro}`: US America/New_York 09:30–16:00; XETRA Europe/Berlin 09:00–17:30 Frankfurt; PAR Europe/Paris 09:00–17:30 Paris; AMS Europe/Paris 09:00–17:30 Amsterdam; LSE Europe/London 08:00–16:30 Londra; BME Europe/Madrid 09:00–17:30 Madrid; MIL Europe/Rome 09:00–17:30 Milano; SIX Europe/Zurich 09:00–17:30 Zürich; STO Europe/Stockholm 09:00–17:30 Stockholm; WSE Europe/Warsaw 09:00–17:00 Varșovia |
| `us_data` | `{tz: "America/New_York", time: "08:30"}` |
| `margin_levels` | 100, 80, 50 |
| `loss_share` | `{pct: 79, as_of: "2026-12-08", text_ro}` (§3.6) |
| `tax` | year 2026, gain 6 / 3, dividend 16, CASS 10, thresholds 24300 / 48600 / 97200, deadline „25 mai” |
| `protection` | `kdpw_max_eur` 20100 |
| `default_acc_ccys`, `acc_ccy_choices` | ["EUR","USD"]; EUR USD RON GBP CHF PLN SEK NOK |
| `radar_ro` | `entry_cfd_only`, `entry_none_at_broker` (M3 T8 entry texts, §4.1) |
| `tips` | §2 (severity, tier, rank, title_ro, text_ro or variants, lesson, azi_ro, action_ro) |
| `levier` | titles, texts, reasons (sentence_ro, clause_ro, label_ro, cond_ro), alternatives, calc, poate_lines, cfd_steps (§3.6–3.7) |
| `steps` | `real` (§2.5) |
| `portfolio` | `title_ro` „Portofoliul tău” and the item order |
| `settings_ro` | §5.4 |
| `summary_ro`, `lessons` | §5.5 (the full texts are in plan E1) |

`web/lib/kb.js` gains `export const execution = () => load("execution", {})`. `tips.js` keeps a `DEFAULT_KB` (thresholds, hold, financing, costs, stock_cfd, loss_share), so it works before the file is published. A test pins `DEFAULT_KB` to the file.

### 4.3 `web/lib/tips.js`

A pure ES module: no DOM, no fetch, `now` is injected. It reuses `sizing.positionSize/qtyStep/unitOf/convert/amountText`, `format.money/num/plural/shortDate/partsRo/className/verdictName`, and `claude.qtyText/stepText/trimNum/nearestZones/pricer`. It never uses `positions.js riskSize`, which floors every class to 2 decimals.

`claude.js` never imports `tips.js`. The view passes the prompt lines in (§5.6), so there is no import cycle.

```js
export const TIP_IDS                                        // every tip id (parity-tested against execution.json)
export const DEFAULT_KB
export function kbOf(kb)                                    // the loaded kb over DEFAULT_KB
export function execSettings(settings)                      // → {cfd_ok, max_lev, max_lev_eff, acc_ccys, heldCcys: Set, first_trade, cfd_ok_at}
export function fromInst(inst)                              // instrument JSON → Input
export function fromTop(top, row)                           // latest.top row + latest.instruments row → Input
export function priceText(x, cls, cur)                      // the instrument page's price style ("$138,00", "2.650,00 GBp")
export function segments(text)                              // → [{text, lang?}]: English xStation terms tagged "en"
export function localTime(exchangeOrZone, hhmm, nowMs, kb)  // exchange-local "HH:MM" today → Europe/Bucharest "HH:MM"
export function marketTimes(exchange, nowMs, kb)            // → {open, open30, close, us_data} or null
export function xtbSymbol(symbol, cls, kb)                  // → the XTB symbol or null (§3.10)
export function vehicle(input, ctx, kb)                     // → {kind, listed, tip_id, xtb_symbol, proxies: [{yahoo, xtb, kind, note_ro, v, cur}]}
export function freeCash(ctx, kb)                           // → {real_open, cfd_margin, free, missing: [symbols]}
export function heldRisk(ctx, kb)                           // → {open_risk_acc | null, no_stop: [symbols], entries7, by_symbol}
export function correlation(barsA, barsB, {days, minOverlap})  // daily log returns aligned on bars.t → rho | null
export function recommendedSize(input, ctx, kb)             // → Size (§3.4) | null
export function leverageAdvice(input, ctx, kb)              // → §3.5 output
export function shortAdvice(input, ctx, kb)                 // → tip | null
export function orderSteps(input, size, ctx, kb)            // → {title_ro, steps_ro: [], note: tip | null} | null
export function timingTips(input, size, ctx, kb)            // → tips (deschidere, rezultate, macro, pericol, ore_extinse)
export function currencyTips(input, size, ctx, kb)          // → tips (valuta_subcont | valuta_conversie)
export function fractionalTip(input, size, kb)              // → tip | null
export function taxTips(input, size, ctx, kb)               // → tips (impozit, taxa_cumparare)
export function portfolioRow(input, size, ctx, kb)          // → {severity, title_ro, items: [tip]} | null
export function instrumentTips(inst, ctx, kb)               // → {vehicle, leverage, short, size, steps, risk_actions, pinned, tips, more}
export function sizeLineData(top, row, ctx, kb)             // → {verb, icon, text_ro, note_ro} for Azi
export function ideaTip(top, row, ctx, kb)                  // → {id, severity, text_ro} | null (Azi, never a link)
export function portfolioTodo(ctx, kb)                      // → {tone, text_ro} | null (Azi „Pe scurt”)
export function positionTips(info, ctx, kb)                 // → tips (≤ 2), info = pozitii.posInfo()
export function positionsSummary(infos, ctx, kb)            // → {tone, text_ro} | null (under Poziții totals)
export function firstTradeUpdate(settings, positions)       // → "YYYY-MM-DD" to store, or null when unchanged
export function promptLines(result, ctx, kb)                // → string[] for buildPrompt({execLines})
```

**`ctx`:** `{settings, calc?: {account, risk}, positions, latest, live?, scorecard?, heldInsts?: Map<symbol, inst | null | undefined>, starred?, now}`.

**Computation notes**
- **Correlation:**
  - daily log returns over the last `corr_days` timestamps common to both series (aligned on `bars.t`, so crypto weekend bars drop out);
  - null below `corr_min_overlap` common returns;
  - computed only where both inst files are loaded.
- **Session times:**
  - `localTime()` finds the UTC instant at which the exchange's zone shows that date and time, then formats it in Europe/Bucharest with `Intl.DateTimeFormat`;
  - 2026-12-08 US 09:30 → „16:30”; 2027-03-16 → „15:30”; 2026-10-28 → „15:30”; XETRA 09:00 → „10:00”;
  - US data at 08:30 New York → „15:30” or „14:30”.
- **Days:** to the earnings date, to the one-year tax line, and the pace window are Europe/Bucharest calendar days from `now` (`format.partsRo`).
- **Radar live:** `live.updated_at` is less than `radar_fresh_minutes` old. **Calendar fresh:** `live.meta.calendar_ok_at` is less than `calendar_fresh_hours` old.

### 4.4 Owner-state additions

**Settings keys**

Every key is **optional** inside `settings`. Absent means the default, which only `tips.execSettings()` applies.
- Nothing is added to `DEFAULT_STATE` (`functions-lib/auth.js`), `_default_state()` (`engine/trader/serve.py`), `defaultState()` (`web/lib/store.js`) or the data-schema default. The four pinned defaults and their tests stay untouched.
- **Writes:** the app writes these keys only on an explicit owner action, or on a position save (`first_trade`).

| Key | Type / allowed | Default | Meaning | Written by |
|---|---|---|---|---|
| `settings.cfd_ok` | boolean | false | The owner accepts that a CFD may be shown as a variant | Setări switch (after the sheet) |
| `settings.max_lev` | number ∈ {1, 1.5, 2} (not a boolean) | 1 | Cap on total exposure (all positions ÷ account); effective 1 while `cfd_ok` is false [J3] | Setări segment |
| `settings.acc_ccys` | 1–8 distinct codes from EUR USD RON GBP CHF PLN SEK NOK | ["EUR","USD"] | The XTB (sub)accounts held; `heldCcys` adds `settings.currency` | Setări chips („Cont” card) |
| `settings.first_trade` | ISO date `YYYY-MM-DD` | absent | The earliest date of any position ever saved in the app | Position save: `tips.firstTradeUpdate()` |
| `settings.cfd_ok_at` | ISO date | absent | When CFDs were last switched on (the 7-day cooling-off) | Setări sheet confirmation; deleted when switched off |

**Positions:** `positions[].vehicle`, optional, „real” or „cfd”. Absent means real (crypto is always CFD by class). It is written by the position sheets' checkbox „E un CFD (nu acțiunea reală)”, shown only while `cfd_ok` is true.

**Validation: the same shape rules in three mirrors.** Unknown settings keys stay accepted, as today.
- **Cloud:** `functions/api/state.js` keeps calling `validateState()`. The rules go into `functions-lib/auth.js` as `settingsError(s)`, called after the `isPlainObject(obj.settings)` check, plus a `vehicle` check inside `positionError`. Messages:
  - „settings.cfd_ok trebuie să fie true sau false”
  - „settings.max_lev trebuie să fie 1, 1,5 sau 2”
  - „settings.acc_ccys trebuie să fie o listă de 1–8 monede diferite dintre EUR, USD, RON, GBP, CHF, PLN, SEK, NOK”
  - „settings.{key} trebuie să fie o dată AAAA-LL-ZZ”
  - „vehicle trebuie să fie real sau cfd”
- **Client pre-check:** `web/lib/statecheck.js` gains `settingProblem(key, value)` (exported; `normalize()` uses it too) and `settingsProblem(s)`, called from `stateProblem()`. `positionProblem()` checks `vehicle`. Owner-facing messages:
  - „Setări: alegerea pentru CFD-uri nu e validă”
  - „Setări: levierul maxim trebuie să fie 1, 1,5 sau 2”
  - „Setări: lista de subconturi nu e validă”
  - „Setări: data nu e validă”
  - „{symbol}: tipul poziției trebuie să fie real sau CFD”
- **Local server, for parity:** `engine/trader/serve.py` gains `_settings_problem(s)`, called from `_state_problem`, and a `vehicle` check in `_position_problem`. Python checks `isinstance(v, bool)`, so `max_lev: true` and `cfd_ok: 1` are rejected exactly as in JS.
- **One shared fixture,** `engine/tests/fixtures/owner_state_cases.json`, drives the cloud, client and local-server tests (§6.2).

**`store.normalize(doc, prev)`**
- An absent key stays absent and is never read from `prev`.
- A present, valid value is kept. `acc_ccys` is first filtered to the allowed codes and deduplicated.
- A present, invalid value takes `prev`'s value when that one is valid. Otherwise the key is deleted, with a `console.warn`.

**Merge on a 409 or on load** (`store.merge`, settings per key against `meta.base_doc.settings`)
- A key changed on this device wins; every other key takes the server's value; absent results are deleted.
- `account` and `currency` count as one key, because an amount only means something in its currency: when either changed on this device, both keep this device's values; otherwise both take the server's. Merged apart, one device's amount could meet the other device's currency, and every size and risk share would be wrong without a warning.
- When both sides changed a safety key, the safer value wins:
  - `cfd_ok`: true only if both are true;
  - `max_lev`: the lower;
  - `cfd_ok_at`: the later date.
- After the per-key pass, `cfd_ok_at` is deleted whenever the merged `cfd_ok` is not true, whichever side changed it.
- With `meta.all` (old bookkeeping), today's whole-object rule stays.
- The data-schema merge line becomes: „settings: per key (account and currency together); local wins only for keys changed here; for cfd_ok/max_lev/cfd_ok_at the safer value wins when both changed”.

**`settings.account` means the total value of the XTB account: cash plus real positions at their current value.**
- The „Cont” help text says so; the change ships with E2, in the same deploy as the free-cash tips.
- `cont_vechi` (§2.11) catches the inconsistent case.
- CFD exposure never counts as account value.

---

## 5. UI

### 5.1 Instrument page: card „Cum se tranzacționează la XTB”

**Placement.** In `web/views/instrument.js render()`, the side column holds `consultantCard(v)`, `planCard(v)` (when there is a plan), **`execCard(v)`** and `actionsCard(v)`.
- `execCard` renders for **every** verdict and every kind.
- CSS, from 900px: `.inst-plan {order:-3}`, `.inst-exec {order:-2}`, `.inst-actions {order:-1}`. This lives in `web/views/instrument.css` until M2 T9, then moves to `web/styles.css`.
- Title „Cum se tranzacționează la XTB”, icon `tool`, class `inst-exec`.

**Content:** the order and budgets of §2.14. Each tip row:
- a severity icon;
- the title, with a visible label „Important” for avertisment;
- the text;
- the link „Lecția: {lesson title}” to `href("invata", "executie", lesson)`.

**Proxy rows** carry one chip per proxy (`href("i", yahoo)`), each with its verdict badge from `latest.instruments`.

**Leverage block**
- The title is styled as a badge in the answer's tone, followed by `first_ro`.
- Disclosures: „De ce?”, „Calculul” (real kind, CUMPĂRĂ), and „Dacă alegi totuși CFD-ul” (POATE only).

**Existing texts replaced**
- `NOT_DIRECT` (line 61) becomes: „Planul e doar pentru context. Cum ai putea urmări {name} fără CFD vezi în cardul «Cum se tranzacționează la XTB».”
- The `.plan-tip` „În XTB, pune stop-loss-ul…” is removed; step 3 replaces it.
- The `planCard` sub-line „Pentru cumpărare, fără levier” becomes:
  - real: „Vezi mai jos cum îl execuți la XTB”;
  - crypto: „La XTB e doar CFD: doar ca informație”;
  - BVB: „Nu se poate la XTB: doar ca informație”.
- For crypto and BVB, `planCard` starts with `banner("warn", vehicle.title_ro)`.

**`calcResult()`** (uses `tips.recommendedSize()` with `v.calc`)
- **Main line:**
  - real: „Cumperi ~{qty} (≈ {value}).”
  - crypto: „Mărime teoretică ~{qty} (la XTB: doar CFD).”
  - BVB: „Mărime teoretică ~{qty} (nu se poate la XTB).”
- **Secondary line, when limited:** „Ideal ar fi ~{ideal_qty}; {reason}.” The reason is one of:
  - cash: „încap ~{fit_qty} în banii liberi ({free})”;
  - half: „jumătate, pentru că raportul e {when}”, „jumătate, pentru că piața e în PERICOL”, or „jumătate, pentru că seamănă cu {sym}”.
- **Loss line:** the recommended quantity's loss.
- **The old `r.capped` banner** becomes: „Nu încape toată mărimea ideală în banii tăi liberi ({free}): cumperi ~{fit_qty}. Nu e nevoie de levier: e în regulă să riști mai puțin.”
- **Unchanged:** the `qty < step` branch and the warning above 2%.

**Consultant risk rows.** `risksBlock(flags, ui, code, actions)` adds `instrumentTips().risk_actions[code]` as a line `p.risk-act` under the matching row (`earnings`, `macro`). The consultant's data is not changed.

**Re-render**
- `execCard` subscribes to `v.syncers` (store changes) and to a new `v.onCalc` list. The calculator's `update()` calls `v.onCalc`, debounced by 150 ms.
- `execCard` keeps each `details` element's open state (by `data-key`) and the focused element across re-renders (`captureFocus`/`restoreFocus` from `pozitii.js`).
- The card is not `aria-live` (`calc-out` already is).

**Loading**
- `kb.execution()` joins the existing `Promise.all` in `render()`.
- Held positions' inst files load lazily with `pozitii.loadInsts(symbols, latest.generated_at)`, which is cached per analysis. `api.getInst` keeps only 40 files. When they arrive, the card re-renders.
- The scorecard arrives in E12.
- Nothing blocks the first paint.

**Add-position sheet** (`openAddPosition`)
- Shows the checkbox „E un CFD (nu acțiunea reală)” when `cfd_ok` is true and the class is stock or ETF. A ticked box stores `vehicle: "cfd"`.
- The same `store.update` sets `settings.first_trade` from `tips.firstTradeUpdate()`.

### 5.2 Azi

- **`sizeLine()`** is rebuilt on `tips.sizeLineData()`, which uses `recommendedSize` and the free cash. This brings forward the sizing part of M2 T9.
  - Context instruments: „Doar pentru context: nu se cumpără direct” (unchanged).
  - Crypto: warning icon + „La XTB e doar CFD: sari peste (mărime teoretică ~{qty})”.
  - BVB: warning icon + „Nu se poate la XTB (BVB): mărime teoretică ~{qty}”.
  - PERICOL: „Azi mai bine aștepți. Dacă totuși cumperi: ~{qty} (risc {rec_loss}, jumătate din mărime).”
  - Normal: „Cumperi ~{qty} (risc {rec_loss})”, plus a muted „ · limitat de banii liberi” or „ · jumătate: rezultate financiare”.
  - Below one step: „Cu riscul tău, cantitatea ar fi sub {step}: prea mică pentru acest instrument.” No free cash: „Banii liberi nu ajung nici pentru {step}: sari peste.”
- **`p.azi-tip`:** one line from `tips.ideaTip()`, never a link (the card is an `<a>`).
  - Priority: `rezultate` (skipped when the earnings chip is shown), `macro` (skipped when the macro chip is shown), the leverage line when it does not fit, `valuta_conversie`, `taxa_cumparare`, `fractiuni`, `valuta_subcont`, `deschidere`.
  - Forms (`azi_ro`):
    - `rezultate`: „Rezultate financiare {when}: ideal intri după raport”;
    - `macro`: „Anunț economic important în curând: nu intra chiar înainte”;
    - the leverage line: „Nu încape tot: cumperi mai puțin”;
    - `valuta_conversie`: „Conversie ~1% dus-întors”;
    - `taxa_cumparare`: „Taxă la cumpărare: {pct}”;
    - `fractiuni`: „Fracțiune de {unit_sg}: minimul îl vezi în xStation”;
    - `valuta_subcont`: „Din subcontul în {ccy}”;
    - `deschidere`: „Nu cumpăra «la piață» înainte de {open30}”.
  - Crypto and BVB have no extra line (the size line carries it).
- **„Pe scurt”** gains one `todo()` line from `tips.portfolioTodo()`. It appears when there are positions without a stop, total risk above 4%, 3 or more new positions in 7 days, or a stale account amount.

### 5.3 Pozițiile mele

- **Under each card's `pz-advice` block:** `positionExecTips(info, ctx, kb)`, a **separate function** that renders `tips.positionTips()` (at most 2 rows, §2.13).
- **Not touched:** `advisePosition()`, `reason_ro`, `adviceExplain()` and `engine/tests/fixtures/position_cases.json`.
- **Under the totals card:** one line from `tips.positionsSummary()`: „Risc total deschis: ~{total_risk} din cont” (warn above 4%, down above 5%), plus „ · Poziții fără stop: {n}”.
- **`legendCard`** gains: „Cum execuți la XTB: vânzările și stop-urile le faci în xStation; aplicația nu trimite ordine.”
- **`openPositionSheet`:** the CFD checkbox (as in §5.1) and the `first_trade` update.

### 5.4 Setări

**„Cont” card**
- Help text: „Valoarea totală a contului tău XTB: banii plus acțiunile și ETF-urile reale, la prețul de acum.”
- New field „Subconturile tale la XTB”: multi-select chips EUR USD RON GBP CHF PLN SEK NOK.
  - The `settings.currency` chip is locked and labelled „contul principal”.
  - Tapping the locked chip does nothing and shows no toast: the lock icon and „contul principal” already say why.
  - Unticking the last sub-account saves the main currency alone (`acc_ccys: ["RON"]` for a RON account = „doar contul principal”), so a client with no other sub-account can say so and the tips count the conversion. `settings_ro.ccy_last` („Păstrează cel puțin un subcont.”) stays in the file only as the fallback toast for a main currency the file does not offer.
  - Help: „Pentru acțiunile în altă monedă decât subconturile tale, XTB ia 0,5% la schimb, la cumpărare și la vânzare.”

**New card „CFD-uri și levier”** (`card({cls: "st-card st-o-cfd", title: "CFD-uri și levier", icon: "sliders", sub: "La început: fără CFD-uri și fără levier"})`)
- **Switch `st-cfd` „Accept CFD-uri”.** Help: „Recomandat la început: oprit. Chiar pornit, aplicația ia în calcul un CFD doar după 3 luni de la prima poziție salvată, după 7 zile de la pornire și doar când trec toate verificările.”
- **Turning it on** opens `openSheet` „Înainte să pornești CFD-urile”, intro „Bifează doar ce e adevărat. Le poți opri oricând.”, with 5 required checkboxes:
  1. „Știu că 79% dintre conturile de retail pierd bani pe CFD-uri la XTB (cifra afișată de XTB în decembrie 2026).”
  2. „Știu că un CFD costă finanțare în fiecare noapte, pe toată valoarea, chiar fără levier (~7–9% pe an la acțiuni).”
  3. „Știu că levierul nu micșorează pierderea la stop, iar un salt de preț peste stop mă poate costa mult mai mult.”
  4. „Știu că la un CFD nu dețin nimic: contractul e cu XTB, iar sub 50% nivel de marjă XTB îmi închide pozițiile fără să fie obligat să mă anunțe.”
  5. „Am încercat întâi în contul demo XTB cum se deschide și se închide un CFD.”
- **The sheet's buttons:**
  - „Pornește CFD-urile” stays focusable with `aria-disabled="true"` until all 5 are ticked. It is linked with `aria-describedby` to „Bifează toate cele 5 ca să poți porni.”
  - „Renunță”.
- **Cancel** (Esc, backdrop or „Renunță”) puts the switch back off, saves nothing and returns focus to the switch.
- **Confirm** saves `cfd_ok: true` and `cfd_ok_at: <today, Bucharest>`. Toast: „CFD-urile sunt pornite. Aplicația îți arată un CFD doar ca variantă, când trec toate verificările, și nu înainte de {date_ro}.” `{date_ro}` is the later of `first_trade` + 90 days and today + 7 days. Without `first_trade`, the toast is: „CFD-urile sunt pornite. Aplicația îți arată un CFD doar ca variantă, când trec toate verificările, și cel mai devreme la 3 luni după prima poziție salvată.”
- **Turning it off** saves `cfd_ok: false` and deletes `max_lev` and `cfd_ok_at`.

**Segment „Levier maxim pe tot contul”**
- Options: „Fără levier” (1), „1:1,5” (1.5), „1:2” (2).
- While `cfd_ok` is off, `ui.seg()`'s new `disabled` option applies (`aria-disabled`), with `aria-describedby` pointing to „Pornește întâi «Accept CFD-uri».”
- Help: „Valoarea tuturor pozițiilor împărțită la cont. Niciodată mai mult de 2 ori contul, chiar dacă XTB permite 1:5 pe acțiuni.”
- Choosing 1,5 or 2 shows the toast: „Aplicația îți arată un CFD doar ca variantă, când trec toate verificările; de cele mai multe ori răspunsul rămâne «nu».”

**Placement and menu**
- Phone order: Cont, CFD-uri și levier, Alerte, Date, Instalează, Despre.
- Wide: the CFD card goes in the left column, after „Cont”.
- `web/app.js`'s Setări `desc` becomes „Cont, risc, CFD-uri și levier, alerte, instalare pe telefon”.

### 5.5 Învață: tab „Cum tranzacționezi”

**`web/views/invata.js`**
- `TABS` gains `{key: "executie", label: "Cum tranzacționezi"}` in second position.
- `PANELS.executie` renders the summary card, then `kb.execution().lessons` with `item()`/`sections()`, with deep links `#/invata/executie/<id>` (`revealItem`).
- `panelGhid` gains `topicCard("executie", "tool", "Cum tranzacționezi", "14 lecții", "Acțiune reală sau CFD, levier, ordine, ore, valută și taxe la XTB.")`.

**Summary card:** „Pe scurt: pentru stilul tău (tranzacții de câteva zile până la câteva săptămâni) și costurile de azi ale XTB, levierul aproape niciodată nu merită: la contul tău, regulile aplicației ajung foarte rar la «da». Aplicația îți arată totuși, la fiecare instrument, de ce.”

The full lesson texts are in plan E1.

| id | Title | Outline (facts) |
|---|---|---|
| `levier` | Levierul, pe înțelesul tău | Definition (exposure above free cash); XTB 1:30, fixed per CFD, cannot be switched off; stocks ≤ 1:5, crypto 1:2; ESMA 30/20/10/5/2 [F1–F4]. The 250 € math; gap 20% → 50 / 200 €; margin levels [F6, F35]; 79% and 74–89% [F12, F34]. When it could make sense; at this account, never („cel mai mic CFD pe DAX ~1.200 €”) [F45]; no professional status [F33] |
| `cfd-sau-real` | Acțiune reală, ETF sau CFD | Real share (STC), 0% commission up to 100.000 €; ETF/ETC, Acc vs Dist, TER, oil ETCs follow futures; CFD: a contract with XTB, 0,30% markup, financing per year, 365-day auto-close [F8–F13] |
| `costuri` | Ce plătești la XTB | Commission; conversion 0,5% (weekend transfers 0,8%); local buy taxes and who pays them; custody, inactivity; the CFD example (250 €, 28 nights ≈ 2,41 € ≈ 0,24 R at a 4% stop); where to see swaps [F13–F16] |
| `short` | De ce nu pariezi pe scădere | Not possible on real shares; CFD only; the loss can empty the account; GameStop; dividend, borrow cost, forced close; what VINDE means [F19, F43, F7] |
| `ordine` | Ordinele în xStation | Market, limit, stop; no attached SL/TP on real shares; pending ≤ held; pre-open only; no trailing; the recipe; a CFD's attached SL/TP; a market buy can overdraw [F7, F22, F23, F42, F48, F49] |
| `momentul` | Când intri | Polish vs Romanian time; the DST weeks; the first 30 minutes; earnings gaps (META −24% and NFLX −30% at the open); US data; Friday 24:00 Romanian time; 24/5 off [F24–F27, F36, F37, F52] |
| `valuta` | Subcontul în USD și conversia | 0,5% each way ≈ 0,25 R at a 4% stop; transfers; EUR/USD 1,4% over 20 sessions; dividends [F14, F38] |
| `fractiuni` | Acțiuni fracționate | 0,0001; minimum per instrument; voting rights, dividends; KDPW; why they matter at 1% risk [F17, F18, F51] |
| `bvb` | Acțiunile de la București | Not at XTB; a Romanian broker; whole shares in lei; limit orders [F21] |
| `crypto` | Crypto la XTB | CFD only, 1:2; ~35% a year; volatility; ESMA's warning; the app's rule [F3, F11, F41] |
| `corelatie` | Poziții care se mișcă împreună | How the app measures it; correlations rise in sell-offs; 4–5% total, 2% per theme [F39, J6] |
| `impozit` | Impozitul, pe scurt | 6% / 3% withheld; losses, hedged; dividends 16%, Declarația unică, W-8BEN; CASS thresholds; „nu e consultanță fiscală” [F20, F28–F31] |
| `greseli` | Greșeli frecvente de începător | The 10 mistakes [F34, F40, F43] |
| `protectie` | Ce te protejează (și ce nu) | Negative-balance protection; KDPW 20.100 €; fractions; margin call vs close-out [F6, F7, F18, F32] |

### 5.6 „Copiază pentru Claude” and the context file

**`web/lib/claude.js buildPrompt()`**
1. **The profile line** (today it wrongly says „(și crypto cumpărat direct)”):
   - `cfd_ok` false: „Sunt începător, tranzacționez pe XTB doar acțiuni și ETF-uri reale, fără levier și fără CFD-uri (la XTB, crypto există doar ca CFD), stil swing (zile–săptămâni).”
   - `cfd_ok` true and `max_lev` 1: „…acțiuni și ETF-uri reale, fără levier; CFD-uri doar când trec verificările aplicației, stil swing…”
   - `max_lev` > 1: „…acțiuni și ETF-uri reale; CFD-uri doar când trec verificările aplicației, cu expunere de cel mult {max} ori contul, stil swing…”
2. **A new parameter `execLines: string[]`.** When non-empty, it prints the section „Cum aș executa-o la XTB (sfaturile aplicației):” after the plan.
   - `web/views/instrument.js promptText()` passes `tips.promptLines(instrumentTips(...), ctx, kb)`.
   - The prompt formats prices with `P.withCcy`.
   - Example 1 gives:

```
Cum aș executa-o la XTB (sfaturile aplicației):
- Instrument: acțiunea reală NVDA.US, fără levier, din subcontul în USD.
- Levier: nu am nevoie. Poziția corectă, ~170,12 € (17% din cont), încape în banii liberi; la stop aș pierde ~9,96 € cu sau fără levier.
- Cât aș cumpăra: ~1,34 acțiuni.
- Ordine: după 17:00 (ora României), Buy Limit la 138,00 USD, valabil doar azi; imediat după execuție, Sell Stop la 129,92 USD pe toată cantitatea.
- Setările mele: CFD-uri oprite, fără levier, subconturi EUR și USD.
```

   Avertisment and atenție tips are added as „- Atenție: {title}. {text}”, at most 3.
3. **Crypto and BVB size lines** say „Mărime teoretică (la XTB: doar CFD)” or „Mărime teoretică (nu se poate la XTB)”, never a buy.

**`tools/write_context.py`** („Context pentru Claude.md”): only the **static template** changes. It is uploaded once, so it carries no settings; the prompt's profile line carries the current values.
- **New section „Cum tranzacționez la XTB”:**
  - crypto at XTB only as CFD (I skip it at the start);
  - no BVB shares at XTB;
  - no short on real shares;
  - the stop as a separate Sell Stop, right after the buy;
  - taxes withheld at 6% / 3%;
  - the app's tips and its leverage answer.
- **The line „Tranzacționez pe XTB…”** stays „…fără levier și fără CFD-uri”.

### 5.7 Optional: Top

`web/views/top.js instrumentRow()` adds chips next to `flagChip("not_tradable", "doar context")`:
- „prin ETF” (proxy);
- „nu la XTB” (stock_ro);
- „doar CFD” (crypto).

`openHelp()` gains the same three entries.

### 5.8 Accessibility (binding for E6–E9)

- **Checklist marks:** icons `check`/`close` with the sr-only words „îndeplinit”/„nu”. Status never relies on a glyph or a colour alone.
- **Avertisment:** a visible label „Important” and an sr-only prefix „Important:”.
- **Lesson links:** specific text („Lecția: Ordinele în xStation”), never several identical „Află mai mult” links. And never the same lesson twice on one card: the first row that has a lesson, in display order, keeps its link (one `Set` per card and per drawing, passed as `{ seen }` to `tipRow` and `tipGroup`).
- **English terms:** in `<span lang="en">` (from `tips.segments()`), also in the headings and the glossary chips of the lessons in Învață.
- **Re-renders:** keep each `details` element's open state and the focus. The exec card is not `aria-live`.
- **Disabled controls:** `aria-disabled` plus `aria-describedby` explaining why. They are never silently unfocusable.
- **Tap targets:** ≥ 44 px. M2 T9's screenshot pass checks all of the above.

---

## 6. Tests

### 6.1 `web/tests/tips.test.mjs` (node:test, pure functions)

**Fixtures:** `web/tests/fixtures/tips_cases.json`. Every §3.9 example is an input, an expected `answer`/`primary`, and its key numbers, with a tolerance of 0,01.

- **`leverageAdvice`:**
  - Examples 1–12;
  - every gate in isolation: from Example 11 (POATE, test kb), flip one input and expect NU with that `primary`;
  - precedence: `kind` before `stop`, `stop` before `fx`, `risk` before `fits`, `fits` before `events`; an owner primary with the first non-owner clause;
  - fail-closed cases: unknown ATR, mood, liquidity, earnings date (stock), calendar, financing row, minimum value, held correlation;
  - `max_lev_eff` = 1 while `cfd_ok` is false;
  - the property test over every `stock:*` row (§3.9);
  - Example 6's copy never suggests more than half.
- **`recommendedSize`:**
  - ideal, cash, and the three half reasons;
  - `fit_qty` includes the FX fee and the buy tax: a GBp stock with 100 € free → 3,21, not 3,24;
  - crypto and BVB come out „theoretical”;
  - context instruments get none.
- **`vehicle` and `xtbSymbol`:**
  - one case per branch of §3.10;
  - the proxy order (CSPX.L first with USD held);
  - EXS1.DE → DAXEX.DE; IWDA.AS → other listing;
  - a stock with "-" → no symbol;
  - crypto with `cfd_ok` true is still `veh_crypto`.
- **`localTime`/`marketTimes`:**
  - US open 2026-12-08 → 16:30 / 17:00;
  - 2027-03-16 → 15:30 / 16:00;
  - 2026-10-28 → 15:30;
  - 2027-11-02 → 15:30;
  - XETRA → 10:00 / 10:30; LSE → 10:00;
  - US data → 15:30, or 14:30 on 2027-03-16.
- **`orderSteps`:**
  - the 5 steps for Example 1, exactly;
  - the earnings variant (Example 6b);
  - `entry_alt` (Example 8);
  - open time unknown (an exchange not in `kb.sessions`): step 2, in both forms, says „după prima jumătate de oră de la deschidere”, never „după după”;
  - no steps for crypto, BVB or a proxy;
  - pinned strings: „valabil doar azi”, „doar dacă prețul e încă peste”, „Seara, anulează”.
- **`shortAdvice`:** IEȘI (VINDE medie), PĂSTREAZĂ (VINDE scăzută), with and without a raise; `short_nu`; none for other verdicts.
- **`timingTips`:**
  - `rezultate` severity at 3, 14, 15, 28 and 29 days, and with the flag only;
  - the held default (sell half);
  - the `macro` USD and other texts;
  - `pericol`; `deschidere` with the computed times;
  - `risk_actions` for the instrument page.
- **`currencyTips`:**
  - GBp with [EUR, USD] → `valuta_conversie`, fee 1,70 €, 17%;
  - USD with USD held → `valuta_subcont`;
  - EUR in an EUR account → none.
- **`fractionalTip`:** 0,52 → shown; 1,34 → not; BVB → not.
- **`taxTips`:** MC.PA → 0,4% and ~0,75 €, with „companiile cu sediul în Franța și valoare de peste 1 miliard €”; `impozit` absent for BVB and context instruments.
- **`correlation`:**
  - identical → 1; mirrored log returns → −1;
  - the alternating patterns `+r,−r,+r,−r…` and `+r,+r,−r,−r…` over 60 → 0;
  - below 40 common returns → null;
  - crypto weekend bars are ignored.
- **`portfolioRow`/`portfolioTodo`:**
  - `risc_total` at 3,9 / 4,1 / 5,1%;
  - `fara_stop`;
  - `ritm` at 2 and 3 positions in 7 days;
  - `deja_detinut`;
  - `cont_vechi` counts only real positions.
- **`positionTips`:**
  - each action maps to its how-to per vehicle (real, crypto, stock CFD, BVB);
  - `poz_partial` with stopNow < entry, = entry and > entry (mirrors `position_cases.json`);
  - in every sell how-to, the cancel or resize step comes before the sell step;
  - under IEȘI only `poz_iesi`;
  - `poz_pune_stop` only when the stop is finite and below the price;
  - `poz_cost_noapte`: ETH 0,0667 bought 2026-11-28, last 1.500 $ → ~0,89 €, 0,09 € per night;
  - `impozit_un_an` at 334 / 335 / 364 / 365 days;
  - halves for qty 10, 1,34, 0,49, 33 (BVB) and 0,0667 (crypto).
- **`ideaTip`/`sizeLineData`:** the priority order; no link; the chip dedupe; the crypto and BVB lines; PERICOL halving.
- **`firstTradeUpdate`:** absent → the earliest date; an earlier new position moves it back; a later one never moves it forward.
- **`promptLines`:** Example 1 exactly as in §5.6.
- **KB parity:** `TIP_IDS` equals the keys of `execution.json`'s `tips`, and `DEFAULT_KB` equals the file's matching sections. The file is loaded from `../../engine/trader/knowledge/execution.json`, as `positions.test.mjs` loads its fixture.
- **Copy rules** on every rendered tip, leverage text and step:
  - title ≤ 6 words, text ≤ 2 sentences;
  - no unfilled `{…}`;
  - no banned phrase or watch word;
  - no `\bstopul\b` or `\bstopuri` (any case);
  - rendered with qty 1, 0,52 and 25, and n 1, 2 and 20, with correct agreement („1 acțiune”, „25 de acțiuni”, „o poziție nouă”, „20 de poziții noi”).
- **No repetition:** for every state in `position_cases.json`, no tip sentence equals a sentence of `reason_ro`, of `adviceExplain()`, or of `ui.json`.

### 6.2 Owner state (three mirrors, one fixture)

**`engine/tests/fixtures/owner_state_cases.json`**
- `settings_valid`:
  - `{}`; `cfd_ok` false; all five keys set;
  - `max_lev` 1, 1.0, 1.5, 2;
  - `acc_ccys` ["RON"] and all 8;
  - unknown keys next to the new ones.
- `settings_invalid`, each with the offending key:
  - `cfd_ok`: "true", 1, null;
  - `max_lev`: 0, 1.25, 3, 5, "2", true, null;
  - `acc_ccys`: [], ["EUR","EUR"], ["eur"], ["BTC"], "EUR", 9 items, [1];
  - `first_trade`: "2026-13-01", "08/01/2026", 20260801;
  - `cfd_ok_at`: "", null.
- `vehicle_valid`: "real", "cfd".
- `vehicle_invalid`: "CFD", "", null, 1, true.

**Consumers**
- `functions-lib/auth.test.mjs` (`validateState`: valid → null; invalid → a message containing the key);
- `functions-lib/routes.test.mjs` (one PUT → 400);
- `web/tests/statecheck.test.mjs` (`stateProblem` non-null for every invalid case; `settingProblem` per key);
- `engine/tests/test_serve.py` (the `GOOD_DOCS` and `BAD_DOCS` tables around lines 1258 and 1295).

**`web/tests/store.test.mjs`**
- **`normalize`:**
  - `normalize(null)` still deep-equals `defaultState()`;
  - an invalid `max_lev` keeps the previous valid value, or is dropped when there is none;
  - `acc_ccys` is deduplicated and filtered;
  - a server document without the keys, normalized onto a local `{cfd_ok: true}`, ends without `cfd_ok`.
- **Per-key merge** (with `scriptedServer` and `conflict`):
  - a stale phone changes `risk_pct` and does not bring back CFDs turned off elsewhere;
  - both sides change `cfd_ok` → false;
  - both sides change `max_lev` → the lower;
  - `account` changed here and `currency` changed elsewhere (on a 409 and on load) → this device's pair, never a mix;
  - the existing 409 test still passes.

### 6.3 KB consistency (`engine/tests/test_knowledge.py`)

- Add `"execution.json"` to `FILES`.
- **New `test_execution()`:**
  - keys and classes;
  - severities, tiers, ranks;
  - titles ≤ 6 words, texts and variants 1–2 sentences;
  - lessons: 14 unique ids, each with sections, and every `terms` entry in `glossary.json`;
  - placeholders from the allowed set;
  - banned phrases and watch words; no „stopul”;
  - proxies: every `yahoo` in `universe_static.json` with `tradable: true`, every key there with `tradable: false`, every `xtb` in a pinned dated list;
  - `xtb_symbols.map` keys = the universe's ETFs;
  - `etc` and `cfd_map` keys and values consistent with `financing`; `cfd_contracts` ⊂ `cfd_map` values;
  - rates 0 ≤ long < 0,2;
  - pinned thresholds;
  - `sessions` time zones load with `zoneinfo.ZoneInfo`;
  - `as_of` fields are ISO dates.
- **Engine cross-checks:**
  - `hold.expected_sessions == config.PRIMARY_H`;
  - skipped until m3-t6 merges:
    - `hold.max_sessions == paper.MAX_SESSIONS`;
    - `costs.fx_conversion_pct == config.PAPER_FX_FEE_PCT`;
    - `default_acc_ccys == list(config.PAPER_ACCOUNT_CCYS)`;
    - `costs.buy_tax_pct == config.PAPER_BUY_TAX_PCT`;
    - `financing.rates.CRYPTO[0] == config.PAPER_CRYPTO_DAY_PCT` (after its fix, §8);
    - every `sessions[ex].tz == trader.sessions.session_for({"symbol": "X", "cls": "stock_eu", "exchange": ex}).tz`.
- **`test_glossary` and `test_ui`** keep passing with the E1 text edits.

### 6.4 Other tests

- **`web/tests/claude.test.mjs`:**
  - the new profile lines;
  - the section printed from `execLines`;
  - no „cumpărat direct”;
  - „Mărime teoretică” for crypto;
  - the old size, quantity and non-tradable assertions unchanged.
- **`web/tests/sw.test.mjs`:** passes with `/lib/tips.js` in `SHELL`.
- **M2 T9 Playwright screenshots** (390×844 and 1440×900) include:
  - Examples 1, 2, 3, 4, 5b, 6b and 10b;
  - Azi with tips;
  - Poziții with tips;
  - the Setări CFD sheet;
  - the Învață tab;
  - with the §5.8 checks.

---

## 7. Out of scope

- Placing or changing orders, broker connections, xStation automation.
- Short setups, CFD short plans, hedging plans. Shorts and hedges are explained, never proposed (spec §15).
- Options, futures, leveraged or inverse ETFs, professional-client flows.
- **CFDs on crypto, indices, commodities and forex.** A crypto CFD path, if ever added, must pass the full gate list, and needs XTB's crypto contract minimums in the kb.
- **Per-ticker XTB data:** the stock-CFD margin tier, short availability, spreads, live swap feeds. The kb holds class-level facts, refreshed by hand. Per-ticker values say „verifică în xStation (ⓘ)”.
- **A complete Yahoo → XTB symbol map for stocks.** Stocks use the suffix rule; ETFs use the pinned map.
- **Taxes:** computing or filing anyone's taxes. Only a general note and a lesson.
- Recommending a specific BVB broker.
- **Changes to the consultant and position data:** verdicts, scores, plans, `advisePosition`, `reason_ro`, `adviceExplain`, `position_cases.json`.
- **`ui.json`:** no key or structure changes. Only the text of `onboarding[5]` changes (E1).
- **Tips in Telegram and the radar,** except the entry text by vehicle and the daily-summary marks (§4.1). Trend and orb events never get a leverage suggestion.
- New top-level owner-state keys, and changes to `DEFAULT_STATE` and the other pinned defaults.
- **The `tradable` flag:** changing what it means for `stock_ro` and `crypto` in the universe, and hiding those instruments from Top and Azi (Appendix C).

---

## 8. Ordered tasks (details in the plan)

| # | Task | Depends on |
|---|---|---|
| E0 | Docs: this spec and the plan into the repo. Amendments: M1 T13 (fields, calendar input, top-row fields, the glob); M3 T9 (earnings and events data, the daily-summary marks); M3 T8 (entry text by vehicle); M3 T10 (stay out of `execCard`, same earnings sources); M2 T9 (the Azi sizing moved into E7, `soldHalf` uses `qtyStep`, the tips CSS, the screenshot states); the m3-t6 review item `PAPER_CRYPTO_DAY_PCT` 0,06 → 0,097222; the data-schema doc (engine side) | — (run now) |
| E1 | `execution.json`, glossary edits, `ui.json` onboarding[5] text, `test_knowledge.py` | — |
| E2 | Owner state: three validators, the shared fixture, `store.js` normalize and per-key merge, the data-schema owner section, the „Cont” help text | — (ships with E8) |
| E3 | `tips.js` foundation: settings, inputs, vehicle, prices, times, free cash, held risk, correlation, recommended size; `kb.js`, `sw.js` | E1 |
| E4 | `tips.js` leverage function | E3 |
| E5 | `tips.js` catalogue and composition (short, steps, timing, currency, fractions, BVB, portfolio, tax, positions, Azi, prompt lines), copy-rule tests | E4 |
| E6 | Instrument page | E5; coordinate with M3 T10 (same file; keep to `render()` side column, `planCard`, `calculator`/`calcResult`, `risksBlock`, `openAddPosition`, new `execCard`) |
| E7 | Azi and Poziții (size line, tip line, „Pe scurt”, position rows, totals line, sheet checkbox, `first_trade`) | E5, E2; coordinate with M3 T10 (`azi.js`); brings M2 T9's Azi sizing forward |
| E8 | Setări: sub-account chips, „CFD-uri și levier” card, `ui.seg` disabled option, `app.js` desc | E2, E5; deploy together with E2 |
| E9 | Învață tab | E1 |
| E10 | Prompt (`execLines`, profile line) and the context file | E5 |
| E11 | Engine fields inside T13 (and M3 T9 data); `make_fixtures.py` | T12 merged; T13 (amended by E0); M3 T4 (merged); M3 T9 for real data |
| E12 | Scorecard wiring (`api.getScorecard()` into the probation gate) | M3 T9, M3 T10 |
| E13 | Visual QA: shoot the states; move the tips CSS into `web/styles.css` | E6–E10; M2 T9 (land the tips first, or shoot again) |
| E14 (optional) | Top chips | E3 |

**Do not touch:**
- `web/lib/positions.js advisePosition/adviceExplain`;
- `engine/tests/fixtures/position_cases.json`;
- `engine/trader/config.py`, except the m3-t6 review item through its owner;
- `ui.json` keys.

---

## Appendix A. Facts and judgment thresholds

Confidence follows the research. Only high or medium facts appear as numbers; anything else is phrased „verifică în xStation”.

| id | Fact | Conf. | Source (date) |
|---|---|---|---|
| F1 | XTB retail CFD leverage max 1:30, fixed per instrument, cannot be changed or switched off; real shares and ETFs carry no leverage; 1:200 only for Professional clients | high | xtb.com/ro help „Ce levier oferiți?”, account info (2026-12-08) |
| F2 | Stock/ETF CFD margin ≥ 20% (1:5); many tickers 25–100% | high | XTB margin table (24.11.2026) |
| F3 | Crypto at XTB Romania only as CFD, long or short, 1:2 | high | xtb.com/ro/crypto |
| F4 | ESMA caps 30/20/10/5/2:1; 50% close-out; negative-balance protection | high | Decision (EU) 2018/796 |
| F5 | XTB's own per-class values for FX, index and commodity CFDs derived from ESMA, shown as legal maxima | medium | research derivation |
| F6 | Margin level = equity ÷ margin; < 100% no new orders; < 80% warning only; < 50% automatic close, largest loss first, cannot be disabled, no obligation to notify; real shares do not count toward CFD margin | high | XTB help (2026-02-20); T&C 6.17 (30.11.2026); risk declaration 10.5 |
| F7 | Negative-balance protection active; a gap at stop-out can empty the CFD balance; a market buy on real shares can overdraw cash, with penalty interest | high | XTB help; risk declaration 3.2.1(f), 10.3 |
| F8 | FX, index and commodity CFDs close automatically after 365 days | high | T&C 6.20 |
| F9 | CFD financing is charged every night on the full notional; stock CFD long = benchmark + 4,5 pp; shorts never credited | high | XTB swap tables (07.12.2026) |
| F10 | The per-night rates of §3.8 | high | XTB swap tables (07.12.2026) |
| F11 | Crypto CFD 0,097222%/night long, 0,027778% short; .24H7 0,069444% both sides | high | XTB swap table (07.12.2026) |
| F12 | 79% of XTB retail CFD accounts lose money | high | xtb.com/ro banner (2026-12-08) |
| F13 | Shares and ETFs: 0% commission up to 100.000 €/month, then 0,2% (min 10 €); stock/ETF CFDs: 0% commission + 0,30% markup | high | XTB fee table (24.11.2026) |
| F14 | Conversion 0,5% on buys, sells and dividends; transfers between own accounts 0,5% (0,8% at weekends and holidays); CFD P/L conversion 0,5% | high | XTB fee table (24.11.2026) |
| F15 | Local buy taxes: UK 0,5% (UK-incorporated; 1% Irish), FR 0,4% and ES 0,2% (companies > 1 bn €), IT 0,1% (exempt under 500 mil. €) | high (thresholds: medium) | XTB fee table (24.11.2026) |
| F16 | Custody 0,02%/yr only above 250.000 €; inactivity up to 10 €/month only after 365 days without a trade and 90 days without a deposit, never with open positions | high | XTB fee table (24.11.2026) |
| F17 | Fractional rights: min 0,0001 units; no voting rights; dividends pro rata; XTB is the legal owner | medium | OMI spec table (24.11.2026); XTB help |
| F18 | Fractions are not covered by KDPW until a whole unit is held | high | KID OMI (Nov 2026) |
| F19 | Real shares cannot be shorted; short only via CFD; availability per ticker, changes daily; borrow cost in the swap; forced close on recall; a short CFD pays the dividend | high | T&C 7.33–7.35, 6.34, 6.36 |
| F20 | US dividend withholding 10% with W-8BEN vs 30% without; W-8BEN valid 3 years | high | XTB fee table; W-8BEN help |
| F21 | XTB Romania offers no BVB shares; real shares appear as „STC” | high | XTB help „Oferiți acțiuni?” (2026-05-06) |
| F22 | CFD orders: market (VWAP), limit, stop; SL/TP attachable; the stop is not guaranteed; trailing stops exist except on stock/ETF CFDs and real shares/ETFs | high | CFD execution policy (14.11.2026); XTB help (2026-11-25) |
| F23 | Real shares: no attached SL/TP; separate Sell Stop / Sell Limit from „Tranzacțiile mele” (+), total pending ≤ held (no OCO); place or modify only from pre-open; orders without expiry lose queue priority; price alerts only inside xStation (no e-mail or SMS) | high | XTB help (2026-06-23, 2026-05-05); OMI execution policy (24.11.2026) |
| F24 | XTB tables use Polish time; Romania = +1 h | high | XTB help (2026-10-28) |
| F25 | US stock CFDs only in the main session; EU stock CFDs mostly 09:00–17:30 CET | high | equity table (24.11.2026) |
| F26 | 24/5 trading on ~575 US real shares, opt-in; outside the session market → limit, stop → limit at the trigger; wider spreads | high | XTB help (2026-10-28) |
| F27 | Crypto CFDs trade from Saturday 04:00 to Friday 23:00 CET; no weekend for FX, index and commodity CFDs; 23:00–00:00 CET thin liquidity | high | CFD spec table (20.11.2026) |
| F28 | 2026: XTB withholds per gain 3% (≥ 365 days) or 6% (< 365 days) on shares, ETFs and CFDs. **Medium:** final, no loss offset | high / medium | Law 239/2025; XTB help |
| F29 | Dividends 16% from 2026, declared in the Declarația unică with a foreign-tax credit; Acc ETFs distribute nothing | high | Law 141/2025; ANAF; XTB note |
| F30 | CASS 10%; thresholds 24.300 / 48.600 / 97.200 lei for 2026 income | medium | ANAF regional note on OUG 128/2024; XTB note |
| F31 | Declarația unică by 25 May of the following year | high | XTB DU note (Feb 2026) |
| F32 | KDPW compensation max 20.100 € per investor; never covers market losses | high | KID CFD (Sept 2026); Document de prezentare |
| F33 | Professional status removes retail protections; XTB 1:200 | high | FCA PS19/18; XTB |
| F34 | Studies: 74–89% of retail CFD accounts lose (ESMA); FCA 82%; AMF 89%, and persistent traders 82% → 88% over 4 years | high | ESMA35-43-1000; FCA CP16/40; AMF 2014 |
| F35 | Stop-based sizing makes the loss at the stop independent of leverage; gap loss = exposure × gap; a fully used 5:1 account is closed after ~10% | high | evidence arithmetic |
| F36 | A 2×ATR stop was jumped on 16,9% of earnings reactions vs 0,10% of other days; average 1,74 R, max 4,45 R. Opening gaps: META −24,3% (Feb 2022), NFLX −29,7% (Apr 2022) | medium (measured) / high (events) | own measurement (Yahoo 2021–2026); Bloomberg/CNBC |
| F37 | First 15 minutes 4,0× midday (US), 3,3× (EU); the day's high or low within 30 minutes on 83% (US) and 63% (EU) of days; US data spikes | medium | own measurement (~60 sessions) |
| F38 | EUR/USD median 20-session move 1,4% (90th percentile 3,2%) | medium | own measurement |
| F39 | Correlations rise in falls | medium | Longin & Solnik 2001; Ang & Chen 2002 |
| F40 | Overtrading and leverage harm: Barber & Odean 11,4% vs 17,9%; AMF ≥ 1.000 orders −31.349 €; caps cut losses while warnings did not (Heimer & Simsek) | high | journals; AMF |
| F41 | Volatility: BTC 51%, ETH 69%, NVDA 53%, SPY 17,5% a year (medium); ESMA calls crypto "immature" (high) | medium / high | own measurement; ESMA |
| F42 | Market orders do not guarantee the price; limit orders may not fill; a stop becomes a market order | high | SEC bulletin (2026-08-18) |
| F43 | The GameStop 2021 squeeze (about 2.700% from low to intraday high) | high | SEC staff report (2021) |
| F44 | Backtests overfit; technical rules failed out of sample | high | Sullivan et al. 1999; Bailey et al. 2014 |
| F45 | XTB retail CFD contracts: DE40 25 € × level, min 0,002 lots (step 0,001); EU50 and FRA40 10 € × level, min 0,01; UK100 10 £ × level, min 0,01; US100 20 $ × level, min 0,003 (step 0,001); US30 5 $ × level, min 0,005; US500 50 $ × level, min 0,005 (step 0,005) | high | XTB CFD spec table (20.11.2026) |
| F46 | Stock/ETF CFDs: minimum trade value 50 USD (US), 50–100 EUR by market, 100 GBP (UK); markup 0,30%; P/L conversion 0,50% | high | XTB stock-CFD spec table (24.11.2026) |
| F47 | XTB's real-instrument symbols. Present: SXR8.DE, VUAA.DE, CSPX.UK, VUSA.UK, EQQQ.DE, SXRV.DE, ZPRR.DE, SXRT.DE, CAC.FR, ISF.UK, 4GLD.DE, SSLN.UK, CRUD.UK, IDTL.UK, and DAXEX.DE (the fund Yahoo calls EXS1.DE, ISIN DE0005933931). Absent under those symbols: EXS1, SGLN, PHAU, PHAG, BRNT, IBTM. Stock suffixes: .US .DE .FR .NL .UK .PL .ES .IT .CH .SE (also .BE .PT .DK .NO .FI) | high | XTB OMI spec table (24.11.2026) |
| F48 | „Lipsă acoperire la acțiuni” appears when closing a position that already has a pending sell order, or when selling more than is held | high | XTB help (2025-11-13) |
| F49 | At an opening gap, limit and stop orders execute at the first available price that meets the condition | high | XTB help „Gap la deschidere” (2025-04-02) |
| F50 | (merged into F23) | — | — |
| F51 | The minimum order value for real shares and ETFs differs per instrument (for example 1 EUR, 5 EUR, 5 CHF, 100 DKK) | high | OMI spec table (24.11.2026); XTB help (2025-11-13) |
| F52 | When the US and the EU change clocks on different dates (2026: 03-09 to 03-27 and 10-26 to 10-30; 2027: 03-15 to 03-26 and 11-01 to 11-05), the US opens at 15:30 and US data come at 14:30, Romanian time | high | computed with IANA zones (Intl) |
| F53 | XTB lists some XETRA ETFs under other tickers: EXSA → SXXPIEX.DE, EXV1 → SX7PEX.DE, EXH1 → SXEPEX.DE, EXV3 → SX8PEX.DE (matched by ISIN) | high (XTB rows) / medium (the Yahoo ticker ↔ ISIN match) | XTB OMI spec table (24.11.2026) |

| id | Judgment threshold (design choice) | Anchor |
|---|---|---|
| J1 | Leverage only at confidence `ridicată`; the scorecard's own class shows ≥ 30 closed trades with avg R > 0 (a minimum, not a proof: 30 trades cannot prove a 0,2 R edge); ≥ 90 days since the first saved position; 7 days of cooling-off after CFDs are switched on | evidence R1, R17, R18 |
| J2 | "Does not fit" = the ideal value > 100% of the free cash | evidence R2, R3 |
| J3 | Total exposure ≤ the owner's cap (1,5 or 2 times the account); never the 5:1 maximum | evidence R3 |
| J4 | Expected hold 10 sessions, limit 20; cost gate on 28 nights + markup + conversion, threshold min(0,07 R, avg R ÷ 3); events window 28 days; half the size within 14 days of a report | evidence R4, R5 |
| J5 | Volatility normal = ATR ≤ 2%, no `volatil` flag, mood known and ≠ PERICOL | evidence R6 |
| J6 | Total open risk ≤ 4% (tip from 4%, alarm from 5%); ≤ 2% per correlated theme; correlation ≥ 0,7 over 60 daily returns (≥ 40) | evidence R14 |
| J7 | Leverage only with ≤ 2 new positions in 7 days; the pace tip from 3 | evidence R17 |
| J8 | Gap stress = max(10%, 1,5 × stop distance) | evidence R3; F36 |
| J9 | Free cash ≥ 3 × the CFD margin; stock-CFD margin assumed at 50% (per-ticker tiers 20–100% are unknown) | F2, F6 |
| J10 | Any leverage discussion needs risk ≤ 1% per trade | the agreed plan; principle 4 |
| J11 | Stock-CFD minimum assumed at 100 EUR for EUR stocks (the table shows 50–100 by market) | F46 |

## Appendix B. Contradictions found and how this design resolves them

1. **Crypto.**
   - The universe marks the 37 crypto instruments `tradable: true`.
   - `claude.js` says „crypto cumpărat direct”.
   - The instrument page and Azi size crypto as a buy.
   - XTB offers crypto only as a CFD [F3].

   **Resolution:**
   - `veh_crypto` „sari peste” in v1;
   - the size is „Mărime teoretică”;
   - leverage NU;
   - the profile line is fixed (E10);
   - the radar entry text depends on the vehicle (E0);
   - the `tradable` semantics stay out of scope (Appendix C).
2. **BVB.** The `stock_ro` names are `tradable: true`, but XTB has no BVB shares [F21]. **Resolution:** `veh_bvb`, a theoretical size, broker-neutral position how-tos.
3. **Crypto holding cost.** `config.PAPER_CRYPTO_DAY_PCT` is 0,06 on m3-t6 (~22% a year), while the XTB table says 0,097222% a night (~35%). **Resolution:** the kb uses XTB's figure; E0 records the m3-t6 review item; E1's cross-check turns on after that merge.
4. **Proxies that XTB does not list** (EXS1, SGLN, PHAU, PHAG, BRNT, IBTM) [F47]. **Resolution:** `{yahoo, xtb}` pairs checked against XTB's table; BZ=F points to CRUD with „petrol WTI, nu Brent”; 10 universe ETFs show the other-listing row.
5. **The research inputs.**
   - The evidence research used a fee table of 29.06.2026 and broker-comparison financing figures; the broker research has the tables in force (24.11.2026, 07.12.2026). The broker figures win.
   - 79% is current (77% and 74% are stale).
   - The fractional minimum is per instrument [F51].
6. **Premises the research corrected:**
   - XTB **does** withhold Romanian tax;
   - CFD leverage cannot be switched off;
   - no short on real shares;
   - no attached SL/TP and no OCO on real shares;
   - no trailing stop on shares, ETFs or their CFDs;
   - XTB shows Polish time;
   - a pending full-size Sell Stop blocks a sale [F48];
   - the US open moves by an hour in the DST weeks [F52].

   The copy reflects all of them.
7. **Texts outside this feature.** `ui.json` onboarding[5] and the glossary's „Stop-loss” say to set the stop „chiar când intri”, which XTB does not allow on real shares. „Swap/overnight” says it applies only with leverage, and „Trailing stop” does not say XTB lacks it on shares. **Resolution:** all four texts are fixed in E1, with no key or structure change.
8. **Sizing on Azi.** `azi.js` uses `riskSize` (2 decimals for every class, capped against the whole account) next to the new free-cash tips. **Resolution:** E7 moves Azi onto `tips.sizeLineData()`, recorded as an M2 T9 amendment. `soldHalf` should use `qtyStep` (BVB 16, not 16,5); that is noted for M2 T9.

## Appendix C. Owner questions: decisions

**Privacy.** The owner's real answers (sub-accounts, account size, trading history) are stored only in owner state (Setări) or in private, gitignored notes. They never go into `docs/`, fixtures or `knowledge/`. Examples and fixtures keep the default 1.000 € account and the recommended EUR + USD setup.

- **C1, BVB ideas.** **Decision:** keep them visible in Top and Azi, with „nu la XTB” and a theoretical size, never „Cumperi”. The analysis stays useful as information, and the owner may open a Romanian broker account later. Hiding them would change the consultant's lists, which is out of scope. If the owner later prefers to hide them, that is a T13 ranking change.
- **C2, crypto ideas.** **Decision:** keep them visible with the avertisment „La XTB, crypto e doar CFD… sari peste”, with no steps and no buy line, even with CFDs switched on (v1).
- **C3, sub-accounts.** **Decision:** the default is EUR + USD (the agreed setup). The owner changes it with the „Cont” chips, and the main currency stays locked.
- **C4, „Contul tău”.** **Decision:** the total value of the XTB account (cash plus real positions at their current value). The help text says so (E2), and `cont_vechi` flags an impossible combination. CFD exposure never counts.
- **C5, leverage almost never.** **Decision:** yes, and the app says so plainly. With XTB's costs of 07.12.2026, XTB's minimum CFD sizes and a 1.000 € account, the rules never reach POATE. Every instrument still gets its own reason. The `levier` lesson states it, and the POATE branch stays tested for the day costs, the account or the experience change.

## Appendix D. Review resolution log

Each line gives the issue (lens) and its resolution (section).

**Safety**
- Minimum CFD order not checked (critical) → index CFDs not proposed, and their minimum shown; `min_size` gate for stock CFDs; Examples 4 and 9 (§3.2, §3.5, §3.9, F45–F46).
- Risk % unchecked (critical) → hard `risk` gate, from settings or the calculator; Example 12 (§3.5).
- Steps can leave a position without a stop → watch-only Buy Limit, today only, the „still above the stop” check, an evening cancel, pinned strings (§2.5).
- Crypto CFD gets a lower bar → v1 is always „sari peste”, with no CFD steps; the copy is fixed (§2.10, §3.6).
- „Cumperi” lines for crypto and BVB → „Mărime teoretică…” (§5.1, §5.2).
- No enforcement of the first months → `experience` gate (90 days + 7-day cooling-off), probation by class, reworded labels, checkbox 4 replaced by data (§3.5, §4.4, §5.4).
- Missing inputs fail open → fail closed for leverage, permissive only for information; earnings checked vs unknown (§3.3, §4.1).
- Portfolio not gated → `portfolio`, `theme`, `pace` gates; „mai puține poziții deschise” (§3.5, §3.6).
- `hold` constant; cost on 14 nights → `hold` removed; cost on 28 nights + markup + conversion, threshold min(0,07, avg ÷ 3) (§3.4, §3.5).
- POATE reads as approval → „nu e exclus”, the real variant first, CFD material collapsed, Azi line, toast, no margin in the headline (§3.6, §5.4).
- 79% missing on CFD surfaces → `loss_share` line, financing and counterparty checkboxes, demo step (§3.6, §5.4).
- Example 6 suggests 72% before earnings → half rule; test (§3.4, §3.6).
- Proxy steps contradict the proxy's verdict → the proxy's own verdict, no steps on the index page, no % translation (§2.2).
- Positions don't record CFD → `positions[].vehicle`, CFD how-tos, `cont_vechi` counts real only (§2.11, §2.13, §4.4).
- Red ✗ on safe states → owner-side labels, reasons-only by default, tones (§3.6, §3.7).
- Minors: the edge claim, `impozit`, the NU_E_NEVOIE gap wording, margin figures with CFDs off, time zones, TER and futures roll, the sell order. All applied (§2, §3.6, §3.7, §4.3).

**Correctness**
- Minimum CFD volume (critical) → as in Safety.
- Proxies not at XTB → checked pairs, `xtb_symbols`, BZ=F (§2.2, §4.2, F47, F53).
- Sell steps in the wrong order → cancel or resize first; IEȘI handles an executed stop; F48; test (§2.13).
- NU_E_NEVOIE adds no gap risk → copy names only costs (§3.6).
- Vehicle ignored → `vehicle` handling by kind (§3.2).
- Crypto copy contradicts itself → as in Safety.
- `poz_partial` lowers a raised stop → `stop_target = max(stopNow, entry)`; tests (§2.13).
- `short_detinut` vs `advisePosition` → variants from its action; a raise only when higher (§2.4).
- `events` fails open, only 14 days, null ambiguous → `earnings_checked`, a 28-day fetch, `yf_next_earnings`, fail closed, relabelled, the 15–28-day copy (§2.6, §3.5, §4.1).
- Position tips assume real shares → per-vehicle variants (§2.13).
- Minors:
  - constant gates removed;
  - POATE scope stated exactly, with a property test;
  - timing conflict resolved;
  - DST;
  - tax hedges;
  - formatter rules;
  - proxy currency order;
  - `fit_qty` with fees and `{fee_sell}`;
  - precedence and the step wording;
  - ETC CFD row;
  - the gap stress;
  - fixtures consistent with dates;
  - Romanian time;
  - closing-price vs open-gap figures.

  All applied (§2, §3.4, §3.5, §4.1, F36, F52).

**UX**
- `poz_partial` lowers the stop (critical) → as above.
- The checklist reads as a to-do list (critical) → as in Safety.
- Important tips not first → pinned avertisment tips, „După raport” in step 2, the crypto and BVB banner and verb, the Azi line merged (§2.14, §5.1, §5.2).
- Timing contradictions → one rule: a watch-only Buy Limit after open + 30; the `deschidere` retitle (§2.5, §2.6).
- Four quantities → one recommended quantity (§3.4, principle 9).
- Repetition → rule 8; risk-row action lines; Azi chip dedupe; trimmed position how-tos; a no-repetition test (§2.6, §2.13, §6.1).
- Too many tips → tiers, ranks, budgets, the merged portfolio row (§2.11, §2.14).
- „stopul” spelling → „stop-ul” everywhere; test (§2.1).
- „pierzi tot” → „pierderea rămâne” (§3.6).
- `onboarding[5]` and glossary contradictions → E1 text fixes (Appendix B.7).
- Alerts → the app's radar first, xStation as fallback, concrete levels (§2.5).
- Accessibility → §5.8.
- Probation sentences → one per case, linked to «Scor» (§3.6).
- Lead with the beginner reason → owner primary plus a clause; tones (§3.5, §3.6).
- Minors:
  - grammar and plurals;
  - plain-Romanian replacements;
  - quotes and buttons;
  - leverage notation;
  - card names and icons;
  - Setări interactions;
  - USD formats;
  - gap direction;
  - cost framing (the safety wording wins over „câștigi în medie”);
  - currency wording;
  - Azi short form;
  - glossary entries;
  - CFD volume step.

  All applied (§2.1, §3.6, §5.4).

**Integration**
- Stale settings merge → per-key merge, safer-value rule, test (§4.4).
- No producer for earnings and macro data → the T13 calendar input and M3 T9 wiring, the source order (§4.1).
- Proxy steps vs the M2 rule → no steps on index pages; the M2 rule unchanged (§2.2).
- Sizing lines contradict → `sizeLineData` and `recommendedSize`; capped banner from free cash (§5.1, §5.2).
- Amendment timing → task E0, runnable now (§8).
- Minors:
  - `v.onCalc`;
  - `loadInsts` in E6;
  - `promptText` in E10;
  - `normalize` never inserts;
  - account meaning shipped in E2;
  - static context template;
  - IANA sessions with the `sessions.py` cross-check;
  - the `onboarding[5]` text;
  - E12 on M3 T9 + T10, with `avg_r` null failing;
  - the crypto-rate fix as a review item on the m3-t6 branch, before it merges (E0);
  - E3 depends only on E1;
  - E2 and E8 deploy together;
  - the privacy note.

  All applied (§4–§8, Appendix C).
