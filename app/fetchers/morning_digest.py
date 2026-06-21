"""
morning_digest.py
-----------------
Once-daily (10:00 AM IST) consolidated digest of portfolio stocks that moved
more than 3% up or down — Indian (intraday vs previous close) + global (Yahoo).

Mirrors the once-per-day gate pattern used by fii_dii.py: a sent-marker file
records the date so the digest goes out only on the FIRST pipeline run at/after
10:00 AM each day.
"""

import os
import json
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
DIGEST_SENT_FILE = "data/morning_digest_sent.json"


def _ist_now() -> datetime:
    return datetime.now(IST)


def should_send_morning_digest() -> bool:
    """True only if it's a weekday, on/after 10:00 AM IST, and not already sent today."""
    now = _ist_now()
    if now.weekday() >= 5:   # 5=Saturday, 6=Sunday — markets closed
        return False
    if now.hour < 10:
        return False
    today = now.strftime("%Y-%m-%d")
    try:
        with open(DIGEST_SENT_FILE) as f:
            return json.load(f).get("date", "") != today
    except Exception:
        return True


def mark_morning_digest_sent():
    """Record that today's morning digest has been sent."""
    today = _ist_now().strftime("%Y-%m-%d")
    os.makedirs("data", exist_ok=True)
    try:
        with open(DIGEST_SENT_FILE, "w") as f:
            json.dump({"date": today}, f)
    except Exception as e:
        print(f"  [Morning Digest] Failed to mark sent: {e}")


def format_morning_digest(indian_movers: dict, global_movers: dict,
                          vip_names: set = None) -> str:
    """
    Build the single morning digest message.
    indian_movers / global_movers: dicts of {key: {name, symbol, price, change, change_pct}}
    """
    vip_names = vip_names or set()
    now_str   = _ist_now().strftime("%d %b %Y, %I:%M %p IST")
    lines     = [f"☀️ <b>Morning Movers Digest</b>", f"<i>{now_str}</i>\n"]

    ind = sorted(indian_movers.values(), key=lambda m: abs(m["change"]), reverse=True)
    if ind:
        lines.append("🇮🇳 <b>Indian (&gt;3%)</b>")
        for m in ind:
            dot = "🟢" if m["change"] > 0 else "🔴"
            lines.append(f"{dot} <b>{m['name']}</b> ({m['symbol']}): ₹{m['price']} ({m['change_pct']}%)")
        lines.append("")

    glob = sorted(global_movers.values(), key=lambda m: abs(m["change"]), reverse=True)
    if glob:
        lines.append("🌍 <b>Global (&gt;3%)</b>")
        for m in glob:
            dot  = "🟢" if m["change"] > 0 else "🔴"
            star = "⭐ " if m["name"] in vip_names else ""
            lines.append(f"{dot} {star}<b>{m['name']}</b> ({m['symbol']}): ${m['price']} ({m['change_pct']}%)")
        lines.append("")

    if not ind and not glob:
        lines.append("✅ No portfolio stocks moved more than 3% — calm open.\n")

    lines.append("📲 Detailed news for any movers follows through the day.")
    return "\n".join(lines)


def format_morning_digest_india(indian_movers: dict) -> str:
    """India-only digest for Discord #india-stocks channel. Returns empty string if no movers."""
    if not indian_movers:
        return ""
    now_str = _ist_now().strftime("%d %b %Y, %I:%M %p IST")
    lines   = [f"☀️ <b>Morning Movers — Indian Stocks (&gt;3%)</b>", f"<i>{now_str}</i>\n"]
    for m in sorted(indian_movers.values(), key=lambda m: abs(m["change"]), reverse=True):
        dot = "🟢" if m["change"] > 0 else "🔴"
        lines.append(f"{dot} <b>{m['name']}</b> ({m['symbol']}): ₹{m['price']} ({m['change_pct']}%)")
    return "\n".join(lines)


def format_morning_digest_global(global_movers: dict, vip_names: set = None) -> str:
    """Global-only digest for Discord #international-stocks channel. Returns empty string if no movers."""
    if not global_movers:
        return ""
    vip_names = vip_names or set()
    now_str   = _ist_now().strftime("%d %b %Y, %I:%M %p IST")
    lines     = [f"☀️ <b>Morning Movers — Global Stocks (&gt;3%)</b>", f"<i>{now_str}</i>\n"]
    for m in sorted(global_movers.values(), key=lambda m: abs(m["change"]), reverse=True):
        dot  = "🟢" if m["change"] > 0 else "🔴"
        star = "⭐ " if m["name"] in vip_names else ""
        lines.append(f"{dot} {star}<b>{m['name']}</b> ({m['symbol']}): ${m['price']} ({m['change_pct']}%)")
    return "\n".join(lines)
