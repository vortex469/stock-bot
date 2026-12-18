"""Offline deterministic tests for stocklens.vwap (v0.3 contract, section B).

No network. Synthetic frames built from constants — no RNG.
Hand-computable spot checks per contract global rule 7:

Fixture A (3 hourly bars, one day, 2024-01-01 00/01/02 UTC):
    b0: h=12 l=8  c=10 v=100 -> tp=10, pv=1000
    b1: h=13 l=9  c=11 v=200 -> tp=11, pv=2200
    b2: h=14 l=10 c=12 v=300 -> tp=12, pv=3600
    anchored at b0: [10, 32/3, 34/3]  (cum pv/cum v)
    anchored at b1: [NaN, 11.0, 11.6]
    anchored at b2: [NaN, NaN, 12.0]
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import stocklens.indicators as ind
from stocklens.vwap import vwap_anchored, vwap_analysis


def _frame(highs, lows, closes, volumes, index=None, start="2024-01-01", freq="h"):
    idx = index if index is not None else pd.date_range(start, periods=len(highs), freq=freq, tz="UTC")
    n = len(highs)
    return pd.DataFrame(
        {
            "open": list(closes),
            "high": list(highs),
            "low": list(lows),
            "close": list(closes),
            "volume": list(volumes) if volumes is not None else [100.0] * n,
        },
        index=idx,
    )


def _fixture_a():
    """3 hourly bars, single calendar day (2024-01-01 09/10/11 UTC)."""
    return _frame(
        highs=[12, 13, 14],
        lows=[8, 9, 10],
        closes=[10, 11, 12],
        volumes=[100, 200, 300],
    )


# ------------------------------------------------------------- vwap_anchored


def test_vwap_anchored_hand_computed():
    df = _fixture_a()
    t0, t1, t2 = df.index[0], df.index[1], df.index[2]

    # Anchor at the first bar: cumsum(tp*v)/cumsum(v) over all 3 bars.
    out = vwap_anchored(df, t0)
    assert out.name == "vwap_anchored"
    assert out.iloc[0] == pytest.approx(10.0)          # 1000/100
    assert out.iloc[1] == pytest.approx(32.0 / 3.0)    # 3200/300
    assert out.iloc[2] == pytest.approx(34.0 / 3.0)    # 6800/600

    # Anchor at the middle bar: first bar NaN, then 2200/200, 5800/500.
    out = vwap_anchored(df, t1)
    assert np.isnan(out.iloc[0])
    assert out.iloc[1] == pytest.approx(11.0)
    assert out.iloc[2] == pytest.approx(11.6)

    # Anchor at the last bar: only that bar contributes.
    out = vwap_anchored(df, t2)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    assert out.iloc[2] == pytest.approx(12.0)

    # Anchor before the series start behaves like the series start.
    out = vwap_anchored(df, "2023-01-01T00:00:00Z")
    assert out.iloc[0] == pytest.approx(10.0)
    assert out.iloc[2] == pytest.approx(34.0 / 3.0)

    # Anchor beyond the series end -> all NaN, never fabricated.
    out = vwap_anchored(df, "2025-01-01T00:00:00Z")
    assert out.notna().sum() == 0
    assert len(out) == 3


def test_vwap_anchored_matches_indicators_vwap_math():
    """Same typical-price/cumsum convention as indicators.vwap for a
    single-day intraday frame anchored at the series start."""
    df = _fixture_a()
    mine = vwap_anchored(df, df.index[0])
    theirs = ind.vwap(df, anchor="D")
    np.testing.assert_allclose(mine.to_numpy(), theirs.to_numpy(), rtol=1e-15)


def test_vwap_anchored_zero_volume_all_nan():
    df = _fixture_a()
    df["volume"] = [0.0, 0.0, 0.0]
    out = vwap_anchored(df, df.index[0])
    assert out.notna().sum() == 0  # zero cumulative volume -> NaN


def test_vwap_anchored_flat_prices():
    df = _frame([50.0] * 6, [50.0] * 6, [50.0] * 6, [100.0] * 6)
    out = vwap_anchored(df, df.index[3])
    assert out.iloc[:3].isna().all()
    assert out.iloc[3:].tolist() == [50.0, 50.0, 50.0]


def test_vwap_anchored_empty_frame():
    df = _fixture_a().iloc[:0]
    out = vwap_anchored(df, "2024-01-01T09:00:00Z")
    assert len(out) == 0
    assert out.dtype == float


def test_vwap_anchored_one_and_two_bars():
    df1 = _fixture_a().iloc[:1]
    out = vwap_anchored(df1, df1.index[0])
    assert out.iloc[0] == pytest.approx(10.0)
    out = vwap_anchored(df1, df1.index[0] + pd.Timedelta(hours=5))
    assert np.isnan(out.iloc[0])

    df2 = _fixture_a().iloc[:2]
    out = vwap_anchored(df2, df2.index[0])
    assert out.iloc[0] == pytest.approx(10.0)
    assert out.iloc[1] == pytest.approx(32.0 / 3.0)
    out = vwap_anchored(df2, df2.index[1])
    assert np.isnan(out.iloc[0])
    assert out.iloc[1] == pytest.approx(11.0)


def test_vwap_anchored_invalid_inputs():
    df = _fixture_a()
    # Non-DatetimeIndex.
    bad_idx = df.copy()
    bad_idx.index = range(len(bad_idx))
    with pytest.raises(ValueError, match="DatetimeIndex"):
        vwap_anchored(bad_idx, "2024-01-01")
    # Unparseable anchor.
    with pytest.raises(ValueError, match="anchor_ts"):
        vwap_anchored(df, "not-a-date")
    # NaT anchor.
    with pytest.raises(ValueError, match="NaT"):
        vwap_anchored(df, pd.NaT)
    # Missing column.
    with pytest.raises(ValueError, match="volume"):
        vwap_anchored(df.drop(columns=["volume"]), df.index[0])


def test_vwap_anchored_naive_anchor_on_tzaware_frame_raises():
    df = _fixture_a()
    with pytest.raises(ValueError):
        vwap_anchored(df, pd.Timestamp("2024-01-01 10:00"))  # tz-naive


def test_vwap_anchored_does_not_mutate_input():
    df = _fixture_a()
    before = df.copy()
    vwap_anchored(df, df.index[1])
    pd.testing.assert_frame_equal(df, before)


# ------------------------------------------------------------- vwap_analysis


def test_vwap_analysis_session_daily_bars_hand_computed():
    """3 daily bars -> indicators.vwap treats them as ONE cumulative session
    from series start: vwap = [10, 32/3, 34/3], last = 34/3."""
    idx = pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC")
    df = _frame([12, 13, 14], [8, 9, 10], [10, 11, 12], [100, 200, 300], index=idx)
    out = vwap_analysis(df)
    sess = out["session"]
    assert sess["vwap"] == pytest.approx(34.0 / 3.0)
    assert sess["close"] == pytest.approx(12.0)
    assert sess["distance_pct"] == pytest.approx((12 / (34.0 / 3.0) - 1) * 100)
    # closes [10, 11, 12] vs vwap [10, 10.667, 11.333]: equal, above, above.
    assert sess["bars_above"] == 2
    assert sess["bars_below"] == 0
    assert sess["window"] == 3
    assert out["classification"] == "measured"
    assert out["as_of_utc"] == idx[-1].isoformat()
    # n=3 < 2*5+1 -> no pivot lows -> default anchors = series start only.
    assert len(out["anchored"]) == 1
    assert out["anchored"][0]["anchor_ts"] == idx[0].isoformat()


def test_vwap_analysis_session_intraday_resets_per_day():
    """Intraday bars grouped by calendar date: day 2 session restarts.
    Day 2: b2 tp=9 v=100; b3 tp=12 v=300 -> last session vwap = 4500/400 =
    11.25 (a single cumulative session would give 6600/700 ~= 9.4286)."""
    idx = pd.to_datetime(
        ["2024-01-01 09:00", "2024-01-01 10:00", "2024-01-02 09:00", "2024-01-02 10:00"]
    ).tz_localize("UTC")
    df = _frame([12, 13, 11, 14], [8, 9, 7, 10], [10, 11, 9, 12], [100, 100, 100, 300], index=idx)
    out = vwap_analysis(df)
    sess = out["session"]
    assert sess["vwap"] == pytest.approx(11.25)
    assert sess["distance_pct"] == pytest.approx((12 / 11.25 - 1) * 100)
    # closes [10, 11, 9, 12] vs day-local vwap [10, 10.5, 9, 11.25]:
    # equal, above, equal, above.
    assert sess["bars_above"] == 2
    assert sess["bars_below"] == 0
    assert sess["window"] == 4


def _fixture_d():
    """15 hourly bars (one day), window=5. Confirmed pivot low at idx 5
    (price 10.0); no confirmed pivot highs (ties/rising). All volumes 100.
    tp_i = low_i + 1/3. Anchored at idx0: mean(tp) = 285/15 = 19.0.
    Anchored at idx5: mean(tp[5:15]) = (3*190+10)/3 / 10 = 58/3.
    Last close = 24."""
    lows = [20, 19, 18, 17, 16, 10, 16, 17, 18, 19, 20, 21, 22, 23, 24]
    highs = [l + 1 for l in lows]
    return _frame(highs, lows, lows, [100.0] * 15)


def test_vwap_analysis_default_anchors_series_start_and_lowest_pivot_low():
    df = _fixture_d()
    out = vwap_analysis(df)  # lookback=120 default -> pivot low idx 5 in range
    anchored = out["anchored"]
    assert len(anchored) == 2
    assert anchored[0]["anchor_ts"] == df.index[0].isoformat()
    assert anchored[0]["vwap"] == pytest.approx(19.0)
    assert anchored[0]["distance_pct"] == pytest.approx((24 / 19.0 - 1) * 100)
    assert anchored[1]["anchor_ts"] == df.index[5].isoformat()
    assert anchored[1]["vwap"] == pytest.approx(58.0 / 3.0)
    assert anchored[1]["distance_pct"] == pytest.approx((24 / (58.0 / 3.0) - 1) * 100)
    # Same-day hourly bars -> single daily session -> cumulative == anchor0.
    assert out["session"]["vwap"] == pytest.approx(19.0)
    assert out["classification"] == "measured"
    assert out["as_of_utc"] == df.index[-1].isoformat()
    assert out["note"]


def test_vwap_analysis_default_anchors_lookback_filter():
    """lookback=3 keeps only bars 12..14 -> pivot low at idx 5 excluded ->
    only the series-start anchor remains."""
    df = _fixture_d()
    out = vwap_analysis(df, lookback=3)
    assert len(out["anchored"]) == 1
    assert out["anchored"][0]["anchor_ts"] == df.index[0].isoformat()


def test_vwap_analysis_explicit_anchors_dedupe_and_order():
    df = _fixture_a()
    t0, t1 = df.index[0], df.index[1]
    # Duplicates collapse; order preserved. Values are the anchored VWAP at
    # the LAST bar: t1 -> (2200+3600)/500 = 11.6; t0 -> 6800/600 = 34/3.
    out = vwap_analysis(df, anchors=[t1, t0, t1])
    assert [a["anchor_ts"] for a in out["anchored"]] == [t1.isoformat(), t0.isoformat()]
    assert out["anchored"][0]["vwap"] == pytest.approx(11.6)
    assert out["anchored"][1]["vwap"] == pytest.approx(34.0 / 3.0)
    # Empty anchor list -> empty anchored section, no exception.
    out = vwap_analysis(df, anchors=[])
    assert out["anchored"] == []
    assert out["session"]["vwap"] == pytest.approx(34.0 / 3.0)


def test_vwap_analysis_anchor_string_and_beyond_end():
    df = _fixture_a()  # bars at 2024-01-01 00:00 / 01:00 / 02:00 UTC
    out = vwap_analysis(df, anchors="2024-01-01T02:00:00Z")
    assert len(out["anchored"]) == 1
    assert out["anchored"][0]["anchor_ts"] == "2024-01-01T02:00:00+00:00"
    assert out["anchored"][0]["vwap"] == pytest.approx(12.0)

    # Anchor beyond the series end -> vwap/distance None (never fabricated).
    out = vwap_analysis(df, anchors=["2025-01-01T00:00:00Z"])
    assert out["anchored"][0]["vwap"] is None
    assert out["anchored"][0]["distance_pct"] is None


def test_vwap_analysis_zero_volume_degrades():
    df = _fixture_a()
    df["volume"] = [0.0, 0.0, 0.0]
    out = vwap_analysis(df)
    assert out["session"]["vwap"] is None
    assert out["session"]["distance_pct"] is None
    assert out["session"]["bars_above"] == 0
    assert out["session"]["bars_below"] == 0
    assert all(a["vwap"] is None for a in out["anchored"])
    assert out["classification"] == "measured"


def test_vwap_analysis_empty_frame_degrades():
    df = _fixture_a().iloc[:0]
    out = vwap_analysis(df)
    assert out["session"]["vwap"] is None
    assert out["session"]["close"] is None
    assert out["anchored"] == []
    assert out["as_of_utc"] is None
    assert "empty" in out["note"]
    assert out["classification"] == "measured"


def test_vwap_analysis_short_frame():
    """2 bars: no swings possible (n < 2*window+1) -> series-start anchor
    only; session VWAP still measured."""
    df = _fixture_a().iloc[:2]
    out = vwap_analysis(df)
    assert out["session"]["vwap"] == pytest.approx(32.0 / 3.0)
    assert len(out["anchored"]) == 1
    assert out["anchored"][0]["anchor_ts"] == df.index[0].isoformat()


def test_vwap_analysis_flat_prices():
    df = _frame([50.0] * 12, [50.0] * 12, [50.0] * 12, [100.0] * 12)
    out = vwap_analysis(df)
    assert out["session"]["vwap"] == pytest.approx(50.0)
    assert out["session"]["distance_pct"] == pytest.approx(0.0)
    assert out["session"]["bars_above"] == 0
    assert out["session"]["bars_below"] == 0
    # Flat frame -> no pivot lows -> single default anchor.
    assert len(out["anchored"]) == 1
    assert out["anchored"][0]["vwap"] == pytest.approx(50.0)


def test_vwap_analysis_invalid_args():
    df = _fixture_a()
    with pytest.raises(ValueError, match="lookback"):
        vwap_analysis(df, lookback=0)
    bad_idx = df.copy()
    bad_idx.index = range(len(bad_idx))
    with pytest.raises(ValueError, match="DatetimeIndex"):
        vwap_analysis(bad_idx)
    with pytest.raises(ValueError, match="volume"):
        vwap_analysis(df.drop(columns=["volume"]))
    with pytest.raises(ValueError, match="anchors entry"):
        vwap_analysis(df, anchors=["definitely-not-a-date"])


def test_vwap_analysis_deterministic_and_non_mutating():
    df = _fixture_d()
    before = df.copy()
    out1 = vwap_analysis(df)
    out2 = vwap_analysis(df)
    assert out1 == out2  # identical inputs -> identical outputs
    pd.testing.assert_frame_equal(df, before)