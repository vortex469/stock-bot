"""Fibonacci swing detection and retracement/extension levels.

Conventions (v0.3 contract, section B):
- ``find_swings`` locates pivot highs/lows: a pivot at bar *i* is the highest
  high / lowest low within +-``window`` bars, and only pivots CONFIRMED by the
  frame are reported — a pivot at *i* requires ``i + window <= len(df) - 1``
  (no look-ahead: pivots inside the last ``window`` bars are excluded because
  their right side is not yet observable).
- ``fib_retracements`` / ``fib_extensions`` measure ratios of the swing range
  ``(swing_high - swing_low)``. Retracement prices run from the swing extreme
  back toward the swing start: uptrend (low -> high) ``high - r*(high-low)``,
  downtrend (high -> low) ``low + r*(high-low)``. Extensions project beyond
  the swing extreme in the trend direction: uptrend ``high + (r-1)*(high-low)``,
  downtrend ``low - (r-1)*(high-low)``.
- Levels are reference levels, NOT predictions: classification ``hypothetical``
  with note ``"reference levels, not predictions"``.
- ``swing_high <= swing_low``, ``window < 1`` or an unknown direction raise
  ``ValueError``. Empty/short frames degrade to documented empty results.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import normalize_columns

__all__ = ["find_swings", "fib_retracements", "fib_extensions", "fib_analysis"]

_RETRACE_RATIOS = (0.236, 0.382, 0.5, 0.618, 0.786)
_EXTEND_RATIOS = (1.272, 1.618, 2.618)
_FIB_NOTE = "reference levels, not predictions"


def _require(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    df = normalize_columns(df)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    return df


def find_swings(df: pd.DataFrame, window: int = 5) -> list[dict]:
    """Confirmed pivot highs/lows within +-``window`` bars (no look-ahead).

    A pivot high at bar *i* is the unique highest ``high`` among bars
    ``[i-window, i+window]``; a pivot low the unique lowest ``low``. A pivot
    is only reported when it is confirmed inside the frame: ``i + window <=
    len(df) - 1`` — pivots in the last ``window`` bars are never used, because
    their right-hand side is not yet observable (deterministic, no look-ahead).

    Returns ``[{"kind": "high"|"low", "idx": int, "ts": pd.Timestamp,
    "price": float}]`` sorted by timestamp (ties on price resolved by index).
    ``window < 1`` raises ``ValueError``; frames shorter than ``2*window + 1``
    bars yield ``[]`` (documented empty result).
    """
    window = int(window)
    if window < 1:
        raise ValueError(f"window must be >= 1, got {window}")
    df = _require(df, ("high", "low"))
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    n = len(df)
    if n < 2 * window + 1:
        return []

    out: list[dict] = []
    for i in range(window, n - window):
        h_win = highs[i - window : i + window + 1]
        l_win = lows[i - window : i + window + 1]
        hv = highs[i]
        lv = lows[i]
        if hv == h_win.max() and (h_win == hv).sum() == 1:
            out.append({"kind": "high", "idx": i, "ts": df.index[i], "price": float(hv)})
        if lv == l_win.min() and (l_win == lv).sum() == 1:
            out.append({"kind": "low", "idx": i, "ts": df.index[i], "price": float(lv)})
    out.sort(key=lambda s: (s["ts"], s["idx"]))
    return out


def _check_swing(swing_high: float, swing_low: float) -> tuple[float, float, float]:
    try:
        sh = float(swing_high)
        sl = float(swing_low)
    except (TypeError, ValueError) as exc:
        raise ValueError("swing_high and swing_low must be numeric") from exc
    if not (sh > sl):
        raise ValueError(
            f"swing_high must be > swing_low, got swing_high={sh}, swing_low={sl}"
        )
    return sh, sl, sh - sl


def fib_retracements(swing_high: float, swing_low: float, direction: str = "up") -> dict:
    """Retracement levels of a swing range (ratios 0.236/0.382/0.5/0.618/0.786).

    Levels are measured from the swing extreme back toward the swing start:
    - ``direction="up"`` (uptrend swing, low -> high):
      ``price = high - r*(high-low)``
    - ``direction="down"`` (downtrend swing, high -> low):
      ``price = low + r*(high-low)``

    ``direction`` is an optional keyword (default ``"up"``); anything other
    than ``"up"``/``"down"`` raises ``ValueError``.

    Returns ``{"levels": [{"level", "price"}, ...], "direction", "swing_high",
    "swing_low", "range", "classification": "hypothetical", "note":
    "reference levels, not predictions"}``. ``swing_high <= swing_low`` raises
    ``ValueError``.
    """
    sh, sl, rng = _check_swing(swing_high, swing_low)
    direction = str(direction).strip().lower()
    if direction not in ("up", "down"):
        raise ValueError(f"direction must be 'up' or 'down', got {direction!r}")
    if direction == "up":
        levels = [{"level": r, "price": sh - r * rng} for r in _RETRACE_RATIOS]
    else:
        levels = [{"level": r, "price": sl + r * rng} for r in _RETRACE_RATIOS]
    return {
        "levels": levels,
        "direction": direction,
        "swing_high": sh,
        "swing_low": sl,
        "range": rng,
        "classification": "hypothetical",
        "note": _FIB_NOTE,
    }


def fib_extensions(swing_high: float, swing_low: float, direction: str) -> dict:
    """Extension targets beyond a swing (ratios 1.272/1.618/2.618).

    ``direction`` must be ``"up"`` or ``"down"`` (anything else raises
    ``ValueError``). Extensions are measured from the swing start in the
    trend direction, beyond the swing extreme:
    - up:   ``price = high + (r - 1) * (high - low)``
    - down: ``price = low - (r - 1) * (high - low)``

    Returns ``{"levels": [{"level", "price"}, ...], "direction", "swing_high",
    "swing_low", "range", "classification": "hypothetical", "note":
    "reference levels, not predictions"}``. ``swing_high <= swing_low`` raises
    ``ValueError``.
    """
    sh, sl, rng = _check_swing(swing_high, swing_low)
    direction = str(direction).strip().lower()
    if direction not in ("up", "down"):
        raise ValueError(f"direction must be 'up' or 'down', got {direction!r}")
    if direction == "up":
        levels = [
            {"level": r, "price": sh + (r - 1.0) * rng} for r in _EXTEND_RATIOS
        ]
    else:
        levels = [
            {"level": r, "price": sl - (r - 1.0) * rng} for r in _EXTEND_RATIOS
        ]
    return {
        "levels": levels,
        "direction": direction,
        "swing_high": sh,
        "swing_low": sl,
        "range": rng,
        "classification": "hypothetical",
        "note": _FIB_NOTE,
    }


def fib_analysis(df: pd.DataFrame, lookback: int = 120, window: int = 5) -> dict:
    """Dominant-swing Fibonacci analysis (classification: ``hypothetical``).

    Auto-detects the dominant swing: the most recent confirmed pivot high/low
    pair bracketing the latest close — the latest confirmed high at-or-above
    the close and the latest confirmed low at-or-below it; if no pair brackets
    the close, the latest confirmed high and low are used. Computes the
    directional retracement table and extensions for that swing, marks the
    retracement level nearest the current close, and reports the swing's
    timestamp/price.

    Returns ``{"swing": {...}|None, "retracements": {...}|None,
    "extensions": {...}|None, "nearest_retracement": {...}|None,
    "classification": "hypothetical", "as_of_utc": str, "note": str}``.
    Insufficient data (no confirmed pivots) degrades to a payload with all
    analysis fields ``None`` plus a ``note`` — never an exception, never a
    fabricated level. ``lookback < 1`` or ``window < 1`` raise ``ValueError``.
    """
    lookback = int(lookback)
    if lookback < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")
    if window < 1:
        raise ValueError(f"window must be >= 1, got {window}")
    df = _require(df, ("high", "low", "close"))
    n = len(df)
    as_of = df.index[-1].isoformat() if n and isinstance(df.index, pd.DatetimeIndex) else None
    if n == 0:
        return {
            "swing": None,
            "retracements": None,
            "extensions": None,
            "nearest_retracement": None,
            "classification": "hypothetical",
            "as_of_utc": None,
            "note": "empty frame: no swings detected",
        }

    swings = find_swings(df, window=window)
    cutoff = max(0, n - lookback)
    swings = [s for s in swings if s["idx"] >= cutoff]
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    if not highs or not lows:
        return {
            "swing": None,
            "retracements": None,
            "extensions": None,
            "nearest_retracement": None,
            "classification": "hypothetical",
            "as_of_utc": as_of,
            "note": "no confirmed pivot high/low pair inside lookback window",
        }

    last_close = float(df["close"].iloc[-1])
    # Latest confirmed high >= close and latest confirmed low <= close.
    hi = next((s for s in reversed(highs) if s["price"] >= last_close), None)
    lo = next((s for s in reversed(lows) if s["price"] <= last_close), None)
    if hi is None:
        hi = highs[-1]
    if lo is None:
        lo = lows[-1]
    if hi["price"] <= lo["price"]:  # degenerate bracket -> latest pair anyway
        hi, lo = highs[-1], lows[-1]
    if hi["price"] <= lo["price"]:
        return {
            "swing": None,
            "retracements": None,
            "extensions": None,
            "nearest_retracement": None,
            "classification": "hypothetical",
            "as_of_utc": as_of,
            "note": "no valid swing pair (high <= low) inside lookback window",
        }

    direction = "up" if hi["idx"] > lo["idx"] else "down"
    sh, sl = hi["price"], lo["price"]
    retr = fib_retracements(sh, sl, direction)
    ext = fib_extensions(sh, sl, direction)
    swing = {
        "kind": direction,
        "high_idx": int(hi["idx"]),
        "high_ts": hi["ts"].isoformat() if hasattr(hi["ts"], "isoformat") else str(hi["ts"]),
        "high_price": sh,
        "low_idx": int(lo["idx"]),
        "low_ts": lo["ts"].isoformat() if hasattr(lo["ts"], "isoformat") else str(lo["ts"]),
        "low_price": sl,
        "range": sh - sl,
    }

    # Nearest retracement level to the current close.
    nearest = None
    if not np.isnan(last_close):
        best = min(retr["levels"], key=lambda lv: abs(lv["price"] - last_close))
        nearest = {
            "level": best["level"],
            "price": best["price"],
            "distance": last_close - best["price"],
            "distance_pct": (last_close / best["price"] - 1.0) * 100.0
            if best["price"] != 0.0
            else None,
        }

    return {
        "swing": swing,
        "retracements": retr,
        "extensions": ext,
        "nearest_retracement": nearest,
        "classification": "hypothetical",
        "as_of_utc": as_of,
        "note": _FIB_NOTE,
    }