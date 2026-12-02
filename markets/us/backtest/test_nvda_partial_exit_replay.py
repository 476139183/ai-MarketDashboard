import unittest

from crypto_ema_replay import Rules
from crypto_replay_engine import SMALL, simulate
from nvda_partial_exit_replay import DAY, HOUR, hourly_profit_breaks, replay_partial_exit


class PartialExitTests(unittest.TestCase):
    def test_daily_rebound_reduces_half_and_leaves_remainder_to_original_exit(self):
        end=DAY+HOUR
        rows=[dict(t=t,o=100,h=105,l=95,c=100) for t in range(0,end,SMALL)]
        rows[DAY//SMALL].update(o=96,c=96)
        rows[-1]['c']=98
        rules=Rules(fee_rate=0,slippage_rate=0,stop_pct=None,target_pct=None)
        spec={'ctVal':'1','lotSz':'0.01','minSz':'0.01'}
        signals={t:-1 for t in range(0,end,4*HOUR)}
        base=simulate({'NVDA':rows},{'NVDA':signals},0,end,rules=rules,specs={'NVDA':spec})
        hours={t:(100,101) for t in range(0,end,HOUR)}
        result=replay_partial_exit(base,{r['t']:r for r in rows},[],hours,{},{},rules,spec,
                                   mode='split_midline',daily_profit_reductions={DAY:(-1,)})
        trade=result['trades'][0]
        self.assertEqual(len(trade['partial_legs']),1)
        self.assertEqual((trade['partial_at'],trade['partial_quantity']),(DAY,5))
        self.assertAlmostEqual(trade['partial_pnl'],30)

    def test_aligned_entry_keeps_four_hour_exit_period_when_daily_direction_changes(self):
        end=9*HOUR
        rows=[dict(t=t,o=104,h=111,l=95,c=104) for t in range(0,end,SMALL)]
        rows[1].update(o=100,c=100)
        config=Rules(fee_rate=0,slippage_rate=0,stop_pct=None,target_pct=None)
        spec={'ctVal':'1','lotSz':'0.01','minSz':'0.01'}
        base=simulate({'NVDA':rows},{'NVDA':{0:1,4*HOUR:1,8*HOUR:1}},0,end,rules=config,specs={'NVDA':spec})
        hours={t*HOUR:(104,105) for t in range(9)}
        hours.update({0:(100,99),HOUR:(106,102)})
        higher={0:(100,99),4*HOUR:(107,102),8*HOUR:(104,106)}
        output=replay_partial_exit(base,{r['t']:r for r in rows},[],hours,{},{},config,spec,
                                   mode='split_entry_trend_midline',four_hour_levels=higher,
                                   trend_sides={0:1,2*HOUR:-1})
        trade=output['trades'][0]
        self.assertEqual((trade['partial_at'],trade['partial_period_minutes']),(8*HOUR,240))

    def test_completed_midline_crosses_mirror_long_and_short(self):
        for side in (1,-1):
            with self.subTest(side=side):
                trade = dict(entry_at=SMALL,exit_at=4*HOUR,entry_price=100,side=side)
                levels = {t*HOUR:(100+side*c,100+side*m) for t,(c,m) in
                          enumerate(((-1,-1),(4,2),(3,4),(2,4)))}
                self.assertEqual(list(hourly_profit_breaks(trade,levels)),[2*HOUR])

    def test_profitable_half_exit_keeps_remainder_and_reconciles_cash(self):
        for price, floor, count in ((104,0,1),(99,0,0),(102,.03,0)):
            with self.subTest(price=price,floor=floor):
                rows = [dict(t=t,o=100,h=110,l=95,c=100) for t in range(0,3*HOUR,SMALL)]
                rows[2*HOUR//SMALL].update(o=price,c=price)
                rows[-1]['c']=106
                rules=Rules(fee_rate=0,slippage_rate=0,stop_pct=None,target_pct=None)
                spec={'ctVal':'1','lotSz':'0.01','minSz':'0.01'}
                base=simulate({'NVDA':rows},{'NVDA':{0:1}},0,3*HOUR,rules=rules,specs={'NVDA':spec})
                levels={0:(100,99),HOUR:(106,102),2*HOUR:(104,105)}
                result=replay_partial_exit(base,{r['t']:r for r in rows},[],levels,{},{},rules,spec,
                                           mode='hourly_midline',min_partial_return={1:floor})
                self.assertEqual(result['partial_count'],count)
                self.assertAlmostEqual(result['net_profit'],50 if count else 60)
                self.assertAlmostEqual(result['equity_curve'][-1]['equity'],10_050 if count else 10_060)

    def test_split_reduces_second_quarter_only_if_completed_bars_fail_to_recover(self):
        for recovered in (False, True):
            with self.subTest(recovered=recovered):
                rows=[dict(t=t,o=100,h=110,l=95,c=100) for t in range(0,3*HOUR,SMALL)]
                first=2*HOUR
                deadline=first+6*SMALL
                rows[first//SMALL].update(o=104,c=104)
                rows[deadline//SMALL].update(o=102,c=102)
                if recovered:
                    rows[(deadline-SMALL)//SMALL]['c']=106
                rows[-1]['c']=106
                rules=Rules(fee_rate=0,slippage_rate=0,stop_pct=None,target_pct=None)
                spec={'ctVal':'1','lotSz':'0.01','minSz':'0.01'}
                base=simulate({'NVDA':rows},{'NVDA':{0:1}},0,3*HOUR,rules=rules,specs={'NVDA':spec})
                levels={0:(100,99),HOUR:(106,102),first:(104,105)}
                result=replay_partial_exit(base,{r['t']:r for r in rows},[],levels,{},{},rules,spec,
                                           mode='split_midline',recovery_minutes=30)
                legs=result['trades'][0]['partial_legs']
                self.assertEqual([leg['at'] for leg in legs],[first] if recovered else [first,deadline])
                self.assertEqual([leg['quantity'] for leg in legs],[2.5]*len(legs))
                self.assertAlmostEqual(result['net_profit'],55 if recovered else 45)

    def test_second_quarter_requires_net_profit_when_requested(self):
        end = 3*HOUR
        rows = [dict(t=t,o=100,h=110,l=95,c=100) for t in range(0,end,SMALL)]
        rows[2*HOUR//SMALL].update(o=104,c=104)
        deadline = 2*HOUR + HOUR//2
        rows[deadline//SMALL].update(o=100.05,c=100.05)
        rules = Rules(fee_rate=.001,slippage_rate=0,stop_pct=None,target_pct=None)
        spec = {'ctVal':'1','lotSz':'0.01','minSz':'0.01'}
        base = simulate({'NVDA':rows},{'NVDA':{0:1}},0,end,rules=rules,specs={'NVDA':spec})
        levels = {0:(100,99),HOUR:(106,102),2*HOUR:(104,105)}
        for required, count in ((False, 2), (True, 1)):
            with self.subTest(required=required):
                result = replay_partial_exit(
                    base,{row['t']:row for row in rows},[],levels,{},{},rules,spec,
                    mode='split_midline',require_profitable_second_leg=required,
                )
                legs = result['trades'][0]['partial_legs']
                self.assertEqual(len(legs), count)
                if not required:
                    self.assertLess(legs[1]['net_pnl'], 0)
