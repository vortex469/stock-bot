"""Rendering oracle: exact expected text for every numeric and date field of all recordings.

Independent of the code under test: it walks the raw JSON itself, assigns kinds by its own rules and formats with
Decimal. oracle.py --write regenerates expected/*.tsv (path, tab, text); without it the frozen files must match.

Format: §3.2 point 2, as amended by A-2026-12-22-10. In short:
  - Rounding is half away from zero on the decimal as stored in the JSON (34.085 -> 34.09).
  - The minus is U+2212 and stands before the currency: −$83.3 million. Zero has no sign.
  - Money >= 1 million: million, billion or trillion, chosen before rounding. Below that: $338.93, $1,234.50.
    USD is '$'; any other currency is its code and a space, 'EUR 1.20 billion'.
  - Two decimals below 10 (after scaling), one decimal from 10 up; money below 1 million always has two.
  - Below 1, decimals are added until two significant digits show or the value is exact: 0.090%.
  - Percent: '%', fractions x100. Ratio and multiple: 'x', except concentration index, beta and correlation (none).
  - Counts: whole numbers grouped with no decimals, others as above; share counts end in ' shares'.
  - Zero is '$0', '0%', '0x', '0', '0 shares'.
  - '+' on growth and change only: *_growth series, *_yoy, pct_change, dilution_pct_yoy, CAGR. Not on assumptions,
    returns, surprises, margins or scores.
  - Dates: 'September 30, 2026' (time dropped), 'March 2026'; a year or a quarter as stored.
"""
import json
import math
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGES = HERE.parents[2] / 'fixtures/packages'
MONTHS = 'January February March April May June July August September October November December'.split()
DATE = re.compile(r'\d{4}(-Q[1-4]|-\d\d(-\d\d)?)?')

# (kind, pattern on the dotted path), first match wins. P: percent as stored; F: fraction shown as percent.
D = r'\d{4}(?:-\d\d-\d\d)?'
RULES = [(k, re.compile(p)) for k, p in [
    # portfolio
    ('plain', r'intel\.(concentration\.(hhi|lookthrough_hhi|thresholds\.hhi)|risk\.beta_vs_spy|risk\.correlation\.matrix\..*)'),
    ('F', r'intel\.risk\.weights\..*'),
    ('count', r'intel\.(holdings_count|concentration\.(hhi_points|effective_holdings)|performance\.window\.trading_days|risk\.window\.days|risk\.correlation\.min_overlap|performance\.series\.\w+_index\.\d+|quality\..*score)'),
    ('$', r'intel\.(allocation\.total_value|allocation\..*(market_value|price|effective_value)|income\.(ttm_market\.total|ttm_recorded\.\w+|forward\.(high|low|point))'
          r'|income\.by_holding\.\d+\.(forward_\w+|last_amount|ttm_\w+)|performance\.benchmark\.same_flows_\w+|performance\.portfolio\.(dollar_gain|distributions_received))'),
    ('P', r'intel\..*(_pct|_pct_points|\.pct|pct_of_portfolio)'), ('P', r'intel\.allocation\.by_\w+\.[^.]*'), ('P', r'intel\.income\.yield_on_cost_pct\..*'),
    # share counts and other counts
    ('shares', r'.*\.(shares|shares_reported|shares_from|shares_to|net_insider_shares_90d)'),
    ('shares', r'statements\..*\.(Share Issued|Ordinary Shares Number|Treasury Shares Number|Preferred Shares Number|Basic Average Shares|Diluted Average Shares)\.' + D),
    ('count', r'profile\.employees|health\.(cash_runway_quarters|distress\.negative_fcf_streak)|historical\.coverage\.months|.*assumptions_used\.years|earnings\.ratings\.\w+'
              r'|dividends\.trailing_yield_basis\.payments|score\.(total|component_scores\.\w+|component(s|_details)\.\w+\.score)|.*risk_factor_diff\.\w+'),
    ('x', r'.*split_factor|valuation\.(pe|forward_pe|ps|pb|peg|ev_ebitda|ev_revenue)|health\.(current_ratio|quick_ratio|debt_to_equity|interest_coverage)|historical\.months\.\d+\.p[esb]|dividends\.coverage'),
    # percentages
    ('F', r'valuation\.fcf_yield|dividends\.(payout_ratio|etf_extras\.(total_return_proxy|top_holdings\.\d+\.pct|sector_weightings\.\w+))|score\.weights_used\.\w+'
          r'|.*assumptions_used\.(growth_rate|discount_rate|terminal_growth)|sec\..*(insiders_pct|institutions_pct|institutions_float_pct|holders\.\d+\.pct_(change|held))|statements\..*\.Tax Rate For Calcs\.' + D),
    ('P', r'health\.(dilution_pct_yoy|profitability_trends\.\w+\..*)|historical\.coverage\.(pe|ps|pb|any)|earnings\.(surprises\.\d+\.surprise_pct|growth_trends\.\w+\..*)'
          r'|dividends\.(cagr|forward_yield|trailing_yield|yoy_growth\.\d+)|sec\..*events\.\d+\.pct_change|statements\.\w+\.derived\.\w+_growth\..*'),
    # money
    ('$', r'statements\.(annual|quarterly|ttm)\.(income|balance_sheet|cash_flow|revenue)\..*' + D + r'|statements\.\w+\.derived\.(free|operating)_cash_flow\..*'
          r'|statements\.ttm\.ttm\.\w+|valuation\.(spot|market_cap)|health\.(cash_and_equivalents|cash_burn_quarterly|net_debt|total_debt)|(dcf|scenarios\.\w+)\.(assumptions_used\.)?\w+'
          r'|earnings\.(estimates\..*|price_targets\.\w+|surprises\.\d+\.(eps_actual|eps_estimate|surprise_usd))|sec\..*(price|value)'
          r'|dividends\.(annual_totals\.\d+|distributions\.\d+\.amount|trailing_yield_basis\.(amount|price)|etf_extras\.(total_assets|total_return_proxy_window\.\w+))'),
]]
SIGNED = re.compile(r'statements\.\w+\.derived\.\w+_growth\..*|earnings\.growth_trends\..*|dividends\.(yoy_growth\.\d+|cagr)|health\.dilution_pct_yoy|.*\.pct_change')


def digits(x, least=None):
    """Positive Decimal -> grouped text under the decimals rule."""
    places = least if least is not None else 1 if x >= 10 else 2
    while True:
        out = x.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
        if x >= 1 or out == x or len(f'{out:f}'.replace('.', '').lstrip('0')) >= 2:
            return f'{out:,f}'
        places += 1


def number(value, kind, currency='USD', signed=False):
    v = Decimal(repr(value))
    a = abs(v) * (100 if kind == 'F' else 1)
    sign = '−' if v < 0 else '+' if v > 0 and signed else ''
    if kind == '$':
        body, word = '0' if not a else digits(a, 2), ''
        for power, name in ((12, 'trillion'), (9, 'billion'), (6, 'million')):
            if a >= Decimal(10) ** power:
                body, word = digits(a.scaleb(-power)), ' ' + name
                break
        return sign + ('$' if currency == 'USD' else currency + ' ') + body + word
    body = '0' if not a else f'{a:,.0f}' if kind in ('count', 'shares') and a == a.to_integral_value() else digits(a)
    return sign + body + {'P': '%', 'F': '%', 'x': 'x', 'shares': ' shares'}.get(kind, '')


def date(value):
    year, *rest = str(value).split('T')[0].split('-')
    if rest and rest[0].isdigit():
        return f'{MONTHS[int(rest[0]) - 1]} ' + (f'{int(rest[1])}, ' if rest[1:] else '') + year
    return '-'.join([year, *rest])


def expected(payload, prefix=''):
    out = {}

    def kind(path):
        return next((k for k, p in RULES if p.fullmatch(path)), None)

    def visit(node, path, currency, row):
        if isinstance(node, dict):
            currency = node.get('currency') or currency
            skip = node.get('not_applicable') or ()
            for key, child in node.items():
                if key != 'not_applicable' and key not in skip:
                    visit(child, path + (str(key),), currency, node)
            if len(path) == 3 and path[0] == 'statements' and path[2] == 'income':  # §3.1 shorthand
                label = next((k for k in ('Total Revenue', 'Operating Revenue', 'Revenue', 'revenue') if k in node), None)
                if label in node and 'revenue' not in skip and 'revenue' not in (row.get('not_applicable') or ()):
                    visit(node[label], path[:2] + ('revenue',), currency, node)
        elif isinstance(node, list):
            for i, child in enumerate(node):
                visit(child, path + (str(i),), currency, row)
        elif isinstance(node, str) or (path and 'partial_years' in path):
            named = next((p for p in reversed(path) if not p.isdigit() and not DATE.fullmatch(p)), '')
            is_date = (named.endswith(('_date', 'as_of', 'period')) or 'growth_not_meaningful' in path or named in (
                'generated_at', 'generated_at_utc', 'periods', 'periods_used', 'period_start', 'period_end', 'as_of_period', 'date_reported', 'start', 'end',
                'from', 'to', 'month', 'dates', 'lookback_start', 'peak', 'trough', 'recovery', 'partial_years', 'date', 'filed'))
            if is_date and DATE.fullmatch(str(node).split('T')[0]):
                out[prefix + '.'.join(path)] = date(node)
        elif isinstance(node, (int, float)) and not isinstance(node, bool) and math.isfinite(node):
            name = prefix + '.'.join(path)
            k = kind(name)
            if name.startswith('intel.concentration.flags.'):
                k = 'plain' if row['metric'] == 'hhi' else 'P'
            if k is None:
                raise ValueError(f'no rule for {name}')
            out[name] = number(node, k, currency, bool(SIGNED.fullmatch(name)))
    visit(payload, (), 'USD', {})
    return out


def recordings():
    for p in sorted(PACKAGES.glob('*/*.json')):
        yield f'{p.parent.name}-{p.stem}', json.loads(p.read_text()), ''
    yield 'intel', json.loads((HERE / 'intel.json').read_text()), 'intel.'


# Hand-written, to cover what the recordings do not: (value, kind, currency, signed, text)
BY_HAND = [
    (0.0, '$', 'USD', False, '$0'), (-0.0, 'P', 'USD', True, '0%'), (0, 'shares', 'USD', False, '0 shares'), (0.0, 'x', 'USD', False, '0x'),
    (34.085, '$', 'USD', False, '$34.09'), (-34.085, '$', 'USD', False, '−$34.09'), (-12.25, 'P', 'USD', True, '−12.3%'), (0.125, 'x', 'USD', False, '0.13x'),
    (-0.000004, '$', 'USD', False, '−$0.000004'), (0.00123456, 'P', 'USD', True, '+0.0012%'), (0.0004996, 'count', 'USD', False, '0.00050'), (-0.06, '$', 'USD', False, '−$0.06'), (0.172667, '$', 'USD', False, '$0.17'), (0.0123, '$', 'USD', False, '$0.012'),
    (999999.99, '$', 'USD', False, '$999,999.99'), (1000000, '$', 'USD', False, '$1.00 million'), (999960000, '$', 'USD', False, '$1,000.0 million'),
    (9996000000, '$', 'USD', False, '$10.00 billion'), (-1.2e9, '$', 'EUR', False, '−EUR 1.20 billion'), (1.5e12, '$', 'USD', False, '$1.50 trillion'),
    (0.00004, 'F', 'USD', False, '0.004%'), (0.00090000004, 'F', 'USD', False, '0.090%'), (0.05, 'F', 'USD', False, '5.00%'), (1540.825, 'P', 'USD', True, '+1,540.8%'),
    (-0.8157, 'P', 'USD', True, '−0.82%'), (9.995, 'P', 'USD', False, '10.00%'), (0.996, 'P', 'USD', False, '1.00%'), (-7.5571, 'x', 'USD', False, '−7.56x'),
    (67.20861085764136, 'count', 'USD', False, '67.2'), (167000.0, 'count', 'USD', False, '167,000'), (-103306.0, 'shares', 'USD', False, '−103,306 shares'),
]


def main():
    bad = 0

    def report(*what):
        nonlocal bad
        bad += 1
        if bad <= 25:
            print(*what)
    for value, kind, currency, signed, want in BY_HAND:
        if number(value, kind, currency, signed) != want:
            report('ORACLE', value, kind, number(value, kind, currency, signed), 'want', want)
    from common import citations
    built = hasattr(citations, 'render')
    total = 0
    for name, payload, prefix in recordings():
        want = expected(payload, prefix)
        frozen = HERE / 'expected' / f'{name}.tsv'
        if '--write' in sys.argv:
            frozen.write_text(''.join(f'{p}\t{t}\n' for p, t in want.items()))
        if dict(line.split('\t') for line in frozen.read_text().splitlines()) != want:
            report('FROZEN FILE DIFFERS', name)
        fields = (citations.intel_fields if prefix else citations.package_fields)(payload)
        citable = {p for p, f in fields.items() if f['kind'] != 'text'}
        for p in sorted(citable ^ set(want)):
            report('NOT IN INDEX' if p in want else 'NOT IN ORACLE', name, p)
        total += len(want)
        if built:
            for p, text in want.items():
                got = citations.render('{f:%s}' % p, fields)
                if got != f'{text} [f:{p}]':
                    report('WRONG RENDERING', name, repr(got), 'want', repr(text))
    if built:  # the same hand-written values through the real renderer
        kinds = {'$': ('money', None), 'P': ('pct', 'percentage_points'), 'F': ('pct', 'fraction'), 'x': ('ratio', None), 'count': ('count', None), 'shares': ('count', None)}
        for value, kind, currency, signed, want in BY_HAND:
            k, scale = kinds[kind]
            path = 'health.dilution_pct_yoy' if signed else 'valuation.sample'
            field = dict(value=value, kind=k, scale=scale, as_of='2025-12-31', period_end='2025-12-31', source='t', label='Sample, FY2025',
                         unit=currency if kind == '$' else 'shares' if kind == 'shares' else None)
            got = citations.render('{f:%s}' % path, {path: field})
            if got != f'{want} [f:{path}]':
                report('WRONG RENDERING', value, kind, repr(got), 'want', want)
    print(f'{total} fields, {len(BY_HAND)} by hand; {bad} mismatches' + ('' if built else '; render() not built yet, oracle checked against the index only'))
    sys.exit(1 if bad else 0 if built else 2)


if __name__ == '__main__':
    main()
