#!/usr/bin/python3
"""
watchlist_edit.py
-----------------
CGI endpoint behind the dashboard's add/remove form.

Runs under fcgiwrap, which spawns it per request and exits — deliberately, so
nothing extra sits resident on a 1 GB box that already OOMs. nginx puts it
behind the same basic auth as the dashboard, so there is no separate login.

Writes go to the gitignored overrides file (app/store/watchlist.py explains
why not the CSV). The bot reads its watchlist at import time, so a change only
takes effect after a restart — which this triggers.
"""

import os
import sys
import cgi
import html
import subprocess

PROJECT = "/home/ubuntu/stock_intelligence_system"
os.chdir(PROJECT)
sys.path.insert(0, PROJECT)

from app.store.watchlist import add_stock, remove_stock, load_indian_watchlist


def reply(ok, msg, detail=""):
    colour = "#2E8B5B" if ok else "#C0392F"
    icon = "✓" if ok else "✕"
    print("Content-Type: text/html; charset=utf-8\n")
    print(f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="4; url=/">
<title>Watchlist updated</title>
<style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0D1117;color:#E6EDF3;font-family:ui-sans-serif,-apple-system,"Segoe UI",sans-serif}}
@media(prefers-color-scheme:light){{body{{background:#F6F7F9;color:#111820}}}}
.b{{max-width:430px;padding:26px 28px;text-align:center}}
.i{{font-size:34px;color:{colour}}}
h1{{font-size:17px;margin:10px 0 6px}}
p{{font-size:13.5px;color:#7A8B9B;line-height:1.6;margin:6px 0}}
a{{color:#4EC9D9;font-size:13px}}
</style></head><body><div class="b">
<div class="i">{icon}</div>
<h1>{html.escape(msg)}</h1>
<p>{html.escape(detail)}</p>
<p>Returning to the dashboard…</p>
<a href="/">Go now</a>
</div></body></html>""")


def main():
    if os.environ.get("REQUEST_METHOD", "") != "POST":
        reply(False, "Not allowed", "This endpoint only accepts form submissions.")
        return

    form = cgi.FieldStorage()
    action = (form.getfirst("action") or "").strip()

    if action == "add":
        ok, msg = add_stock(
            form.getfirst("name", ""),
            form.getfirst("bse_code", ""),
            form.getfirst("symbol", ""),
        )
    elif action == "remove":
        ok, msg = remove_stock(form.getfirst("bse_code", ""))
    else:
        reply(False, "Unknown action", "")
        return

    if not ok:
        reply(False, msg, "Nothing was changed.")
        return

    # Restart so the bot re-reads the watchlist, then refresh the dashboard so
    # the count is right when the user lands back on it.
    detail = f"Now tracking {len(load_indian_watchlist())} Indian stocks."
    try:
        subprocess.run(["sudo", "systemctl", "restart", "stockbot"],
                       capture_output=True, timeout=60)
        detail += " Bot restarted to apply the change."
    except Exception:
        detail += " Restart the bot to apply the change."
    try:
        subprocess.run(["sudo", "systemctl", "start", "botdash.service"],
                       capture_output=True, timeout=90)
    except Exception:
        pass

    reply(True, msg, detail)


if __name__ == "__main__":
    main()
