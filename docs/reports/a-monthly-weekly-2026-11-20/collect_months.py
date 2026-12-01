import json,sys,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.request import Request,urlopen
from urllib.parse import urlencode
sys.path[:0]=['markets/a','.']
from strategy import classify
u=json.load(open(Path(__file__).with_name('historical-universe.json')));stocks=u['stocks'];root=Path('.cache/a-monthly-weekly-2026-11-20');cache=root/'months';cache.mkdir(parents=True,exist_ok=True)
failures={};ready={}
def one(s):
 p=cache/(s['code']+'.json')
 if p.exists():return json.loads(p.read_text())
 symbol,_=classify(s['code']);url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'+urlencode({'param':symbol+',month,,,36,'})
 with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=10) as r:x=json.load(r)
 raw=x.get('data',{}).get(symbol,{}).get('month')
 if x.get('code')!=0 or not raw:raise ValueError('缺少腾讯未复权月线，不使用复权或其他周期冒充')
 rows=[dict(date=b[0],open=float(b[1]),close=float(b[2]),high=float(b[3]),low=float(b[4]),volume=float(b[5])*100) for b in raw]
 p.write_text(json.dumps(rows,ensure_ascii=False));return rows
for attempt in range(2):
 todo=[s for s in stocks if s['code'] not in ready]
 if not todo:break
 with ThreadPoolExecutor(max_workers=8 if attempt==0 else 3) as pool:
  jobs={pool.submit(one,s):s for s in todo}
  for i,f in enumerate(as_completed(jobs),1):
   s=jobs[f]
   try:ready[s['code']]=f.result();failures.pop(s['code'],None)
   except Exception as e:failures[s['code']]=str(e)[:160]
   if i%500==0 or i==len(jobs):print('monthly',attempt,i,'/',len(jobs),'ready',len(ready),'failed',len(failures),flush=True)
(root/'month-failures.json').write_text(json.dumps(failures,ensure_ascii=False,indent=2))
(root/'month-summary.json').write_text(json.dumps(dict(source='腾讯未复权month，成交量手转股',total=len(stocks),ready=len(ready),failures=failures),ensure_ascii=False,indent=2))
print('done',len(ready),'/',len(stocks),flush=True)
