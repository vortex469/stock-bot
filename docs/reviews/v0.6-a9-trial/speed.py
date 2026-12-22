import time,threading
import lib
from stocklens import llm
from stocklens.web import analyst
cfg=analyst.strata_config(); post=llm._post; loc=threading.local()
def wrapped(ep,payload,t,key):
    payload={**payload,**loc.extra}; b=post(ep,payload,t,key); loc.body=b; return b
llm._post=wrapped
Q='Write about 90 words on how P/E ratios work.'
def one(tag,extra,q=Q):
    loc.extra=extra; t=time.time()
    try:
        llm.chat(cfg,[dict(role='user',content=q)],110); u=loc.body['usage']; d=time.time()-t
        print(tag,'%.1fs'%d,u['completion_tokens'],'tok, reasoning',u.get('completion_tokens_details'),'%.1f tok/s'%(u['completion_tokens']/d),flush=True)
    except llm.LLMError as e: print(tag,'ERR',e,'%.1fs'%(time.time()-t),flush=True)
off=dict(chat_template_kwargs=dict(enable_thinking=False))
one('off',off)
for n in (2,4):
    t=time.time(); th=[threading.Thread(target=one,args=('x%d'%n,off)) for _ in range(n)]; [x.start() for x in th]; [x.join() for x in th]; print('batch',n,'%.1fs'%(time.time()-t))
