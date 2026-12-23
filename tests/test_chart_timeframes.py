"""v0.8.3: every timeframe (and period) the Chart page offers renders without
a server error. The lists are read from web/static/app.js, so a timeframe
added to the page is covered here automatically.

v0.8.4: intraday timeframes offer periods 1d and 5d (and only periods within
the provider's lookback); period 1d turns VWAP on by default.

Regressions: intraday charts 500ed (rangebreaks={} rejected by plotly, since
v0.2.0); 1wk was refused with 400 (the route allowed "1w", a key no data
layer accepts). Synthetic bars, no network."""
import json
import re
import subprocess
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


def _js_intraday_periods():
    m = re.search(r"const CHART_INTRADAY_PERIODS = \{(.*?)\n\};", APP_JS, re.S)
    assert m, "CHART_INTRADAY_PERIODS not found in app.js"
    return {tf: re.findall(r"'([^']+)'", lst)
            for tf, lst in re.findall(r"'([^']+)':\s*\[([^\]]*)\]", m.group(1))}


CHART_TIMEFRAMES = _js_list("CHART_TIMEFRAMES")
CHART_PERIODS = _js_list("CHART_PERIODS")
INTRADAY_PERIODS = _js_intraday_periods()
OFFERED = [(tf, p) for tf in CHART_TIMEFRAMES for p in INTRADAY_PERIODS.get(tf, CHART_PERIODS)]
# conservative calendar-day length of a period, vs config.TIMEFRAMES lookbacks
DAYS = {"1d": 1, "5d": 5, "7d": 7, "60d": 60, "730d": 730, "1mo": 31, "3mo": 92, "6mo": 183,
        "1y": 366, "2y": 731, "5y": 1827, "10y": 3653}
ANALYZE_TIMEFRAMES = _js_list("ANALYZE_TIMEFRAMES")
FREQ = {"1m": "min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "h", "1d": "B", "1wk": "W-FRI"}
INTRADAY = {"1m", "5m", "15m", "30m", "1h"}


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


def test_intraday_timeframes_offer_1d_and_5d_within_provider_limits():
    assert set(INTRADAY_PERIODS) == INTRADAY            # every intraday timeframe listed
    for tf, periods in INTRADAY_PERIODS.items():
        assert periods[:2] == ["1d", "5d"], tf
        limit = DAYS[config.TIMEFRAMES[tf][1]]
        assert all(DAYS[p] <= limit for p in periods), f"{tf}: {periods} exceed {limit}d"
    for tf in set(CHART_TIMEFRAMES) - INTRADAY:          # daily/weekly: no 1-day period
        assert tf not in INTRADAY_PERIODS


@pytest.mark.parametrize("tf, period", OFFERED)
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


@pytest.mark.parametrize("tf", sorted(INTRADAY))
def test_one_day_intraday_chart_draws_vwap(client, tf):
    # the request the page sends for period 1d: VWAP added to the defaults
    r = client.get(f"/api/chart/LUNR?timeframe={tf}&period=1d&overlays=sma20,bb,vwap&panes=volume,rsi")
    assert r.status_code == 200, r.text[:300]
    vwap = [t for t in r.json()["data"] if t.get("name") == "VWAP"]
    assert vwap and any(y is not None for y in vwap[0]["y"])


def _rules_js():
    i, j = APP_JS.index("// CHART PERIOD RULES START"), APP_JS.index("// CHART PERIOD RULES END")
    m = re.search(r"const CHART_INTRADAY_PERIODS = \{.*?\n\};", APP_JS, re.S)
    return f"const CHART_PERIODS = {json.dumps(CHART_PERIODS)};\n{m.group(0)}\n{APP_JS[i:j]}"


@pytest.mark.needs_node
def test_period_rules_and_vwap_default_in_node(tmp_path):
    from jsruntime import node
    script = tmp_path / "rules.js"
    script.write_text(_rules_js() + r"""
const out = {};
const st = () => ({ timeframe: '1d', period: '6mo', overlays: new Set(['sma20', 'bb']), vwapAuto: false });
out.periods = Object.fromEntries(['1d', '1wk', '1h', '15m', '5m', '1m'].map((t) => [t, chartPeriodsFor(t)]));
// daily 6mo -> 5m: 6mo not allowed -> 1d, VWAP on (auto)
let s = st(); s.timeframe = '5m'; chartSetPeriod(s, chartPeriodAfterTf('5m', s.period));
out.toIntraday = [s.period, s.overlays.has('vwap'), s.vwapAuto];
// 1d -> 5d: the auto VWAP goes away again
chartSetPeriod(s, '5d'); out.leave1d = [s.period, s.overlays.has('vwap')];
// back to 1d, then the owner turns VWAP off (chip clears vwapAuto) and stays on 1d
chartSetPeriod(s, '1d'); s.overlays.delete('vwap'); s.vwapAuto = false;
chartSetPeriod(s, '1d'); out.ownerOff = s.overlays.has('vwap');
// VWAP already on by choice: leaving 1d keeps it
s = st(); s.overlays.add('vwap'); chartSetPeriod(s, '1d'); chartSetPeriod(s, '5d');
out.ownerOn = [s.overlays.has('vwap'), s.vwapAuto];
// timeframe change keeps an allowed period; intraday -> daily falls back to 6mo
out.keep = chartPeriodAfterTf('1h', '1mo'); out.toDaily = chartPeriodAfterTf('1d', '5d');
console.log(JSON.stringify(out));
""")
    out = json.loads(subprocess.run([node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out["periods"]["1d"] == CHART_PERIODS and out["periods"]["1wk"] == CHART_PERIODS
    assert out["periods"]["1m"] == ["1d", "5d"]
    assert out["toIntraday"] == ["1d", True, True]
    assert out["leave1d"] == ["5d", False]
    assert out["ownerOff"] is False
    assert out["ownerOn"] == [True, False]
    assert out["keep"] == "1mo" and out["toDaily"] == "6mo"


def test_page_wires_the_period_rules():
    assert "selectEl(chartPeriodsFor(state.timeframe), state.period" in APP_JS
    assert "chartSetPeriod(state, chartPeriodAfterTf(state.timeframe, state.period))" in APP_JS
    assert "if (o === 'vwap') state.vwapAuto = false;" in APP_JS


@pytest.mark.network
@pytest.mark.parametrize("tf, period", [("1m", "1d"), ("1m", "5d"), ("5m", "1d"), ("15m", "5d"),
                                        ("1h", "1d")])
def test_provider_serves_one_and_five_day_intraday_bars(tf, period):
    hist = data.fetch_history("SPY", timeframe=tf, period=period)
    assert len(hist["df"]) > 0


@pytest.mark.parametrize("tf", ANALYZE_TIMEFRAMES)
def test_every_analyze_timeframe_is_accepted(client, tf):
    for route in ("analyze", "scenarios"):
        r = client.get(f"/api/{route}/LUNR?timeframe={tf}&period=6mo")
        assert r.status_code == 200, f"{route} {tf}: {r.status_code} {r.text[:300]}"


def test_unknown_timeframe_is_still_a_400(client):
    assert client.get("/api/chart/LUNR?timeframe=1w").status_code == 400
