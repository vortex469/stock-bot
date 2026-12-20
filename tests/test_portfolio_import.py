"""Offline tests for portfolio CSV import (v0.2 requirement 10)."""
import pytest

from stocklens.portfolio import PortfolioDB


def _write(tmp_path, text, name="in.csv"):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_import_buy_sell_dividend_roundtrip(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    csv = _write(tmp_path, (
        "date,symbol,tx_type,quantity,price,amount,fees,note,dist_type\n"
        "2026-01-15,SCHD,BUY,2.5,33.17,,,,core position\n"
        "2026-03-15,YMAX,BUY,5,6.28,,,1.5,first buy\n"
        "2026-06-12,SCHD,DIVIDEND,,0.7045,,,dividend\n"  # per-share path
        "2026-09-12,YMAX,DIVIDEND,,0.35,,,return,return_of_capital\n"  # per-share + ROC
    ))
    res = db.import_csv(csv)
    assert {k: res[k] for k in ("ok", "imported", "skipped", "errors")} == \
        {"ok": True, "imported": 4, "skipped": 0, "errors": []}
    assert res["format"] == "stocklens" and res["batch_id"]

    pos = db.positions()
    assert pos["SCHD"]["shares"] == pytest.approx(2.5)
    assert pos["YMAX"]["shares"] == pytest.approx(5.0)
    # per-share dividend path: record_dividend stores the TOTAL cash
    # (0.7045 * 2.5 shares) in the DIVIDEND transaction; the per-share
    # figure lives in the distributions row.
    divs = db.dividends("SCHD")
    assert len(divs) == 1
    assert divs[0]["amount"] == pytest.approx(0.7045 * 2.5)
    dists = db.distributions("SCHD")
    assert len(dists) == 1
    assert dists[0]["amount_per_share"] == pytest.approx(0.7045)
    ydists = db.distributions("YMAX")
    assert len(ydists) == 1
    assert ydists[0]["amount_per_share"] == pytest.approx(0.35)
    assert ydists[0]["dist_type"] == "return_of_capital"


def test_import_is_idempotent_on_duplicates(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    csv = _write(tmp_path, (
        "date,symbol,tx_type,quantity,price\n"
        "2026-06-12,SCHD,DIVIDEND,,0.7045\n"
    ))
    first = db.import_csv(csv)
    second = db.import_csv(csv)
    assert first["imported"] == 1
    assert second["imported"] == 0 and second["skipped"] == 1


def test_bad_rows_collected_not_fatal(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    db.import_csv(_write(tmp_path, (
        "date,symbol,tx_type,quantity,price\n"
        "2026-01-15,SCHD,BUY,2.5,33.17\n"
    )))
    csv = _write(tmp_path, (
        "date,symbol,tx_type,quantity,price\n"
        "2026-02-01,AAA,BUY,-5,10.0\n"        # negative qty
        "2026-02-02,BBB,BUY,1,notanumber\n"   # bad price
        "2026-02-03,CCC,WAT,1,2.0\n"          # unknown tx_type
        "2026-02-04,,BUY,1,2.0\n"             # missing symbol
        "2026-02-05,DDD,BUY,1,2.0\n"          # valid
    ))
    res = db.import_csv(csv)
    assert res["imported"] == 1
    assert len(res["errors"]) == 4
    assert db.positions()["DDD"]["shares"] == pytest.approx(1.0)


def test_oversell_in_date_order_rejected(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    # SELL dated BEFORE the BUY (file order reversed) — date-sort must catch it
    csv = _write(tmp_path, (
        "date,symbol,tx_type,quantity,price\n"
        "2026-03-01,SCHD,SELL,5,40.0\n"
        "2026-01-15,SCHD,BUY,2.5,33.17\n"
    ))
    res = db.import_csv(csv)
    assert res["imported"] == 1  # only the BUY applied
    assert any("oversell" in e["error"].lower() or "exceed" in e["error"].lower()
               or "ValueError" in e["error"] for e in res["errors"])
    assert db.positions()["SCHD"]["shares"] == pytest.approx(2.5)


def test_split_row(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    db.import_csv(_write(tmp_path, (
        "date,symbol,tx_type,quantity,price\n"
        "2026-01-15,AAA,BUY,4,10.0\n"
        "2026-06-01,AAA,SPLIT,2,0\n"
    )))
    assert db.positions()["AAA"]["shares"] == pytest.approx(8.0)
    # cost basis unchanged by a split: 40 total, avg 10 -> 5 after 2:1
    assert db.positions()["AAA"]["total_cost"] == pytest.approx(40.0)
    assert db.positions()["AAA"]["avg_cost"] == pytest.approx(5.0)


def test_missing_columns_raise(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    csv = _write(tmp_path, "symbol,tx_type\nAAA,BUY\n")
    with pytest.raises(ValueError, match="unrecognised CSV") as exc:
        db.import_csv(csv)
    assert "date,symbol,tx_type" in str(exc.value) and "Schwab Positions" in str(exc.value)


def test_empty_csv_reported(tmp_path):
    db = PortfolioDB(tmp_path / "p.db")
    csv = _write(tmp_path, "date,symbol,tx_type,quantity,price\n")
    res = db.import_csv(csv)
    assert res["ok"] is False and res["imported"] == 0
    assert res["errors"][0]["row"] == 0

def test_stocklens_csv_rejects_non_positive_dividend_and_negative_fees(tmp_path):
    # v0.5 review R12: the v0.4 validation is back in the new planner
    from stocklens import portfolio_import as pim
    db = PortfolioDB(tmp_path / "p.db")
    raw = ("date,symbol,tx_type,quantity,price,amount,fees,note,dist_type\n"
           "2026-01-02,KO,BUY,10,50,,,,\n"
           "2026-02-01,KO,DIVIDEND,,-0.5,,,,dividend\n"
           "2026-02-02,KO,DIVIDEND,,0,,,,dividend\n"
           "2026-01-03,KO,BUY,1,50,,-100,,\n").encode()
    p = pim.plan(raw)
    res = db.run_import(p["ops"], commit=True, fmt=p["format"])
    by_line = {r["line"]: r for r in res["rows"]}
    assert res["added"] == 1 and res["errors"] == 3, res["rows"]
    assert all("per share > 0" in r["reason"] or "fees" in r["reason"]
               for r in by_line.values() if r["status"] == "error")
    assert db.positions()["KO"]["dividends_received"] == 0
    assert db.positions()["KO"]["avg_cost"] == pytest.approx(50)
