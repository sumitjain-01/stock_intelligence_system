"""
Stock bot web dashboard — watchlists, alert archive, heatmaps.

Standard library only, so it runs on the 1 GB server without extra installs.

    python3 webapp/server.py                  # http://127.0.0.1:1409

Environment:
    DASHBOARD_PORT       default 1409
    DASHBOARD_HOST       default 127.0.0.1 (put nginx in front when going live)
    DASHBOARD_PASSWORD   if set, HTTP basic auth is required (user: sumit)
    RESTART_CMD          run after a watchlist edit, e.g. "sudo systemctl restart stockbot"
"""

import os
import re
import sys
import json
import base64
import hmac
import shlex
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app.store import watchlist as wl  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
DATA = os.path.join(ROOT, "data")
HEATMAPS = os.path.join(DATA, "heatmaps")
ALERTS_FILE = os.path.join(DATA, "sent_alerts.json")
INDEX_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
HEATMAP_NAME = re.compile(r"^(india|global)_\d{4}-\d{2}-\d{2}\.png$")

PORT = int(os.getenv("DASHBOARD_PORT", "1409"))
HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
RESTART_CMD = os.getenv("RESTART_CMD", "")

_jobs = {}            # region -> {"state": running|done|error, "msg": str}
_jobs_lock = threading.Lock()


def _restart_bot() -> str:
    if not RESTART_CMD:
        return "Bot will pick this up on its next restart."
    try:
        subprocess.run(shlex.split(RESTART_CMD), timeout=60, check=True)
        return "Bot restarted — change is live."
    except Exception as e:
        return f"Saved, but bot restart failed ({type(e).__name__}). Restart it manually."


def _load_alerts() -> dict:
    try:
        with open(ALERTS_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _alerts(region: str, q: str, stock: str, days: int) -> list:
    store = _load_alerts()
    cutoff = (datetime.now(IST) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    q, stock = q.lower(), stock.lower()
    out = []
    for day in sorted(store, reverse=True):
        if day < cutoff:
            break
        for a in reversed(store[day]):
            if region and a.get("region") != region:
                continue
            if stock and a.get("stock", "").lower() != stock:
                continue
            if q and q not in f"{a.get('stock','')} {a.get('title','')} {a.get('summary','')}".lower():
                continue
            out.append({**a, "date": day})
    return out


def _summary() -> dict:
    store = _load_alerts()
    today = datetime.now(IST).strftime("%Y-%m-%d")
    week_cut = (datetime.now(IST) - timedelta(days=6)).strftime("%Y-%m-%d")
    todays = store.get(today, [])
    week = [a for d, v in store.items() if d >= week_cut for a in v]
    daily = []
    for i in range(13, -1, -1):
        d = (datetime.now(IST) - timedelta(days=i)).strftime("%Y-%m-%d")
        rows = store.get(d, [])
        daily.append({"date": d, "india": sum(1 for a in rows if a.get("region") == "IN"),
                      "global": sum(1 for a in rows if a.get("region") != "IN")})
    counts = {}
    for a in week:
        counts[a.get("stock", "?")] = counts.get(a.get("stock", "?"), 0) + 1
    return {
        "india_count": len(wl.load_indian_watchlist()),
        "global_count": len(wl.load_global_watchlist()),
        "alerts_today": len(todays),
        "alerts_week": len(week),
        "daily": daily,
        "top_stocks": sorted(counts.items(), key=lambda x: -x[1])[:8],
        "heatmaps": _heatmaps()[:2],
        "pending": wl.pending_changes()["count"],
        "live_restart": bool(RESTART_CMD),
    }


def _heatmaps() -> list:
    try:
        names = [n for n in os.listdir(HEATMAPS) if HEATMAP_NAME.match(n)]
    except FileNotFoundError:
        return []
    out = []
    for n in sorted(names, key=lambda n: n.split("_", 1)[1], reverse=True):
        st = os.stat(os.path.join(HEATMAPS, n))
        out.append({"file": n, "region": n.split("_")[0], "date": n.split("_", 1)[1][:10],
                    "size_kb": round(st.st_size / 1024),
                    "made": datetime.fromtimestamp(st.st_mtime, IST).strftime("%-d %b, %-I:%M %p")})
    return out


def _generate(region: str):
    try:
        from app.fetchers.heatmap import build_heatmap
        img, priced = build_heatmap(region)
        msg = "Heatmap ready." if img else f"Only {len(priced)} prices came back — try again later."
        state = "done" if img else "error"
    except Exception as e:
        state, msg = "error", f"Failed: {type(e).__name__}: {e}"
    with _jobs_lock:
        _jobs[region] = {"state": state, "msg": msg}


class Handler(BaseHTTPRequestHandler):
    server_version = "StockDash/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[dash] {self.address_string()} {fmt % args}\n")

    # ── helpers ──
    def _authed(self) -> bool:
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                if hmac.compare_digest(pw, PASSWORD):
                    return True
            except Exception:
                pass
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Stock Dashboard"')
        self.end_headers()
        return False

    def _send(self, code: int, body: bytes, ctype: str, extra: dict = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _body(self) -> dict:
        # JSON-only POSTs: a cross-site HTML form cannot send this content type.
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("JSON body required")
        n = min(int(self.headers.get("Content-Length", 0) or 0), 10_000)
        return json.loads(self.rfile.read(n) or b"{}")

    # ── routes ──
    def do_GET(self):
        if not self._authed():
            return
        url = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        p = url.path

        if p == "/":
            with open(INDEX_HTML, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                   "script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"})
        if p == "/api/summary":
            return self._json(_summary())
        if p == "/api/watchlist":
            rows = wl.load_global_watchlist() if qs.get("region") == "global" else wl.load_indian_watchlist()
            return self._json([{"name": r.get("name", ""), "symbol": r.get("symbol", ""),
                                "exchange": r.get("exchange", ""), "bse_code": r.get("BSE Code", "")}
                               for r in rows])
        if p == "/api/alerts":
            try:
                days = max(1, min(int(qs.get("days", 3)), 35))
            except ValueError:
                days = 3
            region = {"india": "IN", "global": "GLOBAL"}.get(qs.get("region", ""), "")
            rows = _alerts(region, qs.get("q", ""), qs.get("stock", ""), days)
            return self._json({"total": len(rows), "items": rows[:300]})
        if p == "/api/heatmaps":
            with _jobs_lock:
                jobs = dict(_jobs)
            return self._json({"files": _heatmaps(), "jobs": jobs})
        if p.startswith("/heatmaps/"):
            name = p[len("/heatmaps/"):]
            if not HEATMAP_NAME.match(name):
                return self._json({"error": "not found"}, 404)
            try:
                with open(os.path.join(HEATMAPS, name), "rb") as f:
                    data = f.read()
            except FileNotFoundError:
                return self._json({"error": "not found"}, 404)
            disp = "attachment" if qs.get("download") else "inline"
            return self._send(200, data, "image/png", {"Content-Disposition": f'{disp}; filename="{name}"'})
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._authed():
            return
        try:
            body = self._body()
        except Exception as e:
            return self._json({"ok": False, "msg": str(e)}, 400)
        p = urlparse(self.path).path
        region = body.get("region", "india")

        if p == "/api/watchlist/add":
            if region == "global":
                ok, msg = wl.add_global_stock(body.get("name", ""), body.get("symbol", ""), body.get("exchange", ""))
            else:
                ok, msg = wl.add_stock(body.get("name", ""), body.get("bse_code", ""), body.get("symbol", ""))
            if ok:
                msg += " " + _restart_bot()
            return self._json({"ok": ok, "msg": msg})

        if p == "/api/watchlist/remove":
            fn = wl.remove_global_stock if region == "global" else wl.remove_stock
            ok, msg = fn(body.get("symbol", ""))
            if ok:
                msg += " " + _restart_bot()
            return self._json({"ok": ok, "msg": msg})

        if p == "/api/heatmaps/generate":
            if region not in ("india", "global"):
                return self._json({"ok": False, "msg": "Unknown region"}, 400)
            with _jobs_lock:
                if _jobs.get(region, {}).get("state") == "running":
                    return self._json({"ok": False, "msg": "Already generating."})
                _jobs[region] = {"state": "running", "msg": "Fetching prices…"}
            threading.Thread(target=_generate, args=(region,), daemon=True).start()
            return self._json({"ok": True, "msg": "Started — takes about 30 seconds."})

        return self._json({"ok": False, "msg": "not found"}, 404)


if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost") and not PASSWORD:
        sys.exit("Refusing to listen publicly without DASHBOARD_PASSWORD set.")
    print(f"Dashboard on http://{HOST}:{PORT}  (auth {'on' if PASSWORD else 'off'})", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
