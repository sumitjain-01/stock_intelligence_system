"""
briefing_runner.py
------------------
Sends two daily briefings to Telegram:

  1. 🇮🇳 Indian Stocks — End of Day at 6:00 PM IST
  2. 🌍 Global Stocks — Morning at 7:30 AM IST
"""

import re
import asyncio
import pandas as pd
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler

from app.fetchers.bse_filings import fetch_bse_filings
from app.fetchers.corporate_actions import fetch_corporate_actions, fetch_bse_financial_results
from app.fetchers.rss_news import fetch_rss_news
from app.fetchers.google_news import fetch_google_news
from app.fetchers.global_movers import fetch_indian_movers, fetch_global_movers
from app.fetchers.indices import fetch_indices, format_indices_block, GLOBAL_INDICES
from app.filters.duplicate_detector import is_duplicate
from app.filters.materiality_filter import is_high_signal
from app.filters.stock_matcher import matches_stock
from app.ai.briefing_synthesizer import synthesize_briefing
from app.store.sent_alerts import get_todays_alerts, get_alerts_since, as_stock_updates
from app.store.watchlist import load_indian_watchlist, load_global_watchlist
from app.scheduler.dividend_digest import send_weekly_dividend_digest
from app.telegram.bot_sender import send_message, send_india, send_international


# ─────────────────────────────────────────────
#  LOAD WATCHLISTS
# ─────────────────────────────────────────────

indian_df = pd.DataFrame(load_indian_watchlist())   # honours dashboard edits
global_df = pd.DataFrame(load_global_watchlist())

INDIAN_WATCHLIST = indian_df.to_dict("records")
GLOBAL_WATCHLIST = [row["name"] for _, row in global_df.iterrows()]


# ─────────────────────────────────────────────
#  HELPER: escape HTML for Telegram
# ─────────────────────────────────────────────

def escape_html(text: str) -> str:
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    return text


# ─────────────────────────────────────────────
#  🇮🇳 INDIAN END-OF-DAY BRIEFING — 6:00 PM IST
# ─────────────────────────────────────────────

async def send_indian_eod_briefing():
    from app.fetchers.heatmap import INDIA_HOLIDAYS
    from datetime import timezone, timedelta
    if datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d") in INDIA_HOLIDAYS:
        print("[India Brief] Market holiday — skipping")
        return
    print("\n📊 Generating Indian EOD Briefing...")

    watchlist_bse_codes = [str(s["BSE Code"]).strip() for s in INDIAN_WATCHLIST]

    # Prefer the day's own alerts: the bot already fetched, analysed and sent
    # this material, so reusing it is free and immune to a source going down
    # later in the day (BSE rate-limits this server). Only fall back to
    # re-fetching if nothing was recorded — e.g. first run after deploy.
    # Look back 2 days: catches after-hours news from yesterday (post-6 PM
    # filings, earnings after market close) that drives next-day stock moves.
    recent_alerts = get_alerts_since(days=2, region="IN")
    bse_stats = {}

    if recent_alerts:
        print(f"  ♻️  Reusing {len(recent_alerts)} Indian alerts (last 2 days)")
        stock_updates = as_stock_updates(recent_alerts)
    else:
        print("  ⚠️  No alerts recorded in last 2 days — falling back to re-fetching sources")
        # BSE publishes ~1500 filings on a busy day at 50/page, so a re-fetch
        # must page deep; 5 pages only saw the last few minutes of the day.
        filings   = fetch_bse_filings(watchlist_bse_codes=watchlist_bse_codes,
                                      pages=40, stats=bse_stats)
        corp_acts = fetch_corporate_actions(watchlist_bse_codes=watchlist_bse_codes)
        results   = fetch_bse_financial_results(watchlist_bse_codes=watchlist_bse_codes)
        rss_items = fetch_rss_news()

        stock_updates = {}

        for stock in INDIAN_WATCHLIST:
            name     = stock["name"]
            bse_code = str(stock["BSE Code"]).strip()
            _raw_sym = stock.get("symbol", "")
            symbol   = "" if pd.isna(_raw_sym) else str(_raw_sym).strip().upper()
            updates  = []

            for f in filings:
                if str(f.get("bse_code","")).strip() == bse_code:
                    if is_high_signal(f["title"]):
                        updates.append(("📋", f["title"], f.get("link","")))

            for a in corp_acts:
                if str(a.get("bse_code","")).strip() == bse_code:
                    updates.append(("🎯", a["title"], a.get("link","")))

            for r in results:
                if str(r.get("bse_code","")).strip() == bse_code:
                    updates.append(("📈", r["title"], r.get("link","")))

            for rss in rss_items:
                if matches_stock(rss["title"], name, symbol):
                    if is_high_signal(rss["title"]):
                        updates.append(("📰", rss["title"], rss.get("link","")))

            if updates:
                stock_updates[name] = updates

    today = datetime.now().strftime("%d %b %Y")

    # Price moves give the brief its "Key Movers" section and market tone
    try:
        movers = fetch_indian_movers(INDIAN_WATCHLIST, threshold_pct=3.0)
    except Exception as e:
        print(f"  ⚠️  Movers fetch failed: {e}")
        movers = {}

    try:
        index_block = format_indices_block(fetch_indices())
    except Exception as e:
        print(f"  ⚠️  Index fetch failed: {e}")
        index_block = ""

    if not stock_updates and not movers:
        message = f"🇮🇳 <b>India Closing Brief</b> | {today}"
        if index_block:
            message += "\n\n" + index_block
        message += "\n\nNo significant updates today for your watchlist."
    else:
        message = _build_brief(
            region="India", flag="🇮🇳", date_str=today,
            stock_updates=stock_updates, movers=movers,
            title="India Closing Brief", header_block=index_block,
            fallback_title="Indian Stocks — End of Day Briefing",
            fallback_footer="⏰ Next briefing: Tomorrow 6:00 PM IST",
        )
        # Be honest when BSE throttled us — a thin brief should not read as a quiet day
        if bse_stats and not bse_stats.get("complete"):
            message += (
                f"\n\n⚠️ <i>BSE filings data was incomplete today "
                f"({bse_stats.get('rows_seen',0)} of {bse_stats.get('total_available','?')} "
                f"filings retrieved) — some corporate updates may be missing.</i>"
            )

    await _send_long_message(message, send_fn=send_india)
    print("✅ Indian EOD Briefing sent!")


# ─────────────────────────────────────────────
#  🌍 GLOBAL MORNING BRIEFING — 7:30 AM IST
# ─────────────────────────────────────────────

async def send_global_morning_briefing():
    print("\n🌍 Generating Global Morning Briefing...")

    today        = datetime.now().strftime("%d %b %Y")

    # Look back 2 days so after-hours news from yesterday is included.
    # (get_todays_alerts only returns today's date bucket — earnings announced
    # at 5 PM yesterday would be missed in a 7:30 AM brief the next morning.)
    recent_alerts = get_alerts_since(days=2, region="GLOBAL")

    if recent_alerts:
        print(f"  ♻️  Reusing {len(recent_alerts)} global alerts (last 2 days)")
        stock_updates = as_stock_updates(recent_alerts)
    else:
        print("  ⚠️  No global alerts in last 2 days — re-fetching Google News")
        stock_updates = {}
        for stock in GLOBAL_WATCHLIST:
            try:
                articles = fetch_google_news(stock)
            except Exception as e:
                print(f"  Error {stock}: {e}")
                continue

            updates = []
            for article in articles[:5]:
                title = article["title"]
                link  = article.get("link", "")
                if is_high_signal(title) and not is_duplicate(title):
                    updates.append((title, link))

            if updates:
                # normalise to the (emoji, title, link) shape the builder expects
                stock_updates[stock] = [("📰", t, l) for t, l in updates]

    try:
        movers = fetch_global_movers(global_df.to_dict("records"), threshold_pct=3.0)
    except Exception as e:
        print(f"  ⚠️  Movers fetch failed: {e}")
        movers = {}

    try:
        index_block = format_indices_block(fetch_indices(symbols=GLOBAL_INDICES))
    except Exception as e:
        print(f"  ⚠️  Global index fetch failed: {e}")
        index_block = ""

    if not stock_updates and not movers:
        message = f"🌍 <b>Global Overnight Brief</b> | {today}"
        if index_block:
            message += "\n\n" + index_block
        message += "\n\nNo significant overnight news for your watchlist."
    else:
        message = _build_brief(
            region="Global markets, overnight session", flag="🌍", date_str=today,
            stock_updates=stock_updates, movers=movers,
            title="Global Overnight Brief", header_block=index_block,
            fallback_title="Global Stocks — Morning Briefing",
            fallback_footer="⏰ Next briefing: Tomorrow 7:30 AM IST",
        )

    await _send_long_message(message, send_fn=send_international)
    print("✅ Global Morning Briefing sent!")


# ─────────────────────────────────────────────
#  BRIEF BUILDER — AI digest, raw list as fallback
# ─────────────────────────────────────────────

def _build_brief(region: str, flag: str, date_str: str, stock_updates: dict,
                 movers: dict, fallback_title: str, fallback_footer: str,
                 title: str = "", header_block: str = "") -> str:
    """
    Ask the synthesiser for a readable brief. If that fails for any reason,
    fall back to the old raw title listing so a briefing always goes out.

    The title line and header_block (index closing levels) are composed here in
    Python, not by the AI — those are exact figures and must not be paraphrased.
    """
    head = f"{flag} <b>{title or fallback_title}</b> | {date_str}"
    if header_block:
        head += "\n\n" + header_block

    try:
        brief = synthesize_briefing(
            region=region, flag=flag, date_str=date_str,
            stock_updates=stock_updates, movers=movers, title=title,
        )
        if brief.strip():
            return head + "\n\n" + brief.strip()
        print("  ⚠️  Synthesiser returned empty — using raw fallback")
    except Exception as e:
        print(f"  ⚠️  Briefing synthesis failed ({e}) — using raw fallback")

    lines = [head, f"\n📊 {len(stock_updates)} stocks with updates"]
    for stock_name, updates in stock_updates.items():
        lines.append(f"\n<b>{escape_html(stock_name)}</b>")
        for item in updates[:3]:
            emoji, title, link = item
            clean = escape_html(title[:100])
            lines.append(f"  {emoji} <a href='{link}'>{clean}</a>" if link
                         else f"  {emoji} {clean}")
    lines.append(f"\n{'─'*30}")
    lines.append(fallback_footer)
    return "\n".join(lines)


# ─────────────────────────────────────────────
#  HELPER: split message if over 4000 chars
# ─────────────────────────────────────────────

async def _send_long_message(text: str, send_fn=None):
    _send = send_fn or send_message
    MAX = 4000
    if len(text) <= MAX:
        await _send(text)
        return

    lines  = text.split("\n")
    chunk  = ""
    part   = 1

    for line in lines:
        if len(chunk) + len(line) + 1 > MAX:
            await _send(chunk)
            await asyncio.sleep(1)
            chunk = f"(continued {part})\n" + line + "\n"
            part += 1
        else:
            chunk += line + "\n"

    if chunk.strip():
        await _send(chunk)


# ─────────────────────────────────────────────
#  TEST — send both briefings immediately
#  Run: python3 -c "
#    import asyncio
#    from app.scheduler.briefing_runner import send_indian_eod_briefing, send_global_morning_briefing
#    asyncio.run(send_indian_eod_briefing())
#    asyncio.run(send_global_morning_briefing())
#  "
# ─────────────────────────────────────────────

# ─────────────────────────────────────────────
#  SCHEDULER
# ─────────────────────────────────────────────

def start_briefing_scheduler():
    # APScheduler discards a job if it can't start within misfire_grace_time,
    # which defaults to ONE SECOND. On this single-core box the scan loop can
    # starve the scheduler thread for minutes, and on 7 Aug 2026 that silently
    # dropped both the 5pm dividend digest and the 6pm India brief — the log
    # showed "was missed by 0:03:01" and nothing was sent.
    # An hour of grace means a late briefing still goes out; coalesce means a
    # backlog sends once rather than repeatedly.
    scheduler = BackgroundScheduler(
        timezone="Asia/Kolkata",
        job_defaults={"misfire_grace_time": 3600, "coalesce": True, "max_instances": 1},
    )

    # 🇮🇳 Indian EOD — weekdays 6:00 PM IST
    scheduler.add_job(
        lambda: asyncio.run(send_indian_eod_briefing()),
        "cron",
        day_of_week="mon-fri",
        hour=18,
        minute=0,
    )

    # 🌍 Global Morning — weekdays 7:30 AM IST
    scheduler.add_job(
        lambda: asyncio.run(send_global_morning_briefing()),
        "cron",
        day_of_week="mon-fri",
        hour=7,
        minute=30,
    )

    # 💰 Weekly dividend digest — Friday 5:00 PM IST (covers Mon–Fri)
    scheduler.add_job(
        lambda: asyncio.run(send_weekly_dividend_digest()),
        "cron",
        day_of_week="fri",
        hour=17,
        minute=0,
    )

    scheduler.start()
    print("✅ Briefing scheduler started")
    print("   🇮🇳 Indian EOD briefing    → weekdays 6:00 PM IST")
    print("   🌍 Global morning briefing → weekdays 7:30 AM IST")
    print("   💰 Weekly dividend digest  → Friday 5:00 PM IST")