"""CSV import planning: StockLens CSV, Schwab Positions, Schwab Transactions.

``plan(raw_bytes, opening_date=None)`` detects the format and turns every data
row into a planned operation, or a skip with a reason. Nothing is written
here; ``PortfolioDB.run_import`` applies the plan (dry run for the preview,
committed and audited on Confirm).

Privacy: the account line at the top of a Schwab export ("... for account
<name> ...123 as of ...") is read only for its as-of date. The account name
and number are never returned, stored or logged, and neither is the file
name.

Formats
-------
StockLens CSV   header ``date,symbol,tx_type,quantity,price,amount,fees,note,dist_type``
Schwab Positions  "Symbol, Description, Qty (Quantity), Price, ..., Cost Basis,
                ..., Asset Type". One opening BUY per security:
                quantity = Qty, price = Cost Basis / Qty (fees are inside the
                cost basis), dated ``opening_date`` (the user chooses), note
                "Schwab opening balance". Skipped: cash, money-market funds,
                totals rows, options, rows without quantity or cost basis,
                symbols already held (an opening balance would double-count).
Schwab Transactions  "Date, Action, Symbol, Description, Quantity, Price,
                Fees & Comm, Amount". Mapped: Buy, Sell, Reinvest Shares (BUY),
                Qualified Dividend, Non-Qualified Div(idend), Cash Dividend
                (dividend), Return Of Capital (return_of_capital), Reinvest Dividend
                (dividend: the income side of a DRIP; its Reinvest Shares row
                is the BUY, so the cash is counted once as income and once
                as cost, never twice as income). Dividends carry the cash
                received; per-share is derived from shares held on that date.
                A Reinvest Dividend that repeats another dividend row of the
                same symbol, date and cash in the file is skipped (one payout,
                one income row). Anything else is listed as unmapped, never
                guessed.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date as _date

from .portfolio import _iso_date

FORMATS = {
    "stocklens": "StockLens CSV",
    "schwab_positions": "Schwab Positions export",
    "schwab_transactions": "Schwab Transactions export",
}

STOCKLENS_COLUMNS = ("date", "symbol", "tx_type", "quantity", "price", "amount", "fees",
                     "note", "dist_type")
SCHWAB_POSITIONS_COLUMNS = ("Symbol", "Description", "Qty (Quantity)", "Price", "Cost Basis",
                            "Asset Type")
SCHWAB_TRANSACTIONS_COLUMNS = ("Date", "Action", "Symbol", "Description", "Quantity", "Price",
                               "Fees & Comm", "Amount")

#: Shown in the dashboard and CLI help.
COLUMNS_HINT = (
    "StockLens CSV: " + ",".join(STOCKLENS_COLUMNS)
    + " · Schwab Positions export (" + ", ".join(SCHWAB_POSITIONS_COLUMNS) + ")"
    + " · Schwab Transactions export (" + ", ".join(SCHWAB_TRANSACTIONS_COLUMNS) + ")"
)

OPENING_NOTE = "Schwab opening balance"

# Schwab action -> (kind, tx_type | dist_type, note)
_SCHWAB_ACTIONS = {
    "buy": ("trade", "BUY", "Schwab buy"),
    "sell": ("trade", "SELL", "Schwab sell"),
    "reinvest shares": ("trade", "BUY", "Schwab reinvest shares"),
    "qualified dividend": ("dividend_cash", "dividend", "Schwab qualified dividend"),
    "non-qualified div": ("dividend_cash", "dividend", "Schwab non-qualified dividend"),
    "non-qualified dividend": ("dividend_cash", "dividend", "Schwab non-qualified dividend"),
    "cash dividend": ("dividend_cash", "dividend", "Schwab cash dividend"),
    "return of capital": ("dividend_cash", "return_of_capital", "Schwab return of capital"),
    "reinvest dividend": ("dividend_cash", "dividend", "Schwab reinvest dividend"),
}
# order within one date: trades, then income. Same rule as the ledger replay
# (same-day transactions before distributions), so a dividend's derived
# per-share and its "already covered" check see the same share count.
_DAY_ORDER = {"BUY": 0, "SELL": 1, "dividend_cash": 2}


class ImportFormatError(ValueError):
    """The file is not a CSV format we recognise (message lists the formats)."""


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").strip().strip('"')).lower()


def _num(cell):
    """'$1,234.56' / '-$1.00' / '($1.00)' / '12.5%' / '--' / 'N/A' -> float|None."""
    if cell is None:
        return None
    c = str(cell).strip()
    if c in ("", "--", "N/A", "n/a", "NA"):
        return None
    neg = c.startswith("(") and c.endswith(")")
    c = c.strip("()").replace("$", "").replace(",", "").replace("%", "").strip()
    try:
        v = float(c)
    except ValueError:
        return None
    return -v if neg else v


def _col(header: list, *names) -> int | None:
    """Index of the first header matching any name (case-insensitive; a
    Schwab 'Short (Long Name)' header matches either part)."""
    normed = [_norm(h) for h in header]
    for name in names:
        n = _norm(name)
        for i, h in enumerate(normed):
            if h == n:
                return i
            m = re.fullmatch(r"(.*?) \((.*)\)", h)
            if m and n in (m.group(1), m.group(2)):
                return i
    return None


def _as_of(lines: list) -> str | None:
    """As-of date from a Schwab title line; nothing else from that line."""
    for line in lines[:3]:
        m = re.search(r"as of .*?(\d{4})/(\d{2})/(\d{2})", line) or \
            re.search(r"as of .*?(\d{1,2})/(\d{1,2})/(\d{4})", line)
        if m:
            g = m.groups()
            y, mo, d = (g if len(g[0]) == 4 else (g[2], g[0], g[1]))
            try:
                return _date(int(y), int(mo), int(d)).isoformat()
            except ValueError:
                return None
    return None


def detect(rows: list) -> tuple[str, int]:
    """-> (format, header_row_index)."""
    for i, r in enumerate(rows[:15]):
        normed = {_norm(c) for c in r}
        if {"date", "symbol", "tx_type"} <= normed:
            return "stocklens", i
        if _col(r, "Symbol") is not None and _col(r, "Qty", "Quantity") is not None \
                and _col(r, "Cost Basis") is not None:
            return "schwab_positions", i
        if all(_col(r, n) is not None for n in ("Date", "Action", "Symbol", "Quantity", "Amount")):
            return "schwab_transactions", i
    raise ImportFormatError("unrecognised CSV. Expected one of: " + COLUMNS_HINT)


def plan(raw: bytes, opening_date=None) -> dict:
    """Parse ``raw`` CSV bytes -> {"format", "format_label", "as_of", "ops",
    "unmapped", "needs_opening_date"}. Raises ImportFormatError."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    lines = text.splitlines()
    rows = list(csv.reader(io.StringIO(text)))
    fmt, h = detect(rows)
    header, body = rows[h], [(h + 2 + k, r) for k, r in enumerate(rows[h + 1:])]
    body = [(ln, r) for ln, r in body if any(c.strip() for c in r)]
    out = {"format": fmt, "format_label": FORMATS[fmt], "as_of": _as_of(lines),
           "ops": [], "unmapped": [], "needs_opening_date": False}
    if fmt == "stocklens":
        out["ops"] = _plan_stocklens(header, body)
    elif fmt == "schwab_positions":
        if not opening_date:
            out["needs_opening_date"] = True
            return out
        out["ops"] = _plan_positions(header, body, _opening(opening_date))
    else:
        out["ops"], out["unmapped"] = _plan_transactions(header, body)
    return out


def _opening(value) -> str:
    d = _iso_date(value, "opening date")
    if d > _date.today().isoformat():
        raise ImportFormatError(f"opening date {d} is in the future")
    return d


# --------------------------------------------------------------------------- #
def _plan_stocklens(header, body) -> list:
    keys = [_norm(c) for c in header]
    ops = []
    for line, r in body:
        row = {k: (r[i].strip() if i < len(r) else "") for i, k in enumerate(keys) if k}
        t = (row.get("tx_type") or "").upper()
        op = {"line": line, "source_action": t, "symbol": (row.get("symbol") or "").upper(),
              "tx_type": t, "date": row.get("date"), "note": row.get("note", "")}
        try:
            if t in ("BUY", "SELL"):
                fees = _num(row.get("fees")) or 0.0
                if fees < 0:
                    raise ValueError(f"fees must be >= 0, got {fees}")
                op.update(kind="trade", quantity=_req(row, "quantity"), price=_req(row, "price"),
                          fees=fees)
            elif t == "SPLIT":
                op.update(kind="split", quantity=_req(row, "quantity"))
            elif t == "DIVIDEND":
                dt = (row.get("dist_type") or "dividend").lower()
                if dt not in ("dividend", "return_of_capital"):
                    raise ValueError(f"dist_type must be dividend|return_of_capital, got {dt!r}")
                per_share = _req(row, "price")
                if per_share <= 0:
                    raise ValueError("DIVIDEND requires price = amount per share > 0")
                op.update(kind="dividend_per_share", per_share=per_share, price=per_share,
                          dist_type=dt)
            else:
                raise ValueError(f"unknown tx_type {t!r} (use BUY|SELL|SPLIT|DIVIDEND)")
        except ValueError as exc:
            op.update(kind="invalid", error=str(exc))
        ops.append(op)
    ops.sort(key=lambda o: (o.get("date") or "", o["line"]))
    return ops


def _req(row, key):
    v = _num(row.get(key))
    if v is None:
        raise ValueError(f"missing or non-numeric {key}")
    return v


# --------------------------------------------------------------------------- #
def _is_money_market(sym: str, desc: str, asset: str) -> bool:
    a, d = asset.lower(), desc.lower()
    return ("money market" in a or "cash" in a or "money market" in d or "money fund" in d
            or bool(re.fullmatch(r"[A-Z]{3}XX", sym)))


def _plan_positions(header, body, opening: str) -> list:
    ci = {k: _col(header, *names) for k, names in {
        "sym": ("Symbol",), "desc": ("Description",), "qty": ("Qty", "Quantity"),
        "cost": ("Cost Basis",), "asset": ("Asset Type", "Security Type")}.items()}

    def cell(r, k):
        i = ci[k]
        return r[i].strip() if i is not None and i < len(r) else ""

    ops, seen = [], set()
    for line, r in body:
        sym, desc, asset = cell(r, "sym"), cell(r, "desc"), cell(r, "asset")
        op = {"line": line, "source_action": "Position", "symbol": sym, "kind": "trade",
              "tx_type": "BUY", "date": opening, "fees": 0.0, "note": OPENING_NOTE}
        low = sym.lower()
        qty, cost = _num(cell(r, "qty")), _num(cell(r, "cost"))
        if low.startswith(("positions total", "account total")) or low.endswith(" total"):
            op["skip"] = "totals row"
        elif low.startswith("cash & cash investments") or _is_money_market(sym, desc, asset):
            op["skip"] = "cash / money market"
        elif "option" in asset.lower() or " " in sym:
            op["skip"] = "options are not imported"
        elif not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-/]{0,14}", sym):
            op["skip"] = "not a security row"
        elif qty is None or qty <= 0:
            op["skip"] = "no positive quantity"
        elif cost is None or cost < 0:
            op["skip"] = "no cost basis in the export"
        elif sym in seen:
            op["skip"] = "duplicate symbol row"
        else:
            seen.add(sym)
            op.update(quantity=qty, price=cost / qty, cash=cost, held_check=True,
                      reason="cost basis / quantity")
        if op.get("skip"):
            op["symbol"] = sym if re.fullmatch(r"[A-Z0-9.\-/]{1,15}", sym) else ""
            if not op["symbol"]:
                op["source_action"] = sym[:40]
        ops.append(op)
    return ops


# --------------------------------------------------------------------------- #
def _schwab_date(cell: str) -> str | None:
    """'12/15/2026' or '12/15/2026 as of 12/12/2026' -> ISO; the 'as of'
    (effective) date wins when present."""
    found = re.findall(r"(\d{1,2})/(\d{1,2})/(\d{4})", cell or "")
    if not found:
        return None
    m, d, y = found[-1]
    try:
        return _date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _plan_transactions(header, body) -> tuple[list, list]:
    ci = {k: _col(header, *names) for k, names in {
        "date": ("Date",), "action": ("Action",), "sym": ("Symbol",), "qty": ("Quantity",),
        "price": ("Price",), "fees": ("Fees & Comm", "Fees & Commissions", "Fees"),
        "amount": ("Amount",)}.items()}

    def cell(r, k):
        i = ci[k]
        return r[i].strip() if i is not None and i < len(r) else ""

    ops, unmapped = [], {}
    for line, r in body:
        action, sym = cell(r, "action"), cell(r, "sym").upper()
        d = _schwab_date(cell(r, "date"))
        base = {"line": line, "source_action": action, "symbol": sym, "date": d}
        if cell(r, "date").lower().startswith("transactions total") or not action:
            ops.append({**base, "kind": "invalid", "skip": "totals row"})
            continue
        m = _SCHWAB_ACTIONS.get(_norm(action))
        if m is None:
            u = unmapped.setdefault(action, {"action": action, "count": 0, "lines": []})
            u["count"] += 1
            u["lines"].append(line)
            ops.append({**base, "kind": "invalid", "skip": "unmapped action (not imported)"})
            continue
        kind, typ, note = m
        op = {**base, "kind": kind, "note": note}
        if not d:
            op["skip"] = "unreadable date"
        elif not sym:
            op["skip"] = "no symbol"
        elif kind == "trade":
            qty, price = _num(cell(r, "qty")), _num(cell(r, "price"))
            if qty is None or price is None:
                op["skip"] = "missing quantity or price"
            else:
                op.update(tx_type=typ, quantity=abs(qty), price=abs(price),
                          fees=abs(_num(cell(r, "fees")) or 0.0), dedupe=True)
        else:
            cash = _num(cell(r, "amount"))
            if cash is None or cash <= 0:
                op["skip"] = "no positive cash amount"
            else:
                op.update(tx_type="DIVIDEND", dist_type=typ, cash=cash,
                          reason="per-share = cash / shares held that day")
        ops.append(op)
    _dedupe_reinvest_dividends(ops)
    ops.sort(key=lambda o: (o.get("date") or "9999",
                            _DAY_ORDER.get(o.get("kind") if o.get("kind") == "dividend_cash"
                                           else o.get("tx_type"), 3), o["line"]))
    return ops, list(unmapped.values())


def _dedupe_reinvest_dividends(ops: list) -> None:
    """A Reinvest Dividend is the same payout as a dividend row listed for
    the same symbol, date and cash (some exports list both): skip it so the
    income is counted once. Pairs it with its Reinvest Shares BUY in the note
    when one exists on that symbol and date."""
    income = [o for o in ops if o.get("kind") == "dividend_cash" and not o.get("skip")]
    for o in income:
        if o["source_action"].strip().lower() != "reinvest dividend":
            continue
        dup = next((x for x in income if x is not o and not x.get("skip")
                    and x["source_action"].strip().lower() != "reinvest dividend"
                    and x["symbol"] == o["symbol"] and x["date"] == o["date"]
                    and abs(x["cash"] - o["cash"]) < 1e-6), None)
        if dup is not None:
            o["skip"] = (f"same payout as the {dup['source_action']} row on line {dup['line']} "
                         "(counted once)")
            continue
        if any(x.get("source_action", "").strip().lower() == "reinvest shares"
               and x["symbol"] == o["symbol"] and x["date"] == o["date"] for x in ops):
            o["note"] = "Schwab reinvest dividend (reinvested, see Reinvest Shares)"
