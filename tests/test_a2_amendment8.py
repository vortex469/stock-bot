"""Independent §3.2 3a.11 regression cases."""
import pytest

from stocklens.citations import validate


FIELDS = {
    'p': dict(kind='pct', scale='percentage_points', value=7, as_of='2023-01-01'),
    'n': dict(kind='pct', scale='percentage_points', value=-7),
    'r': dict(kind='ratio', value=2),
    'cash': dict(kind='money', unit='EUR', value=7000000),
    'count': dict(kind='count', value=7),
}


def ok(text):
    return not validate(text, FIELDS)['untraceable']


@pytest.mark.parametrize('dash', '–—')
def test_dash_context(dash):
    assert ok(f'7% [f:p]{dash}7% [f:p]')
    assert ok(f'(sales){dash}7% [f:p]')
    assert ok(f'{dash}7% [f:n]')
    assert not ok(f'[{dash}7% [f:p]]')
    assert ok('10–Qs, 10–K and 8–Ks')
    assert not ok('9–K')


def test_currency_position_and_kind():
    assert ok('7mn EUR [f:cash]')
    assert not ok('USD 7mn EUR [f:cash]')
    assert not ok('7mn CAD [f:cash]')
    assert ok('JPY 7% [f:p] and NOK 2 times [f:r]')
    assert not ok('JPY 7mn [f:cash]')
    assert not ok('7% JPY [f:p]')
    assert ok('EUR7M [f:cash]')


@pytest.mark.parametrize('unit', ['pp', 'per cent', '×', 'bn', 'thousand', 'GBP', 'dollars', '£'])
def test_misplaced_unit(unit):
    assert not ok(f'7 [f:count] {unit}.')


def test_post_citation_boundaries():
    assert ok('7 [f:count] M-class shares')
    assert ok('7 [f:count] shares')
    assert ok('7 [f:count] EUR 7mn [f:cash]')
    assert ok('7 [f:count] €7mn [f:cash]')
    assert ok('7 [f:count] timespan estimates')


def test_identifiers_and_dates():
    assert ok('etf-v23 and company-v11')
    assert not ok('analyst-v7 [f:count]')
    assert not ok('α7 [f:count]')
    assert ok('Staff (2023): ７．０％ [f:p]')
    assert not ok('($2023): 7% [f:p]')
    assert not ok('７．１％ [f:p]')
    assert not ok('．７％ [f:p]')
    assert not ok('mid-2023 [f:p]')


@pytest.mark.parametrize('noun', ['decline', 'decrease', 'drop'])
def test_compound_window(noun):
    assert ok(f'{noun} quarter-on-quarter of 7% [f:n]')
    assert not ok(f'7% [f:p] reported year-to-date {noun}')
    assert ok(f'non-{noun} of 7% [f:p]')
    assert not ok(f'non-{noun} of 7% [f:n]')
    assert not ok(f'{noun} last fiscal period 7% [f:n]')
    assert not ok('7% [f:n] gain')
    assert not ok('increase of -7% [f:n]')


@pytest.mark.parametrize('word,value', [('doubles', 2), ('tripling', 3), ('quadruple', 4), ('halving', .5)])
def test_inflected_factors(word, value):
    assert not ok(f'Sales {word}.')
    assert validate(f'{word} [f:x]', {'x': dict(kind='ratio', value=value)})['traced'] == 1
    assert not ok(f'{word} [f:count]')


def test_article_cardinals():
    for power, magnitude in enumerate(('thousand', 'million', 'billion', 'trillion'), 1):
        assert not ok(f'A {magnitude} records.')
        fields = {'x': dict(kind='count', value=1000**power)}
        assert validate(f'a {magnitude} [f:x]', fields)['traced'] == 1
    assert validate('a hundred and seven [f:x]', {'x': dict(kind='count', value=107)})['traced'] == 1
    assert ok('A growing market.')


@pytest.mark.parametrize('heading', ['### Summary', '__Summary__', '**Summary**'])
def test_marker_context(heading):
    assert ok(f'{heading}\n1) Main\n  1. Child\n  2. Child\ncontinued\n2) Main')
    assert not ok(f'{heading}\n2) Main')
    assert not ok(f'{heading}\n1. Main\n  2. Child')
    assert not ok('1. Main\ncontinued\n4. Main')
    assert ok('Previous;\n9. Main')
    assert not ok('Plain line\n1. Main')
    assert ok('1. Main\n2. Main\n1. Restart')
