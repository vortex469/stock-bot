---
name: stock-analyst
description: "Use for stock analysis, portfolio tracking, charts, alerts."
version: 0.8.6
author: Hermes Agent (recipe profile)
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [stocks, finance, portfolio, technical-analysis, options, charts, alerts, backtesting]
---

# Stock Analyst

Local deterministic engine at `~/stock-analyst` (package `stocklens`, isolated Python 3.12 venv). Hermes drives it conversationally on the local inference backend — no cloud LLM needed for the math, no brokerage integration, no trading, ever.

## Always-on rules

- Entry point: `~/stock-analyst/.venv/bin/python -m stocklens <command>` (wrapper `~/stock-analyst/bin/stocklens`). All commands print JSON or markdown to stdout; errors go to stderr with exit codes (`alert check` exits 3 when alerts fired — cron-friendly).
- **Read-only.** No order execution exists anywhere in the codebase. If the user asks to place a trade, decline and offer analysis instead.
- **Never fabricate market data.** Unavailable fields come back as `None`/`n/a` with source+timestamp labels; relay those labels to the user, never fill gaps from memory or plausible guesses.
- Every payload carries `source` (yahoo/finnhub/sec/computed) and `fetched_at_utc`. Keep source and staleness visible in user-facing answers; Yahoo intraday data can be delayed up to 15 min — say so.
- Backtests and technical summaries describe past/current state only. Never present them as price predictions or targets.
- Finnhub is optional. Without a key its sections are skipped — report "Finnhub: no API key configured" rather than failing or substituting data.
- If any command misbehaves, run `stocklens verify` (or `verify --offline`) first and report the failing check.

## Command map

| Task | Command |
|---|---|
| Latest quote | `stocklens quote SYMBOL` |
| Full technical analysis (JSON: indicators, patterns, S/R, divergences) | `stocklens analyze SYMBOL [--timeframe 1d\|1h\|15m\|5m\|1m\|1wk] [--period P]` |
| Technical analysis package (v0.3: 0–100 score + components, multi-TF agreement, strength levels, breakout timeline, volume profile/RVOL, VWAP/Fib, relative strength vs SPY/QQQ/sector, regime, divergences, scenarios, optional historical validation) | `stocklens ta SYMBOL [--timeframes 1d,1wk] [--lookback N] [--no-benchmarks] [--validate] [--json]` — every block carries a classification label (measured/interpreted/hypothetical); dashboard view `#/ta/{symbol}` |
| Options intelligence (v0.4: chain + expiry selection, call/put volume+OI+spreads, Greeks/IV, PCR, expected move, max pain, liquidity score, unusual activity, IV skew/term structure, probabilities, expiration calendar, payoff visualizer — analysis only, never execution) | `stocklens options SYMBOL [--expiry YYYY-MM-DD] [--no-payoffs] [--json]`; `stocklens options payoff SYMBOL --strategy NAME [--expiry E]`; `stocklens options calendar SYMBOL` — dashboard view `#/options/{symbol}` |
| Interactive candlestick chart → HTML | `stocklens chart SYMBOL [--timeframe TF] [--overlays csv] [--panes csv]` |
| News / earnings / financials | `stocklens news SYMBOL`, `earnings SYMBOL`, `financials SYMBOL [--quarterly]` |
| SEC filings / official financial facts | `stocklens filings SYMBOL [--form 10-Q]`, `facts SYMBOL` |
| Company research (v0.5: 20-key package — score rubric, statements, health, valuation + DCF/scenarios, historical multiples, SEC intelligence, earnings, dividends; for ETFs `statements`, `health`, `dcf`, `historical`, `sec`, `earnings` are null and listed in `not_applicable` — say "not applicable to a fund", never "unavailable") | `stocklens company SYMBOL [--sections csv] [--dcf-growth X --dcf-discount X --dcf-terminal X --dcf-years N] [--json]`; `stocklens company compare S1 S2 [S3] [S4] [--json]` — dashboard views `#/company/{symbol}`, `#/compare?symbols=A,B` |
| Portfolio (fractional shares) | `stocklens portfolio add --symbol S --tx-type BUY --quantity Q --price P --date D`; `portfolio dividend --symbol S --date D --per-share A [--dist-type dividend\|return_of_capital] [--source ...]`; `portfolio positions [--prices S1,S2]`; `portfolio list`; `portfolio dividends --symbol S` |
| Portfolio intelligence (v0.8, read-only: allocation + ETF look-through, concentration, income, performance vs SPY, risk, quality — descriptive figures with as-of, sources and limitations) | `stocklens portfolio intel [--sections allocation,concentration,income,performance,risk,quality] [--lookback 1y\|3y\|5y] [--start YYYY-MM-DD] [--json]`; thresholds view only: `stocklens portfolio intel-config` (never with `--set`) — dashboard view `#/intel` |
| Screening | `stocklens screen --symbols S1,S2 --rule rsi_below:35 --rule relvol_above:1.5 --rule above_sma50:true` (rules are `key:value`; boolean rules need `:true`: rsi_above/below, price_above/below, change_pct_above/below, relvol_above/below, above_sma50, below_sma50, golden_cross, death_cross) |
| Backtest (historical sim, not a prediction) | `stocklens backtest SYMBOL [--strategy sma_cross\|rsi_reversion] [--fast 50 --slow 200] [--period 5y]` |
| Alerts | `stocklens alert add --symbol S --condition price_below --threshold 8 [--note ...]`; price/change_pct/rsi/volume conditions use `--threshold`; v0.3 conditions use spec form `KIND:SYM[:PARAM]` — `score_above:SYM:N`, `score_below:SYM:N`, `rvol_above:SYM:N`, `breakout_above:SYM`, `breakdown_below:SYM`, `vwap_above:SYM`, `vwap_below:SYM`, `regime:SYM:LABEL` (bullish/bearish/sideways/high_vol — pass `--symbol` too); v0.4 conditions use `pcr_above:SYM:N`, `pcr_below:SYM:N`, `atm_iv_above:SYM:N`, `atm_iv_below:SYM:N` (percent for IV), `uoa:SYM` (no threshold — ratio-based detection); then `alert list`, `alert check`, `alert history`, `alert remove --id N` |
| Market report (markdown, auto-includes portfolio) | `stocklens report [--symbols S1,S2] [--no-portfolio] [--news N]` |
| Schwab market data (optional) | `stocklens schwab status` (state, days left) — read-only. NEVER run `schwab login`, `schwab logout` or `schwab check`, never ask for the redirect address, key or token, and never open the `schwab` files in `~/.config/stock-analyst/`: they are the owner's. If the login expired, tell the user to run `stocklens schwab login` in their own terminal |
| Dashboard / monitor / CSV import | `stocklens dashboard serve\|status\|set-password`; `stocklens monitor` (market-hours watch); `stocklens portfolio import --file CSV [--opening-date D] [--replaces BATCH] [--dry-run]` (StockLens CSV `date,symbol,tx_type,quantity,price,amount,fees,note,dist_type`, DIVIDEND rows carry the per-share amount in `price`; or a Schwab Positions export (needs `--opening-date`) or Schwab Transactions export, auto-detected; you may run it ONLY with `--dry-run` and show the user what would be added/skipped; the real import is owner-only, see below) — details in `docs/dashboard.md` |
| Installation check | `stocklens verify [--offline]` |

## Workflows

### Analyze a stock conversationally
1. `stocklens analyze SYMBOL` for the technical picture; `quote` for the snapshot; `news` for context; `filings`/`facts` when the user asks about fundamentals or filings.
2. Synthesize in plain language: trend, RSI/MACD state, support/resistance, recent patterns, news. State the as-of timestamp of the last bar and the data source. Mark anything `n/a` as unavailable.

### Technical analysis (v0.3)
1. `stocklens ta SYMBOL` for the full package (or `--json` for machine use). The human summary prints score, classification, regime and active breakouts; drill into blocks with `--json`.
2. Relay classification labels faithfully: `measured` = computed from data, `interpreted` = model judgment, `hypothetical` = scenario framing (never a prediction). Scores are 0–100 composites, not price targets.
3. `--validate` adds historical forward-return statistics (small sample — say so). `--no-benchmarks` skips SPY/QQQ/sector fetches when only the symbol matters.
4. Dashboard: `#/ta/{symbol}` renders every panel with its classification badge; missing blocks show the engine's own reason, not blanks.

### Options intelligence (v0.4)
1. `stocklens options SYMBOL` for the full package (or `--json`); `--expiry YYYY-MM-DD` selects the expiration (default: nearest with data); `--no-payoffs` skips payoff computation. `options payoff SYMBOL --strategy NAME` builds one standard strategy payoff (long_call/long_put/covered_call/bull_call_spread/bear_put_spread/long_straddle/long_strangle/iron_condor — check `options_package.payoffs[].note` when a payoff is unavailable). `options calendar SYMBOL` lists expirations with DTE + cadence.
2. **Never fabricate options data.** Yahoo exposes no Greeks, no IV history and no trade prints: Greeks are Black-Scholes `calculated` from provider IV (`None` when IV is invalid); IV history comes only from local snapshots (`data/iv_snapshots/`, `historical`); open interest is end-of-previous-day (stale intraday); unusual activity is strictly volume/OI-ratio based, never claims about actual trades. Missing blocks arrive as `None` + a note in `errors[]`/`notes[]` — relay the reason, never a guessed number.
3. Data classes are labeled per block: `delayed` (yahoo quotes/chain, ≤15 min), `calculated` (Greeks, probabilities, expected move, max pain, skew, liquidity, payoffs — inputs named), `historical` (local IV snapshots). State the class when quoting numbers to the user.
4. Payoffs are analysis only — no execution exists, ever. Present max profit/loss as per-share×qty units.
5. Dashboard: `#/options/{symbol}` renders all 14 panels with data-class badges; expiry chips, chain sort, payoff dropdown (inline SVG, no Plotly).

### Company research (v0.5)
1. `stocklens company SYMBOL` returns the full 20-key package (or `--json`); `--sections score,valuation,dcf` limits provider calls. `company compare S1 S2 ...` (2–4 symbols) returns core metrics side by side.
2. Sections: `statements`, `health`, `valuation`, `dcf`, `historical`, `sec`, `earnings`, `dividends`, `score`, `research`, `sec-deep`. Each carries `source`/`as_of`/`errors`/`notes` — relay per-section degradation honestly; missing ≠ zero.
3. **ETFs/funds: company-only sections are not applicable** (contract §1.1, amended 2026-12-19): `statements`, `health`, `dcf` (and `scenarios`), `historical`, `sec`, `earnings` are null, listed in `not_applicable`, with one "not applicable to ETFs" note each — not errors. Valuation keeps spot + holdings-based P/E; dividends, distributions and total-return proxy still populate. Never zero-fill or synthesize ETF fundamentals.
4. DCF assumptions (`--dcf-growth`, `--dcf-discount`, `--dcf-terminal`, `--dcf-years`) are user-supplied what-ifs — label output as a scenario, not a valuation opinion; the guard rejects discount ≤ growth (422).
5. Scores are deterministic 0–100 rubric composites with named inputs per component — not price targets. Weights renormalize over available components; `missing[]` lists what was skipped.
6. Dashboard: `#/company/{symbol}` (score/statements/health/valuation/DCF/SEC/earnings/dividends cards, interactive DCF recompute) and `#/compare?symbols=A,B,C,D`.

### Show a chart
`stocklens chart SYMBOL --timeframe TF` writes self-contained HTML to `~/stock-analyst/charts/`. Open it for the user with `desktop_preview(action="open", url=<abs path>)` or deliver via `MEDIA:<path>`.

### Portfolio questions
`stocklens portfolio positions --prices <symbols>` values holdings with live quotes. Totals separate ordinary dividends from return-of-capital. Splits: `portfolio add --tx-type SPLIT --quantity <ratio>`. Never mark a distribution's type unless the source classifies it — store `unknown`.

**Owner-only — do not run:** `stocklens portfolio edit`, `portfolio delete`, `portfolio undo`, `portfolio import` without `--dry-run`, `portfolio undo-import` (and the dashboard's Edit/Delete/Undo). You may list (`portfolio list`, newest first with ids), add, record dividends and preview an import (`portfolio import --file F [--opening-date D] --dry-run`); the user imports via the dashboard's Preview → Confirm or the CLI themselves; if a transaction looks wrong, tell the user its id and what to change instead of changing it.

### Portfolio intelligence (v0.8) — read-only
1. `stocklens portfolio intel` prints the sectioned report; `--json` gives the full payload. `--sections` limits fetches, `--lookback` sets the risk window (default 3y), `--start` sets the performance start (default: the first ledger transaction date, which is the opening-balance date when the ledger starts with an import; an earlier `--start` is clamped to it).
2. Explain the figures with their `as_of`, `sources` and quote time. Always relay the `limitations` list first (performance starts at the opening-balance date and cost basis comes from the broker export; partial prices; look-through exposures are lower bounds because funds disclose only their top holdings).
3. `None` / "—" means unavailable: relay its note, never estimate a value. Partial sums carry `coverage_pct` — call them partial.
4. Flags are facts (a metric above a configured threshold). Relay them as facts. Never turn a figure or flag into a trade idea, a portfolio-weight goal or a suggestion to change positions; if asked what to do, say the report is descriptive and offer more figures (another lookback, section or start date).
5. Context to keep: risk uses today's weights applied to past returns (current mix), not the account's realized history; forward income is an estimate from the distribution pattern, with a range for variable payers; the return-of-capital split comes only from ledger records (option-income funds carry the "ROC unknown" note).
6. **Owner-only — do not run:** `stocklens portfolio intel-config --set …` and `PUT /api/portfolio/intelligence/config` (threshold changes). Viewing thresholds (`intel-config` without `--set`, `GET …/config`) is fine.

### Alerts and scheduled reports

- Live cron jobs on this machine: **Daily market report** `d0d75e6afc07` (weekdays 09:30 America/New_York, symbols LUNR,SCHD,YMAX,VTI → inbox) and **Alert sweep** `7b0a53e9abd2` (paused until the first alert exists; resume via cronjob_manage). Manage with `cronjob_manage` — list before update/remove, never guess IDs.
- Add alerts via the CLI; `alert check` dedupes with a 12h cooldown and logs every trigger to `alert_events`. Spec-form conditions (`KIND:SYM[:PARAM]`) exist only for v3/v4 kinds — v2 kinds take the bare `--condition`/`--threshold` form, and a colon spec naming a v2 kind raises "Unknown condition". Thresholds must be finite numbers (nan/inf rejected at add time); `uoa:SYM` takes no threshold.
- Scheduled reports = Hermes cron jobs running `report` and `alert check`; full job definitions in `~/stock-analyst/docs/cron-reports.md`. Use the cronjob tool; deliver the markdown to the user's destination. A failed run: report the error once, don't retry-loop.

### Screening ideas
Screen over a watchlist file or symbol list; each result carries per-symbol `as_of` and errors are reported, not dropped.

## Dashboard (v0.5)

- Run: `.venv/bin/python -m stocklens dashboard serve` → http://127.0.0.1:8730 (loopback; auth on every `/api/*`). `dashboard set-password --password-stdin` to (re)set the password; hash+salt in `~/.config/stock-analyst/dashboard.json` (0600), plaintext never stored/passed via argv. Full guide: `~/stock-analyst/docs/dashboard.md`.
- Stack: FastAPI shell (`stocklens/web/app.py`) over the same engine modules — no duplicated math, no cloud LLM. SPA in `web/static/` (vanilla JS, vendored Plotly, no CDN). Strata key resolved at request time via `dashboard.json → strata.api_key_file`.
- Security config: `STOCKLENS_DASHBOARD_COOKIE_SECURE=1` adds the cookie `Secure` flag (set it behind TLS); `STOCKLENS_TRUSTED_PROXIES` (comma-separated IPs) — `X-Forwarded-For` is honored only from those peers and ignored by default, so the login-throttle key can't be spoofed. Every response carries CSP/`nosniff`/referrer-policy headers; symbol params are strictly validated (1–12 chars → 400 otherwise, never silently rewritten); AI-analyst upstream errors are logged server-side and returned as a generic 503, never echoed.
- Frontend gotchas: assets must be served at `/static/` (mount `/static` BEFORE the `/` catch-all); financial statements are `{period: {field: value}}` (yfinance shape — `_transpose_frame` detects it); options payload includes `assumptions`; `/api/quote/{sym}` returns `{yahoo, finnhub, errors}` for the Quick Quote panel.
- v0.3 API: `GET /api/ta/{symbol}?timeframes=...&lookback=N&benchmarks=bool&validate=bool` (timeframes validated against `config.TIMEFRAMES`, lookback 2–2000). Payload blocks may be `None` with the reason in `errors[]` — render the reason, never a fabricated value.
- v0.4 API: `GET /api/options/{symbol}?expiry=YYYY-MM-DD&payoffs=bool` (full options package; up to 4 chain fetches when term structure is requested — not a cheap path) and `GET /api/options/{symbol}/payoff?strategy=NAME&expiry=E` (400 unknown strategy, 422 unavailable payoff, 502 upstream failure). Both require the session cookie.
- v0.5 API: `GET /api/company/{symbol}?sections=...&dcf_growth=...&dcf_discount=...&dcf_terminal=...&dcf_years=...` (full package; degraded sections still 200 with per-section errors/notes), `GET /api/company/{symbol}/dcf` (422 on invalid assumptions), `GET /api/compare?symbols=A,B[,C,D]` (2–4 symbols, core sections only). All session-authenticated and provider-rate-limited; symbols validated against `^[A-Za-z0-9][A-Za-z0-9.\-]{0,11}$` before any provider call.
- v0.8 API: `GET /api/portfolio/intelligence?sections=...&lookback=1y|3y|5y&start=YYYY-MM-DD` (422 on bad params; a provider failure lands in that section's `errors` at HTTP 200; payload shows each package's `generated_at_utc` and `package_cache_age_seconds`, 15-min in-process cache) and `GET /api/portfolio/intelligence/config` (`PUT` is owner-only, see Portfolio intelligence). All session-authenticated.
- Mobile testing: navigate the real page top-level with CDP `Emulation.setDeviceMetricsOverride` (390×844, deviceScaleFactor=2, mobile=True), then measure `document.documentElement.scrollWidth` vs `clientWidth` — zero horizontal overflow = pass. Never iframe-embed the app: CSP `frame-ancestors` blocks framing by design (a clickjacking control) — use top-level nav, never relax the CSP. Inject the session cookie via `Network.setExtraHTTPHeaders`, reading the token from a scratch file — never paste it from `read_file` output (the `N|` line-number prefix corrupts the value and every authed fetch 401s). Disable the HTTP cache before reloading or stale CSS misleads. Grid pitfall: bare `1fr` tracks floor at the item's min-content and blow out the viewport — use `minmax(0, 1fr)` + `.grid > * { min-width: 0 }`; long sentences must not go into `white-space: nowrap` badges.
- Strata vision: the local engine is text-only — `vision_analyze` fails with 400; verify UI via DOM/computed-style metrics, not screenshots.

## Engine development (modifying ~/stock-analyst)

- Tests: `cd ~/stock-analyst && .venv/bin/python -m pytest` (offline by default; live smoke tests need `-m network`). Keep the offline suite green before touching anything.
- **Acceptance tests are written from the frozen contract spec, not from memory of the implementation.** When a contract test fails, classify every failure before touching code: (a) wrong fixture guess — read the helper's implementation for exact value types, container orientation and empty-case return (`None` vs `{}`, `Timestamp`/`date` keys vs `str`); (b) real contract violation — fix the code; the contract outranks the implementation (e.g. a guard condition must return the contract's error payload, never raise); (c) over-strict expectation — fix the test. Amend the contract file only before implementation lands.
- Tests for modules that have not landed yet must not break pytest collection for other work: keep them in `scratch/` with a module-level `pytest.skip(..., allow_module_level=True)` import guard until every dependency exists, then promote to `tests/` and strip the guard.
- Capture test/probe output to a file and read it back (`.venv/bin/python -m pytest tests/ -q > scratch/out_x.txt 2>&1; echo "EXIT=$?"`): piping through `tail`/`head` masks the real exit code, and long output truncates.
- Env is pandas 3.x / numpy 2.x: no `df.append`, copy-on-write default — use `pd.concat` and avoid chained assignment.
- FastAPI handlers doing blocking I/O (yfinance, urllib to Strata) must be plain `def` — FastAPI runs them in its threadpool; `async def` blocks the event loop for the full upstream timeout and freezes every concurrent request. Only middleware `dispatch` and UploadFile routes stay `async`.
- **Fake credentials in tests/fixtures must be assembled at runtime** (e.g. `fake = "abc" + "123"`; `tests/test_web.py` has a `_pw()` helper that builds the test password from `chr` codes — reuse it for new login tests), never written as literals: Hermes' secret redactor mangles credential-shaped literals in written files, and **selectively** — the same literal can land intact in an old line while a freshly patched line becomes `***`, producing false 401s/KeyErrors that look like app bugs. Displayed content may also differ from disk. When auth tests fail inexplicably, dump `[ord(c) for c in ...]` for every password literal on disk before debugging app code; verify files with `ast.parse`/`py_compile` + ordinals, never by eye. Corruption can ride along in a commit — when a credential-shaped literal misbehaves, check `git show HEAD:<file>` as well as the working tree; the repair ships in the next release commit.
- Keep terminal probes file-based: never use `python -c`/`-e` or heredoc shell-python — unattended turns hard-block them, and a command chain containing one blocks the whole command. Write a `scratch/probe.py` and run it from the repo root as `PYTHONPATH=. .venv/bin/python scratch/probe.py` — `sys.path[0]` is the script's own directory (`scratch/`), so package imports fail without `PYTHONPATH`; use read_file/search_files for inspection.
- Helpers that record failures in module-level state (`LAST_ERROR`) must declare **every** global they assign in one `global` statement. A missing name makes the assignment function-local: the helper returns `None` while `LAST_ERROR` stays null, silently swallowing the failure. Verify error paths with a probe that deliberately triggers failure, not just the happy path.
- Credentials live outside source: env `STOCKLENS_FINNHUB_KEY` or `~/.config/stock-analyst/credentials.json` (chmod 600). SEC User-Agent configurable via `STOCKLENS_SEC_UA`.
- After any change: `stocklens verify --offline` + full pytest, then a live `quote` smoke test.

### Release procedure (per frozen contract)

1. **Probe before freezing.** Run read-only grounding probes against every provider endpoint the contract depends on (statement frames per instrument class, `funds_data` internals, EDGAR submissions/FTS, the exact helper surface agents will call) and against the verification symbols. Probe results change contract facts — e.g. EDGAR FTS's `ciks=` param returns 0 hits and hits carry no snippet field; assuming otherwise bakes wrong shapes into the contract. When a probe contradicts the draft, amend the contract file in place (hit shapes, call budgets, definitive helper list): agents implement the amended contract, never the draft.
2. Commit `docs/vNN-contract.md` (requirements, file-ownership table, acceptance criteria) before implementation starts; contract outranks implemented code.
3. **Commit parent-owned shared helpers before dispatching agents.** Freeze the shared surface (e.g. the `sec.py` helper block) as one committed unit first — concurrent agents inventing or editing the same shared surface is the main conflict source. Then delegate with strict per-file ownership (one agent per file; orchestrator/composer files — `ta.py`, `alerts.py`, the composer module, `web/app.py`, `cli.py`, `__init__.py` — stay with the parent). Bake grounding facts, policy constraints and gate requirements into each agent's dispatch context.
4. While agents run, the parent writes integration glue (composer module, routes, CLI) against the frozen contract's shapes — never against agents' WIP — and prepares the integration smoke script (`scratch/smoke_vNN_routes.py`) in advance. Keep the tree importable: don't wire routes/CLI to modules that don't exist yet. If a dispatch batch dies or returns empty, fall back to in-parent implementation — one module at a time, full offline suite green between modules.
5. Dispatch an **independent review subagent** with a review-only mandate ("do NOT fix anything"), contract as source of truth; its verdict gates the tag.
6. Triage findings: fix every MAJOR/MINOR with a regression test; record NITs in the commit message with rationale (defensive paths, wording, additive kwargs).
7. Re-run the full gate after fixes: offline suite + `-m network` + `verify --offline` + live smoke.
8. Bump `__version__` in `stocklens/__init__.py` only after review passes; commit excluding `scratch/`; annotated tag `vNN.N.N`; confirm with `git describe --tags`.
9. Long commit messages: write to a file and `git commit -F <file>` — avoids shell-quoting breakage and redactor interference.

## Data-source pitfalls

- yfinance lookback caps (enforced in `config.TIMEFRAMES`): 1m ≤ 7d, 2m–30m ≤ 60d, 1h ≤ 730d, daily+ ≤ 10y. Requesting more silently fails at the provider — the engine clamps and reports.
- Yahoo can rate-limit (HTTP 429) under bursts: surface the DataError, back off, don't hammer.
- **Yahoo returns no statement frames for ETFs** (income_stmt/balance_sheet/cashflow empty or 404 "No fundamentals data found"); earnings dates and recommendations are empty too. ETF blocks must degrade to `None` + a note, never zero-fill. ETF inputs come from `funds_data` (top_holdings, sector_weightings, fund_overview); `fund_performance`/`fund_accounting`/`rating` are null in current yfinance, so NAV performance cannot be computed — state the limitation, never fabricate or silently approximate.
- **Dividend-yield scale trap:** `info["dividendYield"]` is a PERCENT (AAPL 0.33 = 0.33%) while `info["yield"]` is a FRACTION (often null). Declare the scale on every yield field and never mix the two — same bug class as the options percent/fraction trap.
- **Yahoo income statements often carry no EPS row** (common on large caps): payout ratios computed from statement frames come back `None`. Fall back to `info["trailingEps"]` as the denominator, label the mixed-period basis explicitly in a note, and keep the metric — never silently degrade to nothing.
- **`funds_data` sub-frames arrive column-outer** (`.to_dict()` yields period-keyed columns, not the row-outer `{row: {period: value}}` shape): every normalizer must be orientation-tolerant — a fixed-shape assumption crashes on the opposite orientation instead of degrading.
- **Options chains (v0.4):** Yahoo provides IV/OI/volume but no Greeks (engine computes Black-Scholes from provider IV), no IV history (local snapshot log only), and OI that is stale intraday. Outside market hours the chain can come back with **zero bid/ask on every contract and degraded IV** (observed repeatedly after close): expected move, straddle-based metrics and tight-spread liquidity components then degrade to `None`/excluded with notes — that is the provider, not a bug. Re-run during market hours before reporting "unavailable" to the user. Provider IV passing the 0.01–5.0 validity gate can still be off-hours garbage; treat tiny-but-valid IVs with suspicion.
- **Percent-named payload fields store fractions** (`pct_of_spot` = straddle/spot, not ×100): scale by 100 before display and pin the scaled string in a test — printing the raw fraction renders every percentage 100× too small.
- SEC EDGAR requires a declared User-Agent and asks ≤ 10 req/s (built-in 0.25s delay); ticker→CIK map caches weekly in `data/sec_ticker_cik.json`.
- SEC's edge **403s `Accept-Encoding: gzip, deflate`** (and generic Python UAs). `sec.py` sends only the declared UA + `Accept: application/json`; if SEC calls start failing, the `filings`/`facts` CLI error includes the underlying `sec.LAST_ERROR`.
- **EDGAR full-text search** (`efts.sec.gov/LATEST/search-index`) works, but the `ciks=` query param returns 0 hits — filter by CIK client-side; hits expose `ciks`/`form`/`file_date`/`adsh`/`items` and **no snippet field**, so results are links only, never quoted text. Large filers' top-level `forms` list is empty — paginate via `files` (as `sec.recent_filings` does). Primary documents fetch fine via `sec.get_text` (multi-MB 10-Ks OK); some non-document paths (e.g. robots.txt) 403 by policy — a path-specific block, not a bug.
- **ETF statement/earnings skip is contract-mandated (§1.1)**, not a degradation bug: SCHD/YMAX/VTI company payloads carry ~5 honest SEC-CIK errors each and `earnings: false` — expected behavior, verified across six instruments (LUNR/SCHD/YMAX/VTI/AAPL/MSFT).
- **Composer hermeticity (v0.5):** every Yahoo-backed loader in the company pipeline must accept the injected `fetch` seam — including *nested* calls (`filing_intelligence` internally calls `institutional_ownership`; both must thread `fetch=`). A missed seam surfaces as live Yahoo 404s during offline tests even though the top-level call passes `fetch`. Regression pin: `tests/test_company.py::test_institutional_fetch_seam_threaded`. Trap probes (`scratch/probe_leak3.py` pattern: subclass `yfinance.Ticker` and print stack) localize any future leak.
- `stocklens` writes only inside its own dir (`data/`, `charts/`, `reports/`) — safe to back up by copying `~/stock-analyst/data/`.

## References (in the engine repo)

- `~/stock-analyst/README.md` — layout, quick start, Finnhub setup
- `~/stock-analyst/docs/data-sources.md` — source labels, delay caveats, what is NOT provided
- `~/stock-analyst/docs/cron-reports.md` — ready-made cron job definitions for reports and alert sweeps
- `~/stock-analyst/docs/dashboard.md` — dashboard guide: auth, security headers, env vars, mobile notes, troubleshooting

## Verification

- [ ] `stocklens verify` passes (or `--offline` when no network expected)
- [ ] Offline pytest suite green after engine changes
- [ ] Dashboard changes: restart the server (kill the pid from `ss -ltnp | grep 8730`; relaunch with terminal `background=true` — foreground nohup wrappers are blocked), then run the curl battery: unauth `/api/health` → 401, CSP/nosniff/referrer headers present, login → 200 + `expires_utc`, malformed symbol → 400, one authed endpoint → 200
- [ ] User-facing answers include as-of timestamps and source labels; unavailable data marked, never filled in
- [ ] No trade execution ever offered or implied
