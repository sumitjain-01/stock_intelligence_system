import re
import time
import calendar
import feedparser
import requests
from email.utils import formatdate
from datetime import datetime, timezone


def fetch_google_news(stock_name):
    query = stock_name.replace(" ", "+")
    url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
    headers = {
        "User-Agent": "Mozilla/5.0"
    }

    try:
        response = requests.get(url, headers=headers, timeout=15)
        feed = feedparser.parse(response.text)
    except Exception:
        return []

    articles = []
    for entry in feed.entries[:10]:   # fetch 10 so freshness filter has enough to work with
        # Prefer published_parsed (struct_time) → convert to RFC 2822 string
        # Fallback to published string, then empty
        published = ""
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            try:
                # calendar.timegm treats struct_time as UTC (feedparser always gives UTC)
                published = formatdate(calendar.timegm(entry.published_parsed), usegmt=True)
            except Exception:
                pass
        if not published and hasattr(entry, "published"):
            published = entry.published or ""

        # Hard cut: skip articles older than 7 days at the fetcher level
        if published:
            try:
                from email.utils import parsedate_to_datetime
                pub_dt   = parsedate_to_datetime(published)
                hours_old = (datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600
                if hours_old > 168:   # 7 days
                    continue
            except Exception:
                pass  # unparseable date → let pipeline decide

        # Strip " - Source Name" suffix that Google News appends to every title
        # e.g. "POSCO signs deal - Korea Herald" → "POSCO signs deal"
        raw_title   = entry.get("title", "")
        clean_title = re.sub(r"\s*-\s*[\w][\w\s]{2,50}$", "", raw_title).strip()

        articles.append({
            "title":     clean_title or raw_title,
            "link":      entry.get("link", ""),
            "published": published,
        })

    return articles

