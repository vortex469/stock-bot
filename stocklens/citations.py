"""Pure citation index over the company and intelligence payloads (§3.1)."""
import math

from .citation_measures import PERIOD as _PERIOD
from .citation_measures import REGISTRY, numeric_family, unknown_statement_label
from .fundamentals import REVENUE_ALIASES

_SHARES = {
    'shares', 'shares_reported', 'shares_from', 'shares_to', 'net_insider_shares_90d',
    'Share Issued', 'Ordinary Shares Number', 'Treasury Shares Number',
    'Basic Average Shares', 'Diluted Average Shares', 'Preferred Shares Number',
}
_DATES = {
    'as_of', 'as_of_period', 'generated_at', 'generated_at_utc', 'period', 'period_end',
    'period_start', 'periods', 'periods_used', 'from_period', 'to_period', 'date_reported',
    'start', 'end', 'from', 'to', 'month', 'date', 'dates', 'filed', 'partial_years',
    'lookback_start', 'peak', 'trough', 'recovery',
}


def _metric(path):
    # Period-keyed series and lists take the measure of their parent.
    if len(path) > 1 and (isinstance(path[-1], int) or _PERIOD.fullmatch(path[-1])):
        return path[-2]
    return path[-1]


def _as_of(row, inherited):
    for key in ('period_end', 'as_of_period', 'date_reported', 'reported_date', 'ex_date',
                'report_date', 'filing_date', 'to_period', 'period', 'month', 'as_of'):
        date = row.get(key)
        if isinstance(date, str) and _PERIOD.fullmatch(date):
            return date
    if row.get('periods_used'):
        return row['periods_used'][-1]
    return inherited


class CitationIndex(dict):
    """Keep diagnostics out of the mapping of citable paths."""

    def __init__(self):
        super().__init__()
        self.metadata = {}


def _flatten(payload, prefix):
    fields = CitationIndex()
    skipped = set()

    def visit(value, path, as_of, source, currency, row, sources):
        if isinstance(value, dict):
            source = value.get('source') or source
            sources = value.get('sources') or sources
            currency = value.get('currency') or currency
            as_of = _as_of(value, as_of)
            excluded = value.get('not_applicable') or ()
            # Resolve §3.1's shorthand once, then reuse the original field's provenance.
            revenue = None
            if len(path) == 3 and path[0] == 'statements' and path[-1] == 'income':
                if 'revenue' not in excluded and 'revenue' not in (row.get('not_applicable') or ()):
                    revenue = next((n for n in (*REVENUE_ALIASES, 'revenue')
                                    if n in value and n not in excluded), None)
            for key, child in value.items():
                if key == 'not_applicable' or key in excluded:
                    continue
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
                visit(item, (*path, i), period, source, currency, row, sources)
            return
        key = _metric(path)
        if isinstance(value, str):
            dated = key in _DATES or key.endswith('_date') or 'growth_not_meaningful' in path
            kind = 'date' if dated and _PERIOD.fullmatch(value.split('T')[0]) else 'text'
            scale = None
        elif type(value) in (int, float) and math.isfinite(value):
            family = numeric_family(('intel', *path) if prefix else path, row)
            if family not in REGISTRY:
                label = None if prefix else unknown_statement_label(path)
                if label is not None:
                    skipped.add(label)
                    return
                raise ValueError(f'Unknown numeric family: {family}')
            kind, scale = REGISTRY[family]
        else:
            return
        unit = currency if kind == 'money' else None
        if kind == 'count' and key in _SHARES:
            unit = 'shares'
        field = dict(value=value, kind=kind, unit=unit, as_of=as_of, source=source)
        if scale:
            field['scale'] = scale
        fields[prefix + '.'.join(map(str, path))] = field

    default_source = 'portfolio_intelligence' if prefix else 'company_package'
    visit(payload, (), payload.get('generated_at_utc'), default_source, 'USD', {}, {})
    if not prefix:
        fields.metadata['skipped_statement_labels'] = sorted(skipped)
    return fields


def package_fields(pkg):
    """Index a company package by dotted paths, with zero-based list indices."""
    return _flatten(pkg, '')


def intel_fields(payload):
    """Index the v0.8 intelligence payload in its own citation namespace."""
    return _flatten(payload, 'intel.')
