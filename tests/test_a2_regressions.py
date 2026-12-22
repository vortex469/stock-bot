"""A2 review regressions beyond the frozen reviewer scripts."""
from time import perf_counter

import pytest

from stocklens.citations import validate


FIELDS = {
    'gain': dict(value=5, kind='pct', scale='percentage_points', as_of='2026-12-31'),
    'loss': dict(value=-5, kind='pct', scale='percentage_points'),
    'usd': dict(value=5, kind='money', unit='USD'),
}


def accepts(text):
    return not validate(text, FIELDS)['untraceable']


@pytest.mark.parametrize('dash', '–—‑－')
def test_minus(dash):
    assert accepts(f'Change: {dash}5% [f:loss]')
    assert not accepts(f'Change: {dash}5% [f:gain]')
    assert not accepts(f'Cost: ${dash}5 [f:usd]')
    assert accepts('Change—5% [f:gain]—was reported.')


def test_leading_dot():
    assert not accepts('.05% [f:gain]')
    assert not accepts('．０５％ [f:gain]')
    assert accepts('$.005K [f:usd]')
    assert accepts('５．０% [f:gain]')


@pytest.mark.parametrize('prefix', ['€', '£ ', '₹', '₿', 'C$', 'HK$', 'CAD ', 'EUR', 'JPY ', 'CHF ', 'NZD $'])
def test_currency(prefix):
    assert not accepts(f'Price was {prefix}5 [f:usd]')
    assert accepts('Price was US$5 [f:usd] and USD 5 [f:usd]')


@pytest.mark.parametrize('fragment', ['a-', '2025-'])
def test_long_path_candidate(fragment):
    text = fragment * (100_000 // len(fragment))
    start = perf_counter()
    assert accepts(text) == (fragment == 'a-')
    assert perf_counter() - start < 1


def test_year_separator_is_not_a_sign_or_shared_citation():
    for period in ('mid-2026', '2026-2026', '2026 –'):
        assert accepts(f'In {period} 5% [f:gain]')
    assert not accepts('In mid-2025 5% [f:gain]')
    assert not accepts('Change -2026 and 5% [f:gain]')


def test_wrapped_counts_and_cited_year_limit():
    assert not accepts('Staff was\n500. Next.')
    # A-8 removes the noun heuristic; only a cited year qualifies.
    assert accepts('Growth was 5% [f:gain] with 2026 people.')
    assert not accepts('Growth was 5% [f:gain] with 2027 people.')
    assert accepts('1. Growth was 5% [f:gain]\n2) Reported in 2026.')


@pytest.mark.parametrize('text', [
    'H2, second half: down slightly from __５．０％__ [f:gain].',
    'Net sellers of (5) pp [f:loss].',
    'Cash burn rose to 5 percentage points [f:loss].',
    'As of December 31, 2026, growth was 5% [f:gain].',
    '2026-12-31: 5% [f:gain].',
    '10‑Qs, 8-Ks and Form\u202f4s: company-v2 scored 5 [f:usd] out of 100.',
    'Price: $.000005mn [f:usd].',
])
def test_accepted_forms(text):
    assert accepts(text)


@pytest.mark.parametrize('text', [
    'It quintupled.', 'Dozens remained.', 'Sixfold.', 'Zero.', 'Two-fold.',
    'Filed [f:bad].', 'Filed [f:].', 'Filed [f:gain', 'Filed [f:gain 5].',
    'December 30, 2026: 5% [f:gain].', '5 pp [f:usd]', '($5) [f:usd]',
    'Fell sharply to 5% [f:loss]', 'Outflow of **$5** [f:usd]',
    '5 [f:usd] out of 100%', '5 [f:usd] out of 100.5',
    '-**5** [f:usd]', 'C$**5** [f:usd]', 'ſeptember 1, 2026 [f:usd]',
    'BTC **5** [f:usd]', 'It grew a hundredfold.', 'It grew a thousand-fold.',
])
def test_rejected_forms(text):
    assert not accepts(text)


@pytest.mark.parametrize('word', ['quintupled', 'fivefold', 'five-fold', '5-fold'])
def test_factor_is_exact_and_requires_ratio_or_multiple(word):
    assert not accepts(f'{word} [f:usd]')
    fields = {'r': dict(kind='ratio', value=5)}
    assert validate(f'{word} [f:r]', fields)['traced'] == 1


def test_unicode_lookalikes_do_not_raise():
    assert not validate('Fİvefold [f:r]', {'r': dict(kind='ratio', value=5)})['traced']


def test_bracket_prose_is_not_a_retry_path():
    result = validate('5 [f:profits rose 900%]', FIELDS)
    assert result['untraceable'] == [dict(written='5', path=None)]
    assert validate('hundredfold [f:r]', {'r': dict(kind='ratio', value=100)})['traced'] == 1
