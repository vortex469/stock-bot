# v0.6 Company Structure from Primary Filings — build progress

Contract: `docs/v06-contract.md` (**FROZEN rev 3, 2026-12-21**, amendments A-2026-12-21-1 through A-2026-12-22-12). Release: 0.9.0 "AI Analyst". Branch `v0.6-wip`,
worktree `~/stock-analyst-v06` (own venv; `~/stock-analyst` stays on `main`
for the live dashboard). Builder: Hermes profile `stocklens` (bubblewrap
sandbox, SOUL.md rules). Gates: `scripts/run-gates.sh`; gate 5 (owner ledger)
is run by Claude Code outside the sandbox at each phase review.

## Status

| Phase | State |
|---|---|
| 0 Contract freeze (owner) | FROZEN rev 3, 2026-12-21; base v0.8.6 |
| F1 LLM transport + redaction | APPROVED — reviewer found no major/significant issues; owner checks 1b and 5 passed (5: 26/26, ledger unchanged) |
| A1 Citation fields and labels | APPROVED — reviewer cleared the label fixes in `9516ac9`; owner checks 1b and 5 passed at `595b393` (5: 26/26, ledger unchanged) |
| A2 Placeholder checker and renderer | APPROVED — reviewer clear at `2b32a6e` after A-12; owner checks 1b and 5 passed |

## F1 — 2026-12-21

Moved `/api/ai/chat` onto `stocklens/llm.py`. The direct HTTP adapter resolves
credentials per call, bypasses ambient proxies, refuses redirects and keeps
error bodies and raw exceptions out of diagnostics. No LLM cache writes.

Focused tests: 41 passed. Scripted transport and dashboard tests cover the
prompt, response, logs, errors and isolated output directories. Throwaway
127.0.0.1 servers exercised the real adapter: key rotation, redirects (301,
302, 303, 307, 308), sentinel-bearing HTTP errors, invalid JSON, timeout and
wire debug suppression. No live model or owner ledger used.

`scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## F1 review fixes — 2026-12-21 (A-2026-12-21-1)

Based on local approval commit `b7021f6`; the remote host did not resolve
during the fast-forward-only pull. Awaiting owner re-review.

1. The authenticated chat route accepts “What are bearer bonds?”; the
   transport still blocks the resolved key and injected authorization headers.
2. Redaction covers root and application handlers, including unrelated and
   non-propagating loggers. Tests check both during and after a call.
3. HTTP remains the default. Explicit HTTPS verifies certificates and hostnames.
   Loopback tests cover trusted, untrusted and wrong-host certificates and
   all five redirect codes on both schemes. Proxy variables are ignored by
   design: S5 permits connections only to the configured endpoint.
4. Both adapters accept exactly 2 MiB and reject one byte more before JSON parsing.
5. The dashboard API distinguishes key-bearing requests, unsupported schemes
   and oversized replies without exposing credentials or endpoint details.

Focused tests: 59 passed. Offline: 1208 passed. Network: 47 passed.
`scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## F1 review fixes, re-check — 2026-12-21 (Claude Code, outside the sandbox)

Pull: `git fetch origin` failed (deploy key needs the owner's agent), and the
remote has no `v0.6-wip`. The local branch is the latest. Fixes 1–5
(`d31bae2`..`da7a50e`) were checked against the review instructions:

1. Bearer text: OK. Only the key value and injected `Authorization:` headers
   are refused. `tests/test_llm.py` contamination/bad-response cases were
   updated (old line 175), and `test_ai_bearer_bonds` covers
   "What are bearer bonds?" end-to-end through `/api/ai/chat`.
2. Log filter: **gap found and fixed** in `f33e3b8`. The handler filters were
   attached only inside `chat()`, so a key logged before the first AI call,
   or through a handler added after the last one, was not redacted. A
   log-record factory now redacts every record when it is created, on any
   logger or handler. `create_app()` installs it at startup, and `chat()`
   installs it again. Unformattable records are withheld instead of raising.
   New tests: `test_redaction_before_first_call`,
   `test_redaction_handler_added_later` and `test_redaction_bad_format`.
   All three fail on the previous code.
3. HTTPS: OK. `ssl.create_default_context()` with no option to turn
   verification off. Trusted, untrusted and wrong-host loopback tests pass.
   Redirects are refused on both schemes.
4. 2 MiB cap: OK. Exactly 2 MiB is accepted; one byte more fails before
   `json.loads`, on both schemes.
5. Errors: OK. There are distinct messages for a key in the request, an
   unsupported scheme and an oversized reply. No key or host appears in them.

Offline: 1212 passed. Network: 47 passed. Smoke: 25/25. Fixture + D4: 31/31.
`scripts/run-gates.sh`, run outside the sandbox, so owner gate 5 ran too:

```text
1 offline suite                    PASS
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        PASS
6 fixture acceptance + D4          PASS
gates: ALL PASS
```

Gate 8 does not apply until phase A6. F1 is awaiting the owner's re-review.

## F1 S3 follow-up — 2026-12-21

The review of `f33e3b8` found two leaks: structured extras attached after
record creation and unused mapping arguments. The shared handler filter now
scrubs string fields after extras are attached, and `Handler.format` redacts
the final output. Retained arguments are sanitized recursively without
changing caller data. Permanent tests emit `%(detail)s` and `%(args)s` and
inspect the record before output, including broken formats and late handlers.

`tests/test_llm.py`: 60 passed. `scripts/run-gates.sh` on the follow-up:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## F1 closeout — 2026-12-21

`fresh_factory` now resets and restores the handler filter, formatter and
installation flag alongside the record factory. All 60 transport tests passed.
Negative control: disabling startup installation in memory made
`test_redaction_before_first_call` fail at the handler filter assertion.

Known minor: redaction can repeat key lookups per log record, including file
reads when the environment variable is absent. No key value is cached.

Sandbox rerun after the fixture change (owner results above reported separately):

```text
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A1 — 2026-12-21

`stocklens/citations.py` indexes company packages and the v0.8 fixture payload
(`intel_fields`, prefix `intel.`). Dotted paths use zero-based list indices.
Percentage scales describe stored values without rescaling. Rubric points use
`count`; P/E and coverage use `ratio`. Text stays text, including `n/m`.

`tests/fixtures/packages/`: `public/` is a one-time recording of unmodified
`company_package(symbol)` output. Yahoo returned missing-fundamentals 404s for
SCHD and YMAX; both returned ETF packages with empty top-level error lists.
`synthetic/` uses the v0.5 `tests/test_company.py::stubs` builder with its ETF
classification override for SCHD/YMAX. All eight JSON packages are read offline.

`tests/test_citations.py`: 13 passed. The 48 distinct public field checks
include 13 fractional and 10 percentage-point values. Additional checks use
the synthetic packages and `tests/fixtures/portfolio_v08.py` in a temporary DB.
Pre-commit review found that the revenue shorthand could lose a metric-specific
source. Both override forms failed before the fix and now match the original
field. Gate rerun: 1230 offline, 47 network, 25/25 smoke, 31/31 fixture + D4.

`scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A1 review fixes — 2026-12-21

Based on `4a8e893`. `tests/test_citations.py`: 34 passed.

1. Company and intel numeric paths require registered kinds and scales.
   Unknown families raise `ValueError`. Tests cover the five requested inputs,
   SEC split steps, period formats and literal keys resembling registry slots.
2. Exclude `not_applicable` markers and their targets before indexing or
   aliasing. Cleared stale P/S, P/B and FCF yield in synthetic SCHD and YMAX;
   the holdings P/E remains citable. Public recordings are unchanged.
3. A raw-input guard checks all eight packages and the v0.8 intel fixture.
   Removing one company and one intel registration in memory detects both.
   The public hand-check list now has 84 entries, including the requested
   percentage families and six valuation ratios.
4. **A2 test case only:** `dividends.payout_ratio` is `pct` / `fraction`.
   AAPL stores `0.1159`; the dashboard shows bare `0.116`. Test the rounded
   bare value separately from percent notation. No A2 or dashboard change.

`scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A1 re-review fixes — 2026-12-21

Based on `440adbb`. Reproduced failures on all five live equities.

1. `11eb30d`: unknown provider statement numbers are uncitable. The index's
   `metadata['skipped_statement_labels']` contains sorted unique names only.
   Other unknown numeric families still raise, including derived metrics.
2. `537dd4e`: registered all 51 observed labels as money except `Preferred
   Shares Number` (count, shares). Replaying the five full packages left no
   skipped labels.
3. `dfb4dc0`: recorded JPM and O using `company_package(symbol,
   sections=('statements',))`. Offline checks cover both and the raw-family
   guard includes all recordings. Full live indexing passed for MSFT, NVDA,
   JPM, O and XOM.
4. Fixed the v0.5 `stubs` builder and regenerated SCHD and YMAX. Both SHA-256
   hashes matched the prior files. Tests compare the entire rebuilt packages.

`scripts/run-gates.sh`: 1263 offline and 52 network tests passed (one warning
in each suite); live smoke 25/25 passed.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 — 2026-12-22

`stocklens.citations.validate` checks report and Q&A claims under §3.2,
including amendment A-2026-12-21-5. It returns counts and only written
values and paths for violations. Retry and fallback are later phases.

`tests/test_citation_validator.py`: 128 distinct sentences (72 baseline +
56 amendment), checking extracted spans, counts and exact violations.
59 valid accepted, 69 invalid rejected. **0/59 false rejects**: all valid
claims traced or qualified for exemptions. The bare AAPL payout `0.116`
is intentionally rejected: `0.1159` is a fraction, compared as `11.59`.
Integration checks cover four synthetic packages, recorded AAPL and intel.
Seven additional regressions cover embedded years, Unicode zero precision
and whitespace in percentage units following `top N`. Focused citation tests:
188 passed, 5 deselected.

`scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 review fixes — 2026-12-22

Based on `8db7e6a`. Regression tests in `tests/test_a2_regressions.py`:

1. `bed552e`: unary dash variants, with prose and range controls.
2. `2a9b7d9`: leading-dot decimals and full-width decimal points.
3. `1c8f846`: currency symbols, codes and dollar qualifiers.
4. `addda55`: avoid restarting `_PATH` at internal hyphens.
5. `b589cdb`: distinguish year separators from signs and shared citations.
6. `710f2d5`: wrapped counts and headcounts are not markers or years.
7. `86912e3`: A-2026-12-21-6 and -7, including level cues, units, dates,
   accounting, emphasis, labels, number words, typography and marker checks.
8. `tests/test_a2_reviewer.py` runs all four unchanged reviewer scripts
   under gate 1. All four passed. Held-out + edge: **0/100 false rejects,
   0/88 false accepts** by expected verdict; 8 undecided excluded. Slowest
   standalone 100 KB pattern: 0.193 s. Fuzz: no errors, no mutation,
   deterministic across hash seeds.

`scripts/run-gates.sh`: 1466 offline and 52 network passed, one warning
each. Smoke 25/25; fixture + D4 31/31.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 re-review — 2026-12-22 (A-2026-12-21-8)

Based on `f1008c2`. Regression cases in `tests/test_a2_amendment8.py`:

1. `0f627c9`: unary dash contexts and en-dash form names.
2. `68fbb79`: trailing currency codes and ticker prefixes.
3. `080e760`: misplaced units, including next-amount and hyphen controls.
4. `fbc0be0`: attached digits, method names and cited years; tested existing
   full-width decimals. Updated the builder's people-count test for the
   approved bare-year limit; removed the noun heuristic.
5. `ef96e22`: direction nouns and compound-word windows.
6. `6b5ae48`: article-led quantities and inflected factors.
7. `af22581`: heading, bold, wrapped and nested lists. Updated the builder's
   mixed-indent case: a new level cannot continue the parent sequence at 2.

Gate 1 now runs all five scripts, including `fresh.py`. No changes under
`tests/review/a2/`. Edge mismatches went from 32 to 0, fresh from 1 to 0;
held-out had 0 mismatches. Timing and fuzz passed. Focused validator tests:
216 passed. Offline: 1491 passed; network: 52 passed (one warning each).
Smoke: 25/25; fixture + D4: 31/31.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A1 reopened — 2026-12-22 (A-9)

Phase allocation: labels move from A2 to A1 (owner-approved 2026-12-22).
Company and intel fields carry plain-English labels and `period_end` separately
from `as_of`. Annual, quarterly and trailing periods use FY2026, 2026-Q3 and
TTM wording. Missing periods say “period not stated”; a snapshot timestamp
does not supply a missing reporting period. CAGR excludes stated partial years.

64 focused offline tests passed. Label coverage, P1 and uniqueness checks cover
16,790 fields in ten recordings and the separate intel fixture. Only
`sec.filing_intelligence.*` is exempt from uniqueness. No edits to the reviewer
set; the reviewer supplies its A2 conversion and the rendering oracle.

First `scripts/run-gates.sh` run: `fresh.py` caught SCHD's payment window end
replacing the yield observation date. Preserved `as_of` and added a regression
for both dates. The unchanged `fresh.py` then reported 0 mismatches.

```text
== summary
1 offline suite (sandbox)          FAIL (pytest exit 1)
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: FAIL
```

`scripts/run-gates.sh` rerun: 1504 offline and 52 network passed (one warning
each), smoke 25/25, fixture + D4 31/31.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A1 label review fixes — 2026-12-22

Exact-text tests cover the four-quarter operating cash flow average, partial
distribution years, quarter end dates (superseding dashboard numbering),
year-over-year growth, the yield denominator date, and current market price
versus analyst targets. Also covered: dated TTM, trailing payment count and
ex-dates, analyst ratings, holding tickers and the payout basis in dividend notes.

66 focused tests passed. Across 11 fixture payloads, all 17,501 fields matched
with labeling disabled except for `label` and `period_end`; no Qn labels.
`tests/review/` unchanged. `scripts/run-gates.sh`:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 reopened — 2026-12-23 (A-9, A-10)

Replaced `validate` and typed-value matching with `check` and `render`.
The checker uses only the supplied field index and reports rejected spans in
source order. The renderer supplies the signed figures and `[f:path]` markers.
The frozen direction vocabulary does not verify the surrounding prose.

Gate 1 now runs the seven unchanged placeholder reviewer programs. Removed the
five superseded typed scripts per the reviewer README. Replaced the builder's
`test_citation_validator.py`, `test_a2_regressions.py` and `test_a2_amendment8.py`
with `test_placeholders.py`; converted the synthetic, payout and intel integration
checks in `test_citations.py`. Oracle: 12,901 fields and 31 hand cases, zero
mismatches. All seven reviewer programs passed, including timing and fuzz.

`scripts/run-gates.sh`: 1358 offline and 52 network passed (one warning each),
smoke 25/25, fixture + D4 31/31.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

Pre-commit review found a direction cue assigned to the parenthetical figure
instead of the preceding one. Fixed with three paired regressions. The word
“one” remains outside the cardinal ban (§3.2 point 3: above one); this includes
“one percent”. Final rerun: 1361 offline, 52 network, smoke 25/25, fixture + D4 31/31.

```text
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 review fixes — 2026-12-23 (A-2026-12-22-11)

Based on `0813b69`, following `docs/reviews/v0.6-a2-review.md`:

1. `9516ac9`: statement generation dates show as-of dates, and each TTM input
   date identifies its own quarter. Aggregate TTM labels are unchanged.
2. Applied the prose allowlist, HTML and split-word checks, new claim words
   (including “one percent”), and narrower top, FY/CY and colon-list exemptions.
3. Applied the eight new units and distinguished word-led bullets from signs.
   The allowlist and HTML checks also reject disguised signs and units.
   S7 web escaping and its tests remain due in A6.

Gate 1 runs all nine unchanged reviewer programs, now including `a11.py`
and `values.py`. A-11 went from 202 mismatches to zero (425 wrong, 63 correct,
20 trial reports, 46 unscored); 200,000 random values had zero mismatches.
Pre-commit review added two regressions for closing quotes and parentheses
at clause ends after modified fractions. Final `scripts/run-gates.sh`:
1412 offline, 52 network, smoke 25/25, fixture + D4 31/31.

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## A2 final amendment — 2026-12-23 (A-2026-12-22-12)

From `165b6c0`: applied the frozen number words, accent-insensitive checks,
fraction and list rules, dollar-label and touching-figure checks, and the new
sign, unit and bullet boundaries. Preserved original spelling in diagnostics.
The visual and citation-link rules remain due in A6.

All ten unchanged reviewer programs now run in gate 1. A12 went from 101
mismatches to `107 wrong, 77 correct; 0 mismatches`. Initial focused suite:
133 passed. Review caught a ticker regression: match supplied symbols before
folding accents so Ø12 and O12 stay distinct. Added a regression test;
124 placeholder tests passed. Re-ran `scripts/run-gates.sh` after the fix:

```text
== summary
1 offline suite (sandbox)          PASS
1b owner_env tests                 OWNER (not run in the sandbox: installed Hermes skill)
2 network suite                    PASS
3 verify --offline                 PASS
4 integration smoke (live)         PASS
5 live acceptance (ro copy)        OWNER (not run in the sandbox: owner's ledger is hidden)
6 fixture acceptance + D4          PASS
gates: PASS IN SANDBOX MODE — owner checks pending: 1b owner_env tests 5 live acceptance (ro copy)
```

## Amendments

### A-2026-12-22-12 — last A2 amendment (APPROVED by the owner 2026-12-22)

**Approval:** approved by the owner on 2026-12-22. Applied to
`docs/v06-contract.md` §2.2, §3.2 points 3, 4 and 10, §5.3, §6 S7, §8 (A2, A6), §10
and §11.

**What:** seven general rules, a few added number words (then frozen), ambiguous words
such as `real` and `points` count as units only directly after a placeholder, and two
A6 rules: own visual style for StockLens figures, and only exact `[f:path]` markers
become citations.

**Review of `9516ac9`, `a64d352`, `595b393`:** A1 is clear. A2's listed fixes work, and
A2 stays open only for this amendment. All gates pass on the host at `595b393`,
including owner checks 1b and 5 (26/26, ledger unchanged).

**For A2:** make `tests/review/a2/a12.py` pass (101 mismatches at `595b393`) and add it to
`tests/test_a2_reviewer.py`; the other nine scripts must still pass. In
`tests/test_placeholders.py`, `test_a11_units[points]` expects `points {f:…}` and
`one-points` to be rejected. The amendment now allows both, so change that test.

**After this:** new gaps go to `docs/reviews/v0.6-gate8-log.md`, not back to A2, unless
one appears in a really generated report.

### A-2026-12-22-11 — A2 review decisions (APPROVED by the owner 2026-12-22)

**Approval:** approved by the owner on 2026-12-22. Applied to
`docs/v06-contract.md` §3.2 points 3, 4 and 7, §6 S7, §8 (A2, A6), §10 and §11.

**What:** an allowed-character list, more claim words, eight unit words (then
frozen), hyphen bullets, tighter list markers, `top N` and FY years, and four
escaping rules for A6. Review: `docs/reviews/v0.6-a2-review.md`.

**For A2:** make `tests/review/a2/a11.py` pass (202 mismatches at `531c6cb`) and
add `a11.py` and `values.py` to `tests/test_a2_reviewer.py`. The other seven
scripts must still pass.

**Not covered:** the two false A1 labels (finding 1 of the review) still block,
and need their own commit. The gaps listed in the review await the owner.

### A-2026-12-22-10 — number format (APPROVED by the owner 2026-12-22)

**Approval:** approved by the owner on 2026-12-22 as the A2 standard. Applied
to `docs/v06-contract.md` §3.2 point 2, §10 and §11.

**What:** the reviewer's oracle format becomes the contract's number format.
The owner's conditions: halves round away from zero, and a non-zero value never
renders as zero (enough decimals for two significant digits).

**Oracle:** it already met both conditions, so no expected value changed.
Negative halves and very small values were added to its hand-written cases.

**For A2:** the renderer must match `tests/review/a2/a9/oracle.py` exactly.
The converted review set, listed as open under A-9 below, was committed as
`94a8d00`.

### A-2026-12-21-9 — placeholders instead of typed figures (APPROVED by the owner 2026-12-22)

**Approval:** approved as drafted by the owner on 2026-12-22, with the 300 s
per-call limit and the additions below. Applied to `docs/v06-contract.md`
§3.2 (rewritten), P2, P6, §1, §2.2, §3.1, §3.3, §3.8, §5.1, §5.3, §7, §8, §10
and §11. Not implemented yet: **A2 is reopened.**

**What:** the LLM writes `{f:<path>}`; our code renders the value and its
citation. Typed figures are a reject.

**Added by the owner:**

- Reports generate in the background with a visible status; the page never
  waits on the model. One generation at a time.
- The page labels the text as AI commentary and says that figures come from
  StockLens data and the wording around them is not verified.
- The direction list is extended once with the reviewer's A-9 word forms,
  then frozen. Later gaps are known limits, not A2 blockers.
- Before C1 starts, Q&A speed and pass rate are trialled and reported to the
  owner.
- Gate 8: the owner reads the reports personally for false sentences.

**A2 code (`stocklens/citations.py`):**

- **Kept:** `package_fields`, `intel_fields`, `_flatten`; typography and
  emphasis handling; `_LABEL`, `_YEAR_JOIN`, `_mask_lists`, `_periods`,
  `_date`; `_NUMBER` and `_claims` (now only to find typed figures); the
  direction window; the currency code list.
- **Removed:** `_matches`, `_currency` as a matcher, `_cardinal` and the word
  values, factor values, midpoint and precision matching, accounting signs,
  range endpoints, `_IMMEDIATE`, `_misplaced_unit`.
- **New:** `render()` and `check()`, and the field labels of §3.1.

**Why:** 53 of 116 adversarial probes passed the typed-value matcher. In two
trials on the LAN model, 36 of 40 placeholder reports passed after one retry,
against 14 of 40 typed ones; 11 of the 36 still contained a false statement.
Evidence: `docs/reviews/v0.6-a9-trial/`.

**Open, to settle in A4:** §3.2 point 6 masks digits in all text fields. The
trial left `symbol`, `name` and `methodology` unmasked (`etf-v1`, `3M`).

**Regression set:** `tests/review/a2/placeholder.py`. `heldout.py`, `fresh.py`
and `edge.py` are still in typed form and are converted in A2.

### A-2026-12-21-8 — A2 re-review decisions (APPROVED by the owner 2026-12-21)

**Approval:** approved by the owner on 2026-12-21, from the re-review of
1790b1b. Applied to `docs/v06-contract.md` §3.2 (point 2, 3a.7, new 3a.11),
§10 and §11. Implemented in the A2 re-review above.

**What (owner decisions):**

- The 8 undecided review cases follow the reviewer's recommended rules:
  `—$83.3` after a space is a minus, after a word, citation or `)` it is
  punctuation; `10–K` is a form name; `1.2B USD` is accepted if the currency
  matches; `v36.7` and `mid-2025 [f:date]` are rejects; `Headcount was 2025`
  is a known limit; hyphenated words count as one word; a cue after `non-` is
  ignored.
- List markers are also allowed after a heading, bold line or wrapped list
  item, but only if the number is 1 or the previous marker + 1.
- Full-width `．` is a decimal point.
- A unit, magnitude or currency after a citation is a reject.
- Noun cues: decline, decrease, drop, increase, gain. Number words
  "a hundred", "a million", "double" and similar are claims.
- A currency code before a `%` or `x` number is a ticker, not a currency.
- Method names `company-vN` and `etf-vN` are exempt.
- Known limit: a number equal to a cited year ("Headcount was 2025",
  "2026 patents") can pass. The year-noun list is to be removed.

**Why:** the re-review found no false accepts in 81 wrong sentences, but
common correct forms were rejected, and a unit after a citation was ignored.

**Regression set:** `tests/review/a2/` follows this amendment and gains
`fresh.py`, the second held-out set. `edge.py` no longer scores expectations
that the contract does not state.

### A-2026-12-21-7 — typographic equivalents and "-ly" adverbs (APPROVED by the owner 2026-12-21)

**Approval:** approved by the owner on 2026-12-21, together with the wording
of A-2026-12-21-6. Applied to `docs/v06-contract.md` §3.2 (3a.1 extended; new
3a.10), §10 and §11. Not implemented in `citations.py` yet.

**What (owner decisions):**

- Non-breaking/thin spaces and the non-breaking hyphen are treated as their
  ordinary equivalents everywhere, including `10‑K`.
- One `-ly` adverb may sit between a direction word and `to`/`from`
  (`fell sharply to`). The normal sign comparison still applies.

**Why:** LLM output often contains these characters, and "fell sharply to"
describes a level just as "fell to" does.

**Consequence:** a space is not a digit separator (§3.2 point 2), so
`$1 234 567` stays a reject with any kind of space.

**Regression set:** `tests/review/a2/` labels follow this amendment;
`timing.py` now allows 1 s per pattern.

### A-2026-12-21-6 — A2 review: levels, cues and accepted forms (APPROVED by the owner 2026-12-21)

**Approval:** approved by the owner on 2026-12-21, from the A2 review of
a6191bb. Applied to `docs/v06-contract.md` §3.2 (3a.1 extended; new 3a.7,
3a.8 and 3a.9), §10 and §11. Not implemented in `citations.py` yet.

**What (owner decisions):**

- A direction word followed by `to`/`from` describes a level: no sign check.
- Decline cues added: burned, burn, outflow, net sellers, deficit (already
  listed), shortfall.
- Accepted: markdown emphasis around numbers; `bn`/`mn`; accounting
  parentheses as negative; full-width `％`/digits; `pp`/`percentage points`
  for `percentage_points` fields; full dates matching cited periods; plural
  form identifiers (`10-Ks`, `Form 4s`); `X out of 100` (the 100 is exempt);
  method identifiers like `company-v1`; `first half`/`H1` as periods.
- Claims needing citation: zero, quadrupled, tenfold, dozen and similar.
- Citation brackets must contain only a valid field path; anything else is a
  reject.

**Why:** in the review's held-out set, 6 of 34 true sentences were rejected,
all as the contract required. Uncited number words and free text inside
citation brackets passed.

**Reviewer regression set:** `tests/review/a2/` (held-out prose, edge cases,
timing, fuzz; see its README). Its labels follow this amendment, so
mismatches are expected until the validator implements it.

### A-2026-12-21-5 — A2 numeric claims in prose (APPROVED by the owner 2026-12-21)

**Approval:** approved by the owner on 2026-12-21, as proposed below.
Applied to `docs/v06-contract.md` §3.2 (new point 3a; pointers in points 2
and 3), §10 and §11.


**What:** Amend §3.2 extraction and matching for reports and Q&A. Keep the
immediate `[f:path]` rule, A1 kinds and scales, and the range rule.

1. **Direction.** Look up to three words before or after the claim, case
   insensitive, ignoring its citation and unit. Stop at another numeric claim,
   a clause boundary (comma, semicolon, colon, sentence punctuation, newline,
   `and`, `but`, `or`), or the end of the text. Tokenize numbers first so
   decimal points and grouping commas are not boundaries. Decline words:
   `fell`, `declined`, `decreased`, `dropped`, `down`, `lost`, `loss`,
   `negative`, `deficit`. Increase words: `rose`, `grew`, `increased`, `up`,
   `gained`. Only a nearby decline allows an unsigned magnitude to match a
   negative field. Never reverse an explicit sign. Reject an increase with a
   negative field, a decline with a positive field, or conflicting cues.
2. **Precision.** Compare in written units after sign and scale conversion.
   A nonzero field cannot match written zero. Unless exact, require at least
   two significant digits: ignore leading zeros and separators, count written
   decimal trailing zeros, and do not infer precision from a suffix or from
   trailing zeros on an integer without a decimal point.
3. **Midpoints.** Accept either adjacent rounded value at an exact tie:
   absolute decimal error at most half a unit in the last written place,
   subject to rule 2. No additional epsilon.
4. **Exemptions.** Exclude only the matched identifier or label: `10-K`,
   `10-Q`, `8-K`, `Form 4`, `Q1`–`Q4`, `FY`/`CY` plus a four-digit year
   (space optional), `S&P 500`, `top N` (positive integer rank cutoff),
   and known ticker symbols containing digits. Do not exempt arbitrary
   alphanumeric strings, surrounding figures or unprefixed years. Bare years
   retain §3.2's cited-period/as-of rule.
5. **Units.** `percent` and `per cent` mean `%`; `basis points` and `bps`
   mean 0.01 percentage points per unit. Apply §3.2's percentage conversion
   once, then express in the written unit before rounding. `times`, `×` and
   `x` are equivalent multiple markers. Reject incompatible kinds or units.
6. **Number words.** Treat `doubled`, `tripled`, `halved`, `half` as exact
   factors 2, 3, 0.5, 0.5 respectively, requiring a cited ratio or multiple
   representing that factor, not an ending amount. Parse English cardinals
   above one, including compounds such as `twenty-one` and `two hundred`,
   as one claim with any attached unit. Do not double-count magnitude words.
   Missing or mismatched citations are untraceable, just as for digits.

**Why:** A correct magnitude can conceal a reversed direction or a material
rounding error. Common financial labels are not claims, but alternate units
and spelled-out quantities can carry claims that a digit-only scan misses.

**Impact:** A2 test plan: retain the 72 baseline synthetic sentences and add
56 distinct cases (128 total). Assert extracted, traced and untraceable claims
per sentence. Examples below use synthetic field paths; exempt spans count
as no claim. Exercise every listed cue and form, including boundary controls.

| Added cases | Should pass | Should fail |
|---|---|---|
| Direction (12); `neg` = −5 points, `pos` = +5 points | `Sales fell by 5% [f:neg].` | `Sales rose 5% [f:neg].` / `Sales fell 5% [f:pos].` / `Sales fell last year; margin was 5% [f:neg].` |
| Precision (8); USD fields named by value | `Cost was $2 [f:two].` / `Cost was $2.0 [f:two_point_04].` | `Cost was $2 [f:two_point_04].` / `Cost was $0 [f:one_cent].` |
| Midpoints (4); `pe` = 1.25 | `P/E was 1.2x [f:pe].` / `P/E was 1.3x [f:pe].` | `P/E was 1.4x [f:pe].` |
| Exemptions (12); `ABC2` is a fixture ticker | `ABC2 filed Form 4, an 8-K, a 10-Q and a 10-K.` / `The top 10 tracked the S&P 500 in Q1–Q4 of FY2025 and CY 2026.` | `The top 10 held 35%.` / `ABC2 reported $42 in Q1.` |
| Units (10); `rate` = 0.0025 fraction, `pe` = 1.25 | `The rate was 25 bps [f:rate].` / `P/E was 1.25 times [f:pe].` | `The rate was 25 per cent [f:rate].` / `P/E was 1.25 basis points [f:pe].` |
| Words (10); `factor` = 2, `n` = 21 | `Sales doubled [f:factor].` / `There were twenty-one [f:n] sites.` | `Sales tripled [f:factor].` / `Sales halved.` / `Half remained.` / `There were three sites.` |

No change to stored values, dashboard formatting or phase order. No A2
implementation until owner approval.

### A-2026-12-21-4 — unknown statement labels are skipped (APPROVED by the owner 2026-12-21)

**Owner decision, 2026-12-21:** unknown statement line-item labels are
skipped as uncitable; every other unknown numeric family still raises.

**What:** in `package_fields`, a numeric value under an unregistered
`statements.<frequency>.<section>.<label>` is not indexed and cannot be cited.
An unknown numeric family anywhere else still raises `ValueError`.

**Why:** the A1 re-review (Claude Code) found that live packages for MSFT,
NVDA, JPM, O and XOM raised on 51 statement labels the registry does not
list, such as `Write Off`, `Non Current Prepaid Assets` and `Otherunder
Preferred Stock Dividend`. AAPL, LUNR, SCHD, YMAX and VOO passed. One of the
labels, `Preferred Shares Number`, is a share count, so a blanket `money`
kind was rejected.

**Impact:** a number the model takes from an unknown statement row is
untraceable under §3.2, so the report retries or falls back instead of
crashing. Implemented in `11eb30d`; existing labels keep their kinds; 51 labels added in `537dd4e`.

**Approval:** approved by the owner on 2026-12-21. Applied to
`docs/v06-contract.md` §3.1, §10 and §11, with an editorial fix: the
A-2026-12-21-3 paragraph moved below the §3.1 field list it had split.

### A-2026-12-21-3 — percentages are always pct (APPROVED by the owner 2026-12-21)

**What:** A percentage measure is always kind `pct`, with scale `fraction` or
`percentage_points` as stored. Kind `ratio` covers only non-percentage
ratios (current ratio, debt/equity, P/E, coverage multiples).

**Why:** after A-2026-12-21-2, a percentage stored as a fraction (e.g. a
dividend yield of 0.034) fitted both `pct` with scale `fraction` and `ratio`
("a fraction"). A1's hand-checked kinds need a single answer.

**Impact:** §3.1 only. §3.2 is unchanged: `pct` is compared by its scale
(A-2026-12-21-2), and the `ratio`-with-`%` rule stays. No change to engine
values, scoring rules or phase order.

**Approval:** approved by the owner on 2026-12-21, as worded above. Applied to
`docs/v06-contract.md` §3.1, §10 and §11.

### A-2026-12-21-2 — A1 recorded packages and field semantics (APPROVED by the owner 2026-12-21, narrower than proposed)

**Approval:** approved by the owner on 2026-12-21, in this form only:
recorded snapshots of the real public AAPL/LUNR/SCHD/YMAX packages as
additional A1 evidence (the synthetic v0.5 fixtures stay), and an explicit
`scale` (`fraction` | `percentage_points`) on each `pct` field, in addition to
the existing kinds. Applied to `docs/v06-contract.md` §3.1, §3.2 (scaling
follows the scale), §4, §8 A1, §10 and §11.

**Not approved** from the proposal below: replacing the synthetic packages,
the `score` kind, reserving `ratio` for non-percentage ratios, and the
`None` / `"n/m"` and conversion rules. They need a new amendment if still
wanted.

The builder's proposal, as submitted:


**What:** Replace §4's synthetic primary company fixtures with frozen JSON
snapshots of real `company_package` results for AAPL, LUNR, SCHD and YMAX,
obtained from public sources only. Preserve dates, sources and missing data;
exclude private data and credentials. Use synthetic company packages only for
additional edge cases. Keep the v0.8 intelligence fixture unchanged.

Amend §3.1 to classify percentage measures as `pct` with mandatory `scale`
of `fraction` or `percentage_points`, based on the producer's definition,
never magnitude. Preserve raw values. Reserve `ratio` for non-percentage
ratios. Add `score` for rubric points, not percentages or counts. Exclude
`None` and `"n/m"` from citable fields. Test both scales, ratios, counts,
years/dates, scores and missing values in A1 alongside the 40 hand checks.

**Why:** §4 currently requires synthetic values. §3.1 currently defines `pct`
as already a percentage, calls fractions `ratio`, and has no score kind.
Those rules cannot represent the requested scale distinction unambiguously.

**Impact:** Record public data once; subsequent tests run offline. Under
§3.2, convert fractional percentages to percentage points exactly once for
percent comparisons; do not rescale percentage points, ratios or scores.
No change to engine values, scoring rules or phase order.

### A-2026-12-21-1 — F1 review (APPROVED by the owner 2026-12-21)

**What:** Clarify §6 S2: prohibit the resolved credential and injected HTTP
headers, not ordinary words such as “Bearer bonds” in questions or answers.
Keep S3 log redaction. Amend §6 S4 and §9 to permit an explicitly configured
HTTPS endpoint with standard certificate and hostname verification. Retain
the existing HTTP default. Under §8 F1, permit a 2 MiB response limit and
generic, distinct user messages for key-bearing requests, unsupported schemes
and oversized responses. Keep transport diagnostics within S3.

**Why:** S2 currently forbids the literal `Bearer` in recorded requests;
S4 and §9 explicitly exclude TLS. The size limit and new errors also need
an exception to F1's no-behaviour-change rule.

**Impact:** Ordinary financial language passes; requests containing the key
are refused before transmission. Only HTTP and HTTPS are allowed, neither
follows redirects, and oversized replies fail before JSON parsing. Proxy
environment variables are intentionally ignored under S5 so the adapter
connects only to the configured endpoint. No server or certificate provisioning.

**Approval:** approved by the owner on 2026-12-21, as proposed. Applied to
`docs/v06-contract.md` §6 S2–S5, §8 F1, §9 and §10. F1 fixes follow, under
the amended contract.
