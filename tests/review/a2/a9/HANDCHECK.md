# Hand check of the rendering oracle

62 values, read by the reviewer (Claude Code, 2026-12-22) off the real dashboard pages (`#/company/…`, `#/intel`), served
on a private port from the same recordings, and compared by eye with the oracle. All agree. The formats differ on purpose:
the dashboard uses K/M/B/T and its own decimals.

The dashboard shows no zero money amount and no split factor. Checked against the JSON instead: `earnings.surprises.3.surprise_usd`
0.0 is `$0`, and `split_factor` 4.0 is `4.00x` (Apple's 4-for-1 split of 2020).

| Recording | Field | Kind | Stored | Dashboard | Oracle |
|---|---|---|---|---|---|
| public-AAPL | `statements.annual.revenue.2026-09-30` | money | 478834000000.0 | $478.83B | `$478.8 billion` |
| public-AAPL | `statements.annual.income.Net Income.2024-09-30` | money | 93736000000.0 | $93.74B | `$93.7 billion` |
| public-AAPL | `statements.annual.balance_sheet.Working Capital.2025-09-30` | money | -17674000000.0 | −$17.67B | `−$17.7 billion` |
| public-AAPL | `statements.annual.cash_flow.Capital Expenditure.2026-09-30` | money | -9041000000.0 | −$9.04B | `−$9.04 billion` |
| public-AAPL | `dcf.equity_value` | money | 3176185999999.9995 | $3.18T | `$3.18 trillion` |
| public-AAPL | `scenarios.bullish.enterprise_value` | money | 6704672166609.588 | $6.70T | `$6.70 trillion` |
| public-AAPL | `scenarios.bearish.per_share` | money | 116.74693503136555 | $116.75 | `$116.75` |
| public-AAPL | `valuation.spot` | money | 338.93 | $338.93 | `$338.93` |
| public-AAPL | `health.cash_burn_quarterly` | money | 36274250000.0 | no burn: OCF +$36.27B/q | `$36.3 billion` |
| public-AAPL | `earnings.estimates.next_revenue_estimate` | money | 156576228620.0 | $156.58B | `$156.6 billion` |
| public-AAPL | `dividends.annual_totals.2025` | money | 1.03 | $1.0300 | `$1.03` |
| public-AAPL | `statements.annual.derived.earnings_growth.2024-09-30` | pct percentage_points | -3.36 | -3.4% | `−3.36%` |
| public-AAPL | `earnings.growth_trends.eps_yoy.2024-09-30` | pct percentage_points | -0.8157 | -0.8% | `−0.82%` |
| public-AAPL | `earnings.growth_trends.revenue_yoy.2026-09-30` | pct percentage_points | 15.0598 | +15.1% | `+15.1%` |
| public-AAPL | `health.dilution_pct_yoy` | pct percentage_points | -1.6313 | -1.63% | `−1.63%` |
| public-AAPL | `dividends.trailing_yield` | pct percentage_points | 0.3157 | 0.32% | `0.32%` |
| public-AAPL | `dividends.cagr` | pct percentage_points | 4.2154 | 4.2% | `+4.22%` |
| public-AAPL | `dividends.payout_ratio` | pct fraction | 0.1159 | 0.116 (a fraction) | `11.6%` |
| public-AAPL | `valuation.fcf_yield` | pct fraction | 0.02762338421299593 | 2.76% | `2.76%` |
| public-AAPL | `sec.institutional.insiders_pct` | pct fraction | 0.01686 | 1.7% | `1.69%` |
| public-AAPL | `sec.institutional.holders.0.pct_held` | pct fraction | 0.0796 | 7.96% | `7.96%` |
| public-AAPL | `score.weights_used.dividend_sustainability` | pct fraction | 0.05 | 5.0% | `5.00%` |
| public-AAPL | `valuation.pe` | ratio | 36.720478 | 36.7 | `36.7x` |
| public-AAPL | `valuation.pb` | ratio | 43.94022961933395 | 43.94 | `43.9x` |
| public-AAPL | `health.quick_ratio` | ratio | 0.9376 | 0.94 | `0.94x` |
| public-AAPL | `dividends.coverage` | ratio | 8.6544 | 8.65 | `8.65x` |
| public-AAPL | `score.total` | count | 67.20861085764136 | 67.2 | `67.2` |
| public-AAPL | `profile.employees` | count | 167000.0 | 167,000 | `167,000` |
| public-AAPL | `earnings.ratings.hold` | count | 12.0 | ×12 | `12` |
| public-AAPL | `sec.risk_factor_diff.added_sentences` | count | 259 | +259 (count added) | `259` |
| public-AAPL | `sec.insiders.net_insider_shares_90d` | count | -103306.0 | -103.3K | `−103,306 shares` |
| public-AAPL | `sec.institutional.holders.1.shares` | count | 955227784.0 | 955.23M | `955,227,784 shares` |
| public-AAPL | `dcf.assumptions_used.terminal_growth` | pct fraction | 0.025 | 2.5% | `2.50%` |
| public-LUNR | `statements.annual.income.Net Income.2025-12-31` | money | -83294000.0 | −$83.3M | `−$83.3 million` |
| public-LUNR | `statements.annual.income.Net Income.2023-12-31` | money | 61762000.0 | $61.8M | `$61.8 million` |
| public-LUNR | `statements.annual.balance_sheet.Stockholders Equity.2024-12-31` | money | -1003272000.0 | −$1.00B | `−$1.00 billion` |
| public-LUNR | `statements.annual.cash_flow.Operating Cash Flow.2022-12-31` | money | 784000.0 | $784.0K | `$784,000.00` |
| public-LUNR | `health.cash_burn_quarterly` | money | -13250250.0 | burn $13.3M/q | `−$13.3 million` |
| public-LUNR | `health.interest_coverage` | ratio | -7.5571 | -7.56 | `−7.56x` |
| public-LUNR | `health.cash_runway_quarters` | count | 35.0039 | 35.0 q | `35.0` |
| public-LUNR | `valuation.fcf_yield` | pct fraction | -0.06948993867503671 | -6.95% | `−6.95%` |
| public-LUNR | `health.dilution_pct_yoy` | pct percentage_points | 50.4062 | 50.41% | `+50.4%` |
| public-LUNR | `score.component_scores.valuation` | count | 0.0 | 0 | `0` |
| public-LUNR | `historical.coverage.pe` | pct percentage_points | 0.0 | 0% | `0%` |
| public-LUNR | `earnings.growth_trends.revenue_yoy.2024-12-31` | pct percentage_points | 186.6086 | 186.6% | `+186.6%` |
| public-SCHD | `valuation.spot` | money | 34.085 | $34.09 | `$34.09` |
| public-SCHD | `dividends.etf_extras.total_assets` | money | 123371577344.0 | $123.37B | `$123.4 billion` |
| public-SCHD | `dividends.etf_extras.total_return_proxy` | pct fraction | 0.514371 | 51.4% | `51.4%` |
| public-SCHD | `dividends.etf_extras.top_holdings.0.pct` | pct fraction | 0.045671802 | 4.57% | `4.57%` |
| public-SCHD | `dividends.yoy_growth.2024` | pct percentage_points | 12.2645 | +12.3% | `+12.3%` |
| public-YMAX | `score.components.holdings_diversification.score` | count | 0.0 | 0 | `0` |
| public-YMAX | `dividends.etf_extras.sector_weightings.technology` | pct fraction | 0.6099 | 61.0% | `61.0%` |
| public-YMAX | `dividends.etf_extras.total_return_proxy_window.start_close` | money | 21.55 | $21.55 | `$21.55` |
| intel | `intel.allocation.total_value` | money | 19660.0 | $19,660.00 | `$19,660.00` |
| intel | `intel.concentration.hhi` | ratio | 0.340301 | 0.340 | `0.34` |
| intel | `intel.concentration.effective_holdings` | count | 2.9386 | 2.94 | `2.94` |
| intel | `intel.allocation.lookthrough.stocks.2.direct_pct` | pct percentage_points | 0.0 | 0.00% | `0%` |
| intel | `intel.risk.beta_vs_spy` | ratio | 0.8207 | 0.82 | `0.82` |
| intel | `intel.risk.max_drawdown.pct` | pct percentage_points | -15.8658 | -15.87% | `−15.9%` |
| intel | `intel.risk.worst_quarter.return_pct` | pct percentage_points | -11.594 | -11.59% | `−11.6%` |
| intel | `intel.performance.portfolio.twr_pct` | pct percentage_points | 25.0586 | +25.06% | `25.1%` |
| intel | `intel.income.forward.high` | money | 5600.0 | $5,600.00 | `$5,600.00` |
