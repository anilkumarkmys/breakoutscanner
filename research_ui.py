"""TAG scanner workbench and per-stock recorded signal history."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config import ensure_dirs
from data_loader import load_bars
from research_scanners import (
    IST, daily_bars, fetch_delivery, fetch_industries, scan_research, symbol_history,
)
from results_store import append_scan_history, list_history_dates

KINDS = ["Opening range", "Volume & delivery", "Relative strength", "EMA / RSI"]
HISTORY_KINDS = {
    "Opening range": "orb", "Volume & delivery": "volume",
    "Relative strength": "strength", "EMA / RSI": "momentum",
}


@st.cache_data(ttl=300, show_spinner=False)
def _detail_bars(symbol: str, timeframe: str) -> pd.DataFrame:
    if timeframe == "1D":
        return daily_bars(symbol)
    return load_bars(symbol, timeframe, use_cache=False)


@st.cache_data(ttl=3600, show_spinner=False)
def _industries() -> dict:
    return fetch_industries()


@st.cache_data(ttl=300, show_spinner=False)
def _delivery(day: date) -> pd.DataFrame:
    return fetch_delivery(day)


def stock_detail(symbol: str, key: str, signal: pd.Series | None = None) -> None:
    st.markdown(f"#### {symbol} · stock details")
    timeframe = st.selectbox("Chart timeframe", ["1D", "1H", "1W", "1M"], key=f"{key}_tf")
    try:
        bars = _detail_bars(symbol, timeframe)
    except Exception as exc:
        st.warning(f"Price data is unavailable for {symbol}: {type(exc).__name__}")
        bars = pd.DataFrame()
    if not bars.empty:
        last = bars.iloc[-1]
        a, b, c = st.columns(3)
        a.metric("Last bar close ₹", f"{last.close:,.2f}")
        b.metric("Last bar high / low ₹", f"{last.high:,.2f} / {last.low:,.2f}")
        c.metric("Bar date", str(bars.index[-1]))
        tail = bars.tail(120)
        chart = go.Figure(go.Candlestick(
            x=tail.index, open=tail.open, high=tail.high, low=tail.low, close=tail.close,
            name=symbol, increasing_line_color="#5dbb7f", decreasing_line_color="#e06552",
        ))
        # Levels belong to the underlying chart even when a different chart period is selected.
        if signal is not None:
            for column, label, color in (
                ("range_high", "Opening high", "#d7ab50"),
                ("range_low", "Opening low", "#b4945c"),
                ("entry", "Signal entry", "#ffd36b"),
                ("tp1", "TP1", "#5dbb7f"), ("tp2", "TP2", "#5dbb7f"),
                ("tp3", "TP3", "#5dbb7f"), ("sl", "SL", "#e06552"),
            ):
                value = signal.get(column)
                if value is not None and pd.notna(value):
                    chart.add_hline(y=float(value), line_dash="dot", line_color=color,
                                    annotation_text=f"{label} {float(value):,.2f}")
        chart.update_layout(
            template="plotly_dark", height=440, xaxis_rangeslider_visible=False,
            paper_bgcolor="#090909", plot_bgcolor="#11100d", margin=dict(t=20, b=20),
        )
        st.plotly_chart(chart, use_container_width=True, key=f"{key}_chart")
        st.caption("Yahoo Finance candles · bar dates shown above · daily data uses completed sessions.")

    st.markdown("##### Recorded signal history")
    today = datetime.now(IST).date()
    earliest = min(
        (day for kind in ["breakout", "cpr", *HISTORY_KINDS.values()]
         for day in list_history_dates(kind)), default=today,
    )
    span = st.date_input(
        "History date range", value=(max(earliest, today - timedelta(days=30)), today),
        min_value=earliest, max_value=today, key=f"{key}_history_dates",
    )
    if len(span) != 2:
        st.info("Select an end date to load history.")
        return
    try:
        history = symbol_history(symbol, *span)
    except (OSError, ValueError) as exc:
        st.warning(f"Could not read history: {type(exc).__name__}")
        return
    if history.empty:
        st.info("No recorded signals for this stock in the selected dates.")
        return
    columns = [col for col in (
        "scanner", "scanned_at", "session", "bar_time", "session_date", "timeframe",
        "direction", "close", "level", "breakout_pct", "volume_ratio", "type",
        "signal_time", "rsi", "excess_return_pp",
    ) if col in history]
    st.dataframe(history[columns], hide_index=True, use_container_width=True)
    st.download_button("Download this stock's history", history.to_csv(index=False),
                       file_name=f"{symbol}_signal_history.csv", key=f"{key}_history_dl")


def render_stock_tab(symbols: list[str]) -> None:
    st.markdown("#### Stock details & signal history")
    symbol = st.selectbox("Stock", symbols, key="stock_detail_symbol")
    if st.button("Load stock details", type="primary", key="stock_detail_load"):
        st.session_state["stock_detail_loaded"] = symbol
    if st.session_state.get("stock_detail_loaded") == symbol:
        stock_detail(symbol, "stock_detail")


def _delivery_controls(frame: pd.DataFrame) -> pd.DataFrame:
    from research_scanners import parse_delivery_csv

    if frame.empty:
        return frame
    with st.expander("NSE delivery data", expanded=True):
        st.caption("Delivery quantity and percentage come from NSE's security-wise full bhavcopy, published after close.")
        upload = st.file_uploader("Upload NSE full bhavcopy CSV", type="csv", key="delivery_upload")
        session = date.fromisoformat(str(frame.session.max()))
        requested_day = st.date_input("Delivery report date", value=session, key="delivery_day")
        try:
            if upload is not None:
                st.session_state["research_delivery"] = parse_delivery_csv(upload.getvalue())
            if st.button("Fetch NSE delivery report", key="delivery_fetch"):
                st.session_state["research_delivery"] = _delivery(requested_day)
        except Exception as exc:
            st.warning(f"Delivery report unavailable ({type(exc).__name__}). You can upload the NSE CSV.")
        delivery = st.session_state.get("research_delivery")
        if delivery is None or delivery.empty:
            st.info("Load a report to add delivery columns and enable delivery filters.")
            return frame
        dates = ", ".join(sorted(delivery.delivery_session.unique()))
        st.caption(f"Loaded delivery report for {dates}. Rows join only when stock and session both match.")
        merged = frame.merge(
            delivery, how="left", left_on=["symbol", "session"],
            right_on=["symbol", "delivery_session"], validate="many_to_one",
        )
        matched = int(merged.delivery_pct.notna().sum())
        st.caption(f"{matched} of {len(merged)} stocks have delivery data for the matching session.")
        minimum = st.slider("Minimum delivery (%)", 0, 100, 0, key="delivery_min")
        if minimum:
            merged = merged.loc[merged.delivery_pct >= minimum]
        return merged


def render_research_tab(symbols: list[str], universe: str) -> None:
    st.markdown("#### Scanners")
    kind = st.radio("Scanner", KINDS, horizontal=True, key="research_kind")
    if st.toggle("F&O stocks only", key="research_fno_only"):
        from fno_loader import fno_symbol_set

        eligible = fno_symbol_set()
        symbols = [symbol for symbol in symbols if symbol in eligible]
    opening, fast, slow, lookback = 15, 9, 21, 20
    if kind == "Opening range":
        opening = st.selectbox("Opening range (minutes)", [15, 30, 60], key="research_opening")
        st.caption(
            "09:15 IST opening range from completed 5-minute candles. First close beyond the range "
            "sets entry, the opposite range edge sets SL, and targets are 1R / 2R / 3R. "
            "The session date identifies historical results outside market hours."
        )
    elif kind == "Volume & delivery":
        st.caption("Latest completed daily volume divided by the preceding 20-session average. Delivery uses a separate NSE report.")
    elif kind == "Relative strength":
        lookback = st.selectbox("Return lookback (sessions)", [5, 20, 60, 120], index=1, key="research_lookback")
        st.caption("Stock return minus NIFTY return in percentage points, using shared trading dates. Industry groups use NSE's classification.")
    else:
        a, b = st.columns(2)
        fast = int(a.number_input("Fast EMA", 2, 100, 9, key="research_fast"))
        slow = int(b.number_input("Slow EMA", 3, 200, 21, key="research_slow"))
        st.caption("Completed daily closes · current-bar EMA crossover · Wilder RSI(14). Bullish momentum requires fast EMA above slow EMA and RSI ≥55, bearish momentum requires RSI ≤45.")
        if fast >= slow:
            st.warning("Fast EMA must be shorter than slow EMA.")
            return

    settings = (tuple(symbols), opening, fast, slow, lookback)
    state_key = f"research_{HISTORY_KINDS[kind]}"
    if st.button("Run scanner", type="primary", key="research_run"):
        progress = st.progress(0.0, text="Loading market data…")
        try:
            def update(done, total, symbol):
                progress.progress(done / max(total, 1), text=f"{symbol} · {done}/{total}")

            frame, meta = scan_research(
                symbols, kind, opening_minutes=opening, fast=fast, slow=slow,
                lookback=lookback, progress_callback=update,
            )
            meta["universe"] = universe
            meta["settings"] = settings
            st.session_state[state_key] = (frame, meta)
            if not frame.empty:
                saved = frame.copy()
                saved["scanner"] = HISTORY_KINDS[kind]
                saved["opening_minutes"] = opening if kind == "Opening range" else None
                saved["fast_period"] = fast if kind == "EMA / RSI" else None
                saved["slow_period"] = slow if kind == "EMA / RSI" else None
                saved["lookback_sessions"] = lookback if kind == "Relative strength" else None
                ensure_dirs()
                append_scan_history(saved, kind=HISTORY_KINDS[kind],
                                    scanned_at=datetime.fromisoformat(meta["scanned_at"]))
        except Exception as exc:
            st.error(f"Scan could not finish: {exc}")
        finally:
            progress.empty()

    result = st.session_state.get(state_key)
    if result is None:
        st.info(f"Run the scanner for {len(symbols)} stocks in {universe}.")
        return
    frame, meta = result
    if meta["settings"] != settings:
        st.warning("Settings changed. Run the scanner again to apply them.")
        return
    st.caption(f"Scanned {meta['scanned_at']} · {meta['universe']} · {len(frame)}/{meta['requested']} stocks with usable data")
    if meta["failed"] or meta["unavailable"]:
        with st.expander("Data coverage"):
            st.write({"Fetch errors": meta["failed"], "Missing or insufficient bars": meta["unavailable"]})
    if frame.empty:
        st.info("No usable data. ORB requires a complete opening range and daily screens require sufficient completed sessions.")
        return

    view = frame.copy()
    if kind == "Opening range":
        direction = st.selectbox("Show", ["All", "bullish", "bearish", "inside range"], key="orb_direction")
        if direction != "All":
            view = view.loc[view.direction == direction]
        view = view.sort_values(["session", "symbol"], ascending=[False, True])
    elif kind == "Volume & delivery":
        minimum = st.slider("Minimum volume multiple", 1.0, 10.0, 1.5, 0.25, key="research_volume_min")
        view = view.loc[view.volume_ratio >= minimum].sort_values("volume_ratio", ascending=False)
        view = _delivery_controls(view)
    elif kind == "Relative strength":
        view = view.sort_values("excess_return_pp", ascending=False)
        if st.toggle("Show industry rotation", key="research_industry"):
            try:
                view["industry"] = view.symbol.map(_industries()).fillna("Unclassified")
                # Sessions must agree before comparing groups.
                latest = view.loc[view.session == view.session.max()]
                groups = latest.loc[latest.industry != "Unclassified"].groupby("industry").agg(
                    stocks=("symbol", "count"), excess_return_pp=("excess_return_pp", "mean"),
                ).sort_values("excess_return_pp", ascending=False)
                st.dataframe(groups, use_container_width=True)
                st.caption(f"Equal-weight industry averages of scanned stocks for {latest.session.max()}. Group counts show coverage.")
            except Exception as exc:
                st.warning(f"Industry classification unavailable: {type(exc).__name__}")
    else:
        mode = st.selectbox("Filter", ["All", "Fresh crossovers", "Bullish momentum", "Bearish momentum"], key="momentum_filter")
        if mode == "Fresh crossovers":
            view = view.loc[view.crossover != "None"]
        elif mode != "All":
            view = view.loc[view.momentum == mode.split()[0]]
        low, high = st.slider("RSI range", 0, 100, (0, 100), key="momentum_rsi")
        view = view.loc[view.rsi.between(low, high)].sort_values("rsi", ascending=False)

    st.markdown(f"**{len(view)} stocks** · sessions {frame.session.min()} → {frame.session.max()}")
    column_config = {
        column: st.column_config.NumberColumn(label, format="%.2f")
        for column, label in {
            "close": "Close ₹", "range_high": "Opening high ₹", "range_low": "Opening low ₹",
            "entry": "Entry ₹", "sl": "SL ₹", "tp1": "TP1 ₹", "tp2": "TP2 ₹", "tp3": "TP3 ₹",
            "volume_ratio": "Volume ×", "change_pct": "Change %", "delivery_pct": "Delivery %",
            "stock_return_pct": "Stock return %", "nifty_return_pct": "NIFTY return %",
            "excess_return_pp": "Excess return (pp)", "ema_fast": "Fast EMA ₹",
            "ema_slow": "Slow EMA ₹", "rsi": "RSI(14)",
        }.items()
    }
    column_config.update({"symbol": "Stock", "session": "Session date", "signal_time": "Signal time IST",
                          "bar_time": "Bar time IST", "scanned_at": "Scanned at IST"})
    st.dataframe(view, hide_index=True, use_container_width=True,
                 column_config=column_config, key="research_results_table")
    st.download_button("Download scanner CSV", view.to_csv(index=False),
                       file_name=f"{HISTORY_KINDS[kind]}_scan.csv", key="research_csv")
    if not view.empty:
        with st.expander("Stock chart & recorded signals"):
            symbol = st.selectbox("Result stock", view.symbol.tolist(), key=f"{state_key}_detail")
            if st.checkbox("Load selected stock", key=f"{state_key}_load"):
                stock_detail(symbol, state_key, view.loc[view.symbol == symbol].iloc[0])
