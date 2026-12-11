# Execution Tips („Cum se tranzacționează la XTB”) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For every instrument, tell the owner how to trade it at XTB:
- the real share or ETF, a CFD, or nothing;
- whether leverage is worth it, with the reason and the money involved;
- short or not;
- the exact xStation orders and when to place them;
- which sub-account to use;
- the costs and taxes.

The tone is honest and conservative, with no promise of gains. Leverage is "no" by default and answered case by case.

**Architecture:**
- **Facts and Romanian copy:** one knowledge-base file, `engine/trader/knowledge/execution.json`, validated by pytest. It is served as `/data/kb/execution.json`.
- **Logic:** every owner-dependent answer is computed by a pure module, `web/lib/tips.js`, tested with node:test. This covers the vehicle, sizing, the leverage gates and the tips.
- **Views:**
  - the instrument page, Azi, Pozițiile mele, Setări and Învață render what `tips.js` returns;
  - `claude.js` prints its lines.
- **Engine:** T12's contract is unchanged. T13 adds the earnings fields and ATR %. M3 T9 produces the earnings and macro data.
- **Owner state:** five optional settings keys and an optional position key, validated by the same rules in three places (cloud, client, local server), with a per-key merge.

**Tech Stack:**
- the web: vanilla JS ES modules (ES2022), with `node --test` on Node 24;
- the engine: Python 3 with pytest (`.venv/Scripts/python.exe`);
- the cloud: Cloudflare Pages Functions (`functions-lib/*.js`, node:test);
- the browser QA: Playwright (M2 T9).

**Inputs (binding):**
- `docs/superpowers/specs/2026-12-08-execution-tips-design.md` (the spec; every Romanian string named below is copied from it exactly);
- `docs/superpowers/specs/2026-12-07-data-schema.md`;
- the M1, M2 and M3 plans in `docs/superpowers/plans/`.

## Conventions (apply to every task)

**Working**
- Work from the repo root on a branch per task (`tips-e<N>`), in a worktree, and merge into `m1-engine` after review.
- Run the tests from the repo root:
  - `.venv/Scripts/python.exe -m pytest engine/tests -q`
  - `node --test "web/tests/*.test.mjs" "functions-lib/*.test.mjs"`
- TDD: write the failing test, run it, implement, run it again, commit.
- Commit message trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Use a message file or a heredoc.

**Romanian copy**
- Correct diacritics (ș ț with a comma below), „…” quotes, « » only when nested.
- Always „stop-ul” and „Sell Stop-ul”, never „stopul”.
- Identifiers and comments are in English.

**Formatting helpers (spec §2.1)**
- Amounts in the account currency: `format.money`.
- Quote amounts with sub-units: `sizing.amountText`.
- UI prices: `tips.priceText`. Prompt prices: `claude.pricer().withCcy`.
- Unsigned shares of the account: `num(x, 0) + "%"`. Stop and ATR distances: `num(x, 1) + "%"`.
- Counts: `format.plural`. Quantities: `claude.qtyText`.
- Never `positions.js riskSize`.

**Do not touch**
- `web/lib/positions.js` `advisePosition`/`adviceExplain`;
- `engine/tests/fixtures/position_cases.json`;
- the keys and structure of `engine/trader/knowledge/ui.json` (E1 changes one text only);
- `engine/trader/config.py`, except the m3-t6 review item recorded in E0;
- the four pinned default states (`functions-lib/auth.js` `DEFAULT_STATE`, `serve.py` `_default_state`, `store.js` `defaultState`, the data-schema default).

**Privacy:** never write the owner's real answers (sub-accounts, account size, history) into `docs/`, fixtures or `knowledge/`. Examples keep 1.000 € and EUR + USD.

## How this plan depends on T12, T13 and M2 T9

**T12 consultant** (`m1-t12`, pending review): the contract is unchanged.
- The tips read the plan, the confidence, the risk-flag codes, `sell_note_ro` and the stop clamp of 1–3 × ATR.
- E3–E10 work today on the fixtures from `web/dev/make_fixtures.py`, which follow the same contract.

**T13 pipeline** (not started): E0 amends its plan text **before it starts**.
- E11 is implemented **inside** T13: `earnings_date`, `earnings_checked`, `top[].ap/ed/ek`, the optional `calendar` argument, the `knowledge/*.json` glob.
- Until then `tips.js` falls back: earnings unknown, so leverage fails closed; information tips use the `earnings` flag.

**M2 T9 integration** (not started):
- E7 brings forward T9's Azi sizing change (`riskSize` → `tips.sizeLineData`).
- E13 runs with T9's visual QA and moves the tips CSS into `web/styles.css`.
- E0 records both in the M2 plan, plus `soldHalf` using `qtyStep`.
- Land the tips before T9's screenshots, or shoot again.

**Other M3 tasks:**
- M3 T6 (`m3-t6`, unmerged) owns `config.py`. E0 records the `PAPER_CRYPTO_DAY_PCT` fix as a review item for that branch; E1's cross-checks skip until it merges.
- M3 T8 (the radar's entry text) and M3 T9 (earnings and macro data, the scorecard file) are amended by E0.
- M3 T10 (the web live views) edits the same files as E6 and E7: keep to the functions named in each task.

**Task order:** E0 → E1 → E2 → E3 → E4 → E5 → E6, E7, E8 (E8 deploys together with E2), E9 → E10 → E11 (inside T13) → E12 (after M3 T9 + T10) → E13 (with M2 T9) → E14 (optional).
- E0, E1 and E2 can start now, in parallel.
- E9 needs only E1.

## File map

| File | Task | Change |
|---|---|---|
| `docs/superpowers/specs/2026-12-08-execution-tips-design.md`, `docs/superpowers/plans/2026-12-08-execution-tips.md` | E0 | create (this spec and plan) |
| `docs/superpowers/plans/2026-12-07-m1-engine-core.md`, `…-m2-web-app.md`, `…-m3-live.md` | E0 | append the amendment blocks |
| `docs/superpowers/specs/2026-12-07-data-schema.md` | E0, E2 | engine fields (E0); owner settings and merge (E2) |
| `engine/trader/knowledge/execution.json` | E1 | create |
| `engine/trader/knowledge/glossary.json`, `ui.json` | E1 | text edits and 4 new glossary terms |
| `engine/tests/test_knowledge.py` | E1 | `FILES`, `test_execution`, cross-checks |
| `engine/tests/fixtures/owner_state_cases.json` | E2 | create |
| `functions-lib/auth.js`, `auth.test.mjs`, `routes.test.mjs` | E2 | settings and position-vehicle validation |
| `web/lib/statecheck.js`, `web/tests/statecheck.test.mjs` | E2 | same |
| `engine/trader/serve.py`, `engine/tests/test_serve.py` | E2 | same |
| `web/lib/store.js`, `web/tests/store.test.mjs` | E2 | `normalize` and the per-key merge |
| `web/views/setari.js` | E2, E8 | the „Cont” help text (E2); chips and the CFD card (E8) |
| `web/lib/tips.js`, `web/tests/tips.test.mjs`, `web/tests/fixtures/tips_cases.json` | E3–E5 | create |
| `web/lib/kb.js`, `web/sw.js` | E3 | `execution()` getter; SHELL entry |
| `web/views/instrument.js`, `web/views/instrument.css` | E6 | `execCard`, `calcResult`, `planCard`, `risksBlock`, `openAddPosition` |
| `web/views/azi.js`, `web/views/pozitii.js` | E7 | size line, tip line, „Pe scurt”, position rows, sheet |
| `web/lib/ui.js`, `web/app.js` | E8 | `seg()` disabled option; Setări description |
| `web/views/invata.js` | E9 | tab and panel |
| `web/lib/claude.js`, `web/tests/claude.test.mjs`, `tools/write_context.py` | E10 | profile line, `execLines` |
| `engine/trader/pipeline.py`, `output.py`, `jobs.py`, `engine/tests/test_pipeline.py`, `web/dev/make_fixtures.py` | E11 | inside T13 and M3 T9 |
| `web/views/instrument.js`, `web/views/azi.js` | E12 | the scorecard into `ctx` |
| `web/styles.css` | E13 | the tips CSS |
| `web/views/top.js`, `web/tests/top.test.mjs` | E14 | chips |

---

### Task E0: Docs, the spec, the plan and the amendments to other plans

**Depends on:** nothing; run now.
- **T12:** none.
- **T13:** **must land before T13 starts** (it amends T13's contract).
- **M2 T9:** amends its plan text.

**Files:**
- Create:
  - `docs/superpowers/specs/2026-12-08-execution-tips-design.md`
  - `docs/superpowers/plans/2026-12-08-execution-tips.md`
- Modify:
  - `docs/superpowers/plans/2026-12-07-m1-engine-core.md`
  - `docs/superpowers/plans/2026-12-07-m2-web-app.md`
  - `docs/superpowers/plans/2026-12-07-m3-live.md`
  - `docs/superpowers/specs/2026-12-07-data-schema.md`

- [ ] **Step 1: Add the spec and this plan** at the two paths above, unchanged.

- [ ] **Step 2: Append to the M1 plan**, after the Task 13 section, a block titled `### Amendment: execution tips (binding for Task 13)`:

  - **`pass2` signature:** `pass2(p, pool, mood, fx_to_eur, calendar=None)`, where `calendar = {"earnings": {symbol: (date | None, checked: bool)}, "events_today": {ccy: [title, …]}}`.
    - Without a calendar, everything is unknown.
    - With one, `Context.earnings_in_days = (date − scan_date).days` when there is a date, and `Context.events_today = calendar["events_today"].get(base_currency, [])`. T12's `earnings` and `macro` flags then fire.
  - **inst payload, top level:** `earnings_date` (ISO `YYYY-MM-DD` or null) and `earnings_checked` (bool).
    - true means the lookup covered 28 days, or a date was found;
    - `null` + true means none within 28 days;
    - `null` + false means unknown.
  - **`latest.top[]` rows** carry exactly the data-schema doc's fields: `s, n, c, cur, v, sc, cf, l, ch, rr, hl, plan{e, ea, s, t1, t2}, flags[codes]`. Add:
    - `ap` = `round(atr / close × 100, 2)`;
    - `ed` = `earnings_date`;
    - `ek` = `earnings_checked`.
  - **The knowledge copy** stays a glob, `engine/trader/knowledge/*.json` → `<out>/kb/`, so `execution.json` is published without a code change.
  - **Tests to add to `engine/tests/test_pipeline.py`:**
    - every inst payload has `earnings_date` and `earnings_checked`, and every top row has `ap`, `ed` and `ek`;
    - with `calendar={"earnings": {"T0": (scan_date + 3 days, True)}, "events_today": {"USD": ["CPI"]}}`, the T0 advice has the `earnings` and `macro` flags and `earnings_date == scan_date + 3`;
    - a symbol absent from a checked map gets `earnings_date: null, earnings_checked: true`.

- [ ] **Step 3: Append to the M3 plan**, after the binding amendments, a block `### Amendments: execution tips` containing:

  - **Task 9 (the deep job):**
    1. **Before pass2:**
       - `earnings_window(days=28)`: weekdays only, ~52 s. A failure goes to `errors`, and every US stock is then unchecked.
       - Map each US stock to `(date, True)`, or `(None, True)` when the fetch was complete and the stock is not in it.
       - `fetch_week()`: impact-3 events per currency, for today and tomorrow in Europe/Bucharest.
       - Pass both as `calendar` to `pass2`.
    2. **After ranking:** for each `stock_eu` row in `top` (at most 50), call `calendar.yf_next_earnings(symbol)` with a total budget of 60 s. On a date, set `(date, True)` and run `pass2` again for that instrument, so the flag agrees. Then write the files.
    3. **`<out>/scorecard.json`** stays as planned (`paper.scorecard()`, with `trades`, `avg_r` and `by_class`). The web's leverage probation reads `by_class[cls]` (tips E12).
    4. **The Telegram daily summary** adds „ (la XTB: doar CFD)” after a crypto pick and „ (nu la XTB)” after a `stock_ro` pick.
  - **Task 8 (the radar):**
    - The `entry` event's `text_ro` depends on the vehicle, from `knowledge/execution.json`:
      - `classes[cls].vehicle == "cfd_only"` uses `radar_ro.entry_cfd_only`;
      - `"none_at_broker"` uses `radar_ro.entry_none_at_broker`;
      - anything else keeps today's text.
    - Trend and orb events never mention leverage.
  - **Task 10 (the web live views):**
    - Stay out of these functions:
      - in `instrument.js`: `execCard`, `planCard`, `calculator`/`calcResult`, `risksBlock` and `openAddPosition`;
      - in `azi.js`: `ideaCard`, `sizeLine` and `planCard`.
    - The Events card takes earnings in the same order as `tips.js`: `inst.earnings_date` → `live.earnings` → the `earnings` flag.
    - Add `getScorecard()` as planned; tips E12 uses it.
  - **Task 6 (review item for the `m3-t6` branch, before it merges):** `PAPER_CRYPTO_DAY_PCT = 0.097222` (XTB swap table of 07.12.2026, crypto long 0,097222%/night; the 0.06 estimate is too low), with `test_paper` expectations updated. After the merge, the cross-check in `test_knowledge.py` (E1) turns on by itself.

- [ ] **Step 4: Append to the M2 plan**, in the amendments section, a bullet `**Execution tips (from the tips plan).**` containing:
  - Azi's `sizeLine()` moves to `tips.sizeLineData()` in tips task E7. Task 9 does not redo it, and only unifies the remaining helpers.
  - `pozitii.js soldHalf()` must use `sizing.qtyStep(cls)` for the half: BVB 33 → 16, crypto 0,0667 → 0,0333. Today it uses `floor2` for every class.
  - Task 9 moves the tips CSS (`.inst-exec*`, `.azi-tip`, `.pz-exec*`, `.st-o-cfd`, `.learn-exec*`) into `web/styles.css` under its markers.
  - The screenshots include the tips states of spec §6.4.
  - The QA checks the accessibility rules of spec §5.8.

- [ ] **Step 5: Data-schema doc (the engine side).**
  - In the `latest.json` example, add `"ap": 2.93, "ed": "2026-12-13", "ek": true` to the top row.
  - Add a bullet: „`ap`: ATR as % of the close (2 decimals). `ed`/`ek`: the next earnings date (exchange-local ISO) or null, and whether the lookup covered 28 days (`ed` null + `ek` true = none within 28 days; `ek` false = unknown).”
  - In the inst example, add `"earnings_date": "2026-12-13", "earnings_checked": true` after `"atr"`.
  - Under `web/data/kb/*.json`, add: „`execution.json`: XTB facts (dated) and the Romanian execution tips, lessons and leverage texts (tips plan E1).”

- [ ] **Step 6: Verify.**
  - `git diff --stat` shows only the docs files.
  - `grep -n "Amendment: execution tips" docs/superpowers/plans/2026-12-07-m1-engine-core.md` finds the block.
  - The new documents contain no absolute local paths: `grep -nE '\b[A-Z]:[\\/]' docs/superpowers/specs/2026-12-08-execution-tips-design.md docs/superpowers/plans/2026-12-08-execution-tips.md` prints nothing. Read the diff once for user names; there should be none.

- [ ] **Step 7: Commit.** `docs: execution tips spec, plan and amendments (M1 T13, M2 T9, M3 T6/T8/T9/T10, data schema)`

---

### Task E1: Knowledge base `execution.json`, lessons and text fixes

**Depends on:** nothing; can start now on `m1-engine`.
- **T12 / T13 / M2 T9:** none (T13 copies the file by glob).
- **M3 T6:** the cross-checks skip until it merges.

**Files:**
- Create: `engine/trader/knowledge/execution.json`
- Modify:
  - `engine/trader/knowledge/glossary.json`;
  - `engine/trader/knowledge/ui.json` (one text);
  - `engine/tests/test_knowledge.py`.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_knowledge.py`.

  - **Add `"execution.json"` to `FILES`**, so the UTF-8, no-cedilla and whitespace checks apply.
  - **Add `test_execution()`**, which asserts:
    1. **Top-level keys:** `as_of, sources, thresholds, hold, classes, financing, costs, stock_cfd, cfd_contracts, cfd_map, proxies, inverse, etc, xtb_symbols, xtb_suffix, sessions, us_data, margin_levels, loss_share, tax, protection, default_acc_ccys, acc_ccy_choices, radar_ro, tips, levier, steps, portfolio, settings_ro, summary_ro, lessons`.
    2. **`classes`** has exactly the 8 classes `stock_us stock_eu stock_ro etf index commodity forex crypto`, each with `vehicle` ∈ {real, none_at_broker, cfd_only, context}.
    3. **`tips`** keys == the 46 ids listed in Step 4.
       - Every tip has `severity` ∈ {info, atenție, avertisment}, `tier` ∈ {0, 1, 2}, an int `rank`, and `lesson` either a lesson id or null.
       - `title_ro` is ≤ 6 words (a `{placeholder}` counts as one), in the tip or in each variant.
       - `text_ro` is 1–2 sentences, in the tip or in each variant. Split on `(?<=[.!?])\s+(?=[A-ZĂÂÎȘȚ„«])` after replacing every `{…}` with `X`.
    4. **Placeholders** in all strings come from the allowed set. It is the union of the placeholders used in spec §2–§3: name, p1, p1_xtb, p1_verdict, etf_kind, note, commodity_gen, cfd_year, omi_as_of, xtb_symbol, entry, entry_alt_part, stop, t1, qty, half, rest, half_qty, stop_now, stop_new, stop_target, raise, action, when, date_ro, earnings_ro, open, open30, us_open, us_close, us_data, market, ccy, fee, fee_sell, fee_share, unit_sg, pct, country_ro, big, amount, sym, rho, theme_risk, total_risk, n, n_poz, risk, account, accrued, per_night, n_zile, level_part, level, V, loss, cost_max, sessions_max, conf, class_name, avg, atr, min_acc, min_loss, min_pct, cfd_name, value, rec_loss, step, free, x, max, thr_money, cost_share, cost_R, gain_t1, fin_exp, fin_max, nights_exp, nights_max, markup, conv_part, conv, margin_min, gap, gap_loss, gap_R, gap_loss_fit, ideal_qty, V_inst, financing_as_of, min_value_text, clause, city_ro, entry_alt, sell_stop, stop_pct, fit_qty, reason, title, text.
    5. **No string anywhere** contains, case-insensitively:
       - „câștig sigur”, „profit garantat”, „fără risc”, „sigur crește”;
       - „avantaj”, „vei câștiga”, „câștigi ~”;
       - a match of `\bstopul\b` or `\bstopuri`.
    6. **`lessons`:** exactly 14, ids in this order: `levier, cfd-sau-real, costuri, short, ordine, momentul, valuta, fractiuni, bvb, crypto, corelatie, impozit, greseli, protectie`. Each has a non-empty `title_ro`, `summary_ro`, ≥ 2 `sections` (each with `h_ro` and `p_ro`), and `terms` that all exist in `glossary.json`.
    7. **Universe consistency** (load `engine/trader/universe_static.json`):
       - every `proxies` key is an instrument with `tradable: false`;
       - every `proxies[k][i].yahoo` is an instrument with `tradable: true`;
       - every `proxies[k][i].xtb` is a value of `xtb_symbols.map`;
       - `set(xtb_symbols.map) == {s for s in universe if cls == "etf"}`, with values a string or None;
       - every `etc` key is a universe ETF; `inverse == ["^TNX"]`;
       - every `cfd_map` key has `tradable: false`.
    8. **Financing:**
       - every `etc[..].cfd` and every `cfd_map` value is in `financing.rates`;
       - `set(cfd_contracts) ⊂ set(cfd_map.values())`;
       - every `classes[..].cfd_fin_by_ccy` value is in `financing.rates`;
       - for every rate, `0 <= long < 0.2`.
    9. **Pinned thresholds:**
       - `risk_max_pct == 1`, `atr_pct_max == 2.0`, `cost_max_r == 0.07`, `margin_cover == 3`, `probation_trades == 30`;
       - `experience_days == 90`, `cooling_days == 7`, `earnings_window_days == 28`, `earnings_half_days == 14`;
       - `max_lev_choices == [1, 1.5, 2]`, `stock_cfd.margin_assumed_pct == 50`.
    10. **Dates and zones:**
        - every `sessions[ex].tz` and `us_data.tz` loads with `zoneinfo.ZoneInfo`;
        - `open`/`close` match `^\d{2}:\d{2}$`;
        - every `as_of` field is an ISO date.
  - **Add `test_execution_matches_engine()`:**
    - `hold.expected_sessions == config.PRIMARY_H`.
    - Behind `pytest.importorskip("trader.paper")`, or `getattr` with a skip until m3-t6 merges:
      - `hold.max_sessions == paper.MAX_SESSIONS`;
      - `costs.fx_conversion_pct == config.PAPER_FX_FEE_PCT`;
      - `default_acc_ccys == list(config.PAPER_ACCOUNT_CCYS)`;
      - `costs.buy_tax_pct == config.PAPER_BUY_TAX_PCT`;
      - `financing.rates["CRYPTO"][0] == config.PAPER_CRYPTO_DAY_PCT` (skip while it is 0.06; the E0 review item fixes it);
      - for every `ex` in `sessions`: `trader.sessions.session_for({"symbol": "X", "cls": "stock_eu", "exchange": ex}).tz == sessions[ex].tz`.
  - **Extend `test_ui()`:** `"Sell Stop" in ui["onboarding"][5]`.
  - **Extend `test_glossary()`:**
    - the terms `Buy Limit / Sell Limit`, `Sell Stop`, `Pre-deschidere`, `xStation` and `Levier (leverage)` exist;
    - `"Sell Stop" in def("Stop-loss")`;
    - `"XTB" in def("Trailing stop")`;
    - `"fără levier" in def("Swap/overnight")`.

- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest engine/tests/test_knowledge.py -q`. Expected: fail (the file and terms are missing).

- [ ] **Step 3: Write `engine/trader/knowledge/execution.json`.** Compact or indented UTF-8; no empty strings, no double spaces. The facts block, exactly:

```json
{
  "as_of": "2026-12-08",
  "sources": {
    "fees": "XTB, Tabelul de comisioane și taxe, în vigoare din 24.11.2026",
    "swaps": "XTB, tabelele punctelor swap (acțiuni CFD și ETF CFD; CFD-uri pe valute, indici, mărfuri și criptoactive), în vigoare din 07.12.2026",
    "margins": "XTB, Tabelul de marje pentru acțiuni CFD și ETF CFD, în vigoare din 24.11.2026",
    "cfd_spec": "XTB, Tabel de specificații pentru contracte CFD pe valute, mărfuri, indici și criptoactive, din 20.11.2026",
    "stock_cfd_spec": "XTB, Tabel specificații acțiuni CFD și ETF CFD, activ din 24.11.2026",
    "omi_spec": "XTB, Tabelul de specificații pentru instrumentele pieței organizate (OMI), în vigoare din 24.11.2026",
    "tc": "XTB, Regulament cu privire la prestarea de servicii, în vigoare din 30.11.2026",
    "help": "XTB, centrul de asistență: Lipsă acoperire la acțiuni (13.11.2025), Gap la deschidere (02.04.2025), Stop Loss și Take Profit în aplicația mobilă (23.06.2026), Alerte de preț (05.05.2026)",
    "esma": "Decizia (UE) 2018/796 a ESMA",
    "tax": "Legea 239/2025 și Legea 141/2025"
  },
  "thresholds": {
    "risk_max_pct": 1, "atr_pct_max": 2.0, "earnings_window_days": 28, "earnings_half_days": 14, "fit_share": 1.0,
    "cost_max_r": 0.07, "margin_cover": 3, "probation_trades": 30, "experience_days": 90, "cooling_days": 7,
    "total_risk_max_pct": 4, "total_risk_warn_pct": 4, "total_risk_alarm_pct": 5, "theme_risk_max_pct": 2,
    "corr_min": 0.7, "corr_days": 60, "corr_min_overlap": 40, "pace_max_entries": 2, "pace_tip_entries": 3,
    "gap_stress_pct": 10, "gap_stop_mult": 1.5, "tax_long_days": 365, "tax_hint_days": 30, "stale_days": 60,
    "max_lev_choices": [1, 1.5, 2], "calendar_fresh_hours": 36, "radar_fresh_minutes": 60
  },
  "hold": {"expected_sessions": 10, "max_sessions": 20, "nights_per_session": 1.4},
  "classes": {
    "stock_us": {"vehicle": "real", "esma_max": 5, "cfd_fin_by_ccy": {"USD": "stock:USD"}},
    "stock_eu": {"vehicle": "real", "esma_max": 5, "cfd_fin_by_ccy": {"EUR": "stock:EUR", "GBP": "stock:GBP", "PLN": "stock:PLN"}},
    "etf": {"vehicle": "real", "esma_max": 5, "cfd_fin_by_ccy": {"USD": "stock:USD", "EUR": "stock:EUR", "GBP": "stock:GBP"}},
    "stock_ro": {"vehicle": "none_at_broker"},
    "crypto": {"vehicle": "cfd_only", "esma_max": 2, "cfd_fin": "CRYPTO"},
    "index": {"vehicle": "context", "esma_max_major": 20, "esma_max_other": 10},
    "commodity": {"vehicle": "context", "esma_max_gold": 20, "esma_max_other": 10},
    "forex": {"vehicle": "context", "esma_max_major": 30, "esma_max_other": 20}
  },
  "financing": {
    "as_of": "2026-12-07",
    "unit": "% din valoare pe noapte, [cumpărare, vânzare], pozitiv = plătești",
    "rates": {
      "stock:USD": [0.02367, 0.00133], "stock:EUR": [0.01929, 0.00571], "stock:GBP": [0.02357, 0.00143],
      "stock:PLN": [0.02256, 0.00244], "US500": [0.022194, 0.000028], "US100": [0.022194, 0.000028],
      "US30": [0.022194, 0.000028], "US2000": [0.022194, 0.000028], "DE40": [0.017903, 0.004319],
      "EU50": [0.019292, 0.005708], "FRA40": [0.019292, 0.005708], "UK100": [0.023572, 0.001428],
      "GOLD": [0.034694, 0.012528], "SILVER": [0.038861, 0.016694], "OIL": [0.043028, 0.020861],
      "OIL.WTI": [0.043028, 0.020861], "NATGAS": [0.043028, 0.020861], "EURUSD": [0.008456, -0.000125],
      "CRYPTO": [0.097222, 0.027778], "24H7": [0.069444, 0.069444]
    }
  },
  "costs": {
    "commission_free_eur_month": 100000, "commission_above_pct": 0.2, "commission_above_min_eur": 10,
    "fx_conversion_pct": 0.5, "fx_transfer_weekend_pct": 0.8, "cfd_auto_close_days": 365,
    "buy_tax_pct": {".L": 0.5, ".PA": 0.4, ".MI": 0.1, ".MC": 0.2},
    "buy_tax_country_ro": {".L": "Regatul Unit", ".PA": "Franța", ".MI": "Italia", ".MC": "Spania"},
    "buy_tax_big_ro": {".PA": " și valoare de peste 1 miliard €", ".MC": " și valoare de peste 1 miliard €", ".MI": " și valoare de peste 500 de milioane €"}
  },
  "stock_cfd": {"as_of": "2026-11-24", "markup_pct": 0.30, "pl_conversion_pct": 0.5,
                "min_value": {"USD": 50, "EUR": 100, "GBP": 100}, "margin_assumed_pct": 50},
  "cfd_contracts": {
    "as_of": "2026-11-20",
    "DE40": {"lot_value": 25, "lot_ccy": "EUR", "min_lots": 0.002, "lot_step": 0.001},
    "EU50": {"lot_value": 10, "lot_ccy": "EUR", "min_lots": 0.01, "lot_step": 0.01},
    "FRA40": {"lot_value": 10, "lot_ccy": "EUR", "min_lots": 0.01, "lot_step": 0.01},
    "UK100": {"lot_value": 10, "lot_ccy": "GBP", "min_lots": 0.01, "lot_step": 0.01},
    "US100": {"lot_value": 20, "lot_ccy": "USD", "min_lots": 0.003, "lot_step": 0.001},
    "US30": {"lot_value": 5, "lot_ccy": "USD", "min_lots": 0.005, "lot_step": 0.005},
    "US500": {"lot_value": 50, "lot_ccy": "USD", "min_lots": 0.005, "lot_step": 0.005}
  },
  "cfd_map": {"^GSPC": "US500", "^NDX": "US100", "^DJI": "US30", "^RUT": "US2000", "^GDAXI": "DE40",
              "^STOXX50E": "EU50", "^FCHI": "FRA40", "^FTSE": "UK100", "GC=F": "GOLD", "SI=F": "SILVER",
              "CL=F": "OIL.WTI", "BZ=F": "OIL", "NG=F": "NATGAS", "EURUSD=X": "EURUSD"},
  "proxies": {
    "^GSPC": [{"yahoo": "CSPX.L", "xtb": "CSPX.UK", "kind": "etf"}, {"yahoo": "SXR8.DE", "xtb": "SXR8.DE", "kind": "etf"},
              {"yahoo": "VUAA.DE", "xtb": "VUAA.DE", "kind": "etf"}, {"yahoo": "VUSA.L", "xtb": "VUSA.UK", "kind": "etf"}],
    "^NDX": [{"yahoo": "EQQQ.DE", "xtb": "EQQQ.DE", "kind": "etf"}, {"yahoo": "SXRV.DE", "xtb": "SXRV.DE", "kind": "etf"}],
    "^RUT": [{"yahoo": "ZPRR.DE", "xtb": "ZPRR.DE", "kind": "etf"}],
    "^GDAXI": [{"yahoo": "EXS1.DE", "xtb": "DAXEX.DE", "kind": "etf"}],
    "^STOXX50E": [{"yahoo": "SXRT.DE", "xtb": "SXRT.DE", "kind": "etf"}],
    "^FCHI": [{"yahoo": "CAC.PA", "xtb": "CAC.FR", "kind": "etf"}],
    "^FTSE": [{"yahoo": "ISF.L", "xtb": "ISF.UK", "kind": "etf"}],
    "GC=F": [{"yahoo": "4GLD.DE", "xtb": "4GLD.DE", "kind": "etc"}],
    "SI=F": [{"yahoo": "SSLN.L", "xtb": "SSLN.UK", "kind": "etc"}],
    "CL=F": [{"yahoo": "CRUD.L", "xtb": "CRUD.UK", "kind": "etc"}],
    "BZ=F": [{"yahoo": "CRUD.L", "xtb": "CRUD.UK", "kind": "etc", "note_ro": "petrol WTI, nu Brent"}],
    "^TNX": [{"yahoo": "IDTL.L", "xtb": "IDTL.UK", "kind": "etf"}]
  },
  "inverse": ["^TNX"],
  "etc": {
    "4GLD.DE": {"cfd": "GOLD", "commodity_gen_ro": "aurului"}, "SGLN.L": {"cfd": "GOLD", "commodity_gen_ro": "aurului"},
    "PHAU.L": {"cfd": "GOLD", "commodity_gen_ro": "aurului"}, "PHAG.L": {"cfd": "SILVER", "commodity_gen_ro": "argintului"},
    "SSLN.L": {"cfd": "SILVER", "commodity_gen_ro": "argintului"}, "CRUD.L": {"cfd": "OIL.WTI", "futures": true},
    "BRNT.L": {"cfd": "OIL", "futures": true}
  },
  "xtb_symbols": {
    "as_of": "2026-11-24",
    "map": {
      "VWCE.DE": "VWCE.DE", "VWRL.AS": "VWRL.NL", "EUNL.DE": "EUNL.DE", "IWDA.AS": null, "XDWD.DE": "XDWD.DE",
      "IUSQ.DE": "IUSQ.DE", "IUSN.DE": "IUSN.DE", "CSPX.L": "CSPX.UK", "SXR8.DE": "SXR8.DE", "VUSA.L": "VUSA.UK",
      "VUAA.DE": "VUAA.DE", "EQQQ.DE": "EQQQ.DE", "SXRV.DE": "SXRV.DE", "ZPRR.DE": "ZPRR.DE", "IS3N.DE": "IS3N.DE",
      "VFEM.DE": "VFEM.DE", "SJPA.L": "SJPA.UK", "FXC.L": null, "QDV5.DE": "QDV5.DE", "EXSA.DE": "SXXPIEX.DE",
      "EXS1.DE": "DAXEX.DE", "SXRT.DE": "SXRT.DE", "CAC.PA": "CAC.FR", "ISF.L": "ISF.UK", "EXV1.DE": "SX7PEX.DE",
      "EXH1.DE": "SXEPEX.DE", "EXV3.DE": "SX8PEX.DE", "QDVE.DE": "QDVE.DE", "QDVG.DE": "QDVG.DE", "IUFS.L": "IUFS.UK",
      "IUES.L": "IUES.UK", "IUCD.L": "IUCD.UK", "IUCS.L": "IUCS.UK", "IUIS.L": null, "IUMS.L": "IUMS.UK",
      "IUUS.L": "IUUS.UK", "VVSM.DE": "VVSM.DE", "HEAL.L": "HEAL.UK", "BATT.L": null, "IQQH.DE": "IQQH.DE",
      "WTAI.L": "WTAI.UK", "URNU.L": "URNU.UK", "G2X.DE": "G2X.DE", "DFNS.L": "DFNS.UK", "RBOT.L": "RBOT.UK",
      "VHYL.AS": null, "TDIV.AS": "TDIV.NL", "IBTS.L": "IBTS.UK", "IBTM.L": null, "IDTL.L": "IDTL.UK",
      "IEAC.L": "IEAC.UK", "EUNH.DE": "EUNH.DE", "VAGF.DE": "VAGF.DE", "XEON.DE": "XEON.DE", "4GLD.DE": "4GLD.DE",
      "SGLN.L": null, "PHAU.L": null, "PHAG.L": null, "SSLN.L": "SSLN.UK", "CRUD.L": "CRUD.UK", "BRNT.L": null
    }
  },
  "xtb_suffix": {"": ".US", ".DE": ".DE", ".PA": ".FR", ".L": ".UK", ".AS": ".NL", ".MC": ".ES", ".MI": ".IT",
                 ".SW": ".CH", ".ST": ".SE", ".WA": ".PL"},
  "sessions": {
    "US": {"tz": "America/New_York", "open": "09:30", "close": "16:00"},
    "XETRA": {"tz": "Europe/Berlin", "open": "09:00", "close": "17:30", "city_ro": "Frankfurt"},
    "PAR": {"tz": "Europe/Paris", "open": "09:00", "close": "17:30", "city_ro": "Paris"},
    "AMS": {"tz": "Europe/Paris", "open": "09:00", "close": "17:30", "city_ro": "Amsterdam"},
    "LSE": {"tz": "Europe/London", "open": "08:00", "close": "16:30", "city_ro": "Londra"},
    "BME": {"tz": "Europe/Madrid", "open": "09:00", "close": "17:30", "city_ro": "Madrid"},
    "MIL": {"tz": "Europe/Rome", "open": "09:00", "close": "17:30", "city_ro": "Milano"},
    "SIX": {"tz": "Europe/Zurich", "open": "09:00", "close": "17:30", "city_ro": "Zürich"},
    "STO": {"tz": "Europe/Stockholm", "open": "09:00", "close": "17:30", "city_ro": "Stockholm"},
    "WSE": {"tz": "Europe/Warsaw", "open": "09:00", "close": "17:00", "city_ro": "Varșovia"}
  },
  "us_data": {"tz": "America/New_York", "time": "08:30"},
  "margin_levels": {"no_new_orders": 100, "margin_call": 80, "stop_out": 50},
  "loss_share": {"pct": 79, "as_of": "2026-12-08", "text_ro": "79% dintre conturile de retail pierd bani pe CFD-uri la XTB (cifra afișată de XTB în decembrie 2026). Sub 50% nivel de marjă, XTB îți închide automat pozițiile și nu e obligat să te anunțe."},
  "tax": {"year": 2026, "gain_short_pct": 6, "gain_long_pct": 3, "dividend_pct": 16, "cass_pct": 10,
          "cass_thresholds_lei": [24300, 48600, 97200], "deadline_ro": "25 mai"},
  "protection": {"kdpw_max_eur": 20100},
  "default_acc_ccys": ["EUR", "USD"],
  "acc_ccy_choices": ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"],
  "radar_ro": {
    "entry_cfd_only": "{name} a ajuns la prețul de intrare din plan. La XTB, crypto e doar CFD: pentru tine, la început, sari peste.",
    "entry_none_at_broker": "{name} a ajuns la prețul de intrare din plan. La XTB nu există acțiuni BVB: îl poți cumpăra doar la un broker român."
  },
  "summary_ro": "Pe scurt: pentru stilul tău (tranzacții de câteva zile până la câteva săptămâni) și costurile de azi ale XTB, levierul aproape niciodată nu merită: la contul tău, regulile aplicației ajung foarte rar la «da». Aplicația îți arată totuși, la fiecare instrument, de ce."
}
```

- [ ] **Step 4: Add the copy sections** to the same file. Every string is copied **exactly** from the spec; nothing is reworded.

  **`tips`:** the 46 entries, with shape `{severity, tier, rank, title_ro, text_ro | variants, lesson, azi_ro?, action_ro?}`. Copy them from spec §2.2–§2.13. Ids and tier/rank:

  | id | tier | rank | id | tier | rank |
  |---|---|---|---|---|---|
  | veh_real_stock | 0 | 0 | deschidere | 2 | 50 |
  | veh_real_etf | 0 | 0 | rezultate | 1 | 20 |
  | veh_real_etc | 0 | 0 | macro | 1 | 30 |
  | veh_real_etc_futures | 0 | 0 | pericol | 1 | 10 |
  | veh_etf_other_listing | 0 | 0 | valuta_subcont | 1 | 70 |
  | veh_proxy | 0 | 0 | valuta_conversie | 1 | 40 |
  | veh_inverse | 0 | 0 | fractiuni | 1 | 60 |
  | veh_context | 0 | 0 | bvb_ordine | 1 | 55 |
  | veh_forex | 0 | 0 | fara_stop | 0 | 10 |
  | veh_crypto | 0 | 0 | risc_total | 0 | 20 |
  | veh_bvb | 0 | 0 | corelatie | 0 | 30 |
  | short_detinut | 0 | 0 | ritm | 0 | 40 |
  | short_nu | 0 | 0 | deja_detinut | 0 | 50 |
  | ordin_limita | 2 | 20 | cont_vechi | 0 | 60 |
  | ordin_stop | 2 | 10 | impozit | 2 | 80 |
  | ordin_program | 2 | 30 | impozit_un_an | 0 | 70 |
  | fara_trailing | 2 | 40 | taxa_cumparare | 1 | 50 |
  | ore_extinse | 2 | 60 | poz_iesi | 0 | 10 |
  | simbol_xtb | 2 | 70 | poz_partial | 0 | 10 |
  | alerta_tinta | 0 | 0 | poz_muta_stop | 0 | 10 |
  | alerta_asteapta | 1 | 80 | poz_pune_stop | 0 | 20 |
  | | | | poz_fara_medie | 0 | 50 |
  | | | | poz_valuta | 0 | 60 |
  | | | | poz_cost_noapte | 0 | 40 |
  | | | | poz_marja | 0 | 30 |

  **Variant keys:**
  - `short_detinut`: `iesi`, `pastreaza`, `other`.
  - `alerta_tinta`: `radar`, `xstation`.
  - `rezultate`: `buy_near`, `buy_far`, `held`. Its `title_ro` is the dated form; `title_flag_ro` is „Rezultate financiare în curând”.
  - `macro`: `usd`, `other`.
  - `poz_iesi`: `real`, `cfd`, `bvb`.
  - `poz_partial`: `real_low`, `real_raised`, `cfd`, `bvb`.
  - `poz_muta_stop`: `real`, `cfd_crypto`, `cfd_stock`, `bvb`.
  - `poz_pune_stop`: `real`, `cfd`, `bvb`.

  **`azi_ro`** (spec §5.2; Azi never needs a flag-only form, because the card's chip already covers the flag):
  - `rezultate`: „Rezultate financiare {when}: ideal intri după raport”.
  - `macro`: „Anunț economic important în curând: nu intra chiar înainte”.
  - `valuta_conversie`: „Conversie ~1% dus-întors”.
  - `valuta_subcont`: „Din subcontul în {ccy}”.
  - `taxa_cumparare`: „Taxă la cumpărare: {pct}”.
  - `fractiuni`: „Fracțiune de {unit_sg}: minimul îl vezi în xStation”.
  - `deschidere`: „Nu cumpăra «la piață» înainte de {open30}”.
  - The leverage line has no tip id; it is `levier.azi_ro` „Nu încape tot: cumperi mai puțin”.

  **`action_ro`:**
  - `rezultate`: „La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~{half_qty}).”
  - `macro`: „La XTB: nu pune ordinul chiar înainte de anunț; așteaptă să treacă.”

  Example of three entries (the shape to follow):

```json
"veh_real_stock": {"severity": "info", "tier": 0, "rank": 0, "lesson": "cfd-sau-real",
  "title_ro": "Acțiunea reală, fără levier",
  "text_ro": "O cumperi cu banii tăi și o deții: nu plătești finanțare peste noapte și XTB nu ți-o poate închide automat, ca la un CFD. În xStation alege acțiunea reală (STC), nu CFD-ul cu același nume."},
"alerta_tinta": {"severity": "info", "tier": 0, "rank": 0, "lesson": "ordine", "title_ro": "Ținta 1: cum afli",
  "variants": {
    "radar": {"text_ro": "După ce adaugi poziția în «Pozițiile mele», aplicația te anunță pe Telegram când prețul ajunge la ținta 1 ({t1})."},
    "xstation": {"text_ro": "Radarul pornește după publicarea online; până atunci pune în xStation o alertă de preț la {t1} (o vezi doar în aplicația XTB)."}}},
"poz_partial": {"severity": "info", "tier": 0, "rank": 10, "lesson": "ordine", "title_ro": "La XTB: vinde jumătate",
  "variants": {
    "real_low": {"text_ro": "Întâi micșorează Sell Stop-ul la {rest} și mută-l la {entry}, apoi vinde {half}. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai."},
    "real_raised": {"text_ro": "Întâi micșorează Sell Stop-ul la {rest}, lăsat la {stop_now}, apoi vinde {half}. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai."},
    "cfd": {"text_ro": "Închizi parțial {half} din volum și muți stop-loss-ul poziției la {stop_target}."},
    "bvb": {"text_ro": "La brokerul tău, vinde {half} și mută ordinul stop pentru rest la {stop_target}."}}}
```

  **`levier`** (from spec §3.6–§3.7):

```json
"levier": {
  "titles": {"NU_E_NEVOIE": "Levier: nu ai nevoie", "NU": "Levier: nu", "POATE": "Levier: nu e exclus", "NU_E_CAZUL": "Levier: nu e cazul"},
  "poate_label_ro": "Variantă cu riscuri",
  "texts": {"nu_e_nevoie": "…", "nu_e_nevoie_nocost": "…", "poate": "…",
            "cazul": {"W": "…", "S": "…", "N": "…", "kind": "…", "bvb": "…", "fx": "…"}},
  "alt": {"default": "…", "rezultate": "…", "pericol": "…", "corelatie": "…", "nofree": "…", "risk_fits": "…",
          "crypto": "Pentru tine, la început, crypto deloc.", "vehicle": "…",
          "fewer": "Cu mai puține poziții deschise, poziția corectă ar încăpea fără levier."},
  "owner_clause": ", iar aici {clause}",
  "azi_ro": "Nu încape tot: cumperi mai puțin",
  "reasons": {"crypto": {"sentence_ro": "…"}, "vehicle.min": {"sentence_ro": "…"}, "vehicle.unknown": {"sentence_ro": "…"},
              "vehicle.policy": {"sentence_ro": "…"}, "stop": {"sentence_ro": "…"}, "risk": {"sentence_ro": "…"},
              "owner_cfd": {"sentence_ro": "…", "label_ro": "…", "cond_ro": "…"}, "...": "one key per row of spec §3.6, variant after a dot (events.unknown, vol.pericol, …)"},
  "why": {"fits_ro": "Încape în banii tăi: {V} din {free} liberi ({pct} din cont).", "fits_label_ro": "motiv",
          "reasons_title_ro": "Motive să nu folosești levier:", "checklist_title_ro": "Ce ar trebui să fie adevărat ca levierul să aibă sens",
          "met_ro": "îndeplinit", "unmet_ro": "nu"},
  "calc": {"size_ro": "…", "stop_ro": "…", "free_ro": "…", "cost_off_ro": "…", "fin_on_ro": "…", "markup_on_ro": "…",
           "margin_on_ro": "…", "gain_ro": "…", "stress_ro": "…", "footer_ro": "…", "stale_ro": "(cifre posibil vechi)", "conv_part_ro": ", conversie ~{conv}"},
  "poate_lines": ["La stop, pierderea rămâne ~{loss}, ca fără levier.", "…gap line…", "…margin line…"],
  "cfd_title_ro": "Dacă alegi totuși CFD-ul",
  "cfd_steps": ["Încearcă întâi pașii în contul demo XTB.", "…", "…", "…", "…"]
}
```

  The full list of `levier.reasons` keys:
  - `crypto`;
  - `vehicle.min` (CFD minimum known and above V), `vehicle.unknown` (minimum unknown), `vehicle.policy` (minimum ≤ V);
  - `stop`, `risk`;
  - `owner_cfd`;
  - `experience.none`, `experience.recent`, `experience.cooling`;
  - `owner_lev`;
  - `probation.none`, `probation.few`, `probation.negative`;
  - `credible`;
  - `events.earnings`, `events.unknown`, `events.macro`, `events.calendar`;
  - `vol.atr`, `vol.pericol`, `vol.unknown`, `vol.mood`;
  - `liquid`, `liquid.unknown`;
  - `portfolio.nostop`, `portfolio.over`, `portfolio.unknown`;
  - `theme`, `theme.unknown`;
  - `pace`;
  - `min_size`, `min_size.unknown`;
  - `cost`, `cost.unknown`;
  - `exposure`;
  - `margin`.

  A „(same)” cell in the spec's table is stored once: a missing `label_ro` or `cond_ro` falls back to the first key of the same id in this list (for example `experience.recent` → `experience.none`, `events.macro` → `events.earnings`, `liquid.unknown` → `liquid`).

  **`steps`:** `{"title_ro": "Dacă hotărăști să intri:", "real": {"find_stock": "…", "find_etf": "…", "find_none": "…", "find_other": "…", "buy": "…", "buy_earnings": "…", "buy_no_time": "după prima jumătate de oră de la deschidere", "stop": "…", "cancel": "…", "target": "…", "entry_alt_part": " (sau la {entry_alt}, dacă aștepți retestarea)"}}`. The strings come from spec §2.5.

  **`portfolio`:** `{"title_ro": "Portofoliul tău", "order": ["fara_stop", "risc_total", "corelatie", "ritm", "deja_detinut", "cont_vechi"], "summary_ro": "Risc total deschis: ~{total_risk} din cont", "nostop_ro": "Poziții fără stop: {n}"}`.

  **`settings_ro`:** every Setări string of spec §5.4. The keys:
  - `cont_help`, `ccy_label`, `ccy_help`, `ccy_main`, `ccy_last`;
  - `card_title`, `card_sub`, `switch_title`, `switch_help`;
  - `sheet_title`, `sheet_intro`, `sheet_checks` (5), `sheet_help`, `sheet_ok`, `sheet_cancel`;
  - `toast_on`, `toast_on_nofirst`, `seg_label`, `seg_options` (`[{"value": 1, "label": "Fără levier"}, {"value": 1.5, "label": "1:1,5"}, {"value": 2, "label": "1:2"}]`);
  - `seg_help`, `seg_disabled`, `seg_toast`.

  **`lessons`:** exactly the 14 lessons below, in this order. Each is `{id, title_ro, summary_ro, sections: [{h_ro, p_ro}], terms}`:

```json
[
 {"id": "levier", "title_ro": "Levierul, pe înțelesul tău",
  "summary_ro": "Levierul nu schimbă cât pierzi la stop; schimbă doar câți bani blochezi și adaugă costuri și riscuri.",
  "sections": [
   {"h_ro": "Ce este", "p_ro": "Levierul înseamnă o expunere mai mare decât banii tăi liberi. La XTB îl primești doar prin CFD-uri: brokerul blochează o garanție (marja), iar tu câștigi sau pierzi din mișcarea întregii poziții. Acțiunile și ETF-urile reale nu au levier."},
   {"h_ro": "Cât levier dă XTB", "p_ro": "Pentru clienții de retail, maximul e 1:30 și e fixat pe fiecare instrument: nu îl poți micșora și nici opri. Pe acțiuni e cel mult 1:5 (la multe acțiuni, garanția cerută e de 25–100%), pe indicii mari 1:20, pe crypto 1:2. Limitele vin din regulile europene: 30:1 pe valutele mari, 20:1 pe indicii mari și pe aur, 10:1 pe alte mărfuri și indici, 5:1 pe acțiuni, 2:1 pe crypto."},
   {"h_ro": "Calculul care contează", "p_ro": "Mărimea poziției vine din stop, nu din levier. Exemplu: cont de 1.000 €, risc de 1% (10 €), stop la 4% sub intrare. Cumperi de 250 €, cu sau fără levier, iar la stop pierzi 10 € în ambele cazuri. Cu levier 1:5 ai bloca doar 50 € ca garanție; restul rămâne la fel."},
   {"h_ro": "Ce adaugă levierul", "p_ro": "Finanțare în fiecare noapte, pe toată valoarea poziției. Un salt de preț mai scump pe partea care nu încăpea în banii tăi: la un salt de 20%, o poziție de 250 € pierde 50 €, iar una de 1.000 € (stop la 1%) pierde 200 €. Și închiderea automată: sub 50% nivel de marjă, XTB îți închide pozițiile, începând cu cea mai mare pierdere."},
   {"h_ro": "Ce spun cifrele", "p_ro": "La XTB, 79% dintre conturile de retail pierd bani pe CFD-uri (cifra afișată în decembrie 2026). Studiile autorităților europene au găsit 74–89%. Experiența nu a schimbat rezultatul: în Franța, dintre cei care au tranzacționat patru ani la rând, procentul celor pe pierdere a crescut de la 82% la 88%."},
   {"h_ro": "Când ar avea sens", "p_ro": "Doar ca să încapă în cont o poziție calculată corect, cu riscul tău de 1%, și doar dacă trec toate verificările aplicației: încredere ridicată, fără rezultate financiare apropiate, volatilitate mică, cost mic și cel puțin 3 luni de la prima poziție. La contul tău de azi și la costurile XTB, regulile aplicației ajung rar la «da», iar pe indici niciodată: cel mai mic CFD pe DAX valorează în jur de 1.200 €, de câteva ori mărimea potrivită."},
   {"h_ro": "Ce să nu faci", "p_ro": "Nu cere statut de client profesional ca să primești levier mai mare: levierul de 1:200 vine fără protecțiile pentru clienții de retail."}],
  "terms": ["Levier (leverage)", "CFD", "Marjă"]},
 {"id": "cfd-sau-real", "title_ro": "Acțiune reală, ETF sau CFD",
  "summary_ro": "Pentru stilul tău, alegi aproape mereu varianta reală: o deții, fără finanțare peste noapte și fără marjă.",
  "sections": [
   {"h_ro": "Acțiunea sau ETF-ul real", "p_ro": "Cumperi cu banii tăi și deții instrumentul; în xStation apare ca STC. Comisionul e 0% până la 100.000 € rulaj pe lună, nu plătești finanțare peste noapte și XTB nu îți poate închide poziția din cauza marjei. La ETF-uri plătești doar comisionul anual al fondului (TER), inclus în preț."},
   {"h_ro": "ETF și ETC", "p_ro": "Un ETF urmărește un indice, de exemplu S&P 500 sau DAX; un ETC urmărește o marfă, ca aurul. Fondurile «Acc» (cu acumulare) reinvestesc dividendele, deci nu ai dividende de declarat. ETC-urile pe petrol urmăresc contracte futures, nu prețul zilei, și pot rămâne în urmă pe termen lung."},
   {"h_ro": "CFD-ul", "p_ro": "Un CFD e un contract cu XTB: nu deții nimic, doar câștigi sau pierzi din diferența de preț. Pe acțiuni, XTB adaugă 0,30% în preț (0,15% la intrare și 0,15% la ieșire) și ia finanțare în fiecare noapte, pe toată valoarea: ~7–9% pe an pe acțiuni și indici, ~12,7% pe aur, ~15,7% pe petrol, ~35% pe crypto. CFD-urile pe valute, indici și mărfuri se închid automat după 365 de zile."},
   {"h_ro": "Ce alegi", "p_ro": "Pentru tranzacții de câteva zile sau săptămâni: acțiunea sau ETF-ul real. Pe un indice sau pe aur: ETF-ul sau ETC-ul real, nu CFD-ul. Aplicația îți arată varianta reală la fiecare instrument, în cardul «Cum se tranzacționează la XTB»."}],
  "terms": ["Acțiune", "ETF", "ETC", "CFD"]},
 {"id": "costuri", "title_ro": "Ce plătești la XTB",
  "summary_ro": "Acțiunile reale sunt ieftine la XTB; conversia valutară și CFD-urile sunt costurile care contează.",
  "sections": [
   {"h_ro": "Comisionul", "p_ro": "Acțiunile și ETF-urile reale au comision 0% până la 100.000 € rulaj pe lună (cumpărări plus vânzări). Peste această sumă, comisionul e 0,2%, cel puțin 10 €."},
   {"h_ro": "Conversia valutară", "p_ro": "Când cumperi o acțiune în altă monedă decât cea a subcontului, XTB ia 0,5% la cumpărare și încă 0,5% la vânzare. Un transfer între subconturile tale costă 0,5% o singură dată (0,8% în weekend și de sărbători)."},
   {"h_ro": "Taxe locale la cumpărare", "p_ro": "La unele burse se plătește o taxă la cumpărare: Regatul Unit 0,5% (la companiile cu sediul acolo), Franța 0,4% și Spania 0,2% (la companiile de peste 1 miliard €), Italia 0,1% (la companiile de peste 500 de milioane €)."},
   {"h_ro": "Alte costuri", "p_ro": "Custodia costă 0,02% pe an doar peste 250.000 €. Taxa de inactivitate, de cel mult 10 € pe lună, apare doar după un an fără tranzacții și 90 de zile fără depunere, și niciodată cât ai poziții deschise."},
   {"h_ro": "Cât costă un CFD: un exemplu", "p_ro": "Un CFD pe o acțiune americană de 250 €, ținut 28 de nopți: finanțare 250 € × 0,02367% × 28 ≈ 1,66 €, plus adaosul de 0,30% ≈ 0,75 €, deci ~2,41 €. Cu stop de 4% (risc de 10 €), asta înseamnă ~0,24 din riscul tău, plătite indiferent cum se termină tranzacția."},
   {"h_ro": "Unde vezi costurile", "p_ro": "În xStation, la detaliile instrumentului (ⓘ), și în tabelele XTB actualizate săptămânal. Cifrele din aplicație vin din tabelele XTB în vigoare la 7 decembrie 2026."}],
  "terms": ["Comision", "Conversie valutară", "Swap/overnight", "Spread"]},
 {"id": "short", "title_ro": "De ce nu pariezi pe scădere",
  "summary_ro": "VINDE înseamnă pentru tine: ieși sau strângi stop-ul, nu deschizi short.",
  "sections": [
   {"h_ro": "Ce e short-ul", "p_ro": "Vinzi acum ceva ce nu ai, ca să cumperi înapoi mai ieftin. La XTB, acțiunile reale nu se pot vinde în lipsă: short se face doar prin CFD."},
   {"h_ro": "De ce e riscant", "p_ro": "Prețul poate urca oricât, deci pierderea poate depăși cu mult suma plănuită și poate goli contul. În ianuarie 2021, acțiunea GameStop a ajuns în câteva săptămâni la peste 20 de ori prețul de la începutul lunii, iar cei care pariaseră pe scădere au fost forțați să cumpere scump."},
   {"h_ro": "Costuri ascunse", "p_ro": "Pe un CFD short plătești în fiecare noapte, plătești dividendul în ziua ex-dividend, iar XTB poate închide poziția dacă cel care a împrumutat acțiunile le cere înapoi. Posibilitatea de short se schimbă de la o zi la alta."},
   {"h_ro": "Ce înseamnă VINDE în aplicație", "p_ro": "Dacă o ai: ieși sau strângi stop-ul, cum îți spune «Pozițiile mele». Dacă nu o ai: aștepți. Aplicația nu propune niciodată un short."}],
  "terms": ["Short", "CFD", "Dividend"]},
 {"id": "ordine", "title_ro": "Ordinele în xStation",
  "summary_ro": "La acțiunile reale: Buy Limit la intrare, Sell Stop separat imediat după execuție, fără trailing automat.",
  "sections": [
   {"h_ro": "La piață, limită, stop", "p_ro": "Un ordin «la piață» se execută aproape întotdeauna, dar fără un preț garantat. Un ordin limită (Buy Limit, Sell Limit) se execută doar la prețul ales sau la unul mai bun, dar s-ar putea să nu se execute. Un Sell Stop devine ordin la piață când prețul atinge nivelul, deci la un salt de preț se execută mai jos."},
   {"h_ro": "La acțiunile reale, stop-ul e separat", "p_ro": "La acțiunile și ETF-urile reale nu poți atașa stop-loss sau take-profit la cumpărare. Pui separat un Sell Stop (rolul de stop-loss) și, dacă vrei, un Sell Limit (rolul de take-profit), din «Tranzacțiile mele», cu butonul +. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai: un Sell Stop pe toată cantitatea blochează un Sell Limit."},
   {"h_ro": "Ordinea la vânzare", "p_ro": "Ca să vinzi, anulează sau micșorează întâi Sell Stop-ul; altfel XTB refuză vânzarea cu mesajul «Lipsă acoperire la acțiuni». Dacă Sell Stop-ul s-a executat deja, poziția e închisă."},
   {"h_ro": "Când le poți pune", "p_ro": "Ordinele pe acțiuni se pun sau se modifică doar cu bursa deschisă sau în pre-deschidere. Un ordin fără termen rămâne activ până se execută sau îl anulezi: seara, anulează Buy Limit-ul neexecutat, pentru că planul se reface zilnic. La o deschidere cu salt, ordinele limită și stop se execută la primul preț disponibil."},
   {"h_ro": "Trailing stop", "p_ro": "La XTB nu există trailing stop pe acțiuni și ETF-uri, nici pe CFD-urile lor. Când aplicația spune MUTĂ STOP-UL, modifici tu Sell Stop-ul."},
   {"h_ro": "Rețeta aplicației", "p_ro": "1. Caută simbolul și alege acțiunea reală. 2. Când poți urmări piața, după prima jumătate de oră, pune un Buy Limit la intrarea din plan, valabil doar azi. 3. Imediat după execuție, pune un Sell Stop la stop-ul din plan, pe toată cantitatea. 4. Seara, anulează ce nu s-a executat. 5. La ținta 1, urmează «Pozițiile mele»: întâi micșorezi Sell Stop-ul, apoi vinzi jumătate."},
   {"h_ro": "La un CFD", "p_ro": "Stop-loss-ul și take-profit-ul se atașează chiar pe ordin, dar nici aici stop-ul nu e garantat: la un salt se execută la primul preț disponibil. Atenție și la acțiunile reale: un ordin «la piață» poate trece peste banii din cont, iar soldul negativ se plătește cu dobândă penalizatoare."}],
  "terms": ["Ordin la piață", "Ordin limită", "Stop-loss", "Take-profit", "Trailing stop", "Buy Limit / Sell Limit", "Sell Stop"]},
 {"id": "momentul", "title_ro": "Când intri",
  "summary_ro": "Evită prima jumătate de oră, zilele cu rezultate financiare și minutele dinaintea datelor economice mari.",
  "sections": [
   {"h_ro": "Ora României", "p_ro": "Tabelele XTB folosesc ora Poloniei; ora României e cu o oră mai târziu. Bursele europene se deschid la 10:00, ora României. Bursa americană se deschide de obicei la 16:30 și se închide la 23:00, dar în câteva săptămâni din martie și din octombrie–noiembrie, când SUA și Europa schimbă ora în zile diferite, se deschide la 15:30. Aplicația calculează ora exactă."},
   {"h_ro": "Prima jumătate de oră", "p_ro": "În primele 15 minute, mișcările de preț au fost de aproximativ 4 ori mai mari decât la prânz pe bursa americană și de 3,3 ori pe cele europene (măsurate pe ultimele ~60 de zile de bursă). Maximul sau minimul zilei s-a format în primele 30 de minute în 83% din zile în SUA. Nu cumpăra «la piață» atunci."},
   {"h_ro": "Rezultatele financiare", "p_ro": "În ziua raportului, prețul sare des peste stop. Pe 40 de acțiuni americane mari, în 2021–2026, un stop la 2 × ATR a fost sărit în 16,9% din zilele de rezultate, față de 0,10% în celelalte zile. Exemple: Meta s-a deschis cu −24% în februarie 2022, iar Netflix cu −30% în aprilie 2022."},
   {"h_ro": "Datele economice", "p_ro": "Datele americane importante, ca inflația sau locurile de muncă, apar de obicei la 15:30, ora României (14:30 în săptămânile cu ora decalată), și pot mișca brusc prețurile. Nu pune un ordin chiar înainte de anunț."},
   {"h_ro": "Seara și weekendul", "p_ro": "Vinerea, tranzacționarea CFD-urilor se oprește la 24:00, ora României, iar între 24:00 și 01:00 lichiditatea e mică. Tranzacționarea 24/5 pe acțiunile americane reale (opțională în setările XTB) are spread-uri mai mari: las-o oprită."}],
  "terms": ["Sesiune de tranzacționare", "Gap", "Pre-deschidere", "Pre-market"]},
 {"id": "valuta", "title_ro": "Subcontul în USD și conversia",
  "summary_ro": "Acțiunile americane le cumperi din subcontul în USD, ca să nu plătești 1% la fiecare tranzacție.",
  "sections": [
   {"h_ro": "De ce un subcont", "p_ro": "Dacă cumperi o acțiune americană din contul în EUR, XTB ia 0,5% la cumpărare și încă 0,5% la vânzare: ~1% dus-întors. Cu stop de 4%, asta înseamnă un sfert din suma pe care o riști."},
   {"h_ro": "Cum faci", "p_ro": "Deschizi un subcont în USD și muți bani rar, în sume mai mari și în zile lucrătoare: transferul costă 0,5% o singură dată (0,8% în weekend și de sărbători). Ții dolarii acolo între tranzacții."},
   {"h_ro": "Și cursul se mișcă", "p_ro": "Cât ții o acțiune americană, cursul EUR/USD se mișcă și el: în 2021–2026, mișcarea obișnuită în 20 de zile de bursă a fost ~1,4%, iar într-un caz din zece peste 3,2%. Asta se adună la rezultat sau se scade din el."},
   {"h_ro": "Dividendele", "p_ro": "Și dividendele în altă monedă se convertesc, tot cu 0,5%."}],
  "terms": ["Conversie valutară"]},
 {"id": "fractiuni", "title_ro": "Acțiuni fracționate",
  "summary_ro": "Cu un cont mic, mărimea corectă iese des sub o acțiune; fracțiunile te lasă să respecți regula de 1%.",
  "sections": [
   {"h_ro": "Ce sunt", "p_ro": "Poți cumpăra o parte dintr-o acțiune sau dintr-un ETF, de la 0,0001 unități, pe multe instrumente XTB. Valoarea minimă a ordinului diferă de la un instrument la altul; o vezi în xStation."},
   {"h_ro": "Ce primești", "p_ro": "Dividendele vin proporțional cu fracțiunea. Nu ai drept de vot, iar XTB rămâne proprietarul legal și e partenerul tău în contract."},
   {"h_ro": "Protecția", "p_ro": "Fracțiunile nu sunt acoperite de fondul de compensare al investitorilor până nu ajung la o unitate întreagă. Pentru sume mari ținute mult timp, acțiunile întregi sunt mai bine protejate."},
   {"h_ro": "De ce contează pentru tine", "p_ro": "Cu riscul de 1%, mărimea corectă iese des sub o acțiune, de exemplu 0,52 acțiuni. Fracțiunile îți permit să respecți regula fără să mărești riscul."}],
  "terms": ["Acțiune fracționată"]},
 {"id": "bvb", "title_ro": "Acțiunile de la București",
  "summary_ro": "XTB nu are acțiuni BVB; analiza lor rămâne utilă ca informație.",
  "sections": [
   {"h_ro": "La XTB nu sunt", "p_ro": "XTB România nu oferă acțiuni de la Bursa de Valori București. Pentru ele îți trebuie cont la un broker român."},
   {"h_ro": "Ce rămâne util", "p_ro": "Analiza aplicației pentru acțiunile BVB rămâne bună ca informație: verdictul, nivelurile și planul. Mărimea o calculează în acțiuni întregi și în lei."},
   {"h_ro": "Dacă tranzacționezi la BVB", "p_ro": "Lichiditatea e mai mică decât la bursele mari, așa că folosește ordin limită, ca să controlezi prețul. Verifică la brokerul tău comisioanele, care pot fi mai mari decât la XTB."}],
  "terms": ["Lichiditate", "Ordin limită"]},
 {"id": "crypto", "title_ro": "Crypto la XTB",
  "summary_ro": "La XTB, crypto există doar ca CFD cu levier 1:2; pentru tine, la început, crypto deloc.",
  "sections": [
   {"h_ro": "Doar CFD", "p_ro": "La XTB nu cumperi monede reale: crypto există doar ca CFD, cu levier fix 1:2. Asta înseamnă că orice poziție are levier și plătește finanțare."},
   {"h_ro": "Cât costă", "p_ro": "Finanțarea pe crypto e ~0,1% din valoare în fiecare noapte, adică ~35% pe an pentru o poziție de cumpărare. Crypto se tranzacționează aproape non-stop, așa că se plătesc toate nopțile."},
   {"h_ro": "Cât se mișcă", "p_ro": "În 2021–2026, Bitcoin a avut o volatilitate de ~51% pe an, iar Ethereum ~69%; cele mai rele zile au fost de −16% și −17,5%. Autoritatea europeană ESMA a numit crypto «o clasă de active imatură», cu riscuri mari."},
   {"h_ro": "Regula aplicației", "p_ro": "La început, crypto deloc. Aplicația îți arată analiza ca informație, dar nu-ți dă pași de cumpărare."}],
  "terms": ["CFD", "Levier (leverage)", "Volatilitate"]},
 {"id": "corelatie", "title_ro": "Poziții care se mișcă împreună",
  "summary_ro": "Pozițiile care seamănă contează ca una singură: ține riscul total sub 4–5% din cont.",
  "sections": [
   {"h_ro": "Ce e corelația", "p_ro": "Două instrumente corelate urcă și coboară în aceleași zile. Aplicația compară mișcările zilnice din ultimele 60 de zile de bursă (cel puțin 40 comune) și, de la 0,7 în sus, le consideră asemănătoare."},
   {"h_ro": "De ce contează", "p_ro": "La scăderi, corelațiile cresc de obicei: cinci poziții de 1% pe aceeași temă se pot comporta ca o singură poziție de 5%."},
   {"h_ro": "Regula", "p_ro": "Ține riscul deschis total sub 4–5% din cont și cel mult ~2% pe aceeași temă, de exemplu tehnologia americană. Dacă o idee nouă seamănă cu o poziție pe care o ai, ia jumătate din mărime sau alege altceva."}],
  "terms": ["Diversificare", "Dimensiunea poziției"]},
 {"id": "impozit", "title_ro": "Impozitul, pe scurt",
  "summary_ro": "XTB reține impozitul pe câștiguri; tu declari dividendele din străinătate și, peste un prag, CASS.",
  "sections": [
   {"h_ro": "Câștigurile", "p_ro": "Pentru tranzacțiile din 2026, XTB calculează și reține impozitul pe fiecare câștig: 6% dacă ai ținut sub un an, 3% de la un an în sus, pe acțiuni, ETF-uri și CFD-uri. Impozitul reținut îl vezi în istoricul operațiunilor cu numerar."},
   {"h_ro": "Pierderile", "p_ro": "După cum aplică XTB regulile din 2026, impozitul pe câștig e final, iar pierderile, de regulă, nu se scad din câștiguri. Verifică pentru situația ta."},
   {"h_ro": "Dividendele", "p_ro": "Dividendele din 2026 se impozitează cu 16%. Pe cele din străinătate le declari tu în Declarația unică, până la 25 mai a anului următor, cu credit pentru impozitul reținut deja. Cu formularul W-8BEN, SUA rețin 10% în loc de 30%. ETF-urile «Acc» nu plătesc dividende, deci nu ai ce declara."},
   {"h_ro": "CASS", "p_ro": "Contribuția de sănătate (10%) se datorează doar dacă veniturile din afara salariului trec de 24.300 lei pe an; pragurile pentru 2026 sunt 24.300, 48.600 și 97.200 lei. Pragurile se schimbă anual: verifică-le."},
   {"h_ro": "Documentele", "p_ro": "XTB îți dă anual o fișă de portofoliu, în lei. Aceasta e o explicație generală, nu consultanță fiscală."}],
  "terms": ["Declarația unică", "Dividend"]},
 {"id": "greseli", "title_ro": "Greșeli frecvente de începător",
  "summary_ro": "Zece greșeli pe care studiile le găsesc mereu la începători, mai ales cu levier.",
  "sections": [
   {"h_ro": "Mărime și ritm", "p_ro": "1. Mărimea aleasă după banii disponibili, nu după stop. 2. Prea multe tranzacții: cei care tranzacționează cel mai des câștigă de obicei cel mai puțin (într-un studiu american, 11,4% pe an față de 17,9% pentru piață). 3. Cumpărat în plus ca să faci medie la o pierdere, sau bani adăugați ca să salvezi o poziție."},
   {"h_ro": "Stop și evenimente", "p_ro": "4. Fără stop, iar închiderea automată a brokerului devine stop-ul tău. 5. Poziții ținute peste rezultatele financiare. 6. Finanțarea uitată la un CFD ținut săptămâni."},
   {"h_ro": "Levier și short", "p_ro": "7. Levier pe crypto sau pe acțiuni foarte volatile. 8. Short pe acțiuni care pot exploda în sus. 9. Statut de client profesional cerut pentru levier mai mare."},
   {"h_ro": "Și cea mai comună", "p_ro": "10. Credința că experiența rezolvă singură problema. Studiile arată că nu: în Franța, cei care au tranzacționat CFD-uri patru ani la rând au pierdut mai des, nu mai rar."}],
  "terms": ["Jurnal de tranzacționare", "Dimensiunea poziției"]},
 {"id": "protectie", "title_ro": "Ce te protejează (și ce nu)",
  "summary_ro": "Protecțiile acoperă falimentul brokerului și soldul negativ, nu pierderile din piață.",
  "sections": [
   {"h_ro": "Soldul negativ", "p_ro": "Ca client de retail la XTB, pe CFD-uri nu poți pierde mai mult decât ai în cont. Dar un salt de preț la închiderea automată poate goli soldul."},
   {"h_ro": "Fondul de compensare", "p_ro": "Dacă XTB ar intra în faliment, fondul polonez de compensare acoperă cel mult 20.100 € de investitor. Nu acoperă niciodată pierderile din piață."},
   {"h_ro": "Fracțiunile", "p_ro": "Fracțiunile de acțiuni nu sunt acoperite până nu ajung la o unitate întreagă."},
   {"h_ro": "Marja", "p_ro": "Avertismentul de marjă (sub 80%) e doar un mesaj, iar notificările prin SMS sau e-mail sunt opționale. Sub 50%, XTB închide singur pozițiile, fără să fie obligat să te anunțe: urmărești tu contul."}],
  "terms": ["Marjă", "CFD"]}
]
```

- [ ] **Step 5: Glossary and `ui.json` text edits.** The glossary stays sorted in Romanian order (`ro_key`); no keys change.
  - **Rename** `Levier` → `Levier (leverage)`; same definition.
  - **`Stop-loss`:** „Ordin care închide automat poziția dacă prețul ajunge la un nivel ales, ca să limiteze pierderea. La acțiunile reale, XTB îl cere ca ordin Sell Stop separat, pus imediat după cumpărare; nu-l muta mai jos.”
  - **`Trailing stop`:** append „La XTB nu există pe acțiuni și ETF-uri (nici pe CFD-urile lor).”
  - **`Swap/overnight`:** „Costul zilnic (rar, un câștig) pentru ținerea peste noapte a unui CFD, pe toată valoarea poziției, chiar și fără levier. La acțiunile și ETF-urile reale nu există swap.”
  - **New terms:**
    - `Buy Limit / Sell Limit`, after `Bull / bear`: „Ordine limită în xStation: Buy Limit cumpără doar la prețul ales sau mai jos, Sell Limit vinde doar la prețul ales sau mai sus. Prețul e controlat, dar ordinul poate să nu se execute.”
    - `Pre-deschidere`, before `Pre-market`: „Intervalul scurt dinaintea deschiderii bursei, în care se pot pune ordine; prețurile de atunci pot fi înșelătoare.”
    - `Sell Stop`, after `Scalping`: „Ordin în xStation care vinde automat când prețul coboară la nivelul ales. La acțiunile reale ține locul stop-loss-ului; la un salt de preț se execută mai jos.”
    - `xStation`, last: „Platforma de tranzacționare a XTB, pe web și pe telefon. Acolo pui ordinele: aplicația TRADER nu trimite ordine.”
  - **`ui.json` `onboarding[5]`:** „În XTB, imediat după ce cumpărarea s-a executat, pune un Sell Stop pe toată cantitatea, la stop-ul din plan.”

- [ ] **Step 6: Run** `.venv/Scripts/python.exe -m pytest engine/tests/test_knowledge.py -q`. Expected: all pass; the m3-t6 cross-checks are skipped.

- [ ] **Step 7: Commit.** `feat(kb): execution tips knowledge base, 14 lessons, glossary and onboarding fixes`

---

### Task E2: Owner state — optional settings, the position vehicle, three validators, the per-key merge

**Depends on:** nothing.
- **T12 / T13:** none.
- **M2 T9:** none.
- **Deploy:** together with E8 (the only UI that writes these keys) in one `wrangler pages deploy web`.

**Files:**
- Create: `engine/tests/fixtures/owner_state_cases.json`
- Modify:
  - `functions-lib/auth.js`, `functions-lib/auth.test.mjs`, `functions-lib/routes.test.mjs`;
  - `web/lib/statecheck.js`, `web/tests/statecheck.test.mjs`;
  - `engine/trader/serve.py`, `engine/tests/test_serve.py`;
  - `web/lib/store.js`, `web/tests/store.test.mjs`;
  - `docs/superpowers/specs/2026-12-07-data-schema.md`;
  - `web/views/setari.js` (the „Cont” help text only).

**Interfaces:**

```js
// functions-lib/auth.js (module-private helpers + the existing export)
const SETTING_CCYS = ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"];
function isIsoDate(x)            // /^\d{4}-\d{2}-\d{2}$/ and a real calendar date (Date.UTC round-trip)
function settingsError(s)        // → Romanian message | null; only checks keys that are present
// validateState(obj): after `isPlainObject(obj.settings)`: `const se = settingsError(obj.settings); if (se) return se;`
// positionError(p): + `if (Object.hasOwn(p, "vehicle") && p.vehicle !== "real" && p.vehicle !== "cfd") return "vehicle trebuie să fie real sau cfd";`

// web/lib/statecheck.js
export const SETTING_CCYS;
export function settingProblem(key, value)   // key ∈ {cfd_ok, max_lev, acc_ccys, first_trade, cfd_ok_at} → owner message | null; other keys → null
export function settingsProblem(s)           // first problem among the present keys, or null
// stateProblem(doc): after the settings-object check: `const sp = settingsProblem(doc.settings); if (sp) return sp;`
// positionProblem(p): + vehicle check → `${name}: tipul poziției trebuie să fie real sau CFD`
```

```python
# engine/trader/serve.py
_SETTING_CCYS = ("EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK")
def _is_iso_date(x) -> bool       # str, regex ^\d{4}-\d{2}-\d{2}$, date.fromisoformat succeeds
def _settings_problem(s) -> str | None
# cfd_ok: isinstance(v, bool); max_lev: _finite(v) and v in (1, 1.5, 2) (bool rejected by _finite);
# acc_ccys: list, 1–8 items, all str in _SETTING_CCYS, no duplicates; first_trade/cfd_ok_at: _is_iso_date
# _state_problem: after the settings dict check. _position_problem: "vehicle" present → must be "real" or "cfd".
```

**Owner-facing messages** (statecheck):
- `cfd_ok` → „Setări: alegerea pentru CFD-uri nu e validă”
- `max_lev` → „Setări: levierul maxim trebuie să fie 1, 1,5 sau 2”
- `acc_ccys` → „Setări: lista de subconturi nu e validă”
- dates → „Setări: data nu e validă”

The server messages are those of spec §4.4.

**`web/lib/store.js` changes**
- `normalize(doc, prev)`, for `k` of `["cfd_ok", "max_lev", "acc_ccys", "first_trade", "cfd_ok_at"]`:
  - absent in `doc.settings` → absent in the output (never copied from `prev`);
  - `acc_ccys` arrays are first filtered to `SETTING_CCYS` and deduplicated, keeping the order;
  - when `settingProblem(k, v) === null`, the value is kept;
  - otherwise `prev.settings[k]` is kept if it is valid;
  - otherwise the key is deleted. Both fallbacks `console.warn`.
- `merge(local, remote, d)` → `merge(local, remote, d, base)`. Here `base = meta.base_doc` (null when `meta.all`).
  - When `d.settings` and `base` is not null, `settings = mergeSettings(local.settings, remote.settings, base.settings)`.
  - Otherwise today's rule applies.
  - `mergeSettings`: for each key in the union of the three objects:
    - `here = stable(local[k]) !== stable(base[k])`;
    - `there = stable(remote[k]) !== stable(base[k])`;
    - the value is `here ? local[k] : remote[k]`; `undefined` deletes the key.
    - `account` and `currency` are one unit: when either changed here, both take `local`'s values, otherwise both take `remote`'s (never one device's amount with the other device's currency).
  - Safety, when `here && there`:
    - `cfd_ok` = `local === true && remote === true`;
    - `max_lev` = `Math.min(local ?? 1, remote ?? 1)`;
    - `cfd_ok_at` = the later string.
  - After the per-key pass, `cfd_ok_at` is deleted whenever the merged `cfd_ok` is not true, whichever side changed it.
  - `mergeOnto` passes `meta.base_doc`.

**Data-schema doc (owner state)**
- Add the five optional settings keys and `positions[].vehicle` (types, defaults, "absent = default").
- Replace the merge bullet „settings local.” with „settings: per key (account and currency together); local wins only for keys changed here; for cfd_ok/max_lev/cfd_ok_at the safer value wins when both changed”.
- Add: „settings.account is the total value of the XTB account: cash plus real positions at their current value.”

**`web/views/setari.js`:** the „Cont” help text (`st-acc-help`) becomes „Valoarea totală a contului tău XTB: banii plus acțiunile și ETF-urile reale, la prețul de acum.”

- [ ] **Step 1: Write `engine/tests/fixtures/owner_state_cases.json`:**

```json
{
  "settings_valid": [
    {}, {"cfd_ok": false},
    {"cfd_ok": true, "max_lev": 1.5, "acc_ccys": ["EUR", "USD"], "first_trade": "2026-08-01", "cfd_ok_at": "2026-11-20"},
    {"max_lev": 1}, {"max_lev": 1.0}, {"max_lev": 1.5}, {"max_lev": 2},
    {"acc_ccys": ["RON"]}, {"acc_ccys": ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"]},
    {"anything": [1, 2], "cfd_ok": true}
  ],
  "settings_invalid": [
    {"settings": {"cfd_ok": "true"}, "key": "cfd_ok"}, {"settings": {"cfd_ok": 1}, "key": "cfd_ok"},
    {"settings": {"cfd_ok": null}, "key": "cfd_ok"},
    {"settings": {"max_lev": 0}, "key": "max_lev"}, {"settings": {"max_lev": 1.25}, "key": "max_lev"},
    {"settings": {"max_lev": 3}, "key": "max_lev"}, {"settings": {"max_lev": 5}, "key": "max_lev"},
    {"settings": {"max_lev": "2"}, "key": "max_lev"}, {"settings": {"max_lev": true}, "key": "max_lev"},
    {"settings": {"max_lev": null}, "key": "max_lev"},
    {"settings": {"acc_ccys": []}, "key": "acc_ccys"}, {"settings": {"acc_ccys": ["EUR", "EUR"]}, "key": "acc_ccys"},
    {"settings": {"acc_ccys": ["eur"]}, "key": "acc_ccys"}, {"settings": {"acc_ccys": ["BTC"]}, "key": "acc_ccys"},
    {"settings": {"acc_ccys": "EUR"}, "key": "acc_ccys"}, {"settings": {"acc_ccys": [1]}, "key": "acc_ccys"},
    {"settings": {"acc_ccys": ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK", "EUR"]}, "key": "acc_ccys"},
    {"settings": {"first_trade": "2026-13-01"}, "key": "first_trade"}, {"settings": {"first_trade": "08/01/2026"}, "key": "first_trade"},
    {"settings": {"first_trade": 20260801}, "key": "first_trade"},
    {"settings": {"cfd_ok_at": ""}, "key": "cfd_ok_at"}, {"settings": {"cfd_ok_at": null}, "key": "cfd_ok_at"}
  ],
  "vehicle_valid": ["real", "cfd"],
  "vehicle_invalid": ["CFD", "", null, 1, true]
}
```

- [ ] **Step 2: Write the failing tests.**
  - **`functions-lib/auth.test.mjs`:** load the fixture with `JSON.parse(readFileSync(new URL("../engine/tests/fixtures/owner_state_cases.json", import.meta.url)))`.
    - For each valid case, `validateState({v: 1, settings, positions: [], stars: []}) === null`.
    - For each invalid case, the message is non-null and contains `settings.<key>`.
    - Position vehicle: valid → null; invalid → contains „vehicle”.
  - **`functions-lib/routes.test.mjs`:** one PUT `/api/state` with `settings: {max_lev: 3}` → status 400, and the body's `error` contains „max_lev”.
  - **`web/tests/statecheck.test.mjs`:**
    - every invalid case → `stateProblem(doc)` non-null;
    - `settingProblem("max_lev", 1.5) === null`;
    - `settingProblem("max_lev", true)` === „Setări: levierul maxim trebuie să fie 1, 1,5 sau 2”;
    - `settingProblem("note", 5) === null`;
    - every valid case → `stateProblem(doc) === null`;
    - `positionProblem({...P, vehicle: "CFD"})` contains „tipul poziției”.
  - **`engine/tests/test_serve.py`:** extend `GOOD_DOCS` with each valid settings object, and `BAD_DOCS` with each invalid one, plus a position with `"vehicle": "CFD"`. Load them from the fixture with stable test ids.
  - **`web/tests/store.test.mjs`**, using the existing `fresh()`, `memoryStorage()`, `scriptedServer()`, `conflict()` and `T1`–`T4` helpers:
    1. `normalize(null)` deep-equals `defaultState()`.
    2. `normalize({settings: {max_lev: 3}}, {settings: {max_lev: 1.5}}).settings.max_lev === 1.5`.
    3. `"max_lev" in normalize({settings: {max_lev: 3}}).settings === false`.
    4. `normalize({settings: {acc_ccys: ["USD", "usd", "USD", "EUR"]}}).settings.acc_ccys` deep-equals `["USD", "EUR"]`.
    5. `"cfd_ok" in normalize({v: 1, settings: {account: 1000}, positions: [], stars: []}, {settings: {cfd_ok: true}}).settings === false`.
    6. **A stale phone does not bring CFDs back.**
       - Server v1 has `settings {account: 1000, cfd_ok: true, max_lev: 2}`.
       - The device loads it, then updates `risk_pct` to 0.5.
       - The PUT gets `conflict(v2)`, where v2 (T2) has `settings {account: 1000, cfd_ok: false}`.
       - The retry body has `cfd_ok === false`, no `max_lev` key, and `risk_pct === 0.5`.
    7. **Both sides changed `cfd_ok` → false.**
       - Server v1 has `settings {account: 1000}`.
       - The device sets `cfd_ok: true, cfd_ok_at: "2026-12-08"`.
       - The conflict brings v2 with `cfd_ok: false`.
       - The retry body has `cfd_ok === false` and no `cfd_ok_at`.
    8. **Both sides changed `max_lev` → the lower.** Base 1.5, local 2, remote 1 → 1.
    9. The existing test "PUT sends X-Base-Updated-At; a 409 merges onto the server doc and retries once" passes unchanged.
    10. **Account and currency merge together.** Base `{account: 5000, currency: "RON"}`, the device sets `account: 5500`, the conflict brings `{account: 1000, currency: "EUR"}` → the retry sends `{account: 5500, currency: "RON"}`; the same on `load()` after offline edits.

- [ ] **Step 3: Run** both suites. Expected: the new tests fail.

- [ ] **Step 4: Implement** the interfaces above, the data-schema text and the Setări help text.

- [ ] **Step 5: Run.**
  - `node --test "web/tests/*.test.mjs" "functions-lib/*.test.mjs"` → all pass.
  - `.venv/Scripts/python.exe -m pytest engine/tests/test_serve.py -q` → all pass, including the existing `"extra keys inside a position and settings"` and `"v written as 1.0"` cases.

- [ ] **Step 6: Commit.** `feat(state): optional CFD and sub-account settings, position vehicle, three-mirror validation and per-key settings merge`

---

### Task E3: `tips.js` foundation — settings, inputs, vehicle, prices, times, free cash, recommended size

**Depends on:** E1 (the kb file for the parity tests).
- **T12:** none (it uses the fixture contract).
- **T13:** none; it reads `top.ap/ed/ek` and `inst.earnings_*` when present, else null.
- **M2 T9:** E7 will use `sizeLineData`, which brings T9's Azi sizing forward.

**Files:**
- Create:
  - `web/lib/tips.js`
  - `web/tests/tips.test.mjs`
  - `web/tests/fixtures/tips_cases.json`
- Modify:
  - `web/lib/kb.js`: add `export const execution = () => load("execution", {});`
  - `web/sw.js`: add `"/lib/tips.js"` to `SHELL`, after `"/lib/store.js"`.

**Interfaces** (pure; imports only `./sizing.js`, `./format.js`, `./claude.js`):

```js
export const TIP_IDS = [/* the 46 ids of E1 Step 4, in that table's order */];
export const DEFAULT_KB = { thresholds: {...}, hold: {...}, financing: {...}, costs: {...}, stock_cfd: {...}, loss_share: {...} };
// identical to the same sections of execution.json; DEFAULT_KB may omit the Romanian `text_ro` of loss_share
export function kbOf(kb)                                 // deep merge: loaded kb sections win; missing sections from DEFAULT_KB
export function execSettings(settings)                   // {cfd_ok, max_lev, max_lev_eff, acc_ccys, heldCcys: Set, first_trade, cfd_ok_at}
export function fromInst(inst)                           // → Input (below)
export function fromTop(top, row)                        // → Input
export function priceText(x, cls, cur)                   // the instrument page's style; "—" for non-finite
export function segments(text)                           // → [{text} | {text, lang: "en"}]
export function localTime(exchangeOrZone, hhmm, nowMs, kb) // a kb.sessions key or an IANA zone (US data: kb.us_data.tz) → "HH:MM" Europe/Bucharest
export function marketTimes(exchange, nowMs, kb)         // {open, open30, close, us_data} | null when the exchange is not in kb.sessions
export function xtbSymbol(symbol, cls, kb)               // string | null (spec §3.10)
export function vehicle(input, ctx, kb)                  // {kind, listed, tip_id, xtb_symbol, proxies: [{yahoo, xtb, kind, note_ro, v, cur}]}
export function freeCash(ctx, kb)                        // {real_open, cfd_margin, free, missing: [symbol]}
export function heldRisk(ctx, kb)                        // {open_risk_acc | null, no_stop: [symbol], entries7, by_symbol: {sym: risk_acc|null}}
export function correlation(barsA, barsB, opts)          // opts {days = 60, minOverlap = 40} → number | null
export function recommendedSize(input, ctx, kb)          // → Size | null
export function firstTradeUpdate(settings, positions)    // → "YYYY-MM-DD" | null
```

**Input:**

```
{ symbol, name, cls, cur, exchange, tradable, liquid (bool|null), last, atr, atr_pct (num|null),
  verdict ("CUMPĂRĂ"|"AȘTEAPTĂ"|"VINDE"|"FĂRĂ ANALIZĂ"), confidence ("ridicată"|"medie"|"scăzută"|""),
  plan: {entry, entry_alt, stop, t1, t2, rr1} | null, flags: [codes], flag_texts: {code: text_ro},
  earnings: {date: "YYYY-MM-DD"|null, checked: bool}, zones: [], bars: {t:[], c:[]} | null, sell_note: string|null }
```

**`ctx`:** `{settings, calc?: {account, risk}, positions, latest, live?, scorecard?, heldInsts?: Map<symbol, inst | null | undefined>, starred?, now}` (spec §4.3). The account and risk come from `ctx.calc` when present, else from `settings`.

**Size:**

```
{ verb: "buy"|"theoretical", reason: null|"crypto"|"bvb", ideal_qty, V, loss, pct_acc, stop_pct, risk_acc,
  qty, value, rec_loss, half: null|"rezultate"|"pericol"|"corelatie", limited_by: "ideal"|"cash"|"half",
  fit_qty, fit_value, fit_loss, half_qty, free, step, value_inst, ed }
```

`recommendedSize()` returns `null` for context, proxy, inverse and forex kinds, and when the plan or FX is missing. The formulas are those of spec §3.4.

**Rules**
- `fromTop`:
  - `top.v` B, W, S, N → the verdict names; `top.cf` R, M, S, "" → the confidence words;
  - `exchange` and `liquid` come from `row.x/lq`;
  - `tradable = (top.tr ?? row?.tr) !== false`;
  - `earnings = {date: top.ed ?? null, checked: top.ek === true}`.
- `fromInst`:
  - `atr_pct = atr / last × 100` when both are finite and > 0;
  - `flags` = the codes of `advice.risk_flags`;
  - `earnings = {date: inst.earnings_date ?? null, checked: inst.earnings_checked === true}`.
- `xtbSymbol`:
  - ETF: `kb.xtb_symbols.map[symbol]` (`undefined` → null);
  - stocks: the base plus `kb.xtb_suffix[yahooSuffix]` when the suffix is mapped and the base has no `-`; else null.
- `vehicle`: exactly spec §3.10.
  - `proxies` get `v` and `cur` from `latest.instruments`.
  - Proxy order: (1) currency == the index currency and in `heldCcys`; (2) currency in `heldCcys`; (3) the kb order. The sort is stable.
- `localTime`:
  - find the UTC instant at which the zone shows today's Bucharest date at `hhmm`, iterating twice with `Intl.DateTimeFormat` `formatToParts`;
  - format it in Europe/Bucharest `HH:MM`;
  - `open30` = open + 30 minutes.
- Free cash and risk:
  - CFD positions: class crypto, or `p.vehicle === "cfd"`, at 50% of the value;
  - position value = `qty × (row.l ?? entry)`, converted with `latest.fx`;
  - an unconvertible position is listed in `missing`;
  - `entries7` counts positions whose `date` is ≥ today − 6 days (Bucharest).
- `firstTradeUpdate`: the minimum valid `date` among the positions. Return it when `settings.first_trade` is absent or later; else null.

- [ ] **Step 1: Write `web/tests/fixtures/tips_cases.json`.** Shape: `{"now": "2026-12-08T09:00:00Z", "fx": {...}, "settings0": {...}, "cases": {id: {input, settings?, ctx?, kb_patch?, expect}}}`.
  - `fx` = `{"EUR": 1, "USD": 1.087, "GBP": 0.86, "CHF": 0.94, "SEK": 11.3, "PLN": 4.25, "RON": 5.347, "NOK": 11.6}`.
  - `settings0` = `{"account": 1000, "currency": "EUR", "risk_pct": 1, "acc_ccys": ["EUR", "USD"]}`.
  - The cases are those of spec §3.9: ex1, ex2, ex3, ex4, ex5a, ex5b, ex6, ex6b, ex7, ex8, ex9, ex10, ex10b, ex11, ex12_15, ex12_2, ex12_5.
  - The held position for ex6, ex10, ex10b, ex11 and ex12 is `{"id": "p1", "symbol": "VWCE.DE", "entry": 150, "qty": 4, "stop": 147.5, "date": "2026-11-20"}`, with the `latest.instruments` row `{"s": "VWCE.DE", "c": "etf", "cur": "EUR", "l": 150, "v": "W"}`.
  - The opted-in settings (`settingsOpt`) = `settings0` + `{"cfd_ok": true, "max_lev": 1.5, "first_trade": "2026-08-01", "cfd_ok_at": "2026-11-20"}`.
  - In the same cases, `ctx.heldBars` is `"uncorrelated"` (below), so the `theme` gate can pass.
  - `live` for ex6, ex10, ex10b, ex11 and ex12 = `{"updated_at": "2026-12-08T08:45:00Z", "meta": {"calendar_ok_at": "2026-12-08T06:00:00Z"}, "calendar": [], "earnings": []}`.
  - Write two cases in full, for example:

```json
"ex1": {
  "input": {"symbol": "NVDA", "name": "Nvidia", "cls": "stock_us", "cur": "USD", "exchange": "US", "tradable": true, "liquid": true,
            "last": 138.0, "atr": 4.03904, "verdict": "CUMPĂRĂ", "confidence": "ridicată",
            "plan": {"entry": 138.0, "entry_alt": null, "stop": 129.922, "t1": 151.733, "t2": 166.273, "rr1": 1.7},
            "flags": [], "earnings": {"date": "2027-01-17", "checked": true}},
  "expect": {"answer": "NU_E_NEVOIE", "V": 170.12, "pct_acc": 17.01, "loss": 9.96, "qty": 1.34, "cost_max": 1.72,
             "fin_exp": 0.56, "fin_max": 1.13, "markup": 0.51, "conv": 0.08, "gain_t1": 16.93, "gap": 10, "gap_loss": 17.01}},
"ex10": {
  "input": {"symbol": "SIE.DE", "name": "Siemens", "cls": "stock_eu", "cur": "EUR", "exchange": "XETRA", "tradable": true, "liquid": true,
            "last": 266.0, "atr": 3.99, "verdict": "CUMPĂRĂ", "confidence": "ridicată",
            "plan": {"entry": 266.0, "entry_alt": null, "stop": 260.015, "t1": 276.1745, "t2": 283.955, "rr1": 1.7},
            "flags": [], "earnings": {"date": "2027-02-06", "checked": true}},
  "settings": "settingsOpt",
  "ctx": {"positions": ["p1"], "live": "live", "scorecard": {"trades": 34, "avg_r": 0.12, "by_class": {"stock_eu": {"n": 34, "win_rate": 0.45, "avg_r": 0.12}}},
          "heldBars": "uncorrelated"},
  "expect": {"answer": "NU", "primary": "cost", "failing": ["cost", "margin"], "V": 444.22, "qty": 1.5, "value": 399.0,
             "rec_loss": 8.98, "cost_max": 3.73, "thr": 0.04, "margin_min": 222.11, "exposure": 1.0442}}
```

  - `"heldBars": "uncorrelated"` means: the test builds the candidate's and VWCE.DE's bars with `barsFrom()` (Step 2) from the alternating patterns A and B. Their correlation is exactly 0.

- [ ] **Step 2: Write the failing tests** (`web/tests/tips.test.mjs`).
  - Load the fixture and the kb, and define helpers:
    - `const kb = JSON.parse(readFileSync(new URL("../../engine/trader/knowledge/execution.json", import.meta.url)))`;
    - `const NOW = Date.parse("2026-12-08T09:00:00Z")`;
    - `barsFrom(returns, t0 = 1764547200)` → `{t: [t0 + i·86400], c: 100·exp(cumsum)}`, with a 100 at the start;
    - pattern A = `[+0.01, −0.01]` repeated, B = `[+0.01, +0.01, −0.01, −0.01]` repeated, 60 returns each.
  - **Parity:**
    - `TIP_IDS` deep-equals `Object.keys(kb.tips)`;
    - for each section in `DEFAULT_KB`, the numeric content equals `kb[section]` (ignore `loss_share.text_ro`).
  - **`execSettings`:**
    - `({currency: "EUR"})` → `cfd_ok` false, `max_lev` 1, `max_lev_eff` 1, `acc_ccys` `["EUR","USD"]`, `heldCcys` {EUR, USD};
    - `({currency: "RON", acc_ccys: ["USD"], cfd_ok: true, max_lev: 2})` → `heldCcys` {USD, RON}, `max_lev_eff` 2;
    - `({cfd_ok: false, max_lev: 2})` → `max_lev_eff` 1.
  - **`fromTop`:**
    - `{s: "NVDA", n: "Nvidia", c: "stock_us", cur: "USD", v: "B", cf: "R", l: 138, rr: 1.7, plan: {e: 138, ea: null, s: 129.922, t1: 151.733, t2: 166.273}, flags: ["earnings"], ap: 2.93, ed: "2026-12-13", ek: true}` with the row `{s: "NVDA", x: "US", tr: true, lq: true}` gives:
      - `verdict` „CUMPĂRĂ”, `confidence` „ridicată”, `exchange` „US”;
      - `plan.stop` 129.922;
      - `atr_pct` 2.93;
      - `earnings` `{date: "2026-12-13", checked: true}`.
    - Without `ap`, `ed` or `ek` → `atr_pct` null and `earnings` `{date: null, checked: false}`.
  - **`fromInst`** of the case-ex1 input wrapped as an inst JSON → `atr_pct` ≈ 2.927 (±0.001).
  - **`priceText`:**
    - `(138, "stock_us", "USD")` „$138,00”;
    - `(36.5, "stock_ro", "RON")` „36,50 lei”;
    - `(2650, "stock_eu", "GBp")` „2.650,00 GBp”;
    - `(372, "stock_eu", "EUR")` „372,00 €”;
    - `(1.087, "forex", "USD")` „1,0870”;
    - `(7297, "index", "USD")` „7.297,00”.
  - **`segments`:** „Pune un Buy Limit la $138,00, apoi mută Sell Stop-ul.” → `[{text: "Pune un "}, {text: "Buy Limit", lang: "en"}, {text: " la $138,00, apoi mută "}, {text: "Sell Stop", lang: "en"}, {text: "-ul."}]`.
  - **`localTime`/`marketTimes`** (`now` set to 09:00 UTC on the date):
    - US 2026-12-08 → `{open: "16:30", open30: "17:00", close: "23:00", us_data: "15:30"}`;
    - US 2027-03-16 → `{open: "15:30", open30: "16:00", close: "22:00", us_data: "14:30"}`;
    - US 2026-10-28 → open „15:30”; US 2027-11-02 → open „15:30”;
    - XETRA 2026-12-08 → `{open: "10:00", open30: "10:30", close: "18:30"}`;
    - LSE → open „10:00”;
    - `marketTimes("BVB")` → null.
  - **`xtbSymbol`:**
    - NVDA „NVDA.US”; SAP.DE „SAP.DE”; SHEL.L „SHEL.UK”; MC.PA „MC.FR”; NESN.SW „NESN.CH”;
    - BRK-B (stock_us) null;
    - VWCE.DE „VWCE.DE”; EXS1.DE „DAXEX.DE”; IWDA.AS null.
  - **`vehicle`:**
    - NVDA → kind „real”, `tip_id` „veh_real_stock”;
    - VWCE.DE → „veh_real_etf”;
    - IWDA.AS → „veh_etf_other_listing”, `listed` false;
    - 4GLD.DE → „veh_real_etc”; CRUD.L → „veh_real_etc_futures”;
    - ETH-USD with `cfd_ok` true → kind „cfd_only”, „veh_crypto”;
    - TLV.RO → „none_at_broker”;
    - ^TNX → „inverse”; EURUSD=X → „forex”; ^VIX → „context”;
    - BZ=F → proxy CRUD.L with `note_ro` „petrol WTI, nu Brent”.
    - **Proxy order for ^GSPC**, with `latest.instruments` CSPX.L (USD, v W), SXR8.DE (EUR, v B), VUAA.DE (EUR), VUSA.L (GBP):
      - `acc_ccys` [EUR, USD] → `[CSPX.L, SXR8.DE, VUAA.DE, VUSA.L]`;
      - `acc_ccys` [EUR] → `[SXR8.DE, VUAA.DE, CSPX.L, VUSA.L]`;
      - `proxies[0].v === "W"`.
  - **`freeCash`:**
    - p1 → `real_open` 600, `free` 400;
    - plus `{symbol: "NVDA", entry: 138, qty: 2, stop: 130, date: "2026-12-01", vehicle: "cfd"}` with the row `l` 138 USD → `cfd_margin` 126.95 (±0.01), `free` 273.05;
    - a position whose currency has no FX → listed in `missing`.
  - **`heldRisk`:**
    - p1 → `open_risk_acc` 10, `entries7` 0;
    - plus a position with `stop: null` → `open_risk_acc` null, `no_stop` `["X"]`;
    - three positions dated 2026-12-03, -05, -07 → `entries7` 3.
  - **`correlation`:**
    - identical bars → 1 (±1e-9);
    - `c` vs `1/c` → −1;
    - A vs B → 0 (±1e-9);
    - 30 common returns → null;
    - A on 7-day bars against stock bars on weekdays only: aligned on common `t`, not null, with ≥ 40 common returns.
  - **`recommendedSize`:**
    - ex1 → `{verb: "buy", ideal_qty: 1.34, qty: 1.34, value: 170.12, rec_loss: 9.96, limited_by: "ideal", half: null, fit_qty: 7.87}`;
    - ex6 → `ideal_qty` 2.77, `fit_qty` 2, `half_qty` 1.38, `qty` 1.38, `half` „rezultate”, `limited_by` „half”, `value` 276.00, `rec_loss` 4.97;
    - ex10 → `qty` 1.5, `limited_by` „cash”, `value` 399.00, `rec_loss` 8.98;
    - ex1 with mood PERICOL (`latest.mood.level`) → `qty` 0.67, `half` „pericol”;
    - ETH (case ex2) → `verb` „theoretical”, `reason` „crypto”, `qty` 0.0667, `value` 90.14;
    - TLV.RO (case ex3) → `verb` „theoretical”, `reason` „bvb”, `qty` 33;
    - ^GSPC (case ex4) → null.
    - **FX fee and tax in `fit_qty`:** SHEL.L, GBp, entry 2650, stop 2493.9538, with positions worth 900 € → `fit_qty` 3.21. Without the fee and tax it would be 3.24.
  - **`firstTradeUpdate`:**
    - `({}, [{date: "2026-11-20"}, {date: "2026-10-01"}])` → „2026-10-01”;
    - `({first_trade: "2026-09-01"}, same)` → null;
    - `({first_trade: "2026-11-01"}, [{date: "2026-10-01"}])` → „2026-10-01”;
    - `({}, [{date: "x"}])` → null.

- [ ] **Step 3: Run** `node --test web/tests/tips.test.mjs`. Expected: fail (no module).

- [ ] **Step 4: Implement** `web/lib/tips.js` for these functions, `kb.js` `execution()`, and the `sw.js` SHELL entry.

- [ ] **Step 5: Run** `node --test "web/tests/*.test.mjs"`. Expected: pass, including `sw.test.mjs`.

- [ ] **Step 6: Commit.** `feat(web): tips.js foundation (vehicle, XTB symbols, session times, free cash, one recommended size)`

---

### Task E4: The leverage decision (`leverageAdvice`)

**Depends on:** E3.
- **T12:** uses its outputs only.
- **T13:** without `earnings_*` and `ap`, the relevant gates fail closed (tested).
- **M2 T9:** none.
- **E12:** adds the real scorecard source; until then `ctx.scorecard` is absent and `probation` fails closed.

**Files:**
- Modify: `web/lib/tips.js`, `web/tests/tips.test.mjs`, `web/tests/fixtures/tips_cases.json` (the `expect` blocks of every case).

**Interface:**

```js
export function leverageAdvice(input, ctx, kb)
// → { answer, primary, clause, failing, visible, tone, title_ro, text_ro, first_ro, why, checklist, calc_ro, cfd_ro, numbers }
```

The shape is spec §3.5. The precedence, gates, copy and visibility are spec §3.2, §3.5, §3.6 and §3.7, read from `kb.levier`. The numbers use spec §3.4.

**Fixed rules**
- `visible` is false for NU_E_CAZUL, except primary `fx`, and for primary `crypto`.
- `tone`:
  - „info” for NU_E_NEVOIE, for the owner gates, for `risk`, for `vehicle` and for NU_E_CAZUL;
  - „warn” for `stop`, `crypto` and every trade, portfolio or CFD gate;
  - „strong” for POATE.
- With `cfd_ok` false:
  - `why.rows` = `owner_cfd` + the failing gates among `credible, events, vol, liquid, portfolio, theme, pace, cost`;
  - the clause is chosen from the same list;
  - `checklist` is null.
- With `cfd_ok` true: `why.rows` lists all failing gates, and `checklist` has 15 rows `{id, ok, cond_ro}`.
- `calc_ro` exists only for the `real` kind with CUMPĂRĂ:
  - with `cfd_ok` false, no margin line;
  - with `cfd_ok` true, add the financing, markup and margin lines.
- `cfd_ro` exists only for POATE.
- **Threshold:** `thr = min(kb.thresholds.cost_max_r, scorecard.by_class[cls].avg_r / 3)` when that `avg_r > 0`, else `cost_max_r`.
- **Calendar:** fresh when `live.meta.calendar_ok_at` is < 36 h old.
- **Mood:** `live.mood.level` when `live.mood.t` (or `live.updated_at`) is newer than `latest.generated_at`; else `latest.mood.level`.

- [ ] **Step 1: Write the failing tests.**
  - **The examples** (each `expect` from spec §3.9, tolerance 0,01):
    - **ex1 → NU_E_NEVOIE.**
      - `text_ro` === „Poziția corectă, ~170,12 € (17% din cont), încape în banii tăi liberi. Un CFD n-ar schimba pierderea la stop (~9,96 €); ar adăuga doar costuri, până la ~1,72 € în 20 de zile de bursă.”
      - `why.kind` „fits”, and `why.rows[0].label_ro` === „Încape în banii tăi: 170,12 € din 1.000,00 € liberi (17% din cont).”
      - `numbers.cfd.cost_R` ≈ 0.17; `numbers.gap_R` ≈ 1.71.
      - `calc_ro` has no line containing „Garanție”.
    - **ex2 → NU crypto.** `visible` false, `tone` „warn”.
    - **ex3 → NU_E_CAZUL** (primary „kind”), `visible` false.
    - **ex4 → NU vehicle.**
      - `numbers.proxy`: `min_acc` 1678.24, `min_loss` 55.20, `min_pct` 5.52;
      - `first_ro` === „S&P 500 nu se cumpără direct, iar cel mai mic CFD pe US500 la XTB valorează ~1.678,24 €: la stop ai pierde ~55,20 € (5,5% din cont), nu 1%.”
    - **ex5a and ex5b → NU_E_CAZUL** (primary „plan”).
    - **ex6 → NU events.**
      - `failing` `["events", "cost", "margin"]`;
      - `text_ro` === „Compania își anunță rezultatele în 3 zile, cât ai ține poziția, iar prețul poate sări peste stop. Fără levier: intră după raport sau acum cu cel mult jumătate (~1,38 acțiuni).”;
      - `checklist.length` 15.
    - **ex6b → NU_E_NEVOIE**, with `numbers.qty` 0.24 and `numbers.half` „rezultate”.
    - **ex7 → NU_E_NEVOIE**, with `gap` 21, `gap_loss` 14.99, `gap_R` 1.5.
    - **ex8 → NU_E_NEVOIE**, with `V` 193.44.
    - **ex9 → NU vehicle**, with `min_acc` 1200.00 and `min_loss` 50.40.
    - **ex10 → NU cost**, with `cost_max` 3.73, `cost_R` 0.37, `cost_share` 21.96 and `thr` 0.04.
    - **ex10b → NU owner_cfd**, clause „cost”.
      - `text_ro` === „Ești la început: CFD-urile sunt oprite, cum e recomandat, iar aici un CFD ar costa ~3,73 €. Fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €; e în regulă să riști mai puțin.”
      - `why.rows` ids `["owner_cfd", "cost"]`; `checklist` null.
    - **ex11 → POATE** (kb_patch: `financing.rates["stock:EUR"] = [0.002, 0]`, `stock_cfd.markup_pct = 0.05`, `stock_cfd.margin_assumed_pct = 20`; scorecard `by_class.stock_eu = {n: 40, avg_r: 0.30}`).
      - `cost_max` 0.47, `cost_R` 0.047, `margin_min` 88.84, `gap_loss` 44.42, `gap_loss_fit` 39.90;
      - `title_ro` „Levier: nu e exclus”;
      - `text_ro` starts with „Varianta recomandată rămâne fără levier: cumperi cât încape, ~1,5 acțiuni (399,00 €), cu risc ~8,98 €.”;
      - `cfd_ro.lines[0]` === `kb.loss_share.text_ro`;
      - `cfd_ro.steps[0]` === „Încearcă întâi pașii în contul demo XTB.”
    - **ex12** (ex11 with `ctx.calc.risk` 1.5, 2 or 5) → NU `risk` every time, never POATE.
  - **Every gate in isolation.** Start from ex11, apply one change, and expect NU with that `primary`:

    | Change | Expected primary |
    |---|---|
    | `cfd_ok` false | `owner_cfd` |
    | `first_trade` „2026-10-01” | `experience` |
    | `cfd_ok_at` „2026-12-05” | `experience` |
    | `max_lev` 1 | `owner_lev` |
    | no scorecard | `probation` |
    | `by_class.stock_eu.n` 29 | `probation` |
    | `avg_r` 0 | `probation` |
    | confidence „medie” | `credible` |
    | earnings „2026-12-20” | `events` |
    | earnings `{date: null, checked: false}` | `events` |
    | flags `["macro"]` | `events` |
    | `live.meta.calendar_ok_at` „2026-12-06T00:00:00Z” | `events` |
    | `atr_pct` 2.1 | `vol` |
    | flags `["volatil"]` | `vol` |
    | mood PERICOL | `vol` |
    | no mood | `vol` |
    | `atr_pct` null | `vol` |
    | `liquid` null | `liquid` |
    | `liquid` false | `liquid` |
    | p1 `stop: null` | `portfolio` |
    | p1 `stop` 141.25 (open risk 35 €) | `portfolio` |
    | held bars identical to the candidate's, with p1 `stop` 146.25 (open risk 15 €) | `theme` |
    | `heldInsts` missing VWCE.DE | `theme` |
    | p1 split into three positions (qty 1.33, 1.33, 1.34, same stop) dated 2026-12-03, -05 and -07 | `pace` |
    | `stock_cfd.min_value.EUR` 1000 | `min_size` |
    | `stock_cfd.min_value` without EUR | `min_size` |
    | no `stock:EUR` rate | `cost` |
    | add `{"id": "p2", "symbol": "VWCE.DE", "entry": 150, "qty": 3.3333, "stop": 150, "date": "2026-11-20"}`: positions worth ~1.100 €, open risk still 10 €, exposure 1,54 | `exposure` |
    | `margin_assumed_pct` 50 | `margin` |

  - **Precedence:**
    - crypto with stop ≥ entry → `crypto`;
    - ex1 with stop ≥ entry and `fx` `{EUR: 1}` → `stop`;
    - ex1 with `fx` `{EUR: 1}` → NU_E_CAZUL `fx`, `visible` true, `text_ro` „Nu am cursul de schimb, așa că nu pot calcula mărimea.”;
    - ex1 with risk 1.5 → NU `risk`, with the second sentence „Oricum, poziția (~26% din cont) încape în banii tăi liberi.” (at 1,5% the ideal is 2,01 acțiuni ≈ 255,18 €, 25,5% → „26%”);
    - ex6b (earnings 5 days, fits) → NU_E_NEVOIE, because `fits` comes before `events`.
  - **Property:** for every key `k` starting with „stock:” in `kb.financing.rates`, `(rate[0] × 28 + kb.stock_cfd.markup_pct) / 6 > kb.thresholds.cost_max_r`.
  - **Before T13:** ex1 with `earnings` `{date: null, checked: false}`, made not to fit (positions worth 900 €) and opted in → `events` is in `failing`.
  - **Copy:** ex6's `text_ro` never names a quantity above the half (1,38).

- [ ] **Step 2: Run.** Expected: fail.
- [ ] **Step 3: Implement** `leverageAdvice` and the internal formatters.
- [ ] **Step 4: Run** `node --test "web/tests/*.test.mjs"`. Expected: pass.
- [ ] **Step 5: Commit.** `feat(web): leverage decision with fail-closed gates, owner-side reasons and a tested (unreachable today) POATE branch`

---

### Task E5: The tips catalogue and screen composition

**Depends on:** E4.
- **T12:** the `sell_note_ro`, flags and plan contract.
- **T13:** `live.earnings`, then the flags, when `earnings_date` is absent.
- **M2 T9:** `sizeLineData` replaces `riskSize` on Azi in E7 (record it in T9's amendment, done in E0).

**Files:**
- Modify: `web/lib/tips.js`, `web/tests/tips.test.mjs`.

**Interfaces** (spec §4.3). Each tip object is `{id, variant?, severity, tier, rank, title_ro, text_ro, lesson, href?}`:

```js
export function shortAdvice(input, ctx, kb)
export function orderSteps(input, size, ctx, kb)         // {title_ro, steps_ro: string[5], note: tip|null} | null
export function timingTips(input, size, ctx, kb)         // tips; also returns {risk_actions} via instrumentTips
export function currencyTips(input, size, ctx, kb)
export function fractionalTip(input, size, kb)
export function taxTips(input, size, ctx, kb)
export function portfolioRow(input, size, ctx, kb)       // {severity, title_ro: "Portofoliul tău", items: [tip]} | null
export function instrumentTips(inst, ctx, kb)            // {vehicle, leverage, short, size, steps, risk_actions: {earnings?, macro?}, pinned: [tip], tips: [tip ≤ 2], more: [tip]}
export function sizeLineData(top, row, ctx, kb)          // {verb: "buy"|"theoretical"|"context"|"tiny"|"nofree", icon, text_ro, note_ro|null}
export function ideaTip(top, row, ctx, kb)               // {id, severity, text_ro} | null
export function portfolioTodo(ctx, kb)                   // {tone: "warn"|"down", text_ro} | null
export function positionTips(info, ctx, kb)              // tips ≤ 2 (IEȘI → only poz_iesi)
export function positionsSummary(infos, ctx, kb)         // {tone, text_ro} | null
export function promptLines(result, ctx, kb)             // string[]
```

**Composition rules**
- **`instrumentTips`:** the budgets of spec §2.14.
  - `pinned` = avertisment tips that are not vehicle rows.
  - `tips` = up to 2 tier-1 tips by severity, then rank.
  - `more` = the rest (tier 2 and any tier-1 overflow).
  - When `input.flags` contains `earnings`, or `macro`, the tip is not added. Its `action_ro` goes into `risk_actions[code]` instead.
- **`ideaTip`** priority:
  1. `rezultate` (skipped when `top.flags` has `earnings`);
  2. `macro` (skipped when the flags have `macro`);
  3. the leverage line (not fitting, or POATE) „Nu încape tot: cumperi mai puțin”;
  4. `valuta_conversie`, `taxa_cumparare`, `fractiuni`, `valuta_subcont`, `deschidere`.

  It returns null for crypto, BVB and non-tradable rows.
- **`positionTips(info)`:**
  - vehicle `cfd` for class crypto or `p.vehicle === "cfd"`; `bvb` for stock_ro; else `real`;
  - `half`/`rest` use `qtyStep(cls)`;
  - `stop_target = max(adv.stopNow, p.entry)`;
  - under IEȘI only `poz_iesi`;
  - otherwise at most 2 rows, in the order of spec §2.13.

- [ ] **Step 1: Write the failing tests.**
  - **`orderSteps(ex1)` → exactly:**
    - `title_ro` „Dacă hotărăști să intri:”;
    - `steps_ro[0]` „În xStation caută NVDA.US și alege acțiunea reală (STC), nu CFD-ul.”;
    - `steps_ro[1]` „Când poți urmări piața, după 17:00 (ora României), și doar dacă prețul e încă peste $129,92: Buy Limit (cumpărare la preț limită) la $138,00, pentru ~1,34 acțiuni, valabil doar azi.”;
    - `steps_ro[2]` „Imediat după execuție: Sell Stop (vânzare automată la un preț mai mic) la $129,92, pe toată cantitatea cumpărată.”;
    - `steps_ro[3]` „Seara, anulează Buy Limit-ul dacă nu s-a executat: verdictul și planul se refac în fiecare seară.”;
    - `steps_ro[4]` „La ținta 1 ($151,73), urmează «Pozițiile mele»: îți arată ce vinzi și unde muți Sell Stop-ul.”;
    - `note.variant` „xstation” (no `ctx.live`);
    - with `live.updated_at` 10 minutes old, `settings.alerts` `{telegram: true, types: ["target"]}` → `note.variant` „radar”.
  - **ex6b:** `steps_ro[1]` === „Ideal, intri după raport (13 dec). Dacă intri înainte: după 17:00 (ora României), doar dacă prețul e încă peste $388,15, Buy Limit la $410,00, pentru cel mult ~0,24 acțiuni (jumătate), valabil doar azi.”
  - **ex8:** `steps_ro[1]` contains „după 10:30 (ora României)” and „la 372,00 € (sau la 356,87 €, dacă aștepți retestarea), pentru ~0,52 acțiuni”.
  - **Open time unknown:** ex1 and ex6b with an `exchange` that is not in `kb.sessions` (`marketTimes()` is null) → `steps_ro[1]` contains „după prima jumătate de oră de la deschidere” and never „după după” or „(ora României)”. `orderSteps` replaces the whole span „după {open30} (ora României)” with `steps.real.buy_no_time` (spec §2.5).
  - **`orderSteps`** returns null for ex2 (crypto), ex3 (BVB) and ex4 (proxy).
  - **`shortAdvice`:**
    - **ex5a**: AMD VINDE medie, held `{entry: 180, qty: 2, stop: 165, date: "2026-11-10"}`, with the minimal inst `{class: "stock_us", last: 175, atr: 4.87868, bars: {t: [1764806400], c: [175]}, levels: {zones: []}, advice: {verdict: "VINDE", confidence: "medie"}}` → `variant` „iesi”, `text_ro` „«Pozițiile mele» spune IEȘI: acolo vezi pașii la XTB. Nu deschide short.”
    - **The same with confidence „scăzută”** → `variant` „pastreaza”, `text_ro` „«Pozițiile mele» spune PĂSTREAZĂ: păstrezi stop-ul la $165,00 sau îl ridici la $170,12. Nu deschide short.”
    - **With stop 172** → no „ridici”.
    - **ex5b** → `short_nu`.
    - **CUMPĂRĂ** → null.
  - **`timingTips`:**
    - `rezultate` severity:
      - ed 3 → avertisment, `buy_near`;
      - ed 14 → avertisment;
      - ed 15 → atenție, `buy_far`, text contains „Înainte de 23 dec”;
      - ed 28 → atenție;
      - ed 29 → none;
      - the flag only → avertisment, title „Rezultate financiare în curând”.
    - Held → `held` variant with „vinzi jumătate”.
    - `macro` for USD → text contains „15:30, ora României”; on 2027-03-16 → „14:30”.
    - `pericol` with mood PERICOL.
    - `deschidere` for XETRA → „Bursa din Frankfurt se deschide la 10:00, ora României”.
  - **`instrumentTips`:**
    - ex6b (flag `earnings`) → `risk_actions.earnings` === „La XTB: ideal intri după raport; dacă intri înainte, cel mult jumătate (~0,24 acțiuni).”, and no `rezultate` in `pinned`, `tips` or `more`;
    - ex6 (flag `earnings`) likewise uses `risk_actions`;
    - with the flag removed and `earnings` 2026-12-11 → `rezultate` is `pinned`.
  - **`currencyTips`:**
    - SHEL.L (GBp, entry 2650, stop 2493.9538) with `acc_ccys` [EUR, USD] → `valuta_conversie` with `text_ro` === „Nu ai subcont în GBP, așa că XTB schimbă banii la cumpărare și din nou la vânzare: ~1,70 € dus-întors, adică 17% din suma pe care o riști. Un subcont în GBP reduce costul: plătești conversia o singură dată, la transfer.”;
    - NVDA → `valuta_subcont` „Din subcontul în USD”;
    - ALV.DE → [].
  - **`fractionalTip`:** ALV.DE → title „Cumperi o fracțiune de acțiune”, text starting „Mărimea corectă e 0,52 acțiuni, sub o acțiune întreagă”; NVDA (1,34) → null; TLV.RO → null.
  - **`taxTips`:**
    - MC.PA (EUR, entry 397, stop 376.0468) → `taxa_cumparare`, title „Taxă la cumpărare: 0,4%”, `text_ro` === „De obicei, la companiile cu sediul în Franța și valoare de peste 1 miliard €, se plătește la cumpărare o taxă de 0,4% din valoare (~0,75 €). Ține cont de ea în calcul.”;
    - TLV.RO and ^VIX → no `impozit`.
  - **`portfolioRow`** (CUMPĂRĂ):
    - total risk 3,9% → no `risc_total`; 4,1% → atenție; 5,1% → avertisment;
    - a held position with `stop: null` → `fara_stop`, title „Poziții fără stop salvat: 1”;
    - 2 positions in 7 days → no `ritm`; 3 → `ritm`, title „3 poziții noi în 7 zile”;
    - CUMPĂRĂ on a held symbol → `deja_detinut`;
    - real positions worth 1.200 € on a 1.000 € account → `cont_vechi`; a CFD position worth 1.200 € → no `cont_vechi`.
  - **`portfolioTodo`:** a `stop: null` position → tone „down”, `text_ro` containing „Poziții fără stop salvat: 1”.
  - **`positionTips`** (each `info` built with `pozitii.posInfo(p, latest, inst, settings)`):
    - **IA PROFIT PARȚIAL, `real_low`:** `{symbol: "NVDA", entry: 130, qty: 10, stop: 120, t1: 150, date: "2026-11-02"}` with the inst `{class: "stock_us", currency: "USD", last: 151, atr: 4, bars: {t: [1764806400], c: [151]}, levels: {zones: []}, advice: {verdict: "CUMPĂRĂ", confidence: "ridicată"}}` → `poz_partial`, `text_ro` === „Întâi micșorează Sell Stop-ul la 5 acțiuni și mută-l la $130,00, apoi vinde 5 acțiuni. Ordinele de vânzare în așteptare nu pot depăși acțiunile pe care le ai.”
    - **Same with stop 135 (`real_raised`):** „Întâi micșorează Sell Stop-ul la 5 acțiuni, lăsat la $135,00, apoi vinde 5 acțiuni. …”
    - **Same with stop 130:** `real_raised` (130 ≥ 130).
    - **The order:** in every sell how-to, `text_ro.indexOf("micșorează")` or `indexOf("anulează")` < `indexOf("vinde")`.
    - **IEȘI** (stop 140, last 138) → only `[poz_iesi]`. The text contains „Dacă Sell Stop-ul s-a executat deja” before „Altfel anulează întâi Sell Stop-ul”, before „apoi vinde toată cantitatea (10 acțiuni)”.
    - **Crypto ETH** `{entry: 1469, qty: 0.0667, date: "2026-11-28", stop: 1306.17}`, last 1500 → `poz_cost_noapte` with title „Cost de ținere: ~0,89 €” and text containing „~0,09 €”.
    - **BVB:** `poz_iesi` variant „bvb”, starting „La brokerul tău”.
    - **`poz_pune_stop`:** only when `stop` is null, `adv.stopNow` is finite and below `last`, and the action is not IEȘI.
    - **`impozit_un_an`:** at held days 334 → no; 335 → yes; 364 → yes; 365 → no (in profit only).
    - **Halves:** 10 → 5/5; 1,34 → 0,67/0,67; 0,49 → 0,24/0,25; 33 BVB → 16/17; 0,0667 crypto → 0,0333/0,0334.
  - **`ideaTip`/`sizeLineData`:**
    - ex1 as a top row → `sizeLineData.text_ro` „Cumperi ~1,34 acțiuni (risc 9,96 €)”, and `ideaTip` `valuta_subcont`;
    - ex6b (earnings chip) → no `rezultate`;
    - ETH → `sizeLineData` `{verb: "theoretical", text_ro: "La XTB e doar CFD: sari peste (mărime teoretică ~0,0667 unități)"}` and `ideaTip` null;
    - TLV.RO → „Nu se poate la XTB (BVB): mărime teoretică ~33 de acțiuni”;
    - PERICOL → „Azi mai bine aștepți. Dacă totuși cumperi: ~0,67 acțiuni (risc 4,98 €, jumătate din mărime).”;
    - `ideaTip(...).text_ro` never contains „href” or „http”.
  - **`promptLines(instrumentTips(ex1))`** deep-equals the 5 lines of spec §5.6, after the header line, with `P.withCcy` prices („138,00 USD”).
  - **Copy rules**, for every tip id and variant rendered with qty 1, 0.52 and 25 and n 1, 2 and 20, and for every `leverageAdvice` text in the cases:
    - the title is ≤ 6 words (placeholders filled);
    - ≤ 2 sentences;
    - no `{`;
    - no banned phrase or watch word;
    - no `/\bstopul\b|\bstopuri/i`;
    - qty 1 renders „1 acțiune”, 25 renders „25 de acțiuni”, n 1 renders „1 poziție nouă”, and 20 renders „20 de poziții noi”.
  - **No repetition:** for each case in `engine/tests/fixtures/position_cases.json`:
    - compute `adv = advisePosition(pos, inst)` and `explain = adviceExplain(adv, pos.entry, inst.last, ui.position_actions)`;
    - split `adv.reason_ro`, `explain` and every `ui.json` string into sentences;
    - no sentence of `positionTips(...)` equals one of them.

- [ ] **Step 2: Run.** Expected: fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `node --test "web/tests/*.test.mjs"`. Expected: pass.
- [ ] **Step 5: Commit.** `feat(web): execution tips catalogue, steps and composition for every screen`

---

### Task E6: Instrument page — „Cum se tranzacționează la XTB” and one recommended size

**Depends on:** E5.
- **T12:** the verdict, plan and flag contract (fixtures today).
- **T13:** none (fallbacks).
- **M2 T9:** the CSS stays in `instrument.css` until E13 moves it.
- **M3 T10:** edits the same file. Touch only `render()` (the side column and the `Promise.all`), `planCard`, `calculator`/`calcResult`, `risksBlock`, `openAddPosition`, and the new `execCard`/`execSection*` functions.

**Files:**
- Modify:
  - `web/views/instrument.js`;
  - `web/views/instrument.css`.
- Test: `web/tests/instrument.test.mjs` (create; it imports only the exported pure helpers).

**Interfaces:**

```js
// web/views/instrument.js (new exports, pure)
export function calcText(size, instCcy, accCcy, cls) // → {main, secondary|null, loss, banner|null}
// {value} keeps today's rule: amountText(value_inst, instCcy) + " / " + amountText(value, accCcy)
// when the currencies differ, else amountText(value, accCcy)
export function planSubtitle(kind, tradable)     // → string
// internal
function execCard(v)                             // renders spec §2.14 / §5.1; re-render on v.syncers and v.onCalc
function risksBlock(flags, ui, code, actions = {})
```

**Changes**
- **`render()`:**
  - add `ctx.kb.execution()` to the existing `Promise.all`, and keep `v.kbx = tips.kbOf(execution)`;
  - add `v.onCalc = []`;
  - the side column becomes `consultantCard(v)`, `planCard(v)` (when `hasPlan`), `execCard(v)`, `actionsCard(v)`;
  - after mount, when `ctx.state.positions` holds other symbols, call `pozitii.loadInsts(symbols, ctx.latest?.generated_at)`, then build `v.heldInsts = pozitii.instsNow(symbols, gen)` and re-render the exec card.
- **`calculator()`'s `update()`:** after `mount(out, …)`, call `v.onCalc` with a 150 ms debounce.
- **`calcResult()`:** use `tips.recommendedSize(tips.fromInst(inst), {...ctx, calc: {account: acc, risk}}, v.kbx)` and `calcText()`.
  - Keep the „Planul nu are un stop valid…”, account, risk, missing-FX, `qty < step` and > 2% branches.
  - Set `v.calc.size` to `{qty: size.qty}`, for `openAddPosition`.
- **`planCard()`:**
  - the subtitle comes from `planSubtitle(kind, tradable)`;
  - crypto and BVB start with `banner("warn", vehicle tip title)`;
  - the `NOT_DIRECT` text becomes spec §5.1's;
  - the `.plan-tip` paragraph is removed.
- **`consultantCard`** passes `instrumentTips().risk_actions` to `risksBlock`, which adds `h("p", {class: "risk-act"}, text)` under the matching `.risk` row.
- **`execCard(v)`:**
  - `card({title: "Cum se tranzacționează la XTB", icon: "tool", cls: "inst-exec"})`;
  - the sections in spec §2.14 order;
  - `details` elements carry `data-key` (`exec-why`, `exec-calc`, `exec-cfd`, `exec-more`), and their open state is kept across re-renders in `v.execOpen`;
  - focus is kept with `captureFocus`/`restoreFocus` from `pozitii.js`;
  - checklist icons are `icon("check")`/`icon("close")` plus `h("span", {class: "sr-only"}, "îndeplinit" | "nu")`;
  - avertisment rows get a visible `span.tip-imp` „Important” and an sr-only prefix;
  - lesson links read `Lecția: ${lesson.title_ro}` → `href("invata", "executie", id)`;
  - English terms render as `h("span", {lang: "en"}, …)` from `tips.segments()`.
- **`openAddPosition()`:**
  - when `execSettings(settings).cfd_ok` is true and the class is `stock_us`, `stock_eu` or `etf`, add the checkbox `#pos-cfd` „E un CFD (nu acțiunea reală)”; ticked stores `vehicle: "cfd"`;
  - the `store.update` mutator also sets `d.settings.first_trade = tips.firstTradeUpdate(d.settings, d.positions)` when that is not null.
- **`instrument.css`:**
  - `.inst-side .inst-plan {order:-3}`, `.inst-exec {order:-2}`, `.inst-actions {order:-1}` (≥ 900 px);
  - `.inst-exec` styles for rows, the tones `.is-info`, `.is-warn`, `.is-strong` (border `var(--warn)` plus the label), `.exec-steps ol`, `.risk-act`;
  - tap targets ≥ 44 px.

- [ ] **Step 1: Write the failing tests** (`web/tests/instrument.test.mjs`):
  - **`calcText(size, "USD", "EUR", "stock_us")`** with ex1's size:
    - `main` === „Cumperi ~1,34 acțiuni (≈ $184,92 / 170,12 €).”;
    - `loss` === „Dacă se atinge stop-ul pierzi ~9,96 €.”;
    - `secondary` null, `banner` null.
  - **ETH** → `main` === „Mărime teoretică ~0,0667 unități (la XTB: doar CFD).”
  - **TLV.RO** → `main` === „Mărime teoretică ~33 de acțiuni (nu se poate la XTB).”
  - **ex10** (cash) →
    - `main` === „Cumperi ~1,5 acțiuni (≈ 399,00 €).”;
    - `secondary` === „Ideal ar fi ~1,67 acțiuni; încap ~1,5 acțiuni în banii liberi (400,00 €).”;
    - `banner` === „Nu încape toată mărimea ideală în banii tăi liberi (400,00 €): cumperi ~1,5 acțiuni. Nu e nevoie de levier: e în regulă să riști mai puțin.”
  - **ex6b** (half) → `secondary` === „Ideal ar fi ~0,49 acțiuni; jumătate, pentru că raportul e în 5 zile.”
  - **`planSubtitle`:** („real”, true) → „Vezi mai jos cum îl execuți la XTB”; („cfd_only”, true) → „La XTB e doar CFD: doar ca informație”; („none_at_broker”, true) → „Nu se poate la XTB: doar ca informație”; („proxy”, false) → „Doar pentru context: nu se cumpără direct”.

- [ ] **Step 2: Run** (fail), **implement**, then run `node --test "web/tests/*.test.mjs"` (pass).

- [ ] **Step 3: Check in the browser.**
  - Start the local server on the fixtures: `.venv/Scripts/python.exe web/dev/make_fixtures.py`, then `start-local.bat` (or `python -m trader.serve`).
  - Use a 1.000 € / 1% / EUR account with no positions.
  - Check:
    - `#/i/NVDA`: the card title „Cum se tranzacționează la XTB”; the vehicle row „Acțiunea reală, fără levier”; five numbered steps whose first is „În xStation caută NVDA.US…”.
      - The fixture's NVDA has the `earnings` flag, so step 2 starts with „Ideal, intri după raport”, and the consultant's risk row shows the line „La XTB: ideal intri după raport…”.
    - `#/i/ETH-USD`: the plan card starts with the warn banner „La XTB, crypto e doar CFD”; the calculator says „Mărime teoretică”; no steps; no leverage block.
    - `#/i/TLV.RO`: „XTB nu are acțiuni BVB”; „Mărime teoretică ~33 de acțiuni (nu se poate la XTB).”
    - `#/i/AMD` (VINDE): the short row; no leverage block; no steps.
    - Typing 5.000 in „Contul tău” updates the exec card within ~150 ms, and an open „Calculul” stays open.
    - No console errors. No horizontal overflow at 390 px.

- [ ] **Step 4: Commit.** `feat(web): instrument card for executing at XTB, one recommended size, risk-row action lines`

---

### Task E7: Azi and Pozițiile mele

**Depends on:** E5, and E2 (`first_trade` and `vehicle` validation must be live).
- **T12 / T13:** as in E5.
- **M2 T9:** this task **brings forward** T9's Azi sizing change (`riskSize` → `tips.sizeLineData`). T9 must not redo it (E0 amendment).
- **M3 T10:** keep to `ideaCard`, `sizeLine` and `planCard` in `azi.js`; do not touch `changedSection`, `calendarSection` or `pickMood`.
- **Amendment from review (round 1):** „Pe scurt” counts, and picks „Cea mai bună” from, only ideas whose `tips.vehicle(...).kind` is „real” (the cards of a crypto or a BVB idea say to skip it). A „Portofoliul tău” line that is a warning (orange or red) comes before „Oportunități”. The „Lecția: …” links are hidden (`LESSON_LINKS = false` in `tiprow.js`) until E9 adds the Învață tab „executie”.

**Files:**
- Modify:
  - `web/views/azi.js`;
  - `web/views/pozitii.js` (its STYLES block too).
- Test: `web/tests/tips.test.mjs` (already covers the logic). Add `web/tests/pozitii.test.mjs` (create) for the new pure export below.

**Changes**
- **`azi.js`:**
  - `sizeLine(t, ctx, kbx)` renders `tips.sizeLineData(t, api.findInstrument(latest, t.s), ctx, kbx)`: an icon, the text, and a muted `note_ro`.
  - `ideaCard` adds `p.azi-tip`, with an icon and the text, after `sizeLine`, from `tips.ideaTip(...)`. Never a link.
  - `planCard` („Pe scurt”) adds `todo({key: "todo-port", ic: "warning", tone, title: "Portofoliul tău", text})` from `tips.portfolioTodo(ctx, kbx)`.
  - The kb loads with the view's other kb data (`ctx.kb.execution()`).
  - Remove the `riskSize` import when no longer used.
- **`pozitii.js`:**
  - `export function positionExecTips(info, ctx, kbx)` returns an array of row models `{id, severity, title_ro, text_ro, lesson}`. It is pure: no DOM, only `tips.positionTips`.
  - `positionCard` renders those rows in a `div.pz-exec` under the `pz-advice` block: an icon, the title, the text, and the link „Lecția: …”.
  - `totalsCard`'s parent adds the `tips.positionsSummary(infos, ctx, kbx)` line: `p.pz-risk` with tone `is-warn` or `is-down`.
  - `legendCard` appends `h("p", null, "Cum execuți la XTB: vânzările și stop-urile le faci în xStation; aplicația nu trimite ordine.")`.
  - `openPositionSheet`:
    - the checkbox „E un CFD (nu acțiunea reală)” when `cfd_ok` is true and the class is stock or ETF; ticked sets `rec.vehicle = "cfd"`, unticked deletes the key;
    - `first_trade`: inside the `commit()` mutator, set `d.settings.first_trade = tips.firstTradeUpdate(d.settings, d.positions)` when not null.
- **Not touched:** `advisePosition`, `reason_ro`, `adviceExplain`, `quickAction`, `stopCell`.

- [ ] **Step 1: Write the failing test** (`web/tests/pozitii.test.mjs`).
  - Build `info` with `posInfo(p, latest, inst, settings)` for the IA PROFIT case of E5 (`real_low`).
  - `positionExecTips(info, ctx, kbx)` returns 1 or 2 rows, the first with `id` „poz_partial” and `text_ro` starting „Întâi micșorează Sell Stop-ul la 5 acțiuni”.
  - The IEȘI case → exactly 1 row, `poz_iesi`.

- [ ] **Step 2: Run** (fail), **implement**, **run** (pass).

- [ ] **Step 3: Check in the browser** (fixtures; positions: ETH 0,0667 bought 2026-11-28 with stop 1306.17, and NVDA 10 @ 130 with stop 120):
  - **Azi:** the ETH idea card shows „La XTB e doar CFD: sari peste (mărime teoretică …)” and no tip line. The NVDA card shows „Cumperi ~…” and one tip line, and the tip line is not a separate link.
  - **„Pe scurt”:** after adding a position without a stop, the line „Portofoliul tău” appears.
  - **Poziții:** under ETH, „Cost de ținere: ~…”; under NVDA (IA PROFIT, when the fixture's last ≥ t1), „La XTB: vinde jumătate” with the „micșorează … apoi vinde” order; the totals card shows „Risc total deschis: ~…% din cont”.
  - **The position sheet:** saving a new position writes `settings.first_trade` (check `localStorage["trader.state"]`).
  - No console errors.

- [ ] **Step 4: Commit.** `feat(web): execution tips on Azi (size line, tip line, Pe scurt) and Pozițiile mele (how-tos at XTB)`

---

### Task E8: Setări — sub-accounts and the „CFD-uri și levier” card

**Depends on:** E2 (validators, `normalize` and the merge) and E5.
- **Deploy:** together with E2, in one `wrangler pages deploy web`.
- **T12 / T13:** none.
- **M2 T9:** the CSS moves in E13.

**Files:**
- Modify:
  - `web/views/setari.js`;
  - `web/lib/ui.js` (`seg()` gains `{disabled, describedBy}`);
  - `web/app.js` (the Setări `desc`).
- Test: `web/tests/setari.test.mjs` (create).

**Interfaces:**

```js
// web/views/setari.js (new pure exports)
export function ccyChips(settings, kbx)             // → [{code, on, locked}] in kbx.acc_ccy_choices order; settings.currency locked and on
export function toggleCcy(list, code, mainCcy, kbx) // → new ordered list | null (null = refused: the locked main; when no other sub-account is left the list is [main])
export function cfdUnlockDate(settings, nowMs)      // → "YYYY-MM-DD" = the later of first_trade + 90 days and today + 7 days (Bucharest); null without first_trade
```

**Card behaviour** (spec §5.4; strings from `kb.settings_ro`)
- **„Cont” card:**
  - after the currency segment, a field „Subconturile tale la XTB” with `chip()` toggles (`aria-pressed`);
  - the main currency chip is locked and labelled „contul principal”;
  - tapping the locked main chip does nothing and shows no toast; unticking the last sub-account saves `[main]` (`["RON"]` = only the main account);
  - a change saves `st.acc_ccys = list` through `saver(ctx)`.
- **The new card** (`cls: "st-card st-o-cfd"`, title „CFD-uri și levier”, icon `sliders`):
  - **`switchRow("st-cfd", …)`:**
    - On: open the sheet. The checkboxes are `input[type=checkbox]` with labels. The confirm button is `aria-disabled="true"` until all 5 are ticked, with `aria-describedby` → `#st-cfd-help`. Clicking it while incomplete focuses the first unticked box.
    - Confirm: save `{cfd_ok: true, cfd_ok_at: <today, Bucharest>}` and show `toast_on` with `cfdUnlockDate` (formatted with `shortDate`), or `toast_on_nofirst` when it is null.
    - Cancel (Esc, backdrop, „Renunță”; `openSheet`'s `onClose`): set the switch's `checked = false`, save nothing, and focus the switch.
    - Off: save `{cfd_ok: false}`; delete `max_lev` and `cfd_ok_at`.
  - **The segment:** `seg(kbx.settings_ro.seg_options, settings.max_lev ?? 1, onChange, {label, disabled: !cfd_ok, describedBy: "st-lev-dis"})`. Choosing 1,5 or 2 shows the toast.
- **Layout:**
  - `render()` adds `c.cfd = cfdCard(ctx, kbx)`;
  - phone order: acc, cfd, alerts, data, install, about;
  - wide: left column acc, cfd, data, about.
- **`ui.js seg()`:** with `disabled`, set `aria-disabled="true"` on the radiogroup and on every button, ignore clicks and keys, and set `aria-describedby`.
- **`web/app.js`:** the Setări `desc` becomes „Cont, risc, CFD-uri și levier, alerte, instalare pe telefon”.

- [ ] **Step 1: Write the failing tests** (`web/tests/setari.test.mjs`):
  - **`ccyChips({currency: "EUR"}, kbx)`:**
    - the first item is `{code: "EUR", on: true, locked: true}`;
    - USD is `on: true, locked: false`;
    - RON is `on: false`;
    - 8 items in total.
  - **`ccyChips({currency: "RON", acc_ccys: ["USD"]})`:** RON is on and locked, USD is on, EUR is off.
  - **`toggleCcy`:**
    - `(["EUR", "USD"], "USD", "EUR")` → `["EUR"]`;
    - `(["EUR"], "GBP", "EUR")` → `["EUR", "GBP"]`;
    - `(["EUR"], "EUR", "EUR")` → null;
    - `(["USD"], "USD", "EUR")` → `["EUR"]` (the last sub-account gives way to the main account);
    - `(["EUR"], "EUR", "RON")` → `["RON"]` (a RON-only client).
  - **`cfdUnlockDate`:**
    - `({first_trade: "2026-11-01"}, Date.parse("2026-12-08T09:00:00Z"))` → „2027-01-30”;
    - `({first_trade: "2026-08-01"}, same)` → „2026-12-15”;
    - `({}, same)` → null.

- [ ] **Step 2: Run** (fail), **implement**, **run** (pass).

- [ ] **Step 3: Check in the browser.**
  - The switch opens the sheet, and „Pornește CFD-urile” stays inactive until all 5 boxes are ticked.
  - Esc closes the sheet and leaves the switch off, with focus back on the switch.
  - Confirming saves `cfd_ok` and `cfd_ok_at`, and the segment becomes active.
  - Switching off removes `max_lev` and `cfd_ok_at` from `localStorage["trader.state"]`.
  - The last sub-account chip cannot be removed.
  - No console errors.

- [ ] **Step 4: Commit.** `feat(web): Setări sub-accounts and CFD opt-in card (data-gated, with a 5-point confirmation)`

---

### Task E9: Învață — the tab „Cum tranzacționezi”

**Depends on:** E1.
- **T12 / T13:** none.
- **M2 T9:** it moves `LEARN_CSS` into `styles.css`; coordinate (add the new CSS inside `LEARN_CSS` now).

**Files:**
- Modify: `web/views/invata.js`.
- Test: `web/tests/invata.test.mjs` (create).

**Changes**
- `TABS` inserts `{key: "executie", label: "Cum tranzacționezi"}` at index 1.
- `PANELS.executie = panelExecutie`:
  - await `ctx.kb.execution()`;
  - render `card({cls: "learn-exec-sum"}, summary_ro)`;
  - then, per lesson, `item({id: lesson.id, title: lesson.title_ro, lead: icon("tool"), body: [p(summary_ro), sections(…)]})`, with the terms as glossary chips linking `hrefQ("invata", ["glosar"], {q: term})`;
  - return `{nodes, after: () => revealItem(root, route.params[1])}`.
- `panelGhid` adds `topicCard("executie", "tool", "Cum tranzacționezi", count(lessons.length, "lecție", "lecții"), "Acțiune reală sau CFD, levier, ordine, ore, valută și taxe la XTB.")`.
- Export the pure helper `export function executieTopic(kbExecution)` → `{count: "14 lecții", ids: [...]}`.

- [ ] **Step 1: Write the failing test:** `executieTopic(kb)` with the real `execution.json` → `count` „14 lecții”, and `ids[0]` „levier”.
- [ ] **Step 2: Implement; run** (pass).
- [ ] **Step 3: Check in the browser.**
  - `#/invata/executie` shows the summary and 14 items.
  - `#/invata/executie/ordine` opens and scrolls to „Ordinele în xStation”.
  - The tab bar scrolls the active tab into view on a phone.
- [ ] **Step 4: Commit.** `feat(web): Învață tab with 14 lessons on executing at XTB`

---

### Task E10: „Copiază pentru Claude” and the context file

**Depends on:** E5.
- **T12:** none.
- **T13:** none.
- **M2 T9:** none.
- **M3 T10:** it also changes what `promptText()` passes (news and events); add only the `execLines` argument.

**Files:**
- Modify:
  - `web/lib/claude.js`, `web/tests/claude.test.mjs`;
  - `web/views/instrument.js` (`promptText()` only);
  - `tools/write_context.py`.

**Interface:** `buildPrompt({..., execLines = []})`. `claude.js` must not import `tips.js` (no cycle).

**Changes**
- **The profile line:** spec §5.6, read from `settings.cfd_ok` and `settings.max_lev`.
- **After the plan section:** when `execLines.length`, push `""`, „Cum aș executa-o la XTB (sfaturile aplicației):” and the lines.
- **Size lines:**
  - crypto: „- Mărime teoretică (la XTB: doar CFD): ~{qty} …”;
  - `stock_ro`: „- Mărime teoretică (nu se poate la XTB): ~{qty} …”.

  Keep the substrings the existing tests pin („~0,0042 unități”, „cantitatea ar ieși sub 0,0001 unități”).
- **`instrument.js promptText()`:** passes `execLines: tips.promptLines(tips.instrumentTips(v.inst, ctx, v.kbx), ctx, v.kbx)`.
- **`tools/write_context.py`:**
  - add the static section „## Cum tranzacționez la XTB” with the bullets of spec §5.6;
  - keep line 17's „fără levier și fără CFD-uri”;
  - no settings values.

- [ ] **Step 1: Write the failing tests** (`web/tests/claude.test.mjs`):
  - **Replace** the test "the profile mentions crypto bought directly" with:
    - default settings → the prompt contains „doar acțiuni și ETF-uri reale, fără levier și fără CFD-uri (la XTB, crypto există doar ca CFD), stil swing”, and not „cumpărat direct”;
    - `{cfd_ok: true, max_lev: 1.5}` → contains „CFD-uri doar când trec verificările aplicației, cu expunere de cel mult 1,5 ori contul”.
  - **`execLines`:** `["- Levier: nu am nevoie."]` → contains „\nCum aș executa-o la XTB (sfaturile aplicației):\n- Levier: nu am nevoie.”. Without it, the header is absent.
  - **BTC-EUR (crypto):** contains „Mărime teoretică (la XTB: doar CFD)” and still „~0,0042 unități”.
  - **Unchanged:** every existing assertion („~1,29 acțiuni”, „$178,54 / 162,31 €”, and the non-tradable line).
- [ ] **Step 2: Implement; run** `node --test "web/tests/*.test.mjs"` (pass).
- [ ] **Step 3: Check.**
  - Run `.venv/Scripts/python.exe tools/write_context.py`. „Context pentru Claude.md” has the new section. It is gitignored: do not commit it.
- [ ] **Step 4: Commit.** `feat(web): execution tips in the Claude prompt and a corrected profile line; context template section`

---

### Task E11: Engine fields (inside T13) and fixtures

**Depends on:**
- **T12:** merged (`m1-t12` after its review).
- **T13:** this task **is part of** T13's implementation (amended by E0). Do it on the T13 branch.
- **M3 T4:** merged (`calendar.py`).
- **M3 T9:** for the real data wiring (`calendar` argument, EU lookup, summary marks).
- **M2 T9:** none.

**Files:**
- Modify (T13): `engine/trader/pipeline.py`, `engine/trader/output.py`, `engine/trader/jobs.py`, `engine/tests/test_pipeline.py`.
- Modify (M3 T9): `engine/trader/jobs.py` (calendar and EU lookup), `engine/trader/notify.py` (`format_daily_summary` marks), `engine/tests/test_notify.py`.
- Modify (now): `web/dev/make_fixtures.py`.

**Steps** (T13 and M3 T9 parts: exactly the E0 amendment texts)

- [ ] **Step 1: T13 tests** (E0 Step 2 list) → implement `pass2(…, calendar=None)`, the payload fields and the `top` fields.
- [ ] **Step 2: M3 T9 tests.**
  - With a fake `earnings_window` returning `{"T0": date}` and a fake `fetch_week` returning one USD impact-3 event today, the deep job's T0 inst file has `earnings_date` and both flags.
  - When the Nasdaq fetch fails, every US stock has `earnings_checked: false`.
  - A `stock_eu` top row gets a `yf_next_earnings` date (fake), and its flag is consistent after the re-run.
  - `format_daily_summary` with crypto and BVB picks contains „(la XTB: doar CFD)” and „(nu la XTB)”.
- [ ] **Step 3: `make_fixtures.py`** (can be done now).
  - Compute the generation date `D` (Europe/Bucharest).
  - Rows with `flags` `earnings` get `earnings_date = D + 5`, `earnings_checked = true`, and the flag text „Rezultate financiare în 5 zile: prețul poate sări”. Others get `earnings_date = D + 40`, `checked: true` for stocks, and null/false for the other classes.
  - Add `volatil` when `atr / last > 0.05`.
  - Force `^GSPC` to `B`, with a plan.
  - Write `top[].ap`, `ed` and `ek`.
  - Run it, then `node --test "web/tests/*.test.mjs"` (pass).
- [ ] **Step 4: Commit** (on the T13 branch). `feat(engine): earnings date and ATR % in the scan output for the execution tips`. Then, on M3 T9's branch: `feat(engine): earnings and macro calendar into the deep scan; summary marks for non-XTB picks`.

---

### Task E12: Scorecard probation wiring

**Depends on:** M3 T9 (writes `/data/scorecard.json`) and M3 T10 (adds `api.getScorecard()`), plus E6 and E7.
- **T12:** none.
- **T13:** none.
- **M2 T9:** none.

**Files:**
- Modify: `web/views/instrument.js` (`render()` only), `web/views/azi.js` (data loading only).
- Test: `web/tests/tips.test.mjs`.

**Changes**
- When `typeof api.getScorecard === "function"`, load it in parallel (never blocking), set `ctx.scorecard`, and re-render the exec card and Azi's lines.
- A missing scorecard, or `by_class[cls].avg_r === null`, fails `probation` (already in E4).

- [ ] **Step 1: Write the test.** Using the M3 T6 scorecard shape, `{trades: 34, avg_r: 0.12, by_class: {stock_eu: {n: 34, win_rate: 0.45, avg_r: 0.12}, stock_us: {n: 5, win_rate: 0.4, avg_r: null}}}`:
  - ex10 → `thr` 0.04, and `probation` passes;
  - the same with ex1 opted in and not fitting → `probation` fails with `label_ro` containing „5 tranzacții”.
- [ ] **Step 2: Implement; run** (pass).
- [ ] **Step 3: Commit.** `feat(web): scorecard by class feeds the leverage probation`

---

### Task E13: Visual QA and moving the CSS

**Depends on:** E6–E10.
- **T12:** none; the screens show its outputs as they are.
- **T13:** real data when available; otherwise the fixtures.
- **M2 T9:** runs **with** it. Land the tips first, or reshoot after they land.

**Files:**
- Modify:
  - `web/styles.css` (move the tips CSS under T9's markers);
  - `web/views/instrument.css`, `web/views/pozitii.js` (STYLES), `web/views/invata.js` (`LEARN_CSS`), and the `setari.js` styles: remove the moved rules.

- [ ] **Step 1: Take Playwright screenshots** at 390×844 and 1440×900 of:
  - `#/i/NVDA` (Example 1, with the earnings flag removed, through a local fixture tweak);
  - `#/i/ETH-USD` (2), `#/i/TLV.RO` (3), `#/i/%5EGSPC` (4; ^GSPC forced to CUMPĂRĂ; `router.href` encodes the caret), `#/i/AMD` (5b, not held), `#/i/TSLA` (6b);
  - a 10b-like state (positions worth 600 €, an EUR stock with a tight stop);
  - Azi with tips; Poziții with tips;
  - the Setări CFD sheet open;
  - `#/invata/executie`.
- [ ] **Step 2: Check each one:**
  - no console errors, no horizontal overflow;
  - tap targets ≥ 44 px;
  - Romanian numbers;
  - diacritics; „stop-ul” spelling;
  - the „Important” label on avertisment tips;
  - checklist icons with sr-only text;
  - `lang="en"` on Buy Limit and Sell Stop;
  - an open „Calculul” survives typing in the calculator;
  - the exec card is not `aria-live`.
- [ ] **Step 3: Fix the issues** (one commit per view), then shoot again.
- [ ] **Step 4: Commit.** `chore(web): visual QA of the execution tips; tips CSS moved into styles.css`

---

### Task E14 (optional): Top chips

**Depends on:** E3.
- **T12 / T13 / M2 T9:** none (if T9 is running, coordinate the `top.js` legend).

**Files:**
- Modify: `web/views/top.js`, `web/tests/top.test.mjs`.

**Change:** `instrumentRow()` adds a chip next to `flagChip("not_tradable", …)`:
- „prin ETF” when `kb.proxies[row.s]`;
- „nu la XTB” for `stock_ro`;
- „doar CFD” for crypto.

`openHelp()` gains the three entries. Export `export function vehicleChip(row, kbx)` → label | null.

- [ ] **Step 1: Write the test.** `vehicleChip({s: "^GSPC", c: "index", tr: false}, kbx)` „prin ETF”; `({s: "TLV.RO", c: "stock_ro"})` „nu la XTB”; `({s: "ETH-USD", c: "crypto"})` „doar CFD”; `({s: "NVDA", c: "stock_us"})` null.
- [ ] **Step 2: Implement; run** (pass).
- [ ] **Step 3: Commit.** `feat(web): Top chips for how an instrument trades at XTB`

---

## Final verification (after E10; again after E11–E13)

- [ ] `.venv/Scripts/python.exe -m pytest engine/tests -q` → all pass (the m3-t6 cross-checks skip until it merges).
- [ ] `node --test "web/tests/*.test.mjs" "functions-lib/*.test.mjs"` → all pass.
- [ ] `grep -rn "stopul\|câștig sigur\|profit garantat\|fără risc" engine/trader/knowledge/execution.json web/lib/tips.js` → nothing.
- [ ] Open the app locally on the fixtures and walk spec §3.9's examples. For each, compare the leverage block, the steps and the size line with the spec texts.
- [ ] Confirm in xStation before shipping the copy marked „verifică în xStation” (spec Appendix A notes). Record the labels in the kb, or fix the copy:
  - the expiry option for „valabil doar azi”;
  - the volume and value fields in the CFD order window;
  - the label of the CFD close action;
  - the BVB broker wording.

## Amendments from review (round 1, E4–E7)

- **The halved size is the correct size.** When `size.half` is set, the leverage answer is about `min(ideal_qty, half_qty)` (`wantedSize` in `tips.js`): „no need” when the free cash buys it, else the gates and POATE price the CFD on it (calculation, lines, steps). `numbers.ideal_qty`, `V`, `pct_acc`, `loss` and `fits` of the answer are then the half's; `size.fits` stays the ideal's (the calculator banner and the Azi leverage line read it). `total_risk` and `theme_risk` keep the ideal loss (spec §3.4). The §3.9 fixture carries both (`expect.lev` for ex6 and ex6b); ex6 is „no need” now, and tests that need its gates tie up the cash (`tied`).
- „No need” is not claimed while `freeCash().missing` is not empty; the `portfolio` gate says so. A quantity of 0 is blamed on its cause: the risk („tiny”), the free cash („nofree”) or the halving (`TXT.size.halfzero`).
- A held position in the candidate's own symbol counts as ρ = 1 in the theme gate (its risk is added, the symbol named); `recommendedSize` still does not halve for it (`deja_detinut` is the tip).
- An earnings date before today is ignored (`earningsDate`): the next `live.earnings` entry, else unknown.
- The calculator keeps its update in `v.recalc` and follows the store and `v.redrawExec`, so it and the card show one size (E6).
- The size line of Azi is worded „Azi mai bine aștepți…” whenever the market is in PERICOL (`moodOf`), whatever the reason of the halving.

## Hand-off notes from E1 (binding for E3–E5)

- **No "după după".** When the open time is unknown, `orderSteps` replaces the whole span „după {open30} (ora României)” with `steps.real.buy_no_time`, not just „{open30} (ora României)”. Add a test with an unknown exchange that checks the step contains „după prima jumătate de oră de la deschidere” and never contains „după după”.
- **The ritm title** „{n_poz} în 7 zile” renders as 7 words when n = 20 („20 de poziții noi în 7 zile”). Reword it in tips.js, or in execution.json with a matching test, so that rendered titles keep to 6 words.
- **Fragments not in execution.json:** {raise} „ sau îl ridici la {sell_stop}”, {level_part}, {market} „Bursa americană / Bursa din {city_ro}”, and the words „necunoscut” and „în curând”. Define them in tips.js, or add them to execution.json and update test_knowledge in the same commit.
- **Severity is stored once in the file.** `rezultate` is stored as 'avertisment' and `risc_total` as 'atenție'. tips.js switches the severity by date (rezultate) and by risk level (risc_total).
- **cont_vechi** has `lesson: null` and `href: "#/setari"`.
- **Cross-checks after m3-t6 merges:** gate them on `pytest.importorskip("trader.paper")` and read config.PAPER_* directly, so that a renamed constant fails instead of skipping (from the E1 review).

## Hand-off notes from E3 (binding for E4–E5)

- **`fits` comes from the size.** `recommendedSize()` also returns `fits` = `fit_qty ≥ ideal_qty`.
  - `fit_qty` already counts the FX conversion fee, the local buy tax and `thresholds.fit_share` (J2). `fit_share` is applied there once and never above 1.
  - E4 sets `numbers.fits = size.fits` and decides NU_E_NEVOIE and the `risk_fits` sentence on it. Do not recompute spec §3.4's `V ≤ fit_share × free`, and do not apply `fit_share` again. That formula leaves out the fee and the tax, so it would say „încape în banii tăi liberi” while the size and the steps buy less. Example: SHEL.L with 170 € free has V 169,78 € ≤ 170 €, but `fit_qty` 5,46 < `ideal_qty` 5,51 and `limited_by` is „cash”.
  - E5's Azi line „Nu încape tot: cumperi mai puțin” reads the same field.
- **BVB holdings are not in the XTB account.** `freeCash()` leaves out positions of class stock_ro, and positions with a `.RO` symbol when their row is missing. XTB has no BVB shares (§2.2 `veh_bvb`, §2.13), and `settings.account` is the XTB account (§4.4).
  - They count in none of `real_open`, `cfd_margin` or `missing`, so the free cash, `fit_qty` and `exposure` ignore them.
  - A position saved with `vehicle: "cfd"` stays a CFD whatever its class, in §2.13's order.
  - **`cont_vechi` (E5)** compares `freeCash().real_open` with the account. So it never asks the owner to add BVB holdings to `settings.account`, which would raise the 1% risk base of every XTB trade.
  - **„Cu mai puține poziții deschise…” (E4, `fewer`):** add it only when XTB positions tie up cash (`real_open + cfd_margin > 0`), not whenever `ctx.positions` is non-empty. Closing a BVB holding frees no XTB cash.
  - **`heldRisk()` counts every position, BVB included.** `risc_total`, `fara_stop`, the theme risk and `ritm` cover all the owner's positions, wherever they are held. A BVB holding without a `latest.instruments` row is not in `missing`, but it makes `open_risk_acc` null, so the `portfolio` gate still fails closed.
