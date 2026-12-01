"""As-of daily research for pullbacks above the MACD zero line."""

ADVANCE_SESSIONS = 3
ADVANCE_FRACTION = .05
BREAKOUT_SESSIONS = 3


def _ema(values, window):
    seed = sum(values[:window]) / window
    result = [None] * (window - 1) + [seed]
    for value in values[window:]:
        previous = result[-1]
        result.append(previous + (value - previous) * 2 / (window + 1))
    return result


def macd_lines(closes):
    """Match the chart's simple-mean seeds for EMA12, EMA26 and DEA9."""
    if len(closes) < 34:
        return []
    dif = [fast - slow for fast, slow in zip(_ema(closes, 12)[25:], _ema(closes, 26)[25:])]
    return [(None, None)] * 25 + list(zip(dif, _ema(dif, 9)))


def classify(rows):
    """Use completed, validated bars. A breakout can only confirm a prior watch."""
    if len(rows) < 42:
        return None
    closes = [float(row['close']) for row in rows]
    lines = macd_lines(closes)
    last = len(rows) - 1
    dif, dea = lines[last]
    high, low = (float(rows[last][key]) for key in ('high', 'low'))
    if dif <= 0 or dea <= 0 or high == low or float(rows[last]['volume']) <= 0:
        return None

    def above_zero(index):
        return all(value > 0 for value in lines[index])

    def volume(index):
        return float(rows[index]['volume'])

    observation = dict(dif=round(dif, 4), dea=round(dea, 4), execution_enabled=False)
    for index in range(last, last - BREAKOUT_SESSIONS - 1, -1):
        prior = index - 1
        support = float(rows[prior]['low'])
        if not (above_zero(prior) and above_zero(index)
                and closes[prior] >= closes[prior - ADVANCE_SESSIONS] * (1 + ADVANCE_FRACTION)
                and closes[index] < closes[prior] and 0 < volume(index) < volume(prior)
                and float(rows[index]['low']) >= support):
            continue
        resistance = max(float(row['high']) for row in rows[index - ADVANCE_SESSIONS:index])
        intervening = range(index + 1, last + 1)
        if any(not above_zero(i) or closes[i] < support or volume(i) <= 0 for i in intervening):
            continue
        if any(closes[i] > resistance for i in range(index + 1, last)):
            continue
        info = dict(observation, pullback_date=rows[index]['date'], support=support, resistance=resistance,
                    pullback_volume_ratio=round(volume(index) / volume(prior), 3),
                    intraday_undercut=any(float(rows[i]['low']) < support for i in intervening))
        if closes[last] <= resistance:
            if last - index < BREAKOUT_SESSIONS:
                return dict(info, state='pullback')
            continue
        if volume(last) > volume(index):
            return dict(info, state='restart', breakout_volume_ratio=round(volume(last) / volume(index), 3))

    prior_high = max(float(row['high']) for row in rows[-6:-1])
    if not above_zero(last - 1) and closes[last] > prior_high and 0 < volume(last - 1) < volume(last):
        return dict(observation, state='zero_cross', resistance=prior_high,
                    breakout_volume_ratio=round(volume(last) / volume(last - 1), 3))
    return None
