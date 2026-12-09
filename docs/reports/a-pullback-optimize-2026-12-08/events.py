"""Independent event-level entry proxy audit to separate selection from shared-cash constraints."""
import csv,gzip,json
from statistics import mean
from study import *
from a_share_paper import ASharePaperAccount as A

def evaluate(s):
    by_day,daily,archives=prepare(s);cfg=s['config'];rows=[]
    for i,day in enumerate(DATES[1:],1):
        prev=DATES[i-1]
        for r in archives.get(prev,{}).get('strategy_candidates',[]):
            code=r['code'];bs=by_day.get(day,{}).get(code);d=daily[code]
            if not bs or prev not in d or abs(d[prev]['close']-r['close'])>.011:continue
            sn=r['trade_plan']['sniper'];lo,hi,stop=(sn[k] for k in ('secondary_buy','ideal_buy','stop_loss'))
            close=r['close'];ratio=.2 if code.startswith(('300','301')) else .1
            limlo,limhi=P.money(close*(1-ratio)),P.money(close*(1+ratio))
            agg=aggregate15(bs);look={}
            for case in CASES:
                states=confirmations(agg,lo,hi,stop,case) if case!='base' else []
                look[case]=([t for t,_ in states],[ok for _,ok in states])
            def valid(px):
                fill=A.fill(px,True,cfg)
                return lo<=px<=hi and lo<=fill<=hi and limlo<fill<limhi and limlo*1.005<px<limhi*.995
            for case in CASES:
                event=dict(signal_date=prev,trade_day=day,code=code,name=r['name'],case=case,rule=r['trade_plan'].get('strategy_rule'),lower=lo,upper=hi,possible=any(b['low']<=hi and b['high']>=lo for b in bs))
                rows.append(event)
                times,ok=look[case]
                for a,b in zip(bs,bs[1:]):
                    clock=a['time'][11:16]
                    if case!='base':
                        idx=bisect_right(times,clock)-1
                        if idx<0 or not ok[idx]:continue
                    if a['volume']<=0 or not valid(a['close']) or not valid(b['open']):continue
                    entry=A.fill(b['open'],True,cfg);shares=int(cfg['per_stock_budget']/entry/100)*100
                    while shares>=P.minimum_shares(code) and entry*shares+A.costs(entry*shares,True,cfg)['total']>cfg['per_stock_budget']:shares-=100
                    if shares<P.minimum_shares(code):continue
                    event.update(entry=entry,entry_bar_end=b['time'],shares=shares)
                    cost=entry*shares+A.costs(entry*shares,True,cfg)['total']
                    for n in (2,3,5):
                        horizon=i+n-1
                        if horizon>=len(DATES) or any(date not in d for date in DATES[i:horizon+1]):continue
                        exit_day=DATES[horizon];sell=A.fill(d[exit_day]['close'],False,cfg)
                        if sell<=P.money(d[DATES[horizon-1]]['close']*(1-ratio)):continue
                        event['net_d'+str(n)]=100*((sell*shares-A.costs(sell*shares,False,cfg)['total'])/cost-1)
                    break
    return rows

def summary(rows):
    answer={}
    for period,test in [('whole',lambda r:True),('early',lambda r:r['trade_day']<='2026-12-04'),('late',lambda r:r['trade_day']>='2026-12-07')]:
        answer[period]={}
        for case in CASES:
            rr=[r for r in rows if r['case']==case and test(r)]
            result=dict(events=len(rr),touch=sum(r['possible'] for r in rr),entry=sum('entry' in r for r in rr))
            for n in (2,3,5):
                xs=[r['net_d'+str(n)] for r in rr if 'net_d'+str(n) in r]
                result['net_d'+str(n)]=dict(n=len(xs),winners=sum(x>0 for x in xs),mean=round(mean(xs),4) if xs else None)
            answer[period][case]=result
    return answer
if __name__=='__main__':
    s=json.load(gzip.open(CACHE/'sample.json.gz','rt'));rows=evaluate(s);out=summary(rows)
    (OUT/'event-results.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
    with (OUT/'entry-events.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,list(dict.fromkeys(k for r in rows for k in r)));w.writeheader();w.writerows(rows)
    print(json.dumps(out,ensure_ascii=False))
