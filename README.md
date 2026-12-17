# Stock Analyst (stocklens)

A local, deterministic stock-analysis engine for the Hermes Agent
`stock-analyst` skill. **No cloud LLM required** — all indicators, patterns
and returns are computed locally in Python; Hermes (running on the local
Strata/Qwen4 backend) drives it conversationally.

## Guarantees

- **Read-only market access.** No brokerage integration, no order placement,
  ever. Data sources are public quote/filings APIs only.
- **No fabricated data.** Missing values are returned as `None`/`NaN` and
  labeled `n/a` or "unavailable". Every payload carries a source label and a
  UTC fetch timestamp. Delayed-quote caveats are printed in reports.
- **Deterministic math.** RSI, MACD, Stochastic/StochRSI, VWAP, SMA, EMA,
  ATR, Bollinger Bands, relative volume, candlestick patterns, support/
  resistance and divergences are plain pandas/numpy implementations with
  unit tests. No "predictions" are ever generated — only descriptions of
  current/past state and historical backtests (clearly labeled as such).
- **Credentials stay out of source code.** Finnhub (optional) is read from
  `STOCKLENS_FINNHUB_KEY` env var or `~/.config/stock-analyst/credentials.json`
  (chmod 600). Everything works without it (Finnhub sections are skipped).

## Layout

```
~/stock-analyst/
├── .venv/                  # isolated Python 3.12 environment
├── stocklens/              # the engine package
│   ├── config.py           # paths, credentials, timeframe limits
│   ├── data.py             # yfinance + optional Finnhub (timestamps on everything)
│   ├── sec.py              # SEC EDGAR filings + company facts (official)
│   ├── indicators.py       # RSI/MACD/Stoch/VWAP/SMA/EMA/ATR/BB/RelVol
│   ├── patterns.py         # candlestick pattern detection
│   ├── analysis.py         # support/resistance, divergences, summaries
│   ├── charts.py           # interactive plotly candlestick charts -> HTML
│   ├── portfolio.py        # SQLite portfolio (fractional shares, dividends, RoC)
│   ├── screener.py         # rule-based screening
│   ├── backtest.py         # sma_cross / rsi_reversion backtests
│   ├── alerts.py           # SQLite price/indicator alerts + cooldown dedupe
│   ├── report.py           # markdown market report generator
│   └── cli.py              # command-line interface
├── tests/                  # pytest suite (offline by default; network marked)
├── data/                   # portfolio.db, alerts.db, SEC ticker cache
├── charts/                 # generated chart HTML
└── reports/                # generated markdown reports
```

## Quick start

```bash
VENV=~/stock-analyst/.venv/bin/python

$VENV -m stocklens verify              # installation check (incl. live quote)
$VENV -m stocklens verify --offline    # no-network check
$VENV -m stocklens quote AAPL          # latest quote (JSON, timestamped)
$VENV -m stocklens analyze LUNR --timeframe 1d
$VENV -m stocklens chart LUNR --timeframe 1d   # -> charts/*.html (interactive)
$VENV -m stocklens news LUNR
$VENV -m stocklens filings LUNR --form 10-Q
$VENV -m stocklens facts LUNR          # SEC company facts
$VENV -m stocklens report --symbols LUNR,SCHD,YMAX   # markdown report
```

Portfolio (fractional shares supported):

```bash
$VENV -m stocklens portfolio add --symbol SCHD --tx-type BUY --quantity 2.5 --price 34.10 --date 2026-12-01
$VENV -m stocklens portfolio dividend --symbol SCHD --date 2026-12-15 --amount 12.30 --dist-type dividend
$VENV -m stocklens portfolio positions --prices SCHD,YMAX
$VENV -m stocklens portfolio dividends --symbol SCHD
```

Alerts, screening, backtesting:

```bash
$VENV -m stocklens alert add --symbol LUNR --condition price_below --threshold 8 --note "add more"
$VENV -m stocklens alert check        # exit code 3 when alerts fired (cron-friendly)
$VENV -m stocklens screen --symbols AAPL,MSFT,LUNR --rule rsi_below:35 --rule relvol_above:1.5
$VENV -m stocklens backtest AAPL --strategy sma_cross --fast 50 --slow 200 --period 5y
```

Timeframes: `1m 2m 5m 15m 30m 1h 60m 1d 1wk 1mo` (provider limits apply:
1m ≤ 7 days, 5m/15m ≤ 60 days, 1h ≤ 730 days — enforced and reported).

## Tests

```bash
cd ~/stock-analyst && .venv/bin/python -m pytest        # offline suite (default)
.venv/bin/python -m pytest -m network                   # live-data smoke tests
```

## Scheduled reports (Hermes cron)

See `docs/cron-reports.md`. Short version: a Hermes cron job runs
`report` and `alert check` on a schedule and delivers the markdown to you.

## Optional: Finnhub

Free key at https://finnhub.io → then either:

```bash
echo '{"finnhub_api_key": "***"}' > ~/.config/stock-analyst/credentials.json
chmod 600 ~/.config/stock-analyst/credentials.json
```

or `export STOCKLENS_FINNHUB_KEY=*** Free-tier realtime is limited; the
skill labels every Finnhub payload with its source and timestamp.