"""StockLens v0.5.0 — F1 fundamentals: classification, statements, health, research.

Contract: ``docs/v05-contract.md`` §3.1 + §1 (frozen at ``d19cce7``). Amended
2026-12-18 **before implementation landed** (per the contract's own rule,
line 6): amendment A4 below.

Public API
----------
``classify_instrument(symbol, fetch=None) -> dict``
``financial_statements(symbol, frequency="quarterly", years=5, fetch=None) -> dict``
``financial_health(symbol, frequency="quarterly", fetch=None) -> dict``
``company_research(symbol, fetch=None) -> dict``

Data access (contract §1.1/§1.2)
--------------------------------
Every function takes an injectable ``fetch``. ``fetch=None`` uses the live
Yahoo Finance / SEC fetchers at the bottom of this module; an injected
``fetch`` is called as ``fetch(symbol)`` and must return a dict bundle.
Bundle keys are read permissively (same convention as ``valuation.py``):
any missing key degrades to ``None`` + note (R3) — never a fabricated value,
never a silent zero, and the injected path never touches the network.

Bundle keys consumed here (all optional):

* ``info``                 — Yahoo ``Ticker.info`` dict (classify / research /
  ETF detection).
* ``funds_data``           — Yahoo ETF ``funds_data`` (category / family /
  total assets enrichment; ETFs only).
* ``statements_annual``    — ``data.get_financials(symbol, quarterly=False)``
  output: ``{"income": {period: {row: value}}, "balance_sheet": …,
  "cashflow": …}`` (period-outer, NaN→None).
* ``statements_quarterly`` — same with ``quarterly=True``.
* ``entity_name``          — ``sec.get_entity_name`` output (research FTS phrase).
* ``fts_backlog``          — ``sec.full_text_search`` backlog hits (list|None).
* ``fts_gov``              — ``sec.full_text_search`` government-contract hits.

Budget (§1.1): the default fetcher makes at most ``info``×1,
``funds_data``×1 (ETFs only), statements×6 (3 frames × 2 frequencies) and,
per ``company_research`` call, SEC entity-name×1 + full-text-search×2
(≤3 pages each). §8 records that no caching layer exists, so production
integrations (dashboard routes, CLI) MUST thread ONE shared bundle per
symbol into ``fetch`` for the package-wide budget (≤16 Yahoo calls) to hold.

Row matching (contract §3.1, amendment A4): first match wins,
case-insensitive — exact → casefold-exact → substring (alias contained in
the row label; revenue-like aliases skip ``cost`` labels; shortest label
wins, ties alphabetical).

Amendment A4 (2026-12-18, before implementation landed)
-------------------------------------------------------
Live probe of AAPL annual statements (2026-12-18) showed Yahoo labels the
revenue row ``"Operating Revenue"`` — there is no ``"Total Revenue"`` row —
and income statements carry no EPS rows. The frozen alias list (written
before that probe) therefore returned ``None`` for the revenue field and
would have silently degraded growth metrics for the primary verification
instruments. A4 extends the contract's OWN fallback pattern (the contract
already carries fallbacks for ``ocf`` and ``fcf``) with documented
fallback chains, applied only when the primary alias matches nothing, and
every fallback use is recorded in ``notes`` (R3/R4):

* revenue:  ``"Total Revenue"`` → ``"Operating Revenue"`` → ``"Revenue"``
* earnings: ``"Net Income"`` → ``"Net Income Common Stockholders"``
* capex:    ``"Capital Expenditure"`` → ``"Capital Expenditures"``
* fcf fallback sign convention: Yahoo stores capex as a SIGNED outflow
  (negative), so the fallback computes ``OCF + capex`` when capex < 0
  (equivalent to ``OCF − |capex|``) and ``OCF − capex`` when capex ≥ 0.
  The contract's literal "OCF − CapEx" assumed positive magnitudes.

Look-ahead (R5): statement/health periods strictly after the current UTC
date are excluded from ``periods`` and every derived series, and the
exclusion is noted.

Units: growth/margin/dilution values are PERCENT (×100), rounded to 4
decimals; ratios are dimensionless (4 decimals); money amounts are raw
provider units (no scaling).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone

# Shared infrastructure per contract §1.1 — fundamentals may import data/sec;
# nothing else may import fundamentals except earnings_div/valuation (allowed).
from . import provider as _provider
from . import data as _data
from . import sec as _sec

__all__ = [
    "classify_instrument",
    "financial_statements",
    "financial_health",
    "company_research",
]

# --- frozen row alias chains (contract §3.1 + amendment A4) --------------- #
REVENUE_ALIASES = ("Total Revenue", "Operating Revenue", "Revenue")
GROSS_PROFIT_ALIASES = ("Gross Profit",)
EARNINGS_ALIASES = ("Net Income", "Net Income Common Stockholders")
OPERATING_INCOME_ALIASES = ("Operating Income",)
OCF_ALIASES = ("Operating Cash Flow",
               "Cash Flow From Continuing Operating Activities")
FCF_ALIASES = ("Free Cash Flow",)
CAPEX_ALIASES = ("Capital Expenditure", "Capital Expenditures")
CASH_ALIASES = ("Cash And Cash Equivalents",
                "Cash Cash Equivalents And Short Term Investments",
                "Cash Financial")
DEBT_ALIASES = ("Total Debt",)
DEBT_COMPONENT_ALIASES = ("Long Term Debt", "Current Debt")
EQUITY_ALIASES = ("Stockholders Equity", "Common Stock Equity",
                  "Total Equity Gross Minority Interest")
EBIT_ALIASES = ("EBIT", "Operating Income")
INTEREST_ALIASES = ("Interest Expense",)
SHARE_ALIASES = ("Ordinary Shares Number", "Share Issued")
CURRENT_ASSETS_ALIASES = ("Current Assets",)
CURRENT_LIABILITIES_ALIASES = ("Current Liabilities",)
INVENTORY_ALIASES = ("Inventory",)

# Derived growth series reported by financial_statements["derived"].
_GROWTH_FIELDS = (
    ("revenue_growth", REVENUE_ALIASES, "income"),
    ("earnings_growth", EARNINGS_ALIASES, "income"),
    ("gross_profit_growth", GROSS_PROFIT_ALIASES, "income"),
    ("operating_income_growth", OPERATING_INCOME_ALIASES, "income"),
)

DISTRESS_LIMITATIONS = [
    "indicator set is heuristic; not a prediction",
    "does not model credit facilities, covenants or off-balance-sheet items",
]

_FTS_FORMS = "10-K,10-Q"


# -------------------------------------------------------------------------- #
# small helpers (duplicated per contract §2 where a second module needs them;
# valuation.py carries the same _normalize_block/_parse_period_end pair)
# -------------------------------------------------------------------------- #
def _clean_symbol(symbol) -> str:
    sym = str(symbol or "").strip().upper()
    if not sym or len(sym) > 12 or not all(
            c.isalnum() or c in ".-" for c in sym):
        raise ValueError(f"symbol must be a non-empty ticker string, got {symbol!r}")
    return sym


def _today_utc() -> date:
    return datetime.now(timezone.utc).date()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(value):
    """Finite float or None (bools/NaN/inf/empty → None). Never 0-fills."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        try:
            f = float(value.strip())
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None
    return None


def _parse_period_end(key):
    """Parse a period key (str/Timestamp/date/datetime) → date, else None."""
    if key is None:
        return None
    if isinstance(key, str):
        s = key.strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d"):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                continue
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    if isinstance(key, datetime):  # includes pd.Timestamp (datetime subclass)
        return key.date()
    if isinstance(key, date):
        return key
    return None


def _normalize_frame(block):
    """Orientation-tolerant statement normalizer → {row: {date: value|None}}.

    Accepts the three shapes providers emit (duplicated from valuation.py per
    contract §2 — that module owns the other copy):

    * ``{period: {row: value}}``  — period-outer (``DataFrame.to_dict()``
      output, which is what ``data.get_financials`` returns);
    * ``{row: {period: value}}``  — row-outer;
    * a pandas ``DataFrame`` with row labels as index and periods as columns.

    Returns ``None`` when nothing usable is present (never ``{}``-as-data).
    """
    if block is None:
        return None
    if hasattr(block, "index") and hasattr(block, "columns"):  # DataFrame
        out: dict = {}
        for row in block.index:
            cells: dict = {}
            for col in block.columns:
                d = _parse_period_end(col)
                if d is None:
                    continue
                cells[d] = _num(block.loc[row, col])
            if cells:
                out[str(row)] = cells
        return out or None
    if not isinstance(block, dict) or not block:
        return None
    out = {}
    period_outer = any(_parse_period_end(k) is not None for k in block)
    if period_outer:
        # {period: {row: value}} — transpose into {row: {period: value}}
        for pk, cells in block.items():
            d = _parse_period_end(pk)
            if d is None or not isinstance(cells, dict):
                continue
            for row, val in cells.items():
                out.setdefault(str(row), {})[d] = _num(val)
    else:
        for row, cells in block.items():
            if not isinstance(cells, dict):
                continue
            norm: dict = {}
            for col, val in cells.items():
                d = _parse_period_end(col)
                if d is None:
                    continue
                norm[d] = _num(val)
            if norm:
                out[str(row)] = norm
    return out or None


def _find_row(rows, aliases):
    """First-match-wins row lookup (contract §3.1 + A4). Returns label|None."""
    if not isinstance(rows, (list, tuple)):
        return None
    for alias in aliases:
        a = str(alias).lower()
        exact = [r for r in rows if str(r) == alias]
        if exact:
            return sorted(exact, key=str)[0]
        cf = [r for r in rows if str(r).lower() == a]
        if cf:
            return sorted(cf, key=str)[0]
        revenue_like = "revenue" in a
        sub = [r for r in rows
               if a in str(r).lower()
               and not (revenue_like and "cost" in str(r).lower())]
        if sub:
            return min(sub, key=lambda r: (len(str(r)), str(r)))
    return None


def _frame_dates(norm, years: int, today: date):
    """Eligible (≤ today) period dates of a normalized frame, newest ``years``.

    Returns (dates, dropped_future_count)."""
    if not isinstance(norm, dict):
        return [], 0
    seen = set()
    for cells in norm.values():
        if isinstance(cells, dict):
            seen.update(k for k in cells if isinstance(k, date))
    eligible = sorted(d for d in seen if d <= today)
    future = len(seen) - len(eligible)
    capped = eligible[-years:] if years and years < len(eligible) else eligible
    return capped, future


def _row_series(norm, row, dates):
    """{ISO period: value|None} for one row over the given dates."""
    if not isinstance(norm, dict) or row not in norm:
        return {}
    cells = norm.get(row)
    if not isinstance(cells, dict):
        return {}
    return {d.isoformat(): _num(cells.get(d)) for d in dates}


def _growth_pct(cur, prev):
    """``(pct|None, not_meaningful: bool)`` for one growth step.

    Growth is only meaningful from a positive base to a non-negative value.
    A negative or zero base, or a sign change, gives None flagged "n/m"
    (e.g. LUNR net income +61.8M -> -283.4M printed as -558.9%; -283.4M ->
    -83.3M printed as -70.6% although the loss shrank). Missing inputs give
    None, not flagged."""
    if cur is None or prev is None:
        return None, False
    if prev <= 0 or cur < 0:
        return None, True
    return round((cur / prev - 1.0) * 100.0, 4), False


def _yoy_pct(series, freq: str, nm: list | None = None):
    """Year-over-year percent growth over a {ISO: value|None} series.

    Periods whose growth is not meaningful (see ``_growth_pct``) are None and,
    when an ``nm`` list is passed, their ISO keys are appended to it.

    Annual: each period vs the same month/day one year earlier (calendar).
    Quarterly: same rule (calendar YoY), which equals the 4-quarter step for
    regular Yahoo frames and stays correct when a quarter is missing.
    Key set mirrors the input; value None when the prior year is unavailable.
    """
    out: dict = {}
    by_date = {}
    for iso, v in series.items():
        d = _parse_period_end(iso)
        if d is not None:
            by_date[d] = _num(v)
    for d in sorted(by_date):
        try:
            prior = d.replace(year=d.year - 1)
        except ValueError:  # Feb 29 → Feb 28
            prior = d.replace(year=d.year - 1, day=28)
        pct, not_meaningful = _growth_pct(by_date[d], by_date.get(prior))
        out[d.isoformat()] = pct
        if not_meaningful and nm is not None:
            nm.append(d.isoformat())
    return out


def _latest_from(norm, aliases, dates):
    """Latest non-None value of the first matching alias row over ``dates``.

    Returns (value, row_label_used)."""
    if not isinstance(norm, dict):
        return None, None
    rows = list(norm.keys())
    row = _find_row(rows, aliases)
    if row is None:
        return None, None
    cells = norm.get(row) or {}
    for d in reversed(dates):
        v = _num(cells.get(d))
        if v is not None:
            return v, row
    return None, row


def _interest_coverage(income, dates, notes):
    """Operating income / |interest expense|, both from the SAME period.

    Operating income is the numerator; Yahoo's "EBIT" row (pretax income +
    interest) folds in non-operating items such as warrant fair-value gains,
    which can turn a large operating loss into a small positive "EBIT" (LUNR
    2026-09: operating income -34.25M, EBIT +1.18M -> a misleading 0.26x).
    EBIT is used only when no operating-income row exists (noted).

    An operating loss gives a NEGATIVE ratio plus a note: interest is not
    covered by operations. It is kept (not None) so the health rubric still
    scores it at its floor instead of dropping the input. Returns
    (ratio|None, numerator|None).
    """
    if not isinstance(income, dict):
        return None, None
    rows = list(income)
    num_row = _find_row(rows, OPERATING_INCOME_ALIASES)
    src = "operating income"
    if num_row is None:
        num_row = _find_row(rows, EBIT_ALIASES)
        src = "EBIT"
    int_row = _find_row(rows, INTEREST_ALIASES)
    if num_row is None or int_row is None:
        return None, None
    for d in reversed(dates):
        num = _num((income.get(num_row) or {}).get(d))
        den = _num((income.get(int_row) or {}).get(d))
        if num is None or den is None:
            continue
        if den == 0:
            return None, num
        ratio = _ratio(num, abs(den))
        period = str(d)[:10]
        if src == "EBIT":
            notes.append(f"interest_coverage: no Operating Income row; used "
                         f"provider EBIT for {period} (may include non-operating items)")
        if num <= 0:
            notes.append(
                f"interest_coverage: operating loss in {period} ({src} "
                f"{num:,.0f} vs interest expense {abs(den):,.0f}) — negative "
                "ratio: interest is not covered by operations")
        return ratio, num
    notes.append("interest_coverage: no period with both operating income and "
                 "interest expense; None (not zero)")
    return None, None


def _ratio(num, den):
    n, d = _num(num), _num(den)
    if n is None or d is None or d == 0:
        return None
    return round(n / d, 4)


# -------------------------------------------------------------------------- #
# bundle plumbing
# -------------------------------------------------------------------------- #
def _fetch_info(symbol):
    import yfinance as yf

    info = _provider.ticker(symbol).info
    return info if isinstance(info, dict) else {}


def _fetch_funds_data(symbol):
    import yfinance as yf

    fd = _provider.ticker(symbol).funds_data
    if fd is None:
        return None
    out: dict = {}
    for attr in ("fund_overview", "top_holdings", "sector_weightings"):
        try:
            val = getattr(fd, attr, None)
            if val is not None and hasattr(val, "to_dict"):
                val = val.to_dict()
            out[attr] = val
        except Exception:  # noqa: BLE001 — per-attr degradation
            out[attr] = None
    return out or None


def _fetch_statements(symbol, quarterly):
    return _data.get_financials(symbol, quarterly=quarterly)


_PART_ORDER = ("info", "funds_data", "statements_annual", "statements_quarterly",
               "entity_name", "fts_backlog", "fts_gov")


def _default_part(symbol, part, bundle):
    """Build one bundle part from live providers (fetch=None path only)."""
    if part == "info":
        return _fetch_info(symbol)
    if part == "funds_data":
        return _fetch_funds_data(symbol)
    if part == "statements_annual":
        return _fetch_statements(symbol, False)
    if part == "statements_quarterly":
        return _fetch_statements(symbol, True)
    if part == "entity_name":
        return _sec.get_entity_name(symbol)
    if part in ("fts_backlog", "fts_gov"):
        entity = bundle.get("entity_name") or _sec.get_entity_name(symbol)
        cik = _sec.get_cik(symbol)
        if not entity or not cik:
            return None
        phrase = "backlog" if part == "fts_backlog" else "government contract"
        return _sec.full_text_search([entity, phrase], cik=cik, forms=_FTS_FORMS)
    raise ValueError(f"unknown bundle part: {part!r}")


def _get_bundle(symbol, fetch, parts):
    """Resolve the data bundle. Returns (bundle_dict, errors_list).

    ``fetch`` injected → called once as ``fetch(symbol)``; no network.
    ``fetch=None`` → live fetchers for the requested parts only, in
    ``_PART_ORDER`` order (dependency-respecting: fts parts see entity_name).
    """
    if fetch is not None:
        try:
            bundle = fetch(symbol)
        except Exception as exc:  # noqa: BLE001 — caller degrades
            return {}, [f"fetch: {type(exc).__name__}: {exc}"]
        if not isinstance(bundle, dict):
            return {}, ["fetch: expected a dict bundle"]
        return bundle, []
    bundle: dict = {}
    errors: list = []
    for part in _PART_ORDER:
        if part not in parts:
            continue
        try:
            bundle[part] = _default_part(symbol, part, bundle)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{part}: {type(exc).__name__}: {exc}")
            bundle[part] = None
    return bundle, errors


def _bundle_info(bundle):
    info = bundle.get("info")
    return info if isinstance(info, dict) else {}


#: Rows that all state net income at some attribution level. Yahoo sometimes
#: fills one with a placeholder 0 for a period where a sibling carries the real
#: figure (LUNR FY2022: "Net Income" 0.0 vs "Net Income From Continuing
#: Operation Net Minority Interest" -6,405,000). "Net Income Extraordinary" is
#: a different quantity and deliberately absent.
NET_INCOME_FAMILY = (
    "Net Income",
    "Net Income Common Stockholders",
    "Diluted NI Availto Com Stockholders",
    "Net Income Including Noncontrolling Interests",
    "Net Income From Continuing Operation Net Minority Interest",
    "Net Income From Continuing And Discontinued Operation",
    "Net Income Continuous Operations",
)


def _drop_placeholder_zeros(income, notes=None):
    """Exact-0 net-income cells contradicted by a non-zero sibling -> None.

    A net loss/profit cannot be exactly zero at one attribution level and
    millions at another, so the 0 is a provider placeholder for "missing",
    not data. Mutates ``income`` ({row: {date: value}}) in place; one note per
    period listing the rows cleared."""
    if not isinstance(income, dict):
        return income
    rows = [r for r in NET_INCOME_FAMILY if isinstance(income.get(r), dict)]
    dates = sorted({d for r in rows for d in income[r]})
    for d in dates:
        vals = {r: _num(income[r].get(d)) for r in rows}
        witness = next((r for r in rows if vals[r] not in (None, 0.0)), None)
        if witness is None:
            continue
        zeroed = [r for r in rows if vals[r] == 0.0]
        for r in zeroed:
            income[r][d] = None
        if zeroed and notes is not None:
            notes.append(
                f"{', '.join(repr(r) for r in zeroed)} for {d.isoformat()}: "
                f"provider reported 0 while {witness!r} is "
                f"{vals[witness]:,.0f}; treated as missing (None), not zero")
    return income


def _bundle_frames(bundle, key, notes=None):
    src = bundle.get(key)
    if not isinstance(src, dict) or not src:
        return None, None, None
    return (_drop_placeholder_zeros(_normalize_frame(src.get("income")), notes),
            _normalize_frame(src.get("balance_sheet")),
            _normalize_frame(src.get("cashflow")))


# -------------------------------------------------------------------------- #
# §3.1 classify_instrument
# -------------------------------------------------------------------------- #
def classify_instrument(symbol, fetch=None) -> dict:
    """Instrument classification driving the equity-vs-ETF methodologies.

    quoteType mapping (contract §3.1): ``EQUITY``→``equity``, ``ETF``→``etf``,
    anything else/missing→``unknown``. Category/family/total_assets come from
    ``info`` and (ETFs only) ``funds_data.fund_overview``; each is None when
    the provider does not supply it. ``errors`` is included additively so the
    composer's R3 aggregation sees it like every other v0.5 block.
    """
    sym = _clean_symbol(symbol)
    notes: list = []
    errors: list = []
    bundle, berrors = _get_bundle(sym, fetch, parts=("info",))
    errors.extend(berrors)
    info = _bundle_info(bundle)
    if not info:
        errors.append("info: unavailable")

    qt_raw = str(info.get("quoteType") or "").strip().upper()
    quote_type = {"EQUITY": "equity", "ETF": "etf"}.get(qt_raw, "unknown")
    if quote_type == "unknown":
        notes.append(
            f"quoteType {qt_raw!r} missing or unmapped; classified as unknown")

    category = info.get("category") or None
    family = info.get("fundFamily") or None
    total_assets = _num(info.get("totalAssets"))

    if quote_type == "etf":
        funds = bundle.get("funds_data")
        if funds is None and fetch is None:
            try:
                funds = _fetch_funds_data(sym)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"funds_data: {type(exc).__name__}: {exc}")
                funds = None
        if isinstance(funds, dict):
            overview = funds.get("fund_overview")
            if isinstance(overview, dict):
                category = overview.get("categoryName") or category
                family = overview.get("family") or family
        if total_assets is None:
            total_assets = _num(info.get("totalAssets"))
        notes.append(
            "ETF: fund_performance/fund_accounting/rating are null at the "
            "provider; NAV history unavailable")

    return {"symbol": sym, "quote_type": quote_type, "source": "yahoo",
            "category": category, "family": family,
            "total_assets": total_assets, "errors": errors, "notes": notes}


# -------------------------------------------------------------------------- #
# §3.1 financial_statements
# -------------------------------------------------------------------------- #
def financial_statements(symbol, frequency="quarterly", years=5, fetch=None) -> dict:
    """Income / balance-sheet / cash-flow frames + derived growth + TTM.

    ``frequency`` ∈ {annual, quarterly, ttm}; ``years`` caps the period count
    per frame at the contract maximum of 5 (larger values clamp + note).
    ``income``/``balance_sheet``/``cash_flow`` keep yfinance row names
    (contract §3.1); ``derived`` carries YoY growth percent series and the
    FCF/OCF series; ``ttm`` is populated only for frequency="ttm" (sum of
    the last 4 eligible quarters per field; ``None`` + note when fewer than
    4 complete quarters, R3/R5). Periods after the current UTC date are
    excluded (look-ahead, R5).
    """
    sym = _clean_symbol(symbol)
    if frequency not in ("annual", "quarterly", "ttm"):
        raise ValueError(
            f"frequency must be 'annual', 'quarterly' or 'ttm', got {frequency!r}")
    if isinstance(years, bool) or not isinstance(years, int) or years < 1:
        raise ValueError(f"years must be a positive integer, got {years!r}")
    notes: list = []
    errors: list = []
    if years > 5:
        years = 5
        notes.append("years clamped to the contract maximum of 5")

    need_annual = frequency == "annual"
    parts = ["statements_annual"] if need_annual else ["statements_quarterly"]
    bundle, berrors = _get_bundle(sym, fetch, parts=tuple(parts))
    errors.extend(berrors)

    src_key = "statements_annual" if need_annual else "statements_quarterly"
    income, balance, cash = _bundle_frames(bundle, src_key, notes)
    if income is None and balance is None and cash is None:
        errors.append(f"{src_key}: provider returned no statement frames")

    today = _today_utc()
    dates_by_frame = {}
    for name, frame in (("income", income), ("balance_sheet", balance),
                        ("cash_flow", cash)):
        dates, dropped = _frame_dates(frame, years, today)
        dates_by_frame[name] = dates
        if dropped:
            notes.append(
                f"{name}: {dropped} period(s) dated after today excluded")

    union = sorted(set().union(*[set(d) for d in dates_by_frame.values()]))

    def emit(frame, dates):
        out: dict = {}
        if not isinstance(frame, dict):
            return out
        for row, cells in frame.items():
            if not isinstance(cells, dict):
                continue
            out[row] = {d.isoformat(): _num(cells.get(d)) for d in dates}
        return out

    income_out = emit(income, dates_by_frame["income"])
    balance_out = emit(balance, dates_by_frame["balance_sheet"])
    cash_out = emit(cash, dates_by_frame["cash_flow"])

    # --- derived series ------------------------------------------------------ #
    income_rows = list((income or {}).keys())
    cash_rows = list((cash or {}).keys())
    inc_dates = dates_by_frame["income"]
    cash_dates = dates_by_frame["cash_flow"]

    revenue_row = _find_row(income_rows, REVENUE_ALIASES)
    gross_row = _find_row(income_rows, GROSS_PROFIT_ALIASES)
    earnings_row = _find_row(income_rows, EARNINGS_ALIASES)
    opinc_row = _find_row(income_rows, OPERATING_INCOME_ALIASES)
    ocf_row = _find_row(cash_rows, OCF_ALIASES)
    fcf_row = _find_row(cash_rows, FCF_ALIASES)
    capex_row = _find_row(cash_rows, CAPEX_ALIASES)

    for label, row, aliases in (
            ("revenue", revenue_row, REVENUE_ALIASES),
            ("earnings", earnings_row, EARNINGS_ALIASES),
            ("gross_profit", gross_row, GROSS_PROFIT_ALIASES),
            ("operating_income", opinc_row, OPERATING_INCOME_ALIASES),
            ("ocf", ocf_row, OCF_ALIASES),
            ("fcf", fcf_row, FCF_ALIASES)):
        if row is None:
            notes.append(f"derived.{label}: no matching statement row; series absent")
        elif row in aliases and aliases.index(row) > 0:
            notes.append(f"derived.{label}: primary alias unmatched; used {row!r}")

    derived: dict = {}
    growth_nm: dict = {}  # {growth key: [ISO periods where growth is n/m]}
    field_rows = {"revenue": revenue_row, "earnings": earnings_row,
                  "gross_profit": gross_row, "operating_income": opinc_row}
    for key, aliases, frame_name in _GROWTH_FIELDS:
        field = {"revenue_growth": "revenue",
                 "earnings_growth": "earnings",
                 "gross_profit_growth": "gross_profit",
                 "operating_income_growth": "operating_income"}[key]
        row = field_rows[field]
        if row is None:
            derived[key] = {}
            continue
        series = _row_series(income, row, inc_dates)
        nm: list = []
        derived[key] = _yoy_pct(series, frequency, nm)
        if nm:
            growth_nm[key] = nm
            notes.append(f"{key}: n/m for {', '.join(p[:10] for p in nm)} — "
                         "negative/zero base or sign change; None, not a percentage")

    ocf_series = _row_series(cash, ocf_row, cash_dates) if ocf_row else {}
    fcf_series: dict = {}
    if fcf_row:
        fcf_series = _row_series(cash, fcf_row, cash_dates)
    elif ocf_row and capex_row:
        # A4 sign convention: Yahoo capex is a signed outflow (negative).
        ocf_cells = (cash or {}).get(ocf_row) or {}
        capex_cells = (cash or {}).get(capex_row) or {}
        for d in cash_dates:
            ocf_v = _num(ocf_cells.get(d))
            capex_v = _num(capex_cells.get(d))
            if ocf_v is None or capex_v is None:
                fcf_series[d.isoformat()] = None
            else:
                fcf_series[d.isoformat()] = (
                    ocf_v + capex_v if capex_v < 0 else ocf_v - capex_v)
        notes.append(
            "derived.free_cash_flow: 'Free Cash Flow' row absent; computed "
            "operating cash flow − |capex| per period")
    derived["operating_cash_flow"] = ocf_series
    derived["free_cash_flow"] = fcf_series

    # --- TTM ------------------------------------------------------------------ #
    ttm = None
    if frequency == "ttm":
        q_dates = dates_by_frame["income"]  # quarterly frame periods
        # income frame dates already capped at `years`; TTM needs the last 4.
        last4 = q_dates[-4:]
        if len(last4) < 4:
            notes.append(
                f"ttm: only {len(last4)} eligible quarter(s) available; "
                "TTM requires 4 complete quarters")
        else:
            ttm = {"periods_used": [d.isoformat() for d in last4],
                   "source": "yahoo quarterly frames (as reported)"}
            ttm_fields = (
                ("revenue", revenue_row, income, inc_dates),
                ("gross_profit", gross_row, income, inc_dates),
                ("earnings", earnings_row, income, inc_dates),
                ("operating_income", opinc_row, income, inc_dates),
                ("operating_cash_flow", ocf_row, cash, cash_dates),
                ("free_cash_flow", fcf_row, cash, cash_dates),
            )
            for fname, row, frame, fdates in ttm_fields:
                if row is None:
                    ttm[fname] = None
                    notes.append(f"ttm.{fname}: no matching statement row")
                    continue
                cells = (frame or {}).get(row) or {}
                vals = [_num(cells.get(d)) for d in last4]
                if all(v is not None for v in vals):
                    ttm[fname] = round(float(sum(v for v in vals if v is not None)), 4)
                else:
                    missing = sum(1 for v in vals if v is None)
                    ttm[fname] = None
                    notes.append(
                        f"ttm.{fname}: {missing} of 4 quarters missing a value")
            notes.append(
                "ttm: sums use as-reported Yahoo frames; no split/dividend "
                "corporate-action adjustment applied")

    return {"symbol": sym, "source": "yahoo",
            "generated_at_utc": _now_iso(), "frequency": frequency,
            "periods": [d.isoformat() for d in union],
            "income": income_out, "balance_sheet": balance_out,
            "cash_flow": cash_out, "derived": derived,
            "growth_not_meaningful": growth_nm, "ttm": ttm,
            "errors": errors, "notes": notes}


# -------------------------------------------------------------------------- #
# §3.1 financial_health
# -------------------------------------------------------------------------- #
def financial_health(symbol, frequency="quarterly", fetch=None) -> dict:
    """Balance-sheet liquidity/leverage, burn/runway, margins, dilution, distress.

    ``frequency`` selects the statement frame for the point-in-time ratios and
    profitability trends; the quarterly-native metrics (``cash_burn_quarterly``,
    ``cash_runway_quarters``, ``dilution_pct_yoy``) always come from the
    quarterly frame per the contract's quarter-based definitions. Every metric
    is None when its inputs are missing (never 0). ETFs get an all-None block
    plus a note (contract §3.1). ``as_of_period`` is the latest eligible
    balance-sheet period (look-ahead filtered, R5).
    """
    sym = _clean_symbol(symbol)
    if frequency not in ("annual", "quarterly"):
        raise ValueError(
            f"frequency must be 'annual' or 'quarterly', got {frequency!r}")
    notes: list = []
    errors: list = []

    parts = ["info", "statements_quarterly"]
    if frequency == "annual":
        parts.append("statements_annual")
    bundle, berrors = _get_bundle(sym, fetch, parts=tuple(parts))
    errors.extend(berrors)

    info = _bundle_info(bundle)
    qt_raw = str(info.get("quoteType") or "").strip().upper()
    if qt_raw == "ETF":
        notes.append(
            "etf: financial-health metrics are not applicable to funds; all "
            "metrics None")
        return _empty_health(sym, notes, errors)

    main_key = ("statements_annual" if frequency == "annual"
                else "statements_quarterly")
    income, balance, cash = _bundle_frames(bundle, main_key, notes)
    q_income, q_balance, q_cash = _bundle_frames(bundle, "statements_quarterly")

    today = _today_utc()
    bs_dates, dropped = _frame_dates(balance, 5, today)
    if dropped:
        notes.append(f"balance_sheet: {dropped} period(s) dated after today excluded")
    inc_dates, _ = _frame_dates(income, 5, today)
    as_of_period = bs_dates[-1].isoformat() if bs_dates else (
        inc_dates[-1].isoformat() if inc_dates else None)

    balance_rows = list((balance or {}).keys())
    income_rows = list((income or {}).keys())

    def latest(aliases, dates=None):
        return _latest_from(balance, aliases, dates if dates is not None else bs_dates)

    cash_val, _ = latest(CASH_ALIASES)
    debt_val, debt_row = latest(DEBT_ALIASES)
    if debt_val is None:
        lt, lt_row = latest(DEBT_COMPONENT_ALIASES[:1])
        st, st_row = latest(DEBT_COMPONENT_ALIASES[1:])
        if lt is not None and st is not None:
            debt_val = round(lt + st, 4)
            notes.append(
                "total_debt: 'Total Debt' row absent; summed Long Term Debt + "
                "Current Debt")
    equity_val, _ = latest(EQUITY_ALIASES)
    ca_val, _ = latest(CURRENT_ASSETS_ALIASES)
    cl_val, _ = latest(CURRENT_LIABILITIES_ALIASES)
    inv_val, _ = latest(INVENTORY_ALIASES)

    current_ratio = _ratio(ca_val, cl_val)
    quick_ratio = None
    if ca_val is not None and cl_val is not None and cl_val != 0:
        if inv_val is None:
            notes.append(
                "quick_ratio: inventory not reported by provider; None (not "
                "treated as zero — would silently equal current_ratio)")
        else:
            quick_ratio = _ratio(ca_val - inv_val, cl_val)
    debt_to_equity = None
    if debt_val is not None and equity_val is not None:
        if equity_val <= 0:
            notes.append("debt_to_equity: equity <= 0; ratio meaningless, None")
        else:
            debt_to_equity = _ratio(debt_val, equity_val)

    interest_val, _ = _latest_from(income, INTEREST_ALIASES, inc_dates)
    interest_coverage, ebit_val = _interest_coverage(income, inc_dates, notes)

    # R4 transparency: explain the major None metrics instead of degrading silently
    if cash_val is None:
        notes.append("cash_and_equivalents: no value in the selected balance-sheet "
                     "frame; None (not zero)")
    if debt_val is None:
        notes.append("total_debt: no 'Total Debt' (or Long Term + Current Debt) "
                     "value; None (not zero)")
    if equity_val is None:
        notes.append("stockholders equity: no value in the selected balance-sheet "
                     "frame; debt_to_equity None (not zero)")
    if cl_val is None:
        notes.append("current_liabilities: no value; current/quick ratios None "
                     "(not zero)")
    if interest_val is None:
        notes.append(
            "interest_coverage: no 'Interest Expense' value in the selected "
            f"{frequency} income frame (some issuers fold interest into Other "
            "Income/(Expense) in recent periods); None (not zero)")
    elif interest_val == 0:
        notes.append("interest_coverage: 'Interest Expense' is zero; ratio "
                     "undefined; None")
    elif ebit_val is None and not any(n.startswith("interest_coverage:") for n in notes):
        notes.append(
            "interest_coverage: no EBIT/Operating Income value in the selected "
            f"{frequency} income frame; None (not zero)")

    # --- quarterly-native metrics (always the quarterly frame) --------------- #
    q_cash_dates, _ = _frame_dates(q_cash, 5, today)
    q_cash_rows = list((q_cash or {}).keys())
    q_ocf_row = _find_row(q_cash_rows, OCF_ALIASES)
    q_fcf_row = _find_row(q_cash_rows, FCF_ALIASES)
    q_capex_row = _find_row(q_cash_rows, CAPEX_ALIASES)

    ocf_q = _row_series(q_cash, q_ocf_row, q_cash_dates) if q_ocf_row else {}
    cash_burn = None
    if len(q_cash_dates) >= 4:
        vals = [ocf_q.get(d.isoformat()) for d in q_cash_dates[-4:]]
        if all(v is not None for v in vals):
            cash_burn = round(sum(vals) / 4.0, 4)
        else:
            notes.append("cash_burn_quarterly: missing OCF in one of the last "
                         "4 quarters; None")
    else:
        notes.append(
            f"cash_burn_quarterly: only {len(q_cash_dates)} eligible quarter(s); "
            "requires 4")

    cash_runway = None
    if cash_burn is not None and cash_burn < 0 and cash_val is not None:
        cash_runway = _ratio(cash_val, abs(cash_burn))

    q_bs_dates, _ = _frame_dates(q_balance, 5, today)
    q_bs_rows = list((q_balance or {}).keys())
    shares_row = _find_row(q_bs_rows, SHARE_ALIASES)
    share_history: list = []
    if shares_row is None:
        notes.append("share_count_history: no 'Ordinary Shares Number' / "
                     "'Share Issued' row in the quarterly balance sheet")
    else:
        cells = (q_balance or {}).get(shares_row) or {}
        for d in q_bs_dates:
            v = _num(cells.get(d))
            if v is not None:
                share_history.append({"period": d.isoformat(), "shares": v})
    dilution_yoy = None
    if len(share_history) >= 5:
        latest_shares = share_history[-1]["shares"]
        prior_shares = share_history[-5]["shares"]  # 4 quarters earlier
        if prior_shares:
            dilution_yoy = round((latest_shares / prior_shares - 1.0) * 100.0, 4)

    # --- profitability trends (selected frame) -------------------------------- #
    rev_row = _find_row(income_rows, REVENUE_ALIASES)
    gross_row = _find_row(income_rows, GROSS_PROFIT_ALIASES)
    opinc_row = _find_row(income_rows, OPERATING_INCOME_ALIASES)
    earn_row = _find_row(income_rows, EARNINGS_ALIASES)

    def margin_series(row):
        if row is None or rev_row is None:
            return {}
        rev_cells = (income or {}).get(rev_row) or {}
        row_cells = (income or {}).get(row) or {}
        out = {}
        for d in inc_dates:
            rev_v = _num(rev_cells.get(d))
            m_v = _num(row_cells.get(d))
            if m_v is None or rev_v is None or rev_v == 0:
                out[d.isoformat()] = None
            else:
                out[d.isoformat()] = round(m_v / rev_v * 100.0, 4)
        return out

    profitability_trends = {
        "gross_margin": margin_series(gross_row),
        "operating_margin": margin_series(opinc_row),
        "net_margin": margin_series(earn_row),
    }

    # --- distress (heuristic; limitations documented) ------------------------- #
    fcf_q: dict = {}
    if q_fcf_row:
        fcf_q = _row_series(q_cash, q_fcf_row, q_cash_dates)
    elif q_ocf_row and q_capex_row:
        ocf_cells = (q_cash or {}).get(q_ocf_row) or {}
        capex_cells = (q_cash or {}).get(q_capex_row) or {}
        for d in q_cash_dates:
            o_v = _num(ocf_cells.get(d))
            c_v = _num(capex_cells.get(d))
            if o_v is None or c_v is None:
                fcf_q[d.isoformat()] = None
            else:
                fcf_q[d.isoformat()] = o_v + c_v if c_v < 0 else o_v - c_v
    streak = None
    if fcf_q and q_cash_dates:
        streak = 0
        for d in reversed(q_cash_dates):
            v = fcf_q.get(d.isoformat())
            if v is None:  # latest quarter missing → unknown, not 0
                streak = None
                break
            if v < 0:
                streak += 1
            else:
                break

    debt_trend = None
    debt_series = []
    if debt_row is not None:
        cells = (balance or {}).get(debt_row) or {}
        debt_series = [(_num(cells.get(d)), d) for d in bs_dates]
        debt_series = [(v, d) for v, d in debt_series if v is not None]
    if len(debt_series) >= 2:
        newest, oldest = debt_series[-1][0], debt_series[0][0]
        if oldest == 0:
            debt_trend = None
        else:
            change = (newest - oldest) / abs(oldest)
            debt_trend = "rising" if change > 0.01 else (
                "falling" if change < -0.01 else "flat")

    burning_cash = None if cash_burn is None else bool(cash_burn < 0)

    return {
        "symbol": sym,
        "as_of_period": as_of_period,
        "cash_and_equivalents": cash_val,
        "total_debt": debt_val,
        "net_debt": (round(debt_val - cash_val, 4)
                     if debt_val is not None and cash_val is not None else None),
        "current_ratio": current_ratio,
        "quick_ratio": quick_ratio,
        "debt_to_equity": debt_to_equity,
        "interest_coverage": interest_coverage,
        "cash_burn_quarterly": cash_burn,
        "cash_runway_quarters": cash_runway,
        "profitability_trends": profitability_trends,
        "share_count_history": share_history or None,
        "dilution_pct_yoy": dilution_yoy,
        "distress": {
            "negative_fcf_streak": streak,
            "debt_trend": debt_trend,
            "burning_cash": burning_cash,
            "limitations": list(DISTRESS_LIMITATIONS),
        },
        "errors": errors,
        "notes": notes,
    }


def _empty_health(sym, notes, errors) -> dict:
    """All-None health block (ETFs / no statement data) — block exists so the
    composer can carry the note; every metric None (never 0)."""
    return {
        "symbol": sym, "as_of_period": None,
        "cash_and_equivalents": None, "total_debt": None, "net_debt": None,
        "current_ratio": None, "quick_ratio": None, "debt_to_equity": None,
        "interest_coverage": None, "cash_burn_quarterly": None,
        "cash_runway_quarters": None,
        "profitability_trends": {"gross_margin": {}, "operating_margin": {},
                                 "net_margin": {}},
        "share_count_history": None, "dilution_pct_yoy": None,
        "distress": {"negative_fcf_streak": None, "debt_trend": None,
                     "burning_cash": None,
                     "limitations": list(DISTRESS_LIMITATIONS)},
        "errors": errors, "notes": notes,
    }


# -------------------------------------------------------------------------- #
# §3.1 company_research
# -------------------------------------------------------------------------- #
def company_research(symbol, fetch=None) -> dict:
    """Business profile + EDGAR research signals (links only, R3).

    ``name`` (additive over the contract's illustrative shape — the frozen
    composer reads ``profile["name"]`` for the package name) resolves
    longName → shortName → SEC entity name. ``segments``,
    ``customer_concentration`` and ``competitive_positioning`` are out of
    scope for v0.5 (deferred to v0.6, contract §8): always None + note.
    ``research_signals`` carries EDGAR full-text-search hits
    (``{"form", "filing_date", "accession", "url", "company"}`` — links only,
    the API exposes no snippets); the default path runs exactly 2 searches
    (backlog, government contract) against the entity name.
    """
    sym = _clean_symbol(symbol)
    notes: list = []
    errors: list = []
    bundle, berrors = _get_bundle(sym, fetch, parts=("info",))
    errors.extend(berrors)
    info = _bundle_info(bundle)
    if not info:
        errors.append("info: unavailable")
    if fetch is None and str(info.get("quoteType") or "").strip().upper() != "ETF":
        # SEC entity name + full-text searches describe a company; a fund
        # (SPY has a CIK) would spend 3 SEC calls for nothing (§1.1 budget)
        more, merrors = _get_bundle(sym, None, parts=("entity_name", "fts_backlog", "fts_gov"))
        bundle.update(more)
        errors.extend(merrors)

    name = info.get("longName") or info.get("shortName") or bundle.get("entity_name")
    if not name:
        notes.append("name: unavailable from Yahoo info or SEC entity name")

    qt_raw = str(info.get("quoteType") or "").strip().upper()
    if qt_raw == "ETF":
        notes.append(
            "etf: company-research fields describe the fund via Yahoo info; "
            "segments/customer concentration not applicable to funds")

    summary = info.get("longBusinessSummary")
    if isinstance(summary, str) and not summary.strip():
        summary = None

    backlog = bundle.get("fts_backlog")
    gov = bundle.get("fts_gov")
    if backlog is None:
        backlog = []
        notes.append("research_signals.backlog: unavailable (FTS not run or "
                     "entity/CIK unknown)")
    elif not backlog:
        notes.append("research_signals.backlog: no EDGAR full-text hits")
    if gov is None:
        gov = []
        notes.append("research_signals.government_contracts: unavailable "
                     "(FTS not run or entity/CIK unknown)")
    elif not gov:
        notes.append("research_signals.government_contracts: no EDGAR "
                     "full-text hits")

    notes.append(
        "segments: not yet available — needs primary filing documents "
        "(planned for v0.6)")
    notes.append(
        "customer_concentration: not yet available — needs primary filing "
        "documents (planned for v0.6)")
    notes.append(
        "competitive_positioning: not yet available (planned for v0.6); "
        "use Compare for a side-by-side with peers")

    return {
        "symbol": sym,
        "name": name,
        "business_summary": summary,
        "sector": info.get("sector") or None,
        "industry": info.get("industry") or None,
        "employees": _num(info.get("fullTimeEmployees")),
        "segments": None,
        "customer_concentration": None,
        "research_signals": {"backlog": backlog, "government_contracts": gov},
        "competitive_positioning": None,
        "errors": errors,
        "notes": notes,
    }