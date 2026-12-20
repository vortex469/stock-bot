"""Hand-computed tests for stocklens.portfolio.PortfolioDB.

All math below is derived by hand in the comments; no network access.
Every test uses a tmp_path database — never the real data dir.
"""
from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from stocklens.portfolio import PortfolioDB


@pytest.fixture()
def db(tmp_path):
    return PortfolioDB(str(tmp_path / "pf.db"))


# --------------------------------------------------------------------------- #
# schema / persistence
# --------------------------------------------------------------------------- #
def test_init_schema_idempotent(db):
    db.init_schema()
    db.init_schema()  # must not raise
    with sqlite3.connect(db.path) as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"transactions", "distributions"} <= tables


def test_persistence_across_reopen(tmp_path):
    path = str(tmp_path / "pf.db")
    d1 = PortfolioDB(path)
    d1.add_transaction("aapl", "BUY", quantity=2, price=50.0, date="2024-01-02")
    d1.record_dividend("AAPL", "2024-06-14", 1.5)
    d2 = PortfolioDB(path)  # reopen same file
    p = d2.positions()
    assert p["AAPL"]["shares"] == 2.0
    assert p["AAPL"]["dividends_received"] == pytest.approx(3.0)
    assert len(d2.trades("AAPL")) == 2


# --------------------------------------------------------------------------- #
# fractional BUY/SELL average-cost math (hand-computed)
# --------------------------------------------------------------------------- #
def test_fractional_avg_cost_buy_sell(db):
    # BUY 1.5 @ 100 fee 2  -> basis 1.5*100 + 2 = 152
    # BUY 0.5 @ 120 fee 0  -> basis 60 ; total 212, shares 2.0, avg 106.0
    # SELL 1.0 @ 130 fee 1 -> proceeds 129 ; realized = 129 - 1.0*106 = 23
    # remaining: 1.0 sh, total_cost 106, avg 106
    db.add_transaction("AAPL", "BUY", quantity=1.5, price=100.0, fees=2.0, date="2024-01-02")
    db.add_transaction("AAPL", "BUY", quantity=0.5, price=120.0, date="2024-02-02")
    db.add_transaction("AAPL", "SELL", quantity=1.0, price=130.0, fees=1.0, date="2024-03-02")
    p = db.positions()["AAPL"]
    assert p["shares"] == pytest.approx(1.0)
    assert p["avg_cost"] == pytest.approx(106.0)
    assert p["total_cost"] == pytest.approx(106.0)
    assert p["realized_pnl"] == pytest.approx(23.0)
    assert db.realized_pnl("AAPL") == pytest.approx(23.0)


def test_oversell_raises(db):
    db.add_transaction("MSFT", "BUY", quantity=2, price=100.0, date="2024-01-02")
    with pytest.raises(ValueError, match="oversell"):
        db.add_transaction("MSFT", "SELL", quantity=3, price=110.0, date="2024-02-02")
    # exact sell-down is allowed
    db.add_transaction("MSFT", "SELL", quantity=2, price=110.0, date="2024-02-02")
    with pytest.raises(ValueError, match="oversell"):
        db.add_transaction("MSFT", "SELL", quantity=0.5, price=110.0, date="2024-03-02")


def test_fees_affect_basis(db):
    db.add_transaction("VOO", "BUY", quantity=1, price=100.0, fees=5.0, date="2024-01-02")
    p = db.positions()["VOO"]
    assert p["avg_cost"] == pytest.approx(105.0)   # (100 + 5) / 1
    assert p["total_cost"] == pytest.approx(105.0)
    # sell fee nets from proceeds: SELL 1 @ 110 fee 5 -> realized = 105 - 105 = 0
    db.add_transaction("VOO", "SELL", quantity=1, price=110.0, fees=5.0, date="2024-02-02")
    assert db.realized_pnl("VOO") == pytest.approx(0.0)


# --------------------------------------------------------------------------- #
# dividends / return of capital
# --------------------------------------------------------------------------- #
def test_dividends_accumulate_and_totals(db):
    # BUY 2 @ 50 -> invested 100. Dividend 1.50/share ex 2024-06-14 -> $3.00 cash
    db.add_transaction("AAPL", "BUY", quantity=2, price=50.0, date="2024-01-02")
    db.record_dividend("AAPL", "2024-06-14", 1.5)
    p = db.positions()["AAPL"]
    assert p["dividends_received"] == pytest.approx(3.0)
    assert p["roc_received"] == pytest.approx(0.0)
    # DIVIDEND transaction row exists with amount = total cash
    divs = db.dividends("AAPL")
    assert len(divs) == 1
    assert divs[0]["amount"] == pytest.approx(3.0)
    assert divs[0]["tx_type"] == "DIVIDEND"
    # totals() itself carries no prices -> market components are None
    t = db.totals()
    assert t["invested"] == pytest.approx(100.0)
    assert t["market_value"] is None
    # positions with explicit price map: mv=120, total_return=(120+0+3-100)/100 = 0.23
    pos = db.positions(price_map={"AAPL": 60.0})
    assert pos["AAPL"]["market_value"] == pytest.approx(120.0)
    assert pos["AAPL"]["total_return"] == pytest.approx(0.23)
    assert pos["AAPL"]["total_return_pct"] == pytest.approx(23.0)
    assert pos["AAPL"]["total_pnl"] == pytest.approx(23.0)  # 120 + 3 - 100


def test_totals_without_price_map_has_none_components(db):
    db.add_transaction("AAPL", "BUY", quantity=2, price=50.0, date="2024-01-02")
    t = db.totals()
    assert t["invested"] == pytest.approx(100.0)
    assert t["market_value"] is None
    assert t["unrealized_pnl"] is None
    assert t["total_return"] is None
    assert t["total_return_pct"] is None
    p = db.positions()["AAPL"]
    assert p["market_value"] is None
    assert p["unrealized_pnl"] is None
    assert p["total_pnl"] is None
    assert p["total_return"] is None
    # partial price map: one priced, one not -> totals market components None
    db.add_transaction("MSFT", "BUY", quantity=1, price=300.0, date="2024-01-03")
    pos = db.positions(price_map={"AAPL": 60.0})
    assert pos["AAPL"]["market_value"] == pytest.approx(120.0)
    assert pos["MSFT"]["market_value"] is None
    t2 = db.totals()
    assert t2["market_value"] is None  # totals() has no prices -> all None


def test_roc_vs_dividend_counted_separately(db):
    db.add_transaction("JNJ", "BUY", quantity=2, price=100.0, date="2024-01-02")
    db.record_dividend("JNJ", "2024-03-15", 1.20, dist_type="dividend", source="company")
    db.add_distribution("JNJ", "2024-09-15", 0.50, dist_type="return_of_capital", source="estimate")
    p = db.positions()["JNJ"]
    assert p["dividends_received"] == pytest.approx(2.40)   # 1.20 * 2 sh
    assert p["roc_received"] == pytest.approx(1.00)         # 0.50 * 2 sh
    assert p["income_yield_pct"] == pytest.approx((2.40 + 1.00) / 200.0 * 100.0)  # 1.7%
    t = db.totals()
    assert t["dividends_total"] == pytest.approx(2.40)
    assert t["roc_total"] == pytest.approx(1.00)


def test_income_yield_annualized_flag(db):
    db.add_transaction("XOM", "BUY", quantity=10, price=100.0, date="2024-01-01")
    db.record_dividend("XOM", "2024-06-15", 4.0)  # $40 on $1000 -> 4.0%
    plain = db.positions()["XOM"]["income_yield_pct"]
    ann = db.positions(annualize_income=True)["XOM"]["income_yield_pct"]
    today = date.today()
    years = (today - date(2024, 1, 1)).days / 365.25
    assert plain == pytest.approx(4.0)
    assert ann == pytest.approx(4.0 / years)
    assert ann < plain  # holding period > 1 year shrinks the annualized rate


# --------------------------------------------------------------------------- #
# splits
# --------------------------------------------------------------------------- #
def test_split_adjusts_shares_and_cost(db):
    # BUY 2 @ 60 -> cost 120, avg 60. 2:1 split -> 4 sh, total_cost UNCHANGED
    # at 120 (a split is not a cash flow), avg 30.
    # (v0.2 audit fix: the replay used to divide total_cost by the ratio too,
    # understating avg_cost by ratio^2 and overstating total_return.)
    db.add_transaction("TSLA", "BUY", quantity=2, price=60.0, date="2024-01-02")
    db.apply_split("TSLA", 2.0, "2024-08-01")
    p = db.positions()["TSLA"]
    assert p["shares"] == pytest.approx(4.0)
    assert p["avg_cost"] == pytest.approx(30.0)
    assert p["total_cost"] == pytest.approx(120.0)
    # SELL 1 @ 20 -> realized = 20 - 30 = -10
    db.add_transaction("TSLA", "SELL", quantity=1, price=20.0, date="2024-09-01")
    assert db.realized_pnl("TSLA") == pytest.approx(-10.0)
    # SPLIT row stored with ratio in quantity, price 0
    splits = [t for t in db.trades("TSLA") if t["tx_type"] == "SPLIT"]
    assert len(splits) == 1
    assert splits[0]["quantity"] == 2.0 and splits[0]["price"] == 0.0


# --------------------------------------------------------------------------- #
# dedupe
# --------------------------------------------------------------------------- #
def test_record_dividend_dedupes(db):
    db.add_transaction("PG", "BUY", quantity=10, price=50.0, date="2024-01-02")
    assert db.record_dividend("PG", "2024-05-10", 0.90) is not None
    assert db.record_dividend("PG", "2024-05-10", 0.90) is None  # duplicate
    assert len(db.distributions("PG")) == 1
    assert len(db.dividends("PG")) == 1  # no duplicate cash row either
    assert db.positions()["PG"]["dividends_received"] == pytest.approx(9.0)


def test_import_dividend_history_dedupes(db):
    import pandas as pd

    s = pd.Series(
        [0.25, 0.25, 0.30],
        index=pd.to_datetime(["2024-03-01", "2024-06-01", "2024-09-01"]),
    )
    n1 = db.import_dividend_history("KO", s, dist_type="dividend", source="yfinance")
    assert n1 == 3
    n2 = db.import_dividend_history("KO", s, dist_type="dividend", source="yfinance")
    assert n2 == 0  # all duplicates
    hist = db.distribution_history("KO")
    assert [h["ex_date"] for h in hist] == ["2024-03-01", "2024-06-01", "2024-09-01"]
    assert all(h["dist_type"] == "dividend" and h["source"] == "yfinance" for h in hist)
    # import with lists also works; NaN amounts skipped
    n3 = db.import_dividend_history("KO", ["2024-12-01"], [float("nan")])
    assert n3 == 0
    assert len(db.distribution_history("KO")) == 3


# --------------------------------------------------------------------------- #
# read APIs
# --------------------------------------------------------------------------- #
def test_trades_dividends_distributions_queries(db):
    db.add_transaction("aapl", "BUY", quantity=1, price=100.0, date="2024-01-02")
    db.add_transaction("MSFT", "BUY", quantity=1, price=300.0, date="2024-02-02")
    db.record_dividend("AAPL", "2024-06-14", 1.0)
    db.record_dividend("AAPL", "2023-06-14", 0.9)   # before the first BUY: history only
    assert db.trades("AAPL")[0]["symbol"] == "AAPL"          # uppercased/stripped
    assert len(db.trades()) == 3  # 2 BUYs + 1 DIVIDEND cash row (none held on 2023-06-14)
    assert len(db.dividends("AAPL")) == 1
    assert len(db.dividends("AAPL", year=2024)) == 1
    assert len(db.distributions()) == 2
    assert [d["ex_date"] for d in db.distribution_history("AAPL")] == \
        ["2023-06-14", "2024-06-14"]  # sorted by ex_date


# --------------------------------------------------------------------------- #
# validation errors
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kwargs,match", [
    (dict(quantity=-1, price=10.0), "quantity"),          # negative qty
    (dict(quantity=0, price=10.0), "quantity"),           # zero qty
    (dict(quantity=1, price=-5.0), "price"),              # negative price
    (dict(price=10.0), "quantity"),                       # missing quantity
    (dict(quantity=1), "price"),                          # missing price
])
def test_buy_validation_errors(db, kwargs, match):
    with pytest.raises(ValueError, match=match):
        db.add_transaction("AAA", "BUY", date="2024-01-02", **kwargs)


def test_bad_tx_type_and_date(db):
    with pytest.raises(ValueError):
        db.add_transaction("AAA", "HOLD", quantity=1, price=1.0, date="2024-01-02")
    with pytest.raises(ValueError):
        db.add_transaction("AAA", "BUY", quantity=1, price=1.0, date="not-a-date")
    with pytest.raises(ValueError):
        db.add_transaction("AAA", "BUY", quantity=1, price=1.0, date=None)
    with pytest.raises(ValueError):
        db.add_distribution("AAA", "2024-13-45", 1.0)  # invalid calendar date
    with pytest.raises(ValueError):
        db.add_distribution("AAA", "2024-01-02", 1.0, dist_type="bonus")
    with pytest.raises(ValueError):
        db.add_transaction("", "BUY", quantity=1, price=1.0, date="2024-01-02")
    with pytest.raises(ValueError):
        db.apply_split("AAA", 0, "2024-01-02")


def test_dividend_transaction_requires_amount(db):
    with pytest.raises(ValueError, match="amount"):
        db.add_transaction("AAA", "DIVIDEND", date="2024-01-02")


def test_zero_price_buy_allowed(db):
    # price >= 0 is legal (e.g. gift/share grants)
    db.add_transaction("GIFT", "BUY", quantity=1, price=0.0, date="2024-01-02")
    assert db.positions()["GIFT"]["avg_cost"] == pytest.approx(0.0)