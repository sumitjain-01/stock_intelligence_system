#!/bin/bash
# Copy the server's nightly data backups to this Mac, so they survive a server loss.
# Run by hand when wanted (Sumit chose no daily Mac job, 2026-10-30). A launchd job can't
# run it from here: macOS privacy blocks background jobs from ~/Downloads and ~/Documents.
set -uo pipefail
KEY="$HOME/Documents/SUMIT/ssh-key-2026-05-27.key"
DEST="$HOME/stockbot_backups"
KEEP=60                     # ~2 months on the Mac (server keeps 14)
mkdir -p "$DEST"
stamp() { date "+%Y-%m-%d %H:%M"; }
if rsync -a --timeout=120 -e "ssh -i $KEY -o ConnectTimeout=20 -o BatchMode=yes" \
     ubuntu@140.238.245.114:backups/stockbot/ "$DEST/"; then
  files=( $(ls -1 "$DEST"/stockbot-data-*.zip | sort) )
  for ((i = 0; i < ${#files[@]} - KEEP; i++)); do rm -f "${files[$i]}"; done
  echo "$(stamp) OK — $(ls -1 "$DEST"/stockbot-data-*.zip | wc -l | tr -d ' ') backups, newest $(ls -1 "$DEST"/stockbot-data-*.zip | sort | tail -1 | xargs basename)" >> "$DEST/pull.log"
else
  echo "$(stamp) FAILED to copy backups from the server (rsync exit $?)" >> "$DEST/pull.log"
  exit 1
fi
