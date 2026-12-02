"""Finds your Telegram chat ID and saves it into .env.

Before running: put your bot token in .env and send your bot any message.
Run:  python tools/find_chat_id.py
It never prints the token.
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def api(token: str, method: str) -> dict:
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", timeout=20) as r:
        return json.load(r)


def main() -> int:
    text = ENV.read_text(encoding="utf-8")
    m = re.search(r"^TELEGRAM_BOT_TOKEN=(.*)$", text, re.M)
    token = (m.group(1).strip().strip('"').strip("'") if m else "")
    if not re.fullmatch(r"\d+:[\w-]{30,}", token):
        print("Token in .env doesn't look right. It should look like 123456789:AAH... (no spaces/quotes).")
        return 1
    try:
        me = api(token, "getMe")["result"]
    except Exception as e:
        print(f"Telegram rejected the token ({type(e).__name__}). Copy it again from BotFather.")
        return 1
    print(f"Bot OK: @{me['username']}")

    chats = {}
    for u in api(token, "getUpdates").get("result", []):
        msg = u.get("message") or u.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private":
            chats[chat["id"]] = chat.get("first_name", "")
    if not chats:
        print(f"No messages found. Open @{me['username']} in Telegram, tap Start / send 'hi', then rerun.")
        return 2
    chat_id, name = list(chats.items())[-1]
    text = re.sub(r"^TELEGRAM_CHAT_ID=.*$", f"TELEGRAM_CHAT_ID={chat_id}", text, flags=re.M)
    ENV.write_text(text, encoding="utf-8")
    print(f"Found chat with {name or 'you'}; chat ID saved to .env")
    return 0


if __name__ == "__main__":
    sys.exit(main())
