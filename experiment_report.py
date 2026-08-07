"""
experiment_report.py
--------------------
Reports the 15→20 minute scan-interval experiment started 7 Aug 2026.

Run with no arguments to see the comparison:
    python3 experiment_report.py

The question being answered: does running 72 cycles a day instead of 96 slow
the memory leak enough to reduce OOM kills? Baseline was 6 kills in the
7 days before the change. Alert latency rises ~2.5 min on average in exchange.

Baseline is stored rather than remembered so the comparison is exact.
"""

import os
import sys
import json
import subprocess
from datetime import datetime, timedelta, timezone

os.chdir(os.path.dirname(os.path.abspath(__file__)))
IST = timezone(timedelta(hours=5, minutes=30))
BASELINE = "data/interval_experiment.json"


def sh(cmd, timeout=60):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True,
                              text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def oom_count(since: str) -> int:
    out = sh(f"sudo journalctl --since '{since}' --no-pager | "
             f"grep -c 'Out of memory: Killed process'")
    return int(out) if out.isdigit() else 0


def cycles_per_day(since: str):
    out = sh(f"grep -ac 'Pipeline completed in' logs/output.log")
    return int(out) if out.isdigit() else 0


def save_baseline():
    d = {
        "started": datetime.now(IST).isoformat(timespec="seconds"),
        "old_interval_min": 15,
        "new_interval_min": 20,
        "baseline_oom_7d": oom_count("-7 days"),
        "baseline_note": "6 OOM kills in the 7 days before the change",
    }
    os.makedirs("data", exist_ok=True)
    with open(BASELINE, "w") as f:
        json.dump(d, f, indent=1)
    return d


def main():
    if not os.path.exists(BASELINE) or "--reset" in sys.argv:
        d = save_baseline()
        print("baseline recorded:")
        print(json.dumps(d, indent=1))
        return

    with open(BASELINE) as f:
        b = json.load(f)

    started = datetime.fromisoformat(b["started"])
    days = (datetime.now(IST) - started).days
    since_change = f"{max(days,1)} days ago"

    now_oom = oom_count(since_change)
    base = b["baseline_oom_7d"]
    base_rate = base / 7
    now_rate = now_oom / max(days, 1)

    print(f"\n  SCAN INTERVAL EXPERIMENT — {b['old_interval_min']} → {b['new_interval_min']} min")
    print(f"  started {started.strftime('%d %b %Y %H:%M IST')} · {days} days elapsed\n")
    print(f"  OOM kills before : {base} in 7 days   ({base_rate:.2f}/day)")
    print(f"  OOM kills since  : {now_oom} in {days} days   ({now_rate:.2f}/day)")

    if days < 5:
        print(f"\n  → too early to judge; give it {7-days} more day(s)")
        return
    if base_rate == 0:
        print("\n  → no baseline crashes to improve on")
    elif now_rate <= base_rate * 0.6:
        print(f"\n  → CLEAR IMPROVEMENT ({(1-now_rate/base_rate)*100:.0f}% fewer). Keep 20 min.")
    elif now_rate <= base_rate * 0.9:
        print(f"\n  → modest improvement ({(1-now_rate/base_rate)*100:.0f}% fewer). Judgement call.")
    else:
        print("\n  → NO real improvement. Revert to 15 min and investigate the leak"
              "\n     (hybrid_runner.py: minute='0,15,30,45').")


if __name__ == "__main__":
    main()
