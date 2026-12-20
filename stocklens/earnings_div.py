"""StockLens v0.5.0 — F4 earnings_div: earnings + dividend intelligence.

Contract: ``docs/v05-contract.md`` §3.4 + §1 (frozen at ``d19cce7``).

Public API
----------
``earnings_intelligence(symbol, fetch=None) -> dict``
``dividend_intelligence(symbol, years=5, fetch=None) -> dict``

Data access (contract §1.1/§1.2 — same conventions as ``fundamentals.py``)
--------------------------------------------------------------------------
Every function takes an injectable ``fetch``. ``fetch=None`` uses the live
Yahoo Finance fetchers at the bottom of this module; an injected ``fetch`` is
called as ``fetch(symbol)`` and must return a dict bundle. Bundle keys are
read permissively (missing key → ``None`` + note, R3 — never fabricated,
never a silent zero); the injected path never touches the network.

Bundle keys consumed here (all optional):

* ``info``             — Yahoo ``Ticker.info`` dict (ETF detection, ETF extras
  fallback: category / fundFamily / totalAssets).
* ``earnings_dates``   — Yahoo ``Ticker.earnings_dates`` (DataFrame or list of
  records; index/columns per yfinance: "EPS Estimate", "Reported EPS"/"EPS
  Actual", "Surprise(%)"/"Surprise").
* ``calendar``         — Yahoo ``Ticker.calendar`` dict (stringified values
  acceptable; "Earnings Date" may be a list).
* ``recommendations``  — Yahoo ``Ticker.recommendations`` (DataFrame or list
  of records with strongBuy/buy/hold/sell/strongSell + "period").
* ``price_targets``    — Yahoo ``Ticker.analyst_price_targets`` dict.
* ``dividends``        — Yahoo ``Ticker.dividends`` (Series, dict {iso:
  amount}, or list of {"ex_date", "amount"} records; ex-date index).
* ``funds_data``       — Yahoo ETF ``funds_data`` (fund_overview /
  top_holdings / sector_weightings; ETFs only).
* ``monthly_closes``   — {ISO date: close} monthly price history used ONLY
  for the labelled ``total_return_proxy`` (price change + distributions over
  the overlapping window; NOT NAV — contract §3.4).

``growth_trends`` (earnings) and ``payout_ratio``/``coverage`` (dividends)
are computed through ``fundamentals.financial_statements`` (contract §3.4:
"via fundamentals.financial_statements"), passing the SAME ``fetch`` through.
An injected bundle therefore also needs ``statements_annual`` /
``statements_quarterly`` keys for those sub-blocks to be populated; without
them they degrade to empty/None + note (R3).

Budget (§1.1): default path = info×1, earnings_dates×1, calendar×1,
recommendations×1, price_targets×1 (earnings) and info×1, dividends×1,
funds_data×1 (ETFs only), monthly_closes×1, statements×6 annual + ×6 TTM
(dividends, via fundamentals). §8: production integrations MUST thread ONE
shared bundle per symbol into ``fetch`` for the package-wide budget.

Units (contract §3.5 scorer conventions, frozen):
* ``yoy_growth`` / ``cagr`` values are PERCENT numbers (12.5 == 12.5%).
* ``payout_ratio`` and ``coverage`` are NATIVE ratios (0.25 == 25%, 1.5x).
  ``coverage`` = TTM free cash flow / TTM dividends paid, BOTH IN DOLLARS
  (same 4 quarters, cash-flow statement); fallback = (TTM FCF / shares
  outstanding) / trailing-365-day DPS. |coverage| > COVERAGE_SANITY_MAX →
  None + note (unit-mismatch guard).
* ``total_return_proxy`` is a FRACTION over the available window
  (0.12 == +12%) — the scorer's rubric bands it at [-0.20, +0.40]; the
  field name deliberately carries no "pct" label.
* ``top_holdings`` "pct" and ``sector_weightings`` values are passed through
  as the provider emits them (funds_data emits fractions); the scorer
  percent-normalizes when sum/max > 1.5 (deterministic, noted there).

ETF handling (contract §3.4): earnings blocks are all None + note (the
provider returns empty for funds); dividends populate with fund-specific
extras under ``etf_extras`` (NAV history is unavailable → labelled proxy).
"""
from __future__ import annotations

import re

import math
from datetime import date, datetime, timedelta, timezone

# Shared infrastructure per contract §1.1 — earnings_div may import
# fundamentals (contract §1.1 dependency table) and data.
from . import provider as _provider
from . import data as _data
from .fundamentals import (_clean_symbol, _find_row, _normalize_frame, _num,
                           _parse_period_end, _today_utc, _yoy_pct)

__all__ = [
    "earnings_intelligence",
    "dividend_intelligence",
]

_PAY_DATE_NOTE = "payment dates not available from provider"
_NAV_NOTE = "NAV history not available from the data provider"
_PROXY_NOTE = ("total_return_proxy is a price-change + distributions proxy "
               "over the available window, not NAV")
_COMPOSITION = {
    "ordinary": None,
    "return_of_capital": None,
    "unknown": True,
    "note": ("market data does not classify distribution types; see fund "
             "tax documents"),
}

_EPS_ALIASES = ("Diluted EPS", "Basic EPS")
#: An EPS surprise % is a ratio to the estimate: below this |estimate| (or
#: when estimate and actual differ in sign) the % is noise (LUNR: est 0.01,
#: actual 0.10 -> +900%; est -0.01, actual 0.25 -> +2562%).
_SURPRISE_MIN_ABS_EST = 0.05
#: Cash-flow rows for dividends paid (dollars; Yahoo reports them negative).
_DIV_PAID_ALIASES = ("Cash Dividends Paid", "Common Stock Dividend Paid")
#: Coverage outside +/- this many times is treated as a unit error, not data.
COVERAGE_SANITY_MAX = 100.0


# --------------------------------------------------------------------------- #
# Small deterministic helpers
# --------------------------------------------------------------------------- #
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dividend_coverage(ttm: dict, info: dict, windowed: list, today, notes: list):
    """TTM FCF / TTM dividends paid — both dollars (see module Units).

    Primary: cash-flow 'dividends paid' over the SAME quarters as the TTM
    FCF. Fallback: FCF per share (info sharesOutstanding) / trailing-365-day
    DPS. Never divides dollars by a per-share amount.
    """
    ttm_block = ttm.get("ttm") or {}
    fcf = _num(ttm_block.get("free_cash_flow"))
    if fcf is None:
        notes.append("coverage: no TTM free cash flow from provider; None (not zero)")
        return None
    cov = src = None
    periods = list(ttm_block.get("periods_used") or [])
    cf = _normalize_frame(ttm.get("cash_flow"))
    row = _find_row(list(cf.keys()), _DIV_PAID_ALIASES) if cf else None
    if row and len(periods) == 4:
        cells = {(k.isoformat() if hasattr(k, "isoformat") else str(k)): v
                 for k, v in (cf[row] or {}).items()}
        vals = [_num(cells.get(p)) for p in periods]
        if all(v is not None for v in vals):
            paid = abs(sum(vals))
            if paid > 0:
                cov = fcf / paid
                src = f"TTM FCF / TTM '{row}' (dollars, quarters {periods[0]}..{periods[-1]})"
    if cov is None:
        shares = _num(info.get("sharesOutstanding"))
        ttm_dps = sum(d["amount"] for d in windowed
                      if d["ex_date"] > today - timedelta(days=365))
        if shares and shares > 0 and ttm_dps > 0:
            cov = (fcf / shares) / ttm_dps
            src = "FCF per share (TTM FCF / sharesOutstanding) / trailing-365d DPS"
        else:
            notes.append("coverage: neither TTM dividends paid (cash flow) nor "
                         "shares + trailing DPS available; None (not zero)")
            return None
    if abs(cov) > COVERAGE_SANITY_MAX:
        notes.append(f"coverage: computed {cov:,.1f}x is outside the +/-"
                     f"{COVERAGE_SANITY_MAX:g}x sanity range (likely unit "
                     "mismatch in provider data); None")
        return None
    notes.append(f"coverage: {src}")
    return round(cov, 4)


def _info(bundle) -> dict:
    info = bundle.get("info")
    return info if isinstance(info, dict) else {}


def _quote_type(bundle) -> str:
    return str(_info(bundle).get("quoteType") or "").strip().upper()


def _to_date(value):
    """Parse a period/date-ish value into a ``date`` (None when unparseable)."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return _parse_period_end(value)


def _median(values):
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    if n == 0:
        return None
    mid = n // 2
    if n % 2:
        return float(vals[mid])
    return (float(vals[mid - 1]) + float(vals[mid])) / 2.0


def _pstdev(values):
    vals = [float(v) for v in values]
    if not vals:
        return None
    mean = sum(vals) / len(vals)
    return math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))


def _surprise_pct(est, act, provider_pct):
    """``(pct|None, not_meaningful)`` for one EPS surprise.

    n/m when |estimate| < $0.05 or estimate and actual have opposite signs;
    otherwise the provider's percent is kept (it uses unrounded EPS)."""
    if est is None or act is None:
        return provider_pct, False
    if abs(est) < _SURPRISE_MIN_ABS_EST or est * act < 0:
        return None, True
    return provider_pct, False


# --------------------------------------------------------------------------- #
# Permissive normalizers for injected/live bundle shapes
# --------------------------------------------------------------------------- #
def _norm_earnings_dates(src):
    """-> list of {"date": date, "eps_estimate", "eps_actual", "surprise_pct"}
    sorted ascending. Accepts DataFrame, Series-of-rows, or list of dicts."""
    if src is None:
        return None
    rows = None
    if hasattr(src, "iterrows") and hasattr(src, "columns"):  # DataFrame
        rows = []
        for idx, row in src.iterrows():
            rec = {"date": idx}
            rec.update({str(k): v for k, v in row.items()})
            rows.append(rec)
    elif isinstance(src, dict):
        rows = []
        for k, v in src.items():
            rec = {"date": k}
            if isinstance(v, dict):
                rec.update(v)
            else:  # {date: eps} mapping
                rec["eps_estimate"] = v
            rows.append(rec)
    elif isinstance(src, (list, tuple)):
        rows = [dict(r) for r in src if isinstance(r, dict)]
    else:
        return None

    out = []
    for rec in rows:
        d = _to_date(rec.get("date"))
        if d is None:
            continue
        eps_est = _num(rec.get("EPS Estimate"))
        if eps_est is None:
            eps_est = _num(rec.get("eps_estimate"))
        eps_act = _num(rec.get("Reported EPS"))
        if eps_act is None:
            eps_act = _num(rec.get("EPS Actual"))
        if eps_act is None:
            eps_act = _num(rec.get("eps_actual"))
        surprise = _num(rec.get("Surprise(%)"))
        if surprise is None:
            surprise = _num(rec.get("Surprise"))
        if surprise is None:
            surprise = _num(rec.get("surprise_pct"))
        out.append({"date": d, "eps_estimate": eps_est,
                    "eps_actual": eps_act, "surprise_pct": surprise})
    out.sort(key=lambda r: r["date"])
    return out or None


def _norm_recommendations(src):
    """-> list of dicts with strong_buy/buy/hold/sell/strong_sell/period."""
    if src is None:
        return None
    rows = None
    if hasattr(src, "iterrows") and hasattr(src, "columns"):  # DataFrame
        rows = [{str(k): v for k, v in row.items()}
                for _, row in src.iterrows()]
    elif isinstance(src, (list, tuple)):
        rows = [dict(r) for r in src if isinstance(r, dict)]
    else:
        return None
    out = []
    for rec in rows:
        period = rec.get("period")
        out.append({
            "strong_buy": _num(rec.get("strongBuy")),
            "buy": _num(rec.get("buy")),
            "hold": _num(rec.get("hold")),
            "sell": _num(rec.get("sell")),
            "strong_sell": _num(rec.get("strongSell")),
            "period": str(period) if period is not None else None,
        })
    return out or None


def _norm_price_targets(src):
    if not isinstance(src, dict) or not src:
        return None
    out = {}
    any_val = False
    for key in ("current", "high", "low", "mean", "median"):
        val = _num(src.get(key))
        out[key] = val
        if val is not None:
            any_val = True
    return out if any_val else None


def _norm_dividends(src):
    """-> list of {"ex_date": date, "amount": float} sorted ascending."""
    if src is None:
        return None
    items = []
    if hasattr(src, "index") and hasattr(src, "items"):  # pandas Series
        for idx, val in src.items():
            items.append((idx, val))
    elif isinstance(src, dict):
        items = list(src.items())
    elif isinstance(src, (list, tuple)):
        for rec in src:
            if isinstance(rec, dict):
                items.append((rec.get("ex_date") or rec.get("date"),
                              rec.get("amount")))
    else:
        return None
    out = []
    for k, v in items:
        d = _to_date(k)
        amount = _num(v)
        if d is None or amount is None:
            continue
        out.append({"ex_date": d, "amount": amount})
    out.sort(key=lambda r: r["ex_date"])
    return out or None


def _norm_monthly_closes(src):
    """-> {date: close} (floats), from Series/dict/DataFrame-ish input."""
    if src is None:
        return None
    items = None
    if hasattr(src, "iterrows") and hasattr(src, "columns"):  # DataFrame
        if "close" in getattr(src, "columns", []):
            items = [(idx, row["close"]) for idx, row in src.iterrows()]
        else:
            items = [(idx, row.iloc[0]) for idx, row in src.iterrows()]
    elif hasattr(src, "index") and hasattr(src, "items"):  # pandas Series
        items = list(src.items())
    elif isinstance(src, dict):
        items = list(src.items())
    else:
        return None
    out = {}
    for k, v in items:
        d = _to_date(k)
        close = _num(v)
        if d is not None and close is not None:
            out[d] = close
    return out or None


def _norm_fund_overview(src):
    if src is None:
        return {}
    if hasattr(src, "to_dict") and not isinstance(src, dict):
        try:
            src = src.to_dict()
        except Exception:  # noqa: BLE001
            return {}
    if not isinstance(src, dict):
        return {}
    # Flatten yfinance to_dict() column-outer {col: {index: value}} shapes.
    if src and all(isinstance(v, dict) for v in src.values()):
        flat = {}
        for k, v in src.items():
            flat[str(k)] = next(iter(v.values())) if v else None
        src = flat
    return src


_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,11}$")


def _ticker_or_none(value):
    """A provider index label that is a ticker (funds_data indexes top
    holdings by symbol); RangeIndex integers and free text -> None."""
    if isinstance(value, str) and _TICKER_RE.match(value.strip()):
        return value.strip()
    return None


def _norm_top_holdings(src):
    """-> [{"symbol": str|None, "name": str, "pct": float|None}] (provider
    units preserved). ``symbol`` comes from the funds_data index (v0.8
    contract §1: previously dropped); names are never turned into symbols."""
    if src is None:
        return None
    rows = None
    if hasattr(src, "iterrows") and hasattr(src, "columns"):  # DataFrame
        cols = [str(c) for c in src.columns]
        sym_col = next((c for c in cols if c.lower() in ("symbol", "ticker")), None)
        name_col = next((c for c in cols if "name" in c.lower()), cols[0] if cols else None)
        pct_col = next((c for c in cols if c != name_col
                        and ("percent" in c.lower() or "pct" in c.lower()
                             or "weight" in c.lower())), None)
        rows = []
        for idx, row in src.iterrows():
            rows.append({"symbol": _ticker_or_none(row[sym_col] if sym_col else idx),
                         "name": row[name_col] if name_col else None,
                         "pct": row[pct_col] if pct_col else None})
    elif isinstance(src, dict):
        # {name: pct} mapping | {"Name": [...], "Holding Percent": [...]} |
        # yfinance to_dict() column-outer {col: {index: value}}
        vals = list(src.values())
        if vals and all(isinstance(v, (int, float)) for v in vals):
            rows = [{"name": str(k), "pct": v} for k, v in src.items()]
        else:
            names = src.get("Name") or src.get("name") or []
            pcts = (src.get("Holding Percent") or src.get("pct")
                    or src.get("weight") or [])
            rows = []
            if isinstance(names, dict):  # column-outer {col: {idx: value}}
                pk = pcts if isinstance(pcts, dict) else {}
                pkeys = list(pk.keys())
                for i, (k, nm) in enumerate(list(names.items())[:10]):
                    p = _num(pk.get(k))
                    if p is None and i < len(pkeys):
                        p = _num(pk[pkeys[i]])
                    rows.append({"symbol": _ticker_or_none(k), "name": nm, "pct": p})
            else:
                for i in range(max(len(names), len(pcts))):
                    rows.append({"name": names[i] if i < len(names) else None,
                                 "pct": pcts[i] if i < len(pcts) else None})
    elif isinstance(src, (list, tuple)):
        rows = []
        for rec in src:
            if not isinstance(rec, dict):
                continue
            name = rec.get("name") or rec.get("Name")
            pct = _num(rec.get("pct", rec.get("Holding Percent",
                                              rec.get("weight"))))
            rows.append({"symbol": _ticker_or_none(rec.get("symbol") or rec.get("Symbol")),
                         "name": str(name) if name is not None else None,
                         "pct": pct})
    else:
        return None
    out = []
    for rec in rows or []:
        name = rec.get("name")
        pct = _num(rec.get("pct"))
        if name is None and pct is None:
            continue
        out.append({"symbol": rec.get("symbol"),
                    "name": str(name) if name is not None else None,
                    "pct": pct})
    return out or None


# --------------------------------------------------------------------------- #
# Bundle plumbing (mirrors fundamentals.py conventions)
# --------------------------------------------------------------------------- #
def _fetch_earnings_dates(symbol):
    import yfinance as yf

    return _provider.ticker(symbol).earnings_dates


def _fetch_calendar(symbol):
    import yfinance as yf

    cal = _provider.ticker(symbol).calendar
    return cal if isinstance(cal, dict) and cal else None


def _fetch_recommendations(symbol):
    import yfinance as yf

    return _provider.ticker(symbol).recommendations


def _fetch_price_targets(symbol):
    import yfinance as yf

    pt = _provider.ticker(symbol).analyst_price_targets
    return pt if isinstance(pt, dict) else None


def _fetch_dividends(symbol):
    import yfinance as yf

    return _provider.ticker(symbol).dividends


def _fetch_monthly_closes(symbol):
    # Split-adjusted, NOT dividend-adjusted: the total-return proxy adds the
    # distributions back itself (adjusted closes counted them twice: SCHD
    # 76.3% instead of ~48% over five years).
    hist = _data.fetch_history(symbol, "1mo", auto_adjust=False)
    df = hist.get("df")
    if df is None or df.empty:
        return None
    return {idx.date(): float(row["close"]) for idx, row in df.iterrows()}


_PART_ORDER = ("info", "earnings_dates", "calendar", "recommendations",
               "price_targets", "dividends", "funds_data", "monthly_closes")


def _default_part(symbol, part, bundle):
    """Build one bundle part from live providers (fetch=None path only)."""
    if part == "info":
        from .fundamentals import _fetch_info

        return _fetch_info(symbol)
    if part == "earnings_dates":
        return _fetch_earnings_dates(symbol)
    if part == "calendar":
        return _fetch_calendar(symbol)
    if part == "recommendations":
        return _fetch_recommendations(symbol)
    if part == "price_targets":
        return _fetch_price_targets(symbol)
    if part == "dividends":
        return _fetch_dividends(symbol)
    if part == "funds_data":
        from .fundamentals import _fetch_funds_data

        return _fetch_funds_data(symbol)
    if part == "monthly_closes":
        return _fetch_monthly_closes(symbol)
    raise ValueError(f"unknown bundle part: {part!r}")


def _get_bundle(symbol, fetch, parts):
    """Resolve the data bundle. Returns (bundle_dict, errors_list).

    Injected ``fetch`` → called once as ``fetch(symbol)``; no network.
    ``fetch=None`` → live fetchers for the requested parts only."""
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


# --------------------------------------------------------------------------- #
# §3.4 earnings_intelligence
# --------------------------------------------------------------------------- #
def earnings_intelligence(symbol, fetch=None) -> dict:
    """Earnings calendar, surprises, estimates, ratings and price targets.

    Look-ahead (R5): ``surprises`` only contains rows dated ≤ today; future
    rows feed ``next_earnings_date``/``estimates`` (scheduled facts, not
    results). ETFs: all blocks None + note (contract §3.4).
    """
    sym = _clean_symbol(symbol)
    notes: list = []
    errors: list = []
    bundle, berrors = _get_bundle(
        sym, fetch,
        parts=("info", "earnings_dates", "calendar", "recommendations",
               "price_targets"))
    errors.extend(berrors)

    out: dict = {
        "symbol": sym,
        "next_earnings_date": None,
        "surprises": [],
        "estimates": {"next_eps_estimate": None, "next_revenue_estimate": None,
                      "revenue_estimate_range": None, "source": None},
        "ratings": None,
        "price_targets": None,
        "growth_trends": {"revenue_yoy": {}, "eps_yoy": {}},
        "growth_not_meaningful": {},  # {metric: [periods]} — n/m, not missing
        "errors": errors,
        "notes": notes,
    }

    qt = _quote_type(bundle)
    if qt == "ETF":
        out["estimates"] = None
        out["growth_trends"] = None
        notes.append("etf: earnings intelligence not applicable — Yahoo "
                     "returns no earnings_dates/calendar/recommendations for "
                     "funds; blocks None")
        return out

    today = _today_utc()
    ed = _norm_earnings_dates(bundle.get("earnings_dates"))
    cal = bundle.get("calendar") if isinstance(bundle.get("calendar"), dict) else {}
    if ed is None:
        notes.append("earnings_dates: unavailable from provider")

    # -- surprises (past rows only, R5) -------------------------------------
    past, future = [], []
    for rec in ed or []:
        (future if rec["date"] > today else past).append(rec)
    surprise_nm: list = []
    for rec in past:
        est, act = rec["eps_estimate"], rec["eps_actual"]
        pct, nm = _surprise_pct(est, act, rec["surprise_pct"])
        if nm:
            surprise_nm.append(rec["date"].isoformat())
        out["surprises"].append({
            # "period" is the report date from yahoo earnings_dates (kept for
            # the contract); "reported_date" names it for what it is.
            "period": rec["date"].isoformat(),
            "reported_date": rec["date"].isoformat(),
            "eps_estimate": est,
            "eps_actual": act,
            "surprise_pct": pct,
            "surprise_usd": (round(act - est, 4)
                             if est is not None and act is not None else None),
            "surprise_not_meaningful": nm,
            "methodology": "yahoo:earnings_dates",
        })
    if surprise_nm:
        notes.append(
            f"surprise_pct: n/m for {len(surprise_nm)} quarter(s) — EPS "
            f"estimate within ±${_SURPRISE_MIN_ABS_EST:.2f} of zero or of the "
            "opposite sign to actual; $ difference (surprise_usd) given instead")
    if ed is not None and not past:
        notes.append("surprises: no reported quarters in provider data")

    # -- next earnings date ---------------------------------------------------
    next_row = future[0] if future else None
    if next_row is not None:
        out["next_earnings_date"] = next_row["date"].isoformat()
    else:
        cal_dates = _cal_dates(cal.get("Earnings Date"))
        future_cal = [d for d in cal_dates if d >= today]
        if future_cal:
            out["next_earnings_date"] = min(future_cal).isoformat()
        elif cal_dates:
            notes.append("calendar Earnings Date is in the past (stale "
                         "provider data); next_earnings_date None")
        else:
            notes.append("next_earnings_date: no future row in "
                         "earnings_dates or calendar")

    # -- estimates -------------------------------------------------------------
    est: dict = {"next_eps_estimate": None, "next_revenue_estimate": None,
                 "revenue_estimate_range": None, "source": None}
    out["estimates"] = est
    eps_avg = _num(cal.get("Earnings Average"))
    rev_avg = _num(cal.get("Revenue Average"))
    rev_low = _num(cal.get("Revenue Low"))
    rev_high = _num(cal.get("Revenue High"))
    if next_row is not None and next_row["eps_estimate"] is not None:
        est["next_eps_estimate"] = next_row["eps_estimate"]
        est["source"] = "yahoo:earnings_dates"
    elif eps_avg is not None:
        est["next_eps_estimate"] = eps_avg
        est["source"] = "yahoo:calendar"
    est["next_revenue_estimate"] = rev_avg
    if rev_low is not None and rev_high is not None:
        est["revenue_estimate_range"] = [rev_low, rev_high]
    if est["next_eps_estimate"] is None and est["next_revenue_estimate"] is None:
        est["source"] = None
        notes.append("estimates: provider returned no EPS/revenue estimates")

    # -- ratings ----------------------------------------------------------------
    recs = _norm_recommendations(bundle.get("recommendations"))
    if recs:
        row = next((r for r in recs if r["period"] == "0m"), recs[-1])
        out["ratings"] = row
    else:
        notes.append("ratings: no analyst recommendations from provider")

    # -- price targets -------------------------------------------------------------
    out["price_targets"] = _norm_price_targets(bundle.get("price_targets"))
    if out["price_targets"] is None:
        notes.append("price_targets: unavailable from provider")

    # -- growth trends (via fundamentals.financial_statements, contract §3.4) ----
    from . import fundamentals as _fundamentals

    try:
        stmts = _fundamentals.financial_statements(sym, frequency="annual",
                                                   years=5, fetch=fetch)
    except Exception as exc:  # noqa: BLE001
        stmts = None
        notes.append(f"growth_trends: financial_statements failed: "
                     f"{type(exc).__name__}: {exc}")
    if isinstance(stmts, dict):
        derived = stmts.get("derived") or {}
        out["growth_trends"]["revenue_yoy"] = derived.get("revenue_growth") or {}
        rev_nm = (stmts.get("growth_not_meaningful") or {}).get("revenue_growth")
        if rev_nm:
            out["growth_not_meaningful"]["revenue_yoy"] = list(rev_nm)
        inc = _normalize_frame(stmts.get("income"))
        eps_row = _find_row(list(inc.keys()), _EPS_ALIASES) if inc else None
        if eps_row:
            periods = sorted({d for cells in inc.values()
                              if isinstance(cells, dict) for d in cells})
            series = {d.isoformat(): _num(inc[eps_row].get(d)) for d in periods}
            eps_nm: list = []
            out["growth_trends"]["eps_yoy"] = _yoy_pct(series, "annual", eps_nm)
            if eps_nm:
                out["growth_not_meaningful"]["eps_yoy"] = eps_nm
                notes.append(f"eps_yoy: n/m for {', '.join(p[:10] for p in eps_nm)} — "
                             "negative/zero base or sign change")
            if eps_row != "Diluted EPS":
                notes.append(f"eps_yoy: used EPS row {eps_row!r} (primary "
                             "'Diluted EPS' unmatched)")
        else:
            _sec_eps_yoy(sym, out, notes,
                         sorted(out["growth_trends"]["revenue_yoy"]))
        if not out["growth_trends"]["revenue_yoy"]:
            notes.append("revenue_yoy: no eligible annual periods")

    return out


def _sec_eps_yoy(sym, out, notes, yahoo_periods):
    """EPS YoY from SEC fiscal-year diluted EPS when Yahoo has no EPS row.
    SEC fiscal year ends (AAPL 2026-09-26) are keyed to the matching Yahoo
    period (2026-09-30) when within 10 days, so the rows line up."""
    from . import sec as _sec
    try:
        pts = _sec.annual_eps(sym)
    except Exception as exc:  # noqa: BLE001
        pts = None
        notes.append(f"eps_yoy: SEC EPS lookup failed: {type(exc).__name__}: {exc}")
    if not pts:
        notes.append("eps_yoy: no EPS from Yahoo statements or SEC filings; "
                     "None per row, not zero")
        return
    ydates = [date.fromisoformat(p) for p in yahoo_periods]

    def key(end_iso):
        e = date.fromisoformat(end_iso)
        near = [d for d in ydates if abs((d - e).days) <= 10]
        return (near[0] if near else e).isoformat()

    series = {key(p["period_end"]): p["eps"] for p in pts}
    keep = sorted(series)[-5:]  # same 5-year span as the statements
    series = {k: series[k] for k in keep}
    eps_nm: list = []
    out["growth_trends"]["eps_yoy"] = _yoy_pct(series, "annual", eps_nm)
    if eps_nm:
        out["growth_not_meaningful"]["eps_yoy"] = eps_nm
        notes.append(f"eps_yoy: n/m for {', '.join(p[:10] for p in eps_nm)} — "
                     "negative/zero base or sign change")
    methods = sorted({p["method"] for p in pts if key(p["period_end"]) in series})
    notes.append("eps_yoy: Yahoo has no EPS row; computed from SEC fiscal-year "
                 "diluted EPS (" + "; ".join(methods) + ")")


def _cal_dates(value):
    """Parse calendar date values (string or list) into sorted dates."""
    if value is None:
        return []
    vals = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for v in vals:
        d = _to_date(v)
        if d is not None:
            out.append(d)
    return sorted(out)


# --------------------------------------------------------------------------- #
# §3.4 dividend_intelligence
# --------------------------------------------------------------------------- #
def dividend_intelligence(symbol, years=5, fetch=None) -> dict:
    """Distribution history, growth, payout/coverage, composition, ETF extras.

    ``years`` scopes the analysis window (distributions older than the window
    are listed as omitted in ``notes``, never silently dropped). Pay dates
    are not available from market data (contract §3.4). ETFs carry
    ``etf_extras`` with a labelled ``total_return_proxy`` (fraction).
    """
    sym = _clean_symbol(symbol)
    if not isinstance(years, int) or isinstance(years, bool) or years < 1:
        raise ValueError(f"years must be a positive int, got {years!r}")
    notes: list = []
    errors: list = []
    bundle, berrors = _get_bundle(
        sym, fetch,
        parts=("info", "dividends", "monthly_closes", "calendar"))
    errors.extend(berrors)

    qt = _quote_type(bundle)
    is_etf = qt == "ETF"
    if is_etf and fetch is None and bundle.get("funds_data") is None:
        # ETF-only part: not fetched for companies (contract §1.1 budget)
        try:
            bundle["funds_data"] = _default_part(sym, "funds_data", bundle)
        except Exception as exc:  # noqa: BLE001 — degrade, never fatal
            errors.append(f"funds_data: {type(exc).__name__}: {exc}")

    out: dict = {
        "symbol": sym,
        "distributions": [],
        "pay_date_source_note": _PAY_DATE_NOTE,
        "annual_totals": {},
        "yoy_growth": {},
        "cagr": None,
        "frequency": None,
        "variable_distributions": None,  # bool when determinable (contract amended 2026-12-20)
        "partial_years": [],
        "trailing_yield": None,         # percent: last year of payments / price
        "trailing_yield_basis": None,
        "forward_yield": None,          # percent: provider forward rate / price
        "forward_yield_source": None,
        "payout_ratio": None,
        "coverage": None,
        "composition": dict(_COMPOSITION),
        "upcoming": {"ex_dividend_date": None, "dividend_date": None},
        "etf_extras": None,
        "errors": errors,
        "notes": notes,
    }

    # -- distributions + window ---------------------------------------------------
    today = _today_utc()
    dists = _norm_dividends(bundle.get("dividends"))
    if dists is None:
        notes.append("dividends: unavailable from provider (or symbol pays "
                     "none); empty list — no fabricated amounts")
        dists = []
    cutoff = today - timedelta(days=int(round(365.25 * years)))
    windowed = [d for d in dists if d["ex_date"] >= cutoff]
    omitted = len(dists) - len(windowed)
    out["distributions"] = [{"ex_date": d["ex_date"].isoformat(),
                             "amount": d["amount"]} for d in windowed]
    if omitted:
        notes.append(f"distributions: {omitted} payment(s) older than the "
                     f"{years}-year window omitted from the analysis")
    if not dists:
        notes.append("no dividend distributions in provider data "
                     "(non-payer or ETF with no history)")

    amounts_by_year: dict = {}
    for d in windowed:
        amounts_by_year[d["ex_date"].year] = \
            amounts_by_year.get(d["ex_date"].year, 0.0) + d["amount"]
    out["annual_totals"] = {y: round(v, 4)
                            for y, v in sorted(amounts_by_year.items())}

    years_sorted = sorted(out["annual_totals"])
    # Growth only between calendar years lying wholly inside the window: a
    # year cut by the window start or still running (e.g. 2026 on
    # 2026-12-19) compares a partial total against a full one.
    complete = [y for y in years_sorted
                if date(y, 1, 1) >= cutoff and date(y, 12, 31) <= today]
    out["partial_years"] = [y for y in years_sorted if y not in complete]
    if out["partial_years"] and len(complete) >= 1:
        notes.append(
            "yoy_growth/cagr: " + ", ".join(str(y) for y in out["partial_years"])
            + f" not a full calendar year inside the window ({cutoff.isoformat()}"
            f" to {today.isoformat()}); excluded from growth")
    yoy: dict = {}
    for y in complete:
        prev = out["annual_totals"].get(y - 1) if (y - 1) in complete else None
        cur = out["annual_totals"][y]
        if prev is not None and prev > 0 and cur >= 0:  # positive base only
            yoy[str(y)] = round((cur / prev - 1.0) * 100.0, 4)
    out["yoy_growth"] = yoy

    if len(complete) >= 2:
        first_y, last_y = complete[0], complete[-1]
        first_v = out["annual_totals"][first_y]
        last_v = out["annual_totals"][last_y]
        span = last_y - first_y
        if span > 0 and first_v > 0 and last_v > 0:
            out["cagr"] = round(((last_v / first_v) ** (1.0 / span) - 1.0)
                                * 100.0, 4)
        else:
            notes.append("cagr: non-positive baseline or single-year span; "
                         "None (not zero)")
    else:
        notes.append("cagr: fewer than 2 full distribution years in window; None")

    # -- frequency (median inter-payment interval, contract §3.4 bands) ----------
    if len(windowed) >= 2:
        gaps = [(windowed[i + 1]["ex_date"] - windowed[i]["ex_date"]).days
                for i in range(len(windowed) - 1)]
        med = _median(gaps)
        if med is None:
            out["frequency"] = None
            notes.append("frequency: undetermined inter-payment interval; "
                         "None")
        else:
            if med <= 9:
                out["frequency"] = "weekly"
            elif med <= 40:
                out["frequency"] = "monthly"
            elif med <= 100:
                out["frequency"] = "quarterly"
            elif med <= 400:
                out["frequency"] = "annual"
            else:
                out["frequency"] = "irregular"
            notes.append(f"frequency: median inter-payment interval "
                         f"{med:.1f}d over {len(gaps)} gap(s)")
    else:
        notes.append("frequency: fewer than 2 payments in window; None")

    # -- variability (CV of the last ≤12 amounts > 0.15) ---------------------------
    last_amounts = [d["amount"] for d in windowed[-12:]]
    if len(last_amounts) >= 2:
        mean = sum(last_amounts) / len(last_amounts)
        std = _pstdev(last_amounts)
        if mean > 0 and std is not None:
            cv = std / mean
            out["variable_distributions"] = bool(cv > 0.15)
            notes.append(f"variable_distributions: CV {cv:.4f} over "
                         f"{len(last_amounts)} payment(s) (threshold 0.15)")
        else:
            notes.append("variable_distributions: mean amount is zero; "
                         "None (undefined CV)")
    else:
        notes.append("variable_distributions: fewer than 2 payments; None "
                     "(undetermined — not scored as stable)")

    # -- trailing / forward yield ---------------------------------------------------
    _yields(out, windowed, _info(bundle), today, notes)

    # -- payout ratio + coverage (companies only, via fundamentals) ----------------
    if not is_etf:
        from . import fundamentals as _fundamentals

        # Payout = DPS over the SAME 12 months as the EPS denominator (the
        # latest calendar year is usually still running: review R4).
        def _dps_for(end):
            start = end - timedelta(days=365)
            return round(sum(d["amount"] for d in dists if start < d["ex_date"] <= end), 6)
        eps_end, eps_basis = None, None
        try:
            ann = _fundamentals.financial_statements(sym, frequency="annual",
                                                     years=2, fetch=fetch)
            ttm = _fundamentals.financial_statements(sym, frequency="ttm",
                                                     fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            ann = ttm = None
            notes.append(f"payout/coverage: financial_statements failed: "
                         f"{type(exc).__name__}: {exc}")
        if isinstance(ann, dict):
            inc = _normalize_frame(ann.get("income"))
            eps_row = _find_row(list(inc.keys()), _EPS_ALIASES) if inc else None
            eps_val = None
            if eps_row:
                eps_dates = sorted({d for cells in inc.values()
                                    if isinstance(cells, dict)
                                    for d in cells})
                eps_val = _num(inc[eps_row].get(eps_dates[-1])) if eps_dates else None
                if eps_val is not None and eps_val > 0:
                    eps_end = _to_date(eps_dates[-1])
                    eps_basis = f"fiscal year ending {eps_dates[-1]}"
            if eps_val is None or eps_val <= 0:
                # Documented fallback (A4 pattern): Yahoo income statements
                # often carry no EPS row; info.trailingEps (TTM per share)
                # is the honest available denominator — label the mismatch.
                trail = _num(_info(bundle).get("trailingEps"))
                if trail is not None and trail > 0:
                    eps_val = trail
                    eps_end, eps_basis = today, "trailing 12 months"
                    notes.append("payout_ratio: annual EPS unavailable from "
                                 "statements; using info.trailingEps (TTM "
                                 "per share) with trailing-12-month dividends")
            dps = _dps_for(eps_end) if (dists and eps_end is not None) else None
            if dps is not None and dps > 0 and eps_val is not None and eps_val > 0:
                out["payout_ratio"] = round(dps / eps_val, 4)
                notes.append(f"payout_ratio: dividends per share with ex-dates in the "
                             f"{eps_basis} ({dps:g}) / EPS ({eps_val:g})")
            elif dists and dps == 0:
                notes.append(f"payout_ratio: no dividends with ex-dates in the "
                             f"{eps_basis}; None (not zero)")
            elif dists:
                notes.append("payout_ratio: no positive annual EPS from "
                             "provider; None (not zero)")
        if isinstance(ttm, dict) and dists:
            out["coverage"] = _dividend_coverage(ttm, _info(bundle), windowed,
                                                 today, notes)

    # -- upcoming ex-dividend (provider-dependent; usually None) ---------------------
    cal = bundle.get("calendar") if isinstance(bundle.get("calendar"), dict) else {}
    ex_cal = _cal_dates(cal.get("Ex-Dividend Date"))
    future_ex = [d for d in ex_cal if d >= today]
    if future_ex:
        out["upcoming"]["ex_dividend_date"] = min(future_ex).isoformat()
    else:
        notes.append("upcoming: the provider gives no future ex-dividend or "
                     "payment date; both None")

    # -- ETF extras ------------------------------------------------------------------
    if is_etf:
        out["etf_extras"] = _etf_extras(bundle, windowed, notes, errors)

    return out


#: Payments per year by detected frequency (trailing yield sums this many).
_PAYMENTS_PER_YEAR = {"weekly": 52, "monthly": 12, "quarterly": 4, "annual": 1}


def _yields(out, windowed, info, today, notes):
    """Trailing yield = the last year's worth of distributions / price
    (quarterly payer: last 4), percent. Forward yield = the provider's
    forward annual dividend rate / price, only when it gives one (Yahoo has
    none for funds; its ETF "dividendYield" is trailing, so it is not used).
    Both None + note when not computable; nothing for non-payers."""
    if not windowed:
        return
    price = None
    for key in ("regularMarketPrice", "currentPrice", "previousClose"):
        price = _num(info.get(key))
        if price is not None and price > 0:
            break
    if price is None or price <= 0:
        notes.append("yields: no current price from provider; None")
        return
    n = _PAYMENTS_PER_YEAR.get(out.get("frequency"))
    if n is None:
        notes.append("trailing_yield: payment frequency undetermined or "
                     "irregular; None")
    elif len(windowed) < n:
        notes.append(f"trailing_yield: fewer than {n} payments in window; None")
    else:
        last = windowed[-n:]
        overdue = (today - last[-1]["ex_date"]).days > 1.5 * 365.25 / n
        if overdue:
            notes.append(
                f"trailing_yield: latest distribution {last[-1]['ex_date']} is "
                f"overdue for a {out['frequency']} payer; None")
        else:
            amount = sum(d["amount"] for d in last)
            out["trailing_yield"] = round(amount / price * 100.0, 4)
            out["trailing_yield_basis"] = {
                "payments": n, "amount": round(amount, 6), "price": price,
                "from": last[0]["ex_date"].isoformat(),
                "to": last[-1]["ex_date"].isoformat()}
    rate = _num(info.get("dividendRate"))
    if rate is not None and rate > 0:
        out["forward_yield"] = round(rate / price * 100.0, 4)
        out["forward_yield_source"] = "yahoo:info dividendRate / price"
    else:
        notes.append("forward_yield: provider gives no forward dividend "
                     "rate for this symbol; None")


def _etf_extras(bundle, windowed, notes, errors):
    """Contract §3.4 ``etf_extras`` block (ETFs only)."""
    from .fundamentals import _fetch_funds_data  # noqa: F401 — parity import

    info = _info(bundle)
    fd = bundle.get("funds_data") if isinstance(bundle.get("funds_data"), dict) else {}
    overview = _norm_fund_overview(fd.get("fund_overview"))

    category = overview.get("categoryName") or overview.get("category") \
        or info.get("category")
    family = overview.get("family") or overview.get("fundFamily") \
        or info.get("fundFamily")
    legal_type = overview.get("legalType") or info.get("legalType")
    for label, val in (("category", category), ("family", family),
                       ("legal_type", legal_type)):
        if val is None:
            notes.append(f"etf_extras.{label}: not provided by Yahoo "
                         "funds_data/info; None")

    top_holdings = _norm_top_holdings(fd.get("top_holdings"))
    if top_holdings is None:
        notes.append("etf_extras.top_holdings: unavailable from funds_data; "
                     "None")
    sector = fd.get("sector_weightings")
    if not isinstance(sector, dict) or not sector:
        sector = None
        notes.append("etf_extras.sector_weightings: unavailable from "
                     "funds_data; None")

    total_assets = _num(info.get("totalAssets"))
    if total_assets is None:
        total_assets = _num(info.get("total_assets"))

    trp, trp_window = _total_return_proxy(bundle, windowed, notes)

    return {
        "category": category if isinstance(category, str) else None,
        "family": family if isinstance(family, str) else None,
        "legal_type": legal_type if isinstance(legal_type, str) else None,
        "top_holdings": top_holdings,
        "sector_weightings": sector,
        "total_assets": total_assets,
        "total_return_proxy": trp,
        "total_return_proxy_window": trp_window,
        "nav_note": _NAV_NOTE,
        "proxy_note": _PROXY_NOTE,
    }


def _month_close_date(d, today):
    """A monthly bar's close date: yfinance labels bars by month START, and
    the close is the month's last trading day (today for the open month)."""
    if d.day != 1:
        return d
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return min(nxt - timedelta(days=1), today)


def _total_return_proxy(bundle, windowed, notes):
    """Labelled proxy (FRACTION): price change + distributions over the
    overlapping window, from split-adjusted (not dividend-adjusted) closes.
    Returns ``(proxy|None, window|None)``; window = {start, end, start_close,
    end_close, distributions}. None when price history is unavailable."""
    closes = _norm_monthly_closes(bundle.get("monthly_closes"))
    today = _today_utc()
    if not closes:
        notes.append("etf_extras.total_return_proxy: no monthly price "
                     "history from provider; None (not zero)")
        return None, None
    dates = sorted(closes)
    if windowed:
        start = windowed[0]["ex_date"]
        # Baseline: the last close ON OR BEFORE the first ex-date (buy before
        # the first distribution), judged by each bar's close date; else the
        # first bar closing after it.
        prior = [d for d in dates if _month_close_date(d, today) <= start]
        later = [d for d in dates if _month_close_date(d, today) > start]
        base_date = prior[-1] if prior else (later[0] if later else None)
        if base_date is None:
            notes.append("etf_extras.total_return_proxy: no close price at "
                         "or before the first ex-date; None")
            return None, None
        base = closes[base_date]
        dist_sum = sum(d["amount"] for d in windowed)
    else:
        base_date, base = dates[0], closes[dates[0]]
        dist_sum = 0.0
    if len([d for d in dates if d >= base_date]) < 2:
        notes.append("etf_extras.total_return_proxy: fewer than 2 monthly "
                     "closes from the baseline; None")
        return None, None
    last = closes[dates[-1]]
    if base <= 0:
        notes.append("etf_extras.total_return_proxy: non-positive baseline "
                     "close; None")
        return None, None
    trp = (last / base - 1.0) + (dist_sum / base)
    window = {"start": _month_close_date(base_date, today).isoformat(),
              "end": _month_close_date(dates[-1], today).isoformat(),
              "start_close": round(base, 4), "end_close": round(last, 4),
              "distributions": round(dist_sum, 6)}
    notes.append("etf_extras.total_return_proxy: " + _PROXY_NOTE)
    return round(trp, 6), window