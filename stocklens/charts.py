"""Interactive candlestick charts (plotly) with technical indicator overlays.

Charts are saved as self-contained HTML under ~/stock-analyst/charts/ and can
be opened in a browser or the Hermes preview pane. All indicator math comes
from stocklens.indicators/analysis (deterministic, local). No data is
fabricated: bars with insufficient history simply show no indicator line.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config

INDICATOR_PANES = ("rsi", "macd", "stoch")
LOWER_PANE_SHARE = 0.20     # each pane below price targets ~20% ...
LOWER_TOTAL_MAX = 0.45      # ... but together they never take more than 45%
LEVEL_MERGE_PCT = 3.0       # S/R levels within this % merge into one zone


def pane_heights(n_lower: int) -> list[float]:
    """Row proportions, price first. Each lower pane gets ~20%, capped at
    45% together; price takes the rest:
    volume only [0.8, 0.2]; RSI + volume [0.6, 0.2, 0.2];
    RSI + MACD + volume [0.55, 0.15, 0.15, 0.15]."""
    if n_lower <= 0:
        return [1.0]
    each = round(min(LOWER_PANE_SHARE, LOWER_TOTAL_MAX / n_lower), 6)
    return [round(1 - each * n_lower, 6)] + [each] * n_lower


def merge_levels(levels: list, pct: float = LEVEL_MERGE_PCT) -> list[dict]:
    """Merge support/resistance levels whose prices are within ``pct``
    percent of each other into zones {low, high, touches, kind, label}.
    kind is "support", "resistance" or "support/resistance" when mixed."""
    pts = sorted((float(lv["price"]), int(lv.get("touches") or 0), str(lv.get("kind")))
                 for lv in levels or [] if lv.get("price") is not None)
    zones: list[dict] = []
    for price, touches, kind in pts:
        z = zones[-1] if zones else None
        if z and price <= z["low"] * (1 + pct / 100.0):
            z["high"] = price
            z["touches"] += touches
            z["kinds"].add(kind)
        else:
            zones.append({"low": price, "high": price, "touches": touches, "kinds": {kind}})
    out = []
    for z in zones:
        kinds = z.pop("kinds")
        z["kind"] = kinds.pop() if len(kinds) == 1 else "support/resistance"
        short = {"support": "S", "resistance": "R"}.get(z["kind"], "S/R")
        rng = (f"{z['low']:.2f}" if z["high"] == z["low"]
               else f"{z['low']:.2f}–{z['high']:.2f}")
        z["label"] = f"{short} {rng} ×{z['touches']}"
        out.append(z)
    return out


def spread_labels(ys: list[float], min_gap: float) -> list[float]:
    """Nudge label positions (sorted input order kept) so neighbours are at
    least ``min_gap`` apart, keeping them as close to their levels as
    possible."""
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    placed = [float(ys[i]) for i in order]
    for k in range(1, len(placed)):
        if placed[k] - placed[k - 1] < min_gap:
            placed[k] = placed[k - 1] + min_gap
    # re-centre the block so the nudging is shared up and down
    shift = (sum(float(ys[i]) for i in order) - sum(placed)) / len(placed) if placed else 0.0
    placed = [p + shift for p in placed]
    for k in range(1, len(placed)):
        if placed[k] - placed[k - 1] < min_gap:
            placed[k] = placed[k - 1] + min_gap
    out = [0.0] * len(ys)
    for k, i in enumerate(order):
        out[i] = placed[k]
    return out


def build_chart(
    df: pd.DataFrame,
    meta: dict | None = None,
    overlays: tuple[str, ...] = ("sma20", "sma50", "sma200", "bb", "vwap"),
    panes: tuple[str, ...] = ("rsi", "macd", "stoch"),
    title: str | None = None,
    volume: bool | None = None,
) -> "go.Figure":  # noqa: F821
    """Build a plotly figure: candlesticks, indicator panes, volume.

    ``panes`` may contain "rsi", "macd", "stoch" and "volume"; anything else
    is ignored (it never becomes an empty row). Volume is the bottom pane;
    it is shown when "volume" is in ``panes`` or ``volume`` is True
    (default: shown unless ``volume=False``). Price takes 60% of the
    height, the other panes share the rest equally.
    """
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    from . import indicators as ind

    show_volume = True if volume is None else bool(volume)
    if "volume" in (panes or ()):
        show_volume = True
    panes = [p for p in dict.fromkeys(panes or ()) if p in INDICATOR_PANES]
    n_lower = len(panes) + (1 if show_volume else 0)
    fig = make_subplots(
        rows=1 + n_lower,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.02,
        row_heights=pane_heights(n_lower),
    )

    fig.add_trace(
        go.Candlestick(
            x=df.index,
            open=df["open"], high=df["high"], low=df["low"], close=df["close"],
            name="OHLC", increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
        ),
        row=1, col=1,
    )

    close = df["close"]
    overlay_handlers = {
        "sma20": lambda: go.Scatter(x=df.index, y=ind.sma(close, 20), name="SMA 20", line=dict(width=1)),
        "sma50": lambda: go.Scatter(x=df.index, y=ind.sma(close, 50), name="SMA 50", line=dict(width=1)),
        "sma200": lambda: go.Scatter(x=df.index, y=ind.sma(close, 200), name="SMA 200", line=dict(width=1.2)),
        "ema12": lambda: go.Scatter(x=df.index, y=ind.ema(close, 12), name="EMA 12", line=dict(width=1)),
        "ema26": lambda: go.Scatter(x=df.index, y=ind.ema(close, 26), name="EMA 26", line=dict(width=1)),
        "vwap": lambda: go.Scatter(x=df.index, y=ind.vwap(df), name="VWAP", line=dict(width=1.2, dash="dot")),
    }
    for name in overlays:
        if name == "bb":
            bb = ind.bollinger(close, 20, 2.0)
            fig.add_trace(
                go.Scatter(x=df.index, y=bb["upper"], name="BB upper",
                           line=dict(width=1, color="rgba(173,216,230,0.7)")),
                row=1, col=1,
            )
            fig.add_trace(
                go.Scatter(x=df.index, y=bb["lower"], name="BB lower",
                           line=dict(width=1, color="rgba(173,216,230,0.7)"),
                           fill="tonexty", fillcolor="rgba(173,216,230,0.08)"),
                row=1, col=1,
            )
            fig.add_trace(
                go.Scatter(x=df.index, y=bb["middle"], name="BB basis",
                           line=dict(width=1, color="rgba(173,216,230,0.9)")),
                row=1, col=1,
            )
        elif name in overlay_handlers:
            fig.add_trace(overlay_handlers[name](), row=1, col=1)

    # support/resistance: levels within LEVEL_MERGE_PCT merge into one zone
    # (a band, or a line for a single level); labels sit in the right
    # margin, spread so they never overlap the candles or each other
    try:
        from .analysis import find_support_resistance

        zones = merge_levels(find_support_resistance(df))
        lo_p, hi_p = float(df["low"].min()), float(df["high"].max())
        min_gap = max((hi_p - lo_p) * 0.045, 1e-9)
        label_y = spread_labels([(z["low"] + z["high"]) / 2 for z in zones], min_gap)
        colour = {"support": "#42a5f5", "resistance": "#ffa726"}
        for z, ly in zip(zones, label_y):
            c = colour.get(z["kind"], "#b0bec5")
            if z["high"] > z["low"]:
                fig.add_hrect(y0=z["low"], y1=z["high"], row=1, col=1, line_width=0,
                              fillcolor=c, opacity=0.14, layer="below")
            else:
                fig.add_hline(y=z["low"], row=1, col=1, line=dict(color=c, width=1, dash="dash"))
            fig.add_annotation(xref="paper", x=1.0, xanchor="left", xshift=4, yref="y", y=ly,
                               text=z["label"], showarrow=False, align="left",
                               font=dict(size=9, color=c))
    except Exception:
        pass

    # volume pane (bottom)
    vol_row = 1 + len(panes) + 1
    if show_volume:
        colors = ["#26a69a" if c >= o else "#ef5350" for o, c in zip(df["open"], df["close"])]
        fig.add_trace(go.Bar(x=df.index, y=df["volume"], name="Volume", marker_color=colors,
                             opacity=0.6, showlegend=True), row=vol_row, col=1)
        if "relvol" in overlays:
            fig.add_trace(
                go.Scatter(x=df.index, y=ind.relative_volume(df["volume"], 20), name="Rel Vol",
                           line=dict(width=1)),
                row=vol_row, col=1,
            )

    for i, pane in enumerate(panes, start=2):
        if pane == "rsi":
            rsi = ind.rsi(close, 14)
            fig.add_trace(go.Scatter(x=df.index, y=rsi, name="RSI 14", line=dict(width=1)), row=i, col=1)
            fig.add_hline(y=70, row=i, col=1, line=dict(color="#ef5350", width=1, dash="dot"))
            fig.add_hline(y=30, row=i, col=1, line=dict(color="#26a69a", width=1, dash="dot"))
            fig.update_yaxes(range=[0, 100], row=i, col=1)
        elif pane == "macd":
            m = ind.macd(close)
            hist_colors = ["#26a69a" if v >= 0 else "#ef5350" for v in m["histogram"].fillna(0)]
            fig.add_trace(go.Bar(x=df.index, y=m["histogram"], name="MACD hist", marker_color=hist_colors, opacity=0.5), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=m["macd"], name="MACD", line=dict(width=1)), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=m["signal"], name="Signal", line=dict(width=1)), row=i, col=1)
        elif pane == "stoch":
            st = ind.stochastic(df["high"], df["low"], close)
            fig.add_trace(go.Scatter(x=df.index, y=st["slow_k"], name="%K", line=dict(width=1)), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=st["d"], name="%D", line=dict(width=1)), row=i, col=1)
            fig.update_yaxes(range=[0, 100], row=i, col=1)

    symbol = (meta or {}).get("symbol", "")
    tf = (meta or {}).get("timeframe", "")
    # intraday bars can come from two providers: name it, and the hours shown
    session = {"regular": "regular hours", "extended": "INCLUDES EXTENDED HOURS"}.get((meta or {}).get("session"))
    origin = (meta or {}).get("source_label") if tf not in ("1d", "daily", "1wk", "weekly", "1mo", "monthly") else None
    fig.update_layout(
        # short title; the fetch time is in the payload meta / page header
        title=dict(text=title or " · ".join(p for p in (symbol, tf, origin, session) if p), x=0, xanchor="left",
                   font=dict(size=14)),
        xaxis_rangeslider_visible=False,
        # ~420px of price pane whatever the number of panes below it
        height=round(420 / pane_heights(n_lower)[0]),
        # right margin holds the S/R labels
        margin=dict(l=44, r=96, t=40, b=72),
        # horizontal, BELOW the plot (under the date labels): never over
        # the title or the candles
        legend=dict(orientation="h", x=0, xanchor="left", y=-0.045, yanchor="top",
                    font=dict(size=10)),
        template="plotly_dark",
    )
    # every rangeslider off (one per shared x axis)
    fig.update_xaxes(rangeslider_visible=False)
    # weekend gaps hidden on daily+ bars only; intraday gets NO rangebreaks
    # (an empty list: plotly rejects {} here, which 500ed every intraday chart)
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])] if tf in ("1d", "1wk", "1mo") else [])
    return fig


def save_chart(fig, symbol: str, timeframe: str = "chart") -> str:
    """Write figure to an HTML file; returns the absolute path."""
    config.CHART_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in f"{symbol}_{timeframe}" if ch.isalnum() or ch in "-_")
    path = config.CHART_DIR / f"{safe}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.html"
    fig.write_html(str(path), include_plotlyjs="cdn", full_html=True)
    return str(path)