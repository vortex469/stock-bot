"""A2 builder regressions, independent of the reviewer programs."""
from decimal import localcontext

import pytest

from stocklens import citations


FIELDS = {
    'cost': dict(kind='money', unit='USD', value=-34.085, period_end='2025-06-30'),
    'count': dict(kind='count', value=50, as_of='2026-03-01T00:00:00Z'),
    'payout': dict(kind='pct', value=.1159, scale='fraction'),
    'note': dict(kind='text', value='not a figure'),
}


def test_exact_rendering_and_original_prose():
    text = '**{f:cost}**; payout: {f:payout}. Again: {f:cost}.'
    with localcontext() as ctx:
        ctx.prec = 2
        assert citations.render(text, FIELDS) == (
            '**−$34.09 [f:cost]**; payout: 11.6% [f:payout]. Again: −$34.09 [f:cost].')


@pytest.mark.parametrize('text', ['{f:note}', '{f:unknown}', '{f: count}', '{{f:count}}', '[f:cost]'])
def test_render_refuses_invalid_references(text):
    with pytest.raises(ValueError):
        citations.render(text, FIELDS)


@pytest.mark.parametrize('path,value,want', [
    ('earnings.growth_trends.revenue_yoy.2026-09-30', 2, '+2.00%'),
    ('dividends.cagr', .096, '+0.10%'), ('score.inputs.cagr', 2, '2.00%'),
    ('dcf.assumptions_used.terminal_growth', 2, '2.00%'),
])
def test_change_display(path, value, want):
    fields = {path: dict(kind='pct', value=value, scale='percentage_points')}
    assert citations.render('{f:' + path + '}', fields) == f'{want} [f:{path}]'


@pytest.mark.parametrize('comparison', ['previously', 'formerly', 'now'])
def test_direction_before_comparison(comparison):
    bad = f'A {{f:count}} decline ({comparison} {{f:cost}})'
    good = f'A {{f:cost}} decline ({comparison} {{f:count}})'
    assert citations.check(bad, FIELDS)['rejected'] == [
        dict(reason='direction', written='{f:count}', path='count')]
    assert not citations.check(good, FIELDS)['rejected']


def test_diagnostics_in_source_order():
    assert citations.check('**０．１１６**; rose {f:cost}; {f:note}.', FIELDS) == {
        'placeholders': 2, 'rejected': [
            dict(reason='typed figure', written='０．１１６', path=None),
            dict(reason='direction', written='{f:cost}', path='cost'),
            dict(reason='text field', written='{f:note}', path='note'),
        ]}


@pytest.mark.parametrize('text', [
    '2025 {f:count}', '2026-03-02 {f:count}', '2026% {f:count}', 'EUR 2026 {f:count}',
    '0.116', '11.6%', '11.59%', '11.6% [f:payout]', 'top 10 per cent', '12–15',
    'one-fifth', 'a third', 'a tenth', 'twofold', 'halving', 'trillion', 'single-digit',
    '__two__', 'a **quarter**', 'a twentieth', 'two‑fold', '{f:count} out of 100%',
    '2026_abc {f:count}', 'grew Q1 by {f:cost}', 'A {f:count} decline versus {f:cost}',
    '{f:count} out of 100.5', '&minus;{f:count}', '−**{f:cost}**', 'USD {f:cost}',
    '€\n**{f:cost}**', '{f:count} [shares]', '{f:count}−', '{f:payout} (bp)',
    'net-loss of {f:count}', 'rose and grew {f:cost}', 'up but down {f:count}',
    '{f:count} fell', 'rose {f:cost} loss', 'v{f:count}', '1. Item\n   2. Other',
])
def test_reject(text):
    assert citations.check(text, FIELDS)['rejected']


@pytest.mark.parametrize('text', [
    'June 30, 2025: {f:cost}', '{f:count} as of 2026-03-01', 'mid-2025: {f:cost}',
    '{f:count}–{f:count}', 'Growth—{f:payout}—was steady.', 'One firm in Q1.',
    '**{f:count}** out of 100', 'A {f:cost} decline followed a {f:count} increase',
    'From a gain of {f:count} to a loss of {f:cost}', 'grew sharply to {f:cost}',
    'fell last fiscal year by {f:count}', 'up; {f:cost}', 'non-negative {f:count}',
    '## Items\n1. {f:count}\n   continued\n2. {f:cost}', '10‑Qs, Q1–Q4, FY 2025, top 10',
])
def test_accept(text):
    assert citations.check(text, FIELDS)['rejected'] == []
