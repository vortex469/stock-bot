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


def test_counts_are_not_list_items_or_periods():
    assert not accepts('Staff was\n500. Next.')
    assert not accepts('Growth was 5% [f:gain] with 2026 people.')
    assert accepts('1. Growth was 5% [f:gain]\n2) Reported in 2026.')
