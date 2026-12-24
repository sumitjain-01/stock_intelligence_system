"""
hybrid_runner.py
----------------
Central pipeline — fetches, filters, analyzes, and sends Telegram alerts.

FIXES in this version:
  1. fetch_corporate_actions() now passes today's date params → no more 0 rows
  2. fetch_bse_financial_results() added as a new data source
  3. BSE code matching prints debug info so you can see why stocks are missed
  4. analyze_news() called with named params + fetch_article=True
  5. format_telegram_alert() used for clean Gist + Key Insights format
"""

import os
import re
import json
import time
from datetime import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

from apscheduler.schedulers.blocking import BlockingScheduler

from app.fetchers.google_news import fetch_google_news
from app.fetchers.heatmap import generate_and_send_heatmap, generate_and_send_global_heatmap, generate_and_send_weekly_summary
from app.fetchers.alert_stats import generate_and_send_alert_stats
from app.fetchers.bse_filings import fetch_bse_filings
from app.fetchers.nse_filings import fetch_nse_filings
from app.fetchers.corporate_actions import (
    fetch_corporate_actions,
    fetch_bse_financial_results,
    fetch_bse_price,
    fetch_nse_price,
    fetch_price_movers,
)
from app.fetchers.rss_news import fetch_rss_news
from app.fetchers.bulk_deals import fetch_bulk_deals, fetch_block_deals, format_deal_alert
from app.fetchers.insider_trading import fetch_insider_trading, format_insider_alert
from app.fetchers.sec_filings import fetch_sec_filings
from app.fetchers.global_movers import fetch_global_movers, fetch_indian_movers
from app.fetchers.morning_digest import (
    should_send_morning_digest,
    mark_morning_digest_sent,
    format_morning_digest,
    format_morning_digest_india,
    format_morning_digest_global,
)
from app.fetchers.fii_dii import (
    fetch_fii_dii_data,
    format_fii_dii_message,
    should_send_fii_dii,
    mark_fii_dii_sent,
)

from app.filters.source_filter import is_high_signal, is_high_signal_global
from app.filters.duplicate_detector import is_duplicate
from app.filters.duplicate_detector import _normalize as _norm_title
from app.filters.story_dedup import is_same_story, record_sent_story, THRESHOLD_GLOBAL
from app.filters.stock_matcher import matches_stock
from app.filters.freshness_filter import is_fresh

from app.ai.news_analyzer import analyze_news, format_telegram_alert
from app.ai.news_analyzer import OPENAI_API_KEY
from app.ai.pdf_parser import extract_pdf_text, extract_sec_filing_text
from app.store.sent_alerts import record_alert, count_today_for_stock
from app.store.watchlist import load_indian_watchlist, load_global_watchlist

from app.telegram.bot_sender import (
    send_message, send_india, send_international,
    send_telegram_only, discord_only_india, discord_only_international,
)

import pandas as pd
import asyncio



def _esc(t: str) -> str:
    """Escape HTML special chars for skip-note headlines."""
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _send_alert(*, stock_name, bse_code, price, change_pct,
                      title, link, pdf_text, source, flag, fetch_article=False) -> bool:
    """
    Analyze a news item with OpenAI and send the alert.
    Returns True if the alert was sent, False if judged not relevant.
    """
    _send = send_india if flag == "🇮🇳" else send_international

    try:
        result = analyze_news(
            company_name=stock_name, news_title=title, link=link,
            pdf_text=pdf_text, source=source, fetch_article=fetch_article,
        )
    except Exception as e:
        print(f"    AI Error: {e}")
        result = {"not_relevant": False, "summary": f"📋 {title}", "error": str(e)}

    if result.get("not_relevant") or not result.get("summary"):
        print(f"    ⏭️  Not relevant to {stock_name}: {title[:55]}")
        return False

    # Post-AI compliance noise filter — catches routine filings that pass
    # title-level filters but produce "Neutral — routine compliance" summaries
    _summary_lower = result["summary"].lower()
    _COMPLIANCE_NOISE = [
        "reg 74(5)", "regulation 74", "dematerialisation", "dematerialization",
        "rematerialisation", "compliance certificate", "secretarial compliance",
        "corporate governance report", "reconciliation of share capital",
        "routine compliance", "routine regulatory", "no upsi",
        "no unpublished price sensitive", "familiarisation programme",
        "preservation of documents", "vigil mechanism", "whistle blower",
        "investor grievance", "stakeholder relationship committee",
        "code of conduct", "annual secretarial",
    ]
    if any(n in _summary_lower for n in _COMPLIANCE_NOISE):
        print(f"    🚫  Compliance noise: {title[:55]}")
        return False

    message = format_telegram_alert(
        company_name=stock_name, bse_code=bse_code, price=price,
        change_pct=change_pct, ai_summary=result["summary"], source=source,
        link=link, flag=flag,
    )
    await _send(message)

    # Feeds the end-of-day brief — see app/store/sent_alerts.py
    record_alert(
        stock_name=stock_name, title=title, summary=result["summary"],
        source=source, link=link, price=str(price), change_pct=str(change_pct),
        region="IN" if flag == "🇮🇳" else "GLOBAL",
    )
    return True


# ─────────────────────────────────────────────
#  LOAD WATCHLISTS
# ─────────────────────────────────────────────

# Via the loader, not the CSV directly, so dashboard edits are honoured —
# see app/store/watchlist.py for why they live outside the CSV.
indian_df = pd.DataFrame(load_indian_watchlist())
global_df = pd.DataFrame(load_global_watchlist())

INDIAN_WATCHLIST = indian_df.to_dict("records")

GLOBAL_WATCHLIST = global_df.to_dict("records")   # full records: symbol, name, exchange

# Name-only list for Google News fetch
GLOBAL_NAMES = [row["name"] for row in GLOBAL_WATCHLIST]

# symbol → full stock record for SEC lookup
GLOBAL_SYMBOL_MAP = {
    str(row.get("symbol", "")).strip().upper(): row
    for row in GLOBAL_WATCHLIST
    if str(row.get("symbol", "")).strip().isalpha()
}

# VIP stocks — get extra coverage (more articles, extra search alias, no filters)
VIP_STOCKS = {
    str(row["name"]).strip(): str(row.get("search_alias", "") or "").strip()
    for row in GLOBAL_WATCHLIST
    if str(row.get("priority", 0)).strip() in ("1", "1.0", "True", "true")
    or row.get("priority") == 1
}
print(f"  VIP global stocks: {list(VIP_STOCKS.keys())}", flush=True)


# ─────────────────────────────────────────────
#  MAIN PIPELINE
# ─────────────────────────────────────────────

LAST_ALERT_FILE = "data/last_alert_time.json"

def _get_last_alert_time() -> float:
    try:
        with open(LAST_ALERT_FILE) as f:
            return json.load(f).get("ts", 0)
    except Exception:
        return 0

def _save_last_alert_time():
    os.makedirs("data", exist_ok=True)
    with open(LAST_ALERT_FILE, "w") as f:
        json.dump({"ts": time.time()}, f)


LIVENESS_FILE = "data/liveness.json"

def _save_liveness():
    """Updated every pipeline run so the external watchdog knows we're alive,
    even on weekend scans that don't send alerts or heartbeat messages."""
    os.makedirs("data", exist_ok=True)
    with open(LIVENESS_FILE, "w") as f:
        json.dump({"ts": time.time()}, f)


# ── Region run-timing ─────────────────────────────────────────────────────────
# Schedule rules (all times IST):
#   Indian news : every 15 min during market hours (09:00–16:00)
#                 every 60 min in the evening (16:00–midnight)
#                 every 30 min in the morning before the open (06:30–09:00)
#   Global news : every 30 min always
# The pipeline still fires on the APScheduler cron (every 15 min weekdays);
# these helpers decide whether each region actually runs this cycle.

_REGION_FILE = "data/region_last_run.json"
_IST = __import__("datetime").timezone(__import__("datetime").timedelta(hours=5, minutes=30))
_MARKET_OPEN  = (9,  0)   # 09:00 IST
_MARKET_CLOSE = (16, 0)   # 16:00 IST
_INDIA_FAST_SECS  = 15 * 60   # 15 min during market hours
_INDIA_SLOW_SECS  = 30 * 60   # 30 min before the open
_INDIA_EVENING_SECS = 60 * 60 # 60 min after the close
_SLACK_SECS       = 600       # last-run is stamped when India finishes; absorbs scan time so 60 stays 60, not 75
_GLOBAL_SECS      = 30 * 60   # 30 min always


def _region_times() -> dict:
    try:
        with open(_REGION_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_region_times(times: dict):
    os.makedirs("data", exist_ok=True)
    with open(_REGION_FILE, "w") as f:
        json.dump(times, f)


def _indian_market_open() -> bool:
    now = __import__("datetime").datetime.now(_IST)
    h, m = now.hour, now.minute
    o_h, o_m = _MARKET_OPEN
    c_h, c_m = _MARKET_CLOSE
    after_open  = (h, m) >= (o_h, o_m)
    before_close = (h, m) < (c_h, c_m)
    return after_open and before_close


def _is_india_holiday() -> bool:
    from app.fetchers.heatmap import INDIA_HOLIDAYS
    return __import__("datetime").datetime.now(_IST).strftime("%Y-%m-%d") in INDIA_HOLIDAYS


def _should_run_india(times: dict) -> bool:
    last = times.get("india", 0)
    elapsed = time.time() - last
    if _is_india_holiday():
        threshold = _INDIA_EVENING_SECS
    elif _indian_market_open():
        threshold = _INDIA_FAST_SECS
    elif __import__("datetime").datetime.now(_IST).hour >= _MARKET_CLOSE[0]:
        threshold = _INDIA_EVENING_SECS
    else:
        threshold = _INDIA_SLOW_SECS
    return elapsed >= threshold - _SLACK_SECS


def _should_run_global(times: dict) -> bool:
    last = times.get("global", 0)
    return time.time() - last >= _GLOBAL_SECS


async def run_pipeline():

    _cycle_started = time.time()
    now_ist = _dt.now(_IST)
    _h, _m = now_ist.hour, now_ist.minute
    if _h < 6 or (_h == 6 and _m < 30):
        print(f"😴 Night sleep (midnight–6:30 AM IST) — skipping [{now_ist.strftime('%H:%M')}]")
        return

    print(f"🚀 Pipeline started [{_dt.now().strftime('%Y-%m-%d %H:%M:%S')}]")
    alerts_sent = 0   # track how many alerts sent this run

    # ── Decide which regions run this cycle ──────
    _rtimes = _region_times()
    run_india  = _should_run_india(_rtimes)
    run_global = _should_run_global(_rtimes)
    _mkt = "market hours" if _indian_market_open() else "off-hours"
    print(f"  Regions this cycle: {'🇮🇳 India' if run_india else '⏭️  India (skip)'}"
          f" | {'🌍 Global' if run_global else '⏭️  Global (skip)'}"
          f"  [{_mkt}]")
    if not run_india and not run_global:
        print("  Both regions on cooldown — nothing to do this cycle.")
        return

    # ── Build watchlist BSE code set ────────────
    watchlist_bse_codes = [
        str(s["BSE Code"]).strip() for s in INDIAN_WATCHLIST
    ]

    # ── DEBUG: print first few to verify format ──
    print(f"  Watchlist BSE codes sample: {watchlist_bse_codes[:5]}")

    # ── Fetch Indian data sources (only when India runs) ─────────────────────
    bse_filings        = []
    nse_filings        = []
    corporate_actions  = []
    financial_results  = []
    rss_news           = []
    india_gnews        = {}   # stock_symbol → [articles]

    if run_india:
        # Every India cycle, not just market hours: most results are filed
        # after the 3:30 PM close (IREDA Q2 landed at 7:31 PM).
        print("📥 Fetching NSE filings...")
        _watchlist_symbols = []
        for s in INDIAN_WATCHLIST:
            _raw = s.get("symbol", "")
            sym = "" if pd.isna(_raw) else str(_raw).strip().upper()
            if sym and sym not in ("", "NAN", "N/A"):
                _watchlist_symbols.append(sym)
        nse_filings = fetch_nse_filings(watchlist_symbols=_watchlist_symbols)

        print("💰 Fetching corporate actions...")
        corporate_actions = fetch_corporate_actions(
            watchlist_bse_codes=watchlist_bse_codes,
            days_back=7,
        )

        print("📊 Fetching BSE financial results...")
        financial_results = fetch_bse_financial_results(
            watchlist_bse_codes=watchlist_bse_codes,
        )

        print("📰 Fetching RSS news...")
        rss_news = fetch_rss_news()

        # ── Google News search for Indian stocks ──────────────────────────
        # BSE gets throttled often, so Google News acts as a backup source.
        # Search using NSE symbol (e.g. "CAMS stock news") for each stock.
        print("🔍 Fetching Google News for Indian stocks...")
        _india_search_list = []
        for s in INDIAN_WATCHLIST:
            _raw = s.get("symbol", "")
            sym = "" if pd.isna(_raw) else str(_raw).strip().upper()
            if sym and sym not in ("", "NAN", "N/A"):
                _india_search_list.append((s["name"], sym))

        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor(max_workers=4) as executor:
            _gnews_futs = {
                name: loop.run_in_executor(
                    executor, fetch_google_news, f"{sym} stock news India"
                )
                for name, sym in _india_search_list
            }
            for name, fut in _gnews_futs.items():
                try:
                    india_gnews[name] = await fut
                except Exception:
                    india_gnews[name] = []

        _gnews_total = sum(len(v) for v in india_gnews.values())
        _gnews_with = sum(1 for v in india_gnews.values() if v)
        print(f"  Google News: {_gnews_total} articles for {_gnews_with}/{len(_india_search_list)} stocks")

        print(f"\n  BSE Filings       : {len(bse_filings)}")
        print(f"  NSE Filings       : {len(nse_filings)}")
        print(f"  Corp Actions      : {len(corporate_actions)}")
        print(f"  Financial Results : {len(financial_results)}")
        print(f"  RSS Items         : {len(rss_news)}")
        print(f"  Google News India : {_gnews_total}")


    # ─────────────────────────────────────────────
    #  🇮🇳 INDIAN STOCKS
    # ─────────────────────────────────────────────

    # ─────────────────────────────────────────────
    #  📊 PRICE MOVERS SCAN (Indian stocks >3%)
    # ─────────────────────────────────────────────

    print("\n📊 Scanning Indian stock price movers (>3%)...")
    hot_stocks = {}   # bse_code → mover data; used below to relax filtering + morning digest
    try:
        # Use Yahoo (.NS/.BO) — NSE's own API returns 403 to cloud-server IPs
        hot_stocks = fetch_indian_movers(INDIAN_WATCHLIST, threshold_pct=3.0)
        if hot_stocks:
            print(f"  🔥 {len(hot_stocks)} movers found: {[m['symbol'] for m in hot_stocks.values()]}")
        else:
            print("  No stocks moving >3% right now")
    except Exception as e:
        print(f"  [Movers Error] {e}")

    # ─────────────────────────────────────────────
    #  🌍 GLOBAL PRICE MOVERS SCAN (>3% up or down, via Yahoo Finance)
    # ─────────────────────────────────────────────

    print("\n🌍 Scanning global stock price movers (>3%)...")
    global_hot_names = {}   # name → mover data; tracked closely below + morning digest
    try:
        global_hot_names = fetch_global_movers(GLOBAL_WATCHLIST, threshold_pct=3.0)
        if global_hot_names:
            print(f"  🔥 {len(global_hot_names)} global movers: {[m['symbol'] for m in global_hot_names.values()]}")
        else:
            print("  No global stocks moving >3% right now")
    except Exception as e:
        print(f"  [Global Movers Error] {e}")

    # ─────────────────────────────────────────────
    #  ☀️ MORNING MOVERS DIGEST  (one message/day, first run at/after 10 AM IST)
    # ─────────────────────────────────────────────
    if should_send_morning_digest():
        print("\n☀️ Sending morning movers digest...")
        try:
            vip_names = set(VIP_STOCKS.keys())

            # Telegram: single combined message (unchanged)
            await send_telegram_only(format_morning_digest(hot_stocks, global_hot_names, vip_names=vip_names))

            # Discord: split by channel so each channel only sees its market
            india_msg  = format_morning_digest_india(hot_stocks)
            global_msg = format_morning_digest_global(global_hot_names, vip_names=vip_names)
            if india_msg:
                await discord_only_india(india_msg)
            if global_msg:
                await discord_only_international(global_msg)

            mark_morning_digest_sent()
            alerts_sent += 1
            print("  ☀️  Morning digest sent!")
        except Exception as e:
            print(f"  [Morning Digest Error] {e}")

    print("\n🇮🇳 Checking Indian stock updates...")
    if not run_india:
        print("  ⏭️  Indian news on cooldown — skipping this cycle")

    for stock in (INDIAN_WATCHLIST if run_india else []):

        stock_name     = stock["name"]
        stock_bse_code = str(stock["BSE Code"]).strip()
        _raw_sym       = stock.get("symbol", "")
        stock_symbol   = "" if pd.isna(_raw_sym) else str(_raw_sym).strip().upper()

        matched_updates = []

        # ── Match BSE filings ──
        for filing in bse_filings:
            filing_code = str(filing.get("bse_code", "")).strip()
            if filing_code == stock_bse_code:
                matched_updates.append({
                    "source": "BSE Filing",
                    "title":  filing["title"],
                    "link":   filing["link"],
                })

        # ── Match NSE filings (by symbol) ──
        for filing in nse_filings:
            if filing.get("symbol", "").upper() == stock_symbol:
                matched_updates.append({
                    "source": "NSE Filing",
                    "title":  filing["title"],
                    "link":   filing["link"],
                })

        # ── Match corporate actions ──
        for action in corporate_actions:
            if str(action.get("bse_code", "")).strip() == stock_bse_code:
                matched_updates.append({
                    "source": f"Corporate Action — {action.get('action_type','')}",
                    "title":  action["title"],
                    "link":   action["link"],
                })

        # ── Match financial results ──────────────
        for result in financial_results:
            if str(result.get("bse_code", "")).strip() == stock_bse_code:
                matched_updates.append({
                    "source": "BSE Financial Results",
                    "title":  result["title"],
                    "link":   result["link"],
                })

        # ── Match RSS by symbol or name ──
        for rss in rss_news:
            if not is_fresh(rss.get("published", ""), threshold_hours=96):   # 4 days — covers weekends
                continue
            # Matching on the full legal name ("... Ltd.") never fired, because
            # headlines don't carry legal suffixes — see app/filters/stock_matcher.py
            if matches_stock(rss["title"], stock_name, stock_symbol):
                matched_updates.append({
                    "source": rss["source"],
                    "title":  rss["title"],
                    "link":   rss["link"],
                })

        # ── Google News articles (searched per stock) ──
        for gnart in india_gnews.get(stock_name, []):
            if not is_fresh(gnart.get("published", ""), threshold_hours=48):
                continue
            if matches_stock(gnart["title"], stock_name, stock_symbol):
                matched_updates.append({
                    "source": "Google News",
                    "title":  gnart["title"],
                    "link":   gnart["link"],
                })

        # Only print stocks with updates (reduces noise)
        if matched_updates:
            print(f"\n  ✅ {stock_name} [{stock_bse_code}]: {len(matched_updates)} updates")
        else:
            # Uncomment below line to debug specific stocks:
            # print(f"  — {stock_name} [{stock_bse_code}]: 0 updates")
            continue

        # ── Process each matched update ──────────

        is_hot                = stock_bse_code in hot_stocks   # moving >3%
        company_alerts_sent   = 0
        max_company_alerts    = 5 if is_hot else 2   # more alerts for hot stocks

        if is_hot:
            print(f"    🔥 HOT STOCK ({hot_stocks[stock_bse_code]['change_pct']}%) — relaxing filter")

        for update in matched_updates[:8]:

            if company_alerts_sent >= max_company_alerts:
                print(f"    ⏭️  Max {max_company_alerts} alerts/company reached for {stock_name}")
                break

            title  = update["title"]
            source = update.get("source", "")

            if is_duplicate(title, link=update.get("link", "")):
                print(f"    ⚠️  Duplicate: {title[:70]}")
                continue

            if not is_hot and not is_high_signal(title):
                print(f"    ❌  Low signal: {title[:70]}")
                continue

            print(f"    📌  Sending: {title[:70]}")

            # ── PDF extraction ───────────────────
            pdf_text = ""
            if ".pdf" in update["link"].lower():
                try:
                    pdf_text = extract_pdf_text(update["link"])
                    print(f"    📄  PDF: {len(pdf_text)} chars")
                except Exception as e:
                    print(f"    PDF Error: {e}")

            # ── Live price (NSE — BSE blocked since Sep 2026) ─
            price_data = {"price": "N/A", "change_pct": "N/A"}
            if stock_symbol:
                try:
                    price_data = fetch_nse_price(stock_symbol)
                except Exception as e:
                    print(f"    NSE Price Error: {e}")

            # ── AI analysis + alerts (OpenAI & Claude, independent) ──
            try:
                sent = await _send_alert(
                    stock_name    = stock_name,
                    bse_code      = stock_bse_code,
                    price         = price_data["price"],
                    change_pct    = price_data["change_pct"],
                    title         = title,
                    link          = update["link"],
                    pdf_text      = pdf_text,
                    source        = update["source"],
                    flag          = "🇮🇳",
                    fetch_article = True,
                )
                if sent:
                    alerts_sent += 1
                    company_alerts_sent += 1
                    print(f"    📲  Sent! [{_dt.now().strftime('%Y-%m-%d %H:%M:%S')}]")
            except Exception as e:
                print(f"    Telegram Error: {e}")


    # ─────────────────────────────────────────────
    #  🔔 BULK & BLOCK DEALS
    # ─────────────────────────────────────────────

    print("\n🔔 Checking bulk/block deals...")

    # Build NSE symbol → stock info lookup
    symbol_to_stock = {
        str(s.get("symbol", "")).strip().upper(): s
        for s in INDIAN_WATCHLIST
        if s.get("symbol") and not pd.isna(s.get("symbol", ""))
        and str(s.get("symbol", "")).strip()
    }
    watchlist_symbols = list(symbol_to_stock.keys())

    bulk_deals  = fetch_bulk_deals(watchlist_symbols)
    block_deals = fetch_block_deals(watchlist_symbols)
    all_deals   = bulk_deals + block_deals
    print(f"  Total deals for watchlist: {len(all_deals)}")

    for deal in all_deals:
        sym   = deal["symbol"]
        stock = symbol_to_stock.get(sym, {})

        stock_name = stock.get("name", sym)
        bse_code   = str(stock.get("BSE Code", "")).strip()
        title      = deal["title"]

        if is_duplicate(title):
            print(f"  ⚠️  Duplicate deal: {title[:70]}")
            continue

        price_data = {"price": "N/A", "change_pct": "N/A"}
        if sym:
            try:
                price_data = fetch_nse_price(sym)
            except Exception:
                pass

        message = format_deal_alert(deal, stock_name, price_data)
        try:
            await send_message(message)
            alerts_sent += 1
            print(f"  📲  Deal alert sent: {title[:60]}")
        except Exception as e:
            print(f"  Deal Telegram Error: {e}")


    # ─────────────────────────────────────────────
    #  👤 INSIDER TRADING
    # ─────────────────────────────────────────────

    print("\n👤 Checking insider trading...")

    # NSE insider API uses NSE symbols — fetch using watchlist_symbols built above
    insider_txns = fetch_insider_trading(watchlist_symbols)

    for txn in insider_txns:
        title  = txn["title"]
        sym    = txn["symbol"]
        stock  = symbol_to_stock.get(sym, {})

        stock_name = stock.get("name", txn.get("company", sym))
        bse_code   = str(stock.get("BSE Code", "")).strip()

        if is_duplicate(title):
            print(f"  ⚠️  Duplicate insider txn: {title[:70]}")
            continue

        price_data = {"price": "N/A", "change_pct": "N/A"}
        if sym:
            try:
                price_data = fetch_nse_price(sym)
            except Exception:
                pass

        message = format_insider_alert(txn, stock_name, price_data)
        try:
            await send_message(message)
            alerts_sent += 1
            print(f"  📲  Insider alert sent: {title[:60]}")
        except Exception as e:
            print(f"  Insider Telegram Error: {e}")


    if run_india:
        _rtimes["india"] = time.time()
        _save_region_times(_rtimes)

    # ─────────────────────────────────────────────
    #  🌍 GLOBAL STOCKS
    # ─────────────────────────────────────────────

    print("\n🌍 Fetching global stock news concurrently...")
    if not run_global:
        print("  ⏭️  Global news on cooldown — skipping this cycle")

    # Fetch all global stocks in parallel (max 10 at a time) instead of one by one
    loop = asyncio.get_event_loop()
    _global_names_this_cycle = GLOBAL_NAMES if run_global else []
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            stock_name: loop.run_in_executor(executor, fetch_google_news, stock_name)
            for stock_name in _global_names_this_cycle
        }
        global_results = {}
        for stock_name, fut in futures.items():
            try:
                global_results[stock_name] = await fut
            except Exception as e:
                print(f"  Google News Error ({stock_name}): {e}")
                global_results[stock_name] = []

    # Retry stocks that returned 0 articles (likely a timeout/rate-limit on first pass)
    empty_stocks = [s for s, arts in global_results.items() if not arts]
    if empty_stocks:
        print(f"  ⚠️  Retrying {len(empty_stocks)} stocks that returned 0 articles...")
        time.sleep(3)
        with ThreadPoolExecutor(max_workers=5) as executor:
            retry_futures = {
                s: loop.run_in_executor(executor, fetch_google_news, s)
                for s in empty_stocks
            }
            for stock_name, fut in retry_futures.items():
                try:
                    result = await fut
                    if result:
                        global_results[stock_name] = result
                        print(f"  ✅  Retry got {len(result)} articles for {stock_name}")
                except Exception:
                    pass

    print(f"  Fetched news for {len(global_results)} global stocks")

    # VIP stocks: run MULTIPLE targeted searches (alias field is "|"-separated)
    # for very strong, deep coverage of ArcelorMittal & Deutsche Telekom.
    if VIP_STOCKS:
        # Build (stock_name, query) pairs — one future per query
        vip_queries = []   # list of (stock_name, query)
        for stock_name, alias in VIP_STOCKS.items():
            queries = [q.strip() for q in str(alias).split("|") if q.strip()]
            for q in queries:
                vip_queries.append((stock_name, q))

        if vip_queries:
            with ThreadPoolExecutor(max_workers=6) as executor:
                vip_futs = [
                    (sn, loop.run_in_executor(executor, fetch_google_news, q))
                    for sn, q in vip_queries
                ]
            added = {}
            for stock_name, fut in vip_futs:
                try:
                    extra = await fut
                    if not extra:
                        continue
                    # Use normalized title comparison (not exact) — same story with slightly
                    # different wording from two search queries would otherwise both get queued
                    existing_norm = {_norm_title(a["title"]) for a in global_results.get(stock_name, [])}
                    new_arts = [a for a in extra if _norm_title(a["title"]) not in existing_norm]
                    global_results[stock_name] = global_results.get(stock_name, []) + new_arts
                    added[stock_name] = added.get(stock_name, 0) + len(new_arts)
                except Exception:
                    pass
            for stock_name, n in added.items():
                print(f"  ⭐  VIP {stock_name}: +{n} extra articles from {len([1 for sn,_ in vip_queries if sn==stock_name])} targeted searches")

    # Junk patterns to block for global stocks — chart pages, data/filler/noise.
    # These are definitionally not material news; blocking them saves AI cost too.
    GLOBAL_JUNK = [
        # Chart / data pages
        "stock price, quote & chart", "technical analysis", "trend, signals & chart",
        "share price -", "stock price -", "share cfd", "stock cfd",
        "short interest", "options activity", "put/call ratio",
        # Fund buy/sell transactions — institutional 13F filings, never material
        "holdings in", "acquires shares of", "grows holdings", "position in",
        "llc buys", "inc. buys", "fund buys", "etf buys",
    ]

    # Regex-based junk patterns (more precise than substring matching)
    import re as _re
    GLOBAL_JUNK_RE = _re.compile(
        r"""
        # ── Fund buy/sell transaction headlines ──────────────────────────────
        # "14,607 Shares in Chevron purchased by..."
        \d[\d,]+\s+shares?\s+in\s
        # "...purchased/sold by ABC Wealth LLC" or "ABC Fund invests in..."
        # Note: "Capital" is intentionally excluded — it appears in real headlines
        # like "Telekom's Capital-Return Push" and causes false positives.
        | (?:purchases?|buys?|invests?\b|acquires?|sold?\s+by|sells?\s+by|reduces?\s+stake)
          .{0,60}
          (?:LLC|LP\b|Wealth\b|Trust\b|Advisors?\b|Management\b|Fund\b|Partners\b)
        | (?:LLC|LP\b|Wealth\b|Trust\b|Advisors?\b|Management\b|Fund\b|Partners\b)
          .{0,60}
          (?:\bpurchases?|\bbuys?|\binvests?\b|\bacquires?|\bsold?\b|\bsells?\b)
        | makes?\s+new\s+\$[\d,]+\s*(?:million|billion)?\s+investment
        | \$[\d,\.]+\s+(?:million|billion)\s+(?:stake|position|investment)\s+in\b
        # ── Routine "stock outperforms / underperforms" filler ────────────────
        | \bstock\s+(?:outperforms?|underperforms?)\s+.{0,30}(?:trading\s+day|competitors?)
        # ── Law firm class-action solicitation notices ────────────────────────
        | law\s+(?:offices?|firm)\s+of\s+\w+.{0,30}(?:announces?|investigat|reminder|alert)
        | (?:ROSEN|BRONSTEIN|POMERANTZ|LEVI\s+&\s+KORSINSKY|WOLF\s+HALDENSTEIN|
            BRAGAR|FARUQI|KESSLER\s+TOPAZ).{0,20}(?:investigat|remind|alert|class\s+action)
        """,
        _re.I | _re.VERBOSE,
    )

    for stock_name, articles in global_results.items():

        is_vip        = stock_name in VIP_STOCKS
        is_hot_global = stock_name in global_hot_names   # moving >3% intraday
        # Option 3: cap articles per stock per cycle — 5 for VIP/hot, 3 for normal.
        # Articles beyond the first 3 are almost always rewrites; the main story
        # is always in positions 1-3. This was measured and confirmed safe.
        max_articles  = 5 if (is_vip or is_hot_global) else 3

        # NO per-stock daily cap, deliberately. A hard cap was added on
        # 7 Aug and removed the same day: it cannot tell a merger
        # announcement from filler, so a stock that hit its quota on routine
        # news would have had a material announcement dropped silently later
        # in the day. Missing material news is far costlier than an extra
        # alert. Repetition is handled by semantic dedup instead
        # (app/filters/story_dedup.py, threshold lowered to 0.72), which
        # suppresses rewrites of the SAME story while letting genuinely new
        # ones through — verified 4 of 8 real headlines suppressed with all
        # distinct stories preserved.
        sent_today = count_today_for_stock(stock_name)
        if sent_today >= 12:
            # Not a cap — just a note in the log so a runaway is visible.
            print(f"  📊  {stock_name}: {sent_today} alerts today (high, still sending)")
        # Freshness: tight windows cut off old stories re-surfacing in Google News
        freshness_hrs = 72 if is_vip else (48 if not is_hot_global else 48)

        if is_hot_global:
            chg = global_hot_names[stock_name]["change_pct"]
            print(f"  🔥  HOT GLOBAL ({chg}%): {stock_name} ({len(articles)} articles)")
        elif is_vip:
            print(f"  ⭐  VIP: {stock_name} ({len(articles)} articles)")
        else:
            print(f"  Found {len(articles)} articles for {stock_name}")

        sent_this_stock = 0

        for article in articles[:max_articles]:

            title     = article["title"]
            link      = article.get("link", "")
            published = article.get("published", "")

            # Require a date
            if not published:
                continue

            if not is_fresh(published, threshold_hours=freshness_hrs):
                if is_vip:
                    print(f"    ⏭️  Too old ({published[:16]}): {title[:50]}")
                continue

            # Block junk (skip even for VIP — these are never material news)
            title_lower = title.lower()
            if any(junk in title_lower for junk in GLOBAL_JUNK):
                continue
            if GLOBAL_JUNK_RE.search(title):
                print(f"    🚫  Junk filter: {title[:70]}")
                continue

            if is_duplicate(title, link=link):
                continue

            # Option 1: stricter materiality for global — only financial events
            # (earnings, M&A, dividends, regulatory) pass; entertainment/product
            # news and analyst target tweaks are blocked. VIP and hot stocks bypass
            # this so we don't miss a breaking story during a price spike.
            if not is_vip and not is_hot_global and not is_high_signal_global(title):
                print(f"    🚫  Global materiality: {title[:70]}")
                continue

            # Option 2: semantic story dedup with tighter threshold for global
            # (0.65 vs 0.72 for Indian) — international media rewrites the same
            # story more aggressively so the gap between rewrites and new stories
            # is wider and a lower threshold is safe.
            if is_same_story(stock_name, title, global_stock=True):
                # Mark as seen so title-dedup catches it next time without an API call
                is_duplicate(title)
                continue

            print(f"    {'⭐' if is_vip else '✅'}  Processing: {title[:70]}")

            try:
                sent = await _send_alert(
                    stock_name    = stock_name,
                    bse_code      = "",
                    price         = "N/A",
                    change_pct    = "N/A",
                    title         = title,
                    link          = link,
                    pdf_text      = "",
                    source        = "Google News",
                    flag          = "🌍",
                    fetch_article = True,   # no pdf_text — each AI fetches the article
                )
                if sent:
                    alerts_sent += 1
                    sent_this_stock += 1
                    # Store embedding so future same-story articles are suppressed
                    record_sent_story(stock_name, title)
                    print(f"    📲  Sent! [{_dt.now().strftime('%Y-%m-%d %H:%M:%S')}]")
            except Exception as e:
                print(f"    Telegram Error: {e}")

    # ─────────────────────────────────────────────
    #  🇺🇸 SEC FILINGS (US stocks — 8-K, 10-Q, 10-K)
    # ─────────────────────────────────────────────

    print("\n🇺🇸 Fetching SEC EDGAR filings...")
    if not run_global:
        print("  ⏭️  Global on cooldown — skipping SEC filings")
    try:
        sec_filings = fetch_sec_filings(GLOBAL_WATCHLIST if run_global else [], days_back=7)
        print(f"  SEC Filings: {len(sec_filings)}")

        for filing in sec_filings:
            ticker  = filing["ticker"]
            title   = filing["title"]
            link    = filing["link"]
            source  = filing["source"]
            company = filing.get("company", ticker)

            if is_duplicate(title, link=link):
                continue

            print(f"  📌  SEC: {title[:80]}")

            # Fetch filing text — use SEC extractor (handles HTML + proper headers)
            pdf_text = ""
            try:
                pdf_text = extract_sec_filing_text(link)
                if pdf_text:
                    print(f"    📄  Extracted {len(pdf_text)} chars")
            except Exception as ex:
                print(f"    SEC fetch error: {ex}")

            try:
                sent = await _send_alert(
                    stock_name    = company,
                    bse_code      = ticker,
                    price         = "N/A",
                    change_pct    = "N/A",
                    title         = title,
                    link          = link,
                    pdf_text      = pdf_text,
                    source        = source,
                    flag          = "🇺🇸",
                    fetch_article = not bool(pdf_text),
                )
                if sent:
                    alerts_sent += 1
                    print("    📲  SEC alert sent!")
            except Exception as e:
                print(f"    Telegram Error: {e}")

    except Exception as e:
        print(f"  [SEC] Pipeline error: {e}")


    if run_global:
        _rtimes["global"] = time.time()
        _save_region_times(_rtimes)

    # ─────────────────────────────────────────────
    #  📊 FII/DII DAILY DIGEST  (sent once after 5:30pm IST)
    # ─────────────────────────────────────────────

    if should_send_fii_dii():
        print("\n📊 Fetching FII/DII data...")
        fii_dii = fetch_fii_dii_data()
        if fii_dii:
            fii_msg = format_fii_dii_message(fii_dii)
            if fii_msg:
                try:
                    await send_message(fii_msg)
                    mark_fii_dii_sent()
                    alerts_sent += 1
                    print("  📲  FII/DII digest sent!")
                except Exception as e:
                    print(f"  FII/DII Telegram Error: {e}")
        else:
            print("  [FII/DII] No data available yet — will retry next cycle")


    # ── Heartbeat: notify if no alerts for 1 hour ──
    if alerts_sent > 0:
        _save_last_alert_time()
    else:
        last_alert  = _get_last_alert_time()
        mins_silent = (time.time() - last_alert) / 60
        if mins_silent >= 60:
            try:
                await send_message(
                    "🤖 <b>Portfolio Radar — Status Update</b>\n\n"
                    "✅ Bot is running\n"
                    "📭 No new updates on your portfolio stocks in the last 1 hour"
                )
                _save_last_alert_time()
                print("    📲  Heartbeat sent (no updates for 1 hour)")
            except Exception as e:
                print(f"    Heartbeat Error: {e}")

    # ── Liveness: tell the external watchdog we ran ──
    # Separate from last_alert_time.json so the heartbeat message logic is
    # unchanged. Without this, weekend scans (every 60 min) that land < 60 min
    # after a mid-hour restart skip the heartbeat, last_alert_time.json goes
    # stale at 75 min, and the watchdog restarts a perfectly healthy bot.
    _save_liveness()

    # Duration is logged because cycle overrun is what starves everything else
    # on this single-core box. During market hours both regions may run (India
    # every 15 min, global every 30 min), so the worst-case cycle is when both
    # run together — warn if it exceeds the 15-min base interval.
    _dur = time.time() - _cycle_started
    _flag = "  ⚠️ OVERRAN 15-min interval" if _dur > 900 else ""
    print(f"\n✅ Pipeline completed in {_dur/60:.1f} min "
          f"({alerts_sent} alerts sent){_flag}")


# ─────────────────────────────────────────────
#  SCHEDULER
# ─────────────────────────────────────────────

_pipeline_lock = __import__("threading").Lock()


def _run_pipeline_once():
    """One pipeline at a time. The startup run happens in a background thread
    so the scheduler is live from the first second; a cron tick that lands while
    it is still running is skipped rather than overlapping (1 GB box)."""
    if not _pipeline_lock.acquire(blocking=False):
        print("⏭️  Previous pipeline still running — skipping this tick")
        return
    try:
        asyncio.run(run_pipeline())
    finally:
        _pipeline_lock.release()


def start_scheduler():

    scheduler = BlockingScheduler(timezone="Asia/Kolkata")

    # Weekdays (Mon–Fri): every 15 minutes.
    # Briefly moved to 20 min on 7 Aug to slow the memory leak, then reverted
    # the same day once the leak was fixed at source (pdfplumber page caches
    # — see app/ai/pdf_parser.py) and the dead Nitter path was removed, which
    # returned up to 3.7 min per cycle. Cycles now fit 15 min comfortably.
    scheduler.add_job(
        _run_pipeline_once,
        "cron",
        day_of_week="mon-fri",
        minute="0,15,30,45",
        max_instances=1,
        misfire_grace_time=600,
    )

    # Weekday 4:00 PM IST: portfolio heatmap to Discord
    scheduler.add_job(
        generate_and_send_heatmap,
        "cron",
        day_of_week="mon-fri",
        hour=16,
        minute=0,
        max_instances=1,
        misfire_grace_time=600,
    )

    # Weekday 6:40 AM IST: global portfolio heatmap (10 min after bot start to avoid miss)
    scheduler.add_job(
        generate_and_send_global_heatmap,
        "cron",
        day_of_week="mon-sat",
        hour=6,
        minute=40,
        max_instances=1,
        misfire_grace_time=600,
    )

    # 1st and 15th of month, 10:00 AM IST: alert stats summary
    scheduler.add_job(
        generate_and_send_alert_stats,
        "cron",
        day="1,15",
        hour=10,
        minute=0,
        max_instances=1,
        misfire_grace_time=600,
    )

    # Saturday 5:00 PM IST: weekly performance summary (top gainers/losers)
    scheduler.add_job(
        generate_and_send_weekly_summary,
        "cron",
        day_of_week="sat",
        hour=17,
        minute=0,
        max_instances=1,
        misfire_grace_time=600,
    )

    # Weekends (Sat–Sun): every 60 minutes — markets closed, low activity
    scheduler.add_job(
        _run_pipeline_once,
        "cron",
        day_of_week="sat,sun",
        minute="0",
        max_instances=1,
        misfire_grace_time=600,
    )

    print("✅ Scheduler started")
    print("   📅 Weekdays (Mon–Fri): every 15 minutes")
    print("   📊 Weekdays 4:00 PM: India heatmap")
    print("   🌍 Mon–Sat 6:40 AM: global heatmap")
    print("   📈 Saturday 5:00 PM: weekly performance summary")
    print("   📊 1st & 15th 10:00 AM: alert stats summary")
    print("   😴 Midnight–6:30 AM: night sleep (pipeline skipped)")
    print("   📅 Weekends (Sat–Sun): every 60 minutes")
    # Startup scan runs in the background. It used to run BEFORE scheduler.start(),
    # so a restart just before a scheduled job (e.g. 3:59 PM, heatmap at 4:00)
    # let the job's slot pass unseen and it was skipped until the next day.
    print("▶️  Running first pipeline now (background)...\n")
    __import__("threading").Thread(target=_run_pipeline_once, name="first-pipeline", daemon=True).start()

    scheduler.start()