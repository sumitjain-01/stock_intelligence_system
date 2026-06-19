"""
gnews_decoder.py
----------------
Resolves a Google News RSS redirect link (news.google.com/rss/articles/CBMi...)
to the REAL publisher article URL, using Google's internal "batchexecute" endpoint.

This is inherently fragile — Google changes the scheme periodically. Every step is
wrapped defensively and returns None on any failure so callers can fall back to the
headline. Results are cached in-process to avoid re-decoding the same link.
"""

import re
import json
import requests
from urllib.parse import quote

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
}

_CACHE = {}   # gid -> real url (or None)


def _extract_gid(gnews_url: str) -> str:
    try:
        return gnews_url.split("/articles/")[1].split("?")[0]
    except Exception:
        return ""


def decode_google_news_url(gnews_url: str, timeout: int = 15):
    """Return the real publisher URL for a Google News RSS link, or None."""
    if not gnews_url or "news.google.com" not in gnews_url:
        return gnews_url or None

    gid = _extract_gid(gnews_url)
    if not gid:
        return None
    if gid in _CACHE:
        return _CACHE[gid]

    result = None
    try:
        # Step 1 — signature + timestamp from the article shell page
        r = requests.get(f"https://news.google.com/rss/articles/{gid}",
                         headers=_HEADERS, timeout=timeout)
        sig = re.search(r'data-n-a-sg="([^"]+)"', r.text)
        ts  = re.search(r'data-n-a-ts="([^"]+)"', r.text)

        if sig and ts:
            # Step 2 — batchexecute call
            inner = (
                '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,'
                'null,null,null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],'
                f'"{gid}",{ts.group(1)},"{sig.group(1)}"]'
            )
            payload = "f.req=" + quote(json.dumps([[["Fbv4je", inner]]]))
            r2 = requests.post(
                "https://news.google.com/_/DotsSplashUi/data/batchexecute",
                headers={**_HEADERS,
                         "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                data=payload, timeout=timeout,
            )
            # Response is line-delimited; the URL lives in a nested JSON string
            try:
                part = json.loads(r2.text.split("\n\n")[1])[:-2]
                result = json.loads(part[0][2])[1]
            except Exception:
                # Fallback: grab first non-google http(s) URL in the response
                m = re.search(r'https?://(?!news\.google|www\.google|gstatic)[^\\"\s]+', r2.text)
                result = m.group(0) if m else None
    except Exception:
        result = None

    _CACHE[gid] = result
    return result
