"""
nse_filings.py
--------------
Fetches corporate announcements from NSE India API.
Replaces BSE filings which are permanently blocked on cloud IPs.

Uses the shared nse_session helper for cookie warmup + Tor fallback.
"""

import os
import json
import time
from datetime import datetime, timedelta, timezone

from app.fetchers.nse_session import nse_get, _get_direct

IST = timezone(timedelta(hours=5, minutes=30))

NSE_API_URL = "https://www.nseindia.com/api/corporate-announcements"

# ── Response cache (avoid duplicate API calls within same cycle) ─────────
_response_cache = None       # list of raw announcements
_response_cache_time = 0.0
_RESPONSE_CACHE_TTL = 600    # 10 minutes — filings don't change that fast


def _new_session():
    """Kept for results_calendar.py which imports this. Returns a warmed session."""
    return _get_direct(force=True)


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
    """Fetch announcements via nse_get (direct + Tor fallback)."""
    now = datetime.now(IST)
    params = {
        "index": "equities",
        "from_date": (now - timedelta(days=1)).strftime("%d-%m-%Y"),
        "to_date": now.strftime("%d-%m-%Y"),
    }

    r = nse_get(NSE_API_URL, params=params, timeout=30, label="NSE Filings")
    if r is None:
        _record_health(False, "all attempts failed (direct + Tor)")
        return None

    try:
        data = r.json()
    except Exception:
        _record_health(False, "invalid JSON response")
        return None

    if not isinstance(data, list):
        print(f"[NSE Filings] Unexpected response type: {type(data)}")
        _record_health(False, f"unexpected response ({type(data).__name__})")
        return None

    print(f"[NSE Filings] {len(data)} announcements today")
    _record_health(True)
    return data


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
