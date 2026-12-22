from lib import *
from collections import Counter,defaultdict
R=[json.loads(l) for l in open(HERE+(sys.argv[1] if len(sys.argv)>1 else 'trial.jsonl'))]
print(len(R),Counter((r['arm'],r['sym']) for r in R))
for arm in('typed','placeholder'):
    rs=[r for r in R if r['arm']==arm]; print('\n#####',arm)
    err=[a for r in rs for a in r['attempts'] if 'error' in a]; print('errors',len(err),[a['error'] for a in err])
    by=defaultdict(lambda:[0,0,0])
    for r in rs:
        a=r['attempts']; by[r['sym']][0]+=1; by[r['sym']][1]+=(not a[0].get('problems',1)); by[r['sym']][2]+=(not a[-1].get('problems',1))
    print('sym n first after-retry',dict(by),'TOTAL',[sum(v[i] for v in by.values()) for i in range(3)])
    for k in(0,1):
        c=Counter(); reps=Counter()
        for r in rs:
            if len(r['attempts'])>k and 'problems' in r['attempts'][k]:
                ps=r['attempts'][k]['problems']; c.update(p[0] for p in ps); reps.update({p[0] for p in ps})
        print('attempt',k+1,'claims',dict(c),'| reports',dict(reps))
    s=sorted(a['sec'] for r in rs for a in r['attempts']); t=[a['usage']['completion_tokens'] for r in rs for a in r['attempts'] if 'usage' in a]
    print('sec min/med/max',s[0],s[len(s)//2],s[-1],'over180',sum(x>180 for x in s),'of',len(s),'tokens',min(t),max(t),'finish',Counter(a.get('finish') for r in rs for a in r['attempts']))
    print('distinct first texts',len({r['attempts'][0].get('text') for r in rs}),'P1 hits',[ (r['sym'],r['run'],a['p1']) for r in rs for a in r['attempts'] if a.get('p1')])
    fig=[len((PH if arm=='placeholder' else C._CITE).findall(r['attempts'][-1].get('text',''))) for r in rs]; print('citations per final report',min(fig),max(fig),sum(fig)/len(fig))
    if arm=='typed':
        ok=n=ok1=0
        for r in rs:
            for j,a in enumerate(r['attempts']):
                if 'text' in a:
                    z=check_typed(a['text'],FIELDS[r['sym']],True); extra=[x for x in z if 'A-9' in x[0]]
                    if extra: print('A-9 extra',r['sym'],r['run'],j+1,extra)
print('\nPROBLEM LIST')
for r in sorted(R,key=lambda r:(r['arm'],r['sym'],r['run'])): print(r['arm'],r['sym'],r['run'],[[ (p[0][:28],p[1]) for p in a.get('problems',[])] for a in r['attempts']])
