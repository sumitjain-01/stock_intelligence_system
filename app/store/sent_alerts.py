"""
sent_alerts.py
--------------
Records every alert the bot actually sends, so the end-of-day brief can be
built from the day's own alerts instead of re-fetching the sources.

Why this exists:
  The EOD brief used to re-query BSE for the whole day's filings. That is
  wasteful (the bot already fetched, analysed and sent this material during
  the day) and fragile — BSE rate-limits the server, so the evening re-fetch
  can come back empty even though alerts went out fine at 11am.

  Recording at send time means the brief summarises exactly what the user
  actually received, costs nothing extra, and survives the source going down
  later in the day.

Storage: data/sent_alerts.json, keyed by IST date, pruned to KEEP_DAYS.
Never raises — a logging failure must never break an alert that already sent.
"""

import os
import json
import threading
from datetime import datetime, timedelta, timezone

STORE_FILE = "data/sent_alerts.json"
KEEP_DAYS = 10   # >7 so the Friday weekly dividend digest always covers Mon–Fri
IST = timezone(timedelta(hours=5, minutes=30))

_lock = threading.Lock()


def _today() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _load() -> dict:
    try:
        with open(STORE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _prune(store: dict) -> dict:
    cutoff = (datetime.now(IST) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    return {d: v for d, v in store.items() if d >= cutoff}


def record_alert(*, stock_name: str, title: str, summary: str = "",
                 source: str = "", link: str = "", region: str = "IN",
                 price: str = "", change_pct: str = "") -> None:
    """Append one sent alert to today's bucket. Silent on failure by design."""
    try:
        with _lock:
            os.makedirs("data", exist_ok=True)
            store = _prune(_load())
            store.setdefault(_today(), []).append({
                "stock":      stock_name,
                "title":      title,
                "summary":    summary,
                "source":     source,
                "link":       link,
                "region":     region,
                "price":      price,
                "change_pct": change_pct,
                "ts":         datetime.now(IST).strftime("%H:%M"),
            })
            tmp = STORE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(store, f, ensure_ascii=False)
            os.replace(tmp, STORE_FILE)   # atomic — never leaves a torn file
    except Exception as e:
        print(f"  [SentAlerts] record failed (ignored): {e}")


def get_todays_alerts(region: str = None) -> list:
    """All alerts sent today, optionally filtered to 'IN' or 'GLOBAL'."""
    try:
        rows = _load().get(_today(), [])
        return [r for r in rows if region is None or r.get("region") == region]
    except Exception as e:
        print(f"  [SentAlerts] read failed: {e}")
        return []


def count_today_for_stock(stock_name: str) -> int:
    """
    How many alerts this stock has already produced today. Backstop against
    one company flooding the feed: semantic dedup catches rewrites of the same
    story, but a stock genuinely in the news all day (an earnings week, a
    merger) can still generate many distinct stories. Deutsche Telekom
    produced 50 alerts in 5 days before this existed.
    """
    try:
        rows = _load().get(_today(), [])
        return sum(1 for r in rows if r.get("stock") == stock_name)
    except Exception:
        return 0


def get_alerts_since(days: int, region: str = None) -> list:
    """All alerts from the last `days` days (today inclusive), newest day last."""
    try:
        store = _load()
        cutoff = (datetime.now(IST) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        out = []
        for day in sorted(store.keys()):
            if day < cutoff:
                continue
            for r in store[day]:
                if region is None or r.get("region") == region:
                    out.append({**r, "date": day})
        return out
    except Exception as e:
        print(f"  [SentAlerts] read failed: {e}")
        return []


def as_stock_updates(alerts: list) -> dict:
    """
    Reshape into the {stock_name: [(emoji, title, link), ...]} form the
    briefing synthesiser already consumes. Prefers the AI summary written
    during the day over the raw headline, since it is already condensed.
    """
    out = {}
    for a in alerts:
        text = (a.get("summary") or "").strip() or a.get("title", "")
        text = " ".join(text.split())          # collapse newlines for the prompt
        out.setdefault(a.get("stock", "Unknown"), []).append(
            ("📋", text[:400], a.get("link", ""))
        )
    return out
