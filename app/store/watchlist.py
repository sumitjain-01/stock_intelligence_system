"""
watchlist.py
------------
Single source of truth for both watchlists: the git-tracked CSVs, plus any
edits made from the web dashboard.

Why the overrides layer exists: the CSVs are tracked in git and the server
receives them by `git pull` on every deploy. The server has no push access, so
anything written directly into a CSV there would be wiped by the next deploy.
Dashboard edits therefore go into data/watchlist_overrides.json (gitignored).

Indian stocks are keyed by NSE symbol; legacy entries keyed by BSE code are
still honoured. Global stocks are keyed by ticker symbol.
"""

import os
import csv
import json
import threading

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INDIA_CSV = os.path.join(_ROOT, "indian_watchlist.csv")
GLOBAL_CSV = os.path.join(_ROOT, "global_watchlist.csv")
OVERRIDES = os.path.join(_ROOT, "data", "watchlist_overrides.json")
_lock = threading.RLock()


def _load_overrides() -> dict:
    try:
        with open(OVERRIDES) as f:
            d = json.load(f)
    except Exception:
        d = {}
    for k in ("added", "removed", "global_added", "global_removed"):
        d.setdefault(k, [])
    return d


def _save_overrides(d: dict):
    os.makedirs(os.path.dirname(OVERRIDES), exist_ok=True)
    tmp = OVERRIDES + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, OVERRIDES)


def _read_csv(path: str) -> list:
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except Exception as e:
        print(f"[Watchlist] CSV read failed ({path}): {e}")
        return []


def _s(v) -> str:
    return str(v or "").strip()


# ── India ───────────────────────────────────────────────────────────────

def load_indian_watchlist() -> list:
    """CSV rows with dashboard additions applied and removals filtered out."""
    ov = _load_overrides()
    removed = {_s(c).upper() for c in ov["removed"]}

    def gone(r):
        return _s(r.get("BSE Code")).upper() in removed or _s(r.get("symbol")).upper() in removed

    out = [r for r in _read_csv(INDIA_CSV) if not gone(r)]
    have = {_s(r.get("symbol")).upper() for r in out} | {_s(r.get("BSE Code")) for r in out}

    for a in ov["added"]:
        sym, code = _s(a.get("symbol")).upper(), _s(a.get("bse_code"))
        row = {"name": a.get("name", ""), "BSE Code": code, "symbol": sym, "exchange": "NSE"}
        if (sym and sym in have) or (code and code in have) or gone(row):
            continue
        out.append(row)
        have |= {sym, code}
    return out


def add_stock(name: str, bse_code: str = "", symbol: str = "") -> tuple:
    """Add an Indian stock. Returns (ok, message)."""
    name, code, sym = _s(name), _s(bse_code), _s(symbol).upper()
    if not name or not sym:
        return False, "Need a company name and an NSE symbol."
    if code and not code.isdigit():
        return False, "BSE code must be numeric (or leave it blank)."

    with _lock:
        ov = _load_overrides()
        ov["removed"] = [c for c in ov["removed"] if _s(c).upper() not in {sym, code}]
        _save_overrides(ov)
        if any(_s(r.get("symbol")).upper() == sym for r in load_indian_watchlist()):
            return False, f"{sym} is already being tracked."
        ov["added"] = [a for a in ov["added"] if _s(a.get("symbol")).upper() != sym]
        ov["added"].append({"name": name, "bse_code": code, "symbol": sym})
        _save_overrides(ov)
    return True, f"Added {name} ({sym})."


def remove_stock(key: str) -> tuple:
    """Remove an Indian stock by NSE symbol (or legacy BSE code)."""
    key = _s(key).upper()
    if not key:
        return False, "No stock selected."
    with _lock:
        row = next((r for r in load_indian_watchlist()
                    if key in {_s(r.get("symbol")).upper(), _s(r.get("BSE Code"))}), None)
        if not row:
            return False, f"{key} is not in the watchlist."
        ov = _load_overrides()
        sym = _s(row.get("symbol")).upper() or key
        ov["added"] = [a for a in ov["added"] if _s(a.get("symbol")).upper() != sym]
        in_csv = any(_s(r.get("symbol")).upper() == sym for r in _read_csv(INDIA_CSV))
        if in_csv and sym not in {_s(c).upper() for c in ov["removed"]}:
            ov["removed"].append(sym)
        _save_overrides(ov)
    return True, f"Removed {row.get('name') or sym}."


# ── Global ──────────────────────────────────────────────────────────────

def load_global_watchlist() -> list:
    ov = _load_overrides()
    removed = {_s(s).upper() for s in ov["global_removed"]}
    out = [r for r in _read_csv(GLOBAL_CSV) if _s(r.get("symbol")).upper() not in removed]
    have = {_s(r.get("symbol")).upper() for r in out}
    for a in ov["global_added"]:
        sym = _s(a.get("symbol")).upper()
        if not sym or sym in have or sym in removed:
            continue
        out.append({
            "symbol": sym, "exchange": a.get("exchange", "") or "UNKNOWN",
            "name": a.get("name", ""), "sheet": "International Stocks",
            "priority": 0, "search_alias": "",
        })
        have.add(sym)
    return out


def add_global_stock(name: str, symbol: str, exchange: str = "") -> tuple:
    from app.fetchers.yahoo_symbols import ALLOWED_EXCHANGES
    name, sym, exch = _s(name), _s(symbol).upper(), _s(exchange).upper()
    if not name or not sym:
        return False, "Need a company name and a ticker symbol."
    if exch not in ALLOWED_EXCHANGES:
        return False, "Pick the exchange the ticker trades on: " + ", ".join(ALLOWED_EXCHANGES) + "."
    with _lock:
        ov = _load_overrides()
        ov["global_removed"] = [s for s in ov["global_removed"] if _s(s).upper() != sym]
        _save_overrides(ov)
        if any(_s(r.get("symbol")).upper() == sym for r in load_global_watchlist()):
            return False, f"{sym} is already being tracked."
        ov["global_added"] = [a for a in ov["global_added"] if _s(a.get("symbol")).upper() != sym]
        ov["global_added"].append({"name": name, "symbol": sym, "exchange": exch})
        _save_overrides(ov)
    return True, f"Added {name} ({sym})."


def remove_global_stock(symbol: str) -> tuple:
    sym = _s(symbol).upper()
    if not sym:
        return False, "No stock selected."
    with _lock:
        row = next((r for r in load_global_watchlist() if _s(r.get("symbol")).upper() == sym), None)
        if not row:
            return False, f"{sym} is not in the watchlist."
        ov = _load_overrides()
        ov["global_added"] = [a for a in ov["global_added"] if _s(a.get("symbol")).upper() != sym]
        in_csv = any(_s(r.get("symbol")).upper() == sym for r in _read_csv(GLOBAL_CSV))
        if in_csv and sym not in {_s(s).upper() for s in ov["global_removed"]}:
            ov["global_removed"].append(sym)
        _save_overrides(ov)
    return True, f"Removed {row.get('name') or sym}."


def pending_changes() -> dict:
    """Dashboard edits not yet folded back into the git CSVs."""
    ov = _load_overrides()
    n = sum(len(ov[k]) for k in ("added", "removed", "global_added", "global_removed"))
    return {**ov, "count": n}
