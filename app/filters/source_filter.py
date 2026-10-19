"""
source_filter.py
----------------
Filters news by signal quality.

FIXES:
  1. Added many more high-signal keywords that were missing
     (e.g. "submitted", "regulation 30", "lodr", "press release",
      "financial result", "xbrl", "outcome of board")
  2. Added is_quality_source() used by hourly_runner
  3. BSE filing titles always pass — they are inherently high signal
"""


# ── HIGH SIGNAL KEYWORDS ─────────────────────────────────────────
# Expanded significantly — previous list was too narrow and caused
# valid updates like "Belrise Industries Has Submitted..." to be skipped

HIGH_SIGNAL_KEYWORDS = [

    # Results & Earnings
    "results", "earnings", "revenue", "profit", "loss", "ebitda",
    "quarterly", "annual", "financial result", "financial statement", "q1", "q2", "q3", "q4",
    "fy25", "fy26", "fy27", "half year", "full year", "xbrl",

    # Board & Meetings
    "board meeting", "board of directors", "outcome of board",
    "outcome", "agm", "egm", "meeting",

    # Corporate Actions
    "dividend", "bonus", "split", "buyback", "buy back",
    "rights issue", "subdivision", "ex-date", "record date",
    "special dividend", "interim dividend", "final dividend",

    # Filings & Compliance (BSE specific — these were MISSING before)
    "regulation 30", "reg 30", "lodr", "sebi",
    "press release", "submitted", "submission",
    "compliances", "compliance", "secretarial",
    "insider trading", "sast", "disclosure",
    "shareholding pattern", "investor presentation",
    "annual report", "integrated report",

    # Orders & Business
    "order", "contract", "win", "bagged", "secured",
    "project", "work order", "letter of award", "loa",
    "capex", "expansion", "capacity",

    # M&A
    "merger", "acquisition", "takeover", "amalgamation",
    "demerger", "scheme", "slump sale",

    # Leadership
    "appointment", "appointed", "ceo", "md", "chairman",
    "director", "resignation", "change in management",

    # Fundraising
    "ipo", "fpo", "qip", "ncd", "allotment", "fundraise",
    "preferential", "rights",

    # Credit & Debt
    "rating", "upgrade", "downgrade", "default", "npa",

    # General Positive/Negative signals
    "guidance", "outlook", "target", "forecast",
    "penalty", "fine", "notice", "litigation",
    "plant", "shutdown", "fire", "accident",

    # Price movement (important for global stocks — these were missing)
    "jumps", "surges", "surge", "rallies", "rally", "soars", "soar",
    "falls", "drops", "plunges", "plunge", "slides", "tumbles",
    "52-week high", "52-week low", "all-time high", "record high",
    "beats", "misses", "beat estimates", "missed estimates",
    "raised", "cut", "raises guidance", "cuts guidance",
    "upgrade", "downgrade", "initiated", "overweight", "underweight",
    "buy rating", "sell rating", "price target",
    "insider", "stake", "stake increase", "stake decrease",
]

# ── BSE FILING TITLE PREFIXES that are always high signal ────────
BSE_ALWAYS_PASS_PATTERNS = [
    "regulation 30",
    "reg.30",
    "reg. 30",
    "reg.24",
    "outcome of board",
    "press release",
    "financial results",
    "financial statement",
    "investor presentation",
    "compliances",
    "announcement under",
    "has submitted",
    "submission of",
    "copy of",
]

# ── ROUTINE FILINGS: blocked before the AI sees them ─────────────
# Checked first, so they lose even if a high-signal word also appears.
ROUTINE_NOISE_PATTERNS = [
    "reg 74(5)", "regulation 74", "dematerialisation", "dematerialization",
    "rematerialisation", "rematerialization", "compliance certificate",
    "secretarial compliance", "secretarial audit", "corporate governance report",
    "reconciliation of share capital", "investor grievance", "investor complaint",
    "newspaper publication", "newspaper advertisement", "copy of newspaper",
    "link of recording", "audio recording", "trading window",
    "loss of share certificate", "lost share certificate", "duplicate share certificate",
    "familiarisation programme", "familiarization programme",
]

# ── LOW QUALITY SOURCE DOMAINS to ignore ─────────────────────────
LOW_QUALITY_DOMAINS = [
    "reddit.com", "quora.com", "youtube.com",
    "facebook.com", "twitter.com", "instagram.com",
    "pinterest.com", "tumblr.com",
]


def is_high_signal(title: str) -> bool:
    """
    Returns True if the news title is worth sending as an alert.

    Logic:
    1. BSE filing patterns always pass (they are exchange filings)
    2. Otherwise check against keyword list
    """
    if not title:
        return False

    title_lower = title.lower()

    if any(p in title_lower for p in ROUTINE_NOISE_PATTERNS):
        return False

    # BSE filings always pass — don't filter exchange filings
    for pattern in BSE_ALWAYS_PASS_PATTERNS:
        if pattern in title_lower:
            return True

    # Check keywords
    for keyword in HIGH_SIGNAL_KEYWORDS:
        if keyword in title_lower:
            return True

    return False


def is_high_signal_global(title: str) -> bool:
    """
    Global-specific filter: uses the same broad HIGH_SIGNAL_KEYWORDS as
    is_high_signal() but adds a block list for non-financial topics that
    flood international news (entertainment, politics, sport, lifestyle).
    This is a blacklist approach — block specific junk, pass everything else
    that would normally pass is_high_signal().
    """
    GLOBAL_BLOCK = [
        # Entertainment / streaming content
        "new show", "new series", "new season", "new film", "new movie",
        "new song", "new album", "new content", "now streaming",
        "premieres", "box office", "oscar", "emmy", "grammy",
        # Sports
        "cricket", "football", "soccer", "nfl", "nba", "ipl", "test match",
        "world cup", "tournament", "athlete", "footballer",
        # General human-interest / politics not market-moving
        "hospital fire", "newborns killed", "infants killed",
        "modi reviews", "rahul gandhi", "kangana", "bollywood",
        "farmer's family", "delhi man", "islamabad",
        # Lifestyle / product launches unrelated to earnings
        "launched at rs", "suv launched", "ev launched", "phev launched",
        "life-saving advice", "safety tips",
    ]
    if not title:
        return False
    t = title.lower()
    if any(kw in t for kw in GLOBAL_BLOCK):
        return False
    return is_high_signal(title)


def is_quality_source(title: str, url: str = "") -> bool:
    """
    Used by hourly_runner for Google News articles.
    Checks both signal quality and source quality.
    """
    # Check URL against low quality domains
    if url:
        for domain in LOW_QUALITY_DOMAINS:
            if domain in url.lower():
                return False

    # Must also be high signal
    return is_high_signal(title)