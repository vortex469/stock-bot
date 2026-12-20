"""A configured data folder is honoured by every data file (release blocker).

Root cause of the v0.5 smoke incident: config computed PORTFOLIO_DB /
ALERTS_DB / MONITOR_CONFIG_FILE (and sec.TICKER_CACHE) from DATA_DIR once,
at import. Redirecting config.DATA_DIR alone left them on the real files,
so the "isolated" smoke server wrote to the real data/portfolio.db.

These tests fail if the app opens a real data file while a temp data dir is
set — in process (conftest's audit-hook guard raises on any real path) and
end to end in a fresh interpreter configured only via STOCKLENS_DATA_DIR.
"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from stocklens import config, sec

PROJECT = Path(__file__).resolve().parent.parent
REAL_DATA = PROJECT / "data"


def _only_data_dir_redirected(monkeypatch, tmp_path):
    """What the broken launcher did: DATA_DIR -> tmp, derived paths untouched
    (conftest redirects them all, so put the import-time values back)."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data)
    for attr, default in config._DERIVED_DEFAULTS.items():
        monkeypatch.setattr(config, attr, default)
    monkeypatch.setattr(sec, "TICKER_CACHE", sec._DEFAULT_TICKER_CACHE)
    return data


def test_every_data_file_follows_a_redirected_data_dir(monkeypatch, tmp_path):
    data = _only_data_dir_redirected(monkeypatch, tmp_path)
    from stocklens import alerts, monitor
    from stocklens.portfolio import PortfolioDB

    db = PortfolioDB()                       # opens (creates) the DB: guard raises if real
    assert Path(db.path).parent == data
    db.add_transaction("TEST", "BUY", quantity=1, price=10, date="2026-01-02")
    assert (data / "portfolio.db").exists()
    alerts.list_alerts()                     # connects to the alerts DB
    assert (data / "alerts.db").exists()
    assert config.data_path("MONITOR_CONFIG_FILE") == data / "monitor.json"
    monitor.save_config(monitor.load_config())
    assert (data / "monitor.json").exists()
    assert sec._ticker_cache().parent == data
    from stocklens import portfolio_intel_data
    assert portfolio_intel_data.config_path() == data / "portfolio_intel.json"
    portfolio_intel_data.save_thresholds({"hhi": 0.2})       # guard raises if real
    assert (data / "portfolio_intel.json").exists()


def test_explicit_path_override_still_wins(monkeypatch, tmp_path):
    _only_data_dir_redirected(monkeypatch, tmp_path)
    explicit = tmp_path / "elsewhere" / "pf.db"
    explicit.parent.mkdir()
    monkeypatch.setattr(config, "PORTFOLIO_DB", explicit)
    from stocklens.portfolio import PortfolioDB
    assert Path(PortfolioDB().path) == explicit


def test_app_with_stocklens_data_dir_never_opens_the_real_db(tmp_path):
    """Fresh interpreter, configured ONLY by environment (like a launcher):
    an audit hook fails the run on any access under the real data folder,
    then a transaction is written through the web API."""
    data, conf = tmp_path / "data", tmp_path / "config"
    data.mkdir(), conf.mkdir()
    child = textwrap.dedent(f"""
        import os, sys
        REAL = {str(REAL_DATA)!r}
        hits = []
        def hook(event, args):
            if event in ("open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename") and args \\
                    and isinstance(args[0], (str, bytes, os.PathLike)):
                p = os.path.abspath(os.fsdecode(args[0]))
                if p == REAL or p.startswith(REAL + os.sep):
                    hits.append(f"{{event}} {{p}}")
                    raise PermissionError(p)
        sys.addaudithook(hook)
        sys.path.insert(0, {str(PROJECT)!r})
        from fastapi.testclient import TestClient
        from stocklens.web import auth
        from stocklens.web.app import create_app
        auth.set_password("pw-for-test-123")
        c = TestClient(create_app())
        assert c.post("/api/login", json={{"password": "pw-for-test-123"}}).status_code == 200
        r = c.post("/api/portfolio/transaction", json={{"symbol": "TEST", "tx_type": "BUY",
                   "quantity": 1, "price": 10, "date": "2026-01-02"}})
        assert r.status_code == 200, r.text
        assert c.get("/api/portfolio/transactions").json()["transactions"][0]["symbol"] == "TEST"
        print("HITS", hits)
        sys.exit(1 if hits else 0)
    """)
    env = dict(os.environ, STOCKLENS_DATA_DIR=str(data),
               STOCKLENS_CREDENTIALS=str(conf / "credentials.json"),
               STOCKLENS_DASHBOARD_CONFIG=str(conf / "dashboard.json"),
               STOCKLENS_CHART_DIR=str(tmp_path / "charts"),
               STOCKLENS_REPORT_DIR=str(tmp_path / "reports"))
    out = subprocess.run([sys.executable, "-c", child], env=env, capture_output=True,
                         text=True, timeout=120, cwd=str(tmp_path))
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    assert (data / "portfolio.db").exists()
