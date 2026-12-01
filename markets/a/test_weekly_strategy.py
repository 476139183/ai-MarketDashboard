import unittest
from datetime import date,timedelta
import json,tempfile
from pathlib import Path
from unittest.mock import patch
from io import BytesIO
import weekly_strategy as W


class WeeklyTests(unittest.TestCase):
    def test_monthly_pullback_entry_needs_reclaim_and_rejects_extended_daily_price(self):
        from test_stock_setups import rising
        rows=rising()
        for r in rows:r['volume']=8e6
        for r,c in zip(rows[-7:],[12.7,12.75,12.7,12.68,12.75,12.8,12.85]):
            r.update(open=c-.03,close=c,high=c+.08,low=c-.1,volume=5e6)
        rows[-1]['volume']=8e6
        m=dict(state='up',completed_only=True)
        ready=W.daily_week_setup(rows,m,rows[-1]['date'])
        self.assertEqual(ready['state'],'candidate',ready)
        thin=[dict(r,volume=r['volume']/10000) for r in rows]
        self.assertNotEqual(W.daily_week_setup(thin,m,rows[-1]['date'])['state'],'candidate')
        future=dict(rows[-1],date='2027-01-01',close=999.,high=1000.)
        self.assertEqual(ready,W.daily_week_setup(rows+[future],m,rows[-1]['date']))
        rows[-1].update(close=15,high=15.1)
        self.assertNotEqual(W.daily_week_setup(rows,m,rows[-1]['date'])['state'],'candidate')
        self.assertNotEqual(W.daily_week_setup(rows,dict(state='weak'),rows[-1]['date'])['state'],'candidate')

    def test_raw_month_feed_converts_lots_and_reuses_only_anchored_cache(self):
        body=json.dumps(dict(code=0,data={'sh600000':dict(month=[['2026-09-30','10','11','12','9','123']])})).encode()
        with tempfile.TemporaryDirectory() as tmp,patch.object(W,'urlopen',return_value=BytesIO(body),create=True) as get:
            rows=W.fetch_monthly('600000',Path(tmp),'2026-09-30')
            self.assertEqual(rows[0]['volume'],12300)
            self.assertEqual(W.fetch_monthly('600000',Path(tmp),'2026-09-30'),rows)
            self.assertEqual(get.call_count,1)
            with patch.object(W,'urlopen',side_effect=OSError('offline')):
                with self.assertRaises(OSError):W.fetch_monthly('600000',Path(tmp),'2026-10-30')

    def setUp(self):
        self.calendar=['2026-02-27','2026-03-31','2026-04-30','2026-05-29','2026-06-30','2026-07-31','2026-08-31','2026-09-30']
        self.months=[dict(date=d,open=10+i,high=11+i,low=9+i,close=10.5+i,volume=100) for i,d in enumerate(self.calendar)]

    def test_only_completed_months_define_direction(self):
        a=W.monthly_context(self.months,'2026-10-20',self.calendar)
        future=dict(self.months[-1],date='2026-10-30',close=1,low=.5)
        self.assertEqual(a,W.monthly_context(self.months+[future],'2026-10-20',self.calendar))
        self.assertEqual(a['state'],'up');self.assertEqual(a['completed_through'],'2026-09-30')
        self.assertTrue(a['completed_only'])

    def test_missing_or_unfinished_previous_month_and_price_mismatch_are_unavailable(self):
        self.assertEqual(W.monthly_context(self.months[:-1],'2026-10-20',self.calendar)['state'],'unavailable')
        bad=self.months[:-1]+[dict(self.months[-1],date='2026-09-15')]
        self.assertEqual(W.monthly_context(bad,'2026-10-20',self.calendar)['state'],'unavailable')
        day=[dict(date='2026-09-30',close=99)]
        self.assertEqual(W.monthly_context(self.months,'2026-10-20',self.calendar,day)['state'],'unavailable')

    def test_five_sessions_and_profitable_signal_do_not_assume_profitable_execution(self):
        days=['2026-10-16','2026-10-19','2026-10-20','2026-10-21','2026-10-22','2026-10-23','2026-10-26']
        rows=[dict(date=d,open=10,high=11,low=9,close=10,volume=100) for d in days]
        rows[1]['close']=11  # Day 1 cannot sell under T+1.
        rows[2]['close']=10.5;rows[3]['open']=9.5
        r=W.five_day_outcome(rows,days[0],days)
        self.assertEqual(r['fifth_day'],'2026-10-23')
        self.assertEqual(r['first_profitable_close'],'2026-10-20')
        self.assertTrue(r['ever_profitable_close_after_t1'])
        self.assertLess(r['first_profit_next_open_net_pct'],0)
        self.assertEqual(r['first_daily_profit_signal_close'],'2026-10-19')
        self.assertIsNotNone(r['first_daily_profit_next_open_net_pct'])
        self.assertFalse(r['execution_verified'])

    def test_intraday_high_is_not_a_daily_profit_signal_and_incomplete_week_is_not_a_loss(self):
        days=['2026-10-16','2026-10-19','2026-10-20','2026-10-21','2026-10-22','2026-10-23']
        rows=[dict(date=d,open=10,high=20,low=9,close=9.8,volume=100) for d in days]
        r=W.five_day_outcome(rows,days[0],days)
        self.assertFalse(r['ever_profitable_close_after_t1'])
        self.assertFalse(W.five_day_outcome(rows[:-1],days[0],days)['complete_5'])


if __name__=='__main__':unittest.main()
