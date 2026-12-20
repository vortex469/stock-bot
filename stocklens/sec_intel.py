"""SEC filing intelligence for stocklens — v0.5 contract §3.3.

Public API (contract §3.3):

- :func:`filing_intelligence`    — the §3.3 aggregate: filing groups (with
  primary-document links), share-count history, institutional ownership,
  offerings/dilution events, the latest-two-10-K Item 1A risk-factor diff,
  and guidance-candidate links.
- :func:`insider_transactions`   — Form 4 filings (links always) + best-effort
  XML transaction parse + ``net_insider_shares_90d``.
- :func:`institutional_ownership` — Yahoo institutional/major holders block.
- :func:`offerings_and_dilution` — offering filings + share-count steps:
  ``+Δ > 2%`` → ``dilution_events``, ``−Δ > 2%`` → ``buyback_events``.
  Share series: income-statement diluted weighted-average shares (XBRL,
  3-month periods) as the primary source, SEC shares-outstanding facts as
  fallback; spikes > 50% vs BOTH neighbours with no matching split are
  rejected; steps matching a stock split are reported as ``split_steps``.
- :func:`risk_factor_diff`       — paragraph- AND sentence-set diff of the
  Item 1A section between the latest two 10-Ks.
- :func:`guidance_candidates`    — keyword scan of recent 8-K text: links and
  excerpts ONLY (R3 — no guidance numbers are parsed).

Hard rules (contract §1.1):

- Deterministic; never fabricates. Every failure becomes ``None`` plus an
  entry in ``errors``/``notes`` — never a stack trace, never invented data.
- ``as_of`` (R5): every filing_date / filed_date filter is ``<= as_of``;
  default ``as_of`` = today's UTC date (date only, no time component).
- Labels only (R4): payloads name their sources.
- SEC EDGAR request budget (contract §1.1): submissions ×1, XBRL facts ×1,
  primary documents ≤ 5 (risk-factor diff 2 + guidance scan ≤ 3). The counts
  are documented per function; :func:`filing_intelligence` makes 7 SEC calls.

Implementation notes (interpretations where the contract leaves room):

- The filings list comes from ONE submissions JSON fetch (``sec.get_json`` on
  ``data.sec.gov/submissions/CIK….json``) so every form family is covered by a
  single request and entries can carry ``title`` (``primaryDocDescription``),
  which the frozen §3.3 entry shape requires; ``sec.recent_filings`` does not
  expose that field. URL construction mirrors ``sec.recent_filings``.
  ``sec.recent_filings`` IS used by :func:`risk_factor_diff` (standalone),
  which needs only accession/url.
- Form 4 transaction XML: the primary document is fetched first; when it is
  not XML, the filing-index JSON (``index.json``) is consulted for the XML
  exhibit (contract §3.3). Parsing is best-effort via
  :mod:`xml.etree.ElementTree`; structural mismatch or malformed XML yields
  ``transactions: None`` + note. Fields are never guessed — a missing value
  stays ``None``. Only the ``_MAX_FORM4_PARSE`` most recent Form 4 filings are
  XML-parsed (request budget); older filings keep links only (+ note).
- ``net_insider_shares_90d`` windows on Form 4 FILING dates (the date
  guaranteed for every filing); acquired (``A``) adds shares, disposed (``D``)
  subtracts. Rows without a parseable share count or A/D code are excluded
  and noted.
- Dilution events compare CONSECUTIVE share-count points in period order and
  require ``|Δ| > 2%`` strictly (exactly 2% is excluded).
- Risk-factor diff reports BOTH the frozen contract counts
  (``added_paragraphs``/``removed_paragraphs`` — paragraph-set diff of the
  Item 1A text, ``method`` string frozen) and sentence-level detail
  (``added_sentences``/``removed_sentences`` + up to 5 samples each), from the
  same Item 1A extraction. Item 1A is located between ``Item 1A`` and the
  first ``Item 1B``/``Item 2`` marker; when the phrase occurs more than once
  (table-of-contents trap) the longest well-delimited section (≥ 100 chars)
  wins.
- Guidance keywords (contract §3.3): "guidance", "outlook", "forecast",
  "expects", "projects" — case-insensitive substring; "forecast" also
  matches "forecasts"/"forecasted". Both the 8-K title and the primary
  document text are scanned; at most 3 primary documents are fetched.
- ``institutional_ownership`` passes Yahoo values through as reported (units
  are NOT normalized — never guess); NaN/non-numeric become ``None``.
"""
from __future__ import annotations

import html as _html
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

from . import provider as _provider
from . import sec


def _sec_json(url):
    """sec.get_json once per URL per package (contract §1.1 budget)."""
    from .provider import sec_cached
    return sec_cached("json", url, lambda: sec.get_json(url))


def _sec_text(url):
    """sec.get_text once per URL per package (contract §1.1 budget)."""
    from .provider import sec_cached
    return sec_cached("text", url, lambda: sec.get_text(url))

# --------------------------------------------------------------------------- #
# constants
# --------------------------------------------------------------------------- #

#: Guidance keywords (contract §3.3), checked in this order.
GUIDANCE_KEYWORDS = ("guidance", "outlook", "forecast", "expects", "projects")

#: Form families for ``filing_groups`` (task §3.3 aggregate view).
FAMILIES = ("10-K", "10-Q", "8-K", "Form 4", "S-1", "S-3", "424B", "other")

_MAX_GUIDANCE_DOCS = 3      # primary documents fetched for the guidance scan
_MAX_RISK_DOCS = 2          # 10-K primary documents for the risk-factor diff
_MAX_FORM4_PARSE = 5        # Form 4 filings XML-parsed (request budget)
_EXCERPT_CAP = 400          # guidance excerpt cap (chars, ellipsis when cut)
_SAMPLE_CAP = 5             # risk-diff samples per direction (task §3.3)
_ITEM1A_MIN_LEN = 100       # floor for a credible Item 1A section (chars)
_DILUTION_THRESHOLD = 0.02  # |Δ| must be STRICTLY greater than 2%
_NET_WINDOW_DAYS = 90       # net_insider_shares_90d window

_ITEM1A_START_RE = re.compile(r"\bitem\s*1a\b", re.IGNORECASE)
_ITEM1A_END_RE = re.compile(r"\bitem\s*1b\b|\bitem\s*2\b", re.IGNORECASE)
_BLOCK_BREAK_RE = re.compile(
    r"(?i)<\s*(br|/p|/div|/tr|/li|/h[1-6]|/h[1-6]|/td|/th|/table)\s*/?>"
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v\xa0]+")


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _utc_now_label() -> str:
    """UTC timestamp label (R1/R4 — a label, never an input to computation)."""
    return datetime.now(timezone.utc).isoformat()


def _normalize_as_of(as_of) -> date:
    """Resolve ``as_of`` to a plain ``date`` (date only, no time component).

    ``None`` → today's UTC date. Accepts ``date``/``datetime`` objects and
    ISO-8601 strings; anything else raises ``ValueError`` (the API maps that
    to 422). Never silently defaults a bad value — a silent fallback would
    break the R5 no-lookahead guarantee.
    """
    if as_of is None:
        return datetime.now(timezone.utc).date()
    if isinstance(as_of, datetime):  # before date: datetime is a subclass
        return as_of.date()
    if isinstance(as_of, date):
        return as_of
    if isinstance(as_of, str):
        s = as_of.strip()
        try:
            return date.fromisoformat(s)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(s).date()
        except ValueError:
            pass
    raise ValueError(f"as_of must be a date or ISO-8601 date string, got {as_of!r}")


def _clean(value):
    """Strip strings to ``None``-when-empty; NaN → ``None``; else ``str``."""
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        return s or None
    if isinstance(value, float) and value != value:  # NaN
        return None
    try:
        return str(value)
    except Exception:  # noqa: BLE001 — never block on a repr
        return None


def _num(value):
    """Numeric pass-through: int/float/numeric strings → float, else ``None``.

    NaN/inf → ``None``. Booleans are NOT numbers here (never guess).
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _eligible(filing_date, as_of_d: date) -> bool:
    """R5 gate: a filing is eligible iff it has a date and ``<= as_of``.

    ISO ``YYYY-MM-DD`` strings compare correctly lexicographically. A missing
    date can never be proven eligible, so it is excluded.
    """
    return bool(filing_date) and filing_date <= as_of_d.isoformat()


def _family(form) -> str:
    """Map an EDGAR form string to its family (order matters)."""
    f = (form or "").strip().upper()
    if f.startswith("10-K"):
        return "10-K"
    if f.startswith("10-Q"):
        return "10-Q"
    if f.startswith("8-K"):
        return "8-K"
    if f in ("4", "4/A"):  # exact — "424B…" must NOT land here
        return "Form 4"
    if f.startswith("S-1"):
        return "S-1"
    if f.startswith("S-3"):  # covers S-3ASR and amendments
        return "S-3"
    if f.startswith("424B"):  # 424B1…424B5
        return "424B"
    return "other"


def _merge_desc(*lists):
    """Concatenate newest-first lists, re-sorting by filing_date descending.

    ``list.sort`` is stable, so filings sharing a date keep their relative
    (submissions) order — deterministic.
    """
    merged = [e for lst in lists for e in lst]
    merged.sort(key=lambda e: e.get("filing_date") or "", reverse=True)
    return merged


def _clip(text: str, cap: int = _EXCERPT_CAP) -> str:
    """Collapse whitespace and truncate with an ellipsis marker."""
    s = re.sub(r"\s+", " ", text).strip()
    if len(s) > cap:
        return s[: cap - 1].rstrip() + "…"
    return s


# --------------------------------------------------------------------------- #
# submissions fetch + entry parsing (ONE SEC call per function invocation)
# --------------------------------------------------------------------------- #
def _load_submissions(symbol: str, cik: str, errors: list, notes: list):
    """Fetch the submissions JSON once. Returns dict or ``None`` (+errors)."""
    url = f"{sec.BASE}/submissions/CIK{cik}.json"
    sub = _sec_json(url)  # SEC call — submissions ×1
    if sub is None:
        errors.append("SEC submissions fetch failed")
        notes.append("filing list unavailable — EDGAR submissions request failed")
        return None
    if not isinstance(sub, dict):
        errors.append("SEC submissions response was not an object")
        notes.append("filing list unavailable — unexpected submissions payload")
        return None
    return sub


def _entries_from_submissions(sub: dict, cik: str, notes: list) -> list[dict]:
    """Parse the recent-filings block into frozen §3.3 entry dicts.

    Entry shape (contract §3.3): ``{"form", "filing_date", "report_date",
    "accession", "primary_document_url", "title"}`` — newest first (the
    submissions block order). ``title`` is ``primaryDocDescription``; a
    missing value stays ``None`` (never fabricated). URL construction mirrors
    ``sec.recent_filings``.
    """
    recent = ((sub.get("filings") or {}).get("recent")) or {}
    forms = recent.get("form")
    if not isinstance(forms, list) or not forms:
        notes.append("submissions response contained no recent-filings block")
        return []

    def col(name):
        v = recent.get(name)
        return v if isinstance(v, list) else []

    acc_c = col("accessionNumber")
    doc_c = col("primaryDocument")
    filed_c = col("filingDate")
    rep_c = col("reportDate")
    desc_c = col("primaryDocDescription")

    try:
        cik_int = int(cik)
    except (TypeError, ValueError):
        cik_int = None

    def at(c, i):
        v = c[i] if i < len(c) else ""
        return str(v).strip() if v is not None else ""

    out = []
    for i in range(len(forms)):
        form = at(forms, i)
        if not form:
            continue
        acc = at(acc_c, i)
        doc = at(doc_c, i)
        url = None
        if acc and doc and cik_int is not None:
            url = (
                f"https://www.sec.gov/Archives/edgar/data/"
                f"{cik_int}/{acc.replace('-', '')}/{doc}"
            )
        out.append(
            {
                "form": form,
                "filing_date": at(filed_c, i) or None,
                "report_date": at(rep_c, i) or None,
                "accession": acc or None,
                "primary_document_url": url,
                "title": at(desc_c, i) or None,
            }
        )
    return out


def _filing_entries(symbol: str, cik: str, errors: list, notes: list):
    """Submissions fetch + parse in one step. Returns entry list or ``None``."""
    sub = _load_submissions(symbol, cik, errors, notes)
    if sub is None:
        return None
    return _entries_from_submissions(sub, cik, notes)


# --------------------------------------------------------------------------- #
# share-count history filtering + dilution math
# --------------------------------------------------------------------------- #
def _filter_share_history(hist: list, as_of_d: date, notes: list) -> list[dict]:
    """Keep share-count points filed on or before ``as_of`` (R5).

    Points without a ``filed_date`` are kept (period-end based facts whose
    disclosure date is unknown) but noted — they cannot be proven eligible.
    """
    as_of_iso = as_of_d.isoformat()
    kept, no_date = [], 0
    for p in hist:
        if not isinstance(p, dict):
            continue
        fd = p.get("filed_date")
        if fd and str(fd) > as_of_iso:
            continue
        if not fd:
            no_date += 1
        kept.append(p)
    if no_date:
        notes.append(
            f"{no_date} share-count point(s) kept without a filed_date "
            "(cannot verify as_of)"
        )
    return kept


_SPIKE_THRESHOLD = 0.50      # |Δ| vs BOTH neighbours → rejected as bad data
_ENDPOINT_UNIT_FACTOR = 10.0  # endpoints (one neighbour): reject only ≥10x jumps
_SPLIT_MATCH_TOL = 0.15       # step ratio within 15% of a split ratio = split


def _valid_points(points: list) -> list:
    out = []
    for p in points or []:
        v = p.get("shares") if isinstance(p, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out.append(p)
    return sorted(out, key=lambda p: str(p.get("period_end") or ""))


def _split_ratio(splits, after: str, upto: str) -> float:
    """Product of split ratios with after < split_date <= upto (ISO dates)."""
    r = 1.0
    for d, ratio in splits or ():
        if after < str(d)[:10] <= upto and ratio and ratio > 0:
            r *= ratio
    return r


def _matches_split(step: float, split: float) -> bool:
    return split != 1.0 and abs(step / split - 1.0) <= _SPLIT_MATCH_TOL


def _clean_share_points(points: list, splits, notes: list) -> list:
    """Reject bad share-count points (data errors), keep real moves.

    Interior point: rejected when it differs > 50% from BOTH neighbours and
    neither step matches a stock split (a one-quarter spike is a data error;
    a genuine issuance persists into the next point). Endpoint (one
    neighbour): rejected only on a ≥10x jump with no matching split (unit
    errors), since a real > 50% issuance can be the latest point.
    """
    pts = _valid_points(points)
    if len(pts) < 2:
        return pts
    end = lambda p: str(p.get("period_end") or "")[:10]  # noqa: E731
    # pass 1: interior spikes (judged against the raw neighbours)
    keep = [True] * len(pts)
    for i in range(1, len(pts) - 1):
        prev, p, nxt = pts[i - 1], pts[i], pts[i + 1]
        r_in, r_out = p["shares"] / prev["shares"], nxt["shares"] / p["shares"]
        if (abs(r_in - 1) > _SPIKE_THRESHOLD and abs(1 / r_out - 1) > _SPIKE_THRESHOLD
                and not _matches_split(r_in, _split_ratio(splits, end(prev), end(p)))
                and not _matches_split(r_out, _split_ratio(splits, end(p), end(nxt)))):
            keep[i] = False
    # pass 2: endpoints vs their nearest SURVIVING neighbour (unit errors only)
    alive = [i for i, k in enumerate(keep) if k]
    if len(alive) >= 2:
        for i, j in ((alive[0], alive[1]), (alive[-1], alive[-2])):
            a, b = (pts[i], pts[j]) if i < j else (pts[j], pts[i])
            r = b["shares"] / a["shares"]
            if (max(r, 1 / r) >= _ENDPOINT_UNIT_FACTOR
                    and not _matches_split(r, _split_ratio(splits, end(a), end(b)))):
                keep[i] = False
    rejected = [p for p, k in zip(pts, keep) if not k]
    for p in rejected:
        notes.append(f"share-count point {end(p)} ({p['shares']:,.0f}) rejected: "
                     "jump > 50% vs neighbours with no matching split (data error)")
    return [p for p, k in zip(pts, keep) if k]


def _dilution_events(share_points: list, splits=()):
    """Consecutive share-count steps with ``|Δ| > 2%`` (strictly), split-aware.

    Exactly 2% is EXCLUDED. Increases → ``dilution``; decreases →
    ``buybacks``; a step whose ratio matches a stock split in that interval
    → ``split_steps`` (neither). Returns ``(dilution, buybacks, split_steps,
    notes)``; ``pct_change`` is signed percent rounded to 6 decimals.
    """
    notes: list[str] = []
    dilution, buybacks, split_steps = [], [], []
    chrono = _valid_points(share_points)
    for a, b in zip(chrono, chrono[1:]):
        shares_from, shares_to = a["shares"], b["shares"]
        step = shares_to / shares_from
        split = _split_ratio(splits, str(a.get("period_end") or "")[:10],
                             str(b.get("period_end") or "")[:10])
        ev = {"from_period": a.get("period_end"), "to_period": b.get("period_end"),
              "shares_from": shares_from, "shares_to": shares_to,
              "pct_change": round((shares_to - shares_from) / shares_from * 100.0, 6)}
        if _matches_split(step, split):
            split_steps.append({**ev, "split_ratio": split})
            continue
        if abs(shares_to - shares_from) / shares_from <= _DILUTION_THRESHOLD:  # strictly > 2%
            continue
        (dilution if step > 1.0 else buybacks).append(ev)
    if not share_points:
        notes.append("no share-count history — no dilution events computable")
    return dilution, buybacks, split_steps, notes


def _latest_per_period(points: list) -> list:
    """One point per period_end: the latest filing (restated for splits)."""
    best: dict = {}
    for p in points:
        k = str(p.get("period_end") or "")
        if k not in best or str(p.get("filed_date") or "") >= str(best[k].get("filed_date") or ""):
            best[k] = p
    return [best[k] for k in sorted(best)]


class SplitHistory(list):
    """[(iso_date, ratio)] with ``since``: the first date the split source
    covers (None = unknown; injected bundles may give "splits_since")."""

    def __init__(self, items=(), since=None):
        super().__init__(items)
        self.since = since


def _trim_to_split_coverage(points: list, splits, notes: list) -> list:
    """Drop share points the split history cannot adjust (v0.5 bug, fixed in
    v0.8). A point is put on the as_of basis by every split after its filing
    date (v0.5 §offerings amendment); splits before ``splits.since`` are not
    in the source (Yahoo: the 10-year monthly bars), so a point filed before
    that date may miss one — AAPL 2013 was adjusted for the 2020 4:1 split
    but not the 2014 7:1 and showed +584% "dilution". Those points are
    dropped with a note instead of being shown on a mixed basis."""
    since = getattr(splits, "since", None)
    if not since:
        return points
    basis = lambda p: str(p.get("filed_date") or p.get("period_end") or "")[:10]  # noqa: E731
    kept = [p for p in points if basis(p) >= since]
    dropped = len(points) - len(kept)
    if dropped:
        notes.append(f"share series: {dropped} point(s) filed before {since} dropped — the "
                     f"split history covers {since} onward, so earlier points cannot be "
                     "split-adjusted reliably")
    return kept


def _load_splits(symbol: str, fetch=None) -> list:
    """SplitHistory of (iso_date, ratio) — injected bundle 'splits' (+ optional
    'splits_since') or Yahoo (``since`` = the first monthly bar)."""
    since = None
    if fetch is not None:
        try:
            bundle = fetch(symbol) or {}
            raw = bundle.get("splits")
            since = bundle.get("splits_since")
        except Exception:  # noqa: BLE001
            raw = None
    else:
        try:
            # The monthly bars carry a "Stock Splits" column; asking with the
            # same arguments as data.fetch_history's monthly call reuses the
            # package's one history fetch (contract §1.1 budget). It covers
            # 10 years only: ``since`` records that, and share points filed
            # earlier are dropped (_trim_to_split_coverage).
            from .config import TIMEFRAMES
            interval, period = TIMEFRAMES["1mo"]
            df = _provider.ticker(symbol.upper()).history(
                interval=interval, period=period, auto_adjust=False)
            col = next((c for c in getattr(df, "columns", []) if str(c).lower() == "stock splits"), None)
            raw = df[col][df[col] > 0] if col is not None else None
            if col is not None and len(df.index):
                first = df.index.min()
                since = str(getattr(first, "date", lambda: first)())[:10]
        except Exception:  # noqa: BLE001
            raw = None
    out = []
    items = raw.items() if hasattr(raw, "items") else (raw or [])
    for d, r in items:
        try:
            out.append((str(getattr(d, "date", lambda: d)())[:10], float(r)))
        except (TypeError, ValueError):
            continue
    return SplitHistory(out, since)


def _split_adjust(points: list, splits, as_of_d: date, notes: list) -> list:
    """Put every point on the as_of split-adjusted basis.

    A value is as reported at its filing date (later filings restate for
    splits). Multiply by every split dated after that filing (or after the
    period end when the filing date is unknown) and on/before ``as_of``.
    Keeps ``shares_reported`` and ``split_factor`` for transparency.
    """
    as_iso = as_of_d.isoformat()
    applicable = [(d, r) for d, r in (splits or ()) if str(d)[:10] <= as_iso]
    out, adjusted = [], 0
    for p in points:
        basis = str(p.get("filed_date") or p.get("period_end") or "")[:10]
        factor = 1.0
        for d, r in applicable:
            if str(d)[:10] > basis and r and r > 0:
                factor *= r
        q = dict(p)
        if factor != 1.0:
            q["shares_reported"] = p["shares"]
            q["shares"] = p["shares"] * factor
            q["split_factor"] = factor
            adjusted += 1
        out.append(q)
    if adjusted:
        notes.append(f"share series: {adjusted} point(s) split-adjusted to the "
                     f"{as_iso} basis (splits: "
                     + ", ".join(f"{d} {r:g}:1" for d, r in applicable) + ")")
    return out


def _share_series(sym: str, as_of_d: date, notes: list, splits) -> tuple:
    """(cleaned points | None, source label). Primary: income-statement
    diluted weighted shares; fallback: SEC shares-outstanding facts."""
    dil = sec.diluted_weighted_shares(sym)
    if dil:
        pts = _trim_to_split_coverage(
            _latest_per_period(_filter_share_history(dil, as_of_d, notes)), splits, notes)
        if len(pts) >= 2:
            pts = _split_adjust(pts, splits, as_of_d, notes)
            return (_clean_share_points(pts, splits, notes),
                    "sec_xbrl:us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding "
                    "(income statement, 3-month periods)")
    hist = sec.share_count_history(sym)
    if hist is None:
        return None, None
    notes.append("share series: diluted weighted shares unavailable (< 2 "
                 "quarterly points) — fell back to SEC shares-outstanding facts")
    pts = _trim_to_split_coverage(_filter_share_history(hist, as_of_d, notes), splits, notes)
    pts = _split_adjust(pts, splits, as_of_d, notes)
    return _clean_share_points(pts, splits, notes), "sec_xbrl:shares_outstanding (fallback)"


# --------------------------------------------------------------------------- #
# HTML/text extraction (10-K Item 1A, 8-K excerpts)
# --------------------------------------------------------------------------- #
def _html_to_text(raw: str) -> str:
    """Best-effort HTML → plain text (block breaks, tag strip, unescape)."""
    t = _BLOCK_BREAK_RE.sub("\n", raw)
    t = _TAG_RE.sub(" ", t)
    t = _html.unescape(t)
    lines = []
    for line in t.split("\n"):
        lines.append(_WS_RE.sub(" ", line).strip())
    out: list[str] = []
    blank = False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _extract_item_1a(raw_text: str):
    """Extract the Item 1A (Risk Factors) section text, or ``None``.

    The section runs from an ``Item 1A`` marker to the first ``Item 1B``/
    ``Item 2`` marker (contract §3.3). Real 10-Ks mention ``Item 1A`` in the
    table of contents too, so every candidate match is considered and the
    LONGEST well-delimited section (≥ ``_ITEM1A_MIN_LEN`` chars) wins — that
    is the real section, not a TOC stub. ``None`` when no credible section
    exists (missing section → the caller reports ``None`` + note).
    """
    text = _html_to_text(raw_text)
    best = None
    for m in _ITEM1A_START_RE.finditer(text):
        rest = text[m.end() :]
        end = _ITEM1A_END_RE.search(rest)
        if end is None:
            continue  # undelimitable — not a usable section
        section = rest[: end.start()].strip()
        if len(section) < _ITEM1A_MIN_LEN:
            continue  # TOC stub / cross-reference
        if best is None or len(section) > len(best):
            best = section
    return best


def _split_paragraphs(text: str) -> list[str]:
    """Split normalized text into whitespace-collapsed paragraphs."""
    paras = []
    for chunk in re.split(r"\n\s*\n", text):
        p = re.sub(r"\s+", " ", chunk).strip()
        if p:
            paras.append(p)
    return paras


def _split_sentences(text: str) -> list[str]:
    """Split normalized text into sentences (deterministic heuristic)."""
    flat = re.sub(r"\s+", " ", text).strip()
    if not flat:
        return []
    parts = re.split(r"(?<=[.!?])\s+", flat)
    return [p.strip() for p in parts if p.strip()]


def _set_diff(latest_units: list, previous_units: list):
    """Order-preserving set diff. Returns ``(added, removed)``.

    ``added`` = units in ``latest`` not present in ``previous`` (deduplicated,
    document order); ``removed`` likewise for ``previous``.
    """
    prev_set = set(previous_units)
    added = [u for u in dict.fromkeys(latest_units) if u not in prev_set]
    latest_set = set(latest_units)
    removed = [u for u in dict.fromkeys(previous_units) if u not in latest_set]
    return added, removed


# --------------------------------------------------------------------------- #
# risk-factor diff
# --------------------------------------------------------------------------- #
def _risk_diff_block() -> dict:
    """Fresh risk-factor-diff block (contract keys + sentence-level detail)."""
    return {
        "latest": None,
        "previous": None,
        "added_paragraphs": None,
        "removed_paragraphs": None,
        "added_sentences": None,
        "removed_sentences": None,
        "added_samples": None,
        "removed_samples": None,
        "method": "paragraph-set diff of Item 1A text",
        "method_sentences": (
            "sentence-set diff of Item 1A text; added_samples/removed_samples "
            "hold up to 5 samples each"
        ),
        "errors": [],
        "notes": [],
    }


def _risk_diff_from_entries(ten_ks: list) -> dict:
    """Diff the Item 1A section of the two newest eligible 10-K entries.

    ``ten_ks`` must already be as_of-filtered and newest-first. SEC calls: 2
    primary documents (``sec.get_text``, 5 MB cap each) — contract §1.1.
    Any fetch failure or missing section → counts stay ``None`` + note (R3:
    never blocks, never fabricates).
    """
    block = _risk_diff_block()
    errors, notes = block["errors"], block["notes"]
    if len(ten_ks) < 2:
        notes.append(
            "fewer than two 10-K filings available — risk-factor diff skipped"
        )
        return block
    latest, previous = ten_ks[0], ten_ks[1]
    block["latest"] = {
        "accession": latest.get("accession"),
        "url": latest.get("primary_document_url"),
    }
    block["previous"] = {
        "accession": previous.get("accession"),
        "url": previous.get("primary_document_url"),
    }
    docs = {}
    for label, entry in (("latest", latest), ("previous", previous)):
        url = entry.get("primary_document_url")
        text = _sec_text(url) if url else None  # SEC calls (≤ 2)
        if text is None:
            notes.append(
                f"{label} 10-K primary document unavailable "
                f"({entry.get('accession')}) — diff skipped"
            )
        else:
            docs[label] = text
    if len(docs) < 2:
        return block
    sections = {}
    for label in ("latest", "previous"):
        sections[label] = _extract_item_1a(docs[label])
        if sections[label] is None:
            notes.append(
                f"Item 1A section not found in the {label} 10-K — diff skipped"
            )
    if sections["latest"] is None or sections["previous"] is None:
        return block
    # Contract counts: paragraph-set diff (frozen `method` string).
    added_paras, removed_paras = _set_diff(
        _split_paragraphs(sections["latest"]),
        _split_paragraphs(sections["previous"]),
    )
    block["added_paragraphs"] = len(added_paras)
    block["removed_paragraphs"] = len(removed_paras)
    # Task detail: sentence-level counts + up to 5 samples each.
    added_sents, removed_sents = _set_diff(
        _split_sentences(sections["latest"]),
        _split_sentences(sections["previous"]),
    )
    block["added_sentences"] = len(added_sents)
    block["removed_sentences"] = len(removed_sents)
    block["added_samples"] = added_sents[:_SAMPLE_CAP]
    block["removed_samples"] = removed_sents[:_SAMPLE_CAP]
    return block


def risk_factor_diff(symbol: str, as_of=None) -> dict:
    """Item 1A risk-factor diff between the latest two 10-Ks (contract §3.3).

    SEC calls: 1 (``sec.recent_filings`` submissions) + ≤ 2 primary documents.
    """
    as_of_d = _normalize_as_of(as_of)
    sym = symbol.upper()
    block = _risk_diff_block()
    block["symbol"] = sym
    block["as_of"] = as_of_d.isoformat()
    block["source"] = "sec_edgar:primary_documents"
    filings = sec.recent_filings(sym, form="10-K", count=25)  # SEC call 1
    if filings is None:
        block["errors"].append("SEC recent_filings(10-K) failed")
        block["notes"].append(
            "risk-factor diff unavailable — could not list 10-K filings"
        )
        return block
    entries = [
        {
            "form": f.get("form"),
            "filing_date": f.get("filed"),
            "report_date": f.get("report_date"),
            "accession": f.get("accession"),
            "primary_document_url": f.get("url"),
            "title": None,
        }
        for f in filings
        if isinstance(f, dict)
    ]
    eligible = [e for e in entries if _eligible(e["filing_date"], as_of_d)]
    diff = _risk_diff_from_entries(eligible[:_MAX_RISK_DOCS])
    block.update(diff)
    return block


# --------------------------------------------------------------------------- #
# guidance candidates (links + excerpts ONLY — R3)
# --------------------------------------------------------------------------- #
def _sentence_around(normalized_text: str, keyword: str) -> str:
    """First sentence containing ``keyword`` (clipped), else text head."""
    for s in _split_sentences(normalized_text):
        if keyword in s.lower():
            return _clip(s)
    return _clip(normalized_text)


def _match_guidance(title, text):
    """Scan title then normalized text. Returns ``(keyword, excerpt)|None``."""
    if title:
        low = str(title).lower()
        for kw in GUIDANCE_KEYWORDS:
            if kw in low:
                return kw, _clip(str(title))
    if text:
        norm = _html_to_text(text)
        low = norm.lower()
        for kw in GUIDANCE_KEYWORDS:
            if kw in low:
                return kw, _sentence_around(norm, kw)
    return None


def _guidance_block(eight_ks: list) -> dict:
    """Scan ≤ ``_MAX_GUIDANCE_DOCS`` 8-K entries (newest-first, pre-filtered).

    SEC calls: ≤ 3 primary documents (contract §1.1). Candidates carry
    ``form``/``filing_date``/``url``/``matched_keyword``/``excerpt`` — links
    and excerpts only, NO parsed numbers (R3).
    """
    candidates = []
    notes: list[str] = []
    scanned = 0
    for entry in eight_ks:
        if scanned >= _MAX_GUIDANCE_DOCS:
            notes.append(
                f"guidance scan capped at the {_MAX_GUIDANCE_DOCS} most "
                "recent 8-Ks"
            )
            break
        scanned += 1
        url = entry.get("primary_document_url")
        text = None
        if url:
            text = _sec_text(url)  # SEC call (≤ 3 total)
            if text is None:
                notes.append(
                    f"8-K {entry.get('accession')}: primary document fetch "
                    "failed — title-only scan"
                )
        else:
            notes.append(
                f"8-K {entry.get('accession')}: no primary-document URL — "
                "title-only scan"
            )
        matched = _match_guidance(entry.get("title"), text)
        if matched is None:
            continue
        matched_keyword, excerpt = matched
        candidates.append(
            {
                "form": entry.get("form"),
                "filing_date": entry.get("filing_date"),
                "url": url,
                "matched_keyword": matched_keyword,
                "excerpt": excerpt,
            }
        )
    return {
        "candidates": candidates,
        "note": "links only — guidance figures are not extracted from the filings",
        "errors": [],
        "notes": notes,
    }


def guidance_candidates(symbol: str, as_of=None) -> dict:
    """Guidance-candidate scan over the recent 8-Ks (contract §3.3).

    SEC calls: 1 (submissions) + ≤ 3 primary documents.
    """
    as_of_d = _normalize_as_of(as_of)
    sym = symbol.upper()
    out = {
        "symbol": sym,
        "as_of": as_of_d.isoformat(),
        "source": "sec_edgar:primary_documents",
        "candidates": [],
        "note": "links only — guidance figures are not extracted from the filings",
        "errors": [],
        "notes": [],
    }
    cik = sec.get_cik(sym)
    if not cik:
        out["errors"].append(f"SEC: no CIK found for symbol '{sym}'")
        out["notes"].append(
            "guidance scan unavailable — symbol not in the EDGAR ticker map"
        )
        return out
    out["cik"] = cik
    sub = _load_submissions(sym, cik, out["errors"], out["notes"])
    if sub is None:
        return out
    entries = _entries_from_submissions(sub, cik, out["notes"])
    eight_ks = [
        e
        for e in entries
        if _eligible(e["filing_date"], as_of_d) and _family(e["form"]) == "8-K"
    ]
    block = _guidance_block(eight_ks)
    out["candidates"] = block["candidates"]
    out["notes"].extend(block["notes"])
    return out


# --------------------------------------------------------------------------- #
# institutional ownership (Yahoo — injectable, contract §1.1)
# --------------------------------------------------------------------------- #
def _load_yahoo_holders(symbol: str):
    """Default live loader: Yahoo ``institutional_holders`` + ``major_holders``.

    Returns ``{"institutional_holders": [row dicts], "major_holders":
    {label: value}}`` or ``None`` when Yahoo exposes nothing. yfinance is
    imported lazily so offline tests never touch it.
    """
    import yfinance as yf  # lazy — offline suites must not import it

    def cell(v):
        # pandas Timestamps → ISO date strings; anything exotic → None-safe.
        if v is None:
            return None
        if isinstance(v, float) and v != v:
            return None
        try:
            if not isinstance(v, str) and hasattr(v, "date"):
                d = v.date()
                return d.isoformat() if hasattr(d, "isoformat") else str(d)
        except Exception:  # noqa: BLE001
            pass
        return v

    t = _provider.ticker(symbol)
    payload: dict = {}
    try:
        ih = t.institutional_holders
    except Exception:  # noqa: BLE001 — provider errors must not block
        ih = None
    if ih is not None and hasattr(ih, "empty") and not ih.empty:
        rows = []
        for _, r in ih.iterrows():
            rows.append({str(c): cell(r[c]) for c in ih.columns})
        payload["institutional_holders"] = rows
    try:
        mh = t.major_holders
    except Exception:  # noqa: BLE001
        mh = None
    if mh is not None and hasattr(mh, "empty") and not mh.empty:
        mapping: dict = {}
        col = None
        for c in mh.columns:
            if str(c).lower() == "value":
                col = c
                break
        if col is None and len(mh.columns) == 1:
            col = mh.columns[0]
        if col is not None:
            for idx, r in mh.iterrows():
                mapping[str(idx)] = cell(r[col])
        payload["major_holders"] = mapping
    return payload or None


def institutional_ownership(symbol: str, fetch=None) -> dict:
    """Yahoo institutional/major holders block (contract §3.3).

    ``fetch`` (injectable per §1.1) defaults to :func:`_load_yahoo_holders`.
    Values pass through as reported — units are NOT normalized (never guess);
    NaN/non-numeric become ``None``. ETFs/funds typically have no holders
    block → ``holders: None`` + note.
    """
    errors: list = []
    notes: list = []
    out = {
        "symbol": symbol.upper(),
        "holders": None,
        "insiders_pct": None,
        "institutions_pct": None,
        "institutions_float_pct": None,
        "source": "yahoo",
        "errors": errors,
        "notes": notes,
    }
    loader = fetch if fetch is not None else _load_yahoo_holders
    try:
        payload = loader(symbol)
    except Exception as exc:  # noqa: BLE001 — provider errors must not block
        errors.append(f"yahoo holders fetch failed: {type(exc).__name__}: {exc}")
        notes.append(
            "institutional_ownership unavailable — Yahoo holders fetch failed"
        )
        return out
    if not payload:
        notes.append(
            "no institutional-holder data returned by Yahoo "
            "(ETFs/funds often have none)"
        )
        return out
    rows = []
    for h in payload.get("institutional_holders") or []:
        if not isinstance(h, dict):
            continue
        rows.append(
            {
                "holder": _clean(h.get("Holder")),
                "pct_held": _num(h.get("pctHeld")),
                "shares": _num(h.get("Shares")),
                "value": _num(h.get("Value")),
                "date_reported": _clean(h.get("Date Reported")),
                "pct_change": _num(h.get("pctChange")),
            }
        )
    if rows:
        out["holders"] = rows
        notes.append(
            "holder percentages passed through as reported by Yahoo "
            "(units not normalized)"
        )
    else:
        notes.append("Yahoo returned no institutional-holder rows")
    major = payload.get("major_holders") or {}
    if isinstance(major, dict):
        out["insiders_pct"] = _num(major.get("insidersPercentHeld"))
        out["institutions_pct"] = _num(major.get("institutionsPercentHeld"))
        out["institutions_float_pct"] = _num(
            major.get("institutionsFloatPercentHeld")
        )
    if all(
        v is None
        for v in (
            out["insiders_pct"],
            out["institutions_pct"],
            out["institutions_float_pct"],
        )
    ):
        notes.append("Yahoo major-holder percentages unavailable")
    return out


# --------------------------------------------------------------------------- #
# Form 4 transaction XML parsing (best-effort, never guesses)
# --------------------------------------------------------------------------- #
def _looks_like_xml(text: str) -> bool:
    t = text.lstrip("\ufeff \t\r\n")
    return t.startswith("<?xml") or t.startswith("<ownershipDocument")


def _xml_root(text: str):
    """Parse XML text, tolerating a utf-8 declaration on ``str`` input."""
    t = text.lstrip("\ufeff").lstrip()
    if t.startswith("<?xml"):
        idx = t.find("?>")
        if idx != -1:
            t = t[idx + 2 :].lstrip()
    return ET.fromstring(t)


def _local_name(tag) -> str:
    """Strip an optional ``{namespace}`` prefix from an element tag."""
    tag = str(tag)
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _field_text(el, name: str):
    """Text of the first descendant ``<name>`` (or its ``<value>`` child)."""
    for child in el.iter():
        if _local_name(child.tag) == name:
            t = (child.text or "").strip()
            if t:
                return t
            for sub in child:
                if _local_name(sub.tag) == "value" and (sub.text or "").strip():
                    return sub.text.strip()
            return None
    return None


def _field_number(el, name: str):
    """Numeric field (int when integral, else float); ``None`` when absent."""
    t = _field_text(el, name)
    if t is None:
        return None
    try:
        f = float(t)
    except ValueError:
        return None
    if f != f:
        return None
    return int(f) if f.is_integer() else f


def _transaction_row(el, owner):
    """One transaction element → frozen §3.3 row (missing values stay None)."""
    return {
        "insider": owner,
        "transaction": _field_text(el, "transactionCode"),
        "shares": _field_number(el, "transactionShares"),
        "price": _field_number(el, "transactionPricePerShare"),
        "acquired_disposed": _field_text(el, "transactionAcquiredDisposedCode"),
    }


#: EDGAR's primaryDocument for Form 4 is the XSL-rendered view
#: (".../xslF345X06/form4.xml" serves HTML); the raw XML is the same file
#: name without that directory segment.
_FORM4_XSL_DIR = re.compile(r"/xslF345X\d+/")


def _raw_form4_url(url):
    """Primary-document URL -> raw ownership XML URL (XSL view stripped)."""
    if not url:
        return url
    return _FORM4_XSL_DIR.sub("/", str(url), count=1)


def _form4_xml_via_index(cik: str, entry: dict, notes: list):
    """Fallback: locate the XML exhibit through the filing-index JSON."""
    acc = (entry.get("accession") or "").replace("-", "")
    try:
        cik_int = int(cik)
    except (TypeError, ValueError):
        return None
    if not acc:
        return None
    base = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}"
    idx = _sec_json(f"{base}/index.json")  # SEC call (fallback path)
    if idx is None:
        notes.append(
            f"Form 4 {entry.get('accession')}: filing index fetch failed"
        )
        return None
    items = ((idx or {}).get("directory") or {}).get("item") or []
    xml_names = []
    for it in items:
        if isinstance(it, dict):
            name = str(it.get("name") or "")
            if name.lower().endswith(".xml"):
                xml_names.append(name)
    if not xml_names:
        notes.append(
            f"Form 4 {entry.get('accession')}: no XML exhibit in the filing index"
        )
        return None
    pick = xml_names[0]  # index order — deterministic
    for name in xml_names:
        if name.rsplit("/", 1)[-1].lower() == "primary_doc.xml":
            pick = name
            break
    text = _sec_text(_raw_form4_url(f"{base}/{pick}"))  # SEC call (fallback path)
    if text is None:
        notes.append(
            f"Form 4 {entry.get('accession')}: could not fetch XML exhibit {pick}"
        )
    return text


def _parse_form4_transactions(cik: str, entry: dict, notes: list, meta=None):
    """Best-effort Form 4 XML parse. Returns row list, ``[]``, or ``None``.

    ``meta`` (optional dict) receives what netting needs but the frozen
    §3.3 row does not carry: ``derivative`` (one bool per row), ``owner``
    and ``period`` (periodOfReport, to pair a 4/A with what it amends).

    ``None`` + note on fetch failure, malformed XML, or structural mismatch
    (root not ``ownershipDocument``). ``[]`` + note when the XML is valid but
    holds no transaction rows.
    """
    acc = entry.get("accession")
    url = _raw_form4_url(entry.get("primary_document_url"))
    xml_text = None
    if url:
        text = _sec_text(url)  # SEC call per parsed filing
        if text is not None and _looks_like_xml(text):
            xml_text = text
        elif text is not None:
            notes.append(
                f"Form 4 {acc}: primary document is not XML — checking the "
                "filing index for an XML exhibit"
            )
        else:
            notes.append(
                f"Form 4 {acc}: primary document fetch failed — checking the "
                "filing index for an XML exhibit"
            )
    if xml_text is None:
        xml_text = _form4_xml_via_index(cik, entry, notes)
    if xml_text is None:
        return None
    try:
        root = _xml_root(xml_text)
    except (ET.ParseError, ValueError) as exc:
        notes.append(
            f"Form 4 {acc}: malformed XML ({exc}) — transactions unavailable"
        )
        return None
    root_name = _local_name(root.tag)
    if root_name != "ownershipDocument":
        notes.append(
            f"Form 4 {acc}: XML root <{root_name}> is not ownershipDocument — "
            "structural mismatch, transactions unavailable"
        )
        return None
    owner = None
    for el in root.iter():
        if _local_name(el.tag) == "rptOwnerName" and (el.text or "").strip():
            owner = el.text.strip()
            break
    rows, derivative = [], []
    period = None
    for el in root.iter():
        name = _local_name(el.tag)
        if name == "periodOfReport" and period is None and (el.text or "").strip():
            period = el.text.strip()
        if name in ("nonDerivativeTransaction", "derivativeTransaction"):
            rows.append(_transaction_row(el, owner))
            derivative.append(name == "derivativeTransaction")
    if meta is not None:
        meta.update(derivative=derivative, owner=owner, period=period)
    if not rows:
        notes.append(f"Form 4 {acc}: no transaction rows found in the XML")
    return rows


# --------------------------------------------------------------------------- #
# insider transactions (Form 4)
# --------------------------------------------------------------------------- #
def insider_transactions(symbol: str, count=25, as_of=None) -> dict:
    """Form 4 filings + best-effort transaction parse (contract §3.3).

    SEC calls: 1 (submissions) + ≤ ``_MAX_FORM4_PARSE`` primary documents
    (+ up to 2 more per filing on the index.json fallback path). The most
    recent ``_MAX_FORM4_PARSE`` Form 4 filings are XML-parsed; older filings
    keep links only (+ note). ``net_insider_shares_90d`` sums A−D shares over
    Form 4 filings whose FILING date falls in ``[as_of − 90d, as_of]``; rows
    without a parseable share count or A/D code are excluded + noted.
    """
    as_of_d = _normalize_as_of(as_of)
    sym = symbol.upper()
    errors: list = []
    notes: list = []
    out = {
        "symbol": sym,
        "as_of": as_of_d.isoformat(),
        "source": "sec_edgar:form4",
        "filings": [],
        "net_insider_shares_90d": None,
        "errors": errors,
        "notes": notes,
    }
    cik = sec.get_cik(sym)
    if not cik:
        errors.append(f"SEC: no CIK found for symbol '{sym}'")
        notes.append(
            "insider_transactions unavailable — symbol not in the EDGAR ticker map"
        )
        return out
    out["cik"] = cik
    entries = _filing_entries(sym, cik, errors, notes)
    if entries is None:
        return out
    form4 = [
        e
        for e in entries
        if _eligible(e["filing_date"], as_of_d) and _family(e["form"]) == "Form 4"
    ][:count]
    out["filings"] = [dict(e, transactions=None) for e in form4]
    if not form4:
        notes.append("no Form 4 filings on or before as_of")
        return out

    window_start = (as_of_d - timedelta(days=_NET_WINDOW_DAYS)).isoformat()
    net = 0.0
    net_rows = 0
    excluded_rows = 0
    parsed_any = False
    unparsed = max(0, len(out["filings"]) - _MAX_FORM4_PARSE)
    if unparsed:
        oldest = out["filings"][-1].get("filing_date")
        newest = out["filings"][_MAX_FORM4_PARSE].get("filing_date")
        notes.append(
            f"{unparsed} older Form 4 filing(s) ({oldest} to {newest}) listed "
            f"as links only — transactions parsed for the "
            f"{_MAX_FORM4_PARSE} most recent (SEC request budget)"
        )
    in_window = []   # (entry, rows, meta), newest filing first
    for i, entry in enumerate(out["filings"]):
        if i >= _MAX_FORM4_PARSE:
            continue
        meta: dict = {}
        transactions = _parse_form4_transactions(cik, entry, notes, meta)
        entry["transactions"] = transactions
        if transactions is None:
            continue
        parsed_any = True
        fd = entry.get("filing_date")
        if not fd or fd < window_start:
            continue  # outside the 90-day window — parsed but not netted
        in_window.append((entry, transactions, meta))
    # A 4/A restates the whole table of the filing it amends (same owner,
    # same period of report): net only the newest 4/A of such a group.
    amended = {(m.get("owner"), m.get("period")) for e, _, m in in_window
               if str(e.get("form") or "").upper() == "4/A" and m.get("period")}
    superseded = derivative_rows = 0
    seen_amend: set = set()
    for entry, transactions, meta in in_window:
        key = (meta.get("owner"), meta.get("period"))
        if key in amended:
            if str(entry.get("form") or "").upper() != "4/A" or key in seen_amend:
                superseded += 1
                continue
            seen_amend.add(key)
        flags = meta.get("derivative") or [False] * len(transactions)
        for row, is_deriv in zip(transactions, flags):
            if is_deriv:
                # options/RSUs count underlying units, not shares traded
                derivative_rows += 1
                continue
            shares = row.get("shares")
            ad = (row.get("acquired_disposed") or "").strip().upper()
            if shares is None or ad not in ("A", "D"):
                excluded_rows += 1
                continue
            net += float(shares) if ad == "A" else -float(shares)
            net_rows += 1
    if net_rows:
        out["net_insider_shares_90d"] = net
    elif parsed_any:
        notes.append(
            "no parsed Form 4 transactions inside the 90-day window — "
            "net_insider_shares_90d unavailable"
        )
    if derivative_rows:
        notes.append(f"{derivative_rows} derivative row(s) (options/RSUs) listed but not "
                     "netted in net_insider_shares_90d — common-stock rows only")
    if superseded:
        notes.append(f"{superseded} Form 4 filing(s) amended by a later 4/A (same owner and "
                     "period) not netted — the 4/A restates them")
    if excluded_rows:
        notes.append(
            f"{excluded_rows} transaction row(s) excluded from "
            "net_insider_shares_90d (missing share count or acquired/disposed code)"
        )
    return out


# --------------------------------------------------------------------------- #
# offerings + dilution (standalone)
# --------------------------------------------------------------------------- #
def offerings_and_dilution(symbol: str, as_of=None, fetch=None) -> dict:
    """Offering filings (S-1/S-3/424B families) + dilution events (§3.3).

    SEC calls: 1 (submissions) + 1 (XBRL companyfacts via
    ``sec.share_count_history``).
    """
    as_of_d = _normalize_as_of(as_of)
    sym = symbol.upper()
    errors: list = []
    notes: list = []
    out = {
        "symbol": sym,
        "as_of": as_of_d.isoformat(),
        "source": "sec_edgar:submissions+xbrl_companyfacts",
        "offerings": [],
        "share_count_history": [],
        "share_series_source": None,
        "dilution_events": [],
        "buyback_events": [],
        "split_steps": [],
        "errors": errors,
        "notes": notes,
    }
    cik = sec.get_cik(sym)
    if not cik:
        errors.append(f"SEC: no CIK found for symbol '{sym}'")
        notes.append(
            "offerings unavailable — symbol not in the EDGAR ticker map"
        )
        return out
    out["cik"] = cik
    sub = _load_submissions(sym, cik, errors, notes)  # SEC call 1
    if sub is not None:
        entries = _entries_from_submissions(sub, cik, notes)
        offering_fams = ("S-1", "S-3", "424B")
        out["offerings"] = [
            e
            for e in entries
            if _eligible(e["filing_date"], as_of_d)
            and _family(e["form"]) in offering_fams
        ]
    splits = _load_splits(sym, fetch)
    points, src = _share_series(sym, as_of_d, notes, splits)  # XBRL facts ×1 (memoized)
    if points is None:
        errors.append("share_count_history failed")
        notes.append(
            "share-count history unavailable — dilution events cannot be computed"
        )
    else:
        out["share_count_history"] = points
        out["share_series_source"] = src
        dil, buy, spl, event_notes = _dilution_events(points, splits)
        out["dilution_events"], out["buyback_events"], out["split_steps"] = dil, buy, spl
        notes.extend(event_notes)
    return out


# --------------------------------------------------------------------------- #
# filing_intelligence — the §3.3 aggregate
# --------------------------------------------------------------------------- #
def filing_intelligence(symbol: str, count=25, as_of=None, fetch=None) -> dict:
    """The contract §3.3 aggregate for one symbol.

    Returns the frozen §3.3 keys (``symbol``, ``cik``, ``as_of``, ``periodic``,
    ``current``, ``insider``, ``offerings``, ``other``, ``errors``, ``notes``)
    PLUS the aggregate blocks: ``filing_groups`` (per-family view with links),
    ``share_count_history``, ``institutional_ownership``,
    ``offerings_dilution_events``, ``risk_factor_diff``, ``guidance_candidates``,
    ``sources`` and ``generated_at`` (UTC label). ``count`` caps each form
    family (default 25). ``as_of`` defaults to today's UTC date; every
    filing_date/filed_date filter is ``<= as_of`` (R5).

    SEC EDGAR calls made here (contract §1.1, amended 2026-12-20: ≤ 16 per
    company page, ≤ 5/s, cached, User-Agent set), counted:

        1×  submissions JSON        (sec.get_json)      — every form family
        1×  XBRL companyfacts       (sec.share_count_history)
        2×  10-K primary documents  (sec.get_text)      — risk-factor diff
        3×  8-K primary documents   (sec.get_text)      — guidance scan (≤ 3)
        = 7 (the package adds Form 4 XML ≤ 5 and full-text search; ≤ 16 total)

    ``sec.get_cik`` reads the cached ticker→CIK map (a cache miss adds one
    call to company_tickers.json, outside the documented per-call budget).
    Yahoo calls (institutional_ownership ≤ 2) are not part of the SEC budget.
    """
    as_of_d = _normalize_as_of(as_of)
    as_of_iso = as_of_d.isoformat()
    sym = symbol.upper()
    errors: list = []
    notes: list = []
    now_label = _utc_now_label()
    out = {
        "symbol": sym,
        "cik": None,
        "as_of": as_of_iso,
        "generated_at": now_label,
        "generated_at_utc": now_label,
        "entity_name": None,
        "periodic": [],
        "current": [],
        "insider": [],
        "offerings": [],
        "other": [],
        "filing_groups": {k: [] for k in FAMILIES},
        "share_count_history": None,
        "institutional_ownership": None,
        "offerings_dilution_events": None,
        "risk_factor_diff": None,
        "guidance_candidates": None,
        "sources": {
            "filings": "sec_edgar:submissions",
            "share_count_history": "sec_edgar:xbrl_companyfacts",
            "institutional_ownership": "yahoo:institutional_holders+major_holders",
            "offerings_dilution_events": "sec_edgar:submissions+xbrl_companyfacts",
            "risk_factor_diff": "sec_edgar:primary_documents",
            "guidance_candidates": "sec_edgar:primary_documents",
        },
        "errors": errors,
        "notes": notes,
    }

    # --- SEC call 1 (via _load_submissions): submissions JSON --------------
    cik = sec.get_cik(sym)  # cached ticker→CIK map (see budget note)
    if cik:
        out["cik"] = cik
        sub = _load_submissions(sym, cik, errors, notes)
        if sub is not None:
            out["entity_name"] = _clean(sub.get("name"))
            entries = _entries_from_submissions(sub, cik, notes)
            eligible = [e for e in entries if _eligible(e["filing_date"], as_of_d)]
            fams = {k: [] for k in FAMILIES}
            for e in eligible:
                fams[_family(e["form"])].append(e)
            for k in FAMILIES:
                fams[k] = fams[k][:count]  # per-family cap
            out["filing_groups"] = fams
            out["periodic"] = _merge_desc(fams["10-K"], fams["10-Q"])
            out["current"] = fams["8-K"]
            out["insider"] = fams["Form 4"]
            out["offerings"] = _merge_desc(fams["S-1"], fams["S-3"], fams["424B"])
            out["other"] = fams["other"]
    else:
        errors.append(f"SEC: no CIK found for symbol '{sym}'")
        notes.append(
            "SEC filing groups unavailable — symbol not in the EDGAR ticker map"
        )

    # --- SEC call 2: XBRL companyfacts (share series, memoized) -----------
    splits = _load_splits(sym, fetch)
    points, src = _share_series(sym, as_of_d, notes, splits)
    if points is None:
        errors.append("share_count_history failed")
        notes.append(
            "share-count history unavailable — dilution events cannot be computed"
        )
    else:
        out["share_count_history"] = points
        out["share_series_source"] = src

    # --- Yahoo (institutional ownership — not part of the SEC budget) ------
    out["institutional_ownership"] = institutional_ownership(sym, fetch=fetch)

    # --- offerings + dilution (reuses the data already fetched) ------------
    history = out["share_count_history"] or []
    dil, buy, spl, event_notes = _dilution_events(history, splits)
    out["offerings_dilution_events"] = {
        "offerings": out["offerings"],
        "share_count_history": history,
        "share_series_source": out.get("share_series_source"),
        "dilution_events": dil,
        "buyback_events": buy,
        "split_steps": spl,
        "errors": [],
        "notes": event_notes,
    }

    # --- SEC calls 3-4: risk-factor diff (two newest 10-Ks) ----------------
    out["risk_factor_diff"] = _risk_diff_from_entries(
        out["filing_groups"]["10-K"][:_MAX_RISK_DOCS]
    )

    # --- SEC calls 5-7: guidance scan (≤ 3 most recent 8-Ks) ---------------
    out["guidance_candidates"] = _guidance_block(out["current"])
    return out