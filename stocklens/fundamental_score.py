"""Fundamental scoring — the frozen 0–100 rubric of contract §3.5 (v0.5.0).

Pure reducers over the dict shapes frozen in the contract (§3.1 fundamentals
blocks, §3.2 valuation block, §3.4 dividend/ETF block). ZERO network access,
zero yfinance, zero SEC imports: deterministic math only (hard rule R1 — no
RNG, no wall clock; timestamps never enter a calculation).

Design rules (contract §3.5 + owner directive):

* Component scores are 0–100 via piecewise-linear interpolation between the
  frozen thresholds in COMPANY_RUBRIC / ETF_RUBRIC below. Sub-inputs inside a
  component are equally weighted; a component score is the arithmetic mean of
  its *available* sub-scores.
* **Missing data never becomes zero.** A sub-input that is absent, None,
  non-numeric or non-finite is dropped from its component's mean (and listed
  in that component's ``missing`` list). A component with zero available
  sub-inputs is EXCLUDED entirely: it appears in ``missing`` /
  ``missing_components``, never in ``components``, and its weight is removed
  before ``weights_used`` is renormalized to sum to 1.0 (within 1e-9).
  ``total`` is None only when zero components are scoreable.
* ``dividend_sustainability`` is excluded automatically when the dividends
  block is None/empty (the company pays no dividends in v0.5 data).
* Custom ``weights`` dicts are validated: unknown keys, bools, non-numeric,
  non-finite or negative values raise ValueError. Custom weights MERGE over
  the frozen defaults (unspecified components keep their default weight);
  ``weights_used`` is always renormalized over the scoreable components.
  Degenerate case: if every scoreable component carries weight 0, equal
  weights are used over the scoreable components (a note is added).
* Output is a superset of both the dispatch shape and the contract shape:
  ``total``, flat ``components`` {name: 0–100}, ``weights_used``, ``missing``,
  ``rubric_version`` (dispatch) plus ``methodology``, ``symbol``,
  ``component_details`` (the contract's per-component
  {score, inputs_used, missing} records), ``missing_components`` and
  ``notes`` (contract). Scores/total are unrounded floats; consumers format
  for display. Identical inputs produce identical output dicts (byte-identical
  JSON with sort_keys).

Call forms (both supported; keywords are unambiguous):

    score_company(fundamentals, valuation, dividends=None, weights=None)
        # dispatch form; ``fundamentals`` may be a merged block containing
        # nested "statements"/"health"/"research" dicts, or a single
        # §3.1 statements/health block (shape-sniffed).
    score_company(statements=..., health=..., valuation=..., sec=...,
                  dividends=..., weights=None)
        # contract §3.5 form. ``sec`` is accepted for signature compatibility
        # only — the frozen v0.5 rubric has no SEC-derived component.
        # Contract-style positional calls (statements, health, valuation,
        # sec, dividends) are rescued by shape-sniffing; 5+ positional
        # arguments are not supported by this signature.

    score_etf(etf_block, weights=None)
        # dispatch form; ``etf_block`` is the funds_data-derived block
        # (top-level or nested "dividends"/"etf_extras" keys).
    score_etf(dividends=..., research=..., price_history=None, weights=None)
        # contract §3.5 form. ``research``/``price_history`` are accepted for
        # signature compatibility; only an explicit "total_return_proxy" key
        # inside them is probed (the contract sources that value from
        # etf_extras). A non-weights second positional argument (contract
        # positional form) is treated as a data block, not weights.

Unit conventions (frozen here; the contract labels pct fields "pct"):
  * fields named/typed "pct" (margins, revenue/earnings growth,
    dilution_pct_yoy, dividend yoy/cagr) are PERCENT
    numbers (12.5 == 12.5%);
  * total_return_proxy is a FRACTION over the available window
    (rubric lo=-0.20 / hi=0.40; labelled proxy, not NAV);
  * ratios (current_ratio, quick_ratio, debt_to_equity, interest_coverage,
    fcf_yield, fcf margin, payout_ratio, coverage) are native ratios;
  * roe_proxy = net income / equity (native ratio);
  * top_holdings "pct" and sector_weightings values are percent-normalized
    when their sum/max exceeds 1.5 (funds_data emits fractions, some
    providers emit percent) — the normalization is deterministic and noted.
"""

from __future__ import annotations

import math

RUBRIC_VERSION = "v0.5"
METHODOLOGY_COMPANY = "company-v1"
METHODOLOGY_ETF = "etf-v1"

# --------------------------------------------------------------------------
# Frozen rubric constants (contract §3.5). Weights sum to 1.0 exactly.
# --------------------------------------------------------------------------

COMPANY_WEIGHTS = {
    "financial_health": 0.20,
    "profitability": 0.20,
    "growth": 0.15,
    "valuation": 0.15,
    "cash_flow": 0.15,
    "dilution": 0.10,
    "dividend_sustainability": 0.05,
}

ETF_WEIGHTS = {
    "distribution_stability": 0.30,
    "distribution_growth": 0.20,
    "total_return_proxy": 0.25,
    "holdings_diversification": 0.15,
    "scale_liquidity": 0.10,
}

# Sub-input bands. "linear" clamps outside [lo, hi]; "better" is "high" or
# "low". "piecewise" interpolates through (x, score) points, clamped at the
# ends. "binary" maps a sign test to 100/0. "flag" maps a bool to scores.
# "category" maps a string to a score (unmapped strings are missing).
# "log10" applies the linear band to log10(x) (x must be > 0).
# "pe" is the contract's frozen pe-vs-0/40-anchors band: pe<=0 (losses /
# undefined earnings) scores 0 — a loss-making company is not "cheap";
# 0<pe<40 scores linearly 100->0; pe>=40 scores 0.
COMPANY_RUBRIC = {
    "financial_health": {
        "current_ratio": {"kind": "linear", "lo": 0.5, "hi": 2.0,
                          "better": "high"},
        "debt_to_equity": {"kind": "linear", "lo": 0.5, "hi": 3.0,
                           "better": "low"},
        "interest_coverage": {"kind": "linear", "lo": 1.0, "hi": 10.0,
                              "better": "high"},
        "net_debt_sign": {"kind": "binary", "rule": "nonpositive"},
        "cash_runway_quarters": {"kind": "linear", "lo": 0.0, "hi": 8.0,
                                 "better": "high"},
    },
    "profitability": {
        "net_margin": {"kind": "linear", "lo": -10.0, "hi": 25.0,
                       "better": "high"},
        "gross_margin": {"kind": "linear", "lo": 10.0, "hi": 60.0,
                         "better": "high"},
        "roe_proxy": {"kind": "linear", "lo": 0.0, "hi": 0.25,
                      "better": "high"},
        "net_margin_trend_pp": {"kind": "linear", "lo": -5.0, "hi": 5.0,
                                "better": "high"},
    },
    "growth": {
        "revenue_growth": {"kind": "linear", "lo": -20.0, "hi": 20.0,
                           "better": "high"},
        "earnings_growth": {"kind": "linear", "lo": -30.0, "hi": 30.0,
                            "better": "high"},
    },
    "valuation": {
        "pe": {"kind": "pe", "low_anchor": 0.0, "high_anchor": 40.0},
        "fcf_yield": {"kind": "linear", "lo": 0.0, "hi": 0.10,
                      "better": "high"},
    },
    "cash_flow": {
        "fcf_margin": {"kind": "linear", "lo": -0.20, "hi": 0.25,
                       "better": "high"},
        "ocf_positive": {"kind": "binary", "rule": "positive"},
    },
    "dilution": {
        "dilution_pct_yoy": {"kind": "linear", "lo": -5.0, "hi": 10.0,
                             "better": "low"},
    },
    "dividend_sustainability": {
        # payout window: 0.20–0.70 is the sustainable band (100); ramps to
        # 50 at payout 0 and to 0 at payout 1.0; beyond 1.0 stays 0.
        "payout_ratio": {"kind": "piecewise",
                         "points": [(0.0, 50.0), (0.20, 100.0),
                                    (0.70, 100.0), (1.00, 0.0)]},
        # coverage = TTM FCF / TTM dividends paid (dollars): <0.5x uncovered (0),
        # 1.5x+ fully covered (100).
        "coverage": {"kind": "linear", "lo": 0.5, "hi": 1.5,
                     "better": "high"},
    },
}

ETF_RUBRIC = {
    "distribution_stability": {
        # variable flag: stable (False) -> 100, variable (True) -> 50.
        "variable_flag": {"kind": "flag", "false_score": 100.0,
                          "true_score": 50.0},
        # frequency regularity (frozen category scores; unmapped -> missing):
        "frequency": {"kind": "category",
                      "map": {"quarterly": 100.0, "monthly": 85.0,
                              "weekly": 70.0, "annual": 60.0,
                              "irregular": 0.0}},
    },
    "distribution_growth": {
        "yoy_latest": {"kind": "linear", "lo": -10.0, "hi": 15.0,
                       "better": "high"},
        "cagr": {"kind": "linear", "lo": -10.0, "hi": 15.0,
                 "better": "high"},
    },
    "total_return_proxy": {
        # fraction over the available window (labelled proxy, not NAV):
        "total_return_proxy": {"kind": "linear", "lo": -0.20, "hi": 0.40,
                               "better": "high"},
    },
    "holdings_diversification": {
        # top-10 concentration (fraction of assets): <=15% -> 100,
        # >=70% -> 0. Sector-weight max: <=20% -> 100, >=60% -> 0.
        "top10_concentration": {"kind": "linear", "lo": 0.15, "hi": 0.70,
                                "better": "low"},
        "sector_weight_max": {"kind": "linear", "lo": 0.20, "hi": 0.60,
                              "better": "low"},
    },
    "scale_liquidity": {
        # total assets (USD), banded on log10: <=1e8 -> 0, >=1e10 -> 100.
        "total_assets": {"kind": "log10", "lo": 8.0, "hi": 10.0,
                         "better": "high"},
    },
}

_UNITS_NOTE = ("units: pct-labelled fields (margins, growth, dilution, "
               "distribution yoy/cagr) are percent numbers; "
               "total_return_proxy is a fraction over the available window; "
               "ratios are native; weights renormalized over "
               "scoreable components")

_PROXY_NOTE = ("total_return_proxy is a price-change + distributions proxy "
               "over the available window, not NAV (contract §3.4)")


# --------------------------------------------------------------------------
# Numeric helpers (all deterministic; no clock, no RNG)
# --------------------------------------------------------------------------

def _num(value):
    """Coerce to a finite float, else None. Bools are NOT numbers here."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    return None


def _latest_is_nm(derived: dict, growth_nm: dict, key: str) -> bool:
    """True when the latest period of a growth series is flagged n/m."""
    series = derived.get(key)
    if not isinstance(series, dict) or not series:
        return False
    return max(series, key=str) in set(growth_nm.get(key) or ())


def _latest_growth(derived: dict, growth_nm: dict, key: str):
    """Latest growth value; None (input excluded) when the LATEST period is
    n/m — never an older period's growth standing in for it."""
    if _latest_is_nm(derived, growth_nm, key):
        return None
    return _series_latest(derived.get(key))


def _series_latest(series):
    """Latest non-None numeric value of a {period: value} series.

    Period keys sort as strings (ISO dates / years sort chronologically).
    Falls back to earlier periods when the latest is None — the latest
    *available* data point, never a fabricated one. Scalars pass through.
    """
    if series is None:
        return None
    if isinstance(series, dict):
        best = None
        for key in sorted(series.keys(), key=str):
            v = _num(series[key])
            if v is not None:
                best = v
        return best
    return _num(series)


def _series_trend_pp(series):
    """Latest minus earliest non-None value of a {period: pct} series.

    Returns None when fewer than two points are available.
    """
    if not isinstance(series, dict):
        return None
    vals = []
    for key in sorted(series.keys(), key=str):
        v = _num(series[key])
        if v is not None:
            vals.append(v)
    if len(vals) < 2:
        return None
    return vals[-1] - vals[0]


def _probe(pool, key):
    """First non-None value of ``key`` across an ordered list of dicts."""
    for d in pool:
        if isinstance(d, dict) and key in d and d[key] is not None:
            return d[key]
    return None


def _frame_latest(frame, candidates):
    """Latest value of a yfinance-style row in a transposed frame.

    ``frame`` maps row name -> {period: value}. Candidates are matched
    case-insensitively: exact match first (across all candidates), then
    substring (first match wins) — the §3.1 alias rule.
    """
    if not isinstance(frame, dict):
        return None
    lowered = {str(k).lower(): k for k in frame}
    for cand in candidates:
        cl = cand.lower()
        if cl in lowered:
            v = _series_latest(frame[lowered[cl]])
            if v is not None:
                return v
    for cand in candidates:
        cl = cand.lower()
        for lk, orig in lowered.items():
            if cl in lk:
                v = _series_latest(frame[orig])
                if v is not None:
                    return v
    return None


REVENUE_ROWS = ["Total Revenue", "Revenue"]
NET_INCOME_ROWS = ["Net Income", "Net Income Common Stockholders"]
EQUITY_ROWS = ["Stockholders Equity", "Total Stockholder Equity",
               "Common Stock Equity", "Common Equity",
               "Total Equity Gross Minority Interest", "Total Equity"]
OCF_ROWS = ["Operating Cash Flow",
            "Cash Flow From Continuing Operating Activities"]
FCF_ROWS = ["Free Cash Flow"]


# --------------------------------------------------------------------------
# Band evaluation
# --------------------------------------------------------------------------

def _eval_linear(value, lo, hi, better):
    if hi == lo:
        return 100.0 if (value >= lo if better == "high" else value <= lo) \
            else 0.0
    if better == "high":
        t = (value - lo) / (hi - lo)
    else:
        t = (hi - value) / (hi - lo)
    return 100.0 * min(1.0, max(0.0, t))


def _eval_piecewise(value, points):
    if value <= points[0][0]:
        return float(points[0][1])
    if value >= points[-1][0]:
        return float(points[-1][1])
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= value <= x1:
            if x1 == x0:
                return float(y0)
            return y0 + (y1 - y0) * (value - x0) / (x1 - x0)
    return float(points[-1][1])


def _eval_subinput(spec, value):
    """Score one sub-input. Returns None when the input is missing/invalid
    (missing != zero: the caller drops it from the component mean)."""
    if value is None:
        return None
    kind = spec["kind"]
    if kind == "linear":
        v = _num(value)
        if v is None:
            return None
        return _eval_linear(v, float(spec["lo"]), float(spec["hi"]),
                            spec["better"])
    if kind == "piecewise":
        v = _num(value)
        if v is None:
            return None
        return _eval_piecewise(v, spec["points"])
    if kind == "binary":
        v = _num(value)
        if v is None:
            return None
        if spec["rule"] == "positive":
            return 100.0 if v > 0 else 0.0
        if spec["rule"] == "nonpositive":
            return 100.0 if v <= 0 else 0.0
        raise ValueError(f"unknown binary rule: {spec['rule']!r}")
    if kind == "flag":
        if not isinstance(value, bool):
            return None
        return float(spec["false_score"] if not value
                     else spec["true_score"])
    if kind == "category":
        if not isinstance(value, str):
            return None
        return spec["map"].get(value.strip().lower())
    if kind == "log10":
        v = _num(value)
        if v is None or v <= 0:
            return None
        return _eval_linear(math.log10(v), float(spec["lo"]),
                            float(spec["hi"]), spec["better"])
    if kind == "pe":
        v = _num(value)
        if v is None:
            return None
        low = float(spec["low_anchor"])
        high = float(spec["high_anchor"])
        if v <= low:
            # losses / undefined earnings are not "cheap": worst score.
            return 0.0
        if v >= high:
            return 0.0
        return 100.0 * (high - v) / (high - low)
    raise ValueError(f"unknown rubric kind: {kind!r}")


def _score_component(rubric_component, values):
    """Score one component from its raw sub-input values.

    Returns (score|None, inputs_used, inputs_missing). score is None when no
    sub-input is available — the component is then EXCLUDED (never 0).
    """
    used, missing, scores = [], [], {}
    for name, spec in rubric_component.items():
        s = _eval_subinput(spec, values.get(name))
        if s is None:
            missing.append(name)
        else:
            used.append(name)
            scores[name] = s
    if not used:
        return None, [], missing
    return sum(scores.values()) / len(scores), used, missing


# --------------------------------------------------------------------------
# Weight validation
# --------------------------------------------------------------------------

def _validate_weights(custom, defaults, methodology):
    """Merge a custom weights dict over frozen defaults, strictly validated.

    ValueError on: non-mapping, unknown keys, bool/non-numeric values,
    non-finite values, negative values. Empty dict == defaults.
    """
    if custom is None:
        return dict(defaults)
    if not isinstance(custom, dict):
        raise ValueError(
            f"{methodology} weights must be a dict, got "
            f"{type(custom).__name__}")
    if not custom:
        return dict(defaults)
    out = dict(defaults)
    for key, value in custom.items():
        if key not in defaults:
            raise ValueError(
                f"{methodology} weights: unknown component {key!r}; "
                f"valid components: {sorted(defaults)}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"{methodology} weights: {key!r} must be a number, got "
                f"{type(value).__name__}")
        f = float(value)
        if not math.isfinite(f):
            raise ValueError(f"{methodology} weights: {key!r} must be finite")
        if f < 0:
            raise ValueError(f"{methodology} weights: {key!r} must be >= 0")
        out[key] = f
    return out


def _is_weights_mapping(d, defaults):
    """True when ``d`` is a strictly valid weights mapping for ``defaults``
    (non-empty dict, all keys known, all values finite non-negative
    numbers). Used to disambiguate contract-positional calls."""
    return (isinstance(d, dict) and bool(d)
            and all(k in defaults for k in d)
            and all(isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and math.isfinite(float(v)) and float(v) >= 0
                    for v in d.values()))


# --------------------------------------------------------------------------
# Input shape resolution (tolerant, deterministic, no fabrication)
# --------------------------------------------------------------------------

_HEALTH_KEYS = {"current_ratio", "quick_ratio", "debt_to_equity",
                "interest_coverage", "net_debt", "cash_burn_quarterly",
                "cash_runway_quarters", "profitability_trends",
                "share_count_history", "dilution_pct_yoy", "distress",
                "as_of_period", "cash_and_equivalents", "total_debt"}
_STMT_KEYS = {"periods", "income", "balance_sheet", "cash_flow", "derived",
              "ttm", "frequency"}
_VALUATION_KEYS = {"pe", "forward_pe", "ps", "pb", "ev_ebitda", "ev_revenue",
                   "fcf_yield", "peg", "spot", "sources", "as_of"}
_DIVIDEND_KEYS = {"distributions", "annual_totals", "yoy_growth", "cagr",
                  "frequency", "variable_distributions", "payout_ratio",
                  "coverage", "composition", "upcoming", "etf_extras",
                  "pay_date_source_note"}


def _shape(d):
    """Classify a dict by §3.1/§3.2/§3.4 key signatures. Returns
    'merged' | 'statements' | 'health' | 'valuation' | 'dividends' | None."""
    if not isinstance(d, dict):
        return None
    if any(isinstance(d.get(k), dict) for k in ("statements", "health",
                                                "research")):
        return "merged"
    scores = {
        "statements": len(_STMT_KEYS & d.keys()),
        "health": len(_HEALTH_KEYS & d.keys()),
        "valuation": len(_VALUATION_KEYS & d.keys()),
        "dividends": len(_DIVIDEND_KEYS & d.keys()),
    }
    best = max(scores, key=lambda k: (scores[k], -list(scores).index(k)))
    return best if scores[best] > 0 else None


def _resolve_company_slots(fundamentals, valuation, dividends, statements,
                           health, sec):
    """Assign the provided dicts to canonical slots, rescuing misplaced
    blocks by shape (supports both dispatch and contract call forms).

    Returns (slots, pool) where pool is the ordered probe list of every
    provided dict (for tolerant top-level key probing and symbol lookup).
    """
    slots = {"statements": None, "health": None, "valuation": None,
             "dividends": None}
    pool = []

    def consider(d):
        if isinstance(d, dict):
            pool.append(d)

    for d in (statements, health, sec, fundamentals, valuation, dividends):
        consider(d)

    def assign(kind, d):
        if kind in slots and slots[kind] is None:
            slots[kind] = d

    # Contract keyword slots are authoritative.
    if isinstance(statements, dict):
        assign("statements", statements)
    if isinstance(health, dict):
        assign("health", health)
    if isinstance(dividends, dict) and _shape(dividends) in (None,
                                                             "dividends"):
        assign("dividends", dividends)
    if isinstance(valuation, dict) and _shape(valuation) in (None,
                                                             "valuation"):
        assign("valuation", valuation)

    # fundamentals: merged block -> unpack; otherwise shape-sniff.
    if isinstance(fundamentals, dict):
        shape = _shape(fundamentals)
        if shape == "merged":
            for sub in ("statements", "health"):
                sd = fundamentals.get(sub)
                if isinstance(sd, dict):
                    assign(sub, sd)
                    consider(sd)
            research = fundamentals.get("research")
            if isinstance(research, dict):
                consider(research)
        elif shape in ("statements", "health"):
            assign(shape, fundamentals)
        # valuation param holding a health/statements block (contract
        # positional form) is rescued below; so is dividends holding a
        # valuation block.

    # Rescue misplaced dispatch-position blocks into empty slots.
    for d in (valuation, dividends):
        if not isinstance(d, dict):
            continue
        shape = _shape(d)
        if shape in ("statements", "health", "valuation", "dividends"):
            assign(shape, d)

    # valuation slot: accept anything that looks like a valuation block.
    if slots["valuation"] is None:
        for d in pool:
            if _shape(d) == "valuation":
                slots["valuation"] = d
                break

    return slots, pool


def _collect_statements(slots, pool):
    """Gather every statements-like dict (slot first, then pool)."""
    out = []
    if isinstance(slots["statements"], dict):
        out.append(slots["statements"])
    for d in pool:
        if d is slots["statements"]:
            continue
        if isinstance(d, dict) and any(
                isinstance(d.get(k), dict)
                for k in ("income", "balance_sheet", "cash_flow",
                          "derived")):
            out.append(d)
    return out


def _probe_symbol(pool):
    for d in pool:
        if isinstance(d, dict):
            s = d.get("symbol")
            if isinstance(s, str) and s:
                return s
    return None


# --------------------------------------------------------------------------
# Company input extraction
# --------------------------------------------------------------------------

def _company_subinputs(slots, pool):
    """Extract every frozen company sub-input (contract §3.5 component
    inputs). Returns {component: {subinput: raw value|None}}."""
    health = slots["health"] if isinstance(slots["health"], dict) else {}
    health_pool = [health] + [d for d in pool if d is not health]
    stmt_dicts = _collect_statements(slots, pool)

    income = {}
    balance = {}
    cashflow = {}
    derived = {}
    growth_nm = {}
    for d in stmt_dicts:
        if isinstance(d.get("income"), dict) and not income:
            income = d["income"]
        if isinstance(d.get("balance_sheet"), dict) and not balance:
            balance = d["balance_sheet"]
        if isinstance(d.get("cash_flow"), dict) and not cashflow:
            cashflow = d["cash_flow"]
        if isinstance(d.get("derived"), dict) and not derived:
            derived = d["derived"]
            growth_nm = d.get("growth_not_meaningful") or {}

    # --- financial_health ---
    current_ratio = _num(_probe(health_pool, "current_ratio"))
    debt_to_equity = _num(_probe(health_pool, "debt_to_equity"))
    interest_coverage = _num(_probe(health_pool, "interest_coverage"))
    net_debt = _num(_probe(health_pool, "net_debt"))
    runway = _num(_probe(health_pool, "cash_runway_quarters"))

    # --- profitability ---
    trends = _probe(health_pool, "profitability_trends")
    trends = trends if isinstance(trends, dict) else {}
    net_margin = _series_latest(trends.get("net_margin"))
    gross_margin = _series_latest(trends.get("gross_margin"))
    margin_trend = _series_trend_pp(trends.get("net_margin"))
    # explicit overrides first, then roe proxy from statements
    roe = _num(_probe(health_pool, "roe"))
    if roe is None:
        roe = _num(_probe(health_pool, "roe_proxy"))
    if roe is None:
        net_income = _frame_latest(income, NET_INCOME_ROWS)
        equity = _frame_latest(balance, EQUITY_ROWS)
        if (net_income is not None and equity is not None and equity > 0):
            roe = net_income / equity

    # --- growth (latest YoY, §3.1 derived) ---
    revenue_growth = _latest_growth(derived, growth_nm, "revenue_growth")
    if revenue_growth is None and not _latest_is_nm(derived, growth_nm, "revenue_growth"):
        revenue_growth = _num(_probe(health_pool, "revenue_growth"))
    earnings_growth = _latest_growth(derived, growth_nm, "earnings_growth")
    if earnings_growth is None and not _latest_is_nm(derived, growth_nm, "earnings_growth"):
        earnings_growth = _num(_probe(health_pool, "earnings_growth"))

    # --- valuation (§3.2 block) ---
    valuation = slots["valuation"] if isinstance(slots["valuation"],
                                                 dict) else {}
    val_pool = [valuation] + [d for d in pool if d is not valuation]
    pe = _num(_probe(val_pool, "pe"))
    if pe is None:
        pe = _num(_probe(val_pool, "trailing_pe"))
    fcf_yield = _num(_probe(val_pool, "fcf_yield"))
    if fcf_yield is None:
        fcf_yield = _num(_probe(val_pool, "free_cash_flow_yield"))

    # --- cash_flow ---
    fcf = _series_latest(derived.get("free_cash_flow"))
    if fcf is None:
        fcf = _frame_latest(cashflow, FCF_ROWS)
    ocf = _series_latest(derived.get("operating_cash_flow"))
    if ocf is None:
        ocf = _frame_latest(cashflow, OCF_ROWS)
    revenue = _frame_latest(income, REVENUE_ROWS)
    fcf_margin = _num(_probe(health_pool, "fcf_margin"))
    if fcf_margin is None and fcf is not None and revenue is not None \
            and revenue > 0:
        fcf_margin = fcf / revenue

    # --- dilution ---
    dilution = _num(_probe(health_pool, "dilution_pct_yoy"))

    # --- dividend_sustainability (§3.4 block) ---
    div = slots["dividends"]
    payout = coverage = None
    if isinstance(div, dict) and div:
        payout = _num(div.get("payout_ratio"))
        coverage = _num(div.get("coverage"))

    return {
        "financial_health": {
            "current_ratio": current_ratio,
            "debt_to_equity": debt_to_equity,
            "interest_coverage": interest_coverage,
            "net_debt_sign": net_debt,
            "cash_runway_quarters": runway,
        },
        "profitability": {
            "net_margin": net_margin,
            "gross_margin": gross_margin,
            "roe_proxy": roe,
            "net_margin_trend_pp": margin_trend,
        },
        "growth": {
            "revenue_growth": revenue_growth,
            "earnings_growth": earnings_growth,
        },
        "valuation": {
            "pe": pe,
            "fcf_yield": fcf_yield,
        },
        "cash_flow": {
            "fcf_margin": fcf_margin,
            "ocf_positive": ocf,
        },
        "dilution": {
            "dilution_pct_yoy": dilution,
        },
        "dividend_sustainability": {
            "payout_ratio": payout,
            "coverage": coverage,
        },
    }


# --------------------------------------------------------------------------
# ETF input extraction
# --------------------------------------------------------------------------

def _etf_sources(etf_block, dividends, research, price_history):
    """Ordered probe list: etf_block top level, its nested dividends /
    etf_extras, then the contract-form blocks."""
    sources = []

    def add(d):
        if isinstance(d, dict) and d not in sources:
            sources.append(d)

    add(etf_block)
    for d in (etf_block, dividends, research):
        if isinstance(d, dict):
            add(d.get("dividends"))
            add(d.get("etf_extras"))
    add(dividends)
    add(research)
    add(price_history)
    return sources


# Keys that mark a dict as a data block rather than a weights mapping.
_DATA_BLOCK_KEYS = {"symbol", "frequency", "cagr", "yoy_growth",
                    "top_holdings", "sector_weightings", "total_assets",
                    "totalAssets", "variable_distributions", "etf_extras",
                    "dividends", "research", "price_history", "category",
                    "family", "legal_type", "nav_note", "distributions",
                    "annual_totals", "payout_ratio", "coverage",
                    "composition", "upcoming"}


def _looks_like_data_block(d):
    """True when ``d`` looks like an ETF data block rather than a weights
    mapping (contract-positional rescue: score_etf(dividends, research)
    binds `research` into the `weights` parameter). Dicts whose keys are
    all ETF component names with numeric values are weights, even when a
    key coincides with a data field name (e.g. total_return_proxy)."""
    if not isinstance(d, dict) or not d:
        return False
    for k, v in d.items():
        if k in _DATA_BLOCK_KEYS:
            return True
        if k in ETF_WEIGHTS:
            continue  # weight-shaped key; validity is _validate_weights' job
        if isinstance(v, (dict, list, str, bool)) or v is None:
            return True
    return False


def _normalize_weight_values(values):
    """Percent-normalize a list of weights when they sum > 1.5 (fraction
    vs percent reconciliation, documented in the module docstring)."""
    nums = [v for v in (_num(x) for x in values) if v is not None]
    if not nums:
        return None
    total = sum(nums)
    return total / 100.0 if total > 1.5 else total


def _etf_subinputs(sources):
    """Extract every frozen ETF sub-input (contract §3.5 ETF rubric)."""
    variable = _probe(sources, "variable_distributions")
    variable = variable if isinstance(variable, bool) else None
    frequency = _probe(sources, "frequency")
    frequency = frequency.strip().lower() if isinstance(frequency, str) \
        else None

    yoy = _series_latest(_probe(sources, "yoy_growth"))
    cagr = _num(_probe(sources, "cagr"))

    trp = _num(_probe(sources, "total_return_proxy"))

    top_holdings = _probe(sources, "top_holdings")
    top10 = None
    if isinstance(top_holdings, list) and top_holdings:
        pcts = []
        for h in top_holdings:
            if isinstance(h, dict):
                p = _num(h.get("pct"))
                if p is None:
                    p = _num(h.get("weight"))
                if p is not None:
                    pcts.append(p)
        if pcts:
            pcts.sort(reverse=True)
            top10 = _normalize_weight_values(pcts[:10])

    sector = _probe(sources, "sector_weightings")
    sector_max = None
    if isinstance(sector, dict) and sector:
        vals = [_num(v) for v in sector.values()]
        vals = [v for v in vals if v is not None]
        if vals:
            m = max(vals)
            sector_max = m / 100.0 if m > 1.5 else m

    total_assets = _num(_probe(sources, "total_assets"))
    if total_assets is None:
        total_assets = _num(_probe(sources, "totalAssets"))

    return {
        "distribution_stability": {
            "variable_flag": variable,
            "frequency": frequency,
        },
        "distribution_growth": {
            "yoy_latest": yoy,
            "cagr": cagr,
        },
        "total_return_proxy": {
            "total_return_proxy": trp,
        },
        "holdings_diversification": {
            "top10_concentration": top10,
            "sector_weight_max": sector_max,
        },
        "scale_liquidity": {
            "total_assets": total_assets,
        },
    }


# --------------------------------------------------------------------------
# Aggregation & output assembly
# --------------------------------------------------------------------------

def _aggregate(rubric, subinputs, weights, methodology, symbol, extra_notes,
               missing_reasons):
    """Score every component, renormalize weights over scoreable components,
    and assemble the output dict (superset of dispatch + contract shapes)."""
    results = {}
    notes = list(extra_notes)
    for name, spec in rubric.items():
        score, used, missing = _score_component(spec, subinputs.get(name, {}))
        results[name] = (score, used, missing)
        if score is None:
            reason = missing_reasons.get(name)
            notes.append(f"{name}: excluded from scoring — "
                         + (reason if reason else "no scoreable inputs"))

    scoreable = {n: r[0] for n, r in results.items() if r[0] is not None}
    missing_components = [n for n in rubric if n not in scoreable]

    weights_used = {}
    total = None
    if scoreable:
        wsum = sum(weights[n] for n in scoreable)
        if wsum <= 0:
            weights_used = {n: 1.0 / len(scoreable) for n in scoreable}
            notes.append("all scoreable components had weight 0; equal "
                         "weights applied")
        else:
            weights_used = {n: weights[n] / wsum for n in scoreable}
        total = sum(weights_used[n] * scoreable[n] for n in scoreable)

    # Contract §3.5 shape: "components" is {name: {score, inputs_used,
    # missing}} for EVERY rubric component (score None when excluded).
    # The flat scoreable-only mapping is preserved additively as
    # "component_scores" (dispatch-friendly), and "component_details"
    # remains as an alias of "components" for compatibility.
    components = {
        n: {"score": r[0], "inputs_used": list(r[1]), "missing": list(r[2])}
        for n, r in results.items()
    }
    component_scores = {n: r[0] for n, r in results.items() if r[0] is not None}

    return {
        "methodology": methodology,
        "rubric_version": RUBRIC_VERSION,
        "symbol": symbol,
        "total": total,
        "components": components,
        "component_scores": component_scores,
        "component_details": components,
        "weights_used": weights_used,
        "missing": list(missing_components),
        "missing_components": list(missing_components),
        "notes": notes,
    }


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def score_company(fundamentals=None, valuation=None, dividends=None,
                  weights=None, *rest, statements=None, health=None,
                  sec=None):
    """Score a company 0–100 over the frozen §3.5 rubric.

    Accepted call forms (see module docstring):

    * dispatch: ``score_company(fundamentals, valuation, dividends, weights)``
      where ``fundamentals`` may be a merged block (nested "statements" /
      "health" / "research") or a single §3.1 statements/health block;
    * contract keywords: ``score_company(statements=..., health=...,
      valuation=..., sec=..., dividends=..., weights=...)``;
    * contract positional: ``score_company(statements, health, valuation,
      sec, dividends)`` — rescued by shape-sniffing (5+ positional args).

    Missing inputs exclude components (never zero-fill); weights_used
    renormalizes to 1.0 over the scoreable components; total is None only
    when nothing is scoreable.
    """
    if rest:
        # Contract positional form: (statements, health, valuation, sec,
        # dividends) bound into (fundamentals, valuation, dividends,
        # weights, rest...). Re-assign by slot semantics: a dict that is a
        # strictly valid weights mapping stays weights; anything else is a
        # data block shifted back into its canonical slot.
        shifted = [fundamentals, valuation, dividends, weights, *rest]
        fundamentals = valuation = dividends = weights = None
        statements = health = sec = None
        for arg in shifted:
            if arg is None:
                continue
            if _is_weights_mapping(arg, COMPANY_WEIGHTS):
                weights = arg
                continue
            shape = _shape(arg)
            if shape == "merged":
                for sub in ("statements", "health"):
                    sd = arg.get(sub)
                    if isinstance(sd, dict):
                        if sub == "statements" and statements is None:
                            statements = sd
                        elif sub == "health" and health is None:
                            health = sd
            elif shape == "statements" and statements is None:
                statements = arg
            elif shape == "health" and health is None:
                health = arg
            elif shape == "valuation" and valuation is None:
                valuation = arg
            elif shape == "dividends" and dividends is None:
                dividends = arg
    w = _validate_weights(weights, COMPANY_WEIGHTS, "company")
    slots, pool = _resolve_company_slots(fundamentals, valuation, dividends,
                                         statements, health, sec)
    subinputs = _company_subinputs(slots, pool)

    missing_reasons = {}
    div = slots["dividends"]
    if not isinstance(div, dict) or not div:
        missing_reasons["dividend_sustainability"] = \
            "dividends block absent/empty (company pays no dividends)"

    return _aggregate(COMPANY_RUBRIC, subinputs, w, METHODOLOGY_COMPANY,
                      _probe_symbol(pool), [_UNITS_NOTE], missing_reasons)


def score_etf(etf_block=None, weights=None, *rest, dividends=None,
              research=None, price_history=None):
    """Score an ETF 0–100 over the frozen §3.5 ETF rubric (separate from the
    company methodology).

    ``etf_block`` is the funds_data-derived block: it may carry the §3.4
    dividend fields at top level or under "dividends", and etf_extras fields
    under "etf_extras" or top level. Contract-form keywords (dividends,
    research, price_history) and the contract positional form
    ``score_etf(dividends, research, price_history)`` are also accepted; a
    positional argument that is not a strictly valid weights mapping is
    shifted back into the data slots.
    """
    if rest or (isinstance(weights, dict) and weights
                and not _is_weights_mapping(weights, ETF_WEIGHTS)):
        # Contract positional form or misplaced data block: shift every
        # non-weights dict into the data slots, in order.
        shifted = [etf_block, weights, *rest]
        etf_block = weights = None
        for arg in shifted:
            if arg is None:
                continue
            if _is_weights_mapping(arg, ETF_WEIGHTS):
                weights = arg
                continue
            if dividends is None:
                dividends = arg
            elif etf_block is None:
                etf_block = arg
            elif research is None:
                research = arg
            elif price_history is None:
                price_history = arg

    w = _validate_weights(weights, ETF_WEIGHTS, "etf")
    sources = _etf_sources(etf_block, dividends, research, price_history)
    subinputs = _etf_subinputs(sources)

    extra_notes = [_UNITS_NOTE]
    if subinputs["total_return_proxy"]["total_return_proxy"] is not None:
        extra_notes.append(_PROXY_NOTE)
    symbol = _probe_symbol(sources)

    return _aggregate(ETF_RUBRIC, subinputs, w, METHODOLOGY_ETF, symbol,
                      extra_notes, {})