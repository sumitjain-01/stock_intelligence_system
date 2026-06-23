"""
command_handler.py
------------------
Two-way Telegram bot — responds to commands sent via DM to your bot.
Uses raw Telegram Bot API with long-polling (no extra dependencies).
Runs as a background daemon thread alongside the main scheduler.

HOW TO USE:
  Open Telegram → search your bot by name → send it a DM → type /help

COMMANDS:
  /price IRCTC        — live price by NSE symbol
  /price 542830       — live price by BSE code
  /prices             — prices for ALL watchlist stocks
  /news GRAPHITE      — latest BSE filings for a stock
  /watchlist          — show all tracked stocks
  /add Name 544092 SYMBOL — add a stock to watchlist
  /remove IRCTC       — remove a stock from watchlist
  /status             — bot health, uptime, watchlist count
  /help               — all commands
"""

import os
import time
import threading
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta

# ── Config ────────────────────────────────────────────────────────────────────

BOT_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
INDIAN_CSV  = "indian_watchlist.csv"
GLOBAL_CSV  = "global_watchlist.csv"
IST         = timezone(timedelta(hours=5, minutes=30))

_TOR_PROXY = {"http": "socks5h://127.0.0.1:9050", "https": "socks5h://127.0.0.1:9050"}

_start_time = time.time()   # set at module load = bot start time


# ── Telegram API helpers ──────────────────────────────────────────────────────

def _send(chat_id: str, text: str):
    """Send an HTML reply to a chat."""
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data={
                "chat_id":                  chat_id,
                "text":                     text,
                "parse_mode":               "HTML",
                "disable_web_page_preview": True,
            },
            proxies=_TOR_PROXY,
            timeout=30,
        )
        result = resp.json()
        if not result.get("ok"):
            # HTML parse error → retry as plain text
            err = result.get("description", "")
            if "parse" in err.lower() or "entity" in err.lower():
                clean = text.replace("<b>","").replace("</b>","").replace("<pre>","").replace("</pre>","").replace("<code>","").replace("</code>","").replace("<a href","").replace("</a>","")
                requests.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                    data={"chat_id": chat_id, "text": clean, "disable_web_page_preview": True},
                    proxies=_TOR_PROXY,
                    timeout=30,
                )
    except Exception as e:
        print(f"[CMD] Send error: {e}")


def _get_updates(offset: int, timeout: int = 25) -> list:
    """Long-poll Telegram for new messages."""
    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
            params={
                "offset":          offset,
                "timeout":         timeout,
                "allowed_updates": ["message"],
            },
            proxies=_TOR_PROXY,
            timeout=timeout + 10,
        )
        if resp.status_code == 200:
            return resp.json().get("result", [])
    except Exception as e:
        if "timed out" not in str(e).lower():
            print(f"[CMD] Poll error: {e}")
    return []


# ── Watchlist helpers ─────────────────────────────────────────────────────────

def _load_indian() -> pd.DataFrame:
    return pd.read_csv(INDIAN_CSV)


def _find_stock(query: str) -> dict | None:
    """Find a stock by NSE symbol, BSE code, or partial name."""
    df = _load_indian()
    q  = query.strip().upper()
    for _, row in df.iterrows():
        sym  = str(row.get("symbol",   "")).strip().upper()
        code = str(row.get("BSE Code", "")).strip()
        name = str(row.get("name",     "")).strip().upper()
        if sym == q or code == q or q in name:
            return row.to_dict()
    return None


# ── Batch price helper (single NSE session for speed) ─────────────────────────

def _fetch_prices_batch(stocks: list) -> dict:
    """
    Fetch NSE prices for a list of stocks using a single session.
    Returns dict: {bse_code: {"price": "X", "change_pct": "+Y"}}
    Falls back to BSE price if NSE fails.
    """
    from app.fetchers.corporate_actions import fetch_bse_price

    NSE_HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept":     "application/json, text/plain, */*",
        "Referer":    "https://www.nseindia.com/",
    }

    session = requests.Session()
    session.headers.update(NSE_HEADERS)
    results = {}

    # Single cookie handshake for all stocks
    try:
        session.get("https://www.nseindia.com", timeout=10)
        time.sleep(0.5)
    except Exception:
        pass

    for stock in stocks:
        bse_code = str(stock.get("BSE Code", "")).strip()
        nse_sym  = str(stock.get("symbol",   "")).strip().upper()

        price_data = {"price": "N/A", "change_pct": "N/A"}

        # Try NSE with shared session
        if nse_sym and nse_sym.lower() not in ("nan", ""):
            try:
                resp = session.get(
                    f"https://www.nseindia.com/api/quote-equity?symbol={nse_sym}",
                    timeout=8,
                )
                if resp.status_code == 200:
                    pi  = resp.json().get("priceInfo", {})
                    raw = str(pi.get("lastPrice", "N/A")).replace(",", "")
                    chg = str(pi.get("pChange",   "N/A")).replace(",", "")
                    try:
                        float(raw)
                        c   = float(chg)
                        price_data = {
                            "price":      raw,
                            "change_pct": f"+{c:.2f}" if c >= 0 else f"{c:.2f}",
                        }
                    except Exception:
                        pass
            except Exception:
                pass

        # BSE fallback
        if price_data["price"] == "N/A" and bse_code:
            try:
                price_data = fetch_bse_price(bse_code)
            except Exception:
                pass

        results[bse_code] = price_data
        time.sleep(0.15)  # gentle throttle

    return results


# ── Command Handlers ──────────────────────────────────────────────────────────

def cmd_help(chat_id: str, args: str):
    _send(chat_id,
        "🤖 <b>Portfolio Radar — Commands</b>\n\n"
        "<b>💰 Prices</b>\n"
        "  /price IRCTC — price by NSE symbol\n"
        "  /price 542830 — price by BSE code\n"
        "  /prices — all watchlist prices\n\n"
        "<b>📰 News</b>\n"
        "  /news GRAPHITE — latest filings for a stock\n\n"
        "<b>📋 Watchlist</b>\n"
        "  /watchlist — show all tracked stocks\n"
        "  /add Belrise Industries 544092 BELRISE\n"
        "  /remove IRCTC\n\n"
        "<b>⚙️ Bot</b>\n"
        "  /status — uptime, watchlist count\n"
        "  /help — this message"
    )


def cmd_price(chat_id: str, args: str):
    from app.fetchers.corporate_actions import fetch_bse_price, fetch_nse_price

    query = args.strip().upper()
    if not query:
        _send(chat_id, "Usage: /price IRCTC  or  /price 542830")
        return

    stock    = _find_stock(query)
    bse_code = ""
    nse_sym  = ""
    name     = query

    if stock:
        bse_code = str(stock.get("BSE Code", "")).strip()
        nse_sym  = str(stock.get("symbol",   "")).strip().upper()
        name     = str(stock.get("name",     query)).strip()
    elif query.isdigit():
        bse_code = query
    else:
        nse_sym = query

    price_data = {"price": "N/A", "change_pct": "N/A"}
    if bse_code:
        price_data = fetch_bse_price(bse_code)
    if price_data["price"] == "N/A" and nse_sym:
        price_data = fetch_nse_price(nse_sym)

    if price_data["price"] == "N/A":
        _send(chat_id, f"❌ Could not fetch price for <b>{query}</b>\nCheck the symbol or BSE code.")
        return

    price  = price_data["price"]
    change = price_data["change_pct"]

    try:
        arrow = "📈" if float(str(change).replace("+","")) >= 0 else "📉"
    except Exception:
        arrow = "📊"

    line2 = ""
    if bse_code and nse_sym:
        line2 = f"\nBSE: {bse_code}  |  NSE: {nse_sym}"
    elif bse_code:
        line2 = f"\nBSE: {bse_code}"
    elif nse_sym:
        line2 = f"\nNSE: {nse_sym}"

    _send(chat_id,
        f"🇮🇳 <b>{name}</b>{line2}\n\n"
        f"{arrow} CMP: ₹{price}  ({change}%)"
    )


def cmd_prices(chat_id: str, args: str):
    df = _load_indian()
    _send(chat_id, f"⏳ Fetching prices for {len(df)} stocks... (~30 seconds)")

    stocks     = df.to_dict("records")
    price_map  = _fetch_prices_batch(stocks)

    lines = []
    for stock in stocks:
        bse_code = str(stock.get("BSE Code", "")).strip()
        nse_sym  = str(stock.get("symbol",   "")).strip().upper()
        label    = nse_sym if nse_sym and nse_sym.lower() != "nan" else bse_code
        pd_data  = price_map.get(bse_code, {"price": "N/A", "change_pct": "N/A"})
        price    = pd_data.get("price",      "N/A")
        change   = pd_data.get("change_pct", "N/A")

        if price != "N/A":
            try:
                dot = "🟢" if float(str(change).replace("+","")) >= 0 else "🔴"
            except Exception:
                dot = "⚪"
            lines.append(f"{dot} {label:<13} ₹{price:<10} {change}%")
        else:
            lines.append(f"⚪ {label:<13} N/A")

    # Send in chunks of 20 rows
    now_str = datetime.now(IST).strftime("%d %b %I:%M %p IST")
    for i in range(0, len(lines), 20):
        header = f"📊 <b>Watchlist Prices — {now_str}</b>\n\n" if i == 0 else ""
        _send(chat_id, header + "<pre>" + "\n".join(lines[i:i+20]) + "</pre>")


def cmd_watchlist(chat_id: str, args: str):
    df    = _load_indian()
    lines = []
    for i, (_, row) in enumerate(df.iterrows(), 1):
        name = str(row.get("name",     "")).strip()[:32]
        bse  = str(row.get("BSE Code", "")).strip()
        sym  = str(row.get("symbol",   "")).strip()
        sym  = sym if sym.lower() != "nan" else "—"
        lines.append(f"{i:2}. {sym:<13} {bse}  {name}")

    for i in range(0, len(lines), 25):
        header = f"📋 <b>Watchlist ({len(df)} stocks)</b>\n\n" if i == 0 else ""
        _send(chat_id, header + "<pre>" + "\n".join(lines[i:i+25]) + "</pre>")


def cmd_news(chat_id: str, args: str):
    query = args.strip()
    if not query:
        _send(chat_id, "Usage: /news GRAPHITE  or  /news Dixon")
        return

    stock = _find_stock(query)
    if not stock:
        _send(chat_id, f"❌ <b>{query}</b> not found in your watchlist.\nCheck spelling or use BSE code.")
        return

    bse_code = str(stock.get("BSE Code", "")).strip()
    name     = str(stock.get("name",     query)).strip()

    _send(chat_id, f"⏳ Fetching latest filings for <b>{name}</b>...")

    # Hit BSE API filtered to this company
    try:
        BSE_API = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
        HEADERS = {
            "User-Agent": "Mozilla/5.0",
            "Accept":     "application/json",
            "Referer":    "https://www.bseindia.com/",
            "Origin":     "https://www.bseindia.com",
        }
        session = requests.Session()
        session.headers.update(HEADERS)
        session.get("https://www.bseindia.com", timeout=8)
        time.sleep(0.4)

        resp = session.get(
            BSE_API,
            params={"pageno": 1, "strCat": "-1", "strPrevDate": "", "strScrip": bse_code,
                    "strSearch": "P", "strToDate": "", "strType": "C", "subcategory": "-1"},
            timeout=12,
        )
        rows = resp.json().get("Table", []) if resp.status_code == 200 else []
    except Exception as e:
        _send(chat_id, f"❌ Error fetching filings: {e}")
        return

    if not rows:
        _send(chat_id, f"📭 No recent filings found for <b>{name}</b>.")
        return

    lines = [f"📰 <b>Latest filings — {name}</b>\n"]
    for i, row in enumerate(rows[:5], 1):
        title      = str(row.get("NEWSSUB",        "")).strip()[:90]
        attachment = str(row.get("ATTACHMENTNAME", "")).strip()
        date_str   = str(row.get("NEWS_DT",        "")).strip()[:10]
        link = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attachment}" if attachment else ""

        lines.append(f"<b>{i}. {title}</b>")
        if date_str:
            lines.append(f"   📅 {date_str}")
        if link:
            lines.append(f'   <a href="{link}">🔗 View filing</a>')
        lines.append("")

    _send(chat_id, "\n".join(lines))


def cmd_add(chat_id: str, args: str):
    """
    Usage: /add Company Name 544092 SYMBOL
    Parser: last token that is all-alpha (≤12 chars) = NSE symbol (auto-uppercased)
            last 4-7 digit token = BSE code
            everything else = company name
    """
    parts = args.strip().split()
    if len(parts) < 2:
        _send(chat_id,
            "Usage: /add <Company Name> <BSE Code> <NSE Symbol>\n"
            "Example: /add Belrise Industries 544092 BELRISE"
        )
        return

    bse_code   = ""
    nse_sym    = ""
    name_parts = []

    # First pass: find BSE code (numeric)
    remaining = []
    for p in parts:
        if not bse_code and p.isdigit() and 4 <= len(p) <= 7:
            bse_code = p
        else:
            remaining.append(p)

    # Second pass: last all-alpha token (≤12 chars) = NSE symbol
    # Walk from the end so we grab the symbol even if mixed-case
    for i in range(len(remaining) - 1, -1, -1):
        p = remaining[i]
        if p.isalpha() and len(p) <= 12:
            nse_sym = p.upper()
            remaining.pop(i)
            break

    name = " ".join(remaining).strip()

    if not name or not bse_code:
        _send(chat_id,
            "❌ Couldn't parse. Make sure to include:\n"
            "• Company name\n"
            "• BSE code (numeric)\n"
            "• NSE symbol\n\n"
            "Example: /add Belrise Industries 544092 BELRISE"
        )
        return

    df = _load_indian()
    if bse_code in df["BSE Code"].astype(str).str.strip().values:
        _send(chat_id, f"⚠️ BSE code <b>{bse_code}</b> is already in your watchlist.")
        return

    new_row = pd.DataFrame([{
        "name":     name,
        "BSE Code": int(bse_code),
        "symbol":   nse_sym,
        "exchange": "BSE",
    }])
    df = pd.concat([df, new_row], ignore_index=True)
    df.to_csv(INDIAN_CSV, index=False)

    _send(chat_id,
        f"✅ <b>{name}</b> added to watchlist!\n"
        f"BSE: {bse_code}  |  NSE: {nse_sym}\n\n"
        "🔄 <i>Restarting bot to start tracking immediately...</i>"
    )

    # Restart bot in background so the reply sends first
    import subprocess, sys, os
    def _restart():
        time.sleep(2)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    threading.Thread(target=_restart, daemon=True).start()


def cmd_remove(chat_id: str, args: str):
    query = args.strip()
    if not query:
        _send(chat_id, "Usage: /remove IRCTC  or  /remove 542830")
        return

    df = _load_indian()
    q  = query.upper()
    mask = (
        (df["symbol"].astype(str).str.strip().str.upper() == q) |
        (df["BSE Code"].astype(str).str.strip() == q) |
        (df["name"].str.upper().str.contains(q, na=False))
    )
    matches = df[mask]

    if matches.empty:
        _send(chat_id, f"❌ <b>{query}</b> not found in watchlist.")
        return

    if len(matches) > 1:
        names = "\n".join(f"• {r['name']} ({r['BSE Code']})" for _, r in matches.iterrows())
        _send(chat_id, f"⚠️ Multiple matches:\n{names}\n\nUse the exact BSE code to remove.")
        return

    removed = matches.iloc[0]
    df = df[~mask].reset_index(drop=True)
    df.to_csv(INDIAN_CSV, index=False)

    _send(chat_id,
        f"✅ <b>{removed['name']}</b> removed from watchlist.\n\n"
        "⚠️ <i>Will stop tracking after next bot restart.</i>"
    )


def cmd_id(chat_id: str, args: str):
    """Reply with this chat's ID — useful for configuring the bot."""
    _send(chat_id, f"🆔 <b>Chat ID:</b> <code>{chat_id}</code>\n\nShare this with the bot admin to configure alert delivery.")


def cmd_status(chat_id: str, args: str):
    uptime_secs  = int(time.time() - _start_time)
    hours, rem   = divmod(uptime_secs, 3600)
    mins         = rem // 60
    now_str      = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")

    try:
        df_indian = _load_indian()
        indian_count = len(df_indian)
    except Exception:
        indian_count = 0

    try:
        df_global    = pd.read_csv(GLOBAL_CSV)
        global_count = len(df_global)
    except Exception:
        global_count = 0

    _send(chat_id,
        f"🤖 <b>Portfolio Radar — Status</b>\n\n"
        f"✅ Bot is running\n"
        f"🕐 {now_str}\n"
        f"⏱ Uptime: {hours}h {mins}m\n\n"
        f"📋 Watchlist: {indian_count} Indian + {global_count} Global\n"
        f"⏰ Pipeline: every 15 min\n"
        f"🔔 Sources: BSE Filings, BSE Results, Corporate Actions,\n"
        f"   RSS News, Bulk/Block Deals, Insider Trading, FII/DII"
    )


# ── Command Router ────────────────────────────────────────────────────────────

COMMANDS = {
    "/help":      cmd_help,
    "/start":     cmd_help,
    "/price":     cmd_price,
    "/prices":    cmd_prices,
    "/watchlist": cmd_watchlist,
    "/wl":        cmd_watchlist,   # shortcut
    "/news":      cmd_news,
    "/add":       cmd_add,
    "/remove":    cmd_remove,
    "/rm":        cmd_remove,      # shortcut
    "/status":    cmd_status,
    "/id":        cmd_id,
}


def _handle_message(message: dict):
    chat_id = str(message.get("chat", {}).get("id", ""))
    text    = message.get("text", "").strip()
    if not text or not text.startswith("/"):
        return

    parts   = text.split(None, 1)
    cmd     = parts[0].split("@")[0].lower()   # strip @botname suffix
    args    = parts[1].strip() if len(parts) > 1 else ""

    handler = COMMANDS.get(cmd)
    if handler:
        user = message.get("from", {})
        print(f"[CMD] {cmd} '{args[:40]}' from {user.get('username','?')} ({chat_id})")
        try:
            handler(chat_id, args)
        except Exception as e:
            print(f"[CMD] Error in {cmd}: {e}")
            _send(chat_id, f"❌ Error: {e}")
    else:
        _send(chat_id,
            f"❓ Unknown command: <code>{cmd}</code>\n"
            "Type /help to see all available commands."
        )


# ── Polling Loop ──────────────────────────────────────────────────────────────

def _poll_loop():
    """Runs forever — long-polls Telegram every 25 seconds for new messages."""
    offset = 0
    print("[CMD] Command handler polling started")

    while True:
        try:
            updates = _get_updates(offset, timeout=25)
            for update in updates:
                offset = update["update_id"] + 1
                msg    = update.get("message", {})
                if msg:
                    _handle_message(msg)
        except Exception as e:
            print(f"[CMD] Poll loop error: {e}")
            time.sleep(5)


def start_command_handler():
    """Start command handler in a background daemon thread."""
    t = threading.Thread(target=_poll_loop, daemon=True, name="CmdHandler")
    t.start()
    print("✅ Two-way bot active — DM your bot to use /price, /news, /watchlist etc.")
    return t
