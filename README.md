# TAG Breakout Scanner

TAG Breakout Scanner is a multi-timeframe market scanner for Indian equities, with NIFTY 500 and F&O universe support. It detects Donchian-style resistance/support breaks with volume confirmation on **1 Hour**, **1 Day**, and **1 Week** bars.

Built with Python, [yfinance](https://github.com/ranaroussi/yfinance), and [Streamlit](https://streamlit.io/).

**Live app:** [tag-breakoutscanner.streamlit.app](https://tag-breakoutscanner.streamlit.app/) — try it in your browser (no install).

**Repository:** [github.com/anilkumarkmys/breakoutscanner](https://github.com/anilkumarkmys/breakoutscanner)

## Screenshot

Streamlit dashboard in the TAG black-and-gold theme — sidebar scan settings, force-refresh cache, gold summary metrics, and card view of bullish/bearish breakouts across 1H / 1D / 1W.

![TAG Breakout Scanner dashboard](docs/images/dashboard-screenshot.png)

---

## Features

- **Three timeframes:** 1H (yfinance hourly), 1D (daily), 1W (weekly resampled from daily)
- **Two detection modes:**
  - **Standard** — Donchian break + volume surge + strong close
  - **Strict (ATR)** — Standard rules + true range > ATR multiplier × ATR(14)
- **Bullish & bearish** breakouts
- **Card and table views** with candlestick charts
- **Local CSV cache** — scan results persist across app restarts; refresh only on **Force Refresh**
- **CLI** for headless scans and automation

---

## Quick start

### Try online (recommended)

Open the hosted app — configure scan settings in the sidebar and click **Force Refresh Scan**:

**👉 [https://tag-breakoutscanner.streamlit.app/](https://tag-breakoutscanner.streamlit.app/)**

### Run locally

```bash
cd breakoutscanner
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Open the URL shown in the terminal (default `http://localhost:8501`).

---

## Breakout logic

### Bullish

```
close > rolling_max(high, N).shift(1)
AND volume > vol_mult × SMA(volume, 20)
AND close in upper portion of bar (strong close)
```

### Bearish

```
close < rolling_min(low, N).shift(1)
AND volume > vol_mult × SMA(volume, 20)
AND close in lower portion of bar (strong close)
```

### Strict mode (additional filter)

```
true_range > atr_mult × ATR(14)
```

True range uses gaps: `max(H−L, |H−prev_close|, |L−prev_close|)`.

Default strict thresholds: **1.5×** volume, **1.2×** ATR (1.0× ATR on 1H).

---

## Project layout

```
tag-breakoutscanner/
├── app.py              # Streamlit UI
├── breakout.py         # Breakout detection engine
├── config.py           # Timeframe settings & constants
├── data_loader.py      # NIFTY 500 universe + OHLCV fetch/cache
├── results_store.py    # Scan CSV persistence
├── scanner.py          # Parallel universe scan
├── run_scanner.py      # CLI entry point
├── requirements.txt
├── docs/
│   └── images/
│       └── dashboard-screenshot.png
├── README.md
├── DISCLAIMER.md
└── IMPLEMENTATION.md   # Detailed setup & operations guide
```

---

## CLI usage

```bash
# Launch UI
python run_scanner.py app

# Scan first 100 symbols, all timeframes, strict mode
python run_scanner.py scan --max 100 --mode strict -t 1H -t 1D -t 1W

# Export to custom path (also updates app cache)
python run_scanner.py scan --max 500 -t 1D --csv breakouts.csv
```

---

## Scheduled scans (GitHub Actions)

A workflow ([.github/workflows/scan.yml](.github/workflows/scan.yml)) runs `run_ci_scan.py` on NSE market days — every 30 minutes from 09:37 to 15:07 IST plus a post-close scan at 15:45 IST — and commits the results. GitHub cron delivery can be late. The actual IST window and NSE holiday calendar are checked before scheduled scanning, and delayed overnight triggers are skipped. Intraday scans completed less than 20 minutes ago suppress duplicate scheduled work.

- `data_cache/scan_results.csv` / `cpr_scan_results.csv` — latest snapshot the app loads on start
- `data_cache/history/<kind>_YYYY-MM-DD.csv` — dated history that powers the **📅 Daily Review** tab

Each commit also triggers a Streamlit Cloud redeploy, so the hosted app refreshes itself with every scheduled scan. Run it manually from the Actions tab (`workflow_dispatch`) with a custom symbol count.

The separate **Scanner website and Telegram health** workflow runs daily at 09:10, 11:10,
13:10 and 15:10 IST. It opens the public page in Chromium, checks the embedded app header
and tabs, and uses the normal wake-up control when available. During a verified market
session it detects scans older than 75 minutes and missing daily Telegram delivery receipts.
It dispatches a recovery scan when needed and no scan is already queued or running.
An operational Telegram warning reports unresolved health problems during market hours.
Recovery dispatch is reported as pending until a subsequent check confirms fresh results.
GitHub scheduling and Streamlit availability remain external dependencies.

Each website tab shows the latest confirmed Telegram delivery time and a warning when
scan data is overdue during the session. Scanner signals and premium plans are research
outputs; broker order placement is not configured in this repository.

---

## Configuration

### Private Telegram alerts

Scheduled scans can send the **top five new F&O breakout signals** to your private bot chat.
Messages include the grade, direction, timeframe, scan time in IST, ATM option strike,
CE/PE and nearest expiry. When NSE is reachable they also include the option LTP,
chain timestamp, and model premium TP1/TP2/TP3/SL, alongside clearly labelled stock levels.
Premium targets use the existing option-plan repricing model with unchanged IV and no time decay.
If NSE is unavailable, strike and expiry are labelled estimates and premiums stay unavailable.

Create your bot with [@BotFather](https://t.me/BotFather), then run locally:

```powershell
python setup_telegram.py
```

The helper asks for the token using a hidden prompt, guides you to press Start in your bot's
private chat, and saves `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in this repository's
GitHub Actions secrets using your authenticated `gh` CLI. No test message is sent.
You can also set these two secrets manually under Settings → Secrets and variables → Actions.
Avoid putting the token in code, screenshots, URLs shared with others, or public issues.

Alerts are sent only during the regular NSE session, 09:15–15:30 IST on weekdays,
with holidays checked against NSE's trading calendar. The 15:45 post-close scan still
saves results and skips notifications. Delayed scans are checked again immediately
before posting. Signal freshness is limited to 90 minutes from the saved scan timestamp.

Only F&O members are eligible. The strongest signal represents a stock in each digest.
The same stock and direction is suppressed for the rest of that day, and the same
timeframe/bar signal is suppressed across subsequent runs. The committed ledger contains
only keyed hashes and timestamps. Telegram credentials and recipient identifiers stay
in GitHub secrets. Empty scans and runs with no new signals stay silent.
Confirmed delivery updates the ledger. If a delivery response is lost or the ledger commit
fails after Telegram accepts a message, a later retry can repeat it. Telegram sendMessage
does not support a client idempotency key.

Alerts follow the scheduled scanner cadence. Manual website scans currently do not send alerts.
Saved Messages requires Telegram user-account access. This integration uses a private bot chat.

During eligible market-hours runs, Telegram also receives **today's automatic Top 5 watchlist**
and a **Daily Review** summary. The Top 5 uses the same daily history and ranking helper as the
website's Watchlist tab, with one best signal per stock. It includes all qualifying equities and
labels F&O contracts where available. Manually starred picks are excluded from this notification.
Daily Review reports deduplicated bullish/bearish and timeframe categories, leaders, grades,
52-week-high and strict counts, and Virgin/Narrow CPR counts. Movement audits remain available in the app.
Each summary is sent again only when its content changes that IST day. Summaries can still be sent
when there are no new F&O breakout signals. Each successful message is checkpointed independently,
so a later message failure preserves the earlier delivery receipts.

| Setting | Default | Description |
|---------|---------|-------------|
| Lookback (N) | 20 bars | Donchian window |
| Volume mult | 1.25 (standard) / 1.5 (strict) | Min volume vs 20-bar avg |
| ATR mult | 1.2 | Strict mode TR/ATR threshold |
| Max symbols | 500 (UI default) | Full index; smaller values use even A–Z sample |

**Tip:** Keep **Max symbols to scan** at **500** for the full index. If you scan fewer, the app now samples **evenly across A–Z** (not just the first names in the NSE file).

---

## Data sources

- **Universe:** [NSE NIFTY 500 list](https://archives.nseindia.com/content/indices/ind_nifty500list.csv) (cached locally)
- **Prices:** Yahoo Finance (`.NS` suffix for NSE symbols)

Cached files are stored under `data_cache/` (gitignored).

---

## Disclaimer

> **Not financial advice.** See the full [DISCLAIMER.md](DISCLAIMER.md) before using this software.

This software is for **informational, educational, and research purposes only**. It does **not** constitute investment, trading, tax, or legal advice, and does not create an adviser–client relationship.

- **Risk of loss:** Trading securities involves substantial risk; you may lose some or all of your capital.  
- **No guarantees:** Signals are algorithmic outputs from historical data; past breakouts do not guarantee future results.  
- **Data limitations:** Prices from third-party sources (e.g. Yahoo Finance) may be delayed, incomplete, or inaccurate.  
- **Your responsibility:** Perform independent due diligence and consult a **SEBI-registered** or otherwise qualified financial adviser before trading.  
- **No liability:** Authors and contributors are not liable for losses arising from use of this tool.

By using this repository or application, you agree to the terms in [DISCLAIMER.md](DISCLAIMER.md).

---

## License

MIT License — see [LICENSE](LICENSE).

---

## Implementation guide

See **[IMPLEMENTATION.md](IMPLEMENTATION.md)** for step-by-step installation, configuration, deployment, and troubleshooting.


