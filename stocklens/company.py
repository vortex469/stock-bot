"""StockLens v0.5 — company package composer (frozen v0.5 contract §4).

Pure orchestration over the v0.5 research modules: instrument classification,
company research, financial statements (annual/quarterly/TTM), financial
health, valuation multiples, DCF + frozen scenarios, SEC filing intelligence,
earnings (merged with 8-K guidance candidates), dividend intelligence and the
transparent 0–100 fundamental score.

Contract rules enforced here:

- R3/R8: every sub-block keeps its own ``source``/``errors``/``notes``; the
  package aggregates them with ``section:`` prefixes. Absent sections are
  ``None`` — never zeros, never fabricated fills.
- R4: package carries ``generated_at_utc`` / ``as_of`` / ``source`` labels.
- R5: ``as_of`` (default: current UTC date) is threaded into every SEC
  function; statement/health look-ahead filtering lives inside the modules
  (their frozen signatures take no ``as_of``).
- R6: read-only analysis; no order-placing code anywhere.

Compare rows (contract §4) use these units, documented here because the row
keys are frozen: ``pe``/``ps``/``pb``/``fcf_yield`` as returned by
``valuation.multiples`` (ratios / fractions), ``revenue_growth`` and
``net_margin`` as latest-period percentages from the annual statements /
health blocks, ``dividend_yield`` as a PERCENT (latest reported annual
distribution total — possibly partial-year — divided by spot, ×100; Yahoo's
``dividendYield`` convention), ``distribution_stability`` as the negated
``variable_distributions`` flag (True = stable), ``score_total`` 0–100 or
None.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from . import (earnings_div, fundamental_score, fundamentals, sec_intel,
               valuation)

# Contract §4 strict symbol policy: the dashboard _symbol character class
# (letters/digits/dot/dash, 1-12 chars, no silent sanitization) plus an
# alphanumeric FIRST character — every legitimate ticker starts with one, and
# it rejects degenerate inputs like ".." that the bare class would allow.
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,11}$")

# Section names accepted by company_package(sections=...). "sec-deep" adds the
# risk-factor diff (two extra primary-document fetches); scenarios ride with
# "dcf" (their deltas are frozen in valuation.scenarios).
SECTIONS = ("statements", "health", "valuation", "dcf", "sec", "earnings",
            "dividends", "score", "research", "sec-deep", "historical")

def _today_utc() -> str:
    """Current UTC date as ISO label (metadata only — never inside math)."""
    return datetime.now(timezone.utc).date().isoformat()


def _validate_symbol(symbol) -> str:
    """Strict ticker validation; anything else raises ValueError (R8).

    Policy mirrors the dashboard ``_symbol`` route gate (letters/digits/dot/
    dash, 1-12 chars, no silent sanitization) and additionally requires an
    alphanumeric first character, so degenerate inputs like ``..`` are 400s.
    """
    sym = str(symbol or "").strip().upper()
    if not _SYMBOL_RE.match(sym):
        raise ValueError(
            f"invalid symbol: {symbol!r} (use 1-12 letters/digits, "
            "starting with a letter or digit, e.g. AAPL or BRK-B)")
    return sym


def _agg(errors: list, notes: list, section: str, block) -> None:
    """Fold a module block's errors/notes into the package level (R4)."""
    if not isinstance(block, dict):
        return
    for e in block.get("errors") or []:
        errors.append(f"{section}: {e}")
    for n in block.get("notes") or []:
        notes.append(f"{section}: {n}")


def company_package(symbol, sections=None, dcf_assumptions=None, as_of=None,
                    fetch=None) -> dict:
    """Assemble the full v0.5 company research package (contract §4).

    ``sections`` optionally limits work to a subset of ``SECTIONS``;
    ``dcf_assumptions`` overrides the frozen DCF defaults (keys per §3.2);
    ``fetch`` is the injectable data source threaded into every module.

    All modules share one provider scope (stocklens.provider): each Yahoo
    accessor and each SEC URL is fetched once per package (contract §1.1
    request budget, R8).
    """
    from .provider import package_scope
    with package_scope():
        return _company_package(symbol, sections=sections,
                                dcf_assumptions=dcf_assumptions, as_of=as_of, fetch=fetch)


def _company_package(symbol, sections=None, dcf_assumptions=None, as_of=None,
                     fetch=None) -> dict:
    sym = _validate_symbol(symbol)
    wanted = None
    if sections is not None:
        wanted = {str(s).strip() for s in sections if str(s).strip()}
        unknown = wanted - set(SECTIONS)
        if unknown:
            raise ValueError(
                f"unknown sections: {sorted(unknown)}; valid: {sorted(SECTIONS)}")
    # Bad DCF assumptions are caller errors (422 / exit 2), not a degraded
    # section: validate before any provider work.
    dcf_assumptions = valuation.validate_dcf_overrides(dcf_assumptions) or None
    as_of = as_of or _today_utc()

    def active(name: str) -> bool:
        return wanted is None or name in wanted

    errors: list[str] = []
    notes: list[str] = []

    # -- classification (drives the equity vs ETF score methodology) -------- #
    cls: dict = {}
    try:
        cls = fundamentals.classify_instrument(sym, fetch=fetch) or {}
    except Exception as exc:  # noqa: BLE001 — degrade, never fatal
        errors.append(f"classify: {type(exc).__name__}: {exc}")
        notes.append("classify: instrument classification unavailable; "
                     "defaulting to unknown")
    _agg(errors, notes, "classify", cls)
    quote_type = cls.get("quote_type") or "unknown"

    pkg: dict = {"symbol": sym, "name": sym, "quote_type": quote_type,
                 "generated_at_utc": _today_utc(), "as_of": as_of,
                 "source": "yahoo+sec_edgar"}
    is_etf = quote_type == "etf"
    # Sections that describe a company, not a fund: None for ETFs, one note
    # each, and listed here so a client can collapse them (never 0 counts).
    pkg["not_applicable"] = list(ETF_NOT_APPLICABLE) if is_etf else []

    def skip_for_etf(name: str, why: str) -> bool:
        if is_etf and active(name):
            notes.append(f"{name}: not applicable to ETFs — {why}")
            return True
        return False

    # -- research / profile -------------------------------------------------- #
    profile = None
    if active("research"):
        try:
            profile = fundamentals.company_research(sym, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"research: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "research", profile)
        if isinstance(profile, dict) and profile.get("name"):
            pkg["name"] = profile["name"]
    pkg["profile"] = profile

    # -- statements (annual + quarterly + TTM frames) ------------------------- #
    # Contract §1.1: ETF packages skip statement fetches (the provider
    # returns empty anyway — but the budget rule still applies); empty
    # provider data becomes honest None blocks, never fabricated frames.
    statements = None
    if active("statements"):
        if skip_for_etf("statements", "funds have no corporate financial "
                        "statements"):
            statements = None          # contract: ETF sections are None, not a dict of Nones
        else:
            statements = {}
            for freq in ("annual", "quarterly", "ttm"):
                try:
                    statements[freq] = fundamentals.financial_statements(
                        sym, frequency=freq, fetch=fetch)
                except Exception as exc:  # noqa: BLE001
                    statements[freq] = None
                    errors.append(f"statements.{freq}: {type(exc).__name__}: {exc}")
                _agg(errors, notes, f"statements.{freq}", statements[freq])
    pkg["statements"] = statements

    # -- health --------------------------------------------------------------- #
    health = None
    if skip_for_etf("health", "a fund has no corporate balance sheet"):
        pass
    elif active("health"):
        try:
            health = fundamentals.financial_health(sym, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"health: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "health", health)
    pkg["health"] = health

    # -- valuation multiples --------------------------------------------------- #
    mult = None
    if active("valuation"):
        try:
            mult = valuation.multiples(sym, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"valuation: {type(exc).__name__}: {exc}")
        if is_etf and isinstance(mult, dict):
            _etf_valuation(mult)
        _agg(errors, notes, "valuation", mult)
    pkg["valuation"] = mult

    # -- DCF + frozen scenarios -------------------------------------------------#
    dcf = None
    scen = None
    if skip_for_etf("dcf", "no company free cash flow to discount"):
        pass
    elif active("dcf"):
        try:
            dcf = valuation.dcf(sym, assumptions=dcf_assumptions, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"dcf: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "dcf", dcf)
        try:
            scen = valuation.scenarios(sym, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"scenarios: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "scenarios", scen)
    pkg["dcf"] = dcf

    # -- historical valuation (monthly pe/ps/pb, SEC filed-date gated) ---------#
    historical = None
    if active("historical"):
        if skip_for_etf("historical", "no corporate P/E, P/S or P/B history"):
            pass
        else:
            try:
                historical = valuation.historical_valuation(
                    sym, years=5, as_of=as_of, fetch=fetch)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"historical: {type(exc).__name__}: {exc}")
            _agg(errors, notes, "historical", historical)
    pkg["historical"] = historical
    pkg["scenarios"] = scen

    # -- SEC intelligence (risk diff only with "sec-deep") ---------------------- #
    sec_block = None
    if skip_for_etf("sec", "no company filings, insider trades or "
                    "dilution for a fund in SEC EDGAR's company index"):
        pass
    elif active("sec"):
        deep = wanted is None or "sec-deep" in wanted
        sec_block = {"symbol": sym, "as_of": as_of}
        parts = [
            ("filing_intelligence",
             lambda: sec_intel.filing_intelligence(sym, as_of=as_of,
                                                   fetch=fetch)),
            ("insiders",
             lambda: sec_intel.insider_transactions(sym, as_of=as_of)),
            ("institutional",
             lambda: sec_intel.institutional_ownership(sym, fetch=fetch)),
            ("offerings",
             lambda: sec_intel.offerings_and_dilution(sym, as_of=as_of,
                                                      fetch=fetch)),
        ]
        if deep:
            parts.append(("risk_factor_diff",
                          lambda: sec_intel.risk_factor_diff(sym)))
        for name, fn in parts:
            try:
                sec_block[name] = fn()
            except Exception as exc:  # noqa: BLE001
                sec_block[name] = None
                errors.append(f"sec.{name}: {type(exc).__name__}: {exc}")
            _agg(errors, notes, f"sec.{name}", sec_block[name])
    pkg["sec"] = sec_block

    # -- earnings (merged with 8-K guidance candidates) --------------------------#
    # Contract §1.1: ETF packages also skip earnings fetches (earnings_dates
    # is unavailable for ETFs; the budget rule still applies).
    earnings = None
    if active("earnings"):
        if skip_for_etf("earnings", "funds report no earnings or surprises"):
            pass
        else:
            try:
                earnings = earnings_div.earnings_intelligence(sym, fetch=fetch)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"earnings: {type(exc).__name__}: {exc}")
            _agg(errors, notes, "earnings", earnings)
            if isinstance(earnings, dict):
                try:
                    guidance = sec_intel.guidance_candidates(sym, as_of=as_of)
                except Exception as exc:  # noqa: BLE001
                    guidance = None
                    errors.append(
                        f"earnings.guidance: {type(exc).__name__}: {exc}")
                _agg(errors, notes, "earnings.guidance", guidance)
                earnings["guidance"] = guidance
    pkg["earnings"] = earnings

    # -- dividends ---------------------------------------------------------------#
    dividends = None
    if active("dividends"):
        try:
            dividends = earnings_div.dividend_intelligence(sym, fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"dividends: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "dividends", dividends)
    pkg["dividends"] = dividends

    # -- score (separate methodologies per quote type, contract §3.5) ------------#
    score = None
    if active("score"):
        try:
            if quote_type == "etf":
                score = fundamental_score.score_etf(dividends=dividends,
                                                    research=profile,
                                                    price_history=None)
            else:
                score = fundamental_score.score_company(
                    statements=(statements or {}).get("annual"),
                    health=health, valuation=mult, sec=sec_block,
                    dividends=dividends)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"score: {type(exc).__name__}: {exc}")
        _agg(errors, notes, "score", score)
    pkg["score"] = score

    pkg["errors"] = errors
    pkg["notes"] = notes
    return pkg


#: Package sections that describe a company, not a fund.
ETF_NOT_APPLICABLE = ("statements", "health", "dcf", "historical", "sec",
                      "earnings")

#: Company multiples with no meaning for a fund (Yahoo has no fund-level
#: sales, book, EBITDA, EV or FCF; its trailingPE for an ETF is the
#: holdings' weighted P/E).
_ETF_NA_MULTIPLES = ("forward_pe", "ps", "pb", "ev_ebitda", "ev_revenue",
                     "fcf_yield", "peg")


def _etf_valuation(mult: dict) -> None:
    """ETF multiples: keep spot + holdings P/E; drop per-metric "unavailable"
    notes for company-only multiples in favour of one note."""
    mult["pe_basis"] = "holdings"
    if mult.get("pe") is not None:
        mult.setdefault("sources", {})["pe"] = "yahoo:info trailingPE (fund holdings)"
    mult["notes"] = [n for n in (mult.get("notes") or [])
                     if not str(n).split(":", 1)[0] in _ETF_NA_MULTIPLES]
    mult["notes"].append(
        "ETF: P/E is the holdings' P/E; company multiples (forward P/E, "
        "P/S, P/B, EV/EBITDA, EV/revenue, FCF yield, PEG) not applicable")
    mult["not_applicable"] = list(_ETF_NA_MULTIPLES)


def _latest(mapping):
    """Latest non-None finite value from a {period: value} mapping."""
    if not isinstance(mapping, dict):
        return None
    out = None
    for period in sorted(mapping):
        v = mapping[period]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if v == v and v not in (float("inf"), float("-inf")):
                out = float(v)
    return out


COMPARE_METRICS = ("score_total", "pe", "ps", "pb", "fcf_yield", "revenue_growth",
                   "net_margin", "dividend_yield", "distribution_stability")


def _num_or_none(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v \
            and v not in (float("inf"), float("-inf")):
        return float(v)
    return None


def _fy(period) -> str | None:
    return f"FY{str(period)[:4]}" if period else None


def compare_row(pkg: dict) -> dict:
    """One compare row read straight from a company package (the same
    package the company page shows), so the same symbol always shows the
    same values on both pages. Nothing is recomputed from other data.

    - score_total, pe/ps/pb/fcf_yield: as in the package (valuation
      n/m and not-applicable flags carried over).
    - revenue_growth: latest fiscal year of the annual statements (n/m when
      that year is n/m, never an older year), with its period.
    - net_margin: latest fiscal year with both net income and revenue in
      the annual statements, net income / revenue x 100, with its period
      (n/m when revenue <= 0).
    - dividend_yield: the package's trailing yield (last 4 distributions /
      price), the same figure as the company page tile.
    - distribution_stability: None (n/a) without distributions.
    """
    from .fundamentals import EARNINGS_ALIASES, REVENUE_ALIASES

    row = {"symbol": pkg.get("symbol"), "quote_type": pkg.get("quote_type"),
           **{k: None for k in COMPARE_METRICS},
           "revenue_growth_period": None, "net_margin_period": None,
           "dividend_yield_basis": None, "not_meaningful": [], "not_applicable": []}
    row["score_total"] = _num_or_none((pkg.get("score") or {}).get("total"))

    val = pkg.get("valuation") or {}
    for k in ("pe", "ps", "pb", "fcf_yield"):
        row[k] = _num_or_none(val.get(k))
    row["not_meaningful"] += [k for k in ("pe", "ps", "pb", "fcf_yield")
                              if k in (val.get("not_meaningful") or ())]
    row["not_applicable"] += [k for k in ("pe", "ps", "pb", "fcf_yield")
                              if k in (val.get("not_applicable") or ())]

    annual = ((pkg.get("statements") or {}).get("annual")) or {}
    rg = (annual.get("derived") or {}).get("revenue_growth")
    if isinstance(rg, dict) and rg:
        latest = max(rg)
        row["revenue_growth_period"] = _fy(latest)
        if latest in set(((annual.get("growth_not_meaningful") or {}).get("revenue_growth")) or ()):
            row["not_meaningful"].append("revenue_growth")
        else:
            row["revenue_growth"] = _num_or_none(rg[latest])

    income = annual.get("income") or {}
    rev = next((income[k] for k in REVENUE_ALIASES if isinstance(income.get(k), dict)), None)
    ni = next((income[k] for k in EARNINGS_ALIASES if isinstance(income.get(k), dict)), None)
    if rev and ni:
        both = [p for p in sorted(rev) if _num_or_none(rev.get(p)) is not None
                and _num_or_none(ni.get(p)) is not None]
        if both:
            p = both[-1]
            row["net_margin_period"] = _fy(p)
            if rev[p] <= 0:
                row["not_meaningful"].append("net_margin")
            else:
                row["net_margin"] = round(ni[p] / rev[p] * 100.0, 4)

    div = pkg.get("dividends") or {}
    has_dists = bool(div.get("distributions"))
    row["dividend_yield"] = _num_or_none(div.get("trailing_yield")) if has_dists else None
    row["dividend_yield_basis"] = div.get("trailing_yield_basis") if has_dists else None
    var = div.get("variable_distributions")
    row["distribution_stability"] = (None if not has_dists or var is None else (not var))
    if row["quote_type"] == "etf":
        row["not_applicable"] += [k for k in ("revenue_growth", "net_margin")
                                  if k not in row["not_applicable"]]
    return row


def compare_symbols(symbols, fetch=None) -> dict:
    """Side-by-side comparison of 2-4 symbols.

    Each symbol's package is built with the SAME call the company page makes
    (``company_package(sym)``: all sections, default DCF), and every value is
    read from it by ``compare_row`` — so compare and the company page agree
    by construction. Packages build in parallel. A failing symbol gives an
    all-None row and an error; it never stops the others.

    ``issues`` groups each symbol's package errors and notes for display;
    ``errors``/``notes`` are the same, flattened with a "SYM: " prefix.
    """
    from concurrent.futures import ThreadPoolExecutor

    if not isinstance(symbols, (list, tuple)):
        raise ValueError("symbols must be a list of 2-4 tickers")
    syms: list[str] = []
    for s in symbols:
        sym = _validate_symbol(s)
        if sym not in syms:
            syms.append(sym)
    if len(syms) < 2 or len(syms) > 4:
        raise ValueError(f"compare needs 2-4 distinct symbols, got {len(syms)}")

    def build(sym):
        try:
            return company_package(sym, fetch=fetch), None
        except Exception as exc:  # noqa: BLE001
            return None, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=len(syms)) as pool:
        built = list(pool.map(build, syms))

    errors: list[str] = []
    notes: list[str] = []
    issues: dict = {}
    rows: list[dict] = []
    for sym, (pkg, err) in zip(syms, built):
        if pkg is None:
            row = compare_row({"symbol": sym})
            rows.append(row)
            issues[sym] = {"errors": [err], "notes": []}
            errors.append(f"{sym}: {err}")
            continue
        rows.append(compare_row(pkg))
        issues[sym] = {"errors": list(pkg.get("errors") or []),
                       "notes": list(pkg.get("notes") or [])}
        errors += [f"{sym}: {e}" for e in issues[sym]["errors"]]
        notes += [f"{sym}: {n}" for n in issues[sym]["notes"]]
    return {"symbols": syms, "rows": rows, "issues": issues, "errors": errors, "notes": notes}