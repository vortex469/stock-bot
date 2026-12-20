"""Contract §3.4 tests for stocklens.earnings_div (F4, v0.5.0).

Offline only: every public function is exercised through the injected
``fetch`` seam, so no test touches the network and all numerics are
deterministic (contract §1). Fixtures mirror real provider shapes:
``Ticker.earnings_dates``/``recommendations`` DataFrames, ``Ticker.dividends``
Series, period-outer statement dicts (as ``data.get_financials`` returns).

R5 (look-ahead): surprise rows are asserted to contain only dates ≤ today.
Units (contract §3.5): yoy/cagr are percent; payout/coverage native ratios;
total_return_proxy a fraction.
"""
import json
from datetime import date, timedelta

import pandas as pd
import pytest

from stocklens import earnings_div as E
from stocklens import fundamentals as F

TODAY = date.today()

A_PERIODS = ["2026-09-30", "2025-09-30", "2024-09-30"]
Q_PERIODS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31",
             "2025-09-30"]


def _ts(s):
    return pd.Timestamp(s)


def _frames(periods, eps0=6.0, eps_step=0.5, with_eps=True):
    """Period-outer income/balance/cashflow frames (F1 fixture convention)."""
    inc, bal, cflow = {}, {}, {}
    for i, p in enumerate(periods):
        rev = 1000.0 - 100.0 * i
        row = {
            "Operating Revenue": rev,
            "Gross Profit": rev * 0.46,
            "Operating Income": rev * 0.30,
            "Net Income": rev * 0.25,
        }
        if with_eps:
            row["Diluted EPS"] = eps0 - eps_step * i
        inc[_ts(p)] = row
        bal[_ts(p)] = {"Cash And Cash Equivalents": 500.0,
                       "Total Debt": 200.0,
                       "Stockholders Equity": 120.0,
                       "Current Assets": 300.0,
                       "Current Liabilities": 150.0}
        cflow[_ts(p)] = {"Operating Cash Flow": rev * 0.35,
                         "Free Cash Flow": rev * 0.30,
                         "Capital Expenditure": -rev * 0.05}
    return {"income": inc, "balance_sheet": bal, "cashflow": cflow}


def _earnings_dates_df():
    past = [TODAY - timedelta(days=180), TODAY - timedelta(days=90)]
    future = [TODAY + timedelta(days=30), TODAY + timedelta(days=120)]
    idx, rows = [], []
    for d in past:
        idx.append(_ts(d.isoformat()))
        rows.append({"EPS Estimate": 1.0, "Reported EPS": 1.2,
                     "Surprise(%)": 20.0})
    for d in future:
        idx.append(_ts(d.isoformat()))
        rows.append({"EPS Estimate": 1.5, "Reported EPS": None,
                     "Surprise(%)": None})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx),
                        columns=["EPS Estimate", "Reported EPS",
                                 "Surprise(%)"])


def _recs_df():
    return pd.DataFrame(
        [{"strongBuy": 10, "buy": 15, "hold": 5, "sell": 2, "strongSell": 1,
          "period": "-1m"},
         {"strongBuy": 12, "buy": 14, "hold": 4, "sell": 2, "strongSell": 1,
          "period": "0m"}],
        columns=["strongBuy", "buy", "hold", "sell", "strongSell", "period"])


def _div_series():
    return pd.Series({
        _ts("2025-12-15"): 0.25,
        _ts("2026-03-16"): 0.26,
        _ts("2026-06-15"): 0.25,
        _ts("2026-09-15"): 0.26,
        _ts("2026-12-15"): 0.26,
    })


def _closes():
    return {"2025-12-01": 100.0, "2026-03-01": 105.0, "2026-06-01": 102.0,
            "2026-09-01": 108.0, "2026-12-01": 110.0}


@pytest.fixture
def eq_bundle():
    return {
        "info": {"quoteType": "EQUITY", "longName": "Test Corp"},
        "earnings_dates": _earnings_dates_df(),
        "calendar": {
            "Earnings Date": [(TODAY + timedelta(days=30)).isoformat()],
            "Earnings Average": 1.5, "Revenue Average": 9500.0,
            "Revenue Low": 9000.0, "Revenue High": 10000.0,
        },
        "recommendations": _recs_df(),
        "price_targets": {"current": 250.0, "high": 300.0, "low": 200.0,
                          "mean": 255.0, "median": 252.0},
        "dividends": _div_series(),
        "monthly_closes": _closes(),
        "statements_annual": _frames(A_PERIODS),
        "statements_quarterly": _frames(Q_PERIODS),
    }


@pytest.fixture
def etf_bundle():
    return {
        "info": {"quoteType": "ETF", "fundFamily": "Test Funds",
                 "category": "Large Value", "totalAssets": 1.0e10},
        "funds_data": {
            "fund_overview": {"categoryName": "Large Value",
                              "family": "Test Funds"},
            "top_holdings": pd.DataFrame(
                {"Name": ["AAPL", "MSFT"],
                 "Holding Percent": [0.06, 0.055]}),
            "sector_weightings": {"technology": 0.30, "healthcare": 0.20},
        },
        "dividends": _div_series(),
        "monthly_closes": _closes(),
    }


def _fetch(bundle):
    return lambda symbol: bundle


# --------------------------------------------------------------------------
# earnings_intelligence
# --------------------------------------------------------------------------

class TestEarningsIntelligence:
    def test_payload_keys(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert set(out) == {"symbol", "next_earnings_date", "surprises",
                            "estimates", "ratings", "price_targets",
                            "growth_trends", "growth_not_meaningful",
                            "errors", "notes"}
        assert out["symbol"] == "TEST"
        assert out["errors"] == []

    def test_etf_blocks_none_with_note(self, etf_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(etf_bundle))
        assert out["next_earnings_date"] is None
        assert out["surprises"] == []
        assert out["estimates"] is None
        assert out["ratings"] is None
        assert out["price_targets"] is None
        assert out["growth_trends"] is None
        assert any("etf" in n.lower() for n in out["notes"])

    def test_surprises_past_rows_only(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        periods = [s["period"] for s in out["surprises"]]
        assert len(periods) == 2
        assert all(pd.Timestamp(p).date() <= TODAY for p in periods)
        assert periods == sorted(periods)
        s0 = out["surprises"][0]
        assert s0["eps_estimate"] == pytest.approx(1.0)
        assert s0["eps_actual"] == pytest.approx(1.2)
        assert s0["surprise_pct"] == pytest.approx(20.0)
        assert s0["methodology"] == "yahoo:earnings_dates"

    def test_next_earnings_date_earliest_future_row(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["next_earnings_date"] == (
            TODAY + timedelta(days=30)).isoformat()

    def test_next_earnings_date_calendar_fallback(self, eq_bundle):
        eq_bundle["earnings_dates"] = None
        cal_date = (TODAY + timedelta(days=45)).isoformat()
        eq_bundle["calendar"] = {"Earnings Date": [cal_date]}
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["next_earnings_date"] == cal_date

    def test_stale_calendar_date_is_none_with_note(self, eq_bundle):
        eq_bundle["earnings_dates"] = None
        eq_bundle["calendar"] = {
            "Earnings Date": [(TODAY - timedelta(days=10)).isoformat()]}
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["next_earnings_date"] is None
        assert any("past" in n for n in out["notes"])

    def test_estimates_from_earnings_dates_and_calendar(self, eq_bundle):
        est = E.earnings_intelligence("TEST",
                                      fetch=_fetch(eq_bundle))["estimates"]
        assert est["next_eps_estimate"] == pytest.approx(1.5)
        assert est["source"] == "yahoo:earnings_dates"
        assert est["next_revenue_estimate"] == pytest.approx(9500.0)
        assert est["revenue_estimate_range"] == [9000.0, 10000.0]

    def test_estimates_calendar_source_without_future_rows(self, eq_bundle):
        eq_bundle["earnings_dates"] = None
        est = E.earnings_intelligence("TEST",
                                      fetch=_fetch(eq_bundle))["estimates"]
        assert est["next_eps_estimate"] == pytest.approx(1.5)
        assert est["source"] == "yahoo:calendar"

    def test_estimates_all_missing(self, eq_bundle):
        eq_bundle["earnings_dates"] = None
        eq_bundle["calendar"] = {}
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        est = out["estimates"]
        assert est["next_eps_estimate"] is None
        assert est["next_revenue_estimate"] is None
        assert est["revenue_estimate_range"] is None
        assert est["source"] is None
        assert any("estimates" in n for n in out["notes"])

    def test_ratings_prefers_current_period(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        r = out["ratings"]
        assert r["period"] == "0m"
        assert r["strong_buy"] == 12
        assert r["buy"] == 14
        assert r["hold"] == 4
        assert r["sell"] == 2
        assert r["strong_sell"] == 1

    def test_ratings_missing_note(self, eq_bundle):
        eq_bundle["recommendations"] = None
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["ratings"] is None
        assert any("ratings" in n for n in out["notes"])

    def test_price_targets_passthrough(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        pt = out["price_targets"]
        assert pt["current"] == pytest.approx(250.0)
        assert pt["high"] == pytest.approx(300.0)
        assert pt["low"] == pytest.approx(200.0)
        assert pt["mean"] == pytest.approx(255.0)
        assert pt["median"] == pytest.approx(252.0)

    def test_price_targets_missing_note(self, eq_bundle):
        eq_bundle["price_targets"] = None
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["price_targets"] is None
        assert any("price_targets" in n for n in out["notes"])

    def test_growth_trends_revenue_and_eps(self, eq_bundle):
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        gt = out["growth_trends"]
        # A_PERIODS rev: 1000 (2026), 900 (2025), 800 (2024); F1 rounds to 4dp
        assert gt["revenue_yoy"]["2025-09-30"] == pytest.approx(12.5, abs=1e-4)
        assert gt["revenue_yoy"]["2026-09-30"] == pytest.approx(11.1111, abs=1e-4)
        # EPS: 6.0 (2026), 5.5 (2025), 5.0 (2024)
        assert gt["eps_yoy"]["2025-09-30"] == pytest.approx(10.0, abs=1e-4)
        assert gt["eps_yoy"]["2026-09-30"] == pytest.approx(9.0909, abs=1e-4)

    def test_growth_eps_row_fallback_noted(self, eq_bundle):
        for frame in (eq_bundle["statements_annual"]["income"].values(),):
            for cells in frame:
                cells["Basic EPS"] = cells.pop("Diluted EPS", None)
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        gt = out["growth_trends"]
        assert gt["eps_yoy"].get("2025-09-30") == pytest.approx(10.0)
        assert any("Basic EPS" in n for n in out["notes"])

    def test_growth_eps_missing_degrades_honestly(self):
        bundle = {"info": {"quoteType": "EQUITY"},
                  "statements_annual": _frames(A_PERIODS, with_eps=False),
                  "statements_quarterly": _frames(Q_PERIODS, with_eps=False)}
        out = E.earnings_intelligence("TEST", fetch=_fetch(bundle))
        assert out["growth_trends"]["eps_yoy"] == {}
        assert any("EPS" in n for n in out["notes"])

    def test_growth_without_statements_degrades(self, eq_bundle):
        del eq_bundle["statements_annual"]
        del eq_bundle["statements_quarterly"]
        out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["growth_trends"]["revenue_yoy"] == {}
        assert out["growth_trends"]["eps_yoy"] == {}
        assert out["errors"] == []  # degradation is noted, not fatal

    def test_fetch_exception_recorded(self):
        def boom(symbol):
            raise RuntimeError("provider down")

        out = E.earnings_intelligence("TEST", fetch=boom)
        assert any("provider down" in e for e in out["errors"])

    def test_bad_symbol_raises(self):
        with pytest.raises(ValueError):
            E.earnings_intelligence("!!!", fetch=_fetch({}))

    def test_deterministic_and_json_serializable(self, eq_bundle):
        a = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        b = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert json.loads(json.dumps(a)) == json.loads(json.dumps(b))


# --------------------------------------------------------------------------
# dividend_intelligence
# --------------------------------------------------------------------------

class TestDividendIntelligence:
    def test_payload_keys_and_pay_note(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert set(out) == {
            "symbol", "distributions", "pay_date_source_note",
            "annual_totals", "yoy_growth", "cagr", "frequency",
            "variable_distributions", "payout_ratio", "coverage",
            "composition", "upcoming", "etf_extras", "errors", "notes",
            "partial_years", "trailing_yield", "trailing_yield_basis",
            "forward_yield", "forward_yield_source"}
        assert out["pay_date_source_note"] == \
            "payment dates not available from provider"
        assert out["etf_extras"] is None

    def test_distributions_window_and_omission_note(self, eq_bundle):
        ser = _div_series()
        ser[pd.Timestamp("2019-12-16")] = 0.20  # outside the 5y window
        eq_bundle["dividends"] = ser
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert len(out["distributions"]) == 5
        assert any("omitted" in n for n in out["notes"])
        assert all(d["ex_date"] >= (TODAY - timedelta(days=365.25 * 5)
                                    ).isoformat()
                   for d in out["distributions"])

    def test_annual_totals_and_yoy_percent(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        # 2025: 0.25; 2026: 0.26+0.25+0.26+0.26 = 1.03
        assert out["annual_totals"][2025] == pytest.approx(0.25)
        assert out["annual_totals"][2026] == pytest.approx(1.03)
        # 2025 holds one payment (cut by the window) and 2026 is still
        # running: neither is a full year, so no YoY (was +312%).
        assert out["yoy_growth"] == {}
        assert out["cagr"] is None

    def test_yoy_and_cagr_use_full_years_only(self, eq_bundle, monkeypatch):
        monkeypatch.setattr(E, "_today_utc", lambda: date(2026, 12, 19))
        eq_bundle["dividends"] = pd.Series({
            _ts("2021-12-08"): 0.20,                      # outside 5y window
            _ts("2022-03-15"): 0.20, _ts("2022-09-15"): 0.20,
            _ts("2023-03-15"): 0.22, _ts("2023-09-15"): 0.22,
            _ts("2024-03-15"): 0.25, _ts("2024-09-15"): 0.25,
            _ts("2025-03-15"): 0.26, _ts("2025-09-15"): 0.26,
            _ts("2026-03-15"): 0.30, _ts("2026-09-15"): 0.30,   # 2026 partial
        })
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["partial_years"] == [2026]
        assert set(out["yoy_growth"]) == {"2023", "2024", "2025"}
        assert out["yoy_growth"]["2023"] == pytest.approx(10.0)
        assert out["cagr"] == pytest.approx(((0.52 / 0.40) ** (1 / 3) - 1) * 100, abs=1e-3)
        assert any(n.startswith("yoy_growth/cagr: 2026 not a full calendar year") for n in out["notes"])

    def test_trailing_yield_last_year_of_payments(self, eq_bundle, monkeypatch):
        monkeypatch.setattr(E, "_today_utc", lambda: date(2026, 12, 19))
        eq_bundle["info"] = dict(eq_bundle["info"], regularMarketPrice=40.0, dividendRate=1.2)
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        # quarterly: last 4 = 0.26+0.25+0.26+0.26 = 1.03 -> 2.575 %
        assert out["frequency"] == "quarterly"
        assert out["trailing_yield"] == pytest.approx(2.575)
        b = out["trailing_yield_basis"]
        assert (b["payments"], b["from"], b["to"]) == (4, "2026-03-16", "2026-12-15")
        assert out["forward_yield"] == pytest.approx(3.0)

    def test_trailing_yield_none_when_overdue(self, eq_bundle, monkeypatch):
        monkeypatch.setattr(E, "_today_utc", lambda: date(2027, 9, 1))
        eq_bundle["info"] = dict(eq_bundle["info"], regularMarketPrice=40.0)
        out = E.dividend_intelligence("TEST", years=5, fetch=_fetch(eq_bundle))
        assert out["trailing_yield"] is None
        assert any("overdue" in n for n in out["notes"])
        assert out["forward_yield"] is None

    def test_cagr_single_year_note(self, eq_bundle):
        eq_bundle["dividends"] = pd.Series({_ts("2026-06-15"): 0.25})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["cagr"] is None
        assert any("cagr" in n for n in out["notes"])

    def test_frequency_quarterly(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["frequency"] == "quarterly"

    def test_frequency_weekly(self, eq_bundle):
        base = TODAY - timedelta(days=28)
        eq_bundle["dividends"] = pd.Series(
            {_ts((base + timedelta(days=7 * i)).isoformat()): 0.03
             for i in range(5)})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["frequency"] == "weekly"

    def test_frequency_irregular(self, eq_bundle):
        eq_bundle["dividends"] = pd.Series(
            {_ts("2024-01-10"): 0.25, _ts("2025-06-20"): 0.25,
             _ts("2026-09-02"): 0.25})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["frequency"] == "irregular"

    def test_variable_distributions_true(self, eq_bundle):
        amounts = [0.027, 0.060, 0.030, 0.055, 0.028, 0.061, 0.031, 0.058]
        base = TODAY - timedelta(days=7 * len(amounts))
        eq_bundle["dividends"] = pd.Series(
            {_ts((base + timedelta(days=7 * i)).isoformat()): a
             for i, a in enumerate(amounts)})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["variable_distributions"] is True
        assert any("CV" in n for n in out["notes"])

    def test_variable_distributions_false_when_stable(self, eq_bundle):
        amounts = [0.250, 0.252, 0.249, 0.251, 0.250]
        base = TODAY - timedelta(days=91 * len(amounts))
        eq_bundle["dividends"] = pd.Series(
            {_ts((base + timedelta(days=91 * i)).isoformat()): a
             for i, a in enumerate(amounts)})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["variable_distributions"] is False

    def test_variable_flag_none_with_fewer_than_two(self, eq_bundle):
        eq_bundle["dividends"] = pd.Series({_ts("2026-06-15"): 0.25})
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["variable_distributions"] is None      # undetermined, not "stable" (review R5)
        assert any("variable_distributions" in n for n in out["notes"])

    def test_payout_ratio_native(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        # review R4: DPS over the EPS fiscal year (ex-dates 2025-10-01..
        # 2026-09-30 = 1.02), not the running calendar year / FY EPS 6.0
        assert out["payout_ratio"] == pytest.approx(1.02 / 6.0, abs=1e-4)
        assert any("fiscal year ending 2026-09-30" in n for n in out["notes"])

    def test_payout_ratio_trailing_eps_fallback(self, eq_bundle):
        # Yahoo reality (amendment A4): income statements often carry no EPS
        # row; info.trailingEps is the documented fallback denominator.
        for cells in eq_bundle["statements_annual"]["income"].values():
            cells.pop("Diluted EPS", None)
        eq_bundle["info"]["trailingEps"] = 7.5
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        # trailing EPS -> trailing-12-month dividends (same window)
        ttm = sum(v for d, v in _div_series().items()
                  if TODAY - timedelta(days=365) < d.date() <= TODAY)
        assert out["payout_ratio"] == pytest.approx(ttm / 7.5, abs=1e-4)
        assert any("trailingEps" in n for n in out["notes"])

    def test_payout_ratio_none_noted_without_eps(self):
        bundle = {"info": {"quoteType": "EQUITY"}, "dividends": _div_series(),
                  "statements_annual": _frames(A_PERIODS, with_eps=False),
                  "statements_quarterly": _frames(Q_PERIODS, with_eps=False)}
        out = E.dividend_intelligence("TEST", fetch=_fetch(bundle))
        assert out["payout_ratio"] is None
        assert any("payout_ratio" in n for n in out["notes"])

    def test_coverage_never_dollars_over_per_share(self, eq_bundle):
        # regression: coverage was TTM FCF dollars / per-share DPS (AAPL ~1.27e11x)
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["coverage"] is None or out["coverage"] < E.COVERAGE_SANITY_MAX
        assert out["coverage"] != pytest.approx(1020.0 / 1.03, rel=1e-3)

    def test_coverage_dollars_over_dollars(self, eq_bundle):
        for frames in (eq_bundle["statements_quarterly"],):
            for i, cells in enumerate(frames["cashflow"].values()):
                cells["Cash Dividends Paid"] = -100.0 - i
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        ttm = F.financial_statements("TEST", frequency="ttm", fetch=_fetch(eq_bundle))
        used = ttm["ttm"]["periods_used"]
        paid = sum(abs(ttm["cash_flow"]["Cash Dividends Paid"][p]) for p in used)
        assert out["coverage"] == pytest.approx(ttm["ttm"]["free_cash_flow"] / paid, rel=1e-4)
        assert any("dollars" in n for n in out["notes"])

    def test_coverage_per_share_fallback(self, eq_bundle):
        eq_bundle["info"]["sharesOutstanding"] = 100.0
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        ttm_dps = sum(d["amount"] for d in out["distributions"]
                      if date.fromisoformat(d["ex_date"]) > TODAY - timedelta(days=365))
        assert out["coverage"] == pytest.approx((1020.0 / 100.0) / ttm_dps, rel=1e-3)
        assert any("FCF per share" in n for n in out["notes"])

    def test_coverage_sanity_range(self, eq_bundle):
        eq_bundle["info"]["sharesOutstanding"] = 1e-3   # absurd → huge ratio
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["coverage"] is None
        assert any("sanity range" in n for n in out["notes"])

    def test_composition_fixed_shape(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        comp = out["composition"]
        assert comp["ordinary"] is None
        assert comp["return_of_capital"] is None
        assert comp["unknown"] is True
        assert "tax documents" in comp["note"]

    def test_upcoming_none_with_note(self, eq_bundle):
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["upcoming"]["ex_dividend_date"] is None
        assert out["upcoming"]["dividend_date"] is None
        assert any("ex-dividend" in n for n in out["notes"])

    def test_upcoming_from_calendar_when_present(self, eq_bundle):
        ex = (TODAY + timedelta(days=20)).isoformat()
        eq_bundle["calendar"] = {"Ex-Dividend Date": [ex]}
        out = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert out["upcoming"]["ex_dividend_date"] == ex

    def test_years_validation(self, eq_bundle):
        for bad in (0, -1, True, "5", 2.5):
            with pytest.raises(ValueError):
                E.dividend_intelligence("TEST", years=bad,
                                        fetch=_fetch(eq_bundle))

    def test_empty_bundle_no_fabrication(self):
        out = E.dividend_intelligence("TEST", fetch=_fetch({}))
        assert out["distributions"] == []
        assert out["annual_totals"] == {}
        assert out["yoy_growth"] == {}
        assert out["cagr"] is None
        assert out["frequency"] is None
        assert out["variable_distributions"] is None
        assert out["payout_ratio"] is None
        assert out["coverage"] is None
        assert out["errors"] == []
        assert out["notes"]  # honest degradation is noted

    def test_bad_symbol_raises(self):
        with pytest.raises(ValueError):
            E.dividend_intelligence("!!!", fetch=_fetch({}))

    def test_fetch_exception_recorded(self):
        def boom(symbol):
            raise RuntimeError("provider down")

        out = E.dividend_intelligence("TEST", fetch=boom)
        assert any("provider down" in e for e in out["errors"])

    def test_deterministic_and_json_serializable(self, eq_bundle):
        a = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        b = E.dividend_intelligence("TEST", fetch=_fetch(eq_bundle))
        assert json.loads(json.dumps(a)) == json.loads(json.dumps(b))


# --------------------------------------------------------------------------
# ETF extras
# --------------------------------------------------------------------------

class TestEtfExtras:
    def test_etf_extras_shape_and_values(self, etf_bundle):
        out = E.dividend_intelligence("SCHDTEST", fetch=_fetch(etf_bundle))
        ex = out["etf_extras"]
        assert ex is not None
        assert ex["category"] == "Large Value"
        assert ex["family"] == "Test Funds"
        assert ex["total_assets"] == pytest.approx(1.0e10)
        assert ex["top_holdings"][0]["name"] == "AAPL"
        assert ex["top_holdings"][0]["pct"] == pytest.approx(0.06)
        assert ex["sector_weightings"]["technology"] == pytest.approx(0.30)
        assert ex["nav_note"] == \
            "NAV history not available from the data provider"
        assert "proxy" in ex["proxy_note"]

    def test_total_return_proxy_fraction(self, etf_bundle):
        out = E.dividend_intelligence("SCHDTEST", fetch=_fetch(etf_bundle))
        ex = out["etf_extras"]
        # Baseline = last close on/before first ex-date (2025-12-01 → 100.0);
        # last close 110.0 (2026-12-01); all 5 distributions in window = 1.28
        expected = (110.0 / 100.0 - 1.0) + (1.28 / 100.0)
        assert ex["total_return_proxy"] == pytest.approx(expected, abs=1e-6)

    def test_total_return_proxy_window_and_baseline(self, etf_bundle, monkeypatch):
        # baseline = last bar CLOSING on/before the first ex-date (bars are
        # labelled by month start, close at month end)
        monkeypatch.setattr(E, "_today_utc", lambda: date(2026, 12, 19))
        etf_bundle["monthly_closes"] = {"2025-11-01": 95.0, "2025-12-01": 100.0,
                                        "2026-06-01": 102.0, "2026-12-01": 110.0}
        out = E.dividend_intelligence("TEST", fetch=_fetch(etf_bundle))
        ex = out["etf_extras"]
        w = ex["total_return_proxy_window"]
        assert (w["start"], w["end"]) == ("2025-11-30", "2026-12-19")
        assert (w["start_close"], w["end_close"]) == (95.0, 110.0)
        assert w["distributions"] == pytest.approx(1.28)
        assert ex["total_return_proxy"] == pytest.approx(110 / 95 - 1 + 1.28 / 95, abs=1e-6)

    def test_monthly_closes_not_dividend_adjusted(self, monkeypatch):
        seen = {}

        def fake(symbol, tf, period=None, auto_adjust=True):
            seen["auto_adjust"] = auto_adjust
            return {"df": None}
        monkeypatch.setattr(E._data, "fetch_history", fake)
        assert E._fetch_monthly_closes("SCHD") is None
        assert seen["auto_adjust"] is False

    def test_total_return_proxy_none_without_prices(self, etf_bundle):
        del etf_bundle["monthly_closes"]
        out = E.dividend_intelligence("SCHDTEST", fetch=_fetch(etf_bundle))
        assert out["etf_extras"]["total_return_proxy"] is None
        assert any("total_return_proxy" in n for n in out["notes"])

    def test_etf_extras_column_outer_to_dict_shape(self):
        # Live regression: fundamentals._fetch_funds_data converts DataFrames
        # with .to_dict() -> {col: {index: value}} column-outer dicts.
        bundle = {
            "info": {"quoteType": "ETF", "fundFamily": "Test Funds"},
            "funds_data": {
                "fund_overview": {"categoryName": {0: "Large Value"},
                                  "family": {0: "Test Funds"}},
                "top_holdings": {"Name": {0: "AAPL", 1: "MSFT"},
                                 "Holding Percent": {0: 0.06, 1: 0.055}},
                "sector_weightings": {"technology": 0.30},
            },
            "dividends": _div_series(),
        }
        out = E.dividend_intelligence("SCHDTEST", fetch=_fetch(bundle))
        ex = out["etf_extras"]
        assert ex["category"] == "Large Value"
        assert ex["family"] == "Test Funds"
        assert ex["top_holdings"][0]["name"] == "AAPL"
        assert ex["top_holdings"][0]["pct"] == pytest.approx(0.06)
        assert ex["top_holdings"][1]["pct"] == pytest.approx(0.055)
        assert ex["sector_weightings"]["technology"] == pytest.approx(0.30)

    def test_etf_missing_funds_data_notes(self):
        bundle = {"info": {"quoteType": "ETF"},
                  "dividends": _div_series()}
        out = E.dividend_intelligence("TEST", fetch=_fetch(bundle))
        ex = out["etf_extras"]
        assert ex["category"] is None
        assert ex["top_holdings"] is None
        assert ex["sector_weightings"] is None
        assert any("top_holdings" in n for n in out["notes"])

def test_eps_growth_sign_change_is_nm(eq_bundle):
    inc = eq_bundle["statements_annual"]["income"]
    periods = sorted(inc)
    inc[periods[-2]]["Diluted EPS"] = 0.5
    inc[periods[-1]]["Diluted EPS"] = -1.2
    out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
    last = periods[-1].date().isoformat()
    assert out["growth_trends"]["eps_yoy"][last] is None
    assert last in out["growth_not_meaningful"]["eps_yoy"]


# --------------------------------------------------------------------------
# dashboard round 3: surprise % n/m for tiny or opposite-sign estimates
# --------------------------------------------------------------------------
@pytest.mark.parametrize("est, act, provider, pct, nm", [
    (1.0, 1.2, 20.0, 20.0, False),
    (0.01, 0.10, 900.0, None, True),       # LUNR 2023-03: |est| < 0.05
    (-0.01, 0.25, 2562.0, None, True),     # LUNR 2024-11
    (0.07, -2.70, -4253.85, None, True),   # LUNR 2024-05: sign differs
    (-0.05, -0.08, -41.34, -41.34, False),  # |est| == 0.05: kept
    (-0.11, -0.10, 3.81, 3.81, False),
    (0.0, 0.10, None, None, True),
    (None, 0.10, 5.0, 5.0, False),         # missing input: provider value as is
])
def test_surprise_pct_rule(est, act, provider, pct, nm):
    assert E._surprise_pct(est, act, provider) == (pct, nm)


def test_surprise_rows_carry_usd_and_reported_date(eq_bundle):
    df = eq_bundle["earnings_dates"].copy()
    first = df.index[0]
    df.loc[first, "EPS Estimate"] = 0.01
    df.loc[first, "Reported EPS"] = 0.10
    df.loc[first, "Surprise(%)"] = 900.0
    eq_bundle["earnings_dates"] = df
    out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
    s0, s1 = out["surprises"][0], out["surprises"][1]
    assert s0["surprise_pct"] is None and s0["surprise_not_meaningful"] is True
    assert s0["surprise_usd"] == pytest.approx(0.09)
    assert s0["reported_date"] == s0["period"]
    assert s1["surprise_pct"] == pytest.approx(20.0) and s1["surprise_not_meaningful"] is False
    assert any(n.startswith("surprise_pct: n/m for 1 quarter") for n in out["notes"])


def test_composition_note_has_no_developer_text():
    assert "portfolio.py" not in E._COMPOSITION["note"]


def test_eps_yoy_from_sec_when_yahoo_has_no_eps_row(eq_bundle, monkeypatch):
    # AAPL: Yahoo income frames carry no EPS row; SEC fiscal years end on
    # the last Saturday of September and are keyed to Yahoo's period dates.
    from stocklens import sec as S
    for frame in eq_bundle["statements_annual"]["income"].values():
        for k in [k for k in frame if "EPS" in k]:
            del frame[k]
    stmts_periods = sorted(str(p)[:10] for p in eq_bundle["statements_annual"]["income"])
    monkeypatch.setattr(S, "annual_eps", lambda sym: [
        {"period_end": "2024-09-28", "eps": 6.08, "filed_date": "x", "method": "m"},
        {"period_end": "2025-09-27", "eps": 7.46, "filed_date": "x", "method": "m"}])
    out = E.earnings_intelligence("TEST", fetch=_fetch(eq_bundle))
    eps = out["growth_trends"]["eps_yoy"]
    assert any(n.startswith("eps_yoy: Yahoo has no EPS row; computed from SEC") for n in out["notes"])
    assert pytest.approx(22.6974, abs=1e-3) in [v for v in eps.values() if v is not None]
    assert set(eps) <= set(stmts_periods) | {"2024-09-28", "2025-09-27"}


def test_payout_ratio_ignores_the_running_calendar_year():
    # review R4 repro: $0.50 quarterly; FY (Sep) EPS 4.00 -> 2.00 / 4.00 = 0.50,
    # however few payments the current calendar year has had so far
    divs = pd.Series({**{_ts(f"{y}-{m:02d}-15"): 0.5 for y in (2025, 2026) for m in (1, 4, 7, 10)},
                      _ts("2027-01-15"): 0.5})          # a new calendar year, 1 payment so far
    bundle = {"info": {"quoteType": "EQUITY"}, "dividends": divs,
              "statements_annual": _frames(A_PERIODS, eps0=4.0),
              "statements_quarterly": _frames(Q_PERIODS)}
    out = E.dividend_intelligence("TEST", fetch=_fetch(bundle))
    assert out["payout_ratio"] == pytest.approx(0.50)


def test_etf_without_distributions_is_not_scored_stable():
    # review R5 repro: no distribution data must not score 100/100
    from stocklens import fundamental_score as fs
    d = E.dividend_intelligence("NEWETF", fetch=_fetch({
        "info": {"quoteType": "ETF", "regularMarketPrice": 25.0}, "dividends": {}}))
    assert d["variable_distributions"] is None
    s = fs.score_etf(dividends=d)
    assert s["total"] is None
    assert "distribution_stability" in s["missing_components"]


class TestTopHoldingsSymbol:
    """v0.8 contract §1: etf_extras.top_holdings[] gains "symbol"."""

    def test_dataframe_index_symbols(self):
        df = pd.DataFrame({"Name": ["Apple Inc", "Berkshire B"],
                           "Holding Percent": [0.06, 0.04]}, index=["AAPL", "BRK.B"])
        rows = E._norm_top_holdings(df)
        assert rows == [{"symbol": "AAPL", "name": "Apple Inc", "pct": pytest.approx(0.06)},
                        {"symbol": "BRK.B", "name": "Berkshire B", "pct": pytest.approx(0.04)}]

    def test_to_dict_column_outer_symbols(self):
        rows = E._norm_top_holdings({"Name": {"MSFT": "Microsoft"},
                                     "Holding Percent": {"MSFT": 0.05}})
        assert rows == [{"symbol": "MSFT", "name": "Microsoft", "pct": pytest.approx(0.05)}]

    def test_range_index_gives_none_never_a_name(self):
        rows = E._norm_top_holdings(pd.DataFrame({"Name": ["AAPL"], "Holding Percent": [0.06]}))
        assert rows[0]["symbol"] is None and rows[0]["name"] == "AAPL"

    def test_every_row_has_the_three_keys(self, etf_bundle):
        out = E.dividend_intelligence("SCHDTEST", fetch=_fetch(etf_bundle))
        for r in out["etf_extras"]["top_holdings"]:
            assert set(r) == {"symbol", "name", "pct"}
