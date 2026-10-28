# Stock Intelligence System — News Bot

This is Sumit Jain's automated stock news monitoring and alerting bot.

## What this project is
- Monitors Indian and global stocks for news (BSE filings, Google News, RSS)
- Sends AI-summarised alerts to Telegram and Discord
- Runs on an Oracle Cloud server (1GB box) as `stockbot.service`
- Sends daily EOD briefings and morning briefings

## Key facts
- Deploy: `./deploy-to-server.sh` (push → server pulls → systemd restart)
- Restart: `systemctl restart stockbot` — never pkill
- Scheduling: Indian stocks 15 min (market hrs 9–4), 30 min off-hours; global 30 min always; off midnight–6:30 AM IST
- AI: OpenAI only (Claude code removed after A/B test June 2026)
- Memory: 1GB box, bot leaks to ~650MB — watchdog handles OOM restarts

## What this project is NOT
- This is NOT Chartix (the CMT exam prep website)
- Chartix lives at: `/Users/sumitjain/Documents/SUMIT/Chartix.in /SUMIT-S-PROJ-master`
