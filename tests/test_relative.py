"""Synthetic-data tests for stocklens.relative (no network).

All frames are deterministic constructions; every numeric assertion is either
hand-computed from the synthetic closes or derived from the frozen contract
formula (close[-1]/close[-w] - 1, RS = sym ratio / bench ratio).
"""
import numpy as np
import pandas as pd
import pytest

from stocklens.relative import SECTOR_ETF_MAP, performance_table, relative_strength


def make_df(close, spread=0.005, volume=None, start="2024-01-02", freq="B"):
    """OHLCV frame from a close vector (multiplicative high/low spread)."""
    close = np.asarray(close, dtype=float)
    n = len(close)
    idx = pd.date_range(start, periods=n, freq=freq)
    vol = (
        np.full(n, 1_000_000.0)
        if volume is None
        else np.asarray(volume, dtype=float)
    )
    return pd.DataFrame(
        {
            "open": close,
            "high": close * (1.0 + spread),
            "low": close * (1.0 - spread),
            "close": close,
            "volume": vol,
        },
        index=idx,
    )


def rise(n, g=0.004, start_px=100.0):
    px = start_px
    out = []
    for _ in range(n):
        px *= 1.0 + g
        out.append(px)
    return out


# --------------------------------------------------------------------------- #
# SECTOR_ETF_MAP
# --------------------------------------------------------------------------- #
def test_sector_etf_map_matches_frozen_contract():
    assert SECTOR_ETF_MAP == {
        "Technology": "XLK",
        "Financials": "XLF",
        "Energy": "XLE",
        "Health Care": "XLV",
        "Industrials": "XLI",
        "Consumer Discretionary": "XLY",
        "Consumer Staples": "XLP",
        "Utilities": "XLU",
        "Materials": "XLB",
        "Real Estate": "XLRE",
        "Communication Services": "XLC",
    }
    assert len(SECTOR_ETF_MAP) == 11  # exactly the 11 GICS sectors


# --------------------------------------------------------------------------- #
# performance_table
# --------------------------------------------------------------------------- #
def test_performance_table_exact_returns_hand_computed():
    a = make_df([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    b = make_df([100.0, 102.0, 99.0, 99.0, 101.0, 99.0])
    res = performance_table({"A": a, "B": b}, windows=(3, 2))
    # window 3: base = iloc[-3]; window 2: base = iloc[-2]
    assert res["windows"]["3"]["A"] == pytest.approx((15.0 / 13.0 - 1.0) * 100.0)
    assert res["windows"]["3"]["B"] == pytest.approx((99.0 / 99.0 - 1.0) * 100.0)
    assert res["windows"]["3"]["B"] == 0.0
    assert res["windows"]["2"]["A"] == pytest.approx((15.0 / 14.0 - 1.0) * 100.0)
    assert res["windows"]["2"]["B"] == pytest.approx((99.0 / 101.0 - 1.0) * 100.0)
    assert res["windows"]["2"]["B"] < 0.0
    # window keys are strings, labels/aligned_bars/classification per contract
    assert set(res["windows"].keys()) == {"3", "2"}
    assert res["labels"] == ["A", "B"]
    assert res["aligned_bars"] == 6
    assert res["classification"] == "measured"
    assert res["as_of_utc"] == pd.Timestamp(a.index[-1]).isoformat()
    assert "note" not in res


def test_performance_table_structure_and_default_windows():
    df = make_df(rise(30))
    res = performance_table({"X": df})
    assert set(res["windows"].keys()) == {"21", "63", "126"}
    # 30 aligned bars: 21 computable, 63/126 null (never fabricated)
    assert res["windows"]["21"]["X"] == pytest.approx(
        (df["close"].iloc[-1] / df["close"].iloc[-21] - 1.0) * 100.0
    )
    assert res["windows"]["63"]["X"] is None
    assert res["windows"]["126"]["X"] is None
    assert res["aligned_bars"] == 30


def test_performance_table_nan_and_zero_base_yield_none():
    good = make_df([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    # NaN sits exactly at the window-3 base (iloc[-3]) -> null, never invented
    nan_base = make_df([10.0, 11.0, 12.0, np.nan, 14.0, 15.0])
    zero_base = make_df([100.0, 102.0, 99.0, 0.0, 101.0, 99.0])
    res = performance_table(
        {"good": good, "nan_base": nan_base, "zero_base": zero_base}, windows=(3,)
    )
    assert res["windows"]["3"]["good"] == pytest.approx((15.0 / 13.0 - 1.0) * 100.0)
    assert res["windows"]["3"]["nan_base"] is None
    assert res["windows"]["3"]["zero_base"] is None


def test_performance_table_empty_input():
    res = performance_table({})
    assert res["labels"] == []
    assert res["aligned_bars"] == 0
    assert res["as_of_utc"] is None
    assert res["classification"] == "measured"
    assert set(res["windows"].keys()) == {"21", "63", "126"}
    assert all(row == {} for row in res["windows"].values())
    assert "no frames supplied" in res["note"]


def test_performance_table_empty_frame_participates_in_join():
    a = make_df(rise(30))
    empty = make_df([])
    assert len(empty) == 0 and "close" in empty.columns
    res = performance_table({"A": a, "B": empty})
    # the empty index inner-joins to nothing: every window null, nothing invented
    assert res["aligned_bars"] == 0
    assert res["as_of_utc"] is None
    assert res["labels"] == ["A", "B"]
    assert all(v is None for v in res["windows"]["21"].values())
    assert "no common timestamps" in res["note"]


def test_performance_table_disjoint_timestamps():
    a = make_df(rise(30), start="2024-01-02")
    b = make_df(rise(30, start_px=50.0), start="2024-06-03")
    assert len(a.index.intersection(b.index)) == 0
    res = performance_table({"A": a, "B": b})
    assert res["aligned_bars"] == 0
    assert res["as_of_utc"] is None
    assert all(v is None for row in res["windows"].values() for v in row.values())
    assert "no common timestamps" in res["note"]


def test_performance_table_misaligned_partial_overlap():
    a = make_df(rise(40), start="2024-01-02")
    b = make_df(rise(40, start_px=200.0), start="2024-02-15")
    common = a.index.intersection(b.index, sort=True)
    assert 0 < len(common) < 40
    res = performance_table({"A": a, "B": b}, windows=(5,))
    assert res["aligned_bars"] == len(common)
    # returns are computed over the common (inner-joined) bars only; window
    # w uses base = iloc[-w] of the reindexed close series
    exp_a = (
        a["close"].reindex(common).iloc[-1] / a["close"].reindex(common).iloc[-5] - 1.0
    ) * 100.0
    exp_b = (
        b["close"].reindex(common).iloc[-1] / b["close"].reindex(common).iloc[-5] - 1.0
    ) * 100.0
    assert res["windows"]["5"]["A"] == pytest.approx(exp_a)
    assert res["windows"]["5"]["B"] == pytest.approx(exp_b)
    assert res["as_of_utc"] == pd.Timestamp(common[-1]).isoformat()


def test_performance_table_excludes_unusable_labels():
    good = make_df(rise(30))
    no_close = good.drop(columns=["close", "high", "low"])
    res = performance_table({"A": good, "B": None, "C": [1, 2, 3], "D": no_close})
    assert res["labels"] == ["A"]
    assert res["aligned_bars"] == 30
    assert "B (" in res["note"] and "C (" in res["note"] and "D (" in res["note"]
    assert "excluded" in res["note"]


def test_performance_table_invalid_windows_raise():
    df = make_df(rise(30))
    with pytest.raises(ValueError, match="window must be >= 1"):
        performance_table({"A": df}, windows=(0,))
    with pytest.raises(ValueError, match="window must be >= 1"):
        performance_table({"A": df}, windows=(-5,))
    with pytest.raises(ValueError, match="window must be an integer"):
        performance_table({"A": df}, windows=("x",))


def test_performance_table_does_not_mutate_frames():
    a = make_df(rise(30))
    b = make_df(rise(30, start_px=50.0))
    a_copy, b_copy = a.copy(deep=True), b.copy(deep=True)
    performance_table({"A": a, "B": b})
    pd.testing.assert_frame_equal(a, a_copy)
    pd.testing.assert_frame_equal(b, b_copy)


# --------------------------------------------------------------------------- #
# relative_strength
# --------------------------------------------------------------------------- #
def test_relative_strength_exact_rs_hand_computed():
    sym = make_df([10.0, 12.0, 15.0])
    bench = make_df([100.0, 100.0, 110.0])
    res = relative_strength(sym, {"SPY": bench}, windows=(2, 3))
    entry = res["benchmarks"]["SPY"]
    # rs_w = (sym[-1]/sym[-w]) / (bench[-1]/bench[-w])
    assert entry["rs_3"] == pytest.approx((15.0 / 10.0) / (110.0 / 100.0))
    assert entry["rs_2"] == pytest.approx((15.0 / 12.0) / (110.0 / 100.0))
    assert entry["outperformed_3"] is True
    assert entry["outperformed_2"] is True
    # overall = mean of every computable per-window RS ratio
    assert res["overall"] == pytest.approx(
        ((15.0 / 10.0) / 1.1 + (15.0 / 12.0) / 1.1) / 2.0
    )
    assert res["overall"] == pytest.approx(1.25)
    # only 3 aligned bars -> SMA50 read unavailable
    assert entry["vs_sma50"] is None
    assert res["classification"] == "measured"
    assert res["as_of_utc"] == pd.Timestamp(sym.index[-1]).isoformat()
    assert set(entry.keys()) == {"rs_2", "rs_3", "vs_sma50", "outperformed_2", "outperformed_3"}


def test_relative_strength_tie_is_not_outperformance():
    closes = rise(60)
    sym = make_df(closes)
    bench = make_df(closes)  # identical -> RS line constant at 1.0
    res = relative_strength(sym, {"B": bench}, windows=(21,))
    entry = res["benchmarks"]["B"]
    assert entry["rs_21"] == pytest.approx(1.0)
    assert entry["outperformed_21"] is False  # strict > 1.0 required
    # constant RS line: last == SMA50 -> ties count as "above"
    assert entry["vs_sma50"] == "above"
    assert res["overall"] == pytest.approx(1.0)


def test_relative_strength_vs_sma50_above_and_below():
    flat = make_df([100.0] * 60)
    above = make_df(rise(60, g=0.01))  # symbol compounds up vs flat benchmark
    below = make_df([100.0 * (1.0 - 0.01) ** (k + 1) for k in range(60)])
    r_above = relative_strength(above, {"F": flat}, windows=(21,))["benchmarks"]["F"]
    r_below = relative_strength(below, {"F": flat}, windows=(21,))["benchmarks"]["F"]
    assert r_above["vs_sma50"] == "above"  # rising RS line above its SMA50
    assert r_above["rs_21"] > 1.0 and r_above["outperformed_21"] is True
    assert r_below["vs_sma50"] == "below"  # falling RS line below its SMA50
    assert r_below["rs_21"] < 1.0 and r_below["outperformed_21"] is False


def test_relative_strength_overall_is_mean_across_benchmarks():
    sym = make_df([10.0, 11.0])
    b1 = make_df([100.0, 100.0])  # rs = 1.1 / 1.0 = 1.1
    b2 = make_df([100.0, 110.0])  # rs = 1.1 / 1.1 = 1.0
    res = relative_strength(sym, {"B1": b1, "B2": b2}, windows=(2,))
    assert res["benchmarks"]["B1"]["rs_2"] == pytest.approx(1.1)
    assert res["benchmarks"]["B2"]["rs_2"] == pytest.approx(1.0)
    assert res["benchmarks"]["B2"]["outperformed_2"] is False  # tie
    assert res["overall"] == pytest.approx(1.05)


def test_relative_strength_no_benchmarks():
    sym = make_df(rise(30))
    for empty in ({}, None):
        res = relative_strength(sym, empty)
        assert res["benchmarks"] == {}
        assert res["overall"] is None
        assert res["classification"] == "measured"
        assert "no benchmark frames supplied" in res["note"]
        assert res["as_of_utc"] == pd.Timestamp(sym.index[-1]).isoformat()


def test_relative_strength_unusable_symbol_frame():
    bench = make_df(rise(30))
    res = relative_strength(None, {"SPY": bench})
    assert res["benchmarks"] == {}
    assert res["overall"] is None
    assert "symbol frame has no usable close column" in res["note"]
    # as_of falls back to the benchmark frames' latest last-bar
    assert res["as_of_utc"] == pd.Timestamp(bench.index[-1]).isoformat()
    no_close = relative_strength(bench.drop(columns=["close"]), {"SPY": bench})
    assert no_close["benchmarks"] == {}


def test_relative_strength_unusable_benchmark_stays_listed():
    sym = make_df(rise(30))
    bad = make_df(rise(30)).drop(columns=["close"])
    res = relative_strength(sym, {"GOOD": make_df(rise(30)), "BAD": bad})
    bad_entry = res["benchmarks"]["BAD"]
    assert bad_entry["rs_21"] is None and bad_entry["vs_sma50"] is None
    assert bad_entry["outperformed_21"] is None
    assert "BAD" in res["note"] and "unusable" in res["note"]
    # the good benchmark is still computed
    assert res["benchmarks"]["GOOD"]["rs_21"] is not None
    assert res["overall"] == pytest.approx(res["benchmarks"]["GOOD"]["rs_21"])


def test_relative_strength_benchmark_without_aligned_bars():
    sym = make_df(rise(30), start="2024-01-02")
    bench = make_df(rise(30, start_px=50.0), start="2024-06-03")
    res = relative_strength(sym, {"SPY": bench})
    entry = res["benchmarks"]["SPY"]
    assert entry["rs_21"] is None and entry["vs_sma50"] is None
    assert entry["outperformed_21"] is None
    assert res["overall"] is None
    assert "no aligned bars" in res["note"]


def test_relative_strength_short_frame_null_per_window():
    sym = make_df(rise(40))
    bench = make_df(rise(40, start_px=50.0))
    res = relative_strength(sym, {"SPY": bench}, windows=(21, 63))
    entry = res["benchmarks"]["SPY"]
    # 40 aligned bars: window 21 computable, 63 null; SMA50 read unavailable
    assert entry["rs_21"] == pytest.approx(
        (sym["close"].iloc[-1] / sym["close"].iloc[-21])
        / (bench["close"].iloc[-1] / bench["close"].iloc[-21])
    )
    assert entry["rs_63"] is None
    assert entry["outperformed_63"] is None
    assert entry["vs_sma50"] is None
    assert res["overall"] == pytest.approx(entry["rs_21"])  # only one computable ratio


def test_relative_strength_zero_base_prices_yield_none():
    sym = make_df([10.0, 11.0, 12.0])
    zero_bench = make_df([0.0, 100.0, 110.0])  # bench base for window 3 is 0
    res = relative_strength(sym, {"Z": zero_bench}, windows=(3,))
    entry = res["benchmarks"]["Z"]
    assert entry["rs_3"] is None
    assert entry["outperformed_3"] is None
    assert res["overall"] is None
    zero_sym = make_df([0.0, 11.0, 12.0])
    res2 = relative_strength(zero_sym, {"S": make_df([100.0, 100.0, 100.0])}, windows=(3,))
    assert res2["benchmarks"]["S"]["rs_3"] is None


def test_relative_strength_misaligned_benchmark_uses_intersection():
    sym = make_df(rise(40), start="2024-01-02")
    bench = make_df(rise(40, start_px=50.0), start="2024-02-15")
    common = sym.index.intersection(bench.index, sort=True)
    assert 0 < len(common) < 40
    res = relative_strength(sym, {"SPY": bench}, windows=(5, 63))
    entry = res["benchmarks"]["SPY"]
    sa = sym.reindex(common)
    ba = bench.reindex(common)
    assert entry["rs_5"] == pytest.approx(
        (sa.iloc[-1] / sa.iloc[-6]) / (ba.iloc[-1] / ba.iloc[-6])
    )
    assert entry["rs_63"] is None  # fewer than 63 aligned bars
    assert res["overall"] == pytest.approx(entry["rs_5"])


def test_relative_strength_invalid_windows_raise():
    sym = make_df(rise(30))
    bench = make_df(rise(30))
    with pytest.raises(ValueError, match="window must be >= 1"):
        relative_strength(sym, {"B": bench}, windows=(0,))


def test_relative_strength_volume_and_column_case_are_irrelevant():
    closes = rise(60)
    normal = relative_strength(make_df(closes), {"B": make_df(closes)}, windows=(21,))
    zero_vol = relative_strength(
        make_df(closes, volume=np.zeros(60)),
        {"B": make_df(closes, volume=np.zeros(60))},
        windows=(21,),
    )
    assert zero_vol == normal  # volume never enters RS math
    upper_sym = make_df(closes).rename(columns=str.upper)
    upper_bench = make_df(closes).rename(columns=str.upper)
    upper = relative_strength(upper_sym, {"B": upper_bench}, windows=(21,))
    assert upper["benchmarks"]["B"]["rs_21"] == pytest.approx(
        normal["benchmarks"]["B"]["rs_21"]
    )


def test_relative_strength_does_not_mutate_frames():
    sym = make_df(rise(60))
    bench = make_df(rise(60, start_px=50.0))
    sym_copy, bench_copy = sym.copy(deep=True), bench.copy(deep=True)
    relative_strength(sym, {"SPY": bench})
    pd.testing.assert_frame_equal(sym, sym_copy)
    pd.testing.assert_frame_equal(bench, bench_copy)