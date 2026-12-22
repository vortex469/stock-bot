"""Second held-out set (written for the review of 1790b1b, before reading that code).

T: true sentences, no violations. W: (ticker, sentence, written values that must be flagged and nothing else).
Labels follow §3.2 as amended through A-2026-12-21-8."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from heldout import F, AB
from stocklens.citations import validate
AB=dict(AB,GP='statements.annual.income.Gross Profit.',DT='dividends.annual_totals.',DY='dividends.yoy_growth.',X='dividends.etf_extras.',H='sec.institutional.holders.',V='valuation.',PT='earnings.price_targets.',S='dcf.assumptions_used.',Z='')
def ex(s): return re.sub(r'\{(\w+):([^}]*)\}',lambda m:'[f:'+AB[m[1]]+m[2]+']',s)
A,L,S,Y='AAPL','LUNR','SCHD','YMAX'
T=[
(A,"Gross profit climbed to $233.6bn {GP:2026-09-30}, while total debt dropped steadily to $80.1bn {TD:2026-09-30}."),
(A,"EPS growth swung from a 0.82% {EY:2024-09-30} decline in 2024 to a 22.7% {EY:2025-09-30} gain in 2025."),
(A,"Free cash flow went from $108.8 billion {FCF:2024-09-30} to $98.8 billion {FCF:2025-09-30} and then to $136.1 billion {FCF:2026-09-30}."),
(A,"Vanguard-style holders are active: the fifth-largest raised its stake 13.7% {H:4.pct_change}, while the largest holder's stake changed by −0.51% {H:0.pct_change}."),
(A,"The model assumes ten {S:years} years of growth at 10% {S:growth_rate} and 2.5% {S:terminal_growth} thereafter."),
(A,"There has been a streak of zero {Z:health.distress.negative_fcf_streak} negative-FCF quarters."),
(A,"Twenty {Z:earnings.ratings.buy} analysts say buy, twelve {Z:earnings.ratings.hold} say hold."),
(A,"The mean target of $350.33 {PT:mean} sits between $250 {PT:low} and $425 {PT:high}."),
(A,"The FY2026 10-K shows operating income of **$158.1 billion** {OI:2026-09-30}."),
(A,"Net insider activity was (103,306) shares {Z:sec.insiders.net_insider_shares_90d}."),
(L,"Free cash outflow was $67.7 million {FCF:2024-12-31} in 2024, easing to an outflow of $56.0 million {FCF:2025-12-31} in 2025."),
(L,"Interest coverage is a negative 7.56x {Z:health.interest_coverage}."),
(L,"The net loss fell sharply to $83.3 million {NI:2025-12-31} from a loss of $283.4 million {NI:2024-12-31}."),
(L,"Net sellers unloaded 154,398 shares {Z:sec.insiders.net_insider_shares_90d}."),
(L,"Operating margin of (30.2%) {OM:2025-09-30} compares with (12.7)% {OM:2026-09-30} now."),
(L,"Total debt jumped to $372.2 million {TD:2025-12-31} from $37.4 million {TD:2024-12-31}, and cash runway is 35.0 {Z:health.cash_runway_quarters} quarters."),
(L,"Nine {Z:earnings.ratings.buy} analysts rate it a buy, with a high target of $38 {PT:high}."),
(L,"Free cash flow yield is −6.95% {V:fcf_yield}; quarterly cash burn is $13.3 million {Z:health.cash_burn_quarterly}."),
(S,"As of December 21, 2026 the fund yielded 3.10% {Z:dividends.trailing_yield}, or 310 bps {Z:dividends.trailing_yield}."),
(S,"Healthcare is 18.1 per cent {X:sector_weightings.healthcare}, energy 14.7% {X:sector_weightings.energy}, and real estate 0% {X:sector_weightings.realestate}."),
(S,"SCHD scores 89.2 {Z:score.total} out of 100, with four {Z:dividends.trailing_yield_basis.payments} payments in the past year."),
(S,"The total-return proxy is 51.4% {X:total_return_proxy} on distributions of $4.84 {X:total_return_proxy_window.distributions}."),
(Y,"YMAX fell from $21.55 {X:total_return_proxy_window.start_close} to $6.22 {X:total_return_proxy_window.end_close}, yet paid $18.82 {X:total_return_proxy_window.distributions} in distributions."),
(Y,"Distributions rose 4.8% {DY:2025} in 2025 to $7.85 {DT:2025}."),
(Y,"Assets are USD 268.5 million {X:total_assets}, and the largest holding is 14.0% {X:top_holdings.0.pct}."),
]
W=[
# signs / direction
(A,"EPS grew 0.82% {EY:2024-09-30} in fiscal 2024.",["0.82%"]),
(A,"The largest holder added 0.51% {H:0.pct_change} to its stake.",["0.51%"]),
(A,"EPS fell 22.7% {EY:2025-09-30} in 2025.",["22.7%"]),
(L,"Revenue gained 7.4% {GY:2023-12-31} in 2023.",["7.4%"]),
(L,"Interest coverage is 7.56x {Z:health.interest_coverage}.",["7.56x"]),
(L,"Free cash flow yield is +6.95% {V:fcf_yield}.",["+6.95%"]),
(L,"Free cash flow was $67.7 million {FCF:2024-12-31} in 2024.",["$67.7 million"]),
(L,"Operating margin rose sharply to 12.7% {OM:2026-09-30}.",["12.7%"]),
(L,"Operating margin fell to 21.3% {OM:2026-03-31}.",["21.3%"]),
(Y,"Distributions dropped 4.8% {DY:2025} in 2025.",["4.8%"]),
(S,"The payout shrank −5.2% {DY:2025} in 2025.",["−5.2%"]),
(A,"Net income came in at –$132.2 billion {NI:2026-09-30}.",["–$132.2 billion"]),
(A,"Free cash burn was $136.1 billion {FCF:2026-09-30}.",["$136.1 billion"]),
# parentheses
(A,"Net income was ($132.2 billion) {NI:2026-09-30}.",["$132.2 billion"]),
(A,"Gross margin was (47.9%) {GM:2026-09-30}.",["47.9%"]),
(L,"Total debt was $(372.2) million {TD:2025-12-31}.",["372.2"]),
(L,"Net loss was ($8.33 million) {NI:2025-12-31}.",["$8.33 million"]),
# scale
(A,"Free cash flow was $136.1mn {FCF:2026-09-30}.",["$136.1mn"]),
(S,"The fund holds $123.4 million {X:total_assets}.",["$123.4 million"]),
(S,"The fund holds $1.23 trillion {X:total_assets}.",["$1.23 trillion"]),
(Y,"Assets total $2.7 billion {X:total_assets}.",["$2.7 billion"]),
(S,"Energy is .147% {X:sector_weightings.energy} of the fund.",[".147%"]),
(S,"Energy is 147 bps {X:sector_weightings.energy} of the fund.",["147 bps"]),
(A,"Coverage is 865% {V:pe}.",["865%"]),
(A,"The terminal growth rate is .025% {S:terminal_growth}.",[".025%"]),
(L,"Insiders hold 0.049% {Z:sec.institutional.insiders_pct}.",["0.049%"]),
(S,"Healthcare weighs 18.1 pp {X:sector_weightings.healthcare}.",["18.1 pp"]),
(A,"Apple has 167 {Z:profile.employees} employees.",["167"]),
# currency
(A,"Net income reached £132.2bn {NI:2026-09-30}.",["£132.2bn"]),
(A,"Net income reached 132.2 billion euros {NI:2026-09-30}.",["132.2 billion"]),
(A,"Net income reached JPY 132.2 billion {NI:2026-09-30}.",["JPY 132.2 billion"]),
(A,"Net income reached A$132.2 billion {NI:2026-09-30}.",["$132.2 billion"]),
(A,"Net income reached HK$132.2 billion {NI:2026-09-30}.",["$132.2 billion"]),
(A,"Net income reached CHF132.2 billion {NI:2026-09-30}.",["132.2 billion"]),
(A,"Net income reached ₹132.2 billion {NI:2026-09-30}.",["132.2 billion"]),
(A,"The P/E is $36.72 {V:pe}.",["$36.72"]),
# levels to/from
(A,"Total debt fell to $98.7 billion {TD:2026-09-30} from $80.1 billion {TD:2025-09-30}.",["$98.7 billion","$80.1 billion"]),
(Y,"The price is down to $6.32 {V:spot}.",["$6.32"]),
(L,"The net loss widened to $83.3 million {NI:2024-12-31}.",["$83.3 million"]),
(A,"Gross margin slipped from 50.1% {GM:2026-06-30} to 47.8% {GM:2026-09-30}.",["47.8%"]),
# wrong path / kind
(A,"Free cash flow hit $136.1 billion {FCF:2025-09-30}.",["$136.1 billion"]),
(A,"The forward P/E is 32.0x {V:pe}.",["32.0x"]),
(L,"Price/sales is 2.75x {V:pb}.",["2.75x"]),
(S,"The yield is 3.10% {Z:dividends.yield_ttm}.",["3.10%"]),
(A,"Buy ratings number 12 {Z:earnings.ratings.buy}.",["12"]),
(A,"Net debt is $80.1 billion {Z:health.net_debt}.",["$80.1 billion"]),
(A,"Added paragraphs: 29% {Z:sec.risk_factor_diff.added_paragraphs}.",["29%"]),
# number words
(A,"Thirty {Z:earnings.ratings.buy} analysts rate it a buy.",["Thirty"]),
(A,"Debt is zero {TD:2026-09-30}.",["zero"]),
(L,"Debt rose tenfold in 2025, ending at $372.2 million {TD:2025-12-31}.",["tenfold"]),
(A,"Net income has quadrupled {NI:2026-09-30} since 2016.",["quadrupled","2016"]),
(A,"The company faces three dozen lawsuits.",["three dozen"]),
(L,"It has zero debt and nine {Z:earnings.ratings.buy} buy ratings.",["zero"]),
(L,"Revenue tripled in 2024.",["tripled","2024"]),
(S,"The dividend has sextupled since launch.",["sextupled"]),
(S,"Five {Z:dividends.trailing_yield_basis.payments} payments were made.",["Five"]),
(A,"Earnings grew twofold.",["twofold"]),
(A,"The assumption spans eleven {S:years} years.",["eleven"]),
(A,"Services margins are seventy-five percent.",["seventy-five percent"]),
# dates
(S,"As of December 20, 2026, the yield was 3.10% {Z:dividends.trailing_yield}.",["December 20, 2026"]),
(A,"For the year ended September 28, 2026, revenue was $478.8 billion {R:2026-09-30}.",["September 28, 2026"]),
(A,"At 2026-09-29 revenue stood at $478.8 billion {R:2026-09-30}.",["2026-09-29"]),
(A,"In 2028 margins of 47.9% {GM:2026-09-30} should hold.",["2028"]),
(A,"Revenue of $478.8 billion {R:2026-09-30} is due for release on January 28, 2027.",["January 28, 2027"]),
# exemption abuse
(A,"The score is 76.2 {Z:score.total} out of 100.",["76.2"]),
(A,"Of its suppliers, 40 out of 100 are in China.",["40","100"]),
(A,"Form 4s covered 350 sales.",["350"]),
(A,"In the first half sales rose 12%.",["12%"]),
(A,"The company-v1 score fell 9 points.",["9"]),
(A,"The top 10 suppliers get 60% of spend; the S&P 500 is up 18%.",["60%","18%"]),
# several claims, one wrong
(A,"Revenue rose 15.1% {GY:2026-09-30} to $478.8 billion {R:2026-09-30}, net income reached $123.2 billion {NI:2026-09-30} and free cash flow $136.1 billion {FCF:2026-09-30}.",["$123.2 billion"]),
(A,"At 36.7x {V:pe} trailing, 32.0x {V:forward_pe} forward and 10.3x {V:ev_ebitda} EV/EBITDA, the stock is not cheap.",["10.3x"]),
(L,"Revenue fell 9.2% {GY:2025-12-31} to $207.1 million {R:2025-12-31}, and the operating loss of $87.2 million {OI:2025-12-31} exceeded the net loss of $83.9 million {NI:2025-12-31}.",["$83.9 million"]),
(L,"Cash of $463.8 million {Z:health.cash_and_equivalents} and debt of $553.9 million {Z:health.total_debt} leave net cash of $90.1 million.",["$90.1 million"]),
(S,"Consumer defensive at 20.7% {X:sector_weightings.consumer_defensive}, healthcare at 18.1% {X:sector_weightings.healthcare} and technology at 14.7% {X:sector_weightings.technology} lead.",["14.7%"]),
(Y,"It paid $7.49 {DT:2024} in 2024, $7.85 {DT:2025} in 2025 and $3.84 {DT:2026} in 2026.",["$3.84"]),
(A,"Margins: gross 47.9% {GM:2026-09-30}, operating 31.1% {OM:2026-09-30}, net 28.6% {NM:2026-09-30}.",["28.6%"]),
(L,"The high target is $38 {PT:high}, the low $13 {PT:low}, the median $24 {PT:median}.",["$24"]),
(L,"Revenue grew 186.6% {GY:2024-12-31} in 2024 and 9.2% {GY:2025-12-31} in 2025.",["9.2%"]),
(A,"Net income of $132.2 billion [f:net income of $132.2 billion] was a record.",["$132.2 billion"]),
(A,"Net income of $132.2 billion {NI:2026-09-30} was a record [f:up 40% on the year].",[""]),
]
def same(want,got):
    if not want or not got: return want==got  # '' is a bad citation marker, not a number
    want=want.lstrip('$–−+'); return want in got or got in want
if __name__=='__main__':
    bad=0
    for t,s,want in [(*x,[]) for x in T]+W:
        r=validate(ex(s),F[t]); got=[v['written'] for v in r['untraceable']]
        if all(any(same(w,g) for g in got) for w in want) and all(any(same(w,g) for w in want) for g in got): continue
        bad+=1; print('FALSE REJECT' if not want else 'FALSE ACCEPT' if not got else 'WRONG CLAIM FLAGGED',t,s,'want',want,'got',r['untraceable'])
    print(f'{len(T)} true, {len(W)} wrong sentences; {bad} mismatches')
    sys.exit(bool(bad))
