"""Display names and stated reporting spans for the citation index."""
import re

from .citation_measures import PERIOD

_UNSTATED = 'period not stated'
_MEASURES = {
    ('score', 'total'): 'overall score',
    ('earnings', 'price_targets', 'current'): 'current market price',
    ('dividends', 'etf_extras', 'total_return_proxy'): 'estimated total return',
    ('dividends', 'coverage'): 'distribution coverage',
    ('risk', 'max_drawdown', 'pct'): 'maximum drawdown',
    ('risk', 'worst_quarter', 'return_pct'): 'worst quarterly return',
    ('risk', 'worst_month', 'return_pct'): 'worst monthly return',
    ('income', 'ttm_recorded', 'total'): 'recorded income',
    ('income', 'ttm_market', 'total'): 'income from market data',
}
_NAMES = {
    'pe': 'price to earnings', 'forward_pe': 'forward price to earnings',
    'ps': 'price to sales', 'pb': 'price to book', 'peg': 'price to earnings relative to growth',
    'ev_ebitda': 'enterprise value to EBITDA', 'ev_revenue': 'enterprise value to revenue',
    'spot': 'market price', 'market_cap': 'market capitalization', 'realestate': 'real estate',
    'cash_burn_quarterly': 'average quarterly operating cash flow', 'cash_runway_quarters': 'cash runway in quarters',
    'dilution_pct_yoy': 'share dilution year over year', 'negative_fcf_streak': 'consecutive periods of negative free cash flow',
    'cagr': 'distribution CAGR', 'annual_totals': 'annual distributions',
    'yoy_growth': 'distribution growth year over year', 'revenue_yoy': 'revenue growth year over year',
    'revenue_growth': 'revenue growth year over year', 'earnings_growth': 'earnings growth year over year',
    'gross_profit_growth': 'gross profit growth year over year',
    'operating_income_growth': 'operating income growth year over year',
    'eps_yoy': 'earnings per share growth year over year', 'eps_actual': 'actual earnings per share',
    'eps_estimate': 'estimated earnings per share', 'surprise_usd': 'earnings surprise in dollars',
    'surprise_pct': 'earnings surprise percentage', 'trailing_yield_basis': 'trailing yield calculation',
    'present_value_fcfs': 'present value of free cash flows', 'net_insider_shares_90d': 'net insider shares over 90 days',
    'shares_from': 'starting shares', 'shares_to': 'ending shares', 'pct_held': 'ownership percentage',
    'pct_change': 'percentage change', 'institutions_float_pct': 'institutional share of float',
    'insiders_pct': 'insider ownership', 'institutions_pct': 'institutional ownership',
    'risk_factor_diff': 'changes in risk factors', 'acquired_disposed': 'transaction direction',
    'generated_at_utc': 'generation time in UTC', 'quote_type': 'security type',
    'as_of_period': 'reporting period', 'as_of': 'observation date', 'ttm': 'TTM',
    'derived': 'calculated', 'price_targets': 'analyst price estimates',
    'buy': 'positive', 'strong_buy': 'strongly positive', 'hold': 'neutral',
    'sell': 'negative', 'strong_sell': 'strongly negative', 'buyback_events': 'share repurchases',
    'Tax Rate For Calcs': 'tax rate used in calculations', 'Other Gand A': 'other general and administrative expenses',
    'Diluted NI Availto Com Stockholders': 'diluted net income available to common shareholders',
    'Restructuring And Mergern Acquisition': 'restructuring, mergers and acquisitions',
    'Provisionand Write Offof Assets': 'provisions and asset write-offs',
    'Financial Assets Designatedas Fair Value Through Profitor Loss Total': 'financial assets at fair value through profit or loss',
    'top3_pct': 'share of the three largest holdings', 'beta_vs_spy': 'beta relative to SPY',
    'volatility_annual_pct': 'annualized volatility', 'difference_pct_points': 'difference in percentage points',
    'twr_pct': 'time-weighted return', 'yoc_forward_pct': 'forward yield on cost',
    'ttm_recorded': 'recorded TTM income', 'ttm_market': 'market-based TTM income',
    'min_overlap': 'minimum overlap', 'by_sector_direct': 'direct sector allocation',
    'by_sector_lookthrough': 'sector allocation including fund holdings', 'lookthrough': 'underlying holdings',
}
_WORDS = {'sec': 'SEC', 'etf': 'ETF', 'dcf': 'discounted cash flow', 'fcf': 'free cash flow',
          'eps': 'earnings per share', 'pct': 'percentage', 'hhi': 'concentration index',
          'ppe': 'property, plant and equipment', 'ebit': 'EBIT', 'ebitda': 'EBITDA',
          'cfo': 'from operations', 'nav': 'net asset value', 'url': 'link', 'vs': 'versus',
          'dueto': 'due to', 'duefrom': 'due from', 'investmentin': 'investment in',
          'pensionand': 'pension and', 'tradeand': 'trade and'}


def _words(key):
    if isinstance(key, int):
        return f'item {key + 1}'
    if key in _NAMES:
        return _NAMES[key]
    return ' '.join(_WORDS.get(word, word) for word in key.lower().replace('_', ' ').split())


def _name(path, row, intel):
    root, *parts = path
    if path in _MEASURES:
        return _MEASURES[path]
    if intel:
        if path[:2] == ('risk', 'weights') and len(path) == 3:
            return f'risk: weights: {path[-1].upper()}'
        symbol = (row.get('symbol') or '').upper()
        if len(parts) == 3 and parts[0] in ('by_holding', 'holdings'):
            holding = symbol or f'holding {parts[1] + 1}'
            return f'{root} for {holding}: {_words(parts[2])}'
        if path[:3] == ('allocation', 'lookthrough', 'stocks') and symbol:
            return f'underlying holding {symbol}: {_words(path[-1])}'
        return ': '.join(_words(k) for k in path)
    if path[:2] == ('earnings', 'ratings'):
        return 'analyst ratings: ' + _words(path[-1])
    if path[:3] == ('sec', 'insiders', 'filings') and len(path) == 7 and path[4] == 'transactions':
        return f'insider filing {path[3] + 1}, transaction {path[5] + 1}: {_words(path[6])}'
    if path[:3] == ('sec', 'institutional', 'holders') and len(path) == 5:
        return f'institutional holder {path[3] + 1}: {_words(path[4])}'
    if root == 'score' and len(parts) >= 2:
        component = _words(parts[1])
        if parts[0] == 'weights_used':
            return f'weight of {component} in the score'
        if parts[0] == 'component_scores':
            return f'{component} score summary'
        if parts[0] in ('components', 'component_details') and parts[-1] == 'score':
            section = 'breakdown' if parts[0] == 'components' else 'details'
            return f'{component} score ({section})'
    if root == 'statements' and len(parts) > 1:
        frequency, *items = parts
        if items[0] == 'ttm':
            return ': '.join(map(_words, items[1:]))
        # The TTM package also carries a copy of its underlying quarterly frames.
        prefix = 'TTM inputs: ' if frequency == 'ttm' else ''
        if items[0] == 'income':
            items[0] = 'income statement'
        elif items[0] == 'cash_flow':
            items[0] = 'cash flow statement'
        elif items[0] not in ('revenue', 'balance_sheet', 'derived'):
            prefix += _words(frequency) + ' '
        return prefix + ': '.join(map(_words, items))
    if path == ('valuation', 'pe') and row.get('pe_basis') == 'holdings':
        return 'holdings price to earnings'
    if path[:2] in (('health', 'profitability_trends'), ('earnings', 'growth_trends')):
        return _words(path[-1])
    if path[:3] == ('dividends', 'etf_extras', 'sector_weightings'):
        return _words(path[-1]) + ' sector weight'
    if path[:3] == ('dividends', 'etf_extras', 'top_holdings') and path[-1] == 'pct':
        holding = (row.get('symbol') or '').upper() or row.get('name') or path[3] + 1
        return f'fund holding {holding} weight'
    if root in ('health', 'valuation', 'dividends', 'profile') and len(parts) == 1 and parts[0] not in (
            'name', 'symbol', 'as_of', 'notes', 'errors', 'source'):
        return _words(parts[0])
    if root == 'historical' and parts[0] == 'months' and len(parts) == 3:
        return 'historical ' + _words(parts[-1])
    return ': '.join(map(_words, path))


def _reporting_period(end, frequency):
    if not end:
        return _UNSTATED
    if frequency == 'annual':
        return 'FY' + end[:4]
    if frequency == 'quarterly':
        if re.fullmatch(r'\d{4}-\d\d-\d\d', end):
            return f'Quarter ended {end}'
        # A fiscal quarter number alone does not identify a calendar date.
        return 'quarter end not stated' if '-Q' in end else end
    return end


def _payout_span(row, as_of):
    # Only the calculation note in earnings_div states the basis actually used.
    prefix = 'payout_ratio: dividends per share with ex-dates in the '
    for note in row.get('notes') or ():
        if not isinstance(note, str) or not note.startswith(prefix):
            continue
        basis = note[len(prefix):].split(' (', 1)[0]
        if basis == 'trailing 12 months':
            return (f'TTM ending {as_of}' if as_of else basis), as_of
        match = re.fullmatch(r'fiscal year ending (\d{4}-\d\d-\d\d)', basis)
        if match:
            return basis, match[1]
    return _UNSTATED, None


def _span(path, row, package, period):
    if path[0] == 'statements' and path[-1] == 'generated_at_utc':
        return (f'as of {period}' if period else _UNSTATED), period
    if path[:4] == ('statements', 'ttm', 'ttm', 'periods_used'):
        return _reporting_period(period, 'quarterly'), period
    if path == ('health', 'cash_burn_quarterly'):
        return 'last four quarters', period
    if path == ('dividends', 'cagr'):
        # Match earnings_div: only years explicitly identified as complete count.
        if row.get('partial_years') is not None:
            years = sorted(set(map(str, row.get('annual_totals') or {})) - set(map(str, row['partial_years'])))
            if len(years) >= 2:
                return f'{years[0]}–{years[-1]}', years[-1]
        return _UNSTATED, None
    if path in (('dividends', 'trailing_yield_basis', 'price'), ('earnings', 'price_targets', 'current')):
        price_date = row.get('price_date') or period or package.get('as_of')
        return (f'as of {price_date}' if price_date else _UNSTATED), price_date
    if path == ('dividends', 'payout_ratio'):
        return _payout_span(row, row.get('as_of') or package.get('as_of'))
    if path == ('dividends', 'trailing_yield'):
        row = row.get('trailing_yield_basis') or {}
        count = row.get('payments')
        if count and row.get('from') and row.get('to'):
            payments = 'last payment' if count == 1 else f'last {count} payments'
            span = f"{payments} (ex-dates {row['from']}–{row['to']})"
            price_date = row.get('price_date') or row.get('as_of') or period or package.get('as_of')
            if price_date:
                span += f' at price as of {price_date}'
            return span, row['to']
    if path == ('dividends', 'etf_extras', 'total_return_proxy'):
        row = row.get('total_return_proxy_window') or {}
    if path[:2] == ('risk', 'worst_quarter'):
        # Portfolio returns explicitly use calendar quarters.
        end = row.get('period')
        if end and re.fullmatch(r'\d{4}-Q[1-4]', end):
            day = ('03-31', '06-30', '09-30', '12-31')[int(end[-1]) - 1]
            end = f'{end[:4]}-{day}'
        return _reporting_period(end, 'quarterly'), end
    if path[:2] == ('risk', 'worst_month'):
        return row.get('period') or _UNSTATED, row.get('period')
    if path[:2] == ('risk', 'max_drawdown'):
        if row.get('peak') and row.get('trough'):
            return f"{row['peak']}–{row['trough']}", row['trough']
        return _UNSTATED, None
    if path[:2] in (('income', 'ttm_recorded'), ('income', 'ttm_market')) and len(path) == 3:
        end = (row.get('window') or {}).get('to') or period
        return (f'TTM ending {end}' if end else _UNSTATED), end
    if path[0] in ('risk', 'performance') and 'series' not in path:
        row = package[path[0]].get('window') or row
    for left, right in (('from', 'to'), ('start', 'end'), ('from_period', 'to_period'), ('period_start', 'period_end')):
        start, end = row.get(left), row.get(right)
        if all(isinstance(v, str) and PERIOD.fullmatch(v) for v in (start, end)):
            if path[-1] in ('shares_from', 'start_close'):
                return start, start
            if path[-1] in ('shares_to', 'end_close'):
                return end, end
            return f'{start}–{end}', end
    if path[:3] == ('statements', 'ttm', 'ttm') or (
            path[0] == 'income' and path[-1] in ('ttm_recorded', 'ttm_market')):
        return (f'TTM ending {period}' if period else _UNSTATED), period
    if path[0] == 'statements' and len(path) > 2:
        frequency = 'quarterly' if path[1] == 'ttm' else path[1]
        return _reporting_period(period, frequency), period
    if path[:2] == ('earnings', 'growth_trends'):
        return _reporting_period(period, 'annual'), period
    if path[:2] == ('health', 'profitability_trends'):
        return _reporting_period(period, 'quarterly'), period
    if path[:2] in (('dividends', 'annual_totals'), ('dividends', 'yoy_growth')):
        return period or _UNSTATED, period
    return (f'as of {period}' if period else _UNSTATED), period


def field_label(path, row, package, period, intel):
    """Return display text and its actual end, never the generation timestamp."""
    if len(path) > 1 and isinstance(path[-1], str) and PERIOD.fullmatch(path[-1]):
        path = path[:-1]
    if path == ('dividends', 'annual_totals'):
        dividends = package['dividends']
        if period in map(str, dividends.get('partial_years') or ()):
            snapshot = dividends.get('as_of') or package.get('as_of') or ''
            suffix = 'to date' if period == snapshot[:4] else '(partial year)'
            return f'Distributions, {period} {suffix}', period
    name = _name(path, row, intel)
    span, end = _span(path, row, package, period)
    return f'{name[:1].upper()}{name[1:]}, {span}', end


def distinguish_records(fields):
    """Handle repeated rows and provider names that normalize to the same words."""
    groups = {}
    for path, field in fields.items():
        if not path.startswith('sec.filing_intelligence.'):
            groups.setdefault(field['label'].casefold(), []).append(path)
    for paths in groups.values():
        if len(paths) > 1:
            for number, path in enumerate(sorted(paths), 1):
                name, span = fields[path]['label'].rsplit(', ', 1)
                fields[path]['label'] = f'{name} (record {number}), {span}'
