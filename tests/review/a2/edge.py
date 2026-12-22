"""Text edge cases. want: 1 accept, 0 reject, None undecided (printed only).

FINDINGS are expectations from the A2 review that §3.2 does not state."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from stocklens.citations import validate
def f(v,k,u=None,s=None,a='2025-12-31'):
    d=dict(value=v,kind=k,unit=u,as_of=a,source='t'); 
    if s: d['scale']=s
    return d
F={'neg':f(-83294000.0,'money','USD'),'pos':f(83294000.0,'money','USD'),'rev':f(1200000000.0,'money','USD'),'om':f(-12.7199,'pct',s='percentage_points'),
'g':f(15.0598,'pct',s='percentage_points'),'five':f(0.05,'pct',s='fraction'),'pe':f(36.720478,'ratio'),'yld':f(0.3157,'pct',s='percentage_points'),
'cap':f(1234567.0,'money','USD'),'zero':f(0.0,'money','USD'),'debt':f(80111000000.0,'money','USD'),'d':f('2025-12-31','date'),'n':f(2025,'count'),'half':f(0.5,'ratio'),'c12':f(12,'count'),'g21':f(21.0,'pct',s='percentage_points')}
C=[ # text, want (1 accept)
('Unicode minus','Margin was −12.7% [f:om].',1),('Unicode minus $','Income was −$83.3 million [f:neg].',1),('$ then minus','Income was $−83.3 million [f:neg].',1),
('Unicode minus vs positive','Income was −$83.3 million [f:pos].',0),
('en dash as minus, neg','Income was –$83.3 million [f:neg].',1),('en dash as minus, POS','Income was –$83.3 million [f:pos].',0),
('em dash as minus, POS','Income was —$83.3 million [f:pos].',None),('NB hyphen minus, neg','Margin was \u201112.7% [f:om].',1),('NB hyphen minus, POS','Growth was \u201115.1% [f:g].',0),
('small/fullwidth hyphen POS','Growth was \uff0d15.1% [f:g].',0),
('NBSP before million','Income was $83.3\u00a0million [f:pos].',1),('NNBSP before million','Income was $83.3\u202fmillion [f:pos].',1),('thin space before %','Growth was 15.1\u2009% [f:g].',1),
('NBSP before cite','Growth was 15.1%\u00a0[f:g].',1),('NBSP grouping','Value was $1\u00a0234\u00a0567 [f:cap].',0),('thin grouping','Value was $1\u2009234\u2009567 [f:cap].',0),
('NBSP in S&P 500','It trails the S&P\u00a0500.',1),('NBSP Form 4','See Form\u00a04.',1),('NB hyphen 10-K','See the 10\u2011K.',1),('en dash 10-K','See the 10–K.',None),('10-Ks plural','Recent 10-Ks agree.',1),('10-K/A','See the 10-K/A.',1),('Form 4s','Several Form 4s were filed.',1),
('NB hyphen word','There were twenty\u2011one [f:c12].',0),
('em dash after','Growth was 15.1% [f:g]—a record.',1),('em dash before','Growth—15.1% [f:g]—was strong.',1),
('en range same field','P/E was 36.7–36.7x [f:pe].',1),('hyphen range','P/E was 36.7-36.7x [f:pe].',0),
('fullwidth digits','Growth was １５.１% [f:g].',1),('fullwidth wrong','Growth was １６.１% [f:g].',0),('fullwidth %','Growth was 15.1％ [f:g].',1),('fullwidth point','Growth was １５．１% [f:g].',1),('Arabic digits','Growth was ١٥.١% [f:g].',1),
('superscript','P/E was 36.7² [f:pe].',0),
('USD 1.2B','Revenue was USD 1.2B [f:rev].',1),('US$','Revenue was US$1.2B [f:rev].',1),('1.2bn','Revenue was $1.2bn [f:rev].',1),('EUR on USD','Revenue was EUR 1.2B [f:rev].',0),('GBP sym','Revenue was £1.2B [f:rev].',0),('C$','Revenue was C$1.2B [f:rev].',0),('1.2B USD','Revenue was 1.2B USD [f:rev].',None),
('paren neg','Income was (83.3) million [f:neg].',1),('paren neg $','Income was $(83.3 million) [f:neg].',1),('paren POS','Income was ($83.3 million [f:pos]).',1),('acct paren POS, cite outside','Income was ($83.3 million) [f:pos].',0),('acct paren neg','Income was ($83.3M) [f:neg].',1),
('trail comma','Growth of 15.1% [f:g], strong.',1),('punct before cite','Growth was 15.1%. [f:g]',0),('trail .','Growth was 15.1% [f:g].',1),('bold','Growth was **15.1%** [f:g].',1),('bold wraps cite','Growth was **15.1% [f:g]**.',1),
('leading dot ok','Yield is .32% [f:yld].',1),('leading dot WRONG','Growth is .05% [f:five].',0),('leading dot WRONG2','P/E is .12 [f:c12].',0),('trail digits glued','P/E v36.7 [f:pe].',None),
('cite digits exempt','Growth was strong [f:g] in 2025.',1),('prose in cite','Good [f:profits rose 900% to $5 trillion].',0),('spaces in cite','Growth was 15.1% [f: g ].',0),('uppercase F','Growth was 15.1% [F:g].',0),('unclosed','Growth was 15.1% [f:g',0),('double cite','Growth was 15.1% [f:nope][f:g].',0),('unattached unknown cite','Growth was strong [f:nope].',0),
('mid-2025','Since mid-2025 [f:d] sales were flat.',None),('mid-2025 b','Growth was 15.1% [f:g] since mid-2025.',1),('2025-2025 hy','Growth was 15.1% [f:g] in 2025-2025.',1),('2025/','Growth was 15.1% [f:g] in H1/2025.',1),("December 31, 2025",'Growth was 15.1% [f:g] at December 31, 2025.',1),('first half','Growth was 15.1% [f:g] in the first half.',1),('year+dash','In 2025 – 15.1% [f:g] growth.',1),
('year as figure','Headcount was 2025 with growth of 15.1% [f:g].',None),('$2025','Paid $2025 vs growth of 15.1% [f:g].',0),
('list','1. Growth was 15.1% [f:g].',1),('wrapped line list','Growth was 15.1% [f:g] and staff was\n500. Next.',0),
('zero word','Debt was zero [f:debt].',0),('zero uncited','The company has zero debt.',0),('quadrupled','Sales quadrupled.',0),('dozen','A dozen plants closed.',0),('tenfold','Sales rose tenfold.',0),('two-thirds','Two-thirds of sales.',0),
('T-bills','It holds 12 [f:c12] T-bills.',1),('12 T-bills','It holds 12 T-bills.',0),
('yoy window','Sales fell year-over-year by 12.7% [f:om].',None),('non-negative','A non-negative 15.1% [f:g] print.',None),('loss after','Up 15.1% [f:g] despite losses.',1),('percentage points','Margin was 15.1 percentage points [f:g].',1),
# A-2026-12-21-6
('fell to a level','Income fell to $83.3 million [f:pos].',1),('down from a level','Income is down from $83.3 million [f:pos].',1),('rose to, unsigned vs neg','Income rose to $83.3 million [f:neg].',0),('fell by, POS','Sales fell by 15.1% [f:g].',0),
('burned','It burned $83.3 million [f:neg].',1),('burn rose to','Cash burn rose to $83.3 million [f:neg].',1),('burned POS','It burned $83.3 million [f:pos].',0),('outflow','An outflow of $83.3 million [f:neg].',1),('shortfall','A shortfall of $83.3 million [f:neg].',1),('net sellers','Net sellers of $83.3 million [f:neg].',1),
('mn','Income was $83.3mn [f:pos].',1),('mn wrong','Income was $83.3bn [f:pos].',0),('italic','Growth was *15.1%* [f:g].',1),('bold wrong','Growth was **16.1%** [f:g].',0),
('pp','Margin was 15.1 pp [f:g].',1),('pp on fraction','Growth was 5 pp [f:five].',0),('pp on ratio','P/E was 36.7 pp [f:pe].',0),
('date other day','Growth was 15.1% [f:g] at December 30, 2025.',0),('date uncited','Filed December 31, 2025.',0),('ISO date matching','Growth was 15.1% [f:g] at 2025-12-31.',1),
('out of 100','Score is 12 [f:c12] out of 100.',1),('out of 100, X uncited','Score is 12 out of 100.',0),('100 alone','It has 100 sites.',0),
('company-v1','The company-v1 score is 12 [f:c12].',1),('company-v1 figure','The company-v1 score is 13 [f:c12].',0),('H1','Growth was 15.1% [f:g] in H1.',1),
('zero true','Debt was zero [f:zero].',1),('dozen true','A dozen [f:c12] plants closed.',1),('dozen wrong','A dozen [f:n] plants closed.',0),('empty cite','Growth was strong [f:].',0),
# A-2026-12-21-7
('NB hyphen word true','A twenty\u2011one percent [f:g21] rise.',1),('ordinary grouping','Value was $1 234 567 [f:cap].',0),('NBSP top N','The top\u00a010 gained.',1),('thin space out of 100','Score is 12 [f:c12] out\u2009of\u2009100.',1),('NBSP level','Income fell\u00a0to $83.3 million [f:pos].',1),
('fell sharply to','Income fell sharply to $83.3 million [f:pos].',1),('down slightly from','Income is down slightly from $83.3 million [f:pos].',1),('rose sharply to, unsigned vs neg','Income rose sharply to $83.3 million [f:neg].',0),('fell sharply to, unsigned vs neg','Income fell sharply to $83.3 million [f:neg].',0),('fell sharply by, POS','Sales fell sharply by 15.1% [f:g].',0),('non -ly word between','Income fell back to $83.3 million [f:pos].',0),
]
FINDINGS={'fullwidth point','wrapped line list'}
if __name__=='__main__':
    assert FINDINGS<={n for n,_,_ in C}
    bad=dict(contract=0,finding=0)
    for n,t,w in C:
        r=validate(t,F); ok=not r['untraceable']; miss=w is not None and ok!=bool(w)
        group='finding' if n in FINDINGS else 'contract'; bad[group]+=miss
        if miss or w is None: print('%-10s %-26s %s, want %s %s'%(group.upper() if miss else '-',n,'accept' if ok else 'reject',{1:'accept',0:'reject',None:'undecided'}[w],r['untraceable']))
    print(f'{len(C)} cases; mismatches: {bad}')
    sys.exit(any(bad.values()))
