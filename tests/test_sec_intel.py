"""Offline tests for stocklens.sec_intel (v0.5 contract §3.3).

Every SEC helper is monkeypatched with fixtures — no test in this file
touches the network (pytest.ini addopts deselect ``network``-marked tests
anyway). The single live smoke test is marked ``@pytest.mark.network`` and
is excluded from the default offline run.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from stocklens import sec
from stocklens import sec_intel as SI

CIK = "0000000001"
CIK_INT = 1

# --------------------------------------------------------------------------- #
# fixture builders
# --------------------------------------------------------------------------- #
def _filing(form, filing_date, accession="0000000001-24-000001",
            primary_document="primary_doc.htm", title="", report_date=""):
    return {"form": form, "filing_date": filing_date, "report_date": report_date,
            "accession": accession, "primary_document": primary_document,
            "title": title}


def _submissions(filings, name="TESTCO, INC."):
    """Submissions-JSON-shaped fixture (parallel arrays in the recent block)."""
    recent = {
        "form": [f["form"] for f in filings],
        "filingDate": [f["filing_date"] for f in filings],
        "reportDate": [f.get("report_date", "") for f in filings],
        "accessionNumber": [f["accession"] for f in filings],
        "primaryDocument": [f["primary_document"] for f in filings],
        "primaryDocDescription": [f.get("title", "") for f in filings],
    }
    return {"name": name, "cik": CIK, "filings": {"recent": recent}}


def _doc_url(f):
    acc = f["accession"].replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{CIK_INT}/{acc}/{f['primary_document']}"


class SecFakes:
    """Routes sec helper calls to fixture data; records every call."""

    def __init__(self, submissions=None, texts=None, index=None,
                 share_history=None, recent_filings=None, cik=CIK,
                 diluted_history=None):
        self.submissions = submissions
        self.texts = texts or {}       # URL substring -> text
        self.index = index or {}       # URL substring -> index.json payload
        self.share_history = share_history
        self.diluted_history = diluted_history
        self.recent_filings = recent_filings
        self.cik = cik
        self.calls = []                # (helper, arg)

    def install(self, monkeypatch):
        monkeypatch.setattr(sec, "get_cik", self._get_cik)
        monkeypatch.setattr(sec, "get_json", self._get_json)
        monkeypatch.setattr(sec, "get_text", self._get_text)
        monkeypatch.setattr(sec, "share_count_history", self._share_count_history)
        monkeypatch.setattr(sec, "diluted_weighted_shares", self._diluted)
        monkeypatch.setattr(sec, "recent_filings", self._recent_filings)

    def _get_cik(self, symbol):
        self.calls.append(("get_cik", symbol))
        return self.cik

    def _get_json(self, url):
        self.calls.append(("get_json", url))
        if "/submissions/" in url:
            return self.submissions
        for key, payload in self.index.items():
            if key in url:
                return payload
        return None

    def _get_text(self, url, max_bytes=5_000_000):
        self.calls.append(("get_text", url))
        for key, text in self.texts.items():
            if key in url:
                return text
        return None

    def _diluted(self, symbol):
        self.calls.append(("diluted_weighted_shares", symbol))
        return self.diluted_history

    def _share_count_history(self, symbol):
        self.calls.append(("share_count_history", symbol))
        return self.share_history

    def _recent_filings(self, symbol, form=None, count=10):
        self.calls.append(("recent_filings", (symbol, form, count)))
        return self.recent_filings


def _is_live(request) -> bool:
    """Network-marked tests opt out of the offline stubs and guard."""
    return request.node.get_closest_marker("network") is not None


@pytest.fixture(autouse=True)
def _no_yahoo(monkeypatch, request):
    """Default: Yahoo returns nothing (offline). Tests re-patch as needed."""
    if _is_live(request):
        return
    monkeypatch.setattr(SI, "_load_yahoo_holders", lambda symbol: None)
    monkeypatch.setattr(SI, "_load_splits", lambda symbol, fetch=None: [])


@pytest.fixture(autouse=True)
def _no_network(monkeypatch, request):
    """Hard guard: any un-stubbed SEC HTTP call fails an offline test."""
    if _is_live(request):
        return

    def boom(*a, **k):
        raise AssertionError(f"network call in offline test: {a[:1]}")
    monkeypatch.setattr(sec, "_get_json", boom)


def _sec_call_count(fakes):
    return sum(1 for c in fakes.calls
               if c[0] in ("get_json", "get_text", "share_count_history",
                           "recent_filings"))


# --------------------------------------------------------------------------- #
# document fixtures
# --------------------------------------------------------------------------- #
_TOC = """
<div>Table of Contents</div>
<div>Item 1A. Risk Factors — 3</div>
<div>Item 1B. Unresolved Staff Comments — 45</div>
<div>Item 2. Properties — 46</div>
<div>Item 3. Legal Proceedings — 47</div>
"""

_RISK_PARAS_V1 = [
    "The Company competes in a rapidly changing industry. New competitors may enter the market.",
    "Regulatory change could affect the Company's products.",
]

TENK_OLD = (
    "<html><body>" + _TOC +
    "<div>Item 1A. Risk Factors</div>"
    + "".join(f"<p>{p}</p>" for p in _RISK_PARAS_V1) +
    "<div>Item 1B. Unresolved Staff Comments</div><div>None.</div>"
    "<div>Item 2. Properties</div><p>The Company leases offices.</p>"
    "</body></html>"
)

TENK_NEW = (
    "<html><body>" + _TOC +
    "<div>Item 1A. Risk Factors</div>"
    "<p>The Company competes in a rapidly changing industry. New competitors "
    "may enter the market. Supply chains may be disrupted by global events.</p>"
    "<p>Regulatory change could affect the Company's products.</p>"
    "<div>Item 1B. Unresolved Staff Comments</div><div>None.</div>"
    "<div>Item 2. Properties</div><p>The Company leases offices.</p>"
    "</body></html>"
)

TENK_NO_ITEM1A = (
    "<html><body><div>Item 1. Business</div>"
    "<p>The Company makes things.</p><div>Item 2. Properties</div></body></html>"
)

EIGHTK_GUIDANCE_TEXT = (
    "<html><body><p>The Company today announced its financial outlook for "
    "the next fiscal quarter. Management expects revenue growth and provides "
    "guidance of $1.2 to $1.3 billion.</p></body></html>"
)

EIGHTK_CLEAN_TEXT = "<html><body><p>The Company announced a leadership change.</p></body></html>"

FORM4_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ownershipDocument>
  <periodOfReport>2026-11-15</periodOfReport>
  <issuer><issuerTradingSymbol>TEST</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>INSIDER ONE</rptOwnerName></reportingOwnerId>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-11-15</value></transactionDate>
      <transactionCoding>
        <transactionFormType>4</transactionFormType>
        <transactionCode>P</transactionCode>
      </transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>12.5</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-11-14</value></transactionDate>
      <transactionCoding>
        <transactionFormType>4</transactionFormType>
        <transactionCode>S</transactionCode>
      </transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500</value></transactionShares>
        <transactionPricePerShare><value>13</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""

FORM4_MALFORMED = FORM4_XML[:300]  # truncated mid-structure → ParseError

FORM4_WRONG_ROOT = '<?xml version="1.0"?>\n<notOwnershipDocument><x/></notOwnershipDocument>'

FORM4_INDEX_JSON = {"directory": {"item": [
    {"name": "xslF345X05/wf-form4_9.xml", "type": "xml", "size": 2048},
    {"name": "cover.htm", "type": "htm", "size": 4096},
    {"name": "xslF345X05/schema.xsd", "type": "xsd", "size": 1024},
]}}

FORM4_INDEX_JSON_NO_XML = {"directory": {"item": [
    {"name": "cover.htm", "type": "htm", "size": 4096},
]}}


def _share_points(*pairs):
    """pairs: (period_end, filed_date, shares)"""
    return [{"period_end": pe, "filed_date": fd, "shares": sh,
             "concept": "dei:EntityCommonStockSharesOutstanding"}
            for pe, fd, sh in pairs]


# A standard newest-first filing set (dates chosen for boundary tests).
BASE_FILINGS = [
    _filing("DEF 14A", "2026-03-10", accession="0000000001-26-000016",
            primary_document="def14a.htm", title="DEF 14A"),
    _filing("424B2", "2026-03-05", accession="0000000001-26-000015",
            primary_document="d424b2.htm", title="424B2"),
    _filing("S-3", "2026-03-01", accession="0000000001-26-000014",
            primary_document="s3.htm", title="S-3"),
    _filing("10-Q", "2026-02-15", accession="0000000001-26-000013",
            primary_document="a10q.htm", title="10-Q"),
    _filing("4", "2026-02-10", accession="0000000001-26-000012",
            primary_document="form4.xml", title="Form 4"),
    _filing("8-K", "2026-02-01", accession="0000000001-26-000011",
            primary_document="a8k.htm", title="8-K"),
    _filing("10-K", "2026-01-15", accession="0000000001-26-000010",
            primary_document="a10k.htm", title="10-K", report_date="2025-12-31"),
]


# --------------------------------------------------------------------------- #
# filing_intelligence — shape, families, links
# --------------------------------------------------------------------------- #
def test_filing_groups_families_and_entry_shape(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS),
                     share_history=_share_points(("2025-12-31", "2026-01-15",
                                                  1000.0)))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")

    groups = out["filing_groups"]
    assert set(groups) == set(SI.FAMILIES)
    assert [e["form"] for e in groups["10-K"]] == ["10-K"]
    assert [e["form"] for e in groups["10-Q"]] == ["10-Q"]
    assert [e["form"] for e in groups["8-K"]] == ["8-K"]
    assert [e["form"] for e in groups["Form 4"]] == ["4"]
    assert [e["form"] for e in groups["S-1"]] == []
    assert [e["form"] for e in groups["S-3"]] == ["S-3"]
    assert [e["form"] for e in groups["424B"]] == ["424B2"]
    assert [e["form"] for e in groups["other"]] == ["DEF 14A"]

    entry = groups["10-K"][0]
    assert set(entry) == {"form", "filing_date", "report_date", "accession",
                          "primary_document_url", "title"}
    assert entry["title"] == "10-K"
    assert entry["report_date"] == "2025-12-31"
    assert entry["primary_document_url"] == _doc_url(BASE_FILINGS[-1])

    # merged views
    assert [e["form"] for e in out["periodic"]] == ["10-Q", "10-K"]
    assert [e["form"] for e in out["offerings"]] == ["424B2", "S-3"]
    assert [e["form"] for e in out["current"]] == ["8-K"]
    assert [e["form"] for e in out["insider"]] == ["4"]
    assert out["entity_name"] == "TESTCO, INC."
    assert out["cik"] == CIK
    assert out["symbol"] == "TEST"
    assert out["as_of"] == "2026-06-30"
    assert out["errors"] == []


def test_family_classification_edge_forms(monkeypatch):
    filings = [
        _filing("10-K/A", "2026-03-01", accession="0000000001-26-000101",
                primary_document="a.htm", title="10-K/A"),
        _filing("8-K/A", "2026-03-02", accession="0000000001-26-000102",
                primary_document="b.htm", title="8-K/A"),
        _filing("4/A", "2026-03-03", accession="0000000001-26-000103",
                primary_document="c.xml", title="4/A"),
        _filing("S-3ASR", "2026-03-04", accession="0000000001-26-000104",
                primary_document="d.htm", title="S-3ASR"),
        _filing("424B5", "2026-03-05", accession="0000000001-26-000105",
                primary_document="e.htm", title="424B5"),
        _filing("SC 13D", "2026-03-06", accession="0000000001-26-000106",
                primary_document="f.htm", title="SC 13D"),
    ]
    fakes = SecFakes(submissions=_submissions(filings))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    groups = out["filing_groups"]
    assert [e["form"] for e in groups["10-K"]] == ["10-K/A"]
    assert [e["form"] for e in groups["8-K"]] == ["8-K/A"]
    assert [e["form"] for e in groups["Form 4"]] == ["4/A"]
    assert [e["form"] for e in groups["S-3"]] == ["S-3ASR"]
    assert [e["form"] for e in groups["424B"]] == ["424B5"]
    assert [e["form"] for e in groups["other"]] == ["SC 13D"]


def test_group_count_cap(monkeypatch):
    filings = [_filing("8-K", f"2026-05-{d:02d}",
                       accession=f"0000000001-26-0000{d:02d}",
                       primary_document=f"8k{d}.htm", title="8-K")
               for d in range(1, 31)]  # 30 8-Ks, newest first reversed below
    filings = sorted(filings, key=lambda f: f["filing_date"], reverse=True)
    fakes = SecFakes(submissions=_submissions(filings))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", count=5, as_of="2026-06-30")
    assert len(out["current"]) == 5
    assert len(out["filing_groups"]["8-K"]) == 5
    # newest first retained
    assert out["current"][0]["filing_date"] == "2026-05-30"


# --------------------------------------------------------------------------- #
# as_of boundaries (R5): on-date included, +1 day excluded
# --------------------------------------------------------------------------- #
def test_as_of_boundary_inclusive_and_exclusive(monkeypatch):
    # 2026-02-10 Form 4 is exactly on as_of → included; 2026-02-15 10-Q and
    # everything after → excluded.
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-02-10")
    assert [e["form"] for e in out["insider"]] == ["4"]
    assert [e["form"] for e in out["current"]] == ["8-K"]
    assert [e["form"] for e in out["periodic"]] == ["10-K"]
    assert out["offerings"] == []
    assert out["other"] == []

    # one day earlier: the 02-10 Form 4 (as_of + 1 day) drops out; the 02-01
    # 8-K and the 01-15 10-K remain eligible.
    fakes2 = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes2.install(monkeypatch)
    out2 = SI.filing_intelligence("TEST", as_of="2026-02-09")
    assert out2["insider"] == []
    assert [e["form"] for e in out2["current"]] == ["8-K"]
    assert [e["form"] for e in out2["periodic"]] == ["10-K"]


def test_as_of_accepts_date_objects_and_rejects_garbage(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of=date(2026, 2, 10))
    assert out["as_of"] == "2026-02-10"
    out2 = SI.filing_intelligence("TEST", as_of=datetime(2026, 2, 10, 23, 59,
                                                         tzinfo=timezone.utc))
    assert out2["as_of"] == "2026-02-10"  # date component only
    with pytest.raises(ValueError):
        SI.filing_intelligence("TEST", as_of="not-a-date")
    with pytest.raises(ValueError):
        SI.filing_intelligence("TEST", as_of=12345)


def test_as_of_default_is_today_utc(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST")
    assert out["as_of"] == datetime.now(timezone.utc).date().isoformat()
    # all fixture filings are in the past → all eligible
    assert len(out["filing_groups"]["other"]) == 1


# --------------------------------------------------------------------------- #
# failure degradation
# --------------------------------------------------------------------------- #
def test_no_cik_degrades(monkeypatch):
    fakes = SecFakes(cik=None)
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("NOSUCH", as_of="2026-06-30")
    assert out["cik"] is None
    assert out["periodic"] == []
    assert all(v == [] for v in out["filing_groups"].values())
    assert any("CIK" in e for e in out["errors"])
    assert out["institutional_ownership"] is not None  # Yahoo still attempted


def test_submissions_fetch_failure_degrades(monkeypatch):
    fakes = SecFakes(submissions=None)
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    assert out["periodic"] == []
    assert any("submissions" in e.lower() for e in out["errors"])
    assert any("submissions" in n.lower() for n in out["notes"])


def test_share_count_history_failure_degrades(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=None)
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    assert out["share_count_history"] is None
    assert any("share-count" in n.lower() for n in out["notes"])
    block = out["offerings_dilution_events"]
    assert block["dilution_events"] == []
    assert block["share_count_history"] == []


def test_share_history_as_of_filter(monkeypatch):
    hist = _share_points(
        ("2025-12-31", "2026-01-15", 1000.0),   # filed before as_of → kept
        ("2026-03-31", None, 1050.0),           # no filed_date → kept + note
        ("2026-06-30", "2026-07-15", 1100.0),   # filed after as_of → dropped
    )
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    points = out["share_count_history"]
    assert [p["shares"] for p in points] == [1000.0, 1050.0]  # period order
    assert any("filed_date" in n for n in out["notes"])


# --------------------------------------------------------------------------- #
# offerings + dilution |Δ| > 2% boundary
# --------------------------------------------------------------------------- #
def test_dilution_exactly_2pct_excluded(monkeypatch):
    hist = _share_points(("2023-12-31", "2024-02-15", 1000.0),
                         ("2024-06-30", "2024-08-15", 1020.0))  # +2.000%
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["dilution_events"] == []


def test_dilution_2_1pct_included(monkeypatch):
    hist = _share_points(("2023-12-31", "2024-02-15", 1000.0),
                         ("2024-06-30", "2024-08-15", 1021.0))  # +2.1%
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    events = out["dilution_events"]
    assert len(events) == 1
    ev = events[0]
    assert ev == {"from_period": "2023-12-31", "to_period": "2024-06-30",
                  "shares_from": 1000.0, "shares_to": 1021.0,
                  "pct_change": 2.1}


def test_dilution_decrease_boundary(monkeypatch):
    hist = _share_points(("2023-12-31", "2024-02-15", 1000.0),
                         ("2024-06-30", "2024-08-15", 980.0),   # −2.0% excl.
                         ("2024-12-31", "2025-02-15", 979.0))   # pair −0.1%
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    # 1000→980 is exactly −2% (excluded); 980→979 is −0.1% (excluded)
    assert out["dilution_events"] == []

    hist2 = _share_points(("2023-12-31", "2024-02-15", 1000.0),
                          ("2024-06-30", "2024-08-15", 979.0))  # −2.1% incl.
    fakes2 = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist2)
    fakes2.install(monkeypatch)
    out2 = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    # decreases are buybacks, reported separately from dilution
    assert out2["dilution_events"] == []
    assert len(out2["buyback_events"]) == 1
    assert out2["buyback_events"][0]["pct_change"] == -2.1


def _dil_points(*rows):
    """(start, end, filed, shares) -> diluted weighted-share points."""
    return [{"period_start": s, "period_end": e, "filed_date": f, "shares": v,
             "concept": "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
             "form": "10-Q"} for s, e, f, v in rows]


def test_diluted_weighted_shares_primary_lunr_like(monkeypatch):
    # regression: LUNR showed 0 dilution events (SEC outstanding had 1 point)
    dil = _dil_points(("2024-04-01", "2024-06-30", "2024-08-10", 62.3e6),
                      ("2024-07-01", "2024-09-30", "2024-11-10", 67.1e6),
                      ("2025-01-01", "2025-03-31", "2025-05-10", 107.1e6),
                      ("2025-04-01", "2025-06-30", "2025-08-10", 117.4e6))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=dil,
                     share_history=_share_points(("2023-03-29", "2023-03-31", 84.2e6)))
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert "WeightedAverageNumberOfDilutedSharesOutstanding" in out["share_series_source"]
    assert [round(e["pct_change"], 1) for e in out["dilution_events"]] == [7.7, 59.6, 9.6]
    assert out["buyback_events"] == []
    assert ("share_count_history", "TEST") not in fakes.calls  # fallback unused


def test_latest_filing_per_period_and_as_of(monkeypatch):
    dil = _dil_points(("2025-01-01", "2025-03-31", "2025-05-01", 100.0),
                      ("2025-01-01", "2025-03-31", "2026-05-01", 400.0),  # restated (split)
                      ("2025-04-01", "2025-06-30", "2025-08-01", 101.0))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=dil)
    fakes.install(monkeypatch)
    pts = SI.offerings_and_dilution("TEST", as_of="2025-12-31")["share_count_history"]
    assert [p["shares"] for p in pts] == [100.0, 101.0]   # restatement filed after as_of
    pts2 = SI.offerings_and_dilution("TEST", as_of="2026-06-30")["share_count_history"]
    assert [p["shares"] for p in pts2] == [400.0, 101.0]  # latest filing wins


def test_fallback_to_outstanding_with_note(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=None,
                     share_history=_share_points(("2025-03-31", "2025-04-15", 1000.0),
                                                 ("2025-06-30", "2025-07-15", 1100.0)))
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["share_series_source"].endswith("(fallback)")
    assert any("fell back" in n for n in out["notes"])
    assert len(out["dilution_events"]) == 1


def test_spike_rejected_aapl_glitch(monkeypatch):
    # regression: AAPL XBRL point 861,745 (vs ~861M) produced -99.9% / +99,857%
    hist = _share_points(("2013-12-28", "2014-01-30", 891_989_000.0),
                         ("2014-01-10", "2014-01-30", 861_745.0),
                         ("2014-03-29", "2014-04-25", 861_381_000.0))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert [p["shares"] for p in out["share_count_history"]] == [891_989_000.0, 861_381_000.0]
    assert any("rejected" in n and "861,745" in n for n in out["notes"])
    assert out["dilution_events"] == []
    assert [round(e["pct_change"], 2) for e in out["buyback_events"]] == [-3.43]


def test_split_step_not_dilution(monkeypatch):
    monkeypatch.setattr(SI, "_load_splits", lambda symbol, fetch=None: [("2020-08-31", 4.0)])
    hist = _share_points(("2020-06-27", "2020-07-31", 4.3e9),
                         ("2020-09-26", "2020-10-30", 17.0e9),
                         ("2020-12-26", "2021-01-29", 16.8e9))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), share_history=hist)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["dilution_events"] == []
    pts = out["share_count_history"]
    assert len(pts) == 3                                     # nothing rejected
    assert pts[0]["shares"] == 17.2e9 and pts[0]["split_factor"] == 4.0
    # residual matcher (unadjustable data): a 4x step across the split is a split
    dil, buy, spl, _ = SI._dilution_events(
        _share_points(("2020-06-27", None, 4.3e9), ("2020-09-26", None, 17.0e9)),
        [("2020-08-31", 4.0)])
    assert dil == [] and buy == [] and spl[0]["split_ratio"] == 4.0


def test_split_adjusted_by_filing_date_aapl_like(monkeypatch):
    # regression: AAPL showed +583.9% (2013) / +287% (2019) "dilution" — a
    # pre-split as-reported value next to a later split-restated value
    monkeypatch.setattr(SI, "_load_splits",
                        lambda symbol, fetch=None: [("2014-06-09", 7.0), ("2020-08-31", 4.0)])
    dil = _dil_points(("2013-01-01", "2013-03-30", "2013-04-24", 939.0e6),   # pre-split
                      ("2013-03-31", "2013-06-29", "2014-07-23", 6.42e9),    # restated ×7
                      ("2019-06-30", "2019-09-28", "2019-10-31", 4.6e9),     # pre 4:1
                      ("2019-09-29", "2019-12-28", "2021-01-28", 17.8e9))    # restated ×4
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=dil)
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["dilution_events"] == []          # no split masquerading as dilution
    first = out["share_count_history"][0]
    assert first["shares_reported"] == 939.0e6 and first["split_factor"] == 28.0
    assert any("split-adjusted" in n for n in out["notes"])


def test_large_real_issuance_at_end_kept_unit_error_rejected():
    notes = []
    pts = _share_points(("2025-03-31", "2025-04-15", 100.0),
                        ("2025-06-30", "2025-07-15", 105.0),
                        ("2025-09-30", "2025-10-15", 170.0))   # +62% at the end
    assert len(SI._clean_share_points(pts, [], notes)) == 3
    bad = _share_points(("2025-03-31", "2025-04-15", 100.0e6),
                        ("2025-06-30", "2025-07-15", 105.0e6),
                        ("2025-09-30", "2025-10-15", 105.0e3))  # 1000x unit error
    assert [p["shares"] for p in SI._clean_share_points(bad, [], notes)] == [100.0e6, 105.0e6]


def test_offerings_families_and_as_of(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS),
                     share_history=_share_points(("2025-12-31", "2026-01-15", 1000.0)))
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert [e["form"] for e in out["offerings"]] == ["424B2", "S-3"]
    # as_of before the offerings → none eligible
    out2 = SI.offerings_and_dilution("TEST", as_of="2026-02-28")
    assert out2["offerings"] == []


# --------------------------------------------------------------------------- #
# risk-factor diff
# --------------------------------------------------------------------------- #
_RISK_RECENT_FILINGS = [
    {"form": "10-K", "filed": "2026-01-15", "report_date": "2025-12-31",
     "accession": "0000000001-26-000010",
     "url": "https://www.sec.gov/Archives/edgar/data/1/000000000126000010/a10k2025.htm"},
    {"form": "10-K", "filed": "2025-01-20", "report_date": "2024-12-31",
     "accession": "0000000001-25-000020",
     "url": "https://www.sec.gov/Archives/edgar/data/1/000000000125000020/a10k2024.htm"},
]


def _risk_fakes(texts, recent=None):
    return SecFakes(recent_filings=recent if recent is not None
                    else _RISK_RECENT_FILINGS, texts=texts)


def test_risk_diff_counts_and_samples(monkeypatch):
    fakes = _risk_fakes({"a10k2025.htm": TENK_NEW, "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["method"] == "paragraph-set diff of Item 1A text"
    assert out["latest"]["accession"] == "0000000001-26-000010"
    assert out["previous"]["accession"] == "0000000001-25-000020"
    assert out["added_sentences"] == 1
    assert out["removed_sentences"] == 0
    assert out["added_samples"] == [
        "Supply chains may be disrupted by global events."]
    assert out["removed_samples"] == []
    assert isinstance(out["added_paragraphs"], int)
    assert isinstance(out["removed_paragraphs"], int)
    assert out["added_paragraphs"] == 1  # modified paragraph counts as changed
    assert out["removed_paragraphs"] == 1


def test_risk_diff_determinism(monkeypatch):
    fakes = _risk_fakes({"a10k2025.htm": TENK_NEW, "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    a = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    b = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_risk_diff_toc_trap_longest_section_wins(monkeypatch):
    # Both docs carry the TOC; the NEW doc's real section has one extra
    # sentence. If the extractor picked the TOC stub, added_sentences would
    # not be exactly 1.
    fakes = _risk_fakes({"a10k2025.htm": TENK_NEW, "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["added_sentences"] == 1
    assert "Supply chains" in out["added_samples"][0]


def test_risk_diff_sample_cap(monkeypatch):
    extra = " ".join(f"Brand new risk factor number {i} that is long enough "
                     f"to be a distinct sentence." for i in range(8))
    tenk_many = (
        "<html><body>" + _TOC +
        "<div>Item 1A. Risk Factors</div>"
        + "".join(f"<p>{p}</p>" for p in _RISK_PARAS_V1)
        + f"<p>{extra}</p>"
        "<div>Item 1B. Unresolved Staff Comments</div></body></html>"
    )
    fakes = _risk_fakes({"a10k2025.htm": tenk_many, "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["added_sentences"] == 8
    assert len(out["added_samples"]) == 5  # up to 5 samples (task §3.3)


def test_risk_diff_missing_item1a(monkeypatch):
    fakes = _risk_fakes({"a10k2025.htm": TENK_NO_ITEM1A,
                         "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["added_paragraphs"] is None
    assert out["removed_paragraphs"] is None
    assert out["added_samples"] is None
    assert any("Item 1A" in n for n in out["notes"])
    # links still reported
    assert out["latest"]["url"] is not None


def test_risk_diff_fetch_failure(monkeypatch):
    fakes = _risk_fakes({})  # every primary-document fetch fails
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["added_paragraphs"] is None
    assert out["removed_paragraphs"] is None
    assert any("unavailable" in n for n in out["notes"])
    assert out["latest"]["accession"] == "0000000001-26-000010"


def test_risk_diff_fewer_than_two_10ks(monkeypatch):
    fakes = _risk_fakes({}, recent=[_RISK_RECENT_FILINGS[0]])
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2026-06-30")
    assert out["added_paragraphs"] is None
    assert any("fewer than two" in n for n in out["notes"])


def test_risk_diff_as_of_filter(monkeypatch):
    # as_of between the two 10-Ks → only one eligible → no diff
    fakes = _risk_fakes({"a10k2025.htm": TENK_NEW, "a10k2024.htm": TENK_OLD})
    fakes.install(monkeypatch)
    out = SI.risk_factor_diff("TEST", as_of="2025-06-30")
    assert out["added_paragraphs"] is None
    assert any("fewer than two" in n for n in out["notes"])


# --------------------------------------------------------------------------- #
# guidance candidates
# --------------------------------------------------------------------------- #
_GUIDANCE_FILINGS = [
    _filing("8-K", "2026-02-01", accession="0000000001-26-000021",
            primary_document="8k_guidance.htm", title="8-K"),
    _filing("8-K", "2026-01-15", accession="0000000001-26-000022",
            primary_document="8k_title_only.htm", title="Interim outlook statement"),
    _filing("8-K", "2026-01-02", accession="0000000001-26-000023",
            primary_document="8k_clean.htm", title="8-K"),
    _filing("8-K", "2025-12-20", accession="0000000001-26-000024",
            primary_document="8k_fourth.htm", title="8-K"),
]

_GUIDANCE_TEXTS = {
    "8k_guidance.htm": EIGHTK_GUIDANCE_TEXT,
    "8k_clean.htm": EIGHTK_CLEAN_TEXT,
    "8k_fourth.htm": "<html><body><p>We provide guidance again here, but this "
                     "is the fourth-most-recent 8-K.</p></body></html>",
    # 8k_title_only.htm intentionally absent → fetch fails → title-only scan
}


def test_guidance_scan_keywords_and_cap(monkeypatch):
    fakes = SecFakes(submissions=_submissions(_GUIDANCE_FILINGS),
                     texts=_GUIDANCE_TEXTS)
    fakes.install(monkeypatch)
    out = SI.guidance_candidates("TEST", as_of="2026-06-30")
    cands = out["candidates"]
    assert out["note"] == "links only — guidance figures are not extracted from the filings"
    assert len(cands) == 2  # 4th 8-K beyond the 3-doc scan cap
    first = cands[0]
    assert set(first) == {"form", "filing_date", "url", "matched_keyword",
                          "excerpt"}
    assert first["form"] == "8-K"
    assert first["filing_date"] == "2026-02-01"
    assert first["matched_keyword"] == "guidance"
    assert "guidance" in first["excerpt"].lower()
    second = cands[1]
    assert second["matched_keyword"] == "outlook"  # title-only match
    assert second["excerpt"] == "Interim outlook statement"
    assert any("capped at the 3 most recent" in n for n in out["notes"])
    assert any("title-only scan" in n for n in out["notes"])
    # only 3 primary documents fetched
    assert sum(1 for c in fakes.calls if c[0] == "get_text") == 3


def test_guidance_no_keywords(monkeypatch):
    filings = [_filing("8-K", "2026-02-01", accession="0000000001-26-000031",
                       primary_document="8k_plain.htm", title="8-K")]
    fakes = SecFakes(submissions=_submissions(filings),
                     texts={"8k_plain.htm": EIGHTK_CLEAN_TEXT})
    fakes.install(monkeypatch)
    out = SI.guidance_candidates("TEST", as_of="2026-06-30")
    assert out["candidates"] == []
    assert out["note"].startswith("links only")


def test_guidance_as_of_filter(monkeypatch):
    # 8k_fourth.htm carries no text fixture here, so its title-only scan
    # yields nothing and the candidate count isolates the as_of filter.
    texts = {"8k_guidance.htm": EIGHTK_GUIDANCE_TEXT,
             "8k_clean.htm": EIGHTK_CLEAN_TEXT}
    fakes = SecFakes(submissions=_submissions(_GUIDANCE_FILINGS), texts=texts)
    fakes.install(monkeypatch)
    out = SI.guidance_candidates("TEST", as_of="2026-01-20")
    # eligible: 01-15 (title "outlook" → candidate), 01-02 (clean text),
    # 2025-12-20 (fetch fails → title-only "8-K" → nothing). The 02-01 8-K
    # is excluded by as_of.
    assert len(out["candidates"]) == 1
    assert out["candidates"][0]["filing_date"] == "2026-01-15"
    assert out["candidates"][0]["matched_keyword"] == "outlook"


# --------------------------------------------------------------------------- #
# insider transactions (Form 4)
# --------------------------------------------------------------------------- #
def _insider_fakes(form4_files, **kw):
    filings = []
    texts = {}
    for i, (filed, doc, content) in enumerate(form4_files):
        acc = f"0000000001-26-0000{i:02d}"
        filings.append(_filing("4", filed, accession=acc,
                               primary_document=doc, title="Form 4"))
        if content is not None:
            texts[doc] = content
    fakes = SecFakes(submissions=_submissions(filings), texts=texts, **kw)
    return fakes, filings


def test_insider_valid_xml(monkeypatch):
    fakes, _ = _insider_fakes([("2026-02-10", "form4.xml", FORM4_XML)])
    fakes.install(monkeypatch)
    # as_of chosen so the 2026-02-10 Form 4 filing falls inside the 90-day
    # net window (window_start = 2025-12-15).
    out = SI.insider_transactions("TEST", as_of="2026-03-15")
    assert len(out["filings"]) == 1
    entry = out["filings"][0]
    assert entry["form"] == "4"
    assert entry["title"] == "Form 4"
    rows = entry["transactions"]
    assert rows is not None and len(rows) == 2
    assert set(rows[0]) == {"insider", "transaction", "shares", "price",
                            "acquired_disposed"}
    assert rows[0] == {"insider": "INSIDER ONE", "transaction": "P",
                       "shares": 1000, "price": 12.5, "acquired_disposed": "A"}
    assert rows[1] == {"insider": "INSIDER ONE", "transaction": "S",
                       "shares": 500, "price": 13.0, "acquired_disposed": "D"}
    assert out["net_insider_shares_90d"] == 500.0  # +1000 A − 500 D


def test_insider_malformed_xml(monkeypatch):
    fakes, _ = _insider_fakes([("2026-02-10", "form4.xml", FORM4_MALFORMED)])
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    entry = out["filings"][0]
    assert entry["transactions"] is None
    assert any("malformed XML" in n for n in out["notes"])
    assert out["net_insider_shares_90d"] is None


def test_insider_structural_mismatch(monkeypatch):
    fakes, _ = _insider_fakes([("2026-02-10", "form4.xml", FORM4_WRONG_ROOT)])
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    assert out["filings"][0]["transactions"] is None
    assert any("structural mismatch" in n for n in out["notes"])


def test_insider_index_json_fallback(monkeypatch):
    # primary document is an HTML cover page; the XML exhibit lives in index.json
    fakes, _ = _insider_fakes([("2026-02-10", "cover.htm", None)],
                              index={"/index.json": FORM4_INDEX_JSON})
    fakes.texts["cover.htm"] = "<html><body>Form 4 cover</body></html>"
    fakes.texts["wf-form4_9.xml"] = FORM4_XML
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-03-15")
    rows = out["filings"][0]["transactions"]
    assert rows is not None and len(rows) == 2
    assert any("not XML" in n for n in out["notes"])
    assert out["net_insider_shares_90d"] == 500.0


def test_insider_no_xml_exhibit(monkeypatch):
    fakes, _ = _insider_fakes([("2026-02-10", "cover.htm",
                                "<html><body>cover</body></html>")],
                              index={"/index.json": FORM4_INDEX_JSON_NO_XML})
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    assert out["filings"][0]["transactions"] is None
    assert any("no XML exhibit" in n for n in out["notes"])


def test_insider_as_of_boundary_and_90d_window(monkeypatch):
    files = [
        ("2026-06-30", "f0.xml", FORM4_XML),   # exactly on as_of → included
        ("2026-07-01", "f1.xml", FORM4_XML),   # +1 day → excluded entirely
        ("2026-04-01", "f2.xml", FORM4_XML),   # window start (as_of − 90d)
        ("2026-03-31", "f3.xml", FORM4_XML),   # one day before window → no net
    ]
    fakes, filings = _insider_fakes(files)
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    dates = [e["filing_date"] for e in out["filings"]]
    assert dates == ["2026-06-30", "2026-04-01", "2026-03-31"]  # 07-01 excluded
    # net over window: 06-30 (+500) + 04-01 (+500); 03-31 parsed but not netted
    assert out["net_insider_shares_90d"] == 1000.0


def test_insider_parse_budget(monkeypatch):
    # range stop is EXCLUSIVE: 24..17 inclusive = range(24, 16, -1) = 8 files
    files = [(f"2026-06-{d:02d}", f"f{d}.xml", FORM4_XML) for d in range(24, 16, -1)]
    # 8 Form 4 filings → only the 5 most recent are XML-parsed
    fakes, filings = _insider_fakes(files)
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    assert len(out["filings"]) == 8
    parsed = [e for e in out["filings"] if e["transactions"] is not None]
    assert len(parsed) == 5
    unparsed = [e for e in out["filings"] if e["transactions"] is None]
    assert len(unparsed) == 3
    assert any("request budget" in n for n in out["notes"])
    assert out["net_insider_shares_90d"] == 2500.0  # 5 × (+1000 − 500)


def test_insider_no_form4(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS[:3]))  # no form 4
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    assert out["filings"] == []
    assert any("no Form 4" in n for n in out["notes"])
    assert out["net_insider_shares_90d"] is None


def test_insider_rows_missing_fields_stay_none(monkeypatch):
    xml = """<?xml version="1.0"?>
<ownershipDocument>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>700</value></transactionShares>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>"""
    fakes, _ = _insider_fakes([("2026-06-15", "f0.xml", xml)])
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    row = out["filings"][0]["transactions"][0]
    assert row["insider"] is None       # no rptOwnerName → None, never guessed
    assert row["price"] is None         # absent price stays None
    assert row["acquired_disposed"] is None
    assert row["shares"] == 700
    # no A/D code → excluded from the net
    assert out["net_insider_shares_90d"] is None
    assert any("excluded from" in n for n in out["notes"])


# --------------------------------------------------------------------------- #
# institutional ownership (Yahoo — injectable loader)
# --------------------------------------------------------------------------- #
def test_institutional_rows_mapped(monkeypatch):
    payload = {
        "institutional_holders": [
            {"Holder": " VANGUARD GROUP ", "pctHeld": 0.0853, "Shares": 123456,
             "Value": 999.5, "Date Reported": "2025-12-31", "pctChange": 0.01},
            {"Holder": "BLACKROCK", "pctHeld": float("nan"), "Shares": None,
             "Value": None, "Date Reported": None, "pctChange": None},
        ],
        "major_holders": {"insidersPercentHeld": 0.01,
                          "institutionsPercentHeld": 0.65,
                          "institutionsFloatPercentHeld": 0.66},
    }
    out = SI.institutional_ownership("TEST", fetch=lambda sym: payload)
    assert out["source"] == "yahoo"
    assert out["holders"][0] == {"holder": "VANGUARD GROUP", "pct_held": 0.0853,
                                 "shares": 123456.0, "value": 999.5,
                                 "date_reported": "2025-12-31",
                                 "pct_change": 0.01}
    assert out["holders"][1]["pct_held"] is None   # NaN cleaned
    assert out["insiders_pct"] == 0.01
    assert out["institutions_pct"] == 0.65
    assert out["institutions_float_pct"] == 0.66
    assert out["errors"] == []


def test_institutional_empty_degrades(monkeypatch):
    out = SI.institutional_ownership("ETFTEST", fetch=lambda sym: None)
    assert out["holders"] is None
    assert out["insiders_pct"] is None
    assert any("no institutional-holder data" in n for n in out["notes"])


def test_institutional_no_rows(monkeypatch):
    out = SI.institutional_ownership("TEST",
                                     fetch=lambda sym: {"institutional_holders": [],
                                                        "major_holders": {}})
    assert out["holders"] is None
    assert any("no institutional-holder rows" in n for n in out["notes"])


def test_institutional_fetch_raises(monkeypatch):
    def boom(sym):
        raise RuntimeError("yahoo down")
    out = SI.institutional_ownership("TEST", fetch=boom)
    assert out["holders"] is None
    assert any("yahoo down" in e for e in out["errors"])
    assert any("unavailable" in n for n in out["notes"])


def test_institutional_used_by_filing_intelligence(monkeypatch):
    monkeypatch.setattr(
        SI, "_load_yahoo_holders",
        lambda sym: {"institutional_holders": [
            {"Holder": "VANGUARD", "pctHeld": 0.08, "Shares": 10, "Value": 1.0,
             "Date Reported": "2025-12-31", "pctChange": 0.0}],
            "major_holders": {"insidersPercentHeld": 0.02,
                              "institutionsPercentHeld": 0.6,
                              "institutionsFloatPercentHeld": 0.61}})
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    io = out["institutional_ownership"]
    assert io["holders"][0]["holder"] == "VANGUARD"
    assert io["source"] == "yahoo"


# --------------------------------------------------------------------------- #
# aggregate shape, budget, determinism
# --------------------------------------------------------------------------- #
def test_filing_intelligence_aggregate_keys(monkeypatch):
    filings = BASE_FILINGS + [
        _filing("10-K", "2025-01-20", accession="0000000001-25-000020",
                primary_document="a10k2024.htm", title="10-K"),
    ]
    texts = {"a10k.htm": TENK_NEW, "a10k2024.htm": TENK_OLD,
             "a8k.htm": EIGHTK_GUIDANCE_TEXT}
    fakes = SecFakes(submissions=_submissions(filings), texts=texts,
                     share_history=_share_points(("2025-12-31", "2026-01-15",
                                                  1000.0)))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST", as_of="2026-06-30")
    required = {"symbol", "cik", "as_of", "generated_at", "filing_groups",
                "periodic", "current", "insider", "offerings", "other",
                "share_count_history", "institutional_ownership",
                "offerings_dilution_events", "risk_factor_diff",
                "guidance_candidates", "sources", "errors", "notes"}
    assert required <= set(out)
    # aggregate sub-blocks populated from the same single submissions fetch
    rfd = out["risk_factor_diff"]
    assert rfd["added_sentences"] == 1
    assert out["guidance_candidates"]["candidates"][0]["matched_keyword"] \
        == "guidance"
    od = out["offerings_dilution_events"]
    assert [e["form"] for e in od["offerings"]] == ["424B2", "S-3"]
    assert od["share_count_history"] == out["share_count_history"]
    # sources labelled (R4)
    assert out["sources"]["filings"] == "sec_edgar:submissions"
    assert out["sources"]["institutional_ownership"].startswith("yahoo")


def test_sec_call_budget_le_8(monkeypatch):
    filings = BASE_FILINGS + [
        _filing("10-K", "2025-01-20", accession="0000000001-25-000020",
                primary_document="a10k2024.htm", title="10-K"),
        _filing("8-K", "2026-01-25", accession="0000000001-26-000041",
                primary_document="8k_b.htm", title="8-K"),
        _filing("8-K", "2026-01-10", accession="0000000001-26-000042",
                primary_document="8k_c.htm", title="8-K"),
    ]
    texts = {"a10k.htm": TENK_NEW, "a10k2024.htm": TENK_OLD,
             "a8k.htm": EIGHTK_GUIDANCE_TEXT, "8k_b.htm": EIGHTK_GUIDANCE_TEXT,
             "8k_c.htm": EIGHTK_CLEAN_TEXT}
    fakes = SecFakes(submissions=_submissions(filings), texts=texts,
                     share_history=_share_points(("2025-12-31", "2026-01-15",
                                                  1000.0)))
    fakes.install(monkeypatch)
    SI.filing_intelligence("TEST", as_of="2026-06-30")
    n = _sec_call_count(fakes)
    # 1 submissions + 1 XBRL facts + 2 10-K docs + 3 8-K docs = 7 ≤ 8
    assert n == 7
    assert n <= 8


def test_filing_intelligence_determinism(monkeypatch):
    filings = BASE_FILINGS + [
        _filing("10-K", "2025-01-20", accession="0000000001-25-000020",
                primary_document="a10k2024.htm", title="10-K"),
    ]
    texts = {"a10k.htm": TENK_NEW, "a10k2024.htm": TENK_OLD,
             "a8k.htm": EIGHTK_GUIDANCE_TEXT}
    fakes = SecFakes(submissions=_submissions(filings), texts=texts,
                     share_history=_share_points(("2025-12-31", "2026-01-15",
                                                  1000.0)))
    fakes.install(monkeypatch)
    a = SI.filing_intelligence("TEST", as_of="2026-06-30")
    b = SI.filing_intelligence("TEST", as_of="2026-06-30")
    for payload in (a, b):
        payload.pop("generated_at")
        payload.pop("generated_at_utc")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_generated_at_is_utc_label(monkeypatch):
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS))
    fakes.install(monkeypatch)
    out = SI.filing_intelligence("TEST")
    label = out["generated_at"]
    parsed = datetime.fromisoformat(label)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)
    assert out["generated_at_utc"] == label
    # JSON-serializable end to end
    json.dumps(out)


# --------------------------------------------------------------------------- #
# optional live smoke (excluded by default via pytest.ini addopts)
# --------------------------------------------------------------------------- #
@pytest.mark.network
def test_network_filing_intelligence_aapl_smoke():
    """One live smoke run — run at most once: pytest -m network (opt-in)."""
    out = SI.filing_intelligence("AAPL", count=5, as_of="2026-06-30")
    assert out["cik"]
    assert out["periodic"], "AAPL must have periodic filings"
    assert out["generated_at"]
    json.dumps(out)  # serializable end to end

# --------------------------------------------------------------------------- #
# dashboard round 3: raw Form 4 XML, one budget note
# --------------------------------------------------------------------------- #
def test_raw_form4_url_strips_xsl_view():
    u = "https://www.sec.gov/Archives/edgar/data/1844452/000162828026078229/xslF345X06/wk-form4_1.xml"
    assert SI._raw_form4_url(u) == (
        "https://www.sec.gov/Archives/edgar/data/1844452/000162828026078229/wk-form4_1.xml")
    assert SI._raw_form4_url("https://x/form4.xml") == "https://x/form4.xml"
    assert SI._raw_form4_url(None) is None


def test_insider_xsl_primary_doc_fetches_raw_xml(monkeypatch):
    # EDGAR's primaryDocument is the XSL-rendered HTML view; LUNR produced a
    # "not XML" note + index.json fallback (2 extra requests) per filing.
    fakes, _ = _insider_fakes([("2026-02-10", "xslF345X06/wk-form4.xml", None)])
    fakes.texts = {"xslF345X06/wk-form4.xml": "<html>rendered</html>",
                   "/wk-form4.xml": FORM4_XML}
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-03-15")
    assert out["filings"][0]["transactions"] is not None
    assert not any("not XML" in n for n in out["notes"])
    assert not any("index.json" in url for _, url in fakes.calls)


def test_insider_budget_is_one_note(monkeypatch):
    files = [(f"2026-06-{d:02d}", f"f{d}.xml", FORM4_XML) for d in range(24, 16, -1)]
    fakes, _ = _insider_fakes(files)
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-06-30")
    budget = [n for n in out["notes"] if "request budget" in n]
    assert len(budget) == 1
    assert budget[0].startswith("3 older Form 4 filing(s) (2026-06-17 to 2026-06-19)")


# -- v0.5 review R9: derivative rows and 4/A amendments ---------------------- #
FORM4_DERIV_XML = FORM4_XML.replace("<nonDerivativeTable>", """<derivativeTable>
    <derivativeTransaction>
      <securityTitle><value>Stock Option (right to buy)</value></securityTitle>
      <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500000</value></transactionShares>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </derivativeTransaction>
  </derivativeTable>
  <nonDerivativeTable>""")


def test_insider_net_excludes_derivative_rows(monkeypatch):
    fakes, _ = _insider_fakes([("2026-02-10", "form4.xml", FORM4_DERIV_XML)])
    fakes.install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-03-15")
    rows = out["filings"][0]["transactions"]
    assert len(rows) == 3                                  # option row still listed
    assert set(rows[0]) == {"insider", "transaction", "shares", "price", "acquired_disposed"}
    assert out["net_insider_shares_90d"] == 500.0          # +1000 − 500; not +500,500
    assert any("derivative row(s)" in n for n in out["notes"])


def test_insider_4a_amendment_is_not_counted_twice(monkeypatch):
    filings = [_filing("4/A", "2026-02-12", accession="0000000001-26-000002",
                       primary_document="form4a.xml", title="Form 4/A"),
               _filing("4", "2026-02-10", accession="0000000001-26-000001",
                       primary_document="form4.xml", title="Form 4")]
    SecFakes(submissions=_submissions(filings),
             texts={"form4.xml": FORM4_XML, "form4a.xml": FORM4_XML}).install(monkeypatch)
    out = SI.insider_transactions("TEST", as_of="2026-03-15")
    assert [f["form"] for f in out["filings"]] == ["4/A", "4"]
    assert out["net_insider_shares_90d"] == 500.0          # once, not 1000
    assert any("amended by a later 4/A" in n for n in out["notes"])


# -- v0.5 bug, fixed in v0.8: share points older than the split history ---- #
# Network gate 2 (test_4_aapl_buybacks_not_dilution) began failing: Yahoo's
# 10-year monthly bars carry only the 2020 4:1 split, not the 2014 7:1, while
# SEC's diluted-share series reaches back to 2008. 2013-Q1 (filed before the
# 7:1) was adjusted x4 only; 2013-Q2 (restated x7 in a filing after it) x4
# too, so a x6.84 step showed as +584% "dilution".
_AAPL_LIKE = (("2013-01-01", "2013-03-30", "2013-04-24", 946.035e6),    # pre-7:1, as filed
              ("2013-03-31", "2013-06-29", "2014-07-23", 6.469854e9),   # restated x7 (partial)
              ("2017-01-01", "2017-04-01", "2017-05-03", 5.26e9),       # pre-4:1
              ("2017-04-02", "2017-07-01", "2017-08-02", 5.21e9),       # buyback -1%
              ("2017-07-02", "2017-09-30", "2017-11-03", 5.08e9))       # buyback -2.5%


def test_points_before_split_coverage_dropped_partial_restatement_7_for_1(monkeypatch):
    # split source covers 2016-12-01 onward: the 2014 7:1 is NOT in it
    monkeypatch.setattr(SI, "_load_splits", lambda symbol, fetch=None:
                        SI.SplitHistory([("2020-08-31", 4.0)], since="2016-12-01"))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=_dil_points(*_AAPL_LIKE))
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["dilution_events"] == []                        # was +584% on 2013-Q1 -> Q2
    assert [e["from_period"] for e in out["buyback_events"]] == ["2017-07-01"]
    assert min(p["period_end"] for p in out["share_count_history"]) >= "2016-12-01"
    assert all(p["split_factor"] == 4.0 for p in out["share_count_history"])
    assert any("2 point(s) filed before 2016-12-01 dropped" in n for n in out["notes"])


def test_full_split_coverage_keeps_old_points_and_adjusts_them(monkeypatch):
    # the same series with a source that knows the 7:1: nothing dropped
    monkeypatch.setattr(SI, "_load_splits", lambda symbol, fetch=None:
                        SI.SplitHistory([("2014-06-09", 7.0), ("2020-08-31", 4.0)], since="1990-01-01"))
    fakes = SecFakes(submissions=_submissions(BASE_FILINGS), diluted_history=_dil_points(*_AAPL_LIKE))
    fakes.install(monkeypatch)
    out = SI.offerings_and_dilution("TEST", as_of="2026-06-30")
    assert out["dilution_events"] == []
    assert len(out["share_count_history"]) == 5
    assert out["share_count_history"][0]["split_factor"] == 28.0


def test_unknown_split_coverage_trims_nothing():
    notes = []
    pts = _share_points(("2013-03-30", "2013-04-24", 1.0), ("2017-04-01", "2017-05-03", 1.0))
    assert SI._trim_to_split_coverage(pts, [("2020-08-31", 4.0)], notes) == pts   # plain list
    assert SI._trim_to_split_coverage(pts, SI.SplitHistory([], since=None), notes) == pts
    assert notes == []


_REAL_LOAD_SPLITS = SI._load_splits      # captured before the autouse stub replaces it


def test_load_splits_since_from_bundle_and_list_compatible():
    s = _REAL_LOAD_SPLITS("X", lambda _s: {"splits": [("2020-08-31", 4.0)], "splits_since": "2016-12-01"})
    assert s == [("2020-08-31", 4.0)] and s.since == "2016-12-01"
    assert _REAL_LOAD_SPLITS("X", lambda _s: {"splits": None}).since is None
