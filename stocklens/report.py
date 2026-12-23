"""Scheduled/conversational market report generator.

Produces a markdown report covering: quote snapshot, technical summary,
recent patterns, support/resistance, news, earnings, portfolio status and
alert history. Every section is timestamped and labeled with its data source;
unavailable data is explicitly marked, never fabricated.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import config
from .config import SOURCE_LABELS, finnhub_available


def _fmt(val, nd=2, suffix=""):
    if val is None:
        return "n/a"
    try:
        if val != val:
            return "n/a"
        return f"{float(val):,.{nd}f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def build_report(
    symbols: list[str] | None = None,
    include_portfolio: bool = True,
    news_per_symbol: int = 3,
    timeframe: str = "1d",
) -> tuple[str, str]:
    """Build the report. Returns (markdown_text, saved_path_or_'')."""
    from . import data as D

    symbols = [s.upper() for s in (symbols or [])]
    portfolio_symbols: list[str] = []
    if include_portfolio:
        try:
            from .portfolio import PortfolioDB

            db = PortfolioDB()
            portfolio_symbols = sorted(db.positions().keys())
        except Exception:
            portfolio_symbols = []
        for s in portfolio_symbols:
            if s not in symbols:
                symbols.append(s)

    lines: list[str] = []
    now = datetime.now(timezone.utc)
    lines.append(f"# Stock Analyst Report — {now:%A, %Y-%m-%d %H:%M} UTC")
    lines.append("")

    if not symbols:
        lines.append("_No symbols configured and portfolio is empty. Add holdings with `portfolio add` or pass symbols._")
        lines.append("")
        lines.extend(_footer())
        md = "\n".join(lines)
        return md, _save(md, now)

    used: set = set()                       # sources of the prices shown
    for sym in symbols:
        lines.append(f"## {sym}")
        lines.append("")
        # --- quote ---
        try:
            q = D.market_quote(sym)
            used.add(q.get("source"))
            extra = ""
            fh = D.finnhub_quote(sym) if finnhub_available() else None
            if fh and fh.get("price"):
                extra = f" | Finnhub: {_fmt(fh['price'])} @ {fh.get('timestamp_utc') or 'n/a'}"
            lines.append(
                f"- **Price:** {_fmt(q.get('last_price'))} {q.get('currency') or ''} "
                f"(prev close {_fmt(q.get('previous_close'))}){extra}"
            )
            lines.append(f"  _Source: {SOURCE_LABELS.get(q.get('source'), SOURCE_LABELS['yahoo'])}; "
                         f"price of {q.get('quote_time_utc') or 'unknown time'} ({q.get('delay') or 'delayed'}); "
                         f"fetched {q.get('fetched_at_utc')}{D.fallback_text(q)}_")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"- **Price:** unavailable ({str(exc)[:120]})")
        # --- technicals ---
        try:
            hist = D.fetch_history(sym, timeframe, period="1y")
            df, meta = hist["df"], hist["meta"]
            from .analysis import find_support_resistance, technical_summary
            from .indicators import rsi
            from .patterns import summarize

            summary = technical_summary(df)
            lines.append(
                f"- **Technicals ({timeframe}, {meta['bars']} bars through {meta['last_bar']}):** "
                f"trend={summary.get('trend')}, RSI(14)={_fmt(summary.get('rsi_14'), 1)} ({summary.get('rsi_state')}), "
                f"MACD={summary.get('macd_state')}, BB position={summary.get('bb_position')}"
            )
            pats = summarize(df, last_n=5)
            pat_str = "; ".join(
                f"{p.get('date')}: {', '.join(p.get('patterns') or [])}"
                for p in pats if p.get("patterns")
            )
            if pat_str:
                lines.append(f"- **Recent patterns:** {pat_str}")
            levels = find_support_resistance(df)
            if levels:
                sup = [f"{l['price']:.2f}" for l in levels if l["kind"] == "support"]
                res = [f"{l['price']:.2f}" for l in levels if l["kind"] == "resistance"]
                lines.append(f"- **Support:** {', '.join(sup) or 'n/a'} | **Resistance:** {', '.join(res) or 'n/a'}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"- **Technicals:** unavailable ({str(exc)[:120]})")
        # --- news ---
        try:
            news = D.get_news(sym, limit=news_per_symbol)
            if not news and finnhub_available():
                news = D.finnhub_company_news(sym, limit=news_per_symbol) or []
            if news:
                lines.append("- **News:**")
                for n in news[:news_per_symbol]:
                    ts = (n.get("published_utc") or "")[:16].replace("T", " ")
                    lines.append(f"  - [{n['title']}]({n.get('link') or '#'}) — {n.get('publisher') or n.get('source') or '?'}{', ' + ts if ts else ''}")
            else:
                lines.append("- **News:** none available")
        except Exception:
            lines.append("- **News:** unavailable")
        # --- earnings ---
        try:
            earn = D.get_earnings(sym)
            cal = earn.get("calendar") or {}
            next_e = cal.get("Earnings Date")
            if isinstance(next_e, list) and next_e:
                next_e = next_e[0]
            if next_e:
                try:
                    next_e_str = next_e.isoformat() if hasattr(next_e, "isoformat") else str(next_e)
                except Exception:
                    next_e_str = str(next_e)
                lines.append(f"- **Next earnings:** {next_e_str} _(source: yahoo)_")
            if finnhub_available():
                surprises = D.finnhub_earnings_surprise(sym)
                if surprises:
                    last = surprises[0]
                    lines.append(
                        f"- **Last EPS:** actual {_fmt(last.get('eps_actual'))} vs est {_fmt(last.get('eps_estimate'))} "
                        f"({last.get('period')}) _(source: finnhub)_"
                    )
        except Exception:
            pass
        lines.append("")

    # --- portfolio ---
    if include_portfolio and portfolio_symbols:
        lines.append("## Portfolio")
        lines.append("")
        try:
            from .portfolio import PortfolioDB

            db = PortfolioDB()
            quotes = {s: q if isinstance(q, dict) else {}
                      for s, q in D.market_quotes(portfolio_symbols).items()}
            price_map = {s: q.get("last_price") for s, q in quotes.items()}
            used.update(q.get("source") for q in quotes.values())
            pos = db.positions(price_map)
            lines.append("| Symbol | Shares | Avg cost | Last | Value | Unrealized P&L | Return | Price source |")
            lines.append("|---|---|---|---|---|---|---|---|")
            for s, p in pos.items():
                lines.append(
                    f"| {s} | {p.get('shares') or 0:g} | {_fmt(p.get('avg_cost'))} | {_fmt(price_map.get(s))} "
                    f"| {_fmt(p.get('market_value'))} | {_fmt(p.get('unrealized_pnl'))} | {_fmt(p.get('total_return_pct'), 1, '%')} "
                    f"| {D.quote_origin(quotes.get(s))} |"
                )
            tot = db.totals()
            priced = [p for p in pos.values() if p.get("market_value") is not None]
            if pos and len(priced) == len(pos):
                tot["market_value"] = round(sum(p["market_value"] for p in priced), 2)
                tot["unrealized_pnl"] = round(sum(p.get("unrealized_pnl") or 0.0 for p in priced), 2)
            lines.append("")
            lines.append(
                f"- Invested: {_fmt(tot.get('invested'))} | Market value: {_fmt(tot.get('market_value'))} | "
                f"Unrealized: {_fmt(tot.get('unrealized_pnl'))} | Realized: {_fmt(tot.get('realized_pnl'))} | "
                f"Dividends: {_fmt(tot.get('dividends_total'))} (of which RoC: {_fmt(tot.get('roc_total'))})"
            )
            lines.append("  _Computed locally from stored transactions + fetched prices; see portfolio db for details._")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"- Portfolio summary unavailable: {str(exc)[:120]}")
        lines.append("")

    # --- alerts ---
    try:
        from .alerts import alert_history, list_alerts

        active = list_alerts(active_only=True)
        if active:
            lines.append(f"## Alerts ({len(active)} active)")
            for a in active:
                lines.append(f"- #{a['id']} {a['symbol']} {a['condition']} {_fmt(a['threshold'])}" + (f" — {a['note']}" if a.get("note") else ""))
            recent = alert_history(limit=5)
            if recent:
                lines.append("- Recent triggers:")
                for e in recent:
                    lines.append(f"  - alert #{e['alert_id']} @ {e['triggered_utc']}: {e.get('detail')}")
            lines.append("")
    except Exception:
        pass

    lines.extend(_footer(schwab="schwab" in used))
    md = "\n".join(lines)
    return md, _save(md, now)


def _footer(schwab: bool = False) -> list[str]:
    return [
        "---",
        "### Data sources & caveats",
        *([f"- {SOURCE_LABELS['schwab']}"] if schwab else []),
        f"- {SOURCE_LABELS['yahoo']}",
        f"- {SOURCE_LABELS['finnhub']}" + (" *(configured)*" if finnhub_available() else " *(no API key — Finnhub sections omitted)*"),
        f"- {SOURCE_LABELS['computed']}",
        "- This report is informational. It contains no fabricated data; unavailable fields are marked n/a.",
        "- Not investment advice. No trades are ever placed by this tool.",
    ]


def _save(md: str, now: datetime) -> str:
    path = config.REPORT_DIR / f"report_{now:%Y%m%d_%H%M%S}.md"
    path.write_text(md)
    return str(path)