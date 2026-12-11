"""Validates the Romanian knowledge base in engine/trader/knowledge/*.json."""
from __future__ import annotations

import importlib
import importlib.util
import json
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

KB = Path(__file__).resolve().parents[1] / "trader" / "knowledge"
UNIVERSE = KB.parent / "universe_static.json"
FILES = ("patterns.json", "indicators.json", "signals.json", "events.json",
         "news_categories.json", "glossary.json", "ui.json", "execution.json")
CEDILLA = ("ş", "ţ", "Ş", "Ţ")      # ş ţ Ş Ţ: wrong letters, Romanian uses ș ț
RO_ALPHABET = "aăâbcdefghiîjklmnopqrsștțuvwxyz"
# Deliberate exceptions to the whitespace rules, by walk_strings path. execution.json maps the empty Yahoo suffix
# (US stocks) to ".US", and the fragments tips.js appends right after a word start with one space:
# „{country_ro}{big}” and „{entry}{entry_alt_part}”.
EMPTY_OK = {"execution.json": {"$.xtb_suffix.(key)"}}
LEADING_SPACE_OK = {"execution.json": re.compile(r"\$\.costs\.buy_tax_big_ro\..+|\$\.steps\.real\.entry_alt_part")}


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
    def not_json(const):
        raise AssertionError(f"{name}: {const} is not valid JSON")

    raw = (KB / name).read_bytes().decode("utf-8")          # strict decode: must be valid UTF-8
    # Strict parse: Python reads (and json.dumps writes) NaN and Infinity, but the browser's JSON.parse rejects the
    # whole file, and the app then silently loses every text in it.
    data = json.loads(raw, parse_constant=not_json)
    found = [c for c in CEDILLA if c in raw]
    assert not found, f"{name}: cedilla letters {found}; use ș ț (comma below)"
    lead_ok = LEADING_SPACE_OK.get(name)
    for path, s in walk_strings(data):
        if s == "" and path in EMPTY_OK.get(name, ()):
            continue
        assert s.strip(), f"{name}: empty string at {path}"
        body = s[1:] if lead_ok and lead_ok.fullmatch(path) and s.startswith(" ") else s
        assert body == body.strip(), f"{name}: leading/trailing whitespace at {path}"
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
    # the XTB terms of the execution tips (execution.json lessons link to them)
    xtb_terms = {"Buy Limit / Sell Limit", "Sell Stop", "Pre-deschidere", "xStation", "Levier (leverage)"}
    assert xtb_terms <= set(terms), xtb_terms - set(terms)
    defs = {g["term"]: g["def_ro"] for g in gl}
    assert "Sell Stop" in defs["Stop-loss"]                 # on real shares XTB takes no stop with the buy
    assert "XTB" in defs["Trailing stop"]                   # none on XTB shares and ETFs
    assert "fără levier" in defs["Swap/overnight"]          # a CFD pays it even without leverage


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
    assert "Sell Stop" in ui["onboarding"][5]               # XTB takes the stop as a separate order after the buy
    assert "Dacă o ai, ieși sau strânge stop-ul; nu o cumpăra acum." in ui["verdicts"]["VINDE"]
    assert "short" in ui["verdicts"]["VINDE"]
    assert ui["disclaimer"] == ("Analiză automată, cu scop educațional. Nu este consultanță financiară "
                                "autorizată. Deciziile și riscul îți aparțin.")


# --------------------------------------------------------------------------- execution tips (XTB)

EXEC_KEYS = ["as_of", "sources", "thresholds", "hold", "classes", "financing", "costs", "stock_cfd", "cfd_contracts",
             "cfd_map", "proxies", "inverse", "etc", "xtb_symbols", "xtb_suffix", "sessions", "us_data",
             "margin_levels", "loss_share", "tax", "protection", "default_acc_ccys", "acc_ccy_choices", "radar_ro",
             "tips", "levier", "steps", "portfolio", "settings_ro", "summary_ro", "lessons"]
AS_OF_PATHS = {"$.as_of", "$.financing.as_of", "$.stock_cfd.as_of", "$.cfd_contracts.as_of", "$.xtb_symbols.as_of",
               "$.loss_share.as_of"}
VEHICLES = {"stock_us": "real", "stock_eu": "real", "etf": "real", "stock_ro": "none_at_broker", "crypto": "cfd_only",
            "index": "context", "commodity": "context", "forex": "context"}
THRESHOLDS = {"risk_max_pct": 1, "atr_pct_max": 2.0, "cost_max_r": 0.07, "margin_cover": 3, "probation_trades": 30,
              "experience_days": 90, "cooling_days": 7, "earnings_window_days": 28, "earnings_half_days": 14,
              "max_lev_choices": [1, 1.5, 2]}
# Tip id -> (severity, tier, rank, lesson), in the plan's order: tips.js TIP_IDS is parity-tested against the file.
# rezultate and risc_total keep their first severity; tips.js sets it from the date or the risk (spec §2.6, §2.11).
TIPS = {
    "veh_real_stock": ("info", 0, 0, "cfd-sau-real"), "veh_real_etf": ("info", 0, 0, "cfd-sau-real"),
    "veh_real_etc": ("info", 0, 0, "cfd-sau-real"), "veh_real_etc_futures": ("info", 0, 0, "cfd-sau-real"),
    "veh_etf_other_listing": ("atenție", 0, 0, "cfd-sau-real"), "veh_proxy": ("info", 0, 0, "cfd-sau-real"),
    "veh_inverse": ("atenție", 0, 0, "cfd-sau-real"), "veh_context": ("atenție", 0, 0, "cfd-sau-real"),
    "veh_forex": ("info", 0, 0, "valuta"), "veh_crypto": ("avertisment", 0, 0, "crypto"),
    "veh_bvb": ("avertisment", 0, 0, "bvb"), "short_detinut": ("info", 0, 0, "short"),
    "short_nu": ("atenție", 0, 0, "short"), "ordin_limita": ("info", 2, 20, "ordine"),
    "ordin_stop": ("atenție", 2, 10, "ordine"), "ordin_program": ("info", 2, 30, "ordine"),
    "fara_trailing": ("info", 2, 40, "ordine"), "ore_extinse": ("info", 2, 60, "momentul"),
    "simbol_xtb": ("info", 2, 70, "ordine"), "alerta_tinta": ("info", 0, 0, "ordine"),
    "alerta_asteapta": ("info", 1, 80, "ordine"), "deschidere": ("info", 2, 50, "momentul"),
    "rezultate": ("avertisment", 1, 20, "momentul"), "macro": ("atenție", 1, 30, "momentul"),
    "pericol": ("atenție", 1, 10, "momentul"), "valuta_subcont": ("info", 1, 70, "valuta"),
    "valuta_conversie": ("atenție", 1, 40, "valuta"), "fractiuni": ("info", 1, 60, "fractiuni"),
    "bvb_ordine": ("info", 1, 55, "bvb"), "fara_stop": ("avertisment", 0, 10, "ordine"),
    "risc_total": ("atenție", 0, 20, "corelatie"), "corelatie": ("atenție", 0, 30, "corelatie"),
    "ritm": ("atenție", 0, 40, "greseli"), "deja_detinut": ("atenție", 0, 50, "greseli"),
    "cont_vechi": ("atenție", 0, 60, None), "impozit": ("info", 2, 80, "impozit"),
    "impozit_un_an": ("info", 0, 70, "impozit"), "taxa_cumparare": ("info", 1, 50, "costuri"),
    "poz_iesi": ("atenție", 0, 10, "ordine"), "poz_partial": ("info", 0, 10, "ordine"),
    "poz_muta_stop": ("info", 0, 10, "ordine"), "poz_pune_stop": ("avertisment", 0, 20, "ordine"),
    "poz_fara_medie": ("info", 0, 50, "greseli"), "poz_valuta": ("info", 0, 60, "valuta"),
    "poz_cost_noapte": ("atenție", 0, 40, "crypto"), "poz_marja": ("atenție", 0, 30, "protectie"),
}
TIP_VARIANTS = {
    "short_detinut": {"iesi", "pastreaza", "other"}, "alerta_tinta": {"radar", "xstation"},
    "rezultate": {"buy_near", "buy_far", "held"}, "macro": {"usd", "other"}, "poz_iesi": {"real", "cfd", "bvb"},
    "poz_partial": {"real_low", "real_raised", "cfd", "bvb"},
    "poz_muta_stop": {"real", "cfd_crypto", "cfd_stock", "bvb"}, "poz_pune_stop": {"real", "cfd", "bvb"},
}
TIP_FIELDS = {"severity", "tier", "rank", "lesson", "href", "title_ro", "title_flag_ro", "text_ro", "variants",
              "azi_ro", "action_ro"}
AZI_TIPS = {"rezultate", "macro", "valuta_conversie", "valuta_subcont", "taxa_cumparare", "fractiuni", "deschidere"}
# Every {placeholder} the copy may use: the union of those in spec §2–§3 (tips.js fills them).
PLACEHOLDERS = set(
    "name p1 p1_xtb p1_verdict etf_kind note commodity_gen cfd_year omi_as_of xtb_symbol entry entry_alt_part stop t1 "
    "qty half rest half_qty stop_now stop_new stop_target raise action when date_ro earnings_ro open open30 us_open "
    "us_close us_data market ccy fee fee_sell fee_share unit_sg pct country_ro big amount sym rho theme_risk "
    "total_risk n n_poz risk account accrued per_night n_zile level_part level V loss cost_max sessions_max conf "
    "class_name avg atr min_acc min_loss min_pct cfd_name value rec_loss step free x max thr_money cost_share cost_R "
    "gain_t1 fin_exp fin_max nights_exp nights_max markup conv_part conv margin_min gap gap_loss gap_R gap_loss_fit "
    "ideal_qty V_inst financing_as_of min_value_text clause city_ro entry_alt sell_stop stop_pct fit_qty reason title "
    "text".split())
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-ZĂÂÎȘȚ„«])")
# Never in the copy: promises of gains, and „stopul”/„stopuri” (always „stop-ul”, „stop-uri”).
BANNED = ("câștig sigur", "profit garantat", "fără risc", "sigur crește",
          "avantaj", "vei câștiga", "câștigi ~")
STOPUL = re.compile(r"\bstopul\b|\bstopuri", re.IGNORECASE)
LESSONS = ["levier", "cfd-sau-real", "costuri", "short", "ordine", "momentul", "valuta", "fractiuni", "bvb", "crypto",
           "corelatie", "impozit", "greseli", "protectie"]
# levier.reasons: one key per row of spec §3.6, the variant after a dot. A „(same)” cell is stored once: that row has
# no label_ro or cond_ro and falls back to the first key of the same gate. So which rows have their own label and
# condition is pinned: a lost label would show another row's text.
LEVIER_REASONS = ["crypto", "vehicle.min", "vehicle.unknown", "vehicle.policy", "stop", "risk", "owner_cfd",
                  "experience.none", "experience.recent", "experience.cooling", "owner_lev", "probation.none",
                  "probation.few", "probation.negative", "credible", "events.earnings", "events.unknown",
                  "events.macro", "events.calendar", "vol.atr", "vol.pericol", "vol.unknown", "vol.mood", "liquid",
                  "liquid.unknown", "portfolio.nostop", "portfolio.over", "portfolio.unknown", "theme", "theme.unknown",
                  "pace", "min_size", "min_size.unknown", "cost", "cost.unknown", "exposure", "margin"]
OWNER_GATES = ("owner_cfd", "experience", "owner_lev", "probation")
OTHER_GATES = ("credible", "events", "vol", "liquid", "portfolio", "theme", "pace", "min_size", "cost", "exposure",
               "margin")
# The rows without a label_ro: „—” (never a reason row) or a „(same)” label cell. Every other row has its own label;
# only the first row of each gate has a cond_ro, because every later cond_ro cell is „(same)”.
LEVIER_NO_LABEL = {"crypto", "vehicle.min", "vehicle.unknown", "vehicle.policy", "stop", "risk", "experience.recent"}
SETTINGS_RO = {"cont_help", "ccy_label", "ccy_help", "ccy_main", "ccy_last", "card_title", "card_sub", "switch_title",
               "switch_help", "sheet_title", "sheet_intro", "sheet_checks", "sheet_help", "sheet_ok", "sheet_cancel",
               "toast_on", "toast_on_nofirst", "seg_label", "seg_options", "seg_help", "seg_disabled", "seg_toast"}
HHMM = re.compile(r"\d{2}:\d{2}")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Stable facts, pinned to spec §4.2 and F45 (they change rarely, unlike the weekly swap rates). A typo would move the
# times in the „deschidere” tip and in step 2, or the CFD minimum behind the levier lesson's „~1.200 €”.
SESSIONS = {code: dict(zip(("tz", "open", "close", "city_ro"), row)) for code, row in {
    "US": ("America/New_York", "09:30", "16:00"), "XETRA": ("Europe/Berlin", "09:00", "17:30", "Frankfurt"),
    "PAR": ("Europe/Paris", "09:00", "17:30", "Paris"), "AMS": ("Europe/Paris", "09:00", "17:30", "Amsterdam"),
    "LSE": ("Europe/London", "08:00", "16:30", "Londra"), "BME": ("Europe/Madrid", "09:00", "17:30", "Madrid"),
    "MIL": ("Europe/Rome", "09:00", "17:30", "Milano"), "SIX": ("Europe/Zurich", "09:00", "17:30", "Zürich"),
    "STO": ("Europe/Stockholm", "09:00", "17:30", "Stockholm"),
    "WSE": ("Europe/Warsaw", "09:00", "17:00", "Varșovia")}.items()}
US_DATA = {"tz": "America/New_York", "time": "08:30"}
CFD_CONTRACTS = {cfd: dict(zip(("lot_value", "lot_ccy", "min_lots", "lot_step"), row)) for cfd, row in {
    "DE40": (25, "EUR", 0.002, 0.001), "EU50": (10, "EUR", 0.01, 0.01), "FRA40": (10, "EUR", 0.01, 0.01),
    "UK100": (10, "GBP", 0.01, 0.01), "US100": (20, "USD", 0.003, 0.001), "US30": (5, "USD", 0.005, 0.005),
    "US500": (50, "USD", 0.005, 0.005)}.items()}
RO_MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
             "octombrie", "noiembrie", "decembrie")


def sentences(text: str) -> list[str]:
    """The sentences of a template, each {placeholder} read as one word."""
    return [s for s in SENTENCE_BREAK.split(PLACEHOLDER.sub("X", text)) if s.strip()]


def word_count(title: str) -> int:
    """Words of a title; a {placeholder} counts as one."""
    return len(PLACEHOLDER.sub("X", title).split())


def ro_date(iso: str) -> str:
    """An ISO date the way the copy writes it: "2026-12-07" -> „7 decembrie 2026”."""
    d = date.fromisoformat(iso)
    return f"{d.day} {RO_MONTHS[d.month - 1]} {d.year}"


def as_of_fields(obj, path="$"):
    """Yield (path, value) for every "as_of" key in a JSON tree."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "as_of":
                yield f"{path}.{k}", v
            yield from as_of_fields(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from as_of_fields(v, f"{path}[{i}]")


def test_execution():
    """The facts: sections, classes, pinned thresholds, exchange hours and CFD contracts, dated sources."""
    ex = load("execution.json")
    assert list(ex) == EXEC_KEYS
    assert {cls: c["vehicle"] for cls, c in ex["classes"].items()} == VEHICLES
    assert {k: ex["thresholds"].get(k) for k in THRESHOLDS} == THRESHOLDS
    assert ex["stock_cfd"]["margin_assumed_pct"] == 50
    assert set(ex["default_acc_ccys"]) <= set(ex["acc_ccy_choices"])
    assert set(ex["radar_ro"]) == {"entry_cfd_only", "entry_none_at_broker"}
    assert f'{ex["loss_share"]["pct"]}%' in ex["loss_share"]["text_ro"]
    for code, s in ex["sessions"].items():
        ZoneInfo(s["tz"])                                   # raises for an unknown zone
        assert HHMM.fullmatch(s["open"]) and HHMM.fullmatch(s["close"]), code
    ZoneInfo(ex["us_data"]["tz"])
    assert HHMM.fullmatch(ex["us_data"]["time"])
    assert ex["sessions"] == SESSIONS
    assert ex["us_data"] == US_DATA
    assert {cfd: c for cfd, c in ex["cfd_contracts"].items() if cfd != "as_of"} == CFD_CONTRACTS
    dates = dict(as_of_fields(ex))
    assert set(dates) == AS_OF_PATHS, set(dates) ^ AS_OF_PATHS
    for path, d in dates.items():
        assert isinstance(d, str) and ISO_DATE.fullmatch(d) and date.fromisoformat(d), path


def test_execution_restated_figures():
    """Dated figures that the copy repeats follow their facts, so a refresh that misses a restatement fails."""
    ex = load("execution.json")
    share = ex["loss_share"]
    shown = date.fromisoformat(share["as_of"])
    month = f"{RO_MONTHS[shown.month - 1]} {shown.year}"            # „(cifra afișată … în decembrie 2026)”
    retail = {path: s for path, s in walk_strings(ex) if "dintre conturile de retail" in s}
    assert len(retail) >= 3, sorted(retail)     # the POATE disclosure, the CFD consent checkbox, the levier lesson
    for path, s in retail.items():
        assert f'{share["pct"]}%' in s and month in s, (path, s)
    costuri = " ".join(sec["p_ro"] for les in ex["lessons"] if les["id"] == "costuri" for sec in les["sections"])
    fin = ex["financing"]
    assert ro_date(fin["as_of"]) in costuri                                     # „în vigoare la 7 decembrie 2026”
    assert f'{fin["rates"]["stock:USD"][0]}%'.replace(".", ",") in costuri    # „250 € × 0,02367% × 28”


def test_execution_universe_and_financing():
    """Proxies, XTB symbols, ETCs and CFD names agree with the universe and with the financing table; every market
    with a real vehicle has its hours and XTB suffix."""
    from trader import universe as U

    ex = load("execution.json")
    universe = json.loads(UNIVERSE.read_text(encoding="utf-8"))
    tradable = {i["symbol"]: i["tradable"] for i in universe}
    etfs = {i["symbol"] for i in universe if i["cls"] == "etf"}
    xtb = ex["xtb_symbols"]["map"]
    assert set(xtb) == etfs, set(xtb) ^ etfs
    assert all(v is None or (isinstance(v, str) and v) for v in xtb.values())
    for key, proxies in ex["proxies"].items():
        assert tradable.get(key) is False, key
        for p in proxies:
            assert tradable.get(p["yahoo"]) is True, (key, p)
            assert p["xtb"] == xtb.get(p["yahoo"]) and p["xtb"], (key, p)     # the ETF's own XTB symbol
            assert p["kind"] == ("etc" if p["yahoo"] in ex["etc"] else "etf"), (key, p)
    assert set(ex["etc"]) <= etfs
    assert ex["inverse"] == ["^TNX"]
    assert all(tradable.get(k) is False for k in ex["cfd_map"])

    # A market bought for real needs its hours (open, close: the „deschidere” tip, step 2) and, for stocks, its XTB
    # suffix. BVB (.RO) has no vehicle at XTB, so it needs neither.
    real = {cls for cls, c in ex["classes"].items() if c["vehicle"] == "real"}
    for sfx, (cls, exchange, _, _) in U._MARKETS.items():
        if cls in real:
            assert exchange in ex["sessions"], (sfx, exchange)
            assert sfx in ex["xtb_suffix"], (sfx, exchange)
    for i in universe:
        if i["cls"] in real:
            assert i["exchange"] in ex["sessions"], (i["symbol"], i["exchange"])

    rates = ex["financing"]["rates"]
    assert {e["cfd"] for e in ex["etc"].values()} <= set(rates)
    assert set(ex["cfd_map"].values()) <= set(rates)
    contracts = set(ex["cfd_contracts"]) - {"as_of"}
    assert contracts and contracts <= set(ex["cfd_map"].values())
    for cls, c in ex["classes"].items():
        assert set(c.get("cfd_fin_by_ccy", {}).values()) <= set(rates), cls
    assert ex["classes"]["crypto"]["cfd_fin"] in rates
    for key, rate in rates.items():
        assert len(rate) == 2 and all(type(x) in (int, float) for x in rate), key     # [long, short], both numbers
        assert 0 <= rate[0] < 0.2 and abs(rate[1]) < 0.2, key      # a short can be negative (a credit): EURUSD


def test_execution_tips():
    """The 46 tips: fixed slots and variants, titles of at most 6 words, texts of 1–2 sentences."""
    ex = load("execution.json")
    lessons = {les["id"] for les in ex["lessons"]}
    tips = ex["tips"]
    assert list(tips) == list(TIPS)
    for tid, tip in tips.items():
        assert set(tip) <= TIP_FIELDS, (tid, set(tip) - TIP_FIELDS)
        assert tip["severity"] in {"info", "atenție", "avertisment"}, tid
        assert type(tip["tier"]) is int and tip["tier"] in (0, 1, 2) and type(tip["rank"]) is int, tid
        assert tip["lesson"] is None or tip["lesson"] in lessons, tid
        assert (tip["severity"], tip["tier"], tip["rank"], tip["lesson"]) == TIPS[tid], tid
        assert ("text_ro" in tip) != ("variants" in tip), tid
        variants = tip.get("variants", {})
        assert set(variants) == TIP_VARIANTS.get(tid, set()), tid
        assert all(set(v) <= {"title_ro", "text_ro"} and "text_ro" in v for v in variants.values()), tid
        assert "title_ro" in tip or all("title_ro" in v for v in variants.values()), tid
        titles = [t[k] for t in (tip, *variants.values()) for k in ("title_ro", "title_flag_ro") if k in t]
        texts = [tip["text_ro"]] if "text_ro" in tip else [v["text_ro"] for v in variants.values()]
        for title in titles:
            assert 1 <= word_count(title) <= 6, (tid, title)
        for text in texts:
            assert 1 <= len(sentences(text)) <= 2, (tid, text)
    assert {t for t, tip in tips.items() if "azi_ro" in tip} == AZI_TIPS
    assert {t for t, tip in tips.items() if "action_ro" in tip} == {"rezultate", "macro"}
    assert tips["rezultate"]["title_flag_ro"] == "Rezultate financiare în curând"
    assert {t: tip["href"] for t, tip in tips.items() if "href" in tip} == {"cont_vechi": "#/setari"}


def test_execution_copy():
    """Every string: known placeholders only, no promise of gains, „stop-ul” spelled one way."""
    for path, s in walk_strings(load("execution.json")):
        names = set(PLACEHOLDER.findall(s))
        assert names <= PLACEHOLDERS, (path, names - PLACEHOLDERS)
        assert not re.search(r"[{}]", PLACEHOLDER.sub("", s)), f"stray brace at {path}"
        folded = s.casefold()
        assert not [b for b in BANNED if b in folded], (path, s)
        assert not STOPUL.search(s), (path, s)


def test_execution_lessons():
    """The 14 lessons of „Cum tranzacționezi”, in order, each linked to glossary terms."""
    lessons = load("execution.json")["lessons"]
    terms = {g["term"] for g in load("glossary.json")}
    assert [les["id"] for les in lessons] == LESSONS
    for les in lessons:
        assert set(les) == {"id", "title_ro", "summary_ro", "sections", "terms"}, les["id"]
        assert nonempty(les, ("title_ro", "summary_ro")), les["id"]
        assert len(les["sections"]) >= 2, les["id"]
        for sec in les["sections"]:
            assert set(sec) == {"h_ro", "p_ro"} and nonempty(sec, ("h_ro", "p_ro")), les["id"]
        assert les["terms"] and set(les["terms"]) <= terms, (les["id"], set(les["terms"]) - terms)


def test_execution_leverage_copy_says_rarely_not_never():
    """„Pe scurt” and the lesson „Când ar avea sens” say the rules reach «da» rarely, never „niciodată”: on a 1.000 € account the decision
    does answer POATE (SIE.DE, case ex11 of web/tests/fixtures/tips_cases.json); only an index CFD never fits the right size."""
    ex = load("execution.json")
    lesson = next(les for les in ex["lessons"] if les["id"] == "levier")
    when = next(sec["p_ro"] for sec in lesson["sections"] if sec["h_ro"] == "Când ar avea sens")
    assert "levierul aproape niciodată nu merită" in ex["summary_ro"] and "ajung foarte rar la «da»" in ex["summary_ro"]
    assert "ajung rar la «da», iar pe indici niciodată: cel mai mic CFD pe DAX" in when
    for text in (ex["summary_ro"], when):
        assert not re.search(r"ajung niciodată la «da»|nu ajung la «da»", text), text


def test_execution_screens():
    """The leverage texts, the order steps, the portfolio row and Setări: the keys the web app reads."""
    ex = load("execution.json")
    lev = ex["levier"]
    assert set(lev) == {"titles", "poate_label_ro", "texts", "alt", "owner_clause", "azi_ro", "reasons", "why", "calc",
                        "poate_lines", "cfd_title_ro", "cfd_steps"}
    assert set(lev["titles"]) == {"NU_E_NEVOIE", "NU", "POATE", "NU_E_CAZUL"}
    assert set(lev["texts"]) == {"nu_e_nevoie", "nu_e_nevoie_nocost", "poate", "cazul"}
    assert set(lev["texts"]["cazul"]) == {"W", "S", "N", "kind", "bvb", "fx"}
    assert set(lev["alt"]) == {"default", "rezultate", "pericol", "corelatie", "nofree", "risk_fits", "crypto",
                               "vehicle", "fewer"}
    assert set(lev["why"]) == {"fits_ro", "fits_label_ro", "reasons_title_ro", "checklist_title_ro", "met_ro",
                               "unmet_ro"}
    assert set(lev["calc"]) == {"size_ro", "stop_ro", "free_ro", "cost_off_ro", "fin_on_ro", "markup_on_ro",
                                "margin_on_ro", "gain_ro", "stress_ro", "footer_ro", "stale_ro", "conv_part_ro"}
    assert len(lev["poate_lines"]) == 3 and len(lev["cfd_steps"]) == 5
    reasons = lev["reasons"]
    assert list(reasons) == LEVIER_REASONS
    for rid, r in reasons.items():
        assert "sentence_ro" in r and set(r) <= {"sentence_ro", "clause_ro", "label_ro", "cond_ro"}, rid
        gate = rid.split(".")[0]
        assert ("clause_ro" in r) == (gate in OTHER_GATES), rid    # only a non-owner gate is a clause
    firsts = {next(k for k in LEVIER_REASONS if k.split(".")[0] == gate) for gate in OWNER_GATES + OTHER_GATES}
    assert {rid for rid, r in reasons.items() if "label_ro" in r} == set(LEVIER_REASONS) - LEVIER_NO_LABEL
    assert {rid for rid, r in reasons.items() if "cond_ro" in r} == firsts

    steps = ex["steps"]
    assert set(steps) == {"title_ro", "real"}
    assert set(steps["real"]) == {"find_stock", "find_etf", "find_none", "find_other", "buy", "buy_earnings",
                                  "buy_no_time", "stop", "cancel", "target", "entry_alt_part"}
    assert "valabil doar azi" in steps["real"]["buy"] and "doar dacă prețul e încă peste" in steps["real"]["buy"]
    assert steps["real"]["cancel"].startswith("Seara, anulează")
    # Open time unknown (spec §2.5): tips.js swaps the whole span „după {open30} (ora României)” for buy_no_time, so
    # the span is in both buy forms exactly once, and the swapped step never reads „după după”.
    span = "după {open30} (ora României)"
    for key in ("buy", "buy_earnings"):
        assert steps["real"][key].count(span) == 1, key
        no_time = steps["real"][key].replace(span, steps["real"]["buy_no_time"])
        assert "după după" not in no_time and "{open30}" not in no_time, (key, no_time)
    port = ex["portfolio"]
    assert set(port) == {"title_ro", "order", "summary_ro", "nostop_ro"}
    assert port["order"] == ["fara_stop", "risc_total", "corelatie", "ritm", "deja_detinut", "cont_vechi"]
    st = ex["settings_ro"]
    assert set(st) == SETTINGS_RO
    assert len(st["sheet_checks"]) == 5
    assert [o["value"] for o in st["seg_options"]] == ex["thresholds"]["max_lev_choices"]


# --------------------------------------------------------------------------- execution tips: engine cross-checks

M3T6 = "m3-t6 (paper trading and exchange sessions) is not merged yet"


def m3t6_module(name: str):
    """A module that m3-t6 adds. The test skips only while that module is absent: once m3-t6 is merged every check
    runs, and a renamed or missing trader.config constant fails with AttributeError instead of skipping."""
    if importlib.util.find_spec(name) is None:
        pytest.skip(M3T6)
    return importlib.import_module(name)


def test_execution_matches_engine():
    from trader import config
    assert load("execution.json")["hold"]["expected_sessions"] == config.PRIMARY_H


def test_execution_matches_paper_trading():
    paper = m3t6_module("trader.paper")
    from trader import config
    ex = load("execution.json")
    assert ex["hold"]["max_sessions"] == paper.MAX_SESSIONS
    assert ex["costs"]["fx_conversion_pct"] == config.PAPER_FX_FEE_PCT
    assert ex["default_acc_ccys"] == list(config.PAPER_ACCOUNT_CCYS)
    assert ex["costs"]["buy_tax_pct"] == config.PAPER_BUY_TAX_PCT


def test_execution_crypto_financing_matches_paper_trading():
    m3t6_module("trader.paper")
    from trader import config
    rate = config.PAPER_CRYPTO_DAY_PCT
    if rate == 0.06:
        pytest.skip("config.PAPER_CRYPTO_DAY_PCT is still the 0.06 estimate; m3-t6's review item sets XTB's 0.097222")
    assert load("execution.json")["financing"]["rates"]["CRYPTO"][0] == rate


def test_execution_sessions_match_engine():
    sessions = m3t6_module("trader.sessions")
    for code, s in load("execution.json")["sessions"].items():
        assert sessions.session_for({"symbol": "X", "cls": "stock_eu", "exchange": code}).tz == s["tz"], code
