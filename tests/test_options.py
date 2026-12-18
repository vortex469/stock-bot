"""Offline tests for stocklens.options (Black-Scholes, IV validation,
liquidity flags, chain analysis, report). One network-marked live test at the
bottom (deselected by default via pytest.ini addopts).

All Black-Scholes references are computed INDEPENDENTLY in-test from
math.erf closed forms — no shared code with the module under test.
"""
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from stocklens import options as OPT


# --------------------------------------------------------------------------- #
# helpers: independent erf-based reference implementation
# --------------------------------------------------------------------------- #
def _N(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _phi(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _ref_bs(S, K, T, r, sigma, kind):
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    df = math.exp(-r * T)
    if kind == "call":
        price = S * _N(d1) - K * df * _N(d2)
        delta = _N(d1)
        theta = (-S * _phi(d1) * sigma / (2.0 * sqT) - r * K * df * _N(d2)) / 365.0
        rho = K * T * df * _N(d2)
        prob = _N(d2)
    else:
        price = K * df * _N(-d2) - S * _N(-d1)
        delta = _N(d1) - 1.0
        theta = (-S * _phi(d1) * sigma / (2.0 * sqT) + r * K * df * _N(-d2)) / 365.0
        rho = -K * T * df * _N(-d2)
        prob = _N(-d2)
    return {
        "price": price,
        "delta": delta,
        "gamma": _phi(d1) / (S * sigma * sqT),
        "theta": theta,
        "vega": S * _phi(d1) * sqT * 0.01,
        "rho": rho,
        "d1": d1,
        "d2": d2,
        "prob_itm": prob,
    }


@pytest.fixture(autouse=True)
def _clean_rf(monkeypatch):
    """Deterministic risk-free handling: clear the 1h cache, set env override."""
    OPT._RF_CACHE.clear()
    monkeypatch.setenv("STOCKLENS_RISK_FREE", "0.05")
    yield
    OPT._RF_CACHE.clear()


def _future_expiry(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def _cs(root, exp, kind, strike):
    d = exp.replace("-", "")[2:]  # YYMMDD
    c = "C" if kind == "call" else "P"
    return f"{root}{d}{c}{int(round(strike * 1000)):08d}"


# --------------------------------------------------------------------------- #
# Black-Scholes
# --------------------------------------------------------------------------- #
def test_black_scholes_call_matches_erf_reference():
    S, K, T, r, sigma = 100.0, 100.0, 1.0, 0.05, 0.2
    ref = _ref_bs(S, K, T, r, sigma, "call")
    got = OPT.black_scholes(S, K, T, r, sigma, "call")
    for key in ("price", "delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm"):
        assert got[key] == pytest.approx(ref[key], abs=1e-12), key
    # textbook sanity: ATM 1y 5% 20% vol call trades around 10.45
    assert got["price"] == pytest.approx(10.4506, abs=1e-3)
    # delta of this ATM call is N(d1) with d1 = 0.35 -> ~0.6368
    assert got["delta"] == pytest.approx(_N(0.35), abs=1e-9)
    assert 0.0 < got["delta"] < 1.0
    assert got["theta"] < 0.0  # per-day theta of a long call decays
    assert got["vega"] > 0.0
    assert got["prob_itm"] == pytest.approx(_N(0.15), abs=1e-9)


def test_black_scholes_put_matches_erf_reference():
    S, K, T, r, sigma = 100.0, 110.0, 0.5, 0.03, 0.45
    ref = _ref_bs(S, K, T, r, sigma, "put")
    got = OPT.black_scholes(S, K, T, r, sigma, "put")
    for key in ("price", "delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm"):
        assert got[key] == pytest.approx(ref[key], abs=1e-12), key
    assert -1.0 <= got["delta"] <= 0.0


def test_black_scholes_put_call_parity():
    S, K, T, r, sigma = 87.5, 95.0, 0.75, 0.042, 0.6
    c = OPT.black_scholes(S, K, T, r, sigma, "call")["price"]
    p = OPT.black_scholes(S, K, T, r, sigma, "put")["price"]
    assert c - p == pytest.approx(S - K * math.exp(-r * T), abs=1e-9)


def test_black_scholes_at_the_forward_call_delta_is_n_d1():
    # at-the-forward: S = K * e^{rT}; delta must equal N(d1) exactly
    S, K, T, r, sigma = 100.0, 100.0, 1.0, 0.05, 0.2
    S_fwd = K * math.exp(r * T)
    got = OPT.black_scholes(S_fwd, K, T, r, sigma, "call")
    ref = _ref_bs(S_fwd, K, T, r, sigma, "call")
    assert got["delta"] == pytest.approx(_N(ref["d1"]), abs=1e-12)
    assert got["d1"] == pytest.approx(ref["d1"], abs=1e-12)
    put = OPT.black_scholes(S_fwd, K, T, r, sigma, "put")
    assert put["delta"] == pytest.approx(_N(ref["d1"]) - 1.0, abs=1e-12)


def test_black_scholes_greeks_consistency_gamma_same_for_call_put():
    S, K, T, r, sigma = 102.0, 98.0, 0.4, 0.02, 0.3
    c = OPT.black_scholes(S, K, T, r, sigma, "call")
    p = OPT.black_scholes(S, K, T, r, sigma, "put")
    assert c["gamma"] == pytest.approx(p["gamma"], abs=1e-12)
    assert c["vega"] == pytest.approx(p["vega"], abs=1e-12)
    # theta_call - theta_put = -r * (K e^{-rT}) ... parity derivative check:
    # C - P = S - K e^{-rT}  =>  dTheta_C - dTheta_P = -r*K*e^{-rT} (annual)
    assert (c["theta"] - p["theta"]) * 365.0 == pytest.approx(
        -r * K * math.exp(-r * T), abs=1e-9
    )


def test_black_scholes_delta_05793_reference_case():
    # delta ≈ 0.5793 = N(0.2): S=K=100, T=1, sigma=0.2, r=0.02 -> d1 = 0.2 exactly
    got = OPT.black_scholes(100.0, 100.0, 1.0, 0.02, 0.2, "call")
    assert got["delta"] == pytest.approx(0.5793, abs=1e-3)
    ref = _ref_bs(100.0, 100.0, 1.0, 0.02, 0.2, "call")
    assert got["price"] == pytest.approx(ref["price"], abs=1e-12)


def test_black_scholes_rejects_bad_inputs():
    with pytest.raises(ValueError):
        OPT.black_scholes(100, 100, 0, 0.05, 0.2, "call")
    with pytest.raises(ValueError):
        OPT.black_scholes(100, 100, 1, 0.05, 0.0, "call")
    with pytest.raises(ValueError):
        OPT.black_scholes(-1, 100, 1, 0.05, 0.2, "call")
    with pytest.raises(ValueError):
        OPT.black_scholes(100, 100, 1, 0.05, 0.2, "strangle")


def test_black_scholes_payload_carries_source_and_timestamp():
    got = OPT.black_scholes(100, 100, 1, 0.05, 0.2, "call")
    assert got["source"] == "computed"
    assert got["fetched_at_utc"]


# --------------------------------------------------------------------------- #
# risk-free rate
# --------------------------------------------------------------------------- #
def test_risk_free_env_override(monkeypatch):
    monkeypatch.setenv("STOCKLENS_RISK_FREE", "0.0425")
    rate, src = OPT.get_risk_free_rate()
    assert rate == pytest.approx(0.0425)
    assert "STOCKLENS_RISK_FREE" in src


def test_risk_free_yahoo_irx_and_cache(monkeypatch):
    monkeypatch.delenv("STOCKLENS_RISK_FREE", raising=False)
    import yfinance

    calls = {"n": 0}

    class FakeTicker:
        def __init__(self, symbol):
            calls["n"] += 1
            assert symbol == "^IRX"
            self.fast_info = {"last_price": 4.31}

    monkeypatch.setattr(yfinance, "Ticker", FakeTicker)
    rate, src = OPT.get_risk_free_rate()
    assert rate == pytest.approx(0.0431)
    assert src == "yahoo:^IRX"
    OPT.get_risk_free_rate()  # second call must hit the 1h cache
    assert calls["n"] == 1


def test_risk_free_fallback_default_with_warning(monkeypatch):
    monkeypatch.delenv("STOCKLENS_RISK_FREE", raising=False)
    import yfinance

    def boom(symbol):
        raise RuntimeError("network down")

    monkeypatch.setattr(yfinance, "Ticker", boom)
    rate, src = OPT.get_risk_free_rate()
    assert rate == 0.04
    assert "assumed" in src and "STOCKLENS_RISK_FREE" in src


# --------------------------------------------------------------------------- #
# fetch_chain against a fake yfinance (offline)
# --------------------------------------------------------------------------- #
class FakeOptionChain:
    def __init__(self, calls, puts, underlying):
        self.calls = calls
        self.puts = puts
        self.underlying = underlying


class FakeTicker:
    expirations = ()
    chains = {}
    spot = 100.0

    def __init__(self, symbol):
        self.symbol = symbol

    @property
    def options(self):
        return self.expirations

    @property
    def fast_info(self):
        return {"last_price": self.spot}

    def option_chain(self, date=None):
        return self.chains.get(date, FakeOptionChain(None, None, {}))


def _fake_env(monkeypatch, chains, expirations, spot=100.0):
    import yfinance

    class T(FakeTicker):
        pass

    T.expirations = expirations
    T.chains = chains
    T.spot = spot
    monkeypatch.setattr(yfinance, "Ticker", T)
    return T


def _row(cs, kind, strike, bid, ask, iv, volume=10, oi=100, last=5.0):
    return {
        "contractSymbol": cs,
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "lastPrice": last,
        "lastTradeDate": pd.Timestamp("2026-06-12 14:30", tz="UTC"),
        "volume": volume,
        "openInterest": oi,
        "impliedVolatility": iv,
    }


def test_fetch_chain_structure_and_greeks(monkeypatch):
    exp = _future_expiry(30)
    calls = pd.DataFrame(
        [
            _row(_cs("TEST", exp, "call", 100.0), "call", 100.0, 5.0, 5.5, 0.45),
            _row(_cs("TEST", exp, "call", 110.0), "call", 110.0, 1.5, 1.8, 0.50),
        ]
    )
    puts = pd.DataFrame(
        [_row(_cs("TEST", exp, "put", 100.0), "put", 100.0, 4.8, 5.3, 0.47)]
    )
    _fake_env(monkeypatch, {exp: FakeOptionChain(calls, puts, {"regularMarketPrice": 100.0})}, (exp,))

    chain = OPT.fetch_chain("TEST")
    assert chain["source"] == "yahoo"
    assert chain["fetched_at_utc"]
    assert chain["symbol"] == "TEST"
    assert chain["spot"] == pytest.approx(100.0)
    assert chain["selected_expiry"] == exp
    assert chain["errors"] == []
    assert len(chain["contracts"]) == 3

    c = chain["contracts"][0]
    assert c["contract_symbol"] == _cs("TEST", exp, "call", 100.0)
    assert c["type"] == "call"
    assert c["mid"] == pytest.approx(5.25)
    assert c["quote_valid"] is True
    assert c["iv_valid"] is True
    assert c["in_the_money"] is False  # 100 strike call, spot 100 -> not ITM
    assert c["intrinsic_value"] == 0.0
    assert c["time_value"] == pytest.approx(5.25)
    assert c["moneyness"] == pytest.approx(1.0)
    # greeks must match the independent reference at the chain's T
    exp_dt = datetime.strptime(exp, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    T = (exp_dt - datetime.now(timezone.utc)).total_seconds() / 86400.0 / 365.25
    ref = _ref_bs(100.0, 100.0, T, 0.05, 0.45, "call")
    for key in ("delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm"):
        assert c[key] == pytest.approx(ref[key], rel=1e-6), key
    assert c["liquidity"]["spread"] == pytest.approx(0.5)
    assert c["liquidity"]["spread_pct_of_mid"] == pytest.approx(0.5 / 5.25)
    assert c["liquidity"]["warnings"] == []


def test_fetch_chain_filters_garbage_iv(monkeypatch):
    exp = _future_expiry(30)
    calls = pd.DataFrame(
        [
            _row(_cs("TEST", exp, "call", 100.0), "call", 100.0, 5.0, 5.5, 0.00001),
            _row(_cs("TEST", exp, "call", 105.0), "call", 105.0, 3.0, 3.4, 12.0),
        ]
    )
    _fake_env(monkeypatch, {exp: FakeOptionChain(calls, None, {"regularMarketPrice": 100.0})}, (exp,))
    chain = OPT.fetch_chain("TEST")
    for c in chain["contracts"]:
        assert c["iv_valid"] is False
        for key in ("delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm"):
            assert c[key] is None, f"{c['contract_symbol']} {key}"


def test_fetch_chain_quote_and_liquidity_flags(monkeypatch):
    exp = _future_expiry(30)
    rows = [
        # zero bid/ask -> stale/missing quote, mid None
        _row(_cs("TEST", exp, "call", 90.0), "call", 90.0, 0.0, 0.0, 0.5, volume=0, oi=0),
        # crossed bid > ask -> mid None, quote invalid
        _row(_cs("TEST", exp, "call", 95.0), "call", 95.0, 6.0, 5.0, 0.5),
        # wide spread -> warning
        _row(_cs("TEST", exp, "call", 100.0), "call", 100.0, 1.0, 2.0, 0.5, volume=0, oi=0),
        # healthy quote, with activity
        _row(_cs("TEST", exp, "call", 105.0), "call", 105.0, 2.0, 2.1, 0.5, volume=5, oi=50),
    ]
    calls = pd.DataFrame(rows)
    _fake_env(monkeypatch, {exp: FakeOptionChain(calls, None, {"regularMarketPrice": 100.0})}, (exp,))
    chain = OPT.fetch_chain("TEST")
    by_strike = {c["strike"]: c for c in chain["contracts"]}

    zero = by_strike[90.0]
    assert zero["quote_valid"] is False
    assert zero["mid"] is None
    assert "stale/missing quote" in zero["liquidity"]["warnings"]
    assert "no reported activity" in zero["liquidity"]["warnings"]

    crossed = by_strike[95.0]
    assert crossed["quote_valid"] is False
    assert crossed["mid"] is None
    assert "stale/missing quote" in crossed["liquidity"]["warnings"]

    wide = by_strike[100.0]
    assert wide["quote_valid"] is True
    assert wide["mid"] == pytest.approx(1.5)
    assert "wide spread" in wide["liquidity"]["warnings"]
    assert "no reported activity" in wide["liquidity"]["warnings"]

    ok = by_strike[105.0]
    assert ok["quote_valid"] is True
    assert ok["liquidity"]["warnings"] == []


def test_fetch_chain_skips_expired_expiry(monkeypatch):
    past = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d")
    calls = pd.DataFrame([_row(_cs("TEST", past, "call", 100.0), "call", 100.0, 1.0, 1.1, 0.5)])
    _fake_env(monkeypatch, {past: FakeOptionChain(calls, None, {"regularMarketPrice": 100.0})}, (past,))
    chain = OPT.fetch_chain("TEST")
    assert chain["contracts"] == []
    assert any("expired" in e.lower() for e in chain["errors"])


def test_fetch_chain_falls_past_expired_today_expiry(monkeypatch):
    # Regression (LUNR live failure 2026-12-18): the nearest listed expiry is
    # TODAY — Yahoo still returns a non-empty frame, but T <= 0. fetch_chain
    # must fall through to the next expiry with data, not return an empty chain.
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    nxt = _future_expiry(7)
    today_calls = pd.DataFrame(
        [_row(_cs("TEST", today, "call", 100.0), "call", 100.0, 1.0, 1.1, 0.5)]
    )
    next_calls = pd.DataFrame(
        [_row(_cs("TEST", nxt, "call", 100.0), "call", 100.0, 5.0, 5.5, 0.45)]
    )
    _fake_env(
        monkeypatch,
        {
            today: FakeOptionChain(today_calls, None, {"regularMarketPrice": 100.0}),
            nxt: FakeOptionChain(next_calls, None, {"regularMarketPrice": 100.0}),
        },
        (today, nxt),
    )
    chain = OPT.fetch_chain("TEST")
    assert chain["selected_expiry"] == nxt
    assert len(chain["contracts"]) == 1
    assert chain["errors"] == []


def test_fetch_chain_selects_nearest_expiry_with_data(monkeypatch):
    exp1 = _future_expiry(7)
    exp2 = _future_expiry(30)
    empty = FakeOptionChain(pd.DataFrame(), pd.DataFrame(), {})
    data = FakeOptionChain(
        pd.DataFrame([_row(_cs("TEST", exp2, "call", 100.0), "call", 100.0, 5.0, 5.5, 0.45)]),
        None,
        {"regularMarketPrice": 100.0},
    )
    _fake_env(monkeypatch, {exp1: empty, exp2: data}, (exp1, exp2))
    chain = OPT.fetch_chain("TEST")
    assert chain["selected_expiry"] == exp2
    assert len(chain["contracts"]) == 1
    # spot falls back to fast_info when the chain quote lacks a price
    chain2 = OPT.fetch_chain("TEST")
    assert chain2["spot"] == pytest.approx(100.0)


def test_fetch_chain_missing_spot_is_none_not_fabricated(monkeypatch):
    exp = _future_expiry(30)
    calls = pd.DataFrame([_row(_cs("TEST", exp, "call", 100.0), "call", 100.0, 5.0, 5.5, 0.45)])

    class T(FakeTicker):
        expirations = (exp,)
        chains = {exp: FakeOptionChain(calls, None, {})}

        @property
        def fast_info(self):
            return {"last_price": None}

    import yfinance

    monkeypatch.setattr(yfinance, "Ticker", T)
    chain = OPT.fetch_chain("TEST")
    assert chain["spot"] is None
    assert any("spot" in e.lower() for e in chain["errors"])
    c = chain["contracts"][0]
    assert c["in_the_money"] is None
    assert c["intrinsic_value"] is None
    assert c["moneyness"] is None
    assert c["delta"] is None  # greeks not computable without spot


# --------------------------------------------------------------------------- #
# analyze_chain on synthetic chain dicts (no network)
# --------------------------------------------------------------------------- #
def _synthetic_contract(cs, kind, strike, bid, ask, iv, volume, oi, spot=100.0):
    mid = (bid + ask) / 2.0 if bid is not None and ask is not None and bid <= ask else None
    quote_valid = bool(bid and ask and bid > 0 and ask > 0 and ask >= bid)
    iv_valid = bool(iv is not None and 0.01 <= iv <= 5.0)
    spread = None if (bid is None or ask is None) else ask - bid
    spread_pct = None if (spread is None or not mid or mid <= 0) else spread / mid
    warnings = []
    if spread_pct is not None and spread_pct > 0.10:
        warnings.append("wide spread")
    if (volume or 0) == 0 and (oi or 0) == 0:
        warnings.append("no reported activity")
    if not quote_valid:
        warnings.append("stale/missing quote")
    greeks = {k: None for k in ("delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm")}
    if quote_valid and iv_valid:
        exp = cs[4:10]
        d = datetime(2000 + int(exp[:2]), int(exp[2:4]), int(exp[4:6]), tzinfo=timezone.utc)
        T = (d - datetime.now(timezone.utc)).total_seconds() / 86400.0 / 365.25
        if T > 0:
            try:
                greeks = {
                    k: v
                    for k, v in OPT.black_scholes(spot, strike, T, 0.05, iv, kind).items()
                    if k in greeks
                }
            except ValueError:
                pass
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
        **greeks,
        "liquidity": {"spread": spread, "spread_pct_of_mid": spread_pct, "warnings": warnings},
    }


def _synthetic_chain():
    exp = _future_expiry(30)
    d = exp.replace("-", "")[2:]
    contracts = [
        _synthetic_contract(f"TEST{d}C00095000", "call", 95.0, 6.0, 6.4, 0.40, 500, 2000),
        _synthetic_contract(f"TEST{d}C00100000", "call", 100.0, 4.0, 4.3, 0.42, 1200, 5000),
        _synthetic_contract(f"TEST{d}C00105000", "call", 105.0, 2.2, 2.6, 0.46, 300, 1500),
        _synthetic_contract(f"TEST{d}P00095000", "put", 95.0, 1.4, 1.7, 0.44, 200, 900),
        _synthetic_contract(f"TEST{d}P00100000", "put", 100.0, 3.8, 4.2, 0.45, 800, 3000),
        # garbage IV + stale quote: excluded from IV/greek stats, kept in totals
        _synthetic_contract(f"TEST{d}P00105000", "put", 105.0, 0.0, 0.0, 0.00001, 0, 0),
    ]
    return {
        "source": "yahoo",
        "fetched_at_utc": "2026-06-12T15:00:00+00:00",
        "symbol": "TEST",
        "spot": 100.0,
        "risk_free_rate": 0.05,
        "rf_source": "test",
        "expirations": [exp],
        "selected_expiry": exp,
        "contracts": contracts,
        "errors": [],
    }


def test_analyze_chain_totals_and_pcr():
    a = OPT.analyze_chain(_synthetic_chain())
    t = a["totals"]
    assert t["call_volume"] == 2000
    assert t["put_volume"] == 1000
    assert t["call_oi"] == 8500
    assert t["put_oi"] == 3900
    assert t["pcr_volume"] == pytest.approx(1000 / 2000, abs=1e-4)
    assert t["pcr_oi"] == pytest.approx(3900 / 8500, abs=1e-4)


def test_analyze_chain_pcr_none_when_no_calls():
    chain = _synthetic_chain()
    chain["contracts"] = [c for c in chain["contracts"] if c["type"] == "put"]
    a = OPT.analyze_chain(chain)
    assert a["totals"]["pcr_volume"] is None
    assert a["totals"]["pcr_oi"] is None
    assert any("pcr_volume" in w for w in a["warnings"])


def test_analyze_chain_expected_move_and_probabilities():
    chain = _synthetic_chain()
    a = OPT.analyze_chain(chain)
    em = a["expected_move"]
    assert em["atm_strike"] == 100.0  # closest to spot 100
    assert em["atm_straddle_mid"] == pytest.approx(4.15 + 4.0)  # (4.0+4.3)/2 + (3.8+4.2)/2
    assert em["pct_of_spot"] == pytest.approx(em["atm_straddle_mid"] / 100.0)
    assert em["iv_method_spot"] == pytest.approx((0.42 + 0.45) / 2.0)
    assert em["days_to_expiry"] is not None and em["days_to_expiry"] >= 29
    assert "expected move" in em["note"].lower()

    p = a["probabilities"]
    assert p["method"] == "lognormal with provider IV (see ASSUMPTIONS)"
    assert 0.0 < p["prob_above_atm_strike"] < 1.0
    assert 0.0 < p["prob_below_atm_strike"] < 1.0
    assert p["prob_above_atm_strike"] + p["prob_below_atm_strike"] == pytest.approx(1.0, abs=1e-9)


def test_analyze_chain_data_quality_and_liquidity():
    a = OPT.analyze_chain(_synthetic_chain())
    dq = a["data_quality"]
    assert dq["contracts_total"] == 6
    assert dq["quote_valid"] == 5
    assert dq["iv_valid"] == 5
    assert dq["stale_quote_pct"] == pytest.approx(100.0 / 6.0, abs=0.1)
    assert a["liquidity_warnings"], "expected at least one liquidity warning"
    assert any("wide spread" in w or "stale" in w or "activity" in w for w in a["liquidity_warnings"])


def test_analyze_chain_expiry_analysis():
    a = OPT.analyze_chain(_synthetic_chain())
    assert len(a["expiry_analysis"]) == 1
    row = a["expiry_analysis"][0]
    assert row["call_count"] == 3
    assert row["put_count"] == 3
    assert row["atm_iv"] == pytest.approx((0.42 + 0.45) / 2.0)
    assert row["dte"] is not None and row["dte"] >= 29


def test_analyze_chain_no_spot_degrades_gracefully():
    chain = _synthetic_chain()
    chain["spot"] = None
    a = OPT.analyze_chain(chain)
    assert a["expected_move"]["atm_strike"] is None
    assert a["expected_move"]["atm_straddle_mid"] is None
    assert a["probabilities"]["prob_above_atm_strike"] is None
    assert any("spot" in w.lower() for w in a["warnings"])
    # totals still computed
    assert a["totals"]["call_volume"] == 2000


def test_analyze_chain_empty_chain():
    a = OPT.analyze_chain(
        {
            "source": "yahoo",
            "fetched_at_utc": "x",
            "symbol": "EMPTY",
            "spot": None,
            "risk_free_rate": 0.05,
            "rf_source": "t",
            "expirations": [],
            "selected_expiry": None,
            "contracts": [],
            "errors": ["no data"],
        }
    )
    assert a["totals"]["pcr_volume"] is None
    assert a["data_quality"]["contracts_total"] == 0
    assert a["data_quality"]["stale_quote_pct"] == 0.0


# --------------------------------------------------------------------------- #
# format_report
# --------------------------------------------------------------------------- #
def test_format_report_contains_disclaimer_and_quality():
    chain = _synthetic_chain()
    a = OPT.analyze_chain(chain)
    report = OPT.format_report(chain, a)
    assert isinstance(report, str) and len(report) > 200
    low = report.lower()
    assert "assumption" in low
    assert "disclaimer" in low
    assert "not investment advice" in low
    assert "european" in low
    assert "never places" in low  # no trade-execution language
    # data-quality labels present
    assert "data quality" in low
    assert "stale" in low
    # every documented assumption key appears
    for key in OPT.ASSUMPTIONS:
        assert key in report
    # markdown structure
    assert report.startswith("# Options chain")
    assert "## Market-implied expected move" in report


def test_assumptions_dict_documents_required_topics():
    a = OPT.ASSUMPTIONS
    assert isinstance(a, dict) and all(isinstance(v, str) for v in a.values())
    joined = " ".join(a.values()).lower()
    for topic in ("lognormal", "european", "iv", "risk-free", "dividend", "365.25"):
        assert topic in joined, topic


# --------------------------------------------------------------------------- #
# LIVE (network-marked; deselected by default)
# --------------------------------------------------------------------------- #
@pytest.mark.network
def test_fetch_chain_live_lunr_structure():
    chain = OPT.fetch_chain("LUNR")  # nearest expiry with data
    assert chain["source"] == "yahoo"
    assert chain["fetched_at_utc"]
    assert chain["symbol"] == "LUNR"
    assert isinstance(chain["expirations"], list)
    assert chain["selected_expiry"] is not None
    assert chain["spot"] is not None and chain["spot"] > 0
    assert chain["risk_free_rate"] is not None and chain["risk_free_rate"] > 0
    assert isinstance(chain["contracts"], list)
    assert chain["contracts"], "LUNR returned no contracts"
    required = {
        "contract_symbol", "type", "strike", "bid", "ask", "mid", "last_price",
        "last_trade_date", "volume", "open_interest", "implied_volatility",
        "iv_valid", "quote_valid", "in_the_money", "intrinsic_value",
        "time_value", "moneyness", "delta", "gamma", "theta", "vega", "rho",
        "d1", "d2", "prob_itm", "liquidity",
    }
    for c in chain["contracts"]:
        assert required.issubset(c.keys())
        assert c["type"] in ("call", "put")
        assert isinstance(c["liquidity"]["warnings"], list)
    analysis = OPT.analyze_chain(chain)
    for key in ("totals", "expected_move", "probabilities", "expiry_analysis",
                "data_quality", "liquidity_warnings", "warnings"):
        assert key in analysis
    report = OPT.format_report(chain, analysis)
    assert "LUNR" in report and "disclaimer" in report.lower()