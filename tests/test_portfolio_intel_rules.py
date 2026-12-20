"""Hard rules P2–P5 on the §4 fixture (contract §0, §6.1)."""
import copy
import json

import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI


@pytest.fixture
def db(tmp_path):
    return F.build(tmp_path)


# ----------------------------------------------------------------- P2 ----- #
@pytest.mark.parametrize("sym", F.SYMBOLS)
def test_missing_quote_gives_none_and_note(db, sym):
    out = PI.compose(F.hand_snapshot(db, fetch=F.FixtureFetch(missing_quotes={sym})))
    a, c, q, k, p = (out[x] for x in ("allocation", "concentration", "quality", "risk",
                                      "performance"))
    assert a["total_value"] is None and a["coverage_pct"] < 100
    row = {r["symbol"]: r for r in a["by_holding"]}[sym]
    assert row["market_value"] is None and row["weight_pct"] is None
    assert c["hhi"] is None and c["largest"] is None
    assert {r["symbol"]: r for r in q["holdings"]}[sym]["weight_pct"] is None
    assert sym in [e["symbol"] for e in k["excluded"]]
    assert p["portfolio"]["dollar_gain"] is None
    assert any(sym in n for n in p["notes"])
    assert any(n.startswith("allocation: partial") for n in out["notes"])


@pytest.mark.parametrize("sym", F.SYMBOLS)
def test_missing_package_gives_none_and_note(db, sym):
    fetch = F.FixtureFetch()
    snap = F.hand_snapshot(db, fetch=fetch)
    for h in snap["holdings"]:
        if h["symbol"] == sym:
            h["package"] = None
    out = PI.compose(snap)
    qrow = {r["symbol"]: r for r in out["quality"]["holdings"]}[sym]
    assert qrow["score"] is None and qrow["reason"] == "company package unavailable"
    irow = {r["symbol"]: r for r in out["income"]["by_holding"]}[sym]
    assert irow["forward_point"] is None and irow["ttm_market"] is None and irow["notes"]
    assert out["income"]["forward"]["coverage_pct"] < 100
    assert out["quality"]["coverage_pct"] < 100 or sym == "FXE2"   # FXE2 is unscored anyway


@pytest.mark.parametrize("sym", F.SYMBOLS + ("SPY",))
def test_missing_history(db, sym):
    snap = F.hand_snapshot(db)
    snap["histories"][sym] = None
    out = PI.compose(snap, lookback="1y")
    if sym == "SPY":
        assert out["performance"]["portfolio"] is None
        assert out["risk"]["beta_vs_spy"] is None and out["risk"]["errors"]
    else:
        perf = out["performance"]
        # no return across the gap: TWR None, or the window ends before it
        assert perf["portfolio"]["twr_pct"] is None or perf["window"]["end"] < "2026-06-30"
        if perf["portfolio"]["twr_pct"] is None:
            assert perf["window"]["end"] is None or perf["window"]["end"] < "2026-06-30"
            assert any(n.startswith("window cut at") for n in perf["notes"])
        assert perf["portfolio"]["dollar_gain"] == 2518.0   # needs quotes, not history
        assert sym in [e["symbol"] for e in out["risk"]["excluded"]]


def _numbers_zero_paths(obj, path="$"):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)) and obj == 0:
        yield path
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _numbers_zero_paths(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _numbers_zero_paths(v, f"{path}[{i}]")


def test_no_zero_where_input_missing(db):
    """With every package and quote missing, no value-derived field is 0."""
    fetch = F.FixtureFetch(missing_quotes=set(F.SYMBOLS))
    snap = F.hand_snapshot(db, fetch=fetch)
    for h in snap["holdings"]:
        h["package"] = None
    out = PI.compose(snap, sections=["allocation", "concentration", "income", "quality"])
    allowed = {"$.allocation.coverage_pct", "$.income.ttm_recorded"}   # ledger facts
    zeros = [p for p in _numbers_zero_paths(out)
             if not any(p.startswith(a) for a in allowed) and "thresholds" not in p]
    assert zeros == []


# ----------------------------------------------------------------- P3 ----- #
def test_every_section_has_as_of_sources_errors_notes(db):
    out = PI.compose(F.hand_snapshot(db))
    for s in PI.SECTIONS:
        sec = out[s]
        assert sec["as_of"] == "2026-06-30", s
        assert isinstance(sec["sources"], dict) and sec["sources"], s
        assert isinstance(sec["errors"], list) and isinstance(sec["notes"], list), s
    for r in out["allocation"]["by_holding"]:
        assert r["price_time_utc"] == F.QUOTE_TIME and r["price_source"] == "yahoo:quote"
    assert out["generated_at_utc"] is None              # label attached at the boundary


# ----------------------------------------------------------------- P4 ----- #
def test_same_snapshot_byte_identical_json(tmp_path):
    a = F.hand_snapshot(F.build(tmp_path / "a"))
    b = F.hand_snapshot(F.build(tmp_path / "b"))
    ja = json.dumps(PI.compose(a, generated_at_utc="X"))
    jb = json.dumps(PI.compose(b, generated_at_utc="X"))
    assert ja == jb
    assert json.dumps(PI.compose(copy.deepcopy(a), generated_at_utc="X")) == ja


# ----------------------------------------------------------------- P5 ----- #
def test_rows_and_prices_after_as_of_change_nothing(db):
    before = json.dumps(PI.compose(F.hand_snapshot(db)))
    # histories / package distributions already run to 2026-07-31 (fixture);
    # add ledger rows after as_of too
    db.add_transaction("FXA", "BUY", quantity=10, price=80.0, date="2026-07-15")
    db.record_dividend("FXE2", "2026-07-10", 0.30, dist_type="dividend", source="t")
    db.add_transaction("NEWX", "BUY", quantity=5, price=10.0, date="2026-07-20")
    snap = F.hand_snapshot(db)
    assert any(t["date"] > "2026-06-30" for t in db.trades())
    # the hand snapshot cuts ledger rows itself; give the reducers the raw rows
    snap["ledger"] = {"transactions": db.trades(), "distributions": db.distributions()}
    assert json.dumps(PI.compose(snap)) == before


def test_truncated_histories_equal_full(db):
    full = F.hand_snapshot(db)
    cut = copy.deepcopy(full)
    for h in cut["histories"].values():
        for k in ("close", "adj_close", "distributions"):
            h[k] = {d: v for d, v in h[k].items() if d <= "2026-06-30"}
    for h in cut["holdings"]:
        dv = h["package"]["dividends"]
        dv["distributions"] = [x for x in dv["distributions"] if x["ex_date"] <= "2026-06-30"]
    assert json.dumps(PI.compose(cut)) == json.dumps(PI.compose(full))
