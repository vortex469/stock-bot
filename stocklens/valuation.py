"""Fundamental valuation: multiples, DCF calculator, scenarios, history (v0.5 §3.2).

Public API
----------
- ``multiples(symbol, fetch=None)`` — spot, P/E, forward P/E (spot / the
  NEXT-fiscal-year consensus EPS, Yahoo ``earnings_estimate`` row ``+1y``;
  fallback: sum of 4 forward quarterly estimates; never a single quarter), P/S, P/B, EV/EBITDA, EV/revenue, FCF yield,
  PEG. Every field is independently None-able; every present value carries a
  source label in ``sources`` (R4). Missing data → None + one note (R3; never
  zero, and no field is ever computed from another field's None).
- ``DCF_DEFAULTS`` — frozen assumption defaults (contract §3.2).
- ``dcf(symbol, assumptions=None, fetch=None)`` — two-stage DCF in deterministic
  closed form (formula frozen in §3.2, documented on :func:`dcf`). Missing
  ``base_fcf`` → None + note; missing ``shares`` → ``per_share`` None but the
  equity value is still returned; ``discount_rate <= terminal_growth`` →
  ValueError.
- ``SCENARIO_DELTAS`` / ``scenarios(symbol, fetch=None)`` — bullish / neutral /
  bearish DCFs with the frozen §3.2 deltas (bullish g+0.05, r−0.02; bearish
  g−0.05, r+0.02). Each entry carries its own ``assumptions_used``; an entry is
  None-with-note when it cannot be built.
- ``historical_valuation(symbol, years=5, as_of=None, fetch=None)`` — monthly
  trailing pe/ps/pb snapshots from price history × point-in-time statements
  (R5: only statement periods with ``period_end <=`` price date are used; the
  period-end approximation is stated in the payload ``method`` field).

Documented conventions where the contract leaves interpretation open
--------------------------------------------------------------------
- **DCF formula (frozen, §3.2)** — ``FCF_t = base_fcf * (1+g)^t`` for t=1..N;
  ``TV = FCF_N*(1+g_t)/(r−g_t)``; ``PV = Σ FCF_t/(1+r)^t + TV/(1+r)^N``;
  ``equity = PV − net_debt``; ``per_share = equity / shares``. In the payload,
  ``terminal_value`` is the undiscounted ``TV`` exactly as the formula line
  defines it, and ``enterprise_value`` is the total present value ``PV`` (so
  ``enterprise_value == present_value_fcfs + TV/(1+r)^N``).
- **r ≤ g_t guard** — the contract sketches this validation as a payload
  fragment (``per_share: None`` + an errors entry); the v0.5 dispatch mandates
  raising ``ValueError`` instead. The frozen message ``"discount rate must
  exceed terminal growth"`` is preserved verbatim, and the composer (§4) folds
  it into the package ``errors``.
- **Injectable fetch** — ``fetch=None`` fetches live from Yahoo (per-function
  call budget documented below). An injected ``fetch(symbol)`` must return a
  dict bundle with optional keys: ``info`` (Yahoo ``ticker.info`` shape),
  ``calendar`` (Yahoo ``ticker.calendar`` shape — ``"Earnings Average"`` feeds
  forward P/E), ``statements`` (``{"income", "balance_sheet", "cashflow"}``,
  raw DataFrames with row-label index / period-end columns, or
  ``data.get_financials``-shaped dicts of dicts), and ``history`` (a
  ``data.fetch_history`` payload or a bare OHLCV DataFrame with a ``close``
  column). Missing/unusable parts degrade to None + note, never to fabricated
  zeros. A fetch that raises or returns a non-dict is reported in ``errors``.
- **Yahoo call budget (fetch=None)** — multiples: info + calendar + 3
  quarterly statement frames; dcf/scenarios: info + 3 frames (scenarios
  computes all three DCFs from ONE bundle); historical_valuation: 3 frames +
  1 monthly price history.
- **Positive denominators** — ``ev_ebitda``, ``ev_revenue``, ``forward_pe``,
  ``peg`` and the historical pe/ps/pb series are computed only where the
  denominator is finite and strictly positive; otherwise None + note (a
  negative or zero denominator makes the ratio meaningless).
- **PEG** — ``pe / (growth × 100)`` with growth = ``info["earningsGrowth"]``
  (Yahoo's latest quarterly YoY earnings growth, expressed as a fraction);
  computed only when pe exists and growth is finite and > 0, else None + note.
- **historical month-end approximation** — each monthly price bar contributes
  one snapshot (last bar of a calendar month wins); the price date used for
  statement eligibility is the calendar month-end capped at ``as_of``, so no
  future period can influence an earlier month (R5). Point-in-time share
  counts come from the balance sheet, never from today's share count. Actual
  filing availability lags period end — stated in the payload ``method``.
- **Determinism (R1/§3.7)** — no wall clock inside calculations; ``as_of`` and
  the statement-eligibility cutoff are labels attached at the boundary. Same
  inputs ⇒ identical payloads.
"""
from __future__ import annotations

import calendar as _calendar
import math
from datetime import date, datetime, timezone

import pandas as pd

from . import provider as _provider
from . import data as _data

__all__ = [
    "DCF_DEFAULTS",
    "SCENARIO_DELTAS",
    "dcf",
    "historical_valuation",
    "multiples",
    "scenarios",
]

# Frozen defaults (contract §3.2) — override per call via ``assumptions``.
DCF_DEFAULTS = {
    "growth_rate": 0.10,
    "years": 10,
    "terminal_growth": 0.025,
    "discount_rate": 0.10,
}

# Frozen scenario deltas (contract §3.2): bullish g+0.05, r−0.02;
# bearish g−0.05, r+0.02. Applied on top of DCF_DEFAULTS.
SCENARIO_DELTAS = {
    "bullish": {"growth_rate": 0.05, "discount_rate": -0.02},
    "neutral": {},
    "bearish": {"growth_rate": -0.05, "discount_rate": 0.02},
}

_GUARD_MSG = "discount rate must exceed terminal growth"
_METHOD = "period-end approximation; actual filing availability lags"
_METHOD_SEC = ("filed-date point-in-time: SEC XBRL values count from their filing "
               "date; TTM = 4 consecutive first-disclosed quarters (fiscal Q4 = FY "
               "- Q1..Q3); shares split-adjusted to the price basis; prices are "
               "monthly closes adjusted for splits, not dividends")
#: Below this share of months with any ratio, the payload carries a note.
HIST_COVERAGE_NOTE_BELOW = 50.0

# Statement row labels to look for, in preference order (Yahoo variants).
_FCF_ROWS = ("Free Cash Flow",)
_NI_ROWS = ("Net Income", "Net Income Common Stockholders")
_REV_ROWS = ("Total Revenue", "Revenue")
_EQ_ROWS = ("Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest")
_DEBT_ROWS = ("Total Debt",)
_CASH_ROWS = (
    "Cash And Cash Equivalents",
    "Cash Cash Equivalents And Short Term Investments",
    "Cash Financial",
)
_SHARE_ROWS = ("Ordinary Shares Number", "Share Issued")

_ASSUMPTION_KEYS = (
    "base_fcf",
    "growth_rate",
    "years",
    "terminal_growth",
    "discount_rate",
    "net_debt",
    "shares",
)


# --------------------------------------------------------------------------- #
# small local helpers (deterministic; no network)
# --------------------------------------------------------------------------- #
def _today_utc() -> date:
    """Current UTC date — a boundary label only, never part of a calculation."""
    return datetime.now(timezone.utc).date()


def _num(v):
    """float or None (NaN/None/inf-safe). Never fabricates a number."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _clean_symbol(symbol: str) -> str:
    sym = str(symbol or "").strip().upper()
    if not sym:
        raise ValueError("symbol must be a non-empty ticker string")
    return sym


def _resolve_as_of(value) -> date:
    """date | datetime | ISO string -> date. None → current UTC date (label)."""
    if value is None:
        return _today_utc()
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise ValueError(
            f"as_of must be a date, datetime, or ISO date string, got {value!r}"
        ) from None


def _validate_years(years) -> int:
    if isinstance(years, bool) or not isinstance(years, (int, float)):
        raise ValueError(f"years must be a positive integer, got {years!r}")
    yf = float(years)
    if math.isnan(yf) or math.isinf(yf) or yf < 1 or yf != int(yf):
        raise ValueError(f"years must be a positive integer, got {years!r}")
    return int(yf)


#: Allowed explicit-forecast horizon for the DCF (inclusive).
DCF_YEARS_MIN, DCF_YEARS_MAX = 1, 20


def validate_dcf_overrides(assumptions) -> dict:
    """Validate caller DCF assumptions up front; returns the coerced dict.

    Raises ValueError (callers map it to HTTP 422 / CLI exit 2) for unknown
    keys, non-numeric/non-finite values or years outside 1–20. ``None``
    values are dropped.
    """
    if assumptions is None:
        return {}
    if not isinstance(assumptions, dict):
        raise ValueError(f"assumptions must be a dict, got {type(assumptions).__name__}")
    unknown = [k for k in assumptions if k not in _ASSUMPTION_KEYS]
    if unknown:
        raise ValueError(
            f"unknown assumption key(s): {sorted(unknown)}; valid keys: {list(_ASSUMPTION_KEYS)}")
    return {k: _validate_assumption(k, v) for k, v in assumptions.items() if v is not None}


def _validate_assumption(key: str, value):
    """Validate one caller-supplied DCF assumption; returns the coerced value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a number, got {value!r}")
    f = float(value)
    if math.isnan(f) or math.isinf(f):
        raise ValueError(f"{key} must be a finite number, got {value!r}")
    if key == "years":
        if f != int(f) or not DCF_YEARS_MIN <= f <= DCF_YEARS_MAX:
            raise ValueError(f"years must be an integer {DCF_YEARS_MIN}–{DCF_YEARS_MAX}, "
                             f"got {value!r}")
        return int(f)
    if key == "shares":
        if f <= 0:
            raise ValueError(f"shares must be a positive number, got {value!r}")
        return f
    return f


def _parse_period_end(key):
    """Timestamp/datetime/date/'YYYY-MM-DD[ ...]' -> date, else None."""
    if isinstance(key, datetime):
        return key.date()
    if isinstance(key, date):
        return key
    text = str(key).strip()
    if not text:
        return None
    head = text.split(" ")[0].split("T")[0]
    try:
        return date.fromisoformat(head)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# data bundle: default (Yahoo) and injected fetches
# --------------------------------------------------------------------------- #
def _fetch_info(symbol: str) -> dict:
    import yfinance as yf

    info = _provider.ticker(symbol).info
    return dict(info) if isinstance(info, dict) else {}


def _fetch_calendar(symbol: str) -> dict:
    import yfinance as yf

    cal = _provider.ticker(symbol).calendar
    return dict(cal) if isinstance(cal, dict) else {}


def _fetch_estimates(symbol: str) -> dict:
    """Consensus EPS estimates keyed by Yahoo period label → average EPS.

    Labels: ``0q`` current quarter, ``+1q`` next quarter, ``0y`` current
    fiscal year, ``+1y`` next fiscal year (Yahoo's "Next Year").
    """
    import yfinance as yf

    df = _provider.ticker(symbol).earnings_estimate
    if df is None or getattr(df, "empty", True) or "avg" not in df.columns:
        return {}
    return {str(k): _num(v) for k, v in df["avg"].items()}


#: Forward quarterly estimate labels summed when no fiscal-year estimate exists.
_FWD_QUARTERS = ("0q", "+1q", "+2q", "+3q")


def _forward_eps(estimates) -> tuple:
    """(eps, source_label, note) for forward P/E — never a single quarter.

    Primary: next-fiscal-year estimate (``+1y``). Fallback: the sum of four
    forward quarterly estimates, only when all four are present.
    """
    est = estimates if isinstance(estimates, dict) else {}
    fy = _num(est.get("+1y"))
    if fy is not None:
        return fy, "yahoo:earnings_estimate(+1y next fiscal year)", None
    quarters = [_num(est.get(q)) for q in _FWD_QUARTERS]
    if all(q is not None for q in quarters):
        return (sum(quarters), "derived:yahoo:earnings_estimate(sum 4 forward quarters)",
                None)
    have = sum(q is not None for q in quarters)
    return None, None, (
        "forward_pe: next-fiscal-year EPS estimate unavailable and only "
        f"{have} of 4 forward quarterly estimates present — None (a single "
        "quarter is never used as an annual denominator)")


def _fetch_statements(symbol: str) -> dict:
    return _data.get_financials(symbol, quarterly=True)


def _fetch_history(symbol: str, years: int) -> dict:
    # Split-adjusted, NOT dividend-adjusted: a historical multiple divides
    # the price actually paid that month. Dividend-adjusted closes shrink
    # past prices by every later distribution and understate past P/E, P/S
    # and P/B (more for high yielders and the further back the month).
    # The package's other monthly reader (dividends) asks for the default
    # 10y; asking for the same and trimming keeps it to ONE provider call
    # per package (contract §1.1 budget: price history ×1).
    if years > 10:
        return _data.fetch_history(symbol, "1mo", period=f"{years}y", auto_adjust=False)
    hist = _data.fetch_history(symbol, "1mo", auto_adjust=False)
    df = hist.get("df")
    if df is not None and not df.empty:
        import pandas as pd
        cutoff = df.index[-1] - pd.DateOffset(years=years)
        hist = dict(hist, df=df[df.index > cutoff])
    return hist


def _get_bundle(fetch, symbol: str, parts: tuple, years: int = 5):
    """Assemble the raw-data bundle. Returns ``(bundle, errors)``.

    ``fetch=None`` → one default Yahoo fetcher per requested part (failures
    become errors entries). An injected fetch is called as ``fetch(symbol)``
    and must return a dict; its optional keys are read permissively and
    anything missing/unusable degrades downstream to None + note.
    """
    if fetch is None:
        bundle: dict = {}
        errors: list[str] = []
        for part in parts:
            try:
                if part == "info":
                    bundle[part] = _fetch_info(symbol)
                elif part == "calendar":
                    bundle[part] = _fetch_calendar(symbol)
                elif part == "estimates":
                    bundle[part] = _fetch_estimates(symbol)
                elif part == "statements":
                    bundle[part] = _fetch_statements(symbol)
                elif part == "history":
                    bundle[part] = _fetch_history(symbol, years)
                else:  # pragma: no cover - internal parts list only
                    bundle[part] = None
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{part}: {type(exc).__name__}: {exc}")
        return bundle, errors
    try:
        fetched = fetch(symbol)
    except Exception as exc:  # noqa: BLE001
        return {}, [f"fetch: {type(exc).__name__}: {exc}"]
    if not isinstance(fetched, dict):
        return {}, [f"fetch: expected a dict bundle, got {type(fetched).__name__}"]
    return {part: fetched.get(part) for part in parts}, []


# --------------------------------------------------------------------------- #
# statement normalization + point-in-time lookups (R5)
# --------------------------------------------------------------------------- #
def _normalize_block(block):
    """Normalize one statement block to ``{row_label: {date: float|None}}``.

    Accepts a pandas DataFrame (index = row labels, columns = period ends —
    the raw yfinance shape) or a dict of dicts in EITHER orientation:
    ``{period: {row: value}}`` — the real ``data.get_financials`` shape,
    because ``DataFrame.to_dict()`` emits columns (periods) as outer keys —
    or ``{row: {period: value}}``. Orientation is detected by testing
    whether outer keys parse as period ends (row labels never do). Returns
    None when unusable/empty.
    """
    if block is None:
        return None
    out: dict = {}
    if isinstance(block, pd.DataFrame):
        for row in block.index:
            cells: dict = {}
            for col in block.columns:
                d = _parse_period_end(col)
                if d is None:
                    continue
                cells[d] = _num(block.loc[row, col])
            if cells:
                out[str(row)] = cells
    elif isinstance(block, dict):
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


def _find_row(rows: dict, candidates):
    """First candidate row label present (exact, then case-insensitive)."""
    if not rows:
        return None
    for cand in candidates:
        if cand in rows:
            return cand
    lower = {str(k).casefold(): k for k in rows}
    for cand in candidates:
        hit = lower.get(cand.casefold())
        if hit is not None:
            return hit
    return None


def _eligible_periods(rows: dict, row: str, as_of: date) -> list:
    """Period ends <= as_of with a present value, sorted newest first."""
    cells = rows.get(row) or {}
    return sorted(
        (d for d, v in cells.items() if d <= as_of and v is not None),
        reverse=True,
    )


def _ttm_flow(rows, row_candidates, as_of: date, n_quarters: int = 4):
    """Trailing sum of a flow row over the ``n_quarters`` latest eligible
    periods (``period_end <= as_of``; §3.6: fewer than 4 → None).

    Returns ``(value|None, periods_used, why)``.
    """
    if not rows:
        return None, [], "statements unavailable"
    row = _find_row(rows, row_candidates)
    if row is None:
        return None, [], f"row {'/'.join(row_candidates)} unavailable"
    # The latest n period ends in the FRAME (not just where this row has a
    # value): a missing middle quarter must void the TTM, never pull in an
    # older one (review R8; same rule as financial_statements' TTM).
    ends = sorted({d for cells in rows.values() if isinstance(cells, dict)
                   for d in cells if d <= as_of}, reverse=True)[:n_quarters]
    if len(ends) < n_quarters:
        return None, ends, f"fewer than {n_quarters} eligible periods ({len(ends)})"
    cells = rows[row]
    missing = [d for d in ends if cells.get(d) is None]
    if missing:
        return None, ends, (f"{row} missing for {', '.join(str(d) for d in missing)}; "
                            f"no TTM across a gap")
    asc = sorted(ends)
    if not all(75 <= (b - a).days <= 105 for a, b in zip(asc, asc[1:])):
        return None, ends, "latest quarters are not consecutive; no TTM"
    return math.fsum(cells[d] for d in ends), ends, None


def _latest_balance(rows, row_candidates, as_of: date):
    """``(value|None, period_end|None, why)`` for the latest eligible
    ``period_end <= as_of`` (point-in-time balance-sheet lookup)."""
    if not rows:
        return None, None, "statements unavailable"
    row = _find_row(rows, row_candidates)
    if row is None:
        return None, None, f"row {'/'.join(row_candidates)} unavailable"
    periods = _eligible_periods(rows, row, as_of)
    if not periods:
        return None, None, "no eligible period on or before as_of"
    return rows[row][periods[0]], periods[0], None


def _history_bars(hist):
    """Sorted ``[(date, close)]`` from a history payload (a
    ``data.fetch_history`` dict, a bare DataFrame, or None). None when
    unusable/empty — never fabricated."""
    if hist is None:
        return None
    df = hist.get("df") if isinstance(hist, dict) else hist
    if df is None:
        return None
    try:
        index = list(df.index)
        closes = list(df["close"])
    except Exception:  # noqa: BLE001 - missing index/close, wrong shape
        return None
    bars = []
    for d, c in zip(index, closes):
        pd_ = _parse_period_end(d)
        cv = _num(c)
        if pd_ is not None and cv is not None:
            bars.append((pd_, cv))
    if not bars:
        return None
    bars.sort(key=lambda bc: bc[0])
    return bars


def _monthly_snapshots(bars: list, years: int, as_of: date) -> list:
    """One snapshot per calendar month: ``[(month_key, price_date, close)]``.

    Rules (documented period-end approximation, R5 look-ahead guard):
    - bars dated after ``as_of`` are dropped;
    - the last bar of a calendar month wins (month-end close);
    - the price date used for statement eligibility is the calendar
      month-end capped at ``as_of`` (never a future date);
    - the window covers the last ``years * 12`` months up to as_of's month.
    """
    by_month: dict = {}
    for d, close in bars:
        if d > as_of:
            continue
        key = (d.year, d.month)
        if key not in by_month or d > by_month[key][0]:
            by_month[key] = (d, close)
    total = as_of.year * 12 + (as_of.month - 1)
    cutoff_year, cutoff_month0 = divmod(total - (years * 12 - 1), 12)
    cutoff_month = cutoff_month0 + 1
    out = []
    for (year, month) in sorted(by_month):
        if year < cutoff_year or (year == cutoff_year and month < cutoff_month):
            continue
        if (year, month) > (as_of.year, as_of.month):
            continue
        d, close = by_month[(year, month)]
        last_day = _calendar.monthrange(year, month)[1]
        price_date = min(date(year, month, last_day), as_of)
        out.append(((year, month), price_date, close))
    return out


# --------------------------------------------------------------------------- #
# DCF core (frozen §3.2 closed form)
# --------------------------------------------------------------------------- #
def _dcf_core(sym: str, bundle: dict, overrides: dict, derivations: dict) -> dict:
    """Resolve assumptions and compute the two-stage DCF.

    ``overrides``/``derivations`` hold caller-supplied (dcf) or frozen
    scenario-resolved values; everything else falls back to DCF_DEFAULTS.
    Raises ValueError for the r <= g_t guard (frozen message); missing data
    degrades to None + note and never raises (R3).
    """
    errors: list[str] = []
    notes: list[str] = []
    info = bundle.get("info") if isinstance(bundle.get("info"), dict) else {}
    statements = (
        bundle.get("statements") if isinstance(bundle.get("statements"), dict) else {}
    )
    income = _normalize_block(statements.get("income"))
    balance = _normalize_block(statements.get("balance_sheet"))
    cashflow = _normalize_block(statements.get("cashflow"))
    # Boundary label for statement eligibility (dcf is not point-in-time).
    as_of = _today_utc()

    used: dict = {}
    deriv: dict = {}
    # 1) rate/term assumptions: overrides -> DCF_DEFAULTS (frozen).
    for key in ("growth_rate", "years", "terminal_growth", "discount_rate"):
        if key in overrides:
            used[key] = overrides[key]
            deriv[key] = derivations.get(key, "caller-supplied")
        else:
            used[key] = DCF_DEFAULTS[key]
            deriv[key] = "DCF_DEFAULTS"
    # 2) frozen guard (contract §3.2), evaluated before any computation.
    if used["discount_rate"] <= used["terminal_growth"]:
        raise ValueError(_GUARD_MSG)
    # 3) base_fcf: overrides -> statements TTM -> info freeCashflow.
    if "base_fcf" in overrides:
        used["base_fcf"] = overrides["base_fcf"]
        deriv["base_fcf"] = derivations.get("base_fcf", "caller-supplied")
    else:
        fcf, periods, _why = _ttm_flow(cashflow, _FCF_ROWS, as_of)
        if fcf is not None:
            used["base_fcf"] = fcf
            deriv["base_fcf"] = (
                "derived:statements[cashflow:'Free Cash Flow'] TTM 4Q ending "
                f"{periods[0].isoformat()}"
            )
        else:
            info_fcf = _num(info.get("freeCashflow"))
            if info_fcf is not None:
                used["base_fcf"] = info_fcf
                deriv["base_fcf"] = "derived:yahoo:info[freeCashflow] (TTM)"
            else:
                used["base_fcf"] = None
                deriv["base_fcf"] = "unavailable"
                notes.append(
                    "free cash flow unavailable (no TTM statements or provider "
                    "figure) — DCF not computed"
                )
    # 4) net_debt: overrides -> latest balance sheet -> info. The balance
    #    sheet comes first so the DCF and financial_health report the same
    #    figure for the same date (AAPL: info gave 37.76B, undated, against
    #    the 2026-09-30 balance sheet's 43.81B).
    if "net_debt" in overrides:
        used["net_debt"] = overrides["net_debt"]
        deriv["net_debt"] = derivations.get("net_debt", "caller-supplied")
    else:
        debt, debt_at, _w1 = _latest_balance(balance, _DEBT_ROWS, as_of)
        debt_label = "Total Debt"
        if debt is None:
            lt, lt_at, _ = _latest_balance(balance, ("Long Term Debt",), as_of)
            st, st_at, _ = _latest_balance(balance, ("Current Debt",), as_of)
            if lt is not None and st is not None and lt_at == st_at:
                debt, debt_at, debt_label = lt + st, lt_at, "Long Term Debt + Current Debt"
        cash, cash_at, _w2 = _latest_balance(balance, _CASH_ROWS, as_of)
        total_debt = _num(info.get("totalDebt"))
        total_cash = _num(info.get("totalCash"))
        if debt is not None and cash is not None and debt_at == cash_at:
            used["net_debt"] = debt - cash
            deriv["net_debt"] = (
                f"balance sheet {debt_at.isoformat()} ({debt_label} − cash "
                "and equivalents)")
        elif total_debt is not None and total_cash is not None:
            used["net_debt"] = total_debt - total_cash
            deriv["net_debt"] = "derived:yahoo:info[totalDebt - totalCash] (balance sheet unavailable)"
        else:
            used["net_debt"] = None
            deriv["net_debt"] = "unavailable"
            notes.append("net debt unavailable — equity value not computed")
    # 5) shares: overrides -> info -> balance sheet (point-in-time, > 0).
    if "shares" in overrides:
        used["shares"] = overrides["shares"]
        deriv["shares"] = derivations.get("shares", "caller-supplied")
    else:
        shares = _num(info.get("sharesOutstanding"))
        share_src = "derived:yahoo:info[sharesOutstanding]"
        if shares is None:
            shares = _num(info.get("impliedSharesOutstanding"))
            share_src = "derived:yahoo:info[impliedSharesOutstanding]"
        if shares is None:
            shares, shares_at, _w3 = _latest_balance(balance, _SHARE_ROWS, as_of)
            share_src = (
                f"derived:statements[balance_sheet] at {shares_at.isoformat()} "
                f"({'/'.join(_SHARE_ROWS)})"
                if shares_at is not None
                else "unavailable"
            )
        if shares is not None and shares > 0:
            used["shares"] = shares
            deriv["shares"] = share_src
        else:
            used["shares"] = None
            deriv["shares"] = "unavailable"
            notes.append(
                "shares unavailable — per-share value not computed; "
                "equity value still returned"
            )
    # 6) assemble the payload; compute only when base_fcf exists (R3).
    assumptions_used = {
        "base_fcf": used["base_fcf"],
        "growth_rate": used["growth_rate"],
        "years": used["years"],
        "terminal_growth": used["terminal_growth"],
        "discount_rate": used["discount_rate"],
        "net_debt": used["net_debt"],
        "shares": used["shares"],
        "derivations": deriv,
    }
    if used["base_fcf"] is not None and used["base_fcf"] <= 0:
        notes.append(
            "DCF not meaningful: negative free cash flow (base_fcf "
            f"{used['base_fcf']:,.0f} <= 0) — growing a negative cash flow "
            "yields a negative value that inverts bull/bear; None, not computed")
    if used["base_fcf"] is None or used["base_fcf"] <= 0:
        return {
            "symbol": sym,
            "assumptions_used": assumptions_used,
            "present_value_fcfs": None,
            "terminal_value": None,
            "enterprise_value": None,
            "equity_value": None,
            "per_share": None,
            "source": "calculated",
            "errors": errors,
            "notes": notes,
        }
    base = used["base_fcf"]
    g = used["growth_rate"]
    r = used["discount_rate"]
    gt = used["terminal_growth"]
    n = used["years"]
    # Frozen formula (contract §3.2), character for character:
    #   FCF_t = base_fcf * (1+g)^t, t=1..N
    fcfs = [base * (1.0 + g) ** t for t in range(1, n + 1)]
    #   PV = Σ FCF_t/(1+r)^t + TV/(1+r)^N ;  TV = FCF_N*(1+g_t)/(r−g_t)
    pv_fcfs = math.fsum(
        fcf / (1.0 + r) ** t for t, fcf in enumerate(fcfs, start=1)
    )
    fcf_n = fcfs[-1]
    tv = fcf_n * (1.0 + gt) / (r - gt)
    enterprise = pv_fcfs + tv / (1.0 + r) ** n
    #   equity = PV − net_debt ;  per_share = equity / shares
    if used["net_debt"] is None:
        equity = None
        per_share = None
    else:
        equity = enterprise - used["net_debt"]
        per_share = equity / used["shares"] if used["shares"] is not None else None
    return {
        "symbol": sym,
        "assumptions_used": assumptions_used,
        "present_value_fcfs": pv_fcfs,
        "terminal_value": tv,
        "enterprise_value": enterprise,
        "equity_value": equity,
        "per_share": per_share,
        "source": "calculated",
        "errors": errors,
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
# Parent-company equity only: market cap prices the parent's shares, so
# minority interest (e.g. Up-C non-controlling units) is excluded.
_PB_EQ_ROWS = ("Stockholders Equity", "Common Stock Equity")


def _price_to_book(info: dict, statements: dict, as_of, notes: list):
    """``(pb|None, source|"n/m"|None)``: marketCap / latest stockholders'
    equity with period_end <= as_of. Equity <= 0 -> None + "n/m" note (a
    negative book makes P/B meaningless; Yahoo's priceToBook can still be
    positive, e.g. LUNR 8.17 against FY2025 equity of -748M)."""
    balance = _normalize_block(statements.get("balance_sheet"))
    eq, eq_at, _why = _latest_balance(balance, _PB_EQ_ROWS, as_of)
    eq = _num(eq)
    mcap = _num(info.get("marketCap"))
    if eq is not None and mcap is not None and mcap > 0:
        period = eq_at.isoformat() if hasattr(eq_at, "isoformat") else str(eq_at)
        if eq <= 0:
            notes.append(f"pb: n/m — stockholders' equity {eq:,.0f} <= 0 at {period}; "
                         "price-to-book not meaningful")
            return None, "n/m"
        return mcap / eq, f"calculated: marketCap / stockholders equity ({period})"
    info_pb = _num(info.get("priceToBook"))
    if info_pb is not None:
        notes.append("pb: statement equity or marketCap unavailable — Yahoo "
                     "priceToBook used as fallback")
        return info_pb, "yahoo:info (fallback)"
    notes.append("pb: no statement equity/marketCap and no priceToBook in info")
    return None, None


def multiples(symbol: str, fetch=None) -> dict:
    """Snapshot valuation multiples for *symbol* (contract §3.2).

    Returns ``{"symbol", "as_of", "spot", "pe", "forward_pe", "ps", "pb",
    "ev_ebitda", "ev_revenue", "fcf_yield", "peg", "sources", "errors",
    "notes"}``. Each field is independently None-able (R3: missing → None +
    one note, never zero); every present value carries a per-field source
    label in ``sources`` (R4). ``forward_pe`` = spot / next-fiscal-year EPS
    estimate (see :func:`_forward_eps`); ``fcf_yield`` = TTM FCF (statements 4Q, falling
    back to ``info["freeCashflow"]``) / ``info["marketCap"]``; ``peg`` =
    ``pe / (info["earningsGrowth"] × 100)`` only when pe exists and growth is
    finite and > 0. Default fetch (``fetch=None``): Yahoo info + calendar +
    3 quarterly statement frames + EPS estimates.
    """
    sym = _clean_symbol(symbol)
    errors: list[str] = []
    notes: list[str] = []
    bundle, fetch_errors = _get_bundle(fetch, sym, ("info", "estimates", "statements"))
    errors.extend(fetch_errors)
    info = bundle.get("info") if isinstance(bundle.get("info"), dict) else {}
    statements = (
        bundle.get("statements") if isinstance(bundle.get("statements"), dict) else {}
    )

    # as_of = spot date (label at the boundary; doubles as the TTM cutoff).
    as_of, as_of_note = _spot_date(info, bundle)
    if as_of_note:
        notes.append(as_of_note)

    spot = _num(info.get("currentPrice"))
    if spot is None:
        spot = _num(info.get("regularMarketPrice"))
    pe = _num(info.get("trailingPE"))
    ps = _num(info.get("priceToSalesTrailing12Months"))

    if spot is None:
        notes.append("spot: currentPrice/regularMarketPrice unavailable in info")
    if pe is None:
        notes.append("pe: trailingPE unavailable in info")
    if ps is None:
        notes.append("ps: priceToSalesTrailing12Months unavailable in info")

    # forward P/E: spot / next-fiscal-year EPS (never a single quarter).
    est, fwd_src, fwd_note = _forward_eps(bundle.get("estimates"))
    if est is None:
        forward_pe = None
        notes.append(fwd_note)
    elif est <= 0:
        forward_pe = None
        notes.append(
            "forward_pe: forward EPS estimate not positive — forward P/E undefined"
        )
    elif spot is None:
        forward_pe = None
        notes.append("forward_pe: spot unavailable")
    else:
        forward_pe = spot / est

    # P/B from our own latest balance sheet (Yahoo priceToBook only as a
    # labelled fallback when no statement equity / market cap exists).
    pb, pb_src = _price_to_book(info, statements, as_of, notes)
    not_meaningful = ["pb"] if pb is None and pb_src == "n/m" else []

    # EV-based multiples (computed where possible; positive denominators).
    ev = _num(info.get("enterpriseValue"))
    ebitda = _num(info.get("ebitda"))
    if ev is None or ebitda is None:
        ev_ebitda = None
        notes.append("ev_ebitda: enterpriseValue and/or ebitda unavailable in info")
    elif ebitda <= 0:
        ev_ebitda = None
        notes.append("ev_ebitda: ebitda not positive — EV/EBITDA undefined")
    else:
        ev_ebitda = ev / ebitda

    revenue = _num(info.get("totalRevenue"))
    if ev is None or revenue is None:
        ev_revenue = None
        notes.append("ev_revenue: enterpriseValue and/or totalRevenue unavailable in info")
    elif revenue <= 0:
        ev_revenue = None
        notes.append("ev_revenue: totalRevenue not positive — EV/revenue undefined")
    else:
        ev_revenue = ev / revenue

    # FCF yield: TTM FCF (statements) else info freeCashflow, over marketCap.
    cashflow = _normalize_block(statements.get("cashflow"))
    ttm_fcf, _fcf_periods, _why = _ttm_flow(cashflow, _FCF_ROWS, as_of)
    fcf_src = None
    if ttm_fcf is not None:
        fcf_src = "yahoo:statements+yahoo:info"
    else:
        ttm_fcf = _num(info.get("freeCashflow"))
        if ttm_fcf is not None:
            fcf_src = "yahoo:info"
    mcap = _num(info.get("marketCap"))
    if ttm_fcf is None:
        fcf_yield = None
        notes.append(
            "fcf_yield: TTM FCF unavailable (statements 'Free Cash Flow' / "
            "info freeCashflow)"
        )
    elif mcap is None or mcap <= 0:
        fcf_yield = None
        notes.append("fcf_yield: marketCap unavailable or non-positive in info")
    else:
        fcf_yield = ttm_fcf / mcap

    # PEG only when pe and a finite, positive growth input exist.
    growth = _num(info.get("earningsGrowth"))
    if pe is None:
        peg = None
        notes.append("peg: pe unavailable")
    elif growth is None:
        peg = None
        notes.append("peg: growth input (info earningsGrowth) unavailable")
    elif growth <= 0:
        peg = None
        notes.append("peg: growth input not positive — PEG undefined")
    else:
        peg = pe / (growth * 100.0)

    sources: dict = {}
    if spot is not None:
        sources["spot"] = "yahoo:info"
    if pe is not None:
        sources["pe"] = "yahoo:info"
    if forward_pe is not None:
        sources["forward_pe"] = fwd_src
    if ps is not None:
        sources["ps"] = "yahoo:info"
    if pb is not None:
        sources["pb"] = pb_src
    if ev_ebitda is not None:
        sources["ev_ebitda"] = "yahoo:info"
    if ev_revenue is not None:
        sources["ev_revenue"] = "yahoo:info"
    if fcf_yield is not None:
        sources["fcf_yield"] = fcf_src or "yahoo:info"
    if peg is not None:
        sources["peg"] = "derived:yahoo:info"

    return {
        "symbol": sym,
        "as_of": as_of.isoformat(),
        "spot": spot,
        "pe": pe,
        "forward_pe": forward_pe,
        "ps": ps,
        "pb": pb,
        "ev_ebitda": ev_ebitda,
        "ev_revenue": ev_revenue,
        "fcf_yield": fcf_yield,
        "peg": peg,
        "not_meaningful": not_meaningful,
        "sources": sources,
        "errors": errors,
        "notes": notes,
    }


def _spot_date(info: dict, bundle: dict):
    """(date, note|None) — the spot date: regularMarketTime, else the last
    history bar (injected bundle), else today (UTC label + note)."""
    ts = _num(info.get("regularMarketTime"))
    if ts is not None:
        try:
            return datetime.fromtimestamp(int(ts), timezone.utc).date(), None
        except (OverflowError, OSError, ValueError):
            pass
    bars = _history_bars(bundle.get("history")) if bundle.get("history") is not None else None
    if bars:
        return bars[-1][0], None
    return _today_utc(), "as_of: spot timestamp unavailable in info; using current UTC date"


def dcf(symbol: str, assumptions=None, fetch=None) -> dict:
    """Two-stage DCF for *symbol* (contract §3.2, deterministic closed form).

    Frozen formula::

        FCF_t = base_fcf * (1+g)^t, t=1..N
        TV    = FCF_N * (1+g_t) / (r - g_t)          # undiscounted
        PV    = Σ FCF_t/(1+r)^t + TV/(1+r)^N         # enterprise_value
        equity   = PV - net_debt
        per_share = equity / shares

    ``assumptions`` keys (all optional): ``base_fcf``, ``growth_rate``,
    ``years``, ``terminal_growth``, ``discount_rate``, ``net_debt``,
    ``shares``. Missing keys fall back to ``DCF_DEFAULTS`` (rate/term keys) or
    are derived from statements/info (``base_fcf``: TTM 'Free Cash Flow', else
    ``info['freeCashflow']``; ``net_debt``: info totalDebt−totalCash, else the
    balance sheet; ``shares``: info sharesOutstanding, else the balance
    sheet); every derivation is labelled in ``assumptions_used.derivations``.

    Degradation: ``discount_rate <= terminal_growth`` returns a payload
    with the frozen contract error message in ``errors`` (never raises);
    missing ``base_fcf`` → all values None + note (R3); missing ``net_debt`` → ``equity_value``/``per_share`` None +
    note; missing ``shares`` → ``per_share`` None but the equity value is
    still returned. Returns ``{"symbol", "assumptions_used",
    "present_value_fcfs", "terminal_value", "enterprise_value",
    "equity_value", "per_share", "source", "errors", "notes"}`` where
    ``terminal_value`` is the undiscounted TV and ``enterprise_value`` the
    total PV. Default fetch: Yahoo info + 3 quarterly statement frames.
    """
    sym = _clean_symbol(symbol)
    if assumptions is None:
        assumptions = {}
    if not isinstance(assumptions, dict):
        raise ValueError(f"assumptions must be a dict, got {type(assumptions).__name__}")
    unknown = [k for k in assumptions if k not in _ASSUMPTION_KEYS]
    if unknown:
        raise ValueError(
            f"unknown assumption key(s): {sorted(unknown)}; valid keys: {list(_ASSUMPTION_KEYS)}"
        )
    overrides: dict = {}
    derivations: dict = {}
    for key, value in assumptions.items():
        if value is None:
            continue
        overrides[key] = _validate_assumption(key, value)
        derivations[key] = "caller-supplied"
    # Frozen guard evaluated before any fetching (contract §3.2):
    # r <= g_t degrades to a payload carrying the frozen error message —
    # the public API never raises for it, so callers stay non-crashing.
    r_eff = overrides.get("discount_rate", DCF_DEFAULTS["discount_rate"])
    gt_eff = overrides.get("terminal_growth", DCF_DEFAULTS["terminal_growth"])
    if r_eff <= gt_eff:
        used: dict = {k: overrides.get(k, DCF_DEFAULTS.get(k)) for k in
                      ("growth_rate", "years", "terminal_growth",
                       "discount_rate")}
        for k in ("base_fcf", "net_debt", "shares"):
            used[k] = overrides.get(k)
        return {
            "symbol": sym,
            "assumptions_used": {**used, "derivations": {}},
            "present_value_fcfs": None,
            "terminal_value": None,
            "enterprise_value": None,
            "equity_value": None,
            "per_share": None,
            "source": "calculated",
            "errors": [_GUARD_MSG],
            "notes": [],
        }
    bundle, fetch_errors = _get_bundle(fetch, sym, ("info", "statements"))
    payload = _dcf_core(sym, bundle, overrides, derivations)
    payload["errors"] = fetch_errors + payload["errors"]
    return payload


def scenarios(symbol: str, fetch=None) -> dict:
    """Bullish / neutral / bearish DCFs with the frozen §3.2 deltas.

    ``{"bullish": <dcf with g+0.05, r−0.02>, "neutral": <dcf defaults>,
    "bearish": <dcf with g−0.05, r+0.02>}`` — deltas frozen in
    :data:`SCENARIO_DELTAS`; each entry carries its own ``assumptions_used``
    (labelled ``DCF_DEFAULTS[...] ± delta (scenario)``). All three DCFs are
    computed from ONE data bundle. An entry is None-with-note when it cannot
    be built (e.g. ``base_fcf`` unavailable, R3).
    """
    sym = _clean_symbol(symbol)
    errors: list[str] = []
    notes: list[str] = []
    bundle, fetch_errors = _get_bundle(fetch, sym, ("info", "statements"))
    errors.extend(fetch_errors)
    payload = {
        "symbol": sym,
        "bullish": None,
        "neutral": None,
        "bearish": None,
        "errors": errors,
        "notes": notes,
    }
    for name in ("bullish", "neutral", "bearish"):
        deltas = SCENARIO_DELTAS[name]
        overrides: dict = {}
        derivations: dict = {}
        for key, delta in deltas.items():
            overrides[key] = DCF_DEFAULTS[key] + delta
            derivations[key] = f"DCF_DEFAULTS[{key!r}] {delta:+} ({name})"
        try:
            entry = _dcf_core(sym, bundle, overrides, derivations)
        except Exception as exc:  # noqa: BLE001 - guard or unexpected failure
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        base_fcf = entry["assumptions_used"].get("base_fcf")
        if base_fcf is None:
            payload[name] = None
            notes.append(f"{name}: free cash flow unavailable — scenario not computed")
            continue
        if base_fcf <= 0:
            payload[name] = None
            notes.append(f"{name}: DCF not meaningful: negative free cash flow — "
                         "scenario not computed")
            continue
        payload[name] = entry
        errors.extend(entry["errors"])
        notes.extend(entry["notes"])
    errors.extend(enforce_scenario_order(payload))
    return payload


def enforce_scenario_order(entries: dict) -> list:
    """Invariant: bullish >= neutral >= bearish whenever all three exist.

    Compared on ``per_share`` (or ``enterprise_value`` when per-share is
    unavailable for any). On violation all three are set to None and an
    error is returned — an inverted scenario set is never shown.
    """
    trio = [entries.get(k) for k in ("bullish", "neutral", "bearish")]
    if not all(isinstance(e, dict) for e in trio):
        return []
    key = "per_share" if all(e.get("per_share") is not None for e in trio) \
        else "enterprise_value"
    vals = [e.get(key) for e in trio]
    if any(v is None for v in vals) or vals[0] >= vals[1] >= vals[2]:
        return []
    for k in ("bullish", "neutral", "bearish"):
        entries[k] = None
    return [f"scenario ordering violated on {key} (bullish {vals[0]:.4g}, "
            f"neutral {vals[1]:.4g}, bearish {vals[2]:.4g}) — scenarios withheld"]


def historical_valuation(symbol: str, years: int = 5, as_of=None, fetch=None) -> dict:
    """Monthly trailing pe/ps/pb snapshots from price history × point-in-time
    financials (contract §3.2, R5 look-ahead guard).

    For each month-end in the last ``years`` years (window ends at ``as_of``'
    month; default ``as_of`` = current UTC date), the latest statement periods
    with ``period_end <=`` price date are used: trailing pe = market cap / TTM
    net income, ps = market cap / TTM revenue (TTM = 4 eligible quarters, else
    None per §3.6), pb = market cap / latest book equity. Market cap uses the
    point-in-time share count from the balance sheet — never today's count.
    Bars dated after ``as_of`` are dropped before any computation, and the
    price date is the calendar month-end capped at ``as_of``.

    Returns ``{"symbol", "months": [{"month", "pe", "ps", "pb"}], "method",
    "errors", "notes"}``; ``months`` is None + note when history is
    unavailable. The ``method`` field states the documented period-end
    approximation: actual filing availability lags period end.
    """
    sym = _clean_symbol(symbol)
    years = _validate_years(years)
    as_of_date = _resolve_as_of(as_of)
    errors: list[str] = []
    notes: list[str] = []
    # Default path fetches statements lazily (only if the SEC source is
    # unavailable); an injected fetch supplies everything in one bundle.
    parts = (("history",) if fetch is None
             else ("statements", "history", "sec_history", "splits"))
    bundle, fetch_errors = _get_bundle(fetch, sym, parts, years=years)
    errors.extend(fetch_errors)
    payload = {
        "symbol": sym,
        "months": None,
        "method": _METHOD,
        "source": None,
        "coverage": None,
        "errors": errors,
        "notes": notes,
    }
    bars = _history_bars(bundle.get("history"))
    if not bars:
        notes.append("price history unavailable — historical valuation not computed")
        payload["coverage"] = None
        return payload
    # Deep source first: SEC XBRL first-disclosure facts (filed-date gated).
    from .sec_intel import _load_splits
    if fetch is not None:  # injected bundle: optional "sec_history"/"splits"
        sec_hist = bundle.get("sec_history")
        splits = _load_splits(sym, lambda _s: {"splits": bundle.get("splits")})
    else:
        from . import sec as _sec
        try:
            sec_hist = _sec.valuation_history_facts(sym)
        except Exception as exc:  # noqa: BLE001
            sec_hist = None
            errors.append(f"sec_history: {type(exc).__name__}: {exc}")
        splits = _load_splits(sym)
    if isinstance(sec_hist, dict) and (sec_hist.get("revenue") or sec_hist.get("net_income")):
        monthly = _monthly_snapshots(bars, years, as_of_date)
        payload.update(_historical_from_sec(sec_hist, monthly, splits, notes))
        payload["months"] = payload["months"] if monthly else None
        if not monthly:
            notes.append(f"no price history on or before as_of {as_of_date.isoformat()} "
                         f"within the last {years} year(s)")
        _attach_coverage(payload, notes)
        return payload
    notes.append("sec_history unavailable — using Yahoo statements (~5-7 quarters; "
                 "period-end approximation)")
    payload["source"] = "yahoo:statements+yahoo:monthly_closes"
    if fetch is None:
        try:
            bundle["statements"] = _fetch_statements(sym)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"statements: {type(exc).__name__}: {exc}")
    statements = (
        bundle.get("statements") if isinstance(bundle.get("statements"), dict) else {}
    )
    income = _normalize_block(statements.get("income"))
    balance = _normalize_block(statements.get("balance_sheet"))
    monthly = _monthly_snapshots(bars, years, as_of_date)
    if not monthly:
        notes.append(
            f"no price history on or before as_of {as_of_date.isoformat()} "
            f"within the last {years} year(s)"
        )
        return payload
    no_shares = no_ttm = nonpositive = 0
    months = []
    for (year, month), price_date, close in monthly:
        entry = {"month": f"{year:04d}-{month:02d}", "pe": None, "ps": None, "pb": None}
        shares, _sh_at, _w = _latest_balance(balance, _SHARE_ROWS, price_date)
        if shares is None or shares <= 0:
            no_shares += 1
            months.append(entry)
            continue
        mcap = close * shares
        ni, _nip, _nw = _ttm_flow(income, _NI_ROWS, price_date)
        rev, _revp, _rw = _ttm_flow(income, _REV_ROWS, price_date)
        eq, _eq_at, _ew = _latest_balance(balance, _EQ_ROWS, price_date)
        if ni is None or rev is None:
            no_ttm += 1
        pe = (mcap / ni) if (ni is not None and ni > 0) else None
        ps = (mcap / rev) if (rev is not None and rev > 0) else None
        pb = (mcap / eq) if (eq is not None and eq > 0) else None
        if (
            pe is None or ps is None or pb is None
        ) and ni is not None and rev is not None and eq is not None:
            nonpositive += 1
        entry["pe"], entry["ps"], entry["pb"] = pe, ps, pb
        months.append(entry)
    if no_shares:
        notes.append(
            f"pe/ps/pb None for {no_shares} month(s): point-in-time share "
            "count unavailable"
        )
    if no_ttm:
        notes.append(
            f"pe/ps None for {no_ttm} month(s): trailing sums need 4 eligible "
            "quarters (or the income row is unavailable)"
        )
    if nonpositive:
        notes.append(
            "ratios None where trailing earnings/revenue/book equity is "
            "non-positive (meaningless ratios)"
        )
    payload["months"] = months
    _attach_coverage(payload, notes)
    return payload


def _attach_coverage(payload: dict, notes: list) -> None:
    """coverage = % of months with each ratio present; note when < 50%."""
    months = payload.get("months") or []
    if not months:
        payload["coverage"] = None
        return
    n = len(months)

    def pct(pred):
        return round(100.0 * sum(1 for m in months if pred(m)) / n, 1)

    cov = {k: pct(lambda m, k=k: m.get(k) is not None) for k in ("pe", "ps", "pb")}
    cov["any"] = pct(lambda m: any(m.get(k) is not None for k in ("pe", "ps", "pb")))
    cov["months"] = n
    payload["coverage"] = cov
    if cov["any"] < HIST_COVERAGE_NOTE_BELOW:
        notes.append(f"coverage: only {cov['any']:.0f}% of {n} months have any multiple "
                     f"(pe {cov['pe']:.0f}%, ps {cov['ps']:.0f}%, pb {cov['pb']:.0f}%) — "
                     "fewer than half; treat the history as partial")


def _consecutive(quarters: list) -> bool:
    """True when quarter ends are ~one quarter apart (75–105 days each)."""
    ds = [q["_end"] for q in quarters]
    return all(75 <= (b - a).days <= 105 for a, b in zip(ds, ds[1:]))


def _historical_from_sec(sec_hist: dict, monthly: list, splits, notes: list) -> dict:
    """Monthly pe/ps/pb from first-disclosed XBRL facts, gated on filing date.

    A fact is usable for a month only when filed on or before that month's
    price date (true point-in-time — no period-end approximation). Shares:
    the latest outstanding instant or diluted weighted-average point filed by
    then (latest period end wins), split-adjusted by every split after its
    filing date (Yahoo monthly closes are split-adjusted to today's basis);
    data-error spikes are rejected with the sec_intel rule.
    """
    from .sec_intel import _clean_share_points

    def pts(key):
        out = []
        for p in sec_hist.get(key) or []:
            filed = _parse_period_end(p.get("filed"))
            end = _parse_period_end(p.get("end"))
            val = _num(p.get("val"))
            if filed is not None and end is not None and val is not None:
                out.append({**p, "_filed": filed, "_end": end, "val": val})
        return sorted(out, key=lambda p: p["_end"])

    rev, ni, eq = pts("revenue"), pts("net_income"), pts("equity")
    adj = []
    for p in pts("shares") + pts("shares_weighted"):
        factor = 1.0
        for d, r in splits or ():
            sd = _parse_period_end(d)
            if sd is not None and sd > p["_filed"] and r and r > 0:
                factor *= r
        adj.append({**p, "shares": p["val"] * factor, "period_end": p["end"],
                    "split_factor": factor})
    shares = sorted(_clean_share_points(adj, splits, notes), key=lambda p: p["_end"])

    def ttm(series, price_date):
        last4 = [q for q in series if q["_filed"] <= price_date][-4:]
        if len(last4) < 4 or not _consecutive(last4):
            return None
        return math.fsum(q["val"] for q in last4)

    def latest(series, price_date, key="val"):
        known = [p for p in series if p["_filed"] <= price_date]
        return known[-1][key] if known else None

    months, no_shares, no_ttm, nonpos = [], 0, 0, 0
    for (year, month), price_date, close in monthly:
        entry = {"month": f"{year:04d}-{month:02d}", "pe": None, "ps": None, "pb": None}
        sh = latest(shares, price_date, key="shares")
        if sh is None or sh <= 0:
            no_shares += 1
            months.append(entry)
            continue
        mcap = close * sh
        n_i, r_v = ttm(ni, price_date), ttm(rev, price_date)
        e_q = latest(eq, price_date)
        if n_i is None or r_v is None:
            no_ttm += 1
        if (n_i is not None and n_i <= 0) or (e_q is not None and e_q <= 0):
            nonpos += 1
        entry["pe"] = mcap / n_i if n_i is not None and n_i > 0 else None
        entry["ps"] = mcap / r_v if r_v is not None and r_v > 0 else None
        entry["pb"] = mcap / e_q if e_q is not None and e_q > 0 else None
        months.append(entry)
    if no_shares:
        notes.append(f"pe/ps/pb None for {no_shares} month(s): no share count filed "
                     "on or before the price date")
    if no_ttm:
        notes.append(f"pe/ps None for {no_ttm} month(s): fewer than 4 consecutive "
                     "quarters filed on or before the price date")
    if nonpos:
        notes.append(f"pe/pb None in {nonpos} month(s) where trailing earnings or book "
                     "equity is non-positive (meaningless ratio)")
    derived = sum(1 for q in rev + ni if q.get("derived"))
    if derived:
        notes.append(f"{derived} fiscal-Q4 value(s) derived as FY - (Q1+Q2+Q3)")
    return {"months": months, "method": _METHOD_SEC,
            "source": "sec_xbrl(first disclosure, filed-date gated)+yahoo:monthly_closes"}
