import re
import time
import random
import calendar
import feedparser
import requests
from email.utils import formatdate
from datetime import datetime, timezone

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


def fetch_google_news(stock_name):
    # Small random delay to spread out concurrent requests
    time.sleep(random.uniform(0.2, 1.0))

    query = stock_name.replace(" ", "+")
    url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
    headers = {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "application/xml, text/xml, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        response = requests.get(url, headers=headers, timeout=15)
        feed = feedparser.parse(response.text)
    except Exception:
        return []

    articles = []
    for entry in feed.entries[:10]:
        published = ""
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            try:
                published = formatdate(calendar.timegm(entry.published_parsed), usegmt=True)
            except Exception:
                pass
        if not published and hasattr(entry, "published"):
            published = entry.published or ""

        if published:
            try:
                from email.utils import parsedate_to_datetime
                pub_dt   = parsedate_to_datetime(published)
                hours_old = (datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600
                if hours_old > 168:
                    continue
            except Exception:
                pass

        raw_title   = entry.get("title", "")
        clean_title = re.sub(r"\s*-\s*[\w][\w\s]{2,50}$", "", raw_title).strip()

        articles.append({
            "title":     clean_title or raw_title,
            "link":      entry.get("link", ""),
            "published": published,
        })

    return articles
