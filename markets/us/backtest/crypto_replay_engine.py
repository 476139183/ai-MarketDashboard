"""Isolated-margin OHLC replay engine; no exchange clients or live-account writes."""
from dataclasses import dataclass
from datetime import datetime,timezone
from decimal import Decimal,ROUND_FLOOR
import math

STEP=14400000
SMALL=300000

@dataclass(frozen=True)
class Rules:
    initial_balance:float=10000
    order_budget:float=1000
    max_positions:int=3
    fee_rate:float=.0006
    slippage_rate:float=.0005
    stop_pct:float|None=.02
    target_pct:float|None=.04
    leverage:float=10
    margin_fraction:float|None=.2
    margin_scope:str='position'
    max_margin_fraction:float|None=.6


def iso(stamp):return datetime.fromtimestamp(stamp/1000,timezone.utc).isoformat()


def simulate(candles,signals,start,end,*,rules=None,window=STEP,specs=None,funding=None,marks=None,entry_signals=None,
             risk_schedule=None,target_schedule=None,midline_exit_schedule=None,entry_setup_times=None,
             confirmed_entry_bands=None,profit_protection=None,confirm_midline_stop=False,holding_exits=None,
             confirmed_loss_exits=None,confirmed_loss_pct=0,closed_trail=None,entry_followthrough=None,
             confirmed_profit_exits=None,closed_trail_entry_times=None,closed_trail_reentry_pause=0):
    rules=rules or Rules();specs=specs or {};funding=funding or {}
    if rules.leverage<=0 or (rules.margin_fraction is not None and not 0<rules.margin_fraction<=1):raise ValueError('Invalid leverage/margin fraction')
    if rules.margin_scope not in ('position','portfolio'):raise ValueError('Invalid margin scope')
    if rules.max_margin_fraction is not None and not 0<rules.max_margin_fraction<=1:raise ValueError('Invalid aggregate margin cap')
    entry_signals=entry_signals if entry_signals is not None else signals
    risk_schedule=risk_schedule or {}
    target_schedule=target_schedule or {}
    midline_exit_schedule=midline_exit_schedule or {}
    entry_setup_times=entry_setup_times or {}
    confirmed_entry_bands=confirmed_entry_bands or {}
    holding_exits=holding_exits or {}
    confirmed_loss_exits=confirmed_loss_exits or {}
    confirmed_profit_exits=confirmed_profit_exits or {}
    closed_trail=closed_trail or {}
    closed_trail_entry_times=closed_trail_entry_times or {}
    trail_reentry_after={}
    entry_followthrough=entry_followthrough or {}
    if profit_protection is not None:
        activation,locked_fraction=profit_protection
        if not 0<activation<1 or not 0<locked_fraction<1:
            raise ValueError('Invalid profit protection settings')
    best_close_move={}
    closed_trail_peaks={}
    midline_stop_counts={}
    marks=marks or {};mark_maps={s:{r['t']:r for r in rows} for s,rows in marks.items()}
    symbols=list(candles);maps={s:{r['t']:r for r in rows} for s,rows in candles.items()}
    cash=rules.initial_balance;positions={};trades=[];observed={};used=set();curve=[];last_exit={}
    ambiguous=0;max_positions=0;max_margin_use=0;max_gross_leverage=0;peak=rules.initial_balance;drawdown=0
    def close(symbol,reference,stamp,reason,scheduled_target=None):
        nonlocal cash
        p=positions.pop(symbol);exit_price=reference*(1-p['side']*rules.slippage_rate)
        last_exit[symbol]=stamp
        if reason=='closed_trail' and closed_trail_reentry_pause:
            trail_reentry_after[symbol,p['side']]=stamp+closed_trail_reentry_pause
        best_close_move.pop(symbol,None)
        closed_trail_peaks.pop(symbol,None)
        midline_stop_counts.pop(symbol,None)
        gross=p['side']*(exit_price-p['entry_price'])*p['quantity']
        exit_fee=exit_price*p['quantity']*rules.fee_rate
        cash+=p['margin']+gross-exit_fee
        trade=dict(p,exit_at=stamp,exit_reference=reference,exit_price=exit_price,exit_reason=reason,
                   fees=p['entry_fee']+exit_fee,gross_pnl=gross,net_pnl=gross-p['entry_fee']-exit_fee-p['funding_cost'])
        trade['slippage_cost']=p['quantity']*(abs(p['entry_price']-p['entry_reference'])+abs(exit_price-reference))
        if scheduled_target is not None:trade['exit_target_price']=scheduled_target
        trades.append(trade)
    def mark_at(symbol,row):return mark_maps.get(symbol,{}).get(row['t'],row)
    def guard_liquidation(symbol,price):
        if rules.leverage<=1:return
        p=positions[symbol];side=p['side'];quantity=p['quantity']
        mmr=float(specs.get(symbol,{}).get('mmr',.004))
        remaining=p['margin']+side*quantity*(price-p['entry_price'])
        required=quantity*price*(mmr+rules.fee_rate)
        if remaining<=required:
            raise ValueError(f'{symbol}: liquidation path uncertain at {iso(stamp)}; mark={price}, side={side}, initial_margin={p["initial_margin"]}, remaining={remaining}, required={required}; finer execution/mark data required')
    def target_for(symbol,position,stamp):
        schedule=target_schedule.get(symbol)
        if schedule is None:return position['target_price'],'take_profit'
        target=schedule[stamp]
        side=position['side']
        price=target*(1-side*rules.slippage_rate)
        quantity=position['quantity']
        gross=side*(price-position['entry_price'])*quantity
        costs=position['entry_fee']+price*quantity*rules.fee_rate+position['funding_cost']
        return (target if gross>costs else None),'scheduled_target'

    def midline_barrier(symbol,position,row,*,require_approach=True):
        level=midline_exit_schedule.get(symbol,{}).get(row['t'])
        if level is None:
            return None,None
        middle,slope=level
        side=position['side']
        previous=maps[symbol].get(row['t']-SMALL) if position['entry_at']<row['t'] else None
        approach=max(side*(row['o']-middle),side*(previous['c']-middle) if previous else 0)
        hard_stop=position['stop_price']
        if (require_approach and approach<=0) or (hard_stop is not None and side*(middle-hard_stop)<=0):
            return None,None
        price=middle*(1-side*rules.slippage_rate)
        quantity=position['quantity']
        net=(side*(price-position['entry_price'])*quantity-position['entry_fee']
             -price*quantity*rules.fee_rate-position['funding_cost'])
        if net<=0:
            return middle,'midline_stop'
        if side*slope<=0:
            return middle,'midline_take_profit'
        return None,None

    def protective_barrier(symbol,position,row):
        barrier,reason=midline_barrier(symbol,position,row)
        if barrier is None or (confirm_midline_stop and reason=='midline_stop'):
            barrier,reason=position['stop_price'],'stop_loss'
        peak=best_close_move.get(symbol,0)
        if profit_protection is not None and peak>=activation:
            side=position['side']
            protection=position['entry_price']*(1+side*peak*locked_fraction)
            if barrier is None or side*(protection-barrier)>0:
                return protection,'profit_protection'
        return barrier,reason

    def confirmed_loss_break(symbol, position, stamp):
        confirmation=confirmed_loss_exits.get(symbol,{}).get(stamp)
        if confirmation is None:
            return False
        close_price,middle=confirmation
        side=position['side']
        return (side*(close_price-middle)<0
                and side*(close_price/position['entry_price']-1)<-confirmed_loss_pct)

    def confirmed_profit_exit(symbol, position, row):
        side=position['side']
        if side not in confirmed_profit_exits.get(symbol,{}).get(row['t'],()):
            return False
        price=row['o']*(1-side*rules.slippage_rate)
        quantity=position['quantity']
        return (side*(price-position['entry_price'])*quantity
                -position['entry_fee']-price*quantity*rules.fee_rate-position['funding_cost'])>0

    def trail_retraced(symbol, position, stamp):
        config=closed_trail.get(symbol)
        if config is None:
            return False
        allowed_entries=closed_trail_entry_times.get(symbol)
        if allowed_entries is not None and position['signal_at'] not in allowed_entries:
            return False
        closes,activation,giveback=config
        if stamp not in closes:
            return False
        move=position['side']*(closes[stamp]/position['entry_price']-1)
        peak=max(closed_trail_peaks.get(symbol,0),move)
        closed_trail_peaks[symbol]=peak
        return peak>=activation and peak-move>=giveback

    def failed_followthrough(symbol, position, stamp):
        config=entry_followthrough.get(symbol,{}).get(position['side'])
        if config is None:
            return False
        elapsed,min_progress,max_loss=config
        if stamp-position['entry_at']!=elapsed:
            return False
        prev_close=maps[symbol][stamp-SMALL]['c']
        move=position['side']*(prev_close/position['entry_price']-1)
        return best_close_move.get(symbol,0)<min_progress and move<=-max_loss

    def intrabar(symbol,r):
        nonlocal ambiguous
        p=positions[symbol];side=p['side']
        mark=mark_at(symbol,r)
        guard_liquidation(symbol,mark['l'] if side==1 else mark['h'])
        barrier,barrier_reason=protective_barrier(symbol,p,r)
        hit_stop=barrier is not None and side*((r['l'] if side==1 else r['h'])-barrier)<=0
        target,target_reason=target_for(symbol,p,stamp)
        hit_target=target is not None and side*((r['h'] if side==1 else r['l'])-target)>=0
        if hit_stop and hit_target:ambiguous+=1
        if hit_stop or hit_target:
            close(symbol,barrier if hit_stop else target,r['t']+SMALL-1,
                  barrier_reason if hit_stop else target_reason,
                  target if not hit_stop and target_reason=='scheduled_target' else None)
            return True
        return False
    for stamp in range(start,end,SMALL):
        rows={s:maps[s][stamp] for s in symbols};closed=set();boundary=stamp//window*window
        for symbol in list(positions):
            r=rows[symbol];p=positions[symbol];side=p['side']
            rate=funding.get(symbol,{}).get(stamp)
            if rate is not None and p['entry_at']<stamp:
                cost=side*p['quantity']*mark_at(symbol,r)['o']*rate;p['margin']-=cost;p['funding_cost']+=cost
            guard_liquidation(symbol,mark_at(symbol,r)['o'])
            target,target_reason=target_for(symbol,p,stamp)
            barrier,barrier_reason=protective_barrier(symbol,p,r)
            reason=None
            hard_stop=p['stop_price']
            if hard_stop is not None and side*(r['o']-hard_stop)<=0:reason='stop_loss'
            elif barrier is not None and side*(r['o']-barrier)<=0:reason=barrier_reason
            elif midline_stop_counts.get(symbol,0)>=2:reason='midline_stop_confirmed'
            elif confirmed_loss_break(symbol,p,stamp):reason='hourly_loss_break'
            elif confirmed_profit_exit(symbol,p,r):reason='daily_rebound_take_profit'
            elif trail_retraced(symbol,p,stamp):reason='closed_trail'
            elif failed_followthrough(symbol,p,stamp):reason='no_followthrough'
            elif target is not None and side*(r['o']-target)>=0:reason=target_reason
            elif symbol in holding_exits:
                if side in holding_exits[symbol].get(boundary,()):reason='structure_break'
            elif signals[symbol].get(boundary)!=side:reason='signal_invalid'
            if reason:
                close(symbol,r['o'],stamp,reason,target if reason=='scheduled_target' else None)
                closed.add(symbol)
        for symbol in symbols:
            direction=entry_signals[symbol].get(boundary,0)
            if direction!=signals[symbol].get(boundary,0):continue
            if not direction or symbol in closed:continue
            if stamp<trail_reentry_after.get((symbol,direction),start):continue
            if (symbol in entry_setup_times and symbol in last_exit
                    and entry_setup_times[symbol][boundary]<last_exit[symbol]):
                continue
            key=(symbol,boundary,direction)
            if symbol in confirmed_entry_bands:
                band=confirmed_entry_bands[symbol].get(boundary)
                if band is None or stamp!=boundary:continue
                observed[key]=stamp
            else:
                band=None
                if key not in observed:observed[key]=stamp;continue
                if stamp<=observed[key]:continue
            if key in used or symbol in positions or len(positions)>=rules.max_positions:continue
            r=rows[symbol];entry=r['o']*(1+direction*rules.slippage_rate)
            if band is not None and not band[0]<=entry<=band[1]:continue
            spec=specs.get(symbol,{})
            ct=Decimal(str(spec.get('ctVal',1)));lot=Decimal(str(spec.get('lotSz','0.00000001')))
            equity_at_entry=cash+sum(p['margin']+p['side']*p['quantity']*(mark_at(s,rows[s])['o']-p['entry_price']) for s,p in positions.items())
            fraction=rules.margin_fraction/(len(symbols) if rules.margin_scope=='portfolio' else 1) if rules.margin_fraction is not None else None
            budget=equity_at_entry*fraction*rules.leverage if fraction is not None else rules.order_budget
            if rules.max_margin_fraction is not None:
                existing_margin=sum(p['margin'] for p in positions.values())
                mark_open=mark_at(symbol,r)['o']
                immediate_equity_cost_per_margin=rules.leverage*(rules.fee_rate+direction*(entry-mark_open)/entry)
                denominator=1+rules.max_margin_fraction*immediate_equity_cost_per_margin
                if denominator<=0:raise ValueError('Invalid opening cap denominator')
                allowance=max(0,(rules.max_margin_fraction*equity_at_entry-existing_margin)/denominator)
                budget=min(budget,allowance*rules.leverage)
            contracts=(Decimal(str(budget))/Decimal(str(entry))/ct/lot).to_integral_value(rounding=ROUND_FLOOR)*lot
            if contracts<Decimal(str(spec.get('minSz',lot))):continue
            quantity=float(contracts*ct);notional=quantity*entry;fee=notional*rules.fee_rate
            margin=notional/rules.leverage
            if cash<margin+fee:continue
            if 'tier_maxSz' in spec and contracts>Decimal(str(spec['tier_maxSz'])):raise ValueError('Position exceeds verified maintenance tier')
            risk=risk_schedule.get(symbol,{}).get(boundary,{})
            stop_pct=risk.get('stop_pct',rules.stop_pct);target_pct=risk.get('target_pct',rules.target_pct)
            if stop_pct is not None:stop_pct=float(stop_pct)
            if (stop_pct is not None and not 0<stop_pct<1) or (target_pct is not None and target_pct<=0):
                raise ValueError('Invalid stop/target')
            positions[symbol]=dict(symbol=symbol,side=direction,signal_at=boundary,observed_at=observed[key],entry_at=stamp,
                entry_reference=r['o'],entry_price=entry,quantity=quantity,contracts=float(contracts),notional=notional,margin=margin,initial_margin=margin,leverage=rules.leverage,equity_at_entry=equity_at_entry,
                entry_fee=fee,stop_price=None if stop_pct is None else entry*(1-direction*stop_pct),
                target_price=None if target_pct is None else entry*(1+direction*target_pct),funding_cost=0)
            cash-=margin+fee;used.add(key);max_positions=max(max_positions,len(positions))
            after_equity=cash+sum(p['margin']+p['side']*p['quantity']*(mark_at(s,rows[s])['o']-p['entry_price']) for s,p in positions.items())
            positions[symbol]['opening_margin_utilization_pct']=sum(p['margin'] for p in positions.values())/after_equity*100
        # Only after opening-time decisions may this bar's future high/low release cash or capacity.
        for symbol in list(positions):intrabar(symbol,rows[symbol])
        if confirm_midline_stop:
            for symbol,p in positions.items():
                row=rows[symbol]
                count=midline_stop_counts.get(symbol,0)
                middle,reason=midline_barrier(symbol,p,row,require_approach=count==0)
                if reason=='midline_stop' and p['side']*(row['c']-middle)<=0:
                    midline_stop_counts[symbol]=count+1
                else:
                    midline_stop_counts.pop(symbol,None)
        if profit_protection is not None or entry_followthrough:
            for symbol,p in positions.items():
                move=p['side']*(rows[symbol]['c']/p['entry_price']-1)
                best_close_move[symbol]=max(best_close_move.get(symbol,0),move)
        equity=cash+sum(p['margin']+p['side']*p['quantity']*(mark_at(s,rows[s])['c']-p['entry_price']) for s,p in positions.items())
        if equity<=0:raise ValueError('Non-positive account equity')
        max_margin_use=max(max_margin_use,sum(p['margin'] for p in positions.values())/equity*100)
        max_gross_leverage=max(max_gross_leverage,sum(p['quantity']*mark_at(s,rows[s])['c'] for s,p in positions.items())/equity)
        peak=max(peak,equity);drawdown=max(drawdown,(peak-equity)/peak)
        curve.append(dict(t=stamp+SMALL,equity=equity))
    for symbol in list(positions):close(symbol,maps[symbol][end-SMALL]['c'],end-1,'end_of_test')
    curve[-1]['equity']=cash;peak=max(peak,cash);drawdown=max(drawdown,(peak-cash)/peak)
    pnl=sum(t['net_pnl'] for t in trades)
    if not math.isclose(cash,rules.initial_balance+pnl,abs_tol=1e-7):raise AssertionError('Account cash does not reconcile')
    wins=[t['net_pnl'] for t in trades if t['net_pnl']>0];losses=[t['net_pnl'] for t in trades if t['net_pnl']<=0]
    return dict(initial_balance=rules.initial_balance,final_equity=cash,net_profit=pnl,return_pct=(cash/rules.initial_balance-1)*100,
        max_drawdown_pct=drawdown*100,trades=trades,trade_count=len(trades),winning_trades=len(wins),
        win_rate_pct=len(wins)/len(trades)*100 if trades else 0,profit_factor=sum(wins)/abs(sum(losses)) if sum(losses) else None,
        fees=sum(t['fees'] for t in trades),funding_cost=sum(t['funding_cost'] for t in trades),
        slippage_cost=sum(t['slippage_cost'] for t in trades),ambiguous_bars=ambiguous,max_positions=max_positions,max_margin_utilization_pct=max_margin_use,max_gross_leverage=max_gross_leverage,equity_curve=curve)
