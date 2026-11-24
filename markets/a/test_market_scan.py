import unittest
from unittest.mock import patch

import market_scan
from market_scan import exclude_locked_signals, qualification_changes


class MarketScanTest(unittest.TestCase):
    def test_retries_stale_cache_and_does_not_count_lagging_response(self):
        day = '2026-11-23'
        recent = [{'date': day}]
        stale = [{'date': '2026-11-20'}]
        stocks = [{'code': code} for code in ('600001', '600002', '600003')]
        cached = {'600001': recent, '600002': stale, '600003': stale}
        with patch.object(market_scan, 'fetch_recent', side_effect=lambda stock, end:
                          recent if stock['code'] == '600002' else stale) as fetch:
            histories, failures = market_scan.collect_daily(stocks, day, cached)
        self.assertEqual({call.args[0]['code'] for call in fetch.call_args_list}, {'600002', '600003'})
        self.assertEqual(histories, {'600001': recent, '600002': recent})
        self.assertIn('2026-11-20', failures['600003'])

    def test_distinguishes_new_continuing_and_no_longer_qualified(self):
        changes = qualification_changes([{'code': '600001'}, {'code': '600002'}],
                                        [{'code': '600001'}, {'code': '600003'}])
        self.assertEqual(changes['new_codes'], ['600002'])
        self.assertEqual(changes['continuing_codes'], ['600001'])
        self.assertEqual(changes['no_longer_qualified_codes'], ['600003'])

    def test_limit_up_signal_is_excluded_instead_of_filling_top_five(self):
        rows = [{'code': '600001'}, {'code': '600002'}]
        histories = {
            '600001': [{'close': 10}, {'close': 11, 'high': 11, 'low': 10}],
            '600002': [{'close': 10}, {'close': 10.5, 'high': 10.6, 'low': 10}],
        }
        metadata = {r['code']: {'board': '沪市主板'} for r in rows}
        kept, excluded = exclude_locked_signals(rows, histories, metadata)
        self.assertEqual([r['code'] for r in kept], ['600002'])
        self.assertIn('600001', excluded)


if __name__ == '__main__':
    unittest.main()
