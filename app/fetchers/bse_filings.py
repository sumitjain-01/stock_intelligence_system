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


BSE_HOME    = "https://www.bseindia.com"
BSE_FILINGS_PAGE = "https://www.bseindia.com/corporates/ann.html"
BSE_API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept":           "application/json, text/plain, */*",
    "Accept-Language":  "en-US,en;q=0.9",
    "Accept-Encoding":  "gzip, deflate, br",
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


def fetch_bse_filings(
    watchlist_bse_codes: list = None,
    pages: int = 3,
    debug: bool = False,
) -> list:
    """
    Fetches BSE corporate filings.

    Parameters
    ----------
    watchlist_bse_codes : if provided, only return filings for these codes
    pages               : how many pages to fetch (each page ~25 items)
    debug               : if True, prints BSE codes as they come in for diagnosis

    Returns
    -------
    list of dicts: company_name, title, link, bse_code
    """

    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)

    # Warm up session — BSE needs prior visit to homepage
    try:
        session.get(BSE_HOME, timeout=10)
        time.sleep(0.5)
    except Exception:
        pass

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

    filings      = []
    watchlist_set = set(watchlist_bse_codes) if watchlist_bse_codes else None

    for page in range(1, pages + 1):

        params["pageno"] = page

        try:
            response = session.get(
                BSE_API_URL,
                params=params,
                timeout=15,
            )

            if response.status_code != 200:
                print(f"[BSE Filings] Page {page}: HTTP {response.status_code}")
                break

            data      = response.json()
            news_data = data.get("Table", [])

            if not news_data:
                print(f"[BSE Filings] Page {page}: empty, stopping")
                break

            print(f"[BSE Filings] Page {page}: {len(news_data)} items")

            for item in news_data:
                try:
                    raw_code     = item.get("SCRIP_CD", "")
                    bse_code     = _clean_bse_code(raw_code)  # ← THE FIX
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

            # Small delay between pages
            time.sleep(0.3)

        except Exception as e:
            print(f"[BSE Filings] Page {page} error: {e}")
            break

    # Summary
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