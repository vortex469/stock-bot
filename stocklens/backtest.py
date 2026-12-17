"""Historical backtesting of simple deterministic strategies on daily data.

Supported strategies:
  sma_cross     — go long when SMA(fast) crosses above SMA(slow), flat below.
  rsi_reversion — go long when RSI < buy_threshold, exit when RSI > sell_threshold.

Honest limitations (stated in every report):
- Long-only, close-to-close execution, no slippage/commissions by default
  (commission_bps and slippage_bps optional), no borrow costs, no taxes.
- Uses auto-adjusted closes from yfinance; results are a research aid, not a
  prediction and not investment advice.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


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
    num_trades: int = 0
    win_rate_pct: float | None = None
    exposure_pct: float | None = None
    equity_curve: pd.Series | None = field(default=None, repr=False)
    trades: list[dict] = field(default_factory=list)
    notes: str = (
        "Long-only, close-based fills; costs excluded unless configured. "
        "Historical simulation — not a prediction."
    )


def run_backtest(
    df: pd.DataFrame,
    strategy: str = "sma_cross",
    symbol: str = "",
    fast: int = 50,
    slow: int = 200,
    buy_threshold: float = 30.0,
    sell_threshold: float = 70.0,
    commission_bps: float = 0.0,
    slippage_bps: float = 0.0,
) -> BacktestResult:
    """Run a backtest on an OHLCV DataFrame (daily closes recommended)."""
    from .indicators import rsi, sma

    close = df["close"].astype(float)
    if strategy == "sma_cross":
        if fast >= slow:
            raise ValueError("sma_cross requires fast < slow")
        f, s = sma(close, fast), sma(close, slow)
        position = (f > s).astype(float)
        # only act after both MAs exist
        position[f.isna() | s.isna()] = 0.0
        signal_changes = position.diff().fillna(0.0)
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
        signal_changes = position.diff().fillna(0.0)
    else:
        raise ValueError(f"Unknown strategy '{strategy}'. Use 'sma_cross' or 'rsi_reversion'.")

    cost = (commission_bps + slippage_bps) / 10_000.0
    ret = close.pct_change().fillna(0.0)
    # position effective from the NEXT bar's return (avoid lookahead)
    strat_ret = position.shift(1).fillna(0.0) * ret - signal_changes.abs() * cost
    equity = (1.0 + strat_ret).cumprod()

    bench = (1.0 + ret).cumprod()
    years = max((close.index[-1] - close.index[0]).days / 365.25, 1e-9)
    total = float(equity.iloc[-1] - 1.0) * 100
    bench_total = float(bench.iloc[-1] - 1.0) * 100
    cagr = (float(equity.iloc[-1]) ** (1 / years) - 1) * 100 if equity.iloc[-1] > 0 else None
    roll_max = equity.cummax()
    dd = float(((equity - roll_max) / roll_max).min() * 100)
    std = float(strat_ret.std())
    sharpe = float(strat_ret.mean() / std * np.sqrt(252)) if std > 0 else None

    # trade list from position changes 0->1 and 1->0
    trades: list[dict] = []
    open_price = None
    open_idx = None
    for ts, chg in signal_changes.items():
        if chg > 0.5 and open_price is None:
            open_price = float(close.loc[ts])
            open_idx = ts
        elif chg < -0.5 and open_price is not None:
            trades.append(
                {
                    "entry": open_idx.isoformat(),
                    "exit": ts.isoformat(),
                    "entry_price": round(open_price, 4),
                    "exit_price": round(float(close.loc[ts]), 4),
                    "return_pct": round((float(close.loc[ts]) / open_price - 1) * 100, 2),
                }
            )
            open_price = None
    wins = [t for t in trades if t["return_pct"] > 0]
    exposure = float((position.shift(1).fillna(0.0) > 0).mean() * 100)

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
    )