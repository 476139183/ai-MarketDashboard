#!/usr/bin/env python3
"""全A技术指标历史对照。输出 JSON 至标准输出，不读取模拟账本。"""
from collections import defaultdict
import gzip
import json
from math import isfinite, sqrt

from adaptive_strategy import breadth_allowed
from macd_pullback import macd_lines
from market_scan import exclude_locked_signals
from paper_account import update_account
from portfolio import period_metrics
from selection_study import ranked_signals
from validate_strategy import CACHE, ROOT, audit_account, load_histories


START = '2026-01-01'
PERIODS = {
    'jan_jun': (START, '2026-06-30'),
    'jul_oct': ('2026-07-01', '2026-10-31'),
    'november': ('2026-11-01', '2026-11-30'),
}


def valid_segments(bars, sessions):
    """每段只含连续有效的市场交易日日线，停牌、缺口后重新预热。"""
    segment = []
    previous = -2
    for bar in bars:
        index = sessions.get(bar['date'])
        op, high, low, close, volume = (bar[key] for key in ('open', 'high', 'low', 'close', 'volume'))
        valid = (index is not None and all(isfinite(x) for x in (op, high, low, close, volume))
                 and volume > 0 and 0 < low <= min(op, close) <= max(op, close) <= high)
        if not valid or index != previous + 1:
            if segment:
                yield segment
            segment = []
        if valid:
            segment.append(bar)
            previous = index
        else:
            previous = -2
    if segment:
        yield segment


def band_position(closes):
    middle = sum(closes) / 20
    deviation = sqrt(sum((price - middle) ** 2 for price in closes) / 20)
    width = 4 * deviation
    if width == 0:
        return None, 0.0
    return 0.5 + (closes[-1] - middle) / width, 0.6 * width / middle


def above(before, after, level):
    return before <= level < after


def indicator_events(bars):
    """布林 20×2、MACD 12/26/9、OBV 对其 MA30，全部按收盘计算。"""
    closes = [bar['close'] for bar in bars]
    lines = macd_lines(closes)
    if not lines:
        return
    volumes = [bar['volume'] for bar in bars]
    obv = [0]
    for previous, close, volume in zip(closes, closes[1:], volumes[1:]):
        obv.append(obv[-1] + ((close > previous) - (close < previous)) * volume)
    first_signal_index = 34
    before, _ = band_position(closes[first_signal_index - 20:first_signal_index])
    for i in range(first_signal_index, len(bars)):
        position, width = band_position(closes[i-19:i+1])
        previous, before = before, position
        if previous is None or position is None or bars[i]['date'] < START:
            continue
        dif, dea = lines[i]
        previous_dif, previous_dea = lines[i-1]
        macd_up = dif > dea and dif - dea > previous_dif - previous_dea
        mid = above(previous, position, .5)
        lower = above(previous, position, 0) and macd_up
        confirmed_mid = mid and macd_up and obv[i] > sum(obv[i-29:i+1]) / 30
        upper_exit = position < 1 <= previous
        mid_exit = position < .5 <= previous
        if mid or lower or upper_exit or mid_exit:
            yield i, {
                'mid': mid,
                'lower': lower,
                'confirmed_mid': confirmed_mid,
                'both': lower or confirmed_mid,
                'exit': '布林跌破中轨' if mid_exit else '布林跌回上轨内' if upper_exit else None,
                'percent_b': position,
                'scaled_width': width,
            }


def build_band_signals(histories, metadata, calendar):
    sessions = {day: i for i, day in enumerate(calendar)}
    candidates, exits = defaultdict(list), defaultdict(dict)
    for code, bars in histories.items():
        for segment in valid_segments(bars, sessions):
            for index, event in indicator_events(segment):
                day = segment[index]['date']
                if event['exit']:
                    exits[day][code] = event['exit']
                if not (event['mid'] or event['lower']):
                    continue
                accepted, _ = exclude_locked_signals([{'code': code}],
                                                     {code: segment[index-1:index+1]}, metadata)
                if accepted:
                    turnover = sum(b['close'] * b['volume'] for b in segment[index-19:index+1]) / 20
                    candidates[day].append(dict(event, code=code, turnover=turnover))
    return candidates, exits


def band_signals(candidates, dates, profile):
    signals = []
    for day in sorted(dates):
        rows = [row for row in candidates.get(day, []) if row[profile]]
        rows.sort(key=lambda row: (-row['turnover'], row['code']))
        signals.append({'signal_date': day, 'stocks': rows[:5], 'eligible_count': len(rows)})
    return signals


def summarize(state, signals):
    audit = audit_account(state)
    return {
        'whole_period': state['performance'],
        'periods': {key: period_metrics(state['curve'], *period) for key, period in PERIODS.items()},
        'monthly': state['monthly'],
        'months_at_5pct': state['completed_months_at_target'],
        'completed_months': state['completed_months'],
        'candidate_events': sum(signal['eligible_count'] for signal in signals),
        'signal_days': sum(signal['eligible_count'] > 0 for signal in signals),
        'buys': sum(event['side'] == 'buy' for event in state['events']),
        'closed_trades': audit['closed_trades'],
        'open_positions': audit['open_positions'],
        'win_rate_pct': audit['win_rate_pct'],
    }


def main():
    universe = json.loads((CACHE / 'universe.json').read_text())
    metadata = {stock['code']: stock for stock in universe['stocks']}
    histories = {code: bars for code, bars in load_histories().items() if code in metadata and bars}
    calendar = [row['date'] for row in json.loads((CACHE / 'adjustment-index.json').read_text())]
    breadth = json.loads((CACHE / 'breadth-valid.json').read_text())
    allowed = {day for day in breadth_allowed(breadth, calendar) if day >= START}
    with gzip.open(CACHE / 'selection-candidates.json.gz', 'rt') as input_file:
        original = {day: rows for day, rows in json.load(input_file).items() if day in allowed}
    by_date = {code: {bar['date']: i for i, bar in enumerate(bars)} for code, bars in histories.items()}
    high_volume = {}
    for day, rows in original.items():
        high_volume[day] = []
        for row in rows:
            code = row['code']
            i = by_date[code][day]
            bars = histories[code]
            if bars[i]['volume'] > max(bar['volume'] for bar in bars[i-3:i]):
                high_volume[day].append(row)
    del by_date
    bands, exits = build_band_signals(histories, metadata, calendar)
    all_days = {day for day in calendar if day >= START}
    original_signals = ranked_signals(original, calendar, 'breakout_desc')
    mid_confirmed = band_signals(bands, allowed, 'confirmed_mid')
    profiles = {
        'baseline': (original_signals, None),
        'breakout_high_volume': (ranked_signals(high_volume, calendar, 'breakout_desc'), None),
        'bands_original': (band_signals(bands, all_days, 'both'), exits),
        'bands_breadth': (band_signals(bands, allowed, 'both'), exits),
        'bands_lower': (band_signals(bands, allowed, 'lower'), exits),
        'bands_mid': (mid_confirmed, exits),
        'bands_price_only': (band_signals(bands, allowed, 'mid'), exits),
        'bands_mid_trend_exit': (mid_confirmed, None),
    }
    results = {}
    for label, (signals, exit_signals) in profiles.items():
        results[label] = {}
        for fee in (.0015, .003):
            exit_policy = 'breadth_trend' if exit_signals is None else 'research_signals'
            state = update_account(None, histories, metadata, calendar, signals, {}, START,
                                   historical_research=True, exit_policy=exit_policy,
                                   breadth=breadth, fee=fee, research_exit_signals=exit_signals)
            results[label][str(fee)] = summarize(state, signals)
    pinned = json.loads((ROOT / 'markets/a/original-market-risk-study.json').read_text())
    benchmark = pinned['results']['breakout_desc__breadth_trend']
    assert results['baseline']['0.0015']['whole_period'] == benchmark['year'], '原基准复算不符'
    assert results['baseline']['0.0015']['periods']['jul_oct'] == benchmark['check_jul_oct'], '原分段复算不符'
    print(json.dumps({
        'start_date': START, 'data_as_of': calendar[-1], 'listed': universe['listed'],
        'eligible_universe': len(metadata), 'histories': len(histories),
        'sessions': len(all_days), 'breadth_allowed_sessions': len(allowed),
        'execution_enabled': False, 'results': results,
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
