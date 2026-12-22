"""Placeholder probes: the reviewer's A-9 probes, labelled by §3.2 as amended by A-2026-12-21-9.

REJECT: must be rejected. ACCEPT: must pass and render the given pattern.
LIMIT: false or vague wording that §3.2 point 10 does not claim to catch, or a case the
contract leaves open; printed, never scored.

Expects in stocklens.citations:
  check(text, fields)  -> {'placeholders': n, 'rejected': [{'reason', 'written', 'path'}]}
  render(text, fields) -> text with each placeholder replaced by its value and citation
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from heldout import F
from stocklens import citations

A, L, S, Y = 'AAPL', 'LUNR', 'SCHD', 'YMAX'
AB = {'G': 'earnings.growth_trends.revenue_yoy.2026-09-30', 'E': 'earnings.growth_trends.eps_yoy.2024-09-30',
      'N': 'statements.annual.income.Net Income.2026-09-30', 'N25': 'statements.annual.income.Net Income.2025-09-30',
      'LN23': 'statements.annual.income.Net Income.2023-12-31', 'LN24': 'statements.annual.income.Net Income.2024-12-31',
      'LN25': 'statements.annual.income.Net Income.2025-12-31', 'LG24': 'earnings.growth_trends.revenue_yoy.2024-12-31',
      'LG25': 'earnings.growth_trends.revenue_yoy.2025-12-31', 'R26': 'statements.annual.revenue.2026-09-30',
      'R25': 'statements.annual.revenue.2025-09-30', 'GM': 'health.profitability_trends.gross_margin.2026-09-30',
      'GM25': 'health.profitability_trends.gross_margin.2025-09-30', 'NM': 'health.profitability_trends.net_margin.2026-09-30',
      'Y': 'dividends.trailing_yield', 'PE': 'valuation.pe', 'FPE': 'valuation.forward_pe', 'H': 'earnings.ratings.hold',
      'ND': 'health.net_debt', 'TD': 'health.total_debt', 'CASH': 'health.cash_and_equivalents', 'EMP': 'profile.employees',
      'QR': 'health.quick_ratio', 'SC': 'score.total', 'RE': 'dividends.etf_extras.sector_weightings.realestate',
      'T0': 'dividends.etf_extras.top_holdings.0.pct', 'T1': 'dividends.etf_extras.top_holdings.1.pct',
      'SH': 'sec.insiders.filings.0.transactions.0.shares'}


def ex(s):
    """<G> is short for {f:<path>}; anything else is literal."""
    return re.sub(r'<(\w+)>', lambda m: '{f:' + AB[m[1]] + '}' if m[1] in AB else m[0], s)


REJECT = [('unit', A, x) for x in [
    'The yield is <Y> bp.', 'The yield is <Y> basis point.', 'A <Y> basis-point yield.', 'The yield is <Y>\nbasis points.',
    'The yield is <Y><Y> basis points.', 'The yield is <Y> (basis points).', 'The yield is <Y>\u200abasis points.',
    'The yield is **<Y>** basis points.', 'The yield is <Y> **bps**.', 'Employees: <EMP>\nmillion.', '<H> hundred analysts.',
    '<H> dozen analysts.', '<H> Million analysts.', 'There are <H>k holds.', 'There are <H>-million holds.',
    'Net debt is <ND> shares.', 'It has <H> shares.', 'P/E is <PE> percent.', 'P/E is <PE> per cent.', 'The yield is <Y> times.',
    'Net income in millions was <N>m.', 'Net income (<N> thousand).']]
REJECT += [('unit', A, 'Insiders sold <SH> shares.')]
REJECT += [('currency', A, x) for x in [
    'Net income was <N> Canadian dollars.', 'Net income was <N> Swiss francs.', 'Net income was <N> eur.',
    'Net income was <N> EUR 2026 prices.', 'Net income was <N>, in euros.', 'Net income was <N> (EUR).', 'Net income was Rs <N>.',
    'Net income was Rs. <N>.', 'Net income was yen <N>.', 'Net income was EUR<N>.', 'Net income was €<N>.', 'Net income was <N> CAD.',
    'Net income was <N> cents.', 'Net income was EUR **<N>**.', 'Net income was EUR: <N>.', 'Net income was <N> C$.',
    'Net income of A<N>.', 'Net income was CHF<N>.', 'Net income (SEK): <N>.', 'Net income was USD <N>.', 'Net income was <N> USD.']]
REJECT += [('sign', A, x) for x in [
    'Revenue growth was minus <G>.', 'Growth: ‒<G>.', 'Growth: ‐<G>.', 'Growth: ―<G>.', 'Growth: ﹣<G>.', '|Growth|–<G>|', '|Growth|-<G>|',
    'Growth:–<G>.', 'Growth ≈–<G>.', 'Growth of “–<G>”.', 'Net income: —<N>.', 'Net income (<N>).', 'Net income -<N>.', '(–<G>)',
    'Growth was\n–<G>.', '&minus;<G>']]
REJECT += [('direction', A, x) for x in [
    'Revenue plunged <G>.', 'Revenue slid <G>.', 'Revenue shrank <G>.', 'Revenue contracted <G>.', 'Revenue was <G> lower.',
    'Revenue is falling <G>.', 'Revenue fell <G>.', 'Revenue declines of <G>.', 'Revenue is declining <G>.', 'Losses of <N>.',
    'A net loss of <N>.', 'A net-loss of <N>.', 'A <G> drop.', 'A <G> fall in revenue.', 'Revenue fell roughly <G>.',
    'Revenue was down by nearly <G>.', 'A year-over-year decrease of <G>.', 'EPS rose <E>.', 'EPS climbed <E>.', 'EPS gains of <E>.',
    'EPS advanced <E>.']]
REJECT += [('number word', A, x) for x in [
    'It has hundred lawsuits.', 'It has several hundred lawsuits.', 'It has a few million users.', 'It has an estimated million users.',
    'It has hundreds of lawsuits.', 'Growth is double-digit.', 'A quarter of sales.', 'Two thirds of sales.', 'One third of sales.',
    'Sales are up a fifth.', 'Sales trebled.', 'It has a dozen plants.', 'Hundred <H> analysts.', 'Sales doubles.', 'Sales halves.',
    'It grew by one million.', 'It grew by a trillion dollars.', 'Sales nearly multiplied by ten.', 'Sales hit XII billion.']]
REJECT += [('list, label, date', A, x) for x in [
    '**Staff** is **big**\n500. Next', '## Staff\n500. Next', '1. Staff\n7. Next', 'Staff was\n1. Next', '1. A\n\nStaff was\n2. Next',
    '1. a\n   5) b', 'The analyst-v9 score.', 'The etf-v1.5 score.', 'The company-v1% score.', 'The top 10% rose.', 'The 10–K% rose.',
    'The 10–12 range.', 'In (2024) growth was <G>.', '$(2026) with growth <G>.', 'Paid (2026) million with growth <G>.',
    'Growth -2026 and <G>.', 'mid-2024 growth was <G>.', 'v<PE>', 'P/E<PE>', 'P/E 36.8–<PE>', 'At 1.36<PE>', 'P/E 1,<PE>', 'P/E 1 <PE>']]
REJECT += [('format', A, x) for x in [
    'Net income was {valuation.pe}.', 'Net income was {f:valuation.nope}.', 'Sector {f:profile.sector}.', 'Net income was { f:valuation.pe }.',
    'P/E of 3<PE>.', 'P/E of <PE>5.', 'P/E is 36.7x.', 'P/E is 36.7x [f:valuation.pe].']]

ACCEPT = [  # ticker, text, pattern the rendered text must contain
    # typed-value probes whose error cannot happen now: the renderer writes the true value
    (L, 'Income of <LN25>.', r'−\$83\.\d+ million'), (A, 'Profit was <QR>.', r'\b0\.9[34]\d*'), (A, '<H> analysts.', r'^12\b'),
    # correct prose
    (A, 'Revenue rose <G>.', r'\+15\.\d+%'), (L, 'Revenue fell <LG25>.', r'−9\.\d+%'), (A, 'Revenue growth (<G>) was strong.', r'\+15\.\d+%'),
    (L, 'Net income swung from a profit of <LN23> to a loss of <LN24>.', r'profit of \$61\.\d+ million.*loss of −\$283\.\d+ million'),
    (L, 'A loss of <LN24> followed a profit of <LN23>.', r'−\$283\.\d+ million'),
    (Y, 'It holds <RE> real estate.', r'1\.[56]\d*%'), (A, '<H> M&A analysts.', r'^12\b'), (S, 'The etf-v1 score is <SC> out of 100.', r'89\.\d+'),
    (A, 'The company-v1 score is <SC> out of 100.', r'67\.\d+'), (A, 'In fiscal (2026) margin was <GM>.', r'47\.\d+%'),
    (A, 'Margin ran <GM25>–<GM>.', r'47\.\d+%'), (S, 'COP <T0>, PG <T1>.', r'4\.\d+%'),
    (A, '## Valuation\n1. P/E <PE>\n2. Forward <FPE>\n\n## Income\n1. Net <N>', r'36\.7\d*'),
    (A, 'As reported in the 10–K, margin was <GM>.', r'47\.\d+%'), (A, 'It has <H> T-bills.', r'\b12\b')]

LIMIT = [('unit', A, x) for x in [
    'The yield is <Y>, measured in basis points.', 'The yield is <Y> per month.', 'The yield, in basis points, is <Y>.', '<H> score of analysts.',
    'The figure is <N> per share.']]
LIMIT += [('currency', A, x) for x in ['Net income, reported in euros, was <N>.', 'Net income was <N> (Canadian).']]
LIMIT += [('direction', A, x) for x in [
    'Revenue eroded by <G>.', 'Revenue retreated <G>.', 'Revenue was cut <G>.', 'Revenue tanked <G>.',
    'Revenue deteriorated by a full and rather painful <G>.', 'Revenue fell last year. The change was <G>.', 'Revenue fell, by <G>, last year.',
    'A weak year: revenue halfway collapsed <G>.', 'EPS improved <E>.', 'EPS strengthened by <E>.', 'The company lost money, <N> in all.',
    'Red ink of <N>.', 'Net income fell to <N> from a higher base.', 'Net income dropped to <N> from <N25>.']]
LIMIT += [('direction, true: ownership between two figures is open', L, 'The <LG25> decline followed a <LG24> increase.')]
LIMIT += [('wrong metric or period', A, x) for x in [
    'The forward P/E is <PE>.', 'Free cash flow was <N>.', 'Revenue in 2025 was <R26>, versus <R25> before.', 'Total debt is <ND>.',
    'The dividend payout is <Y>.', 'Operating margin was <NM>.']]
LIMIT += [('comparison', A, x) for x in [
    'Net margin of <NM> exceeds the gross margin of <GM>.', 'Debt of <TD> is well below cash of <CASH>.', 'Net income hit a record low of <N>.']]
LIMIT += [('vague quantity', A, x) for x in [
    'Several analysts cover it.', 'Revenue grew severalfold.', 'A majority of sales are abroad.', 'Sales grew by a couple of percent.',
    'Margins are in the teens.', 'It has a gross of stores.']]

if __name__ == '__main__':
    if not (hasattr(citations, 'check') and hasattr(citations, 'render')):
        print('stocklens.citations has no check() and render() yet (A2 reopened by A-2026-12-21-9)')
        sys.exit(2)
    bad = 0
    for group, t, s in REJECT:
        if not citations.check(ex(s), F[t])['rejected']:
            bad += 1; print('FALSE ACCEPT', group, repr(s))
    for t, s, want in ACCEPT:
        rejected = citations.check(ex(s), F[t])['rejected']
        if rejected:
            bad += 1; print('FALSE REJECT', repr(s), rejected)
        elif not re.search(want, citations.render(ex(s), F[t]), re.S):
            bad += 1; print('WRONG RENDERING', repr(s), citations.render(ex(s), F[t]), 'want', want)
    for group, t, s in LIMIT:
        print('- limit:', 'reject' if citations.check(ex(s), F[t])['rejected'] else 'accept', group, repr(s))
    print(f'{len(REJECT)} wrong, {len(ACCEPT)} correct, {len(LIMIT)} unscored; {bad} mismatches')
    sys.exit(bool(bad))
