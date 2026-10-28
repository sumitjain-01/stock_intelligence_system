# Roadmap — Portfolio Radar

Three tracks: A (stabilize current system), B (evolve to multi-user SaaS), C (competitive advantage features).

---

## Track A: Stabilize and Harden (1-3 months, solo)

Priority fixes for the current single-user system. No architecture changes required.

### A1. Add Automated Tests (2 weeks)
- **Why**: Zero tests. Any change risks breaking the pipeline silently.
- **What**: Unit tests for filters (`duplicate_detector`, `story_dedup`, `source_filter`, `stock_matcher`), AI prompt/response parsing, watchlist loading. Integration test for `_send_alert()` with mocked Telegram/Discord.
- **Files affected**: New `tests/` directory. No source changes.

### A2. Remove Dead Code (1 day)
- **Why**: BSE fetchers, Nitter code, legacy Anthropic/Groq references increase maintenance burden and confusion.
- **What**: Delete `app/fetchers/bse_filings.py`, `app/fetchers/bse_results.py`. Remove Nitter block from `rss_news.py` (L43-89). Remove `ANTHROPIC_API_KEY` and `GROQ_API_KEY` from `.env.example`. Remove BSE fallback from `briefing_runner.py`.
- **Risk**: Low. BSE is confirmed dead. Nitter has 24,559 failures and zero successes.

### A3. Structured Logging (3 days)
- **Why**: `print()` statements make debugging production issues difficult. No log levels, no timestamps in output.
- **What**: Replace `print()` with Python `logging` module. Add log levels (INFO for pipeline flow, WARNING for retries, ERROR for failures). Structured JSON output for machine parsing.
- **Files affected**: All files that use `print()` (~20 files).

### A4. Dashboard Authentication (2 days)
- **Why**: Dashboard on port 8443 is publicly accessible. Watchlist edit CGI has no auth.
- **What**: Add nginx basic auth or client certificate for dashboard access. Add CSRF token to watchlist edit form.
- **Files affected**: nginx config, `dashboard_gen.py`, `cgi/watchlist_edit.py`.

### A5. Configuration Externalization (1 week)
- **Why**: Filter keywords, scheduling intervals, dedup thresholds, and API endpoints are hardcoded across multiple files.
- **What**: Create `config.yaml` or extend `.env` with all tunable parameters. Load at startup.
- **Key values to externalize**: Dedup thresholds (0.72/0.60), cooldown intervals (15/30/60 min), freshness windows (48/72/96h), alert caps (2/5), junk regex patterns, VIP stock list.

### A6. Fix deploy.sh Inconsistency (1 hour)
- **Why**: `deploy.sh` uses `pkill` but project instructions say "never pkill". Two deploy scripts is confusing.
- **What**: Update `deploy.sh` to use `systemctl restart stockbot`. Add deprecation warning or remove if it duplicates `deploy-to-server.sh`.

### A7. Backup Critical Data Files (2 days)
- **Why**: Loss of `seen_news.json` causes full Telegram spam flood. No backups exist.
- **What**: Daily cron job to copy `data/*.json` to a second location (Oracle Cloud object storage or rsync to a remote). 7-day retention.

---

## Track B: Multi-User SaaS Evolution (6-12 months, team of 2-3)

Transform from personal tool to a commercial product. Depends on Track A completion.

### B1. Database Migration (6 weeks)
- **Why**: JSON files cannot support multiple users, concurrent access, or querying.
- **What**: PostgreSQL with tables for users, watchlists, alerts, embeddings, subscriptions, audit log.
- **Migration**: Write adapter layer that reads/writes both JSON and DB during transition.

### B2. User Authentication + API (6 weeks)
- **Why**: No user concept exists anywhere in the system.
- **What**: FastAPI or Django REST framework. JWT auth. User registration with email verification. API endpoints for all Telegram commands.
- **Endpoints**: `/api/watchlist`, `/api/alerts`, `/api/briefings`, `/api/heatmaps`, `/api/status`.

### B3. Web Application (8 weeks)
- **Why**: Static dashboard is not interactive enough for users. Telegram is not a product interface.
- **What**: Next.js or React SPA. Dashboard with real-time alerts feed, watchlist management, alert preferences, briefing archive, heatmap gallery.

### B4. Multi-Tenant Pipeline (6 weeks)
- **Why**: Single pipeline processes one shared watchlist. Multiple users need separate watchlists and delivery.
- **What**: Task queue (Celery + Redis) with per-user jobs. Shared fetching (Google News for popular stocks) with per-user filtering and delivery.
- **Key design decision**: Shared source fetching with per-user dedup/delivery vs. fully isolated pipelines.

### B5. Delivery Channels (4 weeks)
- **Why**: Only Telegram and Discord. Many users prefer email, Slack, or webhooks.
- **What**: Email digest (daily/weekly), Slack bot, webhook API for custom integrations, push notifications (if mobile app exists).

### B6. Billing Integration (3 weeks)
- **Why**: Need revenue to sustain multi-user infrastructure.
- **What**: Stripe subscriptions. Tiers: Free (5 stocks, daily digest only), Pro (50 stocks, real-time + briefings, Rs 499/mo), Enterprise (unlimited, API access, custom delivery).
- **Usage metering**: Per-user AI cost tracking, alert volume by tier.

### B7. Infrastructure Upgrade (4 weeks)
- **Why**: 1 GB ARM server cannot run multi-user workloads. OOM kills weekly.
- **What**: Container orchestration (Docker + Kubernetes or ECS). Auto-scaling worker pool. Managed PostgreSQL. Redis for task queue and caching.

---

## Track C: Competitive Advantage Features (ongoing, after B3)

Features that differentiate Portfolio Radar from competitors.

### C1. Price Alert Engine
- **Why**: Currently only news-based. Users want "alert me when X crosses Y."
- **What**: Real-time price monitoring via WebSocket (Yahoo Finance or broker API). User-defined conditions: price crosses, % change, volume spike.
- **Complexity**: Medium. Requires persistent WebSocket connections and per-user rule evaluation.

### C2. Earnings Calendar + Estimates
- **Why**: No fundamental data. Users want to know when earnings are coming and what to expect.
- **What**: Integrate earnings calendar (Yahoo Finance or Financial Modeling Prep API). Show consensus estimates, surprise history, and post-earnings alert.

### C3. Portfolio Performance Tracking
- **Why**: Heatmaps show daily change but not portfolio P&L.
- **What**: Users enter buy price and quantity. System tracks unrealized P&L, XIRR, sector allocation. Daily/weekly portfolio value notifications.

### C4. AI-Powered Research Reports
- **Why**: Current AI analysis is per-article. No cross-article synthesis beyond EOD briefing.
- **What**: On-demand research reports: "What happened with RELIANCE this week?" — AI synthesizes all alerts, filings, price action, and institutional flows into a coherent narrative.

### C5. Sector and Thematic Alerts
- **Why**: Currently stock-by-stock only. No sector-level intelligence.
- **What**: Track sector indices, identify sector rotation, alert on sector-wide moves. Thematic watchlists (e.g., "EV stocks", "AI stocks") with automatic constituent discovery.

### C6. Mobile App
- **Why**: Telegram is the current interface. A dedicated app enables richer UX.
- **What**: React Native or Flutter app. Push notifications, interactive heatmaps, portfolio dashboard, stock detail pages with alert history.
- **Complexity**: High. 3-4 months with a mobile engineer.

### C7. Social Sentiment
- **Why**: Twitter/X coverage failed (Nitter dead). Social signals are valuable for retail-driven stocks.
- **What**: Reddit (r/IndianStockMarket, r/wallstreetbets), StockTwits API, Twitter/X API (paid). Sentiment scoring with volume-weighted signals.

---

## Priority Matrix

| Item | Impact | Effort | Priority |
|------|--------|--------|----------|
| A1. Automated tests | High | Medium | **P0** |
| A2. Remove dead code | Medium | Low | **P0** |
| A7. Backup data files | High | Low | **P0** |
| A4. Dashboard auth | High | Low | **P1** |
| A6. Fix deploy.sh | Low | Very Low | **P1** |
| A3. Structured logging | Medium | Medium | **P2** |
| A5. Config externalization | Medium | Medium | **P2** |
| B1-B7 (SaaS track) | Transformative | Very High | **P3** (only if commercializing) |
| C1-C7 (Features) | High | High | **P4** (after SaaS foundation) |
