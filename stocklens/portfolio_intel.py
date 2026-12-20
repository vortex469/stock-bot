"""StockLens v0.8 — Portfolio Intelligence reducers (frozen v0.8 contract §3).

Pure functions of a ``Snapshot`` (contract §2): no I/O, no wall clock (P4).
Every section returns ``as_of``, ``sources``, ``errors`` and ``notes``
(§1.2); a missing input is ``None`` plus a note, never 0 (P2). Everything is
computed from ledger rows and prices dated on or before ``as_of`` (P5): the
reducers cut later rows themselves, so a snapshot carrying later data cannot
leak it into a figure.

Descriptive only (P1): text states facts and thresholds, never actions.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

from . import sectors
from .portfolio import PortfolioDB

SECTIONS = ("allocation", "concentration", "income", "performance", "risk", "quality")

DEFAULT_THRESHOLDS = {
    "largest_position_pct": 20.0,
    "top3_pct": 50.0,
    "hhi": 0.18,
    "single_stock_lookthrough_pct": 10.0,
    "sector_lookthrough_pct": 35.0,
}

LOWER_BOUND_NOTE = (
    "Look-through stock exposures are lower bounds: funds disclose only their "
    "top holdings, so exposure through the undisclosed remainder is not "
    "attributed to any stock.")

OPENING_BALANCE_NOTE_PREFIX = "Performance starts on the opening-balance date"
OPENING_NOTE = "Schwab opening balance"

ROC_UNKNOWN_NOTE = (
    "Return-of-capital share unknown: market data does not classify these "
    "distributions; the fund's Section 19a notices and year-end tax forms do.")

OPTION_INCOME_CATEGORY = "Derivative Income"
OPTION_INCOME_YIELD_PCT = 12.0

PAYMENTS_PER_YEAR = {"weekly": 52, "monthly": 12, "quarterly": 4, "annual": 1}
INTERVAL_DAYS = {"weekly": 7, "monthly": 365.25 / 12, "quarterly": 365.25 / 4,
                 "annual": 365.25}

LOOKBACK_YEARS = {"1y": 1, "3y": 3, "5y": 5}
MIN_RISK_DAYS = 126
MIN_CORR_OVERLAP = 60
MIN_COMPARE_DAYS = 20
MAX_CARRY_DAYS = 5


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _r(x, nd=4):
    """Round for output (stable JSON); None and non-finite stay None."""
    if x is None:
        return None
    x = float(x)
    if not math.isfinite(x):
        return None
    v = round(x, nd)
    return 0.0 if v == 0 else v          # no "-0.0" in JSON


def _pct(part, whole, nd=4):
    if part is None or not whole:
        return None
    return _r(part / whole * 100.0, nd)


def _fmt_pct(x) -> str:
    return f"{x:.1f}%"


def _fmt_threshold(x) -> str:
    return f"{x:g}"


def norm_symbol(sym) -> str | None:
    """Ticker key for look-through matching: upper case, ``.`` == ``-``
    (``BRK.B`` and ``BRK-B`` are one stock). Names are never matched."""
    if sym is None:
        return None
    s = str(sym).strip().upper().replace(".", "-")
    return s or None


def _section(as_of, **data) -> dict:
    out = {"as_of": as_of}
    out.update(data)
    out.setdefault("sources", {})
    out.setdefault("errors", [])
    out.setdefault("notes", [])
    return out


def _pkg(h) -> dict:
    return h.get("package") if isinstance(h.get("package"), dict) else {}


def _divs(h) -> dict | None:
    d = _pkg(h).get("dividends")
    return d if isinstance(d, dict) else None


def _etf_extras(h) -> dict:
    d = _divs(h) or {}
    x = d.get("etf_extras")
    return x if isinstance(x, dict) else {}


def _category(h):
    if h.get("quote_type") != "etf":
        return None
    c = _etf_extras(h).get("category")
    return c if isinstance(c, str) and c.strip() else None


def _ledger(snapshot) -> tuple[list, list]:
    """Ledger rows dated <= as_of (P5: cut here, whatever the snapshot holds)."""
    as_of = snapshot["as_of"]
    led = snapshot.get("ledger") or {}
    txs = [t for t in led.get("transactions") or [] if (t.get("date") or "") <= as_of]
    dists = [d for d in led.get("distributions") or []
             if (d.get("ex_date") or "9999-12-31") <= as_of]
    return txs, dists


def _sym_rows(txs, dists, sym, on_date=None):
    t = [x for x in txs if x["symbol"] == sym and (on_date is None or x["date"] <= on_date)]
    d = [x for x in dists if x["symbol"] == sym
         and (on_date is None or (x.get("ex_date") or "9999-12-31") <= on_date)]
    return t, d


def shares_on(txs, sym, on_date) -> float:
    """Shares of ``sym`` held at the end of ``on_date`` — the ledger replay
    (same-day trades count before that day's distributions)."""
    t, _ = _sym_rows(txs, [], sym, on_date)
    return PortfolioDB._replay_rows(t, [])["shares"] if t else 0.0


def thresholds_from(config) -> tuple[dict, list]:
    """Validated thresholds (§3.2): 0 < pct <= 100, 0 < hhi <= 1. Any invalid
    or unknown entry -> the defaults for the whole set + a note."""
    if config is None:
        return dict(DEFAULT_THRESHOLDS), []
    try:
        return validate_thresholds(config), []
    except ValueError as exc:
        return dict(DEFAULT_THRESHOLDS), [f"thresholds: {exc}; defaults used"]


def validate_thresholds(config) -> dict:
    """Raise ValueError unless ``config`` is a valid threshold mapping;
    returns the complete set (missing keys take their defaults)."""
    if not isinstance(config, dict):
        raise ValueError("threshold config must be an object")
    unknown = sorted(set(config) - set(DEFAULT_THRESHOLDS))
    if unknown:
        raise ValueError(f"unknown threshold keys {unknown}; "
                         f"valid: {sorted(DEFAULT_THRESHOLDS)}")
    out = dict(DEFAULT_THRESHOLDS)
    for k, v in config.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k} must be a number")
        hi = 1.0 if k == "hhi" else 100.0
        if not (0 < v <= hi):
            raise ValueError(f"{k} must be > 0 and <= {hi:g}")
        out[k] = float(v)
    return out


# --------------------------------------------------------------------------- #
# §3.1 Allocation
# --------------------------------------------------------------------------- #
def _top_holdings(h, notes) -> list | None:
    """[(norm_symbol|None, name, fraction)] for an ETF, or None when the
    provider disclosed none. Provider units are fractions; a fund whose
    values sum above 1.5 is read as percents (/100) + note."""
    rows = _etf_extras(h).get("top_holdings")
    if not isinstance(rows, list) or not rows:
        return None
    vals = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        p = r.get("pct")
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p < 0:
            continue
        vals.append((norm_symbol(r.get("symbol")), r.get("name"), float(p)))
    if not vals:
        return None
    if sum(v[2] for v in vals) > 1.5:
        notes.append(f"{h['symbol']}: top-holding weights read as percents")
        vals = [(s, n, p / 100.0) for s, n, p in vals]
    return vals


def _sector_weights(h, notes) -> dict | None:
    """Canonical sector -> fraction for an ETF (None = no weights)."""
    raw = _etf_extras(h).get("sector_weightings")
    if not isinstance(raw, dict) or not raw:
        return None
    out: dict = {}
    for k, v in raw.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            continue
        lab = sectors.canonical(k)
        if lab is None:
            notes.append(f"{h['symbol']}: fund sector key {k!r} not in the canonical "
                         f"list; counted as {sectors.UNCLASSIFIED}")
            lab = sectors.UNCLASSIFIED
        out[lab] = out.get(lab, 0.0) + float(v)
    if not out:
        return None
    total = sum(out.values())
    if total > 1.005:
        notes.append(f"{h['symbol']}: sector weights sum to {total:.4f} (> 1); rescaled to 1")
        out = {k: v / total for k, v in out.items()}
    return out


def allocation(snapshot) -> dict:
    as_of = snapshot["as_of"]
    holdings = snapshot.get("holdings") or []
    notes: list = []
    errors: list = []
    priced = [h for h in holdings if h.get("market_value") is not None]
    unpriced = [h for h in holdings if h.get("market_value") is None]
    priced_total = sum(h["market_value"] for h in priced)
    total_value = _r(priced_total, 2) if not unpriced and priced else None
    if not holdings:
        return _section(as_of, total_value=None, coverage_pct=None, by_holding=[],
                        by_asset_type=None, by_etf_category=None, by_sector_direct=None,
                        by_sector_lookthrough=None, lookthrough=None,
                        notes=["No holdings in the portfolio"])
    coverage = 100.0
    if unpriced:
        est = priced_total + sum(h.get("cost_basis") or 0.0 for h in unpriced)
        coverage = _pct(priced_total, est) if est else None
        notes.append(
            "partial: no price for " + ", ".join(h["symbol"] for h in unpriced)
            + "; total_value is None and weights cover priced holdings only "
            "(coverage_pct values unpriced holdings at cost basis)")
    base = priced_total or None

    by_holding = []
    for h in sorted(priced, key=lambda x: (-x["market_value"], x["symbol"])):
        by_holding.append({"symbol": h["symbol"], "market_value": _r(h["market_value"], 2),
                           "weight_pct": _pct(h["market_value"], base),
                           "quote_type": h.get("quote_type"), "category": _category(h)})
    for h in sorted(unpriced, key=lambda x: x["symbol"]):
        by_holding.append({"symbol": h["symbol"], "market_value": None, "weight_pct": None,
                           "quote_type": h.get("quote_type"), "category": _category(h)})

    by_type = {"equity": 0.0, "etf": 0.0, "unknown": 0.0}
    by_cat: dict = {}
    direct: dict = {}
    look: dict = {}
    for h in priced:
        v = h["market_value"]
        qt = h.get("quote_type") if h.get("quote_type") in ("equity", "etf") else "unknown"
        by_type[qt] += v
        if qt == "etf":
            cat = _category(h) or "Uncategorized"
            by_cat[cat] = by_cat.get(cat, 0.0) + v
            direct[f"ETF: {cat}"] = direct.get(f"ETF: {cat}", 0.0) + v
            w = _sector_weights(h, notes)
            covered = 0.0
            for lab, f in (w or {}).items():
                look[lab] = look.get(lab, 0.0) + v * f
                covered += f
            rest = max(0.0, 1.0 - covered)
            if rest > 0:
                look[sectors.UNCLASSIFIED] = look.get(sectors.UNCLASSIFIED, 0.0) + v * rest
            if w is None:
                notes.append(f"{h['symbol']}: no fund sector weights; its value is "
                             f"{sectors.UNCLASSIFIED} in the look-through sectors")
        elif qt == "equity":
            raw = (_pkg(h).get("profile") or {}).get("sector")
            lab = sectors.canonical(raw)
            if lab is None:
                notes.append(f"{h['symbol']}: sector {raw!r} unknown; "
                             f"{sectors.UNCLASSIFIED}")
                lab = sectors.UNCLASSIFIED
            direct[lab] = direct.get(lab, 0.0) + v
            look[lab] = look.get(lab, 0.0) + v
        else:
            direct[sectors.UNCLASSIFIED] = direct.get(sectors.UNCLASSIFIED, 0.0) + v
            look[sectors.UNCLASSIFIED] = look.get(sectors.UNCLASSIFIED, 0.0) + v
            notes.append(f"{h['symbol']}: instrument type unknown; "
                         f"{sectors.UNCLASSIFIED}")

    def pcts(d):
        return {k: _pct(v, base) for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))}

    look.setdefault(sectors.UNCLASSIFIED, 0.0)
    lt = _lookthrough(priced, base, notes)
    sources = {"market_value": "ledger × yahoo:quote", "weights": "calculated",
               "category": "company_package", "sector": "company_package",
               "sector_weightings": "company_package (yahoo:funds_data)",
               "top_holdings": "company_package (yahoo:funds_data)"}
    return _section(
        as_of, total_value=total_value, coverage_pct=coverage, by_holding=by_holding,
        by_asset_type={k: _pct(v, base) for k, v in by_type.items()},
        by_etf_category=pcts(by_cat), by_sector_direct=pcts(direct),
        by_sector_lookthrough=pcts(look), lookthrough=lt, sources=sources,
        errors=errors, notes=notes)


def _lookthrough(priced, base, notes) -> dict | None:
    if not base:
        return None
    stocks: dict = {}

    def entry(key, name):
        if key not in stocks:
            stocks[key] = {"symbol": key, "name": name, "direct": 0.0, "via": []}
        elif not stocks[key]["name"] and name:
            stocks[key]["name"] = name
        return stocks[key]

    undisclosed = 0.0
    without = []
    for h in priced:
        if h.get("quote_type") == "equity":
            e = entry(norm_symbol(h["symbol"]), _pkg(h).get("name"))
            e["direct"] += h["market_value"]
    for h in priced:
        if h.get("quote_type") != "etf":
            continue
        v = h["market_value"]
        rows = _top_holdings(h, notes)
        if rows is None:
            without.append(h["symbol"])
            undisclosed += v
            continue
        attributed = 0.0
        unnamed = 0
        for sym, name, f in rows:
            if sym is None:
                unnamed += 1
                continue
            entry(sym, name)["via"].append((h["symbol"], v * f))
            attributed += f
        if unnamed:
            notes.append(f"{h['symbol']}: {unnamed} disclosed holding(s) without a "
                         "ticker; names are not matched, so their weight stays undisclosed")
        undisclosed += v * max(0.0, 1.0 - attributed)
    out = []
    for e in stocks.values():
        via_total = sum(x[1] for x in e["via"])
        eff = e["direct"] + via_total
        out.append({
            "symbol": e["symbol"], "name": e["name"],
            "effective_value": _r(eff, 2), "effective_pct": _pct(eff, base),
            "direct_pct": _pct(e["direct"], base),
            "via": [{"etf": etf, "pct_of_portfolio": _pct(val, base)}
                    for etf, val in sorted(e["via"])],
            "overlap": bool((e["direct"] > 0 and len(e["via"]) >= 1) or len(e["via"]) >= 2),
            "_eff": eff})
    out.sort(key=lambda s: (-s["_eff"], s["symbol"]))
    for s in out:
        s.pop("_eff")
    return {"stocks": out, "undisclosed_pct": _pct(undisclosed, base),
            "funds_without_holdings": sorted(without),
            "lower_bound_note": LOWER_BOUND_NOTE}


def _lookthrough_buckets(priced, base, notes_sink) -> list:
    """Values that partition the priced portfolio for look-through HHI:
    each look-through stock, each fund's undisclosed remainder (one bucket
    per fund) and each holding of unknown type."""
    buckets: dict = {}
    for h in priced:
        qt = h.get("quote_type")
        v = h["market_value"]
        if qt == "equity":
            k = ("stock", norm_symbol(h["symbol"]))
            buckets[k] = buckets.get(k, 0.0) + v
        elif qt == "etf":
            rows = _top_holdings(h, notes_sink) or []
            attributed = 0.0
            for sym, _name, f in rows:
                if sym is None:
                    continue
                k = ("stock", sym)
                buckets[k] = buckets.get(k, 0.0) + v * f
                attributed += f
            buckets[("fund_rest", h["symbol"])] = v * max(0.0, 1.0 - attributed)
        else:
            buckets[("other", h["symbol"])] = v
    return list(buckets.values())


# --------------------------------------------------------------------------- #
# §3.2 Concentration
# --------------------------------------------------------------------------- #
def concentration(snapshot, alloc=None) -> dict:
    as_of = snapshot["as_of"]
    alloc = alloc or allocation(snapshot)
    th, notes = thresholds_from(snapshot.get("config"))
    holdings = snapshot.get("holdings") or []
    empty = dict(largest=None, top3_pct=None, hhi=None, hhi_points=None,
                 effective_holdings=None, lookthrough_hhi=None,
                 max_single_stock_lookthrough=None, max_sector_lookthrough=None,
                 flags=[], thresholds=th)
    sources = {"weights": "allocation (ledger × yahoo:quote)", "hhi": "calculated",
               "lookthrough": "allocation look-through (company_package)",
               "thresholds": "config"}
    if not holdings:
        return _section(as_of, **empty, sources=sources,
                        notes=notes + ["No holdings in the portfolio"])
    if alloc.get("total_value") is None:
        return _section(as_of, **empty, sources=sources, notes=notes + [
            "concentration needs a price for every holding; figures are None "
            "(see allocation partial note)"])
    rows = [r for r in alloc["by_holding"] if r["market_value"] is not None]
    total = sum(r["market_value"] for r in rows)
    w = [r["market_value"] / total for r in rows]
    hhi = sum(x * x for x in w)
    largest = {"symbol": rows[0]["symbol"], "weight_pct": rows[0]["weight_pct"]}
    top3 = _r(sum(w[:3]) * 100.0)
    priced = [h for h in holdings if h.get("market_value") is not None]
    sink: list = []
    buckets = _lookthrough_buckets(priced, total, sink)
    lt_hhi = sum((b / total) ** 2 for b in buckets)
    stocks = (alloc.get("lookthrough") or {}).get("stocks") or []
    max_stock = ({"symbol": stocks[0]["symbol"], "effective_pct": stocks[0]["effective_pct"],
                  "lower_bound": True} if stocks else None)
    secs = {k: v for k, v in (alloc.get("by_sector_lookthrough") or {}).items()
            if k != sectors.UNCLASSIFIED and v is not None}
    max_sec = None
    if secs:
        k = sorted(secs.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        max_sec = {"sector": k[0], "pct": k[1]}
    if (alloc.get("by_sector_lookthrough") or {}).get(sectors.UNCLASSIFIED):
        notes.append("max_sector_lookthrough excludes the Unclassified bucket")

    flags = []

    def flag(metric, value, text):
        if value is not None and value > th[metric]:
            flags.append({"metric": metric, "value": value, "threshold": th[metric],
                          "text": text})

    flag("largest_position_pct", largest["weight_pct"],
         f"Largest position {_fmt_pct(largest['weight_pct'])} is above the "
         f"{_fmt_threshold(th['largest_position_pct'])}% threshold")
    flag("top3_pct", top3, f"Top 3 positions {_fmt_pct(top3)} are above the "
         f"{_fmt_threshold(th['top3_pct'])}% threshold")
    flag("hhi", _r(hhi, 6), f"HHI {hhi:.3f} ({round(hhi * 10000):,} points) is above the "
         f"{_fmt_threshold(th['hhi'])} threshold")
    if max_stock:
        flag("single_stock_lookthrough_pct", max_stock["effective_pct"],
             f"Look-through exposure to {max_stock['symbol']} "
             f"{_fmt_pct(max_stock['effective_pct'])} (lower bound) is above the "
             f"{_fmt_threshold(th['single_stock_lookthrough_pct'])}% threshold")
    if max_sec:
        flag("sector_lookthrough_pct", max_sec["pct"],
             f"Look-through sector {max_sec['sector']} {_fmt_pct(max_sec['pct'])} is above "
             f"the {_fmt_threshold(th['sector_lookthrough_pct'])}% threshold")
    n = len(holdings)
    if 1.0 / n > th["hhi"]:
        notes.append(f"Small portfolio ({n} holdings): with this few positions the "
                     "concentration thresholds are exceeded by construction "
                     f"(minimum HHI 1/{n}).")
    return _section(
        as_of, largest=largest, top3_pct=top3, hhi=_r(hhi, 6),
        hhi_points=int(round(hhi * 10000)), effective_holdings=_r(1.0 / hhi),
        lookthrough_hhi=_r(lt_hhi, 6), max_single_stock_lookthrough=max_stock,
        max_sector_lookthrough=max_sec, flags=flags, thresholds=th,
        sources=sources, notes=notes)
