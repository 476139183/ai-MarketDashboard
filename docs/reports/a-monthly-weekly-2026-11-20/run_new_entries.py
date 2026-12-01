"""One fixed monthly-trend/daily-pullback hypothesis, frozen before outcomes."""
import ast,gzip,json,sys
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/'markets/a')]
import weekly_strategy as W
out=Path(__file__).parent;source=ROOT/'.cache/a-month-entry-study-2026-11-20';sample=json.load(gzip.open(source/'sample.json.gz','rt'))
eligible=json.load(open(out/'historical-universe.json'))['stocks'];meta={s['code']:s for s in eligible};cal=[b['date'] for b in sample['benchmark']];ci={d:i for i,d in enumerate(cal)}
cache=ROOT/'.cache/a-monthly-weekly-2026-11-20/months';months={p.stem:json.loads(p.read_text()) for p in cache.glob('*.json')}
monthly_cache={};events=[];stages=Counter();signal_count=0
for no,s in enumerate(eligible,1):
 rows=sample['histories'].get(s['code'],[])
 for i,b in enumerate(rows):
  day=b['date']
  if not '2026-10-20'<=day<'2026-11-19':continue
  if i<59 or [r['date'] for r in rows[i-59:i+1]]!=cal[ci[day]-59:ci[day]+1]:continue
  key=(s['code'],day[:7])
  if key not in monthly_cache:monthly_cache[key]=W.monthly_context(months.get(s['code'],[]),day,cal,rows)
  m=monthly_cache[key];plan=W.daily_week_setup(rows,m,day);stages[plan['state']]+=1
  if plan['state']!='candidate':continue
  signal_count+=1
  if i+1>=len(rows) or rows[i+1]['date']!=cal[ci[day]+1]:continue
  nxt=rows[i+1];limit=.2 if s['board'] in ('科创板','创业板') else .1;price=round(nxt['open']+.01,2)
  if nxt['volume']<=0 or nxt['high']==nxt['low'] or nxt['open']>=b['close']*(1+limit*.95) or nxt['open']<=b['close']*(1-limit*.95) or not plan['lower']<=price<=plan['upper']:continue
  events.append(dict(code=s['code'],name=s['name'],signal_date=day,entry_date=nxt['date'],entry_price=price,lower=plan['lower'],upper=plan['upper'],stop=plan['stop'],rule=plan['rule'],return20=(b['close']/rows[i-20]['close']-1)*100,turnover=sum(r['close']*r['volume'] for r in rows[i-19:i+1])/20,week=W.five_day_outcome(rows,day,cal),monthly=m))
 if no%1000==0:print('new_daily_setups',no,'/',len(eligible),flush=True)
# Reuse the already checked daily-close weekly model source, without running its report-writing body.
engine=ROOT/'docs/reports/a-month-trends-2026-11-20/portfolio.py';tree=ast.parse(engine.read_text());funcs=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('fee','limit','run')]
script=ast.parse((out/'run.py').read_text());assigns=[n for n in script.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='base' for t in n.targets)]
builder=dict(ast=ast,engine=engine,funcs=funcs)
exec(compile(ast.Module(body=assigns,type_ignores=[]),str(out/'run.py'),'exec'),builder);base=builder['base']
bars={c:{b['date']:b for b in rs} for c,rs in sample['histories'].items()};results={}
for mode,guard in [('fifth',False),('fifth',True),('first_profit',False),('first_profit',True)]:
 env=dict(sample=dict(sample,start='2026-10-20'),data=dict(events=events),meta=meta,bars=bars,cal=cal,ci=ci,Counter=Counter,defaultdict=defaultdict)
 exec(compile(ast.Module(body=[n for n in funcs if n.name in ('fee','limit')],type_ignores=[]),str(engine),'exec'),env);exec(base,env)
 r=env['run'](weekly_mode=mode,close_guard=guard);key=mode+(':daily_guard' if guard else '');results[key]=r
 pnl=sum(t['net_pnl'] for t in r['trades'])+sum((p['last_price']-p['entry_price'])*p['qty']-p['entry_fee'] for p in r['open_positions'])
 assert abs(100000+pnl-r['curve'][-1]['equity'])<.011
 print(key,'return',round(r['return_pct'],4),'dd',round(r['max_close_drawdown_pct'],4),'closed',r['closed_trades'],'wins',r['winning_trades'],flush=True)
complete=[e for e in events if e['week']['complete_5']];n=len(complete)
quality=dict(complete_5=n,fifth_close_positive_pct=sum(e['week']['fifth_close_net_pct']>0 for e in complete)/n*100 if n else None,ever_positive_sellable_close_pct=sum(e['week']['ever_profitable_close_after_t1'] for e in complete)/n*100 if n else None,fifth_close_mean_pct=sum(e['week']['fifth_close_net_pct'] for e in complete)/n if n else None)
payload=dict(version=W.VERSION,signal_start='2026-10-20',end='2026-11-19',historical_universe=len(eligible),setup_signals=signal_count,opening_events=len(events),stages=dict(stages),quality=quality,portfolios=results,events=events,execution_enabled=False)
(out/'new-entry-results.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False)+'\n');print('QUALITY',quality)
