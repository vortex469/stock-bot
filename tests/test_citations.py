"""A1: frozen package checks and a separately marked live indexing smoke test."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent / 'fixtures' / 'packages'
SYMBOLS = ('AAPL', 'LUNR', 'SCHD', 'YMAX')


def load(group, symbol):
    return json.loads((ROOT / group / f'{symbol}.json').read_text())


@pytest.mark.parametrize('payload', [
    {'annual_totals': {'@': 1}}, {'partial_years': {'[]': 2025}},
])
def test_literal_keys_cannot_impersonate_periods_or_lists(payload):
    from stocklens.citations import package_fields

    with pytest.raises(ValueError, match='Unknown numeric family'):
        package_fields({'dividends': payload})


@pytest.mark.parametrize('period', ['2025-Q1', '2025-03'])
def test_statement_period_formats(period):
    from stocklens.citations import package_fields

    fields = package_fields({'statements': {'quarterly': {'income': {'Revenue': {period: 10}}}}})
    assert fields['statements.quarterly.revenue.' + period]['as_of'] == period


def test_public_recording_groups():
    assert {p.stem for p in (ROOT / 'public').glob('*.json')} == set(SYMBOLS)
    assert {p.stem for p in (ROOT / 'public_partial').glob('*.json')} == {'JPM', 'O'}


def test_field_provenance():
    from stocklens.citations import package_fields

    fields = package_fields(load('public', 'AAPL'))
    assert fields['valuation.pe'] == dict(value=36.720478, kind='ratio', unit=None,
                                          as_of='2026-12-21', period_end='2026-12-21', source='yahoo:info',
                                          label='Price to earnings, as of 2026-12-21')
    assert fields['statements.annual.revenue.2026-09-30'] == dict(
        value=478834000000, kind='money', unit='USD', as_of='2026-09-30', source='yahoo',
        label='Revenue, FY2026', period_end='2026-09-30')


@pytest.mark.parametrize('override', [{'sources': {'Total Revenue': 'specific'}},
                                      {'Total Revenue_source': 'specific'}])
def test_revenue_alias_keeps_metric_source(override):
    from stocklens.citations import package_fields

    income = {'source': 'parent', 'Total Revenue': {'2025-12-31': 42}, **override}
    fields = package_fields({'statements': {'annual': {'income': income}}})
    original = fields['statements.annual.income.Total Revenue.2025-12-31']
    assert original['source'] == 'specific'
    alias = fields['statements.annual.revenue.2025-12-31']
    assert alias == {**original, 'label': 'Revenue, FY2025'}
    assert original['label'] == 'Income statement: total revenue, FY2025'


def assert_labels(fields):
    from test_portfolio_intel_wording import banned_hits

    seen = {}
    for path, field in fields.items():
        label = field['label']
        assert not banned_hits(label), (path, label)
        assert label.strip() and '_' not in label and path not in label, (path, label)
        if not path.startswith('sec.filing_intelligence.'):
            key = label.casefold(), field['period_end']
            assert key not in seen, (seen.get(key), path, label)
            seen[key] = path


@pytest.mark.parametrize('recording', sorted(ROOT.glob('*/*.json')), ids=str)
def test_recorded_labels(recording):
    from stocklens.citations import package_fields

    assert_labels(package_fields(json.loads(recording.read_text())))


@pytest.mark.parametrize('frequency', ['annual', 'quarterly', 'ttm'])
def test_statement_generation_is_not_a_reporting_period(frequency):
    from stocklens.citations import package_fields

    field = package_fields(load('public', 'AAPL'))[f'statements.{frequency}.generated_at_utc']
    assert field['label'].endswith('generation time in UTC, as of 2026-12-21')
    assert field['period_end'] == '2026-12-21'


def test_ttm_component_dates_are_quarters():
    from stocklens.citations import package_fields

    fields = package_fields(load('public', 'AAPL'))
    for i, date in enumerate(['2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30']):
        field = fields[f'statements.ttm.ttm.periods_used.{i}']
        assert field['label'].endswith(f', Quarter ended {date}')
        assert field['period_end'] == date


def test_period_labels():
    from stocklens.citations import package_fields

    fields = package_fields(load('public', 'AAPL'))
    for path, label in {
        'health.cash_burn_quarterly': 'Average quarterly operating cash flow, last four quarters',
        'statements.quarterly.revenue.2026-09-30': 'Revenue, Quarter ended 2026-09-30',
        'statements.ttm.revenue.2026-09-30': 'TTM inputs: revenue, Quarter ended 2026-09-30',
        'statements.ttm.ttm.revenue': 'Revenue, TTM ending 2026-09-30',
        'earnings.growth_trends.revenue_yoy.2026-09-30': 'Revenue growth year over year, FY2026',
        'statements.annual.derived.revenue_growth.2026-09-30': 'Calculated: revenue growth year over year, FY2026',
        'statements.quarterly.derived.earnings_growth.2026-09-30': (
            'Calculated: earnings growth year over year, Quarter ended 2026-09-30'),
        'statements.ttm.derived.gross_profit_growth.2026-09-30': (
            'TTM inputs: calculated: gross profit growth year over year, Quarter ended 2026-09-30'),
        'statements.annual.derived.operating_income_growth.2026-09-30': (
            'Calculated: operating income growth year over year, FY2026'),
        'health.profitability_trends.gross_margin.2026-09-30': 'Gross margin, Quarter ended 2026-09-30',
    }.items():
        assert fields[path]['label'] == label
        assert fields[path]['as_of'] == '2026-09-30'
    assert fields['dividends.cagr']['label'] == 'Distribution CAGR, 2022–2025'
    assert fields['dividends.trailing_yield']['label'] == (
        'Trailing yield, last 4 payments (ex-dates 2026-02-09–2026-11-12) at price as of 2026-12-21')
    assert fields['dividends.payout_ratio']['label'] == 'Payout ratio, TTM ending 2026-12-21'
    assert fields['earnings.ratings.buy']['label'] == 'Analyst ratings: positive, period not stated'
    assert fields['dividends.cagr']['period_end'] == '2025'
    assert fields['score.total']['label'] == 'Overall score, period not stated'
    assert fields['earnings.price_targets.current']['label'] == 'Current market price, as of 2026-12-21'
    assert fields['earnings.price_targets.mean']['label'] == (
        'Earnings: analyst price estimates: mean, period not stated')
    assert fields['sec.insiders.filings.0.transactions.0.shares']['label'] == (
        'Insider filing 1, transaction 1: shares, as of 2026-12-15')
    fund = package_fields(load('public', 'SCHD'))
    assert fund['dividends.etf_extras.top_holdings.0.pct']['label'] == 'Fund holding PG weight, period not stated'
    trailing = fund['dividends.trailing_yield']
    assert trailing['as_of'] == '2026-12-21'
    assert trailing['period_end'] == '2026-12-09'
    price = fund['dividends.trailing_yield_basis.price']
    assert price['label'] == 'Dividends: trailing yield calculation: price, as of 2026-12-21'
    assert price['period_end'] == '2026-12-21'
    assert fund['dividends.etf_extras.total_return_proxy']['label'] == (
        'Estimated total return, 2022-02-28–2026-12-21')


def test_payout_ratio_requires_a_stated_basis():
    from stocklens.citations import package_fields

    notes = ['payout_ratio: dividends per share with ex-dates in the fiscal year ending 2025-06-28 (1) / EPS (5)']
    pkg = {'as_of': '2026-12-21', 'dividends': {'payout_ratio': 0.2, 'notes': notes}}
    field = package_fields(pkg)['dividends.payout_ratio']
    assert field['label'] == 'Payout ratio, fiscal year ending 2025-06-28'
    assert field['period_end'] == '2025-06-28'
    notes.clear()
    assert package_fields(pkg)['dividends.payout_ratio']['label'] == 'Payout ratio, period not stated'


def test_partial_distribution_years():
    from stocklens.citations import package_fields

    pkg = load('public', 'AAPL')
    pkg['dividends']['partial_years'].append('2022')
    fields = package_fields(pkg)
    assert fields['dividends.annual_totals.2026']['label'] == 'Distributions, 2026 to date'
    assert fields['dividends.annual_totals.2022']['label'] == 'Distributions, 2022 (partial year)'
    assert fields['dividends.annual_totals.2025']['label'] == 'Annual distributions, 2025'


def test_repeated_observations_and_equivalent_sector_names():
    from stocklens.citations import package_fields

    sectors = {'realestate': 0.1, 'real_estate': 0.2}
    pkg = {'historical': {'months': [{'pe': 12}, {'pe': 13}]},
           'dividends': {'etf_extras': {'sector_weightings': sectors}}}
    fields = package_fields(pkg)
    assert_labels(fields)
    pkg['dividends']['etf_extras']['sector_weightings'] = dict(reversed(sectors.items()))
    assert package_fields(pkg) == fields


def test_no_implied_reporting_period():
    from stocklens.citations import package_fields

    pkg = {'generated_at_utc': '2026-12-22T12:00:00Z', 'as_of': '2026-12-21',
           'dividends': {'cagr': 5, 'annual_totals': {'2024': 1, '2025': 2}},
           'health': {'net_debt': 10}, 'statements': {'ttm': {'ttm': {'revenue': 42}}}}
    fields = package_fields(pkg)
    for path in ('dividends.cagr', 'health.net_debt', 'statements.ttm.ttm.revenue'):
        assert fields[path]['label'].endswith(', period not stated')
        assert fields[path]['period_end'] is None


# Hand-transcribed expectations: equal-looking numbers need not have equal scales.
USD = ('money', 'USD', None)
SHARES = ('count', 'shares', None)
COUNT = ('count', None, None)
DATE = ('date', None, None)
TEXT = ('text', None, None)
RATIO = ('ratio', None, None)
FRACTION = ('pct', None, 'fraction')
POINTS = ('pct', None, 'percentage_points')
CHECKS = [
    ('AAPL', 'name', 'Apple Inc.', TEXT),
    ('AAPL', 'profile.employees', 167000, COUNT),
    ('AAPL', 'valuation.pe', 36.720478, RATIO),
    ('AAPL', 'valuation.forward_pe', 31.978751910629708, RATIO),
    ('AAPL', 'valuation.ps', 10.286221, RATIO),
    ('AAPL', 'valuation.pb', 43.94022961933395, RATIO),
    ('AAPL', 'valuation.peg', 2.604289219858156, RATIO),
    ('AAPL', 'valuation.ev_ebitda', 28.842859074156788, RATIO),
    ('AAPL', 'valuation.ev_revenue', 10.329564368466283, RATIO),
    ('AAPL', 'valuation.spot', 338.93, USD),
    ('AAPL', 'valuation.fcf_yield', 0.02762338421299593, FRACTION),
    ('AAPL', 'health.current_ratio', 1.0232, RATIO),
    ('AAPL', 'health.quick_ratio', 0.9376, RATIO),
    ('AAPL', 'health.debt_to_equity', 0.7147, RATIO),
    ('AAPL', 'health.net_debt', 43806000000, USD),
    ('AAPL', 'health.dilution_pct_yoy', -1.6313, POINTS),
    ('AAPL', 'health.share_count_history.0.shares', 14773260000, SHARES),
    ('AAPL', 'health.profitability_trends.gross_margin.2026-09-30', 47.8873, POINTS),
    ('AAPL', 'health.profitability_trends.net_margin.2026-09-30', 26.8272, POINTS),
    ('AAPL', 'health.profitability_trends.operating_margin.2026-09-30', 31.125, POINTS),
    ('AAPL', 'statements.annual.derived.earnings_growth.2026-09-30', 18.0029, POINTS),
    ('AAPL', 'statements.annual.derived.gross_profit_growth.2026-09-30', 19.6725, POINTS),
    ('AAPL', 'statements.annual.derived.operating_income_growth.2026-09-30', 18.7997, POINTS),
    ('AAPL', 'statements.quarterly.derived.revenue_growth.2026-09-30', 11.7219, POINTS),
    ('AAPL', 'statements.ttm.derived.earnings_growth.2026-09-30', 11.8146, POINTS),
    ('AAPL', 'statements.quarterly.income.Tax Rate For Calcs.2026-09-30', 0.150104, FRACTION),
    ('AAPL', 'statements.ttm.income.Tax Rate For Calcs.2025-09-30', 0.162724, FRACTION),
    ('AAPL', 'statements.annual.income.Tax Rate For Calcs.2023-09-30', 0.147, FRACTION),
    ('AAPL', 'statements.annual.balance_sheet.Share Issued.2023-09-30', 15550061000, SHARES),
    ('AAPL', 'statements.ttm.ttm.free_cash_flow', 136056000000, USD),
    ('AAPL', 'dcf.assumptions_used.growth_rate', 0.1, FRACTION),
    ('AAPL', 'dcf.assumptions_used.discount_rate', 0.1, FRACTION),
    ('AAPL', 'dcf.assumptions_used.terminal_growth', 0.025, FRACTION),
    ('AAPL', 'dcf.assumptions_used.shares', 14532182000, SHARES),
    ('AAPL', 'dcf.assumptions_used.years', 10, COUNT),
    ('AAPL', 'scenarios.bearish.assumptions_used.growth_rate', 0.05, FRACTION),
    ('AAPL', 'scenarios.bearish.assumptions_used.discount_rate', 0.12000000000000001, FRACTION),
    ('AAPL', 'scenarios.bearish.assumptions_used.terminal_growth', 0.025, FRACTION),
    ('AAPL', 'scenarios.neutral.assumptions_used.growth_rate', 0.1, FRACTION),
    ('AAPL', 'scenarios.neutral.assumptions_used.discount_rate', 0.1, FRACTION),
    ('AAPL', 'scenarios.neutral.assumptions_used.terminal_growth', 0.025, FRACTION),
    ('AAPL', 'scenarios.bullish.assumptions_used.growth_rate', 0.15000000000000002, FRACTION),
    ('AAPL', 'scenarios.bullish.assumptions_used.discount_rate', 0.08, FRACTION),
    ('AAPL', 'scenarios.bullish.assumptions_used.terminal_growth', 0.025, FRACTION),
    ('LUNR', 'historical.coverage.ps', 56.7, POINTS),
    ('LUNR', 'historical.coverage.pb', 6.7, POINTS),
    ('LUNR', 'historical.coverage.any', 60, POINTS),
    ('AAPL', 'historical.coverage.pe', 100, POINTS),
    ('AAPL', 'historical.coverage.months', 60, COUNT),
    ('AAPL', 'historical.months.0.month', '2022-01', DATE),
    ('AAPL', 'sec.institutional.holders.0.pct_change', -0.0050999997, FRACTION),
    ('AAPL', 'sec.institutional.holders.0.pct_held', 0.0796, FRACTION),
    ('AAPL', 'sec.institutional.insiders_pct', 0.01686, FRACTION),
    ('AAPL', 'sec.institutional.institutions_pct', 0.66543996, FRACTION),
    ('AAPL', 'sec.institutional.institutions_float_pct', 0.67684996, FRACTION),
    ('AAPL', 'sec.institutional.holders.0.value', 392179796783, USD),
    ('AAPL', 'sec.offerings.buyback_events.0.pct_change', -2.645565, POINTS),
    ('AAPL', 'sec.insiders.net_insider_shares_90d', -103306, SHARES),
    ('AAPL', 'earnings.next_earnings_date', '2027-01-28', DATE),
    ('AAPL', 'earnings.surprises.0.surprise_pct', 18.67, POINTS),
    ('AAPL', 'earnings.surprises.0.eps_actual', 1.68, USD),
    ('AAPL', 'earnings.growth_trends.eps_yoy.2023-09-30', 0.3273, POINTS),
    ('AAPL', 'earnings.growth_trends.revenue_yoy.2026-09-30', 15.0598, POINTS),
    ('AAPL', 'dividends.yoy_growth.2025', 4.0404, POINTS),
    ('AAPL', 'dividends.trailing_yield', 0.3157, POINTS),
    ('AAPL', 'dividends.forward_yield', 0.3186, POINTS),
    ('AAPL', 'dividends.payout_ratio', 0.1159, FRACTION),
    ('AAPL', 'dividends.coverage', 8.6544, RATIO),
    ('AAPL', 'score.weights_used.financial_health', 0.2, FRACTION),
    ('LUNR', 'health.interest_coverage', -7.5571, RATIO),
    ('LUNR', 'health.cash_runway_quarters', 35.0039, COUNT),
    ('LUNR', 'statements.annual.derived.revenue_growth.2024-12-31', 186.6086, POINTS),
    ('LUNR', 'sec.offerings.dilution_events.0.pct_change', 27.319494, POINTS),
    ('SCHD', 'dividends.etf_extras.total_assets', 123371577344, USD),
    ('SCHD', 'dividends.etf_extras.total_return_proxy', 0.514371, FRACTION),
    ('SCHD', 'dividends.etf_extras.top_holdings.0.pct', 0.045671802, FRACTION),
    ('SCHD', 'dividends.etf_extras.sector_weightings.energy', 0.1466, FRACTION),
    ('SCHD', 'dividends.etf_extras.sector_weightings.technology', 0.16379999, FRACTION),
    ('SCHD', 'dividends.etf_extras.sector_weightings.realestate', 0, FRACTION),
    ('SCHD', 'score.weights_used.distribution_stability', 0.3, FRACTION),
    ('LUNR', 'score.weights_used.growth', 0.15789473684210525, FRACTION),
    ('YMAX', 'dividends.cagr', 4.7905, POINTS),
    ('YMAX', 'dividends.annual_totals.2025', 7.853, USD),
    ('YMAX', 'dividends.partial_years.0', 2026, DATE),
]


def check(fields, path, value, expected):
    field = fields[path]
    assert field['value'] == value, path
    assert (field['kind'], field['unit'], field.get('scale')) == expected, path


@pytest.mark.parametrize('symbol, label, value, unit', [
    ('JPM', 'Preferred Shares Number', 391850000, SHARES),
    ('JPM', 'Net Loan', 1467664000000, USD),
    ('O', 'Investment Properties', 53413903000, USD),
])
def test_recorded_bank_and_reit_statements(symbol, label, value, unit):
    from stocklens.citations import package_fields

    pkg = load('public_partial', symbol)
    assert pkg['symbol'] == symbol
    fields = package_fields(pkg)
    assert fields.metadata['skipped_statement_labels'] == []
    check(fields, f'statements.annual.balance_sheet.{label}.2025-12-31', value, unit)


@pytest.mark.network
@pytest.mark.parametrize('symbol', ['MSFT', 'NVDA', 'JPM', 'O', 'XOM'])
def test_live_equity_package_indexes_statements(symbol):
    from stocklens.citations import package_fields
    from stocklens.company import company_package

    fields = package_fields(company_package(symbol))
    assert any(path.startswith('statements.annual.balance_sheet.') and field['kind'] == 'money'
               for path, field in fields.items())


@pytest.mark.parametrize('symbol', SYMBOLS)
@pytest.mark.parametrize('group', ['public', 'synthetic'])
def test_frozen_packages(group, symbol):
    from stocklens.citations import package_fields

    pkg = load(group, symbol)
    fields = package_fields(pkg)
    assert pkg == load(group, symbol)
    assert fields == package_fields(pkg)
    check(fields, 'symbol', symbol, TEXT)
    if group == 'public':
        assert len({path for _, path, _, _ in CHECKS}) >= 40
        for sym, path, value, expected in CHECKS:
            if sym == symbol:
                check(fields, path, value, expected)
    else:
        if pkg['quote_type'] == 'equity':
            check(fields, 'valuation.fcf_yield', 0.03, FRACTION)
            check(fields, 'statements.annual.revenue.2025-09-30', 100, USD)
        else:
            check(fields, 'valuation.pe', 25, RATIO)
            for key in pkg['valuation']['not_applicable']:
                assert pkg['valuation'].get(key) is None
                assert 'valuation.' + key not in fields
    for field in fields.values():
        assert field['source'] and field['as_of']
        if field['kind'] == 'pct':
            assert field['scale'] in ('fraction', 'percentage_points')
        else:
            assert 'scale' not in field


@pytest.mark.parametrize('payload', [
    {'health': {'new_margin': 1}}, {'score': {'new_score': 1}},
    {'valuation': {'new_pct': 1}}, {'unexpected': {'pe': 1}},
    {'statements': {'annual': {'derived': {'New Metric': {'2025-12-31': 1}}}}},
    {'statements': {'annual': {'other': {'New Metric': {'2025-12-31': 1}}}}},
    {'statements': {'weekly': {'income': {'New Metric': {'2025-12-31': 1}}}}},
    {'statements': {'annual': {'income': {'Revenue': {'bad period': 1}}}}},
])
def test_unknown_company_family_raises(payload):
    from stocklens.citations import package_fields

    with pytest.raises(ValueError, match='Unknown numeric family'):
        package_fields(payload)


@pytest.mark.parametrize('frequency', ['annual', 'quarterly', 'ttm'])
def test_reviewed_statement_units(frequency):
    from stocklens.citations import package_fields

    rows = {'income': ['Write Off', 'Otherunder Preferred Stock Dividend'],
            'balance_sheet': ['Non Current Prepaid Assets', 'Preferred Shares Number'],
            'cash_flow': ['Preferred Stock Payments', 'Preferred Stock Dividend Paid']}
    block = {section: {name: {'2025-12-31': 42} for name in names}
             for section, names in rows.items()}
    fields = package_fields({'statements': {frequency: block}})
    assert not fields.metadata['skipped_statement_labels']
    for section, names in rows.items():
        for name in names:
            check(fields, f'statements.{frequency}.{section}.{name}.2025-12-31', 42,
                  SHARES if name == 'Preferred Shares Number' else USD)


def test_unknown_statement_rows_are_uncitable_and_recorded_by_name_only():
    from stocklens.citations import package_fields

    row = {'2024': 92345, '2025': 98765}
    fields = package_fields({'statements': {'annual': {
        'income': {'Unknown': row, 'Revenue': {'2025-12-31': 10}},
        'balance_sheet': {'Unknown': row}, 'cash_flow': {'Another': row},
    }}})
    assert fields.metadata == {'skipped_statement_labels': ['Another', 'Unknown']}
    assert set(fields) == {'statements.annual.income.Revenue.2025-12-31',
                           'statements.annual.revenue.2025-12-31'}
    assert package_fields({}).metadata['skipped_statement_labels'] == []


@pytest.mark.parametrize('payload', [
    {'income': {'new_amount': 1}}, {'risk': {'new_pct': 1}},
    {'concentration': {'flags': [{'metric': 'new_pct', 'threshold': 1}]}},
])
def test_unknown_intel_family_raises(payload):
    from stocklens.citations import intel_fields

    with pytest.raises(ValueError, match='Unknown numeric family'):
        intel_fields(payload)


@pytest.mark.parametrize('key,expected', [
    ('fcf_margin', FRACTION), ('roe_proxy', FRACTION), ('net_margin_trend_pp', POINTS),
    ('sector_weight_max', FRACTION), ('split_ratio', RATIO),
])
def test_score_input_measures(key, expected):
    from stocklens.citations import package_fields

    fields = package_fields({'score': {'inputs': {key: 0.25}}})
    check(fields, 'score.inputs.' + key, 0.25, expected)


def test_split_step_ratio():
    from stocklens.citations import package_fields

    fields = package_fields({'sec': {'offerings': {'split_steps': [{'split_ratio': 4}]}}})
    check(fields, 'sec.offerings.split_steps.0.split_ratio', 4, RATIO)


def test_not_applicable_overrides_stale_values_and_aliases():
    from stocklens.citations import package_fields

    pkg = {'not_applicable': ['health'], 'health': {'net_debt': 42},
           'valuation': {'not_applicable': ['ps', 'pb'], 'ps': 5, 'pb': 'n/m', 'pe': 25},
           'statements': {'annual': {'income': {'not_applicable': ['Total Revenue'],
                                                'Total Revenue': {'2025-12-31': 100}}}}}
    fields = package_fields(pkg)
    assert set(fields) == {'valuation.pe'}


def test_text_is_not_numeric_evidence():
    from stocklens.citations import package_fields

    pkg = {'profile': {'business_summary': '2025-10-01'}, 'valuation': {'pe': 'n/m'},
           'dividends': {'variable_distributions': True}, 'currency': 'CAD',
           'health': {'net_debt': 0}}
    fields = package_fields(pkg)
    check(fields, 'profile.business_summary', '2025-10-01', TEXT)
    check(fields, 'valuation.pe', 'n/m', TEXT)
    check(fields, 'health.net_debt', 0, ('money', 'CAD', None))
    assert 'dividends.variable_distributions' not in fields


@pytest.fixture
def intel_payload(tmp_path):
    from stocklens.portfolio_intel import portfolio_intelligence
    from tests.fixtures import portfolio_v08 as fixture

    return portfolio_intelligence(fixture.build(tmp_path), as_of=fixture.AS_OF,
                                  fetch=fixture.FixtureFetch())


def unregistered_families(intel_payload):
    # Inspect the raw inputs, not just the leaves the flattener chose to emit.
    from stocklens.citation_measures import REGISTRY, numeric_family

    def families(value, path=(), row=None):
        if isinstance(value, dict):
            for key, child in value.items():
                yield from families(child, (*path, key), value)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                yield from families(child, (*path, i), row)
        elif type(value) in (int, float):
            yield numeric_family(path, row)

    observed = set(families(intel_payload, ('intel',)))
    for group in ('public', 'public_partial', 'synthetic'):
        for recording in (ROOT / group).glob('*.json'):
            observed.update(families(load(group, recording.stem)))
    return observed.difference(REGISTRY)


def test_every_numeric_family_is_registered(intel_payload):
    assert not unregistered_families(intel_payload)


def test_guard_detects_missing_company_and_intel_families(monkeypatch, intel_payload):
    from stocklens.citation_measures import REGISTRY

    removed = {('valuation', 'peg'), ('intel', 'holdings_count')}
    for family in removed:
        monkeypatch.delitem(REGISTRY, family)
    assert unregistered_families(intel_payload) == removed


@pytest.mark.parametrize('symbol', SYMBOLS)
def test_validate_synthetic_package(symbol):
    from stocklens.citations import check, package_fields, render

    fields = package_fields(load('synthetic', symbol))
    path = ('valuation.spot' if symbol in ('SCHD', 'YMAX') else
            'statements.annual.income.revenue.2025-09-30')
    text = f'{{f:{path}}}'
    assert check(text, fields) == dict(placeholders=1, rejected=[])
    assert render(text, fields) == f'$100.00 [f:{path}]'
    assert check(f'$100 [f:{path}]', fields)['rejected']


def test_validate_public_payout():
    from stocklens.citations import check, package_fields, render

    fields = package_fields(load('public', 'AAPL'))
    text = '{f:dividends.payout_ratio}'
    assert check(text, fields) == dict(placeholders=1, rejected=[])
    assert render(text, fields) == '11.6% [f:dividends.payout_ratio]'
    for written in ('11.59%', '11.6%', '0.116%', '0.116'):
        assert check(written, fields)['rejected']


def test_validate_intel(intel_payload):
    from stocklens.citations import check, intel_fields, render

    fields = intel_fields(intel_payload)
    text = 'Weight {f:intel.allocation.by_holding.0.weight_pct}'
    assert check(text, fields) == dict(placeholders=1, rejected=[])
    assert render(text, fields) == 'Weight 45.3% [f:intel.allocation.by_holding.0.weight_pct]'
    assert check('Weight 45.27%', fields)['rejected']


def test_intel_fixture(intel_payload):
    from stocklens.citations import intel_fields

    fields = intel_fields(intel_payload)
    assert_labels(fields)
    assert fields['intel.risk.weights.FXA']['label'] == 'Risk: weights: FXA, 2023-06-30–2026-06-30'
    assert fields['intel.allocation.by_holding.0.weight_pct']['label'] == (
        'Allocation for FXE1: weight percentage, as of 2026-06-30')
    assert fields['intel.quality.holdings.0.score']['label'] == 'Quality for FXA: score, as of 2026-06-30'
    assert fields['intel.income.by_holding.2.ttm_market']['label'] == (
        'Income for FXE1: market-based TTM income, TTM ending 2026-06-30')
    assert fields['intel.allocation.lookthrough.stocks.0.effective_pct']['label'] == (
        'Underlying holding FXA: effective percentage, as of 2026-06-30')
    assert fields['intel.risk.worst_quarter.return_pct']['label'] == (
        'Worst quarterly return, Quarter ended 2026-03-31')
    assert fields['intel.risk.max_drawdown.pct']['label'].endswith(', 2026-02-26–2026-03-13')
    assert fields['intel.income.ttm_recorded.total']['label'] == (
        'Recorded income, TTM ending 2026-06-30')
    assert all(k.startswith('intel.') and f['source'] and f['as_of'] for k, f in fields.items())
    for path, value, expected in [
        ('holdings_count', 4, COUNT),
        ('allocation.total_value', 19660, USD),
        ('allocation.by_asset_type.etf', 75.7884, POINTS),
        ('allocation.by_holding.0.weight_pct', 45.2696, POINTS),
        ('allocation.lookthrough.stocks.0.via.0.pct_of_portfolio', 3.6216, POINTS),
        ('concentration.flags.0.threshold', 20, POINTS),
        ('concentration.flags.2.value', 0.340301, RATIO),
        ('income.ttm_recorded.total', 360, USD),
        ('income.yield_on_cost_pct.forward', 31.2832, POINTS),
        ('performance.difference_pct_points', 20.6903, POINTS),
        ('performance.series.dates.0', '2026-01-02', DATE),
        ('performance.series.portfolio_index.0', 100, COUNT),  # index points
        ('risk.weights.FXA', 0.209968, FRACTION),
        ('risk.max_drawdown.pct', -15.8658, POINTS),
        ('risk.correlation.matrix.0.0', 1, RATIO),
        ('risk.worst_quarter.period', '2026-Q1', DATE),
        ('quality.coverage_pct', 69.4812, POINTS),
    ]:
        check(fields, 'intel.' + path, value, expected)
    assert fields['intel.performance.series.portfolio_index.0']['as_of'] == '2026-01-02'
    assert fields['intel.allocation.by_holding.0.market_value']['source'] == 'ledger × yahoo:quote'
    assert fields['intel.income.ttm_recorded.total']['source'] == 'ledger'
