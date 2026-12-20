"""Sectioned text report for ``stocklens portfolio intel`` (v0.8 contract §5.2).

Descriptive only (P1): it prints figures, their as-of dates, sources,
limitations and factual flags. ``None`` prints as an em dash, never 0 (P2).
"""
from __future__ import annotations

DASH = "—"


def _money(x) -> str:
    return DASH if x is None else (f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}")


def _pct(x, nd=2, signed=False) -> str:
    if x is None:
        return DASH
    return f"{x:+.{nd}f}%" if signed else f"{x:.{nd}f}%"


def _num(x, nd=4) -> str:
    return DASH if x is None else f"{x:.{nd}f}"


def _range(lo, hi) -> str:
    """"low – high"; one value when they are equal; one dash when both are unknown."""
    if lo is None and hi is None:
        return DASH
    if lo is not None and hi is not None and round(lo, 2) == round(hi, 2):
        return _money(lo)
    return f"{_money(lo)} – {_money(hi)}"


def _head(title, sec) -> list:
    src = ", ".join(sorted({str(v) for v in (sec.get("sources") or {}).values()}))
    return ["", f"{title}  (as of {sec.get('as_of') or DASH})", f"  sources: {src or DASH}"]


def render(payload: dict) -> str:
    L = [f"StockLens Portfolio Intelligence — as of {payload.get('as_of')} "
         f"(generated {payload.get('generated_at_utc') or DASH})",
         f"Holdings: {payload.get('holdings_count', 0)} · benchmark "
         f"{payload.get('benchmark') or 'SPY'}"]
    lim = payload.get("limitations") or []
    if lim:
        L += ["", "LIMITATIONS"] + [f"  ! {x}" for x in lim]
    if not payload.get("holdings_count"):
        L += ["", "No holdings in the portfolio."]
        return "\n".join(L) + "\n"

    a = payload.get("allocation")
    if a:
        L += _head("ALLOCATION", a)
        L.append(f"  Total value: {_money(a.get('total_value'))} "
                 f"(coverage {_pct(a.get('coverage_pct'), 1)})")
        L.append("  By holding:")
        for r in a.get("by_holding") or []:
            L.append(f"    {r['symbol']:<8} {_pct(r.get('weight_pct')):>8}  "
                     f"{_money(r.get('market_value')):>14}  {r.get('quote_type') or DASH:<7} "
                     f"{r.get('category') or ''}".rstrip())
        for key, label in (("by_asset_type", "By asset type"),
                           ("by_etf_category", "By ETF category (% of ETF value)"),
                           ("by_sector_direct", "Sectors (direct)"),
                           ("by_sector_lookthrough", "Sectors (look-through)")):
            d = a.get(key) or {}
            if d:
                L.append(f"  {label}: " + " · ".join(f"{k} {_pct(v)}" for k, v in d.items()))
        lt = a.get("lookthrough") or {}
        rows = lt.get("stocks") or []
        groups = (("Look-through stocks (lower bounds):",
                   [s for s in rows if s.get("kind", "stock") == "stock"]),
                  ("Nested funds (nested fund, not looked through):",
                   [s for s in rows if s.get("kind") == "fund"]))
        for title, group in groups:
            if not group:
                continue
            L.append(f"  {title}")
            for s in group[:15]:
                via = ", ".join(f"via {v['etf']} {_pct(v['pct_of_portfolio'])}"
                                for v in s.get("via") or [])
                L.append(f"    {s['symbol']:<8} {_pct(s.get('effective_pct')):>8}  "
                         f"(direct {_pct(s.get('direct_pct'))}{'; ' + via if via else ''})"
                         f"{'  overlap' if s.get('overlap') else ''}")
        if rows:
            L.append(f"  Fund value beyond disclosed holdings: "
                     f"{_pct(lt.get('undisclosed_pct'))} of portfolio"
                     + (f" · no holdings disclosed: {', '.join(lt['funds_without_holdings'])}"
                        if lt.get("funds_without_holdings") else ""))

    c = payload.get("concentration")
    if c:
        L += _head("CONCENTRATION", c)
        lg = c.get("largest") or {}
        L.append(f"  Largest: {lg.get('symbol') or DASH} {_pct(lg.get('weight_pct'))} · "
                 f"Top 3: {_pct(c.get('top3_pct'))} · HHI {_num(c.get('hhi'))} "
                 f"({c.get('hhi_points') if c.get('hhi_points') is not None else DASH} points) · "
                 f"effective holdings {_num(c.get('effective_holdings'), 2)}")
        ms = c.get("max_single_stock_lookthrough") or {}
        mx = c.get("max_sector_lookthrough") or {}
        L.append(f"  Look-through HHI {_num(c.get('lookthrough_hhi'))} · largest stock "
                 f"{ms.get('symbol') or DASH} {_pct(ms.get('effective_pct'))} (lower bound) · "
                 f"largest sector {mx.get('sector') or DASH} {_pct(mx.get('pct'))}")
        flags = c.get("flags") or []
        L.append("  Flags:" + ("" if flags else " none above the thresholds"))
        L += [f"    - {f['text']}" for f in flags]

    i = payload.get("income")
    if i:
        L += _head("INCOME", i)
        tr = i.get("ttm_recorded") or {}
        w = tr.get("window") or {}
        L.append(f"  TTM recorded (ledger, {w.get('from', DASH)} → {w.get('to', DASH)}): "
                 f"{_money(tr.get('total'))} (ordinary {_money(tr.get('ordinary'))} · return "
                 f"of capital {_money(tr.get('return_of_capital'))} · unknown "
                 f"{_money(tr.get('unknown'))})")
        tm = i.get("ttm_market") or {}
        L.append(f"  TTM from market data: {_money(tm.get('total'))} "
                 f"(coverage {_pct(tm.get('coverage_pct'), 1)}"
                 + (f"; only ex-dates on/after the opening date {tm['counts_from']} count"
                    if tm.get("counts_from") else "") + ")")
        fw = i.get("forward") or {}
        L.append(f"  Forward estimate: {_money(fw.get('point'))} (range "
                 f"{_range(fw.get('low'), fw.get('high'))}; "
                 f"coverage {_pct(fw.get('coverage_pct'), 1)})")
        y = i.get("yield_on_cost_pct") or {}
        yc = y.get("coverage_pct") or {}
        L.append(f"  Yield on cost: forward {_pct(y.get('forward'))} "
                 f"(coverage {_pct(yc.get('forward'), 1)} of cost) · TTM market "
                 f"{_pct(y.get('ttm_market'))} (coverage {_pct(yc.get('ttm_market'), 1)} of cost)")
        ex = (y.get("excluded") or {}).get("forward") or []
        if ex:
            L.append("    excluded from forward yield on cost: "
                     + ", ".join(f"{e['symbol']} ({e['reason']})" for e in ex))
        L.append("  By holding:")
        for r in i.get("by_holding") or []:
            rng = (f"{_money(r.get('forward_low'))}–{_money(r.get('forward_high'))}"
                   if r.get("variable") else "")
            L.append(f"    {r['symbol']:<8} {r.get('frequency') or DASH:<10} forward "
                     f"{_money(r.get('forward_point'))} {rng} · YoC "
                     f"{_pct(r.get('yoc_forward_pct'))} · ROC {r.get('roc_status') or DASH}"
                     .replace("  ", " "))
        cal = i.get("calendar") or []
        if cal:
            L.append("  Ex-date calendar: " + " · ".join(
                f"{x['symbol']} {x['ex_date']}" if x.get("ex_date")
                else f"{x['symbol']} not announced" for x in cal))

    p = payload.get("performance")
    if p:
        L += _head("PERFORMANCE", p)
        w = p.get("window") or {}
        pf = p.get("portfolio") or {}
        b = p.get("benchmark") or {}
        L.append(f"  Window: {w.get('start', DASH)} → {w.get('end', DASH)} "
                 f"({w.get('trading_days', DASH)} trading days)")
        L.append(f"  Time-weighted return: {_pct(pf.get('twr_pct'), signed=True)} · "
                 f"{b.get('symbol', 'SPY')} {_pct(b.get('twr_pct'), signed=True)} · difference "
                 f"{DASH if p.get('difference_pct_points') is None else format(p['difference_pct_points'], '+.2f') + ' pts'}")
        if pf.get("twr_annualized_pct") is not None:
            L.append(f"  Annualized: {_pct(pf.get('twr_annualized_pct'), signed=True)} · "
                     f"{b.get('symbol', 'SPY')} {_pct(b.get('twr_annualized_pct'), signed=True)}")
        L.append(f"  Same flows in {b.get('symbol', 'SPY')}: value "
                 f"{_money(b.get('same_flows_value'))} · gain {_money(b.get('same_flows_gain'))}")
        L.append(f"  Dollar gain (as on the Portfolio page): {_money(pf.get('dollar_gain'))} · "
                 f"distributions received {_money(pf.get('distributions_received'))}")

    k = payload.get("risk")
    if k:
        L += _head(f"RISK — current mix, lookback {k.get('lookback')}", k)
        w = k.get("window") or {}
        dd = k.get("max_drawdown") or {}
        L.append(f"  Window: {w.get('start', DASH)} → {w.get('end', DASH)} "
                 f"({w.get('days', DASH)} days)"
                 + (f" · limited by {', '.join(w['limited_by'])} history"
                    if w.get("limited_by") else ""))
        L.append(f"  Volatility {_pct(k.get('volatility_annual_pct'))}/yr · beta vs SPY "
                 f"{_num(k.get('beta_vs_spy'), 2)} · max drawdown {_pct(dd.get('pct'))} "
                 f"({dd.get('peak') or DASH} → {dd.get('trough') or DASH}; recovered "
                 f"{dd.get('recovery') or DASH})")
        wm, wq = k.get("worst_month") or {}, k.get("worst_quarter") or {}
        L.append(f"  Worst month {wm.get('period') or DASH} {_pct(wm.get('return_pct'))} · "
                 f"worst quarter {wq.get('period') or DASH} {_pct(wq.get('return_pct'))}")
        for e in k.get("excluded") or []:
            L.append(f"  Excluded: {e['symbol']} ({e['reason']})")
        cr = k.get("correlation") or {}
        syms = cr.get("symbols") or []
        if syms:
            L.append("  Correlation: " + " ".join(f"{s:>7}" for s in syms))
            for s, row in zip(syms, cr.get("matrix") or []):
                L.append(f"  {s:>11} " + " ".join(
                    f"{DASH:>7}" if v is None else f"{v:7.2f}" for v in row))
        L.append(f"  Method: {k.get('method')}")

    q = payload.get("quality")
    if q:
        L += _head("QUALITY", q)
        L.append(f"  Weighted score {_num(q.get('weighted_score'), 1)} (coverage "
                 f"{_pct(q.get('coverage_pct'), 1)}) · " + " · ".join(
                     f"{m} {_num(v.get('weighted_score'), 1)} ({_pct(v.get('coverage_pct'), 1)})"
                     for m, v in (q.get("by_methodology") or {}).items()))
        ds = q.get("distress") or []
        L.append("  Distress flags:" + ("" if ds else " none listed"))
        L += [f"    - {d['symbol']}: {', '.join(d['flags'])} (period {d.get('as_of_period') or DASH})"
              for d in ds]

    notes = payload.get("notes") or []
    if notes:
        L += ["", "NOTES"] + [f"  - {n}" for n in notes]
    errs = payload.get("errors") or []
    if errs:
        L += ["", "ERRORS"] + [f"  - {e}" for e in errs]
    return "\n".join(L) + "\n"
