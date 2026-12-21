"""A1: independent checks against frozen package values, not live providers."""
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


def test_field_provenance():
    from stocklens.citations import package_fields

    fields = package_fields(load('public', 'AAPL'))
    assert fields['valuation.pe'] == dict(value=36.720478, kind='ratio', unit=None,
                                          as_of='2026-12-21', source='yahoo:info')
    assert fields['statements.annual.revenue.2026-09-30'] == dict(
        value=478834000000, kind='money', unit='USD', as_of='2026-09-30', source='yahoo')


@pytest.mark.parametrize('override', [{'sources': {'Total Revenue': 'specific'}},
                                      {'Total Revenue_source': 'specific'}])
def test_revenue_alias_keeps_metric_source(override):
    from stocklens.citations import package_fields

    income = {'source': 'parent', 'Total Revenue': {'2025-12-31': 42}, **override}
    fields = package_fields({'statements': {'annual': {'income': income}}})
    original = fields['statements.annual.income.Total Revenue.2025-12-31']
    assert original['source'] == 'specific'
    assert fields['statements.annual.revenue.2025-12-31'] == original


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
    ('AAPL', 'valuation.spot', 338.93, USD),
    ('AAPL', 'valuation.fcf_yield', 0.02762338421299593, FRACTION),
    ('AAPL', 'health.current_ratio', 1.0232, RATIO),
    ('AAPL', 'health.quick_ratio', 0.9376, RATIO),
    ('AAPL', 'health.debt_to_equity', 0.7147, RATIO),
    ('AAPL', 'health.net_debt', 43806000000, USD),
    ('AAPL', 'health.dilution_pct_yoy', -1.6313, POINTS),
    ('AAPL', 'health.share_count_history.0.shares', 14773260000, SHARES),
    ('AAPL', 'health.profitability_trends.gross_margin.2026-09-30', 47.8873, POINTS),
    ('AAPL', 'statements.annual.income.Tax Rate For Calcs.2023-09-30', 0.147, FRACTION),
    ('AAPL', 'statements.annual.balance_sheet.Share Issued.2023-09-30', 15550061000, SHARES),
    ('AAPL', 'statements.ttm.ttm.free_cash_flow', 136056000000, USD),
    ('AAPL', 'dcf.assumptions_used.growth_rate', 0.1, FRACTION),
    ('AAPL', 'dcf.assumptions_used.discount_rate', 0.1, FRACTION),
    ('AAPL', 'dcf.assumptions_used.terminal_growth', 0.025, FRACTION),
    ('AAPL', 'dcf.assumptions_used.shares', 14532182000, SHARES),
    ('AAPL', 'dcf.assumptions_used.years', 10, COUNT),
    ('AAPL', 'scenarios.bearish.assumptions_used.growth_rate', 0.05, FRACTION),
    ('AAPL', 'historical.coverage.pe', 100, POINTS),
    ('AAPL', 'historical.coverage.months', 60, COUNT),
    ('AAPL', 'historical.months.0.month', '2022-01', DATE),
    ('AAPL', 'sec.institutional.holders.0.pct_change', -0.0050999997, FRACTION),
    ('AAPL', 'sec.institutional.holders.0.pct_held', 0.0796, FRACTION),
    ('AAPL', 'sec.institutional.holders.0.value', 392179796783, USD),
    ('AAPL', 'sec.offerings.buyback_events.0.pct_change', -2.645565, POINTS),
    ('AAPL', 'sec.insiders.net_insider_shares_90d', -103306, SHARES),
    ('AAPL', 'earnings.next_earnings_date', '2027-01-28', DATE),
    ('AAPL', 'earnings.surprises.0.surprise_pct', 18.67, POINTS),
    ('AAPL', 'earnings.surprises.0.eps_actual', 1.68, USD),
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
    ('YMAX', 'dividends.cagr', 4.7905, POINTS),
    ('YMAX', 'dividends.annual_totals.2025', 7.853, USD),
    ('YMAX', 'dividends.partial_years.0', 2026, DATE),
]


def check(fields, path, value, expected):
    field = fields[path]
    assert field['value'] == value, path
    assert (field['kind'], field['unit'], field.get('scale')) == expected, path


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
    {'statements': {'annual': {'income': {'New Metric': {'2025-12-31': 1}}}}},
])
def test_unknown_company_family_raises(payload):
    from stocklens.citations import package_fields

    with pytest.raises(ValueError, match='Unknown numeric family'):
        package_fields(payload)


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


def test_intel_fixture(tmp_path):
    from stocklens.citations import intel_fields
    from stocklens.portfolio_intel import portfolio_intelligence
    from tests.fixtures import portfolio_v08 as fixture

    payload = portfolio_intelligence(fixture.build(tmp_path), as_of=fixture.AS_OF,
                                     fetch=fixture.FixtureFetch())
    fields = intel_fields(payload)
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
