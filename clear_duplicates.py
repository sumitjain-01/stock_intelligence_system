"""
clear_duplicates.py
-------------------
Run this ONCE to clear the duplicate detector so LTM dividend
and other previously-seen news gets reprocessed.

Usage:
    python3 clear_duplicates.py
"""

import os
import json

FILES_TO_CLEAR = [
    "data/seen_news.json",
    "sent_news.txt",        # old format
    "data/sent_news.txt",
]

for f in FILES_TO_CLEAR:
    if os.path.exists(f):
        os.remove(f)
        print(f"✅ Cleared: {f}")
    else:
        print(f"—  Not found: {f}")

print("\nDone. Run python3 main.py now — all news will be reprocessed.")