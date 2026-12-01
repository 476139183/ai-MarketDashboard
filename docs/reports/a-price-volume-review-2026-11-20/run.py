"""Fixed price-volume ablations; historical prefixes only, no account mutation."""
import ast,csv,gzip,json,sys
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];OUT=Path(__file__).parent
source=ROOT/'.cache/a-month-entry-study-2026-11-20';sample=json.load(gzip.open(source/'sample.json.gz','rt'))
meta={s['code']:s for s in sample['stocks']};bars={c:{b['date']:b for b in rs} for c,rs in sample['histories'].items()};cal=[b['date'] for b in sample['benchmark']];ci={d:i for i,d in enumerate(cal)}
all_events=json.loads((source/'v3-results.json').read_text())['events']
asof=json.loads((ROOT/'docs/reports/a-asof-replay-2026-10-20/results.json').read_text())
keys={r['code'] for r in asof['reviews'] if r['opening_proxy_reason']=='开盘价格代理符合区间'}
frozen=[e for e in all_events if e['signal_date']=='2026-10-20' and e['code'] in keys]
assert len(frozen)==asof['next_open_in_zone']
def features(code,day):
 rs=[b for b in sample['histories'][code] if b['date']<=day];last,previous=rs[-2:];mean20=sum(b['volume'] for b in rs[-21:-1])/20
 up=sum(rs[i]['volume'] for i in range(len(rs)-5,len(rs)) if rs[i]['close']>rs[i-1]['close']);down=sum(rs[i]['volume'] for i in range(len(rs)-5,len(rs)) if rs[i]['close']<rs[i-1]['close'])
 return dict(price_change_pct=(previous['close']/last['close']-1)*100,volume_vs_previous=previous['volume']/last['volume'],volume_vs_prior20=previous['volume']/mean20,volume_mean5_vs_previous5=sum(b['volume'] for b in rs[-5:])/sum(b['volume'] for b in rs[-10:-5]),return5_pct=(previous['close']/rs[-6]['close']-1)*100,up_down_volume5_ratio=up/down if down else None,up_volume5=up,down_volume5=down)
cache={}
def passes(e,profile):
 key=(e['code'],e['signal_date'])
 if key not in cache:cache[key]=features(*key)
 f=cache[key]
 day=(f['price_change_pct']>0 and f['volume_vs_previous']>1 and f['volume_vs_prior20']>=1.2)
 multi=(f['price_change_pct']>0 and f['return5_pct']>0 and f['volume_mean5_vs_previous5']>=1.1 and f['up_volume5']>0 and f['up_volume5']>=f['down_volume5']*1.2 and f['volume_vs_prior20']>=1)
 return profile=='baseline' or profile=='day_price_volume' and day or profile=='multi_day_price_volume' and multi or profile=='both' and day and multi
engine=ROOT/'docs/reports/a-month-trends-2026-11-20/portfolio.py';tree=ast.parse(engine.read_text());functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('fee','limit','run')]
results={}
for label,events in [('frozen_2026_10_20',frozen),('rolling_month',all_events)]:
 results[label]={}
 for profile in ['baseline','day_price_volume','multi_day_price_volume','both']:
  filtered=[e for e in events if passes(e,profile)]
  env=dict(sample=dict(sample,start='2026-10-20',end='2026-11-19'),data=dict(events=filtered),meta=meta,bars=bars,cal=cal,ci=ci,Counter=Counter,defaultdict=defaultdict)
  exec(compile(ast.Module(body=functions,type_ignores=[]),str(engine),'exec'),env);r=env['run']()
  trend_codes={r['code'] for r in json.loads((source/'v3-results.json').read_text())['records'] if r['is_trend']}
  covered={e['code'] for e in filtered if e['code'] in trend_codes}
  results[label][profile]=dict(trend_coverage=len(covered),trend_denominator=len(trend_codes),eligible_events=len(filtered),unique_stocks=len({e['code'] for e in filtered}),portfolio=r)
  print(label,profile,'events',len(filtered),'return',round(r['return_pct'],5),'closed',r['closed_trades'],'wins',r['winning_trades'],'open',len(r['open_positions']),'picked',[(t['code'],t['name']) for t in r['trades']+r['open_positions']],flush=True)
assert abs(results['frozen_2026_10_20']['baseline']['portfolio']['return_pct']-asof['portfolio']['return_pct'])<1e-9
assert abs(results['rolling_month']['baseline']['portfolio']['return_pct']+1.55091)<1e-8
cases=[]
for r in asof['reviews']:
 f=features(r['code'],'2026-10-20');e=dict(code=r['code'],signal_date='2026-10-20')
 cases.append(dict(code=r['code'],name=r['name'],rank=r['rank'],original_portfolio_picked=r['portfolio_picked'],**f,day_pass=passes(e,'day_price_volume'),multi_pass=passes(e,'multi_day_price_volume'),original_net_pnl=r['independent_net_pnl']))
# Full cutoff test for the feature calculations used in every accepted original event.
for code,day in list(cache):
 rs=sample['histories'][code];before=features(code,day);sample['histories'][code]=[b for b in rs if b['date']<=day]
 assert before==features(code,day)
 sample['histories'][code]=rs
payload=dict(profiles={'baseline':'原模型','day_price_volume':'当日收盘上涨，量高于前日，且>=此前20日均量1.2倍','multi_day_price_volume':'当日及5日价格上涨，5日均量>=前5日1.1倍，上涨日量>=下跌日量1.2倍，当前量>=此前20日均量','both':'同时满足单日和多日条件'},results=results,cases=cases,feature_prefix_invariance_passed=True,limitations=['只在已有研究入场事件内增加过滤，不能据此评价所有量价策略。','所有条件为本次固定探索对照；同月已反复分析，不是样本外验证。','保持原入场区间、排序、风险预算和退出方式；过滤后实际持仓可能变化。','成交仍为日线近似，未验证真实盘口；不修改自动账户。'])
(OUT/'results.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
with (OUT/'candidate-volume-check.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(cases[0]));w.writeheader();w.writerows(cases)
