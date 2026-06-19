#!/bin/bash

SERVER="ubuntu@140.238.245.114"
KEY="$HOME/Documents/SUMIT/ssh-key-2026-05-27.key"
REMOTE_DIR="~/stock_intelligence_system"
LOCAL_DIR="$HOME/Downloads/stock_intelligence_system"

echo "🚀 Deploying to Oracle Cloud server..."

# Copy all project files to server
scp -i "$KEY" -r \
  "$LOCAL_DIR/app" \
  "$LOCAL_DIR/main.py" \
  "$LOCAL_DIR/indian_watchlist.csv" \
  "$LOCAL_DIR/global_watchlist.csv" \
  "$SERVER:$REMOTE_DIR/"

echo "✅ Files copied"

# Restart bot on server
ssh -i "$KEY" "$SERVER" "pkill -f main.py; sleep 2; cd $REMOTE_DIR && nohup python3 main.py > logs/output.log 2>&1 & echo '✅ Bot restarted'"

echo ""
echo "✅ Done! Bot is running on server with your latest changes."
echo "   To watch logs: ssh -i ~/Downloads/ssh-key-2026-05-27.key ubuntu@140.238.245.114 'tail -f ~/stock_intelligence_system/logs/output.log'"
