"""
insider_trading.py
------------------
Fetches insider trading disclosures from NSE (SEBI PIT Regulations).

Source: NSE PIT API — covers all listed companies, last 30 days
  https://www.nseindia.com/api/corporates-pit?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY

Covers:
  - Promoter buying/selling their own stock (highest signal)
  - Director / KMP transactions
  - Pledging events (tracked but flagged separately)

Key fields from NSE:
  symbol          → NSE symbol
  acqName         → Person/entity name
  personCategory  → "Promoters", "Director", "Promoter Group", etc.
  tdpTransactionType → "Buy", "Sell", "Pledge", "Revoke" etc.
  secAcq          → Number of shares transacted
  secVal          → Total deal value in ₹ (divide by 1e7 for Crores)
  befAcqSharesPer → Pre-transaction holding %
  afterAcqSharesPer → Post-transaction holding %
  acqfromDt       → Transaction date
"""

import time
import requests
from datetime import datetime, timedelta

NSE_HOME = "https://www.nseindia.com"
NSE_HEADERS = {
    "User-Agent":      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":          "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.nseindia.com/",
}

# Only alert on actual buy/sell — skip pledge/revoke/ESOP etc.
ACTIONABLE_TYPES = {"buy", "sell"}

# Only alert on these categories — skip "Other", "Employee" etc.
SIGNAL_CATEGORIES = {"promoters", "promoter", "promoter group", "director", "key managerial personnel", "kmp"}


def _nse_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(NSE_HEADERS)
    try:
        session.get(NSE_HOME, timeout=10)
        time.sleep(0.4)
    except Exception:
        pass
    return session


def fetch_insider_trading(watchlist_symbols: list = None) -> list:
    """
    Fetches insider transactions from NSE for the last 7 days,
    filtered to watchlist NSE symbols and promoter/director buy/sell only.
    """
    symbol_set = {s.upper() for s in watchlist_symbols} if watchlist_symbols else None
    session    = _nse_session()
    results    = []
    seen       = set()

    today     = datetime.today().strftime("%d-%m-%Y")
    week_ago  = (datetime.today() - timedelta(days=7)).strftime("%d-%m-%Y")

    try:
        resp = session.get(
            "https://www.nseindia.com/api/corporates-pit",
            params={"index": "equities", "from_date": week_ago, "to_date": today},
            timeout=15,
        )
        if resp.status_code != 200:
            print(f"  [Insider] HTTP {resp.status_code}")
            return []

        rows = resp.json().get("data", [])
        print(f"  [Insider] {len(rows)} transactions in last 7 days")

        for row in rows:
            try:
                symbol   = str(row.get("symbol",       "")).strip().upper()
                if symbol_set and symbol not in symbol_set:
                    continue

                txn_type = str(row.get("tdpTransactionType", "")).strip().lower()
                if txn_type not in ACTIONABLE_TYPES:
                    continue   # skip Pledge, Revoke, ESOP, etc.

                category = str(row.get("personCategory", "")).strip().lower()
                if not any(cat in category for cat in SIGNAL_CATEGORIES):
                    continue   # skip "Other" category

                acquirer    = str(row.get("acqName",          "")).strip()
                company     = str(row.get("company",          symbol)).strip()
                qty         = str(row.get("secAcq",           "0")).replace(",", "")
                sec_val     = str(row.get("secVal",           "0")).replace(",", "")
                pre_pct     = str(row.get("befAcqSharesPer",  "")).strip()
                post_pct    = str(row.get("afterAcqSharesPer","")).strip()
                trade_date  = str(row.get("acqfromDt",        "")).strip()

                # Dedup key
                key = f"{symbol}_{acquirer}_{txn_type}_{qty}"
                if key in seen:
                    continue
                seen.add(key)

                try:
                    qty_int  = int(float(qty))
                    value_cr = round(float(sec_val) / 1e7, 2)
                except Exception:
                    qty_int  = 0
                    value_cr = 0.0

                buy_sell = "BUY" if txn_type == "buy" else "SELL"

                results.append({
                    "symbol":     symbol,
                    "company":    company,
                    "acquirer":   acquirer,
                    "category":   str(row.get("personCategory", "")).strip(),
                    "buy_sell":   buy_sell,
                    "quantity":   qty_int,
                    "value_cr":   value_cr,
                    "pre_pct":    pre_pct,
                    "post_pct":   post_pct,
                    "trade_date": trade_date,
                    "title":      f"{company} — Insider {buy_sell} by {acquirer} ({row.get('personCategory','')})",
                })
            except Exception as e:
                print(f"  [Insider] Row error: {e}")

    except Exception as e:
        print(f"  [Insider] Error: {e}")

    print(f"  [Insider] {len(results)} promoter/director buy/sell for watchlist")
    return results


def format_insider_alert(txn: dict, company_name: str, price_data: dict, flag: str = "🇮🇳") -> str:
    """Format an insider transaction into a Telegram HTML alert."""
    buy_sell   = txn["buy_sell"]
    acquirer   = txn.get("acquirer",   "Unknown")
    category   = txn.get("category",   "Insider")
    qty        = txn.get("quantity",   0)
    value_cr   = txn.get("value_cr",   0)
    pre_pct    = txn.get("pre_pct",    "")
    post_pct   = txn.get("post_pct",   "")
    trade_date = txn.get("trade_date", "")

    action_emoji = "🟢" if buy_sell == "BUY" else "🔴"

    if buy_sell == "BUY" and "promoter" in category.lower():
        signal = "Bullish — Promoter increasing stake"
    elif buy_sell == "BUY":
        signal = "Bullish — Insider accumulation"
    elif buy_sell == "SELL" and "promoter" in category.lower():
        signal = "Bearish — Promoter reducing stake"
    else:
        signal = "Bearish — Insider exiting"

    try:
        qty_fmt = f"{int(qty):,}"
    except Exception:
        qty_fmt = str(qty)

    cmp_line = ""
    if price_data.get("price") not in ("N/A", "", None):
        cmp_line = f"\nCMP: ₹{price_data['price']} ({price_data['change_pct']}%)"

    holding_line = f"\nHolding: {pre_pct}% → {post_pct}%" if pre_pct and post_pct else ""
    date_line    = f"\nDate: {trade_date}" if trade_date else ""
    value_line   = f"Value: ~₹{value_cr:,.2f} Cr\n" if value_cr else ""

    def esc(t): return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return (
        f"{flag} <b>INSIDER TRANSACTION</b>\n\n"
        f"<b>Stock:</b> {esc(company_name)}"
        f"{cmp_line}\n\n"
        f"<b>Name:</b> {esc(acquirer)}\n"
        f"<b>Role:</b> {esc(category)}\n"
        f"{action_emoji} <b>{buy_sell}</b> {qty_fmt} shares\n"
        f"{value_line}"
        f"{holding_line}"
        f"{date_line}\n\n"
        f"⚡ Signal: {signal}"
    )
