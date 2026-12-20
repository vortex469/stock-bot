"""The conftest guard itself: paths are redirected and real access fails."""
import os
from pathlib import Path

import pytest

import conftest

_guard_off = pytest.mark.skipif(os.environ.get("STOCKLENS_TEST_GUARD", "1") == "0",
                                reason="guard disabled (STOCKLENS_TEST_GUARD=0)")
from stocklens import alerts, config, sec
from stocklens.portfolio import PortfolioDB
from stocklens.web import analyst, auth


def _real(p) -> bool:
    return conftest._is_real(str(p)) is not None


def test_every_data_and_config_path_is_redirected(tmp_path):
    for attr in ("DATA_DIR", "CHART_DIR", "REPORT_DIR", "PORTFOLIO_DB", "ALERTS_DB",
                 "MONITOR_CONFIG_FILE", "CREDENTIALS_FILE", "DASHBOARD_CONFIG_FILE"):
        assert not _real(getattr(config, attr)), attr
    assert not _real(sec.TICKER_CACHE)
    assert not _real(analyst.DEFAULT_KEY_FILE)
    assert not _real(os.environ["STOCKLENS_CREDENTIALS"])
    assert not _real(os.environ["STOCKLENS_DASHBOARD_CONFIG"])
    # defaults resolved at call time follow the redirect
    assert not _real(PortfolioDB().path)
    assert not _real(auth.SessionStore()._path)
    with alerts._conn():
        pass
    assert Path(config.ALERTS_DB).exists()          # created in tmp, not data/


def test_real_roots_cover_data_and_config():
    home = Path.home()
    for p in (Path(conftest.__file__).resolve().parent.parent / "data" / "portfolio.db",
              home / ".config" / "stock-analyst" / "dashboard.json",
              home / ".hermes" / "profiles" / "recipe" / ".env"):
        assert _real(p), p


@_guard_off
def test_guard_blocks_real_open_and_live_port():
    real_db = Path(conftest.REAL_ROOTS[0]) / "portfolio.db"
    with pytest.raises(PermissionError, match="test isolation"):
        open(real_db, "rb")
    import sqlite3
    with pytest.raises(PermissionError, match="test isolation"):
        sqlite3.connect(str(real_db))
    import socket
    s = socket.socket()
    try:
        with pytest.raises(PermissionError, match="live dashboard port"):
            s.connect(("127.0.0.1", 8730))
    finally:
        s.close()
    # these were deliberate: clear them so this test itself passes
    assert len(conftest._guard["violations"]) == 3
    conftest._guard["violations"].clear()


@_guard_off
def test_swallowed_violation_still_recorded():
    """Code that catches the PermissionError (graceful fallbacks) still
    leaves a violation, so the autouse fixture fails the test at teardown."""
    real = Path(conftest.REAL_ROOTS[0]) / "sessions.json"
    try:
        real.read_text()
    except Exception:
        pass
    assert conftest._guard["violations"] == [f"open: {real}"]
    conftest._guard["violations"].clear()
