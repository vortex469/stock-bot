from lib import *
n=bad=0
for t,F in FIELDS.items():
    for p,f in F.items():
        if f['kind'] in('text','date'): continue
        n+=1; s=f"Item: {show(f)} [f:{p}]"
        if validate(s,F)['untraceable'] : bad+=1; print('renderer/validator disagree',s,f['value']) if bad<8 else 0
print('rendered fields',n,'disagree',bad)
