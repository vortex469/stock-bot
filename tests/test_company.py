"""Contract §4 acceptance tests for the stocklens.company composer (v0.5.0).

All offline: every research module is monkeypatched with deterministic stubs.
"""
import json
from pathlib import Path

import pytest

import stocklens.company as company
from stocklens import (earnings_div, fundamental_score, fundamentals,
                       sec_intel, valuation)

PKG_KEYS = {"symbol", "name", "quote_type", "generated_at_utc", "as_of",
            "source", "profile", "statements", "health", "valuation", "dcf",
            "scenarios", "historical", "sec", "earnings", "dividends", "score",
            "errors", "notes", "not_applicable"}


def _stmt_block():
    return {"income": {"revenue": {"2025-09-30": 100.0}},
            "derived": {"revenue_growth": {"2025-09-30": 5.0}},
            "source": "yahoo", "errors": [], "notes": []}


def _health_block():
    return {"profitability_trends": {"net_margin": {"2025-09-30": 22.0}},
            "source": "yahoo", "errors": [], "notes": []}


def _val_block(spot=100.0):
    return {"spot": spot, "pe": 25.0, "ps": 5.0, "pb": 8.0,
            "fcf_yield": 0.03, "source": "yahoo", "errors": [], "notes": []}


def _sec_block():
    return {"symbol": "TEST", "as_of": "2026-01-01",
            "filing_intelligence": None, "insiders": None,
            "institutional": None, "offerings": None,
            "errors": [], "notes": []}


def _earnings_block():
    return {"calendar": [], "surprises": [], "source": "yahoo",
            "errors": [], "notes": []}


def _div_block():
    return {"annual_totals": {"2025": 4.0}, "variable_distributions": False,
            "distributions": [{"amount": 1.0}, {"amount": 1.0},
                              {"amount": 1.0}, {"amount": 1.0}],
            "source": "yahoo", "errors": [], "notes": []}


def _score_block(total=71.5):
    return {"total": total, "components": {}, "weights_used": {},
            "missing": [], "rubric_version": "v0.5",
            "errors": [], "notes": []}


@pytest.fixture
def stubs(monkeypatch):
    """Deterministic stubs for every module call company.py makes."""
    seen = {"classify": [], "statements": [], "sec_as_of": [],
            "score_company": [], "score_etf": [], "inst_fetch": [],
            "filing_fetch": []}

    etfs = {"SCHD", "YMAX"}

    def classify(sym, fetch=None):
        seen["classify"].append(sym)
        return {"quote_type": "etf" if sym in etfs else "equity",
                "category": None, "source": "yahoo"}

    def research(sym, fetch=None):
        return {"name": "Test Co", "source": "yahoo", "errors": [],
                "notes": []}

    def statements(sym, frequency=None, fetch=None):
        seen["statements"].append(frequency)
        return _stmt_block()

    def health(sym, fetch=None):
        return _health_block()

    def multiples(sym, fetch=None):
        block = _val_block()
        if sym in etfs:
            block.update(ps=None, pb=None, fcf_yield=None)
        return block

    def dcf(sym, assumptions=None, fetch=None):
        return {"per_share": 120.0, "source": "yahoo", "errors": [],
                "notes": []}

    def scenarios(sym, fetch=None):
        return {"bullish": {}, "neutral": {}, "bearish": {},
                "errors": [], "notes": []}

    def filing_intel(sym, as_of=None, fetch=None):
        seen["sec_as_of"].append(as_of)
        seen["filing_fetch"].append(fetch)
        return {"filings": [], "errors": [], "notes": []}

    def insiders(sym, as_of=None):
        seen["sec_as_of"].append(as_of)
        return {"transactions": [], "errors": [], "notes": []}

    def institutional(sym, fetch=None):
        seen["inst_fetch"].append(fetch)
        return {"holders": [], "errors": [], "notes": []}

    def offerings(sym, as_of=None, fetch=None):
        seen["sec_as_of"].append(as_of)
        return {"events": [], "errors": [], "notes": []}

    def risk_diff(sym):
        return {"added": [], "removed": [], "errors": [], "notes": []}

    def guidance(sym, as_of=None):
        seen["sec_as_of"].append(as_of)
        return {"candidates": [], "errors": [], "notes": []}

    def earnings_intel(sym, fetch=None):
        return _earnings_block()

    def dividend_intel(sym, fetch=None):
        return _div_block()

    def score_company(**kw):
        seen["score_company"].append(kw)
        return _score_block()

    def score_etf(**kw):
        seen["score_etf"].append(kw)
        return _score_block(total=55.0)

    monkeypatch.setattr(fundamentals, "classify_instrument", classify)
    monkeypatch.setattr(fundamentals, "company_research", research)
    monkeypatch.setattr(fundamentals, "financial_statements", statements)
    monkeypatch.setattr(fundamentals, "financial_health", health)
    monkeypatch.setattr(valuation, "multiples", multiples)
    monkeypatch.setattr(valuation, "dcf", dcf)
    monkeypatch.setattr(valuation, "scenarios", scenarios)

    def historical(sym, years=5, as_of=None, fetch=None):
        seen.setdefault("historical", []).append((sym, years, as_of))
        return {"symbol": sym, "months": [{"month": "2026-11", "pe": 30.0,
                                           "ps": 9.0, "pb": 40.0}],
                "coverage": {"pe": 100.0, "ps": 100.0, "pb": 100.0, "any": 100.0,
                             "months": 1}, "errors": [], "notes": []}

    monkeypatch.setattr(valuation, "historical_valuation", historical)
    monkeypatch.setattr(sec_intel, "filing_intelligence", filing_intel)
    monkeypatch.setattr(sec_intel, "insider_transactions", insiders)
    monkeypatch.setattr(sec_intel, "institutional_ownership", institutional)
    monkeypatch.setattr(sec_intel, "offerings_and_dilution", offerings)
    monkeypatch.setattr(sec_intel, "risk_factor_diff", risk_diff)
    monkeypatch.setattr(sec_intel, "guidance_candidates", guidance)
    monkeypatch.setattr(earnings_div, "earnings_intelligence", earnings_intel)
    monkeypatch.setattr(earnings_div, "dividend_intelligence", dividend_intel)
    monkeypatch.setattr(fundamental_score, "score_company", score_company)
    monkeypatch.setattr(fundamental_score, "score_etf", score_etf)
    return seen


# -- symbol validation -------------------------------------------------------- #

@pytest.mark.parametrize("bad", ["", "  ", "..", "a" * 13, "BRK.B x",
                                 "AAPL;rm", "LUN R", None])
def test_invalid_symbols_raise(bad):
    with pytest.raises(ValueError):
        company.company_package(bad)


def test_symbol_normalized_to_upper(stubs):
    pkg = company.company_package("aapl", sections=("valuation",))
    assert pkg["symbol"] == "AAPL"


# -- section filtering --------------------------------------------------------- #

def test_unknown_section_raises(stubs):
    with pytest.raises(ValueError):
        company.company_package("TEST", sections=("statements", "bogus"))


def test_section_filtering_limits_work(stubs):
    pkg = company.company_package("TEST", sections=("statements",))
    assert pkg["statements"] is not None
    assert pkg["valuation"] is None
    assert pkg["profile"] is None
    assert pkg["sec"] is None
    assert pkg["earnings"] is None
    assert pkg["dividends"] is None
    assert pkg["score"] is None
    # classification always runs (drives methodology)
    assert pkg["quote_type"] == "equity"


def test_sec_deep_adds_risk_diff(stubs, monkeypatch):
    calls = []
    monkeypatch.setattr(sec_intel, "risk_factor_diff",
                        lambda sym: calls.append(sym) or {"errors": [],
                                                          "notes": []})
    company.company_package("TEST", sections=("sec",))
    assert calls == []          # deep off by default
    company.company_package("TEST", sections=("sec", "sec-deep"))
    assert calls == ["TEST"]    # deep on with sec-deep


def test_institutional_fetch_seam_threaded(stubs):
    """Hermeticity regression (contract §1.1 injectability): the composer's
    injected fetch must reach every Yahoo-backed sec_intel entry point —
    institutional_ownership directly AND filing_intelligence's nested
    institutional block. Previously both were called without the seam, so
    the Yahoo holders loader ran live network calls even in offline
    compositions."""
    sentinel = lambda sym: {}  # noqa: E731

    company.company_package("TEST", sections=("sec",), fetch=sentinel)
    assert stubs["inst_fetch"] == [sentinel]
    assert stubs["filing_fetch"] == [sentinel]

    # Default (production) path: fetch stays None → module default loader.
    company.company_package("TEST", sections=("sec",))
    assert stubs["inst_fetch"][-1] is None
    assert stubs["filing_fetch"][-1] is None


# -- package shape -------------------------------------------------------------- #

def test_frozen_package_keys(stubs):
    pkg = company.company_package("TEST")
    assert set(pkg) == PKG_KEYS
    assert pkg["source"] == "yahoo+sec_edgar"
    assert pkg["name"] == "Test Co"          # from profile
    assert pkg["as_of"] == pkg["generated_at_utc"]


def test_package_json_serializable(stubs):
    pkg = company.company_package("TEST")
    json.dumps(pkg)  # must not raise (v0.4 Timestamp lesson)


def test_name_falls_back_to_symbol(stubs, monkeypatch):
    monkeypatch.setattr(fundamentals, "company_research",
                        lambda sym, fetch=None: {"source": "yahoo",
                                                 "errors": [], "notes": []})
    pkg = company.company_package("TEST", sections=("research",))
    assert pkg["name"] == "TEST"


# -- degradation (R3: never fatal, never fabricated) ---------------------------- #

def test_module_failure_degrades_with_prefixed_error(stubs, monkeypatch):
    def boom(sym, frequency=None, fetch=None):
        raise RuntimeError("provider down")

    monkeypatch.setattr(fundamentals, "financial_statements", boom)
    pkg = company.company_package("TEST", sections=("statements",))
    assert pkg["statements"] == {"annual": None, "quarterly": None,
                                 "ttm": None}
    assert any(e.startswith("statements.annual: RuntimeError")
               for e in pkg["errors"])


def test_classification_failure_defaults_unknown(stubs, monkeypatch):
    def boom(sym, fetch=None):
        raise ValueError("bad ticker data")

    monkeypatch.setattr(fundamentals, "classify_instrument", boom)
    pkg = company.company_package("TEST", sections=("valuation",))
    assert pkg["quote_type"] == "unknown"
    assert any(e.startswith("classify:") for e in pkg["errors"])


def test_errors_notes_aggregated_with_section_prefix(stubs, monkeypatch):
    def research(sym, fetch=None):
        return {"source": "yahoo", "errors": ["rate limited"],
                "notes": ["partial data"]}

    monkeypatch.setattr(fundamentals, "company_research", research)
    pkg = company.company_package("TEST", sections=("research",))
    assert "research: rate limited" in pkg["errors"]
    assert "research: partial data" in pkg["notes"]


# -- score routing (contract §3.5 methodologies) -------------------------------- #

def test_score_routes_equity_to_score_company(stubs):
    company.company_package("TEST", sections=("score",))
    assert len(stubs["score_company"]) == 1
    kw = stubs["score_company"][0]
    assert set(kw) == {"statements", "health", "valuation", "sec",
                       "dividends"}
    assert stubs["score_etf"] == []


def test_score_routes_etf_to_score_etf(stubs, monkeypatch):
    monkeypatch.setattr(
        fundamentals, "classify_instrument",
        lambda sym, fetch=None: {"quote_type": "etf", "category":
                                 "Large Value", "source": "yahoo"})
    company.company_package("TEST", sections=("score",))
    assert len(stubs["score_etf"]) == 1
    kw = stubs["score_etf"][0]
    assert set(kw) == {"dividends", "research", "price_history"}
    assert stubs["score_company"] == []


def test_score_failure_degrades(stubs, monkeypatch):
    monkeypatch.setattr(fundamental_score, "score_company",
                        lambda **kw: (_ for _ in ()).throw(ValueError("x")))
    pkg = company.company_package("TEST", sections=("score",))
    assert pkg["score"] is None
    assert any(e.startswith("score:") for e in pkg["errors"])


# -- as_of threading (R5) -------------------------------------------------------- #

def test_as_of_threaded_into_sec_calls(stubs):
    company.company_package("TEST", sections=("sec", "earnings"),
                            as_of="2026-06-01")
    assert stubs["sec_as_of"]  # some calls recorded
    assert all(a == "2026-06-01" for a in stubs["sec_as_of"])


# -- compare_symbols (contract §4) ------------------------------------------------ #

def test_compare_validation():
    with pytest.raises(ValueError):
        company.compare_symbols(["AAPL"])
    with pytest.raises(ValueError):
        company.compare_symbols(["AAPL", "MSFT", "VTI", "SCHD", "YMAX"])
    with pytest.raises(ValueError):
        company.compare_symbols("AAPL,MSFT")          # not a list
    with pytest.raises(ValueError):
        company.compare_symbols(["AAPL", "AAPL"])     # dedup -> 1


def _annual(rev, ni, growth=None, nm=None):
    return {"income": {"Operating Revenue": rev, "Net Income": ni},
            "derived": {"revenue_growth": growth or {}},
            "growth_not_meaningful": {"revenue_growth": nm or []}}


def test_compare_row_math(stubs, monkeypatch):
    def fake_package(sym, sections=None, fetch=None):
        if sym == "BAD":
            raise ValueError("no data for BAD")
        return {"symbol": sym, "quote_type": "equity",
                "score": _score_block(71.5), "valuation": _val_block(100.0),
                "statements": {"annual": _annual({"2025-12-31": 200.0}, {"2025-12-31": 44.0},
                                                 {"2025-12-31": 5.0})},
                "health": _health_block(),
                "dividends": dict(_div_block(), trailing_yield=4.0,
                                  trailing_yield_basis="last 4 distributions / price"),
                "errors": [], "notes": []}

    monkeypatch.setattr(company, "company_package", fake_package)
    out = company.compare_symbols(["AAPL", "BAD"])
    assert out["symbols"] == ["AAPL", "BAD"]
    good, bad = out["rows"]
    assert good["pe"] == 25.0 and good["score_total"] == 71.5
    assert good["revenue_growth"] == 5.0 and good["revenue_growth_period"] == "FY2025"
    assert good["net_margin"] == 22.0 and good["net_margin_period"] == "FY2025"
    assert good["dividend_yield"] == 4.0          # the package's trailing yield
    assert good["distribution_stability"] is True
    # one bad symbol -> all-None row, error grouped under it, no fabrication
    assert all(bad[k] is None for k in company.COMPARE_METRICS)
    assert out["issues"]["BAD"]["errors"] and any(e.startswith("BAD:") for e in out["errors"])


def test_compare_net_margin_is_annual_with_period(monkeypatch):
    """LUNR regression: compare showed the latest QUARTER (-1.5%) from the
    health section; it must be the latest fiscal year, as the statements."""
    ann = _annual({"2024-12-31": 228.0e6, "2025-12-31": 207.13e6},
                  {"2024-12-31": -283.41e6, "2025-12-31": -83.29e6})
    monkeypatch.setattr(company, "company_package", lambda sym, sections=None, fetch=None: {
        "symbol": sym, "quote_type": "equity", "statements": {"annual": ann},
        "health": {"profitability_trends": {"net_margin": {"2026-09-30": -1.49}}},
        "score": {}, "valuation": {}, "dividends": {}, "errors": [], "notes": []})
    row = company.compare_symbols(["LUNR", "AAPL"])["rows"][0]
    assert row["net_margin"] == pytest.approx(-40.21, abs=0.01)
    assert row["net_margin_period"] == "FY2025"


def test_compare_no_distributions_is_na_not_stable(monkeypatch):
    monkeypatch.setattr(company, "company_package", lambda sym, sections=None, fetch=None: {
        "symbol": sym, "quote_type": "equity", "statements": {}, "health": {}, "score": {},
        "valuation": {"pb": None, "not_meaningful": ["pb"]},
        "dividends": {"distributions": [], "variable_distributions": False,
                      "trailing_yield": None}, "errors": [], "notes": []})
    row = company.compare_symbols(["LUNR", "AAPL"])["rows"][0]
    assert row["distribution_stability"] is None and row["dividend_yield"] is None
    assert row["pb"] is None and "pb" in row["not_meaningful"]       # same n/m as company page


def test_compare_values_equal_company_package_values(stubs):
    """Same symbol -> same numbers: compare builds packages with the exact
    company-page call and every value matches that package."""
    for sym in ("AAA", "BBB"):
        pkg = company.company_package(sym)
        row = next(r for r in company.compare_symbols([sym, "ZZZ"])["rows"] if r["symbol"] == sym)
        assert row["score_total"] == pkg["score"]["total"]
        for k in ("pe", "ps", "pb", "fcf_yield"):
            assert row[k] == pkg["valuation"][k], k
        rg = pkg["statements"]["annual"]["derived"]["revenue_growth"]
        assert row["revenue_growth"] == rg[max(rg)]
        assert row["dividend_yield"] == pkg["dividends"].get("trailing_yield")
        assert row == company.compare_row(pkg)


def test_compare_builds_packages_like_the_company_page(monkeypatch):
    calls = []

    def fake_package(sym, sections=None, dcf_assumptions=None, as_of=None, fetch=None):
        calls.append((sym, sections, dcf_assumptions, as_of))
        return {"symbol": sym, "errors": [], "notes": []}

    monkeypatch.setattr(company, "company_package", fake_package)
    company.compare_symbols(["AAA", "BBB"])
    assert sorted(calls) == [("AAA", None, None, None), ("BBB", None, None, None)]


# -- _latest helper ---------------------------------------------------------------- #

def test_latest_picks_latest_finite_numeric():
    assert company._latest({"a": None, "b": 1.0, "c": 2.0,
                            "d": float("nan"), "e": True}) == 2.0
    assert company._latest({}) is None
    assert company._latest(None) is None
    assert company._latest({"x": float("inf")}) is None

# -- historical section (blocker #6) ------------------------------------------ #
def test_historical_section_in_package(stubs):
    pkg = company.company_package("TEST", sections=("historical",))
    assert pkg["historical"]["coverage"]["any"] == 100.0
    assert stubs["historical"][0][1] == 5
    assert not any("historical" in e for e in pkg["errors"])


def test_historical_skipped_for_etf(stubs, monkeypatch):
    monkeypatch.setattr(fundamentals, "classify_instrument",
                        lambda sym, fetch=None: {"quote_type": "etf", "errors": [], "notes": []})
    pkg = company.company_package("TEST", sections=("historical",))
    assert pkg["historical"] is None
    assert any("historical: not applicable to ETFs" in n for n in pkg["notes"])


def test_sec_offerings_called_without_error(stubs):
    # regression: the stub lacked fetch=, and the composer silently swallowed
    # the TypeError as a section error — assert the section really succeeds
    pkg = company.company_package("TEST", sections=("sec",))
    assert not any(e.startswith("sec.offerings") for e in pkg["errors"]), pkg["errors"]


def test_full_package_with_stubs_has_no_swallowed_errors(stubs):
    # every stub must match its real signature; the composer turns a
    # TypeError into a section error, which would otherwise pass unnoticed
    pkg = company.company_package("TEST")
    assert pkg["errors"] == [], pkg["errors"]


def test_cli_company_historical(monkeypatch, capsys):
    from stocklens import cli
    monkeypatch.setattr(valuation, "historical_valuation",
                        lambda sym, years=5, **k: {
                            "symbol": sym, "source": "test", "method": "m",
                            "months": [{"month": "2026-11", "pe": 30.0, "ps": None, "pb": 40.0}],
                            "coverage": {"pe": 100.0, "ps": 0.0, "pb": 100.0, "any": 100.0,
                                         "months": 1}, "errors": [], "notes": []})
    assert cli.main(["company", "historical", "aapl", "--years", "3"]) == 0
    out = capsys.readouterr().out
    assert "AAPL historical valuation (3y" in out and "2026-11" in out and "—" in out
    assert cli.main(["company", "historical", "AAPL", "--years", "11"]) == 2
    assert cli.main(["company", "historical"]) == 2


def test_compare_revenue_growth_nm_latest_is_none(monkeypatch):
    stmts = {"derived": {"revenue_growth": {"2024-12-31": 12.0, "2025-12-31": None}},
             "growth_not_meaningful": {"revenue_growth": ["2025-12-31"]}}
    monkeypatch.setattr(company, "company_package", lambda sym, sections=None, fetch=None: {
        "symbol": sym, "quote_type": "equity", "statements": {"annual": stmts},
        "score": {}, "valuation": {}, "health": {}, "dividends": {}, "errors": [], "notes": []})
    out = company.compare_symbols(["AAA", "BBB"])
    assert all(r["revenue_growth"] is None for r in out["rows"])
    assert all("revenue_growth" in r["not_meaningful"] for r in out["rows"])



@pytest.mark.parametrize("symbol", ["SCHD", "YMAX"])
def test_synthetic_etf_matches_builder(symbol, stubs, monkeypatch):
    monkeypatch.setattr(company, "_today_utc", lambda: "2026-12-21")
    pkg = company.company_package(symbol)
    path = Path(__file__).parent / "fixtures" / "packages" / "synthetic" / f"{symbol}.json"
    assert pkg["quote_type"] == "etf"
    assert pkg["valuation"]["pe"] == 25.0
    assert all(pkg["valuation"][key] is None for key in ("ps", "pb", "fcf_yield"))
    assert pkg == json.loads(path.read_text())


def test_etf_skips_company_sections(stubs, monkeypatch):
    # SCHD: SEC/health/DCF ran for a fund and produced 5 "no CIK" errors
    monkeypatch.setattr(fundamentals, "classify_instrument",
                        lambda sym, fetch=None: {"quote_type": "etf", "errors": [], "notes": []})
    pkg = company.company_package("TEST")
    assert pkg["not_applicable"] == list(company.ETF_NOT_APPLICABLE)
    for name in ("statements", "health", "dcf", "scenarios", "historical", "sec", "earnings"):
        assert pkg[name] is None, name
    assert pkg["errors"] == []
    for name in ("health", "dcf", "sec", "earnings", "statements", "historical"):
        assert sum(n.startswith(f"{name}: not applicable to ETFs") for n in pkg["notes"]) == 1, name
    assert not any("§" in n or "(R3)" in n for n in pkg["notes"])


def test_etf_valuation_holdings_pe_only():
    mult = {"pe": 18.4, "ps": None, "sources": {"pe": "yahoo:info"},
            "notes": ["ps: priceToSalesTrailing12Months unavailable in info",
                      "pb: no statement equity", "peg: growth input unavailable"]}
    company._etf_valuation(mult)
    assert mult["pe_basis"] == "holdings"
    assert "fund holdings" in mult["sources"]["pe"]
    assert len(mult["notes"]) == 1 and mult["notes"][0].startswith("ETF: P/E is the holdings")
    assert "ps" in mult["not_applicable"]


def test_equity_has_empty_not_applicable(stubs):
    assert company.company_package("TEST")["not_applicable"] == []


def test_etf_statements_none_and_never_fetched(stubs, monkeypatch):
    # contract §5: an ETF's statements block is None, not {"annual": None, ...}
    monkeypatch.setattr(fundamentals, "classify_instrument",
                        lambda sym, fetch=None: {"quote_type": "etf", "errors": [], "notes": []})
    calls = []
    monkeypatch.setattr(fundamentals, "financial_statements",
                        lambda sym, frequency=None, fetch=None: calls.append(frequency))
    pkg = company.company_package("TEST", sections=("statements",))
    assert pkg["statements"] is None
    assert calls == []
    assert "statements" in pkg["not_applicable"]
