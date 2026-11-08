# News Bot handoff (written Oct 28, updated Nov 2, 2026)

This file is ONLY about the stock news bot. Chartix.in is a different project with its own handoff (see the last section). Keep this file local; it is not in any GitHub repo.

## Where things are
- Code on the Mac: `/Users/sumitjain/Downloads/stock_intelligence_system` · GitHub `sumitjain-01/stock_intelligence_system` (private, branch `main`).
- Server: `ssh -i ~/Documents/SUMIT/ssh-key-2026-05-27.key ubuntu@140.238.245.114`, code in `~/stock_intelligence_system`, service `stockbot`. Deploy = `./deploy-to-server.sh` (or git push, then git pull + `sudo systemctl restart stockbot` on the server). Secrets are only in the server's `.env`.
- Project instructions: `CLAUDE.md` in the bot folder; architecture audit in `product_audit/` (start at `AUDIT_INDEX.md`).
- Claude's memory for the bot (stays on this Mac): `/Users/sumitjain/.claude/projects/-Users-sumitjain-Downloads-stock-intelligence-system/memory/MEMORY.md`
- Memory backup copy (use only if the folder above is missing): `/Users/sumitjain/Documents/SUMIT/claude_memory_backup_2026-11-02/newsbot/`

## Updates Oct 31 – Nov 2, 2026 (latest first; details in Claude memory)
- **Nov 2 — Unlisted stocks news:** daily 4:00 PM IST message for 13 pre-IPO companies (`unlisted_watchlist.csv`, incl. HDFC Securities, Fino Paytech, Ola Cabs/ANI). Google News + Stockify/Planify dealer blogs + one AI filter (investor-relevant only); real article link under each headline; only sends when something is new. Timer `stockbot-brief-unlisted`. First send Nov 2, 4 PM: 4 items incl. the HDFC Securities rights issue.
- **Oct 31 — Old dashboard retired:** `botdash` timer + fcgiwrap off, nginx site removed (files kept for undo). Use Sambhavna Desk only.
- **Oct 31 — Server updated:** 27 apt updates + reboot onto kernel 6.8.0-1062; everything restarts on its own after a reboot (after a NIGHT reboot run `sudo systemctl stop stockbot`).
- **Oct 31 — Telegram fix:** outdated Tor upgraded to 0.4.9.11; Telegram now falls back to a direct connection if Tor fails. Telegram token NOT rotated (Sumit's choice); old logs contain it — redact when showing logs.
- **Oct 30–31:** bot health panel + Results tab on the dashboard; nightly data backups (00:05 IST, 14 kept); full audit — all working.

## State at end of Oct 28, 2026 (latest commit `24c3ee2`, GitHub = Mac = server)
- Watchlists: 68 Indian, 48 global (Sumit trimmed 36 Indian stocks in Oct). Details: memory note `newsbot_watchlist_state.md`. Always read lists through `app/store/watchlist.py`.
- Fixed in Oct: dividend update daily Mon-Sat 7 PM (NSE actions + NSE filings, only when something new, with amount + record date); NSE filings fetched all day so after-close results are caught; routine SEBI filings blocked before the AI (`source_filter.py`); Indian scans hourly after 4 PM; Telegram warning if NSE blocks the bot; index % change bug; heatmap fonts bundled in `assets/fonts`; briefing movers sorted by size.
- Oct 28 incident: a 3:59 PM restart made the bot skip the 4 PM India heatmap (the startup scan used to block the scheduler). Fixed: the startup scan runs in the background; logs are line-buffered. Rule: do not restart the bot right before a scheduled job.
- Web dashboard "Sambhavna Desk" is LIVE: page https://sambhavna-desk.vercel.app (Vercel; publish with `./webapp/deploy_vercel.sh https://140-238-245-114.sslip.io:8443`), API on the server (`stockdash.service`, nginx HTTPS on 8443, Let's Encrypt cert, one shared password in `~/.stockdash.env` on the server; copy it with: ssh ... "grep ^DASHBOARD_PASSWORD ~/.stockdash.env | cut -d= -f2" | pbcopy). Adding or removing stocks there restarts the bot. Local preview at http://localhost:1409 (edits there do NOT reach the bot); launch config name `stock-dashboard`.
- Portfolio Radar (a possible SaaS idea) was only discussed in chat: no files, no code. Advice given: validate first (interview about 15 professionals), get written commercial data-licence quotes (NSE/BSE data arms + vendors), use the official WhatsApp Business Platform through a provider, get a securities lawyer on SEBI research-analyst rules, build it separately from the office bot, rough break-even about 20-30 paying customers at Rs 3,000/month.

## Open items (news bot only)
1. The bot repo's `git remote` URL on the Mac has a GitHub access token typed into it. Replace it with a normal URL and revoke that token on GitHub.
2. Retire the old :8443 static dashboard (`botdash`) once the office uses the new one; optional: per-user logins, nginx IP allow-list.
3. Telegram watchlist commands (`app/telegram/command_handler.py`) still write the CSVs directly and get wiped by the next deploy.
4. No backups of the server's `data/*.json` files and no automated tests.

## Prompt to paste into the new Claude account (NEWS BOT sessions only)
Open Claude in the folder `/Users/sumitjain/Downloads/stock_intelligence_system`, then paste:
```
I'm Sumit Jain (non-coder, CMT charterholder). This session is ONLY about my stock news bot. Chartix.in is a different project; ignore it unless I mention it. Please read these first:
1. HANDOFF_CONTEXT.md and CLAUDE.md in this folder
2. product_audit/AUDIT_INDEX.md
3. /Users/sumitjain/.claude/projects/-Users-sumitjain-Downloads-stock-intelligence-system/memory/MEMORY.md and the notes it links to (backup: /Users/sumitjain/Documents/SUMIT/claude_memory_backup_2026-11-02/newsbot/)
Rules: explain in plain language with one clear recommendation; never print or commit secrets (.env exists only on the server); never pkill (use systemctl); never wipe data/seen_news.json; do not restart the bot just before a scheduled job.
Then check the bot is healthy (git log -1 matches the server, systemctl is-active stockbot) and tell me in 5 lines what you understood and the open items. Do not change anything until I reply.
```

## Chartix.in (separate project)
Its handoff is in its own folder: `/Users/sumitjain/Documents/SUMIT/Chartix.in /SUMIT-S-PROJ-master/HANDOFF_LOCAL.md` (trailing space after `Chartix.in`). Its memory is in the Chartix project memory folder, not the news bot's.
