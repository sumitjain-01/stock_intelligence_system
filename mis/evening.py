"""
4 PM on every trading day, to the office's Discord channel (setting discord_webhook), in this order:
  1. the daily sheet picture with its message   2. the spot rates   3. the India heatmap
Run by the systemd timer stockbot-evening through run_briefing.py, so a busy or restarting bot cannot delay it.

Each part is sent once a day: running it again sends only what is still missing.
"""

import json
import time
from datetime import datetime

import requests

from mis import api, db, ledger, picture, prices, send

PARTS = ("sheet", "spot", "heatmap")


def nth(day):
    return f"{day}{'th' if 10 < day < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')}"


def index(symbol, waits=(0, 5, 20)):
    """(last price, date it is from) or None."""
    for wait in waits:
        time.sleep(wait)
        try:
            r = requests.get(prices.URL.format(symbol.replace("^", "%5E")), headers=prices.HEADERS, timeout=15)
            m = r.json()["chart"]["result"][0]["meta"]
            return m["regularMarketPrice"], datetime.fromtimestamp(m["regularMarketTime"], db.IST).strftime("%Y-%m-%d")
        except Exception:
            continue
    return None


def spot_text(now, bank, nifty):
    """The office's own format, space for space (MTM workbook, SUMMARY sheet)."""
    return (f"Date                - {nth(now.day)} {now:%b %Y}\n\nSeries              -   Spot Rates\n\n"
            f"Bank Nifty      -  {picture.indian(bank)}\n\nNifty                -  {picture.indian(nifty)}\n\n"
            f"Ratio               -    {bank / nifty:.2f}")


def market_open(now):
    from app.fetchers.heatmap import INDIA_HOLIDAYS
    today = f"{now:%Y-%m-%d}"
    if now.weekday() > 4 or today in INDIA_HOLIDAYS:
        print("[office] market closed today, nothing sent")
        return False
    nifty = index("^NSEI")
    if nifty and nifty[1] != today:                      # a holiday that is not in the list
        print(f"[office] no trading today (Nifty is from {nifty[1]}), nothing sent")
        return False
    return True


def fresh(now, wait=60, turns=3):
    """Fetch prices, then (holdings, master rows). Refuses old prices; a stock not traded today has no change today."""
    today = f"{now:%Y-%m-%d}"
    with db.connect() as con:
        scrips = sorted({p["scrip"] for p in ledger.compute(db.entries(con))[0]})
    if not scrips:
        raise RuntimeError("there are no holdings")
    for turn in range(turns):
        if turn:
            time.sleep(wait)
        prices._run(scrips)
        with db.connect() as con:
            stocks, _, held, _, rows = api._views(con)
        old = [s for s in scrips if stocks[s]["price_at"][:10] != today]
        if not old:
            break
    if len(old) > len(scrips) * 0.1:
        raise RuntimeError(f"{len(old)} of {len(scrips)} stocks have no price from today")
    if old:
        print(f"[office] not traded today, older price used: {', '.join(old)}")
    for r in held + rows:
        if r["scrip"] in old:
            r["day"] = 0
    return held, rows


def sheet(now):
    """(picture, message)"""
    return (picture.draw(fresh(now)[1], f"Portfolio as on {now.day} {now:%b %Y}"),
            f"👆🏽Portfolio as on {nth(now.day)} {now:%B %Y}")


def post_text(url, text):
    r = requests.post(url, json={"content": text, "allowed_mentions": {"parse": []}}, timeout=20)
    return "" if r.status_code in (200, 204) else f"Discord refused it (code {r.status_code})"


def _sheet(url, now):
    img, text = sheet(now)
    for wait in (0, 15, 45):
        time.sleep(wait)
        bad = send.discord(url, img, f"portfolio_{now:%Y-%m-%d}.png", text)
        if not bad.startswith("Discord refused the picture"):      # anything else may have arrived: never send it twice
            break
    return bad


def _spot(url, now):
    bank, nifty = index("^NSEBANK"), index("^NSEI")
    if not bank or not nifty:
        return "Yahoo did not give the index prices"
    return post_text(url, spot_text(now, bank[0], nifty[0]))


def _heatmap(url, now):
    from app.fetchers.heatmap import generate_and_send_heatmap
    return "" if generate_and_send_heatmap() else "it was not made or Discord did not take it"


def run():
    now = datetime.now(db.IST)
    today = f"{now:%Y-%m-%d}"
    if not market_open(now):
        return
    with db.connect() as con:
        url = db.setting(con, "discord_webhook")
        state = json.loads(db.setting(con, "evening_sent", "{}"))
    if not send.WEBHOOK.fullmatch(url):
        raise RuntimeError("the office Discord channel is not connected")
    done = state.get("done", []) if state.get("date") == today else []
    problems = []
    for part, job in zip(PARTS, (_sheet, _spot, _heatmap)):
        if part in done:
            print(f"[evening] {part}: already sent today")
            continue
        try:
            bad = job(url, now)
        except Exception as e:                           # requests puts the secret address in its messages: name the type only
            bad = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        print(f"[evening] {part}: {bad or 'sent'}")
        if bad:
            problems.append(f"{part}: {bad}")
        if not bad or "could not confirm" in bad or "picture was sent" in bad:
            done.append(part)
        with db.connect(write=True) as con:
            con.execute("INSERT OR REPLACE INTO settings VALUES('evening_sent',?)", (json.dumps({"date": today, "done": done}),))
            db.log(con, "Auto", "4 PM send", {"part": part, "result": bad or "sent"})
    if problems:
        raise RuntimeError("; ".join(problems))
