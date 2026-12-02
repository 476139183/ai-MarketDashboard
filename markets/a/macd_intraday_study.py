#!/usr/bin/env python3
"""15分钟 MACD 回零轴研究，使用归档股票的事件收益，无账户操作。"""
import json
from statistics import mean

from daily_strategy import from_minutes
from macd_pullback import macd_lines
from validate_strategy import CACHE, ROOT


SOURCE = ROOT / '.cache/a-paper-research'
FEE = .0015
SLIPPAGE = .01


def events(rows, calendar, limit):
    """仅完整交易日，分钟信号收盘确认，下一根分钟开盘作买入代理。"""
    daily = {bar['date']: bar for bar in from_minutes(rows)}
    minutes = [bar for bar in rows if bar['time'][:10] in daily]
    lines = macd_lines([bar['close'] for bar in minutes])
    dates = {day: i for i, day in enumerate(calendar)}
    observed = set()
    for i in range(46, len(lines) - 1):
        bar, previous, following = minutes[i], minutes[i-1], minutes[i+1]
        day = bar['time'][:10]
        session = dates.get(day)
        if session is None or session == 0 or following['time'][:10] != day:
            continue
        dif, dea = lines[i]
        prev_dif, prev_dea = lines[i-1]
        if not (dif > dea > 0 and dif - dea > prev_dif - prev_dea
                and bar['close'] > previous['high'] and bar['volume'] > 0):
            continue
        entry = following['open'] + SLIPPAGE
        previous_day = daily.get(calendar[session-1])
        if not previous_day or following['volume'] <= 0 or not 0 < entry < previous_day['close'] * (1+limit) * .995:
            continue
        strict = (dif <= .0025 * bar['close']
                  and any(min(pair) >= .005 * old['close']
                          for pair, old in zip(lines[i-6:i-1], minutes[i-6:i-1])))
        recent = lines[i-12:i-1]
        relative = (0 < max(prev_dif, prev_dea) <= .0025 * previous['close']
                    and all(min(pair) > 0 for pair in lines[i-3:i])
                    and any(old_dif >= 2 * prev_dif and old_dea > 0 for old_dif, old_dea in recent))
        groups = ['relative_pullback' if relative else 'other_restarts']
        if strict:
            groups.append('strict_pullback')
        returns = {}
        for offset in (1, 4):
            j = session + offset
            if j >= len(calendar):
                continue
            exit_bar, prior = daily.get(calendar[j]), daily.get(calendar[j-1])
            if exit_bar and prior and exit_bar['volume'] > 0:
                price = exit_bar['open'] - SLIPPAGE
                if price > prior['close'] * (1-limit) * 1.005:
                    returns[str(offset)] = (price * (1-FEE) / (entry * (1+FEE)) - 1) * 100
        for group in groups:
            if (day, group) not in observed:
                observed.add((day, group))
                yield day, group, returns


def summarize(rows):
    result = {'events': len(rows)}
    for offset in ('1', '4'):
        returns = [r[offset] for r in rows if offset in r]
        result[offset] = dict(priced=len(returns),
                              mean_pct=round(mean(returns), 3) if returns else None,
                              positive_pct=round(100 * sum(r > 0 for r in returns) / len(returns), 2)
                              if returns else None)
    return result


def main():
    stocks = json.loads((CACHE / 'universe.json').read_text())['stocks']
    boards = {row['code']: row['board'] for row in stocks}
    calendar = [row['date'] for row in json.loads((CACHE / 'adjustment-index.json').read_text())]
    all_events, codes = [], set()
    for path in sorted(SOURCE.glob('*-2026-11-09.json')):
        code = path.name.split('-')[0]
        if code not in boards:
            continue
        limit = .3 if boards[code] == '北交所' else .2 if boards[code] in ('创业板', '科创板') else .1
        rows = json.loads(path.read_text())
        if rows:
            codes.add(code)
            all_events.extend(events(rows, calendar, limit))
    if not all_events:
        raise ValueError('缓存缺失或没有可评估的分钟信号')
    windows = {'aug_sep': ('2026-08-01', '2026-09-30'), 'oct_nov': ('2026-10-01', '2026-11-09')}
    results = {}
    for label, (start, end) in windows.items():
        results[label] = {
            key: summarize([row for day, group, row in all_events if start <= day <= end and group == key])
            for key in ('strict_pullback', 'relative_pullback', 'other_restarts')
        }
    print(json.dumps(dict(stocks=len(codes), first_signal=min(r[0] for r in all_events),
                          last_signal=max(r[0] for r in all_events), windows=windows, results=results),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
