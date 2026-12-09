import gzip,json,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.request import Request,urlopen
from urllib.parse import urlencode
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'markets/a'),str(ROOT/'markets/us/dashboard'),str(ROOT)]
from feeds.cn import exchange_prefix
import a_share_paper as P
OUT=ROOT/'.cache/a-pullback-optimize-2026-12-08'
OUT.mkdir(exist_ok=True)
s=json.load(gzip.open(ROOT/'.cache/a-selection-review-2026-12-08/sample.json.gz','rt'))
archives={a['signal_date']:a for a in sorted(s['archives'],key=lambda a:a['generated_at'])}
codes=sorted({r['code'] for a in archives.values() for k in ('strategy_candidates','renewed_candidates') for r in a.get(k,[]) or [] if 0<r['close']<60 and not P.paper_entry_exclusion(r['code'],r.get('name',''))})
def one(code):
    symbol=exchange_prefix(code)+code
    url='https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20x=/CN_MarketData.getKLineData?'+urlencode(dict(symbol=symbol,scale=5,ma='no',datalen=1023))
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=20) as f:text=f.read().decode()
    raw=json.loads(text[text.find('([')+1:text.rfind('])')+1])
    return [dict(time=r['day'][:16],**{k:float(r[k]) for k in ('open','high','low','close','volume')}) for r in raw if '2026-11-26'<=r['day'][:10]<='2026-12-08']
data={};errors={}
with ThreadPoolExecutor(max_workers=8) as p:
    jobs={p.submit(one,c):c for c in codes}
    for f in as_completed(jobs):
        c=jobs[f]
        try:data[c]=f.result()
        except Exception as exc:errors[c]=str(exc)
        if (len(data)+len(errors))%20==0:print(len(data),len(errors),len(codes),flush=True)
with gzip.open(OUT/'sample.json.gz','wt') as f:json.dump(dict(archives=archives,daily={c:s['data'][c]['daily'] for c in codes},minutes=data,errors=errors,config=s['account']['config']),f,ensure_ascii=False)
print('DONE',len(data),len(errors))
