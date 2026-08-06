"""
openai_cost.py
--------------
Billed OpenAI spend from the organization costs API.

Replaces the dashboard's earlier estimate-from-alert-volume, which ran about
a third low (it guessed ~₹58/day against ₹87 actually billed on 5 Aug).

Needs OPENAI_ADMIN_KEY — an admin key (sk-admin-...) with api.usage.read.
The ordinary project key returns 403 for this endpoint. Calls to the usage
and costs endpoints are not themselves billed.

Response shape, observed 2026-08-06:
  {"data":[{"start_time":<epoch>, "results":[{"amount":{"value":"0.904903...",
    "currency":"usd"}, "project_name":"Default Project", ...}]}]}
  amount.value is a decimal STRING, not a number.

Results are cached to data/openai_cost.json so a failed call shows the last
known figures rather than blanking the dashboard.
"""

import os
import json
import requests
from datetime import datetime, timezone, timedelta

# Loaded here rather than relying on the caller: dashboard_gen.py runs as a
# standalone systemd job and never calls load_dotenv, so without this the
# admin key is absent and the panel silently falls back to estimates.
try:
    from dotenv import load_dotenv
    load_dotenv(".env")
except Exception:
    pass

COSTS_URL = "https://api.openai.com/v1/organization/costs"
CACHE = "data/openai_cost.json"
IST = timezone(timedelta(hours=5, minutes=30))
USD_INR = 96


def _cache_read():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except Exception:
        return None


def _cache_write(d):
    try:
        os.makedirs("data", exist_ok=True)
        tmp = CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, CACHE)
    except Exception as e:
        print(f"[Cost] cache write failed: {e}")


def fetch_costs(days: int = 14) -> dict:
    """
    {"daily":[{"date","usd","inr"}], "today_usd", "mtd_usd", "live":bool,
     "fetched_at":iso}. Falls back to cache, then to empty.
    """
    key = os.getenv("OPENAI_ADMIN_KEY", "")
    if not key:
        c = _cache_read()
        return c if c else {"daily": [], "live": False, "reason": "no admin key"}

    start = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    try:
        r = requests.get(
            COSTS_URL,
            headers={"Authorization": f"Bearer {key}"},
            params={"start_time": start, "bucket_width": "1d", "limit": days + 2},
            timeout=30,
        )
        if r.status_code != 200:
            print(f"[Cost] HTTP {r.status_code}: {r.text[:120]}")
            c = _cache_read()
            if c:
                c["live"] = False
                c["reason"] = f"HTTP {r.status_code}"
            return c or {"daily": [], "live": False, "reason": f"HTTP {r.status_code}"}

        daily = []
        for b in r.json().get("data", []):
            usd = 0.0
            for res in b.get("results", []):
                try:                       # amount.value is a decimal string
                    usd += float(res.get("amount", {}).get("value", 0) or 0)
                except (TypeError, ValueError):
                    pass
            day = datetime.fromtimestamp(b["start_time"], IST).strftime("%Y-%m-%d")
            daily.append({"date": day, "usd": round(usd, 4), "inr": round(usd * USD_INR)})

        today = datetime.now(IST).strftime("%Y-%m-%d")
        month = today[:7]
        out = {
            "daily": daily,
            "today_usd": next((d["usd"] for d in daily if d["date"] == today), 0.0),
            "mtd_usd": round(sum(d["usd"] for d in daily if d["date"].startswith(month)), 4),
            "live": True,
            "fetched_at": datetime.now(IST).strftime("%d %b %H:%M IST"),
        }
        _cache_write(out)
        return out

    except Exception as e:
        print(f"[Cost] fetch failed: {e}")
        c = _cache_read()
        if c:
            c["live"] = False
            c["reason"] = type(e).__name__
        return c or {"daily": [], "live": False, "reason": type(e).__name__}
