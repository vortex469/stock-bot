"""Persistent SQLite portfolio ledger (pure local storage, deterministic math).

Design rules
------------
- All money values are floats; all dates are ISO-8601 strings (``YYYY-MM-DD``
  or full ISO datetime). Fractional shares are supported everywhere.
- ``transactions`` is the trade/cash log. ``distributions`` is the income
  source-of-truth (dividend history, forecasts, return-of-capital tracking).
- ``record_dividend`` writes BOTH a DIVIDEND transaction row (cash log,
  ``amount`` = total cash received) and a ``distributions`` row. To avoid
  double counting, ``positions()`` computes income from the ``distributions``
  table and only counts a DIVIDEND transaction directly when no matching
  distributions row exists for the same symbol/date/total amount.
- Missing prices are never fabricated: ``positions``/``totals`` return ``None``
  for market-dependent components when ``price_map`` lacks a symbol.

Returns math (deterministic, documented)
----------------------------------------
Average-cost basis, replayed chronologically per symbol:
- BUY:  total_cost += qty*price + fees;              shares += qty
- SELL: realized += (qty*price - fees) - qty*avg;    total_cost -= qty*avg
- SPLIT: shares *= ratio;                            total_cost UNCHANGED
  (avg_cost rescales by 1/ratio — a split is not a cash flow)
- avg_cost = total_cost / shares (None when shares <= 0).

With a price for the symbol:
    total_return     = (market_value + realized_pnl + income - total_cost) / total_cost
    total_return_pct = total_return * 100
    total_pnl        = market_value + realized_pnl + income - total_cost
Without a price: ``market_value``, ``unrealized_pnl``, ``total_pnl``,
``total_return`` and ``total_return_pct`` are ``None``.

    income      = dividends_received + roc_received
    income_yield_pct = income / total_cost * 100
With ``annualize_income=True`` the yield is divided by the holding period
years ((today - first transaction date) / 365.25); ``None`` when the period
cannot be established (no transactions yet, total_cost == 0, or age <= 0).

``dist_type`` classification for income: ``'dividend'`` and ``'unknown'``
distributions count as ``dividends_received`` (cash of unknown character is
still cash); ``'return_of_capital'`` counts as ``roc_received``.
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from datetime import date as _date
from datetime import datetime

VALID_TX_TYPES = ("BUY", "SELL", "DIVIDEND", "SPLIT")
VALID_DIST_TYPES = ("dividend", "return_of_capital", "unknown")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol   TEXT NOT NULL,
    tx_type  TEXT NOT NULL CHECK (tx_type IN ('BUY','SELL','DIVIDEND','SPLIT')),
    quantity REAL,
    price    REAL,
    amount   REAL,
    fees     REAL DEFAULT 0,
    date     TEXT NOT NULL,
    note     TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS distributions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol           TEXT NOT NULL,
    ex_date          TEXT NOT NULL,
    pay_date         TEXT,
    amount_per_share REAL NOT NULL,
    currency         TEXT DEFAULT 'USD',
    dist_type        TEXT NOT NULL DEFAULT 'unknown'
                     CHECK (dist_type IN ('dividend','return_of_capital','unknown')),
    source           TEXT DEFAULT ''
);
"""

_EPS = 1e-6


def _iso_date(value, field: str = "date") -> str:
    """Validate/normalize a date to an ISO-8601 string. Raises ValueError."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, _date):
        return value.isoformat()
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO-8601 date string, got {type(value).__name__}")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be an ISO-8601 date string, got {value!r}") from None
    return value


def _num(value, name: str) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None
    if math.isnan(f) or math.isinf(f):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return f


def _symbol(symbol) -> str:
    s = str(symbol).strip().upper()
    if not s:
        raise ValueError("symbol must be a non-empty string")
    return s


class PortfolioDB:
    """SQLite-backed portfolio ledger. One instance per DB file.

    Parameters
    ----------
    path : str | pathlib.Path
        Path to the SQLite file. ``init_schema()`` is idempotent and is called
        automatically by the constructor.
    """

    def __init__(self, path=None):
        from .config import PORTFOLIO_DB

        self.path = str(path or PORTFOLIO_DB)
        self.init_schema()

    # ------------------------------------------------------------------ #
    # connection / schema
    # ------------------------------------------------------------------ #
    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create tables if they do not exist. Idempotent."""
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # writes
    # ------------------------------------------------------------------ #
    def add_transaction(
        self,
        symbol,
        tx_type,
        quantity=None,
        price=None,
        amount=None,
        date=None,
        fees=0.0,
        note="",
    ) -> int:
        """Insert a transaction row; returns the new row id.

        BUY/SELL require quantity > 0 and price >= 0 (fractional allowed).
        SELL quantity may not exceed currently held shares (ValueError).
        BUY fees are added to cost basis; SELL fees are netted from proceeds.
        DIVIDEND requires ``amount`` (total cash received); quantity/price
        stored as NULL. SPLIT stores the ratio in ``quantity``, price 0.
        """
        sym = _symbol(symbol)
        ttype = str(tx_type).strip().upper()
        if ttype not in VALID_TX_TYPES:
            raise ValueError(f"tx_type must be one of {VALID_TX_TYPES}, got {tx_type!r}")
        iso = _iso_date(date)
        fees = _num(fees, "fees")

        qty = price_val = amount_val = None
        if ttype in ("BUY", "SELL"):
            if quantity is None:
                raise ValueError(f"{ttype} requires quantity")
            if price is None:
                raise ValueError(f"{ttype} requires price")
            qty = _num(quantity, "quantity")
            price_val = _num(price, "price")
            if qty <= 0:
                raise ValueError(f"{ttype} quantity must be > 0, got {qty}")
            if price_val < 0:
                raise ValueError(f"{ttype} price must be >= 0, got {price_val}")
            amount_val = _num(amount, "amount") if amount is not None else qty * price_val
            if ttype == "SELL":
                held = self._held_shares(sym)
                if qty > held + _EPS:
                    raise ValueError(
                        f"oversell: SELL {qty} {sym} but only {held:g} shares held"
                    )
        elif ttype == "DIVIDEND":
            if amount is None:
                raise ValueError("DIVIDEND requires amount (total cash received)")
            amount_val = _num(amount, "amount")
        elif ttype == "SPLIT":
            if quantity is None:
                raise ValueError("SPLIT requires quantity (the split ratio)")
            qty = _num(quantity, "ratio")
            if qty <= 0:
                raise ValueError(f"SPLIT ratio must be > 0, got {qty}")
            price_val = 0.0
            amount_val = 0.0

        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO transactions (symbol, tx_type, quantity, price, amount, fees, date, note)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (sym, ttype, qty, price_val, amount_val, fees, iso, str(note or "")),
            )
            return int(cur.lastrowid)

    def add_distribution(
        self,
        symbol,
        ex_date,
        amount_per_share,
        pay_date=None,
        currency="USD",
        dist_type="unknown",
        source="",
    ):
        """Insert a distributions row; returns the new id, or None on dedupe.

        Dedupes on (symbol, ex_date, amount_per_share).
        """
        sym = _symbol(symbol)
        ex = _iso_date(ex_date, "ex_date")
        pay = _iso_date(pay_date, "pay_date") if pay_date is not None else None
        aps = _num(amount_per_share, "amount_per_share")
        dtype = str(dist_type).strip().lower()
        if dtype not in VALID_DIST_TYPES:
            raise ValueError(f"dist_type must be one of {VALID_DIST_TYPES}, got {dist_type!r}")
        with self._connect() as conn:
            dup = conn.execute(
                "SELECT id FROM distributions WHERE symbol=? AND ex_date=? AND amount_per_share=?",
                (sym, ex, aps),
            ).fetchone()
            if dup is not None:
                return None
            cur = conn.execute(
                "INSERT INTO distributions (symbol, ex_date, pay_date, amount_per_share,"
                " currency, dist_type, source) VALUES (?,?,?,?,?,?,?)",
                (sym, ex, pay, aps, str(currency), dtype, str(source or "")),
            )
            return int(cur.lastrowid)

    def record_dividend(
        self,
        symbol,
        ex_date,
        amount_per_share,
        pay_date=None,
        currency="USD",
        dist_type="dividend",
        source="",
    ):
        """Convenience: write a distributions row AND a DIVIDEND transaction.

        The DIVIDEND transaction ``amount`` = amount_per_share * shares held
        at call time. Dedupes on (symbol, ex_date, amount_per_share) via
        ``add_distribution``; returns the distributions id, or None if the
        distribution already exists (nothing is written in that case).
        """
        sym = _symbol(symbol)
        dist_id = self.add_distribution(
            sym, ex_date, amount_per_share, pay_date=pay_date,
            currency=currency, dist_type=dist_type, source=source,
        )
        if dist_id is None:
            return None
        shares = self._held_shares(sym)
        total = float(amount_per_share) * shares
        self.add_transaction(
            sym, "DIVIDEND", amount=total, date=ex_date, note=source or dist_type
        )
        return dist_id

    def import_dividend_history(self, symbol, dates, amounts=None, dist_type="dividend", source=""):
        """Bulk import dividend history. Returns the number of NEW rows inserted.

        ``dates``/``amounts`` may be lists or a pandas Series (e.g. a yfinance
        ``.dividends`` Series, in which case pass the Series as ``dates`` and
        its values as ``amounts``; the index is used for dates). NaN amounts
        are skipped. Dedupes on (symbol, ex_date, amount_per_share).
        """
        try:
            import pandas as pd
        except ImportError:  # pragma: no cover
            pd = None

        if pd is not None and isinstance(dates, pd.Series):
            idx, vals = dates.index, dates.values
        else:
            idx, vals = dates, amounts

        inserted = 0
        for d, a in zip(list(idx), list(vals)):
            if a is None:
                continue
            try:
                af = float(a)
            except (TypeError, ValueError):
                continue
            if math.isnan(af):
                continue
            if hasattr(d, "date") and not isinstance(d, str):
                d = d.date().isoformat() if hasattr(d, "date") else str(d)
            elif hasattr(d, "isoformat") and not isinstance(d, str):
                d = d.isoformat()
            if self.add_distribution(symbol, d, af, dist_type=dist_type, source=source) is not None:
                inserted += 1
        return inserted

    # ------------------------------------------------------------------ #
    # CSV import (v0.2 requirement 10)
    # ------------------------------------------------------------------ #
    CSV_COLUMNS = ("date", "symbol", "tx_type", "quantity", "price",
                   "amount", "fees", "note", "dist_type")

    def import_csv(self, path) -> dict:
        """Import transactions/dividends from a CSV file. Deterministic, per-row.

        Schema (header required): ``date,symbol,tx_type,quantity,price,amount,fees,note,dist_type``
          BUY/SELL   quantity > 0 and price >= 0 required (fractional allowed)
          SPLIT      quantity = split ratio (> 0)
          DIVIDEND   price > 0 = amount PER SHARE (routed through
                     record_dividend: distributions row + matching DIVIDEND
                     transaction; deduped on (symbol, ex_date, per-share)).
                     The ``amount``/``fees`` columns are not used for DIVIDEND
                     rows — total cash is derived by the ledger from shares
                     held at the ex-date, never stored as per-share.
        Rows are applied in date order (stable within a date) so SELL/oversell
        validation sees a consistent ledger. Invalid rows are collected in
        ``errors`` and never abort the import.
        Returns {"ok", "imported", "skipped", "errors": [{"row", "error"}]}.
        """
        import csv
        from pathlib import Path

        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"CSV not found: {p}")

        rows: list[dict] = []
        with p.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            fields = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
            missing = [c for c in ("date", "symbol", "tx_type") if c not in fields]
            if missing:
                raise ValueError(
                    f"CSV missing required column(s): {missing}; "
                    f"expected header: {','.join(self.CSV_COLUMNS)}"
                )
            for i, raw in enumerate(reader, start=2):  # line 1 is the header
                row = {(k or "").strip().lower(): (v or "").strip()
                       for k, v in raw.items() if k}
                row["_line"] = i
                rows.append(row)

        if not rows:
            return {"ok": False, "imported": 0, "skipped": 0,
                    "errors": [{"row": 0, "error": "CSV contains no data rows"}]}

        rows.sort(key=lambda r: (r.get("date") or "", r["_line"]))

        imported = skipped = 0
        errors: list[dict] = []
        for row in rows:
            line = row.pop("_line")
            try:
                sym = row.get("symbol", "")
                ttype = (row.get("tx_type") or "").upper()
                date = _iso_date(row.get("date"), "date")
                if not sym:
                    raise ValueError("missing symbol")

                if ttype in ("BUY", "SELL"):
                    qty = _num(row.get("quantity"), "quantity")
                    price = _num(row.get("price"), "price")
                    if qty <= 0:
                        raise ValueError(f"{ttype} requires quantity > 0")
                    if price < 0:
                        raise ValueError(f"{ttype} requires price >= 0")
                    fees = _num(row.get("fees") or 0, "fees")
                    self.add_transaction(sym, ttype, quantity=qty, price=price,
                                         date=date, fees=fees, note=row.get("note", ""))
                    imported += 1

                elif ttype == "SPLIT":
                    ratio = _num(row.get("quantity"), "quantity")
                    if ratio <= 0:
                        raise ValueError("SPLIT requires quantity = ratio > 0")
                    self.apply_split(sym, ratio, date)
                    imported += 1

                elif ttype == "DIVIDEND":
                    per_share = _num(row.get("price") or 0, "price")
                    if per_share <= 0:
                        raise ValueError("DIVIDEND requires price = amount per share > 0")
                    dist_type = (row.get("dist_type") or "dividend").lower()
                    if dist_type not in ("dividend", "return_of_capital"):
                        raise ValueError(
                            f"dist_type must be dividend|return_of_capital, got {dist_type!r}")
                    source = row.get("note", "")
                    if self.record_dividend(sym, date, per_share,
                                            dist_type=dist_type, source=source) is None:
                        skipped += 1
                    else:
                        imported += 1

                else:
                    raise ValueError(
                        f"unknown tx_type {ttype!r} (use BUY|SELL|SPLIT|DIVIDEND)")
            except Exception as exc:  # noqa: BLE001 — per-row isolation
                errors.append({"row": line, "error": f"{type(exc).__name__}: {exc}"})

        return {"ok": imported > 0, "imported": imported,
                "skipped": skipped, "errors": errors}

    def apply_split(self, symbol, ratio, date) -> int:
        """Record a stock split as a SPLIT transaction; returns the row id.

        Replay scales shares by the ratio and leaves total_cost UNCHANGED (a
        split is not a cash flow), so avg_cost rescales by 1/ratio — e.g. a
        2-for-1 halves the per-share basis.
        """
        r = _num(ratio, "ratio")
        if r <= 0:
            raise ValueError(f"split ratio must be > 0, got {r}")
        return self.add_transaction(
            symbol, "SPLIT", quantity=r, price=0.0, amount=0.0,
            date=date, note=f"split {r:g}:1",
        )

    # ------------------------------------------------------------------ #
    # reads / math
    # ------------------------------------------------------------------ #
    def _held_shares(self, symbol) -> float:
        sym = _symbol(symbol)
        with self._connect() as conn:
            r = self._replay(conn, sym)
        return r["shares"]

    @staticmethod
    def _replay(conn, sym: str) -> dict:
        txs = [dict(r) for r in conn.execute(
            "SELECT * FROM transactions WHERE symbol=? ORDER BY date, id", (sym,))]
        dists = [dict(r) for r in conn.execute(
            "SELECT * FROM distributions WHERE symbol=? ORDER BY ex_date, id", (sym,))]
        # events: transactions (tie 0) processed BEFORE distributions (tie 1)
        # on the same date, so a same-day buy counts toward shares-at-ex-date
        # (keeps record_dividend's cash amount consistent with the replay).
        events = sorted(
            [(t["date"], 0, "T", t) for t in txs]
            + [(d["ex_date"] or "9999-12-31", 1, "D", d) for d in dists],
            key=lambda e: (e[0], e[1]),
        )
        shares = total_cost = realized = dividends = roc = 0.0
        first_date = None
        for _, _, kind, row in events:
            if first_date is None:
                first_date = row.get("date") or row.get("ex_date")
            if kind == "D":
                total = float(row["amount_per_share"]) * shares
                if row["dist_type"] == "return_of_capital":
                    roc += total
                else:  # 'dividend' and 'unknown'
                    dividends += total
                continue
            ttype = row["tx_type"]
            if ttype == "BUY":
                cost = row["quantity"] * row["price"] + (row["fees"] or 0.0)
                shares += row["quantity"]
                total_cost += cost
            elif ttype == "SELL":
                avg = total_cost / shares if shares > 0 else 0.0
                proceeds = row["quantity"] * row["price"] - (row["fees"] or 0.0)
                realized += proceeds - row["quantity"] * avg
                total_cost -= row["quantity"] * avg
                shares -= row["quantity"]
            elif ttype == "SPLIT":
                r = row["quantity"] or 0.0
                if r > 0:
                    shares *= r
                    # Cost basis is UNCHANGED by a split (no cash flow); only
                    # the share count scales, so avg_cost rescales by 1/r.
                    # (v0.2 audit fix 2026-12-17: this used to also divide
                    # total_cost by r, understating avg_cost by r^2 and
                    # overstating total_return.)
            elif ttype == "DIVIDEND":
                amt = row["amount"] or 0.0
                # Count directly only if no distributions row already covers
                # this cash (same symbol, same ex-date, matching total amount).
                covered = any(
                    d["ex_date"] == row["date"]
                    and abs(float(d["amount_per_share"]) * shares - amt)
                    <= max(_EPS, abs(amt) * _EPS)
                    for d in dists
                )
                if not covered:
                    dividends += amt
        return {
            "shares": shares,
            "avg_cost": (total_cost / shares) if shares > 0 else None,
            "total_cost": total_cost,
            "realized_pnl": realized,
            "dividends_received": dividends,
            "roc_received": roc,
            "first_date": first_date,
        }

    def positions(self, price_map=None, annualize_income=False) -> dict:
        """Per-symbol positions keyed by symbol (transactions or distributions).

        See module docstring for the returns math. ``price_map`` maps
        symbol -> current price; symbols missing from it get ``None`` for
        market-dependent components. ``annualize_income`` annualizes
        ``income_yield_pct`` over the holding period.
        """
        price_map = price_map or {}
        with self._connect() as conn:
            syms = [r["symbol"] for r in conn.execute(
                "SELECT DISTINCT symbol FROM transactions UNION SELECT DISTINCT symbol FROM distributions"
            )]
            out = {}
            today = _date.today()
            for sym in sorted(syms):
                r = self._replay(conn, sym)
                price = price_map.get(sym)
                try:
                    price = float(price) if price is not None else None
                    if price is not None and (math.isnan(price) or price < 0):
                        price = None
                except (TypeError, ValueError):
                    price = None
                shares = r["shares"]
                mv = shares * price if price is not None else None
                unrealized = (mv - r["total_cost"]) if mv is not None else None
                income = r["dividends_received"] + r["roc_received"]
                total_return = None
                if mv is not None and r["total_cost"] > 0:
                    total_return = (mv + r["realized_pnl"] + income - r["total_cost"]) / r["total_cost"]
                total_pnl = None
                if mv is not None:
                    total_pnl = mv + r["realized_pnl"] + income - r["total_cost"]
                income_yield = (income / r["total_cost"] * 100.0) if r["total_cost"] > 0 else None
                if annualize_income and income_yield is not None and r["first_date"]:
                    try:
                        first = datetime.fromisoformat(r["first_date"]).date()
                    except ValueError:
                        first = None
                    if first is not None:
                        years = (today - first).days / 365.25
                        income_yield = income_yield / years if years > 0 else None
                out[sym] = {
                    "shares": shares,
                    "avg_cost": r["avg_cost"],
                    "total_cost": r["total_cost"],
                    "realized_pnl": r["realized_pnl"],
                    "market_value": mv,
                    "unrealized_pnl": unrealized,
                    "total_pnl": total_pnl,
                    "total_return": total_return,
                    "total_return_pct": total_return * 100.0 if total_return is not None else None,
                    "dividends_received": r["dividends_received"],
                    "roc_received": r["roc_received"],
                    "income_yield_pct": income_yield,
                }
        return out

    def realized_pnl(self, symbol) -> float:
        """Cumulative realized P&L for one symbol (0.0 if no history)."""
        sym = _symbol(symbol)
        with self._connect() as conn:
            return self._replay(conn, sym)["realized_pnl"]

    def trades(self, symbol=None) -> list:
        """Transaction rows as dicts, ordered by (date, id). Optional symbol filter."""
        with self._connect() as conn:
            if symbol is not None:
                rows = conn.execute(
                    "SELECT * FROM transactions WHERE symbol=? ORDER BY date, id", (_symbol(symbol),))
            else:
                rows = conn.execute("SELECT * FROM transactions ORDER BY date, id")
            return [dict(r) for r in rows]

    def dividends(self, symbol=None, year=None) -> list:
        """DIVIDEND transaction rows as dicts. Optional symbol/year filters.

        ``year`` matches the transaction date's ISO year (``date[:4]``).
        """
        with self._connect() as conn:
            if symbol is not None:
                rows = conn.execute(
                    "SELECT * FROM transactions WHERE tx_type='DIVIDEND' AND symbol=? ORDER BY date, id",
                    (_symbol(symbol),))
            else:
                rows = conn.execute(
                    "SELECT * FROM transactions WHERE tx_type='DIVIDEND' ORDER BY date, id")
            out = [dict(r) for r in rows]
        if year is not None:
            y = int(year)
            out = [t for t in out if t["date"][:4] == str(y)]
        return out

    def distributions(self, symbol=None) -> list:
        """Distributions rows as dicts, ordered by (symbol, ex_date)."""
        with self._connect() as conn:
            if symbol is not None:
                rows = conn.execute(
                    "SELECT * FROM distributions WHERE symbol=? ORDER BY ex_date, id", (_symbol(symbol),))
            else:
                rows = conn.execute("SELECT * FROM distributions ORDER BY symbol, ex_date, id")
            return [dict(r) for r in rows]

    def distribution_history(self, symbol) -> list:
        """Distributions for one symbol, sorted by ex_date ascending."""
        return self.distributions(symbol)

    def totals(self) -> dict:
        """Portfolio-wide aggregates across all positions.

        ``market_value``/``unrealized_pnl``/``total_return``/``total_return_pct``
        are None when ANY held symbol lacks a price in the internal position
        computation (prices are never fabricated).
        """
        pos = self.positions()
        invested = sum(p["total_cost"] for p in pos.values())
        priced = all(p["market_value"] is not None for p in pos.values()) if pos else True
        market_value = sum(p["market_value"] for p in pos.values()) if priced else None
        unrealized = sum(p["unrealized_pnl"] for p in pos.values()) if priced else None
        realized = sum(p["realized_pnl"] for p in pos.values())
        dividends_total = sum(p["dividends_received"] for p in pos.values())
        roc_total = sum(p["roc_received"] for p in pos.values())
        total_return = None
        if priced and invested > 0:
            total_return = (market_value + realized + dividends_total + roc_total - invested) / invested
        return {
            "invested": invested,
            "market_value": market_value,
            "unrealized_pnl": unrealized,
            "realized_pnl": realized,
            "dividends_total": dividends_total,
            "roc_total": roc_total,
            "total_return": total_return,
            "total_return_pct": total_return * 100.0 if total_return is not None else None,
        }