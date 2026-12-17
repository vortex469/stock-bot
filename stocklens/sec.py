"""SEC EDGAR access — official filings and company facts.

Read-only. Uses data.sec.gov (no API key). Caches the ticker->CIK map.
Every response is timestamped; failures return None/empty, never invented data.
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import DATA_DIR, SEC_USER_AGENT

BASE = "https://data.sec.gov"
TICKER_CACHE = DATA_DIR / "sec_ticker_cik.json"
_CACHE_TTL_S = 7 * 24 * 3600
_last_request = 0.0
# Last underlying HTTP/parse error (for diagnostics); None when the last call succeeded.
LAST_ERROR: str | None = None

# Financial concept keys we extract from company facts (annual + quarterly).
_FACT_KEYS = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
    ),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
    "total_assets": ("Assets",),
    "total_liabilities": ("Liabilities",),
    "stockholders_equity": ("StockholdersEquity",),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "cash_and_equivalents": ("CashAndCashEquivalentsAtCarryingValue",),
    "free_cash_flow_proxy_ocf": ("NetCashProvidedByUsedInOperatingActivities",),
}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_json(url: str) -> dict | list | None:
    global _last_request, LAST_ERROR
    # Be polite: SEC asks for <= 10 requests/second.
    wait = 0.25 - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    # NOTE: do NOT send Accept-Encoding — SEC's edge 403s "gzip, deflate".
    # The declared User-Agent is required (generic Python UAs are blocked).
    req = urllib.request.Request(url, headers={"User-Agent": SEC_USER_AGENT, "Accept": "application/json"})
    try:
        _last_request = time.monotonic()
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                import gzip

                raw = gzip.decompress(raw)
            LAST_ERROR = None
            return json.loads(raw)
    except Exception as exc:
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
        return None


def _cik_map() -> dict[str, str]:
    """ticker -> 10-digit CIK, cached for a week."""
    if TICKER_CACHE.exists():
        age = time.time() - TICKER_CACHE.stat().st_mtime
        if age < _CACHE_TTL_S:
            try:
                return json.loads(TICKER_CACHE.read_text())
            except json.JSONDecodeError:
                pass
    data = _get_json("https://www.sec.gov/files/company_tickers.json")
    if not isinstance(data, dict):
        return {}
    mapping = {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in data.values()}
    try:
        TICKER_CACHE.write_text(json.dumps(mapping))
    except OSError:
        pass
    return mapping


def get_cik(symbol: str) -> str | None:
    return _cik_map().get(symbol.upper())


def company_facts(symbol: str) -> dict | None:
    """Selected key financials (annual + quarterly) from SEC company facts."""
    cik = get_cik(symbol)
    if not cik:
        return None
    data = _get_json(f"{BASE}/submissions/CIK{cik}.json")
    if not isinstance(data, dict):
        return None
    facts = _get_json(f"{BASE}/api/xbrl/companyfacts/CIK{cik}.json")
    if not isinstance(facts, dict):
        return None
    us_gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    out: dict = {"symbol": symbol.upper(), "cik": cik, "source": "sec_edgar", "fetched_at_utc": _utcnow()}
    for label, concepts in _FACT_KEYS.items():
        for concept in concepts:
            node = us_gaap.get(concept)
            if not node:
                continue
            units = node.get("units") or {}
            unit = next((u for u in ("USD", "USD/shares", "shares") if u in units), None)
            if not unit:
                continue
            entries = units[unit]
            annual = [
                {"fy": e.get("fy"), "period": e.get("fp"), "form": e.get("form"),
                 "end": e.get("end"), "val": e.get("val")}
                for e in entries
                if e.get("form", "").startswith("10-K") and e.get("fp") == "FY"
            ]
            quarterly = [
                {"fy": e.get("fy"), "period": e.get("fp"), "form": e.get("form"),
                 "end": e.get("end"), "val": e.get("val")}
                for e in entries
                if e.get("form", "").startswith("10-Q")
            ]
            annual = sorted(annual, key=lambda e: e["end"] or "")[-5:]
            quarterly = sorted(quarterly, key=lambda e: e["end"] or "")[-5:]
            if annual or quarterly:
                out[label] = {"concept": concept, "unit": unit, "annual": annual, "quarterly": quarterly}
                break
    return out if len(out) > 3 else None


def recent_filings(symbol: str, form: str | None = None, count: int = 10) -> list[dict] | None:
    """Recent filings (optionally filtered by form, e.g. '10-Q', '8-K')."""
    cik = get_cik(symbol)
    if not cik:
        return None
    data = _get_json(f"{BASE}/submissions/CIK{cik}.json")
    if not isinstance(data, dict):
        return None
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    out = []
    for i, f in enumerate(forms):
        if form and f != form.upper():
            continue
        accession = recent.get("accessionNumber", [""] * len(forms))[i]
        doc = recent.get("primaryDocument", [""] * len(forms))[i]
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{accession.replace('-', '')}/{doc}"
        )
        out.append(
            {
                "form": f,
                "filed": recent.get("filingDate", [""] * len(forms))[i],
                "report_date": recent.get("reportDate", [""] * len(forms))[i],
                "accession": accession,
                "url": url,
            }
        )
        if len(out) >= count:
            break
    return out