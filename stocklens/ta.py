"""Advanced Technical Analysis engine — v0.3 orchestrator.

Implements the frozen public API of ``docs/v03-contract.md`` section D:

- :func:`strength_levels`     — strength-scored swing levels (0-100)
- :func:`detect_breakouts`    — breakout / breakdown / false_breakout events
- :func:`timeframe_snapshot`  — one timeframe's technical read
- :func:`multi_timeframe`     — trend agreement across timeframes
- :func:`technical_score`     — 0-100 weighted multi-component score
- :func:`validate_signals`    — historical, look-ahead-free scoring validation
- :func:`technical_package`   — the full per-symbol payload (CLI / API / UI)

Global rules (contract): every payload carries a ``classification`` label
(``measured`` / ``interpreted`` / ``hypothetical``) and an ``as_of_utc``
timestamp; no look-ahead (rules see bars up to and including the evaluated
bar only); insufficient data degrades to documented empty results with a
``note`` — never fabricated values; all computation is deterministic given
the same input frames. Network access happens only inside
:func:`multi_timeframe` and :func:`technical_package`, through an injectable
``fetch`` callable returning ``data.fetch_history``-shaped payloads
(``{"df", "meta", "source", "fetched_at_utc"}``).

Documented conventions where the contract leaves the interpretation open:

- ``distance_pct`` on a level is ``(price / close - 1) * 100`` (positive =
  the level sits above the latest close).
- A level "touch" is a bar whose range ``[low, high]`` intersects the level
  band ``price * (1 +/- tolerance_pct/100)``.
- ``volume_at_level`` is the volume of bars whose typical price
  ``(H+L+C)/3`` falls in the level band, divided by the frame's mean bar
  volume, capped at 1.0.
- ``roundness`` is 1.0 when the level is within 0.1% of a round price
  (multiples of 5 below 50; multiples of 10, 25 or 50 at/above 50).
- Intraday timeframes (anything below 1d) are marked ``delayed: true`` —
  Yahoo intraday data is delayed.
- ``technical_score`` weights are redistributed over *available* components;
  a component is unavailable when its inputs cannot be computed at all.
- ``validate_signals`` evaluates only bars with >= 60 bars of history.
- ``technical_package`` accepts an additive ``validate=False`` keyword (the
  frozen positional signature is unchanged); ``lookback`` (int) trims the
  primary frame to its most recent N bars after fetching.
"""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import analysis as _an
from . import fibonacci as _fib
from . import regime as _reg
from . import relative as _rel
from . import scenarios as _sc
from . import volume as _vol
from . import vwap as _vw
from .indicators import atr, macd, normalize_columns, relative_volume, rsi, sma, vwap

__all__ = [
    "strength_levels",
    "detect_breakouts",
    "timeframe_snapshot",
    "multi_timeframe",
    "technical_score",
    "validate_signals",
    "technical_package",
]

#: Default timeframe set for :func:`multi_timeframe` / :func:`technical_package`.
DEFAULT_TIMEFRAMES: tuple[str, ...] = ("15m", "1h", "1d", "1wk")

#: Per-timeframe default fetch periods (Yahoo intraday history is limited).
TF_DEFAULT_PERIODS: dict[str, str] = {
    "1m": "5d", "2m": "5d", "5m": "5d", "15m": "5d", "30m": "1mo",
    "60m": "3mo", "1h": "3mo", "90m": "3mo", "1d": "2y", "1wk": "5y",
    "1mo": "10y",
}

#: Timeframes whose data Yahoo serves delayed.
INTRADAY_TIMEFRAMES: frozenset[str] = frozenset(
    {"1m", "2m", "5m", "15m", "30m", "60m", "1h", "90m"}
)

DISCLAIMER = "technical reading, not a prediction"
VALIDATION_DISCLAIMER = (
    "historical validation of the scoring rules on past data — NOT a prediction"
)
CLASSIFICATION_LEGEND: dict[str, str] = {
    "measured": "computed directly from fetched data",
    "interpreted": "deterministic rules applied to measured data — not a prediction",
    "hypothetical": "assumption-based scenario — not a prediction",
}


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_of(df) -> str | None:
    """ISO timestamp of the frame's last bar (None when unusable)."""
    try:
        if df is None or len(df) == 0:
            return None
        idx = df.index[-1]
        return idx.isoformat() if hasattr(idx, "isoformat") else str(idx)
    except Exception:  # noqa: BLE001
        return None


def _norm(df) -> pd.DataFrame:
    """Normalise columns; return an empty frame for unusable input."""
    try:
        if df is None:
            return pd.DataFrame()
        d = normalize_columns(df)
        if d is None or len(d) == 0:
            return pd.DataFrame()
        return d
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def _finite(x) -> bool:
    try:
        return x is not None and x == x and np.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _last(series):
    """Last value of a series as float, or None (NaN/empty safe)."""
    try:
        if series is None or len(series) == 0:
            return None
        v = float(series.iloc[-1])
        return v if np.isfinite(v) else None
    except Exception:  # noqa: BLE001
        return None


def _close_of(df) -> pd.Series | None:
    d = _norm(df)
    if d.empty or "close" not in d.columns:
        return None
    return d["close"].astype(float)


def _default_fetch(symbol: str, timeframe: str, period: str | None = None) -> dict:
    """Default fetch: :func:`stocklens.data.fetch_history` (Yahoo)."""
    from . import data as _data

    return _data.fetch_history(symbol, timeframe, period)


def _default_fetch_info(symbol: str) -> dict:
    """Default company-info fetch (yfinance ``Ticker.info``); {} on failure."""
    try:
        import yfinance as yf

        return yf.Ticker(symbol).info or {}
    except Exception:  # noqa: BLE001 — optional enrichment only
        return {}


def _round_price(price: float) -> bool:
    """True when *price* is within 0.1% of a round price level."""
    if not _finite(price) or price <= 0:
        return False
    if price < 50:
        steps = (5.0,)
    else:
        steps = (10.0, 25.0, 50.0)
    for step in steps:
        nearest = round(price / step) * step
        if nearest > 0 and abs(price - nearest) / nearest <= 0.001:
            return True
    return False


# --------------------------------------------------------------------------- #
# strength_levels
# --------------------------------------------------------------------------- #
def strength_levels(
    df,
    lookback: int = 120,
    tolerance_pct: float = 1.5,
    max_levels: int = 6,
) -> list[dict]:
    """Strength-scored swing levels from pivot clustering.

    Builds on :func:`analysis.find_support_resistance` clusters and scores
    each level 0-100::

        strength = 40*min(touches/5, 1) + 25*recency + 25*volume_at_level
                   + 10*roundness

    where ``recency = max(0, 1 - bars_since_last_touch/lookback)``,
    ``volume_at_level`` is capped at 1.0 and ``roundness`` is 1.0 for round
    prices (see module docstring for the exact conventions).

    Returns a list of dicts with keys ``price, touches, kind, strength,
    components, distance_pct`` (plus ``bars_since_last_touch``), sorted by
    touch count then price (as the underlying scan). Empty/invalid input ->
    ``[]``; invalid arguments -> ``ValueError``.
    """
    lookback = int(lookback)
    tolerance_pct = float(tolerance_pct)
    max_levels = int(max_levels)
    if lookback < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")
    if tolerance_pct < 0:
        raise ValueError(f"tolerance_pct must be >= 0, got {tolerance_pct}")
    if max_levels < 1:
        raise ValueError(f"max_levels must be >= 1, got {max_levels}")

    d = _norm(df)
    if d.empty or not {"open", "high", "low", "close"} <= set(d.columns):
        return []

    clusters = _an.find_support_resistance(
        d, lookback=lookback, tolerance_pct=tolerance_pct, max_levels=max_levels
    )
    if not clusters:
        return []

    close = _last(d["close"].astype(float))
    highs = d["high"].astype(float).to_numpy()
    lows = d["low"].astype(float).to_numpy()
    n = len(d)
    has_volume = "volume" in d.columns
    vol = d["volume"].astype(float).to_numpy() if has_volume else None
    mean_vol = None
    if has_volume:
        try:
            mv = float(np.nanmean(vol))
            mean_vol = mv if np.isfinite(mv) and mv > 0 else None
        except Exception:  # noqa: BLE001
            mean_vol = None
    tol = tolerance_pct / 100.0

    out: list[dict] = []
    for lv in clusters:
        price = float(lv["price"])
        touches = int(lv["touches"])
        lo_band, hi_band = price * (1.0 - tol), price * (1.0 + tol)

        # bars since the level band was last traded through
        touch_idx = [i for i in range(n) if lows[i] <= hi_band and highs[i] >= lo_band]
        bars_since = (n - 1 - touch_idx[-1]) if touch_idx else lookback
        recency = max(0.0, 1.0 - bars_since / float(lookback))

        # volume traded at the level, normalised by mean bar volume (cap 1.0)
        vol_at_level = 0.0
        if has_volume and mean_vol and mean_vol > 0:
            typical = (highs + lows + d["close"].astype(float).to_numpy()) / 3.0
            band_vol = float(np.nansum(vol[(typical >= lo_band) & (typical <= hi_band)]))
            vol_at_level = min(1.0, band_vol / mean_vol)

        roundness = 1.0 if _round_price(price) else 0.0
        touches_part = 40.0 * min(touches / 5.0, 1.0)
        strength = round(
            touches_part + 25.0 * recency + 25.0 * vol_at_level + 10.0 * roundness, 2
        )

        out.append(
            {
                "price": price,
                "touches": touches,
                "kind": lv["kind"],
                "strength": strength,
                "components": {
                    "touches": touches_part,
                    "recency": round(25.0 * recency, 2),
                    "volume_at_level": round(25.0 * vol_at_level, 2),
                    "roundness": 10.0 * roundness,
                    "bars_since_last_touch": int(bars_since),
                },
                "distance_pct": (
                    round((price / close - 1.0) * 100.0, 2)
                    if _finite(close) and close > 0
                    else None
                ),
            }
        )
    return out


# --------------------------------------------------------------------------- #
# detect_breakouts
# --------------------------------------------------------------------------- #
def detect_breakouts(
    df,
    levels,
    lookback: int = 60,
    rvol_min: float = 1.2,
    confirm_bars: int = 2,
) -> list[dict]:
    """Breakout / breakdown / false-breakout events over recent closes.

    Scans the last ``lookback`` bars for closes crossing a level:

    - **upward cross** (``close[i] > L`` and ``close[i-1] <= L``): a
      ``breakout`` candidate. It is confirmed when none of the next
      ``confirm_bars`` closes falls back inside (``<= L``); otherwise it is
      a ``false_breakout``.
    - **downward cross** (``close[i] < L`` and ``close[i-1] >= L``): a
      ``breakdown`` candidate, confirmed symmetrically (``false_breakout``
      when any of the next ``confirm_bars`` closes closes back inside
      ``>= L``).

    Crosses too close to the frame end to evaluate ``confirm_bars`` closes
    are skipped (undecidable — never guessed). Each event::

        {"type": "breakout"|"breakdown"|"false_breakout",
         "level_price": float, "ts": str, "close": float,
         "rvol": float|None, "volume_confirmed": bool,
         "classification": "interpreted"}

    ``rvol`` is RVOL(20) at the cross bar (``None`` without usable volume —
    never fabricated) and ``volume_confirmed`` requires ``rvol >= rvol_min``.
    Events are sorted by ``(ts, level_price, type)`` — deterministic.
    """
    lookback = int(lookback)
    rvol_min = float(rvol_min)
    confirm_bars = int(confirm_bars)
    if lookback < 1:
        raise ValueError(f"lookback must be >= 1, got {lookback}")
    if confirm_bars < 1:
        raise ValueError(f"confirm_bars must be >= 1, got {confirm_bars}")
    if rvol_min < 0:
        raise ValueError(f"rvol_min must be >= 0, got {rvol_min}")

    d = _norm(df)
    if d.empty or "close" not in d.columns:
        return []
    closes = d["close"].astype(float).to_numpy()
    n = len(closes)
    if n < 2:
        return []

    prices: list[float] = []
    for lv in levels or []:
        try:
            p = float(lv.get("price"))
        except (TypeError, ValueError, AttributeError):
            continue
        if np.isfinite(p) and p > 0:
            prices.append(p)
    if not prices:
        return []
    prices = sorted(set(prices))

    rvol_ser = None
    if "volume" in d.columns:
        try:
            rvol_ser = relative_volume(d["volume"].astype(float), 20)
        except Exception:  # noqa: BLE001
            rvol_ser = None

    start = max(1, n - lookback)
    events: list[dict] = []
    for price in prices:
        for i in range(start, n):
            prev, cur = closes[i - 1], closes[i]
            if cur > price >= prev:
                direction = 1
            elif cur < price <= prev:
                direction = -1
            else:
                continue
            # need `confirm_bars` closes AFTER the cross bar to decide
            if i + confirm_bars > n - 1:
                continue  # undecidable — skip, never guess
            inside = False
            for j in range(i + 1, i + 1 + confirm_bars):
                if direction == 1 and closes[j] <= price:
                    inside = True
                    break
                if direction == -1 and closes[j] >= price:
                    inside = True
                    break
            etype = "false_breakout" if inside else ("breakout" if direction == 1 else "breakdown")
            rvol_val = None
            if rvol_ser is not None:
                try:
                    rv = float(rvol_ser.iloc[i])
                    rvol_val = rv if np.isfinite(rv) else None
                except Exception:  # noqa: BLE001
                    rvol_val = None
            idx = d.index[i]
            events.append(
                {
                    "type": etype,
                    "level_price": price,
                    "ts": idx.isoformat() if hasattr(idx, "isoformat") else str(idx),
                    "close": float(cur),
                    "rvol": rvol_val,
                    "volume_confirmed": bool(rvol_val is not None and rvol_val >= rvol_min),
                    "classification": "interpreted",
                }
            )
    events.sort(key=lambda e: (e["ts"], e["level_price"], e["type"]))
    return events


# --------------------------------------------------------------------------- #
# timeframe_snapshot
# --------------------------------------------------------------------------- #
def timeframe_snapshot(df, timeframe: str, symbol: str = "") -> dict:
    """One timeframe's technical read (trend, RSI, levels, VWAP distance,
    regime-relevant inputs). Degrades with ``note``s, never raises on
    valid-but-short input."""
    timeframe = str(timeframe)
    d = _norm(df)
    notes: list[str] = []
    n = len(d)
    close = _close_of(d)
    last_close = _last(close) if close is not None else None

    # --- trend: close vs SMA20 / SMA50 ------------------------------------ #
    trend = None
    sma20 = sma50 = sma200 = None
    if close is not None and n >= 20:
        sma20 = _last(sma(close, 20))
        if n >= 50:
            sma50 = _last(sma(close, 50))
        if n >= 200:
            sma200 = _last(sma(close, 200))
        if sma20 is not None and sma50 is not None:
            if last_close > sma20 and last_close > sma50:
                trend = "up"
            elif last_close < sma20 and last_close < sma50:
                trend = "down"
            else:
                trend = "flat"
        else:
            notes.append("trend unknown: SMA20/SMA50 not both computable")
    else:
        notes.append("trend unknown: fewer than 20 bars")

    # --- RSI(14) ------------------------------------------------------------ #
    rsi_value = _last(rsi(close, 14)) if close is not None and n >= 15 else None
    if rsi_value is None:
        rsi_state = None
    elif rsi_value >= 70:
        rsi_state = "overbought"
    elif rsi_value <= 30:
        rsi_state = "oversold"
    else:
        rsi_state = "neutral"

    # --- top-3 strength levels ---------------------------------------------- #
    try:
        levels = strength_levels(d, max_levels=3)
    except Exception:  # noqa: BLE001
        levels = []
        notes.append("strength levels unavailable")

    # --- session VWAP distance ------------------------------------------------ #
    vwap_distance_pct = None
    try:
        if n and "volume" in d.columns:
            vwap_ser = vwap(d, anchor="D")
            vwap_last = _last(vwap_ser)
            if _finite(vwap_last) and vwap_last > 0 and _finite(last_close):
                vwap_distance_pct = round((last_close / vwap_last - 1.0) * 100.0, 2)
            else:
                notes.append("session VWAP unavailable (no usable volume)")
        else:
            notes.append("session VWAP unavailable (no volume data)")
    except Exception:  # noqa: BLE001
        notes.append("session VWAP unavailable")

    # --- regime-relevant inputs ------------------------------------------------ #
    atr14 = atr_pct = ret_21 = rvol = None
    try:
        if n >= 15 and {"high", "low"} <= set(d.columns):
            atr14 = _last(atr(d["high"].astype(float), d["low"].astype(float),
                              d["close"].astype(float), 14))
            if _finite(atr14) and _finite(last_close) and last_close > 0:
                atr_pct = round(atr14 / last_close * 100.0, 2)
        if close is not None and n >= 22:
            base = float(close.iloc[-22])
            if _finite(last_close) and base > 0:
                ret_21 = round((last_close / base - 1.0) * 100.0, 2)
        if "volume" in d.columns:
            rvol = _last(relative_volume(d["volume"].astype(float), 20))
    except Exception:  # noqa: BLE001
        pass

    return {
        "symbol": str(symbol),
        "timeframe": timeframe,
        "bars": int(n),
        "trend": trend,
        "rsi": {"value": None if rsi_value is None else round(rsi_value, 2),
                "state": rsi_state},
        "levels": levels,
        "vwap_distance_pct": vwap_distance_pct,
        "regime_inputs": {
            "close": last_close,
            "sma_20": sma20,
            "sma_50": sma50,
            "sma_200": sma200,
            "atr_14": atr14,
            "atr_pct": atr_pct,
            "ret_21_pct": ret_21,
            "rvol": rvol,
        },
        "delayed": timeframe in INTRADAY_TIMEFRAMES,
        "classification": "interpreted",
        "as_of_utc": _as_of(d),
        "note": "; ".join(notes) if notes else "",
    }


# --------------------------------------------------------------------------- #
# multi_timeframe
# --------------------------------------------------------------------------- #
def multi_timeframe(
    symbol: str,
    timeframes=DEFAULT_TIMEFRAMES,
    period: str | None = None,
    fetch=None,
) -> dict:
    """Trend agreement across timeframes.

    Fetches each timeframe through *fetch* (default
    :func:`stocklens.data.fetch_history`), builds a :func:`timeframe_snapshot`
    per timeframe, and reports the dominant trend, the ``agreement`` fraction
    (share of timeframes with a known trend sharing the dominant direction)
    and ``aligned`` (agreement >= 2/3). Per-timeframe failures are recorded
    in ``errors`` — one bad timeframe never aborts the call. Intraday
    timeframes are flagged ``delayed`` in their snapshots.
    """
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    tfs = tuple(str(t) for t in timeframes)
    if not tfs:
        raise ValueError("timeframes must not be empty")
    fetch = fetch or _default_fetch

    snapshots: dict[str, dict | None] = {}
    errors: dict[str, str] = {}
    source = None
    fetched_at_utc = None
    for tf in tfs:
        tf_period = period if period is not None else TF_DEFAULT_PERIODS.get(tf)
        try:
            payload = fetch(symbol, tf, tf_period)
            df = payload.get("df") if isinstance(payload, dict) else None
            if df is None or len(df) == 0:
                raise ValueError(f"no data returned for {tf}")
            if source is None:
                source = payload.get("source") if isinstance(payload, dict) else None
                fetched_at_utc = (
                    payload.get("fetched_at_utc") if isinstance(payload, dict) else None
                )
            snapshots[tf] = timeframe_snapshot(df, tf, symbol)
        except Exception as exc:  # noqa: BLE001 — per-TF isolation
            snapshots[tf] = None
            errors[tf] = str(exc)

    trends = {
        tf: snap.get("trend")
        for tf, snap in snapshots.items()
        if snap is not None and snap.get("trend") in ("up", "down", "flat")
    }
    dominant_trend = None
    agreement = None
    aligned = False
    if trends:
        counts: dict[str, int] = {}
        for tf in tfs:  # stable iteration order -> deterministic tie-break
            t = trends.get(tf)
            if t is not None:
                counts[t] = counts.get(t, 0) + 1
        dominant_trend = max(sorted(counts), key=lambda k: counts[k])
        agreement = round(counts[dominant_trend] / len(trends), 3)
        aligned = agreement >= 2.0 / 3.0

    note = ""
    if errors:
        note = (
            f"{len(errors)} timeframe(s) failed — recorded in 'errors'; "
            "no data was fabricated"
        )
    if any(tf in INTRADAY_TIMEFRAMES for tf in tfs):
        note = (note + "; " if note else "") + "intraday timeframes carry delayed data"

    return {
        "symbol": symbol,
        "timeframes": snapshots,
        "dominant_trend": dominant_trend,
        "agreement": agreement,
        "aligned": aligned,
        "errors": errors,
        "source": source,
        "fetched_at_utc": fetched_at_utc,
        "classification": "interpreted",
        "as_of_utc": _utcnow(),
        "note": note,
    }


# --------------------------------------------------------------------------- #
# technical_score
# --------------------------------------------------------------------------- #
_COMPONENT_WEIGHTS: dict[str, int] = {
    "trend": 20,
    "momentum": 15,
    "volume": 15,
    "structure": 15,
    "relative": 15,
    "volatility": 10,
    "divergence": 10,
}


def _rsi_part(value: float | None) -> float | None:
    if value is None:
        return None
    if value >= 70:
        return 35.0
    if value >= 55:
        return 50.0
    if value > 45:
        return 40.0
    if value >= 30:
        return 25.0
    return 15.0


def _macd_part(hist_last: float | None, hist_rising: bool | None) -> float | None:
    if hist_last is None:
        return None
    if hist_last > 0:
        return 50.0 if hist_rising else 35.0
    if hist_last < 0:
        return 30.0 if hist_rising else 15.0
    return 15.0  # exactly zero -> falls to the weakest bucket (documented)


def _rvol_part(rvol: float | None) -> float | None:
    if rvol is None:
        return None
    if rvol >= 2.0:
        return 100.0
    if rvol >= 1.5:
        return 80.0
    if rvol >= 1.2:
        return 65.0
    if rvol >= 0.8:
        return 50.0
    return 35.0


def _extract_rvol(rvol) -> float | None:
    """Accept a float, a relative_volume_analysis payload, or None."""
    if rvol is None:
        return None
    if isinstance(rvol, dict):
        rvol = rvol.get("current")
    try:
        v = float(rvol)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def technical_score(
    df,
    levels=None,
    divergences=None,
    rvol=None,
    relative=None,
    regime=None,
) -> dict:
    """0-100 weighted multi-component technical score (frozen contract §D).

    Components and weights: trend 20, momentum 15, volume 15, structure 15,
    relative 15, volatility 10, divergence 10. Each component scores 0-100;
    the overall score is the weight-weighted mean over *available*
    components (a component is unavailable when none of its inputs can be
    computed — its weight is redistributed and ``weights_used`` documents
    this). Band: ``bullish`` >= 65, ``bearish`` <= 35, else ``neutral``.

    The ``regime`` argument (a :func:`regime.detect_regime` payload) is
    echoed for context — the frozen component table has no regime component,
    so it never affects the score.

    Empty/unusable input -> ``score: None`` + ``note`` (never fabricated).
    """
    d = _norm(df)
    n = len(d)
    base = {
        "classification": "interpreted",
        "as_of_utc": _as_of(d),
        "disclaimer": DISCLAIMER,
    }
    if d.empty or "close" not in d.columns:
        return {
            **base,
            "score": None,
            "band": None,
            "components": [],
            "weights_used": {},
            "note": "no usable data — score not computed",
        }

    close = d["close"].astype(float)
    last_close = _last(close)
    components: list[dict] = []
    weights_used: dict[str, int] = {}
    notes: list[str] = []

    def _add(name: str, score: float | None, evidence: list[str], inputs: dict) -> None:
        weight = _COMPONENT_WEIGHTS[name]
        if score is None:
            components.append(
                {"name": name, "score": None, "weight": weight,
                 "weight_used": False, "evidence": evidence, "inputs": inputs}
            )
            return
        weights_used[name] = weight
        components.append(
            {"name": name, "score": round(float(score), 1), "weight": weight,
             "weight_used": True, "evidence": evidence, "inputs": inputs}
        )

    # ---- trend (20): 25 points each --------------------------------------- #
    sma20 = _last(sma(close, 20)) if n >= 20 else None
    sma50 = _last(sma(close, 50)) if n >= 50 else None
    sma200 = _last(sma(close, 200)) if n >= 200 else None
    if sma20 is None and sma50 is None and sma200 is None:
        _add("trend", None, ["no SMA computable (fewer than 20 bars)"],
             {"close": last_close})
    else:
        ev: list[str] = []
        score = 0.0
        rules = [
            ("close > SMA20", _finite(last_close) and sma20 is not None
             and last_close > sma20),
            ("close > SMA50", _finite(last_close) and sma50 is not None
             and last_close > sma50),
            ("close > SMA200", _finite(last_close) and sma200 is not None
             and last_close > sma200),
            ("SMA20 > SMA50 > SMA200", sma20 is not None and sma50 is not None
             and sma200 is not None and sma20 > sma50 > sma200),
        ]
        for label, fired in rules:
            if fired:
                score += 25.0
                ev.append(label)
        _add("trend", score, ev or ["no trend rules fired"],
             {"close": last_close, "sma20": sma20, "sma50": sma50, "sma200": sma200})

    # ---- momentum (15): RSI part + MACD part ------------------------------- #
    rsi_value = _last(rsi(close, 14)) if n >= 15 else None
    hist_last = hist_rising = None
    if n >= 35:
        try:
            hist = macd(close)["histogram"]
            hist_last = _last(hist)
            if len(hist.dropna()) >= 2:
                hist_rising = bool(hist.iloc[-1] > hist.iloc[-2])
        except Exception:  # noqa: BLE001
            pass
    r_part = _rsi_part(rsi_value)
    m_part = _macd_part(hist_last, hist_rising)
    parts = [p for p in (r_part, m_part) if p is not None]
    if not parts:
        _add("momentum", None, ["RSI and MACD unavailable (insufficient history)"],
             {"rsi": rsi_value})
    else:
        mom = 2.0 * (sum(parts) / len(parts))
        ev = []
        if r_part is not None:
            ev.append(f"RSI {rsi_value:.1f} -> {r_part:.0f}")
        if m_part is not None:
            ev.append(f"MACD hist -> {m_part:.0f}")
        _add("momentum", mom, ev, {"rsi": rsi_value, "macd_hist": hist_last})

    # ---- volume (15): RVOL buckets +/- volume confirmation ------------------ #
    rvol_val = _extract_rvol(rvol)
    if rvol_val is None:
        _add("volume", None, ["RVOL unavailable (no volume data)"], {})
    else:
        base_score = _rvol_part(rvol_val)
        ev = [f"RVOL {rvol_val:.2f} -> {base_score:.0f}"]
        score = base_score
        direction = None
        if n >= 6:
            base5 = float(close.iloc[-6])
            if _finite(base5) and base5 > 0:
                move = last_close / base5 - 1.0
                direction = "up" if move >= 0 else "down"
        if direction is not None and "volume" in d.columns:
            try:
                conf = _vol.volume_confirmation(d, direction)
                if conf.get("confirmed"):
                    score = min(100.0, score + 10.0)
                    ev.append(f"volume confirms {direction} move (+10)")
            except Exception:  # noqa: BLE001
                pass
        _add("volume", score, ev, {"rvol": rvol_val, "direction": direction})

    # ---- structure (15): breakout / proximity to support -------------------- #
    if levels is None:
        _add("structure", None, ["levels not provided"], {})
    else:
        try:
            events = detect_breakouts(d, levels)
        except Exception:  # noqa: BLE001
            events = []
        supports = [
            float(lv["price"]) for lv in levels
            if _finite(lv.get("price")) and float(lv["price"]) < last_close
        ]
        if any(e["type"] in ("breakout", "breakdown") and e["volume_confirmed"]
               for e in events):
            struct = 100.0
            ev = ["volume-confirmed breakout/breakdown in window"]
        elif not supports:
            struct = 20.0
            ev = ["close below all structure levels"]
        elif supports:
            nearest = max(supports)
            dist_pct = (last_close / nearest - 1.0) * 100.0
            if dist_pct < 2.0:
                struct = 70.0
                ev = [f"close {dist_pct:.2f}% above nearest support {nearest:.2f}"]
            else:
                struct = 50.0
                ev = [f"between levels (nearest support {nearest:.2f}, "
                      f"{dist_pct:.2f}% below)"]
        else:  # pragma: no cover — unreachable, kept for clarity
            struct = 50.0
            ev = []
        _add("structure", struct, ev,
             {"levels": len(levels), "events": len(events)})

    # ---- relative (15): RS vs benchmarks ------------------------------------ #
    overall_rs = None
    if isinstance(relative, dict):
        overall_rs = relative.get("overall")
    elif relative is not None:
        try:
            overall_rs = float(relative)
        except (TypeError, ValueError):
            overall_rs = None
    if not _finite(overall_rs):
        _add("relative", None, ["no benchmark data"], {})
    else:
        rs = float(overall_rs)
        if rs >= 1.05:
            rel_score, ev = 90.0, [f"RS {rs:.3f} >= 1.05"]
        elif rs >= 1.0:
            rel_score, ev = 65.0, [f"RS {rs:.3f} >= 1.0"]
        elif rs >= 0.95:
            rel_score, ev = 45.0, [f"RS {rs:.3f} >= 0.95"]
        else:
            rel_score, ev = 20.0, [f"RS {rs:.3f} < 0.95"]
        _add("relative", rel_score, ev, {"overall_rs": rs})

    # ---- volatility (10): ATR% percentile ------------------------------------ #
    atr_pct_last = None
    atr_pctile = None
    try:
        if n >= 15 and {"high", "low"} <= set(d.columns):
            atr_ser = atr(d["high"].astype(float), d["low"].astype(float), close, 14)
            atr_pct_ser = (atr_ser / close.replace(0.0, np.nan)).dropna()
            if len(atr_pct_ser):
                atr_pct_last = float(atr_pct_ser.iloc[-1])
                vals = atr_pct_ser.to_numpy()
                atr_pctile = 100.0 * float((vals <= atr_pct_last).sum()) / len(vals)
    except Exception:  # noqa: BLE001
        pass
    if atr_pctile is None:
        _add("volatility", None, ["ATR% unavailable"], {})
    else:
        if atr_pctile <= 50.0:
            vol_score, ev = 70.0, [f"ATR% percentile {atr_pctile:.0f} <= 50"]
        elif atr_pctile <= 90.0:
            vol_score, ev = 50.0, [f"ATR% percentile {atr_pctile:.0f} <= 90"]
        else:
            vol_score, ev = 25.0, [f"ATR% percentile {atr_pctile:.0f} > 90"]
        _add("volatility", vol_score, ev,
             {"atr_pct": atr_pct_last, "atr_pct_pctile": round(atr_pctile, 1)})

    # ---- divergence (10) ------------------------------------------------------ #
    if divergences is None:
        _add("divergence", None, ["divergence scan not provided"], {})
    else:
        bull = bool(divergences.get("active_bullish"))
        bear = bool(divergences.get("active_bearish"))
        if bull and bear:
            div_score, ev = 50.0, ["both bullish and bearish divergences active"]
        elif bull:
            div_score, ev = 85.0, ["active bullish divergence"]
        elif bear:
            div_score, ev = 15.0, ["active bearish divergence"]
        else:
            div_score, ev = 50.0, ["no active divergences"]
        _add("divergence", div_score, ev,
             {"active_bullish": bull, "active_bearish": bear})

    # ---- aggregate ------------------------------------------------------------- #
    total_w = sum(weights_used.values())
    if not total_w:
        return {
            **base,
            "score": None,
            "band": None,
            "components": components,
            "weights_used": {},
            "note": "no component computable — score not computed",
        }
    score = sum(
        c["weight"] * c["score"] for c in components if c["weight_used"]
    ) / total_w
    score = round(score, 1)
    band = "bullish" if score >= 65 else ("bearish" if score <= 35 else "neutral")

    out = {
        **base,
        "score": score,
        "band": band,
        "components": components,
        "weights_used": weights_used,
    }
    if regime is not None:
        out["regime"] = regime.get("regime") if isinstance(regime, dict) else None
    if notes:
        out["note"] = "; ".join(notes)
    return out


# --------------------------------------------------------------------------- #
# validate_signals
# --------------------------------------------------------------------------- #
def _production_score(frame) -> dict:
    """The production scoring path on a (causally truncated) frame.

    Mirrors what :func:`technical_package` feeds the scorer; benchmark-
    dependent components (relative, regime) are unavailable here because
    validation works on a single symbol frame — their weights are
    redistributed by :func:`technical_score`.
    """
    levels = strength_levels(frame)
    try:
        divs = _reg.divergence_scan(frame)
    except Exception:  # noqa: BLE001
        divs = None
    try:
        rvol_val = _vol.relative_volume_analysis(frame).get("current")
    except Exception:  # noqa: BLE001
        rvol_val = None
    return technical_score(frame, levels=levels, divergences=divs, rvol=rvol_val)


def validate_signals(
    symbol_df_frames,
    score_fn=None,
    horizons=(5, 20),
    step: int = 5,
    max_evals: int = 60,
) -> dict:
    """Historical, look-ahead-free validation of the scoring rules.

    Samples evaluation bars from the END of the frame backwards every
    ``step`` bars (up to ``max_evals`` samples, floor: at least 60 bars of
    history), calls the production scoring path on ``df.iloc[:t+1]``
    (causal by construction), and records score + band against forward
    returns over each horizon.

    Returns ``{"evaluations", "by_band", "classification": "measured",
    "disclaimer", "as_of_utc", "horizons", "step", "max_evals"}`` where each
    band entry carries ``n``, ``fwd_<h>d_mean_pct`` and ``positive_<h>d_pct``
    (``None`` statistics when a horizon has no usable forward bars). Bands
    with zero observations are omitted. Frames with <= 60 bars yield
    ``evaluations: 0`` + a note — never fabricated statistics.
    """
    step = int(step)
    max_evals = int(max_evals)
    if step < 1:
        raise ValueError(f"step must be >= 1, got {step}")
    if max_evals < 1:
        raise ValueError(f"max_evals must be >= 1, got {max_evals}")
    hs = tuple(int(h) for h in horizons)
    if not hs or any(h < 1 for h in hs):
        raise ValueError(f"horizons must be positive integers, got {horizons}")
    if not isinstance(symbol_df_frames, pd.DataFrame):
        raise ValueError("symbol_df_frames must be a pandas DataFrame")

    score_fn = score_fn or _production_score
    d = _norm(symbol_df_frames)
    n = len(d)
    base = {
        "classification": "measured",
        "disclaimer": VALIDATION_DISCLAIMER,
        "as_of_utc": _as_of(d),
        "horizons": list(hs),
        "step": step,
        "max_evals": max_evals,
    }
    if d.empty or "close" not in d.columns:
        return {**base, "evaluations": 0, "by_band": {},
                "note": "no usable data — nothing validated"}

    close = d["close"].astype(float).to_numpy()
    ts = list(d.index)
    # sample from the end backwards, floor t >= 60 (>= 60 bars of history)
    eval_ts = list(range(n - 1, 59, -step))[:max_evals]

    records: list[tuple[str | None, float | None, dict]] = []
    for t in eval_ts:
        sub = d.iloc[: t + 1]
        try:
            payload = score_fn(sub)
        except Exception:  # noqa: BLE001 — a failing evaluation is data, not a crash
            payload = {}
        score = payload.get("score")
        band = payload.get("band")
        fwd: dict[int, float | None] = {}
        base_px = float(close[t])
        for h in hs:
            if _finite(base_px) and base_px > 0 and t + h <= n - 1:
                fwd[h] = (float(close[t + h]) / base_px - 1.0) * 100.0
            else:
                fwd[h] = None
        records.append((band, score, fwd))

    by_band: dict[str, dict] = {}
    for band_name in ("bullish", "bearish", "neutral"):
        group = [r for r in records if r[0] == band_name]
        if not group:
            continue
        entry: dict = {"n": len(group)}
        for h in hs:
            vals = [r[2][h] for r in group if r[2].get(h) is not None]
            entry[f"fwd_{h}d_mean_pct"] = (
                round(float(np.mean(vals)), 2) if vals else None
            )
            entry[f"positive_{h}d_pct"] = (
                round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1)
                if vals
                else None
            )
        by_band[band_name] = entry

    out = {**base, "evaluations": len(records), "by_band": by_band}
    if not records:
        out["note"] = (
            f"frame has {n} bars — evaluation floor is 60 bars of history; "
            "nothing validated"
        )
    return out


# --------------------------------------------------------------------------- #
# technical_package
# --------------------------------------------------------------------------- #
def _resolve_sector_etf(symbol: str, sector_etf, fetch_info) -> str | None:
    """Explicit override wins; otherwise resolve via company info + map."""
    if sector_etf:
        return str(sector_etf).strip().upper()
    try:
        info = fetch_info(symbol) or {}
        sector = info.get("sector")
        if sector:
            return _rel.SECTOR_ETF_MAP.get(str(sector))
    except Exception:  # noqa: BLE001 — optional enrichment only
        return None
    return None


def _ts_iso(v):
    """ISO-string a frame-index value for JSON-safe package embedding.

    ``regime.divergence_scan`` emits raw pandas ``Timestamp`` objects in
    event ``ts`` pairs (pinned by its own tests); the technical package
    must be JSON-serializable for CLI/HTTP consumers, so timestamps are
    stringified here at the package boundary instead.
    """
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def technical_package(
    symbol: str,
    timeframes=DEFAULT_TIMEFRAMES,
    lookback=None,
    benchmarks: bool = True,
    sector_etf=None,
    fetch=None,
    fetch_info=None,
    validate: bool = False,
) -> dict:
    """Full per-symbol technical analysis payload (frozen contract §D).

    Keys: ``symbol, generated_at_utc, source, fetched_at_utc, primary,
    timeframes, benchmarks {spy, qqq, sector}, relative_strength, regime,
    scenarios, validation, errors, classification_legend`` (+ ``note`` when
    something degraded). ``validation`` is populated only when
    ``validate=True`` (additive keyword; the frozen positional signature is
    unchanged). ``lookback`` (int >= 2) trims the primary frame to its most
    recent N bars after fetching. Every fetch failure is recorded in
    ``errors`` — the package always returns, degrading block by block.
    """
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    tfs = tuple(str(t) for t in timeframes) or DEFAULT_TIMEFRAMES
    fetch = fetch or _default_fetch
    fetch_info = fetch_info or _default_fetch_info

    errors: list[str] = []
    notes: list[str] = []

    # cached fetch wrapper — one network call per (symbol, timeframe, period)
    cache: dict[tuple, dict] = {}

    def cached_fetch(sym: str, tf: str, period: str | None = None) -> dict:
        key = (sym, tf, period)
        if key not in cache:
            cache[key] = fetch(sym, tf, period)
        return cache[key]

    def _get_df(sym: str, tf: str, period: str | None):
        payload = cached_fetch(sym, tf, period)
        df = payload.get("df") if isinstance(payload, dict) else None
        if df is None or len(df) == 0:
            raise ValueError(f"no data returned for {sym} {tf}")
        return payload, df

    # ---- primary (daily) frame ------------------------------------------------ #
    primary_tf = "1d" if "1d" in tfs else tfs[0]
    primary_period = TF_DEFAULT_PERIODS.get(primary_tf)
    sym_payload = sym_df = None
    source = fetched_at_utc = None
    try:
        sym_payload, sym_df = _get_df(symbol, primary_tf, primary_period)
        source = sym_payload.get("source")
        fetched_at_utc = sym_payload.get("fetched_at_utc")
        if lookback is not None:
            lb = int(lookback)
            if lb < 2:
                raise ValueError(f"lookback must be >= 2, got {lookback}")
            if lb < len(sym_df):
                sym_df = sym_df.tail(lb)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"primary: {exc}")

    # ---- benchmarks ----------------------------------------------------------- #
    bench_frames: dict[str, pd.DataFrame] = {}
    benchmarks_block: dict[str, dict | None] = {"spy": None, "qqq": None, "sector": None}
    if benchmarks and sym_df is not None:
        sector_ticker = _resolve_sector_etf(symbol, sector_etf, fetch_info)
        wanted = [("spy", "SPY"), ("qqq", "QQQ")]
        if sector_ticker:
            wanted.append(("sector", sector_ticker))
        for key, ticker in wanted:
            try:
                payload, df = _get_df(ticker, "1d", TF_DEFAULT_PERIODS["1d"])
                bench_frames[ticker] = df
                benchmarks_block[key] = {
                    "symbol": ticker,
                    "snapshot": timeframe_snapshot(df, "1d", ticker),
                    "error": None,
                }
            except Exception as exc:  # noqa: BLE001
                benchmarks_block[key] = {"symbol": ticker, "snapshot": None,
                                         "error": str(exc)}
                errors.append(f"{key}: {exc}")

    # ---- primary analysis block ------------------------------------------------- #
    primary_block: dict = {"timeframe": primary_tf}
    if sym_df is not None:
        levels = breakouts = volume_profile = rvol_payload = vwap_payload = None
        fib_payload = divs = score_payload = regime_payload = None
        try:
            primary_block["snapshot"] = timeframe_snapshot(sym_df, primary_tf, symbol)
        except Exception as exc:  # noqa: BLE001
            primary_block["snapshot"] = None
            errors.append(f"snapshot: {exc}")
        try:
            levels = strength_levels(sym_df)
            primary_block["levels"] = levels
        except Exception as exc:  # noqa: BLE001
            primary_block["levels"] = []
            errors.append(f"levels: {exc}")
        try:
            breakouts = detect_breakouts(sym_df, levels or [])
            primary_block["breakouts"] = breakouts
        except Exception as exc:  # noqa: BLE001
            primary_block["breakouts"] = []
            errors.append(f"breakouts: {exc}")
        try:
            volume_profile = _vol.volume_profile(sym_df)
            primary_block["volume_profile"] = volume_profile
        except Exception as exc:  # noqa: BLE001
            errors.append(f"volume_profile: {exc}")
        try:
            rvol_payload = _vol.relative_volume_analysis(sym_df)
            primary_block["rvol"] = rvol_payload
        except Exception as exc:  # noqa: BLE001
            errors.append(f"rvol: {exc}")
        try:
            vwap_payload = _vw.vwap_analysis(sym_df)
            primary_block["vwap"] = vwap_payload
        except Exception as exc:  # noqa: BLE001
            errors.append(f"vwap: {exc}")
        try:
            fib_payload = _fib.fib_analysis(sym_df)
            primary_block["fibonacci"] = fib_payload
        except Exception as exc:  # noqa: BLE001
            errors.append(f"fibonacci: {exc}")
        try:
            divs = _reg.divergence_scan(sym_df)
            # Package-boundary normalization: divergence_scan event `ts`
            # pairs are raw pandas Timestamps (its tests pin that shape);
            # the package must stay JSON-serializable, so stringify here.
            if isinstance(divs, dict):
                for _ev_key in ("rsi", "macd_histogram"):
                    for _ev in divs.get(_ev_key) or []:
                        if isinstance(_ev.get("ts"), (tuple, list)):
                            _ev["ts"] = tuple(_ts_iso(v) for v in _ev["ts"])
                _mr = divs.get("most_recent")
                if isinstance(_mr, dict) and isinstance(_mr.get("ts"), (tuple, list)):
                    _mr["ts"] = tuple(_ts_iso(v) for v in _mr["ts"])
            primary_block["divergences"] = divs
        except Exception as exc:  # noqa: BLE001
            errors.append(f"divergences: {exc}")
        try:
            score_payload = technical_score(
                sym_df,
                levels=levels,
                divergences=divs,
                rvol=(rvol_payload or {}).get("current"),
            )
            primary_block["score"] = score_payload
        except Exception as exc:  # noqa: BLE001
            errors.append(f"score: {exc}")
        # regime: symbol view vs SPY when available, else degraded to self-benchmark
        try:
            spy_df = bench_frames.get("SPY")
            if spy_df is not None:
                regime_payload = _reg.detect_regime(spy_df, symbol_frame=sym_df)
            else:
                regime_payload = _reg.detect_regime(sym_df, symbol_frame=sym_df)
                notes.append(
                    "SPY unavailable — regime computed with the symbol frame "
                    "as benchmark (degraded)"
                )
            primary_block["regime"] = regime_payload
        except Exception as exc:  # noqa: BLE001
            errors.append(f"regime: {exc}")

    # ---- multi-timeframe ---------------------------------------------------------- #
    try:
        mtf = multi_timeframe(symbol, timeframes=tfs, fetch=cached_fetch)
    except Exception as exc:  # noqa: BLE001
        mtf = {"symbol": symbol, "timeframes": {}, "errors": {"*": str(exc)}}
        errors.append(f"multi_timeframe: {exc}")
    for tf, err in (mtf.get("errors") or {}).items():
        errors.append(f"{tf}: {err}")

    # ---- relative strength ------------------------------------------------------------ #
    relative_strength = None
    if sym_df is not None and bench_frames:
        try:
            relative_strength = _rel.relative_strength(sym_df, bench_frames)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"relative_strength: {exc}")
    elif sym_df is not None:
        notes.append("no benchmark frames available — relative strength omitted")

    # ---- scenarios ---------------------------------------------------------------------- #
    scenarios_payload = None
    if sym_df is not None:
        try:
            scenarios_payload = _sc.build_scenarios(
                sym_df, symbol=symbol, timeframe=primary_tf,
                period=primary_period or "2y",
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"scenarios: {exc}")

    # ---- validation ------------------------------------------------------------------------ #
    validation = None
    if validate and sym_df is not None:
        try:
            validation = validate_signals(sym_df)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"validation: {exc}")
    elif validate:
        errors.append("validation: primary frame unavailable")

    out = {
        "symbol": symbol,
        "generated_at_utc": _utcnow(),
        "source": source,
        "fetched_at_utc": fetched_at_utc,
        "primary": primary_block,
        "timeframes": mtf,
        "benchmarks": benchmarks_block,
        "relative_strength": relative_strength,
        "regime": (primary_block.get("regime") if isinstance(primary_block, dict)
                   else None),
        "scenarios": scenarios_payload,
        "validation": validation,
        "errors": errors,
        "classification_legend": dict(CLASSIFICATION_LEGEND),
        "classification": "interpreted",
        "as_of_utc": _as_of(sym_df) if sym_df is not None else None,
    }
    if notes:
        out["note"] = "; ".join(notes)
    return out