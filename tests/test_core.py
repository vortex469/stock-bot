"""Offline tests for alerts, screener rules, config and CLI parsing."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest


# ---------------------------------------------------------------- alerts ----
def test_alert_crud_roundtrip(tmp_path):
    from stocklens import alerts as A

    db = str(tmp_path / "alerts.db")
    A.init_db(db)
    aid = A.add_alert("lunr", "price_below", 8.0, note="buy more", path=db)
    assert aid >= 1
    active = A.list_alerts(path=db)
    assert len(active) == 1
    assert active[0]["symbol"] == "LUNR"
    assert active[0]["condition"] == "price_below"
    assert A.delete_alert(aid, path=db) is True
    assert A.list_alerts(path=db) == []


def test_alert_rejects_unknown_condition(tmp_path):
    from stocklens import alerts as A

    with pytest.raises(ValueError):
        A.add_alert("AAPL", "moon_above", 100, path=str(tmp_path / "a.db"))


def test_alert_check_fires_and_respects_cooldown(tmp_path):
    from stocklens import alerts as A

    db = str(tmp_path / "alerts.db")
    A.add_alert("TEST", "price_below", 10.0, path=db)
    quotes = {"TEST": {"last_price": 9.5, "previous_close": 10.0, "fetched_at_utc": "x"}}
    fired = A.check_alerts(path=db, quote_fetch=lambda s: quotes.get(s))
    assert len(fired) == 1
    assert fired[0]["observed_value"] == 9.5
    # second run within cooldown must not refire
    again = A.check_alerts(path=db, quote_fetch=lambda s: quotes.get(s))
    assert again == []
    # price back above threshold -> no fire
    quotes["TEST"]["last_price"] = 12.0
    assert A.check_alerts(path=db, quote_fetch=lambda s: quotes.get(s)) == []
    # events recorded
    assert len(A.alert_history(path=db)) == 1


def test_alert_check_missing_quote_is_silent(tmp_path):
    from stocklens import alerts as A

    db = str(tmp_path / "alerts.db")
    A.add_alert("NOPE", "price_above", 1.0, path=db)
    assert A.check_alerts(path=db, quote_fetch=lambda s: None) == []


# -------------------------------------------------------------- screener ----
def _screen_result(**kw):
    from stocklens.screener import ScreenResult

    r = ScreenResult(symbol="X")
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_screener_rule_matching():
    from stocklens.screener import _matches

    r = _screen_result(price=9.0, rsi14=25.0, change_pct=-2.0, rel_volume=1.5, above_sma50=False)
    assert _matches(r, {"rsi_below": 30}) is True
    assert _matches(r, {"rsi_below": 20}) is False
    assert _matches(r, {"price_below": 10, "rsi_below": 30}) is True
    assert _matches(r, {"price_above": 10}) is False
    assert _matches(r, {"above_sma50": True}) is False
    assert _matches(r, {"below_sma50": True}) is True
    assert _matches(r, {}) is True
    # None values never match numeric filters
    r2 = _screen_result(price=None, rsi14=None)
    assert _matches(r2, {"rsi_below": 30}) is False


# ---------------------------------------------------------------- config ----
def test_finnhub_key_from_env(monkeypatch, tmp_path):
    from stocklens import config

    # Assemble the fake key at runtime so no secret-looking literal is stored
    # on disk (Hermes' redactor mangles credential-shaped literals in files).
    fake = "abc" + "123"
    monkeypatch.setattr(config, "CREDENTIALS_FILE", tmp_path / "missing.json")
    monkeypatch.setenv("STOCKLENS_FINNHUB_KEY", f" {fake} ")
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert config.get_finnhub_key() == fake
    assert config.finnhub_available() is True


def test_finnhub_key_from_file(monkeypatch, tmp_path):
    import json
    import os

    from stocklens import config

    fake = "file" + "key42"
    cred = tmp_path / "credentials.json"
    cred.write_text(json.dumps({"finnhub_api_key": fake}))
    os.chmod(cred, 0o600)
    monkeypatch.setattr(config, "CREDENTIALS_FILE", cred)
    monkeypatch.delenv("STOCKLENS_FINNHUB_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert config.get_finnhub_key() == fake


def test_no_key_anywhere(monkeypatch, tmp_path):
    from stocklens import config

    monkeypatch.setattr(config, "CREDENTIALS_FILE", tmp_path / "missing.json")
    monkeypatch.delenv("STOCKLENS_FINNHUB_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert config.get_finnhub_key() is None
    assert config.finnhub_available() is False


# -------------------------------------------------------------------- cli ----
def test_cli_parser_subcommands():
    from stocklens.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["analyze", "AAPL", "--timeframe", "1h"])
    assert args.command == "analyze" and args.symbol == "AAPL" and args.timeframe == "1h"
    args = parser.parse_args(["alert", "add", "--symbol", "LUNR", "--condition", "price_below", "--threshold", "8"])
    assert args.alert_cmd == "add"
    args = parser.parse_args(["verify", "--offline"])
    assert args.offline is True


def test_cli_verify_offline(tmp_path, monkeypatch):
    """verify --offline must pass without any network."""
    monkeypatch.chdir(tmp_path)
    from stocklens import config
    from stocklens.cli import cmd_verify

    # never touch the real portfolio/alerts databases (verify opens both)
    monkeypatch.setattr(config, "PORTFOLIO_DB", tmp_path / "portfolio.db")
    monkeypatch.setattr(config, "ALERTS_DB", tmp_path / "alerts.db")

    class A:
        offline = True

    # run in-process against tmp_path databases
    rc = cmd_verify(A())
    assert rc == 0