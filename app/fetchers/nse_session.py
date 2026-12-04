"""
nse_session.py
--------------
Shared NSE session with cookie warmup and Tor SOCKS5 fallback.

NSE requires valid browser cookies — requests without them get HTTP 403.
This module:
  1. Visits the NSE homepage to obtain session cookies before any API call
  2. If the direct request still gets 403 (IP block), retries through Tor

Tor is already running on the server (port 9050) for Telegram delivery.
"""

import time
import random
import requests

NSE_HOME = "https://www.nseindia.com"

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

_ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-IN,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,hi;q=0.8",
]

_TOR_PROXY = {"http": "socks5h://127.0.0.1:9050", "https": "socks5h://127.0.0.1:9050"}

_SESSION_TTL = 240

_direct = None
_direct_ts = 0.0
_tor = None
_tor_ts = 0.0


def _headers() -> dict:
    return {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": random.choice(_ACCEPT_LANGUAGES),
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
    }


def _warm(session: requests.Session, tag: str) -> bool:
    try:
        r = session.get(NSE_HOME, timeout=15)
        ok = r.status_code == 200
        if not ok:
            print(f"[NSE session] {tag} warmup HTTP {r.status_code}")
        return ok
    except Exception as e:
        print(f"[NSE session] {tag} warmup failed: {e}")
        return False


def _get_direct(force: bool = False) -> requests.Session:
    global _direct, _direct_ts
    if not force and _direct and (time.time() - _direct_ts) < _SESSION_TTL:
        return _direct
    s = requests.Session()
    s.headers.update(_headers())
    _warm(s, "direct")
    time.sleep(random.uniform(0.3, 0.7))
    _direct, _direct_ts = s, time.time()
    return s


def _get_tor(force: bool = False) -> requests.Session:
    global _tor, _tor_ts
    if not force and _tor and (time.time() - _tor_ts) < _SESSION_TTL:
        return _tor
    s = requests.Session()
    s.headers.update(_headers())
    s.proxies.update(_TOR_PROXY)
    _warm(s, "Tor")
    time.sleep(random.uniform(0.3, 0.7))
    _tor, _tor_ts = s, time.time()
    return s


def nse_get(url: str, params: dict = None, timeout: int = 30,
            label: str = "NSE") -> requests.Response | None:
    """
    GET from an NSE API endpoint.
    Tries direct first; on 401/403 retries through Tor.
    Returns the Response on success, None on total failure.
    """
    global _direct

    session = _get_direct()
    try:
        r = session.get(url, params=params, timeout=timeout)
        if r.status_code == 200:
            return r
        if r.status_code in (401, 403):
            print(f"[{label}] HTTP {r.status_code} direct — trying Tor")
            _direct = None
        else:
            print(f"[{label}] HTTP {r.status_code}")
            return None
    except Exception as e:
        print(f"[{label}] direct request failed: {e}")

    try:
        tor_session = _get_tor(force=True)
        r = tor_session.get(url, params=params, timeout=timeout + 15)
        if r.status_code == 200:
            print(f"[{label}] Tor fallback succeeded")
            return r
        print(f"[{label}] Tor HTTP {r.status_code}")
    except Exception as e:
        print(f"[{label}] Tor fallback failed: {e}")

    return None
