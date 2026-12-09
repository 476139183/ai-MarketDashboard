import unittest
from study import confirmations,aggregate15

def bar(t,op,lo,hi,cl):
    return dict(time='2026-12-08 '+t,open=op,low=lo,high=hi,close=cl,volume=100)
class TestConfirmation(unittest.TestCase):
    def test_reclaim_requires_distinct_later_bar(self):
        b=[bar('09:45',10.1,9.9,10.3,10.2),bar('10:00',10.2,10,10.5,10.4)]
        self.assertEqual(confirmations(b,10,10.4,9.5,'reclaim'),[('09:45',False),('10:00',True)])
    def test_no_touch_no_signal(self):
        b=[bar('09:45',11,10.9,11.3,11.2),bar('10:00',11.2,11,11.5,11.4)]
        self.assertFalse(any(ok for _,ok in confirmations(b,10,10.4,9.5,'reclaim')))
    def test_break_stop_and_midpoint(self):
        b=[bar('09:45',10.1,9.9,10.3,10.2),bar('10:00',10.2,10,10.5,10.4),bar('10:15',10.4,10,10.4,10.1),bar('10:30',10.1,9.4,10.5,10.4),bar('10:45',10.4,10.2,10.6,10.5)]
        self.assertEqual([ok for _,ok in confirmations(b,10,10.4,9.5,'reclaim')],[False,True,False,False,False])
    def test_midpoint_same_bar_and_revoke(self):
        b=[bar('09:45',10.1,9.9,10.3,10.2),bar('10:00',10.2,9.9,10.3,10.1)]
        self.assertEqual([ok for _,ok in confirmations(b,10,10.4,9.5,'midpoint')],[True,False])
    def test_prefix_invariance(self):
        b=[bar('09:45',10,9.9,10.3,10.1),bar('10:00',10.1,10,10.5,10.4),bar('10:15',10.4,10,10.4,10.1)]
        for mode in ('midpoint','reclaim'):
            self.assertEqual(confirmations(b[:2],10,10.4,9.5,mode),confirmations(b,10,10.4,9.5,mode)[:2])
    def test_aggregate_no_partial_candle(self):
        b=[bar('09:35',10,9.9,10.2,10.1),bar('09:40',10.1,10,10.3,10.2),bar('09:45',10.2,10.1,10.4,10.3)]
        self.assertEqual(aggregate15(b[:2]),[])
        self.assertEqual(aggregate15(b)[0]['close'],10.3)
        self.assertEqual(aggregate15([b[0],b[2],b[2]]),[])
if __name__=='__main__':unittest.main()
