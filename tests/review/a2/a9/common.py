"""Shared by the A-9 review set. Interface expected in stocklens.citations (contract §2.2, §3.2):

  check(text, fields, *, tickers=()) -> {'placeholders': n, 'rejected': [{'reason', 'written', 'path'}]}
      written: the offending text as typed. path: the placeholder concerned, None if there is none.
  render(text, fields) -> text with every {f:path} replaced by '<value> [f:path]'

Scripts exit 2 while these are missing, 1 on a mismatch, 0 when clean."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from stocklens import citations

PACKAGES = ROOT / 'tests/fixtures/packages'
F = {t: citations.package_fields(json.loads((PACKAGES / f'public/{t}.json').read_text())) for t in ('AAPL', 'LUNR', 'SCHD', 'YMAX')}
AB = {'R': 'statements.annual.revenue.', 'NI': 'statements.annual.income.Net Income.', 'OI': 'statements.annual.income.Operating Income.',
      'GP': 'statements.annual.income.Gross Profit.', 'FCF': 'statements.annual.cash_flow.Free Cash Flow.',
      'TD': 'statements.annual.balance_sheet.Total Debt.', 'OM': 'health.profitability_trends.operating_margin.',
      'GM': 'health.profitability_trends.gross_margin.', 'NM': 'health.profitability_trends.net_margin.',
      'GY': 'earnings.growth_trends.revenue_yoy.', 'EY': 'earnings.growth_trends.eps_yoy.', 'DT': 'dividends.annual_totals.',
      'DY': 'dividends.yoy_growth.', 'X': 'dividends.etf_extras.', 'H': 'sec.institutional.holders.', 'V': 'valuation.',
      'PT': 'earnings.price_targets.', 'S': 'dcf.assumptions_used.', 'Z': ''}


def ex(s):
    """{R:2026-09-30} is short for {f:statements.annual.revenue.2026-09-30}; other braces are literal."""
    return re.sub(r'\{(' + '|'.join(AB) + r'):([^{}]*)\}', lambda m: '{f:' + AB[m[1]] + m[2] + '}', s)


def ready():
    if hasattr(citations, 'check') and hasattr(citations, 'render'):
        return
    print('stocklens.citations has no check() and render() yet (A2 reopened by A-2026-12-21-9)')
    sys.exit(2)


def accept_problem(text, fields, figures):
    """None if text passes and renders exactly these figures, in order."""
    got = citations.check(text, fields)
    paths = re.findall(r'\{f:([^{}]+)\}', text)
    assert len(paths) == len(figures), ('test error', text, figures)
    if got['rejected'] or got['placeholders'] != len(paths):
        return got
    figures = iter(figures)
    want = re.sub(r'\{f:([^{}]+)\}', lambda m: f'{next(figures)} [f:{m[1]}]', text)
    out = citations.render(text, fields)
    return None if out == want else f'rendered {out!r}, want {want!r}'


def reject_problem(text, fields, wants):
    """None if exactly these things are rejected: '{f:path}' for a placeholder, anything else for typed text.

    A currency sign next to a placeholder may also be reported on its own, as a character A-2026-12-22-11 does not allow."""
    got = citations.check(text, fields)['rejected']

    def same(want, entry):
        if want.startswith('{f:'):
            return entry['path'] == want[3:-1] or want[3:-1] in entry['written']
        return bool(entry['written']) and (want in entry['written'] or entry['written'] in want)
    if got and all(any(same(w, e) for e in got) for w in wants) and all(any(same(w, e) for w in wants) or e['written'] in tuple('€£¥₹') for e in got):
        return None
    return f'rejected {got}, want {wants}'
