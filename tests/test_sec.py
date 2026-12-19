"""Ticker->CIK cache: stale fallback on refresh failure, atomic writes."""
import json
import os
import time

import pytest

from stocklens import sec

PAYLOAD = {"0": {"ticker": "aapl", "cik_str": 320193},
           "1": {"ticker": "LUNR", "cik_str": 1844452}}


@pytest.fixture
def cache(tmp_path, monkeypatch):
    path = tmp_path / "sec_ticker_cik.json"
    monkeypatch.setattr(sec, "TICKER_CACHE", path)
    return path


def _age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


def test_fresh_cache_used_without_network(cache, monkeypatch):
    cache.write_text(json.dumps({"AAPL": "0000320193"}))
    monkeypatch.setattr(sec, "_get_json", lambda url: pytest.fail("network hit"))
    assert sec.get_cik("aapl") == "0000320193"


def test_refresh_writes_cache(cache, monkeypatch):
    monkeypatch.setattr(sec, "_get_json", lambda url: PAYLOAD)
    assert sec.get_cik("LUNR") == "0001844452"
    assert json.loads(cache.read_text())["AAPL"] == "0000320193"
    assert [p.name for p in cache.parent.iterdir()] == [cache.name]  # no temp left


@pytest.mark.parametrize("failure", [None, [], {}, {"0": {"bad": 1}}])
def test_failed_refresh_falls_back_to_stale_cache(cache, monkeypatch, failure):
    cache.write_text(json.dumps({"AAPL": "0000320193"}))
    _age(cache, sec._CACHE_TTL_S + 3600)
    monkeypatch.setattr(sec, "_get_json", lambda url: failure)
    assert sec.get_cik("AAPL") == "0000320193"
    assert json.loads(cache.read_text()) == {"AAPL": "0000320193"}  # untouched


def test_failed_refresh_without_cache_is_empty(cache, monkeypatch):
    monkeypatch.setattr(sec, "_get_json", lambda url: None)
    assert sec.get_cik("AAPL") is None
    assert not cache.exists()


def test_corrupt_cache_triggers_refresh(cache, monkeypatch):
    cache.write_text("{truncated")
    monkeypatch.setattr(sec, "_get_json", lambda url: PAYLOAD)
    assert sec.get_cik("AAPL") == "0000320193"
    assert json.loads(cache.read_text())["LUNR"] == "0001844452"


def test_write_failure_keeps_old_cache_and_cleans_temp(cache, monkeypatch):
    cache.write_text(json.dumps({"OLD": "0000000001"}))

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(sec.os, "replace", boom)
    sec._write_cik_cache({"NEW": "0000000002"})
    assert json.loads(cache.read_text()) == {"OLD": "0000000001"}
    assert [p.name for p in cache.parent.iterdir()] == [cache.name]


# --- valuation history facts: fiscal Q4 derivation (blocker #6) ------------
def _fact(start, end, filed, val, form="10-Q"):
    return {"start": start, "end": end, "filed": filed, "val": val, "form": form}


def test_quarterly_flow_derives_fiscal_q4_and_keeps_first_disclosure():
    us_gaap = {"Revenues": {"units": {"USD": [
        _fact("2025-09-28", "2025-12-27", "2026-01-30", 140.0),
        _fact("2025-09-28", "2025-12-27", "2027-01-30", 999.0),   # later restatement ignored
        _fact("2025-12-28", "2026-03-28", "2026-05-01", 110.0),
        _fact("2026-03-29", "2026-06-27", "2026-08-01", 105.0),
        _fact("2025-09-28", "2026-09-26", "2026-10-31", 470.0, "10-K"),   # FY
    ]}}}
    q = sec._quarterly_flow(us_gaap, ("Revenues",))
    assert [x["end"] for x in q] == ["2025-12-27", "2026-03-28", "2026-06-27", "2026-09-26"]
    assert q[0]["val"] == 140.0                    # first disclosure wins
    q4 = q[-1]
    assert q4["derived"] is True and q4["val"] == 470.0 - 140.0 - 110.0 - 105.0
    assert q4["filed"] == "2026-10-31"             # usable only once the 10-K is filed


def test_quarterly_flow_no_derivation_when_q4_filed_or_incomplete():
    filed_q4 = {"Revenues": {"units": {"USD": [
        _fact("2026-01-01", "2026-03-31", "2026-05-01", 1.0),
        _fact("2026-04-01", "2026-06-30", "2026-08-01", 1.0),
        _fact("2026-07-01", "2026-09-30", "2026-11-01", 1.0),
        _fact("2026-10-01", "2026-12-31", "2027-02-01", 1.0),
        _fact("2026-01-01", "2026-12-31", "2027-02-20", 9.0, "10-K"),
    ]}}}
    assert not any(x["derived"] for x in sec._quarterly_flow(filed_q4, ("Revenues",)))
    missing_q2 = {"Revenues": {"units": {"USD": [
        _fact("2026-01-01", "2026-03-31", "2026-05-01", 1.0),
        _fact("2026-07-01", "2026-09-30", "2026-11-01", 1.0),
        _fact("2026-01-01", "2026-12-31", "2027-02-20", 9.0, "10-K"),
    ]}}}
    assert not any(x["derived"] for x in sec._quarterly_flow(missing_q2, ("Revenues",)))


# --------------------------------------------------------------------------- #
# annual diluted EPS (fallback for EPS YoY when Yahoo has no EPS row)
# --------------------------------------------------------------------------- #
def test_annual_eps_latest_filing_and_computed_fallback(monkeypatch):
    def fy(end, start, val, filed, form="10-K"):
        return {"start": start, "end": end, "val": val, "filed": filed, "form": form}
    facts = {"facts": {"us-gaap": {
        "EarningsPerShareDiluted": {"units": {"USD/shares": [
            fy("2019-09-28", "2018-09-30", 11.89, "2019-10-31"),      # pre-split as filed
            fy("2019-09-28", "2018-09-30", 2.97, "2021-10-29"),       # restated after 4:1
            fy("2020-09-26", "2019-09-29", 3.28, "2020-10-30"),
            {"start": "2020-06-28", "end": "2020-09-26", "val": 0.73, "filed": "2020-10-30"},  # quarter: ignored
        ]}},
        "NetIncomeLoss": {"units": {"USD": [fy("2021-09-25", "2020-09-27", 94.68e9, "2021-10-29")]}},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
            fy("2021-09-25", "2020-09-27", 16.865e9, "2021-10-29")]}},
    }}}
    monkeypatch.setattr(sec, "get_cik", lambda s: "0000320193")
    monkeypatch.setattr(sec, "_company_facts_json", lambda cik: facts)
    pts = sec.annual_eps("AAPL")
    assert [(p["period_end"], p["eps"]) for p in pts] == [
        ("2019-09-28", 2.97), ("2020-09-26", 3.28), ("2021-09-25", pytest.approx(5.6140, abs=1e-4))]
    assert pts[0]["method"].endswith("EarningsPerShareDiluted")
    assert "NetIncomeLoss" in pts[2]["method"]


def test_annual_eps_none_without_cik(monkeypatch):
    monkeypatch.setattr(sec, "get_cik", lambda s: None)
    assert sec.annual_eps("ZZZZ") is None
