"""Stock screening over a symbol list using deterministic local indicator math.

Screening downloads daily OHLCV via yfinance and evaluates filter rules.
Results always carry the data timestamp; failures per symbol are reported,
never silently dropped or filled with invented values.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import SOURCE_LABELS


@dataclass
class ScreenResult:
    symbol: str
    price: float | None = None
    change_pct: float | None = None
    rsi14: float | None = None
    sma20: float | None = None
    sma50: float | None = None
    sma200: float | None = None
    rel_volume: float | None = None
    atr14: float | None = None
    macd_hist: float | None = None
    bb_percent_b: float | None = None
    above_sma50: bool | None = None
    golden_cross_recent: bool | None = None
    error: str | None = None
    as_of: str | None = field(default=None)


def _fetch(sym: str):
    from .data import fetch_history

    return fetch_history(sym, "1d", period="1y")["df"]


def screen(
    symbols: list[str],
    rules: dict | None = None,
    max_symbols: int = 100,
) -> list[ScreenResult]:
    """Screen symbols. `rules` keys (all optional, combined with AND):

    rsi_below / rsi_above: float      — RSI(14) filter
    price_below / price_above: float  — last price filter
    change_pct_above / change_pct_below: float
    relvol_above / relvol_below: float — relative volume vs 20d average
    above_sma50 / below_sma50: bool
    golden_cross / death_cross: bool   — SMA50 crossed SMA200 within last 5 bars
    """
    from .indicators import atr, macd, rsi, relative_volume, sma
    from .analysis import compute_indicators  # noqa: F401  (ensures module imports)

    rules = rules or {}
    if len(symbols) > max_symbols:
        raise ValueError(f"Too many symbols ({len(symbols)}); max {max_symbols}.")
    results: list[ScreenResult] = []
    for sym in symbols:
        r = ScreenResult(symbol=sym.upper())
        try:
            df = _fetch(sym)
            close = df["close"]
            r.as_of = df.index[-1].isoformat()
            r.price = round(float(close.iloc[-1]), 4)
            if len(close) > 1:
                r.change_pct = round(float((close.iloc[-1] / close.iloc[-2] - 1) * 100), 2)
            r.rsi14 = _round(rsi(close, 14).iloc[-1])
            r.sma20 = _round(sma(close, 20).iloc[-1])
            r.sma50 = _round(sma(close, 50).iloc[-1])
            r.sma200 = _round(sma(close, 200).iloc[-1]) if len(close) >= 200 else None
            rv = relative_volume(df["volume"], 20).iloc[-1]
            r.rel_volume = _round(rv, 2)
            r.atr14 = _round(atr(df["high"], df["low"], close, 14).iloc[-1])
            r.macd_hist = _round(macd(close)["histogram"].iloc[-1], 4)
            from .indicators import bollinger

            bb = bollinger(close, 20, 2.0).iloc[-1]
            r.bb_percent_b = _round(bb.get("percent_b"))
            if r.sma50 is not None and r.price is not None:
                r.above_sma50 = r.price > r.sma50
            if r.sma50 and r.sma200:
                s50, s200 = sma(close, 50), sma(close, 200)
                if len(close) >= 205:
                    diff_now = s50.iloc[-1] - s200.iloc[-1]
                    diff_prev = s50.iloc[-6] - s200.iloc[-6]
                    r.golden_cross_recent = bool(diff_prev <= 0 < diff_now)
        except Exception as exc:  # noqa: BLE001
            r.error = str(exc)[:200]
            results.append(r)
            continue
        if _matches(r, rules):
            results.append(r)
    return results


def _round(val, ndigits: int = 2):
    try:
        if val is None or val != val:
            return None
        return round(float(val), ndigits)
    except (TypeError, ValueError):
        return None


def _matches(r: ScreenResult, rules: dict) -> bool:
    def ok(field_val, thr, cmp):
        if field_val is None or field_val != field_val:
            return False
        return cmp(field_val, thr)

    for key, thr in rules.items():
        if key in ("rsi_below",) and not ok(r.rsi14, thr, lambda a, b: a < b):
            return False
        if key == "rsi_above" and not ok(r.rsi14, thr, lambda a, b: a > b):
            return False
        if key == "price_below" and not ok(r.price, thr, lambda a, b: a < b):
            return False
        if key == "price_above" and not ok(r.price, thr, lambda a, b: a > b):
            return False
        if key == "change_pct_above" and not ok(r.change_pct, thr, lambda a, b: a > b):
            return False
        if key == "change_pct_below" and not ok(r.change_pct, thr, lambda a, b: a < b):
            return False
        if key == "relvol_above" and not ok(r.rel_volume, thr, lambda a, b: a > b):
            return False
        if key == "relvol_below" and not ok(r.rel_volume, thr, lambda a, b: a < b):
            return False
        if key == "above_sma50" and thr and r.above_sma50 is not True:
            return False
        if key == "below_sma50" and thr and r.above_sma50 is not False:
            return False
        if key in ("golden_cross", "death_cross") and thr:
            if r.golden_cross_recent is not (key == "golden_cross"):
                return False
    return True


def data_source_note() -> str:
    return SOURCE_LABELS["yahoo"]