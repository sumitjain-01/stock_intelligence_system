"""
unlisted_news.py
----------------
Daily news digest for unlisted (pre-IPO) Indian companies. Runs once a day at
4:00 PM IST from a systemd timer (`run_briefing.py unlisted`) and sends ONE
message — only when something new and material was reported.

Unlisted companies have no NSE filings and no Yahoo price. Sources:
  1. Google News — each company is searched with the query in
     unlisted_watchlist.csv (quoted names; add a brand name there if a company
     is better known by it), plus a second corporate-events search.
  2. Unlisted-share dealer blogs (Stockify, Planify) — they report corporate
     actions such as rights issues that never reach news sites (HDFC
     Securities' Oct 2026 rights issue was only on Stockify). Read through the
     sitemaps their robots.txt publish; an article is new if its URL wasn't in
     the sitemap last time, and it matches a company if a quoted name from
     its query appears in the URL slug. One AI call then keeps only headlines that are really
about that company and material (funding, IPO/DRHP, results, stake sales,
regulator action, leadership, M&A…) and drops namesakes, broker stock tips,
listicles and repeats. The headlines themselves are sent as published — the
AI never writes the news, so nothing can be invented.

Kept separate from the listed-stock pipeline on purpose: these items are NOT
written to sent_alerts.json, so briefings, the Results tab and alert stats are
unaffected. History and dedup memory live in data/unlisted_news.json.
"""

import os
import re
import csv
import json
import html
import asyncio
import calendar
import urllib.parse
import requests
import feedparser
from pathlib import Path
from datetime import datetime, timedelta, timezone

from app.telegram.bot_sender import send_india

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parent.parent.parent
WATCHLIST = ROOT / "unlisted_watchlist.csv"
STATE = ROOT / "data" / "unlisted_news.json"

LOOKBACK = "3d"            # Google News window; the seen-list stops repeats
MAX_AGE_DAYS = 4           # enforced here too: Google ignores when: on long OR queries
SEEN_DAYS = 30             # how long a headline is remembered
PER_COMPANY = 15           # newest headlines per company passed to the AI
MAX_CHARS = 3800           # Telegram's limit is 4096

# Second search per company, for corporate events only. Without it a busy name
# like HDFC Securities returns ~15 broker stock-tip headlines a day, which can
# push real company news (a rights issue, results) out of the newest-15 cut.
EVENT_WORDS = ('"rights issue" OR "bonus issue" OR "stock split" OR buyback OR dividend OR IPO OR DRHP '
               'OR results OR profit OR loss OR revenue OR valuation OR funding OR raises OR "stake" '
               'OR acquisition OR acquires OR merger OR CEO OR appoints OR resigns OR RBI OR SEBI OR penalty '
               'OR "board approves" OR "share allotment" OR unlisted')

# Dealer sitemaps. UnlistedZone and Precize were checked (Nov 2026) and left out:
# their sitemaps re-stamp every URL daily and have no blog section to diff.
DEALER_SITEMAPS = [
    ("Stockify", "https://stockify.net.in/post-sitemap.xml"),
    ("Planify",  "https://www.planify.in/sitemap-planify-news.xml"),
    ("Planify",  "https://www.planify.in/sitemap-articles.xml"),
]
DEALER_FIRST_RUN_DAYS = 7  # first sight of a dated sitemap: report its last week only

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

FILTER_PROMPT = """You screen news headlines for an investor who holds UNLISTED (pre-IPO) shares of Indian companies.

Each candidate is: [id] COMPANY | headline | source | date. Stockify and Planify are unlisted-share dealer blogs: they are a valid source for company corporate actions and results.
Return JSON: {"keep": [{"id": <id>, "event": "<short label of the underlying event, e.g. 'Q2 FY27 results' or 'RBI SFB approval'>"}, ...]}

Keep a headline only if BOTH are true:
1. It is about that exact company, or the brand/subsidiary shown in brackets after its name (e.g. Yarn Bazaar, Fino Payments Bank, Junio, IGP). Drop namesakes and unrelated uses of the words (e.g. "neuron" in science news, IGP meaning a police Inspector General).
2. It reports something material about the company itself: corporate actions (rights issue, bonus, split, buyback, dividend, share allotment), fundraising or valuation, IPO / DRHP / listing plans, financial results or profit/loss, stake sales or share transfers, mergers/acquisitions, regulator or court action (RBI, SEBI, licences), leadership changes, major contracts, expansion, product launches, plant/store openings, layoffs, ratings.

Always drop:
- HDFC Securities acting as a broker: stock picks, target prices, "stocks to buy", market outlooks, technical views, analyst quotes about other companies. Keep only news about HDFC Securities as a business (results, IPO, CEO, licences, penalties, products).
- Everyday incidents with no investor relevance: accidents, driver/rider/customer disputes, assaults, safety or service complaints, fare rants, viral social-media posts, local strikes or protests. Keep them only if they lead to regulator/government action against the company (ban, licence suspension, penalty) or a material business impact.
- For ANI Technologies (Ola Cabs): drop news about Ola Electric and Krutrim — they are separate companies — unless the news is about ANI Technologies / Ola Consumer itself (e.g. its own IPO, funding, results, valuation, stake changes). Ola Electric is the listed one, so news of share pledges, rights issues, promoter stake moves or share prices that just says "Ola" is Ola Electric — drop it unless the headline clearly names Ola Cabs, Ola Consumer, ANI Technologies or ride-hailing. But a fund marking down or revaluing "Ola" (e.g. Vanguard cutting its valuation in $ billions/millions) is ANI Technologies — keep it: being unlisted, ANI has a valuation, not a share price.
- Listicles, "top unlisted shares", company-profile/database pages (Tracxn, Crunchbase), LinkedIn posts, job ads, sponsored content.
- A headline that repeats a story in ALREADY SENT.
- Duplicates: headlines about the same event (e.g. the same quarterly results, the same funding round, the same RBI decision) are duplicates even when worded differently, from different outlets or dated a day or two apart. Keep exactly ONE per event — the most informative, preferring a major business outlet. Never list two ids with the same event label.

If nothing qualifies, return {"keep": []}."""


# ── storage ─────────────────────────────────────────────────────────────

def _read_state() -> dict:
    try:
        d = json.loads(STATE.read_text())
    except Exception:
        d = {}
    d.setdefault("seen", {})
    d.setdefault("sent", [])
    return d


def _write_state(d: dict):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    os.replace(tmp, STATE)


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def load_unlisted_watchlist() -> list:
    with open(WATCHLIST, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if (r.get("name") or "").strip()]


# ── fetch ───────────────────────────────────────────────────────────────

def _search(query: str) -> list:
    url = ("https://news.google.com/rss/search?q="
           + urllib.parse.quote(f"{query} when:{LOOKBACK}") + "&hl=en-IN&gl=IN&ceid=IN:en")
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.text).entries:
        raw = e.get("title", "")
        source = (e.get("source") or {}).get("title", "")
        title = raw[: -len(source) - 3].strip() if source and raw.endswith(" - " + source) else raw
        ts = calendar.timegm(e.published_parsed) if e.get("published_parsed") else 0
        if not ts or datetime.now(timezone.utc).timestamp() - ts > MAX_AGE_DAYS * 86400:
            continue
        out.append({"title": title, "source": source, "link": e.get("link", ""), "ts": ts})
    out.sort(key=lambda a: a["ts"], reverse=True)
    return out[:PER_COMPANY]


def _slug_terms(row: dict) -> list:
    """URL-slug forms of the quoted names in a company's query: "Yarn Bazaar" → "yarn-bazaar"."""
    names = re.findall(r'"([^"]+)"', row.get("query") or "") or [row["name"]]
    return [re.sub(r"[^a-z0-9]+", "-", n.lower().replace(".com", "")).strip("-") for n in names]


def _page_title(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    m = (re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', r.text)
         or re.search(r"<title>(.*?)</title>", r.text, re.S))
    t = html.unescape(m.group(1)).strip() if m else ""
    return re.sub(r"\s*[|–-]\s*(Stockify|Planify)\s*$", "", t)


def _dealer_items(state: dict) -> list:
    """New dealer-blog articles about watched companies. Updates state["dealer_urls"] in memory."""
    rows = load_unlisted_watchlist()
    terms = [(row["name"].strip(), _slug_terms(row)) for row in rows]
    known_all = state.setdefault("dealer_urls", {})
    now = datetime.now(timezone.utc).timestamp()
    out = []
    for source, sm in DEALER_SITEMAPS:
        try:
            r = requests.get(sm, headers=HEADERS, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print(f"  ⚠️  {source} sitemap failed ({type(e).__name__})")
            continue
        urls = {}
        for block in re.findall(r"<url>(.*?)</url>", r.text, re.S):
            loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block)
            mod = re.search(r"<lastmod>\s*(.*?)\s*</lastmod>", block)
            if loc:
                urls[html.unescape(loc.group(1))] = mod.group(1) if mod else ""
        first = sm not in known_all
        known = set(known_all.get(sm, []))
        hits = 0
        for url, mod in urls.items():
            if url in known:
                continue
            ts = 0
            if mod:
                try:
                    ts = datetime.fromisoformat(mod.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    pass
            if first and (not ts or now - ts > DEALER_FIRST_RUN_DAYS * 86400):
                continue           # baseline: don't report a site's whole archive
            slug = "-" + url.rstrip("/").rsplit("/", 1)[-1].lower() + "-"
            company = next((n for n, ts_ in terms if any(f"-{t}-" in slug for t in ts_ if t)), None)
            if not company:
                continue
            try:
                title = _page_title(url)
            except Exception:
                title = slug.strip("-").replace("-", " ").capitalize()
            out.append({"title": title, "source": source, "link": url, "ts": ts or now, "company": company})
            hits += 1
        known_all[sm] = sorted(known | set(urls))
        print(f"  {source} ({sm.rsplit('/', 1)[-1]}): {len(urls)} articles, {hits} new about your companies"
              + (" [first run — baseline saved]" if first else ""))
    return out


def collect(state: dict) -> tuple:
    """Returns (candidates not seen before, number of companies that failed to fetch)."""
    seen = state["seen"]
    cands, failed = [], 0
    for row in load_unlisted_watchlist():
        name = row["name"].strip()
        query = (row.get("query") or "").strip() or f'"{name}"'
        try:
            arts = _search(query)
            have = {_norm(a["title"]) for a in arts}
            arts += [a for a in _search(f"({query}) ({EVENT_WORDS})") if _norm(a["title"]) not in have]
        except Exception as e:
            failed += 1
            print(f"  ⚠️  {name}: Google News failed ({type(e).__name__})")
            continue
        new = [a for a in arts if _norm(a["title"]) not in seen]
        print(f"  {name}: {len(arts)} headlines, {len(new)} new")
        for a in new:
            a["company"] = name
            cands.append(a)
    cands += [a for a in _dealer_items(state) if _norm(a["title"]) not in seen]
    return cands, failed


# ── AI filter ───────────────────────────────────────────────────────────

def ai_filter(cands: list, recent_sent: list) -> list:
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("No OPENAI_API_KEY")
    lines = []
    for i, a in enumerate(cands):
        d = datetime.fromtimestamp(a["ts"], IST).strftime("%d %b") if a["ts"] else "?"
        lines.append(f"[{i}] {a['company']} | {a['title']} | {a['source']} | {d}")
    already = "\n".join(f"- {s['company']} | {s['title']}" for s in recent_sent) or "(none)"
    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json; charset=utf-8"},
        data=json.dumps({
            "model": "gpt-4.1", "temperature": 0, "max_tokens": 400,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": FILTER_PROMPT},
                         {"role": "user", "content": f"ALREADY SENT (last 7 days):\n{already}\n\nCANDIDATES:\n" + "\n".join(lines)}],
        }, ensure_ascii=False).encode("utf-8"),
        timeout=90,
    )
    r.raise_for_status()
    keep = json.loads(r.json()["choices"][0]["message"]["content"]).get("keep", [])
    ids, events = [], set()
    for k in keep:
        i = k.get("id") if isinstance(k, dict) else k
        if not str(i).isdigit() or int(i) >= len(cands):
            continue
        # Belt and braces: the model sometimes keeps two reports of one event
        ev = (cands[int(i)]["company"], _norm(str(k.get("event", "")) if isinstance(k, dict) else str(i)))
        if ev[1] and ev in events:
            continue
        events.add(ev)
        ids.append(int(i))
    return [cands[i] for i in sorted(set(ids))]


# ── message ─────────────────────────────────────────────────────────────

def _real_url(link: str) -> str:
    """Publisher's own URL. Google News links are redirects; decoding works ~half the time."""
    if "news.google.com" not in link:
        return link
    try:
        from app.fetchers.gnews_decoder import decode_google_news_url
        url = decode_google_news_url(link) or ""
    except Exception:
        url = ""
    return url if url.startswith("http") and "news.google.com" not in url else ""


def no_news_message(n_companies: int) -> str:
    now = datetime.now(IST)
    return (f"🔒 <b>Unlisted Stocks — News</b>\n📅 {now.strftime('%-d %b %Y')}\n\n"
            f"No important news today on your {n_companies} unlisted companies.")


def format_messages(items: list) -> list:
    """One or more Telegram-sized messages, grouped by company."""
    now = datetime.now(IST)
    head = f"🔒 <b>Unlisted Stocks — News</b>\n📅 {now.strftime('%-d %b %Y')}"
    blocks = []
    for company in dict.fromkeys(a["company"] for a in items):
        lines = [f"🏢 <b>{html.escape(company)}</b>"]
        for a in [x for x in items if x["company"] == company]:
            d = datetime.fromtimestamp(a["ts"], IST).strftime("%-d %b") if a["ts"] else ""
            meta = " · ".join(p for p in (html.escape(a["source"], quote=False), d) if p)
            line = f"• {html.escape(a['title'], quote=False)}\n   <i>{meta}</i>"
            if a.get("url"):        # real article address, shown in full so it can be copied/shared
                line += f"\n   🔗 {html.escape(a['url'], quote=False)}"
            else:                   # Google News redirect: too long to show, so hide behind text
                line += f"\n   🔗 <a href=\"{html.escape(a['link'], quote=True)}\">Open article</a>"
            lines.append(line)
        blocks.append("\n".join(lines))
    msgs, cur = [], head
    for b in blocks:
        if len(cur) + len(b) + 2 > MAX_CHARS:
            msgs.append(cur)
            cur = head + " (contd.)"
        cur += "\n\n" + b
    msgs.append(cur)
    return msgs


# ── run ─────────────────────────────────────────────────────────────────

def _remember(state: dict, cands: list, sent: list):
    today = datetime.now(IST).strftime("%Y-%m-%d")
    for a in cands:
        state["seen"][_norm(a["title"])] = today
    cutoff = (datetime.now(IST) - timedelta(days=SEEN_DAYS)).strftime("%Y-%m-%d")
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    for a in sent:
        state["sent"].append({"date": today, "company": a["company"], "title": a["title"],
                              "source": a["source"], "link": a["link"]})
    state["last_run"] = {"at": datetime.now(IST).isoformat(timespec="seconds"),
                         "candidates": len(cands), "sent": len(sent)}
    _write_state(state)


def build() -> tuple:
    state = _read_state()
    cands, failed = collect(state)
    total = len(load_unlisted_watchlist())
    if failed and failed == total:
        raise RuntimeError("Google News failed for every company")
    if not cands:
        return state, cands, []
    week_ago = (datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d")
    recent = [s for s in state["sent"] if s.get("date", "") >= week_ago]
    keep = ai_filter(cands, recent)
    for a in keep:
        a["url"] = _real_url(a["link"])
    return state, cands, keep


async def send_unlisted_news():
    print("\n🔒 Checking unlisted-company news...")
    state, cands, keep = build()
    print(f"  {len(cands)} new headlines, {len(keep)} worth sending")
    if not keep:
        # Sumit asked for a daily "nothing today" note, so silence never
        # leaves them wondering whether the check ran.
        ok = await send_india(no_news_message(len(load_unlisted_watchlist())))
        if ok is False:
            raise RuntimeError("Unlisted news delivery failed")
        _remember(state, cands, [])
        print("✅ Nothing new — 'no news' message sent")
        return
    for msg in format_messages(keep):
        ok = await send_india(msg)
        if ok is False:
            raise RuntimeError("Unlisted news delivery failed")
    _remember(state, cands, keep)
    print("✅ Unlisted news sent!")


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if len(sys.argv) > 1 and sys.argv[1] == "send":
        asyncio.run(send_unlisted_news())
    else:
        # Preview only: prints the message, sends nothing, remembers nothing.
        _, cands, keep = build()
        print(f"\n{len(cands)} new headlines → {len(keep)} kept\n")
        print("\n\n----- next message -----\n\n".join(format_messages(keep)) if keep else no_news_message(len(load_unlisted_watchlist())))
