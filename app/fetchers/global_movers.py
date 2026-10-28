"""
global_movers.py
----------------
Detects GLOBAL watchlist stocks with significant intraday momentum
(|change| >= threshold%, both up and down) using Yahoo Finance's free chart
endpoint. This is the global counterpart to fetch_price_movers() (which only
works for Indian/NSE stocks).

Source: https://query1.finance.yahoo.com/v8/finance/chart/{symbol}
  meta.regularMarketPrice  → current price
  meta.previousClose       → prior close (fallback: chartPreviousClose)
No auth / API key required.
"""

import time
import requests
from app.fetchers.yahoo_symbols import yahoo_candidates

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YH_HEADERS  = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}

def fetch_indian_movers(watchlist: list, threshold_pct: float = 3.0) -> dict:
    """
    Indian (NSE/BSE) movers via Yahoo Finance — used because NSE's own API
    returns 403 Access Denied to cloud-server IPs.

    For each stock: try `SYMBOL.NS` (NSE) first, fall back to `<BSECode>.BO` (BSE).
    watchlist: list of dicts with keys: name, BSE Code, symbol
    Returns dict keyed by BSE code (to match `stock_bse_code in hot_stocks`):
      {bse_code: {name, symbol, price, change, change_pct}}
    """
    movers  = {}
    session = requests.Session()
    session.headers.update(YH_HEADERS)

    for stock in watchlist:
        name     = str(stock.get("name", "")).strip()
        bse_code = str(stock.get("BSE Code", "")).strip()
        raw_sym  = str(stock.get("symbol", "")).strip().upper()
        nse_sym  = "" if raw_sym in ("", "NAN", "N/A") else raw_sym

        # Build candidate Yahoo tickers: NSE first, then BSE
        candidates = []
        if nse_sym:
            candidates.append(nse_sym + ".NS")
        if bse_code:
            candidates.append(bse_code + ".BO")
        if not candidates:
            continue

        for ysym in candidates:
            try:
                r = session.get(YAHOO_CHART.format(ysym), timeout=10)
                if r.status_code != 200:
                    continue
                meta  = r.json()["chart"]["result"][0]["meta"]
                price = meta.get("regularMarketPrice")
                prev  = meta.get("previousClose") or meta.get("chartPreviousClose")
                if not price or not prev:
                    continue
                change = (price - prev) / prev * 100.0
                if abs(change) >= threshold_pct:
                    movers[bse_code] = {
                        "name":       name,
                        "symbol":     nse_sym or bse_code,
                        "price":      f"{price:.2f}",
                        "change":     change,
                        "change_pct": f"+{change:.2f}" if change >= 0 else f"{change:.2f}",
                    }
                break   # got a valid quote — stop trying fallbacks
            except Exception:
                continue
        time.sleep(0.1)   # be gentle with Yahoo

    return movers


def fetch_global_movers(watchlist: list, threshold_pct: float = 3.0) -> dict:
    """
    watchlist: list of dicts with keys: symbol, name
    Returns dict of movers keyed by NAME (to match GLOBAL_NAMES in the runner):
      {name: {name, symbol, price, change, change_pct}}
    Only stocks with |intraday change| >= threshold_pct are included.
    """
    movers  = {}
    session = requests.Session()
    session.headers.update(YH_HEADERS)

    for stock in watchlist:
        sym  = str(stock.get("symbol", "")).strip().upper()
        name = str(stock.get("name",   sym)).strip()
        if not sym:
            continue

        candidates = yahoo_candidates(sym, str(stock.get("exchange", "") or ""))
        if not candidates:
            continue

        for ysym in candidates:
            try:
                r = session.get(YAHOO_CHART.format(ysym), timeout=10)
                if r.status_code != 200:
                    continue

                meta  = r.json()["chart"]["result"][0]["meta"]
                price = meta.get("regularMarketPrice")
                prev  = meta.get("previousClose") or meta.get("chartPreviousClose")
                if not price or not prev:
                    continue

                change = (price - prev) / prev * 100.0
                if abs(change) >= threshold_pct:
                    movers[name] = {
                        "name":       name,
                        "symbol":     sym,
                        "price":      f"{price:.2f}",
                        "change":     change,
                        "change_pct": f"+{change:.2f}" if change >= 0 else f"{change:.2f}",
                    }
                time.sleep(0.1)   # be gentle with Yahoo
                break             # resolved: don't try the next suffix
            except Exception:
                continue

    return movers
