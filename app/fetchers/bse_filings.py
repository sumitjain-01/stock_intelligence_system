"""
bse_filings.py
--------------
Fetches BSE corporate announcements/filings.

BUG FIXED:
  SCRIP_CD from BSE API sometimes returns as float (e.g. 532652.0)
  which str() converts to "532652.0" — never matches watchlist "532652".
  Fix: strip trailing ".0" after conversion.
"""

import requests
import time
import random


BSE_HOME    = "https://www.bseindia.com"
BSE_FILINGS_PAGE = "https://www.bseindia.com/corporates/ann.html"
BSE_API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"

# ── UA rotation ──────────────────────────────────────────────────────────
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

_ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-IN,en;q=0.9",
    "en-US,en;q=0.9,hi;q=0.8",
    "en-GB,en-US;q=0.9,en;q=0.8",
]

# ── Cached session (persists across cycles, 10-min TTL) ──────────────────
_cached_session = None          # requests.Session or None
_cached_session_time = 0.0      # time.time() when created
_SESSION_TTL = 600              # 10 minutes


def _build_headers() -> dict:
    """Return browser headers with a randomised UA and Accept-Language."""
    return {
        "User-Agent":       random.choice(_USER_AGENTS),
        "Accept":           "application/json, text/plain, */*",
        "Accept-Language":  random.choice(_ACCEPT_LANGUAGES),
        "Accept-Encoding":  "gzip, deflate, br",
        "Connection":       "keep-alive",
        "sec-fetch-dest":   "empty",
        "sec-fetch-mode":   "cors",
        "sec-fetch-site":   "same-site",
        "Referer":          BSE_FILINGS_PAGE,
        "Origin":           BSE_HOME,
    }


def _clean_bse_code(raw) -> str:
    """
    THE FIX:
    BSE API returns SCRIP_CD as int, float, or string.
    Examples seen in the wild:
        532652    → int    → "532652"   ✅
        532652.0  → float  → "532652.0" ❌ → fix to "532652"
        "532652"  → str    → "532652"   ✅
        "0"       → bad data → ""
    """
    if raw is None:
        return ""
    # Convert to string first
    code = str(raw).strip()
    # Remove float suffix — "532652.0" → "532652"
    if "." in code:
        code = code.split(".")[0]
    # Remove leading zeros that don't belong (BSE codes are 6 digits, no leading 0)
    code = code.lstrip("0") if len(code) > 6 else code
    # Sanity check — BSE codes are 5-6 digits
    if not code.isdigit():
        return ""
    return code


def _new_session() -> requests.Session:
    """
    Fresh session warmed on BSE homepage + announcements page.

    Cookie warming: visit homepage first, then the announcements page, so the
    session picks up all cookies and BSE sees a proper Referer chain.
    """
    global _cached_session, _cached_session_time

    # Reuse cached session if still fresh
    if _cached_session is not None and (time.time() - _cached_session_time) < _SESSION_TTL:
        return _cached_session

    session = requests.Session()
    session.headers.update(_build_headers())
    try:
        # Step 1: homepage — sets initial cookies
        session.get(BSE_HOME, timeout=15)
        time.sleep(random.uniform(0.5, 1.5))

        # Step 2: announcements page — sets Referer chain + more cookies
        session.get(BSE_FILINGS_PAGE, timeout=15)
        time.sleep(random.uniform(0.5, 1.5))
    except Exception:
        pass

    _cached_session = session
    _cached_session_time = time.time()
    return session


def _fetch_page(session, params, page, tries=3):
    """
    Fetch one page, retrying on timeouts AND on silent throttling.

    BSE rate-limits cloud IPs by returning an empty HTTP 200 rather than an
    error, so "no rows" is indistinguishable from "throttled" at the response
    level. We therefore retry empty pages too, on a fresh session, and only
    treat empty as genuine after the retries are exhausted.

    Returns (rows, total_rowcount, session). rows is None if the page failed.
    """
    p = dict(params)
    p["pageno"] = page

    for attempt in range(tries):
        try:
            r = session.get(BSE_API_URL, params=p, timeout=30)
            if r.status_code != 200:
                print(f"[BSE Filings] Page {page}: HTTP {r.status_code} (attempt {attempt+1}/{tries})")
            else:
                data = r.json()
                rows = data.get("Table", []) or []
                total = 0
                try:
                    total = int(data.get("Table1", [{}])[0].get("ROWCNT", 0) or 0)
                except Exception:
                    pass

                # BSE blocks cloud IPs by returning HTTP 200 with a content-free
                # stub — typically one row with no NEWSSUB and no ROWCNT — rather
                # than an error. Treat that as a failure, not as "no filings",
                # otherwise a blocked fetch is indistinguishable from a quiet day.
                if rows and not any(str(x.get("NEWSSUB", "")).strip() for x in rows):
                    print(f"[BSE Filings] Page {page}: stub response, {len(rows)} empty row(s) "
                          f"(attempt {attempt+1}/{tries}) — IP likely blocked")
                elif rows:
                    return rows, total, session
                else:
                    print(f"[BSE Filings] Page {page}: empty response "
                          f"(attempt {attempt+1}/{tries}) — likely throttled")
        except Exception as e:
            print(f"[BSE Filings] Page {page}: {type(e).__name__} (attempt {attempt+1}/{tries})")

        if attempt < tries - 1:
            time.sleep(random.uniform(2.0, 4.0) * (attempt + 1))
            # Invalidate cached session so _new_session() builds a fresh one
            global _cached_session
            _cached_session = None
            session = _new_session()      # fresh session shakes off throttling

    return None, 0, session


def fetch_bse_filings(
    watchlist_bse_codes: list = None,
    pages: int = 3,
    debug: bool = False,
    stats: dict = None,
) -> list:
    """
    Fetches BSE corporate filings.

    Parameters
    ----------
    watchlist_bse_codes : if provided, only return filings for these codes
    pages               : max pages to fetch (each page ~50 items). BSE publishes
                          ~1500 filings on a busy day, so a caller that needs the
                          WHOLE day (e.g. the EOD briefing) must pass a high value.
    debug               : if True, prints BSE codes as they come in for diagnosis
    stats               : optional dict; filled with coverage diagnostics so the
                          caller can tell a genuinely quiet day from a throttled
                          fetch. Keys: total_available, rows_seen, pages_ok,
                          pages_failed, complete.

    Returns
    -------
    list of dicts: company_name, title, link, bse_code
    """

    session = _new_session()

    params = {
        "pageno":       1,
        "strCat":       "-1",
        "strPrevDate":  "",
        "strScrip":     "",
        "strSearch":    "P",
        "strToDate":    "",
        "strType":      "C",
        "subcategory":  "-1",
    }

    filings       = []
    watchlist_set = set(watchlist_bse_codes) if watchlist_bse_codes else None
    rows_seen     = 0
    pages_ok      = 0
    pages_failed  = 0
    total_avail   = 0

    for page in range(1, pages + 1):

        news_data, total, session = _fetch_page(session, params, page)

        if total:
            total_avail = total

        if news_data is None:
            pages_failed += 1
            # A failed page mid-run may just be throttling; keep going so one
            # bad page doesn't silently truncate the whole day.
            if pages_failed >= 3:
                print(f"[BSE Filings] {pages_failed} pages failed — stopping early")
                break
            continue

        if not news_data:
            print(f"[BSE Filings] Page {page}: genuinely empty, stopping")
            break

        pages_ok  += 1
        rows_seen += len(news_data)
        print(f"[BSE Filings] Page {page}: {len(news_data)} items")

        for item in news_data:
            try:
                raw_code     = item.get("SCRIP_CD", "")
                bse_code     = _clean_bse_code(raw_code)
                company_name = str(item.get("SLONGNAME", "")).strip()
                title        = str(item.get("NEWSSUB", "")).strip()
                attachment   = str(item.get("ATTACHMENTNAME", "")).strip()

                if debug:
                    print(f"    raw={raw_code!r:12} → cleaned={bse_code!r:8} | {company_name[:40]}")

                if not company_name or not title or not bse_code:
                    continue

                # Build PDF link if attachment exists
                link = ""
                if attachment:
                    link = (
                        "https://www.bseindia.com/xml-data/"
                        f"corpfiling/AttachLive/{attachment}"
                    )

                # Filter to watchlist if provided
                if watchlist_set and bse_code not in watchlist_set:
                    continue

                filings.append({
                    "company_name": company_name,
                    "title":        title,
                    "link":         link,
                    "bse_code":     bse_code,
                })

            except Exception as e:
                print(f"[BSE Filings] Item parse error: {e}")
                continue

        # Walked the whole day's filings — no need to keep paging
        if total_avail and rows_seen >= total_avail:
            print(f"[BSE Filings] Reached end of feed ({rows_seen}/{total_avail} rows)")
            break

        time.sleep(random.uniform(1.0, 3.0))   # randomised — fixed intervals trigger fingerprinting

    # Coverage: did we actually see the whole day, or did BSE cut us off?
    complete = bool(total_avail) and rows_seen >= total_avail and pages_failed == 0
    if stats is not None:
        stats.update({
            "total_available": total_avail,
            "rows_seen":       rows_seen,
            "pages_ok":        pages_ok,
            "pages_failed":    pages_failed,
            "complete":        complete,
        })

    coverage = f"{rows_seen}/{total_avail or '?'} filings seen"
    if not complete:
        coverage += f" — INCOMPLETE ({pages_failed} page(s) failed)"
    print(f"[BSE Filings] {coverage}")

    if watchlist_set:
        print(f"[BSE Filings] {len(filings)} filings matched to watchlist")
    else:
        print(f"[BSE Filings] {len(filings)} total filings fetched")

    return filings


# ─────────────────────────────────────────────
#  TEST  — python3 -m app.fetchers.bse_filings
# ─────────────────────────────────────────────

if __name__ == "__main__":

    print("=" * 55)
    print("TEST 1: Fetch all filings (debug mode — shows raw vs cleaned codes)")
    print("=" * 55)

    all_filings = fetch_bse_filings(pages=1, debug=True)
    print(f"\nTotal fetched: {len(all_filings)}")

    print("\nSample filings:")
    for f in all_filings[:5]:
        print(f"  [{f['bse_code']}] {f['company_name']:40} | {f['title'][:60]}")

    print("\n" + "=" * 55)
    print("TEST 2: Filter to specific watchlist codes")
    print("=" * 55)

    # LTM Ltd=540005, Belrise=544405, Karnataka Bank=532652, TCS=532540
    TEST_CODES = ["540005", "544405", "532652", "532540", "500180", "543235"]

    matched = fetch_bse_filings(
        watchlist_bse_codes=TEST_CODES,
        pages=3,
        debug=True,
    )

    print(f"\nMatched filings: {len(matched)}")
    for f in matched:
        print(f"  [{f['bse_code']}] {f['company_name']:40} | {f['title'][:60]}")
        if f["link"]:
            print(f"           PDF: {f['link']}")