"""Candlestick pattern detectors — boolean Series, True on the signal bar.

All detectors are pure pandas/numpy math over OHLC bars with a DatetimeIndex
and lowercase columns ``open/high/low/close`` (title-case accepted via
``indicators.normalize_columns``). Nothing here predicts the future; a True
value simply describes the completed bar.

Shared geometry (per bar ``t``):
    body   = |close - open|
    range  = high - low
    upper  = high - max(open, close)
    lower  = min(open, close) - low

Trend filter for shape-ambiguous patterns (hammer / hanging man / inverted
hammer / shooting star): the trend of the *previous* bar,
``close[t-1] < sma(close, lookback)[t-1]`` (downtrend) or the mirror
(uptrend), ``lookback=5`` by default. NaN trend -> pattern is False.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import normalize_columns

__all__ = [
    "doji",
    "hammer",
    "hanging_man",
    "inverted_hammer",
    "shooting_star",
    "bullish_engulfing",
    "bearish_engulfing",
    "dark_cloud_cover",
    "piercing_line",
    "morning_star",
    "evening_star",
    "three_white_soldiers",
    "three_black_crows",
    "harami",
    "harami_cross",
    "marubozu",
    "spinning_top",
    "detect_patterns",
    "summarize",
]

PATTERN_NAMES = (
    "doji",
    "hammer",
    "hanging_man",
    "inverted_hammer",
    "shooting_star",
    "bullish_engulfing",
    "bearish_engulfing",
    "dark_cloud_cover",
    "piercing_line",
    "morning_star",
    "evening_star",
    "three_white_soldiers",
    "three_black_crows",
    "harami",
    "harami_cross",
    "marubozu",
    "spinning_top",
)


def _ohlc(df: pd.DataFrame) -> pd.DataFrame:
    df = normalize_columns(df)
    missing = [c for c in ("open", "high", "low", "close") if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    out = df[["open", "high", "low", "close"]].copy()
    out.columns = ["open", "high", "low", "close"]
    return out


def _parts(o: pd.DataFrame) -> dict[str, pd.Series]:
    """Derived geometry: body, range, upper/lower shadow, direction flags."""
    return {
        "o": o["open"],
        "h": o["high"],
        "l": o["low"],
        "c": o["close"],
        "body": (o["close"] - o["open"]).abs(),
        "range": o["high"] - o["low"],
        "upper": o["high"] - o[["open", "close"]].max(axis=1),
        "lower": o[["open", "close"]].min(axis=1) - o["low"],
        "bullish": o["close"] > o["open"],
        "bearish": o["close"] < o["open"],
    }


def _trend_down(o: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Previous bar closed below its trailing sma(lookback) (downtrend)."""
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    prev_close = o["close"].shift(1)
    sma_prev = o["close"].rolling(lookback, min_periods=lookback).mean().shift(1)
    return prev_close < sma_prev  # NaN -> False


def _trend_up(o: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Previous bar closed above its trailing sma(lookback) (uptrend)."""
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    prev_close = o["close"].shift(1)
    sma_prev = o["close"].rolling(lookback, min_periods=lookback).mean().shift(1)
    return prev_close > sma_prev


# --------------------------------------------------------------------------- #
# Single-bar patterns
# --------------------------------------------------------------------------- #
def doji(df: pd.DataFrame) -> pd.Series:
    """Doji: ``body <= 0.1 * range`` with ``range > 0`` (open ~= close)."""
    p = _parts(_ohlc(df))
    return (p["range"] > 0) & (p["body"] <= 0.1 * p["range"])


def marubozu(df: pd.DataFrame) -> pd.Series:
    """Marubozu: no shadows — ``high == max(open, close)`` and
    ``low == min(open, close)`` with ``high > low``."""
    o = _ohlc(df)
    return (o["high"] == o[["open", "close"]].max(axis=1)) & (
        o["low"] == o[["open", "close"]].min(axis=1)
    ) & (o["high"] > o["low"])


def spinning_top(df: pd.DataFrame) -> pd.Series:
    """Spinning top: small body (``body <= 0.3*range``, ``range > 0``) with
    both shadows at least as long as the body (``upper >= body`` and
    ``lower >= body``)."""
    p = _parts(_ohlc(df))
    return (
        (p["range"] > 0)
        & (p["body"] <= 0.3 * p["range"])
        & (p["upper"] >= p["body"])
        & (p["lower"] >= p["body"])
    )


def hammer(df: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Hammer: in a downtrend (previous close < sma(lookback), default 5),
    small body near the top (``body <= 0.1*range``), lower shadow >= 2x body,
    upper shadow <= 0.1*range."""
    p = _parts(_ohlc(df))
    cond = (
        (p["range"] > 0)
        & (p["body"] <= 0.1 * p["range"])
        & (p["lower"] >= 2.0 * p["body"])
        & (p["upper"] <= 0.1 * p["range"])
    )
    return cond & _trend_down(_ohlc(df), lookback)


def hanging_man(df: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Hanging man: same shape as hammer (small body near top, lower shadow
    >= 2x body, tiny upper shadow) but in an *uptrend*."""
    p = _parts(_ohlc(df))
    cond = (
        (p["range"] > 0)
        & (p["body"] <= 0.1 * p["range"])
        & (p["lower"] >= 2.0 * p["body"])
        & (p["upper"] <= 0.1 * p["range"])
    )
    return cond & _trend_up(_ohlc(df), lookback)


def inverted_hammer(df: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Inverted hammer: in a downtrend, small body near the bottom
    (``body <= 0.1*range``), upper shadow >= 2x body, lower shadow <= 0.5x body."""
    p = _parts(_ohlc(df))
    cond = (
        (p["range"] > 0)
        & (p["body"] <= 0.1 * p["range"])
        & (p["upper"] >= 2.0 * p["body"])
        & (p["lower"] <= 0.5 * p["body"])
    )
    return cond & _trend_down(_ohlc(df), lookback)


def shooting_star(df: pd.DataFrame, lookback: int = 5) -> pd.Series:
    """Shooting star: mirror of inverted hammer in an uptrend — small body
    near the bottom, upper shadow >= 2x body, lower shadow <= 0.5x body."""
    p = _parts(_ohlc(df))
    cond = (
        (p["range"] > 0)
        & (p["body"] <= 0.1 * p["range"])
        & (p["upper"] >= 2.0 * p["body"])
        & (p["lower"] <= 0.5 * p["body"])
    )
    return cond & _trend_up(_ohlc(df), lookback)


# --------------------------------------------------------------------------- #
# Two-bar patterns
# --------------------------------------------------------------------------- #
def bullish_engulfing(df: pd.DataFrame) -> pd.Series:
    """Bullish engulfing: previous bar bearish, current bar bullish, and the
    current real body engulfs the previous one:
    ``open[t] <= close[t-1]`` and ``close[t] >= open[t-1]``."""
    o = _ohlc(df)
    p = _parts(o)
    return (
        p["bearish"].shift(1, fill_value=False)
        & p["bullish"]
        & (o["open"] <= o["close"].shift(1))
        & (o["close"] >= o["open"].shift(1))
    )


def bearish_engulfing(df: pd.DataFrame) -> pd.Series:
    """Bearish engulfing: previous bar bullish, current bar bearish, and the
    current real body engulfs the previous one:
    ``open[t] >= close[t-1]`` and ``close[t] <= open[t-1]``."""
    o = _ohlc(df)
    p = _parts(o)
    return (
        p["bullish"].shift(1, fill_value=False)
        & p["bearish"]
        & (o["open"] >= o["close"].shift(1))
        & (o["close"] <= o["open"].shift(1))
    )


def dark_cloud_cover(df: pd.DataFrame) -> pd.Series:
    """Dark cloud cover: previous bar bullish; current bar opens above the
    previous close (gap up), is bearish, and closes below the midpoint of the
    previous body (and below the previous open)."""
    o = _ohlc(df)
    p = _parts(o)
    prev_mid = (o["open"].shift(1) + o["close"].shift(1)) / 2.0
    return (
        p["bullish"].shift(1, fill_value=False)
        & p["bearish"]
        & (o["open"] > o["close"].shift(1))
        & (o["close"] < prev_mid)
        & (o["close"] < o["open"].shift(1))
    )


def piercing_line(df: pd.DataFrame) -> pd.Series:
    """Piercing line: previous bar bearish; current bar opens below the
    previous close (gap down), is bullish, and closes above the midpoint of
    the previous body (but below the previous open)."""
    o = _ohlc(df)
    p = _parts(o)
    prev_mid = (o["open"].shift(1) + o["close"].shift(1)) / 2.0
    return (
        p["bearish"].shift(1, fill_value=False)
        & p["bullish"]
        & (o["open"] < o["close"].shift(1))
        & (o["close"] > prev_mid)
        & (o["close"] < o["open"].shift(1))
    )


def harami(df: pd.DataFrame) -> pd.Series:
    """Harami: previous bar has a substantially larger body
    (``body[t] >= 2 * body[t+1]`` — i.e. prior >= 2x current) and the current
    real body is strictly contained inside the previous real body."""
    o = _ohlc(df)
    p = _parts(o)
    prev_hi = o[["open", "close"]].max(axis=1).shift(1)
    prev_lo = o[["open", "close"]].min(axis=1).shift(1)
    cur_hi = o[["open", "close"]].max(axis=1)
    cur_lo = o[["open", "close"]].min(axis=1)
    return (
        (p["body"].shift(1) >= 2.0 * p["body"])
        & (cur_hi < prev_hi)
        & (cur_lo > prev_lo)
    )


def harami_cross(df: pd.DataFrame) -> pd.Series:
    """Harami cross: harami whose current bar is a doji
    (``body <= 0.1 * range``, ``range > 0``)."""
    o = _ohlc(df)
    p = _parts(o)
    prev_hi = o[["open", "close"]].max(axis=1).shift(1)
    prev_lo = o[["open", "close"]].min(axis=1).shift(1)
    cur_hi = o[["open", "close"]].max(axis=1)
    cur_lo = o[["open", "close"]].min(axis=1)
    doji_cur = (p["range"] > 0) & (p["body"] <= 0.1 * p["range"])
    return (
        (p["body"].shift(1) >= 2.0 * p["body"])
        & (cur_hi < prev_hi)
        & (cur_lo > prev_lo)
        & doji_cur
    )


# --------------------------------------------------------------------------- #
# Three-bar patterns
# --------------------------------------------------------------------------- #
def morning_star(df: pd.DataFrame) -> pd.Series:
    """Morning star (3 bars t-2..t): bar0 bearish with a large body; bar1 a
    small-bodied star gapping below bar0's close (``body1 <= 0.5*body0``,
    ``open1 < close0``); bar2 bullish with ``body2 >= 0.5*body0`` closing at
    or above the midpoint of bar0's body."""
    o = _ohlc(df)
    p = _parts(o)
    b0, b1, b2 = p["body"].shift(2), p["body"].shift(1), p["body"]
    mid0 = (o["open"].shift(2) + o["close"].shift(2)) / 2.0
    return (
        p["bearish"].shift(2, fill_value=False)
        & (o["open"].shift(1) < o["close"].shift(2))
        & (b1 <= 0.5 * b0)
        & p["bullish"]
        & (b2 >= 0.5 * b0)
        & (o["close"] >= mid0)
    )


def evening_star(df: pd.DataFrame) -> pd.Series:
    """Evening star (mirror of morning star): bar0 bullish large body; bar1
    small-bodied star gapping above bar0's close; bar2 bearish closing at or
    below the midpoint of bar0's body."""
    o = _ohlc(df)
    p = _parts(o)
    b0, b1, b2 = p["body"].shift(2), p["body"].shift(1), p["body"]
    mid0 = (o["open"].shift(2) + o["close"].shift(2)) / 2.0
    return (
        p["bullish"].shift(2, fill_value=False)
        & (o["open"].shift(1) > o["close"].shift(2))
        & (b1 <= 0.5 * b0)
        & p["bearish"]
        & (b2 >= 0.5 * b0)
        & (o["close"] <= mid0)
    )


def three_white_soldiers(df: pd.DataFrame) -> pd.Series:
    """Three white soldiers: three consecutive bullish bars, each closing
    above the previous close, each opening inside the previous real body
    (``open[t] >= min(open,close)[t-1]`` and ``<= max(open,close)[t-1]``)."""
    o = _ohlc(df)
    p = _parts(o)
    body_hi = o[["open", "close"]].max(axis=1)
    body_lo = o[["open", "close"]].min(axis=1)
    return (
        p["bullish"]
        & p["bullish"].shift(1, fill_value=False)
        & p["bullish"].shift(2, fill_value=False)
        & (o["close"] > o["close"].shift(1))
        & (o["close"].shift(1) > o["close"].shift(2))
        & (o["open"] >= body_lo.shift(1))
        & (o["open"] <= body_hi.shift(1))
        & (o["open"].shift(1) >= body_lo.shift(2))
        & (o["open"].shift(1) <= body_hi.shift(2))
    )


def three_black_crows(df: pd.DataFrame) -> pd.Series:
    """Three black crows: mirror — three consecutive bearish bars, each
    closing below the previous close, each opening inside the previous real
    body."""
    o = _ohlc(df)
    p = _parts(o)
    body_hi = o[["open", "close"]].max(axis=1)
    body_lo = o[["open", "close"]].min(axis=1)
    return (
        p["bearish"]
        & p["bearish"].shift(1, fill_value=False)
        & p["bearish"].shift(2, fill_value=False)
        & (o["close"] < o["close"].shift(1))
        & (o["close"].shift(1) < o["close"].shift(2))
        & (o["open"] >= body_lo.shift(1))
        & (o["open"] <= body_hi.shift(1))
        & (o["open"].shift(1) >= body_lo.shift(2))
        & (o["open"].shift(1) <= body_hi.shift(2))
    )


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #
def detect_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """Run every detector and return a boolean DataFrame (one column per
    pattern name, aligned to the input index). Empty input yields an empty
    DataFrame with all pattern columns."""
    o = _ohlc(df)
    cols = {
        "doji": doji(o),
        "hammer": hammer(o),
        "hanging_man": hanging_man(o),
        "inverted_hammer": inverted_hammer(o),
        "shooting_star": shooting_star(o),
        "bullish_engulfing": bullish_engulfing(o),
        "bearish_engulfing": bearish_engulfing(o),
        "dark_cloud_cover": dark_cloud_cover(o),
        "piercing_line": piercing_line(o),
        "morning_star": morning_star(o),
        "evening_star": evening_star(o),
        "three_white_soldiers": three_white_soldiers(o),
        "three_black_crows": three_black_crows(o),
        "harami": harami(o),
        "harami_cross": harami_cross(o),
        "marubozu": marubozu(o),
        "spinning_top": spinning_top(o),
    }
    out = pd.concat(cols, axis=1)
    out.columns = list(PATTERN_NAMES)
    return out


def summarize(df: pd.DataFrame, last_n: int = 1) -> list[dict]:
    """List recent pattern hits over the last ``last_n`` bars (default 1).

    Returns a list of dicts ``{"date": iso-date-string, "patterns": [names]}``
    ordered oldest -> newest. Bars with no hits get an empty list.
    """
    last_n = int(last_n)
    if last_n < 1:
        raise ValueError("last_n must be >= 1")
    pats = detect_patterns(df)
    hits: list[dict] = []
    for ts, row in pats.tail(last_n).iterrows():
        names = [c for c in pats.columns if bool(row[c])]
        date = ts.date().isoformat() if hasattr(ts, "date") else str(ts)
        hits.append({"date": date, "patterns": names})
    return hits