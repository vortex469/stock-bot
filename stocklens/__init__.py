"""stocklens — local stock analysis engine for the Hermes stock-analyst skill.

All market data is fetched live from public sources (Yahoo Finance via
yfinance, optionally Finnhub) and SEC EDGAR. This package never fabricates
data: missing values are returned as NaN/None and reported as unavailable.
"""

__version__ = "0.8.0"