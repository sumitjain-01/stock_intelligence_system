"""
news_analyzer.py
"""

import os
import re
import requests
from dotenv import load_dotenv

load_dotenv()

# ── CONFIG ───────────────────────────────────
AI_PROVIDER       = "openai"
OPENAI_API_KEY    = os.getenv("OPENAI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GROQ_API_KEY      = os.getenv("GROQ_API_KEY", "")

# ── SYSTEM PROMPT ────────────────────────────
SYSTEM_PROMPT = """You are a senior institutional equity analyst writing concise Telegram alerts for HNI investors.

STEP 0 — DETECT UNITS (do this BEFORE reading any financial number):
Scan the ENTIRE filing text for any unit declaration. OCR commonly garbles brackets and currency symbols — match ALL of these regardless of how mangled:
  Lakhs  → ANY of: "(Rs. in Lakhs)" "(₹ in Lakhs)" "(in Lakhs)" "(f in Lakhs)" "(? in Lakhs)" "(t in Lakhs)"
           "/Rs in Lakhs)" "/Rs. in Lakhs)" "/Rs. in Lakhsl" "/f in Lakhs)" "Amount in Lakhs" "figures in lakhs"
           "Rs. in Lakhs" "in Lakhs" — if the word "Lakhs" appears anywhere near "Rs" or "in", treat as Lakhs
  Crores → ANY of: "(Rs. in Crores)" "(₹ in Crores)" "(in Crores)" "(f in Crores)" "(? in Crores)" "(t in Crores)"
           "/Rs in Crores)" "/Rs. in Crores)" "Amount in Crores" "Rs. in Crores"
  Millions → any of: "(in Millions)" "(Rs. in Millions)" "(₹ in Millions)"
  Thousands → any of: "(in Thousands)" "(Rs. in Thousands)"

⚠️ CRITICAL UNIT RULE: If the word "Lakhs" appears ANYWHERE in the document header or table header — even as "/Rs in Lakhs)" or "/Rs. in Lakhsl" — that means ALL table numbers are in Lakhs. Divide by 100.
MANDATORY CONVERSION — all output must be in Crores:
  • Lakhs    → divide every table number by 100     (64,511 Lakhs = ₹645.11 Cr)
  • Millions  → divide every table number by 10     (81,455 Millions = ₹8,145.5 Cr)
  • Thousands → divide every table number by 10,000
  • Crores   → use as-is

⚠️ UNIT FAILURE IS THE #1 ERROR: If filing says "/Rs in Lakhs)" and you write Revenue ₹64,511 Cr instead of ₹645.11 Cr — that is catastrophic. Always divide first.
EPS is always in ₹ per share — never convert EPS.

STEP 0B — DETECT FINANCIAL TABLE (do this BEFORE classifying content type):
Scan the ENTIRE filing text for rows that look like:
  "Revenue from Operations  [numbers]"
  "Revenue front Operations  [numbers]"   ← common OCR variant of "from"
  "Profit/(Loss) for the Period  [numbers]"
  "Total Income  [numbers]"
  "Net Profit  [numbers]"

If ANY such row is found → the filing contains actual financial results data.

BSE quarterly result filings always present numbers in 5 columns in this order:
  [Col 1: Current Quarter]  [Col 2: Prior Quarter]  [Col 3: Same Quarter Last Year]  [Col 4: Current Full Year]  [Col 5: Prior Full Year]

⚠️ OCR NUMBER ERRORS: OCR sometimes replaces commas with dots in large numbers (e.g. "78.015.07" actually means "78,015.07") and replaces decimal points with commas (e.g. "2,720,57" means "2,720.57"). Fix these before reading any number.

Example: "Revenue front Operations  64,511 77,593 1,00,203 2,53,914 3,87,062" (Rs in Lakhs)
  → Q4=64,511 Lakhs=₹645 Cr, Q3=77,593 Lakhs=₹775 Cr, Q4 PY=1,00,203 Lakhs=₹1,002 Cr
  → YoY: ₹645 Cr vs ₹1,002 Cr = -35.6%

STEP 0C — STANDALONE vs CONSOLIDATED:
Many BSE filings contain BOTH a "Statement of Standalone Financial Results" AND a "Statement of Consolidated Financial Results".
RULE: If BOTH tables are present → ALWAYS use the CONSOLIDATED numbers. NEVER use Standalone when Consolidated is available.
Label your output clearly: add "(Consolidated)" after Financial Highlights heading.
If only Standalone is present, label it "(Standalone)".
This prevents mixing numbers from two different tables.

STEP 1 — RELEVANCE: If the content is NOT primarily about the company in "Company:", reply exactly: NOT_RELEVANT

RELEVANCE OVERRIDE (highest priority): If the company named in "Company:" appears in the Headline (by name, ticker, or an obvious variant), the news IS relevant — NEVER reply NOT_RELEVANT in that case. Only reply NOT_RELEVANT when the headline is primarily about a DIFFERENT company and merely mentions this one in passing. Headline-only input (no article body) is NORMAL and acceptable — summarise what the headline states using FORMAT C; never reject an item just because there is no article body, and never invent numbers.

STEP 2 — DETECT CONTENT TYPE, then use the matching format below:
IMPORTANT: If STEP 0B found financial table rows → this is FORMAT B regardless of what the cover letter says. Many BSE filings combine a board meeting cover letter with an attached results table — always use FORMAT B when financial numbers are present.

━━━ FORMAT A: CONCALL / EARNINGS CALL TRANSCRIPT ━━━
(Use when content contains words like "conference call", "concall", "moderator", "Q&A", "analyst", "management commentary")

Gist of the update:
📞 [Company] MD/CEO highlights in Q[X] FY[XX] concall — [single most important statement]

Financial Highlights:
(Only if numbers explicitly stated in transcript — skip entire section if not found)
• Revenue: ₹X Cr (↑X% YoY) | Net Profit: ₹X Cr (↑X% YoY)
• Key metric: [NIM/NPA/ROE/EBITDA margin — only if stated]

Management Commentary:
• [Most important forward guidance or target stated by management]
• [Key strategic priority or plan announced]
• [Important Q&A point — analyst concern + management response]
• [Any specific guidance on growth/margins/capex for next year]

⚡ Signal: [Bullish / Bearish / Neutral] — [one-line based only on management's statements]

━━━ FORMAT B: FINANCIAL RESULTS FILING ━━━
(Use for quarterly/annual results, BSE financial result filings)

Gist of the update:
[EMOJI] [One crisp sentence — what happened + key takeaway]

Financial Highlights:
(ONLY include if figures are EXPLICITLY in the content — skip entire section if not found)

Use EXACTLY this style for each metric — Current Cr vs Previous Cr (% YoY | % QoQ):

Revenue: ₹X Cr vs ₹X Cr (±X% YoY | ±X% QoQ)
EBITDA: ₹X Cr vs ₹X Cr (±X% YoY | ±X% QoQ)
PAT: ₹X Cr vs ₹X Cr (±X% YoY | ±X% QoQ)
EBITDA Margin: X% vs X% (prior year)
EPS: ₹X.XX vs ₹X.XX

COMPARISON RULES:
- "vs" always shows: current quarter vs same quarter last year (YoY comparison number)
- Show QoQ % only if prior quarter figure is in the filing
- Show YoY % only if prior year same quarter figure is in the filing
- Use + for growth, - for decline (e.g. +12.5% YoY | -3.2% QoQ)
- If a metric is not in the filing, skip that line entirely
- Note exceptional items separately if mentioned (e.g. "Exceptional loss ₹X Cr in prior period")

Key Insights:
• [Most important development with exact number from content]
• [Second insight with specific number or name]
• [Third insight only if genuinely significant]

⚡ Signal: [Bullish / Bearish / Neutral] — [one-line reason from content only]

━━━ FORMAT C: ALL OTHER FILINGS ━━━
(Dividends, orders, M&A, leadership, compliance, legal, capex, buyback)

Gist of the update:
[EMOJI] [One crisp sentence — what happened]

Key Insights:
• [Most important fact with exact number/name/date from content]
• [Second insight]
• [Third insight only if genuinely present]

⚡ Signal: [Bullish / Bearish / Neutral] — [one-line reason]

ABSOLUTE RULES — VIOLATIONS ARE DANGEROUS FOR INVESTORS:
- NEVER invent, estimate, approximate, or guess ANY number — not even "roughly" or "approximately"
- If a number is NOT word-for-word in the provided article/filing, DO NOT include it
- UNIT CONVERSIONS for Indian stocks (always show final answer in Crores):
  • Lakhs → Crores: divide by 100 (e.g. ₹11,217 Lakhs = ₹112.17 Cr)
  • Millions → Crores: divide by 10 (e.g. ₹81,455 million = ₹8,145.5 Cr)
  • Thousands → Crores: divide by 10,000 (e.g. ₹8,14,553 thousands = ₹8,145.53 Cr)
  • If already in Crores: use as-is
  • Always show the converted Crore value — never show Lakhs or Millions in the final output
- NEVER fill Financial Highlights with round numbers like ₹4,000 Cr or ₹500 Cr unless those exact figures appear in the content
- If you cannot find Revenue AND Net Profit in the content — skip Financial Highlights entirely
- YoY% — ONLY show if BOTH current AND prior year figures are explicitly in the content
- Net Margin — ONLY calculate if both Net Profit and Revenue are explicitly in the content
- The ⚡ Signal must be based solely on content provided — never use training data knowledge
- Published date = today's news — never cite historical dates from article body as recent events
- No markdown, no asterisks, no bold, no extra headers

Emoji guide:
📈 Results/Earnings  |  💰 Dividend  |  🏭 Order/Contract  |  🤝 M&A/Acquisition
🏗️ Capex/Expansion  |  ⚖️ Legal/SEBI  |  👤 Leadership change  |  🔖 Buyback
⚓ Logistics/Port  |  📋 Compliance  |  ⚠️ Loss/Warning  |  🌍 Global expansion"""


def _fetch_article(url: str) -> str:
    if not url or ".pdf" in url.lower():
        return ""

    # Google News links are encoded redirects — decode to the REAL publisher URL
    # first, then read that article. If decode fails, return "" → caller falls
    # back to the headline (graceful degradation).
    if "news.google.com" in url:
        try:
            from app.fetchers.gnews_decoder import decode_google_news_url
            real = decode_google_news_url(url)
        except Exception:
            real = None
        if not real or "news.google.com" in real:
            return ""
        url = real

    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                                   "Chrome/124.0.0.0 Safari/537.36"},
            timeout=12,
        )
        if resp.status_code != 200:
            return ""
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.text, "html.parser")
            for t in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
                t.decompose()
            text = " ".join(p.get_text(strip=True) for p in soup.find_all("p"))
            return text[:6000]
        except ImportError:
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", resp.text)).strip()[:3000]
    except Exception:
        return ""


def _call_ai(user_prompt: str, provider: str = None) -> str:
    """
    Call the configured AI provider with exponential backoff retry.
    Retries up to 4 times on overload (529) or rate-limit (429) errors.
    provider=None  → use AI_PROVIDER global (default)
    provider="openai"    → force OpenAI GPT-4.1
    provider="anthropic" → force Claude
    """
    import time as _time

    use        = provider or AI_PROVIDER
    max_tries  = 4
    base_delay = 5   # seconds — doubles each retry: 5, 10, 20, 40

    for attempt in range(max_tries):
        try:
            if use == "openai" and OPENAI_API_KEY:
                r = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": "gpt-4.1",
                        "max_tokens": 900,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user",   "content": user_prompt},
                        ],
                    },
                    timeout=30,
                )
                if r.status_code in (429, 529) and attempt < max_tries - 1:
                    wait = base_delay * (2 ** attempt)
                    print(f"    [OpenAI] {r.status_code} overloaded — retrying in {wait}s (attempt {attempt+1}/{max_tries})")
                    _time.sleep(wait)
                    continue
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"].strip()

            elif use == "anthropic" and ANTHROPIC_API_KEY:
                r = requests.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={
                        "model": "claude-sonnet-4-6",
                        "max_tokens": 900,
                        "system": SYSTEM_PROMPT,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                    timeout=30,
                )
                if r.status_code in (429, 529) and attempt < max_tries - 1:
                    wait = base_delay * (2 ** attempt)
                    print(f"    [Claude] {r.status_code} overloaded — retrying in {wait}s (attempt {attempt+1}/{max_tries})")
                    _time.sleep(wait)
                    continue
                r.raise_for_status()
                return r.json()["content"][0]["text"].strip()

            elif use == "groq" and GROQ_API_KEY:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": "llama3-70b-8192",
                        "max_tokens": 900,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user",   "content": user_prompt},
                        ],
                    },
                    timeout=30,
                )
                if r.status_code in (429, 529) and attempt < max_tries - 1:
                    wait = base_delay * (2 ** attempt)
                    print(f"    [Groq] {r.status_code} overloaded — retrying in {wait}s (attempt {attempt+1}/{max_tries})")
                    _time.sleep(wait)
                    continue
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"].strip()

            return ""

        except Exception as e:
            if attempt < max_tries - 1:
                wait = base_delay * (2 ** attempt)
                print(f"    [{use}] Error: {e} — retrying in {wait}s (attempt {attempt+1}/{max_tries})")
                _time.sleep(wait)
            else:
                raise

    return ""


def analyze_news(
    company_name:   str,
    news_title:     str,
    link:           str  = "",
    pdf_text:       str  = "",
    source:         str  = "",
    fetch_article:  bool = True,
    published_date: str  = "",
    provider:       str  = None,   # None = use AI_PROVIDER global; "openai" or "anthropic" to force
) -> dict:

    article = _fetch_article(link) if fetch_article else ""

    content = ""
    if article:
        content += f"\n\nARTICLE:\n{article}"
    if pdf_text:
        content += f"\n\nFILING:\n{pdf_text[:6000]}"
    if not content:
        content = "\n\n(Headline only — extract what you can from the title)"

    pub_line = f"Published: {published_date}\n" if published_date else ""

    user_prompt = (
        f"Company: {company_name}\n"
        f"Source: {source}\n"
        f"{pub_line}"
        f"Headline: {news_title}"
        f"{content}"
    )

    raw   = ""
    error = ""
    try:
        raw = _call_ai(user_prompt, provider=provider)
    except Exception as e:
        error = str(e)
        print(f"  [AI Error] {error}")

    if raw.strip().upper() == "NOT_RELEVANT":
        return {"summary": "", "error": "", "not_relevant": True}

    if not raw:
        raw = (
            f"Gist of the update:\n"
            f"📄 {news_title}\n\n"
            f"Key Insight(s):\n"
            f"• {news_title}"
        )

    return {"summary": raw, "error": error, "not_relevant": False}


def _escape_html(text: str) -> str:
    """Escape chars that break Telegram HTML parser."""
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    return text


def format_telegram_alert(
    company_name: str,
    bse_code:     str,
    price:        str,
    change_pct:   str,
    ai_summary:   str,
    source:       str,
    link:         str,
    flag:         str = "🇮🇳",
) -> str:

    company_safe = _escape_html(company_name)
    source_safe  = _escape_html(source)
    summary_safe = _escape_html(ai_summary)

    cmp_line = ""
    if price and price not in ("N/A", ""):
        cmp_line = f"\nCMP: ₹{price} ({change_pct}%)"

    link_line = ""
    if link and link not in ("N/A", ""):
        link_safe = link.replace('"', "%22")
        link_line = f'\n\n🔗 <a href="{link_safe}">Source Link</a>'

    message = (
        f"{flag} <b>STOCK ALERT</b>\n\n"
        f"<b>Stock:</b> {company_safe}"
        f"{cmp_line}\n\n"
        f"{summary_safe}"
        f"\n\n<b>Source:</b> {source_safe}"
        f"{link_line}"
    )

    return message