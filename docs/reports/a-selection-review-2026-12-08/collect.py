import sys, json, sqlite3
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/'markets/a')]
from feeds.cn import from_sina
from replay import fetch
out=ROOT/'.cache/a-selection-review-2026-12-08'
out.mkdir(parents=True,exist_ok=True)
c=sqlite3.connect(f'file:{ROOT}/markets/us/dashboard/cache/a-share-paper.sqlite3?mode=ro',uri=True)
archives=[json.loads(r[0]) for r in c.execute('select body from a_paper_candidate_archive order by signal_date,generated_at')]
state=json.loads(c.execute('select body from a_paper_state').fetchone()[0])
# Last archived revision per day, not a historical rescreen.
days={a['signal_date']:a for a in archives}
codes=sorted({r['code'] for a in days.values() for r in a['strategy_candidates']})
data={}
def one(code):
    result={}
    for k,fn in [('daily',lambda:from_sina(code,80)[0]),('minute',lambda:fetch(code)[2])]:
        try: result[k]=fn()
        except Exception as e:result[k+'_error']=str(e)
    return result
with ThreadPoolExecutor(max_workers=8) as p:
    jobs={p.submit(one,code):code for code in codes}
    for f in as_completed(jobs):
        data[jobs[f]]=f.result()
        if len(data)%20==0:print(len(data),len(codes),flush=True)
(out/'sample.json').write_text(json.dumps(dict(archives=archives,account={k:state[k] for k in ('trades','positions','cash','realized_pnl','config','fees')},data=data),ensure_ascii=False))
print('DONE',len(data))
