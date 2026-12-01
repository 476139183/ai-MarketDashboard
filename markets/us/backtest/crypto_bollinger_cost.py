#!/usr/bin/env python3
"""Strategy06: closed-4h Bollinger reversion, cost-space filter and 2ATR stop.

Research replay only. Input is an immutable normalized OKX data bundle; no live orders.
"""
from __future__ import annotations
import argparse
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
from statistics import pstdev

from crypto_replay_engine import Rules,STEP,SMALL,simulate

STRATEGY_ID='crypto-bollinger-cost-v1'
HOURLY_STRATEGY_ID='crypto-bollinger-hourly-midline-v1'
MULTITIMEFRAME_ID='crypto-bollinger-1h-entry-4h-trend-v1'
COINS=('BTC','ETH','SOL')
MIN_ROOM=3*2*(.0006+.0005)
HOUR=60*60*1000


def entry_allowed(side,close,middle):
    if side not in (-1,1):return False
    room=side*(middle/close-1)
    return room>=MIN_ROOM or math.isclose(room,MIN_ROOM,rel_tol=1e-12,abs_tol=1e-15)


def wilder(values,n):
    out=[None]*len(values)
    if len(values)<n:return out
    avg=sum(values[:n])/n;out[n-1]=avg
    for i in range(n,len(values)):
        avg=(avg*(n-1)+values[i])/n;out[i]=avg
    return out


def strategy_signals(rows, *, exit_at_4h_midline=True, cost_filter=True, period=STEP):
    """Return holding state, separate entry eligibility and entry-time risk.

    Key t means all input candles end by t. Filtering entry never changes state exit.
    """
    if any(b['t']-a['t']!=period for a,b in zip(rows,rows[1:])):raise ValueError('Non-contiguous candle history')
    tr=[];plus=[];minus=[]
    for i,row in enumerate(rows):
        previous=rows[i-1] if i else row
        tr.append(max(row['h']-row['l'],abs(row['h']-previous['c']),abs(row['l']-previous['c'])))
        up=row['h']-previous['h'];down=previous['l']-row['l']
        plus.append(up if up>down and up>0 else 0);minus.append(down if down>up and down>0 else 0)
    atr=wilder(tr,20);atr14=wilder(tr,14);p=wilder(plus,14);m=wilder(minus,14);dx=[]
    for i in range(13,len(rows)):
        di_p=100*p[i]/atr14[i] if atr14[i] else 0;di_m=100*m[i]/atr14[i] if atr14[i] else 0
        dx.append(100*abs(di_p-di_m)/(di_p+di_m) if di_p+di_m else 0)
    adx=[None]*13+wilder(dx,14);closes=[r['c'] for r in rows];state={};entry={};risk={};context={};held=0
    for i,row in enumerate(rows):
        t=row['t']+period;trigger=0;middle=None
        if i>=20 and adx[i] is not None:
            current=closes[i-19:i+1];previous=closes[i-20:i];middle=sum(current)/20;old_mid=sum(previous)/20
            context[t]=dict(close=row['c'],middle=middle,adx=adx[i])
            lower=middle-2*pstdev(current);upper=middle+2*pstdev(current)
            old_lower=old_mid-2*pstdev(previous);old_upper=old_mid+2*pstdev(previous)
            if held and (adx[i]>=25 or (exit_at_4h_midline and held*(row['c']-middle)>=0)):
                held=0
            if adx[i]<20:
                if closes[i-1]<old_lower and row['c']>=lower:held=1;trigger=1
                elif closes[i-1]>old_upper and row['c']<=upper:held=-1;trigger=-1
        state[t]=held
        entry[t]=trigger if trigger and (not cost_filter or entry_allowed(trigger,row['c'],middle)) else 0
        risk[t]=dict(stop_pct=min(.04,max(.005,2*atr[i]/row['c'])) if atr[i] is not None else .02,target_pct=None)
    return dict(state=state,entry=entry,risk=risk,context=context)


def four_hour_trend(rows):
    """EMA20/50 order and EMA20 slope from completed 4-hour candles."""
    if not rows:return {}
    fast=slow=rows[0]['c']
    ema20=[]
    trend={}
    for i,row in enumerate(rows):
        fast+=(row['c']-fast)*2/21
        slow+=(row['c']-slow)*2/51
        ema20.append(fast)
        if i<59:continue
        trend[row['t']+STEP]=(1 if fast>slow and fast>ema20[i-6]
                             else -1 if fast<slow and fast<ema20[i-6] else 0)
    return trend


def align_hourly_entries(hourly_entries,contexts,four_hour_risk,trend,start,end,*,cost_filter):
    state={};entry={};risk={}
    rejected=dict(trend=0,exit=0,cost=0)
    for stamp in range(start,end,HOUR):
        boundary=stamp//STEP*STEP
        context=contexts[boundary]
        close,middle,adx=(context[key] for key in ('close','middle','adx'))
        side=0 if adx>=25 or close==middle else 1 if close<middle else -1
        state[stamp]=side
        risk[stamp]=four_hour_risk[boundary]
        signal,price=hourly_entries.get(stamp,(0,0))
        entry[stamp]=0
        if not signal:continue
        if signal!=trend[boundary]:
            rejected['trend']+=1
        elif signal!=side:
            rejected['exit']+=1
        elif cost_filter and not entry_allowed(signal,price,middle):
            rejected['cost']+=1
        else:
            entry[stamp]=signal
    return dict(state=state,entry=entry,risk=risk,rejected=rejected)


def validate_candles(rows,step,label):
    last=None
    for r in rows:
        stamp=r['t'];prices=[r[k] for k in ('o','h','l','c')]
        if not isinstance(stamp,int) or stamp%step:raise ValueError(label+': invalid timestamp')
        if last is not None and stamp!=last+step:raise ValueError(label+': incomplete or duplicate history')
        if any(not math.isfinite(v) or v<=0 for v in prices):raise ValueError(label+': invalid price')
        if not r['l']<=min(r['o'],r['c'])<=max(r['o'],r['c'])<=r['h']:raise ValueError(label+': invalid OHLC')
        last=stamp


def hourly_midline_schedule(rows,start,end):
    prior=start-20*HOUR
    rows=[r for r in rows if prior<=r['t']<end]
    if [r['t'] for r in rows]!=list(range(prior,end,HOUR)):
        raise ValueError('Incomplete hourly history or missing 20-hour warmup')
    validate_candles(rows,HOUR,'hourly')
    closes=[r['c'] for r in rows]
    schedule={}
    for i,stamp in enumerate(range(start,end,HOUR),20):
        middle=sum(closes[i-20:i])/20
        for t in range(stamp,stamp+HOUR,SMALL):
            schedule[t]=middle
    return schedule


def replay_bundle(bundle,start=None,end=None,*,take_profit='4h-close',entry_version='06',entry_period='4h',rules=None):
    if (take_profit not in ('4h-close','1h-midline') or entry_version not in ('04','06')
            or entry_period not in ('4h','1h')):
        raise ValueError('Invalid Bollinger entry or take-profit mode')
    hourly=take_profit=='1h-midline'
    hourly_entry=entry_period=='1h'
    if hourly and hourly_entry:raise ValueError('1h trend-filtered entries use the original 4h exit')
    start=bundle['start'] if start is None else start;end=bundle['end'] if end is None else end
    if start%STEP or end%STEP or start>=end or start<bundle['start'] or end>bundle['end']:raise ValueError('Invalid closed4h replay window')
    fast={};marks={};models={};funding={};specs={};targets={};expected=list(range(start,end,SMALL))
    for symbol in COINS:
        if symbol not in bundle['data']:continue
        d=bundle['data'][symbol];fast[symbol]=[r for r in d['fast'] if start<=r['t']<end]
        marks[symbol]=[r for r in d.get('marks',[]) if start<=r['t']<end]
        for name,rows in (('execution',fast[symbol]),('mark',marks[symbol])):
            if [r['t'] for r in rows]!=expected:raise ValueError(symbol+': incomplete '+name+' coverage')
            validate_candles(rows,SMALL,symbol+' '+name)
        slow=[r for r in d['slow'] if r['t']<end];validate_candles(slow,STEP,symbol+' signal')
        if len([r for r in slow if r['t']<start])<60:raise ValueError(symbol+': need60 closed4h warmup bars')
        slow_map={r['t']:r for r in slow};fast_map={r['t']:r for r in fast[symbol]}
        for stamp in range(start,end,STEP):
            if stamp not in slow_map:raise ValueError(symbol+': missing closed4h signal candle')
            children=[fast_map[t] for t in range(stamp,stamp+STEP,SMALL)]
            agg=dict(o=children[0]['o'],h=max(r['h'] for r in children),l=min(r['l'] for r in children),c=children[-1]['c'])
            if any(not math.isclose(agg[k],slow_map[stamp][k],rel_tol=1e-9,abs_tol=1e-8) for k in agg):raise ValueError(symbol+': 5m/4h OHLC mismatch')
        if not d['funding'].get('complete'):raise ValueError(symbol+': incomplete funding history')
        rates={int(t):v for t,v in d['funding']['rates'].items()};stamps=sorted(t for t in rates if start<=t<end)
        if not stamps or stamps[0]-start>8*3600000 or end-stamps[-1]>8*3600000 or any(b-a>8*3600000 for a,b in zip(stamps,stamps[1:])):raise ValueError(symbol+': funding coverage gap')
        if any(t%SMALL or not math.isfinite(rates[t]) for t in stamps):raise ValueError(symbol+': invalid funding settlement')
        specs[symbol]=d['spec']
        if any(float(specs[symbol].get(k,0))<=0 for k in ('ctVal','lotSz','minSz')):raise ValueError(symbol+': invalid contract specification')
        models[symbol]=strategy_signals(slow,exit_at_4h_midline=not hourly,cost_filter=entry_version=='06')
        funding[symbol]={t:rates[t] for t in stamps}
        if hourly or hourly_entry:
            hours=d.get('hourly',[])
            if hourly:targets[symbol]=hourly_midline_schedule(hours,start,end)
            if hourly_entry:
                hourly_rows=[r for r in hours if r['t']<end]
                validate_candles(hourly_rows,HOUR,'hourly')
                coverage={r['t'] for r in hourly_rows}
                if not set(range(start-60*HOUR,end,HOUR))<=coverage:
                    raise ValueError(symbol+': missing complete hourly history or 60-hour warmup')
                setup=strategy_signals(hourly_rows,period=HOUR,cost_filter=False)
                hourly_entries={stamp:(direction,setup['context'][stamp]['close'])
                                for stamp,direction in setup['entry'].items() if direction}
                four_hour=models[symbol]
                models[symbol]=align_hourly_entries(hourly_entries,four_hour['context'],four_hour['risk'],
                    four_hour_trend(slow),start,end,cost_filter=entry_version=='06')
            for row in hours:
                stamp=row['t']
                if not start<=stamp<end:continue
                children=[fast_map[t] for t in range(stamp,stamp+HOUR,SMALL)]
                agg=dict(o=children[0]['o'],h=max(r['h'] for r in children),l=min(r['l'] for r in children),c=children[-1]['c'])
                if any(not math.isclose(agg[k],row[k],rel_tol=1e-9,abs_tol=1e-8) for k in agg):
                    raise ValueError(symbol+': 5m/hourly OHLC mismatch')
    if not models:raise ValueError('No BTC/ETH/SOL instruments')
    rules=rules or Rules()
    result=simulate(fast,{s:m['state'] for s,m in models.items()},start,end,rules=rules,specs=specs,marks=marks,funding=funding,
                    entry_signals={s:m['entry'] for s,m in models.items()},risk_schedule={s:m['risk'] for s,m in models.items()},
                    target_schedule=targets,window=HOUR if hourly_entry else STEP)
    for t in result['trades']:
        if t['opening_margin_utilization_pct']>60.000001 or t['initial_margin']>t['equity_at_entry']*.2+1e-7:raise AssertionError('Margin cap exceeded')
    result['equity_curve']=[dict(t=start,equity=rules.initial_balance)]+[p for p in result['equity_curve'] if p['t']%STEP==0 or p['t']==end]
    if hourly_entry:
        result['entry_diagnostics']={s:dict(eligible=sum(bool(v) for v in m['entry'].values()),**m['rejected'])
                                     for s,m in models.items()}
    strategy=(MULTITIMEFRAME_ID if hourly_entry else HOURLY_STRATEGY_ID if hourly
              else STRATEGY_ID if entry_version=='06' else 'crypto-bollinger-baseline-v1')
    return dict(strategy=strategy,entry_version=entry_version,take_profit_mode=take_profit,start=start,end=end,
                entry_period=entry_period,rules=asdict(rules),minimum_signal_room=MIN_ROOM if entry_version=='06' else None,**result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',required=True,type=Path,help='Normalized immutable OKX JSON bundle (schema in docs/strategies/crypto-bollinger-cost-v1.md)')
    parser.add_argument('--start',type=int,help='Optional UTC epoch milliseconds')
    parser.add_argument('--end',type=int,help='Optional UTC epoch milliseconds')
    parser.add_argument('--take-profit',choices=('4h-close','1h-midline'),default='4h-close')
    parser.add_argument('--entry-version',choices=('04','06'),default='06')
    parser.add_argument('--entry-period',choices=('4h','1h'),default='4h')
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();raw=args.bundle.read_bytes()
    result=replay_bundle(json.loads(raw),args.start,args.end,take_profit=args.take_profit,
                         entry_version=args.entry_version,entry_period=args.entry_period)
    result['input_sha256']=hashlib.sha256(raw).hexdigest();args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    print(f'{result["strategy"]}: return={result["return_pct"]:+.4f}%, max_drawdown={result["max_drawdown_pct"]:.4f}%, trades={result["trade_count"]}')
    print('Result:',args.output)

if __name__=='__main__':main()
