"""Check the rendered public app, scan freshness and Telegram delivery evidence."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import time as clock
from datetime import datetime, time

import requests

from telegram_alerts import IST, regular_market_session

APP_URL = "https://tag-breakoutscanner.streamlit.app/"
API_ROOT = "https://api.github.com/repos/anilkumarkmys/breakoutscanner"


def remote_json(path: str, token: str) -> dict:
    response = requests.get(
        f"{API_ROOT}/contents/{path}",
        headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=20,
    )
    if response.status_code == 404:
        return {}
    response.raise_for_status()
    return json.loads(base64.b64decode(response.json()["content"]))


def rendered_app(channel: str | None = None) -> tuple[bool, str]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=channel)
        try:
            page = browser.new_page()
            page.goto(APP_URL, wait_until="domcontentloaded", timeout=60000)
            deadline = clock.monotonic() + 90
            woke = False
            while clock.monotonic() < deadline:
                # Community Cloud embeds the real app at /~/+/. Checking only
                # the outer page or HTTP health endpoint can give a false result.
                for frame in list(page.frames):
                    try:
                        heading = frame.get_by_role("heading", name="TAG Breakout Scanner", exact=True)
                        if heading.count() and frame.get_by_role("tab").count() >= 6:
                            if frame.locator('[data-testid="stException"]').count():
                                return False, "The app rendered a Streamlit exception."
                            return True, "Public app header and scanner tabs rendered."
                        text = frame.locator("body").inner_text(timeout=1000)
                        if not woke and re.search(r"gone to sleep|app is sleeping|zzz", text, re.I):
                            button = frame.get_by_role("button", name=re.compile(r"get this app back up|wake", re.I))
                            if button.count():
                                button.first.click()
                                woke = True
                    except Exception:
                        continue  # frames can be replaced while the app wakes
                page.wait_for_timeout(2000)
            return False, "The public app did not render its header and tabs within 90 seconds."
        finally:
            browser.close()


def freshness_issues(now: datetime, meta: dict, ledger: dict, market_open: bool) -> list[str]:
    now = now.astimezone(IST)
    if not market_open or now.astimezone(IST).time() < time(10, 30):
        return []
    try:
        stamp = datetime.fromisoformat(meta["scanned_at"]).astimezone(IST)
    except (KeyError, TypeError, ValueError):
        return ["No valid scan timestamp is available."]
    age = (now - stamp).total_seconds()
    if stamp.date() != now.date() or age > 75 * 60 or age < 0:
        return [f"Scan data is overdue; last scan {stamp:%d %b %Y %H:%M IST}."]
    sent = ledger.get("sent", {})
    stamps = []
    for value in sent.values():
        try:
            stamps.append(datetime.fromisoformat(value).astimezone(IST))
        except (TypeError, ValueError):
            continue
    if meta.get("row_count", 0) and not any(stamp.date() == now.date() for stamp in stamps):
        return ["Today's scan contains signals but no Telegram delivery is recorded today."]
    return []


def recover_scan(token: str) -> str:
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(f"{API_ROOT}/actions/workflows/scan.yml/runs?per_page=15", headers=headers, timeout=20)
    response.raise_for_status()
    if any(run["status"] != "completed" for run in response.json().get("workflow_runs", [])):
        return "A scan is already queued or running."
    response = requests.post(
        f"{API_ROOT}/actions/workflows/scan.yml/dispatches", headers=headers,
        json={"ref": "main", "inputs": {"max_symbols": "500"}}, timeout=20,
    )
    response.raise_for_status()
    return "A recovery scan was dispatched; completion is pending."


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default=None, help="Use msedge for a local Windows check")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    now = datetime.now(IST)
    token = os.environ.get("GH_TOKEN", "")
    report = {"checked_at": now.isoformat(), "issues": [], "website": "unchecked"}
    try:
        ready, detail = rendered_app(args.channel)
        report["website"] = detail
        if not ready:
            report["issues"].append(detail)
    except Exception as error:
        report["issues"].append(f"Website rendering check failed ({type(error).__name__}).")
    try:
        meta = remote_json("data_cache/scan_meta.json", token)
        ledger = remote_json("data_cache/telegram_alert_state.json", token)
        report["last_scan"] = meta.get("scanned_at")
        report["last_telegram_delivery"] = max(ledger.get("sent", {}).values(), default=None)
        market_open, reason = regular_market_session(now)
        report["market"] = reason
        if (not market_open and now.weekday() < 5 and time(9, 15) <= now.time() < time(15, 30)
                and "calendar" in reason.lower()):
            report["issues"].append(reason)
        issues = freshness_issues(now, meta, ledger, market_open)
        report["issues"].extend(issues)
        if args.recover and market_open and issues and token:
            report["recovery"] = recover_scan(token)
    except Exception as error:
        report["issues"].append(f"Scan or delivery check failed ({type(error).__name__}).")
    output = json.dumps(report, indent=2)
    print(output)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(f"## TAG scanner health\n\n```json\n{output}\n```\n")
    if report["issues"] and os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        allowed, _ = regular_market_session(datetime.now(IST))
        if allowed:
            try:
                response = requests.post(
                    f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                    json={"chat_id": os.environ["TELEGRAM_CHAT_ID"],
                          "text": "TAG Scanner · Health alert\n" + now.strftime("%d %b %Y %H:%M IST") + "\n\n" + "\n".join(report["issues"]) + "\n" + report.get("recovery", "")},
                    timeout=20,
                )
                print("Operational Telegram alert delivered." if response.ok and response.json().get("ok") else "Operational Telegram delivery failed.")
            except (requests.RequestException, ValueError):
                print("Operational Telegram delivery could not be confirmed.")
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
