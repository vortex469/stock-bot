"""Paths, credentials and constants for the stocklens engine.

Credentials are NEVER stored in source code. Resolution order:
1. Environment variable STOCKLENS_FINNHUB_KEY (or FINNHUB_API_KEY)
2. ~/.config/stock-analyst/credentials.json  ({"finnhub_api_key": "YOUR_FINNHUB_API_KEY"}, chmod 600)
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

# --- locations -------------------------------------------------------------
PROJECT_DIR = Path(__file__).resolve().parent.parent
# Set these in the environment BEFORE importing stocklens to run against
# another folder (smoke runs, tests, a second instance).
DATA_DIR = Path(os.environ.get("STOCKLENS_DATA_DIR") or PROJECT_DIR / "data")
CHART_DIR = Path(os.environ.get("STOCKLENS_CHART_DIR") or PROJECT_DIR / "charts")
REPORT_DIR = Path(os.environ.get("STOCKLENS_REPORT_DIR") or PROJECT_DIR / "reports")
PORTFOLIO_DB = DATA_DIR / "portfolio.db"
ALERTS_DB = DATA_DIR / "alerts.db"
CREDENTIALS_FILE = Path(
    os.environ.get(
        "STOCKLENS_CREDENTIALS",
        Path.home() / ".config" / "stock-analyst" / "credentials.json",
    )
)

for _d in (DATA_DIR, CHART_DIR, REPORT_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# --- SEC EDGAR ---------------------------------------------------------------
# SEC requires a declared User-Agent identifying the app and a contact.
SEC_USER_AGENT = os.environ.get(
    "STOCKLENS_SEC_UA", "LocalStockAnalyst/0.1 (personal research tool; no redistribution)"
)

# --- timeframes ---------------------------------------------------------------
# interval -> (yfinance interval, max lookback period yfinance allows)
TIMEFRAMES: dict[str, tuple[str, str]] = {
    "1m": ("1m", "7d"),
    "2m": ("2m", "60d"),
    "5m": ("5m", "60d"),
    "15m": ("15m", "60d"),
    "30m": ("30m", "60d"),
    "1h": ("1h", "730d"),
    "60m": ("60m", "730d"),
    "1d": ("1d", "10y"),
    "daily": ("1d", "10y"),
    "1wk": ("1wk", "10y"),
    "weekly": ("1wk", "10y"),
    "1mo": ("1mo", "10y"),
    "monthly": ("1mo", "10y"),
}

SOURCE_LABELS = {
    "yahoo": "Yahoo Finance (via yfinance) — may be delayed up to 15 min for some exchanges",
    "finnhub": "Finnhub — real-time where the free tier allows; otherwise delayed",
    "schwab": "Charles Schwab Market Data — read-only quotes, intraday bars and option chains",
    "sec": "SEC EDGAR full-text filings (official)",
    "computed": "Computed locally from fetched OHLCV data (deterministic)",
}


def get_finnhub_key() -> str | None:
    """Return a Finnhub API key if configured, else None."""
    key = os.environ.get("STOCKLENS_FINNHUB_KEY") or os.environ.get("FINNHUB_API_KEY")
    if key:
        return key.strip()
    if CREDENTIALS_FILE.exists():
        try:
            mode = CREDENTIALS_FILE.stat().st_mode
            if mode & (stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH):
                import warnings

                warnings.warn(
                    f"{CREDENTIALS_FILE} is group/world readable; run: chmod 600 {CREDENTIALS_FILE}"
                )
            data = json.loads(CREDENTIALS_FILE.read_text())
            key = data.get("finnhub_api_key")
            if key:
                return str(key).strip()
        except (json.JSONDecodeError, OSError):
            pass
    return None


def finnhub_available() -> bool:
    return get_finnhub_key() is not None


# --- watchlist / dashboard / monitor (v0.2) ---------------------------------
# Default watchlist (requirement 9). The portfolio is NEVER pre-populated
# with estimated holdings — entry is manual or via CSV import.
WATCHLIST_DEFAULT = ["LUNR", "SCHD", "YMAX", "VTI"]

WEB_DIR = PROJECT_DIR / "web"
STATIC_DIR = WEB_DIR / "static"
WEB_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

DASHBOARD_CONFIG_FILE = Path(
    os.environ.get(
        "STOCKLENS_DASHBOARD_CONFIG",
        Path.home() / ".config" / "stock-analyst" / "dashboard.json",
    )
)
DASHBOARD_HOST = os.environ.get("STOCKLENS_DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.environ.get("STOCKLENS_DASHBOARD_PORT", "8730"))
SESSION_TTL_HOURS = 168  # 7 days
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 300
# Set the session cookie's Secure flag only when serving over TLS (e.g. behind
# a reverse proxy). Leave False for plain HTTP on loopback/Tailscale.
DASHBOARD_COOKIE_SECURE = bool(os.environ.get("STOCKLENS_DASHBOARD_COOKIE_SECURE", ""))
# Comma-separated IPs of reverse proxies allowed to supply X-Forwarded-For.
# Empty (default) => XFF is ignored and the login throttle keys on the direct
# peer address, so a spoofed XFF header cannot rotate the throttle key.
DASHBOARD_TRUSTED_PROXIES = tuple(
    p.strip() for p in os.environ.get("STOCKLENS_TRUSTED_PROXIES", "").split(",") if p.strip()
)

MONITOR_CONFIG_FILE = DATA_DIR / "monitor.json"

# Files that live in the data folder. They used to be fixed at import time,
# so redirecting DATA_DIR alone left them on the real files (the v0.5 smoke
# run wrote to the real portfolio.db). Read them through data_path().
PORTFOLIO_INTEL_CONFIG = DATA_DIR / "portfolio_intel.json"   # v0.8 §3.2 thresholds
_DERIVED = {"PORTFOLIO_DB": "portfolio.db", "ALERTS_DB": "alerts.db",
            "MONITOR_CONFIG_FILE": "monitor.json",
            "PORTFOLIO_INTEL_CONFIG": "portfolio_intel.json"}
_DERIVED_DEFAULTS = {k: globals()[k] for k in _DERIVED}


def data_path(attr: str) -> Path:
    """Current path of a data-folder file: an explicit override of
    ``config.<attr>`` wins; otherwise it follows ``config.DATA_DIR`` as it is
    NOW (resolved at call time, not at import)."""
    current = globals()[attr]
    if Path(current) != Path(_DERIVED_DEFAULTS[attr]):
        return Path(current)
    return Path(DATA_DIR) / _DERIVED[attr]

# Staleness classification thresholds (seconds since fetch). Documented in
# docs/data-sources.md; the dashboard labels every quote with one of these.
REALTIME_MAX_AGE = 120    # finnhub real-time-ish quote
DELAYED_MAX_AGE = 900     # Yahoo intraday quotes may lag up to 15 minutes
STALE_MAX_AGE = 3600      # anything older is stale