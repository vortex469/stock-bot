"""Offline tests for the market-hours monitor (data layer monkeypatched)."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from stocklens import monitor as mon

NY = ZoneInfo("America/New_York")


def _utc(y, mo, d, h, mi):
    """ET wall-clock -> UTC datetime."""
    return datetime(y, mo, d, h, mi, tzinfo=NY).astimezone(timezone.utc)


def test_market_open_weekday_session():
    assert mon.is_market_open(_utc(2026, 12, 16, 15, 0)) is True   # Wed 15:00 ET
    assert mon.is_market_open(_utc(2026, 12, 16, 9, 29)) is False  # before open
    assert mon.is_market_open(_utc(2026, 12, 16, 16, 0)) is False  # at close


def test_weekend_and_holidays_closed():
    assert mon.is_market_open(_utc(2026, 12, 19, 12, 0)) is False  # Sat
    assert mon.is_market_open(_utc(2026, 12, 25, 12, 0)) is False  # Christmas
    assert mon.is_market_open(_utc(2026, 7, 3, 12, 0)) is False    # Jul 4 observed
    assert mon.is_market_open(_utc(2027, 6, 18, 12, 0)) is False   # Juneteenth observed
    assert mon.is_market_open(_utc(2026, 12, 18, 12, 0)) is True   # regular Friday


def test_rate_limiter_burst_then_refill():
    rl = mon.RateLimiter({"yahoo": (1.0, 3)})
    t0 = 1000.0
    assert [rl.allow("yahoo", now=t0 + i * 0.01) for i in range(3)] == [True, True, True]
    assert rl.allow("yahoo", now=t0 + 0.05) is False
    assert rl.allow("yahoo", now=t0 + 1.5) is True  # one token refilled


def test_classify_staleness_rules():
    now = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)
    fresh = now.isoformat()
    ten_min = datetime(2026, 12, 17, 17, 50, tzinfo=timezone.utc).isoformat()
    two_hr = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc).isoformat()
    assert mon.classify_staleness("finnhub", fresh, True, now) == "realtime"
    assert mon.classify_staleness("finnhub", fresh, False, now) == "delayed"
    assert mon.classify_staleness("yahoo", ten_min, True, now) == "delayed"
    assert mon.classify_staleness("yahoo", two_hr, True, now) == "stale"
    assert mon.classify_staleness("yahoo", None, True, now) == "stale"
    assert mon.classify_staleness("yahoo", "garbage", True, now) == "stale"


def test_refresh_once_uses_engine_and_labels(monkeypatch, tmp_path):
    from stocklens import data as data_mod

    calls = {"n": 0}

    def fake_get_quote(sym):
        calls["n"] += 1
        return {
            "symbol": sym, "last_price": 10.0, "previous_close": 9.5,
            "day_low": 9.4, "day_high": 10.1, "volume": 1000,
            "source": "yahoo",
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    monkeypatch.setattr(data_mod, "get_quote", fake_get_quote)
    monkeypatch.setattr(mon.config, "finnhub_available", lambda: False)

    cfg = mon.MonitorConfig(symbols=["AAA", "BBB"], refresh_minutes=5)
    state = {"last_refresh_utc": None, "cache": {}}
    sp = tmp_path / "state.json"
    mon.refresh_once(cfg, state, mon.RateLimiter(), state_path=sp)

    assert calls["n"] == 2
    assert set(state["cache"]) == {"AAA", "BBB"}
    e = state["cache"]["AAA"]
    assert e["price"] == 10.0
    assert e["change_pct"] == pytest.approx(5.26, abs=0.01)
    assert e["staleness"] in ("realtime", "delayed")
    assert sp.exists()
    assert json.loads(sp.read_text())["cache"]["AAA"]["price"] == 10.0


def test_refresh_once_survives_symbol_error(monkeypatch, tmp_path):
    from stocklens import data as data_mod

    def boom(sym):
        raise data_mod.DataError(f"no data for {sym}")

    monkeypatch.setattr(data_mod, "get_quote", boom)
    monkeypatch.setattr(mon.config, "finnhub_available", lambda: False)

    cfg = mon.MonitorConfig(symbols=["BAD"], refresh_minutes=1)
    state = {"cache": {"BAD": {"price": 1.0}}}
    mon.refresh_once(cfg, state, mon.RateLimiter(), state_path=tmp_path / "s.json")
    assert "error" in state["cache"]["BAD"]
    assert state["cache"]["BAD"]["price"] == 1.0  # prior value retained


def test_config_roundtrip(tmp_path):
    p = tmp_path / "monitor.json"
    cfg = mon.MonitorConfig(symbols=["lunr", " schd "], refresh_minutes=10,
                            market_hours_only=False)
    mon.save_config(cfg, p)
    loaded = mon.load_config(p)
    assert loaded.symbols == ["LUNR", "SCHD"]
    assert loaded.refresh_minutes == 10
    assert loaded.market_hours_only is False


def test_status_shape():
    cfg = mon.MonitorConfig(symbols=["X"])
    st = mon.status(cfg, {"last_refresh_utc": None, "cache": {}}, mon.RateLimiter())
    assert st["config"]["symbols"] == ["X"]
    assert "market_open" in st["status"]
    assert "cache" in st["status"]