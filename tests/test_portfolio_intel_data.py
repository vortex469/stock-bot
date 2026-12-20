"""v0.8 snapshot builder, fetch budget, package cache, threshold config."""
import json

import pandas as pd
import pytest

from fixtures import portfolio_v08 as F
from stocklens import config
from stocklens import portfolio_intel as PI
from stocklens import portfolio_intel_data as D


@pytest.fixture
def db(tmp_path):
    return F.build(tmp_path)


def _comparable(snap):
    s = dict(snap)
    s.pop("errors", None)
    s["config"] = None
    s["histories"] = None
    return s


def test_builder_reproduces_hand_snapshot(db):
    built = D.build_snapshot(db, as_of=F.AS_OF, fetch=F.FixtureFetch())
    hand = F.hand_snapshot(db)
    assert _comparable(built) == _comparable(hand)
    assert built["errors"] == []
    assert set(built["histories"]) == set(F.SYMBOLS) | {"SPY"}
    hand["config"] = None
    assert json.dumps(PI.compose(built)) == json.dumps(PI.compose(hand))


def test_entry_point_matches_compose(db):
    out = PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch())
    ref = PI.compose(dict(F.hand_snapshot(db), config=None))
    assert out["generated_at_utc"]                      # label attached at the boundary
    out["generated_at_utc"] = ref["generated_at_utc"] = None
    assert json.dumps(out) == json.dumps(ref)


def test_entry_point_validates_params(db):
    with pytest.raises(ValueError):
        PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch(), sections=["x"])
    with pytest.raises(ValueError):
        PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch(), lookback="7y")
    with pytest.raises(ValueError):
        PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch(), start="06/01/2026")


def test_fetch_budget_per_holding(db):
    fetch = F.FixtureFetch()
    D.build_snapshot(db, as_of=F.AS_OF, fetch=fetch)
    for (kind, sym), n in fetch.calls.items():
        assert n <= (2 if kind == "history" else 1), (kind, sym, n)
    assert {s for k, s in fetch.calls if k == "package"} == set(F.SYMBOLS)
    assert ("history", "SPY") in fetch.calls


def test_lazy_sections_fetch_only_what_they_need(db):
    f1 = F.FixtureFetch()
    D.build_snapshot(db, as_of=F.AS_OF, fetch=f1, sections=["concentration"])
    assert not any(k == "history" for k, _ in f1.calls)
    f2 = F.FixtureFetch()
    D.build_snapshot(db, as_of=F.AS_OF, fetch=f2, sections=["risk"])
    assert not any(k == "package" for k, _ in f2.calls)


def test_past_as_of_uses_closes_not_the_quote(db):
    snap = D.build_snapshot(db, as_of="2026-03-31", fetch=F.FixtureFetch())
    h = {x["symbol"]: x for x in snap["holdings"]}
    assert h["FXA"]["price"] == 55.0 and h["FXA"]["price_source"] == "yahoo:history"
    assert h["FXA"]["price_time_utc"] == "2026-03-31 (close)"
    assert h["FXA"]["shares"] == 100.0                     # sale on 04-01 not yet in
    assert all(t["date"] <= "2026-03-31" for t in snap["ledger"]["transactions"])


def test_package_failure_degrades_one_holding(db):
    out = PI.portfolio_intelligence(db, as_of=F.AS_OF,
                                    fetch=F.FixtureFetch(missing_packages={"FXB"}))
    assert any(e.startswith("package FXB: RuntimeError") for e in out["errors"])
    q = {r["symbol"]: r for r in out["quality"]["holdings"]}
    assert q["FXB"]["reason"] == "company package unavailable"
    assert out["allocation"]["total_value"] == 19660.0     # price still known
    rows = {r["symbol"]: r for r in out["allocation"]["by_holding"]}
    assert rows["FXB"]["quote_type"] == "unknown"


def test_empty_ledger(tmp_path):
    from stocklens.portfolio import PortfolioDB
    out = PI.portfolio_intelligence(PortfolioDB(tmp_path / "e.db"), as_of=F.AS_OF,
                                    fetch=F.FixtureFetch())
    assert out["holdings_count"] == 0 and out["notes"] == ["No holdings in the portfolio"]
    assert all(out[s] is None for s in PI.SECTIONS)


# ----------------------------------------------------------- package cache -- #
def test_package_cache_15_minutes(monkeypatch):
    from stocklens import company
    D.clear_package_cache()
    calls = []
    monkeypatch.setattr(company, "company_package", lambda s: calls.append(s) or {"symbol": s})
    clock = [1000.0]
    monkeypatch.setattr(D.time, "monotonic", lambda: clock[0])
    f = D.DefaultFetch()
    f.package("AAA")
    clock[0] += 14 * 60
    f.package("AAA")
    assert calls == ["AAA"]
    assert D.package_cache_age_seconds() == {"AAA": 840}
    clock[0] += 61
    f.package("AAA")
    assert calls == ["AAA", "AAA"]
    D.clear_package_cache()


def test_default_history_parses_one_call(monkeypatch):
    from stocklens import provider
    idx = pd.to_datetime(["2026-06-26", "2026-06-29", "2026-06-30"]).tz_localize("America/New_York")
    df = pd.DataFrame({"Close": [10.0, 11.0, float("nan")], "Adj Close": [9.5, 10.6, 10.7],
                       "Dividends": [0.0, 0.25, 0.0]}, index=idx)
    seen = []

    class T:
        def history(self, **kw):
            seen.append(kw)
            return df

    monkeypatch.setattr(provider, "ticker", lambda s: T())
    h = D.DefaultFetch().history("AAA", "2026-06-01", "2026-06-30")
    assert seen == [{"start": "2026-06-01", "end": "2026-07-01", "interval": "1d",
                     "auto_adjust": False, "actions": True}]
    assert h["close"] == {"2026-06-26": 10.0, "2026-06-29": 11.0}
    assert h["adj_close"]["2026-06-30"] == 10.7
    assert h["distributions"] == {"2026-06-29": 0.25}


def test_default_quote_none_on_error(monkeypatch):
    from stocklens import data
    monkeypatch.setattr(data, "get_quote", lambda s: {"last_price": None, "error": "x"})
    assert D.DefaultFetch().quote("AAA") is None


# ----------------------------------------------------------- thresholds ----- #
def test_threshold_file_lives_in_the_data_folder():
    assert D.config_path().parent == config.DATA_DIR      # conftest temp dir
    assert D.config_path().name == "portfolio_intel.json"


def test_save_and_load_thresholds(db):
    saved = D.save_thresholds({"top3_pct": 60})
    assert saved == dict(PI.DEFAULT_THRESHOLDS, top3_pct=60.0)
    raw, notes = D.load_thresholds()
    assert raw == saved and notes == []
    assert D.save_thresholds({"hhi": 0.25})["top3_pct"] == 60.0     # merged
    with pytest.raises(ValueError):
        D.save_thresholds({"hhi": 3})
    assert D.load_thresholds()[0]["hhi"] == 0.25                   # unchanged on error
    out = PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch(),
                                    sections=["concentration"])
    assert out["concentration"]["thresholds"]["top3_pct"] == 60.0


def test_unreadable_threshold_file_defaults_with_note(db):
    D.config_path().write_text("{not json")
    out = PI.portfolio_intelligence(db, as_of=F.AS_OF, fetch=F.FixtureFetch(),
                                    sections=["concentration"])
    assert out["concentration"]["thresholds"] == PI.DEFAULT_THRESHOLDS
    assert "thresholds: config file unreadable; defaults used" in out["concentration"]["notes"]
    D.config_path().unlink()
