"""
nse_filings.py
--------------
Fetches corporate announcements from NSE India API.
Replaces BSE filings which are permanently blocked on cloud IPs.

Anti-detection: randomised UA/headers, long session TTL, response caching
to minimise API calls, randomised delays between retries.
"""

import os
import json
import requests
import time
import random
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

NSE_API_URL = "https://www.nseindia.com/api/corporate-announcements"

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]

_ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-IN,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,hi;q=0.8",
]

# ── Session cache (reuse same session across cycles) ─────────────────────
_cached_session = None
_cached_session_time = 0.0
_SESSION_TTL = 900  # 15 minutes — longer TTL = fewer new sessions

# ── Response cache (avoid duplicate API calls within same cycle) ─────────
_response_cache = None       # list of raw announcements
_response_cache_time = 0.0
_RESPONSE_CACHE_TTL = 600    # 10 minutes — filings don't change that fast


def _new_session() -> requests.Session:
    global _cached_session, _cached_session_time

    if _cached_session is not None and (time.time() - _cached_session_time) < _SESSION_TTL:
        return _cached_session

    session = requests.Session()
    session.headers.update({
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": random.choice(_ACCEPT_LANGUAGES),
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
    })

    _cached_session = session
    _cached_session_time = time.time()
    return session


def fetch_nse_filings(watchlist_symbols: list = None) -> list:
    """
    Fetch today's corporate announcements from NSE.

    Parameters
    ----------
    watchlist_symbols : list of NSE symbols (e.g. ["CAMS", "DIXON"]).
                        If provided, only return filings for these symbols.

    Returns
    -------
    list of dicts with keys: company_name, title, link, bse_code (empty),
    symbol.
    """
    global _response_cache, _response_cache_time

    # Return cached response if fresh enough
    if _response_cache is not None and (time.time() - _response_cache_time) < _RESPONSE_CACHE_TTL:
        data = _response_cache
        print(f"[NSE Filings] {len(data)} announcements (cached)")
    else:
        data = _fetch_from_api()
        if data is not None:
            _response_cache = data
            _response_cache_time = time.time()
        else:
            data = []

    filings = []
    watchlist_set = set(s.upper() for s in watchlist_symbols) if watchlist_symbols else None

    for item in data:
        symbol = str(item.get("symbol", "")).strip().upper()
        company = str(item.get("sm_name", "")).strip()
        desc = str(item.get("desc", "")).strip()
        detail = str(item.get("attchmntText", "")).strip()
        attachment = str(item.get("attchmntFile", "")).strip()

        if not symbol or not company:
            continue

        if watchlist_set and symbol not in watchlist_set:
            continue

        title = detail if detail else desc
        link = attachment if attachment else ""

        filings.append({
            "company_name": company,
            "title": title,
            "link": link,
            "bse_code": "",
            "symbol": symbol,
        })

    if watchlist_set:
        print(f"[NSE Filings] {len(filings)} filings matched to watchlist")
    else:
        print(f"[NSE Filings] {len(filings)} total filings fetched")

    return filings


HEALTH_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "nse_health.json")


def _record_health(ok: bool, error: str = ""):
    """Read by watchdog.py, which warns on Telegram if NSE keeps refusing us."""
    try:
        try:
            with open(HEALTH_FILE) as f:
                h = json.load(f)
        except Exception:
            h = {}
        now = datetime.now(IST).isoformat(timespec="seconds")
        if ok:
            h.update({"consecutive_failures": 0, "last_ok": now})
        else:
            h["consecutive_failures"] = h.get("consecutive_failures", 0) + 1
            h.update({"last_error": error[:200], "last_error_at": now})
        os.makedirs(os.path.dirname(HEALTH_FILE), exist_ok=True)
        tmp = HEALTH_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(h, f)
        os.replace(tmp, HEALTH_FILE)
    except Exception as e:
        print(f"[NSE Filings] health record failed (ignored): {e}")


def _fetch_from_api() -> list | None:
    """Single API call with retries. Returns list of announcements or None."""
    global _cached_session

    session = _new_session()
    now = datetime.now(IST)
    # From yesterday: the bot sleeps midnight–6:30 AM, so late-night filings
    # would otherwise never be seen. Already-sent ones are caught by dedup.
    params = {
        "index": "equities",
        "from_date": (now - timedelta(days=1)).strftime("%d-%m-%Y"),
        "to_date": now.strftime("%d-%m-%Y"),
    }

    last_err = ""
    for attempt in range(3):
        try:
            # Randomised delay before request (looks more human)
            if attempt > 0:
                time.sleep(random.uniform(3, 6) * attempt)

            r = session.get(NSE_API_URL, params=params, timeout=30)

            if r.status_code != 200:
                print(f"[NSE Filings] HTTP {r.status_code} (attempt {attempt+1}/3)")
                last_err = f"HTTP {r.status_code}"
                _cached_session = None
                session = _new_session()
                continue

            data = r.json()
            if not isinstance(data, list):
                print(f"[NSE Filings] Unexpected response type: {type(data)}")
                _record_health(False, f"unexpected response ({type(data).__name__})")
                return None

            print(f"[NSE Filings] {len(data)} announcements today")
            _record_health(True)
            return data

        except Exception as e:
            print(f"[NSE Filings] {type(e).__name__}: {e} (attempt {attempt+1}/3)")
            last_err = type(e).__name__
            _cached_session = None
            session = _new_session()

    _record_health(False, last_err or "unknown error")
    return None


if __name__ == "__main__":
    print("=" * 55)
    print("TEST: Fetch today's NSE filings")
    print("=" * 55)

    all_filings = fetch_nse_filings()
    print(f"\nTotal: {len(all_filings)}")
    for f in all_filings[:10]:
        print(f"  [{f['symbol']}] {f['title'][:70]}")

    print("\n" + "=" * 55)
    print("TEST: Filter to watchlist")
    print("=" * 55)
    matched = fetch_nse_filings(watchlist_symbols=["CAMS", "DIXON", "KIRIINDUS", "IRCTC"])
    print(f"\nMatched: {len(matched)}")
    for f in matched:
        print(f"  [{f['symbol']}] {f['title'][:70]}")
