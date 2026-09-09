"""
nse_filings.py
--------------
Fetches corporate announcements from NSE India API.
Replaces BSE filings which are permanently blocked on cloud IPs.
"""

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
]

_cached_session = None
_cached_session_time = 0.0
_SESSION_TTL = 300


def _new_session() -> requests.Session:
    global _cached_session, _cached_session_time

    if _cached_session is not None and (time.time() - _cached_session_time) < _SESSION_TTL:
        return _cached_session

    session = requests.Session()
    session.headers.update({
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
    })
    try:
        session.get("https://www.nseindia.com", timeout=15)
        time.sleep(random.uniform(0.5, 1.0))
    except Exception:
        pass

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
    symbol, nse_symbol (for matching).
    """
    session = _new_session()

    today = datetime.now(IST).strftime("%d-%m-%Y")
    params = {
        "index": "equities",
        "from_date": today,
        "to_date": today,
    }

    filings = []
    watchlist_set = set(s.upper() for s in watchlist_symbols) if watchlist_symbols else None

    for attempt in range(3):
        try:
            r = session.get(NSE_API_URL, params=params, timeout=30)
            if r.status_code != 200:
                print(f"[NSE Filings] HTTP {r.status_code} (attempt {attempt+1}/3)")
                if attempt < 2:
                    time.sleep(random.uniform(2, 4))
                continue

            data = r.json()
            if not isinstance(data, list):
                print(f"[NSE Filings] Unexpected response type: {type(data)}")
                break

            print(f"[NSE Filings] {len(data)} announcements today")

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

            break

        except Exception as e:
            print(f"[NSE Filings] {type(e).__name__}: {e} (attempt {attempt+1}/3)")
            if attempt < 2:
                time.sleep(random.uniform(2, 4))
                global _cached_session
                _cached_session = None
                session = _new_session()

    if watchlist_set:
        print(f"[NSE Filings] {len(filings)} filings matched to watchlist")
    else:
        print(f"[NSE Filings] {len(filings)} total filings fetched")

    return filings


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
