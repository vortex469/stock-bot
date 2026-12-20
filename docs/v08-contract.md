# StockLens v0.8.0 — Portfolio Intelligence (FROZEN CONTRACT)

Status: **FROZEN 2026-12-20** (written 2026-12-19; frozen on owner approval
with the dated amendments below). Base: the `v0.5.0` tag. Work happens on
branch `v0.8-wip`.
After freezing, the contract outranks implemented code: every implementation
decision that contradicts this file is a bug unless the contract is amended
**before** the implementation lands (amendments are dated, as in v0.5).

---

## §0 Requirements (owner directive, verbatim scope)

Built on the existing portfolio (transactions, distributions, Schwab import)
and the v0.5 company/ETF packages:

1. **Allocation** — by holding, asset type, sector. ETF look-through using
   fund sector weights and top holdings (effective exposure per
   stock/sector, including overlap between ETFs and direct holdings).
2. **Concentration** — largest position %, top-3 %, HHI, single-stock
   look-through exposure; flags above configurable thresholds.
3. **Income** — trailing-12-month distributions, forward income estimate
   (last distribution × frequency; flag variable payers and show a range),
   yield on cost, income by holding, upcoming ex-date calendar where known.
   Show return of capital separately where the data allows; where it
   doesn't, say so (high-distribution option-income ETFs).
4. **Performance** — total return including distributions vs SPY over the
   same window; state clearly that opening-balance imports limit history.
5. **Risk** — volatility, beta vs SPY, max drawdown, correlation matrix of
   holdings, worst historical month/quarter of the current mix.
6. **Quality** — value-weighted average fundamental score; holdings with red
   distress flags listed.
7. **Dashboard** — Portfolio Intelligence page (desktop + 412 px phone
   layout), API routes, CLI commands, Hermes skill read-only section.

### Hard rules (release requirements — violation blocks the tag)

- **P1 Descriptive only.** No buy / sell / trim / add / rebalance / target
  weight / "should" language anywhere: payloads, notes, UI, CLI, skill.
  Flags state facts ("largest position 34% > 25% threshold"), never actions.
  Enforced by a banned-phrase test over every intelligence payload string,
  the Intelligence view source and the CLI text output (§6 P1).
  *Amended 2026-12-20 (owner, at freeze):* the scan covers **intelligence
  text only** — `portfolio_intel` payload strings, the `#/intel` view and
  the `portfolio intel` CLI output. Existing ledger vocabulary elsewhere
  (transaction types `BUY` / `SELL`, the ledger and import screens) is out
  of its scope and is not renamed.
- **P2 Missing is None, never 0.** Unavailable inputs → `None` for the field
  plus one `notes` entry naming the reason. A sum over holdings where any
  input is missing is `None` unless the field is explicitly a *partial* sum,
  in which case it carries `coverage_pct` (share of portfolio value
  included) and the label says partial.
- **P3 As-of and source on every figure.** Every section carries `as_of`
  (date the figure describes) and `sources` (per-field provider labels:
  `ledger`, `yahoo:quote`, `yahoo:history`, `yahoo:funds_data`,
  `company_package`, `calculated`). Prices carry their quote timestamp.
- **P4 Deterministic.** Pure functions of (ledger snapshot, prices,
  packages, price histories, config). No wall clock inside calculations;
  `generated_at_utc` and the default `as_of` are labels attached at the
  boundary. Same inputs ⇒ byte-identical JSON.
- **P5 No look-ahead.** Everything computed "as of" a date uses only ledger
  rows dated ≤ as_of and prices ≤ as_of (v0.5 §3.6 applies).
- **P6 Never touch real data in tests.** Tests use the fixture portfolio
  (§7) in `tmp_path`; the v0.5 isolation guard (`tests/conftest.py`) stays
  on and must stay green. The live acceptance run (§6.2) works on a
  **read-only snapshot copy** of `data/portfolio.db` and prints only
  PASS/FAIL per criterion — never holdings, values or symbols.
- **P7 Read-only feature.** v0.8 adds no writes to the ledger. The only new
  persisted state is the threshold config file (§3.2), written only by the
  owner (API/CLI), never by Hermes.
- **P8 Security & budgets.** Session auth on every new route, strict symbol
  validation, CSP intact, documented provider request budget (§1.1).
- **P9 Preserve everything.** All existing offline + network tests green
  (base at branch time; 867 offline / 42 network at the time of writing).
- **P10 Independent review** after integration; all major and significant
  minor findings fixed with regression tests before the tag.
- **P11 Docs + skill** updated (`docs/`, `README.md`, Hermes `SKILL.md`
  read-only section).
- **P12 Tag `v0.8.0` only after every gate in §6.3 passes** and the owner
  says so.

---

## §1 Architecture

| Module | Responsibility |
|---|---|
| `stocklens/portfolio_intel.py` (new) | Pure reducers: allocation, look-through, concentration, income, performance, risk, quality. Input = a `Snapshot` (below); no I/O. |
| `stocklens/portfolio_intel_data.py` (new) | Builds the `Snapshot`: ledger replay as of a date, quotes, company packages (cached, §1.1), price histories (SPY included). All fetches injectable (`fetch=`), as in v0.5 §1.1. |
| `stocklens/portfolio.py` (amend) | Read-only helpers: `holdings_on(date)` (shares per symbol from the ledger replay at a date), `share_series(start, end)` (daily shares per symbol), `income_events(start, end)` (recorded distributions with dist_type and the DIVIDEND cash they produced), `opening_balance_info()` (§3.4). No schema change. |
| `stocklens/earnings_div.py` (amend, additive) | `etf_extras.top_holdings[]` gains `"symbol"` (funds_data index; currently dropped). Frozen-key tests updated. |
| `stocklens/sectors.py` (new) | Canonical sector vocabulary + mapping of fund keys (`financial_services`, `realestate`, …) and company sectors (`Financial Services`, `Real Estate`, …) to one set of 11 labels. Unknown → `"Unclassified"` + note. |
| `stocklens/web/app.py`, `stocklens/cli.py` | Routes and commands (§5). |
| `web/static/app.js`, `style.css` | `#/intel` view (§5.3). |

Implementation is by one owner (no parallel agents), one commit per section
in the order §3.1 → §3.7, each with its tests, then API/CLI, then dashboard,
then skill/docs.

### §1.1 Data access rules and budget

- **Positions** come from the ledger replay (`PortfolioDB`), never from the
  import file. Only symbols with shares > 0 at `as_of` are holdings.
- **Prices**: `data.get_quote` (same as `/api/portfolio`), with source and
  quote timestamp. A holding without a price makes value-weighted figures
  `None` (P2) unless the figure is a labelled partial with `coverage_pct`.
- **Packages**: `company.company_package(sym)` — the company page's exact
  call (same rule as compare, v0.5 amendment 2026-12-19), built in parallel
  (≤ 4 workers; SEC pacing shared). Packages are cached **in-process for 15
  minutes for the intelligence route only**; the payload shows each
  package's `generated_at_utc`. Budget per holding = v0.5 §1.1 package
  budget.
- **Histories**: per holding and for SPY, daily bars over the lookback:
  split-adjusted *unadjusted-for-dividends* closes for performance (cash
  distributions are added explicitly, the v0.5 total-return-proxy rule) and
  dividend-adjusted closes for risk (total-return series). ≤ 2 history calls
  per symbol.
- Target: a 10-holding portfolio builds cold in ≤ 90 s, warm (cache) ≤ 10 s
  (measured in gate 4; a miss is recorded, not silently ignored).

### §1.2 Payload / error model

Every section: `{"as_of", "sources": {...}, <data>, "coverage_pct"?,
"flags"?: [...], "errors": [...], "notes": [...]}`. The composer prefixes
section names into package-level `errors`/`notes` (v0.5 §1.2). A section
that cannot be computed returns its keys as `None` + note; it never fails
the whole payload.

---

## §2 Inputs: the Snapshot

```
Snapshot = {
  "as_of": ISO date,
  "holdings": [{"symbol", "shares", "cost_basis" (ledger total_cost),
                "avg_cost", "first_date", "price", "price_source",
                "price_time_utc", "market_value" (shares × price | None),
                "quote_type" ("equity"|"etf"|"unknown"), "package": {...}|None}],
  "ledger": {"transactions": [...≤ as_of], "distributions": [...≤ as_of]},
  "opening_balance": {"present": bool, "date": ISO|None, "batches": int},
  "histories": {symbol: {"close": {date: px}, "adj_close": {date: px},
                         "distributions": {ex_date: amount}, "source"}},
  "benchmark": "SPY", "config": {...thresholds §3.2...}
}
```

---

## §3 Section contracts (`portfolio_intel.py`)

### §3.1 Allocation

```
allocation(snapshot) ->
{"as_of", "total_value": float|None, "coverage_pct",
 "by_holding": [{"symbol", "market_value", "weight_pct", "quote_type",
                 "category" (ETF category | None)}],           # desc by weight
 "by_asset_type": {"equity": pct, "etf": pct, "unknown": pct},
 "by_etf_category": {category: pct},                          # ETFs only
 "by_sector_direct": {sector: pct},     # equities by profile.sector;
                                        # each ETF as one bucket "ETF: <cat>"
 "by_sector_lookthrough": {sector: pct, "Unclassified": pct},
 "lookthrough": {
    "stocks": [{"symbol", "name", "effective_value", "effective_pct",
                "direct_pct", "via": [{"etf", "pct_of_portfolio"}],
                "overlap": bool}],                            # desc by effective_pct
    "undisclosed_pct": float,   # ETF value beyond disclosed top holdings
    "funds_without_holdings": [symbol, ...],
    "lower_bound_note": str},
 "sources", "errors", "notes"}
```

Rules (frozen):
- weight_pct = market_value / total_value × 100. total_value is `None` if
  any holding lacks a price; then a partial allocation over priced holdings
  is shown with `coverage_pct` and a "partial" note (P2).
- **Look-through, per stock s:** direct value (if held) + Σ over ETFs e of
  `value_e × w_{e,s}` where w is the disclosed top-holding fraction matched
  **by symbol only** (after normalizing `BRK.B`/`BRK-B`; names are never
  matched). ETF value not covered by disclosed holdings goes to
  `undisclosed_pct`. Because providers disclose only the top ~10 holdings
  (SCHD: ~41% of the fund), every look-through stock exposure is a **lower
  bound**; the payload and UI say so.
- `overlap` = the stock is held directly and via ≥ 1 ETF, or via ≥ 2 ETFs.
- **Look-through sectors:** equities contribute their value to their
  canonical sector (§1 `sectors.py`); each ETF contributes
  `value_e × sector_weight` per sector; an ETF's unweighted remainder (weights
  summing < 1, or no weights, e.g. bond / option-income funds) goes to
  `Unclassified`. Weights summing > 1.005 are rescaled to 1 + note.
- Asset-class look-through (stock/bond/cash inside funds) is out of scope
  (§8).
- *Amended 2026-12-20 (owner, A-2026-12-20-1):* `by_etf_category`
  percentages are shares of **priced ETF value** (Σ ETF market value), not
  of portfolio value, so they sum to 100% when all ETFs are priced (§6.1 A1).
  Wherever shown, the field is labelled "% of ETF value" (text report,
  source label). Every other §3.1 percentage stays a share of portfolio
  value.
- *Amended 2026-12-20 (owner browser review, A-2026-12-20-2, item 1):*
  every `lookthrough.stocks` entry carries `"kind": "stock" | "fund"`. A
  disclosed holding is a **fund** when it is a held ETF or its provider name
  says ETF / ETN / Fund (no extra fetch; §1.1 budget unchanged). Funds are
  listed with `"note": "nested fund, not looked through"`, shown in their own
  group (never mixed in as stocks), and do not count for
  `max_single_stock_lookthrough`. The undisclosed remainder is labelled
  "Fund value beyond disclosed holdings: X% of portfolio".

### §3.2 Concentration

```
concentration(snapshot, allocation) ->
{"as_of", "largest": {"symbol", "weight_pct"}, "top3_pct",
 "hhi": float (0–1), "hhi_points": int (0–10,000),
 "effective_holdings": 1/hhi,
 "lookthrough_hhi": float|None,                 # on look-through stock exposures
 "max_single_stock_lookthrough": {"symbol", "effective_pct", "lower_bound": true},
 "max_sector_lookthrough": {"sector", "pct"},
 "flags": [{"metric", "value", "threshold", "text"}],
 "thresholds": {...}, "sources", "errors", "notes"}
```

- HHI = Σ wᵢ² over holding weights (fractions). `lookthrough_hhi` uses
  look-through stock exposures plus each fund's undisclosed remainder as one
  bucket per fund (so it is not overstated by the lower bound).
- **Thresholds (configurable, defaults):** `largest_position_pct` 20,
  `top3_pct` 50, `hhi` 0.18 (1,800 points), `single_stock_lookthrough_pct`
  10, `sector_lookthrough_pct` 35. Stored in
  `data/portfolio_intel.json`; validated (0 < pct ≤ 100, 0 < hhi ≤ 1);
  invalid file → defaults + note. A flag fires when value > threshold.
- Flag text is factual: `"Largest position 34.1% is above the 20% threshold"`.
- *Amended 2026-12-20 (owner, at freeze) — small portfolios:* with N
  holdings the HHI is at least 1/N and the largest weight at least 100/N %,
  so few holdings exceed the thresholds by arithmetic alone. When
  1/N > the `hhi` threshold (defaults: N ≤ 5), `notes` carries one factual
  entry: *"Small portfolio (N holdings): with this few positions the
  concentration thresholds are exceeded by construction (minimum HHI 1/N)."*
  Flags still fire as computed; the note neither suppresses nor softens
  them (P1 wording). Fixture test: 3 equal holdings → note present, HHI
  flag present; 8 holdings → no note.

### §3.3 Income

```
income(snapshot) ->
{"as_of",
 "ttm_recorded": {"total", "ordinary", "return_of_capital", "unknown",
                  "window": {"from", "to"}},     # ledger: what was received
 "ttm_market": {"total", "coverage_pct"},        # market-data distributions
                                                 # (package) × shares held on
                                                 # each ex-date, last 365 days
 "forward": {"point", "low", "high", "coverage_pct"},
 "yield_on_cost_pct": {"forward", "ttm_market"},
 "by_holding": [{"symbol", "frequency", "variable": bool, "last_amount",
                 "last_ex_date", "forward_point", "forward_low",
                 "forward_high", "ttm_market", "ttm_recorded",
                 "yoc_forward_pct", "current_yield_pct", "roc_status",
                 "notes"}],
 "calendar": [{"symbol", "ex_date", "pay_date"|None, "source"}],  # where known
 "sources", "errors", "notes"}
```

Rules (frozen):
- **ttm_recorded** = ledger income with ex-date in (as_of − 365 d, as_of]:
  distributions rows × shares held on the ex-date (the ledger's own rule) +
  uncovered DIVIDEND cash; split by `dist_type` (`dividend` → ordinary,
  `return_of_capital`, `unknown`). If the ledger has an opening balance
  inside the window, a note says recorded income before the import is not in
  the ledger.
- **ttm_market** = Σ package distributions with ex-date in the window ×
  shares held on that ex-date (ledger), so a buy after an ex-date is not
  credited. Distinct from recorded income; both are shown, labelled.
- **forward (per holding)**: `last_amount × payments_per_year × shares` with
  payments_per_year = weekly 52, monthly 12, quarterly 4, annual 1;
  `irregular`/`None` frequency → `None` + note. **Variable payers**
  (`variable_distributions` true): point as above, `low`/`high` = min/max of
  the last 12 distributions × payments_per_year × shares, flag
  `variable: true`. Stable payers contribute point to low and high.
  A last distribution older than 1.5 payment intervals → `None` + note
  ("payment overdue/suspended").
- **yield on cost** = forward point (and ttm_market) / cost_basis × 100, per
  holding and portfolio. Cost basis from an opening-balance import is the
  broker's basis; noted.
- **calendar**: only dates the provider states (`upcoming.ex_dividend_date`
  ≥ as_of); holdings without a known date are listed "not announced". No
  estimated dates.
- **Return of capital**: shown separately only where the ledger records
  `return_of_capital`. Market data does not classify distributions
  (v0.5 §3.4 composition), so for every distribution payer the holding gets
  `roc_status` = `"recorded"` | `"unknown"`; for **high-distribution /
  option-income funds** (ETF category "Derivative Income", **or** trailing
  yield ≥ 12% — either condition suffices; *confirmed 2026-12-20 at freeze*,
  12% inclusive) the note reads: *"Return-of-capital share unknown: market
  data does not classify these distributions; the fund's Section 19a
  notices and year-end tax forms do."*
- *Amended 2026-12-20 (owner, pre-release, A-2026-12-20-3):* the overdue
  note and the yield-on-cost exclusion reason read "no distribution in market
  data for more than 1.5 payment intervals (possible data lag or pause)"
  (was "payment overdue/suspended"). No note, reason, limitation or text
  report line renders the word None (say "not estimated", "not calculated",
  "not shown"); a range whose low equals its high shows one value.
- *Amended 2026-12-20 (owner browser review, A-2026-12-20-2, items 3–4):*
  `yield_on_cost_pct` adds `"coverage_pct": {"forward", "ttm_market"}`
  (share of priced holdings' cost basis included) and
  `"excluded": {"forward": [{"symbol", "reason"}], "ttm_market": [...]}`.
  `ttm_market` adds `"counts_from": date|None`: when an opening-balance
  import falls inside the window, only ex-dates on/after that date count
  (the ledger holds no shares before it) and a note says so.

### §3.4 Performance

```
performance(snapshot, start=None, end=as_of) ->
{"as_of", "window": {"start", "end", "trading_days"},
 "portfolio": {"twr_pct", "twr_annualized_pct"|None, "dollar_gain",
               "distributions_received"},
 "benchmark": {"symbol": "SPY", "twr_pct", "twr_annualized_pct"|None,
               "same_flows_value", "same_flows_gain"},
 "difference_pct_points": float|None,
 "series": {"dates": [...], "portfolio_index": [...], "benchmark_index": [...]},
 "history_limited": bool, "limitations": [str, ...],
 "sources", "errors", "notes"}
```

Rules (frozen):
- **Window**: start = first ledger transaction date (or `start` argument,
  clamped to it), end = as_of. Trading calendar = SPY's dates.
- **Portfolio value** Vₜ = Σ sharesₜ(s) × closeₜ(s) (split-adjusted,
  not dividend-adjusted). Missing closes are carried forward ≤ 5 trading
  days, else the window is cut at the gap + note.
- **Daily return** rₜ = (Vₜ + Dₜ − Fₜ) / Vₜ₋₁ − 1, where Fₜ = net external
  flow on day t (BUY cost incl. fees positive, SELL proceeds negative) and
  Dₜ = distributions received (ex-date basis, shares held that day; reinvested
  only if the ledger records the BUY). **TWR** = Π(1 + rₜ) − 1.
  Annualized only when the window ≥ 365 days.
- **Benchmark**: SPY TWR with the same rule (closes + SPY distributions) over
  the same window. **Same-flows**: every portfolio BUY/SELL replayed as a
  SPY trade of the same dollars on the same day → `same_flows_value` at end.
- `dollar_gain` = the existing `/api/portfolio` total P&L (market value +
  realized + distributions + ROC − invested), so both pages agree.
- **Opening balance (frozen wording)**: when the ledger contains an
  opening-balance import (a BUY with note "Schwab opening balance", or a
  `schwab_positions` import batch), `history_limited` = true and the first
  limitation reads: *"Performance starts on the opening-balance date
  {date}. Returns, distributions and trades before that date are not in
  the ledger, and cost basis comes from the broker's export."* The UI shows
  this as a banner above the figures, not a footnote.
- Window < 20 trading days → TWR shown, comparisons `None` + note
  ("window too short to compare").

### §3.5 Risk (current mix)

```
risk(snapshot, lookback="3y") ->
{"as_of", "lookback", "window": {"start", "end", "days"},
 "weights": {symbol: w}, "excluded": [{"symbol", "reason"}],
 "volatility_annual_pct", "beta_vs_spy", "max_drawdown": {"pct", "peak",
 "trough", "recovery"|None},
 "worst_month": {"period", "return_pct"}, "worst_quarter": {...},
 "correlation": {"symbols": [...], "matrix": [[r|None]], "min_overlap": 60},
 "method": str, "sources", "errors", "notes"}
```

Rules (frozen):
- Describes the **current mix**: today's market-value weights applied to
  each holding's historical daily total returns (dividend-adjusted closes),
  rebalanced daily (constant weights). `method` says so; it is not the
  realized history of the account.
- lookback ∈ {1y, 3y, 5y} (default 3y); window = dates where every included
  holding and SPY have prices. A holding with < 126 trading days of history
  in the lookback is **excluded** from the mix (weights renormalized over the
  rest, listed in `excluded` with reason, coverage noted). Window < 126 days
  → all metrics `None` + note.
- volatility = sample stdev (ddof 1) of daily mix returns × √252.
- beta = cov(mix, SPY) / var(SPY), same days.
- max drawdown: peak-to-trough of the cumulative mix index, with dates;
  `recovery` = first date back at the peak, else `None`.
- worst month / quarter: compounded mix return per **complete** calendar
  month / quarter inside the window.
- correlation: pairwise Pearson of daily total returns over each pair's
  overlapping days within the lookback; < 60 overlapping days → `None`.
- No Sharpe/Sortino/VaR (§8).
- *Amended 2026-12-20 (owner browser review, A-2026-12-20-2, item 2):*
  `window` adds `"lookback_start"` and `"limited_by": [symbol, ...]`. When
  the window starts after the lookback start because an included holding's
  history begins later, `limited_by` names it and a note says
  "window starts <date>: limited by <SYM> history".

### §3.6 Quality

```
quality(snapshot) ->
{"as_of", "weighted_score": float|None, "coverage_pct",
 "by_methodology": {"company-v1": {"weighted_score", "coverage_pct"},
                    "etf-v1": {...}},
 "holdings": [{"symbol", "score", "methodology", "weight_pct",
               "package_generated_at_utc"}],
 "distress": [{"symbol", "flags": [str], "as_of_period", "weight_pct"}],
 "sources", "errors", "notes"}
```

- weighted_score = Σ wᵢ scoreᵢ / Σ wᵢ over holdings **with** a score;
  `coverage_pct` = value share scored; unscored holdings listed with the
  reason. Company and ETF methodologies differ, so `by_methodology` is shown
  next to the combined figure with a note.
- Distress = the company page's red chips, same rules: `burning_cash` true,
  `debt_trend` "rising", `negative_fcf_streak` > 0. ETFs: not applicable
  (not listed, no "0 flags").

### §3.7 Composer

```
portfolio_intelligence(db=None, as_of=None, sections=None, lookback="3y",
                       fetch=None) ->
{"as_of", "generated_at_utc", "holdings_count", "benchmark": "SPY",
 "allocation", "concentration", "income", "performance", "risk", "quality",
 "limitations": [str],            # portfolio-wide (opening balance, partial
                                  # prices, look-through lower bound)
 "errors", "notes"}
```

Sections are lazy (`sections=` limits work). Empty portfolio → every section
`None` + one note "No holdings in the portfolio", HTTP 200.

---

## §4 Fixture portfolio (tests)

`tests/fixtures/portfolio_v08.py` builds, in `tmp_path`, a synthetic ledger
and an injected `fetch` (no network). Made-up tickers and numbers:

| Symbol | Kind | Purpose |
|---|---|---|
| `FXA` | equity, Technology | held directly **and** a top holding of `FXE1` (overlap) |
| `FXB` | equity, Industrials | distress flags (burning cash, negative FCF ×3), no dividends |
| `FXE1` | ETF, "Large Value" | quarterly stable payer; sector weights; top holdings incl. `FXA` 8% |
| `FXE2` | ETF, "Derivative Income" | weekly **variable** payer, yield > 12%, no sector weights, one recorded ROC distribution |
| `SPY` | benchmark | deterministic price + distribution series |

Ledger: a Schwab **opening-balance** import (via the v0.5 importer) on day 0,
later buys, one sell, recorded dividends (incl. one `return_of_capital`).
Every §3 figure has a **hand-computed expected value** in the tests
(allocation %, HHI, look-through FXA = direct + 8% of FXE1, forward income
point/range, TWR, beta, drawdown, worst month, weighted score).

---

## §5 API, CLI, dashboard, skill

### §5.1 Routes (all `Depends(require_session)`; CSP intact)

- `GET /api/portfolio/intelligence?sections=&lookback=1y|3y|5y&start=` →
  composer JSON. Bad params → 422. Provider failure in one section → that
  section's `errors`, HTTP 200.
- `GET /api/portfolio/intelligence/config` / `PUT …/config` (owner) →
  thresholds; invalid → 400.

### §5.2 CLI

- `stocklens portfolio intel [--sections csv] [--lookback 1y|3y|5y]
  [--start D] [--json]` — sectioned text report (descriptive, P1).
- `stocklens portfolio intel-config [--set key=value ...]` — show/set
  thresholds (owner).

### §5.3 Dashboard — `#/intel` ("Intelligence")

- Sidebar entry + "More" sheet entry on phones.
- Header: as-of, quote time, package/cache age, **limitations banner**
  (opening balance, partial prices, look-through lower bound).
- Panels: Allocation (holding / asset type / sector, direct ↔ look-through
  toggle, inline SVG bars — no Plotly), Look-through stocks table (with
  "via" and overlap marks), Concentration (tiles + factual flags),
  Income (TTM recorded vs market, forward point + range, YoC, by-holding
  table, calendar, ROC panel), Performance (TWR vs SPY tiles, growth-of-100
  SVG line, window dates), Risk (tiles, correlation table with colour
  scale, worst month/quarter), Quality (weighted score, by methodology,
  distress list).
- Every tile shows its as-of/source on tap/hover; `None` renders "—" with
  the note; never 0.
- Phone (412×915 / 390×844): single column, 2-column tiles, tables in
  scroll wrappers, correlation matrix collapsible; landscape (915×412) uses
  the width (v0.5 G rules). Zero horizontal page overflow.
- *Amended 2026-12-20 (owner browser review, A-2026-12-20-2, item 5):* a
  range with no bounds renders a single "—" (never "— – —"); 0% bar rows
  (e.g. asset type "unknown" at 0%) are hidden; bar labels are not
  truncated (they wrap, full text in a tooltip); the income Notes column
  wraps. The YoC tile shows its coverage and exclusions, the TTM-market
  tile its `counts_from` date, the Risk window its `limited_by` holdings.

### §5.4 Hermes skill — read-only section

Hermes may run `portfolio intel` (and `--json`) and explain the figures with
their as-of dates and limitations. It must not suggest trades, target
weights or rebalancing (P1), must not run `intel-config --set`, and the
existing owner-only list (edit/delete/undo/import/undo-import) is unchanged.

---

## §6 Acceptance

### §6.1 Requirement → evidence (fixture, offline)

| # | Criterion | Evidence |
|---|---|---|
| A1 | Allocation by holding / asset type / ETF category / sector sums to 100% (±0.01) when all priced | `test_portfolio_intel.py::allocation_*` |
| A2 | Look-through: FXA effective = direct + 8% × FXE1 value; overlap true; undisclosed % reported; lower-bound note present | fixture hand values |
| A3 | Look-through sectors use canonical labels; FXE2 (no weights) → Unclassified | fixture |
| A4 | Partial prices → total None, partial allocation with coverage_pct + note | fixture with one quote missing |
| C1 | Largest %, top-3 %, HHI, effective holdings, look-through HHI match hand values | fixture |
| C2 | Flags fire strictly above thresholds; thresholds configurable + validated; text factual | fixture + config tests |
| I1 | TTM recorded split ordinary / ROC / unknown; opening-balance note | fixture |
| I2 | TTM market credits only shares held on each ex-date | fixture buy after ex-date |
| I3 | Forward: point = last × freq × shares; variable payer range from last 12; overdue → None | fixture |
| I4 | Yield on cost (forward, TTM) per holding + portfolio | fixture |
| I5 | Calendar lists only provider-stated dates; others "not announced" | fixture |
| I6 | FXE2 gets the frozen ROC-unknown note; FXE1 recorded ROC shown separately | fixture |
| F1 | TWR hand-checked over a window with buys, a sell and distributions | fixture |
| F2 | SPY TWR and same-flows value over the same window | fixture |
| F3 | Opening-balance ledger → history_limited + frozen limitation text first | fixture |
| F4 | dollar_gain equals `/api/portfolio` total P&L | fixture |
| R1 | Volatility, beta, max drawdown (dates), worst month/quarter match hand values | fixture series |
| R2 | Correlation matrix symmetric, diagonal 1, < 60 overlap → None | fixture |
| R3 | Short-history holding excluded + renormalized + listed | fixture |
| Q1 | Weighted score over scored holdings only, coverage %, by methodology | fixture |
| Q2 | Distress list = FXB with the company page's flags; ETFs not listed | fixture |
| P1 | Banned-phrase scan (buy, sell, trim, add to, rebalance, reduce, increase your, should, recommend, overweight, underweight, target weight) over every payload string, `#/intel` view source and CLI text → 0 hits | `test_portfolio_intel_wording.py` |
| P2 | No numeric 0 where an input is missing (mutation test: remove each input → field None + note) | parametrized test |
| P3 | Every section has as_of + sources; prices carry quote time | schema test |
| P4 | Same snapshot → byte-identical JSON | determinism test |
| P5 | Ledger rows / prices after as_of do not change any figure | look-ahead test |
| D1 | Routes: auth, 422s, config PUT validation, empty portfolio 200 | `test_web.py` |
| D2 | CLI text + `--json`; exit codes | `test_cli` |
| D3 | `#/intel` renders all panels with the fixture payload (JS runtime / V8 harness); None → "—"; banner present | JS tests |
| D4 | 412×915, 390×844 and 915×412 structural checks (no horizontal overflow, single column on phones) | structural DOM checks + Playwright screenshots (*amended 2026-12-20:* Playwright + Chromium are available, as used for the v0.5 release screens; `scripts/smoke/screens.py` pattern, isolated data, fixture/demo data only) |
| D5 | Skill section is read-only (no trade language; owner-only list unchanged) | skill text test |

### §6.2 Live acceptance (owner's portfolio)

`scripts/acceptance_v08_live.py` (not part of pytest):
1. Copies `data/portfolio.db` with the SQLite backup API into a temp dir
   opened read-only; the real file is never opened for writing (checked:
   its mtime and SHA-256 are unchanged afterwards).
2. Runs the composer with live quotes/packages/histories on the copy.
3. Checks structural criteria per section (the §6.1 IDs that apply to live
   data: A1, A3, A4, C1–C2, I1–I6, F1–F4, R1–R3, Q1–Q2, P1–P3) using
   invariants (sums, ranges, None-with-note, as-of/source present,
   banned-phrase scan), not expected values.
4. Prints **only** `ID  PASS|FAIL  <generic reason>` lines and a summary
   count. No symbols, quantities, prices, values or weights in stdout,
   stderr or logs. The chat report relays only those lines.

### §6.3 Gates (all must pass before the tag)

1. Offline suite all green (base + new), isolation guard on.
2. Network suite all green incl. new v0.8 live tests on public symbols
   (SCHD, YMAX, AAPL, LUNR, SPY) — never the owner's ledger.
3. `stocklens verify --offline` PASS incl. an intelligence composition check
   on the fixture.
4. Integration smoke on a temp server (never the 8730 service): route, auth,
   params, config; cold/warm timings recorded against §1.1 targets.
5. Live acceptance (§6.2) all PASS, relayed as PASS/FAIL lines only.
6. Phone/desktop structural regression (D4).
7. Independent review; major + significant minor findings fixed with
   regression tests.
8. Docs, README, skill updated; `__version__ = "0.8.0"`.
9. Owner approval → commit → annotated tag `v0.8.0`.

---

## §7 Verification instruments

| Case | Instrument | Expected |
|---|---|---|
| Overlap | fixture FXA + FXE1; live: an ETF whose top holdings include a directly held stock (e.g. SCHD's top holdings) | overlap marked, look-through ≥ direct |
| Option-income ETF | YMAX (live, public) / fixture FXE2 | weekly variable → range; ROC-unknown note; Unclassified sector |
| Stable ETF | SCHD (live) / FXE1 | quarterly, point forward income, sector look-through |
| Distressed equity | LUNR (live) / FXB | distress listed with flags; no dividends → income None + note |
| Benchmark | SPY | TWR incl. distributions; beta(SPY) = 1.0 (sanity test) |

---

## §8 Out of scope (recorded, not deferred silently)

- **Any recommendation**: rebalancing, target weights, buy/sell signals,
  "optimal" mixes, alerts that suggest actions.
- Tax lots, wash sales, realized-gain tax reporting, tax-form parsing;
  ROC classification from Section 19a notices or 1099s (noted instead).
- Full fund holdings beyond the provider's disclosed top holdings;
  asset-class (stock/bond/cash) look-through inside funds.
- NAV-based fund returns (price + distributions only, as v0.5).
- Sharpe, Sortino, VaR/CVaR, Monte Carlo, factor models, benchmarks other
  than SPY (benchmark key is fixed to SPY this release).
- Multiple accounts / account-level views (account names and numbers are
  never stored — v0.5 import rule); multi-currency; cash balances.
- Options positions; intraday performance.
- Alert conditions on portfolio metrics; scheduled reports (may follow in a
  later release, descriptive only).
- A persistent cache (in-process 15-minute package cache only).

## §9 Owner blockers / decisions (tracked; do not block unblocked work)

1. ~~Release state~~ — **resolved 2026-12-20:** `v0.5-wip` merged to `main`
   (no squash), annotated tag `v0.5.0`, version `0.5.0`; `v0.8-wip` branched
   from the tag.
2. HTTPS (Tailscale serve) for installing the PWA and checking the 412 px
   layout on the device — unchanged from v0.5 G.
3. ~~Playwright~~ — **resolved 2026-12-20:** available; D4 includes
   screenshots (see §6.1 D4).
4. ~~Thresholds / option-income cut-off~~ — **resolved 2026-12-20:**
   option-income = category "Derivative Income" OR trailing yield ≥ 12%
   (§3.3); §3.2 default thresholds stand as written, plus the small-portfolio
   note (§3.2).
