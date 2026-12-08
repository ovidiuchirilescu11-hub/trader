"""News headline categoriser and symbol linker (rule-based, offline, no network).

* ``categorize`` returns the first category of ``knowledge/news_categories.json`` (file order) whose regex matches a
  headline, with its Romanian explanation.
* ``make_linker`` builds, once per run, an index of the instrument universe; ``link_symbols`` / ``Linker.link`` use
  it to find the instruments a headline is about (at most three, in order of appearance).
* ``enrich`` copies news items and adds the category fields and the linked symbols. The symbols come from the title;
  the symbol of a per-symbol feed (``feed_symbol``), or the one symbol stamped on a held item, only confirms a name
  the title has. A stamped symbol is kept when the title links nothing, unless its company has a plain-word name.

Linking: a ticker is an all-capital 2-5 letter word that is a US symbol of the universe (minus STOPLIST and the base
symbols of the universe's crypto coins); a company is its registered name without legal forms, plus a few ALIASES
("Google"), matched on whole words. Names that are also plain words ("Target", "Block", "Ford") need a STOCK_CONTEXT
word nearby. Guards keep the wrong entity out: a word before or after the name that makes it a verb or something else
("to Block", "Gap Up", "Shell Shocked", "Rocket Lab"), a capitalised neighbour in sentence-case headlines ("Henry
Ford", "Delta Electronics"), another ticker in brackets ("Graham (GHM)"; behind the code of a foreign exchange, as in
"Tesco (LSE:TSCO)", it is a foreign ticker and confirms the name instead, and links its listing: "SAP (XTRA:SAP)" is
SAP.DE), tickers that belong to a model name or a compound ("RTX 5090"), and banks and rating agencies named as the
one who acts ("Goldman upgrades Apple" is about Apple, "Goldman expects the Fed to cut rates" about the Fed, "Citi Just
Cut Its Nvidia Target" about Nvidia; "JPMorgan cuts 1,000 jobs" is about JPM). The word lists were grown by running
about 3,800 real headlines through the linker and checked on 398 headlines labelled by hand.
After a universe refresh, look at the new single-word stock names (a test lists them) and add the ones that are
common words to AMBIGUOUS_NAMES.

Known limits: the guards read words, not meaning. In a Title Case headline a capitalised neighbour proves nothing
("Rogers Communications" links Rogers Corporation, ROG); a bank named by a verb that is not on the list is still linked
("Bank of America Spots ..."); a company that is not in the universe can be taken for a similar name that is ("Compass
Inc." gives Compass Group); a US ticker that is also the name of a foreign company (UCB) is matched. Crypto, forex and
commodity names are not linked, and non-US acronyms (BMW, SAP, UBS) only through a foreign bracket ("BMW (XTRA:BMW)").
"""
from __future__ import annotations

import functools
import json
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

_KB_FILE = Path(__file__).resolve().parent / "knowledge" / "news_categories.json"

# Output key <- knowledge-base key. `scope` stays in the knowledge base: nothing downstream reads it.
CAT_KEYS = ("cat", "dir", "strength", "label_ro", "means_ro", "impact_ro", "action_ro")


# ------------------------------------------------------------------------------------------ categories

@functools.lru_cache(maxsize=1)
def _categories() -> tuple[dict, ...]:
    raw = json.loads(_KB_FILE.read_text(encoding="utf-8"))
    return tuple({**c, "match": [re.compile(p, re.IGNORECASE) for p in c["match"]]} for c in raw)


@functools.lru_cache(maxsize=1)
def _macro_categories() -> frozenset[str]:
    """The keys of the knowledge-base categories whose scope is "macro" (rates, inflation, jobs, tariffs, ...)."""
    return frozenset(c["key"] for c in _categories() if c.get("scope") == "macro")


def load_categories() -> list[dict]:
    """The knowledge-base categories in file order, with every ``match`` regex compiled (case-insensitive).
    Read once per process; the dicts are shared, so treat them as read-only."""
    return list(_categories())


# Code points, because the look-alike letters cannot be told apart by eye. Feeds (ZF.ro) write the Romanian
# s and t with a cedilla (U+015E/F, U+0162/3); the knowledge base uses the comma-below forms (U+0218/9, U+021A/B).
# Curly apostrophes would otherwise defeat patterns such as "moody'?s".
_TITLE_FIX = str.maketrans({0x2018: "'", 0x2019: "'", 0x201B: "'",
                            0x15E: 0x218, 0x15F: 0x219, 0x162: 0x21A, 0x163: 0x21B})
_MAX_TITLE_CHARS = 500         # a real headline is far shorter; the cap keeps the regexes from crawling on junk


def _clean_title(title) -> str:
    """The title cut to _MAX_TITLE_CHARS (first, so junk costs nothing), then with curly apostrophes and cedilla
    letters replaced and every run of whitespace (a line break would stop a regex dot) made one space. Anything
    that is not a string is an empty title."""
    if not isinstance(title, str):
        return ""
    return " ".join(title[:_MAX_TITLE_CHARS].translate(_TITLE_FIX).split())


def _hit(pattern, text: str) -> bool:
    return bool(pattern.search(text) if hasattr(pattern, "search") else re.search(pattern, text, re.IGNORECASE))


def categorize(title: str, cats: list[dict] | None = None) -> dict | None:
    """First category (file order) with a regex matching ``title``, as
    ``{cat, dir, strength, label_ro, means_ro, impact_ro, action_ro}``; None when nothing matches.
    ``cats`` replaces the knowledge base (entries shaped like its rows; ``match`` may hold plain strings)."""
    text = _clean_title(title)
    if not text:
        return None
    for c in _categories() if cats is None else cats:
        if any(_hit(p, text) for p in c["match"]):
            return {"cat": c["key"], "dir": c["direction"], "strength": c["strength"], "label_ro": c["label_ro"],
                    "means_ro": c["means_ro"], "impact_ro": c["impact_ro"], "action_ro": c["action_ro"]}
    return None


# ------------------------------------------------------------------------------------------ symbol linking

MAX_SYMBOLS = 3             # symbols returned per headline, in order of first appearance
MIN_NAME_LEN = 4            # shortest company name (normalised, in characters) matched by name
CONTEXT_WINDOW = 3          # words on each side of an ambiguous name that are searched for a context word

# A word near an ambiguous name that shows the company is meant ("Target shares", "CEO of Block", "Block Inc").
# Line 1 is the required list. Line 2 are inflected forms of it ("Shell profits", "Nike downgraded") and the CFO.
# Line 3 are event words that only a company has: in 3,800 real headlines 115 of the 136 that name Ford read "Ford
# recalls ..." and carried none of the required words. Line 4 are the riskier ones ("Lawsuit to Block Paramount's
# Merger"); they count because the guards below (_NOT_AFTER, _NOT_BEFORE, the neighbour rule) exist. Line 5 are the
# Romanian words of ZF.ro, written without diacritics because the headline words are folded: acțiuni, acțiunile,
# dividende, profitul, venituri, rezultate.
STOCK_CONTEXT = frozenset((
    "shares stock stocks inc corp earnings results sales revenue profit ceo guidance upgrade downgrade "
    "profits revenues upgrades upgraded downgrades downgraded cfo cfos "
    "recall recalls recalled recalling buyback dividend dividends "
    "layoffs lawsuit lawsuits probe probes antitrust bankruptcy "
    "actiuni actiunile dividende profitul venituri rezultate").split())

# Words that, right before an ambiguous name, make it a plain word: "Price Target Raised" is not Target Corporation,
# "to Block" is a verb, "da Vinci" is not Vinci SA.
_NOT_AFTER = {
    "target": frozenset("price consensus median mean average analyst analysts month months".split()),
    "block": frozenset("to would will could can cannot should must may might seek seeks sought move moves moved "
                       "vote votes voted".split()),
    "vinci": frozenset({"da"}),
}
# Words that, right after a name, make it a plain word or another entity: "Shares Gap Up", "Shell Shocked",
# "Oracle of Omaha", "Chevron doctrine", "Amazon rainforest", the crypto lender "Celsius Network", "Rocket Lab",
# "Delta variant", "Visa rules", "Palo Alto-based", "J&J Snacks" (J&J Snack Foods is JJSF, not Johnson & Johnson).
_NOT_BEFORE = {
    "gap": frozenset("up down higher lower fill fills filled between widens narrows".split()),
    "shell": frozenset("shocked shock game company companies".split()),
    "oracle": frozenset({"of"}),
    "chevron": frozenset({"doctrine", "deference"}),
    "amazon": frozenset("rainforest rainforests river basin forest jungle".split()),
    "celsius": frozenset("network bankruptcy estate lender creditors founder".split()),
    "rocket": frozenset({"lab", "labs"}),
    "delta": frozenset({"variant", "wave"}),
    "visa": frozenset("rules applications applicants holders program policy ban restrictions fees waiver".split()),
    "palo alto": frozenset({"based", "california"}),
    "j and j": frozenset({"snack", "snacks"}),
}

# Upper-case words that are US tickers in the universe but, in a headline, are acronyms, English words or the
# name of a publisher: "AI stocks fall", "CEO steps down", "ICE raids", "RSI is oversold", UE (the Romanian "EU"),
# "... - CBT News". Case-sensitive, so the company "Apple" is never confused with a ticker. Grown by running real
# headlines through the linker. (Crypto base symbols such as FLR or STX are added per universe, see Linker.)
STOPLIST = frozenset("""
    A I AI CEO CFO US USA UK EU FED ETF IPO GDP CPI PPI PMI SEC FDA NYSE IT ON ALL NOW ARE CAN BIG HAS FOR ONE NEW
    OUT KEY LOW RUN SEE WAY BEST REAL OPEN FAST LOVE EV AM PM Q1 Q2 Q3 Q4
    PCE NFP ISM ADP ECB BOE BOJ RBA RBNZ SNB BNR FOMC OPEC OECD IMF WTO NATO DOJ FTC IRS FBI CIA DEA ICE CMS ACA DEI
    CFR NYT MTG AFL CB RBC EPS ARR BMI BTU CME CRM DOC FCF FICO LPG LTC MAR MET MSCI PSA RPM RSI THC OLED APA SSD USB
    NOV ECG ACT VC PR HR IP IR AR USD EUR GBP JPY CHF CAD AUD NZD CNY RON BTC ETH XRP SOL ADA DOT SUI SEI NEO AMP SNX
    DASH BYD HP BA BC BE CE CI DD DE DG ED EL ES MA MD MO MP MS NE SF SO ST UA WY UE MFP CNS CBT CCI PPC FOX FOXA
    AA AGO AIR ALLY AN APP BOOT BOX CAKE CALM CAR CASH CHEF COKE COP EAT EXPO EYE FIVE FIZZ FLEX FORM FOUR FUN GO
    GOLF HOPE JAZZ JOE LEA MAN PLUS POOL POST ROCK SAFE SCI SKY STEP TILE TOST TRIP UNIT WELL WWW YELP YOU
    DOW BIO MTN PEG COO FANG ADC THE AND NOT BUT WHY HOW WHO LIVE TOP HOT BUY SELL HOLD NEWS WATCH ALERT
    """.split())

# Normalised names (lower-case words, legal forms removed) that are also common English words, surnames or places.
# They are linked only when a STOCK_CONTEXT word stands within CONTEXT_WINDOW words and the name is capitalised:
# "Target shares jump" is Target Corporation, "Stocks hit target as Fed cuts" is not. A 3-letter entry ("gap") is
# exempt from MIN_NAME_LEN for the same reason. A snapshot test lists every single-word name that is NOT here: after
# a universe refresh it fails until the new names have been looked at.
AMBIGUOUS_NAMES = frozenset("""
    target block snap gap match shell visa ford
    aberdeen abbott acuity admiral alamo ashland ball banner bill booking brady brunswick buckle cactus
    carlisle carnival cava celsius chewy coherent compass continental cooper crane crown dana dave
    deluxe delta diploma donaldson dover eaton electrica enact ensign equitable everest evolution exponent
    flex gates graham griffon harmonic hartford hawkins hayward hella hera hexagon hilltop hilton indra integer
    interface karman kingfisher kirby knowles lear leonardo lindsay mara matson maximus mccormick mosaic newmarket
    noble orange palomar parsons pearson polaris pool porsche progressive prog puma radian rational reliance rocket
    rogers rollins ryder sabre smiths southwest spire stride tapestry tennant tidewater toast toro travelers
    trex trimble trustmark vertex vinci waters weir williams woodward workday yelp yeti
    """.split()) | {"s and p global", "new york times", "london stock exchange", "life time", "state street"}

# Names so common as plain words (or as the name of an index or a news source) that even a nearby "shares" does not
# make them a company: "Next week earnings", "Fox News stocks", "Nasdaq stocks fall", "... - Morningstar" (the
# source of a Google News item), "Sage Therapeutics" for Sage Group, "Mutual Federal Bancorp" for The Bancorp.
# Linked only through ALIASES.
_NEVER_NAMES = frozenset(
    "nasdaq msci news next people city post universal southern employers investor partners morningstar bancorp "
    "sage".split())

# Words that say nothing about a company on their own; a name made only of them ("National Bank", "First Bancorp",
# "Life Time") is treated as ambiguous.
_GENERIC_WORDS = frozenset(
    "national first american united independent preferred associated valley community federal general international "
    "global universal bank bancorp bancshares bankshares financial capital trust realty properties property energy "
    "resources industries technologies technology systems system services solutions partners healthcare health "
    "life time and of".split())

# Short names used in headlines that the registered name does not give (alias -> Yahoo symbol; ignored when the
# symbol is not in the universe). At least MIN_NAME_LEN characters; names that are common words are also listed in
# AMBIGUOUS_NAMES. Registered names such as "Johnson & Johnson" or "Coca-Cola Company (The)" need no entry here.
ALIASES = {
    "google": "GOOGL", "facebook": "META", "meta": "META",
    "abbott": "ABT", "chipotle": "CMG", "colgate": "CL", "disney": "DIS", "elevance": "ELV", "eli lilly": "LLY",
    "exxon": "XOM", "exxon mobil": "XOM", "general electric": "GE", "gilead": "GILD", "hilton": "HLT",
    "honeywell": "HON", "hp inc": "HPQ", "hewlett packard": "HPQ", "j and j": "JNJ", "lockheed": "LMT",
    "lululemon": "LULU",
    "marriott": "MAR", "marvell": "MRVL", "micron": "MU", "mondelez": "MDLZ", "northrop": "NOC", "occidental": "OXY",
    "p and g": "PG", "palantir": "PLTR", "pepsi": "PEP", "philip morris": "PM", "raytheon": "RTX",
    "regeneron": "REGN", "robinhood": "HOOD",
    "super micro": "SMCI", "t mobile": "TMUS", "vertex": "VRTX",
    "news corp": "NWSA", "southern company": "SO", "morningstar inc": "MORN", "sage group": "SGE.L",
    "jpmorgan": "JPM", "jp morgan": "JPM", "goldman": "GS", "citi": "C", "bofa": "BAC", "berkshire": "BRK-B",
    "amex": "AXP", "schwab": "SCHW",
    "ford": "F", "delta": "DAL", "southwest": "LUV",
    "novartis": "NOVN.SW", "petrom": "SNP.RO", "mercedes": "MBG.DE", "lloyds": "LLOY.L", "h and m": "HM-B.ST",
    "merck kgaa": "MRK.DE", "palo alto": "PANW", "ulta": "ULTA", "swiss re": "SREN.SW", "m and s": "MKS.L",
    "academy sports": "ASO", "allegiant air": "ALGT", "digi": "DIGI.RO", "aquila": "AQ.RO",
}
# Upper-case acronyms of companies outside the US ticker list that headlines use as their name (BRD, the Romanian
# bank). Matched like a ticker, but also in Romanian headlines, and not in English ones (there BRD is a cattle disease).
ACRONYMS = {"BRD": "BRD.RO"}

# Banks and rating agencies that headlines name as the ACTOR: "Goldman upgrades Apple", "Apple cut by Morgan
# Stanley", "Moody's places Boeing on review", "..., says Goldman Sachs", "Goldman expects the Fed to cut rates".
# Their symbol is dropped when the headline is about someone else: the bank is followed by an analyst verb, preceded by
# by/at/from (or by "says" after a comma or a colon), followed by a "says" that closes the headline, or the category
# is an analyst, price-target or rating one and another company is linked, or a macro one and the title has a view
# verb. "JPMorgan cuts 1,000 jobs" is the bank's own news and stays.
BROKERS = frozenset(
    "GS MS JPM BAC C WFC JEF EVR SF RJF PIPR SNEX BARC.L HSBA.L DBK.DE UBSG.SW BNP.PA MCO SPGI".split())
AGENCIES = frozenset({"MCO", "SPGI"})
_BROKER_VERBS = frozenset(
    "upgrade upgrades upgraded downgrade downgrades downgraded initiate initiates initiated maintain maintains "
    "maintained reiterate reiterates reiterated reaffirm reaffirms reaffirmed sees".split())
_AGENCY_VERBS = frozenset("cuts lowers raises lifts affirms places puts assigns withdraws revises keeps".split())
_BROKER_BEFORE = frozenset("by at from".split())
_SAYS = frozenset({"says", "said"})
# A bank that says one of these in a headline of a macro category is giving its view ("Goldman Sachs now expects the
# Fed to cut rates in March"): the news is the Fed, not the bank.
_VIEW_VERBS = frozenset(
    "says said see sees expects warns predicts forecasts flags thinks calls estimates projects".split())
# A bank that moves a price target is the analyst, not what the headline is about, when the headline names another
# company: "Citi Just Cut Its Nvidia Target to $190". The bank is followed by the verb (after an optional "just"), the
# title says "target", and the category is not needed.
_TARGET_VERBS = frozenset(
    "cut cuts raised raises lifted lifts lowered lowers trimmed trims reset resets boosted boosts hiked hikes".split())
_TARGET_WORDS = frozenset({"target", "targets"})
_ACTION_CATEGORIES = ("analyst_", "price_target_", "rating_")
_CLOSING = ".,;:!?\"')\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
_SOURCE_SEPARATORS = "-|\N{EN DASH}\N{EM DASH}"           # " - Publisher" at the end of a title

# The first word of a headline is capitalised whatever it is; these (function words, question words, headline
# openers) do not make the next word part of a longer name.
_OPENERS = frozenset("""
    a an the this that these those it its is are was were be been am do does did has have had will would can could
    should may might must shall why how what when where which who whom whose whether if then so and but or nor not no
    yes now here there today tonight tomorrow after before as at by for from in into of on onto over under up down
    with without about amid among between during against across around all any both each every few more most other
    some such only own same than too very just still even also again ever never buy sell hold short long watch see get
    take meet beat let lets top best better worst new big small first last next another one two three four five six
    seven eight nine ten analyst analysts investors investor traders trader stocks stock shares share market markets
    wall street earnings report reports update breaking exclusive premarket futures options insider insiders less many
    much dont cant wont isnt arent doesnt didnt wasnt werent ahead inside despite following after urgent latest major
    huge massive sudden record shock shocking flash alert rare strong weak sharp surprise unexpected dramatic fresh
    """.split())
# Words that stay lower-case even in Title Case headlines, so they do not show a headline is in sentence case.
_TITLE_CASE_LOWER = frozenset("""
    about above after against along also amid among around because before behind below beside between beyond despite
    down during from into near onto over past since than that then through toward towards under until upon with
    within without while when where whether which their this these those your
    """.split())
_MODEL_WORDS = frozenset("pro max ultra plus mini lite series gen xl".split())
# Exchanges named next to a ticker: "(ETR: DAX)" has the exchange first, "(GFF:NYSE)" (Seeking Alpha) the ticker first.
_EXCHANGES = frozenset(
    "NYSE NASDAQ AMEX NYSEARCA NYSEMKT NYSEAMERICAN OTC OTCMKTS OTCPK OTCQB OTCQX CBOE TSX TSXV LSE LON ASX NSE BSE "
    "HKEX SGX TSE XETRA ETR EPA BIT SWX VTX STO CPH HEL AMS BME KRX SHE SHA FRA".split())
# The exchanges of the US, as feeds write them before a ticker: "(NYSE: GFF)", "(NasdaqGS:NVDA)", "(ARCA:SPY)",
# "(OTCPK:SIEGY)". Any other exchange code in capitals ("(XTRA:DTE)", "(LSE:TSCO)", "(ENXTPA:MC)", "(SWX:NOVN)",
# "(BVB:SNP)") is a market outside the US, and the word after it a foreign ticker.
_US_EXCHANGES = frozenset(
    "NYSE NYSEAM NYSEARCA NYSEMKT ARCA AMEX NASDAQ NASDAQGS NASDAQGM NASDAQCM BATS CBOE OTC OTCPK OTCQB OTCQX OTCMKTS "
    "OTCBB PINK".split())
# The suffix of the Yahoo symbols of the exchanges the universe has: "SAP (XTRA:SAP)" is SAP.DE, "AXA (ENXTPA:CS)" is
# CS.PA. A bracket of any other exchange ("(ASX:TLS)", "(TSX:K)", "(CPSE:NOVO B)") links nothing.
_EXCHANGE_SUFFIX = {
    "XTRA": ".DE", "ETR": ".DE", "FRA": ".DE", "LSE": ".L", "LON": ".L", "ENXTPA": ".PA", "EPA": ".PA", "ENXTAM": ".AS",
    "AMS": ".AS", "SWX": ".SW", "SIX": ".SW", "VTX": ".SW", "BIT": ".MI", "BME": ".MC", "OM": ".ST", "STO": ".ST",
    "WSE": ".WA", "BVB": ".RO"}
_WEEKDAYS_MONTHS = frozenset("""
    monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
    september october november december
    """.split())

_LEGAL_WORDS = frozenset(
    "inc incorporated corp corporation co company companies plc sa ag nv se holdings holding group ltd limited "
    "llc lp spa kgaa asa oyj".split())
_LEGAL_INITIALS = frozenset({"nv", "sa", "ag", "se", "plc", "ltd", "llc", "lp", "spa"})     # "N.V.", "S.A.", ...
_SHARE_CLASS = frozenset("abc")                       # "Class A", "Ericsson B"
# Words next to an ambiguous name that do NOT show it is part of a longer name (see _proper_neighbour).
_NEIGHBOUR_OK = STOCK_CONTEXT | _LEGAL_WORDS | _WEEKDAYS_MONTHS

_RSQUO = "\N{RIGHT SINGLE QUOTATION MARK}"
_TOKEN = re.compile(r"[^\W_]+(?:['" + _RSQUO + r"][^\W_]+)*|&")
_TICKER_SHAPE = re.compile(r"[A-Z]{2,5}")
_YEAR = re.compile(r"(?:19|20)\d\d")
# "Name (TICKER)", "Name Inc. (NASDAQ: TICKER)": the legal forms between the name and the bracket are skipped.
_BRACKET = re.compile(
    r"(?:[\s,]*\b(?i:inc|incorporated|corp|corporation|co|company|companies|plc|ltd|limited|holdings?|group|nv|sa|ag"
    r"|se|llc|lp)\b\.?)*[\s,]*\(\s*(?:([A-Za-z]{2,10})\s*:\s*)?([A-Z]{1,5})(?:[.\-][A-Z]{1,2})?\s*\)")
_EXCHANGE_BEFORE = re.compile(r"\(\s*([A-Za-z]{2,10})\s*:\s*$")        # "(XTRA:" right before a word
# "(XTRA:SAP)", "(LSE:BT.A)", "(OM:VOLV B)", "(LSE:BA.)": exchange code, ticker, share class, dot. Yahoo writes the
# class with a hyphen before the suffix (BT-A.L, VOLV-B.ST), and no dot at the end (BA.L).
_FOREIGN_TICKER = re.compile(r"\(\s*([A-Z]{2,10})\s*:\s*([A-Z0-9]{1,6})(?:[.\-\s]([A-Z]{1,2}))?\.?\s*\)")
_EMPTY: frozenset = frozenset()


class _Tok(NamedTuple):
    raw: str            # the word as written, without a possessive 's or inner apostrophes
    folded: str         # lower-case and accent-free
    poss: bool          # written with a possessive 's (McDonald's)
    start: int          # offsets in the cleaned title
    end: int


def _strip_accents(s: str) -> str:
    if s.isascii():
        return s
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _tokenize(text: str) -> list[_Tok]:
    """The words of ``text``. ``&`` is the word "and". A possessive 's and inner apostrophes are dropped from the word
    (Moody's -> Moody) but remembered; the folded form has no accents and is lower-case."""
    out = []
    for m in _TOKEN.finditer(text):
        raw = m.group()
        if raw == "&":
            out.append(_Tok("&", "and", False, m.start(), m.end()))
            continue
        poss = False
        if "'" in raw or _RSQUO in raw:
            raw = raw.replace(_RSQUO, "'")
            poss = raw[-2:] in ("'s", "'S")
            if poss:
                raw = raw[:-2]
            raw = raw.replace("'", "")
        out.append(_Tok(raw, _strip_accents(raw).casefold(), poss, m.start(), m.end()))
    return out


def _name_key(name: str) -> tuple[tuple[str, ...], tuple[int, ...]] | None:
    """(words, possessive positions) a headline must contain to mention the company: its name without
    parentheses, a leading "The" and trailing legal forms (Inc., Corp., plc, SA, Holdings, Group, "& Co",
    "Class A", ...). Names written with 's (McDonald's, Lowe's) must carry it in the headline too, which keeps
    "Lowe's" apart from the actor Rob Lowe. None when what is left is shorter than MIN_NAME_LEN characters
    (unless it is a listed ambiguous name) or only digits."""
    toks = _tokenize(re.sub(r"\([^)]*\)", " ", name))
    words = [t.folded for t in toks]
    start, end = (1 if words[:1] == ["the"] else 0), len(words)
    while end - start > 1:
        last = words[end - 1]
        if last in _LEGAL_WORDS or last == "and":
            end -= 1
        elif words[end - 2:end] == ["and", "co"]:
            end -= 2
        elif words[end - 2] == "class" and len(last) == 1:
            end -= 2
        elif (end - start > 2 and all(len(w) == 1 for w in words[end - 2:end])
              and "".join(words[end - 2:end]) in _LEGAL_INITIALS):          # "S.A." is "s a", not a class letter
            end -= 2
        elif len(last) == 1 and last in _SHARE_CLASS:
            end -= 1
        else:
            break
    words = words[start:end]
    text = " ".join(words)
    if not words or (len(text) < MIN_NAME_LEN and text not in AMBIGUOUS_NAMES) or all(w.isdigit() for w in words):
        return None
    return tuple(words), tuple(i for i, t in enumerate(toks[start:end]) if t.poss)


def _base(symbol: str) -> str:
    """The ticker letters of a Yahoo symbol: BRK-B -> BRK, SHEL.L -> SHEL."""
    return re.split(r"[.\-=^]", symbol)[0]


def _is_ambiguous(words: tuple[str, ...]) -> bool:
    """True when a name is a plain word (listed in AMBIGUOUS_NAMES) or made of generic words only."""
    return " ".join(words) in AMBIGUOUS_NAMES or all(w in _GENERIC_WORDS for w in words)


class _Name:
    __slots__ = ("words", "poss", "symbol", "base", "length", "ambiguous", "single", "not_after", "not_before")

    def __init__(self, words: tuple[str, ...], poss: tuple[int, ...], symbol: str) -> None:
        text = " ".join(words)
        self.words = words
        self.poss = poss
        self.symbol = symbol
        self.base = _base(symbol)
        self.length = len(text)
        self.single = len(words) == 1
        self.ambiguous = _is_ambiguous(words)
        self.not_after = _NOT_AFTER.get(text, _EMPTY)
        self.not_before = _NOT_BEFORE.get(text, _EMPTY)


def _capitalised(raw: str) -> bool:
    """True when a company name written like ``raw`` looks like a proper noun (eBay, Target, TARGET, 3M)."""
    return any(c.isupper() for c in raw) or not any(c.isalpha() for c in raw)


def _has_context(words: list[str], start: int, end: int) -> bool:
    near = words[max(0, start - CONTEXT_WINDOW):start] + words[end:end + CONTEXT_WINDOW]
    return any(w in STOCK_CONTEXT for w in near)


def _sentence_case(toks: list[_Tok]) -> bool:
    """True when the headline has a lower-case content word. In a Title Case headline every word is capitalised, so a
    capital next to a name says nothing."""
    return any(t.raw.islower() and t.raw.isalpha() and len(t.raw) >= 4 and t.folded not in _TITLE_CASE_LOWER
               for t in toks[1:])


def _is_proper(t: _Tok) -> bool:
    """A capitalised word that is not an acronym, a context word, a legal form or a day or month."""
    return (t.raw[:1].isupper() and not t.raw.isupper() and t.raw.isalpha() and t.folded not in _NEIGHBOUR_OK)


def _proper_neighbour(title: str, toks: list[_Tok], i: int, end: int) -> bool:
    """True when the word right before or after toks[i:end] (no punctuation between) is a capitalised word, so the
    name is probably part of a longer one: Rocket Lab, Delta Electronics, Target Hospitality, Ford Foundation,
    Henry Ford, Danish Crown. The first word of the headline is capitalised anyway; it counts only when it is not an
    opener such as "Why" or "Is"."""
    if end < len(toks) and title[toks[end - 1].end:toks[end].start].isspace() and _is_proper(toks[end]):
        return True
    if i and title[toks[i - 1].end:toks[i].start].isspace() and _is_proper(toks[i - 1]):
        return i > 1 or toks[0].folded not in _OPENERS
    return False


def _foreign_exchange(code: str) -> bool:
    """True for the code of an exchange outside the US: in capitals, and none of _US_EXCHANGES ("XTRA", "LSE").
    "Update" in "(Update: DTE)" is no exchange code, it is not in capitals."""
    return code.isupper() and code not in _US_EXCHANGES


def _after_foreign_exchange(title: str, start: int) -> bool:
    """True when the word starting at ``start`` follows "(XTRA:" or "(LSE: ": it is the ticker of a listing outside the
    US, whatever US company has the same letters ("(XTRA:DTE)" is Deutsche Telekom, not DTE Energy)."""
    m = _EXCHANGE_BEFORE.search(title, max(0, start - 24), start)
    return bool(m) and _foreign_exchange(m.group(1))


def _bracket_ticker(title: str, pos: int) -> tuple[str, bool] | None:
    """(ticker, foreign) of a "(TICKER)", "(NASDAQ: TICKER)" or "(XTRA: TICKER)" that follows the name ending at
    ``pos``; None when there is none. ``foreign`` is True when an exchange outside the US is named."""
    m = _BRACKET.match(title, pos)
    if not m or (m.group(1) is None and len(m.group(2)) < 2):
        return None
    return m.group(2), m.group(1) is not None and _foreign_exchange(m.group(1))


def _compound(title: str, toks: list[_Tok], i: int) -> bool:
    """True when the ticker-like word at toks[i] is part of a model name or a compound (RTX 5090, ALK-Positive)."""
    t = toks[i]
    if title[t.start - 1:t.start] == "(" and title[t.end:t.end + 1] == ":":
        # "(ETR: DAX)": the word before the colon is an exchange code, not a ticker. In "(GFF:NYSE)" it is the ticker.
        if i + 1 >= len(toks) or toks[i + 1].raw.upper() not in _EXCHANGES:
            return True
    if title[t.end:t.end + 1] == "-" and title[t.end + 1:t.end + 2].isupper():
        return True
    if i + 1 < len(toks) and title[t.end:toks[i + 1].start].isspace():
        nxt = toks[i + 1]
        if nxt.folded in _MODEL_WORDS or (nxt.raw[:1].isdigit() and len(nxt.raw) >= 3 and not _YEAR.fullmatch(nxt.raw)):
            return True
    return False


def _ends_title(title: str, pos: int) -> bool:
    """True when nothing but closing punctuation, or a " - Publisher" suffix, follows position ``pos`` of the title."""
    rest = title[pos:].strip()
    return not rest.strip(_CLOSING) or rest[0] in _SOURCE_SEPARATORS


def _acts_as_broker(symbol: str, folded: list[str], i: int, end: int, title: str, toks: list[_Tok]) -> bool:
    """True when a bank or agency is named as the one who acts: followed by an analyst verb or by a "says" that closes
    the headline ("..., JPMorgan says"), preceded by by/at/from or by "says" after a comma or a colon
    ("..., says Goldman Sachs"; but "Dimon says JPMorgan could spend ..." is about JPMorgan)."""
    if symbol not in BROKERS:
        return False
    after = folded[end] if end < len(folded) else ""
    if after in _BROKER_VERBS or (symbol in AGENCIES and after in _AGENCY_VERBS):
        return True
    if after in _SAYS and _ends_title(title, toks[end].end):
        return True
    if i == 0:
        return False
    before = folded[i - 1]
    if before in _BROKER_BEFORE:
        return True
    return before in _SAYS and i > 1 and any(c in title[toks[i - 2].end:toks[i - 1].start] for c in ",:")


def _moves_a_target(symbol: str, folded: list[str], end: int) -> bool:
    """True when a bank is followed by a verb that moves a price target, after an optional "just", in a title that says
    "target" ("Citi Just Cut Its Nvidia Target to $190"). Whether the bank is then the analyst depends on what else the
    headline links: see Linker.link."""
    if symbol not in BROKERS or _TARGET_WORDS.isdisjoint(folded):
        return False
    after = folded[end:end + 2]
    if after[:1] == ["just"]:
        after = after[1:]
    return bool(after) and after[0] in _TARGET_VERBS


def _feed_symbol(value) -> str | None:
    """The symbol of the feed an item came from (Yahoo per-symbol feeds), upper-case; None when the item has none
    (older items, an empty or odd value)."""
    if isinstance(value, str) and value.strip():
        return value.strip().upper()
    return None


class Linker:
    """Index of the universe for headline -> symbols lookups, built once and reused for every headline.

    * Tickers: all-capital 2-5 letter words that are US symbols (exchange "US"), minus STOPLIST and the base symbols
      of the universe's crypto coins (FLR, STX, ...). A word that belongs to a model name (RTX 5090) or a compound
      (ALK-Positive) is skipped. Not matched in Romanian headlines (``lang="ro"``), where UE and PIB are no tickers.
    * Names: the registered names of stocks (see ``_name_key``) plus ALIASES, matched on whole words, accents and
      case ignored; the name must be capitalised in the headline.
    * Overlaps: the longest match wins ("GE Healthcare" is GEHC, not GE).
    * Ambiguous names additionally need a STOCK_CONTEXT word within CONTEXT_WINDOW words, must not meet a _NOT_AFTER
      or _NOT_BEFORE word, and (in sentence-case headlines, for one-word names) must not touch a capitalised word:
      "Rocket Lab shares jump" is not Rocket Companies.
    * "Name (TICKER)": another ticker in the bracket vetoes the name ("Graham (GHM)"), the name's own ticker confirms
      it, ambiguous or not. A foreign company written with the ticker of its ADR ("Stellantis (STLA)") is left alone.
      A ticker behind an exchange outside the US ("Tesco (LSE:TSCO)") is a foreign ticker: it confirms a foreign name
      with the same letters, never vetoes a name, and is never read as a US ticker (TSCO is Tractor Supply). It also
      links its own listing, so that a name too short to match is still found: "SAP (XTRA:SAP)" is SAP.DE (see
      _EXCHANGE_SUFFIX for the exchanges; share classes are written as Yahoo does, "(OM:VOLV B)" is VOLV-B.ST).
    * Banks and rating agencies named as the actor are dropped (see BROKERS), unless they are only a ticker word of
      the headline ("Analyst upgrades: MU, GS, DDOG"). A bank that cuts or raises a price target is the analyst when
      another company is linked ("Citi Just Cut Its Nvidia Target to $190").
    * The symbol of the feed a headline came from (``feed_symbol``) only confirms a name the headline has: an
      ambiguous name of that symbol needs no context word. Everything else still applies (capital, the guards), and
      a feed symbol never links anything by itself. In the feed of a company, a name that the company's registered
      name starts with is that company in three cases: the two registered names are the same (GOOG, GOOGL), the
      headline goes on with the next word of the company's name ("Marriott Vacations" in the feed of VAC), or the
      name is a listing outside the US and the company a US one ("Prudential" in the feed of PRU, Prudential
      Financial). A name that a bracket has confirmed stays as it is.
    """

    def __init__(self, universe: Iterable) -> None:
        tickers: set[str] = set()
        symbols: set[str] = set()
        us_symbols: set[str] = set()
        crypto: set[str] = set()
        registered: dict[str, tuple[str, ...]] = {}
        plain: set[str] = set()
        names: dict[tuple[str, ...], tuple[tuple[int, ...], str]] = {}
        listings: dict[tuple[str, str], str] = {}           # (ticker, suffix) -> symbol: ("BT", "-A.L") is BT-A.L
        for inst in universe:
            symbols.add(inst.symbol)
            if inst.exchange == "US":
                us_symbols.add(inst.symbol)
            if inst.cls == "crypto":
                crypto.add(_base(inst.symbol))
            if inst.exchange == "US" and _TICKER_SHAPE.fullmatch(inst.symbol) and inst.symbol not in STOPLIST:
                tickers.add(inst.symbol)
            if inst.cls.startswith("stock"):
                base = _base(inst.symbol)
                listings.setdefault((base, inst.symbol[len(base):]), inst.symbol)
                key = _name_key(inst.name)
                if key:
                    registered[inst.symbol] = key[0]
                if key and " ".join(key[0]) not in _NEVER_NAMES:
                    names.setdefault(key[0], (key[1], inst.symbol))     # a name shared by two listings: first wins
                    if _is_ambiguous(key[0]):
                        plain.add(inst.symbol)
        for alias, symbol in ALIASES.items():
            if symbol in symbols:
                names.setdefault(tuple(t.folded for t in _tokenize(alias)), ((), symbol))
        self._us_symbols = frozenset(us_symbols)
        self._tickers = frozenset(tickers - crypto)
        self._acronyms = {a: s for a, s in ACRONYMS.items() if s in symbols}
        self._registered = registered
        self._listings = listings
        self._by_first: dict[str, list[_Name]] = {}
        for words, (poss, symbol) in names.items():
            name = _Name(words, poss, symbol)
            self._by_first.setdefault(words[0], []).append(name)
            if name.ambiguous:
                plain.add(symbol)
        self._plain = frozenset(plain)

    def has_plain_name(self, symbol: str) -> bool:
        """True when a name of ``symbol`` that headlines use is a plain word (Target, Block, Ford, Visa): a headline
        that does not have the name says nothing about the company. A company whose name is not linked at all (the
        never-names, crypto, indices) has no plain-word name here: its stamp is all there is."""
        return symbol in self._plain

    def bare_names(self) -> list[str]:
        """The names that link on a capitalised word alone, without a context word: every single-word, non-ambiguous
        name. After a universe refresh look at the new ones; a common word, surname or place belongs in
        AMBIGUOUS_NAMES (or _NEVER_NAMES)."""
        return sorted(n.words[0] for ns in self._by_first.values() for n in ns if n.single and not n.ambiguous)

    def link(self, title: str, *, lang: str | None = None, cat: str | None = None,
             feed_symbol: str | None = None) -> list[str]:
        """Up to MAX_SYMBOLS unique symbols the headline is about, in order of first appearance.

        ``lang`` is the language of the headline ("ro": no US tickers). ``cat`` is its category key when the caller
        has it already ("" for none); otherwise it is looked up when a bank is among the symbols. ``feed_symbol``
        is the symbol of the feed the headline came from (or of the held position it was searched for): it confirms an
        ambiguous name of that symbol that the headline has ("Ford to end production in Germany" in the feed of F),
        nothing more. A title that is not a string links nothing."""
        title = _clean_title(title)
        toks = _tokenize(title)
        if not toks:
            return []
        feed = _feed_symbol(feed_symbol)
        folded = [t.folded for t in toks]
        cased = any(c.isupper() for c in title)
        # (length, first word, end word, symbol, is a ticker word, moves a price target); the symbol is None for a bank
        # named as the actor: it still takes its words, so that "Goldman Sachs upgrades Morgan Stanley" does not fall
        # back to "Goldman". A bank that moves a price target is dropped below, when another company is linked.
        found: list[tuple[int, int, int, str | None, bool, bool]] = []
        if len(toks) <= 4 or any(c.islower() for c in title):         # a title in capitals says nothing about tickers
            for i, t in enumerate(toks):
                if lang != "ro" and t.raw in self._tickers:
                    # "(XTRA:DTE)": after the code of a foreign exchange the word is a foreign ticker, no US one
                    symbol = None if _after_foreign_exchange(title, t.start) else t.raw
                elif lang in (None, "ro"):                    # BRD is a Romanian bank (and a cattle disease in English)
                    symbol = self._acronyms.get(t.raw)
                else:
                    symbol = None
                if symbol and not _compound(title, toks, i):
                    actor = _acts_as_broker(symbol, folded, i, i + 1, title, toks)
                    found.append((len(t.raw), i, i + 1, None if actor else symbol, True,
                                  _moves_a_target(symbol, folded, i + 1)))
        for m in _FOREIGN_TICKER.finditer(title):            # "SAP (XTRA:SAP)": a name too short to match, still SAP.DE
            suffix = _EXCHANGE_SUFFIX.get(m.group(1))
            if suffix:
                symbol = self._listings.get((m.group(2), ("-" + m.group(3) if m.group(3) else "") + suffix))
                first = next((i for i, t in enumerate(toks) if t.start == m.start(2)), None)
                if symbol and first is not None:
                    stop = first + (2 if m.group(3) else 1)               # the ticker word, and its share class
                    actor = _acts_as_broker(symbol, folded, first, stop, title, toks)
                    found.append((len(m.group(2)), first, stop, None if actor else symbol, False,
                                  _moves_a_target(symbol, folded, stop)))
        sentence = None
        for i, word in enumerate(folded):
            for name in self._by_first.get(word, ()):
                end = i + len(name.words)
                if tuple(folded[i:end]) != name.words:
                    continue
                bracket = _bracket_ticker(title, toks[end - 1].end)
                verdict = None if bracket is None else self._bracket_verdict(bracket, name)
                if verdict is False:                                 # "Graham (GHM)": the name is somebody else
                    continue
                if verdict is None:                                  # nothing in brackets settles it
                    if not self._passes(name, toks, folded, i, end, cased, name.symbol == feed):
                        continue
                    if name.ambiguous and name.single:
                        if sentence is None:
                            sentence = _sentence_case(toks)
                        if sentence and _proper_neighbour(title, toks, i, end):
                            continue
                symbol = name.symbol
                registered = self._registered.get(feed) if feed else None
                if registered and verdict is not True and registered[:len(name.words)] == name.words:
                    # In the feed of a company a name its registered name starts with may be that company: the other
                    # listing of the same name (GOOG), the next word of its name ("Marriott Vacations" in the feed of
                    # VAC), or its US listing when the name is a foreign one ("Prudential" in the feed of PRU).
                    rest = registered[len(name.words):]
                    if (not rest or (end < len(folded) and folded[end] == rest[0])
                            or (symbol not in self._us_symbols and feed in self._us_symbols)):
                        symbol = feed
                actor = _acts_as_broker(symbol, folded, i, end, title, toks)
                found.append((name.length, i, end, None if actor else symbol, False,
                              _moves_a_target(symbol, folded, end)))
        taken: set[int] = set()
        kept: list[tuple[int, str, bool, bool]] = []
        for _, start, end, symbol, is_ticker, moves_target in sorted(found, key=lambda f: (-f[0], f[1])):
            if taken.isdisjoint(range(start, end)):
                taken.update(range(start, end))
                if symbol:
                    kept.append((start, symbol, is_ticker, moves_target))
        out: list[str] = []
        for _, symbol, _, _ in sorted(kept):
            if symbol not in out:
                out.append(symbol)
        analysts = {s for _, s, _, moves in kept if moves} - {s for _, s, _, moves in kept if not moves}
        if analysts and len(analysts) < len(out):        # banks that move a price target, and another company is there
            out = [s for s in out if s not in analysts]
        ticker_only: set[str] = set()                    # banks that are only a ticker word of the headline
        if not BROKERS.isdisjoint(out):
            named = {s for _, s, is_ticker, _ in kept if not is_ticker}
            ticker_only = {s for _, s, is_ticker, _ in kept if is_ticker} - named
        return self._without_actors(out, title, cat, ticker_only)[:MAX_SYMBOLS]

    def _bracket_verdict(self, bracket: tuple[str, bool], name: _Name) -> bool | None:
        """What the ticker in brackets after a name says about it. True: it is the name's own ticker, so the name
        stands, ambiguous or not ("Is Block (XYZ) Worth ..."; SHEL in "Shell (SHEL)" is the New York line of SHEL.L).
        False: it is another company's ("Graham (GHM)" is not Graham Holdings, "Prudential (PRU)" is Prudential
        Financial, not Prudential plc). None: it settles nothing, because a foreign company that is not a plain word
        is often written with the ticker of its ADR ("Stellantis (STLA)", while the universe has STLAP.PA).

        A ticker behind an exchange outside the US ("Tesco (LSE:TSCO)") is one of that exchange: it confirms a foreign
        name with the same letters and settles nothing else, a veto included: TSCO is also Tractor Supply."""
        ticker, foreign = bracket
        if foreign:
            return True if ticker == name.base and name.symbol not in self._us_symbols else None
        if ticker in STOPLIST and ticker != name.base:       # "(AI)", "(CEO)": no ticker
            return None
        if ticker == name.symbol or (ticker not in self._us_symbols and ticker == name.base):
            return True
        if name.ambiguous or name.symbol in self._us_symbols or ticker in self._us_symbols:
            return False
        return None

    @staticmethod
    def _passes(name: _Name, toks: list[_Tok], folded: list[str], i: int, end: int, cased: bool,
                confirmed: bool = False) -> bool:
        """The name's own tests. ``confirmed`` (its symbol is the feed's) waives only the context word."""
        if cased and not _capitalised(toks[i].raw):
            return False
        if name.poss and not all(toks[i + j].poss for j in name.poss):
            return False
        if name.ambiguous and not confirmed and not _has_context(folded, i, end):
            return False
        if i and folded[i - 1] in name.not_after:
            return False
        return not (end < len(folded) and folded[end] in name.not_before)

    @staticmethod
    def _without_actors(symbols: list[str], title: str, cat: str | None, exempt: Iterable[str] = ()) -> list[str]:
        """Drop the banks the headline's category says are not what it is about.

        * A macro category (rates, inflation, jobs, tariffs, ...) with a view verb in the title ("Goldman Sachs expects
          the Fed to cut rates"): the banks are the forecaster, whatever else is linked.
        * An analyst, price-target or rating category: the banks are the raters, unless they are all there is; a rating
          agency is dropped in every rating.

        ``exempt`` are the symbols that are only ticker words of the headline ("Analyst upgrades: MU, GS, DDOG"): they
        are stocks it lists, not who speaks."""
        actors = [s for s in symbols if s in BROKERS and s not in exempt]
        if not actors:
            return symbols
        if cat is None:
            cat = (categorize(title) or {}).get("cat", "")
        if cat in _macro_categories():
            if _VIEW_VERBS.intersection(t.folded for t in _tokenize(title)):
                return [s for s in symbols if s not in actors]
            return symbols
        if not cat.startswith(_ACTION_CATEGORIES):
            return symbols
        drop = set(actors) if len(actors) < len(symbols) else set()
        if cat.startswith("rating_"):
            drop |= AGENCIES.intersection(actors)
        return [s for s in symbols if s not in drop]


def make_linker(universe: Iterable) -> Linker:
    """Build the lookup index for ``universe`` (a list of Instrument); do it once per run, not per headline."""
    return Linker(universe)


def link_symbols(title: str, universe_or_linker, *, lang: str | None = None,
                 feed_symbol: str | None = None) -> list[str]:
    """Symbols a headline is about (at most three). Pass a Linker when linking many headlines: given a plain
    universe list, the index is rebuilt on every call. See ``Linker.link`` for ``lang`` and ``feed_symbol``."""
    linker = universe_or_linker if isinstance(universe_or_linker, Linker) else Linker(universe_or_linker)
    return linker.link(title, lang=lang, feed_symbol=feed_symbol)


def _stamped_symbols(value) -> list[str]:
    """The symbols a feed stamped on an item, as a new list; missing, None, empty or odd values give []."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(s for s in value if isinstance(s, str) and s))


def enrich(items: list[dict], universe_or_linker) -> list[dict]:
    """New dicts: each news item plus the category fields (``CAT_KEYS``; all None when no category matches) and
    ``symbols``. Every other field (``group``, ``feed_symbol``, ...) is copied as it is.

    The symbols come from the TITLE (``Linker.link``, with the item's ``lang`` and its category), never from the feed:

    * ``feed_symbol`` (the symbol whose own feed the item came from: Yahoo items, which arrive with ``symbols=[]``)
      only confirms a match the title already supports: an ambiguous name of that symbol needs no context word. It
      never links a symbol by itself, because such a feed mixes in stories that have nothing to do with its symbol.
    * An item without ``feed_symbol`` and with exactly one stamped symbol (Google items of a held position) uses that
      symbol the same way, so "Ford" or "Visa" in the title of a held F or V item is the company.
    * Stamped ``symbols`` are kept when the title links nothing, but only those whose company has no plain-word name:
      a Google search for "Target Corporation stock" also finds "Weibo Corporation Stock Price Target Cut".

    Items without ``symbols``, ``feed_symbol``, ``group`` or ``title`` (older items) are fine: they link less."""
    linker = universe_or_linker if isinstance(universe_or_linker, Linker) else None
    out = []
    for item in items:
        new = dict(item)
        info = categorize(item.get("title"))
        new.update(info or dict.fromkeys(CAT_KEYS))
        title = item.get("title")
        has_title = isinstance(title, str) and bool(title.strip())
        stamped = _stamped_symbols(item.get("symbols"))
        if linker is None and (has_title or stamped):               # the index is built when something needs it
            linker = Linker(universe_or_linker)
        linked: list[str] = []
        if has_title:
            feed = _feed_symbol(item.get("feed_symbol")) or (stamped[0] if len(stamped) == 1 else None)
            linked = linker.link(title, lang=item.get("lang"), cat=info["cat"] if info else "", feed_symbol=feed)
        new["symbols"] = linked or [s for s in stamped if not linker.has_plain_name(s)]
        out.append(new)
    return out
