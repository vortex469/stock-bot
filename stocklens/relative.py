"""Relative performance vs one or more benchmarks — StockLens v0.3.

Two pure-pandas functions, both classified ``"measured"`` (computed directly
from price data; no interpretation rules, nothing fabricated):

* :func:`performance_table` — total return % per label per window over the
  common (inner-joined) timestamps of all supplied frames.
* :func:`relative_strength` — RS ratio of a symbol vs each benchmark over each
  window, the RS line vs its own SMA50, and per-window outperformance flags.

Conventions (frozen contract, ``docs/v03-contract.md`` section C):
- Frames use a UTC ``DatetimeIndex`` and lowercase OHLCV columns; entry points
  normalize defensively via :func:`indicators.normalize_columns`.
- "Window ``w``" means the last ``w`` aligned bars: the return is
  ``close[-1] / close[-w] - 1`` (base = first bar of the window). A label with
  fewer than ``w`` aligned bars yields ``None`` for that window — never an
  invented number.
- Alignment is the inner join (``Index.intersection``, sorted) of the frame
  indexes; misaligned timestamps simply drop out.
- No network access happens here: fetching benchmark frames is the caller's
  job — these functions accept DataFrames only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import normalize_columns, sma

__all__ = ["SECTOR_ETF_MAP", "performance_table", "relative_strength"]

#: GICS sector name -> sector ETF ticker (frozen v0.3 contract).
SECTOR_ETF_MAP: dict[str, str] = {
    "Technology": "XLK",
    "Financials": "XLF",
    "Energy": "XLE",
    "Health Care": "XLV",
    "Industrials": "XLI",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Utilities": "XLU",
    "Materials": "XLB",
    "Real Estate": "XLRE",
    "Communication Services": "XLC",
}


def _validated_windows(windows) -> list[int]:
    """Coerce *windows* to a list of ints, raising ValueError for n < 1."""
    out: list[int] = []
    for w in windows or ():
        try:
            wi = int(w)
        except (TypeError, ValueError):
            raise ValueError(f"window must be an integer >= 1, got {w!r}") from None
        if wi < 1:
            raise ValueError(f"window must be >= 1, got {wi}")
        out.append(wi)
    return out


def _close_series(df) -> pd.Series | None:
    """Numeric close series of *df*, or None when the frame is unusable
    (None / not a DataFrame / no close column). Empty frames DO have a close
    series (an empty one) so they still participate in index alignment."""
    if df is None or not isinstance(df, pd.DataFrame):
        return None
    d = normalize_columns(df)
    if "close" not in d.columns:
        return None
    return pd.to_numeric(d["close"], errors="coerce").astype(float)


def _rs_entry(windows: list[int]) -> dict:
    """Per-benchmark RS entry with every value None (degraded placeholder)."""
    entry: dict = {}
    for w in windows:
        entry[f"rs_{w}"] = None
    entry["vs_sma50"] = None
    for w in windows:
        entry[f"outperformed_{w}"] = None
    return entry


def _max_last_bar_iso(frames) -> str | None:
    """ISO timestamp of the latest last-bar across the given frames
    (None / empty frames skipped); None when no frame has bars."""
    latest = None
    for df in frames:
        if df is None or not isinstance(df, pd.DataFrame) or len(df) == 0:
            continue
        ts = pd.Timestamp(df.index[-1])
        if latest is None or ts > latest:
            latest = ts
    return None if latest is None else latest.isoformat()


# --------------------------------------------------------------------------- #
# performance_table
# --------------------------------------------------------------------------- #
def performance_table(frames: dict[str, pd.DataFrame], windows=(21, 63, 126)) -> dict:
    """Total return % per label per window over common (inner-joined) bars.

    ``frames`` maps label -> OHLCV DataFrame (e.g. ``{"SCHD": df, "SPY": spy}``).
    All frame indexes are inner-joined (sorted ``Index.intersection``); for each
    label and window ``w`` (trading bars) the return is
    ``close[-1] / close[-w] - 1`` expressed in percent over the last ``w``
    aligned bars. Labels with fewer than ``w`` aligned bars get ``None`` for
    that window (never a fabricated number); zero/NaN base prices also yield
    ``None``.

    Frames that are not DataFrames or lack a ``close`` column are excluded and
    listed in ``note``. An empty frame still participates in the inner join
    (its empty index makes the common index empty -> every window null).

    Returns ``{"windows": {"21": {label: float|None}, ...}, "labels": [...],
    "aligned_bars": int, "classification": "measured", "as_of_utc": str|None}``
    plus ``"note"`` when anything was excluded or nothing aligned.
    ``as_of_utc`` is the ISO timestamp of the last common bar.
    Raises ``ValueError`` for a window < 1.
    """
    ws = _validated_windows(windows)
    notes: list[str] = []

    usable: dict[str, pd.Series] = {}
    excluded: list[str] = []
    indexes: list[pd.Index] = []
    for label, df in dict(frames or {}).items():
        close = _close_series(df)
        if close is None:
            excluded.append(f"{label} (not a DataFrame or missing close column)")
            continue
        usable[label] = close
        indexes.append(close.index)

    if not usable:
        common: pd.Index | None = None
        if not dict(frames or {}):
            notes.append("no frames supplied")
    else:
        common = indexes[0]
        for idx in indexes[1:]:
            common = common.intersection(idx, sort=True)

    aligned: dict[str, pd.Series] = {}
    if common is not None:
        aligned = {label: s.reindex(common) for label, s in usable.items()}
        if len(common) == 0:
            notes.append("no common timestamps across frames; every window is null")

    out_windows: dict[str, dict] = {}
    for w in ws:
        row: dict[str, float | None] = {}
        for label in usable:
            s = aligned.get(label)
            val: float | None = None
            if s is not None and len(s) >= w:
                base = s.iloc[-w]
                last = s.iloc[-1]
                if np.isfinite(base) and np.isfinite(last) and base != 0.0:
                    val = float((last / base - 1.0) * 100.0)
            row[label] = val
        out_windows[str(w)] = row

    as_of = None if common is None or len(common) == 0 else pd.Timestamp(common[-1]).isoformat()
    if excluded:
        notes.append("labels excluded (unusable): " + ", ".join(excluded))

    result: dict = {
        "windows": out_windows,
        "labels": list(usable.keys()),
        "aligned_bars": 0 if common is None else int(len(common)),
        "classification": "measured",
        "as_of_utc": as_of,
    }
    if notes:
        result["note"] = "; ".join(notes)
    return result


# --------------------------------------------------------------------------- #
# relative_strength
# --------------------------------------------------------------------------- #
def relative_strength(
    symbol_frame: pd.DataFrame,
    benchmark_frames: dict[str, pd.DataFrame],
    windows=(21, 63, 126),
) -> dict:
    """RS ratio of a symbol vs each benchmark, per window.

    For every benchmark the symbol frame is inner-joined on timestamps. The
    RS ratio line is the symbol cumulative return index divided by the
    benchmark cumulative return index, base 1.0 at the first aligned bar. For
    each window ``w`` (the last ``w`` aligned bars):

    - ``rs_{w}`` — final RS ratio = ``(sym[-1]/sym[-w]) / (bench[-1]/bench[-w])``;
      ``None`` when fewer than ``w`` aligned bars or a base price is zero/NaN.
    - ``outperformed_{w}``` — ``True`` iff ``rs_{w} > 1.0`` (strict; a tie is
      not outperformance), ``None`` when ``rs_{w}`` is None.
    - ``vs_sma50`` — ``"above"`` / ``"below"``: last value of the full aligned
      RS line vs its own SMA50 (ties count as "above"); ``None`` when the RS
      line has fewer than 50 values or its base is unusable.

    ``overall`` is the arithmetic mean of every computable per-window RS ratio
    across all benchmarks (``None`` when no benchmark data is usable).

    Degradation: an unusable symbol frame yields ``benchmarks: {}`` plus a
    ``note``; benchmarks without a usable close column stay in ``benchmarks``
    with all-``None`` values plus a ``note``. ``as_of_utc`` is the ISO
    timestamp of the latest last-bar across symbol and benchmark frames.
    Raises ``ValueError`` for a window < 1. Classification: ``"measured"``.
    """
    ws = _validated_windows(windows)
    notes: list[str] = []
    benchmarks: dict[str, dict] = {}
    all_rs: list[float] = []

    sym_close = _close_series(symbol_frame)
    bframes = dict(benchmark_frames or {})

    if sym_close is None:
        notes.append("symbol frame has no usable close column; no RS ratios computed")
    elif not bframes:
        notes.append("no benchmark frames supplied")
    else:
        for label, bdf in bframes.items():
            bench_close = _close_series(bdf)
            if bench_close is None:
                benchmarks[label] = _rs_entry(ws)
                notes.append(f"benchmark {label!r} unusable (missing close column)")
                continue
            common = sym_close.index.intersection(bench_close.index, sort=True)
            entry = _rs_entry(ws)
            if len(common) == 0:
                notes.append(f"benchmark {label!r}: no aligned bars; RS values null")
                benchmarks[label] = entry
                continue
            sym_al = sym_close.reindex(common)
            ben_al = bench_close.reindex(common)
            n = len(common)

            # Full RS line, base 1.0 at the first aligned bar (for vs_sma50).
            s0, b0 = sym_al.iloc[0], ben_al.iloc[0]
            rs_line = None
            if np.isfinite(s0) and s0 != 0.0 and np.isfinite(b0) and b0 != 0.0:
                rs_line = (sym_al / s0) / (ben_al / b0)

            for w in ws:
                if n < w:
                    continue  # rs_w stays None: fewer than w aligned bars
                base_s, last_s = sym_al.iloc[-w], sym_al.iloc[-1]
                base_b, last_b = ben_al.iloc[-w], ben_al.iloc[-1]
                if (
                    np.isfinite(base_s) and base_s != 0.0 and np.isfinite(last_s)
                    and np.isfinite(base_b) and base_b != 0.0 and np.isfinite(last_b)
                ):
                    rs = float((last_s / base_s) / (last_b / base_b))
                    entry[f"rs_{w}"] = rs
                    entry[f"outperformed_{w}"] = bool(rs > 1.0)
                    all_rs.append(rs)

            if rs_line is not None:
                last_rs = rs_line.iloc[-1]
                s50 = sma(rs_line, 50).iloc[-1]
                if np.isfinite(last_rs) and np.isfinite(s50):
                    entry["vs_sma50"] = "above" if last_rs >= s50 else "below"

            benchmarks[label] = entry

    result: dict = {
        "benchmarks": benchmarks,
        "overall": float(np.mean(all_rs)) if all_rs else None,
        "classification": "measured",
        "as_of_utc": _max_last_bar_iso([symbol_frame, *bframes.values()]),
    }
    if notes:
        result["note"] = "; ".join(notes)
    return result