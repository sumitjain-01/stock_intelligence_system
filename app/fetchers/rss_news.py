"""
rss_news.py
-----------
Fetches news from RSS feeds AND Twitter via multiple methods.

Twitter fallback order:
  1. Nitter RSS (free, but instances go up/down)
  2. Direct tweet search via Google News RSS (always works)
"""

import requests
import xml.etree.ElementTree as ET


# ── WORKING NEWS RSS FEEDS ────────────────────
# Removed Business Standard (403) and CNBC TV18 (400)
NEWS_FEEDS = {
    "Moneycontrol":   "https://www.moneycontrol.com/rss/business.xml",
    "Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "ET Markets":     "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Hindu Business": "https://www.thehindubusinessline.com/markets/rssfeeds/markets.xml",
}

# ── TWITTER HANDLES ───────────────────────────
TWITTER_HANDLES = [
    "CNBCTV18Live",
    "ETNOWlive",
    "moneycontrolcom",
    "_Investor_Feed_",
]

# ── NITTER INSTANCES (updated working list) ───
NITTER_INSTANCES = [
    "https://nitter.poast.org",
    "https://nitter.privacydev.net",
    "https://nitter.nl",
    "https://nitter.1d4.us",
    "https://nitter.esmailelbob.xyz",
    "https://nitter.tiekoetter.com",
    "https://nitter.moomoo.me",
]


def _fetch_via_nitter(handle: str) -> list:
    """
    NO LONGER CALLED — see fetch_rss_news(). Every public Nitter instance is
    dead; this recorded 24,559 failures and zero successes before removal on
    7 Aug 2026. Kept only so the history is legible if Nitter ever revives.
    """
    headers = {"User-Agent": "Mozilla/5.0"}

    for instance in NITTER_INSTANCES:
        try:
            url  = f"{instance}/{handle}/rss"
            resp = requests.get(url, headers=headers, timeout=8)

            if resp.status_code != 200:
                continue
            if "<rss" not in resp.text[:500] and "<feed" not in resp.text[:500]:
                continue

            root   = ET.fromstring(resp.content)
            items  = root.findall(".//item")
            tweets = []

            for item in items[:15]:
                title = item.find("title")
                link  = item.find("link")
                if title is None:
                    continue
                text = (title.text or "").strip()
                lnk  = (link.text  or "").strip() if link is not None else ""
                # Skip retweets and replies
                if text.startswith("RT @") or text.startswith("R to @"):
                    continue
                if text:
                    tweets.append({
                        "source": f"Twitter @{handle}",
                        "title":  text,
                        "link":   lnk,
                    })

            if tweets:
                print(f"  ✅ @{handle}: {len(tweets)} tweets via {instance}")
                return tweets

        except Exception:
            continue

    return []


def _fetch_via_google_news(handle: str) -> list:
    """
    Fallback: search Google News RSS for tweets from this handle.
    Works even when all Nitter instances are down.
    """
    query = f"site:twitter.com+{handle}+OR+{handle}"
    url   = f"https://news.google.com/rss/search?q={handle}&hl=en-IN&gl=IN&ceid=IN:en"

    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if resp.status_code != 200:
            return []

        root  = ET.fromstring(resp.content)
        items = root.findall(".//item")
        news  = []

        for item in items[:5]:
            title = item.find("title")
            link  = item.find("link")
            if title is None:
                continue
            text = (title.text or "").strip()
            lnk  = (link.text  or "").strip() if link is not None else ""
            if text:
                news.append({
                    "source": f"Twitter @{handle}",
                    "title":  text,
                    "link":   lnk,
                })

        if news:
            print(f"  ✅ @{handle}: {len(news)} items via Google News fallback")
        return news

    except Exception:
        return []


def fetch_rss_news(items_per_source: int = 20) -> list:
    """
    Fetches from RSS feeds + Twitter handles.
    Twitter: tries Nitter first, falls back to Google News search.
    """
    news_items = []
    headers    = {"User-Agent": "Mozilla/5.0"}

    # ── Standard RSS ─────────────────────────
    for source, url in NEWS_FEEDS.items():
        print(f"Fetching RSS: {source}")
        try:
            resp = requests.get(url, headers=headers, timeout=15)

            if resp.status_code != 200:
                print(f"  {source}: HTTP {resp.status_code} — skipping")
                continue

            root  = ET.fromstring(resp.content)
            items = root.findall(".//item")
            print(f"  Found {len(items)} items")

            for item in items[:items_per_source]:
                title   = item.find("title")
                link    = item.find("link")
                pubdate = item.find("pubDate")
                if title is None:
                    continue
                title_text = (title.text or "").strip()
                link_text  = (link.text or "").strip() if link is not None else ""
                pub_text   = (pubdate.text or "").strip() if pubdate is not None else ""
                if title_text:
                    news_items.append({
                        "source":    source,
                        "title":     title_text,
                        "link":      link_text,
                        "published": pub_text,
                    })

        except Exception as e:
            print(f"  RSS Error ({source}): {e}")

    # ── Twitter via Google News ─────────────
    # Nitter was tried first until 7 Aug 2026 and removed: across the entire
    # log history it recorded 24,559 failures and zero successes — the public
    # instances are all dead. It cost up to 3.7 minutes of every cycle
    # (7 instances x 4 handles x 8s timeout) to always fall through to the
    # path below, which works. _fetch_via_nitter is kept for reference only.
    print("\nFetching Twitter handles...")
    for handle in TWITTER_HANDLES:
        tweets = _fetch_via_google_news(handle)
        if not tweets:
            print(f"  ❌ @{handle}: no items")
        news_items.extend(tweets)

    print(f"\nTotal RSS + Twitter items: {len(news_items)}")
    return news_items


if __name__ == "__main__":
    news = fetch_rss_news()
    print(f"\nTotal: {len(news)}\n")

    print("── Sample RSS ──")
    for n in [x for x in news if "Twitter" not in x["source"]][:3]:
        print(f"  [{n['source']}] {n['title'][:80]}")

    print("\n── Sample Twitter ──")
    for n in [x for x in news if "Twitter" in x["source"]][:5]:
        print(f"  [{n['source']}] {n['title'][:80]}")