"""Fuzz for exceptions, mutated input, and output that depends on the hash seed."""
import copy
import hashlib
import os
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from heldout import F
from stocklens.citations import validate
f=F['LUNR']; keys=random.Random(1).sample(list(f),40)
snap=copy.deepcopy(dict(f)); r=random.Random(7); h=hashlib.sha256(); errs={}
tok=['$','-','−','–',' ','\u00a0','1','2.50','1,234','２','²','½','٣','%','x','bps',' million','B','half','doubled','one','twenty-one','hundred',' and ','rose ','fell ','.',',','\n','1.','10-K','FY2025','2025','2025-12-31','top 5','[f:',']','(',')','per cent','shares']+['[f:%s]'%k for k in keys]
for i in range(40000):
    s=''.join(r.choice(tok) for _ in range(r.randint(1,14)))
    try: h.update(repr(validate(s,f,tickers=('ABC2',))).encode())
    except Exception as e: errs.setdefault(repr(e)[:70],s)
digest=h.hexdigest()
if len(sys.argv)>1: print(digest); sys.exit()
other=subprocess.run([sys.executable,__file__,'child'],env={**os.environ,'PYTHONHASHSEED':'1' if os.environ.get('PYTHONHASHSEED')!='1' else '2'},capture_output=True,text=True).stdout.strip()
mutated=snap!=dict(f)
print('errors',errs,'mutated',mutated,'deterministic',digest==other)
sys.exit(bool(errs or mutated or digest!=other))
