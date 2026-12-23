# StockLens v0.5.0 — Fundamental Research and Company Intelligence (FROZEN CONTRACT)

Status: **FROZEN** — source of truth for the v0.5.0 release. Base: released v0.4.0
commit `5df57f1` (tag `v0.4.0`). Contract outranks implemented code. Every
implementation decision that contradicts this file is a bug unless the contract
is amended **before** implementation lands.

---

## §0 Requirements (owner directive, verbatim scope)

1. **Financial statements** — income statements, balance sheets, cash flow
   statements; quarterly, annual and TTM data; historical trends up to five
   years where available; revenue / earnings / gross profit / operating income
   growth; free cash flow and operating cash flow.
2. **Financial health** — cash reserves and total debt; current ratio and quick
   ratio; debt-to-equity and interest coverage; cash burn and estimated cash
   runway; profitability trends; share dilution and outstanding share history;
   financial distress indicators **with documented limitations**.
3. **Company valuation** — P/E, forward P/E, P/S, P/B; EV/EBITDA, EV/revenue;
   FCF yield; PEG where meaningful; DCF calculator with configurable
   assumptions; bullish / neutral / bearish scenarios; historical valuation
   comparisons.
4. **SEC intelligence** — enhanced 10-K / 10-Q / 8-K analysis; Form 4 insider
   transactions; institutional ownership where available; share offerings and
   dilution events; material contract announcements; risk factor changes;
   filing comparisons and source links.
5. **Earnings intelligence** — earnings calendar; historical earnings
   surprises; revenue and EPS estimates; analyst ratings and price targets
   where available; earnings growth trends; company guidance and guidance
   revisions.
6. **Dividend intelligence** — historical distributions; dividend growth
   rates; payout ratios and sustainability; dividend coverage; distribution
   composition including return of capital; ex-dividend and payment calendars;
   special handling for ETFs, covered-call funds and variable distributions.
7. **Company research** — business model; industry and sector comparisons;
   growth catalysts; material business risks; government contracts and
   backlog where applicable. *Amended 2026-12-19:* revenue segments,
   customer concentration and competitive positioning are **out of scope
   for v0.5, deferred to v0.6** (§8); the payload keys stay, always None +
   a "deferred to v0.6" note.
8. **Fundamental scoring** — transparent, configurable 0–100 framework covering
   financial health, profitability, growth, valuation, cash flow, shareholder
   dilution, dividend sustainability where applicable. Separate methodologies
   for operating companies and ETFs. **Missing data must not silently become
   zero.**
9. **Dashboard integration** — financial statement tables and charts; company
   research overview; valuation calculator; financial health dashboard;
   earnings and dividend calendars; company comparison interface; responsive
   Android and desktop layouts.
10. **Hermes integration** — extend the installed `stock-analyst` skill for
    comprehensive company research, financial comparisons, valuation scenarios,
    earnings analysis and SEC filing interpretation.

### Hard rules (release requirements — violation blocks the tag)

- **R1** All numerical calculations deterministic (pure functions of inputs;
  no RNG, no wall-clock inside calculations; timestamps only as labels).
- **R2** AI-generated interpretations must cite supporting data and
  distinguish facts from assumptions. v0.5 ships **no free-text AI
  interpretation** — every narrative field is either provider data (labelled
  with source) or a documented template over cited numbers. Facts vs
  assumptions are separated structurally (`data` vs `assumptions`/`notes`).
- **R3** Never fabricate unavailable financial data. Empty / 404 / error →
  `None` + entry in `notes` or `errors`. No synthetic fill, no zeros-as-data.
- **R4** Label all data sources, timestamps and reporting periods
  (`source`, `generated_at_utc`, `as_of`, per-period dates on every series).
- **R5** Prevent look-ahead bias in historical analysis (§3.6).
- **R6** No automatic trade execution. No order-placing code, no broker API.
  *(Narrowed by `docs/v087-contract.md` §0.3, 2026-12-23: no broker account,
  order or trading API; read-only Schwab market data is allowed.)*
- **R7** Preserve all existing functionality (450 offline tests green at base).
- **R8** Maintain security protections (session auth on every new route,
  strict symbol validation, CSP intact) and provider rate limits (documented
  per-package request budget, lazy sections).
- **R9** Independent implementation review; all major and significant minor
  findings resolved before the tag.
- **R10** Complete offline, network, integration and mobile regression testing.
- **R11** Update documentation and the installed `stock-analyst` skill.
- **R12** Commit and tag `v0.5.0` only after all gates pass.

---

## §1 Architecture

New backend modules (each with its own offline test file; live tests carry the
`network` marker):

| Module | Responsibility |
|---|---|
| `stocklens/fundamentals.py` | Instrument classification, financial statements (annual/quarterly/TTM + growth series), financial health metrics, company research block |
| `stocklens/valuation.py` | Multiples, DCF calculator, scenarios, historical valuation comparisons |
| `stocklens/sec_intel.py` | Filing intelligence, Form 4 insiders, institutional ownership, offerings/dilution events, risk-factor diff, 8-K guidance scan |
| `stocklens/earnings_div.py` | Earnings intelligence (calendar, surprises, estimates, ratings, targets) and dividend intelligence (history, growth, payout, coverage, composition, ETF handling) |
| `stocklens/fundamental_score.py` | 0–100 scoring, company vs ETF methodologies, frozen rubric constants |
| `stocklens/company.py` | **Composer** — assembles `company_package()` and `compare_symbols()` from the modules above (parent-owned) |

Orchestrator / integration files (parent-owned, non-delegable):
`stocklens/company.py`, `stocklens/web/app.py`, `stocklens/cli.py`,
`stocklens/sec.py` (shared SEC helpers — parent adds public wrappers **before**
agents start), `stocklens/__init__.py`, `tests/test_company.py`,
`tests/test_network.py`, `docs/v05-contract.md`, `SKILL.md`.

Frontend (single owner): `web/static/app.js`, `web/static/style.css` —
`#/company/{symbol}` view + `#/compare` view.

### §1.1 Data access rules

- Every live-fetch function takes an injectable data source
  (`fetch=None` defaulting to live yfinance/SEC, or a `data_fn` callable).
  Offline tests inject synthetic fixtures — **no test in the default suite may
  hit the network** (`pytest.ini` `-m "not network"` stays green).
- Read-only cross-module imports are allowed in this order only:
  `earnings_div → fundamentals`, `valuation → fundamentals`,
  `fundamental_score → (nothing; pure reducers over passed dicts)`.
  `sec_intel` imports `sec` (parent-owned helpers). No cycles.
- Provider request budget per full equity package (documented, R8):
  ≤ 16 Yahoo calls (info ×1, statements ×6, earnings ×2, ratings/targets ×2,
  holders ×2, dividends ×1, price history ×1, research/segments ×1) and
  ≤ 8 SEC EDGAR calls (submissions ×1, XBRL facts ×1, primary documents ≤ 5
  [risk-factor diff 2 + guidance scan ≤ 3], full-text search ≤ 2 searches of
  ≤ 3 pages each).
  *Amended 2026-12-20 (owner approval; review R6):* the SEC limit is
  **≤ 16 SEC EDGAR requests per company page, ≤ 5 requests/second, cached,
  User-Agent set** — replacing "≤ 8", which was below its own itemised list
  and did not count Form 4 XML parses (≤ 5). Cached = each URL fetched at
  most once per package (`stocklens.provider`); rate = ≥ 0.2 s between SEC
  requests across threads (implemented: 0.25 s); every SEC request sends
  the declared `SEC_USER_AGENT`. Measured per equity package: 14.
  Pinned by `tests/test_budget.py`. ETF packages skip statement/earnings fetches after
  `classify_instrument` returns `etf` (provider returns empty anyway — but
  the budget rule still applies). `compare_symbols` builds each symbol's
  full package with the company page's own call (amended 2026-12-19: was
  core-only sections), in parallel, so the per-symbol budget above applies
  to each of at most 4 symbols; SEC pacing is shared across threads.
- Yahoo unit traps (probed 2026-12-18, must be normalized and documented):
  `info["yield"]` is a **fraction** (0.0298); `info["dividendYield"]` is a
  **percent** (2.98). `earnings_dates` index is tz-aware datetimes. ETFs
  return empty statements, `earnings_dates=None`, empty calendar /
  recommendations / price targets / holders — all become honest `None` blocks.
- `yfinance.funds_data` provides `top_holdings`, `sector_weightings`,
  `fund_overview` (category/family/legalType), `bond_holdings`,
  `equity_holdings` for ETFs. `fund_performance`, `fund_accounting`, `rating`
  are **not available** in the installed version — do not reference them;
  record the limitation in `notes`.

### §1.2 Error / note model

Every module function returns a plain dict. Unavailable data is `None` for the
field plus one entry in the payload's `notes` (degraded but informative) or
`errors` (fetch failed) lists — never a fabricated value, never a silent zero.
The composer aggregates module `errors`/`notes` into the package level with
section prefixes (`statements:`, `dcf:`, …).

---

## §2 File ownership (conflict prevention)

| File(s) | Owner |
|---|---|
| `stocklens/fundamentals.py`, `tests/test_fundamentals.py` | Agent F1 |
| `stocklens/valuation.py`, `tests/test_valuation.py` | Agent F2 |
| `stocklens/sec_intel.py`, `tests/test_sec_intel.py` | Agent F3 |
| `stocklens/earnings_div.py`, `tests/test_earnings_div.py` | Agent F4 |
| `stocklens/fundamental_score.py`, `tests/test_fundamental_score.py` | Agent F5 |
| `web/static/app.js`, `web/static/style.css` | Agent F6 |
| `stocklens/company.py`, `stocklens/web/app.py`, `stocklens/cli.py`, `stocklens/sec.py`, `stocklens/__init__.py`, `tests/test_company.py`, `tests/test_network.py`, `docs/`, `SKILL.md` | Parent |

Rules: an agent writes **only** its own files (reads unrestricted). No agent
touches another's file, `data.py`, `config.py`, `options.py`, `options_intel.py`,
`ta.py`, `alerts.py`, `portfolio.py`, or anything under `tests/` outside its own
test file. Shared helpers needed by two modules are added by the **parent**
before dispatch (sec.py wrappers) or duplicated per-module with a comment.

---

## §3 Module contracts

### §3.1 `fundamentals.py` (Agent F1)

```python
classify_instrument(symbol, fetch=None) -> dict
# {"quote_type": "equity"|"etf"|"unknown", "source": "yahoo", "category": str|None,
#  "family": str|None, "total_assets": float|None, "notes": [...]}
# quoteType mapping: EQUITY→equity, ETF→etf, anything else/missing→unknown.

financial_statements(symbol, frequency="quarterly", years=5, fetch=None) -> dict
# frequency ∈ {"annual", "quarterly", "ttm"}; years caps period count (max 5).
# {"symbol", "source": "yahoo", "generated_at_utc", "frequency",
#  "periods": [ISO date, ...] ascending,
#  "income": {field: {period: value|None}},        # transposed frames,
#  "balance_sheet": {...}, "cash_flow": {...},     # yfinance row names preserved
#      # *Amended 2026-12-19:* a net-income-family row (Net Income, Net Income
#      # Common Stockholders, Diluted NI Availto Com Stockholders, ... see
#      # fundamentals.NET_INCOME_FAMILY) that is exactly 0 while a sibling row
#      # for the same period is non-zero is a provider placeholder -> None +
#      # note (LUNR FY2022 "Net Income" 0 vs continuing ops -6.405M). Applies
#      # to financial_health's frames too. Missing renders "—", never 0.
#  "derived": {"revenue_growth": {period: pct|None},
#              "earnings_growth": {...}, "gross_profit_growth": {...},
#              "operating_income_growth": {...},   # YoY on the same frequency
#              "free_cash_flow": {period: value},  # from cashflow frame row
#              "operating_cash_flow": {period: value}},
#  "growth_not_meaningful": {growth key: [period, ...]},
#      # *Amended 2026-12-19 (growth rule, everywhere growth is computed):*
#      # growth is only computed from a POSITIVE base to a non-negative value.
#      # Negative/zero base or a sign change -> None, listed here + note
#      # ("n/m", not a percentage; dashboard shows "n/m"). Score and compare
#      # treat an n/m LATEST period as None — never an older period's value.
#  "ttm": {...}|None,        # only when frequency=="ttm": sum of last 4
#                            # eligible quarters per field; None + note when
#                            # fewer than 4 complete quarters (R3, R5)
#  "errors": [...], "notes": [...]}
# Field name aliases (first match wins, case-insensitive substring):
#   revenue: "Total Revenue"; gross_profit: "Gross Profit";
#   earnings: "Net Income"; operating_income: "Operating Income";
#   ocf: "Operating Cash Flow" (fallback "Cash Flow From Continuing
#   Operating Activities"); fcf: "Free Cash Flow" (fallback OCF − CapEx
#   where "Capital Expenditure" present).

financial_health(symbol, frequency="quarterly", fetch=None) -> dict
# {"symbol", "as_of_period": ISO date|None,
#  "cash_and_equivalents", "total_debt", "net_debt",          # latest period
#  "current_ratio", "quick_ratio",                             # (CA/CL);
#                                                              # (CA−Inventory)/CL
#  "debt_to_equity", "interest_coverage",                      # see below
#  # interest_coverage *amended 2026-12-19*: Operating Income / |Interest
#  # Expense| from the SAME period (latest with both; provider EBIT only if
#  # no Operating Income row, noted — Yahoo EBIT folds in non-operating
#  # gains). Operating loss -> NEGATIVE ratio + note (kept so the rubric
#  # scores it at its floor); interest 0/absent -> None + note.
#  "cash_burn_quarterly": float|None,     # mean OCF of last 4 eligible quarters
#                                          # (negative = burn); None if <4 quarters
#  "cash_runway_quarters": float|None,    # cash / |burn| when burn < 0, else None
#  "profitability_trends": {"gross_margin": {period: pct}, "operating_margin": ...,
#                           "net_margin": ...},
#  "share_count_history": [{period, shares}],   # from balance sheet rows
#      "Ordinary Shares Number" / "Share Issued" (first present)
#  "dilution_pct_yoy": float|None,        # latest vs 4 quarters earlier, signed
#  "distress": {"negative_fcf_streak": int|None, "debt_trend": "rising"|"falling"
#               |"flat"|None, "burning_cash": bool|None,
#               "limitations": ["indicator set is heuristic; not a prediction", ...]},
#  "errors": [...], "notes": [...]}
# All ratios None when inputs missing (ETFs: whole block None + note).

company_research(symbol, fetch=None) -> dict
# {"symbol", "business_summary": str|None,   # info longBusinessSummary, source=yahoo
#  "sector", "industry", "employees",
#  "segments": None,                # deferred to v0.6 (§8) — always None+note
#  "customer_concentration": None,  # deferred to v0.6 (§8) — always None+note
#  "research_signals": {"backlog": [filing links], "government_contracts": [...]},
#      # EDGAR full-text search hits via sec.full_text_search (links only —
#      # R3: no parsed values; the API exposes no snippets), each
#      # {"form", "filing_date", "accession", "url", "company"}; uses
#      # sec.get_entity_name for the company-name phrase
#  "competitive_positioning": None,  # deferred to v0.6 (§8) — None+note;
#      # sector comparison is covered by /api/compare
#  "errors": [...], "notes": [...]}
```

### §3.2 `valuation.py` (Agent F2)

```python
multiples(symbol, fetch=None) -> dict
# {"symbol", "as_of": spot date, "spot": float|None,
#  "pe": ..., "ps": ...,                                         # info-backed
#  "pb": marketCap / latest stockholders' equity (parent; period_end <=
#      as_of) — *amended 2026-12-19*: equity <= 0 → None + "pb: n/m" note
#      and "pb" listed in "not_meaningful"; Yahoo priceToBook only as a
#      labelled fallback when statement equity/marketCap is missing.
#  "not_meaningful": [metric, ...],  # None because the ratio is meaningless
#  "forward_pe": spot / NEXT-fiscal-year consensus EPS (Yahoo earnings_estimate
#      "+1y"); fallback = sum of 4 forward quarterly estimates when all 4 exist;
#      NEVER a single quarter; EPS <= 0 → None + note.
#      *Amended 2026-12-19 (owner blocker #1); was calendar "Earnings Average"
#      (next-quarter EPS), which overstated forward P/E ~4x.*
#  "ev_ebitda": ..., "ev_revenue": ...,                          # computed where
#  "fcf_yield": ...,      # TTM FCF / market cap (info marketCap)
#  "peg": ...,            # only when pe and a growth input exist, else None+note
#  "sources": {"pe": "yahoo:info", ...},   # per-field source labels (R4)
#  "errors": [...], "notes": [...]}
# Each field independently None-able; no field computed from another field's
# None (propagate None, never 0).

DCF_DEFAULTS = {"growth_rate": 0.10, "years": 10, "terminal_growth": 0.025,
                "discount_rate": 0.10}   # frozen defaults; override per call

dcf(symbol, assumptions=None, fetch=None) -> dict
# assumptions keys: base_fcf, growth_rate, years, terminal_growth,
#   discount_rate, net_debt, shares  (missing key → DCF_DEFAULTS or derived
#   from statements/info; derivation labelled in "assumptions_used")
#   *Amended 2026-12-19 (AAPL):* derived net_debt = latest quarterly balance
#   sheet (Total Debt, else Long Term + Current Debt, − cash), the same
#   figure and date as financial_health; Yahoo info totalDebt − totalCash
#   only when the balance sheet lacks them. Derivation names the date.
# years must be an integer 1–20 (validate_dcf_overrides); invalid assumptions
#   → ValueError → HTTP 422 on /api/company/{symbol}[/dcf], CLI exit 2, checked
#   before any provider call. *Amended 2026-12-19 (owner blocker #5); years=0
#   previously crashed the /dcf route with a 502 IndexError.*
# Two-stage closed form (deterministic):
#   FCF_t = base_fcf * (1+g)^t, t=1..N;  TV = FCF_N*(1+g_t)/(r−g_t);
#   PV = Σ FCF_t/(1+r)^t + TV/(1+r)^N;  equity = PV − net_debt;
#   per_share = equity / shares.
# Validation: r <= g_t → {"per_share": None, "errors": ["discount rate must
#   exceed terminal growth"]}; base_fcf missing → None + note (R3); shares
#   missing → per_share None but equity value still returned.
#   base_fcf <= 0 → all values None + note "DCF not meaningful: negative free
#   cash flow" (growing a negative FCF inverts bull/bear).
#   *Amended 2026-12-19 (owner blocker #2).*
# {"symbol", "assumptions_used": {...}, "present_value_fcfs": float,
#  "terminal_value": float, "enterprise_value": float, "equity_value": float|None,
#  "per_share": float|None, "source": "calculated", "errors": [...], "notes": [...]}

scenarios(symbol, fetch=None) -> dict
# {"bullish": <dcf with g+0.05, r−0.02>, "neutral": <dcf defaults>,
#  "bearish": <dcf with g−0.05, r+0.02>}  — deltas frozen; each entry carries
#  its own assumptions_used; any entry may be None-with-note.
# Invariant: bullish >= neutral >= bearish (per_share, else enterprise_value)
#  whenever all three exist; a violation withholds all three + error
#  (scenarios() and /api/company/{symbol}/dcf). *Amended 2026-12-19 (blocker #2).*

historical_valuation(symbol, years=5, as_of=None, fetch=None) -> dict
# Monthly price history × point-in-time financials (R5); trailing pe/ps/pb.
# {"symbol", "months": [{month, pe, ps, pb}], "method", "source",
#  "coverage": {"pe","ps","pb","any": % of months with a value, "months": n}|None,
#  "errors", "notes"}; months None+note when price history unavailable.
# *Amended 2026-12-19 (blocker #6):*
# - Primary source: SEC XBRL companyfacts (sec.valuation_history_facts) —
#   3-month revenue / net income (fiscal Q4 derived as FY − Q1..Q3 when no
#   3-month Q4 is filed), equity and share-count instants, diluted weighted
#   shares. Each value is its FIRST disclosure and counts only from its
#   filing date (method "filed-date point-in-time ..."; no period-end
#   approximation). TTM = 4 consecutive quarters filed by the price date,
#   else None. Shares are split-adjusted for splits after their filing date
#   (prices are split-adjusted); share spikes are rejected (sec_intel rule).
# - Fallback: Yahoo statements (~5-7 quarters) with the period-end
#   approximation method and a note.
# - P/S is computed (TTM revenue). pe/pb None when earnings/equity <= 0.
# - coverage < 50% of months ("any") → note "coverage: only N% ... fewer
#   than half; treat the history as partial". Dashboard shows coverage too.
```

### §3.3 `sec_intel.py` (Agent F3)

Uses parent-provided helpers (all added pre-dispatch, in `sec.py`):
`sec.get_cik`, `sec.recent_filings` (handles the recent-filings block),
`sec.company_facts`, `sec.get_json`, `sec.get_text(url, max_bytes)` (size-capped
primary-document fetch), `sec.share_count_history`, `sec.get_entity_name`, and
`sec.full_text_search(phrases, cik=..., forms=..., count=10, max_pages=3)`
(client-side CIK filter; links only — no snippets exist in the API).

```python
filing_intelligence(symbol, count=25, as_of=None) -> dict
# Filings with filing_date <= as_of (R5), grouped:
# {"symbol", "cik", "as_of",
#  "periodic":   [10-K/10-Q entries], "current": [8-K entries],
#  "insider":    [form 4], "offerings": [S-1/S-3/S-3ASR/424B*],
#  "other":      [...],
#  entry = {"form", "filing_date", "report_date", "accession",
#           "primary_document_url", "title"},     # source links, R4
#  "errors": [...], "notes": [...]}

insider_transactions(symbol, count=25, as_of=None) -> dict
# Form 4 filings (links always). Best-effort XML transaction parse:
# {"filings": [entry+{"transactions": [{"insider", "transaction", "shares",
#   "price", "acquired_disposed"}] | None}]}; parse failure → transactions
# None + note (never fabricate). "net_insider_shares_90d": float|None.

institutional_ownership(symbol) -> dict
# yfinance institutional_holders + major_holders:
# {"holders": [{"holder", "pct_held", "shares", "value", "date_reported",
#   "pct_change"}], "insiders_pct", "institutions_pct",
#  "institutions_float_pct", "source": "yahoo", "errors", "notes"}
# ETFs typically empty → None + note ("where available").

offerings_and_dilution(symbol, as_of=None, fetch=None) -> dict
# Offering filings (from filing_intelligence grouping) + share-count steps
# where |Δ| > 2% between consecutive periods.
# *Amended 2026-12-19 (owner blocker #4):*
#  - share series: income-statement diluted weighted-average shares (XBRL
#    us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding, 3-month
#    durations, latest filing per period on/before as_of) — yfinance 1.8 does
#    not expose "Diluted Average Shares"; fallback = sec.share_count_history
#    (shares outstanding) + note. Every point is split-adjusted to the as_of
#    basis by splits dated after its filing date.
#  - an interior point > 50% off BOTH neighbours with no matching split is
#    rejected (data error, noted); endpoints only on a ≥10x jump.
#  - increases → dilution_events; decreases → buyback_events (separate);
#    residual steps matching a split → split_steps.
# {"offerings": [entries], "share_count_history": [...], "share_series_source",
#  "dilution_events": [{"from_period", "to_period", "shares_from",
#    "shares_to", "pct_change"}], "buyback_events": [...same...],
#  "split_steps": [...+ "split_ratio"], "errors", "notes"}

risk_factor_diff(symbol) -> dict
# Fetch the two most recent 10-K primary documents (size cap 5 MB each),
# extract Item 1A (Risk Factors) section text, produce:
# {"latest": {accession, url}, "previous": {accession, url},
#  "added_paragraphs": int|None, "removed_paragraphs": int|None,
#  "method": "paragraph-set diff of Item 1A text", "errors", "notes"}
# Best-effort: any fetch/parse failure → counts None + note. Never blocks.

guidance_candidates(symbol, as_of=None) -> dict
# Scan recent 8-K titles + primary-document text (size cap) for guidance
# keywords ("guidance", "outlook", "forecast", "expects", "projects"):
# {"candidates": [{form, filing_date, url, matched_keyword}],
#  "note": "links only — guidance figures are not extracted from the filings"}
```

### §3.4 `earnings_div.py` (Agent F4)

```python
earnings_intelligence(symbol, fetch=None) -> dict
# {"symbol", "next_earnings_date": ISO|None,     # future earnings_dates row
#                                       # or calendar["Earnings Date"]
#  "surprises": [{"period", "reported_date",     # both = report date (R5:
#                 "eps_estimate", "eps_actual",  #  <= as_of)
#                 "surprise_pct", "surprise_usd", "surprise_not_meaningful",
#                 "methodology"}],
#      # *Amended 2026-12-19:* surprise_pct None + surprise_not_meaningful
#      # True when |eps_estimate| < 0.05 or estimate and actual differ in
#      # sign (LUNR est 0.01 -> act 0.10 printed +900%); surprise_usd =
#      # actual - estimate is always given when both exist.
#  "estimates": {"next_eps_estimate": float|None, "next_revenue_estimate": ...,
#                "revenue_estimate_range": [low, high]|None,
#                "source": "yahoo:calendar|earnings_dates"},
#  "ratings": {"strong_buy", "buy", "hold", "sell", "strong_sell",
#              "period"}|None,                   # latest recommendations row
#  "price_targets": {"current", "high", "low", "mean", "median"}|None,
#  "growth_trends": {"revenue_yoy": {period: pct}, "eps_yoy": {period: pct}},
#      # *Amended 2026-12-19 (AAPL):* eps_yoy falls back to SEC fiscal-year
#      # diluted EPS (sec.annual_eps: us-gaap:EarningsPerShareDiluted, else
#      # NetIncomeLoss / diluted weighted shares; LATEST filing per year, so
#      # split-restated) when Yahoo statements have no EPS row; SEC year ends
#      # are keyed to the Yahoo period within 10 days. Same n/m rule.
#                                       # via fundamentals.financial_statements
#  "growth_not_meaningful": {"revenue_yoy"|"eps_yoy": [period, ...]},  # same rule
#  "errors": [...], "notes": [...]}
# ETFs: all blocks None + note (provider returns empty).

dividend_intelligence(symbol, years=5, fetch=None) -> dict
# {"symbol", "distributions": [{"ex_date", "amount"}],   # yfinance dividends
#      # index = ex-date; pay_date unknown from market data → omitted, noted
#  "pay_date_source_note": "payment dates not available from provider",
#  "annual_totals": {year: float}, "yoy_growth": {year: pct},  # prior year > 0 only
#  "cagr": float|None,
#      # *Amended 2026-12-19 (SCHD):* yoy_growth and cagr use only calendar
#      # years wholly inside [today - years, today]; the others are listed in
#  "partial_years": [year, ...],       # (annual_totals still shows them)
#  "trailing_yield": pct|None,         # last year of payments (quarterly: 4,
#                                      # monthly: 12) / price; None when the
#                                      # latest payment is overdue
#  "trailing_yield_basis": {"payments", "amount", "price", "from", "to"}|None,
#  "forward_yield": pct|None,          # info dividendRate / price; None when
#  "forward_yield_source": str|None,   # absent (Yahoo has none for funds)
#  "frequency": "weekly"|"monthly"|"quarterly"|"annual"|"irregular"|None,
#      # from median inter-payment interval: ≤9d weekly, ≤40d monthly,
#      # ≤100d quarterly, ≤400d annual, else irregular
#  "variable_distributions": bool|None, # CV(amounts, last 12) > 0.15
#      # *Amended 2026-12-20 (review R5):* None when undetermined (< 2
#      # payments, or mean amount 0) — a missing input, excluded from the
#      # ETF score (§3.5), never scored as "stable".
#  "payout_ratio": float|None,         # companies: latest FY DPS / EPS
#      # *Clarified 2026-12-20 (review R4):* DPS = ex-dates inside the same
#      # 12 months as the EPS period (fiscal year ending at the EPS period
#      # end; trailing 12 months when info.trailingEps is the fallback) —
#      # never the running calendar year. None (+ note) when no dividends
#      # fall in that window.
#  "coverage": float|None,             # companies: TTM FCF / TTM dividends paid,
#                                     #  BOTH IN DOLLARS (same 4 quarters); fallback
#                                     #  FCF/share / trailing-365d DPS; |x| > 100 →
#                                     #  None + note. *Amended 2026-12-19 (blocker #3).*
#  "composition": {"ordinary": None, "return_of_capital": None,
#                  "unknown": True,
#                  "note": "market data does not classify distribution types;
#                   see fund tax documents"},
#  "upcoming": {"ex_dividend_date": ISO|None, "dividend_date": ISO|None},
#  "etf_extras": {"category", "family", "legal_type",   # funds_data
#                 "top_holdings": [{"name", "pct"}], "sector_weightings": {...},
#                 "total_return_proxy": float|None,     # price change +
#                     # distributions summed over available window (labelled
#                     # proxy, not NAV). *Amended 2026-12-19:* closes are
#                     # split-adjusted, NOT dividend-adjusted (adjusted closes
#                     # double-counted distributions: SCHD 76.3% -> 51.9%);
#                     # baseline = last month-end close on/before the first
#                     # ex-date.
#                 "total_return_proxy_window": {"start", "end", "start_close",
#                     "end_close", "distributions"}|None,
#                 "nav_note": "NAV history not available from the data provider"}
#              }|None,                    # None for equities
#  "errors": [...], "notes": [...]}
```

### §3.5 `fundamental_score.py` (Agent F5) — pure reducers

Frozen rubric constants live at module top (`COMPANY_WEIGHTS`, `ETF_WEIGHTS`,
`COMPANY_RUBRIC`, `ETF_RUBRIC`). Component score 0–100 via linear
interpolation between frozen thresholds; **missing input ⇒ component excluded
and weights renormalized** (never zero-filled, R8/req. 8).

```python
COMPANY_WEIGHTS = {"financial_health": 0.20, "profitability": 0.20,
                   "growth": 0.15, "valuation": 0.15, "cash_flow": 0.15,
                   "dilution": 0.10, "dividend_sustainability": 0.05}
ETF_WEIGHTS = {"distribution_stability": 0.30, "distribution_growth": 0.20,
               "total_return_proxy": 0.25, "holdings_diversification": 0.15,
               "scale_liquidity": 0.10}

score_company(statements=None, health=None, valuation=None,
              sec=None, dividends=None) -> dict
# {"methodology": "company-v1", "symbol": symbol|None,
#  "total": float|None,        # weighted mean of available components, 0-100;
#                              # None only when zero components available
#  "components": {name: {"score": float|None, "inputs_used": [...],
#                        "missing": [...] }},
#  "weights_used": {...},      # after renormalization
#  "missing_components": [...],
#  "notes": [...]}
# Component inputs (frozen): health→current_ratio, debt_to_equity,
#   interest_coverage, net_debt sign; profitability→net_margin, gross_margin,
#   roe-proxy (net income / equity); growth→revenue_growth, earnings_growth
#   (latest YoY); valuation→pe vs 0/40 anchors, fcf_yield; cash_flow→fcf
#   margin, ocf positivity; dilution→dilution_pct_yoy (negative=good);
#   dividend_sustainability→payout_ratio window + coverage (only when the
#   company pays dividends; absent → excluded).

score_etf(dividends=None, research=None, price_history=None) -> dict
# {"methodology": "etf-v1", ...same shape...}
# distribution_stability→variable_distributions flag + frequency regularity;
# distribution_growth→yoy/cagr; total_return_proxy→etf_extras value;
# holdings_diversification→top-10 concentration + sector-weight max;
# scale_liquidity→total_assets window (funds_data / info).
```

### §3.6 Look-ahead bias rules (R5 — applies to every module)

- Every historical function accepts `as_of` (date or ISO string; default =
  current UTC date). Filtering happens **before** any computation.
- Statements: only periods with `period_end <= as_of`.
- TTM: only complete quarters with `period_end <= as_of`; `< 4` → `None` + note.
- SEC events / insider / guidance scan: `filing_date <= as_of`.
- Earnings surprises: only rows dated `<= as_of`.
- Historical valuation: SEC facts count only from their filing date
  (`filed <= price_date`, first disclosure; restatements never leak back).
  The Yahoo fallback uses the latest period with `period_end <= price_date`
  (documented period-end approximation; the `method` field states which).
- Growth series: YoY pairs of eligible periods only; no future period may
  influence an earlier output (unit test asserts this with a synthetic fixture).

### §3.7 Determinism & labeling (R1/R4)

- No `datetime.now()` inside calculations; `generated_at_utc` / `as_of` are
  labels attached at the boundary. Same inputs ⇒ byte-identical JSON.
- Every series carries period dates; every block carries `source`.

---

## §4 Composer & package shape (parent-owned `company.py`)

```python
company_package(symbol, sections=None, dcf_assumptions=None, as_of=None,
                fetch=None) -> dict
# sections: optional iterable limiting work, e.g. ("statements","health",
#   "valuation","dcf","sec","earnings","dividends","score","research",
#   "sec-deep","historical").
# Default: all. ETFs: statement/earnings fetches still attempted once
# (provider emptiness is the honest signal) unless sections say otherwise.
# {"symbol", "name", "quote_type": "equity"|"etf"|"unknown",
#  "generated_at_utc", "as_of", "source": "yahoo+sec_edgar",
#  "profile": {...},          # research block (company_research)
#  "statements": {...}|None, "health": {...}|None,
#  "valuation": {...}|None, "dcf": {...}|None, "scenarios": {...}|None,
#  "historical": {...}|None,  # historical_valuation(years=5, as_of); None
#                             # for ETFs (note). *Added 2026-12-19 (#6).*
#  "sec": {...}|None,         # filing_intelligence merged with insiders +
#                             # institutional + offerings + risk_factor_diff
#                             # (risk diff only when sections include "sec-deep")
#  "earnings": {...}|None,    # merged with guidance_candidates
#  "dividends": {...}|None, "score": {...}|None,
#  "not_applicable": [section, ...],
#      # *Added 2026-12-19 (SCHD):* ETFs -> ["statements", "health", "dcf",
#      # "historical", "sec", "earnings"]: each None (dcf also nulls
#      # scenarios) with ONE "<section>: not applicable to ETFs — …" note,
#      # never errors; [] for equities. ETF valuation keeps spot + pe with
#      # "pe_basis": "holdings" and "not_applicable" listing the company
#      # multiples (one note instead of one per multiple).
#  "errors": [...], "notes": [...]}
# Each sub-block keeps its own source/errors/notes (R4); package-level
# lists aggregate with "section:" prefixes.

compare_symbols(symbols, fetch=None) -> dict
# 2–4 symbols (strict validation, reuse _symbol pattern):
# {"symbols": [...], "rows": [{symbol, quote_type, score_total, pe, ps, pb,
#    fcf_yield, revenue_growth, revenue_growth_period, net_margin,
#    net_margin_period, dividend_yield, dividend_yield_basis, distribution_
#    stability, not_meaningful: [key, ...], not_applicable: [key, ...]}],
#  "issues": {SYM: {"errors": [...], "notes": [...]}},
#  "errors": [...], "notes": [...]}
# Amended 2026-12-19: rows come from compare_row(company_package(sym)) — the
# company page's package — so the same symbol shows the same values on both
# pages. revenue_growth / net_margin are the latest fiscal year of the annual
# statements (period given as "FY2025"); dividend_yield is the package's
# trailing yield; distribution_stability is null without distributions.
```

---

## §5 API & CLI surface (parent-owned)

### Routes (all `Depends(require_session)`; strict symbol validation; CSP intact)

- `GET /api/company/{symbol}?sections=&dcf_growth=&dcf_discount=&dcf_terminal=&dcf_years=`
  → `company_package` JSON. `ValueError` → 422; provider/data errors → 502
  with the package's `errors` (never a bare stack trace). DCF params override
  `dcf_assumptions` when supplied.
- `GET /api/company/{symbol}/historical?years=N` → `historical_valuation`
  JSON; years 1–10 else 422. *Added 2026-12-19 (blocker #6).*
- `GET /api/compare?symbols=SYM1,SYM2[,SYM3,SYM4]` → `compare_symbols` JSON;
  `> 4` symbols or `< 2` → 422.

### CLI

- `stocklens company SYMBOL [--sections csv] [--dcf-growth X] [--dcf-discount X]
  [--dcf-terminal X] [--dcf-years N] [--json]` — human-readable sectioned
  report + `--json` escape hatch.
- `stocklens company compare SYM1 SYM2 [SYM3] [SYM4] [--json]`.
- `stocklens company historical SYMBOL [--years 1-10] [--json]` — monthly
  P/E, P/S, P/B table (last 24 months) + coverage. *Added 2026-12-19 (#6).*
- `stocklens verify` gains `company_package` composition check (offline,
  synthetic fixtures) alongside `options_intel`.

### Frontend (Agent F6) — `#/company/{symbol}` + `#/compare?symbols=`

Panels (company): overview/research, statements (tables + growth chart,
inline SVG — **no Plotly**, consistent with v0.4), financial health,
valuation + DCF calculator (assumption inputs, live recompute via API),
historical valuation (P/E · P/S · P/B monthly chart, coverage %, partial-history
note below 50%; *added 2026-12-19, #6*),
SEC filings (grouped, source links), earnings (surprises table, calendar,
ratings, targets), dividends (history, growth, composition note, ETF extras),
score (0–100 gauge + component breakdown, methodology label).
Comparison: side-by-side table across selected symbols. Responsive: desktop
grid + Android ≤ 560 px single-column, zero horizontal overflow (structural
DOM checks are the verification method — no image capability on this host).

---

## §6 Acceptance criteria (requirement → evidence)

| # | Requirement | Evidence |
|---|---|---|
| 1 | Statements ann/qtr/TTM + growth + FCF/OCF | `test_fundamentals.py` (synthetic fixtures incl. TTM <4q → None) + live LUNR/AAPL |
| 2 | Health ratios, burn/runway, dilution, distress w/ limitations | `test_fundamentals.py` + live LUNR (burn, runway, dilution) |
| 3 | Multiples + DCF + scenarios + historical | `test_valuation.py` (closed-form hand-checked values, r≤g_t guard, no-lookahead) + live AAPL/MSFT |
| 4 | SEC: filings, Form 4, institutions, offerings, risk diff, links | `test_sec_intel.py` (fixture submissions JSON) + live LUNR/AAPL |
| 5 | Earnings: calendar, surprises, estimates, ratings, targets, guidance scan | `test_earnings_div.py` + live AAPL/LUNR |
| 6 | Dividends: history, growth, payout, coverage, composition, ETF handling | `test_earnings_div.py` + live SCHD (quarterly stable) & YMAX (weekly variable → flag) |
| 7 | Research: business model, backlog/gov signals; segments, concentration and positioning present as None + "deferred to v0.6" note (§8) | `test_fundamentals.py` + `tests/acceptance` (live LUNR/AAPL) |
| 8 | Scoring 0–100, company vs ETF, missing ≠ 0 | `test_fundamental_score.py` (renormalization, exclusion, rubric monotonicity) + live all six instruments |
| 9 | Dashboard: tables/charts/calculator/health/calendars/compare/responsive | integration smoke + structural DOM checks (desktop + 390×844) |
| 10 | Skill extended | `SKILL.md` v0.5.0 section (commands, payload guide, limitations) |
| R1–R12 | Hard rules | reviewer checklist + gates below |

### Gates (all must pass before tag)

1. Offline: `.venv/bin/python -m pytest tests/ -q` — **all green** (base 450 + new).
2. Network: `pytest -m network -q` — all green incl. new v0.5 live tests.
3. `stocklens verify --offline` → PASS (incl. company composition).
4. Integration smoke on a temp server (never the 8730 service): company +
   compare routes, auth required, DCF params, 422/502 paths.
5. Mobile structural regression at 390×844: `#/company/{symbol}` + `#/compare`,
   zero horizontal overflow, all panels render.
6. Independent review dispatched **after** integration; all major + significant
   minor findings fixed with regression tests before the tag.
7. `SKILL.md` + `docs/` updated; `__version__ = "0.5.0"`; version-bump re-run.
8. Commit (explicit paths, message via `scratch/commit_msg_v05.txt`, `***`
   scan 0) → annotated tag `v0.5.0` → `git describe --tags` = `v0.5.0`.

---

## §7 Verification instruments (probed 2026-12-18)

| Symbol | Type | Expected v0.5 behavior |
|---|---|---|
| LUNR | equity | Growth series (7 qtrs), FCF, burn/runway, share-count dilution history, backlog/government-contract filing signals, no dividends → dividend block None + note |
| SCHD | ETF | Statements/earnings None + note; quarterly stable distributions; payout N/A; funds_data holdings/sector weights; ETF score; yield-unit normalization (2.98% not 0.0298) |
| YMAX | ETF | Weekly variable distributions → `variable_distributions: true`; composition unknown + note; total_return_proxy labelled proxy; category "Derivative Income" |
| VTI | ETF | Quarterly stable distributions; ETF score; broad-market sector weights |
| AAPL | equity | Full pipeline: statements (Sep FY), DCF + scenarios, historical multiples, surprises, ratings, targets, institutional holders |
| MSFT | equity | Same as AAPL; compare AAPL vs MSFT renders side-by-side |

---

## §8 Out of scope (recorded, not deferred silently)

- Alert conditions on fundamental data (no v5 alert grammar this release).
- Parsed guidance numbers from 8-K text (links-only `guidance_candidates`).
- NAV history / ROC classification from fund documents (provider limitation;
  noted in payloads).
- **Deferred to v0.6** (amended 2026-12-19, requirement 7): revenue
  segments, customer concentration and competitive positioning. They need
  primary-filing parsing (XBRL segment dimensions / concentration-risk
  footnotes) and a peer-ranking provider. v0.5 keeps the keys in
  `company_research` as None + a "deferred to v0.6" note; `/api/compare`
  covers side-by-side comparison in the meantime.
- DCF sensitivity grids (single-point scenarios only).
- Caching layer for Yahoo responses (budget rules instead).

## §9 Owner blockers (tracked separately, do not block unblocked work)

1. `stocklens-dashboard.service` (8730) still runs pre-v0.4 code; restart
   needs an owner-approvable turn.
2. Tailscale absent on host — authenticated remote/mobile access unverifiable
   locally.
3. No image-input capability — visual verification limited to structural DOM
   metrics.