"""
heatmap.py
----------
Generates a portfolio heatmap image (PNG) from live NSE prices
and sends it to Discord at market close.

Uses Yahoo Finance chart API (same as indices.py) for prices.
Uses Pillow for image generation — no matplotlib needed.
"""

import csv
import io
import math
import os
import time
import random
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from app.fetchers.yahoo_symbols import yahoo_candidates
from app.telegram.bot_sender import telegram_request
from PIL import Image, ImageDraw, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))

INDIA_HOLIDAYS = {
    # 2027 BSE/NSE trading holidays (weekday closures only)
    "2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26",
    "2027-04-14", "2027-04-15", "2027-04-19", "2027-05-17",
    "2027-06-16", "2027-10-29",
}

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
}

def _discord_webhook_india():
    return os.getenv("DISCORD_WEBHOOK_INDIA", os.getenv("DISCORD_WEBHOOK_URL", ""))

def _discord_webhook_international():
    return os.getenv("DISCORD_WEBHOOK_INTERNATIONAL", os.getenv("DISCORD_WEBHOOK_URL", ""))

def _tg_token():
    return os.getenv("TELEGRAM_BOT_TOKEN", "")

def _tg_chat():
    return os.getenv("TELEGRAM_CHAT_ID", "")


INDIAN_WATCHLIST = os.path.join(os.path.dirname(__file__), "..", "..", "indian_watchlist.csv")
GLOBAL_WATCHLIST = os.path.join(os.path.dirname(__file__), "..", "..", "global_watchlist.csv")

# ── Color scale ─────────────────────────────────────────────────────────
def _color_for_pct(pct: float) -> tuple:
    if pct >= 5:    return (5, 46, 22)
    if pct >= 3:    return (20, 83, 45)
    if pct >= 2:    return (22, 101, 52)
    if pct >= 1:    return (21, 128, 61)
    if pct >= 0.5:  return (22, 163, 74)
    if pct > 0.1:   return (26, 92, 50)
    if pct >= -0.1: return (31, 41, 55)
    if pct >= -0.5: return (107, 33, 33)
    if pct >= -1:   return (127, 29, 29)
    if pct >= -2:   return (153, 27, 27)
    if pct >= -3:   return (185, 28, 28)
    if pct >= -4:   return (127, 29, 29)
    return (69, 10, 10)


def _text_color(pct: float) -> tuple:
    if abs(pct) < 0.1:
        return (148, 163, 184)
    return (240, 240, 240)


# ── Load watchlist ──────────────────────────────────────────────────────
_FONT_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "fonts")
FONT_REG = os.path.normpath(os.path.join(_FONT_DIR, "DejaVuSans.ttf"))
FONT_BOLD = os.path.normpath(os.path.join(_FONT_DIR, "DejaVuSans-Bold.ttf"))


def _load_watchlist(region: str = "india") -> list:
    from app.store.watchlist import load_indian_watchlist, load_global_watchlist
    rows = load_indian_watchlist() if region == "india" else load_global_watchlist()
    stocks = []
    for row in rows:
        sym = str(row.get("symbol", "") or "").strip()
        if sym:
            stocks.append({"symbol": sym, "name": str(row.get("name", "") or "").strip(),
                           "exchange": str(row.get("exchange", "") or "").strip()})
    return stocks


HEATMAP_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data", "heatmaps")


def save_heatmap(img: bytes, region: str) -> str:
    """Keep a copy for the web dashboard. Overwrites the same day's file."""
    try:
        os.makedirs(HEATMAP_DIR, exist_ok=True)
        path = os.path.join(HEATMAP_DIR, f"{region}_{datetime.now(IST).strftime('%Y-%m-%d')}.png")
        with open(path, "wb") as f:
            f.write(img)
        return path
    except Exception as e:
        print(f"[Heatmap] archive save failed (ignored): {e}")
        return ""


# ── Fetch price from Yahoo ──────────────────────────────────────────────
def _fetch_price(symbol: str) -> dict | None:
    for suffix in (".NS", ".BO"):
        yahoo_sym = f"{symbol}{suffix}"
        try:
            r = requests.get(
                YAHOO_CHART.format(yahoo_sym),
                headers=YH_HEADERS,
                timeout=15,
            )
            if r.status_code != 200:
                continue
            meta = r.json()["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("previousClose") or meta.get("chartPreviousClose")
            if not price or not prev:
                continue
            chg = price - prev
            pct = (chg / prev) * 100.0
            return {"price": price, "change": chg, "pct": pct}
        except Exception:
            continue
    return None


def _fetch_price_global(symbol: str, exchange: str = "") -> dict | None:
    for yahoo_sym in yahoo_candidates(symbol, exchange):
        try:
            r = requests.get(
                YAHOO_CHART.format(yahoo_sym),
                headers=YH_HEADERS,
                timeout=15,
            )
            if r.status_code != 200:
                continue
            meta = r.json()["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("previousClose") or meta.get("chartPreviousClose")
            if not price or not prev:
                continue
            chg = price - prev
            pct = (chg / prev) * 100.0
            return {"price": price, "change": chg, "pct": pct}
        except Exception:
            continue
    return None


def _fetch_all_prices(stocks: list, region: str = "india") -> list:
    fetch_fn = _fetch_price if region == "india" else _fetch_price_global
    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {}
        for s in stocks:
            time.sleep(random.uniform(0.05, 0.15))
            args = (s["symbol"],) if region == "india" else (s["symbol"], s.get("exchange", ""))
            futures[pool.submit(fetch_fn, *args)] = s

        for future in as_completed(futures):
            s = futures[future]
            data = future.result()
            if data:
                results.append({
                    "symbol": s["symbol"],
                    "name": s["name"],
                    **data,
                })
    results.sort(key=lambda x: x["pct"], reverse=True)
    return results


# ── Fetch indices ───────────────────────────────────────────────────────
def _fetch_index(symbol: str, name: str) -> dict | None:
    try:
        url = YAHOO_CHART.format(symbol).replace("range=1d", "range=5d")
        r = requests.get(url, headers=YH_HEADERS, timeout=15)
        if r.status_code != 200:
            return None
        data = r.json()["chart"]["result"][0]
        meta = data["meta"]
        price = meta.get("regularMarketPrice")
        if not price:
            return None
        pct = meta.get("regularMarketChangePercent")
        if pct is not None:
            chg = price * pct / (100.0 + pct)
            return {"name": name, "price": price, "change": chg, "pct": pct}
        closes = data["indicators"]["quote"][0].get("close", [])
        valid = [c for c in closes[:-1] if c is not None]
        if valid:
            prev = valid[-1]
            chg = price - prev
            return {"name": name, "price": price, "change": chg, "pct": (chg / prev) * 100.0}
        return None
    except Exception:
        return None


# ── Generate heatmap image ──────────────────────────────────────────────
def generate_heatmap(stocks: list, indices: list = None, title: str = "Sambhavna Portfolio") -> bytes:
    if not stocks:
        return b""

    n = len(stocks)
    cols = 12
    rows = math.ceil(n / cols)

    cell_w = 210
    cell_h = 136
    header_h = 84
    legend_h = 44
    footer_h = 56
    img_w = cols * cell_w + 4
    img_h = header_h + legend_h + rows * cell_h + footer_h + 4

    img = Image.new("RGB", (img_w, img_h), (15, 23, 42))
    draw = ImageDraw.Draw(img)

    try:
        font_sym = ImageFont.truetype(FONT_BOLD, 22)
        font_price = ImageFont.truetype(FONT_REG, 18)
        font_chg = ImageFont.truetype(FONT_BOLD, 20)
        font_pct = ImageFont.truetype(FONT_REG, 18)
        font_header = ImageFont.truetype(FONT_BOLD, 26)
        font_small = ImageFont.truetype(FONT_REG, 18)
        font_legend = ImageFont.truetype(FONT_REG, 16)
    except OSError:
        font_sym = font_price = font_chg = font_pct = font_header = font_small = font_legend = ImageFont.load_default()

    # ── Header ──
    draw.rectangle([0, 0, img_w, header_h], fill=(10, 15, 30))
    draw.text((20, 24), title, fill=(241, 245, 249), font=font_header)

    if indices:
        try:
            font_idx_name = ImageFont.truetype(FONT_BOLD, 20)
            font_idx_val = ImageFont.truetype(FONT_BOLD, 20)
        except OSError:
            font_idx_name = font_idx_val = font_small
        ts_w_est = 250
        avail_w = img_w - 460 - ts_w_est
        gap = min(390, avail_w // max(len(indices), 1))
        x_off = 460
        for idx in indices:
            sign = "+" if idx["pct"] >= 0 else ""
            color = (80, 230, 120) if idx["pct"] >= 0 else (255, 80, 80)
            name_text = f"{idx['name']} "
            val_text = f"{idx['price']:,.2f} {sign}{idx['pct']:.2f}%"
            draw.text((x_off, 26), name_text, fill=(220, 230, 255), font=font_idx_name)
            nw = draw.textlength(name_text, font=font_idx_name)
            draw.text((x_off + nw, 26), val_text, fill=color, font=font_idx_val)
            x_off += gap

    now = datetime.now(IST)
    ts = now.strftime("%-d %b %Y • %-I:%M %p IST")
    ts_w = draw.textlength(ts, font=font_small)
    draw.text((img_w - ts_w - 20, 28), ts, fill=(148, 163, 184), font=font_small)

    # ── Legend ──
    ly = header_h
    draw.rectangle([0, ly, img_w, ly + legend_h], fill=(10, 15, 30))
    draw.text((20, ly + 10), "% Change", fill=(148, 163, 184), font=font_legend)
    legend_colors = [
        ((69, 10, 10), "<-4"),
        ((127, 29, 29), "-3"),
        ((153, 27, 27), "-2"),
        ((185, 28, 28), "-1"),
        ((31, 41, 55), "0"),
        ((22, 163, 74), "+1"),
        ((21, 128, 61), "+2"),
        ((20, 83, 45), "+3"),
        ((5, 46, 22), ">+4"),
    ]
    lx = 160
    lw = 76
    for clr, lbl in legend_colors:
        draw.rectangle([lx, ly + 8, lx + lw, ly + 36], fill=clr)
        tw = draw.textlength(lbl, font=font_legend)
        draw.text((lx + (lw - tw) / 2, ly + 10), lbl, fill=(200, 200, 200), font=font_legend)
        lx += lw

    # ── Grid ──
    grid_y = header_h + legend_h
    up_count = dn_count = flat_count = 0

    for i, s in enumerate(stocks):
        col = i % cols
        row = i // cols
        x = 2 + col * cell_w
        y = grid_y + row * cell_h

        bg = _color_for_pct(s["pct"])
        draw.rectangle([x, y, x + cell_w - 2, y + cell_h - 2], fill=bg)

        tc = _text_color(s["pct"])

        # Symbol
        sym_text = s["symbol"]
        sw = draw.textlength(sym_text, font=font_sym)
        draw.text((x + (cell_w - sw) / 2, y + 10), sym_text, fill=tc, font=font_sym)

        # Price
        price_text = f"{s['price']:,.2f}"
        pw = draw.textlength(price_text, font=font_price)
        draw.text((x + (cell_w - pw) / 2, y + 40), price_text, fill=(200, 200, 210), font=font_price)

        # Change
        sign = "+" if s["change"] >= 0 else ""
        chg_text = f"{sign}{s['change']:.2f}"
        cw = draw.textlength(chg_text, font=font_chg)
        draw.text((x + (cell_w - cw) / 2, y + 68), chg_text, fill=tc, font=font_chg)

        # Pct
        pct_text = f"({sign}{s['pct']:.2f}%)"
        ptw = draw.textlength(pct_text, font=font_pct)
        draw.text((x + (cell_w - ptw) / 2, y + 96), pct_text, fill=tc, font=font_pct)

        if s["pct"] > 0.1:
            up_count += 1
        elif s["pct"] < -0.1:
            dn_count += 1
        else:
            flat_count += 1

    # ── Footer ──
    fy = grid_y + rows * cell_h + 4
    draw.rectangle([0, fy, img_w, img_h], fill=(10, 15, 30))
    summary = f"Stocks: {n}    Advancing: {up_count}    Declining: {dn_count}    Flat: {flat_count}    Sorted by % Change"
    draw.text((20, fy + 14), summary, fill=(148, 163, 184), font=font_small)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ── Send to Discord ─────────────────────────────────────────────────────
def send_heatmap_discord(image_bytes: bytes, caption: str = "", webhook_url: str = "") -> bool:
    webhook = webhook_url or _discord_webhook_india()
    if not webhook:
        print("[Heatmap] No Discord webhook configured")
        return False

    now = datetime.now(IST)
    filename = f"heatmap_{now.strftime('%Y%m%d')}.png"

    payload = {}
    if caption:
        payload["content"] = caption

    try:
        resp = requests.post(
            webhook,
            data=payload,
            files={"file": (filename, image_bytes, "image/png")},
            timeout=30,
        )
        if resp.status_code in (200, 204):
            print(f"[Heatmap] Sent to Discord ({len(image_bytes)} bytes)")
            return True
        else:
            print(f"[Heatmap] Discord HTTP {resp.status_code}: {resp.text[:200]}")
            return False
    except Exception as e:
        print(f"[Heatmap] Discord error: {type(e).__name__}")
        return False


# ── Send to Telegram ────────────────────────────────────────────────────
def send_heatmap_telegram(image_bytes: bytes, caption: str = "") -> bool:
    token, chat = _tg_token(), _tg_chat()
    if not token or not chat:
        print("[Heatmap] No Telegram bot token/chat ID configured")
        return False

    now = datetime.now(IST)
    filename = f"heatmap_{now.strftime('%Y%m%d')}.png"

    data = {"chat_id": chat, "parse_mode": "Markdown"}
    if caption:
        data["caption"] = caption

    for attempt in range(3):
        try:
            resp = telegram_request("POST", "sendDocument", token=token, data=data,
                                    files={"document": (filename, image_bytes, "image/png")}, timeout=30)
            if resp.status_code == 200:
                print(f"[Heatmap] Sent to Telegram ({len(image_bytes)} bytes)")
                return True
            else:
                print(f"[Heatmap] Telegram HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[Heatmap] Telegram error (attempt {attempt+1}/3): {e}")
        if attempt < 2:
            time.sleep(2)
    return False


# ── Main entry point ────────────────────────────────────────────────────
INDEX_SYMBOLS = {
    "india": [("^NSEI", "NIFTY"), ("^BSESN", "SENSEX"), ("^NSEBANK", "BANKNIFTY"),
              ("NIFTY_MIDCAP_100.NS", "MIDCAP"), ("^CNXSC", "SMALLCAP")],
    "global": [("^GSPC", "S&P 500"), ("^DJI", "DOW JONES"), ("DX-Y.NYB", "DXY"), ("CL=F", "CRUDE OIL")],
}


def build_heatmap(region: str = "india") -> tuple:
    """Fetch prices, render and archive the heatmap. Returns (png_bytes | None, priced)."""
    tag = "[Heatmap]" if region == "india" else "[Heatmap Global]"
    stocks = _load_watchlist(region=region)
    print(f"{tag} Loaded {len(stocks)} stocks from watchlist")

    t0 = time.time()
    priced = _fetch_all_prices(stocks, region=region)
    print(f"{tag} Fetched prices for {len(priced)}/{len(stocks)} stocks in {time.time() - t0:.1f}s")

    if len(priced) < (10 if region == "india" else 5):
        print(f"{tag} Too few prices — aborting")
        return None, priced

    indices = [i for i in (_fetch_index(sym, name) for sym, name in INDEX_SYMBOLS[region]) if i]
    title = "Sambhavna Portfolio" if region == "india" else "Global Portfolio"
    img = generate_heatmap(priced, indices, title=title)
    print(f"{tag} Image generated ({len(img)} bytes)")
    save_heatmap(img, region)
    return img, priced


def _office_webhook():
    """The India heatmap goes to the office channel (MIS desk setting), not to #india-stocks (Sumit, 2026-12-31)."""
    from mis import db
    with db.connect() as con:
        return db.setting(con, "discord_webhook")


def generate_and_send_heatmap() -> bool:
    """Returns False when it could not be made or Discord did not take it."""
    now = datetime.now(IST)
    weekday = now.weekday()
    if weekday >= 5:
        print("[Heatmap] Weekend — skipping")
        return True
    if now.strftime("%Y-%m-%d") in INDIA_HOLIDAYS:
        print(f"[Heatmap] Market holiday ({now.strftime('%-d %b %Y')}) — skipping")
        return True

    print(f"\n{'='*55}")
    print(f"📊 Generating portfolio heatmap — {now.strftime('%d %b %Y %I:%M %p IST')}")
    print(f"{'='*55}")

    img, priced = build_heatmap("india")
    if not img:
        return False

    up = sum(1 for s in priced if s["pct"] > 0.1)
    dn = sum(1 for s in priced if s["pct"] < -0.1)
    flat = len(priced) - up - dn
    tg_caption = (
        f"🇮🇳 *Sambhavna Portfolio Heatmap*\n\n"
        f"{now.strftime('%-d %b %Y')}\n\n"
        f"🟢 {up} advancing\n\n"
        f"🔴 {dn} declining\n\n"
        f"⚪ {flat} flat"
    )
    discord_caption = tg_caption.replace("*", "**")

    webhook = _office_webhook()
    if webhook:                                # never fall back to the old channel
        sent = send_heatmap_discord(img, discord_caption, webhook_url=webhook)
    else:
        print("[Heatmap] Office Discord channel is not connected")
        sent = False
    send_heatmap_telegram(img, tg_caption)
    return sent


def generate_and_send_global_heatmap():
    now = datetime.now(IST)
    weekday = now.weekday()
    # Skip Saturday morning (Friday US markets already captured by Friday 6:30 AM)
    # and Sunday (no trading). Monday 6:30 AM captures Friday's close.
    if weekday == 6:
        print("[Heatmap Global] Sunday — skipping")
        return

    print(f"\n{'='*55}")
    print(f"🌍 Generating global heatmap — {now.strftime('%d %b %Y %I:%M %p IST')}")
    print(f"{'='*55}")

    img, priced = build_heatmap("global")
    if not img:
        return

    up = sum(1 for s in priced if s["pct"] > 0.1)
    dn = sum(1 for s in priced if s["pct"] < -0.1)
    flat = len(priced) - up - dn
    tg_caption = (
        f"🌍 *Global Portfolio Heatmap*\n\n"
        f"{now.strftime('%-d %b %Y')}\n\n"
        f"🟢 {up} advancing\n\n"
        f"🔴 {dn} declining\n\n"
        f"⚪ {flat} flat"
    )
    discord_caption = tg_caption.replace("*", "**")

    send_heatmap_discord(img, discord_caption, webhook_url=_discord_webhook_international())
    send_heatmap_telegram(img, tg_caption)


def _fetch_weekly_change(symbol: str, region: str = "india", exchange: str = "") -> dict | None:
    """Fetch 5-day price change from Yahoo Finance."""
    if region == "india":
        suffixes = [".NS", ".BO"]
        candidates = [f"{symbol}{sfx}" for sfx in suffixes]
    else:
        candidates = yahoo_candidates(symbol, exchange)

    for yahoo_sym in candidates:
        try:
            r = requests.get(
                YAHOO_CHART.format(yahoo_sym),
                headers=YH_HEADERS,
                params={"range": "5d", "interval": "1d"},
                timeout=15,
            )
            if r.status_code != 200:
                continue
            data = r.json()["chart"]["result"][0]
            closes = data["indicators"]["quote"][0]["close"]
            closes = [c for c in closes if c is not None]
            if len(closes) < 2:
                continue
            first, last = closes[0], closes[-1]
            pct = ((last - first) / first) * 100.0
            return {"price": last, "pct": pct}
        except Exception:
            continue
    return None


def generate_and_send_weekly_summary():
    """Saturday weekly performance summary — top 5 gainers and losers."""
    now = datetime.now(IST)

    print(f"\n{'='*55}")
    print(f"📈 Generating weekly performance summary — {now.strftime('%d %b %Y')}")
    print(f"{'='*55}")

    stocks = _load_watchlist()
    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {}
        for s in stocks:
            time.sleep(random.uniform(0.05, 0.15))
            futures[pool.submit(_fetch_weekly_change, s["symbol"], "india")] = s
        for future in as_completed(futures):
            s = futures[future]
            data = future.result()
            if data:
                results.append({"symbol": s["symbol"], "name": s["name"], **data})

    if len(results) < 10:
        print("[Weekly] Too few prices — aborting")
        return

    results.sort(key=lambda x: x["pct"], reverse=True)
    gainers = results[:5]
    losers = results[-5:][::-1]

    lines = [f"📈 *Weekly Performance Summary* — Week ending {now.strftime('%-d %b %Y')}\n"]
    lines.append("*🟢 Top 5 Gainers*")
    for i, s in enumerate(gainers, 1):
        lines.append(f"{i}. {s['name']} ({s['symbol']}) → +{s['pct']:.2f}%  ₹{s['price']:,.2f}")
    lines.append("")
    lines.append("*🔴 Top 5 Losers*")
    for i, s in enumerate(losers, 1):
        lines.append(f"{i}. {s['name']} ({s['symbol']}) → {s['pct']:.2f}%  ₹{s['price']:,.2f}")
    lines.append(f"\n_Tracked: {len(results)} stocks_")

    msg = "\n".join(lines)

    # Send to Discord
    discord_msg = msg.replace("*", "**").replace("_", "*")
    webhook = _discord_webhook_india()
    if webhook:
        try:
            requests.post(webhook, json={"content": discord_msg}, timeout=30)
            print("[Weekly] Sent to Discord")
        except Exception as e:
            print(f"[Weekly] Discord error: {e}")

    # Send to Telegram
    token, chat = _tg_token(), _tg_chat()
    if token and chat:
        try:
            telegram_request("POST", "sendMessage", token=token, data={
                "chat_id": chat,
                "text": msg,
                "parse_mode": "Markdown",
            }, timeout=30)
            print("[Weekly] Sent to Telegram")
        except Exception as e:
            print(f"[Weekly] Telegram error: {e}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "global":
        generate_and_send_global_heatmap()
    elif len(sys.argv) > 1 and sys.argv[1] == "weekly":
        generate_and_send_weekly_summary()
    else:
        generate_and_send_heatmap()
