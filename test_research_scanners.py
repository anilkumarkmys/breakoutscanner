"""Regression checks for session timing, look-ahead and report alignment."""

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from research_scanners import (
    IST, completed_daily, momentum_signal, orb_signal, parse_delivery_csv,
    relative_strength, symbol_history, volume_signal,
)


def daily(values):
    index = pd.bdate_range("2026-09-01", periods=len(values))
    return pd.DataFrame({"open": values, "high": values, "low": values,
                         "close": values, "volume": 100.0}, index=index)


class ScannerRegressionTests(unittest.TestCase):
    def opening(self):
        index = pd.date_range("2026-11-30 09:15", periods=5, freq="5min", tz=IST)
        return pd.DataFrame({
            "open": [100, 100, 100, 102, 104], "high": [101, 102, 101, 104, 111],
            "low": [99, 98, 99, 100, 103], "close": [100, 100, 100, 103, 110],
            "volume": 100,
        }, index=index)

    def test_orb_uses_completed_bars_and_utc_conversion(self):
        bars = self.opening().tz_convert("UTC")
        before_close = orb_signal(bars, now=datetime(2026, 11, 30, 9, 34, tzinfo=IST))
        self.assertEqual(before_close["direction"], "inside range")
        after_close = orb_signal(bars, now=datetime(2026, 11, 30, 9, 35, tzinfo=IST))
        self.assertEqual(after_close["entry"], 103)
        self.assertEqual(after_close["sl"], 98)
        self.assertEqual(after_close["tp1"], 108)
        self.assertEqual(after_close["close"], 103)  # 09:35 candle is still forming
        self.assertTrue(after_close["signal_time"].endswith("09:35:00+05:30"))

    def test_missing_opening_bar_is_not_a_valid_range(self):
        self.assertIsNone(orb_signal(self.opening().iloc[1:],
                                    now=datetime(2026, 11, 30, 10, tzinfo=IST)))

    def test_range_cannot_include_next_session_or_premarket(self):
        bars = self.opening()
        extra = bars.iloc[:1].copy()
        extra.index = pd.DatetimeIndex([pd.Timestamp("2026-12-01 09:10", tz=IST)])
        extra["high"] = 999
        result = orb_signal(pd.concat([bars, extra]),
                            now=datetime(2026, 12, 1, 9, 14, tzinfo=IST))
        self.assertEqual(result["session"], "2026-11-30")
        self.assertEqual(result["range_high"], 102)

    def test_daily_screen_omits_incomplete_session(self):
        bars = daily(list(range(1, 66)))
        today = bars.index[-1]
        now = datetime.combine(today.date(), datetime.min.time()).replace(hour=12, tzinfo=IST)
        self.assertEqual(len(completed_daily(bars, now)), len(bars) - 1)

    def test_volume_baseline_excludes_signal_bar(self):
        bars = daily([100] * 21)
        bars.loc[bars.index[-1], "volume"] = 1000
        self.assertEqual(volume_signal(bars)["volume_ratio"], 10)

    def test_relative_strength_uses_shared_dates(self):
        stock = daily([100, 110, 120, 125])
        benchmark = daily([100, 100, 110, 120]).drop(stock.index[1])
        row = relative_strength(stock, benchmark, 2)
        self.assertAlmostEqual(row["excess_return_pp"], 5)

    def test_wilder_rsi_handles_flat_and_one_way_prices(self):
        self.assertEqual(momentum_signal(daily([100] * 40))["rsi"], 50)
        self.assertEqual(momentum_signal(daily(list(range(100, 140))))["rsi"], 100)
        self.assertEqual(momentum_signal(daily(list(range(140, 100, -1))))["rsi"], 0)

    def test_delivery_date_and_eq_series_are_preserved(self):
        data = b"SYMBOL, SERIES, DATE1, DELIV_QTY, DELIV_PER\nABC, EQ, 27-Nov-2026, 300, 35\nABC, BE, 30-Nov-2026, 20, 100\nXYZ, EQ, 27-Nov-2026, -, -\n"
        report = parse_delivery_csv(data)
        self.assertEqual(list(report.symbol), ["ABC", "XYZ"])
        self.assertEqual(report.iloc[0].delivery_session, "2026-11-27")
        self.assertTrue(pd.isna(report.iloc[1].delivery_pct))

    def test_symbol_history_only_reads_selected_symbol_and_range(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pd.DataFrame({"symbol": ["ABC", "XYZ"], "scanned_at": ["2026-11-30T10:00:00+05:30"] * 2}).to_csv(root / "breakout_2026-11-30.csv", index=False)
            pd.DataFrame({"symbol": ["ABC"]}).to_csv(root / "orb_2026-11-27.csv", index=False)
            with patch("config.HISTORY_DIR", root):
                rows = symbol_history("ABC", date(2026, 11, 30), date(2026, 11, 30))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows.iloc[0].scanner, "breakout")


if __name__ == "__main__":
    unittest.main()
