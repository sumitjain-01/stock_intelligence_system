"""
watchdog.py
-----------
External liveness check for the bot. Run by systemd timer, NOT by the bot.

Why external: hybrid_runner already sends an "Ω no updates in the last hour"
heartbeat, but that runs inside the bot process — so when the bot is dead or
the box is wedged (as on 2026-08-05) it sends nothing, which is exactly when
you need to hear about it.

Liveness signal: data/liveness.json is refreshed on every pipeline run (even
when no alerts are sent), so on a healthy bot it is never older than ~15 min
on weekdays or ~60 min on weekends. Falls back to data/last_alert_time.json
(updated on alert send and hourly heartbeat) for bots before this change.
Older than SILENCE_LIMIT_MIN means the bot has stopped doing useful work,
whether it crashed, hung, or was OOM-killed.

Actions: restarts the service, then notifies. Re-notifies at most once per
RENOTIFY_MIN so a long outage doesn't spam the channel.
"""

import os
import sys
import json
import time
import asyncio
import subprocess
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(".env")

from app.telegram.bot_sender import send_message, _send_sync_discord, DISCORD_WEBHOOK_URL

LAST_ALERT_FILE = "data/last_alert_time.json"
LIVENESS_FILE   = "data/liveness.json"       # updated every pipeline run (not just alerts/heartbeat)
STATE_FILE      = "data/watchdog_state.json"
SERVICE         = "stockbot"

SILENCE_LIMIT_MIN = 75    # >1h of silence, with margin over the bot's own 60m heartbeat
RENOTIFY_MIN      = 60    # don't re-nag more than hourly during a long outage

IST = timezone(timedelta(hours=5, minutes=30))

# Intentional off window: midnight–6:30 AM IST (18:30–01:00 UTC)
_OFF_START_UTC = (18, 30)
_OFF_END_UTC   = ( 1,  0)


def _in_off_window() -> bool:
    """Return True if the current UTC time is inside the scheduled off window."""
    now_utc = datetime.now(timezone.utc)
    h, m = now_utc.hour, now_utc.minute
    # window spans midnight UTC: [18:30, 24:00) ∪ [00:00, 01:00)
    after_start  = (h, m) >= _OFF_START_UTC
    before_end   = (h, m) <  _OFF_END_UTC
    return after_start or before_end


def _read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _service_active() -> bool:
    try:
        r = subprocess.run(["systemctl", "is-active", SERVICE],
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def _restart_service() -> bool:
    try:
        r = subprocess.run(["sudo", "systemctl", "restart", SERVICE],
                           capture_output=True, text=True, timeout=60)
        return r.returncode == 0
    except Exception as e:
        print(f"[watchdog] restart failed: {e}")
        return False


def _last_oom() -> str:
    """Was the last stop an OOM kill? Helps explain the outage in the alert."""
    try:
        r = subprocess.run(
            ["sudo", "journalctl", "-u", SERVICE, "--since", "-2h", "--no-pager"],
            capture_output=True, text=True, timeout=30)
        if "oom-kill" in r.stdout or "out of memory" in r.stdout.lower():
            return "Cause: out-of-memory kill."
    except Exception:
        pass
    return ""


def _overdue_briefings() -> list:
    """
    Briefings that should have gone out today and didn't. Catches the failure
    mode from 7 Aug, where a briefing was dropped silently and nothing — not
    even this watchdog — noticed, because alerts were still flowing.
    Checked an hour after the scheduled time to allow for a slow run.
    """
    now = datetime.now(IST)
    weekday = now.weekday()            # Mon=0 .. Sun=6
    due = []
    if weekday < 5:
        due.append(("global", 8, 30, "Global morning brief"))    # 07:30 + 1h
        due.append(("evening", 17, 0, "4 PM office send (sheet, spot rates, heatmap)"))
        due.append(("mtm", 17, 0, "4 PM MTM message"))
        due.append(("india", 19, 0, "India closing brief"))      # 18:00 + 1h
    if weekday < 6:
        due.append(("dividend", 20, 0, "Daily dividend check"))   # 19:00 + 1h
    due.append(("unlisted", 17, 0, "Unlisted stocks news"))       # 16:00 + 1h, every day

    state = _read_json("data/briefing_last_run.json", {})
    late = []
    for key, h, m, label in due:
        if (now.hour, now.minute) < (h, m):
            continue                                   # not due yet
        rec = state.get(key, {})
        at = str(rec.get("at", ""))[:10]
        if at != now.strftime("%Y-%m-%d") or not rec.get("ok"):
            late.append(label)
    return late


NSE_HEALTH_FILE  = "data/nse_health.json"
NSE_ALERT_FILE   = "data/nse_alert_state.json"
NSE_FAIL_LIMIT   = 3          # consecutive failed filing fetches before warning
NSE_RENOTIFY_MIN = 6 * 60


def _notify(msg: str):
    try:
        asyncio.run(send_message(msg))
        print("[watchdog] notification sent")
    except Exception as e:
        print(f"[watchdog] Telegram failed, trying Discord fallback: {e}")
        try:
            _send_sync_discord(msg)
        except Exception as e2:
            print(f"[watchdog] Discord fallback also failed: {e2}")


def _check_nse():
    """Warn once when NSE keeps refusing the bot (possible IP block); confirm on recovery."""
    h = _read_json(NSE_HEALTH_FILE, {})
    st = _read_json(NSE_ALERT_FILE, {})
    fails = int(h.get("consecutive_failures", 0) or 0)
    stamp = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
    now = time.time()

    if fails >= NSE_FAIL_LIMIT:
        if st.get("alerted") and now - st.get("notified_at", 0) < NSE_RENOTIFY_MIN * 60:
            print(f"[watchdog] NSE still failing ({fails}) — already warned")
            return
        err = h.get("last_error", "unknown")
        likely = "NSE may be blocking the server" if any(c in err for c in ("401", "403", "429")) \
            else "NSE is not responding"
        _notify(
            f"🚨 <b>Portfolio Radar — NSE not reachable</b>\n\n"
            f"The last {fails} attempts to fetch company filings from NSE failed ({err}). "
            f"{likely}.\n\n"
            f"Until this clears, results, dividends and other exchange filings may not reach you. "
            f"Google News alerts are unaffected.\n\n"
            f"Last successful fetch: {h.get('last_ok', 'unknown')}\n🕒 {stamp}")
        st = {"alerted": True, "notified_at": now}
    elif st.get("alerted") and fails == 0:
        _notify(f"✅ <b>Portfolio Radar — NSE back to normal</b>\n\n"
                f"Company filings are being fetched again.\n🕒 {stamp}")
        st = {"alerted": False}
    else:
        return
    try:
        with open(NSE_ALERT_FILE, "w") as f:
            json.dump(st, f)
    except Exception:
        pass


def main():
    now = time.time()

    if _in_off_window():
        print("[watchdog] inside scheduled off window (midnight–6:30 AM IST) — skipping checks")
        return

    _check_nse()

    late = _overdue_briefings()
    active   = _service_active()
    # Prefer the liveness file (updated every pipeline run); fall back to
    # last_alert_time.json for bots that haven't deployed the liveness change yet.
    live_ts  = _read_json(LIVENESS_FILE, {}).get("ts", 0)
    alert_ts = _read_json(LAST_ALERT_FILE, {}).get("ts", 0)
    last_ts  = max(live_ts, alert_ts) or 0
    silent_m = (now - last_ts) / 60 if last_ts else 9999

    healthy = active and silent_m < SILENCE_LIMIT_MIN and not late
    if healthy:
        print(f"[watchdog] OK — service active, last activity {silent_m:.0f}m ago")
        return

    # Don't re-nag during a sustained outage
    state = _read_json(STATE_FILE, {})
    if now - state.get("notified_at", 0) < RENOTIFY_MIN * 60:
        print(f"[watchdog] unhealthy but already notified "
              f"{(now - state['notified_at'])/60:.0f}m ago — staying quiet")
        return

    stamp = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")

    # A missed briefing is a delivery fault, not a dead bot — say so plainly
    # and don't restart the service, which would fix nothing.
    if late and active and silent_m < SILENCE_LIMIT_MIN:
        print(f"[watchdog] briefings overdue: {late}")
        msg = (
            f"⚠️ <b>Portfolio Radar — Briefing missed</b>\n\n"
            f"These should have been sent today but weren't:\n"
            + "".join(f"• {l}\n" for l in late)
            + f"\nThe bot itself is running normally.\n\n🕒 {stamp}"
        )
        try:
            asyncio.run(send_message(msg))
            print("[watchdog] notification sent")
        except Exception as e:
            print(f"[watchdog] Telegram failed, trying Discord fallback: {e}")
            try:
                _send_sync_discord(msg)
            except Exception as e2:
                print(f"[watchdog] Discord fallback also failed: {e2}")
        try:
            os.makedirs("data", exist_ok=True)
            with open(STATE_FILE, "w") as f:
                json.dump({"notified_at": now}, f)
        except Exception:
            pass
        return

    reason = ("service is NOT running" if not active
              else f"no activity for {silent_m:.0f} minutes")
    print(f"[watchdog] UNHEALTHY: {reason} — restarting")

    cause     = _last_oom()
    restarted = _restart_service()
    time.sleep(5)
    now_active = _service_active()

    msg = (
        f"⚠️ <b>Portfolio Radar — Watchdog</b>\n\n"
        f"Problem detected: {reason}.\n"
        f"{cause}\n\n"
        f"{'✅ Restarted — bot is running again.' if restarted and now_active else '❌ Restart FAILED — needs manual attention.'}\n\n"
        f"🕒 {stamp}"
    )

    try:
        asyncio.run(send_message(msg))
        print("[watchdog] notification sent")
    except Exception as e:
        print(f"[watchdog] Telegram failed, trying Discord fallback: {e}")
        try:
            _send_sync_discord(msg)
        except Exception as e2:
            print(f"[watchdog] Discord fallback also failed: {e2}")

    try:
        os.makedirs("data", exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump({"notified_at": now}, f)
    except Exception:
        pass


if __name__ == "__main__":
    main()
