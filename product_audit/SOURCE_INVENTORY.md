# Source Inventory — Portfolio Radar

Every news and data source used by the system, with implementation details.

## News Sources

### 1. Google News RSS

| Field | Value |
|-------|-------|
| **Type** | RSS feed search |
| **File** | `app/fetchers/google_news.py` (L19-67) |
| **Query method** | HTTP GET to `https://news.google.com/rss/search?q={stock_name}&hl=en-IN&gl=IN&ceid=IN:en` |
| **Frequency** | Indian: every pipeline cycle (15/30 min). Global: every 30 min. |
| **Coverage** | All 99 Indian stocks (searched by `{symbol} stock news India`), all 52 global stocks (searched by company name) |
| **Rate limiting** | Random 0.2-1.0s delay per request. ThreadPoolExecutor: 4 workers (Indian), 10 workers (global). Retry on empty results with 3s delay. |
| **VIP treatment** | VIP stocks get additional targeted searches using pipe-separated `search_alias` field from CSV (`hybrid_runner.py` L708-737) |
| **Article limit** | 10 articles per stock from feed, capped to 3 per cycle (5 for VIP/hot stocks) (`hybrid_runner.py` L786) |
| **Freshness** | 168 hours max from feed; 48 hours for Indian, 72 hours for VIP in pipeline |
| **URL decoding** | Google News redirect URLs decoded via `gnews_decoder.py` using batchexecute endpoint (~50% success rate) |
| **Status** | **Operational** |
| **Limitations** | Rate-limited by Google; no SLA; redirect URL decoding is fragile; articles from 7+ days ago are silently filtered |

### 2. NSE India Corporate Announcements

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/nse_filings.py` (L66-127) |
| **URL** | `https://www.nseindia.com/api/corporate-announcements` |
| **Query method** | GET with params: `index=equities`, `from_date=today`, `to_date=today` |
| **Frequency** | Every Indian pipeline cycle, only during filing hours (9 AM - 6 PM IST) |
| **Session handling** | Cached session with 15-minute TTL, randomized User-Agent from pool of 6, randomized Accept-Language |
| **Response caching** | 10-minute cache of full response to avoid duplicate API calls |
| **Retry** | 3 attempts with randomized 3-6s delay multiplied by attempt number |
| **Matching** | Filtered by NSE symbol against watchlist |
| **Status** | **Operational** (replaced BSE filings Sep 2026) |
| **Limitations** | NSE blocks requests without proper cookie handshake; cloud IPs sometimes blocked |

### 3. RSS Financial News

| Field | Value |
|-------|-------|
| **Type** | RSS/XML feeds |
| **File** | `app/fetchers/rss_news.py` (L131-187) |
| **Feeds** | Economic Times (`rssfeeds/1977021501.cms`), ET Markets (`rssfeeds/2146842.cms`), Livemint (`/rss/markets`) |
| **Removed feeds** | Business Standard (403), CNBC TV18 (400) |
| **Twitter** | 4 handles (CNBCTV18Live, ETNOWlive, moneycontrolcom, _Investor_Feed_) via Google News search fallback |
| **Nitter** | Dead — 24,559 failures, zero successes. Code kept but no longer called (L43-89). |
| **Frequency** | Every Indian pipeline cycle |
| **Matching** | Matched to stocks via `stock_matcher.py` (name/ticker matching) |
| **Freshness** | 96 hours (4 days to cover weekends) |
| **Status** | **Operational** |
| **Limitations** | Only 3 Indian financial RSS feeds active; Twitter coverage relies on Google News search fallback which is imprecise |

### 4. SEC EDGAR Filings

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/sec_filings.py` (L96-185) |
| **URL** | `https://data.sec.gov/submissions/CIK{cik}.json` |
| **Ticker map** | `https://www.sec.gov/files/company_tickers.json` (cached 24 hours in `data/sec_ticker_cik.json`) |
| **Tracked forms** | 8-K (Material events), 10-Q (Quarterly), 10-K (Annual), 6-K (Foreign issuer), 20-F (Foreign annual) |
| **High-signal 8-K items** | 1.01 Material Agreement, 2.02 Earnings, 2.01 Acquisition, 5.02 Leadership, 7.01 Guidance, 8.01 Material Event |
| **Lookback** | 7 days |
| **User-Agent** | `PortfolioRadar sumitsanghavi09@gmail.com` (SEC requirement) |
| **Rate limit** | 0.12s delay between requests (SEC allows max 10/sec) |
| **Filing text** | Extracted via `pdf_parser.py` — HTML parsing with BeautifulSoup or PDF via pdfplumber |
| **Status** | **Operational** |
| **Limitations** | Only covers US-listed stocks (alpha-only tickers); Asian stocks skipped by design |

### 5. BSE India Filings (DEAD)

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/bse_filings.py` (341 lines) |
| **Status** | **Dead** — BSE permanently blocked Oracle Cloud IPs in September 2026 |
| **Note** | Code still exists; called in `briefing_runner.py` fallback path only. Skip comment in `hybrid_runner.py` L285. |

## Price Sources

### 6. Yahoo Finance Chart API

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/global_movers.py`, `app/fetchers/heatmap.py`, `app/fetchers/indices.py` |
| **URL** | `https://query1.finance.yahoo.com/v8/finance/chart/{symbol}` |
| **Used for** | Indian movers (`.NS`/`.BO` suffix), global movers, heatmap prices, index levels, weekly performance |
| **Symbol mapping** | Custom map for non-US tickers: Hong Kong (`.HK`), Tokyo (`.T`), Paris (`.PA`), etc. (`heatmap.py` L110-124, `global_movers.py` L27-42) |
| **Rate limiting** | 0.1s delay between requests; randomized 0.05-0.15s in heatmap |
| **Status** | **Operational** |
| **Limitations** | No SLA; no auth; may change without notice; 15-min delayed data for some exchanges |

### 7. NSE India Price API

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/corporate_actions.py` (function `fetch_nse_price`) |
| **URL** | `https://www.nseindia.com/api/quote-equity?symbol={sym}` |
| **Used for** | Live price in Indian stock alerts |
| **Session** | Requires cookie handshake (GET nseindia.com first) |
| **Status** | **Operational** (but returns 403 to some cloud IPs; Yahoo Finance used as primary for movers) |

### 8. BSE India Price API (Partial)

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/corporate_actions.py` (function `fetch_bse_price`) |
| **Status** | **Blocked** — same IP block as BSE filings. Used only as fallback in command handler. |

## Institutional Flow Sources

### 9. NSE FII/DII Data

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/fetchers/fii_dii.py` (L70-139) |
| **URL** | `https://www.nseindia.com/api/fiidiiTradeReact` |
| **Frequency** | Once daily, after 7:30 PM IST |
| **Status** | **Operational** |

### 10. NSE Corporate Actions (Dividends)

| Field | Value |
|-------|-------|
| **Type** | REST API (JSON) |
| **File** | `app/scheduler/dividend_digest.py` (L65-86) |
| **URL** | `https://www.nseindia.com/api/corporates-corporateActions?index=equities&subject=Dividend` |
| **Lookback** | 30 days |
| **Status** | **Operational** |

### 11. NSE Bulk/Block Deals

| Field | Value |
|-------|-------|
| **File** | `app/fetchers/bulk_deals.py` (137 lines) |
| **Status** | **Operational** |

### 12. NSE Insider Trading

| Field | Value |
|-------|-------|
| **File** | `app/fetchers/insider_trading.py` (190 lines) |
| **Status** | **Operational** |

## AI Services

### 13. OpenAI GPT-4.1

| Field | Value |
|-------|-------|
| **File** | `app/ai/news_analyzer.py` (L201-268), `app/ai/briefing_synthesizer.py` (L68-91) |
| **URL** | `https://api.openai.com/v1/chat/completions` |
| **Model** | `gpt-4.1` |
| **Max tokens** | 900 (analysis), 1800 (briefing synthesis) |
| **Retry** | 4 attempts with exponential backoff (5s, 10s, 20s, 40s) on 429/529 |
| **Cost** | ~Rs465/month actual spend |
| **Status** | **Operational** |

### 14. OpenAI Embeddings (text-embedding-3-small)

| Field | Value |
|-------|-------|
| **File** | `app/filters/story_dedup.py` (L55-66) |
| **Used for** | Semantic story deduplication |
| **Cost** | $0.02/1M tokens (~negligible) |
| **Status** | **Operational** |

### 15. OpenAI Admin Costs API

| Field | Value |
|-------|-------|
| **File** | `app/fetchers/openai_cost.py` (L61-116) |
| **URL** | `https://api.openai.com/v1/organization/costs` |
| **Requires** | `OPENAI_ADMIN_KEY` (sk-admin-... with api.usage.read) |
| **Status** | **Operational** |

## Source Status Summary

| Source | Status | Notes |
|--------|--------|-------|
| Google News RSS | Operational | Primary news source for both Indian and global |
| NSE Filings | Operational | Replaced BSE Sep 2026 |
| RSS (ET, Livemint) | Operational | 3 feeds active |
| SEC EDGAR | Operational | US-listed stocks only |
| Yahoo Finance | Operational | Prices, movers, indices, heatmaps |
| NSE FII/DII | Operational | Daily institutional flows |
| NSE Dividends | Operational | Weekly digest |
| NSE Bulk/Block Deals | Operational | Per-cycle |
| NSE Insider Trading | Operational | Per-cycle |
| OpenAI GPT-4.1 | Operational | Analysis + synthesis |
| OpenAI Embeddings | Operational | Semantic dedup |
| BSE Filings | Dead | IP blocked |
| BSE Prices | Dead | IP blocked |
| Nitter (Twitter RSS) | Dead | All instances down |
