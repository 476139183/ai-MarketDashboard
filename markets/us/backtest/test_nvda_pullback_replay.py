import unittest

from crypto_bollinger_cost import HOUR
from crypto_ema_replay import Rules
from crypto_replay_engine import SMALL, simulate
from nvda_pullback_replay import HALF_HOUR, entry_indicators, fast_reclaim_signals, midline_room_bands, pullback_signals


def bar(t, o=101, h=102, l=101, c=101):
    return dict(t=t, o=o, h=h, l=l, c=c)


class NvdaPullbackTests(unittest.TestCase):
    def test_minimum_midline_room_respects_both_sides_and_the_existing_price_cap(self):
        directions = {0:1, SMALL:-1, 2*SMALL:1}
        bands = {0:(100,100.5), SMALL:(99.5,100), 2*SMALL:(100,100.2)}
        midlines = {t:(100,0) for t in directions}
        result = midline_room_bands(directions,bands,midlines)
        self.assertEqual(result.keys(),{0,SMALL})
        self.assertAlmostEqual(result[0][0],100.3)
        self.assertAlmostEqual(result[SMALL][1],99.7)

    def test_reclaim_requires_a_fresh_touch_and_waits_for_the_signal_bar_to_close(self):
        for period in (HALF_HOUR, HOUR):
            with self.subTest(period=period):
                rows = [bar(i*period) for i in range(65)]
                rows[60] = bar(60*period, o=101, h=101, l=99, c=99)
                rows[61] = bar(61*period, o=99, h=101, l=99, c=101)
                rows[62] = bar(62*period, o=100.2, h=101, l=100.1, c=101)
                indicators = [dict(ema20=100, k=60, d=50, j=i, rsi=55, macd=i) for i in range(65)]
                trend = {t: 1 for t in range(0,65*period,4*HOUR)}
                entries, setups = pullback_signals(rows, indicators, trend, 60*period, 65*period, period=period)
                self.assertEqual(entries, {62*period: 1})
                self.assertEqual(setups, {62*period: 60*period})

    def test_final_hour_does_not_change_past_indicator_values(self):
        rows = [bar(i*HOUR, o=100+i, h=101+i, l=99+i, c=101+i) for i in range(75)]
        self.assertEqual(entry_indicators(rows)[:-1], entry_indicators(rows[:-1]))

    def test_fast_reclaim_uses_published_level_and_waits_for_execution(self):
        levels = [bar(-HALF_HOUR, o=100, l=100, c=100),
                  bar(0, o=200, h=200, l=200, c=200)]
        rows = [bar(0),bar(SMALL, o=99.9, l=99, c=100.4)]
        directions, setups, bands = fast_reclaim_signals(rows, levels, {0:1}, 4*SMALL)
        self.assertEqual(directions, {3*SMALL:1})
        self.assertEqual(setups, {3*SMALL:SMALL})
        self.assertAlmostEqual(bands[3*SMALL][1],100.5)
        rows[1]['c'] = 100.6
        self.assertEqual(fast_reclaim_signals(rows, levels, {0:1}, 4*SMALL)[0], {})

    def test_entry_band_applies_to_price_after_slippage_and_does_not_fill_later(self):
        window = 2*SMALL
        rows = [bar(0, o=100.48, l=100, c=100.48),bar(SMALL, o=100.1, l=100, c=100.1),
                bar(window, o=100.30, l=100, c=100.30),bar(window+SMALL, o=100.1, l=100, c=100.1)]
        signs = {'NVDA':{0:1,window:1}}
        result = simulate({'NVDA':rows}, signs, 0, 2*window, rules=Rules(), window=window,
                          confirmed_entry_bands={'NVDA':{0:(100,100.5),window:(100,100.5)}})
        self.assertEqual([t['entry_at'] for t in result['trades']], [window])

    def test_volume_and_hold_are_independent_confirmations(self):
        start = 2*HALF_HOUR
        levels = [bar(t, o=100, l=100, c=100) for t in (0,HALF_HOUR,2*HALF_HOUR,3*HALF_HOUR)]
        rows = [dict(bar(start+i*SMALL),v=100) for i in range(13)]
        stamp = rows[-1]['t']
        rows[-1] = dict(bar(stamp,o=99.9,l=99,c=100.3),v=119)
        rows.append(dict(bar(stamp+SMALL,o=100.3,l=100.1,c=100.4),v=100))
        trend = {0:1}
        self.assertEqual(fast_reclaim_signals(rows,levels,trend,stamp+4*SMALL,volume=True)[0],{})
        rows[-2]['v']=120
        self.assertEqual(fast_reclaim_signals(rows,levels,trend,stamp+4*SMALL,volume=True)[0],{stamp+2*SMALL:1})
        self.assertEqual(fast_reclaim_signals(rows,levels,trend,stamp+4*SMALL,hold=True)[0],{stamp+3*SMALL:1})
        rows[-1]['l']=99.9
        self.assertEqual(fast_reclaim_signals(rows,levels,trend,stamp+4*SMALL,hold=True)[0],{})

    def test_reconfirmation_from_a_setup_before_exit_cannot_reopen(self):
        window = 3*SMALL
        rows = [bar(i*SMALL, o=100, l=100, c=100) for i in range(9)]
        rows[2] = bar(2*SMALL, o=100, l=97, c=98)
        signals = {'NVDA': {0: 1, window: 1, 2*window: 1}}
        result = simulate({'NVDA': rows}, signals, 0, 3*window, rules=Rules(), window=window,
                          entry_setup_times={'NVDA': {0: -window, window: SMALL, 2*window: 5*SMALL}})
        self.assertEqual([trade['signal_at'] for trade in result['trades']], [0, 2*window])
