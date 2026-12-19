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

# Core sections used per symbol inside compare_symbols (budget §1.1: ≤6 Yahoo
# calls per symbol; statement/health frames are shared between the two).
_COMPARE_SECTIONS = ("valuation", "statements", "health", "dividends", "score")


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
    """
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
            statements = {"annual": None, "quarterly": None, "ttm": None}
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


def compare_symbols(symbols, fetch=None) -> dict:
    """Side-by-side core comparison of 2–4 symbols (contract §4).

    Per-symbol failures degrade to an all-None row plus prefixed errors —
    one bad symbol never kills the comparison (R3: never fabricated fills).
    """
    if not isinstance(symbols, (list, tuple)):
        raise ValueError("symbols must be a list of 2-4 tickers")
    syms: list[str] = []
    for s in symbols:
        sym = _validate_symbol(s)
        if sym not in syms:
            syms.append(sym)
    if len(syms) < 2 or len(syms) > 4:
        raise ValueError(f"compare needs 2-4 distinct symbols, got {len(syms)}")

    errors: list[str] = []
    notes: list[str] = []
    rows: list[dict] = []
    for sym in syms:
        row = {"symbol": sym, "quote_type": None, "score_total": None,
               "pe": None, "ps": None, "pb": None, "fcf_yield": None,
               "revenue_growth": None, "net_margin": None,
               "dividend_yield": None, "distribution_stability": None,
               "not_meaningful": []}
        try:
            pkg = company_package(sym, sections=_COMPARE_SECTIONS,
                                  fetch=fetch)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sym}: {type(exc).__name__}: {exc}")
            rows.append(row)
            continue
        for e in pkg.get("errors") or []:
            errors.append(f"{sym}: {e}")
        for n in pkg.get("notes") or []:
            notes.append(f"{sym}: {n}")

        row["quote_type"] = pkg.get("quote_type")
        score = pkg.get("score") or {}
        row["score_total"] = score.get("total")

        val = pkg.get("valuation") or {}
        for k in ("pe", "ps", "pb", "fcf_yield"):
            v = val.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                row[k] = float(v)

        annual = ((pkg.get("statements") or {}).get("annual")) or {}
        rg = (annual.get("derived") or {}).get("revenue_growth")
        rg_nm = set(((annual.get("growth_not_meaningful") or {}).get("revenue_growth")) or ())
        # latest period n/m -> None, never an older period's growth
        if isinstance(rg, dict) and rg and max(rg) in rg_nm:
            row["not_meaningful"].append("revenue_growth")
        row["revenue_growth"] = (None if "revenue_growth" in row["not_meaningful"]
                                 else _latest(rg))
        if "pb" in ((pkg.get("valuation") or {}).get("not_meaningful") or ()):
            row["not_meaningful"].append("pb")

        health = pkg.get("health") or {}
        row["net_margin"] = _latest(
            (health.get("profitability_trends") or {}).get("net_margin"))

        div = pkg.get("dividends") or {}
        var = div.get("variable_distributions")
        row["distribution_stability"] = None if var is None else (not var)

        # dividend_yield (PERCENT, documented above): latest annual total /
        # spot × 100; falls back to a trailing-4-distribution sum (labelled
        # approximation via the package note, never a fabricated value).
        spot = val.get("spot")
        total = _latest(div.get("annual_totals"))
        basis = "annual_totals"
        if total is None:
            amounts = [d.get("amount") for d in (div.get("distributions") or [])
                       if isinstance(d.get("amount"), (int, float))]
            if len(amounts) >= 4:
                total = float(sum(amounts[-4:]))
                basis = "trailing_4_distributions"
        if total is not None and isinstance(spot, (int, float)) and spot > 0:
            row["dividend_yield"] = round(total / float(spot) * 100, 4)
            notes.append(f"{sym}: dividend_yield basis={basis} "
                         f"(latest annual total may be partial-year)")
        rows.append(row)

    return {"symbols": syms, "rows": rows, "errors": errors, "notes": notes}