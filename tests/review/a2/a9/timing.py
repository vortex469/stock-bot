"""Time check() and render() on pathological input: timing.py [SIZE=100000] [LIMIT_SECONDS=1], each limit for both calls together."""
import signal
import sys
import time

from common import citations, ready

ready()
F = {'g': dict(value=15.0598, kind='pct', unit=None, as_of='2025-12-31', period_end='2025-12-31', source='t', label='Growth, FY2025', scale='percentage_points')}
N = int(sys.argv[1]) if len(sys.argv) > 1 else 100000
LIMIT = int(sys.argv[2]) if len(sys.argv) > 2 else 1


def rep(s):
    return (s * (N // len(s) + 1))[:N]


P = {name: rep(s) for name, s in {
    'prose': 'Growth was {f:g} in 2025. ', 'digits': '1', 'digit commas': '1,234,', '1 1 1': '1 ', 'tabs lines': '\t\n', 'words': 'word ', 'a.a.a': 'a.', 'a-a-a': 'a-', 'hyphens': '-',
    'table rule': '|----------', 'aaaa': 'a', 'a.-': 'a.-', 'twenty ': 'twenty ', 'twenty-one million ': 'twenty-one million ', 'one hundred and ': 'one hundred and ', 'S&P  ': 'S&P ', 'FY   ': 'FY ',
    '1 per ': '1 per ', '$-$-': '$-', '%': '5%', '1–1–': '1–', 'fell 5% ': 'fell 5% ', 'null': '\0', 'fullwidth': '１', '2025-': '2025-', 'x_': 'x_', 'stars': '*', 'underscores': '_', 'list': '1. a\n', 'brackets': '(',
    # placeholders
    '{f:g}': '{f:g}', '{f:g} ': '{f:g} ', '{f:': '{f:', '{': '{', '{{f:g}}': '{{f:g}}', '{f:g}–': '{f:g}–', '**{f:g}** ': '**{f:g}** ', '({f:g}) ': '({f:g}) ', 'fell {f:g} ': 'fell {f:g} ', 'fell from {f:g} to ': 'fell from {f:g} to ',
    'unknown {f:x} ': '{f:x} ', 'long unknown path': '{f:' + 'a.' * 40 + '} ', '[f:': '[f:', 'loss and ': 'loss and ', 'net sellers ': 'net sellers ',
}.items()}
P.update({'spaces': '1' + rep(' '), 'top   ': 'top' + rep(' '), 'Q1    ': 'Q1' + rep(' '), 'per   ': '1 per' + rep(' '), '0.000': '0.' + rep('0'), 'unclosed': '{f:' + rep('a '),
          'spaces before': rep(' ') + '{f:g}', 'spaces after': '{f:g}' + rep(' ') + 'percent', 'dashes before': rep('-') + '{f:g}', 'newlines after': '{f:g}' + rep('\n') + 'million',
          'stars after': '{f:g}' + rep('*') + '%', 'brackets after': '{f:g}' + rep(')') + '%', 'words after': '{f:g}, in' + rep(' ') + 'euros'})


class Timeout(Exception):
    pass


def alarm(*_):
    raise Timeout


signal.signal(signal.SIGALRM, alarm)
bad = 0
for name, text in P.items():
    signal.alarm(LIMIT)
    start = time.perf_counter()
    try:
        if not citations.check(text, F)['rejected']:
            citations.render(text, F)
        result = '%.3fs' % (time.perf_counter() - start)
    except Timeout:
        result = f'over {LIMIT}s'; bad += 1
    except Exception as e:
        result = 'RAISED ' + repr(e)[:80]; bad += 1
    signal.alarm(0)
    print('%-22s %s' % (name, result), flush=True)
sys.exit(bool(bad))
