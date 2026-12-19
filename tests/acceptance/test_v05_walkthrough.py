"""Contract §6 walkthrough with LUNR (equity, cash-burning), SCHD (ETF) and
AAPL (equity, full pipeline), plus the six blocker regressions, run live.

Assertions check structure and sane ranges, not exact market values, so
they keep passing as prices move. A failure here means: look at it.
"""
import pytest

pytestmark = pytest.mark.network


def _sec(pkg, key):
    return (pkg.get("sec") or {}).get(key) or {}


# -- §6.1 statements -------------------------------------------------------- #
@pytest.mark.parametrize("sym", ["LUNR", "AAPL"])
def test_1_statements_annual_quarterly_ttm(packages, sym):
    st = packages[sym]["statements"]
    for freq in ("annual", "quarterly", "ttm"):
        assert isinstance(st.get(freq), dict), f"{sym} {freq} missing"


def test_1_etf_has_no_statements(packages):
    st = packages["SCHD"]["statements"]
    assert st == {"annual": None, "quarterly": None, "ttm": None}
    assert any("statements: not applicable to ETFs" in n for n in packages["SCHD"]["notes"])


# -- §6.2 health ------------------------------------------------------------- #
def test_2_lunr_health_burn_runway(packages):
    h = packages["LUNR"]["health"]
    for key in ("cash_burn_quarterly", "cash_runway_quarters", "dilution_pct_yoy",
                "distress", "share_count_history"):
        assert key in h


# -- §6.3 valuation (blockers 1, 2, 6) --------------------------------------- #
def test_3_aapl_forward_pe_uses_annual_estimate(packages):
    v = packages["AAPL"]["valuation"]
    assert v["forward_pe"] is not None
    assert 25.0 <= v["forward_pe"] <= 35.0, v["forward_pe"]   # owner's stated band
    assert "+1y" in str(v["sources"].get("forward_pe")) or "4q" in str(v["sources"].get("forward_pe"))


def test_3_lunr_dcf_withheld_on_negative_fcf(packages):
    p = packages["LUNR"]
    assert p["dcf"]["per_share"] is None
    assert any("DCF not meaningful: negative free cash flow" in n for n in p["dcf"]["notes"])
    for name in ("bullish", "neutral", "bearish"):
        assert p["scenarios"][name] is None


def test_3_aapl_scenarios_ordered(packages):
    s = packages["AAPL"]["scenarios"]
    bull, base, bear = (s[k]["per_share"] for k in ("bullish", "neutral", "bearish"))
    assert bull >= base >= bear > 0


def test_3_aapl_historical_filled(packages):
    h = packages["AAPL"]["historical"]
    assert h["source"].startswith("sec_xbrl")
    assert h["coverage"]["ps"] >= 90.0 and h["coverage"]["pe"] >= 90.0
    assert len(h["months"]) >= 55


def test_3_lunr_historical_partial_is_labelled(packages):
    h = packages["LUNR"]["historical"]
    assert h["coverage"] is not None
    assert any(m["ps"] is not None for m in h["months"])
    if h["coverage"]["any"] < 50:
        assert any(n.startswith("coverage: only") for n in h["notes"])


def test_3_etf_historical_skipped(packages):
    assert packages["SCHD"]["historical"] is None


# -- §6.4 SEC (blocker 4) ---------------------------------------------------- #
def test_4_lunr_dilution_visible(packages):
    off = _sec(packages["LUNR"], "offerings")
    assert "Diluted" in (off.get("share_series_source") or "")
    assert len(off["dilution_events"]) >= 1


def test_4_aapl_buybacks_not_dilution(packages):
    off = _sec(packages["AAPL"], "offerings")
    assert off["dilution_events"] == []
    assert len(off["buyback_events"]) >= 1


def test_4_sec_blocks_present(packages):
    for sym in ("LUNR", "AAPL"):
        for key in ("filing_intelligence", "insiders", "institutional", "offerings"):
            assert _sec(packages[sym], key), f"{sym} sec.{key} empty"


# -- §6.5 earnings ----------------------------------------------------------- #
def test_5_earnings_equities_only(packages):
    assert packages["SCHD"]["earnings"] is None
    e = packages["AAPL"]["earnings"]
    for key in ("next_earnings_date", "surprises", "estimates", "ratings",
                "price_targets", "guidance"):
        assert key in e


# -- §6.6 dividends (blocker 3) ---------------------------------------------- #
def test_6_aapl_coverage_dollars_over_dollars(packages):
    d = packages["AAPL"]["dividends"]
    # FCF / dividends paid. AAPL pays ~$15B a year from ~$100B+ FCF, so the
    # ratio is far above 1; the sanity cap is 100.
    assert d["coverage"] is not None and 2.0 <= d["coverage"] <= 20.0, d["coverage"]
    assert any(n.startswith("coverage:") for n in d["notes"])


def test_6_schd_quarterly_distributions(packages):
    d = packages["SCHD"]["dividends"]
    assert d["frequency"] in ("quarterly", 4) or "quarter" in str(d["frequency"])
    assert d["distributions"]


def test_6_lunr_no_dividends_noted(packages):
    d = packages["LUNR"]["dividends"]
    assert not (d or {}).get("distributions")


# -- §6.7 research ----------------------------------------------------------- #
def test_7_research_profile(packages):
    for sym in ("LUNR", "AAPL"):
        prof = packages[sym]["profile"]
        assert prof["business_summary"]
        assert "research_signals" in prof
        for key in ("segments", "customer_concentration", "competitive_positioning"):
            assert prof[key] is None
            assert any(n.startswith(key + ":") and "planned for v0.6" in n
                       for n in prof["notes"])


# -- §6.8 scoring ------------------------------------------------------------ #
def test_8_scores(packages):
    for sym in ("LUNR", "SCHD", "AAPL"):
        s = packages[sym]["score"]
        assert 0.0 <= s["total"] <= 100.0
    assert packages["SCHD"]["score"]["methodology"].startswith("etf")
    assert not packages["AAPL"]["score"]["methodology"].startswith("etf")


# -- §5 routes (blockers 5, 6) ----------------------------------------------- #
@pytest.mark.parametrize("path", ["/api/company/AAPL", "/api/company/AAPL/dcf",
                                  "/api/company/AAPL/historical",
                                  "/api/compare?symbols=AAPL,SCHD"])
def test_routes_require_auth(api, path):
    assert api["anon"].get(path).status_code == 401


@pytest.mark.parametrize("query", ["years=0", "years=21", "growth=abc",
                                   "discount=0.02&terminal=0.03"])
def test_dcf_route_bad_input_422(api, query):
    assert api["auth"].get(f"/api/company/AAPL/dcf?{query}").status_code == 422


def test_dcf_route_override(api):
    r = api["auth"].get("/api/company/AAPL/dcf?growth=0.08&discount=0.09&terminal=0.03")
    assert r.status_code == 200
    used = r.json()["dcf"]["assumptions_used"]
    assert (used["growth_rate"], used["discount_rate"], used["terminal_growth"]) == (0.08, 0.09, 0.03)


def test_historical_route(api):
    r = api["auth"].get("/api/company/AAPL/historical?years=3")
    assert r.status_code == 200
    body = r.json()
    assert body["coverage"]["months"] >= 35 and body["coverage"]["ps"] >= 90.0
    assert api["auth"].get("/api/company/AAPL/historical?years=11").status_code == 422


def test_compare_route(api):
    r = api["auth"].get("/api/compare?symbols=AAPL,SCHD,LUNR")
    assert r.status_code == 200
    assert [row["symbol"] for row in r.json()["rows"]] == ["AAPL", "SCHD", "LUNR"]
    assert api["auth"].get("/api/compare?symbols=AAPL").status_code in (400, 422)
    assert api["auth"].get("/api/compare?symbols=A,B,C,D,E").status_code in (400, 422)


@pytest.mark.parametrize("bad", ["TOOLONGSYMBOL123", "..%2Fetc"])
def test_bad_symbols_rejected(api, bad):
    assert api["auth"].get(f"/api/company/{bad}").status_code in (400, 404, 422)


def test_compare_matches_company_packages(packages):
    """Compare reads every value from the same package the company page
    shows. Live data can tick between the two builds, so price-based values
    get a small tolerance; statement-based values must be identical."""
    from stocklens import company as _company
    out = _company.compare_symbols(list(packages))
    for row in out["rows"]:
        ref = _company.compare_row(packages[row["symbol"]])
        for k in ("revenue_growth", "revenue_growth_period", "net_margin", "net_margin_period",
                  "distribution_stability", "not_applicable", "quote_type"):
            assert row[k] == ref[k], (row["symbol"], k)
        for k in ("score_total", "pe", "ps", "pb", "fcf_yield", "dividend_yield"):
            if ref[k] is None:
                assert row[k] is None, (row["symbol"], k)
            else:
                assert row[k] == pytest.approx(ref[k], rel=0.02), (row["symbol"], k)
    lunr = next(r for r in out["rows"] if r["symbol"] == "LUNR")
    assert lunr["net_margin"] < -20 and lunr["net_margin_period"].startswith("FY")
    assert lunr["distribution_stability"] is None
