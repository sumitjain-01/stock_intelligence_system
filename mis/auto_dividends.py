"""
Enters dividends by itself.

  check()  asks NSE for announced dividends (Yahoo for stocks listed only on BSE) and keeps them in dividend_events.
  sync()   on the ex-date, writes one dividend for each account that held the stock at the close of the day before.

Shares bought on the ex-date do not get the dividend and shares sold on it still do, so only entries dated before the
ex-date count. sync() can run any number of times: if a trade is added or corrected later, the dividend follows it.
A dividend that a person edited or deleted is never touched again. Days up to the opening balance are left alone,
because the desk does not know what was held then.
"""

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

from mis import db, ledger, prices

NSE_URL = "https://www.nseindia.com/api/corporates-corporateActions"
EVERY, RETRY = 6 * 3600, 1800
_busy = threading.Lock()
_tried = 0.0


def default_tds(gross, typ):
    """Office rule: 10% on a payment above 10,000, none on F&O."""
    return gross * 0.1 if gross > 10000 and not typ.startswith("F&O") else 0


def amount(subject):
    """Rupees per share from NSE's text, adding a special dividend declared with it. None = could not be sure."""
    text = subject.replace("/-", " ")
    total = 0.0
    for part in re.split(r"/|&|\band\b", text, flags=re.I):
        if "dividend" in part.lower():
            found = re.findall(r"\bR[se]\.?\s*(\d+(?:\.\d+)?)", part, flags=re.I)
            if len(found) != 1:
                return None
            total += float(found[0])
    return round(total, 6) or None


def _iso(v):
    try:
        return datetime.strptime(str(v), "%d-%b-%Y").strftime("%Y-%m-%d")
    except ValueError:
        return ""


def parse_nse(rows, held):
    """{(scrip, ex date): event}. Two dividends of one stock on one day are added together."""
    found = {}
    for d in rows:
        scrip, subject = str(d.get("symbol") or "").strip(), " ".join(str(d.get("subject") or "").split())
        if scrip not in held or "dividend" not in subject.lower() or "per unit" in subject.lower():
            continue
        record = _iso(d.get("recDate"))
        ex = _iso(d.get("exDate")) or record
        if ex:
            e = found.setdefault((scrip, ex), {"record": record or ex, "subjects": []})
            if subject not in e["subjects"]:
                e["subjects"].append(subject)
    for e in found.values():
        each = [amount(s) for s in e["subjects"]]
        e["dps"], e["subject"] = None if None in each else sum(each), "; ".join(e.pop("subjects"))
    return found


def _from_nse(held, start, end):
    from app.fetchers.nse_session import nse_get
    day = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%d-%m-%Y")
    r = nse_get(NSE_URL, params={"index": "equities", "from_date": day(start), "to_date": day(end)}, timeout=30, label="MIS dividends")
    rows = r.json() if r is not None else None
    if not isinstance(rows, list) or not rows:           # NSE always lists something over this many weeks
        raise RuntimeError("NSE did not answer")
    return parse_nse(rows, held)


def _yahoo(scrip, suffix, start):
    """Dividends from Yahoo, or None when Yahoo says there is no such listing."""
    r = requests.get(prices.URL.format(requests.utils.quote(scrip + suffix)), headers=prices.HEADERS, timeout=15,
                     params={"range": "3mo", "interval": "1d", "events": "div"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    got = (r.json()["chart"]["result"][0].get("events") or {}).get("dividends") or {}
    out = {}
    for v in got.values():
        ex = datetime.fromtimestamp(v["date"], db.IST).strftime("%Y-%m-%d")
        if ex >= start:
            out[(scrip, ex)] = {"record": ex, "dps": round(v["amount"], 6), "subject": "Dividend (BSE, from Yahoo)"}
    return out


def _from_bse(held, start, on_nse):
    """Stocks that are not on NSE. on_nse is remembered, so only the odd ones are asked about each time."""
    def one(s):
        try:
            return s, _yahoo(s, ".NS", start) is not None
        except Exception:
            return s, None
    with ThreadPoolExecutor(max_workers=4) as pool:
        asked = dict(pool.map(one, sorted(held - on_nse)))
    found, failed = {}, [s for s, ok in asked.items() if ok is None]
    for s in (s for s, ok in asked.items() if ok is False):
        try:
            found.update(_yahoo(s, ".BO", start) or {})
        except Exception:
            failed.append(s)
    return found, {s for s, ok in asked.items() if ok}, failed


def sync(con):
    """Write, correct or withdraw the automatic dividends. Returns how many changed."""
    start, today = db.setting(con, "start_date") or "", db.today()
    entries, changed = db.entries(con), 0
    for ev in db.rows(con, "SELECT * FROM dividend_events WHERE ex_date<=? AND ex_date>? AND dps IS NOT NULL ORDER BY ex_date",
                      (today, start)):
        held, _ = ledger.compute([e for e in entries if e["date"] < ev["ex_date"]])
        want = {(p["account"], "F&O (Rollover)" if p["type"] == "F&O" else "Cash"): p["qty"] for p in held if p["scrip"] == ev["scrip"]}
        rows = db.rows(con, "SELECT * FROM dividends WHERE event=?", (ev["id"],))
        done = {r["slot"] for r in rows}
        for r in rows:
            if r["hand"] or r["deleted"] == 1:           # a person changed or deleted it
                continue
            qty = want.get((r["account"], r["type"]))
            if not qty:
                if not r["deleted"]:
                    con.execute("UPDATE dividends SET deleted=2 WHERE id=?", (r["id"],))
                    db.log(con, "Auto", "withdraw dividend", {"id": r["id"], "scrip": r["scrip"], "account": r["account"], "why": "not held before the ex-date"})
                    changed += 1
            elif r["deleted"] or (r["qty"], r["dps"], r["record_date"]) != (qty, ev["dps"], ev["record_date"]):
                gross = qty * ev["dps"]
                con.execute("UPDATE dividends SET deleted=0, qty=?, dps=?, gross=?, tds=?, record_date=?, fy=? WHERE id=?",
                            (qty, ev["dps"], gross, default_tds(gross, r["type"]), ev["record_date"], db.fy(ev["record_date"]), r["id"]))
                db.log(con, "Auto", "correct dividend", {"id": r["id"], "scrip": r["scrip"], "account": r["account"],
                                                         "was": [r["qty"], r["dps"]], "now": [qty, ev["dps"]]})
                changed += 1
        for (account, typ), qty in want.items():
            slot = f"{account}|{typ}"
            if slot in done:
                continue
            last = (datetime.strptime(ev["ex_date"], "%Y-%m-%d") + timedelta(days=60)).strftime("%Y-%m-%d")
            if con.execute("SELECT 1 FROM dividends WHERE event IS NULL AND deleted=0 AND scrip=? AND account=? AND abs(dps-?)<0.0001 "
                           "AND substr(type,1,3)=? AND max(date,record_date) BETWEEN ? AND ?",
                           (ev["scrip"], account, ev["dps"], typ[:3], ev["ex_date"], last)).fetchone():
                continue                                 # already typed in by hand
            gross = qty * ev["dps"]
            cur = con.execute("INSERT INTO dividends(fy,record_date,date,scrip,account,type,qty,dps,gross,tds,note,by_user,at,event,slot) "
                              "VALUES(?,?,'',?,?,?,?,?,?,?,'','Auto',?,?,?)",
                              (db.fy(ev["record_date"]), ev["record_date"], ev["scrip"], account, typ, qty, ev["dps"], gross,
                               default_tds(gross, typ), db.now(), ev["id"], slot))
            db.log(con, "Auto", "add dividend", {"id": cur.lastrowid, "scrip": ev["scrip"], "account": account, "qty": qty,
                                                 "dps": ev["dps"], "ex_date": ev["ex_date"], "source": ev["subject"]})
            changed += 1
    return changed


def _store(con, found, start, nse_ok):
    for (scrip, ex), e in found.items():
        con.execute("INSERT INTO dividend_events(scrip,ex_date,record_date,dps,subject,seen) VALUES(?,?,?,?,?,?) ON CONFLICT(scrip,ex_date) "
                    "DO UPDATE SET record_date=excluded.record_date, dps=excluded.dps, subject=excluded.subject",
                    (scrip, ex, e["record"], e["dps"], e["subject"], db.today()))
    if nse_ok:                                           # postponed or cancelled before the ex-date
        for r in db.rows(con, "SELECT id, scrip, ex_date FROM dividend_events WHERE ex_date>?", (db.today(),)):
            if (r["scrip"], r["ex_date"]) not in found:
                con.execute("DELETE FROM dividend_events WHERE id=?", (r["id"],))


def check():
    """Ask NSE and Yahoo, then sync. Returns a message for the page. Only one check runs at a time."""
    global _tried
    if not _busy.acquire(blocking=False):
        return "A check is already running."
    try:
        _tried = time.time()
        with db.connect() as con:
            entries, start = db.entries(con), db.setting(con, "start_date")
            on_nse = set(json.loads(db.setting(con, "on_nse", "[]")))
            last = (db.setting(con, "dividends_checked", "") or db.today())[:10]
        if not entries or not start:
            return "There are no holdings yet."
        held = {e["scrip"] for e in entries}             # everything ever held here, so a sale does not hide a dividend
        back = (datetime.strptime(min(last, db.today()), "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
        ahead = (datetime.now(db.IST) + timedelta(days=90)).strftime("%Y-%m-%d")
        problem, found, nse_ok = "", {}, True
        try:
            found = _from_nse(held, max(back, start), ahead)
        except Exception as e:
            nse_ok, problem = False, "NSE did not answer. It will try again by itself."
            print(f"[MIS dividends] NSE failed: {type(e).__name__}")
        bse, known, failed = _from_bse(held, max(back, start), on_nse)
        if failed and not problem:
            problem = f"Could not check {', '.join(failed[:5])}. It will try again by itself."
        with db.connect(write=True) as con:
            _store(con, {**bse, **found}, start, nse_ok)
            n = sync(con)
            for k, v in (("on_nse", json.dumps(sorted(on_nse | known))), ("dividends_problem", problem),
                         *((("dividends_checked", db.now()),) if nse_ok else ())):
                con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
        return problem or (f"Checked. {n} dividend{'s' if n != 1 else ''} added or corrected." if n else "Checked. Nothing new to enter.")
    finally:
        _busy.release()


def loop():
    """Runs inside the web server. Every 10 minutes it enters what is due; every 6 hours it asks NSE again."""
    time.sleep(5)
    while True:
        try:
            if os.path.exists(db.PATH):
                with db.connect() as con:
                    checked, bad = db.setting(con, "dividends_checked", ""), db.setting(con, "dividends_problem", "")
                    start = db.setting(con, "start_date")
                age = (datetime.now(db.IST).replace(tzinfo=None) - datetime.strptime(checked, "%Y-%m-%d %H:%M:%S")).total_seconds() if checked else EVERY
                if start and (age >= EVERY or bad) and time.time() - _tried > RETRY:
                    check()
                elif start:
                    with db.connect(write=True) as con:
                        sync(con)
        except Exception as e:
            print(f"[MIS dividends] {type(e).__name__}: {e}")
        time.sleep(600)


def start():
    threading.Thread(target=loop, daemon=True).start()
