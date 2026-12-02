#!/usr/bin/env python3
"""Forward paper trial of the frozen NVDA rules, with per-instrument OKX ledgers."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import time

from crypto_ema_replay import SMALL, STEP, normalize_candles
from nvda_optimized_replay import replay_nvda_optimized
from nvda_pullback_replay import HALF_HOUR, HOUR
from nvda_trend_agent import DAY
from okx_contracts import fetch_public

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CACHE = ROOT / '.cache' / 'frozen-forward-paper'
GROUPS = {'us_equity_swap': ['NVDA'], 'crypto_swap': ['BTC', 'ETH', 'SOL']}
SYMBOLS = [symbol for group in GROUPS.values() for symbol in group]
REVISION = 'afe5e61ba075c714bcc1828c835908cc2e210f40'
RULE_FILES = (
    HERE / 'crypto_ema_replay.py', HERE / 'crypto_replay_engine.py',
    HERE / 'crypto_strategy_experiments.py', HERE / 'crypto_bollinger_cost.py',
    HERE / 'nvda_optimized_replay.py', HERE / 'nvda_partial_exit_replay.py',
    HERE / 'nvda_pullback_replay.py', HERE / 'nvda_trend_agent.py',
    HERE / 'nvda_trend_hold_replay.py', HERE.parent / 'dashboard' / 'paper_trading.py',
    HERE.parent / 'dashboard' / 'contract_radar.py',
)
BARS = (
    ('5m', SMALL, 0), ('30m', HALF_HOUR, 120), ('1H', HOUR, 24),
    ('4H', STEP, 120), ('1Dutc', DAY, 80),
)


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    pending = path.with_suffix('.tmp')
    pending.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    pending.replace(path)


def utc(stamp):
    return datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat()


def frozen_config(cache, now):
    path = cache / 'config.json'
    signatures = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in RULE_FILES}
    if path.exists():
        config = read(path)
        if (config['rule_hashes'] != signatures or config['revision'] != REVISION
                or config['groups'] != GROUPS):
            raise ValueError('冻结规则或标的发生变化，暂停更新原模拟账本')
        return config
    config = dict(revision=REVISION, frozen_at=now, starts_at=(now // SMALL + 1) * SMALL,
                  exchange='OKX', groups=GROUPS, rule_hashes=signatures)
    write(path, config)
    return config


class PublicData:
    def __init__(self, instrument, fetch=fetch_public):
        self.instrument = instrument
        self.fetch = fetch

    def public(self, path, **params):
        return self.fetch(path, dict(instId=self.instrument, **params))

    def spec(self):
        rows = self.public('public/instruments', instType='SWAP')
        for row in rows:
            if (row['instId'] == self.instrument and row['state'] == 'live'
                    and row['ctType'] == 'linear' and row['settleCcy'] == 'USDT'):
                return {key: row[key] for key in ('ctVal', 'lotSz', 'minSz')}
        raise ValueError('未取得可模拟的 USDT 线性永续合约规格')

    def history(self, path, start, end, *, bar, limit):
        raw, cursor = [], end
        while cursor > start:
            batch = self.public(path, bar=bar, limit=limit, after=cursor)
            if not batch:
                break
            oldest = min(int(row[0]) for row in batch)
            if oldest >= cursor:
                raise ValueError('K 线历史分页没有前进')
            raw.extend(batch)
            cursor = oldest
        return raw

    def candles(self, bar, period, start, end):
        return normalize_candles(
            self.history('market/history-candles', start, end, bar=bar, limit=100), period, start, end,
        )

    def funding(self, start, end):
        current, = self.public('public/funding-rate')
        previous = int(current['prevFundingTime'])
        rates = {}
        cursor = end + 1
        while cursor > start:
            batch = self.public('public/funding-rate-history', limit=100, after=cursor)
            if not batch:
                raise ValueError('资金费历史缺失')
            oldest = min(int(row['fundingTime']) for row in batch)
            if oldest >= cursor:
                raise ValueError('资金费历史分页没有前进')
            for row in batch:
                stamp = int(row['fundingTime'])
                if start <= stamp < end:
                    rates[stamp] = float(row['realizedRate'])
            cursor = oldest
        if start <= previous < end and previous not in rates:
            raise ValueError('最新已结算资金费尚不可核对')
        return rates

    def marks(self, stamps):
        if not stamps:
            return []
        start, end = min(stamps), max(stamps) + SMALL
        raw = self.history('market/history-mark-price-candles', start, end, bar='5m', limit=100)
        marks = {int(row[0]): dict(t=int(row[0]), **dict(zip('ohlc', map(float, row[1:5]))))
                 for row in raw if len(row) == 6 and row[5] == '1'}
        if not stamps <= marks.keys():
            raise ValueError('资金费结算时点的标记价格未覆盖')
        return [marks[t] for t in sorted(stamps)]


def ledger(model, symbol):
    trades = [dict(t, symbol=symbol) for t in model['trades'] if t['exit_reason'] != 'end_of_test']
    projected = [t for t in model['trades'] if t['exit_reason'] == 'end_of_test']
    positions = []
    partial_realized = 0.
    for trade in projected:
        position = {key: trade[key] for key in ('entry_at', 'entry_price', 'quantity', 'notional', 'side', 'stop_price')}
        legs = trade.get('partial_legs', [])
        position['partial_legs'] = legs
        position['remaining_quantity'] = position['quantity'] - sum(leg['quantity'] for leg in legs)
        position['last_completed_close'] = trade['exit_reference']
        partial_realized += sum(leg['net_pnl'] for leg in legs)
        positions.append(position)
    return dict(trades=trades, open_positions=positions,
                realized_net_pnl=partial_realized + sum(t['partial_pnl'] for t in trades))


def advance(cache, symbol, config, end, *, feed_class=PublicData):
    path = cache / f'{symbol}.json'
    data = read(path) if path.exists() else {}
    instrument = f'{symbol}-USDT-SWAP'
    if data.get('through') == end:
        return data['account']
    start = config['starts_at']
    feed = feed_class(instrument)
    current_spec = feed.spec()
    old_spec = data.get('spec', current_spec)
    if old_spec != current_spec:
        raise ValueError('合约规格已变，暂停原账本')
    candles = data.get('candles', {})
    for bar, period, warmup in BARS:
        rows = candles.get(bar, [])
        first = rows[-1]['t'] + period if rows else start // period * period - warmup * period
        bar_end = end // period * period
        if first < bar_end:
            rows += feed.candles(bar, period, first, bar_end)
        candles[bar] = rows
    account = dict(symbol=symbol, instrument_id=instrument, through=end, state='等待冻结后的首根 5 分钟 K 线',
                   trades=[], open_positions=[], realized_net_pnl=0.)
    funding = {int(t): rate for t, rate in data.get('funding', {}).items()}
    marks = data.get('marks', [])
    if end > start:
        since = max(start, data.get('through', start))
        funding.update(feed.funding(since, end))
        marks += feed.marks(funding.keys() - {row['t'] for row in marks})
        result = replay_nvda_optimized(
            candles['5m'], candles['4H'], candles['1H'], candles['1Dutc'], candles['30m'],
            current_spec, funding, marks, start, end,
        )
        account.update(ledger(result, symbol), state='运行中')
        previous_trades = data.get('account', {}).get('trades', [])
        if account['trades'][:len(previous_trades)] != previous_trades:
            raise ValueError('已结算的模拟成交出现差异，保留上次快照')
    write(path, dict(spec=current_spec, through=end, candles=candles, account=account, funding=funding, marks=marks))
    return account


def step(cache, config, now):
    end = now // SMALL * SMALL
    def one(symbol):
        try:
            return advance(cache, symbol, config, end)
        except (OSError, ValueError, KeyError, ArithmeticError) as exc:
            path = cache / f'{symbol}.json'
            previous = read(path)['account'] if path.exists() else {}
            return {**previous, 'symbol': symbol, 'state': '等待数据', 'error': str(exc)}
    with ThreadPoolExecutor(max_workers=len(SYMBOLS)) as pool:
        accounts = dict(zip(SYMBOLS, pool.map(one, SYMBOLS)))
    status = dict(exchange=config['exchange'], revision=config['revision'], started_at=utc(config['starts_at']),
                  checked_at=utc(now), latest_completed_5m=utc(end),
                  groups={group: [accounts[s] for s in symbols] for group, symbols in GROUPS.items()})
    write(cache / 'status.json', status)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--watch', action='store_true', help='Keep processing confirmed five-minute candles')
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    with (CACHE / 'runner.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = frozen_config(CACHE, int(time.time() * 1000))
        while True:
            now = int(time.time() * 1000)
            status = step(CACHE, config, now)
            if not args.watch:
                print(json.dumps(status, ensure_ascii=False), flush=True)
                break
            time.sleep(30)


if __name__ == '__main__':
    main()
