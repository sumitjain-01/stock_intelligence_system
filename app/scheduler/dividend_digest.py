"""
dividend_digest.py
------------------
Weekly dividend round-up for the Indian watchlist, sent Friday 5:00 PM IST.

Fetches declared dividends directly from NSE's corporate actions API
(structured data: symbol, amount, record date, ex-date). Filters to
stocks in the watchlist, deduplicates against a persistent log so the
same dividend is never sent twice.
"""

import os
import csv
import json
import asyncio
import requests
from pathlib import Path
from datetime import datetime, timedelta, timezone

from app.telegram.bot_sender import send_message, send_india

IST = timezone(timedelta(hours=5, minutes=30))
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
SENT_LOG = DATA_DIR / "sent_dividends.json"
WATCHLIST = Path(__file__).resolve().parent.parent.parent / "indian_watchlist.csv"

NSE_BASE = "https://www.nseindia.com"
NSE_CA_URL = NSE_BASE + "/api/corporates-corporateActions"
NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


def _load_watchlist_symbols() -> set:
    symbols = set()
    with open(WATCHLIST, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sym = row.get("symbol", "").strip()
            if sym:
                symbols.add(sym)
    return symbols


def _load_sent_log() -> dict:
    if SENT_LOG.exists():
        try:
            return json.loads(SENT_LOG.read_text())
        except Exception:
            return {}
    return {}


def _save_sent_log(log: dict):
    SENT_LOG.write_text(json.dumps(log, indent=2, ensure_ascii=False))


def _make_key(symbol: str, subject: str, rec_date: str) -> str:
    return f"{symbol}|{subject}|{rec_date}"


def _fetch_nse_dividends(days: int = 30) -> list:
    session = requests.Session()
    session.headers.update(NSE_HEADERS)
    session.get(NSE_BASE, timeout=10)

    now = datetime.now(IST)
    from_date = (now - timedelta(days=days)).strftime("%d-%m-%Y")
    to_date = now.strftime("%d-%m-%Y")

    params = {
        "index": "equities",
        "subject": "Dividend",
        "from_date": from_date,
        "to_date": to_date,
    }

    r = session.get(NSE_CA_URL, params=params, timeout=15)
    if r.status_code != 200:
        print(f"[Dividend] NSE API returned {r.status_code}")
        return []

    return r.json() if isinstance(r.json(), list) else []


def _clean_subject(subject: str) -> str:
    s = subject.strip()
    if s.startswith("Dividend - "):
        s = s[len("Dividend - "):]
    s = s.replace("Re ", "₹").replace("Rs ", "₹").replace("Rs. ", "₹")
    return s


def get_new_dividends(days: int = 30) -> list:
    symbols = _load_watchlist_symbols()
    all_divs = _fetch_nse_dividends(days)
    sent_log = _load_sent_log()

    new = []
    for d in all_divs:
        sym = d.get("symbol", "").strip()
        if sym not in symbols:
            continue

        subject = d.get("subject", "")
        rec_date = d.get("recDate", "-")
        ex_date = d.get("exDate", "-")
        company = d.get("comp", sym)

        key = _make_key(sym, subject, rec_date)
        if key in sent_log:
            continue

        new.append({
            "symbol": sym,
            "company": company,
            "subject": subject,
            "amount": _clean_subject(subject),
            "rec_date": rec_date,
            "ex_date": ex_date,
            "key": key,
        })

    return new


def format_dividend_message(dividends: list) -> str:
    now = datetime.now(IST)
    header = (
        f"💰 <b>Weekly Dividend Update</b>\n"
        f"📅 {now.strftime('%-d %b %Y')}\n"
    )

    if not dividends:
        return header + "\nNo new dividend announcements from your watchlist this week."

    blocks = []
    for d in dividends:
        block = (
            f"🏢 <b>{d['company']}</b> ({d['symbol']})\n"
            f"💰 {d['amount']}\n"
            f"📅 Record Date: {d['rec_date']}\n"
            f"📊 Ex-Date: {d['ex_date']}"
        )
        blocks.append(block)

    return header + "\n" + "\n\n".join(blocks)


def mark_as_sent(dividends: list):
    log = _load_sent_log()
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M")
    for d in dividends:
        log[d["key"]] = {"sent_at": now, "company": d["company"], "amount": d["amount"]}

    cutoff = (datetime.now(IST) - timedelta(days=120)).strftime("%Y-%m-%d")
    log = {k: v for k, v in log.items() if v.get("sent_at", "9999") >= cutoff}

    _save_sent_log(log)


async def send_weekly_dividend_digest(days: int = 30):
    print("\n💰 Generating weekly dividend digest...")

    try:
        new_divs = get_new_dividends(days)
    except Exception as e:
        print(f"  ⚠️  NSE dividend fetch failed: {e}")
        return

    print(f"  {len(new_divs)} new dividends from watchlist")

    msg = format_dividend_message(new_divs)
    await send_india(msg)

    if new_divs:
        mark_as_sent(new_divs)

    print("✅ Weekly dividend digest sent!")


if __name__ == "__main__":
    import sys
    try:
        from dotenv import load_dotenv
        load_dotenv(".env")
    except Exception:
        pass
    divs = get_new_dividends(days=30)
    msg = format_dividend_message(divs)
    print(msg)
    print(f"\n--- {len(divs)} new dividends found ---")
    if len(sys.argv) > 1 and sys.argv[1] == "send":
        asyncio.run(send_india(msg))
        if divs:
            mark_as_sent(divs)
