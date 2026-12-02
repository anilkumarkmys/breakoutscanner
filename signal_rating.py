"""Shared breakout strength rating for tables and notifications."""

import pandas as pd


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
