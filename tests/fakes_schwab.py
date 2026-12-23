"""Hand-written fake Schwab replies (v0.8.7 contract §7.1).

Written from public community documentation, NOT recorded from Schwab. The
secrets below are marker strings: tests search every output for them.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from stocklens import schwab

NY = ZoneInfo("America/New_York")
KEY, SECRET = "MARKERKEY00001", "MARKERSECRET00002"
CALLBACK = "https://127.0.0.1:8182"
ACCESS, REFRESH, CODE = "MARKERACCESS00003", "MARKERREFRESH00004", "C0.MARKERCODE00005@"
MARKERS = (KEY, SECRET, ACCESS, REFRESH, "MARKERCODE00005", "MARKERNEW00006")
PRICES = {"AAPL": 210.0, "SPY": 610.0, "BRK/B": 510.0, "MSFT": 440.0}


def write_env(mode=0o600, text=None):
    p = schwab.folder() / schwab.ENV_FILE
    p.write_text(text or f"# comment\nSCHWAB_APP_KEY={KEY}\nSCHWAB_APP_SECRET='{SECRET}'\n"
                         f"SCHWAB_CALLBACK_URL={CALLBACK}\n")
    p.chmod(mode)
    return p


def write_token(age=3600.0, access_left=1500.0, login_id="login1", access=ACCESS):
    now = time.time()
    p = schwab.folder() / schwab.TOKEN_FILE
    p.write_text(json.dumps({"access_token": access, "refresh_token": REFRESH, "login_id": login_id,
                             "access_expires_at": now + access_left, "login_at": now - age}))
    p.chmod(0o600)
    return p


def ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def quote_reply(symbols, at=None, realtime=True, prices=PRICES):
    at = at or datetime.now(timezone.utc) - timedelta(seconds=20)
    out = {}
    for s in symbols:
        if s not in prices:
            out.setdefault("errors", {}).setdefault("invalidSymbols", []).append(s)
            continue
        p = prices[s]
        out[s] = {"assetMainType": "EQUITY", "symbol": s, "realtime": realtime,
                  "quote": {"lastPrice": p + 7, "closePrice": p - 2, "openPrice": p - 1, "highPrice": p + 1,
                            "lowPrice": p - 3, "totalVolume": 12345, "quoteTime": ms(at) + 5000},
                  "regular": {"regularMarketLastPrice": p, "regularMarketTradeTime": ms(at)},
                  "reference": {"exchangeName": "NASDAQ"}}
    return out


def candles(days, minutes=30, start=(4, 0), end=(20, 0), price=210.0):
    """Bars for each date, extended hours included, unless switched off."""
    out = []
    for d in days:
        t = datetime(d.year, d.month, d.day, *start, tzinfo=NY)
        stop = datetime(d.year, d.month, d.day, *end, tzinfo=NY)
        while t < stop:
            out.append({"open": price, "high": price + 1, "low": price - 1, "close": price + 0.5,
                        "volume": 100, "datetime": ms(t)})
            t += timedelta(minutes=minutes)
    return out


def weekdays_back(n, today=None):
    d, out = today or datetime.now(NY).date() - timedelta(days=1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def expiries(n=5):
    today = datetime.now(timezone.utc).date()
    return [(today + timedelta(days=7 * i)).isoformat() for i in range(1, n + 1)]


def chain_reply(symbol, expiry, spot=210.0, delayed=False, iv=30.0):
    def side(cp):
        return {f"{expiry}:7": {str(float(k)): [{
            "putCall": "CALL" if cp == "C" else "PUT",
            "symbol": f"{symbol:<6}{expiry[2:].replace('-', '')}{cp}{int(k * 1000):08d}",
            "strikePrice": float(k), "bid": 4.0, "ask": 4.2, "last": 4.1, "totalVolume": 50, "openInterest": 500,
            "volatility": iv if k != 230 else -999.0, "delta": 0.123456, "nonStandard": k == 235,
            "tradeTimeInLong": ms(datetime.now(timezone.utc) - timedelta(minutes=1))}]
            for k in (190, 200, 210, 220, 230, 235)}}
    return {"symbol": symbol, "status": "SUCCESS", "isDelayed": delayed, "underlyingPrice": spot,
            "underlying": {"last": spot}, "callExpDateMap": side("C"), "putExpDateMap": side("P")}


class FakeSchwab:
    """A transport. ``script[endpoint]`` may hold a status, an exception, a
    (status, headers, body) tuple or a function(params, data) giving one."""

    def __init__(self):
        self.calls, self.script = [], {}
        self.expiries = expiries()
        self.token = {"access_token": "MARKERNEW00006", "refresh_token": REFRESH, "expires_in": 1800, "scope": "api",
                      "id_token": "MARKERIDTOKEN"}

    def count(self, name):
        return sum(c[0] == name for c in self.calls)

    def __call__(self, method, url, headers, params, data):
        assert url.startswith(schwab.HOST)
        name = next(n for n, (m, p) in schwab.ENDPOINTS.items() if (m, schwab.HOST + p) == (method, url))
        self.calls.append((name, dict(params or {}), dict(data or {}), dict(headers)))
        answer = self.script.get(name)
        if callable(answer) and not isinstance(answer, type):
            answer = answer(params, data)
        if isinstance(answer, BaseException) or (isinstance(answer, type) and issubclass(answer, BaseException)):
            raise answer
        if isinstance(answer, int):
            return answer, {}, b'{"error": "text from Schwab"}'
        if isinstance(answer, tuple):
            return answer
        body = answer if answer is not None else getattr(self, "_" + name)(params, data)
        return 200, {}, json.dumps(body).encode()

    def _token(self, params, data):
        return self.token

    def _quotes(self, params, data):
        return quote_reply(params["symbols"].split(","))

    def _pricehistory(self, params, data):
        extended = params.get("needExtendedHoursData") != "false"
        hours = {} if extended else {"start": (9, 30), "end": (16, 0)}
        return {"symbol": params["symbol"], "empty": False,
                "candles": candles(weekdays_back(25), minutes=params["frequency"], **hours)}

    def _expirationchain(self, params, data):
        return {"expirationList": [{"expirationDate": e, "expirationType": "W", "standard": True}
                                   for e in self.expiries]}

    def _chains(self, params, data):
        assert params["fromDate"] == params["toDate"]
        return chain_reply(params["symbol"], params["fromDate"])


def tree_text() -> str:
    """Every file under the test's config and data folders except the two that
    must hold secrets."""
    from stocklens import config

    out = []
    for root in (schwab.folder(), config.DATA_DIR, config.CHART_DIR, config.REPORT_DIR):
        for d, _dirs, files in os.walk(root):
            for f in files:
                if f not in (schwab.ENV_FILE, schwab.TOKEN_FILE):
                    with open(os.path.join(d, f), "rb") as fh:
                        out.append(f + fh.read().decode("utf-8", "replace"))
    return "\n".join(out)
