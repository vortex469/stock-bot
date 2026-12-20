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
        expect = 75.7884 if key == "by_etf_category" else 100.0   # ETF categories: ETFs only
        assert total == approx(expect, abs_=0.01), key
    assert sum(r["weight_pct"] for r in a["by_holding"]) == approx(100.0, abs_=0.01)
    assert a["by_asset_type"] == {"equity": approx(24.2116), "etf": approx(75.7884),
                                  "unknown": 0.0}
    assert a["by_etf_category"] == {"Large Value": approx(45.2696),
                                    "Derivative Income": approx(30.5188)}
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
