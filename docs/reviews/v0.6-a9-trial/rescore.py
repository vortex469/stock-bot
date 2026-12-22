from lib import *
R=[json.loads(l) for l in open(HERE+(sys.argv[1] if len(sys.argv)>1 else 'trial.jsonl'))]
def lenient(x):
    # let a citation later in the same clause support the figure just before it
    n=x; 
    for _ in range(40):
        masked=C._CITE.sub(C._mask,n.translate(C._TYPOGRAPHY)); cl=[c for c in C._NUMBER.finditer(masked) if c[0].lower()!='one']; done=True
        for m in C._CITE.finditer(n):
            own=[c for c in cl if c.end()<=m.start() and not re.search(r'[.;:\n](?!\d)|\0',masked[c.end():m.start()])]
            own=[c for c in own if not re.fullmatch(r'\(?\d{4}\)?',c[0])]
            if own and masked[own[-1].end():m.start()].strip(' '):
                c=own[-1]; n=n[:c.end()]+' '+m[0]+n[c.end():m.start()].rstrip()+n[m.end():]; done=False; break
        if done: break
    return n
res={0:0,1:0}
for r in R:
    if r['arm']!='typed': continue
    f=not check_typed(lenient(r['attempts'][0]['text']),FIELDS[r['sym']]); l=f or not check_typed(lenient(r['attempts'][-1]['text']),FIELDS[r['sym']]); res[0]+=f; res[1]+=l
print('typed, citation may come later in the clause: first',res[0],'after retry',res[1],'of 20')
a=b=0
fix=lambda t,x: re.sub(r'\{([^{}:]+)\}',lambda m:'{f:'+m[1]+'}' if m[1] in FIELDS[t] else m[0],x)
for r in R:
    if r['arm']=='placeholder':
        f=not check(fix(r['sym'],r['attempts'][0]['text']),FIELDS[r['sym']]); l=f or not check(fix(r['sym'],r['attempts'][-1]['text']),FIELDS[r['sym']]); a+=f;b+=l
        if not l: print(r['sym'],r['run'],check(fix(r['sym'],r['attempts'][-1]['text']),FIELDS[r['sym']]))
print('placeholder, {path} without f: also read: first',a,'after retry',b)
