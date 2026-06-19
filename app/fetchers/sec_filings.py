"""
sec_filings.py
--------------
Fetches recent SEC EDGAR filings for US-listed global watchlist stocks.
Works exactly like bse_filings.py but for US companies.

Source: SEC EDGAR free API — no auth required
  https://data.sec.gov/submissions/CIK{cik}.json  → recent filings for a company
  https://www.sec.gov/files/company_tickers.json  → ticker → CIK mapping

Filing types we track:
  8-K   → Material events: earnings, M&A, leadership changes, guidance updates
  10-Q  → Quarterly results
  10-K  → Annual results
  6-K   → Foreign private issuers (ADRs like BP, Eni, Petrobras, POSCO)
  20-F  → Annual report for foreign private issuers
"""

import time
import json
import os
import requests
from datetime import datetime, timedelta

EDGAR_BASE         = "https://data.sec.gov"
EDGAR_TICKERS_URL  = "https://www.sec.gov/files/company_tickers.json"
TICKER_CACHE_FILE  = "data/sec_ticker_cik.json"

# SEC requires a descriptive User-Agent — must include contact email
EDGAR_HEADERS = {
    "User-Agent":       "PortfolioRadar sumitsanghavi09@gmail.com",
    "Accept-Encoding":  "gzip, deflate",
    "Accept":           "application/json",
}

# Filing types to track — maps form type to human-readable label
TRACKED_FORMS = {
    "8-K":  "Current Report",
    "10-Q": "Quarterly Results",
    "10-K": "Annual Results",
    "6-K":  "Foreign Issuer Report",
    "20-F": "Annual Report (Foreign)",
}

# 8-K item numbers that are high-signal
HIGH_SIGNAL_ITEMS = {
    "1.01": "Material Agreement",
    "1.02": "Agreement Terminated",
    "2.01": "Acquisition/Disposition",
    "2.02": "Earnings Results",
    "2.03": "Material Debt",
    "5.02": "Leadership Change",
    "7.01": "Regulation FD / Guidance",
    "8.01": "Material Event",
    "9.01": "Financial Statements",
}


def _load_ticker_cik_map(force_refresh: bool = False) -> dict:
    """
    Returns {TICKER: '0000123456'} for all SEC-registered companies.
    Cached locally — refreshed once per day.
    """
    os.makedirs("data", exist_ok=True)

    # Use cached version if fresh (< 24 hours old)
    if not force_refresh and os.path.exists(TICKER_CACHE_FILE):
        try:
            mtime = os.path.getmtime(TICKER_CACHE_FILE)
            if time.time() - mtime < 86400:   # 24 hours
                with open(TICKER_CACHE_FILE) as f:
                    return json.load(f)
        except Exception:
            pass

    # Fetch fresh from SEC
    try:
        print("  [SEC] Downloading ticker→CIK map from EDGAR...")
        resp = requests.get(EDGAR_TICKERS_URL, headers=EDGAR_HEADERS, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        mapping = {
            str(v["ticker"]).upper(): str(v["cik_str"]).zfill(10)
            for v in data.values()
            if v.get("ticker")
        }
        with open(TICKER_CACHE_FILE, "w") as f:
            json.dump(mapping, f)
        print(f"  [SEC] Cached {len(mapping)} tickers")
        return mapping
    except Exception as e:
        print(f"  [SEC] Failed to load ticker map: {e}")
        return {}


def fetch_sec_filings(watchlist: list, days_back: int = 7) -> list:
    """
    Fetch recent SEC filings for global watchlist stocks.

    watchlist: list of dicts with keys: symbol, name
    Returns: list of {ticker, company, form, title, link, date, source}
    """
    ticker_cik = _load_ticker_cik_map()
    results    = []
    cutoff     = datetime.now() - timedelta(days=days_back)

    matched = 0
    for stock in watchlist:
        symbol = str(stock.get("symbol", "")).strip().upper()
        name   = str(stock.get("name",   symbol)).strip()

        # Skip non-alphanumeric tickers (e.g. "386", "5406", "7731" = Asian stocks)
        if not symbol.isalpha():
            continue

        cik = ticker_cik.get(symbol)
        if not cik:
            continue   # Not a US-listed company

        matched += 1
        try:
            resp = requests.get(
                f"{EDGAR_BASE}/submissions/CIK{cik}.json",
                headers=EDGAR_HEADERS,
                timeout=15,
            )
            if resp.status_code != 200:
                continue

            data    = resp.json()
            recent  = data.get("filings", {}).get("recent", {})
            forms   = recent.get("form",            [])
            dates   = recent.get("filingDate",      [])
            accnums = recent.get("accessionNumber", [])
            docs    = recent.get("primaryDocument", [])
            items   = recent.get("items",           [])
            company = data.get("name", name)

            for form, date_str, accnum, doc, item in zip(forms, dates, accnums, docs, items):

                if form not in TRACKED_FORMS:
                    continue

                try:
                    filing_date = datetime.strptime(date_str, "%Y-%m-%d")
                except Exception:
                    continue

                if filing_date < cutoff:
                    break   # Filings sorted newest-first — stop when past cutoff

                # Build direct link to filing document
                cik_int   = int(cik)
                acc_clean = accnum.replace("-", "")
                doc_link  = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{doc}"
                index_link = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik_int}&type={form}&dateb=&owner=include&count=5"

                # Build descriptive title
                form_label = TRACKED_FORMS[form]
                if form == "8-K" and item:
                    item_parts = [i.strip() for i in str(item).split(",")]
                    item_labels = [HIGH_SIGNAL_ITEMS.get(i, f"Item {i}") for i in item_parts if i]
                    item_str = " | ".join(item_labels[:3])
                    title = f"{company} — SEC 8-K: {item_str} ({date_str})"
                else:
                    title = f"{company} — SEC {form}: {form_label} ({date_str})"

                results.append({
                    "ticker":  symbol,
                    "company": company,
                    "form":    form,
                    "title":   title,
                    "link":    doc_link if doc else index_link,
                    "date":    date_str,
                    "source":  f"SEC EDGAR — {form}",
                })

            time.sleep(0.12)   # SEC rate limit: max 10 req/sec, be polite

        except Exception as e:
            print(f"  [SEC] Error for {symbol}: {e}")
            continue

    print(f"  [SEC] {len(results)} recent filings for {matched} US-listed stocks")
    return results
