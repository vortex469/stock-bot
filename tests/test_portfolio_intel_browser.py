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
