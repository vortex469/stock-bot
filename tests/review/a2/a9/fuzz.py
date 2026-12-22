"""Fuzz check() and render(): exceptions, mutated input, hash-seed dependence, and what an accepted text may contain."""
import copy
import hashlib
import os
import random
import re
import subprocess
import sys

from common import F, citations, ready

ready()
f = F['LUNR']
r = random.Random(7)
keys = random.Random(1).sample([k for k, v in f.items() if v['kind'] != 'text'], 40) + random.Random(2).sample([k for k, v in f.items() if v['kind'] == 'text'], 3)
snap = copy.deepcopy(dict(f))
TOKENS = ['$', '-', '−', '–', ' ', ' ', ' ', '\u00a0', '1', '2.50', '1,234', '２', '²', '½', '٣', '%', 'x', 'bps', ' million', 'B', 'half', 'doubled', 'one', 'twenty-one', 'hundred', ' and ', 'rose ', 'fell ', 'loss of ', 'to ',
          '.', ',', '\n', '1.', '10-K', 'FY2025', '2025', '2025-12-31', 'top 5', '{f:', '}', '{', '[f:', ']', '(', ')', '**', 'per cent', 'shares', 'word ', 'revenue ', 'ABC2'] + ['{f:%s}' % k for k in keys] * 2
# Everything §3.2 point 3 lets stay typed. Deliberately generous: whatever digit is left after this is a false accept.
EXEMPT = re.compile(r'\b(?:10[-–]K|10[-–]Q|8[-–]K|Form +4)s?|\bQ[1-4]|\bH[12]\b|\b[FC]Y *\d{4}|S&P +500|\btop +\d+|\b(?:company|etf)-v\d+|out +of +100|ABC2|^[ \t]*\d+[.)]|\b\d{4}(?:-\d\d-\d\d)?\b', re.I | re.M)
PLACEHOLDER = re.compile(r'\{f:([^{}\[\]]+)\}')
errors, wrong, accepted, digest = {}, {}, 0, hashlib.sha256()
for _ in range(40000):
    s = ''.join(r.choice(TOKENS) for _ in range(r.randint(1, 14)))
    try:
        got = citations.check(s, f, tickers=('ABC2',))
        digest.update(repr(got).encode())
        if got['rejected']:
            continue
        accepted += 1
        out = citations.render(s, f)
        digest.update(out.encode())
        paths = PLACEHOLDER.findall(s)
        rest = EXEMPT.sub(' ', PLACEHOLDER.sub(' ', s).translate(str.maketrans('\u00a0\u202f\u2009\u2011', '   -')))
        if any(c.isnumeric() for c in rest):
            wrong.setdefault('typed figure accepted', s)
        if '{' in out or '}' in out or re.findall(r'\[f:([^\]]+)\]', out) != paths or got['placeholders'] != len(paths):
            wrong.setdefault('placeholders not rendered one to one', s)
        if any(f[p]['kind'] == 'text' for p in paths):
            wrong.setdefault('text field accepted', s)
        if not paths and out != s:
            wrong.setdefault('text without placeholders changed', s)
    except Exception as e:
        errors.setdefault(repr(e)[:70], s)
digest = digest.hexdigest()
if len(sys.argv) > 1:
    print(digest)
    sys.exit()
other = subprocess.run([sys.executable, __file__, 'child'], env={**os.environ, 'PYTHONHASHSEED': '2' if os.environ.get('PYTHONHASHSEED') == '1' else '1'}, capture_output=True, text=True).stdout.strip()
mutated = snap != dict(f)
print('accepted', accepted, 'errors', errors, 'wrong', wrong, 'mutated', mutated, 'deterministic', digest == other)
sys.exit(bool(errors or wrong or mutated or digest != other or accepted < 1000))
