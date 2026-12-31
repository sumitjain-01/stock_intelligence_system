"""Logins for the MIS desk: one per person, separate from the news dashboard's shared password."""

import hashlib
import hmac
import os
import re
import secrets
import threading
import time

from mis import db

ROLES = ("admin", "editor", "viewer")
SESSION_HOURS = 12
MIN_PASSWORD = 10
LOCK_AFTER, LOCK_WINDOW = 5, 600

_fails, _fails_lock = {}, threading.Lock()
_scrypt_gate = threading.Semaphore(2)      # each check needs 16 MB; the server has 1 GB


def _hash(password, salt):
    with _scrypt_gate:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(name):
    name = str(name or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{2,30}", name):
        raise ValueError("User name: 2 to 30 letters, numbers, dots or dashes, without spaces.")
    return name


def set_password(con, name, password, must_change):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= 200:
        raise ValueError(f"Password must have at least {MIN_PASSWORD} characters.")
    salt = os.urandom(16)
    con.execute("UPDATE users SET salt=?, hash=?, must_change=? WHERE name=?",
                (salt, _hash(password, salt), int(must_change), name))
    con.execute("DELETE FROM sessions WHERE user=?", (name,))


def create(con, name, role, password, must_change=True):
    name = clean_name(name)
    if role not in ROLES:
        raise ValueError("Choose a role: admin, editor or viewer.")
    if con.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
        raise ValueError(f"{name} already exists.")
    con.execute("INSERT INTO users(name,role,salt,hash) VALUES(?,?,x'',x'')", (name, role))
    set_password(con, name, password, must_change)
    return name


def login(name, password):
    """Returns a session token, or None if the login is wrong. Raises PermissionError when locked."""
    name, password = str(name or "").strip().lower()[:60], str(password or "")[:200]
    now = time.time()
    with _fails_lock:
        for k in [k for k, v in _fails.items() if now - v[-1] > LOCK_WINDOW]:
            del _fails[k]
        if len([t for t in _fails.get(name, []) if now - t < LOCK_WINDOW]) >= LOCK_AFTER:
            raise PermissionError("Too many wrong passwords. Try again in 10 minutes.")
    with db.connect() as con:
        u = con.execute("SELECT * FROM users WHERE name=? AND active=1", (name,)).fetchone()
    good = hmac.compare_digest(_hash(password, u["salt"] if u else b"x" * 16), u["hash"] if u else b"\0" * 64)
    if not (u and good):
        with _fails_lock:
            _fails.setdefault(name, []).append(now)
        return None
    with _fails_lock:
        _fails.pop(name, None)
    token = secrets.token_urlsafe(32)
    with db.connect(write=True) as con:
        con.execute("DELETE FROM sessions WHERE expires<?", (now,))
        con.execute("INSERT INTO sessions VALUES(?,?,?)", (_token_hash(token), name, now + SESSION_HOURS * 3600))
        db.log(con, name, "login", "")
    return token


def session_user(con, token):
    r = con.execute("SELECT u.name, u.role, u.must_change FROM sessions s JOIN users u ON u.name=s.user "
                    "WHERE s.token_hash=? AND s.expires>? AND u.active=1", (_token_hash(token or ""), time.time())).fetchone()
    return dict(r) if r else None


def logout(con, token):
    con.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def check_password(con, name, password):
    u = con.execute("SELECT salt, hash FROM users WHERE name=?", (name,)).fetchone()
    return hmac.compare_digest(_hash(str(password or "")[:200], u["salt"]), u["hash"])


def update(con, me, name, role=None, active=None, password=None):
    if not con.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
        raise ValueError("User not found.")
    if name == me and (active is False or role not in (None, "admin")):
        raise ValueError("You cannot remove your own admin access.")
    if role is not None:
        if role not in ROLES:
            raise ValueError("Choose a role: admin, editor or viewer.")
        con.execute("UPDATE users SET role=? WHERE name=?", (role, name))
    if active is not None:
        con.execute("UPDATE users SET active=? WHERE name=?", (int(bool(active)), name))
        con.execute("DELETE FROM sessions WHERE user=?", (name,))
    if password:
        set_password(con, name, password, must_change=True)
