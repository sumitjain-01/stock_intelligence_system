# Data Model — Portfolio Radar

All state is stored in flat files (JSON and CSV) under the project root and `data/` directory. There is no database.

## Watchlist Files

### `indian_watchlist.csv`
- **Path**: Project root
- **Git tracked**: Yes
- **Records**: 99 rows (+ header)
- **Schema**: `name, BSE Code, symbol, exchange`
- **Example**: `Dixon Technologies (India) Ltd., 540699, DIXON, BSE`
- **Written by**: Manual edits + `/add` command in `command_handler.py` (writes CSV directly)
- **Read by**: `hybrid_runner.py`, `briefing_runner.py`, `heatmap.py`, `dividend_digest.py`, `command_handler.py`, `dashboard_gen.py`
- **Override layer**: `data/watchlist_overrides.json` (see below) — dashboard edits stored separately to survive `git pull`

### `global_watchlist.csv`
- **Path**: Project root
- **Git tracked**: Yes
- **Records**: 52 rows (+ header)
- **Schema**: `symbol, exchange, name, sheet, priority, search_alias`
- **Example**: `CRK, UNKNOWN, Comstock Resources Inc, International Stocks, 0,`
- **Priority**: `1` = VIP stock (extra search queries, relaxed filters)
- **search_alias**: Pipe-separated additional Google News search queries
- **Read by**: `hybrid_runner.py`, `briefing_runner.py`, `heatmap.py`

### `data/watchlist_overrides.json`
- **Path**: `data/watchlist_overrides.json`
- **Git tracked**: No (gitignored)
- **Schema**: `{"added": [{"name", "bse_code", "symbol"}], "removed": ["bse_code"]}`
- **Purpose**: Dashboard-originated watchlist edits that survive git pulls. Merged at load time by `app/store/watchlist.py`.
- **Written by**: `watchlist.py` (add_stock, remove_stock) via dashboard CGI
- **Read by**: `watchlist.py` (load_indian_watchlist)

## State Files

### `data/seen_news.json`
- **Purpose**: Title-level and PDF-link-level deduplication
- **Schema**: `{"normalized_title": timestamp, "pdf::url": timestamp, ...}`
- **Retention**: 30 days (pruned on each check)
- **Written by**: `app/filters/duplicate_detector.py` (L57-85)
- **Read by**: Same file — `is_duplicate()` both checks and marks
- **Thread safety**: `threading.Lock`
- **Atomic writes**: tmp + `os.replace`
- **CRITICAL**: Never clear this file — causes full spam flood in Telegram

### `data/sent_alerts.json`
- **Purpose**: Records every alert actually sent, keyed by IST date
- **Schema**: `{"YYYY-MM-DD": [{"stock", "title", "summary", "source", "link", "region", "price", "change_pct", "ts"}]}`
- **Retention**: 35 days (`KEEP_DAYS`)
- **Written by**: `app/store/sent_alerts.py` (L50-73) — called after every successful alert send
- **Read by**: `briefing_runner.py` (EOD/morning briefs), `alert_stats.py` (monthly stats), `dashboard_gen.py` (activity panel), `hybrid_runner.py` (daily count per stock)
- **Thread safety**: `threading.Lock`
- **Atomic writes**: tmp + `os.replace`

### `data/story_embeddings.json`
- **Purpose**: Semantic story deduplication — stores OpenAI embeddings of sent article titles
- **Schema**: `{"stock_name": [{"title": "...", "emb": [float...], "ts": epoch}]}`
- **Retention**: 22 hours (`WINDOW_HOURS`) — pruned on each access
- **Written by**: `app/filters/story_dedup.py` (L142-165)
- **Read by**: Same file — `is_same_story()` checks, `record_sent_story()` stores
- **Thread safety**: `threading.Lock`
- **Size concern**: Each embedding is 1536 floats; with 22-hour window and ~50 stocks/day this stays small

### `data/last_alert_time.json`
- **Purpose**: Heartbeat tracking — when was the last alert or heartbeat sent
- **Schema**: `{"ts": epoch_float}`
- **Written by**: `hybrid_runner.py` (L183-185) after any alert or heartbeat
- **Read by**: `hybrid_runner.py` (heartbeat check), `watchdog.py` (liveness check), `dashboard_gen.py`

### `data/region_last_run.json`
- **Purpose**: Tracks when each region (India, Global) last ran, for cooldown logic
- **Schema**: `{"india": epoch_float, "global": epoch_float}`
- **Written by**: `hybrid_runner.py` (L658, L938)
- **Read by**: `hybrid_runner.py` (L205-210)

### `data/daily_alert_caps.json`
- **Purpose**: Per-stock daily alert count (used for tracking, not hard capping)
- **Schema**: `{"date": "YYYY-MM-DD", "counts": {"stock_name": int}}`
- **Written by**: `app/filters/duplicate_detector.py` (L102-108)
- **Read by**: Same file — but `increment_daily_alert_count()` appears unused in the pipeline

### `data/morning_digest_sent.json`
- **Purpose**: Once-per-day gate for morning movers digest
- **Schema**: `{"date": "YYYY-MM-DD"}`
- **Written by**: `app/fetchers/morning_digest.py` (L39-47)

### `data/fii_dii_sent.json`
- **Purpose**: Once-per-day gate for FII/DII digest
- **Schema**: `{"date": "YYYY-MM-DD"}`
- **Written by**: `app/fetchers/fii_dii.py` (L59-67)

### `data/sent_dividends.json`
- **Purpose**: Deduplication log for dividend digest — prevents same dividend from being sent twice
- **Schema**: `{"symbol|subject|rec_date": {"sent_at": "YYYY-MM-DD HH:MM", "company": "...", "amount": "..."}}`
- **Retention**: 120 days
- **Written by**: `app/scheduler/dividend_digest.py` (L153-160)

### `data/openai_cost.json`
- **Purpose**: Cache of OpenAI billing API response
- **Schema**: `{"daily": [{"date", "usd", "inr"}], "today_usd", "mtd_usd", "live": bool, "fetched_at": "..."}`
- **Written by**: `app/fetchers/openai_cost.py` (L50-58)
- **Read by**: Same file (fallback when API unavailable), `dashboard_gen.py`

### `data/sec_ticker_cik.json`
- **Purpose**: SEC EDGAR ticker-to-CIK mapping cache
- **Schema**: `{"TICKER": "0000123456", ...}`
- **Retention**: 24 hours (refreshed daily)
- **Written by**: `app/fetchers/sec_filings.py` (L59-93)

### `data/briefing_last_run.json`
- **Purpose**: Tracks last successful run of each briefing type (for watchdog)
- **Schema**: `{"india": {"at": ISO_datetime, "ok": bool, "error": ""}, "global": {...}, "dividend": {...}}`
- **Written by**: `run_briefing.py` (L36-55)
- **Read by**: `watchdog.py` (L100-125)

### `data/watchdog_state.json`
- **Purpose**: Watchdog re-notification cooldown
- **Schema**: `{"notified_at": epoch_float}`
- **Written by**: `watchdog.py` (L174-178)

### `data/bot.pid`
- **Purpose**: PID lock to prevent duplicate instances
- **Schema**: Plain text integer
- **Written by**: `main.py` (L31)
- **Cleaned up**: `atexit` handler

## Output Files

### `/var/www/botdash/index.html`
- **Purpose**: Self-hosted dashboard
- **Written by**: `dashboard_gen.py` (L607-611) — atomic tmp + `os.replace`
- **Served by**: nginx on port 8443

### `logs/output.log`
- **Purpose**: Stdout/stderr capture
- **Written by**: Shell redirect in `deploy.sh` / systemd journal

## Configuration

### `.env`
- **Git tracked**: No
- **Contains**: `OPENAI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `DISCORD_WEBHOOK_INDIA`, `DISCORD_WEBHOOK_INTERNATIONAL`, `OPENAI_ADMIN_KEY`, and legacy `ANTHROPIC_API_KEY`, `GROQ_API_KEY` keys
- **Managed**: Claude handles .env changes on Oracle server directly via SSH

## Data Integrity Notes

1. **Atomic writes**: All critical JSON files use tmp + `os.replace()` pattern — no half-written files
2. **Thread safety**: `seen_news.json` and `sent_alerts.json` use `threading.Lock`
3. **Pruning**: Most stores have TTL-based pruning (30 days for seen_news, 35 for alerts, 22 hours for embeddings, 120 days for dividends)
4. **No backups**: No automated backup of data files. Loss of `seen_news.json` causes alert spam; loss of `sent_alerts.json` causes re-fetching in next briefing.
5. **File-level locking only**: No cross-process locking — the pipeline, briefing scripts, and watchdog could theoretically race on shared JSON files, but in practice their schedules don't overlap.
