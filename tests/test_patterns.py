"""Synthetic-bar tests for stocklens.patterns — each pattern triggered and
not-triggered (no network)."""
import numpy as np
import pandas as pd
import pytest

from stocklens import patterns as P


def make_df(bars):
    """bars: list of (open, high, low, close)."""
    return pd.DataFrame(
        bars,
        columns=["open", "high", "low", "close"],
        index=pd.date_range("2024-01-01", periods=len(bars), freq="D"),
    )


def trending(n, start, step):
    """Flat-bar trend铺垫 so trend filters see a clean direction."""
    bars = []
    price = start
    for _ in range(n):
        bars.append((price, price + 0.1, price - 0.1, price + 0.05))
        price += step
    return bars


# --------------------------------------------------------------------------- #
# Single-bar patterns
# --------------------------------------------------------------------------- #
def test_doji_triggered_and_not():
    df = make_df([(10.0, 10.05, 9.95, 10.0)])  # body 0.05 <= 0.1*range 0.10
    assert bool(P.doji(df).iloc[0])
    df2 = make_df([(10.0, 11.0, 9.5, 10.9)])  # big body
    assert not bool(P.doji(df2).iloc[0])


def test_marubozu():
    df = make_df([(10.0, 12.0, 10.0, 12.0)])  # no shadows
    assert bool(P.marubozu(df).iloc[0])
    df2 = make_df([(10.0, 12.0, 10.0, 11.5)])  # upper shadow
    assert not bool(P.marubozu(df2).iloc[0])


def test_spinning_top():
    df = make_df([(10.0, 11.0, 9.0, 10.3)])
    # body=0.3 <= 0.3*2.0; upper=0.7 >= 0.3; lower=1.0 >= 0.3
    assert bool(P.spinning_top(df).iloc[0])
    df2 = make_df([(10.0, 13.0, 9.9, 12.8)])  # body too large
    assert not bool(P.spinning_top(df2).iloc[0])


def test_hammer_vs_hanging_man():
    down = trending(8, 20.0, -0.5) + [(16.0, 16.1, 14.2, 16.05)]
    up = trending(8, 10.0, +0.5) + [(14.0, 14.1, 12.2, 14.05)]
    # body=0.05 <= 0.1*1.9; lower=1.8 >= 0.1; upper=0.05 <= 0.19
    df_down = make_df(down)
    df_up = make_df(up)
    assert bool(P.hammer(df_down).iloc[-1])
    assert not bool(P.hammer(df_up).iloc[-1])  # wrong trend
    assert bool(P.hanging_man(df_up).iloc[-1])
    assert not bool(P.hanging_man(df_down).iloc[-1])


def test_inverted_hammer_vs_shooting_star():
    down = trending(8, 20.0, -0.5) + [(16.0, 17.9, 15.99, 16.05)]
    up = trending(8, 10.0, +0.5) + [(14.0, 15.9, 13.99, 14.05)]
    # body=0.05 <= 0.1*range; upper >= 2*body; lower=0.01 <= 0.5*body
    df_down = make_df(down)
    df_up = make_df(up)
    assert bool(P.inverted_hammer(df_down).iloc[-1])
    assert not bool(P.inverted_hammer(df_up).iloc[-1])
    assert bool(P.shooting_star(df_up).iloc[-1])
    assert not bool(P.shooting_star(df_down).iloc[-1])


# --------------------------------------------------------------------------- #
# Two-bar patterns
# --------------------------------------------------------------------------- #
def test_bullish_engulfing():
    df = make_df([(10.5, 10.6, 9.9, 10.0), (9.9, 10.8, 9.8, 10.7)])
    assert bool(P.bullish_engulfing(df).iloc[1])
    df2 = make_df([(10.0, 10.6, 9.9, 10.5), (10.2, 10.8, 10.1, 10.7)])
    assert not bool(P.bullish_engulfing(df2).iloc[1])  # prior bullish


def test_bearish_engulfing():
    df = make_df([(9.5, 10.1, 9.4, 10.0), (10.1, 10.2, 9.3, 9.4)])
    assert bool(P.bearish_engulfing(df).iloc[1])
    df2 = make_df([(10.0, 10.6, 9.9, 10.5), (10.2, 10.8, 10.1, 10.7)])
    assert not bool(P.bearish_engulfing(df2).iloc[1])


def test_dark_cloud_cover():
    df = make_df([(10.0, 10.6, 9.9, 10.5), (10.7, 10.8, 9.8, 9.9)])
    # gap up open 10.7 > prev close 10.5; bearish; close 9.9 < mid 10.25 & < prev open 10.0
    assert bool(P.dark_cloud_cover(df).iloc[1])
    df2 = make_df([(10.0, 10.6, 9.9, 10.5), (10.7, 10.8, 10.3, 10.6)])
    assert not bool(P.dark_cloud_cover(df2).iloc[1])  # closes above midpoint/open


def test_piercing_line():
    df = make_df([(10.5, 10.6, 9.9, 10.0), (9.8, 10.4, 9.7, 10.3)])
    # gap down open 9.8 < prev close 10.0; bullish; close 10.3 > mid 10.25
    assert bool(P.piercing_line(df).iloc[1])
    df2 = make_df([(10.5, 10.6, 9.9, 10.0), (9.8, 10.4, 9.7, 10.1)])
    assert not bool(P.piercing_line(df2).iloc[1])  # close below midpoint


def test_harami_and_cross():
    df = make_df([(10.0, 12.0, 9.8, 11.8), (10.8, 11.2, 10.6, 11.0)])
    # prior body [10, 11.8]; current body [10.8, 11.0] inside; 1.8 >= 2*0.2
    assert bool(P.harami(df).iloc[1])
    assert not bool(P.harami_cross(df).iloc[1])  # current not doji
    df2 = make_df([(10.0, 12.0, 9.8, 11.8), (10.9, 11.0, 10.8, 10.91)])
    # body 0.01 <= 0.1*0.2 range -> doji, inside prior body [10, 11.8]
    assert bool(P.harami_cross(df2).iloc[1])


# --------------------------------------------------------------------------- #
# Three-bar patterns
# --------------------------------------------------------------------------- #
def test_morning_star():
    df = make_df(
        [
            (11.0, 11.1, 9.9, 10.0),  # big bearish bar (body 1.0)
            (9.8, 9.9, 9.6, 9.7),  # small star gapping below (body 0.1)
            (10.0, 11.2, 9.9, 11.1),  # bullish closes above mid 10.5
        ]
    )
    assert bool(P.morning_star(df).iloc[2])
    df2 = make_df(
        [
            (11.0, 11.1, 9.9, 10.0),
            (9.8, 9.9, 9.6, 9.7),
            (10.0, 10.2, 9.9, 10.1),  # weak close, below midpoint
        ]
    )
    assert not bool(P.morning_star(df2).iloc[2])


def test_evening_star():
    df = make_df(
        [
            (10.0, 11.1, 9.9, 11.0),  # big bullish bar
            (11.2, 11.4, 11.1, 11.3),  # small star gapping above
            (11.0, 11.1, 9.8, 9.9),  # bearish closes below mid 10.5
        ]
    )
    assert bool(P.evening_star(df).iloc[2])


def test_three_white_soldiers():
    df = make_df(
        [
            (10.0, 10.6, 9.9, 10.5),
            (10.2, 10.9, 10.1, 10.8),  # opens inside prior body [10, 10.5]
            (10.5, 11.2, 10.4, 11.1),  # opens inside prior body [10.2, 10.8]
        ]
    )
    assert bool(P.three_white_soldiers(df).iloc[2])
    df2 = make_df(
        [
            (10.0, 10.6, 9.9, 10.5),
            (10.8, 10.9, 10.1, 10.8),  # opens ABOVE prior body -> not soldiers
            (10.5, 11.2, 10.4, 11.1),
        ]
    )
    assert not bool(P.three_white_soldiers(df2).iloc[2])


def test_three_black_crows():
    df = make_df(
        [
            (10.5, 10.6, 9.9, 10.0),
            (10.3, 10.4, 9.6, 9.7),
            (10.0, 10.1, 9.3, 9.4),
        ]
    )
    assert bool(P.three_black_crows(df).iloc[2])


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #
def test_detect_patterns_columns_and_bool():
    df = make_df([(10.0, 10.05, 9.95, 10.0)] * 5)
    out = P.detect_patterns(df)
    assert list(out.columns) == list(P.PATTERN_NAMES)
    assert all(out[c].dtype == bool for c in out.columns)
    assert bool(out["doji"].all())


def test_summarize():
    bars = trending(6, 20.0, -0.5) + [(17.0, 17.05, 15.2, 17.03)]
    df = make_df(bars)
    hits = P.summarize(df, last_n=1)
    assert len(hits) == 1
    assert "hammer" in hits[0]["patterns"]
    # (10.0, 10.5, 9.9, 10.4): body 0.4 vs range 0.6 -> too big for doji /
    # spinning top / hammer shapes; single bar -> no multi-bar patterns.
    empty = P.summarize(make_df([(10.0, 10.5, 9.9, 10.4)]), last_n=1)
    assert empty[0]["patterns"] == []


def test_patterns_empty_and_short_do_not_crash():
    empty = make_df([])
    out = P.detect_patterns(empty)
    assert len(out) == 0
    short = make_df([(10.0, 11.0, 9.0, 10.5), (10.5, 11.0, 10.0, 10.8)])
    assert len(P.detect_patterns(short)) == 2
    assert P.detect_patterns(short)["three_white_soldiers"].isna().sum() == 0