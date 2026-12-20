"""Transaction edit / delete / undo with audit trail (2026-12-19).

Every test uses a tmp_path database — never the real data dir."""
import sqlite3

import pytest

from stocklens.portfolio import (SCHEMA_VERSION, LedgerConflict, PortfolioDB,
                                 TransactionNotFound)


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(str(tmp_path / "pf.db"))


def _count(db, table):
    with sqlite3.connect(db.path) as c:
        return c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_schema_additive_and_versioned(tmp_path):
    path = tmp_path / "old.db"
    # a v0 database: the two original tables, one row, user_version 0
    with sqlite3.connect(path) as c:
        c.executescript("""
            CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
              tx_type TEXT NOT NULL, quantity REAL, price REAL, amount REAL, fees REAL DEFAULT 0,
              date TEXT NOT NULL, note TEXT DEFAULT '');
            CREATE TABLE distributions (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
              ex_date TEXT NOT NULL, pay_date TEXT, amount_per_share REAL NOT NULL,
              currency TEXT DEFAULT 'USD', dist_type TEXT NOT NULL DEFAULT 'unknown', source TEXT DEFAULT '');
            INSERT INTO transactions (symbol, tx_type, quantity, price, amount, fees, date)
              VALUES ('XYZ','BUY',10,1000,10000,1.05,'2026-01-15');""")
    db = PortfolioDB(str(path))
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 3
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "transaction_audit" in tables
        assert c.execute("SELECT count(*) FROM transactions").fetchone()[0] == 1
    assert db.positions()["XYZ"]["total_cost"] == pytest.approx(10001.05)
    PortfolioDB(str(path))  # idempotent


def test_list_newest_first(db):
    a = db.add_transaction("AAA", "BUY", quantity=1, price=10, date="2026-01-01")
    b = db.add_transaction("BBB", "BUY", quantity=1, price=10, date="2026-03-01")
    c = db.add_transaction("AAA", "BUY", quantity=1, price=10, date="2026-03-01")
    assert [t["id"] for t in db.list_transactions()] == [c, b, a]


def test_edit_writes_audit_and_recalculates(db):
    tid = db.add_transaction("XYZ", "BUY", quantity=10, price=100, fees=1, date="2026-01-15")
    out = db.update_transaction(tid, {"quantity": 12, "price": 90, "note": "fixed"}, source="test")
    t = out["transaction"]
    assert (t["quantity"], t["price"], t["amount"], t["note"]) == (12, 90, 1080, "fixed")
    log = db.audit_log()
    assert len(log) == 1 and log[0]["action"] == "UPDATE" and log[0]["audit_id"] == out["audit_id"]
    assert log[0]["before"]["quantity"] == 10 and log[0]["after"]["quantity"] == 12
    assert log[0]["source"] == "test"
    assert db.positions()["XYZ"]["total_cost"] == pytest.approx(1081)


def test_edit_that_breaks_a_later_sell_is_rolled_back(db):
    buy = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    db.add_transaction("XYZ", "SELL", quantity=8, price=120, date="2026-02-15")
    with pytest.raises(LedgerConflict, match="SELL"):
        db.update_transaction(buy, {"quantity": 5})
    assert db.get_transaction(buy)["quantity"] == 10
    assert _count(db, "transaction_audit") == 0


def test_symbol_change_validates_both_symbols(db):
    buy = db.add_transaction("AAA", "BUY", quantity=10, price=1, date="2026-01-01")
    db.add_transaction("AAA", "SELL", quantity=5, price=1, date="2026-02-01")
    with pytest.raises(LedgerConflict):
        db.update_transaction(buy, {"symbol": "BBB"})   # AAA's SELL would oversell


def test_bad_values_and_unknown_ids(db):
    tid = db.add_transaction("XYZ", "BUY", quantity=1, price=1, date="2026-01-01")
    with pytest.raises(ValueError):
        db.update_transaction(tid, {"quantity": 0})
    with pytest.raises(ValueError):
        db.update_transaction(tid, {"amount": 5})
    with pytest.raises(ValueError):
        db.update_transaction(tid, {"tx_type": "DIVIDEND"})
    with pytest.raises(TransactionNotFound):
        db.update_transaction(999, {"note": "x"})
    with pytest.raises(TransactionNotFound):
        db.delete_transaction(999)


def test_delete_and_undo_restores_same_id(db):
    a = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    b = db.add_transaction("XYZ", "BUY", quantity=5, price=110, date="2026-02-15")
    out = db.delete_transaction(b, source="test")
    assert out["deleted"]["id"] == b
    assert [t["id"] for t in db.list_transactions()] == [a]
    db.undo(out["audit_id"])
    t = db.get_transaction(b)
    assert (t["id"], t["quantity"], t["price"]) == (b, 5, 110)
    log = db.audit_log()
    assert log[0]["action"] == "UNDO" and log[1]["undone_by"] == log[0]["audit_id"]
    with pytest.raises(LedgerConflict, match="already undone"):
        db.undo(out["audit_id"])
    with pytest.raises(ValueError):
        db.undo(log[0]["audit_id"])  # an UNDO is not undoable


def test_delete_needed_buy_is_refused(db):
    buy = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    db.add_transaction("XYZ", "SELL", quantity=4, price=120, date="2026-02-15")
    with pytest.raises(LedgerConflict):
        db.delete_transaction(buy)
    assert db.get_transaction(buy)["id"] == buy


def test_undo_edit_and_stale_undo(db):
    tid = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    first = db.update_transaction(tid, {"price": 90})
    db.update_transaction(tid, {"price": 80})
    with pytest.raises(LedgerConflict, match="changed after"):
        db.undo(first["audit_id"])
    second = db.audit_log()[0]["audit_id"]
    db.undo(second)
    db.undo(first["audit_id"])
    assert db.get_transaction(tid)["price"] == 100


def test_dividend_delete_removes_linked_distribution_and_undo_restores(db):
    db.add_transaction("SCHD", "BUY", quantity=10, price=25, date="2026-01-15")
    db.record_dividend("SCHD", "2026-03-20", 0.25, source="test")
    div = next(t for t in db.list_transactions() if t["tx_type"] == "DIVIDEND")
    before_income = db.positions()["SCHD"]["dividends_received"]
    out = db.delete_transaction(div["id"])
    assert out["linked_distribution"]["amount_per_share"] == 0.25
    assert _count(db, "distributions") == 0
    assert db.positions()["SCHD"]["dividends_received"] == 0
    db.undo(out["audit_id"])
    assert _count(db, "distributions") == 1
    assert db.positions()["SCHD"]["dividends_received"] == pytest.approx(before_income)


def test_dividend_edit_date_and_note_only(db):
    db.add_transaction("SCHD", "BUY", quantity=10, price=25, date="2026-01-15")
    db.record_dividend("SCHD", "2026-03-20", 0.25, source="test")   # 10 held -> $2.50
    db.add_transaction("SCHD", "BUY", quantity=10, price=25, date="2026-04-01")
    div = next(t for t in db.list_transactions() if t["tx_type"] == "DIVIDEND")
    with pytest.raises(ValueError, match="only"):
        db.update_transaction(div["id"], {"quantity": 3})
    out = db.update_transaction(div["id"], {"date": "2026-06-20", "note": "moved"})
    # review R11: the cash received is kept; per-share is re-derived from the
    # 20 shares held on the new date; the linked distribution moves too
    assert out["transaction"]["amount"] == pytest.approx(2.5)
    assert db.distributions("SCHD")[0]["ex_date"] == "2026-06-20"
    assert db.distributions("SCHD")[0]["amount_per_share"] == pytest.approx(0.125)
    assert db.positions()["SCHD"]["dividends_received"] == pytest.approx(2.5)
    db.undo(out["audit_id"])
    assert db.distributions("SCHD")[0]["ex_date"] == "2026-03-20"
    assert db.distributions("SCHD")[0]["amount_per_share"] == pytest.approx(0.25)
    assert db.positions()["SCHD"]["dividends_received"] == pytest.approx(2.5)
    # a date before any shares were held is refused, never zeroed
    with pytest.raises(ValueError, match="no SCHD shares held"):
        db.update_transaction(div["id"], {"date": "2025-12-01"})
    assert db.get_transaction(div["id"])["amount"] == pytest.approx(2.5)


# --------------------------------------------------------------------------- #
# CLI: portfolio list / edit / delete / history / undo
# --------------------------------------------------------------------------- #
def _cli(capsys, *argv):
    import json

    from stocklens.cli import main
    rc = main(["portfolio", *argv])
    return rc, json.loads(capsys.readouterr().out)


def test_cli_list_edit_delete_undo(tmp_path, capsys):
    path = str(tmp_path / "pf.db")
    db = PortfolioDB(path)
    a = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    b = db.add_transaction("XYZ", "BUY", quantity=5, price=110, date="2026-02-15")

    rc, out = _cli(capsys, "list", "--db", path)
    assert rc == 0 and [t["id"] for t in out["transactions"]] == [b, a]

    rc, out = _cli(capsys, "edit", "--db", path, "--id", str(a), "--price", "95", "--note", "fix")
    assert rc == 0 and out["transaction"]["price"] == 95 and out["audit_id"] >= 1

    rc, out = _cli(capsys, "delete", "--db", path, "--id", str(b))      # no --yes
    assert rc == 2 and out["would_delete"]["id"] == b
    assert db.get_transaction(b)["id"] == b                            # still there

    rc, out = _cli(capsys, "delete", "--db", path, "--id", str(b), "--yes")
    assert rc == 0 and out["deleted"]["id"] == b

    rc, out = _cli(capsys, "history", "--db", path)
    assert [x["action"] for x in out["audit"]] == ["DELETE", "UPDATE"]
    assert all(x["source"] == "cli" for x in out["audit"])

    rc, out = _cli(capsys, "undo", "--db", path, "--audit-id", str(out["audit"][0]["audit_id"]))
    assert rc == 0 and out["transaction"]["id"] == b


def test_cli_errors(tmp_path, capsys):
    path = str(tmp_path / "pf.db")
    db = PortfolioDB(path)
    a = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    db.add_transaction("XYZ", "SELL", quantity=8, price=120, date="2026-02-15")
    rc, out = _cli(capsys, "edit", "--db", path, "--id", str(a), "--quantity", "5")
    assert rc == 1 and "SELL" in out["error"]
    rc, out = _cli(capsys, "delete", "--db", path, "--id", "999", "--yes")
    assert rc == 1 and "999" in out["error"]
    from stocklens.cli import main
    assert main(["portfolio", "edit", "--db", path, "--price", "1"]) == 2   # no --id



def test_cli_import_dry_run_then_import_and_undo(tmp_path, capsys):
    from tests.test_schwab_import import FAKE_POSITIONS
    path, csv = str(tmp_path / "pf.db"), tmp_path / "fake.csv"
    csv.write_bytes(FAKE_POSITIONS)
    rc, out = _cli(capsys, "import", "--db", path, "--file", str(csv))
    assert rc == 2 and "opening-date" in out["error"]
    rc, out = _cli(capsys, "import", "--db", path, "--file", str(csv), "--opening-date",
                   "2026-01-02", "--dry-run")
    assert rc == 0 and out["added"] == 2 and out["batch_id"] is None
    assert PortfolioDB(path).list_transactions() == []
    rc, out = _cli(capsys, "import", "--db", path, "--file", str(csv), "--opening-date", "2026-01-02")
    assert rc == 0 and out["batch_id"]
    rc, lst = _cli(capsys, "imports", "--db", path)
    assert lst["batches"][0]["batch_id"] == out["batch_id"]
    rc, und = _cli(capsys, "undo-import", "--db", path, "--batch-id", out["batch_id"])
    assert rc == 0 and und["removed"] == 2


# --------------------------------------------------------------------------- #
# v0.5 review R1 / R10: dividend cash is the fact; inserts re-validate history
# --------------------------------------------------------------------------- #
def test_editing_or_deleting_an_earlier_buy_never_double_counts_dividends(db):
    b = db.add_transaction("KO", "BUY", quantity=10, price=50, date="2025-01-02")
    db.record_dividend("KO", "2025-03-01", 0.5)
    assert db.positions()["KO"]["dividends_received"] == pytest.approx(5.0)
    db.update_transaction(b, {"quantity": 20})
    assert db.positions()["KO"]["dividends_received"] == pytest.approx(5.0)   # was 15.0
    b2 = db.add_transaction("KO", "BUY", quantity=5, price=50, date="2025-01-01")
    db.delete_transaction(b2)
    assert db.positions()["KO"]["dividends_received"] == pytest.approx(5.0)
    # a backdated BUY before the ex-date also leaves the received cash alone
    db.add_transaction("KO", "BUY", quantity=1, price=50, date="2024-12-01")
    assert db.positions()["KO"]["dividends_received"] == pytest.approx(5.0)


def test_backdated_dividend_uses_shares_held_on_its_ex_date(db):
    db.add_transaction("KO", "BUY", quantity=10, price=50, date="2025-01-02")
    db.add_transaction("KO", "BUY", quantity=30, price=50, date="2025-06-01")
    db.record_dividend("KO", "2025-03-01", 0.5)          # 10 held then, 40 today
    assert db.dividends("KO")[0]["amount"] == pytest.approx(5.0)
    assert db.positions()["KO"]["dividends_received"] == pytest.approx(5.0)


def test_backdated_sell_before_the_buy_is_refused(db):
    db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2025-06-01")
    with pytest.raises(ValueError, match="SELL"):
        db.add_transaction("XYZ", "SELL", quantity=5, price=100, date="2025-01-01")
    assert len(db.list_transactions()) == 1
    assert db.positions()["XYZ"]["realized_pnl"] == 0


def test_negative_fees_and_non_positive_distributions_refused(db):
    with pytest.raises(ValueError, match="fees"):
        db.add_transaction("KO", "BUY", quantity=1, price=50, fees=-100, date="2026-01-03")
    db.add_transaction("KO", "BUY", quantity=10, price=50, date="2026-01-02")
    for bad in (0, -0.5):
        with pytest.raises(ValueError, match="amount_per_share"):
            db.record_dividend("KO", "2026-02-01", bad)
    assert db.distributions("KO") == []
