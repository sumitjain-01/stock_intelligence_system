"""
Storage for the MIS desk: data/mis.db (SQLite, gitignored, included in the nightly backup of data/).
Entries are never erased: a deleted entry is only marked, and every change is written to the audit table.
"""

import os
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.getenv("MIS_DB", os.path.join(ROOT, "data", "mis.db"))
IST = timezone(timedelta(hours=5, minutes=30))

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('admin','editor','viewer')),
  salt BLOB NOT NULL, hash BLOB NOT NULL, active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user TEXT NOT NULL REFERENCES users(name), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS stocks(
  scrip TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', industry TEXT NOT NULL DEFAULT '', target REAL,
  remark TEXT NOT NULL DEFAULT '', price REAL, prev REAL, price_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK(kind IN ('OPEN','BUY','SELL','ROLL','MOVE')),
  date TEXT NOT NULL, scrip TEXT NOT NULL REFERENCES stocks(scrip), account TEXT NOT NULL, type TEXT NOT NULL,
  qty INTEGER, price REAL NOT NULL, price2 REAL, account2 TEXT, type2 TEXT, charges REAL NOT NULL DEFAULT 0,
  by_user TEXT NOT NULL, at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tags(
  scrip TEXT NOT NULL, account TEXT NOT NULL, type TEXT NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(scrip, account, type));
CREATE TABLE IF NOT EXISTS past_exits(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, scrip TEXT NOT NULL, industry TEXT NOT NULL,
  qty REAL NOT NULL, avg REAL NOT NULL, price REAL NOT NULL, pnl REAL NOT NULL);
CREATE TABLE IF NOT EXISTS past_averages(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, scrip TEXT NOT NULL, tag TEXT NOT NULL, note TEXT NOT NULL,
  old_qty REAL NOT NULL, old_avg REAL NOT NULL, qty REAL NOT NULL, price REAL NOT NULL,
  new_qty REAL NOT NULL, new_avg REAL NOT NULL);
CREATE TABLE IF NOT EXISTS dividends(
  id INTEGER PRIMARY KEY AUTOINCREMENT, fy INTEGER NOT NULL, record_date TEXT NOT NULL, date TEXT NOT NULL,
  scrip TEXT NOT NULL, account TEXT NOT NULL, type TEXT NOT NULL, qty REAL NOT NULL, dps REAL NOT NULL,
  gross REAL NOT NULL, tds REAL, note TEXT NOT NULL DEFAULT '', by_user TEXT NOT NULL, at TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0,    -- 1 = by a person, 2 = withdrawn by auto_dividends
  event INTEGER, slot TEXT, hand INTEGER NOT NULL DEFAULT 0);   -- automatic ones: which event, for whom, edited by hand
  -- date = credited on; tds NULL = the Excel did not record it
CREATE TABLE IF NOT EXISTS dividend_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, scrip TEXT NOT NULL, ex_date TEXT NOT NULL, record_date TEXT NOT NULL, dps REAL,
  subject TEXT NOT NULL, seen TEXT NOT NULL, UNIQUE(scrip, ex_date));     -- dps NULL = amount not clear from NSE
CREATE TABLE IF NOT EXISTS closes(scrip TEXT NOT NULL, date TEXT NOT NULL, close REAL NOT NULL, PRIMARY KEY(scrip, date));
CREATE TABLE IF NOT EXISTS daily(
  date TEXT PRIMARY KEY, inv REAL NOT NULL, mv REAL NOT NULL, realised REAL NOT NULL, cash_inv REAL, cash_mv REAL,
  fno_inv REAL, fno_mv REAL, accounts TEXT, skip INTEGER NOT NULL DEFAULT 0, src TEXT NOT NULL);      -- see mis/history.py
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, user TEXT NOT NULL,
  action TEXT NOT NULL, detail TEXT NOT NULL);
"""


def now():
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def today():
    return datetime.now(IST).strftime("%Y-%m-%d")


def fy(date):
    """2026-04-01 to 2027-03-31 is 2027 (FY27)."""
    return int(date[:4]) + (date[5:7] >= "04")


@contextmanager
def connect(write=False):
    """One transaction. write=True takes the write lock first, so two people cannot save over each other."""
    if not os.path.exists(PATH):
        os.close(os.open(PATH, os.O_CREAT | os.O_WRONLY, 0o600))
    con = sqlite3.connect(PATH, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='daily'").fetchone():
            con.executescript(SCHEMA)
            if "event" not in {r["name"] for r in con.execute("PRAGMA table_info(dividends)")}:       # made before 2026-12-31 evening
                for col in ("event INTEGER", "slot TEXT", "hand INTEGER NOT NULL DEFAULT 0"):
                    con.execute(f"ALTER TABLE dividends ADD COLUMN {col}")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args)]


def entries(con):
    return rows(con, "SELECT * FROM entries WHERE deleted=0 ORDER BY date, id")


def setting(con, key, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def log(con, user, action, detail):
    con.execute("INSERT INTO audit(at,user,action,detail) VALUES(?,?,?,?)",
                (now(), user, action, detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)))
