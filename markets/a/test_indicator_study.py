import unittest
from datetime import date, timedelta

from indicator_study import above, band_position, indicator_events, valid_segments


class IndicatorStudyTest(unittest.TestCase):
    def test_bands_do_not_clamp_outside_positions_or_divide_by_zero(self):
        self.assertEqual(band_position([10] * 20), (None, 0.0))
        self.assertGreater(band_position([10] * 19 + [11])[0], 1)
        self.assertLess(band_position([10] * 19 + [9])[0], 0)
        self.assertTrue(above(.5, .51, .5))
        self.assertFalse(above(.49, .5, .5))

    def test_later_bars_do_not_change_past_indicator_events(self):
        closes = [10 + (index % 10) * .15 for index in range(65)]
        rows = [
            dict(date=(date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                 open=close, high=close + .1, low=close - .1, close=close, volume=100)
            for i, close in enumerate(closes)
        ]
        early = list(indicator_events(rows[:52]))
        self.assertTrue(early)
        self.assertEqual(early, [(i, event) for i, event in indicator_events(rows) if i < 52])
        sessions = {bar['date']: i for i, bar in enumerate(rows)}
        self.assertEqual([len(segment) for segment in valid_segments(rows[:36] + rows[37:], sessions)], [36, 28])
