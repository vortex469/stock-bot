"""Market regime detection + divergence scanning — StockLens v0.3.

Two pure-pandas functions, both classified ``"interpreted"``: the outputs are
rule-based readings of price data, and every rule that fired is echoed in
``rules_fired`` (regime) or in the event lists (divergences), so a consumer can
always see *why* a label was produced.

Conventions (frozen contract, ``docs/v03-contract.md`` section C):
- Frames use a UTC ``DatetimeIndex`` and lowercase OHLCV columns; entry points
  normalize defensively via :func:`indicators.normalize_columns`.
- Deterministic and network-free: benchmark data is fetched by the caller;
  these functions accept DataFrames only.
- No look-ahead: every statistic uses data up to and including the last bar.
- Percentile definition (the contract says "percentile within ``lookback``"
  without fixing a tie rule; this module uses the documented midrank form):
  ``pctile = 100 * (#{values < cur} + 0.5 * #{values == cur}) / #{values}``
  over the last ``min(lookback, n)`` non-NaN values of the series (cur = the
  final bar's value). Consequences, both intentional:
  * a perfectly flat series scores 50.0 (ties split), never 100 — flat prices
    must not read as ``high_vol``;
  * a strict maximum of n values scores ``100 * (n - 0.5) / n`` (>= 90 for
    n >= 5), so genuinely extreme readings still fire the rule.

Regime rules (fixed order, first match wins — ``detect_regime``):
1. ``high_vol``  if atr_pct percentile >= 90 OR realized-vol percentile >= 90
2. ``bullish``   if close > SMA200 AND SMA50 > SMA200 AND 21-bar return > +2%
3. ``bearish``   if close < SMA200 AND SMA50 < SMA200 AND 21-bar return < -2%
4. otherwise     ``sideways``
``symbol_frame`` only adds a per-symbol trend read (``symbol_trend``); it never
changes the market regime. Fewer than 60 benchmark bars -> regime ``"unknown"``
plus a ``note``; values that cannot be computed are ``None``, never invented.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .analysis import detect_divergence
from .indicators import atr, macd, normalize_columns, rsi, sma

__all__ = ["detect_regime", "divergence_scan"]

#: Minimum benchmark bars before a regime label is issued (contract: < 60 -> unknown).
MIN_BARS = 60
#: Percentile cutoff for the high_vol rule (contract: >= 90).
HIGH_VOL_PCTILE = 90.0
#: 21-bar return threshold in percent for bullish/bearish (contract: +/- 2%).
RET_THRESHOLD_PCT = 2.0
_ANNUALIZATION = math.sqrt(252.0)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _close_of(df) -> pd.Series | None:
    """Numeric close series of *df*, or None when *df* is unusable.

    Empty frames DO yield an (empty) close series so length checks still work.
    """
    if df is None or not isinstance(df, pd.DataFrame):
        return None
    d = normalize_columns(df)
    if "close" not in d.columns:
        return None
    return pd.to_numeric(d["close"], errors="coerce").astype(float)


def _last_bar_iso(df) -> str | None:
    """ISO timestamp of the final bar of *df*; None for unusable/empty frames."""
    if df is None or not isinstance(df, pd.DataFrame) or len(df) == 0:
        return None
    return pd.Timestamp(df.index[-1]).isoformat()


def _pctile_in_window(series: pd.Series, lookback: int) -> float | None:
    """Midrank percentile of the final bar's value within the series window.

    Uses the last ``min(lookback, n)`` non-NaN values; returns None when the
    final value itself is NaN/missing (no current reading -> no percentile).
    See the module docstring for the tie rule (midrank: ties count half).
    """
    arr = np.asarray(series, dtype=float)
    if len(arr) == 0 or not np.isfinite(arr[-1]):
        return None
    vals = arr[np.isfinite(arr)]
    window = vals[-min(int(lookback), len(vals)) :]
    cur = float(vals[-1])
    below = int(np.sum(window < cur))
    equal = int(np.sum(window == cur))
    return float(100.0 * (below + 0.5 * equal) / len(window))


def _fmt(v: float, spec: str = ".2f") -> str:
    """Format *v* for rules_fired strings; non-finite -> 'n/a'."""
    return "n/a" if v is None or not np.isfinite(v) else format(v, spec)


def _cmp_gt(a: float | None, b: float | None) -> bool:
    """a > b with NaN/None -> False (unavailable inputs never fire a rule)."""
    return a is not None and b is not None and np.isfinite(a) and np.isfinite(b) and a > b


def _cmp_lt(a: float | None, b: float | None) -> bool:
    """a < b with NaN/None -> False."""
    return a is not None and b is not None and np.isfinite(a) and np.isfinite(b) and a < b


def _symbol_trend(symbol_frame) -> dict | None:
    """Per-symbol trend read; None when no usable symbol frame is supplied.

    Documented deterministic ladder (never affects the market regime):
    - >= 200 bars: up if close > SMA50 > SMA200, down if close < SMA50 < SMA200,
      else flat;
    - >= 50 bars:  close vs SMA50;
    - >= 20 bars:  close vs SMA20;
    - < 20 bars:   {"trend": "flat"} plus a note (documented default, not a
      fabricated measurement).
    """
    if symbol_frame is None or not isinstance(symbol_frame, pd.DataFrame):
        return None
    d = normalize_columns(symbol_frame)
    if "close" not in d.columns:
        return None
    close = pd.to_numeric(d["close"], errors="coerce").astype(float)
    n = len(close)
    last = close.iloc[-1] if n else float("nan")

    if n >= 200:
        s50 = sma(close, 50).iloc[-1]
        s200 = sma(close, 200).iloc[-1]
        if np.isfinite(last) and np.isfinite(s50) and np.isfinite(s200):
            if last > s50 and s50 > s200:
                return {"trend": "up"}
            if last < s50 and s50 < s200:
                return {"trend": "down"}
            return {"trend": "flat"}
        # NaN SMAs (degenerate closes) -> fall through to shorter tiers.
    if n >= 50:
        s50 = sma(close, 50).iloc[-1]
        if np.isfinite(last) and np.isfinite(s50):
            return {"trend": "up" if last > s50 else ("down" if last < s50 else "flat")}
    if n >= 20:
        s20 = sma(close, 20).iloc[-1]
        if np.isfinite(last) and np.isfinite(s20):
            return {"trend": "up" if last > s20 else ("down" if last < s20 else "flat")}
        return {"trend": "flat", "note": f"insufficient usable bars ({n}); defaulted to flat"}
    return {"trend": "flat", "note": f"insufficient bars ({n} < 20); defaulted to flat"}


# --------------------------------------------------------------------------- #
# detect_regime
# --------------------------------------------------------------------------- #
def detect_regime(benchmark_frame, symbol_frame=None, lookback: int = 252) -> dict:
    """Market regime from benchmark data (deterministic rules, first match wins).

    Computed on *benchmark_frame* (default SPY in the engine):

    - ``atr_pct = atr(14) / close``; its midrank percentile within ``lookback``
      (see module docstring);
    - ``realized_vol_20`` = rolling 20-bar stdev of daily log returns x sqrt(252)
      (pandas ``rolling(20).std()``, ddof=1); its percentile within ``lookback``;
    - close vs SMA200, SMA50 vs SMA200, and the 21-bar return
      ``close[-1]/close[-21] - 1`` in percent (base = first bar of the last 21).

    Rules (fixed order):
    1. ``high_vol``  if atr_pct percentile >= 90 OR realized_vol percentile >= 90
    2. ``bullish``   if close > SMA200 AND SMA50 > SMA200 AND ret_21 > +2%
    3. ``bearish``   if close < SMA200 AND SMA50 < SMA200 AND ret_21 < -2%
    4. otherwise     ``sideways``

    Comparisons against NaN/None are False, so a benchmark with 60-199 bars
    (SMA200 unavailable) can only be ``high_vol`` or ``sideways``; missing
    high/low columns degrade ``atr_pct``/``atr_pct_pctile`` to None (the
    realized-vol branch still works). ``symbol_frame`` adds ``symbol_trend``
    (documented ladder in :func:`_symbol_trend`) but never changes the regime.

    Returns ``{"regime": str, "rules_fired": [str], "inputs": {...},
    "symbol_trend": dict|None, "classification": "interpreted",
    "as_of_utc": str|None}`` plus ``"note"`` when degraded. ``inputs`` carries
    ``close, sma50, sma200, atr_pct, atr_pct_pctile, realized_vol_20,
    realized_vol_pctile, ret_21_pct, bars, lookback`` — None wherever a value
    cannot be computed. Fewer than 60 bars (or an unusable benchmark frame) ->
    regime ``"unknown"`` + note; ``as_of_utc`` falls back to the symbol frame's
    last bar when the benchmark has none. Raises ``ValueError`` for lookback < 1.
    """
    lb = int(lookback)
    if lb < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")

    notes: list[str] = []
    close = _close_of(benchmark_frame)
    n = 0 if close is None else len(close)

    inputs: dict = {
        "close": None,
        "sma50": None,
        "sma200": None,
        "atr_pct": None,
        "atr_pct_pctile": None,
        "realized_vol_20": None,
        "realized_vol_pctile": None,
        "ret_21_pct": None,
        "bars": n,
        "lookback": lb,
    }

    regime: str | None = None
    rules_fired: list[str] = []

    if close is None:
        regime = "unknown"
        rules_fired = ["benchmark frame unusable (no close column)"]
        notes.append("benchmark frame has no usable close column; regime unknown")
    else:
        # --- inputs computable from close alone -----------------------------
        if n >= 1 and np.isfinite(close.iloc[-1]):
            inputs["close"] = float(close.iloc[-1])
        if n >= 50:
            s50 = sma(close, 50).iloc[-1]
            inputs["sma50"] = float(s50) if np.isfinite(s50) else None
        if n >= 200:
            s200 = sma(close, 200).iloc[-1]
            inputs["sma200"] = float(s200) if np.isfinite(s200) else None
        if n >= 21:
            base, last = close.iloc[-21], close.iloc[-1]
            if np.isfinite(base) and base != 0.0 and np.isfinite(last):
                inputs["ret_21_pct"] = float((last / base - 1.0) * 100.0)

        # --- ATR percentile (needs high/low) --------------------------------
        d = normalize_columns(benchmark_frame)
        if "high" in d.columns and "low" in d.columns and n >= 14:
            atr_pct = atr(
                pd.to_numeric(d["high"], errors="coerce").astype(float),
                pd.to_numeric(d["low"], errors="coerce").astype(float),
                close,
                14,
            ) / close
            inputs["atr_pct"] = (
                float(atr_pct.iloc[-1]) if np.isfinite(atr_pct.iloc[-1]) else None
            )
            inputs["atr_pct_pctile"] = _pctile_in_window(atr_pct, lb)
        else:
            notes.append("high/low columns missing or too few bars; atr_pct unavailable")

        # --- realized volatility percentile (close only) --------------------
        pos = close.where(close > 0)
        logret = np.log(pos).diff()
        realized_vol = logret.rolling(20, min_periods=20).std() * _ANNUALIZATION
        if n >= 21 and np.isfinite(realized_vol.iloc[-1]):
            inputs["realized_vol_20"] = float(realized_vol.iloc[-1])
            inputs["realized_vol_pctile"] = _pctile_in_window(realized_vol, lb)

        sma50_v = inputs["sma50"]
        sma200_v = inputs["sma200"]
        ret21_v = inputs["ret_21_pct"]
        atr_p = inputs["atr_pct_pctile"]
        rv_p = inputs["realized_vol_pctile"]

        # --- fixed rule order, first match wins ------------------------------
        if n < MIN_BARS:
            regime = "unknown"
            rules_fired = [f"insufficient history: {n} bars < {MIN_BARS}"]
            notes.append(f"insufficient history ({n} < {MIN_BARS} bars); regime unknown")
        elif (atr_p is not None and atr_p >= HIGH_VOL_PCTILE) or (
            rv_p is not None and rv_p >= HIGH_VOL_PCTILE
        ):
            regime = "high_vol"
            if atr_p is not None and atr_p >= HIGH_VOL_PCTILE:
                rules_fired.append(f"atr_pct_pctile {_fmt(atr_p, '.1f')} >= 90")
            if rv_p is not None and rv_p >= HIGH_VOL_PCTILE:
                rules_fired.append(f"realized_vol_pctile {_fmt(rv_p, '.1f')} >= 90")
        elif (
            _cmp_gt(inputs["close"], sma200_v)
            and _cmp_gt(sma50_v, sma200_v)
            and ret21_v is not None
            and ret21_v > RET_THRESHOLD_PCT
        ):
            regime = "bullish"
            rules_fired = [
                f"close {_fmt(inputs['close'])} > sma200 {_fmt(sma200_v)}",
                f"sma50 {_fmt(sma50_v)} > sma200 {_fmt(sma200_v)}",
                f"ret_21_pct {_fmt(ret21_v)} > +2%",
            ]
        elif (
            _cmp_lt(inputs["close"], sma200_v)
            and _cmp_lt(sma50_v, sma200_v)
            and ret21_v is not None
            and ret21_v < -RET_THRESHOLD_PCT
        ):
            regime = "bearish"
            rules_fired = [
                f"close {_fmt(inputs['close'])} < sma200 {_fmt(sma200_v)}",
                f"sma50 {_fmt(sma50_v)} < sma200 {_fmt(sma200_v)}",
                f"ret_21_pct {_fmt(ret21_v)} < -2%",
            ]
        else:
            regime = "sideways"
            rules_fired = ["no high_vol/bullish/bearish condition met; defaulting to sideways"]

    as_of = _last_bar_iso(benchmark_frame) or _last_bar_iso(symbol_frame)
    result: dict = {
        "regime": regime,
        "rules_fired": rules_fired,
        "inputs": inputs,
        "symbol_trend": _symbol_trend(symbol_frame),
        "classification": "interpreted",
        "as_of_utc": as_of,
    }
    if notes:
        result["note"] = "; ".join(notes)
    return result


# --------------------------------------------------------------------------- #
# divergence_scan
# --------------------------------------------------------------------------- #
def _hidden_divergences(
    close: pd.Series, osc: pd.Series, lookback: int, window: int, name: str
) -> list[dict]:
    """Hidden divergences via the same pivot machinery as
    :func:`analysis.detect_divergence` (which hardcodes a +-3 pivot window).

    Hidden bullish: price makes a HIGHER low while the oscillator makes a LOWER
    low. Hidden bearish: price makes a LOWER high while the oscillator makes a
    HIGHER high. Only the last two confirmed pivots of each kind are compared.

    Pivot confirmation (no look-ahead): a pivot at tail index ``i`` is usable
    only when ``i + window <= n_tail - 1``; mapped to full-frame indices this
    is exactly the contract rule ``i + window <= len(df) - 1``. Returns dicts
    with the same keys as ``analysis.detect_divergence`` so the scanner can map
    them uniformly; empty when inputs are too short or fewer than two pivots.
    """
    close = pd.Series(close).astype(float)
    osc = pd.Series(osc).astype(float)
    lookback = int(lookback)
    window = int(window)
    if lookback < 7 or len(close) < 8 or len(osc) < 8:
        return []
    close_t = close.tail(lookback)
    osc_t = osc.tail(lookback)
    n = len(close_t)
    cv = close_t.to_numpy(dtype=float)
    ov = np.asarray(osc_t, dtype=float)
    if len(ov) != n:  # pad defensively (should not happen)
        ov = np.resize(ov, n)
    mask = np.isfinite(cv) & np.isfinite(ov)
    if mask.sum() < 8:
        return []
    cv = np.where(mask, cv, np.nan)
    ov = np.where(mask, ov, np.nan)

    lows: list[int] = []
    highs: list[int] = []
    for i in range(window, n - window):
        if np.isnan(cv[i]):
            continue
        c_slice = cv[i - window : i + window + 1]
        if cv[i] == np.nanmin(c_slice) and (c_slice == cv[i]).sum() == 1:
            lows.append(i)
        if cv[i] == np.nanmax(c_slice) and (c_slice == cv[i]).sum() == 1:
            highs.append(i)

    out: list[dict] = []
    if len(lows) >= 2:
        i1, i2 = lows[-2], lows[-1]
        # hidden bullish: price higher low, oscillator lower low
        if cv[i2] > cv[i1] and ov[i2] < ov[i1]:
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
        # hidden bearish: price lower high, oscillator higher high
        if cv[j2] < cv[j1] and ov[j2] > ov[j1]:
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


def _mk_event(raw: dict, kind: str, index: pd.Index, offset: int) -> dict:
    """Map a detect_divergence-style dict to the contract event shape.

    ``type`` becomes ``"<kind>_<bullish|bearish>"`` (kind = regular/hidden);
    ``ts`` is the (start, end) pivot timestamp pair in full-frame time;
    ``prices`` is the compared price pair (lows for bullish, highs for bearish).
    """
    if raw["type"] == "bullish":
        prices = (float(raw["price_low"]), float(raw["price_low2"]))
    else:
        prices = (float(raw["price_high"]), float(raw["price_high2"]))
    return {
        "type": f"{kind}_{raw['type']}",
        "indicator": raw["indicator"],
        "ts": (index[offset + int(raw["start_idx"])], index[offset + int(raw["end_idx"])]),
        "prices": prices,
    }


def divergence_scan(df, rsi_n: int = 14, lookback: int = 90, window: int = 3) -> dict:
    """Regular AND hidden divergences for RSI and MACD histogram, pivot-confirmed.

    Regular cases are delegated to :func:`analysis.detect_divergence` (passed
    the RSI and the MACD histogram); hidden cases are implemented locally in
    :func:`_hidden_divergences` with the same pivot machinery. A pivot at index
    ``i`` is used only when ``i + window <= len(df) - 1`` — confirmed within the
    frame, so there is no look-ahead. Definitions (contract section C):

    - regular bullish: price lower low, oscillator higher low;
    - regular bearish: price higher high, oscillator lower high;
    - hidden bullish:  price HIGHER low, oscillator LOWER low (continuation);
    - hidden bearish:  price LOWER high, oscillator HIGHER high.

    ``window`` parameterizes the hidden variants' pivot window (default 3,
    matching ``analysis.detect_divergence``'s fixed +-3 pivot window, which the
    regular variants use as-is per the reuse requirement).

    Returns ``{"rsi": [...], "macd_histogram": [...], "active_bullish": bool,
    "active_bearish": bool, "most_recent": {...}|None, "classification":
    "interpreted", "as_of_utc": str|None}`` plus ``"note"`` when the frame is
    empty or too short for pivots. Each event dict carries ``type``
    (``regular|hidden`` x ``bullish|bearish``), ``indicator`` (``"rsi"`` /
    ``"macd_histogram"``), ``ts`` (pivot timestamp pair) and ``prices``
    (compared price pair). ``active_bullish``/``active_bearish`` are True when
    at least one event of that direction exists in the scan (both may be True);
    ``most_recent`` is the event with the latest end timestamp (ties broken by
    the deterministic event order: rsi regular, rsi hidden, macd regular, macd
    hidden). Raises ``ValueError`` when *df* is not a DataFrame with a close
    column, or when ``rsi_n``/``lookback``/``window`` < 1.
    """
    lb = int(lookback)
    win = int(window)
    if lb < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")
    if win < 1:
        raise ValueError(f"window must be >= 1, got {window}")
    if int(rsi_n) < 1:
        raise ValueError(f"rsi_n must be >= 1, got {rsi_n}")
    if df is None or not isinstance(df, pd.DataFrame):
        raise ValueError("df must be a DataFrame with a close column")
    d = normalize_columns(df)
    if "close" not in d.columns:
        raise ValueError("missing required column(s): ['close']")
    close = pd.to_numeric(d["close"], errors="coerce").astype(float)
    n = len(close)

    if n == 0:
        return {
            "rsi": [],
            "macd_histogram": [],
            "active_bullish": False,
            "active_bearish": False,
            "most_recent": None,
            "classification": "interpreted",
            "as_of_utc": None,
            "note": "empty frame; no divergence scan possible",
        }

    rsi_series = rsi(close, rsi_n)
    histogram = macd(close)["histogram"]
    # Start of the lookback tail within the full frame (index mapping for events).
    offset = n - min(lb, n)

    events: list[dict] = []
    for indicator, osc in (("rsi", rsi_series), ("macd_histogram", histogram)):
        for raw in detect_divergence(close, osc, lookback=lb, name=indicator):
            events.append(_mk_event(raw, "regular", d.index, offset))
        for raw in _hidden_divergences(close, osc, lb, win, indicator):
            events.append(_mk_event(raw, "hidden", d.index, offset))

    notes: list[str] = []
    if n < 8:
        notes.append(f"frame too short for pivot-confirmed divergences ({n} < 8 bars)")

    most_recent = max(events, key=lambda e: e["ts"][1]) if events else None
    return {
        "rsi": [e for e in events if e["indicator"] == "rsi"],
        "macd_histogram": [e for e in events if e["indicator"] == "macd_histogram"],
        "active_bullish": any(e["type"].endswith("bullish") for e in events),
        "active_bearish": any(e["type"].endswith("bearish") for e in events),
        "most_recent": most_recent,
        "classification": "interpreted",
        "as_of_utc": pd.Timestamp(d.index[-1]).isoformat(),
        **({"note": "; ".join(notes)} if notes else {}),
    }