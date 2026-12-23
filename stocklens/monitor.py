"""Market-hours monitoring with provider rate-limit enforcement.

Design rules (v0.2 requirement 6):
- All market data flows through stocklens.data (Schwab when connected, Yahoo)
  and data.finnhub_quote
  — no duplicate fetching logic anywhere in this module.
- Token-bucket rate limiter per provider, shared process-wide, so the monitor
  can never exceed provider limits even if the dashboard and CLI run together.
- Market calendar: NYSE regular session 09:30-16:00 America/New_York,
  Mon-Fri, minus a STATIC holiday list (2026-2028). The list is documented
  and must be verified annually against the published NYSE calendar.
- Staleness classification (also used by the dashboard):
    realtime : finnhub quote, fetched within config.REALTIME_MAX_AGE, market open
    delayed  : yahoo quote fetched within config.DELAYED_MAX_AGE (15 min)
    stale    : anything older than the above (or older than STALE_MAX_AGE)
- Config + cache persist to data/monitor.json (atomic write).
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config

NY = ZoneInfo("America/New_York")

# Static NYSE full-day closures, 2026-2028 (verify annually!).
NYSE_HOLIDAYS = {
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    "2027-12-31",  # New Year's Day 2028 (Sat) observed Fri 2027-12-31
    # 2028
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19",
    "2028-07-04", "2028-09-04", "2028-11-23", "2028-12-25",
}

# Static NYSE 13:00 closes, 2026-2028 (verify annually!). Used for Schwab data
# only: is_market_open() keeps its v0.2 meaning.
NYSE_EARLY_CLOSES = {"2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"}
EARLY_CLOSE_MIN = 13 * 60

MARKET_OPEN_MIN = 9 * 60 + 30    # 09:30 ET, minutes from midnight
MARKET_CLOSE_MIN = 16 * 60       # 16:00 ET


def is_market_open(now_utc: datetime | None = None) -> bool:
    """True when the NYSE regular session is open at `now_utc` (default: now)."""
    now_utc = now_utc or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    local = now_utc.astimezone(NY)
    if local.weekday() >= 5:  # Sat/Sun
        return False
    if local.date().isoformat() in NYSE_HOLIDAYS:
        return False
    mins = local.hour * 60 + local.minute
    return MARKET_OPEN_MIN <= mins < MARKET_CLOSE_MIN


def in_regular_session(local: datetime) -> bool:
    """True when a New York time lies in 09:30-16:00 (13:00 on early closes)."""
    close = EARLY_CLOSE_MIN if local.date().isoformat() in NYSE_EARLY_CLOSES else MARKET_CLOSE_MIN
    return MARKET_OPEN_MIN <= local.hour * 60 + local.minute < close


def session_open(now_utc: datetime | None = None) -> bool:
    """is_market_open() that also knows early closes."""
    now_utc = now_utc or datetime.now(timezone.utc)
    return is_market_open(now_utc) and in_regular_session(now_utc.astimezone(NY))


class RateLimiter:
    """Per-provider token bucket. Non-blocking: allow() returns bool."""

    def __init__(self, specs: dict | None = None):
        # provider -> (refill_per_second, burst)
        self._specs = specs or {
            "yahoo": (1.0, 3),      # >= 1s between calls, small burst
            "finnhub": (60 / 60, 10),  # free tier: 60 req/min
        }
        self._buckets: dict[str, list] = {}  # provider -> [tokens, last_refill_ts]
        self._lock = threading.Lock()

    def allow(self, provider: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        refill, burst = self._specs.get(provider, (1.0, 1))
        with self._lock:
            b = self._buckets.setdefault(provider, [float(burst), now])
            elapsed = max(0.0, now - b[1])
            b[1] = now
            b[0] = min(float(burst), b[0] + elapsed * refill)
            if b[0] >= 1.0:
                b[0] -= 1.0
                return True
            return False

    def state(self) -> dict:
        with self._lock:
            return {p: round(b[0], 2) for p, b in self._buckets.items()}


@dataclass
class MonitorConfig:
    symbols: list = field(default_factory=lambda: list(config.WATCHLIST_DEFAULT))
    refresh_minutes: int = 5
    market_hours_only: bool = True

    def to_dict(self) -> dict:
        return {
            "symbols": list(self.symbols),
            "refresh_minutes": int(self.refresh_minutes),
            "market_hours_only": bool(self.market_hours_only),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MonitorConfig":
        syms = [str(s).strip().upper() for s in (d.get("symbols") or []) if str(s).strip()]
        return cls(
            symbols=syms or list(config.WATCHLIST_DEFAULT),
            refresh_minutes=max(1, int(d.get("refresh_minutes", 5))),
            market_hours_only=bool(d.get("market_hours_only", True)),
        )


def load_config(path: Path | None = None) -> MonitorConfig:
    path = Path(path) if path else config.data_path("MONITOR_CONFIG_FILE")
    if path.exists():
        try:
            return MonitorConfig.from_dict(json.loads(path.read_text()))
        except (json.JSONDecodeError, OSError, ValueError):
            pass
    return MonitorConfig()


def save_config(cfg: MonitorConfig, path: Path | None = None) -> None:
    path = Path(path) if path else config.data_path("MONITOR_CONFIG_FILE")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg.to_dict(), indent=2))
    os.replace(tmp, path)


def load_state(path: Path | None = None) -> dict:
    path = Path(path) if path else config.data_path("MONITOR_CONFIG_FILE").with_name("monitor_state.json")
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"last_refresh_utc": None, "cache": {}}


def save_state(state: dict, path: Path | None = None) -> None:
    path = Path(path) if path else config.data_path("MONITOR_CONFIG_FILE").with_name("monitor_state.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str))
    os.replace(tmp, path)


def classify_staleness(source: str, fetched_utc: str | None,
                       market_open: bool, now_utc: datetime | None = None) -> str:
    """Documented staleness rule — see module docstring."""
    if not fetched_utc:
        return "stale"
    now_utc = now_utc or datetime.now(timezone.utc)
    try:
        ts = datetime.fromisoformat(fetched_utc.replace("Z", "+00:00"))
    except ValueError:
        return "stale"
    age = (now_utc - ts).total_seconds()
    if source == "finnhub" and market_open and age <= config.REALTIME_MAX_AGE:
        return "realtime"
    if age <= config.DELAYED_MAX_AGE:
        return "delayed"
    if age <= config.STALE_MAX_AGE:
        return "delayed" if market_open else "stale"
    return "stale"


def quote_staleness(q: dict, market_open: bool, now_utc: datetime | None = None) -> str:
    """Label of a ``data`` quote. Schwab quotes are judged by the price's own
    time while the market is open (docs/v087-contract.md §5.1); the rule for
    Yahoo and Finnhub is classify_staleness, unchanged."""
    if q.get("source") != "schwab":
        return classify_staleness(q.get("source") or "", q.get("fetched_at_utc"), market_open, now_utc)
    now_utc = now_utc or datetime.now(timezone.utc)
    is_open = market_open and in_regular_session(now_utc.astimezone(NY))
    at = q.get("quote_time_utc") if is_open else q.get("fetched_at_utc")
    if is_open and q.get("delay") == "realtime" and at:
        if (now_utc - datetime.fromisoformat(at)).total_seconds() <= 120:
            return "realtime"
    return classify_staleness("schwab", at, is_open, now_utc)


def _entry(sym: str, q: dict, market_open: bool) -> dict:
    """Cache entry of a Yahoo or Schwab quote."""
    entry = {"symbol": sym, "price": q.get("last_price"), "previous_close": q.get("previous_close"),
             "day_low": q.get("day_low"), "day_high": q.get("day_high"), "volume": q.get("volume"),
             "source": q.get("source") or "yahoo", "ts_utc": q.get("fetched_at_utc"),
             "quote_time_utc": q.get("quote_time_utc"), "delay": q.get("delay") or "delayed",
             "volume_source": q.get("source") or "yahoo"}
    if q.get("fallback"):
        entry["fallback"] = q["fallback"]
    if entry["price"] is not None:
        entry["change"] = entry["price"] - entry["previous_close"] if entry["previous_close"] else None
        entry["change_pct"] = _pct(entry["change"], entry["previous_close"])
    entry["staleness"] = quote_staleness(q, market_open)
    return entry


def _pct(change, base):
    try:
        if change is None or base in (None, 0):
            return None
        return round(float(change) / float(base) * 100, 2)
    except (TypeError, ValueError):
        return None


def refresh_once(cfg: MonitorConfig, state: dict, limiter: RateLimiter | None = None,
                 cfg_path: Path | None = None, state_path: Path | None = None) -> dict:
    """Fetch one round of quotes for all configured symbols. Mutates+returns state."""
    from . import data as _data
    from . import schwab_data

    limiter = limiter or RateLimiter()
    market_open = is_market_open()
    now_iso = datetime.now(timezone.utc).isoformat()
    cache = state.setdefault("cache", {})

    # Schwab first, in one request; only the symbols it does not serve use the
    # Yahoo and Finnhub budgets.
    schwab_quotes, reasons = schwab_data.quotes(cfg.symbols)

    for sym in cfg.symbols:
        if sym.upper() in schwab_quotes:
            cache[sym] = _entry(sym, schwab_quotes[sym.upper()], market_open)
            continue
        if not limiter.allow("yahoo"):
            prev = cache.get(sym, {})
            prev["deferred"] = True
            continue
        prev = cache.get(sym, {})
        entry: dict = {"symbol": sym}
        try:
            entry = _entry(sym, {**_data.get_quote(sym), "source": "yahoo"}, market_open)
        except Exception as exc:  # noqa: BLE001 — one bad symbol must not kill the round
            entry = {"symbol": sym, "error": f"{type(exc).__name__}: {exc}",
                     "source": prev.get("source"), "ts_utc": prev.get("ts_utc"),
                     **{k: prev[k] for k in ("price", "change_pct", "quote_time_utc", "delay") if k in prev}}
        if sym.upper() in reasons:
            entry["fallback"] = schwab_data.fallback_note(reasons[sym.upper()])

        # Finnhub overlay when keyed (real-time-ish); rate-limited, best-effort.
        if config.finnhub_available() and limiter.allow("finnhub"):
            try:
                fq = _data.finnhub_quote(sym)
                if fq and fq.get("price"):
                    entry.update({
                        "price": fq["price"],
                        "change": fq.get("change"),
                        "change_pct": fq.get("change_pct"),
                        "day_low": fq.get("low", entry.get("day_low")),
                        "day_high": fq.get("high", entry.get("day_high")),
                        "source": "finnhub",
                        "ts_utc": fq.get("fetched_at_utc"),
                        "previous_close": fq.get("previous_close"),
                        "quote_time_utc": fq.get("quote_time_utc"),
                        "delay": fq.get("delay") or "realtime",
                    })
            except Exception:  # noqa: BLE001
                pass

        entry["staleness"] = classify_staleness(entry.get("source", ""),
                                                entry.get("ts_utc"), market_open)
        cache[sym] = entry

    state["last_refresh_utc"] = now_iso
    state["market_open"] = market_open
    save_state(state, state_path)
    return state


def status(cfg: MonitorConfig | None = None, state: dict | None = None,
           limiter: RateLimiter | None = None) -> dict:
    cfg = cfg or load_config()
    state = state if state is not None else load_state()
    market_open = is_market_open()
    return {
        "config": cfg.to_dict(),
        "status": {
            "market_open": market_open,
            "market_session": "NYSE regular 09:30-16:00 America/New_York",
            "last_refresh_utc": state.get("last_refresh_utc"),
            "cache": state.get("cache", {}),
            "rate_limiter": (limiter or RateLimiter()).state(),
            "finnhub_keyed": config.finnhub_available(),
        },
    }


def run_forever(cfg_path: Path | None = None, state_path: Path | None = None,
                sleep_s: int = 20) -> None:
    """Blocking loop: refresh when due, honoring market_hours_only. Ctrl-C to stop."""
    limiter = RateLimiter()
    print(f"[monitor] starting; watchlist={load_config(cfg_path).symbols}; "
          f"Ctrl-C to stop", flush=True)
    try:
        while True:
            cfg = load_config(cfg_path)  # re-read each cycle: dashboard edits apply live
            state = load_state(state_path)
            market_open = is_market_open()
            due = True
            last = state.get("last_refresh_utc")
            if last:
                try:
                    age = (datetime.now(timezone.utc)
                           - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
                    due = age >= cfg.refresh_minutes * 60
                except ValueError:
                    due = True
            if (not market_open and cfg.market_hours_only) or not due:
                time.sleep(sleep_s)
                continue
            try:
                refresh_once(cfg, state, limiter, cfg_path, state_path)
                print(f"[monitor] refreshed {len(cfg.symbols)} symbols", flush=True)
            except Exception as exc:  # noqa: BLE001 — keep the loop alive
                print(f"[monitor] refresh error: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(sleep_s)
    except KeyboardInterrupt:
        print("[monitor] stopped", flush=True)