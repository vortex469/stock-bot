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
from .portfolio import HELD_EPS, PortfolioDB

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

OVERDUE_REASON = ("no distribution in market data for more than 1.5 payment intervals "
                  "(possible data lag or pause)")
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


def split_factor(txs, sym, on_date) -> float:
    """Product of the ledger SPLIT ratios of ``sym`` dated after ``on_date``.
    Provider closes and distributions are split-adjusted (yahoo history,
    auto_adjust=False still adjusts for splits); ledger shares before a split
    are not. ledger shares × this factor = shares on the provider's basis
    (review V1). ``txs`` is already cut at as_of (P5)."""
    f = 1.0
    for t in txs:
        if (t["symbol"] == sym and t["tx_type"] == "SPLIT" and t["date"] > on_date
                and float(t["quantity"] or 0.0) > 0):
            f *= float(t["quantity"])
    return f


def adjusted_shares_on(txs, sym, on_date) -> float:
    """shares_on() on the provider's split-adjusted basis (see split_factor)."""
    return shares_on(txs, sym, on_date) * split_factor(txs, sym, on_date)


def thresholds_from(config) -> tuple[dict, list]:
    """Validated thresholds (§3.2): 0 < pct <= 100, 0 < hhi <= 1. Any invalid
    or unknown entry -> the defaults for the whole set + a note."""
    if config is None:
        return dict(DEFAULT_THRESHOLDS), []
    if isinstance(config, dict) and config.get("__invalid__"):
        return dict(DEFAULT_THRESHOLDS), ["thresholds: config file unreadable; defaults used"]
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
            + "; total value is not shown and weights cover priced holdings only "
            "(coverage_pct values unpriced holdings at cost basis)")
    base = priced_total or None

    by_holding = []
    for h in sorted(priced, key=lambda x: (-x["market_value"], x["symbol"])):
        by_holding.append({"symbol": h["symbol"], "market_value": _r(h["market_value"], 2),
                           "weight_pct": _pct(h["market_value"], base),
                           "quote_type": h.get("quote_type"), "category": _category(h),
                           "price": h.get("price"), "price_source": h.get("price_source"),
                           "price_time_utc": h.get("price_time_utc")})
    for h in sorted(unpriced, key=lambda x: x["symbol"]):
        by_holding.append({"symbol": h["symbol"], "market_value": None, "weight_pct": None,
                           "quote_type": h.get("quote_type"), "category": _category(h),
                           "price": None, "price_source": None, "price_time_utc": None})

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
                notes.append(f"{h['symbol']}: "
                             + ("no sector in the company profile" if raw is None
                                else f"sector {raw!r} unknown")
                             + f"; {sectors.UNCLASSIFIED}")
                lab = sectors.UNCLASSIFIED
            direct[lab] = direct.get(lab, 0.0) + v
            look[lab] = look.get(lab, 0.0) + v
        else:
            direct[sectors.UNCLASSIFIED] = direct.get(sectors.UNCLASSIFIED, 0.0) + v
            look[sectors.UNCLASSIFIED] = look.get(sectors.UNCLASSIFIED, 0.0) + v
            notes.append(f"{h['symbol']}: instrument type unknown; "
                         f"{sectors.UNCLASSIFIED}")

    def pcts(d, b=None):
        b = base if b is None else b
        return {k: _pct(v, b) for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))}

    look.setdefault(sectors.UNCLASSIFIED, 0.0)
    lt = _lookthrough(priced, base, notes)
    sources = {"market_value": _ledger_quotes(holdings), "weights": "calculated",
               "category": "company_package", "sector": "company_package",
               "sector_weightings": "company_package (yahoo:funds_data)",
               "top_holdings": "company_package (yahoo:funds_data)",
               "by_etf_category": "calculated (% of ETF value, priced ETFs)"}
    return _section(
        as_of, total_value=total_value, coverage_pct=coverage, by_holding=by_holding,
        by_asset_type={k: _pct(v, base) for k, v in by_type.items()},
        by_etf_category=pcts(by_cat, by_type["etf"]), by_sector_direct=pcts(direct),
        by_sector_lookthrough=pcts(look), lookthrough=lt, sources=sources,
        errors=errors, notes=notes)


NESTED_FUND_NOTE = "nested fund, not looked through"
_FUND_NAME = re.compile(r"\b(ETF|ETN|FUND)S?\b", re.IGNORECASE)


def _is_fund(sym, name, held_etfs, held_equities) -> bool:
    """A disclosed holding that is itself a fund: a held ETF, or a provider
    name saying ETF / ETN / Fund (A-2026-12-20-2; no extra fetch). A held
    equity is always a stock."""
    if sym in held_equities:
        return False
    return sym in held_etfs or bool(isinstance(name, str) and _FUND_NAME.search(name))


def _lookthrough(priced, base, notes) -> dict | None:
    if not base:
        return None
    stocks: dict = {}
    held_etfs = {norm_symbol(h["symbol"]) for h in priced if h.get("quote_type") == "etf"}
    held_eq = {norm_symbol(h["symbol"]) for h in priced if h.get("quote_type") == "equity"}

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
    funds = []
    for e in stocks.values():
        via_total = sum(x[1] for x in e["via"])
        eff = e["direct"] + via_total
        fund = _is_fund(e["symbol"], e["name"], held_etfs, held_eq)
        if fund:
            funds.append(e["symbol"])
        out.append({
            "symbol": e["symbol"], "name": e["name"],
            "kind": "fund" if fund else "stock",
            "note": NESTED_FUND_NOTE if fund else None,
            "effective_value": _r(eff, 2), "effective_pct": _pct(eff, base),
            "direct_pct": _pct(e["direct"], base),
            "via": [{"etf": etf, "pct_of_portfolio": _pct(val, base)}
                    for etf, val in sorted(e["via"])],
            "overlap": bool((e["direct"] > 0 and len(e["via"]) >= 1) or len(e["via"]) >= 2),
            "_eff": eff})
    out.sort(key=lambda s: (-s["_eff"], s["symbol"]))
    for s in out:
        s.pop("_eff")
    if funds:
        notes.append(f"look-through: {len(funds)} disclosed holding(s) are themselves funds "
                     f"({', '.join(sorted(funds))}); listed as funds, {NESTED_FUND_NOTE}")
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


def _ledger_quotes(holdings) -> str:
    """"ledger × yahoo:quote", naming every source the prices came from."""
    used = sorted({h.get("price_source") for h in holdings or []
                   if str(h.get("price_source")).endswith(":quote")})
    text = "ledger × " + (" + ".join(used) or "yahoo:quote")
    why = sorted({h["price_fallback"] for h in holdings or [] if h.get("price_fallback")})
    if why:
        from .schwab import MESSAGES

        text += " (not from Schwab: " + "; ".join(MESSAGES.get(c, c) for c in why) + ")"
    return text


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
    sources = {"weights": f"allocation ({_ledger_quotes(holdings)})", "hhi": "calculated",
               "lookthrough": "allocation look-through (company_package)",
               "thresholds": "config"}
    if not holdings:
        return _section(as_of, **empty, sources=sources,
                        notes=notes + ["No holdings in the portfolio"])
    if alloc.get("total_value") is None:
        return _section(as_of, **empty, sources=sources, notes=notes + [
            "concentration needs a price for every holding; figures are not shown "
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
    stocks = [s for s in (alloc.get("lookthrough") or {}).get("stocks") or []
              if s.get("kind", "stock") == "stock"]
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


# --------------------------------------------------------------------------- #
# §3.3 Income
# --------------------------------------------------------------------------- #
def _days_before(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) - timedelta(days=days)).isoformat()


def _recorded_income(txs, dists, lo, hi) -> dict:
    """Ledger income with ex-date in (lo, hi], per symbol and dist_type
    (the replay's rules: unpaired distributions × shares on the ex-date;
    DIVIDEND cash as stored, typed by its paired distribution; a DIVIDEND
    without a distribution row counts as ordinary, as the replay does)."""
    out: dict = {}
    kind = {"dividend": "ordinary", "return_of_capital": "return_of_capital",
            "unknown": "unknown"}
    for sym in sorted({r["symbol"] for r in txs} | {r["symbol"] for r in dists}):
        t, d = _sym_rows(txs, dists, sym)
        pairs = PortfolioDB._pair_dividends(t, d)
        paired = {x["id"] for x in pairs.values()}
        acc = {"ordinary": 0.0, "return_of_capital": 0.0, "unknown": 0.0}
        for row in d:
            ex = row.get("ex_date")
            if row["id"] in paired or not ex or not (lo < ex <= hi):
                continue
            acc[kind.get(row["dist_type"], "unknown")] += \
                float(row["amount_per_share"]) * shares_on(t, sym, ex)
        for row in t:
            if row["tx_type"] != "DIVIDEND" or not (lo < row["date"] <= hi):
                continue
            p = pairs.get(row["id"])
            k = kind.get(p["dist_type"], "unknown") if p is not None else "ordinary"
            acc[k] += float(row["amount"] or 0.0)
        out[sym] = acc
    return out


def _option_income(h) -> bool:
    if h.get("quote_type") != "etf":
        return False
    if _category(h) == OPTION_INCOME_CATEGORY:
        return True
    ty = (_divs(h) or {}).get("trailing_yield")
    return isinstance(ty, (int, float)) and not isinstance(ty, bool) \
        and ty >= OPTION_INCOME_YIELD_PCT


def income(snapshot) -> dict:
    as_of = snapshot["as_of"]
    holdings = snapshot.get("holdings") or []
    lo = _days_before(as_of, 365)
    notes: list = []
    errors: list = []
    sources = {"ttm_recorded": "ledger", "ttm_market": "company_package × ledger shares",
               "forward": "company_package × ledger shares", "calendar": "company_package",
               "yield_on_cost": "calculated (ledger cost basis)"}
    if not holdings:
        return _section(as_of, ttm_recorded=None, ttm_market=None, forward=None,
                        yield_on_cost_pct=None, by_holding=[], calendar=[],
                        sources=sources, notes=["No holdings in the portfolio"])
    txs, dists = _ledger(snapshot)
    rec = _recorded_income(txs, dists, lo, as_of)
    tot = {k: sum(v[k] for v in rec.values()) for k in ("ordinary", "return_of_capital", "unknown")}
    ttm_recorded = {"total": _r(sum(tot.values()), 2), "ordinary": _r(tot["ordinary"], 2),
                    "return_of_capital": _r(tot["return_of_capital"], 2),
                    "unknown": _r(tot["unknown"], 2), "window": {"from": lo, "to": as_of}}
    ob = snapshot.get("opening_balance") or {}
    if ob.get("present") and ob.get("date") and lo < ob["date"] <= as_of:
        notes.append(f"ttm_recorded: the ledger starts with an opening-balance import on "
                     f"{ob['date']}; income received before that date is not in the ledger")
    roc_syms = {r["symbol"] for r in dists if r.get("dist_type") == "return_of_capital"
                and lo < (r.get("ex_date") or "") <= as_of}

    by_holding, calendar = [], []
    total_value = sum(h["market_value"] for h in holdings if h.get("market_value") is not None)
    cov_fwd = cov_mkt = 0.0
    sum_pt = sum_lo = sum_hi = sum_mkt = 0.0
    cost_fwd = cost_mkt = 0.0
    cost_all = sum(h.get("cost_basis") or 0.0 for h in holdings)
    exc_fwd: list = []          # A-2026-12-20-2 item 3: who is outside yield on cost
    exc_mkt: list = []
    any_roc_unknown_note = False
    for h in sorted(holdings, key=lambda x: x["symbol"]):
        sym = h["symbol"]
        hn: list = []
        row = {"symbol": sym, "frequency": None, "variable": False, "last_amount": None,
               "last_ex_date": None, "forward_point": None, "forward_low": None,
               "forward_high": None, "ttm_market": None,
               # nothing recorded in the window -> None (not 0), as for non-payers
               "ttm_recorded": _r(sum(rec.get(sym, {}).values()), 2) or None,
               "yoc_forward_pct": None, "current_yield_pct": None, "roc_status": None,
               "notes": hn}
        mv = h.get("market_value")
        cost = h.get("cost_basis")
        block = _divs(h)
        if block is None:
            hn.append("distribution data unavailable (company package dividends block "
                      "missing); income figures not available")
            for lst in (exc_fwd, exc_mkt):
                lst.append({"symbol": sym, "reason": "distribution data unavailable"})
            by_holding.append(row)
            continue
        ds = sorted(({"ex_date": x["ex_date"], "amount": float(x["amount"])}
                     for x in block.get("distributions") or []
                     if isinstance(x, dict) and x.get("ex_date") and x["ex_date"] <= as_of
                     and isinstance(x.get("amount"), (int, float))),
                    key=lambda x: x["ex_date"])
        if not ds:
            hn.append("no distributions in market data (non-payer); no income figures")
            if mv is not None:
                cov_fwd += mv
                cov_mkt += mv
                cost_fwd += cost or 0.0
                cost_mkt += cost or 0.0
            else:
                for lst in (exc_fwd, exc_mkt):
                    lst.append({"symbol": sym, "reason": "no price"})
            by_holding.append(row)
            continue
        shares = h["shares"]
        freq = block.get("frequency")
        row["frequency"] = freq
        row["last_amount"] = _r(ds[-1]["amount"], 6)
        row["last_ex_date"] = ds[-1]["ex_date"]
        row["roc_status"] = "recorded" if sym in roc_syms else "unknown"
        if _option_income(h):
            hn.append(ROC_UNKNOWN_NOTE)
            any_roc_unknown_note = True
        # ttm market: each ex-date in the window × shares held that day
        mkt = sum(x["amount"] * adjusted_shares_on(txs, sym, x["ex_date"]) for x in ds
                  if lo < x["ex_date"] <= as_of)
        row["ttm_market"] = _r(mkt, 2)
        if mv is not None:
            cov_mkt += mv
            cost_mkt += cost or 0.0
            sum_mkt += mkt
        else:
            exc_mkt.append({"symbol": sym, "reason": "no price"})
        # forward
        ppy = PAYMENTS_PER_YEAR.get(freq)
        variable = block.get("variable_distributions")
        if variable is None:
            hn.append("distribution variability undetermined in market data; treated as stable")
        row["variable"] = variable is True
        if ppy is None:
            hn.append(f"forward income: payment frequency {freq or 'undetermined'}; "
                      "not estimated")
            exc_fwd.append({"symbol": sym,
                            "reason": f"payment frequency {freq or 'undetermined'}"})
        elif (date.fromisoformat(as_of) - date.fromisoformat(ds[-1]["ex_date"])).days \
                > 1.5 * INTERVAL_DAYS[freq]:
            hn.append(f"forward income: {OVERDUE_REASON} (last ex-date {ds[-1]['ex_date']}, "
                      f"{freq}); not estimated")
            exc_fwd.append({"symbol": sym, "reason": OVERDUE_REASON})
        else:
            pt = ds[-1]["amount"] * ppy * shares
            if variable is True:
                last12 = [x["amount"] for x in ds[-12:]]
                low, high = min(last12) * ppy * shares, max(last12) * ppy * shares
                hn.append(f"variable payer: range from the last {len(last12)} distributions")
            else:
                low = high = pt
            row.update(forward_point=_r(pt, 2), forward_low=_r(low, 2), forward_high=_r(high, 2))
            row["yoc_forward_pct"] = _pct(pt, cost) if cost else None
            row["current_yield_pct"] = _pct(pt, mv) if mv else None
            if mv is not None:
                cov_fwd += mv
                cost_fwd += cost or 0.0
                sum_pt += pt
                sum_lo += low
                sum_hi += high
            else:
                exc_fwd.append({"symbol": sym, "reason": "no price"})
        # calendar: provider-stated dates only
        up = block.get("upcoming") or {}
        ex = up.get("ex_dividend_date")
        if isinstance(ex, str) and ex >= as_of:
            pay = up.get("dividend_date")
            calendar.append({"symbol": sym, "ex_date": ex,
                             "pay_date": pay if isinstance(pay, str) and pay >= ex else None,
                             "source": "company_package (yahoo:calendar)",
                             "status": "announced"})
        else:
            calendar.append({"symbol": sym, "ex_date": None, "pay_date": None,
                             "source": None, "status": "not announced"})
        by_holding.append(row)

    def cov(v):
        return _pct(v, total_value) if total_value else None

    fwd_cov, mkt_cov = cov(cov_fwd), cov(cov_mkt)
    forward = {"point": _r(sum_pt, 2) if cov_fwd else None,
               "low": _r(sum_lo, 2) if cov_fwd else None,
               "high": _r(sum_hi, 2) if cov_fwd else None, "coverage_pct": fwd_cov}
    # A-2026-12-20-2 item 4: shares exist in the ledger only from the opening import
    counts_from = ob["date"] if ob.get("present") and ob.get("date") \
        and lo < ob["date"] <= as_of else None
    ttm_market = {"total": _r(sum_mkt, 2) if cov_mkt else None, "coverage_pct": mkt_cov,
                  "counts_from": counts_from}
    if counts_from:
        notes.append(f"ttm_market: only ex-dates on/after the opening-balance date "
                     f"{counts_from} count (the ledger holds no shares before it)")
    if fwd_cov is not None and fwd_cov < 100.0 and cov_fwd:
        notes.append(f"forward: partial sum over {fwd_cov:.1f}% of portfolio value "
                     "(holdings without a usable payment pattern or price excluded)")
    if mkt_cov is not None and mkt_cov < 100.0 and cov_mkt:
        notes.append(f"ttm_market: partial sum over {mkt_cov:.1f}% of portfolio value")
    if any(h.get("market_value") is None for h in holdings):
        notes.append("holdings without a price are excluded from portfolio income sums "
                     "and coverage")
    yoc = {"forward": _pct(sum_pt, cost_fwd) if cov_fwd and cost_fwd else None,
           "ttm_market": _pct(sum_mkt, cost_mkt) if cov_mkt and cost_mkt else None,
           # nothing covered -> None (not 0); the excluded lists say why (P2)
           "coverage_pct": {"forward": _pct(cost_fwd, cost_all) if cost_fwd and cost_all
                            else None,
                            "ttm_market": _pct(cost_mkt, cost_all) if cost_mkt and cost_all
                            else None},
           "excluded": {"forward": exc_fwd, "ttm_market": exc_mkt}}
    if exc_fwd and yoc["forward"] is not None:
        notes.append(f"yield on cost (forward): covers {yoc['coverage_pct']['forward']:.1f}% "
                     "of cost basis; excluded: " + ", ".join(
                         f"{e['symbol']} ({e['reason']})" for e in exc_fwd))
    if ob.get("present"):
        notes.append("yield on cost: cost basis from the opening-balance import is the "
                     "broker's basis")
    if any_roc_unknown_note:
        notes.append(ROC_UNKNOWN_NOTE)
    if tot["return_of_capital"]:
        notes.append("return of capital shown separately where the ledger records it "
                     "(dist_type return_of_capital)")
    if not any(c["status"] == "announced" for c in calendar) and calendar:
        notes.append("calendar: no upcoming ex-dates stated by the provider")
    calendar.sort(key=lambda c: (c["status"] != "announced", c["ex_date"] or "", c["symbol"]))
    return _section(as_of, ttm_recorded=ttm_recorded, ttm_market=ttm_market, forward=forward,
                    yield_on_cost_pct=yoc, by_holding=by_holding, calendar=calendar,
                    sources=sources, errors=errors, notes=notes)


# --------------------------------------------------------------------------- #
# §3.4 Performance
# --------------------------------------------------------------------------- #
def _series(snapshot, sym, key, as_of) -> dict:
    h = (snapshot.get("histories") or {}).get(sym) or {}
    s = h.get(key) or {}
    return {d: float(v) for d, v in s.items()
            if d <= as_of and isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and (key == "distributions" or v > 0)}


def opening_balance(snapshot, txs) -> tuple[bool, str | None]:
    ob = snapshot.get("opening_balance") or {}
    dates = sorted(t["date"] for t in txs
                   if t["tx_type"] == "BUY" and (t.get("note") or "") == OPENING_NOTE)
    as_of = snapshot.get("as_of") or "9999-12-31"
    cands = [d for d in [ob.get("date") if ob.get("present") else None] + dates[:1]
             if d and d <= as_of]
    # present only with a date on or before as_of: the frozen text needs a
    # date, and rows after as_of change nothing (P5, review V3)
    when = min(cands) if cands else None
    return when is not None, when


def opening_balance_limitation(when) -> str:
    return (f"{OPENING_BALANCE_NOTE_PREFIX} {when}. Returns, distributions and trades "
            "before that date are not in the ledger, and cost basis comes from the "
            "broker's export.")


def dollar_gain(snapshot) -> tuple[float | None, list]:
    """The /api/portfolio total P&L (market value + realized + distributions
    + ROC − invested) from the ledger as of as_of and the snapshot prices."""
    txs, dists = _ledger(snapshot)
    prices = {h["symbol"]: h.get("price") for h in snapshot.get("holdings") or []}
    mv = realized = income_ = invested = 0.0
    missing = []
    for sym in sorted({r["symbol"] for r in txs} | {r["symbol"] for r in dists}):
        t, d = _sym_rows(txs, dists, sym)
        r = PortfolioDB._replay_rows(t, d)
        invested += r["total_cost"]
        realized += r["realized_pnl"]
        income_ += r["dividends_received"] + r["roc_received"]
        if r["shares"] > HELD_EPS:
            p = prices.get(sym)
            if p is None:
                missing.append(sym)
            else:
                mv += r["shares"] * p
    if missing:
        return None, [f"dollar_gain: no price for {', '.join(missing)}; not calculated"]
    return mv + realized + income_ - invested, []


def performance(snapshot, start=None) -> dict:
    as_of = snapshot["as_of"]
    bench = snapshot.get("benchmark") or "SPY"
    notes: list = []
    errors: list = []
    sources = {"closes": "yahoo:history (split-adjusted, not dividend-adjusted)",
               "distributions": "yahoo:history × ledger shares", "flows": "ledger",
               "dollar_gain": f"{_ledger_quotes(snapshot.get('holdings'))} (same formula as /api/portfolio)",
               "benchmark": f"yahoo:history ({bench})"}
    txs, _ = _ledger(snapshot)
    trades = sorted((t for t in txs if t["tx_type"] in ("BUY", "SELL", "SPLIT")),
                    key=lambda t: (t["date"], t["id"]))
    present, ob_date = opening_balance(snapshot, txs)
    limitations = [opening_balance_limitation(ob_date)] if present else []
    empty = dict(window=None, portfolio=None, benchmark=None, difference_pct_points=None,
                 series=None, history_limited=present, limitations=limitations)
    if not trades:
        return _section(as_of, **empty, sources=sources,
                        notes=["No holdings in the portfolio"])
    first = next(t["date"] for t in trades if t["tx_type"] == "BUY")
    win_start = max(first, start) if start else first
    if start and start < first:
        notes.append(f"start {start} is before the first ledger transaction; clamped to {first}")
    spy = _series(snapshot, bench, "close", as_of)
    cal = sorted(d for d in spy if win_start <= d <= as_of)

    def too_short(trading_days: int, why: list, end=as_of) -> dict:
        # Returns need >= 2 trading days; dollar_gain does not (it is the
        # /api/portfolio total P&L), so it is still reported (§3.4, P2).
        # `end` is where the computable window stops (None: cut on day one).
        dg_, dg_notes_ = dollar_gain(snapshot)
        return _section(
            as_of, window={"start": win_start, "end": end, "trading_days": trading_days},
            portfolio={"twr_pct": None, "twr_annualized_pct": None,
                       "dollar_gain": _r(dg_, 2), "distributions_received": None},
            benchmark={"symbol": bench, "twr_pct": None, "twr_annualized_pct": None,
                       "same_flows_value": None, "same_flows_gain": None},
            difference_pct_points=None, series=None,
            history_limited=present, limitations=limitations,
            sources=sources, errors=errors, notes=notes + why + dg_notes_)

    if not spy:
        errors.append(f"benchmark {bench} closes unavailable")
        return _section(as_of, **empty, sources=sources, errors=errors,
                        notes=notes + ["performance needs the benchmark trading calendar; not calculated"])
    if len(cal) < 2:
        return too_short(len(cal), [
            f"window {win_start} → {as_of} has fewer than 2 {bench} trading days; "
            "returns, distributions received and comparisons not calculated"])
    syms = sorted({t["symbol"] for t in trades})
    closes = {s: _series(snapshot, s, "close", as_of) for s in syms}
    dist = {s: _series(snapshot, s, "distributions", as_of) for s in syms}
    spy_d = _series(snapshot, bench, "distributions", as_of)

    # trades on a non-trading day settle on the next calendar day in `cal`
    pending = list(trades)
    shares = {s: 0.0 for s in syms}             # ledger basis
    splits = {s: sorted((t["date"], float(t["quantity"])) for t in trades
                        if t["symbol"] == s and t["tx_type"] == "SPLIT"
                        and float(t["quantity"] or 0.0) > 0) for s in syms}

    def adj(s, day):
        """ledger shares of s on `day` on the provider's split-adjusted basis
        (closes/distributions are adjusted for splits after `day`; review V1)."""
        f = 1.0
        for sd, ratio in splits[s]:
            if sd > day:
                f *= ratio
        return shares[s] * f
    last_px: dict = {}
    stale: dict = {}

    def apply_until(day, flows):
        while pending and pending[0]["date"] <= day:
            t = pending.pop(0)
            s, q = t["symbol"], float(t["quantity"] or 0.0)
            if t["tx_type"] == "BUY":
                shares[s] += q
                flows.append(q * float(t["price"]) + float(t["fees"] or 0.0))
            elif t["tx_type"] == "SELL":
                shares[s] -= q
                flows.append(-(q * float(t["price"]) - float(t["fees"] or 0.0)))
            elif q > 0:
                shares[s] *= q

    # flows before the window start are part of the starting value
    pre: list = []
    apply_until(cal[0], pre)
    days, pidx, bidx = [], [], []
    v_prev = None
    level = blevel = 1.0
    dist_received = 0.0
    sf_n = sf_cash = sf_net = 0.0
    sf_note = False
    cut = None
    for i, d in enumerate(cal):
        flows: list = [] if i else pre
        if i:
            apply_until(d, flows)
        v = 0.0
        gap = None
        for s in syms:
            if d in closes[s]:
                last_px[s], stale[s] = closes[s][d], 0
            elif s in last_px:
                stale[s] = stale.get(s, 0) + 1
            if shares[s] > HELD_EPS:
                if s not in last_px or stale.get(s, 0) > MAX_CARRY_DAYS:
                    gap = s
                    break
                v += adj(s, d) * last_px[s]
        if gap:
            cut = (d, gap)
            break
        dd = sum(dist[s].get(d, 0.0) * adj(s, d) for s in syms)
        f = sum(flows)
        px = spy[d]
        if i == 0:
            if start and start > first:
                sf_n, sf_net = v / px, v        # seed the replay with the starting value
            else:
                sf_n, sf_net = f / px, f
        else:
            r = (v + dd - f) / v_prev - 1.0 if v_prev else 0.0
            level *= 1.0 + r
            dist_received += dd
            blevel *= (px + spy_d.get(d, 0.0)) / spy[cal[i - 1]]
            if f:
                if f < 0 and -f / px > sf_n:
                    # the sale exceeds the replayed SPY position: close it and
                    # count only the dollars it held (review V2), no short
                    sf_net -= sf_n * px
                    sf_n, sf_note = 0.0, True
                else:
                    sf_n += f / px
                    sf_net += f
            sf_cash += spy_d.get(d, 0.0) * sf_n
        days.append(d)
        pidx.append(_r(100.0 * level, 4))
        bidx.append(_r(100.0 * blevel, 4))
        v_prev = v
    if cut:
        notes.append(f"window cut at {cut[0]}: no close for {cut[1]} within "
                     f"{MAX_CARRY_DAYS} trading days")
    if len(days) < 2:
        return too_short(len(days), ["window has fewer than 2 trading days; returns, "
                                     "distributions received and comparisons not calculated"],
                         end=days[-1] if days else None)
    end = days[-1]
    span = (date.fromisoformat(end) - date.fromisoformat(days[0])).days
    twr = level - 1.0
    btwr = blevel - 1.0

    def ann(x):
        return _r(((1.0 + x) ** (365.0 / span) - 1.0) * 100.0) if span >= 365 else None

    if span < 365:
        notes.append("returns not annualized: window shorter than 365 days")
    dg, dg_notes = dollar_gain(snapshot)
    notes.extend(dg_notes)
    sf_value = sf_n * spy[end] + sf_cash
    if sf_note:
        notes.append(f"same-flows {bench}: a sale exceeded the replayed {bench} position; "
                     "the position was closed (no short position)")
    trading_days = len(days)
    comparable = trading_days >= MIN_COMPARE_DAYS
    if not comparable:
        notes.append("window too short to compare (fewer than "
                     f"{MIN_COMPARE_DAYS} trading days); comparisons not calculated")
    notes.append("distributions: market-data ex-date amounts × shares held that day; "
                 "cash, not reinvested unless the ledger records the purchase")
    return _section(
        as_of,
        window={"start": days[0], "end": end, "trading_days": trading_days},
        portfolio={"twr_pct": _r(twr * 100.0), "twr_annualized_pct": ann(twr),
                   "dollar_gain": _r(dg, 2), "distributions_received": _r(dist_received, 2)},
        benchmark={"symbol": bench,
                   "twr_pct": _r(btwr * 100.0) if comparable else None,
                   "twr_annualized_pct": ann(btwr) if comparable else None,
                   "same_flows_value": _r(sf_value, 2) if comparable else None,
                   "same_flows_gain": _r(sf_value - sf_net, 2) if comparable else None},
        difference_pct_points=_r((twr - btwr) * 100.0) if comparable else None,
        series={"dates": days, "portfolio_index": pidx, "benchmark_index": bidx},
        history_limited=present, limitations=limitations,
        sources=sources, errors=errors, notes=notes)


# --------------------------------------------------------------------------- #
# §3.5 Risk (current mix)
# --------------------------------------------------------------------------- #
RISK_METHOD = (
    "Current mix: today's market-value weights applied to each included "
    "holding's historical daily total returns (dividend-adjusted closes), "
    "rebalanced daily to constant weights. This describes how the current "
    "holdings moved together; it is not the realized history of the account.")


def lookback_start(as_of: str, lookback: str) -> str:
    if lookback not in LOOKBACK_YEARS:
        raise ValueError(f"lookback must be one of {sorted(LOOKBACK_YEARS)}, got {lookback!r}")
    d = date.fromisoformat(as_of)
    y = d.year - LOOKBACK_YEARS[lookback]
    try:
        return d.replace(year=y).isoformat()
    except ValueError:                       # 29 Feb -> 28 Feb
        return d.replace(year=y, day=28).isoformat()


def _mean(xs):
    return math.fsum(xs) / len(xs)


def _cov(xs, ys):
    mx, my = _mean(xs), _mean(ys)
    return math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)


def _returns_on(series: dict, dates: list) -> list:
    return [series[dates[i]] / series[dates[i - 1]] - 1.0 for i in range(1, len(dates))]


def _pearson(a: dict, b: dict, lo: str, hi: str):
    common = sorted(d for d in a if lo <= d <= hi and d in b)
    if len(common) - 1 < MIN_CORR_OVERLAP:
        return None
    ra, rb = _returns_on(a, common), _returns_on(b, common)
    va, vb = _cov(ra, ra), _cov(rb, rb)
    if va <= 0 or vb <= 0:
        return None
    return _r(_cov(ra, rb) / math.sqrt(va * vb), 6)


def _period_returns(dates, rets, key, lo, hi):
    """Compounded mix return per COMPLETE period (all of its calendar days
    inside [lo, hi]); key(d) -> (label, period_first_day, period_last_day)."""
    acc: dict = {}
    for d, r in zip(dates, rets):
        label, first, last = key(d)
        if first < lo or last > hi:
            continue
        acc[label] = acc.get(label, 1.0) * (1.0 + r)
    return {k: v - 1.0 for k, v in acc.items()}


def _month_key(d):
    y, m = int(d[:4]), int(d[5:7])
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return f"{y:04d}-{m:02d}", f"{y:04d}-{m:02d}-01", (nxt - timedelta(days=1)).isoformat()


def _quarter_key(d):
    y, q = int(d[:4]), (int(d[5:7]) - 1) // 3 + 1
    first = date(y, 3 * q - 2, 1)
    nxt = date(y + (q == 4), (3 * q) % 12 + 1, 1)
    return f"{y:04d}-Q{q}", first.isoformat(), (nxt - timedelta(days=1)).isoformat()


def risk(snapshot, lookback="3y") -> dict:
    as_of = snapshot["as_of"]
    lo = lookback_start(as_of, lookback)
    bench = snapshot.get("benchmark") or "SPY"
    holdings = snapshot.get("holdings") or []
    notes: list = []
    errors: list = []
    sources = {"returns": "yahoo:history (dividend-adjusted closes)",
               "weights": _ledger_quotes(holdings), "benchmark": f"yahoo:history ({bench})"}
    none = dict(lookback=lookback, window=None, weights={}, excluded=[],
                volatility_annual_pct=None, beta_vs_spy=None, max_drawdown=None,
                worst_month=None, worst_quarter=None,
                correlation={"symbols": [], "matrix": [], "min_overlap": MIN_CORR_OVERLAP},
                method=RISK_METHOD)
    if not holdings:
        return _section(as_of, **none, sources=sources, notes=["No holdings in the portfolio"])
    spy = {d: v for d, v in _series(snapshot, bench, "adj_close", as_of).items() if d >= lo}
    series = {h["symbol"]: {d: v for d, v in
                            _series(snapshot, h["symbol"], "adj_close", as_of).items() if d >= lo}
              for h in holdings}
    excluded, incl = [], {}
    for h in sorted(holdings, key=lambda x: x["symbol"]):
        s = h["symbol"]
        if h.get("market_value") is None:
            excluded.append({"symbol": s, "reason": "no price (weight unknown)"})
        elif len(series[s]) < MIN_RISK_DAYS:
            excluded.append({"symbol": s, "reason": f"{len(series[s])} trading days of history "
                             f"in the {lookback} lookback (< {MIN_RISK_DAYS})"})
        else:
            incl[s] = h["market_value"]
    corr_syms = sorted(s for s in series if series[s])
    matrix = []
    for a in corr_syms:
        row = []
        for b in corr_syms:
            row.append((1.0 if len(series[a]) - 1 >= MIN_CORR_OVERLAP else None) if a == b
                       else _pearson(series[a], series[b], lo, as_of))
        matrix.append(row)
    corr = {"symbols": corr_syms, "matrix": matrix, "min_overlap": MIN_CORR_OVERLAP}
    total = sum(h["market_value"] for h in holdings if h.get("market_value") is not None)
    weights = {s: _r(v / sum(incl.values()), 6) for s, v in incl.items()} if incl else {}
    if excluded and total:
        cov_pct = _pct(sum(incl.values()), total)
        notes.append(f"weights renormalized over included holdings ({cov_pct}% of priced "
                     "value); excluded: " + ", ".join(e["symbol"] for e in excluded))
    if not spy:
        errors.append(f"benchmark {bench} history unavailable")
    dates = sorted(d for d in spy if all(d in series[s] for s in incl))
    if not incl or len(dates) < MIN_RISK_DAYS or not spy:
        return _section(as_of, **dict(none, weights=weights, excluded=excluded,
                                      correlation=corr),
                        sources=sources, errors=errors,
                        notes=notes + [f"risk window has fewer than {MIN_RISK_DAYS} common "
                                       "trading days; metrics not calculated"])
    tw = sum(incl.values())
    rets = {s: _returns_on(series[s], dates) for s in incl}
    mix = [math.fsum(incl[s] / tw * rets[s][i] for s in incl) for i in range(len(dates) - 1)]
    spy_r = _returns_on(spy, dates)
    vol = math.sqrt(_cov(mix, mix)) * math.sqrt(252.0)
    var_spy = _cov(spy_r, spy_r)
    beta = _cov(mix, spy_r) / var_spy if var_spy > 0 else None
    # drawdown on the cumulative mix index
    level, peak, peak_d = 1.0, 1.0, dates[0]
    mdd, mdd_peak, mdd_trough = 0.0, dates[0], dates[0]
    levels = {dates[0]: 1.0}
    for d, r in zip(dates[1:], mix):
        level *= 1.0 + r
        levels[d] = level
        if level > peak:
            peak, peak_d = level, d
        dd = level / peak - 1.0
        if dd < mdd:
            mdd, mdd_peak, mdd_trough = dd, peak_d, d
    recovery = None
    if mdd < 0:
        peak_level = levels[mdd_peak]
        recovery = next((d for d in dates if d > mdd_trough and levels[d] >= peak_level), None)
    months = _period_returns(dates[1:], mix, _month_key, dates[0], dates[-1])
    quarters = _period_returns(dates[1:], mix, _quarter_key, dates[0], dates[-1])

    def worst(per):
        if not per:
            return None
        k = min(per, key=lambda x: (per[x], x))
        return {"period": k, "return_pct": _r(per[k] * 100.0)}

    if not months:
        notes.append("no complete calendar month inside the risk window")
    # A-2026-12-20-2 item 2: name the holding(s) whose history starts the window late
    firsts = {s: min(series[s]) for s in incl}
    latest = max(firsts.values())
    limited_by = sorted(s for s, f in firsts.items() if f == latest) \
        if latest > min(spy) else []
    if limited_by:
        notes.append(f"window starts {dates[0]}: limited by {', '.join(limited_by)} history "
                     f"(lookback {lookback} starts {lo})")
    return _section(
        as_of, lookback=lookback,
        window={"start": dates[0], "end": dates[-1], "days": len(dates),
                "lookback_start": lo, "limited_by": limited_by},
        weights=weights, excluded=excluded,
        volatility_annual_pct=_r(vol * 100.0), beta_vs_spy=_r(beta, 4),
        max_drawdown={"pct": _r(mdd * 100.0), "peak": mdd_peak if mdd < 0 else None,
                      "trough": mdd_trough if mdd < 0 else None, "recovery": recovery},
        worst_month=worst(months), worst_quarter=worst(quarters), correlation=corr,
        method=RISK_METHOD, sources=sources, errors=errors, notes=notes)


# --------------------------------------------------------------------------- #
# §3.6 Quality
# --------------------------------------------------------------------------- #
def _distress_flags(dist: dict) -> list:
    """The company page's red chips, same rules and wording (app.js)."""
    flags = []
    if dist.get("burning_cash") is True:
        flags.append("burning cash")
    if dist.get("debt_trend") == "rising":
        flags.append("debt rising")
    n = dist.get("negative_fcf_streak")
    if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0:
        flags.append(f"negative FCF ×{int(n)}")
    return flags


def quality(snapshot) -> dict:
    as_of = snapshot["as_of"]
    holdings = snapshot.get("holdings") or []
    notes: list = []
    sources = {"score": "company_package (fundamental score)",
               "distress": "company_package (health.distress)", "weights": _ledger_quotes(holdings)}
    if not holdings:
        return _section(as_of, weighted_score=None, coverage_pct=None, by_methodology={},
                        holdings=[], distress=[], sources=sources,
                        notes=["No holdings in the portfolio"])
    total = sum(h["market_value"] for h in holdings if h.get("market_value") is not None)
    rows, distress = [], []
    acc: dict = {}
    for h in sorted(holdings, key=lambda x: x["symbol"]):
        pkg = _pkg(h)
        sc = pkg.get("score") if isinstance(pkg.get("score"), dict) else None
        val = sc.get("total") if sc else None
        meth = sc.get("methodology") if sc else None
        mv = h.get("market_value")
        reason = None
        if not pkg:
            reason = "company package unavailable"
        elif not isinstance(val, (int, float)) or isinstance(val, bool):
            reason = "no score in the company package (insufficient inputs)"
            val = None
        elif mv is None:
            reason = "no price (weight unknown)"
        rows.append({"symbol": h["symbol"], "score": _r(val, 2), "methodology": meth,
                     "weight_pct": _pct(mv, total) if mv is not None else None,
                     "package_generated_at_utc": pkg.get("generated_at_utc"),
                     "reason": reason})
        if reason is None:
            a = acc.setdefault(meth or "unknown", [0.0, 0.0])
            a[0] += mv * float(val)
            a[1] += mv
        if h.get("quote_type") != "etf" and pkg:
            health = pkg.get("health") if isinstance(pkg.get("health"), dict) else None
            dist = (health or {}).get("distress")
            if not isinstance(dist, dict):
                notes.append(f"{h['symbol']}: distress indicators unavailable in the company "
                             "package")
                continue
            flags = _distress_flags(dist)
            if flags:
                distress.append({"symbol": h["symbol"], "flags": flags,
                                 "as_of_period": health.get("as_of_period"),
                                 "weight_pct": _pct(mv, total) if mv is not None else None})
    scored_v = sum(a[1] for a in acc.values())
    weighted = _r(sum(a[0] for a in acc.values()) / scored_v, 4) if scored_v else None
    by_meth = {m: {"weighted_score": _r(a[0] / a[1], 4) if a[1] else None,
                   "coverage_pct": _pct(a[1], total)} for m, a in sorted(acc.items())}
    unscored = [r["symbol"] for r in rows if r["reason"]]
    if unscored:
        notes.append("weighted score covers scored holdings only; unscored: "
                     + ", ".join(unscored) + " (reason per holding)")
    if len(acc) > 1:
        notes.append("company (company-v1) and ETF (etf-v1) scores use different "
                     "methodologies; the combined figure mixes them, so by_methodology is "
                     "shown alongside")
    notes.append("distress: equities only (ETFs have no company health data)")
    return _section(as_of, weighted_score=weighted,
                    coverage_pct=_pct(scored_v, total) if total else None,
                    by_methodology=by_meth, holdings=rows, distress=distress,
                    sources=sources, notes=notes)


# --------------------------------------------------------------------------- #
# §3.7 Composer (pure part)
# --------------------------------------------------------------------------- #
def compose(snapshot, sections=None, lookback="3y", start=None,
            generated_at_utc=None) -> dict:
    """The §3.7 payload from a Snapshot. ``generated_at_utc`` is a label
    attached by the caller (P4: no clock here). Unrequested sections are
    None; a section that raises becomes None + an error, never a failure."""
    lookback_start(snapshot["as_of"], lookback)          # validate early (ValueError)
    wanted = set(SECTIONS) if sections is None else set(sections)
    unknown = wanted - set(SECTIONS)
    if unknown:
        raise ValueError(f"unknown sections {sorted(unknown)}; valid: {list(SECTIONS)}")
    holdings = snapshot.get("holdings") or []
    out = {"as_of": snapshot["as_of"], "generated_at_utc": generated_at_utc,
           "holdings_count": len(holdings), "benchmark": snapshot.get("benchmark") or "SPY"}
    errors, notes, limitations = list(snapshot.get("errors") or []), [], []
    if not holdings:
        out.update({s: None for s in SECTIONS})
        out.update(limitations=[], errors=errors, notes=["No holdings in the portfolio"])
        return out
    alloc_cache: dict = {}

    def alloc():
        if "a" not in alloc_cache:
            alloc_cache["a"] = allocation(snapshot)
        return alloc_cache["a"]

    builders = {
        "allocation": alloc,
        "concentration": lambda: concentration(snapshot, alloc()),
        "income": lambda: income(snapshot),
        "performance": lambda: performance(snapshot, start=start),
        "risk": lambda: risk(snapshot, lookback=lookback),
        "quality": lambda: quality(snapshot),
    }
    for name in SECTIONS:
        if name not in wanted:
            out[name] = None
            continue
        try:
            sec = builders[name]()
        except Exception as exc:  # noqa: BLE001 — one section never fails the payload
            sec = None
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            notes.append(f"{name}: section could not be computed")
        out[name] = sec
        if isinstance(sec, dict):
            errors.extend(f"{name}: {e}" for e in sec.get("errors") or [])
            notes.extend(f"{name}: {n}" for n in sec.get("notes") or [])
    txs, _ = _ledger(snapshot)
    present, when = opening_balance(snapshot, txs)
    if present:
        limitations.append(opening_balance_limitation(when))
    unpriced = [h["symbol"] for h in holdings if h.get("market_value") is None]
    if unpriced:
        limitations.append(f"No price for {len(unpriced)} holding(s): value-weighted figures "
                           "are partial (with coverage) or not shown.")
    if any(h.get("quote_type") == "etf" for h in holdings):
        limitations.append(LOWER_BOUND_NOTE)
    out.update(limitations=limitations, errors=errors, notes=notes)
    return out


# --------------------------------------------------------------------------- #
# §3.7 entry point: ledger + fetch -> payload
# --------------------------------------------------------------------------- #
def portfolio_intelligence(db=None, as_of=None, sections=None, lookback="3y",
                           fetch=None, start=None) -> dict:
    """The §3.7 payload for the ledger ``db`` (default: the configured
    portfolio). Fetches only what ``sections`` need (portfolio_intel_data);
    the reducers above stay pure."""
    from . import portfolio_intel_data as D

    if sections is not None:
        unknown = set(sections) - set(SECTIONS)
        if unknown:
            raise ValueError(f"unknown sections {sorted(unknown)}; valid: {list(SECTIONS)}")
    if lookback not in LOOKBACK_YEARS:
        raise ValueError(f"lookback must be one of {sorted(LOOKBACK_YEARS)}, got {lookback!r}")
    if start is not None:
        start = date.fromisoformat(str(start)).isoformat()
    snap = D.build_snapshot(db, as_of=as_of, fetch=fetch, sections=sections,
                            lookback=lookback, start=start)
    return compose(snap, sections=sections, lookback=lookback, start=start,
                   generated_at_utc=D.now_utc())
