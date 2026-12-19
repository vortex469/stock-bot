"""Contract §3.5 tests for stocklens.fundamental_score (F5, v0.5.0).

The scorer is a pure reducer: same inputs -> same output (R1), missing
inputs exclude components instead of zero-filling them (R8), weights
renormalize over scoreable components, and the payload carries the frozen
§3.5 shape (``components`` = {name: {score, inputs_used, missing}}).
"""
import json

import pytest

from stocklens import fundamental_score as FS

HEALTH_FULL = {
    "symbol": "TEST",
    "current_ratio": 2.0,
    "debt_to_equity": 0.5,
    "interest_coverage": 12.0,
    "net_debt": -5.0e9,
    "cash_runway_quarters": 10,
    "profitability_trends": {
        "net_margin": {"2025-09-30": 20.0},
        "gross_margin": {"2025-09-30": 45.0},
    },
    "dilution_pct_yoy": -1.0,
}

STATEMENTS_FULL = {
    "income": {
        "Net Income": {"2025-09-30": 20.0},
        "Total Revenue": {"2025-09-30": 100.0},
    },
    "balance_sheet": {
        "Stockholders Equity": {"2025-09-30": 100.0},
    },
    "cash_flow": {
        "Operating Cash Flow": {"2025-09-30": 30.0},
        "Free Cash Flow": {"2025-09-30": 25.0},
    },
    "derived": {
        "revenue_growth": {"2025-09-30": 10.0},
        "earnings_growth": {"2025-09-30": 12.0},
        "free_cash_flow": {"2025-09-30": 25.0},
        "operating_cash_flow": {"2025-09-30": 30.0},
    },
}

VALUATION_FULL = {"symbol": "TEST", "pe": 18.0, "fcf_yield": 0.06}

DIVIDENDS_FULL = {"symbol": "TEST", "payout_ratio": 0.45, "coverage": 1.8}


def _component(out, name):
    return out["components"][name]["score"]


# --------------------------------------------------------------------------
# frozen constants
# --------------------------------------------------------------------------
class TestFrozenConstants:
    def test_company_weights_frozen(self):
        assert FS.COMPANY_WEIGHTS == {
            "financial_health": 0.20, "profitability": 0.20,
            "growth": 0.15, "valuation": 0.15, "cash_flow": 0.15,
            "dilution": 0.10, "dividend_sustainability": 0.05,
        }
        assert sum(FS.COMPANY_WEIGHTS.values()) == pytest.approx(1.0)

    def test_etf_weights_frozen(self):
        assert FS.ETF_WEIGHTS == {
            "distribution_stability": 0.30, "distribution_growth": 0.20,
            "total_return_proxy": 0.25, "holdings_diversification": 0.15,
            "scale_liquidity": 0.10,
        }
        assert sum(FS.ETF_WEIGHTS.values()) == pytest.approx(1.0)

    def test_rubric_version(self):
        assert FS.RUBRIC_VERSION == "v0.5"


# --------------------------------------------------------------------------
# score_company
# --------------------------------------------------------------------------
class TestScoreCompany:
    def test_payload_shape_contract(self):
        out = FS.score_company(statements=STATEMENTS_FULL,
                               health=HEALTH_FULL,
                               valuation=VALUATION_FULL,
                               dividends=DIVIDENDS_FULL)
        assert out["methodology"] == "company-v1"
        assert out["rubric_version"] == "v0.5"
        assert out["symbol"] == "TEST"
        for key in ("total", "components", "weights_used",
                    "missing_components", "notes"):
            assert key in out
        # Contract §3.5 shape: every rubric component present, nested dict.
        assert set(out["components"]) == set(FS.COMPANY_WEIGHTS)
        for name, comp in out["components"].items():
            assert set(comp) == {"score", "inputs_used", "missing"}

    def test_no_inputs_total_none(self):
        out = FS.score_company()
        assert out["total"] is None
        assert set(out["missing_components"]) == set(FS.COMPANY_WEIGHTS)
        for name in FS.COMPANY_WEIGHTS:
            assert out["components"][name]["score"] is None
            assert out["components"][name]["missing"]
        assert out["weights_used"] == {}

    def test_missing_inputs_never_zero_filled(self):
        # Health-only: financial_health scoreable, everything else excluded
        # with an explanatory note — never a 0.0 score.
        health = {"symbol": "TEST", "current_ratio": 2.0}
        out = FS.score_company(health=health)
        scoreable = [n for n, c in out["components"].items()
                     if c["score"] is not None]
        assert scoreable == ["financial_health"]
        assert set(out["missing_components"]) == \
            set(FS.COMPANY_WEIGHTS) - {"financial_health"}
        assert any("excluded from scoring" in n for n in out["notes"])
        assert all(0.0 <= s <= 100.0 for s in
                   (c["score"] for c in out["components"].values()
                    if c["score"] is not None))

    def test_weights_renormalize_to_one(self):
        health = {"symbol": "TEST", "current_ratio": 2.0}
        out = FS.score_company(health=health)
        assert out["weights_used"] == {"financial_health": 1.0}
        assert out["total"] == pytest.approx(
            out["components"]["financial_health"]["score"])

    def test_full_inputs_total_in_bounds(self):
        out = FS.score_company(statements=STATEMENTS_FULL,
                               health=HEALTH_FULL,
                               valuation=VALUATION_FULL,
                               dividends=DIVIDENDS_FULL)
        assert out["total"] is not None
        assert 0.0 <= out["total"] <= 100.0
        assert sum(out["weights_used"].values()) == pytest.approx(1.0)
        assert out["missing_components"] == []

    def test_pe_lower_scores_higher(self):
        cheap = FS.score_company(valuation={"symbol": "T", "pe": 8.0})
        rich = FS.score_company(valuation={"symbol": "T", "pe": 36.0})
        assert _component(cheap, "valuation") > _component(rich, "valuation")

    def test_fcf_yield_higher_scores_higher(self):
        good = FS.score_company(valuation={"symbol": "T", "fcf_yield": 0.08})
        weak = FS.score_company(valuation={"symbol": "T", "fcf_yield": 0.01})
        assert _component(good, "valuation") > _component(weak, "valuation")

    def test_dilution_negative_is_good(self):
        shrinking = FS.score_company(health={"dilution_pct_yoy": -3.0})
        issuing = FS.score_company(health={"dilution_pct_yoy": 3.0})
        assert _component(shrinking, "dilution") > \
            _component(issuing, "dilution")

    def test_health_monotonic_current_ratio(self):
        strong = FS.score_company(health={"current_ratio": 3.0})
        weak = FS.score_company(health={"current_ratio": 0.4})
        assert _component(strong, "financial_health") > \
            _component(weak, "financial_health")

    def test_roe_proxy_derived_from_statements(self):
        out = FS.score_company(statements=STATEMENTS_FULL)
        used = out["components"]["profitability"]["inputs_used"]
        assert any("roe" in str(u).lower() for u in used)
        # NI 20 / equity 100 -> roe proxy 0.2 (within the 0..0.25 band).
        assert _component(out, "profitability") is not None

    def test_growth_from_derived_series(self):
        out = FS.score_company(statements=STATEMENTS_FULL)
        assert _component(out, "growth") is not None
        used = out["components"]["growth"]["inputs_used"]
        assert used  # revenue_growth + earnings_growth labelled

    def test_cash_flow_component(self):
        out = FS.score_company(statements=STATEMENTS_FULL)
        assert _component(out, "cash_flow") is not None

    def test_dividend_sustainability_excluded_without_dividends(self):
        out = FS.score_company(statements=STATEMENTS_FULL,
                               health=HEALTH_FULL,
                               valuation=VALUATION_FULL)
        assert "dividend_sustainability" in out["missing_components"]
        assert _component(out, "dividend_sustainability") is None
        assert any("dividend_sustainability" in n for n in out["notes"])

    def test_dividend_sustainability_scored_with_dividends(self):
        out = FS.score_company(statements=STATEMENTS_FULL,
                               health=HEALTH_FULL,
                               valuation=VALUATION_FULL,
                               dividends=DIVIDENDS_FULL)
        score = _component(out, "dividend_sustainability")
        assert score is not None
        # payout 0.45 sits in the sustainable 0.20-0.70 band (100);
        # coverage 1.8x >= 1.5 (100).
        assert score == pytest.approx(100.0)

    def test_deterministic_serialization(self):
        kwargs = dict(statements=STATEMENTS_FULL, health=HEALTH_FULL,
                      valuation=VALUATION_FULL, dividends=DIVIDENDS_FULL)
        a = json.dumps(FS.score_company(**kwargs), sort_keys=True)
        b = json.dumps(FS.score_company(**kwargs), sort_keys=True)
        assert a == b


# --------------------------------------------------------------------------
# score_etf
# --------------------------------------------------------------------------
ETF_BLOCK_FULL = {
    "symbol": "TESTETF",
    "frequency": "quarterly",
    "variable_distributions": False,
    "yoy_growth": {"2025": 5.0},
    "cagr": 4.0,
    "total_return_proxy": 0.15,
    "top_holdings": [
        {"name": "AAA", "pct": 0.05}, {"name": "BBB", "pct": 0.04},
        {"name": "CCC", "pct": 0.03},
    ],
    "sector_weightings": {"technology": 0.30, "healthcare": 0.20},
    "total_assets": 5.0e10,
}


class TestScoreEtf:
    def test_payload_shape_contract(self):
        out = FS.score_etf(etf_block=ETF_BLOCK_FULL)
        assert out["methodology"] == "etf-v1"
        assert out["symbol"] == "TESTETF"
        assert set(out["components"]) == set(FS.ETF_WEIGHTS)
        for name, comp in out["components"].items():
            assert set(comp) == {"score", "inputs_used", "missing"}

    def test_no_inputs_total_none(self):
        out = FS.score_etf()
        assert out["total"] is None
        assert set(out["missing_components"]) == set(FS.ETF_WEIGHTS)
        for name in FS.ETF_WEIGHTS:
            assert out["components"][name]["score"] is None

    def test_stability_regular_beats_variable(self):
        regular = FS.score_etf(dividends={"frequency": "quarterly",
                                          "variable_distributions": False})
        variable = FS.score_etf(dividends={"frequency": "quarterly",
                                           "variable_distributions": True})
        assert _component(regular, "distribution_stability") > \
            _component(variable, "distribution_stability")

    def test_frequency_category_scores(self):
        q = FS.score_etf(dividends={"frequency": "quarterly"})
        w = FS.score_etf(dividends={"frequency": "weekly"})
        irr = FS.score_etf(dividends={"frequency": "irregular"})
        assert _component(q, "distribution_stability") == pytest.approx(100.0)
        assert _component(w, "distribution_stability") == pytest.approx(70.0)
        assert _component(irr, "distribution_stability") == pytest.approx(0.0)

    def test_growth_component(self):
        out = FS.score_etf(dividends={"yoy_growth": {"2025": 5.0},
                                      "cagr": 4.0})
        assert _component(out, "distribution_growth") is not None
        # Both inside the -10..15 percent band -> positive score.
        assert _component(out, "distribution_growth") > 0.0

    def test_trp_fraction_band(self):
        low = FS.score_etf(etf_block={"total_return_proxy": 0.0})
        mid = FS.score_etf(etf_block={"total_return_proxy": 0.15})
        high = FS.score_etf(etf_block={"total_return_proxy": 0.45})
        assert _component(low, "total_return_proxy") < \
            _component(mid, "total_return_proxy")
        # 0.45 clamps at the frozen hi=0.40 anchor -> 100.
        assert _component(high, "total_return_proxy") == pytest.approx(100.0)

    def test_diversification_concentration(self):
        concentrated = FS.score_etf(etf_block={
            "top_holdings": [{"name": "X", "pct": 0.60}],
            "sector_weightings": {"technology": 0.55},
        })
        diversified = FS.score_etf(etf_block={
            "top_holdings": [{"name": f"H{i}", "pct": 0.02}
                             for i in range(10)],
            "sector_weightings": {"technology": 0.18},
        })
        assert _component(concentrated, "holdings_diversification") < \
            _component(diversified, "holdings_diversification")

    def test_scale_liquidity_log_band(self):
        big = FS.score_etf(etf_block={"total_assets": 2.0e10})
        small = FS.score_etf(etf_block={"total_assets": 5.0e7})
        assert _component(big, "scale_liquidity") > \
            _component(small, "scale_liquidity")
        assert _component(small, "scale_liquidity") == pytest.approx(0.0)

    def test_contract_positional_form(self):
        # score_etf(dividends, research, price_history) — contract positional
        # form with the weights/data rescue.
        dividends = {"symbol": "POS", "frequency": "monthly",
                     "variable_distributions": False,
                     "yoy_growth": {"2025": 3.0}}
        research = {"total_return_proxy": 0.10, "total_assets": 1.0e9}
        out = FS.score_etf(dividends, research, None)
        assert out["methodology"] == "etf-v1"
        assert out["symbol"] == "POS"
        assert _component(out, "distribution_stability") is not None
        assert _component(out, "total_return_proxy") is not None

    def test_full_inputs_total_in_bounds(self):
        out = FS.score_etf(etf_block=ETF_BLOCK_FULL)
        assert out["total"] is not None
        assert 0.0 <= out["total"] <= 100.0
        assert sum(out["weights_used"].values()) == pytest.approx(1.0)

    def test_deterministic_serialization(self):
        a = json.dumps(FS.score_etf(etf_block=ETF_BLOCK_FULL), sort_keys=True)
        b = json.dumps(FS.score_etf(etf_block=ETF_BLOCK_FULL), sort_keys=True)
        assert a == b

def test_latest_growth_nm_not_replaced_by_older_period():
    # an n/m latest year must exclude the input, not fall back to an older
    # year's growth (that would score stale data as current)
    from stocklens import fundamental_score as S
    derived = {"earnings_growth": {"2024-12-31": 25.0, "2025-12-31": None}}
    nm = {"earnings_growth": ["2025-12-31"]}
    assert S._latest_growth(derived, nm, "earnings_growth") is None
    assert S._latest_growth(derived, {}, "earnings_growth") == 25.0  # merely missing: unchanged
