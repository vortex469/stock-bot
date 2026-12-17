"""Network smoke tests — run explicitly with: pytest -m network

These hit live public APIs (Yahoo/SEC). They verify the pipeline works
end-to-end but are excluded from the default offline suite.
"""
import pytest

pytestmark = pytest.mark.network


def _df_ok(df):
    assert df is not None and not df.empty
    for col in ("open", "high", "low", "close", "volume"):
        assert col in df.columns
    assert df["close"].notna().all()


def test_fetch_history_daily():
    from stocklens.data import fetch_history

    out = fetch_history("AAPL", "1d", period="3mo")
    _df_ok(out["df"])
    assert out["meta"]["bars"] > 40
    assert out["fetched_at_utc"]


def test_fetch_history_intraday():
    from stocklens.data import fetch_history

    out = fetch_history("AAPL", "1h", period="1mo")
    _df_ok(out["df"])


def test_fetch_history_rejects_bad_timeframe():
    from stocklens.data import DataError, fetch_history

    with pytest.raises(DataError):
        fetch_history("AAPL", "37m")


def test_sec_filings():
    from stocklens.sec import recent_filings

    out = recent_filings("AAPL", count=3)
    assert out, "SEC returned no filings for AAPL"
    assert all(f["form"] and f["url"].startswith("https://www.sec.gov/") for f in out)


def test_chart_builds_and_saves():
    from stocklens.charts import build_chart, save_chart
    from stocklens.data import fetch_history

    hist = fetch_history("AAPL", "1d", period="6mo")
    fig = build_chart(hist["df"], hist["meta"])
    path = save_chart(fig, "AAPL", "1d_test")
    assert path.endswith(".html")
    import os

    assert os.path.getsize(path) > 10_000


def test_screener_live():
    from stocklens.screener import screen

    results = screen(["AAPL", "MSFT"], {"rsi_above": -100})  # rule that always matches
    assert len(results) == 2
    assert all(r.price is not None for r in results)


def test_backtest_live():
    from stocklens.backtest import run_backtest
    from stocklens.data import fetch_history

    df = fetch_history("AAPL", "1d", period="2y")["df"]
    res = run_backtest(df, strategy="sma_cross", symbol="AAPL", fast=20, slow=100)
    assert res.bars > 300
    assert res.total_return_pct is not None
    assert res.max_drawdown_pct <= 0