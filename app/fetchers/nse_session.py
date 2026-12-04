"""
nse_session.py
--------------
Shared NSE session with Chrome TLS impersonation and cookie warmup.

NSE sits behind Akamai CDN which blocks non-browser TLS fingerprints
(Python requests, standard curl) with HTTP 403. curl_cffi impersonates
Chrome's TLS stack so Akamai lets us through.

Flow: visit NSE homepage (get cookies) → API call with those cookies.
If curl_cffi is unavailable, falls back to plain requests (works when
NSE isn't actively blocking the IP).
"""

import time
import random

NSE_HOME = "https://www.nseindia.com"

_SESSION_TTL = 240
_cookies = None
_cookies_ts = 0.0

try:
    from curl_cffi import requests as _cffi
    _HAS_CFFI = True
except ImportError:
    _HAS_CFFI = False
    import requests as _fallback


def _warm_cookies(force: bool = False):
    global _cookies, _cookies_ts
    if not force and _cookies and (time.time() - _cookies_ts) < _SESSION_TTL:
        return
    try:
        if _HAS_CFFI:
            r = _cffi.get(NSE_HOME, impersonate="chrome", timeout=15)
        else:
            import requests
            r = requests.get(NSE_HOME, headers={"User-Agent": "Mozilla/5.0 Chrome/131.0"}, timeout=15)
        if r.status_code == 200:
            _cookies = r.cookies
            _cookies_ts = time.time()
        else:
            print(f"[NSE session] warmup HTTP {r.status_code}")
            _cookies = None
    except Exception as e:
        print(f"[NSE session] warmup failed: {e}")
        _cookies = None
    time.sleep(random.uniform(0.3, 0.7))


def _get_direct(force: bool = False):
    """Return a warmed session (for results_calendar backward compat)."""
    _warm_cookies(force=force)
    if _HAS_CFFI:
        return None
    import requests
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.nseindia.com/",
    })
    if _cookies:
        s.cookies.update(_cookies)
    return s


def nse_get(url: str, params: dict = None, timeout: int = 30,
            label: str = "NSE"):
    """
    GET from an NSE API endpoint using Chrome TLS impersonation.
    Returns a response object on success, None on failure.
    """
    _warm_cookies()

    if _HAS_CFFI:
        try:
            r = _cffi.get(
                url, params=params, timeout=timeout,
                impersonate="chrome",
                cookies=_cookies,
                headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements"},
            )
            if r.status_code == 200:
                return r
            print(f"[{label}] HTTP {r.status_code}")
            if r.status_code in (401, 403):
                _warm_cookies(force=True)
                r = _cffi.get(
                    url, params=params, timeout=timeout,
                    impersonate="chrome",
                    cookies=_cookies,
                    headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements"},
                )
                if r.status_code == 200:
                    print(f"[{label}] retry after re-warm succeeded")
                    return r
                print(f"[{label}] retry HTTP {r.status_code}")
        except Exception as e:
            print(f"[{label}] curl_cffi error: {e}")
        return None

    # Fallback: plain requests (works when IP isn't blocked)
    import requests
    try:
        s = requests.Session()
        s.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
        })
        if _cookies:
            s.cookies.update(_cookies)
        r = s.get(url, params=params, timeout=timeout)
        if r.status_code == 200:
            return r
        print(f"[{label}] HTTP {r.status_code} (requests fallback)")
    except Exception as e:
        print(f"[{label}] requests fallback error: {e}")
    return None
