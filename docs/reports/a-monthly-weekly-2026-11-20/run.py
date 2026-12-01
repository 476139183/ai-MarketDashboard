"""Align research to completed-month direction and daily five-session outcomes."""
import ast,csv,gzip,json,statistics,sys
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/'markets/a'),str(ROOT)]
import weekly_strategy as W
root=ROOT/'.cache/a-monthly-weekly-2026-11-20';source=ROOT/'.cache/a-month-entry-study-2026-11-20';out=Path(__file__).parent
sample=json.load(gzip.open(source/'sample.json.gz','rt'));cal=[b['date'] for b in sample['benchmark']];ci={d:i for i,d in enumerate(cal)}
data=json.loads((source/'v3-results.json').read_text());meta={s['code']:s for s in sample['stocks']};bars={c:{r['date']:r for r in rs} for c,rs in sample['histories'].items()}
months={p.stem:json.loads(p.read_text()) for p in (root/'months').glob('*.json')}
records=[];cache={}
for e in data['events']:
 code=e['code'];key=(code,e['signal_date'])
 if key not in cache:cache[key]=W.monthly_context(months.get(code,[]),e['signal_date'],cal,sample['histories'][code])
 m=cache[key];w=W.five_day_outcome(sample['histories'][code],e['signal_date'],cal)
 records.append(dict(**e,monthly=m,week=w))

def quality(rows):
 complete=[r for r in rows if r['week']['complete_5']]
 vals=[r['week']['fifth_close_net_pct'] for r in complete]
 available=[r['week']['first_daily_profit_next_open_net_pct'] for r in complete if r['week']['first_daily_profit_next_open_net_pct'] is not None]
 return dict(events=len(rows),complete_5=len(complete),month_states=dict(Counter(r['monthly']['state'] for r in rows)),fifth_close_positive_pct=sum(v>0 for v in vals)/len(vals)*100 if vals else None,fifth_close_mean_pct=statistics.mean(vals) if vals else None,ever_positive_close_pct=sum(r['week']['ever_profitable_close_after_t1'] for r in complete)/len(complete)*100 if complete else None,first_profit_exit_available=len(available),first_profit_exit_positive_pct=sum(v>0 for v in available)/len(available)*100 if available else None,first_profit_exit_mean_pct=statistics.mean(available) if available else None)

profiles={'daily_only':records,'monthly_up':[r for r in records if r['monthly']['state']=='up'],'monthly_up_or_recovering':[r for r in records if r['monthly']['state'] in ('up','recovering')]}
# Reuse the exact original entry, rank, quantity and fee model; modify only exit decisions.
engine=ROOT/'docs/reports/a-month-trends-2026-11-20/portfolio.py';tree=ast.parse(engine.read_text())
funcs=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('fee','limit','run')]
base=ast.get_source_segment(engine.read_text(),next(n for n in funcs if n.name=='run'))
base=base.replace('def run(stress=1,eligible_codes=None,exit_ma=10,stop_mode="structure",confirm_bars=1):','def run(stress=1,eligible_codes=None,exit_ma=10,stop_mode="structure",confirm_bars=1,weekly_mode="fifth",close_guard=False):')
base=base.replace("if b['open']<=p['stop']:raw=b['open'];reason='gap_stop'\n   elif p.get('ma_exit'):raw=b['open'];reason='ma'+str(exit_ma)+'_exit_next_open'\n   elif b['low']<=p['stop']:raw=p['stop'];reason='daily_stop_proxy'", "if p.get('exit_pending'):raw=b['open'];reason=p['exit_pending']")
base=base.replace("p['ma_exit']=len(prior)>=exit_ma+confirm_bars-1 and all(prior[len(prior)-1-j]<sum(prior[len(prior)-exit_ma-j:len(prior)-j])/exit_ma for j in range(confirm_bars))", "age=ci[d]-ci[p['entry_date']]+1\n   estimated=fee(b['close']*p['qty'],False,stress)\n   net_close=(b['close']-.01*stress-p['entry_price'])*p['qty']-p['entry_fee']-estimated\n   if close_guard and b['close']<p['stop']:p['exit_pending']='daily_close_structure_exit'\n   elif weekly_mode=='first_profit' and age>=1 and net_close>0:p['exit_pending']='daily_profit_confirm_next_open'\n   elif age>=5:p['exit_pending']='fifth_close_confirm_next_open'")
assert "daily_stop_proxy" not in base and "exit_pending" in base and "net_close" in base
runs={}
for group,rs in profiles.items():
 for mode,guard in [('fifth',False),('fifth',True),('first_profit',False),('first_profit',True)]:
  env=dict(sample=sample,data=dict(events=rs),meta=meta,bars=bars,cal=cal,ci=ci,Counter=Counter,defaultdict=defaultdict)
  helpers=[n for n in funcs if n.name in ('fee','limit')]
  exec(compile(ast.Module(body=helpers,type_ignores=[]),str(engine),'exec'),env);exec(base,env)
  r=env['run'](weekly_mode=mode,close_guard=guard);key=group+':'+mode+(':daily_guard' if guard else '')
  runs[key]=r
  print(key,'return',round(r['return_pct'],4),'dd',round(r['max_close_drawdown_pct'],4),'closed',r['closed_trades'],'wins',r['winning_trades'],'open',len(r['open_positions']),flush=True)
  net=sum(t['net_pnl'] for t in r['trades'])+sum((p['last_price']-p['entry_price'])*p['qty']-p['entry_fee'] for p in r['open_positions'])
  assert abs(100000+net-r['curve'][-1]['equity'])<.011
  assert all(t['signal_date']<t['entry_date']<t['exit_date'] for t in r['trades'])
summary=dict(version=W.VERSION,monthly_source='腾讯未复权month，手转股',monthly_fetched=len(months),weekly_definition='信号后次日开盘入场；D1~D5为5个交易日，T+1允许D2以后退出。收盘确认与下一开盘成交分开。',quality={k:quality(v) for k,v in profiles.items()},portfolios=runs,records=records,limitations=['仅给既有日线候选加月线过滤，不能证明能挖出原日线未覆盖的股票。','所有数据窗口已研究过，不是样本外检验；月线只使用已完成月份并核对月末价格。','5日收盘标签不是可保证的成交，收盘盈利后次日跳空仍可能转亏。','固定持有或收盘止盈为研究对照，不表示建议取消风控或修改运行账户。'])
(out/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
print('QUALITY',json.dumps(summary['quality'],ensure_ascii=False,indent=2))
with (out/'weekly-events.csv').open('w',encoding='utf-8-sig',newline='') as f:
 fields=['code','name','signal_date','monthly_state','completed_month','entry_date','fifth_day','complete_5','fifth_close_net_pct','ever_profitable_close','first_profitable_close','next_open_net_pct']
 wr=csv.DictWriter(f,fieldnames=fields);wr.writeheader()
 for r in records:
  m=r['monthly'];w=r['week'];wr.writerow(dict(code=r['code'],name=r['name'],signal_date=r['signal_date'],monthly_state=m['state'],completed_month=m.get('completed_through'),entry_date=w.get('entry_date'),fifth_day=w.get('fifth_day'),complete_5=w['complete_5'],fifth_close_net_pct=w.get('fifth_close_net_pct'),ever_profitable_close=w.get('ever_profitable_close_after_t1'),first_profitable_close=w.get('first_profitable_close'),next_open_net_pct=w.get('first_profit_next_open_net_pct')))
