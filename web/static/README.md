# StockLens Mission Control — static frontend

Vanilla HTML/CSS/JS single-page app. No frameworks, no build step, no CDN
dependencies — it works fully offline on a LAN/tailnet. The FastAPI backend
serves these files and exposes the JSON API under `/api` (same origin,
cookie-session auth).

## Files

- `index.html` — app shell: desktop sidebar nav, mobile bottom tab bar,
  topbar, `<main id="view">`, login overlay, toast container. Loads
  `/static/vendor/plotly.min.js` (vendored locally by the backend owner —
  never from a CDN) and `/static/app.js`.
- `app.js` — hash router, fetch-based API client, and all eleven views.
- `style.css` — dark theme built entirely on CSS custom properties
  (`:root` variables); mobile-first responsive layout.
- `vendor/plotly.min.js` — vendored Plotly build (copied in separately;
  referenced, not fetched from the network).

## Views (hash routes)

| Route | View | What it shows | API |
|---|---|---|---|
| `#/market` | Market Overview | Watchlist cards/table with color-coded staleness badges (`realtime`/`delayed`/`stale`), per-symbol error text, monitor status in the header (market open/closed, last refresh), refresh-config form, and a Quick Quote panel (per-feed Yahoo/Finnhub key-value tables with source/as-of labels) | `GET /api/market`, `GET /api/monitor`, `POST /api/monitor/config`, `GET /api/quote/{sym}` |
| `#/chart` | Chart | Plotly price chart rendered with `Plotly.newPlot(el, fig.data, fig.layout, {responsive:true})`; symbol input; timeframe select (1d, 1wk, 1h, 15m, 5m, 1m); overlay toggles (sma20, sma50, sma200, ema12, ema26, bb, vwap); pane toggles (volume, rsi, macd, stoch) | `GET /api/chart/{sym}` |
| `#/analyze` | Technical Analysis | Indicator grid (close, SMA 20/50/200, RSI-14, MACD/signal/histogram, BB %B, ATR-14, relative volume, trend/RSI/MACD states), support & resistance tables, divergences, recent patterns — plus a Scenario Outlook section: three clearly-labeled bullish/bearish/neutral cards with uncertainty + weight badges and the backend disclaimer always visible (speculation is never styled as fact) | `GET /api/analyze/{sym}`, `GET /api/scenarios/{sym}` |
| `#/portfolio` | Portfolio | Totals summary, positions table, add-transaction form (BUY/SELL/SPLIT), CSV import with expected-columns hint (`date,symbol,tx_type,quantity,price,fees,note`) | `GET /api/portfolio`, `POST /api/portfolio/transaction`, `POST /api/portfolio/import` |
| `#/dividends` | Dividend Calendar | Distribution table (upcoming/past) + projected-income panel explicitly labeled as an estimate ("annualized from last distribution — not a forecast") | `GET /api/dividends` |
| `#/screen` | Screener | Symbols input + rule-chip builder (rsi/price/change_pct/relvol above/below numeric rules; above_sma50, below_sma50, golden_cross, death_cross booleans); results table with pass/fail and per-symbol errors | `GET /api/screen` |
| `#/options` | Options | Expiry selector, calls/puts toggle tables with greeks + IV columns, PCR + expected-move panel, probabilities panel with the `method` assumption text always visible, data-quality and liquidity warning banners | `GET /api/options/{sym}` |
| `#/fundamentals` | Fundamentals | Income statement / balance sheet / cash-flow tables with period columns + key metrics | `GET /api/fundamentals/{sym}` |
| `#/sec` | SEC & News | Filings table (form, date, accession, document link) + news list | `GET /api/sec/{sym}` |
| `#/alerts` | Alerts | Alert table (condition, threshold, active, note, last triggered), add form, per-row delete, "Check now" button showing fired alerts | `GET/POST/DELETE /api/alerts`, `POST /api/alerts/check` |
| `#/ai` | Hermes AI Analyst | Chat transcript (user right, assistant left), symbol context selector, model label; visible disclaimer: "Deterministic engine computes all numbers; the local LLM only interprets them."; explicit error state when the AI is unavailable | `POST /api/ai/chat` |

## Login

There is no separate `login.html`: the login view is an in-page overlay in
`index.html`. Any `/api` call returning **401** shows the overlay; submitting
the password POSTs `/api/login`, the server sets the session cookie, and the
original request is retried. The session lives entirely in that cookie.

## Conventions (product rules)

- **Numbers come only from API JSON.** No synthetic, placeholder, or
  hard-coded market data anywhere in the code.
- **Graceful degradation.** Every view renders an "Unavailable" panel with
  the backend's own error text (and the failing endpoint) when a call fails.
- **Provenance.** Every payload-backed section shows its data source and
  as-of timestamp from `source` / `fetched_at_utc` / `as_of_utc` /
  `staleness` fields.
- **Theming/layout.** Dark theme via CSS variables; desktop gets the left
  sidebar, phones get the bottom tab bar; tables get sticky headers on
  small screens.