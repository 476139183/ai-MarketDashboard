from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from frozen_forward_paper import PublicData, SMALL, advance, frozen_config, ledger


class FrozenForwardTests(unittest.TestCase):
    def test_freeze_keeps_first_future_bar_on_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            first = frozen_config(path, SMALL - 1)
            restarted = frozen_config(path, 3 * SMALL)
            self.assertEqual(first, restarted)
            self.assertEqual(first['starts_at'], SMALL)

    def test_projection_retains_partial_position_and_does_not_record_a_close(self):
        model = {'trades': [
            {'symbol': 'NVDA', 'exit_reason': 'structure_break', 'partial_pnl': 1},
            {'entry_at': SMALL, 'entry_price': 100, 'quantity': 10, 'notional': 1000, 'side': -1,
             'stop_price': None, 'exit_reason': 'end_of_test', 'exit_reference': 98, 'partial_pnl': 10,
             'partial_legs': [{'quantity': 2.5, 'net_pnl': 2}]},
        ]}
        state = ledger(model, 'BTC')
        self.assertEqual([t['symbol'] for t in state['trades']], ['BTC'])
        self.assertEqual(state['open_positions'][0]['remaining_quantity'], 7.5)
        self.assertEqual(state['realized_net_pnl'], 3)

    def test_funding_missing_recent_settlement_blocks_update(self):
        def fetch(path, params):
            if path == 'public/funding-rate':
                return [{'prevFundingTime': str(SMALL)}]
            return [{'fundingTime': '0', 'realizedRate': '0.001'}]
        with self.assertRaisesRegex(ValueError, '资金费'):
            PublicData('BTC-USDT-SWAP', fetch).funding(SMALL, 2 * SMALL)

    def test_empty_window_warms_up_without_paper_trades_and_is_idempotent(self):
        class Feed:
            def __init__(self, _):
                pass
            def spec(self):
                return {'ctVal': '1', 'lotSz': '1', 'minSz': '1'}
            def candles(self, bar, period, start, end):
                return [{'t': t} for t in range(start, end, period)]
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            config = {'starts_at': SMALL}
            first = advance(cache, 'BTC', config, 0, feed_class=Feed)
            self.assertEqual(first, advance(cache, 'BTC', config, 0, feed_class=None))
            self.assertEqual(first['trades'], [])
