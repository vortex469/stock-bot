"""v0.8 read-only PortfolioDB helpers (contract §1) on the §4 fixture."""
import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI


@pytest.fixture
def db(tmp_path):
    return F.build(tmp_path)


def test_holdings_on_as_of_matches_hand_holdings(db):
    h = db.holdings_on("2026-06-30")
    assert sorted(h) == list(F.SYMBOLS)
    for sym, shares, cost, avg, first, _qt in F.HOLDINGS:
        assert h[sym]["shares"] == shares and h[sym]["total_cost"] == pytest.approx(cost)
        assert h[sym]["avg_cost"] == pytest.approx(avg) and h[sym]["first_date"] == first


def test_holdings_on_earlier_date(db):
    h = db.holdings_on("2026-02-09")
    assert sorted(h) == ["FXA", "FXE1", "FXE2"]            # FXB bought 02-10
    assert h["FXA"]["shares"] == 100 and h["FXE2"]["shares"] == 300
    assert db.holdings_on("2025-12-31") == {}


def test_share_series_daily(db):
    s = db.share_series("2026-02-27", "2026-03-03")
    assert s["FXE2"] == {"2026-02-27": 300.0, "2026-02-28": 300.0, "2026-03-01": 300.0,
                         "2026-03-02": 400.0, "2026-03-03": 400.0}
    assert s["FXA"]["2026-03-03"] == 100.0
    with pytest.raises(ValueError):
        db.share_series("2026-03-03", "2026-02-27")


def test_income_events_match_ttm_recorded(db):
    ev = db.income_events("2025-07-01", "2026-06-30")
    assert [(e["symbol"], e["ex_date"], e["dist_type"], e["cash"], e["kind"]) for e in ev] == [
        ("FXE2", "2026-02-27", "unknown", 60.0, "dividend_cash"),
        ("FXE2", "2026-03-06", "return_of_capital", 100.0, "dividend_cash"),
        ("FXE1", "2026-03-20", "dividend", 100.0, "dividend_cash"),
        ("FXE1", "2026-06-19", "return_of_capital", 100.0, "dividend_cash")]
    snap = F.hand_snapshot(db)
    ttm = PI.income(snap)["ttm_recorded"]
    assert sum(e["cash"] for e in ev) == ttm["total"]
    assert sum(e["cash"] for e in ev if e["dist_type"] == "return_of_capital") == \
        ttm["return_of_capital"]


def test_income_events_unpaired_distribution_uses_shares_on_ex_date(db):
    db.add_distribution("FXE1", "2026-04-17", 0.10, dist_type="unknown", source="t")
    ev = [e for e in db.income_events("2026-04-17", "2026-04-17")]
    assert ev == [{"symbol": "FXE1", "ex_date": "2026-04-17", "dist_type": "unknown",
                   "amount_per_share": 0.10, "shares": 200.0, "cash": pytest.approx(20.0),
                   "kind": "distribution"}]


def test_opening_balance_info(db, tmp_path):
    assert db.opening_balance_info() == {"present": True, "date": "2026-01-02", "batches": 1}
    assert db.opening_balance_info(as_of="2025-12-31")["date"] is None
    from stocklens.portfolio import PortfolioDB
    empty = PortfolioDB(tmp_path / "empty.db")
    assert empty.opening_balance_info() == {"present": False, "date": None, "batches": 0}


def test_helpers_never_write(db):
    import hashlib
    from pathlib import Path
    before = hashlib.sha256(Path(db.path).read_bytes()).hexdigest()
    db.holdings_on("2026-06-30")
    db.share_series("2026-01-01", "2026-06-30")
    db.income_events("2025-01-01", "2026-06-30")
    db.opening_balance_info()
    assert hashlib.sha256(Path(db.path).read_bytes()).hexdigest() == before
