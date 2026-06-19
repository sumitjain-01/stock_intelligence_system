"""
fii_dii.py
----------
Fetches daily FII (Foreign Institutional Investor) and
DII (Domestic Institutional Investor) equity flow data from NSE.

Published by NSE after market close (~5:30pm IST).
Sent once per day as a "Market Pulse" digest message.

Why it matters:
  FII buying = foreign capital flowing into India = market tailwind
  DII buying = domestic MFs/insurance absorbing FII selling = support
  Both buying together = very bullish market environment
"""

import os
import json
import time
import requests
from datetime import datetime, timezone, timedelta

NSE_HOME = "https://www.nseindia.com"
NSE_HEADERS = {
    "User-Agent":      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":          "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.nseindia.com/",
}

FII_DII_SENT_FILE = "data/fii_dii_sent.json"
IST = timezone(timedelta(hours=5, minutes=30))


def _ist_now() -> datetime:
    return datetime.now(IST)


def should_send_fii_dii() -> bool:
    """
    Returns True only if:
    1. Current IST time is after 5:30pm (NSE publishes post market-close)
    2. We haven't already sent today's FII/DII digest
    """
    now = _ist_now()

    # NSE data gets fully updated by ~19:30 IST — wait until 19:30
    if now.hour < 19 or (now.hour == 19 and now.minute < 30):
        return False

    today = now.strftime("%Y-%m-%d")
    try:
        with open(FII_DII_SENT_FILE) as f:
            last_sent = json.load(f).get("date", "")
        return last_sent != today
    except Exception:
        return True


def mark_fii_dii_sent():
    """Record that today's FII/DII digest has been sent."""
    today = _ist_now().strftime("%Y-%m-%d")
    os.makedirs("data", exist_ok=True)
    try:
        with open(FII_DII_SENT_FILE, "w") as f:
            json.dump({"date": today}, f)
    except Exception as e:
        print(f"  [FII/DII] Failed to mark sent: {e}")


def fetch_fii_dii_data() -> dict:
    """
    Returns today's FII and DII net equity flows in Crores.
    Returns empty dict on failure.
    """
    session = requests.Session()
    session.headers.update(NSE_HEADERS)

    try:
        # NSE requires cookie handshake
        session.get(NSE_HOME, timeout=10)
        time.sleep(0.4)

        resp = session.get(
            "https://www.nseindia.com/api/fiidiiTradeReact",
            timeout=15,
        )
        if resp.status_code != 200:
            print(f"  [FII/DII] HTTP {resp.status_code}")
            return {}

        rows = resp.json()
        if not rows or not isinstance(rows, list):
            print(f"  [FII/DII] Unexpected format: {type(rows)}")
            return {}

        fii_row = {}
        dii_row = {}

        for row in rows:
            cat = str(row.get("category", "")).upper()
            if "FII" in cat or "FPI" in cat:
                fii_row = row
            elif "DII" in cat:
                dii_row = row

        if not fii_row and not dii_row:
            print("  [FII/DII] No FII/DII rows found in response")
            return {}

        def _cr(val) -> float:
            try:
                return round(float(str(val).replace(",", "")), 2)
            except Exception:
                return 0.0

        # NSE uses "buyValue", "sellValue", "netValue"
        fii_buy  = _cr(fii_row.get("buyValue",  0))
        fii_sell = _cr(fii_row.get("sellValue", fii_row.get("saleValue", 0)))   # API uses sellValue
        fii_net  = _cr(fii_row.get("netValue",  fii_buy - fii_sell))

        dii_buy  = _cr(dii_row.get("buyValue",  0))
        dii_sell = _cr(dii_row.get("sellValue", dii_row.get("saleValue", 0)))   # API uses sellValue
        dii_net  = _cr(dii_row.get("netValue",  dii_buy - dii_sell))

        date_str = str(fii_row.get("date", _ist_now().strftime("%d-%b-%Y"))).strip()

        return {
            "date":     date_str,
            "fii_buy":  fii_buy,
            "fii_sell": fii_sell,
            "fii_net":  fii_net,
            "dii_buy":  dii_buy,
            "dii_sell": dii_sell,
            "dii_net":  dii_net,
        }

    except Exception as e:
        print(f"  [FII/DII] Error: {e}")
        return {}


def format_fii_dii_message(data: dict) -> str:
    """Format FII/DII data into a Telegram HTML market pulse message."""
    if not data:
        return ""

    def _fmt(val: float) -> str:
        sign = "+" if val >= 0 else "-"
        return f"{sign}₹{abs(val):,.2f} Cr"

    def _dot(val: float) -> str:
        return "🟢" if val >= 0 else "🔴"

    fii_net   = data.get("fii_net", 0)
    dii_net   = data.get("dii_net", 0)
    total_net = round(fii_net + dii_net, 2)

    if total_net > 500:
        sentiment = "Bullish — Strong institutional inflows"
    elif total_net > 0:
        sentiment = "Mildly Bullish — Net positive flows"
    elif total_net > -500:
        sentiment = "Mildly Bearish — Net outflows"
    else:
        sentiment = "Bearish — Heavy institutional selling"

    message = (
        f"📊 <b>MARKET FLOWS — {data['date']}</b>\n\n"
        f"<b>FII / FPI (Foreign):</b>\n"
        f"  Buy ₹{data['fii_buy']:,.2f} Cr  |  Sell ₹{data['fii_sell']:,.2f} Cr\n"
        f"  {_dot(fii_net)} Net: {_fmt(fii_net)}\n\n"
        f"<b>DII (Domestic MF + Insurance):</b>\n"
        f"  Buy ₹{data['dii_buy']:,.2f} Cr  |  Sell ₹{data['dii_sell']:,.2f} Cr\n"
        f"  {_dot(dii_net)} Net: {_fmt(dii_net)}\n\n"
        f"<b>Combined Net Flow:</b> {_dot(total_net)} {_fmt(total_net)}\n\n"
        f"⚡ {sentiment}"
    )
    return message
