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
            dict(reason='invalid character', written='０．１１６', path=None),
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


@pytest.mark.parametrize('text', [
    'Twice', 'THRICE', 'a full third of cash', 'an extra eighth;', 'one more fifth',
    'a final quarter of sales', '(a full third)', '“a further fifth”.',
    'one-dollar', 'one per cent', 'one basis point',
    'fi**ve**', 'À[]ƀ', 'go\\od', 'fine\0', 'fine\x7f', '×', '÷', 'ɐ', 'ﬁve',
    'Q１', 'fіve', 'tw\u200bo', 'a\u0301', '🟢', '<É>', '<?xml', '<!--', '&copy;', '&#x61;',
    'top 101', 'FY 2099', 'CY2099', 'Metrics:\n9. High', '1. Cost:\n3. Payout',
])
def test_a11_prose_reject(text):
    assert citations.check(text, FIELDS)['rejected']


def test_a11_package_years_and_character_boundaries():
    fields = {**FIELDS, 'series.2024-Q2': dict(kind='date', value='2023-10')}
    text = 'ÀÖ Øö øɏ M&A; AT&T…\n\n1. FY2023, CY 2024, FY2025, FY 2026:\n2. A strong third quarter'
    assert not citations.check(text, fields)['rejected']
    assert citations.check('2023', fields)['rejected']
    assert not citations.check('{f:東京}', {'東京': FIELDS['count']})['rejected']


@pytest.mark.parametrize('unit', 'tn trn mm mil bil pct pts'.split())
def test_a11_units(unit):
    for text in (f'{unit} {{f:cost}}', f'{{f:count}}\n**{unit}**', f'one-{unit}'):
        assert citations.check(text, FIELDS)['rejected']


@pytest.mark.parametrize('word', 'points shares real won k m b t x'.split())
def test_a12_ambiguous_units(word):
    for text in (f'{word} {{f:cost}}', f'one-{word}', f'Q1 {word}', f'2025 {word}: {{f:cost}}'):
        assert not citations.check(text, FIELDS)['rejected']
    assert citations.check(f'{{f:count}}\n**{word}**', FIELDS)['rejected']


def test_a12_ticker_identity_precedes_accent_folding():
    assert not citations.check('Ø12', FIELDS, tickers=['Ø12'])['rejected']
    assert citations.check('Ø12', FIELDS, tickers=['O12'])['rejected']


def test_a12_original_spelling_and_boundaries():
    assert citations.check('Łódź: fíve', FIELDS)['rejected'] == [
        dict(reason='typed figure', written='fíve', path=None)]
    assert citations.check('a [much-better-than-expected-final] fifth.', FIELDS)['rejected']
    assert not citations.check('a much-better-than-expected-final-full fifth.', FIELDS)['rejected']
    assert citations.check('1. Item\n\nProse\n2. Item', FIELDS)['rejected']
    assert citations.check('$AB12', FIELDS, tickers=['AB12'])['rejected']


def test_bullet_requires_a_word_on_its_own_line():
    assert citations.check('({f:cost})\n- Growth: {f:payout}', FIELDS)['rejected']
    for gap in ('\n- Growth: ', '\r\n  - **Growth:** ', '\n- _Payout_ '):
        assert not citations.check('{f:cost}' + gap + '{f:payout}', FIELDS)['rejected']
    for gap in (' - Growth: ', '\n- ', '\n- **', '\n-\nGrowth: ', '\n− Growth: '):
        assert citations.check('{f:cost}' + gap + '{f:payout}', FIELDS)['rejected']
