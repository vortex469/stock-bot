"""v0.8.3: every timeframe (and period) the Chart page offers renders without
a server error. The lists are read from web/static/app.js, so a timeframe
added to the page is covered here automatically.

Regressions: intraday charts 500ed (rangebreaks={} rejected by plotly, since
v0.2.0); 1wk was refused with 400 (the route allowed "1w", a key no data
layer accepts). Synthetic bars, no network."""
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocklens import config, data
from stocklens.web import app as webapp, auth

APP_JS = (Path(__file__).resolve().parent.parent / "web" / "static" / "app.js").read_text()


def _js_list(name):
    m = re.search(rf"const {name} = \[([^\]]*)\];", APP_JS)
    assert m, f"{name} not found in app.js"
    return re.findall(r"'([^']+)'", m.group(1))


CHART_TIMEFRAMES = _js_list("CHART_TIMEFRAMES")
CHART_PERIODS = _js_list("CHART_PERIODS")
ANALYZE_TIMEFRAMES = _js_list("ANALYZE_TIMEFRAMES")
FREQ = {"1m": "min", "5m": "5min", "15m": "15min", "1h": "h", "1d": "B", "1wk": "W-FRI"}
INTRADAY = {"1m", "5m", "15m", "1h"}


def _bars(tf, n=240, seed=5):
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + 0.002 * rng.standard_normal(n))
    return pd.DataFrame(
        {"open": close * 0.999, "high": close * 1.01, "low": close * 0.99, "close": close,
         "volume": rng.integers(1e5, 1e6, n).astype(float)},
        index=pd.date_range("2026-11-02 14:30", periods=n, freq=FREQ[tf]))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_CONFIG_FILE", tmp_path / "dash.json")
    monkeypatch.setattr(config, "ALERTS_DB", tmp_path / "alerts.db")
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "portfolio.db")
    monkeypatch.setattr(config, "MONITOR_CONFIG_FILE", tmp_path / "monitor.json")
    calls = []

    def fake_history(sym, timeframe="1d", period=None):
        assert timeframe in config.TIMEFRAMES, timeframe   # the data layer would accept it
        calls.append((sym, timeframe, period))
        return {"df": _bars(timeframe), "meta": {}, "source": "yahoo",
                "fetched_at_utc": datetime.now(timezone.utc).isoformat()}

    monkeypatch.setattr(data, "fetch_history", fake_history)
    application = webapp.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "sessions.json")
    with TestClient(application) as c:
        auth.set_password("testpass123")
        assert c.post("/api/login", json={"password": "testpass123"}).status_code == 200
        c.calls = calls
        yield c


def test_page_lists_are_known_to_the_test_and_the_data_layer():
    assert CHART_TIMEFRAMES and CHART_PERIODS
    for tf in set(CHART_TIMEFRAMES) | set(ANALYZE_TIMEFRAMES):
        assert tf in FREQ, f"add a bar frequency for {tf} to this test"
        assert tf in config.TIMEFRAMES, f"{tf} offered by the page but unknown to data"


@pytest.mark.parametrize("period", CHART_PERIODS)
@pytest.mark.parametrize("tf", CHART_TIMEFRAMES)
def test_every_chart_timeframe_and_period_renders(client, tf, period):
    # the Chart page's default request shape (overlays sma20,bb; panes volume,rsi)
    # plus every pane, so no pane/timeframe pair can 500
    for overlays, panes in (("sma20,bb", "volume,rsi"), ("sma20,sma50,bb", "volume,rsi,macd,stoch")):
        r = client.get(f"/api/chart/LUNR?timeframe={tf}&period={period}"
                       f"&overlays={overlays}&panes={panes}")
        assert r.status_code == 200, f"{tf} {period}: {r.status_code} {r.text[:300]}"
        fig = r.json()
        assert fig["meta"]["timeframe"] == tf and fig["meta"]["bars"] == 240
        assert fig["data"], "no traces"
        breaks = fig["layout"]["xaxis"].get("rangebreaks")
        if tf in INTRADAY:
            assert not breaks                    # no weekend break on intraday bars
        else:
            assert breaks == [{"bounds": ["sat", "mon"]}]
    assert client.calls[-1] == ("LUNR", tf, period)


@pytest.mark.parametrize("tf", ANALYZE_TIMEFRAMES)
def test_every_analyze_timeframe_is_accepted(client, tf):
    for route in ("analyze", "scenarios"):
        r = client.get(f"/api/{route}/LUNR?timeframe={tf}&period=6mo")
        assert r.status_code == 200, f"{route} {tf}: {r.status_code} {r.text[:300]}"


def test_unknown_timeframe_is_still_a_400(client):
    assert client.get("/api/chart/LUNR?timeframe=1w").status_code == 400
