"""
indices.py
----------
Closing levels for the four Indian indices shown at the top of the EOD brief.

Deliberately formatted in Python rather than by the AI: these are hard numbers
and must never be paraphrased, rounded oddly, or invented. The synthesiser is
told not to mention index levels at all.

Yahoo symbols verified working from the server on 2026-08-04. NSE's own API
returns 403 to cloud IPs, which is why Yahoo is used throughout this project.
"""

import time
import requests

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}

# (display name, yahoo symbol) — order is the order shown in the brief
INDICES = [
    ("Nifty 50",       "^NSEI"),
    ("Bank Nifty",     "^NSEBANK"),
    ("Midcap 100",     "NIFTY_MIDCAP_100.NS"),
    ("Smallcap 100",   "^CNXSC"),
]

# Global brief header. Crude, gold and the dollar are included because the
# global watchlist is dominated by energy, metals and mining names — they
# explain more of an overnight move than the equity indices alone.
GLOBAL_INDICES = [
    ("S&P 500",       "^GSPC"),
    ("Nasdaq",        "^IXIC"),
    ("Brent Crude",   "BZ=F"),
    ("Gold",          "GC=F"),
    ("Dollar Index",  "DX-Y.NYB"),
]


def fetch_indices(tries: int = 2, symbols: list = None) -> list:
    """
    Returns [{name, price, change_pct, change}] for each index that resolved.
    Indices that fail are omitted rather than shown with a placeholder.

    symbols: defaults to the Indian INDICES; pass GLOBAL_INDICES for the
             morning global brief.
    """
    session = requests.Session()
    session.headers.update(YH_HEADERS)
    out = []

    for name, sym in (symbols or INDICES):
        for attempt in range(tries):
            try:
                url = YAHOO_CHART.format(sym) + "?interval=1d&range=5d"
                r = session.get(url, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()["chart"]["result"][0]
                meta = data["meta"]
                price = meta.get("regularMarketPrice")
                if not price:
                    continue
                pct = meta.get("regularMarketChangePercent")
                if pct is not None:
                    change = pct
                else:
                    closes = data["indicators"]["quote"][0].get("close", [])
                    valid = [c for c in closes[:-1] if c is not None]
                    if not valid:
                        continue
                    change = (price - valid[-1]) / valid[-1] * 100.0
                out.append({
                    "name":       name,
                    "price":      price,
                    "change":     change,
                    "change_pct": f"{change:+.2f}",
                })
                break
            except Exception:
                if attempt < tries - 1:
                    time.sleep(1.0)
        time.sleep(0.15)

    return out


def format_indices_block(indices: list) -> str:
    """
    Plain-text-friendly block that survives a copy-paste from Telegram into
    WhatsApp: no tables, no monospace alignment, one index per line.
    """
    if not indices:
        return ""
    lines = []
    for ix in indices:
        arrow = "🟢" if ix["change"] >= 0 else "🔴"
        lines.append(f"{arrow} <b>{ix['name']}</b>  {ix['price']:,.2f}  ({ix['change_pct']}%)")
    return "\n".join(lines)
