# Risks and Competition — Portfolio Radar

## Security Risks

### High Severity

| Risk | Details | Mitigation |
|------|---------|------------|
| **API keys in .env** | OpenAI, Telegram, Discord tokens stored in plaintext `.env` file on server | `.env` is gitignored; server access is SSH-only. No secrets vault or rotation policy. |
| **No authentication on dashboard** | Dashboard on port 8443 is publicly accessible with no login | nginx serves static HTML; watchlist edit CGI has no auth. Anyone with the IP can view system status and modify the watchlist. |
| **CGI watchlist edit** | `cgi/watchlist_edit.py` accepts POST requests to add/remove stocks with no CSRF or auth | An attacker could manipulate the watchlist if they discover the server IP and port. |
| **Tor proxy single point** | All Telegram traffic routes through local Tor on port 9050 | If Tor crashes, all Telegram delivery silently fails. No fallback. |

### Medium Severity

| Risk | Details | Mitigation |
|------|---------|------------|
| **os.execv in /add command** | `/add` Telegram command restarts the entire bot process via `os.execv(sys.executable, ...)` (`command_handler.py` L273) | Any in-flight pipeline processing is killed. Race condition if pipeline is mid-write to JSON files. |
| **No input validation on Telegram commands** | Command arguments parsed with basic `.split()`, minimal sanitization | Single trusted user mitigates this, but `/add` writes directly to CSV. |
| **Email in SEC User-Agent** | `sumitsanghavi09@gmail.com` hardcoded in SEC EDGAR User-Agent header (`sec_filings.py` L24) | Required by SEC policy; not a secret, but ties the system to a personal identity. |
| **Thread safety gaps** | `story_embeddings.json` and some other files use thread locks, but briefing runners (separate processes) share the same JSON files with no cross-process locking | In practice, systemd timer schedules avoid overlap. No file corruption observed. |

### Low Severity

| Risk | Details |
|------|---------|
| **Dead code** | BSE fetchers (`bse_filings.py`, `bse_results.py`), Nitter code in `rss_news.py`, legacy Anthropic/Groq key references — increases attack surface and maintenance burden |
| **No log rotation** | `print()` to stdout; systemd journal handles rotation, but no structured log analysis |
| **Hardcoded USD/INR rate** | `USD_INR = 96` in `openai_cost.py` — cost display drifts with exchange rate |

## Reliability Risks

| Risk | Impact | Likelihood | Mitigation |
|------|--------|------------|------------|
| **OOM kill** | Bot restarts, loses in-flight work | High (weekly) | Watchdog detects and restarts within 5 min. pdfplumber flush_cache fix reduced frequency. |
| **Google News rate limiting** | Missed news for affected stocks | Medium | Randomized User-Agent pool, 0.2-1.0s delays, retry on empty. No exponential backoff. |
| **NSE API blocking** | No Indian filings or prices | Medium | Session cache with 15-min TTL, randomized headers. BSE was permanently blocked — NSE could follow. |
| **Yahoo Finance API changes** | No prices, heatmaps, or movers | Low-Medium | Undocumented API with no SLA. No fallback price source. |
| **OpenAI outage** | No AI analysis; briefings degrade to raw titles | Low | Retry with backoff (4 attempts). Briefing falls back to title listing. |
| **Tor outage** | All Telegram delivery fails | Low-Medium | Discord continues independently. No alert for Tor failure specifically. |
| **Server hardware failure** | Complete outage | Low | No redundancy, no backup server. Oracle Cloud free tier. |
| **JSON file corruption** | Alert spam (seen_news), lost briefing data, duplicate alerts | Very Low | Atomic writes via tmp + os.replace. Never observed. |

## Compliance Risks

| Area | Status | Notes |
|------|--------|-------|
| **SEBI regulations** | Not applicable | Personal use, not providing advice to others. Post-AI filter blocks routine SEBI compliance filings. |
| **SEC fair use** | Compliant | Rate-limited to well under SEC's 10 req/sec limit. Identifies with email per SEC policy. |
| **Google ToS** | Grey area | RSS scraping is standard, but batchexecute URL decoding may violate Google's ToS. |
| **Yahoo Finance ToS** | Grey area | Using undocumented chart API without authentication. Explicitly against Yahoo's ToS for commercial use. |
| **NSE data usage** | Grey area | Automated scraping of NSE APIs. Personal use likely tolerated; commercial redistribution would not be. |
| **OpenAI usage policy** | Compliant | Standard API usage for text analysis. |
| **Data protection** | Not applicable | Single user, no third-party data collected. |

## Competitive Landscape

### Direct Competitors (India-focused stock alerts)

| Product | Strengths vs Portfolio Radar | Weaknesses vs Portfolio Radar |
|---------|------------------------------|-------------------------------|
| **Screener.in** | Established brand, fundamental data, screening tools | No real-time news alerts, no AI summarization |
| **Trendlyne** | Comprehensive data, institutional-grade analytics | Expensive, alert overload, no personalized AI summary |
| **MoneyControl** | Massive news coverage, mobile app | Generic alerts, no AI curation, heavy advertising |
| **StockEdge** | Technical + fundamental analysis, mobile app | Alert fatigue, no cross-market coverage |
| **Tickertape** | Clean UI, screeners, mutual fund data | Limited alert customization, no global coverage |

### Direct Competitors (Global stock alerts)

| Product | Strengths | Weaknesses |
|---------|-----------|------------|
| **Bloomberg Terminal** | Definitive source, institutional grade | $24,000/year, massive overkill for personal use |
| **Benzinga Pro** | Fast news, real-time squawk | US-centric, no Indian market depth |
| **TradingView alerts** | Price alerts, technical conditions | No news summarization, no filing analysis |
| **Seeking Alpha** | Deep analysis, earnings transcripts | Delayed, opinion-heavy, subscription fatigue |

### Portfolio Radar's Competitive Advantages

1. **Cross-market in one feed**: Indian NSE filings + US SEC filings + global Google News in a single Telegram stream. No competitor does this.
2. **AI noise reduction**: Multi-layer filter pipeline (freshness + signal + title dedup + semantic dedup + junk regex + post-AI compliance filter) means very low false positive rate.
3. **Zero-friction delivery**: Alerts arrive in Telegram/Discord — no app to open, no website to check. Briefings synthesize the day automatically.
4. **Fully customizable**: Owner can add/remove stocks, tune filters, adjust schedules, modify AI prompts. No product constraints.
5. **Cost**: ~Rs 465/month (OpenAI) + free Oracle Cloud server. Competitors charge Rs 500-25,000/month.
6. **VIP/momentum intelligence**: Automatic escalation for stocks moving >3% or marked priority — more aggressive coverage when it matters.

### Portfolio Radar's Competitive Disadvantages

1. **No mobile app**: Telegram is the interface. No charts, no screening, no portfolio tracking.
2. **Single user**: Cannot scale without major rewrite.
3. **No historical data**: Only 35 days of alert history. No backtesting, no trend analysis.
4. **Fragile sources**: Depends on undocumented APIs (Yahoo, NSE) that could break or block at any time.
5. **No real-time price alerts**: Only news-based alerts. No "alert me when RELIANCE crosses 3000."
6. **No fundamental data**: No PE ratios, no earnings estimates, no balance sheet data.
