import os
import signal
import sys

sys.stdout.reconfigure(line_buffering=True)   # log lines appear immediately, not after an 8 KB buffer fills
sys.stderr.reconfigure(line_buffering=True)
# ── PID lock — prevent two instances running at the same time ──────────────
_PID_FILE = "data/bot.pid"
os.makedirs("data", exist_ok=True)

import atexit

def _remove_pid_lock():
    try:
        os.remove(_PID_FILE)
    except Exception:
        pass

# Check FIRST, write AFTER — order is critical
if os.path.exists(_PID_FILE):
    try:
        old_pid = int(open(_PID_FILE).read().strip())
        cmdline_file = f"/proc/{old_pid}/cmdline"
        if os.path.exists(cmdline_file):
            cmdline = open(cmdline_file).read().replace("\x00", " ").strip()
            if "main.py" in cmdline:
                print(f"❌ Another instance is already running (PID {old_pid}). Exiting.")
                sys.exit(1)
    except (ValueError, OSError):
        pass   # Stale or unreadable — safe to continue

# No conflicting instance — write our PID and register cleanup
open(_PID_FILE, "w").write(str(os.getpid()))
atexit.register(_remove_pid_lock)

from app.scheduler.hybrid_runner import start_scheduler
# briefing_runner is driven by run_briefing.py under systemd timers, not imported here
from app.telegram.bot_sender import _send_sync
from app.telegram.command_handler import start_command_handler


def _send_stop_alert(reason: str):
    """Send Telegram notification that bot has stopped."""
    try:
        _send_sync(
            "🔴 <b>Portfolio Radar — Bot Stopped</b>\n\n"
            f"⚠️ Reason: {reason}\n\n"
            "Restart with <code>startbot</code> in your terminal"
        )
    except Exception:
        pass


def _handle_sigterm(signum, frame):
    print("\n⛔ Bot stopped (SIGTERM)")
    _send_stop_alert("System shutdown or botstop command")
    sys.exit(0)


def _handle_sigint(signum, frame):
    print("\n⛔ Bot stopped (Ctrl+C)")
    _send_stop_alert("Manually stopped (Ctrl+C)")
    sys.exit(0)


# Register shutdown handlers
signal.signal(signal.SIGTERM, _handle_sigterm)
signal.signal(signal.SIGINT,  _handle_sigint)

# Send startup confirmation
_send_sync(
    "🟢 <b>Portfolio Radar — Bot Started</b>\n\n"
    "✅ Bot is now running\n"
    "📡 Monitoring your portfolio every 15 minutes"
)

# Start two-way command handler (runs in background thread)
start_command_handler()

# Briefings are NOT scheduled here any more. They run from systemd timers
# (stockbot-brief-india / -global / -dividend) via run_briefing.py, because
# in-process scheduling competed with the scan loop for a single CPU and
# silently dropped both the dividend digest and the India brief on 7 Aug.
# Re-enabling this would double-send.

# Start main pipeline (runs every 15 minutes) — this blocks
start_scheduler()
