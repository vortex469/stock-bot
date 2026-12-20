"""Reinvest Dividend mapping, dividends paid after a full sale, and
``run_import(replaces=...)`` (undo + import as one batch).

All data here is FAKE (made-up tickers and amounts); tmp_path databases."""
import pytest

from stocklens import portfolio_import as pim
from stocklens.portfolio import PortfolioDB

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
