"""StockLens v0.8 — builds the Portfolio Intelligence ``Snapshot`` (contract §1, §2).

The only module of the feature that does I/O: the ledger (read-only), quotes,
company packages and price histories. Every fetch goes through an injectable
``fetch`` object (``quote(sym)``, ``package(sym)``, ``history(sym, start,
end)``); :class:`DefaultFetch` is the live one.

Budget (contract §1.1), per holding: one quote (``data.get_quote``, as
``/api/portfolio``), one ``company.company_package`` (the company page's
exact call; cached in-process for 15 minutes for the intelligence route
only), one daily-history call per symbol (SPY included) returning both
split-adjusted closes and dividend-adjusted closes (≤ 2 allowed).

Reading the wall clock is allowed here and only here: the default ``as_of``
and ``generated_at_utc`` are labels attached at this boundary (P4).
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config
from . import portfolio_intel as PI

PACKAGE_TTL_SECONDS = 15 * 60
MAX_WORKERS = 4
BENCHMARK = "SPY"

_cache_lock = threading.Lock()
_package_cache: dict = {}            # symbol -> (monotonic time, package)


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# threshold config file (§3.2) — written only by the owner (API / CLI)
# --------------------------------------------------------------------------- #
def config_path() -> Path:
    return config.data_path("PORTFOLIO_INTEL_CONFIG")


def load_thresholds() -> tuple[dict | None, list]:
    """(raw config or None, notes). A missing file means defaults (no note);
    an unreadable file means defaults + note (validation happens in
    portfolio_intel.thresholds_from)."""
    p = config_path()
    if not p.exists():
        return None, []
    try:
        return json.loads(p.read_text()), []
    except (OSError, json.JSONDecodeError) as exc:
        return {"__invalid__": True}, [f"{type(exc).__name__}"]


def save_thresholds(changes: dict) -> dict:
    """Validate and persist threshold changes (merged over the current file).
    Raises ValueError on invalid input; returns the complete saved set."""
    current, _ = load_thresholds()
    base = current if isinstance(current, dict) and "__invalid__" not in current else {}
    try:
        base = PI.validate_thresholds(base)
    except ValueError:
        base = dict(PI.DEFAULT_THRESHOLDS)
    merged = PI.validate_thresholds({**base, **(changes or {})})
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(merged, fh, indent=2, sort_keys=True)
    os.replace(tmp, p)
    return merged


# --------------------------------------------------------------------------- #
# live data source
# --------------------------------------------------------------------------- #
class DefaultFetch:
    """Live fetches. Quotes and histories are not cached; packages are cached
    in-process for 15 minutes (the intelligence route only)."""

    def __init__(self):
        self._quotes: dict = {}
        self.fallbacks: dict = {}               # symbol -> why Schwab did not serve it

    def prefetch_quotes(self, syms):
        """All quotes of one snapshot at once (Schwab serves them in one request)."""
        from . import data

        self._quotes = data.market_quotes(syms)

    def quote(self, sym):
        from . import data

        q = self._quotes.pop(sym, None) or data.market_quote(sym)
        if isinstance(q, Exception):
            raise q
        if (q or {}).get("fallback"):
            self.fallbacks[sym] = q["fallback"]["reason"]
        if not q or q.get("error") or q.get("last_price") is None:
            return None
        return {"symbol": sym, "last_price": float(q["last_price"]),
                "source": q.get("source") or "yahoo", "fetched_at_utc": q.get("fetched_at_utc"),
                "quote_time_utc": q.get("quote_time_utc"), "delay": q.get("delay")}

    def package(self, sym):
        now = time.monotonic()
        with _cache_lock:
            hit = _package_cache.get(sym)
            if hit and now - hit[0] < PACKAGE_TTL_SECONDS:
                return hit[1]
        from . import company

        pkg = company.company_package(sym)
        with _cache_lock:
            _package_cache[sym] = (time.monotonic(), pkg)
        return pkg

    def history(self, sym, start, end):
        from . import provider

        end_excl = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
        df = provider.ticker(sym).history(start=start, end=end_excl, interval="1d",
                                          auto_adjust=False, actions=True)
        if df is None or getattr(df, "empty", True):
            return None
        out = {"close": {}, "adj_close": {}, "distributions": {}, "source": "yahoo:history"}
        for idx, row in df.iterrows():
            d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
            c = row.get("Close")
            a = row.get("Adj Close")
            dv = row.get("Dividends")
            if _finite(c):
                out["close"][d] = float(c)
            if _finite(a):
                out["adj_close"][d] = float(a)
            if _finite(dv) and float(dv) > 0:
                out["distributions"][d] = float(dv)
        return out


def _finite(x) -> bool:
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def clear_package_cache() -> None:
    with _cache_lock:
        _package_cache.clear()


def package_cache_age_seconds() -> dict:
    now = time.monotonic()
    with _cache_lock:
        return {s: int(now - t) for s, (t, _p) in _package_cache.items()}


# --------------------------------------------------------------------------- #
# snapshot
# --------------------------------------------------------------------------- #
_NEEDS = {
    "allocation": {"quotes", "packages"},
    "concentration": {"quotes", "packages"},
    "income": {"quotes", "packages"},
    "performance": {"quotes", "histories"},
    "risk": {"quotes", "histories"},
    "quality": {"quotes", "packages"},
}


def build_snapshot(db=None, as_of=None, fetch=None, sections=None, lookback="3y",
                   start=None) -> dict:
    """The §2 Snapshot for ``as_of`` (default: today, UTC). Only the inputs
    the requested ``sections`` need are fetched."""
    from .portfolio import PortfolioDB

    db = db or PortfolioDB()
    fetch = fetch or DefaultFetch()
    live_default = as_of is None
    as_of = as_of or today_utc()
    as_of = date.fromisoformat(str(as_of)).isoformat()
    lb_start = PI.lookback_start(as_of, lookback)
    wanted = set(PI.SECTIONS) if sections is None else set(sections)
    needs = set().union(*(_NEEDS[s] for s in wanted if s in _NEEDS)) if wanted else set()
    errors: list = []

    txs = [t for t in db.trades() if t["date"] <= as_of]
    dists = [d for d in db.distributions() if (d.get("ex_date") or "9999-12-31") <= as_of]
    held = db.holdings_on(as_of)
    syms = sorted(held)

    packages: dict = {s: None for s in syms}
    if "packages" in needs and syms:
        def one(sym):
            try:
                return sym, fetch.package(sym), None
            except Exception as exc:  # noqa: BLE001 — degrade per holding
                return sym, None, f"package {sym}: {type(exc).__name__}: {exc}"

        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(syms))) as ex:
            for sym, pkg, err in ex.map(one, syms):
                packages[sym] = pkg if isinstance(pkg, dict) else None
                if err:
                    errors.append(err)

    histories: dict = {}
    if "histories" in needs and txs:
        first = min(t["date"] for t in txs)
        perf_start = max(first, start) if start else first
        h_start = min(perf_start, lb_start)
        hist_syms = sorted(set(syms) | {t["symbol"] for t in txs
                                        if t["tx_type"] in ("BUY", "SELL", "SPLIT")}
                           | {BENCHMARK})
        for sym in hist_syms:
            try:
                histories[sym] = fetch.history(sym, h_start, as_of)
            except Exception as exc:  # noqa: BLE001
                histories[sym] = None
                errors.append(f"history {sym}: {type(exc).__name__}: {exc}")

    if "quotes" in needs and hasattr(fetch, "prefetch_quotes"):
        fetch.prefetch_quotes(syms)
    holdings = []
    for sym in syms:
        r = held[sym]
        price, src, ptime = None, None, None
        if "quotes" in needs:
            price, src, ptime, err = _price(fetch, sym, as_of, live_default, histories)
            if err:
                errors.append(err)
        not_schwab = getattr(fetch, "fallbacks", {}).get(sym)
        pkg = packages.get(sym)
        qt = (pkg or {}).get("quote_type")
        holdings.append({
            "symbol": sym, "shares": r["shares"], "cost_basis": r["total_cost"],
            "avg_cost": r["avg_cost"], "first_date": r["first_date"], "price": price,
            "price_source": src, "price_time_utc": ptime,
            "market_value": r["shares"] * price if price is not None else None,
            "quote_type": qt if qt in ("equity", "etf") else "unknown", "package": pkg,
            **({"price_fallback": not_schwab} if not_schwab else {})})

    raw_cfg, _ = load_thresholds()
    return {"as_of": as_of, "holdings": holdings,
            "ledger": {"transactions": txs, "distributions": dists},
            "opening_balance": db.opening_balance_info(as_of=as_of),
            "histories": histories, "benchmark": BENCHMARK,
            "config": raw_cfg, "errors": errors}


def _price(fetch, sym, as_of, live_default, histories):
    """(price, source, time, error). A quote is used when it describes a
    moment on or before as_of (the live default); for a past as_of the last
    split-adjusted close on or before it is used (P5)."""
    q = None
    err = None
    try:
        q = fetch.quote(sym)
    except Exception as exc:  # noqa: BLE001
        err = f"quote {sym}: {type(exc).__name__}: {exc}"
    t = (q or {}).get("fetched_at_utc")
    if q and q.get("last_price") is not None and (live_default or (t and t[:10] <= as_of)):
        return float(q["last_price"]), f"{q.get('source') or 'yahoo'}:quote", t, err
    h = histories.get(sym) if histories else None
    if h is None and not live_default:
        try:
            h = fetch.history(sym, PI._days_before(as_of, 14), as_of)
        except Exception as exc:  # noqa: BLE001
            err = err or f"history {sym}: {type(exc).__name__}: {exc}"
    closes = {d: v for d, v in ((h or {}).get("close") or {}).items() if d <= as_of}
    if closes and not live_default:
        d = max(closes)
        return closes[d], "yahoo:history", f"{d} (close)", err
    return None, None, None, err
