from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from crypto_replay_engine import Rules,simulate,STEP,SMALL
from test_crypto_bollinger_cost import bar

class CryptoMarginTests(unittest.TestCase):
    def rules(self,**overrides):return Rules(leverage=10,margin_fraction=.2,fee_rate=0,slippage_rate=0,**overrides)

    def test_daily_rebound_takes_profit_only_when_execution_is_profitable(self):
        for price,reason in ((98,'daily_rebound_take_profit'),(101,'end_of_test')):
            with self.subTest(price=price):
                rows=[bar(0),bar(SMALL),bar(2*SMALL,o=price,h=price,l=price,c=price)]
                r=simulate({'NVDA':rows},{'NVDA':{0:-1}},0,3*SMALL,
                           rules=self.rules(stop_pct=None,target_pct=None),
                           confirmed_profit_exits={'NVDA':{2*SMALL:(-1,)}})
                self.assertEqual(r['trades'][0]['exit_reason'],reason)

    def test_followthrough_checks_only_the_chosen_elapsed_bar_and_known_closes(self):
        for early_close,expected in ((100,'no_followthrough'),(102,'end_of_test')):
            with self.subTest(early_close=early_close):
                rows=[bar(0),bar(SMALL,h=103,l=99,c=early_close),bar(2*SMALL,o=100,l=99,c=99),
                      bar(3*SMALL,o=99,h=103,l=98,c=102)]
                result=simulate({'NVDA':rows},{'NVDA':{0:1}},0,4*SMALL,
                                rules=self.rules(stop_pct=None,target_pct=None),
                                entry_followthrough={'NVDA':{1:(2*SMALL,.01,.005)}})
                self.assertEqual(result['trades'][0]['exit_reason'],expected)

    def test_closed_trail_pause_blocks_only_the_same_side_and_expires_at_boundary(self):
        for direction, want_at in ((-1, 5*SMALL), (1, 3*SMALL)):
            with self.subTest(direction=direction):
                rows = [bar(t) for t in range(0, 7*SMALL, SMALL)]
                entries = {0: -1, 3*SMALL: direction, 5*SMALL: direction}
                result = simulate(
                    {'NVDA': rows}, {'NVDA': entries}, 0, 7*SMALL,
                    rules=self.rules(stop_pct=None,target_pct=None), window=SMALL,
                    confirmed_entry_bands={'NVDA': {t: (99, 101) for t in entries}},
                    holding_exits={'NVDA': {}},
                    closed_trail={'NVDA': ({SMALL: 98, 2*SMALL: 101}, .015, .02)},
                    closed_trail_entry_times={'NVDA': {0}}, closed_trail_reentry_pause=3*SMALL,
                )
                first, second = result['trades']
                self.assertEqual((first['exit_at'], first['exit_reason']), (2*SMALL, 'closed_trail'))
                self.assertEqual(second['entry_at'], want_at)

    def test_profit_protection_uses_completed_close_and_applies_adverse_gap(self):
        for side in (1,-1):
            with self.subTest(side=side):
                rows=[bar(0),bar(SMALL,h=103,l=97 if side==-1 else 99,c=100),
                      bar(2*SMALL,h=103 if side==1 else 101,l=97 if side==-1 else 99,c=100+side*2),
                      bar(3*SMALL,o=100+side*.6,h=101,l=99,c=100)]
                if side==-1:
                    rows[1]['h']=101
                r=simulate({'NVDA':rows},{'NVDA':{0:side}},0,4*SMALL,
                    rules=self.rules(target_pct=None),profit_protection=(.01,.5))
                t=r['trades'][0]
                self.assertEqual((t['exit_at'],t['exit_reference'],t['exit_reason']),
                                 (3*SMALL,100+side*.6,'profit_protection'))

    def test_midline_exit_depends_on_profit_and_position_direction(self):
        for side in (1,-1):
            for offset,slope,reason in (
                (-1,1,'midline_stop'),
                (2,0,'midline_take_profit'),
                (2,1,'end_of_test'),
            ):
                with self.subTest(side=side,offset=offset,slope=slope):
                    high,low=sorted((100+side*3,100-side*3))
                    rows=[bar(0),bar(SMALL,h=high if side==1 else 100,l=low if side==-1 else 100,c=100+side*3),
                          bar(2*SMALL,o=100+side*3,h=high if side==1 else 101,
                              l=low if side==-1 else 99,c=100)]
                    result=simulate({'NVDA':rows},{'NVDA':{0:side}},0,3*SMALL,
                        rules=self.rules(target_pct=None),
                        midline_exit_schedule={'NVDA':{2*SMALL:(100+side*offset,side*slope)}})
                    trade=result['trades'][0]
                    self.assertEqual(trade['exit_reason'],reason)
                    if reason!='end_of_test':
                        self.assertEqual(trade['exit_price'],100+side*offset)

    def test_midline_gap_uses_open_and_hard_stop_still_applies(self):
        for price,reason in ((98.5,'midline_stop'),(97,'stop_loss')):
            with self.subTest(price=price):
                rows=[bar(0),bar(SMALL),bar(2*SMALL,o=price,h=price,l=price,c=price)]
                result=simulate({'NVDA':rows},{'NVDA':{0:1}},0,3*SMALL,
                    rules=self.rules(target_pct=None),midline_exit_schedule={'NVDA':{2*SMALL:(99,1)}})
                trade=result['trades'][0]
                self.assertEqual((trade['exit_at'],trade['exit_price'],trade['exit_reason']),(2*SMALL,price,reason))

    def test_midline_stop_can_wait_for_two_closes_without_delaying_hard_stop(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL,o=100,l=98.5,c=98.9),
              bar(3*SMALL,o=98.9,l=98.5,c=99.5),bar(4*SMALL,o=99.5,l=98.5,c=98.9),
              bar(5*SMALL,o=98.9,l=98.5,c=98.8),bar(6*SMALL,o=98.7,l=98.5,c=98.9)]
        schedule={'NVDA':{t:(99,0) for t in range(0,7*SMALL,SMALL)}}
        for hard_stop in (False,True):
            with self.subTest(hard_stop=hard_stop):
                if hard_stop:
                    rows[4]['l']=97
                result=simulate({'NVDA':rows},{'NVDA':{0:1}},0,7*SMALL,rules=self.rules(target_pct=None),
                                midline_exit_schedule=schedule,confirm_midline_stop=True)
                trade=result['trades'][0]
                expected=(5*SMALL-1,98,'stop_loss') if hard_stop else (6*SMALL,98.7,'midline_stop_confirmed')
                self.assertEqual((trade['exit_at'],trade['exit_price'],trade['exit_reason']),expected)

    def test_midline_approach_and_first_protective_level(self):
        rows=[bar(0),bar(SMALL,h=100,l=99),bar(2*SMALL,h=104,l=100,c=104),
              bar(3*SMALL,o=104,h=104,l=96,c=96)]
        result=simulate({'NVDA':rows},{'NVDA':{0:1}},0,4*SMALL,
            rules=self.rules(target_pct=None),
            midline_exit_schedule={'NVDA':{SMALL:(101,0),2*SMALL:(101,0),3*SMALL:(101,0)}})
        trade=result['trades'][0]
        self.assertEqual((trade['exit_at'],trade['exit_price'],trade['exit_reason']),
                         (4*SMALL-1,101,'midline_take_profit'))

    def test_scheduled_target_changes_at_boundary_and_uses_later_price(self):
        rows=[bar(0),bar(SMALL,h=103),bar(2*SMALL,o=102,h=103,l=101,c=102)]
        r=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules(target_pct=None),
                   target_schedule={'BTC':{SMALL:104,2*SMALL:101}})
        self.assertEqual(r['trades'][0]['exit_at'],2*SMALL)
        self.assertEqual(r['trades'][0]['exit_price'],102)
        self.assertEqual(r['trades'][0]['exit_reason'],'scheduled_target')

    def test_scheduled_target_does_not_exit_at_a_loss_after_costs(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL)]
        r=simulate({'BTC':rows},{'BTC':{0:-1}},0,3*SMALL,rules=Rules(target_pct=None),
                   target_schedule={'BTC':{SMALL:99.9,2*SMALL:99.9}})
        self.assertEqual(r['trades'][0]['entry_at'],SMALL)
        self.assertEqual(r['trades'][0]['exit_reason'],'end_of_test')

    def test_20_percent_margin_at_10x_means_20000_notional(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL)]
        result=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules())
        t=result['trades'][0]
        self.assertAlmostEqual(t['margin'],2000)
        self.assertAlmostEqual(t['notional'],20000)
        self.assertAlmostEqual(t['quantity'],200)
        self.assertAlmostEqual(result['final_equity'],10000)

    def test_two_percent_price_stop_costs_four_percent_of_wallet(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL,h=101,l=97)]
        r=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules())
        self.assertAlmostEqual(r['net_profit'],-400)
        self.assertAlmostEqual(r['return_pct'],-4)

    def test_funding_is_charged_on_leveraged_notional(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL)]
        r=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules(),funding={'BTC':{2*SMALL:.001}})
        self.assertAlmostEqual(r['funding_cost'],20)
        self.assertAlmostEqual(r['final_equity'],9980)

    def test_three_positions_use_60_percent_collateral_and_six_times_gross(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL)]
        r=simulate({s:rows for s in ('BTC','ETH','SOL')},{s:{0:1} for s in ('BTC','ETH','SOL')},0,3*SMALL,rules=self.rules())
        self.assertEqual(r['max_positions'],3)
        self.assertAlmostEqual(r['max_margin_utilization_pct'],60)
        self.assertAlmostEqual(r['max_gross_leverage'],6)
        self.assertAlmostEqual(r['final_equity'],10000)

    def test_mark_liquidation_boundary_is_not_silently_treated_as_normal_stop(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL,o=80,h=81,l=79,c=80)]
        with self.assertRaisesRegex(ValueError,'liquidation'):
            simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules())

    def test_after_loss_next_entry_margin_is_recomputed_from_current_equity(self):
        rows=[bar(t) for t in range(0,STEP+3*SMALL,SMALL)]
        rows[2]=bar(2*SMALL,h=101,l=97)
        r=simulate({'BTC':rows},{'BTC':{0:1,STEP:1}},0,STEP+3*SMALL,rules=self.rules())
        self.assertEqual(len(r['trades']),2)
        self.assertAlmostEqual(r['trades'][0]['margin'],2000)
        self.assertAlmostEqual(r['trades'][1]['margin'],1920)
        self.assertAlmostEqual(r['trades'][1]['equity_at_entry'],9600)

    def test_opening_cap_clips_third_collateral_after_existing_positions_lose(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL,o=99,h=99,l=99,c=99),bar(3*SMALL,o=99,h=99,l=99,c=99)]
        sol=[bar(i*SMALL) for i in range(4)]
        signals={'BTC':{0:1,2*SMALL:1},'ETH':{0:1,2*SMALL:1},'SOL':{0:0,2*SMALL:1}}
        r=simulate({'BTC':rows,'ETH':rows,'SOL':sol},signals,0,4*SMALL,window=2*SMALL,
                   rules=self.rules(max_margin_fraction=.6))
        trade=next(t for t in r['trades'] if t['symbol']=='SOL')
        self.assertAlmostEqual(trade['initial_margin'],1760)
        self.assertLessEqual(trade['opening_margin_utilization_pct'],60+1e-7)

    def test_isolated_funding_changes_locked_margin_without_double_charge(self):
        rows=[bar(i*SMALL,h=100,l=100) for i in range(3)]
        r=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules(),funding={'BTC':{2*SMALL:.09}})
        t=r['trades'][0]
        self.assertAlmostEqual(t['initial_margin'],2000)
        self.assertAlmostEqual(t['margin'],200)
        self.assertAlmostEqual(r['final_equity'],8200)

    def test_entry_triggers_are_distinct_from_persistent_holding_state(self):
        rows=[bar(t) for t in range(0,STEP+3*SMALL,SMALL)]
        rows[2]=bar(2*SMALL,h=101,l=97)
        r=simulate({'BTC':rows},{'BTC':{0:1,STEP:1}},0,STEP+3*SMALL,rules=self.rules(),
                   entry_signals={'BTC':{0:1,STEP:0}})
        self.assertEqual(len(r['trades']),1)

    def test_atr_style_risk_schedule_can_disable_fixed_target(self):
        rows=[bar(0),bar(SMALL),bar(2*SMALL,o=101,h=105,l=100,c=104)]
        r=simulate({'BTC':rows},{'BTC':{0:1}},0,3*SMALL,rules=self.rules(),
                   risk_schedule={'BTC':{0:dict(stop_pct=.03,target_pct=None)}})
        self.assertEqual(r['trades'][0]['exit_reason'],'end_of_test')
        self.assertAlmostEqual(r['trades'][0]['stop_price'],97)

if __name__=='__main__':unittest.main()
