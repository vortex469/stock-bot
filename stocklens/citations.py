"""Pure citation index over the company and intelligence payloads (§3.1)."""
import math
import re

from .fundamentals import REVENUE_ALIASES

_PERIOD = re.compile(r'\d{4}(?:-Q[1-4]|-\d\d(?:-\d\d)?)?')

_FRACTION = ('pct', 'fraction')
_POINTS = ('pct', 'percentage_points')
_SHARES = {
    'shares', 'shares_reported', 'shares_from', 'shares_to', 'net_insider_shares_90d',
    'Share Issued', 'Ordinary Shares Number', 'Treasury Shares Number',
    'Basic Average Shares', 'Diluted Average Shares',
}
_DATES = {
    'as_of', 'as_of_period', 'generated_at', 'generated_at_utc', 'period', 'period_end',
    'period_start', 'periods', 'periods_used', 'from_period', 'to_period', 'date_reported',
    'start', 'end', 'from', 'to', 'month', 'date', 'dates', 'filed', 'partial_years',
    'lookback_start', 'peak', 'trough', 'recovery',
}


def _metric(path):
    # Period-keyed series and lists take the measure of their parent.
    return path[-2] if len(path) > 1 and (path[-1].isdigit() or _PERIOD.fullmatch(path[-1])) else path[-1]


def _company_measure(path):
    section, key = path[0], _metric(path)
    if section == 'score':
        # Rubric points are counts of points, not percentages.
        return _FRACTION if 'weights_used' in path else ('count', None)
    if key == 'partial_years':
        return 'date', None
    if key in _SHARES:
        return 'count', None
    if path[:2] == ('historical', 'coverage'):
        return ('count', None) if key == 'months' else _POINTS
    # Yahoo ownership changes are fractions; XBRL share-series changes are ×100.
    if key == 'pct_change':
        return _FRACTION if 'holders' in path else _POINTS
    if key in {'Tax Rate For Calcs', 'fcf_yield', 'growth_rate', 'discount_rate',
               'terminal_growth', 'payout_ratio', 'total_return_proxy', 'pct_held',
               'insiders_pct', 'institutions_pct', 'institutions_float_pct'} or (
            'sector_weightings' in path or ('top_holdings' in path and key == 'pct')):
        return _FRACTION
    if key.endswith(('_growth', '_margin', '_pct', '_yoy')) or key in {
            'cagr', 'trailing_yield', 'forward_yield', 'dividend_yield', 'pct'}:
        return _POINTS
    if key in {'pe', 'forward_pe', 'ps', 'pb', 'peg', 'ev_ebitda', 'ev_revenue',
               'current_ratio', 'quick_ratio', 'debt_to_equity', 'coverage', 'interest_coverage'}:
        return 'ratio', None
    if key == 'split_factor':
        return 'multiple', None
    if key in {'years', 'cash_runway_quarters', 'negative_fcf_streak', 'payments'} or 'ratings' in path:
        return 'count', None
    if section in {'statements', 'dcf', 'scenarios', 'earnings', 'dividends', 'health'} or key in {
            'spot', 'value', 'price', 'market_cap'}:
        return 'money', None
    return 'count', None


def _intel_measure(path, row):
    key = path[-1]
    if path[:2] == ('risk', 'weights'):
        return _FRACTION
    if 'flags' in path and key in {'threshold', 'value'}:
        key = row['metric']
    if key.endswith('_pct') or key in {'pct', 'pct_of_portfolio', 'difference_pct_points'}:
        return _POINTS
    if 'yield_on_cost_pct' in path or (path[0] == 'allocation' and path[1] in {
            'by_asset_type', 'by_etf_category', 'by_sector_direct', 'by_sector_lookthrough'}):
        return _POINTS
    if key in {'hhi', 'lookthrough_hhi', 'beta_vs_spy'} or 'matrix' in path:
        return 'ratio', None
    if path[0] in {'income', 'allocation'} or key in {
            'dollar_gain', 'distributions_received', 'same_flows_gain', 'same_flows_value'}:
        return 'money', None
    return 'count', None


def _as_of(row, inherited):
    for key in ('period_end', 'as_of_period', 'date_reported', 'reported_date', 'ex_date',
                'report_date', 'filing_date', 'to_period', 'period', 'month', 'as_of'):
        date = row.get(key)
        if isinstance(date, str) and _PERIOD.fullmatch(date):
            return date
    if row.get('periods_used'):
        return row['periods_used'][-1]
    return inherited


def _flatten(payload, prefix):
    fields = {}

    def visit(value, path, as_of, source, currency, row, sources):
        if isinstance(value, dict):
            source = value.get('source') or source
            sources = value.get('sources') or sources
            currency = value.get('currency') or currency
            as_of = _as_of(value, as_of)
            # Resolve §3.1's shorthand once, then reuse the original field's provenance.
            revenue = None
            if len(path) == 3 and path[0] == 'statements' and path[-1] == 'income':
                revenue = next((n for n in (*REVENUE_ALIASES, 'revenue') if n in value), None)
            for key, child in value.items():
                key = str(key)
                period = key if _PERIOD.fullmatch(key) else as_of
                if key == 'shares_from':
                    period = value.get('from_period') or period
                origin = sources.get(key) or value.get(key + '_source') or source
                visit(child, (*path, key), period, origin, currency, value, sources)
                if key == revenue:
                    visit(child, (*path[:-1], 'revenue'), period, origin, currency, value, sources)
            return
        if isinstance(value, list):
            dates = row.get('dates', []) if path[:2] == ('performance', 'series') else []
            for i, item in enumerate(value):
                period = dates[i] if i < len(dates) else as_of
                visit(item, (*path, str(i)), period, source, currency, row, sources)
            return
        key = _metric(path)
        if isinstance(value, str):
            dated = key in _DATES or key.endswith('_date') or 'growth_not_meaningful' in path
            kind = 'date' if dated and _PERIOD.fullmatch(value.split('T')[0]) else 'text'
            scale = None
        elif type(value) in (int, float) and math.isfinite(value):
            kind, scale = _intel_measure(path, row) if prefix else _company_measure(path)
        else:
            return
        unit = currency if kind == 'money' else None
        if kind == 'count' and key in _SHARES:
            unit = 'shares'
        field = dict(value=value, kind=kind, unit=unit, as_of=as_of, source=source)
        if scale:
            field['scale'] = scale
        fields[prefix + '.'.join(path)] = field

    default_source = 'portfolio_intelligence' if prefix else 'company_package'
    visit(payload, (), payload.get('generated_at_utc'), default_source, 'USD', {}, {})
    return fields


def package_fields(pkg):
    """Index a company package by dotted paths, with zero-based list indices."""
    return _flatten(pkg, '')


def intel_fields(payload):
    """Index the v0.8 intelligence payload in its own citation namespace."""
    return _flatten(payload, 'intel.')
