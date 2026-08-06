"""
dividend_digest.py
------------------
Weekly dividend round-up for the Indian watchlist, sent Friday 5:00 PM IST.

Built from the week's own alerts (data/sent_alerts.json) rather than a fresh
fetch. BSE's Corpaction API looked like the obvious source but it ignores
every parameter — scripcode, Fdate, TDate all have no effect and it only ever
returns the same ~10 rows of today's ex-dates, so it cannot answer "what did
MY companies announce THIS WEEK".

The bot already reads every BSE filing and news item during the week, and a
Reg-30 dividend filing normally states the record date in its body, which the
AI summary captures. So the material is already in the store; this just
extracts and formats it.

Record date is reported ONLY if it appears in the source text — never inferred
from the ex-date or the announcement date.
"""

import os
import json as _json
import asyncio
import requests
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

from app.store.sent_alerts import get_alerts_since
from app.telegram.bot_sender import send_message

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
IST = timezone(timedelta(hours=5, minutes=30))

# Cast the net wide here and let the AI discard false positives — missing a
# real dividend is worse than sending one extra item for the model to reject.
DIVIDEND_KEYWORDS = (
    "dividend", "record date", "book closure", "ex-date", "ex date",
    "interim div", "final div", "special div", "payout",
)

SYSTEM_PROMPT = """You extract dividend announcements from a week of stock alerts and output them in a fixed format.

For EVERY genuine dividend announcement in the input, output exactly this block:

🏢 <b>[company name]</b>
💰 <b>Dividend Announced</b> — [type and amount, e.g. "Final Dividend ₹2.50 per share"]
📅 <b>Record Date</b> — [date as stated in the input, e.g. "12 Aug 2026"]

The square brackets mark what to substitute — never print the brackets, and never
repeat the company name twice. Separate blocks with one blank line.

RULES:
- Output ONLY dividends. Discard anything else — results, board meetings, orders, ratings — even if the word "dividend" appears in passing (e.g. "board will consider a dividend" is NOT an announcement; a declared dividend is).
- "Board recommended/declared/approved a dividend of X" IS an announcement. "Board will meet to consider dividend" is NOT — drop it.
- NEVER invent or infer a record date. If the input does not state one, write exactly: Not disclosed
- Never infer a record date from an ex-date, a board meeting date, or the announcement date. Only a date the input explicitly calls the record date or book closure date.
- Use the amount exactly as given. If no amount is stated, write: Amount not disclosed
- Merge duplicates: if the same company's same dividend appears in several alerts, output it once, preferring the entry with the most detail.
- Write rupee amounts with the ₹ symbol even if the source says "Rs" — the number itself must never change.
- No preamble, no headings, no summary, no commentary — only the blocks.
- If there are no genuine dividend announcements at all, output exactly: NONE"""


def _call_openai(user_prompt: str) -> str:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not set")
    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {OPENAI_API_KEY}",
                 "Content-Type": "application/json; charset=utf-8"},
        data=_json.dumps({
            "model": "gpt-4.1",
            "max_tokens": 1500,
            "temperature": 0.1,      # extraction, not writing — keep it literal
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": user_prompt},
            ],
        }, ensure_ascii=False).encode("utf-8"),
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def _candidates(days: int = 7) -> list:
    """Alerts from the past `days` that mention anything dividend-shaped."""
    out = []
    for a in get_alerts_since(days, region="IN"):
        blob = f"{a.get('title','')} {a.get('summary','')}".lower()
        if any(k in blob for k in DIVIDEND_KEYWORDS):
            out.append(a)
    return out


async def send_weekly_dividend_digest(days: int = 7):
    print("\n💰 Generating weekly dividend digest...")

    today = datetime.now(IST)
    start = today - timedelta(days=days - 1)
    period = f"{start.strftime('%d %b')} – {today.strftime('%d %b %Y')}"
    header = f"💰 <b>Weekly Dividend Update</b>\n📅 {period}"

    cands = _candidates(days)
    print(f"  {len(cands)} dividend-related alerts in the last {days} days")

    if not cands:
        await send_message(f"{header}\n\nNo dividend announcements from your watchlist this week.")
        print("✅ Dividend digest sent (nothing to report)")
        return

    lines = []
    for a in cands:
        lines.append(
            f"\n[{a.get('date','')}] {a.get('stock','')}\n"
            f"  headline: {a.get('title','')}\n"
            f"  detail:   {' '.join((a.get('summary','') or '').split())[:700]}"
        )
    user_prompt = "ALERTS FROM THE PAST WEEK:\n" + "\n".join(lines)

    try:
        body = _call_openai(user_prompt)
    except Exception as e:
        print(f"  ⚠️  Dividend extraction failed: {e}")
        await send_message(
            f"{header}\n\n⚠️ Could not generate this week's dividend summary "
            f"({type(e).__name__}). Your alerts are unaffected."
        )
        return

    if body.strip().upper() == "NONE" or not body.strip():
        message = f"{header}\n\nNo dividend announcements from your watchlist this week."
    else:
        message = f"{header}\n\n{body.strip()}"

    await send_message(message)
    print("✅ Weekly dividend digest sent!")
