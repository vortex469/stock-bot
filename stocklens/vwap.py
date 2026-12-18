"""Anchored / session VWAP analysis — pure pandas math, fully deterministic.

Conventions (v0.3 contract, section B):
- ``vwap_anchored`` restarts the cumulative VWAP at a timestamp: the first
  bar with ``index >= anchor_ts`` begins a single session; bars before the
  anchor are NaN. Typical price is ``(high + low + close) / 3`` and the value
  is ``cumsum(tp * volume) / cumsum(volume)`` — the same math convention as
  :func:`stocklens.indicators.vwap` (which is reused, never modified).
- ``vwap_analysis`` combines the session VWAP (``indicators.vwap(anchor="D")``)
  with anchored VWAPs. Default anchors are the series start plus the lowest
  pivot low in the last ``lookback`` bars (pivot window 5, pivot-confirmed —
  pivots inside the last ``window`` bars are never used, so there is no
  look-ahead).
- Zero cumulative volume yields NaN (never a fabricated number). Empty or
  too-short frames degrade to documented empty/None results with a ``note``.
- Classification: ``"measured"`` — every value is computed directly from
  price/volume data.
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from . import indicators as ind
from .fibonacci import find_swings
from .indicators import normalize_columns

__all__ = ["vwap_anchored", "vwap_analysis"]

_REQUIRED = ("high", "low", "close", "volume")
_COUNT_WINDOW = 20  # bars above/below VWAP counted over the last 20 bars


def _require(df: pd.DataFrame) -> pd.DataFrame:
    df = normalize_columns(df)
    missing = [c for c in _REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    return df


def _to_timestamp(value, what: str = "anchor_ts") -> pd.Timestamp:
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"invalid {what}: {value!r}") from exc
    if pd.isna(ts):
        raise ValueError(f"{what} must not be NaT")
    return ts


def _distance_pct(close: float | None, vwap: float | None) -> float | None:
    """(close / vwap - 1) * 100, or None when either side is undefined."""
    if close is None or vwap is None or vwap == 0.0:
        return None
    return (close / vwap - 1.0) * 100.0


def vwap_anchored(df: pd.DataFrame, anchor_ts) -> pd.Series:
    """Single-session VWAP anchored at ``anchor_ts`` (no look-ahead needed).

    From the first bar with ``index >= anchor_ts`` to the end of the frame:
    ``tp = (high + low + close) / 3`` and
    ``vwap = cumsum(tp * volume) / cumsum(volume)`` — the same math convention
    as :func:`stocklens.indicators.vwap` with a single cumulative session.

    Returns a float Series aligned to the input index (name ``vwap_anchored``).
    Bars strictly before the anchor are NaN. An anchor beyond the last bar
    yields an all-NaN series; an anchor before the first bar behaves like the
    series start. Zero cumulative volume yields NaN. An empty frame yields an
    empty float Series. A non-DatetimeIndex or an unparseable anchor raises
    ``ValueError``.
    """
    df = _require(df)
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("vwap_anchored requires a DatetimeIndex")
    anchor = _to_timestamp(anchor_ts)
    out = pd.Series(np.nan, index=df.index, dtype=float, name="vwap_anchored")
    if len(df) == 0:
        return out
    try:
        mask = df.index >= anchor
    except TypeError as exc:  # tz-naive anchor vs tz-aware index
        raise ValueError(
            f"anchor_ts {anchor_ts!r} is not comparable with the frame's "
            f"{'tz-aware' if df.index.tz is not None else 'naive'} DatetimeIndex"
        ) from exc
    if not mask.any():
        return out  # anchor beyond series end -> all NaN, never fabricated
    sub = df.loc[mask]
    tp = (
        sub["high"].astype(float)
        + sub["low"].astype(float)
        + sub["close"].astype(float)
    ) / 3.0
    vol = sub["volume"].astype(float)
    cum_pv = (tp * vol).cumsum()
    cum_v = vol.cumsum()
    out.loc[mask] = cum_pv / cum_v.where(cum_v != 0.0)
    return out


def vwap_analysis(df: pd.DataFrame, anchors=None, lookback: int = 120) -> dict:
    """Session + anchored VWAP snapshot (classification: ``measured``).

    - ``session``: daily-session VWAP via :func:`indicators.vwap` with
      ``anchor="D"`` — last value, the latest close, its distance from VWAP in
      percent, and the number of the last ``min(20, n)`` bars closing above /
      below their session VWAP (equal closes count as neither).
    - ``anchored``: one entry per anchor ``{"anchor_ts", "vwap", "distance_pct"}``
      where ``vwap`` is the anchored-VWAP value at the latest bar (None when
      undefined, e.g. zero volume or an anchor beyond the series end).
      Default anchors (``anchors=None``) are the series start plus the lowest
      pivot low within the last ``lookback`` bars (pivot window 5,
      pivot-confirmed; ties on price resolve to the most recent pivot).
      Pass ``anchors`` as a timestamp, string or list of timestamps to override.
    - ``as_of_utc``: ISO timestamp of the data's last bar (None when empty).

    Invalid arguments (``lookback < 1``, missing columns, non-DatetimeIndex,
    unparseable anchors) raise ``ValueError``. Empty frames degrade to a
    documented payload with ``session.vwap is None`` and an empty ``anchored``
    list plus a ``note`` — never an exception, never a fabricated number.
    """
    df = _require(df)
    lookback = int(lookback)
    if lookback < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("vwap_analysis requires a DatetimeIndex")

    n = len(df)
    as_of = df.index[-1].isoformat() if n else None
    note = (
        "session VWAP = indicators.vwap(anchor='D'); anchored VWAPs restart at "
        "each anchor timestamp (first bar with index >= anchor); "
        "distance_pct = (close / vwap - 1) * 100"
    )

    if n == 0:
        return {
            "session": {
                "vwap": None,
                "close": None,
                "distance_pct": None,
                "bars_above": 0,
                "bars_below": 0,
                "window": 0,
            },
            "anchored": [],
            "classification": "measured",
            "as_of_utc": None,
            "note": "empty frame: no VWAP computed",
        }

    close_raw = df["close"].iloc[-1]
    close_last = float(close_raw) if pd.notna(close_raw) else None

    # ---- session VWAP (indicators.vwap, calendar-day sessions) ----
    sv = ind.vwap(df, anchor="D")
    vwap_raw = sv.iloc[-1]
    vwap_last = float(vwap_raw) if pd.notna(vwap_raw) else None
    tail = min(_COUNT_WINDOW, n)
    c_t = df["close"].astype(float).iloc[-tail:]
    v_t = sv.iloc[-tail:]
    defined = c_t.notna() & v_t.notna()
    session = {
        "vwap": vwap_last,
        "close": close_last,
        "distance_pct": _distance_pct(close_last, vwap_last),
        "bars_above": int(((c_t > v_t) & defined).sum()),
        "bars_below": int(((c_t < v_t) & defined).sum()),
        "window": tail,
    }

    # ---- anchor list ----
    if anchors is None:
        anchor_list = [df.index[0]]
        cutoff = max(0, n - lookback)
        lows = [
            s
            for s in find_swings(df, window=5)
            if s["kind"] == "low" and s["idx"] >= cutoff
        ]
        if lows:
            # lowest price; ties -> most recent pivot (deterministic)
            best = min(lows, key=lambda s: (s["price"], -s["idx"]))
            anchor_list.append(best["ts"])
    elif isinstance(anchors, (str, datetime, np.datetime64, pd.Timestamp)):
        anchor_list = [anchors]
    else:
        anchor_list = list(anchors)

    anchored: list[dict] = []
    seen: set = set()
    for raw in anchor_list:
        ts = _to_timestamp(raw, what="anchors entry")
        if ts in seen:
            continue
        seen.add(ts)
        s = vwap_anchored(df, ts)
        vraw = s.iloc[-1]
        v = float(vraw) if pd.notna(vraw) else None
        anchored.append(
            {
                "anchor_ts": ts.isoformat(),
                "vwap": v,
                "distance_pct": _distance_pct(close_last, v),
            }
        )

    return {
        "session": session,
        "anchored": anchored,
        "classification": "measured",
        "as_of_utc": as_of,
        "note": note,
    }