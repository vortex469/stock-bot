"""StockLens Mission Control — FastAPI application factory.

Thin authenticated shell over the existing StockLens engine (requirement 3):
every number served here is computed by ``stocklens.data`` / ``analysis`` /
``indicators`` / ``portfolio`` / ``options`` / ``screener`` / ``alerts`` /
``monitor`` / ``scenarios`` — the web layer only serializes, maps field names
and enforces auth + provider rate limits. No LLM in any math path; the Strata
model only interprets deterministic context (see ``analyst.py``).

Routes match the static SPA in ``web/static/app.js`` exactly.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import Body, Depends, FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from stocklens import (alerts, analysis, charts, company, config, data,
                       monitor, options_intel, scenarios, schwab, schwab_data, screener,
                       sec, ta, valuation, __version__)
from stocklens.portfolio import HELD_EPS, PortfolioDB
from stocklens.web import analyst, auth
from stocklens.web.auth import require_session

# How many provider-backed endpoints may fire per window (Yahoo politeness +
# the documented 429s observed on query1.finance.yahoo.com).
_PROVIDER_WINDOW_SECONDS = 30
_PROVIDER_MAX_CALLS = 14

# every timeframe the Chart / Analyze pages offer (web/static/app.js), all
# keys of config.TIMEFRAMES; "1wk" is the weekly key ("1w" was never valid)
_TIMEFRAMES = {"1m", "5m", "15m", "1h", "1d", "1wk"}
_CHART_TIMEFRAMES = _TIMEFRAMES | {"30m"}       # v0.8.7: the Chart page only


# --------------------------------------------------------------------------- #
# JSON sanitization: NaN/Inf -> null, numpy -> python, datetimes -> ISO
# --------------------------------------------------------------------------- #
def _clean(obj):
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        f = float(obj)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return [_clean(v) for v in obj.tolist()]
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_clean(v) for v in obj]
    if hasattr(obj, "isoformat"):
        try:
            return obj.isoformat()
        except Exception:
            pass
    return str(obj)


def _json(payload) -> JSONResponse:
    return JSONResponse(content=_clean(payload))


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _err(msg: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": msg})


# --------------------------------------------------------------------------- #
# Provider rate limiter (shared across heavy endpoints)
# --------------------------------------------------------------------------- #
class _ProviderGuard(BaseHTTPMiddleware):
    """/api/* provider budget guard.

    Cheap local paths skip the guard. Unauthenticated requests also skip it
    (the route dependency returns 401 anyway) so anonymous probes cannot drain
    the provider budget. DELETE is exempted only for the known local-DB path
    (alert deletion) — never as a blanket method exemption.
    """

    _CHEAP_PATHS = frozenset({
        "/api/login", "/api/logout", "/api/health",
        "/api/monitor", "/api/monitor/config",
        "/api/portfolio/intelligence/config",      # local file only
        "/api/schwab/status",                      # local files only
    })
    _CHEAP_DELETE = re.compile(r"^/api/alerts/\d+$")

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (not path.startswith("/api/") or path in self._CHEAP_PATHS
                or self._CHEAP_DELETE.match(path)):
            return await call_next(request)
        sessions = getattr(request.app.state, "sessions", None)
        if sessions is None or not sessions.validate(
                request.cookies.get(auth.SESSION_COOKIE)):
            return await call_next(request)  # unauthenticated: route returns 401
        guard: monitor.RateLimiter = request.app.state.provider_guard
        if not guard.allow("dashboard"):
            return _err("provider rate limit reached — try again shortly "
                        f"({_PROVIDER_MAX_CALLS} data calls / {_PROVIDER_WINDOW_SECONDS}s)",
                        status=429)
        return await call_next(request)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _symbol(path_value: str) -> str:
    """Validate a ticker coming from a URL path or query parameter.

    Rejects anything that is not 1-12 letters/digits/dot/dash. Silently
    stripping characters would turn e.g. ``AA<>PL`` into ``AAPL`` and query
    an unintended ticker, so any sanitization that changes the input is a 400.
    """
    raw = str(path_value)
    sym = re.sub(r"[^A-Za-z0-9.\-]", "", raw).upper()
    if not sym or sym != raw.upper() or len(sym) > 12:
        raise HTTPException(status_code=400,
                            detail="invalid symbol: use 1-12 letters/digits (e.g. AAPL)")
    return sym


def _history(sym: str, timeframe: str, period: str, chart: bool = False) -> dict:
    """Bars for a page. Only the chart may use Schwab (v0.8.7 contract §1)."""
    allowed = _CHART_TIMEFRAMES if chart else _TIMEFRAMES
    if timeframe not in allowed:
        raise HTTPException(status_code=400, detail=f"timeframe must be one of {sorted(allowed)}")
    fetch = data.fetch_chart_history if chart else data.fetch_history
    try:
        return fetch(sym, timeframe=timeframe, period=period or None)
    except Exception as exc:  # noqa: BLE001 — surface as 502 with detail
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}")


def _quote_map(symbols: list[str]) -> dict[str, dict]:
    """Best-effort current quotes; symbols without a price are simply absent."""
    return {sym: q for sym, q in data.market_quotes(symbols).items()
            if isinstance(q, dict) and not q.get("error") and q.get("last_price") is not None}


def _price_sources(quotes: dict[str, dict]) -> dict:
    """Where each price came from, and one summary for the whole table."""
    each = {sym: {"source": q.get("source") or "yahoo", "quote_time_utc": q.get("quote_time_utc"),
                  "fetched_at_utc": q.get("fetched_at_utc"), "delay": q.get("delay") or "delayed",
                  **({"fallback": q["fallback"]} if q.get("fallback") else {})}
            for sym, q in quotes.items()}
    counts = Counter(e["source"] for e in each.values())
    out = {"prices_source": next(iter(counts)) if len(counts) == 1 else "mixed" if counts else None,
           "price_sources": each}
    if len(counts) > 1:
        out["prices_sources"] = dict(counts)
    return out


def _quote_row(sym: str, q: dict, market_open: bool) -> dict:
    """Watchlist row of a Schwab or Yahoo quote."""
    prev, last = q.get("previous_close"), q.get("last_price")
    change = pct = None
    if last is not None and prev:
        change = last - prev
        pct = change / prev * 100.0
    source = q.get("source") or "yahoo"
    return {"symbol": sym, "price": last, "change": change, "change_pct": pct,
            "day_low": q.get("day_low"), "day_high": q.get("day_high"), "volume": q.get("volume"),
            "source": source, "volume_source": source, "fetched_at_utc": q.get("fetched_at_utc"),
            "quote_time_utc": q.get("quote_time_utc"), "delay": q.get("delay") or "delayed",
            "staleness": monitor.quote_staleness({**q, "source": source}, market_open)}


def _market_row(sym: str, market_open: bool, schwab_quote: dict | None = None,
                reason: str | None = None) -> dict:
    """One watchlist row: Schwab when connected, then Finnhub when keyed, then
    Yahoo, with an explicit realtime/delayed/stale label (requirement 1).
    ``reason``: why Schwab, although set up, did not serve this symbol."""
    if schwab_quote:
        return _quote_row(sym, schwab_quote, market_open)
    row: dict = {"symbol": sym}
    if reason:
        row["fallback"] = schwab_data.fallback_note(reason)
    fh = None
    try:
        fh = data.finnhub_quote(sym)
    except Exception:
        fh = None
    q = None
    qerr = None
    try:
        q = data.get_quote(sym)
        if q and q.get("error"):
            qerr = q["error"]
            q = None
    except Exception as exc:
        qerr = f"{type(exc).__name__}: {exc}"

    if fh and fh.get("price") is not None:
        row.update({
            "price": fh["price"],
            "change": fh.get("change"),
            "change_pct": fh.get("change_pct"),
            "day_low": fh.get("low"),
            "day_high": fh.get("high"),
            "volume": (q or {}).get("volume"),
            "source": "finnhub",
            "volume_source": "yahoo" if (q or {}).get("volume") is not None else None,
            "quote_time_utc": fh.get("quote_time_utc"),
            "delay": fh.get("delay") or "realtime",
            "fetched_at_utc": fh.get("fetched_at_utc"),
            "staleness": monitor.classify_staleness("finnhub", fh.get("fetched_at_utc"), market_open),
        })
        return row
    if q:
        return {**row, **_quote_row(sym, q, market_open)}
    row.update({"price": None, "change": None, "change_pct": None,
                "day_low": None, "day_high": None, "volume": None,
                "source": None, "fetched_at_utc": None, "staleness": "stale",
                "error": qerr or "no data"})
    return row


def _parse_rules(rules: str) -> dict:
    """'rsi_below:35,above_sma50:true' -> {'rsi_below': 35.0, 'above_sma50': True}."""
    out: dict = {}
    for part in (rules or "").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise HTTPException(status_code=400, detail=f"bad rule {part!r} (expected key:value)")
        key, _, val = part.partition(":")
        key = key.strip().lower()
        val = val.strip().lower()
        if val in ("true", "false"):
            out[key] = val == "true"
        else:
            try:
                out[key] = float(val)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"bad rule {part!r} (value must be a number or true/false)")
    known = {"rsi_above", "rsi_below", "price_above", "price_below",
             "change_pct_above", "change_pct_below", "relvol_above", "relvol_below",
             "above_sma50", "below_sma50", "golden_cross", "death_cross"}
    unknown = set(out) - known
    if unknown:
        raise HTTPException(status_code=400,
                            detail=f"unknown rule keys {sorted(unknown)}; available: {sorted(known)}")
    return out


def _project_income(db: PortfolioDB, positions: dict, prices: dict) -> dict:
    """Deterministic dividend projection from distribution HISTORY only.

    Assumption (always stated): next-12-month income = latest per-share
    distribution x frequency x shares held. Frequency = 365.25 / median
    ex-date interval when >= 2 distributions exist, else 4 (quarterly).
    This is an extrapolation of past payments, NOT a forecast or a company
    commitment — surfaced as ``basis`` on every row.
    """
    out: dict = {}
    for sym, pos in sorted(positions.items()):
        shares = pos.get("shares") or 0.0
        dists = db.distributions(sym)
        if shares <= HELD_EPS or not dists:
            continue
        per_share = float(dists[-1]["amount_per_share"])
        ex_dates = []
        for d in dists:
            try:
                ex_dates.append(datetime.fromisoformat(str(d["ex_date"])).date())
            except (ValueError, KeyError):
                continue
        if len(ex_dates) >= 2:
            gaps = [(b - a).days for a, b in zip(ex_dates, ex_dates[1:]) if (b - a).days > 0]
            if gaps:
                gaps.sort()
                median_gap = gaps[len(gaps) // 2]
                freq = 365.25 / median_gap if median_gap > 0 else 4.0
                freq_note = f"median interval {median_gap} days"
            else:
                freq, freq_note = 4.0, "assumed quarterly (no usable intervals)"
        else:
            freq, freq_note = 4.0, "assumed quarterly (single distribution)"
        projected = per_share * freq * shares
        price = prices.get(sym)
        mv = pos.get("market_value")
        if mv is None and price:
            mv = shares * price
        yield_pct = (projected / mv * 100.0) if mv else None
        out[sym] = {
            "shares": shares,
            "last_div_per_share": per_share,
            "last_ex_date": str(dists[-1]["ex_date"]),
            "frequency_per_year": round(freq, 2),
            "projected_annual_income": projected,
            "yield_pct": yield_pct,
            "basis": (f"latest distribution ${per_share:.4f}/share on {dists[-1]['ex_date']} "
                      f"x {shares:g} shares x {freq:.2f}/yr ({freq_note}). "
                      "Historical extrapolation — not a forecast."),
        }
    return out


# --------------------------------------------------------------------------- #
# App factory
# --------------------------------------------------------------------------- #
def create_app() -> FastAPI:
    app = FastAPI(title="StockLens Mission Control", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(_ProviderGuard)
    app.state.sessions = auth.SessionStore()
    app.state.throttle = auth.LoginThrottle()
    app.state.provider_guard = monitor.RateLimiter(
        {"dashboard": (_PROVIDER_MAX_CALLS / _PROVIDER_WINDOW_SECONDS,
                       _PROVIDER_MAX_CALLS)})

    # ------------------------------ auth ---------------------------------- #
    @app.post("/api/login")
    def login(request: Request, payload: dict = Body(...)):
        ip = auth.client_ip(request)
        allowed, retry = app.state.throttle.check(ip)
        if not allowed:
            return _err(f"too many login attempts — retry in {retry}s", status=429)
        if not auth.password_configured():
            return _err("dashboard password not configured — run: "
                        "stocklens dashboard set-password", status=503)
        password = str(payload.get("password") or "")
        if not auth._verify_login_password(password):
            app.state.throttle.record_failure(ip)
            return _err("invalid password", status=401)
        app.state.throttle.reset(ip)
        token = app.state.sessions.create(ip)
        max_age = int(config.SESSION_TTL_HOURS * 3600)
        expires_utc = (datetime.now(timezone.utc)
                       + timedelta(seconds=max_age)).isoformat(timespec="seconds")
        resp = _json({"ok": True, "expires_utc": expires_utc})
        resp.set_cookie(auth.SESSION_COOKIE, token, max_age=max_age,
                        httponly=True, samesite="lax", path="/",
                        secure=bool(config.DASHBOARD_COOKIE_SECURE))
        return resp

    @app.post("/api/logout")
    def logout(request: Request):
        token = request.cookies.get(auth.SESSION_COOKIE)
        app.state.sessions.revoke(token)
        resp = _json({"ok": True})
        resp.delete_cookie(auth.SESSION_COOKIE, path="/")
        return resp

    # ------------------------------ health -------------------------------- #
    @app.get("/api/health")
    def health(_: str = Depends(require_session)):
        return _json({
            "version": __version__,
            "time_utc": _now_utc(),
            "market_open": monitor.is_market_open(),
            "finnhub_keyed": bool(data.get_finnhub_key()),
            "auth": True,
        })

    # --------------------------- market overview -------------------------- #
    @app.get("/api/market")
    def market(_: str = Depends(require_session)):
        cfg = monitor.load_config()
        market_open = monitor.is_market_open()
        found, reasons = schwab_data.quotes(cfg.symbols)
        rows = [_market_row(sym, market_open, found.get(sym.upper()), reasons.get(sym.upper()))
                for sym in cfg.symbols]
        return _json({"watchlist": rows, "as_of_utc": _now_utc(),
                      "market_open": market_open})

    # ----------------------------- quick quote ---------------------------- #
    @app.get("/api/quote/{symbol}")
    def quick_quote(symbol: str, _: str = Depends(require_session)):
        """Per-feed quote snapshot for the market view's Quick Quote panel.

        Returns ``{yahoo, finnhub, errors}`` — each feed is either its quote
        dict (carrying ``source``/``fetched_at_utc`` provenance) or None, and
        feed-level failures are collected in ``errors`` instead of aborting
        the whole response. Never fabricates a price: a feed that cannot
        produce one is simply absent.
        """
        sym = _symbol(symbol)
        out: dict = {"symbol": sym, "errors": []}
        if schwab.configured():
            found, reasons = schwab_data.quotes([sym])
            out["schwab"] = found.get(sym)
            if sym in reasons:
                out["errors"].append({"feed": "schwab", "message": schwab.MESSAGES[reasons[sym]]})
        try:
            out["yahoo"] = data.get_quote(sym)
        except data.DataError as exc:
            out["errors"].append({"feed": "yahoo", "message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            out["errors"].append({"feed": "yahoo",
                                  "message": f"{type(exc).__name__}: {exc}"})
        try:
            out["finnhub"] = data.finnhub_quote(sym)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append({"feed": "finnhub",
                                  "message": f"{type(exc).__name__}: {exc}"})
        return _json(out)

    # ------------------------------- schwab ------------------------------- #
    @app.get("/api/schwab/status")
    def schwab_status(_: str = Depends(require_session)):
        """Login state and days left, from local files only (v0.8.7 §6.1)."""
        return _json(schwab.status())

    # ------------------------------ monitor ------------------------------- #
    @app.get("/api/monitor")
    def monitor_status(_: str = Depends(require_session)):
        cfg = monitor.load_config()
        state = monitor.load_state()
        return _json(monitor.status(cfg, state))

    @app.post("/api/monitor/config")
    def monitor_config_set(request: Request,
                                 payload: dict = Body(...),
                                 _: str = Depends(require_session)):
        cfg = monitor.load_config()
        if "symbols" in payload:
            syms = payload["symbols"]
            if isinstance(syms, str):
                syms = [s for s in re.split(r"[,\s]+", syms) if s]
            if not isinstance(syms, list) or not syms:
                return _err("symbols must be a non-empty list or comma string")
            clean = [re.sub(r"[^A-Za-z0-9.\-]", "", str(s)).upper() for s in syms]
            if any(not s for s in clean) or len(clean) > 25:
                return _err("invalid symbols (max 25)")
            cfg.symbols = clean
        if "refresh_minutes" in payload:
            try:
                rm = int(payload["refresh_minutes"])
            except (TypeError, ValueError):
                return _err("refresh_minutes must be an integer")
            if not 1 <= rm <= 240:
                return _err("refresh_minutes must be between 1 and 240")
            cfg.refresh_minutes = rm
        if "market_hours_only" in payload:
            cfg.market_hours_only = bool(payload["market_hours_only"])
        monitor.save_config(cfg)
        return _json(monitor.status(cfg, monitor.load_state()))

    # ------------------------------- chart -------------------------------- #
    @app.get("/api/chart/{symbol}")
    def chart(symbol: str,
                    timeframe: str = Query("1d"),
                    period: str = Query("1y"),
                    overlays: str = Query("sma20,sma50,bb"),
                    panes: str = Query("volume,rsi,macd"),
                    _: str = Depends(require_session)):
        sym = _symbol(symbol)
        hist = _history(sym, timeframe, period, chart=True)
        df = hist["df"]
        about = {k: hist["meta"].get(k) for k in ("source_label", "adjustment", "session")}
        if hist.get("fallback"):
            about["fallback"] = hist["fallback"]
        pane_list = [p for p in panes.split(",") if p]
        fig = charts.build_chart(
            df,
            meta={**about, "symbol": sym, "timeframe": timeframe, "period": period,
                  "source": hist.get("source"),
                  "fetched_at_utc": hist.get("fetched_at_utc")},
            overlays=[o for o in overlays.split(",") if o],
            panes=pane_list,
            volume="volume" in pane_list,       # the Volume chip, not a pane row
        )
        figure = fig.to_dict()
        figure["meta"] = {**about, "symbol": sym, "timeframe": timeframe, "period": period,
                          "bars": int(len(df)), "source": hist.get("source"),
                          "fetched_at_utc": hist.get("fetched_at_utc")}
        return _json(figure)

    # -------------------------- technical analysis ------------------------ #
    @app.get("/api/analyze/{symbol}")
    def analyze(symbol: str,
                      timeframe: str = Query("1d"),
                      period: str = Query("1y"),
                      _: str = Depends(require_session)):
        sym = _symbol(symbol)
        hist = _history(sym, timeframe, period)
        df = hist["df"]
        summary = analysis.technical_summary(df)
        levels = analysis.find_support_resistance(df) or []
        support = [{"price": lv.get("price"), "strength": lv.get("touches")}
                   for lv in levels if lv.get("kind") == "support"]
        resistance = [{"price": lv.get("price"), "strength": lv.get("touches")}
                      for lv in levels if lv.get("kind") == "resistance"]
        close = df["close"]
        divergences = {}
        try:
            divergences["rsi"] = analysis.detect_divergence(close, df["rsi_14"], name="rsi")
            divergences["macd_histogram"] = analysis.detect_divergence(
                close, df["macd_histogram"], name="macd_histogram")
        except Exception:
            divergences = {"rsi": [], "macd_histogram": []}
        pats = analysis_patterns_summarize(df)
        last_idx = df.index[-1]
        return _json({
            "meta": {"symbol": sym, "timeframe": timeframe, "period": period,
                     "bars": int(len(df)), "source": hist.get("source"),
                     "as_of_utc": hist.get("fetched_at_utc"),
                     "last_bar": last_idx.isoformat() if hasattr(last_idx, "isoformat") else str(last_idx)},
            "summary": summary,
            "support": support,
            "resistance": resistance,
            "divergences": divergences,
            "patterns": pats,
        })

    # ------------------------------ scenarios ----------------------------- #
    @app.get("/api/scenarios/{symbol}")
    def scenario_route(symbol: str,
                             timeframe: str = Query("1d"),
                             period: str = Query("1y"),
                             _: str = Depends(require_session)):
        sym = _symbol(symbol)
        hist = _history(sym, timeframe, period)
        try:
            payload = scenarios.build_scenarios(hist["df"], symbol=sym,
                                                timeframe=timeframe, period=period)
        except ValueError as exc:
            return _err(str(exc), status=422)
        return _json(payload)

    # --------------------------- v0.3 technical analysis -------------------- #
    @app.get("/api/ta/{symbol}")
    def ta_route(symbol: str,
                 timeframes: str = Query("15m,1h,1d,1wk"),
                 lookback: int = Query(260, ge=2, le=2000),
                 validate: bool = Query(False),
                 benchmarks: bool = Query(True),
                 _: str = Depends(require_session)):
        """Full v0.3 technical package (frozen contract §E).

        Provider-budgeted (not a cheap path): one call may fan out to several
        timeframes plus benchmarks. Response = ``ta.technical_package``
        payload, degrading block by block with ``errors`` recorded.
        """
        sym = _symbol(symbol)
        tfs = tuple(t.strip() for t in timeframes.split(",") if t.strip())
        if not tfs:
            return _err("timeframes must be a non-empty comma-separated list")
        bad = [t for t in tfs if t not in config.TIMEFRAMES]
        if bad:
            return _err(f"unknown timeframes {bad}; allowed: {sorted(config.TIMEFRAMES)}")
        try:
            payload = ta.technical_package(sym, timeframes=tfs,
                                           lookback=lookback,
                                           benchmarks=benchmarks,
                                           validate=validate)
        except ValueError as exc:
            return _err(str(exc), status=422)
        return _json(payload)

    # ------------------------------ portfolio ----------------------------- #
    @app.get("/api/portfolio")
    def portfolio_view(_: str = Depends(require_session)):
        db = PortfolioDB()
        positions = db.positions()
        syms = list(positions.keys())
        quotes = _quote_map(syms) if syms else {}
        prices = {s: float(q["last_price"]) for s, q in quotes.items()}
        pos = db.positions(prices, annualize_income=False)
        totals = db.totals()
        trades = db.trades()
        first_date = trades[0]["date"] if trades else None
        # totals() computes unpriced aggregates internally; recompute priced view
        invested = totals.get("invested")
        priced = all(p.get("market_value") is not None for p in pos.values()) if pos else True
        market_value = sum(p["market_value"] for p in pos.values()) if priced and pos else None
        unrealized = sum(p["unrealized_pnl"] for p in pos.values()) if priced and pos else None
        realized = totals.get("realized_pnl", 0.0)
        divs = totals.get("dividends_total", 0.0)
        roc = totals.get("roc_total", 0.0)
        total_return = None
        total_pnl = None  # dollars; total_return is the same over invested
        if priced and pos and invested:
            total_pnl = market_value + realized + divs + roc - invested
            total_return = total_pnl / invested
        return _json({
            "totals": {
                "invested": invested,
                "market_value": market_value,
                "unrealized_pnl": unrealized,
                "realized_pnl": realized,
                "dividends_total": divs,
                "roc_total": roc,
                "total_pnl": total_pnl,
                "total_return": total_return,
                "total_return_pct": total_return * 100.0 if total_return is not None else None,
                "first_date": first_date,
            },
            "positions": pos,
            "as_of_utc": _now_utc(),
            **_price_sources(quotes),
        })

    # -- v0.8 portfolio intelligence (read-only; contract §5.1) ----------- #
    @app.get("/api/portfolio/intelligence")
    def portfolio_intelligence_view(sections: str | None = None, lookback: str = "3y",
                                    start: str | None = None,
                                    _: str = Depends(require_session)):
        from stocklens import portfolio_intel as PI
        from stocklens import portfolio_intel_data as PID

        secs = None
        if sections is not None:
            secs = [s.strip() for s in sections.split(",") if s.strip()]
            bad = [s for s in secs if s not in PI.SECTIONS]
            if not secs or bad:
                return _err(f"sections must be a comma-separated subset of "
                            f"{list(PI.SECTIONS)}", status=422)
        if lookback not in PI.LOOKBACK_YEARS:
            return _err(f"lookback must be one of {sorted(PI.LOOKBACK_YEARS)}", status=422)
        if start is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
                return _err("start must be an ISO date (YYYY-MM-DD)", status=422)
            try:
                datetime.strptime(start, "%Y-%m-%d")
            except ValueError:
                return _err("start must be an ISO date (YYYY-MM-DD)", status=422)
        try:
            payload = PI.portfolio_intelligence(sections=secs, lookback=lookback, start=start)
        except ValueError as exc:
            return _err(str(exc), status=422)
        # held symbols from the ledger as of the payload date, whichever
        # sections were requested (review K6: never list unheld symbols)
        held = set(PortfolioDB().holdings_on(payload["as_of"]))
        ages = PID.package_cache_age_seconds()
        payload["package_cache_age_seconds"] = {s: a for s, a in sorted(ages.items())
                                                if s in held}
        return _json(payload)

    @app.get("/api/portfolio/intelligence/config")
    def portfolio_intelligence_config(_: str = Depends(require_session)):
        from stocklens import portfolio_intel as PI
        from stocklens import portfolio_intel_data as PID

        raw, _notes = PID.load_thresholds()
        thresholds, notes = PI.thresholds_from(raw)
        return _json({"thresholds": thresholds, "defaults": PI.DEFAULT_THRESHOLDS,
                      "notes": notes})

    @app.put("/api/portfolio/intelligence/config")
    def portfolio_intelligence_config_put(payload=Body(...),
                                          _: str = Depends(require_session)):
        from stocklens import portfolio_intel_data as PID

        if not isinstance(payload, dict):
            return _err("threshold config must be a JSON object", status=400)
        try:
            saved = PID.save_thresholds(payload)
        except ValueError as exc:
            return _err(str(exc), status=400)
        return _json({"ok": True, "thresholds": saved})

    @app.post("/api/portfolio/transaction")
    def portfolio_add_transaction(payload: dict = Body(...),
                                        _: str = Depends(require_session)):
        try:
            tx_id = PortfolioDB().add_transaction(
                symbol=str(payload.get("symbol") or ""),
                tx_type=str(payload.get("tx_type") or ""),
                quantity=payload.get("quantity"),
                price=payload.get("price"),
                date=payload.get("date") or None,
                fees=payload.get("fees") or 0.0,
                note=str(payload.get("note") or ""),
            )
        except ValueError as exc:
            return _err(str(exc), status=400)
        return _json({"ok": True, "transaction_id": tx_id})

    # -- transactions: list / edit / delete / audit / undo ---------------- #
    # 400 bad value, 404 unknown id, 409 the change would break a later
    # transaction (oversell) or the row changed since it was audited.
    def _tx_call(fn):
        from stocklens.portfolio import LedgerConflict, TransactionNotFound
        try:
            return _json(fn())
        except TransactionNotFound as exc:
            return _err(str(exc), status=404)
        except LedgerConflict as exc:
            return _err(str(exc), status=409)
        except ValueError as exc:
            return _err(str(exc), status=400)

    @app.get("/api/portfolio/transactions")
    def portfolio_transactions(_: str = Depends(require_session)):
        return _json({"transactions": PortfolioDB().list_transactions()})

    @app.put("/api/portfolio/transactions/{tx_id}")
    def portfolio_edit_transaction(tx_id: int, payload: dict = Body(...),
                                   _: str = Depends(require_session)):
        return _tx_call(lambda: dict(ok=True, **PortfolioDB().update_transaction(
            tx_id, payload, source="web")))

    @app.delete("/api/portfolio/transactions/{tx_id}")
    def portfolio_delete_transaction(tx_id: int, _: str = Depends(require_session)):
        return _tx_call(lambda: dict(ok=True, **PortfolioDB().delete_transaction(
            tx_id, source="web")))

    @app.get("/api/portfolio/audit")
    def portfolio_audit(limit: int = Query(20, ge=1, le=500),
                        _: str = Depends(require_session)):
        return _json({"audit": PortfolioDB().audit_log(limit=limit)})

    @app.post("/api/portfolio/audit/{audit_id}/undo")
    def portfolio_undo(audit_id: int, _: str = Depends(require_session)):
        return _tx_call(lambda: dict(ok=True, **PortfolioDB().undo(audit_id, source="web")))

    @app.post("/api/portfolio/dividend")
    def portfolio_add_dividend(payload: dict = Body(...),
                                     _: str = Depends(require_session)):
        try:
            per_share = float(payload.get("per_share") or 0)
        except (TypeError, ValueError):
            return _err("per_share must be a number")
        if not math.isfinite(per_share) or per_share < 0:
            return _err("per_share must be a finite non-negative number")
        dist_type = str(payload.get("dist_type") or "dividend")
        if dist_type not in ("dividend", "return_of_capital"):
            return _err("dist_type must be dividend|return_of_capital")
        try:
            row_id = PortfolioDB().record_dividend(
                symbol=str(payload.get("symbol") or ""),
                ex_date=str(payload.get("date") or ""),
                amount_per_share=per_share,
                dist_type=dist_type,
                source=str(payload.get("source") or ""),
            )
        except ValueError as exc:
            return _err(str(exc), status=400)
        if row_id is None:
            return _json({"ok": True, "duplicate": True,
                          "detail": "identical distribution already recorded"})
        return _json({"ok": True, "duplicate": False, "distribution_id": row_id})

    # -- import: preview (dry run) -> confirm (one audited batch) -> undo -- #
    async def _read_upload(file: UploadFile):
        if not file or not file.filename:
            raise ValueError("missing file")
        # read at most limit+1 bytes: an oversized upload is rejected before
        # the rest is buffered. Parsed in memory; never written to disk.
        raw = await file.read(5_000_001)
        if len(raw) > 5_000_000:
            raise ValueError("file too large (max 5 MB)")
        return raw

    def _import_run(raw, opening_date, commit, digest=None):
        from stocklens import portfolio_import as pim
        from stocklens.portfolio import LedgerConflict
        try:
            planned = pim.plan(raw, opening_date=opening_date or None)
        except ValueError as exc:
            return _err(str(exc), status=400)
        head = {"format": planned["format"], "format_label": planned["format_label"],
                "as_of": planned["as_of"], "unmapped": planned["unmapped"],
                "columns_hint": pim.COLUMNS_HINT}
        if planned["needs_opening_date"]:
            return _json({**head, "needs_opening_date": True, "rows": [],
                          "added": 0, "skipped": 0, "errors": 0})
        try:
            if commit:
                res = PortfolioDB().run_import(planned["ops"], commit=True,
                                               fmt=planned["format"], source="web",
                                               expect_digest=digest)
            else:   # a preview never migrates the real file
                with PortfolioDB.for_preview() as (db, _):
                    res = db.run_import(planned["ops"], commit=False, fmt=planned["format"],
                                        source="web")
        except LedgerConflict as exc:
            return _err(str(exc), status=409)
        return _json({**head, "needs_opening_date": False, "ok": True, **res})

    @app.post("/api/portfolio/import/preview")
    async def portfolio_import_preview(file: UploadFile, opening_date: str = Form(""),
                                       _: str = Depends(require_session)):
        try:
            raw = await _read_upload(file)
        except ValueError as exc:
            return _err(str(exc))
        return _import_run(raw, opening_date, commit=False)

    @app.post("/api/portfolio/import")
    async def portfolio_import(file: UploadFile, opening_date: str = Form(""),
                               digest: str = Form(""), _: str = Depends(require_session)):
        """Writes only a previewed import: ``digest`` from the preview is
        required, and the import is refused (409) if the outcome changed."""
        try:
            raw = await _read_upload(file)
        except ValueError as exc:
            return _err(str(exc))
        if not digest:
            return _err("preview the import first, then confirm it (missing preview digest)")
        return _import_run(raw, opening_date, commit=True, digest=digest)

    @app.get("/api/portfolio/import/batches")
    def portfolio_import_batches(_: str = Depends(require_session)):
        return _json({"batches": PortfolioDB().import_batches()})

    @app.post("/api/portfolio/import/batches/{batch_id}/undo")
    def portfolio_import_undo(batch_id: str, _: str = Depends(require_session)):
        return _tx_call(lambda: dict(ok=True, **PortfolioDB().undo_import(batch_id, source="web")))

    # ------------------------------ dividends ----------------------------- #
    @app.get("/api/dividends")
    def dividends_view(_: str = Depends(require_session)):
        db = PortfolioDB()
        positions = db.positions()
        syms = [s for s, p in positions.items() if (p.get("shares") or 0) > HELD_EPS]
        quotes = _quote_map(syms) if syms else {}
        prices = {s: float(q["last_price"]) for s, q in quotes.items()}
        pos = db.positions(prices)
        totals = db.totals()
        dists = db.distributions()
        return _json({
            "totals": {"dividends_total": totals.get("dividends_total"),
                       "roc_total": totals.get("roc_total")},
            "distributions": dists,
            "projected_income": _project_income(db, pos, prices),
            "price_sources": _price_sources(quotes)["price_sources"],
            "as_of_utc": _now_utc(),
            "disclaimer": ("Projected income extrapolates the latest recorded "
                           "distribution history; it is not a forecast and not "
                           "a company commitment."),
        })

    # ------------------------------ screener ------------------------------ #
    @app.get("/api/screen")
    def screen_view(symbols: str = Query(""),
                          rules: str = Query(""),
                          max_symbols: int = Query(25, ge=1, le=100),
                          _: str = Depends(require_session)):
        rule_dict = _parse_rules(rules)
        try:
            syms = [_symbol(s) for s in re.split(r"[,\s]+", symbols) if s.strip()]
        except HTTPException:
            return _err("invalid symbol in list", status=400)
        if not syms:
            syms = list(monitor.load_config().symbols)
        try:
            results = screener.screen(syms, rule_dict, max_symbols=max_symbols)
        except ValueError as exc:  # client input errors (e.g. too many symbols)
            return _err(str(exc), status=400)
        except Exception as exc:  # noqa: BLE001
            return _err(f"{type(exc).__name__}: {exc}", status=502)
        out = []
        for r in results:
            if r.error:
                passed, values = None, {}
            else:
                passed = screener._matches(r, rule_dict) if rule_dict else True
                values = {"price": r.price, "change_pct": r.change_pct,
                          "rsi14": r.rsi14, "sma20": r.sma20, "sma50": r.sma50,
                          "sma200": r.sma200, "rel_volume": r.rel_volume,
                          "atr14": r.atr14, "macd_hist": r.macd_hist,
                          "bb_percent_b": r.bb_percent_b, "above_sma50": r.above_sma50,
                          "golden_cross_recent": r.golden_cross_recent}
            out.append({"symbol": r.symbol, "passed": passed, "values": values,
                        "as_of": r.as_of, "error": r.error})
        return _json({"rules": [f"{k}:{v}" for k, v in rule_dict.items()],
                      "results": out, "as_of_utc": _now_utc()})

    # ------------------------------- options ------------------------------ #
    @app.get("/api/options/{symbol}")
    def options_view(symbol: str,
                     expiry: str = Query(None),
                     payoffs: bool = Query(True),
                     _: str = Depends(require_session)):
        """Full v0.4 options package (frozen v0.4 contract §4.2).

        Provider-budgeted (not a cheap path): up to 4 chain fetches when the
        term structure is requested. Response = ``options_intel.options_package``
        payload, degrading block by block with ``errors`` recorded.
        """
        sym = _symbol(symbol)
        try:
            payload = options_intel.options_package(sym, expiry=expiry,
                                                    include_payoffs=payoffs)
        except ValueError as exc:
            return _err(str(exc), status=422)
        except Exception as exc:  # noqa: BLE001
            return _err(f"{type(exc).__name__}: {exc}", status=502)
        return _json(payload)

    @app.get("/api/options/{symbol}/payoff")
    def options_payoff_view(symbol: str,
                            strategy: str = Query(...),
                            expiry: str = Query(None),
                            _: str = Depends(require_session)):
        """Single-strategy payoff visualization (frozen v0.4 contract §4.2).

        Read-only analysis output — no trade execution anywhere (§0.3).
        Response = {"payoff": {...}, "html_path": str|None, "symbol",
        "generated_at_utc"}; unknown strategy -> 400.
        """
        sym = _symbol(symbol)
        want = str(strategy or "").strip().lower()
        allowed = getattr(options_intel, "STANDARD_STRATEGIES", None)
        if allowed is not None and want not in allowed:
            return _err(f"unknown strategy {strategy!r}; "
                        f"allowed: {sorted(allowed)}")
        try:
            payoffs = options_intel.standard_payoffs(sym, expiry=expiry)
        except ValueError as exc:
            return _err(str(exc), status=422)
        except Exception as exc:  # noqa: BLE001
            return _err(f"{type(exc).__name__}: {exc}", status=502)
        entry = next((p for p in payoffs
                      if str(p.get("strategy", "")).lower() == want), None)
        if entry is None:
            return _err(f"payoff unavailable for strategy {want!r}",
                        status=422)
        payoff_block = entry.get("payoff")
        if not isinstance(payoff_block, dict):
            # Strategy could not be built (strikes/premiums missing) —
            # surface the reason rather than a pseudo payoff block.
            return _err(f"payoff unavailable for {want!r}: "
                        f"{entry.get('note') or 'no chain data'}",
                        status=422)
        try:
            html_path = options_intel.render_payoff_html(payoff_block, sym, origin=entry)
        except Exception:  # noqa: BLE001
            html_path = None  # rendering failure degrades, never fatal (§3.8)
        return _json({"payoff": payoff_block, "html_path": html_path,
                      "source": entry.get("source"), "data_class": entry.get("data_class"),
                      "chain_as_of_utc": entry.get("chain_as_of_utc"),
                      **({"fallback": entry["fallback"]} if entry.get("fallback") else {}),
                      "symbol": sym, "generated_at_utc": _now_utc()})

    # ----------------------------- fundamentals --------------------------- #
    @app.get("/api/fundamentals/{symbol}")
    def fundamentals(symbol: str,
                           quarterly: int = Query(1),
                           _: str = Depends(require_session)):
        sym = _symbol(symbol)
        errors: list[str] = []
        fin = data.get_financials(sym, quarterly=bool(quarterly))
        financials = {}
        for src_key, out_key, limit in (("income", "income_stmt", 8),
                                        ("balance_sheet", "balance_sheet", 6),
                                        ("cashflow", "cash_flow", 6)):
            frame = fin.get(src_key)
            financials[out_key] = _transpose_frame(frame, limit) if frame else {}
        key_metrics: dict = {}
        try:
            prof = data.get_profile(sym)
            for k in ("longName", "sector", "industry", "marketCap", "trailingPE",
                      "forwardPE", "priceToBook", "dividendYield", "payoutRatio",
                      "beta", "fullTimeEmployees", "country"):
                if prof.get(k) is not None:
                    key_metrics[k] = prof[k]
            key_metrics["profile_source"] = prof.get("source")
        except Exception as exc:
            errors.append(f"profile: {type(exc).__name__}: {exc}")
        try:
            fm = data.finnhub_metrics(sym)
            if fm:
                key_metrics["finnhub_metrics"] = fm
                key_metrics["finnhub_source"] = "finnhub"
        except Exception:
            pass
        return _json({"symbol": sym, "key_metrics": key_metrics,
                      "financials": financials, "errors": errors,
                      "as_of_utc": _now_utc(),
                      "source": fin.get("source", "yahoo")})

    # ------------------------------ sec / news ---------------------------- #
    @app.get("/api/sec/{symbol}")
    def sec_view(symbol: str,
                       limit: int = Query(10, ge=1, le=50),
                       _: str = Depends(require_session)):
        sym = _symbol(symbol)
        errors: list[str] = []
        sec.LAST_ERROR = None
        filings = sec.recent_filings(sym, count=limit)
        if filings is None:
            errors.append(sec.LAST_ERROR or f"no filings data for {sym}")
        news = []
        try:
            news = data.get_news(sym, limit=limit) or []
        except Exception as exc:
            errors.append(f"news: {type(exc).__name__}: {exc}")
        return _json({
            "filings": [{"form": f.get("form"), "date": f.get("filed"),
                         "title": (f"report period {f['report_date']}"
                                   if f.get("report_date") else None),
                         "accession": f.get("accession"),
                         "url": f.get("url")}
                        for f in (filings or [])],
            "news": [{"title": n.get("title"), "url": n.get("link"),
                      "datetime": n.get("published_utc"),
                      "source": n.get("publisher")}
                     for n in news],
            "errors": errors,
            "as_of_utc": _now_utc(),
        })

    # ------------------------- company / compare -------------------------- #
    @app.get("/api/company/{symbol}")
    def company_view(symbol: str,
                     sections: str = Query("",
                                           description="CSV subset"),
                     dcf_growth: float | None = Query(None),
                     dcf_discount: float | None = Query(None),
                     dcf_terminal: float | None = Query(None),
                     dcf_years: int | None = Query(None),
                     _: str = Depends(require_session)):
        """v0.5 company research package (contract §5).

        ValueError (bad symbol/sections) -> 422; unexpected provider/data
        failures -> 502 with a structured message (never a bare stack
        trace). Section-level degradations ride inside the package itself
        (R3/R4), so a partially degraded package is still a 200.
        """
        sym = _symbol(symbol)
        secs = tuple(s.strip() for s in sections.split(",") if s.strip())
        assumptions: dict = {}
        if dcf_growth is not None:
            assumptions["growth_rate"] = dcf_growth
        if dcf_discount is not None:
            assumptions["discount_rate"] = dcf_discount
        if dcf_terminal is not None:
            assumptions["terminal_growth"] = dcf_terminal
        if dcf_years is not None:
            assumptions["years"] = dcf_years
        try:
            pkg = company.company_package(
                sym, sections=secs or None,
                dcf_assumptions=assumptions or None)
        except ValueError as exc:
            return _err(str(exc), status=422)
        except Exception as exc:  # noqa: BLE001 - provider failure -> 502
            return _err(f"company package failed for {sym}: "
                        f"{type(exc).__name__}: {exc}", status=502)
        return _json(pkg)

    @app.get("/api/company/{symbol}/dcf")
    def company_dcf(symbol: str,
                    growth: float | None = Query(None),
                    discount: float | None = Query(None),
                    terminal: float | None = Query(None),
                    years: int | None = Query(None),
                    _: str = Depends(require_session)):
        """DCF calculator with live recompute (contract §5 frontend).

        Custom assumptions ride the frozen §3.2 scenario deltas; here the
        r <= g_t guard is a 422 input error (assumption sensitivity is the
        endpoint's purpose), while a scenario-level guard violation degrades
        only that scenario. One data bundle feeds all four DCFs.
        """
        sym = _symbol(symbol)
        overrides: dict = {}
        if growth is not None:
            overrides["growth_rate"] = growth
        if discount is not None:
            overrides["discount_rate"] = discount
        if terminal is not None:
            overrides["terminal_growth"] = terminal
        if years is not None:
            overrides["years"] = years
        try:
            overrides = valuation.validate_dcf_overrides(overrides)
        except ValueError as exc:  # bad assumption (e.g. years outside 1–20)
            return _err(str(exc), status=422)
        base = {**valuation.DCF_DEFAULTS, **overrides}
        if base["discount_rate"] <= base["terminal_growth"]:
            return _err(valuation._GUARD_MSG, status=422)
        try:
            bundle, fetch_errors = valuation._get_bundle(
                None, sym, ("info", "statements"))
        except Exception as exc:  # noqa: BLE001 - provider failure -> 502
            return _err(f"DCF data unavailable for {sym}: "
                        f"{type(exc).__name__}: {exc}", status=502)
        errors: list[str] = list(fetch_errors)
        notes: list[str] = []
        scenarios_out: dict = {}
        for name in ("bullish", "neutral", "bearish"):
            deltas = valuation.SCENARIO_DELTAS[name]
            # centred on the user's case: every override carries through
            # (years, terminal too); the frozen deltas shift from there, so
            # neutral == the base DCF (review R7)
            scen_overrides = {**overrides, **{k: base[k] + d for k, d in deltas.items()}}
            derivations = {k: f"assumption {k!r} {d:+} ({name})"
                           for k, d in deltas.items()}
            try:
                scenarios_out[name] = valuation._dcf_core(
                    sym, bundle, scen_overrides, derivations)
            except ValueError as exc:  # scenario-level guard -> degrade
                scenarios_out[name] = None
                notes.append(f"{name}: {exc}")
            except Exception as exc:  # noqa: BLE001 - degrade, never fatal
                scenarios_out[name] = None
                errors.append(f"{name}: {type(exc).__name__}: {exc}")
        errors.extend(valuation.enforce_scenario_order(scenarios_out))
        try:
            base_payload = valuation._dcf_core(sym, bundle, overrides, {})
        except Exception as exc:  # noqa: BLE001 - unexpected -> 502
            return _err(f"DCF computation failed for {sym}: "
                        f"{type(exc).__name__}: {exc}", status=502)
        return _json({
            "symbol": sym,
            "assumptions": base,
            "dcf": base_payload,
            "scenarios": scenarios_out,
            "errors": errors,
            "notes": notes,
            "generated_at_utc": _now_utc(),
        })

    @app.get("/api/company/{symbol}/historical")
    def company_historical(symbol: str,
                           years: int = Query(5),
                           _: str = Depends(require_session)):
        """Monthly trailing pe/ps/pb history with coverage (blocker #6).

        years 1–10 (else 422). Equity sources: SEC XBRL first-disclosure facts
        gated on filing date, Yahoo monthly closes; Yahoo statements fallback.
        """
        sym = _symbol(symbol)
        if not 1 <= years <= 10:
            return _err("years must be an integer 1–10", status=422)
        try:
            out = valuation.historical_valuation(sym, years=years)
        except ValueError as exc:
            return _err(str(exc), status=422)
        except Exception as exc:  # noqa: BLE001 - provider failure -> 502
            return _err(f"historical valuation failed for {sym}: "
                        f"{type(exc).__name__}: {exc}", status=502)
        return _json(out)

    @app.get("/api/compare")
    def compare_view(symbols: str = Query(...),
                     _: str = Depends(require_session)):
        """Side-by-side core comparison of 2-4 symbols (contract §5).

        Malformed tickers -> 400 (dashboard _symbol policy); wrong symbol
        count -> 422 via the composer's strict validation.
        """
        tokens = [t for t in re.split(r"[,\s]+", symbols) if t.strip()]
        for t in tokens:
            _symbol(t)  # 400 on malformed before any provider work
        try:
            out = company.compare_symbols(tokens)
        except ValueError as exc:
            return _err(str(exc), status=422)
        except Exception as exc:  # noqa: BLE001 - provider failure -> 502
            return _err(f"comparison failed: {type(exc).__name__}: {exc}",
                        status=502)
        return _json(out)

    # -------------------------------- alerts ------------------------------ #
    @app.get("/api/alerts")
    def alerts_list(_: str = Depends(require_session)):
        rows = alerts.list_alerts(active_only=False)
        return _json({"alerts": [_alert_row(r) for r in rows],
                      "as_of_utc": _now_utc()})

    @app.post("/api/alerts")
    def alerts_add(payload: dict = Body(...),
                         _: str = Depends(require_session)):
        symbol = str(payload.get("symbol") or "").strip().upper()
        condition = str(payload.get("condition") or "").strip()
        threshold = payload.get("threshold")
        note = str(payload.get("note") or "")
        # v0.3 spec form (KIND:SYM:PARAM) may carry the symbol inside the
        # condition, so a bare payload symbol is only required otherwise.
        spec_form = ":" in condition
        if not spec_form and (not symbol
                              or not re.fullmatch(r"[A-Za-z0-9.\-]{1,12}", symbol)):
            return _err("invalid symbol")
        base_kind = condition.split(":", 1)[0].strip().lower()
        known = set(alerts.CONDITIONS)
        if base_kind not in known:
            return _err(f"condition must be one of {sorted(known)} "
                        "(v0.3 spec form: KIND:SYM:PARAM)")
        if not spec_form:
            try:
                threshold = float(threshold)
            except (TypeError, ValueError):
                return _err("threshold must be a number")
        try:
            alert_id = alerts.add_alert(symbol, condition,
                                        0.0 if threshold is None else float(threshold),
                                        note)
        except ValueError as exc:
            return _err(str(exc), status=400)
        return _json({"ok": True, "id": alert_id})

    @app.delete("/api/alerts/{alert_id}")
    def alerts_delete(alert_id: int, _: str = Depends(require_session)):
        removed = alerts.delete_alert(alert_id)
        if not removed:
            return _err(f"no active alert with id {alert_id}", status=404)
        return _json({"ok": True, "removed": alert_id})

    @app.post("/api/alerts/check")
    def alerts_check(_: str = Depends(require_session)):
        try:
            fired = alerts.check_alerts()
        except Exception as exc:  # noqa: BLE001
            return _err(f"{type(exc).__name__}: {exc}", status=502)
        active = alerts.list_alerts(active_only=True)
        return _json({"fired": [_alert_row(r) for r in fired],
                      "checked": len(active), "as_of_utc": _now_utc()})

    # ------------------------------- AI analyst --------------------------- #
    @app.post("/api/ai/chat")
    def ai_chat(payload: dict = Body(...),
                      _: str = Depends(require_session)):
        message = str(payload.get("message") or "").strip()
        if not message:
            return _err("message is required")
        if len(message) > 4000:
            return _err("message too long (max 4000 chars)")
        symbol = None
        raw_symbol = str(payload.get("symbol") or "").strip()
        if raw_symbol:
            symbol = _symbol(raw_symbol)  # 400 on malformed input
        try:
            context = analyst.build_context(symbol)
        except Exception:  # noqa: BLE001 — context is best-effort
            context = {"symbol": symbol}
        try:
            result = analyst.chat(message, context)
        except analyst.AnalystError as exc:
            # AnalystError embeds the internal endpoint URL and raw OSError
            # text — log it, return a generic message to the client.
            logging.getLogger(__name__).warning("AI analyst error: %s", exc)
            return _err("AI analyst unavailable — check the Strata endpoint "
                        "configuration (details in server logs)", status=503)
        return _json({"reply": result["reply"], "model": result["model"],
                      "context_used": {k: v for k, v in context.items()
                                       if k in ("symbol", "quote", "technical_summary",
                                                "support", "resistance", "recent_headlines",
                                                "portfolio_totals", "as_of_utc")},
                      "disclaimer": analyst.DISCLAIMER})

    # --------------------------- security headers -------------------------- #
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    # ------------------------------- static ------------------------------- #
    static_dir = Path(config.STATIC_DIR)
    if not (static_dir / "index.html").exists():
        (static_dir / "index.html").write_text(
            "<!doctype html><meta charset='utf-8'><title>StockLens</title>"
            "<p style='font-family:sans-serif;padding:2rem'>Dashboard frontend "
            "not built yet — run the web/static build or check web/static/index.html.</p>")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        fav = static_dir / "favicon.ico"
        if fav.exists():
            return FileResponse(fav)
        return _err("not found", status=404)

    # The SPA references assets under /static/ (index.html + app.js messages);
    # register that mount BEFORE the catch-all so it wins prefix matching.
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static_assets")
    app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
    return app


# --------------------------------------------------------------------------- #
# Small helpers used by routes
# --------------------------------------------------------------------------- #
def analysis_patterns_summarize(df: pd.DataFrame, last_n: int = 10) -> list[dict]:
    """Recent detected candlestick patterns, newest last_n bars."""
    from stocklens import patterns
    try:
        detected = patterns.detect_patterns(df)
        return patterns.summarize(detected, last_n=last_n)
    except Exception:
        return []


def _looks_like_period(key) -> bool:
    """True for date-like statement column keys such as '2026-09-30 00:00:00'."""
    s = str(key)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            datetime.strptime(s, fmt)
            return True
        except ValueError:
            continue
    return False


def _transpose_frame(frame, limit_periods: int = 8) -> dict:
    """Normalize financial statements to ``{period: {field: value}}``.

    yfinance frames carry fields as index and periods as columns, so
    ``to_dict()`` already yields ``{period: {field: value}}`` — keep that
    shape and trim to the newest ``limit_periods`` (yfinance orders columns
    newest-first). Inputs of the opposite shape ``{field: {period: value}}``
    are transposed. The SPA's statement renderer treats outer keys as
    periods, so this normalization is what the frontend contract requires.
    """
    if not isinstance(frame, dict) or not frame:
        return {}
    first_key = next(iter(frame))
    if _looks_like_period(first_key) and isinstance(frame[first_key], dict):
        periods = list(frame.keys())[:limit_periods]
        return {p: frame[p] for p in periods}
    # {field: {period: value}} -> {period: {field: value}}
    periods: list[str] = []
    for row in frame.values():
        if isinstance(row, dict):
            for p in row.keys():
                if p not in periods:
                    periods.append(p)
    periods = periods[:limit_periods]
    return {p: {field: (row or {}).get(p) for field, row in frame.items()}
            for p in periods}


def _alert_row(r: dict) -> dict:
    return {
        "id": r.get("id"),
        "symbol": r.get("symbol"),
        "condition": r.get("condition"),
        "threshold": r.get("threshold"),
        "param": r.get("param") or "",
        "active": bool(r.get("active")),
        "note": r.get("note"),
        "created_at": r.get("created_utc"),
        "last_triggered": r.get("last_triggered_utc"),
        "last_value": r.get("last_value"),
        "trigger_count": r.get("trigger_count"),
    }