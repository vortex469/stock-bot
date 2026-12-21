# v0.6 Company Structure from Primary Filings — build progress

Contract: `docs/v06-contract.md` (**FROZEN rev 3, 2026-12-21**, amended A-2026-12-21-1). Release: 0.9.0 "AI Analyst". Branch `v0.6-wip`,
worktree `~/stock-analyst-v06` (own venv; `~/stock-analyst` stays on `main`
for the live dashboard). Builder: Hermes profile `stocklens` (bubblewrap
sandbox, SOUL.md rules). Gates: `scripts/run-gates.sh`; gate 5 (owner ledger)
is run by Claude Code outside the sandbox at each phase review.

## Status

| Phase | State |
|---|---|
| 0 Contract freeze (owner) | FROZEN rev 3, 2026-12-21; base v0.8.6 |
| F1 LLM transport + redaction | review 2026-12-21: findings; amendment A-2026-12-21-1 approved; fixes pending |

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

## Amendments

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
