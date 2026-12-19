"""Shared fixtures for the live v0.5 acceptance walkthrough (contract §6).

Everything here hits Yahoo and SEC EDGAR, so every test in this package is
marked ``network`` and deselected by default. Run with:

    .venv/bin/python -m pytest tests/acceptance -m network -v

Packages are built once per session (about a minute for all three symbols).
The API client runs in-process against an isolated temporary config with a
throwaway password: it never touches the real dashboard config or the
8730 service.
"""
import secrets

import pytest
from fastapi.testclient import TestClient

from stocklens import company, config
from stocklens.web import app as webapp, auth

SYMBOLS = ("LUNR", "SCHD", "AAPL")


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/acceptance" in str(item.fspath).replace("\\", "/"):
            item.add_marker(pytest.mark.network)


@pytest.fixture(scope="session")
def packages():
    """{symbol: company_package(symbol)} for LUNR, SCHD, AAPL (live)."""
    return {sym: company.company_package(sym) for sym in SYMBOLS}


@pytest.fixture(scope="session")
def api(tmp_path_factory):
    """Logged-in TestClient on an isolated temp config (never the real one)."""
    tmp = tmp_path_factory.mktemp("acceptance_api")
    mp = pytest.MonkeyPatch()
    real = config.DASHBOARD_CONFIG_FILE
    for attr, name in (("DASHBOARD_CONFIG_FILE", "dash.json"), ("ALERTS_DB", "alerts.db"),
                       ("PORTFOLIO_DB", "portfolio.db"),
                       ("MONITOR_CONFIG_FILE", "monitor.json")):
        mp.setattr(config, attr, tmp / name)
    assert config.DASHBOARD_CONFIG_FILE != real
    app = webapp.create_app()
    app.state.sessions = auth.SessionStore(path=tmp / "sessions.json")
    pw = secrets.token_urlsafe(16)
    auth.set_password(pw)
    with TestClient(app) as client:
        anon = TestClient(app)
        assert client.post("/api/login", json={"password": pw}).status_code == 200
        yield {"auth": client, "anon": anon}
    mp.undo()
