"""Archived-signal review; never writes to the live account."""
import csv, gzip, json, sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean,median
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/'markets/a'),str(ROOT/'markets/us/dashboard')]
from a_paper_research import replay, END_TIMES
import a_share_paper as P
OUT=Path(__file__).parent
s=json.load(gzip.open(ROOT/'.cache/a-selection-review-2026-12-08/sample.json.gz','rt'))
archives={a['signal_date']:a for a in sorted(s['archives'],key=lambda a:a['generated_at'])}
data=s['data']
dates=sorted({b['date'] for v in data.values() for b in v.get('daily',[]) if '2026-11-09'<=b['date']<='2026-12-08'})
indices={d:i for i,d in enumerate(dates)}
rows=[]
for day,a in sorted(archives.items()):
    if day not in indices:continue
    groups=[('formal',a['strategy_candidates']),('renewed',a.get('renewed_candidates') or [])]
    if day in s['earlier_sources'] and not a.get('market_pass'):
        groups.append(('blocked',[r for r in a['watch_pool'] if r.get('confirmed_rules') and (r.get('trade_plan') or {}).get('plan_ready')]))
    for group,rr in groups:
        for position,r in enumerate(rr):
            code=r['code']; v=data.get(code,{})
            daily={b['date']:b for b in v.get('daily',[])}; prior=[b for b in daily.values() if b['date']<=day]
            plan=r['trade_plan']; sn=plan['sniper']; lo,hi=sn['secondary_buy'],sn['ideal_buy']
            close=r['close']; event=dict(day=day,group=group,generated_at=a['generated_at'],code=code,name=r['name'],rule=plan.get('strategy_rule'),position=position,close=close,lower=lo,upper=hi,stop=sn['stop_loss'],target=sn['take_profit'],distance=100*max(close/hi-1,lo/close-1,0))
            rows.append(event)
            if day not in daily or abs(daily[day]['close']-close)>.011:continue
            event['matched']=True
            if len(prior)>=6:event['prior5']=100*(close/prior[-6]['close']-1)
            if len(prior)>=21:
                av=mean(b['volume'] for b in prior[-21:-1])
                event['volume_ratio']=prior[-1]['volume']/av if av else None
            i=indices[day]
            for n in (1,3,5):
                path=dates[i+1:i+n+1]
                if len(path)==n and all(d in daily for d in path):event[f'd{n}']=100*(daily[path[-1]]['close']/close-1)
            if i+1>=len(dates) or dates[i+1] not in daily:continue
            nxt=dates[i+1]; b=daily[nxt]
            event['next_day']=nxt
            event['overlap']=b['low']<=hi and b['high']>=lo
            event['gap_above']=b['low']>hi
            minutes=[m for m in v.get('minute',[]) if m['time'][:10]==nxt]
            if [m['time'][11:16] for m in minutes]!=END_TIMES:continue
            event['minute_complete']=True
            # Only completed bar close observed before later bar open; no same-bar fill.
            ratio=.2 if code.startswith(('300','301','688')) else .1
            limit_lo=P.money(close*(1-ratio));limit_hi=P.money(close*(1+ratio))
            def valid(px):return lo<=px<=hi and lo<=P.ASharePaperAccount.fill(px,True,s['account']['config'])<=hi and limit_lo<P.ASharePaperAccount.fill(px,True,s['account']['config'])<limit_hi and limit_lo*1.005<px<limit_hi*.995
            entry=None
            for prev,after in zip(minutes,minutes[1:]):
                if prev['volume']>0 and valid(prev['close']) and valid(after['open']):
                    entry=P.ASharePaperAccount.fill(after['open'],True,s['account']['config']); event['entry_proxy']=entry;event['entry_proxy_time']=after['time'];break
            if entry:
                # Earliest exit D2: mark possible close returns net of actual per-order fee schedule.
                cfg=s['account']['config'];shares=int(cfg['per_stock_budget']/entry/100)*100
                while shares>=P.minimum_shares(code) and entry*shares+P.ASharePaperAccount.costs(entry*shares,True,cfg)['total']>cfg['per_stock_budget']:shares-=100
                if shares>=P.minimum_shares(code):
                    cost=entry*shares+P.ASharePaperAccount.costs(entry*shares,True,cfg)['total']
                    for n in (2,3,5):
                        path=dates[i+1:i+n+1]
                        if len(path)!=n or any(d not in daily for d in path):continue
                        end=daily[path[-1]]; prev_close=daily[path[-2]]['close']
                        sell=P.ASharePaperAccount.fill(end['close'],False,cfg)
                        if sell<=P.money(prev_close*(1-ratio)):continue
                        event[f'net_d{n}']=100*((sell*shares-P.ASharePaperAccount.costs(sell*shares,False,cfg)['total'])/cost-1)
formal=[r for r in rows if r['group']=='formal']
def stats(rs,key):
    xs=[r[key] for r in rs if r.get(key) is not None]
    return dict(n=len(xs),up=sum(x>0 for x in xs),ge5=sum(x>=5 for x in xs),mean=round(mean(xs),3) if xs else None,median=round(median(xs),3) if xs else None)
def summary(rs):
    return dict(n=len(rs),matched=sum(r.get('matched',False) for r in rs),possible=sum(r.get('overlap',False) for r in rs),proxy=sum('entry_proxy' in r for r in rs),minute_complete=sum(r.get('minute_complete',False) for r in rs),**{k:stats(rs,k) for k in ('prior5','volume_ratio','distance','d1','d3','d5','net_d2','net_d3','net_d5')})
by_day={day:summary([r for r in formal if r['day']==day]) for day in sorted(archives)}
groups={'formal':summary(formal),'blocked':summary([r for r in rows if r['group']=='blocked']),'renewed':summary([r for r in rows if r['group']=='renewed'])}
groups['winner_touch']=summary([r for r in formal if r.get('d3',-999)>=5 and r.get('overlap') is True])
groups['winner_missed']=summary([r for r in formal if r.get('d3',-999)>=5 and r.get('overlap') is False])
groups['touch_weak']=summary([r for r in formal if r.get('d3') is not None and r['d3']<5 and r.get('overlap') is True])
groups['touch_negative']=summary([r for r in formal if r.get('d3') is not None and r['d3']<0 and r.get('overlap') is True])
# A bounded, same-day comparison of original order vs prior-five-day strength; no live change.
rankings={}
for n in (3,5):
    for variant in ('original','prior5'):
        selected=[]
        for d in archives:
            rr=[r for r in formal if r['day']==d]
            if variant=='prior5':rr=sorted(rr,key=lambda r:(-r.get('prior5',-999),r['position']))
            selected+=rr[:n]
        rankings[f'{variant}_{n}']=summary(selected)
# Independent shared-cash replay through real archive dates; missing signal dates do not generate plans.
# All variants use the same old plans, original account config, minute proxy and T+1.
sample=dict(start=dates[1],end=dates[-1],benchmark=[{'date':d} for d in dates],daily={c:v.get('daily',[]) for c,v in data.items()},minutes={c:v.get('minute',[]) for c,v in data.items()},names={r['code']:r['name'] for r in rows})
def radar_factory(variant,n):
    def make(sample,day):
        if day not in archives:return dict(signal_date=day,generated_at=day+'T15:10:00+08:00',market_pass=False,strategy_candidates=[],renewed_candidates=[])
        a=dict(archives[day])
        rr=list(a['strategy_candidates'])
        if variant=='prior5':
            strength={r['code']:r.get('prior5',-999) for r in formal if r['day']==day}
            rr.sort(key=lambda r:-strength.get(r['code'],-999))
        a['strategy_candidates']=rr if n is None else rr[:n]
        # Hold renewal opportunity constant; use historical membership from archive.
        return a
    return make
combos={}
for variant,n in [('original',None),('original',5),('original',3),('prior5',5),('prior5',3)]:
    label=f'{variant}_{n or "all"}'
    result=replay(sample,s['account']['config'],radar_factory=radar_factory(variant,n))
    combos[label]={k:result[k] for k in ('summary','trades','curve','open_positions','diagnostics','incomplete_minute_days')}
    print(label,result['summary'],flush=True)
account=s['account']; marks=[]
for p in account['positions']:
    bar=next((b for b in data.get(p['code'],{}).get('daily',[]) if b['date']==dates[-1]),None)
    if bar:marks.append(dict(name=p['name'],code=p['code'],entry=p['entry_price'],close=bar['close'],shares=p['shares'],pnl=round((bar['close']-p['entry_price'])*p['shares']-p['entry_fee'],2)))
result=dict(calendar=dates,archive_dates=sorted(archives),missing_dates=[d for d in dates[:-1] if d not in archives],earlier_sources=s['earlier_sources'],groups=groups,by_day=by_day,rankings=rankings,replays=combos,account={**account,'closing_marks':marks},rows=rows)
(ROOT/'.cache/a-selection-review-2026-12-08/result-private.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
(OUT/'result.json').write_text(json.dumps({k:v for k,v in result.items() if k!='account'},ensure_ascii=False,indent=2))
with (OUT/'逐股复盘.csv').open('w',encoding='utf-8-sig',newline='') as f:
    cols=list(dict.fromkeys(k for r in rows for k in r))
    w=csv.DictWriter(f,cols);w.writeheader();w.writerows(rows)
print('groups',json.dumps(groups,ensure_ascii=False))
print('rankings',json.dumps(rankings,ensure_ascii=False))
print('marks',marks)
