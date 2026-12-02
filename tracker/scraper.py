"""Reads the public HCC class search page with headless Chromium (Playwright).

Procedure (matches what a guest does by hand, verified on the live site):
  1. Open the public class search URL (guest session, no login).
  2. Click the term link, e.g. "Spring 2027".
  3. Type the class number into the keyword box and press Enter.
  4. Open the course result whose link contains CLASS_NBR=<number>.
  5. Read the "Class Selection" grid row for that class number.

This module only READS pages. It never clicks Enroll / Add / Cart / Select.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from playwright.sync_api import (
    Browser,
    Page,
    TimeoutError as PWTimeout,
    sync_playwright,
)

from .config import CONFIG, START_URL

log = logging.getLogger(__name__)

NAV_TIMEOUT_MS = 60_000
STEP_TIMEOUT_MS = 30_000


class ScrapeError(Exception):
    """Generic problem reading the site (network, timeout...)."""


class SiteChangedError(ScrapeError):
    """The page loaded but didn't look like we expect - HCC may have changed it."""


class SessionExpiredError(ScrapeError):
    """Guest session expired or we got bounced to a sign-in page."""


class RateLimitedError(ScrapeError):
    """The server told us to slow down (HTTP 429/503)."""


@dataclass
class ClassStatus:
    class_number: str
    status: str            # "Open", "Closed", "Wait List", ...
    seats_text: str        # raw text, e.g. "Open Seats 3 of 14" or "Closed"
    open_seats: Optional[int]
    total_seats: Optional[int]
    instructor: str
    days_times: str
    room: str
    session: str
    checked_at: float

    @property
    def is_available(self) -> bool:
        """True when a seat can actually be taken."""
        if self.open_seats is not None:
            return self.open_seats > 0
        return self.status.strip().lower() == "open"

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        seats = (
            f"{self.open_seats} of {self.total_seats} seats open"
            if self.open_seats is not None and self.total_seats is not None
            else self.seats_text
        )
        return f"Status: {self.status} | Seats: {seats}"


SEATS_RE = re.compile(r"(\d+)\s*of\s*(\d+)", re.I)
EXPIRED_HINTS = ("session has expired", "your session has timed out", "signin", "sign in to")

# Runs inside the browser: turns the PeopleSoft grid into a list of dicts keyed by header.
_GRID_JS = """
() => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  const out = [];
  for (const table of document.querySelectorAll('table')) {
    const headers = [...table.querySelectorAll('th')].map(th => clean(th.innerText));
    if (!headers.some(h => /^seats$/i.test(h)) || !headers.some(h => /^status$/i.test(h))) continue;
    for (const tr of table.querySelectorAll('tr[id*="_row_"]')) {
      const cells = [...tr.querySelectorAll('td')].map(td => clean(td.innerText));
      const row = {};
      headers.forEach((h, i) => { if (h) row[h] = cells[i] || ''; });
      out.push(row);
    }
  }
  return out;
}
"""


def _check_blocked(page: Page) -> None:
    text = (page.content() or "").lower()
    url = page.url.lower()
    if "cmd=login" in url or "signon" in url or any(h in text for h in EXPIRED_HINTS[:2]):
        raise SessionExpiredError(f"Guest session expired / login page at {page.url}")


def _save_debug(page: Optional[Page], label: str) -> None:
    """Keep a screenshot + HTML of the failing page so a human can see what changed."""
    if page is None:
        return
    try:
        d = CONFIG.data_dir / "debug"
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        page.screenshot(path=str(d / f"{stamp}-{label}.png"), full_page=True)
        (d / f"{stamp}-{label}.html").write_text(page.content(), encoding="utf-8")
        # keep only the newest 20 files so the disk never fills up
        files = sorted(d.iterdir(), key=lambda p: p.stat().st_mtime)
        for old in files[:-20]:
            old.unlink(missing_ok=True)
    except Exception:  # debugging must never crash the tracker
        log.debug("could not save debug files", exc_info=True)


def _select_term(page: Page, term: str) -> None:
    link = page.get_by_role("link", name=term, exact=True)
    try:
        link.wait_for(state="visible", timeout=STEP_TIMEOUT_MS)
    except PWTimeout as e:
        _check_blocked(page)
        raise SiteChangedError(f'Term link "{term}" not found on the start page') from e

    keyword_box = page.locator("#PTS_KEYWORDS3")
    # PeopleSoft sometimes ignores a click made before its scripts finish loading,
    # so try a few times.
    for attempt in range(3):
        page.wait_for_load_state("load")
        link.click()
        try:
            keyword_box.wait_for(state="visible", timeout=15_000)
            return
        except PWTimeout:
            log.info("term click not registered yet (attempt %d), retrying", attempt + 1)
            if not link.is_visible():
                break
    _check_blocked(page)
    raise SiteChangedError("Keyword search box did not appear after choosing the term")


def _search_and_open(page: Page, class_number: str) -> None:
    box = page.locator("#PTS_KEYWORDS3")
    box.fill(class_number)
    box.press("Enter")

    course_link = page.locator(f'a[href*="CLASS_NBR={class_number}"]').first
    no_results = page.get_by_text(
        re.compile(r"no (classes|results) (were )?(found|returned)", re.I)
    )
    try:
        course_link.or_(no_results).first.wait_for(state="attached", timeout=NAV_TIMEOUT_MS)
    except PWTimeout as e:
        _check_blocked(page)
        raise SiteChangedError("Search results did not load") from e

    if no_results.count() and not course_link.count():
        raise SiteChangedError(f"HCC search found no class {class_number} (removed or renumbered?)")

    course_link.click()


def _read_grid(page: Page, class_number: str) -> dict:
    target = f"Class Nbr {class_number}"
    row_loc = page.locator('tr[id*="_row_"]', has_text=target)
    try:
        row_loc.first.wait_for(state="visible", timeout=NAV_TIMEOUT_MS)
    except PWTimeout as e:
        _check_blocked(page)
        raise SiteChangedError(f'Class grid row "{target}" did not appear') from e

    rows = page.evaluate(_GRID_JS)
    for row in rows:
        if any(target in v for v in row.values()):
            return row
    raise SiteChangedError(f"Grid headers changed; couldn't map row for {target}: {rows[:2]}")


def _parse(row: dict, class_number: str) -> ClassStatus:
    def get(*names: str) -> str:
        for n in names:
            for k, v in row.items():
                if k.lower() == n.lower():
                    return v
        return ""

    status = get("Status")
    seats = get("Seats")
    if not status or not seats:
        raise SiteChangedError(f"Status/Seats columns missing: {row}")

    m = SEATS_RE.search(seats)
    open_seats = int(m.group(1)) if m else (0 if "closed" in seats.lower() else None)
    total = int(m.group(2)) if m else None

    return ClassStatus(
        class_number=class_number,
        status=status,
        seats_text=seats,
        open_seats=open_seats,
        total_seats=total,
        instructor=get("Instructor"),
        days_times=get("Days and Times"),
        room=get("Room"),
        session=get("Session"),
        checked_at=time.time(),
    )


def _check_once(browser: Browser, class_number: str, term: str) -> ClassStatus:
    # A brand-new context = a brand-new guest session (no old cookies).
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    context.set_default_timeout(STEP_TIMEOUT_MS)
    page = context.new_page()
    try:
        try:
            resp = page.goto(START_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        except PWTimeout as e:
            raise ScrapeError("HCC site did not respond (timeout)") from e
        if resp is not None and resp.status in (429, 503):
            raise RateLimitedError(f"HCC returned HTTP {resp.status}")
        if resp is not None and resp.status >= 400:
            raise ScrapeError(f"HCC returned HTTP {resp.status}")

        _select_term(page, term)
        _search_and_open(page, class_number)
        row = _read_grid(page, class_number)
        return _parse(row, class_number)
    except SiteChangedError:
        _save_debug(page, "site-changed")
        raise
    except PWTimeout as e:
        _save_debug(page, "timeout")
        raise ScrapeError(f"Timed out: {e}") from e
    finally:
        context.close()


def check_class(class_number: str = CONFIG.class_number, term: str = CONFIG.term_name) -> ClassStatus:
    """Do one full check. Retries once with a fresh guest session if it expired."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            try:
                return _check_once(browser, class_number, term)
            except SessionExpiredError:
                log.warning("Guest session expired - starting a fresh one")
                return _check_once(browser, class_number, term)
        except ScrapeError:
            raise
        except Exception as e:  # network errors from Chromium, etc.
            raise ScrapeError(f"{type(e).__name__}: {e}") from e
        finally:
            browser.close()
