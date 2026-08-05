"""
watchdog.py
-----------
External liveness check for the bot. Run by systemd timer, NOT by the bot.

Why external: hybrid_runner already sends an "Ω no updates in the last hour"
heartbeat, but that runs inside the bot process — so when the bot is dead or
the box is wedged (as on 2026-08-05) it sends nothing, which is exactly when
you need to hear about it.

Liveness signal: data/last_alert_time.json is refreshed both when an alert is
sent AND by the bot's own hourly heartbeat, so on a healthy bot it is never
older than ~60 minutes. Older than SILENCE_LIMIT_MIN means the bot has stopped
doing useful work, whether it crashed, hung, or was OOM-killed.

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

from app.telegram.bot_sender import send_message

LAST_ALERT_FILE = "data/last_alert_time.json"
STATE_FILE      = "data/watchdog_state.json"
SERVICE         = "stockbot"

SILENCE_LIMIT_MIN = 75    # >1h of silence, with margin over the bot's own 60m heartbeat
RENOTIFY_MIN      = 60    # don't re-nag more than hourly during a long outage

IST = timezone(timedelta(hours=5, minutes=30))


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


def main():
    now = time.time()

    active   = _service_active()
    last_ts  = _read_json(LAST_ALERT_FILE, {}).get("ts", 0)
    silent_m = (now - last_ts) / 60 if last_ts else 9999

    healthy = active and silent_m < SILENCE_LIMIT_MIN
    if healthy:
        print(f"[watchdog] OK — service active, last activity {silent_m:.0f}m ago")
        return

    # Don't re-nag during a sustained outage
    state = _read_json(STATE_FILE, {})
    if now - state.get("notified_at", 0) < RENOTIFY_MIN * 60:
        print(f"[watchdog] unhealthy but already notified "
              f"{(now - state['notified_at'])/60:.0f}m ago — staying quiet")
        return

    reason = ("service is NOT running" if not active
              else f"no activity for {silent_m:.0f} minutes")
    print(f"[watchdog] UNHEALTHY: {reason} — restarting")

    cause     = _last_oom()
    restarted = _restart_service()
    time.sleep(5)
    now_active = _service_active()

    stamp = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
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
        print(f"[watchdog] could not send notification: {e}")

    try:
        os.makedirs("data", exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump({"notified_at": now}, f)
    except Exception:
        pass


if __name__ == "__main__":
    main()
