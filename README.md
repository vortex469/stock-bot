# Stock Analyst (stocklens)

A local, deterministic stock-analysis engine for the Hermes Agent
`stock-analyst` skill. **No cloud LLM required** — all indicators, patterns
and returns are computed locally in Python; Hermes (running on the local
Strata/Qwen4 backend) drives it conversationally.

## Guarantees

- **Read-only market access.** No brokerage account, order or trading API,
  ever. Data sources are public quote/filings APIs and, optionally, Schwab's
  read-only market data.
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
│   ├── ta.py               # v0.3 indicator engine (RSI/MACD/StochRSI/VWAP/BB)
│   ├── charts.py           # interactive plotly candlestick charts -> HTML
│   ├── portfolio.py        # SQLite portfolio (fractional shares, dividends, RoC)
│   ├── screener.py         # rule-based screening
│   ├── backtest.py         # sma_cross / rsi_reversion backtests
│   ├── options.py          # v0.4 options chain analytics (greeks, IV, PCR)
│   ├── options_intel.py    # v0.4 options intelligence layer
│   ├── fundamentals.py     # v0.5 instrument classification + research bundle
│   ├── valuation.py        # v0.5 multiples, DCF, scenarios
│   ├── fundamental_score.py# v0.5 deterministic scoring rubric (equity + ETF)
│   ├── earnings_div.py     # v0.5 earnings history/estimates + dividend analysis
│   ├── sec_intel.py        # v0.5 filing intelligence, insiders, offerings, risk diffs
│   ├── company.py          # v0.5 company package composer (20-key payload)
│   ├── provider.py         # v0.5 per-package provider memo (request budget)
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
$VENV -m stocklens portfolio list                              # newest first, with ids
$VENV -m stocklens portfolio edit --id 7 --price 34.01 --note "broker fix"
$VENV -m stocklens portfolio delete --id 7 --yes              # without --yes: shows the row, exit 2
$VENV -m stocklens portfolio history                           # audit log (newest first)
$VENV -m stocklens portfolio undo --audit-id 3
$VENV -m stocklens portfolio import --file export.csv --opening-date 2026-12-19 --dry-run
$VENV -m stocklens portfolio import --file export.csv --opening-date 2026-12-19
$VENV -m stocklens portfolio imports                           # import batches
$VENV -m stocklens portfolio undo-import --batch-id 1a2b3c4d5e6f
$VENV -m stocklens portfolio import --file history.csv --replaces 1a2b3c4d5e6f --dry-run
                                       # undo a batch + import, as ONE batch
```

Imports detect the format: StockLens CSV
(`date,symbol,tx_type,quantity,price,amount,fees,note,dist_type`), a Schwab
**Positions** export (one opening BUY per holding at cost basis / quantity on
the `--opening-date` you choose; cash, money-market, totals and option rows
skipped, symbols already held skipped) or a Schwab **Transactions** export
(Buy, Sell, Reinvest Shares, Qualified / Non-Qualified / Cash Dividend,
Reinvest Dividend, Return Of Capital; anything else is listed as unmapped,
never guessed). A cash dividend paid after a full sale (within 31 days) is
recorded on the last day held, with that day's shares and the note "paid
after sale; entitled on ex-date". `--replaces BATCH` undoes an earlier batch
and imports in one transaction; one `undo-import` of the new batch removes
its rows and restores the replaced ones. A dry run never migrates the real
database (it previews on a temporary copy when a migration is pending). Each
import is one audited batch that can be undone as a whole. The account name
and number in a Schwab export are never stored.

Every edit/delete keeps the previous row in the `transaction_audit` table
(schema v3, `PRAGMA user_version = 3`; v2 added import batches, v3 the
`replaces_batch` link) and can be undone once. A change that
would leave a later SELL selling more than is held is refused and nothing is
written. Deleting a DIVIDEND transaction also removes its distribution record
(both restored by undo); a dividend's date and note are its only editable
fields. Edits, deletes and undos are owner-only: the Hermes skill may list and
add, not change history.

Alerts, screening, backtesting:

```bash
$VENV -m stocklens alert add --symbol LUNR --condition price_below --threshold 8 --note "add more"
$VENV -m stocklens alert check        # exit code 3 when alerts fired (cron-friendly)
$VENV -m stocklens screen --symbols AAPL,MSFT,LUNR --rule rsi_below:35 --rule relvol_above:1.5
$VENV -m stocklens backtest AAPL --strategy sma_cross --fast 50 --slow 200 --period 5y
```

Company research (v0.5 — fundamentals, valuation, score, SEC intelligence):

```bash
$VENV -m stocklens company LUNR                      # full 18-section package (JSON)
$VENV -m stocklens company AAPL --sections score,valuation,dcf
$VENV -m stocklens company MSFT --dcf-growth 0.10 --dcf-discount 0.09 --dcf-terminal 0.03
$VENV -m stocklens company compare SCHD YMAX VTI AAPL --json   # side-by-side core metrics
```

Timeframes: `1m 2m 5m 15m 30m 1h 60m 1d 1wk 1mo` (provider limits apply:
1m ≤ 7 days, 5m/15m ≤ 60 days, 1h ≤ 730 days — enforced and reported).


## Schwab market data (optional)

Read-only quotes, intraday charts and option chains from your own Schwab
developer app (product: Market Data Production only). StockLens has no account,
order or trading requests.

1. Put `SCHWAB_APP_KEY`, `SCHWAB_APP_SECRET` and `SCHWAB_CALLBACK_URL` (an
   `https://127.0.0.1` address, exactly as registered) in
   `~/.config/stock-analyst/schwab.env`, then `chmod 600` it.
2. Run `stocklens schwab login` in your own terminal, and again every 7 days. No
   restart is needed. The dashboard shows the days left and warns 2 days before.
3. Run `stocklens schwab check` once: it tests the assumptions about Schwab's API.

`stocklens schwab status` shows the state; `stocklens schwab logout` turns Schwab off.
Without a login, Finnhub and Yahoo are used as before. Details:
`docs/data-sources.md`, `docs/v087-contract.md`.

## Tests

```bash
cd ~/stock-analyst && .venv/bin/python -m pytest        # offline suite (default)
.venv/bin/python -m pytest -m network                   # live-data smoke tests
scripts/run-gates.sh                                    # every release gate, in order
```

Tests marked `needs_node` run `app.js`/`sw.js` in node: they **fail** (never
skip) unless `STOCKLENS_NODE` points at a node binary or `node` is on PATH.
`scripts/run-gates.sh` sets `STOCKLENS_NODE` and Chromium's `LD_LIBRARY_PATH`
(override with `STOCKLENS_NODE` / `STOCKLENS_CHROMIUM_LIBS`), checks both
work before running anything (exit 2 if not), then runs the offline suite,
network suite, `verify --offline`, the integration smoke, live acceptance
(read-only ledger copy) and fixture acceptance + D4. Any skipped test fails
its gate. Exit 0 only when every gate passes.

Inside the Hermes `stocklens` sandbox the profile sets
`STOCKLENS_GATES_SANDBOX=1`: owner-environment checks (gate 5 on the owner's
ledger, and `owner_env` tests such as the installed-skill check) are listed
as `OWNER` instead of run, any other skip still fails, and the summary says
`PASS IN SANDBOX MODE — owner checks pending`. The owner runs the full gates
outside the sandbox. Sandbox mode refuses to run where the real `~/.hermes` is visible (inside the
sandbox it is an empty tmpfs holding only the `profiles` path).

Another data folder: set `STOCKLENS_DATA_DIR` (and optionally
`STOCKLENS_CHART_DIR`, `STOCKLENS_REPORT_DIR`, `STOCKLENS_CREDENTIALS`,
`STOCKLENS_DASHBOARD_CONFIG`) before starting; every data file follows it.

Release smoke (live data, isolated temp data/config, throwaway password, port 8731):

```bash
export SMOKE_DIR=$(mktemp -d)
.venv/bin/python scripts/smoke/launch.py &   # never touches data/, credentials or dashboard.json
.venv/bin/python scripts/smoke/smoke.py      # auth, company/ETF/compare, DCF, chart, portfolio edit/undo, import
kill %1
```

## Scheduled reports (Hermes cron)

See `docs/cron-reports.md`. Short version: a Hermes cron job runs
`report` and `alert check` on a schedule and delivers the markdown to you.

## Optional: Finnhub

Free key at https://finnhub.io → then either:

```bash
echo '{"finnhub_api_key": "YOUR_FINNHUB_API_KEY"}' > ~/.config/stock-analyst/credentials.json
chmod 600 ~/.config/stock-analyst/credentials.json
```

or `export STOCKLENS_FINNHUB_KEY=YOUR_FINNHUB_API_KEY`. Free-tier realtime is limited; the
skill labels every Finnhub payload with its source and timestamp.