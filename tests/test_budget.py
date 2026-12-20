"""Package-level provider request budget (contract §1.1, hard rule R8).

Counting fakes stand in for yfinance and for SEC's raw network functions;
company_package runs end to end with fetch=None, offline.
(v0.5 review R6: one package made 54 Yahoo calls and fetched the same SEC
submissions JSON 8+ times — modules shared nothing.)
"""
import collections
import datetime as dt

import pandas as pd
import pytest
import yfinance

from stocklens import company, sec, sec_intel

CIK = "0000320193"
_METHODS = {"history", "get_earnings_dates", "get_info", "get_shares_full"}


def _fake_ticker_cls(calls, quote_type):
    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def __getattr__(self, name):
            if name.startswith("_"):
                raise AttributeError(name)
            if name in _METHODS:
                def method(*a, **k):
                    calls[(self.sym, f"{name}{a}{sorted(k.items())}")] += 1
                    return pd.DataFrame()
                return method
            calls[(self.sym, name)] += 1
            if name == "info":
                return {"quoteType": quote_type, "longName": "Fake", "regularMarketPrice": 100.0,
                        "sharesOutstanding": 1e9, "marketCap": 1e11}
            if name in ("dividends", "splits"):
                return pd.Series(dtype=float)
            if name in ("calendar", "analyst_price_targets"):
                return {}
            return pd.DataFrame()
    return FakeTicker


def _submissions():
    today = dt.date.today()
    forms = ([("10-K", 30), ("10-K", 395), ("10-Q", 120), ("S-3", 200)]
             + [("8-K", 10 + 30 * i) for i in range(4)] + [("4", 5 + 7 * i) for i in range(8)])
    d = lambda days: (today - dt.timedelta(days=days)).isoformat()  # noqa: E731
    return {"name": "FAKE CO", "cik": CIK, "filings": {"recent": {
        "form": [f for f, _ in forms],
        "filingDate": [d(x) for _, x in forms],
        "reportDate": [d(x + 20) for _, x in forms],
        "accessionNumber": [f"0000320193-26-{i:06d}" for i in range(len(forms))],
        "primaryDocument": [f"doc{i}.xml" if f == "4" else f"doc{i}.htm"
                            for i, (f, _) in enumerate(forms)],
        "primaryDocDescription": [f for f, _ in forms]}}}


@pytest.fixture
def counted(monkeypatch):
    yahoo, sec_calls = collections.Counter(), collections.Counter()
    sub = _submissions()

    def raw_json(url):
        sec_calls[url] += 1
        if "/submissions/" in url:
            return sub
        if "efts.sec.gov" in url:
            return {"hits": {"hits": [], "total": {"value": 0}}}
        return None

    def raw_text(url, max_bytes=0):
        sec_calls[url] += 1
        if url.endswith(".xml"):
            return ("<?xml version='1.0'?><ownershipDocument><periodOfReport>2026-01-01"
                    "</periodOfReport></ownershipDocument>")
        return "<html><body><p>Item 1A. Risk Factors. A risk.</p><p>Item 1B.</p></body></html>"

    monkeypatch.setattr(sec, "_get_json_raw", raw_json)
    monkeypatch.setattr(sec, "_get_text_raw", raw_text)
    monkeypatch.setattr(sec, "get_cik", lambda s: CIK)
    sec._FACTS_MEMO.clear()

    def use(quote_type):
        monkeypatch.setattr(yfinance, "Ticker", _fake_ticker_cls(yahoo, quote_type))
        return yahoo, sec_calls
    yield use
    sec._FACTS_MEMO.clear()


def test_equity_package_within_yahoo_budget_each_accessor_once(counted):
    yahoo, _ = counted("EQUITY")
    company.company_package("AAPL")
    assert sum(yahoo.values()) <= 16, dict(yahoo)       # contract §1.1: ≤ 16
    assert max(yahoo.values()) == 1, dict(yahoo)        # nothing fetched twice


def test_etf_package_skips_company_fetches(counted):
    yahoo, sec_calls = counted("ETF")
    company.company_package("SCHD")
    assert sum(yahoo.values()) <= 16 and max(yahoo.values()) == 1, dict(yahoo)
    names = {n for _, n in yahoo}
    assert {"income_stmt", "balance_sheet", "cashflow", "earnings_dates"}.isdisjoint(names)
    assert not sec_calls                                 # no SEC section for funds


def test_equity_package_sec_each_url_once_and_per_item_caps(counted):
    _, sec_calls = counted("EQUITY")
    company.company_package("AAPL")
    assert max(sec_calls.values()) == 1, dict(sec_calls)   # was: submissions ×8+
    urls = list(sec_calls)
    assert sum("/submissions/" in u for u in urls) == 1
    assert sum("companyfacts" in u for u in urls) <= 1
    assert sum(u.endswith(".htm") for u in urls) <= 5     # risk diff 2 + guidance ≤ 3
    assert sum("efts.sec.gov" in u for u in urls) <= 6    # ≤ 2 searches × ≤ 3 pages
    assert sum(u.endswith(".xml") for u in urls) <= sec_intel._MAX_FORM4_PARSE


def test_compare_shares_nothing_across_symbols_but_each_package_is_budgeted(counted):
    yahoo, _ = counted("EQUITY")
    company.compare_symbols(["AAPL", "MSFT"])
    per_symbol = collections.Counter(sym for sym, _ in yahoo.elements())
    assert set(per_symbol) == {"AAPL", "MSFT"}
    assert all(n <= 16 for n in per_symbol.values()), per_symbol
    assert max(yahoo.values()) == 1, dict(yahoo)


def test_no_memo_outside_a_package(counted):
    from stocklens import provider
    yahoo, _ = counted("EQUITY")
    provider.ticker("AAPL").info
    provider.ticker("AAPL").info
    assert yahoo[("AAPL", "info")] == 2


# -- contract §1.1 as amended 2026-12-20: ≤ 16 SEC requests per company
#    page, ≤ 5 requests/second, cached, User-Agent set ----------------------- #
def test_equity_package_sec_total_within_amended_limit(counted):
    _, sec_calls = counted("EQUITY")
    company.company_package("AAPL")
    assert sum(sec_calls.values()) <= 16, dict(sec_calls)


def test_sec_requests_paced_to_at_most_five_per_second(monkeypatch):
    import time
    monkeypatch.setattr(sec, "_last_request", 0.0)
    stamps = []
    for _ in range(3):
        sec._pace()
        stamps.append(time.monotonic())
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert all(g >= 0.2 for g in gaps), gaps


def test_every_sec_request_sends_the_user_agent(monkeypatch):
    import io
    import urllib.request
    from stocklens import config
    seen = []

    class Resp(io.BytesIO):
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=None):
        seen.append(req.get_header("User-agent"))
        return Resp(b"{}")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sec, "_pace", lambda: None)
    sec._get_json_raw("https://data.sec.gov/submissions/CIK0000000001.json")
    sec._get_text_raw("https://www.sec.gov/Archives/x.htm")
    assert len(seen) == 2 and all(ua == config.SEC_USER_AGENT and ua for ua in seen), seen
