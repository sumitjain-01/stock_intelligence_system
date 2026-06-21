"""
duplicate_detector.py
---------------------
Prevents the same news from being sent ever again.
Articles are remembered permanently — no expiry.
"""

import os
import json
import re
import time
from datetime import date

SEEN_FILE        = "data/seen_news.json"
DAILY_CAP_FILE   = "data/daily_alert_caps.json"


def _load_seen() -> dict:
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(SEEN_FILE):
        return {}
    try:
        with open(SEEN_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_seen(seen: dict):
    os.makedirs("data", exist_ok=True)
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump(seen, f)
    except Exception as e:
        print(f"[Dedup] Save error: {e}")


def _normalize(title: str) -> str:
    t = title.lower().strip()
    t = re.sub(r"\b\d{6}\b", "", t)   # remove BSE codes
    t = re.sub(r"[^\w\s]", " ", t)    # strip punctuation
    t = re.sub(r"\s+", " ", t).strip()
    return t[:120]


def is_duplicate(title: str, ttl_hours: int = None, link: str = "") -> bool:
    """
    Returns True if this title OR PDF link was already seen before.
    Articles are remembered permanently — never repeat.
    ttl_hours parameter kept for compatibility but ignored.

    Link dedup: if the same PDF attachment URL was already processed
    (even with a different headline title), skip it — this prevents
    BSE filings that attach the same PDF under multiple headlines
    from generating multiple alerts.
    """
    seen = _load_seen()

    # ── Link-level dedup (PDF URL) ──────────────────────────────────
    if link and ".pdf" in link.lower():
        # Extract just the filename part as the key
        pdf_key = "pdf::" + link.strip().split("?")[0]   # strip query params
        if pdf_key in seen:
            return True
        # Will be saved below together with the title key

    # ── Title-level dedup ───────────────────────────────────────────
    key = _normalize(title)
    if key in seen:
        return True

    # Mark both as seen permanently
    ts = time.time()
    seen[key] = ts
    if link and ".pdf" in link.lower():
        pdf_key = "pdf::" + link.strip().split("?")[0]
        seen[pdf_key] = ts
    _save_seen(seen)
    return False


def _load_daily_caps() -> dict:
    os.makedirs("data", exist_ok=True)
    today = str(date.today())
    try:
        with open(DAILY_CAP_FILE) as f:
            data = json.load(f)
        if data.get("date") != today:
            return {"date": today, "counts": {}}
        return data
    except Exception:
        return {"date": today, "counts": {}}


def _save_daily_caps(data: dict):
    os.makedirs("data", exist_ok=True)
    try:
        with open(DAILY_CAP_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"[DailyCap] Save error: {e}")


def get_daily_alert_count(stock_name: str) -> int:
    """Returns how many alerts have been sent for this stock today."""
    data = _load_daily_caps()
    return data["counts"].get(stock_name, 0)


def increment_daily_alert_count(stock_name: str):
    """Increments today's alert count for this stock."""
    data = _load_daily_caps()
    data["counts"][stock_name] = data["counts"].get(stock_name, 0) + 1
    _save_daily_caps(data)


def clear_seen():
    """
    Clears all seen news.
    Run: python3 clear_duplicates.py
    """
    if os.path.exists(SEEN_FILE):
        os.remove(SEEN_FILE)
        print("[Dedup] Cleared all seen news")
    else:
        print("[Dedup] Nothing to clear")