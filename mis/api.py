"""
Requests for the MIS desk. webapp/server.py passes every /api/mis/... call here.
handle() returns (status code, body); a bytes body is an Excel file.
"""

import json
import math
import re
import time
from datetime import datetime

from mis import auto_dividends, db, history, ledger, prices, users

TAGS = ("LAS", "Only Cash", "MTF", "Collateral")
SCRIP = re.compile(r"[A-Z0-9][A-Z0-9&.-]{0,19}")
DIV_TYPES = ("Cash", "Unlisted", "F&O (Rollover)", "F&O (MTM)")
WHAT = {"OPEN": "Opening balance", "BUY": "Buy", "SELL": "Exit", "ROLL": "Rollover", "MOVE": "Move"}


class Denied(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def _number(v, label, whole=False, zero=False):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"Enter the {label}.")
    if not math.isfinite(x) or x < 0 or (x == 0 and not zero) or x > 1e12:
        raise ValueError(f"The {label} is not valid.")
    if whole and x != int(x):
        raise ValueError(f"The {label} must be a whole number.")
    return int(x) if whole else x


def _text(v, limit):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:limit]


def _choice(v, options, label):
    if v not in options:
        raise ValueError(f"Choose the {label}.")
    return v


def _entry(con, b):
    """Check a new entry and return it ready to save."""
    kind = _choice(b.get("kind"), ("BUY", "SELL", "ROLL", "MOVE"), "type of entry")
    scrip = str(b.get("scrip") or "").strip().upper()
    if not SCRIP.fullmatch(scrip):
        raise ValueError("Enter the NSE symbol, for example TCS.")
    date = str(b.get("date") or "")
    try:
        if datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d") != date:
            raise ValueError
    except ValueError:
        raise ValueError("Enter the date.")
    start = db.setting(con, "start_date")
    if start and date <= start:
        nice = datetime.strptime(start, "%Y-%m-%d").strftime("%-d %b %Y")
        raise ValueError(f"Entries up to {nice} are already in the opening balance. Use a later date.")
    if date > db.today():
        raise ValueError("The date is in the future.")
    e = {"id": 1 << 60, "kind": kind, "date": date, "scrip": scrip, "price2": None, "account2": None, "type2": None,
         "account": _choice(b.get("account"), ledger.ACCOUNTS, "account"),
         "type": _choice(b.get("type"), ledger.TYPES, "type (Cash or F&O)"),
         "charges": _number(b.get("charges") or 0, "charges", zero=True)}
    e["qty"] = None if kind == "ROLL" else _number(b.get("qty"), "quantity", whole=True)
    label = {"BUY": "buy price", "SELL": "exit price", "ROLL": "old month's sell price", "MOVE": "sell price"}[kind]
    e["price"] = _number(b.get("price"), label)
    if kind in ("ROLL", "MOVE"):
        e["price2"] = _number(b.get("price2"), "new month's buy price" if kind == "ROLL" else "buy price")
    if kind == "ROLL" and e["type"] != "F&O":
        raise ValueError("Only F&O holdings can be rolled over.")
    if kind == "MOVE":
        e["account2"] = _choice(b.get("account2"), ledger.ACCOUNTS, "account to move to")
        e["type2"] = _choice(b.get("type2"), ledger.TYPES, "type to move to")
        if (e["account"], e["type"]) == (e["account2"], e["type2"]):
            raise ValueError("Choose a different account or type to move to.")
    return e


def _find(positions, scrip, account, typ):
    p = next((p for p in positions if (p["scrip"], p["account"], p["type"]) == (scrip, account, typ)), None)
    return {"qty": p["qty"], "avg": p["cost"] / p["qty"]} if p else None


def _preview(con, e):
    old = db.entries(con)
    before, _ = ledger.compute(old)
    after, exits = ledger.compute(old + [e])
    where = (e["scrip"], e["account2"] or e["account"], e["type2"] or e["type"])
    return {"ok": True, "holding": where, "before": _find(before, *where), "after": _find(after, *where),
            "exit": next((x for x in exits if x["id"] == e["id"]), None),
            "new_stock": not con.execute("SELECT 1 FROM stocks WHERE scrip=?", (e["scrip"],)).fetchone()}


def _save(con, me, b):
    e = _entry(con, b)
    new = _preview(con, e)["new_stock"]
    if e["kind"] == "BUY":
        target = _number(b.get("target"), "target price")
        industry = _text(b.get("industry"), 40)
        if not industry:
            raise ValueError("Enter the industry.")
        if new:
            name = _text(b.get("name"), 80)
            if not name:
                raise ValueError("This is a new stock. Enter the company name too.")
            con.execute("INSERT INTO stocks(scrip,name,industry,target,price,prev,price_at) VALUES(?,?,?,?,?,?,?)",
                        (e["scrip"], name, industry, target, e["price"], e["price"], e["date"]))
        else:
            con.execute("UPDATE stocks SET industry=?, target=? WHERE scrip=?", (industry, target, e["scrip"]))
    cols = ("kind", "date", "scrip", "account", "type", "qty", "price", "price2", "account2", "type2", "charges")
    cur = con.execute(f"INSERT INTO entries({','.join(cols)},by_user,at) VALUES({','.join('?' * len(cols))},?,?)",
                      [e[c] for c in cols] + [me["name"], db.now()])
    account, typ = e["account2"] or e["account"], e["type2"] or e["type"]
    if b.get("tag") in TAGS and e["kind"] in ("BUY", "MOVE") and typ == "Cash":
        con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?)", (e["scrip"], account, typ, b["tag"]))
    db.log(con, me["name"], "add entry", {"id": cur.lastrowid, **{c: e[c] for c in cols if e[c] is not None}})
    out = {"ok": True, "msg": f"{WHAT[e['kind']]} saved for {e['scrip']}."}
    if e["kind"] == "BUY" and new:
        out["watch"] = {"name": name, "symbol": e["scrip"]}
    return out


def _dividend(b, old=None):
    """Check a dividend. Without a TDS figure the office rule is used: 10% on a payment above 10,000, none on F&O."""
    scrip = str(b.get("scrip") or "").strip().upper()
    if not SCRIP.fullmatch(scrip):
        raise ValueError("Enter the NSE symbol, for example TCS.")
    old = old or {}
    d = {"record_date": _past_date(b.get("record_date"), blank=True), "date": _past_date(b.get("date"), blank=True), "scrip": scrip,
         "account": _choice(b.get("account"), (*ledger.ACCOUNTS, old.get("account")), "account"),
         "type": _choice(b.get("type"), (*DIV_TYPES, old.get("type")), "type"),
         "qty": _number(b.get("qty"), "quantity", whole=True), "dps": _number(b.get("dps"), "dividend per share"),
         "note": _text(b.get("note"), 80)}
    day = d["date"] or d["record_date"]
    if not day and not (old and not old["date"] and not old["record_date"]):
        raise ValueError("Enter the credit date or the record date.")
    d["fy"] = db.fy(day) if day else old["fy"]
    d["gross"] = d["qty"] * d["dps"]
    if b.get("tds") in (None, ""):
        d["tds"] = None if old and old["tds"] is None else auto_dividends.default_tds(d["gross"], d["type"])
    else:
        d["tds"] = _number(b["tds"], "TDS", zero=True)
        if d["tds"] > d["gross"]:
            raise ValueError("The TDS is more than the dividend.")
    return d


def _add_dividend(con, me, b):
    d = _dividend(b)
    cur = con.execute(f"INSERT INTO dividends({','.join(d)},by_user,at) VALUES({','.join('?' * len(d))},?,?)",
                      (*d.values(), me["name"], db.now()))
    db.log(con, me["name"], "add dividend", {"id": cur.lastrowid, **d})
    return {"ok": True, "msg": f"Dividend saved for {d['scrip']}, {d['account']}."}


def _delete(con, me, b):
    if b.get("what") == "dividend":
        r = con.execute("SELECT * FROM dividends WHERE id=? AND deleted=0", (b.get("id"),)).fetchone()
        if not r:
            raise ValueError("That dividend is already deleted.")
        con.execute("UPDATE dividends SET deleted=1 WHERE id=?", (r["id"],))
        db.log(con, me["name"], "delete dividend", dict(r))
        return {"ok": True, "msg": f"Dividend for {r['scrip']}, {r['account']} deleted."}
    r = con.execute("SELECT * FROM entries WHERE id=? AND deleted=0", (b.get("id"),)).fetchone()
    if not r:
        raise ValueError("That entry is already deleted.")
    if r["kind"] == "OPEN" and me["role"] != "admin":
        raise ValueError("Only an admin can delete an opening balance.")
    con.execute("UPDATE entries SET deleted=1 WHERE id=?", (r["id"],))
    try:
        ledger.compute(db.entries(con))
    except ledger.LedgerError:
        raise ValueError("A later entry depends on this one. Delete the later entry first.")
    db.log(con, me["name"], "delete entry", dict(r))
    return {"ok": True, "msg": f"{WHAT[r['kind']]} for {r['scrip']} deleted."}


def _past_date(v, blank=False):
    if blank and not v:
        return ""
    try:
        ok = datetime.strptime(str(v), "%Y-%m-%d").strftime("%Y-%m-%d") == v and "2000-01-01" <= v <= db.today()
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("Enter a valid date.")
    return v


def _edit(con, me, b):
    """Correct a saved entry, or an old exit / averaging record from the Excel. The old values stay in the audit log."""
    table = {"entry": "entries", "exit": "past_exits", "average": "past_averages", "dividend": "dividends"}[
        _choice(b.get("what"), ("entry", "exit", "average", "dividend"), "record")]
    r = con.execute(f"SELECT * FROM {table} WHERE id=?", (b.get("id"),)).fetchone()
    if not r or (table in ("entries", "dividends") and r["deleted"]):
        raise ValueError("That record no longer exists. Reload the page.")
    r = dict(r)
    if table == "entries" and r["kind"] == "OPEN":
        if me["role"] != "admin":
            raise ValueError("Only an admin can change an opening balance.")
        new = {"qty": _number(b.get("qty"), "quantity", whole=True), "price": _number(b.get("price"), "account price"),
               "price2": _number(b.get("price2"), "carried cost")}
    elif table == "entries":                       # kind and stock stay; everything else is checked like a new entry
        e = _entry(con, {**b, "kind": r["kind"], "scrip": r["scrip"]})
        new = {k: e[k] for k in ("date", "account", "type", "qty", "price", "price2", "account2", "type2", "charges")}
    elif table == "dividends":
        new = _dividend(b, r)
    elif table == "past_exits":
        new = {"date": _past_date(b.get("date")), "qty": _number(b.get("qty"), "quantity"),
               "avg": _number(b.get("avg"), "buy price"), "price": _number(b.get("price"), "exit price")}
        new["pnl"] = (new["price"] - new["avg"]) * new["qty"]
    else:
        new = {"date": _past_date(b.get("date"), blank=True)}
        if not r["note"].startswith("Shifted"):    # an F&O to Cash shift is not a plain average, so only its date can change
            new.update({"old_qty": _number(b.get("old_qty"), "old quantity"), "old_avg": _number(b.get("old_avg"), "old price"),
                        "qty": _number(b.get("qty"), "added quantity"), "price": _number(b.get("price"), "buy price")})
            new["new_qty"] = new["old_qty"] + new["qty"]
            new["new_avg"] = (new["old_qty"] * new["old_avg"] + new["qty"] * new["price"]) / new["new_qty"]
    con.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in new)} WHERE id=?", (*new.values(), r["id"]))
    if table == "entries":
        try:
            ledger.compute(db.entries(con))
        except ledger.LedgerError as err:
            raise ValueError(f"This change does not fit with the other entries: {err}")
        if r["kind"] in ("BUY", "MOVE"):           # keep LAS / Only Cash if the entry went to another account
            old_acc, acc = r["account2"] or r["account"], new["account2"] or new["account"]
            if (new["type2"] or new["type"]) == "Cash" and acc != old_acc:
                con.execute("INSERT OR IGNORE INTO tags SELECT scrip, ?, type, tag FROM tags WHERE scrip=? AND account=? "
                            "AND type='Cash'", (acc, r["scrip"], old_acc))
    changed = [k for k in new if new[k] != r[k]]
    if table == "dividends" and changed:           # from now on the automatic check leaves it alone
        con.execute("UPDATE dividends SET hand=1 WHERE id=?", (r["id"],))
    if changed:
        db.log(con, me["name"], f"edit {b['what']}", {"id": r["id"], "scrip": r["scrip"], "was": {k: r[k] for k in changed},
                                                      "now": {k: new[k] for k in changed}})
    return {"ok": True, "msg": f"{r['scrip']} updated." if changed else "Nothing was changed."}


def _stock(con, me, b):
    r = con.execute("SELECT * FROM stocks WHERE scrip=?", (b.get("scrip"),)).fetchone()
    if not r:
        raise ValueError("Stock not found.")
    new = {"target": _number(b.get("target"), "target price"), "industry": _text(b.get("industry"), 40),
           "remark": _text(b.get("remark"), 60)}
    if not new["industry"]:
        raise ValueError("Enter the industry.")
    con.execute("UPDATE stocks SET target=?, industry=?, remark=? WHERE scrip=?", (*new.values(), r["scrip"]))
    positions, _ = ledger.compute(db.entries(con))
    for t in b.get("tags") or []:
        where = (r["scrip"], t.get("account"), "Cash")
        if _find(positions, *where):
            con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?)", (*where, _choice(t.get("tag"), TAGS, "tag")))
    db.log(con, me["name"], "edit stock", {"scrip": r["scrip"], "was": {k: r[k] for k in new}, "now": new, "tags": b.get("tags")})
    return {"ok": True, "msg": f"{r['scrip']} updated."}


def _views(con):
    stocks = {s["scrip"]: s for s in db.rows(con, "SELECT * FROM stocks")}
    tags = {(t["scrip"], t["account"], t["type"]): t["tag"] for t in db.rows(con, "SELECT * FROM tags")}
    entries = db.entries(con)
    positions, exits = ledger.compute(entries)
    held = [{**ledger.value(p, stocks[p["scrip"]]), "lots": p["lots"],
             "tag": "F&O" if p["type"] == "F&O" else tags.get((p["scrip"], p["account"], p["type"]), "Not set")}
            for p in positions]
    combined = [ledger.value(m, stocks[m["scrip"]]) for m in ledger.master(positions)]
    combined.sort(key=lambda r: r["tpnl_pct"])
    return stocks, entries, held, exits, combined


def _state(con, me):
    stocks, entries, held, exits, combined = _views(con)
    names = {p["scrip"] for p in held}
    from app.telegram.bot_sender import BOT_TOKEN          # without the bot's key Telegram is not offered
    send_to = [t for t, k, ready in (("discord", "discord_webhook", True), ("telegram", "telegram_chat", BOT_TOKEN))
               if ready and db.setting(con, k, "")]
    edited = {}                                # "entry:12" -> who changed it last
    for a in db.rows(con, "SELECT at, user, action, detail FROM audit WHERE action IN "
                          "('edit entry','edit exit','edit average','edit dividend') ORDER BY id"):
        edited[f"{a['action'][5:]}:{json.loads(a['detail'])['id']}"] = {"user": a["user"], "at": a["at"]}
    from mis import mtm
    averages = []
    ledger.compute(entries, averages)
    times = sorted(stocks[s]["price_at"] for s in names)
    return {"me": me, "today": db.today(), "start_date": db.setting(con, "start_date"),
            "accounts": ledger.ACCOUNTS, "tags": TAGS, "div_types": DIV_TYPES, "stocks": stocks, "entries": entries,
            "positions": held, "exits": exits, "averages": averages, "send_to": send_to, "edited": edited, "master": combined,
            "mtm": mtm.live(held, stocks), "mtm_send": bool(db.setting(con, "mtm_webhook", "")),
            "excel_realised": float(db.setting(con, "excel_realised", "0")),
            "excel_realised_by": {a: float(v) for a in ledger.ACCOUNTS
                                  if (v := db.setting(con, "excel_realised_" + a, ""))},
            "prices": {"oldest": times[0] if times else "", "newest": times[-1] if times else "",
                       "running": prices.status["running"], "failed": prices.status["failed"],
                       "age": time.time() - prices.status["finished"]}}


def signed_in(token):
    with db.connect() as con:
        return bool(users.session_user(con, token))


def _send(b, token):
    """Send the daily picture. No transaction stays open while Discord or Telegram answers."""
    from mis import send
    with db.connect() as con:
        me = users.session_user(con, token)
        if not me:
            raise Denied(401, "Please sign in.")
        if me["must_change"] or me["role"] not in ("admin", "editor"):
            raise Denied(403, "Your login can view but not send.")
        where = {"discord": db.setting(con, "discord_webhook", ""), "telegram": db.setting(con, "telegram_chat", "")}
    to = [t for t in ("discord", "telegram") if t in (b.get("to") or [])]
    if not to:
        raise ValueError("Choose where to send it.")
    if any(not where[t] for t in to):
        raise ValueError("That channel is not connected yet.")
    img, text = send.picture(b.get("image")), str(b.get("message") or "").strip()[:900]
    name = f"portfolio_{db.today()}.png"
    problems = {t: getattr(send, t)(where[t], img, name, text) for t in to}
    with db.connect(write=True) as con:
        db.log(con, me["name"], "send daily picture", {"message": text, "result": {t: p or "sent" for t, p in problems.items()}})
    sent = " and ".join(t.title() for t in to if not problems[t])
    bad = ". ".join(f"{t.title()}: {p}" for t, p in problems.items() if p)
    if bad:
        return 502, {"ok": False, "msg": (f"Sent to {sent}. " if sent else "") + bad + "."}
    return 200, {"ok": True, "msg": f"Sent to {sent}."}


def _send_mtm(token):
    """Send today's MTM to its Discord channel now."""
    from mis import evening, mtm
    with db.connect() as con:
        me = users.session_user(con, token)
        if not me:
            raise Denied(401, "Please sign in.")
        if me["must_change"] or me["role"] not in ("admin", "editor"):
            raise Denied(403, "Your login can view but not send.")
    nifty = evening.index("^NSEI", waits=(0, 2))
    if nifty and nifty[1] != db.today():
        raise ValueError("The market has not traded today, so there is no MTM to send.")
    try:
        text = mtm.post(datetime.now(db.IST), waits=(0,), turns=1)
    except RuntimeError as e:
        return 502, {"ok": False, "msg": f"Not sent: {e}."}
    with db.connect(write=True) as con:
        db.log(con, me["name"], "send MTM", {"message": text})
    return 200, {"ok": True, "msg": "MTM sent to Discord.", "text": text}


def handle(method, path, body, token):
    """path is the part after /api/mis/."""
    try:
        if (method, path) == ("POST", "login"):
            t = users.login(body.get("user"), body.get("password"))
            return (200, {"ok": True, "token": t}) if t else (401, {"ok": False, "msg": "Wrong user name or password."})
        if (method, path) == ("POST", "send"):
            return _send(body, token)
        if (method, path) == ("POST", "send_mtm"):
            return _send_mtm(token)
        if (method, path) == ("POST", "dividend_check"):
            with db.connect() as con:
                me = users.session_user(con, token)
            if not me:
                raise Denied(401, "Please sign in.")
            if me["must_change"] or me["role"] not in ("admin", "editor"):
                raise Denied(403, "Your login can view but not make this change.")
            return 200, {"ok": True, "msg": auto_dividends.check()}
        with db.connect(write=method == "POST" and path not in ("preview", "prices")) as con:
            me = users.session_user(con, token)
            if not me:
                raise Denied(401, "Please sign in.")
            return _route(con, me, method, path, body, token)
    except Denied as e:
        return e.code, {"ok": False, "msg": str(e)}
    except PermissionError as e:
        return 429, {"ok": False, "msg": str(e)}
    except ValueError as e:                    # includes LedgerError; messages are written for the user
        return 400, {"ok": False, "msg": str(e)}


def _route(con, me, method, path, b, token):
    name = me["name"]

    def need(*roles):
        if me["role"] not in roles:
            raise Denied(403, "Your login can view but not make this change.")

    if method == "POST" and path == "logout":
        users.logout(con, token)
        return 200, {"ok": True}
    if method == "POST" and path == "password":
        if not users.check_password(con, name, b.get("old")):
            raise ValueError("The current password is wrong.")
        if b.get("old") == b.get("new"):
            raise ValueError("Choose a different password.")
        users.set_password(con, name, b.get("new"), must_change=False)
        db.log(con, name, "change password", "")
        return 200, {"ok": True, "msg": "Password changed. Sign in again."}
    if method == "GET" and path == "me":
        return 200, me
    if me["must_change"]:
        raise Denied(403, "Set your own password first.")

    if method == "GET":
        if path == "state":
            return 200, _state(con, me)
        if path == "past_exits":
            return 200, db.rows(con, "SELECT * FROM past_exits ORDER BY date DESC, id DESC")
        if path == "past_averages":
            return 200, db.rows(con, "SELECT * FROM past_averages ORDER BY date DESC, id DESC")
        if path == "dividends":
            return 200, db.rows(con, "SELECT * FROM dividends WHERE deleted=0 ORDER BY fy DESC, max(date, record_date) DESC, id DESC")
        if path == "dividend_events":
            return 200, {"events": db.rows(con, "SELECT * FROM dividend_events ORDER BY ex_date"),
                         "checked": db.setting(con, "dividends_checked", ""), "problem": db.setting(con, "dividends_problem", "")}
        if path == "history":
            return 200, history.report(con)
        if path == "history.xlsx":
            from mis import sheet
            return 200, sheet.history(history.series(con))
        if path == "daily.xlsx":
            from mis import sheet
            stocks, _, _, exits, combined = _views(con)
            day = max((stocks[r["scrip"]]["price_at"][:10] for r in combined), default=db.today())
            return 200, sheet.build(combined, datetime.strptime(day, "%Y-%m-%d").strftime("%-d %b %Y"),
                                    float(db.setting(con, "excel_realised", "0")) + sum(x["pnl"] for x in exits))
        if path == "users":
            need("admin")
            return 200, db.rows(con, "SELECT name, role, active, must_change FROM users ORDER BY name")
        if path == "audit":
            need("admin")
            return 200, db.rows(con, "SELECT * FROM audit ORDER BY id DESC LIMIT 300")
    else:
        if path == "prices":
            held = {p["scrip"] for p in ledger.compute(db.entries(con))[0]}
            return 200, {"ok": True, "started": prices.refresh(sorted(held))}
        if path == "preview":
            need("admin", "editor")
            return 200, _preview(con, _entry(con, b))
        if path in ("entry", "edit", "delete", "stock", "dividend"):
            need("admin", "editor")
            out = {"entry": _save, "edit": _edit, "delete": _delete, "stock": _stock, "dividend": _add_dividend}[path](con, me, b)
            auto_dividends.sync(con)                    # a new or corrected trade can change who was due a dividend
            if path in ("entry", "edit", "delete"):
                history.rebuild(con)                    # and the value of the days since then
            return 200, out
        if path == "user_add":
            need("admin")
            new = users.create(con, b.get("name"), b.get("role"), b.get("password"))
            db.log(con, name, "add user", f"{new} ({b.get('role')})")
            return 200, {"ok": True, "msg": f"{new} added. They must change the password at first sign-in."}
        if path == "user_edit":
            need("admin")
            users.update(con, name, b.get("name"), b.get("role"), b.get("active"), b.get("password"))
            db.log(con, name, "edit user", {"name": b.get("name"), "role": b.get("role"), "active": b.get("active"),
                                             "password_reset": bool(b.get("password"))})
            return 200, {"ok": True, "msg": f"{b.get('name')} updated."}
    raise Denied(404, "Not found.")
