# Architecture — Portfolio Radar

## Tech Stack

| Layer | Technology | Version / Notes |
|-------|-----------|-----------------|
| Language | Python 3 | No version pinned in repo |
| AI | OpenAI GPT-4.1 | News analysis, briefing synthesis |
| AI (embeddings) | OpenAI text-embedding-3-small | Semantic story dedup |
| Scheduling | APScheduler 3.11.2 | BlockingScheduler for main pipeline |
| PDF parsing | pdfplumber | With flush_cache() leak fix |
| HTML parsing | BeautifulSoup 4.14.3 | Article text extraction |
| Data | pandas 2.3.3 | Watchlist CSV loading |
| RSS | feedparser 6.0.12 | Google News and financial RSS |
| Image gen | Pillow (PIL) | Heatmap PNG generation |
| HTTP | requests | All API calls |
| Telegram | Raw Bot API via requests | Through Tor SOCKS5 proxy |
| Discord | Webhook API via requests | Two channels (India, International) |
| Config | python-dotenv 1.2.2 | .env file for secrets |
| Fuzzy match | rapidfuzz | Listed in requirements, not observed in use |
| Server | Oracle Cloud ARM (1 GB) | Ubuntu, systemd, nginx |
| Proxy | Tor (local port 9050) | Telegram traffic only |

## System Architecture Diagram

```mermaid
graph TB
    subgraph "Oracle Cloud Server (1 GB ARM)"
        subgraph "Main Process: stockbot.service"
            MAIN[main.py] --> SCHED[APScheduler<br/>BlockingScheduler]
            MAIN --> CMD[Command Handler<br/>Background Thread]
            
            SCHED --> PIPE[run_pipeline<br/>hybrid_runner.py]
            SCHED --> HEAT_I[India Heatmap<br/>4 PM IST]
            SCHED --> HEAT_G[Global Heatmap<br/>6:40 AM IST]
            SCHED --> STATS[Alert Stats<br/>1st & 15th]
            SCHED --> WEEKLY[Weekly Summary<br/>Sat 5 PM]
        end
        
        subgraph "Systemd Timers (separate processes)"
            BRIEF_I[run_briefing.py india<br/>6 PM IST]
            BRIEF_G[run_briefing.py global<br/>7:30 AM IST]
            BRIEF_D[run_briefing.py dividend<br/>Fri 5 PM IST]
            WATCH[watchdog.py<br/>every 5 min]
            DASH[dashboard_gen.py<br/>every 15 min]
        end
        
        subgraph "Data Layer (JSON files)"
            SEEN[seen_news.json]
            ALERTS[sent_alerts.json]
            EMBEDS[story_embeddings.json]
            REGION[region_last_run.json]
            CAPS[daily_alert_caps.json]
            SENT_DIV[sent_dividends.json]
            COST_CACHE[openai_cost.json]
        end
        
        NGINX[nginx :8443] --> DASHHTML[/var/www/botdash/index.html]
    end
    
    subgraph "News Sources"
        GNEWS[Google News RSS]
        NSE[NSE India API]
        RSS_SRC[Financial RSS<br/>ET, Livemint]
        SEC[SEC EDGAR]
        YAHOO[Yahoo Finance]
    end
    
    subgraph "Delivery"
        TG[Telegram Bot API]
        DC_I[Discord #india-stocks]
        DC_G[Discord #international]
    end
    
    PIPE --> GNEWS
    PIPE --> NSE
    PIPE --> RSS_SRC
    PIPE --> SEC
    PIPE --> YAHOO
    
    PIPE --> AI[OpenAI GPT-4.1]
    PIPE --> DEDUP[Semantic Dedup<br/>Embeddings API]
    
    PIPE --> TOR[Tor SOCKS5<br/>:9050]
    TOR --> TG
    PIPE --> DC_I
    PIPE --> DC_G
    
    BRIEF_I --> AI
    BRIEF_G --> AI
    
    HEAT_I --> YAHOO
    HEAT_G --> YAHOO
    
    DASH --> DASHHTML
    WATCH --> PIPE
```

## Component Map

### Entry Points

| File | Role | Invoked By |
|------|------|-----------|
| `main.py` (L1-85) | Entry point: PID lock, startup notification, starts command handler + scheduler | `systemd stockbot.service` |
| `run_briefing.py` (L1-87) | Runs one briefing (india/global/dividend) and exits | `systemd stockbot-brief-*.timer` |
| `watchdog.py` (L1-217) | External liveness check, restarts service on failure, alerts on missed briefings | `systemd stockbot-watchdog.timer` |
| `dashboard_gen.py` (L1-616) | Generates static HTML dashboard, writes to `/var/www/botdash/index.html` | `systemd timer (every 15 min)` |

### Scheduler & Pipeline

| File | Role |
|------|------|
| `app/scheduler/hybrid_runner.py` (1077 lines) | Central pipeline: fetches, filters, analyzes, sends alerts. Contains APScheduler setup, watchlist loading, Indian/global stock processing, SEC filings, bulk/block deals, insider trading, FII/DII, morning digest, heartbeat. |
| `app/scheduler/briefing_runner.py` (350 lines) | EOD India (6 PM) and global morning (7:30 AM) briefings. Reuses day's sent alerts or re-fetches. Includes in-process scheduler (no longer used — systemd timers instead). |
| `app/scheduler/dividend_digest.py` (199 lines) | Weekly dividend round-up from NSE corporate actions API. Deduplicates against persistent log. |

### Fetchers (Data Sources)

| File | Source | Status |
|------|--------|--------|
| `app/fetchers/google_news.py` (67 lines) | Google News RSS search | Operational |
| `app/fetchers/gnews_decoder.py` (77 lines) | Decodes Google News redirect URLs to real publisher URLs | Operational (~50% success) |
| `app/fetchers/nse_filings.py` (187 lines) | NSE India corporate announcements API | Operational |
| `app/fetchers/rss_news.py` (199 lines) | Financial RSS (ET, Livemint) + Twitter via Google News | Operational |
| `app/fetchers/sec_filings.py` (185 lines) | SEC EDGAR filings (8-K, 10-Q, 10-K, 6-K, 20-F) | Operational |
| `app/fetchers/corporate_actions.py` (355 lines) | BSE corporate actions, financial results, price fetchers (NSE + BSE) | Partial (BSE blocked, NSE price works) |
| `app/fetchers/bse_filings.py` (341 lines) | BSE India filings API | Dead (IP blocked Sep 2026) |
| `app/fetchers/bse_results.py` (42 lines) | BSE financial results | Dead (IP blocked) |
| `app/fetchers/bulk_deals.py` (137 lines) | NSE bulk and block deals | Operational |
| `app/fetchers/insider_trading.py` (190 lines) | NSE insider trading disclosures | Operational |
| `app/fetchers/global_movers.py` (155 lines) | Yahoo Finance price movers (Indian + global, >3%) | Operational |
| `app/fetchers/heatmap.py` (612 lines) | Portfolio heatmap image generation + sending (Telegram + Discord) | Operational |
| `app/fetchers/indices.py` (102 lines) | Market index levels via Yahoo Finance | Operational |
| `app/fetchers/fii_dii.py` (178 lines) | NSE FII/DII daily equity flow data | Operational |
| `app/fetchers/morning_digest.py` (107 lines) | Morning movers digest formatting + once-per-day gate | Operational |
| `app/fetchers/alert_stats.py` (159 lines) | Monthly alert statistics with AI cost tracking | Operational |
| `app/fetchers/openai_cost.py` (116 lines) | OpenAI billing API for actual spend tracking | Operational |

### Filters

| File | Role |
|------|------|
| `app/filters/source_filter.py` (173 lines) | Keyword-based high-signal detection + global block list |
| `app/filters/materiality_filter.py` (230 lines) | BSE filing pattern always-pass + high/low signal classification |
| `app/filters/duplicate_detector.py` (132 lines) | Title-level + PDF-link-level dedup with 30-day TTL |
| `app/filters/story_dedup.py` (165 lines) | Semantic embedding-based dedup (cosine similarity, 22-hour window) |
| `app/filters/freshness_filter.py` (34 lines) | Age check for articles (configurable threshold) |
| `app/filters/stock_matcher.py` (100 lines) | Matches headlines to watchlist stocks by name/ticker |

### AI

| File | Role |
|------|------|
| `app/ai/news_analyzer.py` (364 lines) | GPT-4.1 news analysis with 3-format system prompt (concall, results, general). Article fetching, HTML-to-discord conversion. |
| `app/ai/briefing_synthesizer.py` (147 lines) | GPT-4.1 briefing synthesis for EOD/morning digests. Single-call with structured output rules. |
| `app/ai/pdf_parser.py` (269 lines) | pdfplumber PDF text extraction with financial table detection and markdown rendering. Memory leak fix (flush_cache). |

### Store

| File | Role |
|------|------|
| `app/store/sent_alerts.py` (133 lines) | Records every sent alert by IST date. 35-day retention. Thread-safe, atomic writes. |
| `app/store/watchlist.py` (113 lines) | Indian watchlist loader with dashboard override layer (added/removed stocks survive git pulls). |

### Telegram

| File | Role |
|------|------|
| `app/telegram/bot_sender.py` (188 lines) | Sync HTTP sender for Telegram (via Tor) and Discord. Channel-routed (India vs International). HTML-to-Discord-markdown converter. |
| `app/telegram/command_handler.py` (581 lines) | Two-way Telegram bot with long-polling. Commands: /price, /prices, /news, /watchlist, /add, /remove, /status, /help. |

### Deployment

| File | Role |
|------|------|
| `deploy-to-server.sh` | Git push + SSH to server's deploy.sh |
| `deploy.sh` | SCP files + pkill/restart (older script, uses pkill not systemctl) |

### Data Files

| File | Role |
|------|------|
| `indian_watchlist.csv` | 99 Indian stocks (name, BSE Code, symbol, exchange) |
| `global_watchlist.csv` | 52 global stocks (symbol, exchange, name, sheet, priority, search_alias) |
| `.env` | API keys, bot tokens, webhook URLs (not committed) |
| `.env.example` | Template for .env |

## Data Flow Summary

```
Sources (Google News, NSE, RSS, SEC, Yahoo)
    |
    v
Fetchers (concurrent ThreadPoolExecutor, 4-10 workers)
    |
    v
Matchers (stock_matcher.py: name/ticker matching)
    |
    v
Filters (freshness -> signal quality -> title dedup -> semantic dedup -> junk regex)
    |
    v
AI Analysis (OpenAI GPT-4.1: article text + PDF text -> structured summary)
    |
    v
Post-AI Filter (compliance noise removal)
    |
    v
Delivery (Telegram via Tor + Discord webhooks, channel-routed)
    |
    v
Recording (sent_alerts.json for briefings + stats)
```
