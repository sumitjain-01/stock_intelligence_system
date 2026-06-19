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

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YH_HEADERS  = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}

# Watchlist symbols whose bare ticker won't resolve on Yahoo (foreign primary
# listings). US-listed names + ADRs work as-is and are intentionally omitted.
# Map to the correct Yahoo ticker; map to None to skip (e.g. indices).
YAHOO_OVERRIDE = {
    "BP.":   "BP",       # watchlist stores "BP." → NYSE ADR is "BP"
    "386":   "0386.HK",  # Sinopec (Hong Kong)
    "5406":  "5406.T",   # Kobe Steel (Tokyo)
    "7731":  "7731.T",   # Nikon (Tokyo)
    "ERA":   "ERA.PA",   # Eramet (Paris)
    "ENI":   "E",        # Eni → NYSE ADR "E"
    "WHC":   "WHC.AX",   # Whitehaven Coal (ASX)
    "PDN":   "PDN.AX",   # Paladin Energy (ASX)
    "TOU":   "TOU.TO",   # Tourmaline Oil (Toronto)
    "TKMS":  "TKMS.DE",  # ThyssenKrupp Marine Systems (Frankfurt)
    "KTN":   "KTN.V",    # Kootenay Silver (TSX-V)
    "SGN":   "SGN.V",    # Scorpio Gold (TSX-V)
    "REX":   "REX.V",    # Orex Minerals (TSX-V)
    "HSCEI": None,       # index — skip
}


def _yahoo_symbol(sym: str):
    """Resolve a watchlist symbol to its Yahoo ticker (or None to skip)."""
    if sym in YAHOO_OVERRIDE:
        return YAHOO_OVERRIDE[sym]
    return sym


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

        ysym = _yahoo_symbol(sym)
        if not ysym:
            continue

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

        except Exception:
            continue

    return movers
