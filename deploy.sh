#!/bin/bash
# Runs ON THE SERVER (called by ./deploy-to-server.sh from the Mac): pull, clear caches, restart.
set -e
cd ~/stock_intelligence_system
git pull origin main
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find . -name "*.pyc" -delete 2>/dev/null || true
sudo systemctl restart stockbot
echo "✅ Deployed, pycache cleared, and restarted"
git log --oneline -1
