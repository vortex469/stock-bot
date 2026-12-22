"""Pure citation index and numeric claim validation (§3.1–3.2)."""
import math
import re
import unicodedata
from fractions import Fraction

from .citation_labels import distinguish_records, field_label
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
            # A package snapshot is provenance, not a reporting period for its sections.
            if path or prefix:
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
        period = str(value).split('T')[0] if kind == 'date' else as_of
        label, end = field_label(path, row, payload, period, bool(prefix))
        field = dict(value=value, kind=kind, unit=unit, as_of=as_of or snapshot,
                     source=source, label=label, period_end=end)
        if scale:
            field['scale'] = scale
        fields[prefix + '.'.join(map(str, path))] = field

    default_source = 'portfolio_intelligence' if prefix else 'company_package'
    snapshot = _as_of(payload, payload.get('generated_at_utc'))
    visit(payload, (), None, default_source, 'USD', {}, {})
    distinguish_records(fields)
    if not prefix:
        fields.metadata['skipped_statement_labels'] = sorted(skipped)
    return fields


def package_fields(pkg):
    """Index a company package by dotted paths, with zero-based list indices."""
    return _flatten(pkg, '')


def intel_fields(payload):
    """Index the v0.8 intelligence payload in its own citation namespace."""
    return _flatten(payload, 'intel.')


_TYPOGRAPHY = str.maketrans('０１２３４５６７８９．％‑\u00a0\u202f\u2009', '0123456789.%-   ')
_CITE = re.compile(r'\[f:([^\[\]\r\n]+)\]')
_EMPHASIS = re.compile(r'(?<!\w)(\*{1,3}|_{1,3})([^*_\[\]\n]+?)\1(?!\w)')
_DENOMINATOR = re.compile(r'[ \t]+out[ \t]+of[ \t]+100\b', re.I)
_BARE_YEAR = re.compile(r'\b\d{4}\b|\(\d{4}\)')
_YEAR_JOIN = re.compile(r'\b(?:early|mid|late|end|post|pre|\d{4})-(?=\d{4}\b)', re.I)
_LIST = re.compile(r'^([ \t]*)([1-9]\d*)[.)](?=[ \t]+\S)')
_HEADING = re.compile(r'^(?:#{1,6}[ \t]+\S|(\*\*|__).+\1$)')
# Start only once per component, not at every internal hyphen.
_PATH = re.compile(r'(?<![\w-])\w[\w-]*(?:\.[\w-]+)+\b')
_MAG = dict(k=10**3, thousand=10**3, m=10**6, mn=10**6, million=10**6,
            b=10**9, bn=10**9, billion=10**9, t=10**12, trillion=10**12)
_PERCENT = r'percent|per[ \t]+cent|basis[ \t]+points|bps|pp|percentage[ \t]+points'
_LABEL = re.compile(
    r'\b(?:(?:10[-–][KQ]|8[-–]K|Form +4)s?|(?<!\d{4}-)Q[1-4]|[FC]Y *\d{4}|S&P +500|top +[1-9]\d*|'
    r'(?:company|etf)-v\d+|(?:first|second) +half|H[12])\b'
    rf'(?![.,]\d|[ \t]*(?:%|×|(?:{_PERCENT}|times|x|'
    + '|'.join(_MAG) + r')\b))', re.I)
_DOWN = set('fell declined decreased dropped down lost loss negative deficit burned burn '
            'outflow shortfall decline decrease drop'.split())
_UP = set('rose grew increased up gained increase gain'.split())
_BREAK = re.compile(r'[,;:.!?\r\n]|(?<![\w-])(?:and|but|or)(?![\w-])', re.I)
_WORD = re.compile(r'\w+(?:-\w+)*')  # Compounds such as non-negative are not standalone cues.
_FACTORS = dict(half=.5, quintupled=5,
                sextupled=6, septupled=7, octupled=8, nonupled=9, decupled=10)
for _stem, _value in [('doubl', 2), ('tripl', 3), ('quadrupl', 4), ('halv', .5)]:
    _FACTORS.update({_stem + ending: _value for ending in ('e', 'es', 'ed', 'ing')})
for _word, _value in [('hundred', 100), *((k, v) for k, v in _MAG.items() if len(k) > 2)]:
    _FACTORS[_word + 'fold'] = _FACTORS[_word + '-fold'] = _value
_MONTHS = 'january february march april may june july august september october november december'.split()
_SMALL = ('one two three four five six seven eight nine ten eleven twelve thirteen '
          'fourteen fifteen sixteen seventeen eighteen nineteen').split()
_TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
_VALUES = {word: n for n, word in enumerate(_SMALL, 1)}
_VALUES.update({word: n * 10 for n, word in enumerate(_TENS, 2)})
_VALUES.update(zero=0, dozen=12, dozens=12, a=1)
_ONES = '(?:' + '|'.join(_SMALL[:9]) + ')'
_PAIR = '(?:(?:' + '|'.join(_TENS) + r')(?:[ -]' + _ONES + ')?|' + '|'.join(_SMALL) + ')'
_SCALE = r'(?:trillion|billion|million|thousand)'
_GROUP = rf'(?:(?:a|{_ONES})[ -]hundred(?:[ -](?:and ){_PAIR})?|{_PAIR}|a(?= +{_SCALE}\b))'
_CARDINAL = rf'{_GROUP}(?:[ -]{_SCALE}[ -](?:and )?{_GROUP})*'
_SIGN = r'(?:[-+−－]|(?<![^\s$(\[{])[–—])'
_NUMBER = re.compile(
    r'(?P<date>\b\d{4}-(?:Q[1-4]|\d\d(?:-\d\d)?)\b|'
    r'\b(?P<month>(?a:' + '|'.join(_MONTHS) + r')) +(?P<day>\d{1,2}), +(?P<year>\d{4})\b)|'
    r'(?P<account>\$?\()?'
    rf'(?P<prefix>\${_SIGN}?|{_SIGN}?\$?)'
    r'(?:(?P<value>\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)|'
    r'\b(?P<factor>(?a:' + '|'.join(_FACTORS) + r'))\b|\b(?P<words>(?a:zero|dozens?|' + _CARDINAL + r')))'
    r'(?P<fold>-?fold\b)?(?(words)\b)'
    r'(?(account)(?P<inner>\))?)'
    r'(?:[ \t]*(?P<mag>(?a:' + '|'.join(_MAG) + r'))\b)?'
    r'(?:[ \t]*(?P<unit>%|×|(?:x|times|shares|' + _PERCENT + r')\b))?'
    r'(?(account)(?(inner)|\)))', re.I)


def _mask(match):
    # Preserve offsets without letting a suffix bind across a masked span.
    return '\0' * len(match[0])


def _cardinal(words):
    total = group = 0
    for word in re.split('[ -]', words.lower()):
        if word in _MAG:
            total += group * _MAG[word]
            group = 0
        elif word == 'hundred':
            group *= 100
        elif word != 'and':
            group += _VALUES[word]
    return total + group


def _directions(text, claims, i):
    start = claims[i-1].end() if i else 0
    end = claims[i+1].start() if i+1 < len(claims) else len(text)
    before = _BREAK.split(text[start:claims[i].start()])[-1]
    after = _BREAK.split(text[claims[i].end():end], 1)[0]
    cues = set()
    for words in (_WORD.findall(before.lower())[-3:], _WORD.findall(after.lower())[:5]):
        for j, word in enumerate(words[:3]):
            if word == 'sellers' and j and words[j-1] == 'net':
                word = 'outflow'
            following = words[j+1:]
            if following and following[0].endswith('ly'):
                following = following[1:]
            if not following or following[0] not in ('to', 'from'):
                cues.add(word)
    return bool(cues & _DOWN), bool(cues & _UP)


def _periods(text, fields):
    periods = set()
    for path in set(_CITE.findall(text)):
        if path in fields:
            field = fields[path]
            for part in (*path.split('.'), field.get('as_of'), field.get('period')):
                if part and _PERIOD.fullmatch(str(part).split('T')[0]):
                    periods.add(str(part).split('T')[0])
    return periods


def _date(match):
    if match['month']:
        month = _MONTHS.index(match['month'].lower()) + 1
        return f"{match['year']}-{month:02d}-{match['day'].zfill(2)}"
    return match[0]


# ISO currency codes, plus common market aliases. Don't interpret arbitrary
# three-letter prose (e.g. "was") as a currency.
_CODES = frozenset('''
BTC ETH XBT USDT USDC GBX RUR ZWL SLL CUC
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
CAD CDF CHE CHF CHW CLF CLP CNH CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP
GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF
KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN
NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RMB RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS
VED VES VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG
'''.split())
_CODE = '|'.join(sorted(_CODES))
_AFTER_UNIT = re.compile(
    rf'[ \t]*(?:[%×]|(?:{_PERCENT}|times|x|{"|".join(_MAG)})\b(?!-))', re.I)
_AFTER_CURRENCY = re.compile(
    rf'[ \t]*(?:(?:{_CODE}|(?i:dollars?|euros?|pounds?|sterling|yen|yuan|renminbi|'
    r'francs?|rupees?|pesos?|reais|real|rubles?|won|kroner|krona|rand|baht|dirhams?))\b(?!-)|[$€£¥₹₩₽])')
_IMMEDIATE = re.compile(rf'(?:[ \t]*(?P<currency>{_CODE})\b)?[ \t]*\[f:(?P<path>[^\[\]\r\n]+)\]')


def _misplaced_unit(text, end):
    if _AFTER_UNIT.match(text, end):
        return True
    currency = _AFTER_CURRENCY.match(text, end)
    if not currency:
        return False
    start = currency.end()
    while start < len(text) and text[start] in ' \t':
        start += 1
    return not _NUMBER.match(text, start)


def _currency(match):
    text = match.string
    end = match.start()
    while end and text[end-1] in ' \t':
        end -= 1
    if end and unicodedata.category(text[end-1]) == 'Sc':
        return {'€': 'EUR', '£': 'GBP', '₹': 'INR'}.get(text[end-1], 'unsupported')
    start = end
    while start and text[start-1].isalpha():
        start -= 1
    code = text[start:end].upper()
    if code in ('ALL', 'TOP', 'TRY', 'MAD') and not text[start:end].isupper():
        code = ''
    if (match['value'] and match.start('value') == end and start < end
            and code not in _CODES):
        return 'unsupported'  # Letter-attached digits outside exempt identifiers.
    if '$' in match['prefix'] or match['account'] == '$(':
        if code and end == match.start() and code not in ('US', 'USD'):
            return 'unsupported'
        return 'unsupported' if code in _CODES and code != 'USD' else 'USD'
    if (match['unit'] or '').lower() in ('%', 'x', '×', 'times'):
        return None  # A preceding code denotes a ticker here.
    return code if code in _CODES else None


def _matches(match, field, endpoint, directions, suffix):
    if suffix and (not field or field['kind'] != 'money' or field.get('unit') != suffix):
        return False
    if match['date'] or (field and field['kind'] == 'date'):
        return bool(field and field['kind'] == 'date' and _date(match) == field['value'].split('T')[0])
    if not field or field['kind'] == 'text':
        return False
    kind = field['kind']
    unit = (match['unit'] or endpoint['unit'] or '').lower()
    mag = (match['mag'] or endpoint['mag'] or '').lower()
    currency = _currency(match)
    if currency and (kind != 'money' or field['unit'] != currency):
        return False
    if unit == 'shares' and field['unit'] != 'shares':
        return False
    multiple = unit in ('x', 'times', '×')
    percent = bool(unit and unit != 'shares' and not multiple)
    if (multiple or match['factor'] or match['fold']) and kind not in ('ratio', 'multiple'):
        return False
    if unit == 'pp' or unit.startswith('percentage'):
        if kind != 'pct' or field.get('scale') != 'percentage_points':
            return False
    if percent and kind not in ('pct', 'ratio'):
        return False
    # Exact rational arithmetic on decimal spellings, including float inputs.
    # In a multi-group cardinal the last scale belongs only to the last group.
    words = match['words']
    if words and mag and any(w in _MAG for w in re.split('[ -]', words.lower())):
        words += ' ' + mag
        mag = ''
    target = Fraction(str(field['value'])) / _MAG.get(mag, 1)
    down, up = directions
    if (down and up) or (down and target > 0) or (up and target < 0):
        return False
    if match['factor']:
        return (not percent and not mag and not match['prefix'] and not match['account']
                and target == _FACTORS[match['factor'].lower()])
    if (kind == 'pct' and field['scale'] == 'fraction') or (kind == 'ratio' and percent):
        target *= 100
    if unit == 'bps' or unit.startswith('basis'):
        target *= 100
    digits = str(_cardinal(words)) if words else match['value'].replace(',', '')
    if len(digits) > 1000:  # Reject pathological inputs before integer conversion.
        return False
    if not digits.isascii():
        digits = ''.join('.' if c == '.' else str(unicodedata.decimal(c)) for c in digits)
    value = Fraction(digits)
    if match['fold']:
        return not (percent or mag or match['prefix'] or match['account']) and value == target
    sign = match['prefix'].strip('$')
    if match['account'] and sign == '+':
        return False
    if match['account'] or (sign and sign != '+') or (not sign and down and target < 0):
        value = -value
    if value == target:
        return True
    significant = digits.replace('.', '').lstrip('0') if '.' in digits else digits.strip('0')
    if len(significant) < 2:
        return False
    places = len(digits.partition('.')[2])
    return abs(value - target) * 2 * 10**places <= 1


def _mask_lists(text, original):
    if '\n' not in text:
        return _LIST.sub(_mask, text)
    lines = text.split('\n')
    previous = ''
    levels = {}
    for i, raw in enumerate(original.split('\n')):
        # Inspect markup before emphasis removal; mask at the normalized offsets.
        marker = _LIST.match(lines[i])
        if marker:
            indent = len(marker[1].expandtabs())
            number = marker[2]
            boundary = not previous or previous.endswith(('.', ':', ';', '!', '?'))
            sequential = number == '1' or number == levels.get(indent)
            if boundary or (sequential and (levels or _HEADING.match(previous))):
                lines[i] = _mask(marker) + lines[i][marker.end():]
                while levels and next(reversed(levels)) > indent:
                    levels.popitem()
                # Compute the successor as text, even for arbitrarily long markers.
                prefix = number.rstrip('9')
                carry = prefix[:-1] + str(int(prefix[-1]) + 1) if prefix else '1'
                levels[indent] = carry + '0' * (len(number) - len(prefix))
        previous = raw.strip()
        if not previous or _HEADING.match(previous):
            levels.clear()
    return '\n'.join(lines)


def _claims(text, tickers, fields, original=None):
    clean = _mask_lists(text, text if original is None else original)
    clean = _PATH.sub(lambda m: _mask(m) if m[0] in fields else m[0], clean)
    symbols = [re.escape(t) for t in tickers if re.search(r'\d', t)]
    if symbols:
        clean = re.sub(r'(?<!\w)(?:' + '|'.join(symbols) + r')(?!\w)', _mask, clean, flags=re.I)
    clean = _LABEL.sub(_mask, clean)
    clean = _YEAR_JOIN.sub(lambda m: m[0][:-1] + ' ', clean)
    return [m for m in _NUMBER.finditer(clean) if m[0].lower() != 'one']


def _plain_text(text):
    # Remove paired emphasis without separating signs/currencies from values.
    # Leave citation paths unchanged and retain offsets for violation spans.
    masked = _CITE.sub(_mask, text)
    omitted = set()
    for match in _EMPHASIS.finditer(masked):
        omitted.update(range(match.start(), match.start(2)))
        omitted.update(range(match.end(2), match.end()))
    if not omitted:
        return text, range(len(text))
    offsets = [i for i in range(len(text)) if i not in omitted]
    return ''.join(text[i] for i in offsets), offsets


def validate(text, fields, *, tickers=()):
    """Count numeric claims; return only written values and paths for retry."""
    original = text
    normalized = text.translate(_TYPOGRAPHY)
    text, offsets = _plain_text(normalized)
    periods = _periods(text, fields)
    years = {period[:4] for period in periods}
    prose = _CITE.sub(_mask, text)
    claims = _claims(prose, tickers, fields, normalized)
    # Unknown attached paths already fail their claim. Reject standalone and
    # malformed markers too, without copying bracket prose into retry data.
    bad_markers = {m.start() for m in _CITE.finditer(text) if m[1] not in fields}
    bad_markers.update(m.start() for m in re.finditer(r'\[f:', prose))
    violations = []
    denominator = None
    numbers = 0
    for i, claim in enumerate(claims):
        if claim.end() == denominator and claim[0] == '100':
            continue
        numbers += 1
        # Resolve a cited period before considering a following dash as a range.
        year = (claim['value'] in years and claim[0] in (claim['value'], f"({claim['value']})")
                and _BARE_YEAR.match(text, claim.start()) and not _currency(claim))
        dated = claim['date'] and len(_date(claim)) == 10 and _date(claim) in periods
        if (year or dated) and not _IMMEDIATE.match(text, claim.end()):
            continue
        endpoint = claim
        if i + 1 < len(claims) and text[claim.end():claims[i+1].start()].strip(' \t') == '–':
            endpoint = claims[i+1]
        marker = _IMMEDIATE.match(text, endpoint.end())
        path = marker['path'] if marker else None
        if marker:
            bad_markers.discard(marker.start('path') - 3)
            if path not in fields and not re.fullmatch(r'[\w-]+(?:\.[\w-]+)*', path):
                path = None
            score = _DENOMINATOR.match(text, marker.end())
            if score:
                denominator = score.end()
        if (not marker or _misplaced_unit(text, marker.end())
                or not _matches(claim, fields.get(path), endpoint,
                                _directions(prose, claims, i), marker['currency'])):
            written = original[offsets[claim.start()]:offsets[claim.end()-1]+1]
            violations.append(dict(written=written, path=path))
    traced = numbers - len(violations)
    violations.extend(dict(written='', path=None) for _ in bad_markers)
    return dict(numbers=numbers, traced=traced, untraceable=violations)
