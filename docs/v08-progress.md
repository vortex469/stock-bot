# v0.8 Portfolio Intelligence — build progress

Contract: `docs/v08-contract.md` (FROZEN 2026-12-20). Branch `v0.8-wip`,
worktree `~/stock-analyst-v08` (`~/stock-analyst` stays on `main` for the
live 0.5.0 dashboard). Tests: `STOCKLENS_NODE=~/.hermes/tools/node-26.15.1-linux-x64/bin/node
.venv/bin/python -m pytest -q` (conftest isolation guard on; temp data dirs).

## Status

| Phase | State |
|---|---|
| 0 Setup (worktree, venv symlink, progress doc) | done |
| 1 Fixture + `portfolio_intel.py` (pure, §3.1–§3.7) | done — full suite 977 passed / 42 deselected (node on) |
| 2 `portfolio_intel_data.py` + `portfolio.py` read-only helpers | done |
| 3 API routes + CLI (§5.1, §5.2) | done |
| 4 `#/intel` page (desktop, 412×915, 390×844, 915×412; More sheet) | done |
| 5 Hermes SKILL.md read-only section (diff to owner first) | done |
| 6 Acceptance (§6.1 fixture, §6.2 live read-only copy, screenshots) | done — fixture 31/31, live 26/26 (first live run 25/26: F4, fixed), screenshots taken; docs/reviews/v0.8-acceptance.md |
| 7 Independent review + fixes | done — 2 MAJOR + 1 SIGNIFICANT found and fixed (0f21f65, 8 regression tests); 6 minor logged; gates re-run (docs/reviews/v0.8-review.md) |

## Next

**All build phases (0–7) are done. Stopped here, as instructed.** Nothing
is merged, tagged or version-bumped: `__version__` is still 0.5.0, there is
no `v0.8.0` tag, and `v0.8-wip` is not merged into `main`. Remaining before
the tag (§6.3 gates 8–9, P12) are owner decisions:
- ~~open questions 1–2~~ (amendment approved; gate 2 fixed), ~~K6~~ (fixed,
  skill installed 2026-12-20),
- version bump to 0.8.0, then merge + annotated tag, on owner approval.

Owner decisions 2026-12-20 (all done): amendment A-2026-12-20-1 in the
contract + "% of ETF value" labels; gate-2 fix; K6 fixed + skill installed
(backup SKILL.md.bak-20261220T153547Z); v0.8-wip pushed (no merge, no tag).
Gates now: offline 1062 passed; network 42/42; verify PASS; fixture 31/31.
Preview: v0.8-wip on 127.0.0.1 with a fresh copy of the real data folder
(launcher in the session scratchpad, not in the repo).

Owner browser review 2026-12-20 (amendment A-2026-12-20-2, dbdb94c), one
commit per item: 1 nested funds labelled "fund" in look-through, own group,
excluded from largest stock (41735e2); 2 risk window limited_by + note
(fd27df8); 3 yield-on-cost coverage_pct + excluded (07f15cd); 4 ttm_market
counts_from + note (97b8b5c); 5 display: "—" for empty ranges, 0% bar rows
hidden, wrapped bar labels with tooltip, wrapped Notes columns (98693d9).
Tests: tests/test_portfolio_intel_browser.py + view tests in
tests/test_intel_view.py. Gates after: offline 1080 passed; network 42/42;
verify PASS 38/38; smoke 25/25 live (cold 32.2 s, warm 1.7 s), 23/23
offline; live 26/26; fixture 31/31; D4 4/4, screenshots retaken (with
--panels). Not pushed.

Phase 7 notes: the independent reviewer read only the contract, the diff
and the tests. Findings V1 (split basis), V2 (same-flows oversell) and V3
(opening balance after as_of, P5) were fixed in 0f21f65 with
tests/test_portfolio_intel_review.py. K1 = the proposed amendment; K2–K6
are logged in the review. Gates after the fixes: offline 1056 passed;
network 41/42 (same pre-existing failure); verify PASS; smoke 25/25 live
(cold 28.4 s, warm 1.7 s); live 26/26; fixture 31/31; D4 4/4.

Phase 7 gates, first run (at f656b5e + scripts/smoke/intel_smoke.py):
1. Offline suite: PASS, 1048 passed / 42 deselected (node on, guard on).
2. Network suite: FAIL, 41/42 at first (`test_4_aapl_buybacks_not_dilution`,
   pre-existing: it failed identically on the v0.5.0 tag). **Fixed
   2026-12-20 on owner decision (trim to split coverage); now 42/42.**
   CORRECTED DIAGNOSIS: the first note here said "SEC restates 2013-Q2 while
   2013-Q1 stays unadjusted; the split is after both periods". That was
   wrong. The actual cause: the split history comes from Yahoo's 10-year
   monthly bars, which carry only the 2020 4:1 split and not the 2014 7:1,
   while SEC's share series reaches back to 2008. 2013-Q1 was adjusted ×4
   only, so the step to the ×7-restated 2013-Q2 read as +584%. Fix:
   share points filed before the split history's first date are dropped
   with a note (`_trim_to_split_coverage`, `SplitHistory.since`), with no
   extra provider call. CHANGELOG: "v0.5 bug, fixed in v0.8". A first
   attempt (a restatement matcher against known splits) could not catch
   this, because the 7:1 is not in the known history; it was not committed.
3. `stocklens verify --offline`: PASS, 38/38 incl. the intelligence fixture check.
4. Integration smoke (scripts/smoke/intel_smoke.py, temp server on a free
   port, synthetic 10-symbol public ledger): 25/25 PASS live; cold 29.9 s
   (≤ 90), warm 1.8 s (≤ 10). Offline (fixture) 23/23.
5. Live acceptance: 26/26 PASS (docs/reviews/v0.8-acceptance.md).
6. D4: 4/4 viewports PASS; screenshots in docs/reviews/v0.8-screens/.

Phase 6 notes: acceptance record docs/reviews/v0.8-acceptance.md. Live F4
found a real bug: a window with < 2 SPY trading days returned
portfolio=None with a false "benchmark unavailable" error and dropped
dollar_gain. Fixed in c5e7a17 + aa75ccb, with regression tests.
intel_screens.py no longer hard-codes port 8732 (an ssh forward held it;
the login went to that listener) and now uses a free port and its own
started server (15a5bef). Chromium needs LD_LIBRARY_PATH=
~/projects/proxmox-monitor-benchmark/.tools/pw-browsers/libs/usr/lib/x86_64-linux-gnu.

Old phase 6 plan: acceptance — §6.1 criteria on the fixture (map every A/C/I/P/R/Q/D
row to a passing test; fill gaps), live read-only copy script
(scripts/acceptance_v08_live.py: backup-API copy to a temp dir, read-only,
PASS/FAIL lines only, real file mtime + SHA-256 unchanged), network tests,
screenshots via scripts/smoke/intel_screens.py docs/reviews/v0.8-screens.

Phase 5 notes: owner approved 2026-12-20 with changes — repo is the source of
truth: docs/hermes/SKILL.md + scripts/install-hermes-skill.sh
(HERMES_SKILL_PATH at the top; `--check` read-only mode). Live file backed up
(SKILL.md.bak-20261220T033224Z next to it) and installed. D5 =
tests/test_hermes_skill.py; the live comparison runs `--check` in a subprocess
because the conftest guard forbids opening ~/.hermes in-process. Suite:
1043 passed.

Phase 4 notes: view block in app.js between "INTEL VIEW START/END"
(tests/test_intel_view.py extracts it). D4 checks + screenshots:
`scripts/smoke/intel_screens.py [OUT] [--no-shots] [--panels]` — fixture
only, temp data dir, audit guard on real paths, port 8732. Last run: 4/4
viewports PASS. Correlation matrix: collapsed on phones, open ≥ 900px.
Suite at phase-4 end: 1035 passed, 42 deselected.

## Interpretations (contract ambiguous, not contradictory — recorded here,
## open for the owner; amend the contract if any is wrong)

1. §3.4 Dₜ "distributions received (ex-date basis, shares held that day)":
   taken from the **market-data** distribution series (history), × ledger
   shares on the ex-date — the same rule as the SPY benchmark. Recorded
   ledger income feeds `dollar_gain` (F4) and income `ttm_recorded`.
2. §3.3 forward income / coverage: a holding whose package dividends block
   is present with **no distributions** is a non-payer — per-holding fields
   `None` + note, counted as covered (contributes nothing to the sum). A
   holding whose dividends block is missing/errored is uncovered.
3. §3.4 same-flows: SPY distributions accumulate as cash (not reinvested),
   mirroring how the ledger counts distributions in `dollar_gain`; a SELL
   larger than the SPY position sells it all + note (no short position).
4. §3.3 ROC: `roc_status` = "recorded" when the ledger holds any
   `return_of_capital` row for the symbol in the TTM window, else "unknown";
   the frozen option-income note is always attached to option-income funds
   (market data never classifies their distributions).
5. Uncovered DIVIDEND cash (a DIVIDEND transaction with no distribution
   row) counts as `ordinary`, as the ledger replay counts it in dividends.

6. §3.1 `by_etf_category`: **approved by the owner 2026-12-20** as
   amendment A-2026-12-20-1, now in the contract (§3.1). Labelled "% of ETF
   value".

## Amendment A-2026-12-20-1 — APPROVED 2026-12-20 (owner)

**Status: approved by the owner 2026-12-20 and added to the contract
(§3.1, dated).** History: the implementation landed first (`093f868`), before
any amendment; it was an open deviation until this approval. Labels changed
to "% of ETF value" (text report, source label) on approval.

- **What the contract says.** §3.1 shape: `"by_etf_category": {category:
  pct}, # ETFs only`. The only percentage rule in §3.1 is `weight_pct =
  market_value / total_value × 100`, i.e. a share of *portfolio* value.
  §6.1 A1: "Allocation by holding / asset type / ETF category / sector
  sums to 100% (±0.01) when all priced".
- **What is implemented.** Each ETF category's percentage is its share of
  the **priced ETF value** (Σ ETF market value), not of portfolio value.
  Categories therefore sum to 100%. Source label: "calculated (share of
  priced ETF value)". Text report label: "(share of ETF value)". The
  `#/intel` page does not display this field. Fixture: FXE1 45.27% and
  FXE2 30.52% of the portfolio become Large Value 59.73% / Derivative
  Income 40.27%.
- **Why.** Read with the portfolio-value base, §3.1 and A1 conflict: ETF
  categories would sum to the ETF weight (75.79% on the fixture), so A1
  fails whenever the portfolio holds anything that isn't an ETF. "ETFs
  only" plus "sums to 100%" fits only an ETF-value base.
- **Alternative if rejected.** Keep the portfolio-value base (consistent
  with `by_asset_type`), and amend A1 to "ETF category sums to the ETF
  asset-type weight (±0.01)".
- **Proposed contract text (§3.1, dated):** *Amended 2026-12-20 (owner):
  `by_etf_category` percentages are shares of priced ETF value (they sum
  to 100% when all ETFs are priced); the source label says so.*

## Open questions

1. ~~Amendment A-2026-12-20-1~~: approved 2026-12-20.
2. ~~Gate 2 pre-existing failure~~: fixed 2026-12-20 (owner chose "trim to
   split coverage").
