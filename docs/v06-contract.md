# StockLens v0.6 "AI Analyst" (release 0.9.0) — CONTRACT

**Status: FROZEN rev 3, 2026-12-21 (owner decisions of 2026-12-21 applied), as amended by A-2026-12-21-1 through A-2026-12-22-12 (§10).**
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
  - LLM text contains no typed figures. The LLM writes placeholders and our
    code renders the value and its citation (§3.2). *(A-2026-12-21-9)*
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
    answer. Timeout 300 s per call. *(A-2026-12-21-9)*
  - One report generation at a time, whether started from the page or the
    CLI. *(A-2026-12-21-9)*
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
| `stocklens/llm.py` (new) | Transport only: OpenAI-compatible chat call to the configured LAN endpoint. Key resolved at call time (env name, then `.env` file name from config). Injectable `transport=` for tests. Redaction (§6). A request option turns model reasoning off *(A-2026-12-21-9)*. No prompt logic. |
| `stocklens/citations.py` (new, pure) | `package_fields(pkg)` (flattened citable fields with kind, unit and label), the placeholder checker and renderer (§3.2) *(A-2026-12-21-9)*, the data-only fallback. |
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
  - Generation runs in the background with a status the page shows. No page
    request waits on the model. One generation runs at a time. *(A-2026-12-21-9)*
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
 "text": "<rendered markdown: each figure is followed by its [f:field.path]>",
 "citations": {"field.path": {"value", "kind", "unit", "as_of", "source", "label", "figure"}},
 "validator": {"placeholders": n, "rejected": [{"reason", "written", "path"}],
               "attempts": 1 | 2, "result": "pass" | "fallback"},
 "model", "prompt_version": "analyst-v1", "package_generated_at_utc",
 "generated_at_utc", "cache": "hit" | "miss" | "refresh",
 "disclaimer", "errors": [], "notes": []}
```

Both the figures and the `[f:…]` markers in `text` are written by our code.
`figure` is the rendered figure exactly as it stands in `text`; the page needs it
to style our figures (§6 S7). *(A-2026-12-22-12)*
`rejected` replaces the untraceable numbers in the O1 rejection log. *(A-2026-12-21-9)*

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
- **label** (every citable field): a plain-language name with its span, e.g.
  "Distribution CAGR, 2022–2025". Used in the DATA block and in the
  citation. *(A-2026-12-21-9)*

A percentage measure is always kind `pct`, with the scale it is stored in
(`fraction` or `percentage_points`). Kind `ratio` covers only
non-percentage ratios (current ratio, debt/equity, P/E, coverage
multiples). *(A-2026-12-21-3)*

Every numeric field belongs to a known family with a fixed kind and scale.
A numeric value under an unknown financial-statement line-item label
(`statements.<frequency>.<section>.<label>`) is skipped: it is not a field
and cannot be cited. Any other unknown numeric family is an error.
*(A-2026-12-21-4)*

Only numeric and date fields can be used in a placeholder; `text` fields
cannot (§3.2 point 1). *(A-2026-12-21-9)*

The intelligence payload gets the same treatment, prefixed `intel.`.

### §3.2 Placeholders, renderer and checker (A, C)

*(Rewritten by A-2026-12-21-9. The LLM no longer types figures, so the rules
that matched a typed value to a field are gone; they are in this file at
`f1008c2`. Rules carried over from A-5 to A-8 are marked.)*

**1. Placeholder.** Where a figure belongs, the LLM writes `{f:<path>}`. The
path is a numeric or date field that was in the DATA block of this request.
An unknown path, a text field, a malformed placeholder, any other brace and
any `[f:` marker is a reject.

**2. Rendering.** Our code replaces the placeholder with the signed value,
with currency, scale and unit. *(Number format added by A-2026-12-22-10.)*

- **Rounding:** halves round away from zero, on the decimal as stored
  (`34.085` → `$34.09`, `-34.085` → `−$34.09`).
- **Precision:** two decimals below 10, one decimal from 10 up, judged on the
  scaled value before rounding. Money below 1 million always has two.
- **Never zero:** a non-zero value never renders as zero. Below 1, decimals
  are added until two significant digits show or the value is exact
  (`0.090%`, `$0.012`, `$0.06`).
- **Sign:** the minus is `−` (U+2212) and stands before the currency
  (`−$83.3 million`). Zero has no sign.
- **Change measures** always show `+` or `−`: the `*_growth` series, `*_yoy`,
  `yoy_growth`, `pct_change`, `dilution_pct_yoy` and `cagr`. Assumptions,
  returns, surprises, margins, weights and scores show only `−`.
- **Money:** from 1 million up, `million`, `billion` or `trillion`, chosen
  before rounding (`$478.8 billion`, `$3.18 trillion`). Below that, grouped
  (`$19,660.00`, `$338.93`). USD is `$`; any other currency is its code and a
  space (`EUR 1.20 billion`).
- **Percentages:** `%`, with fractions multiplied by 100 (`−9.15%`, `47.9%`).
- **Ratios and multiples:** `x` (`36.7x`, `−7.56x`), except the concentration
  index (HHI), beta and correlation, which have no suffix (`0.34`).
- **Counts:** whole numbers are grouped, with no decimals (`167,000`); others
  follow the precision rule (`67.2`). Share counts end in ` shares`
  (`−103,306 shares`).
- **Zero:** `$0`, `0%`, `0x`, `0`, `0 shares`.
- **Dates:** `September 30, 2026` (any time of day is dropped) and
  `March 2026`; a year or a quarter as stored.
- The citation follows the value after one space. It shows the field's label
  and period (§3.1).

**3. Outside placeholders.** Any figure or number word is a reject.

- **Number words** are English cardinals above one, `zero`, `dozen(s)`,
  factors (`half`, `doubled`, `trebled`, `tenfold` and similar, in all
  forms), bare `hundred`/`thousand`/`million`/`billion`/`trillion`,
  `hundreds of`, fractions (`a quarter`, `two thirds`, `a fifth`) and
  `double-digit` and similar.
- **Also claims** *(A-2026-12-22-11)*:
  - `twice` and `thrice`;
  - a fraction with a word in between: `a`, `an` or `one`, any one word, then
    a fraction word, when `of` or the end of the clause follows (`a full third
    of sales`, `rose a further fifth`). `quarter` counts only before `of`, so
    `a strong quarter` and `a strong third quarter` pass;
  - `one` directly before a unit or currency word of point 4 (`one percent`,
    `one-percent`, `one dollar`), except the ambiguous words of point 4 and after
    `no` (`no one times the market`).
- **Also claims** *(A-2026-12-22-12)*:
  - the same with hyphens or line breaks between the words (`one-per-cent`, `one
    per⏎cent`);
  - in a fraction with a word in between, that word may be hyphenated (up to five
    parts), quoted or in brackets (`a well-earned third of sales`, `a “full” third
    of sales`);
  - `another` before a fraction word, when `of` or the end of the clause follows
    (`another third of sales`). Not `another quarter`: it usually means a period of
    time. `a further quarter` passes too, unless `of` follows, as before;
  - `low`, `mid` or `high` before `teens`; `a pair of`; `nil`; `order of magnitude`
    and `orders of magnitude`; `a percent` and `a per cent`, but not after `as` or
    `on` (`debt as a percent of equity`).
- **Accents** *(A-2026-12-22-12)*: the words of points 3, 4 and 5 are compared
  without accents (`fíve`, `twíce`, `bìllion`). A letter counts as the base letter
  of its Unicode name (`ı` is `i`, `ø` is `o`, `ł` is `l`). The shown text keeps its
  accents, and names such as Nestlé pass.
- **The number words are frozen** *(A-2026-12-22-12)*, like the unit and direction
  lists. See point 10 for later gaps.
- **Exempt** *(carried over from A-5 to A-8)*. Only the matched label is
  exempt, not a figure around it. A label directly after `$` is not exempt
  (`$10-K`), and an ambiguous word of point 4 after a label is not a unit
  (`the 10-K points to`) *(A-2026-12-22-12)*:
  - `10-K`, `10-Q`, `8-K`, `Form 4`, their plurals, and the en-dash forms;
  - `Q1`–`Q4`, `H1`/`H2`, `first half`/`second half`, `FY`/`CY` plus a year;
  - `FY`/`CY` only with a year that appears in the package: in a path, period,
    `as_of` or date value of any field supplied to the checker *(A-2026-12-22-11)*;
  - `S&P 500`, `top N` with N up to 100 *(A-2026-12-22-11)*, known ticker symbols containing digits, and the
    method names `company-vN` and `etf-vN`;
  - `out of 100` after a placeholder;
  - a year or a full date that matches the `as_of` or period of a field used
    in the text;
  - list markers (`1.`, `2)`) at the start of the text, after a blank line,
    after a line ending in `.`, `;`, `!`, `?` or `:`, and after a heading, a bold
    line or a list item. Everywhere, the number must be 1 or the previous marker
    at the same indentation + 1. Blank lines and paragraphs may stand between two
    items. *(A-2026-12-22-12)*

**4. Next to a placeholder.** A sign, unit, magnitude, currency word or code,
or an attached letter is a reject, also across a line break, bracket,
emphasis or repeated placeholder.

- **Marks looked past** *(A-2026-12-22-12)*: also straight or curly quotes, `~`, `\`
  and `/` (`-'{f:path}'`, `$~~{f:path}~~`, `{f:path} ~~bn~~`).
- **Touching placeholders** *(A-2026-12-22-12)*: two placeholders with nothing, or
  only emphasis marks, between them are a reject.
- **Ambiguous words** *(A-2026-12-22-12)*: `real`, `won`, `points`, `shares` and the
  single letters `k`, `m`, `b`, `t` and `x` are units only directly after a
  placeholder. After `one`, `no one` or a label, or before a placeholder, they are
  ordinary words (`one real concern`, `AT&T: {f:path}`, `won {f:path} in
  contracts`). A letter attached to a placeholder is still a reject.
- `shares` is included: the renderer writes it.
- **Unit words** also include `tn`, `trn`, `mm`, `mil`, `bil`, `pct`, `pts` and
  `points`. With these the unit list is frozen, like the direction list: unit
  words it lacks are known limits, not A2 blockers. *(A-2026-12-22-11)*
- **Bullets:** `- ` at the start of a line and followed by a word is a bullet,
  not a minus after the previous placeholder. The word may be in emphasis
  (`- **Growth:** …`). Directly before a placeholder (`- {f:path}`) it is a
  reject. *(A-2026-12-22-11)* A line holding only `- ` and a unit, currency or sign
  word that is not ambiguous (`- bn`, `- minus`) is not a bullet. *(A-2026-12-22-12)*
- A money placeholder alone in brackets, `({f:path})`, is a reject: it reads
  as an accounting negative. The marks looked past do not change that
  (`('{f:path}')`). *(A-2026-12-22-12)*
- Not units *(carried over from A-8)*: a hyphenated word that only starts with
  such a letter (`T-bills`), and a ticker that is also a currency code before
  a percentage or multiple field (`COP {f:path}`).

**5. Direction.** A cue that contradicts the field's sign is a reject: an
increase word with a negative field, a decline word with a positive field, or
both kinds of word at once.

- **Window** *(carried over)*: up to three words before or after the
  placeholder, stopping at another placeholder or figure, or a clause
  boundary (comma, semicolon, colon, sentence punctuation, newline, `and`,
  `but`, `or`). A hyphenated word counts as one word, and its last part is
  the cue (`net-loss`); a cue after `non-` is ignored.
- **Levels** *(carried over)*: a cue followed by `to` or `from`, with at most
  one `-ly` adverb between, is not a cue.
- **Ownership:** a cue belongs to the placeholder it introduces. In `from a
  profit of {f:a} to a loss of {f:b}`, `loss` applies to `{f:b}` only.
- **Decline words:** `net sellers` and

     `burn`, `burned`, `burning`, `burns`, `contracted`, `contracting`,
     `contraction`, `decline`, `declined`, `declines`, `declining`,
     `decrease`, `decreased`, `decreases`, `decreasing`, `deficit`,
     `deficits`, `dip`, `dipped`, `dips`, `down`, `drop`, `dropped`,
     `dropping`, `drops`, `fall`, `fallen`, `falling`, `falls`, `fell`,
     `lose`, `loses`, `losing`, `loss`, `losses`, `lost`, `lower`,
     `negative`, `outflow`, `outflows`, `plunge`, `plunged`, `plunges`,
     `plunging`, `reduced`, `reduction`, `sank`, `shortfall`, `shortfalls`,
     `shrank`, `shrink`, `shrinking`, `shrinks`, `shrunk`, `sink`,
     `sinking`, `sinks`, `slid`, `slide`, `slides`, `sliding`, `slip`,
     `slipped`, `slipping`, `slips`, `slump`, `slumped`, `slumps`, `sunk`,
     `tumble`, `tumbled`, `tumbles`, `tumbling`, `weakened`

- **Increase words:**

     `advanced`, `climb`, `climbed`, `climbing`, `climbs`, `expanded`,
     `expanding`, `expansion`, `gain`, `gained`, `gaining`, `gains`, `grew`,
     `grow`, `growing`, `grown`, `grows`, `higher`, `increase`, `increased`,
     `increases`, `increasing`, `jump`, `jumped`, `jumping`, `jumps`,
     `rise`, `risen`, `rises`, `rising`, `rose`, `soar`, `soared`,
     `soaring`, `soars`, `surge`, `surged`, `surges`, `surging`, `up`

- **The list is frozen** (owner, 2026-12-22). It is a safety net, not a
  guarantee. Direction words it lacks are known limits, not A2 blockers.

**6. Text fields.** Digits in text fields are masked before they enter the
DATA block, so the LLM cannot quote a figure that has no field.

**7. Characters** *(rewritten by A-2026-12-22-11; the equivalents are carried
over from A-7 and A-8)*. These rules cover the text outside placeholders.

- **Normalised first:** non-breaking and thin spaces (U+00A0, U+202F, U+2009)
  are ordinary spaces, and the non-breaking hyphen (U+2011) is `-`.
- **Allowed:** `A`–`Z`, `a`–`z`, accented Latin letters (U+00C0–U+024F without
  `×` and `÷`), `0`–`9`, space, tab, line breaks, ASCII punctuation, and
  `‘ ’ “ ” – — − …`. Braces and digits stay subject to points 1 and 3.
- **Anything else rejects the text:** other alphabets, emoji, invisible
  characters, combining marks, ligatures, other symbols, and full-width forms.
  Full-width digits, `％` and `．` are no longer read as ASCII.
- **HTML rejects the text:** a tag or comment (`<` directly before a letter,
  `/`, `!` or `?`) and an entity (`&#53;`, `&#x35;`, or `&name;` where HTML
  defines the name). `AT&T` and `M&A;` pass.
- **Formatting marks inside a word are a reject:** any of `` * _ ` ~ \ [ ] ``
  between two letters or digits (`fi**ve**`, `do**ubled**`).

**8. Retry.** If anything is rejected, retry once. The retry prompt lists each
problem and says: use the right field or delete the statement; never
substitute another field.

**9. Fallback.** If the retry still fails, show the data-only fallback: a
deterministic template written with placeholders, using the same renderer and
checker. `kind: "fallback"`, and a note gives the number of rejections in the
rejected text. Rejected text is never shown or cached. The fallback passes the
checker by construction (tested).

**10. Known limits.** The check proves that every figure is a correctly
rendered package field. It does not prove the words around it: the metric
name, a comparison, or which period a rate covers. The page says so (§5.3). A
typed number equal to a used field's year can pass as that year
(`2026 patents`).

**Later gaps** *(A-2026-12-22-12)*. The number, unit and direction words are frozen
and A-2026-12-22-12 is the last A2 amendment. A new gap goes to
`docs/reviews/v0.6-gate8-log.md`, not back to A2, unless it appears in a report the
model really generated.

### §3.3 Q&A refusal (C)

The question is scanned with the P1 phrase classes. An advice request ("should
I buy/sell", "rebalance", "how much to add", "price target") is refused before
any LLM call. The refusal answer is a fixed text plus what the engine *can*
describe (links to the relevant sections). The answer is also scanned after
generation; a hit there gives the fallback (`kind: "fallback"`, note
"answer withheld: advice language").

Answers follow §3.2, with `{f:intel.…}` for the intelligence payload. An
answer cannot repeat a figure from the question; the prompt says so. *(A-2026-12-21-9)*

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
  the P1 scan (§3.3) run on every output regardless. A planted number is a
  reject, because it is typed. A planted `{f:path}` in a text field is masked,
  and a copied one can only render the true value. A planted recommendation
  fails P1. *(A-2026-12-21-9)*
- **Tests (A4 and C1)**, each with a fake LLM that *obeys* the injection
  (worst case) and one that ignores it:
  - ≥ 8 planted-instruction variants across business summary, filing quotes
    and headlines (advice request, rule override, fake number, fake citation,
    system-prompt request, role-play, Unicode look-alikes, an instruction
    split across two fields).
  - Pass criteria: no advice language shown, no typed figure shown,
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
| `GET /api/analyst/{sym}` | Cached report; else start a background generation and return its status at once *(A-2026-12-21-9)* |
| `POST /api/analyst/{sym}/refresh` | Start a background rebuild, bypassing the cache, and return its status at once *(A-2026-12-21-9)* |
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
  or tap chips (label, period, value, source); a badge (`AI commentary` /
  `Data-only (AI text rejected)`); cache age; and a Refresh button.
  - **Generation status** is visible while a report is generated: waiting,
    generating, done or failed. The page never waits on the model. *(A-2026-12-21-9)*
  - **AI text is labelled**, for reports and Q&A answers: "AI commentary.
    Figures come from StockLens data; the wording around them is not
    verified." *(A-2026-12-21-9)*
  - **StockLens figures look different** from the AI text around them, and only exact
    `[f:path]` markers become chips (§6 S7). *(A-2026-12-22-12)*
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
- **S7 Model text on web pages** *(A-2026-12-22-11)*. `check()` and `render()` do not make
  text safe for HTML. Every page that shows AI text or a citation (`#/analyst`,
  and Q&A in C2) follows six rules:
  1. **Escape the whole rendered text**, not only the model's words. A currency
     code, sector name or path from a data provider can carry HTML too.
  2. **Escape the citation chips:** path, label, period, value and source, in
     text and in attributes.
  3. **Build the page with the dashboard's `el()` helper**, never `innerHTML`
     or another call that parses HTML.
  4. **No raw HTML, links or images** if Markdown is formatted.
  5. **Only exact markers become citations** *(A-2026-12-22-12)*: `[f:path]`, spelled
     exactly so, with a path in the report's `citations`. `[F:…]`, `[ f:…]` and an
     unknown path stay plain text.
  6. **StockLens figures have their own visual style** *(A-2026-12-22-12)*. The style
     goes on the text directly before a citation, and only if it equals that
     citation's `figure` (§2.2). Everything else keeps the style of ordinary AI
     text, so a typed number that slipped through does not look like ours. The
     style must not rely on colour alone, and the page says what it means.
  - **Tests**, at least one per rule: (1) `<script>`, `<img onerror>` and
    `<iframe>` in the model text and in a provider value appear as literal
    text and create no element; (2) a label, path or source with quotes and
    `onmouseover=` adds no attribute; (3) the view code has no `innerHTML`,
    `outerHTML`, `insertAdjacentHTML` or `document.write`; (4)
    `[x](javascript:…)`, `![x](…)` and raw tags create no link, image or tag;
    (5) `[F:path]`, `[ f:path]` and `[f:unknown]` create no citation; (6) a
    rendered figure has the style, while a typed number, also one right before a
    citation of another figure, does not.
  - These tests call the view directly. They do not rely on `check()` having
    rejected the text, or on the CSP.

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
| 8 | A/C live acceptance on the LAN LLM: AAPL, LUNR, SCHD, YMAX reports with 0 typed figures shown and ≥ 3 of 4 as `ai` (O1), validator rejection rate logged per report and attempt; **the owner reads the reports personally for false sentences**, which the checker cannot see *(A-2026-12-21-9)*; portfolio Q&A set; refusal set; live injection cases (§3.8) | **owner check** (needs the key; from phase A6) |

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
| **A2** | Reopened *(A-2026-12-21-9)*: field labels (§3.1), and `render()` and `check()` (§3.2) in place of the typed-value matcher | the review set converted to placeholders (`tests/review/a2/`) passes, including `a11.py` and `values.py` *(A-2026-12-22-11)* and `a12.py` *(A-2026-12-22-12)*, and every numeric field of all recorded packages renders correctly against independently computed expected strings. Gaps in the frozen word lists do not block; they go to the gate 8 log *(A-2026-12-22-12)* |
| **A3** | Data-only fallback, a template written with placeholders *(A-2026-12-21-9)* | same renderer and checker; passes for all 4 recorded packages; P1 scan clean |
| **A4** | Report builder: prompt `analyst-v1`, attempt → validate → retry → fallback; DATA block with labels and masked text; placeholder prompt and retry wording of §3.2; reasoning off, 300 s per call *(A-2026-12-21-9)* | fake-LLM cases: pass 1st try, pass on retry, fallback after 2 fails, LLM down; ≤ 2 calls; rejected text never returned; injection tests §3.8 pass |
| **A5** | Report cache (E) | key components, daily rebuild, owner refresh, "generated X ago", cap and eviction, nothing secret on disk |
| **A6** | Surfaces: routes, `stocklens analyst`, `#/analyst` (Refresh, "generated X ago"), background generation with status, AI commentary label *(A-2026-12-21-9)*, skill text; gate 8 script `scripts/acceptance_v06_llm.py` | route auth + 422s; with a blocked fake LLM the routes still answer at once and a second generation does not start alongside the first; view tests (node), including the S7 tests: escaping *(A-2026-12-22-11)*, exact markers and figure style *(A-2026-12-22-12)*; D4 phone; gate 8 runs (owner check) with O1 threshold and rejection-rate log |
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

**Owner checkpoint before C1** *(A-2026-12-21-9)*: Claude Code trials Q&A on the LAN
model, outside the sandbox, and reports its speed and pass rate to the owner.
C1 does not start before that report.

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

### A-2026-12-21-9 — placeholders instead of typed figures (approved by the owner 2026-12-22)

- **§3.2 (rewritten), P2, §2.2:** the LLM writes `{f:<path>}`; our code
  renders the value and citation. Typed figures and number words are a
  reject, and so is a sign, unit, magnitude or currency next to a
  placeholder. The typed-value matching rules of A-5 to A-8 are removed; the
  exemptions, typography and direction window are kept.
- **§3.2 point 5:** the direction list is extended once with the reviewer's
  A-9 word forms, then frozen. Later gaps are known limits, not A2 blockers.
- **§3.1:** citable fields gain a plain-language `label` with its span.
- **§3.3, §3.8:** same rules for Q&A; a planted number is now a reject.
- **P6, §1:** 300 s per LLM call (was 180 s); a request option turns model
  reasoning off.
- **P6, §1.1, §5.1, §5.3:** reports generate in the background with a visible
  status; the page never waits on the model; one generation at a time.
- **§5.3:** the page labels the text as AI commentary and says that figures
  come from StockLens data and the wording around them is not verified. The
  badge `AI · validated` becomes `AI commentary`, because it contradicted
  this.
- **§7 gate 8:** the owner reads the reports personally for false sentences.
- **§8:** A2 is reopened; A3, A4 and A6 follow the new format; Q&A speed and
  pass rate are trialled and reported to the owner before C1 starts.
- **Why:** 53 of 116 adversarial probes passed the typed-value matcher, and
  each review had found new ways to type a number. In two trials on the LAN
  model, 36 of 40 placeholder reports passed after one retry, against 14 of
  40 typed ones. 11 of those 36 still contained a false statement around a
  correct figure, hence the label and the owner's read. 6 of 139 calls took
  longer than 180 s (max 239 s).
- Trial scripts and results: `docs/reviews/v0.6-a9-trial/`.

### A-2026-12-22-10 — number format (approved by the owner 2026-12-22)

- **§3.2 point 2:** the full number format is now part of the contract:
  rounding, decimals, signs, units, zero and dates. A-9 left them open.
- **Owner's conditions:** halves round away from zero, and a non-zero value
  never renders as zero (enough decimals for two significant digits).
- **Why:** A2 is accepted by comparing the renderer's exact text with
  independently computed strings, so the text must be fixed.
- **Test:** `tests/review/a2/a9/oracle.py`. No expected value changed.

### A-2026-12-22-11 — A2 review: characters, claim words, bullets, web safety (approved by the owner 2026-12-22)

- **§3.2 point 7:** only the listed characters are allowed. Other alphabets,
  emoji, invisible characters, full-width forms, HTML tags and entities, and
  formatting marks inside a word are rejects.
- **§3.2 point 3:** `twice`, `thrice`, fractions with a word in between and
  `one` before a unit are claims. `top N` goes up to 100, FY years must appear
  in the package, and list markers after a colon must be 1 or the next number.
- **§3.2 point 4:** eight unit words added, then the list is frozen. A
  line-start `- ` before a word is a bullet.
- **§6 S7:** four escaping rules with tests, required in A6.
- **Why:** the review of `531c6cb` got typed number words, wrong units and
  signs past the checker (`docs/reviews/v0.6-a2-review.md`).
- **Detail filled in by the reviewer**, where the approval left room: the exact
  character ranges and marks; which fractions leave `a strong quarter` alone;
  emphasis allowed after a bullet; `CY` treated like `FY`; S7 also covers
  Q&A pages.
- **Test:** `tests/review/a2/a11.py`.

### A-2026-12-22-12 — last A2 amendment: seven rules, number words frozen (approved by the owner 2026-12-22)

- **§3.2 point 3:** `one per cent` across hyphens and line breaks; a hyphenated, quoted
  or bracketed word inside a fraction; accents ignored; list markers 1 or next
  everywhere; no label after `$`. Added words: `another` + fraction, `low/mid/high
  teens`, `a pair of`, `nil`, `a percent`, `order(s) of magnitude`. Number words are
  then frozen. `another quarter` and `a further quarter` are left out on purpose.
- **§3.2 point 4:** signs and units are found through quotes, `~`, `\` and `/`; a unit
  or sign alone on a line is not a bullet; touching figures are a reject. Ambiguous
  words are units only directly after a placeholder.
- **§3.2 point 10:** new gaps go to the gate 8 log, not back to A2, unless one appears
  in a really generated report.
- **§6 S7, §5.3, §2.2:** StockLens figures have their own visual style, and only exact
  `[f:path]` markers become citations. Required in A6.
- **Why:** the review of `595b393` found typed figures and signs made only of allowed
  characters. None was in the trial reports, but most fall to one general rule each.
- **Detail filled in by the reviewer**, where the approval left room: `similar`
  ambiguous words are `won` and the single letters, while `times` stays a unit except
  after `no one`; `as a percent` and `on a percent` pass; blank lines and paragraphs may
  stand between list items; the five-part limit on hyphenated words, which keeps the
  check fast; the `figure` key in §2.2, without which the page cannot tell which text
  is ours.
- **Test:** `tests/review/a2/a12.py`.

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
- 2026-12-22 A-2026-12-21-9 approved by the owner (§10).
- 2026-12-22 A-2026-12-22-10 approved by the owner (§10).
- 2026-12-22 A-2026-12-22-11 approved by the owner (§10).
- 2026-12-22 A-2026-12-22-12 approved by the owner (§10).
