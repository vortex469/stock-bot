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

v0.3 additions (frozen contract §E) — evaluated with the v0.3 TA engine on a
fresh fetch; per-condition fetch errors are recorded, never fatal:
  score_above:SYM:N / score_below:SYM:N   technical_score (0-100) vs N
  rvol_above:SYM:N                        RVOL(20) > N
  breakout_above:SYM                      confirmed breakout of a strength level
  breakdown_below:SYM                     confirmed breakdown of a strength level
  vwap_above:SYM / vwap_below:SYM         close vs session VWAP
  regime:SYM:LABEL / regime:LABEL         regime label (bullish|bearish|
                                          sideways|high_vol) vs SPY benchmark

add_alert accepts both the bare-kind form (``add_alert("TEST", "score_above",
65)``) and the full spec form (``add_alert("", "score_above:TEST:65")`` — the
spec symbol wins when both are given).
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import config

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
    trigger_count INTEGER NOT NULL DEFAULT 0,
    param TEXT NOT NULL DEFAULT ''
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

#: v0.3 condition grammar (frozen contract §E).
V3_CONDITION_KINDS = (
    "score_above",
    "score_below",
    "rvol_above",
    "breakout_above",
    "breakdown_below",
    "vwap_above",
    "vwap_below",
    "regime",
)

#: v0.3 kinds whose spec carries a parameter (``KIND:SYM:PARAM``).
V3_PARAM_KINDS = ("score_above", "score_below", "rvol_above", "regime")

#: Valid labels for ``regime:`` conditions — must match regime.detect_regime.
REGIME_LABELS = ("bullish", "bearish", "sideways", "high_vol")

#: v0.4 condition grammar (frozen v0.4 contract §4.1).
V4_CONDITION_KINDS = (
    "pcr_above",
    "pcr_below",
    "atm_iv_above",
    "atm_iv_below",
    "uoa",
)

#: v0.4 kinds whose spec carries a parameter (``KIND:SYM:PARAM``).
V4_PARAM_KINDS = ("pcr_above", "pcr_below", "atm_iv_above", "atm_iv_below")

V2_CONDITION_KINDS = (
    "price_above", "price_below", "change_pct_above", "change_pct_below",
    "rsi_above", "rsi_below", "volume_above",
)

CONDITIONS = V2_CONDITION_KINDS + V3_CONDITION_KINDS + V4_CONDITION_KINDS


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _conn(path=None):
    con = sqlite3.connect(str(path or config.data_path("ALERTS_DB")))
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db(path=None) -> None:
    with _conn(path) as con:
        con.executescript(_SCHEMA)
        # backward-compatible migration: v0.2 databases lack `param`
        cols = {r["name"] for r in con.execute("PRAGMA table_info(alerts)")}
        if "param" not in cols:
            con.execute("ALTER TABLE alerts ADD COLUMN param TEXT NOT NULL DEFAULT ''")


def add_alert(symbol: str, condition: str, threshold: float, note: str = "", path=None) -> int:
    """Create an alert.

    Accepts the bare-kind form (``add_alert("TEST", "score_above", 65)``) and
    the full spec form (``add_alert("", "score_above:TEST:65")``). When both a
    symbol argument and a spec symbol are given, the spec symbol wins.
    ``regime`` conditions carry a label param instead of a numeric threshold.
    """
    init_db(path)
    raw = str(condition).strip()
    kind = raw.lower()
    param = ""
    spec_symbol = ""
    if ":" in raw:
        parts = [p.strip() for p in raw.split(":") if p.strip() != ""]
        kind = parts[0].lower()
        if kind not in V3_CONDITION_KINDS + V4_CONDITION_KINDS:
            raise ValueError(f"Unknown condition '{condition}'. Allowed: {sorted(CONDITIONS)}")
        if kind == "regime":
            # regime:LABEL  or  regime:SYM:LABEL
            if len(parts) == 2:
                param = parts[1].lower()
            elif len(parts) == 3:
                spec_symbol, param = parts[1], parts[2].lower()
            else:
                raise ValueError("regime condition must be regime:LABEL or regime:SYM:LABEL")
            if param not in REGIME_LABELS:
                raise ValueError(
                    f"Invalid regime label '{param}'. Allowed: {list(REGIME_LABELS)}"
                )
            threshold = 0.0
        elif kind == "uoa":
            # v0.4: uoa:SYMBOL — activity detection carries no threshold.
            if len(parts) != 2:
                raise ValueError("uoa condition must be uoa:SYMBOL (no threshold)")
            spec_symbol = parts[1]
            threshold = 0.0
        else:
            # KIND:SYM:PARAM
            if len(parts) != 3:
                raise ValueError(f"{kind} condition must be KIND:SYM:PARAM")
            spec_symbol, thr_txt = parts[1], parts[2]
            try:
                threshold = float(thr_txt)
            except ValueError:
                raise ValueError(
                    f"{kind} threshold must be a number, got '{thr_txt}'"
                ) from None
            if not math.isfinite(threshold):
                raise ValueError(
                    f"{kind} threshold must be a finite number, got '{thr_txt}'"
                )
    if kind not in CONDITIONS:
        raise ValueError(f"Unknown condition '{condition}'. Allowed: {sorted(CONDITIONS)}")
    if kind == "regime" and not param:
        raise ValueError("regime condition requires a label (regime:LABEL or regime:SYM:LABEL)")
    sym = (spec_symbol or str(symbol)).strip().upper()
    if not sym:
        raise ValueError("alert needs a symbol (argument or inside the condition spec)")
    with _conn(path) as con:
        cur = con.execute(
            "INSERT INTO alerts (symbol, condition, threshold, note, created_utc, param) "
            "VALUES (?,?,?,?,?,?)",
            (sym, kind, float(threshold), note, _utcnow(), param),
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


def _evaluate_v3(alert, kind, sym, thr, param, indicator_fetch, benchmark_fetch):
    """Evaluate a v0.3 condition with the TA engine on a fresh fetch.

    Returns (fired, observed_value, detail). Any fetch/evaluation error is
    returned as a non-firing detail string — per-condition errors are recorded,
    never fatal (frozen contract §E).
    """
    from . import regime as _reg
    from . import ta as _ta
    from . import vwap as _vw
    from . import volume as _vol

    def _no(detail):
        return False, None, detail

    try:
        df = indicator_fetch(sym)
    except Exception as exc:  # noqa: BLE001
        return _no(f"fetch failed: {exc}")
    if df is None or getattr(df, "empty", True):
        return _no("no history")

    try:
        if kind in ("score_above", "score_below"):
            levels = _ta.strength_levels(df)
            score = _ta.technical_score(df, levels=levels).get("score")
            if score is None:
                return _no("score unavailable (insufficient data)")
            fired = score > thr if kind == "score_above" else score < thr
            op = ">" if kind == "score_above" else "<"
            return fired, float(score), f"score {score} vs {op} {thr}"

        if kind == "rvol_above":
            rvol = _vol.relative_volume_analysis(df).get("current")
            if rvol is None:
                return _no("RVOL unavailable (insufficient history)")
            return rvol > thr, float(rvol), f"RVOL {rvol:.2f} vs > {thr}"

        if kind in ("breakout_above", "breakdown_below"):
            want = "breakout" if kind == "breakout_above" else "breakdown"
            levels = _ta.strength_levels(df)
            events = _ta.detect_breakouts(df, levels)
            # "recent" = confirmed cross within the last 10 bars
            cutoff = df.index[max(0, len(df) - 10)].isoformat()
            recent = [
                e for e in events
                if e.get("type") == want and e.get("volume_confirmed")
                and str(e.get("ts", "")) >= cutoff
            ]
            if not recent:
                return _no(f"no confirmed {want} within the last 10 bars")
            latest = recent[-1]
            detail = (f"confirmed {want} of {latest.get('level_price')} "
                      f"at {latest.get('ts')} (close {latest.get('close')})")
            obs = latest.get("close")
            return True, (float(obs) if obs is not None else None), detail

        if kind in ("vwap_above", "vwap_below"):
            session = _vw.vwap_analysis(df).get("session") or {}
            vwap_price = session.get("vwap")
            close = float(df["close"].iloc[-1])
            if vwap_price is None or vwap_price != vwap_price:
                return _no("session VWAP unavailable")
            fired = close > vwap_price if kind == "vwap_above" else close < vwap_price
            op = ">" if kind == "vwap_above" else "<"
            return fired, float(vwap_price), f"close {close} vs VWAP {float(vwap_price):.2f} {op}"

        if kind == "regime":
            if benchmark_fetch is None:
                return _no("benchmark unavailable")
            try:
                bench_df = benchmark_fetch("SPY")
            except Exception as exc:  # noqa: BLE001
                return _no(f"benchmark fetch failed: {exc}")
            if bench_df is None or getattr(bench_df, "empty", True):
                return _no("benchmark history unavailable")
            result = _reg.detect_regime(bench_df, symbol_frame=df)
            actual = result.get("regime")
            if actual is None:
                return _no("regime unavailable")
            return actual == param, None, f"regime {actual} vs {param}"

        return _no("unknown condition")
    except Exception as exc:  # noqa: BLE001
        return _no(f"evaluation failed: {type(exc).__name__}: {exc}")


def _evaluate_v4(alert, kind, sym, thr, param, options_fetch):
    """Evaluate a v0.4 options condition with the options engine.

    options_fetch: callable(symbol) -> options_package dict (check_alerts
    defaults it to options_intel.options_package). Returns
    (fired, observed_value, detail). Fetch/evaluation errors come back as
    non-firing detail strings — per-condition isolation identical to v0.3
    (frozen v0.4 contract §4.1).
    """

    def _no(detail):
        return False, None, detail

    try:
        pkg = options_fetch(sym)
    except Exception as exc:  # noqa: BLE001
        return _no(f"options fetch failed: {type(exc).__name__}: {exc}")
    if not isinstance(pkg, dict):
        return _no("options package unavailable")
    analysis = pkg.get("analysis") or {}
    src = f" (source: {pkg['source']})" if pkg.get("source") else ""

    try:
        if kind in ("pcr_above", "pcr_below"):
            put_call = analysis.get("put_call") or {}
            pcr = put_call.get("pcr_volume")
            if pcr is None:
                # Tolerate a totals-nested shape too (never fabricate: None
                # stays None and the alert degrades with a note).
                pcr = (put_call.get("totals") or {}).get("pcr_volume")
            if pcr is None:
                return _no("put/call volume ratio unavailable (no volume data)")
            pcr = float(pcr)
            fired = pcr > thr if kind == "pcr_above" else pcr < thr
            op = ">" if kind == "pcr_above" else "<"
            return fired, pcr, f"PCR(volume) {pcr:.3f} vs {op} {thr}{src}"

        if kind in ("atm_iv_above", "atm_iv_below"):
            iv_pct = _atm_iv_percent(analysis)
            if iv_pct is None:
                return _no("ATM implied volatility unavailable")
            fired = iv_pct > thr if kind == "atm_iv_above" else iv_pct < thr
            op = ">" if kind == "atm_iv_above" else "<"
            return fired, float(iv_pct), f"ATM IV {iv_pct:.1f}% vs {op} {thr}%{src}"

        if kind == "uoa":
            uoa = analysis.get("unusual_activity") or {}
            events = uoa.get("events")
            if not isinstance(events, list):
                return _no("unusual-activity data unavailable")
            if not events:
                note = uoa.get("note")
                suffix = f" ({note})" if note else ""
                return _no(f"no unusual activity{suffix}")
            ratios = [
                float(e["vol_oi_ratio"])
                for e in events
                if isinstance(e, dict)
                and isinstance(e.get("vol_oi_ratio"), (int, float))
                and e["vol_oi_ratio"] == e["vol_oi_ratio"]
            ]
            obs = max(ratios) if ratios else None
            latest = events[-1] if isinstance(events[-1], dict) else {}
            detail = (
                f"{len(events)} unusual-activity event(s); latest "
                f"{latest.get('type', '?')} strike {latest.get('strike', '?')} "
                f"vol/OI {latest.get('vol_oi_ratio', 'n/a')}{src}"
            )
            return True, (obs if obs is not None else None), detail

        return _no("unknown condition")
    except Exception as exc:  # noqa: BLE001
        return _no(f"evaluation failed: {type(exc).__name__}: {exc}")


def _atm_iv_percent(analysis: dict) -> float | None:
    """ATM implied volatility in percent from an options package analysis.

    Preference order: ``expected_move.iv_method_spot`` (selected expiry,
    fraction -> percent), then the ``iv_skew`` ATM bucket mean, then the
    first ``expiry_analysis`` entry with a valid ``atm_iv``. Returns None
    when none is available — never a fabricated value (frozen v0.4 contract
    §4.1: ATM IV in percent).
    """
    em = analysis.get("expected_move") or {}
    iv = em.get("iv_method_spot")
    if isinstance(iv, (int, float)) and iv == iv and iv > 0:
        return float(iv) * 100.0
    skew = analysis.get("iv_skew") or {}
    iv = ((skew.get("buckets") or {}).get("atm") or {}).get("mean_iv")
    if isinstance(iv, (int, float)) and iv == iv and iv > 0:
        return float(iv) * 100.0
    put_call = analysis.get("put_call") or {}
    for entry in put_call.get("expiry_analysis") or []:
        if not isinstance(entry, dict):
            continue
        iv = entry.get("atm_iv")
        if isinstance(iv, (int, float)) and iv == iv and iv > 0:
            return float(iv) * 100.0
    return None


def _evaluate(alert: dict, quotes: dict, indicator_fetch=None, benchmark_fetch=None, options_fetch=None) -> tuple[bool, float | None, str]:
    """Return (fired, observed_value, detail). indicator_fetch(symbol)->df for rsi/volume."""
    sym, kind, thr = alert["symbol"], alert["condition"], alert["threshold"]
    if kind in V3_CONDITION_KINDS:
        return _evaluate_v3(alert, kind, sym, thr, alert.get("param") or "",
                            indicator_fetch, benchmark_fetch)
    if kind in V4_CONDITION_KINDS:
        if options_fetch is None:
            return False, None, "options data unavailable"
        return _evaluate_v4(alert, kind, sym, thr, alert.get("param") or "",
                            options_fetch)
    q = quotes.get(sym)
    if q is None or q.get("last_price") is None:
        return False, None, "no quote available"
    price = float(q["last_price"])
    src = f" (source: {q['source']})" if q.get("source") else ""
    if kind == "price_above":
        return price > thr, price, f"price {price} vs > {thr}{src}"
    if kind == "price_below":
        return price < thr, price, f"price {price} vs < {thr}{src}"
    if kind in ("change_pct_above", "change_pct_below"):
        pc = q.get("previous_close")
        if not pc:
            return False, None, "previous_close unavailable"
        chg = (price - float(pc)) / float(pc) * 100
        fired = chg > thr if kind == "change_pct_above" else chg < thr
        return fired, chg, f"change {chg:+.2f}% vs {thr:+.2f}%{src}"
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


def check_alerts(path=None, quote_fetch=None, indicator_fetch=None, options_fetch=None) -> list[dict]:
    """Evaluate all active alerts against live quotes.

    quote_fetch: callable(symbol) -> quote dict (defaults to stocklens.data.market_quote).
    indicator_fetch: callable(symbol) -> df (defaults to 6mo daily history).
    options_fetch: callable(symbol) -> options_package dict (defaults to
    options_intel.options_package without payoffs — v0.4 conditions only).
    Returns the list of alerts that fired THIS run (deduped by cooldown).
    """
    init_db(path)
    if quote_fetch is None:
        from .data import market_quote

        def quote_fetch(symbol):  # noqa: E301
            try:
                return market_quote(symbol)
            except Exception:
                return None

    if indicator_fetch is None:
        def indicator_fetch(symbol):
            from .data import fetch_history

            return fetch_history(symbol, "1d", period="6mo")["df"]

    if options_fetch is None:
        def options_fetch(symbol):
            # Lazy import: v0.4 conditions only. Any failure (including a
            # missing options_intel module) degrades to a non-firing detail
            # inside _evaluate_v4 — alerts checks never crash the run.
            from . import options_intel

            return options_intel.options_package(symbol, include_payoffs=False)

    bench_cache: dict[str, object] = {}

    def benchmark_fetch(symbol):
        """Lazy-cached benchmark history (only regime conditions need it)."""
        if symbol not in bench_cache:
            from .data import fetch_history

            try:
                bench_cache[symbol] = fetch_history(symbol, "1d", period="2y")["df"]
            except Exception:
                bench_cache[symbol] = None
        return bench_cache[symbol]

    fired = []
    now = datetime.now(timezone.utc)
    with _conn(path) as con:
        alerts = [dict(r) for r in con.execute("SELECT * FROM alerts WHERE active=1")]
        cache: dict[str, dict] = {}
        for a in alerts:
            sym = a["symbol"]
            if sym not in cache:
                cache[sym] = quote_fetch(sym)
            did_fire, val, detail = _evaluate(a, cache, indicator_fetch, benchmark_fetch, options_fetch)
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