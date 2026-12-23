"""Schwab market data in StockLens' own shapes (contract docs/v087-contract.md
§4.2, §5): quotes, intraday bars and option chains, with a small cache.

Every function raises :class:`stocklens.schwab.SchwabError` when Schwab cannot
serve the whole request; the callers in data.py and options.py then use the
other sources. Nothing here falls back or mixes sources by itself.

The field names come from community documentation and are unverified until the
owner runs ``stocklens schwab check`` (contract §7.3).
"""
from __future__ import annotations

import copy
import math
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone

from . import schwab
from .schwab import SchwabError

SYMBOL_RE = re.compile(r"([A-Z]{1,5})(?:[.\-]([AB]))?\Z")
BATCH = 25
MAX_ENTRIES = 256
# kind -> (seconds while the market is open, while it is closed)
TTL = {"quote": (15, 300), "bars": (60, 900), "expirations": (3600, 3600), "chain": (60, 900)}
FREQUENCY = {"1m": 1, "5m": 5, "15m": 15, "30m": 30}
# period -> (sessions kept, or None for a calendar month; days requested)
SESSIONS = {"1d": (1, 7), "5d": (5, 14), "1mo": (None, 31)}
PERIODS = {"1m": ("1d", "5d"), "5m": ("1d", "5d", "1mo"), "15m": ("1d", "5d", "1mo"), "30m": ("1d", "5d", "1mo")}

_cache: OrderedDict = OrderedDict()
_flights: dict = {}
_cache_lock = threading.Lock()
_quote_lock = threading.Lock()
_outage: dict = {"at": float("-inf"), "code": None}         # last failed quote request of this process
_SLOW = {"timeout", "connection", "server_error", "paused", "rate_limited", "unauthorized", "busy", "state_error"}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def schwab_symbol(symbol: str) -> str | None:
    """Schwab's spelling, or None when the symbol is not sent to Schwab (§1)."""
    m = SYMBOL_RE.match(str(symbol).upper())
    return None if not m else m[1] + (f"/{m[2]}" if m[2] else "")


def fallback_note(code: str) -> dict:
    return {"from": "schwab", "reason": code}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _number(value) -> float | None:
    """A finite number; Schwab's "no value" marks (-999, NaN) become None."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        f = float(value)
    except ValueError:
        return None
    return f if math.isfinite(f) and f != -999.0 else None


def _positive(value) -> float | None:
    f = _number(value)
    return f if f is not None and f > 0 else None


def _count(value) -> int | None:
    f = _number(value)
    return int(f) if f is not None and f >= 0 else None


def _time(ms) -> datetime | None:
    """Milliseconds since 1970 -> aware UTC time; None when absent or absurd."""
    f = _positive(ms)
    try:
        t = datetime.fromtimestamp(f / 1000, timezone.utc) if f else None
    except (OverflowError, OSError, ValueError):
        return None
    return t if t and t < datetime.now(timezone.utc) + timedelta(minutes=5) else None


def _section(obj, key) -> dict:
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, dict) else {}


def _delay(realtime) -> str:
    return "realtime" if realtime is True else "delayed" if realtime is False else "unknown"


def _market_open() -> bool:
    from . import monitor

    return monitor.session_open()


def clear_cache() -> None:
    _outage.update(at=float("-inf"), code=None)
    with _cache_lock:
        _cache.clear()


def _lookup(key):
    """A private copy of a fresh entry, or None. Call with _cache_lock held."""
    hit = _cache.get(key)
    if hit is None:
        return None
    stored, was_open, value = hit
    while_open, while_closed = TTL[key[0]]
    ttl = while_closed if not was_open and not _market_open() else while_open
    if time.monotonic() - stored >= ttl:
        del _cache[key]
        return None
    _cache.move_to_end(key)
    return copy.deepcopy(value)


def _store(key, value) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic(), _market_open(), copy.deepcopy(value))
        _cache.move_to_end(key)
        while len(_cache) > MAX_ENTRIES:
            _cache.popitem(last=False)


def _guarded(work, *args):
    """``work(*args)``; a reply of an unforeseen shape is a failure, not a crash."""
    try:
        return work(*args)
    except SchwabError:
        raise
    except Exception:  # noqa: BLE001
        pass
    raise SchwabError("bad_reply")


def _cached(key, load):
    """The cached value, or one shared call to ``load``. Failures are not kept."""
    with _cache_lock:
        value = _lookup(key)
        if value is not None:
            return value
        flight = _flights.get(key)
        mine = flight is None
        if mine:
            flight = _flights[key] = Future()
    if not mine:
        return copy.deepcopy(flight.result())
    try:
        value = _guarded(load)
        _store(key, value)
        flight.set_result(value)
        return copy.deepcopy(value)
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _cache_lock:
            _flights.pop(key, None)


def _login() -> str:
    """Id of the usable login (part of every cache key, so a new login or a
    logout in any process stops old entries from being used)."""
    return schwab.ready()["login_id"]


# --------------------------------------------------------------------------- #
# quotes
# --------------------------------------------------------------------------- #
def _parse_quote(symbol: str, sent: str, entry) -> dict:
    """The regular-session price and the time of that trade (§5.1, U11-U12)."""
    if not isinstance(entry, dict) or entry.get("symbol") != sent:
        raise SchwabError("unknown_symbol")
    q, regular = _section(entry, "quote"), _section(entry, "regular")
    price, at = _positive(regular.get("regularMarketLastPrice")), _time(regular.get("regularMarketTradeTime"))
    if price is None or at is None:
        raise SchwabError("no_data")
    exchange = _section(entry, "reference").get("exchangeName")
    return {
        "symbol": symbol, "source": "schwab", "fetched_at_utc": _utcnow(),
        "last_price": price, "previous_close": _positive(q.get("closePrice")),
        "open": _positive(q.get("openPrice")), "day_high": _positive(q.get("highPrice")),
        "day_low": _positive(q.get("lowPrice")), "volume": _count(q.get("totalVolume")),
        "market_cap": None, "currency": None, "exchange": exchange if isinstance(exchange, str) else None,
        "quote_time_utc": at.isoformat(timespec="seconds"), "delay": _delay(entry.get("realtime")),
    }


def quote_params(sent) -> dict:
    return {"symbols": ",".join(dict.fromkeys(sent)), "fields": "quote,regular,reference", "indicative": "false"}


def quotes(symbols) -> tuple[dict, dict]:
    """(quotes by symbol, reason code by symbol). Symbols that never go to
    Schwab, and all symbols while Schwab is not set up, are in neither."""
    found, reasons = {}, {}
    wanted = {str(s).upper(): schwab_symbol(s) for s in symbols}
    wanted = {s: sent for s, sent in wanted.items() if sent}
    if not wanted or not schwab.configured():
        return found, reasons
    try:
        login = _login()
    except SchwabError as exc:
        return found, {} if exc.code == "not_configured" else {s: exc.code for s in wanted}

    def from_cache(names):
        missing = []
        with _cache_lock:
            for s in names:
                hit = _lookup(("quote", login, s))
                if hit is None:
                    missing.append(s)
                else:
                    found[s] = hit
        return missing

    missing = from_cache(wanted)            # cached quotes never wait for the network
    if not missing:
        return found, reasons
    asked = time.monotonic()
    with _quote_lock:                       # a second caller finds the first one's answer ...
        missing = from_cache(missing)
        if missing and _outage["at"] > asked:           # ... or its failure
            return found, {s: _outage["code"] for s in missing}
        for i in range(0, len(missing), BATCH):
            batch = missing[i:i + BATCH]
            try:
                reply = schwab.get("quotes", quote_params([wanted[s] for s in batch]))
            except SchwabError as exc:
                if exc.code in _SLOW or getattr(exc, "no_token", False):        # Schwab is not answering: do not try the other batches
                    _outage.update(at=time.monotonic(), code=exc.code)
                    reasons.update({s: exc.code for s in missing[i:]})
                    break
                reasons.update({s: exc.code for s in batch})
                continue
            for s in batch:
                try:
                    found[s] = _guarded(_parse_quote, s, wanted[s], reply.get(wanted[s]))
                    _store(("quote", login, s), found[s])
                except SchwabError as exc:
                    reasons[s] = exc.code
    return found, reasons


# --------------------------------------------------------------------------- #
# intraday bars
# --------------------------------------------------------------------------- #
def serves_bars(symbol: str, timeframe: str, period: str | None) -> bool:
    return bool(period in PERIODS.get(timeframe, ()) and schwab_symbol(symbol))


def _parse_bars(sent: str, reply: dict, period: str):
    import pandas as pd

    from . import monitor

    candles = reply.get("candles")
    if reply.get("symbol") != sent or not isinstance(candles, list):
        raise SchwabError("bad_reply")
    rows = {}
    for c in candles:
        if not isinstance(c, dict):
            raise SchwabError("bad_reply")
        at, close = _time(c.get("datetime")), _positive(c.get("close"))
        if at is None or close is None:
            continue
        at = at.astimezone(monitor.NY)
        if not monitor.in_regular_session(at):
            continue
        ohl = [_positive(c.get(k)) for k in ("open", "high", "low")]
        rows[at] = [float("nan") if v is None else v for v in ohl] + [
            close, float("nan") if (n := _count(c.get("volume"))) is None else n]
    if not rows:
        raise SchwabError("no_data")
    times = sorted(rows)
    sessions = SESSIONS[period][0]
    if sessions:
        keep = set(sorted({t.date() for t in times})[-sessions:])
        times = [t for t in times if t.date() in keep]
    index = pd.DatetimeIndex(times, name="Datetime")
    return pd.DataFrame([rows[t] for t in times], index=index, columns=["open", "high", "low", "close", "volume"])


def bars_params(sent: str, timeframe: str, period: str, now: datetime) -> dict:
    return {"symbol": sent, "periodType": "day", "frequencyType": "minute", "frequency": FREQUENCY[timeframe],
            "startDate": int((now - timedelta(days=SESSIONS[period][1])).timestamp() * 1000),
            "endDate": int(now.timestamp() * 1000),
            "needExtendedHoursData": "false", "needPreviousClose": "false"}


def bars(symbol: str, timeframe: str, period: str) -> dict:
    """{"df", "fetched_at_utc"}: regular hours only, New York time (§5.2)."""
    sent = schwab_symbol(symbol)

    def load():
        reply = schwab.get("pricehistory", bars_params(sent, timeframe, period, datetime.now(timezone.utc)))
        return {"df": _parse_bars(sent, reply, period), "fetched_at_utc": _utcnow()}

    return _cached(("bars", _login(), sent, timeframe, period), load)


# --------------------------------------------------------------------------- #
# options
# --------------------------------------------------------------------------- #
def _parse_expirations(reply: dict) -> list[str]:
    entries = reply.get("expirationList")
    if not isinstance(entries, list):
        raise SchwabError("bad_reply")
    dates = [e.get("expirationDate") for e in entries if isinstance(e, dict)]
    out = sorted({d for d in dates if isinstance(d, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", d)})
    if not out:
        raise SchwabError("no_data")
    return out


def expirations(symbol: str) -> list[str]:
    sent = schwab_symbol(symbol)

    def load():
        return _parse_expirations(schwab.get("expirationchain", {"symbol": sent}))

    return _cached(("expirations", _login(), sent), load)


def _rows(side: dict, expiry: str) -> tuple[list[dict], int]:
    """Contracts of one side as the row dicts options.py already understands,
    and the number of non-standard contracts left out."""
    rows, left_out = [], 0
    for date_key, strikes in side.items():
        if str(date_key).split(":")[0] != expiry or not isinstance(strikes, dict):
            raise SchwabError("bad_reply")
        for contracts in strikes.values():
            for c in contracts if isinstance(contracts, list) else ():
                if not isinstance(c, dict) or not isinstance(c.get("symbol"), str):
                    raise SchwabError("bad_reply")
                if c.get("nonStandard") is True or c.get("mini") is True:
                    left_out += 1
                    continue
                iv, traded = _positive(c.get("volatility")), _time(c.get("tradeTimeInLong"))
                bid, ask = _number(c.get("bid")), _number(c.get("ask"))
                rows.append({
                    "contractSymbol": c["symbol"].replace(" ", ""), "strike": _positive(c.get("strikePrice")),
                    "bid": bid if bid is not None and bid >= 0 else None,
                    "ask": ask if ask is not None and ask >= 0 else None,
                    "lastPrice": _positive(c.get("last")), "lastTradeDate": traded,
                    "volume": _count(c.get("totalVolume")), "openInterest": _count(c.get("openInterest")),
                    "impliedVolatility": iv / 100 if iv is not None else None})
    return rows, left_out


def chain_params(sent: str, expiry: str) -> dict:
    return {"symbol": sent, "contractType": "ALL", "strategy": "SINGLE", "includeUnderlyingQuote": "true",
            "fromDate": expiry, "toDate": expiry}


def _parse_spot(reply: dict) -> float | None:
    return _positive(reply.get("underlyingPrice")) or _positive(_section(reply, "underlying").get("last"))


def chain(symbol: str, expiry: str) -> dict:
    """One expiration: {"spot", "calls", "puts", "delay", "left_out", "fetched_at_utc"}."""
    sent = schwab_symbol(symbol)

    def load():
        reply = schwab.get("chains", chain_params(sent, expiry))
        if reply.get("symbol") != sent:
            raise SchwabError("unknown_symbol")
        spot = _parse_spot(reply)
        calls, a = _rows(_section(reply, "callExpDateMap"), expiry)
        puts, b = _rows(_section(reply, "putExpDateMap"), expiry)
        if spot is None or not (calls or puts):
            raise SchwabError("no_data")
        delayed = reply.get("isDelayed")
        return {"spot": spot, "calls": calls, "puts": puts, "left_out": a + b, "fetched_at_utc": _utcnow(),
                "delay": _delay(not delayed if isinstance(delayed, bool) else None)}

    return _cached(("chain", _login(), sent, expiry), load)
