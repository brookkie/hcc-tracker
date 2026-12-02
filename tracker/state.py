"""Remembers what we already told you, so you never get duplicate alerts.

Saved as data/state.json, which survives container restarts (it's on a volume).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .config import CONFIG


@dataclass
class State:
    open_alert_sent: bool = False        # already told you it's open?
    last_status: Optional[str] = None
    last_seats_text: Optional[str] = None
    last_success_ts: Optional[float] = None
    last_attempt_ts: Optional[float] = None   # when the last check started (duplicate guard)
    consecutive_failures: int = 0
    error_alert_sent: bool = False       # already told you monitoring is broken?
    last_heartbeat_date: Optional[str] = None  # "YYYY-MM-DD" local
    checks_since_heartbeat: int = 0
    extra: dict = field(default_factory=dict)


def _path() -> Path:
    return CONFIG.data_dir / "state.json"


def load() -> State:
    p = _path()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            known = {k: v for k, v in raw.items() if k in State.__dataclass_fields__}
            return State(**known)
        except Exception:
            pass  # corrupted file -> start fresh rather than crash
    return State()


def save(state: State) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")
    os.replace(tmp, p)  # atomic: never leaves a half-written file
