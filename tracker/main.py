"""HCC class seat tracker - entry point.

Usage:
  python -m tracker                 # run forever (Docker / cloud VM)
  python -m tracker --once          # one check then exit (GitHub Actions)
  python -m tracker --dry-run       # one check, print result, send nothing
  python -m tracker --test-telegram # send a test message and exit

This program only watches. It NEVER enrolls you in anything.
"""
from __future__ import annotations

import argparse
import logging
import os
import random
import signal
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import notifier, reporter
from . import state as state_mod
from .config import CONFIG, START_URL
from .scraper import ClassStatus, RateLimitedError, ScrapeError, check_class

log = logging.getLogger("tracker")
_stop = False


def _now_local() -> datetime:
    return datetime.now(ZoneInfo(CONFIG.timezone))


def _fmt_time(ts: float | None) -> str:
    if not ts:
        return "never"
    return datetime.fromtimestamp(ts, ZoneInfo(CONFIG.timezone)).strftime("%b %d %I:%M %p %Z")


def _class_header() -> str:
    return f"{CONFIG.course_label}\nClass #{CONFIG.class_number} | {CONFIG.instructor} | {CONFIG.term_name}"


def _handle_success(st: state_mod.State, cs: ClassStatus) -> None:
    # Monitoring was broken and now works again -> tell the user once.
    if st.error_alert_sent:
        notifier.send(f"✅ Tracker recovered and is checking again.\n{_class_header()}\n{cs.summary()}")
    st.consecutive_failures = 0
    st.error_alert_sent = False

    if cs.is_available and not st.open_alert_sent:
        sent = notifier.send(
            "🚨 SEAT AVAILABLE! 🚨\n"
            f"{_class_header()}\n"
            f"{cs.summary()}\n"
            f"{cs.days_times} | {cs.room}\n\n"
            "Go enroll yourself NOW in MyEagle (the bot will not enroll for you).\n"
            f"Class search: {START_URL}"
        )
        # Only mark as sent if Telegram accepted it, so a failed send is retried next check.
        st.open_alert_sent = sent
    elif not cs.is_available and st.open_alert_sent:
        notifier.send(f"🔒 Class is no longer available.\n{_class_header()}\n{cs.summary()}\nI'll alert you if it opens again.")
        st.open_alert_sent = False
    elif (
        st.last_status is not None
        and cs.status != st.last_status
        and not cs.is_available
    ):
        # e.g. Closed -> Wait List: useful to know, not an emergency.
        notifier.send(f"ℹ️ Status changed: {st.last_status} → {cs.status}\n{_class_header()}\n{cs.summary()}")

    st.last_status = cs.status
    st.last_seats_text = cs.seats_text
    st.last_success_ts = cs.checked_at


def _handle_failure(st: state_mod.State, err: Exception) -> None:
    st.consecutive_failures += 1
    log.error("Check failed (%d in a row): %s", st.consecutive_failures, err)
    if st.consecutive_failures >= CONFIG.failures_before_alert and not st.error_alert_sent:
        hint = (
            "The HCC page may have changed its layout." if "SiteChanged" in type(err).__name__
            else "HCC may be down, slow, or rate-limiting. The bot keeps retrying."
        )
        st.error_alert_sent = notifier.send(
            "⚠️ Tracker problem: monitoring is NOT working right now.\n"
            f"{_class_header()}\n"
            f"Failed {st.consecutive_failures} checks in a row.\n"
            f"Last error: {type(err).__name__}: {str(err)[:300]}\n"
            f"{hint}\nLast successful check: {_fmt_time(st.last_success_ts)}"
        )


def _maybe_heartbeat(st: state_mod.State) -> None:
    now = _now_local()
    today = now.strftime("%Y-%m-%d")
    if now.hour < CONFIG.heartbeat_hour or st.last_heartbeat_date == today:
        return
    healthy = st.consecutive_failures == 0
    msg = (
        f"{'💚' if healthy else '🟠'} Daily check-in: tracker is running.\n"
        f"{_class_header()}\n"
        f"Current: {st.last_status or 'unknown'} | Seats: {st.last_seats_text or 'unknown'}\n"
        f"Checks since last check-in: {st.checks_since_heartbeat}\n"
        f"Last successful check: {_fmt_time(st.last_success_ts)}"
    )
    if not healthy:
        msg += f"\nCurrently failing ({st.consecutive_failures} in a row)."
    if notifier.send(msg):
        st.last_heartbeat_date = today
        st.checks_since_heartbeat = 0


def run_check(st: state_mod.State) -> bool:
    """One full cycle: check site, send any needed alerts, save state."""
    ok = True
    st.last_attempt_ts = time.time()
    cs, err = None, None
    try:
        cs = check_class()
        log.info("Class %s -> %s (%s)", cs.class_number, cs.summary(), cs.instructor)
        if CONFIG.instructor.lower() not in cs.instructor.lower():
            log.warning("Instructor is now %r (expected %r)", cs.instructor, CONFIG.instructor)
        _handle_success(st, cs)
        if os.environ.get("STATUS_PING", "").strip().lower() in ("1", "true", "yes"):
            # Temporary "prove it's running" mode: report every check.
            where = "GitHub cloud" if os.environ.get("GITHUB_ACTIONS") else "this machine"
            notifier.send(
                f"🛰️ Check ran on {where} at {_fmt_time(cs.checked_at)}\n"
                f"{_class_header()}\n{cs.summary()}"
            )
    except Exception as e:  # ScrapeError and anything unexpected
        ok = False
        err = e
        _handle_failure(st, e)
        if isinstance(e, RateLimitedError):
            st.extra["rate_limited_until"] = time.time() + 30 * 60
    st.checks_since_heartbeat += 1
    _maybe_heartbeat(st)
    state_mod.save(st)
    (CONFIG.data_dir / "alive").write_text(str(time.time()))  # for Docker healthcheck
    # Last step, after alerts and state are safe: tell the Worker (for /status etc.).
    try:
        reporter.send_report(
            reporter.build_payload(ok, cs, err, st.last_attempt_ts, st.consecutive_failures)
        )
    except Exception:
        log.warning("status report skipped", exc_info=True)
    return ok


def _sleep_seconds(st: state_mod.State) -> float:
    base = CONFIG.interval_minutes * 60
    if st.consecutive_failures:
        # back off: 5, 10, 20, 30 min... be gentle when the site is struggling
        base = min(base * 2 ** (st.consecutive_failures - 1), 30 * 60)
    until = st.extra.get("rate_limited_until", 0)
    if until > time.time():
        base = max(base, until - time.time())
    return base + random.uniform(0, 30)  # small jitter so we never hit on exact marks


def _start_watchdog(max_silence_s: float = 45 * 60) -> None:
    """If the main loop freezes (e.g. a stuck browser), kill the process so
    Docker's restart policy starts a fresh one."""
    import os
    import threading

    alive = CONFIG.data_dir / "alive"

    def watch():
        while True:
            time.sleep(60)
            try:
                age = time.time() - float(alive.read_text())
            except Exception:
                continue
            # longest normal gap: 30 min back-off + a slow check, so 45 min means stuck
            if age > max_silence_s:
                log.critical("Main loop frozen for %.0f s - exiting so Docker restarts me", age)
                logging.shutdown()
                os._exit(1)

    threading.Thread(target=watch, daemon=True, name="watchdog").start()


def _on_signal(signum, _frame):
    global _stop
    log.info("Got signal %s, stopping after current step", signum)
    _stop = True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HCC class seat tracker (watch only, never enrolls)")
    ap.add_argument("--once", action="store_true", help="one check then exit")
    ap.add_argument("--dry-run", action="store_true", help="check and print; no Telegram, no state")
    ap.add_argument("--test-telegram", action="store_true", help="send a test Telegram message")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    CONFIG.data_dir.mkdir(parents=True, exist_ok=True)

    if args.test_telegram:
        ok = notifier.send(f"👋 Test message from your HCC class tracker.\n{_class_header()}")
        print("Telegram test:", "SENT ✅" if ok else "FAILED ❌ (check token / chat id)")
        return 0 if ok else 1

    if args.dry_run:
        try:
            cs = check_class()
        except ScrapeError as e:
            print(f"FAILED: {type(e).__name__}: {e}")
            return 1
        print(f"{_class_header()}\n{cs.summary()}\nAvailable: {cs.is_available}")
        for k, v in cs.to_dict().items():
            print(f"  {k}: {v}")
        return 0

    if not CONFIG.telegram_ready:
        log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set - alerts will only be logged")

    st = state_mod.load()

    if args.once:
        # Several triggers (GitHub schedule + external scheduler) may fire close together.
        # Never hit HCC more than once per ~5 minutes: skip if a check started recently.
        # Safety net only (the workflow has the precise duplicate guard): skip if a check
        # started under a minute ago, which can only happen with simultaneous triggers.
        min_gap = 60
        if st.last_attempt_ts and time.time() - st.last_attempt_ts < min_gap:
            log.info("Skipping: last check was %.0f s ago (< %d s)", time.time() - st.last_attempt_ts, min_gap)
            return 0
        return 0 if run_check(st) else 1

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    log.info("Tracker started: class %s, every %d min", CONFIG.class_number, CONFIG.interval_minutes)
    (CONFIG.data_dir / "alive").write_text(str(time.time()))
    _start_watchdog()
    first = True
    while not _stop:
        run_check(st)
        if first:
            first = False
            notifier.send(
                f"🤖 Tracker started.\n{_class_header()}\n"
                f"Current: {st.last_status or 'check failed'} | Seats: {st.last_seats_text or '-'}\n"
                f"Checking every {CONFIG.interval_minutes} min. Daily check-in at {CONFIG.heartbeat_hour}:00."
            )
        wait = _sleep_seconds(st)
        log.info("Next check in %.0f s", wait)
        end = time.time() + wait
        while not _stop and time.time() < end:
            time.sleep(min(5, end - time.time()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
