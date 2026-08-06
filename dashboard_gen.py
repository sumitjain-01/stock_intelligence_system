"""
dashboard_gen.py
----------------
Regenerates the self-hosted bot dashboard. Run by a systemd timer every 15
minutes; nginx serves the resulting static file.

Static output on purpose: the box has 1 GB of RAM and a history of OOM kills,
so there is no long-running app process here. Everything expensive happens in
this short-lived run, and nginx only ever hands out a finished file.

Writes atomically (tmp + rename) so a browser never sees a half-written page.
"""

import os
import sys
import json
import html
import subprocess
from datetime import datetime, timedelta, timezone
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))

OUT = "/var/www/botdash/index.html"
IST = timezone(timedelta(hours=5, minutes=30))


def sh(cmd, timeout=25):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True,
                              text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def jload(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


# ── health ────────────────────────────────────────────────────────────────
def health():
    h = {}
    h["active"] = sh("systemctl is-active stockbot") == "active"
    pid = sh("systemctl show stockbot -p MainPID --value")
    rss = sh(f"ps -o rss= -p {pid}") if pid and pid != "0" else ""
    h["rss_mb"] = round(int(rss) / 1024) if rss.strip().isdigit() else 0
    since = sh("systemctl show stockbot -p ActiveEnterTimestamp --value")
    h["since"] = since
    up = ""
    try:
        t = datetime.strptime(since.replace(" UTC", ""), "%a %Y-%m-%d %H:%M:%S")
        mins = int((datetime.utcnow() - t).total_seconds() // 60)
        up = f"{mins//1440}d {(mins%1440)//60}h {mins%60}m" if mins >= 1440 else \
             (f"{mins//60}h {mins%60}m" if mins >= 60 else f"{mins}m")
    except Exception:
        pass
    h["uptime"] = up
    mem = sh("free -m | awk '/^Mem:/ {print $2\",\"$3\",\"$7}'").split(",")
    h["mem_total"], h["mem_used"], h["mem_avail"] = (mem + ["0", "0", "0"])[:3]
    h["watchdog"] = sh("systemctl is-active stockbot-watchdog.timer") == "active"
    j = sh("sudo journalctl --since '-7 days' --no-pager | grep -c 'Out of memory: Killed process'")
    h["oom_7d"] = j if j.isdigit() else "0"
    return h


# ── activity ──────────────────────────────────────────────────────────────
COST_PER_CALL = 0.39      # ₹, measured from July: ₹1,776 over 4,565 calls
SEND_RATIO    = 0.643     # alerts sent / API calls, measured 6,384 / 9,931
DAILY_TARGET  = 60        # ₹/day line Sumit set on 6 Aug 2026


def cost(a):
    """
    Billed spend from OpenAI's costs API when the admin key is present.
    Falls back to estimating from alert volume, which ran ~33% low against
    real billing — so the page states plainly which one it is showing.
    """
    try:
        from app.fetchers.openai_cost import fetch_costs
        c = fetch_costs(days=14)
    except Exception as e:
        print("cost fetch failed:", e)
        c = {"daily": [], "live": False, "reason": type(e).__name__}

    if c.get("daily"):
        series = [(d["date"], None, d["inr"]) for d in c["daily"]][-9:]
        full = series[:-1] or series                   # today is still partial
        avg = sum(s[2] for s in full) / len(full) if full else 0
        return {
            "series": series,
            "today": round(c.get("today_usd", 0) * 96),
            "mtd": round(c.get("mtd_usd", 0) * 96),
            "avg": round(avg),
            "month_projection": round(avg * 30),
            "over": avg > DAILY_TARGET,
            "target": DAILY_TARGET,
            "live": c.get("live", False),
            "note": ("Billed figures from OpenAI, refreshed "
                     + c.get("fetched_at", "recently")) if c.get("live")
                    else f"Last known billed figures (refresh failed: {c.get('reason','?')})",
        }

    # fallback — no admin key or API unreachable
    def rupees(alerts):
        return alerts / SEND_RATIO * COST_PER_CALL
    series = [(d, n, round(rupees(n))) for d, n, _ in a["by_day"]]
    full = series[:-1] or series
    avg = sum(s[2] for s in full) / len(full) if full else 0
    return {
        "series": series, "today": round(rupees(a["today"])), "mtd": None,
        "avg": round(avg), "month_projection": round(avg * 30),
        "over": avg > DAILY_TARGET, "target": DAILY_TARGET, "live": False,
        "note": f"Estimated from alert volume at ₹{COST_PER_CALL}/call — not billed figures. "
                f"This estimate has run about a third low against real billing.",
    }


def activity():
    store = jload("data/sent_alerts.json", {})
    today = datetime.now(IST).strftime("%Y-%m-%d")
    days = sorted(store.keys())[-7:]
    rows = [r for d in days for r in store.get(d, [])]
    a = {
        "today": len(store.get(today, [])),
        "today_in": sum(1 for r in store.get(today, []) if r.get("region") == "IN"),
        "by_day": [(d, len(store.get(d, [])),
                    sum(1 for r in store.get(d, []) if r.get("region") == "IN"))
                   for d in days],
        "top": Counter(r.get("stock", "?") for r in rows).most_common(8),
        "recent": [r for d in reversed(days) for r in reversed(store.get(d, []))][:10],
    }
    last = jload("data/last_alert_time.json", {}).get("ts", 0)
    a["silent_min"] = int((datetime.now().timestamp() - last) / 60) if last else None
    return a


# ── live market ───────────────────────────────────────────────────────────
def market():
    out = {"indices": [], "movers": []}
    try:
        from app.fetchers.indices import fetch_indices, GLOBAL_INDICES
        out["indices"] = fetch_indices()
        out["global_idx"] = fetch_indices(symbols=GLOBAL_INDICES)
    except Exception as e:
        print("indices failed:", e)
    try:
        import pandas as pd
        from app.fetchers.global_movers import fetch_indian_movers
        wl = pd.read_csv("indian_watchlist.csv").to_dict("records")
        m = fetch_indian_movers(wl, threshold_pct=3.0)
        out["movers"] = sorted(m.values(), key=lambda x: abs(float(x["change"])), reverse=True)[:10]
    except Exception as e:
        print("movers failed:", e)
    return out


# ── render ────────────────────────────────────────────────────────────────
def esc(s):
    return html.escape(str(s))


def render(h, a, m, c, wl):
    now = datetime.now(IST).strftime("%d %b %Y · %H:%M IST")
    ok = h["active"]

    # cost chart — bars against the target line
    cmax = max([s[2] for s in c["series"]] + [c["target"]]) * 1.15 or 1
    cost_bars = "".join(
        f'<div class="cb"><span class="cl">{s[0][5:]}</span>'
        f'<span class="ct"><i style="width:{min(s[2]/cmax*100,100)}%;'
        f'background:{"var(--dn)" if s[2] > c["target"] else "var(--ac)"}"></i>'
        f'<u style="left:{c["target"]/cmax*100}%"></u></span>'
        f'<span class="cv">₹{s[2]}</span></div>'
        for s in c["series"])

    opts = "".join(
        f'<option value="{esc(r.get("BSE Code",""))}">{esc(r.get("name",""))[:44]}</option>'
        for r in sorted(wl, key=lambda x: str(x.get("name", ""))))

    def idx_rows(lst):
        if not lst:
            return '<div class="empty">price feed unavailable</div>'
        return "".join(
            f'<div class="ix"><span class="nm">{esc(i["name"])}</span>'
            f'<span class="px">{i["price"]:,.2f}</span>'
            f'<span class="ch {"up" if i["change"]>=0 else "dn"}">{esc(i["change_pct"])}%</span></div>'
            for i in lst)

    movers = "".join(
        f'<tr><td>{esc(v["name"])[:34]}</td><td class="n">{esc(v["price"])}</td>'
        f'<td class="n {"up" if float(v["change"])>=0 else "dn"}">{esc(v["change_pct"])}%</td></tr>'
        for v in m["movers"]) or '<tr><td colspan="3" class="empty">no stock moved 3%+ today</td></tr>'

    maxd = max([d[1] for d in a["by_day"]] or [1])
    bars = "".join(
        f'<div class="dbar"><span class="dl">{d[0][5:]}</span>'
        f'<span class="dt"><i style="width:{max(d[1]/maxd*100,1)}%"></i>'
        f'<b style="width:{max(d[2]/maxd*100,0.5)}%"></b></span>'
        f'<span class="dn">{d[1]}<small> / {d[2]} IN</small></span></div>'
        for d in a["by_day"])

    top = "".join(f'<tr><td>{esc(s)[:32]}</td><td class="n">{c}</td></tr>' for s, c in a["top"])

    recent = "".join(
        f'<div class="rc"><span class="rt">{esc(r.get("ts",""))}</span>'
        f'<span class="rs">{esc(r.get("stock",""))[:30]}</span>'
        f'<span class="rg {"in" if r.get("region")=="IN" else "gl"}">{"IN" if r.get("region")=="IN" else "GL"}</span>'
        f'<div class="rh">{esc(r.get("title",""))[:100]}</div></div>'
        for r in a["recent"]) or '<div class="empty">no alerts recorded yet</div>'

    silent = a["silent_min"]
    sil_cls = "bad" if (silent is not None and silent > 75) else "good"
    sil_txt = f"{silent} min ago" if silent is not None else "unknown"

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="180">
<title>Portfolio Radar — Live</title>
<style>
:root{{--bg:#0D1117;--sf:#151B23;--sf2:#1C242E;--ln:#28323E;--tx:#E6EDF3;--t2:#A9B8C6;--t3:#7A8B9B;
--ac:#4EC9D9;--up:#4CAF7D;--dn:#E05C5C;--wn:#E0A458;
--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace;--sans:ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;}}
@media(prefers-color-scheme:light){{:root{{--bg:#F6F7F9;--sf:#FFF;--sf2:#EFF2F5;--ln:#DCE1E7;
--tx:#111820;--t2:#41505F;--t3:#6B7C8D;--ac:#0E7C8C;--up:#2E8B5B;--dn:#C0392F;--wn:#B7761F;}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--tx);font-family:var(--sans);font-size:15px;line-height:1.5}}
.w{{max-width:1000px;margin:0 auto;padding:18px 14px 50px}}
.hd{{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 14px;padding-bottom:12px;border-bottom:1px solid var(--ln)}}
h1{{margin:0;font-size:19px;font-weight:650;letter-spacing:-.02em}}
.st{{font-family:var(--mono);font-size:11px;color:var(--t3);margin-left:auto}}
.badge{{font-family:var(--mono);font-size:11px;font-weight:600;padding:3px 9px;border-radius:3px;
background:{'rgba(76,175,125,.15)' if ok else 'rgba(224,92,92,.15)'};color:{'var(--up)' if ok else 'var(--dn)'}}}
.strip{{display:grid;grid-template-columns:repeat(auto-fit,minmax(132px,1fr));gap:1px;background:var(--ln);
border:1px solid var(--ln);border-radius:5px;overflow:hidden;margin-top:16px}}
.c{{background:var(--sf);padding:11px 13px}}
.c .k{{font-size:10px;text-transform:uppercase;letter-spacing:.08em;color:var(--t3);font-weight:600}}
.c .v{{font-family:var(--mono);font-size:18px;font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums}}
.c .s{{font-size:11px;color:var(--t3)}}
.good{{color:var(--up)}}.bad{{color:var(--dn)}}.warn{{color:var(--wn)}}
h2{{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:var(--t2);margin:26px 0 10px;font-weight:700}}
.g{{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(290px,1fr))}}
.card{{background:var(--sf);border:1px solid var(--ln);border-radius:5px;padding:14px}}
.card h3{{margin:0 0 9px;font-size:12.5px;font-weight:650}}
.ix{{display:flex;align-items:baseline;gap:8px;padding:5px 0;border-bottom:1px solid var(--sf2)}}
.ix:last-child{{border:none}}
.ix .nm{{font-size:13px;color:var(--t2);flex:1}}
.ix .px{{font-family:var(--mono);font-size:13.5px;font-variant-numeric:tabular-nums}}
.ix .ch{{font-family:var(--mono);font-size:12px;min-width:62px;text-align:right}}
.up{{color:var(--up)}}.dn{{color:var(--dn)}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
td{{padding:6px 0;border-bottom:1px solid var(--sf2);color:var(--t2)}}
tr:last-child td{{border:none}}
td.n{{font-family:var(--mono);text-align:right;font-variant-numeric:tabular-nums;color:var(--tx)}}
.dbar{{display:flex;align-items:center;gap:9px;margin:6px 0}}
.dl{{font-family:var(--mono);font-size:11px;color:var(--t3);width:38px}}
.dt{{flex:1;height:15px;background:var(--sf2);border-radius:3px;position:relative;overflow:hidden}}
.dt i{{position:absolute;inset:0 auto 0 0;background:var(--ac);opacity:.75;border-radius:3px}}
.dt b{{position:absolute;inset:0 auto 0 0;background:var(--wn);border-radius:3px}}
.dn small{{color:var(--t3);font-weight:400}}
.dbar .dn{{font-family:var(--mono);font-size:11.5px;width:82px;text-align:right;color:var(--tx)}}
.rc{{padding:8px 0;border-bottom:1px solid var(--sf2)}}
.rc:last-child{{border:none}}
.rt{{font-family:var(--mono);font-size:11px;color:var(--t3);margin-right:7px}}
.rs{{font-size:12.5px;font-weight:600}}
.rg{{font-family:var(--mono);font-size:9.5px;padding:1px 5px;border-radius:2px;margin-left:6px}}
.rg.in{{background:rgba(224,164,88,.16);color:var(--wn)}}
.rg.gl{{background:rgba(78,201,217,.14);color:var(--ac)}}
.rh{{font-size:12px;color:var(--t2);margin-top:2px;line-height:1.45}}
.empty{{color:var(--t3);font-size:12.5px;padding:8px 0}}
.ft{{margin-top:26px;padding-top:12px;border-top:1px solid var(--ln);font-size:11.5px;color:var(--t3)}}
.cb{{display:flex;align-items:center;gap:9px;margin:5px 0}}
.cl{{font-family:var(--mono);font-size:11px;color:var(--t3);width:38px}}
.ct{{flex:1;height:15px;background:var(--sf2);border-radius:3px;position:relative;overflow:hidden}}
.ct i{{position:absolute;inset:0 auto 0 0;border-radius:3px}}
.ct u{{position:absolute;top:0;bottom:0;width:2px;background:var(--wn);opacity:.85}}
.cv{{font-family:var(--mono);font-size:11.5px;width:46px;text-align:right;font-variant-numeric:tabular-nums}}
.kpi{{display:flex;gap:18px;flex-wrap:wrap;margin-bottom:10px}}
.kpi div{{flex:1;min-width:96px}}
.kpi .k{{font-size:10px;text-transform:uppercase;letter-spacing:.07em;color:var(--t3);font-weight:600}}
.kpi .v{{font-family:var(--mono);font-size:21px;font-weight:600;margin-top:2px}}
form{{display:flex;flex-wrap:wrap;gap:7px;margin-top:9px}}
input,select{{background:var(--sf2);border:1px solid var(--ln);color:var(--tx);
border-radius:4px;padding:7px 9px;font-size:13px;font-family:inherit;min-width:0}}
input:focus,select:focus{{outline:2px solid var(--ac);outline-offset:-1px}}
input.f{{flex:1;min-width:120px}}
button{{background:var(--ac);color:#06222a;border:0;border-radius:4px;padding:7px 15px;
font-size:12.5px;font-weight:650;cursor:pointer;font-family:inherit}}
button:hover{{opacity:.88}}
button.rm{{background:var(--dn);color:#fff}}
select{{flex:1;min-width:150px}}
.hint{{font-size:11.5px;color:var(--t3);margin-top:7px;line-height:1.55}}
</style></head><body><div class="w">

<div class="hd">
  <h1>Portfolio Radar</h1>
  <span class="badge">{'RUNNING' if ok else 'STOPPED'}</span>
  <span class="st">updated {now} · refreshes every 3 min</span>
</div>

<div class="strip">
  <div class="c"><div class="k">Uptime</div><div class="v">{esc(h['uptime'] or '—')}</div><div class="s">since last restart</div></div>
  <div class="c"><div class="k">Memory</div><div class="v">{h['rss_mb']}<span style="font-size:12px;color:var(--t3)"> / 600 MB</span></div><div class="s">{round(h['rss_mb']/6)}% of cap</div></div>
  <div class="c"><div class="k">Host free</div><div class="v">{esc(h['mem_avail'])}<span style="font-size:12px;color:var(--t3)"> MB</span></div><div class="s">of {esc(h['mem_total'])} MB</div></div>
  <div class="c"><div class="k">Last activity</div><div class="v {sil_cls}">{esc(sil_txt)}</div><div class="s">watchdog {'on' if h['watchdog'] else 'OFF'}</div></div>
  <div class="c"><div class="k">Alerts today</div><div class="v">{a['today']}</div><div class="s">{a['today_in']} India</div></div>
  <div class="c"><div class="k">Crashes 7d</div><div class="v {'bad' if h['oom_7d']!='0' else 'good'}">{esc(h['oom_7d'])}</div><div class="s">out-of-memory</div></div>
</div>

<h2>Market now</h2>
<div class="g">
  <div class="card"><h3>India</h3>{idx_rows(m.get('indices'))}</div>
  <div class="card"><h3>Global</h3>{idx_rows(m.get('global_idx'))}</div>
  <div class="card"><h3>Your movers · 3%+</h3><table>{movers}</table></div>
</div>

<h2>Alert volume · last 7 days</h2>
<div class="card">{bars}
  <div class="s" style="margin-top:9px;font-size:11.5px;color:var(--t3)">
    Cyan is total, amber is the India share.</div>
</div>

<h2>AI spend {'· billed' if c.get('live') else '· estimated'}</h2>
<div class="card">
  <div class="kpi">
    <div><div class="k">Today so far</div><div class="v">₹{c['today']}</div></div>
    <div><div class="k">Daily average</div><div class="v {'bad' if c['over'] else 'good'}">₹{c['avg']}</div></div>
    <div><div class="k">Your limit</div><div class="v" style="color:var(--wn)">₹{c['target']}</div></div>
    {f'<div><div class="k">This month</div><div class="v">₹{c["mtd"]:,}</div></div>' if c.get('mtd') is not None else ''}
    <div><div class="k">At this rate</div><div class="v">₹{c['month_projection']:,}<small style="font-size:11px;color:var(--t3)">/mo</small></div></div>
  </div>
  {cost_bars}
  <div class="hint">Amber line is your ₹{c['target']}/day limit; bars turn red above it.
  {esc(c.get('note',''))}</div>
</div>

<h2>Detail</h2>
<div class="g">
  <div class="card"><h3>Most active stocks</h3><table>{top}</table></div>
  <div class="card"><h3>Latest alerts</h3>{recent}</div>
</div>

<h2>Manage Indian watchlist</h2>
<div class="card">
  <h3>Tracking {len(wl)} Indian stocks</h3>
  <form method="post" action="/edit">
    <input type="hidden" name="action" value="add">
    <input class="f" type="text" name="name" placeholder="Company name" required>
    <input type="text" name="bse_code" placeholder="BSE code" pattern="[0-9]+" required style="width:110px">
    <input type="text" name="symbol" placeholder="NSE symbol" style="width:120px">
    <button type="submit">Add stock</button>
  </form>
  <form method="post" action="/edit" onsubmit="return confirm('Stop tracking this stock?')">
    <input type="hidden" name="action" value="remove">
    <select name="bse_code" required><option value="">Select a stock to remove…</option>{opts}</select>
    <button class="rm" type="submit">Remove</button>
  </form>
  <div class="hint">Changes save immediately and the bot restarts to pick them up (~30 seconds).
  They're stored separately from the CSV so a code deploy can't overwrite them.</div>
</div>

<div class="ft">Generated on the server every 15 minutes; this page reloads itself every 3 minutes.
Prices from Yahoo Finance at generation time.</div>
</div></body></html>"""


def main():
    from app.store.watchlist import load_indian_watchlist
    h, a, m = health(), activity(), market()
    page = render(h, a, m, cost(a), load_indian_watchlist())
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        f.write(page)
    os.replace(tmp, OUT)          # atomic — no half-written page is ever served
    print(f"dashboard written: {len(page)} bytes, {a['today']} alerts today")


if __name__ == "__main__":
    main()
