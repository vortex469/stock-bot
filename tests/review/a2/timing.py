"""Time pathological input: timing.py [SIZE=100000] [LIMIT_SECONDS=2]. Named so it cannot shadow stdlib time."""
import signal
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from stocklens.citations import validate
F={'g':dict(value=15.0598,kind='pct',unit=None,as_of='2025-12-31',source='t',scale='percentage_points')}
N=int(sys.argv[1]) if len(sys.argv)>1 else 100000
LIMIT=int(sys.argv[2]) if len(sys.argv)>2 else 2
bad=0
def rep(s): return (s*(N//len(s)+1))[:N]
P={'prose cited':rep('Growth was 15.1% [f:g] in 2025. '),'digits':rep('1'),'digit commas':rep('1,234,'),'1 1 1':rep('1 '),'spaces':'1'+rep(' '),'tabs lines':rep('\t\n'),'words':rep('word '),
'a.a.a':rep('a.'),'a-a-a':rep('a-'),'hyphens':rep('-'),'markdown rule/table':rep('|----------'),'aaaa':rep('a'),'a.-':rep('a.-'),'[f:':rep('[f:'),'[f:a…unclosed':'[f:'+rep('a '),'twenty ':rep('twenty '),'twenty-one million ':rep('twenty-one million '),'one hundred and ':rep('one hundred and '),
'S&P  ':rep('S&P '),'top   ':'top'+rep(' '),'Q1    ':'Q1'+rep(' '),'FY   ':rep('FY '),'per   ':'1 per'+rep(' '),'1 per ':rep('1 per '),'$-$-':rep('$-'),'%':rep('5%'),'1–1–':rep('1–'),'fell 5% ':rep('fell 5% '),'null':rep('\0'),'0.000':'0.'+rep('0'),'fullwidth':rep('１'),'2025-':rep('2025-'),'x_':rep('x_')}
class T(Exception):pass
def h(*a): raise T
signal.signal(signal.SIGALRM,h)
for n,s in P.items():
    signal.alarm(LIMIT); t=time.perf_counter()
    try: validate(s,F); r='%.3fs'%(time.perf_counter()-t)
    except T: r=f'over {LIMIT}s'; bad+=1
    except Exception as e: r='RAISED '+repr(e)[:80]; bad+=1
    signal.alarm(0); print('%-22s %s'%(n,r),flush=True)
sys.exit(bool(bad))
