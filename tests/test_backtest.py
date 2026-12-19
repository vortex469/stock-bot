"""Backtest execution model: next-open fills, default costs, open trades."""
import pandas as pd
import pytest

from stocklens import backtest as B


def _df(opens, closes):
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    return pd.DataFrame({"open": opens, "close": closes, "high": closes,
                         "low": closes, "volume": 1}, index=idx)


def _fake_position(monkeypatch, signal):
    """Drive run_backtest's sma_cross branch with an explicit 0/1 signal."""
    sig = pd.Series(signal, dtype=float)

    def fake_sma(close, n):
        s = pd.Series(sig.values, index=close.index)
        return s if n == 1 else pd.Series(0.5, index=close.index)

    monkeypatch.setattr("stocklens.indicators.sma", fake_sma)


def test_defaults_are_small_nonzero_costs():
    assert B.DEFAULT_COMMISSION_BPS > 0 and B.DEFAULT_SLIPPAGE_BPS > 0
    assert B.DEFAULT_COMMISSION_BPS + B.DEFAULT_SLIPPAGE_BPS <= 20


def test_fill_at_next_open_not_signal_close(monkeypatch):
    # signal on at close of bar 1 -> buy at open of bar 2 (=110, not close 100)
    # signal off at close of bar 3 -> sell at open of bar 4 (=130)
    _fake_position(monkeypatch, [0, 1, 1, 0, 0])
    df = _df(opens=[100, 100, 110, 120, 130], closes=[100, 100, 115, 125, 135])
    res = B.run_backtest(df, fast=1, slow=2, commission_bps=0, slippage_bps=0)
    assert res.num_trades == 1 and res.num_open_trades == 0
    t = res.trades[0]
    assert t["entry"].startswith("2026-01-03") and t["entry_price"] == 110
    assert t["exit"].startswith("2026-01-05") and t["exit_price"] == 130
    assert t["return_pct"] == pytest.approx(18.18, abs=0.01)
    # equity: 110 -> 130 exactly (open-to-open while held), frictionless
    assert res.total_return_pct == pytest.approx((130 / 110 - 1) * 100, abs=0.01)


def test_costs_charged_per_fill(monkeypatch):
    _fake_position(monkeypatch, [0, 1, 1, 0, 0])
    df = _df(opens=[100, 100, 110, 120, 130], closes=[100, 100, 115, 125, 135])
    free = B.run_backtest(df, fast=1, slow=2, commission_bps=0, slippage_bps=0)
    paid = B.run_backtest(df, fast=1, slow=2)  # defaults
    assert paid.total_return_pct < free.total_return_pct
    c = (B.DEFAULT_COMMISSION_BPS + B.DEFAULT_SLIPPAGE_BPS) / 1e4
    assert paid.trades[0]["return_net_pct"] == pytest.approx(
        (130 * (1 - c)) / (110 * (1 + c)) * 100 - 100, abs=0.01)
    assert f"{B.DEFAULT_SLIPPAGE_BPS:g} bps slippage" in paid.notes


def test_open_trade_reported_separately(monkeypatch):
    _fake_position(monkeypatch, [0, 1, 0, 0, 1, 1])
    df = _df(opens=[10, 10, 11, 9, 10, 12], closes=[10, 10, 10, 10, 10, 14])
    res = B.run_backtest(df, fast=1, slow=2, commission_bps=0, slippage_bps=0)
    assert res.num_trades == 1                 # closed only
    assert res.win_rate_pct == 0.0             # 11 -> 9 loss; open trade excluded
    assert res.num_open_trades == 1
    o = res.open_trades[0]
    assert o["entry_price"] == 12 and o["mark_price"] == 14
    assert o["unrealized_return_pct"] == pytest.approx(16.67, abs=0.01)


def test_last_bar_signal_is_pending_not_filled(monkeypatch):
    _fake_position(monkeypatch, [0, 0, 0, 1])
    df = _df(opens=[10, 10, 10, 10], closes=[10, 10, 10, 10])
    res = B.run_backtest(df, fast=1, slow=2)
    assert res.num_trades == 0 and res.num_open_trades == 0
    assert res.pending_signal and res.pending_signal.startswith("buy")
    assert res.total_return_pct == 0.0


def test_missing_open_uses_previous_close(monkeypatch):
    _fake_position(monkeypatch, [0, 1, 1, 0, 0])
    df = _df(opens=[100, 100, float("nan"), 120, 130], closes=[100, 105, 115, 125, 135])
    res = B.run_backtest(df, fast=1, slow=2, commission_bps=0, slippage_bps=0)
    assert res.trades[0]["entry_price"] == 105   # previous close, not a future value
    assert "1 bar(s) had no valid open" in res.notes


def test_requires_open_column_and_nonnegative_costs():
    idx = pd.date_range("2026-01-01", periods=3, freq="D")
    with pytest.raises(ValueError, match="open"):
        B.run_backtest(pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx))
    with pytest.raises(ValueError, match=">= 0"):
        B.run_backtest(_df([1, 1, 1], [1, 1, 1]), commission_bps=-1)


def test_rsi_reversion_runs_on_real_shape():
    import numpy as np
    n = 300
    closes = 100 + np.cumsum(np.sin(np.arange(n) / 5.0) * 2)
    df = _df(opens=list(closes * 0.999), closes=list(closes))
    res = B.run_backtest(df, strategy="rsi_reversion")
    assert res.num_trades + res.num_open_trades >= 1
    for t in res.trades:
        assert t["entry"] < t["exit"]
