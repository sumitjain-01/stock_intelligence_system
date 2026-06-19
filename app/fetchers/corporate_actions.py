"""
corporate_actions.py
"""

import time
import requests
from datetime import datetime, timedelta

BSE_HOME         = "https://www.bseindia.com"
BSE_FILINGS_PAGE = "https://www.bseindia.com/corporates/ann.html"
BSE_API_URL      = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
BSE_API_PRICE    = "https://api.bseindia.com/BseIndiaAPI/api/getScripHeaderData/w"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":           "application/json, text/plain, */*",
    "Accept-Language":  "en-US,en;q=0.9",
    "sec-fetch-dest":   "empty",
    "sec-fetch-mode":   "cors",
    "sec-fetch-site":   "same-site",
    "Referer":          BSE_FILINGS_PAGE,
    "Origin":           BSE_HOME,
}

CORP_ACTION_KEYWORDS = [
    "dividend", "interim dividend", "final dividend", "special dividend",
    "bonus", "stock split", "sub-division", "buyback", "buy back",
    "rights issue", "open offer",
    "financial result", "financial results", "quarterly result",
    "q1 result", "q2 result", "q3 result", "q4 result",
    "half year result", "annual result",
    "board meeting", "outcome of board",
    "agm", "egm",
]


def _clean_bse_code(raw) -> str:
    if raw is None:
        return ""
    code = str(raw).strip()
    if "." in code:
        code = code.split(".")[0]
    if not code.isdigit():
        return ""
    return code


def _classify_action(title: str) -> str:
    t = title.lower()
    if "dividend"                                    in t: return "Dividend"
    if "bonus"                                       in t: return "Bonus Issue"
    if "split" in t or "sub-division"               in t: return "Stock Split"
    if "buyback" in t or "buy back"                 in t: return "Buyback"
    if "rights issue"                                in t: return "Rights Issue"
    if any(w in t for w in ["financial result","quarterly","q1","q2","q3","q4","half year","annual result"]): return "Financial Results"
    if "board meeting" in t or "outcome of board"   in t: return "Board Meeting"
    if "agm"                                         in t: return "AGM"
    if "egm"                                         in t: return "EGM"
    return "Corporate Action"


def _is_corp_action(title: str) -> bool:
    t = title.lower()
    return any(kw in t for kw in CORP_ACTION_KEYWORDS)


def _build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    try:
        session.get(BSE_HOME, timeout=10)
        time.sleep(0.5)
    except Exception:
        pass
    return session


def fetch_corporate_actions(watchlist_bse_codes: list = None, days_back: int = 7) -> list:
    print("\n── Fetching Corporate Actions (via Filings) ──")
    session       = _build_session()
    watchlist_set = set(watchlist_bse_codes) if watchlist_bse_codes else None
    actions       = []
    seen_titles   = set()

    params = {"pageno":1,"strCat":"-1","strPrevDate":"","strScrip":"","strSearch":"P","strToDate":"","strType":"C","subcategory":"-1"}

    for page in range(1, 4):
        params["pageno"] = page
        try:
            resp = _build_session().get(BSE_API_URL, params=params, timeout=15)
            if resp.status_code != 200:
                break
            rows = resp.json().get("Table", [])
            if not rows:
                break
            for row in rows:
                try:
                    bse_code     = _clean_bse_code(row.get("SCRIP_CD",""))
                    company_name = str(row.get("SLONGNAME","")).strip()
                    title        = str(row.get("NEWSSUB","")).strip()
                    attachment   = str(row.get("ATTACHMENTNAME","")).strip()
                    if not bse_code or not title:
                        continue
                    if not _is_corp_action(title):
                        continue
                    if watchlist_set and bse_code not in watchlist_set:
                        continue
                    key = f"{bse_code}_{title[:60]}"
                    if key in seen_titles:
                        continue
                    seen_titles.add(key)
                    link = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attachment}" if attachment else ""
                    actions.append({
                        "bse_code": bse_code, "company_name": company_name,
                        "action_type": _classify_action(title), "purpose": title,
                        "title": f"{company_name} — {title}", "source": "BSE Corporate Action",
                        "link": link, "ex_date": "", "record_date": "",
                    })
                except Exception as e:
                    print(f"  [Corp Actions] Row error: {e}")
            time.sleep(0.3)
        except Exception as e:
            print(f"  [Corp Actions] Page {page} error: {e}")
            break

    print(f"[Corp Actions] Found {len(actions)} actions")
    return actions


def fetch_bse_financial_results(watchlist_bse_codes: list = None) -> list:
    print("\n── Fetching Financial Results (via Filings) ──")
    RESULT_KEYWORDS = ["financial result","quarterly result","annual result","q1","q2","q3","q4","half year","audited","unaudited","standalone","consolidated"]
    session       = _build_session()
    watchlist_set = set(watchlist_bse_codes) if watchlist_bse_codes else None
    results       = []
    seen          = set()

    params = {"pageno":1,"strCat":"-1","strPrevDate":"","strScrip":"","strSearch":"P","strToDate":"","strType":"C","subcategory":"-1"}

    for page in range(1, 4):
        params["pageno"] = page
        try:
            resp = _build_session().get(BSE_API_URL, params=params, timeout=15)
            if resp.status_code != 200:
                break
            rows = resp.json().get("Table", [])
            if not rows:
                break
            for row in rows:
                try:
                    bse_code     = _clean_bse_code(row.get("SCRIP_CD",""))
                    company_name = str(row.get("SLONGNAME","")).strip()
                    title        = str(row.get("NEWSSUB","")).strip()
                    attachment   = str(row.get("ATTACHMENTNAME","")).strip()
                    if not bse_code or not title:
                        continue
                    if not any(kw in title.lower() for kw in RESULT_KEYWORDS):
                        continue
                    if watchlist_set and bse_code not in watchlist_set:
                        continue
                    key = f"{bse_code}_{title[:60]}"
                    if key in seen:
                        continue
                    seen.add(key)
                    link = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attachment}" if attachment else ""
                    results.append({
                        "bse_code": bse_code, "company_name": company_name,
                        "period": "Quarterly", "result_date": datetime.today().strftime("%d/%m/%Y"),
                        "title": f"{company_name} — {title}", "source": "BSE Financial Results",
                        "link": link,
                    })
                except Exception as e:
                    print(f"  [Results] Row error: {e}")
            time.sleep(0.3)
        except Exception as e:
            print(f"  [Results] Page {page} error: {e}")
            break

    print(f"[Financial Results] Found {len(results)} results")
    return results


NSE_HOME    = "https://www.nseindia.com"
NSE_HEADERS = {
    "User-Agent":      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":          "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.nseindia.com/",
}


def fetch_nse_price(nse_symbol: str) -> dict:
    """
    Returns live NSE price for a given NSE symbol (e.g. 'IRCTC', 'DIXON').
    Requires a cookie handshake with NSE homepage first.
    """
    if not nse_symbol or str(nse_symbol).strip().lower() in ("", "nan", "n/a"):
        return {"price": "N/A", "change_pct": "N/A"}

    symbol = str(nse_symbol).strip().upper()
    session = requests.Session()
    session.headers.update(NSE_HEADERS)

    try:
        # ── NSE requires a valid cookie — hit homepage first ──
        session.get(NSE_HOME, timeout=10)
        time.sleep(0.3)

        resp = session.get(
            f"https://www.nseindia.com/api/quote-equity?symbol={symbol}",
            timeout=10,
        )
        if resp.status_code != 200:
            return {"price": "N/A", "change_pct": "N/A"}

        data       = resp.json()
        price_info = data.get("priceInfo", {})

        raw_price  = price_info.get("lastPrice", "N/A")
        raw_change = price_info.get("pChange",   "N/A")

        # Strip commas from Indian number formatting (e.g. "1,234.50")
        price = str(raw_price).replace(",", "").strip()
        try:
            float(price)
        except (ValueError, TypeError):
            price = "N/A"

        # Format % change with explicit sign
        try:
            chg        = float(str(raw_change).replace(",", ""))
            change_pct = f"+{chg:.2f}" if chg >= 0 else f"{chg:.2f}"
        except (ValueError, TypeError):
            change_pct = "N/A"

        return {"price": price, "change_pct": change_pct}

    except Exception as e:
        print(f"  [NSE Price] {symbol}: {e}")
        return {"price": "N/A", "change_pct": "N/A"}


def fetch_price_movers(stocks: list, threshold_pct: float = 3.0) -> dict:
    """
    Batch-fetches NSE prices for all watchlist stocks using a single session.
    Returns dict of hot movers: {bse_code: {name, symbol, price, change, change_pct}}
    Only includes stocks with |change| >= threshold_pct (default 3%).

    stocks: list of dicts with keys: name, BSE Code, symbol
    """
    movers = {}

    # Single NSE cookie handshake for all requests
    session = requests.Session()
    session.headers.update(NSE_HEADERS)
    try:
        session.get(NSE_HOME, timeout=10)
        time.sleep(0.5)
    except Exception:
        pass

    for stock in stocks:
        bse_code   = str(stock.get("BSE Code", "")).strip()
        nse_symbol = str(stock.get("symbol",   "")).strip().upper()
        name       = str(stock.get("name",     "")).strip()

        if not nse_symbol or nse_symbol in ("", "NAN", "N/A"):
            continue

        try:
            resp = session.get(
                f"https://www.nseindia.com/api/quote-equity?symbol={nse_symbol}",
                timeout=8,
            )
            if resp.status_code != 200:
                continue

            price_info = resp.json().get("priceInfo", {})
            raw_price  = str(price_info.get("lastPrice", "")).replace(",", "").strip()
            raw_change = str(price_info.get("pChange",   "")).replace(",", "").strip()

            change = float(raw_change)
            price  = raw_price

            if abs(change) >= threshold_pct:
                movers[bse_code] = {
                    "name":       name,
                    "symbol":     nse_symbol,
                    "price":      price,
                    "change":     change,
                    "change_pct": f"+{change:.2f}" if change >= 0 else f"{change:.2f}",
                }

            time.sleep(0.15)   # gentle rate-limiting

        except Exception:
            continue

    return movers


def fetch_bse_price(bse_code: str) -> dict:
    """
    Returns live BSE price.
    FIX: correctly extracts LTP and PcChg from the nested response.
    BSE returns: {'LTP': '53.56', 'Chg': '-0.22', 'PcChg': '-0.41', ...}
    """
    session = _build_session()
    try:
        resp = session.get(
            BSE_API_PRICE,
            params={"Debtflag": "", "scripcode": bse_code, "seriesid": ""},
            timeout=10,
        )
        if resp.status_code != 200:
            return {"price": "N/A", "change_pct": "N/A"}

        data = resp.json()

        # ── FIX: BSE wraps price in nested dict or top-level ──
        # Try common key names BSE uses
        price = (
            data.get("CurrRate") or
            data.get("LTP") or
            data.get("CurrentRate") or
            "N/A"
        )
        change_pct = (
            data.get("Prcptchg") or
            data.get("PcChg") or
            data.get("PercentChange") or
            "N/A"
        )

        # Clean up — remove extra spaces, convert to string
        price      = str(price).strip()
        change_pct = str(change_pct).strip()

        # Format change with + or - sign
        try:
            chg = float(change_pct)
            change_pct = f"+{chg:.2f}" if chg >= 0 else f"{chg:.2f}"
        except (ValueError, TypeError):
            change_pct = "N/A"

        # Validate price is a real number
        try:
            float(price)
        except (ValueError, TypeError):
            price = "N/A"

        return {"price": price, "change_pct": change_pct}

    except Exception as e:
        print(f"  [Price] {bse_code}: {e}")
        return {"price": "N/A", "change_pct": "N/A"}