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
| 6 Acceptance (§6.1 fixture, §6.2 live read-only copy, screenshots) | — |
| 7 Independent review + fixes | — |

## Next

Phase 6: acceptance — §6.1 criteria on the fixture (map every A/C/I/P/R/Q/D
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

6. §3.1 `by_etf_category` ("ETFs only") vs §6.1 A1 ("sums to 100%"):
   percentages are a **share of priced ETF value**, which satisfies both
   lines (a share of portfolio value would sum to the ETF weight, failing
   A1). Source label: "calculated (share of priced ETF value)"; the text
   report says "(share of ETF value)". Changed in phase 6.

## Open questions

(none blocking)
