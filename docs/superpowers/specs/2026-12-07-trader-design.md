# TRADER: design spec

Date: 2026-12-07 · Status: approved (the owner delegated every decision: "ia tu ce e mai bine, merg pe recomandarile tale")

## 1. Purpose

TRADER is a personal market-analysis and advice app for one Romanian retail trader who is a beginner. It scans every liquid instrument the owner can trade, runs every mainstream form of technical analysis plus news and macro events, checks each signal against its own history, and says in plain Romanian **what to do now**. That means what to consider buying, with a full plan, what to do with the positions already held, and what to avoid. It runs online for free and is usable on the phone (an installable web app) and on the laptop (an app window).

The app advises; it never trades. The broker is XTB, where execution is manual: real stocks and ETFs first, no leverage. The default style is swing trading on daily candles (weekly for trend, 4h/1h/15m for timing). A 15-minute radar handles timing and urgent changes.

The trust model: every recommendation shows the measured historical behaviour of its signals, and the app keeps a scorecard, visible to the owner, of all its own recommendations (paper trading). Credibility comes from evidence, not claims.

UI language: Romanian with diacritics. Code, comments and docs: English.

## 2. Users, devices, accounts

- One user. Phone: browser PWA ("Adaugă pe ecranul principal"). Laptop: the same site in an Edge app window, launched from a `TRADER` shortcut inside `Desktop\TRADER` (no Desktop/Start menu icons; this is the owner's stated preference).
- The owner creates the free accounts: GitHub, Cloudflare and a Telegram bot via @BotFather. Everything else is configured from the laptop.
- The phone uses a different Claude account, so nothing depends on Claude. A "Copiază pentru Claude" button and a context file (`Context pentru Claude.md`, kept out of git) bridge to any Claude chat.

## 3. Architecture

```
Yahoo Finance (prices, 15m bars, screeners, ticker news, earnings dates)
RSS (Yahoo, Google News, CNBC, MarketWatch, Investing, Fed, ECB, Cointelegraph, ZF.ro)
ForexFactory weekly calendar JSON · Nasdaq earnings API · Wikipedia index lists
        │
        ▼
Python engine `trader` (repo: engine/)
   ├─ deep scan  ── weekdays 21:20 UTC (all ~2,000 instruments) ──► static JSON ─► Cloudflare Pages deploy (web/ + web/data/)
   ├─ crypto scan ─ every 4h (crypto + forex + commodities) ───────► grouped detail JSON ─┐
   └─ radar ─────── every 15 min (watchlist, news, calendar) ──────► one live bundle ─────┴─► Cloudflare KV (via REST API)
        │                                                              │
        ▼                                                              ▼
GitHub Actions (public repo, unlimited minutes)         Pages Functions: auth middleware, /api/login, /api/state, /api/live
  triggered by: Cloudflare Worker cron (*/15, punctual)   KV: live data, user state (settings, positions)
  + GitHub schedule as backup                              Telegram Bot API: alerts
        │
        ▼
Static PWA (web/): vanilla JS ES modules + TradingView Lightweight Charts (vendored, Apache-2.0)
```

Local mode (development and offline fallback): `python -m trader.serve` serves `web/` plus the same `/api/*` routes backed by local files under `var/`, with no auth (127.0.0.1 only). Jobs run locally with `python -m trader.jobs <deep|crypto|radar>`.

Why this shape: it costs €0 a month and leaves no server to maintain. Heavy data changes once a day and is shipped as static files (one Pages deploy a day, about 2,000 files, well under the 20,000-file limit). Fast-changing data is small and lives in KV. Private data never enters the public repo.

The KV write budget (free tier: 1,000 writes/day) is designed in:
- **Radar:** writes one `live:bundle` key per run (events, market snapshot, news, calendar, earnings, mood, meta and dedupe keys together). It writes `paper:ledger` only when that changes. That is about 96–192 writes/day.
- **Crypto scan:** writes 8 grouped keys `inst:grp:<n>` (about 9 instruments each, under 500 KB, so a Function can return them without parsing). Every 4h that is 48 writes/day.
- **Deep scan:** writes `scan:plans` once a day.
- **Owner state:** a few writes/day.

Total: about 300/day.

Pages Functions run under the free 10 ms CPU limit. So `/api/live` and `/api/inst` return the stored KV string without parsing it, and login uses a fast salted SHA-256, which is safe because the password is a generated high-entropy passphrase (§11).

### 3.1 Repository layout (`Desktop\TRADER` = git root = public GitHub repo `trader`)

```
engine/trader/            Python package
  config.py               paths, tz (Europe/Bucharest), thresholds, env
  universe.py             instrument catalogue build + bundled fallback JSON
  data/prices.py          yfinance fetch, parquet cache, retries, quality checks
  data/news.py            RSS + yfinance news fetch, normalise, dedupe
  data/calendar.py        ForexFactory weekly JSON, Nasdaq earnings, yfinance calendars
  analysis/indicators.py  indicator library
  analysis/candles.py     candlestick pattern detectors
  analysis/levels.py      pivots, S/R zones, Fibonacci, pivot points, prior-period levels
  analysis/structure.py   trend state, swings, BOS/CHoCH, fair value gaps, order blocks
  analysis/figures.py     chart figures: double top/bottom, triangles, flags, rectangles
  analysis/divergences.py RSI/MACD/OBV regular + hidden divergences
  analysis/signals.py     signal registry: every signal → boolean series + metadata
  validation.py           forward-return statistics, pooling, shrinkage
  consultant.py           score, verdict, confidence, plan, sizing, reasons, risk flags
  daily.py                "Ce să faci azi" composition + market mood
  positions.py            advice for the owner's positions
  paper.py                paper-trading ledger and scorecard
  radar.py                15-minute event detection
  newsimpact.py           headline categoriser + Romanian explanations
  knowledge/*.json        Romanian knowledge base: macro events, patterns, indicators, glossary, news categories
  output.py               JSON writers (static + live) with schema versions
  store.py                state backend: LocalStore (files) | KVStore (Cloudflare REST)
  notify.py               Telegram sender with rate limiting + quiet hours
  jobs.py                 CLI entry points
  serve.py                local server
engine/tests/             pytest
web/                      PWA (index.html, login.html, app.js, views/*.js, lib/*.js, styles.css, sw.js, manifest, icons, vendor/)
functions/                Pages Functions (_middleware.js, api/*.js, lib/auth.js)
worker-cron/              Worker that dispatches the radar workflow every 15 min
.github/workflows/        deep.yml, crypto.yml, radar.yml, keepalive.yml, ci.yml
launcher/                 shortcut builder (PowerShell) + trader.ico
wrangler.toml             Pages config (KV binding)
```

Git-ignored: `BTCSemnal/` (the legacy app, left untouched), `var/` (cache and local state), `web/data/` (generated), `*.pdf`, `docs/ghid-day-trading/`, `Context pentru Claude.md`, `.venv/`, any `.env`/secrets. The repo-local git identity is neutral (no personal email). Commits carry the Claude co-author trailer.

## 4. Universe (~2,000 instruments)

Yahoo tickers. Each entry has `symbol`, `name`, `class` (`stock_us`, `stock_eu`, `stock_ro`, `etf`, `index`, `commodity`, `forex`, `crypto`), `exchange`, `currency`, `country` and `tradable` (true for anything real-buyable at XTB, false for context-only such as indices and ^VIX).

- US stocks: S&P 500 + S&P MidCap 400 + S&P SmallCap 600 (Wikipedia lists; `.`→`-` for Yahoo).
- EU stocks: DAX, MDAX, CAC 40, FTSE 100, AEX, IBEX 35, FTSE MIB, SMI, OMX Stockholm 30, WIG20, with Yahoo suffixes `.DE .PA .L .AS .MC .MI .SW .ST .WA`.
- Romania: BET index constituents (`.RO`, verified to work on Yahoo).
- ETFs: a curated list of ~60 UCITS ETFs/ETCs on Xetra/LSE/Euronext (e.g. VWCE.DE, CSPX.L, EUNL.DE, SXR8.DE, IS3N.DE, 4GLD.DE). US-domiciled ETFs are excluded because EU retail investors cannot buy them under PRIIPs.
- Indices (context): ^GSPC ^NDX ^DJI ^RUT ^VIX ^GDAXI ^FCHI ^FTSE ^STOXX50E ^N225 ^HSI ^TNX DX-Y.NYB.
- Commodities (futures, analysis proxies for XTB CFDs/ETCs): GC=F SI=F PL=F HG=F CL=F BZ=F NG=F ZC=F ZW=F ZS=F KC=F CC=F SB=F.
- Forex: majors + crosses + EURRON=X, USDRON=X (~20).
- Crypto: ~40 large caps as `XXX-USD`.

Lists are rebuilt monthly by the deep job. If Wikipedia fails, the bundled `engine/trader/universe_fallback.json` (committed) is used. Liquidity filter for stocks: median 20-day traded value ≥ $5M (US) / €2M (EU) / 1M RON (RO). Instruments failing it are analysed but never recommended.

## 5. Data

- Daily OHLCV with `auto_adjust=True`, 5 years initial history, incremental refresh (last 10 days re-fetched to absorb revisions). Weekly bars are resampled locally (W-FRI).
- Intraday: 15m bars, 5-day window (60 days available for validation) for the radar watchlist. 1h is derived by resampling 15m.
- Cache: one parquet file per symbol in `var/cache/daily/` (restored in CI with `actions/cache`), plus `var/cache/intraday/` (not persisted in CI).
- Fetching: `yf.download` in batches of 100 with `threads=True`. The yfinance caches live in `var/cache/yf`, which is persisted between runs and halves Yahoo traffic. One single-symbol warm-up call runs before the first threaded batch, because the sqlite cache can throw "database is locked" when it is created under threads. Up to 3 retries with backoff per batch, then per-symbol retry for missing ones. Per-symbol failures are isolated and recorded in the job report.
- Quality: drop rows with NaN/zero close; reject series with < 250 daily bars from full analysis (shown as "date insuficiente"). A series is stale when its last bar is older than the instrument's expected last session by > 3 calendar days (exchange holidays tolerated).
- Time: all timestamps stored in UTC; displayed in Europe/Bucharest.
- Console encoding: jobs force UTF-8 stdout (Windows cp1252 crashes on Romanian text).

## 6. Analysis (all computed only from data available at each bar: no lookahead)

### 6.1 Indicators (`indicators.py`)
Trend: SMA 20/50/200, EMA 9/20/21/50/200, MACD 12/26/9, ADX/DI 14, Parabolic SAR, SuperTrend (10,3), Ichimoku (9/26/52). For Ichimoku, signals use the cloud as displayed at bar t (computed from bar t−26 data) and never use the Chikou span, which would need future closes. Also Aroon 25, Vortex 14, linear-regression slope 20.
Momentum: RSI 14, Stochastic 14/3/3, Stoch RSI 14, Williams %R 14, CCI 20, ROC 10, Momentum 10, Ultimate Oscillator, Awesome Oscillator, TRIX 15, KST.
Volatility: ATR 14 (Wilder), Bollinger 20/2 (+%B, bandwidth), Keltner 20/2×ATR, Donchian 20, historical volatility 20.
Volume: OBV, A/D line, Chaikin Money Flow 20, MFI 14, relative volume (vs 20-day mean), VWAP (intraday, session-anchored), volume-weighted MACD.
Implementations are pandas/numpy, ported and extended from BTCSemnal `core.py` (Wilder smoothing via `ewm(alpha=1/n)`).

### 6.2 Candlestick patterns (`candles.py`)
Body/shadow thresholds are relative to the 10-bar average body and to ATR, in the style of TA-Lib definitions. Trend context = close vs EMA20 and the 5-bar slope. Each pattern has a direction (bullish/bearish/neutral), a minimum context (e.g. a hammer only after a decline), a `bars` length and a Romanian name and explanation in the knowledge base.
Single: Doji (standard, dragonfly, gravestone, long-legged), Hammer, Hanging Man, Inverted Hammer, Shooting Star, Marubozu (bull/bear), Spinning Top, Belt Hold (bull/bear), High Wave.
Double: Engulfing (bull/bear), Harami (bull/bear), Harami Cross, Piercing Line, Dark Cloud Cover, Tweezer Top/Bottom, Kicker (bull/bear), Matching Low/High, Counterattack (bull/bear), On-Neck, In-Neck, Thrusting, Homing Pigeon, Separating Lines.
Triple+: Morning/Evening Star, Morning/Evening Doji Star, Abandoned Baby (bull/bear), Three White Soldiers, Three Black Crows, Three Inside Up/Down, Three Outside Up/Down, Three Stars in the South, Upside/Downside Tasuki Gap, Rising/Falling Three Methods, Mat Hold, Stick Sandwich, Ladder Bottom, Advance Block, Deliberation, Unique Three River, Identical Three Crows, Tri-Star.

### 6.3 Levels (`levels.py`)
- Swing pivots: a high/low that is extreme within ±k bars (k=5 daily). A pivot becomes **known only k bars after it**, and signals use only known pivots.
- S/R zones: cluster known pivots from the last 250 bars within 0.5×ATR, with strength = touches + recency. Report the nearest support below and resistance above (zone low/high, touches).
- Fibonacci: on the last major swing (ZigZag with a 3×ATR threshold): retracements 23.6/38.2/50/61.8/78.6 and extensions 127.2/161.8.
- Pivot points: classic and Camarilla from the previous week (daily view) and the previous day (intraday view).
- Prior-period levels: previous day/week/month high, low and close; 52-week high/low; round numbers near price.

### 6.4 Structure (`structure.py`)
Trend state per timeframe: up/down/range, from EMA20/50/200 alignment, ADX and the last two known swing highs/lows (HH/HL vs LH/LL). Events: break of structure (close beyond the last known swing in trend direction) and change of character (a break against the trend). Fair value gaps (3-bar gaps, unfilled). Order blocks (the last opposite candle before a displacement leg that produced a BOS), with mitigation tracked.

### 6.5 Chart figures (`figures.py`)
Built from known pivots: double top/bottom (two pivots within 0.6×ATR, a neckline, confirmation on close through the neckline), ascending/descending/symmetric triangle (regression of the last 3+ pivot highs and lows, converging), rectangle/range, bull/bear flag (impulse ≥ 3×ATR followed by a tight counter-channel), head and shoulders and inverse (three pivots, middle extreme, shoulders within 1×ATR, a neckline). Each figure carries its geometry (points) for drawing, a state (forming/confirmed) and a measured-move target.

### 6.6 Divergences (`divergences.py`)
Regular (reversal) and hidden (continuation) divergences between price and RSI 14, MACD histogram and OBV, using known pivots 5–60 bars apart.

### 6.7 Multi-timeframe
Deep scan: weekly + daily, with the weekly trend as context for daily signals. Radar: 1h + 15m for timing. Displayed as an alignment strip (1S / 1Z / 1H / 15m: ↑ ↓ ↔).

### 6.8 Signal registry (`signals.py`)
Every rule above becomes a `Signal(id, family, direction, label_ro, fn)` where `fn(frame) -> bool Series` and is true on the bar where the signal is *known*. The families are trend, momentum, volatility, volume, candles, levels, structure, figures and divergences. The registry is the single source for detection, validation, consultant scoring and UI listing.

A test harness enforces no-lookahead for every signal: computing on data truncated at bar t must give the same value at t as computing on the full series.

## 7. Validation (`validation.py`)

For each instrument and each signal:
- Forward returns at horizons 5, 10 and 20 trading days (primary H=10), in % and in ATR units. A win is a forward return > 0 for bullish signals (< 0 for bearish).
- The baseline is all bars of the same instrument. Edge = win rate − baseline up-rate (for bullish).
- Pooling: the same statistics are pooled over the instrument's class (US stocks, EU stocks, …). Instrument estimates are shrunk to the pool: `p = (wins + K·p_pool) / (n + K)` with K=20, so rare patterns lean on the pool.
- Significance: Welch t-statistic with an effective sample size n/H for overlapping windows (from BTCSemnal `analytics._t_stat`). Labels: "credibil" when n_eff ≥ 10 and |t| ≥ 2; "slab" when |t| 1–2; "zgomot" otherwise.
- The 15m radar signals use the same procedure on 60 days of 15m bars pooled across the watchlist, horizons 8 and 26 bars.
- Output per signal: occurrences n, win rate (shrunk), average forward return, edge, t and label. In Romanian: "Pe NVDA, după acest semnal, prețul a fost mai sus peste 10 zile în 61% din 38 de cazuri (de obicei: 54%)."

## 8. Consultant (`consultant.py`)

Inputs: the active signals (true on the last bar; candle and figure signals also on the last 2 bars) with their validation stats, structure, levels, MTF, liquidity, volatility, upcoming events and news sentiment.

- Contribution of a signal = direction × shrunk edge × reliability, where reliability is 1.0 for credibil, 0.5 for slab and 0.15 for zgomot. Within a family the sum of contributions is capped at 1.5× its largest member, since correlated signals must not stack.
- Context multipliers: the weekly trend agreeing with the direction ×1.15, against ×0.7; the market regime (§9.1) PERICOL ×0.6 for buys.
- Score = 50 + 50·tanh(total / s), where total is in shrunk-edge units (0.05 = 5 percentage points). s is an **absolute** constant in `config.py`, so a weak market produces fewer buys rather than a fixed quota. It is tuned once on the first full-universe run so that, in that market, about 5–10% of liquid instruments score ≥ 65, then frozen. The starting value was s = 0.06; the first full run (2026-12-09, 2039 analysed) tuned it to **s = 0.07**, where 7.7% of the 1965 liquid tradable instruments score ≥ 65 (0.06 gave 8.5%; the band's whole range, 0.05 to 0.10, qualified, and 0.07 is the nearest its middle). The score is a relative strength, not a probability. Verdicts: ≥ 65 **CUMPĂRĂ**, ≤ 35 **VINDE**, else **AȘTEAPTĂ**.
- Confidence: ridicată / medie / scăzută, from how many independent families agree (≥3/2/1) and whether any supporting signal is credibil.
- Plan (CUMPĂRĂ):
  - Entry = last close (next session). If price is > 1.5×ATR above the nearest support, add an alternative limit entry at the zone.
  - Stop = the lower of (support-zone low − 0.25×ATR) and (last known swing low − 0.25×ATR), clamped to [1, 3]×ATR below entry.
  - T1 = nearest resistance zone low; T2 = the next zone or 3R.
  - If R:R to T1 < 1.5, the verdict is downgraded to AȘTEAPTĂ with the reason "prea aproape de rezistență".
  - Size = (account × risk%) / (entry − stop), converted to instrument currency with live FX and shown to 2 decimals (XTB fractional shares).
- Plan (VINDE, long-only): "Dacă o ai: ieși sau strânge stop-ul la X. Nu o cumpăra acum." Shorting is not recommended in this phase.
- Reasons: the top 4 supporting and top 2 opposing signals, each with its Romanian sentence and statistics.
- Risk flags: earnings within 7 days, a high-impact macro event today/tomorrow for its currency, low liquidity, ATR% > 5 (volatil), an open gap, negative news in the last 48h.
- Ranking for "Top oportunități": tradable + liquid + verdict CUMPĂRĂ, sorted by expected R = (shrunk win-rate-weighted edge) × min(R:R, 3), with class diversity (at most 40% from one class in the top 10).

## 9. Daily advice, radar, news

### 9.1 Market mood (`daily.py`)
- From S&P 500, Nasdaq 100, DAX, VIX, DXY, US10Y and BTC: trend states, 1-day moves and the VIX level/change, plus today's high-impact events.
- LINIȘTE when indices trend up and VIX < 20. PERICOL when an index is down > 2% on the day, VIX > 30 or VIX +25%. PRUDENȚĂ otherwise, or on a day with a high-impact US event.
- A Romanian sentence explaining why.

### 9.2 "Ce să faci azi"
1. Market mood.
2. What changed (latest radar events).
3. Up to 5 buy ideas with plans.
4. Each held position with its action.
5. An avoid list: held or watched instruments with earnings ≤ 2 days, a negative news shock or a fresh VINDE.
6. Today's high-impact calendar events with explanations.

### 9.3 Positions (`positions.py`)
Each owner-entered position (symbol, entry, quantity, date, optional stop) gets P/L, the current verdict, a suggested trailing stop (max of the plan stop, highest close − 2.5×ATR and the last known higher-low − 0.25×ATR) and one action:
- **IEȘI**: price at or below the stop, or VINDE with confidence ≥ medie.
- **IA PROFIT PARȚIAL**: T1 reached; then move the stop to breakeven.
- **MUTĂ STOP-UL LA X**: the trailing stop rose ≥ 0.5×ATR.
- **PĂSTREAZĂ**: otherwise.

### 9.4 Radar (`radar.py`, every 15 min)
- Watchlist = top 20 picks ∪ positions ∪ open paper trades ∪ key markets (S&P 500, Nasdaq 100, DAX, VIX, gold, oil, DXY, EURUSD, US10Y, BTC, ETH) ∪ the owner's starred instruments ∪ Yahoo `day_gainers`/`day_losers`/`most_actives` (US, top 10 each). Usually about 100 symbols.
- Events with severity (info / important / urgent):
  - plan entry reached (important)
  - stop hit on a position or paper trade (urgent)
  - target hit (important)
  - SuperTrend(10,3) flip on 15m or EMA9/21 cross on 1h ("trend nou pe termen scurt", info, labelled "rapid, risc mai mare")
  - opening-range (first 30 min) breakout with relative volume > 1.5 (info)
  - VWAP loss/reclaim on a position (info)
  - move since the previous close > 2.5× daily ATR% (important)
  - 15m volume > 3× the time-of-day average (info)
  - market mood change (important)
  - a high-impact calendar event in 30 min (important) and its measured reaction 15/60 min after (info)
  - a strongly negative/positive categorised headline about a held/top instrument (important)
- Dedupe key per (symbol, type, day/level).
- Stocks are checked only during their exchange session (±15 min). Crypto and forex are checked 24/5–7.

### 9.5 News (`data/news.py`, `newsimpact.py`)
- General feeds every radar run. Per-ticker news (Yahoo RSS / `Ticker.news`) rotates through the watchlist so each symbol refreshes hourly. Google News RSS for held positions.
- Items are normalised, deduped by URL and title hash, kept 7 days, and linked to symbols by ticker or company-name match.
- The categoriser is rule-based over the English titles, ~35 categories: earnings beat/miss, guidance raised/cut, upgrade/downgrade, price-target change, M&A, buyback, dividend change, lawsuit/investigation/regulator, product recall, FDA approval/rejection, layoffs, CEO change, bankruptcy/default, sanctions/tariffs, central-bank decision, inflation data, jobs data, crypto hack/ETF/regulation, Romanian-market items (ZF.ro). Each category has a direction (pozitiv/negativ/mixt), a strength (1–3) and Romanian text for "Ce înseamnă", "Cum poate influența piața" and "Ce faci". Titles stay in their original language, with a Romanian category chip.
- The Claude API hook (phase 2) is a `NewsInterpreter` interface with a no-op default.

### 9.6 Calendar (`data/calendar.py`)
- ForexFactory weekly JSON (title, country, date, impact, forecast, previous), refreshed hourly. Titles map by regex to `knowledge/events.json` entries (Fed funds/FOMC, CPI/core CPI, PCE, NFP, unemployment, jobless claims, GDP, retail sales, ISM/PMI, consumer confidence, ECB/BoE/BoJ/RBA/RBNZ/SNB/BoC rates, speeches).
- Each entry has: what it is, why it matters, typical reaction when above/below forecast for US stocks, tech, USD, EURUSD, gold, bonds and BTC, and a learning tip.
- Actual values: not in the feed. The app shows the measured market reaction from radar data instead. US CPI, unemployment rate and payrolls come from FRED public CSV when available.
- Earnings: the Nasdaq calendar API (next 14 days, US) and the yfinance `calendar` for EU/RO names among picks and positions.

### 9.7 Paper trading and scorecard (`paper.py`)
- Each deep scan opens virtual trades for the top 5 CUMPĂRĂ picks at the next session open with the plan's stop and T1/T2. Half is taken at T1, then the stop moves to breakeven.
- Exits: stop, T2, verdict flips to VINDE, or 20 sessions.
- Intraday stop/target hits are detected by the radar. Fixed 1% risk on a virtual 10,000 €.
- The scorecard shows trades, win rate, average R, expectancy, max drawdown, the equity curve vs S&P 500, a breakdown by class and by confidence, and a separate line for short-term radar signals (entry at next 15m bar, exit after 8 bars or a 1×ATR15 stop).

## 10. Web app (`web/`)

- Vanilla JS ES modules with no build step. Lightweight Charts standalone build vendored in `web/vendor/`, with the TradingView attribution kept.
- Dark "pro" theme (TradingView palette: up #26a69a, down #ef5350, accent #2962ff), system font stack (no external font requests), tabular numbers.
- Static data files: `web/data/latest.json` (the summary of every instrument plus the daily advice) and `web/data/inst/<slug>.json`. The slug maps `^`→`IDX_` and `=`→`_` (e.g. `^GSPC`→`IDX_GSPC`, `GC=F`→`GC_F`), and other characters are kept.
- Layouts:
  - **Phone (< 900px):** bottom tabs **Azi · Top · Știri · Caută · Mai mult** (Scor, Pozițiile mele, Învață, Setări).
  - **Desktop (≥ 1100px):** left rail navigation and the 3-panel instrument view (list | chart | consultant).

Screens:
- **Azi**: §9.2.
- **Top**: ranked list with filters (class, verdict, min score, confidence), search box and sparklines.
- **Instrument**: chart with timeframes 1S/1Z (+1H/15m when intraday exists).
  - Overlays: candles, volume, EMA 20/50/200, toggles for Bollinger/Ichimoku/SuperTrend, S/R zones, Fibonacci, figure geometry, pattern and signal markers, plan lines (entry/stop/T1/T2). RSI/MACD panes.
  - Consultant panel: verdict, score, confidence, reasons with statistics, plan, size calculator.
  - Below: the MTF strip, all signals grouped by family (stats, "credibil" chips), levels table, news with impact, upcoming events, and the "Copiază pentru Claude", "Adaugă la poziții" and "Urmărește" (star) buttons.
- **Știri**:
  - The calendar (today/week, impact stars, explanations, measured reaction).
  - The news feed (filters: my instruments / all / crypto / România), each item expandable to its explanation.
- **Scor**: §9.7.
- **Pozițiile mele**: add/edit/delete; per-position action card (§9.3); total P/L.
- **Învață**: knowledge base browser with candlestick SVG diagrams, each with its measured win rate in our universe; indicators; macro events; glossary; a link to the day-trading guide PDF (local only).
- **Setări**: account size and currency (EUR/RON/USD), risk % (default 1), Telegram on/off per event type, quiet hours, data freshness, version, disclaimer.
- PWA: manifest, icons (192/512/maskable/apple-touch), a service worker that caches the app shell and the last data for an offline read-only view.
- "Copiază pentru Claude" builds a Romanian prompt: the owner profile (beginner, XTB, swing, risk %, account size), the instrument summary, verdict, reasons with stats, plan, recent headlines and events, and a closing question. It copies with `navigator.clipboard` (fallback: a textarea plus select).
- Every screen shows the data timestamp. A banner appears when data is stale.
- Footer disclaimer: "Analiză automată, cu scop educațional. Nu este consultanță financiară autorizată. Deciziile și riscul îți aparțin."

## 11. Cloud

- **GitHub Actions (public repo)**:
  - `deep.yml` (cron `20 21 * * 1-5` + manual): restore cache → universe (monthly) → prices → analysis → validation → consultant → paper → write `web/data` → `wrangler pages deploy web` → write live KV keys → Telegram summary of the new top picks.
  - `crypto.yml` (cron `5 */4 * * *`): crypto/forex/commodities only. It does not redeploy Pages; it writes the grouped KV keys `inst:grp:<n>`, and the UI prefers the KV copy when it is newer than the static file.
  - `radar.yml` (`workflow_dispatch` from the Worker + backup cron `*/15 * * * *`): skips if the last radar run finished < 10 min ago.
  - `keepalive.yml`: monthly empty commit, so scheduled workflows are not disabled after 60 days.
  - `ci.yml`: pytest + JS unit tests on push.
  - All state-writing jobs share `concurrency: group: trader-state, cancel-in-progress: false`.
- **Secrets (GitHub):** CLOUDFLARE_API_TOKEN (Pages edit + KV edit), CLOUDFLARE_ACCOUNT_ID, KV_NAMESPACE_ID, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, PAGES_PROJECT.
- **Cloudflare Pages** project `trader-<random4>` with Functions:
  - `_middleware.js` protects every path except `/login.html`, `/api/login`, `/manifest.webmanifest`, `/icons/*`, `/vendor/*` and `/login.*`.
  - `/api/login` (POST password → session cookie) and `/api/logout`.
  - `/api/state` (GET/PUT owner state JSON, ≤ 100 KB, validated).
  - `/api/live` (GET merged live keys).
  - `/api/inst/<group>` (GET a KV crypto/forex/commodity group, returned as the raw string).
  - KV binding `TRADER_KV`. Secrets AUTH_SALT, AUTH_PASSWORD_HASH and AUTH_SECRET (the HMAC key).
  - The password is a generated passphrase: 5 random words from a Romanian list of ≥ 2,000 words plus 2 digits, about 60 bits. The owner never picks it.
  - The stored value is hex(SHA-256(salt ‖ password)). A slow KDF is unnecessary for a random passphrase and would exceed the free 10 ms CPU limit.
- **Worker `trader-cron`**: cron `*/15 * * * *` → `POST /repos/<owner>/trader/actions/workflows/radar.yml/dispatches` with secret GH_TOKEN (a fine-grained PAT, Actions: write on this repo only).
- **Sessions:** HMAC-signed cookie `__Host-trader_s` (owner id + expiry 180 days), HttpOnly, Secure, SameSite=Lax, Path=/.
  - Login throttle: 10 failures per IP bucket (IPv4 address, IPv6 /64) per 15 min. It is kept in the Cache API (best effort) and never in KV, so failed logins cannot burn the KV write quota.
  - Constant-time compare.
  - Revocation: rotate AUTH_SECRET, redeploy and delete old deployments.

KV keys:

| Key | Contents |
|---|---|
| `live:bundle` | written once per radar run: `{radar: last 300 events, market, news: last 200, calendar, earnings, mood, meta, seen: dedupe keys for 3 days}` |
| `scan:plans` | from the deep scan: plans, levels and ATR for the top 50 and the key markets, read by the radar |
| `inst:grp:<n>` | crypto/forex/commodity detail, 8 groups, plus `inst:index` mapping symbol → group |
| `state:owner` | settings, positions, stars |
| `paper:ledger` | paper-trading ledger |

## 12. Laptop

- `launcher/make-shortcut.ps1` creates `Desktop\TRADER\TRADER.lnk` → `msedge.exe --app=<site url>` with `launcher/trader.ico`.
- `start-local.bat` runs local mode in the venv (`.venv`, Python 3.14 on this laptop; CI uses 3.12). It is for development, or for offline use before the cloud is configured.

## 13. Error handling

- Per-symbol fetch/analysis failures are isolated and listed in `meta.errors`. If more than 20% of symbols fail, the deep job keeps the previous published data, marks it stale and Telegram-notifies the owner ("Datele nu s-au actualizat").
- A radar failure is logged and the next run retries. Feed and calendar failures fall back to the last good copy in KV, with an age.
- Telegram limits: max 6 messages/hour, quiet hours 00:00–07:00 Bucharest (urgent position events bypass them), and duplicate suppression.
- The UI tolerates missing optional fields (schema version in every JSON). Network failure falls back to the service-worker cache with an "offline" banner.

## 14. Testing

- **Unit (pytest):**
  - indicators against hand-computed fixtures and known reference values
  - each candlestick detector on crafted bullish/bearish/negative cases
  - levels, structure and figures on synthetic series
  - divergences on crafted pivots
  - the no-lookahead harness over every registered signal
  - validation: a random walk gives no credible edge, a planted pattern is detected as credible
  - consultant invariants: stop < entry < T1 < T2 for buys, R:R gate, size formula, family cap
  - position actions table
  - paper-ledger transitions
  - radar events on synthetic 15m series
  - news categoriser cases (EN titles → category)
  - calendar regex mapping
  - store backends (KV with mocked HTTP)
- **JS (node:test):** auth hash/verify, cookie sign/verify/expiry, the state payload validator.
- **Integration:** a deep scan on a 40-symbol mini-universe with fixed cached data (offline fixture) produces schema-valid JSON. A local server smoke test.
- **UI:** Playwright screenshots of every screen at 390×844 (phone) and 1440×900 (desktop) on fixture data. Check: no console errors and no horizontal overflow on phone.
- **Live:** one full-universe deep scan on the laptop (time it), one radar run, and an end-to-end check on the deployed site from a phone-sized viewport.

## 15. Non-goals (this delivery)

Auto-trading or broker connections; short-selling advice; options/futures analytics; order-book data; Elliott waves, harmonic patterns and Wyckoff; a pooled logistic model (a BTCSemnal port, planned); Claude API interpretation of news, a daily AI brief and in-app Q&A (planned, needs an API key); macro-reaction history before the app's start date (it accumulates from day one); BVB data beyond the BET constituents.

## 16. Delivery milestones

- M1: engine core, analysis, validation and consultant, with tests.
- M2: web app and local server, working on the laptop.
- M3: news, calendar, radar, positions, paper trading, Telegram.
- M4: cloud deploy, phone install, laptop shortcut.
- M5: full-universe tuning, polish, and the context file for the phone's Claude.
