"""
bot_sender.py
-------------
IMPORTANT: This uses requests (sync), NOT aiohttp.
The async wrapper is kept so hybrid_runner.py doesn't need changes.
"""

import os
import re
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

# ── Claude comparison bot (optional — leave blank to disable) ──────────────
BOT_TOKEN_CLAUDE = os.getenv("TELEGRAM_BOT_TOKEN_CLAUDE", "")
CHAT_ID_CLAUDE   = os.getenv("TELEGRAM_CHAT_ID_CLAUDE", CHAT_ID)   # defaults to same group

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
        try:
            resp = requests.post(
                url,
                json={"content": chunk, "flags": 4},   # flags=4 = suppress link embeds
                timeout=15,
            )
            if resp.status_code not in (200, 204):
                print(f"[Discord] HTTP {resp.status_code}: {resp.text[:200]}")
                ok = False
        except Exception as e:
            print(f"[Discord] Exception: {e}")
            ok = False
    return ok


def _send_sync(text: str, use_html: bool = True) -> bool:
    """Core sync send function using requests."""
    payload = {
        "chat_id":                  CHAT_ID,
        "text":                     text,
        "disable_web_page_preview": True,
    }
    if use_html:
        payload["parse_mode"] = "HTML"

    try:
        resp   = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data=payload,
            proxies=_TOR_PROXY,
            timeout=30,
        )
        result = resp.json()

        if result.get("ok"):
            return True

        error = result.get("description", "")
        print(f"[Telegram] Error: {error}")

        # HTML parse error → retry as plain text
        if use_html and ("parse" in error.lower() or "entity" in error.lower() or "can't parse" in error.lower()):
            print("[Telegram] HTML parse failed — retrying as plain text")
            clean = re.sub(r"<[^>]+>", "", text)
            clean = clean.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            return _send_sync(clean, use_html=False)

        return False

    except Exception as e:
        print(f"[Telegram] Exception: {e}")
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


def _send_sync_claude(text: str) -> bool:
    """Send via the Claude comparison bot. No-op if not configured."""
    if not BOT_TOKEN_CLAUDE:
        return False
    payload = {
        "chat_id":                  CHAT_ID_CLAUDE,
        "text":                     text,
        "disable_web_page_preview": True,
        "parse_mode":               "HTML",
    }
    try:
        resp   = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN_CLAUDE}/sendMessage",
            data=payload,
            proxies=_TOR_PROXY,
            timeout=30,
        )
        result = resp.json()
        if result.get("ok"):
            return True
        error = result.get("description", "")
        if "parse" in error.lower() or "entity" in error.lower():
            clean = re.sub(r"<[^>]+>", "", text)
            clean = clean.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN_CLAUDE}/sendMessage",
                data={"chat_id": CHAT_ID_CLAUDE, "text": clean, "disable_web_page_preview": True},
                timeout=15,
            )
        return False
    except Exception as e:
        print(f"[Telegram Claude] Exception: {e}")
        return False


async def send_message_claude(text: str) -> bool:
    """Async wrapper for Claude bot sender."""
    return _send_sync_claude(text)