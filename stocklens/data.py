"""Market data layer: Yahoo Finance (yfinance) + optional Finnhub.

Rules:
- Never fabricate data. Missing values surface as None / empty lists / NaN.
- Every returned payload carries `source` and `fetched_at_utc` timestamps.
- Finnhub is optional: without an API key those functions return None and the
  caller must report "Finnhub: no API key configured".
- Schwab is optional and market data only (contract docs/v087-contract.md):
  ``market_quote(s)`` and ``fetch_chart_history`` use it when connected and
  fall back to the other sources; everything else here stays on Yahoo. This
  module is read-only; it can never place trades.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pandas as pd

from . import provider as _provider
from .config import TIMEFRAMES, get_finnhub_key

VALID_TIMEFRAMES = tuple(TIMEFRAMES.keys())


class DataError(RuntimeError):
    """Raised when a required fetch fails (symbol invalid, network down...)."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Yahoo Finance (yfinance)
# --------------------------------------------------------------------------- #
def fetch_history(
    symbol: str, timeframe: str = "1d", period: str | None = None,
    auto_adjust: bool = True,
) -> dict:
    """Fetch OHLCV history. Returns {"df", "meta", "source", "fetched_at_utc"}.

    df columns: open, high, low, close, volume (DatetimeIndex, auto-adjusted).
    `period` overrides the default max lookback for the timeframe.
    ``auto_adjust=False`` gives closes adjusted for splits only, not for
    dividends (needed wherever distributions are added back separately).
    Raises DataError if the symbol cannot be fetched at all.
    """
    import yfinance as yf

    tf = timeframe.lower()
    if tf not in TIMEFRAMES:
        raise DataError(
            f"Unsupported timeframe '{timeframe}'. Use one of: {', '.join(VALID_TIMEFRAMES)}"
        )
    interval, default_period = TIMEFRAMES[tf]
    period = period or default_period

    ticker = _provider.ticker(symbol.upper())
    # intraday: extended hours are switched off explicitly (they are off by default)
    regular = {"prepost": False} if tf in INTRADAY else {}
    df = ticker.history(interval=interval, period=period, auto_adjust=auto_adjust, **regular)
    if df is None or df.empty:
        raise DataError(
            f"No data returned for '{symbol}' at interval '{interval}' "
            "(invalid symbol, delisted, or provider limitation for this timeframe)."
        )
    df.columns = [str(c).lower() for c in df.columns]
    df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])

    meta = _safe_ticker_meta(ticker, symbol)
    meta.update(
        {
            "symbol": symbol.upper(),
            "timeframe": tf,
            "interval": interval,
            "period": period,
            "first_bar": df.index[0].isoformat(),
            "last_bar": df.index[-1].isoformat(),
            "bars": int(len(df)),
        }
    )
    return {"df": df, "meta": meta, "source": "yahoo", "fetched_at_utc": _utcnow()}


def _safe_ticker_meta(ticker, symbol: str) -> dict:
    """Best-effort metadata; never raises, never invents values."""
    meta: dict = {"source_detail": "Yahoo Finance (yfinance)"}
    try:
        fi = ticker.fast_info
        for attr, key in (
            ("last_price", "last_price"),
            ("previous_close", "previous_close"),
            ("market_cap", "market_cap"),
            ("currency", "currency"),
            ("exchange", "exchange"),
            ("year_high", "52w_high"),
            ("year_low", "52w_low"),
        ):
            try:
                val = getattr(fi, attr, None)
                if val is not None and val == val:  # not NaN
                    meta[key] = float(val) if not isinstance(val, str) else val
            except Exception:
                continue
    except Exception:
        pass
    return meta


def get_quote(symbol: str) -> dict:
    """Latest quote snapshot from Yahoo. Raises DataError on hard failure."""
    import yfinance as yf

    ticker = _provider.ticker(symbol.upper())
    out: dict = {"symbol": symbol.upper(), "source": "yahoo", "fetched_at_utc": _utcnow()}
    try:
        fi = ticker.fast_info
        out.update(
            {
                "last_price": _nan_to_none(getattr(fi, "last_price", None)),
                "previous_close": _nan_to_none(getattr(fi, "previous_close", None)),
                "open": _nan_to_none(getattr(fi, "open", None)),
                "day_high": _nan_to_none(getattr(fi, "day_high", None)),
                "day_low": _nan_to_none(getattr(fi, "day_low", None)),
                "volume": _nan_to_none(getattr(fi, "last_volume", None)),
                "market_cap": _nan_to_none(getattr(fi, "market_cap", None)),
                "currency": getattr(fi, "currency", None),
                "exchange": getattr(fi, "exchange", None),
                "quote_time_utc": _yahoo_quote_time(ticker),
                "delay": "delayed",
            }
        )
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    if out.get("last_price") is None and "error" not in out:
        raise DataError(f"Could not retrieve a quote for '{symbol}'.")
    return out


def _yahoo_quote_time(ticker) -> str | None:
    """``regularMarketTime`` from the metadata fast_info has already loaded
    (no extra request); None when Yahoo did not send it."""
    try:
        at = ticker.get_history_metadata().get("regularMarketTime")
        at = pd.Timestamp(at, unit="s", tz="UTC") if isinstance(at, (int, float)) else pd.Timestamp(at)
        return None if at is pd.NaT else at.tz_convert("UTC").isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001 — the time is optional, the price is not
        return None


# --------------------------------------------------------------------------- #
# Schwab first, when connected (docs/v087-contract.md §1, §4.3)
# --------------------------------------------------------------------------- #
def market_quotes(symbols) -> dict:
    """Quotes by symbol: Schwab in one request when connected, Yahoo for the
    rest. A symbol without any quote maps to an exception."""
    from . import schwab_data

    symbols = list(symbols)
    found, reasons = schwab_data.quotes(symbols)
    out: dict = {}
    for sym in symbols:
        key = str(sym).upper()
        if key in found:
            out[sym] = found[key]
            continue
        try:
            q = get_quote(sym)
        except Exception as exc:  # noqa: BLE001 — one bad symbol must not stop the others
            out[sym] = exc
            continue
        if q and key in reasons:
            q["fallback"] = schwab_data.fallback_note(reasons[key])
        out[sym] = q
    return out


def market_quote(symbol: str) -> dict:
    """One quote as :func:`market_quotes`; raises what the Yahoo quote raised."""
    q = market_quotes([symbol])[symbol]
    if isinstance(q, Exception):
        raise q
    return q


INTRADAY = ("1m", "2m", "5m", "15m", "30m", "1h", "60m")


def fetch_chart_history(symbol: str, timeframe: str = "1d", period: str | None = None) -> dict:
    """:func:`fetch_history` for a chart: intraday bars come from Schwab when
    connected (§5.2). All bars are from one source. Only charts use this;
    calculations use :func:`fetch_history`."""
    from . import schwab, schwab_data

    tf, reason, hist = timeframe.lower(), None, None
    if schwab_data.serves_bars(symbol, tf, period) and schwab.configured():
        try:
            got = schwab_data.bars(symbol, tf, period)
            df = got["df"]
            hist = {"df": df, "source": "schwab", "fetched_at_utc": got["fetched_at_utc"], "meta": {
                "source_detail": "Charles Schwab Market Data", "symbol": symbol.upper(), "timeframe": tf,
                "interval": tf, "period": period, "first_bar": df.index[0].isoformat(),
                "last_bar": df.index[-1].isoformat(), "bars": int(len(df))}}
        except schwab.SchwabError as exc:
            reason = exc.code
    if hist is None:
        hist = fetch_history(symbol, timeframe=timeframe, period=period)
        if reason and reason != "not_configured":
            hist["fallback"] = schwab_data.fallback_note(reason)
    intraday = tf in INTRADAY
    # currency pairs, crypto and futures trade (almost) around the clock
    around_the_clock = bool(re.search(r"(-[A-Z]{3,4}|=[A-Z])\Z", symbol.upper()))
    hist.setdefault("meta", {}).update({
        "source": hist["source"], "source_label": SOURCE_NAMES.get(hist["source"], hist["source"]),
        "adjustment": "splits" if intraday else "splits and dividends",
        "session": "regular" if intraday and not around_the_clock else None})
    return hist


def fallback_text(q: dict | None) -> str:
    """"; Schwab not used: <why>" when Schwab is set up but did not serve ``q``."""
    from .schwab import MESSAGES

    reason = ((q or {}).get("fallback") or {}).get("reason")
    return f"; not from Schwab: {MESSAGES.get(reason, reason)}" if reason else ""


def quote_origin(q: dict | None) -> str:
    """"yahoo, delayed, 2026-12-23T20:00:00+00:00" for tables of prices."""
    if not q or q.get("last_price") is None:
        return "n/a"
    at = q.get("quote_time_utc") or f"fetched {q.get('fetched_at_utc')}"
    return f"{q.get('source')}, {q.get('delay') or 'delayed'}, {at}"


SOURCE_NAMES = {"yahoo": "Yahoo", "schwab": "Schwab", "finnhub": "Finnhub"}


def _nan_to_none(val):
    try:
        if val is None:
            return None
        if val != val:
            return None
        return val
    except Exception:
        return val


def get_news(symbol: str, limit: int = 10) -> list[dict]:
    """Recent news headlines from Yahoo. Empty list when unavailable."""
    import yfinance as yf

    try:
        items = _provider.ticker(symbol.upper()).news or []
    except Exception:
        return []
    out = []
    for it in items[:limit]:
        content = it.get("content", it)
        out.append(
            {
                "title": content.get("title"),
                "publisher": (content.get("provider") or {}).get("displayName"),
                "link": content.get("canonicalUrl", {}).get("url")
                or content.get("clickThroughUrl", {}).get("url"),
                "published_utc": content.get("pubDate") or content.get("published_utc"),
                "type": content.get("contentType"),
            }
        )
    return [n for n in out if n.get("title")]


def get_earnings(symbol: str) -> dict:
    """Earnings dates + EPS history/estimates. Keys may be empty when unknown."""
    import yfinance as yf

    ticker = _provider.ticker(symbol.upper())
    out: dict = {"symbol": symbol.upper(), "source": "yahoo"}
    try:
        ed = ticker.earnings_dates
        if ed is not None and not ed.empty:
            ed = ed.reset_index()
            out["earnings_dates"] = ed.astype(object).where(ed.notna(), None).to_dict("records")
    except Exception:
        pass
    try:
        eh = ticker.earnings_history
        if eh is not None and not eh.empty:
            out["eps_history"] = eh.reset_index().astype(object).to_dict("records")
    except Exception:
        pass
    try:
        cal = ticker.calendar
        if isinstance(cal, dict) and cal:
            out["calendar"] = {k: str(v) for k, v in cal.items()}
    except Exception:
        pass
    return out


def get_financials(symbol: str, quarterly: bool = False) -> dict:
    """Income statement / balance sheet / cash flow. Empty frames -> {}."""
    import yfinance as yf

    ticker = _provider.ticker(symbol.upper())
    out: dict = {"symbol": symbol.upper(), "source": "yahoo", "frequency": "quarterly" if quarterly else "annual"}
    if quarterly:
        getters = (
            ("quarterly_income_stmt", "income"),
            ("quarterly_balance_sheet", "balance_sheet"),
            ("quarterly_cashflow", "cashflow"),
        )
    else:
        getters = (
            ("income_stmt", "income"),
            ("balance_sheet", "balance_sheet"),
            ("cashflow", "cashflow"),
        )
    for attr, key in getters:
        try:
            frame = getattr(ticker, attr, None)
            if frame is not None and not frame.empty:
                frame = frame.copy()
                frame.index = [str(i) for i in frame.index]
                out[key] = frame.astype(object).where(frame.notna(), None).to_dict()
        except Exception:
            continue
    return out


def get_profile(symbol: str) -> dict:
    """Company profile + selected stats. Values may be missing -> None."""
    import yfinance as yf

    try:
        info = _provider.ticker(symbol.upper()).info or {}
    except Exception:
        info = {}
    keys = (
        "longName", "sector", "industry", "fullTimeEmployees", "country", "website",
        "marketCap", "trailingPE", "forwardPE", "priceToBook", "dividendYield",
        "payoutRatio", "beta", "shortName", "longBusinessSummary",
    )
    out = {k: info.get(k) for k in keys}
    out["source"] = "yahoo"
    out["available"] = bool(info)
    return out


# --------------------------------------------------------------------------- #
# Finnhub (optional — requires API key)
# --------------------------------------------------------------------------- #
def _finnhub_client():
    key = get_finnhub_key()
    if not key:
        return None
    import finnhub

    return finnhub.Client(api_key=key)


def finnhub_quote(symbol: str) -> dict | None:
    """Real-time-ish quote. None when no key or request fails."""
    client = _finnhub_client()
    if client is None:
        return None
    try:
        q = client.quote(symbol.upper())
        if not q:
            return None
        at = datetime.fromtimestamp(q["t"], timezone.utc).isoformat() if q.get("t") else None
        return {
            "symbol": symbol.upper(),
            "source": "finnhub",
            "quote_time_utc": at,
            "delay": "realtime",
            "price": q.get("c") or None,
            "change": q.get("d"),
            "change_pct": q.get("dp"),
            "high": q.get("h"),
            "low": q.get("l"),
            "open": q.get("o"),
            "previous_close": q.get("pc"),
            "timestamp_utc": at,
            "fetched_at_utc": _utcnow(),
        }
    except Exception:
        return None


def finnhub_company_news(symbol: str, limit: int = 10) -> list[dict] | None:
    client = _finnhub_client()
    if client is None:
        return None
    try:
        from datetime import date, timedelta

        to_d = date.today()
        frm = to_d - timedelta(days=30)
        items = client.company_news(symbol.upper(), _from=frm.isoformat(), to=to_d.isoformat())
        return [
            {
                "title": i.get("headline"),
                "summary": (i.get("summary") or "")[:300],
                "link": i.get("url"),
                "source": i.get("source"),
                "published_utc": (
                    datetime.fromtimestamp(i["datetime"], timezone.utc).isoformat()
                    if i.get("datetime")
                    else None
                ),
            }
            for i in (items or [])[:limit]
        ]
    except Exception:
        return None


def finnhub_earnings_surprise(symbol: str) -> list[dict] | None:
    client = _finnhub_client()
    if client is None:
        return None
    try:
        data = client.earnings_surprise(symbol.upper()) or []
        return [
            {
                "period": e.get("period"),
                "eps_actual": e.get("epsActual"),
                "eps_estimate": e.get("epsEstimate"),
                "surprise_pct": e.get("surprisePercent"),
                "quarter": e.get("quarter"),
            }
            for e in data
        ]
    except Exception:
        return None


def finnhub_recommendations(symbol: str) -> list[dict] | None:
    client = _finnhub_client()
    if client is None:
        return None
    try:
        return client.recommendation_trends(symbol.upper()) or None
    except Exception:
        return None


def finnhub_metrics(symbol: str) -> dict | None:
    client = _finnhub_client()
    if client is None:
        return None
    try:
        data = client.company_metric_v3(symbol=symbol.upper(), metric="all") or {}
        m = data.get("metric") or {}
        if not m:
            return None
        return {
            "symbol": symbol.upper(),
            "source": "finnhub",
            "metric": {k: v.get("v") if isinstance(v, dict) else v for k, v in m.items()},
            "fetched_at_utc": _utcnow(),
        }
    except Exception:
        return None