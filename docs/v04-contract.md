# StockLens v0.4 — Options Intelligence (FROZEN CONTRACT)

Status: frozen for implementation. This document is the source of truth for the
v0.4 API. Where code and this contract disagree, the contract wins.
Gate: v0.3 must be committed + tagged `v0.3.0` before v0.4 implementation begins.

## 0. Ground rules (carry over from v0.2/v0.3, extended)

1. **Never fabricate.** Missing Greeks, probabilities, IV, OI or activity data
   come back as `None` + an explicit `note`/`errors` entry. No estimates passed
   off as data.
2. **Data classification on every block.** Each top-level payload block carries
   `data_class` ∈ `live | delayed | historical | calculated` plus `source`:
   - Yahoo options quotes/IV/OI/volume → `delayed` (source `yahoo`, up to 15 min).
   - Greeks, probabilities, expected move, max pain, skew, liquidity score,
     payoffs → `calculated` (source `computed`, from the inputs named in the block).
   - IV history snapshots → `historical` (source `local-snapshots`).
3. **Read-only.** No order placement, routing or execution anywhere. Strategy
   payoff visualization is analysis only.
4. **Deterministic math.** Closed-form Black-Scholes (already in `options.py`),
   no randomness, no LLM in the compute path.
5. **Existing functionality and security protections are preserved**: auth on
   every `/api/*` route, symbol validation, throttle, security headers,
   `require_session` on all new routes.
6. **Verification instruments**: LUNR primary; SPY and SCHD secondary
   (whichever have listed options on the verification date). Live checks run
   against Yahoo (delayed) and must carry source labels.

## 1. Provider limitations (documented, non-negotiable)

- Yahoo provides **no Greeks** → all Greeks are Black-Scholes `calculated` from
  provider IV; if IV is invalid (outside 0.01–5.0, per `options.ASSUMPTIONS`),
  Greeks are `None`, never guessed.
- Yahoo provides **no IV history** → `iv_history` is a **local snapshot log**
  (`data/iv_snapshots/{SYMBOL}.jsonl`): every successful chain fetch appends
  `{ts_utc, expiry, atm_strike, atm_iv_call, atm_iv_put}`. Empty log → explicit
  note "no snapshots collected yet". Never backfill or synthesize history.
- **Open interest updates once daily** (post-settlement) → intraday OI is
  stale-by-design; labeled in payload notes.
- **No per-contract historical volume** → unusual activity is ratio-based
  (volume vs OI, volume vs chain median), not vs the contract's own history.
- Quotes are **delayed**; expiration calendars come from the provider list
  (no guarantee of completeness for far-dated/LEAPS).
- American-style exercise approximated by European BS (already documented in
  `options.ASSUMPTIONS`).

## 2. Module ownership (strict — one owner per file)

| File | Owner |
|---|---|
| `stocklens/options_intel.py` (new), `tests/test_options_intel.py` (new) | Agent A |
| `web/static/app.js`, `web/static/style.css`, `web/static/index.html` | Agent C |
| `stocklens/alerts.py`, `stocklens/web/app.py`, `stocklens/cli.py`, `tests/test_options_api.py`, `docs/v04-contract.md`, version bump, `SKILL.md` | Parent agent (integration) |
| `stocklens/options.py`, `stocklens/data.py`, everything else | **nobody — read-only for agents** |

Agent A and Agent C work from the frozen shapes below in parallel. The parent
integrates (alerts grammar, routes, CLI, skill) and runs the independent review.

## 3. Agent A — `stocklens/options_intel.py`

Pure computation over `options.fetch_chain` payloads + injectable fetch
(`fetch=None` default → `options.fetch_chain`). All functions deterministic,
all outputs carry `classification` (`"measured"` for provider data,
`"calculated"` for model outputs) and degrade with `note` instead of raising
on missing data.

### 3.1 `unusual_activity(chain, vol_oi_min=3.0, vol_zscore_min=2.0, min_volume=100) -> dict`

Ratio-based UOA detection over one expiry's contracts:
- `vol_oi_ratio = volume / open_interest` per contract (OI>0 required; OI=0 +
  large volume is itself flagged as `new_position`).
- Volume vs chain median per type (z-score-ish: `volume / median_volume`).
- Event dict: `{contract_symbol, type, strike, expiry, volume, open_interest,
  vol_oi_ratio, vs_median, flags: [..], ts_utc}`; `flags` ⊆
  `{high_vol_oi, new_position, above_median_volume}`.
- Empty chain / no volume data → `{"events": [], "note": ...}`.
- Thresholds are parameters with the defaults above; the payload echoes them.

### 3.2 `max_pain(chain) -> dict`

Total pain = Σ over all contracts of OI × intrinsic value at expiry for each
candidate strike; max-pain strike = strike minimizing total pain.
Returns `{"strike", "total_pain", "pain_curve": [{"strike", "pain"}], "note"}`;
`None` strike + note when no OI data. `calculated`.

### 3.3 `liquidity_score(chain) -> dict`

Chain-level 0–100 composite (weights documented in module docstring):
- `quote_coverage` (30): share of strikes with both bid+ask present/positive.
- `spread_tightness` (30): 1 − median(spread/mid) clamped, valid mids only.
- `volume_share` (20): total volume / (total volume + total OI) — activity.
- `oi_depth` (20): log-scaled total OI (cap at 500k contracts → 1.0).
Returns `{"score", "grade": "excellent|good|fair|poor|illiquid",
"components": {...}, "note"}`; any component unavailable → excluded from the
weighted mean with renormalized weights + note (never padded with zeros
silently). Per-contract `spread_pct` stays in the chain itself.

### 3.4 `iv_skew(chain) -> dict` and `term_structure(chains_by_expiry) -> dict`

- Skew at the selected expiry: contracts bucketed by moneyness
  (`moneyness = strike/spot`): `<<OTM put, OTM put, ATM, OTM call, >>OTM call`
  (bucket edges at ±2.5%/±10% from spot, documented). Per bucket: mean valid
  IV, n. `slope` = (OTM put IV − OTM call IV) in vol points when both exist.
  Missing buckets → `None` + note. `calculated` from provider IV.
- Term structure: ATM IV per expiry (nearest-valid-IV-to-spot per expiry),
  `{"points": [{"expiry", "dte", "atm_iv"}], "contango|backwardation": bool|None,
  "note"}`. Needs ≥2 expiries → else note.

### 3.5 `probabilities(chain) -> dict`

Lognormal ITM probabilities (same math as `options.black_scholes` `prob_itm`):
- Per strike with valid IV: `{"strike", "type", "prob_itm"}`.
- Summary bands at ±1σ, ±2σ of the lognormal distribution over T:
  `{"sigma_1": {"low", "high"}, "sigma_2": {...}, "assumptions": "<text>"}`
  where σ = spot·IV_atm·√T. Assumptions text MUST state: lognormal returns,
  constant IV = provider ATM IV, no jumps/dividends, T to selected expiry.
- No valid IV → `None` values + note. `calculated`.

### 3.6 `expiration_calendar(symbol, fetch=None) -> dict`

From the provider expiry list: `{"expirations": [{"expiry", "dte", "cadence":
"weekly|monthly|quarterly|leap"}], "nearest": <first>, "note"}`. Cadence:
third Friday of a month → `monthly` (quarterly if Mar/Jun/Sep/Dec, leap if Jan
of a leap year), else `weekly`. `delayed` (provider list).

### 3.7 `iv_snapshot_log(symbol) -> dict` and `record_iv_snapshot(chain, path=None) -> None`

- Log file `data/iv_snapshots/{SYMBOL}.jsonl`, one JSON object per line
  (fields in §1). `record_iv_snapshot` appends on every successful fetch
  (called from `options_package`, idempotent per expiry per day — one snapshot
  per symbol+expiry+UTC-date, latest wins on re-run).
- `iv_snapshot_log` returns `{"snapshots": [...], "count", "note"}`; empty →
  note "no snapshots collected yet (log starts empty; history accrues from
  first collection)". `historical` / `local-snapshots`. Write failures degrade
  to a note, never fatal.

### 3.8 `payoff(legs, spot, contracts=None) -> dict` and `standard_payoffs(symbol) -> list[dict]`

- `legs`: `[{"side": "long|short", "type": "call|put|stock", "strike": float|None,
  "qty": int, "premium": float|None}]` (premium = per-share paid/received;
  `None` → payoff NOT computed: `points: []`, metrics `None`, flagged
  `premium_missing` — never treated as 0. *Amended 2026-12-19 (owner audit
  fix #6); previously intrinsic-only.*)
- Payoff on a strike grid spanning the legs (documented grid: min/max strikes
  ±20%, ≥81 points): `{"points": [{"spot", "pnl"}], "max_profit", "max_loss",
  "breakevens": [...], "net_premium", "premium_missing": bool, "note"}`.
  `max_profit/max_loss` = `None` + note when unbounded (e.g. naked calls) —
  never `Infinity` in JSON.
- `standard_payoffs`: `long_call`, `long_put`, `covered_call`,
  `bull_call_spread`, `bear_put_spread`, `long_straddle`, `long_strangle`,
  `iron_condor` — built from the chain's ATM strikes + mid premiums when
  available; a strategy with any missing premium is skipped (`payoff: None`
  + note). *Amended 2026-12-19 (owner audit fix #6).*
- `render_payoff_html(payoff, symbol, path=None) -> str|None`: self-contained
  HTML (inline JS chart — no CDN), writes to `charts/`, returns path; failure
  → note, never fatal. Read-only analysis output.

### 3.9 `options_package(symbol, expiry=None, include_payoffs=True, fetch=None) -> dict`

Assembles everything for the API/CLI/dashboard. **Frozen payload:**

```python
{
  "symbol": str, "generated_at_utc": str,
  "source": "yahoo", "data_class": "delayed",
  "spot": float | None, "quote_as_of_utc": str | None,
  "selected_expiry": str | None,
  "calendar": {...3.6...},                       # data_class delayed
  "chain": {...options.fetch_chain output...},   # quotes delayed; greeks calculated
  "analysis": {
    "put_call": {...},            # from options.analyze_chain
    "expected_move": {...},       # analyze_chain + iv range low/high = spot∓move
    "max_pain": {...3.2...},
    "liquidity": {...3.3...},
    "unusual_activity": {...3.1...},
    "iv_skew": {...3.4...},
    "term_structure": {...3.4...},   # only when ≥2 expiries fetched
    "probabilities": {...3.5...},
  },
  "iv_history": {...3.7...},      # data_class historical
  "payoffs": [...] | None,        # 3.8, None when include_payoffs=False
  "errors": [...], "notes": [...],
  "assumptions": {...subset of options.ASSUMPTIONS...},
  "classification_legend": {...},
}
```

`term_structure` requires fetching the next 2–3 expiries beyond the selected
one (bounded: ≤3 extra chain fetches; failures → note in `errors`, block
degrades). `record_iv_snapshot` is called for the selected expiry on success.

## 4. Parent integration (after Agents A+C deliver)

### 4.1 Alerts grammar extension (`stocklens/alerts.py`)

New v0.4 condition kinds (bare + `KIND:SYM[:PARAM]` spec forms, same parsing
rules as v0.3):
- `pcr_above:SYM:N`, `pcr_below:SYM:N` — put/call **volume** ratio (nearest
  expiry with data) vs N.
- `atm_iv_above:SYM:N`, `atm_iv_below:SYM:N` — ATM implied vol in **percent**
  (e.g. 45 = 45%) vs N.
- `uoa:SYM` — ≥1 unusual-activity event on the nearest expiry (module
  defaults for thresholds).
Evaluation reuses `options_intel` on fresh fetches; per-condition errors are
recorded, never fatal (same isolation as v0.3 `_evaluate_v3`).

### 4.2 Web routes (`stocklens/web/app.py`, all `Depends(require_session)`)

- `GET /api/options/{symbol}` — query: `expiry: str|None`,
  `payoffs: bool = True`. Strict `_symbol()` validation. Response =
  `options_package`. Provider-budgeted (up to 4 chain fetches with term
  structure) — documented in the route docstring.
- `GET /api/options/{symbol}/payoff` — query: `strategy: str` (one of the 8
  standard names), `expiry: str|None`. Response = `{"payoff": {...},
  "html_path": str|None, "symbol", "generated_at_utc"}`; unknown strategy →
  400 `_err`.
- `_alert_row` unchanged (param column already exists from v0.3).

### 4.3 CLI (`stocklens/cli.py`)

- `stocklens options SYMBOL [--expiry E] [--no-payoffs] [--json]` — human
  summary (spot, expiry, PCR, expected move, max pain, liquidity grade, UOA
  count, ATM IV) or full package JSON.
- `stocklens options payoff SYMBOL --strategy NAME [--expiry E]` — payoff
  table + HTML path.
- `stocklens options calendar SYMBOL` — expiration calendar.
- Exit codes: 0 ok, 2 bad input/symbol, matching v0.3 conventions.

### 4.4 Skill integration

Update `~/.hermes/profiles/recipe/skills/productivity/stock-analyst/SKILL.md`:
version → 0.4.0, new command-map rows (options, options payoff, options
calendar), new alert conditions, workflow section "Options questions"
(relay `data_class` labels; delayed quotes; no trade execution ever).
Also update `docs/` in-repo if the contract requires (v0.4 section in
PROJECT docs if present).

### 4.5 Version + tag

`stocklens/__init__.py` `__version__` → `0.4.0` after the full suite
(offline + network) is green and review findings resolved. Tag `v0.4.0`.

## 5. Agent C — dashboard `#/options/{symbol}` view

Build against the frozen §3.9 payload (identical shape whether or not Agent A
has landed — degrade on missing blocks). Panels:
1. Header: symbol, spot, data-class badge (`delayed · yahoo`), selected expiry
   selector (from `calendar.expirations`, DTE labels), as-of timestamp.
2. Chain table: strike | call (bid/ask/mid, IV, Δ, volume, OI) | put (...) —
   sortable by strike; ATM row highlighted; greeks columns labeled
   `calculated`; unavailable values render `n/a` (never 0).
3. Put/call ratio gauges (volume + OI) with `calculated` label.
4. Expected move panel: straddle method + IV method, ±range, DTE.
5. Max pain panel: strike + pain curve (inline chart).
6. Liquidity score gauge + component breakdown.
7. Unusual activity list (flags as badges; empty → explicit "none detected").
8. IV skew chart (by moneyness) + term structure chart (ATM IV vs DTE).
9. Probability bands (±1σ/±2σ) with assumptions tooltip/footnote.
10. Payoff visualizer: strategy dropdown (8 standard), Plotly-free inline
    chart of the payoff line, breakevens marked; `premium_missing` warning.
11. IV history sparkline (from `iv_history.snapshots`; empty → note).
12. Expiration calendar strip.
Every panel shows its classification label + degrades gracefully (block
`None`/missing → "unavailable + reason" state). Payload `errors`/`notes`
visible. Mobile-first: panels stack at narrow widths; chain table scrolls
horizontally. Reuse existing SPA conventions (hash router, fetch helper, CSS
variables). No backend file may be touched.

## 6. Acceptance criteria (all must pass before tag v0.4.0)

| # | Criterion | Verified by |
|---|---|---|
| 1 | Chain retrieval + expiry selection (incl. expired-today skip) | existing `test_options.py` + LUNR network test |
| 2 | Volume/OI/bid-ask per contract | `test_options_intel.py` + live LUNR/SPY/SCHD |
| 3 | Greeks + IV, `calculated` labeled, `None` when IV invalid | unit tests (valid/invalid IV paths) |
| 4 | PCR volume + OI, `None` on zero denominator | unit + live |
| 5 | UOA detection with documented thresholds, ratio-based | unit tests (synthetic chains) |
| 6 | Expected move: straddle + IV methods, range | unit + live |
| 7 | Max pain with pain curve, `None` without OI | unit tests (hand-computed) |
| 8 | Probabilities with documented assumptions text | unit tests (lognormal sanity) |
| 9 | Liquidity score 0–100 + grades + renormalized degradation | unit tests |
| 10 | IV skew + term structure (contango/backwardation) | unit + live |
| 11 | IV history = local snapshot log, empty-state note, no synthesis | unit tests (tmp dir) |
| 12 | Expiration calendar with cadence + DTE | unit + live |
| 13 | `#/options/{symbol}` view, mobile-stacks, all panels classified | structural browser verification |
| 14 | Options alerts (pcr/atm_iv/uoa) fire + cooldown + history | unit tests with injectable fetch |
| 15 | SKILL.md updated (commands, conditions, workflows, 0.4.0) | manual diff review |
| 16 | Combined technical + options: `/api/ta` + `/api/options` both live; report/CLI can combine | integration test + live smoke |
| 17 | Payoff visualization, 8 strategies, no execution, unbounded → None | unit + HTML output check |

Plus: full regression (`pytest tests/ -q`), network suite (`-m network`),
`verify --offline` PASS, dashboard restart drill, backup drill still green,
all nine security regression tests green, no `***` corruption in tree.

## 7. Review protocol

- Implementation agents self-verify (syntax + unit tests they own).
- Parent independently reviews every changed file against this contract
  (no self-review acceptance).
- A dedicated **review subagent** (no file ownership) audits the diff for:
  fabrication risks, security regressions, contract deviations, test gaps.
  Its findings are resolved before commit/tag.