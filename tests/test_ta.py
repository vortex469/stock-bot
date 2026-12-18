"""Offline deterministic tests for the v0.3 TA engine (stocklens/ta.py).

Covers the frozen contract API (docs/v03-contract.md §D): strength_levels,
detect_breakouts, timeframe_snapshot, multi_timeframe, technical_score,
validate_signals, technical_package. No network: multi_timeframe and
technical_package take injectable fetch/fetch_info callables.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stocklens import ta


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
def _deterministic_seed(*parts: str) -> int:
    """Stable seed across processes (unlike ``hash()``, which is salted)."""
    total = 0
    for part in parts:
        for ch in str(part):
            total = (total * 131 + ord(ch)) % 100_000
    return total


def _frame(n=160, seed=7, drift=0.05, vol=1.0, base_volume=2_000_000.0,
           with_volume=True) -> pd.DataFrame:
    """Random-walk OHLCV frame; ``drift``/``vol`` are daily percent."""
    rng = np.random.default_rng(seed)
    steps = rng.standard_normal(n) * (vol / 100.0) + drift / 100.0
    close = 100.0 * np.cumprod(1.0 + steps)
    open_ = close * (1.0 + rng.standard_normal(n) * 0.002)
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.standard_normal(n)) * 0.004)
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.standard_normal(n)) * 0.004)
    data = {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
    }
    if with_volume:
        data["volume"] = base_volume * (1.0 + np.abs(rng.standard_normal(n)) * 0.5)
    return pd.DataFrame(
        data, index=pd.date_range("2025-01-01", periods=n, freq="B", tz="UTC")
    )


def _monotonic_frame(n=260, step_pct=1.0) -> pd.DataFrame:
    """Strictly geometric-rise frame — every trend rule fires deterministically."""
    close = 100.0 * (1.0 + step_pct / 100.0) ** np.arange(n)
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.010,
            "low": close * 0.990,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2025-01-01", periods=n, freq="B", tz="UTC"),
    )


def _closes_frame(closes, volume=None) -> pd.DataFrame:
    """Hand-built frame from an explicit close list (breakout scenarios)."""
    closes = np.asarray(closes, dtype=float)
    n = len(closes)
    data = {
        "open": closes * 0.999,
        "high": closes * 1.010,
        "low": closes * 0.990,
        "close": closes,
    }
    if volume is not None:
        data["volume"] = np.asarray(volume, dtype=float)
    else:
        data["volume"] = np.full(n, 1_000_000.0)
    return pd.DataFrame(
        data, index=pd.date_range("2025-01-01", periods=n, freq="B", tz="UTC")
    )


def _fake_fetch_factory(fail_symbols=(), fail_tfs=()):
    """Injectable fetch returning data.fetch_history-shaped payloads."""
    cache: dict[tuple, dict] = {}

    def fetch(symbol, timeframe, period=None):
        key = (symbol, timeframe)
        if key in cache:
            return cache[key]
        if symbol in fail_symbols or timeframe in fail_tfs:
            raise ConnectionError(f"fake failure for {symbol} {timeframe}")
        n = 260 if timeframe in ("1d", "1wk") else 120
        df = _frame(n=n, seed=_deterministic_seed(symbol, timeframe), drift=0.4)
        payload = {
            "df": df,
            "meta": {},
            "source": "test",
            "fetched_at_utc": "2026-12-18T00:00:00+00:00",
        }
        cache[key] = payload
        return payload

    return fetch


# --------------------------------------------------------------------------- #
# strength_levels
# --------------------------------------------------------------------------- #
def test_strength_levels_frozen_keys_and_range():
    df = _frame(n=200, drift=0.2)
    levels = ta.strength_levels(df)
    assert levels, "expected at least one level on a 200-bar frame"
    for lv in levels:
        assert set(lv) >= {"price", "touches", "kind", "strength",
                           "components", "distance_pct"}
        assert 0.0 <= lv["strength"] <= 100.0
        assert lv["kind"] in ("support", "resistance")
        assert set(lv["components"]) >= {"touches", "recency",
                                         "volume_at_level", "roundness"}


def test_strength_levels_respects_max_levels():
    df = _frame(n=200, drift=0.2)
    for m in (1, 3):
        assert len(ta.strength_levels(df, max_levels=m)) <= m


def test_strength_levels_degrades_on_bad_input():
    assert ta.strength_levels(pd.DataFrame()) == []
    assert ta.strength_levels(None) == []
    assert ta.strength_levels(_frame(with_volume=False).drop(columns=["open"])) == []


def test_strength_levels_invalid_args_raise():
    df = _frame(n=60)
    with pytest.raises(ValueError):
        ta.strength_levels(df, lookback=0)
    with pytest.raises(ValueError):
        ta.strength_levels(df, tolerance_pct=-1.0)
    with pytest.raises(ValueError):
        ta.strength_levels(df, max_levels=0)


def test_strength_levels_distance_pct_sign():
    df = _frame(n=200, drift=0.2)
    levels = ta.strength_levels(df)
    close = float(df["close"].iloc[-1])
    for lv in levels:
        expected = (lv["price"] / close - 1.0) * 100.0
        assert lv["distance_pct"] == pytest.approx(expected, abs=0.02)


def test_strength_levels_components_sum_to_strength():
    df = _frame(n=200, drift=0.2)
    for lv in ta.strength_levels(df):
        c = lv["components"]
        total = c["touches"] + c["recency"] + c["volume_at_level"] + c["roundness"]
        assert lv["strength"] == pytest.approx(total, abs=0.02)


def test_strength_levels_deterministic():
    df = _frame(n=200, drift=0.2, seed=11)
    assert ta.strength_levels(df) == ta.strength_levels(df)


# --------------------------------------------------------------------------- #
# detect_breakouts
# --------------------------------------------------------------------------- #
def test_breakout_upward_cross_confirmed():
    closes = [100.0] * 10 + [105.0] * 10
    df = _closes_frame(closes)
    events = ta.detect_breakouts(df, [{"price": 102.0}], lookback=60,
                                 confirm_bars=2)
    assert events, "expected a confirmed breakout"
    ev = events[0]
    assert ev["type"] == "breakout"
    assert ev["level_price"] == 102.0
    assert ev["close"] == 105.0
    assert ev["classification"] == "interpreted"
    assert set(ev) >= {"type", "level_price", "ts", "close", "rvol",
                       "volume_confirmed"}


def test_breakout_downward_cross_confirmed():
    closes = [100.0] * 10 + [95.0] * 10
    df = _closes_frame(closes)
    events = ta.detect_breakouts(df, [{"price": 98.0}], confirm_bars=2)
    assert events and events[0]["type"] == "breakdown"


def test_false_breakout_when_close_returns_inside():
    closes = [100.0] * 10 + [105.0] + [99.0] * 10
    df = _closes_frame(closes)
    events = ta.detect_breakouts(df, [{"price": 102.0}], confirm_bars=2)
    assert events, "expected a false-breakout event"
    assert events[0]["type"] == "false_breakout"


def test_cross_near_frame_end_is_skipped():
    # cross on the final bar — undecidable with confirm_bars=2 -> no event
    closes = [100.0] * 12 + [105.0]
    df = _closes_frame(closes)
    events = ta.detect_breakouts(df, [{"price": 102.0}], confirm_bars=2)
    assert all(ev["close"] != 105.0 for ev in events) or not events


def test_rvol_none_without_volume_never_fabricated():
    closes = [100.0] * 10 + [105.0] * 10
    df = _closes_frame(closes).drop(columns=["volume"])
    events = ta.detect_breakouts(df, [{"price": 102.0}])
    assert events
    assert all(ev["rvol"] is None and ev["volume_confirmed"] is False
               for ev in events)


def test_volume_confirmed_when_rvol_above_threshold():
    # 40 bars so RVOL(20) is computable at the cross bar (index 20)
    closes = [100.0] * 20 + [105.0] * 20
    volume = [1_000_000.0] * 20 + [5_000_000.0] * 20  # huge surge at the cross
    df = _closes_frame(closes, volume=volume)
    events = ta.detect_breakouts(df, [{"price": 102.0}], rvol_min=1.2)
    assert events
    cross = [ev for ev in events if ev["close"] == 105.0]
    assert cross and cross[0]["volume_confirmed"] is True
    assert cross[0]["rvol"] is not None and cross[0]["rvol"] >= 1.2


def test_breakouts_empty_levels_and_bad_args():
    df = _closes_frame([100.0] * 20)
    assert ta.detect_breakouts(df, []) == []
    assert ta.detect_breakouts(df, None) == []
    with pytest.raises(ValueError):
        ta.detect_breakouts(df, [{"price": 100.0}], confirm_bars=0)
    with pytest.raises(ValueError):
        ta.detect_breakouts(df, [{"price": 100.0}], lookback=0)
    with pytest.raises(ValueError):
        ta.detect_breakouts(df, [{"price": 100.0}], rvol_min=-1.0)


def test_breakouts_sorted_deterministically():
    closes = [100.0] * 8 + [104.0] * 4 + [96.0] * 4 + [104.0] * 6
    df = _closes_frame(closes)
    levels = [{"price": 98.0}, {"price": 102.0}]
    first = ta.detect_breakouts(df, levels)
    assert first == ta.detect_breakouts(df, levels)
    keys = [(ev["ts"], ev["level_price"], ev["type"]) for ev in first]
    assert keys == sorted(keys)


# --------------------------------------------------------------------------- #
# timeframe_snapshot
# --------------------------------------------------------------------------- #
def test_snapshot_frozen_keys():
    snap = ta.timeframe_snapshot(_frame(n=260, drift=0.3), "1d", "TEST")
    assert set(snap) >= {"symbol", "timeframe", "bars", "trend", "rsi",
                         "levels", "vwap_distance_pct", "regime_inputs",
                         "delayed", "classification", "as_of_utc", "note"}
    assert snap["timeframe"] == "1d"
    assert snap["bars"] == 260
    assert snap["classification"] == "interpreted"
    assert set(snap["rsi"]) == {"value", "state"}
    assert snap["rsi"]["state"] in ("overbought", "oversold", "neutral", None)
    assert set(snap["regime_inputs"]) >= {"close", "sma_50", "sma_200",
                                          "atr_pct", "ret_21_pct", "rvol"}


def test_snapshot_trend_direction():
    up = ta.timeframe_snapshot(_monotonic_frame(), "1d")
    assert up["trend"] == "up"
    down_df = _frame(n=260, drift=-0.4, seed=3)
    down = ta.timeframe_snapshot(down_df, "1d")
    assert down["trend"] in ("down", "flat")  # noise may leave it flat


def test_snapshot_delayed_flag_for_intraday():
    assert ta.timeframe_snapshot(_frame(n=60), "15m")["delayed"] is True
    assert ta.timeframe_snapshot(_frame(n=60), "1d")["delayed"] is False


def test_snapshot_degrades_on_empty_frame():
    snap = ta.timeframe_snapshot(pd.DataFrame(), "1d")
    assert snap["bars"] == 0
    assert snap["trend"] is None
    assert snap["rsi"]["value"] is None
    assert snap["levels"] == []
    assert snap["note"]  # explicit note, never silent


def test_snapshot_top3_levels_only():
    snap = ta.timeframe_snapshot(_frame(n=200, drift=0.2), "1d")
    assert len(snap["levels"]) <= 3


# --------------------------------------------------------------------------- #
# multi_timeframe
# --------------------------------------------------------------------------- #
def test_multi_timeframe_happy_path():
    mtf = ta.multi_timeframe("TEST", fetch=_fake_fetch_factory())
    assert set(mtf["timeframes"]) == {"15m", "1h", "1d", "1wk"}
    assert all(snap is not None for snap in mtf["timeframes"].values())
    assert mtf["errors"] == {}
    assert mtf["dominant_trend"] in ("up", "down", "flat", None)
    assert mtf["agreement"] is None or 0.0 <= mtf["agreement"] <= 1.0
    assert isinstance(mtf["aligned"], bool)
    assert mtf["source"] == "test"
    assert mtf["classification"] == "interpreted"


def test_multi_timeframe_intraday_delayed_flagged():
    mtf = ta.multi_timeframe("TEST", fetch=_fake_fetch_factory())
    assert mtf["timeframes"]["15m"]["delayed"] is True
    assert mtf["timeframes"]["1d"]["delayed"] is False


def test_multi_timeframe_per_tf_error_isolated():
    mtf = ta.multi_timeframe("TEST", fetch=_fake_fetch_factory(fail_tfs=("1h",)))
    assert "1h" in mtf["errors"]
    assert mtf["timeframes"]["1h"] is None
    assert mtf["timeframes"]["1d"] is not None
    assert "errors" in mtf["note"] or "recorded" in mtf["note"]


def test_multi_timeframe_all_fail_degrades():
    mtf = ta.multi_timeframe(
        "TEST", fetch=_fake_fetch_factory(fail_symbols=("TEST",))
    )
    assert mtf["dominant_trend"] is None
    assert mtf["agreement"] is None
    assert mtf["aligned"] is False
    assert len(mtf["errors"]) == 4
    assert mtf["classification"] == "interpreted"  # never fabricated


def test_multi_timeframe_empty_symbol_raises():
    with pytest.raises(ValueError):
        ta.multi_timeframe("")


# --------------------------------------------------------------------------- #
# technical_score
# --------------------------------------------------------------------------- #
def test_score_range_band_and_component_consistency():
    df = _frame(n=260, drift=0.4, seed=5)
    levels = ta.strength_levels(df)
    payload = ta.technical_score(df, levels=levels)
    assert payload["score"] is not None
    assert 0.0 <= payload["score"] <= 100.0
    band = payload["band"]
    assert band in ("bullish", "bearish", "neutral")
    # band must match the documented thresholds
    assert (band == "bullish") == (payload["score"] >= 65)
    assert (band == "bearish") == (payload["score"] <= 35)
    # score must equal the weight-weighted mean of available components
    used = payload["weights_used"]
    total_w = sum(used.values())
    recomputed = round(
        sum(c["weight"] * c["score"] for c in payload["components"]
            if c["weight_used"]) / total_w, 1
    )
    assert payload["score"] == recomputed
    assert payload["classification"] == "interpreted"
    assert payload["disclaimer"]


def test_score_trend_component_hand_check():
    # strictly geometric rise: close > SMA20 > SMA50 > SMA200 -> trend = 100
    payload = ta.technical_score(_monotonic_frame(n=260))
    trend = next(c for c in payload["components"] if c["name"] == "trend")
    assert trend["weight_used"] is True
    assert trend["score"] == 100.0


def test_score_momentum_component_hand_check():
    # monotonic rise: RSI=100 (>=70 -> 35) and MACD hist>0 rising (-> 50)
    # momentum = 2 * mean(35, 50) = 85
    payload = ta.technical_score(_monotonic_frame(n=260))
    mom = next(c for c in payload["components"] if c["name"] == "momentum")
    assert mom["weight_used"] is True
    assert mom["score"] == 85.0


def test_score_weight_redistribution_when_components_missing():
    # tiny frame: only trend (SMA20) + momentum (RSI) + volatility computable
    payload = ta.technical_score(_monotonic_frame(n=25))
    used = payload["weights_used"]
    assert "structure" not in used  # levels=None -> skipped
    assert "relative" not in used   # no benchmark data -> skipped
    assert "divergence" not in used  # scan not provided -> skipped
    total_w = sum(used.values())
    recomputed = round(
        sum(c["weight"] * c["score"] for c in payload["components"]
            if c["weight_used"]) / total_w, 1
    )
    assert payload["score"] == recomputed


def test_score_empty_frame_no_fabrication():
    payload = ta.technical_score(pd.DataFrame())
    assert payload["score"] is None
    assert payload["band"] is None
    assert payload["note"]
    assert payload["components"] == []


def test_score_rvol_payload_dict_accepted():
    df = _monotonic_frame(n=60)
    payload = ta.technical_score(df, rvol={"current": 2.5})
    vol = next(c for c in payload["components"] if c["name"] == "volume")
    assert vol["weight_used"] is True
    # RVOL 2.5 -> base 100; any confirmation bonus is capped at 100
    assert vol["score"] == 100.0


def test_score_relative_and_divergence_inputs():
    df = _monotonic_frame(n=60)
    payload = ta.technical_score(
        df,
        relative={"overall": 1.10},
        divergences={"active_bullish": True, "active_bearish": False},
    )
    rel = next(c for c in payload["components"] if c["name"] == "relative")
    div = next(c for c in payload["components"] if c["name"] == "divergence")
    assert rel["score"] == 90.0  # RS >= 1.05
    assert div["score"] == 85.0  # active bullish divergence


def test_score_regime_echoed_not_scored():
    df = _monotonic_frame(n=60)
    without = ta.technical_score(df)
    with_r = ta.technical_score(df, regime={"regime": "bullish"})
    assert with_r["regime"] == "bullish"
    assert with_r["score"] == without["score"]  # regime never affects the score


# --------------------------------------------------------------------------- #
# validate_signals
# --------------------------------------------------------------------------- #
def test_validate_signals_returns_measured_stats():
    df = _frame(n=260, drift=0.3, seed=9)
    result = ta.validate_signals(df, max_evals=10)
    assert result["classification"] == "measured"
    assert "NOT a prediction" in result["disclaimer"]
    assert result["evaluations"] == 10
    assert result["by_band"], "expected at least one band observed"
    for band, entry in result["by_band"].items():
        assert band in ("bullish", "bearish", "neutral")
        assert entry["n"] >= 1
        assert set(entry) >= {"n", "fwd_5d_mean_pct", "fwd_20d_mean_pct",
                              "positive_5d_pct", "positive_20d_pct"}


def test_validate_signals_short_frame_no_fabrication():
    result = ta.validate_signals(_frame(n=30))
    assert result["evaluations"] == 0
    assert result["by_band"] == {}
    assert result["note"]


def test_validate_signals_is_causal():
    df = _frame(n=200, drift=0.3, seed=4)
    seen_lengths = []

    def spy_score_fn(sub):
        seen_lengths.append(len(sub))
        return ta.technical_score(sub)

    ta.validate_signals(df, score_fn=spy_score_fn, max_evals=5)
    assert seen_lengths, "score_fn was never called"
    assert max(seen_lengths) <= len(df)          # never sees future bars
    assert min(seen_lengths) >= 61               # 60-bar history floor
    assert seen_lengths == sorted(seen_lengths, reverse=True)  # from the end


def test_validate_signals_custom_horizons_and_score_fn():
    df = _frame(n=150, drift=0.2, seed=6)
    result = ta.validate_signals(
        df,
        score_fn=lambda sub: {"score": 70.0, "band": "bullish"},
        horizons=(10,),
        max_evals=4,
    )
    assert result["evaluations"] == 4
    assert list(result["by_band"]) == ["bullish"]
    entry = result["by_band"]["bullish"]
    assert entry["n"] == 4
    assert "fwd_10d_mean_pct" in entry
    assert entry["positive_10d_pct"] is None or 0.0 <= entry["positive_10d_pct"] <= 100.0


def test_validate_signals_invalid_args():
    df = _frame(n=80)
    with pytest.raises(ValueError):
        ta.validate_signals(df, step=0)
    with pytest.raises(ValueError):
        ta.validate_signals(df, max_evals=0)
    with pytest.raises(ValueError):
        ta.validate_signals(df, horizons=(0,))
    with pytest.raises(ValueError):
        ta.validate_signals("not a frame")


# --------------------------------------------------------------------------- #
# technical_package
# --------------------------------------------------------------------------- #
def _pkg(**kwargs):
    kwargs.setdefault("fetch", _fake_fetch_factory())
    kwargs.setdefault("fetch_info", lambda sym: {"sector": "Energy"})
    return ta.technical_package("TEST", **kwargs)


def test_package_frozen_payload_keys():
    pkg = _pkg()
    assert set(pkg) >= {"symbol", "generated_at_utc", "source", "fetched_at_utc",
                        "primary", "timeframes", "benchmarks",
                        "relative_strength", "regime", "scenarios", "validation",
                        "errors", "classification_legend", "as_of_utc"}
    assert pkg["symbol"] == "TEST"
    assert pkg["source"] == "test"
    assert set(pkg["classification_legend"]) == {"measured", "interpreted",
                                                 "hypothetical"}
    assert pkg["errors"] == []


def test_package_primary_block_contents():
    pkg = _pkg()
    primary = pkg["primary"]
    assert set(primary) >= {"timeframe", "snapshot", "levels", "breakouts",
                            "volume_profile", "rvol", "vwap", "fibonacci",
                            "divergences", "score", "regime"}
    assert primary["snapshot"]["timeframe"] == "1d"
    assert isinstance(primary["levels"], list)
    assert primary["score"]["score"] is None or 0.0 <= primary["score"]["score"] <= 100.0


def test_package_benchmarks_and_sector():
    pkg = _pkg()
    assert pkg["benchmarks"]["spy"]["symbol"] == "SPY"
    assert pkg["benchmarks"]["qqq"]["snapshot"] is not None
    sector = pkg["benchmarks"]["sector"]
    assert sector["symbol"] == "XLE"  # Energy -> XLE via SECTOR_ETF_MAP
    assert sector["snapshot"] is not None
    assert pkg["relative_strength"] is not None


def test_package_validate_flag():
    assert _pkg(validate=False)["validation"] is None
    validation = _pkg(validate=True)["validation"]
    assert validation is not None
    assert validation["classification"] == "measured"


def test_package_lookback_trims_primary():
    pkg = _pkg(lookback=100)
    assert pkg["primary"]["snapshot"]["bars"] == 100


def test_package_benchmark_failure_recorded_not_fatal():
    pkg = _pkg(fetch=_fake_fetch_factory(fail_symbols=("SPY",)))
    assert pkg["benchmarks"]["spy"]["error"]
    assert any("spy" in e for e in pkg["errors"])
    # regime degrades to self-benchmark with an explicit note
    assert pkg["primary"]["regime"] is not None
    assert "degraded" in pkg.get("note", "")


def test_package_primary_failure_degrades():
    pkg = _pkg(fetch=_fake_fetch_factory(fail_symbols=("TEST",)))
    assert any(e.startswith("primary:") for e in pkg["errors"])
    assert pkg["symbol"] == "TEST"
    assert pkg["source"] is None
    assert pkg["primary"].get("snapshot") is None or "snapshot" not in pkg["primary"]


def test_package_no_benchmarks_flag():
    pkg = _pkg(benchmarks=False)
    assert pkg["benchmarks"] == {"spy": None, "qqq": None, "sector": None}
    assert pkg["relative_strength"] is None


def test_package_sector_resolution_failure():
    pkg = _pkg(fetch_info=lambda sym: {})  # no sector info -> no sector ETF
    assert pkg["benchmarks"]["sector"] is None
    assert pkg["benchmarks"]["spy"]["snapshot"] is not None