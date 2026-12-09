"""News categoriser (rule-based, over knowledge/news_categories.json) and headline -> symbol linking."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from test_knowledge import HEADLINES, KB
from trader import newsimpact as ni
from trader.universe import Instrument, build_universe, load_universe


# --------------------------------------------------------------------------- fixtures and helpers

@pytest.fixture(scope="module")
def mini():
    return ni.make_linker(load_universe("mini"))


@pytest.fixture(scope="module")
def universe():
    """The committed offline snapshot (about 2,000 instruments): US, EU and RO stocks plus static instruments."""
    return build_universe(online=False)


@pytest.fixture(scope="module")
def full(universe):
    return ni.make_linker(universe)


RSQ = chr(0x2019)       # right single quotation mark
LSQ = chr(0x2018)       # left single quotation mark
NBH = chr(0x2011)       # non-breaking hyphen, as in "12-Month" of a Google headline


def inst(symbol: str, name: str, cls: str = "stock_us", exchange: str = "US") -> Instrument:
    return Instrument(symbol, name, cls, exchange, "USD", "US", True)


def linker_of(*pairs: tuple[str, str]) -> ni.Linker:
    """A tiny US universe from (symbol, name) pairs."""
    return ni.make_linker([inst(s, n) for s, n in pairs])


# --------------------------------------------------------------------------- categories

def test_load_categories_is_compiled_cached_and_in_file_order():
    cats = ni.load_categories()
    raw = json.loads((KB / "news_categories.json").read_text(encoding="utf-8"))
    assert [c["key"] for c in cats] == [c["key"] for c in raw]
    for c, r in zip(cats, raw):
        assert len(c["match"]) == len(r["match"])
        assert all(isinstance(p, re.Pattern) and p.flags & re.I for p in c["match"]), c["key"]
    assert ni.load_categories()[0] is cats[0]                      # cached: the same objects every call


@pytest.mark.parametrize("headline,expected", HEADLINES)
def test_every_sample_headline_maps_to_the_same_category(headline, expected):
    got = ni.categorize(headline)
    assert (got["cat"] if got else None) == expected


def test_categorize_returns_the_knowledge_base_texts_under_the_output_keys():
    got = ni.categorize("Fed raises interest rates by 25 basis points")
    row = next(c for c in json.loads((KB / "news_categories.json").read_text(encoding="utf-8"))
               if c["key"] == "rate_hike")
    assert got == {"cat": "rate_hike", "dir": row["direction"], "strength": row["strength"],
                   "label_ro": row["label_ro"], "means_ro": row["means_ro"],
                   "impact_ro": row["impact_ro"], "action_ro": row["action_ro"]}
    assert got["dir"] == -1 and got["strength"] == 3 and got["label_ro"].startswith("Dobânzi mai mari")
    got["label_ro"] = "changed"                                       # a copy: the cache cannot be corrupted
    assert ni.categorize("Fed raises interest rates by 25 basis points")["label_ro"].startswith("Dobânzi")


@pytest.mark.parametrize("title", ["Apple unveils new iPhone at September event", "What to watch in markets this week",
                                   "", "   ", None])
def test_categorize_returns_none_for_an_unrelated_title(title):
    assert ni.categorize(title) is None


def test_categorize_takes_the_first_match_in_file_order_and_accepts_custom_categories():
    def cat(key, *patterns):
        return {"key": key, "match": list(patterns), "direction": 1, "strength": 2, "scope": "company",
                "label_ro": key, "means_ro": "m", "impact_ro": "i", "action_ro": "a"}
    cats = [cat("second_in_title", r"\bmerger\b"), cat("first_in_title", r"\bdeal\b", r"^oil")]
    assert ni.categorize("Oil deal and merger", cats)["cat"] == "second_in_title"      # file order, not title order
    assert ni.categorize("Oil rises", cats)["cat"] == "first_in_title"                  # the 2nd pattern of a category
    assert ni.categorize("OIL RISES", cats)["cat"] == "first_in_title"                  # case-insensitive
    assert ni.categorize("Nothing here", cats) is None


def test_categorize_tolerates_curly_apostrophes_and_line_breaks():
    # Both titles are missed by the raw knowledge-base regexes ("moody'?s" and a dot that stops at a newline).
    assert ni.categorize("Moody’s cuts Italy")["cat"] == "rating_downgrade"
    assert ni.categorize("Nvidia beats\n  estimates as sales soar")["cat"] == "earnings_beat"


@pytest.mark.parametrize("title", [
    "Ac" + chr(0x163) + "iunile Digi cresc după rezultate",             # cedilla t, as ZF.ro writes it
    "AC" + chr(0x162) + "IUNILE DIGI CRESC DUPĂ REZULTATE",
    "Acțiunile Digi cresc după rezultate",                              # comma-below t, as the knowledge base
])
def test_categorize_accepts_romanian_cedilla_letters_from_feeds(title):
    got = ni.categorize(title)
    assert got and got["cat"] == "romania_market"


def test_categorize_cuts_absurdly_long_titles_instead_of_crawling():
    # Without the cap the knowledge-base regexes need minutes for a 100,000-character "title".
    assert len(ni._clean_title("cuts " * 20000)) <= ni._MAX_TITLE_CHARS
    assert ni._MAX_TITLE_CHARS >= 300                                  # still longer than any real headline
    assert ni.categorize("cuts " * 20) is None
    long_title = "Nvidia beats estimates " + "and sales " * 5000
    assert ni.categorize(long_title)["cat"] == "earnings_beat"


# --------------------------------------------------------------------------- fixes from the categoriser reviews
# docs/superpowers/plans/2026-12-08-kb-fixes.md, "news_categories.json (categoriser)", items 1-18. The headlines are
# real (the plan, the 142 categorised rows of the review and the reviewers' corpus of about 6,000 titles) unless marked
# "made up"; those follow the wording the plan names. None is no category.

FIXED_HEADLINES = [
    # 1. legal_win: the verb acts on a lawsuit, charges or a probe (at most 3 words between, no "as" or "after" in
    #    them), "ends/closes" only a probe, and "case" only a legal one: "the case for a Fed hike" is no lawsuit.
    ("Boeing shares dropped as FAA widens probe into 737 Max output", "regulator_probe"),               # made up
    ("FAA widens probe into Boeing 737 Max; shares closed lower", "regulator_probe"),                     # made up
    ("Microsoft shares closed lower after EU opens antitrust investigation into Teams", "regulator_probe"),  # made up
    ("Gold drops as the case for a Fed hike grows", "rate_hike"),                                         # made up
    ("Treasury yields ended higher as the case for a Fed hike grows", "rate_hike"),                       # made up
    ("Pratt & Whitney changes contracts as European Commission closes antitrust investigation - Air Data News",
     "legal_win"),
    ("US DOJ drops Viatris unit Mylan from industry-wide antitrust probe - Reuters", "legal_win"),
    ("Judge dismisses Visa investor suit over DOJ antitrust probe - Daily Journal", "legal_win"),
    ("Michigan Climate Antitrust Case Against Oil Majors Dismissed - Lawyer Monthly", "legal_win"),
    ("New York City lawsuit against Exxon, BP, Shell over climate change dismissed - Reuters", "legal_win"),
    ("Utah drops criminal charges against Kalshi founders after company suspended operations in state", "legal_win"),
    # 2. inflation_hot: at most 4 words between the inflation word and the hot verb, none of them a cooling word, and
    #    a title that says inflation cools is no hot-inflation title.
    ("US inflation cools in November but core prices remain sticky", "inflation_cool"),               # made up
    ("CPI cools to 2.4% as stocks jump", "inflation_cool"),                                           # made up, plan
    ("Inflation data due Friday as oil prices jump", None),                                           # made up
    ("The Week Ahead: Fed Decision, CPI and Broadcom Test Stock Market Rebound - FXEmpire", None),
    ("Fed’s preferred inflation gauge accelerated to 3.8% in October, raising the 2027 stakes for the central bank",
     "inflation_hot"),
    ("Euro zone inflation eases from three-year high — but rate hike still looms", "inflation_cool"),
    ("Inflation eases less than expected in October", "inflation_hot"),                               # made up
    # 3. jobs_weak: a short gap, and no falling unemployment
    ("US labor market regains ground as job growth surges, unemployment rate falls to 4.1% - Reuters", "jobs_strong"),
    ("October Jobs Report: US Adds 165,000 Jobs as Unemployment Falls Slightly to 4.1% - IndustryWeek", "jobs_strong"),
    ("Jobless claims fall as continuing claims rise to highest since 2021", "jobs_strong"),           # made up
    ("US Employers Unexpectedly Cut 6,000 Jobs, Unemployment Falls - Bloomberg.com", "jobs_weak"),
    ("November US Jobs Report: 6,000 Fall in Payrolls, Sharply Below Forecasts - Morningstar", "jobs_weak"),
    ("After rise in unemployment, Colorado sees sharp drop in job growth - Denver Gazette", "jobs_weak"),
    ("A Surprisingly Weak November Jobs Report Follows A Surprisingly Strong One Last Month - Jared Bernstein | "
     "Substack", "jobs_weak"),
    ("European markets: UK unemployment rises; Germany kicks off Uniper privatization - CNBC", "jobs_weak"),
    # 4. analyst_mixed: upgrades and downgrades in one title
    ("Meta upgraded, Zillow downgraded: Wall Street's top analyst calls - Yahoo Finance", "analyst_mixed"),
    ("SA analyst upgrades/downgrades: TSLA, COST, CRWV, ASAN", "analyst_mixed"),
    ("Tuesday’s analyst upgrades and downgrades - The Globe and Mail", "analyst_mixed"),
    ("IMF upgrades US growth forecast, downgrades China", None),                                      # made up
    ("Nvidia stock leads chip sector lower as Micron gets a downgrade", "analyst_downgrade"),
    # 5. ceo_new: "as new CEO", not "as CEO tells"
    ("Walmart hikes outlook as CEO tells CNBC retailer aims to keep prices low despite soaring fuel costs",
     "guidance_raised"),
    ("Nissan cuts sales forecast again on China woes as CEO outlines plan to fight back", "guidance_cut"),
    ("Vertex Pharmaceuticals Stocks Climb 3.02% as CEO Calls FDA Questions Addressable", None),
    ("Home Depot names Richard McPhail as new CEO, beats earnings expectations", "ceo_new"),
    ("Former Intel executive returns as interim CEO", "ceo_new"),                                      # made up
    ("Chris Figee to leave KPN and join ASM as CFO", "ceo_new"),
    # 6. ceo_exit: "resigns/steps down ... as CEO", "fires/ousts ... CEO"
    ("Jensen Huang resigns as Nvidia CEO after alleged affairs", "ceo_exit"),
    ("Tim Cook to step down as Apple CEO after 15-year tenure - NBC Bay Area", "ceo_exit"),
    ("Jensen Huang Has Been Ousted as Nvidia CEO", "ceo_exit"),
    ("Accenture fires Americas CEO after discovering undisclosed relationship", "ceo_exit"),
    ("OpenAI board fires Sam Altman as CEO", "ceo_exit"),                                             # made up
    ("Intel ousts CEO Pat Gelsinger after board loses confidence", "ceo_exit"),                      # made up
    # 7. acquirer: advice to buy, buybacks, "bought deal" share sales, people and funds buying shares; called-off
    #    deals are deal_off, which comes before acquisition_target and acquirer.
    ("Intel Stock Is Up 48% This Year. Is It Too Late to Buy?", None),
    ("1 Reason to Buy Visa Stock as Holiday Shopping Hits a Record", None),
    ("Cerebras Stock Surges on Nvidia Deal. Is It Too Late to Buy the Stock?", None),
    ("Cathie Wood, Dan Loeb and Another Famous Investor Own Block. Here’s Who Bought Recently", None),
    ("10 Big Funds Bought American Express Last Quarter, While 6 Sold. Who’s Right?", None),
    ("Trump acquired stock in companies like Walt Disney, JPMorgan, and Netflix, even as he threatened them publicly - "
     "Yahoo Finance", None),
    ("Visa CEO: Unlike PayPal and Square, we won't block gun purchases unless it becomes illegal - CNBC", None),
    ("Cathie Wood’s ARK Invest Buys AMD Shares Worth Over $7M: Advanced Micro Devices Expands Into Physical AI With "
     "Robotec Deal", "investor_stake_up"),
    ("Cathie Wood Just Bought $9 Million of SpaceX", "investor_stake_up"),
    ("Weekly Recap: Australia mandates LNG reserves and Shell buys back shares", "buyback"),
    ("Shell (SHEL) bought 767,277 shares for cancellation on the LSE at an average £36.8509 on Nov. 30.", "buyback"),
    ("Bird Announces Closing of $253 Million Bought Deal Public Offering of Common Shares and the Exercise in Full of "
     "Over-Allotment Option", "share_offering"),
    ("Enbridge Announces CDN$2.6 Billion Bought-Deal Offering of Common Shares", "share_offering"),
    ("Bitcoin hovers below $50K as Tesla stock slides after SpaceX merger talks collapse", "deal_off"),
    ("Kalshi traders caught holding ‘worthless’ Tesla-SpaceX merger tickets after deal talks fail", "deal_off"),
    ("A 65-Year-Old Who Bought 1,000 Tesla Shares at $243 Just Watched Elon Musk’s Tesla-SpaceX Merger Collapse Send "
     "It Down 9%. Here’s What’s Left of His $168,000 Gain", "deal_off"),
    ("23 hours a day trading, Musk merger off the table, Nvidia's long and rocky road ahead", "deal_off"),
    ("Tesla-SpaceX merger off, more issues for Nvidia, OpenAI slowdown hurts Microsoft", "deal_off"),
    ("Tesla, SpaceX suddenly end mega-merger talks over valuation deadlock", "deal_off"),
    ("Tesla and SpaceX end talks on potential record-setting merger - Yahoo Finance", "deal_off"),
    ("Solstice, Element terminate $14.5 billion merger deal after shareholder feedback - Reuters", "deal_off"),
    ("Judge blocks Nexstar-Tegna deal, throwing $6.2-billion merger into doubt - Los Angeles Times", "deal_off"),
    ("Netflix Drops Its Deal to Acquire Warner Bros.: What Lies Ahead? - Yahoo Finance", "deal_off"),
    ("Warner Bros. Board Rebuffs Paramount’s Latest Buyout Offer - The New York Times", "deal_off"),
    ("Puig plunges after Estée Lauder tie-up talks terminated; European stocks rise - CNBC", "deal_off"),
    ("Tesla Received Its First Rating Downgrade Following the Collapse of the Deal with SpaceX", "analyst_downgrade"),
    ("TSLA Stock Turns Green Overnight: Tesla’s Price Tag Reportedly Stalled SpaceX Merger — ARK Sees Talks Resuming "
     "After Earnings", "acquirer"),
    ("Switzerland’s Lindt Would Like to Buy Berkshire’s See’s Candies. Could It Happen?", "acquirer"),
    ("Polyrizon to acquire 51% stake in Arrow Aviation in $17.2M deal; shares up", "acquirer"),
    # 8. earnings: "eps" is an earnings word, previews are no results, "Top Analyst Forecasts" is no beat
    ("Toll Brothers stock sinks 9% on EPS miss despite revenue beat", "earnings_miss"),
    ("GameStop set to report earnings amid collectibles surge and eBay bet", None),
    ("SailPoint faces earnings test: Can AI pipeline drive ARR beat?", None),
    ("Academy Sports earnings on deck: Can gun sales surge fuel a guidance raise?", None),
    ("AutoZone faces earnings test as CFO shakeup meets DIY headwinds", None),
    ("Will Nvidia Beat Estimates Again This Quarter?", None),                                         # made up, plan
    ("Rambus To Rally Around 74%? Here Are 10 Top Analyst Forecasts For Monday", None),
    ("Toll Brothers earnings missed by $0.74, revenue topped estimates", "earnings_miss"),
    ("UiPath Q3 Earnings & Revenues Beat Estimates, Stock Declines 8.5%", "earnings_beat"),
    ("Nvidia earnings top estimates as data-center sales soar", "earnings_beat"),                    # made up
    # 9. regulator_probe: "scrutiny" needs a regulator or a government in the title
    ("Toll Brothers faces earnings test as luxury margins come under scrutiny", None),
    ("Nvidia’s Future Is One of Unrelenting Scrutiny - The New York Times", None),
    ("AMD is under scrutiny over China, but analysts say it’s not another Nvidia", "regulator_probe"),
    ("CIA chief applauds Nvidia scrutiny - Politico", "regulator_probe"),
    # 10. fine_penalty: "to pay $X" only with a fine, a settlement or damages nearby
    ("YouTube to pay $415 million to air the Oscars in a multiyear deal", None),
    ("Italy ski pass operators to pay €30 million compensation to skiers after antitrust probe - Reuters",
     "fine_penalty"),
    ("Meta to pay $725 million in damages", "fine_penalty"),                                          # made up
    # 11. insider_selling: EVP and SVP; a cancelled sale program is no sale
    ("Richardson Electronics evp Gregory Peloquin sells $630,624 in stock", "insider_selling"),
    ("Nvidia SVP sells $2 million of stock", "insider_selling"),                                      # made up
    ("CoreWeave CEO Intrator tells CNBC he has canceled his planned share sale program", None),
    ("Life Time stock drops 3% after announcing share offering", "share_offering"),
    # 12. a "rating cut" is a downgrade; "cutting" and "raising" a price target
    ("Zoetis stock rating cut by Morgan Stanley on growth uncertainty, price target raised to $87",
     "analyst_downgrade"),
    ("We’re cutting our Salesforce price target after good, but not perfect guidance", "price_target_cut"),
    ("Goldman is raising its Nvidia price target to $250", "price_target_raised"),                   # made up
    ("S&P lowers Carter’s rating to ’BB’, cites demographic and competitive pressures", None),
    # 13. dividend_raised takes "payout"; "now ... raising" (or a buyback now) is no dividend cut
    ("Disney Suspended Its Dividend in 2020. Now It’s Raising the Payout by 33%", "dividend_raised"),
    ("3M Cut Its Dividend in 2024. Now a $6 Billion Buyback Signals a New Chapter - 24/7 Wall St.", "buyback"),
    ("Eni boosts payout after profit doubles, shares near 20-year highs - Reuters", "dividend_raised"),
    # 14. guidance_raised: "guidance upgrade"
    ("Hapag-Lloyd Shares Jump After Second 2026 Guidance Upgrade", "guidance_raised"),
    ("Funding Circle Shares Jump After FY2026 Guidance Upgrade", "guidance_raised"),
    ("Soitec Shares Jump After Guidance Upgrade on Strong AI Demand", "guidance_raised"),
    ("Telus Shares Rise After Morgan Stanley Upgrade", "analyst_upgrade"),
    # 15. crypto_crackdown: only an authority rejects or denies
    ("Bitcoin rejected at $100,000 as sellers return", None),                                         # made up, plan
    ("Bitcoin denied breakout above $70,000 again", None),                                            # made up
    ("SEC rejects spot bitcoin ETF applications", "crypto_crackdown"),                               # made up
    ("Bitcoin ETF application denied by SEC", "crypto_crackdown"),                                   # made up
    # 16. acquisition_target: "buyout deal for X" is said of the buyer
    ("Charter Communications announces buyout deal for Liberty Broadband at terms above its previous proposal",
     "acquirer"),
    ("Moncler launches takeover bid for Burberry", "acquirer"),                                       # made up
    ("Burberry receives takeover bid from Moncler", "acquisition_target"),                           # made up
    ("ADT to Go Private in $15.3 Billion Acquisition Deal", "acquisition_target"),
    # 18. price-target moves without the word "price"
    ("Citi Just Cut Its Nvidia Target to $190 From $240. It Still Sees 45% Upside", "price_target_cut"),
    ("Morgan Stanley Cut Its Citigroup Target to $154 From $164. Can the Stock Still Climb 32%?", "price_target_cut"),
    ("UBS Just Cut Its Oklo Target From $41 to $26", "price_target_cut"),
    ("Morgan Stanley Raises Its General Motors Target to $112. Is It Still Too Low?", "price_target_raised"),
    ("Evercore ISI Lifts Its Block Target to $110. Is Even That Too Low?", "price_target_raised"),
]


@pytest.mark.parametrize("headline,expected", FIXED_HEADLINES)
def test_the_reviewed_categoriser_fixes(headline, expected):
    got = ni.categorize(headline)
    assert (got["cat"] if got else None) == expected


@pytest.mark.parametrize("title", ["ECB cuts inflation target", "Ford cuts 2026 profit target",
                                   "Company raises 2027 sales target", "Kraft Heinz Raises Its Synergy Target"])
def test_a_target_that_is_no_price_target_moves_no_price_target(title):
    price_targets = [c for c in ni.load_categories() if c["key"].startswith("price_target_")]
    assert ni.categorize(title, price_targets) is None


# 17. Romanian headlines (ZF.ro style; made up, except the ones marked real). Each is also tested written with cedilla
# letters (as ZF.ro sends them) and without diacritics.
RO_HEADLINES = [
    ("BNR a menținut dobânda de politică monetară la 6,50% pe an", "rate_hold"),
    ("BNR lasă dobânda cheie neschimbată la 6,50%", "rate_hold"),
    ("Consiliul de administrație al BNR a decis menținerea ratei dobânzii de politică monetară la 6,50% pe an",
     "rate_hold"),
    ("Dobânda de politică monetară rămâne la 6,50%", "rate_hold"),
    ("Banca Națională a României a redus dobânda de politică monetară la 6,25% pe an", "rate_cut"),
    ("BNR a decis reducerea ratei dobânzii de politică monetară la 6,25%", "rate_cut"),
    ("BNR a majorat dobânda de politică monetară la 7% pe an", "rate_hike"),
    ("BNR menține dobânda la 6,5% deși inflația a urcat la 9,9%", "rate_hold"),       # the decision, not the inflation
    ("Black Friday la Banca Transilvania: Dobânzi speciale la credite, bani înapoi pe card și premii pentru clienți - "
     "Wall-Street.ro", "romania_market"),                                                                   # real
    ("Ministerul Finanțelor a împrumutat luni 1 mld. lei prin două licitații de titluri de stat, la dobânzi medii de "
     "6,74% și 7,13% pe an", None),                                                                         # real
    ("BNR: dobânzile la creditele noi au crescut în octombrie", None),                # banks' rates, no BNR decision
    ("Rata anuală a inflației a urcat la 9,88% în august", "inflation_hot"),
    ("Inflația a accelerat la 8,6% în septembrie", "inflation_hot"),
    ("Inflația a scăzut la 8,2% în noiembrie", "inflation_cool"),
    ("Inflația a crescut mai puțin decât se aștepta", "inflation_cool"),
    ("Inflația scade, dar prețurile la alimente au crescut", "inflation_cool"),
    ("Romgaz majorează dividendul cu 20%", "dividend_raised"),
    ("Petrom propune un dividend special de 0,09 lei pe acțiune", "dividend_raised"),
    ("Transgaz nu va plăti dividende anul acesta", "dividend_cut"),
    ("Electrica reduce dividendul la 0,1 lei pe acțiune", "dividend_cut"),
    ("Hidroelectrica nu reduce dividendul", "romania_market"),
    ("Ömer Tetik, CEO, Banca Transilvania: Un dividend special nu este posibil anul acesta. Pentru achiziția unei - "
     "Ziarul Financiar", "romania_market"),                                                                 # real
    ("Electrica a trecut pe pierdere în trimestrul al treilea", "earnings_miss"),
    ("Conpet a raportat o pierdere netă de 12 mil. lei la nouă luni", "earnings_miss"),
    ("Profitul Romgaz a scăzut cu 20% în primele nouă luni", "earnings_miss"),
    ("Alro și-a redus pierderea netă la 10 mil. lei", None),
    ("Banca Transilvania: profit +17,7% | SNN: profit -33,6% | MedLife: pierdere de 24,83 mil. lei - "
     "https://www.goldring.ro/ro", "romania_market"),                                                       # real
    ("Profitul net al Grupului Banca Transilvania a crescut cu 17,7%, la 3,85 miliarde de lei, în primele nouă luni - "
     "Financial Intelligence", "romania_market"),                                                           # real
    ("Bursa a închis ședința cu pierderi de 1,2%", "romania_market"),
]
CEDILLA = str.maketrans({0x218: 0x15E, 0x219: 0x15F, 0x21A: 0x162, 0x21B: 0x163})       # comma below -> cedilla
NO_DIACRITICS = str.maketrans("ăâîșțĂÂÎȘȚ", "aaistAAIST")


@pytest.mark.parametrize("headline,expected", RO_HEADLINES)
def test_romanian_headlines_in_comma_below_cedilla_and_plain_letters(headline, expected):
    raw = {c["key"]: c for c in json.loads((KB / "news_categories.json").read_text(encoding="utf-8"))}
    for title in (headline, headline.translate(CEDILLA), headline.translate(NO_DIACRITICS)):
        got = ni.categorize(title)
        assert (got["cat"] if got else None) == expected, title
        if expected:            # the patterns take the cedilla letters themselves, not only through _clean_title
            assert any(re.search(p, title, re.IGNORECASE) for p in raw[expected]["match"]), title


@pytest.mark.parametrize("title", ["Inflation will reduce consumer spending", "Apple Announces Dividend Record Date",
                                   "Dividend Specialists Say Buy These 3 Stocks"])
def test_the_romanian_patterns_leave_english_words_alone(title):
    assert ni.categorize(title) is None                 # "inflation" is no "inflația", "reduce" no Romanian verb here


def test_the_romanian_patterns_have_no_cedilla_letter_but_accept_one():
    text = (KB / "news_categories.json").read_text(encoding="utf-8")
    assert not set(text) & {chr(0x15E), chr(0x15F), chr(0x162), chr(0x163)}
    assert "\\\\u015f" in text and "\\\\u0163" in text                    # written as \u escapes in the regexes


def test_the_new_categories_come_before_the_ones_they_must_win_over():
    keys = [c["key"] for c in ni.load_categories()]
    assert keys.index("analyst_mixed") == keys.index("analyst_downgrade") - 1
    assert keys.index("deal_off") < keys.index("acquisition_target") < keys.index("acquirer")
    rows = {c["key"]: c for c in json.loads((KB / "news_categories.json").read_text(encoding="utf-8"))}
    for key in ("analyst_mixed", "deal_off"):           # mixed news: no direction, so no alert for a held stock
        assert rows[key]["direction"] == 0 and rows[key]["scope"] == "company"
        assert rows[key]["label_ro"] and rows[key]["means_ro"] and rows[key]["impact_ro"] and rows[key]["action_ro"]


REVIEWED = json.loads((Path(__file__).parent / "fixtures" / "news_category_review.json").read_text(encoding="utf-8"))


def test_the_reviewed_headlines_get_a_category_the_reviewer_accepts():
    """The 142 headlines that got a category at d3d6d8a, as the review judged them (category_review_142.tsv): "ok"
    keeps the category, "WRONG" wants the reviewer's (null: none), "MINOR" takes either. At d3d6d8a 25 were wrong, one
    of them a false strong signal: a +1/3 for the buyer in "Charter ... announces buyout deal for Liberty Broadband"."""
    assert len(REVIEWED) == 142 and sum(r["review"].startswith("WRONG") for r in REVIEWED) == 25
    wrong = [(r["id"], (ni.categorize(r["title"]) or {}).get("cat"), r["title"]) for r in REVIEWED
             if (ni.categorize(r["title"]) or {}).get("cat") not in r["accept"]]
    assert not wrong


# --------------------------------------------------------------------------- the spec's linking examples

def test_nvidia_beats_estimates(mini, full):
    assert mini.link("Nvidia beats estimates") == ["NVDA"]
    assert full.link("Nvidia beats estimates") == ["NVDA"]
    assert ni.link_symbols("Nvidia beats estimates", mini) == ["NVDA"]


def test_apple_and_microsoft_rally(mini, full):
    for linker in (mini, full):
        assert linker.link("Apple and Microsoft rally") == ["AAPL", "MSFT"]


def test_ai_stocks_fall_links_nothing(mini, full):
    for linker in (mini, full):
        assert linker.link("AI stocks fall") == []


def test_target_needs_stock_context(universe, full):
    if not any(i.symbol == "TGT" for i in universe):
        pytest.skip("TGT is not in the universe snapshot")
    assert full.link("Target shares jump after earnings") == ["TGT"]
    assert full.link("Stocks hit target as Fed cuts") == []
    assert "TGT" not in full.link("Stocks hit target as Fed cuts")


def test_a_ticker_in_parentheses_counts(mini):
    assert mini.link("Chipmaker (NVDA) jumps") == ["NVDA"]
    assert mini.link("Nvidia (NVDA) jumps") == ["NVDA"]
    assert mini.link("Tesla (TSLA) and Nvidia (NVDA) slide") == ["TSLA", "NVDA"]


def test_at_most_three_symbols_in_order_of_first_appearance(mini, full):
    title = "Apple, Microsoft, Nvidia, Tesla and Amazon rally"
    assert mini.link(title) == full.link(title) == ["AAPL", "MSFT", "NVDA"]
    assert full.link("Amazon, Tesla, Nvidia and Apple rally") == ["AMZN", "TSLA", "NVDA"]


def test_symbols_are_unique(mini):
    assert mini.link("Apple (AAPL) rises as Apple and AAPL bulls cheer") == ["AAPL"]


# --------------------------------------------------------------------------- tickers

def test_stoplist_has_the_required_words():
    required = ("A I AI CEO CFO US USA UK EU FED ETF IPO GDP CPI PPI PMI SEC FDA NYSE IT ON ALL NOW ARE CAN BIG HAS FOR "
                "ONE NEW OUT KEY LOW RUN SEE WAY BEST REAL OPEN FAST LOVE EV AM PM Q1 Q2 Q3 Q4").split()
    assert set(required) <= ni.STOPLIST
    assert all(w == w.upper() and w.isalnum() for w in ni.STOPLIST)


def test_coo_is_stoplisted_but_xyz_and_gap_are_not(universe, full):
    assert "COO" in ni.STOPLIST                                       # a job title ("Roxana Steiner, COO, ...")
    assert {"XYZ", "GAP"}.isdisjoint(ni.STOPLIST)                     # tickers are case-sensitive: "gap" is no match
    assert full.link("XYZ jumps after earnings") == ["XYZ"]
    assert full.link("GAP shares jump after earnings") == ["GAP"]
    assert full.link("xyz jumps after earnings") == [] and full.link("COO Tim Cook says iPhone demand is strong") == []
    assert {"XYZ", "GAP", "COO"} <= {i.symbol for i in universe}


def test_fang_and_adc_are_stoplisted(universe, full):
    assert {"FANG", "ADC"} <= ni.STOPLIST
    assert {"FANG", "ADC"} <= {i.symbol for i in universe}                 # real symbols of the universe
    assert full.link("Jim Cramer: $4,000 in FANG Grew to $82,655 vs. $19,400 in the S&P 500") == []
    assert full.link("Vertex sinks on kidney drug delay; Bayer strikes $3.1B ADC deal", feed_symbol="VRTX") \
        == ["VRTX", "BAYN.DE"]
    assert full.link("Agree Realty shares jump after earnings") == ["ADC"]    # the company is still found by its name


def test_a_word_between_a_bracket_and_a_colon_is_an_exchange_code(universe, full):
    title = ("FTSE 100, European Markets Close Mixed As German DAX (ETR: DAX) Leads Losses And U.S. Yields Climb"
             " - Foreign Policy Journal")
    assert "ETR" in {i.symbol for i in universe}                           # Entergy, a real US ticker
    assert full.link(title) == []
    assert full.link("Entergy (NYSE: ETR) shares jump") == ["ETR"]         # the code before the colon is NYSE
    assert full.link("ETR shares jump after earnings") == ["ETR"]
    linker = linker_of(("ETR", "Zzyzx Power"), ("ABCD", "Abcd Corp"))
    assert linker.link("Frankfurt (ETR: DAX) closes lower") == []
    assert linker.link("Frankfurt ETR: DAX closes lower") == ["ETR"]       # no bracket: a ticker followed by a colon
    assert linker.link("Frankfurt (ABCD) closes lower") == ["ABCD"]        # a bracket without a colon: a ticker


@pytest.mark.parametrize("headline,expected", [
    # Seeking Alpha puts the ticker first: the word before the colon is the ticker when an exchange follows it.
    ("Griffon rises 8% on earnings beat, higher buyback and dividend (GFF:NYSE) - Seeking Alpha", ["GFF"]),
    ("Guggenheim initiates coverage of Block, Mastercard at Buy; Visa at Neutral (XYZ:NYSE) - Seeking Alpha",
     ["MA", "XYZ"]),
    ("Zzyzx Power jumps (ETR:NASDAQ)", ["ETR"]),
    ("Frankfurt closes lower (ETR: TSE)", ["ETR"]),
    ("Daiichi Sankyo (TSE:4568) Stock Still Looks Undervalued After COO Appointment", []),    # TSE is the exchange
])
def test_a_ticker_that_is_followed_by_an_exchange_is_still_a_ticker(full, headline, expected):
    assert full.link(headline) == expected


def test_a_stoplisted_word_is_never_a_ticker_even_when_the_universe_has_it():
    words = sorted(w for w in ni.STOPLIST if w.isalpha() and 2 <= len(w) <= 5)
    linker = ni.make_linker([inst(w, f"Zzyzx {w} Industries") for w in words] + [inst("NVDA", "Nvidia")])
    for w in words:
        assert linker.link(f"Analysts say {w} will rise, NVDA too") == ["NVDA"], w
    assert linker.link("Analysts say ICE and CEO and RSI will rise") == []


def test_every_stoplisted_ticker_of_the_snapshot_is_skipped(universe, full):
    us = {i.symbol for i in universe if i.exchange == "US"}
    clash = sorted(ni.STOPLIST & us)
    assert len(clash) > 30                                            # the stoplist matters in the real universe
    for w in clash:
        assert w not in full.link(f"Analysts say {w} will rise"), w


@pytest.mark.parametrize("title,expected", [
    ("nvda jumps", []), ("Nvda jumps", []),                            # case-sensitive: only NVDA
    ("NVDA's earnings loom", ["NVDA"]), ("$NVDA stock jumps", ["NVDA"]), ("NYSE: NVDA hits record", ["NVDA"]),
    ("Reuters: NVDA.O rises", ["NVDA"]), ("AI-chip leader NVDA-backed fund", ["NVDA"]),
    ("NVDAS jumps", []), ("NVDA1 jumps", []),                          # a longer word is not the ticker
    ("NVIDIA jumps", ["NVDA"]),                                        # ... but this one is the company name
    ("ZZZZ jumps", []),                                                # not a symbol of the universe
    ("TSLA, NVDA, AAPL lead premarket movers", ["TSLA", "NVDA", "AAPL"]),
    ("NVDA, AMD", ["NVDA", "AMD"]),                                    # a short all-capitals title still works
])
def test_ticker_tokens(mini, title, expected):
    assert mini.link(title) == expected


def test_a_headline_in_capitals_says_nothing_about_tickers():
    linker = linker_of(("WEN", "Zzyzx Foods"), ("PYPL", "Zzyzx Pay"))
    assert linker.link("PYPL beats estimates as payment volume rises") == ["PYPL"]
    assert linker.link("PYPL BEATS ESTIMATES AS PAYMENT VOLUME RISES") == []
    assert linker.link("WEN WEN") == ["WEN"]


def test_only_us_symbols_are_matched_as_tickers():
    linker = ni.make_linker([inst("SAP.DE", "SAP", "stock_eu", "XETRA"), inst("MSFT", "Zzyzx Software"),
                             inst("GOLD", "Zzyzx Metals", "commodity", "NYMEX"), inst("ZZZ1", "Zzyzx One"),
                             inst("BRK-B", "Berkshire Hathaway"), inst("F", "Ford Motor Company")])
    assert linker.link("SAP and GOLD and ZZZ rise") == []
    assert linker.link("MSFT, BRK and F rise") == ["MSFT"]                 # BRK-B and F are not 2-5 letter symbols


# --------------------------------------------------------------------------- company names

@pytest.mark.parametrize("name,headline", [
    ("Fooland Holdings plc", "Fooland rises"), ("The Barland Group", "Barland rises"),
    ("Bazland & Co.", "Bazland rises"), ("Quxland Corporation (Class B)", "Quxland rises"),
    ("Zedland N.V.", "Zedland rises"), ("Quuxland Inc. Class A", "Quuxland rises"),
    ("Corgeland Ltd.", "Corgeland rises"), ("Graultland Limited", "Graultland rises"),
    ("Garplyland, Inc.", "Garplyland rises"), ("Waldoland Company", "Waldoland rises"),
    ("Fredland S.A.", "Fredland rises"), ("Plughland B", "Plughland rises"),
    ("Xyzzyland AG", "Xyzzyland rises"), ("Thudland Co", "Thudland rises"),
    ("Fredland Group Holdings Inc.", "Fredland rises"), ("Grault Technologies SE", "Grault Technologies rises"),
])
def test_legal_forms_are_stripped_from_names(name, headline):
    assert linker_of(("ZZ", name)).link(headline) == ["ZZ"]


def test_a_name_made_only_of_legal_words_never_loses_all_its_words():
    assert linker_of(("ZZ", "Holdings Group")).link("Holdings Group rises") == ["ZZ"]


def test_names_match_whole_words_only():
    linker = linker_of(("AAPL", "Apple Inc."), ("PG", "Procter & Gamble"))
    assert linker.link("Apple rises") == ["AAPL"]
    assert linker.link("Pineapple Applebees apples rise") == []
    assert linker.link("Procter & Gamble rises") == linker.link("Procter and Gamble rises") == ["PG"]
    assert linker.link("Procter rises") == []


def test_names_ignore_accents_hyphens_and_possessives(full):
    assert full.link("Nestle raises prices") == full.link("Nestlé raises prices") == ["NESN.SW"]
    assert full.link("L'Oréal results top expectations") == full.link("L’Oreal results") == ["OR.PA"]
    assert full.link("Coca-Cola raises dividend") == full.link("Coca Cola raises dividend") == ["KO"]
    assert full.link("Apple's iPhone sales rise") == ["AAPL"]
    assert full.link("Romanian news: Banca Transilvania, Hidroelectrica și Romgaz") == ["TLV.RO", "H2O.RO", "SNG.RO"]
    assert full.link("Bursa: " + "Ac" + chr(0x163) + "iunile Banca Transilvania cresc") == ["TLV.RO"]   # ZF.ro spelling


def test_a_name_must_be_capitalised_when_the_headline_is_cased():
    linker = linker_of(("AAPL", "Apple Inc."))
    assert linker.link("Apple rises") == ["AAPL"]
    assert linker.link("An apple a day moves the stock") == []
    assert linker.link("APPLE RISES") == ["AAPL"]
    assert linker.link("apple rises") == ["AAPL"]                            # nothing is capitalised: no evidence


def test_names_shorter_than_four_characters_are_not_matched_by_name():
    linker = linker_of(("IBM", "IBM"), ("KKR", "KKR & Co."), ("CVS", "CVS Health"), ("ONON", "On Holding AG"))
    assert linker.link("Ibm and Kkr rise") == []
    assert linker.link("On Holding AG rises") == []                          # "on" is what is left of the name
    assert linker.link("IBM and KKR rise") == ["IBM", "KKR"]                  # their tickers still work
    assert linker.link("CVS Health rises") == ["CVS"]                         # "cvs health" is long enough


def test_the_longest_overlapping_name_wins(full):
    linker = linker_of(("KO", "Coca-Cola Company (The)"), ("COKE", "Coca-Cola Consolidated"))
    assert linker.link("Coca-Cola Consolidated earnings beat") == ["COKE"]
    assert linker.link("Coca-Cola earnings beat") == ["KO"]
    assert full.link("GE Aerospace jumps, GE Healthcare falls, GE Vernova soars") == ["GE", "GEHC", "GEV"]
    assert full.link("PG&E wildfire settlement approved") == ["PCG"]          # not P&G's PG


def test_a_name_shared_by_two_listings_goes_to_the_first(full):
    assert full.link("Alphabet beats estimates") == ["GOOGL"]
    assert full.link("Shell plc profit beats forecasts") == ["SHEL.L"]


def test_possessive_names_need_their_apostrophe_s(full):
    assert full.link("Lowe's raises forecast") == ["LOW"]
    assert full.link("Rob Lowe stars in new series") == []
    assert full.link("McDonald's to raise prices") == ["MCD"]
    assert full.link("Ronald McDonald House charity gala") == []
    assert full.link("The domino effect hits stocks") == []
    assert full.link("Domino's earnings beat estimates") == ["DPZ"]
    assert full.link("Home Depot, Lowe’s slide as mortgage rates climb") == ["HD", "LOW"]
    assert full.link("Moody's places all of Boeing's ratings on review for a downgrade") == ["BA"]   # the agency acts
    assert full.link("Moody's cuts Italy outlook") == []
    assert full.link("Moody" + chr(0x2019) + "s Investors Service news") == ["MCO"]      # ... but its own news stays


def test_ampersand_names(full):
    assert full.link("AT&T and Verizon raise prices") == ["T", "VZ"]
    assert full.link("J&J, P&G lead consumer stocks higher") == ["JNJ", "PG"]
    assert full.link("S&P Global flash PMI shows slowdown") == []              # the index provider, not a company news


# --------------------------------------------------------------------------- ambiguous names

# (word in the headline, symbol, registered name): the eight names the spec calls out. The snapshot has no Snap.
SPEC_AMBIGUOUS = [("Target", "TGT", "Target Corporation"), ("Block", "XYZ", "Block, Inc."), ("Snap", "SNAP", "Snap Inc."),
                  ("Gap", "GAP", "Gap Inc."), ("Match", "MTCH", "Match Group"), ("Shell", "SHEL", "Shell plc"),
                  ("Visa", "V", "Visa Inc."), ("Ford", "F", "Ford Motor Company")]


def test_the_spec_context_words_and_ambiguous_names_are_in_the_code():
    spec = "shares stock stocks inc corp earnings results sales revenue profit ceo guidance upgrade downgrade".split()
    assert set(spec) <= ni.STOCK_CONTEXT
    assert {word.lower() for word, _, _ in SPEC_AMBIGUOUS} <= ni.AMBIGUOUS_NAMES
    assert ni.CONTEXT_WINDOW == 3 and ni.MAX_SYMBOLS == 3 and ni.MIN_NAME_LEN == 4


@pytest.mark.parametrize("word,symbol,registered", SPEC_AMBIGUOUS)
def test_an_ambiguous_name_needs_a_context_word_and_a_capital(word, symbol, registered):
    linker = linker_of((symbol, registered))
    assert linker.link(f"{word} shares jump") == [symbol]
    assert linker.link(f"Why the {word} stock fell") == [symbol]
    assert linker.link(f"{word} falls on Tuesday") == []                           # no context word
    assert linker.link(f"Analysts say {word.lower()} shares jump") == []          # lower-case: not the company


# Every context word the code must know: the spec's list, the inflected forms, the CFO, the corporate events (Ford
# "recalls"), the riskier event words (they count only because of the guards below) and the Romanian words of ZF.ro
# (written without diacritics, as the linker folds them; see the Romanian test below for the real spelling).
REQUIRED_CONTEXT = ("shares stock stocks inc corp earnings results sales revenue profit ceo guidance upgrade downgrade "
                    "profits revenues upgrades upgraded downgrades downgraded cfo cfos recall recalls recalled "
                    "recalling buyback dividend dividends layoffs lawsuit lawsuits probe probes antitrust bankruptcy "
                    "actiuni actiunile dividende profitul venituri rezultate").split()


@pytest.mark.parametrize("word", sorted(set(REQUIRED_CONTEXT) | ni.STOCK_CONTEXT))
def test_every_context_word_works_before_and_after(word):
    assert word in ni.STOCK_CONTEXT
    linker = linker_of(("TGT", "Target Corporation"))
    assert linker.link(f"Target {word} moved") == ["TGT"]
    assert linker.link(f"Moved {word.capitalize()} of Target") == ["TGT"]
    assert linker.link("Target moved") == []                                     # the word is what makes the difference


ROMANIAN_CONTEXT = ["acțiuni", "acțiunile", "dividend", "dividende", "profit", "profitul", "venituri", "rezultate"]


@pytest.mark.parametrize("word", ROMANIAN_CONTEXT)
def test_romanian_context_words_work_with_cedillas_commas_capitals_and_no_diacritics(word):
    linker = linker_of(("EL.RO", "Electrica S.A."))           # "Electrica" is also the Romanian word for "electric"
    spellings = {word, word.replace("ț", chr(0x163)), word.upper(), word.replace("ț", "t")}
    assert len(spellings) >= 3 or "ț" not in word
    for spelled in spellings:
        assert linker.link(f"Electrica {spelled} trimestriale", lang="ro") == ["EL.RO"], spelled
        assert linker.link(f"Ce spun {spelled} despre Electrica", lang="ro") == ["EL.RO"], spelled
    assert linker.link("Electrica a anunțat o schimbare", lang="ro") == []


def test_the_context_window_is_three_words_each_side():
    linker = linker_of(("TGT", "Target Corporation"))
    assert linker.link("Target said all shares") == ["TGT"]                     # 3rd word after
    assert linker.link("Target said all big shares") == []                      # 4th word after
    assert linker.link("Shares of the Target rose") == ["TGT"]                  # 3rd word before
    assert linker.link("Shares of all the Target rose") == []                   # 4th word before
    assert linker.link("Target, the retailer, reported earnings") == []         # 4th word after (a comma is no word)
    assert linker.link("Target (TGT) earnings") == ["TGT"]


def test_ambiguous_names_in_the_snapshot(full):
    assert full.link("Gap shares jump as holiday sales beat expectations") == ["GAP"]
    assert full.link("Gap between rich and poor widens") == []
    assert full.link("Block shares fall after earnings") == ["XYZ"]
    assert full.link("Block trades hit record volume") == []
    assert full.link("CEO of Block resigns") == ["XYZ"]
    assert full.link("Match Group earnings top forecasts") == ["MTCH"]
    assert full.link("Visa CEO: we won't block gun purchases") == ["V"]
    assert full.link("Ford shares fall after recall") == ["F"]
    assert full.link("Ford Motor Co. recalls 100,000 trucks") == ["F"]
    assert full.link("Henry Ford museum reopens") == []
    assert full.link("Shell profits drop") == ["SHEL.L"]
    assert full.link("Delta shares jump on strong demand") == ["DAL"]
    assert full.link("Delta variant fears hit stocks") == []
    assert full.link("Carnival in Rio draws millions") == []
    assert full.link("Carnival shares surge on record bookings") == ["CCL"]
    assert full.link("Greg Abbott signs bill") == []
    assert full.link("Abbott earnings beat") == ["ABT"]


def test_corporate_event_words_also_count_as_context(full):
    assert full.link("Ford recalls 1.9 million SUVs over brake issue") == ["F"]
    assert full.link("Takeaways from Ford’s recall of 700,000 SUVs") == ["F"]
    assert full.link("Shell unveils $5bn buyback") == ["SHEL.L"]
    assert full.link("Visa faces DOJ antitrust probe") == ["V"]
    assert full.link("Ford Mustang tops the sports car list") == []
    assert full.link("Henry Ford museum reopens") == []


@pytest.mark.parametrize("headline", [
    "Mastercard Stock Price Target Raised to $781", "Where Our Price Target Sees the Stock Going Next",
    "Wall Street Consensus Target Shares Slip", "Analyst Target Stock Pick Revealed",
    "Docusign 12-Month Target Earnings Estimate",
])
def test_a_price_target_is_not_target_corporation(full, headline):
    assert "TGT" not in full.link(headline)


def test_target_corporation_still_works_next_to_other_words(full):
    assert full.link("Walmart, Target and Costco shares fall") == ["WMT", "TGT", "COST"]
    assert full.link("Can Target Stock Keep Beating Amazon, Walmart and Costco?") == ["TGT", "AMZN", "WMT"]


def test_names_made_only_of_generic_words_are_ambiguous(full):
    assert full.link("National Bank of Poland cuts rates") == []
    assert full.link("National Bank Holdings shares jump") == ["NBHC"]


def test_names_that_are_plain_words_are_only_linked_through_aliases(full):
    assert full.link("Nasdaq stocks fall as yields rise") == []
    assert full.link("Next week earnings: Nvidia, Micron") == ["NVDA", "MU"]
    assert full.link("Fox News poll shows stocks concern") == []
    assert full.link("Why has the US stock market become so volatile? - Morningstar") == []
    assert full.link("News Corp shares rise") == ["NWSA"]
    assert full.link("Southern Europe stocks rally") == []
    assert full.link("Southern Company earnings beat") == ["SO"]


# --------------------------------------------------------------------------- guards against the wrong entity

# Headlines of the review that linked the wrong company (what they link now), and next to them the real company, which
# must keep linking.
LOOKS_LIKE_A_COMPANY = [
    ("States Prepare Lawsuit to Block Paramount's Merger With Warner Bros.", []),       # XYZ: "to block" is a verb
    ("Lawsuit to Block Paramount's Merger Gets a Hearing", []),
    ("Judge Moves to Block Trump Tariffs; Stocks Rally", []),
    ("Rocket Lab shares jump after launch contract", []),                                # RKT: not Rocket Companies
    ("Rocket Lab Stock Soars on Neutron Update", []),
    ("Delta Electronics shares jump on AI server demand", []),                           # DAL
    ("Target Hospitality shares soar on government contract", []),                       # TGT
    ("Ford Foundation faces lawsuit over grant", []),                                    # F
    ("Henry Ford Health announces layoffs", []),                                         # F
    ("Danish Crown CEO steps down effective immediately", []),                           # CCK: a Danish meat company
    ("Continental Resources shares rise after Hamm buyout", []),                         # CON.DE
    ("Celsius bankruptcy estate sues Tether for $4 billion", []),                        # CELH: the crypto lender
    ("Shares Gap Up After Earnings Beat", []),                                           # GAP: a price gap
    ("Stocks Gap Lower at the Open", []),
    ("Alvotech (NASDAQ:ALVO) Shares Gap Down on Analyst Downgrade", []),
    ("Shell Shocked: Oil Stocks Fall", []),                                              # SHEL.L
    ("Sage braces for layoffs as shares tank after MDD rejection", []),                  # SGE.L: Sage Therapeutics
    ("Federal Reserve Board announces approval of two applications by Mutual Federal Bancorp, MHC, and "
     "MFB Bancorp, Inc.", []),                                                           # TBBK
]
THE_REAL_COMPANY = [
    ("Block shares fall after earnings", ["XYZ"]),
    ("CEO of Block resigns", ["XYZ"]),
    ("Senators Vote to Block Chip Export Deal; Block shares fall", ["XYZ"]),             # the verb and the company
    ("Block Inc. lawsuit over Cash App fees", ["XYZ"]),
    ("Rocket Companies shares jump", ["RKT"]),
    ("Rocket shares jump after earnings", ["RKT"]),
    ("Delta shares jump on strong demand", ["DAL"]),
    ("Delta Air Lines raises guidance", ["DAL"]),
    ("Target shares jump after earnings", ["TGT"]),
    ("Target Corp. earnings beat", ["TGT"]),
    ("Target CEO Brian Cornell steps down", ["TGT"]),
    ("Ford recalls 1.9 million SUVs over brake issue", ["F"]),
    ("Ford Recalls 1.9 Million SUVs", ["F"]),
    ("Ford faces lawsuit over recalls", ["F"]),
    ("Why Ford shares fall", ["F"]),
    ("Urgent Ford recall after 2 deaths, more than 700K vehicles affected", ["F"]),
    ("Continental shares jump after earnings", ["CON.DE"]),
    ("Celsius Holdings shares jump after earnings", ["CELH"]),
    ("Gap shares jump as holiday sales beat expectations", ["GAP"]),
    ("Shell profits drop", ["SHEL.L"]),
    ("Sage Group shares jump after results", ["SGE.L"]),
    ("TBBK shares jump after earnings", ["TBBK"]),
]


@pytest.mark.parametrize("headline,expected", LOOKS_LIKE_A_COMPANY)
def test_a_headline_that_only_looks_like_a_company_links_nothing(full, headline, expected):
    assert full.link(headline) == expected


@pytest.mark.parametrize("headline,expected", THE_REAL_COMPANY)
def test_the_guards_keep_the_real_company(full, headline, expected):
    assert full.link(headline) == expected


def test_the_guard_word_lists_hold_the_reviewed_words():
    assert set("to would will could can may might seeks sought move moves moved vote votes voted".split()) \
        <= ni._NOT_AFTER["block"]
    assert set("price consensus median mean average analyst analysts month months".split()) <= ni._NOT_AFTER["target"]
    assert set("up down higher lower fill fills filled between".split()) <= ni._NOT_BEFORE["gap"]
    assert set("shocked shock company companies".split()) <= ni._NOT_BEFORE["shell"]
    assert {"lab", "labs"} <= ni._NOT_BEFORE["rocket"] and "da" in ni._NOT_AFTER["vinci"]


@pytest.mark.parametrize("word", sorted(ni._NOT_AFTER["block"]))
def test_block_after_a_verb_word_is_a_verb(word):
    linker = linker_of(("XYZ", "Block, Inc."))
    assert linker.link(f"Regulators {word} Block shares") == []
    assert linker.link(f"Regulators say Block shares {word}") == ["XYZ"]               # only the word before counts


@pytest.mark.parametrize("word", sorted(ni._NOT_BEFORE["gap"]))
def test_gap_before_a_price_word_is_not_the_company(word):
    linker = linker_of(("GAP", "Gap Inc."))
    assert linker.link(f"Shares Gap {word.capitalize()} After Earnings Beat") == []
    assert linker.link(f"Gap shares {word} after earnings") == ["GAP"]                # only the word after counts


@pytest.mark.parametrize("word", sorted(ni._NOT_BEFORE["shell"]))
def test_shell_before_these_words_is_not_the_company(word):
    linker = linker_of(("SHEL.L", "Shell plc"))
    assert linker.link(f"Shell {word} shares fall") == []
    assert linker.link(f"Shell shares {word} fall") == ["SHEL.L"]


DELTA_WORDS = "variant wave".split()
VISA_WORDS = "rules applications applicants holders program policy ban restrictions fees waiver".split()


@pytest.mark.parametrize("word", DELTA_WORDS)
def test_delta_before_a_virus_word_is_not_the_airline(full, word):
    assert full.link(f"Delta {word} fears hit stocks", feed_symbol="DAL") == []        # not even in the feed of DAL
    assert full.link(f"Delta {word} shares fall") == []
    assert full.link(f"Delta shares {word} fears") == ["DAL"]                          # only the word after counts


@pytest.mark.parametrize("word", VISA_WORDS)
def test_visa_before_an_immigration_word_is_not_the_card_company(full, word):
    assert full.link(f"Visa {word} for students tightened", feed_symbol="V") == []     # not even in the feed of V
    assert full.link(f"Visa {word} tightened, shares fall") == []
    assert full.link(f"Visa shares {word} tightened") == ["V"]


def test_the_delta_and_visa_guards_hold_the_reviewed_words():
    assert set(DELTA_WORDS) <= ni._NOT_BEFORE["delta"] and set(VISA_WORDS) <= ni._NOT_BEFORE["visa"]


def test_j_and_j_before_snack_is_the_snack_food_maker_not_johnson_and_johnson(full):
    assert {"snack", "snacks"} <= ni._NOT_BEFORE["j and j"]
    title = "J&J Snacks (JJSF) Q4 2026 Earnings Call Transcript"
    assert full.link(title) == ["JJSF"]
    assert full.link(title, feed_symbol="JJSF") == ["JJSF"]
    assert full.link(title, feed_symbol="JNJ") == ["JJSF"]
    assert full.link("J&J Snack Foods Corp. Q4 earnings beat estimates") == ["JJSF"]          # its registered name
    for word in ("Snack", "Snacks"):
        assert full.link(f"J&J {word} shares jump after earnings") == []                       # not Johnson & Johnson
        assert full.link(f"J&J {word} shares jump after earnings", feed_symbol="JNJ") == []
    assert full.link("J&J Shares Rise After Talc Ruling") == ["JNJ"]
    assert full.link("J&J shares rise as snacks maker JJSF reports") == ["JNJ", "JJSF"]      # only the next word counts
    assert full.link("Johnson & Johnson Snacks shares rise") == ["JNJ"]                 # its registered name: no guard


def test_a_capitalised_neighbour_makes_an_ambiguous_one_word_name_part_of_a_longer_name():
    linker = linker_of(("TGT", "Target Corporation"), ("F", "Ford Motor Company"), ("DAL", "Delta Air Lines"),
                       ("CCK", "Crown Holdings, Inc."))
    for headline in ["Target Hospitality shares soar on government contract",
                     "Danish Crown CEO steps down effective immediately",
                     "Henry Ford Health announces layoffs", "Ford Foundation faces lawsuit over grant",
                     "Delta Electronics shares jump on AI server demand", "Crown Prince shares his stock tips"]:
        assert linker.link(headline) == [], headline
    # The same names with nothing capitalised next to them (or only a context word, an acronym, a legal form, a
    # number, a day, a headline opener or punctuation) are the companies.
    assert linker.link("Target Corp. shares soar") == ["TGT"]
    assert linker.link("Target CEO Brian Cornell steps down") == ["TGT"]
    assert linker.link("Target Q3 earnings beat") == ["TGT"]
    assert linker.link("Target, Ford shares soar") == ["TGT", "F"]
    assert linker.link("Why Ford shares fall") == ["F"] and linker.link("Is Target stock a buy?") == ["TGT"]
    assert linker.link("After Delta earnings, Wall Street cheers") == ["DAL"]
    assert linker.link("Delta Air Lines Inc. shares rise") == ["DAL"]


def test_a_headline_opener_is_no_part_of_a_name():
    linker = linker_of(("F", "Ford Motor Company"))
    for word in sorted(ni._OPENERS):                      # the first word is capitalised whatever it is
        assert linker.link(f"{word.capitalize()} Ford recalls 700K vehicles") == ["F"], word
    for word in ("Henry", "Danish", "Edsel"):             # a given name or a nationality is part of the name
        assert linker.link(f"{word} Ford recalls 700K vehicles") == [], word


def test_the_neighbour_rule_only_applies_to_sentence_case_headlines():
    # In Title Case every word is capitalised, so a capital next to the name says nothing about the company.
    linker = linker_of(("DAL", "Delta Air Lines"))
    assert linker.link("Delta reports profit in December") == ["DAL"]
    assert linker.link("Delta Reports Record Profit In December") == ["DAL"]            # "Reports" would veto it
    assert linker.link("Delta Electronics reports profit in December") == []


def test_the_neighbour_rule_leaves_unambiguous_names_alone():
    linker = linker_of(("AAPL", "Apple Inc."), ("TGT", "Target Corporation"))
    assert linker.link("Apple Watch sales jump") == ["AAPL"]                           # "Apple" is no plain word here
    assert linker.link("Target Hospitality shares soar") == []                         # ... unlike "Target"


# --------------------------------------------------------------------------- brokers and rating agencies

def test_the_broker_set_is_the_reviewed_one_and_all_of_it_is_in_the_universe(universe):
    assert ni.BROKERS == frozenset("GS MS JPM BAC C WFC JEF EVR SF RJF PIPR SNEX BARC.L HSBA.L DBK.DE UBSG.SW BNP.PA "
                                   "MCO SPGI".split())
    assert ni.AGENCIES == frozenset({"MCO", "SPGI"})
    assert {i.symbol for i in universe} >= ni.BROKERS


@pytest.mark.parametrize("headline,expected", [
    # The bank or agency is the one who acts: it is dropped, the company it talks about stays.
    ("JPMorgan downgrades Intel", ["INTC"]),
    ("Goldman Sachs upgrades Apple to buy", ["AAPL"]),
    ("Morgan Stanley initiates Nvidia at overweight", ["NVDA"]),
    ("Jefferies maintains Buy on Coinbase", ["COIN"]),
    ("Barclays upgrades Tesla", ["TSLA"]),
    ("Wells Fargo downgrades Amazon", ["AMZN"]),
    ("Raymond James upgrades Apple", ["AAPL"]),
    ("Texas Instruments Shares Rise After Goldman Sachs Upgrade", ["TXN"]),
    ("Why Is Coinbase Stock Up Today? Shares Jump 8% to $112.26 After Jefferies Upgrades Coinbase to Buy", ["COIN"]),
    ("Goldman sees S&P 500 at 7,000", []),
    ("Telus Shares Rise After Morgan Stanley Upgrade", []),
    ("Parsons stock initiated at Overweight by Morgan Stanley with $70 target", ["PSN"]),
    ("Apple rated Buy at Goldman Sachs", ["AAPL"]),
    ("Tesla gets a target boost from Citi", ["TSLA"]),
    ("Bitcoin slump is testing its 'Tinkerbell effect,' says Deutsche Bank. Here's what to watch", []),
    ("Moody's cuts Italy outlook", []),
    ("Moody" + chr(0x2019) + "s downgrades Italy", []),
    ("Moody's places all of Boeing's ratings on review for a downgrade", ["BA"]),
    ("Moody's affirms Apple rating", ["AAPL"]),
    ("Moody's raises Intel outlook", ["INTC"]),
    # The bank is what the news is about: it stays.
    ("JPMorgan cuts 1,000 jobs in investment bank", ["JPM"]),
    ("Goldman Sachs raises dividend after stress test", ["GS"]),
    ("Goldman Sachs cuts 3,000 jobs", ["GS"]),
    ("Morgan Stanley earnings beat as trading revenue jumps", ["MS"]),
    ("Goldman reports record profit", ["GS"]),
    ("Bank of America profit rises", ["BAC"]),
    ("Goldman Sachs and Morgan Stanley earnings beat", ["GS", "MS"]),
    ("Analysts upgrade Bank of America to buy", ["BAC"]),                      # a rating of the bank itself
    ("Morgan Stanley upgrades Goldman Sachs", ["GS"]),
    ("Goldman Sachs upgrades Morgan Stanley", ["MS"]),                          # not back to the alias "Goldman"
])
def test_a_bank_named_as_the_actor_is_not_what_the_headline_is_about(full, headline, expected):
    assert full.link(headline) == expected


def test_a_bank_written_as_a_ticker_acts_like_one_written_as_a_name(full):
    assert full.link("GS downgrades Apple") == ["AAPL"]
    assert full.link("Apple upgraded by JPM") == ["AAPL"]
    assert full.link("BAC upgrades Tesla, WFC downgrades Amazon") == ["TSLA", "AMZN"]
    assert full.link("MCO cuts Italy outlook") == []
    assert full.link("GS earnings beat estimates") == ["GS"]                    # the bank's own news
    assert full.link("Analysts: GS, AAPL") == ["GS", "AAPL"]                    # tickers in a list: no verb at all


# A bank's view of the economy is not news about the bank: in a headline of a macro category (rates, inflation, jobs,
# tariffs, sanctions, war, trade) a view verb makes every bank and agency the forecaster.
VIEW_VERBS = "says said see sees expects warns predicts forecasts flags thinks calls estimates projects".split()


@pytest.mark.parametrize("headline", [
    "Bank of America Warns of 3 Rate Hikes: 4 High-Yield Energy Stocks Built to Profit Right Now",
    "AI boom could mint new geopolitical power players, Goldman Sachs says",
    "Goldman Sachs now expects the Fed to cut rates in March",
    "JPMorgan expects inflation to cool in 2027",
    "Morgan Stanley warns of a hawkish Fed as inflation stays sticky",
])
def test_a_bank_that_gives_a_view_on_the_economy_is_not_what_the_headline_is_about(full, headline):
    macro = {c["key"] for c in json.loads((KB / "news_categories.json").read_text(encoding="utf-8"))
             if c["scope"] == "macro"}
    assert ni.categorize(headline)["cat"] in macro
    assert full.link(headline) == []


@pytest.mark.parametrize("verb", VIEW_VERBS)
def test_each_view_verb_makes_the_bank_of_a_macro_headline_a_forecaster(full, verb):
    title = f"Goldman Sachs strategists {verb} Fed rate cuts in March"     # the verb does not follow the bank directly
    assert ni.categorize(title)["cat"] == "rate_cut"
    assert full.link(title) == []
    assert full.link("Goldman Sachs strategists welcome Fed rate cuts in March") == ["GS"]     # no view verb: it stays


def test_the_view_verbs_are_the_reviewed_ones():
    assert set(VIEW_VERBS) <= ni._VIEW_VERBS


def test_a_bank_in_a_macro_headline_without_a_view_verb_stays(full):
    assert full.link("US sanctions hit Citigroup Russia unit") == ["C"]
    assert full.link("Goldman Sachs says it will cut 3,000 jobs") == ["GS"]       # not a macro category: its own news


def test_the_other_companies_of_a_macro_headline_stay(full):
    assert full.link("Goldman Sachs expects rate cuts as Apple and Microsoft rally") == ["AAPL", "MSFT"]


def test_s_and_p_global_is_a_rating_agency_like_moodys(full):
    assert "SPGI" in ni.BROKERS and "SPGI" in ni.AGENCIES
    assert full.link("Fitch and S&P Global Ratings downgrade France") == []
    assert full.link("S&P Global Ratings downgrades Boeing to junk on cash burn") == ["BA"]
    assert full.link("S&P Global Q3 earnings beat estimates") == ["SPGI"]              # its own news stays
    assert full.link("S&P Global flash PMI shows slowdown") == []                       # the index provider, no context


def test_a_bank_that_is_only_a_ticker_in_an_analyst_headline_is_one_of_the_rated_stocks(full):
    assert full.link("SA analyst upgrades/downgrades: MU, GS, DDOG, GWRE") == ["MU", "GS", "DDOG"]
    assert full.link("Goldman Sachs (GS) Tesla price target raised to $500") == ["TSLA"]   # named as well: the rater
    assert full.link("Goldman Sachs Tesla price target raised to $500") == ["TSLA"]


@pytest.mark.parametrize("headline,expected", [
    # "says" before a bank makes it a source only after a comma or a colon ...
    ("Jamie Dimon says JPMorgan Chase could spend $20 billion on AI", ["JPM"]),
    ("Trump says JPMorgan discriminated against him", ["JPM"]),
    ("Stocks could fall 10%, says Goldman Sachs", []),
    ("Stocks could fall 10%: says Goldman Sachs", []),
    ("Ford Stock Jumps. It Can Be a 2027 Winner, Says Morgan Stanley.", ["F"]),
    # ... and a bank followed by "says" is a source when that closes the headline.
    ("Bitcoin could reach $266,000 'long term', JPMorgan says", []),
    ("Rates will stay high, Goldman Sachs said.", []),
    ("Stocks could fall 10%, JPMorgan says - Reuters", []),
    ("Goldman Sachs says it will cut 3,000 jobs", ["GS"]),
    ("Goldman Sachs said on Monday it will cut 3,000 jobs", ["GS"]),
    # by, at and from need no punctuation
    ("Apple stock rated Buy by Goldman Sachs", ["AAPL"]),
])
def test_a_bank_that_says_something_is_a_source_only_at_the_end_or_after_a_comma(full, headline, expected):
    assert full.link(headline) == expected


# A bank that cuts or raises a price target is the analyst, not what the headline is about (Citi in "Citi Just Cut Its
# Nvidia Target to $190"). It needs no category: the bank is followed by the verb (after an optional "just"), the title
# says "target", and another company is linked.
TARGET_VERBS = ("cut cuts raised raises lifted lifts lowered lowers trimmed trims reset resets boosted boosts hiked "
                "hikes")


@pytest.mark.parametrize("headline,expected", [
    ("Citi Just Cut Its Nvidia Target to $190", ["NVDA"]),
    ("Bank of America Just Raised Its Target to $300 for IBM", ["IBM"]),
    ("Morgan Stanley Cut Its Citigroup Target", ["C"]),
    ("Morgan Stanley resets Bank of America stock price target", ["BAC"]),
    ("Goldman Sachs raises Walmart price target to $120", ["WMT"]),
    ("Citi cuts price targets on Nvidia and Tesla", ["NVDA", "TSLA"]),                 # "targets"
    ("GS cuts NVDA price target", ["NVDA"]),                                           # banks written as tickers too
])
def test_a_bank_that_moves_a_price_target_is_the_analyst_not_the_subject(full, headline, expected):
    assert full.link(headline) == expected
    assert full.link(headline, cat="") == expected                    # the category is not needed
    assert full.link(headline, cat=(ni.categorize(headline) or {}).get("cat", "")) == expected
    assert ni.enrich([{"title": headline, "symbols": []}], full)[0]["symbols"] == expected


@pytest.mark.parametrize("verb", TARGET_VERBS.split())
def test_every_target_verb_makes_the_bank_the_analyst(full, verb):
    assert full.link(f"Citi {verb} Nvidia price target to $190", cat="") == ["NVDA"]
    assert full.link(f"Citi just {verb} Nvidia price target to $190", cat="") == ["NVDA"]
    assert full.link(f"JPMorgan Just {verb.capitalize()} Its Nvidia Target", cat="") == ["NVDA"]


def test_the_target_verbs_are_the_reviewed_ones():
    assert ni._TARGET_VERBS == frozenset(TARGET_VERBS.split())


def test_a_bank_stays_unless_every_condition_of_the_target_rule_holds(full):
    # no target in the title: the bank's own news
    assert full.link("JPMorgan Cuts Jobs as Nvidia Rallies", cat="") == ["JPM", "NVDA"]
    assert full.link("Citi Just Cut Its Nvidia Estimates", cat="") == ["C", "NVDA"]
    # the verb is not right after the bank
    assert full.link("Goldman Sachs Tesla price target raised to $500", cat="") == ["GS", "TSLA"]
    assert full.link("Goldman Sachs Is Said to Cut Nvidia Price Target", cat="") == ["GS", "NVDA"]
    assert full.link("Citi Also Raised Its Nvidia Target", cat="") == ["C", "NVDA"]
    assert full.link("Citi Cuts Just Two Price Targets on Nvidia", cat="") == ["NVDA"]      # "just" after the verb
    # only a bank can be the analyst: a company that raises something is what its headline is about
    assert full.link("Microsoft Raises Outlook as Goldman Sachs Lifts Its Target", cat="") == ["MSFT"]
    # a word that is no target verb
    assert full.link("Citi Sets Nvidia Target at $190", cat="") == ["C", "NVDA"]
    # nobody else is linked: the bank is all there is
    assert full.link("Citi Just Cut Its Price Target", cat="") == ["C"]
    assert full.link("Morgan Stanley raises its price target", cat="") == ["MS"]
    # all the banks are commenting: none of them is dropped
    assert full.link("Citi Cut Its Target as Goldman Sachs Raised Its Target", cat="") == ["C", "GS"]
    # a bank that is the object stays when another bank is the analyst
    assert full.link("Citi cuts Goldman Sachs price target", cat="") == ["GS"]
    # a bank that is named a second time, not as the analyst, stays too
    assert full.link("Citi Cut Its Nvidia Target While Citigroup Posts a Record Quarter", cat="") == ["C", "NVDA"]


def test_the_target_rule_does_not_remember_a_headline():
    linker = ni.make_linker([inst("C", "Citigroup Inc."), inst("NVDA", "Nvidia Corporation")])
    title = "Citi Just Cut Its Nvidia Target to $190"
    assert linker.link(title) == ["NVDA"]
    assert ni.make_linker([inst("C", "Citigroup Inc.")]).link(title) == ["C"]            # no other company: it stays
    assert linker.link(title) == ["NVDA"]
    assert linker.link("Citi Just Cut Its Target to $190") == ["C"]


@pytest.mark.parametrize("headline,cat,expected,with_bank", [
    ("Citi lifts Tesla price target to $500", "price_target_raised", ["TSLA"], ["TSLA"]),   # the verb needs no category
    ("Goldman Sachs Tesla price target raised to $500", "price_target_raised", ["TSLA"], ["GS", "TSLA"]),
    ("Moody's Boeing credit rating cut to junk", "rating_downgrade", ["BA"], ["MCO", "BA"]),
])
def test_an_analyst_headline_drops_the_banks_when_another_company_is_linked(full, headline, cat, expected, with_bank):
    assert ni.categorize(headline)["cat"] == cat
    assert full.link(headline) == expected                         # the category is looked up when it is not given
    assert full.link(headline, cat=cat) == expected
    assert full.link(headline, cat="") == with_bank                # a caller that says "no category" gets the bank too


def test_the_category_rule_in_detail():
    drop = ni.Linker._without_actors
    assert drop(["GS", "AAPL"], "", "analyst_upgrade") == ["AAPL"]
    assert drop(["AAPL", "JPM"], "", "price_target_raised") == ["AAPL"]
    assert drop(["GS", "AAPL"], "", "rating_downgrade") == ["AAPL"]
    assert drop(["GS", "AAPL"], "", "earnings_beat") == ["GS", "AAPL"]            # not an analyst headline
    assert drop(["GS", "AAPL"], "", "") == ["GS", "AAPL"]
    assert drop(["GS"], "", "analyst_upgrade") == ["GS"]                           # nobody else: it is the bank's news
    assert drop(["GS", "MS"], "", "analyst_upgrade") == ["GS", "MS"]
    assert drop(["MCO", "BA"], "", "rating_downgrade") == ["BA"]
    assert drop(["MCO"], "", "rating_downgrade") == []                             # an agency acts in a rating
    assert drop(["MCO", "BA"], "", "analyst_upgrade") == ["BA"]
    assert drop(["AAPL", "MSFT"], "", None) == ["AAPL", "MSFT"]                    # no bank: nothing to look up
    assert drop(["GS", "TSLA"], "Citi lifts Tesla price target to $500", None) == ["TSLA"]    # None: look the title up
    # a macro category with a view verb: the banks are the forecaster, even the only symbol
    assert drop(["GS", "AAPL"], "Goldman expects rate cuts", "rate_cut") == ["AAPL"]
    assert drop(["GS"], "Goldman expects rate cuts", "rate_cut") == []
    assert drop(["GS", "AAPL"], "Goldman hit by rate cuts", "rate_cut") == ["GS", "AAPL"]      # no view verb
    assert drop(["GS", "AAPL"], "Goldman expects strong earnings", "earnings_beat") == ["GS", "AAPL"]   # not macro
    assert drop(["MCO"], "Moody's warns of rate hikes", "rate_hike") == []
    # symbols that were only ticker words of the headline are exempt: they are the stocks the headline is about
    assert drop(["GS", "AAPL"], "", "analyst_upgrade", frozenset({"GS"})) == ["GS", "AAPL"]
    assert drop(["GS", "AAPL"], "Goldman expects rate cuts", "rate_cut", frozenset({"GS"})) == ["GS", "AAPL"]
    assert drop(["GS", "MS", "AAPL"], "", "analyst_upgrade", frozenset({"GS"})) == ["GS", "AAPL"]


def test_the_category_is_only_looked_up_when_a_bank_is_left_and_the_caller_gave_none(full, monkeypatch):
    calls = []
    real = ni.categorize
    monkeypatch.setattr(ni, "categorize", lambda title, cats=None: calls.append(title) or real(title, cats))
    assert full.link("Apple and Microsoft rally") == ["AAPL", "MSFT"] and calls == []     # no bank: no lookup
    assert full.link("JPMorgan downgrades Intel") == ["INTC"] and calls == []              # decided by the verb
    assert full.link("Goldman Sachs raises dividend", cat="") == ["GS"] and calls == []    # the caller knows
    assert full.link("Citi lifts Tesla price target to $500") == ["TSLA"] and calls == []   # decided by the target verb
    title = "Goldman Sachs Tesla price target raised to $500"
    assert full.link(title) == ["TSLA"] and calls == [title]


# --------------------------------------------------------------------------- bracketed tickers

@pytest.mark.parametrize("headline,expected", [
    ("Prudential (PRU) Q3 Earnings Beat Estimates", ["PRU"]),                 # Prudential Financial, not Prudential plc
    ("Prudential plc shares rise after results", ["PRU.L"]),
    ("Prudential Financial shares rise after results", ["PRU"]),
    ("Apple (APLE) shares fall", ["APLE"]),                                   # Apple Hospitality, not Apple Inc.
    ("Apple (AAPL) shares fall", ["AAPL"]),
    ("Alphabet (GOOG) beats estimates", ["GOOG"]),                            # the other share class of Alphabet
    ("Alphabet Inc. (NASDAQ: GOOGL) beats estimates", ["GOOGL"]),
    ("Alphabet Inc. (Nasdaq: GOOGL) beats estimates", ["GOOGL"]),
    ("Is Block (XYZ) Worth A Premium After $1.56B Settlements?", ["XYZ"]),    # confirmed: no context word needed
    ("Is Block (NYSE: XYZ) Worth the Risk?", ["XYZ"]),
    ("Block, Inc. (NYSE: XYZ) shares rise", ["XYZ"]),
    ("Is Flex (FLEX) a Buy?", ["FLEX"]),                                      # FLEX is stoplisted, "flex" a plain word
    ("Shell (SHEL) beats estimates", ["SHEL.L"]),                              # SHEL is the New York line of SHEL.L
    ("Banca Transilvania (TLV) profit record", ["TLV.RO"]),
    ("Jim Cramer Advises Ditching Stellantis (STLA) for General Motors (GM)", ["STLAP.PA", "GM"]),   # STLA: the ADR
    ("Is Novartis (NVS) a Buy?", ["NOVN.SW"]),
    ("HSBC (HSBC) shares rise", ["HSBA.L"]),
    ("Compass (CMPS) shares jump on psychedelic trial", []),                 # a plain word and another company
    ("Apple (AI) shares rally", ["AAPL"]),                                    # "(AI)" is no ticker: nothing is decided
])
def test_a_bracketed_ticker_vetoes_or_confirms_the_name(full, headline, expected):
    assert full.link(headline) == expected


def test_a_different_ticker_in_brackets_vetoes_an_ambiguous_name_even_with_context():
    linker = linker_of(("GHC", "Graham Holdings Company"), ("GHM", "Graham Corporation"), ("CPG", "Compass Group PLC"),
                       ("TGT", "Target Corporation"))
    assert linker.link("Graham (GHM) Q2 Earnings Beat Estimates") == ["GHM"]
    assert linker.link("Graham Holdings (GHC) Q2 Earnings Beat Estimates") == ["GHC"]
    assert linker.link("Graham Holdings Q2 earnings beat estimates") == ["GHC"]
    assert linker.link("Compass (CMPS) shares jump on psychedelic trial") == []
    assert linker.link("Compass Group (CPG) shares jump on trial") == ["CPG"]
    assert linker.link("Target (NYSE: TGT) shares fall") == ["TGT"]
    assert linker.link("Target (NYSE: TGTX) shares fall") == []


def test_a_bracketed_ticker_vetoes_a_us_name_but_a_foreign_name_may_wear_the_ticker_of_its_adr():
    linker = ni.make_linker([inst("ZZ", "Zzyzx Corporation"), inst("FOO.PA", "Fooland SA", "stock_eu", "PAR"),
                             inst("FOOL", "Wisdom Holdings Inc.")])
    assert linker.link("Zzyzx (ZZ) shares fall") == ["ZZ"]
    assert linker.link("Zzyzx (ZZYX) shares fall") == []                 # a US company has one ticker: another Zzyzx
    assert linker.link("Fooland (FOO) shares fall") == ["FOO.PA"]        # the letters of its own symbol
    assert linker.link("Fooland (FOOLX) shares fall") == ["FOO.PA"]      # the ticker of its ADR: nothing is settled
    assert linker.link("Fooland (FOOL) shares fall") == ["FOOL"]         # FOOL is another company of the universe


# Simply Wall St writes the exchange before the ticker: "Deutsche Telekom (XTRA:DTE)", "Tesco (LSE:TSCO)". The ticker
# belongs to THAT exchange, and its letters are often a US company (DTE Energy, Tractor Supply). So a ticker behind an
# exchange outside the US confirms a foreign name with the same letters, never vetoes a name, and is never read as the
# ticker of a US company.
FOREIGN_BRACKETS = [
    ("Deutsche Telekom (XTRA:DTE) Stock Still Looks Undervalued", ["DTE.DE"]),
    ("Tesco (LSE:TSCO) Is Back In The Spotlight", ["TSCO.L"]),
    ("Anglo American (LSE:AAL)", ["AAL.L"]),
    ("LVMH (ENXTPA:MC) Could Be 25% Below Fair Value", ["MC.PA"]),
    ("Broker Revenue Forecasts For Prudential plc (LON:PRU)", ["PRU.L"]),
    ("Merck KGaA (XTRA:MRK)", ["MRK.DE"]),
    ("Allianz (XTRA:ALV)", ["ALV.DE"]),
    ("Siemens Energy (XTRA:ENR)", ["ENR.DE"]),
    # the same kind of headline as the feeds deliver it
    ("Merck KGaA (XTRA:MRK), Why Is It Back In The Spotlight?", ["MRK.DE"]),
    ("Siemens Energy (XTRA:ENR) Shares Jump On Gas Turbine Orders", ["ENR.DE"]),
    ("LVMH Moët Hennessy - Louis Vuitton (ENXTPA:MC) Shares Slide After Results", ["MC.PA"]),
    ("Prudential (LSE:PRU) Asia Sales Rise", ["PRU.L"]),
    ("Deutsche Telekom (ETR:DTE) Is Up 3% After New 5G Deal", ["DTE.DE"]),
]
# Already right before: a foreign ticker that is no US ticker, or a bracket the name does not need.
FOREIGN_BRACKETS_ALREADY_RIGHT = [
    ("Siemens (XTRA:SIE) Lands Record Orders", ["SIE.DE"]),
    ("Shell (LSE:SHEL) Buys Back Shares", ["SHEL.L"]),
    ("Rheinmetall (XTRA:RHM) Wins Ammunition Order", ["RHM.DE"]),
    ("Vodafone Group (LSE:VOD) Shares Rise", ["VOD.L"]),
    ("Coca-Cola Europacific Partners (ENXTAM:CCEP) Stock May Be Reasonable As Cash Flow Supports It", ["CCEP.L"]),
]


@pytest.mark.parametrize("headline,expected", FOREIGN_BRACKETS + FOREIGN_BRACKETS_ALREADY_RIGHT)
def test_a_ticker_behind_a_foreign_exchange_confirms_the_foreign_name(full, headline, expected):
    assert full.link(headline) == expected
    assert full.link(headline, lang="en") == expected
    assert ni.enrich([{"title": headline, "symbols": []}], full)[0]["symbols"] == expected


@pytest.mark.parametrize("headline,expected", [
    ("Nvidia (NasdaqGS:NVDA) Stock Falls", ["NVDA"]),
    ("Griffon (NYSE:GFF) Rises On Earnings", ["GFF"]),
    ("Entergy (NYSE: ETR) shares jump", ["ETR"]),
    ("Argan Inc (NYSE:AGX) Q3 Earnings Beat Estimates on Strong Power Segment Growth", ["AGX"]),
    ("Deutsche Telekom (NASDAQ:DTE) Stock Rises", ["DTE"]),         # a US exchange: the ticker is DTE Energy's
    ("Frankfurt (Update: DTE) closes lower", ["DTE"]),              # "Update" is no exchange code (not in capitals)
    ("BREAKING: DTE shares jump after results", ["DTE"]),           # a label with a colon, but no bracket
    ("Utilities (US DTE shares jump after earnings)", ["DTE"]),     # a bracket, but no colon
    ("Frankfurt (X: DTE) closes lower", ["DTE"]),                   # an exchange code has two letters or more
])
def test_a_ticker_behind_a_us_exchange_or_no_exchange_is_a_us_ticker(full, headline, expected):
    assert full.link(headline) == expected


FOREIGN_CODES = ("XTRA LSE LON ENXTPA ENXTAM SWX BIT BME OM WSE BVB ETR FRA ISE SEHK ASX TSX TSE DB AIM ENXTBR OB HLSE"
                 .split())
US_CODES = ("NYSE NYSEAM NYSEARCA NYSEMKT ARCA AMEX NASDAQ NASDAQGS NASDAQGM NASDAQCM NasdaqGS NasdaqGM NasdaqCM BATS "
            "CBOE OTC OTCPK OTCQB OTCQX OTCMKTS OTCBB PINK".split())


@pytest.mark.parametrize("code", FOREIGN_CODES)
def test_the_word_after_a_foreign_exchange_code_is_never_a_us_ticker(universe, full, code):
    assert "DTE" in {i.symbol for i in universe}                                # a real US ticker: DTE Energy
    for form in (f"({code}:DTE)", f"({code}: DTE)"):
        got = full.link(f"Frankfurt {form} closes lower")
        assert "DTE" not in got, form
        assert got == (["DTE.DE"] if code in ("XTRA", "ETR", "FRA") else []), form    # German codes: Deutsche Telekom
    assert full.link("Frankfurt (DTE) closes lower") == ["DTE"]                 # without the code it is a ticker again


@pytest.mark.parametrize("code", US_CODES)
def test_the_word_after_a_us_exchange_code_is_a_us_ticker(code):
    linker = ni.make_linker([inst("DTE", "DTE Energy"), inst("DTE.DE", "Deutsche Telekom", "stock_eu", "XETRA")])
    for form in (f"({code}:DTE)", f"({code}: DTE)"):
        assert linker.link(f"Frankfurt {form} closes lower") == ["DTE"], form


def test_a_foreign_exchange_bracket_confirms_a_foreign_name_and_never_vetoes_a_name():
    linker = ni.make_linker([inst("ZZ", "Zzyzx Corporation"), inst("XYZ", "Quuxland Inc."), inst("TGT", "Target Corp"),
                             inst("FOO.PA", "Fooland SA", "stock_eu", "PAR"),
                             inst("WEIR.L", "Weir Group PLC", "stock_eu", "LSE")])
    # the letters of a foreign symbol confirm the name, an ambiguous one too (no context word needed)
    assert linker.link("Weir Is Back") == []
    assert linker.link("Weir (LSE:WEIR) Is Back") == ["WEIR.L"]
    assert linker.link("Weir (AIM:WEIR) Is Back") == ["WEIR.L"]               # AIM has no suffix: the name confirms
    assert linker.link("Weir (XTRA:WEIR) Is Back") == ["WEIR.L"]              # a German code, a British symbol
    assert linker.link("Fooland (ENXTPA:FOO) shares fall") == ["FOO.PA"]
    # other letters settle nothing: no veto, and an ambiguous name still needs its context word
    assert linker.link("Fooland (ENXTPA:BAR) shares fall") == ["FOO.PA"]
    assert linker.link("Weir (LSE:BAR) Is Back") == []
    assert linker.link("Weir (LSE:BAR) shares are back") == ["WEIR.L"]
    # the letters of a US company after a foreign exchange are neither a veto nor that company
    assert linker.link("Weir (LSE:XYZ) shares are back") == ["WEIR.L"]
    assert linker.link("Fooland (ENXTPA:XYZ) shares fall") == ["FOO.PA"]
    # a US name is not vetoed by a foreign ticker, but a US exchange still vetoes it
    assert linker.link("Zzyzx (LSE:ZZYX) shares fall") == ["ZZ"]
    assert linker.link("Zzyzx (NYSE:ZZYX) shares fall") == []
    # the foreign ticker confirms foreign names only: Target is the US company, whatever the bracket says
    assert linker.link("Target (LSE:TGT) Is Back") == []
    assert linker.link("Target (NYSE:TGT) Is Back") == ["TGT"]


def test_a_foreign_ticker_still_confirms_in_romanian_headlines_and_for_acronyms(full):
    assert full.link("Petrom (BVB:SNP) raportează profit record", lang="ro") == ["SNP.RO"]
    assert full.link("Banca Transilvania (BVB:TLV) profit record", lang="ro") == ["TLV.RO"]
    assert full.link("Acțiunile (BVB:BRD) cresc după rezultate", lang="ro") == ["BRD.RO"]
    assert full.link("Acțiunile (ASX:BRD) cresc după rezultate", lang="ro") == ["BRD.RO"]   # an acronym is no US ticker


# A foreign bracket also LINKS the listing it names: "SAP (XTRA:SAP)" is SAP.DE, though a name of three letters is no
# name. The exchange code gives the suffix of the Yahoo symbol, the universe says whether that listing exists.
EXCHANGE_SUFFIXES = {"XTRA": ".DE", "ETR": ".DE", "FRA": ".DE", "LSE": ".L", "LON": ".L", "ENXTPA": ".PA",
                     "EPA": ".PA", "ENXTAM": ".AS", "AMS": ".AS", "SWX": ".SW", "SIX": ".SW", "VTX": ".SW",
                     "BIT": ".MI", "BME": ".MC", "OM": ".ST", "STO": ".ST", "WSE": ".WA", "BVB": ".RO"}
FOREIGN_LISTINGS = [
    ("SAP (XTRA:SAP) Just Gave Investors Something To Think About", ["SAP.DE"]),
    ("AXA (ENXTPA:CS) Could Be 13% Below Fair Value", ["CS.PA"]),
    ("Infineon (ETR:IFX) and Siemens (XTRA:SIE) rise", ["IFX.DE", "SIE.DE"]),
    ("UBS Group (SWX:UBSG) Cuts Nvidia Price Target To $150", ["NVDA"]),
    # the Yahoo feeds of EU blue chips with short names
    ("Will PixelWerks One Launch Change BMW's (XTRA:BMW) Narrative", ["BMW.DE"]),
    ("GSK (LSE:GSK) Stock May Trade At A Discount As Jideytro Review Starts", ["GSK.L"]),
    ("Eni (BIT:ENI) Backs $51 Billion Argentina LNG Project", ["ENI.MI"]),
    ("Why Is ING Groep (ENXTAM:INGA) Exiting A Nearly Two Decade Thailand Investment?", ["INGA.AS"]),
    ("RWE (XTRA:RWE) Is Backing A €140 Million Fusion Materials Plant", ["RWE.DE"]),
    ("WPP (LSE:WPP) Lawsuit Over Media Buying Practices Can Proceed", ["WPP.L"]),
    ("Is Koninklijke KPN (ENXTAM:KPN) Trading At A Premium To Earnings?", ["KPN.AS"]),
    ("Why Is UBS Group (SWX:UBSG) Facing A US Charter Review After A $125 Million AML Fine?", ["UBSG.SW"]),
    # a bank written with its ticker acts like one written with its name
    ("UBS Group (SWX:UBSG) Upgrades Nvidia", ["NVDA"]),
    ("Barclays (LSE:BARC) Profit Rises", ["BARC.L"]),
    # in the order of the headline
    ("SAP (XTRA:SAP) and Siemens Energy (XTRA:ENR) lead the Dax", ["SAP.DE", "ENR.DE"]),
    ("Siemens Energy (XTRA:ENR) and SAP (XTRA:SAP) lead the Dax", ["ENR.DE", "SAP.DE"]),
]


@pytest.mark.parametrize("headline,expected", FOREIGN_LISTINGS)
def test_a_foreign_bracket_links_the_listing_of_its_exchange(full, headline, expected):
    assert full.link(headline) == expected
    assert full.link(headline, cat="") == expected
    assert full.link(headline, lang="en", feed_symbol="NVDA") == expected             # the feed does not matter
    assert ni.enrich([{"title": headline, "symbols": []}], full)[0]["symbols"] == expected


def test_a_bank_with_a_foreign_bracket_is_the_analyst_when_the_category_says_so(full):
    assert full.link("Barclays (LSE:BARC) Upgrades Tesla") == ["TSLA"]                  # name and bracket: BARC.L
    assert full.link("Tesla Upgraded By UBS Group (SWX:UBSG)") == ["TSLA"]


def test_a_foreign_bracket_links_in_the_feed_of_its_company_too(full):
    title = "SAP (XTRA:SAP) Stock Could Be Cheap Based On Future Cash Flow"
    assert full.link(title) == ["SAP.DE"]
    assert full.link(title, feed_symbol="SAP.DE") == ["SAP.DE"]
    item = {"title": title, "symbols": [], "feed_symbol": "SAP.DE", "group": "yahoo", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == ["SAP.DE"]


def test_the_exchange_codes_of_the_brackets_have_the_reviewed_suffixes():
    assert ni._EXCHANGE_SUFFIX == EXCHANGE_SUFFIXES
    assert all(ni._foreign_exchange(code) for code in EXCHANGE_SUFFIXES)         # none of them is a US exchange
    suffixes = {i.symbol[len(ni._base(i.symbol)):] for i in build_universe(online=False)
                if i.cls.startswith("stock") and i.exchange != "US"}
    assert {s for s in suffixes if "-" not in s} <= set(EXCHANGE_SUFFIXES.values())   # the snapshot has no other


@pytest.mark.parametrize("code,suffix", sorted(EXCHANGE_SUFFIXES.items()))
def test_a_foreign_bracket_picks_the_suffix_of_its_exchange(code, suffix):
    listings = [inst(f"ZZQ{s}", "Zzq Holdings SA", "stock_eu", "XXX") for s in sorted(set(EXCHANGE_SUFFIXES.values()))]
    linker = ni.make_linker(listings)
    assert linker.link(f"Frankfurt report ({code}:ZZQ) is back") == [f"ZZQ{suffix}"]
    assert linker.link(f"Frankfurt report ({code}: ZZQ) is back", lang="ro") == [f"ZZQ{suffix}"]
    assert linker.link(f"Frankfurt report ({code}:ZZQX) is back") == []                  # another ticker


@pytest.mark.parametrize("code", ("ASX TSX TSXV SEHK DB AIM ENXTBR ENXTLS CPSE HLSE OB ISE TSE NSEI SHSE KOSE TASE "
                                  "JSE").split())
def test_a_foreign_bracket_of_an_exchange_without_a_suffix_links_nothing(code):
    listings = [inst(f"ZZQ{s}", "Zzq Holdings SA", "stock_eu", "XXX") for s in sorted(set(EXCHANGE_SUFFIXES.values()))]
    assert ni.make_linker(listings).link(f"Frankfurt report ({code}:ZZQ) is back") == []


@pytest.mark.parametrize("bracket,symbol", [
    ("(LSE:BT.A)", "BT-A.L"), ("(LSE:BT-A)", "BT-A.L"), ("(LSE: BT.A )", "BT-A.L"), ("(OM:VOLV B)", "VOLV-B.ST"),
    ("(OM:ERIC B)", "ERIC-B.ST"), ("(STO:HM B)", "HM-B.ST"), ("(OM:NDA SE)", "NDA-SE.ST"), ("(LSE:BA.)", "BA.L"),
    ("(LSE:BA)", "BA.L"), ("(XTRA:SAP)", "SAP.DE"), ("(ENXTPA:MC)", "MC.PA"), ("(BME:SAN)", "SAN.MC"),
    ("(WSE:PKO)", "PKO.WA"), ("(BVB:SNP)", "SNP.RO"), ("(SWX:NOVN)", "NOVN.SW"), ("(BIT:ISP)", "ISP.MI"),
    ("(XTRA:VOW3)", "VOW3.DE"), ("(XTRA:DB1)", "DB1.DE"), ("(XTRA:8TRA)", "8TRA.DE"), ("(BIT:A2A)", "A2A.MI"),
    ("(BVB:H2O)", "H2O.RO"), ("(OM:TEL2 B)", "TEL2-B.ST"), ("(OM:ESSITY B)", "ESSITY-B.ST"),
])
def test_a_foreign_bracket_names_share_classes_and_trailing_dots_in_the_form_of_yahoo(full, bracket, symbol):
    assert symbol in {i.symbol for i in build_universe(online=False)}
    assert full.link(f"Report on {bracket} is back") == [symbol]


@pytest.mark.parametrize("bracket", [
    "(LSE:ZZZZ)", "(LSE:BT.B)", "(OM:VOLV A)", "(OM:VOLV BB)", "(LSE:BT A B)", "(LSE:BT.A", "LSE:BT.A)",
    "(LSE:)", "(LSE BT)", "(lse:BT)", "(Lse:SAP)", "(XTRA:sap)", "(XTRA:1234567)", "(XTRA:SAP SE)",
    "(XTRA:SAP, XTRA:SIE)", "(XTRA SAP)", "(XTRA-SAP)", "(XTRA.SAP)",
])
def test_a_bracket_that_names_no_listing_links_nothing(full, bracket):
    assert full.link(f"Report on {bracket} is back") == []


def test_a_bank_with_a_share_class_in_a_foreign_bracket_is_the_analyst_too(monkeypatch):
    linker = ni.make_linker([inst("ZZB-A.ST", "Zzb Bank", "stock_eu", "STO"), inst("NVDA", "Nvidia Corporation")])
    monkeypatch.setattr(ni, "BROKERS", ni.BROKERS | {"ZZB-A.ST"})
    assert linker.link("Frankfurt report (OM:ZZB A) Cuts Nvidia Price Target", cat="") == ["NVDA"]
    assert linker.link("Frankfurt report (OM:ZZB A) Upgrades Nvidia", cat="") == ["NVDA"]
    assert linker.link("Frankfurt report (OM:ZZB A) Posts Record Profit", cat="") == ["ZZB-A.ST"]


def test_a_foreign_bracket_links_whatever_the_size_of_the_headline_and_the_ticker():
    assert ni.make_linker([inst("QXVWZK.DE", "Alpha Beta Holdings", "stock_eu", "XETRA")]).link(
        "Report (XTRA:QXVWZK) is back") == ["QXVWZK.DE"]                          # six characters, no name to help
    linker = ni.make_linker([inst("SAP.DE", "SAP SE", "stock_eu", "XETRA")])
    assert linker.link("(XTRA:SAP)") == ["SAP.DE"]                                # nothing else in the headline
    assert linker.link("SAP (XTRA:SAP)") == ["SAP.DE"]
    assert linker.link("SAP (XTRA:SAP) STOCK COULD BE CHEAP BASED ON FUTURE CASH FLOW") == ["SAP.DE"]   # in capitals


def test_only_the_stocks_of_the_universe_are_listings():
    linker = ni.make_linker([inst("ZZQ.DE", "Zzq Fund", "etf", "XETRA"), inst("ZZR.DE", "Zzr Coin", "crypto", "XETRA"),
                             inst("ZZS.DE", "Zzs AG", "stock_eu", "XETRA")])
    assert linker.link("Report (XTRA:ZZQ) is back") == []
    assert linker.link("Report (XTRA:ZZR) is back") == []
    assert linker.link("Report (XTRA:ZZS) is back") == ["ZZS.DE"]
    assert ni.make_linker([]).link("Report (XTRA:ZZS) is back") == []


def test_a_foreign_bracket_does_not_link_a_us_ticker_or_a_us_exchange_code():
    linker = ni.make_linker([inst("SAP", "Sapient Holdings"), inst("SAP.DE", "SAP SE", "stock_eu", "XETRA")])
    assert linker.link("Report (XTRA:SAP) is back") == ["SAP.DE"]                   # not the US ticker SAP
    assert linker.link("Report (NYSE:SAP) is back") == ["SAP"]                      # a US exchange: the US ticker
    assert linker.link("Report (NasdaqGS:SAP) is back") == ["SAP"]
    assert linker.link("Report (SAP) is back") == ["SAP"]


# --------------------------------------------------------------------------- phrases that are not the company

@pytest.mark.parametrize("headline,expected", [
    ("Oracle of Omaha buys more Apple shares", ["AAPL"]),
    ("Oracle shares jump after earnings", ["ORCL"]),
    ("Chevron doctrine overturned by Supreme Court", []),
    ("Chevron shares fall after earnings", ["CVX"]),
    ("Da Vinci surgical robot sales rise", []),
    ("Vinci shares jump on earnings", ["DG.PA"]),
    ("Amazon rainforest fires worsen; stocks fall", []),
    ("Amazon shares jump after earnings", ["AMZN"]),
    ("Palo Alto-based startup raises $50 million", []),
    ("Palo Alto Networks shares jump on guidance", ["PANW"]),
    ("Merck KGaA shares jump after pharma deal", ["MRK.DE"]),                 # the German company, not Merck & Co.
    ("Merck & Co. shares rise on cancer drug data", ["MRK"]),
    ("Merck beats estimates", ["MRK"]),
    ("The Bancorp shares jump after earnings", []),                           # a name that is a generic word
])
def test_phrases_that_name_something_else_or_another_company(full, headline, expected):
    assert full.link(headline) == expected


def test_bancorp_and_sage_are_never_names():
    assert {"bancorp", "sage"} <= ni._NEVER_NAMES
    assert "sage" not in ni.AMBIGUOUS_NAMES


# --------------------------------------------------------------------------- aliases

def test_aliases_point_at_symbols_of_the_snapshot_and_are_long_enough(universe):
    symbols = {i.symbol for i in universe}
    assert [a for a, s in ni.ALIASES.items() if s not in symbols] == []
    assert [a for a in ni.ALIASES if len(a) < ni.MIN_NAME_LEN] == []
    assert [a for a in ni.ALIASES if a != a.lower()] == []
    for common_word in ("ford", "delta", "southwest", "vertex", "abbott"):
        assert common_word in ni.AMBIGUOUS_NAMES


@pytest.mark.parametrize("headline,symbol", [
    ("Google faces new antitrust ruling", "GOOGL"), ("Facebook owner Meta shares rise", "META"),
    ("Meta cuts 1.5M teen accounts", "META"), ("Disney CEO Bob Iger to step down", "DIS"),
    ("Eli Lilly's Zepbound sales jump", "LLY"), ("Lilly shares rise", "LLY"), ("Exxon Mobil profit falls", "XOM"),
    ("Micron stock jumps", "MU"), ("Micron is downgraded", "MU"), ("Palantir wins contract", "PLTR"),
    ("Super Micro shares plunge", "SMCI"), ("Mercedes recalls 144,000 cars", "MBG.DE"),
    ("JPMorgan raises dividend", "JPM"), ("Berkshire buys more Occidental", "BRK-B"),
    ("Goldman reports record profit", "GS"), ("T-Mobile US raises guidance", "TMUS"),
    ("Hewlett Packard Enterprise shares rise", "HPE"), ("HP Inc. earnings beat", "HPQ"),
])
def test_aliases(full, headline, symbol):
    assert symbol in full.link(headline)


@pytest.mark.parametrize("headline,symbol", [
    ("Palo Alto shares jump on earnings", "PANW"), ("Ulta shares rise after earnings", "ULTA"),
    ("Ulta Beauty earnings beat estimates", "ULTA"), ("Swiss Re shares rise after results", "SREN.SW"),
    ("M&S shares jump after results", "MKS.L"), ("Marks & Spencer beats estimates", "MKS.L"),
    ("Academy Sports shares jump on earnings", "ASO"), ("Allegiant Air shares rise after earnings", "ALGT"),
    ("Merck KGaA shares jump after pharma deal", "MRK.DE"),
    ("Digi rezultate trimestriale peste așteptări", "DIGI.RO"),
    ("Aquila rezultate trimestriale peste așteptări", "AQ.RO"),
    ("Hilton shares jump after earnings", "HLT"), ("Hilton CEO Chris Nassetta raises outlook", "HLT"),
])
def test_recall_aliases_link_exactly_that_company(full, headline, symbol):
    assert full.link(headline, lang="ro" if symbol.endswith(".RO") else None) == [symbol]


def test_the_recall_aliases_exist_and_are_ignored_when_the_symbol_is_not_in_the_universe(universe, mini):
    aliases = {"palo alto": "PANW", "ulta": "ULTA", "swiss re": "SREN.SW", "m and s": "MKS.L", "academy sports": "ASO",
               "allegiant air": "ALGT", "digi": "DIGI.RO", "aquila": "AQ.RO", "merck kgaa": "MRK.DE", "hilton": "HLT"}
    assert {a: ni.ALIASES.get(a) for a in aliases} == aliases
    assert ni.ACRONYMS == {"BRD": "BRD.RO"}                                  # matched like a ticker, see below
    assert mini.link("Palo Alto shares jump on earnings") == [] and mini.link("M&S shares jump") == []


def test_hilton_is_the_hotel_company_only_with_a_stock_word_and_not_as_part_of_a_name(full):
    assert "hilton" in ni.AMBIGUOUS_NAMES                                      # a surname and a place as well
    assert full.link("Hilton shares jump after earnings") == ["HLT"]
    assert full.link("Hilton Worldwide Q3 earnings beat estimates") == ["HLT"]    # the registered name needs no word
    assert full.link("Hilton Grand Vacations Q3 earnings beat estimates") == ["HGV"]
    assert full.link("Hilton (HLT) beats estimates") == ["HLT"]
    assert full.link("Hilton opens a hotel in Rome") == []                     # no stock word
    assert full.link("Paris Hilton shares a new photo") == []                  # a capitalised neighbour
    assert full.link("Stocks: Hilton Head Island housing market cools") == []


def test_brd_is_matched_as_an_acronym_also_in_romanian_headlines(full):
    assert full.link("BRD acțiunile cresc după rezultate", lang="ro") == ["BRD.RO"]
    assert full.link("Bursa: BRD raportează profit record", lang="ro") == ["BRD.RO"]
    assert full.link("BRD results beat expectations") == ["BRD.RO"]
    assert full.link("Brd results beat expectations") == []                  # an acronym: upper case only
    assert full.link("Latest FDA approvals include BRD treatment for cattle", lang="en") == []   # a cattle disease
    assert ni.make_linker([inst("NVDA", "Nvidia")]).link("BRD acțiunile cresc", lang="ro") == []   # no BRD.RO here


def test_an_alias_whose_symbol_is_not_in_the_universe_is_ignored(mini):
    assert "DIS" not in {i.symbol for i in load_universe("mini")}
    assert mini.link("Disney CEO Bob Iger to step down") == []
    assert mini.link("Google faces new ruling") == ["GOOGL"]                  # GOOGL is in the mini universe
    assert mini.link("Alphabet (Google) beats estimates") == ["GOOGL"]


# --------------------------------------------------------------------------- real-looking headlines

@pytest.mark.parametrize("headline,expected", [
    ("Tesla shares rise after CEO Musk buys $1 billion of stock", ["TSLA"]),
    ("Elliott takes $2.5 billion stake in Southwest Airlines", ["LUV"]),
    ("Berkshire Hathaway trims Apple stake again", ["BRK-B", "AAPL"]),
    ("Banca Transilvania raportează profit record", ["TLV.RO"]),
    ("Hackers steal customer data in AT&T breach", ["T"]),
    ("J&J faces thousands of lawsuits over talc products", ["JNJ"]),
    ("SEC drops case against Coinbase", ["COIN"]),
    ("Jensen Huang sells $500 million of Nvidia shares under trading plan", ["NVDA"]),
    ("Nvidia leads chip stocks lower as Micron is downgraded", ["NVDA", "MU"]),
    ("Futures mixed ahead of Fed decision — MSFT, NVDA, ORCL, SOFI in focus", ["MSFT", "NVDA", "ORCL"]),
    ("Brighthouse Financial, Tesla and other stocks moving lower in pre-market trading", ["BHF", "TSLA"]),
    ("Is CEG Stock's Drop a Chance to Buy?", ["CEG"]),
    ("Duolingo started at buy with $200 price target at a broker", ["DUOL"]),
    ("Accenture replaces Americas CEO after internal review", ["ACN"]),
    ("Verizon to acquire a fiber broadband operator in $6.5 billion deal", ["VZ"]),
    # Words that are tickers or names elsewhere (acronyms, other languages, publishers) seen in real feeds.
    ("România a avut în T3 2026 o creștere economică, a doua din statele membre UE", []),
    ("FDA clears new treatment for CNS lymphoma - STAT", []),
    ("Startup gains 17% on stock market debut - EL PAÍS English", []),
    ("States settle suit over a media merger, clearing key hurdle - MS NOW", []),
    ("Sellers on Walmart's Flipkart sue CCI over antitrust probe", ["WMT"]),
    ("Google, Amazon, Microsoft and Meta could dominate AI agents - PPC Land", ["GOOGL", "AMZN", "MSFT"]),
    ("Weekly roundup: Ford and GM clash on trade policy - CBT News", ["GM"]),
    ("Trump says prices are going down - LiveNOW from FOX", []),
    ("President criticises Exxon, Chevron, Shell and BP over gas prices", ["XOM", "CVX"]),
    ("S&P 500 cuts losses as tech rebounds", []),
    ("What to watch in markets this week", []),
    ("Stocks: DOW jumps 500 points as yields fall", []),                 # the index, not Dow Inc.
    ("A PEG ratio below 1 looks cheap", []),                             # a valuation ratio, not PSEG
])
def test_real_looking_headlines(full, headline, expected):
    assert full.link(headline) == expected


def test_macro_and_crypto_headlines_of_the_knowledge_table_link_nothing(full):
    macro = {"rate_hike", "rate_cut", "rate_hold", "inflation_hot", "inflation_cool", "jobs_strong", "jobs_weak",
             "geopolitical", "opec_cut", "opec_raise", "tariffs", "trade_deal", "sanctions", "peace_progress",
             "crypto_hack", "crypto_etf", "crypto_etf_outflows", "crypto_crackdown", "romania_market"}
    rows = [(h, c) for h, c in HEADLINES if c in macro and "Transilvania" not in h]
    assert len(rows) > 30
    for headline, cat in rows:
        assert full.link(headline) == [], (cat, headline)


def test_the_sample_headlines_never_return_more_than_three_or_duplicates(full):
    for headline, _ in HEADLINES:
        got = full.link(headline)
        assert len(got) <= 3 and len(got) == len(set(got)), headline


# --------------------------------------------------------------------------- upper-case words that are no tickers

@pytest.mark.parametrize("headline,expected", [
    ("Nvidia unlikely to ship RTX Pro 5500 to China as chip smuggling shifts to Europe - report", ["NVDA"]),
    ("Nvidia RTX 5090 supply improves", ["NVDA"]),
    ("Pfizer" + chr(0x2019) + "s ALK-Positive lung cancer drug wins approval", ["PFE"]),
    ("RTX shares jump after earnings", ["RTX"]),
    ("RTX Corp shares jump after earnings", ["RTX"]),
    ("GM 2027 Chevy Bolt launch", ["GM"]),                               # a year is no model number
    ("NVDA 5% jump lifts chip stocks", ["NVDA"]),                         # nor is a percentage
])
def test_a_ticker_that_belongs_to_a_model_name_or_a_compound_is_no_ticker(full, headline, expected):
    assert full.link(headline) == expected


@pytest.mark.parametrize("word", sorted(ni._MODEL_WORDS))
def test_a_ticker_followed_by_a_model_word_is_a_product(word):
    linker = linker_of(("RTX", "RTX Corporation"))
    assert linker.link("RTX chips ship") == ["RTX"]
    assert linker.link(f"RTX {word} chips ship") == [] == linker.link(f"RTX {word.capitalize()} chips ship")


@pytest.mark.parametrize("after,linked", [("5090", False), ("750", False), ("2027", True), ("1999", True), ("50", True),
                                          ("5%", True), ("3M", True)])
def test_a_ticker_followed_by_a_model_number_is_a_product(after, linked):
    linker = linker_of(("RTX", "RTX Corporation"))
    assert linker.link(f"RTX {after} chips ship") == (["RTX"] if linked else [])


def test_a_ticker_followed_by_a_hyphen_and_a_capitalised_word_is_a_compound():
    linker = linker_of(("ALK", "Alaska Air Group"), ("NVDA", "Nvidia"))
    assert linker.link("ALK-Positive lung cancer drug wins approval") == []
    assert linker.link("ALK shares fall") == ["ALK"] and linker.link("NVDA-backed fund rises") == ["NVDA"]


def test_a_crypto_coin_symbol_is_not_a_stock_ticker(full):
    stocks = [inst("STX", "Seagate Technology"), inst("ENS", "EnerSys"), inst("NVDA", "Nvidia")]
    coins = [inst("STX-USD", "Stacks", "crypto", "CRYPTO"),
             inst("ENS-USD", "Ethereum Name Service", "crypto", "CRYPTO")]
    assert ni.make_linker(stocks).link("STX and ENS jump 20% as NVDA rallies") == ["STX", "ENS", "NVDA"]
    linker = ni.make_linker(stocks + coins)                              # every coin of the universe is stoplisted
    assert linker.link("STX and ENS jump 20% as NVDA rallies") == ["NVDA"]
    assert linker.link("Seagate Technology shares rise") == ["STX"]      # the company is still found by its name
    assert full.link("Flare FLR token jumps 20%") == []                  # FLR is Fluor's ticker and Flare's coin
    assert full.link("Fluor shares jump after earnings") == ["FLR"]


def test_us_tickers_are_not_matched_in_romanian_headlines(full):
    linker = ni.make_linker([inst("PIB", "Zzyzx Industrial Bank"), inst("NVDA", "Nvidia")])
    assert linker.link("PIB creste in T3") == linker.link("PIB creste in T3", lang="en") == ["PIB"]
    assert linker.link("PIB creste in T3", lang="ro") == []
    assert linker.link("NVDA creste", lang="ro") == [] and linker.link("NVDA creste", lang="en") == ["NVDA"]
    assert linker.link("Nvidia si NVDA cresc", lang="ro") == ["NVDA"]    # names still work, in every language
    assert full.link("Roxana Steiner, COO, STC Partners: Sunt blocaje tehnice care au dus la sc" + chr(0x103)
                     + "deri", lang="ro") == []


# --------------------------------------------------------------------------- titles are cleaned like categorize does

@pytest.mark.parametrize("title", [None, 5, 3.5, b"Apple rises", ["Apple"], {"title": "Apple"}, object()])
def test_a_title_that_is_not_a_string_links_nothing(mini, title):
    assert mini.link(title) == []
    assert ni.link_symbols(title, mini) == []


def test_link_handles_curly_apostrophes_of_every_kind(full):
    for quote in (chr(0x2018), chr(0x2019), chr(0x201B), "'"):
        assert full.link("McDonald" + quote + "s to raise prices") == ["MCD"], ascii(quote)
        assert full.link("Moody" + quote + "s Investors Service news") == ["MCO"], ascii(quote)
    assert full.link("Lowe" + chr(0x2018) + "s raises forecast") == ["LOW"]


def test_link_cuts_the_title_first_and_cleans_what_is_left(mini):
    cut = ni._MAX_TITLE_CHARS
    assert mini.link("x" * (cut - len(" Apple")) + " Apple") == ["AAPL"]            # the last word just fits
    assert mini.link("x" * (cut - len(" Apple") + 1) + " Apple") == []              # one character more is cut away
    assert mini.link("Apple" + " " * (3 * cut) + "Microsoft rises") == ["AAPL"]    # cut first, collapse after
    assert mini.link("Apple rises " + "word " * 100000) == ["AAPL"]


def test_a_junk_title_does_not_make_linking_slow(full):
    for title in ["Apple " * 200000, "(" * 100000 + "Apple", "A" * 1000000, "Nvidia, " * 100000, "NVDA " * 200000]:
        assert _time(lambda: full.link(title)) < 0.5, title[:20]


# --------------------------------------------------------------------------- the single-word names

def test_bare_names_lists_the_single_word_names_that_link_without_context():
    linker = linker_of(("ZZ", "Zzyzx Inc."), ("TGT", "Target Corporation"), ("TT", "Two Words Inc"),
                       ("NX", "Next plc"), ("ULTA", "Ulta Beauty"))
    assert linker.bare_names() == ["ulta", "zzyzx"]        # not ambiguous (Target), never a name (Next), nor two words


# The single-word, non-ambiguous stock names of the committed universe snapshot, accent-free and lower-case: 684 (681
# registered names plus the aliases Ulta, Digi and Aquila). Each one links on a capitalised word alone ("Alcoa jumps"),
# so a name that is new after a universe refresh has to be looked at before it is added here.
BARE_NAMES = """
    aaon abbvie accenture acciona accor acerinox acushnet adapthealth addtech adeia adidas adient adobe adyen
    aecom aegon aena aerovironment aflac agco agilysys airbnb airbus aixtron akzonobel albemarle albertsons
    alcoa alcon alkermes allegion allegro allianz allstate alphabet altria amazon amcor amentum ameren amerisafe
    ametek amex amgen amphenol amplifon amrize andersons antibiotice antofagasta appfolio apple applovin
    aptargroup aptiv aquila aramark arcbest arcelormittal archrock arcosa argan aroundtown artivion asml
    assurant astrazeneca aurubis autodesk autoliv autonation autotrader autozone avantor avient avio avista
    aviva avnet axalta azenta azimut balchem bancfirst bankinter bankunited barclays basf bayer bbva bechtle
    befesa beiersdorf belden berkshire bilfinger biogen blackbaud blackrock blackstone boeing bofa boliden
    borgwarner bouygues brenntag brink bristow broadcom bruker budimex bunzl burberry buzzi cabot caixabank
    calix campari campbell capgemini cargurus carlyle carmax carrefour carter carvana casey caterpillar cbre
    celanese cencora centene centrica certara chemed chemours chevron chipotle chubb ciena cigna cinemark cintas
    cisco citi citigroup cleanspark clorox cognex cognizant cohu coinbase colgate comcast commerzbank
    computacenter concentrix conmed conocophillips convatec copart corecivic corning corpay corteva corvel
    costar costco coty covista crocs crowdstrike cubesmart cummins cytokinetics danaher danone datadog dauch
    davita deere dexcom diageo digi digitalocean diodes disney docusign dolby domino doordash doubleverify
    doximity dropbox duolingo dupont dynatrace easyjet ebay echostar ecolab eiffage elanco elevance emcor enagas
    encavis endesa enel energizer enersys engie enovis entegris entergy envista epiroc eplus equifax equinix
    ericsson esab essent essilorluxottica essity etsy euronext evercore everforth evergy everpure evertec evonik
    evotec exelixis exelon exor expedia experian exxon exxonmobil ezcorp fabrinet facebook factset fastenal
    fedex ferrari ferrovial fincantieri finecobank firstcash firstenergy fiserv five9 flowserve fluidra fluor
    formfactor fortinet fortive fortrea fraport freenet fresenius freshpet fresnillo frontdoor galderma gamestop
    garmin gartner gatx geberit generac generali genpact gentex gentherm gerresheimer gilead givaudan glaukos
    glencore godaddy goldman google graco greenbrier greif grifols haemonetics haleon halliburton halma halozyme
    handelsbanken hasbro healthequity healthstream heineken hellofresh henkel hensoldt hermes hershey hexcel
    hidroelectrica hiscox hochtief holcim honeywell hsbc hubbell hubspot humana hyatt iberdrola ichor idacorp
    idex illumina imcd impinj incyte inditex indivior industrivarden informa ingevity ingredion innospec
    innoviva insperity insulet intel interdigital intertek intuit invesco investec inwit iqvia italgas itron
    jabil jefferies jenoptik jetblue jpmorgan jungheinrich kadant kemper kennametal kering keycorp kinetik kion
    kohl koppers kroger krones kruk kyndryl l3harris labcorp lantheus lanxess lazard legrand leidos lennar lifco
    life360 lilly linde liquidia littelfuse livanova liveramp lloyds lockheed loews logista lonza loreal
    lottomatica lowe lufthansa lululemon lumentum lvmh lyft lyondellbasell macerich macy manpowergroup mapfre
    maplebear marinemax marketaxess marriott marvell marzetti masco mastec masterbrand mastercard materion
    mattel maxlinear mbank mcdonald mckesson mediobanca medlife medpace medtronic mercedes merck meta metallus
    metlife michelin micron microsoft middleby millerknoll moderna modivo moelis moncler mondelez moody moog
    naturgy natwest navient nemetschek neogen nestle netapp netflix netstreit newmont nexi nextpower nike
    nisource nordex nordson northrop novanta novartis nuclearelectrica nucor nutanix nvidia occidental okta
    omnicell omnicom oneok onespaworld openlane oracle organon oshkosh ovintiv paccar palantir paychex paylocity
    paypal pegasystems pentair penumbra pepco pepsi pepsico perrigo petrom pfizer philips phinia photronics
    pinterest pirelli plexus pricesmart primerica progyny prologis prosus protolabs prudential prysmian publicis
    puig pultegroup qiagen qorvo qualcomm qualys quidelortho quinstreet radnet ralliant rambus randstad rayonier
    raytheon reckitt reddit regeneron relx remitly renaissancere renasant renault repligen repsol resmed revvity
    rheinmetall ringcentral robinhood roche romgaz saab sacyr safehold safran saia sainsbury saipem salesforce
    sandisk sandoz sandvik sanmina sanofi santander scansource schlumberger scholastic schrodinger schwab
    scout24 segro sempra semtech servicenow sezzle sharkninja shift4 siemens sika silgan siltronic siriuspoint
    siriusxm sitime skanska skydance skywest snam solaredge solaria solventum sonoco sonos spirax sprinklr
    stabilus standardaero starbucks stellantis stepan stepstone steris stifel stmicroelectronics stonex stroer
    stryker sunrun supermicro supernus swedbank sylvamo symrise synaptics synopsys sysco talanx teamviewer
    technipfmc technoprobe tele2 teleflex telefonica telia tenaris teradata teradyne teraplast terex terna tesco
    tesla textron thales thyssenkrupp timken totalenergies transdigm transelectrica transgaz transmedics
    transocean transunion traton tripadvisor trupanion twilio uber uipath ulta unicaja unicredit unifirst
    unilever unipol unitedhealth uniti unitil unum upbound upwork valvoline ventas veolia veracyte veralto
    vericel verisign verizon versigent vertiv vestis viasat viatris vicor visteon vistra vodafone volkswagen
    volvo vonovia vontier vylor wabtec wafd walmart watsco waystar welltower wendy wesbanco westlake
    weyerhaeuser whirlpool whitbread willscot wingstop winmark xencor xpel xylem zabka zalando zoetis zoominfo
""".split()


def test_the_single_word_stock_names_of_the_snapshot_have_been_reviewed(full):
    now = full.bare_names()
    added, removed = sorted(set(now) - set(BARE_NAMES)), sorted(set(BARE_NAMES) - set(now))
    assert not added and not removed, (
        f"The single-word names changed. New: {added}. Gone: {removed}. A new name links on a capitalised word alone "
        "(no stock word nearby), so look at each one: a common word, a surname or a place (Block, Ford, Delta) belongs "
        "in AMBIGUOUS_NAMES, a word that is mostly an index or a publisher (Nasdaq, Morningstar) in _NEVER_NAMES. Then "
        "update BARE_NAMES in this test.")
    assert len(now) == len(set(now)) == len(BARE_NAMES)


# --------------------------------------------------------------------------- link_symbols and make_linker

def test_make_linker_and_link_symbols_accept_a_linker_or_a_universe(mini):
    universe = load_universe("mini")
    assert isinstance(ni.make_linker(universe), ni.Linker)
    assert ni.link_symbols("Apple and Microsoft rally", universe) == ["AAPL", "MSFT"]
    assert ni.link_symbols("Apple and Microsoft rally", mini) == ["AAPL", "MSFT"]
    assert ni.link_symbols("", mini) == [] and ni.link_symbols(None, mini) == []
    assert ni.link_symbols("Apple and Microsoft rally", []) == []


def test_empty_and_odd_titles(mini):
    for title in ["", "   ", "!!!", "12345", "—", None]:
        assert mini.link(title) == []


# --------------------------------------------------------------------------- enrich

def test_enrich_adds_category_fields_and_links_symbols(mini):
    items = [{"id": "a1", "t": "2026-12-08T14:12:00Z", "title": "Goldman Sachs upgrades Apple to buy",
              "source": "Reuters", "link": "https://example.com/a", "lang": "en"}]
    got = ni.enrich(items, mini)
    assert len(got) == 1 and got[0] is not items[0]
    row = got[0]
    assert row["cat"] == "analyst_upgrade" and row["dir"] == 1 and row["strength"] == 1
    assert all(isinstance(row[k], str) and row[k] for k in ("label_ro", "means_ro", "impact_ro", "action_ro"))
    assert row["symbols"] == ["AAPL"]                       # Goldman is not in the mini universe
    for key, value in items[0].items():                     # the input fields are kept
        assert row[key] == value
    assert "cat" not in items[0] and "symbols" not in items[0]      # the input item is not modified


def test_enrich_links_the_title_first_and_keeps_the_feed_symbols_only_when_the_title_links_nothing(mini):
    # A per-symbol feed (Yahoo) stamps its own symbol on every item, but only about 4 in 10 items are about it.
    items = [{"title": "Apple and Microsoft rally", "symbols": ["NVDA"]},         # the title names other companies
             {"title": "Nvidia beats estimates", "symbols": ["NVDA"]},
             {"title": "Fed raises rates in surprise move", "symbols": ["NVDA"]},   # the title names nobody
             {"title": "AI stocks fall", "symbols": ["AAPL", "MSFT"]}]
    got = ni.enrich(items, mini)
    assert [r["symbols"] for r in got] == [["AAPL", "MSFT"], ["NVDA"], ["NVDA"], ["AAPL", "MSFT"]]
    assert got[2]["symbols"] is not items[2]["symbols"]              # a copy, not the caller's list
    got[2]["symbols"].append("X")
    assert items[2]["symbols"] == ["NVDA"]


def test_enrich_gives_the_linker_the_language_and_the_category():
    linker = ni.make_linker([inst("PIB", "Zzyzx Industrial Bank"), inst("GS", "Goldman Sachs Group, Inc. (The)"),
                             inst("TSLA", "Tesla, Inc.")])
    got = ni.enrich([{"title": "PIB creste in T3", "lang": "ro", "symbols": ["X"]},         # no US tickers in Romanian
                     {"title": "PIB creste in T3", "lang": "en", "symbols": ["X"]},
                     {"title": "Goldman Sachs Tesla price target raised to $500", "symbols": ["Y"]}], linker)
    assert [r["symbols"] for r in got] == [["X"], ["PIB"], ["TSLA"]]
    assert got[2]["cat"] == "price_target_raised"                    # the bank rates the stock: it is not the news


def test_enrich_categorizes_each_title_once(monkeypatch):
    calls = []
    real = ni.categorize
    monkeypatch.setattr(ni, "categorize", lambda title, cats=None: calls.append(title) or real(title, cats))
    titles = ["Goldman Sachs Tesla price target raised to $500", "Nvidia beats estimates", "Fed raises rates"]
    ni.enrich([{"title": t} for t in titles], ni.make_linker([*load_universe("mini"), inst("GS", "Goldman Sachs")]))
    assert calls == titles                                           # the linker is given the category, it never asks


def test_enrich_fills_missing_or_empty_symbols(mini):
    got = ni.enrich([{"title": "Apple and Microsoft rally"}, {"title": "Apple and Microsoft rally", "symbols": []},
                     {"title": "Apple and Microsoft rally", "symbols": None}], mini)
    assert [r["symbols"] for r in got] == [["AAPL", "MSFT"]] * 3


def test_enrich_without_a_category_sets_every_category_field_to_none(mini):
    got = ni.enrich([{"id": "x", "title": "Apple unveils new iPhone at September event"}], mini)[0]
    assert got["symbols"] == ["AAPL"]
    assert all(key in got and got[key] is None for key in ni.CAT_KEYS)
    assert ni.CAT_KEYS == ("cat", "dir", "strength", "label_ro", "means_ro", "impact_ro", "action_ro")


def test_enrich_matches_categorize_and_link_symbols(full):
    for headline, expected in HEADLINES:
        row = ni.enrich([{"title": headline}], full)[0]
        assert row["cat"] == expected
        assert row["symbols"] == full.link(headline)
        info = ni.categorize(headline)
        for key in ni.CAT_KEYS:
            assert row[key] == (info[key] if info else None)


def test_enrich_builds_the_index_once_and_only_when_needed(universe, monkeypatch):
    builds = []

    class CountingLinker(ni.Linker):
        def __init__(self, universe):
            builds.append(1)
            super().__init__(universe)

    monkeypatch.setattr(ni, "Linker", CountingLinker)
    assert ni.enrich([], universe) == [] and builds == []
    # No title and no stamped symbol: nothing to link, nothing to check, no index to build.
    got = ni.enrich([{"id": "x"}, {"title": None, "symbols": []}, {"title": "  "}], None)
    assert [r["symbols"] for r in got] == [[], [], []] and builds == []
    # A stamped symbol is looked up in the index (is it a plain word?), title or not: one index for the batch.
    got = ni.enrich([{"id": "x", "symbols": ["AAPL"]}, {"title": None, "symbols": ["F"]}], universe)
    assert [r["symbols"] for r in got] == [["AAPL"], []] and len(builds) == 1
    builds.clear()
    got = ni.enrich([{"title": "Nvidia beats estimates"}, {"title": "Tesla recalls cars"}, {"title": "no company"}],
                    universe)
    assert [r["symbols"] for r in got] == [["NVDA"], ["TSLA"], []]
    assert len(builds) == 1                                                         # one index for the whole batch
    ready = CountingLinker(universe)                                                # a ready Linker is not rebuilt
    builds.clear()
    got = ni.enrich([{"title": "Nvidia beats estimates"}, {"title": "Tesla recalls cars"}], ready)
    assert [r["symbols"] for r in got] == [["NVDA"], ["TSLA"]] and builds == []


def test_enrich_handles_items_without_a_title(mini):
    got = ni.enrich([{"id": "x"}, {"id": "y", "title": None}], mini)
    assert [r["symbols"] for r in got] == [[], []] and all(r["cat"] is None for r in got)


# --------------------------------------------------------------------------- the symbol of the feed

# A Yahoo per-symbol feed mixes in stories that have nothing to do with its symbol, so its items arrive with
# symbols=[] and feed_symbol="F" (and group="yahoo"). The feed symbol is a witness, not a source: it can confirm a name
# the title has, it can never link anything by itself.

@pytest.mark.parametrize("title,feed", [
    ("Ford to end vehicle production in Germany, take up to $2.2 billion in charges", "F"),
    ("Market Chatter: Ford Hit With Class Action Lawsuits Alleging Concealment of Exhaust Defect", "F"),
    ("Gap puts one of its four chains under " + chr(0x201C) + "comprehensive review" + chr(0x201D), "GAP"),
    ("Visa to open new offices", "V"),
    ("Shell to open new offices", "SHEL.L"),
    ("Delta to add flights from Atlanta", "DAL"),
    ("Abbott to buy a diagnostics maker", "ABT"),
])
def test_a_feed_symbol_confirms_an_ambiguous_name_the_title_has(full, title, feed):
    assert full.link(title) == []                                 # "Ford", "Gap", ... alone are plain words
    assert full.link(title, feed_symbol=feed) == [feed]           # in the feed of that symbol they are the company
    assert full.link(title, feed_symbol=feed.lower()) == [feed]   # symbols are compared trimmed and in upper case
    assert full.link(title, feed_symbol=f"  {feed} ") == [feed]
    assert ni.link_symbols(title, full, feed_symbol=feed) == [feed]
    assert full.link(title, feed_symbol="NVDA") == []             # the feed of another symbol confirms nothing


def test_the_feed_symbol_confirms_names_in_romanian_headlines_too():
    linker = linker_of(("EL.RO", "Electrica S.A."))
    assert linker.link("Electrica a anunțat o schimbare importantă", lang="ro") == []
    assert linker.link("Electrica a anunțat o schimbare importantă", lang="ro", feed_symbol="EL.RO") == ["EL.RO"]


@pytest.mark.parametrize("title,feed,expected", [
    ("Fed raises rates in surprise move", "AAPL", []),                       # no company in the title
    ("What to watch in markets this week", "F", []),
    ("Apple and Microsoft rally", "NVDA", ["AAPL", "MSFT"]),                 # the title decides, not the feed
    ("Ford to end vehicle production in Germany", "TGT", []),                # the name is there, the feed is another
    ("Analysts say NOW is the time to buy", "NOW", []),                      # a stoplisted word is no name
    ("AI stocks fall", "AI", []),
    ("Post recalls cereals sold at Walmart after reports of choking", "POST", ["WMT"]),   # a never-name stays one
    ("", "AAPL", []),
    ("   ", "AAPL", []),
])
def test_a_feed_symbol_never_links_a_symbol_by_itself(full, title, feed, expected):
    assert full.link(title, feed_symbol=feed) == expected
    assert full.link(title) == expected


@pytest.mark.parametrize("title,feed", [
    ("Stocks hit target as Fed cuts", "TGT"),                                # not capitalised
    ("Price Target Raised to $90 by analysts", "TGT"),                       # "price target"
    ("Target Hospitality to buy a rival", "TGT"),                            # a capitalised neighbour
    ("Henry Ford museum reopens", "F"),
    ("Delta Electronics to open a new plant", "DAL"),
    ("Rocket Lab Stock Soars on Neutron Update", "RKT"),
    ("Shares Gap Up After Earnings Beat", "GAP"),                            # "gap up"
    ("States Prepare Lawsuit to Block Paramount's Merger", "XYZ"),           # "to block"
    ("Shell Shocked: Oil Stocks Fall", "SHEL.L"),
    ("Danish Crown to cut jobs", "CCK"),
])
def test_a_feed_symbol_waives_only_the_context_word_not_the_guards(full, title, feed):
    assert full.link(title, feed_symbol=feed) == full.link(title) == []


PRUDENTIAL_PRU_FEED = [        # the feed of PRU (Prudential Financial) carries stories about Prudential
    ("Prudential Stock Tries To Overcome Scandal, Offers A 4.7% Yield", ["PRU.L"], ["PRU"]),
    ("MetLife, Prudential and Aflac Raised Their Dividends. These 3 Insurers Offer Growing Income",
     ["MET", "PRU.L", "AFL"], ["MET", "PRU", "AFL"]),
    ("A Market Crash Before Retirement Could Cost You Your Job and Savings, Prudential Expert Warns",
     ["PRU.L"], ["PRU"]),
]


@pytest.mark.parametrize("title,alone,in_feed", PRUDENTIAL_PRU_FEED)
def test_in_the_feed_of_a_company_a_name_that_its_registered_name_starts_with_is_that_company(full, title, alone,
                                                                                               in_feed):
    assert full.link(title) == alone                                       # alone, "Prudential" is the first listing
    assert full.link(title, feed_symbol="PRU") == in_feed                  # "Prudential Financial" starts with it
    assert full.link(title, feed_symbol="MET") == alone                    # the feed of another company: no change
    item = {"title": title, "symbols": [], "feed_symbol": "PRU", "group": "yahoo", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == in_feed


def test_the_registered_name_rule_in_detail():
    linker = linker_of(("AAA", "Foobar Holdings Inc"), ("BBB", "Foobar Industries Inc"), ("CCC", "Bazqux Corp"))
    assert linker.link("Foobar to buy a rival") == ["AAA"]                  # two listings, the first one wins
    assert linker.link("Foobar to buy a rival", feed_symbol="BBB") == ["AAA"]   # BBB starts with it, the title does not
    assert linker.link("Foobar to buy a rival", feed_symbol="AAA") == ["AAA"]
    assert linker.link("Foobar to buy a rival", feed_symbol="CCC") == ["AAA"]   # "Bazqux" does not start with it
    assert linker.link("Foobar Industries to buy a rival", feed_symbol="AAA") == ["BBB"]   # the longer name is BBB's
    assert linker.link("Foobar to buy Bazqux", feed_symbol="BBB") == ["AAA", "CCC"]
    assert linker.link("Foobar to buy a rival", feed_symbol="ZZZ") == ["AAA"]   # a feed that is not in the universe


def test_in_the_feed_of_goog_alphabet_is_goog(full):
    assert full.link("Alphabet beats estimates") == ["GOOGL"]
    assert full.link("Alphabet beats estimates", feed_symbol="GOOG") == ["GOOG"]


# The feed of a company is no reason to turn every name that its registered name starts with into that company: only
# the other listing of the same name (GOOG), a title that goes on with the next word of its name ("Marriott Vacations")
# and a non-US listing of the feed company (Prudential plc) are. A bracket that confirmed the name settles it.
REDIRECTS_THAT_STAY = [
    # (title, feed, links in that feed)
    ("Coca-Cola (KO) Appoints David Elkins As CFO", "CCEP.L", ["KO"]),
    ("What Siemens Aktiengesellschaft (SIE) Said on Its Q4 Earnings Call", "SHL.DE", ["SIE.DE"]),
    ("How Did Coca-Cola Stock Leave PepsiCo Behind?", "COKE", ["KO", "PEP"]),
    ("FedEx Shrugged Off Rising Fuel Costs", "FDXF", ["FDX"]),
    ("Hotel Stocks Marriott, Hilton, Hyatt Holding Up", "VAC", ["MAR", "HLT", "H"]),
    ("Hotel Stocks Marriott, Hilton, Hyatt Holding Up In Tough Stock Market", "VAC", ["MAR", "HLT", "H"]),
    ("Siemens AG (SIEGY) (Q4 2026) Earnings Call Highlights: Record Orders", "SHL.DE", ["SIE.DE"]),
    ("Fresenius: Q3 Earnings Snapshot", "FME.DE", ["FRE.DE"]),
    ("What Is Coca-Cola (KO) Signaling By Lifting Voting Rights Above 18%?", "CCEP.L", ["KO"]),
    ("Merck KGaA (XTRA:MRK), Why Is It Back In The Spotlight?", "MRK.DE", ["MRK.DE"]),
    ("Broker Revenue Forecasts For Prudential plc (LON:PRU)", "PRU", ["PRU.L"]),        # the bracket says plc
]
REDIRECTS_THAT_HAPPEN = [
    ("Marriott Vacations Surges 89% YTD: Is the Rally Still Worth Chasing?", "VAC", ["VAC"]),       # next word
    ("S&P lifts Marriott Vacations credit rating to " + RSQ + "BB-" + RSQ + " with a stable outlook", "VAC", ["VAC"]),
    ("Marriott Vacations (NYSE:VAC) misses Q3 2026 revenue estimates", "VAC", ["VAC"]),
    ("Apple Hospitality: 3 Key Takeaways for Long-Term Investors", "APLE", ["APLE"]),
    ("Blackstone Mortgage: Q3 Earnings Snapshot", "BXMT", ["BXMT"]),
    ("Reasons to Retain Fresenius Medical Stock in Your Portfolio for Now", "FME.DE", ["FME.DE"]),
    ("Prudential Stock Tries To Overcome Scandal, Offers A 4.7% Yield", "PRU", ["PRU"]),         # a non-US listing
    ("Digi Stock In Focus As It Launches New 5G Extender", "DGII", ["DGII"]),
    ("Alphabet beats estimates", "GOOG", ["GOOG"]),                                              # the same name
]


@pytest.mark.parametrize("title,feed,expected", REDIRECTS_THAT_STAY + REDIRECTS_THAT_HAPPEN)
def test_a_feed_redirects_a_name_only_when_it_is_the_feed_company(full, title, feed, expected):
    assert full.link(title, feed_symbol=feed) == expected
    item = {"title": title, "symbols": [], "feed_symbol": feed, "group": "yahoo", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == expected


def test_a_feed_symbol_redirects_a_name_in_three_cases_only():
    linker = ni.make_linker([
        inst("AAA", "Foobar Holdings Inc"), inst("BBB", "Foobar Industries Worldwide Inc"),    # "Foobar" starts BBB
        inst("DDD", "Quxcorp Class A"), inst("EEE", "Quxcorp Class C"),                        # one name, two listings
        inst("ZRB", "Zorbland Financial Inc"), inst("ZOR.PA", "Zorbland SA", "stock_eu", "PAR"),
        inst("ZZZ.PA", "Zorbland Insurance International SA", "stock_eu", "PAR")])
    # (a) the two registered names are the same: the other share class
    assert linker.link("Quxcorp beats estimates") == ["DDD"]
    assert linker.link("Quxcorp beats estimates", feed_symbol="EEE") == ["EEE"]
    # (b) the title goes on with the next word of the feed company's name
    assert linker.link("Foobar Industries to buy a rival", feed_symbol="BBB") == ["BBB"]
    assert linker.link("Foobar to buy a rival", feed_symbol="BBB") == ["AAA"]
    assert linker.link("Foobar Holdings to buy a rival", feed_symbol="BBB") == ["AAA"]       # another next word
    assert linker.link("Foobar Worldwide to buy a rival", feed_symbol="BBB") == ["AAA"]      # a later word of its name
    assert linker.link("Zorbland Insurance shares fall", feed_symbol="ZZZ.PA") == ["ZZZ.PA"]
    assert linker.link("Zorbland shares fall", feed_symbol="ZZZ.PA") == ["ZOR.PA"]
    # (c) a listing outside the US, in the feed of a US company that its name starts
    assert linker.link("Zorbland shares fall") == ["ZOR.PA"]
    assert linker.link("Zorbland shares fall", feed_symbol="ZRB") == ["ZRB"]
    assert linker.link("Foobar to buy a rival", feed_symbol="ZRB") == ["AAA"]                # not its name
    # a bracket that confirms the name always wins over the feed
    assert linker.link("Zorbland (ZOR) shares fall", feed_symbol="ZRB") == ["ZOR.PA"]
    assert linker.link("Zorbland (ENXTPA:ZOR) shares fall", feed_symbol="ZRB") == ["ZOR.PA"]
    assert linker.link("Zorbland (ZRB) shares fall", feed_symbol="ZRB") == ["ZRB"]
    assert linker.link("Quxcorp (DDD) beats estimates", feed_symbol="EEE") == ["DDD"]


def test_a_feed_symbol_does_not_stand_in_for_the_apostrophe_s_of_a_possessive_name():
    linker = linker_of(("DVS", "Dave's Inc."))                    # a plain word that is the company only as "Dave's"
    assert linker.link("Dave to open new restaurants", feed_symbol="DVS") == []
    assert linker.link("Dave's to open new restaurants") == []     # still ambiguous: no context word
    assert linker.link("Dave's to open new restaurants", feed_symbol="DVS") == ["DVS"]


@pytest.mark.parametrize("odd", [None, "", "   ", 5, 2.5, ["F"], ("F",), b"F", {"F"}, object()])
def test_an_odd_feed_symbol_confirms_nothing_and_breaks_nothing(full, odd):
    assert full.link("Ford to end vehicle production in Germany", feed_symbol=odd) == []
    assert full.link("Apple and Microsoft rally", feed_symbol=odd) == ["AAPL", "MSFT"]


def test_enrich_uses_the_feed_symbol_only_to_confirm_a_name_of_the_title(full):
    yahoo = {"symbols": [], "group": "yahoo", "lang": "en"}
    items = [{**yahoo, "title": "Ford to end vehicle production in Germany", "feed_symbol": "F"},    # confirmed
             {**yahoo, "title": "Ford to end vehicle production in Germany", "feed_symbol": "TGT"},  # another feed
             {**yahoo, "title": "Fed raises rates in surprise move", "feed_symbol": "AAPL"},         # no name there
             {**yahoo, "title": "Apple and Microsoft rally", "feed_symbol": "NVDA"},                 # the title decides
             {**yahoo, "title": "Target Hospitality to buy a rival", "feed_symbol": "TGT"},          # the guards stay
             {**yahoo, "title": None, "feed_symbol": "F"}, {**yahoo, "feed_symbol": "F"}]             # no title at all
    got = ni.enrich(items, full)
    assert [r["symbols"] for r in got] == [["F"], [], [], ["AAPL", "MSFT"], [], [], []]
    assert [r.get("feed_symbol") for r in got] == [i["feed_symbol"] for i in items]    # copied, not consumed
    assert all(r["group"] == "yahoo" and r["lang"] == "en" for r in got)
    assert [i["symbols"] for i in items] == [[]] * 7                                  # the input is not modified


def test_enrich_keeps_a_stamped_symbol_only_when_the_title_links_nothing_and_it_is_no_plain_word(full):
    held = {"group": "held", "lang": "en"}
    nothing = "Fed raises rates in surprise move"                            # a title that names no company
    got = ni.enrich([{**held, "title": nothing, "symbols": ["AAPL"]},            # a distinctive name: kept
                     {**held, "title": nothing, "symbols": ["JPM"]},
                     {**held, "title": nothing, "symbols": ["F"]},               # "Ford", "Target", ...: plain words
                     {**held, "title": nothing, "symbols": ["TGT"]},
                     {**held, "title": nothing, "symbols": ["BTC-USD"]},         # no name in the universe: kept
                     {**held, "title": "Apple and Microsoft rally", "symbols": ["NVDA"]},     # the title decides
                     {**held, "title": None, "symbols": ["F"]},                  # no title: nothing confirms it
                     {**held, "title": None, "symbols": ["AAPL"]}], full)
    assert [r["symbols"] for r in got] == [["AAPL"], ["JPM"], [], [], ["BTC-USD"], ["AAPL", "MSFT"], [], ["AAPL"]]
    assert [r["group"] for r in got] == ["held"] * 8


def test_a_held_item_with_one_stamped_symbol_confirms_the_name_like_a_feed_symbol(full):
    held = {"group": "held", "lang": "en"}
    got = ni.enrich([
        {**held, "title": "Ford, General Motors, Stellantis stocks fall for week ending Dec. 4", "symbols": ["F"]},
        {**held, "title": "Visa, Amazon, Lockheed Martin And More: CNBC" + RSQ + "s " + LSQ + "Final Trades" + RSQ
         + " - Amazon.com (NASDAQ:AMZN)", "symbols": ["V"]},
        {**held, "title": "Ford to end vehicle production in Germany", "symbols": ["F"]},
        {**held, "title": "Ford to end vehicle production in Germany", "symbols": ["TGT"]},          # another symbol
        {**held, "title": "Ford to end vehicle production in Germany", "symbols": ["F", "TGT"]},     # which one? none
        {**held, "title": "Ford to end vehicle production in Germany", "symbols": ["TGT"], "feed_symbol": "F"},
        {**held, "title": "Ford to end vehicle production in Germany", "symbols": ["F"], "feed_symbol": 5},   # junk
    ], full)
    assert [r["symbols"] for r in got] == [["F", "GM", "STLAP.PA"], ["V", "AMZN", "LMT"], ["F"], [], [], ["F"], ["F"]]


HELD_TGT_TEMPLATE = [                       # held TGT: Google answers "Target Corporation stock" with this template
    "Aris Mining Corporation Stock 12" + NBH + "Month Price Target Cut to $29.74, Implies 101% Upside",
    "Roblox Corporation Stock 12" + NBH + "Month Price Target Raised to $52.13, Implies 13% Downside",
    "Telus Corporation Stock 12" + NBH + "Month Price Target Raised to $10.29, Implies 3% Upside",
    "KT Corporation Stock 12" + NBH + "Month Price Target Raised to $26.16, Implies 58% Upside",
    "Weibo Corporation Stock 12" + NBH + "Month Price Target Cut to $6.69, Implies 31% Upside",
    "Franco-Nevada Corporation Stock 12" + NBH + "Month Price Target Cut to $288.02, Implies 22% Upside",
    "Federal Home Loan Mortgage Corporation - Preferred Stock Price Target Decreased by 52.81% to $11.04",
]


@pytest.mark.parametrize("title", HELD_TGT_TEMPLATE)
def test_a_held_item_that_only_shares_the_words_target_and_corporation_links_nothing(full, title):
    item = {"title": title, "symbols": ["TGT"], "group": "held", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == []


@pytest.mark.parametrize("title", [
    "Target Corporation Stock 12" + NBH + "Month Price Target Raised to $174.43, Implies 1% Upside",
    "Target Corporation (TGT) Stock Forecasts",
    "How Is Target" + RSQ + "s Stock Performance Compared to Other Retail Stocks?",
    "Target downgraded by Roth Capital with a new price target",
    "Here is What to Know Beyond Why Target Corporation (TGT) is a Trending Stock",
])
def test_a_held_item_that_is_about_the_company_keeps_its_symbol(full, title):
    item = {"title": title, "symbols": ["TGT"], "group": "held", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == ["TGT"]


def test_has_plain_name_tells_the_symbols_whose_name_is_a_common_word(full):
    assert all(full.has_plain_name(s) for s in ("TGT", "F", "V", "XYZ", "GAP", "DAL", "SHEL.L", "CELH", "RKT"))
    assert not any(full.has_plain_name(s) for s in ("AAPL", "NVDA", "JPM", "MSFT", "BTC-USD", "^GSPC", "GC=F", "ZZZZ"))
    assert not full.has_plain_name("POST")      # a never-name: the title cannot link it, so the stamp is what is left


def test_a_listing_that_shares_a_plain_word_name_is_a_plain_word_too():
    linker = linker_of(("TGT", "Target Corporation"), ("TGT.XX", "Target Corp"))       # one name, two listings
    assert linker.has_plain_name("TGT") and linker.has_plain_name("TGT.XX")
    assert not linker.has_plain_name("ZZZ")


def test_the_stamped_fallback_does_not_depend_on_the_order_of_the_items(universe):
    first = [{"title": None, "symbols": ["F"]}, {"title": "Fed raises rates", "symbols": []}]
    assert [r["symbols"] for r in ni.enrich(first, universe)] == [[], []]
    assert [r["symbols"] for r in ni.enrich(first[::-1], universe)] == [[], []]


@pytest.mark.parametrize("title", ["Fed raises rates in surprise move", "", None])
def test_a_yahoo_item_never_gets_the_feed_symbol_as_a_link_even_for_a_plain_word(full, title):
    item = {"title": title, "symbols": [], "feed_symbol": "F", "group": "yahoo", "lang": "en"}
    assert ni.enrich([item], full)[0]["symbols"] == []


def test_enrich_combines_a_stamped_symbol_and_a_feed_symbol_of_a_merged_item(full):
    # merge() unites the copies of a story seen in two groups: symbols from the held copy, feed_symbol from Yahoo.
    item = {"title": "Ford to end vehicle production in Germany", "symbols": ["F"], "feed_symbol": "F", "group": "held"}
    assert ni.enrich([item], full)[0]["symbols"] == ["F"]
    item = {"title": "Ford and GM clash on trade policy", "symbols": ["F"], "feed_symbol": "F", "group": "held"}
    assert ni.enrich([item], full)[0]["symbols"] == ["F", "GM"]      # "Ford" confirmed by the feed, "GM" a ticker


@pytest.mark.parametrize("extra", [
    {}, {"symbols": None}, {"symbols": []}, {"symbols": ()}, {"symbols": [None, 5, ""]},
    {"feed_symbol": None}, {"feed_symbol": ""}, {"feed_symbol": 5}, {"feed_symbol": ["F"]},
    {"group": None}, {"group": "unknown"}, {"group": "general", "symbols": [], "feed_symbol": None},
])
def test_enrich_copes_with_missing_empty_or_odd_symbols_feed_symbol_and_group(mini, extra):
    got = ni.enrich([{"title": "Apple and Microsoft rally", **extra}, {"title": "Fed raises rates", **extra},
                     {**extra}, {"title": None, **extra}], mini)
    assert [r["symbols"] for r in got] == [["AAPL", "MSFT"], [], [], []]
    for row in got:                                                    # the other fields are copied as they were
        assert all(row[key] == value for key, value in extra.items() if key != "symbols")


@pytest.mark.parametrize("stamped,expected", [
    ("AAPL", ["AAPL"]),                                    # a bare string is one symbol, not a list of letters
    (["AAPL", "AAPL", None, 5, "", "MSFT"], ["AAPL", "MSFT"]),
    (("AAPL",), ["AAPL"]), (5, []), ({"AAPL": 1}, []), (None, []), ([], []), ("", []),
])
def test_enrich_reads_the_stamped_symbols_defensively(mini, stamped, expected):
    got = ni.enrich([{"title": "Fed raises rates", "symbols": stamped}], mini)[0]["symbols"]
    assert got == expected and isinstance(got, list)


# --------------------------------------------------------------------------- speed

def test_linking_200_headlines_is_fast(full):
    titles = [h for h, _ in HEADLINES]
    titles = (titles * 2)[:200]
    assert len(titles) == 200
    best = min(_time(lambda: [full.link(t) for t in titles]) for _ in range(5))
    assert best < 0.25, f"200 headlines took {best * 1000:.0f} ms (the budget is 50 ms; the limit here is 5x for slow CI)"


def test_building_the_index_for_the_full_universe_is_fast(universe):
    assert min(_time(lambda: ni.make_linker(universe)) for _ in range(3)) < 1.0


def test_categorizing_200_headlines_is_fast():
    titles = [h for h, _ in HEADLINES + FIXED_HEADLINES + RO_HEADLINES] + [r["title"] for r in REVIEWED]
    titles = titles[:200]
    assert len(titles) == 200
    ni.load_categories()
    best = min(_time(lambda: [ni.categorize(t) for t in titles]) for _ in range(3))
    assert best < 1.0, f"200 headlines took {best * 1000:.0f} ms (about 120 ms on a laptop)"


# Titles of the maximum length (_MAX_TITLE_CHARS) made of the words that the patterns look for, repeated: the shape that
# makes a regex backtrack. On a laptop the slowest takes about 20 ms ("CFO CFO ...", an old pattern; the patterns of the
# review fixes take at most 4 ms each), all 222 together about 1.4 s.
ADVERSARIAL_WORDS = (
    "drops probe lawsuit against case dismissed closed inflation cools jumps rises payrolls unemployment falls "
    "upgraded downgraded resigns as fires CEO CFO evp sells shares stock to buy bought merger talks collapse deal off "
    "eps beats misses estimates set to report beat? scrutiny regulators to pay $415 million fine settle canceled share "
    "sale rating cut now raising payout dividend guidance upgrade bitcoin rejected by SEC takeover bid for Cut Its "
    "Target BNR dobânda a menținut inflația a crescut dividendul pierdere netă profitul a scăzut as after , ; 1,000 "
    "$4.5 3.8% U.S.").split()


def _adversarial_titles() -> list[str]:
    words = ADVERSARIAL_WORDS
    titles = [f"{w} " * 500 for w in words]
    titles += [f"{a} {b} " * 250 for a, b in zip(words, words[1:] + words[:1])]
    titles += [" ".join(words[(i * 7 + j * 3) % len(words)] for j in range(250)) for i in range(40)]
    return [t[:ni._MAX_TITLE_CHARS] for t in titles]


def test_no_pattern_crawls_on_long_adversarial_titles():
    titles = _adversarial_titles()
    assert len(titles) >= 200 and all(len(t) == ni._MAX_TITLE_CHARS for t in titles)
    ni.load_categories()
    slowest = sorted(titles, key=lambda t: _time(lambda: ni.categorize(t)))[-5:]
    worst = max(min(_time(lambda: ni.categorize(t)) for _ in range(3)) for t in slowest)
    assert worst < 0.15, f"the slowest title took {worst * 1000:.0f} ms (about 20 ms on a laptop)"


def _time(fn) -> float:
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start
