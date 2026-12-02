"""Research replay for OKX NVDA perpetuals with 30-minute or hourly pullback entries."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from statistics import median

from crypto_bollinger_cost import HOUR, wilder
from crypto_ema_replay import Rules, download, ema, iso, request, strategy_signals
from crypto_replay_engine import SMALL, STEP, simulate

SYMBOL = 'NVDA'
HALF_HOUR = HOUR // 2
MAX_RECLAIM_DISTANCE = .005
MIN_MIDLINE_ROOM = .003
PROFIT_PROTECTION = (.01, .5)


def entry_indicators(rows):
    closes = [row['c'] for row in rows]
    ema20 = ema(closes, 20)
    dif = [fast - slow for fast, slow in zip(ema(closes, 12), ema(closes, 26))]
    histogram = [line - signal for line, signal in zip(dif, ema(dif, 9))]
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gains = [None] + wilder([max(change, 0) for change in changes], 14)
    losses = [None] + wilder([max(-change, 0) for change in changes], 14)
    k = d = 50
    result = []
    for index, row in enumerate(rows):
        if index >= 8:
            sample = rows[index-8:index+1]
            high = max(bar['h'] for bar in sample)
            low = min(bar['l'] for bar in sample)
            rsv = 100 * (row['c'] - low) / (high - low) if high > low else 50
            k = (2*k + rsv) / 3
            d = (2*d + k) / 3
        total = (gains[index] or 0) + (losses[index] or 0)
        rsi = 100 * gains[index] / total if total else 50
        result.append(dict(ema20=ema20[index], k=k, d=d, j=3*k-2*d, rsi=rsi, macd=histogram[index]))
    return result


def pullback_signals(rows, indicators, trend, start, end, *, period=HOUR):
    entries, setups = {}, {}
    pending = {}
    for index in range(60, len(rows)):
        row, prior = rows[index], rows[index-1]
        close_at = row['t'] + period
        if close_at >= end:
            break
        now, previous = indicators[index], indicators[index-1]
        level = previous['ema20']
        for side, extreme in ((1, row['l']), (-1, row['h'])):
            if side in pending and index - pending[side] > 2:
                del pending[side]
            if side*(prior['c']-level)>0 and side*(extreme-level)<=0:
                pending.setdefault(side, index)
        side = trend.get(close_at // STEP * STEP, 0)
        if close_at < start or side not in pending:
            continue
        distance = side*(row['c']/level-1)
        if not 0 < distance <= .015 or side*(row['c']-row['o'])<=0:
            continue
        votes = (
            side*(now['k']-now['d'])>0 and side*(now['j']-previous['j'])>0,
            0 < side*(now['rsi']-50) <= 20,
            side*(now['macd']-previous['macd'])>0,
        )
        if sum(votes) >= 2:
            entries[close_at] = side
            setups[close_at] = rows[pending.pop(side)]['t']
    return entries, setups


def midline_schedule(hourly, start, end):
    hour_levels = {}
    for i in range(20, len(hourly)):
        old_middle = sum(row['c'] for row in hourly[i-20:i]) / 20
        middle = sum(row['c'] for row in hourly[i-19:i+1]) / 20
        hour_levels[hourly[i]['t']+HOUR] = middle, middle-old_middle
    return {stamp: hour_levels[stamp//HOUR*HOUR] for stamp in range(start, end, SMALL)}


def fast_reclaim_signals(fast, half_hourly, trend, end, *, hold=False, volume=False, volume_multiple=1.2):
    levels = {row['t']+HALF_HOUR: level for row, level in
              zip(half_hourly, ema([row['c'] for row in half_hourly], 20))}
    directions, setups, bands = {}, {}, {}
    pending = None
    for i in range(1, len(fast)):
        previous,row=fast[i-1:i+1]
        stamp = row['t']
        side = trend[stamp//STEP*STEP]
        if pending and (side != pending[0] or stamp >= pending[1]+HALF_HOUR):
            pending = None
        if not side:
            continue
        level = levels[stamp//HALF_HOUR*HALF_HOUR]
        extreme = row['l'] if side == 1 else row['h']
        if not pending and side*(previous['c']-level)>0 and side*(extreme-level)<=0:
            pending = side, stamp, level
        if not pending:
            continue
        _, setup_time, anchor = pending
        if side*(row['c']-anchor)<=0 or side*(row['c']-row['o'])<=0:
            continue
        pending = None
        if volume:
            typical_volume = median(bar['v'] for bar in fast[i-12:i]) if i>=12 else 0
            if typical_volume<=0 or row['v']<volume_multiple*typical_volume:
                continue
        confirmation=row
        if hold:
            if i+1>=len(fast):
                continue
            confirmation=fast[i+1]
            extreme=confirmation['l'] if side==1 else confirmation['h']
            if side*(extreme-anchor)<0:
                continue
        order_at = confirmation['t'] + 2*SMALL
        if order_at >= end or trend[order_at//STEP*STEP] != side:
            continue
        distance = side*(confirmation['c']/anchor-1)
        if not 0<distance<=MAX_RECLAIM_DISTANCE:
            continue
        directions[order_at], setups[order_at] = side, setup_time
        bands[order_at] = tuple(sorted((anchor, anchor*(1+side*MAX_RECLAIM_DISTANCE))))
    return directions, setups, bands


def midline_room_bands(directions, bands, midlines):
    eligible = {}
    for stamp, (low, high) in bands.items():
        middle,_ = midlines[stamp]
        side = directions[stamp]
        if side==1:
            low = max(low, middle*(1+MIN_MIDLINE_ROOM))
        else:
            high = min(high, middle*(1-MIN_MIDLINE_ROOM))
        if low<=high:
            eligible[stamp] = low,high
    return eligible


def replay(fast, slow, hourly, spec, start, end, *, half_hourly=None, fast_reclaim=False,
           optimize=False, rules=None):
    trend = strategy_signals(slow, start//STEP*STEP, end)
    period = HOUR if half_hourly is None else HALF_HOUR
    entry_rows = hourly if half_hourly is None else half_hourly
    entry_trend = {t: trend[t//STEP*STEP] for t in range(start//period*period, end, period)}
    entries, setups = pullback_signals(entry_rows, entry_indicators(entry_rows), trend, start, end, period=period)
    midlines = midline_schedule(hourly, start, end)
    common = dict(candles={SYMBOL: fast}, start=start, end=end, specs={SYMBOL: spec},
                  rules=replace(rules or Rules(), target_pct=None),
                  midline_exit_schedule={SYMBOL: midlines})
    result = dict(
        start=iso(start), end=iso(end), entry_minutes=period//60000, entry_signals=entries, setup_times=setups,
        baseline=simulate(**common, signals={SYMBOL: trend}),
        pullback=simulate(**common, signals={SYMBOL: entry_trend}, window=period,
                          entry_signals={SYMBOL: entries}, entry_setup_times={SYMBOL: setups}),
    )
    if fast_reclaim:
        if half_hourly is None:
            raise ValueError('5-minute reclaim requires the completed 30-minute candles')
        directions, setup_times, bands = fast_reclaim_signals(fast, half_hourly, trend, end)
        holding_trend = {t: trend[t//STEP*STEP] for t in range(start, end, SMALL)}
        result['fast_reclaim'] = simulate(
            **common, signals={SYMBOL: holding_trend}, window=SMALL, entry_signals={SYMBOL: directions},
            entry_setup_times={SYMBOL: setup_times}, confirmed_entry_bands={SYMBOL: bands},
        )
        result['fast_reclaim_setups'] = setup_times
        result['fast_reclaim_bands'] = bands
        result['fast_reclaim_signals'] = directions
        if optimize:
            variants = {
                'price_only': (directions, setup_times, bands),
                'hold': fast_reclaim_signals(fast, half_hourly, trend, end, hold=True),
                'volume': fast_reclaim_signals(fast, half_hourly, trend, end, volume=True),
                'volume_hold': fast_reclaim_signals(fast, half_hourly, trend, end, volume=True, hold=True),
            }
            for name, (signals, setups, prices) in variants.items():
                settings = dict(signals={SYMBOL: holding_trend}, window=SMALL, entry_signals={SYMBOL: signals},
                                entry_setup_times={SYMBOL: setups}, confirmed_entry_bands={SYMBOL: prices})
                if name!='price_only':
                    result[name] = simulate(**common, **settings)
                if name!='volume_hold':
                    result[name+'_protected'] = simulate(**common, **settings, profit_protection=PROFIT_PROTECTION)
                if name in ('volume','volume_hold'):
                    result[name+'_confirmed_stop'] = simulate(**common, **settings, confirm_midline_stop=True)
                if name=='volume':
                    settings['confirmed_entry_bands'] = {SYMBOL: midline_room_bands(signals, prices, midlines)}
                    result['volume_midline_room'] = simulate(**common, **settings)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', required=True, type=int, help='UTC epoch milliseconds, aligned to 5m')
    parser.add_argument('--end', required=True, type=int, help='UTC epoch milliseconds, aligned to 5m')
    parser.add_argument('--entry-minutes', choices=(30, 60), default=60, type=int)
    parser.add_argument('--fast-reclaim', action='store_true', help='Add the 5m reclaim with a 30m EMA price band')
    parser.add_argument('--optimize', action='store_true', help='Compare hold, volume, and profit protection variants')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    start, end = args.start, args.end
    if start >= end or start % SMALL or end % SMALL:
        parser.error('The replay requires an increasing, 5-minute-aligned window')
    if args.fast_reclaim and args.entry_minutes != 30:
        parser.error('--fast-reclaim requires --entry-minutes 30')
    if args.optimize and not args.fast_reclaim:
        parser.error('--optimize requires --fast-reclaim')
    fast, fast_source = download(SYMBOL, '5m', SMALL, start, end)
    slow, slow_source = download(SYMBOL, '4H', STEP, start//STEP*STEP-120*STEP, end//STEP*STEP)
    hourly, hour_source = download(SYMBOL, '1H', HOUR, start//HOUR*HOUR-120*HOUR, end//HOUR*HOUR)
    spec, = request('public/instruments', {'instType': 'SWAP', 'instId': 'NVDA-USDT-SWAP'})
    half_hourly = None
    sources = [fast_source, slow_source, hour_source]
    if args.entry_minutes == 30:
        half_hourly, source = download(SYMBOL, '30m', HALF_HOUR,
                                       start//HALF_HOUR*HALF_HOUR-120*HALF_HOUR, end//HALF_HOUR*HALF_HOUR)
        sources.append(source)
    result = replay(fast, slow, hourly, spec, start, end, half_hourly=half_hourly,
                    fast_reclaim=args.fast_reclaim, optimize=args.optimize)
    result['sources'] = sources
    result['spec'] = {key: spec[key] for key in ('instId', 'ctVal', 'lotSz', 'minSz')}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
