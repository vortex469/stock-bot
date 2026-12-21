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
from datetime import datetime, timedelta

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
CREATE TABLE IF NOT EXISTS import_batches (
    batch_id     TEXT PRIMARY KEY,
    created_at   TEXT NOT NULL,
    format       TEXT NOT NULL,
    rows_added   INTEGER NOT NULL,
    rows_skipped INTEGER NOT NULL,
    source       TEXT NOT NULL DEFAULT '',
    undone_at    TEXT,
    replaces_batch TEXT
);
"""

# transaction_audit, v2 definition. v1 lacked 'INSERT', batch_id, and
# required before_json; init_schema rebuilds a v1 table into this one.
_AUDIT_TABLE = """
CREATE TABLE {name} (
    audit_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_id                    INTEGER NOT NULL,
    action                   TEXT NOT NULL CHECK (action IN ('INSERT','UPDATE','DELETE','UNDO')),
    changed_at               TEXT NOT NULL,
    before_json              TEXT,
    after_json               TEXT,
    linked_distribution_json TEXT,
    source                   TEXT NOT NULL DEFAULT '',
    undone_by                INTEGER,
    batch_id                 TEXT
)"""
_AUDIT_COLUMNS_V1 = ("audit_id, tx_id, action, changed_at, before_json, after_json, "
                     "linked_distribution_json, source, undone_by")

#: PRAGMA user_version after init_schema.
#: 1 = transaction_audit added (2026-12-19).
#: 2 = audit records imports (action INSERT + batch_id) and import_batches
#:     (2026-12-19). transactions/distributions are never altered.
#: 3 = import_batches.replaces_batch: an import that replaced an earlier
#:     batch in the same transaction (2026-12-20).
SCHEMA_VERSION = 3

#: Fields an edit may change. DIVIDEND rows: date and note only (the cash
#: amount follows from per-share x shares held; to change it, delete and
#: record the dividend again).
EDITABLE_FIELDS = ("date", "symbol", "tx_type", "quantity", "price", "fees", "note")
DIVIDEND_EDITABLE_FIELDS = ("date", "note")


def _utc_now() -> str:
    from datetime import timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TransactionNotFound(LookupError):
    """No transaction (or audit entry) with that id."""


class LedgerConflict(ValueError):
    """The change would leave a symbol's history invalid (e.g. a later SELL
    selling more shares than held) or the row changed since it was audited.
    Nothing is written."""

_EPS = 1e-6
# A position with |shares| <= HELD_EPS is CLOSED everywhere (ledger checks,
# market value, holdings, share series, intelligence): fractional DRIP buys
# can leave a float residue (~1e-12) after a full sale (review W5).
HELD_EPS = _EPS


def _ro_uri(path) -> str:
    """A read-only SQLite URI for ``path``. Path.as_uri() percent-encodes
    '#', '?' and '%', which a raw f"file:{path}" would misparse (the path
    cut short, mode=ro dropped, a stray file created)."""
    from pathlib import Path as _P
    return _P(path).resolve().as_uri() + "?mode=ro"

#: A cash dividend paid when no shares are held is recorded against the last
#: day held only if that full sale was at most this many days before the pay
#: date (ex-date to pay date is days to a few weeks); otherwise it is an error.
AFTER_SALE_DAYS = 31
AFTER_SALE_NOTE = "paid after sale; entitled on ex-date"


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
        from . import config

        self.path = str(path or config.data_path("PORTFOLIO_DB"))
        self._shared, self._sp_depth = None, 0
        self.init_schema()

    # ------------------------------------------------------------------ #
    # connection / schema
    # ------------------------------------------------------------------ #
    @contextmanager
    def _connect(self):
        shared = getattr(self, "_shared", None)
        if shared is not None:
            # inside run_import: one connection, one outer transaction; each
            # nested call is a savepoint so a failed row leaves no trace
            name = f"sp{id(shared)}_{self._sp_depth}"
            self._sp_depth += 1
            shared.execute(f"SAVEPOINT {name}")
            try:
                yield shared
                shared.execute(f"RELEASE {name}")
            except BaseException:
                shared.execute(f"ROLLBACK TO {name}")
                shared.execute(f"RELEASE {name}")
                raise
            finally:
                self._sp_depth -= 1
            return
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

    @staticmethod
    def pending_migration(path=None) -> bool:
        """True when opening ``path`` would change its schema (new file,
        older user_version, or a missing table/column). Read-only."""
        from pathlib import Path as _P

        from . import config
        path = _P(path or config.data_path("PORTFOLIO_DB"))
        if not path.exists():
            return True
        conn = sqlite3.connect(_ro_uri(path), uri=True)
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                return True
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"transactions", "distributions", "import_batches",
                    "transaction_audit"} <= tables:
                return True
            cols = {r[1] for r in conn.execute("PRAGMA table_info(import_batches)")}
            return "replaces_batch" not in cols
        finally:
            conn.close()

    @classmethod
    @contextmanager
    def for_preview(cls, path=None):
        """A PortfolioDB for a dry run that never changes the schema of the
        real file: if a migration is pending, the database is copied (SQLite
        backup API, read-only source) into a temporary directory and the copy
        is migrated and used; the copy is deleted afterwards. Yields
        (db, migrated_copy: bool)."""
        import tempfile
        from pathlib import Path as _P

        from . import config
        path = _P(path or config.data_path("PORTFOLIO_DB"))
        if not cls.pending_migration(path):
            yield cls(path), False
            return
        with tempfile.TemporaryDirectory(prefix="stocklens-preview-") as tmp:
            copy = _P(tmp) / "portfolio.db"
            if path.exists():
                src = sqlite3.connect(_ro_uri(path), uri=True)
                dst = sqlite3.connect(copy)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
            yield cls(copy), True

    def init_schema(self) -> None:
        """Create tables if they do not exist, migrate the audit table to v2
        and stamp the schema version. Idempotent. transactions and
        distributions are never altered; a v1 transaction_audit is rebuilt
        (rows and ids kept) in one transaction."""
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
        conn = sqlite3.connect(self.path, isolation_level=None)
        try:
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' "
                               "AND name='transaction_audit'").fetchone()
            if row is None or "'INSERT'" not in row[0]:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if row is None:
                        conn.execute(_AUDIT_TABLE.format(name="transaction_audit"))
                    else:
                        conn.execute(_AUDIT_TABLE.format(name="transaction_audit_v2"))
                        conn.execute(f"INSERT INTO transaction_audit_v2 ({_AUDIT_COLUMNS_V1}) "
                                     f"SELECT {_AUDIT_COLUMNS_V1} FROM transaction_audit")
                        conn.execute("DROP TABLE transaction_audit")
                        conn.execute("ALTER TABLE transaction_audit_v2 RENAME TO transaction_audit")
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
            conn.execute("CREATE INDEX IF NOT EXISTS idx_transaction_audit_tx "
                         "ON transaction_audit (tx_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_transaction_audit_batch "
                         "ON transaction_audit (batch_id)")
            cols = {r[1] for r in conn.execute("PRAGMA table_info(import_batches)")}
            if "replaces_batch" not in cols:
                conn.execute("ALTER TABLE import_batches ADD COLUMN replaces_batch TEXT")
            if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        finally:
            conn.close()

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
        if fees < 0:
            raise ValueError(f"fees must be >= 0, got {fees}")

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
            # the current-holdings check above misses a backdated SELL: replay
            # the symbol in this transaction so an invalid history rolls back
            self._validate_ledger(conn, sym)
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
        if aps <= 0:
            raise ValueError(f"amount_per_share must be > 0, got {aps}")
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
        at the end of ``ex_date``. With no shares held then, only the
        distribution is recorded (history); no zero-cash transaction is written. Dedupes on (symbol, ex_date, amount_per_share) via
        ``add_distribution``; returns the distributions id, or None if the
        distribution already exists (nothing is written in that case).
        """
        sym = _symbol(symbol)
        ex_iso = _iso_date(ex_date, "ex_date")
        with self._connect() as conn:
            shares = self._shares_on(conn, sym, ex_iso)
        dist_id = self.add_distribution(
            sym, ex_date, amount_per_share, pay_date=pay_date,
            currency=currency, dist_type=dist_type, source=source,
        )
        if dist_id is None or shares <= _EPS:
            return dist_id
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

    def import_csv(self, path, opening_date=None, source="cli") -> dict:
        """Import a CSV file in one audited batch (undo with undo_import).

        Formats are detected (stocklens.portfolio_import): StockLens CSV
        (``date,symbol,tx_type,quantity,price,amount,fees,note,dist_type``),
        Schwab Positions (needs ``opening_date``) and Schwab Transactions.
        Rows apply in date order; a bad row is reported and never aborts the
        others. Returns {"ok", "imported", "skipped", "errors": [{"row",
        "error"}], "rows", "unmapped", "format", "batch_id"}.
        """
        from pathlib import Path

        from . import portfolio_import as pim

        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"CSV not found: {p}")
        planned = pim.plan(p.read_bytes(), opening_date=opening_date)
        if planned["needs_opening_date"]:
            raise ValueError("a Schwab Positions export needs an opening date "
                             f"(the export is as of {planned['as_of'] or 'unknown'})")
        if not planned["ops"]:
            return {"ok": False, "imported": 0, "skipped": 0, "rows": [], "unmapped": [],
                    "format": planned["format"], "batch_id": None,
                    "errors": [{"row": 0, "error": "CSV contains no data rows"}]}
        res = self.run_import(planned["ops"], commit=True, fmt=planned["format"], source=source)
        return {"ok": res["added"] > 0, "imported": res["added"], "skipped": res["skipped"],
                "errors": [{"row": r["line"], "error": r["reason"]}
                           for r in res["rows"] if r["status"] == "error"],
                "rows": res["rows"], "unmapped": planned["unmapped"],
                "format": planned["format"], "batch_id": res["batch_id"]}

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
        return PortfolioDB._replay_rows(txs, dists)

    @staticmethod
    def _replay_rows(txs: list, dists: list) -> dict:
        """The ledger replay over one symbol's rows (pure: no I/O). Shared by
        ``positions()`` and the v0.8 intelligence reducers, so both compute
        shares, cost basis and income with the same rules."""
        txs = sorted(txs, key=lambda r: (r["date"], r["id"]))
        dists = sorted(dists, key=lambda r: (r["ex_date"] or "9999-12-31", r["id"]))
        # events: transactions (tie 0) processed BEFORE distributions (tie 1)
        # on the same date, so a same-day buy counts toward shares-at-ex-date
        # (keeps record_dividend's cash amount consistent with the replay).
        events = sorted(
            [(t["date"], 0, "T", t) for t in txs]
            + [(d["ex_date"] or "9999-12-31", 1, "D", d) for d in dists],
            key=lambda e: (e[0], e[1]),
        )
        pairs = PortfolioDB._pair_dividends(txs, dists)        # tx id -> distribution
        paired = {d["id"] for d in pairs.values()}
        shares = total_cost = realized = dividends = roc = 0.0
        first_date = None
        for _, _, kind, row in events:
            if first_date is None:
                first_date = row.get("date") or row.get("ex_date")
            if kind == "D":
                if row["id"] in paired:      # its DIVIDEND transaction carries the cash
                    continue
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
                # The stored cash is the fact (what was received). It is not
                # re-derived from per-share x shares, so editing an earlier
                # trade can neither double-count nor change received income.
                amt = row["amount"] or 0.0
                d = pairs.get(row["id"])
                if d is not None and d["dist_type"] == "return_of_capital":
                    roc += amt
                else:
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
        market-dependent components, except closed positions (0 shares),
        whose market value is 0 without a price. ``annualize_income`` annualizes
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
                # a closed position (no shares) is worth 0 with or without a
                # quote (same rule as portfolio_intel.dollar_gain), so one
                # unquotable sold ticker cannot blank the portfolio totals
                if abs(shares) <= HELD_EPS:
                    mv = 0.0
                else:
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

    # ------------------------------------------------------------------ #
    # v0.8 read-only helpers (portfolio intelligence; no writes, no schema
    # change). Every figure comes from the same replay as positions().
    # ------------------------------------------------------------------ #
    def _rows_until(self, on_date: str) -> tuple[list, list]:
        with self._connect() as conn:
            txs = [dict(r) for r in conn.execute(
                "SELECT * FROM transactions WHERE date<=? ORDER BY date, id", (on_date,))]
            dists = [dict(r) for r in conn.execute(
                "SELECT * FROM distributions WHERE ex_date IS NOT NULL AND ex_date<=? "
                "ORDER BY ex_date, id", (on_date,))]
        return txs, dists

    def holdings_on(self, on_date) -> dict:
        """Symbols with shares > 0 at the end of ``on_date`` (ledger rows dated
        on or before it): {symbol: {shares, total_cost, avg_cost, first_date,
        realized_pnl, dividends_received, roc_received}}."""
        d = _iso_date(on_date)
        txs, dists = self._rows_until(d)
        out = {}
        for sym in sorted({t["symbol"] for t in txs}):
            r = self._replay_rows([t for t in txs if t["symbol"] == sym],
                                  [x for x in dists if x["symbol"] == sym])
            if r["shares"] > HELD_EPS:
                out[sym] = r
        return out

    def share_series(self, start, end) -> dict:
        """Daily shares per symbol for every calendar date in [start, end]:
        {symbol: {date: shares}} for symbols held at any point in the range."""
        s, e = _iso_date(start, "start"), _iso_date(end, "end")
        if s > e:
            raise ValueError("start must be on or before end")
        txs, _ = self._rows_until(e)
        out: dict = {}
        for sym in sorted({t["symbol"] for t in txs}):
            rows = [t for t in txs if t["symbol"] == sym]
            series, i, shares = {}, 0, 0.0
            day = datetime.fromisoformat(s).date()
            last = datetime.fromisoformat(e).date()
            while i < len(rows) and rows[i]["date"] < s:
                shares = self._apply_shares(shares, rows[i])
                i += 1
            while day <= last:
                iso = day.isoformat()
                while i < len(rows) and rows[i]["date"] <= iso:
                    shares = self._apply_shares(shares, rows[i])
                    i += 1
                series[iso] = shares
                day += timedelta(days=1)
            if any(v > HELD_EPS for v in series.values()):
                out[sym] = series
        return out

    @staticmethod
    def _apply_shares(shares: float, row: dict) -> float:
        q = row["quantity"] or 0.0
        if row["tx_type"] == "BUY":
            return shares + q
        if row["tx_type"] == "SELL":
            return shares - q
        if row["tx_type"] == "SPLIT" and q > 0:
            return shares * q
        return shares

    def income_events(self, start, end) -> list:
        """Recorded income with ex-date in [start, end], replay rules: an
        unpaired distribution × shares held on its ex-date, or a DIVIDEND
        transaction's stored cash typed by its paired distribution (None when
        unpaired). [{symbol, ex_date, dist_type, amount_per_share, shares,
        cash, kind: "distribution"|"dividend_cash"}] by (ex_date, symbol)."""
        s, e = _iso_date(start, "start"), _iso_date(end, "end")
        txs, dists = self._rows_until(e)
        out = []
        for sym in sorted({t["symbol"] for t in txs} | {d["symbol"] for d in dists}):
            t = [x for x in txs if x["symbol"] == sym]
            d = [x for x in dists if x["symbol"] == sym]
            pairs = self._pair_dividends(t, d)
            paired = {x["id"] for x in pairs.values()}

            def held(on):
                return self._replay_rows([x for x in t if x["date"] <= on], [])["shares"]

            for row in d:
                if row["id"] in paired or not (s <= row["ex_date"] <= e):
                    continue
                sh = held(row["ex_date"])
                out.append({"symbol": sym, "ex_date": row["ex_date"],
                            "dist_type": row["dist_type"],
                            "amount_per_share": float(row["amount_per_share"]),
                            "shares": sh, "cash": float(row["amount_per_share"]) * sh,
                            "kind": "distribution"})
            for row in t:
                if row["tx_type"] != "DIVIDEND" or not (s <= row["date"] <= e):
                    continue
                pd_ = pairs.get(row["id"])
                out.append({"symbol": sym, "ex_date": row["date"],
                            "dist_type": pd_["dist_type"] if pd_ else None,
                            "amount_per_share": float(pd_["amount_per_share"]) if pd_ else None,
                            "shares": held(row["date"]), "cash": float(row["amount"] or 0.0),
                            "kind": "dividend_cash"})
        out.sort(key=lambda r: (r["ex_date"], r["symbol"], r["kind"]))
        return out

    def opening_balance_info(self, as_of=None) -> dict:
        """Opening-balance imports in the ledger (v0.8 §3.4): a BUY noted
        "Schwab opening balance" or a schwab_positions import batch that was
        not undone. {"present", "date" (earliest opening BUY), "batches"}."""
        from .portfolio_import import OPENING_NOTE

        cutoff = _iso_date(as_of, "as_of") if as_of else "9999-12-31"
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MIN(date) AS d, COUNT(*) AS n FROM transactions "
                "WHERE tx_type='BUY' AND note=? AND date<=?", (OPENING_NOTE, cutoff)).fetchone()
            # a batch counts only through its transactions dated <= as_of (P5,
            # review V3): one imported entirely after as_of is not in the ledger
            brow = conn.execute(
                "SELECT COUNT(DISTINCT b.batch_id) AS n, MIN(t.date) AS d "
                "FROM import_batches b "
                "JOIN transaction_audit a ON a.batch_id = b.batch_id AND a.action = 'INSERT' "
                "JOIN transactions t ON t.id = a.tx_id "
                "WHERE b.format = 'schwab_positions' AND b.undone_at IS NULL "
                "AND t.date <= ?", (cutoff,)).fetchone()
        dates = [d for d in (row["d"], brow["d"]) if d]
        batches = int(brow["n"] or 0)
        return {"present": bool(row["n"]) or bool(batches),
                "date": min(dates) if dates else None, "batches": batches}

    # ------------------------------------------------------------------ #
    # list / edit / delete / undo (every change audited, all-or-nothing)
    # ------------------------------------------------------------------ #
    def list_transactions(self, symbol=None, newest_first=True) -> list:
        """Transaction rows as dicts, newest first by (date, id) by default."""
        rows = self.trades(symbol)
        return list(reversed(rows)) if newest_first else rows

    def get_transaction(self, tx_id) -> dict:
        with self._connect() as conn:
            row = self._tx_row(conn, tx_id)
        return row

    def audit_log(self, limit=50, tx_id=None) -> list:
        """Audit entries newest first; JSON columns decoded."""
        with self._connect() as conn:
            if tx_id is not None:
                rows = conn.execute(
                    "SELECT * FROM transaction_audit WHERE tx_id=? ORDER BY audit_id DESC LIMIT ?",
                    (int(tx_id), int(limit)))
            else:
                rows = conn.execute(
                    "SELECT * FROM transaction_audit ORDER BY audit_id DESC LIMIT ?", (int(limit),))
            return [self._decode_audit(dict(r)) for r in rows]

    def update_transaction(self, tx_id, changes: dict, source="") -> dict:
        """Edit one transaction. Writes the previous row to transaction_audit,
        applies the change and re-validates the affected symbols' histories in
        ONE database transaction: on any error nothing is written.

        Raises TransactionNotFound, ValueError (bad field/value) or
        LedgerConflict (history would become invalid). Returns
        ``{"transaction": new_row, "audit_id": int}``."""
        changes = {k: v for k, v in (changes or {}).items() if v is not None}
        unknown = set(changes) - set(EDITABLE_FIELDS)
        if unknown:
            raise ValueError(f"not editable: {sorted(unknown)}; editable: {list(EDITABLE_FIELDS)}")
        if not changes:
            raise ValueError("no changes given")
        with self._connect() as conn:
            before = self._tx_row(conn, tx_id)
            linked = None
            if before["tx_type"] == "DIVIDEND":
                bad = set(changes) - set(DIVIDEND_EDITABLE_FIELDS)
                if bad:
                    raise ValueError(
                        f"a DIVIDEND transaction allows only {list(DIVIDEND_EDITABLE_FIELDS)}; "
                        "to change the amount, delete it and record the dividend again")
                linked = self._linked_distribution(conn, before)
                after = dict(before)
                if "note" in changes:
                    after["note"] = str(changes["note"])
                if "date" in changes:
                    after["date"] = _iso_date(changes["date"])
            else:
                after = self._validated_trade(before, changes)
            conn.execute(
                "UPDATE transactions SET symbol=?, tx_type=?, quantity=?, price=?, amount=?, "
                "fees=?, date=?, note=? WHERE id=?",
                (after["symbol"], after["tx_type"], after["quantity"], after["price"],
                 after["amount"], after["fees"], after["date"], after["note"], before["id"]))
            if before["tx_type"] == "DIVIDEND" and after["date"] != before["date"]:
                # the cash received is the fact and stays; a date with no
                # shares held cannot have paid it, so refuse rather than zero it
                held = self._shares_on(conn, after["symbol"], after["date"])
                if held <= _EPS:
                    raise ValueError(f"no {after['symbol']} shares held on {after['date']}, "
                                     "so this dividend cannot be dated there")
                if linked is not None:
                    conn.execute("UPDATE distributions SET ex_date=?, amount_per_share=? "
                                 "WHERE id=?",
                                 (after["date"], float(after["amount"] or 0.0) / held,
                                  linked["id"]))
            for sym in {before["symbol"], after["symbol"]}:
                self._validate_ledger(conn, sym)
            audit_id = self._audit(conn, before["id"], "UPDATE", before, after, linked, source)
            new_row = self._tx_row(conn, tx_id)
        return {"transaction": new_row, "audit_id": audit_id}

    def delete_transaction(self, tx_id, source="") -> dict:
        """Delete one transaction (a DIVIDEND also removes its linked
        distributions row). Previous rows go to transaction_audit first; the
        remaining history is re-validated (deleting a BUY that a later SELL
        needs raises LedgerConflict). Returns ``{"deleted": row,
        "linked_distribution": row|None, "audit_id": int}``."""
        with self._connect() as conn:
            before = self._tx_row(conn, tx_id)
            linked = (self._linked_distribution(conn, before)
                      if before["tx_type"] == "DIVIDEND" else None)
            conn.execute("DELETE FROM transactions WHERE id=?", (before["id"],))
            if linked is not None:
                conn.execute("DELETE FROM distributions WHERE id=?", (linked["id"],))
            self._validate_ledger(conn, before["symbol"])
            audit_id = self._audit(conn, before["id"], "DELETE", before, None, linked, source)
        return {"deleted": before, "linked_distribution": linked, "audit_id": audit_id}

    def undo(self, audit_id, source="") -> dict:
        """Reverse one UPDATE or DELETE audit entry. A deleted row comes back
        under its original id (and its linked distribution, if any); an edit
        reverts to the audited previous row, provided the row still matches
        the audited result (else LedgerConflict). Each entry can be undone
        once; the undo is itself audited. Returns ``{"transaction": row,
        "audit_id": int}``."""
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM transaction_audit WHERE audit_id=?",
                             (int(audit_id),)).fetchone()
            if r is None:
                raise TransactionNotFound(f"no audit entry {audit_id}")
            entry = self._decode_audit(dict(r))
            if entry["action"] == "UNDO":
                raise ValueError("an undo cannot itself be undone; edit the transaction instead")
            if entry["undone_by"] is not None:
                raise LedgerConflict(f"audit entry {audit_id} was already undone "
                                     f"(by entry {entry['undone_by']})")
            if entry["action"] == "INSERT":
                new_id = self._undo_insert(conn, entry, source)
                return {"transaction": None, "removed": entry["after"], "audit_id": new_id}
            prev, linked = entry["before"], entry["linked_distribution"]
            tx_id = entry["tx_id"]
            current = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
            current = dict(current) if current is not None else None
            if entry["action"] == "DELETE":
                if current is not None:
                    raise LedgerConflict(f"transaction id {tx_id} exists again; cannot restore")
                conn.execute(
                    "INSERT INTO transactions (id, symbol, tx_type, quantity, price, amount, fees, date, note) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    tuple(prev[k] for k in ("id", "symbol", "tx_type", "quantity", "price",
                                            "amount", "fees", "date", "note")))
                if linked is not None:
                    if conn.execute("SELECT 1 FROM distributions WHERE id=?", (linked["id"],)).fetchone():
                        raise LedgerConflict(f"distribution id {linked['id']} exists again; cannot restore")
                    conn.execute(
                        "INSERT INTO distributions (id, symbol, ex_date, pay_date, amount_per_share, "
                        "currency, dist_type, source) VALUES (?,?,?,?,?,?,?,?)",
                        tuple(linked[k] for k in ("id", "symbol", "ex_date", "pay_date",
                                                  "amount_per_share", "currency", "dist_type", "source")))
            else:  # UPDATE
                if current is None:
                    raise LedgerConflict(f"transaction id {tx_id} no longer exists; cannot revert the edit")
                if not self._same_row(current, entry["after"]):
                    raise LedgerConflict(f"transaction id {tx_id} changed after audit entry "
                                         f"{audit_id}; undo the later change first")
                conn.execute(
                    "UPDATE transactions SET symbol=?, tx_type=?, quantity=?, price=?, amount=?, "
                    "fees=?, date=?, note=? WHERE id=?",
                    tuple(prev[k] for k in ("symbol", "tx_type", "quantity", "price", "amount",
                                            "fees", "date", "note")) + (tx_id,))
                if linked is not None:
                    conn.execute("UPDATE distributions SET ex_date=?, amount_per_share=? WHERE id=?",
                                 (linked["ex_date"], linked["amount_per_share"], linked["id"]))
            for sym in {prev["symbol"]} | ({current["symbol"]} if current else set()):
                self._validate_ledger(conn, sym)
            restored = self._tx_row(conn, tx_id)
            new_id = self._audit(conn, tx_id, "UNDO", current, restored, linked, source)
            conn.execute("UPDATE transaction_audit SET undone_by=? WHERE audit_id=?",
                         (new_id, int(audit_id)))
        return {"transaction": restored, "audit_id": new_id}

    # -- helpers ----------------------------------------------------------- #
    @staticmethod
    def _tx_row(conn, tx_id) -> dict:
        try:
            tid = int(tx_id)
        except (TypeError, ValueError):
            raise TransactionNotFound(f"invalid transaction id {tx_id!r}") from None
        r = conn.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
        if r is None:
            raise TransactionNotFound(f"no transaction with id {tid}")
        return dict(r)

    @staticmethod
    def _same_row(a: dict, b: dict) -> bool:
        keys = ("symbol", "tx_type", "quantity", "price", "amount", "fees", "date", "note")
        return all(a.get(k) == b.get(k) for k in keys)

    @staticmethod
    def _validated_trade(before: dict, changes: dict) -> dict:
        """BUY/SELL/SPLIT edit -> full new row, same rules as add_transaction."""
        after = dict(before)
        if "symbol" in changes:
            after["symbol"] = _symbol(changes["symbol"])
        if "tx_type" in changes:
            t = str(changes["tx_type"]).strip().upper()
            if t not in ("BUY", "SELL", "SPLIT"):
                raise ValueError("tx_type can be changed to BUY, SELL or SPLIT only")
            after["tx_type"] = t
        if "date" in changes:
            after["date"] = _iso_date(changes["date"])
        if "fees" in changes:
            after["fees"] = _num(changes["fees"], "fees")
            if after["fees"] < 0:
                raise ValueError("fees must be >= 0")
        if "note" in changes:
            after["note"] = str(changes["note"])
        if "quantity" in changes:
            after["quantity"] = _num(changes["quantity"], "quantity")
        if "price" in changes:
            after["price"] = _num(changes["price"], "price")
        t = after["tx_type"]
        if t in ("BUY", "SELL"):
            if after["quantity"] is None or after["quantity"] <= 0:
                raise ValueError(f"{t} quantity must be > 0")
            if after["price"] is None or after["price"] < 0:
                raise ValueError(f"{t} price must be >= 0")
            after["amount"] = after["quantity"] * after["price"]
        else:  # SPLIT: ratio in quantity
            if after["quantity"] is None or after["quantity"] <= 0:
                raise ValueError("split ratio (quantity) must be > 0")
            after["price"], after["amount"] = 0.0, 0.0
        return after

    @staticmethod
    def _shares_on(conn, sym: str, on_date: str) -> float:
        """Shares held at the end of ``on_date`` (transactions dated on or
        before it, same ordering as the replay)."""
        shares = 0.0
        for r in conn.execute(
                "SELECT tx_type, quantity FROM transactions WHERE symbol=? AND date<=? "
                "ORDER BY date, id", (sym, on_date)):
            q = r["quantity"] or 0.0
            if r["tx_type"] == "BUY":
                shares += q
            elif r["tx_type"] == "SELL":
                shares -= q
            elif r["tx_type"] == "SPLIT" and q > 0:
                shares *= q
        return shares

    @staticmethod
    def _pair_dividends(txs, dists) -> dict:
        """DIVIDEND transaction id -> the distributions row written with it.

        record_dividend and the cash import write the distribution and the
        DIVIDEND transaction together, so on one symbol and date the k-th
        DIVIDEND transaction (by id) pairs with the k-th distribution (by
        id). The pairing does not look at amounts or share counts, so it
        survives edits to earlier trades. Distributions beyond the number of
        DIVIDEND transactions on a date stay unpaired (history-only rows)."""
        by_date_d: dict = {}
        for d in sorted(dists, key=lambda r: r["id"]):
            by_date_d.setdefault(d["ex_date"], []).append(d)
        out, seen = {}, {}
        for t in sorted(txs, key=lambda r: r["id"]):
            if t["tx_type"] != "DIVIDEND":
                continue
            k = seen.get(t["date"], 0)
            seen[t["date"]] = k + 1
            cands = by_date_d.get(t["date"]) or []
            if k < len(cands):
                out[t["id"]] = cands[k]
        return out

    def _linked_distribution(self, conn, tx: dict):
        """The distributions row written with this DIVIDEND transaction (see
        _pair_dividends), or None for a standalone DIVIDEND row."""
        txs = [dict(r) for r in conn.execute(
            "SELECT id, tx_type, date FROM transactions WHERE symbol=? AND date=? "
            "AND tx_type='DIVIDEND'", (tx["symbol"], tx["date"]))]
        dists = [dict(d) for d in conn.execute(
            "SELECT * FROM distributions WHERE symbol=? AND ex_date=?",
            (tx["symbol"], tx["date"]))]
        return self._pair_dividends(txs, dists).get(tx["id"])

    def _validate_ledger(self, conn, sym: str) -> None:
        """Replay one symbol (see _replay_check). While a replacing import
        runs, checks are deferred: the symbol is collected and the whole
        ledger is checked once, after the old rows are gone AND the new ones
        are in (an intermediate state may be invalid; the result may not)."""
        deferred = getattr(self, "_deferred_validation", None)
        if deferred is not None:
            deferred.add(sym)
            return
        self._replay_check(conn, sym)

    @staticmethod
    def _replay_check(conn, sym: str) -> None:
        """Replay one symbol: no SELL may exceed shares held at that point."""
        shares = 0.0
        for r in conn.execute("SELECT id, tx_type, quantity, date FROM transactions "
                              "WHERE symbol=? ORDER BY date, id", (sym,)):
            q = r["quantity"] or 0.0
            if r["tx_type"] == "BUY":
                shares += q
            elif r["tx_type"] == "SELL":
                if q > shares + _EPS:
                    raise LedgerConflict(
                        f"{sym}: SELL #{r['id']} on {r['date']} sells {q:g} but only "
                        f"{shares:g} would be held — change not applied")
                shares -= q
            elif r["tx_type"] == "SPLIT" and q > 0:
                shares *= q

    @staticmethod
    def _audit(conn, tx_id, action, before, after, linked, source) -> int:
        import json
        from datetime import timezone
        cur = conn.execute(
            "INSERT INTO transaction_audit (tx_id, action, changed_at, before_json, after_json, "
            "linked_distribution_json, source) VALUES (?,?,?,?,?,?,?)",
            (int(tx_id), action, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             json.dumps(before), json.dumps(after) if after is not None else None,
             json.dumps(linked) if linked is not None else None, str(source or "")))
        return int(cur.lastrowid)

    @staticmethod
    def _decode_audit(row: dict) -> dict:
        import json
        return {
            "audit_id": row["audit_id"], "tx_id": row["tx_id"], "action": row["action"],
            "changed_at": row["changed_at"], "source": row["source"],
            "undone_by": row["undone_by"],
            "batch_id": row.get("batch_id"),
            "before": json.loads(row["before_json"]) if row["before_json"] else None,
            "after": json.loads(row["after_json"]) if row["after_json"] else None,
            "linked_distribution": (json.loads(row["linked_distribution_json"])
                                    if row["linked_distribution_json"] else None),
        }

    # ------------------------------------------------------------------ #
    # imports: one batch, previewed by a rolled-back dry run, audited
    # ------------------------------------------------------------------ #
    def run_import(self, ops: list, *, commit: bool, fmt: str, source: str = "",
                   expect_digest: str | None = None, replaces: str | None = None) -> dict:
        """Apply planned import operations (see stocklens.portfolio_import) in
        ONE SQLite transaction, each row in its own savepoint.

        commit=False is the preview: everything runs, then rolls back, so the
        result is exactly what Confirm would write. commit=True writes,
        audits every new transaction as INSERT under one batch_id and records
        the batch in import_batches. When ``expect_digest`` is given and the
        outcome differs from the previewed one (the portfolio changed in
        between), nothing is written and LedgerConflict is raised.

        ``replaces``: an earlier batch to undo FIRST, in the same transaction,
        so the old rows are gone before the new ones are applied (and before
        dedupe looks). The new batch records it (replaces_batch); one
        ``undo_import`` of the new batch removes the new rows and restores
        the old ones. Refused if the old batch is unknown or already undone,
        or if the import would add nothing (the old rows are kept).

        Returns {"rows": [...], "added", "skipped", "errors", "digest",
        "batch_id" (None unless written), "replaces", "replaced_removed"}."""
        import hashlib
        import json
        import uuid

        conn = sqlite3.connect(self.path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        self._shared, self._sp_depth = conn, 0
        rows = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            new_batch = uuid.uuid4().hex[:12]
            replaced = None
            if replaces:
                # remove the old batch's rows only: its own predecessor stays
                # undone (W1), and the ledger is checked at the end (W3)
                self._deferred_validation = set()
                replaced = self.undo_import(replaces, source=source,
                                            restore_replaced=False)
            max_tx = conn.execute("SELECT COALESCE(MAX(id), 0) FROM transactions").fetchone()[0]
            # re-import dedupe compares with rows that existed BEFORE this
            # batch, counting multiplicity (two identical fills in one file
            # are two fills; a re-import of that file skips both)
            self._batch_max_tx, self._dedupe_claims = max_tx, {}
            for op in ops:
                rows.append(self._apply_op(op))
            # cash dividends: per-share from shares held that day AS THE
            # LEDGER COUNTS THEM (same-day trades before distributions), so
            # recorded income equals the broker's cash exactly
            for op, row in zip(ops, rows):
                if row["status"] == "add" and op.get("_dist_id") and not op.get("_after_sale"):
                    held = self._shares_on(conn, _symbol(op["symbol"]), _iso_date(op["date"]))
                    if held > _EPS:
                        conn.execute("UPDATE distributions SET amount_per_share=? WHERE id=?",
                                     (float(op["cash"]) / held, op["_dist_id"]))
                        row["price"] = float(op["cash"]) / held
            if replaces:
                touched, self._deferred_validation = self._deferred_validation, None
                for sym in sorted(touched):
                    self._replay_check(conn, sym)       # LedgerConflict -> nothing written
            added = sum(r["status"] == "add" for r in rows)
            skipped = sum(r["status"] == "skip" for r in rows)
            errors = sum(r["status"] == "error" for r in rows)
            digest = hashlib.sha256(json.dumps(
                [[r.get("line"), r["status"], r.get("symbol"), r.get("tx_type"), r.get("quantity"),
                  r.get("price"), r.get("cash"), r.get("date")] for r in rows]
                + [["replaces", str(replaces or ""), replaced and replaced["removed"]]],
                sort_keys=True, default=str).encode()).hexdigest()[:32]
            batch_id = None
            if commit:
                if expect_digest is not None and expect_digest != digest:
                    raise LedgerConflict("the portfolio or the file changed since the preview; "
                                         "preview again before confirming")
                if replaces and not added:
                    raise ValueError(f"the import adds nothing, so batch {replaces} was not "
                                     "replaced (nothing written)")
                if added:
                    batch_id = new_batch
                    new = [dict(r) for r in conn.execute(
                        "SELECT * FROM transactions WHERE id > ? ORDER BY id", (max_tx,))]
                    for tx in new:
                        linked = (self._linked_distribution(conn, tx)
                                  if tx["tx_type"] == "DIVIDEND" else None)
                        aid = self._audit(conn, tx["id"], "INSERT", None, tx, linked, source)
                        conn.execute("UPDATE transaction_audit SET batch_id=? WHERE audit_id=?",
                                     (batch_id, aid))
                    conn.execute(
                        "INSERT INTO import_batches (batch_id, created_at, format, rows_added, "
                        "rows_skipped, source, replaces_batch) VALUES (?,?,?,?,?,?,?)",
                        (batch_id, _utc_now(), fmt, added, skipped + errors, str(source or ""),
                         str(replaces) if replaces else None))
                    # the replacement's UNDO entries belong to the NEW batch,
                    # so undo_import(new) knows exactly which rows to restore
                    for aid in (replaced["audit_ids"] if replaced else []):
                        conn.execute("UPDATE transaction_audit SET batch_id=? WHERE audit_id=?",
                                     (batch_id, aid))
                conn.execute("COMMIT")
            else:
                conn.execute("ROLLBACK")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            self._shared = None
            self._batch_max_tx, self._dedupe_claims = None, {}
            self._deferred_validation = None
            conn.close()
        return {"rows": rows, "added": added, "skipped": skipped, "errors": errors,
                "digest": digest, "batch_id": batch_id, "replaces": replaces or None,
                "replaced_removed": replaced["removed"] if replaced else 0}

    def _apply_op(self, op: dict) -> dict:
        """One planned row -> {"status": add|skip|error, "reason", ...}."""
        out = {k: op.get(k) for k in ("line", "source_action", "symbol", "tx_type", "quantity",
                                      "price", "fees", "cash", "date", "note", "dist_type")}
        if op.get("skip"):
            out.update(status="skip", reason=op["skip"])
            return out
        if op.get("error"):
            out.update(status="error", reason=op["error"])
            return out
        try:
            kind = op["kind"]
            if kind == "trade":
                if op.get("held_check"):
                    held = self._held_shares(_symbol(op["symbol"]))
                    if held > _EPS:
                        out.update(status="skip", reason=(
                            f"already held ({held:g} shares): an opening balance would "
                            "double-count"))
                        return out
                if op.get("dedupe") and self._trade_exists(op):
                    out.update(status="skip", reason="already in portfolio (same date, type, "
                                                     "quantity and price)")
                    return out
                self.add_transaction(op["symbol"], op["tx_type"], quantity=op["quantity"],
                                     price=op["price"], date=op["date"], fees=op.get("fees") or 0.0,
                                     note=op.get("note") or "")
            elif kind == "split":
                self.apply_split(op["symbol"], op["quantity"], op["date"])
            elif kind == "dividend_per_share":
                if self.record_dividend(op["symbol"], op["date"], op["per_share"],
                                        dist_type=op["dist_type"], source=op.get("note") or "") is None:
                    out.update(status="skip", reason="dividend already recorded")
                    return out
            elif kind == "dividend_cash":
                res = self._record_dividend_cash(op)
                if res is not None:
                    out.update(status="skip", reason=res)
                    return out
                out["price"] = op.get("per_share")
                if op.get("_recorded"):
                    out["date"], out["note"] = op["_recorded"]
            else:
                raise ValueError(f"unknown operation {kind!r}")
        except (ValueError, LedgerConflict, TransactionNotFound) as exc:
            out.update(status="error", reason=str(exc))
            return out
        out.update(status="add", reason=op.get("reason") or "")
        return out

    def _already_imported(self, key: tuple, where: str, params: tuple) -> bool:
        """True when a pre-batch row matching ``where`` is still unclaimed by
        an earlier identical row of this file (multiplicity-aware dedupe)."""
        max_tx = getattr(self, "_batch_max_tx", None)
        sql = f"SELECT COUNT(*) FROM transactions WHERE {where}"
        if max_tx is not None:
            sql, params = sql + " AND id <= ?", params + (max_tx,)
        with self._connect() as conn:
            existing = conn.execute(sql, params).fetchone()[0]
        claims = getattr(self, "_dedupe_claims", None)
        if claims is None:
            claims = self._dedupe_claims = {}
        if existing > claims.get(key, 0):
            claims[key] = claims.get(key, 0) + 1
            return True
        return False

    def _trade_exists(self, op) -> bool:
        sym, d = _symbol(op["symbol"]), _iso_date(op["date"])
        q, px = float(op["quantity"]), float(op["price"])
        return self._already_imported(
            ("trade", sym, op["tx_type"], d, round(q, 9), round(px, 9)),
            "symbol=? AND tx_type=? AND date=? AND abs(quantity-?) < 1e-9 AND abs(price-?) < 1e-9",
            (sym, op["tx_type"], d, q, px))

    def _record_dividend_cash(self, op):
        """A broker dividend gives the CASH received, not per-share: derive
        per-share from shares held on that date, store the exact cash as the
        DIVIDEND amount. Returns a skip reason or None when written."""
        sym, d = _symbol(op["symbol"]), _iso_date(op["date"])
        cash = float(op["cash"])
        if cash <= 0:
            raise ValueError("dividend cash must be > 0")
        # dedupe on the cash, not the type: Schwab reports one payout as e.g.
        # "Qualified Dividend" + "Non-Qualified Div" rows on the same date
        if self._already_imported(
                ("dividend", sym, d, round(cash, 6)),
                "symbol=? AND tx_type='DIVIDEND' AND date=? AND abs(amount-?) < 1e-6",
                (sym, d, cash)):
            return "dividend already recorded (same date and cash amount)"
        note = op.get("note") or ""
        op["_after_sale"], op["_recorded"] = False, None
        with self._connect() as conn:
            held, on = self._shares_on(conn, sym, d), d
            if held <= _EPS:
                last = self._last_day_held(conn, sym, d)
                if last is None:
                    raise ValueError(f"no {sym} shares held on {d}, so the per-share amount "
                                     "cannot be derived; import the buys first")
                # paid after a full sale: the payout belongs to the shares
                # held on the last day held (entitled on the ex-date, which
                # was on or before it). Dated there; pay date kept.
                on, held = last
                note = AFTER_SALE_NOTE
                op["_after_sale"] = True
                if self._already_imported(
                        ("dividend", sym, on, round(cash, 6)),
                        "symbol=? AND tx_type='DIVIDEND' AND date=? AND abs(amount-?) < 1e-6",
                        (sym, on, cash)):
                    return "dividend already recorded (same date and cash amount)"
            per_share = cash / held
            cur = conn.execute(
                "INSERT INTO distributions (symbol, ex_date, pay_date, amount_per_share, currency, "
                "dist_type, source) VALUES (?,?,?,?,?,?,?)",
                (sym, on, d, per_share, "USD", op["dist_type"], op.get("note") or ""))
            op["_dist_id"] = cur.lastrowid
            conn.execute(
                "INSERT INTO transactions (symbol, tx_type, quantity, price, amount, fees, date, note) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (sym, "DIVIDEND", None, None, cash, 0.0, on, note))
        op["_recorded"] = (on, note)
        op["per_share"] = per_share
        return None

    @staticmethod
    def _last_day_held(conn, sym: str, paid: str):
        """For a payout on ``paid`` when no shares are held: (date, shares) of
        the last day shares were held, if a full sale happened at most
        AFTER_SALE_DAYS before. ``shares`` is the most held during that day
        (holdings entering it, plus same-day buys before the closing sale).
        None when there is no such recent sale (then it is not guessed)."""
        start = (_date.fromisoformat(paid) - timedelta(days=AFTER_SALE_DAYS)).isoformat()
        shares, last = 0.0, None
        day, day_peak = None, 0.0
        for r in conn.execute("SELECT tx_type, quantity, date FROM transactions WHERE symbol=? "
                              "AND date<=? ORDER BY date, id", (sym, paid)):
            if r["date"] != day:
                day, day_peak = r["date"], shares
            q = r["quantity"] or 0.0
            if r["tx_type"] == "BUY":
                shares += q
            elif r["tx_type"] == "SELL":
                shares -= q
            elif r["tx_type"] == "SPLIT" and q > 0:
                shares *= q
            day_peak = max(day_peak, shares)
            if r["tx_type"] == "SELL" and shares <= _EPS and day_peak > _EPS:
                last = (r["date"], day_peak)
        if last is None or shares > _EPS or last[0] < start:
            return None
        return last

    def import_batches(self, limit=20) -> list:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM import_batches ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (int(limit),))]

    def undo_import(self, batch_id, source="", *, restore_replaced: bool = True) -> dict:
        """Remove every transaction (and linked distribution) an import batch
        added, as one change. Refused (LedgerConflict, nothing written) if any
        of them was edited since, or removing them breaks a later transaction.
        A batch that replaced another (``run_import(replaces=...)``) also
        restores the replaced batch's rows, with their original ids, in the
        same transaction; the replaced batch is live again.
        ``restore_replaced=False`` (used by run_import(replaces=...)) removes
        the batch's rows only and leaves its predecessor undone.

        Returns {"batch_id", "removed": n, "audit_ids": [...], "restored": n,
        "restored_batch"}."""
        with self._connect() as conn:
            b = conn.execute("SELECT * FROM import_batches WHERE batch_id=?",
                             (str(batch_id),)).fetchone()
            if b is None:
                raise TransactionNotFound(f"no import batch {batch_id}")
            if b["undone_at"]:
                raise LedgerConflict(f"import batch {batch_id} was already undone")
            entries = [self._decode_audit(dict(r)) for r in conn.execute(
                "SELECT * FROM transaction_audit WHERE batch_id=? AND action='INSERT' "
                "AND undone_by IS NULL ORDER BY audit_id DESC", (str(batch_id),))]
            ids = [self._undo_insert(conn, e, source, validate=False) for e in entries]
            syms = {e["after"]["symbol"] for e in entries}
            old = b["replaces_batch"] if "replaces_batch" in b.keys() else None
            restored = 0
            if old and restore_replaced:
                # the replaced rows only: UNDO entries tagged with this batch
                # whose row was never one of this batch's own INSERTs (ids are
                # AUTOINCREMENT, never reused). A row of this batch the owner
                # removed one by one is NOT brought back (W2).
                own = {r[0] for r in conn.execute(
                    "SELECT tx_id FROM transaction_audit WHERE batch_id=? AND action='INSERT'",
                    (str(batch_id),))}
                gone = [self._decode_audit(dict(r)) for r in conn.execute(
                    "SELECT * FROM transaction_audit WHERE batch_id=? AND action='UNDO' "
                    "ORDER BY audit_id", (str(batch_id),))]
                gone = [g for g in gone if g["tx_id"] not in own]
                for g in gone:
                    row, linked = g["before"], g["linked_distribution"]
                    if conn.execute("SELECT 1 FROM transactions WHERE id=?",
                                    (row["id"],)).fetchone():
                        raise LedgerConflict(f"transaction id {row['id']} exists again; "
                                             f"cannot restore batch {old}")
                    conn.execute(
                        "INSERT INTO transactions (id, symbol, tx_type, quantity, price, amount, "
                        "fees, date, note) VALUES (?,?,?,?,?,?,?,?,?)",
                        tuple(row[k] for k in ("id", "symbol", "tx_type", "quantity", "price",
                                               "amount", "fees", "date", "note")))
                    if linked is not None:
                        conn.execute(
                            "INSERT INTO distributions (id, symbol, ex_date, pay_date, "
                            "amount_per_share, currency, dist_type, source) VALUES (?,?,?,?,?,?,?,?)",
                            tuple(linked[k] for k in ("id", "symbol", "ex_date", "pay_date",
                                                      "amount_per_share", "currency",
                                                      "dist_type", "source")))
                    aid = self._audit(conn, row["id"], "INSERT", None, row, linked, source)
                    conn.execute("UPDATE transaction_audit SET batch_id=? WHERE audit_id=?",
                                 (old, aid))
                    syms.add(row["symbol"])
                    restored += 1
                conn.execute("UPDATE import_batches SET undone_at=NULL WHERE batch_id=?", (old,))
            for sym in syms:
                self._validate_ledger(conn, sym)
            conn.execute("UPDATE import_batches SET undone_at=? WHERE batch_id=?",
                         (_utc_now(), str(batch_id)))
        return {"batch_id": str(batch_id), "removed": len(ids), "audit_ids": ids,
                "restored": restored, "restored_batch": (old or None) if restore_replaced else None}

    def _undo_insert(self, conn, entry, source, validate=True) -> int:
        tx_id, after, linked = entry["tx_id"], entry["after"], entry["linked_distribution"]
        cur = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
        if cur is None:
            raise LedgerConflict(f"imported transaction #{tx_id} no longer exists")
        cur = dict(cur)
        if not self._same_row(cur, after):
            raise LedgerConflict(f"imported transaction #{tx_id} was edited since the import; "
                                 "undo or revert that edit first")
        conn.execute("DELETE FROM transactions WHERE id=?", (tx_id,))
        if linked is not None:
            conn.execute("DELETE FROM distributions WHERE id=?", (linked["id"],))
        if validate:
            self._validate_ledger(conn, cur["symbol"])
        new_id = self._audit(conn, tx_id, "UNDO", cur, None, linked, source)
        conn.execute("UPDATE transaction_audit SET undone_by=? WHERE audit_id=?",
                     (new_id, entry["audit_id"]))
        if entry.get("batch_id"):
            conn.execute("UPDATE transaction_audit SET batch_id=? WHERE audit_id=?",
                         (entry["batch_id"], new_id))
        return new_id
