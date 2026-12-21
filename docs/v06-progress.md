# v0.6 Company Structure from Primary Filings — build progress

Contract: `docs/v06-contract.md` (**FROZEN rev 3, 2026-12-21**). Release: 0.9.0 "AI Analyst". Branch `v0.6-wip`,
worktree `~/stock-analyst-v06` (own venv; `~/stock-analyst` stays on `main`
for the live dashboard). Builder: Hermes profile `stocklens` (bubblewrap
sandbox, SOUL.md rules). Gates: `scripts/run-gates.sh`; gate 5 (owner ledger)
is run by Claude Code outside the sandbox at each phase review.

## Status

| Phase | State |
|---|---|
| 0 Contract freeze (owner) | FROZEN rev 3, 2026-12-21; base v0.8.6 |
| F1 LLM transport + redaction | Sandbox gates passed; awaiting owner review |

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

## Amendments

(none)
