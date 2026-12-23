"""Command-line interface for the stocklens engine.

Usage: ~/stock-analyst/.venv/bin/python -m stocklens <command> [args]

Read-only with respect to markets (no trading). Writes only to its own
data/charts/reports directories and the local SQLite databases.
"""
from __future__ import annotations

import argparse
import json
import sys


def _out(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_quote(args) -> int:
    from . import data as D

    from . import schwab, schwab_data

    out: dict = {"yahoo": None, "finnhub": None, "errors": []}
    if schwab.configured():
        found, reasons = schwab_data.quotes([args.symbol])
        out = {"schwab": next(iter(found.values()), None), **out}
        out["errors"] += [f"schwab: {schwab.MESSAGES[code]}" for code in reasons.values()]
    try:
        out["yahoo"] = D.get_quote(args.symbol)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"yahoo: {exc}")
    from .config import finnhub_available

    if finnhub_available():
        out["finnhub"] = D.finnhub_quote(args.symbol)
    else:
        out["errors"].append("finnhub: no API key configured (set STOCKLENS_FINNHUB_KEY or ~/.config/stock-analyst/credentials.json)")
    _out(out)
    return 0 if out["yahoo"] or out.get("schwab") else 1


def cmd_analyze(args) -> int:
    from . import data as D
    from .analysis import find_support_resistance, technical_summary
    from .indicators import rsi
    from .patterns import summarize

    hist = D.fetch_history(args.symbol, args.timeframe, args.period)
    df, meta = hist["df"], hist["meta"]
    summary = technical_summary(df)
    levels = find_support_resistance(df)
    patterns = summarize(df, last_n=args.recent)
    last_rsi = rsi(df["close"], 14).iloc[-1]
    from .analysis import detect_divergence
    from .indicators import macd as _macd

    _mh = _macd(df["close"])["histogram"]
    divergences = {
        "rsi": detect_divergence(df["close"], rsi(df["close"], 14), name="rsi"),
        "macd_histogram": detect_divergence(df["close"], _mh, name="macd_histogram"),
    }
    result = {
        "meta": meta,
        "summary": summary,
        "divergences": divergences,
        "rsi14_last": None if last_rsi != last_rsi else round(float(last_rsi), 2),
        "support_resistance": levels,
        "recent_patterns": patterns,
        "last_bar": {
            "date": df.index[-1].isoformat(),
            "open": round(float(df["open"].iloc[-1]), 4),
            "high": round(float(df["high"].iloc[-1]), 4),
            "low": round(float(df["low"].iloc[-1]), 4),
            "close": round(float(df["close"].iloc[-1]), 4),
            "volume": int(df["volume"].iloc[-1]),
        },
        "source": hist["source"],
        "fetched_at_utc": hist["fetched_at_utc"],
        "note": "Deterministic analysis of fetched data. No predictions.",
    }
    _out(result)
    return 0


def cmd_chart(args) -> int:
    from . import data as D
    from .charts import build_chart, save_chart

    hist = D.fetch_chart_history(args.symbol, args.timeframe, args.period)
    fig = build_chart(
        hist["df"], hist["meta"],
        overlays=tuple(args.overlays.split(",")) if args.overlays else ("sma20", "sma50", "sma200", "bb", "vwap"),
        panes=tuple(args.panes.split(",")) if args.panes else ("rsi", "macd", "stoch"),
    )
    path = save_chart(fig, args.symbol, args.timeframe)
    _out({"chart_html": path, "symbol": args.symbol, "timeframe": args.timeframe,
          "source": hist["source"], "session": hist["meta"]["session"],
          **({"fallback": hist["fallback"]} if hist.get("fallback") else {})})
    return 0


def cmd_news(args) -> int:
    from . import data as D

    news = D.get_news(args.symbol, limit=args.limit)
    if not news:
        _out({"news": [], "note": "No Yahoo news available for this symbol."})
        return 0
    _out({"symbol": args.symbol, "source": "yahoo", "news": news})
    return 0


def cmd_earnings(args) -> int:
    from . import data as D

    out = D.get_earnings(args.symbol)
    if not any(k for k in out if k not in ("symbol", "source")):
        out["note"] = "No earnings data available from Yahoo for this symbol."
    _out(out)
    return 0


def cmd_financials(args) -> int:
    from . import data as D

    out = D.get_financials(args.symbol, quarterly=args.quarterly)
    if len(out) <= 3:
        out["note"] = "No financial statements available from Yahoo for this symbol."
    _out(out)
    return 0


def cmd_filings(args) -> int:
    from . import sec

    out = sec.recent_filings(args.symbol, form=args.form, count=args.limit)
    if out is None:
        detail = f" Underlying error: {sec.LAST_ERROR}" if sec.LAST_ERROR else ""
        _out({"error": f"SEC EDGAR has no filings data for '{args.symbol}' (unknown ticker or fetch failure).{detail}"})
        return 1
    _out({"symbol": args.symbol, "source": "sec_edgar", "filings": out})
    return 0


def cmd_facts(args) -> int:
    from . import sec

    out = sec.company_facts(args.symbol)
    if out is None:
        detail = f" Underlying error: {sec.LAST_ERROR}" if sec.LAST_ERROR else ""
        _out({"error": f"No SEC company facts available for '{args.symbol}'.{detail}"})
        return 1
    _out(out)
    return 0


def _portfolio_change(db, args) -> int:
    """edit / delete / undo / history. Every change is audited (source
    "cli"); errors print {"error": ...} and exit 1; usage errors exit 2."""
    from .portfolio import LedgerConflict, TransactionNotFound

    def need(flag, value):
        if value is None:
            print(f"error: portfolio {args.portfolio_cmd} needs {flag}", file=sys.stderr)
            return True
        return False

    try:
        if args.portfolio_cmd == "history":
            _out({"audit": db.audit_log(limit=args.limit or 50, tx_id=args.id)})
            return 0
        if args.portfolio_cmd == "undo":
            if need("--audit-id N", args.audit_id):
                return 2
            _out(dict(ok=True, **db.undo(args.audit_id, source="cli")))
            return 0
        if need("--id N", args.id):
            return 2
        if args.portfolio_cmd == "delete":
            if not args.yes:
                # no prompt (non-interactive callers): show the row and stop
                _out({"ok": False, "would_delete": db.get_transaction(args.id),
                      "hint": "re-run with --yes to delete (undo via 'portfolio undo')"})
                return 2
            _out(dict(ok=True, **db.delete_transaction(args.id, source="cli")))
            return 0
        changes = {k: getattr(args, k) for k in
                   ("date", "symbol", "tx_type", "quantity", "price", "fees", "note")}
        _out(dict(ok=True, **db.update_transaction(args.id, changes, source="cli")))
        return 0
    except (TransactionNotFound, LedgerConflict, ValueError) as exc:
        _out({"ok": False, "error": str(exc)})
        return 1


def _portfolio_intel(db, args) -> int:
    """v0.8 `portfolio intel` (read-only report) and `portfolio intel-config`
    (show; --set writes the threshold file — owner only). Usage errors exit 2."""
    from . import portfolio_intel as PI
    from . import portfolio_intel_data as PID

    if args.portfolio_cmd == "intel":
        from .portfolio_intel_text import render

        secs = None
        if args.sections is not None:
            secs = [s.strip() for s in args.sections.split(",") if s.strip()]
        try:
            payload = PI.portfolio_intelligence(db, sections=secs, lookback=args.lookback,
                                                start=args.start)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            _out(payload)
        else:
            print(render(payload), end="")
        return 0
    if args.set_values:
        changes = {}
        for item in args.set_values:
            key, sep, value = item.partition("=")
            try:
                if not sep:
                    raise ValueError
                changes[key.strip()] = float(value)
            except ValueError:
                print(f"error: --set expects KEY=NUMBER, got {item!r}", file=sys.stderr)
                return 2
        try:
            saved = PID.save_thresholds(changes)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        _out({"ok": True, "thresholds": saved, "file": str(PID.config_path())})
        return 0
    raw, _ = PID.load_thresholds()
    thresholds, notes = PI.thresholds_from(raw)
    _out({"thresholds": thresholds, "defaults": PI.DEFAULT_THRESHOLDS, "notes": notes,
          "file": str(PID.config_path())})
    return 0


def cmd_portfolio(args) -> int:
    from .portfolio import PortfolioDB

    if args.portfolio_cmd == "import" and args.dry_run:
        # a dry run never migrates the real file: with a migration pending it
        # previews on a temporary migrated copy
        with PortfolioDB.for_preview(args.db) as (db, migrated_copy):
            return _cmd_portfolio(args, db, migrated_copy)
    return _cmd_portfolio(args, PortfolioDB(args.db), False)


def _cmd_portfolio(args, db, migrated_copy: bool) -> int:
    if args.portfolio_cmd in ("intel", "intel-config"):
        return _portfolio_intel(db, args)
    if args.portfolio_cmd == "add":
        tx_id = db.add_transaction(
            args.symbol, args.tx_type,
            quantity=args.quantity, price=args.price, amount=args.amount,
            date=args.date, fees=args.fees or 0.0, note=args.note or "",
        )
        _out({"ok": True, "transaction_id": tx_id})
        return 0
    if args.portfolio_cmd == "dividend":
        per_share = args.per_share if args.per_share is not None else args.amount
        if not args.symbol or args.date is None or per_share is None:
            print("error: portfolio dividend needs --symbol, --date and --per-share", file=sys.stderr)
            return 2
        dist_id = db.record_dividend(
            args.symbol, ex_date=args.date, amount_per_share=per_share,
            dist_type=args.dist_type or "dividend",
            source=args.source or "manual",
        )
        _out({"ok": True, "distribution_id": dist_id, "duplicate": dist_id is None})
        return 0
    if args.portfolio_cmd == "list":
        # newest first, with ids for edit / delete
        _out({"transactions": db.list_transactions(args.symbol)})
        return 0
    if args.portfolio_cmd in ("edit", "delete", "undo", "history"):
        return _portfolio_change(db, args)
    if args.portfolio_cmd == "positions":
        price_map, sources = None, {}
        if args.prices:
            from . import data as D

            quotes = D.market_quotes([s.strip().upper() for s in args.prices.split(",")])
            price_map = {s: q.get("last_price") if isinstance(q, dict) else None for s, q in quotes.items()}
            sources = {"price_sources": {s: D.quote_origin(q) + D.fallback_text(q)
                                         for s, q in quotes.items() if isinstance(q, dict)}}
        _out({"positions": db.positions(price_map), "totals": db.totals(), **sources})
        return 0
    if args.portfolio_cmd == "dividends":
        _out({"dividends": db.dividends(args.symbol), "distributions": db.distribution_history(args.symbol) if args.symbol else []})
        return 0
    if args.portfolio_cmd == "import":
        if not args.file:
            print("error: portfolio import needs --file CSV_PATH", file=sys.stderr)
            return 2
        from pathlib import Path

        from . import portfolio_import as pim
        try:
            planned = pim.plan(Path(args.file).read_bytes(), opening_date=args.opening_date)
        except (OSError, ValueError) as exc:
            _out({"ok": False, "error": str(exc)})
            return 1
        if planned["needs_opening_date"]:
            _out({"ok": False, "format": planned["format_label"], "as_of": planned["as_of"],
                  "error": "a Schwab Positions export needs --opening-date YYYY-MM-DD "
                           f"(the export is as of {planned['as_of'] or 'unknown'})"})
            return 2
        from .portfolio import LedgerConflict, TransactionNotFound
        try:
            res = db.run_import(planned["ops"], commit=not args.dry_run, fmt=planned["format"],
                                source="cli", replaces=args.replaces)
        except (TransactionNotFound, LedgerConflict, ValueError) as exc:
            _out({"ok": False, "error": str(exc)})
            return 1
        _out({"ok": res["added"] > 0, "dry_run": bool(args.dry_run),
              "format": planned["format_label"], "batch_id": res["batch_id"],
              "replaces": res["replaces"], "replaced_removed": res["replaced_removed"],
              "added": res["added"], "skipped": res["skipped"], "errors": res["errors"],
              "unmapped": planned["unmapped"], "rows": res["rows"],
              **({"note": "a schema migration is pending: this preview ran on a temporary "
                          "migrated copy; the real database was not changed"}
                 if migrated_copy else {})})
        return 0 if res["added"] > 0 or args.dry_run else 1
    if args.portfolio_cmd == "imports":
        _out({"batches": db.import_batches(limit=args.limit or 20)})
        return 0
    if args.portfolio_cmd == "undo-import":
        from .portfolio import LedgerConflict, TransactionNotFound
        if not args.batch_id:
            print("error: portfolio undo-import needs --batch-id ID", file=sys.stderr)
            return 2
        try:
            _out(dict(ok=True, **db.undo_import(args.batch_id, source="cli")))
            return 0
        except (TransactionNotFound, LedgerConflict, ValueError) as exc:
            _out({"ok": False, "error": str(exc)})
            return 1
    _out({"error": f"unknown portfolio command '{args.portfolio_cmd}'"})
    return 2


def cmd_dashboard(args) -> int:
    """Dashboard management: set-password / status / serve."""
    import os

    from . import config as C
    from .web import auth as webauth

    if args.dashboard_cmd == "set-password":
        if args.password_stdin:
            password = sys.stdin.read().strip()
        elif args.password_env:
            password = os.environ.get(args.password_env)
            if not password:
                print(f"error: environment variable {args.password_env} is not set",
                      file=sys.stderr)
                return 2
        else:
            import getpass

            password = getpass.getpass("New dashboard password (min 8 chars): ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                print("error: passwords do not match", file=sys.stderr)
                return 2
        try:
            webauth.set_password(password)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        _out({"ok": True, "config_file": str(C.DASHBOARD_CONFIG_FILE)})
        return 0
    if args.dashboard_cmd == "status":
        cfg = webauth.load_dashboard_config()
        strata = cfg.get("strata", {}) or {}
        _out({
            "host": getattr(C, "DASHBOARD_HOST", "127.0.0.1"),
            "port": getattr(C, "DASHBOARD_PORT", 8730),
            "password_configured": bool((cfg.get("password") or {}).get("hash")),
            "config_file": str(C.DASHBOARD_CONFIG_FILE),
            "strata_base_url": strata.get("base_url", "(default: local Strata endpoint)"),
            "strata_model": strata.get("model", "(default)"),
        })
        return 0
    if args.dashboard_cmd == "serve":
        import uvicorn

        from . import config as C
        from .web.app import create_app

        host = args.host or getattr(C, "DASHBOARD_HOST", "127.0.0.1")
        port = args.port or getattr(C, "DASHBOARD_PORT", 8730)
        print(f"StockLens dashboard: http://{host}:{port}  (Ctrl-C to stop)", flush=True)
        uvicorn.run(create_app(), host=host, port=port, log_level="info")
        return 0
    _out({"error": f"unknown dashboard command '{args.dashboard_cmd}'"})
    return 2


def cmd_monitor(args) -> int:
    """Market-hours monitor: status / once / run."""
    from . import monitor as M

    if args.monitor_cmd == "status":
        _out(M.status())
        return 0
    if args.monitor_cmd == "once":
        cfg = M.load_config()
        state = M.load_state()
        result = M.refresh_once(cfg, state, limiter=M.RateLimiter())
        _out({"refreshed": result.get("refreshed", result), "symbols": cfg.symbols})
        return 0
    if args.monitor_cmd == "run":
        M.run_forever()
        return 0
    _out({"error": f"unknown monitor command '{args.monitor_cmd}'"})
    return 2


def cmd_screen(args) -> int:
    from .screener import screen

    symbols = args.symbols.split(",") if args.symbols else []
    if not symbols and args.watchlist_file:
        symbols = [s.strip() for s in open(args.watchlist_file).read().split() if s.strip() and not s.startswith("#")]
    if not symbols:
        print("error: provide --symbols TICK1,TICK2,... or --watchlist-file FILE", file=sys.stderr)
        return 2
    rules = {}
    for rule in args.rule or []:
        if ":" not in rule:
            print(f"error: bad rule '{rule}' (expected key:value)", file=sys.stderr)
            return 2
        k, v = rule.split(":", 1)
        try:
            rules[k.strip()] = float(v)
        except ValueError:
            rules[k.strip()] = v.strip().lower() in ("1", "true", "yes")
    results = screen(symbols, rules)
    _out({
        "screened": len(symbols),
        "matched": len(results),
        "rules": rules,
        "results": [r.__dict__ for r in results],
        "source_note": "Daily OHLCV via Yahoo Finance; indicators computed locally.",
    })
    return 0


def cmd_backtest(args) -> int:
    from . import data as D
    from . import backtest as B

    hist = D.fetch_history(args.symbol, "1d", args.period)
    res = B.run_backtest(
        hist["df"], strategy=args.strategy, symbol=args.symbol,
        fast=args.fast, slow=args.slow,
        buy_threshold=args.buy, sell_threshold=args.sell,
        commission_bps=(B.DEFAULT_COMMISSION_BPS if args.commission_bps is None
                        else args.commission_bps),
        slippage_bps=(B.DEFAULT_SLIPPAGE_BPS if args.slippage_bps is None
                      else args.slippage_bps),
    )
    d = res.__dict__.copy()
    d.pop("equity_curve", None)
    _out(d)
    return 0


def cmd_ta(args) -> int:
    """v0.3 technical analysis package (frozen contract §E).

    Default output is a compact human summary; --json emits the full
    ``ta.technical_package`` payload. Degrades block by block, never
    fabricates: unusable inputs land in ``errors``/``notes``.
    """
    from . import config as C
    from . import ta

    if args.timeframes:
        tfs = tuple(t.strip() for t in args.timeframes.split(",") if t.strip())
    else:
        tfs = ta.DEFAULT_TIMEFRAMES
    bad = [t for t in tfs if t not in C.TIMEFRAMES]
    if bad:
        print(f"error: unknown timeframes {bad}; allowed: {sorted(C.TIMEFRAMES)}",
              file=sys.stderr)
        return 2
    try:
        payload = ta.technical_package(
            args.symbol,
            timeframes=tfs,
            lookback=args.lookback,
            benchmarks=not args.no_benchmarks,
            validate=args.validate,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _out(payload)
        return 0

    # compact human summary
    score = payload.get("primary", {}).get("score", {})
    print(f"{payload['symbol']} — technical package ({payload['generated_at_utc']})")
    if score.get("score") is not None:
        print(f"score: {score['score']}/100 ({score.get('classification')})"
              f" — measured {score.get('measured')}, hypothetical {score.get('hypothetical')}")
    else:
        print(f"score: unavailable ({score.get('note', 'no data')})")
    regime = payload.get("regime") or {}
    if regime.get("regime"):
        print(f"regime: {regime['regime']} — {regime.get('label', '')}")
    levels = payload.get("primary", {}).get("levels", {})
    for name, side in (("resistance", levels.get("resistance")),
                       ("support", levels.get("support"))):
        if side:
            print(f"nearest {name}: {side.get('price')} ({side.get('strength', '')})")
    breakouts = payload.get("primary", {}).get("breakouts", [])
    if breakouts:
        latest = breakouts[-1]
        print(f"latest breakout: {latest.get('type')} @ {latest.get('price')}"
              f" on {latest.get('ts', '?')[:10]} (volume confirmed: {latest.get('volume_confirmed')})")
    if payload.get("errors"):
        print(f"errors ({len(payload['errors'])}): " + "; ".join(payload["errors"][:5]))
    if payload.get("notes"):
        for note in payload["notes"][:5]:
            print(f"note: {note}")
    return 0


def cmd_options(args) -> int:
    """v0.4 options intelligence (frozen v0.4 contract §4.3).

    Forms:
      stocklens options SYMBOL [--expiry E] [--no-payoffs] [--json]
      stocklens options payoff SYMBOL --strategy NAME [--expiry E]
      stocklens options calendar SYMBOL

    Read-only analysis — no trade execution anywhere (contract §0.3).
    Exit 0 success, 2 invalid input/symbol, 1 unexpected failure.
    """
    from . import options_intel

    toks = list(args.options_args)
    mode = "package"
    if toks and toks[0] in ("payoff", "calendar"):
        mode, toks = toks[0], toks[1:]

    # Manual token parse: the direct form must keep working while `payoff`
    # and `calendar` act as subcommand words (argparse choices would reject
    # a bare symbol). Same manual-validation convention as cmd_ta.
    symbol = None
    expiry = None
    strategy = None
    no_payoffs = False
    as_json = False
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "--expiry" and i + 1 < len(toks):
            expiry = toks[i + 1]
            i += 2
            continue
        if t == "--strategy" and i + 1 < len(toks):
            strategy = toks[i + 1]
            i += 2
            continue
        if t == "--no-payoffs":
            no_payoffs = True
            i += 1
            continue
        if t == "--json":
            as_json = True
            i += 1
            continue
        if t.startswith("--"):
            print(f"error: unknown option {t}", file=sys.stderr)
            return 2
        if symbol is None:
            symbol = t
            i += 1
            continue
        print(f"error: unexpected argument {t!r}", file=sys.stderr)
        return 2
    if not symbol:
        print("error: options needs a symbol "
              "(options SYMBOL | options payoff SYMBOL --strategy NAME | "
              "options calendar SYMBOL)", file=sys.stderr)
        return 2

    if mode == "package":
        try:
            payload = options_intel.options_package(
                symbol, expiry=expiry, include_payoffs=not no_payoffs)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if as_json:
            _out(payload)
            return 0
        # Compact human summary (contract §4.3).
        print(f"{payload.get('symbol')} — options package "
              f"({payload.get('generated_at_utc')}) "
              f"[{payload.get('data_class')} · {payload.get('source')}]")
        spot = payload.get("spot")
        print(f"spot: {spot if spot is not None else 'n/a'}")
        print(f"selected expiry: {payload.get('selected_expiry') or 'n/a'}")
        analysis = payload.get("analysis") or {}
        put_call = analysis.get("put_call") or {}
        pcr_v = put_call.get("pcr_volume")
        pcr_oi = put_call.get("pcr_oi")
        print(f"PCR volume: {pcr_v if pcr_v is not None else 'n/a'} | "
              f"PCR OI: {pcr_oi if pcr_oi is not None else 'n/a'}")
        em = analysis.get("expected_move") or {}
        em_pct = em.get("pct_of_spot")
        iv = em.get("iv_method_spot")
        iv_pct = f"{float(iv) * 100:.1f}%" if isinstance(iv, (int, float)) else "n/a"
        # pct_of_spot is a fraction (straddle/spot) — scale to percent for display.
        em_disp = f"±{em_pct * 100:.2f}%" if isinstance(em_pct, (int, float)) else "n/a"
        print(f"expected move: {em_disp} "
              f"(ATM IV {iv_pct}, {em.get('days_to_expiry', '?')}d)")
        mp = analysis.get("max_pain") or {}
        print(f"max pain: {mp.get('strike') if mp.get('strike') is not None else 'n/a'}"
              + (f" ({mp.get('note')})" if mp.get("strike") is None and mp.get("note") else ""))
        liq = analysis.get("liquidity") or {}
        print(f"liquidity: {liq.get('score') if liq.get('score') is not None else 'n/a'}"
              f" ({liq.get('grade') or 'unrated'})")
        uoa = analysis.get("unusual_activity") or {}
        events = uoa.get("events") or []
        print(f"unusual activity: {len(events)} event(s)"
              + (f" — {uoa.get('note')}" if not events and uoa.get("note") else ""))
        for err in (payload.get("errors") or [])[:5]:
            print(f"error: {err}")
        return 0

    if mode == "calendar":
        try:
            cal = options_intel.expiration_calendar(symbol)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if as_json:
            _out(cal)
            return 0
        print(f"{symbol} — expiration calendar "
              f"({len(cal.get('expirations') or [])} expiry(ies), "
              f"source: {cal.get('source', 'yahoo')})")
        for e in cal.get("expirations") or []:
            cadence = e.get("cadence") or ""
            dte = e.get("dte", "?")
            print(f"  {e.get('expiry')}  DTE {str(dte):>3}  {cadence}")
        return 0

    # mode == "payoff"
    if not strategy:
        print("error: options payoff needs --strategy NAME", file=sys.stderr)
        return 2
    try:
        payoffs = options_intel.standard_payoffs(symbol, expiry=expiry)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    entry = next((p for p in payoffs
                  if str(p.get("strategy", "")).lower()
                  == strategy.strip().lower()), None)
    if entry is None:
        allowed = sorted(getattr(options_intel, "STANDARD_STRATEGIES", []) or
                         [p.get("strategy") for p in payoffs])
        print(f"error: unknown strategy {strategy!r}; allowed: {allowed}",
              file=sys.stderr)
        return 2
    payoff_block = entry.get("payoff")
    if not isinstance(payoff_block, dict):
        print(f"error: payoff unavailable for {strategy.strip().lower()}: "
              f"{entry.get('note') or 'no chain data'}", file=sys.stderr)
        return 2
    try:
        html_path = options_intel.render_payoff_html(payoff_block, symbol, origin=entry)
    except Exception:  # noqa: BLE001
        html_path = None
    if as_json:
        _out({"payoff": payoff_block, "html_path": html_path,
              "symbol": symbol, "source": entry.get("source"),
              **({"fallback": entry["fallback"]} if entry.get("fallback") else {}),
              "generated_at_utc": payload_now()})
        return 0
    print(f"{symbol} — {entry.get('strategy', strategy)} payoff "
          f"(analysis only — no trade execution)")
    print(f"max profit: {payoff_block.get('max_profit') if payoff_block.get('max_profit') is not None else 'unbounded/unknown'} | "
          f"max loss: {payoff_block.get('max_loss') if payoff_block.get('max_loss') is not None else 'unknown'}")
    bes = payoff_block.get("breakevens") or []
    print(f"breakevens: {', '.join(str(b) for b in bes) if bes else 'none'}")
    if payoff_block.get("premium_missing"):
        print("warning: premium data missing — payoff not computed "
              "(see note)")
    if payoff_block.get("note"):
        print(f"note: {payoff_block['note']}")
    if entry.get("source"):
        from .data import fallback_text

        print(f"chain: {entry['source']} ({entry.get('data_class')}), {entry.get('chain_as_of_utc')}"
              f"{fallback_text(entry)}")
    if html_path:
        print(f"chart: {html_path}")
    return 0


def payload_now() -> str:
    """UTC timestamp helper for CLI payloads (kept tiny to avoid imports
    at module scope)."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def cmd_schwab(args) -> int:
    from . import schwab_cli

    return schwab_cli.run(args.schwab_cmd)


def cmd_alert(args) -> int:
    from . import alerts as A

    if args.alert_cmd == "add":
        if not args.condition:
            print("error: alert add needs --condition (e.g. price_above or "
                  "score_above:SYM:N)", file=sys.stderr)
            return 2
        try:
            aid = A.add_alert(args.symbol or "", args.condition,
                              args.threshold if args.threshold is not None else 0.0,
                              args.note or "")
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        _out({"ok": True, "alert_id": aid})
        return 0
    if args.alert_cmd == "list":
        _out({"alerts": A.list_alerts(active_only=not args.all)})
        return 0
    if args.alert_cmd == "remove":
        _out({"ok": A.delete_alert(args.id)})
        return 0
    if args.alert_cmd == "check":
        fired = A.check_alerts()
        _out({"fired": fired, "checked_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()})
        return 0 if not fired else 3  # exit 3 = alerts fired (useful for cron)
    if args.alert_cmd == "history":
        _out({"events": A.alert_history(args.id)})
        return 0
    print("error: alert command must be add|list|remove|check|history", file=sys.stderr)
    return 2


def cmd_report(args) -> int:
    from .report import build_report

    symbols = args.symbols.split(",") if args.symbols else None
    md, path = build_report(symbols=symbols, include_portfolio=not args.no_portfolio, news_per_symbol=args.news)
    if args.json:
        _out({"report_path": path, "markdown": md})
    else:
        print(md)
        if path:
            print(f"\n[saved to {path}]", file=sys.stderr)
    return 0


def _fmt_scalar(v) -> str:
    """Best-effort scalar formatting for the human report (never raises)."""
    if v is None:
        return "n/a"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    return str(v)


def _print_block(title: str, block) -> None:
    """Print one package section defensively: scalars directly, small dicts
    inline, anything else skipped (the --json escape hatch carries detail)."""
    print(f"-- {title} --")
    if not isinstance(block, dict):
        print(f"  {_fmt_scalar(block)}")
        return
    printed = False
    for key, val in block.items():
        if val is None or isinstance(val, (str, int, float, bool)):
            print(f"  {key}: {_fmt_scalar(val)}")
            printed = True
        elif isinstance(val, dict) and len(val) <= 10:
            inner = ", ".join(f"{ik}={_fmt_scalar(iv)}"
                              for ik, iv in list(val.items())[:10]
                              if iv is None or isinstance(iv, (str, int, float, bool)))
            if inner:
                print(f"  {key}: {inner}")
                printed = True
    if not printed:
        print("  (see --json for nested detail)")


def _print_company(pkg: dict) -> None:
    name = pkg.get("name") or pkg.get("symbol")
    print(f"=== {pkg.get('symbol')} — {name} "
          f"({pkg.get('quote_type') or 'unknown type'}) ===")
    print(f"as_of: {pkg.get('as_of')} | generated: {pkg.get('generated_at_utc')}")
    src = pkg.get("source")
    if isinstance(src, dict):
        print("sources: " + ", ".join(f"{k}={v}" for k, v in src.items()))
    elif src:
        print(f"source: {src}")
    for section in ("profile", "statements", "health", "valuation", "dcf",
                    "scenarios", "historical", "sec", "earnings", "dividends",
                    "score"):
        if section in pkg:
            _print_block(section, pkg[section])
    errs = pkg.get("errors") or []
    if errs:
        print("-- errors --")
        for e in errs:
            print(f"  {e}")
    notes = pkg.get("notes") or []
    if notes:
        print(f"-- notes ({len(notes)}; full list via --json) --")
        for n in notes[:5]:
            print(f"  {n}")


def _print_compare(out: dict) -> None:
    syms = out.get("symbols") or []
    print(f"=== comparison: {', '.join(syms) or 'n/a'} ===")
    rows = out.get("rows")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                sym = row.get("symbol", "?")
                print(f"-- {sym} --")
                for key, val in row.items():
                    if key == "symbol":
                        continue
                    if val is None or isinstance(val, (str, int, float, bool)):
                        print(f"  {key}: {_fmt_scalar(val)}")
                    elif isinstance(val, dict) and len(val) <= 10:
                        inner = ", ".join(f"{ik}={_fmt_scalar(iv)}"
                                          for ik, iv in list(val.items())[:10]
                                          if iv is None or isinstance(iv, (str, int, float, bool)))
                        if inner:
                            print(f"  {key}: {inner}")
            else:
                print(f"  {_fmt_scalar(row)}")
    else:
        print(f"  rows: {_fmt_scalar(rows)}")
    errs = out.get("errors") or []
    if errs:
        print("-- errors --")
        for e in errs:
            print(f"  {e}")


def _company_historical(toks: list, as_json: bool) -> int:
    """stocklens company historical SYMBOL [--years N] [--json] (blocker #6)."""
    from . import company as C
    from . import valuation as V

    if not toks:
        print("error: SYMBOL required: company historical SYMBOL [--years N]",
              file=sys.stderr)
        return 2
    years = 5
    if "--years" in toks:
        i = toks.index("--years")
        try:
            years = int(toks[i + 1])
        except (IndexError, ValueError):
            print("error: --years needs an integer 1–10", file=sys.stderr)
            return 2
        toks = toks[:i] + toks[i + 2:]
    if not 1 <= years <= 10 or len(toks) != 1:
        print("error: usage: company historical SYMBOL [--years 1-10]", file=sys.stderr)
        return 2
    try:
        sym = C._validate_symbol(toks[0])
        out = V.historical_valuation(sym, years=years)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"historical failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if as_json:
        _out(out)
        return 0
    cov = out.get("coverage") or {}
    print(f"=== {sym} historical valuation ({years}y, monthly) ===")
    print(f"source: {out.get('source')}")
    print(f"method: {out.get('method')}")
    if cov:
        print(f"coverage: any {cov.get('any')}% | pe {cov.get('pe')}% | "
              f"ps {cov.get('ps')}% | pb {cov.get('pb')}% of {cov.get('months')} months")
    fmt = lambda v: "—" if v is None else f"{v:,.2f}"  # noqa: E731
    print(f"{'month':<8} {'P/E':>10} {'P/S':>10} {'P/B':>10}")
    for m in (out.get("months") or [])[-24:]:
        print(f"{m['month']:<8} {fmt(m.get('pe')):>10} {fmt(m.get('ps')):>10} "
              f"{fmt(m.get('pb')):>10}")
    for n in out.get("notes") or []:
        print(f"note: {n}")
    return 0


def cmd_company(args) -> int:
    """v0.5 company research package / comparison (frozen v0.5 contract §5).

    Forms:
      stocklens company SYMBOL [--sections csv] [--dcf-growth X]
          [--dcf-discount X] [--dcf-terminal X] [--dcf-years N] [--json]
      stocklens company compare SYM1 SYM2 [SYM3] [SYM4] [--json]
      stocklens company historical SYMBOL [--years N] [--json]

    Read-only research — no trade execution anywhere (contract §0).
    Exit 0 success, 2 invalid input/symbol, 1 unexpected failure.
    """
    from . import company as C

    toks = list(args.company_args)
    as_json = "--json" in toks
    toks = [t for t in toks if t != "--json"]

    if toks and toks[0] == "compare":
        try:
            out = C.compare_symbols(toks[1:])
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001
            print(f"compare failed: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 1
        if as_json:
            _out(out)
        else:
            _print_compare(out)
        return 0

    if toks and toks[0] == "historical":
        return _company_historical(toks[1:], as_json)

    if not toks:
        print("error: SYMBOL required (or 'compare SYM1 SYM2 ...')",
              file=sys.stderr)
        return 2
    symbol = toks[0]
    sections = None
    dcf: dict = {}
    try:
        i = 1
        while i < len(toks):
            t = toks[i]
            if t == "--sections" and i + 1 < len(toks):
                sections = tuple(s.strip() for s in toks[i + 1].split(",")
                                 if s.strip())
                i += 2
                continue
            if t == "--dcf-growth" and i + 1 < len(toks):
                dcf["growth_rate"] = float(toks[i + 1])
                i += 2
                continue
            if t == "--dcf-discount" and i + 1 < len(toks):
                dcf["discount_rate"] = float(toks[i + 1])
                i += 2
                continue
            if t == "--dcf-terminal" and i + 1 < len(toks):
                dcf["terminal_growth"] = float(toks[i + 1])
                i += 2
                continue
            if t == "--dcf-years" and i + 1 < len(toks):
                dcf["years"] = int(toks[i + 1])
                i += 2
                continue
            print(f"error: unknown argument {t!r}", file=sys.stderr)
            return 2
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        pkg = C.company_package(symbol, sections=sections,
                                dcf_assumptions=dcf or None)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"company package failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 1
    if as_json:
        _out(pkg)
    else:
        _print_company(pkg)
    return 0


def cmd_verify(args) -> int:
    """Installation verification: deps, modules, DBs, optional live fetch."""
    checks: list[dict] = []

    def check(name, fn):
        try:
            detail = fn()
            checks.append({"check": name, "ok": True, "detail": detail})
        except Exception as exc:  # noqa: BLE001
            checks.append({"check": name, "ok": False, "detail": str(exc)[:200]})

    check("python", lambda: sys.version.split()[0])
    def _mod_version(m: str):
        mod = __import__(m)
        v = getattr(mod, "__version__", None)
        if v is not None:
            return v
        try:
            from importlib.metadata import version as _pkg_version

            for dist in (m, f"{m}-python"):
                try:
                    return _pkg_version(dist)
                except Exception:
                    continue
        except Exception:
            pass
        return "imported (version unknown)"

    for mod in ("pandas", "numpy", "yfinance", "plotly", "finnhub"):
        check(f"import {mod}", lambda m=mod: _mod_version(m))
    for mod in ("config", "data", "sec", "indicators", "patterns", "analysis",
                "charts", "portfolio", "screener", "backtest", "alerts", "report",
                "volume", "vwap", "fibonacci", "relative", "regime", "scenarios",
                "ta", "options", "options_intel", "fundamentals", "valuation",
                "sec_intel", "earnings_div", "fundamental_score", "company"):
        check(f"module stocklens.{mod}", lambda m=mod: __import__(f"stocklens.{m}", fromlist=["x"]).__name__)
    from .config import CREDENTIALS_FILE, finnhub_available

    check("finnhub key", lambda: "configured" if finnhub_available() else f"not configured (optional; looked in env + {CREDENTIALS_FILE})")
    from .portfolio import PortfolioDB

    check("portfolio db init", lambda: (PortfolioDB().init_schema(), "ok")[1])
    from . import alerts as A

    check("alerts db init", lambda: (A.init_db(), "ok")[1])

    def _company_composition():
        """OFFLINE wiring check only (contract §5): the five v0.5 research
        modules are replaced by stubs, so this verifies company_package's
        composition and NOT the modules themselves. The live v0.5 smoke
        checks below (skipped with --offline) call the real modules."""
        from unittest import mock

        from . import company as C

        class _Stub:
            """Permissive stand-in: every attribute call returns {}."""

            def __getattr__(self, _name):
                return lambda *a, **k: {}

        with mock.patch.object(C, "fundamentals", _Stub()), \
                mock.patch.object(C, "valuation", _Stub()), \
                mock.patch.object(C, "sec_intel", _Stub()), \
                mock.patch.object(C, "earnings_div", _Stub()), \
                mock.patch.object(C, "fundamental_score", _Stub()):
            pkg = C.company_package("VERIFY")
        if not isinstance(pkg, dict) or pkg.get("symbol") != "VERIFY":
            raise AssertionError("company_package did not compose")
        return f"{len(pkg)}-key package composed offline"

    check("company_package wiring (offline, v0.5 modules stubbed — "
          "not a module test)", _company_composition)

    def _intel_composition():
        """v0.8 §6.3 gate 3: compose Portfolio Intelligence on the §4 fixture
        (synthetic ledger in a temp dir, injected fetch — no network, never the
        real ledger) and check hand-computed values."""
        import importlib.util
        import tempfile
        from pathlib import Path

        from . import config as _cfg
        from . import portfolio_intel as PI

        fx = Path(_cfg.PROJECT_DIR) / "tests" / "fixtures" / "portfolio_v08.py"
        if not fx.exists():
            raise FileNotFoundError(f"fixture missing: {fx}")
        spec = importlib.util.spec_from_file_location("_stocklens_fixture_v08", fx)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory(prefix="stocklens-verify-") as d:
            db = mod.build(Path(d))
            out = PI.portfolio_intelligence(db, as_of=mod.AS_OF, fetch=mod.FixtureFetch())
        missing = [s for s in PI.SECTIONS if not isinstance(out.get(s), dict)]
        if missing or out["holdings_count"] != 4:
            raise AssertionError(f"sections not composed: {missing}")
        got = (out["allocation"]["total_value"], out["concentration"]["hhi_points"],
               round(out["performance"]["portfolio"]["twr_pct"], 2),
               out["income"]["forward"]["point"])
        if got != (19660.0, 3403, 25.06, 5600.0):
            raise AssertionError(f"fixture values differ from hand values: {got}")
        return "fixture composed: 4 holdings, 6 sections, hand values match"

    check("portfolio intelligence composition (offline fixture)", _intel_composition)
    if not args.offline:
        from . import data as D

        check("live quote AAPL", lambda: D.get_quote("AAPL").get("last_price"))

        def _live(fn, *a, **k):
            """Call a real v0.5 entry point; fail on exception or non-dict."""
            out = fn(*a, **k)
            if not isinstance(out, dict):
                raise AssertionError(f"returned {type(out).__name__}, not dict")
            errs = out.get("errors") or []
            return f"{len(out)} keys, {len(errs)} error(s)" + (
                f"; first: {str(errs[0])[:80]}" if errs else "")

        from . import company as C
        from . import earnings_div as ED
        from . import fundamentals as FU
        from . import sec_intel as SI
        from . import valuation as VA

        check("live v0.5 fundamentals.financial_health AAPL",
              lambda: _live(FU.financial_health, "AAPL"))
        check("live v0.5 valuation.multiples AAPL",
              lambda: _live(VA.multiples, "AAPL"))
        check("live v0.5 earnings_div.earnings_intelligence AAPL",
              lambda: _live(ED.earnings_intelligence, "AAPL"))
        check("live v0.5 sec_intel.insider_transactions AAPL",
              lambda: _live(SI.insider_transactions, "AAPL", count=5))

        def _live_score():
            pkg = C.company_package("AAPL", sections=["score"])
            sc = pkg.get("score")
            if not isinstance(sc, dict):
                raise AssertionError(f"score section missing: {pkg.get('errors')}")
            return _live(lambda: sc)

        check("live v0.5 company_package(score) → fundamental_score AAPL", _live_score)
    ok = all(c["ok"] for c in checks)
    _out({"verification": "PASS" if ok else "FAIL", "checks": checks})
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stocklens", description="Local stock analysis engine (read-only; no trading).")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("quote", help="latest quote snapshot")
    sp.add_argument("symbol")
    sp.set_defaults(fn=cmd_quote)

    sp = sub.add_parser("analyze", help="full technical analysis (JSON)")
    sp.add_argument("symbol")
    sp.add_argument("--timeframe", default="1d")
    sp.add_argument("--period", default=None)
    sp.add_argument("--recent", type=int, default=10, help="how many recent bars to scan for patterns")
    sp.set_defaults(fn=cmd_analyze)

    sp = sub.add_parser("chart", help="interactive candlestick chart -> HTML")
    sp.add_argument("symbol")
    sp.add_argument("--timeframe", default="1d")
    sp.add_argument("--period", default=None)
    sp.add_argument("--overlays", default=None, help="csv: sma20,sma50,sma200,bb,vwap,relvol,ema12,ema26")
    sp.add_argument("--panes", default=None, help="csv: rsi,macd,stoch")
    sp.set_defaults(fn=cmd_chart)

    sp = sub.add_parser("news", help="recent news headlines")
    sp.add_argument("symbol")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(fn=cmd_news)

    sp = sub.add_parser("earnings", help="earnings dates + EPS history")
    sp.add_argument("symbol")
    sp.set_defaults(fn=cmd_earnings)

    sp = sub.add_parser("financials", help="income statement / balance sheet / cash flow")
    sp.add_argument("symbol")
    sp.add_argument("--quarterly", action="store_true")
    sp.set_defaults(fn=cmd_financials)

    sp = sub.add_parser("filings", help="recent SEC EDGAR filings")
    sp.add_argument("symbol")
    sp.add_argument("--form", default=None, help="e.g. 10-Q, 8-K")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(fn=cmd_filings)

    sp = sub.add_parser("facts", help="SEC company facts (key financials)")
    sp.add_argument("symbol")
    sp.set_defaults(fn=cmd_facts)

    sp = sub.add_parser("portfolio", help="portfolio database management")
    sp.add_argument("portfolio_cmd", choices=["add", "dividend", "list", "positions", "dividends", "import",
                                              "edit", "delete", "undo", "history",
                                              "imports", "undo-import",
                                              "intel", "intel-config"])
    sp.add_argument("--opening-date", dest="opening_date", default=None,
                    help="'import' of a Schwab Positions export: date for the opening BUYs")
    sp.add_argument("--dry-run", dest="dry_run", action="store_true",
                    help="'import': show what would be added/skipped; write nothing")
    sp.add_argument("--batch-id", dest="batch_id", default=None, help="import batch for 'undo-import'")
    sp.add_argument("--replaces", default=None, metavar="BATCH_ID",
                    help="'import': undo this earlier batch and import, as one batch "
                         "(one 'undo-import' of the new batch reverses both)")
    sp.add_argument("--id", type=int, default=None, help="transaction id for edit / delete / history")
    sp.add_argument("--audit-id", dest="audit_id", type=int, default=None, help="audit entry for undo")
    sp.add_argument("--yes", action="store_true", help="confirm 'delete'")
    sp.add_argument("--limit", type=int, default=None, help="entries for 'history' (default 50)")
    sp.add_argument("--db", default=None)
    sp.add_argument("--file", default=None,
                    help="CSV for 'import': StockLens CSV, Schwab Positions or Schwab Transactions export")
    sp.add_argument("--symbol", default=None)
    sp.add_argument("--tx-type", dest="tx_type", default=None, choices=["BUY", "SELL", "SPLIT"])
    sp.add_argument("--quantity", type=float, default=None)
    sp.add_argument("--price", type=float, default=None)
    sp.add_argument("--amount", type=float, default=None)
    sp.add_argument("--per-share", dest="per_share", type=float, default=None)
    sp.add_argument("--dist-type", dest="dist_type", default=None, choices=["dividend", "return_of_capital", "unknown"])
    sp.add_argument("--source", default=None)
    sp.add_argument("--date", default=None)
    sp.add_argument("--fees", type=float, default=None)
    sp.add_argument("--note", default=None)
    sp.add_argument("--prices", default=None, help="csv of symbols to fetch live prices for positions valuation")
    sp.add_argument("--sections", default=None,
                    help="'intel': csv subset of allocation,concentration,income,performance,risk,quality")
    sp.add_argument("--lookback", default="3y", choices=["1y", "3y", "5y"],
                    help="'intel': risk lookback (default 3y)")
    sp.add_argument("--start", default=None, help="'intel': performance window start YYYY-MM-DD")
    sp.add_argument("--json", action="store_true", help="'intel': JSON payload instead of text")
    sp.add_argument("--set", dest="set_values", action="append", default=None, metavar="KEY=VALUE",
                    help="'intel-config': set a threshold (owner only; repeatable)")
    sp.set_defaults(fn=cmd_portfolio)

    sp = sub.add_parser("screen", help="screen symbols with rules like rsi_below:35")
    sp.add_argument("--symbols", default=None)
    sp.add_argument("--watchlist-file", default=None)
    sp.add_argument("--rule", action="append", help="key:value, repeatable")
    sp.set_defaults(fn=cmd_screen)

    sp = sub.add_parser("backtest", help="backtest sma_cross or rsi_reversion on daily data")
    sp.add_argument("symbol")
    sp.add_argument("--strategy", default="sma_cross", choices=["sma_cross", "rsi_reversion"])
    sp.add_argument("--period", default="5y")
    sp.add_argument("--fast", type=int, default=50)
    sp.add_argument("--slow", type=int, default=200)
    sp.add_argument("--buy", type=float, default=30.0)
    sp.add_argument("--sell", type=float, default=70.0)
    sp.add_argument("--commission-bps", dest="commission_bps", type=float, default=None,
                    help="per-fill commission in bps (default: backtest.DEFAULT_COMMISSION_BPS)")
    sp.add_argument("--slippage-bps", dest="slippage_bps", type=float, default=None,
                    help="per-fill slippage in bps (default: backtest.DEFAULT_SLIPPAGE_BPS)")
    sp.set_defaults(fn=cmd_backtest)

    sp = sub.add_parser("ta", help="v0.3 technical analysis package (multi-timeframe)")
    sp.add_argument("symbol")
    sp.add_argument("--timeframes", default=None,
                    help="csv of timeframes (default: 15m,1h,1d,1wk)")
    sp.add_argument("--lookback", type=int, default=None,
                    help="swing-analysis lookback in bars (default auto)")
    sp.add_argument("--no-benchmarks", dest="no_benchmarks", action="store_true",
                    help="skip SPY/QQQ/sector benchmark fetches")
    sp.add_argument("--validate", action="store_true",
                    help="also run the historical signal validation pass")
    sp.add_argument("--json", action="store_true", help="full technical_package JSON")
    sp.set_defaults(fn=cmd_ta)

    # v0.4: `options` doubles as a namespace — REMAINDER keeps the direct
    # form (options SYMBOL) working while payoff/calendar subcommand words
    # are routed inside cmd_options (argparse choices would reject a symbol).
    sp = sub.add_parser("options", help="v0.4 options intelligence (package | payoff | calendar)")
    sp.add_argument("options_args", nargs=argparse.REMAINDER,
                    help="SYMBOL | payoff SYMBOL --strategy NAME | calendar SYMBOL")
    sp.set_defaults(fn=cmd_options)

    sp = sub.add_parser("alert", help="price/indicator alerts")
    sp.add_argument("alert_cmd", choices=["add", "list", "remove", "check", "history"])
    sp.add_argument("--symbol", default=None)
    sp.add_argument("--condition", default=None)
    sp.add_argument("--threshold", type=float, default=None)
    sp.add_argument("--note", default=None)
    sp.add_argument("--id", type=int, default=None)
    sp.add_argument("--all", action="store_true")
    sp.set_defaults(fn=cmd_alert)

    sp = sub.add_parser("report", help="generate the market report (markdown)")
    sp.add_argument("--symbols", default=None, help="csv; portfolio symbols added automatically")
    sp.add_argument("--no-portfolio", action="store_true")
    sp.add_argument("--news", type=int, default=3)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_report)

    # v0.5: `company` doubles as a namespace — REMAINDER keeps the direct
    # form working while `compare` acts as a subcommand word (same manual
    # convention as `options`).
    sp = sub.add_parser("company", help="v0.5 company research package (company | compare)")
    sp.add_argument("company_args", nargs=argparse.REMAINDER,
                    help="SYMBOL [--sections csv] [--dcf-*] [--json] | compare SYM1 SYM2 [SYM3] [SYM4] [--json]")
    sp.set_defaults(fn=cmd_company)

    sp = sub.add_parser("verify", help="installation verification")
    sp.add_argument("--offline", action="store_true", help="skip the live-quote check")
    sp.set_defaults(fn=cmd_verify)

    sp = sub.add_parser("dashboard", help="web dashboard: set-password | status | serve")
    sp.add_argument("dashboard_cmd", choices=["set-password", "status", "serve"])
    sp.add_argument("--host", default=None, help="bind address (default from config)")
    sp.add_argument("--port", type=int, default=None, help="bind port (default from config)")
    sp.add_argument("--password-env", dest="password_env", default=None,
                    help="read the new password from this environment variable instead of prompting")
    sp.add_argument("--password-stdin", dest="password_stdin", action="store_true",
                    help="read the new password from stdin (avoids shell history/argv exposure)")
    sp.set_defaults(fn=cmd_dashboard)

    sp = sub.add_parser("schwab", help="Schwab market data (optional, read-only): login | status | logout | check")
    sp.add_argument("schwab_cmd", choices=["login", "status", "logout", "check"])
    sp.set_defaults(fn=cmd_schwab)

    sp = sub.add_parser("monitor", help="market-hours monitor: status | once | run")
    sp.add_argument("monitor_cmd", choices=["status", "once", "run"])
    sp.set_defaults(fn=cmd_monitor)
    return p


def main(argv: list[str] | None = None) -> int:
    import logging

    # yfinance logs provider 404s (e.g. no fundamentals for ETFs) at ERROR level;
    # the CLI reports those as structured "n/a" results instead, so quiet it.
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())