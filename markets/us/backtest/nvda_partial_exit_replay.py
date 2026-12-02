"""Partial exits for NVDA swing trades with the original structure exit for the remainder."""
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR
import math

from crypto_replay_engine import SMALL, STEP
from nvda_trend_hold_replay import DAY, HOUR


def hourly_profit_breaks(trade, levels):
    """Yield completed hourly closes that cross the midline against the position."""
    yield from midline_profit_breaks(trade,levels,HOUR)


def midline_profit_breaks(trade, levels, period):
    start, finish, side = (trade[key] for key in ('entry_at', 'exit_at', 'side'))
    for stamp in range((start//period+1)*period, finish, period):
        close, middle = levels[stamp]
        prior_close, prior_middle = levels[stamp-period]
        if stamp-period <= start:
            prior_close = trade['entry_price']
        if side*(prior_close-prior_middle)>0 and side*(close-middle)<=0:
            yield stamp


def recovered_midline(fast, levels, side, start, deadline, period=HOUR):
    for close_at in range(start+SMALL,deadline+SMALL,SMALL):
        _, middle = levels[close_at//period*period]
        if side*(fast[close_at-SMALL]['c']-middle)>0:
            return True
    return False


def replay_partial_exit(base, fast, slow, levels, funding, marks, rules, spec, *, mode, recovery_minutes=30,
                        four_hour_levels=None, trend_sides=None, min_partial_return=None, daily_profit_reductions=None,
                        require_profitable_second_leg=False):
    """Revalue the original single-position trades after reducing up to half.

    Entry fills are fixed; the remainder still occupies the position slot until
    the original exit. The funding settlement at a partial-exit timestamp
    occurs before the exit. The saved funding starts at the next settlement.
    """
    if mode not in ('swing_profit_8pct', 'hourly_midline', 'split_midline',
                    'split_four_hour_midline', 'split_trend_midline', 'split_entry_trend_midline'):
        raise ValueError('Unknown partial exit mode')
    split = mode.startswith('split_')
    higher = mode in ('split_four_hour_midline','split_trend_midline','split_entry_trend_midline')
    adaptive = mode=='split_trend_midline'
    locked = mode=='split_entry_trend_midline'
    min_partial_return=min_partial_return or {}
    daily_profit_reductions=daily_profit_reductions or {}
    if (higher and four_hour_levels is None) or ((adaptive or locked) and trend_sides is None):
        raise ValueError('Higher-timeframe partial exit requires confirmed trend data')
    if split and (recovery_minutes<=0 or recovery_minutes%5):
        raise ValueError('Recovery window must be a positive multiple of five minutes')
    if base['max_positions']>1 or rules.margin_fraction is not None or rules.leverage!=1:
        raise ValueError('Partial overlay requires a single fixed-notional 1x position')
    lot, contract_value, minimum = (Decimal(spec[key]) for key in ('lotSz','ctVal','minSz'))
    settled = sorted(funding)
    close_at = {row['t']+STEP:row['c'] for row in slow}
    unrealized_delta, realized_delta = defaultdict(float), defaultdict(float)
    trades = []
    for trade in base['trades']:
        start, finish, side, entry = (trade[key] for key in ('entry_at','exit_at','side','entry_price'))
        initial = Decimal(str(trade['contracts']))
        half = (initial/2/lot).to_integral_value(rounding=ROUND_FLOOR)*lot
        first = (initial/4/lot).to_integral_value(rounding=ROUND_FLOOR)*lot if split else half
        if first<minimum or initial-half<minimum:
            trades.append(dict(trade, partial_pnl=trade['net_pnl']))
            continue
        times = settled[bisect_right(settled,start):bisect_right(settled,finish)]
        paid = [0.]
        for t in times:
            paid.append(paid[-1]+side*marks[t]['o']*funding[t])
        if mode=='swing_profit_8pct':
            candidates = ((t,STEP) for t in range((start//STEP+1)*STEP,finish,STEP)
                          if side*(close_at[t]/entry-1)>=.08)
        elif higher and (not locked or trend_sides.get(start//HOUR*HOUR)==side):
            four_hour = ((t,STEP) for t in midline_profit_breaks(trade,four_hour_levels,STEP)
                         if not adaptive or trend_sides.get(t)==side)
            hour = ((t,HOUR) for t in hourly_profit_breaks(trade,levels)
                    if adaptive and trend_sides.get(t)!=side)
            candidates = sorted([*four_hour,*hour])
        else:
            candidates = ((t,HOUR) for t in hourly_profit_breaks(trade,levels))
        if daily_profit_reductions:
            daily_candidates=[t for t in range((start//DAY+1)*DAY,finish,DAY)
                              if side in daily_profit_reductions.get(t,())]
            candidates=sorted([*candidates,*((t,DAY) for t in daily_candidates)],key=lambda p:(p[0],-p[1]))
        else:
            daily_candidates=[]
        entry_fee_per_unit = trade['entry_fee']/trade['quantity']

        def profitable_partial(at):
            fill = fast[at]['o']*(1-side*rules.slippage_rate)
            prior_funding = paid[bisect_right(times,at)]
            net_per_unit = side*(fill-entry)-entry_fee_per_unit-fill*rules.fee_rate-prior_funding
            return net_per_unit>0 and net_per_unit/entry>=min_partial_return.get(side,0)

        for stamp,period in candidates:
            if profitable_partial(stamp):
                break
        else:
            trades.append(dict(trade, partial_pnl=trade['net_pnl']))
            continue

        first_quantity=float((half if period==DAY else first)*contract_value)
        pending_legs = [(stamp,first_quantity)]
        deadline = stamp+recovery_minutes*60000
        recovery_levels=four_hour_levels if period==STEP else levels
        if (split and period!=DAY and half-first>=minimum and deadline<finish
                and not recovered_midline(fast,recovery_levels,side,stamp,deadline,period)
                and (not require_profitable_second_leg or profitable_partial(deadline))):
            pending_legs.append((deadline,float((half-first)*contract_value)))
        if split and period!=DAY and len(pending_legs)==1 and half-first>=minimum:
            top_up=next((t for t in daily_candidates if t>stamp and profitable_partial(t)),None)
            if top_up is not None:
                pending_legs.append((top_up,float((half-first)*contract_value)))
        adjustment = 0.
        legs = []
        for leg_at,quantity in pending_legs:
            fill = fast[leg_at]['o']*(1-side*rules.slippage_rate)
            fee = quantity*fill*rules.fee_rate
            prior_funding = paid[bisect_right(times,leg_at)]
            net = quantity*(side*(fill-entry)-entry_fee_per_unit-prior_funding)-fee
            fraction = quantity/trade['quantity']
            adjustment += (quantity*(side*(fill-trade['exit_price'])+paid[-1]-prior_funding)-fee
                           +fraction*(trade['fees']-trade['entry_fee']))
            for t in range(leg_at,finish//SMALL*SMALL,SMALL):
                saved_funding = paid[bisect_right(times,t)]-prior_funding
                unrealized_delta[t+SMALL] += quantity*(side*(fill-fast[t]['c'])+saved_funding)-fee
            legs.append(dict(at=leg_at,quantity=quantity,fill=fill,net_pnl=net))
        realized_delta[finish//SMALL*SMALL+SMALL] += adjustment
        trades.append(dict(trade, partial_at=legs[0]['at'], partial_price=legs[0]['fill'],
                           partial_quantity=sum(leg['quantity'] for leg in legs),
                           partial_leg_net=sum(leg['net_pnl'] for leg in legs), partial_legs=legs,
                           partial_pnl=trade['net_pnl']+adjustment,
                           **({'partial_period_minutes':period//60000} if higher else {})))

    realized, peak, drawdown = 0., rules.initial_balance, 0.
    curve = []
    for point in base['equity_curve']:
        t = point['t']
        realized += realized_delta[t]
        equity = point['equity']+realized+unrealized_delta[t]
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak)
        curve.append(dict(t=t,equity=equity))
    net = sum(t['partial_pnl'] for t in trades)
    if not math.isclose(curve[-1]['equity'],rules.initial_balance+net,abs_tol=1e-7):
        raise AssertionError('Partial replay equity does not reconcile')
    return dict(net_profit=net, return_pct=net/rules.initial_balance*100, max_drawdown_pct=drawdown*100,
                average_position_return_pct=(sum(t['partial_pnl']/t['notional']*100 for t in trades)/len(trades)
                                             if trades else 0),
                trades=trades, partial_count=sum('partial_at' in t for t in trades),
                second_leg_count=sum(len(t.get('partial_legs',()))==2 for t in trades), equity_curve=curve)
