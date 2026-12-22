from lib import *
arm,syms=sys.argv[1],sys.argv[2].split(',')  # show.py placeholder AAPL,SCHD [trial.jsonl]
R=[json.loads(l) for l in open(HERE+(sys.argv[3] if len(sys.argv)>3 else 'trial2.jsonl'))]
for r in sorted(R,key=lambda r:(r['sym'],r['run'])):
    a=r['attempts'][-1]
    if r['arm']!=arm or r['sym'] not in syms or a['problems']: continue
    F=FIELDS[r['sym']]; short=lambda p:'.'.join(p.split('.')[-2:])
    x=a['text']; x=PH.sub(lambda m:show(F[m[1]])+'⟨'+short(m[1])+'⟩',x) if arm=='placeholder' else C._CITE.sub(lambda m:'⟨'+short(m[1])+'⟩',x)
    print('\n###',arm,r['sym'],r['run'],'attempt',len(r['attempts'])); print(re.sub(r'\n+','\n',x))
