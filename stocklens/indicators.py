"""Core technical indicators — pure pandas/numpy math, fully deterministic.

Conventions:
- Input series/DataFrames use a DatetimeIndex and lowercase columns
  ``open/high/low/close/volume``. Title-case columns are accepted via
  :func:`normalize_columns`.
- Outputs are Series/DataFrames aligned to the input index. Warmup bars
  (fewer than ``n`` observations) are NaN — never fabricated.
- No network access, no randomness, no lookahead.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = [
    "normalize_columns",
    "sma",
    "ema",
    "rsi",
    "macd",
    "stochastic",
    "stochastic_rsi",
    "vwap",
    "atr",
    "bollinger",
    "relative_volume",
]

REQUIRED_COLUMNS = ("open", "high", "low", "close", "volume")


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of *df* with stripped, lowercased column names.

    Accepts title-case (``Open``, ``Close``, ...) as well as lowercase input.
    The DataFrame itself is not modified.
    """
    out = df.copy()
    out.columns = [str(c).strip().lower() for c in out.columns]
    return out


def _require(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    df = normalize_columns(df)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    return df


def _check_n(n: int, name: str = "n") -> int:
    n = int(n)
    if n < 1:
        raise ValueError(f"{name} must be >= 1, got {n}")
    return n


# --------------------------------------------------------------------------- #
# Moving averages
# --------------------------------------------------------------------------- #
def sma(close: pd.Series, n: int) -> pd.Series:
    """Simple moving average: ``sum(close[t-n+1..t]) / n``.

    Period default: caller-supplied ``n``. First ``n-1`` bars are NaN.
    """
    n = _check_n(n)
    return close.rolling(n, min_periods=n).mean()


def ema(close: pd.Series, n: int) -> pd.Series:
    """Exponential moving average with ``alpha = 2/(n+1)`` (span=n),
    recursive ``ema[t] = alpha*close[t] + (1-alpha)*ema[t-1]`` seeded by the
    first close (pandas ``ewm(span=n, adjust=False)``).

    The first ``n-1`` bars are set to NaN as warmup.
    """
    n = _check_n(n)
    out = close.ewm(span=n, adjust=False).mean()
    if n > 1:
        out.iloc[: n - 1] = np.nan
    return out


# --------------------------------------------------------------------------- #
# Momentum
# --------------------------------------------------------------------------- #
def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Relative Strength Index using Wilder smoothing.

    ``delta = close.diff()``; ``gain = max(delta, 0)``; ``loss = max(-delta, 0)``.
    ``avg_gain``/``avg_loss`` are Wilder-smoothed (``ewm(alpha=1/n,
    adjust=False)``, seeded with the first values), and
    ``RSI = 100 - 100 / (1 + avg_gain/avg_loss)``.

    Edge cases: ``avg_loss == 0`` and ``avg_gain > 0`` -> 100; both zero
    (flat series) -> 50. First ``n`` bars are NaN (warmup).
    """
    n = _check_n(n)
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / n, min_periods=n, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / n, min_periods=n, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - 100.0 / (1.0 + rs)
    out = out.where(avg_loss > 0.0, np.nan)
    out[(avg_loss == 0.0) & (avg_gain > 0.0)] = 100.0
    out[(avg_loss == 0.0) & (avg_gain == 0.0)] = 50.0
    return out


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    """MACD: ``macd = ema(close, fast) - ema(close, slow)``;
    ``signal = ema(macd, signal)``; ``histogram = macd - signal``.

    Defaults: fast=12, slow=26, signal=9. Warmup bars (until ``slow-1`` and
    ``slow+signal-2`` respectively) are NaN. Returns DataFrame with columns
    ``macd``, ``signal``, ``histogram``.
    """
    fast = _check_n(fast, "fast")
    slow = _check_n(slow, "slow")
    signal = _check_n(signal, "signal")
    if fast >= slow:
        raise ValueError("fast period must be < slow period")
    ema_fast = ema(close, fast)
    ema_slow = ema(close, slow)
    macd_line = ema_fast - ema_slow
    sig = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame(
        {
            "macd": macd_line,
            "signal": sig,
            "histogram": macd_line - sig,
        },
        index=close.index,
    )


def stochastic(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    k_period: int = 14,
    k_smooth: int = 3,
    d_period: int = 3,
) -> pd.DataFrame:
    """Stochastic oscillator.

    ``fast_k = 100 * (close - lowest(low, k_period)) /
    (highest(high, k_period) - lowest(low, k_period))``;
    ``slow_k = sma(fast_k, k_smooth)``; ``d = sma(slow_k, d_period)``.
    Defaults: k_period=14, k_smooth=3, d_period=3. A zero high-low range over
    the window yields NaN. Returns DataFrame ``[slow_k, fast_k, d]``.
    """
    k_period = _check_n(k_period, "k_period")
    k_smooth = _check_n(k_smooth, "k_smooth")
    d_period = _check_n(d_period, "d_period")
    lo = low.rolling(k_period, min_periods=k_period).min()
    hi = high.rolling(k_period, min_periods=k_period).max()
    rng = hi - lo
    fast_k = 100.0 * (close - lo) / rng.where(rng != 0.0)
    slow_k = fast_k.rolling(k_smooth, min_periods=k_smooth).mean()
    d = slow_k.rolling(d_period, min_periods=d_period).mean()
    return pd.DataFrame(
        {"slow_k": slow_k, "fast_k": fast_k, "d": d}, index=close.index
    )


def stochastic_rsi(
    close: pd.Series,
    rsi_n: int = 14,
    stoch_n: int = 14,
    k: int = 3,
    d: int = 3,
) -> pd.DataFrame:
    """Stochastic RSI.

    ``rsi = rsi(close, rsi_n)`` (Wilder); raw stoch of RSI over ``stoch_n``
    bars: ``100*(rsi - min(rsi, stoch_n)) / (max(rsi, stoch_n) - min(...))``;
    ``stoch_rsi_k = sma(raw, k)``, ``stoch_rsi_d = sma(stoch_rsi_k, d)``.
    Defaults: rsi_n=14, stoch_n=14, k=3, d=3. Returns DataFrame
    ``[stoch_rsi_k, stoch_rsi_d]``. Zero RSI range -> NaN.
    """
    rsi_n = _check_n(rsi_n, "rsi_n")
    stoch_n = _check_n(stoch_n, "stoch_n")
    k = _check_n(k, "k")
    d = _check_n(d, "d")
    r = rsi(close, rsi_n)
    lo = r.rolling(stoch_n, min_periods=stoch_n).min()
    hi = r.rolling(stoch_n, min_periods=stoch_n).max()
    rng = hi - lo
    raw = 100.0 * (r - lo) / rng.where(rng != 0.0)
    kk = raw.rolling(k, min_periods=k).mean()
    dd = kk.rolling(d, min_periods=d).mean()
    return pd.DataFrame(
        {"stoch_rsi_k": kk, "stoch_rsi_d": dd}, index=close.index
    )


# --------------------------------------------------------------------------- #
# Volume / volatility
# --------------------------------------------------------------------------- #
def vwap(df: pd.DataFrame, anchor: str = "D") -> pd.Series:
    """Volume-weighted average price, session-anchored.

    ``tp = (high + low + close) / 3``; ``vwap = cumsum(tp*volume) /
    cumsum(volume)`` within each session. With ``anchor='D'`` sessions are
    calendar dates (``index.normalize()``); if every bar is its own date
    (daily bars) the whole series is treated as one cumulative session from
    series start. ``anchor=None`` (or a non-DatetimeIndex) always uses a
    single session. Zero cumulative volume yields NaN.
    """
    df = _require(df, ("high", "low", "close", "volume"))
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    volume = df["volume"].astype(float)
    tp = (high + low + close) / 3.0
    pv = tp * volume
    if len(df) == 0:
        return pd.Series(dtype=float, index=df.index, name="vwap")
    session: pd.Series | None = None
    if anchor is not None and isinstance(df.index, pd.DatetimeIndex):
        dates = df.index.normalize()
        if dates.nunique() != len(df):  # intraday bars: group by calendar date
            session = pd.Series(dates.factorize()[0], index=df.index)
        # else: daily bars -> one cumulative session from series start
    if session is None:
        cum_pv = pv.cumsum()
        cum_v = volume.cumsum()
    else:
        cum_pv = pv.groupby(session).cumsum()
        cum_v = volume.groupby(session).cumsum()
    return (cum_pv / cum_v.where(cum_v != 0.0)).rename("vwap")


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """Average True Range, Wilder smoothing (default n=14).

    ``TR[t] = max(high-low, |high-close[t-1]|, |low-close[t-1]|)`` (first bar:
    ``high-low``). ``ATR`` is the Wilder-smoothed mean
    (``ewm(alpha=1/n, adjust=False)``). First ``n-1`` bars are NaN.
    """
    n = _check_n(n)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out = tr.ewm(alpha=1.0 / n, min_periods=n, adjust=False).mean()
    return out.rename("atr")


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    """Bollinger bands.

    ``middle = sma(close, n)``; ``sd`` = rolling population standard deviation
    (ddof=0) over the same window; ``upper = middle + k*sd``;
    ``lower = middle - k*sd``; ``bandwidth = (upper-lower)/middle``;
    ``percent_b = (close-lower)/(upper-lower)``. Defaults: n=20, k=2.0.
    Zero-width band -> NaN for bandwidth/percent_b. Returns DataFrame
    ``[middle, upper, lower, bandwidth, percent_b]``.
    """
    n = _check_n(n)
    if k <= 0:
        raise ValueError("k must be > 0")
    middle = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    upper = middle + k * sd
    lower = middle - k * sd
    width = upper - lower
    bandwidth = (width / middle.where(middle != 0.0)).rename("bandwidth")
    percent_b = ((close - lower) / width.where(width != 0.0)).rename("percent_b")
    return pd.DataFrame(
        {
            "middle": middle,
            "upper": upper,
            "lower": lower,
            "bandwidth": bandwidth,
            "percent_b": percent_b,
        },
        index=close.index,
    )


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Relative volume: ``volume / sma(volume, n)`` (default n=20).

    First ``n-1`` bars are NaN; zero average volume yields NaN.
    """
    n = _check_n(n)
    avg = sma(volume, n)
    return (volume / avg.where(avg != 0.0)).rename("relative_volume")