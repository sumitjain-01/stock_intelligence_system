"""
bulk_deals.py
-------------
Fetches NSE bulk deals and block deals for watchlist stocks.

Source: NSE daily archive CSVs (no auth needed)
  Bulk  → https://archives.nseindia.com/content/equities/bulk.csv
  Block → https://archives.nseindia.com/content/equities/block.csv

Bulk deal  = single transaction ≥ 0.5% of company's total shares
Block deal = large pre-negotiated off-market institutional trade
"""

import io
import csv
import requests

NSE_ARCHIVE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":     "text/html,application/xhtml+xml,*/*",
    "Referer":    "https://www.nseindia.com/",
}

BULK_CSV_URL  = "https://archives.nseindia.com/content/equities/bulk.csv"
BLOCK_CSV_URL = "https://archives.nseindia.com/content/equities/block.csv"


def _fetch_deals_csv(url: str, deal_type: str, symbol_set: set) -> list:
    """Download and parse a bulk/block deal CSV, filter to watchlist."""
    try:
        resp = requests.get(url, headers=NSE_ARCHIVE_HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"  [{deal_type}] HTTP {resp.status_code}")
            return []

        lines   = resp.text.strip().splitlines()
        reader  = csv.DictReader(lines)
        results = []
        total   = 0

        for row in reader:
            total += 1
            # CSV columns: Date, Symbol, Security Name, Client Name,
            #              Buy/Sell, Quantity Traded, Trade Price / Wght. Avg. Price, [Remarks]
            symbol = str(row.get("Symbol", "")).strip().upper()
            if symbol_set and symbol not in symbol_set:
                continue

            client   = str(row.get("Client Name",  "")).strip()
            bs_raw   = str(row.get("Buy/Sell",      "")).strip().upper()
            buy_sell = "BUY" if bs_raw.startswith("B") else "SELL"

            try:
                qty = int(str(row.get("Quantity Traded", "0")).replace(",", ""))
            except Exception:
                qty = 0

            try:
                price = float(str(row.get("Trade Price / Wght. Avg. Price", "0")).replace(",", ""))
            except Exception:
                price = 0.0

            try:
                value_cr = round(qty * price / 1e7, 2)
            except Exception:
                value_cr = 0.0

            sec_name = str(row.get("Security Name", symbol)).strip()

            results.append({
                "symbol":   symbol,
                "sec_name": sec_name,
                "type":     deal_type,
                "client":   client,
                "buy_sell": buy_sell,
                "quantity": qty,
                "price":    price,
                "value_cr": value_cr,
                "title":    f"{symbol} — {deal_type} by {client} ({buy_sell})",
            })

        print(f"  [{deal_type}] {total} total today, {len(results)} for watchlist")
        return results

    except Exception as e:
        print(f"  [{deal_type}] Error: {e}")
        return []


def fetch_bulk_deals(watchlist_symbols: list = None) -> list:
    symbol_set = {s.upper() for s in watchlist_symbols} if watchlist_symbols else None
    return _fetch_deals_csv(BULK_CSV_URL, "BULK DEAL", symbol_set)


def fetch_block_deals(watchlist_symbols: list = None) -> list:
    symbol_set = {s.upper() for s in watchlist_symbols} if watchlist_symbols else None
    return _fetch_deals_csv(BLOCK_CSV_URL, "BLOCK DEAL", symbol_set)


def format_deal_alert(deal: dict, company_name: str, price_data: dict, flag: str = "🇮🇳") -> str:
    """Format a bulk/block deal into a Telegram HTML alert."""
    buy_sell  = deal["buy_sell"]
    deal_type = deal["type"]
    client    = deal.get("client", "Unknown")
    qty       = deal.get("quantity", 0)
    price     = deal.get("price", 0)
    value_cr  = deal.get("value_cr", 0)

    action_emoji = "🟢" if buy_sell == "BUY" else "🔴"
    signal = (
        "Bullish — Institutional accumulation" if buy_sell == "BUY"
        else "Bearish — Institutional exit"
    )

    try:
        qty_fmt = f"{int(qty):,}"
    except Exception:
        qty_fmt = str(qty)

    price_fmt  = f"₹{price:,.2f}" if price else "N/A"
    value_line = f"Value: ~₹{value_cr:,.2f} Cr\n" if value_cr else ""

    cmp_line = ""
    if price_data.get("price") not in ("N/A", "", None):
        cmp_line = f"\nCMP: ₹{price_data['price']} ({price_data['change_pct']}%)"

    def esc(t): return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return (
        f"{flag} <b>{deal_type} ALERT</b>\n\n"
        f"<b>Stock:</b> {esc(company_name)}"
        f"{cmp_line}\n\n"
        f"{action_emoji} <b>{buy_sell}</b> by {esc(client)}\n"
        f"Qty: {qty_fmt} shares @ {price_fmt}\n"
        f"{value_line}\n"
        f"⚡ Signal: {signal}"
    )
