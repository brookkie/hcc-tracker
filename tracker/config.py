"""All settings come from environment variables (or a local .env file).

Secrets (the Telegram token) are NEVER written in code. Put them in `.env`
locally, or in your cloud host's secret settings.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

START_URL = (
    "https://myeagle.hccs.edu/psc/sag_4/EMPLOYEE/SA/c/SSR_STUDENT_FL.SSR_MD_SP_FL.GBL"
    "?Action=U&MD=Y&GMenu=SSR_STUDENT_FL&GComp=SSR_START_PAGE_FL&GPage=SSR_START_PAGE_FL"
    "&scname=ADMN_HCC_SAG_CLSSRCH_NAV"
)

# We never check more often than this, no matter what the settings say.
MIN_INTERVAL_MINUTES = 5


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader so beginners don't need an extra package."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _secret(name: str) -> str:
    """Keep only printable ASCII; stray BOMs or newlines from copy/paste are dropped."""
    raw = os.environ.get(name, "")
    return "".join(ch for ch in raw if 33 <= ord(ch) <= 126)


@dataclass(frozen=True)
class Config:
    telegram_token: str = _secret("TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = _secret("TELEGRAM_CHAT_ID")

    term_name: str = os.environ.get("TERM_NAME", "Spring 2027")
    class_number: str = os.environ.get("CLASS_NUMBER", "18807")
    instructor: str = os.environ.get("INSTRUCTOR", "Wei Li")
    course_label: str = os.environ.get(
        "COURSE_LABEL", "ENGR 2301 Engineering Mechanics: Statics"
    )

    interval_minutes: int = max(MIN_INTERVAL_MINUTES, _int("CHECK_INTERVAL_MINUTES", 5))
    heartbeat_hour: int = _int("DAILY_HEARTBEAT_HOUR", 8)  # local time, 0-23
    timezone: str = os.environ.get("TIMEZONE", "America/Chicago")  # Houston
    failures_before_alert: int = max(1, _int("FAILURES_BEFORE_ALERT", 3))

    data_dir: Path = Path(os.environ.get("DATA_DIR", "data"))

    @property
    def telegram_ready(self) -> bool:
        return bool(self.telegram_token and self.telegram_chat_id)


CONFIG = Config()
