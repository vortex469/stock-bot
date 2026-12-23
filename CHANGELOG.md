# Changelog

All notable changes to StockLens. Versions before 0.5.0 are recorded in
their contracts (`docs/v03-contract.md`, `docs/v04-contract.md`) and git tags.

## [Unreleased] — v0.8.7

### Added
- **Schwab as an optional market-data provider** (`docs/v087-contract.md`):
  quotes, 1m/5m/15m/30m charts and option chains. Market data only: five
  allowed requests, none for accounts, orders or trading. Without
  `schwab.env` nothing changes.
- `stocklens schwab login | status | logout | check`. The login is done by the
  owner in a terminal; logging in again needs no restart.
- Schwab status and days left on the Market page, and a warning on every page
  from 2 days before the login expires (`GET /api/schwab/status`).
- Fallback to today's sources (Finnhub, Yahoo) when Schwab cannot serve a
  request; the value says so. A quote, chart or options package always comes
  from one source.
- Every quote shows its own time and whether it is real-time or delayed; prices
  in the portfolio, dividends, report and alerts name their source.
- `30m` on the Chart page.

### Changed
- Charts show their source; intraday charts also say "regular hours".
- The Market page says when a Finnhub row shows Yahoo's volume. The monitor now
  stores Finnhub's previous close with a Finnhub price, not Yahoo's.
- IV history keeps one snapshot per source and day, and shows one source.

## [0.8.6] — 2026-12-21

### Fixed
- Sandbox-mode gates refused to run inside the Hermes sandbox itself: the
  sandbox hides `~/.hermes` behind an empty tmpfs (holding only the
  `profiles` path), so "the folder exists" wrongly read as "visible". The
  check now refuses only when anything besides `profiles` is in there.
  Verified both ways: refused on the host (exit 2); inside the sandbox,
  `PASS IN SANDBOX MODE` with gates 1b and 5 listed as owner checks.

## [0.8.5] — 2026-12-21

### Added
- **Sandbox mode for `scripts/run-gates.sh`** (`STOCKLENS_GATES_SANDBOX=1`,
  set by the Hermes `stocklens` build profile). Inside the bubblewrap sandbox
  the owner's ledger and `~/.hermes` are hidden, so gate 5 and the
  installed-skill check cannot run there: they are listed as `OWNER` checks,
  never reported as passed. Any other skipped test still fails gate 1. The
  mode refuses to run where `~/.hermes` is visible.
- `owner_env` test marker for checks of the owner's own environment.

### Changed
- The installed-skill check (`test_live_skill_matches_repo`) now **fails**
  when the skill is not installed, instead of skipping.

## [0.8.4] — 2026-12-21

### Added
- **Chart page: 1d and 5d periods for intraday timeframes**, with **VWAP on
  by default for period 1d** (one session). Leaving 1d turns VWAP off again
  only if it was turned on automatically; a click on the VWAP chip is the
  owner's choice and is kept.

### Fixed
- The Chart page offered periods the provider refuses for intraday bars
  (e.g. 1m × 1y). Periods now follow the timeframe: 1m 1d/5d; 5m, 15m
  1d/5d/1mo; 1h 1d … 1y; daily/weekly 1mo … 5y. Changing the timeframe keeps
  the period when allowed, else picks 1d (intraday) or 6mo.

### Tests
- `tests/test_chart_timeframes.py`: every offered timeframe × period renders;
  intraday lists start 1d, 5d and stay within `config.TIMEFRAMES` lookbacks;
  a 1d chart draws VWAP; the period/VWAP rules run in node; live: the
  provider serves 1d/5d intraday bars (network suite).

## [0.8.3] — 2026-12-21

Chart fixes, found in the dashboard log after the 0.8.2 restart.

### Fixed
- **Intraday charts (1m, 5m, 15m, 1h) failed with a server error.** The
  chart set the x-axis `rangebreaks` to `{}` for intraday bars, which plotly
  rejects; it is now an empty list (no weekend breaks, as intended). Present
  since 0.2.0.
- **Weekly (1wk) on the Chart and Analyze pages was refused (400).** The
  route allowed `"1w"`, a timeframe no data provider accepts; it now allows
  `"1wk"`, the key the pages send. `1w` is still refused.

### Tests
- `tests/test_chart_timeframes.py` reads the Chart and Analyze pages'
  timeframe and period lists from `web/static/app.js` and checks every
  timeframe × period renders (default and all panes), every Analyze
  timeframe is accepted, and every listed timeframe is one the data layer
  knows. 32 of its 44 tests fail on 0.8.2.

## [0.8.2] — 2026-12-21

Fixes from the v0.8.1 independent review (`docs/reviews/v0.8.1-review.md`),
which 0.8.1 shipped without: 2 MAJOR, 2 SIGNIFICANT and minor W5 fixed with
regression tests (`tests/test_v082_review.py`); W6–W8 logged there. No schema
change.

### Fixed
- **W1 (MAJOR)** `--replaces B`, where B itself replaced A, also restored A:
  shares and cost were counted twice (opening balance + history). A replace
  now removes B's rows only; A stays undone. `undo-import` of the new batch
  restores B (live again), and of B then A: one step back at a time.
- **W2 (MAJOR)** `undo-import` of a replacing batch restored a row of that
  batch the owner had already removed with a single undo (and tagged it as the
  old batch's). Only rows that were never the batch's own are restored now.
- **W3 (SIGNIFICANT)** `--replaces` checked the ledger after removing the old
  rows but before adding the new ones, so a valid replacement under a later
  manual SELL was refused, and a history needing several buys for that SELL
  could drop a buy as a row error. The ledger is now checked once, after the
  replacement; an invalid end state still writes nothing.
- **W4 (SIGNIFICANT)** A database path containing `#`, `?` or `%` broke the
  read-only SQLite URI: the dry run previewed an empty stray database (every
  row "add") and created a file at the truncated path. The URI is now built
  percent-encoded (`Path.as_uri()`).
- **W5 (minor, owner-requested)** A fully sold position built from
  fractional DRIP buys could keep a float residue (~1e-12 shares) and so
  still need a quote: an unquotable sold ticker blanked the Portfolio market
  value and total P&L. One rule now: |shares| <= 1e-6 is closed for market
  value, holdings, share series, Intelligence dollar gain / TWR, and the
  dividends page's projection and quote list.

### Added
- `scripts/run-gates.sh`: sets `STOCKLENS_NODE` and Chromium's
  `LD_LIBRARY_PATH`, checks both work (exit 2 otherwise), and runs every
  release gate in order. Tests marked `needs_node` now fail, never skip,
  without a JS runtime; the runner fails a gate on any skipped test.

## [0.8.1] — 2026-12-20

Import fixes found while replacing the opening-balance import with the full
Schwab transaction history. Schema v3 (one added column; applied
automatically by the first non-preview open).

### Added
- **DRIP income mapping**: Schwab Transactions "Reinvest Dividend" is
  dividend income (cash from Amount, per-share from shares held that day).
  Its Reinvest Shares row stays the BUY, so the cash is counted once as
  income and once as cost basis. A Reinvest Dividend repeating another
  dividend row of the same symbol, date and cash is skipped.
- **Dividends paid after a sale**: a cash dividend paid when no shares are
  held, at most 31 days after a full sale, is recorded on the last day held
  (per-share from the most shares held that day; ex_date that day, pay date
  kept; note "paid after sale; entitled on ex-date"). Older ones stay an
  error, never guessed.
- **`portfolio import --replaces BATCH`** (`run_import(replaces=...)`): undo
  an earlier batch and import, in one SQLite transaction, as one batch. A
  single `undo-import` of the new batch removes its rows and restores the
  replaced rows with their original ids; the replaced batch is live again.
  Refused with nothing written for an unknown/undone batch or an import
  that adds nothing. Dry run previews both halves.
- **Schema v3**: `import_batches.replaces_batch` (`PRAGMA user_version = 3`),
  added by an idempotent `ALTER TABLE`; transactions and distributions are
  not altered.

### Fixed
- `portfolio import --dry-run` and the dashboard's import preview no longer
  apply pending schema migrations to the real database: with a migration
  pending they preview on a temporary migrated copy (the CLI says so in
  `note`).
- A closed position (0 shares) has market value 0 without a quote, so a
  sold ticker that no longer quotes no longer blanks the Portfolio page's
  market value and total P&L (matches Intelligence's dollar gain; found by
  live acceptance F4 once the ledger held full history).

### Known issues
- Dry-run applied pending schema migrations in builds before this fix
  (0.8.0 and the 0.8.1 work in progress): the owner's database reached v3
  during the 0.8.1 dry run, after a verified backup. Fixed in 0.8.1 as
  above: `--dry-run` now migrates only a temporary copy. Any other command
  (including `portfolio list`/`positions` and the dashboard) still migrates
  on open, by design.
- A Reinvest Dividend's per-share amount counts the same-day reinvested
  shares (the ledger's same-day rule), so it is slightly below the
  declared rate; the cash recorded is exact.

## [0.8.0] — 2026-12-20

Portfolio Intelligence: a descriptive, read-only view of the portfolio —
figures with as-of dates, sources and limitations; no trade suggestions.
Contract: `docs/v08-contract.md` (frozen 2026-12-20, amendments
A-2026-12-20-1, -2 and -3). Acceptance: `docs/reviews/v0.8-acceptance.md`;
independent review and its resolution: `docs/reviews/v0.8-review.md`;
screenshots: `docs/reviews/v0.8-screens/`.

### Added
- **Portfolio Intelligence** (`stocklens/portfolio_intel.py`, pure; I/O only
  in `portfolio_intel_data.py`), six sections:
  - *Allocation* — by holding, asset type, ETF category, sector (direct and
    look-through); look-through stock exposure via disclosed fund holdings,
    always marked as a lower bound.
  - *Concentration* — largest position, top 3, HHI, effective holdings,
    look-through HHI / largest stock / largest sector, factual flags against
    owner-set thresholds (`intel-config`).
  - *Income* — TTM recorded (ledger) vs TTM from market data, forward
    estimate with a range for variable payers, yield on cost, ex-date
    calendar (provider-stated dates only), return-of-capital status.
  - *Performance* — time-weighted return vs SPY, same-flows SPY comparison,
    dollar gain as on the Portfolio page, opening-balance limitation.
  - *Risk (current mix)* — volatility, beta vs SPY, max drawdown with
    recovery, worst month/quarter, correlation matrix.
  - *Quality* — value-weighted score by methodology, distress list.
- **Snapshot builder** with a per-holding fetch budget (one quote, one
  company package — cached 15 minutes — one history per symbol + SPY).
- **API** `GET /api/portfolio/intelligence` (+ threshold config GET/PUT),
  **CLI** `stocklens portfolio intel [--json]` and `intel-config`,
  `stocklens verify --offline` fixture check.
- **Dashboard** `#/intel` ("Intelligence"): every tile shows its as-of and
  source on hover/tap; missing values render "—" with a note, never 0;
  phone layout (single column, two tiles per row, collapsible correlation).
- **Hermes skill**: read-only intelligence section (no trades, no
  `intel-config --set`); repo copy `docs/hermes/SKILL.md` with
  `scripts/install-hermes-skill.sh [--check]`.
- `etf_extras.top_holdings[]` carries `symbol`; read-only portfolio helpers
  (`holdings_on`, `share_series`, `income_events`, `opening_balance_info`).
- Acceptance runners: `scripts/acceptance_v08_fixture.py` (§6.1, one line per
  criterion, `--d4` Playwright checks) and `scripts/acceptance_v08_live.py`
  (§6.2, backup-API read-only copy of the ledger; prints PASS/FAIL only;
  verifies the real file's SHA-256 and mtime are unchanged);
  `scripts/smoke/intel_smoke.py` and `intel_screens.py`.

### Changed
- *A-2026-12-20-1:* ETF-category percentages are shares of ETF value
  (labelled "% of ETF value"); every other allocation figure stays a share
  of portfolio value.
- *A-2026-12-20-2 (owner browser review):* funds held inside a fund (e.g.
  YieldMax ETFs inside YMAX) are listed as funds — "nested fund, not looked
  through" — in their own group, and never count as the largest look-through
  stock; the risk window names the holding whose history shortens it; yield
  on cost states its cost-basis coverage and the excluded holdings; TTM from
  market data says only ex-dates on/after the opening-balance date count;
  "Fund value beyond disclosed holdings: X% of portfolio"; 0% bar rows
  hidden, bar labels wrap (full text in a tooltip), Notes columns wrap.
- *A-2026-12-20-3:* no note or text line renders the word "None"; the
  overdue note reads "no distribution in market data for more than 1.5
  payment intervals (possible data lag or pause)"; a range whose low equals
  its high shows one value; an empty range shows a single "—".

### Fixed
- Review V1–V3: stock splits on the provider's split-adjusted basis;
  same-flows when a sale exceeds the replayed SPY position; an opening
  balance after `as_of` is ignored (P5).
- A performance window with fewer than 2 SPY trading days keeps
  `dollar_gain` and no longer reports a false "benchmark unavailable"; a
  window cut on day one reports its real end.
- Review K6: `--start` default wording; package cache ages listed for held
  symbols only.
- **SEC share-count history older than the split history (v0.5 bug, fixed
  in v0.8).** Splits come from the 10-year monthly price bars, but SEC's
  share series reaches further back. A point filed before that window could
  miss a split (AAPL 2013 was adjusted for the 2020 4:1 split but not the
  2014 7:1), and a partially restated step showed as +584% dilution. Share
  points filed before the split history's first date are now dropped with
  a note; no extra provider call.

### Known issues
- Phone: in the Income panel's return-of-capital table the Note column
  wraps but is still wider than the screen; the table scrolls sideways
  to read it.

## [0.5.0] — 2026-12-20

Fundamental research, portfolio editing and import, and a phone-ready
dashboard. Contract: `docs/v05-contract.md` (frozen, with dated
amendments through 2026-12-20). Independent review and its resolution:
`docs/reviews/v0.5-review.md`; release screenshots: `docs/reviews/v0.5-screens/`.

### Added
- **Company research package** (`stocklens company SYMBOL`,
  `GET /api/company/{symbol}`, `#/company/{symbol}`): 20 keys — statements
  (annual / quarterly / TTM + growth), financial health, valuation multiples,
  DCF with bull/neutral/bear scenarios, historical multiples (SEC point-in-time),
  SEC intelligence (filings, Form 4 insiders, institutional holders,
  offerings/dilution, risk-factor diff, 8-K guidance scan), earnings, dividends,
  and a deterministic 0–100 score. ETFs get a fund score and yield headline;
  company-only sections are `null` and listed in `not_applicable`.
- **DCF calculator** (`GET /api/company/{symbol}/dcf`): user assumptions,
  422 on invalid input; scenarios centre on the user's case.
- **Compare** 2–4 symbols (`stocklens company compare`, `/api/compare`,
  `#/compare`), the same figures as each company page.
- **Portfolio edit / delete / undo**, every change audited
  (`transaction_audit`, schema v2) — CLI, API and dashboard.
- **Imports**: StockLens CSV, Schwab Positions and Schwab Transactions
  exports; preview → confirm (digest-checked) → undo as one batch. Account
  names/numbers are never stored.
- **Mobile**: layout for phones (portrait and landscape), declared dark
  mode, 4 + More bottom bar, installable PWA shell (network-first service
  worker; `/api` never cached), touch-safe chart (static until "Pan / zoom").
- **Release smoke** `scripts/smoke/` (isolated server, live checks,
  screenshots); package-level provider budget tests (`tests/test_budget.py`).

### Changed
- Provider calls are shared across modules per package (`stocklens/provider.py`):
  an equity package makes 16 Yahoo calls (was 54), each accessor once, and
  fetches each SEC URL once.
- SEC request limit (contract §1.1, amended 2026-12-20): ≤ 16 SEC requests
  per company page, ≤ 5 requests/second, cached, User-Agent set (was "≤ 8",
  below its own itemised list). Measured: 14 per equity package.
- Chart: no empty pane, lower panes ~20% each, support/resistance zones,
  legend below the plot.
- Historical prices for multiples and total return are split-adjusted only,
  not dividend-adjusted.
- Payout ratio uses dividends with ex-dates in the same 12 months as the EPS
  (contract clarified 2026-12-20).
- `variable_distributions` is `null` when it cannot be determined (contract
  amended 2026-12-20); such an ETF is no longer scored as "stable".
- A dividend's recorded cash is the income fact: editing earlier trades no
  longer changes (or double-counts) dividends received; moving a dividend's
  date keeps its cash.

### Fixed
- Review findings R1–R12 (see `docs/reviews/v0.5-review.md`), among them:
  dividend double count after edits; identical same-day fills and same-day
  Qualified + Non-Qualified dividends dropped on import; backdated SELL
  accepted; negative fees / non-positive dividends accepted by CSV import;
  TTM across a missing quarter; option grants and 4/A amendments in net
  insider shares; DCF calculator scenarios ignoring user inputs.
- Many v0.5 correctness fixes before review: forward P/E from next-FY EPS,
  no DCF on non-positive FCF, coverage in dollars, interest coverage on one
  period, growth "n/m" for negative/zero bases, P/B from own equity,
  placeholder-zero net income → `null`, one net-debt source, stale-CIK
  fallback, backtest next-open fills.
- A long XBRL source note made equity company pages 480px wide on phones.
- ETF `statements` is `null` (was a dict of `null`s).
- **A redirected data folder was ignored by most data files.** `config`
  fixed `PORTFOLIO_DB`, `ALERTS_DB`, `MONITOR_CONFIG_FILE` (and
  `sec.TICKER_CACHE`) at import, so redirecting `DATA_DIR` alone left them on
  the real files; the release smoke run wrote test rows into the real
  `data/portfolio.db` (removed 2026-12-20 with owner approval after a
  verified backup). They now follow `DATA_DIR` at call time (an explicit
  override still wins), and `STOCKLENS_DATA_DIR` / `STOCKLENS_CHART_DIR` /
  `STOCKLENS_REPORT_DIR` select the folders before start-up.
  `tests/test_data_dir.py` fails if the app opens a real data file while a
  temp data folder is set.

### Known issues
- Package `generated_at_utc` is a date, not a UTC timestamp (review minor 2).
- Stale docstrings: `company.py` (compare `dividend_yield`), `valuation.dcf`
  (net-debt source order) (minor 3).
- Financial-health ratios take each balance item's latest non-null value
  separately, so they can mix periods (minor 4).
- YoY growth needs an exact same-day prior period; drifting 52/53-week year
  ends give `null` instead of a value (minor 5).
- The provider rate limiter also counts local portfolio routes, so heavy
  browsing can 429 an undo (minor 6).
- Risk-factor diff may pick a 10-K/A without Item 1A as "latest" (minor 7,
  not reproduced).
- SKILL.md lives in the Hermes profile, outside this repo, so it is not
  versioned with the code (minor 8).
