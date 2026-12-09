"""Central constants. Thresholds referenced by the spec live here so they can be tuned in one place."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # repo root (TRADER/)
VAR = Path(os.environ.get("TRADER_VAR", ROOT / "var"))
CACHE_DAILY = VAR / "cache" / "daily"
CACHE_INTRADAY = VAR / "cache" / "intraday"
CACHE_YF = VAR / "cache" / "yf"                     # yfinance's sqlite caches (time zones, cookies): keep them
WEB_DATA = Path(os.environ.get("TRADER_WEB_DATA", ROOT / "web" / "data"))
TZ_DISPLAY = "Europe/Bucharest"

HISTORY_YEARS = 5
MIN_BARS_FULL = 250            # below this: chart only, no verdict
PIVOT_K_DAILY = 5              # pivot half-window; pivots known k bars later
HORIZONS = (5, 10, 20)         # forward-return horizons (trading days)
PRIMARY_H = 10
SHRINK_K = 20                  # pseudo-count toward the class pool
CREDIBLE_N_EFF = 10            # non-overlapping occurrences (n_thin) a signal needs to be "credibil"
CREDIBLE_T = 2.0               # Welch t needed for "credibil" (with a positive edge)
WEAK_T = 1.0                   # Welch t needed for "slab" (with a positive edge)
# Absolute tanh scale, tuned once on the first full run (2026-12-09, 2039 analysed, 1965 liquid and tradable) and
# frozen: the share of the liquid tradable instruments scoring >= BUY_SCORE was 13.9% at 0.03, 11.4% at 0.04, 9.9% at
# 0.05, 8.5% at 0.06, 7.7% at 0.07, 7.1% at 0.08, 6.5% at 0.09 and 6.1% at 0.10. The target is 5-10%; 0.07 is the one
# nearest the middle of the band. `python -m trader.jobs deep --rescore` redoes the table from the saved totals.
SCORE_SCALE = 0.07
BUY_SCORE = 65
SELL_SCORE = 35
MIN_RR_T1 = 1.5
RELIABILITY = {"credibil": 1.0, "slab": 0.5, "zgomot": 0.15}
FAMILY_CAP = 1.5               # a family's sum is capped at 1.5 x its largest |member|
WEEKLY_WITH = 1.15
WEEKLY_AGAINST = 0.7
# minimum median 20-day traded value, in EUR
LIQ_MIN = {"stock_us": 5e6, "stock_eu": 2e6, "stock_ro": 2e5, "etf": 2e5}
TOP_N = 50
# Paper-trading costs, per side, in % of the price: spread + slippage by class, plus XTB's currency
# conversion fee on stocks and ETFs quoted in a currency the account does not hold (PAPER_ACCOUNT_CCYS).
PAPER_COST_PCT = {"stock_us": 0.10, "stock_eu": 0.15, "stock_ro": 0.40, "etf": 0.10, "crypto": 0.40,
                  "forex": 0.03, "commodity": 0.10, "index": 0.05}
PAPER_FX_FEE_PCT = 0.5
# The recommended XTB setup: a EUR account plus a USD sub-account, so EUR and USD prices are not converted.
PAPER_ACCOUNT_CCYS = ("EUR", "USD")
# Buy-side transaction taxes on real shares (never ETFs or crypto), in % of the price, by Yahoo suffix:
# UK stamp duty, the French FTT (companies above EUR 1bn, which our large caps are), the Italian and the
# Spanish FTT. Charged on buys only, on top of the per-side cost.
PAPER_BUY_TAX_PCT = {".L": 0.5, ".PA": 0.4, ".MI": 0.1, ".MC": 0.2}
# Crypto at XTB is a CFD that pays a swap for every night it is held. XTB's swap table in force from
# 07.12.2026: a crypto CFD long pays 0.097222% of the position's value per calendar night (about 35.5% a year).
PAPER_CRYPTO_DAY_PCT = 0.097222
# Tax on dividends, in %: the Romanian tax on dividends from 2026, applied as a flat conservative rate to all the
# dividends the paper ledger reinvests, whatever their market.
PAPER_DIVIDEND_TAX_PCT = 16
