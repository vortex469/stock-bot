"""v0.3 integration tests: alert-condition grammar (contract §E) and the
``/api/ta/{symbol}`` route. Fully offline: engine comparisons are computed
with the same deterministic frames, web fetches are monkeypatched.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocklens import alerts, config, data, ta
from stocklens.web import app as webapp, auth


# --------------------------------------------------------------------------- #
# deterministic fixtures
# --------------------------------------------------------------------------- #
def _frame(n=260, seed=11, drift=0.05, vol=1.0, base_volume=2_000_000.0) -> pd.DataFrame:
    """Random-walk OHLCV frame, deterministic across processes."""
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift / 100, vol / 100, n)
    close = 100 * np.exp(np.cumsum(rets))
    high = close * (1 + np.abs(rng.normal(0, 0.004, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.004, n)))
    open_ = np.concatenate(([close[0]], close[:-1]))
    volume = base_volume * (1 + np.abs(rng.normal(0, 0.5, n)))
    idx = pd.bdate_range("2025-01-01", periods=n, tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "volume": volume}, index=idx)


def _quote(sym="TEST", price=100.0):
    return {"symbol": sym, "source": "yahoo", "last_price": price,
            "previous_close": 99.0, "day_high": 101.0, "day_low": 98.0,
            "volume": 1_000_000,
            "fetched_at_utc": datetime.now(timezone.utc).isoformat()}


@pytest.fixture()
def db_path(tmp_path):
    p = tmp_path / "alerts.db"
    alerts.init_db(p)
    return p


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Same isolation pattern as tests/test_web.py."""
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    monkeypatch.setattr(config, "ALERTS_DB", tmp_path / "alerts.db")
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "portfolio.db")
    monkeypatch.setattr(config, "MONITOR_CONFIG_FILE", tmp_path / "monitor.json")
    monkeypatch.setattr(ta, "_default_fetch_info", lambda sym: {})
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    application.state.throttle = auth.LoginThrottle(max_attempts=5, window_seconds=300)
    with TestClient(application) as c:
        yield c


_PW = "loc" + "al-test-va" + "lue123"  # dummy test credential, assembled at runtime


def _login(client):
    auth.set_password(_PW)
    client.post("/api/login", json={"password": _PW})


# --------------------------------------------------------------------------- #
# add_alert grammar
# --------------------------------------------------------------------------- #
def test_add_alert_v3_bare_kind(db_path):
    aid = alerts.add_alert("TEST", "score_above", 65, path=db_path)
    rows = alerts.list_alerts(path=db_path)
    row = next(r for r in rows if r["id"] == aid)
    assert row["condition"] == "score_above"
    assert row["threshold"] == 65.0
    assert row["param"] == ""
    assert row["symbol"] == "TEST"


def test_add_alert_v3_spec_form_and_symbol_precedence(db_path):
    aid = alerts.add_alert("", "score_above:TEST:65", 0.0, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["symbol"] == "TEST"
    assert row["threshold"] == 65.0
    # spec symbol wins over the argument
    aid2 = alerts.add_alert("OTHER", "rvol_above:TEST:2", 0.0, path=db_path)
    row2 = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid2)
    assert row2["symbol"] == "TEST"
    assert row2["condition"] == "rvol_above"
    assert row2["threshold"] == 2.0


def test_add_alert_regime_labels(db_path):
    # two-part spec form takes the symbol from the argument
    aid = alerts.add_alert("TEST", "regime:bullish", 0.0, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["symbol"] == "TEST"
    assert row["param"] == "bullish"
    assert row["threshold"] == 0.0

    aid2 = alerts.add_alert("", "regime:TEST:bearish", 0.0, path=db_path)
    row2 = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid2)
    assert row2["symbol"] == "TEST"
    assert row2["param"] == "bearish"

    with pytest.raises(ValueError):
        alerts.add_alert("", "regime:sidewaysx", 0.0, path=db_path)
    with pytest.raises(ValueError):
        alerts.add_alert("TEST", "regime", 0.0, path=db_path)  # bare regime: no label


def test_add_alert_rejects_bad_spec(db_path):
    with pytest.raises(ValueError):
        alerts.add_alert("", "score_above:TEST", 0.0, path=db_path)  # missing param
    with pytest.raises(ValueError):
        alerts.add_alert("", "score_above:TEST:abc", 0.0, path=db_path)  # non-numeric
    with pytest.raises(ValueError):
        alerts.add_alert("", "price_above:TEST:95", 0.0, path=db_path)  # v2 kind in v3 spec form
    with pytest.raises(ValueError):
        alerts.add_alert("", "nope:TEST:1", 0.0, path=db_path)


def test_add_alert_v2_kinds_unchanged(db_path):
    aid = alerts.add_alert("TEST", "price_above", 95.5, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["condition"] == "price_above"
    assert row["threshold"] == 95.5
    with pytest.raises(ValueError):
        alerts.add_alert("TEST", "made_up", 1.0, path=db_path)


def test_v02_schema_migration_adds_param(tmp_path):
    """A v0.2-era database (no `param` column) migrates on init_db."""
    p = tmp_path / "legacy.db"
    con = sqlite3.connect(str(p))
    con.executescript(
        """
        CREATE TABLE alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            condition TEXT NOT NULL,
            threshold REAL NOT NULL,
            note TEXT DEFAULT '',
            created_utc TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            last_triggered_utc TEXT,
            last_value REAL,
            trigger_count INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO alerts (symbol, condition, threshold, created_utc)
        VALUES ('OLD', 'price_above', 1.0, '2026-01-01T00:00:00+00:00');
        """
    )
    con.commit()
    con.close()

    alerts.init_db(p)  # must add the param column without touching data
    rows = alerts.list_alerts(path=p)
    assert len(rows) == 1
    assert rows[0]["param"] == ""
    # and new v3 alerts coexist with the migrated row
    alerts.add_alert("NEW", "score_below", 20, path=p)
    assert len(alerts.list_alerts(path=p)) == 2


# --------------------------------------------------------------------------- #
# _evaluate_v3 — engine-consistency (deterministic frames, no network)
# --------------------------------------------------------------------------- #
def _eval_v3(df, kind, thr, param="", bench=None, fetch_error=None):
    def indicator_fetch(sym):
        if fetch_error is not None:
            raise fetch_error
        return df

    def benchmark_fetch(sym):
        return bench if bench is not None else _frame(seed=3, drift=0.02, vol=0.8)

    return alerts._evaluate_v3(
        {"symbol": "TEST", "condition": kind, "threshold": thr, "param": param},
        kind, "TEST", thr, param, indicator_fetch, benchmark_fetch,
    )


def test_evaluate_v3_score_matches_engine():
    df = _frame()
    # same inputs the evaluator uses (levels included)
    score = ta.technical_score(df, levels=ta.strength_levels(df)).get("score")
    assert score is not None
    # score_above fires when score > thr  ->  thr just below the score fires
    fired_above, obs_above, _ = _eval_v3(df, "score_above", score - 1)
    fired_above_no, _, _ = _eval_v3(df, "score_above", score + 1)
    # score_below fires when score < thr  ->  thr just above the score fires
    fired_below, obs_below, _ = _eval_v3(df, "score_below", score + 1)
    fired_below_no, _, _ = _eval_v3(df, "score_below", score - 1)
    assert (fired_above, fired_above_no) == (True, False)
    assert (fired_below, fired_below_no) == (True, False)
    assert obs_above == obs_below == score


def test_evaluate_v3_rvol_matches_engine():
    from stocklens import volume as _vol

    df = _frame()
    rvol = _vol.relative_volume_analysis(df).get("current")
    assert rvol is not None
    fired_hi, obs, _ = _eval_v3(df, "rvol_above", rvol + 1)
    fired_lo, _, _ = _eval_v3(df, "rvol_above", rvol - 1)
    assert (fired_hi, fired_lo) == (False, True)
    assert obs == rvol


def test_evaluate_v3_breakout_matches_engine():
    df = _frame(seed=17, drift=0.3, vol=0.7)
    events = ta.detect_breakouts(df, ta.strength_levels(df))
    cutoff = df.index[max(0, len(df) - 10)].isoformat()
    expect_up = any(e.get("type") == "breakout" and e.get("volume_confirmed")
                    and str(e.get("ts", "")) >= cutoff for e in events)
    expect_dn = any(e.get("type") == "breakdown" and e.get("volume_confirmed")
                    and str(e.get("ts", "")) >= cutoff for e in events)
    fired_up, _, _ = _eval_v3(df, "breakout_above", 0.0)
    fired_dn, _, _ = _eval_v3(df, "breakdown_below", 0.0)
    assert fired_up is expect_up
    assert fired_dn is expect_dn


def test_evaluate_v3_vwap_matches_engine():
    from stocklens import vwap as _vw

    df = _frame()
    session = _vw.vwap_analysis(df).get("session") or {}
    vwap_price = session.get("vwap")
    assert vwap_price is not None
    close = float(df["close"].iloc[-1])
    expect = close > vwap_price
    fired, obs, _ = _eval_v3(df, "vwap_above", 0.0)
    assert fired is expect
    assert obs == vwap_price


def test_evaluate_v3_regime_matches_engine():
    from stocklens import regime as _reg

    bench = _frame(seed=5, drift=0.15, vol=0.6)   # trending benchmark
    sym = _frame(seed=9, drift=0.02, vol=0.9)
    actual = _reg.detect_regime(bench, symbol_frame=sym).get("regime")
    assert actual in alerts.REGIME_LABELS

    def bench_fetch(_sym):
        return bench

    fired_match, _, detail = alerts._evaluate_v3(
        {"symbol": "TEST", "condition": "regime", "threshold": 0.0, "param": actual},
        "regime", "TEST", 0.0, actual,
        lambda _s: sym, bench_fetch,
    )
    fired_other, _, _ = alerts._evaluate_v3(
        {"symbol": "TEST", "condition": "regime", "threshold": 0.0,
         "param": "high_vol" if actual != "high_vol" else "bullish"},
        "regime", "TEST", 0.0,
        "high_vol" if actual != "high_vol" else "bullish",
        lambda _s: sym, bench_fetch,
    )
    assert fired_match is True
    assert fired_other is False
    assert actual in detail


def test_evaluate_v3_errors_are_recorded_not_fatal():
    df = _frame()
    boom = RuntimeError("feed down")
    fired, obs, detail = _eval_v3(df, "score_above", 50.0, fetch_error=boom)
    assert fired is False and obs is None
    assert "fetch failed" in detail and "feed down" in detail

    # empty history
    fired, obs, detail = _eval_v3(pd.DataFrame(), "score_above", 50.0)
    assert fired is False and "no history" in detail


def test_check_alerts_v3_end_to_end_with_cooldown(db_path):
    df = _frame()
    score = ta.technical_score(df).get("score")
    alerts.add_alert("TEST", "score_above", score - 1, path=db_path)

    fired = alerts.check_alerts(db_path, quote_fetch=lambda s: _quote(s),
                                indicator_fetch=lambda s: df)
    assert len(fired) == 1
    assert fired[0]["symbol"] == "TEST"

    # second run within the 12h cooldown must not re-fire
    fired2 = alerts.check_alerts(db_path, quote_fetch=lambda s: _quote(s),
                                 indicator_fetch=lambda s: df)
    assert fired2 == []


# --------------------------------------------------------------------------- #
# /api/ta/{symbol} route
# --------------------------------------------------------------------------- #
def _patch_history(monkeypatch, df):
    monkeypatch.setattr(
        data, "fetch_history",
        lambda sym, timeframe="1d", period=None: {
            "df": df, "meta": {}, "source": "yahoo",
            "fetched_at_utc": datetime.now(timezone.utc).isoformat()},
    )


def test_ta_endpoint_requires_auth(client):
    assert client.get("/api/ta/TEST").status_code == 401


def test_ta_endpoint_rejects_bad_input(client, monkeypatch):
    _patch_history(monkeypatch, _frame())
    _login(client)
    assert client.get("/api/ta/BAD$SYM").status_code == 400
    r = client.get("/api/ta/TEST?timeframes=9x")
    assert r.status_code == 400
    assert "unknown timeframes" in r.json()["detail"]
    r = client.get("/api/ta/TEST?timeframes=")
    assert r.status_code == 400


def test_ta_endpoint_returns_package(client, monkeypatch):
    df = _frame()
    _patch_history(monkeypatch, df)
    _login(client)
    r = client.get("/api/ta/TEST?timeframes=1d&validate=false")
    assert r.status_code == 200, r.text
    body = r.json()
    # frozen technical_package payload keys (contract §D)
    for key in ("symbol", "generated_at_utc", "source", "fetched_at_utc",
                "primary", "timeframes", "benchmarks", "relative_strength",
                "regime", "scenarios", "validation", "errors",
                "classification_legend"):
        assert key in body, f"missing payload key: {key}"
    assert body["symbol"] == "TEST"
    assert body["validation"] is None  # validate=false
    score = body["primary"]["score"]
    assert 0 <= score["score"] <= 100
    assert score["classification"] == "interpreted"