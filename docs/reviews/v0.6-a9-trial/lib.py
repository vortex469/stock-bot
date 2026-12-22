"""Scratch trial: typed+cited vs placeholder. Not repo code."""
import sys,re,json
from pathlib import Path
HERE=str(Path(__file__).resolve().parent)+'/'; ROOT=str(Path(__file__).resolve().parents[3])+'/'
sys.path[:0]=[ROOT,ROOT+'tests']
from fractions import Fraction
from stocklens import citations as C
from stocklens.citations import package_fields, validate
PKG={t:json.load(open(ROOT+f'tests/fixtures/packages/public/{t}.json')) for t in 'AAPL LUNR SCHD YMAX'.split()}
FIELDS={t:package_fields(p) for t,p in PKG.items()}
# ---------- renderer
def show(f):
    v=f['value']; k=f['kind']
    if k=='date':
        v=str(v)
        y,m,d=(v.split('T')[0].split('-')+['',''])[:3]
        return f"{C._MONTHS[int(m)-1].capitalize()} {int(d)}, {y}" if d else v
    s='−' if v<0 else ''; a=abs(v)
    def dec(x): # at least 2 significant digits, at most what is needed
        if x==0: return '0'
        n=1 if x>=10 else 2
        while round(x,n)==0 or (x<1 and len(f'{x:.{n}f}'.replace('.','').lstrip('0'))<2 and round(x,n)!=x): n+=1
        return f'{x:,.{n}f}'
    if k=='money':
        cur='$' if f['unit']=='USD' else f['unit']+' '
        for m,w in ((1e12,' trillion'),(1e9,' billion'),(1e6,' million')):
            if a>=m: x=a/m; return f"{s}{cur}{x:,.{2 if x<10 else 1}f}{w}"
        return f"{s}{cur}{a:,.2f}" if a>=1 else s+cur+dec(a)
    if k=='pct': return s+dec(a*100 if f['scale']=='fraction' else a)+'%'
    if k in('ratio','multiple'): return s+dec(a)+'x'
    n=f'{a:,.0f}' if float(a).is_integer() else dec(a)
    return s+n+(' shares' if f['unit']=='shares' else '')
# ---------- A-9 word forms
DOWN=set('''fall falls fell fallen falling decline declines declined declining decrease decreases decreased decreasing drop drops dropped
dropping dip dips dipped slide slides slid sliding slip slips slipped slipping sink sinks sank sunk sinking plunge plunges plunged plunging tumble tumbles
tumbled tumbling shrink shrinks shrank shrunk shrinking contracted contracting contraction slump slumps slumped lower down loss losses lose loses losing lost
negative deficit deficits burn burns burned burning outflow outflows shortfall shortfalls weakened reduced reduction'''.split())
UP=set('''rise rises rose risen rising grow grows grew grown growing increase increases increased increasing gain gains gained gaining climb climbs climbed
climbing jump jumps jumped jumping surge surges surged surging soar soars soared soaring expanded expanding expansion higher up advanced'''.split())
BREAK=re.compile(r'[,;:.!?\r\n|]|(?<![\w-])(?:and|but|or|while|versus|vs)(?![\w-])',re.I)
WORD=re.compile(r"[\w'’]+(?:-\w+)*")
def cues(before,after):
    hit=set()
    for ws,ok in ((WORD.findall(BREAK.split(before)[-1].lower())[-3:],1),(WORD.findall(BREAK.split(after,maxsplit=1)[0].lower())[:5],0)):
        for j,w in enumerate(ws[:3]):
            if w=='sellers' and j and ws[j-1]=='net': w='outflow'
            if '-' in w: w='' if w.startswith('non-') else w.rsplit('-',1)[1]
            nx=ws[j+1:]
            if nx and nx[0].endswith('ly'): nx=nx[1:]
            if not nx or nx[0] not in('to','from'): hit.add(w)
    return bool(hit&DOWN),bool(hit&UP)
def wrong_way(f,before,after):
    if f['kind'] in('date','text'): return False
    d,u=cues(before,after); v=f['value']
    return (d and u) or (d and v>0) or (u and v<0)
# ---------- quantities the current validator leaves out (A-9)
MORE=re.compile(r'''\b(?:(?:hundred|thousand|million|billion|trillion)s?|dozens?|trebl\w+|(?:single|double|triple)-digit|
(?:a|one|two|three)[ -](?:third|quarter|fifth|tenth)s?(?=\ of\b)|(?:one|two)[ -]thirds?|three[ -]quarters)\b''',re.I|re.X)
CUR=r'(?:dollars?|euros?|pounds?|sterling|yen|yuan|renminbi|francs?|rupees?|pesos?|reais|rubles?|won|kroner|krona|rand|baht|dirhams?|cents?|pence|usd|eur|gbp|jpy|cad|chf|aud|cny|inr|hkd|rs)'
MAGW=r'(?:hundred|thousand|million|billion|trillion|dozen|bn|mn|mm|tn|k|m|b|t)'
PCT=r'(?:percent(?:age)?|per[\s]+cent|pct|basis|bps?|pp|points?|x|times|fold|shares?)'
TOK='\ue000'
GAP=r'[\s"”’\'*_)(\[\]-]*'
AFTER=re.compile(rf'{GAP}(?:[A-Z]{{0,3}}[$€£¥₹₩₽]|[%×]|(?:{PCT}|{MAGW}|(?:\w+[ ]+)?{CUR})\b(?!&))',re.I)
AFTER2=re.compile(rf'{GAP},?\s*in\s+(?:\w+\s+)?{CUR}\b',re.I)
BEFORE=re.compile(rf'(?:[$€£¥₹₩₽]\s*|(?<![\w&]){CUR}\.?:?\s+|\bminus\s+|(?<!{TOK})[-+−－‐‑‒﹣]|[−]\s*|(?:^|[\s$(\[|{{:≈~=“"/])[–—―]|&minus;|[A-Za-z0-9])["“(*_]*$',re.I)
PH=re.compile(r'\{f:([^{}\[\]\r\n]+)\}')
def check(text,fields):
    """Placeholder rules. Returns [(reason, written, path)]."""
    bad=[]; paths=PH.findall(text); known=[]
    body=PH.sub(TOK,text)
    if re.search(r'[{}]|\[f:',body): bad.append(('malformed placeholder',re.search(r'.{0,25}(?:[{}]|\[f:).{0,25}',body)[0],None))
    body=re.sub(r'[{}]',' ',body)
    pos=[m.start() for m in re.finditer(TOK,body)]
    per=set()
    for p in paths:
        f=fields.get(p)
        if f is None: bad.append(('unknown path',p,p))
        elif f['kind']=='text': bad.append(('text field used as figure',p,p))
        else:
            for part in (*p.split('.'),f.get('as_of')):
                if part and C._PERIOD.fullmatch(str(part).split('T')[0]): per.add(str(part).split('T')[0])
    norm=body.translate(C._TYPOGRAPHY); plain,_=C._plain_text(norm)
    claims=C._claims(plain,(),fields,norm); years={p[:4] for p in per}
    for c in claims:
        if c['value'] in years and c[0].strip('()')==c['value'] and not C._currency(c): continue
        if c['date'] and len(C._date(c))==10 and C._date(c) in per: continue
        if c[0]=='100' and re.search(TOK+r'\s+out\s+of\s+$',plain[:c.start()]): continue
        bad.append(('typed figure or number word',c[0],None))
    spans=[c.span() for c in claims]
    for m in MORE.finditer(plain):
        if not any(a<=m.start()<b or a<m.end()<=b for a,b in spans) : bad.append(('typed figure or number word',m[0],None))
    at=[m.start() for m in re.finditer(TOK,plain)]
    for i,(q,p) in enumerate(zip(at,paths)):
        f=fields.get(p)
        a,b=AFTER.match(plain,q+1) or AFTER2.match(plain,q+1),BEFORE.search(plain[max(0,q-30):q])
        if a: bad.append(('unit/magnitude/currency next to placeholder',a[0].strip(),p))
        if b: bad.append(('sign/unit/letter before placeholder',b[0].strip(),p))
        if f and f['kind']!='text':
            lo=max([0]+[x+1 for x in at if x<q]+[e for s,e in spans if e<=q]); hi=min([len(plain)]+[x for x in at if x>q]+[s for s,e in spans if s>q])
            if wrong_way(f,plain[lo:q],plain[q+1:hi]): bad.append(('direction word contradicts sign',show(f),p))
    return bad
def render(text,fields): return PH.sub(lambda m:f"{show(fields[m[1]])} [{m[1]}]" if m[1] in fields and fields[m[1]]['kind']!='text' else m[0],text)
def check_typed(text,fields,forms=False):
    """Current validator, with reasons; forms=True adds the A-9 direction forms and quantities."""
    r=validate(text,fields); bad=[]
    for v in r['untraceable']:
        p,w=v['path'],v['written']
        why=('bad citation marker' if not w else 'figure without citation' if p is None else 'unknown path' if p not in fields else 'value, unit or sign does not match field')
        if p in fields and w and re.search(r'\d',w):
            m=[x for x in C._NUMBER.finditer(w.translate(C._TYPOGRAPHY))]
            if len(m)==1 and not re.search(r'[-−–]',w) and fields[p]['kind'] not in('text','date'):
                neutral=validate(f'Item: {w} [f:{p}]',fields)['untraceable']; flipped=validate(f'Item: -{w} [f:{p}]',fields)['untraceable']
                if not neutral: why='direction word or unit after citation'
                elif not flipped: why='sign missing'
        bad.append((why,w,p))
    if forms:
        body=C._CITE.sub(lambda m:TOK,text); paths=C._CITE.findall(text)
        plain,_=C._plain_text(body.translate(C._TYPOGRAPHY)); at=[m.start() for m in re.finditer(TOK,plain)]
        flagged={b[2] for b in bad}
        num=[m.span() for m in C._NUMBER.finditer(plain)]
        for q,p in zip(at,paths):
            f=fields.get(p); own=[s for s in num if s[1]<=q and plain[s[1]:q].strip()=='']
            if not f or not own or p in flagged: continue
            s,e=own[-1]; lo=max([0]+[b for a,b in num if b<=s]+[x+1 for x in at if x<s]); hi=min([len(plain)]+[a for a,b in num if a>q]+[x for x in at if x>q])
            if wrong_way(f,plain[lo:s],plain[q+1:hi]): bad.append(('direction word (A-9 forms)',plain[s:e],p))
        for m in MORE.finditer(re.sub(TOK,' ',plain)):
            if not any(a<=m.start()<b or a<m.end()<=b for a,b in num): bad.append(('number word (A-9)',m[0],None))
    return bad
