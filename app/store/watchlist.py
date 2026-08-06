"""
watchlist.py
------------
Single source of truth for the Indian watchlist: the CSV, plus any edits made
from the dashboard.

Why the overrides layer exists: indian_watchlist.csv is tracked in git and the
server receives it by `git pull` on every deploy. The server has no push
access, so anything written directly into the CSV there would be silently
wiped by the next deploy. Dashboard edits therefore go into
data/watchlist_overrides.json, which is gitignored and survives pulls.

Fold overrides back into the CSV periodically (see pending_changes()) so the
two don't drift far apart.
"""

import os
import json
import csv
import threading

CSV_FILE = "indian_watchlist.csv"
OVERRIDES = "data/watchlist_overrides.json"
_lock = threading.Lock()


def _load_overrides() -> dict:
    try:
        with open(OVERRIDES) as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("added", [])      # [{name, bse_code, symbol}]
    d.setdefault("removed", [])    # [bse_code]
    return d


def _save_overrides(d: dict):
    os.makedirs("data", exist_ok=True)
    tmp = OVERRIDES + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, OVERRIDES)


def load_indian_watchlist() -> list:
    """CSV rows with dashboard additions applied and removals filtered out."""
    rows = []
    try:
        with open(CSV_FILE) as f:
            rows = list(csv.DictReader(f))
    except Exception as e:
        print(f"[Watchlist] CSV read failed: {e}")

    ov = _load_overrides()
    removed = {str(c).strip() for c in ov["removed"]}

    out = [r for r in rows if str(r.get("BSE Code", "")).strip() not in removed]
    have = {str(r.get("BSE Code", "")).strip() for r in out}

    for a in ov["added"]:
        code = str(a.get("bse_code", "")).strip()
        if code and code not in have and code not in removed:
            out.append({
                "name": a.get("name", ""),
                "BSE Code": code,
                "symbol": a.get("symbol", ""),
                "exchange": "BSE",
            })
            have.add(code)
    return out


def add_stock(name: str, bse_code: str, symbol: str = "") -> tuple:
    """Returns (ok, message). Idempotent."""
    name, bse_code = (name or "").strip(), str(bse_code or "").strip()
    symbol = (symbol or "").strip().upper()
    if not name or not bse_code.isdigit():
        return False, "Need a company name and a numeric BSE code."

    with _lock:
        ov = _load_overrides()
        ov["removed"] = [c for c in ov["removed"] if str(c).strip() != bse_code]
        current = {str(r.get("BSE Code", "")).strip() for r in load_indian_watchlist()}
        if bse_code in current:
            return False, f"{name} is already being tracked."
        ov["added"] = [a for a in ov["added"] if str(a.get("bse_code")).strip() != bse_code]
        ov["added"].append({"name": name, "bse_code": bse_code, "symbol": symbol})
        _save_overrides(ov)
    return True, f"Added {name}. It will be picked up on the next scan."


def remove_stock(bse_code: str) -> tuple:
    bse_code = str(bse_code or "").strip()
    if not bse_code:
        return False, "No stock selected."

    with _lock:
        ov = _load_overrides()
        name = next((r.get("name") for r in load_indian_watchlist()
                     if str(r.get("BSE Code", "")).strip() == bse_code), bse_code)
        ov["added"] = [a for a in ov["added"] if str(a.get("bse_code")).strip() != bse_code]
        if bse_code not in {str(c).strip() for c in ov["removed"]}:
            ov["removed"].append(bse_code)
        _save_overrides(ov)
    return True, f"Removed {name}."


def pending_changes() -> dict:
    """What the dashboard has changed but the CSV doesn't yet reflect."""
    ov = _load_overrides()
    return {"added": ov["added"], "removed": ov["removed"],
            "count": len(ov["added"]) + len(ov["removed"])}
