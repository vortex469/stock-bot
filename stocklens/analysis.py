"""Higher-level analysis: support/resistance levels, divergences, composite
indicator table and a deterministic technical summary.

Pure pandas/numpy math over OHLCV DataFrames (DatetimeIndex, lowercase
columns; title-case accepted via ``indicators.normalize_columns``). Insufficient
history yields NaN / empty results — never fabricated values, never crashes on
edge inputs. No price predictions: every signal describes the current or past
state only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import indicators as ind
from .indicators import normalize_columns

__all__ = [
    "find_support_resistance",
    "detect_divergence",
    "compute_indicators",
    "technical_summary",
]


def _prepare(df: pd.DataFrame) -> pd.DataFrame:
    df = normalize_columns(df)
    missing = [c for c in ("open", "high", "low", "close") if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    return df


# --------------------------------------------------------------------------- #
# Support / resistance
# --------------------------------------------------------------------------- #
def find_support_resistance(
    df: pd.DataFrame,
    lookback: int = 120,
    tolerance_pct: float = 1.5,
    max_levels: int = 6,
) -> list[dict]:
    """Clustered swing-high/swing-low levels.

    Swing points are pivots with a left/right window of 5 bars (a pivot high
    is the highest high within +-5 bars; a pivot low the lowest low). Pivots
    are clustered when their price is within ``tolerance_pct`` percent of the
    cluster mean (single-linkage merge). Each level is reported as
    ``{"price": float, "touches": int, "kind": "support"|"resistance"}`` where
    kind is decided relative to the latest close (levels at/below it are
    support, above it resistance). Levels are sorted by touch count (desc) then
    price, truncated to ``max_levels`` (default 6). Lookback default 120 bars,
    tolerance default 1.5%. Empty/short inputs return [].
    """
    df = _prepare(df)
    lookback = int(lookback)
    if lookback < 1 or tolerance_pct < 0 or max_levels < 1:
        return []
    win = df.tail(lookback)
    if len(win) < 3:
        return []
    half = 5  # pivot window

    pivots: list[tuple[float, str]] = []
    highs = win["high"].to_numpy(dtype=float)
    lows = win["low"].to_numpy(dtype=float)
    n = len(win)
    for i in range(half, n - half):
        h_slice = highs[i - half : i + half + 1]
        l_slice = lows[i - half : i + half + 1]
        if highs[i] == h_slice.max() and (h_slice == highs[i]).sum() == 1:
            pivots.append((float(highs[i]), "resistance"))
        if lows[i] == l_slice.min() and (l_slice == lows[i]).sum() == 1:
            pivots.append((float(lows[i]), "support"))
    if not pivots:
        return []

    pivots.sort(key=lambda x: x[0])
    tol = tolerance_pct / 100.0
    clusters: list[list[float]] = [[pivots[0][0]]]
    for price, _kind in pivots[1:]:
        mean = sum(clusters[-1]) / len(clusters[-1])
        if mean != 0 and abs(price - mean) / abs(mean) <= tol:
            clusters[-1].append(price)
        else:
            clusters.append([price])

    last_close = float(df["close"].iloc[-1])
    levels = [
        {
            "price": float(np.mean(c)),
            "touches": len(c),
            "kind": "support" if float(np.mean(c)) <= last_close else "resistance",
        }
        for c in clusters
    ]
    levels.sort(key=lambda lv: (-lv["touches"], lv["price"]))
    return levels[:max_levels]


# --------------------------------------------------------------------------- #
# Divergence
# --------------------------------------------------------------------------- #
def detect_divergence(
    close: pd.Series,
    rsi_or_histogram: pd.Series,
    lookback: int = 90,
    name: str = "oscillator",
) -> list[dict]:
    """Bullish/bearish divergence via pivot comparison (default lookback 90).

    Pivot lows/highs use a +-3 bar window. Bullish: price makes a lower low
    while the indicator makes a higher low between the last two pivot lows.
    Bearish: price makes a higher high while the indicator makes a lower high.
    Returns a list of dicts with keys ``type`` ("bullish"/"bearish"),
    ``indicator`` (the ``name`` argument, e.g. "rsi" or "macd_histogram"),
    ``start_idx``/``end_idx`` (positions in the *lookback window*, 0-based),
    ``price_low``/``price_low2`` (or ``price_high``/``price_high2``) and
    ``indicator_low``/``indicator_low2`` (or high variants) for the two pivots
    compared. Empty list when there are fewer than two usable pivots or the
    inputs are too short/empty.
    """
    close = pd.Series(close).astype(float)
    osc = pd.Series(rsi_or_histogram).astype(float)
    lookback = int(lookback)
    if lookback < 7 or len(close) < 8 or len(osc) < 8:
        return []
    close = pd.Series(close).astype(float).tail(lookback)
    osc_vals = np.asarray(pd.Series(rsi_or_histogram).tail(lookback), dtype=float)
    if len(osc_vals) != len(close):  # pad defensively (should not happen)
        osc_vals = np.resize(osc_vals, len(close))
    mask = close.notna().to_numpy() & ~np.isnan(osc_vals)
    if mask.sum() < 8:
        return []
    cv = np.where(mask, close.to_numpy(dtype=float), np.nan)
    ov = np.where(mask, osc_vals, np.nan)
    n = len(cv)
    half = 3
    lows: list[int] = []
    highs: list[int] = []
    for i in range(half, n - half):
        if np.isnan(cv[i]):
            continue
        c_slice = cv[i - half : i + half + 1]
        if cv[i] == np.nanmin(c_slice) and (c_slice == cv[i]).sum() == 1:
            lows.append(i)
        if cv[i] == np.nanmax(c_slice) and (c_slice == cv[i]).sum() == 1:
            highs.append(i)
    if len(lows) < 2 and len(highs) < 2:
        return []

    out: list[dict] = []
    if len(lows) >= 2:
        i1, i2 = lows[-2], lows[-1]
        if cv[i2] < cv[i1] and ov[i2] > ov[i1]:
            out.append(
                {
                    "type": "bullish",
                    "indicator": name,
                    "start_idx": int(i1),
                    "end_idx": int(i2),
                    "price_low": float(cv[i1]),
                    "price_low2": float(cv[i2]),
                    "indicator_low": float(ov[i1]),
                    "indicator_low2": float(ov[i2]),
                }
            )
    if len(highs) >= 2:
        j1, j2 = highs[-2], highs[-1]
        if cv[j2] > cv[j1] and ov[j2] < ov[j1]:
            out.append(
                {
                    "type": "bearish",
                    "indicator": name,
                    "start_idx": int(j1),
                    "end_idx": int(j2),
                    "price_high": float(cv[j1]),
                    "price_high2": float(cv[j2]),
                    "indicator_high": float(ov[j1]),
                    "indicator_high2": float(ov[j2]),
                }
            )
    return out


# --------------------------------------------------------------------------- #
# Composite indicators
# --------------------------------------------------------------------------- #
def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Combine the standard indicator set into one DataFrame.

    Adds columns: ``sma_20``, ``sma_50``, ``sma_200``, ``ema_12``, ``ema_26``,
    ``rsi_14``, ``macd``, ``macd_signal``, ``macd_histogram``, ``stoch_slow_k``,
    ``stoch_fast_k``, ``stoch_d``, ``stoch_rsi_k``, ``stoch_rsi_d``, ``vwap``,
    ``atr_14``, ``bb_middle``, ``bb_upper``, ``bb_lower``, ``bb_bandwidth``,
    ``bb_percent_b``, ``relative_volume_20``. Warmup bars are NaN. Column
    order otherwise preserved; input index preserved.
    """
    df = _prepare(df)
    out = df.copy()
    close, high, low = out["close"], out["high"], out["low"]
    volume = out["volume"] if "volume" in out.columns else pd.Series(
        np.nan, index=out.index
    )
    out["sma_20"] = ind.sma(close, 20)
    out["sma_50"] = ind.sma(close, 50)
    out["sma_200"] = ind.sma(close, 200)
    out["ema_12"] = ind.ema(close, 12)
    out["ema_26"] = ind.ema(close, 26)
    out["rsi_14"] = ind.rsi(close, 14)
    m = ind.macd(close)
    out["macd"] = m["macd"]
    out["macd_signal"] = m["signal"]
    out["macd_histogram"] = m["histogram"]
    st = ind.stochastic(high, low, close)
    out["stoch_slow_k"] = st["slow_k"]
    out["stoch_fast_k"] = st["fast_k"]
    out["stoch_d"] = st["d"]
    sr = ind.stochastic_rsi(close)
    out["stoch_rsi_k"] = sr["stoch_rsi_k"]
    out["stoch_rsi_d"] = sr["stoch_rsi_d"]
    out["vwap"] = ind.vwap(out)
    out["atr_14"] = ind.atr(high, low, close, 14)
    bb = ind.bollinger(close)
    out["bb_middle"] = bb["middle"]
    out["bb_upper"] = bb["upper"]
    out["bb_lower"] = bb["lower"]
    out["bb_bandwidth"] = bb["bandwidth"]
    out["bb_percent_b"] = bb["percent_b"]
    out["relative_volume_20"] = ind.relative_volume(volume, 20)
    return out


# --------------------------------------------------------------------------- #
# Technical summary
# --------------------------------------------------------------------------- #
def _f(x) -> float | None:
    """NaN-safe float for JSON-ish reporting; NaN -> None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(v) else v


def technical_summary(df: pd.DataFrame) -> dict:
    """Latest-state technical snapshot (no predictions — past/present only).

    Keys: ``close``, ``sma_20/50/200``, ``rsi_14``, ``macd``, ``macd_signal``,
    ``macd_histogram``, ``bb_percent_b``, ``atr_14``, ``relative_volume_20``,
    plus deterministic string signals:
    ``trend`` ("above sma50&sma200" / "below sma50&sma200" / "mixed" / "unknown"),
    ``rsi_state`` ("overbought">70 / "oversold"<30 / "neutral"),
    ``macd_state`` ("bullish"/"bearish"/"neutral" from histogram sign),
    ``bb_position`` ("above upper band"/"below lower band"/"inside bands"/
    "unknown"). NaN indicator values become None. Empty/short inputs return
    "unknown"/None values without raising.
    """
    df = _prepare(df)
    if len(df) == 0:
        return {
            "close": None,
            "sma_20": None,
            "sma_50": None,
            "sma_200": None,
            "rsi_14": None,
            "macd": None,
            "macd_signal": None,
            "macd_histogram": None,
            "bb_percent_b": None,
            "atr_14": None,
            "relative_volume_20": None,
            "trend": "unknown",
            "rsi_state": "unknown",
            "macd_state": "unknown",
            "bb_position": "unknown",
        }

    ci = compute_indicators(df)
    last = ci.iloc[-1]
    close = _f(last["close"])
    sma50 = _f(last["sma_50"])
    sma200 = _f(last["sma_200"])
    rsi = _f(last["rsi_14"])
    hist = _f(last["macd_histogram"])
    pct_b = _f(last["bb_percent_b"])

    if close is None or sma50 is None or sma200 is None:
        trend = "unknown"
    else:
        above50 = close > sma50
        above200 = close > sma200
        if above50 and above200:
            trend = "above sma50&sma200"
        elif not above50 and not above200:
            trend = "below sma50&sma200"
        else:
            trend = "mixed"

    if rsi is None:
        rsi_state = "unknown"
    elif rsi > 70:
        rsi_state = "overbought"
    elif rsi < 30:
        rsi_state = "oversold"
    else:
        rsi_state = "neutral"

    if hist is None:
        macd_state = "unknown"
    elif hist > 0:
        macd_state = "bullish"
    elif hist < 0:
        macd_state = "bearish"
    else:
        macd_state = "neutral"

    if pct_b is None:
        bb_position = "unknown"
    elif pct_b > 1.0:
        bb_position = "above upper band"
    elif pct_b < 0.0:
        bb_position = "below lower band"
    else:
        bb_position = "inside bands"

    return {
        "close": close,
        "sma_20": _f(last["sma_20"]),
        "sma_50": sma50,
        "sma_200": sma200,
        "rsi_14": rsi,
        "macd": _f(last["macd"]),
        "macd_signal": _f(last["macd_signal"]),
        "macd_histogram": hist,
        "bb_percent_b": pct_b,
        "atr_14": _f(last["atr_14"]),
        "relative_volume_20": _f(last["relative_volume_20"]),
        "trend": trend,
        "rsi_state": rsi_state,
        "macd_state": macd_state,
        "bb_position": bb_position,
    }