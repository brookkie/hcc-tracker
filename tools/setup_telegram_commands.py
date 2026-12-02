"""Points your Telegram bot at the Cloudflare Worker and adds the / command menu.
Reads secrets from .env and prints nothing secret.
Usage: python tools/setup_telegram_commands.py https://<your-worker>.workers.dev
Note: after this, tools/find_chat_id.py stops working (Telegram allows webhook OR getUpdates).
"""
import json
import sys
import urllib.request
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def env():
    vals = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            vals[k.strip()] = "".join(ch for ch in v if 33 <= ord(ch) <= 126)
    return vals


def call(token, method, body):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def main():
    worker = sys.argv[1].rstrip("/")
    e = env()
    tok, chat, secret = e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"], e["TG_WEBHOOK_SECRET"]
    r = call(tok, "setWebhook", {
        "url": f"{worker}/telegram", "secret_token": secret,
        "allowed_updates": ["message"], "drop_pending_updates": True, "max_connections": 5,
    })
    print("setWebhook:", r.get("ok"), r.get("description", ""))
    cmds = [
        {"command": "status", "description": "Seat availability and last check"},
        {"command": "health", "description": "Is the tracker working?"},
        {"command": "stats", "description": "Totals and recent errors"},
    ]
    # Menu shown only in YOUR chat.
    r = call(tok, "setMyCommands", {"commands": cmds, "scope": {"type": "chat", "chat_id": int(chat)}})
    print("setMyCommands (your chat only):", r.get("ok"))
    info = call(tok, "getWebhookInfo", {})["result"]
    print("webhook active:", info.get("url", "").endswith("/telegram"),
          "| pending:", info.get("pending_update_count"),
          "| last error:", info.get("last_error_message", "none"))


if __name__ == "__main__":
    main()
