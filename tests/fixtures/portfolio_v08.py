"""v0.8 fixture portfolio (contract §4) — made-up tickers and numbers.

``build(tmp_path)`` writes a synthetic ledger into ``tmp_path`` through the
real v0.5 importer (a Schwab Positions opening balance on day 0), then later
trades and recorded distributions. ``FixtureFetch`` is the injected data
source (no network). ``hand_snapshot(db)`` is the §2 Snapshot written out by
hand from the ledger below; the phase-2 snapshot builder must reproduce it.

Ledger (all dates are weekdays; as_of = 2026-06-30):

  2026-01-02  Schwab opening balance: FXA 100 (basis $5,000), FXE1 200
              ($8,000), FXE2 300 ($4,500)
  2026-02-10  BUY  FXB  50 @ 20.00                       (FXB lists that day)
  2026-02-27  FXE2 distribution 0.20/sh, dist_type unknown      -> $60
  2026-03-02  BUY  FXE2 100 @ 14.00, fees 1.00                  -> $1,401
  2026-03-06  FXE2 distribution 0.25/sh, return_of_capital      -> $100
  2026-03-20  FXE1 distribution 0.50/sh, dividend               -> $100
  2026-04-01  SELL FXA  40 @ 60.00, fees 1.00                   -> $2,399
  2026-06-19  FXE1 distribution 0.50/sh, return_of_capital      -> $100

Closes (split-adjusted, not dividend-adjusted) are piecewise constant, so
performance can be checked by hand. ``adj_close`` (the risk series) follows a
separate deterministic daily-return pattern with a 10-day crash in March
2026. The two series are independent by design: each section's expected
values stay tractable. Histories, package distributions and quotes run PAST
as_of on purpose (to 2026-07-31) so every test also exercises P5.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

AS_OF = "2026-06-30"
DAY0 = "2026-01-02"
HIST_START = "2022-06-01"
HIST_END = "2026-07-31"          # beyond as_of: look-ahead bait (P5)
FXB_IPO = "2026-02-10"
CRASH = ("2026-03-02", "2026-03-13")
SYMBOLS = ("FXA", "FXB", "FXE1", "FXE2")
BENCH = "SPY"


def bdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


CAL = bdays(HIST_START, HIST_END)

# -- closes: (from_date, price) steps ------------------------------------- #
CLOSE_STEPS = {
    "FXA": [(HIST_START, 50.0), ("2026-03-02", 55.0), ("2026-04-01", 60.0),
            ("2026-06-01", 66.0), ("2026-07-01", 80.0)],
    "FXB": [(FXB_IPO, 20.0), ("2026-05-01", 16.0), ("2026-07-01", 30.0)],
    "FXE1": [(HIST_START, 40.0), ("2026-03-20", 39.5), ("2026-05-01", 45.0),
             ("2026-06-19", 44.5), ("2026-07-01", 50.0)],
    "FXE2": [(HIST_START, 15.0), ("2026-03-02", 14.0), ("2026-05-01", 15.0),
             ("2026-07-01", 9.0)],
    "SPY": [(HIST_START, 500.0), ("2026-02-02", 510.0), ("2026-03-20", 508.2),
            ("2026-04-01", 490.0), ("2026-05-01", 520.0), ("2026-06-19", 518.1),
            ("2026-07-01", 600.0)],
}


def _third_fridays(months, first_year=2022, last=HIST_END) -> list[str]:
    out = []
    for y in range(first_year, int(last[:4]) + 1):
        for m in months:
            d = date(y, m, 15)
            while d.weekday() != 4:
                d += timedelta(days=1)
            if HIST_START <= d.isoformat() <= last:
                out.append(d.isoformat())
    return out


def _fridays(start: str, end: str) -> list[str]:
    return [d for d in bdays(start, end) if date.fromisoformat(d).weekday() == 4]


_FXE2_CYCLE = (0.20, 0.25, 0.15, 0.22)


def _fxe2_dists() -> dict:
    out = {}
    for i, d in enumerate(_fridays("2025-01-03", HIST_END)):
        out[d] = _FXE2_CYCLE[i % 4]
    out["2026-02-27"], out["2026-03-06"] = 0.20, 0.25   # = the recorded rows
    return out


DISTRIBUTIONS = {
    "FXA": {},
    "FXB": {},
    "FXE1": {d: 0.50 for d in _third_fridays((3, 6, 9, 12))},
    "FXE2": _fxe2_dists(),
    "SPY": {"2025-03-21": 1.70, "2025-06-20": 1.75, "2025-09-19": 1.75,
            "2025-12-19": 1.85, "2026-03-20": 1.80, "2026-06-19": 1.90,
            "2026-07-17": 9.99},
}


def _closes(sym: str) -> dict:
    steps = CLOSE_STEPS[sym]
    first = steps[0][0]
    out, px = {}, None
    for d in CAL:
        if d < first:
            continue
        for frm, p in steps:
            if d >= frm:
                px = p
        out[d] = px
    return out


# -- risk series: daily total returns by trading-day index ---------------- #
def spy_r(k: int, d: str) -> float:
    if CRASH[0] <= d <= CRASH[1]:
        return -0.02
    return 0.01 if k % 2 == 0 else -0.008


def e_r(k: int) -> float:
    return 0.004 if (k // 2) % 2 == 0 else -0.004


def daily_return(sym: str, k: int, d: str) -> float:
    m = spy_r(k, d)
    if sym == "SPY":
        return m
    if sym == "FXA":
        return 1.5 * m + e_r(k)
    if sym == "FXE1":
        return 0.8 * m
    if sym == "FXE2":
        return 0.4 * m + 0.002 * ((k % 3) - 1)
    if sym == "FXB":
        return 2.0 * m - e_r(k)
    raise KeyError(sym)


def _adj_closes(sym: str) -> dict:
    first = FXB_IPO if sym == "FXB" else HIST_START
    out, level = {}, None
    for k, d in enumerate(CAL):
        if d < first:
            continue
        level = 100.0 if level is None else level * (1.0 + daily_return(sym, k, d))
        out[d] = round(level, 10)
    return out


def histories() -> dict:
    return {s: {"close": _closes(s), "adj_close": _adj_closes(s),
                "distributions": dict(DISTRIBUTIONS[s]),
                "source": "yahoo:history"}
            for s in SYMBOLS + (BENCH,)}


# -- packages (company_package shape, only the keys v0.8 reads) ------------ #
_DIST_NOTE = "pay dates are not available from market data"


def _div_block(sym, frequency, variable, trailing_yield, upcoming_ex):
    dists = [{"ex_date": d, "amount": a} for d, a in sorted(DISTRIBUTIONS[sym].items())]
    return {"symbol": sym, "distributions": dists, "frequency": frequency,
            "variable_distributions": variable, "trailing_yield": trailing_yield,
            "upcoming": {"ex_dividend_date": upcoming_ex, "dividend_date": None},
            "pay_date_source_note": _DIST_NOTE, "etf_extras": None,
            "errors": [], "notes": []}


def packages() -> dict:
    fxa = {"symbol": "FXA", "name": "Fixture Alpha Tech", "quote_type": "equity",
           "generated_at_utc": "2026-06-30", "as_of": AS_OF,
           "profile": {"name": "Fixture Alpha Tech", "sector": "Technology"},
           "health": {"as_of_period": "2026-03-31",
                      "distress": {"burning_cash": False, "debt_trend": "falling",
                                   "negative_fcf_streak": 0}},
           "dividends": _div_block("FXA", None, None, None, None),
           "score": {"total": 72.0, "methodology": "company-v1"},
           "errors": [], "notes": []}
    fxa["dividends"]["notes"] = ["no dividend distributions in provider data"]
    fxb = {"symbol": "FXB", "name": "Fixture Beta Industrial", "quote_type": "equity",
           "generated_at_utc": "2026-06-30", "as_of": AS_OF,
           "profile": {"name": "Fixture Beta Industrial", "sector": "Industrials"},
           "health": {"as_of_period": "2026-03-31",
                      "distress": {"burning_cash": True, "debt_trend": "flat",
                                   "negative_fcf_streak": 3}},
           "dividends": _div_block("FXB", None, None, None, None),
           "score": {"total": 30.0, "methodology": "company-v1"},
           "errors": [], "notes": []}
    fxe1 = {"symbol": "FXE1", "name": "Fixture Large Value ETF", "quote_type": "etf",
            "generated_at_utc": "2026-06-30", "as_of": AS_OF,
            "profile": {"name": "Fixture Large Value ETF", "sector": None},
            "health": None,
            "dividends": _div_block("FXE1", "quarterly", False, 4.4944, "2026-09-18"),
            "score": {"total": 65.0, "methodology": "etf-v1"},
            "errors": [], "notes": []}
    fxe1["dividends"]["etf_extras"] = {
        "category": "Large Value",
        "top_holdings": [
            {"symbol": "FXA", "name": "Fixture Alpha Tech", "pct": 0.08},
            {"symbol": "ZZQ1", "name": "Fixture Zed One", "pct": 0.05},
            {"symbol": "BRK.B", "name": "Fixture Brk", "pct": 0.04},
            {"symbol": "ZZQ3", "name": "Fixture Zed Three", "pct": 0.03},
        ],
        "sector_weightings": {"technology": 0.20, "financial_services": 0.25,
                              "healthcare": 0.15, "industrials": 0.10,
                              "consumer_defensive": 0.10, "energy": 0.10,
                              "utilities": 0.05, "realestate": 0.05},
    }
    fxe2 = {"symbol": "FXE2", "name": "Fixture Option Income ETF", "quote_type": "etf",
            "generated_at_utc": "2026-06-30", "as_of": AS_OF,
            "profile": {"name": "Fixture Option Income ETF", "sector": None},
            "health": None,
            "dividends": _div_block("FXE2", "weekly", True, 70.1333, None),
            "score": {"total": None, "methodology": "etf-v1"},
            "errors": [], "notes": []}
    fxe2["dividends"]["etf_extras"] = {"category": "Derivative Income",
                                       "top_holdings": None,
                                       "sector_weightings": None}
    return {"FXA": fxa, "FXB": fxb, "FXE1": fxe1, "FXE2": fxe2}


QUOTE_TIME = "2026-06-30T20:00:00+00:00"
PRICES = {"FXA": 66.0, "FXB": 16.0, "FXE1": 44.5, "FXE2": 15.0, "SPY": 518.1}


class FixtureFetch:
    """Injected data source (contract §1, ``fetch=``). Counts calls."""

    def __init__(self, missing_quotes=(), missing_packages=(), history_overrides=None):
        self.calls: dict = {}
        self._missing_q = set(missing_quotes)
        self._missing_p = set(missing_packages)
        self._hist = histories()
        self._hist.update(history_overrides or {})
        self._pk = packages()

    def _count(self, kind, sym):
        self.calls[(kind, sym)] = self.calls.get((kind, sym), 0) + 1

    def quote(self, sym):
        self._count("quote", sym)
        if sym in self._missing_q:
            return None
        return {"symbol": sym, "last_price": PRICES[sym], "source": "yahoo",
                "fetched_at_utc": QUOTE_TIME}

    def package(self, sym):
        self._count("package", sym)
        if sym in self._missing_p:
            raise RuntimeError(f"package unavailable for {sym}")
        return copy.deepcopy(self._pk[sym])

    def history(self, sym, start, end):
        self._count("history", sym)
        h = self._hist.get(sym)
        return copy.deepcopy(h) if h is not None else None


# -- ledger ------------------------------------------------------------------ #
_POS_HEADER = ('"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)",'
               '"Cost Basis","Asset Type",')


def _pos_row(sym, desc, qty, cost, asset):
    return f'"{sym}","{desc}","{qty}","1.00","$1.00","{cost}","{asset}",'


POSITIONS_CSV = "\n".join([
    '"Positions for account Fixture Account ...000 as of 04:00 PM ET, 2026/01/02",',
    "",
    _POS_HEADER,
    _pos_row("FXA", "FIXTURE ALPHA TECH", "100", "$5,000.00", "Equity"),
    _pos_row("FXE1", "FIXTURE LARGE VALUE ETF", "200", "$8,000.00", "ETFs & Closed End Funds"),
    _pos_row("FXE2", "FIXTURE OPTION INCOME ETF", "300", "$4,500.00", "ETFs & Closed End Funds"),
    '"Positions Total","","--","--","$1.00","$17,500.00","--",',
])


def build(tmp_path):
    """Write the fixture ledger into tmp_path; returns the PortfolioDB."""
    from stocklens.portfolio import PortfolioDB

    tmp_path.mkdir(parents=True, exist_ok=True)
    db = PortfolioDB(tmp_path / "portfolio_v08.db")
    csv = tmp_path / "positions_v08.csv"
    csv.write_text(POSITIONS_CSV)
    res = db.import_csv(csv, opening_date=DAY0, source="fixture")
    assert res["imported"] == 3, res
    db.add_transaction("FXB", "BUY", quantity=50, price=20.0, date="2026-02-10")
    db.record_dividend("FXE2", "2026-02-27", 0.20, dist_type="unknown", source="fixture")
    db.add_transaction("FXE2", "BUY", quantity=100, price=14.0, date="2026-03-02", fees=1.0)
    db.record_dividend("FXE2", "2026-03-06", 0.25, dist_type="return_of_capital",
                       source="fixture")
    db.record_dividend("FXE1", "2026-03-20", 0.50, dist_type="dividend", source="fixture")
    db.add_transaction("FXA", "SELL", quantity=40, price=60.0, date="2026-04-01", fees=1.0)
    db.record_dividend("FXE1", "2026-06-19", 0.50, dist_type="return_of_capital",
                       source="fixture")
    return db


DEFAULT_CONFIG = {"largest_position_pct": 20.0, "top3_pct": 50.0, "hhi": 0.18,
                  "single_stock_lookthrough_pct": 10.0, "sector_lookthrough_pct": 35.0}

# hand-computed holdings at as_of (ledger replay by hand)
HOLDINGS = [
    # symbol, shares, cost_basis, avg_cost, first_date, quote_type
    ("FXA", 60.0, 3000.0, 50.0, DAY0, "equity"),        # 100 - 40 sold at avg 50
    ("FXB", 50.0, 1000.0, 20.0, "2026-02-10", "equity"),
    ("FXE1", 200.0, 8000.0, 40.0, DAY0, "etf"),
    ("FXE2", 400.0, 5901.0, 5901.0 / 400.0, DAY0, "etf"),  # 4,500 + 1,401
]


def hand_snapshot(db, fetch=None, as_of=AS_OF, config=None):
    """The §2 Snapshot for the fixture, assembled by hand (phase 1)."""
    fetch = fetch or FixtureFetch()
    pk = {s: fetch.package(s) for s in SYMBOLS}
    holdings = []
    for sym, shares, cost, avg, first, qt in HOLDINGS:
        q = fetch.quote(sym)
        price = q["last_price"] if q else None
        holdings.append({
            "symbol": sym, "shares": shares, "cost_basis": cost, "avg_cost": avg,
            "first_date": first, "price": price,
            "price_source": "yahoo:quote" if q else None,
            "price_time_utc": q["fetched_at_utc"] if q else None,
            "market_value": shares * price if price is not None else None,
            "quote_type": qt, "package": pk[sym]})
    txs = [t for t in db.trades() if t["date"] <= as_of]
    dists = [d for d in db.distributions() if (d["ex_date"] or "") <= as_of]
    hist = {s: fetch.history(s, HIST_START, as_of) for s in SYMBOLS + (BENCH,)}
    return {"as_of": as_of, "holdings": holdings,
            "ledger": {"transactions": txs, "distributions": dists},
            "opening_balance": {"present": True, "date": DAY0, "batches": 1},
            "histories": hist, "benchmark": BENCH,
            "config": dict(config or DEFAULT_CONFIG)}
