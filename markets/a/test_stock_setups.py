from copy import deepcopy
from datetime import date,timedelta
from decimal import Decimal
import unittest
import stock_setups as S


def rising():
    rows=[]
    for i in range(65):
        c=10+i*.05
        rows.append(dict(date=(date(2026,1,1)+timedelta(days=i)).isoformat(),open=c-.02,high=c+.15,low=c-.15,close=c,volume=1000.))
    rows[10]['high']=14.2
    # Recent pullback touches its own MA10 without requiring a MA20 reclaim.
    rows[-2]['low']=12.8
    return rows


class StockSetupTests(unittest.TestCase):
    def test_unreachable_first_setup_yields_to_confirmed_alternative(self):
        setups=[dict(rule=rule,plan=dict(plan_ready=True,checklist=[],rejection_reasons=[],
                     sniper=dict(secondary_buy=lower,ideal_buy=upper,stop_loss=stop,take_profit=target)))
                for rule,lower,upper,stop,target in [
                    ('trend_pullback',13.06,13.19,11.70,15.96),
                    ('volume_breakout',16.12,16.28,14.78,19.03)]]
        checked=S.review_next_session_setups(setups,17.82,'002579')
        self.assertTrue(setups[0]['plan']['plan_ready'])
        self.assertFalse(checked[0]['plan']['plan_ready'])
        self.assertEqual(checked[0]['plan']['estimated_next_limits']['lower'],16.04)
        chosen=S.selected_setup(checked)
        self.assertEqual(chosen['rule'],'volume_breakout')
        self.assertEqual(chosen['plan']['sniper'],setups[1]['plan']['sniper'])

    def test_reachability_keeps_one_valid_cent_and_checks_actual_slippage(self):
        self.assertFalse(S.buy_interval_has_room(3.72,3.75,4.07,4.97,1))
        self.assertTrue(S.buy_interval_has_room(4.06,4.08,4.07,4.97,1))
        self.assertFalse(S.buy_interval_has_room(4.06,4.08,4.07,4.97,2))
        self.assertFalse(S.buy_interval_has_room(4.95,4.97,4.07,4.96,1))

    def test_estimate_uses_twenty_percent_for_supported_stocks_on_growth_boards(self):
        plan=dict(rule='volume_breakout',plan=dict(plan_ready=True,checklist=[],rejection_reasons=[],
                  sniper=dict(secondary_buy=81.,ideal_buy=82.)))
        for code in ('300001','301001','688001'):
            self.assertTrue(S.review_next_session_setups([plan],100.,code)[0]['plan']['plan_ready'])
        self.assertFalse(S.review_next_session_setups([plan],100.,'000001')[0]['plan']['plan_ready'])

    def test_distant_signal_close_keeps_valid_pullback_plan_but_warns_to_wait(self):
        rows=rising();rows[-1].update(open=14.,close=14.1,high=14.15,low=13.9,volume=2000.)
        plan=S.build_setup_plan(rows,'trend_pullback')
        self.assertGreater(rows[-1]['close'],plan['pivot']*1.05)
        self.assertGreaterEqual(plan['risk_reward'],1.5)
        self.assertTrue(plan['plan_ready'],plan['rejection_reasons'])
        self.assertTrue(plan['chase_risk'])
        self.assertIn('等待回踩','；'.join(plan['warnings']))
        self.assertEqual(plan['plan_revision'],S.PLAN_REVISION)
        self.assertTrue(all(c['status']!='不满足' for c in plan['checklist']))
        self.assertLess(plan['sniper']['ideal_buy'],rows[-1]['close'])

    def test_sustained_uptrend_can_qualify_without_ma20_cross(self):
        rows=rising();out=S.evaluate_setups(rows)
        self.assertIn('trend_pullback',[p['rule'] for p in out])
        plan=next(p['plan'] for p in out if p['rule']=='trend_pullback')
        self.assertTrue(plan['plan_ready'],plan)
        self.assertEqual(plan['strategy_version'],S.VERSION)

    def test_breakout_needs_volume_and_close_confirmation(self):
        rows=rising();rows[-1].update(open=13.2,close=13.7,high=13.72,low=13.18,volume=2000.)
        self.assertIn('volume_breakout',[p['rule'] for p in S.evaluate_setups(rows)])
        rows[-1]['volume']=1000.
        self.assertNotIn('volume_breakout',[p['rule'] for p in S.evaluate_setups(rows)])

    def test_reclaim_without_rising_ma20_is_not_confirmed(self):
        rows=rising()
        for i,r in enumerate(rows):
            c=20-i*.08;r.update(open=c,close=c,high=c+.1,low=c-.1)
        rows[-1].update(open=15.2,close=16.3,high=16.35,low=15.1,volume=3000.)
        self.assertNotIn('ma20_reclaim',[p['rule'] for p in S.evaluate_setups(rows)])

    def test_reclaim_needs_both_cross_and_volume_confirmation(self):
        rows=rising();rows[-2].update(open=12.38,close=12.4,high=12.55,low=12.3)
        rows[-1].update(open=13.18,close=13.2,high=13.22,low=12.9,volume=2000.)
        self.assertTrue(S.entry_signal(rows,'trend'))
        self.assertIn('ma20_reclaim',[p['rule'] for p in S.evaluate_setups(rows)])
        rows[-1]['volume']=1000.
        self.assertNotIn('ma20_reclaim',[p['rule'] for p in S.evaluate_setups(rows)])

    def test_prices_are_cent_executable_and_insufficient_upside_is_rejected(self):
        rows=rising();plan=S.build_setup_plan(rows,'trend_pullback')
        z=plan['sniper']
        for v in z.values():
            if isinstance(v,(float,int)):self.assertEqual(Decimal(str(v))*100,(Decimal(str(v))*100).to_integral_value())
        self.assertGreaterEqual(round(z['ideal_buy']-z['secondary_buy'],2),.01)
        self.assertGreaterEqual(plan['risk_reward'],1.5)
        rows[10]['high']=S.ma([r['close'] for r in rows],10)*1.01
        # Bound the past resistance just above the entry ceiling.
        for r in rows[:-1]:r['high']=max(r['open'],r['close'])+.001
        plan=S.build_setup_plan(rows,'trend_pullback')
        self.assertFalse(plan['plan_ready'])

    def test_bad_data_and_future_suffix_cannot_leak(self):
        rows=rising();before=S.evaluate_setups(rows)
        changed=deepcopy(rows);changed[-1]['volume']=float('nan')
        self.assertEqual(S.evaluate_setups(changed),[])
        future=deepcopy(rows);future.append(dict(rows[-1],date='2027-01-01',close=999.))
        self.assertEqual(S.evaluate_setups(future[:len(rows)]),before)
        self.assertEqual(S.evaluate_setups(list(reversed(rows))),[])


if __name__=='__main__':unittest.main()
