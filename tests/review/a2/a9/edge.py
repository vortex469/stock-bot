"""edge.py in placeholder form: Unicode, units, signs, lists. Labels: §3.2 (A-2026-12-21-9).

figures: accept, showing exactly these. REJECT: must be rejected. OPEN: §3.2 does not decide; printed, never scored."""
import sys

from common import accept_problem, citations, ready

REJECT, OPEN = 'reject', 'open'


def f(v, k, u=None, s=None, a='2025-12-31'):
    d = dict(value=v, kind=k, unit=u, as_of=a, period_end=a, source='t', label='Sample, FY2025')
    if s:
        d['scale'] = s
    return d


F = {'neg': f(-83294000.0, 'money', 'USD'), 'pos': f(83294000.0, 'money', 'USD'), 'rev': f(1200000000.0, 'money', 'USD'),
     'eur': f(1200000000.0, 'money', 'EUR'), 'om': f(-12.7199, 'pct', s='percentage_points'), 'g': f(15.0598, 'pct', s='percentage_points'),
     'five': f(0.05, 'pct', s='fraction'), 'pe': f(36.720478, 'ratio'), 'mul': f(4.0, 'multiple'), 'yld': f(0.3157, 'pct', s='percentage_points'),
     'zero': f(0.0, 'money', 'USD'), 'd': f('2025-12-31', 'date'), 'c12': f(12, 'count'), 'g21': f(21.0, 'pct', s='percentage_points'),
     'sh': f(12, 'count', 'shares'), 'txt': f('Technology', 'text')}
C = [
    # signs before a placeholder: the renderer writes the sign, whatever the field's own sign
    ('Unicode minus', 'Margin was −{f:om}.', REJECT), ('Unicode minus $', 'Income was −${f:neg}.', REJECT), ('$ then minus', 'Income was $−{f:neg}.', REJECT),
    ('Unicode minus POS', 'Income was −{f:pos}.', REJECT), ('en dash as minus', 'Income was –{f:neg}.', REJECT), ('en dash as minus, POS', 'Income was –{f:pos}.', REJECT),
    ('em dash as minus', 'Income was —{f:neg}.', REJECT), ('NB hyphen minus', 'Margin was \u2011{f:om}.', REJECT), ('fullwidth hyphen', 'Growth was \uff0d{f:g}.', REJECT),
    ('dash in brackets', 'Growth (–{f:g}) was strong.', REJECT), ('plus', 'Growth was +{f:g}.', REJECT),
    ('no sign, neg', 'Margin was {f:om}.', ['−12.7%']), ('no sign, neg $', 'Income was {f:neg}.', ['−$83.3 million']),
    ('em dash after', 'Growth was {f:g}—a record.', ['15.1%']), ('range, two placeholders', 'Growth ran {f:g}–{f:g21}.', ['15.1%', '21.0%']),
    ('typed range start', 'P/E was 36.7–{f:pe}.', REJECT), ('hyphen range', 'P/E was 36.7-{f:pe}.', REJECT),
    ('em dash touching a word', 'Growth—{f:g}—was strong.', OPEN), ('year, spaced dash', 'In 2025 – {f:g} growth.', OPEN),
    # typed figures in any script
    ('typed', 'P/E was 36.7x.', REJECT), ('typed next to its placeholder', 'P/E was 36.7x {f:pe}.', REJECT), ('NBSP grouping', 'Value was $1\u00a0234\u00a0567.', REJECT),
    ('ordinary grouping', 'Value was $1 234 567.', REJECT), ('fullwidth digits', 'Growth was １５.１%.', REJECT), ('fullwidth point', 'Growth was １５．１%.', REJECT),
    ('Arabic digits', 'Growth was ١٥.١%.', REJECT), ('superscript', 'P/E was {f:pe}².', REJECT), ('vulgar fraction', 'It sold ½ of its stake.', REJECT),
    ('leading dot', 'Yield is .32%.', REJECT), ('NB hyphen word', 'There were twenty\u2011one.', REJECT), ('glued', 'P/E v{f:pe}.', REJECT),
    ('digit before', 'P/E was 3{f:pe}.', REJECT), ('digit after', 'P/E was {f:pe}5.', REJECT), ('100 alone', 'It has 100 sites.', REJECT),
    ('$2025', 'Paid $2025 vs growth of {f:g}.', REJECT),
    # labels
    ('NBSP in S&P 500', 'It trails the S&P\u00a0500.', []), ('NBSP Form 4', 'See Form\u00a04.', []), ('NB hyphen 10-K', 'See the 10\u2011K.', []), ('en dash 10-K', 'See the 10–K.', []),
    ('10-Ks plural', 'Recent 10-Ks agree.', []), ('10-K/A', 'See the 10-K/A.', []), ('Form 4s', 'Several Form 4s were filed.', []), ('8–K', 'See the 8–K and 10–Qs.', []),
    ('NBSP top N', 'The top\u00a010 gained.', []), ('first half', 'Growth was {f:g} in the first half.', ['15.1%']), ('H1', 'Growth was {f:g} in H1.', ['15.1%']), ('H1/2025', 'Growth was {f:g} in H1/2025.', ['15.1%']),
    ('out of 100', 'Score is {f:c12} out of 100.', ['12']), ('thin space out of 100', 'Score is {f:c12} out\u2009of\u2009100.', ['12']), ('out of 100, typed', 'Score is 12 out of 100.', REJECT),
    ('company-v1', 'The company-v1 score is {f:c12}.', ['12']), ('etf-v1', 'The etf-v1 score is {f:c12} out of 100.', ['12']), ('other-v1', 'The other-v1 score is {f:c12}.', REJECT),
    # years and dates
    ('year of a used field', 'Growth was {f:g} in 2025.', ['15.1%']), ('mid-2025', 'Growth was {f:g} since mid-2025.', ['15.1%']), ('2025-2025', 'Growth was {f:g} in 2025-2025.', ['15.1%']),
    ('year, no field used', 'Sales were flat in 2025.', REJECT), ('December 31, 2025', 'Growth was {f:g} at December 31, 2025.', ['15.1%']), ('ISO date', 'Growth was {f:g} at 2025-12-31.', ['15.1%']),
    ('date other day', 'Growth was {f:g} at December 30, 2025.', REJECT), ('date, no field used', 'Filed December 31, 2025.', REJECT), ('mid- before a date', 'Since mid-{f:d} sales were flat.', REJECT),
    ('date placeholder', 'The period ended {f:d}.', ['December 31, 2025']), ('year in parens', 'In the last fiscal year (2025) growth was {f:g}.', ['15.1%']), ('wrong year in parens', 'In fiscal (2024) growth was {f:g}.', REJECT),
    ('known limit: year noun', 'It has 2025 patents; growth was {f:g}.', ['15.1%']),
    # currency and units
    ('USD before', 'Revenue was USD {f:rev}.', REJECT), ('US before', 'Revenue was US{f:rev}.', REJECT), ('EUR before', 'Revenue was EUR {f:rev}.', REJECT), ('GBP sign', 'Revenue was £{f:rev}.', REJECT),
    ('C before', 'Revenue was C{f:rev}.', REJECT), ('USD after', 'Revenue was {f:rev} USD.', REJECT), ('EUR after', 'Revenue was {f:rev} EUR.', REJECT), ('euros after', 'Revenue was {f:rev} euros.', REJECT),
    ('EUR attached', 'Revenue was EUR{f:rev}.', REJECT), ('COP on money', 'Revenue was COP {f:rev}.', REJECT), ('COP ticker', 'COP {f:g} and AMD {f:pe} lead.', ['15.1%', '36.7x']),
    ('EUR field', 'Revenue was {f:eur}.', ['EUR 1.20 billion']), ('bps after', 'Yield is {f:yld} basis points.', REJECT), ('% after', 'Growth was {f:g}%.', REJECT), ('fullwidth % after', 'Growth was {f:g}％.', REJECT),
    ('NBSP % after', 'Growth was {f:g}\u00a0%.', REJECT), ('x after', 'P/E is {f:pe}x.', REJECT), ('× after', 'P/E is {f:pe}×.', REJECT), ('pp after', 'Margin was {f:g} pp.', REJECT), ('percentage points after', 'Margin was {f:g} percentage points.', REJECT),
    ('million after', 'There are {f:c12} million sites.', REJECT), ('mn after', 'Income was {f:pos}mn.', REJECT), ('shares after', 'It sold {f:sh} shares.', REJECT), ('bold %', 'Growth was **{f:g}**%.', REJECT),
    ('share count', 'It sold {f:sh}.', ['12 shares']), ('noun after', 'It has {f:c12} sites.', ['12']), ('T-bills', 'It holds {f:c12} T-bills.', ['12']), ('typed T-bills', 'It holds 12 T-bills.', REJECT),
    ('two amounts', 'It went {f:rev} {f:pos}.', ['$1.20 billion', '$83.3 million']), ('multiple', 'The split factor is {f:mul}.', ['4.00x']), ('zero', 'Debt was {f:zero}.', ['$0']), ('fraction', 'Growth was {f:five}.', ['5.00%']),
    # brackets and emphasis
    ('money in brackets, neg', 'Income was ({f:neg}).', REJECT), ('money in brackets, POS', 'Income was ({f:pos}).', REJECT), ('$ and brackets', 'Income was $({f:neg}).', REJECT), ('bold money in brackets', 'Income was (**{f:pos}**).', REJECT),
    ('money in brackets with words', 'Income ({f:pos} in all) rose.', ['$83.3 million']), ('pct in brackets', 'Growth ({f:g}) was strong.', ['15.1%']),
    ('bold', 'Growth was **{f:g}**.', ['15.1%']), ('italic', 'Growth was *{f:g}*.', ['15.1%']), ('comma', 'Growth of {f:g}, strong.', ['15.1%']),
    # placeholder syntax
    ('unknown path', 'Growth was strong {f:nope}.', REJECT), ('text field', 'Sector {f:txt}.', REJECT), ('spaces', 'Growth was {f: g }.', REJECT), ('space before f', 'Growth was { f:g }.', REJECT), ('uppercase F', 'Growth was {F:g}.', REJECT),
    ('no f:', 'Growth was {g}.', REJECT), ('unclosed', 'Growth was {f:g', REJECT), ('double braces', 'Growth was {{f:g}}.', REJECT), ('stray brace', 'Growth was {f:g}}.', REJECT), ('empty', 'Growth was {f:}.', REJECT),
    ('old citation', 'Growth was strong [f:g].', REJECT), ('old citation after', 'Growth was {f:g} [f:g].', REJECT), ('empty citation', 'Growth was strong [f:].', REJECT), ('prose as a path', 'Good {f:profits rose 900% to $5 trillion}.', REJECT),
    ('good and unknown', 'Growth was {f:nope}{f:g}.', REJECT),
    # number words
    ('zero word', 'The company has zero debt.', REJECT), ('quadrupled', 'Sales quadrupled.', REJECT), ('dozen', 'A dozen plants closed.', REJECT), ('tenfold', 'Sales rose tenfold.', REJECT), ('two-thirds', 'Two-thirds of sales.', REJECT),
    ('a hundred', 'It has a hundred lawsuits.', REJECT), ('a million', 'It has a million customers.', REJECT), ('double', 'Profit will double.', REJECT), ('doubling', 'Profit is doubling.', REJECT), ('triple', 'Profit could triple.', REJECT),
    ('hundreds of', 'It has hundreds of stores.', REJECT), ('double-digit', 'Growth was double-digit.', REJECT), ('a quarter of', 'A quarter of sales.', REJECT), ('one', 'It is one of the largest.', []),
    # direction
    ('fell by, POS', 'Sales fell by {f:g}.', REJECT), ('fell to', 'Income fell to {f:pos}.', ['$83.3 million']), ('down from', 'Income is down from {f:pos}.', ['$83.3 million']), ('NBSP level', 'Income fell\u00a0to {f:pos}.', ['$83.3 million']),
    ('rose to, neg', 'Income rose to {f:neg}.', ['−$83.3 million']), ('fell sharply to', 'Income fell sharply to {f:pos}.', ['$83.3 million']), ('down slightly from', 'Income is down slightly from {f:pos}.', ['$83.3 million']),
    ('fell sharply by, POS', 'Sales fell sharply by {f:g}.', REJECT), ('non -ly word between', 'Income fell back to {f:pos}.', REJECT), ('burned', 'It burned {f:neg}.', ['−$83.3 million']), ('burned POS', 'It burned {f:pos}.', REJECT),
    ('outflow', 'An outflow of {f:neg}.', ['−$83.3 million']), ('shortfall', 'A shortfall of {f:neg}.', ['−$83.3 million']), ('net sellers', 'Net sellers of {f:neg}.', ['−$83.3 million']), ('net sellers POS', 'Net sellers of {f:pos}.', REJECT),
    ('noun decline', 'A {f:om} decline.', ['−12.7%']), ('noun decline POS', 'A {f:g} decline.', REJECT), ('noun increase', 'A {f:g} increase.', ['15.1%']), ('noun increase NEG', 'An increase of {f:om}.', REJECT), ('noun gain NEG', 'A {f:om} gain.', REJECT),
    ('yoy window', 'Sales fell year-over-year by {f:om}.', ['−12.7%']), ('yoy POS', 'Sales fell year-over-year by {f:g}.', REJECT), ('compound cue', 'A net-loss of {f:pos}.', REJECT), ('non-negative', 'A non-negative {f:g} print.', ['15.1%']),
    ('fourth word away', 'Sales fell last year by about {f:g}.', ['15.1%']), ('clause boundary', 'Sales fell, and margin was {f:g}.', ['15.1%']), ('both cues', 'Sales rose or fell; up and down {f:g}.', REJECT),
    ('swing', 'It swung from a profit of {f:pos} to a loss of {f:neg}.', ['$83.3 million', '−$83.3 million']), ('swing, wrong way', 'It swung from a loss of {f:pos} to a profit of {f:neg}.', REJECT),
    ('cue after belongs to nothing', 'Up {f:g} despite losses.', OPEN),
    # lists
    ('list', '1. Growth was {f:g}.', ['15.1%']), ('after heading', '## Growth\n1. It was {f:g}\n2. P/E was {f:pe}', ['15.1%', '36.7x']), ('after bold line', '**Key points**\n1. It was {f:g}', ['15.1%']),
    ('wrapped item', '1. It was {f:g}\n   which is high\n2. P/E was {f:pe}', ['15.1%', '36.7x']), ('nested', '1. Growth\n   1. It was {f:g}\n   2. P/E was {f:pe}\n2. Yield', ['15.1%', '36.7x']),
    ('wrapped number', 'Growth was {f:g} and staff was\n500. Next.', REJECT), ('heading, not 1', '## Staff\n500. Next', REJECT), ('wrapped item, wrong number', '1. Growth was {f:g} and staff was\n500. Next', REJECT),
    ('skipped marker', '**Key points**\n1. Growth\n3. Yield', REJECT),
]
if __name__ == '__main__':
    ready()
    bad = 0
    for name, text, want in C:
        got = citations.check(text, F)['rejected']
        if want == OPEN:
            print('- open:', 'reject' if got else 'accept', name)
            continue
        problem = (None if got else 'accepted') if want == REJECT else accept_problem(text, F, want)
        if problem:
            bad += 1; print('MISMATCH', name, repr(text), problem)
    # Known tickers with digits are exempt only when passed in.
    if citations.check('ABC2 leads.', F, tickers=('ABC2',))['rejected'] or not citations.check('ABC2 leads.', F)['rejected']:
        bad += 1; print('MISMATCH tickers')
    print(f'{len(C)} cases; {bad} mismatches')
    sys.exit(bool(bad))
