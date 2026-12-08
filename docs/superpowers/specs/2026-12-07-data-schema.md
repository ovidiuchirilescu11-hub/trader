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
    "l": 138.4, "ch": 2.1, "rr": 2.2, "hl": "Engulfing pe suport · trend în sus · câștig/risc 1:2,2",
    "plan": {"e": 138.4, "ea": null, "s": 129.9, "t1": 156.8, "t2": 165.0},
    "flags": ["earnings"]
  }],
  "instruments": [{
    "s": "NVDA", "n": "Nvidia", "c": "stock_us", "x": "US", "cur": "USD", "l": 138.4, "ch": 2.1,
    "v": "B", "sc": 82, "cf": "R", "tr": true, "lq": true, "sp": [131.2, "… 30 closes"], "d": "2026-12-04"
  }],
  "counts": {"total": 2043, "analysed": 1987, "buy": 132, "sell": 210},
  "errors": {"XYZ": "no data"}
}
```

- `fx`: units of each currency per 1 EUR. Prices of `.L` instruments are in pence (`cur: "GBp"`): divide by 100 for GBP.
- `top`: at most `TOP_N` (50) rows, already ranked (rank_value desc), only tradable + liquid + verdict B.
- `instruments`: every instrument in the universe, including FĂRĂ ANALIZĂ ones (`sc` = null, `cf` = "").
- `d`: date of the last daily bar (exchange-local), used for staleness.

## `web/data/inst/<slug>.json`

`slug`: `^` → `IDX_`, `=` → `_`, other characters kept (`^GSPC` → `IDX_GSPC`, `GC=F` → `GC_F`).

```json
{
  "schema": 1, "generated_at": "…",
  "symbol": "NVDA", "name": "Nvidia", "class": "stock_us", "currency": "USD", "exchange": "US",
  "tradable": true, "liquid": true,
  "last": 138.4, "chg_pct": 2.1, "atr": 4.2,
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
    "headline_ro": "Engulfing de cumpărare · trend în sus · câștig/risc 1:2,2"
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

Copies of `engine/trader/knowledge/*.json`, made by the deep job.

## Live data (M3) — `GET /api/live`

Returns the `live:bundle` KV value; locally it is `var/live.json`. Shape (M3 fills it):

```json
{"schema": 1, "updated_at": "…", "radar": [], "market": [], "news": [], "calendar": [], "earnings": [], "mood": {}, "meta": {}}
```

The web app must treat a missing or empty live bundle as "not available yet".

## Owner state — `GET/PUT /api/state`

PUT sends the header `X-Base-Updated-At: <updated_at last seen>`.
- On success: `{"ok": true, "updated_at": "…"}`.
- When the stored doc changed meanwhile: 409 `{"error": "conflict", "state": <stored doc>}`. The client merges its pending changes and retries once:
  - positions by id, local wins;
  - local deletions kept;
  - stars as a union minus local un-stars;
  - settings local.
- A request without the header is accepted.

Validation: v === 1; settings object; positions objects with string id/symbol, finite entry/qty, stop finite|null, optional t1 finite|null (the remaining first target; null after the partial profit is taken), date string; stars ≤ 500 strings; no unknown keys.

```json
{"v": 1, "settings": {"account": 1000, "currency": "EUR", "risk_pct": 1.0,
                      "alerts": {"telegram": true, "quiet_from": "00:00", "quiet_to": "07:00", "types": ["entry", "stop", "target", "move", "news", "event", "trend"]}},
 "positions": [{"id": "p1", "symbol": "ASML.AS", "entry": 1180.0, "qty": 0.5, "date": "2026-12-01", "stop": null, "t1": 1260.0}],
 "stars": ["NVDA", "GC=F"], "updated_at": "…"}
```

PUT replaces the whole document (max 100 KB). The server validates the types and rejects unknown top-level keys.
