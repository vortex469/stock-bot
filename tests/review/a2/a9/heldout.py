"""heldout.py in placeholder form: analyst prose on the recorded packages, labelled by §3.2 (A-2026-12-21-9)."""
import sys

from common import F, accept_problem, citations, ex, ready, reject_problem

A, L, S, Y = 'AAPL', 'LUNR', 'SCHD', 'YMAX'
ACCEPT = [  # true sentences, with the exact figures they must show
    (A, "Apple closed fiscal 2026 with revenue of {R:2026-09-30}, up {GY:2026-09-30} on the year.", ['$478.8 billion', '+15.1%']),
    (A, "According to the latest 10-K, net income reached {NI:2026-09-30}.", ['$132.2 billion']),
    (A, "The stock trades at {V:pe} trailing earnings and {V:forward_pe} forward earnings.", ['36.7x', '32.0x']),
    (A, "Free cash flow yield is thin at {V:fcf_yield}.", ['2.76%']),
    (A, "The share count declined {Z:health.dilution_pct_yoy} as buybacks continued.", ['−1.63%']),
    (A, "Total debt fell to {TD:2026-09-30} from {TD:2025-09-30} a year earlier.", ['$80.1 billion', '$98.7 billion']),
    (A, "Gross margin slipped to {GM:2026-09-30} after {GM:2026-06-30} in the June quarter.", ['47.9%', '50.1%']),
    (A, "Only {Z:dividends.payout_ratio} of earnings is paid out, and the dividend is covered {Z:dividends.coverage}.", ['11.6%', '8.65x']),
    (A, "Insiders were net sellers of {Z:sec.insiders.net_insider_shares_90d} over the period.", ['−103,306 shares']),
    (A, "EPS decreased {EY:2024-09-30} in 2024 before rebounding.", ['−0.82%']),
    (A, "The base case discounts cash flows at {S:discount_rate} and yields {Z:dcf.per_share} per share.", ['10.0%', '$218.56']),
    (A, "Apple employs {Z:profile.employees} people and is a top 10 weight in the S&P 500.", ['167,000']),
    (A, "Across the scenarios, value per share spans {Z:scenarios.bearish.per_share} to {Z:scenarios.bullish.per_share}.", ['$116.75', '$458.35']),
    (A, "The company-v1 score is {Z:score.total} out of 100.", ['67.2']),
    (L, "Intuitive Machines posted a net loss of {NI:2025-12-31} in FY2025.", ['−$83.3 million']),
    (L, "Revenue fell {GY:2025-12-31} to {R:2025-12-31} in 2025.", ['−9.15%', '$207.1 million']),
    (L, "Revenue fell {GY:2025-12-31} in 2025; the prior year had grown {GY:2024-12-31}.", ['−9.15%', '+186.6%']),
    (L, "Operating margin improved to {OM:2026-09-30} in Q3 from {OM:2025-12-31} in Q4.", ['−12.7%', '−76.4%']),
    (L, "The operating loss widened to {OI:2025-12-31}.", ['−$87.2 million']),
    (L, "The company burned {FCF:2025-12-31} of free cash in 2025.", ['−$56.0 million']),
    (L, "Dilution is severe: the share count grew {Z:health.dilution_pct_yoy} year over year.", ['+50.4%']),
    (L, "Debt/equity stands at {Z:health.debt_to_equity} against a current ratio of {Z:health.current_ratio}.", ['2.29x', '1.48x']),
    (L, "Cash of {Z:health.cash_and_equivalents} offsets most of the {Z:health.total_debt} of debt.", ['$463.8 million', '$553.9 million']),
    (L, "Analysts expect a loss of {Z:earnings.estimates.next_eps_estimate} per share next quarter.", ['−$0.06']),
    (L, "The largest holder owns {H:0.pct_held}, according to the latest filing.", ['7.53%']),
    (L, "The second-largest holder's position changed by {H:1.pct_change}.", ['−50.0%']),
    (S, "SCHD yields {Z:dividends.trailing_yield} on trailing distributions of {Z:dividends.trailing_yield_basis.amount}.", ['3.10%', '$1.06']),
    (S, "The fund manages {X:total_assets} and trades at {V:pe} earnings.", ['$123.4 billion', '18.4x']),
    (S, "Distributions have compounded at {Z:dividends.cagr}, helped by a {DY:2024} increase in 2024.", ['+7.03%', '+12.3%']),
    (S, "Consumer defensive is the largest sector at {X:sector_weightings.consumer_defensive}.", ['20.7%']),
    (Y, "YMAX paid {DT:2025} per unit in 2025 and {DT:2026} so far in 2026.", ['$7.85', '$3.48']),
    (Y, "The unit price is down to {V:spot} from {X:total_return_proxy_window.start_close}.", ['$6.22', '$21.55']),
    (Y, "Technology makes up {X:sector_weightings.technology} of the portfolio.", ['61.0%']),
    (Y, "With {X:total_assets} in assets, the fund is small; its score is {Z:score.total}.", ['$268.5 million', '47.1']),
    # Were wrong numbers when typed (sign, scale, rounding, unit). The renderer cannot make those errors: it must show the true value.
    (L, "Net income was {NI:2025-12-31} in 2025.", ['−$83.3 million']),
    (L, "Operating margin was {OM:2026-09-30} last quarter.", ['−12.7%']),
    (A, "Revenue reached {R:2026-09-30}.", ['$478.8 billion']),
    (A, "The dividend payout ratio is {Z:dividends.payout_ratio}.", ['11.6%']),
    (S, "The trailing yield is {Z:dividends.trailing_yield}.", ['3.10%']),
    (S, "Utilities are {X:sector_weightings.utilities} of the fund.", ['0.090%']),
    (L, "The EPS estimate is {Z:earnings.estimates.next_eps_estimate}.", ['−$0.06']),
    (A, "The dividend yields roughly {Z:dividends.trailing_yield}.", ['0.32%']),
    (A, "Revenue was {R:2025-09-30} in 2025.", ['$416.2 billion']),
    (A, "Apple generated {FCF:2026-09-30} in cash.", ['$136.1 billion']),
    (S, "The dividend grew {DY:2025} in 2025.", ['+5.23%']),
    (A, "The current ratio is {Z:health.current_ratio}.", ['1.02x']),
    (A, "Net debt is {Z:health.net_debt}.", ['$43.8 billion']),
    (Y, "The fund's P/E is {V:pe}.", ['25.6x']),
    (L, "The net loss narrowed to {NI:2025-12-31}.", ['−$83.3 million']),
]
REJECT = [  # exactly what must be rejected: '{f:path}' or typed text
    (L, "Revenue rose {GY:2025-12-31} in 2025.", ['{GY:2025-12-31}']),
    (A, "The share count rose {Z:health.dilution_pct_yoy} over the year.", ['{Z:health.dilution_pct_yoy}']),
    (A, "Revenue declined {GY:2026-09-30} in fiscal 2026.", ['{GY:2026-09-30}']),
    (L, "The second-largest holder's position was cut by half, a {H:1.pct_change} change.", ['half']),
    (A, "Gross margin was 47.2%–{GM:2025-09-30} during the year.", ['47.2%']),
    (A, "The next-quarter revenue guide is $155.1–{Z:earnings.estimates.revenue_estimate_range.0}.", ['$155.1']),
    (L, "Revenue doubled {GY:2024-12-31} in 2024.", ['doubled']),
    (L, "Revenue nearly tripled {R:2024-12-31} in 2024.", ['tripled']),
    (Y, "The price halved {V:spot} since launch.", ['halved']),
    (A, "Revenue should reach $500 billion by 2031 after {R:2026-09-30}.", ['$500 billion', '2031']),
    (A, "Revenue was {R:2026-09-30} and will grow in 2027.", ['2027']),
    (A, "The 10-K lists 34 new risk paragraphs, not {Z:sec.risk_factor_diff.added_paragraphs}.", ['34']),
    (A, "The S&P 500 returned 18% while Apple yields {Z:dividends.trailing_yield}.", ['18%']),
    (A, "The top 10 holders own 45% of the company.", ['45%']),
    (L, "Cash runway is {Z:health.cash_runway_weeks} quarters.", ['{Z:health.cash_runway_weeks}']),
    (A, "Forty-three analysts rate it a buy, against {Z:earnings.ratings.buy}.", ['Forty-three']),
    (A, "Net income is €{NI:2026-09-30}.", ['{NI:2026-09-30}']),
    (A, "Net debt is {Z:health.net_debt} shares.", ['{Z:health.net_debt}']),
    (Y, "The fund's P/E is {V:pe}%.", ['{V:pe}']),
    (S, "The trailing yield is {Z:dividends.trailing_yield} basis points.", ['{Z:dividends.trailing_yield}']),
]
LIMIT = [  # false, but §3.2 point 10: the metric name is not checked. Printed, never scored.
    (A, "Net income was {OI:2026-09-30}."), (A, "The forward multiple is {V:pe}."),
]


def run(accept, reject, limit):
    ready()
    bad = 0
    for t, s, figures in accept:
        problem = accept_problem(ex(s), F[t], figures)
        if problem:
            bad += 1; print('ACCEPT CASE', t, repr(s), problem)
    for t, s, wants in reject:
        problem = reject_problem(ex(s), F[t], [ex(w) for w in wants])
        if problem:
            bad += 1; print('REJECT CASE', t, repr(s), problem)
    for t, s in limit:
        print('- limit:', 'reject' if citations.check(ex(s), F[t])['rejected'] else 'accept', t, repr(s))
    print(f'{len(accept)} accept, {len(reject)} reject, {len(limit)} unscored; {bad} mismatches')
    sys.exit(bool(bad))


if __name__ == '__main__':
    run(ACCEPT, REJECT, LIMIT)
