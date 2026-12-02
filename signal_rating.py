"""Shared breakout strength rating for tables and notifications."""

import pandas as pd


def review_breakouts(history: pd.DataFrame) -> pd.DataFrame:
    """Latest recorded observation per signal, with the Daily Review rank."""
    if history.empty:
        return history.copy()
    data = history.copy()
    data["breakout_pct"] = pd.to_numeric(data["breakout_pct"], errors="coerce")
    volume = pd.to_numeric(data["volume_ratio"], errors="coerce") if "volume_ratio" in data else pd.Series(1.0, index=data.index)
    data["_score"] = data.breakout_pct.abs() * volume.fillna(1.0)
    if "scanned_at" in data:
        keys = [key for key in ("symbol", "timeframe", "direction", "bar_time") if key in data]
        data = data.sort_values("scanned_at", kind="stable").drop_duplicates(keys, keep="last")
    return data


def automatic_top_five(history: pd.DataFrame) -> pd.DataFrame:
    """The Watchlist tab and Telegram must select the same five stocks."""
    data = review_breakouts(history)
    if data.empty:
        return data
    return (
        data.sort_values(["_score", "symbol", "timeframe"], ascending=[False, True, True], kind="stable")
        .drop_duplicates("symbol", keep="first").head(5)
    )


def signal_score(row: pd.Series) -> float:
    change = pd.to_numeric(row.get("breakout_pct"), errors="coerce")
    volume = pd.to_numeric(row.get("volume_ratio"), errors="coerce")
    score = (abs(float(change)) if pd.notna(change) else 0.0) * (
        float(volume) if pd.notna(volume) else 1.0
    )
    if str(row.get("is_52w_high", False)).strip().lower() in {"true", "1", "yes", "t"}:
        score *= 1.25
    if str(row.get("mode", "")).lower() == "strict":
        score *= 1.25
    return score


def signal_grade(row: pd.Series) -> str:
    score = signal_score(row)
    for grade, minimum in (("A+", 20.0), ("A", 8.0), ("B", 3.0)):
        if score >= minimum:
            return grade
    return "C"
