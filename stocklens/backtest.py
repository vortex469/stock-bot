"""Historical backtesting of simple deterministic strategies on daily data.

Supported strategies:
  sma_cross     — go long when SMA(fast) crosses above SMA(slow), flat below.
  rsi_reversion — go long when RSI < buy_threshold, exit when RSI > sell_threshold.

Execution model:
- Signals are computed on bar t's CLOSE and filled at bar t+1's OPEN (no
  same-close fills). A position held from open t earns open->close of bar t,
  then close->next-open overnight. A signal on the final bar has no next open
  and is reported as pending, not executed.
- Costs default to DEFAULT_COMMISSION_BPS + DEFAULT_SLIPPAGE_BPS per side,
  charged on every fill (pass 0 explicitly for a frictionless run).
- Trades still open at the end are reported separately (``open_trades``,
  marked to the last close) and excluded from ``num_trades``/``win_rate_pct``.

Honest limitations (stated in every report):
- Long-only, no borrow costs, no taxes, fills assume the open is tradable.
- Uses auto-adjusted prices from yfinance (and today's symbol list, so
  survivorship bias applies); a research aid, not a prediction and not
  investment advice.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

#: Default per-side costs in basis points (1 bp = 0.01%), charged per fill.
DEFAULT_COMMISSION_BPS = 1.0
DEFAULT_SLIPPAGE_BPS = 5.0


@dataclass
class BacktestResult:
    symbol: str
    strategy: str
    params: dict
    start: str
    end: str
    bars: int
    total_return_pct: float | None = None
    benchmark_return_pct: float | None = None
    cagr_pct: float | None = None
    max_drawdown_pct: float | None = None
    sharpe: float | None = None
    num_trades: int = 0                      # closed trades only
    win_rate_pct: float | None = None        # over closed trades only
    exposure_pct: float | None = None
    equity_curve: pd.Series | None = field(default=None, repr=False)
    trades: list[dict] = field(default_factory=list)       # closed
    num_open_trades: int = 0
    open_trades: list[dict] = field(default_factory=list)  # still open at end
    pending_signal: str | None = None   # signal on the last bar, not filled
    notes: str = ""


def run_backtest(
    df: pd.DataFrame,
    strategy: str = "sma_cross",
    symbol: str = "",
    fast: int = 50,
    slow: int = 200,
    buy_threshold: float = 30.0,
    sell_threshold: float = 70.0,
    commission_bps: float = DEFAULT_COMMISSION_BPS,
    slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
) -> BacktestResult:
    """Run a backtest on an OHLCV DataFrame (daily bars recommended).

    Requires ``open`` and ``close`` columns. Signal at close t -> fill at
    open t+1. A missing/non-positive open is replaced by the previous close
    (known at the time, so no look-ahead) and counted in ``notes``.
    """
    from .indicators import rsi, sma

    if "open" not in df.columns or "close" not in df.columns:
        raise ValueError("backtest needs 'open' and 'close' columns (next-open fills)")
    if commission_bps < 0 or slippage_bps < 0:
        raise ValueError("commission_bps and slippage_bps must be >= 0")
    close = df["close"].astype(float)
    raw_open = df["open"].astype(float)
    bad_open = raw_open.isna() | (raw_open <= 0)
    open_ = raw_open.where(~bad_open, close.shift(1))
    open_ = open_.fillna(close)  # only the very first bar can still be NaN
    open_substituted = int(bad_open.sum())
    if strategy == "sma_cross":
        if fast >= slow:
            raise ValueError("sma_cross requires fast < slow")
        f, s = sma(close, fast), sma(close, slow)
        position = (f > s).astype(float)
        # only act after both MAs exist
        position[f.isna() | s.isna()] = 0.0
    elif strategy == "rsi_reversion":
        r = rsi(close, 14)
        position = pd.Series(np.nan, index=close.index)
        pos = 0.0
        vals = []
        for i in range(len(close)):
            rv = r.iloc[i]
            if rv == rv:  # not NaN
                if pos == 0.0 and rv < buy_threshold:
                    pos = 1.0
                elif pos == 1.0 and rv > sell_threshold:
                    pos = 0.0
            vals.append(pos)
        position = pd.Series(vals, index=close.index)
    else:
        raise ValueError(f"Unknown strategy '{strategy}'. Use 'sma_cross' or 'rsi_reversion'.")

    cost = (commission_bps + slippage_bps) / 10_000.0
    # held[t]: position from open t to open t+1, decided at close t-1.
    held = position.shift(1).fillna(0.0)
    held_prev = held.shift(1).fillna(0.0)          # held through close t-1 -> open t
    overnight = (open_ / close.shift(1) - 1.0).fillna(0.0)
    intraday = close / open_ - 1.0
    fills = (held - held_prev).abs()                 # 1.0 on each entry/exit fill
    strat_ret = ((1.0 + held_prev * overnight) * (1.0 + held * intraday) - 1.0
                 - fills * cost)
    equity = (1.0 + strat_ret).cumprod()

    ret = close.pct_change().fillna(0.0)
    bench = (1.0 + ret).cumprod()
    years = max((close.index[-1] - close.index[0]).days / 365.25, 1e-9)
    total = float(equity.iloc[-1] - 1.0) * 100
    bench_total = float(bench.iloc[-1] - 1.0) * 100
    cagr = (float(equity.iloc[-1]) ** (1 / years) - 1) * 100 if equity.iloc[-1] > 0 else None
    roll_max = equity.cummax()
    dd = float(((equity - roll_max) / roll_max).min() * 100)
    std = float(strat_ret.std())
    sharpe = float(strat_ret.mean() / std * np.sqrt(252)) if std > 0 else None

    def _net(entry: float, exit_: float) -> float:
        return round((exit_ * (1 - cost)) / (entry * (1 + cost)) * 100 - 100, 2)

    # Trades from fills: entry/exit at the OPEN of the bar the fill happens on.
    trades: list[dict] = []
    entry_px = entry_ts = signal_ts = None
    idx = list(close.index)
    for i, ts in enumerate(idx):
        chg = held.iloc[i] - held_prev.iloc[i]
        if chg > 0.5 and entry_px is None:
            entry_px, entry_ts = float(open_.iloc[i]), ts
            signal_ts = idx[i - 1] if i > 0 else ts
        elif chg < -0.5 and entry_px is not None:
            exit_px = float(open_.iloc[i])
            trades.append({
                "signal": signal_ts.isoformat(),
                "entry": entry_ts.isoformat(),
                "exit": ts.isoformat(),
                "entry_price": round(entry_px, 4),
                "exit_price": round(exit_px, 4),
                "return_pct": round((exit_px / entry_px - 1) * 100, 2),
                "return_net_pct": _net(entry_px, exit_px),
            })
            entry_px = None
    open_trades: list[dict] = []
    if entry_px is not None:
        mark = float(close.iloc[-1])
        open_trades.append({
            "signal": signal_ts.isoformat(),
            "entry": entry_ts.isoformat(),
            "entry_price": round(entry_px, 4),
            "mark_date": idx[-1].isoformat(),
            "mark_price": round(mark, 4),
            "unrealized_return_pct": round((mark / entry_px - 1) * 100, 2),
            "unrealized_net_pct": _net(entry_px, mark),
        })
    pending = None
    if len(position) >= 2 and position.iloc[-1] != held.iloc[-1]:
        pending = ("buy" if position.iloc[-1] > held.iloc[-1] else "sell") + \
            f" signal at close {idx[-1].isoformat()} — no next open, not executed"

    wins = [t for t in trades if t["return_net_pct"] > 0]
    exposure = float((held > 0).mean() * 100)
    notes = (
        "Long-only; signals at close t filled at open t+1; costs "
        f"{commission_bps:g} bps commission + {slippage_bps:g} bps slippage per "
        "fill. num_trades/win_rate cover closed trades only (wins judged net of "
        "costs); open positions are in open_trades, marked to the last close. "
        "Historical simulation — not a prediction."
    )
    if open_substituted:
        notes += (f" {open_substituted} bar(s) had no valid open; the previous "
                  "close was used as the fill price.")

    return BacktestResult(
        symbol=symbol,
        strategy=strategy,
        params={"fast": fast, "slow": slow, "buy_threshold": buy_threshold,
                "sell_threshold": sell_threshold, "commission_bps": commission_bps,
                "slippage_bps": slippage_bps} if strategy == "sma_cross" else
               {"buy_threshold": buy_threshold, "sell_threshold": sell_threshold,
                "commission_bps": commission_bps, "slippage_bps": slippage_bps},
        start=close.index[0].isoformat(),
        end=close.index[-1].isoformat(),
        bars=int(len(close)),
        total_return_pct=round(total, 2),
        benchmark_return_pct=round(bench_total, 2),
        cagr_pct=round(cagr, 2) if cagr is not None else None,
        max_drawdown_pct=round(dd, 2),
        sharpe=round(sharpe, 2) if sharpe is not None else None,
        num_trades=len(trades),
        win_rate_pct=round(len(wins) / len(trades) * 100, 1) if trades else None,
        exposure_pct=round(exposure, 1),
        equity_curve=equity,
        trades=trades,
        num_open_trades=len(open_trades),
        open_trades=open_trades,
        pending_signal=pending,
        notes=notes,
    )