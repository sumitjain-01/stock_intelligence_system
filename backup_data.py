"""
backup_data.py
--------------
Nightly backup of the bot's data/ folder. Run by systemd timer
(stockbot-backup, 00:05 IST — just after the bot stops for the night, so the
files are quiet), NOT by the bot.

Why: sent alerts, the dividend log, the dedup memory (seen_news.json) and
dashboard watchlist edits exist only on this 1 GB server. Code is on GitHub;
data was not backed up anywhere until 2026-10-30.

Writes ~/backups/stockbot/stockbot-data-YYYY-MM-DD.zip, keeps the newest
KEEP copies, and records the result in data/backup_status.json (read by the
dashboard health panel). The Mac copies these zips off the server each day
(scripts/pull_backups.sh). Secrets (.env, ~/.stockdash.env) are never included.

    python3 backup_data.py            # make tonight's backup now
"""

import os
import sys
import json
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DEST = os.path.expanduser("~/backups/stockbot")
STATUS = os.path.join(DATA, "backup_status.json")
KEEP = 14
SKIP = {"bot.pid", "backup_status.json"}

IST = timezone(timedelta(hours=5, minutes=30))


def _save_status(status: dict):
    tmp = STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(status, f, indent=1)
    os.replace(tmp, STATUS)


def _add_db(z, full, name):
    """SQLite's own backup, so a save happening at the same moment cannot leave a half-written copy."""
    with tempfile.TemporaryDirectory() as d:
        copy = os.path.join(d, "copy.db")
        src, dst = sqlite3.connect(full), sqlite3.connect(copy)
        try:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError(f"{os.path.basename(full)} failed its integrity check")
        finally:
            src.close()
            dst.close()
        z.write(copy, name)


def main() -> int:
    os.umask(0o077)                                   # the zip holds the MIS holdings: readable by this user only
    now = datetime.now(IST)
    os.makedirs(DEST, exist_ok=True)
    name = f"stockbot-data-{now.strftime('%Y-%m-%d')}.zip"
    path = os.path.join(DEST, name)
    tmp = path + ".part"
    bad_json, count = [], 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for folder, _, files in os.walk(DATA):
                for fn in sorted(files):
                    if fn in SKIP or fn.endswith((".tmp", ".part", ".db-journal", ".db-wal", ".db-shm")):
                        continue
                    full = os.path.join(folder, fn)
                    if fn.endswith(".json"):
                        try:
                            with open(full) as f:
                                json.load(f)
                        except Exception:
                            bad_json.append(fn)       # still saved: a damaged file beats no file
                    if fn.endswith(".db"):
                        _add_db(z, full, os.path.relpath(full, ROOT))
                    else:
                        z.write(full, os.path.relpath(full, ROOT))
                    count += 1
        with zipfile.ZipFile(tmp) as z:               # read it back before trusting it
            if z.testzip() is not None:
                raise RuntimeError("zip failed its own integrity check")
        os.replace(tmp, path)

        old = sorted(f for f in os.listdir(DEST) if f.startswith("stockbot-data-") and f.endswith(".zip"))
        for f in old[:-KEEP]:
            os.remove(os.path.join(DEST, f))

        size_mb = round(os.path.getsize(path) / 2**20, 1)
        status = {"at": now.isoformat(timespec="seconds"), "ok": True, "file": name, "files": count,
                  "size_mb": size_mb, "kept": min(len(old), KEEP), "bad_json": bad_json, "error": ""}
        print(f"[backup] {name}: {count} files, {size_mb} MB, {status['kept']} backups kept"
              + (f", unreadable JSON: {bad_json}" if bad_json else ""))
    except Exception as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        status = {"at": now.isoformat(timespec="seconds"), "ok": False, "file": name,
                  "error": f"{type(e).__name__}: {e}"[:200]}
        print(f"[backup] FAILED: {status['error']}")
    _save_status(status)
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
