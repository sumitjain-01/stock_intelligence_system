"""
run_briefing.py
---------------
Runs one briefing and exits. Invoked by systemd timers, not by the bot.

Why briefings moved out of the bot process (7 Aug 2026): they ran on an
APScheduler BackgroundScheduler inside the bot, competing with the scan loop
for a single CPU. Both the Friday dividend digest and the India EOD brief
were silently dropped — APScheduler discards a job that cannot start within
misfire_grace_time (default: one second) and the log only showed
"was missed by 0:03:01". Nothing was sent and nothing raised an error.

As systemd timers they are immune to the bot's load, restarts and OOM kills,
and Persistent=true means a briefing missed while the machine was down runs
as soon as it comes back.

Usage: python3 run_briefing.py {india|global|dividend|unlisted|evening|mtm}
"""

import os
import sys
import json
import asyncio
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(".env")

IST = timezone(timedelta(hours=5, minutes=30))
LAST_RUN = "data/briefing_last_run.json"


def _record(kind: str, ok: bool, error: str = ""):
    """So the watchdog can tell that a briefing is overdue."""
    try:
        os.makedirs("data", exist_ok=True)
        try:
            with open(LAST_RUN) as f:
                d = json.load(f)
        except Exception:
            d = {}
        d[kind] = {
            "at": datetime.now(IST).isoformat(timespec="seconds"),
            "ok": ok,
            "error": error[:200],
        }
        tmp = LAST_RUN + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, LAST_RUN)
    except Exception as e:
        print(f"[briefing] could not record run: {e}")


def main():
    kind = (sys.argv[1] if len(sys.argv) > 1 else "").strip().lower()

    if kind == "india":
        from app.scheduler.briefing_runner import send_indian_eod_briefing
        job = send_indian_eod_briefing
    elif kind == "global":
        from app.scheduler.briefing_runner import send_global_morning_briefing
        job = send_global_morning_briefing
    elif kind == "dividend":
        from app.scheduler.dividend_digest import send_weekly_dividend_digest
        job = send_weekly_dividend_digest
    elif kind == "unlisted":
        from app.scheduler.unlisted_news import send_unlisted_news
        job = send_unlisted_news
    elif kind == "evening":
        from mis.evening import run

        async def job():
            run()
    elif kind == "mtm":
        from mis.mtm import run

        async def job():
            run()
    else:
        print("usage: run_briefing.py {india|global|dividend|unlisted|evening|mtm}")
        sys.exit(2)

    stamp = datetime.now(IST).strftime("%d %b %H:%M IST")
    print(f"\n===== {kind} briefing · {stamp} =====")
    try:
        asyncio.run(job())
        _record(kind, True)
        print(f"===== {kind} done =====")
    except Exception as e:
        _record(kind, False, f"{type(e).__name__}: {e}")
        print(f"===== {kind} FAILED: {type(e).__name__}: {e} =====")
        sys.exit(1)


if __name__ == "__main__":
    main()
