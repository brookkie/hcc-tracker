"""Sends a small status report to the Cloudflare Worker after each check,
so the Telegram /status, /health and /stats commands can answer.

Only runs when REPORT_URL and REPORT_TOKEN are set. Never raises: a reporting
problem must never affect checking or seat alerts.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.request
from typing import Optional

from .scraper import ClassStatus

log = logging.getLogger(__name__)


def build_payload(ok: bool, cs: Optional[ClassStatus], error: Optional[Exception],
                  ts: float, consecutive_failures: int) -> dict:
    payload = {
        "ok": ok,
        "ts": ts,
        "consecutive_failures": consecutive_failures,
        "error": None,
        "run_url": None,
    }
    if os.environ.get("GITHUB_RUN_ID"):
        payload["run_url"] = (
            f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
            f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        )
    if cs is not None:
        payload.update(
            class_number=cs.class_number,
            status=cs.status,
            seats_text=cs.seats_text,
            open_seats=cs.open_seats,
            total_seats=cs.total_seats,
            available=cs.is_available,
            instructor=cs.instructor,
            days_times=cs.days_times,
            room=cs.room,
        )
    if error is not None:
        payload["error"] = f"{type(error).__name__}: {str(error)[:200]}"
    return payload


def send_report(payload: dict) -> bool:
    url = os.environ.get("REPORT_URL", "").strip()
    token = "".join(ch for ch in os.environ.get("REPORT_TOKEN", "") if 33 <= ord(ch) <= 126)
    if not url or not token:
        return False
    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/report",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "hcc-tracker",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300
    except Exception as e:
        log.warning("Status report to Worker failed: %s", type(e).__name__)
        return False
