"""Outputs of every surface that can use Schwab, on fake Yahoo/Finnhub data.

``collect()`` runs unchanged on the v0.8.6 code and on the current code. The
v0.8.6 result is stored in fixtures/v086_routes.json.gz (regenerate it only from
the v0.8.6 tree: ``python tests/v086_routes.py OUT.json.gz`` inside it).
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)          # Tuesday 11:00 in New York
PRICE = {"AAPL": 200.0, "BRK-B": 500.0, "SCHD": 27.0, "SPY": 600.0}
EXPIRIES = ("2026-12-31", "2027-01-15", "2027-02-19", "2027-03-19", "2027-06-18")


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def _history(sym, **kw):
    import numpy as np
    import pandas as pd

    interval = kw.get("interval", "1d")
    freq = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "1wk": "W-MON"}.get(interval, "B")
    n = 78 if interval[-1] in "mh" else 260
    end = pd.Timestamp("2026-12-21 15:59", tz="America/New_York")
    idx = pd.date_range(end=end if interval[-1] in "mh" else end.normalize(), periods=n, freq=freq)
    base = PRICE.get(sym, 100.0) * (1 + 0.05 * np.sin(np.arange(n) / 9.0) + np.arange(n) * 0.0002)
    df = pd.DataFrame({"Open": base * 0.999, "High": base * 1.004, "Low": base * 0.996, "Close": base,
                       "Adj Close": base * 0.98, "Volume": 1000 + np.arange(n), "Dividends": 0.0}, index=idx)
    if kw.get("start"):
        df = df[(df.index >= pd.Timestamp(kw["start"], tz=idx.tz)) & (df.index < pd.Timestamp(kw["end"], tz=idx.tz))]
    return df


class _Fast(dict):
    __getattr__ = dict.get


class FakeTicker:
    news, calendar, earnings_dates, earnings_history, info = [], {}, None, None, {}

    def __init__(self, sym):
        self.sym = sym
        p = PRICE.get(sym, 4.2 if sym == "^IRX" else 100.0)
        self.fast_info = _Fast(last_price=p, previous_close=p - 2, open=p - 1, day_high=p + 1, day_low=p - 3,
                               last_volume=777, market_cap=1e12, currency="USD", exchange="NMS",
                               year_high=p + 20, year_low=p - 20)
        self.options = EXPIRIES

    def history(self, **kw):
        return _history(self.sym, **kw)

    def get_history_metadata(self):
        return {"regularMarketTime": NOW - timedelta(minutes=1)}

    def option_chain(self, expiry):
        import pandas as pd

        p = PRICE.get(self.sym, 100.0)

        def side(cp):
            return pd.DataFrame([{
                "contractSymbol": f"{self.sym}{expiry[2:].replace('-', '')}{cp}{int(k * 1000):08d}", "strike": k,
                "bid": 3.0, "ask": 3.2, "lastPrice": 3.1, "lastTradeDate": pd.Timestamp("2026-12-21", tz="UTC"),
                "volume": 40 + i, "openInterest": 400, "impliedVolatility": 0.25 + i / 100}
                for i, k in enumerate(p + d for d in (-20, -10, 0, 10, 20))])

        class Chain:
            calls, puts, underlying = side("C"), side("P"), {"regularMarketPrice": p}
        return Chain


class FakeFinnhub:
    def quote(self, sym):
        p = PRICE.get(sym, 100.0) + 0.5
        return {"c": p, "d": 1.5, "dp": 0.75, "h": p + 1, "l": p - 1, "o": p, "pc": p - 1.5,
                "t": int((NOW - timedelta(seconds=30)).timestamp())}

    def company_news(self, *a, **k):
        return []

    company_earnings = earnings_surprise = company_news


def patch(set_, finnhub=False):
    """``set_(object, name, value)`` as monkeypatch.setattr."""
    import yfinance

    from stocklens import alerts, config, data, monitor, options, options_intel, report
    from stocklens.web import app

    for mod in (alerts, data, monitor, options, options_intel, report, app):
        if hasattr(mod, "datetime"):
            set_(mod, "datetime", Frozen)
    set_(yfinance, "Ticker", FakeTicker)
    set_(data, "_finnhub_client", lambda: FakeFinnhub() if finnhub else None)
    set_(config, "finnhub_available", lambda: finnhub)
    set_(report, "finnhub_available", lambda: finnhub)
    options._RF_CACHE.clear()


def collect(client, tmp: Path) -> dict:
    """Every surface once. ``client`` is logged in."""
    from stocklens import alerts, cli, monitor
    from stocklens.portfolio import PortfolioDB
    from stocklens.web import analyst

    monitor.save_config(monitor.MonitorConfig(symbols=["AAPL", "BRK-B", "SCHD"]))
    db = PortfolioDB()
    if not db.trades():
        db.add_transaction("AAPL", "BUY", quantity=10, price=150, date="2026-01-05")
        db.add_transaction("SCHD", "BUY", quantity=20, price=25, date="2026-01-05")
        db.record_dividend(symbol="SCHD", ex_date="2026-06-24", amount_per_share=0.26, dist_type="dividend", source="t")
        db.record_dividend(symbol="SCHD", ex_date="2026-09-23", amount_per_share=0.26, dist_type="dividend", source="t")
        alerts.add_alert("AAPL", "price_above", 1.0, "")
        alerts.add_alert("AAPL", "atm_iv_above", 1.0, "")
    out = {}
    for url in ("/api/market", "/api/quote/AAPL", "/api/portfolio", "/api/dividends",
                "/api/portfolio/intelligence?sections=performance,risk&lookback=1y",
                "/api/chart/AAPL?timeframe=1d&period=6mo", "/api/chart/AAPL?timeframe=5m&period=1d&overlays=vwap",
                "/api/analyze/AAPL?timeframe=5m&period=1mo", "/api/options/AAPL",
                "/api/options/AAPL/payoff?strategy=long_call"):
        r = client.get(url)
        out[url] = {"status": r.status_code, "body": r.json()}
    out["monitor"] = monitor.refresh_once(monitor.load_config(), {}, monitor.RateLimiter({"yahoo": (9, 9), "finnhub": (9, 9)}))
    out["alerts"] = alerts.check_alerts()
    out["ai"] = analyst.build_context("AAPL") if hasattr(analyst, "build_context") else None
    for argv in (["quote", "AAPL"], ["chart", "AAPL", "--timeframe", "5m", "--period", "1d"],
                 ["options", "AAPL", "--json"], ["portfolio", "positions", "--prices", "AAPL,SCHD"],
                 ["analyze", "AAPL"]):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(argv)
        out["cli " + " ".join(argv)] = {"code": code, "body": json.loads(buf.getvalue())}
    from stocklens import report
    text, _path = report.build_report(["AAPL"])
    out["report"] = text.splitlines()
    return _short(json.loads(json.dumps(out, default=str)))


def _short(obj):
    """Long lists (chart points) as length and hash, to keep the file small."""
    if isinstance(obj, dict):
        return {k: _short(v) for k, v in obj.items()}
    if isinstance(obj, list):
        if len(obj) > 60 and not isinstance(obj[0], (dict, list)):
            return [len(obj), hashlib.sha256(json.dumps(obj).encode()).hexdigest()[:16]]
        return [_short(v) for v in obj]
    return obj


if __name__ == "__main__":                      # run inside the v0.8.6 tree
    import conftest  # noqa: F401 — redirects every path

    from fastapi.testclient import TestClient
    from stocklens import config
    from stocklens.web import app, auth

    result = {}
    for keyed in (False, True):
        shutil.rmtree(config.DATA_DIR)          # each run starts with an empty ledger
        Path(config.DATA_DIR).mkdir()
        patch(setattr, finnhub=keyed)
        application = app.create_app()
        application.state.sessions = auth.SessionStore(path=Path(config.DATA_DIR) / "s.json")
        application.state.provider_guard.allow = lambda *_: True
        with TestClient(application) as c:
            auth.set_password("testpass123")
            assert c.post("/api/login", json={"password": "testpass123"}).status_code == 200
            result["finnhub" if keyed else "yahoo"] = collect(c, Path(config.DATA_DIR))
    Path(sys.argv[1]).write_bytes(gzip.compress(json.dumps(result, sort_keys=True).encode(), mtime=0))
