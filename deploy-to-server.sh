#!/bin/bash
# Deploy latest code to Oracle Cloud server
# Usage: ./deploy-to-server.sh
KEY="$HOME/Documents/SUMIT/ssh-key-2026-05-27.key"
SERVER="ubuntu@140.238.245.114"

echo "🚀 Pushing to GitHub..."
git push origin main

echo "🔄 Deploying to server..."
ssh -i "$KEY" "$SERVER" "~/stock_intelligence_system/deploy.sh"
