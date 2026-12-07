"""Runtime checks for delayed cron events and overdue pipeline detection."""

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from scanner_health import freshness_issues
from scan_guard import decision, time_window
from telegram_alerts import IST


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 13, 30, tzinfo=IST)

    def test_delayed_cron_cannot_run_an_overnight_scan(self):
        self.assertFalse(time_window(self.now.replace(hour=23), False))
        allowed, reason = decision(self.now.replace(hour=23), "schedule", "7,37 4-9 * * 1-5")
        self.assertFalse(allowed)
        self.assertIn("Delayed", reason)
        self.assertTrue(time_window(self.now.replace(hour=15, minute=45), True))
        self.assertFalse(time_window(self.now.replace(hour=17), True))

    def test_holiday_guard_prevents_scheduled_scan(self):
        with patch("scan_guard.trading_day", return_value=(False, "Holiday")):
            self.assertFalse(decision(self.now, "schedule", "7,37 4-9 * * 1-5")[0])

    def test_fresh_scan_and_receipts_are_healthy(self):
        meta = {"scanned_at": "2026-12-07T13:00:00+05:30", "row_count": 5}
        ledger = {"sent": {"opaque-key": "2026-12-07T13:05:00+05:30"}}
        self.assertEqual(freshness_issues(self.now, meta, ledger, True), [])
        self.assertEqual(freshness_issues(self.now.astimezone(timezone.utc), meta, ledger, True), [])

    def test_overdue_data_and_missing_delivery_are_distinct(self):
        overdue = freshness_issues(self.now, {"scanned_at": "2026-12-04T13:00:00+05:30"}, {}, True)
        self.assertIn("overdue", overdue[0])
        missing = freshness_issues(self.now, {"scanned_at": "2026-12-07T13:00:00+05:30", "row_count": 5}, {}, True)
        self.assertIn("no Telegram delivery", missing[0])
        self.assertEqual(freshness_issues(self.now, {}, {}, False), [])
        self.assertEqual(freshness_issues(self.now.replace(hour=9), {}, {}, True), [])


if __name__ == "__main__":
    unittest.main()
