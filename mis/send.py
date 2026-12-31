"""
Sends the daily sheet picture to the office's Discord channel and Telegram chat, when someone presses Send.
Both targets are rows in the settings table (discord_webhook, telegram_chat), empty = off. The webhook address is a
secret: it is never logged, returned to the page or written in an error. telegram_chat is separate from the news
bot's chat setting on purpose: this picture shows real holdings, so its group must never have a public link.
"""

import base64
import binascii
import re

import requests

WEBHOOK = re.compile(r"https://discord\.com/api/webhooks/\d+/[\w-]+")
LIMIT = 5_000_000


def picture(b64):
    try:
        img = base64.b64decode(str(b64 or ""), validate=True)
    except (binascii.Error, ValueError):
        img = b""
    if not img.startswith(b"\x89PNG\r\n\x1a\n") or len(img) > LIMIT:
        raise ValueError("The picture could not be read. Please try again.")
    return img


def discord(url, img, name, text):
    """Picture first, message second, so the message sits under the picture."""
    if not WEBHOOK.fullmatch(url):
        return "the channel address is not valid"
    quiet = {"allowed_mentions": {"parse": []}}
    try:
        r = requests.post(url, files={"file": (name, img, "image/png")}, timeout=40)
        if r.status_code not in (200, 204):
            return f"Discord refused the picture (code {r.status_code})"
        if text:
            r = requests.post(url, json={"content": text, **quiet}, timeout=20)
            if r.status_code not in (200, 204):
                return f"the picture was sent, but Discord refused the message (code {r.status_code})"
    except requests.RequestException as e:
        return f"could not confirm with Discord ({type(e).__name__}); check the channel before sending again"
    return ""


def telegram(chat, img, name, text):
    from app.telegram import bot_sender
    if not bot_sender.BOT_TOKEN:
        return "the Telegram bot's key is missing on this computer"
    try:
        r = bot_sender.telegram_request("POST", "sendDocument", data={"chat_id": chat, "caption": text},
                                        files={"document": (name, img, "image/png")}, timeout=40)
        return "" if r.status_code == 200 else f"Telegram refused it (code {r.status_code})"
    except bot_sender.TelegramUnreachable:
        return "could not confirm with Telegram; check the chat before sending again"
