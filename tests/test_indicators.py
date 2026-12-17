"""Hand-computed / synthetic tests for stocklens.indicators (no network)."""
import numpy as np
import pandas as pd
import pytest

from stocklens import indicators as I


def idx(n, start="2024-01-01"):
    return pd.date_range(start, periods=n, freq="D")


def ohlcv(close, *, high=None, low=None, open_=None, volume=None):
    close = np.asarray(close, dtype=float)
    n = len(close)
    return pd.DataFrame(
        {
            "open": np.asarray(open_, dtype=float) if open_ is not None else close,
            "high": np.asarray(high, dtype=float) if high is not None else close,
            "low": np.asarray(low, dtype=float) if low is not None else close,
            "close": close,
            "volume": (
                np.asarray(volume, dtype=float) if volume is not None else np.ones(n)
            ),
        },
        index=idx(n),
    )


# --------------------------------------------------------------------------- #
# SMA
# --------------------------------------------------------------------------- #
def test_sma_hand_computed():
    s = pd.Series([1.0, 2, 3, 4, 5], index=idx(5))
    out = I.sma(s, 3)
    assert out.iloc[0] != out.iloc[0]  # NaN warmup
    assert out.iloc[1] != out.iloc[1]
    assert out.iloc[2] == pytest.approx(2.0)  # (1+2+3)/3
    assert out.iloc[3] == pytest.approx(3.0)
    assert out.iloc[4] == pytest.approx(4.0)


def test_sma_constant():
    s = pd.Series([7.0] * 10, index=idx(10))
    out = I.sma(s, 5)
    assert out.iloc[:4].isna().all()
    assert (out.iloc[4:] == 7.0).all()


# --------------------------------------------------------------------------- #
# EMA
# --------------------------------------------------------------------------- #
def test_ema_manual_recursive():
    close = pd.Series([10.0, 11, 12, 13, 14, 15], index=idx(6))
    n = 3
    alpha = 2 / (n + 1)
    out = I.ema(close, n)
    # pandas ewm(span, adjust=False) seeds with the first value, then
    # recurses ema[t] = alpha*close[t] + (1-alpha)*ema[t-1]
    vals = []
    e = float(close.iloc[0])
    for i, v in enumerate(close):
        if i > 0:
            e = alpha * float(v) + (1 - alpha) * e
        vals.append(e)
    expected = [np.nan] * (n - 1) + vals[n - 1 :]
    for i in range(len(close)):
        if np.isnan(expected[i]):
            assert np.isnan(out.iloc[i])
        else:
            assert out.iloc[i] == pytest.approx(expected[i])


# --------------------------------------------------------------------------- #
# RSI (Wilder)
# --------------------------------------------------------------------------- #
def test_rsi_strictly_rising_is_100():
    close = pd.Series(np.arange(1.0, 41.0), index=idx(40))
    out = I.rsi(close, 14)
    assert out.iloc[:14].isna().all()  # warmup
    tail = out.iloc[14:]
    assert np.allclose(tail.to_numpy(), 100.0)


def test_rsi_strictly_falling_is_zero():
    close = pd.Series(np.arange(40.0, 0.0, -1.0), index=idx(40))
    out = I.rsi(close, 14)
    assert np.allclose(out.iloc[14:].to_numpy(), 0.0)


def test_rsi_hand_computed_wilder():
    # 5 bars: deltas +2, -1, +1, -2 (n=3 for a tiny hand calc)
    close = pd.Series([10.0, 12, 11, 12, 10], index=idx(5))
    gains = [2.0, 0.0, 1.0, 0.0]
    losses = [0.0, 1.0, 0.0, 2.0]
    # Wilder smoothing with ewm(alpha=1/3), seeded with the first valid value
    ag, al = gains[0], losses[0]
    for g, l in zip(gains[1:], losses[1:]):
        ag = (ag * 2 + g) / 3
        al = (al * 2 + l) / 3
    rs = ag / al
    expected = 100 - 100 / (1 + rs)
    out = I.rsi(close, 3)
    assert out.iloc[-1] == pytest.approx(expected)


def test_rsi_flat_series_is_50():
    close = pd.Series([5.0] * 30, index=idx(30))
    out = I.rsi(close, 14)
    assert np.allclose(out.iloc[14:].to_numpy(), 50.0)


# --------------------------------------------------------------------------- #
# MACD
# --------------------------------------------------------------------------- #
def test_macd_identity():
    rng = np.random.default_rng(42)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1, 120)), index=idx(120))
    m = I.macd(close)
    assert list(m.columns) == ["macd", "signal", "histogram"]
    valid = m.notna().all(axis=1)
    assert valid.sum() > 0
    assert np.allclose(
        m.loc[valid, "macd"], (I.ema(close, 12) - I.ema(close, 26)).loc[valid]
    )
    assert np.allclose(m.loc[valid, "histogram"], (m["macd"] - m["signal"]).loc[valid])


def test_macd_warmup_nan():
    close = pd.Series(np.linspace(10, 20, 40), index=idx(40))
    m = I.macd(close)
    assert m["macd"].iloc[:25].isna().all()
    assert not np.isnan(float(m["macd"].iloc[25]))


# --------------------------------------------------------------------------- #
# Stochastic
# --------------------------------------------------------------------------- #
def test_stochastic_at_extremes():
    # close pinned to range high -> fast_k = 100; to range low -> 0
    high = np.full(20, 12.0)
    low = np.full(20, 8.0)
    close_hi = pd.Series(np.full(20, 12.0), index=idx(20))
    close_lo = pd.Series(np.full(20, 8.0), index=idx(20))
    st_hi = I.stochastic(pd.Series(high, index=idx(20)), pd.Series(low, index=idx(20)), close_hi)
    st_lo = I.stochastic(pd.Series(high, index=idx(20)), pd.Series(low, index=idx(20)), close_lo)
    assert st_hi["fast_k"].iloc[-1] == pytest.approx(100.0)
    assert st_lo["fast_k"].iloc[-1] == pytest.approx(0.0)
    assert list(st_hi.columns) == ["slow_k", "fast_k", "d"]


# --------------------------------------------------------------------------- #
# Stochastic RSI
# --------------------------------------------------------------------------- #
def test_stochastic_rsi_bounds():
    rng = np.random.default_rng(7)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1, 150)), index=idx(150))
    out = I.stochastic_rsi(close)
    valid = out.dropna()
    assert len(valid) > 0
    assert (valid >= -1e-9).all().all()
    assert (valid <= 100 + 1e-9).all().all()
    assert list(out.columns) == ["stoch_rsi_k", "stoch_rsi_d"]


# --------------------------------------------------------------------------- #
# VWAP
# --------------------------------------------------------------------------- #
def test_vwap_hand_built_session():
    # One session, 3 bars, volume-weighted typical prices
    df = pd.DataFrame(
        {
            "high": [11.0, 13.0, 12.0],
            "low": [9.0, 10.0, 8.0],
            "close": [10.0, 12.0, 9.0],
            "volume": [100.0, 200.0, 100.0],
        },
        index=pd.date_range("2024-01-02 09:30", periods=3, freq="h"),
    )
    tp = (df["high"] + df["low"] + df["close"]) / 3
    expected = (tp * df["volume"]).cumsum() / df["volume"].cumsum()
    out = I.vwap(df)
    for i in range(3):
        assert out.iloc[i] == pytest.approx(expected.iloc[i])
    # bar 0: tp=10 -> vwap=10; bar1: tp=(10*10+11.667*200)/300
    assert out.iloc[0] == pytest.approx(10.0)
    assert out.iloc[1] == pytest.approx((10 * 100 + (13 + 10 + 12) / 3 * 200) / 300)


def test_vwap_daily_bars_cumulative_from_start():
    df = ohlcv([10.0, 11, 12], high=[11, 12, 13], low=[9, 10, 11], volume=[1, 1, 2])
    out = I.vwap(df)
    tp = (df["high"] + df["low"] + df["close"]) / 3
    expected = (tp * df["volume"]).cumsum() / df["volume"].cumsum()
    assert np.allclose(out.to_numpy(), expected.to_numpy())


# --------------------------------------------------------------------------- #
# ATR
# --------------------------------------------------------------------------- #
def test_atr_constant_range():
    # constant range bars: TR = high-low = 2 -> ATR = 2
    n = 30
    df = pd.DataFrame(
        {"high": np.full(n, 12.0), "low": np.full(n, 10.0), "close": np.full(n, 11.0)},
        index=idx(n),
    )
    out = I.atr(df["high"], df["low"], df["close"], 14)
    assert out.iloc[:13].isna().all()
    assert np.allclose(out.iloc[13:].to_numpy(), 2.0)


def test_atr_first_bar_gap():
    # bar0: H=11,L=9 -> TR=2. bar1: close prev=10, H=13,L=10 -> TR=max(3,3,0)=3
    high = pd.Series([11.0, 13.0], index=idx(2))
    low = pd.Series([9.0, 10.0], index=idx(2))
    close = pd.Series([10.0, 12.0], index=idx(2))
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    assert tr.iloc[0] == pytest.approx(2.0)
    assert tr.iloc[1] == pytest.approx(3.0)


# --------------------------------------------------------------------------- #
# Bollinger
# --------------------------------------------------------------------------- #
def test_bollinger_symmetry_and_values():
    close = pd.Series([1.0, 2, 3, 4, 5, 6, 7, 8, 9, 10], index=idx(10))
    bb = I.bollinger(close, 5, 2.0)
    assert list(bb.columns) == ["middle", "upper", "lower", "bandwidth", "percent_b"]
    mid = bb["middle"].iloc[-1]
    assert mid == pytest.approx(8.0)  # (6+7+8+9+10)/5
    sd = np.std([6, 7, 8, 9, 10], ddof=0)
    assert bb["upper"].iloc[-1] == pytest.approx(8.0 + 2 * sd)
    assert bb["lower"].iloc[-1] == pytest.approx(8.0 - 2 * sd)
    # symmetry: upper-middle == middle-lower
    for i in range(4, 10):
        assert bb["upper"].iloc[i] - bb["middle"].iloc[i] == pytest.approx(
            bb["middle"].iloc[i] - bb["lower"].iloc[i]
        )
    assert bb["bandwidth"].iloc[-1] == pytest.approx((4 * sd) / 8.0)
    # percent_b = (close - lower) / (upper - lower), hand-computed
    upper, lower = 8.0 + 2 * sd, 8.0 - 2 * sd
    assert bb["percent_b"].iloc[-1] == pytest.approx((10.0 - lower) / (upper - lower))


# --------------------------------------------------------------------------- #
# Relative volume
# --------------------------------------------------------------------------- #
def test_relative_volume():
    vol = pd.Series([100.0] * 25, index=idx(25))
    vol.iloc[-1] = 200.0
    out = I.relative_volume(vol, 20)
    assert out.iloc[:19].isna().all()
    assert out.iloc[-1] == pytest.approx(200.0 / ((19 * 100 + 200) / 20))


# --------------------------------------------------------------------------- #
# Column normalization + graceful degradation
# --------------------------------------------------------------------------- #
def test_normalize_columns_title_case():
    df = pd.DataFrame(
        {"Open": [1.0], "High": [2.0], "Low": [0.5], "Close": [1.5], "Volume": [10.0]},
        index=idx(1),
    )
    out = I.normalize_columns(df)
    assert list(out.columns) == ["open", "high", "low", "close", "volume"]


def test_empty_inputs_do_not_crash():
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"], index=idx(0))
    for fn in (I.sma, I.ema, I.rsi):
        res = fn(empty["close"], 5) if fn is not I.rsi else fn(empty["close"])
        assert len(res) == 0
    m = I.macd(empty["close"])
    assert len(m) == 0
    assert len(I.stochastic(empty["high"], empty["low"], empty["close"])) == 0
    assert len(I.stochastic_rsi(empty["close"])) == 0
    assert len(I.vwap(empty)) == 0
    assert len(I.atr(empty["high"], empty["low"], empty["close"])) == 0
    assert len(I.bollinger(empty["close"])) == 0
    assert len(I.relative_volume(empty["volume"])) == 0


def test_short_input_all_nan():
    close = pd.Series([1.0, 2.0, 3.0], index=idx(3))
    assert I.sma(close, 20).isna().all()
    assert I.rsi(close).isna().all()
    assert I.macd(close)["macd"].isna().all()
    assert I.atr(close, close, close).isna().all()
    assert I.bollinger(close)["middle"].isna().all()
    assert I.relative_volume(pd.Series([1.0, 2.0, 3.0], index=idx(3)), 20).isna().all()