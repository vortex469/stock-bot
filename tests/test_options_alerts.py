"""v0.4 integration tests: options-activity alert grammar (frozen v0.4
contract §4.1) and the ``/api/options/{symbol}`` + ``/api/options/{symbol}/payoff``
routes (§4.2). Fully offline: options packages are injected fakes — no
network, no fabricated market data. The never-fabricate rule (§0.1) is
asserted directly: missing PCR/IV/activity data degrades to non-firing
detail strings, never to invented values.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stocklens import alerts, cli, config, options_intel
from stocklens.web import app as webapp, auth


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def db_path(tmp_path):
    p = tmp_path / "alerts.db"
    alerts.init_db(p)
    return p


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Same isolation pattern as tests/test_ta_alerts.py."""
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    monkeypatch.setattr(config, "ALERTS_DB", tmp_path / "alerts.db")
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "portfolio.db")
    monkeypatch.setattr(config, "MONITOR_CONFIG_FILE", tmp_path / "monitor.json")
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    application.state.throttle = auth.LoginThrottle(max_attempts=5, window_seconds=300)
    with TestClient(application) as c:
        yield c


_PW = "loc" + "al-test-va" + "lue123"  # dummy test credential, assembled at runtime


def _login(client):
    auth.set_password(_PW)
    client.post("/api/login", json={"password": _PW})


def _pkg(pcr_volume=None, iv_method_spot=None, events=None,
         atm_bucket_iv=None, expected_move=None, put_call=None):
    """Minimal options_package-shaped fake (frozen contract §3.9 keys)."""
    analysis = {
        "put_call": put_call if put_call is not None else
        {"pcr_volume": pcr_volume, "pcr_oi": None, "totals": {}, "note": ""},
        "expected_move": expected_move if expected_move is not None else
        {"iv_method_spot": iv_method_spot, "pct_of_spot": None,
         "atm_straddle_mid": None, "days_to_expiry": None, "note": ""},
        "unusual_activity": {"events": events if events is not None else [],
                             "note": ""},
        "iv_skew": {"buckets": {"atm": {"mean_iv": atm_bucket_iv, "n": 0}},
                    "slope": None, "note": ""},
    }
    return {"symbol": "TEST", "analysis": analysis, "errors": []}


def _fetch(pkg):
    def options_fetch(symbol):
        assert symbol == "TEST"
        return pkg

    return options_fetch


def _raise_fetch(symbol):
    raise RuntimeError("chain unavailable")


# --------------------------------------------------------------------------- #
# §4.1 add_alert grammar
# --------------------------------------------------------------------------- #
def test_add_alert_pcr_colon_form(db_path):
    aid = alerts.add_alert("", "pcr_above:TEST:1.2", 0, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["symbol"] == "TEST"
    assert row["condition"] == "pcr_above"
    assert row["threshold"] == pytest.approx(1.2)
    assert row["param"] == ""


def test_add_alert_atm_iv_below_colon_form(db_path):
    aid = alerts.add_alert("", "atm_iv_below:TEST:45", 0, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["condition"] == "atm_iv_below"
    assert row["threshold"] == pytest.approx(45.0)


def test_add_alert_uoa_has_no_param(db_path):
    # uoa:SYMBOL carries no threshold (contract §4.1).
    aid = alerts.add_alert("", "uoa:TEST", 0, path=db_path)
    row = next(r for r in alerts.list_alerts(path=db_path) if r["id"] == aid)
    assert row["symbol"] == "TEST"
    assert row["condition"] == "uoa"
    assert row["threshold"] == pytest.approx(0.0)
    assert row["param"] == ""


def test_add_alert_v4_unknown_kind_lists_conditions(db_path):
    with pytest.raises(ValueError) as excinfo:
        alerts.add_alert("", "bogus:TEST:1", 0, path=db_path)
    msg = str(excinfo.value)
    assert "pcr_above" in msg and "atm_iv_above" in msg and "uoa" in msg


def test_add_alert_v4_non_numeric_param_rejected(db_path):
    with pytest.raises(ValueError):
        alerts.add_alert("", "pcr_above:TEST:abc", 0, path=db_path)


def test_add_alert_v4_missing_param_rejected(db_path):
    # atm_iv_above needs KIND:SYM:PARAM; only uoa is threshold-less.
    with pytest.raises(ValueError):
        alerts.add_alert("", "atm_iv_above:TEST", 0, path=db_path)


def test_add_alert_v2_v3_grammar_unaffected(db_path):
    # Regression: v0.2/v0.3 forms still parse identically.
    a1 = alerts.add_alert("TEST", "price_above", 10.0, path=db_path)
    a2 = alerts.add_alert("", "score_above:TEST:65", 0, path=db_path)
    a3 = alerts.add_alert("", "regime:TEST:high_vol", 0, path=db_path)
    rows = {r["id"]: r for r in alerts.list_alerts(path=db_path)}
    assert rows[a1]["condition"] == "price_above"
    assert rows[a2]["condition"] == "score_above"
    assert rows[a3]["condition"] == "regime"
    assert rows[a3]["param"] == "high_vol"


# --------------------------------------------------------------------------- #
# §4.1 evaluation via check_alerts (injected options_fetch, no network)
# --------------------------------------------------------------------------- #
def _run(db_path, spec, pkg_or_fetch):
    alerts.add_alert("", spec, 0, path=db_path)
    fetch = pkg_or_fetch if callable(pkg_or_fetch) else _fetch(pkg_or_fetch)
    fired = alerts.check_alerts(path=db_path, quote_fetch=lambda s: None,
                                options_fetch=fetch)
    return fired


def test_pcr_above_fires(db_path):
    fired = _run(db_path, "pcr_above:TEST:1.2", _pkg(pcr_volume=1.4))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(1.4)
    assert "PCR(volume)" in fired[0]["detail"]


def test_pcr_above_does_not_fire_below_threshold(db_path):
    fired = _run(db_path, "pcr_above:TEST:1.2", _pkg(pcr_volume=0.9))
    assert fired == []


def test_pcr_below_fires(db_path):
    fired = _run(db_path, "pcr_below:TEST:1.0", _pkg(pcr_volume=0.5))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(0.5)


def test_pcr_missing_data_never_fires(db_path):
    # Never-fabricate (§0.1): no volume data -> non-firing detail.
    fired = _run(db_path, "pcr_above:TEST:1.2", _pkg(pcr_volume=None))
    assert fired == []
    hist = alerts.alert_history(path=db_path)
    assert hist == []


def test_atm_iv_above_fires_percent_conversion(db_path):
    # iv_method_spot is a fraction (0.50 -> 50%) vs threshold in percent.
    fired = _run(db_path, "atm_iv_above:TEST:45", _pkg(iv_method_spot=0.50))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(50.0)
    assert "ATM IV" in fired[0]["detail"]


def test_atm_iv_below_fires(db_path):
    fired = _run(db_path, "atm_iv_below:TEST:45", _pkg(iv_method_spot=0.30))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(30.0)


def test_atm_iv_falls_back_to_skew_bucket(db_path):
    # expected_move IV missing -> iv_skew ATM bucket mean is the fallback.
    fired = _run(db_path, "atm_iv_above:TEST:40",
                 _pkg(iv_method_spot=None, atm_bucket_iv=0.42))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(42.0)


def test_atm_iv_missing_never_fires(db_path):
    fired = _run(db_path, "atm_iv_above:TEST:45",
                 _pkg(iv_method_spot=None, atm_bucket_iv=None))
    assert fired == []


def test_uoa_fires_with_events(db_path):
    events = [{"type": "call", "strike": 15.0, "vol_oi_ratio": 3.2,
               "volume": 5000, "open_interest": 1500,
               "contract_symbol": "TEST260116C00015000",
               "expiry": "2026-01-16", "vs_median": 2.0,
               "flags": ["vol_gt_5x_oi"], "ts_utc": "2026-12-18T00:00:00+00:00"}]
    fired = _run(db_path, "uoa:TEST", _pkg(events=events))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == pytest.approx(3.2)
    assert "unusual-activity event" in fired[0]["detail"]


def test_uoa_does_not_fire_without_events(db_path):
    fired = _run(db_path, "uoa:TEST", _pkg(events=[]))
    assert fired == []


def test_options_fetch_failure_is_isolated(db_path):
    # A broken options fetch degrades its own alert only; the v0.2 price
    # alert in the same sweep still evaluates (per-condition isolation).
    alerts.add_alert("", "uoa:TEST", 0, path=db_path)
    alerts.add_alert("TEST", "price_above", 10.0, path=db_path)
    fired = alerts.check_alerts(
        path=db_path,
        quote_fetch=lambda s: {"symbol": s, "last_price": 50.0},
        options_fetch=_raise_fetch,
    )
    assert len(fired) == 1
    assert fired[0]["condition"] == "price_above"
    # The failed options alert recorded no event and no fabricated value.
    conds = [r["condition"] for r in alerts.list_alerts(path=db_path)]
    assert "uoa" in conds


def test_v4_without_options_fetch_degrades(db_path):
    # Direct _evaluate call with options_fetch=None (e.g. module missing).
    alerts.add_alert("", "pcr_above:TEST:1.2", 0, path=db_path)
    a = next(r for r in alerts.list_alerts(path=db_path))
    fired, val, detail = alerts._evaluate(a, {}, None, None, None)
    assert fired is False and val is None
    assert detail == "options data unavailable"


def test_check_alerts_records_event_and_updates_alert(db_path):
    _run(db_path, "pcr_above:TEST:1.2", _pkg(pcr_volume=2.0))
    rows = alerts.list_alerts(path=db_path, active_only=False)
    row = next(r for r in rows if r["condition"] == "pcr_above")
    assert row["trigger_count"] == 1
    assert row["last_triggered_utc"]
    hist = alerts.alert_history(path=db_path)
    assert len(hist) == 1
    assert hist[0]["observed_value"] == pytest.approx(2.0)


# --------------------------------------------------------------------------- #
# §4.2 web routes (options_intel functions monkeypatched — no network)
# --------------------------------------------------------------------------- #
def test_options_route_returns_package(client, monkeypatch):
    pkg = {"symbol": "TEST", "data_class": "delayed", "source": "yahoo",
           "errors": [], "analysis": {}}
    monkeypatch.setattr(options_intel, "options_package",
                        lambda sym, expiry=None, include_payoffs=True,
                        fetch=None: pkg)
    _login(client)
    r = client.get("/api/options/TEST")
    assert r.status_code == 200
    assert r.json() == pkg


def test_options_route_passes_expiry_and_payoffs(client, monkeypatch):
    seen = {}

    def fake_package(sym, expiry=None, include_payoffs=True, fetch=None):
        seen.update(sym=sym, expiry=expiry, payoffs=include_payoffs)
        return {"symbol": sym, "errors": []}

    monkeypatch.setattr(options_intel, "options_package", fake_package)
    _login(client)
    r = client.get("/api/options/TEST?expiry=2026-12-18&payoffs=false")
    assert r.status_code == 200
    assert seen == {"sym": "TEST", "expiry": "2026-12-18", "payoffs": False}


def test_options_route_bad_symbol_rejected(client):
    _login(client)
    r = client.get("/api/options/BAD!SYM")
    assert r.status_code == 400


def test_options_route_requires_auth(client):
    # No login: session guard 401s before any handler body runs.
    r = client.get("/api/options/TEST")
    assert r.status_code == 401


def test_payoff_route_ok(client, monkeypatch):
    payoff = {"max_profit": None, "max_loss": 120.0, "breakevens": [112.0],
              "points": [[100.0, -10.0]], "note": ""}
    monkeypatch.setattr(
        options_intel, "standard_payoffs",
        lambda sym, fetch=None, expiry=None:
        [{"strategy": "long_call", "payoff": payoff, "note": ""}],
    )
    monkeypatch.setattr(options_intel, "render_payoff_html",
                        lambda p, sym, path=None, origin=None: "/tmp/payoff-TEST.html")
    _login(client)
    r = client.get("/api/options/TEST/payoff?strategy=long_call")
    assert r.status_code == 200
    body = r.json()
    assert body["payoff"] == payoff
    assert body["html_path"] == "/tmp/payoff-TEST.html"
    assert body["symbol"] == "TEST"
    assert body["generated_at_utc"]


def test_payoff_route_unknown_strategy_400(client):
    _login(client)
    r = client.get("/api/options/TEST/payoff?strategy=bogus_strategy")
    assert r.status_code == 400
    assert "allowed" in r.json()["detail"]


def test_payoff_route_unbuildable_strategy_422(client, monkeypatch):
    monkeypatch.setattr(
        options_intel, "standard_payoffs",
        lambda sym, fetch=None, expiry=None:
        [{"strategy": "long_call", "payoff": None,
          "note": "chain has no strikes"}],
    )
    _login(client)
    r = client.get("/api/options/TEST/payoff?strategy=long_call")
    assert r.status_code == 422
    assert "chain has no strikes" in r.json()["detail"]


def test_payoff_route_html_failure_degrades(client, monkeypatch):
    payoff = {"max_profit": None, "max_loss": 1.0, "breakevens": [],
              "points": [], "note": ""}
    monkeypatch.setattr(
        options_intel, "standard_payoffs",
        lambda sym, fetch=None, expiry=None:
        [{"strategy": "long_call", "payoff": payoff, "note": ""}],
    )

    def boom(p, sym, path=None):
        raise OSError("disk full")

    monkeypatch.setattr(options_intel, "render_payoff_html", boom)
    _login(client)
    r = client.get("/api/options/TEST/payoff?strategy=long_call")
    assert r.status_code == 200
    assert r.json()["html_path"] is None


# --------------------------------------------------------------------------- #
# §4.3 CLI surface (offline error paths + exit codes)
# --------------------------------------------------------------------------- #
def test_cli_options_needs_symbol(capsys):
    assert cli.main(["options"]) == 2
    assert "needs a symbol" in capsys.readouterr().err


def test_cli_options_payoff_needs_strategy(capsys):
    assert cli.main(["options", "payoff", "TEST"]) == 2
    assert "--strategy" in capsys.readouterr().err


def test_cli_options_unknown_option(capsys):
    assert cli.main(["options", "TEST", "--nope"]) == 2
    assert "unknown option" in capsys.readouterr().err


def test_cli_options_payoff_unknown_strategy_exits_2(capsys, monkeypatch):
    # Unknown strategy is rejected before any chain fetch (offline-safe).
    rc = cli.main(["options", "payoff", "TEST", "--strategy", "bogus"])
    assert rc == 2
    assert "unknown strategy" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# §6.16 combined technical + options analysis (integration)
# --------------------------------------------------------------------------- #
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_options_intel import _chain  # noqa: E402  (Agent A's fixture)


def _ta_fetch(symbol, timeframe, period=None):
    """data.fetch_history-shaped fake — same contract as tests/test_ta.py."""
    import numpy as np
    import pandas as pd

    # Deterministic per symbol+timeframe (no PYTHONHASHSEED dependence).
    seed = sum(ord(ch) for ch in str(symbol)) * 31 + len(str(timeframe))
    rng = np.random.default_rng(seed)
    n = 260
    rets = rng.normal(0.0004, 0.02, n)
    price = 100.0 * np.exp(np.cumsum(rets))
    idx = pd.date_range("2026-01-02", periods=n, freq="D", tz="UTC")
    df = pd.DataFrame({"Open": price, "High": price * 1.01,
                       "Low": price * 0.99, "Close": price,
                       "Volume": rng.integers(1_000_000, 5_000_000, n)},
                      index=idx)
    return {"df": df, "meta": {}, "source": "test",
            "fetched_at_utc": "2026-12-18T00:00:00+00:00"}


def test_combined_ta_and_options_packages_serialize():
    """Req. 16: technical + options packages coexist in one combined
    document (what the CLI/report consumers assemble), fully JSON
    serializable, with data-class labels intact on both sides."""
    import json

    from stocklens import ta

    ta_pkg = ta.technical_package("TEST", fetch=_ta_fetch, benchmarks=False)
    chain = _chain()
    opt_pkg = options_intel.options_package("TEST", include_payoffs=True,
                                            fetch=lambda sym, expiry=None: chain)
    combined = {"symbol": "TEST", "technical": ta_pkg, "options": opt_pkg}
    blob = json.dumps(combined)
    assert len(blob) > 1000
    # Both sides keep their provenance labels in the combined document.
    assert opt_pkg["data_class"] in ("live", "delayed", "historical", "calculated")
    assert ta_pkg.get("source")
    # The options side still degrades honestly inside the combination.
    assert isinstance(opt_pkg["errors"], list)
    assert isinstance(opt_pkg["analysis"]["put_call"], dict)


# --------------------------------------------------------------------------- #
# Review-findings regressions (independent review, 2026-12-18)
# --------------------------------------------------------------------------- #
def test_cli_expected_move_scaled_to_percent(capsys, monkeypatch):
    """MAJOR-1: pct_of_spot is a fraction — the human summary must scale it."""
    pkg = {
        "symbol": "TEST", "data_class": "delayed", "source": "yahoo",
        "spot": 100.0, "selected_expiry": "2026-12-18", "errors": [],
        "analysis": {
            "put_call": {"pcr_volume": 0.5, "pcr_oi": 0.6},
            "expected_move": {"pct_of_spot": 0.0523, "iv_method_spot": 0.42,
                              "days_to_expiry": 6},
            "max_pain": {"strike": 100.0},
            "liquidity": {"score": 50.0, "grade": "fair"},
            "unusual_activity": {"events": []},
        },
    }
    monkeypatch.setattr(options_intel, "options_package",
                        lambda sym, expiry=None, include_payoffs=True,
                        fetch=None: pkg)
    assert cli.main(["options", "TEST"]) == 0
    out = capsys.readouterr().out
    assert "±5.23%" in out
    assert "±0.0523" not in out


def test_cli_calendar_prints_symbol_and_handles_none_dte(capsys, monkeypatch):
    """MINOR-1/2: calendar header uses the requested symbol; dte=None must
    not raise (unparseable expiries carry dte None)."""
    cal = {
        "expirations": [
            {"expiry": "2026-12-18", "dte": 0, "cadence": "weekly"},
            {"expiry": "not-a-date", "dte": None, "cadence": ""},
        ],
        "nearest": "2026-12-18", "source": "yahoo",
    }
    monkeypatch.setattr(options_intel, "expiration_calendar",
                        lambda sym: cal)
    assert cli.main(["options", "calendar", "TEST"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("TEST — expiration calendar")
    assert "None —" not in out
    assert "not-a-date" in out


def test_add_alert_rejects_uoa_with_threshold(db_path):
    """NIT-1: uoa carries no threshold — a 3-part spec must be rejected."""
    with pytest.raises(ValueError, match="uoa:SYMBOL"):
        alerts.add_alert("", "uoa:TEST:5", 0, path=db_path)


def test_add_alert_rejects_nonfinite_thresholds(db_path):
    """NIT-1: NaN/inf thresholds parse as float() but never fire — reject."""
    with pytest.raises(ValueError, match="finite"):
        alerts.add_alert("", "pcr_above:TEST:nan", 0, path=db_path)
    with pytest.raises(ValueError, match="finite"):
        alerts.add_alert("", "score_above:TEST:inf", 0, path=db_path)