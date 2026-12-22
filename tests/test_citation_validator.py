"""§3.2: written claims in order; ! marks each expected violation."""
import pytest

from stocklens import citations


def field(value, kind='money', **attrs):
    return dict(value=value, kind=kind, unit='USD' if kind == 'money' else None, **attrs)


FIELDS = {
    'two': field(2), 'two_point_04': field(2.04), 'one_cent': field(.01),
    'pe': field(1.25, 'ratio'), 'n': field(21, 'count'),
    'neg': field(-5, 'pct', scale='percentage_points'),
    'pos': field(5, 'pct', scale='percentage_points'),
    'rate': field(.0025, 'pct', scale='fraction'),
    'factor': field(2, 'multiple'),
    'cash': field(1234.5, as_of='2025-03-01'), 'euro': dict(value=2, kind='money', unit='EUR'),
    'shares': dict(value=21, kind='count', unit='shares'),
    'dividends.payout_ratio': field(.1159, 'pct', scale='fraction'),
    'large': field(1200000000), 'small': field(1200), 'mid': field(1200000),
    'huge': field(1200000000000), 'debt': field(-1234.5), 'zero': field(0),
    'name': field('2', 'text'), 'date': field('2024-12-31', 'date'),
    'series.2023-12-31': field(2), 'edge': field(1.250000000000001, 'ratio'),
    'round': field(99.8), 'tiny': field(.00451), 'hundreds': field(200, 'count'),
    'half_factor': field(.5, 'ratio'),
}

BASE = [
    # Currency, commas, counts and units
    ('Cost: $2 [f:two].', '$2'),
    ('Cash: $1,234.50[f:cash].', '$1,234.50'),
    ('Cash: 1,234 [f:cash].', '1,234'),
    ('Cash: $1,233 [f:cash].', '!$1,233@cash'),
    ('Cash: $2 [f:euro].', '!$2@euro'),
    ('Total: 21 shares [f:shares].', '21 shares'),
    ('Total: 21 shares [f:n].', '!21 shares@n'),
    ('Count: $21 [f:n].', '!$21@n'),
    ('Count: 21 [f:n].', '21'),
    ('Total: 21% [f:shares].', '!21%@shares'),
    # Pct scales
    ('Payout 11.59% [f:dividends.payout_ratio].', '11.59%'),
    ('Payout 11.6% [f:dividends.payout_ratio].', '11.6%'),
    ('Payout 0.116% [f:dividends.payout_ratio].', '!0.116%@dividends.payout_ratio'),
    ('Payout 0.116 [f:dividends.payout_ratio].', '!0.116@dividends.payout_ratio'),
    ('Payout 11.59 [f:dividends.payout_ratio].', '11.59'),
    ('Rate 0.25% [f:rate].', '0.25%'),
    ('Rate 0.0025 [f:rate].', '!0.0025@rate'),
    ('Margin 5 % [f:pos].', '5 %'),
    ('Margin 500% [f:pos].', '!500%@pos'),
    ('Margin 5 [f:pos].', '5'),
    ('Margin $5 [f:pos].', '!$5@pos'),
    ('Margin 5x [f:pos].', '!5x@pos'),
    # Ratios / multiples
    ('P/E 1.25 [f:pe].', '1.25'),
    ('P/E 1.25x [f:pe].', '1.25x'),
    ('Ratio 125% [f:pe].', '125%'),
    ('Ratio 1.25% [f:pe].', '!1.25%@pe'),
    ('Split 2x [f:factor].', '2x'),
    ('Split 2 [f:factor].', '2'),
    ('Split 200% [f:factor].', '!200%@factor'),
    ('Split 2x [f:two].', '!2x@two'),
    # Magnitudes
    ('Sales $1.2K [f:small].', '$1.2K'),
    ('Sales $1.2M [f:small].', '!$1.2M@small'),
    ('Sales $1.2B [f:large].', '$1.2B'),
    ('Sales $1.2T [f:huge].', '$1.2T'),
    ('Sales 1.2 thousand [f:small].', '1.2 thousand'),
    ('Sales 1.2 million [f:mid].', '1.2 million'),
    ('Sales 1.2 billion [f:mid].', '!1.2 billion@mid'),
    ('Sales 1.2 trillion [f:huge].', '1.2 trillion'),
    # Sign and rounding
    ('Balance -$1,234.50 [f:debt].', '-$1,234.50'),
    ('Balance $-1,234.5 [f:debt].', '$-1,234.5'),
    ('Balance +$1,234.50 [f:cash].', '+$1,234.50'),
    ('Balance $1,234.50 [f:debt].', '!$1,234.50@debt'),
    ('Change −5% [f:neg].', '−5%'),
    ('Change -5% [f:pos].', '!-5%@pos'),
    ('Cash $1,235 [f:cash].', '$1,235'),
    ('Cost $2.1 [f:two_point_04].', '!$2.1@two_point_04'),
    # Ranges
    ('P/E 1.2–1.3x [f:pe].', '1.2|1.3x'),
    ('P/E 1.2–1.4x [f:pe].', '1.2|!1.4x@pe'),
    ('P/E 1.1–1.3x [f:pe].', '!1.1@pe|1.3x'),
    ('P/E 1.2 to 1.3x [f:pe].', '!1.2|1.3x'),
    ('P/E 1.2-1.3x [f:pe].', '!1.2|!-1.3x@pe'),
    ('P/E 1.2–1.3x.', '!1.2|!1.3x'),
    ('Balance -1,235–-1,234 [f:debt].', '-1,235|-1,234'),
    ('Ratio 125–125% [f:pe].', '125|125%'),
    # Citation placement and eligibility
    ('Cost: $2.', '!$2'),
    ('Cost: $2 [f:missing].', '!$2@missing'),
    ('Cost: $2 and $2 [f:two].', '!$2|$2'),
    ('Cost: [f:two] $2.', '!$2'),
    ('Cost: $2 today [f:two].', '!$2'),
    ('Cost: $2, [f:two].', '!$2'),
    ('Cost: 2 [f:name].', '!2@name'),
    ('Cost: 2 [f:date].', '!2@date'),
    ('Cost: $2 [F:two].', '!$2|!two'),
    ('Cost: $2 [f:two], not $21 [f:two].', '$2|!$21@two'),
    # Dates, years and structural digits
    ('In 2025 cash was $1,234.50 [f:cash].', '2025|$1,234.50'),
    ('In 2023 cost was $2 [f:series.2023-12-31].', '2023|$2'),
    ('In 2024 cash was $1,234.50 [f:cash].', '!2024|$1,234.50'),
    ('Filed 2024-12-31 [f:date].', '2024-12-31'),
    ('Filed 2025-03-01 [f:cash].', '!2025-03-01@cash'),
    ('Filed 2024-12-31.', '!2024-12-31'),
    # A-8: the nested indentation has no previous marker.
    ('1. Cost $2 [f:two]\n  2) Margin 5% [f:pos].', '$2|!2|5%'),
    ('Item 2) refers to series.2023-12-31.', '!2'),
]


DIRECTION = [
    ('Sales fell by 5% [f:neg].', '5%'),
    ('Sales rose 5% [f:neg].', '!5%@neg'),
    ('Sales fell 5% [f:pos].', '!5%@pos'),
    ('Sales fell last year; margin was 5% [f:neg].', '!5%@neg'),
    ('Sales declined by about 5% [f:neg] and costs decreased 5% [f:neg].', '5%|5%'),
    ('Sales dropped +5% [f:neg], down -5% [f:neg].', '!+5%@neg|-5%'),
    ('Lost 5% [f:neg] but grew 5% [f:pos].', '5%|5%'),
    ('A 5% [f:neg] net loss or a negative 5% [f:neg].', '5%|5%'),
    ('A deficit of $1,234.5 [f:debt].', '$1,234.5'),
    ('Sales increased -5% [f:neg]: costs went up 5% [f:neg].', '!-5%@neg|!5%@neg'),
    ('Sales gained 5% [f:pos] then fell.', '!5%@pos'),
    ('Down in the period 5% [f:neg]. Down 5% [f:neg] versus 5% [f:neg].', '!5%@neg|5%|!5%@neg'),
]
PRECISION = [
    ('Cost was $2 [f:two].', '$2'),
    ('Cost was $2.0 [f:two_point_04].', '$2.0'),
    ('Cost was $2 [f:two_point_04].', '!$2@two_point_04'),
    ('Cost was $0 [f:one_cent].', '!$0@one_cent'),
    ('Cost was $0 [f:zero].', '$0'),
    ('Cost was $100 [f:round].', '!$100@round'),
    ('Sales were $1M [f:mid].', '!$1M@mid'),
    ('Cost $0.005 [f:tiny] versus $0.0045 [f:tiny].', '!$0.005@tiny|$0.0045'),
]
MIDPOINTS = [
    ('P/E was 1.2x [f:pe].', '1.2x'),
    ('P/E was 1.3x [f:pe].', '1.3x'),
    ('P/E was 1.4x [f:pe].', '!1.4x@pe'),
    ('P/E was 1.2x [f:edge].', '!1.2x@edge'),
]
EXEMPTIONS = [
    ('ABC2 filed Form 4, an 8-K, a 10-Q and a 10-K.', ''),
    ('The top 10 tracked the S&P 500 in Q1–Q4 of FY2025 and CY 2026.', ''),
    ('The top 10 held 35%.', '!35%'),
    ('ABC2 reported $42 in Q1.', '!$42'),
    ('FY 2025 and CY2025 include Q2 and Q3.', ''),
    ('DEF2 filed in 2025.', '!2|!2025'),
    ('The top 0 held nothing.', '!0'),
    ('The top 10% gained.', '!10%'),
    ('The top 1.5 performers.', '!1.5'),
    ('Q5 FY25 ABC23.', '!5|!25|!23'),
    ('S&P 500: 5% [f:pos] in Q2.', '5%'),
    ('Form 42 and 10-K2.', '!42|!10|!2'),
]
UNITS = [
    ('The rate was 25 bps [f:rate].', '25 bps'),
    ('P/E was 1.25 times [f:pe].', '1.25 times'),
    ('The rate was 25 per cent [f:rate].', '!25 per cent@rate'),
    ('P/E was 1.25 basis points [f:pe].', '!1.25 basis points@pe'),
    ('Margin was 500 basis points [f:pos].', '500 basis points'),
    ('Margin was 5 percent [f:pos].', '5 percent'),
    ('Margin was 0.25 per cent [f:rate].', '0.25 per cent'),
    ('Split 2× [f:factor].', '2×'),
    ('Charge 2 times [f:two].', '!2 times@two'),
    ('Ratio 12,500 bps [f:pe].', '12,500 bps'),
]
WORDS = [
    ('Sales doubled [f:factor].', 'doubled'),
    ('There were twenty-one [f:n] sites.', 'twenty-one'),
    ('Sales tripled [f:factor].', '!tripled@factor'),
    ('Sales halved.', '!halved'),
    ('Half remained.', '!Half'),
    ('There were three sites.', '!three'),
    ('Sales doubled [f:two].', '!doubled@two'),
    ('One site held two hundred [f:hundreds] items.', 'two hundred'),
    ('Half [f:half_factor] remained; costs halved [f:half_factor].', 'Half|halved'),
    ('Sales were two million [f:mid], up five percent [f:pos].', '!two million@mid|five percent'),
]
CASES = BASE + DIRECTION + PRECISION + MIDPOINTS + EXEMPTIONS + UNITS + WORDS


def test_matrix():
    assert list(map(len, (BASE, DIRECTION, PRECISION, MIDPOINTS, EXEMPTIONS, UNITS, WORDS))) == [
        72, 12, 8, 4, 12, 10, 10]
    assert len({sentence for sentence, _ in CASES}) == 128


@pytest.mark.parametrize('sentence, expected', CASES)
def test_claims(sentence, expected):
    claims = expected.split('|') if expected else []
    prose = citations._CITE.sub(citations._mask, sentence)
    assert [m[0] for m in citations._claims(prose, {'ABC2'}, FIELDS)] == [
        c.removeprefix('!').partition('@')[0] for c in claims]
    result = citations.validate(sentence, FIELDS, tickers={'ABC2'})
    failures = []
    for claim in claims:
        if claim.startswith('!'):
            written, _, path = claim[1:].partition('@')
            failures.append(dict(written=written, path=path or None))
    assert result['untraceable'] == failures
    assert result['numbers'] == len(claims)
    assert result['traced'] == sum(not c.startswith('!') for c in claims)


@pytest.mark.parametrize('token', ['ABC2025', '2025ABC'])
def test_embedded_year_is_not_a_bare_year(token):
    result = citations.validate(f'{token} had $1,234.50 [f:cash].', FIELDS)
    assert result['untraceable'] == [dict(written='2025', path=None)]


@pytest.mark.parametrize('written, value', [('$٠.٠٠', .004), ('$٠.٠٠٥', .00451), ('$١٠٠', 99.8)])
def test_unicode_zeros_do_not_inflate_precision(written, value):
    result = citations.validate(f'{written} [f:cost]', {'cost': field(value)})
    assert result['untraceable'] == [dict(written=written, path='cost')]


@pytest.mark.parametrize('unit', ['per  cent', 'basis\tpoints'])
def test_top_rank_does_not_mask_percentage_units(unit):
    result = citations.validate(f'Top 10 {unit}', {})
    assert result['untraceable'] == [dict(written=f'10 {unit}', path=None)]


def test_token_boundaries():
    assert citations.validate('2025-Q1 [f:q]', {'q': field('2025-Q1', 'date')})['traced'] == 1
    assert citations.validate('top 10 million', {})['numbers'] == 1
    assert citations.validate('two million three hundred thousand [f:m]',
                              {'m': field(2300000)})['traced'] == 1
    for boundary in [',', ';', ':', '.', '!', '?', '\n', ' and ', ' but ', ' or ']:
        assert citations.validate(f'fell{boundary} 5% [f:neg]', FIELDS)['traced'] == 0
