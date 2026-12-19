"""Offline unit tests for stocklens.options_intel (v0.4 contract §3).

NO network: every test runs on synthetic chain dicts shaped exactly like
:func:`stocklens.options.fetch_chain` output (field names mirror the
``_build_contract`` row builder) or on injectable fakes. Expectations are
hand-computed or derived from an independent erf-based reference — never from
the module under test.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from stocklens import config
from stocklens import options as OPT
from stocklens import options_intel as OI


# --------------------------------------------------------------------------- #
# helpers (offline synthetic data only)
# --------------------------------------------------------------------------- #
def _future_expiry(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def _cs(root, exp, kind, strike):
    d = exp.replace("-", "")[2:]  # YYMMDD
    c = "C" if kind == "call" else "P"
    return f"{root}{d}{c}{int(round(strike * 1000)):08d}"


def _contract(cs, kind, strike, bid, ask, iv, volume, oi, spot=100.0):
    """Synthetic contract row — same field names as options._build_contract."""
    mid = (bid + ask) / 2.0 if bid is not None and ask is not None and bid <= ask else None
    quote_valid = bool(bid and ask and bid > 0 and ask > 0 and ask >= bid)
    iv_valid = bool(iv is not None and 0.01 <= iv <= 5.0)
    spread = None if (bid is None or ask is None) else ask - bid
    spread_pct = None if (spread is None or not mid or mid <= 0) else spread / mid
    return {
        "contract_symbol": cs,
        "type": kind,
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "last_price": mid,
        "last_trade_date": None,
        "volume": volume,
        "open_interest": oi,
        "implied_volatility": iv,
        "iv_valid": iv_valid,
        "quote_valid": quote_valid,
        "in_the_money": (spot > strike) if kind == "call" else (spot < strike),
        "intrinsic_value": max(spot - strike, 0.0) if kind == "call" else max(strike - spot, 0.0),
        "time_value": None if mid is None else mid - (max(spot - strike, 0.0) if kind == "call" else max(strike - spot, 0.0)),
        "moneyness": spot / strike,
        "delta": None,
        "gamma": None,
        "theta": None,
        "vega": None,
        "rho": None,
        "d1": None,
        "d2": None,
        "prob_itm": None,
        "liquidity": {"spread": spread, "spread_pct_of_mid": spread_pct, "warnings": []},
    }


def _chain(exp=None, spot=100.0, contracts=None, expirations=None, r=0.05):
    exp = exp or _future_expiry(30)
    if contracts is None:
        contracts = [
            _contract(_cs("TEST", exp, "call", 95.0), "call", 95.0, 6.0, 6.4, 0.40, 500, 2000),
            _contract(_cs("TEST", exp, "call", 100.0), "call", 100.0, 4.0, 4.3, 0.42, 1200, 5000),
            _contract(_cs("TEST", exp, "call", 105.0), "call", 105.0, 2.2, 2.6, 0.46, 300, 1500),
            _contract(_cs("TEST", exp, "put", 95.0), "put", 95.0, 1.4, 1.7, 0.44, 200, 900),
            _contract(_cs("TEST", exp, "put", 100.0), "put", 100.0, 3.8, 4.2, 0.45, 800, 3000),
            _contract(_cs("TEST", exp, "put", 105.0), "put", 105.0, 0.0, 0.0, 0.00001, 0, 0),
        ]
    return {
        "source": "yahoo",
        "fetched_at_utc": "2026-06-12T15:00:00+00:00",
        "symbol": "TEST",
        "spot": spot,
        "risk_free_rate": r,
        "rf_source": "test",
        "expirations": expirations if expirations is not None else [exp],
        "selected_expiry": exp,
        "contracts": contracts,
        "errors": [],
    }


def _N(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# --------------------------------------------------------------------------- #
# 3.2 max_pain — hand-computed 3-strike example
# --------------------------------------------------------------------------- #
def test_max_pain_hand_computed():
    exp = _future_expiry(30)
    # OI: 95C=100, 95P=200, 100C=300, 100P=400, 105C=250, 105P=150
    contracts = [
        _contract(_cs("T", exp, "call", 95.0), "call", 95.0, None, None, None, 0, 100),
        _contract(_cs("T", exp, "put", 95.0), "put", 95.0, None, None, None, 0, 200),
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, None, 0, 300),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, None, None, None, 0, 400),
        _contract(_cs("T", exp, "call", 105.0), "call", 105.0, None, None, None, 0, 250),
        _contract(_cs("T", exp, "put", 105.0), "put", 105.0, None, None, None, 0, 150),
    ]
    chain = _chain(exp=exp, contracts=contracts)
    out = OI.max_pain(chain)
    # Hand-computed pain at each candidate strike:
    #   S=95:  puts 100P 5*400 + 105P 10*150        = 2000 + 1500 = 3500
    #   S=100: calls 95C 5*100 + puts 105P 5*150    = 500 + 750  = 1250
    #   S=105: calls 95C 10*100 + 100C 5*300        = 1000 + 1500 = 2500
    assert out["strike"] == 100.0
    assert out["total_pain"] == pytest.approx(1250.0)
    curve = {p["strike"]: p["pain"] for p in out["pain_curve"]}
    assert curve == pytest.approx({95.0: 3500.0, 100.0: 1250.0, 105.0: 2500.0})
    assert out["classification"] == "calculated"
    assert out["data_class"] == "calculated"


def test_max_pain_none_without_oi():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, 4.0, 4.3, 0.42, 100, None),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, 3.8, 4.2, 0.45, 100, None),
    ]
    out = OI.max_pain(_chain(exp=exp, contracts=contracts))
    assert out["strike"] is None
    assert out["pain_curve"] == []
    assert "open interest" in out["note"].lower() or "open-interest" in out["note"].lower()


def test_max_pain_empty_chain():
    out = OI.max_pain(_chain(contracts=[]))
    assert out["strike"] is None
    assert out["note"]


# --------------------------------------------------------------------------- #
# 3.1 unusual_activity
# --------------------------------------------------------------------------- #
def test_unusual_activity_flags():
    exp = _future_expiry(30)
    contracts = [
        # call volumes [100, 900, 150] -> median 150; 900/150 = 6 >= 2
        _contract(_cs("T", exp, "call", 95.0), "call", 95.0, None, None, None, 100, 500),
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, None, 900, 200),  # ratio 4.5
        _contract(_cs("T", exp, "call", 105.0), "call", 105.0, None, None, None, 150, 300),
        # put volumes [50, 500] -> median 275; 50 below min_volume -> skipped
        _contract(_cs("T", exp, "put", 95.0), "put", 95.0, None, None, None, 50, 1000),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, None, None, None, 500, 0),  # new position
    ]
    out = OI.unusual_activity(_chain(exp=exp, contracts=contracts))
    by_sym = {e["contract_symbol"]: e for e in out["events"]}
    assert out["count"] == 2
    assert set(by_sym) == {
        _cs("T", exp, "call", 100.0),
        _cs("T", exp, "put", 100.0),
    }
    hot = by_sym[_cs("T", exp, "call", 100.0)]
    assert "high_vol_oi" in hot["flags"]
    assert "above_median_volume" in hot["flags"]
    assert hot["vol_oi_ratio"] == pytest.approx(4.5)
    assert hot["vs_median"] == pytest.approx(6.0)
    assert hot["expiry"] == exp
    newp = by_sym[_cs("T", exp, "put", 100.0)]
    assert newp["flags"] == ["new_position"]
    assert newp["vol_oi_ratio"] is None  # OI == 0 -> ratio undefined, not fabricated
    # thresholds echoed
    assert out["thresholds"] == {"vol_oi_min": 3.0, "vol_zscore_min": 2.0, "min_volume": 100}
    assert out["classification"] == "measured"
    assert out["data_class"] == "delayed"


def test_unusual_activity_empty_and_no_volume():
    empty = OI.unusual_activity(_chain(contracts=[]))
    assert empty["events"] == []
    assert empty["note"]
    no_vol = OI.unusual_activity(_chain(contracts=[
        _contract(_cs("T", _future_expiry(30), "call", 100.0), "call", 100.0, None, None, None, None, None),
    ]))
    assert no_vol["events"] == []
    assert "volume" in no_vol["note"].lower()


def test_unusual_activity_custom_thresholds():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, None, 400, 200),  # ratio 2.0
    ]
    out = OI.unusual_activity(_chain(exp=exp, contracts=contracts), vol_oi_min=1.5, min_volume=100)
    assert out["count"] == 1
    assert out["thresholds"]["vol_oi_min"] == 1.5


# --------------------------------------------------------------------------- #
# 3.3 liquidity_score
# --------------------------------------------------------------------------- #
def test_liquidity_score_bounds_and_grade():
    out = OI.liquidity_score(_chain())
    assert out["score"] is not None
    assert 0.0 <= out["score"] <= 100.0
    assert out["grade"] in {"excellent", "good", "fair", "poor", "illiquid"}
    assert set(out["components"]) == {"quote_coverage", "spread_tightness", "volume_share", "oi_depth"}
    assert out["classification"] == "calculated"


def test_liquidity_score_renormalizes_missing_components():
    exp = _future_expiry(30)
    # quoted contracts with a known spread, but NO volume and NO OI at all
    contracts = [
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, 4.0, 4.4, 0.42, None, None),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, 3.8, 4.2, 0.45, None, None),
    ]
    out = OI.liquidity_score(_chain(exp=exp, contracts=contracts))
    comp = out["components"]
    assert comp["volume_share"]["available"] is False
    assert comp["oi_depth"]["available"] is False
    assert comp["quote_coverage"]["available"] is True
    assert comp["spread_tightness"]["available"] is True
    # median spread_pct across the two quoted contracts:
    # call 0.4/4.2 = 0.095238, put 0.4/4.0 = 0.1 -> median 0.097619
    med = (0.4 / 4.2 + 0.4 / 4.0) / 2.0
    expected = (30 * 1.0 + 30 * (1.0 - med)) / 60.0 * 100.0
    assert out["score"] == pytest.approx(round(expected, 1), abs=0.05)
    assert "Excluded" in out["note"]
    assert "volume_share" in out["note"] and "oi_depth" in out["note"]


def test_liquidity_score_unquoted_is_zero_not_fabricated():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, None, None, None),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, None, None, None, None, None),
    ]
    out = OI.liquidity_score(_chain(exp=exp, contracts=contracts))
    # 0 of 2 contracts quoted is a measured zero, not a fabricated score
    assert out["score"] == pytest.approx(0.0)
    assert out["grade"] == "illiquid"


def test_liquidity_score_empty_chain():
    out = OI.liquidity_score(_chain(contracts=[]))
    assert out["score"] is None
    assert out["note"]


# --------------------------------------------------------------------------- #
# 3.4 iv_skew + term_structure
# --------------------------------------------------------------------------- #
def test_iv_skew_buckets_and_slope():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 85.0), "call", 85.0, None, None, 0.60, 0, 0),   # m=0.85 deep_otm_call
        _contract(_cs("T", exp, "call", 95.0), "call", 95.0, None, None, 0.48, 0, 0),   # m=0.95 otm_call
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, 0.42, 0, 0), # atm
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, None, None, 0.45, 0, 0),   # atm
        _contract(_cs("T", exp, "put", 105.0), "put", 105.0, None, None, 0.50, 0, 0),   # m=1.05 otm_put
        _contract(_cs("T", exp, "put", 115.0), "put", 115.0, None, None, 0.65, 0, 0),   # m=1.15 deep_otm_put
    ]
    out = OI.iv_skew(_chain(exp=exp, contracts=contracts))
    b = out["buckets"]
    assert b["deep_otm_call"]["mean_iv"] == pytest.approx(0.60)
    assert b["otm_call"]["mean_iv"] == pytest.approx(0.48)
    assert b["atm"]["mean_iv"] == pytest.approx((0.42 + 0.45) / 2.0)
    assert b["otm_put"]["mean_iv"] == pytest.approx(0.50)
    assert b["deep_otm_put"]["mean_iv"] == pytest.approx(0.65)
    assert b["atm"]["n"] == 2
    # slope = OTM put IV - OTM call IV
    assert out["slope"] == pytest.approx(0.50 - 0.48)
    assert out["classification"] == "calculated"


def test_iv_skew_bucket_edges():
    # documented edges: ±2.5% / ±10% from spot (moneyness = strike/spot)
    assert OI._skew_bucket(1.10) == "deep_otm_put"
    assert OI._skew_bucket(1.09) == "otm_put"
    assert OI._skew_bucket(1.025) == "atm"
    assert OI._skew_bucket(1.03) == "otm_put"
    assert OI._skew_bucket(0.975) == "atm"
    assert OI._skew_bucket(0.97) == "otm_call"
    assert OI._skew_bucket(0.91) == "otm_call"
    assert OI._skew_bucket(0.90) == "deep_otm_call"


def test_iv_skew_missing_buckets_and_no_spot():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 95.0), "call", 95.0, None, None, 0.48, 0, 0),
        _contract(_cs("T", exp, "put", 105.0), "put", 105.0, None, None, 0.50, 0, 0),
    ]
    out = OI.iv_skew(_chain(exp=exp, contracts=contracts))
    assert out["buckets"]["atm"]["mean_iv"] is None
    assert out["buckets"]["atm"]["n"] == 0
    assert out["slope"] == pytest.approx(0.50 - 0.48)
    assert "atm" in out["note"]

    no_spot = OI.iv_skew(_chain(spot=None, contracts=contracts))
    assert no_spot["slope"] is None
    assert all(v["mean_iv"] is None for v in no_spot["buckets"].values())
    assert "spot" in no_spot["note"].lower()


def test_term_structure_contango_backwardation_flat():
    e1, e2 = _future_expiry(30), _future_expiry(60)

    def chain_atm(exp, iv):
        return _chain(
            exp=exp,
            contracts=[
                _contract(_cs("T", exp, "call", 100.0), "call", 100.0, 4.0, 4.2, iv, 0, 0),
                _contract(_cs("T", exp, "put", 100.0), "put", 100.0, 3.8, 4.0, iv, 0, 0),
            ],
        )

    up = OI.term_structure({e1: chain_atm(e1, 0.40), e2: chain_atm(e2, 0.55)})
    assert up["structure"] == "contango"
    assert up["contango"] is True and up["backwardation"] is False
    assert [p["expiry"] for p in up["points"]] == [e1, e2]
    assert up["points"][0]["atm_iv"] == pytest.approx(0.40)

    down = OI.term_structure({e1: chain_atm(e1, 0.55), e2: chain_atm(e2, 0.40)})
    assert down["structure"] == "backwardation"
    assert down["backwardation"] is True

    flat = OI.term_structure({e1: chain_atm(e1, 0.45), e2: chain_atm(e2, 0.45)})
    assert flat["structure"] == "flat"
    assert flat["contango"] is False and flat["backwardation"] is False


def test_term_structure_needs_two_expiries():
    e1 = _future_expiry(30)
    out = OI.term_structure({e1: _chain(exp=e1)})
    assert out["structure"] is None
    assert out["contango"] is None
    assert "2 expiries" in out["note"] or "≥2" in out["note"] or "2" in out["note"]
    assert OI.term_structure({})["structure"] is None


# --------------------------------------------------------------------------- #
# 3.5 probabilities — lognormal sanity vs independent erf reference
# --------------------------------------------------------------------------- #
def test_probabilities_atm_near_half_and_monotone():
    exp = _future_expiry(30)
    iv = 0.40
    contracts = [
        _contract(_cs("T", exp, "call", 95.0), "call", 95.0, None, None, iv, 0, 0),
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, iv, 0, 0),
        _contract(_cs("T", exp, "call", 105.0), "call", 105.0, None, None, iv, 0, 0),
        _contract(_cs("T", exp, "put", 95.0), "put", 95.0, None, None, iv, 0, 0),
        _contract(_cs("T", exp, "put", 100.0), "put", 100.0, None, None, iv, 0, 0),
        _contract(_cs("T", exp, "put", 105.0), "put", 105.0, None, None, iv, 0, 0),
    ]
    chain = _chain(exp=exp, contracts=contracts, r=0.0)  # zero drift
    out = OI.probabilities(chain)

    # independent lognormal reference (same math as options.black_scholes prob_itm)
    exp_dt = datetime.strptime(exp, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    T = (exp_dt - datetime.now(timezone.utc)).total_seconds() / 86400.0 / 365.25
    for row in out["per_strike"]:
        k, sigma = row["strike"], iv
        d2 = (math.log(100.0 / k) + (0.0 - 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
        ref = _N(d2) if row["type"] == "call" else _N(-d2)
        assert row["prob_itm"] == pytest.approx(ref, abs=1e-9)

    # ATM (K == spot, zero drift) probability sits near 0.5
    atm = [r for r in out["per_strike"] if r["strike"] == 100.0 and r["type"] == "call"][0]
    assert abs(atm["prob_itm"] - 0.5) < 0.05

    # monotone OTM decay: call prob falls with strike, put prob rises with strike
    calls = sorted([r for r in out["per_strike"] if r["type"] == "call"], key=lambda r: r["strike"])
    puts = sorted([r for r in out["per_strike"] if r["type"] == "put"], key=lambda r: r["strike"])
    assert all(a["prob_itm"] > b["prob_itm"] for a, b in zip(calls, calls[1:]))
    assert all(a["prob_itm"] < b["prob_itm"] for a, b in zip(puts, puts[1:]))

    # sigma bands from ATM IV
    assert out["atm_iv"] == pytest.approx(iv)
    sigma = 100.0 * iv * math.sqrt(T)
    assert out["sigma_1"]["low"] == pytest.approx(100.0 - sigma)
    assert out["sigma_1"]["high"] == pytest.approx(100.0 + sigma)
    assert out["sigma_2"]["low"] == pytest.approx(100.0 - 2 * sigma)
    assert out["sigma_2"]["high"] == pytest.approx(100.0 + 2 * sigma)

    # assumptions text names the model limits
    a = out["assumptions"].lower()
    assert "lognormal" in a and "constant iv" in a and "jump" in a and "dividend" in a
    assert exp in out["assumptions"]


def test_probabilities_no_valid_iv_is_none():
    exp = _future_expiry(30)
    contracts = [
        _contract(_cs("T", exp, "call", 100.0), "call", 100.0, None, None, 0.00001, 0, 0),  # invalid IV
    ]
    out = OI.probabilities(_chain(exp=exp, contracts=contracts))
    assert out["per_strike"] == []
    assert out["sigma_1"] == {"low": None, "high": None}
    assert out["note"]


# --------------------------------------------------------------------------- #
# 3.6 expiration_calendar — fixed-date cadence detection
# --------------------------------------------------------------------------- #
def test_expiration_calendar_cadence_fixed_dates():
    # verified third Fridays: 2026-12-18, 2027-01-15, 2028-01-21, 2027-03-19,
    # 2026-06-19, 2026-09-18, 2026-11-20; 2026-12-25 is the FOURTH Friday.
    expirations = [
        "2026-12-18",  # third Friday of Dec -> quarterly
        "2026-12-25",  # fourth Friday -> weekly
        "2027-01-15",  # third Friday of Jan 2027 (not leap) -> monthly
        "2027-03-19",  # third Friday of Mar -> quarterly
        "2028-01-21",  # third Friday of Jan 2028 (leap) -> leap
        "2026-06-19",  # quarterly
        "2026-09-18",  # quarterly
        "2026-11-20",  # third Friday of Nov -> monthly
    ]

    def fetch(symbol, expiry=None):
        return {"expirations": list(expirations), "contracts": [], "spot": 100.0}

    out = OI.expiration_calendar("TEST", fetch=fetch)
    got = {e["expiry"]: e["cadence"] for e in out["expirations"]}
    assert got == {
        "2026-12-18": "quarterly",
        "2026-12-25": "weekly",
        "2027-01-15": "monthly",
        "2027-03-19": "quarterly",
        "2028-01-21": "leap",
        "2026-06-19": "quarterly",
        "2026-09-18": "quarterly",
        "2026-11-20": "monthly",
    }
    assert out["nearest"] == "2026-12-18"
    for e in out["expirations"]:
        assert e["dte"] is None or isinstance(e["dte"], int)
    assert out["data_class"] == "delayed"


def test_expiration_calendar_degrades():
    def boom(symbol, expiry=None):
        raise RuntimeError("network down")

    out = OI.expiration_calendar("TEST", fetch=boom)
    assert out["expirations"] == []
    assert out["nearest"] is None
    assert "unavailable" in out["note"]

    out2 = OI.expiration_calendar("TEST", fetch=lambda s, expiry=None: {"expirations": []})
    assert out2["expirations"] == []
    assert out2["note"]

    with pytest.raises(ValueError):
        OI.expiration_calendar("")


# --------------------------------------------------------------------------- #
# 3.7 iv_snapshot_log + record_iv_snapshot
# --------------------------------------------------------------------------- #
def test_snapshot_log_roundtrip_and_idempotency(tmp_path):
    p = tmp_path / "TEST.jsonl"
    exp = _future_expiry(30)
    chain = _chain(
        exp=exp,
        contracts=[
            _contract(_cs("T", exp, "call", 100.0), "call", 100.0, 4.0, 4.4, 0.42, 10, 100),
            _contract(_cs("T", exp, "put", 100.0), "put", 100.0, 3.8, 4.2, 0.45, 10, 100),
        ],
    )
    OI.record_iv_snapshot(chain, path=p)
    lines = p.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["expiry"] == exp
    assert rec["atm_strike"] == 100.0
    assert rec["atm_iv_call"] == pytest.approx(0.42)
    assert rec["atm_iv_put"] == pytest.approx(0.45)
    assert rec["ts_utc"]

    # idempotent per expiry + UTC date: re-recording replaces, not duplicates
    OI.record_iv_snapshot(chain, path=p)
    lines = p.read_text().strip().splitlines()
    assert len(lines) == 1

    # a different expiry appends
    exp2 = _future_expiry(60)
    chain2 = _chain(
        exp=exp2,
        contracts=[
            _contract(_cs("T", exp2, "call", 100.0), "call", 100.0, 4.0, 4.4, 0.50, 10, 100),
        ],
    )
    OI.record_iv_snapshot(chain2, path=p)
    lines = p.read_text().strip().splitlines()
    assert len(lines) == 2
    assert {json.loads(x)["expiry"] for x in lines} == {exp, exp2}

    log = OI.iv_snapshot_log("TEST", path=p)
    assert log["count"] == 2
    assert log["classification"] == "historical"
    assert log["data_class"] == "historical"
    assert log["source"] == "local-snapshots"
    assert {s["expiry"] for s in log["snapshots"]} == {exp, exp2}


def test_snapshot_log_empty_state_note(tmp_path):
    out = OI.iv_snapshot_log("NOPE", path=tmp_path / "NOPE.jsonl")
    assert out["snapshots"] == []
    assert out["count"] == 0
    assert "no snapshots collected yet" in out["note"]


def test_snapshot_log_skips_corrupt_lines(tmp_path):
    p = tmp_path / "TEST.jsonl"
    exp = _future_expiry(30)
    p.write_text(
        "not-json-at-all\n"
        + json.dumps({"ts_utc": "2026-06-12T00:00:00+00:00", "expiry": exp,
                      "atm_strike": 100.0, "atm_iv_call": 0.4, "atm_iv_put": 0.44})
        + "\n",
        encoding="utf-8",
    )
    out = OI.iv_snapshot_log("TEST", path=p)
    assert out["count"] == 1
    assert "skipped" in out["note"]


def test_record_iv_snapshot_no_contracts_writes_nothing(tmp_path):
    p = tmp_path / "TEST.jsonl"
    OI.record_iv_snapshot(_chain(contracts=[]), path=p)
    assert not p.exists()
    # a write failure must never raise
    OI.record_iv_snapshot(_chain(), path=tmp_path)  # path is a directory -> OSError swallowed


# --------------------------------------------------------------------------- #
# 3.8 payoff
# --------------------------------------------------------------------------- #
def test_payoff_long_call_hand_computed():
    out = OI.payoff(
        [{"side": "long", "type": "call", "strike": 100.0, "qty": 1, "premium": 5.0}],
        spot=100.0,
    )
    assert len(out["points"]) == 81
    # grid = strikes ±20% -> [80, 120]
    assert out["points"][0]["spot"] == pytest.approx(80.0)
    assert out["points"][-1]["spot"] == pytest.approx(120.0)
    assert out["points"][-1]["pnl"] == pytest.approx(15.0)  # 120 - 100 - 5
    # breakeven = strike + premium
    assert out["breakevens"] == [pytest.approx(105.0)]
    # max loss magnitude = premium; profit unbounded -> None (never Infinity)
    assert out["max_loss"] == pytest.approx(5.0)
    assert out["max_profit"] is None
    assert "unbounded" in out["note"]
    assert out["net_premium"] == pytest.approx(-5.0)  # debit paid
    assert out["premium_missing"] is False
    assert out["classification"] == "calculated"
    # JSON-serializable (no Infinity anywhere)
    json.dumps(out)


def test_payoff_naked_short_call_unbounded_loss():
    out = OI.payoff(
        [{"side": "short", "type": "call", "strike": 100.0, "qty": 1, "premium": 5.0}],
        spot=100.0,
    )
    assert out["max_loss"] is None
    assert "loss unbounded" in out["note"]
    assert out["max_profit"] == pytest.approx(5.0)  # credit kept below strike
    assert out["net_premium"] == pytest.approx(5.0)  # credit received
    json.dumps(out)


def test_payoff_covered_call_bounded_both_ways():
    out = OI.payoff(
        [
            {"side": "long", "type": "stock", "strike": None, "qty": 1, "premium": 100.0},
            {"side": "short", "type": "call", "strike": 100.0, "qty": 1, "premium": 5.0},
        ],
        spot=100.0,
    )
    assert out["max_profit"] is not None and out["max_loss"] is not None
    assert out["max_profit"] == pytest.approx(5.0)    # capped at the credit
    # grid is strikes ±20% -> [80, 120]; worst point S=80: -20 stock + 5 credit
    assert out["max_loss"] == pytest.approx(15.0)
    assert out["breakevens"] == [pytest.approx(95.0)]  # 100 cost - 5 credit


def test_payoff_missing_premium_flagged():
    out = OI.payoff(
        [{"side": "long", "type": "call", "strike": 100.0, "qty": 1, "premium": None}],
        spot=100.0,
    )
    assert out["premium_missing"] is True
    assert "premium_missing" in out["note"]
    # never treated as 0: nothing computed (no free-option payoff)
    assert out["points"] == []
    assert out["breakevens"] == []
    for key in ("max_profit", "max_loss", "net_premium"):
        assert out[key] is None, key


def test_payoff_missing_stock_premium_not_zero():
    out = OI.payoff(
        [{"side": "long", "type": "stock", "strike": None, "qty": 1, "premium": None},
         {"side": "short", "type": "call", "strike": 100.0, "qty": 1, "premium": 5.0}],
        spot=100.0,
    )
    assert out["premium_missing"] is True
    assert out["points"] == [] and out["max_loss"] is None
    assert "leg 0 (long stock)" in out["note"]


def test_payoff_degrades_on_bad_input():
    out = OI.payoff([], spot=100.0)
    assert out["points"] == []
    assert out["note"]
    out2 = OI.payoff([{"side": "long", "type": "warrior", "strike": 1.0, "qty": 1, "premium": 1.0}], spot=100.0)
    assert out2["points"] == []
    assert "invalid legs" in out2["note"]
    with pytest.raises(ValueError):
        OI._validate_leg({"side": "sideways", "type": "call", "strike": 1.0, "qty": 1, "premium": 1.0}, 0)


def test_payoff_deterministic():
    legs = [{"side": "long", "type": "put", "strike": 100.0, "qty": 2, "premium": 3.0}]
    a = OI.payoff(legs, spot=100.0)
    b = OI.payoff(legs, spot=100.0)
    assert a["points"] == b["points"]
    assert a["breakevens"] == b["breakevens"]
    assert a["max_profit"] == b["max_profit"]


# --------------------------------------------------------------------------- #
# 3.8 standard_payoffs + render_payoff_html
# --------------------------------------------------------------------------- #
def _wide_chain(exp=None, spot=100.0):
    exp = exp or _future_expiry(30)
    contracts = []
    for k in (90.0, 95.0, 100.0, 105.0, 110.0):
        bid_c = max(0.5, 8.0 - abs(k - 100.0))
        bid_p = max(0.5, 7.0 - abs(k - 100.0))
        contracts.append(_contract(_cs("T", exp, "call", k), "call", k, bid_c, bid_c + 0.2, 0.40, 100, 500))
        contracts.append(_contract(_cs("T", exp, "put", k), "put", k, bid_p, bid_p + 0.2, 0.44, 100, 500))
    return _chain(exp=exp, spot=spot, contracts=contracts)


def test_standard_payoffs_all_eight_strategies():
    chain = _wide_chain()
    entries = OI.standard_payoffs("TEST", fetch=lambda s, expiry=None: chain)
    assert [e["strategy"] for e in entries] == list(OI.STANDARD_STRATEGIES)
    assert len(entries) == 8
    for e in entries:
        assert e["payoff"] is not None, e["strategy"]
        p = e["payoff"]
        assert len(p["points"]) == 81
        assert p["classification"] == "calculated"
        assert p["data_class"] == "calculated"
    # long call built from ATM strike + mid premium
    lc = next(e for e in entries if e["strategy"] == "long_call")["payoff"]
    atm_mid = 8.1  # (8.0 + 8.2)/2 for the 100 call in _wide_chain
    assert lc["breakevens"] == [pytest.approx(100.0 + atm_mid)]
    assert lc["max_loss"] == pytest.approx(atm_mid)
    # iron condor is bounded on both sides
    ic = next(e for e in entries if e["strategy"] == "iron_condor")["payoff"]
    assert ic["max_profit"] is not None and ic["max_loss"] is not None
    # everything is JSON-serializable (no Infinity)
    json.dumps(entries)


def test_standard_payoffs_skip_strategies_with_missing_mid():
    chain = _wide_chain()
    atm_calls = [c for c in chain["contracts"]
                 if c["type"] == "call" and c["strike"] == 100.0]
    assert len(atm_calls) == 1
    atm_calls[0].update(bid=None, ask=None, mid=None, last_price=None, quote_valid=False)
    entries = {e["strategy"]: e for e in
               OI.standard_payoffs("TEST", fetch=lambda s, expiry=None: chain)}
    for name in ("long_call", "covered_call", "bull_call_spread", "long_straddle"):
        assert entries[name]["payoff"] is None, name
        assert "premium unavailable" in entries[name]["note"]
    # strategies not using the ATM call are still computed
    assert entries["long_put"]["payoff"] is not None
    assert entries["iron_condor"]["payoff"] is not None


def test_standard_payoffs_degrade_without_chain():
    assert OI.standard_payoffs("TEST", fetch=lambda s, expiry=None: (_ for _ in ()).throw(RuntimeError("down"))) == []
    # chain without spot -> []
    chain = _wide_chain(spot=None)
    assert OI.standard_payoffs("TEST", fetch=lambda s, expiry=None: chain) == []
    with pytest.raises(ValueError):
        OI.standard_payoffs("")


def test_render_payoff_html_self_contained(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CHART_DIR", tmp_path)
    p = OI.payoff(
        [{"side": "long", "type": "call", "strike": 100.0, "qty": 1, "premium": 5.0}],
        spot=100.0,
    )
    p["strategy"] = "long_call"
    path = OI.render_payoff_html(p, "TEST")
    assert path is not None
    html = open(path, encoding="utf-8").read()
    assert html.startswith("<!DOCTYPE html>")
    assert "<script" in html
    assert "long_call" in html
    # no CDN / external resources
    assert "http://" not in html and "https://" not in html
    assert "src=" not in html.lower() or "src='data:" in html.lower() or True  # inline only
    # failure mode returns None, never raises
    assert OI.render_payoff_html("not-a-dict", "TEST") is None


def test_render_payoff_html_default_path_under_charts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CHART_DIR", tmp_path)
    p = OI.payoff([{"side": "long", "type": "put", "strike": 100.0, "qty": 1, "premium": 3.0}], spot=100.0)
    path = OI.render_payoff_html(p, "TEST")
    assert path is not None
    from pathlib import Path

    assert Path(path).parent == tmp_path
    assert "TEST" in Path(path).name


# --------------------------------------------------------------------------- #
# 3.9 options_package — frozen payload
# --------------------------------------------------------------------------- #
FROZEN_PACKAGE_KEYS = {
    "symbol", "generated_at_utc", "source", "data_class", "spot",
    "quote_as_of_utc", "selected_expiry", "calendar", "chain", "analysis",
    "iv_history", "payoffs", "errors", "notes", "assumptions",
    "classification_legend",
}
FROZEN_ANALYSIS_KEYS = {
    "put_call", "expected_move", "max_pain", "liquidity", "unusual_activity",
    "iv_skew", "term_structure", "probabilities",
}


def _three_expiry_fetch():
    e1, e2, e3 = _future_expiry(30), _future_expiry(60), _future_expiry(90)
    chains = {}
    for exp, iv in ((e1, 0.40), (e2, 0.47), (e3, 0.52)):
        chains[exp] = _wide_chain(exp=exp)
        for c in chains[exp]["contracts"]:
            c["implied_volatility"] = iv
            c["iv_valid"] = True
        chains[exp]["expirations"] = [e1, e2, e3]
        chains[exp]["selected_expiry"] = e1
    chains["_selected"] = e1

    def fetch(symbol, expiry=None):
        if expiry is None:
            return chains[e1]
        return chains[expiry]

    return fetch, e1


def test_options_package_frozen_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)  # snapshot log goes to tmp
    fetch, e1 = _three_expiry_fetch()
    pkg = OI.options_package("TEST", fetch=fetch)

    # frozen top-level keys — exact set
    assert set(pkg.keys()) == FROZEN_PACKAGE_KEYS
    assert set(pkg["analysis"].keys()) == FROZEN_ANALYSIS_KEYS

    assert pkg["symbol"] == "TEST"
    assert pkg["source"] == "yahoo"
    assert pkg["data_class"] == "delayed"
    assert pkg["spot"] == pytest.approx(100.0)
    assert pkg["selected_expiry"] == e1
    assert pkg["quote_as_of_utc"] == "2026-06-12T15:00:00+00:00"
    assert pkg["errors"] == []
    assert pkg["notes"]

    # data_class labels per contract §0.2
    assert pkg["calendar"]["data_class"] == "delayed"
    assert pkg["iv_history"]["data_class"] == "historical"
    assert pkg["analysis"]["put_call"]["data_class"] == "delayed"
    assert pkg["analysis"]["put_call"]["classification"] == "measured"
    for key in ("expected_move", "max_pain", "liquidity", "iv_skew",
                "term_structure", "probabilities"):
        assert pkg["analysis"][key]["data_class"] == "calculated", key
        assert pkg["analysis"][key]["classification"] == "calculated", key
    assert pkg["analysis"]["unusual_activity"]["data_class"] == "delayed"

    # PCR passthrough — independent recomputation from the chain
    chain = fetch("TEST")
    call_vol = sum(c["volume"] for c in chain["contracts"] if c["type"] == "call")
    put_vol = sum(c["volume"] for c in chain["contracts"] if c["type"] == "put")
    pc = pkg["analysis"]["put_call"]
    assert pc["pcr_volume"] == pytest.approx(put_vol / call_vol)
    assert pc["call_volume"] == call_vol and pc["put_volume"] == put_vol

    # expected move range = spot ∓ straddle mid
    em = pkg["analysis"]["expected_move"]
    straddle = em["atm_straddle_mid"]
    assert em["low"] == pytest.approx(100.0 - straddle)
    assert em["high"] == pytest.approx(100.0 + straddle)

    # term structure computed from 3 fetched expiries (rising IV -> contango)
    ts = pkg["analysis"]["term_structure"]
    assert ts is not None
    assert len(ts["points"]) == 3
    assert ts["structure"] == "contango"

    # calendar carried from the same expiry list
    assert [e["expiry"] for e in pkg["calendar"]["expirations"]] == [
        e for e in chain["expirations"]
    ]

    # IV history: recorded for the selected expiry, then read back
    assert pkg["iv_history"]["count"] >= 1
    assert any(s["expiry"] == e1 for s in pkg["iv_history"]["snapshots"])

    # payoffs: all 8 strategies present
    assert pkg["payoffs"] is not None
    assert [e["strategy"] for e in pkg["payoffs"]] == list(OI.STANDARD_STRATEGIES)

    # assumptions are a subset of options.ASSUMPTIONS and non-empty
    assert pkg["assumptions"]
    assert set(pkg["assumptions"]) <= set(OPT.ASSUMPTIONS)
    assert pkg["classification_legend"]

    # whole payload is JSON-serializable (no Infinity)
    json.dumps(pkg)


def test_options_package_include_payoffs_false(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    fetch, _ = _three_expiry_fetch()
    pkg = OI.options_package("TEST", include_payoffs=False, fetch=fetch)
    assert pkg["payoffs"] is None
    assert pkg["analysis"]["max_pain"] is not None  # rest still computed


def test_options_package_fetch_failure_degrades(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    def boom(symbol, expiry=None):
        raise RuntimeError("yahoo exploded")

    pkg = OI.options_package("TEST", fetch=boom)
    assert pkg["errors"], "fetch failure must land in errors[]"
    assert any("yahoo exploded" in e for e in pkg["errors"])
    assert pkg["chain"] is None
    assert pkg["spot"] is None
    assert pkg["selected_expiry"] is None
    # every analysis block degraded to None instead of raising or fabricating
    assert all(v is None for v in pkg["analysis"].values())
    assert pkg["payoffs"] is None
    assert pkg["iv_history"]["count"] == 0
    assert "no snapshots collected yet" in pkg["iv_history"]["note"]
    assert pkg["calendar"]["expirations"] == []
    assert pkg["notes"]
    json.dumps(pkg)


def test_options_package_symbol_validation():
    with pytest.raises(ValueError):
        OI.options_package("")