"""Pure citation index, placeholder checking and rendering (§3.1–3.2)."""
import math
import re
import unicodedata
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from html.entities import html5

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


_MARKER = re.compile(r'\{f:([^{}\[\]\r\n]+)\}|[{}]|\[f:')
_MONTHS = 'January February March April May June July August September October November December'.split()


def _change(path):
    if path.startswith('score.'):
        return False
    parts = path.split('.')
    metric = _metric(parts)
    return (metric in ('pct_change', 'cagr') or metric.endswith('_yoy')
            or (metric.endswith('_growth') and metric != parts[-1]))


def _reference_error(path, fields):
    if not path or path != path.strip():
        return 'malformed marker'
    if path not in fields:
        return 'unknown path'
    if fields[path]['kind'] not in ('money', 'pct', 'ratio', 'multiple', 'count', 'date'):
        return 'text field'
    return None


def _digits(amount, kind, scaled):
    if not amount or (kind == 'count' and amount == amount.to_integral_value()):
        return f'{amount:,.0f}'
    places = 2 if amount < 10 or (kind == 'money' and not scaled) else 1
    if amount < 1:
        # A carry can supply the second digit (0.096 -> 0.10).
        places = max(places, -amount.adjusted())
        rounded = round(amount, places)
        if rounded != amount and rounded.adjusted() + places < 1:
            places += 1
    return f'{amount:,.{places}f}'


def _figure(path, field):
    kind, value = field['kind'], field['value']
    if kind == 'date':
        period = str(value).partition('T')[0]
        if len(period) not in (7, 10) or '-Q' in period:
            return period
        day = f' {int(period[8:])},' if len(period) == 10 else ''
        return f'{_MONTHS[int(period[5:7]) - 1]}{day} {period[:4]}'

    amount = Decimal(str(value)).copy_abs()
    sign = '−' if value < 0 else '+' if value > 0 and _change(path) else ''
    prefix = suffix = ''
    if kind == 'money':
        currency = field['unit']
        prefix = '$' if currency == 'USD' else currency + ' '
        for power, name in ((12, 'trillion'), (9, 'billion'), (6, 'million')):
            if amount.adjusted() >= power:
                amount = amount.scaleb(-power)
                suffix = ' ' + name
                break
    elif kind == 'pct':
        if field['scale'] == 'fraction':
            amount = amount.scaleb(2)
        suffix = '%'
    elif kind in ('ratio', 'multiple'):
        if not path.startswith(('intel.concentration.', 'intel.risk.correlation.', 'intel.risk.beta_')):
            suffix = 'x'
    elif field.get('unit') == 'shares':
        suffix = ' shares'
    return sign + prefix + _digits(amount, kind, bool(suffix)) + suffix


def render(text, fields):
    """Expand references in checked prose; never reinterpret generated citations."""
    def replace(match):
        path = match[1]
        error = _reference_error(path, fields)
        if error:
            raise ValueError(error)
        return f'{_figure(path, fields[path])} [f:{path}]'

    # Independent of the caller's decimal precision and rounding mode.
    with localcontext(Context(prec=350, rounding=ROUND_HALF_UP)):
        return _MARKER.sub(replace, text)


_TYPOGRAPHY = str.maketrans('‑\u00a0\u202f\u2009', '-   ')
# Printable ASCII, Latin ranges on either side of × and ÷, and §3.2 punctuation.
_ALLOWED = re.compile(r'[ -~À-ÖØ-öø-ɏ\t\r\n‘’“”–—−…]+')
_HTML = re.compile(r'<[A-Za-zÀ-ÖØ-öø-ɏ/!?]|&#(?:[0-9]+|[xX][0-9a-fA-F]+);|&([A-Za-z][A-Za-z0-9]*;)')
_SPLIT_WORD = re.compile(r'(?<=[^\W_])[*_`~\\\[\]]+(?=[^\W_])')


def _check_prose(text, errors):
    # Mask rejected spans before numeric matching, preserving original offsets.
    def reject(start, end, reason):
        errors.append((start, dict(reason=reason, written=text[start:end], path=None)))
        return '\0' * (end - start)

    pieces = []
    pos = 0
    for run in _ALLOWED.finditer(text):
        if pos < run.start():
            pieces.append(reject(pos, run.start(), 'invalid character'))
        pieces.append(run[0])
        pos = run.end()
    if pos < len(text):
        pieces.append(reject(pos, len(text), 'invalid character'))
    clean = ''.join(pieces)
    for match in _SPLIT_WORD.finditer(clean):
        reject(*match.span(), 'formatting inside word')

    def entity(match):
        if match[1] and match[1] not in html5:
            return match[0]
        return reject(*match.span(), 'HTML')

    return _HTML.sub(entity, clean)


_DENOMINATOR = re.compile(r'[*_]{0,3}[ \t]+out[ \t]+of[ \t]+100\b', re.I)
_EMPHASIS = re.compile(r'(?<!\w)(\*{1,3}|_{1,3})([^*_\n]+?)\1(?!\w)')
_YEAR_JOIN = re.compile(r'\b(?:early|mid|late|end|post|pre|\d{4})-(?=\d{4}\b)', re.I)
_LIST = re.compile(r'^([ \t]*)([1-9]\d*)[.)](?=[ \t]+\S)')
_HEADING = re.compile(r'^(?:#{1,6}[ \t]+\S|(\*\*|__).+\1$)')
_BULLET = re.compile(r'''[ \t*_`\])'"”’~/\\]*[\r\n][ \t\r\n]*-[ \t]+[*_]*(?=[^\W\d_])''')
_PERCENT = r'percent|per[\s-]+cent'
_UNIT = (rf'{_PERCENT}|(?:basis|percentage)[\s-]+points?|bps?|pp|times|'
         r'mn|bn|thousand|million|billion|trillion|tn|trn|mm|mil|bil|pct|pts')
_AMBIGUOUS = r'real(?!\s+estate\b)|won|points|shares|[kmbtx]'
_LABEL = re.compile(
    r'(?<!\$)\b(?:(?:10[-–][KQ]|8[-–]K|Form +4)s?|Q[1-4]|[FC]Y *(?P<year>\d{4})|S&P +500|top +(?:100|[1-9]\d?)|'
    r'(?:company|etf)-v\d+|(?:first|second) +half|H[12])\b'
    rf'(?![.,]\d|[ \t]*(?:%|×|(?:{_UNIT})\b))', re.I)
_FRACTION = (r'third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|'
             r'(?:thir|four|fif|six|seven|eigh|nine)teenth|(?:twen|thir|for|fif|six|seven|eigh|nine)tieth|'
             r'(?:hundred|thousand|million|billion|trillion)th')
_NUMBER = re.compile(
    r'(?P<date>\b\d{4}-\d\d-\d\d\b|'
    r'\b(?P<month>(?a:' + '|'.join(_MONTHS) + r')) +(?P<day>\d{1,2}), +(?P<year>\d{4})\b)|'
    r'(?P<value>\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)'
    rf'(?:[ \t]*(?:%|×|(?:{_UNIT})\b(?!-)))?|'
    r'\b(?:zero|twice|thrice|dozens?|half|(?:doubl|tripl|trebl|quadrupl|quintupl|sextupl|septupl|octupl|nonupl|decupl|halv)(?:e[sd]?|ing)|'
    rf'(?:single|double|triple)[- ]digits?|(?:a|an|one)[\s-]+(?:quarter|{_FRACTION})|'
    r'(?:low|mid|high)[\s-]+teens|a[\s-]+pair[\s-]+of|nil|orders?[\s-]+of[\s-]+magnitude|'
    r'''(?:(?:a|an|one)[\s-]+[('"“‘\[]*[^\W_]+(?:-[^\W_]+){0,4}[)"'”’\]]*[\s-]+'''
    rf'(?:quarter(?=\s+of\b)|{_FRACTION})|another[\s-]+(?:{_FRACTION}))'
    r'''(?=[)\]"'”’ \t]*(?:of\b|and\b|but\b|or\b|[,;:.!?\r\n…]|$))|'''
    r'(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|'
    r'twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|trillions?)(?:-?fold)?)\b', re.I)


def _mask(match):
    # Preserve offsets without letting a suffix bind across a masked span.
    return '\0' * len(match[0])


def _mask_lists(text):
    lines = text.split('\n')
    previous = ''
    in_item = False
    levels = {}
    for i, raw in enumerate(lines):
        marker = _LIST.match(raw)
        if marker:
            indent = len(marker[1].expandtabs())
            number = marker[2]
            boundary = not previous or previous.endswith(('.', ';', '!', '?', ':'))
            sequential = number == '1' or number == levels.get(indent)
            if sequential and (boundary or in_item or _HEADING.match(previous)):
                in_item = True
                lines[i] = _mask(marker) + lines[i][marker.end():]
                while levels and next(reversed(levels)) > indent:
                    levels.popitem()
                # Compute the successor as text, even for arbitrarily long markers.
                prefix = number.rstrip('9')
                carry = prefix[:-1] + str(int(prefix[-1]) + 1) if prefix else '1'
                levels[indent] = carry + '0' * (len(number) - len(prefix))
        previous = raw.strip()
        if not previous:
            in_item = False
    return '\n'.join(lines)


def _periods(paths, fields):
    periods = set()
    for path in paths:
        field = fields[path]
        for part in (*path.split('.'), field.get('as_of'), field.get('period'), field.get('period_end')):
            date = str(part).partition('T')[0]
            if _PERIOD.fullmatch(date):
                periods.add(date)
                periods.add(date[:4])
    return periods


def _date(match):
    if match['month']:
        month = _MONTHS.index(match['month'].title()) + 1
        return f"{match['year']}-{month:02d}-{match['day'].zfill(2)}"
    return match[0]


def _package_years(fields):
    for path, field in fields.items():
        for part in (path, field.get('period'), field.get('period_end'), field.get('as_of'),
                     field.get('value') if field.get('kind') == 'date' else None):
            yield from re.findall(r'(?<!\d)\d{4}(?!\d)', str(part))


def _claims(prose, tickers, periods, denominators, fields):
    # Keep the original offsets for diagnostics, including Markdown emphasis.
    clean = _EMPHASIS.sub(lambda m: ' ' * len(m[1]) + m[2] + ' ' * len(m[1]), _mask_lists(prose))
    symbols = sorted(re.escape(t) for t in tickers if re.search(r'\d', t))
    if symbols:
        clean = re.sub(r'(?<![\w$])(?:' + '|'.join(symbols) + r')(?!\w)', _mask, clean, flags=re.I)
    # Tickers are identifiers, not accent-insensitive prose.
    clean = re.sub(r'[À-ÖØ-öø-ɏ]', _base_letter, clean)
    years = None

    def label(match):
        nonlocal years
        if match['year']:
            if years is None:
                years = set(_package_years(fields))
            if match['year'] not in years:
                return match[0]
        return _mask(match)

    clean = _LABEL.sub(label, clean)
    for match in _ARTICLE_UNIT.finditer(clean):
        if not match['exception']:
            yield match.span()
    clean = _YEAR_JOIN.sub(lambda m: m[0][:-1] + ' ', clean)
    for match in _NUMBER.finditer(clean):
        start, end = match.span()
        if end in denominators and match[0] == '100':
            continue
        if _date(match) in periods and (match['date'] or len(match[0]) == 4):
            if not (re.match(r'\w', clean[start-1:start]) or re.match(r'\w', clean[end:end+1])
                    or _adjacent(clean[max(0, start-64):start], clean[end:end+64], 'date', placeholder=False)):
                continue
        yield start, end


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
_CURRENCY = (r'dollars?|euros?|pounds?|sterling|yen|yuan|renminbi|francs?|rupees?|pesos?|reais|'
             r'rubles?|kroner|krona|rand|baht|dirhams?|cents?|rs')
_ARTICLE_UNIT = re.compile(
    rf'\b(?:(?P<exception>no[\s-]+one|(?:as|on)[\s-]+a)|one[\s-]+(?:{_UNIT}|{_CURRENCY})|a[\s-]+(?:{_PERCENT}))\b', re.I)
_MODIFIER = rf'{_UNIT}|{_CURRENCY}|minus|plus'
_QUALIFIER = re.compile(rf'(?:{_MODIFIER})\b(?![-&])', re.I)
_SUFFIX = re.compile(rf'(?:{_AMBIGUOUS})\b(?![-&])', re.I)
_PREFIX = re.compile(rf'(?:\b(?:{_MODIFIER})|&(?:minus|plus);)\Z', re.I)
_MARKS = '''*`_"'“”‘’~/\\[]'''
_WRAP = re.compile(r'[\s()' + re.escape(_MARKS) + r']+')


def _code(word):
    return word.upper() in _CODES and (word.isupper() or word.lower() not in ('all', 'top', 'try', 'mad'))


def _bullet(after):
    match = _BULLET.match(after)
    if not match:
        return False
    line = re.split(r'[\r\n]', after[match.end():], 1)[0].rstrip(_MARKS + ' \t.:,;!?')
    return not (_QUALIFIER.fullmatch(line) or _code(line))


def _adjacent(before, after, kind, *, placeholder=True):
    # Only examine the gap to the next reference, never rescan a run of them.
    left = before.rstrip('*_`')
    right = after.lstrip('*_`')
    if left[-1:].isalpha() or right[:1].isalpha():
        return True
    padding = _MARKS + ' \t\r\n'
    if kind == 'money' and left.rstrip(padding).endswith('(') and right.lstrip(padding).startswith(')'):
        return True
    left = _WRAP.sub(' ', left).rstrip(' :.').rstrip()
    # A word-led bullet starts a new item; a bare dash still qualifies the figure.
    right = '' if _bullet(after) else _WRAP.sub(' ', right).lstrip()
    if placeholder and _SUFFIX.match(right):
        return True
    right = re.sub(r'^,?\s*in\s+', '', right, flags=re.I)
    # An en/em dash after a word, amount or reference is punctuation.
    if left.endswith(('–', '—')) and not re.search(r'[\w}%×)]([–—])$', before.rstrip('*_` ')):
        return True
    for char in (left[-1:], right[:1]):
        if char and (char in '+-−－＋﹣‐‒―±%×' or unicodedata.category(char) == 'Sc'):
            return True
    if _PREFIX.search(left) or _QUALIFIER.match(right):
        return True
    if re.match(r'(?:(?:\w+\s+)(?:' + _CURRENCY + r')\b|[A-Z]{1,3}\$)', right, re.I):
        return True
    previous = re.search(r'\b[A-Za-z]{3,4}$', left)
    following = re.match(r'[A-Za-z]{3,4}\b', right)
    if previous and _code(previous[0]) and kind not in ('pct', 'ratio', 'multiple'):
        return True
    return bool(following and _code(following[0]))


# Frozen by A-9. Metric names and other surrounding claims are not validated.
_DOWN = set('''burn burned burning burns contracted contracting contraction decline declined declines
declining decrease decreased decreases decreasing deficit deficits dip dipped dips down drop dropped
dropping drops fall fallen falling falls fell lose loses losing loss losses lost lower negative outflow
outflows plunge plunged plunges plunging reduced reduction sank shortfall shortfalls shrank shrink
shrinking shrinks shrunk sink sinking sinks slid slide slides sliding slip slipped slipping slips slump
slumped slumps sunk tumble tumbled tumbles tumbling weakened'''.split())
_UP = set('''advanced climb climbed climbing climbs expanded expanding expansion gain gained gaining gains
grew grow growing grown grows higher increase increased increases increasing jump jumped jumping jumps
rise risen rises rising rose soar soared soaring soars surge surged surges surging up'''.split())
_BREAK = re.compile(r'[,;:.!?\r\n]|(?<!\w)\d|(?<![\w-])(?:and|but|or)(?![\w-])', re.I)
_WORD = re.compile(r'[^\W_]+(?:-[^\W_]+)*')


def _contradiction(before, after, value, has_next):
    left = _BREAK.split(before)[-1]
    right = _BREAK.split(after, 1)[0]
    previous = _WORD.findall(left.lower())
    following = _WORD.findall(right.lower())
    # Split comparisons at the connective. Otherwise the next placeholder
    # owns its introductory window; don't count the same cue on both sides.
    if left.startswith('}'):
        previous = previous[_comparison_split(left, previous):]
    limit = _comparison_split(right, following) if has_next and right == after else len(following)
    cues = set()
    for words, stop in ((previous[-3:], 3), (following, min(3, limit))):
        for i, word in enumerate(words[:stop]):
            parts = word.split('-')
            if parts[-2:-1] == ['non']:
                continue
            cue = parts[-1]
            if cue == 'sellers' and i and words[i-1] == 'net':
                cue = 'outflow'
            j = i + 1
            if j < len(words) and words[j].endswith('ly'):
                j += 1
            if j == len(words) or words[j] not in ('to', 'from'):
                cues.add(cue)
    down, up = bool(cues & _DOWN), bool(cues & _UP)
    return (down and up) or (down and value > 0) or (up and value < 0)


def _comparison_split(gap, words):
    # A parenthetical comparison introduces a separate figure. A noun
    # preceding the opening bracket still describes the preceding figure.
    if '(' in gap and ')' not in gap.rpartition('(')[2]:
        return len(_WORD.findall(gap.rpartition('(')[0]))
    for i, word in enumerate(words):
        if word in ('versus', 'vs', 'followed', 'after', 'before'):
            return i + 1
    return max(0, len(words) - 3)


def _base_letter(match):
    # Unicode names also cover non-decomposing letters like ø, ı and ƒ.
    letter = match[0]
    name = unicodedata.name(letter, '').partition(' WITH ')[0]
    base = name.split()[-1]
    if len(base) != 1:
        return letter
    return base if letter.isupper() else base.lower()


def check(text, fields, *, tickers=()):
    """Check model prose against only the fields supplied in this request."""
    markers = list(_MARKER.finditer(text))
    normalized = text.translate(_TYPOGRAPHY)
    folded = re.sub(r'[À-ÖØ-öø-ɏ]', _base_letter, normalized)
    errors = []
    paths = set()
    denominators = set()
    count = 0
    for i, marker in enumerate(markers):
        path = marker[1]
        count += path is not None
        reason = _reference_error(path, fields)
        if not reason:
            paths.add(path)
            score = _DENOMINATOR.match(normalized, marker.end())
            if score:
                denominators.add(score.end())
            field = fields[path]
            start = markers[i-1].end() if i else 0
            has_next = i+1 < len(markers)
            end = markers[i+1].start() if has_next else len(text)
            # Include the previous closing brace to distinguish ranges from signs.
            before = folded[max(0, start-1):marker.start()]
            after = folded[marker.end():end]
            if has_next and not after.strip('*_`~'):
                reason = 'touching placeholders'
            elif _adjacent(before, after, field['kind']):
                reason = 'adjacent sign or unit'
            elif field['kind'] != 'date' and _contradiction(before, after, field['value'], has_next):
                reason = 'direction'
        if reason:
            errors.append((marker.start(), dict(reason=reason, written=marker[0], path=path)))

    # Use an allowed separator here: a literal NUL in model text must not pass.
    prose = _check_prose(_MARKER.sub(lambda m: '|' * len(m[0]), normalized), errors)
    for start, end in _claims(prose, tickers, _periods(paths, fields), denominators, fields):
        errors.append((start, dict(reason='typed figure', written=text[start:end], path=None)))
    return dict(placeholders=count, rejected=[entry for _, entry in sorted(errors, key=lambda pair: pair[0])])
