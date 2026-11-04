# Stock Intelligence System — News Bot

Sumit Jain's automated stock news bot. Sumit is a non-coder (CMT charterholder): explain in plain language, give one clear recommendation, show real command output (never invent sample output). Last updated 2026-11-03.

**This is NOT Chartix** (the CMT exam-prep website). Chartix lives at `/Users/sumitjain/Documents/SUMIT/Chartix.in /SUMIT-S-PROJ-master` (trailing space after `Chartix.in` — quote the path). Keep Chartix files out of this repo.

## What it does
Watches Indian + global stocks, sends AI-summarised alerts to Telegram and Discord, plus briefings, heatmaps and a dividend update.
- **Sources:** Google News, NSE corporate announcements (filings), RSS (ET/Livemint), SEC EDGAR (global), Yahoo Finance (prices/indices), NSE bulk/block deals, insider trades, FII/DII. BSE is permanently blocked and removed.
- **AI:** OpenAI only (gpt-4.1 for summaries/briefs/dividend extraction; embeddings for story dedup). ~₹450–1,000/month.
- **Delivery:** Telegram goes through Tor (SOCKS5 127.0.0.1:9050) because India blocks Telegram — never remove Tor. All Telegram calls go through `bot_sender.telegram_request()` (Tor first, direct if Tor's connection fails; errors hide the token). Keep Tor updated: an outdated Tor (0.4.6) was rejected by the Tor network on 2026-10-30 and Telegram went silent for a day — fix was `sudo apt-get install --only-upgrade tor`. Bot logs from before 2026-10-31 contain the bot token: redact when showing log lines. Every alert is mirrored to Discord (`#india-stocks`, `#international-stocks`).
- **Pipeline** (`app/scheduler/hybrid_runner.py`): fetch → match stock → freshness/dedup → noise filters → AI summary → send → record in `data/sent_alerts.json`.

## Where things are
- Code (Mac): `/Users/sumitjain/Downloads/stock_intelligence_system` · GitHub: `sumitjain-01/stock_intelligence_system` (private, branch `main`).
- Server: Oracle Cloud 1 GB box, `ubuntu@140.238.245.114`, SSH key `~/Documents/SUMIT/ssh-key-2026-05-27.key`, code at `~/stock_intelligence_system`, service `stockbot.service`.
- Secrets: `.env` exists ONLY on the server (gitignored). Never print, paste or commit keys. Change `.env` over SSH.
- Docs: `product_audit/` (10-file architecture/feature/risk audit), `HANDOFF_CONTEXT.md` (local only, not in git), Claude memory notes in `~/.claude/projects/-Users-sumitjain-Downloads-stock-intelligence-system/memory/` (start at `MEMORY.md`).
- Web dashboard "Sambhavna Desk": API/data server `webapp/server.py` (stdlib only) + page `webapp/public/index.html`. Run locally with launch config `stock-dashboard` → http://localhost:1409 (preview: uses a copied snapshot of server data; edits there do NOT reach the bot). Tabs: Overview (with bot health panel), Watchlist, News, Results (NSE results calendar vs alerts sent, `app/fetchers/results_calendar.py`), Heatmaps, Dividends, Costs. API-only changes deploy with git pull + `sudo systemctl restart stockdash` (no bot restart).
  - **Live (2026-10-28):** page on Vercel at https://sambhavna-desk.vercel.app (publish with `./webapp/deploy_vercel.sh https://140-238-245-114.sslip.io:8443`); API on the Oracle server as `stockdash.service` behind nginx HTTPS on 8443 (Let's Encrypt cert via sudo certbot, auto-renews). One shared password lives only in `~/.stockdash.env` on the server (copy it with ssh + `pbcopy`; never paste it in chat); 5 wrong tries lock an IP for 10 min. Edits made there restart the bot. Details: memory note newsbot_webapp.

## Schedules (IST)
- In-bot (APScheduler, `start_scheduler()`): scan every 15 min Mon–Fri (weekends hourly). India runs every 15 min 9:00–16:00, **hourly 16:00–midnight**, every 30 min 6:30–9:00; global every 30 min. Night sleep midnight–6:30 AM (systemd timers stop/start the service). NSE filings are fetched on every India cycle (window = yesterday + today). India heatmap Mon–Fri 4:00 PM; global heatmap Mon–Sat 6:40 AM; weekly summary Sat 5 PM; alert stats 1st and 15th 10 AM.
- Systemd timers (outside the bot, immune to bot load): `stockbot-brief-india` 6:00 PM Mon–Fri, `stockbot-brief-global` 7:30 AM, `stockbot-brief-dividend` 7:00 PM Mon–Sat (messages only when a dividend is newly confirmed), `stockbot-brief-unlisted` 4:00 PM daily (unlisted-company news; sends a short "no important news today" note on quiet days — Sumit asked 2026-11-04), `stockbot-watchdog` every 15 min, `stockbot-backup` 00:05 IST. (The old static dashboard `botdash` was retired 2026-10-31: timer and fcgiwrap disabled, nginx site removed; `dashboard_gen.py`, `cgi/` and `/etc/nginx/sites-available/botdash` kept only for undo.)
- Watchdog restarts a stalled bot and sends Telegram warnings: bot stalled, briefing missed, NSE refusing requests (3 failures in a row).

## Watchlists (live as of 2026-11-04: 69 Indian, 41 global — 7 oil & gas names removed Nov 4)
- The Indian CSV lists 70; Venky's (VENKEYS) was removed via the live dashboard on 2026-10-29, so the bot tracks 69. Aarti Drugs and Mrs. Bectors Food added 2026-11-03 (headlines say "Mrs Bectors" — extra spellings live in `_EXTRA_NAMES` in `app/filters/stock_matcher.py`). Check live counts on the server with the loaders below, not by counting CSV rows.
- Source of truth = `indian_watchlist.csv` / `global_watchlist.csv` **plus** `data/watchlist_overrides.json` (dashboard edits; gitignored, survives deploys). **Always read watchlists through `app/store/watchlist.py` (`load_indian_watchlist`, `load_global_watchlist`) — never `pd.read_csv` the CSVs.**
- Indian stocks are keyed by NSE `symbol`; global by ticker **plus a required `exchange`** (NYSE, NASDAQ, TSX, ASX, LSE, XETR, HKEX, TSE, EURONEXT, BME). The exchange decides the Yahoo symbol via `app/fetchers/yahoo_symbols.py` (a bare foreign ticker can silently price a different company) — keep heatmap and movers on that helper. Sumit edits by telling Claude "add/remove X" → edit the CSV → commit/push → deploy.

## Unlisted companies (added 2026-11-02)
- 13 pre-IPO companies in `unlisted_watchlist.csv` (isin, name, Google News `query`) — separate from the listed watchlists; edit the CSV directly (add a brand name to `query` if a company is better known by it). `app/scheduler/unlisted_news.py`: Google News (last 3 days; name search + a corporate-events search) plus new articles on dealer blogs Stockify and Planify (read via their sitemaps; a rights issue there may never reach news sites) → one gpt-4.1 call keeps only material news about that company (drops namesakes, HDFC Securities broker tips, listicles, same-event repeats) → headlines sent as published to Telegram + Discord #india-stocks. Not written to `sent_alerts.json`; history/dedup in `data/unlisted_news.json`. Preview without sending: `python3 -m app.scheduler.unlisted_news` (with `.env` loaded). No prices (dealer sites only).

## Operating rules (hard-won)
- Deploy: `./deploy-to-server.sh`, or `git push` then `ssh … "cd stock_intelligence_system && git pull && sudo systemctl restart stockbot"`. Restart with systemctl only, **never pkill**.
- **Do not restart the bot within ~2 minutes before a scheduled job** (India heatmap 4:00 PM, global heatmap 6:40 AM). If one is missed, send it by hand: `set -a; source .env; set +a; python3 -m app.fetchers.heatmap` (add `global` for the global one).
- **Never wipe `data/seen_news.json`** — it causes a spam flood of every recent article.
- Never re-add a per-stock daily alert cap (Sumit rejected it: could silently drop material news).
- Alert-path title filters live in `app/filters/source_filter.py` (`ROUTINE_NOISE_PATTERNS`, high-signal keywords). `materiality_filter.py` is only used by briefings — editing it does not affect alerts.
- Max 2 alerts per company per scan cycle; results filings are never gated by an earlier results alert.
- 1 GB RAM: the bot leaks to ~650 MB; don't add resident services or heavy libraries (Pillow only for heatmaps; no matplotlib).
- Show the user real output; verify on the server after every deploy (service active, counts, log lines). Logs: `logs/output.log` (line-buffered), `logs/briefings.log`, `logs/watchdog.log`.

## Known gaps / next steps
1. Dashboard: consider per-user logins and an IP allow-list (old `botdash` retired 2026-10-31).
2. `app/telegram/command_handler.py` still writes the CSVs directly (lost on next deploy) — route it through `app/store/watchlist.py`.
3. No automated tests. Data backups: `backup_data.py` nightly 00:05 IST (`stockbot-backup.timer`) → `~/backups/stockbot/` on the server (14 kept); `scripts/pull_backups.sh` copies them to `~/stockbot_backups` on the Mac when run by hand (no daily Mac job — Sumit skipped it). Restore = unzip over `data/` with the bot stopped.
4. The git remote URL on the Mac has a GitHub token typed into it — replace with a plain URL/SSH and revoke that token.
5. Cost per extra feature scales with AI calls; watch alerts/day more than rupees.
6. Sumit decided (2026-10-31) NOT to rotate the Telegram bot token even though pre-Oct-31 logs contain it — don't re-propose; just redact when showing logs.
