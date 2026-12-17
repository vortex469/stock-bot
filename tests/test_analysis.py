"""Synthetic-data tests for stocklens.analysis (no network)."""
import numpy as np
import pandas as pd
import pytest

from stocklens import analysis as A
from stocklens import indicators as I


def make_df(close, spread=0.5, volume=None):
    close = np.asarray(close, dtype=float)
    n = len(close)
    return pd.DataFrame(
        {
            "open": close,
            "high": close + spread,
            "low": close - spread,
            "close": close,
            "volume": (
                np.asarray(volume, dtype=float)
                if volume is not None
                else np.full(n, 1000.0)
            ),
        },
        index=pd.date_range("2024-01-01", periods=n, freq="D"),
    )


# --------------------------------------------------------------------------- #
# Support / resistance clustering
# --------------------------------------------------------------------------- #
def test_support_resistance_range_bound():
    n = 90
    t = np.arange(n)
    close = 100.0 + 4.0 * np.sin(2 * np.pi * t / 15.0)
    df = make_df(close)
    levels = A.find_support_resistance(df, lookback=120, tolerance_pct=1.5, max_levels=6)
    assert len(levels) > 0
    assert len(levels) <= 6
    for lv in levels:
        assert set(lv.keys()) == {"price", "touches", "kind"}
        assert lv["kind"] in ("support", "resistance")
        assert lv["touches"] >= 1
        assert isinstance(lv["price"], float)
    prices = [lv["price"] for lv in levels]
    # range-bound series around 100 +/- 4 must yield levels near extremes
    assert any(p > 101.0 for p in prices), prices
    assert any(p < 99.0 for p in prices), prices
    # kind split relative to latest close (~100)
    kinds = {lv["kind"] for lv in levels}
    assert kinds == {"support", "resistance"}


def test_support_resistance_max_levels_truncates():
    n = 120
    t = np.arange(n)
    close = 100.0 + 4.0 * np.sin(2 * np.pi * t / 10.0)
    df = make_df(close)
    levels = A.find_support_resistance(df, max_levels=2)
    assert len(levels) <= 2


def test_support_resistance_degenerate_inputs():
    assert A.find_support_resistance(make_df([])) == []
    assert A.find_support_resistance(make_df([100.0] * 8)) == []
    df = make_df(list(np.linspace(99.0, 101.0, 30)))
    assert isinstance(A.find_support_resistance(df), list)


# --------------------------------------------------------------------------- #
# Divergence detection
# --------------------------------------------------------------------------- #
def _bullish_setup():
    # price: lower low at bar 39 (90) vs bar 19 (95); segment endpoints
    # chosen so pivot minima are unique within the +-3 window.
    close = np.concatenate(
        [
            np.linspace(100, 110, 10),  # 0-9   peak 110 @9
            np.linspace(109, 95, 10),  # 10-19  low 95 @19
            np.linspace(96, 105, 10),  # 20-29  peak 105 @29
            np.linspace(104, 90, 10),  # 30-39  low 90 @39 (lower low)
            np.linspace(91, 100, 10),  # 40-49
        ]
    )
    # oscillator: higher low at bar 39 (60) vs bar 19 (40)
    osc = np.concatenate(
        [
            np.linspace(50, 70, 10),
            np.linspace(69, 40, 10),  # low 40 @19
            np.linspace(41, 80, 10),
            np.linspace(79, 60, 10),  # low 60 @39 (higher low)
            np.linspace(61, 75, 10),
        ]
    )
    return close, osc


def test_bullish_divergence_detected():
    close, osc = _bullish_setup()
    s_close = pd.Series(close, index=pd.date_range("2024-01-01", periods=50))
    s_osc = pd.Series(osc, index=s_close.index)
    out = A.detect_divergence(s_close, s_osc, lookback=90, name="rsi")
    bull = [d for d in out if d["type"] == "bullish"]
    assert len(bull) == 1
    d = bull[0]
    assert d["indicator"] == "rsi"
    assert d["start_idx"] == 19 and d["end_idx"] == 39
    assert d["price_low"] == pytest.approx(95.0)
    assert d["price_low2"] == pytest.approx(90.0)
    assert d["indicator_low"] == pytest.approx(40.0)
    assert d["indicator_low2"] == pytest.approx(60.0)


def test_bearish_divergence_detected():
    # price: higher high at bar 29 (115) vs bar 9 (110)
    close = np.concatenate(
        [
            np.linspace(100, 110, 10),  # peak 110 @9
            np.linspace(109, 100, 10),
            np.linspace(101, 115, 10),  # peak 115 @29 (higher high)
            np.linspace(114, 105, 10),
        ]
    )
    # oscillator: lower high at bar 29 (50) vs bar 9 (70)
    osc = np.concatenate(
        [
            np.linspace(40, 70, 10),  # high 70 @9
            np.linspace(69, 55, 10),
            np.linspace(56, 50, 10),  # high 50 @29 (lower high)
            np.linspace(49, 45, 10),
        ]
    )
    s_close = pd.Series(close, index=pd.date_range("2024-01-01", periods=40))
    s_osc = pd.Series(osc, index=s_close.index)
    out = A.detect_divergence(s_close, s_osc, lookback=90, name="macd_histogram")
    bear = [d for d in out if d["type"] == "bearish"]
    assert len(bear) == 1
    d = bear[0]
    assert d["indicator"] == "macd_histogram"
    assert d["price_high"] == pytest.approx(110.0)
    assert d["price_high2"] == pytest.approx(115.0)
    assert d["indicator_high"] == pytest.approx(70.0)
    assert d["indicator_high2"] == pytest.approx(50.0)


def test_divergence_degenerate_inputs():
    empty = pd.Series([], dtype=float)
    assert A.detect_divergence(empty, empty) == []
    short = pd.Series([1.0, 2.0, 3.0])
    assert A.detect_divergence(short, short) == []
    # flat series -> no pivots
    flat = pd.Series([5.0] * 50)
    assert A.detect_divergence(flat, flat.copy()) == []


# --------------------------------------------------------------------------- #
# compute_indicators
# --------------------------------------------------------------------------- #
def test_compute_indicators_columns_and_warmup():
    rng = np.random.default_rng(11)
    close = 100 + np.cumsum(rng.normal(0, 1, 80))
    df = make_df(close)
    out = A.compute_indicators(df)
    expected_cols = {
        "sma_20", "sma_50", "sma_200", "ema_12", "ema_26", "rsi_14",
        "macd", "macd_signal", "macd_histogram", "stoch_slow_k", "stoch_fast_k",
        "stoch_d", "stoch_rsi_k", "stoch_rsi_d", "vwap", "atr_14",
        "bb_middle", "bb_upper", "bb_lower", "bb_bandwidth", "bb_percent_b",
        "relative_volume_20",
    }
    assert expected_cols.issubset(out.columns)
    assert len(out) == 80
    assert out.index.equals(df.index)
    assert out["sma_200"].isna().all()  # 80 < 200 warmup
    assert out["sma_20"].notna().any()
    assert out["rsi_14"].dropna().between(0, 100).all()
    # no NaNs leak into finite checks where values exist
    assert np.isfinite(out["rsi_14"].dropna()).all()


def test_compute_indicators_matches_individual_functions():
    rng = np.random.default_rng(3)
    close = 50 + np.cumsum(rng.normal(0, 0.5, 60))
    df = make_df(close)
    out = A.compute_indicators(df)
    assert np.allclose(out["sma_20"].dropna(), I.sma(df["close"], 20).dropna())
    assert np.allclose(out["rsi_14"].dropna(), I.rsi(df["close"]).dropna())


# --------------------------------------------------------------------------- #
# technical_summary
# --------------------------------------------------------------------------- #
def test_technical_summary_uptrend():
    t = np.arange(260)
    close = 50.0 + (t / 259.0) ** 2 * 150.0  # accelerating rise 50 -> 200
    df = make_df(close)
    s = A.technical_summary(df)
    assert s["trend"] == "above sma50&sma200"
    assert s["rsi_state"] == "overbought"  # strictly rising -> RSI 100
    assert s["macd_state"] == "bullish"
    assert s["close"] == pytest.approx(200.0)
    assert s["sma_200"] is not None
    assert set(s.keys()) >= {
        "close", "sma_20", "sma_50", "sma_200", "rsi_14", "macd",
        "macd_signal", "macd_histogram", "bb_percent_b", "atr_14",
        "relative_volume_20", "trend", "rsi_state", "macd_state", "bb_position",
    }
    assert s["bb_position"] in (
        "above upper band", "inside bands", "below lower band", "unknown"
    )


def test_technical_summary_downtrend():
    t = np.arange(260)
    close = 200.0 - (t / 259.0) ** 2 * 150.0  # accelerating fall 200 -> 50
    df = make_df(close)
    s = A.technical_summary(df)
    assert s["trend"] == "below sma50&sma200"
    assert s["rsi_state"] == "oversold"
    assert s["macd_state"] == "bearish"


def test_technical_summary_empty_and_short():
    empty = make_df([])
    s = A.technical_summary(empty)
    assert s["trend"] == "unknown"
    assert s["rsi_state"] == "unknown"
    assert s["macd_state"] == "unknown"
    assert s["bb_position"] == "unknown"
    assert s["close"] is None

    short = make_df([100.0, 101.0, 99.0, 102.0, 100.0])
    s2 = A.technical_summary(short)
    assert s2["trend"] == "unknown"  # sma200 NaN
    assert s2["rsi_14"] is None
    assert s2["close"] == pytest.approx(100.0)


def test_no_prediction_fields():
    """Summary must describe state only — no forecast/prediction keys."""
    t = np.arange(260)
    df = make_df(50.0 + (t / 259.0) ** 2 * 150.0)
    s = A.technical_summary(df)
    banned = {"prediction", "forecast", "target_price", "expected_return"}
    assert not (banned & set(s.keys()))