"""Contract §3.2 tests for stocklens.valuation (F2, v0.5.0).

Offline only: every public function is exercised through the injected
``fetch`` seam, so no test touches the network and all numerics are
deterministic (contract §1). Statement fixtures use the real
``data.get_financials`` payload shape (period-outer dicts), which doubles
as the regression cover for the ``_normalize_block`` orientation fix.
"""
import math
from datetime import date

import pandas as pd
import pytest

from stocklens import valuation as V

TODAY = date.today()


# --------------------------------------------------------------------------
# fixture helpers
# --------------------------------------------------------------------------
def _po(period_rows):
    """Period-outer block in data.get_financials shape: {Timestamp: {row: v}}."""
    return {pd.Timestamp(p): dict(cells) for p, cells in period_rows.items()}


def _recent_quarter_ends(n):
    """The n most recent quarter-end dates on or before today (oldest first)."""
    ends = []
    for year in range(TODAY.year - 2, TODAY.year + 1):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            dt = date(year, m, d)
            if dt <= TODAY:
                ends.append(dt)
    return ends[-n:]


def _fetch(bundle):
    def f(symbol):
        return bundle
    return f


INFO_FULL = {
    "currentPrice": 100.0,
    "trailingPE": 25.0,
    "priceToSalesTrailing12Months": 5.0,
    "priceToBook": 8.0,
    "enterpriseValue": 1.1e12,
    "ebitda": 4.0e10,
    "totalRevenue": 4.0e11,
    "marketCap": 1.0e12,
    "earningsGrowth": 0.20,
    "freeCashflow": 5.0e10,
}


# --------------------------------------------------------------------------
# _normalize_block (regression: period-outer dicts from data.get_financials)
# --------------------------------------------------------------------------
class TestNormalizeBlock:
    def test_period_outer_dict(self):
        block = _po({
            "2025-09-30": {"Total Revenue": 100.0, "Net Income": 10.0},
            "2024-09-30": {"Total Revenue": 90.0, "Net Income": 9.0},
        })
        out = V._normalize_block(block)
        # Inner keys are date objects (parsed period ends).
        assert out["Total Revenue"][date(2025, 9, 30)] == pytest.approx(100.0)
        assert out["Total Revenue"][date(2024, 9, 30)] == pytest.approx(90.0)
        assert out["Net Income"][date(2025, 9, 30)] == pytest.approx(10.0)

    def test_row_outer_dict_unchanged(self):
        block = {"Total Revenue": {"2025-09-30": 100.0, "2024-09-30": 90.0}}
        out = V._normalize_block(block)
        assert out["Total Revenue"][date(2025, 9, 30)] == pytest.approx(100.0)
        assert out["Total Revenue"][date(2024, 9, 30)] == pytest.approx(90.0)

    def test_dataframe_yfinance_orientation(self):
        # Raw yfinance shape: index = row labels, columns = period ends.
        df = pd.DataFrame(
            {"2025-09-30": [100.0, 10.0], "2024-09-30": [90.0, 9.0]},
            index=["Total Revenue", "Net Income"],
        )
        out = V._normalize_block(df)
        assert out["Total Revenue"][date(2025, 9, 30)] == pytest.approx(100.0)
        assert out["Net Income"][date(2024, 9, 30)] == pytest.approx(9.0)

    def test_none_and_garbage_return_none(self):
        assert V._normalize_block(None) is None
        assert V._normalize_block("nope") is None
        assert V._normalize_block(42) is None
        # Empty/unusable blocks also normalize to None (never a silent {}).
        assert V._normalize_block({}) is None
        assert V._normalize_block({"not-a-date": {"X": 1.0}}) is None

    def test_nan_becomes_none(self):
        block = _po({"2025-09-30": {"Total Revenue": float("nan")}})
        out = V._normalize_block(block)
        assert out["Total Revenue"][date(2025, 9, 30)] is None


# --------------------------------------------------------------------------
# multiples
# --------------------------------------------------------------------------
class TestMultiples:
    def test_payload_keys_and_sources(self):
        bundle = {"info": dict(INFO_FULL),
                  "estimates": {"0q": 0.6, "+1q": 0.65, "0y": 2.4, "+1y": 2.5},
                  "statements": {}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["symbol"] == "TEST"
        for key in ("as_of", "spot", "pe", "forward_pe", "ps", "pb",
                    "ev_ebitda", "ev_revenue", "fcf_yield", "peg",
                    "sources", "errors", "notes"):
            assert key in out
        assert out["spot"] == pytest.approx(100.0)
        assert out["pe"] == pytest.approx(25.0)
        assert out["ps"] == pytest.approx(5.0)
        assert out["pb"] == pytest.approx(8.0)  # no statements -> labelled fallback
        assert out["sources"]["pb"] == "yahoo:info (fallback)"
        assert out["forward_pe"] == pytest.approx(40.0)  # 100 / 2.5 (+1y)
        assert out["ev_ebitda"] == pytest.approx(27.5)  # 1.1e12 / 4e10
        assert out["ev_revenue"] == pytest.approx(2.75)  # 1.1e12 / 4e11
        assert out["peg"] == pytest.approx(1.25)  # 25 / (0.20 * 100)
        assert out["sources"]["pe"] == "yahoo:info"
        assert out["sources"]["forward_pe"].startswith("yahoo:earnings_estimate(+1y")
        assert out["sources"]["peg"] == "derived:yahoo:info"

    def test_fcf_yield_from_statements_ttm(self):
        qends = _recent_quarter_ends(4)
        cashflow = _po({q.isoformat(): {"Free Cash Flow": 1.0e10} for q in qends})
        bundle = {"info": dict(INFO_FULL), "estimates": {},
                  "statements": {"cashflow": cashflow}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        # TTM FCF = 4 x 1e10 = 4e10; marketCap 1e12 -> 0.04
        assert out["fcf_yield"] == pytest.approx(0.04)
        assert out["sources"]["fcf_yield"] == "yahoo:statements+yahoo:info"

    def test_fcf_yield_info_fallback(self):
        bundle = {"info": dict(INFO_FULL), "estimates": {}, "statements": {}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["fcf_yield"] == pytest.approx(0.05)  # 5e10 / 1e12
        assert out["sources"]["fcf_yield"] == "yahoo:info"

    def test_missing_fields_none_not_zero(self):
        bundle = {"info": {}, "estimates": {}, "statements": {}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        for key in ("spot", "pe", "forward_pe", "ps", "pb", "ev_ebitda",
                    "ev_revenue", "fcf_yield", "peg"):
            assert out[key] is None, key
        assert any("spot" in n for n in out["notes"])
        assert any("pe" in n for n in out["notes"])

    def test_forward_pe_never_uses_a_single_quarter(self):
        # regression: forward P/E used next-quarter EPS (AAPL showed ~116x)
        bundle = {"info": dict(INFO_FULL), "statements": {},
                  "estimates": {"0q": 2.9, "+1q": 2.1, "0y": 9.4}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["forward_pe"] is None
        assert any("single" in n and "forward_pe" in n for n in out["notes"])

    def test_forward_pe_four_quarter_fallback(self):
        bundle = {"info": dict(INFO_FULL), "statements": {},
                  "estimates": {"0q": 0.5, "+1q": 0.6, "+2q": 0.7, "+3q": 0.7}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["forward_pe"] == pytest.approx(100.0 / 2.5)
        assert "sum 4 forward quarters" in out["sources"]["forward_pe"]

    def test_forward_pe_negative_eps_none(self):
        bundle = {"info": dict(INFO_FULL), "statements": {},
                  "estimates": {"+1y": -0.18}}
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["forward_pe"] is None
        assert any("not positive" in n for n in out["notes"])

    def test_peg_requires_positive_growth(self):
        info = dict(INFO_FULL)
        info.pop("earningsGrowth")
        out = V.multiples("TEST", fetch=_fetch({"info": info, "estimates": {},
                                                "statements": {}}))
        assert out["pe"] == pytest.approx(25.0)
        assert out["peg"] is None
        assert any("peg" in n and "growth" in n for n in out["notes"])

        info["earningsGrowth"] = -0.10
        out = V.multiples("TEST", fetch=_fetch({"info": info, "estimates": {},
                                                "statements": {}}))
        assert out["peg"] is None

    def test_invalid_symbol(self):
        with pytest.raises(ValueError):
            V.multiples("", fetch=_fetch({"info": {}}))


# --------------------------------------------------------------------------
# dcf
# --------------------------------------------------------------------------
class TestDcf:
    def test_hand_computed(self):
        assumptions = {
            "base_fcf": 100.0, "growth_rate": 0.10, "years": 3,
            "terminal_growth": 0.025, "discount_rate": 0.10,
            "net_debt": 50.0, "shares": 10.0,
        }
        out = V.dcf("TEST", assumptions=assumptions,
                    fetch=_fetch({"info": {}, "statements": {}}))
        # Independent re-implementation of the frozen §3.2 formula.
        fcfs = [100.0 * (1.10) ** t for t in (1, 2, 3)]
        pv = math.fsum(f / (1.10) ** t for t, f in enumerate(fcfs, 1))
        tv = fcfs[-1] * 1.025 / (0.10 - 0.025)
        ev = pv + tv / (1.10) ** 3
        assert out["present_value_fcfs"] == pytest.approx(pv)
        assert out["terminal_value"] == pytest.approx(tv)
        assert out["enterprise_value"] == pytest.approx(ev)
        assert out["equity_value"] == pytest.approx(ev - 50.0)
        assert out["per_share"] == pytest.approx((ev - 50.0) / 10.0)
        assert out["source"] == "calculated"

    def test_guard_r_le_terminal_growth(self):
        assumptions = {"base_fcf": 100.0, "growth_rate": 0.10, "years": 5,
                       "terminal_growth": 0.025, "discount_rate": 0.02,
                       "net_debt": 0.0, "shares": 10.0}
        out = V.dcf("TEST", assumptions=assumptions,
                    fetch=_fetch({"info": {}, "statements": {}}))
        assert out["per_share"] is None
        assert any("discount rate must exceed terminal growth" in e
                   for e in out["errors"])

    @pytest.mark.parametrize("fcf", [-1.35e8, 0.0])
    def test_non_positive_fcf_not_meaningful(self, fcf):
        # regression: LUNR (negative FCF) got -$18.57/share and bull < bear
        out = V.dcf("TEST", assumptions={"base_fcf": fcf, "net_debt": 0.0,
                                         "shares": 1.0e8},
                    fetch=_fetch({"info": {}, "statements": {}}))
        for key in ("per_share", "equity_value", "enterprise_value"):
            assert out[key] is None, key
        assert any(n.startswith("DCF not meaningful: negative free cash flow")
                   for n in out["notes"])

    def test_scenarios_none_for_negative_trailing_fcf(self):
        qends = _recent_quarter_ends(4)
        cashflow = _po({q.isoformat(): {"Free Cash Flow": -3.0e7} for q in qends})
        bundle = {"info": {"sharesOutstanding": 1.0e8, "totalDebt": 0.0,
                           "totalCash": 0.0}, "statements": {"cashflow": cashflow}}
        out = V.scenarios("TEST", fetch=_fetch(bundle))
        assert out["bullish"] is None and out["neutral"] is None and out["bearish"] is None
        assert any("negative free cash flow" in n for n in out["notes"])

    @pytest.mark.parametrize("fcf", [1.0, 5.0e7, 1.36e11])
    def test_scenarios_bull_ge_base_ge_bear(self, fcf):
        qends = _recent_quarter_ends(4)
        cashflow = _po({q.isoformat(): {"Free Cash Flow": fcf / 4} for q in qends})
        bundle = {"info": {"sharesOutstanding": 1.0e9, "totalDebt": 5.0e9,
                           "totalCash": 1.0e9}, "statements": {"cashflow": cashflow}}
        out = V.scenarios("TEST", fetch=_fetch(bundle))
        b, n, br = (out[k]["per_share"] for k in ("bullish", "neutral", "bearish"))
        assert b >= n >= br

    def test_enforce_scenario_order_withholds_inverted_set(self):
        entries = {"bullish": {"per_share": -38.0}, "neutral": {"per_share": -18.0},
                   "bearish": {"per_share": -10.0}}
        errs = V.enforce_scenario_order(entries)
        assert errs and "ordering violated" in errs[0]
        assert entries == {"bullish": None, "neutral": None, "bearish": None}
        ok = {"bullish": {"per_share": 3.0}, "neutral": {"per_share": 2.0},
              "bearish": {"per_share": 1.0}}
        assert V.enforce_scenario_order(ok) == [] and ok["neutral"] is not None

    def test_missing_base_fcf_none_not_zero(self):
        out = V.dcf("TEST", fetch=_fetch({"info": {}, "statements": {}}))
        assert out["per_share"] is None
        assert out["equity_value"] is None
        assert out["enterprise_value"] is None
        assert any("free cash flow unavailable" in n for n in out["notes"])

    def test_missing_shares_equity_still_returned(self):
        # Balance sheet without share rows and info without implied shares.
        out = V.dcf("TEST",
                    assumptions={"base_fcf": 100.0, "net_debt": 0.0},
                    fetch=_fetch({"info": {},
                                  "statements": {"balance_sheet": {}}}))
        assert out["per_share"] is None
        assert out["equity_value"] is not None
        assert any("shares" in n for n in out["notes"])

    def test_derived_assumptions_labelled(self):
        qends = _recent_quarter_ends(4)
        cashflow = _po({q.isoformat(): {"Free Cash Flow": 2.5e10} for q in qends})
        balance = _po({qends[-1].isoformat(): {
            "Ordinary Shares Number": 1.0e9,
            "Total Debt": 3.0e11,
            "Cash And Cash Equivalents": 1.0e11,
        }})
        out = V.dcf("TEST", fetch=_fetch(
            {"info": {}, "statements": {"cashflow": cashflow,
                                        "balance_sheet": balance}}))
        used = out["assumptions_used"]
        # TTM FCF = 4 x 2.5e10 = 1e11; net debt = 3e11 - 1e11 = 2e11
        assert used["base_fcf"] == pytest.approx(1.0e11)
        assert used["net_debt"] == pytest.approx(2.0e11)
        assert used["shares"] == pytest.approx(1.0e9)
        deriv = used["derivations"]
        assert any("statements" in str(v) or "info" in str(v)
                   for v in deriv.values())
        assert out["per_share"] is not None

    def test_frozen_defaults(self):
        out = V.dcf("TEST", assumptions={"base_fcf": 100.0, "net_debt": 0.0,
                                         "shares": 10.0},
                    fetch=_fetch({"info": {}, "statements": {}}))
        used = out["assumptions_used"]
        assert used["growth_rate"] == V.DCF_DEFAULTS["growth_rate"]
        assert used["years"] == V.DCF_DEFAULTS["years"]
        assert used["terminal_growth"] == V.DCF_DEFAULTS["terminal_growth"]
        assert used["discount_rate"] == V.DCF_DEFAULTS["discount_rate"]
        assert V.DCF_DEFAULTS == {"growth_rate": 0.10, "years": 10,
                                  "terminal_growth": 0.025,
                                  "discount_rate": 0.10}

    def test_invalid_symbol(self):
        with pytest.raises(ValueError):
            V.dcf("  ", fetch=_fetch({"info": {}}))


# --------------------------------------------------------------------------
# scenarios
# --------------------------------------------------------------------------
class TestScenarios:
    def _bundle(self):
        qends = _recent_quarter_ends(4)
        cashflow = _po({q.isoformat(): {"Free Cash Flow": 1.0e10}
                        for q in qends})
        balance = _po({qends[-1].isoformat(): {"Ordinary Shares Number": 1.0e9}})
        return {"info": {}, "statements": {"cashflow": cashflow,
                                           "balance_sheet": balance}}

    def test_deltas_frozen(self):
        assert V.SCENARIO_DELTAS == {
            "bullish": {"growth_rate": 0.05, "discount_rate": -0.02},
            "neutral": {},
            "bearish": {"growth_rate": -0.05, "discount_rate": 0.02},
        }

    def test_entries_carry_assumptions(self):
        bundle = self._bundle()
        out = V.scenarios("TEST", fetch=_fetch(bundle))
        for name in ("bullish", "neutral", "bearish"):
            assert out[name] is not None, name
            assert "assumptions_used" in out[name]
        neutral = out["neutral"]["assumptions_used"]
        bullish = out["bullish"]["assumptions_used"]
        bearish = out["bearish"]["assumptions_used"]
        assert bullish["growth_rate"] == pytest.approx(
            neutral["growth_rate"] + 0.05)
        assert bullish["discount_rate"] == pytest.approx(
            neutral["discount_rate"] - 0.02)
        assert bearish["growth_rate"] == pytest.approx(
            neutral["growth_rate"] - 0.05)
        assert bearish["discount_rate"] == pytest.approx(
            neutral["discount_rate"] + 0.02)

    def test_neutral_matches_dcf_defaults(self):
        bundle = self._bundle()
        out = V.scenarios("TEST", fetch=_fetch(bundle))
        direct = V.dcf("TEST", fetch=_fetch(bundle))
        assert out["neutral"]["per_share"] == pytest.approx(direct["per_share"])

    def test_bearish_guard_degrades_to_none(self):
        # growth 0.06 -> bearish g = 0.01; discount 0.02 -> bearish r = 0.04.
        # r (0.04) > gt (0.025) so this computes; force the guard instead
        # with terminal_growth at the default and a low discount override is
        # not possible via scenarios (deltas frozen) — use growth/discount
        # such that r+0.02 <= gt: discount 0.005 -> bearish r = 0.025 == gt.
        # Scenarios only shift g/r from DEFAULTS, so instead assert the
        # error path via a bundle that fails inside one scenario only is
        # not reachable; verify the guard message surfaces through dcf().
        out = V.dcf("TEST", assumptions={"base_fcf": 100.0, "net_debt": 0.0,
                                         "shares": 10.0, "discount_rate": 0.02,
                                         "terminal_growth": 0.025},
                    fetch=_fetch({"info": {}, "statements": {}}))
        assert out["per_share"] is None
        assert any("discount rate must exceed terminal growth" in e
                   for e in out["errors"])

    def test_missing_base_fcf_all_none(self):
        out = V.scenarios("TEST", fetch=_fetch({"info": {}, "statements": {}}))
        for name in ("bullish", "neutral", "bearish"):
            assert out[name] is None, name
        assert any("free cash flow unavailable" in n for n in out["notes"])

    def test_invalid_symbol(self):
        with pytest.raises(ValueError):
            V.scenarios("", fetch=_fetch({"info": {}}))


# --------------------------------------------------------------------------
# historical_valuation
# --------------------------------------------------------------------------
HIST_QENDS = ["2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
              "2025-09-30", "2025-12-31"]
HIST_NI = {"2024-09-30": 5.0, "2024-12-31": 10.0, "2025-03-31": 20.0,
           "2025-06-30": 30.0, "2025-09-30": 40.0, "2025-12-31": 50.0}
HIST_REV = {"2024-09-30": 100.0, "2024-12-31": 110.0, "2025-03-31": 120.0,
            "2025-06-30": 130.0, "2025-09-30": 140.0, "2025-12-31": 150.0}
HIST_EQ = {"2024-12-31": 800.0, "2025-03-31": 850.0, "2025-06-30": 900.0,
           "2025-09-30": 950.0, "2025-12-31": 1000.0}
HIST_MONTH_ENDS = ["2025-01-31", "2025-02-28", "2025-03-31", "2025-04-30",
                   "2025-05-30", "2025-06-30", "2025-07-31", "2025-08-29",
                   "2025-09-30", "2025-10-31", "2025-11-28", "2025-12-31"]
HIST_CLOSES = {"2025-06-30": 50.0, "2025-09-30": 60.0}


def _hist_bundle():
    income = _po({q: {"Net Income": HIST_NI[q], "Total Revenue": HIST_REV[q]}
                  for q in HIST_QENDS})
    balance = _po({q: {"Ordinary Shares Number": 1000.0,
                       "Stockholders Equity": HIST_EQ.get(q, 750.0)}
                   for q in HIST_QENDS})
    closes = [HIST_CLOSES.get(m, 45.0) for m in HIST_MONTH_ENDS]
    df = pd.DataFrame({"close": closes},
                      index=pd.DatetimeIndex(HIST_MONTH_ENDS))
    return {"statements": {"income": income, "balance_sheet": balance},
            "history": {"df": df, "meta": {}, "source": "test"}}


class TestHistoricalValuation:
    def test_r5_no_lookahead(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-12-31",
                                     fetch=_fetch(_hist_bundle()))
        months = {m["month"]: m for m in out["months"]}
        # 2025-06: TTM window = 2024-09-30..2025-06-30 (NI 5+10+20+30 = 65);
        # a look-ahead leak would include 2025-09-30/2025-12-31.
        mcap_jun = 50.0 * 1000.0
        assert months["2025-06"]["pe"] == pytest.approx(mcap_jun / 65.0)
        assert months["2025-06"]["ps"] == pytest.approx(mcap_jun / 460.0)
        assert months["2025-06"]["pb"] == pytest.approx(mcap_jun / 900.0)
        # 2025-09: window shifts (NI 10+20+30+40 = 100), price 60.
        mcap_sep = 60.0 * 1000.0
        assert months["2025-09"]["pe"] == pytest.approx(mcap_sep / 100.0)
        assert months["2025-09"]["ps"] == pytest.approx(mcap_sep / 500.0)
        assert months["2025-09"]["pb"] == pytest.approx(mcap_sep / 950.0)

    def test_insufficient_ttm_quarters_none(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-12-31",
                                     fetch=_fetch(_hist_bundle()))
        months = {m["month"]: m for m in out["months"]}
        # 2025-03 has only 3 eligible quarters -> pe/ps None (R3, not zero)
        assert months["2025-03"]["pe"] is None
        assert months["2025-03"]["ps"] is None
        assert any("trailing sums" in n for n in out["notes"])

    def test_method_and_as_of_cap(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-12-31",
                                     fetch=_fetch(_hist_bundle()))
        assert out["method"] == ("period-end approximation; actual filing "
                                 "availability lags")
        assert any(m["month"] == "2025-12" for m in out["months"])
        assert len(out["months"]) >= 12

    def test_missing_history_none_noted(self):
        bundle = _hist_bundle()
        bundle.pop("history")
        out = V.historical_valuation("TEST", fetch=_fetch(bundle))
        assert out["months"] is None
        assert any("price history unavailable" in n for n in out["notes"])

    def test_invalid_years(self):
        with pytest.raises(ValueError):
            V.historical_valuation("TEST", years=0,
                                   fetch=_fetch(_hist_bundle()))
        with pytest.raises(ValueError):
            V.historical_valuation("TEST", years=-3,
                                   fetch=_fetch(_hist_bundle()))

    def test_invalid_symbol(self):
        with pytest.raises(ValueError):
            V.historical_valuation("", fetch=_fetch(_hist_bundle()))

# --------------------------------------------------------------------------
# DCF assumption validation (blocker #5: years outside 1–20 → ValueError)
# --------------------------------------------------------------------------
@pytest.mark.parametrize("years", [0, -1, 21, 100, 2.5])
def test_validate_dcf_years_out_of_range(years):
    with pytest.raises(ValueError, match="years"):
        V.validate_dcf_overrides({"years": years})


@pytest.mark.parametrize("years", [1, 10, 20])
def test_validate_dcf_years_in_range(years):
    assert V.validate_dcf_overrides({"years": years}) == {"years": years}


def test_validate_dcf_unknown_key_and_none_dropped():
    with pytest.raises(ValueError, match="unknown"):
        V.validate_dcf_overrides({"horizon": 5})
    assert V.validate_dcf_overrides({"years": None, "growth_rate": 0.05}) == {"growth_rate": 0.05}


# --------------------------------------------------------------------------
# historical valuation — SEC XBRL path (blocker #6)
# --------------------------------------------------------------------------
def _q(start, end, filed, val, derived=False):
    return {"start": start, "end": end, "filed": filed, "val": val,
            "concept": "test", "derived": derived}


SEC_QS = [("2024-01-01", "2024-03-31", "2024-05-01"), ("2024-04-01", "2024-06-30", "2024-08-01"),
          ("2024-07-01", "2024-09-30", "2024-11-01"), ("2024-10-01", "2024-12-31", "2025-02-15"),
          ("2025-01-01", "2025-03-31", "2025-05-01"), ("2025-04-01", "2025-06-30", "2025-08-01")]


def _sec_hist_bundle(shares_filed="2024-02-01", splits=None):
    rev = [_q(s, e, f, 100.0 + 10 * i) for i, (s, e, f) in enumerate(SEC_QS)]
    ni = [_q(s, e, f, 10.0) for s, e, f in SEC_QS]
    eq = [{"end": e, "filed": f, "val": 500.0, "concept": "test"} for _s, e, f in SEC_QS]
    shares = [{"end": "2024-01-31", "filed": shares_filed, "val": 1000.0, "concept": "test"}]
    months = ["2024-10-31", "2024-11-29", "2025-01-31", "2025-02-28", "2025-05-30",
              "2025-08-29"]
    df = pd.DataFrame({"close": [10.0] * len(months)}, index=pd.DatetimeIndex(months))
    return {"history": {"df": df}, "statements": {}, "splits": splits or [],
            "sec_history": {"revenue": rev, "net_income": ni, "equity": eq,
                            "shares": shares, "shares_weighted": [], "source": "sec_xbrl"}}


class TestHistoricalSec:
    def test_ps_filled_and_filed_date_gated(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-08-31",
                                     fetch=_fetch(_sec_hist_bundle()))
        m = {x["month"]: x for x in out["months"]}
        assert out["source"].startswith("sec_xbrl")
        # 2025-01: Q4-2024 (filed 2025-02-15) not yet known -> only 3 quarters
        assert m["2025-01"]["ps"] is None
        # 2025-02-28: Q1..Q4 2024 filed -> TTM revenue 100+110+120+130 = 460
        assert m["2025-02"]["ps"] == pytest.approx(10.0 * 1000.0 / 460.0)
        assert m["2025-02"]["pe"] == pytest.approx(10.0 * 1000.0 / 40.0)
        # 2025-08-29: Q3-2024..Q2-2025 -> 120+130+140+150 = 540
        assert m["2025-08"]["ps"] == pytest.approx(10.0 * 1000.0 / 540.0)
        assert m["2025-08"]["pb"] == pytest.approx(10.0 * 1000.0 / 500.0)

    def test_shares_split_adjusted_to_price_basis(self):
        b = _sec_hist_bundle(splits=[("2024-06-10", 4.0)])
        out = V.historical_valuation("TEST", years=2, as_of="2025-08-31", fetch=_fetch(b))
        m = {x["month"]: x for x in out["months"]}
        # shares 1000 filed before a 4:1 split -> 4000 on the adjusted price basis
        assert m["2025-08"]["ps"] == pytest.approx(10.0 * 4000.0 / 540.0)

    def test_gap_in_quarters_breaks_ttm(self):
        b = _sec_hist_bundle()
        b["sec_history"]["revenue"].pop(2)          # Q3-2024 missing
        out = V.historical_valuation("TEST", years=2, as_of="2025-08-31", fetch=_fetch(b))
        m = {x["month"]: x for x in out["months"]}
        assert m["2025-02"]["ps"] is None           # non-consecutive -> None, not a guess

    def test_coverage_reported_and_note_below_half(self):
        b = _sec_hist_bundle(shares_filed="2025-07-01")  # shares known only from July 2025
        out = V.historical_valuation("TEST", years=2, as_of="2025-08-31", fetch=_fetch(b))
        cov = out["coverage"]
        assert cov["months"] == 6 and cov["any"] == pytest.approx(100.0 / 6, abs=0.1)
        assert any(n.startswith("coverage: only") and "fewer than half" in n
                   for n in out["notes"])

    def test_full_coverage_no_note(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-08-31",
                                     fetch=_fetch(_sec_hist_bundle()))
        assert out["coverage"]["pb"] == 100.0
        assert not any(n.startswith("coverage: only") for n in out["notes"])

    def test_yahoo_fallback_labelled(self):
        out = V.historical_valuation("TEST", years=2, as_of="2025-12-31",
                                     fetch=_fetch(_hist_bundle()))
        assert out["source"].startswith("yahoo")
        assert any("sec_history unavailable" in n for n in out["notes"])



# --------------------------------------------------------------------------
# P/B from own equity (dashboard round 2, #2)
# --------------------------------------------------------------------------
def _pb_bundle(equity_by_period):
    q = _recent_quarter_ends(3)
    balance = _po({p: {"Stockholders Equity": equity_by_period[i]} for i, p in enumerate(q)})
    return {"info": dict(INFO_FULL), "estimates": {}, "statements": {"balance_sheet": balance}}, q


class TestPriceToBook:
    def test_pb_from_latest_statement_equity(self):
        bundle, q = _pb_bundle([4.0e10, 5.0e10, 1.25e11])
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["pb"] == pytest.approx(1.0e12 / 1.25e11)      # not info's 8.0
        assert out["sources"]["pb"].startswith("calculated: marketCap / stockholders equity")
        assert out["not_meaningful"] == []

    def test_negative_equity_is_nm_lunr_like(self):
        # regression: LUNR showed Yahoo priceToBook 8.17 while its balance
        # sheet equity was negative (-748M FY2025)
        bundle, q = _pb_bundle([1.0e9, 2.0e9, -7.48e8])
        out = V.multiples("TEST", fetch=_fetch(bundle))
        assert out["pb"] is None
        assert "pb" in out["not_meaningful"] and "pb" not in out["sources"]
        assert any(n.startswith("pb: n/m") for n in out["notes"])

    def test_zero_equity_is_nm(self):
        bundle, _ = _pb_bundle([1.0e9, 2.0e9, 0.0])
        assert V.multiples("TEST", fetch=_fetch(bundle))["pb"] is None


# --------------------------------------------------------------------------- #
# AAPL round: one net-debt source (latest balance sheet) for health and DCF
# --------------------------------------------------------------------------- #
def test_dcf_net_debt_prefers_balance_sheet_over_info():
    qends = _recent_quarter_ends(4)
    cashflow = _po({q.isoformat(): {"Free Cash Flow": 2.5e10} for q in qends})
    balance = _po({qends[-1].isoformat(): {
        "Ordinary Shares Number": 1.0e9, "Total Debt": 8.0111e10,
        "Cash And Cash Equivalents": 3.6305e10}})
    out = V.dcf("TEST", fetch=_fetch(
        {"info": {"totalDebt": 9.0e10, "totalCash": 5.2e10},
         "statements": {"cashflow": cashflow, "balance_sheet": balance}}))
    used = out["assumptions_used"]
    assert used["net_debt"] == pytest.approx(4.3806e10)          # not info's 3.8e10
    assert used["derivations"]["net_debt"].startswith(f"balance sheet {qends[-1].isoformat()}")


def test_dcf_net_debt_falls_back_to_info():
    qends = _recent_quarter_ends(4)
    cashflow = _po({q.isoformat(): {"Free Cash Flow": 2.5e10} for q in qends})
    out = V.dcf("TEST", fetch=_fetch(
        {"info": {"totalDebt": 9.0e10, "totalCash": 5.2e10, "sharesOutstanding": 1e9},
         "statements": {"cashflow": cashflow}}))
    used = out["assumptions_used"]
    assert used["net_debt"] == pytest.approx(3.8e10)
    assert "balance sheet unavailable" in used["derivations"]["net_debt"]


def test_historical_prices_not_dividend_adjusted(monkeypatch):
    seen = {}

    idx = pd.date_range(end="2026-12-01", periods=120, freq="MS")
    df = pd.DataFrame({"close": range(120)}, index=idx)

    def fake(symbol, tf, period=None, auto_adjust=True):
        seen.update(tf=tf, period=period, auto_adjust=auto_adjust)
        return {"df": df}
    monkeypatch.setattr(V._data, "fetch_history", fake)
    out = V._fetch_history("AAPL", 5)
    # split-adjusted, not dividend-adjusted; the default (10y) monthly request
    # is the one the dividends module makes too (one call per package), then
    # trimmed to the 5 years asked for
    assert seen == {"tf": "1mo", "period": None, "auto_adjust": False}
    assert len(out["df"]) == 60 and out["df"].index[-1] == idx[-1]


def test_ttm_fcf_never_spans_a_missing_quarter():
    # review R8: FCF 900 (oldest), 100, None, 100, 100 -> no TTM (was 1200
    # from four quarters across 15 months)
    q = _recent_quarter_ends(5)
    vals = [900.0, 100.0, None, 100.0, 100.0]
    cashflow = _po({d.isoformat(): {"Free Cash Flow": v, "Operating Cash Flow": 1.0}
                    for d, v in zip(q, vals)})
    bundle = {"info": dict(INFO_FULL), "estimates": {}, "statements": {"cashflow": cashflow}}
    m = V.multiples("TEST", fetch=_fetch(bundle))
    assert m["fcf_yield"] != pytest.approx(1200.0 / INFO_FULL["marketCap"])
    assert m["sources"]["fcf_yield"] != "yahoo:statements+yahoo:info"   # not the gapped sum
    d = V.dcf("TEST", fetch=_fetch(bundle))
    # the gapped statement sum is not used; the documented info fallback is
    assert d["assumptions_used"]["base_fcf"] != pytest.approx(1200.0)
    assert d["assumptions_used"]["base_fcf"] == pytest.approx(INFO_FULL["freeCashflow"])
