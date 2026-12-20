"""Reinvest Dividend mapping, dividends paid after a full sale, and
``run_import(replaces=...)`` (undo + import as one batch).

All data here is FAKE (made-up tickers and amounts); tmp_path databases."""
import pytest

from stocklens import portfolio_import as pim
from stocklens.portfolio import AFTER_SALE_NOTE, LedgerConflict, PortfolioDB, TransactionNotFound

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


# -- replaces: undo + import as one batch ---------------------------------- #
OPENING = "\n".join([
    '"Positions for account Fake ...999 as of 11:50 AM ET, 2026/12/19",', "",
    '"Symbol","Description","Qty (Quantity)","Price","Cost Basis","Asset Type",',
    '"WXYZ","FAKE ETF","10.45","$20.00","$209.20","ETFs & Closed End Funds",',
]).encode()


def _opening(db):
    p = pim.plan(OPENING, opening_date="2026-12-19")
    return db.run_import(p["ops"], commit=True, fmt=p["format"], source="test")["batch_id"]


def _snapshot(db):
    return ([(t["id"], t["symbol"], t["tx_type"], t["quantity"], t["price"], t["date"])
             for t in db.list_transactions()], db.distributions())


def test_replace_dry_run_writes_nothing(db):
    old = _opening(db)
    before = _snapshot(db)
    _, res = _run(db, DRIP, commit=False, replaces=old)
    assert res["replaced_removed"] == 1 and res["added"] == 6 and res["batch_id"] is None
    assert _snapshot(db) == before
    assert db.import_batches()[0]["undone_at"] is None


def test_replace_is_one_batch_and_one_undo_reverses_both(db):
    old = _opening(db)
    before = _snapshot(db)
    _, res = _run(db, DRIP, replaces=old)
    new = res["batch_id"]
    assert res["replaced_removed"] == 1
    b = {x["batch_id"]: x for x in db.import_batches()}
    assert b[new]["replaces_batch"] == old and b[old]["undone_at"] is not None
    pos = db.positions()["WXYZ"]
    assert pos["shares"] == pytest.approx(10.45)             # not double-counted
    assert pos["total_cost"] == pytest.approx(209.20)
    assert not any(t["note"] == "Schwab opening balance" for t in db.list_transactions())

    u = db.undo_import(new)
    assert u["removed"] == 6 and u["restored"] == 1 and u["restored_batch"] == old
    assert _snapshot(db) == before                           # same rows, same ids
    b = {x["batch_id"]: x for x in db.import_batches()}
    assert b[old]["undone_at"] is None and b[new]["undone_at"] is not None
    with pytest.raises(LedgerConflict, match="already undone"):
        db.undo_import(new)
    db.undo_import(old)                                      # old batch is live again
    assert db.list_transactions() == []


def test_replace_refused_cases_write_nothing(db):
    old = _opening(db)
    before = _snapshot(db)
    with pytest.raises(TransactionNotFound):
        _run(db, DRIP, replaces="nope")
    # an import that adds nothing must not leave the old batch undone
    empty = _csv('"04/04/2026","Journal","","FAKE JOURNAL","","","","-$50.00"')
    with pytest.raises(ValueError, match="adds nothing"):
        _run(db, empty, replaces=old)
    assert _snapshot(db) == before and len(db.import_batches()) == 1
    assert db.import_batches()[0]["undone_at"] is None
    db.undo_import(old)
    with pytest.raises(LedgerConflict, match="already undone"):
        _run(db, DRIP, replaces=old)
    assert db.list_transactions() == []


def test_v2_database_gains_replaces_batch_column_with_rows_kept(tmp_path):
    import sqlite3
    path = tmp_path / "v2.db"
    PortfolioDB(str(path))
    with sqlite3.connect(path) as c:                 # make it look like v2
        c.executescript("""
            DROP TABLE import_batches;
            CREATE TABLE import_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
              format TEXT NOT NULL, rows_added INTEGER NOT NULL, rows_skipped INTEGER NOT NULL,
              source TEXT NOT NULL DEFAULT '', undone_at TEXT);
            INSERT INTO import_batches VALUES ('abc', '2026-12-19', 'schwab_positions', 3, 2, 'web', NULL);
            PRAGMA user_version = 2;""")
    db = PortfolioDB(str(path))
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
    b = db.import_batches()
    assert len(b) == 1 and b[0]["batch_id"] == "abc" and b[0]["replaces_batch"] is None
    PortfolioDB(str(path))                           # idempotent


# -- dry run never migrates the real file ---------------------------------- #
def _make_v2(path):
    import sqlite3
    PortfolioDB(str(path))
    with sqlite3.connect(path) as c:
        c.executescript("""
            DROP TABLE import_batches;
            CREATE TABLE import_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
              format TEXT NOT NULL, rows_added INTEGER NOT NULL, rows_skipped INTEGER NOT NULL,
              source TEXT NOT NULL DEFAULT '', undone_at TEXT);
            PRAGMA user_version = 2;""")


def test_cli_dry_run_previews_on_a_temp_copy_when_migration_pending(tmp_path, capsys):
    import json
    import sqlite3

    from stocklens.cli import main
    path = tmp_path / "v2.db"
    _make_v2(path)
    before = path.read_bytes()
    assert PortfolioDB.pending_migration(path) is True
    csv = tmp_path / "t.csv"
    csv.write_bytes(DRIP)
    rc = main(["portfolio", "import", "--file", str(csv), "--dry-run", "--db", str(path)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["added"] == 6 and "migration is pending" in out["note"]
    assert path.read_bytes() == before                       # not a byte changed
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 2
    # a real import migrates as before
    main(["portfolio", "import", "--file", str(csv), "--db", str(path)])
    capsys.readouterr()
    assert PortfolioDB.pending_migration(path) is False


def test_preview_on_current_schema_uses_the_real_file_and_writes_nothing(tmp_path):
    path = tmp_path / "v3.db"
    PortfolioDB(str(path))
    before = path.read_bytes()
    with PortfolioDB.for_preview(path) as (db, copied):
        assert copied is False
        p = pim.plan(DRIP)
        assert db.run_import(p["ops"], commit=False, fmt=p["format"])["added"] == 6
    assert path.read_bytes() == before


def test_preview_of_a_missing_database_creates_no_file(tmp_path):
    path = tmp_path / "none.db"
    with PortfolioDB.for_preview(path) as (db, copied):
        assert copied is True
    assert not path.exists()


# -- closed positions need no quote ---------------------------------------- #
def test_closed_position_has_zero_market_value_without_a_price(db):
    _run(db, AFTER_SALE)                                  # ABCD bought and fully sold
    db.add_transaction("WXYZ", "BUY", quantity=2, price=10, date="2026-01-05")
    pos = db.positions({"WXYZ": 12.0})                    # no quote for ABCD
    assert pos["ABCD"]["market_value"] == 0.0 and pos["ABCD"]["total_pnl"] is not None
    assert pos["WXYZ"]["market_value"] == pytest.approx(24.0)
    assert db.positions({})["WXYZ"]["market_value"] is None   # open + unpriced: still None
