"""Random values: render() against the independent oracle (a9/oracle.py), 200,000 cases, fixed seed."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'a9'))
import oracle
from common import citations, ready

KINDS = {'$': ('money', None, 'USD'), 'P': ('pct', 'percentage_points', None), 'F': ('pct', 'fraction', None), 'x': ('ratio', None, None),
         'count': ('count', None, None), 'shares': ('count', None, 'shares')}
# Values at a rounding or scale boundary.
EDGES = [9.995, 9.95, 0.995, 0.0995, 0.00995, 999999.995, 999995000, 999999999, .095, .096, .0996, 1e6 - .001, 9.99e11]

if __name__ == '__main__':
    ready()
    r, bad, n = random.Random(7), 0, 200000
    for _ in range(n):
        k = r.choice(list(KINDS))
        kind, scale, unit = KINDS[k]
        value = r.choice([r.uniform(-1, 1) * 10 ** r.randint(-8, 14), round(r.uniform(-1, 1) * 10 ** r.randint(-3, 13), r.randint(0, 4)),
                          r.randint(-10 ** r.randint(0, 13), 10 ** r.randint(0, 13)), r.choice([1, -1]) * r.choice(EDGES) * 10 ** r.randint(-2, 2)])
        signed = r.random() < .5
        path = 'dividends.cagr' if signed else 'valuation.sample'
        if kind == 'money':
            unit = r.choice(['USD', 'EUR'])
        field = dict(value=value, kind=kind, unit=unit, **({'scale': scale} if scale else {}))
        want = f"{oracle.number(value, k, unit or 'USD', signed)} [f:{path}]"
        got = citations.render('{f:%s}' % path, {path: field})
        if got != want:
            bad += 1
            if bad < 9:
                print('MISMATCH', value, k, got, 'want', want)
    print(f'{n} values; {bad} mismatches')
    sys.exit(bool(bad))
