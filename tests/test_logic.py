"""Offline tests for alert logic (no website, no Telegram). Run: python -m unittest -v"""
import os
import tempfile
import time
import unittest
from dataclasses import replace
from unittest import mock

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["TELEGRAM_BOT_TOKEN"] = "x"
os.environ["TELEGRAM_CHAT_ID"] = "1"

from tracker import main, state as state_mod  # noqa: E402
from tracker.scraper import ClassStatus, SiteChangedError  # noqa: E402


def cs(status, seats_text, open_seats, total=14):
    return ClassStatus("18807", status, seats_text, open_seats, total, "Wei Li",
                       "Tuesday Thursday 6:00PM to 7:50PM", "Alief - Hayes", "12-LL", time.time())


CLOSED = cs("Closed", "Closed", 0, None)
OPEN = cs("Open", "Open Seats 2 of 14", 2)


class LogicTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.st = state_mod.State()
        p = mock.patch.object(main.notifier, "send", side_effect=lambda t, **k: self.sent.append(t) or True)
        p.start()
        self.addCleanup(p.stop)
        hb = mock.patch.object(main, "CONFIG", replace(main.CONFIG, heartbeat_hour=24))  # never
        hb.start()
        self.addCleanup(hb.stop)

    def run_with(self, result):
        side = result if isinstance(result, Exception) else None
        with mock.patch.object(main, "check_class", side_effect=side, return_value=result):
            main.run_check(self.st)

    def test_open_alert_sent_once(self):
        self.run_with(CLOSED)
        self.assertEqual(self.sent, [])
        self.run_with(OPEN)
        self.run_with(OPEN)
        self.run_with(OPEN)
        self.assertEqual(sum("SEAT AVAILABLE" in m for m in self.sent), 1)

    def test_reopen_alerts_again(self):
        for r in (OPEN, CLOSED, OPEN):
            self.run_with(r)
        self.assertEqual(sum("SEAT AVAILABLE" in m for m in self.sent), 2)
        self.assertEqual(sum("no longer available" in m for m in self.sent), 1)

    def test_error_alert_once_then_recovery(self):
        for _ in range(6):
            self.run_with(SiteChangedError("grid missing"))
        self.assertEqual(sum("Tracker problem" in m for m in self.sent), 1)
        self.run_with(CLOSED)
        self.assertEqual(sum("recovered" in m for m in self.sent), 1)
        self.assertEqual(self.st.consecutive_failures, 0)

    def test_failed_telegram_send_retried(self):
        main.notifier.send.side_effect = lambda t, **k: False
        self.run_with(OPEN)
        self.assertFalse(self.st.open_alert_sent)
        main.notifier.send.side_effect = lambda t, **k: self.sent.append(t) or True
        self.run_with(OPEN)
        self.assertTrue(self.st.open_alert_sent)

    def test_daily_heartbeat_once(self):
        self.st.last_heartbeat_date = None
        with mock.patch.object(main, "CONFIG", replace(main.CONFIG, heartbeat_hour=0)):
            self.run_with(CLOSED)
            self.run_with(CLOSED)
        self.assertEqual(sum("Daily check-in" in m for m in self.sent), 1)


class DuplicateGuardTest(unittest.TestCase):
    def test_once_skips_when_checked_recently(self):
        st = state_mod.State(last_attempt_ts=time.time() - 30)
        with mock.patch.object(main.state_mod, "load", return_value=st), \
             mock.patch.object(main, "check_class") as cc:
            self.assertEqual(main.main(["--once"]), 0)
            cc.assert_not_called()

    def test_once_runs_when_last_check_old(self):
        st = state_mod.State(last_attempt_ts=time.time() - 300, last_heartbeat_date="x")
        with mock.patch.object(main.state_mod, "load", return_value=st), \
             mock.patch.object(main, "check_class", return_value=CLOSED) as cc, \
             mock.patch.object(main.notifier, "send", return_value=True), \
             mock.patch.object(main, "CONFIG", replace(main.CONFIG, heartbeat_hour=24)):
            main.main(["--once"])
            cc.assert_called_once()


class ReporterTest(unittest.TestCase):
    def test_payload_success_and_failure(self):
        from tracker import reporter
        p = reporter.build_payload(True, OPEN, None, 123.0, 0)
        self.assertTrue(p["ok"]); self.assertEqual(p["open_seats"], 2); self.assertTrue(p["available"])
        self.assertIsNone(p["error"])
        p = reporter.build_payload(False, None, SiteChangedError("grid missing"), 124.0, 3)
        self.assertFalse(p["ok"]); self.assertIn("SiteChangedError", p["error"])
        self.assertNotIn("status", p)

    def test_report_failure_never_breaks_alerts(self):
        sent = []
        st = state_mod.State()
        with mock.patch.object(main.notifier, "send", side_effect=lambda t, **k: sent.append(t) or True), \
             mock.patch.object(main, "check_class", return_value=OPEN), \
             mock.patch.object(main.reporter, "send_report", side_effect=RuntimeError("worker down")), \
             mock.patch.object(main, "CONFIG", replace(main.CONFIG, heartbeat_hour=24)):
            self.assertTrue(main.run_check(st))
        self.assertTrue(any("SEAT AVAILABLE" in m for m in sent))
        self.assertTrue(st.open_alert_sent)

    def test_send_report_without_config_is_noop(self):
        from tracker import reporter
        with mock.patch.dict(os.environ, {"REPORT_URL": "", "REPORT_TOKEN": ""}):
            self.assertFalse(reporter.send_report({"ok": True, "ts": 1.0}))


if __name__ == "__main__":
    unittest.main()
