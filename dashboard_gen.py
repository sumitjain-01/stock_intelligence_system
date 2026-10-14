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
        from app.store.watchlist import load_indian_watchlist
        wl = load_indian_watchlist()
        m = fetch_indian_movers(wl, threshold_pct=3.0)
        out["movers"] = sorted(m.values(), key=lambda x: abs(float(x["change"])), reverse=True)[:10]
    except Exception as e:
        print("movers failed:", e)
    return out


# ── render ────────────────────────────────────────────────────────────────
def esc(s):
    return html.escape(str(s))


def render(h, a, m, c, wl):
    now    = datetime.now(IST).strftime("%d %b %Y · %H:%M IST")
    ok     = h["active"]
    status = "LIVE" if ok else "STOPPED"

    # silence indicator
    sil = a.get("silent_min")
    if sil is None:
        sil_txt, sil_cls = "no data", "dim"
    elif sil < 45:
        sil_txt, sil_cls = f"{sil}m ago", "good"
    elif sil < 120:
        sil_txt, sil_cls = f"{sil}m ago", "warn"
    else:
        sil_txt, sil_cls = f"{sil//60}h ago", "bad"

    # ── alert volume bars ────────────────────────────────────────────────
    days   = a["by_day"]
    maxd   = max((d[1] for d in days), default=1) or 1
    bars   = ""
    for d, total, india in days:
        lbl   = d[5:]
        pct_t = min(total / maxd * 100, 100)
        pct_i = min(india / maxd * 100, 100)
        today_cls = " today" if d == datetime.now(IST).strftime("%Y-%m-%d") else ""
        bars += (
            f'<div class="bar-row{today_cls}">'
            f'<span class="bar-lbl">{lbl}</span>'
            f'<span class="bar-track">'
            f'<span class="bar-fill" style="width:{pct_t:.1f}%"></span>'
            f'<span class="bar-fill india" style="width:{pct_i:.1f}%"></span>'
            f'</span>'
            f'<span class="bar-val">{total}<small>/{india}in</small></span>'
            f'</div>'
        )

    # ── cost bars ────────────────────────────────────────────────────────
    cseries = c.get("series", [])
    cmax    = max((s[2] for s in cseries), default=1) or 1
    cost_bars = ""
    for s in cseries:
        lbl = s[0][5:]
        val = s[2]
        pct = min(val / cmax * 100, 100)
        over = val > c["target"]
        today_cls = " today" if s[0] == datetime.now(IST).strftime("%Y-%m-%d") else ""
        tgt_pct = min(c["target"] / cmax * 100, 100)
        cost_bars += (
            f'<div class="bar-row{today_cls}">'
            f'<span class="bar-lbl">{lbl}</span>'
            f'<span class="bar-track">'
            f'<span class="bar-fill {"over" if over else "cost"}" style="width:{pct:.1f}%"></span>'
            f'<span class="bar-tgt" style="left:{tgt_pct:.1f}%"></span>'
            f'</span>'
            f'<span class="bar-val">₹{val}</span>'
            f'</div>'
        )

    # ── market index rows ─────────────────────────────────────────────────
    def idx_rows(lst):
        if not lst:
            return '<div class="empty-row">feed unavailable</div>'
        out = ""
        for i in lst:
            chg   = float(i.get("change_pct", 0) or 0)
            arrow = "▲" if chg >= 0 else "▼"
            cls   = "up" if chg >= 0 else "dn"
            out += (
                f'<div class="idx-row">'
                f'<span class="idx-name">{esc(i["name"])}</span>'
                f'<span class="idx-price">{esc(i.get("price","—"))}</span>'
                f'<span class="idx-chg {cls}">{arrow} {abs(chg):.2f}%</span>'
                f'</div>'
            )
        return out

    # ── movers table ──────────────────────────────────────────────────────
    movers = ""
    for mv in (m.get("movers") or []):
        chg = float(mv.get("change", 0))
        cls = "up" if chg >= 0 else "dn"
        movers += (
            f'<div class="idx-row">'
            f'<span class="idx-name">{esc(mv.get("symbol",""))}</span>'
            f'<span class="idx-price">{esc(mv.get("price","—"))}</span>'
            f'<span class="idx-chg {cls}">{"▲" if chg>=0 else "▼"} {abs(chg):.1f}%</span>'
            f'</div>'
        )
    if not movers:
        movers = '<div class="empty-row">no movers above 3%</div>'

    # ── top stocks ────────────────────────────────────────────────────────
    top_rows = ""
    for stock, cnt in a["top"]:
        top_rows += (
            f'<div class="top-row">'
            f'<span class="top-name">{esc(stock)}</span>'
            f'<span class="top-cnt">{cnt}</span>'
            f'</div>'
        )
    if not top_rows:
        top_rows = '<div class="empty-row">no alerts yet</div>'

    # ── recent alerts feed ───────────────────────────────────────────────
    feed = ""
    for r in a["recent"]:
        region  = r.get("region", "IN")
        reg_cls = "tag-in" if region == "IN" else "tag-gl"
        reg_lbl = "IN" if region == "IN" else "GL"
        chg     = r.get("change_pct", "")
        try:
            chg_f = float(chg) if chg else None
        except (ValueError, TypeError):
            chg_f = None
        chg_bit = f'<span class="feed-chg {"up" if (chg_f or 0)>=0 else "dn"}">{chg}%</span>' if chg_f is not None else ""
        feed += (
            f'<div class="feed-item">'
            f'<div class="feed-meta">'
            f'<span class="feed-time">{esc(r.get("ts",""))}</span>'
            f'<span class="feed-tag {reg_cls}">{reg_lbl}</span>'
            f'<span class="feed-stock">{esc(r.get("stock",""))}</span>'
            f'{chg_bit}'
            f'</div>'
            f'<div class="feed-title">{esc(r.get("title",""))[:110]}</div>'
            f'</div>'
        )
    if not feed:
        feed = '<div class="empty-row">no alerts recorded yet</div>'

    # ── watchlist options ─────────────────────────────────────────────────
    opts = "".join(
        f'<option value="{esc(str(s.get("BSE Code","")))}">'
        f'{esc(s.get("name",""))} ({esc(str(s.get("BSE Code","")))})</option>'
        for s in sorted(wl, key=lambda x: x.get("name",""))
    )

    mem_pct = round(h["rss_mb"] / 6)

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="180">
<title>Portfolio Radar</title>
<style>
/* ── tokens ── */
:root {{
  --bg:    #080A0E;
  --s1:    #0F1218;
  --s2:    #141820;
  --s3:    #1A2028;
  --ln:    #1C242E;
  --ln2:   #232D38;
  --tx:    #DCE6F0;
  --t2:    #6E8094;
  --t3:    #3E5060;
  --ac:    #00E8B8;
  --up:    #36D68A;
  --dn:    #F0485A;
  --wn:    #F0A832;
  --mono:  ui-monospace,"SF Mono",Menlo,Consolas,monospace;
  --sans:  -apple-system,"Segoe UI",system-ui,sans-serif;
  --r:     6px;
}}
@media (prefers-color-scheme: light) {{
  :root:not([data-theme="dark"]) {{
    --bg:  #F0F2F5;
    --s1:  #FFFFFF;
    --s2:  #F6F8FA;
    --s3:  #EDF0F3;
    --ln:  #DDE3EA;
    --ln2: #D0D8E2;
    --tx:  #0D1520;
    --t2:  #4A5A6A;
    --t3:  #8A9AAA;
    --ac:  #007A62;
    --up:  #1A8050;
    --dn:  #C0283A;
    --wn:  #A06010;
  }}
}}
:root[data-theme="light"] {{
  --bg:  #F0F2F5; --s1:  #FFFFFF; --s2:  #F6F8FA; --s3:  #EDF0F3;
  --ln:  #DDE3EA; --ln2: #D0D8E2; --tx:  #0D1520;  --t2:  #4A5A6A;
  --t3:  #8A9AAA; --ac:  #007A62; --up:  #1A8050;  --dn:  #C0283A; --wn:  #A06010;
}}
/* ── reset ── */
*,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
body{{background:var(--bg);color:var(--tx);font-family:var(--sans);font-size:14px;
  line-height:1.6;-webkit-font-smoothing:antialiased}}
/* ── layout ── */
.wrap{{max-width:940px;margin:0 auto;padding:28px 18px 72px}}
/* ── header ── */
.hdr{{display:flex;align-items:center;gap:12px;padding-bottom:24px;
  border-bottom:1px solid var(--ln)}}
.hdr-logo{{font-family:var(--mono);font-size:13px;font-weight:700;
  letter-spacing:.12em;color:var(--tx);text-transform:uppercase}}
.hdr-dot{{width:7px;height:7px;border-radius:50%;background:var(--ac);
  box-shadow:0 0 8px var(--ac);flex-shrink:0}}
.hdr-dot.off{{background:var(--dn);box-shadow:0 0 8px var(--dn)}}
.hdr-status{{font-family:var(--mono);font-size:11px;font-weight:700;
  letter-spacing:.14em;color:{'var(--ac)' if ok else 'var(--dn)'}}}
.hdr-ts{{font-family:var(--mono);font-size:11px;color:var(--t3);margin-left:auto}}
/* ── section label ── */
.sec{{font-family:var(--mono);font-size:10px;font-weight:700;letter-spacing:.18em;
  text-transform:uppercase;color:var(--t3);margin:36px 0 14px}}
/* ── stat strip ── */
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:1px;
  background:var(--ln)}}
.stat{{background:var(--s1);padding:16px 18px 14px}}
.stat-lbl{{font-family:var(--mono);font-size:9.5px;letter-spacing:.14em;
  text-transform:uppercase;color:var(--t3);font-weight:700}}
.stat-val{{font-family:var(--mono);font-size:22px;font-weight:600;
  margin-top:6px;font-variant-numeric:tabular-nums;line-height:1}}
.stat-sub{{font-family:var(--mono);font-size:10.5px;color:var(--t2);margin-top:5px}}
.good{{color:var(--up)}}.bad{{color:var(--dn)}}.warn{{color:var(--wn)}}
.dim{{color:var(--t3)}}
/* ── two-col grid ── */
.grid-2{{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:var(--ln)}}
.grid-3{{display:grid;grid-template-columns:repeat(3,1fr);gap:1px;background:var(--ln)}}
@media(max-width:640px){{.grid-2,.grid-3{{grid-template-columns:1fr}}}}
/* ── panel (borderless, background-distinguished) ── */
.panel{{background:var(--s1);padding:20px 18px}}
.panel-title{{font-family:var(--mono);font-size:10px;font-weight:700;
  letter-spacing:.14em;text-transform:uppercase;color:var(--t3);margin-bottom:14px}}
/* ── index / mover rows ── */
.idx-row{{display:flex;align-items:baseline;gap:8px;padding:7px 0;
  border-bottom:1px solid var(--s2)}}
.idx-row:last-child{{border:none}}
.idx-name{{font-size:13px;color:var(--t2);flex:1;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}}
.idx-price{{font-family:var(--mono);font-size:13px;font-variant-numeric:tabular-nums}}
.idx-chg{{font-family:var(--mono);font-size:12px;min-width:72px;text-align:right;
  font-variant-numeric:tabular-nums}}
.up{{color:var(--up)}}.dn{{color:var(--dn)}}
/* ── bar chart ── */
.bar-row{{display:flex;align-items:center;gap:10px;padding:5px 0}}
.bar-row.today .bar-lbl{{color:var(--ac)}}
.bar-row.today .bar-val{{color:var(--tx)}}
.bar-lbl{{font-family:var(--mono);font-size:10.5px;color:var(--t3);width:36px;flex-shrink:0}}
.bar-track{{flex:1;height:12px;background:var(--s3);border-radius:2px;
  position:relative;overflow:visible}}
.bar-fill{{position:absolute;inset:0 auto 0 0;border-radius:2px;
  background:var(--ac);opacity:.55}}
.bar-fill.india{{opacity:.9}}
.bar-fill.cost{{background:var(--ac);opacity:.6}}
.bar-fill.over{{background:var(--dn);opacity:.7}}
.bar-tgt{{position:absolute;top:-3px;bottom:-3px;width:1.5px;
  background:var(--wn);opacity:.8}}
.bar-val{{font-family:var(--mono);font-size:10.5px;color:var(--t2);
  width:76px;text-align:right;font-variant-numeric:tabular-nums;flex-shrink:0}}
.bar-val small{{color:var(--t3)}}
/* ── cost kpis ── */
.kpi-row{{display:flex;gap:0;background:var(--ln);margin-bottom:1px}}
.kpi-item{{flex:1;background:var(--s1);padding:16px 18px}}
.kpi-lbl{{font-family:var(--mono);font-size:9.5px;letter-spacing:.12em;
  text-transform:uppercase;color:var(--t3);font-weight:700}}
.kpi-val{{font-family:var(--mono);font-size:24px;font-weight:600;
  margin-top:5px;font-variant-numeric:tabular-nums;line-height:1}}
/* ── top stocks ── */
.top-row{{display:flex;align-items:baseline;gap:8px;padding:7px 0;
  border-bottom:1px solid var(--s2)}}
.top-row:last-child{{border:none}}
.top-name{{font-size:13px;color:var(--t2);flex:1;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}}
.top-cnt{{font-family:var(--mono);font-size:13px;font-variant-numeric:tabular-nums;color:var(--tx)}}
/* ── alert feed ── */
.feed-item{{padding:10px 0;border-bottom:1px solid var(--s2)}}
.feed-item:last-child{{border:none}}
.feed-meta{{display:flex;align-items:center;gap:8px;margin-bottom:4px}}
.feed-time{{font-family:var(--mono);font-size:10.5px;color:var(--t3)}}
.feed-tag{{font-family:var(--mono);font-size:9px;font-weight:700;letter-spacing:.1em;
  padding:2px 6px;border-radius:2px}}
.tag-in{{background:rgba(240,168,50,.12);color:var(--wn)}}
.tag-gl{{background:rgba(0,232,184,.1);color:var(--ac)}}
.feed-stock{{font-size:12px;font-weight:600;color:var(--tx)}}
.feed-chg{{font-family:var(--mono);font-size:11px;font-variant-numeric:tabular-nums}}
.feed-title{{font-size:12.5px;color:var(--t2);line-height:1.45}}
/* ── memory bar ── */
.mem-bar{{height:4px;background:var(--s3);border-radius:2px;margin-top:8px;overflow:hidden}}
.mem-fill{{height:100%;border-radius:2px;background:var(--ac);
  width:{mem_pct}%;{'background:var(--wn)' if mem_pct>70 else ''}}}
/* ── watchlist form ── */
.form-row{{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}}
input,select{{background:var(--s2);border:1px solid var(--ln2);color:var(--tx);
  border-radius:var(--r);padding:8px 11px;font-size:13px;font-family:inherit;
  min-width:0;transition:border-color .15s}}
input:focus,select:focus{{outline:none;border-color:var(--ac)}}
input.grow{{flex:1;min-width:140px}}
input.w-bse{{width:110px}}
input.w-sym{{width:120px}}
button{{background:var(--ac);color:#001a14;border:0;border-radius:var(--r);
  padding:8px 18px;font-size:12.5px;font-weight:700;cursor:pointer;
  font-family:inherit;letter-spacing:.02em;transition:opacity .15s}}
button:hover{{opacity:.82}}
button.rm{{background:var(--s2);color:var(--dn);border:1px solid var(--dn)}}
select{{flex:1;min-width:200px}}
.hint{{font-size:11.5px;color:var(--t3);margin-top:10px;line-height:1.6}}
/* ── footer ── */
.footer{{margin-top:48px;padding-top:18px;border-top:1px solid var(--ln);
  font-family:var(--mono);font-size:10.5px;color:var(--t3);
  display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px}}
/* ── misc ── */
.empty-row{{font-family:var(--mono);font-size:12px;color:var(--t3);padding:10px 0}}
.note{{font-family:var(--mono);font-size:10.5px;color:var(--t3);
  margin-top:12px;padding-top:12px;border-top:1px solid var(--ln);
  line-height:1.6}}
</style>
</head>
<body><div class="wrap">

<!-- header -->
<div class="hdr">
  <div class="hdr-dot {'on' if ok else 'off'}"></div>
  <span class="hdr-logo">Portfolio Radar</span>
  <span class="hdr-status">{status}</span>
  <span class="hdr-ts">{now} · auto-refreshes 3 min</span>
</div>

<!-- stat strip -->
<div class="sec">System</div>
<div class="stats">
  <div class="stat">
    <div class="stat-lbl">Alerts today</div>
    <div class="stat-val">{a['today']}</div>
    <div class="stat-sub">{a['today_in']} India · {a['today']-a['today_in']} Global</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Daily cost</div>
    <div class="stat-val {'bad' if c['over'] else ''}">₹{c['avg']}</div>
    <div class="stat-sub">₹{c['today']} today · ₹{c['month_projection']:,}/mo rate</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Memory</div>
    <div class="stat-val {'warn' if h['rss_mb']>400 else ''}">{h['rss_mb']}</div>
    <div class="stat-sub">MB · {mem_pct}% of 600 MB cap
      <div class="mem-bar"><div class="mem-fill"></div></div>
    </div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Last alert</div>
    <div class="stat-val {sil_cls}">{sil_txt}</div>
    <div class="stat-sub">watchdog {'active' if h['watchdog'] else '⚠ OFF'}</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Uptime</div>
    <div class="stat-val">{esc(h['uptime'] or '—')}</div>
    <div class="stat-sub">since last restart</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">OOM crashes</div>
    <div class="stat-val {'bad' if h['oom_7d']!='0' else 'good'}">{esc(h['oom_7d'])}</div>
    <div class="stat-sub">last 7 days</div>
  </div>
</div>

<!-- market now -->
<div class="sec">Market now</div>
<div class="grid-3">
  <div class="panel">
    <div class="panel-title">India</div>
    {idx_rows(m.get('indices'))}
  </div>
  <div class="panel">
    <div class="panel-title">Global</div>
    {idx_rows(m.get('global_idx'))}
  </div>
  <div class="panel">
    <div class="panel-title">Your movers · 3%+</div>
    {movers}
  </div>
</div>

<!-- activity + cost -->
<div class="sec">Activity</div>
<div class="grid-2">
  <div class="panel">
    <div class="panel-title">Alert volume · 7 days</div>
    {bars}
    <div class="note">Bright = total · dim = India share</div>
  </div>
  <div class="panel">
    <div class="panel-title">AI spend {'· billed' if c.get('live') else '· estimated'}</div>
    {cost_bars}
    <div class="note">{esc(c.get('note',''))}</div>
  </div>
</div>

<!-- detail -->
<div class="sec">Detail</div>
<div class="grid-2">
  <div class="panel">
    <div class="panel-title">Most active · 7 days</div>
    {top_rows}
  </div>
  <div class="panel">
    <div class="panel-title">Recent alerts</div>
    {feed}
  </div>
</div>

<!-- watchlist management -->
<div class="sec">Indian watchlist · {len(wl)} stocks</div>
<div class="panel">
  <div class="panel-title">Add stock</div>
  <form method="post" action="/edit" class="form-row">
    <input type="hidden" name="action" value="add">
    <input class="grow" type="text" name="name" placeholder="Company name" required>
    <input class="w-bse" type="text" name="bse_code" placeholder="BSE code" pattern="[0-9]+" required>
    <input class="w-sym" type="text" name="symbol" placeholder="NSE symbol">
    <button type="submit">Add</button>
  </form>
</div>
<div class="panel" style="margin-top:1px">
  <div class="panel-title">Remove stock</div>
  <form method="post" action="/edit" class="form-row"
        onsubmit="return confirm('Stop tracking this stock?')">
    <input type="hidden" name="action" value="remove">
    <select name="bse_code" required>
      <option value="">Select a stock to remove…</option>
      {opts}
    </select>
    <button class="rm" type="submit">Remove</button>
  </form>
  <div class="hint">Changes take effect within ~30 seconds. Stored outside the CSV so deploys can't overwrite them.</div>
</div>

<div class="footer">
  <span>Regenerated server-side every 15 min · prices from Yahoo Finance</span>
  <span>Host {esc(h['mem_avail'])} MB free of {esc(h['mem_total'])} MB</span>
</div>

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
