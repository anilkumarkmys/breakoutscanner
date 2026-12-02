"""Top-five private Telegram alerts after scheduled breakout scans."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from curl_cffi import requests as nse_requests

from config import DATA_DIR
from fno_loader import fno_symbol_set
from options_plan import OptionPlan, build_plan, fetch_option_chain
from results_store import load_scan_results
from signal_rating import signal_grade, signal_score

IST = ZoneInfo("Asia/Kolkata")
STATE_PATH = DATA_DIR / "telegram_alert_state.json"
CALENDAR_PATH = DATA_DIR / "alert_calendar.json"
HOLIDAY_URL = "https://www.nseindia.com/api/holiday-master?type=trading"


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    # A corrupted ledger must not silently reset duplicate suppression.
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def regular_market_session(now: datetime) -> tuple[bool, str]:
    now = now.astimezone(IST)
    if now.weekday() >= 5 or not time(9, 15) <= now.time() < time(15, 30):
        return False, "Outside the regular NSE session (09:15–15:30 IST, weekdays)."
    calendar = _read_json(CALENDAR_PATH)
    refreshed = pd.to_datetime(calendar.get("refreshed_at"), errors="coerce", utc=True)
    stale = pd.isna(refreshed) or pd.Timestamp(now).tz_convert("UTC") - refreshed > pd.Timedelta(days=7)
    if calendar.get("year") != now.year or stale:
        try:
            response = nse_requests.get(HOLIDAY_URL, impersonate="chrome", timeout=15)
            response.raise_for_status()
            rows = response.json().get("CM", [])
            days = sorted({
                datetime.strptime(row["tradingDate"], "%d-%b-%Y").date().isoformat()
                for row in rows
                if datetime.strptime(row["tradingDate"], "%d-%b-%Y").year == now.year
            })
            if not days:
                return False, "NSE holiday calendar did not cover this year. Alerts paused."
            calendar = {"year": now.year, "holidays": days, "refreshed_at": now.isoformat()}
            _write_json(CALENDAR_PATH, calendar)
        except (requests.RequestException, nse_requests.RequestsError, ValueError, KeyError, TypeError):
            return False, "NSE holiday calendar could not be verified. Alerts paused."
    if now.date().isoformat() in calendar.get("holidays", []):
        return False, "NSE trading holiday. Alerts paused."
    return True, "Regular NSE session."


def _key(value: str, token: str, chat: str) -> str:
    return hmac.new(token.encode(), f"{chat}|{value}".encode(), hashlib.sha256).hexdigest()


def pick_new_signals(
    frame: pd.DataFrame, eligible: frozenset[str], sent: dict, token: str, chat: str,
    now: datetime,
) -> tuple[pd.DataFrame, list[str]]:
    if frame.empty:
        return frame, []
    data = frame.copy()
    data["symbol"] = data.symbol.astype(str).str.strip().str.upper()
    data = data.loc[data.symbol.isin(eligible)]
    for column in ("close", "level", "breakout_pct", "volume_ratio"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna(subset=["close", "level", "breakout_pct", "volume_ratio"])
    if data.empty:
        return data, []
    data["_score"] = data.apply(signal_score, axis=1)
    data = data.sort_values(["_score", "symbol", "timeframe"], ascending=[False, True, True])
    selected, keys, ideas = [], [], set()
    for _, row in data.iterrows():
        if row.get("direction") not in {"bullish", "bearish"}:
            continue
        bar = pd.to_datetime(row.get("bar_time"), errors="coerce")
        if pd.isna(bar):
            continue
        if row.timeframe in {"1H", "1D"} and bar.date() != now.date():
            continue
        entry = pd.to_numeric(row.get("close"), errors="coerce")
        level = pd.to_numeric(row.get("level"), errors="coerce")
        if pd.isna(entry) or pd.isna(level) or entry <= 0 or level <= 0:
            continue
        idea = f"{row.symbol}|{row.direction}"
        signal_key = _key(f"signal|{idea}|{row.timeframe}|{bar.isoformat()}", token, chat)
        daily_key = _key(f"day|{idea}|{now.date().isoformat()}", token, chat)
        if idea in ideas or signal_key in sent or daily_key in sent:
            continue
        selected.append(row)
        ideas.add(idea)
        keys.extend([signal_key, daily_key])
        if len(selected) == 5:
            break
    return pd.DataFrame(selected), keys


def option_plans(frame: pd.DataFrame) -> dict[str, tuple[OptionPlan, str]]:
    """Fetch each selected stock's nearest-expiry ATM contract once per digest."""
    def price(row):
        chain = fetch_option_chain(str(row.symbol), timeout=5, expiries_to_fetch=1)
        plan = build_plan(str(row.symbol), str(row.direction), float(row.close), float(row.level), chain)
        timestamp = str((chain or {}).get("records", {}).get("timestamp") or "unavailable")
        return str(row.symbol), (plan, timestamp)

    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(price, [row for _, row in frame.iterrows()]))


def digest(
    frame: pd.DataFrame, scanned_at: datetime,
    plans: dict[str, tuple[OptionPlan, str]] | None = None,
) -> str:
    lines = ["TAG Breakout Scanner · New F&O signals", scanned_at.strftime("Scan %d %b %Y, %I:%M %p IST")]
    for _, row in frame.iterrows():
        contract_data = (plans or {}).get(str(row.symbol))
        if contract_data is None:
            contract_data = (
                build_plan(str(row.symbol), str(row.direction), float(row.close), float(row.level)),
                "unavailable",
            )
        plan, timestamp = contract_data
        if plan.live:
            contract = f"Option {plan.strike:g} {plan.opt_type} · Expiry {plan.expiry}"
            premium = f"Option LTP / entry ₹{plan.option_ltp:,.2f}" if plan.option_ltp and plan.option_ltp > 0 else "Option LTP / entry unavailable"
            if plan.prem_tps is not None and plan.prem_sl is not None:
                premium += (
                    f"\nModel premium TP1 ₹{plan.prem_tps[0]:,.2f} / TP2 ₹{plan.prem_tps[1]:,.2f} / TP3 ₹{plan.prem_tps[2]:,.2f}"
                    f"\nModel premium SL ₹{plan.prem_sl:,.2f}"
                )
            else:
                premium += "\nPremium targets unavailable"
            premium += f"\nNSE chain as of {timestamp} IST"
        else:
            contract = f"ATM strike estimate {plan.strike:g} {plan.opt_type} · Expiry {plan.expiry}"
            premium = "NSE chain unavailable · option premium unavailable"
        lines.append(
            f"\n{row.symbol} · Grade {signal_grade(row)} · {row.direction.upper()} · {row.timeframe}\n"
            f"Bar {row.bar_time}\n{contract}\n{premium}\n"
            f"Break {float(row.breakout_pct):+.2f}% · Volume {float(row.volume_ratio):.2f}x\n"
            f"Stock entry ₹{plan.entry:,.2f} · SL ₹{plan.sl:,.2f}\n"
            f"Stock TP1 ₹{plan.tps[0]:,.2f} / TP2 ₹{plan.tps[1]:,.2f} / TP3 ₹{plan.tps[2]:,.2f}"
        )
    lines.append("\nResearch signals. Premium targets are model estimates at stock targets, assuming unchanged IV and no time decay.\nhttps://tag-breakoutscanner.streamlit.app/")
    return "\n".join(lines)


def notify() -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram alerts disabled. Configure TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        return 0
    now = datetime.now(IST)
    allowed, reason = regular_market_session(now)
    if not allowed:
        print(reason)
        return 0
    frame, meta = load_scan_results()
    stamp = pd.to_datetime(meta.get("scanned_at"), errors="coerce", utc=True)
    if pd.isna(stamp) or stamp.tz_convert(IST).date() != now.date():
        print("No scan from today's IST session. No alert sent.")
        return 0
    age = pd.Timestamp(now).tz_convert("UTC") - stamp
    if age < pd.Timedelta(0) or age > pd.Timedelta(minutes=90):
        print("Scan timestamp is stale or in the future. No alert sent.")
        return 0
    if frame is None or frame.empty:
        print("No breakout signals in this scan.")
        return 0
    state = _read_json(STATE_PATH)
    if not isinstance(state.get("sent", {}), dict):
        raise ValueError("Invalid notification ledger")
    cutoff = (now - timedelta(days=180)).isoformat()
    sent = {key: value for key, value in state.get("sent", {}).items() if value >= cutoff}
    selected, keys = pick_new_signals(frame, fno_symbol_set(), sent, token, chat, now)
    if selected.empty:
        print("No new eligible F&O signals. No alert sent.")
        return 0
    plans = option_plans(selected)
    message = digest(selected, stamp.tz_convert(IST).to_pydatetime(), plans)
    # Recheck after slow chain/universe fetches so a delayed job cannot post after close.
    allowed, reason = regular_market_session(datetime.now(IST))
    if not allowed:
        print(reason)
        return 0
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": message,
                  "link_preview_options": {"is_disabled": True}},
            timeout=20,
        )
        if response.status_code != 200 or response.json().get("ok") is not True:
            print(f"Telegram rejected the alert (HTTP {response.status_code}). Check the bot and chat setup.")
            return 1
    except (requests.RequestException, ValueError):
        # Request errors contain the URL and token. Never print the raw exception.
        print("Telegram delivery could not be confirmed. Check the next workflow run before retrying.")
        return 1
    sent.update(dict.fromkeys(keys, now.isoformat()))
    _write_json(STATE_PATH, {"sent": sent})
    print(f"Telegram confirmed delivery of {len(selected)} new F&O signals.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(notify())
    except (OSError, ValueError, KeyError, TypeError):
        print("Alert configuration or stored state could not be read. No automatic retry performed.")
        raise SystemExit(1)
