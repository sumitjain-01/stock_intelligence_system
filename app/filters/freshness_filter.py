"""
freshness_filter.py
-------------------
Checks how recent a news article is.
Original code is correct — minor improvements added only.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def freshness_score(published_date: str) -> float:
    """
    Returns 0-100 score. 100 = just published, 0 = 25+ hours old.
    Score drops 4 points per hour.
    """
    try:
        dt        = parsedate_to_datetime(published_date)
        hours_old = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
        return max(0.0, 100 - (hours_old * 4))
    except Exception:
        return 50.0   # unknown date → treat as neutral, don't block


def is_fresh(published_date: str, threshold_hours: int = 24) -> bool:
    """
    Returns True if article is within threshold_hours old.
    Returns True if date is missing/unparseable — don't block on unknown date.
    """
    try:
        dt        = parsedate_to_datetime(published_date)
        hours_old = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
        return hours_old <= threshold_hours
    except Exception:
        return True   # FIX: original returned False → was blocking undated BSE filings