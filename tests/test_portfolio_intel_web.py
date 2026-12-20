"""v0.8 routes (§5.1, D1), CLI (§5.2, D2) and verify --offline (§6.3 gate 3)."""
import json

import pytest
from fastapi.testclient import TestClient

from fixtures import portfolio_v08 as F
from stocklens import cli, config
from stocklens import portfolio_intel_data as PID
from stocklens.web import app as webapp, auth


class _RaisingHistory(F.FixtureFetch):
    def history(self, sym, start, end):
        raise RuntimeError("provider down")


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    db = F.build(tmp_path / "ledger")
    monkeypatch.setattr(config, "PORTFOLIO_DB", db.path)
    monkeypatch.setattr(PID, "DefaultFetch", F.FixtureFetch)
    return db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    with TestClient(application) as c:
        yield c


def _login(c):
    auth.set_password("testpass123")
    assert c.post("/api/login", json={"password": "testpass123"}).status_code == 200


# ------------------------------------------------------------------ D1 ---- #
@pytest.mark.parametrize("method,path", [
    ("get", "/api/portfolio/intelligence"), ("get", "/api/portfolio/intelligence/config"),
    ("put", "/api/portfolio/intelligence/config")])
def test_routes_require_session(client, method, path):
    kw = {"json": {"hhi": 0.2}} if method == "put" else {}
    assert getattr(client, method)(path, **kw).status_code == 401


def test_intelligence_route_200_with_fixture(client, ledger):
    _login(client)
    r = client.get("/api/portfolio/intelligence?lookback=1y")
    assert r.status_code == 200
    body = r.json()
    assert body["holdings_count"] == 4 and body["generated_at_utc"]
    assert all(isinstance(body[s], dict) for s in ("allocation", "income", "risk", "quality"))
    assert "package_cache_age_seconds" in body
    assert body["limitations"][0].startswith("Performance starts on the opening-balance date")
    assert client.get("/api/portfolio/intelligence?sections=income").json()["risk"] is None


@pytest.mark.parametrize("query", [
    "sections=nope", "sections=", "sections=income,bogus", "lookback=2y", "lookback=",
    "start=2026-13-01", "start=yesterday", "start=2026-1-5"])
def test_intelligence_route_422(client, ledger, query):
    _login(client)
    assert client.get(f"/api/portfolio/intelligence?{query}").status_code == 422


def test_provider_failure_in_one_section_is_200(client, ledger, monkeypatch):
    monkeypatch.setattr(PID, "DefaultFetch", _RaisingHistory)
    _login(client)
    r = client.get("/api/portfolio/intelligence")
    assert r.status_code == 200
    body = r.json()
    assert any("history SPY: RuntimeError" in e for e in body["errors"])
    assert body["allocation"]["total_value"] is not None
    assert body["performance"]["portfolio"] is None


def test_empty_portfolio_200(client, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "empty.db")
    monkeypatch.setattr(PID, "DefaultFetch", F.FixtureFetch)
    _login(client)
    r = client.get("/api/portfolio/intelligence")
    assert r.status_code == 200
    assert r.json()["notes"] == ["No holdings in the portfolio"]


def test_config_get_put_validation(client):
    _login(client)
    g = client.get("/api/portfolio/intelligence/config").json()
    assert g["thresholds"] == g["defaults"]
    r = client.put("/api/portfolio/intelligence/config", json={"top3_pct": 55})
    assert r.status_code == 200 and r.json()["thresholds"]["top3_pct"] == 55.0
    assert client.get("/api/portfolio/intelligence/config").json()["thresholds"]["top3_pct"] == 55
    for bad in ({"top3_pct": 0}, {"hhi": 2}, {"x": 1}, {"hhi": "a"}, [1, 2], "x"):
        assert client.put("/api/portfolio/intelligence/config", json=bad).status_code == 400
    assert client.get("/api/portfolio/intelligence/config").json()["thresholds"]["top3_pct"] == 55
    assert PID.config_path().parent == config.DATA_DIR


def test_csp_intact_on_intel_route(client, ledger):
    _login(client)
    r = client.get("/api/portfolio/intelligence?sections=quality")
    page = client.get("/")
    assert "content-security-policy" in {k.lower() for k in page.headers}
    assert r.status_code == 200


# ------------------------------------------------------------------ D2 ---- #
def test_cli_intel_text_and_json(ledger, capsys):
    assert cli.main(["portfolio", "intel", "--db", ledger.path, "--lookback", "1y"]) == 0
    text = capsys.readouterr().out
    for h in ("LIMITATIONS", "ALLOCATION", "CONCENTRATION", "INCOME", "PERFORMANCE",
              "RISK", "QUALITY"):
        assert h in text
    assert cli.main(["portfolio", "intel", "--db", ledger.path, "--json",
                     "--sections", "concentration"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["concentration"]["largest"]["symbol"] and body["income"] is None


@pytest.mark.parametrize("argv", [["--sections", "nope"], ["--start", "2026/01/01"]])
def test_cli_intel_usage_errors_exit_2(ledger, capsys, argv):
    assert cli.main(["portfolio", "intel", "--db", ledger.path] + argv) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_bad_lookback_rejected_by_parser(ledger):
    with pytest.raises(SystemExit) as e:
        cli.main(["portfolio", "intel", "--db", ledger.path, "--lookback", "2y"])
    assert e.value.code == 2


def test_cli_intel_config(capsys):
    assert cli.main(["portfolio", "intel-config"]) == 0
    assert json.loads(capsys.readouterr().out)["thresholds"]["hhi"] == 0.18
    assert cli.main(["portfolio", "intel-config", "--set", "hhi=0.25", "--set",
                     "top3_pct=60"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["thresholds"]["hhi"] == 0.25 and out["thresholds"]["top3_pct"] == 60.0
    for bad in ("hhi=2", "hhi", "hhi=x", "nope=3"):
        assert cli.main(["portfolio", "intel-config", "--set", bad]) == 2
    capsys.readouterr()
    assert cli.main(["portfolio", "intel-config"]) == 0
    assert json.loads(capsys.readouterr().out)["thresholds"]["hhi"] == 0.25


def test_cli_text_none_renders_dash(ledger, capsys, monkeypatch):
    monkeypatch.setattr(PID, "DefaultFetch", lambda: F.FixtureFetch(missing_quotes={"FXB"}))
    assert cli.main(["portfolio", "intel", "--db", ledger.path]) == 0
    text = capsys.readouterr().out
    assert "Total value: — (coverage" in text and "$0.00" not in text.split("INCOME")[0]


# ------------------------------------------------------------- gate 3 ----- #
def test_verify_offline_includes_intelligence_check(capsys):
    cli.main(["verify", "--offline"])
    out = json.loads(capsys.readouterr().out)
    checks = out["checks"] if isinstance(out, dict) else out
    c = next(x for x in checks if x["check"].startswith("portfolio intelligence composition"))
    assert c["ok"] is True, c


def test_cache_ages_list_only_held_symbols_whatever_sections(client, ledger, monkeypatch):
    # review K6: without allocation the route listed every cached symbol
    monkeypatch.setattr(PID, "package_cache_age_seconds",
                        lambda: {"FXA": 60, "FXE1": 90, "GONE": 600})
    monkeypatch.setattr(PID, "today_utc", lambda: F.AS_OF)
    _login(client)
    for q in ("?sections=income", "?sections=allocation", ""):
        ages = client.get("/api/portfolio/intelligence" + q).json()["package_cache_age_seconds"]
        assert "GONE" not in ages and set(ages) <= {"FXA", "FXB", "FXE1", "FXE2"}, q
        assert ages.get("FXA") == 60
