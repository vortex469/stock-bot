"""Regression tests for the v0.8 owner browser review (amendment A-2026-12-20-2).

1 nested funds in look-through, 2 risk window limiter, 3 yield-on-cost
coverage/exclusions, 4 TTM-market counts_from, 5 display fixes (view tests in
tests/test_intel_view.py). Synthetic snapshots, no network.
"""
from __future__ import annotations

from stocklens import portfolio_intel as PI
from stocklens import portfolio_intel_text as PT

AS_OF = "2026-06-30"


def _etf(sym, value, top, sectors=None, category="Derivative Income"):
    return {"symbol": sym, "shares": 1.0, "cost_basis": value, "market_value": value,
            "price": value, "quote_type": "etf",
            "package": {"symbol": sym, "quote_type": "etf",
                        "dividends": {"distributions": [], "etf_extras": {
                            "category": category, "top_holdings": top,
                            "sector_weightings": sectors}}}}


def _eq(sym, value, sector="Technology"):
    return {"symbol": sym, "shares": 1.0, "cost_basis": value, "market_value": value,
            "price": value, "quote_type": "equity",
            "package": {"symbol": sym, "quote_type": "equity", "name": sym + " Inc",
                        "profile": {"sector": sector}}}


def fund_of_funds_snapshot():
    """YMX holds two YieldMax-style ETFs (by name), one held ETF (FXE1, by
    symbol), and one stock (AAA). AAA is also held directly."""
    ymx = _etf("YMX", 6000.0, [
        {"symbol": "TSLY", "name": "YieldMax TSLA Option Income Strategy ETF", "pct": 0.30},
        {"symbol": "WNTR", "name": "YieldMax MSTR Short Opt Inc Stgy ETF", "pct": 0.20},
        {"symbol": "FXE1", "name": "Fixture Large Value", "pct": 0.10},
        {"symbol": "AAA", "name": "AAA Inc", "pct": 0.05},
    ])
    fxe1 = _etf("FXE1", 1000.0, [{"symbol": "BBB", "name": "Bbb Trust Corp", "pct": 0.5}],
                category="Large Value")
    return {"as_of": AS_OF, "holdings": [ymx, fxe1, _eq("AAA", 3000.0)],
            "ledger": {"transactions": [], "distributions": []}}


# ------------------------------------------------------------------ item 1 --- #
def test_nested_funds_are_labelled_funds_not_stocks():
    a = PI.allocation(fund_of_funds_snapshot())
    rows = {s["symbol"]: s for s in a["lookthrough"]["stocks"]}
    assert {k: rows[k]["kind"] for k in rows} == {
        "TSLY": "fund", "WNTR": "fund", "FXE1": "fund", "AAA": "stock", "BBB": "stock"}
    for k in ("TSLY", "WNTR", "FXE1"):
        assert rows[k]["note"] == "nested fund, not looked through"
    assert rows["AAA"]["note"] is None and rows["BBB"]["note"] is None
    # values are unchanged: TSLY = 30% of YMX (6000) of a 10000 portfolio
    assert rows["TSLY"]["effective_pct"] == 18.0
    assert any("themselves funds (FXE1, TSLY, WNTR)" in n for n in a["notes"])


def test_held_equity_is_never_a_fund_even_with_fund_in_its_name():
    snap = fund_of_funds_snapshot()
    snap["holdings"][0]["package"]["dividends"]["etf_extras"]["top_holdings"][3]["name"] = \
        "AAA Fund Holdings"
    rows = {s["symbol"]: s for s in PI.allocation(snap)["lookthrough"]["stocks"]}
    assert rows["AAA"]["kind"] == "stock"


def test_largest_lookthrough_stock_skips_nested_funds():
    c = PI.concentration(fund_of_funds_snapshot())
    # TSLY (18%) is the largest entry but a fund; AAA = 30% direct + 3% via YMX
    assert c["max_single_stock_lookthrough"]["symbol"] == "AAA"
    snap = fund_of_funds_snapshot()
    snap["holdings"] = snap["holdings"][:2]
    snap["holdings"][0]["package"]["dividends"]["etf_extras"]["top_holdings"].pop(3)
    c = PI.concentration(snap)
    assert c["max_single_stock_lookthrough"]["symbol"] == "BBB"


def test_text_report_groups_nested_funds_separately():
    a = PI.allocation(fund_of_funds_snapshot())
    txt = PT.render({"as_of": AS_OF, "holdings_count": 3, "allocation": a})
    stocks_at = txt.index("Look-through stocks (lower bounds):")
    funds_at = txt.index("Nested funds (nested fund, not looked through):")
    assert stocks_at < funds_at
    stock_block = txt[stocks_at:funds_at]
    assert "TSLY" not in stock_block and "AAA" in stock_block
    assert "TSLY" in txt[funds_at:]
    assert "Fund value beyond disclosed holdings:" in txt and "% of portfolio" in txt


# ------------------------------------------------------------------ item 2 --- #
def _risk_snapshot(young_from):
    from fixtures import portfolio_v08 as F

    days = F.bdays("2025-01-01", AS_OF)

    def walk(k, start=None):
        return {d: 100.0 * (1.0 + 0.001 * ((i * k) % 7 - 3)) ** (i % 5)
                for i, d in enumerate(days) if start is None or d >= start}

    hist = {"SPY": {"adj_close": walk(1)}, "AAA": {"adj_close": walk(2)},
            "YNG": {"adj_close": walk(3, young_from)}}
    return {"as_of": AS_OF, "benchmark": "SPY", "histories": hist,
            "holdings": [_eq("AAA", 5000.0), _eq("YNG", 5000.0)],
            "ledger": {"transactions": [], "distributions": []}}


def test_risk_window_names_the_holding_that_shortens_it():
    k = PI.risk(_risk_snapshot("2025-09-15"), "1y")
    w = k["window"]
    assert w["lookback_start"] == "2025-06-30"
    assert w["start"] == "2025-09-15" and w["limited_by"] == ["YNG"]
    assert "window starts 2025-09-15: limited by YNG history (lookback 1y starts 2025-06-30)" \
        in k["notes"]
    txt = PT.render({"as_of": AS_OF, "holdings_count": 2, "risk": k})
    assert "limited by YNG history" in txt


def test_risk_window_not_limited_has_no_note():
    k = PI.risk(_risk_snapshot(None), "1y")
    assert k["window"]["limited_by"] == []
    assert not any("limited by" in n for n in k["notes"])


# ------------------------------------------------------------------ item 3 --- #
def _payer(sym, value, cost, freq, ex_dates, amount=1.0, price=True):
    return {"symbol": sym, "shares": 10.0, "cost_basis": cost,
            "market_value": value if price else None, "price": 1.0 if price else None,
            "quote_type": "etf",
            "package": {"symbol": sym, "quote_type": "etf", "dividends": {
                "distributions": [{"ex_date": d, "amount": amount} for d in ex_dates],
                "frequency": freq, "variable_distributions": False, "upcoming": {}}}}


def _income_snapshot():
    monthly = ["2026-04-15", "2026-05-15", "2026-06-15"]
    holdings = [
        _payer("PAY", 1000.0, 800.0, "monthly", monthly),
        _payer("OLD", 1000.0, 400.0, "monthly", ["2026-01-15"]),          # overdue
        _payer("IRR", 1000.0, 400.0, "irregular", monthly),
        {"symbol": "NOD", "shares": 1.0, "cost_basis": 200.0, "market_value": 500.0,
         "price": 500.0, "quote_type": "equity", "package": {"symbol": "NOD"}},
        _payer("UNP", None, 200.0, "monthly", monthly, price=False),
    ]
    txs = [{"id": n, "symbol": h["symbol"], "tx_type": "BUY", "quantity": h["shares"],
            "price": 1.0, "fees": 0.0, "date": "2025-01-02"}
           for n, h in enumerate(holdings, 1)]
    return {"as_of": AS_OF, "holdings": holdings,
            "ledger": {"transactions": txs, "distributions": []}}


def test_yield_on_cost_states_coverage_and_exclusions():
    y = PI.income(_income_snapshot())["yield_on_cost_pct"]
    # forward covers only PAY (800 of 2,000 cost)
    assert y["coverage_pct"]["forward"] == 40.0
    assert y["forward"] == 15.0                       # 1.0 × 12 × 10 / 800
    assert y["excluded"]["forward"] == [
        {"symbol": "IRR", "reason": "payment frequency irregular"},
        {"symbol": "NOD", "reason": "distribution data unavailable"},
        {"symbol": "OLD", "reason": PI.OVERDUE_REASON},
        {"symbol": "UNP", "reason": "no price"}]
    # TTM market: every priced payer counts (PAY, OLD, IRR = 1,600 of 2,000)
    assert y["coverage_pct"]["ttm_market"] == 80.0
    assert [e["symbol"] for e in y["excluded"]["ttm_market"]] == ["NOD", "UNP"]


def test_yield_on_cost_coverage_in_notes_and_text():
    i = PI.income(_income_snapshot())
    assert any(n.startswith("yield on cost (forward): covers 40.0% of cost basis; excluded: "
                            "IRR (payment frequency irregular)") for n in i["notes"])
    txt = PT.render({"as_of": AS_OF, "holdings_count": 5, "income": i})
    assert "(coverage 40.0% of cost)" in txt
    assert "excluded from forward yield on cost: IRR (payment frequency irregular)" in txt


# ------------------------------------------------------------------ item 4 --- #
def _ob_snapshot(ob_date):
    h = _payer("PAY", 1000.0, 800.0, "monthly",
               ["2025-12-15", "2026-01-15", "2026-02-15", "2026-03-15"])
    txs = [{"id": 1, "symbol": "PAY", "tx_type": "BUY", "quantity": 10.0, "price": 80.0,
            "fees": 0.0, "date": ob_date}]
    return {"as_of": AS_OF, "holdings": [h],
            "ledger": {"transactions": txs, "distributions": []},
            "opening_balance": {"present": True, "date": ob_date}}


def test_ttm_market_counts_only_ex_dates_from_the_opening_date():
    i = PI.income(_ob_snapshot("2026-01-15"))
    tm = i["ttm_market"]
    assert tm["counts_from"] == "2026-01-15"
    assert tm["total"] == 30.0                      # 01-15 (on the date), 02-15, 03-15
    assert ("ttm_market: only ex-dates on/after the opening-balance date 2026-01-15 count "
            "(the ledger holds no shares before it)") in i["notes"]
    txt = PT.render({"as_of": AS_OF, "holdings_count": 1, "income": i})
    assert "only ex-dates on/after the opening date 2026-01-15 count" in txt


def test_ttm_market_no_counts_from_when_opening_is_before_the_window():
    i = PI.income(_ob_snapshot("2025-01-02"))
    assert i["ttm_market"]["counts_from"] is None
    assert i["ttm_market"]["total"] == 40.0
    assert not any("on/after the opening-balance date" in n for n in i["notes"])


# ------------------------------------------------- release fixes (A-…-3) --- #
def test_overdue_wording():
    assert PI.OVERDUE_REASON == ("no distribution in market data for more than 1.5 payment "
                                 "intervals (possible data lag or pause)")
    i = PI.income(_income_snapshot())
    old = next(r for r in i["by_holding"] if r["symbol"] == "OLD")
    assert ("forward income: no distribution in market data for more than 1.5 payment "
            "intervals (possible data lag or pause) (last ex-date 2026-01-15, monthly); "
            "not estimated") in old["notes"]
    assert not any("overdue" in n or "suspended" in n for n in old["notes"])


def test_forward_range_text_equal_bounds_is_one_value():
    assert PT._range(400.0, 400.0) == "$400.00"
    assert PT._range(None, None) == PT.DASH
    assert PT._range(100.0, 400.0) == "$100.00 – $400.00"


def _strings(x, path="$"):
    """Every text value in a payload, except provider error messages."""
    if isinstance(x, str):
        yield path, x
    elif isinstance(x, dict):
        for k, v in x.items():
            if k != "errors":
                yield from _strings(v, f"{path}.{k}")
    elif isinstance(x, list):
        for n, v in enumerate(x):
            yield from _strings(v, f"{path}[{n}]")


def test_never_render_none_into_text(tmp_path):
    import re

    from fixtures import portfolio_v08 as F

    db = F.build(tmp_path)
    runs = [F.FixtureFetch(),
            F.FixtureFetch(missing_quotes={"FXB"}),
            F.FixtureFetch(missing_quotes=set(F.SYMBOLS)),
            "no packages"]
    hits = []
    for fetch in runs:
        if fetch == "no packages":
            snap = F.hand_snapshot(db)
            for h in snap["holdings"]:
                h["package"] = None
        else:
            snap = F.hand_snapshot(db, fetch=fetch)
        out = PI.compose(snap, lookback="1y")
        out["holdings_count"] = len(snap["holdings"])
        for path, s in _strings(out):
            if re.search(r"\bNone\b", s):
                hits.append((path, s))
        for line in PT.render(out).splitlines():
            if re.search(r"\bNone\b", line):
                hits.append(("text", line))
    # empty-history / too-short paths
    snap = F.hand_snapshot(db)
    snap["histories"] = {}
    for path, s in _strings(PI.compose(snap, lookback="1y")):
        if re.search(r"\bNone\b", s):
            hits.append((path, s))
    assert hits == []
