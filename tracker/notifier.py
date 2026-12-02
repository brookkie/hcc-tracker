"""Sends Telegram messages using only the Python standard library."""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import CONFIG

log = logging.getLogger(__name__)


def send(text: str, *, retries: int = 3) -> bool:
    """Send a Telegram message. Returns True on success. Never raises."""
    if not CONFIG.telegram_ready:
        log.warning("Telegram not configured - would have sent:\n%s", text)
        return False

    url = f"https://api.telegram.org/bot{CONFIG.telegram_token}/sendMessage"
    data = urllib.parse.urlencode(
        {"chat_id": CONFIG.telegram_chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode()

    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(url, data=data, timeout=20) as r:
                if json.load(r).get("ok"):
                    return True
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:300]
            # Never log the URL: it contains the secret token.
            log.error("Telegram HTTP %s: %s", e.code, body)
            if e.code in (400, 401, 403, 404):
                return False  # wrong token / chat id - retrying won't help
        except Exception as e:
            log.error("Telegram send failed (attempt %d): %s", attempt, type(e).__name__)
        time.sleep(5 * attempt)
    return False
