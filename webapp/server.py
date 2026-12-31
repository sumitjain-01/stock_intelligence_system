"""
Stock bot web dashboard — watchlists, alert archive, heatmaps.

Standard library only, so it runs on the 1 GB server without extra installs.

    python3 webapp/server.py                  # http://127.0.0.1:1409

Environment:
    DASHBOARD_PORT       default 1409
    DASHBOARD_HOST       default 127.0.0.1 (put nginx in front when going live)
    DASHBOARD_PASSWORD   if set, every request needs it: "Authorization: Bearer <password>"
                         (the page's login box) or HTTP Basic (any user name)
    DASHBOARD_ALLOWED_ORIGIN  comma-separated page origins allowed to call this API from
                         another site, e.g. https://desk.vercel.app (requires a password)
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
import time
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
PUBLIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public")
STATIC = {"/": "index.html", "/config.js": "config.js", "/mis": "mis.html", "/mis.js": "mis.js"}
OPEN_PAGES = {"/mis", "/mis.js", "/config.js"}      # hold no data; the MIS page has its own sign-in
HEATMAP_NAME = re.compile(r"^(india|global)_\d{4}-\d{2}-\d{2}\.png$")

PORT = int(os.getenv("DASHBOARD_PORT", "1409"))
HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
RESTART_CMD = os.getenv("RESTART_CMD", "")
ALLOWED_ORIGINS = {o.strip().rstrip("/") for o in os.getenv("DASHBOARD_ALLOWED_ORIGIN", "").split(",") if o.strip()}

LOCK_AFTER, LOCK_WINDOW = 5, 600      # 5 wrong passwords from one address -> locked for 10 minutes
_fails = {}
_fails_lock = threading.Lock()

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


SLEEP_END = (6, 30)          # bot is stopped midnight–6:30 AM IST by systemd timers

# Scheduled deliveries: key, label, time IST, weekdays (Mon=0), grace minutes before "missed".
# Briefs/dividend are recorded in data/briefing_last_run.json; heatmaps by their archived PNG.
SCHEDULE = [
    ("heat:global", "Global heatmap",      (6, 40),  range(0, 6), 30),
    ("brief:global", "Global morning brief", (7, 30), range(0, 5), 60),
    ("heat:india",  "India heatmap",       (16, 0),  range(0, 5), 30),
    ("brief:unlisted", "Unlisted stocks news (daily; \"no news\" note on quiet days)", (16, 0), range(0, 7), 60),
    ("brief:india", "India closing brief", (18, 0),  range(0, 5), 60),
    ("brief:dividend", "Dividend check (messages only if something new)", (19, 0), range(0, 6), 60),
]


def _read(name, default):
    try:
        with open(os.path.join(DATA, name)) as f:
            return json.load(f)
    except Exception:
        return default


def _clock(dt) -> str:
    return dt.strftime("%-I:%M %p")


def _ago(mins: float) -> str:
    if mins < 1:
        return "just now"
    if mins < 90:
        return f"{mins:.0f} min ago"
    return f"{mins / 60:.1f} hours ago"


def _service() -> dict:
    """stockbot's systemd state; empty dict where systemctl isn't available (local preview)."""
    try:
        r = subprocess.run(["systemctl", "show", "stockbot", "-p", "ActiveState", "-p", "ActiveEnterTimestamp",
                            "-p", "MemoryCurrent", "-p", "MemoryMax"], capture_output=True, text=True, timeout=10)
        return dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    except Exception:
        return {}


def _scan_check(label: str, last_ts: float, every: int, now, sleeping: bool) -> dict:
    if not last_ts:
        return {"label": label, "status": "unknown", "detail": "No scan recorded yet."}
    last = datetime.fromtimestamp(last_ts, IST)
    mins = (now - last).total_seconds() / 60
    if sleeping:
        return {"label": label, "status": "off", "detail": f"Paused overnight · last scan {_clock(last)}"}
    woke = now.replace(hour=SLEEP_END[0], minute=SLEEP_END[1], second=0, microsecond=0)
    if last < woke and now < woke + timedelta(minutes=20):
        return {"label": label, "status": "pending", "detail": "Starting up after the night sleep"}
    detail = f"Last scan {_clock(last)} ({_ago(mins)}) · runs every {every} min right now"
    status = "ok" if mins <= every + 20 else "warn" if mins <= 2 * every + 30 else "bad"
    if status != "ok":
        detail = f"No scan for {_ago(mins).replace(' ago', '')} — expected every {every} min"
    return {"label": label, "status": status, "detail": detail}


def _health() -> dict:
    now = datetime.now(IST)
    wd, hm = now.weekday(), (now.hour, now.minute)
    sleeping = hm < SLEEP_END
    checks = []

    # 1. Is the bot process running?
    svc = _service()
    if not svc:
        checks.append({"label": "Bot running", "status": "unknown", "detail": "Can't check from here (preview mode)."})
    elif svc.get("ActiveState") == "active":
        detail = "Running"
        try:
            since = datetime.strptime(svc["ActiveEnterTimestamp"].rsplit(" ", 1)[0], "%a %Y-%m-%d %H:%M:%S")
            since = since.replace(tzinfo=timezone.utc).astimezone(IST)
            detail += f" since {_clock(since)}" + ("" if since.date() == now.date() else since.strftime(", %-d %b"))
        except Exception:
            pass
        status = "ok"
        try:
            used, cap = int(svc["MemoryCurrent"]) // 2**20, int(svc["MemoryMax"]) // 2**20
            detail += f" · memory {used} MB of {cap} MB"
            status = "warn" if used > cap * 0.8 else "ok"
        except Exception:
            pass
        checks.append({"label": "Bot running", "status": status, "detail": detail})
    elif sleeping:
        checks.append({"label": "Bot running", "status": "off", "detail": "Sleeping as scheduled (midnight–6:30 AM)."})
    else:
        checks.append({"label": "Bot running", "status": "bad",
                       "detail": "Stopped. The watchdog restarts it within 15 minutes and warns on Telegram."})

    # 2–3. Are news scans happening on time?
    runs = _read("region_last_run.json", {})
    weekend = wd >= 5
    india_every = 60 if weekend or hm >= (16, 0) else 15 if hm >= (9, 0) else 30
    checks.append(_scan_check("Indian news scan", runs.get("india", 0), india_every, now, sleeping))
    checks.append(_scan_check("Global news scan", runs.get("global", 0), 60 if weekend else 30, now, sleeping))

    # 4. NSE filings (results, dividends, announcements)
    nse = _read("nse_health.json", {})
    fails = int(nse.get("consecutive_failures", 0) or 0)
    last_ok = nse.get("last_ok", "")
    try:
        last_ok = _clock(datetime.fromisoformat(last_ok)) + ("" if last_ok[:10] == now.strftime("%Y-%m-%d")
                                                             else datetime.fromisoformat(last_ok).strftime(", %-d %b"))
    except Exception:
        pass
    if not nse:
        checks.append({"label": "NSE filings", "status": "unknown", "detail": "No NSE fetch recorded yet."})
    elif fails == 0:
        checks.append({"label": "NSE filings", "status": "ok", "detail": f"Working · last success {last_ok}"})
    else:
        err = str(nse.get("last_error", ""))[:80]
        checks.append({"label": "NSE filings", "status": "bad" if fails >= 3 else "warn",
                       "detail": f"{fails} failed tries in a row ({err}) · last success {last_ok}. "
                                 "Results and dividend filings may be delayed."})

    # 5. Alerts sent today
    todays = _load_alerts().get(now.strftime("%Y-%m-%d"), [])
    if todays:
        a = todays[-1]
        checks.append({"label": "Alerts today", "status": "ok",
                       "detail": f"{len(todays)} sent · latest at {_clock(datetime.strptime(a.get('ts', '00:00'), '%H:%M'))} ({a.get('stock', '')})"})
    else:
        checks.append({"label": "Alerts today", "status": "off", "detail": "None yet today."})

    # 6. Nightly data backup (backup_data.py, 00:05 IST)
    bk = _read("backup_status.json", {})
    if not bk:
        checks.append({"label": "Data backup", "status": "warn", "detail": "No backup recorded yet."})
    else:
        at = datetime.fromisoformat(bk["at"])
        when = _clock(at) + ("" if at.date() == now.date() else at.strftime(", %-d %b"))
        age_h = (now - at).total_seconds() / 3600
        if not bk.get("ok"):
            checks.append({"label": "Data backup", "status": "bad", "detail": f"Last backup failed ({when}): {bk.get('error', '')}"})
        elif age_h > 26:
            checks.append({"label": "Data backup", "status": "warn", "detail": f"Last backup {when} — more than a day old"})
        else:
            checks.append({"label": "Data backup", "status": "ok",
                           "detail": f"Last backup {when} · {bk.get('size_mb')} MB · {bk.get('kept')} night{'' if bk.get('kept') == 1 else 's'} kept on server"})

    # 7. Server room to breathe
    try:
        import shutil
        disk = shutil.disk_usage(ROOT)
        detail, status = f"Disk {disk.used / disk.total:.0%} full", "warn" if disk.used / disk.total > 0.9 else "ok"
        with open("/proc/meminfo") as f:
            mem = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in f)}
        avail = mem["MemAvailable"] // 1024
        detail = f"{avail} MB memory free · " + detail
        if avail < 150:
            status = "warn"
        checks.append({"label": "Server", "status": status, "detail": detail})
    except Exception:
        pass

    # Today's scheduled messages
    briefs = _read("briefing_last_run.json", {})
    today = now.strftime("%Y-%m-%d")
    sched = []
    for key, label, (h, m), days, grace in SCHEDULE:
        due = now.replace(hour=h, minute=m, second=0, microsecond=0)
        item = {"label": label, "time": _clock(due)}
        kind, name = key.split(":")
        done_at, failed = None, ""
        if kind == "brief":
            rec = briefs.get(name, {})
            if str(rec.get("at", ""))[:10] == today:
                if rec.get("ok"):
                    done_at = datetime.fromisoformat(rec["at"])
                else:
                    failed = rec.get("error", "") or "unknown error"
        else:
            p = os.path.join(HEATMAPS, f"{name}_{today}.png")
            if os.path.exists(p):
                t = datetime.fromtimestamp(os.path.getmtime(p), IST)
                if t >= due - timedelta(minutes=5):      # earlier files are manual "Generate now" copies
                    done_at = t
        if wd not in days:
            item.update(status="off", detail="Not scheduled today")
        elif done_at:
            item.update(status="ok", detail=f"Done at {_clock(done_at)}")
        elif failed:
            item.update(status="bad", detail=f"Failed: {str(failed)[:80]}")
        elif now < due + timedelta(minutes=grace):
            item.update(status="pending", detail="Due later today" if now < due else "Running now")
        else:
            item.update(status="bad", detail="Missed — not sent")
        sched.append(item)

    states = [c["status"] for c in checks] + [s["status"] for s in sched]
    overall = "bad" if "bad" in states else "warn" if "warn" in states else "ok"
    if sleeping and overall == "ok":
        overall = "off"
    problems = [c["label"] for c in checks + sched if c["status"] in ("bad", "warn")]

    wd_state = _read("watchdog_state.json", {})
    last_warn = ""
    if wd_state.get("notified_at"):
        last_warn = datetime.fromtimestamp(wd_state["notified_at"], IST).strftime("%-d %b, %-I:%M %p")

    return {"overall": overall, "problems": problems, "checks": checks, "schedule": sched,
            "watchdog_last_warning": last_warn, "checked_at": _clock(now)}


FIXED_COSTS = os.path.join(DATA, "fixed_costs.json")
_cost_cache = {"at": 0, "data": None}


def _fixed_costs() -> list:
    try:
        with open(FIXED_COSTS) as f:
            return json.load(f)
    except Exception:
        return []


def _save_fixed_costs(items) -> list:
    clean = []
    for it in (items or [])[:30]:
        name = str(it.get("name", "")).strip()[:60]
        try:
            inr = round(float(it.get("inr", 0)), 2)
        except (TypeError, ValueError):
            continue
        if name and 0 <= inr < 10_000_000:
            clean.append({"name": name, "inr": inr})
    tmp = FIXED_COSTS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(clean, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FIXED_COSTS)
    return clean


def _costs() -> dict:
    import time, calendar
    from app.fetchers.openai_cost import fetch_costs, USD_INR
    if not _cost_cache["data"] or time.time() - _cost_cache["at"] > 600:
        _cost_cache["data"] = fetch_costs(days=31)
        _cost_cache["at"] = time.time()
    c = _cost_cache["data"] or {}
    store = _load_alerts()
    now = datetime.now(IST)
    today, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")

    days = []
    for d in sorted(c.get("daily", []), key=lambda x: x["date"]):
        n = len(store.get(d["date"], []))
        days.append({**d, "inr": round(d["usd"] * USD_INR, 2), "alerts": n,
                     "per_alert": round(d["usd"] * USD_INR / n, 2) if n else None})

    mtd = [d for d in days if d["date"].startswith(month)]
    mtd_inr = sum(d["inr"] for d in mtd)
    full = [d for d in days if d["date"] != today][-14:]
    avg = sum(d["inr"] for d in full) / len(full) if full else 0
    dim = calendar.monthrange(now.year, now.month)[1]
    projected = mtd_inr + avg * (dim - now.day + (0 if any(d["date"] == today for d in mtd) else 1))
    alerts_mtd = sum(d["alerts"] for d in mtd)
    fixed = _fixed_costs()
    fixed_total = sum(i["inr"] for i in fixed)
    return {
        "live": c.get("live", False), "fetched_at": c.get("fetched_at", ""), "reason": c.get("reason", ""),
        "usd_inr": USD_INR, "days": days,
        "today_inr": next((d["inr"] for d in days if d["date"] == today), 0),
        "mtd_inr": round(mtd_inr, 2), "avg_inr": round(avg, 2), "projected_ai_inr": round(projected),
        "alerts_mtd": alerts_mtd, "per_alert_mtd": round(mtd_inr / alerts_mtd, 2) if alerts_mtd else None,
        "fixed": fixed, "fixed_total": round(fixed_total, 2),
        "projected_total_inr": round(projected + fixed_total),
        "month_label": now.strftime("%B %Y"),
    }


def _dividends() -> dict:
    def read(name):
        try:
            with open(os.path.join(DATA, name)) as f:
                return json.load(f)
        except Exception:
            return {}
    rows = []
    for key, v in read("sent_dividends.json").items():
        parts = key.split("|")
        subj = parts[1] if len(parts) > 2 else ""
        m = re.search(r"(\d+(?:\.\d+)?)", v.get("amount", "") or subj)
        rows.append({
            "symbol": v.get("symbol") or parts[0],
            "company": v.get("company", parts[0]),
            "type": v.get("type") or ("Interim" if "interim" in subj.lower() else "Final" if subj else ""),
            "amount": m.group(1) if m else "",
            "rec_date": v.get("rec_date") or (parts[2] if len(parts) > 2 else ""),
            "ex_date": v.get("ex_date", ""),
            "sent_at": v.get("sent_at", ""),
        })
    rows.sort(key=lambda r: r["sent_at"], reverse=True)
    pending = [{"symbol": p.get("symbol"), "company": p.get("company"), "type": p.get("type"),
                "amount": p.get("amount"), "first_seen": p.get("first_seen")}
               for p in read("pending_dividends.json").values()]
    return {"sent": rows, "pending": pending}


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
        caption = ""
        if img:
            up = sum(1 for s in priced if s["pct"] > 0.1)
            dn = sum(1 for s in priced if s["pct"] < -0.1)
            flat = len(priced) - up - dn
            now = datetime.now(IST)
            label = "Sambhavna Portfolio Heatmap" if region == "india" else "Global Portfolio Heatmap"
            flag = "\U0001f1ee\U0001f1f3" if region == "india" else "\U0001f30d"
            caption = (
                f"{flag} *{label}*\n\n"
                f"{now.strftime('%-d %b %Y')}\n\n"
                f"\U0001f7e2 {up} advancing\n\n"
                f"\U0001f534 {dn} declining\n\n"
                f"⚪ {flat} flat"
            )
    except Exception as e:
        state, msg, caption = "error", f"Failed: {type(e).__name__}: {e}", ""
    with _jobs_lock:
        _jobs[region] = {"state": state, "msg": msg, "caption": caption}


class Handler(BaseHTTPRequestHandler):
    server_version = "StockDash/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[dash] {self.address_string()} {fmt % args}\n")

    # ── helpers ──
    def _client_ip(self) -> str:
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1"):          # behind our own nginx: trust its header
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return peer

    def _locked(self, ip: str) -> bool:
        now = time.time()
        with _fails_lock:
            recent = [t for t in _fails.get(ip, []) if now - t < LOCK_WINDOW]
            _fails[ip] = recent
            return len(recent) >= LOCK_AFTER

    def _cors(self) -> dict:
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if origin and origin in ALLOWED_ORIGINS:
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Max-Age": "600"}
        return {}

    def _authed(self) -> bool:
        if not PASSWORD:
            return True
        ip = self._client_ip()
        if self._locked(ip):
            self._json({"error": "Too many wrong passwords. Try again in 10 minutes."}, 429)
            return False
        h = self.headers.get("Authorization", "")
        supplied = None
        if h.startswith("Bearer "):
            supplied = h[7:]
        elif h.startswith("Basic "):
            try:
                supplied = base64.b64decode(h[6:]).decode().partition(":")[2]
            except Exception:
                supplied = ""
        if supplied is not None:
            if hmac.compare_digest(supplied.encode(), PASSWORD.encode()):
                with _fails_lock:
                    _fails.pop(ip, None)
                return True
            with _fails_lock:
                _fails.setdefault(ip, []).append(time.time())
        if self.headers.get("Origin"):
            self._json({"error": "unauthorized"}, 401)      # app call: no browser pop-up
        else:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Stock Dashboard"')
            self.send_header("Content-Length", "0")
            self.end_headers()
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in self._cors().items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, code: int, body: bytes, ctype: str, extra: dict = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in self._cors().items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _body(self, limit: int = 10_000) -> dict:
        # JSON-only POSTs: a cross-site HTML form cannot send this content type.
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("JSON body required")
        n = min(int(self.headers.get("Content-Length", 0) or 0), limit)
        return json.loads(self.rfile.read(n) or b"{}")

    # ── MIS desk: own logins, own database (mis/) ──
    def _mis(self, method: str, path: str):
        from mis import api
        try:
            h = self.headers.get("Authorization", "")
            token = h[7:] if h.startswith("Bearer ") else ""
            big = path == "send" and api.signed_in(token)      # only the daily picture may be large, and only when signed in
            body = self._body(7_000_000 if big else 10_000) if method == "POST" else {}
            if not isinstance(body, dict):
                raise ValueError("JSON object required")
        except Exception as e:
            return self._json({"ok": False, "msg": str(e)}, 400)
        try:
            code, out = api.handle(method, path, body, token)
        except Exception as e:
            self.log_message("mis %s failed: %s", path, type(e).__name__)
            return self._json({"ok": False, "msg": "Something went wrong on the server. Nothing was saved."}, 500)
        if isinstance(out, bytes):
            return self._send(code, out, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              {"Cache-Control": "no-store"})
        watch = out.pop("watch", None) if isinstance(out, dict) else None
        if watch and wl.add_stock(watch["name"], "", watch["symbol"])[0]:
            threading.Thread(target=_restart_bot, daemon=True).start()
            out["msg"] += " Added to the news tracker too."
        return self._json(out, code)

    # ── routes ──
    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith("/api/mis/"):
            return self._mis("GET", url.path[len("/api/mis/"):])
        if url.path not in OPEN_PAGES and not self._authed():
            return
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        p = url.path

        if p in STATIC:
            with open(os.path.join(PUBLIC, STATIC[p]), "rb") as f:
                ctype = "text/html; charset=utf-8" if not p.endswith(".js") else "application/javascript; charset=utf-8"
                return self._send(200, f.read(), ctype,
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                   "script-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'"})
        if p == "/api/summary":
            return self._json(_summary())
        if p == "/api/results":
            try:
                from app.fetchers.results_calendar import fetch_results_calendar, build_tracker
                return self._json(build_tracker(wl.load_indian_watchlist(), _load_alerts(),
                                                fetch_results_calendar(force=qs.get("refresh") == "1")))
            except Exception as e:
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        if p == "/api/health":
            try:
                return self._json(_health())
            except Exception as e:
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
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
        if p == "/api/costs":
            try:
                return self._json(_costs())
            except Exception as e:
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        if p == "/api/dividends":
            return self._json(_dividends())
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
        path = urlparse(self.path).path
        if path.startswith("/api/mis/"):
            return self._mis("POST", path[len("/api/mis/"):])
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

        if p == "/api/costs/fixed":
            items = _save_fixed_costs(body.get("items"))
            return self._json({"ok": True, "msg": "Fixed costs saved.", "items": items})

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
    if ALLOWED_ORIGINS and not PASSWORD:
        sys.exit("Refusing to allow other sites without DASHBOARD_PASSWORD set.")
    if ALLOWED_ORIGINS and len(PASSWORD) < 16:
        sys.exit("DASHBOARD_PASSWORD must be at least 16 characters when the API is reachable from other sites.")
    print(f"Dashboard on http://{HOST}:{PORT}  (auth {'on' if PASSWORD else 'off'})", flush=True)
    from mis import auto_dividends, history
    auto_dividends.start()
    history.start()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
