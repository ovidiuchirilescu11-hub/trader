"""Validates the Romanian knowledge base in engine/trader/knowledge/*.json."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

KB = Path(__file__).resolve().parents[1] / "trader" / "knowledge"
FILES = ("patterns.json", "indicators.json", "signals.json", "events.json",
         "news_categories.json", "glossary.json", "ui.json")
CEDILLA = ("ş", "ţ", "Ş", "Ţ")      # ş ţ Ş Ţ: wrong letters, Romanian uses ș ț
RO_ALPHABET = "aăâbcdefghiîjklmnopqrsștțuvwxyz"


def load(name: str):
    return json.loads((KB / name).read_text(encoding="utf-8"))


def walk_strings(obj, path="$"):
    """Yield (path, string) for every string in a JSON tree, keys included."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}(key)", k
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")


def ro_key(s: str) -> list[tuple[int, int]]:
    """Romanian alphabetical order (a < ă < â < b ... s < ș < t < ț); punctuation and spaces sort first."""
    out = []
    for ch in s.casefold():
        if ch in RO_ALPHABET:
            out.append((2, RO_ALPHABET.index(ch)))
        elif ch.isdigit():
            out.append((1, ord(ch)))
        else:
            out.append((0, ord(ch)))
    return out


def nonempty(d: dict, fields) -> bool:
    return all(isinstance(d.get(f), str) and d[f].strip() for f in fields)


# --------------------------------------------------------------------------- all files

@pytest.mark.parametrize("name", FILES)
def test_file_is_clean_utf8_json(name):
    raw = (KB / name).read_bytes().decode("utf-8")          # strict decode: must be valid UTF-8
    data = json.loads(raw)
    found = [c for c in CEDILLA if c in raw]
    assert not found, f"{name}: cedilla letters {found}; use ș ț (comma below)"
    for path, s in walk_strings(data):
        assert s.strip(), f"{name}: empty string at {path}"
        assert s == s.strip(), f"{name}: leading/trailing whitespace at {path}"
        assert "  " not in s, f"{name}: double space at {path}"


# --------------------------------------------------------------------------- patterns

PATTERN_NAMES = {
    "doji": "Doji", "doji_dragonfly": "Doji libelulă", "doji_gravestone": "Doji piatră funerară",
    "doji_long_legged": "Doji cu picioare lungi", "hammer": "Ciocan", "hanging_man": "Spânzuratul",
    "inverted_hammer": "Ciocan inversat", "shooting_star": "Stea căzătoare",
    "marubozu_bull": "Marubozu de cumpărare", "marubozu_bear": "Marubozu de vânzare",
    "spinning_top": "Titirez", "belt_hold_bull": "Belt hold de cumpărare",
    "belt_hold_bear": "Belt hold de vânzare", "high_wave": "Val înalt",
    "engulfing_bull": "Engulfing de cumpărare", "engulfing_bear": "Engulfing de vânzare",
    "harami_bull": "Harami de cumpărare", "harami_bear": "Harami de vânzare",
    "harami_cross_bull": "Harami cross de cumpărare", "harami_cross_bear": "Harami cross de vânzare",
    "piercing": "Linia de penetrare", "dark_cloud": "Nor întunecat", "tweezer_bottom": "Pensetă la bază",
    "tweezer_top": "Pensetă la vârf", "kicker_bull": "Kicker de cumpărare", "kicker_bear": "Kicker de vânzare",
    "matching_low": "Minime egale", "counterattack_bull": "Contraatac de cumpărare",
    "counterattack_bear": "Contraatac de vânzare", "on_neck": "On-neck", "in_neck": "In-neck",
    "thrusting": "Thrusting", "homing_pigeon": "Porumbelul călător",
    "separating_lines_bull": "Linii separate de cumpărare", "separating_lines_bear": "Linii separate de vânzare",
    "morning_star": "Steaua dimineții", "evening_star": "Steaua serii",
    "morning_doji_star": "Steaua doji a dimineții", "evening_doji_star": "Steaua doji a serii",
    "abandoned_baby_bull": "Copilul abandonat (cumpărare)", "abandoned_baby_bear": "Copilul abandonat (vânzare)",
    "three_white_soldiers": "Trei soldați albi", "three_black_crows": "Trei ciori negre",
    "three_inside_up": "Trei în interior, în sus", "three_inside_down": "Trei în interior, în jos",
    "three_outside_up": "Trei în exterior, în sus", "three_outside_down": "Trei în exterior, în jos",
    "three_stars_south": "Trei stele în sud", "tasuki_gap_up": "Tasuki gap ascendent",
    "tasuki_gap_down": "Tasuki gap descendent", "stick_sandwich": "Sandviș", "advance_block": "Bloc de avans",
    "deliberation": "Deliberare", "unique_three_river": "Trei râuri unic",
    "identical_three_crows": "Trei ciori identice", "tri_star_bull": "Tri-star de cumpărare",
    "tri_star_bear": "Tri-star de vânzare", "rising_three": "Trei metode ascendente",
    "falling_three": "Trei metode descendente", "mat_hold": "Mat hold", "ladder_bottom": "Scara de jos",
}
PATTERN_FIELDS = ("name_ro", "name_en", "look_ro", "means_ro", "confirm_ro", "tip_ro")


def test_patterns_complete_with_fixed_names():
    pats = load("patterns.json")
    assert len(PATTERN_NAMES) == 61
    assert set(pats) == set(PATTERN_NAMES), set(pats) ^ set(PATTERN_NAMES)
    for pid, p in pats.items():
        assert set(p) == set(PATTERN_FIELDS), pid
        assert nonempty(p, PATTERN_FIELDS), pid
        assert p["name_ro"] == PATTERN_NAMES[pid], pid


def test_patterns_match_candle_registry_when_available():
    candles = pytest.importorskip("trader.analysis.candles")
    pats = load("patterns.json")
    assert set(candles.PATTERNS) == set(pats)
    for pid, meta in candles.PATTERNS.items():
        assert meta.name_ro == pats[pid]["name_ro"], pid


# --------------------------------------------------------------------------- indicators

INDICATOR_FAMILIES = {
    "sma": "trend", "ema": "trend", "macd": "trend", "adx": "trend", "psar": "trend",
    "supertrend": "trend", "ichimoku": "trend", "aroon": "trend", "vortex": "trend", "linreg": "trend",
    "multi_timeframe": "trend",
    "rsi": "momentum", "stochastic": "momentum", "stochrsi": "momentum", "williams_r": "momentum",
    "cci": "momentum", "roc_momentum": "momentum", "ultimate_oscillator": "momentum",
    "awesome_oscillator": "momentum", "trix": "momentum", "kst": "momentum",
    "atr": "volatility", "bollinger": "volatility", "keltner": "volatility", "donchian": "volatility",
    "historical_volatility": "volatility",
    "obv": "volume", "ad_line": "volume", "cmf": "volume", "mfi": "volume", "relative_volume": "volume",
    "vwap": "volume", "vw_macd": "volume",
    "support_resistance": "levels", "fibonacci": "levels", "pivot_points": "levels", "prior_levels": "levels",
    "market_structure": "structure", "bos_choch": "structure", "fvg": "structure", "order_block": "structure",
    "divergence": "divergences",
    "double_top_bottom": "figures", "triangles": "figures", "rectangle": "figures", "flags": "figures",
    "head_shoulders": "figures",
}
INDICATOR_FIELDS = ("name_ro", "family", "what_ro", "read_ro", "signals_ro", "tip_ro")
VALID_FAMILIES = {"trend", "momentum", "volatility", "volume", "levels", "structure", "figures", "divergences"}


def test_indicators_complete():
    ind = load("indicators.json")
    assert set(ind) == set(INDICATOR_FAMILIES), set(ind) ^ set(INDICATOR_FAMILIES)
    for key, d in ind.items():
        assert set(d) == set(INDICATOR_FIELDS), key
        assert nonempty(d, INDICATOR_FIELDS), key
        assert d["family"] in VALID_FAMILIES, key
        assert d["family"] == INDICATOR_FAMILIES[key], key


# --------------------------------------------------------------------------- signals

SIGNAL_FAMILIES = {
    **dict.fromkeys(
        "ema20_50_up ema20_50_dn ema200_up ema200_dn golden_cross death_cross macd_up macd_dn macd_zero_up "
        "macd_zero_dn adx_up adx_dn psar_up psar_dn supertrend_up supertrend_dn ichimoku_up ichimoku_dn tk_up "
        "tk_dn aroon_up aroon_dn vortex_up vortex_dn".split(), "trend"),
    **dict.fromkeys(
        "rsi_os_exit rsi_ob_exit rsi_50_up rsi_50_dn stoch_up stoch_dn stochrsi_up stochrsi_dn willr_up "
        "willr_dn cci_up cci_dn roc_up roc_dn ao_up ao_dn trix_up trix_dn kst_up kst_dn uo_up uo_dn".split(),
        "momentum"),
    **dict.fromkeys(
        "bb_lo_reentry bb_up_reentry squeeze_up squeeze_dn keltner_up keltner_dn donchian_up "
        "donchian_dn".split(), "volatility"),
    **dict.fromkeys("obv_up obv_dn cmf_up cmf_dn mfi_up mfi_dn vol_surge_up vol_surge_dn".split(), "volume"),
    **dict.fromkeys("cdl_bull_at_support cdl_bear_at_resistance".split(), "candles"),
    **dict.fromkeys(
        "support_bounce resistance_reject breakout_res breakdown_sup fib_bounce fib_reject high52_break "
        "low52_break".split(), "levels"),
    **dict.fromkeys(
        "bos_up bos_dn choch_up choch_dn fvg_up fvg_dn ob_bull ob_bear trend_turn_up trend_turn_dn".split(),
        "structure"),
    **dict.fromkeys(
        "div_rsi_bull div_rsi_bear div_rsi_hbull div_rsi_hbear div_macd_bull div_macd_bear div_obv_bull "
        "div_obv_bear".split(), "divergences"),
}
FIGURE_NAMES = {
    "double_top": "Dublu vârf", "double_bottom": "Dublu fund", "tri_asc": "Triunghi ascendent",
    "tri_desc": "Triunghi descendent", "tri_sym": "Triunghi simetric", "rect": "Dreptunghi (consolidare)",
    "flag_bull": "Steag de cumpărare", "flag_bear": "Steag de vânzare", "hs_top": "Cap și umeri",
    "hs_bottom": "Cap și umeri inversat",
}


def test_signals_complete():
    sig = load("signals.json")
    assert len(SIGNAL_FAMILIES) == 90
    keys = set(sig) - {"figures"}
    assert keys == set(SIGNAL_FAMILIES), keys ^ set(SIGNAL_FAMILIES)
    for sid, d in sig.items():
        if sid == "figures":
            continue
        assert set(d) == {"explain_ro", "family"}, sid
        assert nonempty(d, ("explain_ro", "family")), sid
        assert d["family"] == SIGNAL_FAMILIES[sid], sid


def test_signal_figures_complete():
    figs = load("signals.json")["figures"]
    assert set(figs) == set(FIGURE_NAMES), set(figs) ^ set(FIGURE_NAMES)
    for kind, d in figs.items():
        assert set(d) == {"name_ro", "explain_ro", "target_ro"}, kind
        assert nonempty(d, ("name_ro", "explain_ro", "target_ro")), kind
        assert d["name_ro"] == FIGURE_NAMES[kind], kind


def test_signals_cover_registry_when_available():
    signals = pytest.importorskip("trader.analysis.signals")
    sig = load("signals.json")
    pats = load("patterns.json")
    for s in signals.REGISTRY:
        if s.id.startswith("fig_"):
            assert s.id[4:].rsplit("_", 1)[0] in sig["figures"], s.id
        elif s.id.startswith("cdl_") and s.id not in sig:
            assert s.id[4:] in pats, s.id
        else:
            assert s.id in sig, s.id
            assert sig[s.id]["family"] == s.family, s.id


def test_figure_names_match_engine_when_available():
    figures = pytest.importorskip("trader.analysis.figures")
    assert figures.FIGURE_NAMES_RO == FIGURE_NAMES


# --------------------------------------------------------------------------- macro events

EVENT_FIELDS = ("key", "currency", "name_ro", "what_ro", "why_ro", "above_ro", "below_ro", "learn_ro")
CURRENCIES = {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY", "RON", "ALL"}
SAMPLE_TITLES = [
    "CPI m/m", "Core CPI y/y", "Non-Farm Employment Change", "Unemployment Rate", "Federal Funds Rate",
    "FOMC Statement", "FOMC Press Conference", "FOMC Meeting Minutes", "Fed Chair Powell Speaks",
    "Main Refinancing Rate", "ECB Press Conference", "Official Bank Rate", "Cash Rate", "Official Cash Rate",
    "BOJ Policy Rate", "Advance GDP q/q", "Prelim GDP q/q", "Retail Sales m/m", "ISM Manufacturing PMI",
    "ISM Services PMI", "Flash Manufacturing PMI", "CB Consumer Confidence", "Prelim UoM Consumer Sentiment",
    "Unemployment Claims", "JOLTS Job Openings", "ADP Non-Farm Employment Change", "Core PCE Price Index m/m",
    "PPI m/m", "Durable Goods Orders m/m", "Crude Oil Inventories", "German ZEW Economic Sentiment",
    "German Ifo Business Climate", "CPI Flash Estimate y/y",
]
# (ForexFactory title, ForexFactory "country" = currency, expected key) under match_event() below.
EVENT_MAPPING = [
    ("CPI m/m", "USD", "us_cpi"), ("CPI y/y", "USD", "us_cpi"), ("Core CPI y/y", "USD", "us_core_cpi"),
    ("Core CPI m/m", "USD", "us_core_cpi"), ("Core PCE Price Index m/m", "USD", "us_pce"),
    ("PPI m/m", "USD", "us_ppi"), ("Core PPI m/m", "USD", "us_ppi"),
    ("ADP Non-Farm Employment Change", "USD", "us_adp"), ("Non-Farm Employment Change", "USD", "us_nfp"),
    ("Unemployment Rate", "USD", "us_unemployment_rate"), ("Average Hourly Earnings m/m", "USD", "us_wages"),
    ("Unemployment Claims", "USD", "us_jobless_claims"), ("JOLTS Job Openings", "USD", "us_jolts"),
    ("Federal Funds Rate", "USD", "fed_rate"), ("FOMC Statement", "USD", "fomc_statement"),
    ("FOMC Press Conference", "USD", "fomc_press"), ("FOMC Meeting Minutes", "USD", "fomc_minutes"),
    ("Fed Chair Powell Speaks", "USD", "fed_chair"), ("Fed Chair Powell Testifies", "USD", "fed_chair"),
    ("FOMC Member Waller Speaks", "USD", "fed_speakers"),
    ("Advance GDP q/q", "USD", "us_gdp"), ("Prelim GDP q/q", "USD", "us_gdp"), ("Final GDP q/q", "USD", "us_gdp"),
    ("Retail Sales m/m", "USD", "us_retail_sales"), ("Core Retail Sales m/m", "USD", "us_retail_sales"),
    ("ISM Manufacturing PMI", "USD", "us_ism_manufacturing"), ("ISM Services PMI", "USD", "us_ism_services"),
    ("Flash Manufacturing PMI", "USD", "us_flash_pmi"), ("Flash Services PMI", "USD", "us_flash_pmi"),
    ("CB Consumer Confidence", "USD", "us_consumer_confidence"),
    ("Prelim UoM Consumer Sentiment", "USD", "us_consumer_sentiment"),
    ("Durable Goods Orders m/m", "USD", "us_durable_goods"),
    ("Crude Oil Inventories", "USD", "us_crude_inventories"),
    ("Housing Starts", "USD", "us_housing"), ("Building Permits", "USD", "us_housing"),
    ("Existing Home Sales", "USD", "us_housing"),
    ("Trade Balance", "USD", "trade_balance"),
    ("Main Refinancing Rate", "EUR", "ecb_rate"), ("Monetary Policy Statement", "EUR", "ecb_rate"),
    ("ECB Press Conference", "EUR", "ecb_press"), ("ECB President Lagarde Speaks", "EUR", "ecb_press"),
    ("CPI Flash Estimate y/y", "EUR", "eu_cpi"), ("Core CPI Flash Estimate y/y", "EUR", "eu_cpi"),
    ("German Prelim CPI m/m", "EUR", "de_cpi"),
    ("Flash Manufacturing PMI", "EUR", "eu_pmi"), ("German Flash Manufacturing PMI", "EUR", "eu_pmi"),
    ("German ZEW Economic Sentiment", "EUR", "de_zew"), ("German Ifo Business Climate", "EUR", "de_ifo"),
    ("Official Bank Rate", "GBP", "boe_rate"), ("CPI y/y", "GBP", "uk_cpi"),
    ("BOJ Policy Rate", "JPY", "boj_rate"), ("Cash Rate", "AUD", "rba_rate"),
    ("Official Cash Rate", "NZD", "rbnz_rate"), ("Overnight Rate", "CAD", "boc_rate"),
    ("SNB Policy Rate", "CHF", "snb_rate"),
    ("CPI y/y", "CNY", "cn_cpi"), ("GDP q/q", "CNY", "cn_gdp"), ("Manufacturing PMI", "CNY", "cn_pmi"),
    ("Caixin Manufacturing PMI", "CNY", "cn_pmi"),
    ("BNR Interest Rate Decision", "RON", "bnr_rate"), ("Romanian CPI y/y", "RON", "ro_cpi"),
    ("OPEC Meetings", "ALL", "opec_meeting"), ("OPEC-JMMC Meetings", "ALL", "opec_meeting"),
    ("BOE Gov Bailey Speaks", "GBP", "central_bank_speech"), ("BOJ Press Conference", "JPY", "central_bank_speech"),
    ("RBA Press Conference", "AUD", "central_bank_speech"),
    ("CPI m/m", "CAD", "cpi_other"), ("Employment Change", "AUD", "jobs_other"),
    ("Unemployment Rate", "CAD", "jobs_other"), ("Claimant Count Change", "GBP", "jobs_other"),
    ("GDP m/m", "GBP", "gdp_other"), ("Retail Sales m/m", "GBP", "retail_sales_other"),
    ("Flash Manufacturing PMI", "GBP", "pmi_other"), ("Trade Balance", "CNY", "trade_balance"),
]


def match_event(events: list[dict], title: str, currency: str) -> str | None:
    """Intended lookup: the first entry (file order) with the event's own currency whose regex matches;
    otherwise the first matching "ALL" entry (global or generic explanations); otherwise None."""
    def first(cands):
        for ev in cands:
            if any(re.search(p, title, re.IGNORECASE) for p in ev["match"]):
                return ev["key"]
        return None
    return (first([e for e in events if e["currency"] == currency])
            or first([e for e in events if e["currency"] == "ALL"]))


def test_events_well_formed():
    events = load("events.json")
    assert isinstance(events, list) and len(events) >= 30
    keys = [e["key"] for e in events]
    assert len(keys) == len(set(keys)), "duplicate event keys"
    for e in events:
        assert set(e) == set(EVENT_FIELDS) | {"match", "importance"}, e.get("key")
        assert nonempty(e, EVENT_FIELDS), e["key"]
        assert e["currency"] in CURRENCIES, e["key"]
        assert type(e["importance"]) is int and 1 <= e["importance"] <= 3, e["key"]
        assert isinstance(e["match"], list) and e["match"], e["key"]
        for p in e["match"]:
            re.compile(p, re.IGNORECASE)


@pytest.mark.parametrize("title", SAMPLE_TITLES)
def test_every_sample_title_is_matched(title):
    events = load("events.json")
    assert any(re.search(p, title, re.IGNORECASE) for e in events for p in e["match"]), title


@pytest.mark.parametrize("title,currency,expected", EVENT_MAPPING)
def test_event_lookup_by_title_and_currency(title, currency, expected):
    assert match_event(load("events.json"), title, currency) == expected


def test_events_required_topics_present():
    keys = {e["key"] for e in load("events.json")}
    required = {"boc_rate", "snb_rate", "rbnz_rate", "cn_cpi", "cn_gdp", "cn_pmi", "uk_cpi", "de_cpi",
                "us_wages", "us_housing", "trade_balance", "opec_meeting", "bnr_rate", "ro_cpi"}
    assert required <= keys, required - keys
    ron = {e["key"]: e["currency"] for e in load("events.json") if e["key"] in ("bnr_rate", "ro_cpi")}
    assert ron == {"bnr_rate": "RON", "ro_cpi": "RON"}


# --------------------------------------------------------------------------- news categories

NEWS_FIELDS = ("key", "scope", "label_ro", "means_ro", "impact_ro", "action_ro")
NEWS_REQUIRED = {
    "earnings_beat", "earnings_miss", "guidance_raised", "guidance_cut", "analyst_upgrade", "analyst_downgrade",
    "price_target_raised", "price_target_cut", "acquisition_target", "acquirer", "buyback", "dividend_raised",
    "dividend_cut", "lawsuit", "regulator_probe", "fine_penalty", "product_recall", "fda_approval",
    "fda_rejection", "trial_success", "trial_failure", "layoffs", "ceo_exit", "ceo_new", "bankruptcy",
    "rating_downgrade", "debt_default", "sanctions", "tariffs", "strike", "cyberattack", "short_report",
    "contract_win", "stock_split", "ipo", "insider_buying", "insider_selling", "rate_hike", "rate_cut",
    "inflation_hot", "inflation_cool", "jobs_strong", "jobs_weak", "geopolitical", "opec_cut", "crypto_hack",
    "crypto_etf", "crypto_crackdown",
}
# (English headline, expected FIRST matching category in file order; None = no category)
HEADLINES = [
    ("Nvidia beats estimates as data-center revenue soars", "earnings_beat"),
    ("Apple tops Wall Street expectations on strong iPhone sales", "earnings_beat"),
    ("Netflix misses subscriber estimates, shares tumble", "earnings_miss"),
    ("Nike cuts full-year guidance as China sales slump", "guidance_cut"),
    ("Microsoft raises outlook after strong cloud growth", "guidance_raised"),
    ("Goldman Sachs upgrades Apple to buy", "analyst_upgrade"),
    ("Goldman downgrades Nike to neutral", "analyst_downgrade"),
    ("Morgan Stanley cuts Tesla price target to $300", "price_target_cut"),
    ("UBS raises Nvidia price target to $200", "price_target_raised"),
    ("Activision agrees to be acquired by Microsoft", "acquisition_target"),
    ("Walgreens to be taken private by Sycamore in $10 billion deal", "acquisition_target"),
    ("Microsoft to acquire Activision Blizzard for $69 billion", "acquirer"),
    ("Apple announces record $110 billion buyback", "buyback"),
    ("Coca-Cola raises dividend for 62nd straight year", "dividend_raised"),
    ("Intel suspends dividend to conserve cash", "dividend_cut"),
    ("J&J faces thousands of lawsuits over talc products", "lawsuit"),
    ("Court dismisses shareholder lawsuit against Meta", "legal_win"),
    ("Google wins appeal against EU fine", "legal_win"),
    ("Apple faces EU antitrust probe over App Store", "regulator_probe"),
    ("DOJ sues Apple in antitrust case", "regulator_probe"),
    ("EU fines Google €2.4 billion over shopping service", "fine_penalty"),
    ("Tesla recalls 2 million vehicles", "product_recall"),
    ("Ford recalls 1.9 million SUVs over brake issue", "product_recall"),
    ("Pfizer wins FDA approval for new migraine drug", "fda_approval"),
    ("FDA rejects Biogen's ALS drug, issues complete response letter", "fda_rejection"),
    ("Moderna vaccine trial fails to meet primary endpoint", "trial_failure"),
    ("Novo Nordisk shares sink as CagriSema trial disappoints", "trial_failure"),
    ("Eli Lilly obesity drug succeeds in late-stage trial", "trial_success"),
    ("Amazon to cut 14,000 corporate jobs", "layoffs"),
    ("Pfizer to cut 500 jobs at Michigan plant", "layoffs"),
    ("Intel CEO Pat Gelsinger steps down", "ceo_exit"),
    ("Disney CEO Bob Iger to step down", "ceo_exit"),
    ("Starbucks names Brian Niccol as new CEO", "ceo_new"),
    ("Spirit Airlines files for Chapter 11 bankruptcy", "bankruptcy"),
    ("Moody's downgrades US credit rating to Aa1", "rating_downgrade"),
    ("Boeing rating cut to junk by S&P", "rating_downgrade"),
    ("Fitch upgrades Italy to BBB+", "rating_upgrade"),
    ("Evergrande defaults on dollar bonds", "debt_default"),
    ("US imposes new sanctions on Russian oil companies", "sanctions"),
    ("Trump announces 25% tariffs on imported cars", "tariffs"),
    ("China retaliates with tariffs on US goods", "tariffs"),
    ("US and China agree to 90-day tariff truce", "trade_deal"),
    ("Boeing machinists go on strike", "strike"),
    ("Hackers steal customer data in AT&T breach", "cyberattack"),
    ("Super Micro shares plunge after Hindenburg short report", "short_report"),
    ("CrowdStrike lands $100 million government contract", "contract_win"),
    ("Apple and OpenAI announce partnership", "contract_win"),
    ("Nvidia announces 10-for-1 stock split", "stock_split"),
    ("Company announces 1-for-20 reverse stock split", "reverse_split"),
    ("Reddit prices IPO at top of range", "ipo"),
    ("Rivian plans $1.5 billion convertible notes offering", "share_offering"),
    ("Tesla shares rise after CEO Musk buys $1 billion of stock", "insider_buying"),
    ("Visa CFO sells $5 million in shares", "insider_selling"),
    ("Elliott takes $2.5 billion stake in Southwest Airlines", "investor_stake_up"),
    ("Berkshire Hathaway trims Apple stake again", "investor_stake_down"),
    ("Fed raises interest rates by 25 basis points", "rate_hike"),
    ("Bank of Japan raises rates to highest since 2008", "rate_hike"),
    ("Fed's Powell pushes back against rate cuts", "rate_hike"),
    ("Fed cuts rates by half a percentage point", "rate_cut"),
    ("Dovish Fed lifts stocks", "rate_cut"),
    ("ECB holds rates steady as inflation eases", "rate_hold"),
    ("BNR keeps key rate at 6.5%", "rate_hold"),
    ("US inflation rises more than expected in March", "inflation_hot"),
    ("Hotter-than-expected CPI sends stocks tumbling", "inflation_hot"),
    ("Hot CPI dims hopes for rate cuts", "inflation_hot"),
    ("Euro zone inflation cools to 2.2% in October", "inflation_cool"),
    ("US consumer prices rise less than expected", "inflation_cool"),
    ("US producer prices fall unexpectedly", "inflation_cool"),
    ("US economy adds 275,000 jobs, beating expectations", "jobs_strong"),
    ("Unemployment rate falls to 3.9% as hiring picks up", "jobs_strong"),
    ("Jobless claims jump to highest since 2023", "jobs_weak"),
    ("Payrolls disappoint as hiring slows sharply", "jobs_weak"),
    ("Israel launches airstrikes on Iran, oil jumps", "geopolitical"),
    ("Russia launches massive missile attack on Ukraine", "geopolitical"),
    ("OPEC+ agrees to deepen output cuts", "opec_cut"),
    ("Saudi Arabia, OPEC+ to raise oil output in July", "opec_raise"),
    ("Bitcoin exchange hacked, $200 million stolen", "crypto_hack"),
    ("Crypto lender hit by $100 million exploit", "crypto_hack"),
    ("SEC approves first spot bitcoin ETFs", "crypto_etf"),
    ("Bitcoin ETFs see record outflows as prices slide", "crypto_etf_outflows"),
    ("Binance hit with SEC lawsuit over unregistered securities", "crypto_crackdown"),
    ("SEC drops case against Coinbase", "legal_win"),
    ("Romania's BET index hits record high", "romania_market"),
    ("Banca Transilvania raportează profit record", "romania_market"),
    ("Powell says Fed in no hurry to cut rates", "rate_hike"),
    ("Fed minutes show officials wary of cutting rates too soon", "rate_hike"),
    ("Japan's Nikkei plunges as yen surges after BOJ hike", "rate_hike"),
    ("Wages rise faster than expected, stoking inflation fears", "inflation_hot"),
    ("Boeing to cut 10% of workforce", "layoffs"),
    ("Paramount accepts $8 billion offer from Skydance", "acquisition_target"),
    ("Arm stock soars in Nasdaq debut", "ipo"),
    ("Jensen Huang sells $500 million of Nvidia shares under trading plan", "insider_selling"),
    ("Jefferies initiates coverage of Palantir with buy rating", "analyst_upgrade"),
    ("Russia-Ukraine ceasefire talks lift European stocks", "peace_progress"),
    ("Oil prices jump after Iran seizes tanker in Strait of Hormuz", "geopolitical"),
    ("MicroStrategy buys another 10,000 bitcoin", None),
    ("S&P 500 cuts losses as tech rebounds", None),
    ("US retail sales beat expectations in May", None),
    ("Is Nvidia stock a buy right now?", None),
    ("Stocks to buy now: 3 AI winners", None),
    ("Apple unveils new iPhone at September event", None),
    ("What to watch in markets this week", None),
]


def categorize(cats: list[dict], headline: str) -> str | None:
    for c in cats:
        if any(re.search(p, headline, re.IGNORECASE) for p in c["match"]):
            return c["key"]
    return None


def test_news_categories_well_formed():
    cats = load("news_categories.json")
    assert isinstance(cats, list) and len(cats) >= 35
    keys = [c["key"] for c in cats]
    assert len(keys) == len(set(keys)), "duplicate category keys"
    assert NEWS_REQUIRED <= set(keys), NEWS_REQUIRED - set(keys)
    for c in cats:
        assert set(c) == set(NEWS_FIELDS) | {"match", "direction", "strength"}, c.get("key")
        assert nonempty(c, NEWS_FIELDS), c["key"]
        assert c["scope"] in {"company", "sector", "market", "macro", "crypto"}, c["key"]
        assert type(c["direction"]) is int and c["direction"] in (-1, 0, 1), c["key"]
        assert type(c["strength"]) is int and 1 <= c["strength"] <= 3, c["key"]
        assert isinstance(c["match"], list) and c["match"], c["key"]
        for p in c["match"]:
            re.compile(p, re.IGNORECASE)


def test_news_headline_table_is_large_and_covers_required_categories():
    expected = {k for _, k in HEADLINES if k}
    assert len(HEADLINES) >= 25
    assert NEWS_REQUIRED <= expected, NEWS_REQUIRED - expected


@pytest.mark.parametrize("headline,expected", HEADLINES)
def test_news_first_matching_category(headline, expected):
    assert categorize(load("news_categories.json"), headline) == expected


# --------------------------------------------------------------------------- glossary

GLOSSARY_REQUIRED = [
    "acțiune fracționată", "after-hours", "backtest", "bce", "bid/ask", "bnr", "breakout", "capitalizare",
    "cfd", "comision", "consolidare", "conversie valutară", "corp", "day trading", "declarația unică",
    "divergență", "dividend", "dobândă de politică monetară", "drawdown", "etc", "etf", "expectanță",
    "fals breakout", "fed", "fitil", "gap", "indice bursier", "inflație", "interval de timp", "levier",
    "lichiditate", "long", "lumânare japoneză", "marjă", "obligațiune", "ordin la piață", "ordin limită",
    "paper trading", "pre-market", "pullback", "r (unitate de risc)", "randament", "raport risc/câștig",
    "recesiune", "rezistență", "risk-off", "risk-on", "scalping", "short", "slippage", "spread", "stop-loss",
    "supracumpărat", "supravândut", "suport", "swap/overnight", "swing trading", "take-profit",
    "trailing stop", "trend", "volatilitate", "volum", "win rate",
]


def test_glossary():
    gl = load("glossary.json")
    assert isinstance(gl, list) and len(gl) >= 60
    terms = [g["term"] for g in gl]
    for g in gl:
        assert set(g) == {"term", "def_ro"}, g
        assert nonempty(g, ("term", "def_ro")), g
    folded = [t.casefold() for t in terms]
    assert len(folded) == len(set(folded)), "duplicate glossary terms"
    assert terms == sorted(terms, key=ro_key), "glossary must be sorted alphabetically (Romanian order)"
    missing = [r for r in GLOSSARY_REQUIRED if not any(t.startswith(r) for t in folded)]
    assert not missing, missing


# --------------------------------------------------------------------------- ui

def test_ui():
    ui = load("ui.json")
    assert set(ui) == {"verdicts", "confidence", "labels", "moods", "risk_flags", "position_actions",
                       "onboarding", "disclaimer"}
    assert set(ui["verdicts"]) == {"CUMPĂRĂ", "AȘTEAPTĂ", "VINDE", "FĂRĂ ANALIZĂ"}
    assert set(ui["confidence"]) == {"ridicată", "medie", "scăzută"}
    assert set(ui["labels"]) == {"credibil", "slab", "zgomot"}
    assert set(ui["moods"]) == {"LINIȘTE", "PRUDENȚĂ", "PERICOL"}
    assert set(ui["risk_flags"]) == {"earnings", "macro", "volatil", "news", "illiquid", "not_tradable", "rr"}
    assert set(ui["position_actions"]) == {"PĂSTREAZĂ", "MUTĂ STOP-UL", "IA PROFIT PARȚIAL", "IEȘI"}
    for section in ("verdicts", "confidence", "labels", "moods", "risk_flags", "position_actions"):
        assert all(isinstance(v, str) and v.strip() for v in ui[section].values()), section
    assert isinstance(ui["onboarding"], list) and 5 <= len(ui["onboarding"]) <= 8
    assert "Dacă o ai, ieși sau strânge stop-ul; nu o cumpăra acum." in ui["verdicts"]["VINDE"]
    assert "short" in ui["verdicts"]["VINDE"]
    assert ui["disclaimer"] == ("Analiză automată, cu scop educațional. Nu este consultanță financiară "
                                "autorizată. Deciziile și riscul îți aparțin.")
