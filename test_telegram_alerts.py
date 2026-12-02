"""Notification regressions without making Telegram requests."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

import telegram_alerts as alerts


def signals():
    return pd.DataFrame([
        {"symbol": symbol, "direction": "bullish", "timeframe": tf,
         "bar_time": "2026-12-02", "close": 105, "level": 100,
         "breakout_pct": strength, "volume_ratio": 2}
        for symbol, tf, strength in [
            ("AAA", "1D", 10), ("AAA", "1H", 5), ("BBB", "1D", 8),
            ("CCC", "1D", 6), ("DDD", "1D", 4), ("EEE", "1D", 3), ("FFF", "1D", 2),
        ]
    ])


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 2, 10, 30, tzinfo=alerts.IST)
        fetch = patch.object(alerts, "fetch_option_chain", return_value=None)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def test_digest_includes_exact_contract_and_premium_labels(self):
        plan = alerts.OptionPlan(
            symbol="AAA", direction="bullish", opt_type="CE", strike=105,
            expiry="29-Dec-2026", option_ltp=4.5, entry=105, sl=99.5,
            tps=(110.5, 116, 121.5), live=True, prem_tps=(7.5, 11, 15), prem_sl=2,
        )
        message = alerts.digest(signals().head(1), self.now, {"AAA": (plan, "02-Dec-2026 10:25:00")})
        self.assertIn("Option 105 CE · Expiry 29-Dec-2026", message)
        self.assertIn("Option LTP / entry ₹4.50", message)
        self.assertIn("Model premium TP1 ₹7.50", message)
        self.assertIn("Model premium SL ₹2.00", message)
        self.assertIn("NSE chain as of 02-Dec-2026 10:25:00 IST", message)
        picks, _ = alerts.pick_new_signals(signals(), frozenset(signals().symbol), {}, "t", "c", self.now)
        five_contracts = {symbol: (plan, "02-Dec-2026 10:25:00") for symbol in picks.symbol}
        self.assertLessEqual(len(alerts.digest(picks, self.now, five_contracts)), 4096)

    def test_unavailable_chain_is_explicit_and_digest_fits_telegram(self):
        picks, _ = alerts.pick_new_signals(signals(), frozenset(signals().symbol), {}, "t", "c", self.now)
        message = alerts.digest(picks, self.now, alerts.option_plans(picks))
        self.assertIn("ATM strike estimate", message)
        self.assertIn("option premium unavailable", message)
        self.assertNotIn("Option LTP / entry ₹", message)
        self.assertLessEqual(len(message), 4096)

    def test_top_five_unique_fno_stocks_and_deduplication(self):
        frame = signals()
        eligible = frozenset(frame.symbol)
        picks, keys = alerts.pick_new_signals(frame, eligible, {}, "test-token", "test-chat", self.now)
        self.assertEqual(picks.symbol.tolist(), ["AAA", "BBB", "CCC", "DDD", "EEE"])
        self.assertEqual(len(keys), 10)
        self.assertTrue(all(len(key) == 64 for key in keys))
        sent = dict.fromkeys(keys, self.now.isoformat())
        next_picks, _ = alerts.pick_new_signals(frame, eligible, sent, "test-token", "test-chat", self.now)
        self.assertEqual(next_picks.symbol.tolist(), ["FFF"])
        # Switching a stock to another timeframe must not repeat it during the same day.
        self.assertNotIn("AAA", next_picks.symbol.tolist())

    def test_stale_daily_bars_and_non_fno_stocks_are_excluded(self):
        frame = signals()
        frame.loc[frame.symbol == "AAA", "bar_time"] = "2026-12-01"
        picks, _ = alerts.pick_new_signals(frame, frozenset({"AAA", "BBB"}), {}, "t", "c", self.now)
        self.assertEqual(picks.symbol.tolist(), ["BBB"])

    def test_market_close_and_weekends_skip_calendar_request(self):
        with patch.object(alerts.nse_requests, "get") as get:
            self.assertFalse(alerts.regular_market_session(self.now.replace(hour=15, minute=30))[0])
            self.assertFalse(alerts.regular_market_session(self.now.replace(day=5))[0])
            get.assert_not_called()

    def test_holiday_and_regular_day_use_validated_calendar(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "calendar.json"
            path.write_text(json.dumps({"year": 2026, "refreshed_at": self.now.isoformat(),
                                        "holidays": ["2026-12-02"]}))
            with patch.object(alerts, "CALENDAR_PATH", path):
                self.assertFalse(alerts.regular_market_session(self.now)[0])
                self.assertTrue(alerts.regular_market_session(self.now.replace(day=3))[0])

    def test_delivery_failure_never_advances_ledger(self):
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}
        with patch.dict("os.environ", env), patch.object(alerts, "regular_market_session", return_value=(True, "ok")), \
                patch.object(alerts, "load_scan_results", return_value=(signals(), {"scanned_at": self.now.isoformat()})), \
                patch.object(alerts, "datetime") as clock, patch.object(alerts, "_read_json", return_value={}), \
                patch.object(alerts, "_write_json") as save, patch.object(alerts, "fno_symbol_set", return_value=frozenset(signals().symbol)), \
                patch.object(alerts.requests, "post", return_value=Mock(status_code=403)):
            clock.now.return_value = self.now
            self.assertEqual(alerts.notify(), 1)
            save.assert_not_called()

    def test_confirmed_delivery_writes_only_hashes_and_timestamps(self):
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}
        response = Mock(status_code=200)
        response.json.return_value = {"ok": True}
        with patch.dict("os.environ", env), patch.object(alerts, "regular_market_session", return_value=(True, "ok")), \
                patch.object(alerts, "load_scan_results", return_value=(signals(), {"scanned_at": self.now.isoformat()})), \
                patch.object(alerts, "datetime") as clock, patch.object(alerts, "_read_json", return_value={}), \
                patch.object(alerts, "_write_json") as save, patch.object(alerts, "fno_symbol_set", return_value=frozenset(signals().symbol)), \
                patch.object(alerts.requests, "post", return_value=response) as post:
            clock.now.return_value = self.now
            self.assertEqual(alerts.notify(), 0)
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["chat_id"], "test-chat")
            self.assertIn("Stock entry", payload["text"])
            ledger = save.call_args.args[1]
            self.assertEqual(len(ledger["sent"]), 10)
            self.assertNotIn("test-token", json.dumps(ledger))
            self.assertNotIn("test-chat", json.dumps(ledger))


if __name__ == "__main__":
    unittest.main()
