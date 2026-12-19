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
