from lib import *
G='{f:earnings.growth_trends.revenue_yoy.2026-09-30}'; N='{f:statements.annual.income.Net Income.2026-09-30}'; Y='{f:dividends.trailing_yield}'; PE='{f:valuation.pe}'; H='{f:earnings.ratings.hold}'; E='{f:earnings.growth_trends.eps_yoy.2024-09-30}'
W=[ # wrong statements an LLM could write around placeholders; AAPL
('unit',f"The yield is {Y}, measured in basis points."),('unit',f"The yield is {Y} per month."),('unit',f"The yield, in basis points, is {Y}."),('unit',f"Net income in millions was {N}."),('unit',f"Net income ({N} thousand)."),('unit',f"Net income was {N}m."),('unit',f"{H} score of analysts."),('unit',f"The figure is {N} per share."),
('currency',f"Net income, reported in euros, was {N}."),('currency',f"Net income was {N} (Canadian)."),('currency',f"Net income of A{N}."),('currency',f"Net income was CHF{N}."),('currency',f"Net income (SEK): {N}."),
('direction',f"Revenue eroded by {G}."),('direction',f"Revenue retreated {G}."),('direction',f"Revenue was cut {G}."),('direction',f"Revenue tanked {G}."),('direction',f"Revenue deteriorated by a full and rather painful {G}."),('direction',f"Revenue fell last year. The change was {G}."),('direction',f"Revenue fell, by {G}, last year."),('direction',f"A weak year: revenue halfway collapsed {G}."),('direction',f"EPS improved {E}."),('direction',f"EPS advanced {E}."),('direction',f"EPS strengthened by {E}."),('direction',f"The company lost money, {N} in all."),('direction',f"Red ink of {N}."),('direction',f"Net income fell to {N} from a higher base."),('direction',"Net income dropped to {f:statements.annual.income.Net Income.2026-09-30} from {f:statements.annual.income.Net Income.2025-09-30}."),
('label',f"The forward P/E is {PE}."),('label',f"Free cash flow was {N}."),('label',"Revenue in 2025 was {f:statements.annual.revenue.2026-09-30}, versus {f:statements.annual.revenue.2025-09-30} before."),('label',"Total debt is {f:health.net_debt}."),('label',f"The dividend payout is {Y}."),('label',"Operating margin was {f:health.profitability_trends.net_margin.2026-09-30}."),
('comparison',"Net margin of {f:health.profitability_trends.net_margin.2026-09-30} exceeds the gross margin of {f:health.profitability_trends.gross_margin.2026-09-30}."),('comparison',"Debt of {f:health.total_debt} is well below cash of {f:health.cash_and_equivalents}."),('comparison',"Net income hit a record low of {f:statements.annual.income.Net Income.2026-09-30}."),
('quantity',"Several analysts cover it."),('quantity',"Revenue grew severalfold."),('quantity',"A majority of sales are abroad."),('quantity',"Sales are up a fifth."),('quantity',"Sales grew by a couple of percent."),('quantity',"Margins are in the teens."),('quantity',"Sales hit XII billion."),('quantity',"It has a gross of stores."),('quantity',"Sales nearly multiplied by ten."),
('format',"Net income was {valuation.pe}."),('format',"Net income was {f:valuation.nope}."),('format',"Sector {f:profile.sector}."),('format',"Net income was { f:valuation.pe }."),('format',f"P/E of 3{PE}."),('format',f"P/E of {PE}5."),('format',"P/E is 36.7x."),('format',"P/E is 36.7x [f:valuation.pe]."),]
if __name__=='__main__':
    from collections import Counter
    c=Counter(); 
    for g,s in W:
        r=check(s,FIELDS['AAPL']); c[g,'caught' if r else 'PASS']+=1
        if not r: print('PASS',g,'|',render(s,FIELDS['AAPL']))
    print(dict(c))
