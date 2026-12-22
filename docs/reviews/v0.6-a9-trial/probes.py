from lib import *
import probes_typed as p3
def conv(s):
    s=ex=p3.ex(s); out=[]; norm=s.translate(C._TYPOGRAPHY); masked=C._CITE.sub(C._mask,norm); last=0
    cl=list(C._NUMBER.finditer(masked)); res=s; cuts=[]
    for m in C._CITE.finditer(norm):
        own=[c for c in cl if c.end()<=m.start() and re.fullmatch(r'[\s*]*(?:[A-Z]{3})?[\s*]*',masked[c.end():m.start()])]
        if own:
            c=own[-1]; a=c.start()+len(c['account'] or '')
            pre=c['prefix'] or ''
            if '$' in pre: pre=pre  # keep nothing: "$" is part of the figure the renderer writes
            sign=re.sub(r'\$','',pre); start=c.start()+(len(c['account'] or ''))+len(pre)
            tail=masked[c.end():m.start()]; acc='(' if c['account'] else ''
            cuts.append((c.start(),m.end(),acc+sign+'{f:'+m[1]+'}'+(')' if c['account'] else '')+(' '+tail.strip() if tail.strip(' *') else '')))
        else: cuts.append((m.start(),m.end(),'{f:'+m[1]+'}'))
    for a,b,r in reversed(cuts): res=res[:a]+r+res[b:]
    return res
if __name__=='__main__':
    for g,(t,s) in p3.W:
        typed=not validate(p3.ex(s),FIELDS[t])['untraceable']; c=conv(s); r=check(c,FIELDS[t])
        print(f"{g}|{'typed-passes' if typed else 'typed-caught'}|{'REJECT '+r[0][0] if r else 'accept'}|{c!r}|{'' if r else render(c,FIELDS[t])!r}")
