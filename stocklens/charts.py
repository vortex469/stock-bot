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


def build_chart(
    df: pd.DataFrame,
    meta: dict | None = None,
    overlays: tuple[str, ...] = ("sma20", "sma50", "sma200", "bb", "vwap"),
    panes: tuple[str, ...] = ("rsi", "macd", "stoch"),
    title: str | None = None,
) -> "go.Figure":  # noqa: F821
    """Build a plotly figure: candlesticks + volume + indicator panes."""
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    from . import indicators as ind

    row_heights = [0.55] + [0.15] * len(panes) + [0.15]
    fig = make_subplots(
        rows=1 + len(panes) + 1,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=row_heights,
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

    # support/resistance levels if analysis provides them
    try:
        from .analysis import find_support_resistance

        levels = find_support_resistance(df)
        for lv in levels:
            fig.add_hline(
                y=lv["price"], row=1, col=1,
                line=dict(color="#42a5f5" if lv["kind"] == "support" else "#ffa726", width=1, dash="dash"),
                annotation_text=f"{lv['kind']} {lv['price']:.2f} ({lv['touches']}x)",
                annotation_font_size=9,
            )
    except Exception:
        pass

    # volume pane (last)
    vol_row = 1 + len(panes) + 1
    colors = ["#26a69a" if c >= o else "#ef5350" for o, c in zip(df["open"], df["close"])]
    fig.add_trace(go.Bar(x=df.index, y=df["volume"], name="Volume", marker_color=colors, opacity=0.6), row=vol_row, col=1)
    if "relvol" in overlays:
        fig.add_trace(
            go.Scatter(x=df.index, y=ind.relative_volume(df["volume"], 20), name="Rel Vol", line=dict(width=1)),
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
    fig.update_layout(
        title=title or f"{symbol} — {tf} chart (generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)",
        xaxis_rangeslider_visible=False,
        height=300 + 180 * (len(panes) + 1),
        margin=dict(l=40, r=40, t=60, b=30),
        legend=dict(orientation="h", yanchor="bottom", y=1.01),
        template="plotly_dark",
    )
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])] if tf in ("1d", "1wk", "1mo") else {})
    return fig


def save_chart(fig, symbol: str, timeframe: str = "chart") -> str:
    """Write figure to an HTML file; returns the absolute path."""
    config.CHART_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in f"{symbol}_{timeframe}" if ch.isalnum() or ch in "-_")
    path = config.CHART_DIR / f"{safe}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.html"
    fig.write_html(str(path), include_plotlyjs="cdn", full_html=True)
    return str(path)