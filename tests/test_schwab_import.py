"""Schwab Positions / Transactions import, preview, confirm and batch undo.

All files here are FAKE: made-up tickers, numbers and account. Every test
uses a tmp_path database."""
import json
import sqlite3

import pytest

from stocklens import portfolio_import as pim
from stocklens.portfolio import SCHEMA_VERSION, LedgerConflict, PortfolioDB, TransactionNotFound

_POS_HEADER = ('"Symbol","Description","Qty (Quantity)","Price","Price Chng $ (Price Change $)",'
               '"Price Chng % (Price Change %)","Mkt Val (Market Value)","Day Chng $ (Day Change $)",'
               '"Day Chng % (Day Change %)","Cost Basis","Gain $ (Gain/Loss $)","Gain % (Gain/Loss %)",'
               '"Reinvest?","Reinvest Capital Gains?","Div Pay Date","P/E Ratio (Price/Earnings Ratio)",'
               '"% of Acct (% of Account)","Cost/Share","Asset Type",')


def _pos_row(sym, desc, qty, cost, asset):
    return (f'"{sym}","{desc}","{qty}","10.00","0.10","1.00%","$1,000.00","$1.00","0.10%",'
            f'"{cost}","$5.00","0.50%","No","N/A","N/A","12.00","10.00%","$9.99","{asset}",')


FAKE_POSITIONS = "\n".join([
    '"Positions for account Fake Account ...999 as of 11:50 AM ET, 2026/12/19",',
    "",
    _POS_HEADER,
    _pos_row("ABCD", "FAKE ALPHA CORP CLASS A", "12.5", "$1,234.50", "Equity"),
    _pos_row("WXYZ", "FAKE DIVIDEND ETF", "40", "$2,000.00", "ETFs & Closed End Funds"),
    _pos_row("QQXX", "FAKE TREASURY MONEY FUND", "100", "$100.00", "Mutual Fund"),
    _pos_row("NOCB", "FAKE NO BASIS INC", "3", "--", "Equity"),
    _pos_row("ABCD 01/15/2027 50.00 C", "CALL FAKE ALPHA", "1", "$50.00", "Option"),
    '"Cash & Cash Investments","--","--","--","--","--","$321.00","$0.00","0%","--","--","--","--","--","--","--","1.00%","--","Cash and Money Market",',
    '"Positions Total","","--","--","--","--","$9,999.00","$9.00","0.09%","$3,334.50","$5.00","0.15%","--","--","--","--","--","--","--",',
]).encode()

FAKE_TRANSACTIONS = "\n".join([
    '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"',
    '"03/20/2026","Qualified Dividend","WXYZ","FAKE DIVIDEND ETF","","","","$12.00"',
    '"03/20/2026","Reinvest Shares","WXYZ","FAKE DIVIDEND ETF","0.5","$24.00","","-$12.00"',
    '"03/01/2026","Bank Interest","","FAKE BANK INT","","","","$0.42"',
    '"02/10/2026 as of 02/09/2026","Sell","ABCD","FAKE ALPHA CORP","2","$110.00","$0.65","$219.35"',
    '"01/15/2026","Buy","WXYZ","FAKE DIVIDEND ETF","20","$25.00","","-$500.00"',
    '"01/05/2026","Buy","ABCD","FAKE ALPHA CORP","10","$100.00","$1.00","-$1,001.00"',
    '"04/01/2026","Return Of Capital","WXYZ","FAKE DIVIDEND ETF","","","","$2.05"',
    '"04/02/2026","Non-Qualified Div","WXYZ","FAKE DIVIDEND ETF","","","","$1.03"',
    '"04/03/2026","Cash Dividend","ABCD","FAKE ALPHA CORP","","","","$4.00"',
    '"04/04/2026","Journal","","FAKE JOURNAL","","","","-$50.00"',
    '"04/05/2026","Bank Interest","","FAKE BANK INT","","","","$0.40"',
    '"Transactions Total","","","","","","","$-1,234.00"',
]).encode()


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(str(tmp_path / "pf.db"))


def _preview(db, raw, opening=None):
    p = pim.plan(raw, opening_date=opening)
    return p, db.run_import(p["ops"], commit=False, fmt=p["format"], source="test")


# -- detection / parsing --------------------------------------------------- #
def test_detects_formats_and_as_of_date():
    assert pim.plan(FAKE_POSITIONS)["format"] == "schwab_positions"
    assert pim.plan(FAKE_POSITIONS)["needs_opening_date"] is True
    assert pim.plan(FAKE_POSITIONS)["as_of"] == "2026-12-19"
    assert pim.plan(FAKE_TRANSACTIONS)["format"] == "schwab_transactions"
    assert pim.plan(b"date,symbol,tx_type,quantity,price\n2026-01-01,AAA,BUY,1,1\n")["format"] == "stocklens"
    with pytest.raises(pim.ImportFormatError, match="Schwab Transactions"):
        pim.plan(b"foo,bar\n1,2\n")


def test_account_line_never_leaks():
    p = pim.plan(FAKE_POSITIONS, opening_date="2026-01-02")
    blob = json.dumps(p, default=str)
    assert "999" not in blob and "Fake Account" not in blob and "account" not in blob.lower()


def test_money_parsing():
    assert pim._num("$1,234.50") == 1234.5 and pim._num("-$12.00") == -12.0
    assert pim._num("($3.00)") == -3.0 and pim._num("--") is None and pim._num("N/A") is None


# -- positions ----------------------------------------------------------- #
def test_positions_preview_adds_and_skips_with_reasons(db):
    p, res = _preview(db, FAKE_POSITIONS, "2026-01-02")
    by = {(r["symbol"] or r["source_action"]): r for r in res["rows"]}
    a = by["ABCD"]
    assert a["status"] == "add" and a["tx_type"] == "BUY" and a["quantity"] == 12.5
    assert a["price"] == pytest.approx(1234.5 / 12.5) and a["date"] == "2026-01-02"
    assert a["note"] == "Schwab opening balance"
    assert by["WXYZ"]["status"] == "add"
    assert by["QQXX"]["reason"] == "cash / money market"
    assert by["NOCB"]["reason"] == "no cost basis in the export"
    assert by["Cash & Cash Investments"]["reason"] == "cash / money market"
    assert by["Positions Total"]["reason"] == "totals row"
    assert any(r["reason"] == "options are not imported" for r in res["rows"])
    assert res["added"] == 2 and res["batch_id"] is None
    assert db.list_transactions() == []                   # preview wrote nothing


def test_positions_confirm_then_undo_batch(db):
    p, prev = _preview(db, FAKE_POSITIONS, "2026-01-02")
    res = db.run_import(p["ops"], commit=True, fmt=p["format"], source="test",
                        expect_digest=prev["digest"])
    assert res["batch_id"] and res["added"] == 2
    pos = db.positions()
    assert pos["ABCD"]["shares"] == 12.5 and pos["ABCD"]["total_cost"] == pytest.approx(1234.5)
    log = db.audit_log()
    assert {e["action"] for e in log} == {"INSERT"} and {e["batch_id"] for e in log} == {res["batch_id"]}
    batches = db.import_batches()
    assert batches[0]["format"] == "schwab_positions" and batches[0]["rows_added"] == 2
    # importing the same file again: already held -> skipped, not doubled
    _, again = _preview(db, FAKE_POSITIONS, "2026-01-02")
    assert again["added"] == 0 and all("already held" in r["reason"] for r in again["rows"]
                                       if r["symbol"] in ("ABCD", "WXYZ"))
    u = db.undo_import(res["batch_id"])
    assert u["removed"] == 2 and db.list_transactions() == []
    with pytest.raises(LedgerConflict, match="already undone"):
        db.undo_import(res["batch_id"])
    with pytest.raises(TransactionNotFound):
        db.undo_import("nope")


def test_positions_future_opening_date_rejected():
    with pytest.raises(pim.ImportFormatError, match="future"):
        pim.plan(FAKE_POSITIONS, opening_date="2999-01-01")


# -- transactions -------------------------------------------------------- #
def test_transactions_mapping_and_unmapped_listed(db):
    p, res = _preview(db, FAKE_TRANSACTIONS)
    unm = {u["action"]: u for u in p["unmapped"]}
    assert set(unm) == {"Bank Interest", "Journal"} and unm["Bank Interest"]["count"] == 2
    rows = [r for r in res["rows"] if r["status"] == "add"]
    kinds = [(r["date"], r["source_action"], r["symbol"]) for r in rows]
    assert kinds == [
        ("2026-01-05", "Buy", "ABCD"),
        ("2026-01-15", "Buy", "WXYZ"),
        ("2026-02-09", "Sell", "ABCD"),            # 'as of' date wins
        ("2026-03-20", "Reinvest Shares", "WXYZ"),     # trades before same-day income
        ("2026-03-20", "Qualified Dividend", "WXYZ"),
        ("2026-04-01", "Return Of Capital", "WXYZ"),
        ("2026-04-02", "Non-Qualified Div", "WXYZ"),
        ("2026-04-03", "Cash Dividend", "ABCD"),
    ]
    div = next(r for r in rows if r["source_action"] == "Qualified Dividend")
    # per share over shares the ledger counts that day (same-day reinvest included)
    assert div["cash"] == 12.0 and div["price"] == pytest.approx(12.0 / 20.5)
    assert next(r for r in res["rows"] if r["source_action"] == "Transactions Total" or
                r["reason"] == "totals row")["status"] == "skip"
    assert db.list_transactions() == []


def test_transactions_confirm_ledger_and_reimport_dedupes(db):
    p, prev = _preview(db, FAKE_TRANSACTIONS)
    res = db.run_import(p["ops"], commit=True, fmt=p["format"], expect_digest=prev["digest"])
    pos = db.positions()
    assert pos["ABCD"]["shares"] == 8 and pos["WXYZ"]["shares"] == 20.5
    assert pos["WXYZ"]["dividends_received"] == pytest.approx(12.0 + 1.03)
    assert pos["WXYZ"]["roc_received"] == pytest.approx(2.05)
    assert pos["ABCD"]["dividends_received"] == pytest.approx(4.0)
    _, again = _preview(db, FAKE_TRANSACTIONS)
    assert again["added"] == 0
    db.undo_import(res["batch_id"])
    assert db.list_transactions() == [] and db.distributions() == []


def test_dividend_without_shares_is_an_error_not_a_guess(db):
    raw = b'"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"\n' \
          b'"03/20/2026","Qualified Dividend","ZZZZ","FAKE","","","","$5.00"\n'
    _, res = _preview(db, raw)
    assert res["rows"][0]["status"] == "error" and "no ZZZZ shares held" in res["rows"][0]["reason"]


# -- engine guarantees ---------------------------------------------------- #
def test_confirm_refused_when_portfolio_changed_since_preview(db):
    p, prev = _preview(db, FAKE_POSITIONS, "2026-01-02")
    db.add_transaction("ABCD", "BUY", quantity=1, price=1, date="2026-01-01")
    with pytest.raises(LedgerConflict, match="preview again"):
        db.run_import(p["ops"], commit=True, fmt=p["format"], expect_digest=prev["digest"])
    assert len(db.list_transactions()) == 1 and db.import_batches() == []


def test_undo_batch_refused_if_a_row_was_edited(db):
    p = pim.plan(FAKE_POSITIONS, opening_date="2026-01-02")
    res = db.run_import(p["ops"], commit=True, fmt=p["format"])
    tid = next(t["id"] for t in db.list_transactions() if t["symbol"] == "ABCD")
    db.update_transaction(tid, {"note": "edited"})
    with pytest.raises(LedgerConflict, match="edited since the import"):
        db.undo_import(res["batch_id"])
    assert len(db.list_transactions()) == 2           # nothing removed


def test_failed_row_leaves_no_trace(db):
    raw = (b"date,symbol,tx_type,quantity,price\n2026-01-01,AAA,BUY,1,10\n"
           b"2026-01-02,AAA,SELL,5,10\n2026-01-03,BBB,BUY,1,1\n")
    p = pim.plan(raw)
    res = db.run_import(p["ops"], commit=True, fmt=p["format"])
    assert [r["status"] for r in res["rows"]] == ["add", "error", "add"]
    assert len(db.list_transactions()) == 2


def test_v1_audit_table_migrated_with_rows_kept(tmp_path):
    path = tmp_path / "v1.db"
    with sqlite3.connect(path) as c:
        c.executescript("""
          CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
            tx_type TEXT NOT NULL, quantity REAL, price REAL, amount REAL, fees REAL DEFAULT 0,
            date TEXT NOT NULL, note TEXT DEFAULT '');
          CREATE TABLE transaction_audit (audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            tx_id INTEGER NOT NULL, action TEXT NOT NULL CHECK (action IN ('UPDATE','DELETE','UNDO')),
            changed_at TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT,
            linked_distribution_json TEXT, source TEXT NOT NULL DEFAULT '', undone_by INTEGER);
          INSERT INTO transaction_audit (tx_id, action, changed_at, before_json, source)
            VALUES (7, 'DELETE', '2026-12-19T00:00:00+00:00', '{"id": 7}', 'web');
          PRAGMA user_version = 1;""")
    db = PortfolioDB(str(path))
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        sql = c.execute("SELECT sql FROM sqlite_master WHERE name='transaction_audit'").fetchone()[0]
        assert "'INSERT'" in sql and "batch_id" in sql
    log = db.audit_log()
    assert len(log) == 1 and log[0]["tx_id"] == 7 and log[0]["source"] == "web"
    PortfolioDB(str(path))                                  # idempotent


# -- v0.5 review R2 / R3: dedupe only against rows that existed before ----- #
_HDR = '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"'


def test_identical_same_day_fills_are_both_imported_and_reimport_adds_none(db):
    raw = "\n".join([_HDR,
                     '"03/10/2026","Buy","ABCD","FAKE ALPHA CORP","10","$200.00","","-$2,000.00"',
                     '"03/10/2026","Buy","ABCD","FAKE ALPHA CORP","10","$200.00","","-$2,000.00"',
                     ]).encode()
    p, prev = _preview(db, raw)
    assert [r["status"] for r in prev["rows"]] == ["add", "add"]
    db.run_import(p["ops"], commit=True, fmt=p["format"], expect_digest=prev["digest"])
    assert db.positions()["ABCD"]["shares"] == 20
    _, again = _preview(db, raw)
    assert again["added"] == 0 and again["skipped"] == 2
    # a file with THREE such fills adds only the one not yet in the ledger
    p3, prev3 = _preview(db, (raw.decode() + "\n" + raw.decode().split("\n")[1]).encode())
    assert prev3["added"] == 1


def test_same_day_qualified_and_non_qualified_dividends_both_recorded(db):
    raw = "\n".join([_HDR,
                     '"01/10/2026","Buy","WXYZ","FAKE DIVIDEND ETF","100","$50.00","","-$5,000.00"',
                     '"03/31/2026","Qualified Dividend","WXYZ","FAKE DIVIDEND ETF","","","","$12.00"',
                     '"03/31/2026","Non-Qualified Div","WXYZ","FAKE DIVIDEND ETF","","","","$8.00"',
                     ]).encode()
    p, prev = _preview(db, raw)
    assert prev["added"] == 3, prev["rows"]
    db.run_import(p["ops"], commit=True, fmt=p["format"], expect_digest=prev["digest"])
    assert db.positions()["WXYZ"]["dividends_received"] == pytest.approx(20.0)
    _, again = _preview(db, raw)
    assert again["added"] == 0
