"""Hand-computed / synthetic tests for stocklens.volume (no network).

Every public function gets at least one hand-computable spot check; edge
cases (empty, 1-2 bars, zero volume, flat prices, NaN rows, invalid args)
are covered per the v0.3 contract's global rules.
"""
import numpy as np
import pandas as pd
import pytest

from stocklens import volume as V


def idx(n, start="2024-01-01"):
    return pd.date_range(start, periods=n, freq="D")


def profile_df(rows):
    """rows: list of (high, low, close, volume) tuples."""
    n = len(rows)
    return pd.DataFrame(
        {
            "open": [r[2] for r in rows],
            "high": [float(r[0]) for r in rows],
            "low": [float(r[1]) for r in rows],
            "close": [float(r[2]) for r in rows],
            "volume": [float(r[3]) for r in rows],
        },
        index=idx(n),
    )


def closevol_df(close, volume):
    close = np.asarray(close, dtype=float)
    volume = np.asarray(volume, dtype=float)
    n = len(close)
    return pd.DataFrame(
        {
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": volume,
        },
        index=idx(n),
    )


def empty_frame():
    e = np.array([], dtype=float)
    return pd.DataFrame(
        {"open": e, "high": e, "low": e, "close": e, "volume": e}, index=idx(0)
    )


# --------------------------------------------------------------------------- #
# volume_profile — hand-computed
# --------------------------------------------------------------------------- #
def test_volume_profile_hand_computed():
    # 4 bars, one per bin: range 0..40, bins=4 -> width 10,
    # edges [0,10,20,30,40], mids [5,15,25,35].
    # typical prices are the mids; volumes 100/300/200/50.
    df = profile_df(
        [
            (10, 0, 5, 100),
            (20, 10, 15, 300),
            (30, 20, 25, 200),
            (40, 30, 35, 50),
        ]
    )
    out = V.volume_profile(df, bins=4, value_area_pct=0.70)

    assert out["classification"] == "measured"
    assert out["total_volume"] == pytest.approx(650.0)
    # POC = max-volume bin (300) -> mid 15.
    assert out["poc_price"] == pytest.approx(15.0)
    assert out["poc_volume"] == pytest.approx(300.0)
    # Value area: covered=300 < 455; up neighbour (200) > down (100) ->
    # add bin 2 -> covered=500 >= 455. VAL=edges[1]=10, VAH=edges[3]=30.
    assert out["val"] == pytest.approx(10.0)
    assert out["vah"] == pytest.approx(30.0)
    # Bins ordered low->high with exact edges and shares.
    assert len(out["bins"]) == 4
    vols = [b["volume"] for b in out["bins"]]
    assert vols == pytest.approx([100.0, 300.0, 200.0, 50.0])
    shares = [b["share"] for b in out["bins"]]
    assert shares == pytest.approx([100 / 650, 300 / 650, 200 / 650, 50 / 650])
    assert sum(shares) == pytest.approx(1.0)
    assert out["bins"][0]["price_low"] == pytest.approx(0.0)
    assert out["bins"][-1]["price_high"] == pytest.approx(40.0)
    # note explains method + limitations.
    assert "typical price" in out["note"]
    assert out["as_of_utc"] == df.index[-1].isoformat()


def test_volume_profile_value_area_prefers_greater_volume_side():
    # POC bin 1 of 5 (range 0..50, width 10). Step 1: up=150 > down=100.
    # Step 2: up=100 == down=100 but down is closer to the POC mid (10 vs
    # 20) -> low side added first per the contract tie-break.
    df = profile_df(
        [
            (10, 0, 5, 100),
            (20, 10, 15, 200),
            (30, 20, 25, 150),
            (40, 30, 35, 100),
            (50, 40, 45, 0),
        ]
    )
    out = V.volume_profile(df, bins=5, value_area_pct=0.70)
    # total=550, target=385: 200 -> +150 (up) = 350 -> tie, closer side
    # (down, bin 0) -> +100 = 450 >= 385. Covered bins 0..2.
    assert out["val"] == pytest.approx(0.0)
    assert out["vah"] == pytest.approx(30.0)


def test_volume_profile_value_area_tie_equidistant_takes_high_side():
    # POC bin 1 of 4 (range 0..40, width 10, mids [5,15,25,35]); up (bin 2)
    # and down (bin 0) both volume 100 and both 10 away from the POC mid ->
    # still tied -> high side per contract.
    df = profile_df(
        [
            (10, 0, 5, 100),
            (20, 10, 15, 200),
            (30, 20, 25, 100),
            (40, 30, 35, 0),
        ]
    )
    out = V.volume_profile(df, bins=4, value_area_pct=0.70)
    # total=400, target=280: 200 < 280 -> tie -> high side -> covered bins
    # 1..2 -> VAL=edges[1]=10, VAH=edges[3]=30. (Low side would give VAL=0;
    # VAH is 30 either way here, so VAL is the distinguishing assertion.)
    assert out["val"] == pytest.approx(10.0)
    assert out["vah"] == pytest.approx(30.0)


def test_volume_profile_poc_tie_closest_to_median_typical_price():
    # Bins 1 and 3 tie at max volume (200). Median typical price of
    # [15, 35, 25, 5] is 20 -> bin 1 (mid 15, distance 5) beats bin 3.
    df = profile_df(
        [
            (20, 10, 15, 200),
            (40, 30, 35, 200),
            (30, 20, 25, 50),
            (10, 0, 5, 10),
        ]
    )
    out = V.volume_profile(df, bins=4)
    assert out["poc_price"] == pytest.approx(15.0)
    assert out["poc_volume"] == pytest.approx(200.0)


def test_volume_profile_poc_tie_still_tied_takes_lowest_index():
    # Range 0..50, bins=5 -> mids [5,15,25,35,45]. Bins 0 and 4 tie at 200;
    # median typical price of [5, 45, 25] is 25, equidistant (20) from both
    # mids -> still tied -> lowest index (bin 0, mid 5).
    df = profile_df(
        [
            (10, 0, 5, 200),
            (50, 40, 45, 200),
            (30, 20, 25, 10),
        ]
    )
    out = V.volume_profile(df, bins=5)
    assert out["poc_price"] == pytest.approx(5.0)


# --------------------------------------------------------------------------- #
# volume_profile — edge cases
# --------------------------------------------------------------------------- #
def test_volume_profile_empty_df():
    out = V.volume_profile(empty_frame())
    assert out["poc_price"] is None
    assert out["poc_volume"] is None
    assert out["vah"] is None
    assert out["val"] is None
    assert out["bins"] == []
    assert out["total_volume"] == 0.0
    assert out["classification"] == "measured"
    assert out["as_of_utc"] is None
    assert "note" in out and out["note"]  # documented degradation


def test_volume_profile_single_bar():
    df = profile_df([(12, 8, 10, 100)])
    out = V.volume_profile(df, bins=1)
    assert out["total_volume"] == pytest.approx(100.0)
    assert out["poc_price"] == pytest.approx(10.0)  # mid of [8, 12]
    assert out["poc_volume"] == pytest.approx(100.0)
    # Covered (100) >= target (70) -> value area is the single bin.
    assert out["val"] == pytest.approx(8.0)
    assert out["vah"] == pytest.approx(12.0)
    assert len(out["bins"]) == 1
    assert out["bins"][0]["share"] == pytest.approx(1.0)


def test_volume_profile_two_bars():
    df = profile_df([(10, 0, 5, 100), (20, 10, 15, 300)])
    out = V.volume_profile(df, bins=2)
    # range 0..20, width 10: tp 5 -> bin 0, tp 15 -> bin 1.
    assert out["poc_price"] == pytest.approx(15.0)
    assert out["poc_volume"] == pytest.approx(300.0)
    # target = 0.7*400 = 280 <= 300 -> value area is the POC bin alone.
    assert out["val"] == pytest.approx(10.0)
    assert out["vah"] == pytest.approx(20.0)


def test_volume_profile_zero_volume_everywhere():
    df = profile_df([(12, 8, 10, 0), (22, 18, 20, 0), (32, 28, 30, 0)])
    out = V.volume_profile(df, bins=4)
    assert out["total_volume"] == 0.0
    assert all(b["share"] == 0.0 for b in out["bins"])
    assert out["classification"] == "measured"
    assert "zero" in out["note"].lower()
    # POC still defined via the deterministic tie-break (no fabrication).
    assert out["poc_price"] is not None
    assert out["val"] <= out["poc_price"] <= out["vah"]


def test_volume_profile_flat_prices():
    df = profile_df([(50, 50, 50, 100)] * 3)
    out = V.volume_profile(df, bins=10)
    assert out["poc_price"] == pytest.approx(50.0)
    assert out["poc_volume"] == pytest.approx(300.0)
    assert out["vah"] == pytest.approx(50.0)
    assert out["val"] == pytest.approx(50.0)
    assert len(out["bins"]) == 1
    assert out["bins"][0]["price_low"] == pytest.approx(50.0)
    assert out["bins"][0]["price_high"] == pytest.approx(50.0)
    assert "flat" in out["note"].lower()


def test_volume_profile_nan_rows_excluded():
    df = profile_df(
        [
            (10, 0, 5, 100),
            (20, 10, 15, 300),
            (30, 20, 25, 200),
            (40, 30, 35, 50),
        ]
    )
    df.loc[df.index[2], "volume"] = np.nan  # corrupt one bar
    out = V.volume_profile(df, bins=4)
    assert out["total_volume"] == pytest.approx(450.0)  # 100+300+50
    assert "1 bar(s)" in out["note"]
    # POC is now the 300 bin (mid 15).
    assert out["poc_price"] == pytest.approx(15.0)


def test_volume_profile_invalid_args():
    df = profile_df([(10, 0, 5, 100)])
    with pytest.raises(ValueError):
        V.volume_profile(df, bins=0)
    with pytest.raises(ValueError):
        V.volume_profile(df, bins=-3)
    with pytest.raises(ValueError):
        V.volume_profile(df, value_area_pct=0.0)
    with pytest.raises(ValueError):
        V.volume_profile(df, value_area_pct=1.5)
    with pytest.raises(ValueError):
        V.volume_profile(df, value_area_pct=-0.2)


def test_volume_profile_missing_column():
    df = profile_df([(10, 0, 5, 100)]).drop(columns=["volume"])
    with pytest.raises(ValueError, match="missing required column"):
        V.volume_profile(df)


def test_volume_profile_title_case_columns_accepted():
    df = profile_df([(10, 0, 5, 100), (20, 10, 15, 300)])
    df.columns = ["Open", "High", "Low", "Close", "Volume"]
    out = V.volume_profile(df, bins=2)
    assert out["poc_price"] == pytest.approx(15.0)


def test_volume_profile_value_area_pct_one_covers_full_range():
    df = profile_df(
        [(10, 0, 5, 100), (20, 10, 15, 300), (30, 20, 25, 200), (40, 30, 35, 50)]
    )
    out = V.volume_profile(df, bins=4, value_area_pct=1.0)
    assert out["val"] == pytest.approx(0.0)
    assert out["vah"] == pytest.approx(40.0)


def test_volume_profile_deterministic_and_non_mutating():
    df = profile_df(
        [(10, 0, 5, 100), (20, 10, 15, 300), (30, 20, 25, 200), (40, 30, 35, 50)]
    )
    before = df.copy()
    a = V.volume_profile(df, bins=4)
    b = V.volume_profile(df, bins=4)
    assert a == b  # identical inputs -> identical payloads
    pd.testing.assert_frame_equal(df, before)  # caller frame untouched


# --------------------------------------------------------------------------- #
# relative_volume_analysis
# --------------------------------------------------------------------------- #
def test_rvol_hand_computed():
    # n=3, volumes [100, 100, 400, 20]:
    #   RVOL[2] = 400 / ((100+100+400)/3) = 400/200 = 2.0   -> surge
    #   RVOL[3] = 20 / ((100+400+20)/3) = 20/(520/3) = 3/26 -> dry
    df = closevol_df([100.0] * 4, [100, 100, 400, 20])
    out = V.relative_volume_analysis(df, n=3)
    assert out["classification"] == "measured"
    assert out["current"] == pytest.approx(3.0 / 26.0)
    # window = last n=3 RVOL values = [NaN, 2.0, 3/26]
    assert out["average_20"] == pytest.approx((2.0 + 3.0 / 26.0) / 2.0)
    assert out["max_lookback"] == pytest.approx(2.0)
    assert out["surges"] == 1
    assert out["dry_ups"] == 1
    assert out["surge_threshold"] == 2.0
    assert out["dry_threshold"] == 0.5
    assert out["as_of_utc"] == df.index[-1].isoformat()
    assert "note" not in out  # healthy payload has no note key


def test_rvol_empty_df():
    out = V.relative_volume_analysis(empty_frame())
    assert out["current"] is None
    assert out["average_20"] is None
    assert out["max_lookback"] is None
    assert out["surges"] == 0
    assert out["dry_ups"] == 0
    assert out["classification"] == "measured"
    assert out["note"]  # documented degradation, nothing fabricated


def test_rvol_short_frame_all_nan():
    df = closevol_df([100.0, 101.0], [1000, 2000])
    out = V.relative_volume_analysis(df, n=20)  # default window
    assert out["current"] is None
    assert out["average_20"] is None
    assert out["surges"] == 0
    assert out["dry_ups"] == 0
    assert out["note"]


def test_rvol_zero_volume_everywhere():
    df = closevol_df([100.0] * 5, [0, 0, 0, 0, 0])
    out = V.relative_volume_analysis(df, n=3)
    assert out["current"] is None  # zero average volume -> NaN, never 0.0
    assert out["surges"] == 0
    assert out["dry_ups"] == 0
    assert out["note"]


def test_rvol_n_equals_one():
    # n=1 -> RVOL = volume/volume = 1.0 wherever volume > 0; NaN at zero.
    df = closevol_df([100.0, 101.0, 102.0], [5, 10, 0])
    out = V.relative_volume_analysis(df, n=1)
    assert out["current"] == pytest.approx(1.0)  # last non-NaN
    assert out["average_20"] is None  # window = [NaN] only
    assert out["max_lookback"] is None
    assert out["surges"] == 0
    assert out["dry_ups"] == 0


def test_rvol_threshold_boundaries_are_inclusive():
    # RVOL exactly == surge counts (>=).
    df = closevol_df([100.0] * 3, [100, 100, 400])  # RVOL[2] = 2.0
    assert V.relative_volume_analysis(df, n=3)["surges"] == 1
    # RVOL exactly == dry counts (<=), and RVOL == 0.0 is NOT a dry-up.
    df_dry = closevol_df([100.0] * 3, [100, 100, 40])  # RVOL[2] = 0.5
    assert V.relative_volume_analysis(df_dry, n=3)["dry_ups"] == 1
    df_zero = closevol_df([100.0] * 3, [100, 100, 0])  # RVOL[2] = 0.0
    out_zero = V.relative_volume_analysis(df_zero, n=3)
    assert out_zero["dry_ups"] == 0
    assert out_zero["current"] == pytest.approx(0.0)


def test_rvol_custom_thresholds_echoed():
    df = closevol_df([100.0] * 3, [100, 100, 400])  # RVOL[2] = 2.0
    out = V.relative_volume_analysis(df, n=3, surge=1.5, dry=0.3)
    assert out["surge_threshold"] == pytest.approx(1.5)
    assert out["dry_threshold"] == pytest.approx(0.3)
    assert out["surges"] == 1  # 2.0 >= 1.5
    assert out["dry_ups"] == 0


def test_rvol_invalid_args_and_missing_column():
    df = closevol_df([100.0] * 3, [1, 2, 3])
    with pytest.raises(ValueError):
        V.relative_volume_analysis(df, n=0)
    with pytest.raises(ValueError):
        V.relative_volume_analysis(df, n=-1)
    with pytest.raises(ValueError, match="missing required column"):
        V.relative_volume_analysis(df.drop(columns=["volume"]))


def test_rvol_deterministic_and_non_mutating():
    df = closevol_df([100.0] * 6, [100, 100, 400, 20, 150, 100])
    before = df.copy()
    assert V.relative_volume_analysis(df, n=3) == V.relative_volume_analysis(df, n=3)
    pd.testing.assert_frame_equal(df, before)


# --------------------------------------------------------------------------- #
# volume_confirmation
# --------------------------------------------------------------------------- #
def _confirm_up_frame():
    # 6 bars: move over last 5 = close[5]/close[0] - 1 = 110/100 - 1 = +10%.
    # n=3 RVOLs over idx2..5 = [1.0, 1.0, 1.0, 2.0]; window tail(5) drops
    # the NaN warmup bar -> mean = 5/4 = 1.25 exactly.
    return closevol_df([100, 101, 102, 103, 104, 110], [100, 100, 100, 100, 100, 400])


def test_volume_confirmation_hand_computed_up():
    df = _confirm_up_frame()
    out = V.volume_confirmation(df, "up", rvol_n=3)
    assert out["classification"] == "interpreted"
    assert out["direction"] == "up"
    assert out["move_pct"] == pytest.approx(10.0)
    assert out["mean_rvol"] == pytest.approx(1.25)
    assert out["rvol_min"] == pytest.approx(1.2)
    assert out["confirmed"] is True  # +10% up AND 1.25 >= 1.2
    assert "confirmed" in out["note"]
    assert out["as_of_utc"] == df.index[-1].isoformat()


def test_volume_confirmation_hand_computed_down():
    closes = [110, 109, 108, 107, 106, 100]
    df = closevol_df(closes, [100, 100, 100, 100, 100, 400])
    out = V.volume_confirmation(df, "down", rvol_n=3)
    assert out["move_pct"] == pytest.approx((100 / 110 - 1) * 100)
    assert out["mean_rvol"] == pytest.approx(1.25)
    assert out["confirmed"] is True  # -9.09% down AND volume confirms


def test_volume_confirmation_direction_mismatch_not_confirmed():
    out = V.volume_confirmation(_confirm_up_frame(), "down", rvol_n=3)
    assert out["move_pct"] == pytest.approx(10.0)
    assert out["confirmed"] is False
    assert "NOT confirmed" in out["note"]


def test_volume_confirmation_low_volume_not_confirmed():
    # +5% move but flat volume -> mean RVOL = 1.0 < 1.2.
    df = closevol_df([100, 101, 102, 103, 104, 105], [100] * 6)
    out = V.volume_confirmation(df, "up", rvol_n=3)
    assert out["move_pct"] == pytest.approx(5.0)
    assert out["mean_rvol"] == pytest.approx(1.0)
    assert out["confirmed"] is False


def test_volume_confirmation_flat_prices():
    df = closevol_df([100.0] * 6, [100] * 6)
    out = V.volume_confirmation(df, "up", rvol_n=3)
    assert out["move_pct"] == pytest.approx(0.0)
    assert out["confirmed"] is False
    assert "flat" in out["note"].lower()


def test_volume_confirmation_insufficient_bars():
    df = closevol_df([100, 101, 102], [100, 100, 400])
    out = V.volume_confirmation(df, "up", rvol_n=3, move_bars=5)
    assert out["confirmed"] is False
    assert out["move_pct"] is None
    assert out["note"]  # explains the shortfall, no fabricated number


def test_volume_confirmation_empty_df():
    out = V.volume_confirmation(empty_frame(), "up")
    assert out["confirmed"] is False
    assert out["move_pct"] is None
    assert out["mean_rvol"] is None
    assert out["note"]


def test_volume_confirmation_two_bars():
    df = closevol_df([100, 110], [100, 400])
    out = V.volume_confirmation(df, "up", move_bars=5)
    assert out["confirmed"] is False
    assert out["move_pct"] is None
    assert out["note"]


def test_volume_confirmation_zero_volume():
    df = closevol_df([100, 102, 104, 106, 108, 110], [0] * 6)
    out = V.volume_confirmation(df, "up", rvol_n=3)
    assert out["move_pct"] == pytest.approx(10.0)  # move still measurable
    assert out["mean_rvol"] is None  # zero average volume -> NaN RVOL
    assert out["confirmed"] is False
    assert out["note"]


def test_volume_confirmation_nan_reference_close():
    df = closevol_df([100, 102, 104, 106, 108, 110], [100] * 6)
    df.loc[df.index[0], "close"] = np.nan  # reference close is NaN
    out = V.volume_confirmation(df, "up")
    assert out["confirmed"] is False
    assert out["move_pct"] is None
    assert out["note"]


def test_volume_confirmation_rvol_min_boundary_inclusive():
    df = _confirm_up_frame()  # mean_rvol exactly 1.25
    assert V.volume_confirmation(df, "up", rvol_n=3, rvol_min=1.25)["confirmed"] is True
    assert V.volume_confirmation(df, "up", rvol_n=3, rvol_min=1.3)["confirmed"] is False
    assert V.volume_confirmation(df, "up", rvol_n=3, rvol_min=0.5)["confirmed"] is True


def test_volume_confirmation_direction_case_insensitive():
    df = _confirm_up_frame()
    assert V.volume_confirmation(df, "UP")["direction"] == "up"
    assert V.volume_confirmation(df, " Up ")["direction"] == "up"
    with pytest.raises(ValueError):
        V.volume_confirmation(df, "sideways")
    with pytest.raises(ValueError):
        V.volume_confirmation(df, "")


def test_volume_confirmation_invalid_periods():
    df = _confirm_up_frame()
    with pytest.raises(ValueError):
        V.volume_confirmation(df, "up", move_bars=0)
    with pytest.raises(ValueError):
        V.volume_confirmation(df, "up", rvol_n=0)


def test_volume_confirmation_missing_columns():
    df = _confirm_up_frame()
    with pytest.raises(ValueError, match="missing required column"):
        V.volume_confirmation(df.drop(columns=["volume"]), "up")
    with pytest.raises(ValueError, match="missing required column"):
        V.volume_confirmation(df.drop(columns=["close"]), "up")


def test_volume_confirmation_window_is_causal():
    # move_bars=5, rvol_n=3 on a 12-bar frame: the move uses closes [6], [11]
    # and RVOL[7..11] uses volumes [5..11]. Perturbing bars 0..4 (volumes)
    # and 0..5 (closes) must not change the payload -> no look-ahead beyond
    # the evaluated window and no dependence on stale history.
    close = np.linspace(100, 130, 12)
    vol = np.full(12, 100.0)
    vol[7:] = 400.0  # surge inside the RVOL window
    df = closevol_df(close, vol)
    base = V.volume_confirmation(df, "up", rvol_n=3, move_bars=5)

    df2 = df.copy()
    df2.iloc[:5, df2.columns.get_loc("volume")] = 1e9
    df2.iloc[:6, df2.columns.get_loc("close")] *= 3.0
    df2.iloc[:6, df2.columns.get_loc("high")] *= 3.0
    df2.iloc[:6, df2.columns.get_loc("low")] *= 3.0
    df2.iloc[:6, df2.columns.get_loc("open")] *= 3.0
    alt = V.volume_confirmation(df2, "up", rvol_n=3, move_bars=5)
    assert base == alt


def test_volume_confirmation_deterministic_and_non_mutating():
    df = _confirm_up_frame()
    before = df.copy()
    assert V.volume_confirmation(df, "up") == V.volume_confirmation(df, "up")
    pd.testing.assert_frame_equal(df, before)