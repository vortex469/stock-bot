"""Volume analytics: price-volume profile, relative-volume statistics and
volume confirmation of recent moves.

Pure pandas/numpy math over OHLCV DataFrames (lowercase ``open/high/low/
close/volume`` columns, UTC DatetimeIndex; title-case accepted via
``indicators.normalize_columns``). Fully deterministic: identical inputs
produce identical outputs, including every tie-break documented below.

Payload conventions (contract v0.3):
- ``volume_profile`` and ``relative_volume_analysis`` are ``"measured"``;
  ``volume_confirmation`` is ``"interpreted"`` (its rule is stated in the
  docstring and echoed in the payload ``note``).
- Every payload carries ``as_of_utc``: ISO timestamp of the last bar
  (``None`` only for an empty frame).
- Insufficient data degrades to documented None/empty results plus a ``note``
  key — never fabricated numbers, never an exception on valid-but-short
  input. Invalid arguments (``bins < 1``, ``value_area_pct`` outside
  ``(0, 1]``, unknown ``direction``, periods ``< 1``, missing columns) raise
  ``ValueError``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import normalize_columns, relative_volume

__all__ = ["volume_profile", "relative_volume_analysis", "volume_confirmation"]

_PROFILE_COLS = ("high", "low", "close", "volume")


def _prepare(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    """Normalize column names and require *cols* to be present."""
    df = normalize_columns(df)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"missing required column(s): {missing}")
    return df


def _as_of(df: pd.DataFrame) -> str | None:
    """ISO timestamp of the last bar; ``None`` for an empty frame."""
    if len(df) == 0:
        return None
    ts = df.index[-1]
    try:
        return pd.Timestamp(ts).isoformat()
    except (ValueError, TypeError):
        return str(ts)


# --------------------------------------------------------------------------- #
# Volume profile
# --------------------------------------------------------------------------- #
def volume_profile(df: pd.DataFrame, bins: int = 50, value_area_pct: float = 0.70) -> dict:
    """Equal-width price-volume profile with POC and value area.

    Method
    ------
    - ``bins`` equal-width price bins span ``min(low)`` .. ``max(high)`` of
      the frame. Each bar contributes its FULL volume to the single bin
      containing its typical price ``(high + low + close) / 3`` — no
      interpolation (documented, deterministic choice).
    - POC (point of control) = mid-price of the max-volume bin.
      Tie-break: among equal-volume bins, the one whose mid-price is closest
      to the median typical price; still tied -> lowest bin index.
    - Value area: start from the POC bin and repeatedly add the adjacent bin
      (high side or low side) with the GREATER volume, until covered volume
      >= ``value_area_pct`` x total volume. Ties (equal adjacent volume):
      prefer the side whose bin is closer in price to the POC; still tied
      (symmetric) -> high side. ``vah``/``val`` are the outer edges of the
      covered range. When one side is exhausted, the remaining side is added
      unconditionally.
    - Bars with NaN in high/low/close/volume are excluded (counted in the
      note). ``share`` per bin is volume / total (0.0 when total volume is 0).
    - Degenerate flat range (``min(low) == max(high)``): a single bin is
      returned; the value area collapses onto it.

    Returns a dict with ``poc_price``, ``poc_volume``, ``vah``, ``val``,
    ``bins`` (list of ``{price_low, price_high, volume, share}``, low->high),
    ``total_volume``, ``classification="measured"``, ``as_of_utc``, ``note``.
    Empty/all-NaN input -> the same keys with ``None``/``0.0``/``[]`` and an
    explanatory ``note``. ``bins < 1`` or ``value_area_pct`` outside
    ``(0, 1]`` -> ``ValueError``.
    """
    bins = int(bins)
    if bins < 1:
        raise ValueError(f"bins must be >= 1, got {bins}")
    value_area_pct = float(value_area_pct)
    if not (0.0 < value_area_pct <= 1.0):
        raise ValueError(f"value_area_pct must be in (0, 1], got {value_area_pct}")

    df = _prepare(df, _PROFILE_COLS)
    work = df[["high", "low", "close", "volume"]].astype(float)
    bad = work.isna().any(axis=1)
    n_dropped = int(bad.sum())
    work = work.loc[~bad]

    if work.empty:
        return {
            "poc_price": None,
            "poc_volume": None,
            "vah": None,
            "val": None,
            "bins": [],
            "total_volume": 0.0,
            "classification": "measured",
            "as_of_utc": _as_of(df),
            "note": "No usable bars (empty frame or all rows contain NaN) — "
            "profile is undefined; nothing fabricated.",
        }

    low = work["low"].to_numpy(dtype=float)
    high = work["high"].to_numpy(dtype=float)
    close = work["close"].to_numpy(dtype=float)
    vol = work["volume"].to_numpy(dtype=float)
    tp = (high + low + close) / 3.0
    lo = float(low.min())
    hi = float(high.max())
    total = float(vol.sum())

    if hi <= lo:
        # Degenerate flat range: one bin covering the single price.
        share = 1.0 if total > 0 else 0.0
        return {
            "poc_price": float((lo + hi) / 2.0),
            "poc_volume": total,
            "vah": float(hi),
            "val": float(lo),
            "bins": [
                {"price_low": float(lo), "price_high": float(hi),
                 "volume": total, "share": share}
            ],
            "total_volume": total,
            "classification": "measured",
            "as_of_utc": _as_of(df),
            "note": "Flat price range (min(low) == max(high)): a single bin is "
            "returned and the value area collapses onto it."
            + (f" {n_dropped} bar(s) with NaN excluded." if n_dropped else ""),
        }

    edges = np.linspace(lo, hi, bins + 1)
    width = (hi - lo) / bins
    idx = np.floor((tp - lo) / width).astype(int)
    idx = np.clip(idx, 0, bins - 1)  # typical price == max(high) lands in last bin
    bin_vol = np.bincount(idx, weights=vol, minlength=bins).astype(float)
    mids = (edges[:-1] + edges[1:]) / 2.0

    # POC with documented tie-break.
    max_v = float(bin_vol.max())
    cand = np.flatnonzero(bin_vol == max_v)
    if len(cand) == 1:
        poc = int(cand[0])
    else:
        med_tp = float(np.median(tp))
        poc = int(min(cand, key=lambda i: (abs(mids[i] - med_tp), int(i))))

    # Value area: expand from the POC bin toward the greater-volume neighbour.
    target = value_area_pct * total
    lo_i = hi_i = poc
    covered = float(bin_vol[poc])
    while covered < target and (lo_i > 0 or hi_i < bins - 1):
        up = float(bin_vol[hi_i + 1]) if hi_i < bins - 1 else -1.0
        down = float(bin_vol[lo_i - 1]) if lo_i > 0 else -1.0
        if up > down:
            hi_i += 1
            covered += float(bin_vol[hi_i])
        elif down > up:
            lo_i -= 1
            covered += float(bin_vol[lo_i])
        else:
            # Equal adjacent volume (both sides exist): prefer the side whose
            # bin is closer in price to the POC; still tied -> high side.
            d_up = abs(mids[hi_i + 1] - mids[poc])
            d_down = abs(mids[lo_i - 1] - mids[poc])
            if d_up <= d_down:
                hi_i += 1
                covered += float(bin_vol[hi_i])
            else:
                lo_i -= 1
                covered += float(bin_vol[lo_i])

    shares = bin_vol / total if total > 0 else np.zeros(bins)
    note = (
        f"Equal-width bins between min(low)={lo} and max(high)={hi}; each bar's "
        f"full volume goes to the bin containing its typical price (h+l+c)/3 "
        f"(no interpolation). Value area expands from the POC toward the "
        f"greater-volume neighbour (ties: closer to POC, then high side) until "
        f">= {value_area_pct:.4g} of total volume is covered. Limitations: "
        f"coarse bins attribute each bar to a single price."
    )
    if n_dropped:
        note += f" {n_dropped} bar(s) with NaN high/low/close/volume excluded."
    if total == 0:
        note += " Total volume is zero: shares are 0.0 and the value area collapses to the POC bin."

    return {
        "poc_price": float(mids[poc]),
        "poc_volume": float(bin_vol[poc]),
        "vah": float(edges[hi_i + 1]),
        "val": float(edges[lo_i]),
        "bins": [
            {
                "price_low": float(edges[i]),
                "price_high": float(edges[i + 1]),
                "volume": float(bin_vol[i]),
                "share": float(shares[i]),
            }
            for i in range(bins)
        ],
        "total_volume": total,
        "classification": "measured",
        "as_of_utc": _as_of(df),
        "note": note,
    }


# --------------------------------------------------------------------------- #
# Relative volume analysis
# --------------------------------------------------------------------------- #
def relative_volume_analysis(df: pd.DataFrame, n: int = 20, surge: float = 2.0,
                             dry: float = 0.5) -> dict:
    """RVOL statistics wrapping :func:`indicators.relative_volume`.

    RVOL(t) = ``volume[t] / SMA(volume, n)[t]`` (first ``n-1`` bars NaN; zero
    average volume -> NaN). Reported values:
    - ``current``: the LAST non-NaN RVOL in the frame (``None`` if none).
    - ``average_20``: mean of the non-NaN RVOL values over the last ``n``
      bars (the lookback window; the key name is frozen at the default
      ``n=20``). ``None`` when no RVOL exists in the window.
    - ``max_lookback``: maximum RVOL over the same lookback window
      (``None`` when empty).
    - ``surges``: count of bars in the frame with RVOL >= ``surge``
      (inclusive). ``dry_ups``: count with ``0 < RVOL <= dry`` (inclusive;
      a zero-RVOL bar — e.g. zero volume against a nonzero average — is NOT
      a dry-up).

    Insufficient data (empty frame, fewer than ``n+1`` bars, or zero average
    volume) yields ``None`` values plus a ``note`` — never fabricated numbers.
    ``n < 1`` or missing ``volume`` column -> ``ValueError``.
    """
    n = int(n)
    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    df = _prepare(df, ("volume",))

    rvol = relative_volume(df["volume"].astype(float), n)
    valid = rvol.dropna()
    current = float(valid.iloc[-1]) if len(valid) else None

    window = rvol.iloc[-n:]
    wvalid = window.dropna()
    average = float(wvalid.mean()) if len(wvalid) else None
    max_lb = float(wvalid.max()) if len(wvalid) else None

    surges = int((rvol >= surge).sum())
    dry_ups = int(((rvol > 0) & (rvol <= dry)).sum())

    out = {
        "current": current,
        "average_20": average,
        "max_lookback": max_lb,
        "surges": surges,
        "dry_ups": dry_ups,
        "surge_threshold": float(surge),
        "dry_threshold": float(dry),
        "classification": "measured",
        "as_of_utc": _as_of(df),
    }
    if current is None:
        out["note"] = (
            "No RVOL values: frame is empty, shorter than n+1 bars, or average "
            f"volume is zero — RVOL (volume / SMA(volume, {n})) is undefined."
        )
    return out


# --------------------------------------------------------------------------- #
# Volume confirmation
# --------------------------------------------------------------------------- #
def volume_confirmation(df: pd.DataFrame, direction: str, rvol_n: int = 20,
                        rvol_min: float = 1.2, move_bars: int = 5) -> dict:
    """Did recent volume confirm the direction of the move?

    Method (deterministic rule, echoed in the payload ``note``):
    - Net move over the last ``move_bars`` bars:
      ``move_pct = (close[-1] / close[-1-move_bars] - 1) * 100``.
    - ``mean_rvol``: mean of the non-NaN RVOL values (``rvol_n`` window) over
      the last ``move_bars`` bars.
    - ``confirmed`` = sign(move) matches ``direction`` ("up" needs move > 0,
      "down" needs move < 0) AND ``mean_rvol >= rvol_min``. A flat move
      (0.0%) confirms neither direction.

    Degradation (``confirmed: False`` + ``note``, never an exception on
    valid-but-short input): empty frame; fewer than ``move_bars + 1`` bars
    (move undefined); NaN/zero reference or latest close; no RVOL values in
    the window (insufficient history or zero volume). ``direction`` is
    case-insensitive ("up"/"down"); anything else, ``rvol_n < 1`` or
    ``move_bars < 1`` -> ``ValueError``.

    Returns ``{direction, move_pct, mean_rvol, rvol_min, confirmed, note,
    classification="interpreted", as_of_utc}``.
    """
    d = str(direction).strip().lower()
    if d not in ("up", "down"):
        raise ValueError(f"direction must be 'up' or 'down', got {direction!r}")
    rvol_n = int(rvol_n)
    if rvol_n < 1:
        raise ValueError(f"rvol_n must be >= 1, got {rvol_n}")
    move_bars = int(move_bars)
    if move_bars < 1:
        raise ValueError(f"move_bars must be >= 1, got {move_bars}")

    df = _prepare(df, ("close", "volume"))
    close = df["close"].astype(float)
    vol = df["volume"].astype(float)

    out: dict = {
        "direction": d,
        "move_pct": None,
        "mean_rvol": None,
        "rvol_min": float(rvol_min),
        "confirmed": False,
        "note": "",
        "classification": "interpreted",
        "as_of_utc": _as_of(df),
    }

    if len(df) == 0:
        out["note"] = "Empty frame — no move to confirm."
        return out

    # Mean RVOL over the last `move_bars` bars (computable even when the move
    # itself is not, so the payload still reports whatever is known).
    rvol = relative_volume(vol, rvol_n)
    window = rvol.tail(move_bars).dropna()
    mean_rvol = float(window.mean()) if len(window) else None
    out["mean_rvol"] = mean_rvol

    if len(df) < move_bars + 1:
        out["note"] = (
            f"Only {len(df)} bar(s); need move_bars+1={move_bars + 1} to measure "
            f"the net move — confirmed stays False."
        )
        return out

    base = float(close.iloc[-1 - move_bars])
    last = float(close.iloc[-1])
    if np.isnan(base) or np.isnan(last) or base == 0.0:
        out["note"] = (
            "Reference or latest close is NaN/zero — net move is undefined; "
            "confirmed stays False."
        )
        return out

    move_pct = (last / base - 1.0) * 100.0
    out["move_pct"] = move_pct

    if mean_rvol is None:
        out["note"] = (
            "No RVOL values in the move window (insufficient history or zero "
            "volume) — cannot confirm; confirmed stays False."
        )
        return out

    if move_pct == 0.0:
        out["note"] = "Flat move (0.0%) — confirms neither direction."
        return out

    move_up = move_pct > 0.0
    matches = move_up if d == "up" else not move_up
    confirmed = bool(matches and mean_rvol >= rvol_min)
    out["confirmed"] = confirmed
    out["note"] = (
        f"Rule: confirmed = sign(move) matches direction AND mean RVOL over the "
        f"last {move_bars} bar(s) >= {rvol_min}. Move {move_pct:+.4f}% "
        f"({'up' if move_up else 'down'}), mean RVOL {mean_rvol:.4f} -> "
        f"{'confirmed' if confirmed else 'NOT confirmed'}."
    )
    return out