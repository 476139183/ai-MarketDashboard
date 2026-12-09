"""Offline 5-minute replay of frozen archived A-share plans, no live account writes."""
import gzip,json,sys,tempfile
from collections import defaultdict
from datetime import datetime,timedelta
from pathlib import Path
from bisect import bisect_right
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'markets/us/dashboard'),str(ROOT/'markets/a'),str(ROOT)]
import a_share_paper as P
from a_paper_research import metrics,HIST_SOURCE
from continuation import CLOCKS
OUT=Path(__file__).parent
CACHE=ROOT/'.cache/a-pullback-optimize-2026-12-08'
CASES=('base','midpoint','reclaim')
DATES=['2026-11-25','2026-11-26','2026-11-27','2026-11-30','2026-12-01','2026-12-02','2026-12-03','2026-12-04','2026-12-07','2026-12-08']
def ends5():
    return [(datetime.fromisoformat('2026-12-08T'+start)+timedelta(minutes=5*i)).strftime('%H:%M') for start in ('09:30','13:00') for i in range(1,25)]
ENDS=ends5()

def aggregate15(bars):
    """Only a complete, ordered session may be used; grouping never crosses the lunch break."""
    result=[]
    for i in range(0,len(bars)-2,3):
        group=bars[i:i+3]
        if [b['time'][11:16] for b in group]!=ENDS[i:i+3]:break
        if any(b['volume']<=0 or not 0<b['low']<=min(b['open'],b['close'])<=max(b['open'],b['close'])<=b['high'] for b in group):break
        result.append(dict(time=group[-1]['time'],open=group[0]['open'],close=group[-1]['close'],low=min(b['low'] for b in group),high=max(b['high'] for b in group),volume=sum(b['volume'] for b in group)))
    return result

def confirmations(bars,lower,upper,stop,case):
    """Prefix-only states; reclaim requires a separate later bar and survives only above midpoint."""
    mid=(lower+upper)/2
    touched=False;armed=False;stopped=False;prev=None;out=[]
    for b in bars:
        overlap=b['low']<=upper and b['high']>=lower
        if b['close']<mid:armed=False
        if case=='midpoint':
            if overlap and b['close']>=mid and b['close']>=b['open']:armed=True
        elif case=='reclaim':
            stopped=stopped or b['low']<=stop
            if stopped:armed=False
            elif touched and prev is not None and b['close']>=mid and b['close']>prev:armed=True
        else:raise ValueError(case)
        touched=touched or overlap
        out.append((b['time'][11:16],armed))
        prev=b['close']
    return out

def archive_rows(a):
    """Apply today's eligibility and approved near-price ordering identically to all groups."""
    eligible=[];seen=set()
    for r in (a.get('strategy_candidates') or [])+(a.get('renewed_candidates') or []):
        if r['code'] in seen or not 0<r['close']<P.SELECTION_PRICE_CEILING or P.paper_entry_exclusion(r['code'],r.get('name','')):continue
        if r.get('trade_plan',{}).get('entry_mode') not in (None,'legacy'):continue
        span=r['trade_plan']['sniper']
        eligible.append(dict(row=r,signal_close=r['close'],lower=span['secondary_buy'],upper=span['ideal_buy']))
        seen.add(r['code'])
    P.prioritize_live_plans(eligible)
    return [r['row'] for r in eligible]

def prepare(s):
    by_day=defaultdict(dict)
    for code,rows in s['minutes'].items():
        groups=defaultdict(list)
        for b in rows:groups[b['time'][:10]].append(b)
        for d,bs in groups.items():
            if [b['time'][11:16] for b in bs]==ENDS:
                by_day[d][code]=bs
    daily={c:{b['date']:b for b in v} for c,v in s['daily'].items()}
    archives={d:dict(a,strategy_candidates=archive_rows(a),renewed_candidates=[]) for d,a in s['archives'].items()}
    for a in archives.values():
        if a.get('market_policy')==P.MARKET_BUDGET_POLICY:a['market_policy']=P.FIXED_BUDGET_POLICY
    return by_day,daily,archives

def run(s,prepared,case,start,end,stress=False):
    by_day,daily,archives=prepared
    cfg=dict(s['config'])
    if stress:
        for key in ('commission_rate','min_commission','transfer_rate','stamp_rate','slippage_ticks'):cfg[key]*=2
    days=[d for d in DATES if start<=d<=end]
    curve=[dict(date=days[0],equity=P.INITIAL_BALANCE)]
    counts=dict(candidates=0,complete_candidate_minutes=0,confirmation_events=0,missing_candidate_minutes=0)
    events=[]
    with tempfile.TemporaryDirectory(prefix='a-confirm-research-') as temp:
        account=P.ASharePaperAccount(Path(temp)/'research.sqlite3',source=HIST_SOURCE)
        account.configure(cfg)
        account.set_enabled(True,now=int(datetime.fromisoformat(start+'T09:29:00+08:00').timestamp()*1000))
        for day in days:
            i=DATES.index(day);prev=DATES[i-1];cal=DATES[:i+1]
            archive=archives.get(prev,dict(signal_date=prev,generated_at=prev+'T15:10:00+08:00',strategy_candidates=[],market_pass=False))
            candidates=archive['strategy_candidates'];counts['candidates']+=len(candidates)
            complete=by_day.get(day,{})
            states={}
            for r in candidates:
                c=r['code'];bs=complete.get(c)
                if bs is None:counts['missing_candidate_minutes']+=1;continue
                counts['complete_candidate_minutes']+=1
                if case!='base':
                    sn=r['trade_plan']['sniper']
                    series=confirmations(aggregate15(bs),sn['secondary_buy'],sn['ideal_buy'],sn['stop_loss'],case)
                    states[c]=([t for t,_ in series],[ok for _,ok in series])
                    counts['confirmation_events']+=any(ok for _,ok in series)
            names={r['code']:r['name'] for r in candidates}
            before=account.snapshot(include_all_trades=True)
            old_positions={p['code']:p['name'] for p in before['positions']}
            names.update(old_positions)
            # Candidate data and held positions only; all share same pre-signal daily prefix.
            history={c:[b for d,b in daily[c].items() if d<day] for c in names if c in daily and prev in daily[c] and c in complete}
            volume={c:0. for c in history}
            for j,endtime in enumerate(ENDS):
                finish=datetime.fromisoformat(day+'T'+endtime+':00+08:00')
                for at_close in (False,True):
                    boundary=finish if at_close else finish-timedelta(minutes=5)
                    stamp=int(boundary.timestamp()*1000)+(1 if at_close else 2)
                    clock=boundary.strftime('%H:%M')
                    obs={}
                    for c,rows in history.items():
                        bar=complete[c][j];px=bar['close'] if at_close else bar['open']
                        if at_close:volume[c]+=bar['volume']
                        prior=rows[-1]['close'];ratio=.2 if c.startswith(('300','301','688')) else .1
                        lo,hi=P.money(prior*(1-ratio)),P.money(prior*(1+ratio))
                        if volume[c]<=0 or not lo<=px<=hi:continue
                        obs[c]=dict(daily=rows,quote=dict(symbol=c,source=HIST_SOURCE,name=names[c],price=px,bid=px if px>lo*1.005 else None,ask=px if px<hi*.995 else None,volume=volume[c],previous_close=prior,quote_at=stamp,lower_limit=lo,upper_limit=hi))
                    active=[]
                    for r in candidates:
                        c=r['code']
                        if r['trade_plan'].get('strategy_rule')=='volume_breakout' and clock<'09:35':continue
                        if case!='base':
                            times,ok=states.get(c,([],[]));idx=bisect_right(times,clock)-1
                            if idx<0 or not ok[idx]:continue
                        active.append(r)
                    account.step(dict(archive,strategy_candidates=active),cal,obs,now=stamp,prepare_only=at_close)
            with account.transaction() as state:
                for p in state['positions']:
                    bar=daily.get(p['code'],{}).get(day)
                    if bar:p.update(last_price=bar['close'],quote_at=int(datetime.fromisoformat(day+'T15:00:00+08:00').timestamp()*1000))
            snap=account.snapshot(now=stamp,include_all_trades=True)
            curve.append(dict(date=day,equity=snap['equity']))
        trades=snap['trades'];positions=snap['positions']
    summary,_=metrics(curve,trades,snap['fees'])
    return dict(summary=summary,counts=counts,buys=len(trades)+len(positions),trades=trades,positions=positions,curve=curve)

def main():
    s=json.load(gzip.open(CACHE/'sample.json.gz','rt'))
    prepared=prepare(s);results={}
    for label,start,end,stress in [('whole','2026-11-26','2026-12-08',False),('early','2026-11-26','2026-12-04',False),('late','2026-12-07','2026-12-08',False),('double_cost','2026-11-26','2026-12-08',True)]:
        results[label]={}
        for case in CASES:
            r=run(s,prepared,case,start,end,stress);results[label][case]=r
            print(label,case,r['buys'],r['summary']['closed_trades'],round(r['summary']['return_pct'],4),round(r['summary']['max_drawdown_pct'],4),r['counts'],flush=True)
    result=dict(execution_enabled=False,source='sina_unadjusted_5m',data_as_of=DATES[-1],coverage={'stocks':len(s['daily']),'minute_stocks':len(s['minutes']),'errors':s['errors']},results=results)
    (OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
