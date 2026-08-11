# Stock Intelligence System — *Portfolio Radar*

> An always-on, AI-assisted market surveillance bot that watches a personal watchlist of Indian and global stocks, reads exchange filings and news the moment they appear, summarises what actually matters with an LLM, and pushes clean, de-duplicated alerts to Telegram and Discord — plus twice-daily written briefings, a live self-hosted dashboard, and an external watchdog that keeps the whole thing alive on a 1 GB server.

**Internal name:** *Portfolio Radar* (the name that appears in every Telegram/Discord message).
**Language:** Python 3 · **Runtime:** a single long-lived process on an Oracle Cloud VM, driven by APScheduler + systemd timers.
**Repository:** `github.com/sumitjain-01/stock_intelligence_system`

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Product Features](#2-product-features)
3. [Technology Stack](#3-technology-stack)
4. [System Architecture](#4-system-architecture)
5. [Repository / Folder Structure](#5-repository--folder-structure)
6. [Internal Working](#6-internal-working)
7. [AI Bots / AI Agents](#7-ai-bots--ai-agents)
8. [AI Architecture and Implementation](#8-ai-architecture-and-implementation)
9. [Interfaces & "API" Surface](#9-interfaces--api-surface)
10. [Data & State Architecture](#10-data--state-architecture)
11. [Authentication & Authorization](#11-authentication--authorization)
12. [Important User Flows](#12-important-user-flows)
13. [External Integrations](#13-external-integrations)
14. [Security](#14-security)
15. [Error Handling & Reliability](#15-error-handling--reliability)
16. [Performance & Scalability](#16-performance--scalability)
17. [Environment Configuration](#17-environment-configuration)
18. [Local Development Setup](#18-local-development-setup)
19. [Deployment Architecture](#19-deployment-architecture)
20. [Testing](#20-testing)
21. [Technical Design Decisions](#21-technical-design-decisions)
22. [Future Improvements](#22-future-improvements)
23. [Complete End-to-End Architecture](#23-complete-end-to-end-architecture)

---

## 1. Project Overview

**Portfolio Radar** is a personal market-intelligence system. It continuously monitors a fixed watchlist of stocks — ~99 Indian companies (tracked by BSE code + NSE symbol) and ~47 global companies (tracked by ticker) — and turns the firehose of exchange filings, corporate actions, deal disclosures, insider trades and news into a small number of high-signal, human-readable alerts delivered straight to the owner's phone.

### The problem it solves

An active investor cannot watch BSE announcements, NSE deal archives, SEC EDGAR, and dozens of news feeds all day. The raw material is:

- **High-volume** — BSE alone publishes ~1,500 filings on a busy day.
- **Low-signal-density** — most filings are routine compliance notices.
- **Hard to read** — a quarterly-results PDF states numbers in Lakhs/Millions with OCR noise, and the market interpretation is left to the reader.
- **Repetitive** — one real event (e.g. an earnings beat) spawns 10+ near-identical articles.

Portfolio Radar collapses all of that into: *"here is what happened to a stock you own, what the numbers are (converted to Crores), and whether it reads bullish/bearish/neutral — once, without repeats."*

### Who it is for

A single power user (the owner) and a small set of subscribers on the same Telegram channel / Discord server. It is **not** a multi-tenant SaaS — there is no user database, no login, no per-user watchlists. The watchlist is global to the deployment.

### Main use cases

- **Real-time portfolio alerts** — filings, results, orders, M&A, dividends, big price moves.
- **Morning + evening briefings** — an AI-synthesised digest of the day so you can catch up in 60 seconds.
- **On-demand queries** — DM the bot `/price IRCTC`, `/news GRAPHITE`, `/watchlist` and get an answer.
- **Operational visibility** — a live dashboard showing bot health, alert volume, AI spend and market data.

### Key capabilities

- Multi-source ingestion (BSE, NSE, SEC EDGAR, Google News, Indian financial RSS, Yahoo Finance).
- LLM summarisation with strict "never invent a number" guardrails and unit conversion.
- Three-layer de-duplication: exact title, PDF-link, and **semantic** (embedding cosine similarity).
- Two-way Telegram command bot.
- Self-healing operations (PID lock, memory-leak fix, external watchdog, systemd auto-restart).

### What makes it technically interesting

- **Runs the LLM as an analyst, not a chatbot** — a ~140-line system prompt encodes real domain rules (Lakhs→Crores conversion, Standalone vs Consolidated selection, OCR number repair, BSE 5-column results layout).
- **Semantic dedup with embeddings** to suppress rewrites of the same story while letting genuinely new stories through — with an empirically-tuned similarity threshold.
- **Hard-won reliability engineering** on a tiny box: a diagnosed pdfplumber memory leak, an APScheduler misfire-grace bug, and an out-of-process watchdog, all documented in-code.

---

## 2. Product Features

### 2.1 Real-time stock alerts (the core loop)

- **What it does:** Every 15 minutes on weekdays (hourly on weekends) it fetches all sources, matches them to the watchlist, filters for signal, summarises with an LLM, and sends an alert.
- **Why it exists:** So the owner never has to watch the exchanges themselves.
- **How the user interacts:** Passively — alerts arrive in Telegram (and are mirrored to Discord).
- **What happens internally:** `run_pipeline()` in `app/scheduler/hybrid_runner.py` orchestrates fetch → match → filter → dedup → analyze → send → record.
- **Modules involved:** all `app/fetchers/*`, all `app/filters/*`, `app/ai/news_analyzer.py`, `app/telegram/bot_sender.py`, `app/store/sent_alerts.py`.
- **Data flow:** filing/article → matched to a watchlist stock → high-signal check → dedup check → LLM summary → formatted HTML → Telegram/Discord → recorded to `data/sent_alerts.json`.

### 2.2 Indian equity coverage

Per watchlist stock, matched by **BSE code** (filings) or **NSE symbol/name** (news):

- **BSE filings** (`bse_filings.py`) — corporate announcements.
- **Corporate actions** (`corporate_actions.py`) — dividends, splits, bonuses, buybacks.
- **BSE financial results** (`corporate_actions.py::fetch_bse_financial_results`) — quarterly/annual results, PDF parsed.
- **Bulk & block deals** (`bulk_deals.py`) — from NSE archive CSVs.
- **Insider trading** (`insider_trading.py`) — SEBI PIT disclosures via NSE.
- **Indian RSS news** (`rss_news.py`) — Moneycontrol, Economic Times, ET Markets, Hindu BusinessLine.
- **Price movers** (`global_movers.py::fetch_indian_movers`) — any watchlist stock moving >3% intraday (via Yahoo).

### 2.3 Global equity coverage

- **Google News** (`google_news.py`) per stock name, fetched concurrently (ThreadPool, 10 workers) with a retry pass for stocks that returned zero articles.
- **SEC EDGAR filings** (`sec_filings.py`) — 8-K, 10-Q, 10-K, 6-K, 20-F for US-listed names + ADRs.
- **Global price movers** (`global_movers.py`) — Yahoo Finance, >3% up or down.
- **VIP stocks** — flagged `priority=1` in the CSV; get multiple targeted searches (`search_alias`, `|`-separated), higher article caps, and looser freshness windows.

### 2.4 Daily digests & pulse messages

- **Morning movers digest** (`morning_digest.py`) — once per weekday at/after 10:00 AM IST, all stocks that moved >3%.
- **FII/DII "Market Pulse"** (`fii_dii.py`) — once per day after ~5:30 PM IST, foreign vs domestic institutional flows from NSE.

### 2.5 AI-synthesised briefings

- **🇮🇳 India Closing Brief** — weekdays 18:00 IST.
- **🌍 Global Overnight Brief** — weekdays 07:30 IST.
- **💰 Weekly Dividend Digest** — Fridays 17:00 IST.
- Built from the day's *own sent alerts* (not a re-fetch), with exact index levels prepended by Python and the narrative written by the LLM. See [§7](#7-ai-bots--ai-agents).

### 2.6 Two-way Telegram command bot

DM the bot to query it live (`app/telegram/command_handler.py`):

| Command | Action |
|---|---|
| `/price IRCTC` / `/price 542830` | Live price by NSE symbol or BSE code |
| `/prices` | Prices for the entire Indian watchlist |
| `/news GRAPHITE` | Latest BSE filings for a stock |
| `/watchlist` (`/wl`) | Show all tracked stocks |
| `/add <Name> <BSE> <SYMBOL>` | Add a stock (triggers restart) |
| `/remove <query>` (`/rm`) | Remove a stock |
| `/status` | Uptime, watchlist counts, sources |
| `/id` | Return the chat's Telegram ID |
| `/help` (`/start`) | Command help |

### 2.7 Live self-hosted dashboard

`dashboard_gen.py` regenerates a static HTML page every 15 minutes (served by nginx). Shows bot health (uptime, RSS memory vs 600 MB cap, host free memory, OOM count), alert volume (7-day bar chart), **billed** AI spend vs a daily target, market indices, your >3% movers, most-active stocks, latest alerts, and a **watchlist editor** form (add/remove stocks) wired to a CGI endpoint.

### 2.8 Operational self-healing

- **Single-instance PID lock** (`main.py`) — refuses to start a second copy.
- **Hourly heartbeat** — a "still running, no news" message so silence never looks like a crash.
- **External watchdog** (`watchdog.py`) — a systemd timer that restarts the service on silence/death and reports missed briefings.
- **Startup/shutdown notifications** — Telegram messages on start and on SIGTERM/SIGINT.

---

## 3. Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| Language | **Python 3** | Entire codebase |
| Scheduling (in-process) | **APScheduler** (`BlockingScheduler`, `BackgroundScheduler`) | 15-min scan loop; legacy briefing scheduler |
| Scheduling (out-of-process) | **systemd timers** | Briefings, watchdog, dashboard regeneration |
| LLM — summaries/briefs | **OpenAI GPT-4.1** (Chat Completions REST) | News/filing analysis, briefings, dividend extraction |
| LLM — filing text/OCR context | **GPT-4o** context window (referenced in `pdf_parser.py`) | Large-context PDF text handling |
| Embeddings | **OpenAI `text-embedding-3-small`** | Semantic story de-duplication |
| HTTP | **requests** (sync), **aiohttp** (dep), **feedparser** | REST calls, RSS parsing |
| HTML/PDF parsing | **BeautifulSoup4**, **pdfplumber** | Article extraction, BSE/SEC filing text + tables |
| Fuzzy matching | **rapidfuzz** (dep) | Stock-name/title matching helpers |
| Data wrangling | **pandas** | Watchlist CSVs, records |
| Messaging | **Telegram Bot API**, **Discord webhooks** | Alert delivery + two-way commands |
| Anonymised transport | **Tor SOCKS5** (`127.0.0.1:9050`) | Route Telegram traffic around regional blocks |
| Config | **python-dotenv** | Secrets from `.env` |
| Web server | **nginx** + **fcgiwrap** (CGI) | Serve dashboard + watchlist-edit endpoint |
| Process mgmt | **systemd** (`stockbot.service`) | Keep the bot alive, auto-restart |
| Market data | **Yahoo Finance** chart endpoint | Prices, movers, index levels |
| Filings data | **BSE India API**, **NSE APIs/archives**, **SEC EDGAR API** | Source of record |
| News | **Google News RSS**, Indian financial RSS | Global + Indian news |
| Host | **Oracle Cloud** Ubuntu VM (~1 GB RAM) | Production runtime |

> **Not present** (do not assume): no SQL/NoSQL database, no Redis, no message queue, no web framework (Flask/Django/FastAPI), no ORM, no container/Docker config, no CI, and **no automated test framework** (there is one ad-hoc `__main__` test in `materiality_filter.py` and a manual `test_bse.py`). State is JSON files + CSVs on disk.

**AI provider note:** The repo's history references an OpenAI-vs-Claude A/B test and a `.env.example` still lists `ANTHROPIC_API_KEY`, but the current code path is **OpenAI-only** (`AI_PROVIDER = "openai"`, hard-coded `use = "openai"`). A Groq/Llama3 branch exists in `_call_ai()` but is gated behind an unset `GROQ_API_KEY` and is effectively dormant.

---

## 4. System Architecture

### 4.1 High-level

Portfolio Radar is a **single-process pipeline** with **out-of-process helpers**. There is no client/server split, no API gateway, and no request/response web app for the core product — the "clients" are Telegram and Discord.

```mermaid
flowchart TD
    subgraph Runtime["stockbot.service (single Python process)"]
        MAIN["main.py<br/>PID lock · signals · startup ping"]
        CMD["command_handler<br/>(daemon thread, long-poll)"]
        SCHED["APScheduler BlockingScheduler<br/>every 15 min"]
        PIPE["run_pipeline()<br/>fetch → filter → analyze → send"]
        MAIN --> CMD
        MAIN --> SCHED --> PIPE
    end

    subgraph Timers["systemd timers (separate short-lived processes)"]
        BRIEF["run_briefing.py<br/>india / global / dividend"]
        WD["watchdog.py"]
        DASH["dashboard_gen.py"]
    end

    subgraph Sources["External data sources"]
        BSE[BSE API]
        NSE[NSE APIs/archives]
        SEC[SEC EDGAR]
        GN[Google News RSS]
        RSS[Indian RSS]
        YH[Yahoo Finance]
    end

    subgraph AI["OpenAI"]
        GPT[GPT-4.1 chat]
        EMB[text-embedding-3-small]
    end

    subgraph State["On-disk state (data/*.json, *.csv)"]
        SENT[sent_alerts.json]
        SEEN[seen_news.json]
        STORY[story_embeddings.json]
        WL[watchlist CSVs + overrides]
    end

    subgraph Out["Delivery"]
        TG["Telegram (via Tor)"]
        DIS[Discord webhooks]
    end

    PIPE --> Sources
    PIPE --> AI
    PIPE --> State
    PIPE --> Out
    CMD <--> TG
    BRIEF --> AI --> Out
    BRIEF --> SENT
    WD --> TG
    DASH --> State
    DASH -->|writes /var/www/botdash| NGINX[nginx]
    CGI[cgi/watchlist_edit.py] --> WL
    NGINX --> CGI
```

### 4.2 Frontend architecture

There is no SPA/frontend framework. The only rendered UI is:

- **The dashboard** — a single static HTML file generated server-side by `dashboard_gen.py` (inline CSS, light/dark via `prefers-color-scheme`, auto-refresh every 3 min). Served by nginx behind basic auth.
- **The watchlist-edit response page** — HTML printed by the CGI script.

### 4.3 Backend architecture

The "backend" is the pipeline itself. `hybrid_runner.run_pipeline()` is a single async function executed by APScheduler. It calls synchronous fetchers (some wrapped in a `ThreadPoolExecutor` for concurrency) and `await`s the Telegram/Discord senders. Business logic lives in the `filters/`, `ai/`, and `store/` packages.

### 4.4 "API layer"

No inbound HTTP API for the product. Inbound surfaces are:

1. **Telegram long-polling** (`getUpdates`) → command handler.
2. **The CGI POST endpoint** (`/edit`) → watchlist mutations.

Everything else is **outbound** calls to third-party REST/RSS endpoints.

### 4.5 Data layer

Flat files under `data/` (JSON) and two CSVs in the repo root. See [§10](#10-data--state-architecture).

### 4.6 AI/agent architecture

Three distinct LLM "agents", each a stateless function with its own system prompt: the **News Analyst**, the **Briefing Synthesiser**, and the **Dividend Extractor**, plus an **embedding-based semantic dedup** component. See [§7](#7-ai-bots--ai-agents).

### 4.7 Background workers/jobs

| Job | Trigger | Process |
|---|---|---|
| Main scan | APScheduler cron, every 15 min (weekdays) | in the bot process |
| India EOD brief | systemd timer 18:00 IST | `run_briefing.py india` |
| Global morning brief | systemd timer 07:30 IST | `run_briefing.py global` |
| Weekly dividend digest | systemd timer Fri 17:00 IST | `run_briefing.py dividend` |
| Watchdog | systemd timer (periodic) | `watchdog.py` |
| Dashboard regen | systemd timer, every 15 min | `dashboard_gen.py` |

### 4.8 Communication between components

- Pipeline ↔ helpers communicate **only through shared JSON files on disk** (e.g. the pipeline writes `sent_alerts.json`; briefings read it). This is a deliberate decoupling so briefings survive bot restarts/OOM kills.
- No IPC, sockets, or queues between the processes.

---

## 5. Repository / Folder Structure

```
stock_intelligence_system/
├── main.py                       # Entrypoint: PID lock, signals, starts scheduler + command handler
├── run_briefing.py               # One-shot briefing runner (invoked by systemd timers)
├── watchdog.py                   # External liveness watchdog (systemd timer)
├── dashboard_gen.py              # Regenerates the static dashboard HTML
├── experiment_report.py          # Ad-hoc reporting script (scan-interval experiment)
├── clear_duplicates.py           # Utility: wipe seen_news cache (see WARNING below)
├── test_bse.py                   # Manual BSE connectivity check
├── indian_watchlist.csv          # 99 Indian stocks: name, BSE Code, symbol, exchange
├── global_watchlist.csv          # 47 global stocks: symbol, exchange, name, sheet, priority, search_alias
├── requirements.txt              # openai, python-telegram-bot, apscheduler, aiohttp, rapidfuzz, feedparser, python-dotenv, pandas
├── deploy.sh / deploy-to-server.sh   # Deploy scripts (scp/ssh + git push → server pull → restart)
├── setup_and_debug.sh            # One-shot env setup + smoke test
├── .env.example                  # Template for required secrets
│
├── app/
│   ├── fetchers/                 # One module per data source
│   │   ├── bse_filings.py            # BSE corporate announcements (+ ".0" scripcode fix)
│   │   ├── corporate_actions.py      # Dividends/splits/buybacks, BSE results, BSE & NSE live price
│   │   ├── bse_results.py            # (legacy) BSE results scrape
│   │   ├── bulk_deals.py             # NSE bulk + block deals (archive CSVs)
│   │   ├── insider_trading.py        # NSE SEBI-PIT insider disclosures
│   │   ├── sec_filings.py            # SEC EDGAR 8-K/10-Q/10-K/6-K/20-F (ticker→CIK)
│   │   ├── google_news.py            # Google News RSS per stock
│   │   ├── gnews_decoder.py          # Decode Google News redirect → real publisher URL
│   │   ├── rss_news.py               # Indian financial RSS (Moneycontrol/ET/…)
│   │   ├── global_movers.py          # Yahoo >3% movers (global + Indian)
│   │   ├── indices.py                # Index closing levels (Yahoo)
│   │   ├── fii_dii.py                # NSE FII/DII flows + daily gate
│   │   ├── morning_digest.py         # 10 AM movers digest + daily gate
│   │   └── openai_cost.py            # Billed OpenAI spend via admin key
│   │
│   ├── filters/                  # Decide what is worth sending
│   │   ├── stock_matcher.py          # Headline ↔ stock matching (name suffix strip + ticker case rule)
│   │   ├── materiality_filter.py     # is_high_signal(): BSE filings always pass; keyword signal
│   │   ├── source_filter.py          # Expanded high-signal keyword list + low-quality domains
│   │   ├── freshness_filter.py       # Age check (fails OPEN on unknown date)
│   │   ├── duplicate_detector.py     # Permanent title + PDF-link dedup (seen_news.json)
│   │   └── story_dedup.py            # Semantic (embedding) same-story suppression
│   │
│   ├── ai/
│   │   ├── news_analyzer.py          # The News Analyst agent (system prompt + GPT-4.1 + retries)
│   │   ├── briefing_synthesizer.py   # The Briefing Synthesiser agent
│   │   └── pdf_parser.py             # PDF/HTML text extraction + financial-table→markdown + leak fix
│   │
│   ├── scheduler/
│   │   ├── hybrid_runner.py          # run_pipeline() — the heart of the system
│   │   ├── briefing_runner.py        # Build/send the India + Global briefs
│   │   └── dividend_digest.py        # Weekly dividend extraction + digest
│   │
│   ├── store/
│   │   ├── sent_alerts.py            # Record every sent alert (feeds briefings + dashboard)
│   │   └── watchlist.py              # Watchlist loader with dashboard-overrides layer
│   │
│   └── telegram/
│       ├── bot_sender.py             # Telegram (via Tor) + Discord delivery, HTML→Discord markdown
│       └── command_handler.py        # Two-way command bot (long-poll daemon thread)
│
├── cgi/
│   └── watchlist_edit.py         # CGI endpoint behind the dashboard's add/remove form
│
├── data/    (gitignored)         # Runtime state: sent_alerts.json, seen_news.json, story_embeddings.json, *_sent.json, bot.pid, overrides
└── logs/    (gitignored)         # output.log
```

**Key inter-module relationships**

- `hybrid_runner.py` is the composition root — it imports every fetcher, filter, the AI analyst, the store, and the senders.
- `filters/` are pure functions (no I/O except the two dedup stores).
- `store/watchlist.py` is the *single source of truth* for the Indian watchlist: CSV + a gitignored overrides file so dashboard edits survive `git pull` deploys.
- `store/sent_alerts.py` is the bridge between the live pipeline and the briefings/dashboard — everything reads the day's sent alerts from here.

---

## 6. Internal Working

### 6.1 The main scan cycle (`run_pipeline`)

```text
APScheduler fires (every 15 min, weekdays)
        ↓
run_pipeline()  [app/scheduler/hybrid_runner.py]
        ↓
Load watchlists (Indian via overrides-aware loader; Global from CSV)
        ↓
FETCH  ── BSE filings ── Corporate actions ── BSE financial results ── Indian RSS
        ↓
SCAN price movers (Indian >3% via Yahoo, Global >3% via Yahoo)  → "hot" sets
        ↓
[10 AM gate] Morning movers digest → Telegram (combined) + Discord (split by region)
        ↓
For each INDIAN stock:
    match filings/actions/results by BSE code; match RSS by name/ticker
    for each matched update (cap: 5 if hot else 2):
        skip if duplicate results-alert · skip if is_duplicate() · skip if not is_high_signal() (unless hot)
        if PDF link → extract_pdf_text()  · fetch live price (BSE→NSE fallback)
        _send_alert() → analyze_news() (GPT-4.1) → format → send_india() → record_alert()
        ↓
Bulk & block deals → match by NSE symbol → dedup → price → send
        ↓
Insider trading (NSE PIT) → match by symbol → dedup → price → send
        ↓
For each GLOBAL stock (fetched concurrently, ThreadPool×10, + retry pass, + VIP multi-search):
    for each article (cap 10, or 20 for VIP/hot):
        require published date · freshness check · junk-pattern block
        is_duplicate() · is_same_story() (semantic)  → skip if either
        _send_alert() → analyze_news() → send_international() → record + record_sent_story()
        ↓
SEC EDGAR filings (US names) → dedup → extract filing text → send
        ↓
[after 5:30 PM gate] FII/DII daily pulse → send
        ↓
Heartbeat (if 0 alerts and >60 min silent) · log cycle duration (flag if >15 min)
```

### 6.2 Sending a single alert (`_send_alert`)

`hybrid_runner._send_alert()` is the shared path for every alert type:

1. Pick the channel by flag (`send_india` for 🇮🇳, `send_international` otherwise).
2. `analyze_news(...)` → the **News Analyst** LLM call (may fetch + read the article).
3. If the model returns `NOT_RELEVANT` or an empty summary → skip silently.
4. `format_telegram_alert(...)` builds the HTML message (stock, CMP line, AI summary, source, link).
5. `await _send(message)` → Telegram (via Tor) + Discord.
6. `record_alert(...)` → append to `data/sent_alerts.json` (feeds briefings and the dashboard).

### 6.3 Reading a filing PDF (`pdf_parser.extract_pdf_text`)

- Downloads the PDF with browser-like headers (BSE blocks bare clients; detects HTML error pages).
- Iterates pages with **pdfplumber**, extracting text **and** rendering only genuine financial-results tables to **markdown** (`_looks_financial()` gate — measured +68% tokens if every table were rendered, so it's restricted to results statements).
- Calls `page.flush_cache()` after every page — **this is the fix for the daily OOM** (pdfplumber retained ~57 MB parsing a single 9-page filing without it).
- Stops early once `max_chars` is reached (a 200-page annual report is no longer fully parsed for the first 25 k chars).

### 6.4 The two-way command bot

`command_handler._poll_loop()` runs in a **daemon thread** started by `main.py`. It long-polls Telegram `getUpdates` every 25 s, routes `/command` messages through a `COMMANDS` dispatch table, and replies via a Tor-proxied `sendMessage`. `/add` and `/remove` mutate the CSV and then `os.execv` **restart the whole process** so the new watchlist is picked up.

### 6.5 Briefings (out of process)

systemd runs `run_briefing.py {india|global|dividend}`. Each briefing:

1. Prefers the day's **own sent alerts** (`get_todays_alerts`) — free and immune to a source going down later; only re-fetches sources if nothing was recorded.
2. Fetches index closing levels (`indices.py`) and >3% movers.
3. Calls the **Briefing Synthesiser** LLM. Python prepends the exact header/index block; the LLM writes only the narrative.
4. Falls back to a raw title-list if the LLM call fails, so a briefing **always** goes out.
5. Records success/failure to `data/briefing_last_run.json` so the watchdog can detect a missed briefing.

---

## 7. AI Bots / AI Agents

All "agents" are **stateless functions** that build a prompt, call OpenAI over REST, and parse the text back. There is no autonomous tool-calling loop, no agent framework, and no multi-agent negotiation — orchestration is plain Python in the pipeline. What makes them "agents" is that each owns a substantial domain-specific system prompt and a well-defined I/O contract.

### 7.1 Agent — News Analyst

*File:* `app/ai/news_analyzer.py`

| Aspect | Detail |
|---|---|
| **Purpose** | Turn one filing/article into a concise, factual Telegram alert (or reject it as irrelevant). |
| **Input** | Company name, source, headline, and (optionally) fetched article text + extracted PDF/filing text. |
| **Output** | Plain text in one of three formats (A: concall, B: financial results, C: everything else), or the literal token `NOT_RELEVANT`. |
| **Model** | `gpt-4.1`, `max_tokens=900`, via `POST /v1/chat/completions`. |
| **Tools it uses** | `_fetch_article()` (HTTP + BeautifulSoup), `gnews_decoder` (resolve Google redirects), `pdf_parser` (upstream). These are called by Python around the LLM, not by the model. |
| **Decision-making** | The system prompt encodes an explicit **step machine**: STEP 0 detect units → 0B detect financial table → 0C Standalone-vs-Consolidated → STEP 1 relevance → STEP 2 pick format. |
| **State/memory** | Stateless — no history between calls. |
| **Error handling** | `_call_ai()` retries up to 4× with exponential backoff (5→10→20→40 s) on HTTP 429/529; on total failure the caller returns a headline-only fallback summary so an alert still sends. |
| **Trigger** | Every candidate item in `run_pipeline`, via `_send_alert`. |

**Guardrails baked into the prompt (safety-critical for an investor):**
- Never invent, estimate, or approximate a number — if it isn't word-for-word in the source, omit it.
- Mandatory unit conversion to Crores (Lakhs ÷100, Millions ÷10, Thousands ÷10,000); "unit failure is the #1 error".
- Repair OCR number noise (`78.015.07` → `78,015.07`).
- Always prefer Consolidated over Standalone when both are present.
- The bull/bear **Signal** must come only from the provided text, never training-data knowledge.
- No markdown/asterisks (Telegram HTML only).

```text
candidate item
   ↓
_fetch_article()/PDF text (optional)  → build user prompt (Company/Source/Headline/Content)
   ↓
GPT-4.1 (SYSTEM_PROMPT with step machine + guardrails)  [retry ×4 on 429/529]
   ↓
"NOT_RELEVANT"? ── yes → drop
   ↓ no
summary text → format_telegram_alert() → send → record_alert()
```

### 7.2 Agent — Briefing Synthesiser

*File:* `app/ai/briefing_synthesizer.py`

| Aspect | Detail |
|---|---|
| **Purpose** | Write the India/Global closing/overnight brief — "what happened, what it means, what to watch". |
| **Input** | Region, the day's movers, and the day's stock updates (reshaped from `sent_alerts.json`). |
| **Output** | Telegram-HTML brief with fixed sections (`🔥 Key Movers`, `📌 Corporate Updates`, `👀 Watch Tomorrow`). |
| **Model** | `gpt-4.1`, `max_tokens=1800`, `temperature=0.3`. |
| **Guardrails** | Never invent numbers/prices/dates; omit empty sections entirely; never attribute market motive ("on optimism over…" is banned); index levels are added by Python, never by the model. |
| **Error handling** | Raises on failure so `briefing_runner._build_brief()` falls back to a raw title list — a brief always ships. |
| **Trigger** | systemd timers (07:30 / 18:00 IST). One call per briefing (~2/day). |

### 7.3 Agent — Dividend Extractor

*File:* `app/scheduler/dividend_digest.py`

| Aspect | Detail |
|---|---|
| **Purpose** | Extract genuine dividend announcements from a week of alerts into a fixed block format. |
| **Input** | Dividend-keyword-filtered alerts from the last 7 days. |
| **Output** | One block per dividend (company / amount / record date), or the literal `NONE`. |
| **Model** | `gpt-4.1`, `temperature=0.1` (extraction, not writing). |
| **Guardrails** | "Board *will consider* a dividend" is NOT an announcement; never infer a record date from ex-date/announcement date; write `Not disclosed` when absent. |
| **Trigger** | systemd timer, Friday 17:00 IST. |

### 7.4 Component — Semantic Story De-dup (embeddings)

*File:* `app/filters/story_dedup.py`

| Aspect | Detail |
|---|---|
| **Purpose** | Suppress the *same event* re-reported by many publishers with different wording (title-based dedup can't catch this). |
| **Model** | `text-embedding-3-small` (OpenAI). |
| **Method** | Embed the new title, cosine-compare against embeddings of alerts already sent for that stock within `WINDOW_HOURS=22`. Suppress if similarity ≥ `THRESHOLD=0.72`. |
| **Threshold rationale (in-code):** | Measured on a real Deutsche Telekom cluster — content-farm rewrites of the same facts scored 0.67–0.80, genuinely different stories scored 0.38–0.61; 0.72 sits in the gap with margin on the false-positive (drop-real-news) side. |
| **Failure mode** | **Fails open** — any embedding-API error lets the article through (a duplicate is cheaper than a missed story). |
| **State** | `data/story_embeddings.json`, pruned to the last 22 h. |

### 7.5 Orchestration & "communication" between agents

The agents do not talk to each other. The pipeline chains them through **disk state**:

```mermaid
sequenceDiagram
    participant P as run_pipeline
    participant NA as News Analyst (GPT-4.1)
    participant SD as Story Dedup (embeddings)
    participant S as sent_alerts.json
    participant B as Briefing Synth (GPT-4.1)
    participant D as Dividend Extractor (GPT-4.1)

    P->>SD: is_same_story(stock, title)?
    SD-->>P: suppress / allow
    P->>NA: analyze_news(...)
    NA-->>P: summary | NOT_RELEVANT
    P->>S: record_alert(summary)
    P->>SD: record_sent_story(title) (embedding stored)
    Note over B,D: hours later, separate processes
    B->>S: get_todays_alerts()
    B->>B: synthesize_briefing() → Telegram
    D->>S: get_alerts_since(7d)
    D->>D: extract dividends → Telegram
```

---

## 8. AI Architecture and Implementation

| Concern | What is actually implemented |
|---|---|
| **Provider** | OpenAI only (REST Chat Completions + Embeddings). A dormant Groq branch exists but is unset. |
| **Models** | `gpt-4.1` (all three text agents), `text-embedding-3-small` (dedup). `pdf_parser` docstring references `gpt-4o`'s context window as design rationale. |
| **Model selection** | Static per call site — no dynamic routing. |
| **Prompt architecture** | Large hand-written system prompts encoding domain rules; user prompt is a simple `Company/Source/Headline/Content` block. |
| **Structured output** | **Not** JSON mode — outputs are plain text parsed by convention (the sentinel `NOT_RELEVANT`, `NONE`; fixed section layouts). |
| **Tool/function calling** | **Not used.** "Tools" (HTTP fetch, PDF parse, embeddings) are ordinary Python called *around* the model. |
| **Agent loops** | **None** — each call is one-shot request/response. |
| **Context management** | Manual truncation: article ≤6000 chars, PDF ≤6000 chars in the analyst prompt (25 k extracted, sliced), briefing capped at 2500 output chars. |
| **RAG / vector DB** | No retrieval augmentation and no vector database. Embeddings are used **only** for pairwise dedup similarity, stored in a JSON file. |
| **Retry logic** | Analyst: 4× exponential backoff on 429/529. Briefings/dividend: single attempt with a non-AI fallback. Dedup: fail-open. |
| **Guardrails** | Prompt-level only (no-hallucinated-numbers, unit rules, motive-attribution bans, relevance gating). Enforced by prompt discipline, not code validation. |
| **Streaming** | Not used (blocking REST). |
| **Cost control / observability** | `openai_cost.py` pulls **billed** spend from OpenAI's org costs API (needs an admin key); surfaced on the dashboard against a daily ₹ target. Logging is via `print()` to `logs/output.log`. |

---

## 9. Interfaces & "API" Surface

The system exposes **no product REST API**. Its interfaces are:

### 9.1 Inbound — Telegram commands (long-poll)

Not HTTP endpoints you own; the bot pulls updates from Telegram. Commands and behaviour are documented in [§2.6](#26-two-way-telegram-command-bot). Auth is implicit (only people in the chat can DM the bot); there is no per-user authorization.

### 9.2 Inbound — Watchlist edit CGI

```http
POST /edit   (behind nginx basic auth, executed by fcgiwrap → cgi/watchlist_edit.py)
Content-Type: application/x-www-form-urlencoded

action=add&name=Belrise Industries&bse_code=544092&symbol=BELRISE
# or
action=remove&bse_code=544092
```

**Internal flow:** `cgi.FieldStorage` parses the POST → `add_stock()`/`remove_stock()` write `data/watchlist_overrides.json` → `sudo systemctl restart stockbot` (re-read watchlist) → `systemctl start botdash.service` (refresh page) → returns an HTML confirmation that redirects to `/` after 4 s. Rejects non-POST.

### 9.3 Outbound — third-party endpoints consumed

| Endpoint | Used by | Purpose |
|---|---|---|
| `api.bseindia.com/.../AnnSubCategoryGetData/w` | `bse_filings`, `corporate_actions`, `/news` | BSE announcements |
| `api.bseindia.com/.../getScripHeaderData/w` | `corporate_actions` | BSE live price |
| `www.nseindia.com/api/quote-equity` | `corporate_actions`, `/prices` | NSE live price |
| `www.nseindia.com/api/corporates-pit` | `insider_trading` | Insider disclosures |
| `archives.nseindia.com/content/equities/{bulk,block}.csv` | `bulk_deals` | Bulk/block deals |
| `data.sec.gov/submissions/CIK*.json` + `sec.gov/files/company_tickers.json` | `sec_filings` | SEC filings + ticker→CIK |
| `news.google.com/rss/search` | `google_news` | Global news |
| `query1.finance.yahoo.com/v8/finance/chart/{symbol}` | `global_movers`, `indices` | Prices/movers/indices |
| `api.openai.com/v1/chat/completions` + `/v1/embeddings` | `ai/*`, `story_dedup` | LLM + embeddings |
| `api.telegram.org/bot{token}/*` | `bot_sender`, `command_handler` | Send + poll |
| Discord webhook URL(s) | `bot_sender` | Mirror alerts |

---

## 10. Data & State Architecture

**There is no database.** State is JSON files under `data/` (gitignored) plus two CSVs in the repo root. Writes that matter use a temp-file + `os.replace()` **atomic rename** so a reader never sees a torn file; mutating stores use a `threading.Lock`.

### 10.1 Watchlists (CSV)

| File | Columns | Rows |
|---|---|---|
| `indian_watchlist.csv` | `name, BSE Code, symbol, exchange` | ~99 |
| `global_watchlist.csv` | `symbol, exchange, name, sheet, priority, search_alias` | ~47 |

`priority=1` marks a **VIP** global stock; `search_alias` (`|`-separated) drives extra targeted Google News searches.

### 10.2 Runtime state (JSON in `data/`)

| File | Written by | Shape / purpose |
|---|---|---|
| `sent_alerts.json` | `store/sent_alerts.py` | `{ "YYYY-MM-DD": [ {stock,title,summary,source,link,region,price,change_pct,ts} ] }`; pruned to 10 days; feeds briefings + dashboard |
| `seen_news.json` | `filters/duplicate_detector.py` | `{ normalized_title: ts, "pdf::<url>": ts }`; **permanent** (never expires) |
| `story_embeddings.json` | `filters/story_dedup.py` | `{ stock: [ {title, emb[], ts} ] }`; pruned to 22 h |
| `watchlist_overrides.json` | `store/watchlist.py` | `{ added:[{name,bse_code,symbol}], removed:[bse_code] }`; survives deploys |
| `last_alert_time.json` | pipeline + heartbeat | `{ ts }` — liveness signal read by the watchdog |
| `briefing_last_run.json` | `run_briefing.py` | per-kind `{at, ok, error}` — lets the watchdog spot missed briefings |
| `morning_digest_sent.json`, `fii_dii_sent.json` | daily-gate helpers | date markers so each fires once/day |
| `watchdog_state.json` | `watchdog.py` | `{ notified_at }` — throttles re-notification |
| `openai_cost.json` | `openai_cost.py` | cached billed spend so the dashboard degrades gracefully |
| `sec_ticker_cik.json` | `sec_filings.py` | cached ticker→CIK map |
| `bot.pid` | `main.py` | single-instance lock |

### 10.3 Relationships & lifecycle

```mermaid
erDiagram
    WATCHLIST_CSV ||--o{ OVERRIDES : "merged by watchlist.py"
    WATCHLIST_CSV ||--o{ SENT_ALERTS : "a stock produces alerts"
    SENT_ALERTS ||--o{ BRIEFINGS : "day's alerts feed briefs"
    SENT_ALERTS ||--o{ DIVIDEND_DIGEST : "week's alerts feed digest"
    SENT_ALERTS ||--|| DASHBOARD : "volume + recent"
    SEEN_NEWS ||--|| PIPELINE : "title/link dedup gate"
    STORY_EMB ||--|| PIPELINE : "semantic dedup gate"
    LAST_ALERT ||--|| WATCHDOG : "liveness"
    BRIEF_LASTRUN ||--|| WATCHDOG : "missed-brief check"
```

- **Dedup lifecycle:** `seen_news.json` is intentionally permanent — *do not wipe it* (`clear_duplicates.py`), because clearing it re-floods the channel with every recent article. `story_embeddings.json` resets naturally (22 h window).
- **Alert lifecycle:** written at send-time → read by briefings/dashboard for up to 10 days → pruned.

---

## 11. Authentication & Authorization

This is a personal deployment, so auth is intentionally minimal — **there is no product login, session, JWT, OAuth, or user model.**

| Surface | Mechanism |
|---|---|
| **Telegram commands** | Implicit — only members of the configured chat can DM the bot; every command acts on the one global watchlist. No per-user roles. |
| **Alert delivery** | Bound to a single `TELEGRAM_CHAT_ID` and Discord webhook(s) from `.env`. |
| **Dashboard + `/edit` CGI** | **nginx HTTP Basic Auth** (configured at the nginx layer, outside this repo). fcgiwrap runs the CGI behind that same auth. |
| **Privileged OS actions** | The CGI and watchdog call `sudo systemctl restart stockbot` — relies on a sudoers rule on the host. |
| **Third-party auth** | API keys/tokens from `.env` (OpenAI, Telegram); SEC EDGAR requires a descriptive `User-Agent` with contact email; BSE/NSE need browser-like headers + a cookie handshake. |

**Flow (watchlist edit):** browser → nginx (Basic Auth challenge) → fcgiwrap → `watchlist_edit.py` → overrides file + service restart. There is no CSRF token; the endpoint is protected only by Basic Auth and POST-only checking.

---

## 12. Important User Flows

### 12.1 Real-time alert (core product flow)

```mermaid
sequenceDiagram
    participant T as APScheduler
    participant P as run_pipeline
    participant F as Fetchers
    participant Fl as Filters
    participant AI as GPT-4.1
    participant Tg as Telegram/Discord
    participant St as sent_alerts.json

    T->>P: fire (every 15 min)
    P->>F: fetch BSE/NSE/SEC/GoogleNews/Yahoo
    P->>Fl: match stock · high-signal · fresh · dedup · semantic dedup
    Fl-->>P: survivors
    P->>AI: analyze_news(company, headline, article/PDF)
    AI-->>P: summary | NOT_RELEVANT
    alt relevant
        P->>Tg: send formatted alert
        P->>St: record_alert()
    else not relevant
        P-->>P: drop
    end
```

### 12.2 On-demand price query

**Step 1:** User DMs `/price IRCTC`. **Step 2:** `command_handler` long-poll receives it. **Step 3:** `_find_stock()` resolves symbol/BSE/name from the CSV. **Step 4:** `fetch_bse_price()` then `fetch_nse_price()` fallback. **Step 5:** Formatted reply sent back via Tor-proxied `sendMessage`.

### 12.3 Watchlist edit (add a stock)

**Dashboard path:** form POST → CGI → `add_stock()` writes overrides → `systemctl restart stockbot` → bot re-reads watchlist on next import.
**Telegram path:** `/add Belrise Industries 544092 BELRISE` → parser (numeric=BSE, all-caps≤12=symbol, rest=name) → CSV write → `os.execv` self-restart.

### 12.4 Evening briefing (background job)

```mermaid
flowchart LR
    A[systemd timer 18:00] --> B[run_briefing.py india]
    B --> C{today's alerts recorded?}
    C -->|yes| D[reuse sent_alerts.json]
    C -->|no| E[re-fetch BSE/RSS deep-paged]
    D --> F[fetch indices + movers]
    E --> F
    F --> G[Briefing Synthesiser GPT-4.1]
    G -->|ok| H[Python header + AI body → Telegram]
    G -->|fail| I[raw title-list fallback → Telegram]
    H --> J[record briefing_last_run.json]
    I --> J
```

### 12.5 Failure/recovery flow (watchdog)

```mermaid
flowchart TD
    A[systemd timer] --> B[watchdog.py]
    B --> C{service active AND last activity < 75m AND no overdue brief?}
    C -->|healthy| D[log OK, exit]
    C -->|missed brief only| E[notify 'briefing missed', do NOT restart]
    C -->|dead/silent| F[detect OOM cause · sudo systemctl restart · re-check · notify]
    E --> G{re-notified < 60m ago?}
    F --> G
    G -->|yes| H[stay quiet]
    G -->|no| I[send Telegram + save notified_at]
```

---

## 13. External Integrations

| Service | Purpose | Auth | Data exchanged | Where | Failure handling |
|---|---|---|---|---|---|
| **OpenAI** | Summaries, briefs, dividend extraction, dedup embeddings | Bearer API key | Prompt text ↔ completion / embedding vectors | `app/ai/*`, `story_dedup.py`, `dividend_digest.py` | 4× backoff on 429/529 (analyst); fallback text (briefs); fail-open (dedup) |
| **OpenAI Costs API** | Billed spend for dashboard | **Admin** key (`sk-admin-…`) | Usage/cost JSON | `openai_cost.py` | Cached last-known figures; falls back to volume estimate |
| **Telegram Bot API** | Alerts + two-way commands | Bot token | Messages, `getUpdates` | `bot_sender.py`, `command_handler.py` | Routed via **Tor**; HTML-parse failure retries as plain text |
| **Discord Webhooks** | Mirror every alert (India/Intl channels) | Webhook URL | Markdown-converted messages | `bot_sender.py` | No-op if URL unset; splits >2000-char messages |
| **BSE India API** | Filings, corp actions, results, price | Browser headers + cookie handshake | JSON | `bse_filings.py`, `corporate_actions.py` | Detects empty/HTML stubs; briefings flag "data incomplete" |
| **NSE APIs/archives** | Price, insider, bulk/block deals | Browser headers + cookie handshake | JSON/CSV | `insider_trading.py`, `bulk_deals.py`, `command_handler.py` | Per-source try/except; skip on failure |
| **SEC EDGAR** | US filings + ticker→CIK | Descriptive `User-Agent` w/ email | JSON + HTML/PDF | `sec_filings.py`, `pdf_parser.py` | try/except per filing; cached CIK map |
| **Google News RSS** | Global news | none | RSS XML | `google_news.py`, `gnews_decoder.py` | Concurrent fetch + retry pass; decoder fails to headline |
| **Yahoo Finance** | Prices, movers, indices | none | JSON | `global_movers.py`, `indices.py` | Per-symbol try/except; ticker override map |
| **Indian financial RSS** | Moneycontrol/ET/Hindu BusinessLine | none | RSS XML | `rss_news.py` | Dead feeds (Business Standard/CNBC) removed |

---

## 14. Security

**Implemented:**

- **Secrets in `.env`, gitignored** — no tokens hardcoded (`bot_sender.py` comment enforces this); `.env.example` is a template only.
- **HTML escaping** before Telegram send (`_escape_html`) to prevent broken/injected markup; Telegram-HTML→Discord-markdown conversion strips residual tags.
- **Atomic file writes** (`tmp`+`os.replace`) + locks — no torn state, no partial dashboard served.
- **Single-instance PID lock** — prevents double-sending from two processes.
- **Least-persistent web tier** — the dashboard is static and the edit endpoint is per-request CGI (nothing long-running to exploit on a 1 GB box).
- **Basic Auth** (nginx) on the dashboard/edit endpoint; POST-only enforcement in the CGI.
- **Tor egress** for Telegram — an availability/anti-block measure.
- **Fail-open dedup / fail-safe fallbacks** — a component failure degrades output, it doesn't crash the pipeline.
- **Prompt guardrails** — the AI is forbidden from inventing numbers or market motives.

**Known gaps / not implemented (be honest):**

- No CSRF protection on the `/edit` form (relies solely on Basic Auth).
- No rate limiting on the command bot; any chat member can trigger `/add`/`/remove` (which restart the process).
- No encryption at rest for `data/` state files.
- No structured input validation beyond the CGI's action/field parsing and the `/add` heuristic parser.
- LLM output is trusted as text (no schema validation) — guardrails are prompt-level only.

---

## 15. Error Handling & Reliability

- **Strategy:** defensive `try/except` around every external call; a single failing source never aborts the cycle (each fetcher/loop logs and continues).
- **Retries:** analyst LLM calls retry 4× with exponential backoff on 429/529; the global-news fetch runs a second retry pass for stocks that returned zero articles.
- **Timeouts:** explicit per request (BSE/PDF 30 s, SEC 20 s, Yahoo/NSE 8–10 s, OpenAI 30–90 s).
- **Fallbacks:** headline-only summary if the analyst fails; raw title-list if a briefing fails; volume-estimate if billed cost is unavailable; NSE→BSE (and vice-versa) price fallbacks.
- **Fail-open where safety demands it:** semantic dedup and freshness both err toward *sending* (a missed real story is costlier than an extra alert).
- **Never-crash logging:** `record_alert` swallows its own errors — a logging failure must never break an alert that already sent.
- **Liveness & recovery:** hourly heartbeat + `last_alert_time.json`; external `watchdog.py` restarts the service on silence/death, detects OOM cause from `journalctl`, and reports overdue briefings; systemd restarts on crash; `Persistent=true` timers re-run missed briefings after downtime.
- **Cycle-time guarding:** the pipeline logs its duration and flags an overrun of the 15-minute interval (the failure mode that starves everything else on one CPU).

---

## 16. Performance & Scalability

**Implemented optimisations:**

- **Concurrency** — global news fetched with a `ThreadPoolExecutor` (10 workers), VIP multi-searches with 6 workers, batch price fetch reuses one NSE session/cookie.
- **Memory discipline** (the defining constraint on a ~1 GB box):
  - pdfplumber `flush_cache()` per page — the actual OOM fix (~57 MB → ~1 MB per filing).
  - Early stop once `max_chars` reached — a 200-page annual report isn't parsed in full.
  - Financial tables → markdown **only** when they're real results statements (+68% tokens otherwise).
- **Token economy** — article/PDF slices (≤6 k), briefing output capped at 2500 chars, cheap `text-embedding-3-small` for dedup (fractions of a cent/day).
- **Dedup pyramid** — cheap exact-title/link check first, expensive embedding check only for global news that survived it.
- **Static dashboard** — nginx serves a finished file; no app process under load.
- **Off-loading briefings to systemd** — they no longer compete with the scan loop for the single CPU (the 7-Aug incident that dropped two briefings).

**Scalability characterisation (honest):** the design is **vertically scaled, single-node**. It scales *up* comfortably (more watchlist stocks = more sequential/concurrent fetches) but has **no horizontal scaling path** as written — the PID lock enforces one instance, state is local files, and there's no shared datastore or queue. It's sized for a personal watchlist, not a multi-tenant fleet.

---

## 17. Environment Configuration

Secrets live in `.env` (never committed). Template — see `.env.example`:

```env
# AI provider (current code path is OpenAI-only)
OPENAI_API_KEY=your_openai_key
ANTHROPIC_API_KEY=your_anthropic_key      # listed in template; not used by current code

# Telegram (primary channel)
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id

# Optional second Telegram bot (dormant Claude-side A/B — leave blank to disable)
TELEGRAM_BOT_TOKEN_CLAUDE=
TELEGRAM_CHAT_ID_CLAUDE=

# Discord backup (mirror of every alert)
DISCORD_WEBHOOK_URL=your_discord_webhook_url
```

**Additional variables referenced in code but not in the template:**

| Variable | Used by | Purpose |
|---|---|---|
| `DISCORD_WEBHOOK_INDIA` / `DISCORD_WEBHOOK_INTERNATIONAL` | `bot_sender.py` | Per-region Discord channels (fall back to `DISCORD_WEBHOOK_URL`) |
| `OPENAI_ADMIN_KEY` | `openai_cost.py` | Admin key (`sk-admin-…`) for billed-spend dashboard panel |
| `GROQ_API_KEY` | `news_analyzer.py` | Dormant Groq/Llama3 branch (unset = disabled) |

> ⚠️ **Never commit `.env`.** It is gitignored. If any key was ever pasted into code or a script, rotate it.

---

## 18. Local Development Setup

> The bot expects to run on a server with systemd, nginx, and Tor for full functionality. Locally you can run the pipeline and command bot; briefings/watchdog/dashboard-serving are server-side.

1. **Clone**
   ```bash
   git clone https://github.com/sumitjain-01/stock_intelligence_system.git
   cd stock_intelligence_system
   ```
2. **Install dependencies** (note: a few imports beyond `requirements.txt` are needed — BeautifulSoup, pdfplumber)
   ```bash
   pip3 install -r requirements.txt
   pip3 install beautifulsoup4 pdfplumber
   ```
   (`setup_and_debug.sh` installs the full set: `apscheduler requests feedparser beautifulsoup4 pandas pdfplumber python-dotenv aiohttp openai`.)
3. **Configure secrets**
   ```bash
   cp .env.example .env
   # edit .env — at minimum OPENAI_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
   ```
4. **Data/state** — no migrations. `data/` is created on first run; watchlists are the two CSVs in the repo root (edit directly or via `/add`).
5. **(Optional) Tor** — Telegram send is routed through a local Tor SOCKS5 proxy on `127.0.0.1:9050`. Run `tor` locally, or temporarily remove the `proxies=_TOR_PROXY` argument in `bot_sender.py`/`command_handler.py` to send directly.
6. **Run the bot**
   ```bash
   python3 main.py
   ```
   This takes the PID lock, sends a startup ping, starts the command-handler thread, and immediately runs one pipeline, then every 15 min.
7. **Run a briefing manually**
   ```bash
   python3 run_briefing.py india      # or: global | dividend
   ```
8. **Smoke-test a source**
   ```bash
   python3 test_bse.py
   python3 -m app.filters.materiality_filter   # runs its built-in assertions
   ```

---

## 19. Deployment Architecture

- **Host:** Oracle Cloud Ubuntu VM (~1 GB RAM) at a fixed IP.
- **Process:** the bot runs as **`stockbot.service`** (systemd) — restart with `sudo systemctl restart stockbot` (never `pkill`, which fights the PID lock and systemd).
- **Timers:** systemd timers run `run_briefing.py` (india/global/dividend), `watchdog.py`, and `dashboard_gen.py`. `Persistent=true` re-runs missed jobs after downtime.
- **Web:** **nginx** serves the static dashboard from `/var/www/botdash/index.html` and proxies `/edit` to **fcgiwrap** → `cgi/watchlist_edit.py`, both behind HTTP Basic Auth.
- **Egress:** **Tor** provides a SOCKS5 proxy for Telegram traffic (regional-block resilience). fail2ban is also part of the host hardening.

**Deploy process** (`deploy-to-server.sh`):

```bash
git push origin main            # push local → GitHub
ssh <server> "~/stock_intelligence_system/deploy.sh"   # server pulls/copies + restarts
```

`deploy.sh` copies `app/`, `main.py`, and the two watchlist CSVs to the server and restarts the bot. Because the server has no push access and receives the CSV by pull, **dashboard/Telegram watchlist edits are stored in the gitignored `watchlist_overrides.json`** so a deploy can't overwrite them.

```mermaid
flowchart LR
    Dev[Local repo] -->|git push| GH[GitHub main]
    Dev -->|deploy.sh scp/ssh| VM
    subgraph VM[Oracle Cloud Ubuntu ~1GB]
        SB[stockbot.service] --- ST[(data/ *.json)]
        TIMERS[systemd timers] --> BR[run_briefing] & WDG[watchdog] & DG[dashboard_gen]
        NG[nginx + Basic Auth] --> STATIC[/var/www/botdash/]
        NG --> FCGI[fcgiwrap → watchlist_edit.py]
        TOR[Tor SOCKS5] 
    end
    SB -->|via Tor| TG[Telegram]
    SB --> DIS[Discord]
    SB --> OA[OpenAI]
```

---

## 20. Testing

**Honest state: there is no automated test framework** (no pytest/unittest suite, no CI). What exists:

- **`app/filters/materiality_filter.py`** — a `__main__` block with ~13 hand-written assertion cases (`is_high_signal`) that prints a pass/fail table. Run: `python3 -m app.filters.materiality_filter`.
- **`test_bse.py`** — a manual BSE connectivity check.
- **`setup_and_debug.sh`** — installs deps and runs an inline smoke test.
- **Inline commit-verified checks** — several modules document empirical validation done by hand (e.g. the 0.72 dedup threshold was measured against a real headline cluster; "4 of 8 real headlines suppressed with all distinct stories preserved").

No unit/integration/e2e/API/AI-agent tests, and no mocking layer, are present. See [§22](#22-future-improvements).

---

## 21. Technical Design Decisions

Decisions inferred from the code and its extensive in-line rationale comments (marked *inferred* where not explicitly stated):

- **Files over a database.** State is small, single-node, and human-inspectable; JSON + atomic renames avoid running a DB on a 1 GB box. *(Trade-off: no concurrent multi-node access, no queries.)*
- **Briefings out-of-process (systemd), not in-process (APScheduler).** After the 7-Aug incident where an in-process `BackgroundScheduler` job was silently dropped (default 1-second misfire grace, starved by the scan loop), briefings became independent systemd timers immune to the bot's load/OOM/restarts.
- **Build briefings from *sent alerts*, not a re-fetch.** The material was already fetched and analysed during the day; reusing it is free and survives BSE rate-limiting the evening re-fetch.
- **Semantic dedup with a measured threshold.** Title-based dedup can't catch multi-publisher rewrites; embeddings can. 0.72 was chosen from a real similarity distribution, biased toward not dropping real news.
- **"Never invent a number" as a first-class product rule.** For an investor, a hallucinated figure is catastrophic — hence the elaborate unit/OCR/relevance prompt machinery and the "omit if not in source" rule.
- **OpenAI-only after an A/B test.** History shows an OpenAI-vs-Claude comparison; the code converged on OpenAI (Groq branch left dormant). *(inferred from code + `AI_PROVIDER`/`use` constants.)*
- **Tor for Telegram egress.** A response to India intermittently blocking Telegram; Discord mirroring is the redundant channel for the same reason.
- **Overrides layer for the watchlist.** The server pulls the CSV on deploy and can't push, so runtime edits must live in a gitignored file to avoid being overwritten.
- **Memory-first engineering.** Nearly every reliability comment traces back to the 1 GB RAM ceiling (pdfplumber flush, early-stop parsing, static dashboard, per-request CGI, RSS cap of 600 MB shown on the dashboard).

---

## 22. Future Improvements

*(Not implemented — clearly separated from the working system above.)*

- **Testing & CI:** a real pytest suite (filters, matchers, dedup, prompt-output parsing with mocked OpenAI) and a GitHub Actions pipeline.
- **Structured LLM output:** switch the analyst to JSON mode + schema validation so parsing doesn't rely on sentinel strings and section conventions.
- **Observability:** replace `print()`-to-logfile with structured logging + a metrics endpoint; track per-source success rates, LLM latency, and dedup suppression counts over time.
- **State durability:** move hot state (`sent_alerts`, `seen_news`) to SQLite for queryability and safer concurrent access without changing the single-node model.
- **AI reliability:** add output validators (e.g. verify every number in the summary appears in the source text) to enforce the "never invent a number" rule in *code*, not just the prompt.
- **Security:** CSRF token on the edit form; per-command authorization for the Telegram bot; secret-scanning pre-commit hook.
- **Scalability:** if it ever needs multi-user/multi-watchlist, introduce a datastore + per-user config and a queue between fetch and analyze so the two scale independently.
- **DX:** pin exact dependency versions, add BeautifulSoup/pdfplumber to `requirements.txt` (currently implicit), and provide a Dockerfile + sample systemd unit/timer files.

---

## 23. Complete End-to-End Architecture

```mermaid
flowchart TD
    subgraph User_Side[People]
        OWNER[Owner + subscribers]
    end

    subgraph Channels[Delivery channels]
        TG[Telegram via Tor]
        DIS[Discord]
        DASH[Static dashboard - nginx + Basic Auth]
    end

    subgraph Core[stockbot.service - single process]
        MAIN[main.py: PID lock, signals]
        THREAD[command_handler thread: /price /news /add ...]
        SCHED[APScheduler: 15-min cron]
        PIPE[run_pipeline]
        MAIN --> THREAD
        MAIN --> SCHED --> PIPE
    end

    subgraph Logic[Business logic]
        FILT[Filters: match, signal, freshness, dedup, semantic]
        STORE[store: sent_alerts, watchlist+overrides]
    end

    subgraph AIcol[OpenAI]
        A1[News Analyst GPT-4.1]
        A2[Briefing Synthesiser GPT-4.1]
        A3[Dividend Extractor GPT-4.1]
        A4[Embeddings dedup]
    end

    subgraph Jobs[systemd timers - separate processes]
        BR[run_briefing: india/global/dividend]
        WD[watchdog]
        DG[dashboard_gen]
    end

    subgraph Ext[External sources]
        BSE & NSE & SEC & GN[Google News] & YH[Yahoo] & RSS
    end

    subgraph Data[On-disk state]
        SENT[(sent_alerts.json)]
        SEEN[(seen_news.json)]
        EMB[(story_embeddings.json)]
    end

    OWNER -->|commands| THREAD
    THREAD -->|replies| TG
    PIPE --> Ext
    PIPE --> FILT
    FILT --> A4 --> EMB
    FILT --> A1
    A1 --> PIPE
    PIPE --> STORE --> SENT
    FILT --> SEEN
    PIPE -->|alerts| TG & DIS
    BR --> SENT
    BR --> A2 --> TG & DIS
    BR --> A3
    DG --> Data --> DASH
    WD -->|restart + notify| Core
    WD --> TG
    DASH --> OWNER
```

**In one paragraph:** APScheduler fires `run_pipeline` every 15 minutes inside the single `stockbot.service` process. The pipeline pulls filings/news/prices from BSE, NSE, SEC EDGAR, Google News, and Yahoo; matches each item to the watchlist; filters for signal and freshness; removes exact, link-level, and *semantic* duplicates (the latter via OpenAI embeddings); asks GPT-4.1 to summarise each survivor under strict no-hallucination rules; and pushes the result to Telegram (over Tor) and Discord, recording it to `sent_alerts.json`. Separately, systemd timers reuse that record to write AI-synthesised morning/evening/weekly briefings, regenerate a static health-and-market dashboard, and run an external watchdog that restarts the bot and flags missed briefings — all engineered to stay within the memory budget of a 1 GB server.

---

<sub>Generated from source-code analysis of this repository. Where the codebase does not settle a question (e.g. exact nginx/systemd unit definitions, which live on the server outside this repo), the README says so rather than guessing.</sub>
