import gzip,json,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/'markets/a')]
from feeds.cn import from_sina
from replay import fetch
out=ROOT/'.cache/a-selection-review-2026-12-08'
s=json.loads((out/'sample.json').read_text())
old=json.load(gzip.open(ROOT/'.cache/a-candidate-continuity-2026-11-30/input.json.gz','rt'))
s['earlier_sources']={day:ref for day,(ref,a) in old['snapshots'].items()}
s['archives']=[a for _,a in old['snapshots'].values()]+s['archives']
s['earlier_calendar']=old['days']
codes={r['code'] for a in s['archives'] for r in a['strategy_candidates']}
codes|={r['code'] for _,a in old['snapshots'].values() for r in a['watch_pool'] if r.get('confirmed_rules') and (r.get('trade_plan') or {}).get('plan_ready') and a.get('market_pass') is False}
def one(code):
    result={}
    for k,fn in [('daily',lambda:from_sina(code,80)[0]),('minute',lambda:fetch(code)[2])]:
        try:result[k]=fn()
        except Exception as e:result[k+'_error']=str(e)
    return result
with ThreadPoolExecutor(max_workers=6) as p:
    jobs={p.submit(one,c):c for c in codes-s['data'].keys()}
    for f in as_completed(jobs):s['data'][jobs[f]]=f.result()
print('expanded',len(s['data']), 'earlier dates',list(s['earlier_sources']))
with gzip.open(out/'sample.json.gz','wt') as f:json.dump(s,f,ensure_ascii=False)
