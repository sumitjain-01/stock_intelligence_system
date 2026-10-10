"""
materiality_filter.py
---------------------
Filters news by whether it's worth sending as an alert.

CRITICAL BUGS FIXED in original:
  1. "press release", "investor presentation", "conference", "transcript"
     were in LOW_SIGNAL_KEYWORDS → blocked important BSE filings entirely.
     BSE Regulation 30 filings often have these exact words in their title.
     Example blocked (wrongly): "LTM Ltd - Press Release - Dividend Announcement"
     Example blocked (wrongly): "Belrise - Investor Presentation Q4 FY26"

  2. is_high_signal() checked LOW first → one bad keyword blocked everything
     even if the title had a high-signal word like "dividend" or "results"

  3. Missing keywords: dividend, results, board meeting, regulation 30,
     lodr, appointment, capex, fundraise, rights, allotment, outcome

  DESIGN: BSE filings ALWAYS pass — they are exchange disclosures, not noise.
"""


# ── ALWAYS PASS: BSE filing patterns ─────────────────────────────
# These are Regulation 30 / LODR exchange filings — never filter them out
BSE_FILING_PATTERNS = [
    "regulation 30",
    "reg.30",
    "reg. 30",
    "reg.24",
    "lodr",
    "outcome of board",
    "outcome of the board",
    "board meeting",
    "financial result",
    "financial results",
    "press release",           # MOVED from LOW → BSE uses this for official releases
    "investor presentation",   # MOVED from LOW → earnings presentations are important
    "has submitted",
    "submission of",
    "compliances",
    "compliance-",
    "announcement under",
    "copy of",
    "intimation of",
]

# ── HIGH SIGNAL: worth sending ────────────────────────────────────
HIGH_SIGNAL_KEYWORDS = [

    # Corporate Actions
    "dividend", "bonus", "split", "buyback", "buy back",
    "rights issue", "rights offering", "ex-date", "record date",
    "interim dividend", "final dividend", "special dividend",

    # Results & Earnings
    "results", "earnings", "revenue", "profit", "loss", "ebitda",
    "quarterly", "q1", "q2", "q3", "q4", "fy25", "fy26", "fy27",
    "annual report", "half year",

    # Orders & Business
    "order", "contract", "bagged", "secured", "win", "awarded",
    "letter of award", "loa", "work order", "purchase order",
    "large order",

    # Strategy & Growth
    "acquisition", "merger", "amalgamation", "demerger",
    "joint venture", "mou", "partnership", "collaboration",
    "capacity expansion", "capex", "expansion", "new plant",
    "strategic", "stake sale", "stake purchase",

    # Fundraising
    "fundrais", "fund raising", "qip", "ncd", "fpo", "ipo",
    "preferential allotment", "allotment", "investment",
    "rights issue",

    # Leadership
    "appointment", "appointed", "resignation", "ceo", "md",
    "chairman", "director", "change in management",

    # Ratings & Debt
    "credit rating", "rating upgrade", "rating downgrade",
    "debt", "loan", "npa", "default",

    # Regulatory
    "sebi", "approval", "license", "clearance", "noc",
    "penalty", "fine", "notice", "litigation", "court",

    # Promoter
    "promoter", "pledge", "encumbrance",

    # Subsidiary
    "subsidiary", "associate", "incorporation",
]

# ── TRUE LOW SIGNAL: skip these ───────────────────────────────────
# Only include things that are GENUINELY noise — not BSE filings
LOW_SIGNAL_KEYWORDS = [
    "newspaper advertisement",
    "lost share certificate",
    "change of address",
    "change in registrar",
    "book closure",           # low signal unless combined with dividend
    "trading window",         # routine insider trading window notice
    "audio recording",        # just a recording notice
    "analyst meet",           # unless combined with results keyword
    "clarification on media", # routine clarification
    "corrigendum",            # correction to earlier filing — low priority
    "reminder",
    "intimation of board meeting",   # pre-meeting notice (outcome is high signal)
    # SEBI routine compliance filings — zero material impact
    "reg 74(5)",
    "regulation 74(5)",
    "regulation 74",
    "dematerialisation",
    "dematerialization",
    "rematerialisation",
    "rematerialization",
    "demat compliance",
    "compliance certificate",
    "compliance report",
    "annual secretarial",
    "secretarial compliance",
    "secretarial audit",
    "annual return",
    "corporate governance",
    "corporate governance report",
    "investor grievance",
    "investor complaint",
    "stakeholder relationship",
    "reconciliation of share capital",
    "related party transaction",
    "related party transactions",
    "vigil mechanism",
    "whistle blower",
    "code of conduct",
    "preservation of documents",
    "familiarisation programme",
    "no unpublished price sensitive",
    "no upsi",
    "upsi shared",
    "meetings with analysts",
    "meeting with analyst",
    "investor meet",
    "one-on-one meeting",
]



def is_high_signal(title: str) -> bool:
    """
    Returns True if this news title is worth sending as an alert.

    Priority order:
    1. BSE filing patterns → ALWAYS pass (exchange disclosures)
    2. Low signal patterns → skip (genuine noise)
    3. High signal keywords → pass
    4. Default → skip
    """
    if not title:
        return False

    t = title.lower()

    # 1. BSE filings always pass
    for pattern in BSE_FILING_PATTERNS:
        if pattern in t:
            return True

    # 2. True noise — skip
    # BUT only if no high-signal word overrides it
    has_high = any(kw in t for kw in HIGH_SIGNAL_KEYWORDS)
    if not has_high:
        for kw in LOW_SIGNAL_KEYWORDS:
            if kw in t:
                return False

    # 3. High signal keyword found
    if has_high:
        return True

    return False


def is_quality_source(title: str, url: str = "") -> bool:
    """Used by hourly_runner — combines source check + signal check."""
    LOW_QUALITY_DOMAINS = [
        "reddit.com", "quora.com", "youtube.com",
        "facebook.com", "twitter.com", "instagram.com",
    ]
    if url:
        for domain in LOW_QUALITY_DOMAINS:
            if domain in url.lower():
                return False
    return is_high_signal(title)


# ── TEST ──────────────────────────────────────────────────────────

if __name__ == "__main__":

    test_cases = [
        # Should PASS ✅
        ("LTM Ltd - 540005 - Announcement under Regulation 30 (LODR)-Press Release", True),
        ("Belrise Industries Ltd - 544405 - Belrise Industries Limited Has Submitted", True),
        ("Karnataka Bank Ltd - 532652 - Compliances-Reg.24(A)-Annual Secretarial",   True),
        ("TCS - Final Dividend Rs.31 per share announced",                            True),
        ("Data Patterns Q4 FY26 Results - Revenue up 31% YoY",                       True),
        ("Dredging Corp - New Chairman Appointed at Visakhapatnam Port",              True),
        ("Oklo Inc - BofA initiates buy rating on SMR model strength",                True),
        ("Company XYZ - Large Order Bagged Worth Rs.500 Cr",                         True),
        ("Investor Presentation Q4 FY26 - Earnings Call Highlights",                 True),

        # Should FAIL ❌
        ("Company XYZ - Newspaper Advertisement",                                    False),
        ("ABC Ltd - Trading Window Closure Notice",                                  False),
        ("XYZ Corp - Audio Recording of AGM available",                              False),
        ("Reminder - Submission of KYC documents",                                   False),
    ]

    print(f"{'TITLE':<70} {'EXPECTED':<10} {'GOT':<10} {'PASS?'}")
    print("-" * 105)

    passed = 0
    for title, expected in test_cases:
        result = is_high_signal(title)
        ok     = "✅" if result == expected else "❌ WRONG"
        if result == expected:
            passed += 1
        print(f"{title[:68]:<70} {str(expected):<10} {str(result):<10} {ok}")

    print(f"\n{passed}/{len(test_cases)} tests passed")