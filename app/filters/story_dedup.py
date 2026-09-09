"""
story_dedup.py
--------------
Semantic story-level deduplication for global stock news.

Problem this solves:
  The same event (e.g. ArcelorMittal Q1 earnings) generates 10+ articles
  from different publishers with completely different titles. Title-based
  dedup misses them all. This module catches them by comparing *meaning*,
  not wording.

How it works:
  1. When an alert is sent for a global stock, embed the article title
     using OpenAI text-embedding-3-small and store it.
  2. Before sending any future alert for the same stock, embed the new
     title and compute cosine similarity against all stored embeddings
     from the past WINDOW_HOURS hours.
  3. If similarity >= THRESHOLD → same story → suppress.

Cost: text-embedding-3-small costs $0.02 / 1M tokens. A title is ~20
tokens. Hundreds of checks per day costs fractions of a cent.

Fails open: if the embedding API call errors, the article is allowed
through (better to have a duplicate than miss a real story).
"""

import os
import json
import time
import math
import re
import os.path
import threading

STORY_FILE      = "data/story_embeddings.json"
_lock           = threading.Lock()
WINDOW_HOURS    = 22   # how long to remember a sent story (resets past market day)
# Lowered from 0.82 on 7 Aug 2026. Measured on a real cluster of Deutsche
# Telekom headlines that were all the same two facts (merger scrapped,
# earnings Thursday) rewritten by content farms: those pairs scored
# 0.670-0.801, so every one slipped past 0.82 and Sumit received 50 alerts
# for one stock in 5 days. Genuinely different stories about the same company
# scored 0.383-0.606, so the classes separate cleanly between 0.61 and 0.67.
# 0.72 sits inside that gap with margin on the false-positive side, where the
# cost of being wrong (suppressing real news) is higher.
THRESHOLD         = 0.72  # cosine similarity above this = same story (Indian)
THRESHOLD_GLOBAL  = 0.60  # stricter for global — measured gap between rewrites
                           # (0.67-0.80) and distinct stories (0.38-0.61) leaves
                           # room; 0.60 sits inside the gap with extra margin.
                           # Lowered from 0.65 (Aug 26) — still getting duplicates.


# ── Embedding API ─────────────────────────────────────────────────────────────

def _get_embedding(text: str) -> list:
    """Call OpenAI text-embedding-3-small. Returns float list or raises."""
    from openai import OpenAI
    api_key = os.getenv("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set")
    client = OpenAI(api_key=api_key)
    resp = client.embeddings.create(
        model="text-embedding-3-small",
        input=text[:512],
    )
    return resp.data[0].embedding


# ── Cosine similarity (no numpy needed) ───────────────────────────────────────

def _cosine(a: list, b: list) -> float:
    dot  = sum(x * y for x, y in zip(a, b))
    na   = math.sqrt(sum(x * x for x in a))
    nb   = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# ── Persistent store ──────────────────────────────────────────────────────────

def _load() -> dict:
    os.makedirs("data", exist_ok=True)
    try:
        with open(STORY_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save(store: dict):
    tmp = STORY_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(store, f)
        os.replace(tmp, STORY_FILE)
    except Exception as e:
        print(f"[StoryDedup] Save error: {e}")


def _prune(entries: list) -> list:
    cutoff = time.time() - WINDOW_HOURS * 3600
    return [e for e in entries if e["ts"] > cutoff]


# ── Public API ────────────────────────────────────────────────────────────────

def is_same_story(stock_name: str, title: str, global_stock: bool = False) -> bool:
    """
    Returns True if this title is about the same news story as a
    recently-sent alert for this stock (within the past WINDOW_HOURS).

    global_stock=True uses a lower threshold (0.60) to suppress the heavier
    volume of content-farm rewrites in international financial media.

    Fails open on API error so real news is never silently dropped.
    """
    threshold = THRESHOLD_GLOBAL if global_stock else THRESHOLD

    try:
        new_emb = _get_embedding(title)
    except Exception as e:
        print(f"  [StoryDedup] Embedding error (allowing article): {e}")
        return False

    with _lock:
        store   = _load()
        entries = _prune(store.get(stock_name, []))

        if not entries:
            return False

        for entry in entries:
            sim = _cosine(new_emb, entry["emb"])
            if sim >= threshold:
                print(f"  [StoryDedup] Same story ({sim:.2f}≥{threshold}): '{title[:55]}' ~ '{entry['title'][:55]}'")
                return True

    return False


def record_sent_story(stock_name: str, title: str):
    """
    Store the embedding of a successfully-sent article so future
    articles about the same event can be suppressed.
    Called AFTER an alert is confirmed sent.
    """
    try:
        emb = _get_embedding(title)
    except Exception as e:
        print(f"  [StoryDedup] Record error: {e}")
        return

    with _lock:
        store   = _load()
        entries = _prune(store.get(stock_name, []))
        entries.append({
            "title": title[:120],
            "emb":   emb,
            "ts":    time.time(),
        })
        store[stock_name] = entries
        _save(store)
        print(f"  [StoryDedup] Stored embedding for '{title[:55]}'")

