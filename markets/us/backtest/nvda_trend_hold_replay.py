"""NVDA perpetual research replay for holding until a confirmed structure break."""
from dataclasses import replace

from crypto_ema_replay import Rules, ema, iso, strategy_signals
from crypto_replay_engine import SMALL, STEP, simulate
from crypto_strategy_experiments import indicators
from nvda_pullback_replay import HOUR, SYMBOL, entry_indicators, fast_reclaim_signals, midline_room_bands, midline_schedule

DAY = 24*HOUR
DAILY_EMA_ROOM = .01


def structure_breaks(rows, period, *, channel=False, lookback=10):
    """At each candle close, report the position sides invalidated by that candle."""
    closes = [row['c'] for row in rows]
    average = ema(closes,20) if not channel else None
    result = {}
    for i in range(max(20,lookback) if channel else 20, len(rows)):
        if channel:
            prior = rows[i-lookback:i]
            lower = min(row['l'] for row in prior)
            upper = max(row['h'] for row in prior)
        else:
            lower = upper = average[i]
        invalid = []
        if closes[i] < lower:
            invalid.append(1)
        if closes[i] > upper:
            invalid.append(-1)
        result[rows[i]['t']+period] = tuple(invalid)
    return result


def daily_ema_obstacle(side, price, level):
    distance = side*(level-price)/level
    return 0 <= distance <= DAILY_EMA_ROOM


def entry_context(slow, daily):
    daily_values = ema([bar['c'] for bar in daily],21)
    daily_ema = {bar['t']+DAY:value for bar,value in zip(daily,daily_values)}
    closes = [bar['c'] for bar in slow]
    dif = [a-b for a,b in zip(ema(closes,12),ema(closes,26))]
    histogram = [a-b for a,b in zip(dif,ema(dif,9))]
    macd_change = {bar['t']+STEP:b-a for bar,a,b in zip(slow[1:],histogram,histogram[1:])}
    return daily_ema,macd_change


def hourly_loss_levels(hourly, start, end):
    result = {}
    for i in range(19,len(hourly)):
        bar=hourly[i]
        stamp=bar['t']+HOUR
        if start<=stamp<end:
            middle=sum(row['c'] for row in hourly[i-19:i+1])/20
            result[stamp]=bar['c'],middle
    return result


def structure_risk_bands(slow, directions, bands, *, max_risk=.05):
    channel = {}
    for i in range(9,len(slow)):
        prior=slow[i-9:i+1]
        channel[slow[i]['t']+STEP]=(min(r['l'] for r in prior),max(r['h'] for r in prior))
    result={}
    for stamp,(low,high) in bands.items():
        floor,ceiling=channel[stamp//STEP*STEP]
        if directions[stamp]==1:
            low,high=max(low,floor),min(high,floor/(1-max_risk))
        else:
            low,high=max(low,ceiling/(1+max_risk)),min(high,ceiling)
        if low<=high:
            result[stamp]=(low,high)
    return result


def daily_reversal_votes(current, previous, older, side):
    kdj=side*(current['k']-current['d'])>0 and side*(current['j']-previous['j'])>0
    rsi=(30<=current['rsi']<=70 and side*(current['rsi']-previous['rsi'])>0
         and side*(previous['rsi']-older['rsi'])>0)
    macd=side*(current['macd']-previous['macd'])>0 and side*(previous['macd']-older['macd'])>0
    return kdj,rsi,macd


def trend_entry_variants(entries, daily, slow):
    closes=[row['c'] for row in daily]
    ema21=ema(closes,21)
    oscillator=entry_indicators(daily)
    daily_states={}
    for i,row in enumerate(daily):
        direction=(row['c']>ema21[i])-(row['c']<ema21[i])
        confirmed_long=(i>=3 and direction==1 and closes[i-1]>ema21[i-1] and ema21[i]>ema21[i-3])
        votes={side:daily_reversal_votes(oscillator[i],oscillator[i-1],oscillator[i-2],side)
               for side in (-1,1)} if i>=2 else {-1:(False,)*3,1:(False,)*3}
        daily_states[row['t']+DAY]=(direction,votes,confirmed_long)
    breakouts={}
    last_break={}
    for i,row in enumerate(slow):
        stamp=row['t']+STEP
        if i>=6:
            prior=slow[i-6:i]
            if row['c']>max(previous['h'] for previous in prior):
                last_break[1]=stamp
            if row['c']<min(previous['l'] for previous in prior):
                last_break[-1]=stamp
        breakouts[stamp]={side for side,when in last_break.items() if stamp-when<DAY}
    labels=('daily_ema21','daily_ema21_or_4h_breakout','daily_ema21_or_macd',
            'daily_ema21_or_kdj_rsi','daily_ema21_or_two_indicators','daily_ema21_or_three_indicators')
    variants={prefix+key:{} for prefix in ('','both_') for key in labels}
    variants.update(adx20={},both_adx20={})
    variants.update(short_rebound_veto={},strict_long_and_short_veto={},
                    confirmed_long_and_short_veto={},macd_long_and_short_veto={})
    adx={row['t']+STEP:value for row,value in zip(slow,indicators(slow)['adx'])}
    for t,side in entries.items():
        direction,votes,confirmed_long=daily_states[t//DAY*DAY]
        kdj,rsi,macd=votes[side]
        breakout=breakouts[t//STEP*STEP]
        aligned=side==direction
        checks=(aligned,aligned or side in breakout,aligned or macd,
                aligned or (kdj and rsi),aligned or sum(votes[side])>=2,aligned or all(votes[side]))
        for key,allowed in zip(labels,checks):
            if allowed or side==-1:
                variants[key][t]=side
            if allowed:
                variants['both_'+key][t]=side
        strength=adx[t//STEP*STEP]
        if strength is not None and strength>=20:
            variants['both_adx20'][t]=side
            variants['adx20'][t]=side
        elif side==-1:
            variants['adx20'][t]=side
        if side==-1:
            short_allowed=not (direction==-1 and votes[1][2] and side not in breakout)
            if short_allowed:
                for key in ('short_rebound_veto','strict_long_and_short_veto',
                            'confirmed_long_and_short_veto','macd_long_and_short_veto'):
                    variants[key][t]=side
        else:
            variants['short_rebound_veto'][t]=side
            if aligned:
                variants['strict_long_and_short_veto'][t]=side
            if confirmed_long:
                variants['confirmed_long_and_short_veto'][t]=side
            if aligned or macd:
                variants['macd_long_and_short_veto'][t]=side
    return variants


def replay_trend_hold(fast, slow, hourly, daily, halves, spec, funding, marks, start, end, *, rules=None,
                      pressure_study=False, parameter_study=False, hourly_loss_study=False,
                      drawdown_study=False):
    rules = rules or Rules()
    trend = strategy_signals(slow,start//STEP*STEP,end)
    trend_5m = {t:trend[t//STEP*STEP] for t in range(start,end,SMALL)}
    directions,setups,bands = fast_reclaim_signals(fast,halves,trend,end,volume=True)

    shared = dict(candles={SYMBOL:fast}, specs={SYMBOL:spec},
                  funding={SYMBOL:funding}, marks={SYMBOL:marks}, start=start,end=end)
    macro = dict(signals={SYMBOL:trend})
    pullback = dict(signals={SYMBOL:trend_5m}, window=SMALL, entry_signals={SYMBOL:directions},
                    entry_setup_times={SYMBOL:setups}, confirmed_entry_bands={SYMBOL:bands})
    midlines=midline_schedule(hourly,start,end)
    by_strategy = dict(
        fixed_4h=simulate(**shared,**macro,rules=rules),
        volume_midline=simulate(**shared,**pullback,rules=replace(rules,target_pct=None),
                                midline_exit_schedule={SYMBOL:midlines}),
    )
    diagnostics = {}
    for name, source, period, channel in (
        ('4h_ema20',slow,STEP,False),
        ('4h_previous10',slow,STEP,True),
        ('daily_ema20',daily,DAY,False),
    ):
        invalid=structure_breaks(source,period,channel=channel)
        exits_4h={t:invalid[t//period*period] for t in trend}
        exits_5m={t:exits_4h[t//STEP*STEP] for t in trend_5m}
        # A new trade must already satisfy the hold rule when it is opened.
        macro_entries={t:side if side not in exits_4h[t] else 0 for t,side in trend.items()}
        pullback_entries={t:side for t,side in directions.items() if side not in exits_5m[t]}
        for entry, settings, entry_signals, exits in (
            ('trend',macro,macro_entries,exits_4h),
            ('volume',pullback,pullback_entries,exits_5m),
        ):
            settings=dict(settings,entry_signals={SYMBOL:entry_signals},holding_exits={SYMBOL:exits})
            by_strategy[f'{entry}_{name}']=simulate(
                **shared,**settings,rules=replace(rules,stop_pct=None,target_pct=None),
            )
        if pressure_study and channel:
            daily_ema,macd_change = entry_context(slow,daily)
            openings = {row['t']:row['o'] for row in fast}
            pressure_entries, momentum_entries = {}, {}
            for stamp,side in pullback_entries.items():
                slipped_open = openings[stamp]*(1+side*rules.slippage_rate)
                level = daily_ema[stamp//DAY*DAY]
                change = macd_change[stamp//STEP*STEP]
                if not daily_ema_obstacle(side,slipped_open,level):
                    pressure_entries[stamp] = side
                if side*change > 0:
                    momentum_entries[stamp] = side
            diagnostics = {
                'eligible_setups_before_execution_checks':len(pullback_entries),
                'ema21_filtered_setups':len(pullback_entries)-len(pressure_entries),
                'macd_filtered_setups':len(pullback_entries)-len(momentum_entries),
                'ema21_latest':daily_ema[(end-1)//DAY*DAY],
            }
            for label,entries in (
                ('daily_ema21_room',pressure_entries),
                ('macd_4h',momentum_entries),
                ('ema21_and_macd',{t:side for t,side in pressure_entries.items() if t in momentum_entries}),
            ):
                settings=dict(pullback,entry_signals={SYMBOL:entries},holding_exits={SYMBOL:exits_5m})
                by_strategy[label]=simulate(**shared,**settings,rules=replace(rules,stop_pct=None,target_pct=None))
        if hourly_loss_study and channel:
            levels=hourly_loss_levels(hourly,start,end)
            settings=dict(pullback,entry_signals={SYMBOL:pullback_entries},holding_exits={SYMBOL:exits_5m},
                          confirmed_loss_exits={SYMBOL:levels})
            for label,threshold in (('hourly_loss_break',0),('hourly_loss_over_2pct',.02)):
                by_strategy[label]=simulate(**shared,**settings,rules=replace(rules,stop_pct=None,target_pct=None),
                                            confirmed_loss_pct=threshold)
        if drawdown_study and channel:
            room_bands=midline_room_bands(directions,bands,midlines)
            closes={bar['t']+STEP:bar['c'] for bar in slow}
            for label,prices,trail in (
                ('entry_midline_room',room_bands,{}),
                ('closed_profit_trail',bands,{SYMBOL:(closes,.08,.06)}),
                ('room_and_trail',room_bands,{SYMBOL:(closes,.08,.06)}),
                ('structure_risk_cap',structure_risk_bands(slow,directions,bands),{}),
            ):
                settings=dict(pullback,entry_signals={SYMBOL:pullback_entries},holding_exits={SYMBOL:exits_5m},
                              confirmed_entry_bands={SYMBOL:prices},closed_trail=trail)
                by_strategy[label]=simulate(**shared,**settings,rules=replace(rules,stop_pct=None,target_pct=None))
    if parameter_study:
        for lookback, multiple in ((8,1.2),(12,1.2),(10,1.0),(10,1.4)):
            if lookback==10:
                side_by_time, setup_by_time, bands_by_time = fast_reclaim_signals(
                    fast,halves,trend,end,volume=True,volume_multiple=multiple,
                )
            else:
                side_by_time, setup_by_time, bands_by_time = directions,setups,bands
            invalid = structure_breaks(slow,STEP,channel=True,lookback=lookback)
            exits = {t:invalid[t//STEP*STEP] for t in trend_5m}
            entries = {t:side for t,side in side_by_time.items() if side not in exits[t]}
            settings = dict(pullback,entry_signals={SYMBOL:entries},entry_setup_times={SYMBOL:setup_by_time},
                            confirmed_entry_bands={SYMBOL:bands_by_time},holding_exits={SYMBOL:exits})
            by_strategy[f'channel{lookback}_volume{multiple:.1f}'] = simulate(
                **shared,**settings,rules=replace(rules,stop_pct=None,target_pct=None),
            )
    return dict(start=iso(start),end=iso(end),strategies=by_strategy,pressure_diagnostics=diagnostics)
