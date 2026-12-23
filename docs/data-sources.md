# Data sources, timestamps and limitations

Every number produced by stocklens carries one of these provenance labels:

| Label | Source | Delay / caveats |
|---|---|---|
| `yahoo` | Yahoo Finance via yfinance | May be delayed up to 15 min for some exchanges; intraday history limited (1m ≤ 7d, 5m/15m ≤ 60d, 1h ≤ 730d). Auto-adjusted closes. Occasionally rate-limited (HTTP 429) — retries/failures are reported, never filled in. |
| `schwab` | Schwab Market Data API (optional, owner's login) | Quotes, 1m/5m/15m/30m bars (regular hours, 09:30–16:00 New York) and option chains. Real-time or delayed as Schwab marks it. The login lasts 7 days; without it the other sources are used and the value says so. 60 requests/min, short cache. Field names are unverified until the owner runs `stocklens schwab check` (`docs/v087-contract.md` §7.3). |
| `finnhub` | Finnhub REST API (optional key) | Free tier: realtime quotes limited to US stocks, ~60 calls/min; some endpoints (metrics, recommendations) are premium and may return empty — reported as unavailable. |
| `sec` | SEC EDGAR (data.sec.gov) | Official filings + XBRL company facts. Ticker→CIK cache refreshed weekly. 10 req/s politeness delay built in. |
| `computed` | Local pandas/numpy from fetched OHLCV | Deterministic; warmup bars are NaN. Indicator values are only as fresh as the underlying bars. |

## Explicitly NOT provided

- **No predictions or price targets.** `technical_summary` describes state
  (trend, overbought/oversold, MACD position). Backtests are historical
  simulations with stated assumptions (long-only, close fills, optional
  costs) — never forecasts.
- **No fabricated fundamentals.** If yfinance/SEC/Finnhub don't return a
  field, it is `None` and rendered `n/a`.
- **No trading.** The Schwab client can send five market-data and login
  requests (`stocklens/schwab.py`, `ENDPOINTS`). No account, order or trading
  address exists in this codebase, and a test proves it.

## Which source is used

- **Quotes:** Schwab when connected; otherwise Finnhub, then Yahoo (Market page,
  monitor) or Yahoo (all other views).
- **Charts:** 1m, 5m, 15m and 30m from Schwab when connected. 1h, daily, weekly and
  monthly charts, and **every calculation**, stay on Yahoo: its daily bars are
  adjusted for dividends.
- **Options:** Schwab when connected, for the whole package or not at all.
- **Fundamentals, earnings, dividends, news, SEC:** never Schwab.

## Dividend / return-of-capital tracking

- Distribution history: yfinance dividends + manually recorded
  `distributions` rows with `dist_type` in {dividend, return_of_capital,
  unknown}. When the source doesn't classify a distribution, it is stored as
  `unknown` rather than guessed.
- RoC tracking: sum of `return_of_capital` distributions per symbol is
  reported separately from ordinary dividends in portfolio totals.
- Dividend *forecasts*: yfinance `calendar`/analysis estimates when present;
  otherwise reported unavailable. Forward yield is computed only from
  recorded/known data and labeled as such.

## Fundamental research (v0.5)

The `company` package draws on two provider families; every section carries
`source`, `as_of` and per-section `errors`/`notes`:

- **Yahoo Finance via yfinance** — quote/reference data, key statistics,
  financial-data summary, earnings history/estimates, dividend history,
  institutional-holder summary. Delayed like all Yahoo data (≤ 15 min);
  missing fields stay `None`/`null`, never zero.
- **SEC EDGAR (official)** — filings list, XBRL company facts, insider
  transactions (Form 4), institutional ownership (13F aggregates where
  available), offerings, and 10-K/10-Q risk-factor diffs. Ticker→CIK cache
  refreshed weekly; 10 req/s politeness delay.

Instrument classification drives section availability: **equities** get the
full package; **ETFs/funds** skip statement- and earnings-derived sections
per contract §1.1 (they report dividends, distributions and total-return
proxies instead — the payload states the skip explicitly).

The composer is fully injectable for offline testing: passing a `fetch`
callable replaces every Yahoo-backed loader (including the nested
institutional-holder lookup inside filing intelligence), so unit tests never
touch the network. A regression test (`test_institutional_fetch_seam_threaded`)
pins this behaviour.

## Portfolio database

`data/portfolio.db` (SQLite). Transactions support fractional shares
(REAL quantities), fees, splits, dividends. Average-cost basis; realized
P&L on sells; totals include dividends and RoC separately. The database is
yours — back it up with a file copy.