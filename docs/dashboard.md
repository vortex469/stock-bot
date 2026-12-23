# StockLens Dashboard (v0.5)

A local, authenticated web dashboard over the StockLens engine. All numbers are
computed deterministically by the Python engine; the local LLM only interprets
computed figures. No trade execution — the dashboard is read-only with respect
to any brokerage.

## Running it

```bash
cd ~/stock-analyst
.venv/bin/python -m stocklens dashboard serve            # binds 127.0.0.1:8730
.venv/bin/python -m stocklens dashboard status           # config/auth status
.venv/bin/python -m stocklens dashboard set-password     # prompts via stdin
```

**Service management (systemd, user-level):** the dashboard runs as
`stocklens-dashboard.service` (`Restart=always`, restarts within ~5 s, starts
at boot — user lingering is enabled).

```bash
systemctl --user status stocklens-dashboard.service
systemctl --user restart stocklens-dashboard.service
journalctl --user -u stocklens-dashboard.service -f
# unit file: ~/.config/systemd/user/stocklens-dashboard.service
```

**Backups:** `.venv/bin/python scripts/backup_db.py [--keep N]` snapshots the
SQLite stores (online-backup API) and JSON state into `data/backups/<ts>/`,
verifying integrity; `--restore <dir>` runs a recovery drill.

- Default bind: `127.0.0.1:8730` (loopback only). Override with `--host/--port`
  or `STOCKLENS_DASHBOARD_HOST` / `STOCKLENS_DASHBOARD_PORT`.
- To reach it from your phone: do **not** expose the port raw. Use Tailscale
  HTTPS (`tailscale serve`) or an SSH tunnel — full procedure with the required
  env vars in **`docs/remote-access.md`**. The app itself enforces session
  auth on every `/api/*` route.

## Authentication

- `dashboard set-password` stores a PBKDF2-HMAC-SHA256 hash (240k iterations,
  random salt) in `~/.config/stock-analyst/dashboard.json` (mode 0600). The
  plaintext password is never stored and never passed through argv — use the
  interactive prompt or `--password-stdin`.
- Sessions: server-side random tokens (`data/sessions.json`, 0600), 168 h TTL,
  HttpOnly + SameSite=Lax cookies. Set `STOCKLENS_DASHBOARD_COOKIE_SECURE=1`
  to add the `Secure` flag (do this when serving over HTTPS/Tailscale TLS).
- Login throttling: 5 attempts / 5 min per IP (in-memory). The client IP is
  the direct peer address; `X-Forwarded-For` is honored **only** when the
  request comes from a peer listed in `STOCKLENS_TRUSTED_PROXIES`
  (comma-separated IPs, e.g. `127.0.0.1` behind a local reverse proxy).
  Default (unset): XFF is ignored entirely, so it cannot be used to spoof the
  throttle key.
- No password set → every `/api/*` route returns 503 (fail closed).

## Security headers

Every response carries:

- `Content-Security-Policy: default-src 'self'; script-src 'self';
  style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self';
  connect-src 'self'; frame-ancestors 'none'; base-uri 'self';
  form-action 'self'` — no third-party scripts, no framing, same-origin
  fetches only.
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: same-origin`

Symbol path parameters are validated strictly (1–12 chars, letters/digits/`.`/
`-` only) — malformed input is rejected with 400 rather than silently
rewritten. AI-analyst upstream errors are logged server-side and returned to
clients as a generic 503, never echoed.

## Sections (13 views)

| Route | Contents |
|---|---|
| `#/market` | Watchlist quotes with staleness badges, monitor status, Quick Quote (per-feed) |
| `#/chart` | Plotly candlesticks + SMA/EMA/BB/VWAP overlays, support/resistance zones, RSI/MACD/stochastic/volume panes (each lower pane ~20%, at most 45% together; price takes the rest; no empty pane), legend below the plot; on touch screens the chart is static so swipes scroll the page, "Pan / zoom chart" enables pan + pinch zoom. Periods follow the timeframe: intraday offers 1d (one session) and 5d first, then only what the provider allows (1m: 1d/5d; 5m, 15m: up to 1mo; 1h: up to 1y); daily/weekly offer 1mo–5y. Period 1d turns VWAP on (off again on leaving 1d unless you toggled it yourself) |
| `#/analyze` | Indicators, support/resistance, divergences, patterns, scenario outlook |
| `#/portfolio` | Positions, totals, transactions (newest first; inline Edit, Delete with confirm, Undo in the toast and under "Recent changes"), CSV import (StockLens CSV, Schwab Positions, Schwab Transactions: Preview table of what is added/skipped and why, then Confirm; each import undoable as one batch) |
| `#/dividends` | Distribution history + projected income (an estimate, never a forecast) |
| `#/screen` | Rule-based screener over the watchlist |
| `#/options` | Chain analytics: greeks, IV, PCR, expected move, ITM probabilities, liquidity warnings |
| `#/fundamentals` | Key metrics + income/balance/cash-flow statements (period-keyed) |
| `#/company` | v0.5 company research: score rubric, statements, health, valuation + interactive DCF, SEC intelligence, earnings, dividends. ETFs: yield headline, fund score, company-only sections collapsed as "not applicable" |
| `#/compare` | Side-by-side comparison of 2–4 symbols, same figures as each company page (fiscal year shown for growth and margin; per-symbol errors & notes summary) |
| `#/sec` | EDGAR filings + news |
| `#/alerts` | Alert CRUD + on-demand check |
| `#/ai` | Local LLM chat — interprets engine-computed figures only |

**Schwab status (v0.8.7).** The Market page has one line: not set up, connected with
the days left, unavailable, login needed or expired. From 48 hours before the login
expires, and when it has expired or allows more than market data, every page shows a
warning; it can be closed for the day. Log in with `stocklens schwab login` in a
terminal; the dashboard has no login form and needs no restart. API:
`GET /api/schwab/status` (local files only, no secrets).

### v0.5 company research API

All routes are session-authenticated (`Depends(require_session)`) and covered
by the provider rate-limit middleware. Symbols are validated against
`^[A-Za-z0-9][A-Za-z0-9.\-]{0,11}$` before any provider call.

| Endpoint | Notes |
|---|---|
| `GET /api/company/{symbol}` | Full 20-key package (ETFs: `statements`, `health`, `dcf`, `historical`, `sec`, `earnings` are `null` and listed in `not_applicable`, one note each). Optional query: `sections` (csv), `dcf_growth`, `dcf_discount`, `dcf_terminal`, `dcf_years`. Degraded sections still return HTTP 200 with per-section `errors`/`notes`; invalid assumptions → 422. |
| `GET /api/company/{symbol}/dcf` | DCF alone with the same assumption query params. |
| `GET /api/compare?symbols=A,B[,C,D]` | 2–4 symbols; each row is read from the full company package (same as `/api/company/{symbol}`), packages built in parallel. |

ETFs (e.g. SCHD, YMAX, VTI) skip statement/earnings sections per contract
§1.1 — the payload says so explicitly instead of fabricating fundamentals.

## Data classification & provenance

Every payload carries `source` and `fetched_at_utc`. Quotes are labelled:

- **realtime** — Finnhub feed, fresh (market open, age < 120 s). Requires a
  Finnhub key (`STOCKLENS_FINNHUB_KEY` / `FINNHUB_API_KEY`); without one this
  label never appears.
- **delayed** — Yahoo Finance (typically ≤ 15 min old). The default provider.
- **stale** — anything older, or a feed error. Shown with the error text,
  never replaced by invented values.

Missing data degrades visibly: empty panels say "unavailable" and show the
backend error; the UI never fabricates numbers. Options analytics additionally
expose an `assumptions` dict (European BS, q=0, IV gate 1–500%, etc.) and flag
wide spreads / zero activity / stale quotes per contract.

## Product rules (enforced in code + review)

1. Deterministic Python computes all numbers; the LLM never estimates.
2. No automatic trade execution anywhere.
3. Portfolio is empty by default — never seeded with estimated holdings.
4. Projected dividend income is labelled an estimate, not a forecast.
5. Provider rate limits are enforced process-wide (`monitor.RateLimiter`).
6. Portfolio history is never changed silently: every edit/delete (web or
   CLI) is audited in `transaction_audit` with the previous row and can be
   undone; changes that would break a later transaction are refused (HTTP 409).
   Routes: `GET /api/portfolio/transactions`, `PUT|DELETE
   /api/portfolio/transactions/{id}`, `GET /api/portfolio/audit`,
   `POST /api/portfolio/audit/{audit_id}/undo`. Imports: `POST
   /api/portfolio/import/preview` (dry run, returns a digest), `POST
   /api/portfolio/import` (requires that digest; 409 if the outcome
   changed), `GET /api/portfolio/import/batches`, `POST
   /api/portfolio/import/batches/{batch_id}/undo`.

## Tests

```bash
.venv/bin/python -m pytest tests/ -q          # offline suite (network-marked tests deselected)
.venv/bin/python -m pytest tests/ -q -m network   # live provider tests
```

## Troubleshooting

- **Port busy**: `ss -tlnp | grep 8730`, kill the stale pid, relaunch.
- **Forgot password**: rerun `dashboard set-password` (no old password needed
  on localhost).
- **All quotes stale**: Yahoo throttling (HTTP 429) is transient; wait and
  refresh, or add a Finnhub key for realtime data.