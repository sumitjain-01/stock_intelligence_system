"""
bot_sender.py
-------------
IMPORTANT: This uses requests (sync), NOT aiohttp.
The async wrapper is kept so hybrid_runner.py doesn't need changes.
"""

import os
import re
import time
import requests

# All secrets come from .env (see .env.example). Never hardcode tokens here.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID",   "")

# ── Tor SOCKS5 proxy — routes Telegram traffic around regional blocks ────────
# Tor runs locally on port 9050. socks5h = hostname resolved through proxy too.
_TOR_PROXY = {"http": "socks5h://127.0.0.1:9050", "https": "socks5h://127.0.0.1:9050"}

# If Tor itself is broken, fall back to a direct connection. Added 2026-10-31
# after Tor 0.4.6 was rejected by the Tor network and Telegram went silent for
# a day while api.telegram.org was reachable directly the whole time. After a
# Tor failure, go direct first for TOR_RETRY_SECS so each send doesn't wait on
# a dead proxy; if India is blocking direct at that moment, Tor is tried again.
TOR_RETRY_SECS = 600
_tor_down_until = 0.0
_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


class TelegramUnreachable(Exception):
    pass


def _redact(err) -> str:
    """Error text without the bot token (requests puts the full URL in its errors)."""
    return _TOKEN_RE.sub("bot<TOKEN>", str(err))


def telegram_request(http_method: str, api_method: str, token: str = "", **kw) -> requests.Response:
    """
    Call the Telegram Bot API via Tor, falling back to a direct connection when
    the connection itself fails. Raises TelegramUnreachable (token-free message)
    if both routes fail. A read timeout is NOT a connection failure — getUpdates
    long-polls end that way normally — so it is raised as-is, without fallback.
    """
    global _tor_down_until
    url = f"https://api.telegram.org/bot{token or BOT_TOKEN}/{api_method}"
    routes = [("Tor", _TOR_PROXY), ("direct", None)]
    if time.time() < _tor_down_until:
        routes.reverse()
    errors = []
    for name, proxies in routes:
        try:
            resp = requests.request(http_method, url, proxies=proxies, **kw)
        except requests.exceptions.ConnectionError as e:
            errors.append(f"{name}: {_redact(e)[-160:]}")
            if name == "Tor":
                if time.time() >= _tor_down_until:
                    print("[Telegram] Tor not working — sending directly for the next 10 min")
                _tor_down_until = time.time() + TOR_RETRY_SECS
            continue
        except requests.exceptions.RequestException as e:
            raise TelegramUnreachable(f"{name}: {_redact(e)[-200:]}") from None
        if name == "Tor":
            _tor_down_until = 0.0
        return resp
    raise TelegramUnreachable(" | ".join(errors))


# ── Discord channels ────────────────────────────────────────────────────────
# Two dedicated channels: one for Indian stocks, one for global/international.
# If the specific channel webhook is not set, falls back to the single webhook.
DISCORD_WEBHOOK_URL          = os.getenv("DISCORD_WEBHOOK_URL", "")          # legacy fallback
DISCORD_WEBHOOK_INDIA        = os.getenv("DISCORD_WEBHOOK_INDIA",  DISCORD_WEBHOOK_URL)
DISCORD_WEBHOOK_INTERNATIONAL = os.getenv("DISCORD_WEBHOOK_INTERNATIONAL", DISCORD_WEBHOOK_URL)


def _html_to_discord(text: str) -> str:
    """
    Convert Telegram-flavoured HTML into Discord markdown.
      <b>/<strong>  → **bold**
      <i>/<em>      → *italic*
      <code>        → `code`
      <a href=url>t → [t](url)
      <br>          → newline
    Then strips any remaining tags and unescapes HTML entities.
    """
    t = text
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"<a\s+href=[\"']([^\"']+)[\"']\s*>(.*?)</a>", r"[\2](\1)", t, flags=re.IGNORECASE | re.DOTALL)
    t = re.sub(r"</?(?:b|strong)>", "**", t, flags=re.IGNORECASE)
    t = re.sub(r"</?(?:i|em)>", "*", t, flags=re.IGNORECASE)
    t = re.sub(r"</?code>", "`", t, flags=re.IGNORECASE)
    t = re.sub(r"</?pre>", "```", t, flags=re.IGNORECASE)
    # Drop any leftover tags
    t = re.sub(r"<[^>]+>", "", t)
    # Unescape entities
    t = t.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    return t


def _send_sync_discord(text: str, webhook_url: str = "") -> bool:
    """Send to a Discord webhook. No-op if URL is empty."""
    url = webhook_url or DISCORD_WEBHOOK_URL
    if not url:
        return False

    content = _html_to_discord(text)
    # Discord hard limit is 2000 chars per message — split if needed.
    chunks = []
    while content:
        if len(content) <= 2000:
            chunks.append(content)
            break
        cut = content.rfind("\n", 0, 2000)
        if cut == -1:
            cut = 2000
        chunks.append(content[:cut])
        content = content[cut:].lstrip("\n")

    ok = True
    for chunk in chunks:
        sent = False
        for attempt in range(3):
            try:
                resp = requests.post(
                    url,
                    json={"content": chunk, "flags": 4},
                    timeout=15,
                )
                if resp.status_code in (200, 204):
                    sent = True
                    break
                print(f"[Discord] HTTP {resp.status_code}: {resp.text[:200]}")
            except Exception as e:
                print(f"[Discord] Exception (attempt {attempt+1}/3): {e}")
            if attempt < 2:
                time.sleep(2)
        if not sent:
            ok = False
    return ok


def _send_sync(text: str, use_html: bool = True, _retries: int = 2) -> bool:
    """Core sync send function using requests. Retries on network errors."""
    payload = {
        "chat_id":                  CHAT_ID,
        "text":                     text,
        "disable_web_page_preview": True,
    }
    if use_html:
        payload["parse_mode"] = "HTML"

    for attempt in range(_retries + 1):
        try:
            resp   = telegram_request("POST", "sendMessage", data=payload, timeout=30)
            result = resp.json()

            if result.get("ok"):
                return True

            error = result.get("description", "")
            print(f"[Telegram] Error: {error}")

            # HTML parse error → retry as plain text (not a network issue, don't count as retry)
            if use_html and ("parse" in error.lower() or "entity" in error.lower() or "can't parse" in error.lower()):
                print("[Telegram] HTML parse failed — retrying as plain text")
                clean = re.sub(r"<[^>]+>", "", text)
                clean = clean.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                return _send_sync(clean, use_html=False, _retries=0)

            return False

        except Exception as e:
            print(f"[Telegram] Exception (attempt {attempt+1}/{_retries+1}): {e}")
            if attempt < _retries:
                time.sleep(3)

    return False


async def send_message(text: str) -> bool:
    """
    Generic send — Telegram + legacy single Discord webhook.
    Used for system messages (heartbeat, morning digest, FII/DII) that
    don't belong to a specific channel.
    """
    tg_ok      = _send_sync(text)
    discord_ok = _send_sync_discord(text)
    return tg_ok or discord_ok


async def send_india(text: str) -> bool:
    """
    Indian stock alert → Telegram + Discord #india-stocks channel.
    """
    tg_ok      = _send_sync(text)
    discord_ok = _send_sync_discord(text, DISCORD_WEBHOOK_INDIA)
    return tg_ok or discord_ok


async def send_international(text: str) -> bool:
    """
    International/global stock alert → Telegram + Discord #international-stocks channel.
    """
    tg_ok      = _send_sync(text)
    discord_ok = _send_sync_discord(text, DISCORD_WEBHOOK_INTERNATIONAL)
    return tg_ok or discord_ok


async def send_telegram_only(text: str) -> bool:
    """Send ONLY to Telegram — no Discord. Used when Discord routing is handled separately."""
    return _send_sync(text)


async def discord_only_india(text: str) -> bool:
    """Send ONLY to Discord #india-stocks channel — not Telegram."""
    return _send_sync_discord(text, DISCORD_WEBHOOK_INDIA)


async def discord_only_international(text: str) -> bool:
    """Send ONLY to Discord #international-stocks channel — not Telegram."""
    return _send_sync_discord(text, DISCORD_WEBHOOK_INTERNATIONAL)


