# StockLens v0.6 — Company Structure from Primary Filings (DRAFT CONTRACT)

**Status: DRAFT 2026-12-21, written by Claude Code for owner review. Not frozen.**
Hermes (profile `stocklens`) does not start until the owner marks this contract
FROZEN with a date. After freezing, the only way to change it is a dated amendment
(A-YYYY-MM-DD-n) the owner approves (§9).

Base: tag `v0.8.4`. Branch `v0.6-wip`, worktree `~/stock-analyst-v06`.
Progress log: `docs/v06-progress.md`. Gates: `scripts/run-gates.sh` (§6.3).

---

## §0 Requirements (scope)

v0.5 §8 deferred three `company_research` fields to v0.6 (amended 2026-12-19,
requirement 7). v0.6 delivers them from SEC primary filings, so the company
page stops showing "not yet available":

1. **R1 Revenue segments**: revenue by operating segment, by product/service
   and by geography, for the latest fiscal year in the company's XBRL, plus
   the prior year where the same filing reports it.
2. **R2 Customer concentration**: disclosed major-customer percentages
   (of revenue and of receivables) from the same XBRL.
3. **R3 Competitive positioning**: where the company ranks among a stated
   peer set on the existing compare metrics. It uses no new data provider.

The payload keys `segments`, `customer_concentration` and
`competitive_positioning` already exist (v0.5 §3.1). Their shape is defined
here (§2). No key is renamed or removed.

### Hard rules (release requirements; a violation blocks the tag)

- **P1 Descriptive only.** Facts with sources. No "moat", "strong" or "weak",
  no outlook, no buy/sell language. The banned-phrase scan of v0.8 P1 applies
  to every new string.
- **P2 Missing is None, never 0 or guessed.** A figure that is not in the
  filing's XBRL is `None` with a note. Free text (the 10-K narrative) is
  **never** parsed for numbers.
- **P3 Source on every figure.** Every section carries `source`: form, fiscal
  period end, accession, filing date and the URL of the filing index. Each
  figure carries its XBRL concept and its dimension member(s).
- **P4 Deterministic.** The parser is a pure function of (instance XML, label
  linkbase XML). Same filing in, same payload out. Ordering rules are fixed
  (§3).
- **P5 Public data only.** v0.6 reads no ledger and no owner data. Tests and
  smoke runs use fixtures and public symbols. Never `data/portfolio.db`, never
  `~/.config/stock-analyst`.
- **P6 Budget and politeness.** SEC calls go through `sec._pace` (≥ 0.25 s
  apart, declared User-Agent). Budget per symbol is in §1.1. A filing is
  immutable, so its parsed result may be cached on disk (§1.1).
- **P7 Read-only feature.** No writes to the ledger and no new owner actions.
- **P8 Security.** No new unauthenticated route. Symbol validation as in v0.5.
  The XML parser is hardened (no external entities, no DTD fetch, size
  limit).
- **P9 Preserve everything.** All existing offline and network tests stay
  green. The v0.5 tests that pin these keys to `None` are **replaced** by the
  v0.6 shape tests, recorded in the progress log, never deleted silently.
- **P10 Independent review** after integration (contract + diff + tests only).
  Every major and significant finding is fixed with a regression test.
- **P11 Docs + skill:** `docs/`, `README.md`, Hermes `SKILL.md` (read-only
  usage text) and `CHANGELOG.md` under an **Unreleased** heading. The owner
  writes the version heading.
- **P12 Release by the owner only.** The builder never merges, tags, pushes or
  bumps `__version__`.

---

## §1 Architecture

| Module | Responsibility |
|---|---|
| `stocklens/xbrl.py` (new) | **Pure.** Parse an XBRL instance plus label linkbase into facts with contexts, units and explicit dimensions. Hardened XML (`defusedxml` if already installed, else `xml.etree` with DTDs and entities refused), 25 MB input limit. No I/O. |
| `stocklens/filing_structure.py` (new) | **Pure.** From parsed facts: `segments(...)`, `customer_concentration(...)` (§3). |
| `stocklens/sec.py` (amend, additive) | `latest_annual_xbrl(symbol)`: find the newest 10-K (or 20-F/40-F) with XBRL, then fetch its filing index, instance and label linkbase. Paced and cached (§1.1). |
| `stocklens/fundamentals.py` (amend) | `company_research` fills the three keys from the modules above; ETFs keep "not applicable". |
| `stocklens/company.py` (amend, additive) | `positioning(symbol, peers)`: ranks from `compare_row` values (§3.3). No new provider. |
| `stocklens/cli.py`, `web/app.py`, `web/static/app.js` | Display only (§5). |

### §1.1 Data access rules and budget

- **Locating the filing:** `submissions/CIK##########.json` (already fetched by
  `recent_filings`). Use the newest annual form among `10-K`, `10-K/A`,
  `20-F` and `40-F` whose `isXBRL` flag is 1. An amendment is used only when
  it carries full financial statements (instance has
  `dei:AmendmentFlag = true` and revenue facts); otherwise use the original.
- **Files:** `Archives/edgar/data/{cik}/{acc}/index.json`, then the extracted
  instance (`*_htm.xml`, or the `.xml` instance for non-inline filings) and the
  label linkbase (`*_lab.xml`).
- **Budget:** ≤ 4 SEC calls per symbol cold (submissions, index, instance,
  labels); 0 warm.
- **Cache:** parsed results are kept on disk under
  `DATA_DIR/sec_filings/{cik}/{accession}.json`. A filing never changes, so
  there is no expiry; only the "which filing is newest" lookup expires
  (24 h, in-process). The cache stores public data only.
- **Timing target:** cold ≤ 15 s per symbol, warm ≤ 1 s, measured in the smoke
  gate (a miss is recorded, never ignored).

### §1.2 Payload / error model

Same as v0.5: each section has `errors` and `notes` lists. A provider failure
is an error string. An absent disclosure is a note. Neither raises out of
`company_research`.

---

## §2 Payload shapes (`company_research`)

```python
"segments": {
  "source": {"form": "10-K", "accession": "0000320193-26-000106",
             "filed": "2026-10-31", "period_end": "2026-09-26",
             "index_url": "https://www.sec.gov/Archives/edgar/data/320193/.../"},
  "currency": "USD",
  "total": {"value": 0.0, "concept": "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"},
  "views": {                      # any view may be None + note
    "operating":  {"axis": "us-gaap:StatementBusinessSegmentsAxis",
                   "periods": ["2026-09-26", "2025-09-27"],
                   "rows": [{"member": "aapl:AmericasSegmentMember", "label": "Americas",
                             "values": {"2026-09-26": 0.0, "2025-09-27": 0.0},
                             "pct_of_total": {"2026-09-26": 0.0, "2025-09-27": 0.0}}],
                   "sum_vs_total_pct": 100.0},   # reconciliation, §3.1
    "product":    {...same, axis "srt:ProductOrServiceAxis"...},
    "geographic": {...same, axis "srt:StatementGeographicalAxis"...},
  },
  "errors": [], "notes": [],
} | None
"customer_concentration": {
  "source": {...as above...},
  "rows": [{"customer": "Customer A", "member": "nvda:CustomerAMember",
            "benchmark": "revenue" | "accounts_receivable" | "other",
            "pct": 0.0, "period_end": "2026-01-25", "concept": "us-gaap:ConcentrationRiskPercentage1",
            "segment": None | "Compute & Networking"}],
  "disclosed": True | False,      # False: no concentration facts in XBRL (note says so)
  "errors": [], "notes": [],
} | None
"competitive_positioning": {
  "peers": ["MSFT", "GOOGL"], "peer_source": "request" | "config" | None,
  "metrics": {"revenue_growth": {"rank": 1, "of": 3, "value": 0.0,
                                 "peer_median": 0.0, "higher_is": "listed only"}},
  "as_of_utc": "...", "errors": [], "notes": [],
} | None
```

`None` for the whole key only for ETFs and funds (note: "not applicable to
funds"). A company with no XBRL annual filing gets the section with every
view `None` and a note saying why.

---

## §3 Rules

### §3.1 Segments (R1)

- **Revenue concept**, first present for the fiscal-year context:
  `RevenueFromContractWithCustomerExcludingAssessedTax`, `Revenues`,
  `SalesRevenueNet`, `RevenueFromContractWithCustomerIncludingAssessedTax`.
  The same concept is used for the total and for every row of a view.
- **Fiscal-year context:** duration context ending on `dei:DocumentPeriodEndDate`,
  length 350–380 days. The prior year is the duration context of the same
  length ending ~1 year earlier, if the filing reports it.
- **A view row** is a fact whose context has exactly **one** explicit
  dimension, on the view's axis. Facts with two or more dimensions
  (segment × product) are not shown in v0.6; a note counts them.
- **Labels:** the label linkbase's standard label for the member, with any
  trailing " [Member]" removed. Without a label, the member's local name, split
  on capitals, with "Member" removed. Never invented.
- **Order:** rows by latest-year value, descending; ties by label.
- **Reconciliation:** `sum_vs_total_pct = sum(rows) / total × 100`, rounded to
  2 decimals. Outside 99–101 → a note "segments do not sum to total
  (eliminations, other or unallocated items)". Rows are never adjusted.
- **Negative or eliminations members** (`ConsolidationEliminationsMember`,
  `IntersegmentEliminationMember`, `CorporateNonSegmentMember`) are
  listed, flagged `"kind": "elimination"`, and excluded from `pct_of_total`.

### §3.2 Customer concentration (R2)

- **Facts:** `us-gaap:ConcentrationRiskPercentage1` with
  `us-gaap:ConcentrationRiskByTypeAxis = us-gaap:CustomerConcentrationRiskMember`.
  Benchmark from `us-gaap:ConcentrationRiskByBenchmarkAxis`: revenue members
  (`RevenueFromContractWithCustomerProductAndServiceBenchmarkMember`,
  `SalesRevenueNetMember`, `RevenueBenchmarkMember`) give `revenue`;
  `AccountsReceivableMember` gives `accounts_receivable`; anything else gives
  `other` with its member name.
- **Customer:** the `srt:MajorCustomersAxis` member label. Without that axis
  the customer is "Unnamed customer" plus the context id, never inferred.
  An extra segment axis fills `segment`.
- **Period:** the fiscal-year duration context (revenue) or the period-end
  instant (receivables). Older periods in the same filing are not shown.
- **Values:** XBRL pure ratios (0.13) are shown as percentages (13.0). A
  value > 1 already in percent is flagged and kept, never rescaled silently.
- No facts → `disclosed: False`, `rows: []`, and the note "no customer
  concentration in the filing's XBRL; the company may disclose it in text
  only (not parsed, P2)".

### §3.3 Competitive positioning (R3)

- **Peer set**, in this order: the `peers` request parameter (1–4 symbols) →
  the owner's `peers` map in `dashboard.json`
  (`{"AAPL": ["MSFT", "GOOGL"]}`, edited by the owner only) → **none**.
  With no peer set the section is present with `peers: []`, every metric
  `None`, and the note "no peer set; pass peers or ask the owner to configure
  them". Peers are never picked automatically (open question Q1).
- **Metrics:** exactly `company.COMPARE_METRICS`, values from `compare_row`
  of each symbol's `company_package`. Positioning, compare and the company
  page therefore agree by construction.
- **Rank:** 1 = largest value. `higher_is` is always "listed only" (P1: rank
  order, not a verdict). n/m and None values are not ranked; `of` counts the
  ranked symbols. `peer_median` excludes the company itself.
- **Cost:** compare's existing build (≤ 5 packages, in parallel). Built only
  when peers exist.

---

## §4 Fixtures (offline tests)

`tests/fixtures/xbrl/`: **synthetic**, hand-written XBRL instance and label
files (≤ 30 KB each) for:

- `SEGCO`: 3 operating segments, 2 products, 3 geographies, 2 years, an
  eliminations member, a 2-dimension fact (excluded and counted) and a
  missing label (fallback naming).
- `CONCO`: 2 named customers (revenue), 1 unnamed (receivables), 1 value
  already in percent.
- `NOSEG`: revenue total only, no dimensions, no concentration.
- `EVIL`: an external-entity and billion-laughs instance. The parser must
  refuse it (P8).

Real filings are **not** committed. Network tests (`-m network`) cover public
symbols: AAPL (segments, geography), NVDA (customer concentration), LUNR (small
issuer), SCHD (fund, not applicable).

---

## §5 Surfaces

- **API:** no new route. `/api/company/{sym}` gains the filled keys. The
  `peers` query parameter applies only to `/api/company/{sym}/research`
  (session auth as today).
- **CLI:** `stocklens company research SYM [--peers A,B] [--json]`. It prints
  segments, concentration and positioning with sources. Read-only, so it is
  allowed for Hermes.
- **Dashboard:** the company page's research block replaces "not yet
  available" with three panels (tables, no charts in v0.6). Each panel shows
  its source link and notes. Phone layout: one column, no horizontal page
  overflow (the D4 rule).
- **Skill:** `SKILL.md` read-only usage lines for `company research`.

---

## §6 Acceptance

### §6.1 Requirement → evidence (fixture, offline)

| ID | Evidence |
|---|---|
| S1 | SEGCO: three views, order, labels, `pct_of_total`, reconciliation note, elimination flagged, 2-dim fact counted |
| S2 | NOSEG: views `None` with notes, total present |
| S3 | Fiscal-year context selection incl. 52/53-week years |
| C1 | CONCO: benchmarks, unnamed customer, percent-already flag |
| C2 | `disclosed: False` path and its note |
| K1 | Positioning: ranks, n/m excluded, `of`, peer median excludes self |
| K2 | No-peer path; config peers; request beats config |
| X1 | EVIL refused; size limit enforced |
| B1 | Budget: ≤ 4 SEC calls cold, 0 warm (counting fake fetch) |
| P1 | Banned-phrase scan over every new string |
| D1 | Company page panels render (node view test), phone one-column |

### §6.2 Live acceptance (public symbols, network)

`scripts/acceptance_v06_live.py`: AAPL, NVDA, LUNR, SCHD. Invariants only
(sums, sources present, ranks within 1..of), never expected values. Prints
`ID PASS|FAIL` lines.

### §6.3 Gates (all must pass at each phase boundary and before the tag)

1. Offline suite: all green, no skips (run-gates gate 1).
2. Network suite incl. the new v0.6 network tests (gate 2).
3. `stocklens verify --offline` PASS (gate 3).
4. Integration smoke (gate 4), extended with `/api/company/{sym}/research` on a
   temp server, and the cold/warm timing targets of §1.1.
5. v0.8 live acceptance on the owner's ledger: **run by Claude Code outside the
   sandbox at each phase review**. In the Hermes sandbox it fails because
   the ledger is hidden; the builder reports that as expected and never works
   around it.
6. Fixture acceptance + D4 (gate 6).
7. **New:** v0.6 live acceptance (§6.2), added to `scripts/run-gates.sh` as
   gate 7 in phase 6.

---

## §7 Phases (one at a time; STOP at each boundary)

0. Owner freezes this contract. *(Hermes does not start before this.)*
1. `xbrl.py` (pure parser, hardened) + fixtures + X1 tests.
2. `filing_structure.segments` + S1–S3.
3. `filing_structure.customer_concentration` + C1–C2.
4. `sec.latest_annual_xbrl` (locate, fetch, cache, budget) + B1 + network
   tests; wire into `company_research`; replace the v0.5 None tests (P9).
5. `company.positioning` + K1–K2; `peers` parameter and config.
6. CLI, dashboard panels, skill text, docs, CHANGELOG (Unreleased); gate 7.
7. Independent review (P10) by a reviewer that did not write the code. Fixes
   with regression tests.
8. The owner releases.

At each boundary: `scripts/run-gates.sh` summary lines go into
`docs/v06-progress.md`, then commit on `v0.6-wip`, then STOP.

---

## §8 Out of scope (recorded, not deferred silently)

- Parsing 10-K narrative text (P2). Text-only disclosures stay "not
  disclosed in XBRL".
- Multi-dimension tables (segment × product).
- Quarterly segment data (10-Q).
- Automatic peer discovery (SIC code or provider similarity), pending Q1.
- Segment profit, assets and capex (revenue only in v0.6).
- Charts for the new panels.

## §9 Open questions for the owner (answer before freezing)

- **Q1 Peers:** owner-configured only (as drafted), or automatic suggestions
  from the SEC SIC code (unranked, labelled "same SIC code")?
- **Q2 Filing:** annual only (as drafted), or also the latest 10-Q for
  fresher segment data?
- **Q3 Disk cache** of parsed public filings under `DATA_DIR/sec_filings/`
  (as drafted), or in-process only?
- **Q4 Gate 7:** live public-symbol acceptance as a release gate (as drafted),
  or a manual run?
- **Q5 Reviewer** for phase 7: Claude Code (contract + diff + tests only, as
  for v0.8.1), or someone else?
- **Q6 Version number:** the code base is at 0.8.4, so "v0.6" would be a
  lower number. Tag as 0.9.0 and keep "v0.6" as the feature name, or
  something else? (P12: the owner decides at release.)
