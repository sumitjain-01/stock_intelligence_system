# Audit Index — Portfolio Radar

## Documents

| # | Document | Description |
|---|----------|-------------|
| 1 | [EXECUTIVE_SUMMARY.md](EXECUTIVE_SUMMARY.md) | System overview, feature table, news-to-alert lifecycle, key technical choices, limitations |
| 2 | [ARCHITECTURE.md](ARCHITECTURE.md) | Tech stack, Mermaid architecture diagram, component map (entry points, pipeline, fetchers, filters, AI, store, Telegram, deployment), data flow |
| 3 | [SOURCE_INVENTORY.md](SOURCE_INVENTORY.md) | All 15 news/data/AI sources with URLs, query methods, rate limiting, status, and limitations |
| 4 | [FEATURE_INVENTORY.md](FEATURE_INVENTORY.md) | 16 features documented with status, files, schedules, and implementation details |
| 5 | [DATA_MODEL.md](DATA_MODEL.md) | All JSON state files, CSV watchlists, output files, and configuration — schema, retention, thread safety, atomic writes |
| 6 | [AUTOMATIONS.md](AUTOMATIONS.md) | APScheduler jobs, systemd timers, pipeline sub-scheduling, watchdog logic, deployment automation, failure handling |
| 7 | [SAAS_READINESS.md](SAAS_READINESS.md) | 20-point SaaS checklist assessment, migration phases, effort estimates |
| 8 | [RISKS_AND_COMPETITION.md](RISKS_AND_COMPETITION.md) | Security risks (high/medium/low), reliability risks, compliance risks, competitive landscape, advantages and disadvantages |
| 9 | [ROADMAP.md](ROADMAP.md) | Three tracks (A: stabilize, B: multi-user SaaS, C: competitive advantage) with priority matrix |
| 10 | [AUDIT_INDEX.md](AUDIT_INDEX.md) | This file — links, methodology, limitations |

## Methodology

- **Scope**: Complete read-only audit of all source files in `/Users/sumitjain/Downloads/stock_intelligence_system/`
- **Files read**: ~35 Python files, 2 CSV watchlists, 2 deploy scripts, requirements.txt, .env.example, CLAUDE.md
- **Approach**: Systematic file-by-file reading of every source file, cross-referencing claims from CLAUDE.md and memory files against actual code
- **Date**: October 2026
- **Tool**: Claude Code (read-only audit, no source modifications)

## Key Counts Verified

| Metric | Value | Source |
|--------|-------|--------|
| Indian watchlist stocks | 99 | `indian_watchlist.csv` (100 lines incl. header) |
| Global watchlist stocks | 52 | `global_watchlist.csv` (53 lines incl. header) |
| Python source files | ~35 | Directory listing |
| Total pipeline line count | ~6,500 | Sum of all .py files |
| Active news sources | 11 | SOURCE_INVENTORY.md |
| Dead sources | 3 | BSE filings, BSE prices, Nitter |
| Operational features | 16 | FEATURE_INVENTORY.md |
| JSON state files | 15 | DATA_MODEL.md |
| Scheduled jobs (APScheduler) | 6 | AUTOMATIONS.md |
| Systemd timers | 5 | AUTOMATIONS.md |
| Automated tests | 0 | No `tests/` directory exists |

## Limitations of This Audit

1. **No runtime verification**: This is a static code review. No server access, no log analysis, no live testing.
2. **Systemd unit files not reviewed**: Timer schedules are inferred from code comments and CLAUDE.md, not from actual `.timer`/`.service` files on the server.
3. **Server configuration not reviewed**: nginx config, Tor setup, firewall rules, and OS-level settings are not audited.
4. **No performance profiling**: Memory usage claims are from project documentation, not measured.
5. **Line numbers approximate**: File contents may have shifted since this audit if edits were made concurrently.
6. **No third-party dependency audit**: `requirements.txt` packages not reviewed for vulnerabilities.
