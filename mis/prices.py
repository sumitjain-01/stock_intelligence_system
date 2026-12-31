"""Live prices for the stocks held, from Yahoo Finance (NSE first, then BSE)."""

import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

from mis import db

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/126.0 Safari/537.36"}
MIN_GAP = 60

status = {"running": False, "finished": 0.0, "failed": []}
_lock = threading.Lock()


def fetch(scrip):
    for suffix in (".NS", ".BO"):
        try:
            r = requests.get(URL.format(urllib.parse.quote(scrip + suffix)), headers=HEADERS, timeout=15)
            meta = r.json()["chart"]["result"][0]["meta"]
            price, prev = meta.get("regularMarketPrice"), meta.get("previousClose") or meta.get("chartPreviousClose")
            if price and prev and meta.get("currency") == "INR":
                at = datetime.fromtimestamp(meta["regularMarketTime"], db.IST).strftime("%Y-%m-%d %H:%M")
                return scrip, price, prev, at
        except Exception:
            continue
    return scrip, None, None, None


def _run(scrips):
    failed = list(scrips)
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            got = list(pool.map(fetch, scrips))
        with db.connect(write=True) as con:
            for scrip, price, prev, at in got:
                if price:
                    con.execute("UPDATE stocks SET price=?, prev=?, price_at=? WHERE scrip=?", (price, prev, at, scrip))
        failed = [g[0] for g in got if not g[1]]
    finally:
        with _lock:
            status.update(running=False, finished=time.time(), failed=failed)


def refresh(scrips):
    """Start a refresh in the background. Returns False if one is running or just finished."""
    with _lock:
        if status["running"] or time.time() - status["finished"] < MIN_GAP or not scrips:
            return False
        status["running"] = True
    threading.Thread(target=_run, args=(scrips,), daemon=True).start()
    return True
