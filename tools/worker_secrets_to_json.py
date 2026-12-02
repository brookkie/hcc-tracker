"""Writes the Worker secrets from .env to a JSON file for `wrangler secret bulk`.
Prints nothing secret. Usage: python tools/worker_secrets_to_json.py OUTPUT.json
"""
import json
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"
WANT = {"GH_DISPATCH_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "REPORT_TOKEN", "TG_WEBHOOK_SECRET"}

vals = {}
for line in ENV.read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        if k.strip() in WANT:
            vals[k.strip()] = "".join(ch for ch in v if 33 <= ord(ch) <= 126)
missing = WANT - {k for k, v in vals.items() if v}
if missing:
    sys.exit(f"Missing in .env: {', '.join(sorted(missing))}")
Path(sys.argv[1]).write_text(json.dumps(vals), encoding="ascii")
print("wrote", len(vals), "secrets:", ", ".join(sorted(vals)))
