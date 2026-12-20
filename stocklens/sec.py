"""SEC EDGAR access — official filings and company facts.

Read-only. Uses data.sec.gov (no API key). Caches the ticker->CIK map.
Every response is timestamped; failures return None/empty, never invented data.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config as _config
from .config import DATA_DIR, SEC_USER_AGENT

BASE = "https://data.sec.gov"
TICKER_CACHE = DATA_DIR / "sec_ticker_cik.json"
_DEFAULT_TICKER_CACHE = TICKER_CACHE


def _ticker_cache() -> Path:
    """The ticker->CIK cache: an explicit TICKER_CACHE override wins, else it
    follows config.DATA_DIR at call time (not the import-time folder)."""
    if Path(TICKER_CACHE) != Path(_DEFAULT_TICKER_CACHE):
        return Path(TICKER_CACHE)
    return Path(_config.DATA_DIR) / _DEFAULT_TICKER_CACHE.name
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


_pace_lock = threading.Lock()


def _pace() -> None:
    """Hold every SEC request to >= 0.25 s after the previous one, across
    threads (the wait and the timestamp update happen under one lock)."""
    global _last_request
    with _pace_lock:
        wait = 0.25 - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def _get_json(url: str) -> dict | list | None:
    """SEC JSON, once per URL inside a package scope (stocklens.provider)."""
    from .provider import sec_cached
    return sec_cached("json", url, lambda: _get_json_raw(url))


def _get_json_raw(url: str) -> dict | list | None:
    global LAST_ERROR
    # Be polite: SEC asks for <= 10 requests/second (we space them 0.25 s,
    # across threads: compare builds packages in parallel).
    _pace()
    # NOTE: do NOT send Accept-Encoding — SEC's edge 403s "gzip, deflate".
    # The declared User-Agent is required (generic Python UAs are blocked).
    req = urllib.request.Request(url, headers={"User-Agent": SEC_USER_AGENT, "Accept": "application/json"})
    try:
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


def _read_cik_cache() -> dict[str, str] | None:
    """Parsed ticker->CIK cache file, or None if absent/unreadable/corrupt."""
    try:
        data = json.loads(_ticker_cache().read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data else None


def _write_cik_cache(mapping: dict[str, str]) -> None:
    """Atomic write: temp file in the same directory, then os.replace.

    A crash mid-write leaves the previous cache intact, never a truncated file.
    """
    tmp = None
    try:
        _ticker_cache().parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=_ticker_cache().parent,
                                   prefix=_ticker_cache().name + ".", suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            json.dump(mapping, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, _ticker_cache())
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _cik_map() -> dict[str, str]:
    """ticker -> 10-digit CIK, cached for a week.

    If the cache is stale and the refresh fails, the stale cache is returned
    (CIKs essentially never change) rather than an empty map.
    """
    cached = _read_cik_cache() if _ticker_cache().exists() else None
    if cached is not None:
        age = time.time() - _ticker_cache().stat().st_mtime
        if age < _CACHE_TTL_S:
            return cached
    data = _get_json("https://www.sec.gov/files/company_tickers.json")
    try:
        mapping = {v["ticker"].upper(): str(v["cik_str"]).zfill(10)
                   for v in data.values()} if isinstance(data, dict) else {}
    except (KeyError, TypeError, AttributeError):
        mapping = {}
    if not mapping:
        return cached or {}
    _write_cik_cache(mapping)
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
    facts = _company_facts_json(cik)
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


# --- v0.5 public helpers (docs/v05-contract.md §3.1/§3.3) ------------------
# Parent-owned additions: shared infrastructure for sec_intel.py (F3) and
# fundamentals.company_research (F1). Keep rate limiting identical to _get_json.

FTS_BASE = "https://efts.sec.gov/LATEST/search-index"


def get_json(url: str) -> dict | list | None:
    """Public, rate-limited JSON fetch (None on failure; see LAST_ERROR)."""
    return _get_json(url)


def get_text(url: str, max_bytes: int = 5_000_000) -> str | None:
    """Public rate-limited text fetch with a hard size cap (None on failure);
    once per URL inside a package scope (stocklens.provider)."""
    from .provider import sec_cached
    return sec_cached(f"text:{max_bytes}", url, lambda: _get_text_raw(url, max_bytes))


def _get_text_raw(url: str, max_bytes: int = 5_000_000) -> str | None:
    global LAST_ERROR
    _pace()
    req = urllib.request.Request(url, headers={"User-Agent": SEC_USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                LAST_ERROR = f"response exceeds {max_bytes} bytes"
                return None
            if resp.headers.get("Content-Encoding") == "gzip":
                import gzip

                raw = gzip.decompress(raw)
            LAST_ERROR = None
            return raw.decode("utf-8", errors="replace")
    except Exception as exc:
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
        return None


# Share-count concepts, in preference order per period (contract §3.3).
_SHARE_CONCEPTS = (
    ("us-gaap", "CommonStockSharesOutstanding"),
    ("us-gaap", "CommonStockSharesIssued"),
    ("dei", "EntityCommonStockSharesOutstanding"),
)


_FACTS_MEMO: dict = {}
_FACTS_MEMO_TTL_S = 600


def _company_facts_json(cik: str):
    """companyfacts JSON for *cik*, memoized in-process for 10 minutes.

    Several helpers read the same (large) companyfacts document; the memo
    keeps that to one SEC request per symbol per package build.
    """
    hit = _FACTS_MEMO.get(cik)
    if hit is not None and time.monotonic() - hit[0] < _FACTS_MEMO_TTL_S:
        return hit[1]
    facts = _get_json(f"{BASE}/api/xbrl/companyfacts/CIK{cik}.json")
    if isinstance(facts, dict):
        _FACTS_MEMO[cik] = (time.monotonic(), facts)
    return facts


_DILUTED_WEIGHTED = ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding")


def diluted_weighted_shares(symbol: str) -> list[dict] | None:
    """Income-statement diluted weighted-average shares (3-month periods).

    From XBRL ``us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding``,
    keeping only quarter-length durations (80–100 days; YTD and annual facts
    are excluded so steps are comparable). EVERY filing of a period is
    returned (later filings restate for splits); callers pick the latest one
    filed on/before their as_of. Each point: {"period_start", "period_end",
    "filed_date", "shares", "concept", "form"}. None when not disclosed.
    """
    cik = get_cik(symbol)
    if not cik:
        return None
    facts = _company_facts_json(cik)
    if not isinstance(facts, dict):
        return None
    ns, concept = _DILUTED_WEIGHTED
    node = ((facts.get("facts") or {}).get(ns) or {}).get(concept) or {}
    out = []
    for e in (node.get("units") or {}).get("shares") or []:
        start, end, val = e.get("start"), e.get("end"), e.get("val")
        if not start or not end or val is None:
            continue
        try:
            days = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
        except ValueError:
            continue
        if not 80 <= days <= 100:
            continue
        out.append({"period_start": start, "period_end": end,
                    "filed_date": e.get("filed"), "shares": float(val),
                    "concept": f"{ns}:{concept}", "form": e.get("form")})
    return sorted(out, key=lambda p: (p["period_end"], p["filed_date"] or "")) or None


_HIST_FLOW_CONCEPTS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
}
_HIST_INSTANT_CONCEPTS = {
    "equity": (("us-gaap", "StockholdersEquity"),
               ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
    "shares": (("dei", "EntityCommonStockSharesOutstanding"),
               ("us-gaap", "CommonStockSharesOutstanding")),
}


def _near(a: str, b: str, tol: int) -> bool:
    """True when ISO dates a and b are within *tol* days (False if unparseable)."""
    d = _days(a, b)
    return d is not None and abs(d) <= tol


def _days(a: str, b: str) -> int | None:
    try:
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).days
    except (TypeError, ValueError):
        return None


def _latest_filed_annual(entries) -> dict:
    """{end: (filed, val, form)} for fiscal-year durations (340–380 days),
    keeping the LATEST filing per period: later 10-Ks restate prior years'
    per-share figures after splits, so the latest values are comparable."""
    out: dict = {}
    for e in entries:
        start, end, filed, val = e.get("start"), e.get("end"), e.get("filed"), e.get("val")
        if not start or not end or not filed or val is None:
            continue
        if not 340 <= (_days(start, end) or 0) <= 380:
            continue
        if end not in out or filed > out[end][0]:
            out[end] = (filed, float(val), e.get("form"))
    return out


def annual_eps(symbol: str) -> list[dict] | None:
    """Fiscal-year diluted EPS from XBRL, for when the market-data provider
    has no EPS row. ``us-gaap:EarningsPerShareDiluted`` as reported; a year
    without it is computed as NetIncomeLoss / WeightedAverageNumberOf
    DilutedSharesOutstanding (same fiscal-year duration). Latest filing per
    year (split-restated). Points: {"period_end", "eps", "filed_date",
    "method"} ascending; None when neither source exists."""
    cik = get_cik(symbol)
    if not cik:
        return None
    facts = _company_facts_json(cik)
    if not isinstance(facts, dict):
        return None
    g = (facts.get("facts") or {}).get("us-gaap") or {}

    def units(concept, unit):
        return ((g.get(concept) or {}).get("units") or {}).get(unit) or []

    reported = _latest_filed_annual(units("EarningsPerShareDiluted", "USD/shares"))
    ni = _latest_filed_annual(units("NetIncomeLoss", "USD"))
    sh = _latest_filed_annual(units("WeightedAverageNumberOfDilutedSharesOutstanding", "shares"))
    out = []
    for end in sorted(set(reported) | (set(ni) & set(sh))):
        if end in reported:
            filed, val, _ = reported[end]
            out.append({"period_end": end, "eps": val, "filed_date": filed,
                        "method": "sec_xbrl:us-gaap:EarningsPerShareDiluted"})
        elif sh[end][1] > 0:
            out.append({"period_end": end, "eps": round(ni[end][1] / sh[end][1], 4),
                        "filed_date": max(ni[end][0], sh[end][0]),
                        "method": "sec_xbrl:NetIncomeLoss / diluted weighted shares"})
    return out or None


def _first_filed(entries) -> dict:
    """{(start, end): (filed, val)} keeping the EARLIEST filing per period —
    the value as first disclosed (point-in-time; later restatements ignored)."""
    out: dict = {}
    for e in entries:
        key = (e.get("start"), e.get("end"))
        filed, val = e.get("filed"), e.get("val")
        if not key[1] or not filed or val is None:
            continue
        if key not in out or filed < out[key][0]:
            out[key] = (filed, float(val))
    return out


def _quarterly_flow(us_gaap: dict, concepts: tuple) -> list[dict]:
    """3-month flow facts across concepts (earlier concept wins per period),
    with fiscal Q4 derived as FY − (Q1+Q2+Q3) when no 3-month Q4 is filed."""
    quarters: dict = {}
    annual: dict = {}
    for concept in concepts:
        node = us_gaap.get(concept) or {}
        for (start, end), (filed, val) in _first_filed(
                (node.get("units") or {}).get("USD") or []).items():
            d = _days(start, end) if start else None
            if d is None:
                continue
            if 80 <= d <= 100 and end not in quarters:
                quarters[end] = {"start": start, "end": end, "filed": filed,
                                 "val": val, "concept": concept, "derived": False}
            elif 330 <= d <= 380 and end not in annual:
                annual[end] = {"start": start, "end": end, "filed": filed,
                               "val": val, "concept": concept}
    for end, fy in annual.items():
        if any(_near(q, end, 5) for q in quarters):
            continue  # a 3-month Q4 was filed
        inside = sorted((q for q in quarters.values()
                         if q["start"] >= fy["start"] and not q.get("derived")
                         and (_days(q["end"], end) or 0) > 5),
                        key=lambda q: q["end"])[-3:]
        if len(inside) != 3 or not _near(fy["start"], inside[0]["start"], 10):
            continue
        quarters[end] = {"start": inside[-1]["end"], "end": end, "filed": fy["filed"],
                         "val": fy["val"] - sum(q["val"] for q in inside),
                         "concept": fy["concept"], "derived": True}
    return sorted(quarters.values(), key=lambda q: q["end"])


def _instants(facts: dict, pairs: tuple, unit: str) -> list[dict]:
    out: dict = {}
    for ns, concept in pairs:
        node = ((facts.get(ns) or {}).get(concept)) or {}
        for (start, end), (filed, val) in _first_filed(
                (node.get("units") or {}).get(unit) or []).items():
            if start is None and end not in out:
                out[end] = {"end": end, "filed": filed, "val": val,
                            "concept": f"{ns}:{concept}"}
    return sorted(out.values(), key=lambda p: p["end"])


def valuation_history_facts(symbol: str) -> dict | None:
    """Deep point-in-time inputs for historical valuation, from XBRL.

    ``{"revenue": [q], "net_income": [q], "equity": [i], "shares": [i],
    "source": "sec_xbrl"}`` where q = {"start", "end", "filed", "val",
    "concept", "derived"} (3-month; fiscal Q4 derived from FY − Q1..Q3) and
    i = {"end", "filed", "val", "concept"} (instants); ``shares_weighted`` =
    3-month diluted weighted-average shares in the same point shape. Each value is the
    FIRST disclosure of its period, so callers can gate on ``filed``.
    Shares are as reported (not split-adjusted). None when unavailable.
    """
    cik = get_cik(symbol)
    if not cik:
        return None
    facts = _company_facts_json(cik)
    if not isinstance(facts, dict):
        return None
    f = facts.get("facts") or {}
    us_gaap = f.get("us-gaap") or {}
    out = {k: _quarterly_flow(us_gaap, c) for k, c in _HIST_FLOW_CONCEPTS.items()}
    out["equity"] = _instants(f, _HIST_INSTANT_CONCEPTS["equity"], "USD")
    out["shares"] = _instants(f, _HIST_INSTANT_CONCEPTS["shares"], "shares")
    # Diluted weighted-average shares (income statement) as a second share
    # source: many filers (e.g. Up-C structures) disclose few outstanding
    # instants. Point = period end, first filing.
    ns, concept = _DILUTED_WEIGHTED
    node = (f.get(ns) or {}).get(concept) or {}
    out["shares_weighted"] = [
        {"end": end, "filed": filed, "val": val, "concept": f"{ns}:{concept}"}
        for (start, end), (filed, val) in sorted(
            _first_filed((node.get("units") or {}).get("shares") or []).items(),
            key=lambda kv: kv[0][1])
        if start and 80 <= (_days(start, end) or 0) <= 100]
    out["source"] = "sec_xbrl"
    return out if any(out[k] for k in ("revenue", "net_income", "equity", "shares")) else None


def share_count_history(symbol: str) -> list[dict] | None:
    """Outstanding/issued share counts from XBRL facts, oldest first.

    Each point: {"period_end", "filed_date", "shares", "concept"}. None when
    no share-count concept is disclosed (never invented — R3).
    """
    cik = get_cik(symbol)
    if not cik:
        return None
    facts = _company_facts_json(cik)
    if not isinstance(facts, dict):
        return None
    all_facts = facts.get("facts") or {}
    by_period: dict[str, dict] = {}
    for ns, concept in _SHARE_CONCEPTS:
        node = (all_facts.get(ns) or {}).get(concept)
        if not node:
            continue
        entries = (node.get("units") or {}).get("shares") or []
        for e in entries:
            end = e.get("end")
            val = e.get("val")
            if not end or val is None:
                continue
            if end not in by_period:  # first concept in order wins per period
                by_period[end] = {
                    "period_end": end,
                    "filed_date": e.get("filed"),
                    "shares": float(val),
                    "concept": f"{ns}:{concept}",
                }
    return sorted(by_period.values(), key=lambda p: p["period_end"]) or None


def get_entity_name(symbol: str) -> str | None:
    """Official EDGAR entity name for a ticker (None when unknown)."""
    cik = get_cik(symbol)
    if not cik:
        return None
    data = _get_json(f"{BASE}/submissions/CIK{cik}.json")
    if isinstance(data, dict):
        name = data.get("name")
        if isinstance(name, str) and name:
            return name
    return None


def full_text_search(
    phrases: list[str],
    cik: str | None = None,
    forms: str | None = None,
    count: int = 10,
    max_pages: int = 3,
) -> list[dict] | None:
    """EDGAR full-text search (2001+), quoted phrases ANDed server-side.

    Client-side CIK filter when ``cik`` is given (the ``ciks`` URL parameter
    is unreliable — probed 2026-12-18). Returns filing-index links only: the
    API exposes no document text, so entries carry no snippets (R3).
    None when the endpoint fails; [] when it works but nothing matches.
    """
    if not phrases:
        raise ValueError("full_text_search requires at least one phrase")
    matched: list[dict] = []
    for page in range(max_pages):
        params: dict = {"q": " ".join(f'"{p}"' for p in phrases), "from": page * 10}
        if forms:
            params["forms"] = forms
        data = _get_json(f"{FTS_BASE}?{urllib.parse.urlencode(params)}")
        if not isinstance(data, dict):
            return matched or None
        hits = ((data.get("hits") or {}).get("hits")) or []
        for h in hits:
            src = h.get("_source") or {}
            ciks = src.get("ciks") or []
            if cik and cik not in ciks:
                continue
            accession = src.get("adsh") or ""
            hit_cik = ciks[0] if ciks else None
            link = None
            if hit_cik and accession:
                link = (
                    f"https://www.sec.gov/Archives/edgar/data/{int(hit_cik)}/"
                    f"{accession.replace('-', '')}/"
                )
            matched.append(
                {
                    "form": src.get("form"),
                    "filing_date": src.get("file_date"),
                    "accession": accession,
                    "url": link,
                    "company": (src.get("display_names") or [None])[0],
                }
            )
            if len(matched) >= count:
                return matched
        if len(hits) < 10:
            break
    return matched or None