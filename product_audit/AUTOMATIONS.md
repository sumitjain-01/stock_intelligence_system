# Automations — Portfolio Radar

Every scheduled job, timer, and automated workflow in the system.

## Process Model

The system runs as multiple processes coordinated by systemd:

1. **Main process** (`stockbot.service`) — long-running, hosts APScheduler + Telegram command handler
2. **Briefing runners** (`stockbot-brief-*.timer`) — short-lived, run one briefing and exit
3. **Watchdog** (`stockbot-watchdog.timer`) — short-lived, checks health and exits
4. **Dashboard generator** (systemd timer) — short-lived, regenerates HTML and exits

## APScheduler Jobs (inside main process)

Configured in `app/scheduler/hybrid_runner.py` L994-1077.

| Job | Schedule | Timezone | Function | File:Line |
|-----|----------|----------|----------|-----------|
| Pipeline (weekday) | Every 15 min, Mon-Fri | IST | `run_pipeline()` | `hybrid_runner.py:1006` |
| Pipeline (weekend) | Every 60 min, Sat-Sun | IST | `run_pipeline()` | `hybrid_runner.py:1014` |
| India Heatmap | 4:00 PM, Mon-Fri | IST | `send_india_heatmap()` | `hybrid_runner.py:1022` |
| Global Heatmap | 6:40 AM, Mon-Sat | IST | `send_global_heatmap()` | `hybrid_runner.py:1030` |
| Alert Stats | 10:00 AM, day 1 & 15 | IST | `send_alert_stats()` | `hybrid_runner.py:1038` |
| Weekly Summary | 5:00 PM, Saturday | IST | `send_weekly_summary()` | `hybrid_runner.py:1046` |

### Pipeline Internal Scheduling

The pipeline itself (`run_pipeline()`) contains sub-scheduling logic — not every source runs on every cycle:

| Region/Source | Cooldown | Active Window | File:Line |
|---------------|----------|---------------|-----------|
| Indian stocks | 15 min (market hrs 9-4 PM), 30 min (off-hours) | 6:30 AM - midnight IST | `hybrid_runner.py:188-239` |
| Global stocks | 30 min always | 6:30 AM - midnight IST | `hybrid_runner.py:188-239` |
| Bulk/Block deals | Every Indian cycle | Same as Indian | `hybrid_runner.py:576-618` |
| Insider trading | Every Indian cycle | Same as Indian | `hybrid_runner.py:624-654` |
| SEC filings | Every global cycle | Same as global | `hybrid_runner.py:880-938` |
| FII/DII | Once daily after 7:30 PM IST | Weekdays | `hybrid_runner.py:945-959` |
| Morning digest | Once daily at/after 10 AM IST | Weekdays | `hybrid_runner.py:386-406` |
| Heartbeat | If no alert in 60 min | Always (during active window) | `hybrid_runner.py:963-978` |

### Night Sleep

The pipeline skips all work between midnight and 6:30 AM IST (`hybrid_runner.py:195-200`). APScheduler still fires, but `run_pipeline()` returns immediately.

## Systemd Timers (separate processes)

| Timer | Schedule | Command | Purpose | Status File |
|-------|----------|---------|---------|-------------|
| `stockbot-brief-india` | Weekdays 6:00 PM IST | `python run_briefing.py india` | EOD India briefing | `data/briefing_last_run.json` |
| `stockbot-brief-global` | Weekdays 7:30 AM IST | `python run_briefing.py global` | Morning global briefing | `data/briefing_last_run.json` |
| `stockbot-brief-dividend` | Friday 5:00 PM IST | `python run_briefing.py dividend` | Weekly dividend digest | `data/briefing_last_run.json` |
| `stockbot-watchdog` | Every ~5 min | `python watchdog.py` | Health check + restart | `data/watchdog_state.json` |
| Dashboard timer | Every 15 min | `python dashboard_gen.py` | Regenerate HTML dashboard | Writes `/var/www/botdash/index.html` |

### Why Briefings Use Systemd Timers

Briefings were moved out of APScheduler because the 1 GB/single-CPU server caused APScheduler competition — the briefing synthesis (GPT-4.1 call) would block the pipeline's next scheduled run. Systemd timers run briefings as separate short-lived processes that don't compete with the main loop (`briefing_runner.py` L1-20 comments).

## Watchdog Logic

File: `watchdog.py` (217 lines)

The watchdog runs as a separate systemd timer and checks three conditions:

1. **Service alive**: Is `stockbot.service` active? (`systemctl is-active`)
2. **Pipeline running**: Has `data/last_alert_time.json` been updated in the last 75 minutes?
3. **Briefings delivered**: Have scheduled briefings run successfully? (checks `data/briefing_last_run.json`)

**Actions on failure**:
- Restarts `stockbot.service` via `systemctl restart`
- Checks `journalctl` for OOM kill markers
- Sends alert to Telegram + Discord
- 60-minute re-notification cooldown (`data/watchdog_state.json`)

**Off window**: Midnight-6:30 AM IST — watchdog exits without checking.

## Deployment Automation

### `deploy-to-server.sh` (primary)
1. `git push origin main`
2. SSH to server, run `deploy.sh`
3. Server's `deploy.sh`: `git pull` + `systemctl restart stockbot`

### `deploy.sh` (legacy)
- SCP files to server + `pkill` restart
- Uses `pkill` instead of `systemctl` — contradicts project instructions
- Should not be used directly

## Once-Per-Day Gates

Several features use marker files to ensure they run only once per day:

| Feature | Marker File | Reset | File:Line |
|---------|-------------|-------|-----------|
| Morning digest | `data/morning_digest_sent.json` | New date string | `morning_digest.py:39-47` |
| FII/DII | `data/fii_dii_sent.json` | New date string | `fii_dii.py:59-67` |

## Failure Handling Summary

| Component | On Failure | Recovery |
|-----------|-----------|----------|
| Pipeline cycle | Logged, next cycle retries | Automatic (APScheduler fires again) |
| OpenAI API (analysis) | 4 retries with exponential backoff (5s base) | Skips article after 4 failures |
| OpenAI API (briefing) | Single attempt, falls back to raw title listing | Graceful degradation |
| OpenAI API (embedding) | Fails open — article passes dedup | Permissive (may send duplicate) |
| Telegram send | 2 retries | HTML parse error fallback to plain text |
| Discord send | 3 retries | Independent of Telegram |
| NSE API | 3 retries with randomized delay | Session refresh on next cycle |
| Google News | Retry once with 3s delay on empty results | Skips stock for this cycle |
| SEC EDGAR | Single attempt per stock | Retried next cycle |
| Main process crash | Watchdog detects within ~5 min | `systemctl restart stockbot` |
| OOM kill | Watchdog detects via journalctl | Restart + Telegram notification |
| Briefing failure | Recorded in `briefing_last_run.json` | Watchdog alerts owner |
