"""v0.8 Portfolio Intelligence reducers on the §4 fixture (offline).

Expected values are hand-computed from the fixture ledger, prices and
packages (see tests/fixtures/portfolio_v08.py); the arithmetic is written
next to each literal.
"""
import copy
import json

import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI

T = 19660.0     # 60×66 + 50×16 + 200×44.5 + 400×15 = 3,960 + 800 + 8,900 + 6,000


@pytest.fixture
def db(tmp_path):
    return F.build(tmp_path)


@pytest.fixture
def snap(db):
    return F.hand_snapshot(db)


def approx(x, rel=0, abs_=1e-4):
    return pytest.approx(x, rel=rel or None, abs=abs_)


# ----------------------------------------------------------------- §3.1 --- #
def test_allocation_by_holding_hand_values(snap):
    a = PI.allocation(snap)
    assert a["as_of"] == "2026-06-30" and a["total_value"] == T and a["coverage_pct"] == 100.0
    rows = {r["symbol"]: r for r in a["by_holding"]}
    assert [r["symbol"] for r in a["by_holding"]] == ["FXE1", "FXE2", "FXA", "FXB"]
    assert rows["FXE1"]["weight_pct"] == approx(45.2696)        # 8,900 / 19,660
    assert rows["FXE2"]["weight_pct"] == approx(30.5188)        # 6,000 / 19,660
    assert rows["FXA"]["weight_pct"] == approx(20.1424)         # 3,960 / 19,660
    assert rows["FXB"]["weight_pct"] == approx(4.0692)          #   800 / 19,660
    assert rows["FXE1"]["category"] == "Large Value" and rows["FXA"]["category"] is None


def test_allocation_sums_to_100_when_all_priced(snap):        # A1
    a = PI.allocation(snap)
    for key in ("by_asset_type", "by_etf_category", "by_sector_direct", "by_sector_lookthrough"):
        total = sum(v for v in a[key].values() if v is not None)
        assert total == approx(100.0, abs_=0.01), key      # categories: share of ETF value
    assert sum(r["weight_pct"] for r in a["by_holding"]) == approx(100.0, abs_=0.01)
    assert a["by_asset_type"] == {"equity": approx(24.2116), "etf": approx(75.7884),
                                  "unknown": 0.0}
    # 8900 / 14900 and 6000 / 14900 of the priced ETF value (interpretation 6)
    assert a["by_etf_category"] == {"Large Value": approx(59.7315),
                                    "Derivative Income": approx(40.2685)}
    assert a["by_sector_direct"] == {"ETF: Large Value": approx(45.2696),
                                     "ETF: Derivative Income": approx(30.5188),
                                     "Technology": approx(20.1424),
                                     "Industrials": approx(4.0692)}


def test_lookthrough_fxa_overlap_and_lower_bound(snap):       # A2
    lt = PI.allocation(snap)["lookthrough"]
    s = {x["symbol"]: x for x in lt["stocks"]}
    fxa = s["FXA"]
    # direct 3,960 + 8% × 8,900 (= 712) = 4,672 -> 23.7640% of 19,660
    assert fxa["effective_value"] == 4672.0 and fxa["effective_pct"] == approx(23.764)
    assert fxa["direct_pct"] == approx(20.1424)
    assert fxa["via"] == [{"etf": "FXE1", "pct_of_portfolio": approx(3.6216)}]
    assert fxa["overlap"] is True and fxa["effective_pct"] >= fxa["direct_pct"]
    assert s["ZZQ1"]["overlap"] is False and s["ZZQ1"]["effective_pct"] == approx(2.2635)
    assert "BRK-B" in s and s["BRK-B"]["effective_pct"] == approx(1.8108)   # BRK.B normalized
    # undisclosed: FXE1 80% × 8,900 = 7,120 + FXE2 (no holdings) 6,000 = 13,120
    assert lt["undisclosed_pct"] == approx(66.7345)
    assert lt["funds_without_holdings"] == ["FXE2"]
    assert "lower bound" in lt["lower_bound_note"]
    assert [x["symbol"] for x in lt["stocks"]][:3] == ["FXA", "FXB", "ZZQ1"]   # 4,672 > 800 > 445


def test_lookthrough_sectors_canonical_and_unclassified(snap):   # A3
    a = PI.allocation(snap)
    look = a["by_sector_lookthrough"]
    # Technology: FXA 3,960 + 20% × 8,900 = 5,740 -> 29.1963%
    assert look["Technology"] == approx(29.1963)
    assert look["Financial Services"] == approx(11.3174)     # 25% × 8,900
    assert look["Industrials"] == approx(8.5961)              # 800 + 10% × 8,900
    assert look["Unclassified"] == approx(30.5188)            # FXE2: no weights
    assert set(look) <= set(PI.sectors.CANONICAL) | {"Unclassified"}
    assert any("FXE2" in n and "Unclassified" in n for n in a["notes"])


def test_partial_prices_total_none_with_coverage(db):          # A4
    snap = F.hand_snapshot(db, fetch=F.FixtureFetch(missing_quotes={"FXB"}))
    a = PI.allocation(snap)
    assert a["total_value"] is None
    # coverage: priced 18,860 / (18,860 + FXB cost 1,000) = 94.9648%
    assert a["coverage_pct"] == approx(94.9648)
    rows = {r["symbol"]: r for r in a["by_holding"]}
    assert rows["FXB"]["weight_pct"] is None and rows["FXB"]["market_value"] is None
    assert sum(r["weight_pct"] for r in a["by_holding"] if r["weight_pct"]) == approx(100, abs_=0.01)
    assert any(n.startswith("partial") for n in a["notes"])


def test_sector_weights_over_one_rescaled_with_note(snap):
    snap["holdings"][2]["package"]["dividends"]["etf_extras"]["sector_weightings"] = {
        "technology": 0.6, "energy": 0.6}
    a = PI.allocation(snap)
    assert a["by_sector_lookthrough"]["Energy"] == approx(8900 * 0.5 / T * 100)
    assert any("rescaled" in n for n in a["notes"])


def test_norm_symbol():
    assert PI.norm_symbol("brk.b") == PI.norm_symbol("BRK-B") == "BRK-B"
    assert PI.norm_symbol(None) is None


# ----------------------------------------------------------------- §3.2 --- #
def test_concentration_hand_values(snap):                     # C1
    c = PI.concentration(snap)
    assert c["largest"] == {"symbol": "FXE1", "weight_pct": approx(45.2696)}
    assert c["top3_pct"] == approx(95.9308)          # (8,900 + 6,000 + 3,960) / 19,660
    # HHI = 0.452696² + 0.305188² + 0.201424² + 0.040692² = 0.340301
    assert c["hhi"] == approx(0.340301, abs_=1e-6) and c["hhi_points"] == 3403
    assert c["effective_holdings"] == approx(2.9386)
    # look-through buckets: FXA 4,672; FXB 800; ZZQ1 445; BRK-B 356; ZZQ3 267;
    # FXE1 rest 7,120; FXE2 rest 6,000  -> Σ (v/19,660)² = 0.283450
    assert c["lookthrough_hhi"] == approx(0.28345, abs_=1e-6)
    assert c["max_single_stock_lookthrough"] == {"symbol": "FXA", "effective_pct": approx(23.764),
                                                 "lower_bound": True}
    assert c["max_sector_lookthrough"] == {"sector": "Technology", "pct": approx(29.1963)}


def test_concentration_flags_strictly_above_and_factual(snap):   # C2
    c = PI.concentration(snap)
    fired = {f["metric"]: f for f in c["flags"]}
    assert set(fired) == {"largest_position_pct", "top3_pct", "hhi",
                          "single_stock_lookthrough_pct"}     # sector 29.2% <= 35%: no flag
    assert fired["largest_position_pct"]["text"] == \
        "Largest position 45.3% is above the 20% threshold"
    assert fired["hhi"]["text"] == "HHI 0.340 (3,403 points) is above the 0.18 threshold"
    # equal to the threshold does not fire
    snap["config"] = dict(F.DEFAULT_CONFIG, sector_lookthrough_pct=29.1963)
    assert "sector_lookthrough_pct" not in {f["metric"] for f in PI.concentration(snap)["flags"]}
    snap["config"] = dict(F.DEFAULT_CONFIG, sector_lookthrough_pct=29.0)
    assert "sector_lookthrough_pct" in {f["metric"] for f in PI.concentration(snap)["flags"]}


@pytest.mark.parametrize("bad", [
    {"hhi": 0}, {"hhi": 1.5}, {"top3_pct": 0}, {"top3_pct": 101}, {"top3_pct": "50"},
    {"top3_pct": True}, {"nope": 5}, [], {"hhi": float("nan")}])
def test_threshold_validation(bad, snap):
    with pytest.raises(ValueError):
        PI.validate_thresholds(bad)
    snap["config"] = bad
    c = PI.concentration(snap)
    assert c["thresholds"] == PI.DEFAULT_THRESHOLDS
    assert any("defaults used" in n for n in c["notes"])


def test_threshold_config_partial_keys_take_defaults():
    assert PI.validate_thresholds({"hhi": 0.5})["top3_pct"] == 50.0


def test_small_portfolio_note(snap):
    c = PI.concentration(snap)                       # 4 holdings: 1/4 > 0.18
    assert ("Small portfolio (4 holdings): with this few positions the concentration "
            "thresholds are exceeded by construction (minimum HHI 1/4).") in c["notes"]


def _equal_snapshot(n):
    hs = [{"symbol": f"EQ{i}", "shares": 1.0, "cost_basis": 100.0, "avg_cost": 100.0,
           "first_date": "2026-01-02", "price": 100.0, "price_source": "yahoo:quote",
           "price_time_utc": F.QUOTE_TIME, "market_value": 100.0, "quote_type": "equity",
           "package": {"profile": {"sector": "Technology"}}} for i in range(n)]
    return {"as_of": "2026-06-30", "holdings": hs, "ledger": {}, "histories": {},
            "config": None}


def test_small_portfolio_three_equal_note_and_flag():
    c = PI.concentration(_equal_snapshot(3))
    assert any(n.startswith("Small portfolio (3 holdings)") for n in c["notes"])
    assert "hhi" in {f["metric"] for f in c["flags"]}          # 1/3 > 0.18, still flagged
    assert c["hhi"] == approx(1 / 3, abs_=1e-6)


def test_no_small_portfolio_note_with_eight():
    c = PI.concentration(_equal_snapshot(8))                  # 1/8 = 0.125 <= 0.18
    assert not any(n.startswith("Small portfolio") for n in c["notes"])
    assert "hhi" not in {f["metric"] for f in c["flags"]}


def test_concentration_none_when_a_price_is_missing(db):
    snap = F.hand_snapshot(db, fetch=F.FixtureFetch(missing_quotes={"FXB"}))
    c = PI.concentration(snap)
    assert c["hhi"] is None and c["largest"] is None and c["flags"] == []
    assert any("price for every holding" in n for n in c["notes"])


# ----------------------------------------------------------------- §3.3 --- #
def _inc_rows(i):
    return {r["symbol"]: r for r in i["by_holding"]}


def test_ttm_recorded_split_and_opening_note(snap):           # I1
    i = PI.income(snap)
    r = i["ttm_recorded"]
    # FXE1 03-20 dividend 0.50 × 200 = 100; FXE1 06-19 ROC 100;
    # FXE2 02-27 unknown 0.20 × 300 = 60; FXE2 03-06 ROC 0.25 × 400 = 100
    assert r == {"total": 360.0, "ordinary": 100.0, "return_of_capital": 200.0,
                 "unknown": 60.0, "window": {"from": "2025-06-30", "to": "2026-06-30"}}
    assert any("opening-balance import on 2026-01-02" in n for n in i["notes"])
    rows = _inc_rows(i)
    assert rows["FXE1"]["ttm_recorded"] == 200.0 and rows["FXE2"]["ttm_recorded"] == 160.0


def test_ttm_market_credits_only_shares_held_on_ex_date(snap):  # I2
    rows = _inc_rows(PI.income(snap))
    # FXE1: ex 2025-09-19 / 2025-12-19 before the opening balance (0 shares);
    # 2026-03-20 and 2026-06-19 × 200 × 0.50 = 200
    assert rows["FXE1"]["ttm_market"] == 200.0
    # FXE2: 9 Fridays 2026-01-02..02-27 × 300 sh (Σ amounts 1.84 -> 552) +
    # 17 Fridays 03-06..06-26 × 400 sh (Σ 3.53 -> 1,412) = 1,964. The BUY on
    # 2026-03-02 is NOT credited for the 02-27 ex-date (that would add 20).
    assert rows["FXE2"]["ttm_market"] == 1964.0
    i = PI.income(snap)
    assert i["ttm_market"] == {"total": 2164.0, "coverage_pct": 100.0,
                               "counts_from": "2026-01-02"}


def test_forward_point_range_variable(snap):                  # I3
    i = PI.income(snap)
    rows = _inc_rows(i)
    assert rows["FXE1"]["forward_point"] == 400.0           # 0.50 × 4 × 200
    assert rows["FXE1"]["forward_low"] == rows["FXE1"]["forward_high"] == 400.0
    assert rows["FXE1"]["variable"] is False
    e2 = rows["FXE2"]
    # last (2026-06-26) 0.25 × 52 × 400 = 5,200; last 12 range 0.15..0.25
    assert (e2["forward_point"], e2["forward_low"], e2["forward_high"]) == (5200.0, 3120.0, 5200.0)
    assert e2["variable"] is True and e2["last_ex_date"] == "2026-06-26"
    assert i["forward"] == {"point": 5600.0, "low": 3520.0, "high": 5600.0, "coverage_pct": 100.0}
    for s in ("FXA", "FXB"):                                 # non-payers: None + note
        assert rows[s]["forward_point"] is None and rows[s]["ttm_market"] is None
        assert rows[s]["ttm_recorded"] is None
        assert any("non-payer" in n for n in rows[s]["notes"])


def test_forward_overdue_is_none(snap):
    snap["as_of"] = "2026-06-30"
    pk = snap["holdings"][2]["package"]["dividends"]
    pk["distributions"] = [d for d in pk["distributions"] if d["ex_date"] <= "2026-01-10"]
    rows = _inc_rows(PI.income(snap))
    # last FXE1 ex 2025-12-19: 193 days > 1.5 × 91.3 -> overdue
    assert rows["FXE1"]["forward_point"] is None
    assert any(PI.OVERDUE_REASON in n for n in rows["FXE1"]["notes"])
    assert PI.income(snap)["forward"]["coverage_pct"] == approx(54.7304)   # 100 − 45.2696


def test_forward_irregular_frequency_is_none(snap):
    snap["holdings"][2]["package"]["dividends"]["frequency"] = "irregular"
    rows = _inc_rows(PI.income(snap))
    assert rows["FXE1"]["forward_point"] is None
    assert any("irregular" in n for n in rows["FXE1"]["notes"])


def test_yield_on_cost(snap):                                 # I4
    i = PI.income(snap)
    rows = _inc_rows(i)
    assert rows["FXE1"]["yoc_forward_pct"] == 5.0            # 400 / 8,000
    assert rows["FXE2"]["yoc_forward_pct"] == approx(88.1207)   # 5,200 / 5,901
    assert rows["FXE1"]["current_yield_pct"] == approx(4.4944)  # 400 / 8,900
    # portfolio: 5,600 / 17,901 cost; TTM market 2,164 / 17,901
    assert i["yield_on_cost_pct"] == {"forward": approx(31.2832), "ttm_market": approx(12.0887),
                                      "coverage_pct": {"forward": 100.0, "ttm_market": 100.0},
                                      "excluded": {"forward": [], "ttm_market": []}}
    assert any("broker's basis" in n for n in i["notes"])


def test_calendar_only_provider_dates(snap):                  # I5
    cal = PI.income(snap)["calendar"]
    assert cal == [
        {"symbol": "FXE1", "ex_date": "2026-09-18", "pay_date": None,
         "source": "company_package (yahoo:calendar)", "status": "announced"},
        {"symbol": "FXE2", "ex_date": None, "pay_date": None, "source": None,
         "status": "not announced"}]


def test_calendar_drops_dates_before_as_of(snap):
    snap["holdings"][2]["package"]["dividends"]["upcoming"]["ex_dividend_date"] = "2026-06-01"
    cal = {c["symbol"]: c for c in PI.income(snap)["calendar"]}
    assert cal["FXE1"]["status"] == "not announced" and cal["FXE1"]["ex_date"] is None


def test_roc_status_and_option_income_note(snap):             # I6
    i = PI.income(snap)
    rows = _inc_rows(i)
    assert rows["FXE2"]["roc_status"] == "recorded"   # 2026-03-06 ROC row in the ledger
    assert rows["FXE1"]["roc_status"] == "recorded"   # 2026-06-19 ROC row
    assert PI.ROC_UNKNOWN_NOTE in rows["FXE2"]["notes"]
    assert PI.ROC_UNKNOWN_NOTE not in rows["FXE1"]["notes"]
    assert i["ttm_recorded"]["return_of_capital"] == 200.0
    assert PI.ROC_UNKNOWN_NOTE == (
        "Return-of-capital share unknown: market data does not classify these distributions; "
        "the fund's Section 19a notices and year-end tax forms do.")


def test_option_income_by_yield_alone(snap):
    pk = snap["holdings"][2]["package"]["dividends"]
    pk["trailing_yield"] = 12.0                       # inclusive cut-off, category Large Value
    assert PI.ROC_UNKNOWN_NOTE in _inc_rows(PI.income(snap))["FXE1"]["notes"]
    pk["trailing_yield"] = 11.99
    assert PI.ROC_UNKNOWN_NOTE not in _inc_rows(PI.income(snap))["FXE1"]["notes"]


def test_roc_status_unknown_without_recorded_roc(db):
    snap = F.hand_snapshot(db)
    snap["ledger"]["distributions"] = [d for d in snap["ledger"]["distributions"]
                                       if d["dist_type"] != "return_of_capital"]
    rows = _inc_rows(PI.income(snap))
    assert rows["FXE1"]["roc_status"] == "unknown"


def test_missing_dividends_block_uncovered(snap):
    snap["holdings"][3]["package"]["dividends"] = None       # FXE2
    i = PI.income(snap)
    assert _inc_rows(i)["FXE2"]["forward_point"] is None
    assert i["forward"]["coverage_pct"] == approx(69.4812)   # 100 − 30.5188
    assert i["forward"]["point"] == 400.0
    assert any(n.startswith("forward: partial") for n in i["notes"])


# ----------------------------------------------------------------- §3.4 --- #
def test_twr_hand_checked_with_buys_sell_distributions(snap):   # F1
    p = PI.performance(snap)
    assert p["window"] == {"start": "2026-01-02", "end": "2026-06-30", "trading_days": 128}
    # Π over 127 daily returns (piecewise-constant closes: only step days,
    # FXE1 / FXE2 ex-dates and flow days move the index) = 1.250586
    assert p["portfolio"]["twr_pct"] == approx(25.0586)
    assert p["portfolio"]["twr_annualized_pct"] is None       # window < 365 days
    # FXE2 25 Fridays after day 0 (1,964 − day-0 60 = 1,904) + FXE1 200 = 2,104
    assert p["portfolio"]["distributions_received"] == 2104.0
    assert p["series"]["dates"][0] == "2026-01-02" and p["series"]["portfolio_index"][0] == 100.0
    assert p["series"]["portfolio_index"][-1] == approx(125.0586)
    assert len(p["series"]["dates"]) == len(p["series"]["benchmark_index"]) == 128


def test_benchmark_twr_and_same_flows(snap):                  # F2
    b = PI.performance(snap)["benchmark"]
    # SPY: 500 -> 510 (+2%), ex-dates offset by distributions, 508.2 -> 490 -> 520:
    # 1.02 × 490/508.2 × 520/490 − 1 = 4.3684%
    assert b["symbol"] == "SPY" and b["twr_pct"] == approx(4.3684)
    # same flows: 17,500/500 + 1,000/510 + 1,401/510 − 2,399/490 = 34.811925 SPY;
    # cash 1.80 × 39.707843 + 1.90 × 34.811925; value at 518.1 = 18,173.67
    assert b["same_flows_value"] == 18173.67 and b["same_flows_gain"] == 671.67
    assert PI.performance(snap)["difference_pct_points"] == approx(20.6903)


def test_opening_balance_history_limited_frozen_text(snap):   # F3
    p = PI.performance(snap)
    assert p["history_limited"] is True
    assert p["limitations"][0] == (
        "Performance starts on the opening-balance date 2026-01-02. Returns, distributions "
        "and trades before that date are not in the ledger, and cost basis comes from the "
        "broker's export.")


def test_opening_balance_detected_from_ledger_note(snap):
    snap["opening_balance"] = {"present": False, "date": None, "batches": 0}
    p = PI.performance(snap)
    assert p["history_limited"] is True and "2026-01-02" in p["limitations"][0]


def test_dollar_gain_matches_portfolio_route(db, snap, monkeypatch, tmp_path):   # F4
    from fastapi.testclient import TestClient
    from stocklens import config
    from stocklens.web import app as webapp, auth
    monkeypatch.setattr(config, "PORTFOLIO_DB", db.path)
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    monkeypatch.setattr(webapp, "_quote_map",
                        lambda syms: {s: {"last_price": F.PRICES[s], "source": "yahoo"} for s in syms})
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    with TestClient(application) as c:
        auth.set_password("testpass123")
        assert c.post("/api/login", json={"password": "testpass123"}).status_code == 200
        route = c.get("/api/portfolio").json()["totals"]["total_pnl"]
    p = PI.performance(snap)
    # 19,660 + realized 399 + dividends 160 + ROC 200 − invested 17,901 = 2,518
    assert p["portfolio"]["dollar_gain"] == 2518.0 == pytest.approx(route)


def test_short_window_no_comparison(snap):
    p = PI.performance(snap, start="2026-06-20")
    assert p["window"]["trading_days"] == 7
    assert p["portfolio"]["twr_pct"] is not None
    assert p["benchmark"]["twr_pct"] is None and p["difference_pct_points"] is None
    assert any("window too short to compare" in n for n in p["notes"])


def test_start_clamped_to_first_transaction(snap):
    p = PI.performance(snap, start="2025-01-01")
    assert p["window"]["start"] == "2026-01-02"
    assert any("clamped" in n for n in p["notes"])


def test_carry_forward_gap_cuts_window(snap):
    c = snap["histories"]["FXE1"]["close"]
    for d in F.bdays("2026-05-01", "2026-05-11"):            # 7 trading days missing
        c.pop(d, None)
    p = PI.performance(snap)
    assert p["window"]["end"] == "2026-05-07"     # 05-01..05-07 carried (5 days); 6th cuts
    assert any("window cut at 2026-05-08" in n for n in p["notes"])


def test_carry_forward_within_five_days(snap):
    c = snap["histories"]["FXA"]["close"]
    for d in F.bdays("2026-02-02", "2026-02-06"):            # 5 days: carried
        c.pop(d, None)
    p = PI.performance(snap)
    assert p["window"]["end"] == "2026-06-30"
    assert p["portfolio"]["twr_pct"] == approx(25.0586)       # FXA flat at 50 there


# ----------------------------------------------------------------- §3.5 --- #
def test_risk_hand_values_1y(snap):                           # R1
    k = PI.risk(snap, lookback="1y")
    assert k["window"] == {"start": "2025-06-30", "end": "2026-06-30", "days": 262,
                           "lookback_start": "2025-06-30", "limited_by": []}
    # weights 3,960 / 8,900 / 6,000 over 18,860 (FXB excluded, renormalized)
    assert k["weights"] == {"FXA": approx(0.209968, abs_=1e-6), "FXE1": approx(0.471898, abs_=1e-6),
                            "FXE2": approx(0.318134, abs_=1e-6)}
    # independent pandas check of the fixture series (ddof 1, √252)
    assert k["volatility_annual_pct"] == approx(12.7837)
    assert k["beta_vs_spy"] == approx(0.8218)
    assert k["max_drawdown"] == {"pct": approx(-15.8658), "peak": "2026-02-26",
                                 "trough": "2026-03-13", "recovery": None}
    assert k["worst_month"] == {"period": "2026-03", "return_pct": approx(-14.6289)}
    assert k["worst_quarter"] == {"period": "2026-Q1", "return_pct": approx(-11.594)}
    assert "not the realized history" in k["method"]


def _solo(snap, sym):
    s = copy.deepcopy(snap)
    s["holdings"] = [h for h in s["holdings"] if h["symbol"] == sym]
    return s


def test_beta_sanity_exact(snap):
    # FXE1's daily return is exactly 0.8 × SPY's -> beta 0.8, vol 0.8 × SPY vol
    assert PI.risk(_solo(snap, "FXE1"), "1y")["beta_vs_spy"] == 0.8
    s = _solo(snap, "FXE1")
    s["histories"]["FXE1"] = copy.deepcopy(s["histories"]["SPY"])    # SPY itself
    assert PI.risk(s, "1y")["beta_vs_spy"] == 1.0


def test_drawdown_recovery_date(snap):
    s = _solo(snap, "FXE1")
    adj = s["histories"]["FXE1"]["adj_close"]
    lvl = adj["2026-02-26"]
    for d in F.bdays("2026-06-01", "2026-06-30"):
        adj[d] = lvl * 1.01                                         # back above the peak
    k = PI.risk(s, "1y")
    assert k["max_drawdown"]["recovery"] == "2026-06-01"


def test_correlation_symmetric_diag_and_overlap(snap):        # R2
    k = PI.risk(snap, "1y")
    c = k["correlation"]
    n = len(c["symbols"])
    assert c["symbols"] == ["FXA", "FXB", "FXE1", "FXE2"] and c["min_overlap"] == 60
    for i in range(n):
        assert c["matrix"][i][i] == 1.0
        for j in range(n):
            assert c["matrix"][i][j] == c["matrix"][j][i]
    i, j = c["symbols"].index("FXA"), c["symbols"].index("FXE1")
    assert c["matrix"][i][j] == approx(0.964658, abs_=1e-6)
    # FXB has 101 days (>= 60): correlated despite exclusion from the mix
    assert c["matrix"][1][2] is not None
    short = copy.deepcopy(snap)
    adj = short["histories"]["FXB"]["adj_close"]
    for d in [d for d in sorted(adj)][:50]:
        adj.pop(d)                                            # 51 days -> 50 returns < 60
    c2 = PI.risk(short, "1y")["correlation"]
    b = c2["symbols"].index("FXB")
    assert c2["matrix"][b][b] is None
    assert all(c2["matrix"][b][x] is None for x in range(n) if x != b)


def test_short_history_excluded_renormalized(snap):           # R3
    k = PI.risk(snap, "1y")
    assert k["excluded"] == [{"symbol": "FXB", "reason":
                              "101 trading days of history in the 1y lookback (< 126)"}]
    assert sum(k["weights"].values()) == approx(1.0, abs_=1e-6)
    assert any("renormalized" in n and "FXB" in n for n in k["notes"])


def test_risk_window_too_short_all_none(snap):
    s = _solo(snap, "FXB")
    k = PI.risk(s, "1y")
    assert k["volatility_annual_pct"] is None and k["beta_vs_spy"] is None
    assert any("fewer than 126" in n for n in k["notes"])


def test_risk_default_lookback_3y_and_validation(snap):
    k = PI.risk(snap)
    assert k["lookback"] == "3y" and k["window"]["start"] == "2023-06-30"
    with pytest.raises(ValueError):
        PI.risk(snap, "2y")


# ----------------------------------------------------------------- §3.6 --- #
def test_quality_weighted_over_scored_only(snap):            # Q1
    q = PI.quality(snap)
    # (3,960 × 72 + 800 × 30 + 8,900 × 65) / 13,660 = 887,620 / 13,660
    assert q["weighted_score"] == approx(64.9795)
    assert q["coverage_pct"] == approx(69.4812)               # 13,660 / 19,660
    assert q["by_methodology"] == {
        "company-v1": {"weighted_score": approx(64.9412), "coverage_pct": approx(24.2116)},
        "etf-v1": {"weighted_score": 65.0, "coverage_pct": approx(45.2696)}}
    rows = {r["symbol"]: r for r in q["holdings"]}
    assert rows["FXE2"]["score"] is None and "insufficient" in rows["FXE2"]["reason"]
    assert rows["FXA"]["package_generated_at_utc"] == "2026-06-30"
    assert any("different methodologies" in n for n in q["notes"])


def test_distress_list_fxb_only(snap):                        # Q2
    q = PI.quality(snap)
    assert q["distress"] == [{"symbol": "FXB", "flags": ["burning cash", "negative FCF ×3"],
                              "as_of_period": "2026-03-31", "weight_pct": approx(4.0692)}]


def test_distress_debt_rising_chip(snap):
    snap["holdings"][0]["package"]["health"]["distress"]["debt_trend"] = "rising"
    q = PI.quality(snap)
    assert {"symbol": "FXA", "flags": ["debt rising"], "as_of_period": "2026-03-31",
            "weight_pct": approx(20.1424)} in q["distress"]


# ----------------------------------------------------------------- §3.7 --- #
def test_compose_all_sections(snap):
    out = PI.compose(snap, generated_at_utc="2026-06-30T21:00:00+00:00")
    assert out["holdings_count"] == 4 and out["benchmark"] == "SPY"
    assert all(isinstance(out[s], dict) for s in PI.SECTIONS)
    assert out["limitations"][0].startswith("Performance starts on the opening-balance date")
    assert PI.LOWER_BOUND_NOTE in out["limitations"]
    assert any(n.startswith("concentration: Small portfolio") for n in out["notes"])


def test_compose_lazy_sections(snap):
    out = PI.compose(snap, sections=["concentration"])
    assert out["allocation"] is None and out["income"] is None
    assert out["concentration"]["hhi"] == approx(0.340301, abs_=1e-6)
    with pytest.raises(ValueError):
        PI.compose(snap, sections=["nope"])
    with pytest.raises(ValueError):
        PI.compose(snap, lookback="10y")


def test_compose_section_failure_isolated(snap, monkeypatch):
    monkeypatch.setattr(PI, "risk", lambda *a, **k: 1 / 0)
    out = PI.compose(snap)
    assert out["risk"] is None and out["income"] is not None
    assert any(e.startswith("risk: ZeroDivisionError") for e in out["errors"])


def test_compose_empty_portfolio(snap):
    snap["holdings"] = []
    out = PI.compose(snap)
    assert all(out[s] is None for s in PI.SECTIONS)
    assert out["notes"] == ["No holdings in the portfolio"]


def test_partial_prices_limitation(db):
    snap = F.hand_snapshot(db, fetch=F.FixtureFetch(missing_quotes={"FXB"}))
    out = PI.compose(snap)
    assert any(l.startswith("No price for 1 holding(s)") for l in out["limitations"])


# --- phase 6 regression: a ledger younger than 2 SPY trading days ---------- #
# Live acceptance F4 failed on a ledger whose opening balance was dated the
# day before a weekend as_of: 0 trading days in the window. performance()
# reported "benchmark closes unavailable" (false) and dropped dollar_gain,
# which §3.4 defines as the /api/portfolio total P&L — computable without
# any trading day.
def _spy_closes_before(snap, cutoff):
    import copy
    s = copy.deepcopy(snap)
    spy = s["histories"]["SPY"]
    spy["close"] = {d: v for d, v in spy["close"].items() if d < cutoff}
    return s


def test_window_with_no_trading_days_keeps_dollar_gain(snap):
    s = _spy_closes_before(snap, "2026-01-02")          # SPY present, none in the window
    p = PI.performance(s)
    assert p["errors"] == []                             # SPY is not "unavailable"
    assert p["portfolio"]["dollar_gain"] == 2518.0       # same as test F4
    assert p["portfolio"]["twr_pct"] is None and p["portfolio"]["distributions_received"] is None
    assert p["benchmark"]["twr_pct"] is None and p["difference_pct_points"] is None
    assert p["window"]["trading_days"] == 0
    assert any("fewer than 2 SPY trading days" in n for n in p["notes"])
    assert p["history_limited"] is True and p["limitations"]


def test_window_with_one_trading_day_keeps_dollar_gain(snap):
    p = PI.performance(snap, start=F.AS_OF)
    assert p["window"]["trading_days"] == 1
    assert p["portfolio"]["dollar_gain"] == 2518.0
    assert p["portfolio"]["twr_pct"] is None
    assert p["errors"] == [] and any("fewer than 2" in n for n in p["notes"])


def test_benchmark_truly_missing_is_an_error(snap):
    s = _spy_closes_before(snap, "0000")                 # no SPY closes at all
    p = PI.performance(s)
    assert p["errors"] == ["benchmark SPY closes unavailable"]
    assert p["portfolio"] is None


def test_etf_category_labelled_pct_of_etf_value(snap):        # amendment A-2026-12-20-1
    from stocklens import portfolio_intel_text as T
    a = PI.allocation(snap)
    assert a["sources"]["by_etf_category"].startswith("calculated (% of ETF value")
    etf_pct = a["by_asset_type"]["etf"]
    for cat, pct in a["by_etf_category"].items():                # share of ETF value, not portfolio
        assert pct > 0 and pct <= 100
    assert sum(a["by_etf_category"].values()) == pytest.approx(100.0, abs=0.01) != etf_pct
    text = T.render(PI.compose(snap, lookback="1y", generated_at_utc="2026-06-30T20:00:00Z"))
    assert "By ETF category (% of ETF value)" in text
