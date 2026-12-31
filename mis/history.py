"""
Portfolio value day by day: the equity curve, the P&L curve and the daily log.

Two sources, one table (daily):
  excel  the office MTM workbook, loaded once by mis/import_history.py
  desk   every trading day from the opening balance on, worked out from the entries and the day's closing prices

Only closing prices are really recorded (table closes). The desk rows are recalculated from them after every trade
that is added or corrected, so a late entry also corrects the days before it.

The return ignores money added or taken out: the day's change in total P&L (realised + unrealised), divided by the value
at the start of the day plus new purchases. Dividends are not part of it, as in the rest of the desk.
"""

import csv
import io
import json
import os
import threading
import time
import urllib.parse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

from mis import db, ledger, prices

INDEXES = {"^NSEI": "nifty", "^CRSLDX": "n500"}
CLOSED = "15:50"                          # today's price counts as a closing price from here on
CHECKS = ("16:00", "20:00")               # at 20:00 NSE's official closing prices are out and replace the 16:00 ones
BHAV = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{}_F_0000.csv.zip"
RETRY = 1800
GAP = 10                                  # days without a record before a change stops being "the day's change"

_busy = threading.Lock()
_tried = 0.0


def fetch(symbol, since):
    """{date: closing price} from Yahoo. NSE first, then BSE; an index name is used as it is."""
    p1 = int(datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=db.IST).timestamp())
    for suffix in ("",) if symbol[0] == "^" else (".NS", ".BO"):
        try:
            r = requests.get(prices.URL.format(urllib.parse.quote(symbol + suffix)), headers=prices.HEADERS, timeout=20,
                             params={"period1": p1, "period2": int(time.time()) + 86400, "interval": "1d"})
            got = r.json()["chart"]["result"][0]
            if got["meta"].get("currency") != "INR":
                continue
            out = {datetime.fromtimestamp(t, db.IST).strftime("%Y-%m-%d"): c
                   for t, c in zip(got["timestamp"], got["indicators"]["quote"][0]["close"]) if c}
            if out:
                return out
        except Exception:
            continue
    return {}


def official(day):
    """{symbol: closing price} from NSE's own file for that day, or {} when it is not out. Yahoo often has no price for
    the day before for smaller stocks, so this is the main source."""
    from app.fetchers.nse_session import nse_get
    try:
        r = nse_get(BHAV.format(day.replace("-", "")), timeout=25)
        if r is None or r.status_code != 200:
            return {}
        with zipfile.ZipFile(io.BytesIO(r.content)) as z, z.open(z.namelist()[0]) as f:
            rows = csv.DictReader(io.TextIOWrapper(f, "utf-8"))
            return {x["TckrSymb"]: float(x["ClsPric"]) for x in rows
                    if x["TradDt"] == day and x["SctySrs"] in ("EQ", "BE", "BZ", "SM", "ST")}
    except Exception as e:
        print(f"[MIS history] NSE closing prices for {day}: {type(e).__name__}")
        return {}


def save_closes(con, symbol, closes):
    con.executemany("INSERT OR REPLACE INTO closes(scrip,date,close) VALUES(?,?,?)", [(symbol, d, c) for d, c in closes.items()])


def save_closes_day(con, day, closes):
    con.executemany("INSERT OR REPLACE INTO closes(scrip,date,close) VALUES(?,?,?)", [(s, day, c) for s, c in closes.items()])


def rebuild(con):
    """Work out every desk day again from the entries and the recorded closing prices."""
    start = db.setting(con, "start_date")
    if not start:
        return
    con.execute("DELETE FROM daily WHERE src='desk'")
    days = [r["date"] for r in con.execute("SELECT date FROM closes WHERE scrip='^NSEI' AND date>=? ORDER BY date", (start,))]
    if not days:
        return
    entries, base = db.entries(con), float(db.setting(con, "excel_realised", "0"))
    marks = {}
    for r in con.execute("SELECT scrip, date, close FROM closes WHERE date>=? AND scrip NOT LIKE '^%' ORDER BY date", (start,)):
        marks.setdefault(r["date"], []).append((r["scrip"], r["close"]))
    last = {r["scrip"]: r["price"] or 0 for r in con.execute("SELECT scrip, price FROM stocks")}
    for scrip, close in reversed([m for d in sorted(marks) for m in marks[d]]):
        last[scrip] = close                              # before its first recorded close a stock uses that first close
    used, positions, exits = None, [], []
    pending = sorted(marks)
    for day in days:
        while pending and pending[0] <= day:
            last.update(marks[pending.pop(0)])
        upto = [e for e in entries if e["date"] <= day]
        if len(upto) != used:                            # holdings change only on a day with an entry
            positions, exits = ledger.compute(upto)
            used = len(upto)
        t = {k: 0.0 for k in ("cash_inv", "cash_mv", "fno_inv", "fno_mv")}
        accounts = {}
        for p in positions:
            mv, k = p["qty"] * last.get(p["scrip"], 0), "fno" if p["type"] == "F&O" else "cash"
            t[k + "_inv"] += p["cost"]
            t[k + "_mv"] += mv
            a = accounts.setdefault(p["account"], [0, 0])
            a[0] += round(p["cost"])
            a[1] += round(mv)
        con.execute("INSERT OR REPLACE INTO daily(date,inv,mv,realised,cash_inv,cash_mv,fno_inv,fno_mv,accounts,src) "
                    "VALUES(?,?,?,?,?,?,?,?,?,'desk')",
                    (day, t["cash_inv"] + t["fno_inv"], t["cash_mv"] + t["fno_mv"], base + sum(x["pnl"] for x in exits),
                     *t.values(), json.dumps(accounts)))


def series(con):
    """One row a day, oldest first, with the P&L, the day's change and the return index (100 on the first day)."""
    idx = {name: {r["date"]: r["close"] for r in con.execute("SELECT date, close FROM closes WHERE scrip=?", (sym,))}
           for sym, name in INDEXES.items()}
    out, prev, level = [], None, 100.0
    for r in db.rows(con, "SELECT * FROM daily ORDER BY date"):
        unreal = r["mv"] - r["inv"]
        row = {"date": r["date"], "inv": round(r["inv"]), "mv": round(r["mv"]), "unreal": round(unreal),
               "real": round(r["realised"]), "total": round(unreal + r["realised"]), "change": None, "ret": None, "src": r["src"],
               "accounts": json.loads(r["accounts"]) if r["accounts"] else None}
        for k in ("cash_inv", "cash_mv", "fno_inv", "fno_mv"):
            row[k] = None if r[k] is None else round(r[k])
        if prev:
            row["change"] = row["total"] - prev["total"]
            start = prev["mv"] + max(row["inv"] - prev["inv"], 0)
            row["ret"] = 0.0 if r["skip"] or not start else row["change"] / start
            level *= 1 + row["ret"]
            if (datetime.strptime(r["date"], "%Y-%m-%d") - datetime.strptime(prev["date"], "%Y-%m-%d")).days > GAP:
                row["change"] = row["ret"] = None        # days are missing in between, so this is not one day's change
        row["idx"] = round(level, 4)
        for name in idx:
            row[name] = idx[name].get(r["date"])
        out.append(row)
        prev = row
    return out


def years(con, rows):
    """One line for each financial year. The first one starts with the first day on record."""
    div = {r["fy"]: r["g"] for r in con.execute("SELECT fy, sum(gross) g FROM dividends WHERE deleted=0 GROUP BY fy")}
    out, opening = [], None
    for y in sorted({db.fy(r["date"]) for r in rows}):
        mine = [r for r in rows if db.fy(r["date"]) == y]
        first, last = opening or mine[0], mine[-1]

        def grew(k):
            return (last[k] / first[k] - 1) * 100 if first[k] and last[k] else None
        out.append({"fy": y, "from": first["date"], "to": last["date"], "inv": last["inv"], "mv": last["mv"],
                    "real": last["real"] - (opening["real"] if opening else 0),
                    "change": last["total"] - (opening["total"] if opening else 0),
                    "dividends": round(div.get(y, 0)), "ret": grew("idx"), "nifty": grew("nifty"), "n500": grew("n500")})
        opening = last
    return out[::-1]


def report(con):
    rows = series(con)
    cols = [k for k in rows[0] if k not in ("accounts", "src")] if rows else []      # lists, not names: a third of the size
    return {"cols": cols, "rows": [[round(r[k], 6) if k == "ret" and r[k] is not None else r[k] for k in cols] for r in rows],
            "years": years(con, rows), "notes": json.loads(db.setting(con, "history_notes", "[]")),
            "checked": db.setting(con, "history_checked", ""), "problem": db.setting(con, "history_problem", "")}


def _due(now, checked):
    """True when a check time has passed on a weekday since the last good check."""
    if not checked:
        return True
    for back in range(8):
        d = now - timedelta(days=back)
        if d.weekday() < 5:
            for t in reversed(CHECKS):
                at = f"{d:%Y-%m-%d} {t}:00"
                if at <= f"{now:%Y-%m-%d %H:%M:%S}":
                    return checked < at
    return True


def check():
    """Record the closing prices of every stock held since the opening balance, then rebuild the desk days."""
    global _tried
    if not _busy.acquire(blocking=False):
        return
    try:
        _tried = time.time()
        with db.connect() as con:
            start = db.setting(con, "start_date")
            scrips = sorted({e["scrip"] for e in db.entries(con)})
            upto = db.setting(con, "closes_official", "")
            last = {r["scrip"]: r["d"] for r in con.execute("SELECT scrip, max(date) d FROM closes GROUP BY scrip")}
        if not start or not scrips:
            return
        now = datetime.now(db.IST)
        today, done = f"{now:%Y-%m-%d}", f"{now:%H:%M}" >= CLOSED

        def since(s):                                    # a week again each time, so a corrected close is picked up
            d = last.get(s)
            return start if not d or s[0] != "^" and d < start else max(
                (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d"), min(start, d))
        names = [*INDEXES, *scrips]
        with ThreadPoolExecutor(max_workers=4) as pool:
            got = dict(zip(names, pool.map(lambda s: fetch(s, since(s)), names)))
        failed = [s for s in names if not got[s]]
        nse = {}
        for d in sorted(d for d in got["^NSEI"] if d >= start and d > upto and (d < today or f"{now:%H:%M}" >= "18:00"))[:10]:
            nse[d] = official(d)
            if len(nse[d]) < 1000:                       # not out yet: keep Yahoo's prices and ask again at the next check
                del nse[d]
                break
        with db.connect(write=True) as con:
            for s in names:
                new = {d: c for d, c in got[s].items() if d < today or (d == today and done)}
                kept = {r["date"] for r in con.execute("SELECT date FROM closes WHERE scrip=? AND date<=?", (s, upto))}
                save_closes(con, s, {d: c for d, c in new.items() if d not in kept})      # never over an official price
            for d, closes in nse.items():
                save_closes_day(con, d, {s: closes[s] for s in scrips if s in closes})
                upto = d
            con.execute("INSERT OR REPLACE INTO settings VALUES('closes_official',?)", (upto,))
            rebuild(con)
            few = len(failed) <= 3 and "^NSEI" not in failed      # the day is recorded; those use their last known price
            problem = f"No closing price for {', '.join(failed[:5])}." if failed else ""
            for k, v in (("history_problem", problem), *((("history_checked", db.now()),) if few else ())):
                con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
    finally:
        _busy.release()


def loop():
    time.sleep(20)                                       # after the dividend check, so the two do not start together
    while True:
        try:
            if os.path.exists(db.PATH):
                with db.connect() as con:
                    checked = db.setting(con, "history_checked", "")
                if _due(datetime.now(db.IST), checked) and time.time() - _tried > RETRY:
                    check()
        except Exception as e:
            print(f"[MIS history] {type(e).__name__}: {e}")
        time.sleep(300)


def start():
    threading.Thread(target=loop, daemon=True).start()
