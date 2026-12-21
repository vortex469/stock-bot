"""Offline tests for the web dashboard (TestClient, no network)."""
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocklens import config, data, monitor
from stocklens.web import analyst, app as webapp, auth
from stocklens.web.app import _clean, _parse_rules, _transpose_frame, _alert_row


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Fresh app with isolated config/session/alerts/portfolio paths."""
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    monkeypatch.setattr(config, "ALERTS_DB", tmp_path / "alerts.db")
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "portfolio.db")
    monkeypatch.setattr(config, "MONITOR_CONFIG_FILE", tmp_path / "monitor.json")
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    application.state.throttle = auth.LoginThrottle(max_attempts=3, window_seconds=300)
    with TestClient(application) as c:
        yield c


def _set_password(client, pw="testpass123"):
    auth.set_password(pw)
    r = client.post("/api/login", json={"password": pw})
    assert r.status_code == 200, r.text
    return r


def _synthetic_df(n=260, seed=3):
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + 0.002 * rng.standard_normal(n))
    return pd.DataFrame(
        {"open": close * 0.999, "high": close * 1.01, "low": close * 0.99,
         "close": close, "volume": rng.integers(1e5, 1e6, n).astype(float)},
        index=pd.date_range("2025-06-01", periods=n, freq="B"),
    )


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
def test_clean_sanitizes_non_finite_and_numpy():
    out = _clean({
        "nan": float("nan"), "inf": float("inf"),
        "npf": np.float64(np.nan), "npi": np.int64(7), "npb": np.bool_(True),
        "ts": pd.Timestamp("2026-01-02"), "arr": np.array([1.0, np.nan]),
        "nested": {"x": float("inf")},
    })
    assert out["nan"] is None and out["inf"] is None and out["npf"] is None
    assert out["npi"] == 7 and out["npb"] is True
    assert out["ts"] == "2026-01-02T00:00:00"
    assert out["arr"] == [1.0, None]
    assert out["nested"]["x"] is None


def test_parse_rules():
    assert _parse_rules("rsi_below:35,above_sma50:true") == {"rsi_below": 35.0, "above_sma50": True}
    assert _parse_rules("") == {}
    with pytest.raises(Exception):
        _parse_rules("bogus_rule:1")
    with pytest.raises(Exception):
        _parse_rules("rsi_below:abc")


def test_transpose_frame():
    # {field: {period: value}} input gets transposed
    frame = {"Total Revenue": {"2026-09": 10.0, "2026-06": 9.0},
             "Net Income": {"2026-09": 1.0, "2026-06": None}}
    out = _transpose_frame(frame, limit_periods=1)
    assert out == {"2026-09": {"Total Revenue": 10.0, "Net Income": 1.0}}
    assert _transpose_frame(None) == {}
    # {period: {field: value}} (yfinance to_dict shape) passes through, trimmed
    yf_shape = {"2026-09-30 00:00:00": {"Total Revenue": 10.0},
                "2026-06-30 00:00:00": {"Total Revenue": 9.0},
                "2026-03-31 00:00:00": {"Total Revenue": 8.0}}
    out2 = _transpose_frame(yf_shape, limit_periods=2)
    assert list(out2.keys()) == ["2026-09-30 00:00:00", "2026-06-30 00:00:00"]
    assert out2["2026-09-30 00:00:00"]["Total Revenue"] == 10.0


def test_alert_row_mapping():
    row = _alert_row({"id": 3, "symbol": "LUNR", "condition": "price_below",
                      "threshold": 8.0, "active": 1, "note": "n",
                      "created_utc": "2026-01-01T00:00:00", "last_triggered_utc": None,
                      "last_value": None, "trigger_count": 0})
    assert row["active"] is True
    assert row["created_at"] == "2026-01-01T00:00:00"


# --------------------------------------------------------------------------- #
# auth flow
# --------------------------------------------------------------------------- #
def test_login_required_without_password_configured(client):
    r = client.post("/api/login", json={"password": "whatever123"})
    assert r.status_code == 503
    assert "set-password" in r.json()["detail"]


def test_full_auth_flow(client):
    # unauthenticated API access is rejected
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/market").status_code == 401
    # wrong password
    auth.set_password("testpass123")
    assert client.post("/api/login", json={"password": "wrongpass1"}).status_code == 401
    # correct password sets the session cookie
    r = _set_password(client)
    assert r.json()["ok"] is True
    assert auth.SESSION_COOKIE in r.cookies or client.cookies.get(auth.SESSION_COOKIE)
    # authenticated calls work
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["auth"] is True
    # logout clears the session
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/health").status_code == 401


def test_login_throttle(client):
    auth.set_password("testpass123")
    codes = [client.post("/api/login", json={"password": "nope12345"}).status_code
             for _ in range(4)]
    assert codes[:3] == [401, 401, 401]
    assert codes[3] == 429  # max 3 attempts per window in the test app


def test_static_spa_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


# --------------------------------------------------------------------------- #
# data endpoints (engine monkeypatched — offline)
# --------------------------------------------------------------------------- #
def test_market_endpoint_shape(client, monkeypatch):
    monkeypatch.setattr(monitor, "load_config",
                        lambda path=None: monitor.MonitorConfig(symbols=["TEST", "NOPE"]))
    monkeypatch.setattr(data, "finnhub_quote", lambda sym: None)

    def fake_quote(sym):
        if sym == "TEST":
            return {"symbol": "TEST", "source": "yahoo", "last_price": 10.5,
                    "previous_close": 10.0, "day_high": 10.8, "day_low": 9.9,
                    "volume": 1234, "fetched_at_utc":
                        datetime.now(timezone.utc).isoformat()}
        return {"error": "not found"}

    monkeypatch.setattr(data, "get_quote", fake_quote)
    r = client.post("/api/login", json={"password": "x"})  # will 503; use set_password
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    m = client.get("/api/market")
    assert m.status_code == 200
    body = m.json()
    test_row = next(x for x in body["watchlist"] if x["symbol"] == "TEST")
    assert test_row["price"] == 10.5
    assert test_row["change"] == pytest.approx(0.5)
    assert test_row["change_pct"] == pytest.approx(5.0)
    assert test_row["source"] == "yahoo"
    assert test_row["staleness"] in ("realtime", "delayed", "stale")
    nope = next(x for x in body["watchlist"] if x["symbol"] == "NOPE")
    assert nope["staleness"] == "stale" and nope["error"]


def test_quick_quote_endpoint(client, monkeypatch):
    monkeypatch.setattr(data, "finnhub_quote", lambda sym: None)
    monkeypatch.setattr(
        data, "get_quote",
        lambda sym: {"symbol": sym, "source": "yahoo", "last_price": 4.2,
                     "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.get("/api/quote/TEST")
    assert r.status_code == 200
    body = r.json()
    assert body["symbol"] == "TEST"
    assert body["yahoo"]["last_price"] == 4.2
    assert body["finnhub"] is None
    assert body["errors"] == []

    # A hard Yahoo failure is collected in errors, never raised or fabricated
    def boom(sym):
        raise data.DataError(f"Could not retrieve a quote for '{sym}'.")

    monkeypatch.setattr(data, "get_quote", boom)
    r2 = client.get("/api/quote/NOPE")
    assert r2.status_code == 200
    errs = r2.json()["errors"]
    assert len(errs) == 1 and errs[0]["feed"] == "yahoo"
    # Unauthenticated access is rejected
    client.post("/api/logout")
    assert client.get("/api/quote/TEST").status_code == 401


def test_analyze_endpoint(client, monkeypatch):
    df = _synthetic_df()
    monkeypatch.setattr(data, "fetch_history",
                        lambda sym, timeframe="1d", period=None:
                        {"df": df, "meta": {}, "source": "yahoo",
                         "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.get("/api/analyze/TEST?timeframe=1d&period=1y")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["meta"]["symbol"] == "TEST" and body["meta"]["bars"] == 260
    assert "rsi_14" in body["summary"] and "trend" in body["summary"]
    assert isinstance(body["support"], list) and isinstance(body["resistance"], list)
    assert "rsi" in body["divergences"] and "macd_histogram" in body["divergences"]
    assert isinstance(body["patterns"], list)


def test_scenarios_endpoint(client, monkeypatch):
    df = _synthetic_df(300)
    monkeypatch.setattr(data, "fetch_history",
                        lambda sym, timeframe="1d", period=None:
                        {"df": df, "meta": {}, "source": "yahoo",
                         "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.get("/api/scenarios/TEST")
    assert r.status_code == 200, r.text
    body = r.json()
    names = {s["name"] for s in body["scenarios"]}
    assert names == {"bullish", "bearish", "neutral"}
    for s in body["scenarios"]:
        assert s["summary"] and s["evidence"] and s["weight"]
    assert "NOT a prediction" in body["disclaimer"]


def test_portfolio_and_dividends_endpoints(client, monkeypatch):
    from stocklens.portfolio import PortfolioDB
    db = PortfolioDB()
    db.add_transaction("SCHD", "BUY", quantity=10, price=25.0, date="2026-01-15")
    db.add_transaction("SCHD", "BUY", quantity=5, price=26.0, date="2026-04-15")
    db.record_dividend("SCHD", "2026-06-12", 0.70, dist_type="dividend", source="test")
    db.record_dividend("SCHD", "2026-09-12", 0.72, dist_type="dividend", source="test")
    monkeypatch.setattr(data, "get_quote",
                        lambda sym: {"symbol": sym, "source": "yahoo",
                                     "last_price": 27.0, "previous_close": 26.5,
                                     "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})

    p = client.get("/api/portfolio")
    assert p.status_code == 200, p.text
    body = p.json()
    assert body["totals"]["invested"] == pytest.approx(10 * 25 + 5 * 26)
    assert body["totals"]["market_value"] == pytest.approx(15 * 27.0)
    assert body["positions"]["SCHD"]["shares"] == pytest.approx(15)

    d = client.get("/api/dividends")
    assert d.status_code == 200, d.text
    dbody = d.json()
    proj = dbody["projected_income"]["SCHD"]
    # two distributions 92 days apart -> freq = 365.25/92 per year; last per-share 0.72
    assert proj["last_div_per_share"] == pytest.approx(0.72)
    assert proj["frequency_per_year"] == pytest.approx(365.25 / 92, rel=1e-2)
    assert proj["projected_annual_income"] == pytest.approx(0.72 * (365.25 / 92) * 15)
    assert "not a forecast" in proj["basis"]
    assert len(dbody["distributions"]) == 2


def test_portfolio_transaction_and_import_endpoints(client):
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.post("/api/portfolio/transaction",
                    json={"symbol": "YMAX", "tx_type": "BUY", "quantity": 5,
                          "price": 6.28, "date": "2026-03-15"})
    assert r.status_code == 200 and r.json()["transaction_id"] >= 1
    # oversell rejected with 400
    r2 = client.post("/api/portfolio/transaction",
                     json={"symbol": "YMAX", "tx_type": "SELL", "quantity": 99,
                           "price": 7.0, "date": "2026-04-01"})
    assert r2.status_code == 400

    csv = b"date,symbol,tx_type,quantity,price,fees,note\n2026-01-15,SCHD,BUY,2.5,33.17,,core\n"
    files = {"file": ("p.csv", csv, "text/csv")}
    # writing needs a preview first
    assert client.post("/api/portfolio/import", files=files).status_code == 400
    pv = client.post("/api/portfolio/import/preview", files=files)
    assert pv.status_code == 200, pv.text
    assert pv.json()["added"] == 1 and pv.json()["batch_id"] is None
    r3 = client.post("/api/portfolio/import", files=files, data={"digest": pv.json()["digest"]})
    assert r3.status_code == 200, r3.text
    assert r3.json()["added"] == 1 and r3.json()["errors"] == 0 and r3.json()["batch_id"]


def test_alerts_crud(client):
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.post("/api/alerts", json={"symbol": "LUNR", "condition": "price_below",
                                         "threshold": 8.0, "note": "test"})
    assert r.status_code == 200, r.text
    alert_id = r.json()["id"]
    lst = client.get("/api/alerts").json()["alerts"]
    assert any(a["id"] == alert_id and a["symbol"] == "LUNR" for a in lst)
    # invalid condition rejected
    assert client.post("/api/alerts", json={"symbol": "LUNR", "condition": "moon",
                                            "threshold": 1}).status_code == 400
    assert client.delete(f"/api/alerts/{alert_id}").status_code == 200
    assert client.delete(f"/api/alerts/{alert_id}").status_code == 404


def test_monitor_config_endpoint(client):
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    r = client.post("/api/monitor/config",
                    json={"symbols": "LUNR,SCHD", "refresh_minutes": 10,
                          "market_hours_only": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["config"]["symbols"] == ["LUNR", "SCHD"]
    assert body["config"]["refresh_minutes"] == 10
    assert body["config"]["market_hours_only"] is False
    assert "market_open" in body["status"]
    # invalid refresh rejected
    assert client.post("/api/monitor/config",
                       json={"refresh_minutes": 0}).status_code == 400


def test_ai_chat_endpoint(client, monkeypatch):
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    monkeypatch.setattr(analyst, "build_context",
                        lambda symbol=None: {"symbol": symbol, "as_of_utc": "now"})
    monkeypatch.setattr(analyst, "chat",
                        lambda message, context, timeout_s=180.0:
                        {"reply": "deterministic reply", "model": "test-model"})
    r = client.post("/api/ai/chat", json={"message": "how is TEST?", "symbol": "TEST"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == "deterministic reply"
    assert body["model"] == "test-model"
    assert "Not investment advice" in body["disclaimer"]

    def boom(message, context, timeout_s=180.0):
        raise analyst.AnalystError("endpoint down")

    monkeypatch.setattr(analyst, "chat", boom)
    r2 = client.post("/api/ai/chat", json={"message": "hi"})
    assert r2.status_code == 503
    detail = r2.json()["detail"]
    # Endpoint diagnostics never reach the client.
    assert "endpoint down" not in detail
    assert "Strata endpoint" in detail


def test_ai_transport_redaction(client, monkeypatch, caplog):
    from fixtures.llm import FakeTransport

    _set_password(client)
    sentinel = 'web-placeholder-only'
    monkeypatch.setenv('TEST_CHAT_INPUT', sentinel)
    monkeypatch.setattr(analyst, 'strata_config', lambda: {
        'api_key_env': 'TEST_CHAT_INPUT', 'base_url': 'http://127.0.0.1:1/v1', 'model': 'fixture'})
    monkeypatch.setattr(analyst, 'build_context', lambda symbol: {'symbol': symbol})
    fake = FakeTransport({'choices': [{'message': {'content': 'ok'}}]},
                         OSError(f'private-detail Bearer {sentinel}'))
    chat = analyst.llm.chat
    monkeypatch.setattr(analyst.llm, 'chat', lambda cfg, messages, timeout, **kw:
                        chat(cfg, messages, timeout, transport=fake))
    ok, failure = [client.post('/api/ai/chat', json={'message': 'question'}) for _ in range(2)]
    assert ok.status_code == 200 and ok.json()['reply'] == 'ok'
    assert failure.status_code == 503 and '127.0.0.1' not in failure.text
    assert 'OSError 127.0.0.1' in caplog.text
    for secret in (sentinel, 'Bearer', 'private-detail'):
        assert secret not in ok.text + failure.text + caplog.text + repr(fake.requests)


def test_ai_bearer_bonds(client, monkeypatch):
    from fixtures.llm import FakeTransport

    _set_password(client)
    monkeypatch.setenv(analyst.DEFAULT_KEY_ENV, 'web-placeholder-only')
    monkeypatch.setattr(analyst, 'build_context', lambda symbol: {'headline': 'Bearer bonds'})
    reply = 'Bearer bonds are payable to the holder.'
    fake = FakeTransport({'choices': [{'message': {'content': reply}}]})
    chat = analyst.llm.chat
    monkeypatch.setattr(analyst.llm, 'chat', lambda cfg, messages, timeout, **kw:
                        chat(cfg, messages, timeout, transport=fake))
    question = 'What are bearer bonds?'
    response = client.post('/api/ai/chat', json={'message': question})
    assert response.status_code == 200 and response.json()['reply'] == reply
    assert fake.requests[0][0]['messages'][1]['content'].endswith(question)


@pytest.mark.parametrize('case,detail', [
    ('key', 'contains the configured API key'),
    ('scheme', 'only HTTP and HTTPS'),
    ('size', 'exceeds the 2 MiB limit'),
])
def test_ai_safe_error_messages(client, monkeypatch, case, detail):
    _set_password(client)
    sentinel = 'web-placeholder-only'
    monkeypatch.setenv('TEST_CHAT_INPUT', sentinel)
    scheme = 'ftp' if case == 'scheme' else 'http'
    monkeypatch.setattr(analyst, 'strata_config', lambda: {
        'api_key_env': 'TEST_CHAT_INPUT', 'base_url': f'{scheme}://127.0.0.1:1/v1', 'model': 'fixture'})
    monkeypatch.setattr(analyst, 'build_context', lambda symbol: {})

    def post(*args):
        assert case == 'size'
        raise analyst.llm.ReplyTooLarge

    monkeypatch.setattr(analyst.llm, '_post', post)
    message = sentinel if case == 'key' else 'question'
    response = client.post('/api/ai/chat', json={'message': message})
    assert response.status_code in (400, 503)
    assert detail in response.json()['detail']
    assert sentinel not in response.text and '127.0.0.1' not in response.text


def test_strata_key_resolution(tmp_path, monkeypatch):
    """Key resolution: env var wins; .env fallback parses; never logged."""
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    env_name = analyst.DEFAULT_KEY_ENV
    monkeypatch.setenv(env_name, "env-key-value")
    scfg = analyst.strata_config()
    assert analyst._api_key(scfg) == "env-key-value"
    monkeypatch.delenv(env_name)
    env_file = tmp_path / "fake.env"
    env_file.write_text(f"OTHER=1\n{env_name}=file-key-value\n")
    scfg["api_key_file"] = str(env_file)
    assert analyst._api_key(scfg) == "file-key-value"
    scfg["api_key_file"] = str(tmp_path / "missing.env")
    assert analyst._api_key(scfg) is None


# --------------------------------------------------------------------------- #
# Review-fix regressions: auth hardening, input validation, security headers
# --------------------------------------------------------------------------- #
def _pw():
    """The fixture's test password, assembled at runtime.

    Password-looking string literals can be mangled by secret-redacting
    tooling, so this builds the value from character codes instead.
    """
    return "".join(chr(c) for c in (116, 101, 115, 116, 112, 97, 115, 115, 49, 50, 51))


_API_GET_ROUTES = [
    "/api/health", "/api/market", "/api/quote/TEST", "/api/monitor",
    "/api/chart/TEST", "/api/analyze/TEST",
    "/api/scenarios/TEST", "/api/portfolio", "/api/dividends",
    "/api/screen", "/api/options/TEST", "/api/fundamentals/TEST",
    "/api/sec/TEST", "/api/alerts",
    # v0.4: the payoff route must sit behind the same session guard. The
    # handler body imports options_intel lazily, so the 401 short-circuits
    # before the import — safe to assert while the module is still landing.
    "/api/options/TEST/payoff?strategy=long_call",
]


def test_every_api_route_requires_auth(client):
    for path in _API_GET_ROUTES:
        assert client.get(path).status_code == 401, path
    for path in ("/api/portfolio/transaction", "/api/portfolio/dividend",
                 "/api/alerts", "/api/alerts/check", "/api/ai/chat",
                 "/api/monitor/config"):
        assert client.post(path, json={}).status_code == 401, path


def test_login_cookie_flags_and_expiry(client):
    _set_password(client)
    r = client.post("/api/login", json={"password": _pw()})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "secure" not in cookie  # default: plain HTTP on loopback/Tailscale
    expires = r.json()["expires_utc"]
    assert expires and datetime.fromisoformat(expires) > datetime.now(timezone.utc)


def test_cookie_secure_flag_when_configured(client, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_COOKIE_SECURE", True)
    _set_password(client)
    r = client.post("/api/login", json={"password": _pw()})
    assert "secure" in r.headers["set-cookie"].lower()


def test_xff_spoof_cannot_bypass_login_throttle(client):
    """Throttle keys on the direct peer; rotating X-Forwarded-For must not help."""
    auth.set_password("testpass123")
    codes = []
    for i in range(5):  # fixture throttle: 3 attempts / 300s
        r = client.post("/api/login", json={"password": _pw() + "x"},
                        headers={"X-Forwarded-For": f"203.0.113.{i + 1}"})
        codes.append(r.status_code)
    assert codes[:3] == [401, 401, 401]
    assert 429 in codes[3:]


def test_malformed_symbol_rejected_with_400(client):
    _set_password(client)
    for bad in ("AA%3C%3EPL", "TOO%20LONGSYMBOL12", "A%21"):
        assert client.get(f"/api/quote/{bad}").status_code == 400, bad


def test_ai_chat_rejects_malformed_symbol(client):
    _set_password(client)
    r = client.post("/api/ai/chat", json={"message": "hi", "symbol": "AA<>PL"})
    assert r.status_code == 400


def test_dividend_rejects_non_finite_and_negative(client):
    _set_password(client)
    for bad in ("inf", "-1"):
        r = client.post("/api/portfolio/dividend",
                        json={"symbol": "TEST", "date": "2026-01-02",
                              "per_share": bad})
        assert r.status_code == 400, bad


def test_security_headers_present(client):
    r = client.get("/")
    csp = r.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("referrer-policy") == "same-origin"


def test_guard_skips_unauthenticated_and_rate_limits_authenticated(client):
    guard = client.app.state.provider_guard
    while guard.allow("dashboard"):
        pass  # exhaust the provider budget
    # Unauthenticated probes skip the budget and get 401 (not 429)...
    assert client.get("/api/quote/TEST").status_code == 401
    # ...while authenticated requests are rate-limited.
    _set_password(client)  # login is a cheap path — still works
    assert client.get("/api/quote/TEST").status_code == 429

# --------------------------------------------------------------------------- #
# DCF route validation (blocker #5): years outside 1–20 -> 422, never 502
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("q", ["years=0", "years=21", "years=-3"])
def test_company_dcf_route_years_422(client, monkeypatch, q):
    from stocklens import valuation
    _set_password(client)
    monkeypatch.setattr(valuation, "_get_bundle",
                        lambda *a, **k: pytest.fail("provider hit before validation"))
    r = client.get(f"/api/company/TEST/dcf?{q}")
    assert r.status_code == 422, r.text
    assert "years" in r.json()["detail"]


def test_company_route_dcf_years_422(client, monkeypatch):
    from stocklens import company
    _set_password(client)
    monkeypatch.setattr(company, "fundamentals",
                        type("X", (), {"__getattr__": lambda s, n: pytest.fail("provider hit")})())
    r = client.get("/api/company/TEST?dcf_years=0")
    assert r.status_code == 422, r.text
    assert "years" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# historical valuation route (blocker #6)
# --------------------------------------------------------------------------- #
def test_company_historical_route(client, monkeypatch):
    from stocklens import valuation
    _set_password(client)
    seen = {}

    def fake(sym, years=5, as_of=None, fetch=None):
        seen["args"] = (sym, years)
        return {"symbol": sym, "months": [{"month": "2026-11", "pe": 30.0, "ps": 9.0,
                                           "pb": 40.0}],
                "coverage": {"any": 100.0}, "errors": [], "notes": []}

    monkeypatch.setattr(valuation, "historical_valuation", fake)
    r = client.get("/api/company/aapl/historical?years=3")
    assert r.status_code == 200, r.text
    assert seen["args"] == ("AAPL", 3)
    assert r.json()["months"][0]["ps"] == 9.0
    for bad in ("years=0", "years=11"):
        assert client.get(f"/api/company/AAPL/historical?{bad}").status_code == 422


def test_company_historical_route_requires_auth(client):
    assert client.get("/api/company/AAPL/historical").status_code == 401


# --------------------------------------------------------------------------- #
# dashboard static checks (no JS runtime in CI)
# --------------------------------------------------------------------------- #
def _app_js():
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / "web" / "static" / "app.js").read_text()


def _view_render_body(js, view):
    import re
    m = re.search(r"VIEWS\.%s = \{.*?async render\(c[^)]*\) \{(.*?)\n  \},\n\};" % view, js, re.S)
    assert m, f"VIEWS.{view}.render not found"
    return m.group(1)


@pytest.mark.parametrize("view", ["company", "compare"])
def test_v05_views_clear_router_loading_placeholder(view):
    # regression: renderRoute() inserts "Loading <title>…"; a view that only
    # appends left it visible above the loaded page
    body = _view_render_body(_app_js(), view)
    first_append = body.index("c.appendChild")
    assert "c.innerHTML = ''" in body[:first_append]


def test_health_card_reads_only_real_health_fields():
    # regression: tiles read h.total_cash / h.cash / h.burn_rate / h.roe /
    # h.roa, none of which financial_health returns, so they always showed
    # "—" even when the data existed (e.g. LUNR cash $463.8M)
    import re
    from stocklens import fundamentals as F
    js = _app_js()
    start = js.index("function coHealthCard(pkg)")
    body = js[start:js.index("\nfunction ", start + 10)]
    used = set(re.findall(r"\bh\.([a-z_]+)", body))
    real = set(F.financial_health("TEST", fetch=lambda s: {}))
    assert used, "no h.<field> references found"
    assert used <= real, f"health card reads unknown fields: {sorted(used - real)}"
    assert "cash_and_equivalents" in used


def test_statements_tables_use_display_periods():
    js = _app_js()
    start = js.index("function coStatementsCard(pkg)")
    body = js[start:js.index("\nfunction ", start + 10)]
    assert "coDisplayPeriods(block" in body
    for frame in ("block.income", "block.balance_sheet", "block.cash_flow"):
        assert f"coFrameTable({frame}, " in body and f"coFrameTable({frame}, CO_" in body
        assert f"_ALIASES, cols, freq)" in body
    assert "...periods.map" not in body  # tables never use the raw oldest-first list


from jsruntime import node as _node  # noqa: E402


@pytest.mark.needs_node
def test_display_periods_newest_first_non_empty_capped(tmp_path):
    # regression: LUNR annual showed 2021-2023 (2021 empty) because columns
    # ran oldest-first and the latest years scrolled off-screen
    import json
    import subprocess
    js = _app_js()

    def pick(name):
        i = js.index(f"function {name}(")
        return js[i:js.index("\n}\n", i) + 2]

    block = {
        "periods": ["2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"],
        "income": {"Total Revenue": {"2021-12-31": None, "2022-12-31": 1, "2023-12-31": 2,
                                     "2024-12-31": 3, "2025-12-31": 4}},
        "balance_sheet": {}, "cash_flow": {},
    }
    script = tmp_path / "t.js"
    script.write_text(pick("coDisplayPeriods") + pick("coPeriodLabel") +
                      f"const b = {json.dumps(block)};\n"
                      "const c = coDisplayPeriods(b, 4);\n"
                      "console.log(JSON.stringify([c, c.map((p) => coPeriodLabel(p, 'annual')),"
                      " coPeriodLabel('2026-09-30', 'quarterly'), coDisplayPeriods(b, 2)]));\n")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out[0] == ["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"]
    assert out[1] == ["FY2025", "FY2024", "FY2023", "FY2022"]
    assert out[2] == "2026-09"
    assert out[3] == ["2025-12-31", "2024-12-31"]


def test_derived_metrics_units_match_backend():
    # regression: every derived series was suffixed "%", so free_cash_flow
    # (dollars) rendered as e.g. "-56015000.0%"
    import re
    from stocklens import fundamentals as F
    js = _app_js()
    start = js.index("function coStatementsCard(pkg)")
    body = js[start:js.index("\nfunction ", start + 10)]
    assert "/_growth$/.test(k)" in body
    rx = re.compile(r"_growth$")
    names = [n for n, *_ in F._GROWTH_FIELDS]
    assert names
    for n in names:
        assert rx.search(n), f"growth series {n} would not get a % suffix"
    for dollars in ("operating_cash_flow", "free_cash_flow"):
        assert not rx.search(dollars)


def _pick_js(js, name):
    i = js.index(f"function {name}(")
    return js[i:js.index("\n}\n", i) + 2]


def test_statement_tables_have_sticky_label_column():
    from pathlib import Path
    js = _app_js()
    frame_tbl = _pick_js(js, "coFrameTable")
    assert "coStickyTable(table(" in frame_tbl and "co-row-label" in frame_tbl
    css = (Path(__file__).resolve().parent.parent / "web" / "static" / "style.css").read_text()
    block = css[css.index(".co-sticky-first table.data td:first-child"):]
    block = block[:block.index("}")]
    assert "position: sticky" in block and "left: 0" in block and "background:" in block


@pytest.mark.needs_node
def test_find_row_prefers_exact_label(tmp_path):
    # regression: substring-first matched "Normalized EBITDA" for "ebit" and
    # a longer Net Income variant for "net income" (LUNR income table)
    import json
    import subprocess
    frame = {"Normalized EBITDA": {}, "Net Income From Continuing Operation Net Minority Interest": {},
             "EBIT": {}, "Net Income": {}, "Total Operating Income As Reported": {}}
    script = tmp_path / "t.js"
    script.write_text(_pick_js(_app_js(), "coFindRow") +
                      f"const f = {json.dumps(frame)};\n"
                      "console.log(JSON.stringify([coFindRow(f, ['ebit']), coFindRow(f, ['net income']),"
                      " coFindRow(f, ['operating income']), coFindRow(f, ['nothing'])]));\n")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out == ["EBIT", "Net Income", "Total Operating Income As Reported", None]


def test_pb_tile_shows_nm_when_not_meaningful():
    js = _app_js()
    body = js[js.index("function coValuationCard(pkg, sym)"):]
    body = body[:body.index("\nfunction ")]
    assert "v.not_meaningful.includes('pb')" in body and "'n/m'" in body


def test_growth_tables_render_nm():
    js = _app_js()
    st = js[js.index("function coStatementsCard(pkg)"):]
    st = st[:st.index("\nfunction ")]
    assert "coIsNm(block.growth_not_meaningful, k, p)" in st
    assert "coIsNm(e.growth_not_meaningful, m, p)" in js
    assert "if ((r.not_meaningful || []).includes(col.key))" in js     # compare cells


def test_margins_chart_has_legend_and_distinct_colours():
    js = _app_js()
    hc = js[js.index("function coHealthCard(pkg)"):]
    hc = hc[:hc.index("\nfunction ")]
    assert "op-chart-legend" in hc
    for name, cls in (("gross_margin", "'op-line'"), ("operating_margin", "'op-line-3'"),
                      ("net_margin", "'op-line-2'")):
        assert f"{name}: [{cls}" in hc


def test_fcf_yield_tile_has_no_fraction_label():
    js = _app_js()
    vc = js[js.index("function coValuationCard(pkg, sym)"):]
    vc = vc[:vc.index("\nfunction ")]
    assert "fraction × 100" not in vc
    assert "coDcfReason(d)" in vc and "'not calculable')" not in vc


@pytest.mark.needs_node
def test_dcf_reason_surfaces_backend_note(tmp_path):
    import json
    import subprocess
    note = ("DCF not meaningful: negative free cash flow (base_fcf -135,352,000 <= 0) "
            "— growing a negative cash flow yields a negative value")
    script = tmp_path / "t.js"
    script.write_text(_pick_js(_app_js(), "coDcfReason") +
                      f"console.log(JSON.stringify([coDcfReason({{notes: [{json.dumps(note)}]}}),"
                      " coDcfReason({})]));\n")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out == ["DCF not meaningful: negative free cash flow", "not calculable"]


# --------------------------------------------------------------------------- #
# dashboard round 3
# --------------------------------------------------------------------------- #
def test_stat_tile_empty_string_shows_dash():
    assert "value == null || value === '' ? '—' : value" in _pick_js(_app_js(), "stat")


def test_surprise_table_reported_column_and_nm():
    ec = _pick_js(_app_js(), "coEarningsCard")
    assert "['Reported'," in ec and "['Period', 'Estimate'" not in ec
    assert "s.surprise_not_meaningful" in ec and "n/m " in ec


def test_package_errors_separate_from_notes():
    js = _app_js()
    assert "coPackageIssues(pkg)" in js
    assert "'Package errors & notes'" not in js
    body = _pick_js(js, "coPackageIssues")
    assert "'Errors ('" in body and "'Data notes ('" in body


def test_growth_chart_has_legend_and_nm_caption():
    st = _pick_js(_app_js(), "coStatementsCard")
    assert "...growthLegend" in st and "n/m, not plotted" in st


@pytest.mark.needs_node
def test_dcf_assumption_rows_value_and_source(tmp_path):
    import json
    import subprocess
    js = _app_js()
    i = js.index("const CO_DCF_KEYS =")
    keys = js[i:js.index("];\n", i) + 3]
    stub = ("function el(t, a, ...c) { return c.join(''); }\n"
            "function fmtNum(v, d) { return Number(v).toFixed(d); }\n")
    au = {"base_fcf": -135352000.0, "growth_rate": 0.1, "years": 10, "net_debt": 90665024.0,
          "shares": 177394607.0, "extra_key": 3,
          "derivations": {"growth_rate": "DCF_DEFAULTS", "years": "caller-supplied",
                          "net_debt": "derived:yahoo:info[totalDebt - totalCash]"}}
    script = tmp_path / "t.js"
    script.write_text(stub + _pick_js(js, "fmtCompact") + _pick_js(js, "fmtUsdCompact") + keys
                      + _pick_js(js, "coDcfSource") + _pick_js(js, "coDcfAssumptionRows")
                      + f"console.log(JSON.stringify(coDcfAssumptionRows({json.dumps(au)})));\n")
    rows = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                     check=True).stdout)
    assert rows == [
        ["Base free cash flow (TTM)", "−$135.4M", None],
        ["FCF growth / yr", "10.0%", "default"],
        ["Projection years", "10", "your input"],
        ["Net debt", "$90.7M", "yahoo:info[totalDebt - totalCash]"],
        ["Shares outstanding", "177.39M", None],
        ["extra_key", "3", None],
    ]


# --------------------------------------------------------------------------- #
# SCHD (ETF) round
# --------------------------------------------------------------------------- #
@pytest.mark.needs_node
def test_bar_chart_zero_baseline_and_rotated_labels(tmp_path):
    import json
    import subprocess
    js = _app_js()
    stub = ("function mk(t){return {tag:t, children:[], attrs:{}, appendChild(c){this.children.push(c);return c;},"
            " setAttribute(k,v){this.attrs[k]=v;}};}\n"
            "globalThis.document={createElementNS:(ns,t)=>mk(t), createTextNode:(s)=>({text:s})};\n"
            "const OP_NS='svg';\nfunction fmtNum(v,d){return Number(v).toFixed(d);}\n")
    script = tmp_path / "t.js"
    script.write_text(stub + _pick_js(js, "opSvg") + _pick_js(js, "opSvgText") + _pick_js(js, "opBarsSvg") + """
function walk(n, out){ if(n.tag==='text') out.push([n.children[0].text, n.attrs.transform||'']);
  if(n.tag==='rect') out.push(['rect', n.attrs.y, n.attrs.height]); (n.children||[]).forEach(c=>c.tag&&walk(c,out)); return out; }
const a = walk(opBarsSvg([{label:'2022',value:0.85},{label:'2026*',value:1.06}], {yFmt:(v)=>v.toFixed(2)}), []);
const b = walk(opBarsSvg([{label:'consumer defensive',value:20.7},{label:'healthcare',value:18.1},
  {label:'technology',value:16.4},{label:'energy',value:14.7},{label:'financial services',value:9},
  {label:'industrials',value:7.7},{label:'consumer cyclical',value:7.4},{label:'communication services',value:6}], {}), []);
console.log(JSON.stringify({ticksA: a.slice(0,3).map(t=>t[0]), rotA: a.filter(t=>String(t[1]).startsWith('rotate')).length,
  rotB: b.filter(t=>t[1]&&String(t[1]).startsWith('rotate')).length}));
""")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out["ticksA"][0] == "0.00"          # axis starts at zero
    assert out["rotA"] == 0 and out["rotB"] == 8


def test_etf_sections_collapse_to_one_line():
    js = _app_js()
    assert "na.has('health')" in js and "na.has('sec')" in js and "na.has('earnings')" in js
    assert "'Not applicable to '" in js
    vc = _pick_js(js, "coValuationCard")
    assert "pkg.quote_type === 'etf'" in vc and "Holdings P/E" in vc


def test_headline_yields_and_dividend_year_table():
    js = _app_js()
    head = _pick_js(js, "coHeadline")
    assert "'Trailing yield'" in head and "d.forward_yield != null" in head
    tbl = _pick_js(js, "coDividendYearTable")
    assert "'partial year'" in tbl and "'YoY growth'" in tbl
    dc = _pick_js(js, "coDividendsCard")
    assert "stat('YoY growth'" not in dc and "total_return_proxy_window" in dc


def test_no_developer_text_in_user_strings():
    import re
    js = _app_js()
    # drop comments, then look only at string literals
    code = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    code = re.sub(r"(?m)^\s*//.*$", "", code)
    strings = re.findall(r"'(?:[^'\\\n]|\\.)*'", code)
    bad = [s for s in strings if re.search(r"contract §|fraction × 100|\(R\d\)|in v0\.5|from caller|portfolio\.py", s)]
    assert bad == []


# --------------------------------------------------------------------------- #
# AAPL round
# --------------------------------------------------------------------------- #
@pytest.mark.needs_node
def test_money_format_trillions_and_ratings_period(tmp_path):
    import json
    import subprocess
    js = _app_js()
    script = tmp_path / "t.js"
    script.write_text("function fmtNum(v,d){return Number(v).toFixed(d);}\n"
                      + _pick_js(js, "fmtCompact") + _pick_js(js, "fmtUsdCompact") + _pick_js(js, "coRatingsPeriod")
                      + "console.log(JSON.stringify([fmtUsdCompact(3182240000000), fmtUsdCompact(-43806000000),"
                        " fmtCompact(1.5e12), coRatingsPeriod('0m'), coRatingsPeriod('-1m'), coRatingsPeriod('-3m')]));\n")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out == ["$3.18T", "−$43.81B", "1.50T", "current month", "1 month ago", "3 months ago"]


def test_distress_positive_signal_not_red():
    from pathlib import Path
    hc = _pick_js(_app_js(), "coHealthCard")
    assert "'debt falling', true" in hc and "co-flag-good" in hc and "'debt rising', false" in hc
    css = (Path(__file__).resolve().parent.parent / "web" / "static" / "style.css").read_text()
    assert ".co-flag-good { border-color: var(--green)" in css


def test_time_series_tables_newest_first_latest_8():
    js = _app_js()
    assert "function coRecentTable(headers, rows, n = 8)" in js
    sec = _pick_js(js, "coSecCard")
    assert "localeCompare(String(a[1].to_period" in sec and "coRecentTable(" in sec
    ec = _pick_js(js, "coEarningsCard")
    assert "body.push(coRecentTable(" in ec and ".slice(0, 12)" not in ec


def test_money_tiles_use_dollar_format():
    js = _app_js()
    hc = _pick_js(js, "coHealthCard")
    for k in ("h.cash_and_equivalents", "h.total_debt", "h.net_debt"):
        assert f"fmtUsdCompact(Number({k}))" in hc
    assert "'balance sheet ' + h.as_of_period" in hc
    assert "fmtUsdCompact(Number(v))" in _pick_js(js, "coFrameTable")


# --------------------------------------------------------------------------- #
# Portfolio: Total Return tile showed the fraction (0.22) not dollars
# --------------------------------------------------------------------------- #
def test_portfolio_total_pnl_in_dollars(client, monkeypatch):
    from stocklens.portfolio import PortfolioDB
    PortfolioDB().add_transaction("XYZ", "BUY", quantity=10, price=1000.0, fees=1.05,
                                  date="2026-01-15")
    monkeypatch.setattr(data, "get_quote",
                        lambda sym: {"symbol": sym, "source": "yahoo", "last_price": 1224.11,
                                     "previous_close": 1220.0,
                                     "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    t = client.get("/api/portfolio").json()["totals"]
    assert t["invested"] == pytest.approx(10001.05)
    assert t["market_value"] == pytest.approx(12241.10)
    assert t["total_pnl"] == pytest.approx(2240.05)
    assert t["total_return"] == pytest.approx(2240.05 / 10001.05)


def test_portfolio_tiles_dollar_formatted():
    js = _app_js()
    i = js.index("VIEWS.portfolio = {")
    view = js[i:js.index("\nVIEWS.", i + 10)] if "\nVIEWS." in js[i + 10:] else js[i:]
    assert "stat('Total return', fmtUsdSigned(t.total_pnl)" in view
    assert "fmtNum(t.total_return)" not in view
    for k in ("t.invested", "t.market_value", "t.dividends_total"):
        assert f"fmtUsd({k})" in view


@pytest.mark.needs_node
def test_fmt_usd_signed(tmp_path):
    import json
    import subprocess
    js = _app_js()
    script = tmp_path / "t.js"
    script.write_text("function fmtNum(v,d){return Number(v).toFixed(d).replace(/\\B(?=(\\d{3})+(?!\\d))/g, ',');}\n"
                      + _pick_js(js, "fmtUsd") + _pick_js(js, "fmtUsdSigned")
                      + "console.log(JSON.stringify([fmtUsdSigned(2240.05), fmtUsdSigned(-5), fmtUsdSigned(null), fmtUsd(10001.05)]));\n")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out == ["+$2,240.05", "−$5.00", "—", "$10,001.05"]


# --------------------------------------------------------------------------- #
# Portfolio transactions: list / PUT / DELETE / audit / undo
# --------------------------------------------------------------------------- #
def test_portfolio_transaction_routes(client, monkeypatch):
    from stocklens.portfolio import PortfolioDB
    monkeypatch.setattr(data, "get_quote",
                        lambda sym: {"symbol": sym, "source": "yahoo", "last_price": 110.0,
                                     "previous_close": 109.0,
                                     "fetched_at_utc": datetime.now(timezone.utc).isoformat()})
    db = PortfolioDB()
    a = db.add_transaction("XYZ", "BUY", quantity=10, price=100, date="2026-01-15")
    b = db.add_transaction("XYZ", "SELL", quantity=4, price=120, date="2026-02-15")
    # auth required
    assert client.get("/api/portfolio/transactions").status_code == 401
    assert client.delete(f"/api/portfolio/transactions/{b}").status_code == 401
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})

    rows = client.get("/api/portfolio/transactions").json()["transactions"]
    assert [r["id"] for r in rows] == [b, a]                       # newest first

    r = client.put(f"/api/portfolio/transactions/{a}", json={"price": 90, "fees": 1})
    assert r.status_code == 200, r.text
    assert r.json()["transaction"]["price"] == 90 and r.json()["audit_id"] >= 1
    assert client.put(f"/api/portfolio/transactions/{a}", json={"quantity": 2}).status_code == 409
    assert client.put(f"/api/portfolio/transactions/{a}", json={"quantity": -1}).status_code == 400
    assert client.put("/api/portfolio/transactions/999", json={"note": "x"}).status_code == 404
    assert client.delete(f"/api/portfolio/transactions/{a}").status_code == 409   # SELL needs it

    d = client.delete(f"/api/portfolio/transactions/{b}")
    assert d.status_code == 200 and d.json()["deleted"]["id"] == b
    assert client.delete(f"/api/portfolio/transactions/{b}").status_code == 404

    audit = client.get("/api/portfolio/audit").json()["audit"]
    assert [x["action"] for x in audit] == ["DELETE", "UPDATE"]
    assert all(x["source"] == "web" for x in audit)
    u = client.post(f"/api/portfolio/audit/{audit[0]['audit_id']}/undo")
    assert u.status_code == 200 and u.json()["transaction"]["id"] == b
    assert client.post(f"/api/portfolio/audit/{audit[0]['audit_id']}/undo").status_code == 409
    assert client.post("/api/portfolio/audit/9999/undo").status_code == 404
    # positions follow the ledger
    assert client.get("/api/portfolio").json()["positions"]["XYZ"]["shares"] == pytest.approx(6)


def test_portfolio_transactions_ui_wiring():
    """Transactions table under Positions: edit (PUT), delete (confirm, then
    DELETE), Undo in the toast and in Recent changes. Rendering and the
    click paths were exercised in V8 against a fake API (2026-12-19); the
    quickjs shim cannot parse this view, so this guards the wiring."""
    js = _app_js()
    i = js.index("VIEWS.portfolio = {")
    view = js[i:js.index("\n};\n", i)]
    assert view.index("'Positions (") < view.index("'Transactions (") < view.index("'Add transaction'")
    assert "api('/portfolio/transactions')" in view and "api('/portfolio/audit?limit=10')" in view
    assert "method: 'PUT'" in view and "method: 'DELETE'" in view
    assert "'/portfolio/audit/' + auditId + '/undo'" in view
    assert "if (!confirm('Delete transaction #'" in view
    assert view.count("toastAction(") == 3          # after edit, delete and import
    # import: preview first, confirm sends the preview digest, undo per batch
    assert "api('/portfolio/import/preview'" in view
    assert "fd.append('digest', p.digest)" in view
    assert "'/portfolio/import/batches/' + encodeURIComponent(batchId) + '/undo'" in view
    assert "Expected CSV columns: date,symbol,tx_type,quantity,price,fees,note" not in view
    for col in ("Qty (Quantity)", "Cost Basis", "Fees & Comm", "dist_type"):
        assert col in view
    # a dividend edit sends date + note only
    assert "const body = { date: dateIn.value, note: noteIn.value };\n          if (!isDiv)" in view


@pytest.mark.needs_node
def test_toast_action_button_runs_and_closes(tmp_path):
    import subprocess
    js = _app_js()
    stub = r"""
function mk(tag){ const n={nodeType:1,tag,children:[],attrs:{},_l:{},removed:false,
  appendChild(c){this.children.push(c);return c;}, setAttribute(k,v){this.attrs[k]=v;},
  addEventListener(e,f){this._l[e]=f;}, remove(){this.removed=true;}}; return n; }
var document={createElement:mk, createTextNode:(t)=>({nodeType:3,text:t})};
var host=mk('div'); function $(){ return host; } function setTimeout(){}
"""
    script = tmp_path / "t.js"
    script.write_text(stub + _pick_js(js, "el") + _pick_js(js, "toastAction") + r"""
let ran = 0; toastAction('Transaction #2 deleted', 'success', 'Undo', () => { ran++; });
const t = host.children[0]; const btn = t.children[1];
btn._l.click();
console.log(JSON.stringify([t.className, btn.children[0].text, ran, t.removed]));
""")
    out = subprocess.run([_node(), str(script)], capture_output=True, text=True, check=True).stdout
    assert out.strip() == '["toast success","Undo",1,true]'



def test_schwab_import_preview_confirm_undo_routes(client):
    """Fake Schwab Positions file (made-up tickers and numbers)."""
    from tests.test_schwab_import import FAKE_POSITIONS
    auth.set_password("testpass123")
    client.post("/api/login", json={"password": "testpass123"})
    files = {"file": ("export.csv", FAKE_POSITIONS, "text/csv")}
    first = client.post("/api/portfolio/import/preview", files=files).json()
    assert first["needs_opening_date"] is True and first["as_of"] == "2026-12-19"
    assert "999" not in json.dumps(first)
    pv = client.post("/api/portfolio/import/preview", files=files,
                     data={"opening_date": "2026-01-02"}).json()
    assert pv["format"] == "schwab_positions" and pv["added"] == 2
    assert {r["reason"] for r in pv["rows"] if r["status"] == "skip"} >= {"cash / money market", "totals row"}
    assert client.get("/api/portfolio/transactions").json()["transactions"] == []   # preview only
    # a stale digest is refused and writes nothing
    bad = client.post("/api/portfolio/import", files=files,
                      data={"opening_date": "2026-01-02", "digest": "0" * 32})
    assert bad.status_code == 409
    ok = client.post("/api/portfolio/import", files=files,
                     data={"opening_date": "2026-01-02", "digest": pv["digest"]}).json()
    assert ok["added"] == 2 and ok["batch_id"]
    batches = client.get("/api/portfolio/import/batches").json()["batches"]
    assert batches[0]["batch_id"] == ok["batch_id"] and "account" not in json.dumps(batches).lower()
    u = client.post(f"/api/portfolio/import/batches/{ok['batch_id']}/undo")
    assert u.status_code == 200 and u.json()["removed"] == 2
    assert client.post(f"/api/portfolio/import/batches/{ok['batch_id']}/undo").status_code == 409
    assert client.get("/api/portfolio/transactions").json()["transactions"] == []



def test_compare_view_periods_na_and_issue_summary():
    js = _app_js()
    i = js.index("const CO_CMP_COLS = [")
    cols = js[i:js.index("\n];\n", i)]
    assert "period: 'revenue_growth_period'" in cols and "period: 'net_margin_period'" in cols
    assert "key: 'distribution_stability'" in cols and "na: true" in cols
    v = js[js.index("VIEWS.compare = {"):]
    v = v[:v.index("\n};\n")]
    assert "cmpIssues(data)" in v and "Compare errors & notes" not in v
    assert "growth, margin and yield fields are percent" not in v       # developer header gone
    cell = js[js.index("function cmpCell("):]
    cell = cell[:cell.index("\n}\n")]
    assert "not_applicable" in cell and "'n/a'" in cell


def test_company_dcf_route_scenarios_centre_on_user_assumptions(client, monkeypatch):
    # review R7: neutral == the user's base DCF; years/terminal carry through
    from stocklens import valuation
    from tests.test_valuation import _po, _recent_quarter_ends
    qends = _recent_quarter_ends(4)
    bundle = {"info": {"sharesOutstanding": 100, "totalDebt": 0.0, "totalCash": 0.0,
                       "currentPrice": 50.0},
              "statements": {"cashflow": _po({q.isoformat(): {"Free Cash Flow": 250.0}
                                              for q in qends})}}
    monkeypatch.setattr(valuation, "_get_bundle", lambda *a, **k: (bundle, []))
    _set_password(client)
    r = client.get("/api/company/TEST/dcf?growth=0.02&years=5&terminal=0.01&discount=0.12")
    assert r.status_code == 200, r.text
    body = r.json()
    base, sc = body["dcf"], body["scenarios"]
    assert base["per_share"] is not None
    assert sc["neutral"]["per_share"] == pytest.approx(base["per_share"])
    for name in ("bullish", "neutral", "bearish"):
        used = sc[name]["assumptions_used"]
        assert used["years"] == 5 and used["terminal_growth"] == pytest.approx(0.01), name
    assert sc["bullish"]["per_share"] >= sc["neutral"]["per_share"] >= sc["bearish"]["per_share"]


def test_dcf_panel_shows_route_errors_and_labels_fcf_growth():
    js = _app_js()
    i = js.index("function paintDcf(data)")
    body = js[i:js.index("const num = (label, id, value, step)", i)]
    assert "data.errors" in body and "'Scenario notes'" in body     # review R7
    assert "'FCF growth %/yr'" in js and "Revenue growth %/yr" not in js
    assert "yrs > 20" in js and "yrs > 30" not in js               # server allows 1–20


def test_import_preview_never_migrates_the_real_db(client, tmp_path):
    """v0.8.1: a preview with a schema migration pending runs on a temp copy;
    the confirm (digest from that preview) still writes to the real file."""
    import sqlite3

    from stocklens.portfolio import PortfolioDB
    _set_password(client)
    path = tmp_path / "portfolio.db"
    PortfolioDB(str(path))
    with sqlite3.connect(path) as c:                 # make it a v2 database
        c.executescript("""
            DROP TABLE import_batches;
            CREATE TABLE import_batches (batch_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
              format TEXT NOT NULL, rows_added INTEGER NOT NULL, rows_skipped INTEGER NOT NULL,
              source TEXT NOT NULL DEFAULT '', undone_at TEXT);
            PRAGMA user_version = 2;""")
    before = path.read_bytes()
    csv = b"date,symbol,tx_type,quantity,price,fees,note\n2026-01-15,SCHD,BUY,2.5,33.17,,core\n"
    files = {"file": ("p.csv", csv, "text/csv")}
    pv = client.post("/api/portfolio/import/preview", files=files)
    assert pv.status_code == 200, pv.text
    assert pv.json()["added"] == 1
    assert path.read_bytes() == before
    r = client.post("/api/portfolio/import", files=files, data={"digest": pv.json()["digest"]})
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 1 and PortfolioDB.pending_migration(path) is False
