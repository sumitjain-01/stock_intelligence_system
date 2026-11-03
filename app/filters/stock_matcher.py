"""
stock_matcher.py
----------------
Decides whether a news headline is about a given watchlist stock.

Why this exists: Indian stocks were matched against RSS headlines using their
FULL legal name from the watchlist CSV — "Alkyl Amines Chemicals Ltd." tested
against "Alkyl Amines Chemicals Q1 profit rises 18%". Real headlines never
carry legal suffixes, so the check matched essentially nothing and Indian
coverage collapsed to BSE filings alone.

Two rules do the work:

1. NAME — compare on the name with legal suffixes stripped ("Alkyl Amines
   Chemicals"), requiring enough characters left that a match is meaningful.

2. TICKER — Indian headlines routinely use the ticker instead of the name
   ("SAIL shares surge", "BHEL wins order"). Short tickers were previously
   skipped entirely because several are ordinary English words — SAIL, RAIN,
   IDEA, OIL, IPL. The fix is case: a ticker is written in CAPS, the English
   word is not. So short tickers are matched against the ORIGINAL headline
   casing, which distinguishes "SAIL shares" from "set sail at dawn".
"""

import re

# Trailing corporate boilerplate, stripped repeatedly (names like
# "Kirloskar Electric Company Ltd." carry two).
_SUFFIX = re.compile(
    r"[\s,\-]*\b("
    r"ltd|ltd\.|limited|pvt|private|plc|"
    r"corporation|corp|corp\.|company|co|co\.|"
    r"inc|inc\.|incorporated|holdings|holding|"
    r"industries india|"
    r"and company|& company"
    r")\.?\s*$",
    re.IGNORECASE,
)

# Kept when they are the whole distinguishing part of the name
_MIN_NAME_LEN = 6

# Tickers that are themselves common CAPS acronyms, so the "written in caps
# means it's a ticker" rule cannot save them. These must match on company name
# only — a cricket headline alerting as a stock costs an AI call and sends
# noise, which is worse than occasionally missing a ticker-only headline.
#   IPL — Indian Premier League      LTM — last twelve months (finance)
#   BBL — barrels (oil, and this watchlist is energy-heavy)
#   NFL — National Football League
_AMBIGUOUS_TICKERS = {"IPL", "LTM", "BBL", "NFL"}


# Same brand, different listed company. A ticker/brand hit followed by one of
# these words is NOT the watchlist stock (Reliance Power != Reliance Industries).
# Subsidiaries of the watchlist company (Reliance Jio, Reliance Retail) are not listed.
_OTHER_COMPANIES = {
    "RELIANCE": re.compile(
        r"\bRELIANCE\s+(POWER|INFRA\w*|COMMUNICATIONS?|CAPITAL|NAVAL|HOME\s+FINANCE|"
        r"DEFENCE|ENTERTAINMENT|SECURITIES|GENERAL|LIFE|BROADCAST\w*)\b"),
}


# Headline spellings the name/ticker rules cannot catch. "Mrs. Bectors Food
# Specialities" is written "Mrs Bectors", "Mrs. Bectors Food", "Mrs Bector's".
_EXTRA_NAMES = {
    "BECTORFOOD": re.compile(r"\bMRS\.?\s+BECTOR"),
}


def short_name(name: str) -> str:
    """'Alkyl Amines Chemicals Ltd.' -> 'Alkyl Amines Chemicals'"""
    n = (name or "").strip()
    for _ in range(3):
        new = _SUFFIX.sub("", n).strip(" .,-")
        if new == n:
            break
        n = new
    return n


def _name_hit(short: str, title_upper: str) -> bool:
    if len(short) < _MIN_NAME_LEN:
        return False
    return re.search(r"\b" + re.escape(short.upper()) + r"\b", title_upper) is not None


def _ticker_hit(symbol: str, title_raw: str, title_upper: str) -> bool:
    """
    Long tickers (>=5) are distinctive enough to match case-insensitively.
    Short ones (3-4) must appear in caps in the original headline, so the
    ticker SAIL matches but the verb "sail" does not.
    """
    if not symbol or len(symbol) < 3:
        return False
    if symbol in _AMBIGUOUS_TICKERS:
        return False
    if len(symbol) >= 5:
        return re.search(r"\b" + re.escape(symbol) + r"\b", title_upper) is not None
    return re.search(r"\b" + re.escape(symbol) + r"\b", title_raw) is not None


def matches_stock(title: str, name: str, symbol: str = "") -> bool:
    """True if this headline is about this stock."""
    if not title:
        return False
    title_raw = title
    title_upper = title.upper()
    sym = (symbol or "").strip().upper()
    if sym in ("", "NAN", "N/A"):
        sym = ""

    # Full name first — cheapest and safest when it does appear
    if name and name.upper() in title_upper:
        return True
    if _name_hit(short_name(name), title_upper):
        return True
    extra = _EXTRA_NAMES.get(sym)
    if extra and extra.search(title_upper):
        return True
    other = _OTHER_COMPANIES.get(sym)
    if other and other.search(title_upper):
        return False
    return _ticker_hit(sym, title_raw, title_upper)
