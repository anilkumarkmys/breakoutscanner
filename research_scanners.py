"""Opening-range, volume, relative-strength and momentum research screens."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta
from io import BytesIO
from typing import Callable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf
from curl_cffi import requests

from config import NIFTY500_URL
from data_loader import _YF_LOCK, _normalize_ohlcv, fetch_daily, yahoo_ticker

IST = ZoneInfo("Asia/Kolkata")


def daily_bars(symbol: str) -> pd.DataFrame:
    """Fresh daily bars, excluding the current session until its regular close."""
    return completed_daily(fetch_daily(symbol, days=220))


def completed_daily(bars: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    now = pd.Timestamp(now or datetime.now(IST))
    now = now.tz_localize(IST) if now.tzinfo is None else now.tz_convert(IST)
    cutoff = now.date() if now.time() >= time(15, 30) else now.date() - timedelta(days=1)
    return bars.loc[pd.to_datetime(bars.index).date <= cutoff].copy()


def intraday_bars(symbol: str) -> pd.DataFrame:
    """Preserve timezone until conversion to IST, unlike the legacy hourly loader."""
    with _YF_LOCK:
        raw = yf.download(
            yahoo_ticker(symbol), period="5d", interval="5m", auto_adjust=True,
            progress=False, threads=False, timeout=15,
        )
    if raw.empty:
        return raw
    index = pd.DatetimeIndex(raw.index)
    # yfinance returns exchange-local naive bars when timezone is absent.
    index = index.tz_localize(IST) if index.tz is None else index.tz_convert(IST)
    out = _normalize_ohlcv(raw)
    out.index = index
    return out.sort_index().loc[lambda df: ~df.index.duplicated(keep="last")]


def orb_signal(bars: pd.DataFrame, minutes: int = 15, now: datetime | None = None) -> dict | None:
    """First completed close beyond the opening range in the latest session."""
    if bars.empty:
        return None
    now = pd.Timestamp(now or datetime.now(IST))
    now = now.tz_localize(IST) if now.tzinfo is None else now.tz_convert(IST)
    data = bars.copy().sort_index()
    index = pd.DatetimeIndex(data.index)
    data.index = index.tz_localize(IST) if index.tz is None else index.tz_convert(IST)
    data = data.loc[~data.index.duplicated(keep="last")]
    data = data.between_time("09:15", "15:25")
    data = data.loc[data.index + pd.Timedelta(minutes=5) <= now]
    if data.empty:
        return None
    session = data.index[-1].date()
    data = data.loc[data.index.date == session]
    start = pd.Timestamp(datetime.combine(session, time(9, 15)), tz=IST)
    end = start + pd.Timedelta(minutes=minutes)
    opening = data.loc[(data.index >= start) & (data.index < end)]
    required = pd.date_range(start, end, freq="5min", inclusive="left")
    if not required.isin(opening.index).all() or opening[["high", "low"]].isna().any().any():
        return None
    after = data.loc[data.index >= end]
    high, low = float(opening.high.max()), float(opening.low.min())
    breaks = after.loc[(after.close > high) | (after.close < low)]
    result = {
        "session": session.isoformat(), "bar_time": data.index[-1].isoformat(),
        "range_high": high, "range_low": low, "close": float(data.close.iloc[-1]),
        "direction": "inside range", "signal_time": None, "entry": None, "sl": None,
        "tp1": None, "tp2": None, "tp3": None, "status": "Waiting for breakout",
    }
    if breaks.empty:
        return result
    signal = breaks.iloc[0]
    bullish = signal.close > high
    sign = 1 if bullish else -1
    entry = float(signal.close)
    sl = low if bullish else high
    risk = abs(entry - sl)
    result.update(
        direction="bullish" if bullish else "bearish",
        signal_time=(breaks.index[0] + pd.Timedelta(minutes=5)).isoformat(),
        entry=entry, sl=sl, tp1=entry + sign * risk,
        tp2=entry + sign * risk * 2, tp3=entry + sign * risk * 3,
        status="Above range" if result["close"] > high else (
            "Below range" if result["close"] < low else "Back inside range"
        ),
    )
    return result


def volume_signal(bars: pd.DataFrame) -> dict | None:
    if len(bars) < 21:
        return None
    avg = float(bars.volume.iloc[-21:-1].mean())
    if not np.isfinite(avg) or avg <= 0:
        return None
    last = bars.iloc[-1]
    return {
        "session": bars.index[-1].date().isoformat(), "close": float(last.close),
        "volume": float(last.volume), "average_volume": avg,
        "volume_ratio": float(last.volume / avg),
        "change_pct": float((last.close / bars.close.iloc[-2] - 1) * 100),
    }


def momentum_signal(bars: pd.DataFrame, fast: int = 9, slow: int = 21) -> dict | None:
    if len(bars) < max(slow + 1, 30):
        return None
    close = pd.to_numeric(bars.close, errors="coerce")
    ema_fast = close.ewm(span=fast, adjust=False, min_periods=fast).mean()
    ema_slow = close.ewm(span=slow, adjust=False, min_periods=slow).mean()
    # Wilder's original smoothing uses a simple average for its first 14 moves.
    delta = close.diff()
    gain, loss = delta.clip(lower=0), -delta.clip(upper=0)
    avg_gain, avg_loss = float(gain.iloc[1:15].mean()), float(loss.iloc[1:15].mean())
    for g, l in zip(gain.iloc[15:], loss.iloc[15:]):
        avg_gain = (avg_gain * 13 + g) / 14
        avg_loss = (avg_loss * 13 + l) / 14
    rsi = 50.0 if avg_gain == avg_loss == 0 else (
        100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    )
    bullish = ema_fast.iloc[-1] > ema_slow.iloc[-1]
    cross_up = bullish and ema_fast.iloc[-2] <= ema_slow.iloc[-2]
    cross_down = not bullish and ema_fast.iloc[-1] < ema_slow.iloc[-1] and (
        ema_fast.iloc[-2] >= ema_slow.iloc[-2]
    )
    return {
        "session": bars.index[-1].date().isoformat(), "close": float(close.iloc[-1]),
        "ema_fast": float(ema_fast.iloc[-1]), "ema_slow": float(ema_slow.iloc[-1]),
        "rsi": rsi, "direction": "bullish" if bullish else "bearish",
        "crossover": "Bullish cross" if cross_up else ("Bearish cross" if cross_down else "None"),
        "momentum": "Bullish" if bullish and rsi >= 55 else (
            "Bearish" if not bullish and rsi <= 45 else "Neutral"
        ),
    }


def relative_strength(bars: pd.DataFrame, benchmark: pd.DataFrame, lookback: int) -> dict | None:
    aligned = pd.concat(
        [bars.close.rename("stock"), benchmark.close.rename("benchmark")], axis=1, join="inner",
    ).dropna()
    if len(aligned) <= lookback or aligned.iloc[-lookback - 1].min() <= 0:
        return None
    stock_return = (aligned.stock.iloc[-1] / aligned.stock.iloc[-lookback - 1] - 1) * 100
    benchmark_return = (
        aligned.benchmark.iloc[-1] / aligned.benchmark.iloc[-lookback - 1] - 1
    ) * 100
    return {
        "session": aligned.index[-1].date().isoformat(), "close": float(aligned.stock.iloc[-1]),
        "stock_return_pct": float(stock_return), "nifty_return_pct": float(benchmark_return),
        "excess_return_pp": float(stock_return - benchmark_return),
    }


def scan_research(
    symbols: list[str], kind: str, *, opening_minutes: int = 15,
    fast: int = 9, slow: int = 21, lookback: int = 20,
    progress_callback: Callable | None = None,
) -> tuple[pd.DataFrame, dict]:
    benchmark = daily_bars("NIFTY") if kind == "Relative strength" else None
    if benchmark is not None and benchmark.empty:
        raise ValueError("NIFTY benchmark data is unavailable. Retry the scan.")

    def scan_one(symbol: str) -> dict | None:
        if kind == "Opening range":
            row = orb_signal(intraday_bars(symbol), opening_minutes)
        else:
            bars = daily_bars(symbol)
            if kind == "Volume & delivery":
                row = volume_signal(bars)
            elif kind == "Relative strength":
                row = relative_strength(bars, benchmark, lookback)
            else:
                row = momentum_signal(bars, fast, slow)
        return {"symbol": symbol, **row} if row is not None else None

    rows, failed, unavailable = [], [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(scan_one, symbol): symbol for symbol in dict.fromkeys(symbols)}
        for done, future in enumerate(as_completed(futures), 1):
            symbol = futures[future]
            try:
                row = future.result()
                if row is None:
                    unavailable.append(symbol)
                else:
                    rows.append(row)
            except Exception:
                failed.append(symbol)
            if progress_callback:
                progress_callback(done, len(futures), symbol)
    frame = pd.DataFrame(rows)
    scanned_at = datetime.now(IST).isoformat(timespec="seconds")
    if not frame.empty:
        frame["scanned_at"] = scanned_at
    return frame, {
        "scanned_at": scanned_at, "failed": failed, "unavailable": unavailable,
        "requested": len(set(symbols)),
    }


def parse_delivery_csv(content: bytes) -> pd.DataFrame:
    frame = pd.read_csv(BytesIO(content), skipinitialspace=True)
    frame.columns = frame.columns.str.strip().str.upper()
    required = {"SYMBOL", "DATE1", "DELIV_QTY", "DELIV_PER"}
    if not required.issubset(frame.columns):
        raise ValueError("Use NSE's security-wise full bhavcopy CSV with DATE1, DELIV_QTY and DELIV_PER.")
    if "SERIES" in frame:
        frame = frame.loc[frame.SERIES.astype(str).str.strip() == "EQ"]
    out = pd.DataFrame({
        "symbol": frame.SYMBOL.astype(str).str.strip().str.upper(),
        "delivery_session": pd.to_datetime(frame.DATE1.astype(str).str.strip(), dayfirst=True, errors="coerce").dt.strftime("%Y-%m-%d"),
        "delivery_qty": pd.to_numeric(frame.DELIV_QTY, errors="coerce"),
        "delivery_pct": pd.to_numeric(frame.DELIV_PER, errors="coerce"),
    }).dropna(subset=["delivery_session"])
    out.loc[~out.delivery_pct.between(0, 100), "delivery_pct"] = np.nan
    return out.drop_duplicates(["symbol", "delivery_session"], keep="last")


def fetch_delivery(day: date) -> pd.DataFrame:
    url = f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"
    response = requests.get(url, impersonate="chrome", timeout=20)
    response.raise_for_status()
    return parse_delivery_csv(response.content)


def fetch_industries() -> dict[str, str]:
    response = requests.get(NIFTY500_URL, impersonate="chrome", timeout=15)
    response.raise_for_status()
    frame = pd.read_csv(BytesIO(response.content))
    return dict(zip(frame.Symbol.str.strip().str.upper(), frame.Industry.str.strip()))


def symbol_history(symbol: str, start: date, end: date) -> pd.DataFrame:
    """Read only recorded rows for one stock across all recorded dates and kinds."""
    from config import HISTORY_DIR

    rows = []
    for path in sorted(HISTORY_DIR.glob("*.csv")):
        kind, separator, day = path.stem.rpartition("_")
        if not separator:
            continue
        try:
            recorded_day = date.fromisoformat(day)
        except ValueError:
            continue
        if not start <= recorded_day <= end:
            continue
        for chunk in pd.read_csv(path, chunksize=2000):
            if "symbol" not in chunk:
                continue
            selected = chunk.loc[chunk.symbol.astype(str).str.upper() == symbol.upper()].copy()
            if not selected.empty:
                selected["scanner"] = kind
                rows.append(selected)
    if not rows:
        return pd.DataFrame()
    result = pd.concat(rows, ignore_index=True)
    if "scanned_at" in result:
        return result.sort_values("scanned_at", ascending=False, na_position="last")
    return result
