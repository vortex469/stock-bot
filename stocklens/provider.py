"""Per-package provider memo (contract §1.1 request budget, hard rule R8).

One company package is built by several modules that each read the same
Yahoo data (``info``, the six statement frames, holders, history ...) and
the same SEC submissions JSON. Inside :func:`package_scope` every
``ticker(symbol)`` returns one memoizing wrapper per symbol, so each Yahoo
accessor (or method call with the same arguments) hits the provider once,
and SEC JSON/text responses are cached per URL. Callers get copies, so a
module that mutates what it read cannot change what the next one sees.

Outside a scope nothing is cached: ``ticker(symbol)`` is a plain
``yfinance.Ticker`` and SEC helpers fetch as before. Scopes are per
context (contextvars), so ``compare_symbols``' worker threads each keep
their own package's cache.
"""
from __future__ import annotations

import contextlib
import contextvars
import copy
import threading

_SCOPE: contextvars.ContextVar = contextvars.ContextVar("stocklens_provider_scope",
                                                       default=None)
_MISS = object()


def _copy(value):
    """A private copy of plain data (frames, series, dicts, lists). Provider
    objects (funds_data, fast_info — they hold sessions and locks) are
    returned as is: they are read, never mutated, by the modules."""
    try:
        import pandas as pd
        if isinstance(value, (pd.DataFrame, pd.Series)):
            return value.copy()
        if isinstance(value, (dict, list, tuple)):
            return copy.deepcopy(value)
    except Exception:  # noqa: BLE001 — an uncopyable value is returned as is
        pass
    return value


class _MemoTicker:
    """Wraps a ``yfinance.Ticker``: each attribute / call is fetched once."""

    def __init__(self, real):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_cache", {})
        object.__setattr__(self, "_lock", threading.Lock())

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        cache, lock = self._cache, self._lock
        with lock:
            hit = cache.get(("attr", name), _MISS)
        if hit is not _MISS:
            return hit if callable(hit) else _copy(hit)
        value = getattr(self._real, name)   # an exception is not cached
        if callable(value) and not hasattr(value, "columns"):
            method = value

            def memo_call(*args, **kwargs):
                key = ("call", name, args, tuple(sorted(kwargs.items())))
                with lock:
                    res = cache.get(key, _MISS)
                if res is _MISS:
                    res = method(*args, **kwargs)
                    with lock:
                        cache[key] = res
                return _copy(res)
            with lock:
                cache[("attr", name)] = memo_call
            return memo_call
        with lock:
            cache[("attr", name)] = value
        return _copy(value)


class _Scope:
    def __init__(self):
        self.tickers: dict = {}
        self.sec: dict = {}
        self.lock = threading.Lock()


@contextlib.contextmanager
def package_scope():
    """Share provider responses across every module building one package.
    Nested scopes reuse the outer one."""
    if _SCOPE.get() is not None:
        yield _SCOPE.get()
        return
    token = _SCOPE.set(_Scope())
    try:
        yield _SCOPE.get()
    finally:
        _SCOPE.reset(token)


def ticker(symbol: str):
    """``yfinance.Ticker(symbol)``, memoized inside a package scope."""
    import yfinance  # looked up per call so tests can patch yfinance.Ticker

    scope = _SCOPE.get()
    if scope is None:
        return yfinance.Ticker(symbol)
    key = str(symbol).upper()
    with scope.lock:
        t = scope.tickers.get(key)
        if t is None:
            t = scope.tickers[key] = _MemoTicker(yfinance.Ticker(symbol))
    return t


def sec_cached(kind: str, url: str, fetch):
    """SEC response for ``url`` via ``fetch()``, once per package scope.
    ``None`` (a failed fetch) is cached too: a retry inside one package
    would only spend the budget again."""
    scope = _SCOPE.get()
    if scope is None:
        return fetch()
    key = (kind, url)
    with scope.lock:
        if key in scope.sec:
            return _copy(scope.sec[key])
    value = fetch()
    with scope.lock:
        scope.sec[key] = value
    return _copy(value)
