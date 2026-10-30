"""
results_calendar.py
-------------------
NSE event calendar (board meetings to approve financial results), plus a
tracker that checks each watchlist company's results date against the alerts
the bot actually sent.

Why: in Oct 2026 results for IREDA and Solara never reached Telegram and nobody
noticed for days. This makes a missed result visible the same evening.

Endpoint, observed 2026-10-30 (works from the Oracle server, no cookies needed):
  GET https://www.nseindia.com/api/event-calendar?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY
  -> [{"symbol","company","purpose":"Financial Results/Dividend","bm_desc","date":"16-Oct-2026"}, ...]

Cached to data/results_calendar.json for 6 hours (one NSE call per refresh),
so a failed fetch shows the last known calendar instead of nothing. Deliberately
does not touch data/nse_health.json — the filings endpoint stays the canary.
"""

import os
import re
import json
import time
from datetime import datetime, timedelta, timezone

from app.fetchers.nse_filings import _new_session

IST = timezone(timedelta(hours=5, minutes=30))
CACHE_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "results_calendar.json")
CACHE_TTL = 6 * 3600
URL = "https://www.nseindia.com/api/event-calendar"

LOOKBACK_DAYS = 30    # sent_alerts.json keeps 35 days, so older dates can't be checked
AHEAD_DAYS = 45
MATCH_DAYS = 3        # results alert counts if sent on the meeting day or up to 3 days after

# A filing that IS the results, not the notice of the meeting that will approve them
_FILING_RESULT = re.compile(r"financial (result|statement)", re.I)
_NOT_RESULT = re.compile(r"board meeting|intimat|to consider|newspaper|trading window", re.I)
_NEWS_RESULT = re.compile(r"\bq[1-4]\b.*\b(result|profit|loss|revenue|earnings)|\bnet profit\b|\bresults?\b.*\b(profit|loss|revenue)", re.I)


def _read_cache() -> dict:
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def fetch_results_calendar(force: bool = False) -> dict:
    """{"events": [...], "fetched_at": "...", "live": bool, "error": str} — never raises."""
    cache = _read_cache()
    if not force and cache.get("events") and time.time() - cache.get("ts", 0) < CACHE_TTL:
        return {**cache, "live": True, "error": ""}
    now = datetime.now(IST)
    try:
        s = _new_session()
        r = s.get(URL, timeout=30, params={
            "index": "equities",
            "from_date": (now - timedelta(days=LOOKBACK_DAYS)).strftime("%d-%m-%Y"),
            "to_date": (now + timedelta(days=AHEAD_DAYS)).strftime("%d-%m-%Y"),
        }, headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-event-calendar"})
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        rows = r.json()
        if not isinstance(rows, list):
            raise RuntimeError(f"unexpected response ({type(rows).__name__})")
        events = []
        for x in rows:
            if "financial results" not in str(x.get("purpose", "")).lower():
                continue
            try:
                d = datetime.strptime(x["date"], "%d-%b-%Y").strftime("%Y-%m-%d")
            except Exception:
                continue
            events.append({"symbol": x.get("symbol", ""), "date": d, "purpose": x.get("purpose", "")})
        cache = {"events": events, "ts": time.time(), "fetched_at": now.strftime("%-d %b, %-I:%M %p")}
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cache, f)
        os.replace(tmp, CACHE_FILE)
        return {**cache, "live": True, "error": ""}
    except Exception as e:
        return {**cache, "events": cache.get("events", []), "live": False, "error": f"{type(e).__name__}: {e}"[:120]}


def _clock(day: str, ts: str) -> str:
    try:
        return datetime.strptime(f"{day} {ts}", "%Y-%m-%d %H:%M").strftime("%-d %b, %-I:%M %p")
    except Exception:
        return day


def build_tracker(watchlist: list, alerts_by_day: dict, calendar: dict) -> dict:
    """One row per Indian watchlist company with its results date and whether an alert went out."""
    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    by_symbol = {}
    for ev in calendar.get("events", []):
        by_symbol.setdefault(ev["symbol"], []).append(ev)

    rows, no_date = [], []
    for w in watchlist:
        sym, name = (w.get("symbol") or "").strip(), w.get("name", "")
        evs = sorted(by_symbol.get(sym, []), key=lambda e: e["date"])
        if not evs:
            no_date.append(name)
            continue
        past = [e for e in evs if e["date"] <= today]
        ev = past[-1] if past else evs[0]          # latest meeting so far, else the next one
        row = {"company": name, "symbol": sym, "date": ev["date"],
               "dividend": "dividend" in ev["purpose"].lower()}

        filing = news = None
        start = datetime.strptime(ev["date"], "%Y-%m-%d")
        for i in range(MATCH_DAYS + 1):
            day = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            for a in alerts_by_day.get(day, []):
                if a.get("stock") != name:
                    continue
                title = a.get("title", "")
                hit = {"title": title, "when": _clock(day, a.get("ts", "")), "link": a.get("link", "")}
                if a.get("source") == "NSE Filing" and _FILING_RESULT.search(title) and not _NOT_RESULT.search(title):
                    filing = filing or hit
                elif _NEWS_RESULT.search(title):
                    news = news or hit
            if filing:
                break

        if filing:
            row.update(status="done", detail="Results alert sent", alert=filing)
        elif ev["date"] > today:
            row.update(status="upcoming", detail="Coming up")
        elif ev["date"] == today:
            row.update(status="today", detail="Results usually arrive by evening",
                       alert=news)
        elif news:
            row.update(status="news", detail="Only news coverage — no results filing alert", alert=news)
        else:
            row.update(status="missed", detail="No results alert after the meeting")
        rows.append(row)

    order = {"missed": 0, "news": 1, "today": 2, "upcoming": 3, "done": 4}
    open_rows = sorted((r for r in rows if r["status"] != "done"), key=lambda r: (order[r["status"]], r["date"]))
    done = sorted((r for r in rows if r["status"] == "done"), key=lambda r: r["date"], reverse=True)
    rows = open_rows + done                     # problems first, then upcoming, then reported (newest first)
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in order}
    return {"rows": rows, "no_date": sorted(no_date), "counts": counts,
            "fetched_at": calendar.get("fetched_at", ""), "live": calendar.get("live", False),
            "error": calendar.get("error", "")}


if __name__ == "__main__":
    from app.store.watchlist import load_indian_watchlist
    from app.store.sent_alerts import STORE_FILE
    cal = fetch_results_calendar(force=True)
    with open(STORE_FILE) as f:
        store = json.load(f)
    t = build_tracker(load_indian_watchlist(), store, cal)
    print("calendar:", len(cal.get("events", [])), "events", cal.get("error", ""))
    print("counts:", t["counts"], "| no date:", len(t["no_date"]))
    for r in t["rows"]:
        print(f"{r['status']:8} {r['date']} {r['symbol']:12} {(r.get('alert') or {}).get('title', '')[:70]}")
