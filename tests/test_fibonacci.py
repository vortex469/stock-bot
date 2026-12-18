"""Offline deterministic tests for stocklens.fibonacci (v0.3 contract, section B).

No network. Synthetic frames built from constants/linspace — no RNG.
Hand-computable spot checks per contract global rule 7.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stocklens.fibonacci import (
    fib_analysis,
    fib_extensions,
    fib_retracements,
    find_swings,
)


def _frame(highs, lows, closes=None, volumes=None, start="2024-01-01"):
    idx = pd.date_range(start, periods=len(highs), freq="h", tz="UTC")
    n = len(highs)
    df = pd.DataFrame(
        {
            "open": closes if closes is not None else highs,
            "high": highs,
            "low": lows,
            "close": closes if closes is not None else highs,
            "volume": volumes if volumes is not None else [100.0] * n,
        },
        index=idx,
    )
    return df


# ---------------------------------------------------------------- find_swings


def test_find_swings_hand_computed():
    """window=2, n=9: unique pivot high at idx 3 (10.0), unique pivot low at
    idx 5 (4.0). Bars with tied extremes inside the window are excluded."""
    highs = [1, 2, 3, 10, 3, 2, 1, 2, 3]
    lows = [9, 8, 7, 6, 5, 4, 5, 6, 7]
    df = _frame(highs, lows)
    swings = find_swings(df, window=2)
    assert [(s["kind"], s["idx"], s["price"]) for s in swings] == [
        ("high", 3, 10.0),
        ("low", 5, 4.0),
    ]
    assert swings[0]["ts"] == df.index[3]
    assert swings[1]["ts"] == df.index[5]


def test_find_swings_no_lookahead_unconfirmable_extreme_excluded():
    """n=12, window=2 -> checkable i in [2, 9]. The global max high (99) sits
    at the LAST bar (idx 11): it can never be confirmed inside the frame and
    must not be reported. The confirmed pivot high at idx 3 (10.0) is."""
    highs = [1, 2, 1, 10, 1, 1, 1, 1, 1, 1, 1, 99]
    lows = [9] * 12  # flat -> plateau extremes are never unique
    df = _frame(highs, lows)
    swings = find_swings(df, window=2)
    assert [(s["kind"], s["idx"], s["price"]) for s in swings] == [
        ("high", 3, 10.0),
    ]
    assert 99.0 not in [s["price"] for s in swings]


def test_find_swings_boundary_pivot_included():
    """A pivot exactly at i = n-1-window (idx 9 for n=12, window=2) has its
    full right window inside the frame -> confirmed and reported."""
    highs = [1, 2, 1, 1, 1, 1, 1, 1, 1, 10, 5, 4]
    lows = [9] * 12
    df = _frame(highs, lows)
    swings = find_swings(df, window=2)
    assert [(s["kind"], s["idx"], s["price"]) for s in swings] == [
        ("high", 9, 10.0),
    ]


def test_find_swings_ties_excluded():
    """Duplicate extremes within the window are not unique -> no pivot."""
    highs = [1, 2, 3, 3, 3, 2, 1]  # window=2: i=3 window [1..5] has two 3s
    lows = [9, 8, 7, 7, 7, 8, 9]
    df = _frame(highs, lows)
    assert find_swings(df, window=2) == []


def test_find_swings_flat_frame_empty():
    df = _frame([50.0] * 15, [50.0] * 15)
    assert find_swings(df, window=5) == []


def test_find_swings_short_frame_empty():
    df = _frame([1, 2, 3], [0, 1, 2])
    assert find_swings(df, window=5) == []  # n < 2*window+1
    assert find_swings(df.head(0), window=5) == []  # empty


def test_find_swings_invalid_window():
    df = _frame([1, 2, 3], [0, 1, 2])
    with pytest.raises(ValueError):
        find_swings(df, window=0)
    with pytest.raises(ValueError):
        find_swings(df, window=-3)


def test_find_swings_missing_column():
    df = _frame([1, 2, 3], [0, 1, 2]).drop(columns=["low"])
    with pytest.raises(ValueError, match="low"):
        find_swings(df, window=1)


def test_find_swings_sorted_by_ts():
    highs = [1, 2, 3, 10, 3, 2, 1, 2, 3, 4, 12, 4, 3]
    lows = [9, 8, 7, 6, 5, 4, 5, 6, 7, 8, 9, 8, 7]
    df = _frame(highs, lows)
    swings = find_swings(df, window=2)
    ts = [s["ts"] for s in swings]
    assert ts == sorted(ts)


# ----------------------------------------------------------- fib_retracements


def test_fib_retracements_hand_computed_up():
    """100 -> 50 swing, range 50, direction up: price = 100 - r*50."""
    out = fib_retracements(100.0, 50.0, "up")
    expected = {
        0.236: 88.2,
        0.382: 80.9,
        0.5: 75.0,
        0.618: 69.1,
        0.786: 60.7,
    }
    assert [lv["level"] for lv in out["levels"]] == list(expected)
    for lv in out["levels"]:
        assert lv["price"] == pytest.approx(expected[lv["level"]])
    assert out["swing_high"] == 100.0
    assert out["swing_low"] == 50.0
    assert out["range"] == pytest.approx(50.0)
    assert out["direction"] == "up"
    assert out["classification"] == "hypothetical"
    assert out["note"] == "reference levels, not predictions"


def test_fib_retracements_hand_computed_down():
    """100 -> 50 swing, direction down: price = 50 + r*50."""
    out = fib_retracements(100.0, 50.0, "down")
    expected = {
        0.236: 61.8,
        0.382: 69.1,
        0.5: 75.0,
        0.618: 80.9,
        0.786: 89.3,  # 50 + 0.786*50
    }
    for lv in out["levels"]:
        assert lv["price"] == pytest.approx(expected[lv["level"]])
    assert out["direction"] == "down"


def test_fib_retracements_mid_swing_half_is_midpoint():
    out = fib_retracements(100.0, 50.0)  # default direction up
    half = [lv for lv in out["levels"] if lv["level"] == 0.5][0]
    assert half["price"] == pytest.approx(75.0)


def test_fib_retracements_invalid_swing():
    with pytest.raises(ValueError):
        fib_retracements(50.0, 100.0)  # high < low
    with pytest.raises(ValueError):
        fib_retracements(50.0, 50.0)  # equal
    with pytest.raises(ValueError):
        fib_retracements("abc", 50.0)


def test_fib_retracements_invalid_direction():
    with pytest.raises(ValueError):
        fib_retracements(100.0, 50.0, "sideways")


# ------------------------------------------------------------- fib_extensions


def test_fib_extensions_hand_computed_up():
    """100 -> 50 swing up: price = 100 + (r-1)*50."""
    out = fib_extensions(100.0, 50.0, "up")
    expected = {1.272: 113.6, 1.618: 130.9, 2.618: 180.9}
    assert [lv["level"] for lv in out["levels"]] == list(expected)
    for lv in out["levels"]:
        assert lv["price"] == pytest.approx(expected[lv["level"]])
    assert out["direction"] == "up"
    assert out["classification"] == "hypothetical"
    assert out["note"] == "reference levels, not predictions"


def test_fib_extensions_hand_computed_down():
    """100 -> 50 swing down: price = 50 - (r-1)*50."""
    out = fib_extensions(100.0, 50.0, "down")
    expected = {1.272: 36.4, 1.618: 19.1, 2.618: -30.9}
    for lv in out["levels"]:
        assert lv["price"] == pytest.approx(expected[lv["level"]])


def test_fib_extensions_invalid_direction():
    with pytest.raises(ValueError):
        fib_extensions(100.0, 50.0, "left")


def test_fib_extensions_invalid_swing():
    with pytest.raises(ValueError):
        fib_extensions(50.0, 50.0, "up")


# --------------------------------------------------------------- fib_analysis


def _uptrend_frame():
    """window=5, n=15. Confirmed pivot low at idx 5 (10.0), confirmed pivot
    high at idx 9 (30.0). Latest close 23 sits between them; high comes after
    low -> direction 'up', range 20."""
    highs = [25, 24, 23, 22, 21, 15, 21, 22, 23, 30, 24, 24, 24, 24, 24]
    lows = [20, 19, 18, 17, 16, 10, 16, 17, 18, 19, 21, 21, 21, 21, 21]
    closes = [20, 19, 18, 17, 16, 10, 16, 17, 18, 28, 24, 23, 23, 23, 23]
    return _frame(highs, lows, closes)


def _downtrend_frame():
    """window=5, n=15. Confirmed pivot high at idx 5 (30.0), confirmed pivot
    low at idx 9 (10.0). Latest close 15; high comes before low -> direction
    'down', range 20."""
    highs = [24, 24, 24, 24, 24, 30, 23, 22, 21, 19, 18, 17, 16, 15, 16]
    lows = [22, 21, 20, 19, 18, 15, 14, 13, 12, 10, 11, 12, 13, 14, 15]
    closes = [23, 22, 21, 20, 19, 25, 18, 16, 14, 12, 11, 12, 13, 14, 15]
    return _frame(highs, lows, closes)


def test_fib_analysis_uptrend_hand_computed():
    df = _uptrend_frame()
    out = fib_analysis(df, lookback=120, window=5)
    assert out["classification"] == "hypothetical"
    assert out["note"] == "reference levels, not predictions"
    assert out["as_of_utc"] == df.index[-1].isoformat()

    swing = out["swing"]
    assert swing["kind"] == "up"
    assert swing["high_price"] == pytest.approx(30.0)
    assert swing["low_price"] == pytest.approx(10.0)
    assert swing["high_idx"] == 9
    assert swing["low_idx"] == 5
    assert swing["high_ts"] == df.index[9].isoformat()
    assert swing["low_ts"] == df.index[5].isoformat()
    assert swing["range"] == pytest.approx(20.0)

    # Retracements (up, range 20 from 30): 25.28, 22.36, 20, 17.64, 14.28
    levels = {lv["level"]: lv["price"] for lv in out["retracements"]["levels"]}
    assert levels[0.236] == pytest.approx(25.28)
    assert levels[0.382] == pytest.approx(22.36)
    assert levels[0.5] == pytest.approx(20.0)
    assert levels[0.618] == pytest.approx(17.64)
    assert levels[0.786] == pytest.approx(14.28)

    # Extensions (up): 35.44, 42.36, 62.36
    ext = {lv["level"]: lv["price"] for lv in out["extensions"]["levels"]}
    assert ext[1.272] == pytest.approx(35.44)
    assert ext[1.618] == pytest.approx(42.36)
    assert ext[2.618] == pytest.approx(62.36)
    assert out["extensions"]["direction"] == "up"

    # Nearest retracement to close 23 -> 0.382 @ 22.36
    near = out["nearest_retracement"]
    assert near["level"] == 0.382
    assert near["price"] == pytest.approx(22.36)
    assert near["distance"] == pytest.approx(0.64)
    assert near["distance_pct"] == pytest.approx((23 / 22.36 - 1) * 100)


def test_fib_analysis_downtrend_hand_computed():
    df = _downtrend_frame()
    out = fib_analysis(df, lookback=120, window=5)
    swing = out["swing"]
    assert swing["kind"] == "down"
    assert swing["high_price"] == pytest.approx(30.0)
    assert swing["low_price"] == pytest.approx(10.0)
    assert swing["high_idx"] == 5
    assert swing["low_idx"] == 9

    # Retracements (down, range 20 from 10): 14.72, 17.64, 20, 22.36, 25.72
    levels = {lv["level"]: lv["price"] for lv in out["retracements"]["levels"]}
    assert levels[0.236] == pytest.approx(14.72)
    assert levels[0.786] == pytest.approx(25.72)

    # Extensions (down): 4.56, -2.36, -22.36
    ext = {lv["level"]: lv["price"] for lv in out["extensions"]["levels"]}
    assert ext[1.272] == pytest.approx(4.56)
    assert ext[1.618] == pytest.approx(-2.36)
    assert ext[2.618] == pytest.approx(-22.36)

    # Nearest to close 15 -> 0.236 @ 14.72
    near = out["nearest_retracement"]
    assert near["level"] == 0.236
    assert near["price"] == pytest.approx(14.72)


def test_fib_analysis_no_lookahead_unconfirmed_extreme_ignored():
    """n=25, window=5. The global max high (100) sits at the LAST bar (idx
    24) — unconfirmable inside the frame — and must be ignored; the confirmed
    pivot high at idx 9 (30.0, window [4..14] unaffected by bars 20-24) and
    the confirmed pivot low at idx 5 (10.0) define the swing."""
    highs = [25, 24, 23, 22, 21, 15, 21, 22, 23, 30, 24, 24, 24, 24, 24,
             24, 24, 24, 24, 24, 24, 24, 24, 24, 100]
    lows = [20, 19, 18, 17, 16, 10, 16, 17, 18, 19, 21, 21, 21, 21, 21,
            21, 21, 21, 21, 21, 21, 21, 21, 21, 21]
    closes = [20, 19, 18, 17, 16, 10, 16, 17, 18, 28, 24, 23, 23, 23, 23,
              23, 23, 23, 23, 23, 23, 23, 23, 23, 23]
    df = _frame(highs, lows, closes)
    out = fib_analysis(df, lookback=120, window=5)
    assert out["swing"]["kind"] == "up"
    assert out["swing"]["high_price"] == pytest.approx(30.0)
    assert out["swing"]["high_idx"] == 9
    assert out["swing"]["low_price"] == pytest.approx(10.0)
    prices = [lv["price"] for lv in out["retracements"]["levels"]] + [
        lv["price"] for lv in out["extensions"]["levels"]
    ]
    assert 100.0 not in prices


def test_fib_analysis_lookback_excludes_old_pivots():
    """A pivot older than `lookback` bars must not anchor the analysis."""
    df = _uptrend_frame()
    # lookback=3 keeps only the last 3 bars (idx 12..14) -> no confirmed
    # pivots there -> degraded payload.
    out = fib_analysis(df, lookback=3, window=5)
    assert out["swing"] is None
    assert out["retracements"] is None
    assert out["extensions"] is None
    assert out["nearest_retracement"] is None
    assert "note" in out and out["note"]
    assert out["classification"] == "hypothetical"
    assert out["as_of_utc"] == df.index[-1].isoformat()


def test_fib_analysis_flat_frame_degrades():
    df = _frame([50.0] * 20, [50.0] * 20)
    out = fib_analysis(df)
    assert out["swing"] is None
    assert out["retracements"] is None
    assert out["extensions"] is None
    assert out["nearest_retracement"] is None
    assert out["classification"] == "hypothetical"
    assert out["note"]


def test_fib_analysis_empty_frame_degrades():
    df = _frame([], [])
    out = fib_analysis(df)
    assert out["swing"] is None
    assert out["retracements"] is None
    assert out["extensions"] is None
    assert out["nearest_retracement"] is None
    assert out["as_of_utc"] is None
    assert "empty" in out["note"]


def test_fib_analysis_short_frame_degrades():
    df = _frame([1, 2, 3], [0, 1, 2])
    out = fib_analysis(df)
    assert out["swing"] is None
    assert out["note"]


def test_fib_analysis_zero_volume_flat_still_measures():
    """Flat prices with zero volume: no swings -> documented degradation,
    never fabricated levels and never an exception."""
    df = _frame([10.0] * 12, [10.0] * 12, volumes=[0.0] * 12)
    out = fib_analysis(df)
    assert out["swing"] is None
    assert out["nearest_retracement"] is None


def test_fib_analysis_invalid_args():
    df = _uptrend_frame()
    with pytest.raises(ValueError):
        fib_analysis(df, lookback=0)
    with pytest.raises(ValueError):
        fib_analysis(df, window=0)
    bad = df.drop(columns=["close"])
    with pytest.raises(ValueError, match="close"):
        fib_analysis(bad)


def test_fib_analysis_does_not_mutate_input():
    df = _uptrend_frame()
    before = df.copy()
    fib_analysis(df)
    pd.testing.assert_frame_equal(df, before)