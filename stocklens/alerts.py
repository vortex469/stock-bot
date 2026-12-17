"""Configurable price/indicator alerts stored in SQLite (data/alerts.db).

Alert conditions are evaluated deterministically against LIVE fetched data at
check time. An alert fires at most once per cooldown window until the condition
resets, so repeated checks don't spam. Nothing here places trades — alerts are
notifications only.

Conditions (spec strings):
  price_above:SYMBOL:95.5     price > threshold
  price_below:SYMBOL:8.0      price < threshold
  change_pct_above:SYMBOL:5   day change % > x
  change_pct_below:SYMBOL:-5  day change % < x
  rsi_above:SYMBOL:70         RSI(14) daily > x   (needs a fetch)
  rsi_below:SYMBOL:30         RSI(14) daily < x
  volume_above:SYMBOL:2       relative volume > x (vs 20d avg)
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .config import ALERTS_DB

_SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    condition TEXT NOT NULL,
    threshold REAL NOT NULL,
    note TEXT DEFAULT '',
    created_utc TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    last_triggered_utc TEXT,
    last_value REAL,
    trigger_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER NOT NULL REFERENCES alerts(id),
    triggered_utc TEXT NOT NULL,
    observed_value REAL,
    detail TEXT
);
"""

COOLDOWN = timedelta(hours=12)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _conn(path=None):
    con = sqlite3.connect(str(path or ALERTS_DB))
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db(path=None) -> None:
    with _conn(path) as con:
        con.executescript(_SCHEMA)


def add_alert(symbol: str, condition: str, threshold: float, note: str = "", path=None) -> int:
    """Create an alert. `condition` is a bare kind (price_above, rsi_below...)."""
    init_db(path)
    kind = condition.strip().lower()
    allowed = {"price_above", "price_below", "change_pct_above", "change_pct_below",
               "rsi_above", "rsi_below", "volume_above"}
    if kind not in allowed:
        raise ValueError(f"Unknown condition '{condition}'. Allowed: {sorted(allowed)}")
    with _conn(path) as con:
        cur = con.execute(
            "INSERT INTO alerts (symbol, condition, threshold, note, created_utc) VALUES (?,?,?,?,?)",
            (symbol.upper(), kind, float(threshold), note, _utcnow()),
        )
        return int(cur.lastrowid)


def list_alerts(active_only: bool = True, path=None) -> list[dict]:
    init_db(path)
    q = "SELECT * FROM alerts" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
    with _conn(path) as con:
        return [dict(r) for r in con.execute(q)]


def delete_alert(alert_id: int, path=None) -> bool:
    init_db(path)
    with _conn(path) as con:
        cur = con.execute("DELETE FROM alerts WHERE id=?", (alert_id,))
        return cur.rowcount > 0


def _evaluate(alert: dict, quotes: dict, indicator_fetch=None) -> tuple[bool, float | None, str]:
    """Return (fired, observed_value, detail). indicator_fetch(symbol)->df for rsi/volume."""
    sym, kind, thr = alert["symbol"], alert["condition"], alert["threshold"]
    q = quotes.get(sym)
    if q is None or q.get("last_price") is None:
        return False, None, "no quote available"
    price = float(q["last_price"])
    if kind == "price_above":
        return price > thr, price, f"price {price} vs > {thr}"
    if kind == "price_below":
        return price < thr, price, f"price {price} vs < {thr}"
    if kind in ("change_pct_above", "change_pct_below"):
        pc = q.get("previous_close")
        if not pc:
            return False, None, "previous_close unavailable"
        chg = (price - float(pc)) / float(pc) * 100
        fired = chg > thr if kind == "change_pct_above" else chg < thr
        return fired, chg, f"change {chg:+.2f}% vs {thr:+.2f}%"
    if indicator_fetch is None:
        return False, None, "indicator data unavailable"
    try:
        df = indicator_fetch(sym)
    except Exception as exc:  # noqa: BLE001
        return False, None, f"indicator fetch failed: {exc}"
    if df is None or df.empty:
        return False, None, "no history"
    from .indicators import relative_volume, rsi

    if kind in ("rsi_above", "rsi_below"):
        val = float(rsi(df["close"], 14).iloc[-1])
        if val != val:
            return False, None, "RSI unavailable (insufficient history)"
        fired = val > thr if kind == "rsi_above" else val < thr
        return fired, val, f"RSI {val:.1f} vs {thr}"
    if kind == "volume_above":
        val = float(relative_volume(df["volume"], 20).iloc[-1])
        if val != val:
            return False, None, "relative volume unavailable"
        return val > thr, val, f"rel volume {val:.2f} vs > {thr}"
    return False, None, "unknown condition"


def check_alerts(path=None, quote_fetch=None) -> list[dict]:
    """Evaluate all active alerts against live quotes.

    quote_fetch: callable(symbol) -> quote dict (defaults to stocklens.data.get_quote).
    Returns the list of alerts that fired THIS run (deduped by cooldown).
    """
    init_db(path)
    if quote_fetch is None:
        from .data import get_quote

        def quote_fetch(symbol):  # noqa: E301
            try:
                return get_quote(symbol)
            except Exception:
                return None

    def indicator_fetch(symbol):
        from .data import fetch_history

        return fetch_history(symbol, "1d", period="6mo")["df"]

    fired = []
    now = datetime.now(timezone.utc)
    with _conn(path) as con:
        alerts = [dict(r) for r in con.execute("SELECT * FROM alerts WHERE active=1")]
        cache: dict[str, dict] = {}
        for a in alerts:
            sym = a["symbol"]
            if sym not in cache:
                cache[sym] = quote_fetch(sym)
            did_fire, val, detail = _evaluate(a, cache, indicator_fetch)
            if not did_fire:
                continue
            last = a.get("last_triggered_utc")
            if last:
                try:
                    last_dt = datetime.fromisoformat(last)
                    if now - last_dt < COOLDOWN:
                        continue
                except ValueError:
                    pass
            con.execute(
                "INSERT INTO alert_events (alert_id, triggered_utc, observed_value, detail) VALUES (?,?,?,?)",
                (a["id"], _utcnow(), val, detail),
            )
            con.execute(
                "UPDATE alerts SET last_triggered_utc=?, last_value=?, trigger_count=trigger_count+1 WHERE id=?",
                (_utcnow(), val, a["id"]),
            )
            fired.append({**a, "observed_value": val, "detail": detail, "triggered_utc": _utcnow()})
    return fired


def alert_history(alert_id: int | None = None, path=None, limit: int = 50) -> list[dict]:
    init_db(path)
    q = "SELECT * FROM alert_events"
    args: tuple = ()
    if alert_id is not None:
        q += " WHERE alert_id=?"
        args = (alert_id,)
    q += " ORDER BY id DESC LIMIT ?"
    with _conn(path) as con:
        return [dict(r) for r in con.execute(q, args + (limit,))]