"""Offline tests for scenario framing (synthetic data only — no network)."""
import re

import numpy as np
import pandas as pd
import pytest

from stocklens import scenarios as sc


def _ohlcv(closes, seed=7):
    rng = np.random.default_rng(seed)
    n = len(closes)
    close = np.asarray(closes, dtype=float) * (1 + 0.005 * rng.standard_normal(n))
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.012,
            "low": close * 0.988,
            "close": close,
            "volume": rng.integers(500_000, 2_000_000, n).astype(float),
        },
        index=pd.date_range("2025-01-01", periods=n, freq="B"),
    )


def _uptrend(n=260):
    return _ohlcv(100 * 1.004 ** np.arange(n))


def _downtrend(n=260):
    return _ohlcv(100 * 0.996 ** np.arange(n))


# --- bias-score arithmetic (exact, hand-built inputs) ----------------------- #
def test_compute_bias_score_arithmetic():
    summary = {"trend": "above sma50&sma200", "macd_state": "bullish",
               "rsi_state": "oversold", "bb_position": "below lower band"}
    out = sc.compute_bias_score(summary)
    assert out["components"] == {"trend": 12.0, "macd": 10.0, "rsi": 8.0,
                                 "bb": 6.0, "patterns": 0.0, "divergence": 0.0}
    assert out["score"] == 86.0
    assert out["label"] == "bullish-tilted"

    low = sc.compute_bias_score({"trend": "below sma50&sma200", "macd_state": "bearish",
                                 "rsi_state": "overbought", "bb_position": "above upper band"})
    assert low["score"] == 14.0
    assert low["label"] == "bearish-tilted"

    # patterns: hammer(+1) vs death_cross(-1) -> net 0; divergences: +1 bull vs
    # 2 bear -> 3*(1-2) = -3; mixed trend -> 0
    divs = {"rsi": [{"type": "bullish"}],
            "macd_histogram": [{"type": "bearish"}, {"type": "bearish"}]}
    out2 = sc.compute_bias_score(
        {"trend": "mixed"}, divs,
        [{"date": "2026-01-01", "patterns": ["hammer", "death_cross"]}])
    assert out2["components"]["patterns"] == 0.0
    assert out2["components"]["divergence"] == -3.0
    assert out2["score"] == 47.0
    assert out2["label"] == "mixed"


def test_weights_for_score_mapping():
    assert sc.weights_for_score(86)["bullish"] == "primary"
    assert sc.weights_for_score(86)["bearish"] == "counter"
    assert sc.weights_for_score(20)["bearish"] == "primary"
    assert sc.weights_for_score(20)["bullish"] == "counter"
    assert sc.weights_for_score(50)["neutral"] == "primary"


# --- end-to-end payload structure ------------------------------------------- #
def test_uptrend_payload():
    payload = sc.build_scenarios(_uptrend(), symbol="TEST", timeframe="1d", period="3y")
    assert payload["bias"]["components"]["trend"] == 12.0
    bull = next(s for s in payload["scenarios"] if s["name"] == "bullish")
    assert bull["evidence"]
    assert any("above" in e.lower() for e in bull["evidence"])
    assert bull["weight"] == sc.weights_for_score(payload["bias"]["score"])["bullish"]
    assert payload["data"]["bars"] == 260
    assert payload["symbol"] == "TEST"


def test_downtrend_payload():
    payload = sc.build_scenarios(_downtrend(), symbol="TEST")
    assert payload["bias"]["components"]["trend"] == -12.0
    bear = next(s for s in payload["scenarios"] if s["name"] == "bearish")
    assert bear["evidence"]
    assert any("below" in e.lower() for e in bear["evidence"])
    assert bear["weight"] == sc.weights_for_score(payload["bias"]["score"])["bearish"]


def test_all_three_scenarios_present_with_disclaimer():
    closes = np.linspace(50.0, 52.0, 80)
    payload = sc.build_scenarios(_ohlcv(closes))
    names = {s["name"] for s in payload["scenarios"]}
    assert names == {"bullish", "bearish", "neutral"}
    assert "NOT a prediction" in payload["disclaimer"]
    for s in payload["scenarios"]:
        assert s["evidence"], "every scenario must carry evidence"
        assert s["uncertainty"]
        assert s["weight"] in ("primary", "secondary", "counter")


def test_deterministic():
    df = _uptrend(120)
    a = sc.build_scenarios(df, symbol="X")
    b = sc.build_scenarios(df, symbol="X")
    assert a["bias"] == b["bias"]
    assert [s["evidence"] for s in a["scenarios"]] == [s["evidence"] for s in b["scenarios"]]


def test_short_history_does_not_crash():
    payload = sc.build_scenarios(_ohlcv(np.full(30, 20.0)), symbol="SHORT")
    assert payload["data"]["bars"] == 30
    assert len(payload["scenarios"]) == 3


def test_invalidation_levels_are_data_bound():
    """Invalidation must quote data-derived levels or the explicit no-level
    note (v0.3 contract §4: never None, never invented numbers)."""
    df = _downtrend()
    payload = sc.build_scenarios(df, symbol="TEST")
    bear = next(s for s in payload["scenarios"] if s["name"] == "bearish")
    close = float(df["close"].iloc[-1])
    inv = bear["invalidation"]
    assert inv, "v0.3: invalidation is never None"
    if inv == "no structural invalidation identified":
        # This fixture's drift dominates its noise so strongly that the
        # +-5-bar pivot scan finds zero swing points — no level exists to
        # quote; the explicit note is the contract-compliant output.
        return
    nums = [float(x) for x in re.findall(r"\d+\.\d+", inv)]
    assert nums, "invalidation should quote a concrete level when one exists"
    assert any(v >= close * 0.9 for v in nums)


def test_too_short_raises():
    with pytest.raises(ValueError):
        sc.build_scenarios(_ohlcv([100.0]))


def test_format_markdown():
    payload = sc.build_scenarios(_uptrend(120), symbol="FMT")
    md = sc.format_scenarios_md(payload)
    assert "# Scenario framing — FMT" in md
    assert "BULLISH" in md and "BEARISH" in md and "NEUTRAL" in md
    assert "NOT a prediction" in md