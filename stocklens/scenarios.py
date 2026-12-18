"""Bullish / bearish / neutral scenario framing built ONLY from deterministic
engine outputs (indicators, support/resistance levels, patterns, divergences).

Product rules (v0.2 requirement 8):
- A scenario is a CONDITIONAL hypothesis tied to observable evidence, never a
  prediction. No probabilities are assigned here.
- Every scenario states its invalidation level (the observation that would
  falsify it) and its uncertainty (ATR-based volatility, data window).
- All numbers in evidence strings come from the fetched/computed data; nothing
  is invented. If a level cannot be identified from the data, we say so.

Bias score (documented heuristic, transparent — NOT a forecast):
  components, summed then mapped to 0..100 (neutral = 50):
    trend          up +12 / down -12
    macd_state     bullish +10 / bearish -10
    rsi_state      oversold +8 (mean-reversion tilt) / overbought -8
    bb_position    near lower band +6 / near upper band -6
    patterns       recent bullish +6 / bearish -6 (each capped at ±6)
    divergences    recent bullish +6 / bearish -6 (combined capped at ±6)
  Weight labels: score >= 65 -> that direction is "primary";
                 score <= 35 -> opposite direction is "primary", the aligned
                 one is "counter"; 35 < score < 65 -> "neutral" primary.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from . import analysis as _an
from . import patterns as _pt

DISCLAIMER = (
    "Scenario framing is a structured reading of deterministic indicator "
    "states — it is NOT a prediction, not a probability, and not investment "
    "advice. Invalidation levels are the observations that would falsify "
    "each scenario."
)

_BULL_WORDS = ("bull", "golden", "hammer", "morning_star", "inv_h_s")
_BEAR_WORDS = ("bear", "death", "evening_star", "hanging", "engulfing_bear")


def _fmt(x, nd: int = 2) -> str:
    try:
        if x is None or x != x:  # None or NaN
            return "n/a"
        return f"{float(x):,.{nd}f}"
    except (TypeError, ValueError):
        return "n/a"


def _has(text: str, words) -> bool:
    t = str(text or "").lower()
    return any(w in t for w in words)


def compute_bias_score(summary: dict, divergences: dict | None = None,
                       recent_patterns: list | None = None) -> dict:
    """Return {score: float 0..100, components: {...}, label: str}."""
    comp: dict[str, float] = {}
    trend = str(summary.get("trend") or "").lower()
    if "above" in trend:
        comp["trend"] = 12.0
    elif "below" in trend:
        comp["trend"] = -12.0
    else:
        comp["trend"] = 0.0

    macd = str(summary.get("macd_state") or "").lower()
    comp["macd"] = 10.0 if "bull" in macd else (-10.0 if "bear" in macd else 0.0)

    rsi = str(summary.get("rsi_state") or "").lower()
    comp["rsi"] = 8.0 if "oversold" in rsi else (-8.0 if "overbought" in rsi else 0.0)

    bb = str(summary.get("bb_position") or "").lower()
    comp["bb"] = 6.0 if "lower" in bb else (-6.0 if "upper" in bb else 0.0)

    p_bull = p_bear = 0
    for entry in recent_patterns or []:
        for name in entry.get("patterns", []):
            if _has(name, _BULL_WORDS):
                p_bull += 1
            elif _has(name, _BEAR_WORDS):
                p_bear += 1
    comp["patterns"] = float(max(-6, min(6, 3.0 * (p_bull - p_bear))))

    d_bull = d_bear = 0
    for kind, divs in (divergences or {}).items():
        for d in divs or []:
            t = str(d.get("type", "")).lower()
            if "bull" in t:
                d_bull += 1
            elif "bear" in t:
                d_bear += 1
    comp["divergence"] = float(max(-6, min(6, 3.0 * (d_bull - d_bear))))

    raw = sum(comp.values())
    score = max(2.0, min(98.0, 50.0 + raw))
    if score >= 65:
        label = "bullish-tilted"
    elif score <= 35:
        label = "bearish-tilted"
    else:
        label = "mixed"
    return {"score": round(score, 1), "components": comp, "label": label}


def weights_for_score(score: float) -> dict:
    """Map a bias score to per-scenario weight labels (see module docstring)."""
    if score >= 65:
        return {"bullish": "primary", "neutral": "secondary", "bearish": "counter"}
    if score <= 35:
        return {"bearish": "primary", "neutral": "secondary", "bullish": "counter"}
    return {"neutral": "primary", "bullish": "secondary", "bearish": "secondary"}


def _levels(df: pd.DataFrame) -> list[dict]:
    try:
        return _an.find_support_resistance(df) or []
    except Exception:  # noqa: BLE001 — levels are best-effort context
        return []


def _nearest(levels: list[dict], close: float, kind: str, above: bool):
    cands = [lv for lv in levels
             if lv.get("kind") == kind and (lv["price"] > close if above else lv["price"] < close)]
    if not cands:
        return None
    if above:
        return min(cands, key=lambda lv: (lv["price"], -lv["touches"]))
    return max(cands, key=lambda lv: (lv["price"], -lv["touches"]))


def build_scenarios(df: pd.DataFrame, symbol: str = "", timeframe: str = "1d",
                    period: str = "1y") -> dict:
    """Build the scenario payload from an OHLCV DataFrame (engine-computed)."""
    if df is None or len(df) < 2:
        raise ValueError("need at least 2 bars to frame scenarios")

    df = _an._prepare(df)
    summary = _an.technical_summary(df)
    ind = _an.compute_indicators(df)
    close = float(summary.get("close") or float(df["close"].iloc[-1]))

    divergences = {
        "rsi": _an.detect_divergence(df["close"], ind["rsi_14"], name="rsi"),
        "macd_histogram": _an.detect_divergence(df["close"], ind["macd_histogram"],
                                                name="macd_histogram"),
    }
    try:
        recent_patterns = _pt.summarize(df, last_n=5)
    except Exception:  # noqa: BLE001
        recent_patterns = []

    levels = _levels(df)
    bias = compute_bias_score(summary, divergences, recent_patterns)

    sma50, sma200 = summary.get("sma_50"), summary.get("sma_200")
    rsi, atr = summary.get("rsi_14"), summary.get("atr_14")
    bb_pct = summary.get("bb_percent_b")
    sup = _nearest(levels, close, "support", above=False)
    res = _nearest(levels, close, "resistance", above=True)

    # --- structural invalidation levels (None when the data shows none) -----
    def _below_structural():
        if sup:
            return f"close below {sup['price']:.2f} (nearest support, {sup['touches']} touches)"
        if sma50 is not None and sma50 == sma50 and close < sma50:
            return f"close below SMA50 ({sma50:.2f})"
        if sma200 is not None and sma200 == sma200 and close < sma200:
            return f"close below SMA200 ({sma200:.2f})"
        return None

    def _above_structural():
        if res:
            return f"close above {res['price']:.2f} (nearest resistance, {res['touches']} touches)"
        if sma50 is not None and sma50 == sma50 and close > sma50:
            return f"close above SMA50 ({sma50:.2f})"
        if sma200 is not None and sma200 == sma200 and close > sma200:
            return f"close above SMA200 ({sma200:.2f})"
        return None

    # --- v0.3 invalidation fallback (contract §4) ---------------------------------
    def _fallback_invalidation(direction):
        """Derive an invalidation when the primary structural derivation
        returned None: nearest level beyond *direction* from a wider 250-bar
        strength-level scan (same machinery as ``ta.strength_levels``).
        Explicit note when the data shows none — never a fabricated level."""
        try:
            # Wider cluster set than the default top-6-by-touches: the
            # fallback must not miss a genuine structural level just because
            # more-touched clusters crowd it out. Defensive widening — when
            # the wider scan still shows no level, the explicit no-level note
            # is emitted rather than a fabricated price.
            wide = _an.find_support_resistance(df, lookback=250, max_levels=50) or []
        except Exception:  # noqa: BLE001 — best-effort fallback
            wide = []
        below = [lv for lv in wide if lv["price"] < close]
        above = [lv for lv in wide if lv["price"] > close]
        if direction == "below":
            if below:
                pick = max(below, key=lambda lv: (lv["price"], -lv["touches"]))
                return (f"close below {pick['price']:.2f} (wider 250-bar level, "
                        f"{pick['touches']} touches)")
        elif direction == "above":
            if above:
                pick = min(above, key=lambda lv: (lv["price"], -lv["touches"]))
                return (f"close above {pick['price']:.2f} (wider 250-bar level, "
                        f"{pick['touches']} touches)")
        else:  # range
            if below and above:
                lo = max(below, key=lambda lv: (lv["price"], -lv["touches"]))
                hi = min(above, key=lambda lv: (lv["price"], -lv["touches"]))
                return (f"close outside the wider 250-bar range "
                        f"({lo['price']:.2f} - {hi['price']:.2f})")
            if below:
                pick = max(below, key=lambda lv: (lv["price"], -lv["touches"]))
                return (f"close below {pick['price']:.2f} (wider 250-bar level, "
                        f"{pick['touches']} touches)")
            if above:
                pick = min(above, key=lambda lv: (lv["price"], -lv["touches"]))
                return (f"close above {pick['price']:.2f} (wider 250-bar level, "
                        f"{pick['touches']} touches)")
        return "no structural invalidation identified"

    atr_pct = (atr / close * 100) if (atr is not None and atr == atr and close) else None
    uncertainty_base = (
        f"ATR(14) = {_fmt(atr)} ≈ {_fmt(atr_pct, 1)}% of price per bar — levels can be "
        f"pierced intraday. Based on {len(df)} {timeframe} bars ({period}); indicators "
        "computed deterministically from provider data (auto-adjusted closes)."
    )

    # --- evidence lists ------------------------------------------------------
    bull_ev, bear_ev, neut_ev = [], [], []

    trend = str(summary.get("trend") or "")
    tl = trend.lower()
    if "above" in tl:
        bull_ev.append(f"Trend state: {trend} (close {_fmt(close)})")
    elif "below" in tl:
        bear_ev.append(f"Trend state: {trend} (close {_fmt(close)})")
    else:
        neut_ev.append(f"Trend state: {trend or 'unclassified'} (close {_fmt(close)})")

    for label, val in (("SMA50", sma50), ("SMA200", sma200)):
        if val is not None and val == val:
            if close > val:
                bull_ev.append(f"Close {_fmt(close)} above {label} ({_fmt(val)})")
            elif close < val:
                bear_ev.append(f"Close {_fmt(close)} below {label} ({_fmt(val)})")
            else:
                neut_ev.append(f"Close at {label} ({_fmt(val)})")

    macd_state = str(summary.get("macd_state") or "")
    if "bull" in macd_state.lower():
        bull_ev.append(f"MACD state: {macd_state} (macd {_fmt(summary.get('macd'))}, "
                       f"signal {_fmt(summary.get('macd_signal'))})")
    elif "bear" in macd_state.lower():
        bear_ev.append(f"MACD state: {macd_state} (macd {_fmt(summary.get('macd'))}, "
                       f"signal {_fmt(summary.get('macd_signal'))})")

    rsi_state = str(summary.get("rsi_state") or "")
    if rsi:
        if "oversold" in rsi_state.lower():
            bull_ev.append(f"RSI(14) {_fmt(rsi, 1)} oversold — mean-reversion setup")
        elif "overbought" in rsi_state.lower():
            bear_ev.append(f"RSI(14) {_fmt(rsi, 1)} overbought — mean-reversion risk")
        else:
            neut_ev.append(f"RSI(14) {_fmt(rsi, 1)} — {rsi_state or 'neutral'}")

    bb_pos = str(summary.get("bb_position") or "")
    if "lower" in bb_pos.lower():
        bull_ev.append(f"Price near lower Bollinger band (%B {_fmt(bb_pct)}) — stretched down")
    elif "upper" in bb_pos.lower():
        bear_ev.append(f"Price near upper Bollinger band (%B {_fmt(bb_pct)}) — stretched up")

    if sup:
        bull_ev.append(f"Nearest support {_fmt(sup['price'])} ({sup['touches']} touches) "
                       f"below close — defined risk boundary")
    else:
        neut_ev.append("No support cluster identified below price in the fetched window")
    if res:
        bear_ev.append(f"Nearest resistance {_fmt(res['price'])} ({res['touches']} touches) "
                       f"above close — upside supply")
    else:
        neut_ev.append("No resistance cluster identified above price in the fetched window")

    for kind, divs in divergences.items():
        for d in divs or []:
            t = str(d.get("type", "")).lower()
            txt = (f"{d.get('indicator', kind)} {t} divergence "
                   f"(bars {d.get('start_idx')}→{d.get('end_idx')})")
            (bull_ev if "bull" in t else bear_ev if "bear" in t else neut_ev).append(txt)

    for entry in recent_patterns:
        names = entry.get("patterns") or []
        if not names:
            continue
        line = f"Pattern(s) on {entry.get('date')}: {', '.join(names)}"
        if any(_has(n, _BULL_WORDS) for n in names):
            bull_ev.append(line)
        elif any(_has(n, _BEAR_WORDS) for n in names):
            bear_ev.append(line)
        else:
            neut_ev.append(line)

    relvol = summary.get("relative_volume_20")
    if relvol is not None and relvol == relvol:
        neut_ev.append(f"Relative volume {_fmt(relvol)}× 20-day average")

    if sup and res:
        neut_ev.append(f"Range context: support {_fmt(sup['price'])} ↔ resistance "
                       f"{_fmt(res['price'])} (close {_fmt(close)} inside)")

    score = bias["score"]
    weights = weights_for_score(score)

    range_inv = (f"close outside the identified range "
                 f"({_fmt(sup['price']) if sup else 'n/a'} – "
                 f"{_fmt(res['price']) if res else 'n/a'})")

    scenarios = [
        {
            "name": "bullish",
            "summary": (
                f"Bullish case: trend/momentum evidence aligns ({bias['label']}, bias "
                f"score {score}/100). Upside continues while price holds above the "
                f"invalidation level; targets are the resistance clusters above."
            ),
            "evidence": bull_ev or ["No bullish evidence identified in the current data"],
            "invalidation": _below_structural() or _fallback_invalidation("below"),
            "uncertainty": uncertainty_base,
            "weight": weights["bullish"],
        },
        {
            "name": "bearish",
            "summary": (
                f"Bearish case: deteriorating evidence ({bias['label']}, bias score "
                f"{score}/100). Downside extends while price stays below the "
                f"invalidation level; supports below are the downside references."
            ),
            "evidence": bear_ev or ["No bearish evidence identified in the current data"],
            "invalidation": _above_structural() or _fallback_invalidation("above"),
            "uncertainty": uncertainty_base,
            "weight": weights["bearish"],
        },
        {
            "name": "neutral",
            "summary": (
                f"Neutral case: signals are mixed (bias score {score}/100, "
                f"'{bias['label']}'). Price oscillates within the identified range "
                "until one side's invalidation level triggers."
            ),
            "evidence": neut_ev or ["No range context identified — insufficient structure in data"],
            "invalidation": range_inv if (sup or res) else _fallback_invalidation("range"),
            "uncertainty": uncertainty_base,
            "weight": weights["neutral"],
        },
    ]

    last_bar = df.index[-1]
    return {
        "symbol": (symbol or "").upper(),
        "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": {
            "timeframe": timeframe,
            "period": period,
            "bars": int(len(df)),
            "last_bar": str(last_bar),
            "source": "yahoo (auto-adjusted) + local deterministic computation",
        },
        "bias": bias,
        "levels": levels,
        "scenarios": scenarios,
        "disclaimer": DISCLAIMER,
    }


def format_scenarios_md(payload: dict) -> str:
    """Render a scenario payload as markdown (CLI + dashboard export)."""
    bias = payload.get("bias", {})
    lines = [
        f"# Scenario framing — {payload.get('symbol', '?')}",
        "",
        f"*As of {payload.get('as_of_utc')} · {payload.get('data', {}).get('bars')} bars "
        f"({payload.get('data', {}).get('timeframe')}/{payload.get('data', {}).get('period')})*",
        "",
        f"> {payload.get('disclaimer', DISCLAIMER)}",
        "",
        f"**Bias score:** {bias.get('score')}/100 (`{bias.get('label')}`) — components: "
        + ", ".join(f"{k} {v:+.0f}" for k, v in (bias.get("components") or {}).items()),
        "",
    ]
    for sc in payload.get("scenarios", []):
        lines += [
            f"## {sc['name'].upper()} (weight: {sc.get('weight')})",
            "",
            sc.get("summary", ""),
            "",
            "**Evidence:**",
        ]
        lines += [f"- {e}" for e in sc.get("evidence", [])]
        inv = sc.get("invalidation")
        lines += ["", f"**Invalidation:** {inv}" if inv else "**Invalidation:** none identified in data",
                  "", f"**Uncertainty:** {sc.get('uncertainty', '')}", ""]
    return "\n".join(lines)