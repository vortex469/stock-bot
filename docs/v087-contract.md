# StockLens v0.8.7 — Schwab as an optional market-data provider (CONTRACT)

**Status: FROZEN 2026-12-23,** on the owner's instruction, after the owner's answers
(§9) and an independent gap check (§11). From here on it changes only by a dated
amendment the owner approves. Amendments so far: A-1, A-2, A-3 (§12).

- **Base:** `main` at `37ca7fe` (v0.8.6). Branch `v0.8.7-wip`, worktree
  `~/stock-analyst-v087`. Separate from v0.6 (`v0.6-wip`), which merges `main`
  later.
- **Builder:** Claude Code. **Reviewer:** a separate agent (§8).

Facts marked **[U1]** to **[U18]** are unverified: they come from community
documentation or general knowledge, not from Schwab. They are listed in §7.3,
and the owner's live check confirms them. If one is wrong, this contract is
amended before the tag.

---

## §0 Requirements

### §0.1 Scope (owner directive, 2026-12-23)

1. Schwab Market Data API only: quotes, price history, option chains.
2. Schwab is optional. Without it, StockLens works as in v0.8.6.
3. The owner logs in from their own terminal.
4. The dashboard shows Schwab status and days left, and warns 2 days before
   the login expires.
5. If Schwab is unavailable or expired, Yahoo is used.
6. Every value shows its source. One chart never mixes sources.
7. The rate limit is respected, with caching.
8. Fundamentals stay on Yahoo and SEC.
9. Intraday charts use regular trading hours by default, the same for both
   sources. Extended hours are labelled if they are ever shown.
10. Every quote shows its time and whether it is real-time or delayed.
11. Logging in again needs no dashboard restart.

### §0.2 Hard rules (a violation blocks the tag)

- **H1 Market data only.** No account, order, trading, user-preference or
  streaming endpoint, in code or as a dependency. Proven by the tests in §2.3.
- **H2 Secrets.** No agent (builder, reviewer, Hermes) opens, prints, copies or
  lists `~/.config/stock-analyst/`. Only the app reads it, at runtime. Keys,
  tokens, the authorization code and the redirect URL never appear in logs,
  errors, API responses, the ledger, fixtures or git.
- **H3 Login by the owner only**, in an interactive terminal. No agent runs the
  login or asks for the redirect URL in chat.
- **H4 One source per chart**, and per option chain and term structure.
- **H5 No silent substitution.** A value from a fallback carries the fallback's
  source. A field Schwab does not return is `None`, never filled from Yahoo.
- **H6 No change when unused.** With no Schwab login, responses and provider
  calls equal v0.8.6, apart from the exceptions in §5.6.
- **H7 Tests use fake responses only.** No test, including the network suite,
  contacts Schwab.

### §0.3 Earlier rules this release changes

- **v0.5 contract R6** says "no broker API". It is narrowed to: no broker
  account, order or trading API; read-only Schwab market data is allowed.
- `docs/data-sources.md`, `README.md` and the `data.py` docstring say there is
  no brokerage integration. They get the same wording.
- The Schwab **CSV import** of transactions is unrelated and unchanged.

---

## §1 Where Schwab is used

| Data | Schwab used for | Stays on Yahoo |
|---|---|---|
| **Quotes** | market row, quick quote, monitor, portfolio (page, dividend yields, CLI, report), portfolio intelligence, price alerts, AI chat, report, CLI `quote` | market cap and all company-page prices |
| **Price history** | Chart page and CLI `chart`, timeframes `1m`, `5m`, `15m`, `30m` | `2m`, `1h`, daily, weekly and monthly charts; every calculation (Analyze, TA, scenarios, backtest, screener, alerts, risk, performance, valuation) |
| **Option chains** | Options page, payoffs, options alerts, CLI `options` | the risk-free rate (`^IRX`), labelled as now |
| **Everything else** | — | fundamentals, earnings, dividends, holders, news; SEC as now |

**Entry points.** `data.get_quote`, `data.fetch_history` and `options.fetch_chain`
stay Yahoo-only. New functions choose the source: `data.market_quote`,
`data.fetch_chart_history` (called only by `/api/chart` and `cmd_chart`) and
`options.market_chain`. A test shows that no other caller reaches Schwab price
history. A fired price or options alert names its source.

**`30m`** is added to the Chart page and `/api/chart`, with the periods `1d`, `5d`
and `1mo`. Until now only the CLI had it.

**Why daily and weekly history stay on Yahoo (owner, D1).** Yahoo's daily bars are
adjusted for dividends. Schwab's appear to be adjusted for splits only
**[U8]**. For a fund that pays out a lot, such as YMAX, switching would
change the chart's shape, moving averages and signals, and they would change
back each time the login expired. Schwab also has no hourly bars **[U9]**.

**Quote order:** Schwab when connected. Otherwise each view's v0.8.6 order: the
market row and the monitor use Finnhub, then Yahoo; the others use Yahoo (the
report and quick quote also show Finnhub).

**Symbols.** Only 1–5 letters, optionally followed by `.A`, `.B`, `-A` or `-B`, go to
Schwab; the class is sent as `/A` or `/B` **[U10]**. Everything else (`^IRX`,
`BTC-USD`, `RY.TO`, `BAC-PL`) goes straight to today's source, without a
`fallback` note. An answer whose symbol does not match the request is a failure.

---

## §2 Client: `stocklens/schwab.py` (new)

### §2.1 No Schwab library

Community libraries (`schwab-py`, `schwabdev`) include account and order calls,
so they are not used (H1). The client is our own code on `requests`, which is
already installed.

### §2.2 Allowed requests

The complete list. Everything else is refused before anything is sent.

| Method | URL on `https://api.schwabapi.com` **[U1]** | Use |
|---|---|---|
| POST | `/v1/oauth/token` | exchange the login code; renew the access token |
| GET | `/marketdata/v1/quotes` | quotes, batched |
| GET | `/marketdata/v1/pricehistory` | intraday bars |
| GET | `/marketdata/v1/expirationchain` | expiration dates |
| GET | `/marketdata/v1/chains` | one expiration's chain |

- `/v1/oauth/authorize` is only printed for the owner to open. The app never
  requests it.
- One function sends every request. It takes the name of an endpoint, not a URL.
  Symbols go only into query parameters, never into the path.
- Host and paths are constants, not configurable. HTTPS certificates are always
  verified, redirects are refused, proxy environment variables are ignored.
- Timeouts: 5 s to connect, 10 s to read. A reply over 10 MiB is a failure.

### §2.3 Tests that prove H1

1. **Runtime:** account, order, transaction, user-preference and streaming paths,
   other methods, other hosts, `..`, encoded slashes and absolute URLs are all
   refused, and the fake transport records no request.
2. **Every surface:** all routes and CLI commands that can use Schwab run against
   a recording transport. Every recorded request is in the §2.2 table.
3. **Source scan:** `api.schwabapi.com` appears only in `schwab.py`; its URL
   constants equal the §2.2 table; `trader/v1`, `/accounts`, `/orders` and
   `userPreference` appear nowhere in `stocklens/`, `web/` or `scripts/`; no
   Schwab library is imported or installed.
4. **Breaking it:** adding a sixth endpoint makes test 2 or 3 fail (checked once
   by the reviewer).

### §2.4 Wider access than market data

The owner's Schwab app has "Market Data Production" only (D2). The tests above
prove what StockLens does, not what the token allows. So:

- **Checked at login, at every renewal and in `schwab check`** (which forces a
  renewal to read it): the `scope` in the token reply. Missing, empty or `api` is
  accepted **[U5]**. Any other value stops everything: the state becomes
  `scope_blocked` for all processes, **no token, old or new, is used**, today's
  sources are used, and the warning shows the scope text. Only a login that
  returns an accepted scope ends this.
- **Limit, stated in the output:** `api` is a general word. It does not prove that
  the token is limited to market data. StockLens cannot test that, because the
  test would be a request to an account address (H1). The portal is the proof.

---

## §3 Credentials, login and tokens

### §3.1 Files

| File in `~/.config/stock-analyst/` | Written by | Content |
|---|---|---|
| `schwab.env` | the owner | the three names below |
| `schwab_token.json` | the app | access and refresh token, access expiry, login time, a random login id |
| `schwab_state.json` | the app | no secrets: scope verdict, early rejection, last success and failure, pause, recent request times |
| `schwab_token.lock`, `schwab_state.lock` | the app | empty |
| `schwab_probe.json` *(A-2)* | the app | empty; written and deleted at the start of a login, to find a full disk before the login code is used |

- **Modes:** all are 600; the app's files are created that way. The app refuses
  `schwab.env` or a token file that group or others can read.
- **Names read from `schwab.env`:** `SCHWAB_APP_KEY`, `SCHWAB_APP_SECRET`,
  `SCHWAB_CALLBACK_URL` (D3). Plain `NAME=value` lines; nothing is executed.
  A missing name is reported by name, never with file content. The callback must
  be `https://127.0.0.1`, with an optional port and path, so the login code never
  goes to another machine.
- **Nothing is written** to the folder while `schwab.env` does not exist.
- **Scope too wide, state file not writable** *(A-2)*: the scope is marked in the token
  file instead. If that fails too, the token file is deleted.
- **Writing:** to a temporary file in the same folder, created with mode 600, then
  swapped in. A leftover temporary file is removed at the next login or renewal.
- **Isolation:** `STOCKLENS_SCHWAB_DIR` moves the folder and is read at each use.
  `tests/conftest.py`, `scripts/run-gates.sh` and every script in `scripts/` that
  starts the app or fetches data set it to an empty temporary folder **before**
  importing stocklens, so no test or gate, gate 5 included, uses the owner's
  login. A test checks each script.
- `.gitignore` gains `*.env` and `schwab_*.json`.

### §3.2 Login: `stocklens schwab login`

1. Refuses to run unless input and output are an interactive terminal. There is
   no option or environment variable for the URL, so it cannot end up in shell
   history.
2. Prints the Schwab login address, with a random `state`. The address contains
   the app key, as OAuth requires, and is shown only in that terminal.
3. The owner logs in at Schwab. The browser then shows an error page at the
   callback address; that is expected, as nothing listens there.
4. The owner pastes the full address into a hidden prompt.
5. The app checks that the address matches the callback URL and the `state`
   **[U2]**, then exchanges the code at once. The code is short-lived and works once.
6. Prints "Connected. Login expires on <date and time>." and nothing else.

Errors say what to do next and never repeat the pasted text. A failed login
leaves an existing token in place.

- `stocklens schwab status`: state, expiry and days left. No secrets.
- **No restart needed.** Every process notices a new, changed or deleted token file
  or `schwab.env` before its next Schwab request or status answer. A new login
  also clears the cache, the pause and the last failure.
- `stocklens schwab logout`: deletes the token file after a confirmation. This
  turns Schwab off.
- `stocklens schwab check`: the owner's live check (§7.3).
- The Hermes skill lists `status` only, and says never to run the others.

### §3.3 Token life

- **Access token:** about 30 minutes **[U3]**; the expiry in the reply is used. It is
  renewed when less than 2 minutes are left, or once after a 401.
- **Login (refresh token):** 7 days from the login; renewing the access token does
  not extend it **[U4]**. If Schwab returns a new refresh token, it is stored, but
  the 7 days still count from the login.
- **One lock:** login, logout and renewal all take the same file lock, waiting at
  most 5 s; then the fallback is used. After taking it, the token file is read
  again, so only one process renews. After Schwab's reply and before writing, a
  renewal checks that the file still holds the login it started from; if not, it
  discards its result.
- If Schwab rejects the refresh token early, the state becomes `expired` at once in
  every process, whatever the calculated date says.

---

## §4 Rate limit, caching and fallback

### §4.1 Rate limit

- Schwab's limit is reported as 120 requests per minute **[U6]**.
  StockLens allows itself **60 per minute**, shared by all its processes through
  `schwab_state.json`. If that file cannot be used, the fallback is used.
- At the limit, the request goes to the fallback; it does not wait.
- After a 429, Schwab is paused for the time Schwab asks for (at most 15 min), or
  60 s. Pauses are shared by all processes.
- Quotes for a list are fetched in requests of up to 25 symbols **[U7]**. The
  monitor asks Schwab first; only symbols that fall back use its Yahoo and
  Finnhub limiters.

### §4.2 Cache (in memory, per process, at most 256 entries)

| Data | Market open | Market closed |
|---|---|---|
| Quotes | 15 s | 5 min |
| Intraday bars | 60 s | 15 min |
| Expiration dates | 1 h | 1 h |
| Option chain | 60 s | 15 min |

- A cached value keeps its original time; it never looks newer than it is.
- Simultaneous requests for the same thing cause one call. Failures are not
  cached. A login or logout clears the cache in every process.

### §4.3 Fallback to Yahoo

- **Triggers:** not set up, no login, expired, rejected, rate limit, 429, server
  error, timeout, malformed or empty reply, unknown or mismatched symbol.
- After 3 failures in a row (connection, timeout or server error), Schwab is
  paused for 60 s, so an outage does not slow every page.
- **What falls back together:**
  - a quote: the whole quote, never single fields;
  - a chart: all bars;
  - options: the whole package. If any expiration in a term structure fails, all
    of them are fetched again from Yahoo.
- **Reason:** when Schwab is set up but was not used, the payload carries
  `fallback: {"from": "schwab", "reason": "<code>"}`. The codes are fixed words
  (`expired`, `rate_limited`, `timeout`, …), never Schwab's error text. If Schwab
  was never set up, there is no `fallback` key.
- If Yahoo fails too, the error is today's error.

---

## §5 Payloads and sources

### §5.1 Quotes

- Same keys as `data.get_quote`, plus those below. `market_cap` and `currency` are
  `None` in a Schwab quote. The AI chat then has no market cap in its data.
- **Which price [U12]:** `last_price` is the last price of the regular session, and
  `quote_time_utc` is the time of that trade, not of the latest bid or ask.
  `previous_close` is the prior session's close, also after 16:00. Without a
  price or a time, the quote is a failure.
- **Time and delay on every quote,** whatever its source:
  - `quote_time_utc`: when the provider priced it. Yahoo's comes from the metadata
    that `fast_info` has already loaded (`regularMarketTime`), without another
    request; Finnhub sends its own. If it is absent, the page shows
    "fetched <time>".
  - `delay`: `realtime`, `delayed` or `unknown`. Schwab: what its reply says
    **[U11]**. Yahoo: `delayed`. Finnhub: `realtime`, as today.
  - Shown on: market rows, quick quote, portfolio rows, monitor, report, CLI.
- **`staleness`:** unchanged for Yahoo and Finnhub. A Schwab quote is `realtime`
  only if Schwab says so, the market is open and the price is at most 120 s old.
  Otherwise the existing age limits apply: to the price's time while the market is
  open, and to the fetch time while it is closed.
- **Existing mix, fixed:** Finnhub rows on the Market page and in the monitor show
  Yahoo's volume (the monitor also keeps Yahoo's previous close). They gain
  `volume_source`, and the page shows it.
- `/api/quote/{symbol}` and CLI `quote` gain a `schwab` entry only when Schwab is set
  up.

### §5.2 Chart

- `meta` gains `source_label`, `adjustment` and `session`. For intraday charts,
  source and "regular hours" are shown on the chart, also in the saved HTML.
- Bars, overlays, VWAP and levels all come from the same frame.
- **Periods:** `1d` and `5d` are the last 1 and 5 sessions, `1mo` is one calendar
  month **[U16]**. More days are requested and then trimmed, so weekends and
  holidays never look like a failure. `1m` has `1d` and `5d`; `5m`, `15m` and `30m` also
  have `1mo`. Any other period goes straight to Yahoo without a `fallback` note.
- **Regular hours only** (09:30–16:00 New York), from both sources: extended
  hours are switched off explicitly in both requests, because Schwab's default is
  reported as on **[U13]**, and Schwab bars outside those hours are dropped. On
  early-close days (13:00) the later bars are dropped too, from a fixed list
  for 2026–2028. `meta.session` is `regular` and the chart says "regular hours".
  Nothing in this release shows extended hours; anything that ever does must be
  labelled.
- The end time is always sent.
- Bars are in New York time, sorted, without duplicates. A bar without a close is
  dropped, as now. A last bar still forming is not patched from a quote.

### §5.3 Options

- Same contract keys as `options.fetch_chain`. Expirations come from their own
  request **[U17]**; each chain is one expiration, and spot comes from the same
  reply **[U18]**.
- All chains of a package are fetched before anything is calculated or saved, so a
  failure halfway leaves no trace. The payoff view and its saved page name the
  source of the chain they used.
- Implied volatility is converted from percent to a fraction **[U14]**. Schwab's
  placeholders for "no value" (`-999`, `NaN`) become `None` **[U15]**.
- Greeks are still calculated by StockLens, with the same formula for both
  sources. Schwab's own Greeks are not used.
- **IV history:** each saved snapshot gains `source`; older ones count as `yahoo`.
  One snapshot per symbol, expiration, day **and source**. The chart shows only
  the source of the current chain, and says how many were left out.

### §5.4 Hardcoded labels

Every place that writes "yahoo" (or "delayed up to 15 min") for a value that can
now come from Schwab passes on the real source:

- `web/app.py`: market row, `prices_source`, dividends; `monitor.py`; `report.py` (prices,
  portfolio table, source list); `cli.py` (`quote`, `portfolio positions --prices`);
  `config.SOURCE_LABELS`; fired alerts; the AI chat's data.
- `portfolio_intel_data.py` and `portfolio_intel.py`: `yahoo:quote`, "ledger ×
  yahoo:quote" and similar. With several sources: `ledger × schwab:quote +
  yahoo:quote`.
- `options_intel.py` and the Options page, payoff route and HTML.

Holdings may use different sources: each row shows its own, and `prices_source` is
the source, or `mixed` with `prices_sources` as a count per source.

### §5.5 Test for H5

Schwab, Finnhub and Yahoo fakes return clearly different numbers. For every route
that can use Schwab, each displayed price is checked against the source it is
labelled with: Schwab up, Schwab down, and Schwab failing halfway.

### §5.6 What changes even without Schwab (exceptions to H6)

- New keys: `quote_time_utc`, `delay`, `volume_source`, `price_sources` (portfolio
  rows), `source_label`, `adjustment`, `session`, and `source` in IV snapshots.
- The pages show the quote time, delay and volume source.
- Intraday charts say "regular hours" and name the source.
- `30m` on the Chart page.
- `GET /api/schwab/status` and the line "Schwab: not set up".

Added by A-1. None of these adds a network call:

- Fired price and options alerts end with "(source: …)" (§1). The text is stored with
  the fired alert, as before.
- The report's portfolio table and the Portfolio and Dividends pages have a "Price
  source" column, and prices show their time and delay (§5.1, §5.4). On phones (up to
  560 px) the pages show the same texts as a list below the table instead.
- `price_sources` is also in `/api/dividends` and in CLI `portfolio positions --prices`.
- The payoff answer, its saved page and the CLI commands `chart` and `options payoff`
  name the source (§5.3); new keys `source`, `data_class`, `chain_as_of_utc` and
  `other_source`.
- Every chart, also daily, shows its source and adjustment (§5.2).
- **A changed value:** with a Finnhub price, the monitor stores Finnhub's previous
  close, not Yahoo's.

---

## §6 Dashboard

### §6.1 Status route

`GET /api/schwab/status` (login required; reads local state, never calls Schwab):
`state`, `login_expires_at_utc`, `days_left`, `hours_left`, `last_success_utc`,
`last_failure` (`code`, `at_utc`), `paused_until_utc`. No key, token, callback URL
or file path.

The first state in this order that applies is used:

| State | Meaning | Shown as |
|---|---|---|
| `not_configured` | no `schwab.env` | one grey line: "Schwab: not set up" |
| `config_error` | a name is missing, the callback is not allowed, or the file mode is unsafe | red, with the reason |
| `scope_blocked` | wider access than market data (§2.4) | red warning on every page, with the scope |
| `login_needed` | no token file, or one that is damaged or readable by others (with the reason) | "Schwab: login needed" |
| `expired` | 7 days or more since the login, rejected by Schwab, or a login time in the future | red warning on every page |
| `expiring` | 48 h or less left | amber warning on every page |
| `unavailable` | paused, or the last request failed | amber line: "unavailable" |
| `connected` | more than 48 h left | "Schwab: connected · 5 days left" |

With `expiring`, a pause is shown too. Warnings say "other sources are used", since
the replacement can be Finnhub or Yahoo. The route is on the dashboard's list of
cheap paths. Open pages ask for the status every 5 minutes and on each page change.

### §6.2 Display

- The status line is on the Market page. Days left are rounded down; under 1 day,
  hours are shown.
- Warnings name the command to run: `stocklens schwab login`. The dashboard has
  no login form and no field for the redirect URL.
- A warning can be closed for the current day; it returns the next day.
- A view that used the fallback says so next to its source: "source: yahoo
  (Schwab login expired)".
- Phone layout: no horizontal overflow at 412 px.

---

## §7 Tests, gates and the live check

### §7.1 Fakes

The fake replies are written by hand from public documentation and are marked as
such. No real Schwab reply, key, token or account detail is recorded or
committed. Fake secrets are recognisable marker strings.

### §7.2 Required tests

- H1: §2.3. H5: §5.5. H6: with no Schwab files, every route equals the v0.8.6
  output on the same fakes, apart from the keys added in §5.
- **Secrets:** marker key, secret, tokens, code and redirect URL never appear in
  logs, exceptions, tracebacks, terminal output (except the key in the login
  address), API replies, `schwab_state.json` or the data folder.
- **Login:** no terminal, wrong host, wrong `state`, missing code, encoded code,
  rejected code, existing token kept after a failure.
- **Tokens:** file modes, unsafe modes refused, two processes renewing at once
  (one renewal), a login or logout during a renewal, 401 once and twice, early
  rejection, wide scope at login and at renewal.
- **Clock:** 7 d, 48 h + 1 s, 48 h, 24 h, 1 s and 0 s left, and a clock change.
- **Fallback:** every trigger in §4.3; the 3-failure pause; the term-structure
  refetch.
- **Limits:** 60 per minute across two processes; 429 with and without a stated
  time; cache lifetimes, size and simultaneous requests.
- **Dashboard:** each state in §6.1; the warning on every page; 412 px; the
  service worker does not cache the status.

### §7.3 The owner's live check

`stocklens schwab check` runs only in the owner's terminal, on `AAPL`, `SPY` and
`BRK.B`, plus 22 well-known symbols for U7. It makes at most 12 requests. It prints field names, but no keys, tokens
or raw replies.

The check forces one token renewal and stops there if the scope is wider than
market data. It then prints one line for each item: confirmed, WRONG, INCONCLUSIVE
*(A-3)*, or "cannot be checked here" with the reason.

**INCONCLUSIVE** *(A-3, U12 only)*: SPY's last two closes are so close that the reported
previous close, compared within 0.2%, could be either one. This is not a WRONG and does
not fail the check, but U12 is not confirmed until a later run says "confirmed".

| Item | Unverified fact |
|---|---|
| U1 | the five addresses in §2.2 |
| U2 | the login returns our `state` (proven by a successful login) |
| U3 | the access token lasts about 30 minutes |
| U4 | the login lasts 7 days and renewal does not extend it — *only time shows this* |
| U5 | the token's scope is empty or `api` |
| U6 | the limit is 120 requests per minute — *not tested by hitting it* |
| U7 | 25 symbols fit in one quote request |
| U8 | daily bars are adjusted for splits, not dividends (`SPY` against Yahoo) |
| U9 | there are no hourly bars |
| U10 | `BRK.B` is `BRK/B` |
| U11 | quotes and chains say whether they are real-time |
| U12 | the names of the price and time fields, and what "previous close" means |
| U13 | extended hours are on unless switched off, and the switch works |
| U14 | implied volatility is in percent |
| U15 | "no value" is `-999` or `NaN` |
| U16 | bars reach back 5 sessions (`1m`) and one month (`5m`, `15m`, `30m`) |
| U17 | the expiration list has its own address and format |
| U18 | a chain can be limited to one expiration and includes the spot price |

A WRONG means the contract and the fakes were wrong: the contract is amended with
the owner's approval, the fakes are corrected and the gates run again.
**The tag waits for this check**, because every other test uses fakes.

### §7.4 Gates

`scripts/run-gates.sh`, all six, on the host, from the worktree. Gate 2 (network)
gains no Schwab test (H7), and no gate uses the owner's login (§3.1). The worktree
uses the main checkout's `.venv` through a link.

---

## §8 Phases

One commit per phase, each with its tests.

| Phase | Content |
|---|---|
| **1** | This contract; gap check by the reviewer; frozen |
| **2** | `schwab.py`: allowed requests, files, login, tokens, CLI, secret tests |
| **3** | Quotes, rate limit, cache, fallback, source labels |
| **4** | Intraday chart history |
| **5** | Option chains, IV history by source |
| **6** | Status route, dashboard, warnings |
| **7** | Docs, README, Hermes skill, CHANGELOG (Unreleased), full gates |
| **8** | Independent review; fixes with regression tests; gates again. **Stop.** No merge, tag or version bump |
| **9** | Owner: `schwab login`, `schwab check`, amendments if needed, then approval |

- **Reviewer:** a separate agent with a fresh context. It gets this contract and
  the diff, not the builder's notes. It writes its own probes before reading the
  code, fixes nothing, and follows H2 and H3. Its report goes to
  `docs/reviews/v0.8.7-review.md`. No open major or significant finding may
  remain at the tag.
- **Release (owner's go only):** version bump, merge into `main` in `~/stock-analyst`, restart
  `stocklens-dashboard.service` at once, tag `v0.8.7`. The owner pushes.
- **v0.6:** it changes `web/app.py` and `web/analyst.py` too. After the release,
  `main` is merged into `v0.6-wip` by whoever works there, not by this release.

---

## §9 Owner decisions (2026-12-23)

- **D1** Daily and weekly charts stay on Yahoo. Schwab serves `1m`, `5m`, `15m` and
  `30m`.
- **D2** The Schwab app has "Market Data Production" only, confirmed by the owner
  on the portal. Any sign of wider access: warn the owner and stop (§2.4).
- **D3** The names in `schwab.env` are `SCHWAB_APP_KEY`, `SCHWAB_APP_SECRET` and
  `SCHWAB_CALLBACK_URL`.
- **D4** Schwab quotes come before Finnhub.

---

## §10 Out of scope

- Accounts, positions, balances, orders, transactions, streaming.
- Importing holdings from Schwab. The CSV import stays.
- Hourly bars built from 30-minute bars; extended-hours charts.
- Schwab movers, market hours, instruments and fundamentals.
- Warnings outside the dashboard and CLI (e-mail, phone).
- Automatic login or anything that extends the 7 days.
- New files with Schwab data. Files StockLens already writes may contain it:
  monitor state, IV snapshots, saved charts, payoff pages and reports.

---

## §11 Gap check before freezing (2026-12-23)

A separate agent checked draft 2 against the code: 5 blocking, 11 significant and
8 minor gaps. All are resolved in the text above. The main ones:

- Gate 5 and the smoke scripts would have used the owner's login (§3.1).
- Blocked, rejected and paused states were not shared between processes (§3.1).
- A renewal could undo a login or logout (§3.3).
- Putting Schwab inside `fetch_history` would have changed every calculation (§1).

Three gaps needed a choice, made by the builder and open to the owner's
correction: `30m` is added to the Chart page; options alerts use the same source as
the Options page; the staleness rules for Yahoo and Finnhub stay as they are.

---

## §12 Amendments

All three are the owner's decisions, dated 2026-12-22 in the owner's messages and
applied on 2026-12-23.

- **A-1** §5.6 names everything else that changes without Schwab. The monitor's change
  to Finnhub's previous close was approved separately, as a real change.
- **A-2** §3.1: the short-lived probe file, and where a scope that is too wide is marked
  when the state file cannot be written.
- **A-3** §7.3: `schwab check` prints INCONCLUSIVE for U12 when the day's move is too
  small to tell the two cases apart.
