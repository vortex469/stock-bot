"""Synthetic-data tests for stocklens.regime (no network).

Every regime label and divergence type is exercised by a hand-built frame whose
rule inputs are known in advance (geometric segments + alternating oscillation),
so the assertions check exact rule order, echoed rule strings, and pivot
timestamps computed from the frame index. Fully deterministic: no randomness,
no network, no clock reads beyond the synthetic indexes.
"""
import numpy as np
import pandas as pd
import pytest

from stocklens import analysis as A
from stocklens import regime as RG
from stocklens.regime import detect_regime, divergence_scan


def make_frame(closes, spreads=None, start="2023-01-02", freq="B", volume=1_000_000):
    """OHLCV frame from a close vector with per-bar high/low spreads."""
    c = np.asarray(closes, dtype=float)
    n = len(c)
    s = np.full(n, 0.005) if spreads is None else np.asarray(spreads, dtype=float)
    idx = pd.date_range(start, periods=n, freq=freq)
    return pd.DataFrame(
        {
            "open": c,
            "high": c * (1.0 + s),
            "low": c * (1.0 - s),
            "close": c,
            "volume": np.full(n, float(volume)),
        },
        index=idx,
    )


def chain(*specs):
    """Deterministic closes from chained (kind, n, growth) segments, base 100."""
    out = []
    px = 100.0
    for kind, n, g in specs:
        for _ in range(n):
            px = px * (1.0 + g) if kind == "r" else px * (1.0 - g)
            out.append(px)
    return out


def rise_from(px, n, g):
    return chain(("r", n, g))[0:0] or _rise(px, n, g)


def _rise(px, n, g):
    out = []
    for _ in range(n):
        px *= 1.0 + g
        out.append(px)
    return out


def _fall(px, n, g):
    out = []
    for _ in range(n):
        px *= 1.0 - g
        out.append(px)
    return out


# ---- engineered benchmark frames (verified rule inputs) --------------------- #
OSC_CALM = [100.0 * (1.02 if i % 2 == 0 else 0.98) for i in range(200)]
OSC_SPIKY = [96.0 if i % 2 == 0 else 104.0 for i in range(50)]  # last bar = 104

BULLISH_DF = make_frame(
    OSC_CALM + _rise(OSC_CALM[-1], 50, 0.004),
    spreads=[0.02] * 200 + [0.004] * 50,
)
BEARISH_DF = make_frame(
    OSC_CALM + _fall(OSC_CALM[-1], 50, 0.004),
    spreads=[0.02] * 200 + [0.004] * 50,
)
HIGH_VOL_BOTH_DF = make_frame(
    [100.0] * 200 + OSC_SPIKY, spreads=[0.002] * 200 + [0.04] * 50
)
HIGH_VOL_ATR_ONLY_DF = make_frame(
    [100.0] * 250, spreads=[0.002] * 200 + [0.04] * 50
)
FLAT_DF = make_frame([100.0] * 250, spreads=[0.005] * 250)
FLAT_100_DF = make_frame([100.0] * 100, spreads=[0.005] * 100)
FLAT_60_DF = make_frame([100.0] * 60, spreads=[0.005] * 60)
SHORT_42_DF = make_frame([100.0] * 42)
EMPTY_DF = make_frame([])

# rule-order proof: same trend shape, only the spreads differ. The wide-spread
# variant satisfies every bullish condition AND scores >= 90 on atr_pct ->
# high_vol must win (fixed rule order, first match wins).
_RISE60 = _rise(OSC_CALM[-1], 60, 0.01)
RULE_ORDER_WIDE_DF = make_frame(
    OSC_CALM + _RISE60, spreads=[0.002] * 200 + [0.05] * 60
)
RULE_ORDER_NARROW_DF = make_frame(
    OSC_CALM + _RISE60, spreads=[0.002] * 200 + [0.004] * 60
)

# ---- engineered divergence frames (pivot indices verified) ------------------ #
RB3 = chain(("r", 40, 0.005), ("f", 15, 0.015), ("r", 15, 0.0102), ("f", 11, 0.015), ("r", 20, 0.005))
HB3 = chain(("r", 35, 0.006), ("f", 12, 0.009), ("r", 25, 0.010), ("f", 14, 0.016), ("r", 25, 0.004))
HBE3 = chain(("f", 35, 0.006), ("r", 12, 0.009), ("f", 25, 0.010), ("r", 14, 0.016), ("f", 25, 0.004))
RBEAR = chain(("r", 55, 0.0068), ("f", 25, 0.0083), ("r", 30, 0.0077), ("f", 30, 0.0043))
MONOTONIC = chain(("r", 140, 0.004))


def _events(scan):
    return scan["rsi"] + scan["macd_histogram"]


def _find(scan, etype, indicator=None):
    return [
        e
        for e in _events(scan)
        if e["type"] == etype and (indicator is None or e["indicator"] == indicator)
    ]


# --------------------------------------------------------------------------- #
# detect_regime — the four labels, fixed rule order
# --------------------------------------------------------------------------- #
def test_bullish_regime():
    r = detect_regime(BULLISH_DF)
    assert r["regime"] == "bullish"
    i = r["inputs"]
    assert i["close"] > i["sma200"]
    assert i["sma50"] > i["sma200"]
    assert i["ret_21_pct"] > 2.0
    # every fired rule is echoed with its values
    joined = " ".join(r["rules_fired"])
    assert len(r["rules_fired"]) == 3
    assert "close" in joined and "sma200" in joined
    assert "sma50" in joined and "ret_21_pct" in joined and "> +2%" in joined
    assert r["classification"] == "interpreted"
    assert r["as_of_utc"] == pd.Timestamp(BULLISH_DF.index[-1]).isoformat()
    assert i["bars"] == 250 and i["lookback"] == 252
    assert "note" not in r


def test_bearish_regime():
    r = detect_regime(BEARISH_DF)
    assert r["regime"] == "bearish"
    i = r["inputs"]
    assert i["close"] < i["sma200"]
    assert i["sma50"] < i["sma200"]
    assert i["ret_21_pct"] < -2.0
    joined = " ".join(r["rules_fired"])
    assert len(r["rules_fired"]) == 3
    assert "< -2%" in joined


def test_high_vol_fires_on_either_percentile_branch():
    r = detect_regime(HIGH_VOL_BOTH_DF)
    assert r["regime"] == "high_vol"
    i = r["inputs"]
    assert i["atr_pct_pctile"] >= 90.0
    assert i["realized_vol_pctile"] >= 90.0
    joined = " ".join(r["rules_fired"])
    assert "atr_pct_pctile" in joined and "realized_vol_pctile" in joined
    assert ">= 90" in joined


def test_high_vol_atr_branch_only_and_flat_rv_scores_fifty():
    r = detect_regime(HIGH_VOL_ATR_ONLY_DF)
    assert r["regime"] == "high_vol"
    i = r["inputs"]
    assert i["atr_pct_pctile"] >= 90.0
    # flat closes -> every realized vol is 0 -> midrank percentile is exactly 50
    assert i["realized_vol_pctile"] == 50.0
    # only the atr branch is echoed
    assert len(r["rules_fired"]) == 1
    assert "atr_pct_pctile" in r["rules_fired"][0]
    assert "realized_vol" not in r["rules_fired"][0]


def test_high_vol_outranks_bullish_when_both_qualify():
    wide = detect_regime(RULE_ORDER_WIDE_DF)
    narrow = detect_regime(RULE_ORDER_NARROW_DF)
    # the wide frame satisfies every bullish input condition ...
    i = wide["inputs"]
    assert i["close"] > i["sma200"] and i["sma50"] > i["sma200"]
    assert i["ret_21_pct"] > 2.0
    # ... yet high_vol wins because it is first in the fixed rule order
    assert wide["regime"] == "high_vol"
    assert "atr_pct_pctile" in " ".join(wide["rules_fired"])
    # same trend shape without the vol spike reads bullish
    assert narrow["regime"] == "bullish"


def test_sideways_flat_frame_with_hand_computed_percentiles():
    r = detect_regime(FLAT_DF)
    assert r["regime"] == "sideways"
    i = r["inputs"]
    # constant atr_pct and constant realized vol: midrank of an all-ties window
    assert i["atr_pct_pctile"] == 50.0
    assert i["realized_vol_pctile"] == 50.0
    assert r["rules_fired"] == [
        "no high_vol/bullish/bearish condition met; defaulting to sideways"
    ]


def test_mid_length_frame_has_no_sma200_but_is_not_unknown():
    r = detect_regime(FLAT_100_DF)
    assert r["regime"] == "sideways"
    assert r["inputs"]["sma200"] is None
    assert r["inputs"]["sma50"] == pytest.approx(100.0)
    assert r["inputs"]["bars"] == 100
    assert "note" not in r


def test_exactly_60_bars_is_the_boundary_not_unknown():
    r = detect_regime(FLAT_60_DF)
    assert r["regime"] != "unknown"
    assert r["inputs"]["bars"] == 60


def test_short_frame_is_unknown_with_note():
    r = detect_regime(SHORT_42_DF)
    assert r["regime"] == "unknown"
    assert r["rules_fired"] == ["insufficient history: 42 bars < 60"]
    assert "insufficient history (42 < 60 bars)" in r["note"]
    assert r["inputs"]["bars"] == 42
    assert r["classification"] == "interpreted"


def test_empty_frame_is_unknown_with_null_inputs():
    r = detect_regime(EMPTY_DF)
    assert r["regime"] == "unknown"
    assert r["as_of_utc"] is None
    i = r["inputs"]
    assert i["bars"] == 0
    for key in ("close", "sma50", "sma200", "atr_pct", "atr_pct_pctile",
                "realized_vol_20", "realized_vol_pctile", "ret_21_pct"):
        assert i[key] is None
    assert "note" in r


def test_unusable_benchmark_frames_are_unknown():
    for bad in (None, "not a frame"):
        r = detect_regime(bad)
        assert r["regime"] == "unknown"
        assert r["rules_fired"] == ["benchmark frame unusable (no close column)"]
        assert "no usable close column" in r["note"]
        assert r["inputs"]["bars"] == 0
        assert r["as_of_utc"] is None
    # a real frame whose close column is unusable still reports its true last
    # bar as as_of_utc (the timestamp exists; the degradation is in the note)
    no_close = make_frame([100.0] * 70).drop(columns=["close"])
    r = detect_regime(no_close)
    assert r["regime"] == "unknown"
    assert r["rules_fired"] == ["benchmark frame unusable (no close column)"]
    assert "no usable close column" in r["note"]
    assert r["inputs"]["bars"] == 0
    assert r["as_of_utc"] == pd.Timestamp(no_close.index[-1]).isoformat()


def test_missing_high_low_degrades_atr_only():
    df = make_frame(chain(("r", 250, 0.004))).drop(columns=["high", "low", "volume"])
    r = detect_regime(df)
    assert "high/low columns missing" in r["note"]
    i = r["inputs"]
    assert i["atr_pct"] is None and i["atr_pct_pctile"] is None
    # the close-only branches still work
    assert i["realized_vol_20"] is not None
    assert r["regime"] == "bullish"  # steady rise, no vol spike possible


def test_lookback_parameter_and_validation():
    r = detect_regime(BULLISH_DF, lookback=60)
    assert r["regime"] == "bullish"
    assert r["inputs"]["lookback"] == 60
    for bad in (0, -5):
        with pytest.raises(ValueError, match="lookback must be >= 1"):
            detect_regime(BULLISH_DF, lookback=bad)


def test_as_of_utc_falls_back_to_symbol_frame():
    r = detect_regime(EMPTY_DF, symbol_frame=make_frame(chain(("r", 30, 0.002))))
    assert r["regime"] == "unknown"
    sym_last = make_frame(chain(("r", 30, 0.002))).index[-1]
    assert r["as_of_utc"] == pd.Timestamp(sym_last).isoformat()


def test_inputs_key_set_is_stable():
    r = detect_regime(BULLISH_DF)
    assert set(r["inputs"].keys()) == {
        "close", "sma50", "sma200", "atr_pct", "atr_pct_pctile",
        "realized_vol_20", "realized_vol_pctile", "ret_21_pct", "bars", "lookback",
    }


def test_volume_and_column_case_do_not_change_the_regime():
    normal = detect_regime(BULLISH_DF)
    zero_vol = detect_regime(BULLISH_DF.assign(volume=0.0))
    assert zero_vol["regime"] == normal["regime"]
    assert zero_vol["rules_fired"] == normal["rules_fired"]
    assert zero_vol["inputs"] == normal["inputs"]
    upper = detect_regime(BULLISH_DF.rename(columns=str.upper))
    assert upper["regime"] == normal["regime"]
    assert upper["inputs"] == normal["inputs"]


def test_detect_regime_does_not_mutate_frames():
    bench = BULLISH_DF.copy(deep=True)
    sym = make_frame(chain(("r", 250, 0.002))).copy(deep=True)
    bench_copy, sym_copy = bench.copy(deep=True), sym.copy(deep=True)
    detect_regime(bench, symbol_frame=sym)
    pd.testing.assert_frame_equal(bench, bench_copy)
    pd.testing.assert_frame_equal(sym, sym_copy)


# --------------------------------------------------------------------------- #
# detect_regime — symbol_trend never changes the market regime
# --------------------------------------------------------------------------- #
def test_symbol_trend_absent_by_default():
    assert detect_regime(BULLISH_DF)["symbol_trend"] is None
    assert detect_regime(BULLISH_DF, symbol_frame=None)["symbol_trend"] is None
    no_close = make_frame(chain(("r", 250, 0.002))).drop(columns=["close"])
    assert detect_regime(BULLISH_DF, symbol_frame=no_close)["symbol_trend"] is None


def test_symbol_trend_long_frame_ladder():
    up = detect_regime(FLAT_DF, symbol_frame=make_frame(chain(("r", 250, 0.002))))
    assert up["symbol_trend"] == {"trend": "up"}
    down = detect_regime(FLAT_DF, symbol_frame=make_frame(chain(("f", 250, 0.002))))
    assert down["symbol_trend"] == {"trend": "down"}
    flat = detect_regime(FLAT_DF, symbol_frame=make_frame([100.0] * 250))
    assert flat["symbol_trend"] == {"trend": "flat"}


def test_symbol_trend_shorter_tiers():
    up60 = detect_regime(FLAT_DF, symbol_frame=make_frame(chain(("r", 60, 0.002))))
    assert up60["symbol_trend"]["trend"] == "up"
    up25 = detect_regime(FLAT_DF, symbol_frame=make_frame(chain(("r", 25, 0.002))))
    assert up25["symbol_trend"]["trend"] == "up"
    tiny = detect_regime(FLAT_DF, symbol_frame=make_frame(chain(("r", 10, 0.002))))
    assert tiny["symbol_trend"]["trend"] == "flat"
    assert "insufficient bars" in tiny["symbol_trend"]["note"]


def test_symbol_trend_never_changes_market_regime():
    without = detect_regime(BULLISH_DF)
    with_down = detect_regime(
        BULLISH_DF, symbol_frame=make_frame(chain(("f", 250, 0.002)))
    )
    assert with_down["regime"] == without["regime"] == "bullish"
    assert with_down["symbol_trend"] == {"trend": "down"}
    assert with_down["rules_fired"] == without["rules_fired"]


# --------------------------------------------------------------------------- #
# divergence_scan — all four types, both indicators, pivot-confirmed
# --------------------------------------------------------------------------- #
def test_regular_bullish_on_rsi_and_macd_histogram():
    df = make_frame(RB3)
    scan = divergence_scan(df)
    rb_rsi = _find(scan, "regular_bullish", "rsi")
    rb_macd = _find(scan, "regular_bullish", "macd_histogram")
    assert len(rb_rsi) == 1 and len(rb_macd) == 1
    for e in (rb_rsi[0], rb_macd[0]):
        # pivots at bars 54 and 80 of the synthetic frame
        assert e["ts"] == (df.index[54], df.index[80])
        assert e["prices"][0] == pytest.approx(df["close"].iloc[54])
        assert e["prices"][1] == pytest.approx(df["close"].iloc[80])
        assert e["prices"][1] < e["prices"][0]  # price lower low
    assert scan["active_bullish"] is True
    assert scan["classification"] == "interpreted"
    assert scan["as_of_utc"] == pd.Timestamp(df.index[-1]).isoformat()


def test_regular_bearish_on_rsi():
    df = make_frame(RBEAR)
    scan = divergence_scan(df)
    bear = _find(scan, "regular_bearish", "rsi")
    assert len(bear) == 1
    e = bear[0]
    assert e["ts"] == (df.index[54], df.index[109])
    assert e["prices"][1] > e["prices"][0]  # price higher high
    assert scan["active_bearish"] is True


def test_hidden_bullish_higher_low_lower_oscillator_low():
    df = make_frame(HB3)
    scan = divergence_scan(df)
    hb_rsi = _find(scan, "hidden_bullish", "rsi")
    hb_macd = _find(scan, "hidden_bullish", "macd_histogram")
    assert len(hb_rsi) == 1 and len(hb_macd) == 1
    for e in (hb_rsi[0], hb_macd[0]):
        assert e["ts"] == (df.index[46], df.index[85])
        assert e["prices"][1] > e["prices"][0]  # price HIGHER low
    assert scan["active_bullish"] is True


def test_hidden_bearish_lower_high_higher_oscillator_high():
    df = make_frame(HBE3)
    scan = divergence_scan(df)
    hbe_rsi = _find(scan, "hidden_bearish", "rsi")
    hbe_macd = _find(scan, "hidden_bearish", "macd_histogram")
    assert len(hbe_rsi) == 1 and len(hbe_macd) == 1
    for e in (hbe_rsi[0], hbe_macd[0]):
        assert e["ts"] == (df.index[46], df.index[85])
        assert e["prices"][1] < e["prices"][0]  # price LOWER high
    assert scan["active_bearish"] is True


def test_event_structure_and_definition_consistency():
    """Every event: exact key set, frame-index timestamps, prices == closes at
    the pivot bars, and the price relation implied by its type."""
    for closes in (RB3, HB3, HBE3, RBEAR):
        df = make_frame(closes)
        scan = divergence_scan(df)
        assert _events(scan), f"expected events for frame ending {closes[-1]:.2f}"
        for e in _events(scan):
            assert set(e.keys()) == {"type", "indicator", "ts", "prices"}
            assert e["indicator"] in ("rsi", "macd_histogram")
            assert isinstance(e["ts"], tuple) and len(e["ts"]) == 2
            for t in e["ts"]:
                assert isinstance(t, pd.Timestamp) and t in df.index
            i1 = df.index.get_loc(e["ts"][0])
            i2 = df.index.get_loc(e["ts"][1])
            assert i1 < i2
            c1, c2 = float(df["close"].iloc[i1]), float(df["close"].iloc[i2])
            assert e["prices"] == pytest.approx((c1, c2))
            t = e["type"]
            assert t.split("_")[0] in ("regular", "hidden")
            if t == "regular_bullish":
                assert c2 < c1  # price lower low
            elif t == "regular_bearish":
                assert c2 > c1  # price higher high
            elif t == "hidden_bullish":
                assert c2 > c1  # price higher low
            elif t == "hidden_bearish":
                assert c2 < c1  # price lower high
            else:
                pytest.fail(f"unexpected event type {t}")


def test_most_recent_is_latest_end_with_deterministic_tie_break():
    df = make_frame(RB3)
    scan = divergence_scan(df)
    mr = scan["most_recent"]
    # rsi and macd regular_bullish both end at bar 80; rsi comes first in the
    # documented deterministic order (rsi regular, rsi hidden, macd regular, ...)
    assert mr["type"] == "regular_bullish"
    assert mr["indicator"] == "rsi"
    assert df.index.get_loc(mr["ts"][1]) == 80
    latest_end = max(df.index.get_loc(e["ts"][1]) for e in _events(scan))
    assert df.index.get_loc(mr["ts"][1]) == latest_end


def test_monotonic_frame_has_no_divergences():
    df = make_frame(MONOTONIC)
    scan = divergence_scan(df)
    assert scan["rsi"] == [] and scan["macd_histogram"] == []
    assert scan["active_bullish"] is False and scan["active_bearish"] is False
    assert scan["most_recent"] is None
    assert "note" not in scan
    assert scan["classification"] == "interpreted"
    assert scan["as_of_utc"] == pd.Timestamp(df.index[-1]).isoformat()


def test_no_look_ahead_unconfirmed_pivot_is_ignored():
    df_full = make_frame(RB3)
    full = divergence_scan(df_full)
    assert _find(full, "regular_bullish")
    # truncate so the second low (bar 80) is the LAST bar: the pivot needs
    # bar 80 + window(3) <= len-1 to confirm, so regular_bullish must vanish
    df_trunc = make_frame(RB3[:81])
    trunc = divergence_scan(df_trunc)
    assert not _find(trunc, "regular_bullish")


def test_lookback_parameter_changes_the_scanned_window():
    df = make_frame(RB3)
    assert not _events(divergence_scan(df, lookback=30))  # low1 at bar 54 outside tail
    assert _find(divergence_scan(df, lookback=90), "regular_bullish")


def test_window_parameter_and_validation():
    df = make_frame(HB3)
    wide = divergence_scan(df, window=5)
    assert set(wide.keys()) >= {"rsi", "macd_histogram", "active_bullish", "active_bearish"}
    assert wide["active_bullish"] is True
    for bad in (0, -2):
        with pytest.raises(ValueError, match="window must be >= 1"):
            divergence_scan(df, window=bad)
    with pytest.raises(ValueError, match="lookback must be >= 1"):
        divergence_scan(df, lookback=0)


def test_rsi_n_parameter_is_honored():
    df = make_frame(RB3)
    scan = divergence_scan(df, rsi_n=7)
    assert set(scan.keys()) == {
        "rsi", "macd_histogram", "active_bullish", "active_bearish",
        "most_recent", "classification", "as_of_utc",
    }
    assert len(scan["rsi"]) >= 1


def test_empty_frame_scan_is_documented():
    scan = divergence_scan(make_frame([]))
    assert scan["rsi"] == [] and scan["macd_histogram"] == []
    assert scan["active_bullish"] is False and scan["active_bearish"] is False
    assert scan["most_recent"] is None
    assert scan["as_of_utc"] is None
    assert scan["classification"] == "interpreted"
    assert scan["note"] == "empty frame; no divergence scan possible"


def test_tiny_frame_scan_is_documented():
    scan = divergence_scan(make_frame([100.0, 101.0, 99.0, 102.0, 98.0]))
    assert scan["rsi"] == [] and scan["macd_histogram"] == []
    assert scan["most_recent"] is None
    assert "frame too short" in scan["note"]
    assert scan["as_of_utc"] is not None


def test_invalid_scan_inputs_raise():
    good = make_frame(RB3)
    with pytest.raises(ValueError, match="DataFrame"):
        divergence_scan(None)
    with pytest.raises(ValueError, match="DataFrame"):
        divergence_scan([1, 2, 3])
    with pytest.raises(ValueError, match="close"):
        divergence_scan(good.drop(columns=["close"]))
    with pytest.raises(ValueError, match="rsi_n must be >= 1"):
        divergence_scan(good, rsi_n=0)


def test_scan_ignores_volume_and_uses_close_only():
    df = make_frame(RB3)
    base = divergence_scan(df)
    zero_vol = divergence_scan(df.assign(volume=0.0))
    assert zero_vol == base
    close_only = divergence_scan(df.drop(columns=["high", "low", "volume"]))
    assert [(e["type"], e["indicator"], e["ts"]) for e in _events(close_only)] == [
        (e["type"], e["indicator"], e["ts"]) for e in _events(base)
    ]


def test_scan_handles_nan_closes_without_fabricating():
    closes = list(RB3)
    for k in (50, 60, 70):
        closes[k] = np.nan
    df = make_frame(closes)
    scan = divergence_scan(df)
    assert scan["classification"] == "interpreted"
    assert isinstance(scan["rsi"], list) and isinstance(scan["macd_histogram"], list)
    for e in _events(scan):
        assert np.isfinite(e["prices"]).all()


def test_scan_does_not_mutate_frame():
    df = make_frame(RB3)
    df_copy = df.copy(deep=True)
    divergence_scan(df)
    pd.testing.assert_frame_equal(df, df_copy)


def test_regular_divergences_reuse_analysis_detect_divergence():
    # contract: reuse analysis.detect_divergence for the regular variants;
    # only the hidden variants are implemented locally
    assert RG.detect_divergence is A.detect_divergence
    assert not hasattr(RG, "_regular_divergences")