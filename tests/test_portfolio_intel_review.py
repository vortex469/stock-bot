"""Regression tests for the v0.8 independent review (docs/reviews/v0.8-review.md).

V1 stock splits on the provider's split-adjusted basis, V2 same-flows when a
sale exceeds the replayed SPY position, V3 opening balance after as_of (P5).
Synthetic ledgers in tmp_path + an injected fetch (no network).
"""
from __future__ import annotations

import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI
from stocklens.portfolio import PortfolioDB

AS_OF = "2026-06-30"
QTIME = "2026-06-30T20:00:00+00:00"


class Fetch:
    def __init__(self, hist, prices, pkgs=None, qtime=QTIME):
        self.hist, self.prices, self.pkgs, self.qtime = hist, prices, pkgs or {}, qtime

    def quote(self, s):
        p = self.prices.get(s)
        return None if p is None else {"symbol": s, "last_price": p, "source": "yahoo",
                                       "fetched_at_utc": self.qtime}

    def package(self, s):
        return self.pkgs.get(s) or {"symbol": s, "quote_type": "equity",
                                    "profile": {"sector": "Technology"},
                                    "dividends": {"distributions": [], "frequency": None},
                                    "score": None}

    def history(self, s, a, b):
        return self.hist.get(s)


def flat(px, steps=()):
    out = {}
    for d in F.bdays("2025-01-01", AS_OF):
        p = px
        for frm, v in steps:
            if d >= frm:
                p = v
        out[d] = p
    return out


def H(closes, dists=None):
    return {"close": closes, "adj_close": closes, "distributions": dists or {},
            "source": "yahoo:history"}


# --------------------------------------------------------------------- V1 --- #
@pytest.fixture
def split_db(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    db.add_transaction("XS", "BUY", quantity=100, price=100.0, date="2026-01-05")
    db.apply_split("XS", 2, "2026-03-02")
    return db


def test_v1_flat_price_through_split_is_zero_return(split_db):
    # provider closes are split-adjusted: 100 pre-split = 50 adjusted, flat
    hist = {"XS": H(flat(50.0)), "SPY": H(flat(500.0))}
    p = PI.portfolio_intelligence(db=split_db, as_of=AS_OF, sections=["performance"],
                                  fetch=Fetch(hist, {"XS": 50.0, "SPY": 500.0}))
    perf = p["performance"]
    assert perf["portfolio"]["twr_pct"] == 0.0
    assert perf["portfolio"]["dollar_gain"] == 0.0
    assert set(perf["series"]["portfolio_index"]) == {100.0}      # no jump on the split date


def test_v1_real_move_through_split_is_measured(split_db):
    # adjusted 50 -> 60 after the split: +20%, whatever the ledger basis
    hist = {"XS": H(flat(50.0, steps=[("2026-04-01", 60.0)])), "SPY": H(flat(500.0))}
    p = PI.portfolio_intelligence(db=split_db, as_of=AS_OF, sections=["performance"],
                                  fetch=Fetch(hist, {"XS": 60.0, "SPY": 500.0}))
    assert p["performance"]["portfolio"]["twr_pct"] == pytest.approx(20.0, abs=1e-6)
    assert p["performance"]["portfolio"]["dollar_gain"] == 2000.0


def test_v1_distributions_before_split_count_cash_actually_paid(split_db):
    # $1.00 paid on 100 pre-split shares = $0.50 adjusted × 200 adjusted shares
    dists = {"2026-02-16": 0.5, "2026-03-16": 0.5, "2026-06-15": 0.5}
    hist = {"XS": H(flat(50.0), dists), "SPY": H(flat(500.0))}
    pkg = {"XS": {"symbol": "XS", "quote_type": "equity", "profile": {"sector": "Technology"},
                  "dividends": {"distributions": [{"ex_date": d, "amount": a} for d, a in dists.items()],
                                "frequency": "quarterly", "variable_distributions": False}}}
    p = PI.portfolio_intelligence(db=split_db, as_of=AS_OF, sections=["income", "performance"],
                                  fetch=Fetch(hist, {"XS": 50.0, "SPY": 500.0}, pkgs=pkg))
    assert p["income"]["by_holding"][0]["ttm_market"] == 300.0
    assert p["performance"]["portfolio"]["distributions_received"] == 300.0


def test_v1_split_factor_helpers():
    txs = [{"symbol": "XS", "tx_type": "BUY", "date": "2026-01-05", "quantity": 100, "price": 1,
            "fees": 0, "id": 1},
           {"symbol": "XS", "tx_type": "SPLIT", "date": "2026-03-02", "quantity": 2, "price": 0,
            "fees": 0, "id": 2},
           {"symbol": "XS", "tx_type": "SPLIT", "date": "2026-05-01", "quantity": 3, "price": 0,
            "fees": 0, "id": 3}]
    assert PI.split_factor(txs, "XS", "2026-02-27") == 6.0
    assert PI.split_factor(txs, "XS", "2026-03-02") == 3.0     # the split day is post-split
    assert PI.split_factor(txs, "XS", "2026-05-01") == 1.0
    assert PI.split_factor(txs, "OTHER", "2026-01-01") == 1.0


# --------------------------------------------------------------------- V2 --- #
def _sameflows(tmp_path, spy):
    db = PortfolioDB(tmp_path / "p.db")
    db.add_transaction("XA", "BUY", quantity=100, price=100.0, date="2026-01-05")
    db.add_transaction("XB", "BUY", quantity=10, price=100.0, date="2026-01-05")
    db.add_transaction("XA", "SELL", quantity=100, price=200.0, date="2026-04-01")
    hist = {"XA": H(flat(100.0, steps=[("2026-03-02", 200.0)])), "XB": H(flat(100.0)),
            "SPY": H(spy)}
    return PI.portfolio_intelligence(db=db, as_of=AS_OF, sections=["performance"],
                                     fetch=Fetch(hist, {"XA": 200.0, "XB": 100.0,
                                                        "SPY": spy[max(spy)]}))["performance"]


def test_v2_oversized_sale_with_flat_spy_is_zero_gain(tmp_path):
    perf = _sameflows(tmp_path, flat(500.0))
    b = perf["benchmark"]
    assert b["same_flows_value"] == 0.0 and b["same_flows_gain"] == 0.0   # was 9,000
    assert any(n.startswith("same-flows SPY: a sale exceeded") for n in perf["notes"])


def test_v2_oversized_sale_gain_is_spy_move_only(tmp_path):
    # SPY 500 -> 550 before the sale: 11,000 bought 22 SPY, worth 12,100 at the
    # sale; the sale withdraws all of it -> gain 1,100 (the SPY move), value 0
    perf = _sameflows(tmp_path, flat(500.0, steps=[("2026-03-02", 550.0)]))
    b = perf["benchmark"]
    assert b["same_flows_value"] == 0.0
    assert b["same_flows_gain"] == pytest.approx(1100.0, abs=0.01)


# --------------------------------------------------------------------- V3 --- #
def _ob_db(tmp_path, opening_date):
    db = PortfolioDB(tmp_path / "p.db")
    db.add_transaction("XA", "BUY", quantity=10, price=100.0, date="2026-01-05")
    csv = tmp_path / "pos.csv"
    csv.write_text(F.POSITIONS_CSV)
    db.import_csv(csv, opening_date=opening_date, source="t")
    return db


def _ob_perf(db, as_of):
    fetch = Fetch({"XA": H(flat(100.0)), "SPY": H(flat(500.0))}, {"XA": 100.0, "SPY": 500.0},
                  qtime=f"{as_of}T20:00:00+00:00")
    return PI.portfolio_intelligence(db=db, as_of=as_of, sections=["performance"], fetch=fetch)


def test_v3_opening_balance_after_as_of_changes_nothing(tmp_path):
    db = _ob_db(tmp_path, "2026-05-01")
    info = db.opening_balance_info(as_of="2026-03-31")
    assert info == {"present": False, "date": None, "batches": 0}
    p = _ob_perf(db, "2026-03-31")
    assert p["performance"]["history_limited"] is False
    assert p["limitations"] == [] or not any("opening-balance" in x for x in p["limitations"])
    assert not any("None" in x for x in p["limitations"])


def test_v3_opening_balance_on_or_before_as_of_is_reported_with_its_date(tmp_path):
    db = _ob_db(tmp_path, "2026-05-01")
    info = db.opening_balance_info(as_of="2026-06-30")
    assert info["present"] is True and info["date"] == "2026-05-01" and info["batches"] == 1
    p = _ob_perf(db, "2026-06-30")
    assert p["performance"]["history_limited"] is True
    assert p["limitations"][0] == PI.opening_balance_limitation("2026-05-01")
