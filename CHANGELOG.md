# Changelog

All notable changes to StockLens. Versions before 0.5.0 are recorded in
their contracts (`docs/v03-contract.md`, `docs/v04-contract.md`) and git tags.

## [0.8.0] — unreleased

Portfolio Intelligence. Contract: `docs/v08-contract.md` (frozen, with dated
amendments). Acceptance: `docs/reviews/v0.8-acceptance.md`; independent
review and its resolution: `docs/reviews/v0.8-review.md`.

### Fixed
- **SEC share-count history older than the split history (v0.5 bug, fixed
  in v0.8).** Splits come from the 10-year monthly price bars, but SEC's
  share series reaches further back. A point filed before that window could
  miss a split (AAPL 2013 was adjusted for the 2020 4:1 split but not the
  2014 7:1), and a partially restated step showed as +584% dilution. Share
  points filed before the split history's first date are now dropped with
  a note; no extra provider call.

## [0.5.0] — unreleased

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
