"""Regression tests for the v0.8.1 independent review (docs/reviews/v0.8.1-review.md):
W1 chained replace, W2 individually removed rows, W3 intermediate ledger
check during a replace, W4 read-only URI for paths with '#', '?', '%'.

All data here is FAKE (made-up tickers and amounts); tmp_path databases."""
import sqlite3

import pytest

from stocklens import portfolio_import as pim
from stocklens.portfolio import LedgerConflict, PortfolioDB

HDR = '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"'
BUY_JAN = '"01/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","","-$200.00"'
BUY_FEB = '"02/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","","-$200.00"'


def _csv(*rows):
    return "\n".join((HDR,) + rows).encode()


def _opening(qty, cost):
    return "\n".join([
        '"Positions for account Fake ...999 as of 11:50 AM ET, 2026/12/19",', "",
        '"Symbol","Description","Qty (Quantity)","Price","Cost Basis","Asset Type",',
        f'"WXYZ","FAKE ETF","{qty}","$20.00","${cost}","ETFs & Closed End Funds",',
    ]).encode()


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(str(tmp_path / "pf.db"))


def _run(db, raw, commit=True, opening_date=None, **kw):
    p = pim.plan(raw, opening_date=opening_date)
    return db.run_import(p["ops"], commit=commit, fmt=p["format"], source="test", **kw)


def _batches(db):
    return {b["batch_id"]: b for b in db.import_batches()}


def _ledger(db):
    return sorted((t["id"], t["symbol"], t["tx_type"], t["quantity"], t["price"], t["fees"],
                   t["date"]) for t in db.list_transactions())


# -- W1: replacing a batch that itself replaced one ------------------------- #
def test_w1_chained_replace_keeps_the_first_batch_undone(db):
    a = _run(db, _opening(10, "200.00"), opening_date="2026-12-19")["batch_id"]
    b = _run(db, _csv(BUY_JAN), replaces=a)["batch_id"]
    fixed = _csv('"01/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","$1.00","-$201.00"')
    preview = _run(db, fixed, commit=False, replaces=b)
    assert (preview["replaced_removed"], preview["added"]) == (1, 1)
    c = _run(db, fixed, replaces=b)["batch_id"]
    pos = db.positions()["WXYZ"]
    assert pos["shares"] == pytest.approx(10)              # was 20: A came back
    assert pos["total_cost"] == pytest.approx(201)
    bs = _batches(db)
    assert bs[a]["undone_at"] and bs[b]["undone_at"] and not bs[c]["undone_at"]
    assert [t["fees"] for t in db.list_transactions()] == [1.0]


def test_w1_undo_of_a_chain_steps_back_one_batch_at_a_time(db):
    a = _run(db, _opening(10, "200.00"), opening_date="2026-12-19")["batch_id"]
    b = _run(db, _csv(BUY_JAN), replaces=a)["batch_id"]
    after_b = _ledger(db)
    c = _run(db, _csv('"01/05/2026","Buy","WXYZ","FAKE ETF","10","$20.00","$1.00","-$201.00"'),
             replaces=b)["batch_id"]
    u = db.undo_import(c)
    assert (u["removed"], u["restored"], u["restored_batch"]) == (1, 1, b)
    assert _ledger(db) == after_b                          # B's row, original id
    bs = _batches(db)
    assert not bs[b]["undone_at"] and bs[a]["undone_at"] and bs[c]["undone_at"]
    u = db.undo_import(b)                                  # one more step: A is back
    assert (u["removed"], u["restored"], u["restored_batch"]) == (1, 1, a)
    assert [t["note"] for t in db.list_transactions()] == ["Schwab opening balance"]
    assert db.positions()["WXYZ"]["shares"] == pytest.approx(10)


# -- W2: a row removed one by one stays removed ----------------------------- #
def test_w2_undo_import_does_not_bring_back_an_individually_removed_row(db):
    a = _run(db, _opening(10, "200.00"), opening_date="2026-12-19")["batch_id"]
    b = _run(db, _csv(BUY_JAN, '"02/06/2026","Buy","QRST","FAKE","3","$50.00","","-$150.00"'),
             replaces=a)["batch_id"]
    wrong = next(e for e in db.audit_log(limit=50) if e["action"] == "INSERT"
                 and e.get("batch_id") == b and e["after"]["symbol"] == "QRST")
    db.undo(wrong["audit_id"])
    u = db.undo_import(b)
    assert (u["removed"], u["restored"]) == (1, 1)         # was restored 2
    assert [(t["symbol"], t["note"]) for t in db.list_transactions()] == \
        [("WXYZ", "Schwab opening balance")]
    live = sqlite3.connect(db.path).execute(
        "SELECT tx_id FROM transaction_audit WHERE batch_id=? AND action='INSERT' "
        "AND undone_by IS NULL", (a,)).fetchall()
    assert len(live) == 1                                  # A owns its own row only
    assert db.undo_import(a)["removed"] == 1 and db.list_transactions() == []


# -- W3: the ledger is checked after the replacement, not halfway ----------- #
@pytest.mark.parametrize("rows, sold", [((BUY_JAN,), 4), ((BUY_FEB, BUY_JAN), 14)])
def test_w3_replace_under_a_later_manual_sale(db, rows, sold):
    held = 10 * len(rows)
    a = _run(db, _opening(held, f"{20 * held}.00"), opening_date="2026-12-19")["batch_id"]
    db.add_transaction("WXYZ", "SELL", quantity=sold, price=21.0, date="2026-12-20")
    preview = _run(db, _csv(*rows), commit=False, replaces=a)
    assert preview["added"] == len(rows) and preview["errors"] == 0
    res = _run(db, _csv(*rows), replaces=a)
    assert res["added"] == len(rows) and res["errors"] == 0   # no buy silently dropped
    assert db.positions()["WXYZ"]["shares"] == pytest.approx(held - sold)


def test_w3_replace_whose_end_state_is_invalid_writes_nothing(db):
    a = _run(db, _opening(20, "400.00"), opening_date="2026-12-19")["batch_id"]
    db.add_transaction("WXYZ", "SELL", quantity=14, price=21.0, date="2026-12-20")
    before = _ledger(db)
    for commit in (False, True):
        with pytest.raises(LedgerConflict):
            _run(db, _csv(BUY_JAN), commit=commit, replaces=a)   # 10 < 14 sold
    assert _ledger(db) == before
    assert not _batches(db)[a]["undone_at"]
    # deferral ends with the import: a backdated sale before the opening
    # balance (6 held now, 0 on 12-01) is refused by the replay check again
    with pytest.raises(LedgerConflict):
        db.add_transaction("WXYZ", "SELL", quantity=5, price=21.0, date="2026-12-01")


# -- W4: the read-only URI survives '#', '?', '%' in the path ---------------- #
@pytest.mark.parametrize("dirname", ["my#data", "what?data", "100%data"])
def test_w4_preview_reads_the_real_file_for_odd_paths(tmp_path, dirname):
    folder = tmp_path / dirname
    folder.mkdir()
    path = folder / "portfolio.db"
    db = PortfolioDB(str(path))
    _run(db, _csv(BUY_JAN))
    before = sorted(p.name for p in tmp_path.rglob("*"))
    assert PortfolioDB.pending_migration(path) is False
    with PortfolioDB.for_preview(path) as (pdb, copied):
        assert copied is False
        assert _run(pdb, _csv(BUY_JAN), commit=False)["added"] == 0   # already imported
    assert sorted(p.name for p in tmp_path.rglob("*")) == before      # no stray file


def test_w4_migration_copy_for_odd_path_holds_the_real_rows(tmp_path):
    folder = tmp_path / "my#data"
    folder.mkdir()
    path = folder / "portfolio.db"
    db = PortfolioDB(str(path))
    _run(db, _csv(BUY_JAN))
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 2")                # force a pending migration
    conn.commit()
    conn.close()
    before = path.read_bytes()
    with PortfolioDB.for_preview(path) as (pdb, copied):
        assert copied is True
        assert len(pdb.list_transactions()) == 1
        assert _run(pdb, _csv(BUY_JAN), commit=False)["added"] == 0
    assert path.read_bytes() == before
    assert not (tmp_path / "my").exists()


# -- W5: a float residue after a full sale of DRIP-built shares is closed ---- #
DRIP_LOTS = [2400.0, 1.6201, 1.8742, 1.8412, 1.3799, 0.0936, 0.6965, 0.5399, 1.7575,
             2.5844, 2.3973, 2.3933, 2.4511]              # base lot + 12 reinvestments


def _residue_db(db):
    for i, q in enumerate(DRIP_LOTS):
        db.add_transaction("OLDX", "BUY", quantity=q, price=10.0, date=f"2025-01-{i + 1:02d}")
    db.add_transaction("OLDX", "SELL", quantity=2419.629, price=11.0, date="2025-06-01")
    db.add_transaction("LIVE", "BUY", quantity=5, price=10.0, date="2025-06-02")
    db.record_dividend("OLDX", "2025-03-01", 0.10)
    return db


def test_w5_residue_is_a_float_leftover_not_zero(db):
    shares = _residue_db(db).positions({"LIVE": 12.0})["OLDX"]["shares"]
    assert shares != 0 and abs(shares) < 1e-9                 # the case under test


def test_w5_sold_drip_position_needs_no_quote_for_portfolio_totals(db):
    pos = _residue_db(db).positions({"LIVE": 12.0})           # OLDX no longer quotes
    assert pos["OLDX"]["market_value"] == 0.0
    assert pos["OLDX"]["total_pnl"] is not None
    assert all(p["market_value"] is not None for p in pos.values())
    assert pos["LIVE"]["market_value"] == pytest.approx(60.0)


def test_w5_residue_is_closed_in_holdings_and_share_series(db):
    _residue_db(db)
    assert set(db.holdings_on("2025-12-31")) == {"LIVE"}
    assert "OLDX" not in db.share_series("2025-07-01", "2025-07-05")


def test_w5_intelligence_dollar_gain_matches_portfolio_with_residue(db):
    from stocklens import portfolio_intel as PI
    _residue_db(db)
    snap = {"as_of": "2025-12-31",
            "ledger": {"transactions": db.list_transactions(), "distributions": db.distributions()},
            "holdings": [{"symbol": "LIVE", "price": 12.0}]}
    gain, notes = PI.dollar_gain(snap)
    assert notes == [] and gain is not None
    pos = db.positions({"LIVE": 12.0})
    assert gain == pytest.approx(sum(p["total_pnl"] for p in pos.values()))


def test_w5_dividend_projection_skips_a_residue_position(db):
    from stocklens.web.app import _project_income
    _residue_db(db)
    pos = db.positions({"LIVE": 12.0})
    assert "OLDX" not in _project_income(db, pos, {"LIVE": 12.0})
