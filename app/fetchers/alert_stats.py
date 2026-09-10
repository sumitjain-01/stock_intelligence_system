"""
alert_stats.py
--------------
Monthly alert statistics summary — per-stock counts, source breakdown,
AI cost, and quiet/noisy stock detection. Sent to Telegram + Discord.
"""

import os
import time
from datetime import datetime, timedelta, timezone
from collections import Counter

import requests

from app.store.sent_alerts import _load as _load_alerts
from app.fetchers.openai_cost import fetch_costs

IST = timezone(timedelta(hours=5, minutes=30))

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
SOCKS_PROXY = "socks5h://127.0.0.1:9050"
DISCORD_WEBHOOK_INDIA = os.getenv("DISCORD_WEBHOOK_INDIA", os.getenv("DISCORD_WEBHOOK_URL", ""))


def _get_month_alerts(days: int = 30) -> list:
    store = _load_alerts()
    cutoff = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
    alerts = []
    for day in sorted(store.keys()):
        if day < cutoff:
            continue
        for a in store[day]:
            alerts.append({**a, "date": day})
    return alerts


def generate_alert_stats(days: int = 30) -> str:
    now = datetime.now(IST)
    alerts = _get_month_alerts(days)

    if not alerts:
        return ""

    total = len(alerts)
    india = [a for a in alerts if a.get("region") == "IN"]
    globe = [a for a in alerts if a.get("region") != "IN"]

    # Per-stock counts
    stock_counts = Counter(a.get("stock", "Unknown") for a in alerts)
    top_10 = stock_counts.most_common(10)
    quiet = [s for s, c in stock_counts.items() if c <= 1]

    # Source breakdown
    source_counts = Counter(a.get("source", "Unknown") for a in alerts)

    # Daily average
    dates = set(a["date"] for a in alerts)
    daily_avg = total / max(len(dates), 1)

    # AI cost (from OpenAI billing API)
    cost_data = fetch_costs(days=days)
    mtd_inr = sum(d.get("inr", 0) for d in cost_data.get("daily", []))
    mtd_usd = sum(d.get("usd", 0) for d in cost_data.get("daily", []))

    lines = []
    lines.append(f"📊 *Alert Stats — Last {days} Days*")
    lines.append(f"_{now.strftime('%-d %b %Y')}_\n")

    lines.append(f"*Overview*")
    lines.append(f"Total alerts: {total}")
    lines.append(f"🇮🇳 India: {len(india)}  |  🌍 Global: {len(globe)}")
    lines.append(f"Daily avg: {daily_avg:.1f} alerts/day")
    lines.append(f"Active days: {len(dates)}/{days}\n")

    lines.append(f"*💰 AI Cost*")
    if mtd_usd > 0:
        lines.append(f"OpenAI spend: ${mtd_usd:.2f} (~₹{mtd_inr})")
        cost_per_alert = (mtd_usd / total) if total else 0
        lines.append(f"Cost/alert: ${cost_per_alert:.4f} (~₹{cost_per_alert * 96:.2f})\n")
    else:
        lines.append(f"Cost data unavailable\n")

    lines.append(f"*🔥 Top 10 Noisiest Stocks*")
    for i, (stock, count) in enumerate(top_10, 1):
        bar = "█" * min(count // 2, 15)
        lines.append(f"{i}. {stock} — {count} alerts {bar}")

    lines.append(f"\n*🔇 Quiet Stocks ({len(quiet)})*")
    if quiet:
        lines.append(f"≤1 alert: {', '.join(sorted(quiet)[:15])}")
        if len(quiet) > 15:
            lines.append(f"  ...and {len(quiet) - 15} more")

    lines.append(f"\n*📰 Source Breakdown*")
    for source, count in source_counts.most_common(8):
        pct = (count / total) * 100
        lines.append(f"• {source}: {count} ({pct:.0f}%)")

    return "\n".join(lines)


def send_stats_telegram(msg: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not msg:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    proxies = {"http": SOCKS_PROXY, "https": SOCKS_PROXY}
    try:
        resp = requests.post(url, data={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": msg,
            "parse_mode": "Markdown",
        }, proxies=proxies, timeout=30)
        return resp.status_code == 200
    except Exception as e:
        print(f"[AlertStats] Telegram error: {e}")
        return False


def send_stats_discord(msg: str) -> bool:
    webhook = DISCORD_WEBHOOK_INDIA
    if not webhook or not msg:
        return False
    discord_msg = msg.replace("*", "**").replace("_", "*")
    try:
        resp = requests.post(webhook, json={"content": discord_msg}, timeout=30)
        return resp.status_code in (200, 204)
    except Exception as e:
        print(f"[AlertStats] Discord error: {e}")
        return False


def generate_and_send_alert_stats():
    print(f"\n{'='*55}")
    print(f"📊 Generating monthly alert stats — {datetime.now(IST).strftime('%d %b %Y')}")
    print(f"{'='*55}")

    msg = generate_alert_stats(days=30)
    if not msg:
        print("[AlertStats] No alert data — skipping")
        return

    send_stats_telegram(msg)
    send_stats_discord(msg)
    print("[AlertStats] Stats sent to Telegram + Discord")


if __name__ == "__main__":
    import sys
    try:
        from dotenv import load_dotenv
        load_dotenv(".env")
    except Exception:
        pass
    msg = generate_alert_stats(days=30)
    if msg:
        print(msg)
        if len(sys.argv) > 1 and sys.argv[1] == "send":
            send_stats_telegram(msg)
            send_stats_discord(msg)
