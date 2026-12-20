"""Reinvest Dividend mapping, dividends paid after a full sale, and
``run_import(replaces=...)`` (undo + import as one batch).

All data here is FAKE (made-up tickers and amounts); tmp_path databases."""
import pytest

from stocklens import portfolio_import as pim
from stocklens.portfolio import AFTER_SALE_NOTE, PortfolioDB

HDR = '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"'


def _csv(*rows):
    return "\n".join((HDR,) + rows).encode()


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(str(tmp_path / "pf.db"))


def _run(db, raw, commit=True, **kw):
    p = pim.plan(raw)
    return p, db.run_import(p["ops"], commit=commit, fmt=p["format"], source="test", **kw)


# -- Reinvest Dividend ---------------------------------------------------- #
DRIP = _csv(
    '"01/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","","-$200.00"',
    '"02/06/2026","Reinvest Shares","WXYZ","FAKE ETF","0.25","$20.00","","-$5.00"',
    '"02/06/2026","Reinvest Dividend","WXYZ","FAKE ETF","","","","$5.00"',
    '"03/06/2026","Reinvest Shares","WXYZ","FAKE ETF","0.2","$21.00","","-$4.20"',
    '"03/06/2026","Reinvest Dividend","WXYZ","FAKE ETF","","","","$4.20"',
    '"03/20/2026","Cash Dividend","WXYZ","FAKE ETF","","","","$1.50"',
)


def test_reinvest_dividend_is_income_and_buy_is_cost_each_counted_once(db):
    p, res = _run(db, DRIP)
    assert p["unmapped"] == []
    assert res["errors"] == 0 and res["added"] == 6
    pos = db.positions()["WXYZ"]
    # income = every income row of the file, once
    assert pos["dividends_received"] == pytest.approx(5.00 + 4.20 + 1.50)
    # cost basis = buys incl. the reinvested shares, once (the dividend cash is
    # not added to cost a second time, the BUY is not counted as income)
    assert pos["total_cost"] == pytest.approx(200.00 + 5.00 + 0.2 * 21.00)
    assert pos["shares"] == pytest.approx(10.45)
    notes = {t["note"] for t in db.list_transactions() if t["tx_type"] == "DIVIDEND"}
    assert "Schwab reinvest dividend (reinvested, see Reinvest Shares)" in notes
    # re-import: nothing added, income unchanged
    _, again = _run(db, DRIP, commit=False)
    assert again["added"] == 0
    assert db.positions()["WXYZ"]["dividends_received"] == pytest.approx(10.70)


def test_reinvest_dividend_repeating_a_listed_dividend_is_skipped(db):
    raw = _csv('"01/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","","-$200.00"',
               '"02/06/2026","Qualified Dividend","WXYZ","FAKE ETF","","","","$5.00"',
               '"02/06/2026","Reinvest Dividend","WXYZ","FAKE ETF","","","","$5.00"',
               '"02/06/2026","Reinvest Shares","WXYZ","FAKE ETF","0.25","$20.00","","-$5.00"')
    _, res = _run(db, raw)
    row = next(r for r in res["rows"] if r["source_action"] == "Reinvest Dividend")
    assert row["status"] == "skip" and "same payout" in row["reason"]
    assert db.positions()["WXYZ"]["dividends_received"] == pytest.approx(5.00)


# -- dividend paid after a full sale --------------------------------------- #
AFTER_SALE = _csv(
    '"09/23/2025","Buy","ABCD","FAKE","4","$10.00","","-$40.00"',
    '"09/23/2025","Buy","ABCD","FAKE","1","$10.00","","-$10.00"',
    '"09/25/2025","Sell","ABCD","FAKE","5","$11.00","","$55.00"',
    '"09/26/2025","Cash Dividend","ABCD","FAKE","","","","$0.80"',
)


def test_cash_dividend_paid_after_sale_uses_last_day_held(db):
    _, res = _run(db, AFTER_SALE)
    row = next(r for r in res["rows"] if r["source_action"] == "Cash Dividend")
    assert row["status"] == "add", row
    assert row["date"] == "2025-09-25" and row["note"] == AFTER_SALE_NOTE
    assert row["price"] == pytest.approx(0.80 / 5)          # 5 shares held on 09-25
    div = next(t for t in db.list_transactions() if t["tx_type"] == "DIVIDEND")
    assert div["date"] == "2025-09-25" and div["amount"] == pytest.approx(0.80)
    assert div["note"] == AFTER_SALE_NOTE
    d = db.distributions("ABCD")[0]
    assert d["ex_date"] == "2025-09-25" and d["pay_date"] == "2025-09-26"
    assert d["amount_per_share"] == pytest.approx(0.16)
    pos = db.positions()["ABCD"]
    assert pos["shares"] == 0 and pos["dividends_received"] == pytest.approx(0.80)
    _, again = _run(db, AFTER_SALE, commit=False)
    assert again["added"] == 0                              # re-import dedupes


def test_dividend_long_after_sale_is_still_an_error(db):
    raw = _csv('"01/05/2025","Buy","ABCD","FAKE","5","$10.00","","-$50.00"',
               '"01/06/2025","Sell","ABCD","FAKE","5","$10.00","","$50.00"',
               '"09/26/2025","Cash Dividend","ABCD","FAKE","","","","$0.80"')
    _, res = _run(db, raw, commit=False)
    row = next(r for r in res["rows"] if r["source_action"] == "Cash Dividend")
    assert row["status"] == "error" and "no ABCD shares held" in row["reason"]
