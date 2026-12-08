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
SCORE_SCALE = 0.06             # absolute tanh scale; tuned once on the first full run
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
