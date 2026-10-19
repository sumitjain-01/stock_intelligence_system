"""
dividend_digest.py
------------------
Dividend updates for the Indian watchlist. Runs every evening (Mon–Sat 7:00 PM
IST) and sends a message only when a dividend is newly confirmed.

Two sources, because neither is complete on its own:
  1. NSE corporate actions — structured and authoritative, but it lags: a
     dividend declared with results often isn't listed until days later. The
     `subject=Dividend` filter also silently excludes "Interim Dividend", so we
     fetch every action in the window and filter on the subject text ourselves.
  2. The week's NSE exchange filings (results outcomes, press releases) —
     catches declarations immediately; AI extracts amount + record date. News
     articles are excluded: they routinely re-run last year's dividends.

Only complete records (amount AND record date) are sent. A declaration whose
record date isn't known yet is held in data/pending_dividends.json and sent on
a later run once NSE or a filing supplies it. Each dividend is sent once,
keyed by symbol + per-share amount.
"""

import os
import re
import json
import asyncio
import requests
from pathlib import Path
from datetime import datetime, timedelta, timezone

from app.telegram.bot_sender import send_india

IST = timezone(timedelta(hours=5, minutes=30))
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
SENT_LOG = DATA_DIR / "sent_dividends.json"
PENDING = DATA_DIR / "pending_dividends.json"

NSE_BASE = "https://www.nseindia.com"
NSE_CA_URL = NSE_BASE + "/api/corporates-corporateActions"
NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}
DIVIDEND_KEYWORDS = ("dividend", "record date", "book closure")

EXTRACT_PROMPT = """You read stock alerts from Indian companies and extract DECLARED dividends.

Return JSON: {"dividends": [{"stock": "<stock name exactly as given>", "type": "Interim|Final|Special", "amount": <rupees per share as a number>, "record_date": "<DD-Mon-YYYY or null>", "evidence": "<short quote from the alert showing the board declared it>"}]}

Rules:
- Only a dividend that the alert itself reports as NEWLY declared, approved or recommended by the board in that filing or on that date. "Board will consider a dividend" is NOT a declaration.
- Ignore past or historical dividends, dividend history, yield discussions, previews ("results on Oct 31, dividend expected"), stock-tips articles and market round-ups that only mention a company's earlier dividend.
- Prefer company exchange filings and press releases. A news article counts only if it reports the board's decision made that day.
- amount must be per share in rupees, exactly as stated. If no per-share amount is stated, skip that item.
- record_date only if the text explicitly calls it the record date. Never infer it from an ex-date, payment date or meeting date. Otherwise null.
- One entry per company per dividend; merge duplicates.
- If there are none, return {"dividends": []}."""


# ── storage ─────────────────────────────────────────────────────────────

def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _write(path: Path, d: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    os.replace(tmp, path)


def _amount(text) -> str:
    m = re.search(r"(\d+(?:\.\d+)?)", str(text or "").replace(",", ""))
    return f"{float(m.group(1)):g}" if m else ""


def _key(symbol: str, amount: str) -> str:
    return f"{symbol}|{amount}"


def _already_sent(log: dict, symbol: str, amount: str) -> bool:
    if _key(symbol, amount) in log:
        return True
    # Older entries were keyed "SYMBOL|<NSE subject>|<record date>"
    return any(k.startswith(symbol + "|") and _amount(k.split("|")[1]) == amount for k in log)


# ── sources ─────────────────────────────────────────────────────────────

def _watchlist() -> dict:
    from app.store.watchlist import load_indian_watchlist
    return {str(r.get("symbol", "")).strip(): str(r.get("name", "")).strip()
            for r in load_indian_watchlist() if str(r.get("symbol", "")).strip()}


def _fetch_nse(symbols: set) -> list:
    s = requests.Session()
    s.headers.update(NSE_HEADERS)
    s.get(NSE_BASE, timeout=10)
    now = datetime.now(IST)
    r = s.get(NSE_CA_URL, timeout=20, params={
        "index": "equities",
        "from_date": (now - timedelta(days=30)).strftime("%d-%m-%Y"),
        "to_date": (now + timedelta(days=90)).strftime("%d-%m-%Y"),
    })
    if r.status_code != 200:
        raise RuntimeError(f"NSE corporate actions HTTP {r.status_code}")
    out = []
    for d in r.json() if isinstance(r.json(), list) else []:
        sym, subj = str(d.get("symbol", "")).strip(), str(d.get("subject", ""))
        if sym not in symbols or "dividend" not in subj.lower():
            continue
        rec = d.get("recDate") or "-"
        out.append({
            "symbol": sym, "company": d.get("comp") or sym,
            "type": "Interim" if "interim" in subj.lower() else "Special" if "special" in subj.lower() else "Final",
            "amount": _amount(subj), "rec_date": rec if rec != "-" else "",
            "ex_date": d.get("exDate") if d.get("exDate") not in (None, "-") else "",
            "source": "NSE corporate actions",
        })
    return [d for d in out if d["amount"]]


def _from_alerts(wl: dict, days: int = 10) -> list:
    from app.store.sent_alerts import get_alerts_since
    name_to_sym = {v: k for k, v in wl.items()}
    cands = [a for a in get_alerts_since(days, region="IN")
             if a.get("stock") in name_to_sym
             and "nse" in str(a.get("source", "")).lower()   # exchange filings only — news recycles old dividends
             and any(k in f"{a.get('title','')} {a.get('summary','')}".lower() for k in DIVIDEND_KEYWORDS)]
    if not cands:
        return []
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        print("  ⚠️  No OPENAI_API_KEY — skipping filing-based dividend extraction")
        return []
    body = "\n".join(
        f"\n[{a.get('date','')}] {a['stock']}\n  headline: {a.get('title','')}\n"
        f"  detail: {' '.join((a.get('summary') or '').split())[:900]}" for a in cands[:60])
    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json; charset=utf-8"},
        data=json.dumps({
            "model": "gpt-4.1", "temperature": 0, "max_tokens": 1500,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": EXTRACT_PROMPT},
                         {"role": "user", "content": "ALERTS:\n" + body}],
        }, ensure_ascii=False).encode("utf-8"),
        timeout=90,
    )
    r.raise_for_status()
    items = json.loads(r.json()["choices"][0]["message"]["content"]).get("dividends", [])
    out = []
    for it in items:
        sym = name_to_sym.get(str(it.get("stock", "")).strip())
        amt = _amount(it.get("amount"))
        if not sym or not amt:
            continue
        if not str(it.get("evidence", "")).strip():
            continue
        rec = str(it.get("record_date") or "").strip()
        out.append({"symbol": sym, "company": wl[sym], "type": str(it.get("type") or "Dividend").title(),
                    "amount": amt, "rec_date": "" if rec.lower() in ("", "null", "none") else rec,
                    "ex_date": "", "source": "company filing / news"})
    return out


# ── merge ───────────────────────────────────────────────────────────────

def collect() -> tuple:
    """Returns (ready_to_send, still_pending). Updates the pending store."""
    wl = _watchlist()
    sent = _read(SENT_LOG)
    pending = _read(PENDING)

    found = {}
    for d in _fetch_nse(set(wl)):                    # NSE first: authoritative dates
        found.setdefault(_key(d["symbol"], d["amount"]), d)
    try:
        filings = _from_alerts(wl)
    except Exception as e:
        print(f"  ⚠️  Filing-based extraction failed ({type(e).__name__}) — using NSE only")
        filings = []
    for d in filings:
        k = _key(d["symbol"], d["amount"])
        if k in found:
            found[k]["rec_date"] = found[k]["rec_date"] or d["rec_date"]
        else:
            found[k] = d
    for k, p in pending.items():                     # carry forward held items
        if k in found:
            found[k]["rec_date"] = found[k]["rec_date"] or p.get("rec_date", "")
        else:
            found[k] = p

    ready, held = [], {}
    today = datetime.now(IST).strftime("%Y-%m-%d")
    for k, d in found.items():
        if _already_sent(sent, d["symbol"], d["amount"]):
            continue
        if d["rec_date"]:
            ready.append(d)
        else:
            d.setdefault("first_seen", pending.get(k, {}).get("first_seen", today))
            if d["first_seen"] >= (datetime.now(IST) - timedelta(days=45)).strftime("%Y-%m-%d"):
                held[k] = d
    _write(PENDING, held)
    return sorted(ready, key=lambda d: d["company"]), list(held.values())


def format_message(ready: list, held: list) -> str:
    now = datetime.now(IST)
    lines = [f"💰 <b>Dividend Update</b>", f"📅 {now.strftime('%-d %b %Y')}", ""]
    if not ready:
        lines.append("No new dividends with a confirmed record date from your watchlist.")
    for d in ready:
        lines += [f"🏢 <b>{d['company']}</b> ({d['symbol']})",
                  f"💰 {d['type']} Dividend — ₹{d['amount']} per share",
                  f"📅 Record Date: {d['rec_date']}"]
        if d.get("ex_date"):
            lines.append(f"📊 Ex-Date: {d['ex_date']}")
        lines.append("")
    if held:
        names = ", ".join(sorted(d["symbol"] for d in held))
        lines.append(f"⏳ Declared, record date not announced yet: {names} — full details will follow once announced.")
    return "\n".join(lines).strip()


def mark_as_sent(dividends: list):
    log = _read(SENT_LOG)
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M")
    for d in dividends:
        log[_key(d["symbol"], d["amount"])] = {
            "sent_at": now, "symbol": d["symbol"], "company": d["company"], "type": d.get("type", ""),
            "amount": d["amount"], "rec_date": d["rec_date"], "ex_date": d.get("ex_date", ""),
            "source": d.get("source", "")}
    _write(SENT_LOG, log)   # kept permanently — it is the dashboard's dividend history


async def send_weekly_dividend_digest():
    print("\n💰 Checking for new dividends...")
    try:
        ready, held = collect()
    except Exception as e:
        print(f"  ⚠️  Dividend collection failed: {type(e).__name__}: {e}")
        raise
    print(f"  {len(ready)} ready, {len(held)} awaiting record date")
    if not ready:
        print("✅ Nothing new — no message sent")
        return
    ok = await send_india(format_message(ready, held))
    if ok is False:
        raise RuntimeError("Dividend digest delivery failed")
    mark_as_sent(ready)
    print("✅ Dividend update sent!")


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv
    load_dotenv(".env")
    if len(sys.argv) > 1 and sys.argv[1] == "send":
        asyncio.run(send_weekly_dividend_digest())
    else:
        r, h = collect()
        print(format_message(r, h))
