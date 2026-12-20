"""Contract §3.1 tests for stocklens.fundamentals (F1, v0.5.0).

Offline only: every public function is exercised through the injected
``fetch`` seam, so no test touches the network and all numerics are
deterministic (contract §1). Fixtures mirror the real provider shapes:
``data.get_financials`` returns period-outer ``{Timestamp: {row: value}}``
dicts with NaN already coerced to None, and ``info`` mirrors yfinance's
``Ticker.get_info()``.
"""
import json

import pandas as pd
import pytest

from stocklens import fundamentals as F

# --------------------------------------------------------------------------
# Fixture builders
# --------------------------------------------------------------------------

Q_PERIODS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]
A_PERIODS = ["2026-09-30", "2025-09-30", "2024-09-30", "2023-09-30", "2022-09-30"]
FUTURE = "2026-12-31"


def _ts(s):
    return pd.Timestamp(s)


def _frames(periods, rev0=1000.0, rev_step=100.0):
    """Period-outer income/balance/cashflow frames, AAPL-style row names."""
    inc, bal, cflow = {}, {}, {}
    for i, p in enumerate(periods):
        rev = rev0 - rev_step * i
        inc[_ts(p)] = {
            "Operating Revenue": rev,          # A4: primary "Total Revenue" absent
            "Gross Profit": rev * 0.46,
            "Operating Income": rev * 0.30,
            "Net Income": rev * 0.25,
            "Interest Expense": 10.0 + i,
            "EBIT": rev * 0.31,
        }
        bal[_ts(p)] = {
            "Cash And Cash Equivalents": 500.0 - 10.0 * i,
            "Current Assets": 300.0 + 5.0 * i,
            "Current Liabilities": 150.0 + 2.0 * i,
            "Inventory": 40.0,
            "Total Debt": 200.0 - 5.0 * i,
            "Stockholders Equity": 120.0 + 3.0 * i,
            "Ordinary Shares Number": 15000.0 + 100.0 * i,
        }
        cflow[_ts(p)] = {
            "Operating Cash Flow": rev * 0.35,
            "Free Cash Flow": rev * 0.30,
            "Capital Expenditure": -rev * 0.05,
        }
    return {"income": inc, "balance_sheet": bal, "cashflow": cflow}


@pytest.fixture
def eq_bundle():
    return {
        "info": {"quoteType": "EQUITY", "longName": "Test Corp",
                 "sector": "Technology", "industry": "Software",
                 "fullTimeEmployees": 1000, "longBusinessSummary": "A test company."},
        "statements_annual": _frames(A_PERIODS),
        "statements_quarterly": _frames(Q_PERIODS + [FUTURE]),
        "entity_name": "Test Corp",
        "fts_backlog": [{"form": "10-K", "filing_date": "2026-01-01",
                         "accession": "0001", "url": "https://x/1",
                         "company": "Test Corp"}],
        "fts_gov": [],
    }


@pytest.fixture
def etf_bundle():
    return {
        "info": {"quoteType": "ETF", "fundFamily": "Test Funds",
                 "category": "Large Value", "totalAssets": 1.0e10},
        "funds_data": {"fund_overview": {"categoryName": "Large Value",
                                         "family": "Test Funds"}},
    }


def _fetch(bundle):
    return lambda symbol: bundle


# --------------------------------------------------------------------------
# classify_instrument
# --------------------------------------------------------------------------

class TestClassify:
    def test_equity_mapping(self, eq_bundle):
        out = F.classify_instrument("TEST", fetch=_fetch(eq_bundle))
        assert out["quote_type"] == "equity"
        assert out["source"] == "yahoo"

    def test_etf_mapping(self, etf_bundle):
        out = F.classify_instrument("TEST", fetch=_fetch(etf_bundle))
        assert out["quote_type"] == "etf"
        assert out["family"] == "Test Funds"
        assert out["category"] == "Large Value"
        assert out["total_assets"] == pytest.approx(1.0e10)

    def test_unknown_mapping(self):
        out = F.classify_instrument("TEST",
                                    fetch=_fetch({"info": {"quoteType": "MUTUALFUND"}}))
        assert out["quote_type"] == "unknown"
        assert any("unmapped" in n for n in out["notes"])

    def test_missing_quote_type_is_unknown(self):
        out = F.classify_instrument("TEST", fetch=_fetch({}))
        assert out["quote_type"] == "unknown"
        assert out["errors"]

    def test_fetch_exception_captured(self):
        def boom(symbol):
            raise RuntimeError("provider down")

        out = F.classify_instrument("TEST", fetch=boom)
        assert out["quote_type"] == "unknown"
        assert any("provider down" in e for e in out["errors"])

    def test_bad_symbol_raises(self):
        with pytest.raises(ValueError):
            F.classify_instrument("BAD SYM")


# --------------------------------------------------------------------------
# financial_statements
# --------------------------------------------------------------------------

class TestStatements:
    def test_payload_keys(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch(eq_bundle))
        for key in ("symbol", "source", "generated_at_utc", "frequency",
                    "periods", "income", "balance_sheet", "cash_flow",
                    "derived", "ttm", "errors", "notes"):
            assert key in out, key
        assert out["source"] == "yahoo"

    def test_periods_ascending_and_capped(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual", years=99,
                                     fetch=_fetch(eq_bundle))
        assert out["periods"] == sorted(out["periods"])
        assert len(out["periods"]) <= 5
        assert any("clamped" in n for n in out["notes"])

    def test_row_names_preserved(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch(eq_bundle))
        assert "Operating Revenue" in out["income"]
        assert "Operating Cash Flow" in out["cash_flow"]

    def test_revenue_fallback_note_a4(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch(eq_bundle))
        assert any("Operating Revenue" in n for n in out["notes"])

    def test_revenue_growth_values(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch(eq_bundle))
        rg = out["derived"]["revenue_growth"]
        # rev 1000 (2026) vs 900 (2025) -> +11.1111%
        assert rg["2026-09-30"] == pytest.approx((1000.0 / 900.0 - 1.0) * 100, abs=1e-3)
        assert rg["2022-09-30"] is None  # no prior period

    def test_all_six_derived_keys(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch(eq_bundle))
        for key in ("revenue_growth", "earnings_growth", "gross_profit_growth",
                    "operating_income_growth", "free_cash_flow",
                    "operating_cash_flow"):
            assert key in out["derived"], key

    def test_quarterly_excludes_future_periods(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="quarterly",
                                     fetch=_fetch(eq_bundle))
        assert all(p <= FUTURE for p in out["periods"])
        assert FUTURE not in out["periods"]
        assert any("dated after today excluded" in n for n in out["notes"])

    def test_ttm_sums_last_four_quarters(self, eq_bundle):
        out = F.financial_statements("TEST", frequency="ttm",
                                     fetch=_fetch(eq_bundle))
        ttm = out["ttm"]
        assert isinstance(ttm, dict)
        assert ttm["periods_used"] == ["2025-12-31", "2026-03-31",
                                       "2026-06-30", "2026-09-30"]
        assert ttm["revenue"] == pytest.approx(3400.0)
        assert ttm["free_cash_flow"] == pytest.approx(0.30 * 3400.0)

    def test_ttm_none_for_other_frequencies(self, eq_bundle):
        for freq in ("annual", "quarterly"):
            out = F.financial_statements("TEST", frequency=freq,
                                         fetch=_fetch(eq_bundle))
            assert out["ttm"] is None

    def test_ttm_requires_four_quarters(self):
        thin = {"statements_quarterly": _frames(Q_PERIODS[:3])}
        out = F.financial_statements("TEST", frequency="ttm", fetch=_fetch(thin))
        assert out["ttm"] is None
        assert any("TTM requires 4" in n for n in out["notes"])

    def test_fcf_fallback_when_row_absent(self):
        frames = _frames(Q_PERIODS)
        for cells in frames["cashflow"].values():
            del cells["Free Cash Flow"]
        out = F.financial_statements("TEST", frequency="quarterly",
                                     fetch=_fetch({"statements_quarterly": frames}))
        fcf = out["derived"]["free_cash_flow"]
        # OCF 350 + capex (-50) = 300 for the latest quarter
        assert fcf["2026-09-30"] == pytest.approx(300.0)
        assert any("operating cash flow − |capex|" in n for n in out["notes"])

    def test_str_keyed_periods_parse(self):
        frames = {"statements_quarterly": {
            "income": {"2026-09-30 00:00:00": {"Total Revenue": 100.0},
                       "2026-06-30 00:00:00": {"Total Revenue": 90.0}},
            "balance_sheet": {}, "cashflow": {}}}
        out = F.financial_statements("TEST", frequency="quarterly",
                                     fetch=_fetch(frames))
        assert out["periods"] == ["2026-06-30", "2026-09-30"]

    def test_bad_frequency_raises_before_fetch(self):
        calls = []

        def counting_fetch(symbol):
            calls.append(symbol)
            return {}

        with pytest.raises(ValueError):
            F.financial_statements("TEST", frequency="bogus",
                                   fetch=counting_fetch)
        assert calls == []  # validated before any provider call

    def test_empty_bundle_degrades_without_zeros(self):
        out = F.financial_statements("TEST", frequency="annual",
                                     fetch=_fetch({}))
        assert out["errors"]
        assert out["income"] == {}
        assert out["derived"]["revenue_growth"] == {}
        # no fabricated numbers anywhere
        assert out["ttm"] is None


# --------------------------------------------------------------------------
# financial_health
# --------------------------------------------------------------------------

class TestHealth:
    def test_payload_keys(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        for key in ("symbol", "as_of_period", "cash_and_equivalents",
                    "total_debt", "net_debt", "current_ratio", "quick_ratio",
                    "debt_to_equity", "interest_coverage",
                    "cash_burn_quarterly", "cash_runway_quarters",
                    "profitability_trends", "share_count_history",
                    "dilution_pct_yoy", "distress", "errors", "notes"):
            assert key in out, key

    def test_ratio_values(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        assert out["current_ratio"] == pytest.approx(300.0 / 150.0, abs=1e-3)
        assert out["quick_ratio"] == pytest.approx(260.0 / 150.0, abs=1e-3)
        assert out["debt_to_equity"] == pytest.approx(200.0 / 120.0, abs=1e-3)
        # operating income (rev*0.30 = 300), not provider EBIT (310)
        assert out["interest_coverage"] == pytest.approx(300.0 / 10.0, abs=1e-3)
        assert out["net_debt"] == pytest.approx(-300.0)

    def test_burn_and_runway(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        # OCF last 4 quarters: 245, 280, 315, 350 -> mean 297.5 (positive)
        assert out["cash_burn_quarterly"] == pytest.approx(297.5)
        assert out["cash_runway_quarters"] is None  # not burning

    def test_burning_cash_runway_and_streak(self):
        frames = _frames(Q_PERIODS)
        for cells in frames["cashflow"].values():
            cells["Operating Cash Flow"] = -100.0
            cells["Free Cash Flow"] = -120.0
        bundle = {"statements_quarterly": frames, "statements_annual": frames,
                  "info": {"quoteType": "EQUITY"}}
        out = F.financial_health("TEST", fetch=_fetch(bundle))
        assert out["distress"]["burning_cash"] is True
        assert out["cash_runway_quarters"] == pytest.approx(5.0)  # 500 / 100
        assert out["distress"]["negative_fcf_streak"] == 5

    def test_margins_are_percent(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        trends = out["profitability_trends"]
        assert trends["net_margin"]["2026-09-30"] == pytest.approx(25.0)
        assert trends["gross_margin"]["2026-09-30"] == pytest.approx(46.0)
        assert trends["operating_margin"]["2026-09-30"] == pytest.approx(30.0)

    def test_share_history_and_dilution(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        hist = out["share_count_history"]
        assert hist and hist == sorted(hist, key=lambda e: e["period"])
        assert hist[-1] == {"period": "2026-09-30", "shares": 15000.0}
        # newest 15000 vs 4 quarters earlier 15400 -> negative dilution
        assert out["dilution_pct_yoy"] == pytest.approx(
            (15000.0 / 15400.0 - 1.0) * 100, abs=1e-3)

    def test_distress_limitations_documented(self, eq_bundle):
        out = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        assert out["distress"]["limitations"]
        assert out["distress"]["debt_trend"] in ("rising", "falling", "flat", None)

    def test_etf_block_all_none_with_note(self, etf_bundle):
        out = F.financial_health("TEST", fetch=_fetch(etf_bundle))
        for key in ("cash_and_equivalents", "total_debt", "net_debt",
                    "current_ratio", "quick_ratio", "debt_to_equity",
                    "interest_coverage", "cash_burn_quarterly",
                    "cash_runway_quarters", "dilution_pct_yoy"):
            assert out[key] is None, key
        assert any("etf" in n.lower() for n in out["notes"])

    def test_empty_bundle_no_silent_zeros(self):
        out = F.financial_health("TEST", fetch=_fetch({}))
        assert out["cash_and_equivalents"] is None
        assert out["current_ratio"] is None
        assert out["distress"]["burning_cash"] is None
        assert any("not zero" in n for n in out["notes"])

    def test_missing_inventory_quick_ratio_none_with_note(self):
        frames = _frames(Q_PERIODS)
        for cells in frames["balance_sheet"].values():
            cells.pop("Inventory", None)
        bundle = {"statements_quarterly": frames, "statements_annual": frames,
                  "info": {"quoteType": "EQUITY"}}
        out = F.financial_health("TEST", fetch=_fetch(bundle))
        assert out["current_ratio"] == pytest.approx(300.0 / 150.0, abs=1e-3)
        assert out["quick_ratio"] is None
        assert any(n.startswith("quick_ratio: inventory not reported")
                   for n in out["notes"])

    def test_interest_coverage_operating_loss_negative_lunr_like(self):
        # regression: LUNR 2026-09 operating income -34.25M, provider EBIT
        # +1.18M (non-operating gains), interest 4.53M -> was 0.26x
        frames = _frames(Q_PERIODS)
        latest = frames["income"][_ts(Q_PERIODS[0])]
        latest.update({"Operating Income": -34.25e6, "EBIT": 1.18e6,
                       "Interest Expense": 4.53e6})
        out = F.financial_health("TEST", fetch=_fetch(
            {"statements_quarterly": frames, "info": {"quoteType": "EQUITY"}}))
        assert out["interest_coverage"] == pytest.approx(-34.25 / 4.53, abs=1e-3)
        assert any(n.startswith("interest_coverage: operating loss in 2026-09-30")
                   for n in out["notes"])

    def test_interest_coverage_same_period(self):
        # latest quarter lacks interest expense: numerator must come from the
        # same (previous) quarter as the denominator, not the latest one
        frames = _frames(Q_PERIODS)
        del frames["income"][_ts(Q_PERIODS[0])]["Interest Expense"]
        out = F.financial_health("TEST", fetch=_fetch(
            {"statements_quarterly": frames, "info": {"quoteType": "EQUITY"}}))
        assert out["interest_coverage"] == pytest.approx(900.0 * 0.30 / 11.0, abs=1e-3)

    def test_interest_coverage_ebit_fallback_noted(self):
        frames = _frames(Q_PERIODS)
        for cells in frames["income"].values():
            del cells["Operating Income"]
        out = F.financial_health("TEST", fetch=_fetch(
            {"statements_quarterly": frames, "info": {"quoteType": "EQUITY"}}))
        assert out["interest_coverage"] == pytest.approx(310.0 / 10.0, abs=1e-3)
        assert any("used provider EBIT" in n for n in out["notes"])

    def test_missing_interest_explained(self):
        frames = _frames(Q_PERIODS)
        for cells in frames["income"].values():
            del cells["Interest Expense"]
        bundle = {"statements_quarterly": frames,
                  "info": {"quoteType": "EQUITY"}}
        out = F.financial_health("TEST", fetch=_fetch(bundle))
        assert out["interest_coverage"] is None
        assert any("Interest Expense" in n for n in out["notes"])


# --------------------------------------------------------------------------
# company_research
# --------------------------------------------------------------------------

class TestResearch:
    def test_payload_keys(self, eq_bundle):
        out = F.company_research("TEST", fetch=_fetch(eq_bundle))
        for key in ("symbol", "name", "business_summary", "sector", "industry",
                    "employees", "segments", "customer_concentration",
                    "research_signals", "competitive_positioning",
                    "errors", "notes"):
            assert key in out, key
        assert out["name"] == "Test Corp"
        assert out["employees"] == 1000.0

    def test_unavailable_blocks_are_none_with_notes(self, eq_bundle):
        out = F.company_research("TEST", fetch=_fetch(eq_bundle))
        assert out["segments"] is None
        assert out["customer_concentration"] is None
        assert out["competitive_positioning"] is None
        joined = " ".join(out["notes"]).lower()
        assert "segment" in joined
        assert "customer_concentration" in joined
        assert "competitive" in joined

    def test_deferred_research_fields_say_v06(self, eq_bundle):
        # requirement 7: segments / concentration / positioning are out of
        # scope for v0.5 and each note says so explicitly
        out = F.company_research("TEST", fetch=_fetch(eq_bundle))
        for key in ("segments", "customer_concentration", "competitive_positioning"):
            assert out[key] is None
            note = next(n for n in out["notes"] if n.startswith(key + ":"))
            assert "planned for v0.6" in note and "§" not in note

    def test_research_signals_link_shape(self, eq_bundle):
        out = F.company_research("TEST", fetch=_fetch(eq_bundle))
        hits = out["research_signals"]["backlog"]
        assert hits and set(hits[0]) >= {"form", "filing_date", "accession",
                                         "url", "company"}

    def test_name_fallback_chain(self):
        out = F.company_research("TEST",
                                 fetch=_fetch({"info": {"shortName": "Shorty"}}))
        assert out["name"] == "Shorty"

    def test_etf_noted(self, etf_bundle):
        out = F.company_research("TEST", fetch=_fetch(etf_bundle))
        assert any("etf" in n.lower() for n in out["notes"])


# --------------------------------------------------------------------------
# Cross-cutting contract guarantees
# --------------------------------------------------------------------------

class TestContractGuarantees:
    def test_deterministic_and_json_serializable(self, eq_bundle):
        for fn in (F.classify_instrument, F.company_research):
            a = fn("TEST", fetch=_fetch(eq_bundle))
            b = fn("TEST", fetch=_fetch(eq_bundle))
            assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        for freq in ("annual", "quarterly", "ttm"):
            a = F.financial_statements("TEST", frequency=freq,
                                       fetch=_fetch(eq_bundle))
            b = F.financial_statements("TEST", frequency=freq,
                                       fetch=_fetch(eq_bundle))
            assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        h1 = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        h2 = F.financial_health("TEST", fetch=_fetch(eq_bundle))
        assert json.dumps(h1, sort_keys=True) == json.dumps(h2, sort_keys=True)
        # every payload must round-trip through strict JSON (web layer)
        for payload in (a, b, h1, h2):
            json.dumps(payload)

    def test_injected_fetch_never_touches_network(self, eq_bundle):
        calls = []

        def spy(symbol):
            calls.append(symbol)
            return eq_bundle

        F.classify_instrument("TEST", fetch=spy)
        F.financial_statements("TEST", frequency="annual", fetch=spy)
        F.financial_health("TEST", fetch=spy)
        F.company_research("TEST", fetch=spy)
        assert calls and set(calls) == {"TEST"}

# --------------------------------------------------------------------------- #
# growth n/m: negative/zero base or sign change (dashboard round 2, #3)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("cur, prev, expected, nm", [
    (110.0, 100.0, 10.0, False),
    (0.0, 100.0, -100.0, False),        # positive base to zero: meaningful
    (-283.4, 61.8, None, True),         # sign change (LUNR FY2024: was -558.9%)
    (-83.3, -283.4, None, True),        # negative base (LUNR FY2025: was -70.6%)
    (50.0, -10.0, None, True),          # negative -> positive
    (10.0, 0.0, None, True),            # zero base
    (None, 100.0, None, False),         # missing, not n/m
    (100.0, None, None, False),
])
def test_growth_pct_rule(cur, prev, expected, nm):
    pct, flagged = F._growth_pct(cur, prev)
    assert flagged is nm
    assert pct == (pytest.approx(expected) if expected is not None else None)


def test_statements_flag_nm_growth_lunr_like():
    frames = _frames(A_PERIODS)
    ni = {A_PERIODS[2]: 61.8e6, A_PERIODS[1]: -283.4e6, A_PERIODS[0]: -83.3e6}
    for p, v in ni.items():
        frames["income"][_ts(p)]["Net Income"] = v
    out = F.financial_statements("TEST", frequency="annual", fetch=_fetch(
        {"statements_annual": frames, "info": {"quoteType": "EQUITY"}}))
    eg = out["derived"]["earnings_growth"]
    assert eg[A_PERIODS[1]] is None and eg[A_PERIODS[0]] is None
    assert out["growth_not_meaningful"]["earnings_growth"] == [A_PERIODS[1], A_PERIODS[0]]
    assert "revenue_growth" not in out["growth_not_meaningful"]
    assert any(n.startswith("earnings_growth: n/m for") for n in out["notes"])


# --------------------------------------------------------------------------- #
# dashboard round 3: placeholder zeros, LUNR operating income growth
# --------------------------------------------------------------------------- #
def test_growth_pct_lunr_operating_income_widening_loss():
    # LUNR operating income FY2024 -52.352M -> FY2025 -87.231M printed +66.6%
    assert F._growth_pct(-87_231_000.0, -52_352_000.0) == (None, True)


def test_net_income_placeholder_zero_is_missing():
    # LUNR FY2022: Yahoo "Net Income" 0.0 while the continuing-ops row is
    # -6,405,000 -> None + note (dashboard showed 0 instead of "—")
    frames = _frames(A_PERIODS)
    p = A_PERIODS[3]
    frames["income"][_ts(p)].update({
        "Net Income": 0.0, "Net Income Common Stockholders": 0.0,
        "Net Income From Continuing Operation Net Minority Interest": -6_405_000.0})
    out = F.financial_statements("TEST", frequency="annual", fetch=_fetch(
        {"statements_annual": frames, "info": {"quoteType": "EQUITY"}}))
    assert out["income"]["Net Income"][p] is None
    assert out["income"]["Net Income Common Stockholders"][p] is None
    assert out["income"]["Net Income From Continuing Operation Net Minority Interest"][p] == -6_405_000.0
    assert out["derived"]["earnings_growth"][p] is None
    assert any("provider reported 0" in n and p in n for n in out["notes"])
    # other periods untouched
    assert out["income"]["Net Income"][A_PERIODS[0]] == pytest.approx(1000.0 * 0.25)


def test_net_income_zero_kept_when_no_sibling_disagrees():
    from datetime import date
    inc = {"Net Income": {date(2024, 12, 31): 0.0},
           "Net Income Common Stockholders": {date(2024, 12, 31): 0.0}}
    notes: list = []
    F._drop_placeholder_zeros(inc, notes)
    assert inc["Net Income"][date(2024, 12, 31)] == 0.0 and notes == []
