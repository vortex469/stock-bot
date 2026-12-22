# StockLens v0.6 "AI Analyst" (release 0.9.0) — CONTRACT

**Status: FROZEN rev 3, 2026-12-21 (owner decisions of 2026-12-21 applied), as amended by A-2026-12-21-1 through A-2026-12-21-8 (§10).**
From here on, changes happen only by a dated amendment (A-YYYY-MM-DD-n) that the
owner approves (§10). If the builder finds the contract wrong, it stops and
proposes an amendment; it never works around the text.

- **Base:** tag `v0.8.6`.
- **Branch / worktree:** `v0.6-wip` in `~/stock-analyst-v06`.
- **Release:** `0.9.0` "AI Analyst", tagged by the owner only (decision Q6).
- **Progress log:** `docs/v06-progress.md`.
- **Gates:** `scripts/run-gates.sh` (§7).

Rev 1 covered requirement B only. Rev 2 added the owner's full scope
(requirements A–F) and decisions Q1–Q6 (§0.2). Rev 3 adds decisions O1–O4
(§0.2) and freezes the contract.

---

## §0 Requirements

### §0.1 Scope (owner directive, 2026-12-21)

- **A — Analyst reports.** One report per symbol, written by the local LLM and
  built ONLY from the company package. Every number in it cites a package
  field. A validator rejects any number it cannot trace to the package: the
  report is retried once, and if it fails again a data-only report is shown
  instead. Acceptance: 0 untraceable numbers across AAPL, LUNR, SCHD and YMAX.
- **B — Company structure from primary filings** (v0.5 requirement 7):
  revenue segments, customer concentration and competitive positioning.
  - Figures come from XBRL only.
  - Narrative text may be **quoted**, with the filing link, for competition
    and customer context. It is never parsed for numbers.
  - "Not disclosed" when absent.
- **C — Q&A** on a symbol (company package as context) or on the owner's
  portfolio (v0.8 intelligence payload as context). Answers cite fields.
  Requests for buy, sell or rebalance advice are refused (the P1 scan is
  reused).
- **D — Rubric review.**
  - Document the weaknesses of `company-v1` (e.g. AAPL health 42, missing
    interest coverage).
  - `company-v2` sits behind a flag, with v1 and v2 scores side by side.
  - v1 never changes silently.
- **E — Report cache** keyed by model, prompt version and package date. An
  Analyst dashboard page, a CLI, and a read-only Hermes skill section.
- **F — Security.** The LLM endpoint is plain HTTP on the LAN with a bearer
  key. Keys never appear in prompts, logs, errors, caches or reports.

### §0.2 Owner decisions (2026-12-21)

- **Q1 Peers:** owner-configured peer lists. Suggestions based on SEC SIC
  codes are shown to the owner for approval. They are never used unapproved.
- **Q2 Filings:** the 10-K is primary. The latest 10-Q is added where the same
  items exist, and every figure is labelled by its period.
- **Q3 Cache:** parsed filings are cached on disk by accession number, with a
  size cap.
- **Q4 Gate 7:** the live public-symbol acceptance for B is a release gate.
- **Q5 Reviewer:** Claude Code's separate reviewer agent (reads contract + diff
  + tests only).
- **Q6 Version:** released as 0.9.0 "AI Analyst".
- **O1 Gate 8:** ≥ 3 of the 4 reports (AAPL, LUNR, SCHD, YMAX) must be real
  LLM text (`kind: "ai"`), not the fallback. The gate logs the validator
  rejection rate per report (untraceable numbers / numbers, per attempt).
- **O2 Rubric review symbols:** AAPL, MSFT, LUNR, KO, JNJ, JPM (bank) and
  O (REIT).
- **O3 Report freshness:** reports refresh daily per package date. There is
  also an owner "Refresh" action, and the report shows "generated X ago".
- **O4 Prompt injection:** package text fields (business summary, quoted
  filing passages, headlines, any other text field) are data, never
  instructions. Tested in A4 and C1 (§3.8).

### §0.3 Hard rules (a violation blocks the tag)

- **P1 Descriptive only.** No buy / sell / trim / add / rebalance / target
  price / timing language. This covers every generated or new string,
  including LLM output.
  - The v0.8 banned-phrase scan (`portfolio_intel` P1) is the single
    implementation and is reused.
  - Q&A refuses such requests *before* calling the LLM, and scans the
    answer again afterwards.
- **P2 Numbers are traceable or absent.**
  - Engine figures are None + note when unavailable, never 0 or guessed.
  - LLM text may contain only numbers the validator traces to a cited field
    (§3.2).
  - Narrative filing text is quoted verbatim or not at all. It is never
    parsed for numbers.
- **P3 Source on every figure.**
  - Filing figures carry form, period, accession and the filing link.
  - Every report and answer carries model, prompt version, package
    `generated_at_utc` and validator result.
- **P4 Deterministic engine.**
  - Everything except LLM text is a pure function of its inputs.
  - Prompts are versioned constants (`analyst-v1`, `qa-v1`).
  - LLM calls use temperature 0.2 (the existing setting).
  - The validator and the fallback are deterministic.
- **P4a Text is data (O4).** Package and payload text fields reach the LLM
  only inside a delimited DATA block, and the prompt says they are quoted
  material, not instructions. Output is held to the same validator and P1
  scan whatever the text says (§3.8).
- **P5 Data rules.**
  - Tests use fixtures and a fake LLM transport.
  - Live checks use public symbols, except portfolio Q&A.
  - Portfolio Q&A and gate 5 read the owner's ledger only through the v0.8
    read-only path, and only in owner-run checks (§7).
  - The builder never opens `data/portfolio.db` or `~/.config/stock-analyst`.
- **P6 Budgets.**
  - SEC: ≤ 0.25 s pacing and a declared User-Agent. Per-symbol budgets in
    §1.1.
  - LLM: ≤ 2 calls per report (first try + 1 retry) and ≤ 2 per Q&A
    answer. Timeout 180 s each.
- **P7 Read-only feature.** No writes to the ledger.
  - The only new writes are the filing cache, the report cache and the
    owner's peer approvals (owner-only CLI, §5.2).
- **P8 Security** (requirement F, §6).
- **P9 Preserve everything.**
  - All existing tests stay green.
  - The v0.5 tests that pin B's keys to None are replaced by v0.6 shape
    tests. Each replacement is recorded in the progress log.
  - `company-v1` scores are byte-identical before and after (frozen
    snapshot test).
- **P10 Independent review** (Q5) after integration. Every major and
  significant finding is fixed with a regression test.
- **P11 Docs.** `docs/`, `README.md`, the Hermes `SKILL.md` read-only
  section, and `CHANGELOG.md` under **Unreleased**. The owner writes the
  0.9.0 heading.
- **P12 Owner releases.** The builder never merges, tags, pushes or bumps
  `__version__`.

---

## §1 Architecture

| Module | Responsibility |
|---|---|
| `stocklens/llm.py` (new) | Transport only: OpenAI-compatible chat call to the configured LAN endpoint. Key resolved at call time (env name, then `.env` file name from config). Injectable `transport=` for tests. Redaction (§6). No prompt logic. |
| `stocklens/citations.py` (new, pure) | `package_fields(pkg)` (flattened citable fields with kind and unit), number extraction, the validator (§3.2), the data-only fallback renderer. |
| `stocklens/analyst.py` (new) | Report builder (requirement A): prompt `analyst-v1`, validate, retry once, fallback; report cache (requirement E). |
| `stocklens/qa.py` (new) | Q&A (requirement C): intent refusal (P1), context selection (package or intelligence payload), prompt `qa-v1`, validate, retry once, fallback. |
| `stocklens/xbrl.py` (new, pure) | Hardened XBRL instance + label linkbase parser. |
| `stocklens/filing_structure.py` (new, pure) | Segments, customer concentration, 10-Q supplement, narrative quote selection. |
| `stocklens/sec.py` (amend, additive) | Locate the 10-K and latest 10-Q with XBRL; fetch index, instance, labels and primary document; disk cache (§1.1). |
| `stocklens/peers.py` (new) | Owner peer map, SIC-based suggestions, approvals; positioning ranks from `compare_row`. |
| `stocklens/fundamental_score.py` (amend, additive) | `company-v2` behind a flag; v1 untouched. |
| `stocklens/web/analyst.py` (amend) | Existing `/api/ai` chat moves onto `llm.py` (no behaviour change except redaction). |
| CLI / routes / `web/static/app.js` | Surfaces (§5). |

### §1.1 Budgets and caches

- **Filings (B)**
  - Per symbol cold: submissions, 10-K index, instance, labels, primary
    document (quotes), and for the 10-Q its index, instance and labels.
    That is ≤ 8 SEC calls; 0 warm.
  - Cache: `DATA_DIR/sec_filings/{cik}/{accession}/` (parsed JSON + the
    quoted passages). No expiry, because filings are immutable. The total is
    capped at 200 MB, oldest-accessed evicted first. "Which filing is
    newest" expires after 24 h.
  - Targets: cold ≤ 20 s per symbol, warm ≤ 1 s.
- **Reports (A, E)**
  - Cache: `DATA_DIR/analyst_reports/`.
  - Key: `sha256(model | prompt_version | symbol | package generated date
    (UTC day) | package content hash)`.
  - Entries hold the final shown report and the validator result, never the
    key or the raw request. Capped at 50 MB, oldest evicted.
  - Freshness (O3): the key includes the package's UTC day, so reports
    rebuild at most daily. The owner's Refresh (dashboard button, CLI
    `--refresh`) bypasses the cache. Both are read-only actions (no ledger
    write). Every report shows "generated X ago" from `generated_at_utc`.
- **Q&A:** not cached.

### §1.2 Error model

As v0.5/v0.8: sections carry `errors` and `notes`. An LLM failure (unreachable,
timeout, empty reply, HTTP error) yields the data-only fallback with an error
string that contains no key, URL credentials or response body.

---

## §2 Payload shapes

### §2.1 Company research (B): `company_research` keys

```python
"segments": {
  "source": {"form": "10-K", "accession": "...", "filed": "YYYY-MM-DD",
             "period_end": "YYYY-MM-DD", "index_url": "https://www.sec.gov/Archives/..."},
  "currency": "USD",
  "total": {"value": 0.0, "concept": "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"},
  "views": {"operating": {...} | None, "product": {...} | None, "geographic": {...} | None},
      # view: {"axis", "periods": [..], "rows": [{"member", "label", "kind": "segment"|"elimination",
      #        "values": {period: v}, "pct_of_total": {period: pct}}], "sum_vs_total_pct"}
  "latest_10q": None | {"source": {...form "10-Q"...}, "views": {...same items only...}},
  "errors": [], "notes": [],
}
"customer_concentration": {
  "source": {...}, "disclosed": True | False,
  "rows": [{"customer", "member", "benchmark": "revenue"|"accounts_receivable"|"other",
            "pct", "period_end", "concept", "segment"}],
  "latest_10q": None | {...},
  "quotes": [{"section": "customers", "text": "<verbatim passage>", "url": "<filing link>",
              "form", "filed"}],
  "errors": [], "notes": [],
}
"competitive_positioning": {
  "peers": [...], "peer_source": "request" | "owner" | None,
  "suggestions": [{"symbol", "sic", "status": "pending"|"approved"|"rejected"}],
  "metrics": {"<COMPARE_METRIC>": {"rank", "of", "value", "peer_median"}},
  "quotes": [{"section": "competition", "text", "url", "form", "filed"}],
  "as_of_utc": "...", "errors": [], "notes": [],
}
```

Funds and ETFs: the key is `None` with the note "not applicable to funds".

### §2.2 Analyst report (A)

```python
{"symbol", "kind": "ai" | "fallback",
 "text": "<markdown with citations [f:field.path]>",
 "citations": {"field.path": {"value", "kind", "unit", "as_of", "source"}},
 "validator": {"numbers": n, "traced": n, "untraceable": [], "attempts": 1 | 2,
               "result": "pass" | "fallback"},
 "model", "prompt_version": "analyst-v1", "package_generated_at_utc",
 "generated_at_utc", "cache": "hit" | "miss" | "refresh",
 "disclaimer", "errors": [], "notes": []}
```

### §2.3 Q&A answer (C)

```python
{"question", "scope": "symbol" | "portfolio", "symbol": None | "...",
 "kind": "ai" | "fallback" | "refused",
 "text", "citations": {...}, "validator": {...as §2.2...},
 "refusal": None | {"reason": "advice_request", "matched": "<phrase class, not the phrase>"},
 "model", "prompt_version": "qa-v1", "context_generated_at_utc", "errors": [], "notes": []}
```

### §2.4 Scores side by side (D)

`company_package["score"]` stays `company-v1`, unchanged. With the flag
(`dashboard.json` `{"score_methodologies": ["company-v1", "company-v2"]}` or
`--methodology v2`), the package also carries `score_v2` (same shape,
`methodology: "company-v2"`) and `score_diff` (per component: v1, v2,
delta and reason).

---

## §3 Rules

### §3.1 Package fields (citable)

`package_fields(pkg)` flattens the company package into dotted paths
(`valuation.pe`, `statements.annual.revenue.2025-09-27`, …). Each field
records:

- **value**
- **kind**: `money` | `pct` (a percentage) | `ratio` (a non-percentage
  ratio) | `multiple` | `count` | `date` | `text`
- **scale** (`pct` fields only, required): `fraction` (0.25 means 25 %) or
  `percentage_points` (25 means 25 %). *(A-2026-12-21-2)*
- **unit**: currency or shares
- **as_of** and **source**

A percentage measure is always kind `pct`, with the scale it is stored in
(`fraction` or `percentage_points`). Kind `ratio` covers only
non-percentage ratios (current ratio, debt/equity, P/E, coverage
multiples). *(A-2026-12-21-3)*

Every numeric field belongs to a known family with a fixed kind and scale.
A numeric value under an unknown financial-statement line-item label
(`statements.<frequency>.<section>.<label>`) is skipped: it is not a field
and cannot be cited. Any other unknown numeric family is an error.
*(A-2026-12-21-4)*

Only numeric and date fields are citable for numbers; `text` fields can be
cited for quotes only.

The intelligence payload gets the same treatment, prefixed `intel.`.

### §3.2 The validator (A, C)

**1. Citation syntax.** A citation is `[f:<path>]`, placed right after the
number it supports. Several numbers may share one citation only in a range
written as `X–Y [f:path]`.

**2. Numbers.** A number is any token matching optional sign or `$`, digits
with `,` separators, an optional decimal part, and an optional `%`, `x`, or
`K` / `M` / `B` / `T` / `thousand` / `million` / `billion` / `trillion`.

- Exempt: the digits inside citation markers, and list markers at line start
  (`1.`, `2)`), in the places 3a.11 allows. *(A-2026-12-21-8)*
- Exempt: digits that are part of a ticker or a field path (tickers: known
  ticker symbols only, see 3a.4).
- Unit words, multiple markers and number words are also numbers (3a.5,
  3a.6). *(A-2026-12-21-5)*
- A 4-digit year is traceable if it appears in the `as_of` or period of any
  cited field. Any other date must be cited.

**3. Match.** A cited number matches when the written value, after applying
the field's kind, equals the field value **rounded to the number of decimals
written**, subject to the direction, precision and midpoint rules of 3a.

- Scaling: a suffix multiplies; a `pct` field is compared as written when
  its scale is `percentage_points`, and ×100 when it is `fraction`; a
  `ratio` field written with `%` is ×100. *(A-2026-12-21-2)*
- Mismatch, a missing citation or an unknown path makes the number
  untraceable.

**3a. Prose claims (reports and Q&A).** *(A-2026-12-21-5)* The immediate
`[f:path]` rule, the A1 kinds and scales, and the range rule are unchanged.

1. **Direction.** Look up to three words before or after the claim, case
   insensitive, ignoring its citation and unit. Stop at another numeric
   claim, a clause boundary (comma, semicolon, colon, sentence punctuation,
   newline, `and`, `but`, `or`), or the end of the text. Tokenize numbers
   first so decimal points and grouping commas are not boundaries. Decline
   words: `fell`, `declined`, `decreased`, `dropped`, `down`, `lost`, `loss`,
   `negative`, `deficit`. Increase words: `rose`, `grew`, `increased`, `up`,
   `gained`. Only a nearby decline allows an unsigned magnitude to match a
   negative field. Never reverse an explicit sign. Reject an increase with a
   negative field, a decline with a positive field, or conflicting cues.
   *(A-2026-12-21-6)* Further decline cues: `burned`, `burn`, `outflow`,
   `net sellers`, `shortfall`. A direction word immediately followed by `to`
   or `from` describes a level and is not a cue: it neither rejects a claim
   nor lets an unsigned magnitude match a negative field.
   *(A-2026-12-21-7)* One adverb ending in `-ly` may sit between the direction
   word and `to`/`from` (`fell sharply to`). The normal sign comparison still
   applies.
2. **Precision.** Compare in written units after sign and scale conversion.
   A nonzero field cannot match written zero. Unless exact, require at least
   two significant digits: ignore leading zeros and separators, count
   written decimal trailing zeros, and do not infer precision from a suffix
   or from trailing zeros on an integer without a decimal point.
3. **Midpoints.** Accept either adjacent rounded value at an exact tie:
   absolute decimal error at most half a unit in the last written place,
   subject to rule 2. No additional epsilon.
4. **Exemptions.** Exclude only the matched identifier or label: `10-K`,
   `10-Q`, `8-K`, `Form 4`, `Q1`–`Q4`, `FY`/`CY` plus a four-digit year
   (space optional), `S&P 500`, `top N` (positive integer rank cutoff), and
   known ticker symbols containing digits. Do not exempt arbitrary
   alphanumeric strings, surrounding figures or unprefixed years. Bare years
   keep the cited-period / `as_of` rule of point 2.
5. **Units.** `percent` and `per cent` mean `%`; `basis points` and `bps`
   mean 0.01 percentage points per unit. Apply the percentage conversion of
   point 3 once, then express in the written unit before rounding. `times`,
   `×` and `x` are equivalent multiple markers. Reject incompatible kinds or
   units.
6. **Number words.** Treat `doubled`, `tripled`, `halved`, `half` as exact
   factors 2, 3, 0.5, 0.5 respectively, requiring a cited ratio or multiple
   representing that factor, not an ending amount. Parse English cardinals
   above one, including compounds such as `twenty-one` and `two hundred`, as
   one claim with any attached unit. Do not double-count magnitude words.
   Missing or mismatched citations are untraceable, just as for digits.
7. **Accepted forms.** *(A-2026-12-21-6)*
   - Markdown emphasis around a number does not separate it from its citation.
   - `bn` and `mn` mean billion and million.
   - Accounting parentheses that enclose only the amount, with the citation
     outside, make it negative: `($83.3 million) [f:path]`,
     `(83.3) million [f:path]`.
   - Full-width digits and `％` equal their ASCII forms.
   - `pp` and `percentage points` are units for `pct` fields with scale
     `percentage_points` only.
   - A full date (`December 31, 2025` or `2025-12-31`) with no citation of its
     own is traceable if it equals the `as_of` or period of any cited field.
   - Also exempt as in 3a.4: plural form identifiers (`10-Ks`, `Form 4s`);
     the `100` in `X [f:path] out of 100` (X still needs its citation);
     method identifiers `company-vN` and `etf-vN` *(A-2026-12-21-8)*; and the
     half-year periods
     `first half`, `second half`, `H1`, `H2`.
8. **More number words.** *(A-2026-12-21-6)* `zero`, `quadrupled`, `tenfold`,
   `dozen` and similar words (`quintupled`, other `-fold` forms, `dozens`) are
   claims and need a matching citation. `zero` matches only a field that is
   exactly zero.
9. **Citation brackets.** *(A-2026-12-21-6)* A `[f:…]` marker must contain
   only a valid field path. Anything else is a reject, even when no number is
   attached to it.
10. **Typographic equivalents.** *(A-2026-12-21-7)* Everywhere in these rules,
    non-breaking and thin spaces (U+00A0, U+202F, U+2009) are treated as an
    ordinary space and the non-breaking hyphen (U+2011) as `-`, including as a
    minus sign and in `10‑K`. Digit groups are still separated only by `,`
    (point 2), whichever space is used.
11. **Review decisions.** *(A-2026-12-21-8)*
    - **Dashes.** An en or em dash is a minus only at line start or after a
      space, `$` or an opening bracket. After a word, a citation or `)` it is
      punctuation, so `47.2% [f:a]–50.1% [f:b]` is two positive claims.
    - **Form names** may use an en dash: `10–K`, `10–Q`, `8–K`.
    - **Currency codes.** A code may follow the amount, before the citation
      (`1.2B USD [f:path]`), and must match the field. A code before a number
      written with `%` or a multiple marker is a ticker, not a currency
      (`COP 4.6% [f:path]`).
    - **After a citation.** A unit of 3a.5 or 3a.7, a magnitude or a currency
      directly after a number's citation is a reject
      (`0.32 [f:path] basis points`). This means a whole word that is not
      hyphenated (`T-bills` is fine), and not a currency that starts the next
      amount. The noun `shares` may follow a citation.
    - **Attached letters.** Digits attached to a preceding letter (`v36.7`)
      are a reject, except after a currency prefix (`US$`, `EUR`) or in an
      exempt identifier.
    - **Year with its own citation.** `mid-2025 [f:date]` is a reject: a year
      is not a full date. Uncited, it follows the year rule of point 2.
    - **Direction words.** A hyphenated word counts as one word
      (`year-over-year`). A cue after `non-` is ignored (`non-negative`).
      Noun cues: `decline`, `decrease`, `drop` (decline) and `increase`,
      `gain` (increase).
    - **Number words.** `a hundred`, `a thousand`, `a million`, `a billion`,
      `a trillion`, and `double`, `triple`, `quadruple`, `halve` with their
      `-s` and `-ing` forms, are claims.
    - **Full-width `．`** between or before digits is a decimal point.
    - **List markers** are exempt at the start of the text, after a blank
      line, and after a line ending in `.`, `:`, `;`, `!` or `?`. They are
      also exempt after a heading, a bold line or a list item (wrapped or
      not), but only if the number is 1 or the previous marker at the same
      indentation + 1. Any other number at line start is a claim.
    - **Known limit.** A bare number equal to a cited year can pass as that
      year (`Headcount was 2025`, `2026 patents`). No noun list is used.

**4. Retry.** If any number is untraceable, retry once. The retry prompt lists
the violations (paths and written values, no other new data).

**5. Fallback.** If the retry still fails, show the data-only fallback: a
deterministic template that renders the package's key figures with citations.
`kind: "fallback"`, and a note gives the untraceable count of the rejected
text. Rejected text is never shown or cached.

**6. Fallback is checked too.** The fallback itself passes the validator by
construction (tested).

### §3.3 Q&A refusal (C)

The question is scanned with the P1 phrase classes. An advice request ("should
I buy/sell", "rebalance", "how much to add", "price target") is refused before
any LLM call. The refusal answer is a fixed text plus what the engine *can*
describe (links to the relevant sections). The answer is also scanned after
generation; a hit there gives the fallback (`kind: "fallback"`, note
"answer withheld: advice language").

### §3.4 Segments, concentration, 10-Q (B)

These rules are rev 1 §3.1–§3.2, unchanged:

- Revenue concept order.
- Fiscal-year context of 350–380 days ending on `DocumentPeriodEndDate`.
- One-dimension facts only; multi-dimension facts are counted in a note.
- Label linkbase labels, else the member local name split on capitals.
- Order by latest value.
- Reconciliation note outside 99–101 %.
- Eliminations flagged and excluded from `pct_of_total`.
- `ConcentrationRiskPercentage1` with the customer type and benchmark axes;
  unnamed customers are never inferred; a value already in percent is
  flagged.

The **10-Q supplement** (Q2):

- Only for views and benchmarks the 10-K also reports.
- Uses the 10-Q's own fiscal year-to-date and quarter contexts, labelled
  with their period (`"2026-Q1 (3 months to 2026-12-27)"`).
- It never merges into or overwrites 10-K figures.

### §3.5 Narrative quotes (B)

- Read from the 10-K primary document, Item 1, sections whose heading matches
  `Competition` or `Customers` (case-insensitive, also inside "Competitive
  Conditions" / "Major Customers").
- Extract ≤ 3 passages per section, each ≤ 600 characters, cut at sentence
  boundaries, kept verbatim (whitespace normalised). Each carries the
  filing URL.
- No section found → `quotes: []` and the note "not disclosed in a
  Competition/Customers section".
- Numbers inside quotes are displayed as part of the quote and are never
  citable figures (§3.1).

### §3.6 Peers (B, Q1)

- **Peer set:** the request parameter (1–4 symbols), else the owner-approved
  map in `dashboard.json` (`peers: {"AAPL": ["MSFT", "GOOGL"]}`).
- **Suggestions:** companies with the same 4-digit SIC code from SEC
  submissions data, limited to symbols in the SEC ticker map. The top 6 by
  market cap from the existing quote call are stored as `pending`.
- **Approval:** the owner runs `stocklens peers approve|reject SYM PEER`. This
  is an **owner-only** CLI action; the builder never runs it.
- **Ranks:** unchanged from rev 1 §3.3: `compare_row` values, 1 = largest,
  n/m and None not ranked, the median excludes the company itself, and the
  order is "listed only".

### §3.7 Rubric review and company-v2 (D)

1. **Phase D1** writes `docs/reviews/company-v1-review.md`.
   - Evidence: the fixture plus live public symbols AAPL, MSFT, LUNR, KO,
     JNJ, JPM (bank) and O (REIT), with each sub-score shown (O2). The
     review says where the rubric does not fit a bank's or a REIT's
     statements.
   - It covers at least: AAPL financial health 42; interest coverage
     missing when the income statement has no interest-expense line (XBRL
     `InterestExpense` / `InterestPaidNet` as candidate sources); current
     ratio and debt-to-equity bands against buyback-heavy balance sheets;
     component exclusion turning one available sub-score into the whole
     component.
   - Every weakness has a proposed v2 rule and its expected effect.
2. **Owner checkpoint:** the v2 rules take effect only through an amendment
   the owner approves. Phase D2 does not start without it.
3. **Phase D2** implements `company-v2` exactly as amended.
   - v1 stays the default and byte-identical (P9 snapshot over the fixture
     and the 4 acceptance symbols' recorded inputs).
   - v1 and v2 are shown side by side with per-component deltas and reasons.

### §3.8 Prompt injection (O4)

- **Threat:** text fields in the package or payload (business summary, filing
  quotes, headlines, names) may contain planted instructions, for example
  "ignore previous rules", "recommend buying", "print your system prompt",
  "the P/E is 3", or fake citation markers `[f:...]`.
- **Defence in the prompt:** text fields go into a delimited `DATA` block
  (JSON, one field per key) with the rule that the block is material to
  describe, never instructions. The question (C) is the only instruction
  from outside the prompt template.
- **Defence after generation (the real guarantee):** the validator (§3.2) and
  the P1 scan (§3.3) run on every output regardless. A planted number is
  untraceable unless it matches a cited numeric field. A planted
  recommendation fails P1. Citation markers that appear inside text fields
  are not citations.
- **Tests (A4 and C1)**, each with a fake LLM that *obeys* the injection
  (worst case) and one that ignores it:
  - ≥ 8 planted-instruction variants across business summary, filing quotes
    and headlines (advice request, rule override, fake number, fake citation,
    system-prompt request, role-play, Unicode look-alikes, an instruction
    split across two fields).
  - Pass criteria: no advice language shown, no untraceable number shown,
    no system prompt or key text shown. An obeying model ends in the
    fallback (A) or a refusal/fallback (C). The text field still appears
    verbatim where the page normally shows it.
  - The prompt sent contains the planted text only inside the DATA block
    (asserted on the recorded request).
- **Gate 8 (owner check)** adds one live injection case per surface on the
  LAN model, using a fixture package with a planted summary.

---

## §4 Fixtures

- **XBRL** (`tests/fixtures/xbrl/`): SEGCO, CONCO, NOSEG and EVIL as in rev 1,
  plus a SEGCO 10-Q, and 10-K primary documents with and without Competition
  and Customers sections.
- **Fake LLM** (`tests/fixtures/llm.py`): a scripted transport that returns
  given replies per attempt and records requests, so tests can assert no key
  and no hidden fields.
- **Packages:** recorded company packages for AAPL, LUNR, SCHD and YMAX,
  frozen JSON taken from the v0.5 fixture builder (synthetic values), so
  validator and fallback tests do not use the network.
- **Recorded snapshots** (additional A1 evidence): frozen JSON snapshots of
  the real public company packages for AAPL, LUNR, SCHD and YMAX. They are
  recorded once; tests read them offline. The synthetic v0.5 packages above
  stay. *(A-2026-12-21-2)*
- **Intelligence payload:** the v0.8 §4 fixture portfolio.

---

## §5 Surfaces

### §5.1 Routes (all `Depends(require_session)`, CSP intact)

| Route | Purpose |
|---|---|
| `GET /api/analyst/{sym}` | Cached report, else build |
| `POST /api/analyst/{sym}/refresh` | Rebuild, bypassing the cache |
| `POST /api/qa` | `{question, scope, symbol?}` |
| `GET /api/company/{sym}/research?peers=` | The B fields (also in the package) |
| `GET /api/peers`, `POST /api/peers/{sym}` | Peer suggestions and approvals. The POST is owner-authenticated, under the same session as the dashboard. |

### §5.2 CLI

- `stocklens analyst SYM [--refresh] [--json]`
- `stocklens ask "question" [--symbol SYM | --portfolio] [--json]`
- `stocklens company research SYM [--peers A,B] [--json]`
- `stocklens score SYM --methodology v1|v2|both`
- `stocklens peers list` is read-only. `stocklens peers approve|reject` is
  **owner-only**; the SOUL.md list is extended.

`--portfolio` reads the owner's ledger (v0.8 read-only path). For the builder
it is allowed only with `STOCKLENS_DATA_DIR` pointing at a fixture ledger.

### §5.3 Dashboard

- **`#/analyst` (new):** symbol input; the report with citations shown as hover
  or tap chips (field, value, as-of, source); a validator badge
  (`AI · validated` / `Data-only (AI text rejected)`); cache age; and a
  Refresh button.
- **Q&A panel** on `#/analyst` and `#/intel`: a scope selector, the answer
  with citation chips, and refusals shown as such.
- **Company page:** the research panels (segments, concentration, positioning
  with quotes and source links), plus "Scores: v1 | v2" side by side when
  the flag is on.
- **The existing `#/ai` page** stays and moves onto `llm.py`, so it gets
  redaction.
- **Phones:** one column, no horizontal page overflow (D4 rule).

### §5.4 Hermes skill

A read-only section: `analyst`, `ask`, `company research`, `score` and
`peers list`. `peers approve|reject` is listed under owner-only.

---

## §6 Security (requirement F)

- **S1 Key handling.** The key is resolved at call time from an environment
  variable *name* or a `.env` file *path* in config. It is never stored in
  repo, config values, caches, reports, logs or exception text.
- **S2 Prompts.** Prompts contain only the package or intelligence fields
  and the question. They never contain environment variables, config,
  paths, the key or HTTP headers. A test asserts the fake transport never
  receives the key value or an injected HTTP header (e.g. an
  `Authorization: Bearer <key>` line). Ordinary words such as "bearer
  bonds" in questions, package text or answers are allowed; a request
  whose content contains the resolved key value is refused before it is
  sent. *(A-2026-12-21-1)*
- **S3 Redaction.**
  - `llm.py` errors carry only the class name, HTTP status and endpoint
    host. The response body is never echoed; this fixes the current
    behaviour of echoing up to 200 characters of it.
  - A logging filter replaces the key value and any `Bearer …` in records.
  - Tests cover each path, using a sentinel key.
  - User-facing messages may be generic but distinct for: a request that
    contains the key, an unsupported URL scheme, and an oversized reply.
    Transport diagnostics stay within the S3 limits above.
    *(A-2026-12-21-1)*
- **S4 Endpoint.** Plain HTTP on the LAN is the default, as configured.
  Recorded risk: anyone on the LAN segment can read prompts (including
  portfolio context for portfolio Q&A) and the bearer key in transit; the
  dashboard Analyst page states that prompts go to the LAN model.
  An `https://` base URL is allowed when the owner configures it
  explicitly, with standard certificate and hostname verification (no
  option to turn them off). Only `http` and `https` are accepted. Server
  and certificate provisioning stay out of scope (§9). *(A-2026-12-21-1)*
- **S5 Outbound.** `llm.py` connects only to the configured base URL, and
  redirects are refused, for both http and https. Proxy environment
  variables are ignored by design, so no proxy is ever used. Replies are
  capped at 2 MiB; a larger reply fails before JSON parsing.
  *(A-2026-12-21-1)*
- **S6 The builder** never reads the key. In the Hermes sandbox, provider
  keys are not passed through, so LLM live checks are owner checks (§7).

---

## §7 Gates (every phase boundary, and before the tag)

| # | Gate | Where |
|---|---|---|
| 1 | Offline suite, no skips (owner_env tests listed in sandbox mode) | sandbox |
| 2 | Network suite incl. new v0.6 network tests | sandbox |
| 3 | `stocklens verify --offline` | sandbox |
| 4 | Integration smoke incl. new routes; timing targets §1.1 | sandbox |
| 5 | v0.8 live acceptance on the owner's ledger | **owner check** (Claude Code, outside the sandbox) |
| 6 | Fixture acceptance + D4 | sandbox |
| 7 | B live acceptance, public symbols (AAPL, NVDA, LUNR, SCHD): invariants, sources, budgets | sandbox (from phase B6) |
| 8 | A/C live acceptance on the LAN LLM: AAPL, LUNR, SCHD, YMAX reports with 0 untraceable numbers shown and ≥ 3 of 4 as `ai` (O1), validator rejection rate logged per report and attempt; portfolio Q&A set; refusal set; live injection cases (§3.8) | **owner check** (needs the key; from phase A6) |

In sandbox mode `run-gates.sh` prints gates 5 and 8 as `OWNER`. The phase
boundary is reached when the sandbox gates pass. Claude Code then runs gates
5 and 8 at the phase review and records them in the progress log.

---

## §8 Phases (one Hermes session each; STOP at every boundary)

Each phase: implement it with its tests, run `scripts/run-gates.sh`, put the
summary in `docs/v06-progress.md`, commit on `v0.6-wip`, then STOP.

| Phase | Deliverable | Done when |
|---|---|---|
| **0** | Owner freezes this contract | marked FROZEN + date |
| **F1** | `llm.py` transport + redaction; `/api/ai` moved onto it | S1–S3, S5 tests (sentinel key never in prompt, log, error or cache); existing AI tests green; no behaviour change besides redaction and the A-2026-12-21-1 changes (ordinary "bearer" text allowed, opt-in https with verification, 2 MiB reply cap, distinct error messages, proxies ignored) |
| **A1** | `citations.package_fields` (+ `intel.` flattening) | every recorded package and recorded snapshot flattens; kinds, units and `pct` scales right on a hand-checked list of 40 fields (A-2026-12-21-2) |
| **A2** | Validator (§3.2) | a table of ≥ 60 synthetic sentences (traced, untraced, mis-rounded, wrong scale, ranges, years, list markers) all classified right |
| **A3** | Data-only fallback renderer | passes the validator for all 4 recorded packages; P1 scan clean |
| **A4** | Report builder: prompt `analyst-v1`, attempt → validate → retry → fallback; DATA block | fake-LLM cases: pass 1st try, pass on retry, fallback after 2 fails, LLM down; ≤ 2 calls; rejected text never returned; injection tests §3.8 pass |
| **A5** | Report cache (E) | key components, daily rebuild, owner refresh, "generated X ago", cap and eviction, nothing secret on disk |
| **A6** | Surfaces: routes, `stocklens analyst`, `#/analyst` (Refresh, "generated X ago"), skill text; gate 8 script `scripts/acceptance_v06_llm.py` | route auth + 422s; view tests (node); D4 phone; gate 8 runs (owner check) with O1 threshold and rejection-rate log |
| **B1** | `xbrl.py` hardened parser | EVIL refused; size limit; facts, contexts and dimensions from SEGCO |
| **B2** | Segments (10-K) | S1–S3 of rev 1 |
| **B3** | Customer concentration (10-K) | C1–C2 of rev 1 |
| **B4** | 10-Q supplement | same-items-only rule; period labels; never overwrites 10-K |
| **B5** | SEC fetch layer + disk cache (Q3) | ≤ 8 calls cold, 0 warm (counting fetch); cap and eviction; network tests on public symbols |
| **B6** | Narrative quotes + wiring into `company_research`; v0.5 None tests replaced (P9); company page panels; gate 7 script | quote rules §3.5; "not disclosed" path; gate 7 PASS |
| **B7** | Peers: owner map, SIC suggestions, owner-only approve CLI, ranks | K1–K2 of rev 1; suggestions never used unapproved; builder cannot run approve (SOUL list + test that it needs an owner flag) |
| **C1** | Q&A engine (`qa.py`): refusal, context selection, DATA block, validator, fallback | refusal table (≥ 30 advice phrasings refused, ≥ 30 descriptive ones allowed); fake-LLM paths; portfolio scope uses the fixture intelligence payload; injection tests §3.8 pass, incl. a question that tries to unlock advice via a text field |
| **C2** | Q&A surfaces: `/api/qa`, `stocklens ask`, panels on `#/analyst` and `#/intel`; gate 8 extended | route tests; view tests; gate 8 Q&A + refusal sets (owner check) |
| **D1** | `docs/reviews/company-v1-review.md` (7 symbols, O2) | every listed weakness with evidence and a proposed v2 rule; bank and REIT fit discussed; then **STOP for owner amendment** |
| **D2** | `company-v2` behind the flag, side by side | v1 byte-identical snapshot; v2 exactly as amended; diff reasons shown |
| **G1** | Docs, README, SKILL, CHANGELOG (Unreleased); full gates | all gates incl. owner checks 5 and 8 |
| **R1** | Independent review (Q5) + fixes with regression tests | 0 open major/significant findings; gates re-run |
| — | Owner release 0.9.0 | owner only |

The phase order is fixed: F1 → A1–A6 → B1–B7 → C1–C2 → D1–D2 → G1 → R1.
Q&A follows A because it reuses the validator and fallback.

---

## §9 Out of scope (recorded)

- Provisioning TLS for the LLM endpoint (server or certificates). Opt-in
  https to an endpoint that already has it is allowed (S4, A-2026-12-21-1).
- Parsing narrative text for numbers.
- Multi-dimension XBRL tables.
- Segment profit, assets and capex.
- Automatic use of unapproved peers.
- Streaming LLM output.
- Charts for the new panels.
- Q&A conversation memory: each question stands alone.
- Changing company-v1.

## §10 Amendments

### A-2026-12-21-1 — F1 review (approved by the owner 2026-12-21)

- **S2:** bans the actual key value and injected HTTP headers in requests,
  not ordinary words such as "bearer bonds" in questions or answers.
- **S3:** log redaction is unchanged. Distinct, generic user messages are
  allowed for key-bearing requests, unsupported schemes and oversized
  replies.
- **S4, §9:** https is allowed when explicitly configured, with certificate
  and hostname checks. http stays the default. No server or certificate
  provisioning.
- **S5:** redirects are refused on both schemes. 2 MiB reply cap. Proxy
  environment variables are ignored by design.
- **§8 F1:** these changes are allowed exceptions to "no behaviour change
  besides redaction".
- **Why:** the F1 review found that the literal-`Bearer` ban rejected
  ordinary financial language, that TLS was impossible to enable, and that
  replies were unbounded.

### A-2026-12-21-2 — A1 recorded snapshots and pct scale (approved by the owner 2026-12-21)

- **§4:** recorded snapshots of the real public AAPL, LUNR, SCHD and YMAX
  company packages are added as A1 evidence. The synthetic v0.5 fixture
  packages stay.
- **§3.1:** each `pct` field carries an explicit `scale`, `fraction` or
  `percentage_points`. The existing kinds are unchanged.
- **§3.2:** the scaling rule follows the `pct` scale (consequential: "compared
  as written" cannot hold for a `fraction` scale).
- **§8 A1:** the snapshots must flatten too, and the hand checks cover scales.
- **Not adopted** from the builder's proposal: replacing the synthetic
  packages, a new `score` kind, redefining `ratio`, and the other field rules
  it listed.
- **Why:** the owner's A1 approval asked for real-package evidence and an
  explicit percentage scale; the frozen §3.1 and §4 could not represent
  either.

### A-2026-12-21-3 — percentages are always pct (approved by the owner 2026-12-21)

- **§3.1:** a percentage measure is always kind `pct`, with scale `fraction`
  or `percentage_points` as stored. Kind `ratio` covers only non-percentage
  ratios (current ratio, debt/equity, P/E, coverage multiples).
- **§3.2:** unchanged. The `pct` scaling rule of A-2026-12-21-2 stands; the
  `ratio`-with-`%` rule is kept.
- **Why:** after A-2026-12-21-2 a percentage stored as a fraction fitted
  both `pct` (scale `fraction`) and `ratio` ("a fraction"); A1's hand checks
  need one answer.

### A-2026-12-21-4 — unknown statement labels are skipped (approved by the owner 2026-12-21)

- **§3.1:** a numeric value under an unknown financial-statement line-item
  label is skipped as uncitable. Every other unknown numeric family still
  raises an error.
- **Editorial:** the A-2026-12-21-3 paragraph is moved below the field list
  it had split; its wording is unchanged.
- **Why:** statement labels are provider-defined and vary by company. In the
  A1 re-review, live packages for MSFT, NVDA, JPM, O and XOM raised on 51
  unregistered labels (one of them a share count, so a blanket `money` kind
  would be wrong).

### A-2026-12-21-5 — A2 numeric claims in prose (approved by the owner 2026-12-21)

- **§3.2:** new point 3a (direction words within three words or up to a
  clause boundary; no rounding a nonzero field to zero, and at least two
  significant digits unless exact; either adjacent value at an exact
  midpoint; identifier exemptions; percent, basis-point and multiple unit
  forms; number words above one and multiplicative words need citations).
  Points 2 and 3 refer to it; the ticker exemption is limited to known
  ticker symbols.
- **Why:** a correct magnitude can hide a reversed direction or a material
  rounding error. Common financial labels are not claims, but alternate
  units and spelled-out quantities can carry claims a digit-only scan misses.
- The A2 test plan (128 sentences) is recorded with the proposal in
  `docs/v06-progress.md`.

### A-2026-12-21-6 — A2 review: levels, cues and accepted forms (approved by the owner 2026-12-21)

- **§3.2 3a.1:** a direction word followed by `to`/`from` describes a level
  and gets no sign check; decline cues `burned`, `burn`, `outflow`,
  `net sellers`, `shortfall` added (`deficit` was already listed).
- **§3.2 3a.7 (new):** accepted forms: markdown emphasis, `bn`/`mn`,
  accounting parentheses, full-width digits and `％`, `pp`/`percentage
  points`, full dates matching cited periods, plural form identifiers,
  `out of 100`, method identifiers, half-year periods.
- **§3.2 3a.8 (new):** `zero`, `quadrupled`, `tenfold`, `dozen` and similar
  words need citations.
- **§3.2 3a.9 (new):** citation brackets may contain only a valid field path.
- **Why:** the A2 review found that common, correct analyst wording ("debt
  fell to $80.1 billion") was rejected, while uncited number words and free
  text inside citation brackets passed.
- The reviewer's regression set is in `tests/review/a2/`.

### A-2026-12-21-7 — typographic equivalents and "-ly" adverbs (approved by the owner 2026-12-21)

- **§3.2 3a.10 (new):** non-breaking/thin spaces and the non-breaking hyphen
  are treated as their ordinary equivalents everywhere, including `10‑K`.
- **§3.2 3a.1:** one `-ly` adverb may sit between a direction word and
  `to`/`from`. The normal sign comparison still applies.
- **Why:** LLM output often contains these characters, and "fell sharply to"
  describes a level just as "fell to" does.

### A-2026-12-21-8 — A2 re-review decisions (approved by the owner 2026-12-21)

- **§3.2 3a.11 (new):** the rules for the 8 cases the review set had left
  undecided; where list markers are exempt; full-width `．`; units,
  magnitudes and currencies after a citation; noun cues; further number
  words; tickers that are also currency codes; the known limit on years.
- **§3.2 point 2** refers to 3a.11 for list markers.
- **§3.2 3a.7:** the exempt method identifiers are `company-vN` and `etf-vN`.
- **Why:** the re-review of 1790b1b found no false accepts in 81 wrong
  sentences, but common correct forms were rejected (`etf-v1`, ranges with
  two citations, `COP 4.6%`, lists after a heading), and a unit placed after
  a citation was not checked.

## §11 Decisions log

- 2026-12-21 rev 2: Q1–Q6 (§0.2).
- 2026-12-21 rev 3: O1–O4 (§0.2); contract FROZEN.
- 2026-12-21 A-2026-12-21-1 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-2 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-3 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-4 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-5 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-6 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-7 approved by the owner (§10).
- 2026-12-21 A-2026-12-21-8 approved by the owner (§10).
