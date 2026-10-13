"""
briefing_synthesizer.py
-----------------------
Turns a raw dump of the day's filings/news into a readable closing brief.

The old briefings just listed filing titles as links, which forced the reader
to open every one. This feeds the whole day's material to GPT-4.1 in a single
call and asks for a synthesised digest: what moved, what matters, what to
watch tomorrow.

One AI call per briefing (~2 per day), so cost impact is negligible.
Falls back to the caller's raw format if the call fails.
"""

import os
import json as _json
import requests
from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

MAX_TOKENS = 1800


SYSTEM_PROMPT = """You are a senior equity analyst writing the closing brief that a busy HNI investor reads if they missed the entire trading day. They should finish it knowing what actually happened and what it means — not a list of headlines.

OUTPUT FORMAT — follow exactly, using Telegram HTML (<b>bold</b> only, no markdown, no asterisks).

Do NOT write a title line, a date, or any index/market-level summary — the caller adds a header with exact index closing levels above your text. Your output starts directly at the first section heading below. Never mention Nifty, Bank Nifty, Sensex, S&P, Nasdaq, crude, gold, the dollar index or overall market direction; you are not given that data.

Use the section emojis exactly as written below (🔥 📌 👀). Do not substitute a country flag or any other emoji for them.

Put ONE BLANK LINE between every bullet, so each stock is visually separated. Bullets must never run together on consecutive lines.

🔥 <b>Key Movers</b> (sort by absolute % change, largest move first)
• <b>Stock</b> (+X.X%): What happened in one line and why it matters.

• <b>Stock</b> (-X.X%): What happened in one line and why it matters.

📌 <b>Important Corporate Updates</b>
• <b>Stock</b>: Short meaningful summary — say what the filing actually contains.

• <b>Stock</b>: Short meaningful summary.

👀 <b>Watch Tomorrow</b>
• Stock — the scheduled result / board meeting / event, only if the input actually names one

End your output after the last section. Do NOT write a takeaway, conclusion, summary line or any closing commentary.

Sections in square brackets above describe what to write — never reproduce the brackets or their wording in your output.

RULES:
- Write for someone who read nothing all day. Every bullet must carry information, never just restate a filing title. "Announcement under Regulation 30 (LODR)" tells the reader nothing — say what the announcement WAS. If the title genuinely doesn't reveal the content, describe the category plainly ("board meeting outcome — results approved") and move on.
- NEVER invent numbers, prices, percentages, dates or outcomes. Use only what is in the input. If revenue/profit figures are not given, do not state any.
- Percentages in Key Movers must come from the price data provided. If no price data is given, omit the Key Movers section entirely rather than guessing.
- If a section has no real content, OMIT THE ENTIRE SECTION — heading and all. Never print a heading with a placeholder bullet such as "[No major events]", "None today", "N/A" or square-bracket instructions. A missing section is correct; an empty one is a bug.
- If a price mover has NO filing or news in the input, write only the move and say plainly that no disclosure explains it — e.g. "fell 9.8%; no company announcement today". Do NOT pad it with context you were not given. You have no sector data, no peer data, no volume data, no index data and no analyst views, so never write "outperformed peers", "led the sector", "on heavy volume", "against a weak market" or similar. If several movers have no news, it is fine for several bullets to look alike — that is the honest picture.
- You MAY link a price move to same-day news as sequence ("fell 4.1%; announced a plant shutdown") — those facts are both given. You MAY NOT invent the market's interpretation of it. Banned unless a source actually says so: "raising supply concerns", "signalling investor confidence", "on optimism over", "amid worries about", "reflecting strong demand", and anything else that puts a motive or sentiment into investors' heads. State what happened; let the reader draw the conclusion.
- Merge multiple filings from the same company into ONE bullet.
- Prioritise ruthlessly: results, orders, M&A, capex, management change, regulatory action, dividends matter. Newspaper publications, LODR compliance notices, and routine intimations are noise — drop them unless nothing else exists.
- Cap Key Movers at 6 bullets and Corporate Updates at 8. Pick the most consequential.
- Keep the whole brief under 2500 characters. Tight, confident, no hedging, no filler adjectives.
- Plain factual tone. No investment advice, no "buy/sell" calls."""


def _call_openai(system_prompt: str, user_prompt: str) -> str:
    """Single GPT-4.1 call. Raises on failure so caller can fall back."""
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not set")

    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {OPENAI_API_KEY}",
            "Content-Type": "application/json; charset=utf-8",
        },
        data=_json.dumps({
            "model": "gpt-4.1",
            "max_tokens": MAX_TOKENS,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
        }, ensure_ascii=False).encode("utf-8"),
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def _format_movers(movers: dict) -> str:
    """movers: {key: {name, change_pct, price, ...}} → readable block."""
    if not movers:
        return ""
    rows = sorted(movers.values(), key=lambda m: abs(float(m.get("change", 0))), reverse=True)
    lines = []
    for m in rows[:15]:
        lines.append(f"- {m.get('name','?')}: {m.get('change_pct','?')}% (price {m.get('price','?')})")
    return "PRICE MOVES TODAY (sorted by |% change| descending — preserve this order in Key Movers):\n" + "\n".join(lines)


def _format_updates(stock_updates: dict) -> str:
    """stock_updates: {stock_name: [(emoji, title, link), ...]} → readable block."""
    if not stock_updates:
        return ""
    lines = []
    for stock_name, updates in stock_updates.items():
        lines.append(f"\n{stock_name}:")
        for item in updates[:6]:
            title = item[1] if len(item) > 1 else str(item)
            lines.append(f"  - {title}")
    return "FILINGS / NEWS TODAY:" + "\n".join(lines)


def synthesize_briefing(region: str, flag: str, date_str: str,
                        stock_updates: dict, movers: dict = None,
                        extra_context: str = "", title: str = "") -> str:
    """
    Returns a synthesised HTML brief, or raises if the AI call fails.

    region        e.g. "India" / "Global"
    flag          e.g. "🇮🇳" / "🌍"
    date_str      e.g. "29 Jul 2026"
    stock_updates {stock_name: [(emoji, title, link), ...]}
    movers        {key: {name, change_pct, price, change}} or None
    title         headline text, defaults to "<region> Closing Brief"
    """
    # No flag/title/date passed: the caller composes the header itself, and
    # feeding them here made the model swap the section emojis for the flag.
    blocks = [f"REGION: {region}"]

    movers_block = _format_movers(movers or {})
    if movers_block:
        blocks.append(movers_block)

    updates_block = _format_updates(stock_updates)
    if updates_block:
        blocks.append(updates_block)

    if extra_context:
        blocks.append(extra_context)

    user_prompt = "\n\n".join(blocks)
    return _call_openai(SYSTEM_PROMPT, user_prompt)
