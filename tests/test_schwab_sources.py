"""One source per value, chart and options package; nothing changes without
Schwab (docs/v087-contract.md §1, §4.2, §4.3, §5). Fake replies only."""
import ast
import gzip
import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import fakes_schwab as F
import v086_routes as V
from stocklens import data, monitor, options, options_intel, schwab, schwab_data

ROOT = Path(__file__).resolve().parent.parent
OLD = json.loads(gzip.decompress((ROOT / "tests/fixtures/v086_routes.json.gz").read_bytes()))


@pytest.fixture
def app_client(tmp_path):
    from fastapi.testclient import TestClient
    from stocklens.web import app, auth

    application = app.create_app()
    application.state.sessions = auth.SessionStore(path=tmp_path / "s.json")
    application.state.provider_guard.allow = lambda *_: True
    with TestClient(application) as c:
        auth.set_password("testpass123")
        assert c.post("/api/login", json={"password": "testpass123"}).status_code == 200
        yield c


@pytest.fixture
def fake(monkeypatch):
    f = F.FakeSchwab()
    monkeypatch.setattr(schwab, "transport", f)
    F.write_env()
    F.write_token()
    return f


# -- H6: without Schwab, everything equals v0.8.6 plus the listed additions ------ #
NEW_KEYS = {"quote_time_utc", "delay", "volume_source", "price_sources", "source_label", "adjustment", "session",
            "other_source", "chain_as_of_utc"}
CHANGED = [  # (path, what the new value must be, given the old one)
    (r"chart/AAPL\?timeframe=5m.*/layout/title/text$", lambda a, b: b == a + " · Yahoo · regular hours"),
    (r"(alerts\[\d\]/detail|report\[\d+\])$", lambda a, b: b == a + " (source: yahoo)"),
    (r"report\[\d+\]$", lambda a, b: a.startswith("|") and b.startswith(a[:-1])),
    (r"report\[\d+\]$", lambda a, b: re.sub(r"price of \S+ \(delayed\); ", "", b) == a),
    (r"(html_path|chart_html|generated_at_utc|as_of_utc)$", lambda a, b: True),       # file names, clock
    (r"^/finnhub/monitor/cache/[^/]+/previous_close$", lambda a, b: b == a + 1),      # Finnhub's own, not Yahoo's
]
ADDED = [r"iv_history/snapshots\[\d\]/source$", r"payoff\?.*/body/(source|data_class)$", r"cli chart .*/body/source$"]


def differences(old, new, path=""):
    if isinstance(old, dict) and isinstance(new, dict):
        for k in old.keys() | new.keys():
            p = f"{path}/{k}"
            if k not in old:
                if k not in NEW_KEYS and not any(re.search(r, p) for r in ADDED):
                    yield f"{p}: added"
            elif k not in new:
                yield f"{p}: gone"
            else:
                yield from differences(old[k], new[k], p)
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            yield from differences(a, b, f"{path}[{i}]")
    elif old != new and not any(re.search(r, path) and ok(old, new) for r, ok in CHANGED):
        yield f"{path}: {str(old)[:80]!r} -> {str(new)[:80]!r}"


@pytest.mark.parametrize("keyed", ["yahoo", "finnhub"])
def test_h6_without_schwab_every_surface_equals_v086(app_client, monkeypatch, tmp_path, keyed):
    V.patch(monkeypatch.setattr, finnhub=keyed == "finnhub")
    new = V.collect(app_client, tmp_path)
    assert list(differences(OLD[keyed], new, f"/{keyed}")) == []
    assert "schwab" not in json.dumps(new).lower()


# -- H5: every value carries the source it really came from ----------------------- #
@pytest.mark.parametrize("case, source, reason", [
    ("up", "schwab", None), ("down", "yahoo", "server_error"), ("expired", "yahoo", "expired")])
def test_h5_each_price_matches_its_source(app_client, fake, monkeypatch, tmp_path, capsys, case, source, reason):
    V.patch(monkeypatch.setattr)
    monkeypatch.setattr(monitor, "datetime", datetime)              # Schwab's times are real ones here
    schwab_price, yahoo_price = F.PRICES["AAPL"], V.PRICE["AAPL"]
    assert schwab_price != yahoo_price
    price = schwab_price if source == "schwab" else yahoo_price
    if case == "expired":
        F.write_token(age=8 * 86400)
    if case == "down":
        fake.script.update(quotes=500, chains=500, pricehistory=500, expirationchain=500)

    def note(o):
        return (o.get("fallback") or {}).get("reason") in ((reason, "paused") if reason else (None,))
    row = app_client.get("/api/market").json()["watchlist"]
    V.collect(app_client, tmp_path)                                  # sets the ledger, watchlist and alerts
    if case == "down":
        schwab._update_state(lambda s: s.update(paused_until=0))
    row = {r["symbol"]: r for r in app_client.get("/api/market").json()["watchlist"]}
    assert (row["AAPL"]["price"], row["AAPL"]["source"], row["AAPL"]["volume_source"]) == (price, source, source)
    assert note(row["AAPL"]) and row["AAPL"]["quote_time_utc"]
    q = app_client.get("/api/quote/AAPL").json()
    assert q["yahoo"]["last_price"] == yahoo_price
    assert (q["schwab"] or {}).get("last_price") == (schwab_price if source == "schwab" else None)
    pf = app_client.get("/api/portfolio").json()
    assert pf["positions"]["AAPL"]["market_value"] == 10 * price
    assert pf["price_sources"]["AAPL"]["source"] == source and note(pf["price_sources"]["AAPL"])
    # SCHD is unknown to the fake Schwab, so one table may have two sources: each is named
    assert pf["price_sources"]["SCHD"]["source"] == "yahoo"
    assert pf["prices_source"] == ("mixed" if source == "schwab" else "yahoo")
    if source == "schwab":
        assert pf["prices_sources"] == {"schwab": 1, "yahoo": 1}
    op = app_client.get("/api/options/AAPL").json()
    assert op["source"] == op["chain"]["source"] == op["analysis"]["put_call"]["source"] == source and note(op)
    assert op["spot"] == price and op["calendar"]["source"] == source
    assert op["analysis"]["unusual_activity"]["source"] == source
    po = app_client.get("/api/options/AAPL/payoff?strategy=long_call").json()
    assert po["source"] == source and f"{source} (" in Path(po["html_path"]).read_text()
    ch = app_client.get("/api/chart/AAPL?timeframe=5m&period=1d").json()
    assert ch["meta"]["source"] == source and note(ch["meta"])
    assert ch["meta"]["source_label"] in ch["layout"]["title"]["text"] and ch["meta"]["session"] == "regular"
    from stocklens import alerts, report
    from stocklens.web import analyst
    ctx = analyst.build_context("AAPL")["quote"]
    assert (ctx["last_price"], ctx["source"]) == (price, source)
    with alerts._conn(None) as con:
        con.execute("UPDATE alerts SET last_triggered_utc=NULL")
    details = [a["detail"] for a in alerts.check_alerts()]
    assert len(details) == 2 and all(f"(source: {source})" in d for d in details)
    text = report.build_report(["AAPL"])[0]
    assert f"{price:,.2f}" in text and ("Charles Schwab" in text) == (source == "schwab")
    assert ("not from Schwab" in text.split("## SCHD")[0]) == (source != "schwab")
    st = monitor.refresh_once(monitor.load_config(), {}, monitor.RateLimiter({"yahoo": (9, 9)}))
    assert (st["cache"]["AAPL"]["price"], st["cache"]["AAPL"]["source"]) == (price, source)
    intel = app_client.get("/api/portfolio/intelligence?sections=performance,risk&lookback=1y").json()
    want = "ledger × schwab:quote + yahoo:quote" if source == "schwab" else "ledger × yahoo:quote"
    assert intel["risk"]["sources"]["weights"].startswith(want)
    assert ("not from Schwab" in intel["risk"]["sources"]["weights"])            # SCHD, or everything
    assert note(po) and note(ctx) and note(st["cache"]["AAPL"])
    dv = app_client.get("/api/dividends").json()["price_sources"]
    assert dv["AAPL"]["source"] == source and dv["SCHD"]["source"] == "yahoo" and note(dv["AAPL"])
    table_row = next(line for line in text.splitlines() if line.startswith("| AAPL"))
    assert f"| {source}, " in table_row
    from stocklens import cli
    capsys.readouterr()
    assert cli.main(["portfolio", "positions", "--prices", "AAPL,SCHD"]) == 0
    assert json.loads(capsys.readouterr().out)["price_sources"]["AAPL"].startswith(source + ", ")
    assert cli.main(["quote", "AAPL"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["schwab"] or {}).get("last_price") == (price if source == "schwab" else None)
    assert cli.main(["options", "payoff", "AAPL", "--strategy", "long_call"]) == 0
    out = capsys.readouterr().out
    assert f"chain: {source} (" in out and ("not from Schwab" in out) == (source != "schwab")
    assert intel["risk"]["sources"]["returns"].startswith("yahoo:history")
    assert "text from Schwab" not in json.dumps([row, q, pf, op, ch, ctx, intel])


def test_schwab_then_finnhub_then_yahoo(app_client, fake, monkeypatch):
    V.patch(monkeypatch.setattr, finnhub=True)
    monkeypatch.setattr(monitor, "datetime", datetime)
    monitor.save_config(monitor.MonitorConfig(symbols=["AAPL", "SCHD"]))
    rows = app_client.get("/api/market").json()["watchlist"]
    assert [r["source"] for r in rows] == ["schwab", "finnhub"]
    assert rows[1]["volume_source"] == "yahoo" and rows[1]["fallback"]["reason"] == "unknown_symbol"


def test_a_list_of_quotes_is_one_request_per_25_symbols(fake):
    names = ["AAPL", "SPY", "MSFT"] + ["A" + a + b for a in "BCDEFG" for b in "HIJKL"]
    schwab_data.quotes(names)
    assert [len(c[1]["symbols"].split(",")) for c in fake.calls] == [25, 8]


def test_the_monitor_asks_yahoo_only_for_what_schwab_did_not_serve(fake, monkeypatch):
    asked = []
    monkeypatch.setattr(data, "get_quote", lambda s: asked.append(s) or {"last_price": 1.0, "source": "yahoo"})
    monkeypatch.setattr(data, "_finnhub_client", lambda: None)
    st = monitor.refresh_once(monitor.MonitorConfig(symbols=["AAPL", "SPY", "MSFT", "ZZZZ"]), {},
                              monitor.RateLimiter({"yahoo": (0.0, 1)}))
    assert asked == ["ZZZZ"] and st["cache"]["MSFT"]["source"] == "schwab"


# -- symbols ------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol, sent", [
    ("aapl", "AAPL"), ("BRK.B", "BRK/B"), ("BRK-B", "BRK/B"), ("BF.A", "BF/A"), ("^IRX", None), ("BTC-USD", None),
    ("RY.TO", None), ("BAC-PL", None), ("SAP.V", None), ("AAPL,MSFT", None), ("TOOLONG", None), ("", None),
    ("AAPL\n", None), ("EURUSD=X", None), ("7203.T", None), ("ÄPL", None)])
def test_symbols_sent_to_schwab(symbol, sent):
    assert schwab_data.schwab_symbol(symbol) == sent


def test_symbols_that_never_go_to_schwab_carry_no_fallback_note(fake, monkeypatch):
    monkeypatch.setattr(data, "get_quote", lambda s: {"last_price": 1.0, "source": "yahoo"})
    assert "fallback" not in data.market_quote("BTC-USD") and fake.calls == []


# -- quotes ------------------------------------------------------------------------------- #
def test_quote_uses_the_regular_price_and_its_own_time(fake):
    at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=3)
    fake.script["quotes"] = lambda p, d: F.quote_reply(["AAPL"], at=at)
    q = data.market_quote("AAPL")
    assert q["last_price"] == 210.0 and q["previous_close"] == 208.0        # not the 217 after-hours price
    assert q["quote_time_utc"] == at.isoformat() and q["market_cap"] is None and q["currency"] is None


@pytest.mark.parametrize("change", [
    {"regular": {}}, {"regular": {"regularMarketLastPrice": 210.0}}, {"regular": {"regularMarketLastPrice": "NaN",
     "regularMarketTradeTime": 1}}, {"regular": {"regularMarketLastPrice": -999, "regularMarketTradeTime": 1}},
    {"regular": {"regularMarketLastPrice": 0, "regularMarketTradeTime": 1}},
    {"regular": {"regularMarketLastPrice": 5, "regularMarketTradeTime": 9_999_999_999_999}}, {"regular": None}])
def test_a_quote_without_price_or_time_is_a_failure(fake, change):
    fake.script["quotes"] = lambda p, d: {"AAPL": {**F.quote_reply(["AAPL"])["AAPL"], **change}}
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "no_data"})


@pytest.mark.parametrize("flag, want", [(True, "realtime"), (False, "delayed"), (None, "unknown"), ("yes", "unknown")])
def test_delay_is_what_schwab_says(fake, flag, want):
    fake.script["quotes"] = lambda p, d: F.quote_reply(["AAPL"], realtime=flag)
    assert schwab_data.quotes(["AAPL"])[0]["AAPL"]["delay"] == want


OPEN = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)
CLOSED = datetime(2026, 12, 22, 23, 0, tzinfo=timezone.utc)
HALF_DAY = datetime(2026, 12, 24, 19, 0, tzinfo=timezone.utc)               # 14:00 in New York


@pytest.mark.parametrize("now, age, delay, want", [
    (OPEN, 60, "realtime", "realtime"), (OPEN, 121, "realtime", "delayed"), (OPEN, 60, "delayed", "delayed"),
    (OPEN, 60, "unknown", "delayed"), (OPEN, 5 * 86400, "realtime", "stale"),
    (CLOSED, 7200, "realtime", "delayed"), (HALF_DAY, 3600, "realtime", "delayed"),
    (HALF_DAY, 60, "realtime", "delayed"), (HALF_DAY, 5 * 86400, "realtime", "delayed")])
def test_staleness_of_a_schwab_quote(now, age, delay, want):
    q = {"source": "schwab", "delay": delay, "fetched_at_utc": now.isoformat(),
         "quote_time_utc": (now - timedelta(seconds=age)).isoformat()}
    assert monitor.quote_staleness(q, monitor.is_market_open(now), now) == want


def test_yahoo_quote_time_comes_from_metadata_without_another_request(monkeypatch):
    """The real yfinance classes on canned chart replies."""
    import yfinance
    from yfinance.data import YfData

    end = int(datetime(2026, 12, 21, 21, 0, 1, tzinfo=timezone.utc).timestamp())
    days = [end - 86400 * i for i in range(300, 0, -1)]
    chart = {"chart": {"error": None, "result": [{
        "meta": {"symbol": "AAPL", "currency": "USD", "exchangeName": "NMS", "exchangeTimezoneName": "America/New_York",
                 "timezone": "EST", "gmtoffset": -18000, "instrumentType": "EQUITY", "regularMarketTime": end,
                 "regularMarketPrice": 5.0, "priceHint": 2, "dataGranularity": "1d", "range": "", "validRanges": [],
                 "firstTradeDate": days[0], "currentTradingPeriod": {k: {
                     "timezone": "EST", "start": end - 23400, "end": end, "gmtoffset": -18000}
                     for k in ("pre", "regular", "post")}},
        "timestamp": days, "indicators": {"quote": [{k: [5.0] * 300 for k in ("open", "high", "low", "close", "volume")}],
                                          "adjclose": [{"adjclose": [5.0] * 300}]}}]}}
    urls = []

    class R:
        status_code = 200

        def __init__(self, reply): self.text = json.dumps(reply)
        def json(self): return json.loads(self.text)

    def get(self, url, *a, **k):
        urls.append(url)
        return R(chart if "/chart/" in url else {"timeseries": {"result": [{"shares_out": [10], "timestamp": [end]}], "error": None},
                                                 "quoteSummary": {"result": [], "error": None},
                                                 "quoteResponse": {"result": [], "error": None}})
    monkeypatch.setattr(YfData, "get", get)
    monkeypatch.setattr(YfData, "cache_get", get)
    monkeypatch.setattr(yfinance.Ticker, "_get_ticker_tz", lambda self, *a, **k: "America/New_York", raising=False)
    real, seen = data._yahoo_quote_time, {}

    def timed(ticker):
        before = len(urls)
        seen["value"] = real(ticker)
        seen["extra"] = len(urls) - before
        return seen["value"]
    monkeypatch.setattr(data, "_yahoo_quote_time", timed)
    q = data.get_quote("AAPL")
    assert q["quote_time_utc"] == "2026-12-21T21:00:01+00:00", q
    assert seen["extra"] == 0 and urls


# -- charts ----------------------------------------------------------------------------------- #
@pytest.mark.parametrize("tf, period, sessions", [("1m", "1d", 1), ("1m", "5d", 5), ("5m", "1d", 1), ("15m", "5d", 5)])
def test_bars_are_whole_regular_sessions_in_new_york_time(fake, tf, period, sessions):
    hist = data.fetch_chart_history("AAPL", tf, period)
    df = hist["df"]
    assert hist["source"] == "schwab" and str(df.index.tz) == "America/New_York"
    assert len(set(df.index.date)) == sessions and df.index.is_monotonic_increasing and df.index.is_unique
    assert all(monitor.in_regular_session(t) for t in df.index)
    params = fake.calls[-1][1]
    assert params["needExtendedHoursData"] == "false" and params["endDate"] > params["startDate"]


def _bars_of(monkeypatch, fake, rows):
    fake.script["pricehistory"] = lambda p, d: {"symbol": p["symbol"], "candles": rows}


def test_extended_hours_and_half_days_are_dropped(fake, monkeypatch):
    days = [date(2026, 11, 25), date(2026, 11, 27)]                 # the day after Thanksgiving closes at 13:00
    _bars_of(monkeypatch, fake, F.candles(days))
    df = schwab_data.bars("AAPL", "30m", "5d")["df"]
    last = {d: max(t for t in df.index if t.date() == d).strftime("%H:%M") for d in days}
    assert last == {days[0]: "15:30", days[1]: "12:30"} and df.index[0].strftime("%H:%M") == "09:30"


def test_messy_bars_are_cleaned(fake, monkeypatch):
    rows = F.candles([date(2026, 12, 21)], start=(9, 30), end=(11, 0))
    rows = rows[::-1] + [rows[0], {**rows[1], "datetime": rows[1]["datetime"] + 60000, "close": None}]
    _bars_of(monkeypatch, fake, rows)
    df = schwab_data.bars("AAPL", "30m", "1d")["df"]
    assert len(df) == 3 and df.index.is_monotonic_increasing


@pytest.mark.parametrize("reply, code", [
    ({"symbol": "MSFT", "candles": []}, "bad_reply"), ({"symbol": "AAPL"}, "bad_reply"),
    ({"symbol": "AAPL", "candles": []}, "no_data"), ({"symbol": "AAPL", "candles": [1]}, "bad_reply")])
def test_an_unusable_chart_falls_back_whole(fake, monkeypatch, reply, code):
    V.patch(monkeypatch.setattr)
    fake.script["pricehistory"] = lambda p, d: reply
    hist = data.fetch_chart_history("AAPL", "5m", "1d")
    assert hist["source"] == "yahoo" and hist["fallback"] == {"from": "schwab", "reason": code}
    assert hist["meta"]["source"] == "yahoo" and hist["meta"]["session"] == "regular"


@pytest.mark.parametrize("tf, period", [("1d", "1y"), ("1wk", "1y"), ("1h", "5d"), ("2m", "5d"), ("1m", "1mo"),
                                        ("5m", "3mo"), ("5m", None), ("1mo", "1y")])
def test_other_charts_stay_on_yahoo_without_a_note(fake, monkeypatch, tf, period):
    V.patch(monkeypatch.setattr)
    hist = data.fetch_chart_history("AAPL", tf, period)
    assert hist["source"] == "yahoo" and "fallback" not in hist and fake.calls == []


def test_yahoo_intraday_switches_extended_hours_off(monkeypatch):
    seen = []
    V.patch(monkeypatch.setattr)
    monkeypatch.setattr(V.FakeTicker, "history", lambda self, **kw: seen.append(kw) or V._history(self.sym, **kw))
    data.fetch_history("AAPL", "5m", "1d")
    data.fetch_history("AAPL", "1d", "1y")
    assert seen[0]["prepost"] is False and "prepost" not in seen[1]


def test_calculations_never_use_schwab_bars(app_client, fake, monkeypatch):
    V.patch(monkeypatch.setattr)
    r = app_client.get("/api/analyze/AAPL?timeframe=5m&period=1d")
    assert r.status_code == 200 and fake.count("pricehistory") == 0
    assert app_client.get("/api/analyze/AAPL?timeframe=30m&period=1d").status_code == 400
    assert app_client.get("/api/chart/AAPL?timeframe=30m&period=1d").json()["meta"]["source"] == "schwab"
    callers = {}
    for p in ROOT.glob("stocklens/**/*.py"):
        for node in ast.walk(ast.parse(p.read_text())):
            name = getattr(node, "attr", None) or getattr(node, "id", None)
            if name in ("fetch_chart_history", "bars") and isinstance(getattr(node, "ctx", None), ast.Load):
                owner = getattr(getattr(node, "value", None), "id", "")
                if name == "fetch_chart_history" or owner == "schwab_data":
                    callers.setdefault(name, set()).add(p.name)
    assert callers == {"fetch_chart_history": {"app.py", "cli.py"}, "bars": {"data.py"}}


# -- options --------------------------------------------------------------------------------------- #
def test_options_package_is_one_source(fake):
    p = options_intel.options_package("AAPL")
    assert p["source"] == "schwab" and p["data_class"] == "live" and "fallback" not in p
    assert p["selected_expiry"] == fake.expiries[0] and fake.count("chains") == 4
    c = {(x["type"], x["strike"]): x for x in p["chain"]["contracts"]}
    atm = c[("call", 210.0)]
    assert atm["implied_volatility"] == pytest.approx(0.30) and atm["iv_valid"]
    assert atm["delta"] is not None and atm["delta"] != 0.123456                   # ours, not Schwab's
    assert c[("call", 230.0)]["implied_volatility"] is None                       # -999
    assert ("call", 235.0) not in c and "2 non-standard" in p["errors"][0]
    assert " " not in atm["contract_symbol"]
    assert "(Schwab)" in p["assumptions"]["implied_volatility"] and "Yahoo" not in p["classification_legend"]["measured"]
    assert options_intel.CLASSIFICATION_LEGEND["measured"].count("Yahoo") == 1    # the shared text is untouched


@pytest.mark.parametrize("flag, want", [(False, "live"), (True, "delayed"), (None, "delayed")])
def test_options_data_class_is_what_schwab_says(fake, flag, want):
    fake.script["chains"] = lambda p, d: F.chain_reply("AAPL", p["fromDate"], delayed=flag)
    p = options_intel.options_package("AAPL", include_payoffs=False)
    assert p["data_class"] == want and ("real-time" in p["notes"][-1]) == (want == "live")


def test_a_failure_halfway_refetches_everything_from_yahoo_and_leaves_no_trace(fake, monkeypatch):
    from stocklens import config
    V.patch(monkeypatch.setattr)
    fake.expiries = list(V.EXPIRIES)
    n = iter(range(9))
    fake.script["chains"] = lambda p, d: 500 if next(n) == 2 else F.chain_reply("AAPL", p["fromDate"])
    p = options_intel.options_package("AAPL")
    assert fake.count("chains") == 3
    assert p["source"] == "yahoo" and p["fallback"]["reason"] == "server_error" and p["spot"] == V.PRICE["AAPL"]
    lines = (config.DATA_DIR / "iv_snapshots" / "AAPL.jsonl").read_text().splitlines()
    assert [json.loads(x)["source"] for x in lines] == ["yahoo"]


def test_iv_history_never_mixes_sources(fake, monkeypatch):
    from stocklens import config
    folder = config.DATA_DIR / "iv_snapshots"
    folder.mkdir(parents=True)
    old = {"ts_utc": "2026-01-02T00:00:00+00:00", "expiry": fake.expiries[0], "atm_strike": 1, "atm_iv_call": 0.2,
           "atm_iv_put": 0.2}
    (folder / "AAPL.jsonl").write_text(json.dumps(old) + "\n")
    options_intel.options_package("AAPL")
    h = options_intel.options_package("AAPL")["iv_history"]
    assert [s["source"] for s in h["snapshots"]] == ["schwab"] and h["other_source"] == 1
    assert "1 snapshot(s) from another source" in h["note"]
    assert options_intel.iv_snapshot_log("AAPL")["count"] == 2


def test_an_expiration_schwab_does_not_list_goes_to_yahoo(fake, monkeypatch):
    V.patch(monkeypatch.setattr)
    chain = options.market_chain("AAPL", "2027-06-18")
    assert chain["source"] == "yahoo" and chain["fallback"]["reason"] == "no_data" and fake.count("chains") == 0


@pytest.mark.parametrize("reply, code", [
    (lambda p, d: {**F.chain_reply("AAPL", p["fromDate"]), "symbol": "MSFT"}, "unknown_symbol"),
    (lambda p, d: F.chain_reply("AAPL", "2027-12-17"), "bad_reply"),
    (lambda p, d: {**F.chain_reply("AAPL", p["fromDate"]), "underlyingPrice": None, "underlying": None}, "no_data"),
    (lambda p, d: {"symbol": "AAPL", "status": "FAILED"}, "no_data")])
def test_an_unusable_chain_is_a_failure(fake, reply, code):
    fake.script["chains"] = reply
    with pytest.raises(schwab.SchwabError) as e:
        schwab_data.chain("AAPL", fake.expiries[0])
    assert e.value.code == code


def test_early_closes_end_the_session():
    assert monitor.session_open(HALF_DAY - timedelta(hours=1, minutes=1)) and not monitor.session_open(HALF_DAY)
    assert monitor.is_market_open(HALF_DAY)                        # the v0.2 rule is unchanged


def test_a_new_login_does_not_see_old_bars_or_chains(fake):
    for _ in range(2):
        schwab_data.bars("AAPL", "5m", "1d")
        schwab_data.chain("AAPL", fake.expiries[0])
    F.write_token(login_id="login2")
    schwab_data.bars("AAPL", "5m", "1d")
    schwab_data.chain("AAPL", fake.expiries[0])
    assert fake.count("pricehistory") == fake.count("chains") == 2


def test_cached_quotes_do_not_wait_for_a_slow_request(fake):
    schwab_data.quotes(["AAPL"])
    started = threading.Event()
    fake.script["quotes"] = lambda p, d: started.set() or time.sleep(1.0) or F.quote_reply(["SPY"])
    t = threading.Thread(target=schwab_data.quotes, args=(["SPY"],))
    t.start()
    started.wait(5)
    t0 = time.monotonic()
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0] and time.monotonic() - t0 < 0.5
    t.join()


def test_an_outage_is_paid_for_once(fake):
    def slow(params, data):
        time.sleep(0.4)
        raise TimeoutError
    fake.script["quotes"] = slow
    names = [a + b for a in "ABCDEFGH" for b in "KLMNOPQRST"]
    out = []
    ts = [threading.Thread(target=lambda: out.append(schwab_data.quotes(names)[1])) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert fake.count("quotes") == 1 and all(set(r.values()) == {"timeout"} and len(r) == 80 for r in out)


@pytest.mark.parametrize("name", ["quotes", "pricehistory", "expirationchain", "chains"])
@pytest.mark.parametrize("junk", [[], 1, "x", {"a": []}, [[]], None])
def test_replies_of_any_shape_never_crash(fake, name, junk):
    base = {"quotes": lambda j: {"AAPL": {"symbol": "AAPL", "quote": j, "regular": j, "reference": j}},
            "pricehistory": lambda j: {"symbol": "AAPL", "candles": [{"datetime": j, "close": j}]},
            "expirationchain": lambda j: {"expirationList": [{"expirationDate": j}]},
            "chains": lambda j: {"symbol": "AAPL", "underlyingPrice": 1, "callExpDateMap": {fake.expiries[0]: {"1": j}},
                                 "putExpDateMap": j}}[name]
    fake.script[name] = lambda p, d: base(junk)
    if name == "quotes":
        assert schwab_data.quotes(["AAPL"])[0] == {}
        return
    with pytest.raises(schwab.SchwabError):
        {"pricehistory": lambda: schwab_data.bars("AAPL", "5m", "1d"), "expirationchain": lambda: schwab_data.expirations("AAPL"),
         "chains": lambda: schwab_data.chain("AAPL", fake.expiries[0])}[name]()


def test_a_missing_volume_is_missing(fake, monkeypatch):
    rows = F.candles([date(2026, 12, 21)], start=(9, 30), end=(11, 0))
    del rows[1]["volume"]
    _bars_of(monkeypatch, fake, rows)
    v = schwab_data.bars("AAPL", "30m", "1d")["df"]["volume"]
    assert v.isna().tolist() == [False, True, False]


@pytest.mark.parametrize("symbol, session", [("AAPL", "regular"), ("BRK-B", "regular"), ("BAC-PL", "regular"),
                                             ("RY.TO", "regular"), ("BTC-USD", None), ("ES=F", None), ("EURUSD=X", None)])
def test_regular_hours_are_only_claimed_where_they_exist(monkeypatch, symbol, session):
    V.patch(monkeypatch.setattr)
    assert data.fetch_chart_history(symbol, "5m", "1d")["meta"]["session"] == session


# -- cache ------------------------------------------------------------------------------------------------ #
@pytest.mark.parametrize("is_open, ttl", [(True, 15), (False, 300)])
def test_quote_cache_lifetime_and_original_time(fake, monkeypatch, is_open, ttl):
    clock = [1000.0]
    monkeypatch.setattr(schwab_data.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(schwab_data, "_market_open", lambda: is_open)
    first = schwab_data.quotes(["AAPL"])[0]["AAPL"]
    clock[0] += ttl - 1
    again = schwab_data.quotes(["AAPL"])[0]["AAPL"]
    assert again == first and fake.count("quotes") == 1
    again["last_price"] = -1                                       # callers get their own copy
    clock[0] += 2
    assert schwab_data.quotes(["AAPL"])[0]["AAPL"]["last_price"] == 210.0 and fake.count("quotes") == 2


def test_a_value_from_before_the_opening_or_close_does_not_live_long(fake, monkeypatch):
    clock, is_open = [1000.0], [False]
    monkeypatch.setattr(schwab_data.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(schwab_data, "_market_open", lambda: is_open[0])
    schwab_data.quotes(["AAPL"])
    is_open[0] = True
    clock[0] += 20
    schwab_data.quotes(["AAPL"])
    is_open[0] = False                                             # stored while open
    clock[0] += 20
    schwab_data.quotes(["AAPL"])
    assert fake.count("quotes") == 3


def test_simultaneous_requests_make_one_call(fake):
    fake.script["pricehistory"] = lambda p, d: time.sleep(0.1) or fake._pricehistory(p, d)
    fake.script["quotes"] = lambda p, d: time.sleep(0.1) or F.quote_reply(["AAPL"])
    out = []
    ts = [threading.Thread(target=f) for _ in range(4) for f in (
        lambda: out.append(len(schwab_data.bars("AAPL", "5m", "1d")["df"])),
        lambda: out.append(schwab_data.quotes(["AAPL"])[0]["AAPL"]["last_price"]))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert fake.count("pricehistory") == fake.count("quotes") == 1 and len(out) == 8


def test_the_cache_is_bounded_and_failures_are_not_kept(fake):
    for i in range(300):
        schwab_data._store(("quote", "x", str(i)), {})
    assert len(schwab_data._cache) == 256
    fake.script["pricehistory"] = 400
    for _ in range(2):
        with pytest.raises(schwab.SchwabError):
            schwab_data.bars("AAPL", "5m", "1d")
    assert fake.count("pricehistory") == 2


# -- status route ------------------------------------------------------------------------------------------------ #
def test_status_route_needs_a_session_and_is_not_budgeted(app_client, fake):
    from stocklens.web import app
    assert "/api/schwab/status" in app._ProviderGuard._CHEAP_PATHS
    s = app_client.get("/api/schwab/status")
    assert s.json()["state"] == "connected" and s.json()["days_left"] == 6 and fake.calls == []
    assert not any(m in s.text for m in (*F.MARKERS, F.CALLBACK, str(schwab.folder())))
    app_client.cookies.clear()
    assert app_client.get("/api/schwab/status").status_code == 401
