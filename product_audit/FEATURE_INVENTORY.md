# Feature Inventory — Portfolio Radar

## Core Features

### 1. Real-Time News Alerts
- **Status**: Operational
- **Files**: `app/scheduler/hybrid_runner.py` (L241-988), `app/ai/news_analyzer.py`, `app/telegram/bot_sender.py`
- **Description**: Every 15 minutes (weekdays, market hours), the pipeline fetches news from Google News, NSE filings, RSS, and SEC EDGAR. Articles matching watchlist stocks pass through a multi-layer filter (freshness, signal quality, title dedup, semantic dedup, junk regex). Survivors are analyzed by GPT-4.1, which produces a structured summary. Alerts are sent to Telegram + Discord with stock name, CMP, AI summary, source, and link.
- **Per-stock limits**: 2 alerts/cycle (5 for hot/VIP stocks), 3 articles processed (5 for hot/VIP). No hard daily cap by design — semantic dedup handles repetition.
- **Post-AI filter**: Compliance noise phrases (L106-117) catch routine filings the AI rates as neutral.

### 2. Indian End-of-Day Briefing
- **Status**: Operational
- **Files**: `app/scheduler/briefing_runner.py` (L58-152), `app/ai/briefing_synthesizer.py`, `run_briefing.py`
- **Schedule**: Weekdays 6:00 PM IST via systemd timer `stockbot-brief-india`
- **Description**: AI-synthesized digest of the day's Indian stock activity. Reuses the day's sent alerts (last 2 days) as input — no re-fetching needed. Includes index levels (Nifty, Bank Nifty, Midcap, Smallcap), price movers >3%, and corporate updates. Falls back to raw title listing if AI synthesis fails.
- **Header**: Index levels are composed in Python (never AI-paraphrased) for accuracy.

### 3. Global Morning Briefing
- **Status**: Operational
- **Files**: `app/scheduler/briefing_runner.py` (L159-220), `run_briefing.py`
- **Schedule**: Weekdays 7:30 AM IST via systemd timer `stockbot-brief-global`
- **Description**: Same structure as Indian EOD, but for global stocks. Covers S&P 500, Nasdaq, Brent Crude, Gold, Dollar Index. Uses last 2 days of global alerts.

### 4. Portfolio Heatmaps
- **Status**: Operational
- **Files**: `app/fetchers/heatmap.py` (L406-502)
- **Schedule**: India 4:00 PM IST (Mon-Fri), Global 6:40 AM IST (Mon-Sat)
- **Description**: Pillow-generated PNG images with a 12-column grid of stock tiles, color-coded by % change (dark red to dark green). Includes index levels in the header, legend bar, and footer with advancing/declining counts. Sent as documents to Telegram + Discord.
- **Resolution**: Cell 210x136px, 12 columns. HD quality suitable for Telegram documents.
- **Price source**: Yahoo Finance chart API (`.NS`/`.BO` for Indian, custom mapping for global)

### 5. Weekly Performance Summary
- **Status**: Operational
- **Files**: `app/fetchers/heatmap.py` (L538-603)
- **Schedule**: Saturday 5:00 PM IST
- **Description**: Top 5 gainers and top 5 losers from the Indian watchlist over the past 5 trading days. Text message (not image) to Telegram + Discord.

### 6. Weekly Dividend Digest
- **Status**: Operational
- **Files**: `app/scheduler/dividend_digest.py` (L165-182), `run_briefing.py`
- **Schedule**: Friday 5:00 PM IST via systemd timer `stockbot-brief-dividend`
- **Description**: Fetches declared dividends from NSE corporate actions API for the past 30 days. Filters to watchlist stocks, deduplicates against a persistent log (`data/sent_dividends.json`, 120-day retention). Displays company, amount, record date, and ex-date.

### 7. Morning Movers Digest
- **Status**: Operational
- **Files**: `app/fetchers/morning_digest.py`, `app/scheduler/hybrid_runner.py` (L386-406)
- **Schedule**: First pipeline run at/after 10:00 AM IST (weekdays)
- **Description**: Consolidated list of Indian and global stocks moving >3%. One combined message to Telegram; split India/Global messages to separate Discord channels. VIP stocks marked with star.

### 8. FII/DII Market Flows
- **Status**: Operational
- **Files**: `app/fetchers/fii_dii.py` (L70-178), `app/scheduler/hybrid_runner.py` (L945-959)
- **Schedule**: Once daily after 7:30 PM IST (NSE publishes after market close)
- **Description**: Foreign (FII/FPI) and domestic (DII) institutional buying/selling volumes with net flows. Includes sentiment indicator (Bullish/Bearish based on combined net flow threshold of +/-500 Cr).

### 9. Alert Statistics
- **Status**: Operational
- **Files**: `app/fetchers/alert_stats.py` (L35-97)
- **Schedule**: 1st and 15th of each month, 10:00 AM IST
- **Description**: 30-day summary: total alerts, India/Global split, daily average, top 10 noisiest stocks, quiet stocks, source breakdown, AI cost (billed from OpenAI API or estimated from alert volume).

### 10. Momentum / VIP Tracking
- **Status**: Operational
- **Files**: `app/scheduler/hybrid_runner.py` (L159-166, L354-381, L708-737, L780-810)
- **Description**: Two mechanisms:
  - **Hot stocks**: Indian and global stocks with >3% intraday move get relaxed filtering (skip materiality check), higher per-cycle caps (5 vs 2 alerts), and more articles processed.
  - **VIP stocks**: Global stocks with `priority=1` in CSV get multiple targeted Google News searches using `search_alias` (pipe-separated queries), more articles, and wider freshness window (72h vs 48h).
- **Current VIP stocks**: Determined at startup from `global_watchlist.csv` priority column.

### 11. Two-Way Telegram Bot
- **Status**: Operational
- **Files**: `app/telegram/command_handler.py` (L1-581)
- **Commands**:
  - `/price SYMBOL` — Live price from NSE (fallback BSE)
  - `/prices` — All watchlist prices in a table
  - `/news SYMBOL` — Latest 5 BSE filings for a stock
  - `/watchlist` / `/wl` — List all tracked stocks
  - `/add Name BSECode SYMBOL` — Add stock to watchlist (writes CSV directly + restarts bot)
  - `/remove SYMBOL` / `/rm` — Remove from watchlist
  - `/status` — Uptime, watchlist count
  - `/id` — Chat ID for configuration
  - `/help` / `/start` — Command list
- **Implementation**: Raw Telegram Bot API with long-polling (25s timeout) in background daemon thread.
- **Note**: `/add` restarts the bot process via `os.execv` to pick up the new stock immediately.

### 12. Self-Hosted Dashboard
- **Status**: Operational
- **Files**: `dashboard_gen.py` (616 lines), `cgi/watchlist_edit.py`
- **URL**: Port 8443, served by nginx
- **Description**: Static HTML dashboard regenerated every 15 minutes by systemd timer. Shows:
  - System health (status, uptime, memory, OOM count, watchdog status)
  - Market indices (India + Global)
  - Portfolio movers >3%
  - Alert volume chart (7-day bar chart)
  - AI spend chart (with daily target line)
  - Most active stocks (7-day)
  - Recent alerts feed
  - Watchlist management (add/remove forms)
- **Design**: Dark theme with light mode support. Uses CSS custom properties. Auto-refreshes every 3 minutes.
- **Note**: The watchlist edit forms POST to `/edit` handled by `cgi/watchlist_edit.py`, which uses the `app/store/watchlist.py` override layer (stored in `data/watchlist_overrides.json` to survive git pulls).

### 13. External Watchdog
- **Status**: Operational
- **Files**: `watchdog.py` (217 lines)
- **Schedule**: Systemd timer (presumably every 5-10 minutes)
- **Description**: Checks three things:
  1. Is `stockbot.service` active?
  2. Has `data/last_alert_time.json` been updated in the last 75 minutes?
  3. Have scheduled briefings been delivered on time?
- **Actions**: Restarts service on crash/hang; sends Telegram + Discord notification. Checks OOM kill in journalctl. Re-notification cooldown of 60 minutes.
- **Off window**: Midnight-6:30 AM IST (aligned with bot sleep).

### 14. Bulk/Block Deal Alerts
- **Status**: Operational
- **Files**: `app/fetchers/bulk_deals.py`, `app/scheduler/hybrid_runner.py` (L576-618)
- **Description**: NSE bulk and block deals for watchlist symbols. Formatted as standalone alerts (not AI-analyzed). Deduplication via title-level dedup.

### 15. Insider Trading Alerts
- **Status**: Operational
- **Files**: `app/fetchers/insider_trading.py`, `app/scheduler/hybrid_runner.py` (L624-654)
- **Description**: NSE insider trading disclosures for watchlist symbols. Formatted alerts with transaction details. Deduplication via title-level dedup.

### 16. Heartbeat / Status Notifications
- **Status**: Operational
- **Files**: `app/scheduler/hybrid_runner.py` (L963-978), `main.py` (L40-73)
- **Description**: If no alerts have been sent for 1 hour, a "bot is running, no updates" message is sent. Start/stop notifications on process start/SIGTERM/SIGINT.

## Feature Status Summary

| # | Feature | Status |
|---|---------|--------|
| 1 | Real-time news alerts | Operational |
| 2 | Indian EOD briefing | Operational |
| 3 | Global morning briefing | Operational |
| 4 | Portfolio heatmaps | Operational |
| 5 | Weekly performance summary | Operational |
| 6 | Weekly dividend digest | Operational |
| 7 | Morning movers digest | Operational |
| 8 | FII/DII market flows | Operational |
| 9 | Alert statistics | Operational |
| 10 | Momentum/VIP tracking | Operational |
| 11 | Two-way Telegram bot | Operational |
| 12 | Self-hosted dashboard | Operational |
| 13 | External watchdog | Operational |
| 14 | Bulk/block deal alerts | Operational |
| 15 | Insider trading alerts | Operational |
| 16 | Heartbeat notifications | Operational |

All 16 identified features are operational. No features are classified as Partial, Broken, or Missing — the system is mature and battle-tested after months of production use with iterative fixes documented in the codebase.
