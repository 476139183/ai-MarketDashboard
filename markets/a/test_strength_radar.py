import unittest
from copy import deepcopy
from pathlib import Path
import json,tempfile
from unittest.mock import Mock,patch
from datetime import date,timedelta
import strength_radar as S

def bars(kind='trend'):
    start=date(2026,6,1);rows=[];p=10
    for i in range(90):
        change=.002 if i<85 else .012
        previous=p;p*=1+change
        rows.append(dict(date=(start+timedelta(days=i)).isoformat(),open=previous,high=p*1.005,low=previous*.995,close=p,volume=8e6))
    return rows
class StrengthTests(unittest.TestCase):
    def test_snapshot_projection_is_reused_until_publish_and_progress_stays_current(self):
        def report(day):
            return dict(signal_date=day, rule_version=S.VERSION, items=[])
        with tempfile.TemporaryDirectory() as directory:
            cache=Path(directory)
            with patch.object(S,'CACHE',cache), patch.object(S,'LATEST',cache/'latest.json'):
                service=S.StrengthService()
                project=Mock(side_effect=lambda raw:dict(raw,shortlist_limit=20))
                S.publish(report('2026-11-30'))
                self.assertEqual(service.snapshot(project=project)['completed'],0)
                service.progress(11,20)
                self.assertEqual(service.snapshot(project=project)['completed'],11)
                project.assert_called_once()
                S.publish(report('2026-12-01'))
                self.assertEqual(service.snapshot(project=project)['signal_date'],'2026-12-01')
                self.assertEqual(project.call_count,2)
                with self.assertRaisesRegex(ValueError,'保留 2026-12-01'):
                    S.publish(report('2026-11-30'))
                self.assertEqual(service.snapshot()['signal_date'],'2026-12-01')

    def test_manual_trend_requires_volume_and_uses_only_signal_day_prefix(self):
        rows = bars()
        for row in rows:
            row['volume'] = 10_000_000
        day = rows[-1]['date']
        calendar = [row['date'] for row in rows]
        stock = dict(code='600519', name='趋势样例', board='主板')
        self.assertIsNone(S.manual_trend_watch(stock, rows, day, calendar))
        rows[-1]['volume'] = 12_000_000
        self.assertIsNone(S.manual_trend_watch(stock, rows, day, calendar))
        rows[-1]['high'] = rows[-1]['low'] + rows[-2]['close'] * .05
        result = S.manual_trend_watch(stock, rows, day, calendar)
        self.assertEqual(result['amplitude_pct'], 5)
        self.assertEqual(result['volume_ratio'], 1.2)
        self.assertGreater(result['close'], result['ma10'])
        future = dict(rows[-1], date=(date.fromisoformat(day) + timedelta(days=1)).isoformat(), close=1)
        self.assertEqual(S.manual_trend_watch(stock, rows + [future], day, calendar), result)

    def test_strong_watch_includes_a_quiet_day_in_a_sustained_trend(self):
        rows = bars()
        for index, row in enumerate(rows):
            close = 12 * 1.012 ** index
            row.update(open=close*.99, high=close*1.01, low=close*.98, close=close, volume=10_000_000)
        day = rows[-1]['date']
        calendar = [row['date'] for row in rows]
        stock = dict(code='600519', name='趋势样例', board='主板')
        self.assertIsNone(S.manual_trend_watch(stock, rows, day, calendar))
        observation = S.manual_trend_watch(stock, rows, day, calendar, include_strong=True)
        self.assertTrue(observation['strong_watch'])
        self.assertFalse(observation['near_watch'])

    def test_weekly_candidate_requires_completed_monthly_uptrend(self):
        from test_stock_setups import rising
        rows=rising()
        for i,row in enumerate(rows):
            row['date']=(date(2026,10,20)-timedelta(days=64-i)).isoformat();row['volume']=8e6

        for row,c in zip(rows[-7:],[12.7,12.75,12.7,12.68,12.75,12.8,12.85]):row.update(open=c-.03,close=c,high=c+.08,low=c-.1,volume=5e6)
        rows[-1]['volume']=8e6
        dates=['2026-02-27','2026-03-31','2026-04-30','2026-05-29','2026-06-30','2026-07-31','2026-08-31','2026-09-30']
        months=[dict(date=d,open=c,high=c+.1,low=c-.1,close=c) for d,c in zip(dates,[6,7,8,9,10,10.3,10.7,12.2])]
        stock=dict(code='600001',name='样例',board='主板')
        ready=S.evaluate(stock,rows,'2026-10-20',monthly_rows=months,calendar=dates)
        self.assertEqual(ready['monthly_context']['state'],'up')
        self.assertEqual(ready['weekly_setup']['state'],'candidate')
        self.assertEqual(ready['weekly_setup']['horizon_trading_days'],5)
        self.assertFalse(ready['weekly_setup']['execution_enabled'])
        rejected=S.evaluate(dict(stock,name='ST样例'),rows,'2026-10-20',monthly_rows=months,calendar=dates)
        self.assertNotEqual(rejected['weekly_setup']['state'],'candidate')
        weak=[dict(r,open=16,high=17,low=15,close=16) if i<6 else r for i,r in enumerate(months)]
        blocked=S.evaluate(stock,rows,'2026-10-20',monthly_rows=weak,calendar=dates)
        self.assertNotEqual(blocked['weekly_setup']['state'],'candidate')

    def test_extended_trend_without_prior_v2_hit_is_kept_as_structure_tracking(self):
        rows=bars();price=10.
        for row in rows:
            previous=price;price*=1.02
            row.update(open=previous,high=price*1.005,low=previous*.995,close=price,volume=8e6)
        stock=dict(code='002242',name='趋势样例',board='主板')
        report=S.screen([stock],{stock['code']:rows},rows[-1]['date'])
        self.assertEqual(report['items'],[])
        self.assertEqual(len(report['tracking_items']),1)
        item=report['tracking_items'][0]
        self.assertEqual(item['tracking_basis'],'trend_structure')
        self.assertTrue(item['first_structure_date'])
        self.assertIsNone(item['first_signal_date'])
        self.assertTrue(item['trend_context']['active'])
        self.assertFalse(item['execution_enabled'])

    def test_structure_only_and_old_pattern_tracking_can_be_sorted_together(self):
        old=bars();old[-1]['volume']=1000
        trend=deepcopy(old);price=10.
        for row in trend:
            previous=price;price*=1.02
            row.update(open=previous,high=price*1.005,low=previous*.995,close=price,volume=8e6)
        stocks=[dict(code='600001',name='旧形态',board='主板'),dict(code='600002',name='持续趋势',board='主板')]
        report=S.screen(stocks,{'600001':old,'600002':trend},trend[-1]['date'])
        self.assertEqual(len(report['tracking_items']),2)

    def test_reclaim_research_zone_needs_right_side_confirmation_and_no_future_suffix(self):
        from test_stock_setups import rising
        rows=rising()
        for row in rows:row['volume']=8e6
        rows[-2]['volume']=5e6
        rows[-1].update(open=13.15,close=13.5,high=13.55,low=13.08)
        stock=dict(code='600001',name='趋势样例',board='主板');day=rows[-1]['date']
        result=S.evaluate(stock,rows,day)['trend_context']
        self.assertEqual(result['state'],'entry_confirmed',result)
        self.assertLess(result['stop'],result['lower']);self.assertLess(result['lower'],result['upper'])
        self.assertIsNone(result['target'])
        self.assertFalse(result['execution_enabled'])
        future=dict(rows[-1],date='2027-01-01',close=999.,high=1000.)
        self.assertEqual(result,S.evaluate(stock,rows+[future],day)['trend_context'])
        rows[-1].update(open=13.2,close=13.1,high=13.55,low=13.08)
        self.assertNotEqual(S.evaluate(stock,rows,day)['trend_context']['state'],'entry_confirmed')

    def test_reclaim_requires_contraction_during_the_pullback(self):
        from test_stock_setups import rising
        rows=rising()
        for row in rows:row['volume']=8e6
        rows[-1].update(open=13.15,close=13.5,high=13.55,low=13.08)
        result=S.evaluate(dict(code='600001',name='样例',board='主板'),rows,rows[-1]['date'])
        self.assertNotEqual(result['trend_context']['state'],'entry_confirmed')

    def test_continuous_strength_does_not_need_fresh_twenty_day_breakout(self):
        rows=bars();rows[-10]['high']=rows[-1]['close']*1.1
        r=S.evaluate({'code':'300324','name':'样例','board':'创业板'},rows,rows[-1]['date'])
        self.assertEqual(r['stage'],'matched');self.assertIn('steady_rise',r['patterns']);self.assertFalse(r['execution_enabled']);self.assertGreater(r['metrics']['up_days5'],2)
    def test_results_do_not_depend_on_stock_code_or_future_rows(self):
        rows=bars();day=rows[-1]['date'];future=dict(rows[-1],date='2027-01-01',close=1000,high=1001)
        a=S.evaluate({'code':'300324','name':'样例','board':'创业板'},rows,day)
        b=S.evaluate({'code':'002036','name':'样例','board':'主板'},rows+[future],day)
        self.assertEqual(a['metrics'],b['metrics']);self.assertEqual(a['patterns'],b['patterns'])
    def test_risk_names_missing_data_suspension_and_duplicates_are_not_opportunities(self):
        rows=bars();stock={'code':'600001','name':'正常','board':'主板'}
        self.assertEqual(S.evaluate(dict(stock,name='ST样例'),rows,rows[-1]['date'])['stage'],'security')
        self.assertEqual(S.evaluate(stock,rows, '2027-01-01')['stage'],'data')
        r=deepcopy(rows);r[-1]['volume']=0;self.assertEqual(S.evaluate(stock,r,r[-1]['date'])['stage'],'suspended')
        self.assertEqual(S.evaluate(stock,rows+[rows[-1]],rows[-1]['date'])['stage'],'data')
    def test_extended_price_is_not_promoted_as_new_opportunity(self):
        rows=bars()
        for row in rows[-5:]:
            for key in ('open','high','low','close'):row[key]*=1.3
        r=S.evaluate({'code':'600001','name':'正常','board':'主板'},rows,rows[-1]['date'])
        self.assertEqual(r['stage'],'extended')
    def test_base_recovery_can_be_seen_before_ma20_turns_up_but_is_labeled_risky(self):
        rows=bars()
        for i,row in enumerate(rows):
            c=15-i*.06 if i<85 else 9.9+(i-85)*.1
            row.update(open=c-.03,high=c+.05,low=c-.08,close=c,volume=8e6)
        result=S.evaluate({'code':'600002','name':'底部样例','board':'主板'},rows,rows[-1]['date'])
        self.assertIn('base_recovery',result['patterns']);self.assertLess(result['metrics']['ma20_slope'],0);self.assertIn('修复',result['risk_note'])
    def test_recent_signal_is_tracked_separately_when_today_no_longer_matches(self):
        rows=bars();rows[-1]['volume']=1000
        report=S.screen([{'code':'600003','name':'样例','board':'主板'}],{'600003':rows},rows[-1]['date'])
        self.assertEqual(len(report['items']),0);self.assertEqual(len(report['tracking_items']),1)
        self.assertEqual(report['tracking_items'][0]['patterns'],[]);self.assertIn('first_signal_date',report['tracking_items'][0])
    def test_collection_failure_retains_previous_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'latest.json';path.write_text('{"items": [{"code": "600001"}]}')
            service=S.StrengthService()
            with patch.object(S,'LATEST',path),patch.object(S,'collect',side_effect=ValueError('日线源未就绪')):
                service._job();result=service.snapshot()
            self.assertEqual(result['items'][0]['code'],'600001');self.assertIn('未就绪',result['error']);self.assertEqual(result['status'],'idle')
    def test_limit_locked_bar_does_not_erase_prior_signal_from_tracking(self):
        rows=bars();price=rows[-2]['close']*1.1
        rows[-1].update(open=price,high=price,low=price,close=price)
        stock={'code':'002685','name':'样例','board':'主板'}
        result=S.screen([stock],{stock['code']:rows},rows[-1]['date'])
        self.assertEqual(result['items'],[]);self.assertEqual(len(result['tracking_items']),1)
        self.assertEqual(result['tracking_items'][0]['stage'],'locked');self.assertEqual(result['tracking_items'][0]['close'],price)
        self.assertFalse(result['tracking_items'][0]['execution_enabled'])
    def test_partial_coverage_is_explicit_and_returns_all_matches_not_top_five(self):
        rows=bars();stocks=[dict(code=f'{i:06}',name='样例',board='主板') for i in range(1,13)]
        report=S.screen(stocks,{s['code']:rows for s in stocks[:10]},rows[-1]['date'])
        self.assertEqual(report['coverage']['ready'],10);self.assertEqual(report['coverage']['total'],12);self.assertEqual(len(report['items']),10)
        self.assertFalse(report['coverage']['complete']);self.assertEqual(report['stages']['data'],2)
    def test_early_reclaim_observes_a_liquid_cross_while_ma20_is_falling(self):
        rows=bars()
        for i,row in enumerate(rows):
            close=19-i*.03
            row.update(open=close,high=close+.1,low=close-.1,close=close,volume=4e6)
        rows[-1].update(open=17.15,high=17.85,low=17.10,close=17.65,volume=6e6)
        stock=dict(code='301107',name='样例',board='创业板')
        date=rows[-1]['date']
        report=S.screen([stock],{stock['code']:rows},date)
        self.assertEqual(report['pattern_counts'].get('early_ma20_reclaim'),1)
        self.assertFalse(report['items'][0]['execution_enabled'])
        self.assertLess(report['items'][0]['metrics']['ma20_slope'],0)
        rows[-1]['volume']=4.7e6
        self.assertNotIn('early_ma20_reclaim',S.evaluate(stock,rows,date)['patterns'])

    def test_scan_requires_recent_market_sessions_and_explains_exact_code(self):
        rows=bars()
        stock=dict(code='300001',name='停牌样本',board='创业板')
        report=S.screen([stock],{'300001':rows[:-3]+rows[-2:]},rows[-1]['date'],
                        calendar=[row['date'] for row in rows])
        self.assertEqual(report['items'],[])
        self.assertEqual(report['coverage']['missing'],1)
        self.assertIn('25个市场交易日',report['lookup']['300001']['reason'])

    def test_scan_marks_signal_continuity_from_completed_rows(self):
        rows=bars()
        code='300001'
        report=S.screen([dict(code=code,name='持续样本',board='创业板')],{code:rows},rows[-1]['date'])
        item=report['items'][0]
        self.assertGreater(item['continuing_sessions'],1)
        self.assertEqual(item['signal_state'],'continuing')
        self.assertEqual(item['latest_signal_date'],rows[-1]['date'])

    def test_macd_pullback_and_later_breakout_are_separate_research_states(self):
        rows=bars()[:-4]
        prices=[13.0,13.3,13.8,13.4,14.0]
        for i,(price,volume) in enumerate(zip(prices,[9e6,10e6,11e6,7e6,12e6])):
            rows.append(dict(date=(date.fromisoformat(rows[-1]['date'])+timedelta(days=1)).isoformat(),
                             open=price,close=price,high=price+.1,low=[12.8,13.1,13.2,13.25,13.15][i],volume=volume))
        stock=dict(code='300012',name='形态样本',board='创业板')
        watch_date=rows[-2]['date']
        seen=S.evaluate(stock,rows,watch_date)['macd_setup']
        self.assertEqual(seen,S.evaluate(stock,rows[:-1],watch_date)['macd_setup'])
        self.assertEqual(seen['state'],'pullback')
        self.assertEqual(seen['support'],13.2)
        self.assertEqual(seen['resistance'],13.9)
        out=S.screen([stock],{stock['code']:rows},rows[-1]['date'])
        setup=out['macd_items'][0]['macd_setup']
        self.assertEqual(setup['state'],'restart')
        self.assertTrue(setup['intraday_undercut'])
        self.assertFalse(setup['execution_enabled'])
        broken=deepcopy(rows)
        broken[-1].update(open=13.15,close=13.15)
        self.assertIsNone(S.evaluate(stock,broken,broken[-1]['date']).get('macd_setup'))

    def test_macd_breakout_on_first_day_above_zero_is_not_a_restart(self):
        closes=[14-i*.055 for i in range(70)]+[10.35,10.55,10.75,11.05,11.45,11.7,12.,12.25,12.55,12.7]
        rows=[dict(row,open=price,close=price,high=price+.05,low=price-.05,volume=8e6)
              for row,price in zip(bars(),closes)]
        rows[-1]['volume']=10e6
        stock=dict(code='300812',name='形态样本',board='创业板')
        self.assertIsNone(S.evaluate(stock,rows,rows[-2]['date'])['macd_setup'])
        setup=S.evaluate(stock,rows,rows[-1]['date'])['macd_setup']
        self.assertEqual(setup['state'],'zero_cross')
        self.assertNotIn('support',setup)
        self.assertFalse(setup['execution_enabled'])
        no_volume=deepcopy(rows)
        no_volume[-2]['volume']=0
        self.assertIsNone(S.evaluate(stock,no_volume,no_volume[-1]['date'])['macd_setup'])
        price=rows[-1]['close']
        rows[-1].update(high=price,low=price)
        self.assertIsNone(S.evaluate(stock,rows,rows[-1]['date'])['macd_setup'])

if __name__=='__main__':unittest.main()
