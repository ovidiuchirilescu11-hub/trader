# TRADER data schema (engine → web), schema version 1

All files are UTF-8 JSON, written compact (`separators=(",", ":")`, `ensure_ascii=False`). NaN/inf are written as `null`. Times are epoch seconds UTC (for daily bars: midnight UTC of the session date) unless named `*_at`, which are ISO-8601 UTC strings (`2026-12-07T21:35:12Z`). Prices keep 6 significant digits. Percent values are plain percentages (`2.1` means +2.1%).

Codes used in compact lists:
- verdict `v`: `B` CUMPĂRĂ, `W` AȘTEAPTĂ, `S` VINDE, `N` FĂRĂ ANALIZĂ
- confidence `cf`: `R` ridicată, `M` medie, `S` scăzută, `""` none
- class `c`: `stock_us stock_eu stock_ro etf index commodity forex crypto`
- trend values: `1` up, `-1` down, `0` range

## `web/data/latest.json`

```json
{
  "schema": 1,
  "generated_at": "2026-12-07T21:35:12Z",
  "mood": {"level": "PRUDENȚĂ", "text_ro": "…", "drivers": ["S&P 500 −0,4% azi", "VIX 22,2"]},
  "fx": {"EUR": 1.0, "USD": 1.087, "GBP": 0.86, "CHF": 0.94, "SEK": 11.3, "PLN": 4.25, "RON": 5.347, "NOK": 11.6},
  "markets": [{"s": "^GSPC", "n": "S&P 500", "l": 7297.1, "ch": -0.42, "tr": 1, "sp": [7210.2, "… 30 closes"]}],
  "top": [{
    "s": "NVDA", "n": "Nvidia", "c": "stock_us", "cur": "USD", "v": "B", "sc": 82, "cf": "R",
    "l": 138.4, "ch": 2.1, "rr": 2.2, "hl": "Engulfing pe suport · trend în sus · risc/câștig 1:2,2",
    "plan": {"e": 138.4, "ea": null, "s": 129.9, "t1": 156.8, "t2": 165.0},
    "flags": ["earnings"],
    "ap": 2.93, "ed": "2026-12-13", "ek": true
  }],
  "instruments": [{
    "s": "NVDA", "n": "Nvidia", "c": "stock_us", "x": "US", "cur": "USD", "l": 138.4, "ch": 2.1,
    "v": "B", "sc": 82, "cf": "R", "tr": true, "lq": true, "sp": [131.2, "… 30 closes"], "d": "2026-12-04"
  }],
  "counts": {"total": 2043, "analysed": 1987, "buy": 132, "sell": 210},
  "errors": {"XYZ": "no data"}
}
```

- `ap`: ATR as % of the close (2 decimals). `ed`/`ek`: the next earnings date (exchange-local ISO) or null, and whether the lookup covered 28 days (`ed` null + `ek` true = none within 28 days; `ek` false = unknown). From the execution-tips plan.

- `fx`: units of each currency per 1 EUR. Prices of `.L` instruments are in pence (`cur: "GBp"`): divide by 100 for GBP.
- `top`: at most `TOP_N` (50) rows, only tradable + liquid + verdict B, already ranked: by rank_value desc, with at most 4 of the first 10 from one class (spec §8). The picks that rule holds back follow the first 10, in rank_value order with the other rows after them, so the list as a whole is not in rank_value order.
- `instruments`: every instrument in the universe, including FĂRĂ ANALIZĂ ones (`sc` = null, `cf` = ""). An instrument without a file in `inst/` has the reason in `errors` (a deep run deletes the file of an instrument it could not write anew, so a page never shows an older day's advice).
- `lq`: false only when the median traded value of the last 20 days, in EUR, is under the class's floor. An instrument without that value (no data, too few bars) or without a EUR rate is not judged: true. The instrument file's `liquid` is the same value.
- `d`: date of the last daily bar (exchange-local), used for staleness.

## `web/data/inst/<slug>.json`

`slug`: `^` → `IDX_`, `=` → `_`, other characters kept (`^GSPC` → `IDX_GSPC`, `GC=F` → `GC_F`).

```json
{
  "schema": 1, "generated_at": "…",
  "symbol": "NVDA", "name": "Nvidia", "class": "stock_us", "currency": "USD", "exchange": "US",
  "tradable": true, "liquid": true,
  "last": 138.4, "chg_pct": 2.1, "atr": 4.2, "earnings_date": "2026-12-13", "earnings_checked": true,
  "bars": {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []},
  "overlays": {"ema20": [], "ema50": [], "ema200": [], "bb_up": [], "bb_lo": [], "st": [], "st_dir": [], "ich_a": [], "ich_b": []},
  "panes": {"rsi": [], "macd": [], "macd_signal": [], "macd_hist": []},
  "levels": {
    "zones": [{"lo": 130.4, "hi": 132.4, "touches": 4, "kind": "S"}],
    "fib": {"start": [1764547200, 104.2], "end": [1770000000, 157.0], "dir": 1,
            "levels": {"23.6": 144.5, "38.2": 136.8, "50": 130.6, "61.8": 124.4, "78.6": 115.5, "127.2": 171.4, "161.8": 189.6}},
    "pivots": {"P": 0, "R1": 0, "R2": 0, "R3": 0, "S1": 0, "S2": 0, "S3": 0, "CR1": 0, "CR2": 0, "CR3": 0, "CR4": 0, "CS1": 0, "CS2": 0, "CS3": 0, "CS4": 0},
    "prior": {"pdh": 0, "pdl": 0, "pdc": 0, "pwh": 0, "pwl": 0, "pwc": 0, "pmh": 0, "pml": 0, "pmc": 0, "h52": 0, "l52": 0, "round_above": 0, "round_below": 0}
  },
  "figures": [{"kind": "double_bottom", "name_ro": "Dublu fund", "dir": 1, "state": "confirmed",
               "points": [[1764547200, 100.0], [1765152000, 110.0], [1765756800, 100.2]],
               "neckline": [1764547200, 110.0, 1766361600, 110.0], "line2": null, "target": 120.0}],
  "divergences": [{"kind": "div_rsi_bull", "label_ro": "Divergență pozitivă RSI", "a": [1764547200, 80.0], "b": [1767225600, 79.0]}],
  "markers": [{"t": 1767225600, "kind": "candle", "id": "engulfing_bull", "label": "Engulfing de cumpărare", "dir": 1}],
  "mtf": {"W": 1, "D": 1},
  "advice": {
    "verdict": "CUMPĂRĂ", "score": 82, "confidence": "ridicată", "total": 0.071,
    "reasons_for": [{"signal_id": "cdl_engulfing_bull", "family": "candles", "direction": 1, "value": 0.03,
                     "label_ro": "Engulfing de cumpărare", "sentence": "Pe Nvidia, după „Engulfing de cumpărare”, …",
                     "stats": {"n": 38, "n_eff": 3.8, "win": 0.6, "win_raw": 0.61, "base": 0.54, "edge": 0.06, "avg_ret": 0.012, "t": 2.3, "label": "credibil"}}],
    "reasons_against": [],
    "plan": {"entry": 138.4, "entry_alt": null, "stop": 129.9, "t1": 156.8, "t2": 165.0, "rr1": 2.2, "rr2": 3.1,
             "risk_per_unit": 8.5, "currency": "USD", "notes_ro": []},
    "sell_note_ro": null,
    "risk_flags": [{"code": "earnings", "text_ro": "Rezultate financiare în 5 zile: prețul poate sări"}],
    "rank_value": 0.15,
    "headline_ro": "Engulfing de cumpărare · trend în sus · risc/câștig 1:2,2"
  },
  "signals": [{"id": "cdl_engulfing_bull", "family": "candles", "dir": 1, "label_ro": "Engulfing de cumpărare",
               "active": true, "last_seen": 1767225600, "sentence": "…", "stats": {"n": 38, "…": "same keys as above"}}]
}
```

- `bars`: the last 400 daily bars. Overlays and panes are aligned index-by-index with `bars.t`.
- `figures`: at most 3 per instrument, chosen by `display_figures`. `neckline` is the upper boundary of a triangle, rectangle or flag, and the neckline of a double top/bottom or H&S. `line2` is the lower boundary of a triangle, rectangle or flag, and null otherwise. Both are `[t0, p0, t1, p1]`.
- `markers`: only within the bars window. `kind` ∈ `candle | figure | divergence | structure`. `id` is the registry signal id without the `cdl_` prefix for candles, the figure kind for figures, and the signal id otherwise.
- `signals`: every registry signal that fired at least once on this instrument, sorted by family then |edge| desc. `active` = fired on the last bar (candles/figures: last 2 bars).
- For FĂRĂ ANALIZĂ instruments: `advice` = `{"verdict": "FĂRĂ ANALIZĂ", "score": null, "confidence": "", "reasons_for": [], "reasons_against": [], "plan": null, "risk_flags": [], "headline_ro": "Date insuficiente pentru analiză"}`. `signals`, `figures`, `divergences` and `markers` are empty lists. `levels.zones` may be empty and `fib` null.

## `web/data/kb/*.json`

Written by the deep job: copies of `engine/trader/knowledge/*.json`, the signal registry and the measured class rates.

- `execution.json`: XTB facts (dated) and the Romanian execution tips, lessons and leverage texts (tips plan E1).
- `registry.json`: `[{"id": "cdl_hammer", "family": "candles", "direction": 1, "label_ro": "Ciocan"}]`, every signal of the registry in its order, the candle patterns in the candle module's order. It lists the neutral candle patterns too (`direction` 0, such as `cdl_doji`): they are not signals, but Învață shows them.
- `stats.json`: `{"cdl_hammer": {"stock_us": {"n": 412, "n_thin": 160, "win": 0.56, "base": 0.53, "edge": 0.03, "label": "slab"}}}`, what each signal did per asset class over the next 10 days (PRIMARY_H), from the day's class pools. `win` is the pooled win rate as observed, not shrunk (a win is a move the signal's way: a rise, or a fall for a bearish signal); `base` is `exp_wins / n`, how often the same instruments moved that way after any day; `edge` = `win − base`; `label` (`credibil`, `slab`, `zgomot`) has validation's thresholds, read on `n_thin`, the edge and the t of the pooled returns against the class's baseline. A class where the signal never fired is left out. Not the same as an instrument file's `stats`, whose `win` is shrunk and whose `base` is that instrument's own rate.

## Live data (M3) — `GET /api/live`

Returns the `live:bundle` KV value; locally it is `var/kv/live__bundle.json` (every key is a file there: `:` is spelled `__`). Shape (M3 fills it):

```json
{"schema": 1, "updated_at": "…", "radar": [], "market": [], "news": [], "calendar": [], "earnings": [], "mood": {}, "meta": {}}
```

The web app must treat a missing or empty live bundle as "not available yet". When the bundle holds `intra` (`{symbol: {t, o, h, l, c, v}}`, 15m bars), the local server leaves it out of `GET /api/live`; `GET /api/intra?s=SYM` answers with that symbol's bars, 400 `{"error": "lipsește simbolul (s)"}` without `s` and 404 `{"error": "fără date"}` when there are none (the intraday charts themselves come from `GET /api/quote`). Locally `GET/PUT /api/state` keep the owner state under the key `state:owner`; a state that exists but cannot be read is 503 `{"error": "Starea ta (pozițiile, stelele și setările) nu poate fi citită acum, așa că nu am schimbat nimic. Încearcă din nou peste un minut."}`, never the default state.

## What the jobs write (M3 T9)

- `web/data/scorecard.json` (nightly, a run that is not over the failure share): `{"schema": 1, "generated_at": "…", ...paper.scorecard(ledger, ^GSPC)}`, among it `trades`, `avg_r`, `by_class` (`{cls: {n, win_rate, avg_r}}`), `equity`, `bench`, `recent`, `skipped`, `short_term`.
- KV `scan:plans` (nightly; the crypto job refreshes its crypto, forex and commodity rows): `{"date": "<the run's date>", "top": [<latest.top rows>], "plans": {symbol: {"s", "n", "c", "cur", "plan": {"e", "ea", "s", "t1", "t2"} | null, "atr", "last", "prev_close", "verdict": "CUMPĂRĂ", "conf": "ridicată", "sc": 71, "zones": [{lo, hi, touches, kind}], "stats": {signal_id: [n, n_eff, win, win_raw, base, edge, avg_ret, t, "c"|"s"|"z"]}}}, "stats": <the object of kb/stats.json>}`. `plans` covers the top, the market strip, and the symbols of the owner's positions and stars and of the open and pending paper trades, as far as they were analysed. A row's `stats` is what the nightly consultant took for that instrument (the signal statistics after the blend with the class pool), written by `pipeline.stats_to_json` and read back by `pipeline.stats_from_json`; it keeps only the signals with a positive edge, the only ones that vote, and it is missing for an instrument that was not analysed. The radar rebuilds the provisional verdict from it, so the provisional verdict of a symbol equals its nightly verdict on the same closed bars; a row without `stats` gets no provisional verdict. The top-level `stats` (the class statistics) is no longer read by the radar.
  When the owner's state or the ledger cannot be read, the symbols the previous `scan:plans` carried for them (its rows that are neither in its top nor in the market strip) stay; if that `scan:plans` cannot be read either, it is not rewritten.
- KV `inst:grp:0` … `inst:grp:15` (the crypto job, `CRYPTO_GROUPS` = 16): `{symbol: <the instrument file>}`, the symbols of the `fx_crypto` universe sorted and dealt round-robin (an instrument file is about 125 KB, so a group is about 500 KB); KV `inst:index`: `{symbol: group number}`.
- KV `paper:ledger` (nightly; its `queue_bar` is the newest closed daily bar of the US stocks at the scan that last queued picks, and a scan on the same or an older bar queues none), and the paper events of the night in `live:bundle.radar` (never `urgent`, `held` and `starred` false).
- Telegram: only GitHub Actions sends (the nightly summary and the radar's alerts); a job on the laptop gets a bot with no token unless it is run with `--telegram`.

## Live prices (M3 T10a) — `GET /api/quote`, `GET /api/quotes`

Both come from Yahoo's chart API (`query1.finance.yahoo.com/v8/finance/chart/SYM`), fetched server-side: by the Cloudflare Functions `functions/api/quote.js` and `quotes.js` (code in `functions-lib/quote.js`), and on the laptop by `engine/trader/serve.py`. `engine/tests/fixtures/yahoo_chart_cases.json` holds both to the same answers.

- Both sit behind the auth middleware: 401 without a session.
- Answers are kept 60 s on the server. The browser never stores them (`Cache-Control: no-store`), and neither does the service worker (`NEVER` in `web/sw.js`).
- A symbol must match `^?[A-Z0-9][A-Z0-9.=-]{0,19}` (the universe's spellings). Anything else is 400 `{"error": "Simbol invalid."}`.

`GET /api/quote?s=SYM&i=INTERVAL` gives one symbol's bars, at most the 400 most recent. Each interval asks Yahoo for its own range: `1m` → `1d`, `5m` → `5d`, `15m` → `1mo`, `1d` → `1y`, `1wk` → `5y`. Another interval is 400 `{"error": "Interval invalid: alege 1m, 5m, 15m, 1d sau 1wk."}`.

```json
{"t": [1796741940], "o": [130.38], "h": [130.81], "l": [130.15], "c": [130.7696], "v": [1032952],
 "last": 131, "last_t": 1796742130, "ch_pct": 0.1, "delayed_min": 0, "src": "yahoo"}
```

- `t`: the start of each bar, in epoch seconds. Intraday bars start on multiples of the step in UTC; `1d` bars at midnight UTC of the exchange date; `1wk` bars on that date's Monday.
- Prices keep 7 significant digits. Volumes are whole.
- `last` / `last_t`: the last price and when it traded (epoch s). The app labels a price whose `last_t` is older than `delayed_min` + 5 minutes as „ultimul preț: <zi, oră>” (a closed market), never „live”.
- `ch_pct`: the day change in percent, with 2 decimals, or null.
- `delayed_min`: how late Yahoo shows that exchange. It is 0 for US exchanges, crypto and currencies; 10–20 for futures and most of Europe and Asia; 15 when unknown.

`GET /api/quotes?s=A,B,C` serves the live status lines. It takes at most 20 symbols and asks for each only once; more is 400 `{"error": "Cel mult 20 de simboluri odată."}`. The keys follow the order asked, and a symbol that could not be priced is left out:

```json
{"GC=F": {"last": 3808.7, "t": 1796741547, "ch_pct": 0.63, "delayed_min": 10}}
```

A failure is 503 `{"error": "Prețul live nu e disponibil acum. Încearcă din nou peste un minut."}`. That covers Yahoo down or slower than 10 s, an answer that is not a chart, or no symbol priced at all. Yahoo's own text is never passed on.

## Owner state — `GET/PUT /api/state`

PUT sends the header `X-Base-Updated-At: <updated_at last seen>`.
- On success: `{"ok": true, "updated_at": "…"}`.
- When the stored doc changed meanwhile: 409 `{"error": "conflict", "state": <stored doc>}`. The client merges its pending changes and retries once:
  - positions by id, local wins;
  - local deletions kept;
  - stars as a union minus local un-stars;
  - settings: per key (account and currency together); local wins only for keys changed here; for cfd_ok/max_lev/cfd_ok_at the safer value wins when both changed.
- A request without the header is accepted.

Validation: v === 1; settings object (the optional keys below are checked when present; other settings keys are kept as they are); positions objects with string id/symbol, finite entry/qty, stop finite|null, optional t1 finite|null (the remaining first target; null after the partial profit is taken), optional vehicle "real"|"cfd", date string; stars ≤ 500 strings; no unknown keys.

```json
{"v": 1, "settings": {"account": 1000, "currency": "EUR", "risk_pct": 1.0,
                      "alerts": {"telegram": true, "quiet_from": "00:00", "quiet_to": "07:00", "types": ["entry", "stop", "target", "move", "news", "event", "trend"]}},
 "positions": [{"id": "p1", "symbol": "ASML.AS", "entry": 1180.0, "qty": 0.5, "date": "2026-12-01", "stop": null, "t1": 1260.0}],
 "stars": ["NVDA", "GC=F"], "updated_at": "…"}
```

PUT replaces the whole document (max 100 KB). The server validates the types and rejects unknown top-level keys.

settings.account is the total value of the XTB account: cash plus real positions at their current value.

### Optional owner settings (execution tips)

Every key below is optional: absent = default. Only the web app applies the defaults (`tips.execSettings()`); they are never written into the default document above, and the client's `normalize()` never inserts a missing key. The cloud Functions, the local server and the client check these keys with the same rules (`engine/tests/fixtures/owner_state_cases.json`).

| Key | Type / allowed | Default (absent) | Meaning |
|---|---|---|---|
| `settings.cfd_ok` | boolean | false | the owner accepts that a CFD may be shown as a variant |
| `settings.max_lev` | number 1, 1.5 or 2 (not a boolean) | 1 | cap on total exposure (all positions ÷ account); 1 while cfd_ok is not true |
| `settings.acc_ccys` | list of 1–8 distinct codes from EUR USD RON GBP CHF PLN SEK NOK | ["EUR", "USD"] | the XTB (sub)accounts held |
| `settings.first_trade` | date `YYYY-MM-DD` (a real calendar day) | none | the earliest date of any position saved in the app |
| `settings.cfd_ok_at` | date `YYYY-MM-DD` (a real calendar day) | none | when CFDs were last switched on (the 7-day cooling-off) |
| `positions[].vehicle` | "real" or "cfd" | real | "cfd" for a CFD position (crypto is a CFD by class anyway) |

Merge, when both sides changed a key since the document the pending changes started from: cfd_ok is true only if both are true; max_lev takes the lower value; cfd_ok_at takes the later date. After the per-key pass, cfd_ok_at is deleted whenever the merged cfd_ok is not true. account and currency count as one key, because an amount only means something in its currency: when either changed on this device, both keep this device's values; otherwise both take the server's. Pending changes kept from before the merge bookkeeping existed still take this device's settings as a whole.
