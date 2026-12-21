"""Numeric citation families. Only list positions, periods and map labels vary."""
import re
from enum import Enum

from .fundamentals import REVENUE_ALIASES

PERIOD = re.compile(r'\d{4}(?:-Q[1-4]|-\d\d(?:-\d\d)?)?')


class _Slot(Enum):
    INDEX = '[]'
    PERIOD = '@'
    LABEL = '*'


_SLOTS = {slot.value: slot for slot in _Slot}
MONEY = ('money', None)
COUNT = ('count', None)
RATIO = ('ratio', None)
FRACTION = ('pct', 'fraction')
POINTS = ('pct', 'percentage_points')
REGISTRY = {}


def _register(parent, measure, names):
    prefix = tuple(parent.split('.')) if parent else ()
    for name in names.split() if isinstance(names, str) else names:
        family = tuple(_SLOTS.get(key, key) for key in (*prefix, name))
        if family in REGISTRY:
            raise ValueError(f'Duplicate numeric family: {family}')
        REGISTRY[family] = measure


_register('profile', COUNT, 'employees')
_register('valuation', MONEY, 'spot market_cap')
_register('valuation', RATIO, 'pe forward_pe ps pb peg ev_ebitda ev_revenue')
_register('valuation', FRACTION, 'fcf_yield')
_register('health', RATIO, 'current_ratio quick_ratio debt_to_equity interest_coverage')
_register('health', MONEY, 'cash_and_equivalents cash_burn_quarterly net_debt total_debt')
_register('health', COUNT, 'cash_runway_quarters')
_register('health.distress', COUNT, 'negative_fcf_streak')
_register('health', POINTS, 'dilution_pct_yoy')
_register('health.share_count_history.[]', COUNT, 'shares')
_register('historical.coverage', POINTS, 'pe ps pb any')
_register('historical.coverage', COUNT, 'months')
_register('historical.months.[]', RATIO, 'pe ps pb')
for margin in ('gross_margin', 'net_margin', 'operating_margin'):
    _register('health.profitability_trends.' + margin, POINTS, '@')

for model in ('dcf', 'scenarios.bearish', 'scenarios.neutral', 'scenarios.bullish'):
    _register(model, MONEY, 'enterprise_value equity_value per_share present_value_fcfs terminal_value')
    _register(model + '.assumptions_used', MONEY, 'base_fcf net_debt')
    _register(model + '.assumptions_used', COUNT, 'shares years')
    _register(model + '.assumptions_used', FRACTION, 'growth_rate discount_rate terminal_growth')

_register('earnings.estimates', MONEY, 'next_eps_estimate next_revenue_estimate')
_register('earnings.estimates.revenue_estimate_range', MONEY, '[]')
_register('earnings.estimates.eps_estimate_range', MONEY, '[]')
_register('earnings.price_targets', MONEY, 'current high low mean median')
_register('earnings.ratings', COUNT, 'buy hold sell strong_buy strong_sell')
_register('earnings.surprises.[]', MONEY, 'eps_actual eps_estimate surprise_usd')
_register('earnings.surprises.[]', POINTS, 'surprise_pct')
_register('earnings.growth_trends.eps_yoy', POINTS, '@')
_register('earnings.growth_trends.revenue_yoy', POINTS, '@')
_register('dividends', POINTS, 'cagr forward_yield trailing_yield')
_register('dividends', FRACTION, 'payout_ratio')
_register('dividends', RATIO, 'coverage')
_register('dividends.partial_years', ('date', None), '[]')
_register('dividends.annual_totals', MONEY, '@')
_register('dividends.yoy_growth', POINTS, '@')
_register('dividends.distributions.[]', MONEY, 'amount')
_register('dividends.trailing_yield_basis', MONEY, 'amount price')
_register('dividends.trailing_yield_basis', COUNT, 'payments')
_register('dividends.etf_extras', MONEY, 'total_assets')
_register('dividends.etf_extras', FRACTION, 'total_return_proxy')
_register('dividends.etf_extras.total_return_proxy_window', MONEY, 'distributions end_close start_close')
_register('dividends.etf_extras.top_holdings.[]', FRACTION, 'pct')
_register('dividends.etf_extras.sector_weightings', FRACTION, '*')

_register('score', COUNT, 'total')
_components = ('financial_health profitability growth valuation cash_flow dilution dividend_sustainability '
               'distribution_stability distribution_growth total_return_proxy holdings_diversification scale_liquidity')
_register('score.weights_used', FRACTION, _components)
_register('score.component_scores', COUNT, _components)
for component in _components.split():
    for group in ('components', 'component_details'):
        _register(f'score.{group}.{component}', COUNT, 'score')

# Rubric inputs have their own measures, distinct from the resulting point counts.
for inputs in ('score', 'score.inputs'):
    _register(inputs, FRACTION, 'fcf_margin roe_proxy sector_weight_max fcf_yield payout_ratio '
                                'top10_concentration total_return_proxy')
    _register(inputs, POINTS, 'net_margin_trend_pp net_margin gross_margin revenue_growth earnings_growth '
                             'dilution_pct_yoy yoy_latest cagr')
    _register(inputs, RATIO, 'split_ratio current_ratio debt_to_equity interest_coverage pe coverage')
    _register(inputs, COUNT, 'cash_runway_quarters')
    _register(inputs, MONEY, 'net_debt_sign ocf_positive total_assets')

_register('sec.insiders', COUNT, 'net_insider_shares_90d')
_register('sec.insiders.filings.[].transactions.[]', COUNT, 'shares')
_register('sec.insiders.filings.[].transactions.[]', MONEY, 'price')
for root in ('sec', 'sec.filing_intelligence'):
    _register(root + '.risk_factor_diff', COUNT,
              'added_paragraphs added_sentences removed_paragraphs removed_sentences')
for owners in ('sec.institutional', 'sec.filing_intelligence.institutional_ownership'):
    _register(owners, FRACTION, 'insiders_pct institutions_pct institutions_float_pct')
    _register(owners + '.holders.[]', FRACTION, 'pct_change pct_held')
    _register(owners + '.holders.[]', COUNT, 'shares')
    _register(owners + '.holders.[]', MONEY, 'value')
_offerings = ('sec.offerings', 'sec.filing_intelligence.offerings_dilution_events')
for root in (*_offerings, 'sec.filing_intelligence'):
    _register(root + '.share_count_history.[]', COUNT, 'shares shares_reported')
    _register(root + '.share_count_history.[]', ('multiple', None), 'split_factor')
for root in _offerings:
    for events in ('buyback_events', 'dilution_events', 'split_steps'):
        _register(f'{root}.{events}.[]', POINTS, 'pct_change')
        _register(f'{root}.{events}.[]', COUNT, 'shares_from shares_to')
    _register(root + '.split_steps.[]', RATIO, 'split_ratio')

# Statement labels are provider-defined. Review new rows rather than assuming currency.
_income = (*REVENUE_ALIASES, 'revenue', 'Basic EPS', 'Diluted EPS',
           'Earnings From Equity Interest', 'Insurance And Claims', 'Occupancy And Equipment',
           'Other Non Interest Expense', 'Other Taxes', 'Otherunder Preferred Stock Dividend',
           'Professional Expense And Contract Services Expense', 'Provision For Doubtful Accounts',
           'Salaries And Wages', 'Selling And Marketing Expense', 'Write Off',
           'Cost Of Revenue', 'Depreciation Amortization Depletion Income Statement',
           'Depreciation And Amortization In Income Statement', 'Depreciation Income Statement',
           'Diluted NI Availto Com Stockholders', 'EBIT', 'EBITDA', 'Gain On Sale Of Security',
           'General And Administrative Expense', 'Gross Profit', 'Impairment Of Capital Assets',
           'Interest Expense', 'Interest Expense Non Operating', 'Interest Income',
           'Interest Income Non Operating', 'Minority Interests', 'Net Income',
           'Net Income Common Stockholders', 'Net Income Continuous Operations',
           'Net Income Extraordinary', 'Net Income From Continuing And Discontinued Operation',
           'Net Income From Continuing Operation Net Minority Interest',
           'Net Income Including Noncontrolling Interests', 'Net Interest Income',
           'Net Non Operating Interest Income Expense', 'Normalized EBITDA', 'Normalized Income',
           'Operating Expense', 'Operating Income', 'Other Gand A', 'Other Income Expense',
           'Other Non Operating Income Expenses', 'Other Operating Expenses', 'Other Special Charges',
           'Preferred Stock Dividends', 'Pretax Income', 'Reconciled Cost Of Revenue',
           'Reconciled Depreciation', 'Research And Development', 'Restructuring And Mergern Acquisition',
           'Selling General And Administration', 'Special Income Charges', 'Tax Effect Of Unusual Items',
           'Tax Provision', 'Total Expenses', 'Total Operating Income As Reported',
           'Total Other Finance Cost', 'Total Unusual Items', 'Total Unusual Items Excluding Goodwill')
_cash = (
    'Amortization Cash Flow', 'Amortization Of Intangibles', 'Change In Accrued Expense',
    'Change In Income Tax Payable', 'Change In Tax Payable', 'Dividend Paid Cfo',
    'Dividend Received Cfo', 'Earnings Losses From Equity Investments', 'Effect Of Exchange Rate Changes',
    'Gain Loss On Sale Of Business', 'Interest Paid Cfo', 'Net Foreign Currency Exchange Gain Loss',
    'Net Investment Properties Purchase And Sale', 'Pension And Employee Benefit Expense',
    'Preferred Stock Dividend Paid', 'Preferred Stock Payments', 'Purchase Of Investment Properties',
    'Sale Of Business', 'Sale Of Investment Properties', 'Unrealized Gain Loss On Investment Securities',
    'Asset Impairment Charge', 'Beginning Cash Position', 'Capital Expenditure', 'Cash Dividends Paid',
    'Cash Flow From Continuing Financing Activities', 'Cash Flow From Continuing Investing Activities',
    'Cash Flow From Continuing Operating Activities', 'Change In Account Payable', 'Change In Inventory',
    'Change In Other Current Assets', 'Change In Other Current Liabilities', 'Change In Other Working Capital',
    'Change In Payable', 'Change In Payables And Accrued Expense', 'Change In Prepaid Assets',
    'Change In Receivables', 'Change In Working Capital', 'Changes In Account Receivables',
    'Changes In Cash', 'Common Stock Dividend Paid', 'Common Stock Issuance', 'Common Stock Payments',
    'Deferred Income Tax', 'Deferred Tax', 'Depreciation', 'Depreciation Amortization Depletion',
    'Depreciation And Amortization', 'End Cash Position', 'Financing Cash Flow', 'Free Cash Flow',
    'Gain Loss On Investment Securities', 'Gain Loss On Sale Of PPE', 'Income Tax Paid Supplemental Data',
    'Interest Paid Supplemental Data', 'Investing Cash Flow', 'Issuance Of Capital Stock',
    'Issuance Of Debt', 'Long Term Debt Issuance', 'Long Term Debt Payments', 'Net Business Purchase And Sale',
    'Net Common Stock Issuance', 'Net Income From Continuing Operations', 'Net Intangibles Purchase And Sale',
    'Net Investment Purchase And Sale', 'Net Issuance Payments Of Debt', 'Net Long Term Debt Issuance',
    'Net Other Financing Charges', 'Net Other Investing Changes', 'Net PPE Purchase And Sale',
    'Net Preferred Stock Issuance', 'Net Short Term Debt Issuance', 'Operating Cash Flow',
    'Operating Gains Losses', 'Other Non Cash Items', 'Preferred Stock Issuance',
    'Proceeds From Stock Option Exercised', 'Provisionand Write Offof Assets', 'Purchase Of Business',
    'Purchase Of Intangibles', 'Purchase Of Investment', 'Purchase Of PPE', 'Repayment Of Debt',
    'Repurchase Of Capital Stock', 'Sale Of Investment', 'Short Term Debt Issuance',
    'Short Term Debt Payments', 'Stock Based Compensation',
)
_balance = (
    'Accrued Interest Receivable', 'Assets Held For Sale Current', 'Buildings And Improvements',
    'Cash Cash Equivalents And Federal Funds Sold', 'Dividends Payable', 'Dueto Related Parties Non Current',
    'Financial Assets', 'Financial Assets Designatedas Fair Value Through Profitor Loss Total',
    'Hedging Assets Current', 'Held To Maturity Securities', 'Investment Properties', 'Loans Receivable',
    'Long Term Equity Investment', 'Net Loan', 'Non Current Prepaid Assets', 'Notes Receivable',
    'Other Payable', 'Taxes Receivable', 'Trading Securities',
    'Accounts Payable', 'Accounts Receivable', 'Accumulated Depreciation', 'Additional Paid In Capital',
    'Allowance For Doubtful Accounts Receivable', 'Available For Sale Securities', 'Capital Lease Obligations',
    'Capital Stock', 'Cash And Cash Equivalents', 'Cash Cash Equivalents And Short Term Investments',
    'Cash Equivalents', 'Cash Financial', 'Commercial Paper', 'Common Stock', 'Common Stock Equity',
    'Construction In Progress', 'Current Accrued Expenses', 'Current Assets', 'Current Capital Lease Obligation',
    'Current Debt', 'Current Debt And Capital Lease Obligation', 'Current Deferred Assets',
    'Current Deferred Liabilities', 'Current Deferred Revenue', 'Current Liabilities', 'Current Provisions',
    'Derivative Product Liabilities', 'Duefrom Related Parties Current', 'Dueto Related Parties Current',
    'Employee Benefits', 'Finished Goods', 'Gains Losses Not Affecting Retained Earnings', 'Goodwill',
    'Goodwill And Other Intangible Assets', 'Gross Accounts Receivable', 'Gross PPE', 'Income Tax Payable',
    'Interest Payable', 'Inventory', 'Invested Capital', 'Investmentin Financial Assets',
    'Investments And Advances', 'Land And Improvements', 'Leases', 'Line Of Credit',
    'Long Term Capital Lease Obligation', 'Long Term Debt', 'Long Term Debt And Capital Lease Obligation',
    'Long Term Provisions', 'Machinery Furniture Equipment', 'Minority Interest', 'Net Debt', 'Net PPE',
    'Net Tangible Assets', 'Non Current Accounts Receivable', 'Non Current Accrued Expenses',
    'Non Current Deferred Assets', 'Non Current Deferred Liabilities', 'Non Current Deferred Revenue',
    'Non Current Deferred Taxes Assets', 'Non Current Deferred Taxes Liabilities',
    'Non Current Pension And Other Postretirement Benefit Plans', 'Other Current Assets',
    'Other Current Borrowings', 'Other Current Liabilities', 'Other Equity Adjustments',
    'Other Intangible Assets', 'Other Inventories', 'Other Investments', 'Other Non Current Assets',
    'Other Non Current Liabilities', 'Other Properties', 'Other Receivables', 'Other Short Term Investments',
    'Payables', 'Payables And Accrued Expenses', 'Pensionand Other Post Retirement Benefit Plans Current',
    'Preferred Securities Outside Stock Equity', 'Preferred Stock', 'Preferred Stock Equity', 'Prepaid Assets',
    'Properties', 'Raw Materials', 'Receivables', 'Receivables Adjustments Allowances', 'Restricted Cash',
    'Retained Earnings', 'Stockholders Equity', 'Tangible Book Value', 'Total Assets', 'Total Capitalization',
    'Total Debt', 'Total Equity Gross Minority Interest', 'Total Liabilities Net Minority Interest',
    'Total Non Current Assets', 'Total Non Current Liabilities Net Minority Interest', 'Total Tax Payable',
    'Tradeand Other Payables Non Current', 'Treasury Stock', 'Work In Process', 'Working Capital',
)
_FREQUENCIES = ('annual', 'quarterly', 'ttm')
for frequency in _FREQUENCIES:
    root = 'statements.' + frequency
    _register(root + '.revenue', MONEY, '@')
    for section, measure, rows in (
        ('income', MONEY, _income), ('cash_flow', MONEY, _cash), ('balance_sheet', MONEY, _balance),
        ('income', FRACTION, ('Tax Rate For Calcs',)),
        ('income', COUNT, ('Basic Average Shares', 'Diluted Average Shares')),
        ('balance_sheet', COUNT, ('Share Issued', 'Ordinary Shares Number', 'Treasury Shares Number',
                                  'Preferred Shares Number')),
        ('derived', MONEY, ('free_cash_flow', 'operating_cash_flow')),
        ('derived', POINTS, ('revenue_growth', 'earnings_growth', 'gross_profit_growth', 'operating_income_growth')),
    ):
        for label in rows:
            _register(f'{root}.{section}.{label}', measure, '@')
_register('statements.ttm.ttm', MONEY, 'earnings free_cash_flow gross_profit operating_cash_flow operating_income revenue')

_register('intel', COUNT, 'holdings_count')
_register('intel.allocation', MONEY, 'total_value')
_register('intel.allocation', POINTS, 'coverage_pct')
for dimension in ('by_asset_type', 'by_etf_category', 'by_sector_direct', 'by_sector_lookthrough'):
    _register('intel.allocation.' + dimension, POINTS, '*')
_register('intel.allocation.by_holding.[]', MONEY, 'market_value price')
_register('intel.allocation.by_holding.[]', POINTS, 'weight_pct')
_register('intel.allocation.lookthrough', POINTS, 'undisclosed_pct')
_register('intel.allocation.lookthrough.stocks.[]', POINTS, 'direct_pct effective_pct')
_register('intel.allocation.lookthrough.stocks.[]', MONEY, 'effective_value')
_register('intel.allocation.lookthrough.stocks.[].via.[]', POINTS, 'pct_of_portfolio')
_register('intel.concentration', COUNT, 'effective_holdings hhi_points')
_register('intel.concentration', RATIO, 'hhi lookthrough_hhi')
_register('intel.concentration', POINTS, 'top3_pct')
_register('intel.concentration.largest', POINTS, 'weight_pct')
_register('intel.concentration.max_sector_lookthrough', POINTS, 'pct')
_register('intel.concentration.max_single_stock_lookthrough', POINTS, 'effective_pct')
_register('intel.concentration.thresholds', RATIO, 'hhi')
_register('intel.concentration.thresholds', POINTS,
          'largest_position_pct sector_lookthrough_pct single_stock_lookthrough_pct top3_pct')
_register('intel.income.by_holding.[]', POINTS, 'current_yield_pct yoc_forward_pct')
_register('intel.income.by_holding.[]', MONEY, 'forward_high forward_low forward_point last_amount ttm_market ttm_recorded')
_register('intel.income.forward', POINTS, 'coverage_pct')
_register('intel.income.forward', MONEY, 'high low point')
_register('intel.income.ttm_market', POINTS, 'coverage_pct')
_register('intel.income.ttm_market', MONEY, 'total')
_register('intel.income.ttm_recorded', MONEY, 'ordinary return_of_capital total unknown')
_register('intel.income.yield_on_cost_pct', POINTS, 'forward ttm_market')
_register('intel.income.yield_on_cost_pct.coverage_pct', POINTS, 'forward ttm_market')
_register('intel.performance', POINTS, 'difference_pct_points')
_register('intel.performance.benchmark', MONEY, 'same_flows_gain same_flows_value')
_register('intel.performance.portfolio', MONEY, 'distributions_received dollar_gain')
for side in ('benchmark', 'portfolio'):
    _register('intel.performance.' + side, POINTS, 'twr_pct')
    _register(f'intel.performance.series.{side}_index', COUNT, '[]')
_register('intel.performance.window', COUNT, 'trading_days')
for group in ('intel.quality', 'intel.quality.by_methodology.company-v1', 'intel.quality.by_methodology.etf-v1'):
    _register(group, POINTS, 'coverage_pct')
    _register(group, COUNT, 'weighted_score')
_register('intel.quality.distress.[]', POINTS, 'weight_pct')
_register('intel.quality.holdings.[]', POINTS, 'weight_pct')
_register('intel.quality.holdings.[]', COUNT, 'score')
_register('intel.risk', RATIO, 'beta_vs_spy')
_register('intel.risk.correlation.matrix.[]', RATIO, '[]')
_register('intel.risk.correlation', COUNT, 'min_overlap')
_register('intel.risk.max_drawdown', POINTS, 'pct')
_register('intel.risk', POINTS, 'volatility_annual_pct')
_register('intel.risk.weights', FRACTION, '*')
_register('intel.risk.window', COUNT, 'days')
_register('intel.risk.worst_month', POINTS, 'return_pct')
_register('intel.risk.worst_quarter', POINTS, 'return_pct')


def unknown_statement_label(path):
    """Only provider line items are open-ended, not derived metrics or periods."""
    if (len(path) in (4, 5) and path[0] == 'statements' and path[1] in _FREQUENCIES
            and path[2] in ('income', 'balance_sheet', 'cash_flow') and isinstance(path[3], str)
            and (len(path) == 4 or isinstance(path[4], str) and PERIOD.fullmatch(path[4]))
            and (*path[:4], _Slot.PERIOD) not in REGISTRY):
        return path[3]
    return None


def numeric_family(path, row):
    """Resolve a raw path without guessing the meaning of a new metric."""
    if isinstance(path[-1], str) and (*path[:-1], _Slot.LABEL) in REGISTRY:
        return (*path[:-1], _Slot.LABEL)
    if (path[:3] == ('intel', 'concentration', 'flags') and len(path) == 5
            and isinstance(path[3], int) and path[-1] in ('value', 'threshold')):
        return ('intel', 'concentration', 'thresholds', row.get('metric'))
    return tuple(_Slot.INDEX if isinstance(key, int) else
                 _Slot.PERIOD if PERIOD.fullmatch(key) else key for key in path)
