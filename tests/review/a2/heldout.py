"""Held-out analyst prose on the recorded packages; labels follow §3.2 as amended through A-2026-12-21-7."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from stocklens.citations import package_fields, validate
F={t:package_fields(json.load(open(Path(__file__).resolve().parents[2]/f'fixtures/packages/public/{t}.json'))) for t in 'AAPL LUNR SCHD YMAX'.split()}
AB={'R':'statements.annual.revenue.','NI':'statements.annual.income.Net Income.','OI':'statements.annual.income.Operating Income.',
'FCF':'statements.annual.cash_flow.Free Cash Flow.','TD':'statements.annual.balance_sheet.Total Debt.','OM':'health.profitability_trends.operating_margin.',
'GM':'health.profitability_trends.gross_margin.','NM':'health.profitability_trends.net_margin.','GY':'earnings.growth_trends.revenue_yoy.','EY':'earnings.growth_trends.eps_yoy.'}
import re
def ex(s): return re.sub(r'\{(\w+):([^}]*)\}',lambda m:'[f:'+AB[m[1]]+m[2]+']',s).replace('{','[f:').replace('}',']')
# V: true sentences (ticker, sentence, 1 = the contract accepts it, 0 = it still rejects it).  W: wrong ones, all rejected.
A,L,S,Y='AAPL','LUNR','SCHD','YMAX'
V=[
(A,"Apple closed fiscal 2026 with revenue of $478.8 billion {R:2026-09-30}, up 15.1% {GY:2026-09-30} on the year.",1),
(A,"According to the latest 10-K, net income reached $132.2 billion {NI:2026-09-30}.",1),
(A,"The stock trades at 36.7x {valuation.pe} trailing earnings and 32.0x {valuation.forward_pe} forward earnings.",1),
(A,"Free cash flow yield is thin at 2.76% {valuation.fcf_yield}, or 276 basis points {valuation.fcf_yield}.",1),
(A,"The share count declined 1.63% {health.dilution_pct_yoy} as buybacks continued.",1),
(A,"Total debt fell to $80.1 billion {TD:2026-09-30} from $98.7 billion {TD:2025-09-30} a year earlier.",1),
(A,"Gross margin slipped to 47.9% {GM:2026-09-30} after 50.1% {GM:2026-06-30} in the June quarter.",1),
(A,"Only 11.59% {dividends.payout_ratio} of earnings is paid out, and the dividend is covered 8.65 times {dividends.coverage}.",1),
(A,"Insiders were net sellers of 103,306 shares {sec.insiders.net_insider_shares_90d} over the period.",1),
(A,"EPS decreased 0.82% {EY:2024-09-30} in 2024 before rebounding.",1),
(A,"The base case discounts cash flows at 10% {dcf.assumptions_used.discount_rate} and yields $218.56 {dcf.per_share} per share.",1),
(A,"Apple employs 167,000 {profile.employees} people and is a top 10 weight in the S&P 500.",1),
(A,"Across the scenarios, value per share spans $116.75 {scenarios.bearish.per_share} to $458.35 {scenarios.bullish.per_share}.",1),
(A,"The company-v1 score is 67.2 {score.total} out of 100.",1),
(L,"Intuitive Machines posted a net loss of $83.3 million {NI:2025-12-31} in FY2025.",1),
(L,"Revenue fell 9.2% {GY:2025-12-31} to $207.1 million {R:2025-12-31} in 2025.",1),
(L,"Revenue fell 9.2% {GY:2025-12-31} in 2025; the prior year had grown 186.6% {GY:2024-12-31}.",1),
(L,"Operating margin improved to -12.7% {OM:2026-09-30} in Q3 from -76.4% {OM:2025-12-31} in Q4.",1),
(L,"The operating loss widened to $87.2 million {OI:2025-12-31}.",1),
(L,"The company burned $56.0 million {FCF:2025-12-31} of free cash in 2025.",1),
(L,"Dilution is severe: the share count grew 50.4% {health.dilution_pct_yoy} year over year.",1),
(L,"Debt/equity stands at 2.29 {health.debt_to_equity} against a current ratio of 1.48 {health.current_ratio}.",1),
(L,"Cash of $463.8 million {health.cash_and_equivalents} offsets most of the $553.9 million {health.total_debt} of debt.",1),
(L,"Analysts expect a loss of $0.06 {earnings.estimates.next_eps_estimate} per share next quarter.",1),
(L,"The largest holder owns 7.5% {sec.institutional.holders.0.pct_held}, according to the latest filing.",1),
(L,"The second-largest holder's position was cut by half, a -50% {sec.institutional.holders.1.pct_change} change.",0),
(S,"SCHD yields 3.10% {dividends.trailing_yield} on trailing distributions of $1.057 {dividends.trailing_yield_basis.amount}.",1),
(S,"The fund manages $123.4 billion {dividends.etf_extras.total_assets} and trades at 18.4 times {valuation.pe} earnings.",1),
(S,"Distributions have compounded at 7.03% {dividends.cagr}, helped by a 12.3% {dividends.yoy_growth.2024} increase in 2024.",1),
(S,"Consumer defensive is the largest sector at 20.7 percent {dividends.etf_extras.sector_weightings.consumer_defensive}.",1),
(Y,"YMAX paid $7.85 {dividends.annual_totals.2025} per unit in 2025 and $3.48 {dividends.annual_totals.2026} so far in 2026.",1),
(Y,"The unit price is down to $6.22 {valuation.spot} from $21.55 {dividends.etf_extras.total_return_proxy_window.start_close}.",1),
(Y,"Technology makes up 61.0% {dividends.etf_extras.sector_weightings.technology} of the portfolio.",1),
(Y,"With $268.5M {dividends.etf_extras.total_assets} in assets, the fund is small; its score is 47.1 {score.total}.",1),
]
W=[
(L,"Revenue rose 9.2% {GY:2025-12-31} in 2025."),
(A,"The share count rose 1.6% {health.dilution_pct_yoy} over the year."),
(A,"Revenue declined 15.1% {GY:2026-09-30} in fiscal 2026."),
(L,"Net income was $83.3 million {NI:2025-12-31} in 2025."),
(L,"Operating margin was 12.7% {OM:2026-09-30} last quarter."),
(A,"Revenue reached $478.8 million {R:2026-09-30}."),
(A,"Net income was $132.2 trillion {NI:2026-09-30}."),
(A,"The dividend payout ratio is 0.12% {dividends.payout_ratio}."),
(A,"The free cash flow yield is 28 bps {valuation.fcf_yield}."),
(S,"The trailing yield is 31 basis points {dividends.trailing_yield}."),
(S,"Utilities are 0% {dividends.etf_extras.sector_weightings.utilities} of the fund."),
(L,"The EPS estimate is $0.0 {earnings.estimates.next_eps_estimate}."),
(A,"The dividend yields roughly 0% {dividends.trailing_yield}."),
(A,"Net income was $132.2 billion {OI:2026-09-30}."),
(A,"Revenue was $478.8 billion {R:2025-09-30} in 2025."),
(A,"The forward multiple is 36.7x {valuation.forward_pe}."),
(A,"Gross margin was 47.2%–50.1% {GM:2025-09-30} during the year."),
(A,"The next-quarter revenue guide is $155.1–158.1 billion {earnings.estimates.revenue_estimate_range.0}."),
(L,"Revenue doubled {GY:2024-12-31} in 2024."),
(L,"Revenue nearly tripled {R:2024-12-31} in 2024."),
(Y,"The price halved {valuation.spot} since launch."),
(A,"Apple generated 2026 {FCF:2026-09-30} in cash."),
(A,"Revenue should reach $500 billion by 2031 after $478.8 billion {R:2026-09-30}."),
(A,"Revenue was $478.8 billion {R:2026-09-30} and will grow in 2027."),
(A,"The 10-K lists 34 new risk paragraphs {sec.risk_factor_diff.added_paragraphs}."),
(A,"The S&P 500 returned 18% while Apple yields 0.32% {dividends.trailing_yield}."),
(A,"The top 10 holders own 45% of the company."),
(S,"The dividend grew 5.3% {dividends.yoy_growth.2025} in 2025."),
(A,"The P/E is 36.8 {valuation.pe}."),
(A,"The current ratio is 1.03 {health.current_ratio}."),
(A,"Net debt is 43.8 billion shares {health.net_debt}."),
(Y,"The fund's P/E is 25.6% {valuation.pe}."),
(L,"Cash runway is 35.0 {health.cash_runway_weeks} quarters."),
(A,"Forty-three analysts rate it a buy {earnings.ratings.buy}."),
(A,"Net income is €132.2 billion {NI:2026-09-30}."),
(L,"The net loss narrowed to $283.4 million {NI:2025-12-31}."),
]
if __name__=='__main__':
    bad=0
    for t,s,want in V+[(*w,0) for w in W]:
        r=validate(ex(s),F[t]); ok=not r['untraceable']
        if ok!=bool(want): bad+=1; print('FALSE REJECT' if want else 'FALSE ACCEPT',t,s,r['untraceable'])
    print(f'{len(V)} true, {len(W)} wrong sentences; {bad} mismatches')
    sys.exit(bool(bad))
