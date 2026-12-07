"""Drop delayed scheduled scans outside their actual IST operating window."""

import json
import os
from datetime import datetime, time

from config import SCAN_META_JSON
from telegram_alerts import IST, trading_day


def time_window(now: datetime, post_close: bool) -> bool:
    now = now.astimezone(IST)
    start, end = (time(15, 35), time(16, 30)) if post_close else (time(9, 15), time(15, 20))
    return now.weekday() < 5 and start <= now.time() <= end


def decision(now: datetime, event: str, schedule: str) -> tuple[bool, str]:
    if event != "schedule":
        return True, "Manual scan requested. Telegram retains its market-session guard."
    post_close = schedule == "15 10 * * 1-5"
    if not time_window(now, post_close):
        return False, "Delayed scheduled trigger is outside its IST scan window."
    allowed, reason = trading_day(now)
    if not allowed:
        return False, reason
    if SCAN_META_JSON.exists() and not post_close:
        try:
            stamp = datetime.fromisoformat(json.loads(SCAN_META_JSON.read_text(encoding="utf-8"))["scanned_at"])
            age = (now - stamp.astimezone(IST)).total_seconds()
            if 0 <= age < 20 * 60:
                return False, "A scan completed less than 20 minutes ago. Skipping duplicate trigger."
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return True, reason


if __name__ == "__main__":
    allowed, reason = decision(datetime.now(IST), os.getenv("EVENT_NAME", "schedule"), os.getenv("SCHEDULE", ""))
    print(reason)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"run={'true' if allowed else 'false'}\n")
