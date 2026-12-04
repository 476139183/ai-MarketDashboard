from contextlib import closing
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
import sys
from unittest.mock import patch
import a_share_paper as P


def clock(day=9,hour=10,second=0):return int(datetime(2026,11,day,hour,0,second,tzinfo=P.BJ).timestamp()*1000)

def radar(signal='2026-11-06',code='600519'):
    return dict(signal_date=signal,generated_at=signal+'T16:00:00+08:00',market_pass=True,
      strategy_candidates=[dict(code=code,name='测试股票',category='策略候选',market_pass=True,close=10.2,plan_ready=True,
      trade_plan=dict(plan_ready=True,sniper=dict(ideal_buy=10,secondary_buy=9.5,stop_loss=9,take_profit=12)))],watch_pool=[])


def observation(now=None,price=9.99,symbol='600519',**updates):
    now=clock() if now is None else now
    prev='2026-11-06' if P.day(now)=='2026-11-09' else '2026-11-09'
    rows=[dict(date=(datetime.fromisoformat(prev)-timedelta(days=19-i)).date().isoformat(),close=10.2) for i in range(20)]
    q=dict(symbol=symbol,source=P.SOURCE,name='测试股票',price=price,previous_close=10.2,quote_at=now,volume=100,
           bid=round(price-.01,2),ask=round(price+.00,2),upper_limit=13,lower_limit=8)
    q.update(updates)
    return dict(quote=q,daily=rows)


class ASharePaperTests(unittest.TestCase):
    def test_board_opens_intraday_but_sells_on_next_session_after_close_review(self):
        self.buy()
        now = clock(day=10)
        sealed = dict(day_high=13., day_low=13., bid=13., ask=0., bid_lots=200)
        self.step(now, data=observation(now, price=13., **sealed), plans={})
        position = self.account.snapshot(now=now)['positions'][0]
        self.assertEqual(position['exit_status'], '等收盘复核涨停封单')
        self.assertEqual(position['last_limit_up_book']['amount'], 260000)
        now = clock(day=10, second=5)
        self.step(now, data=observation(now, price=11.9, day_high=13., day_low=11.9), plans={})
        self.assertEqual(len(self.account.snapshot(now=now)['positions']), 1)
        close = datetime(2026,11,10,15,0,tzinfo=P.BJ)
        reviews = {'600519':dict(price=11.9,bid=11.89,ask=11.90,limits=(13.,8.),volume=100,time=close)}
        runner = P.ASharePaperRunner(self.account, load_radar=lambda: {}, close_quotes=lambda codes: reviews)
        runner.tick(now=clock(day=10,hour=15)+5*60*1000)
        reviewed = self.account.snapshot()['positions'][0]['limit_up_review']
        self.assertEqual((reviewed['date'],reviewed['action']), ('2026-11-10','sell'))
        next_day = clock(day=11)
        self.step(next_day, data=observation(next_day,price=11.9), plans={},
                  calendar=self.calendar+['2026-11-10','2026-11-11'])
        state = self.account.snapshot(now=next_day)
        self.assertEqual(state['positions'], [])
        self.assertEqual(state['trades'][0]['reason'], 'target_after_limit_up')

    def test_close_only_review_waits_for_queue_then_keeps_strong_board(self):
        self.buy()
        close = datetime(2026,11,10,15,0,tzinfo=P.BJ)
        now = int(close.timestamp()*1000)+5*60*1000
        quote = dict(price=13.,bid=13.,ask=0.,day_high=13.,day_low=13.,limits=(13.,8.),volume=100,time=close)
        self.account.review_limit_up_exits({'600519':quote},now)
        self.assertNotIn('limit_up_review',self.account.snapshot()['positions'][0])
        self.account.review_limit_up_exits({'600519':dict(quote,bid_lots=200)},now)
        review = self.account.snapshot()['positions'][0]['limit_up_review']
        self.assertEqual(review['action'],'hold')
        self.assertEqual(review['book']['volume_ratio'],2)
        next_day = clock(day=11)
        self.step(next_day,data=observation(next_day,price=12.1),plans={},
                  calendar=self.calendar+['2026-11-10','2026-11-11'])
        self.assertEqual(len(self.account.snapshot()['positions']),1)

    def test_volume_breakout_waits_for_fresh_quotes_after_opening_five_minutes(self):
        source = radar()
        source['strategy_candidates'][0]['trade_plan']['strategy_rule'] = 'volume_breakout'
        opening = clock() - 30*60*1000
        self.account.set_enabled(True, now=opening)
        for seconds in (5, 12, 300, 305):
            now = opening + seconds*1000
            self.account.step(source, self.calendar, {'600519': observation(now)}, now=now)
            state = self.account.snapshot(now=now)
            self.assertEqual(len(state['positions']), int(seconds==305))
            if seconds<300:
                self.assertEqual(state['pending'], {})

    def test_price_ceiling_keeps_5999_and_blocks_60_for_forward_plans(self):
        source = radar()
        row = source['strategy_candidates'][0]
        row['close'] = 59.99
        self.assertEqual(len(P.approved_plans(source, '2026-11-06', clock())), 1)
        row['close'] = 60
        self.assertEqual(P.approved_plans(source, '2026-11-06', clock()), [])
        self.assertEqual(len(P.approved_plans(source, '2026-11-06', clock(), historical_research=True)), 1)

    def test_two_percent_priority_keeps_the_other_price_groups(self):
        plans=[dict(code=code,signal_close=close,lower=9.9*scale,upper=10*scale)
               for code,close,scale in [('far',10.7,1),('middle',10.3,1),('high',59,6),
                                        ('near',10.2,1),('just_outside',10.201,1)]]
        P.prioritize_live_plans(plans)
        self.assertEqual([p['code'] for p in plans],['near','middle','just_outside','far','high'])
        self.assertEqual(plans[0]['entry_band_distance_pct'],2)

    def test_distant_yesterday_close_waits_for_in_band_quote_and_records_revision(self):
        from test_stock_setups import rising
        import stock_setups as S
        rows=rising();rows[-1].update(open=14.,close=14.1,high=14.15,low=13.9,volume=2000.)
        plan=S.build_setup_plan(rows,'trend_pullback');r=radar()
        r['strategy_candidates'][0].update(close=14.1,plan_ready=plan['plan_ready'],trade_plan=plan)
        self.account.set_enabled(True,now=clock())
        for sec,price in [(0,14.1),(5,14.1),(10,plan['sniper']['ideal_buy']-.01),(15,plan['sniper']['ideal_buy']-.01)]:
            pack=observation(clock(second=sec),price=price,previous_close=14.1,upper_limit=20.,lower_limit=5.)
            pack['daily'][-1]['close']=14.1
            self.account.step(r,self.calendar,{'600519':pack},now=clock(second=sec))
            if sec<15:self.assertEqual(self.account.snapshot()['positions'],[])
        position=self.account.snapshot()['positions'][0]
        self.assertEqual(position['plan']['plan_revision'],S.PLAN_REVISION)
        self.assertLessEqual(position['entry_price'],plan['sniper']['ideal_buy'])

    def test_runner_refreshes_old_plan_revision_only_after_close(self):
        old=dict(radar('2026-11-09'),entry_revision=P.scan_revision(),continuation_enabled=P.C.RELEASED,
                 oversold_reversal_enabled=False,plan_revision='old')
        calls=[];new=dict(old,plan_revision=P.SETUP_PLAN_REVISION)
        self.account.set_enabled(True,now=clock(hour=16))
        with self.account.transaction() as s:
            s.update(scan_attempt_day='2026-11-09',scan_entry_revision=P.scan_revision(),
                     scan_continuation_enabled=P.C.RELEASED,scan_reversal_enabled=False,scan_plan_revision='old')
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:old,refresh=lambda:calls.append(1) or new)
        runner.tick(now=clock(hour=16));runner.tick(now=clock(hour=17))
        state=self.account.snapshot()
        self.assertEqual(calls,[1]);self.assertEqual(state['candidate_snapshot']['plan_revision'],P.SETUP_PLAN_REVISION)
        self.assertEqual(state['scan_plan_revision'],P.SETUP_PLAN_REVISION)

    def test_snapshot_explains_market_and_plan_blocks_without_turning_watch_into_orders(self):
        source=radar();source.update(universe_size=100,scanned=95,excluded_count=52,market_pass=False,strategy_candidates=[])
        source['watch_pool']=[dict(confirmed_rules=['trend_pullback'],plan_ready=True,trade_plan=dict(plan_ready=True)),
            dict(confirmed_rules=['trend_pullback'],plan_ready=False,trade_plan=dict(rejection_reasons=['距离回踩中心超过5%，不追高'])),
            dict(confirmed_rules=[],plan_ready=False,trade_plan=dict(summary='仅原始观察信号'))]
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:source)
        state=runner.snapshot();d=state['source_diagnostics']
        self.assertEqual(d['universe'],100);self.assertEqual(d['confirmed'],2)
        self.assertEqual(d['ready_before_market'],1);self.assertEqual(d['market_blocked'],1)
        self.assertEqual(d['plan_rejections']['距离回踩中心超过5%，不追高'],1)
        self.assertEqual(state['plans'],[]);self.assertEqual(state['positions'],[])

    def test_reversal_requires_release_or_explicit_paper_trial_for_live_source(self):
        from test_oversold_reversal import setup_history,minutes
        r=radar();r.update(market_pass=False,oversold_reversal_enabled=True,oversold_reversal_market_pass=True)
        r['strategy_candidates'][0].update(close=12.15,trade_plan=P.M.build_plan(*setup_history(),'测试'))
        t=clock();pack=observation(t,price=12.1,previous_close=12.15,ask=12.1,upper_limit=14.,lower_limit=10.)
        for row in pack['daily']:row['close']=12.15
        pack['minutes']=[dict(b,time='2026-11-09'+b['time'][10:]) for b in minutes()]
        self.account.set_enabled(True,now=t-10000)
        with patch.object(P.M,'RELEASED',False),patch.object(P.M,'PAPER_TRIAL',False):
            self.account.step(r,self.calendar,{'600519':pack},now=t)
            self.assertEqual(self.account.snapshot()['plans'],[])
        stale=deepcopy(r);stale['strategy_candidates'][0]['trade_plan']['strategy_version']='a-oversold-reversal-v1'
        with patch.object(P.M,'RELEASED',False),patch.object(P.M,'PAPER_TRIAL',True):
            self.account.step(stale,self.calendar,{'600519':pack},now=t)
            self.assertEqual(self.account.snapshot()['plans'],[])
        with patch.object(P.M,'RELEASED',False),patch.object(P.M,'PAPER_TRIAL',True):
            for offset in (5000,10000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
            self.assertEqual(len(self.account.snapshot()['positions']),1)

    def test_reversal_uses_its_mean_target_after_t_plus_one_and_not_legacy_ma10(self):
        from test_oversold_reversal import setup_history,minutes
        r=radar();plan=P.M.build_plan(*setup_history(),'测试')
        r.update(market_pass=False,oversold_reversal_enabled=True,oversold_reversal_market_pass=True)
        r['strategy_candidates'][0].update(close=12.15,trade_plan=plan)
        t=int(datetime.fromisoformat('2026-11-09T10:00:05+08:00').timestamp()*1000)
        pack=observation(t,price=12.1,previous_close=12.15,ask=12.1,bid=12.09,upper_limit=14.,lower_limit=10.)
        for row in pack['daily']:row['close']=12.15
        pack['minutes']=[dict(b,time='2026-11-09'+b['time'][10:]) for b in minutes()]
        self.account.set_enabled(True,now=t-10000)
        with patch.object(P.M,'RELEASED',True):
            for offset in (0,5000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
            p=self.account.snapshot()['positions'][0]
            self.assertEqual(p['target'],12.55)
            self.assertLessEqual(p['plan']['estimated_stop_risk'],500.)
            pack['quote'].update(price=12.6,bid=12.59,quote_at=t+10000)
            self.account.step(r,self.calendar,{'600519':pack},now=t+10000)
            self.assertEqual(self.account.snapshot()['trades'],[])
            tomorrow=int(datetime.fromisoformat('2026-11-10T10:00:05+08:00').timestamp()*1000)
            newer=observation(tomorrow,price=12.4,previous_close=12.2,bid=12.39,upper_limit=14.,lower_limit=10.)
            for row in newer['daily']:row['close']=13.
            newer['daily'][-1]['close']=12.2
            # Last close is below MA10, but the reversal's own target/failure has not occurred.
            self.account.step({},self.calendar+['2026-11-10'],{'600519':newer},now=tomorrow)
            self.assertEqual(self.account.snapshot()['trades'],[])
            newer['quote'].update(price=12.6,bid=12.59,quote_at=tomorrow+5000)
            self.account.step({},self.calendar+['2026-11-10'],{'600519':newer},now=tomorrow+5000)
            self.assertEqual(self.account.snapshot()['trades'][0]['reason'],'target')

    def test_reversal_rejects_in_band_quote_when_net_mean_reward_cannot_cover_stop_risk(self):
        from test_oversold_reversal import setup_history,minutes
        r=radar();r.update(market_pass=False,oversold_reversal_enabled=True,oversold_reversal_market_pass=True)
        r['strategy_candidates'][0].update(close=12.15,trade_plan=P.M.build_plan(*setup_history(),'测试',version='a-oversold-reversal-v2'))
        t=int(datetime.fromisoformat('2026-11-09T10:00:05+08:00').timestamp()*1000)
        pack=observation(t,price=12.2,previous_close=12.15,ask=12.2,bid=12.19,upper_limit=14.,lower_limit=10.)
        for row in pack['daily']:row['close']=12.15
        pack['minutes']=[dict(b,time='2026-11-09'+b['time'][10:]) for b in minutes()]
        self.account.set_enabled(True,now=t-10000)
        with patch.object(P.M,'RELEASED',True),patch.object(P.M,'active_version',return_value='a-oversold-reversal-v2'):
            for offset in (0,5000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
        s=self.account.snapshot();self.assertEqual(s['positions'],[])
        self.assertIn('净目标空间',s['error'])

    def test_v3_reversal_rejects_mean_target_that_is_positive_only_before_cost_stress(self):
        from test_oversold_reversal import setup_history,minutes
        r=radar();r.update(market_pass=False,oversold_reversal_enabled=True,oversold_reversal_market_pass=True)
        plan=P.M.build_plan(*setup_history(),'测试');plan['sniper'].update(ideal_buy=12.23,take_profit=12.25)
        r['strategy_candidates'][0].update(close=12.15,trade_plan=plan)
        t=int(datetime.fromisoformat('2026-11-09T10:00:05+08:00').timestamp()*1000)
        pack=observation(t,price=12.2,previous_close=12.15,ask=12.2,bid=12.19,upper_limit=14.,lower_limit=10.)
        for row in pack['daily']:row['close']=12.15
        pack['minutes']=[dict(b,time='2026-11-09'+b['time'][10:]) for b in minutes()]
        self.account.set_enabled(True,now=t-10000)
        with patch.object(P.M,'RELEASED',True):
            for offset in (0,5000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
        self.assertEqual(self.account.snapshot()['positions'],[])

    def test_historical_prepare_only_cannot_fill_close_or_run_on_live_account(self):
        with self.assertRaisesRegex(ValueError,'历史'):
            self.account.step({},[],{},now=clock(),prepare_only=True)
        historical=P.ASharePaperAccount(Path(self.tmp.name)/'research.sqlite3',source='sina_historical_15m_open')
        historical.set_enabled(True,now=clock(second=0)-10000)
        pack=observation(clock(second=0));pack['quote']['source']='sina_historical_15m_open'
        historical.step(radar(),self.calendar,{'600519':pack},now=clock(second=0),prepare_only=True)
        pack['quote']['quote_at']=clock(second=5)
        historical.step(radar(),self.calendar,{'600519':pack},now=clock(second=5),prepare_only=True)
        self.assertEqual(historical.snapshot()['positions'],[])
        pack['quote']['quote_at']=clock(second=10)
        historical.step(radar(),self.calendar,{'600519':pack},now=clock(second=10))
        self.assertEqual(len(historical.snapshot()['positions']),1)

    def continuation_case(self):
        if str(P.RADAR_PATH.parent) not in sys.path:sys.path.append(str(P.RADAR_PATH.parent))
        from test_continuation import history,minutes
        import continuation as C
        plan=C.build_plan(*history(),'测试')
        r=radar();r.update(market_pass=False,continuation_market_pass=True,continuation_enabled=True)
        r['strategy_candidates'][0].update(close=13.2,trade_plan=plan)
        t=int(datetime.fromisoformat('2026-11-09T10:15:05+08:00').timestamp()*1000)
        pack=observation(t,price=13.4,previous_close=13.2,ask=13.4,bid=13.39,upper_limit=15.,lower_limit=11.)
        for row in pack['daily']:row['close']=13.2
        pack['minutes']=minutes('2026-11-09')
        return r,t,pack

    def trend_case(self):
        from test_continuation import history
        from test_trend_reclaim import bars
        r,t,pack=self.continuation_case();r.update(trend_reclaim_enabled=True,trend_reclaim_market_pass=True)
        r['strategy_candidates'][0]['trade_plan']=P.T.build_plan(*history(),'测试')
        pack['quote'].update(price=13.18,ask=13.18,bid=13.17)
        pack['minutes']=[dict(b,time='2026-11-09'+b['time'][10:]) for b in bars()]
        return r,t,pack

    def test_unreleased_trend_reclaim_blocks_live_buys_and_released_rule_keeps_ma20(self):
        r,t,pack=self.trend_case();self.account.set_enabled(True,now=t-10000)
        self.assertEqual(len(P.approved_plans(r,'2026-11-06',t)),1)
        with patch.object(P.T,'RELEASED',False):
            for offset in (0,5000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
        self.assertEqual(self.account.snapshot()['positions'],[])
        with patch.object(P.T,'RELEASED',True):
            for offset in (10000,15000):
                pack['quote']['quote_at']=t+offset;self.account.step(r,self.calendar,{'600519':pack},now=t+offset)
        p=self.account.snapshot()['positions'][0]
        self.assertEqual(p['costs']['exit_ma'],20);self.assertIsNone(p['target'])

    def test_missing_trend_center_does_not_leave_partially_approved_plan(self):
        r,t,_=self.trend_case();r['strategy_candidates'][0]['trade_plan']['center']=None
        self.assertEqual(P.approved_plans(r,'2026-11-06',t),[])

    @patch.object(P.C,'RELEASED',True)
    def test_overnight_archive_keeps_experimental_admission_flags(self):
        r,t,pack=self.continuation_case();source=[r]
        self.account.set_enabled(True,now=clock(day=6,hour=16))
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:source[0],refresh=lambda:r,
            fetch=lambda codes:{'600519':pack},calendar=lambda day:self.calendar)
        runner.tick(now=clock(day=6,hour=16))
        self.assertTrue(self.account.snapshot()['candidate_snapshot']['continuation_enabled'])
        source[0]=radar('2026-11-09')
        runner.tick(now=t);pack['quote']['quote_at']=t+5000;runner.tick(now=t+5000)
        self.assertEqual(len(self.account.snapshot()['positions']),1)

    @patch.object(P.C,'RELEASED',True)
    def test_continuation_requires_confirmation_and_limits_cash_and_costed_risk(self):
        r,t,pack=self.continuation_case()
        self.account.configure(dict(per_stock_budget=100000))
        self.account.set_enabled(True,now=t-10000)
        self.account.step(r,self.calendar,{'600519':pack},now=t)
        self.assertEqual(self.account.snapshot()['positions'],[])
        pack['quote']['quote_at']=t+5000
        self.account.step(r,self.calendar,{'600519':pack},now=t+5000)
        p=self.account.snapshot()['positions'][0]
        self.assertEqual(p['plan']['entry_mode'],'continuation')
        self.assertIsNone(p['target'])
        self.assertLessEqual(p['plan']['estimated_stop_risk'],250.)
        self.assertLessEqual(p['entry_price']*p['shares']+p['entry_fee'],50000.)
        pack['quote'].update(price=13.8,bid=13.79,quote_at=t+10000)
        self.account.step(r,self.calendar,{'600519':pack},now=t+10000)
        self.assertEqual(self.account.snapshot()['trades'],[])

    def test_continuation_cannot_buy_on_breakout_alone_or_bad_market_context(self):
        r,t,pack=self.continuation_case();self.account.set_enabled(True,now=t-10000)
        pack['minutes']=pack['minutes'][:2]
        self.account.step(r,self.calendar,{'600519':pack},now=t)
        pack['quote']['quote_at']=t+5000
        self.account.step(r,self.calendar,{'600519':pack},now=t+5000)
        self.assertEqual(self.account.snapshot()['positions'],[])
        r['continuation_market_pass']=False
        self.assertEqual(P.approved_plans(r,'2026-11-06',t),[])

    @patch.object(P.C,'RELEASED',True)
    def test_continuation_t_plus_one_then_small_profit_holds_until_structure_or_stop(self):
        r,t,pack=self.continuation_case();self.account.set_enabled(True,now=t-10000)
        self.account.step(r,self.calendar,{'600519':pack},now=t)
        pack['quote']['quote_at']=t+5000
        self.account.step(r,self.calendar,{'600519':pack},now=t+5000)
        p=self.account.snapshot()['positions'][0]
        pack['quote'].update(price=13.,bid=12.99,quote_at=t+10000)
        self.account.step(r,self.calendar,{'600519':pack},now=t+10000)
        self.assertEqual(self.account.snapshot()['trades'],[])
        tomorrow=int(datetime.fromisoformat('2026-11-10T10:15:05+08:00').timestamp()*1000)
        newer=observation(tomorrow,price=p['entry_price']+.03,previous_close=13.2,bid=p['entry_price']+.02,upper_limit=15.,lower_limit=11.)
        for row in newer['daily']:row['close']=13.2
        newer['minutes']=[]
        self.account.step({},self.calendar+['2026-11-10'],{'600519':newer},now=tomorrow)
        self.assertEqual(self.account.snapshot()['trades'],[])
        newer['quote'].update(price=13.,bid=12.99,quote_at=tomorrow+5000)
        self.account.step({},self.calendar+['2026-11-10'],{'600519':newer},now=tomorrow+5000)
        self.assertEqual(self.account.snapshot()['trades'][0]['reason'],'stop')

    def test_unreleased_channel_never_buys_in_live_account_even_if_snapshot_contains_it(self):
        r,t,pack=self.continuation_case();self.account.set_enabled(True,now=t-10000)
        with patch.object(P.C,'RELEASED',False):
            self.account.step(r,self.calendar,{'600519':pack},now=t)
            pack['quote']['quote_at']=t+5000
            self.account.step(r,self.calendar,{'600519':pack},now=t+5000)
        self.assertEqual(self.account.snapshot()['positions'],[])

    def test_stale_execution_daily_is_not_cached_as_success_and_can_retry(self):
        P.daily_rows.cache_clear()
        stale=[dict(date='2026-11-05',close=10)]
        fresh=[dict(date='2026-11-06',close=10)]
        from unittest.mock import Mock
        fallback=Mock(side_effect=[ValueError('日线未就绪'),(fresh,'fresh')])
        try:
            with patch('feeds.cn.from_sina',return_value=(stale,'stale')), \
                 patch.object(P,'market_calendar',return_value=self.calendar), \
                 patch.dict(sys.modules,radar=SimpleNamespace(_current_history=fallback)):
                with self.assertRaises(ValueError):P.daily_rows('600519','2026-11-09')
                self.assertEqual(P.daily_rows('600519','2026-11-09'),fresh)
                self.assertEqual(P.daily_rows('600519','2026-11-09'),fresh)
                self.assertEqual(fallback.call_count,2)
        finally:P.daily_rows.cache_clear()

    def test_incomplete_scan_retries_and_never_archives_invalid_empty_list(self):
        broken = dict(radar('2026-11-09'), data_ready=False, market_pass=False)
        calls = []
        source = [broken]
        runner = P.ASharePaperRunner(self.account, load_radar=lambda: source[0],
            refresh=lambda: calls.append('scan') or source[0], fetch=lambda codes: {})
        self.account.set_enabled(True, now=clock(hour=16))
        runner.tick(now=clock(hour=16))
        self.assertFalse(self.account.snapshot()['candidate_snapshot'])
        self.assertIn('日线', self.account.snapshot()['scan_error'])
        runner.tick(now=clock(hour=16, second=15))
        self.assertEqual(len(calls), 1)
        source[0] = dict(radar('2026-11-09'), data_ready=True)
        runner.tick(now=clock(hour=17))
        self.assertEqual(self.account.snapshot()['plan_date'], '2026-11-09')
        self.assertIsNone(self.account.snapshot()['scan_error'])

    def test_enabled_account_does_not_imply_live_worker(self):
        self.account.set_enabled(True, now=clock())
        runner = P.ASharePaperRunner(self.account, load_radar=radar)
        self.assertFalse(runner.snapshot()['runner_alive'])
        self.assertIsNone(runner.snapshot()['runner_last_tick_at'])

    def setUp(self):
        self.tmp=TemporaryDirectory();self.account=P.ASharePaperAccount(Path(self.tmp.name)/'a.sqlite3')
        self.calendar=['2026-11-05','2026-11-06','2026-11-09']

    def test_snapshot_is_read_only_and_reads_committed_state_while_writer_is_pending(self):
        self.assertEqual(self.account.snapshot()['cash'],P.INITIAL_BALANCE)
        self.assertFalse(self.account.path.exists())
        self.account.set_enabled(False)
        with closing(P.sqlite3.connect(self.account.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            state=P.json.loads(db.execute('SELECT body FROM a_paper_state').fetchone()[0])
            state['cash']=500
            db.execute('UPDATE a_paper_state SET body=? WHERE id=1',(P.json.dumps(state),))
            self.assertEqual(self.account.snapshot()['cash'],P.INITIAL_BALANCE)
            db.commit()
        self.assertEqual(self.account.snapshot()['cash'],500)
    def tearDown(self):self.tmp.cleanup()
    def step(self,now=None,data=None,plans=None,calendar=None):
        now=clock() if now is None else now
        self.account.step(radar() if plans is None else plans,(self.calendar+(['2026-11-10'] if P.day(now)=='2026-11-10' else [])) if calendar is None else calendar,
                          {'600519':observation(now) if data is None else data},now=now)
    def buy(self):
        self.account.set_enabled(True,now=clock());self.step();self.step(clock(second=5))
        return self.account.snapshot(now=clock(second=5))
    def test_new_plan_version_and_rule_are_archived_on_position(self):
        r=radar();r['strategy_version']='a-setups-v2'
        r['strategy_candidates'][0]['trade_plan'].update(strategy_version='a-setups-v2',strategy_rule='trend_pullback')
        self.account.set_enabled(True,now=clock())
        self.step(plans=r);self.step(clock(second=5),plans=r)
        p=self.account.snapshot(now=clock(second=5))['positions'][0]
        self.assertEqual(p['plan']['strategy_version'],'a-setups-v2')
        self.assertEqual(p['plan']['strategy_rule'],'trend_pullback')
    def test_default_paused_separate_cny_account(self):
        s=self.account.snapshot();self.assertFalse(s['enabled']);self.assertEqual(s['cash'],100000)
        self.assertEqual(s['market'],'a_share');self.assertEqual(s['positions'],[])
    def test_buy_requires_plan_and_later_quote_and_round_lot_with_fees(self):
        self.account.set_enabled(True,now=clock());self.step();self.assertEqual(self.account.snapshot()['positions'],[])
        self.step(clock(second=5));s=self.account.snapshot(now=clock(second=5));p=s['positions'][0]
        self.assertEqual(p['entry_price'],10);self.assertEqual(p['shares'],1900)
        self.assertAlmostEqual(s['cash'],80994.11);self.assertEqual(p['entry_fee'],5.89)
        self.assertEqual(p['stop'],9);self.assertEqual(p['target'],12)

    def test_lower_priced_plan_has_priority_without_blocking_other_valid_fills(self):
        r=radar()
        high=r['strategy_candidates'][0]
        high.update(close=50.,trade_plan=dict(plan_ready=True,
                    sniper=dict(secondary_buy=48.,ideal_buy=49.,stop_loss=45.,take_profit=56.)))
        low=radar(code='600001')['strategy_candidates'][0]
        r['strategy_candidates'].append(low)
        for low_at_price,expected in [(True,'600001'),(False,'600519')]:
            with self.subTest(low_at_price=low_at_price):
                account=P.ASharePaperAccount(Path(self.tmp.name)/f'focus-{low_at_price}.sqlite3')
                account.configure(dict(max_positions=1))
                account.set_enabled(True,now=clock())
                for second in (0,5):
                    now=clock(second=second)
                    high_obs=observation(now,price=48.5,previous_close=50.,lower_limit=45.,upper_limit=55.)
                    high_obs['daily'][-1]['close']=50.
                    low_obs=observation(now,price=9.99 if low_at_price else 10.5,symbol='600001')
                    account.step(r,self.calendar,{'600519':high_obs,'600001':low_obs},now=now)
                result=account.snapshot()
                self.assertEqual([p['code'] for p in result['plans']],['600001','600519'])
                self.assertEqual([p['code'] for p in result['positions']],[expected])

    def test_lower_priced_candidate_near_original_buy_band_ranks_first(self):
        r=radar()
        r['strategy_candidates'][0]['close']=10.75
        r['strategy_candidates'].append(radar(code='600001')['strategy_candidates'][0])
        self.account.set_enabled(True,now=clock())
        self.step(plans=r)
        plans=self.account.snapshot()['plans']
        self.assertEqual([p['code'] for p in plans],['600001','600519'])
        self.assertEqual([p['entry_band_distance_pct'] for p in plans],[2.,7.5])
    def test_weak_market_plan_uses_half_budget_including_fees(self):
        self.account=P.ASharePaperAccount(Path(self.tmp.name)/'history.sqlite3',source='historical')
        self.account.set_enabled(True,now=clock())
        r=dict(radar(),market_pass=False,market_policy='hs300-ma20-budget-v1')
        self.step(plans=r,data=observation(source='historical'))
        self.assertEqual(self.account.snapshot()['positions'],[])
        self.step(clock(second=5),plans=r,data=observation(clock(second=5),source='historical'))
        s=self.account.snapshot()
        self.assertEqual(len(s['positions']),1)
        p=s['positions'][0]
        self.assertEqual(p['shares'],900)
        self.assertEqual(p['plan']['budget_factor'],.5)
        self.assertEqual(p['plan']['market_policy'],'hs300-ma20-budget-v1')
        self.assertLessEqual(p['shares']*p['entry_price']+p['entry_fee'],10000)

    def test_live_weak_market_existing_plan_can_use_regular_budget(self):
        code='600020'
        r=dict(radar(code=code),market_pass=False,market_policy='hs300-ma20-budget-v1')
        row=r['strategy_candidates'][0]
        row.update(close=59.)
        row['trade_plan']['sniper'].update(secondary_buy=57.72,ideal_buy=58.62,stop_loss=54.,take_profit=64.)
        self.account.set_enabled(True,now=clock())
        for second in (0,5):
            now=clock(second=second)
            pack=observation(now,price=58.,symbol=code,previous_close=59.,lower_limit=47.2,upper_limit=70.8)
            pack['daily'][-1]['close']=59.
            self.account.step(r,self.calendar,{code:pack},now=now)
            if second==0:self.assertEqual(self.account.snapshot()['positions'],[])
        state=self.account.snapshot()
        self.assertEqual(len(state['positions']),1)
        position=state['positions'][0]
        self.assertEqual(position['shares'],300)
        self.assertEqual(position['plan']['budget_factor'],1.)
        self.assertEqual(position['plan']['market_policy'],'a-paper-fixed-budget-v1')
        self.assertEqual(state['candidate_snapshot']['market_policy'],'hs300-ma20-budget-v1')
        self.assertLessEqual(position['shares']*position['entry_price']+position['entry_fee'],20000.)

    def test_live_blocks_banks_and_insurers_in_old_and_renewed_candidates(self):
        for code in ('000001','601825','601318','601628','601319'):
            with self.subTest(code=code):
                old=radar(code=code)
                self.assertTrue(P.approved_plans(old,'2026-11-06',clock(),historical_research=True))
                self.assertEqual(P.approved_plans(old,'2026-11-06',clock()),[])
                renewed=dict(old,strategy_candidates=[],renewed_candidates=old['strategy_candidates'])
                self.assertEqual(P.approved_plans(renewed,'2026-11-06',clock()),[])
        self.assertEqual(len(P.approved_plans(radar(),'2026-11-06',clock())),1)

    def test_live_blocks_old_star_plans_and_can_sell_existing_star_position(self):
        code='688820'
        old=radar(code=code)
        when=clock()
        self.assertEqual(P.approved_plans(old,'2026-11-06',when),[])
        renewed=dict(old,strategy_candidates=[],renewed_candidates=old['strategy_candidates'])
        self.assertEqual(P.approved_plans(renewed,'2026-11-06',when),[])

        historical=P.ASharePaperAccount(Path(self.tmp.name)/'legacy-star.sqlite3',source='historical')
        historical.set_enabled(True,now=when-1000)
        for second in (0,5):
            stamp=clock(second=second)
            historical.step(old,self.calendar,{code:observation(stamp,symbol=code,source='historical')},now=stamp)
        legacy=historical.snapshot()
        self.assertEqual(legacy['positions'][0]['code'],code)
        with self.account.transaction() as state:
            for key in ('enabled','positions','cash','fees','plans','plan_status','used_keys'):
                state[key]=legacy[key]
        self.account.recover(now=clock(second=7))
        self.assertEqual(self.account.snapshot()['plans'],[])
        self.assertEqual(self.account.snapshot()['positions'][0]['entry_exclusion'],'科创板')

        next_day=clock(day=10)
        source=radar('2026-11-09',code=code)
        requested=[]
        def fetch(codes):
            requested.extend(codes)
            return {code:observation(next_day,symbol=code,price=12.1)}
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:source,fetch=fetch,
                                   calendar=lambda _:self.calendar+['2026-11-10'])
        runner.tick(now=next_day)
        final=self.account.snapshot()
        self.assertEqual(requested,[code])
        self.assertEqual(final['plans'],[])
        self.assertEqual(final['positions'],[])
        self.assertEqual(final['trades'][0]['code'],code)

    def test_archive_preserves_budget_policy_for_next_day(self):
        self.account.set_enabled(True,now=clock(hour=16))
        source=[dict(radar('2026-11-09'),market_pass=False,market_policy='hs300-ma20-budget-v1')]
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:source[0],refresh=lambda:source[0])
        runner.tick(now=clock(hour=16))
        archived=self.account.snapshot()['candidate_snapshot']
        self.assertEqual(archived.get('market_policy'),'hs300-ma20-budget-v1')
        plans=P.approved_plans(archived,'2026-11-09',clock(day=10))
        self.assertEqual(plans[0]['budget_factor'],.5)

    def test_unfilled_plan_is_renewed_once_and_can_fill_after_new_quote(self):
        old=dict(radar(),market_policy=P.FIXED_BUDGET_POLICY)
        fresh=dict(radar('2026-11-09'),market_policy=P.FIXED_BUDGET_POLICY,strategy_candidates=[])
        extra=[(datetime(2026,10,1)+timedelta(days=i)).date().isoformat() for i in range(25)]
        days=extra+['2026-11-04','2026-11-05','2026-11-06','2026-11-09']
        rows=[dict(date=d,close=9.75+i*.02,low=9.3,high=10.5) for i,d in enumerate(days)]
        rows[-2]['close']=10.2
        rows[-1]['close']=10.21
        checks=lambda *_: rows
        renew=lambda s,r,when: P.renew_pullbacks(s,r,days,checks,when)
        self.account.set_enabled(True,now=clock(hour=16))
        with self.account.transaction() as s:s['candidate_snapshot']=old
        now=[clock(hour=16)]
        def fetch(codes):
            self.assertEqual(codes,['600519'])
            pack=observation(now[0],previous_close=10.21)
            pack['daily'][-1]['close']=10.21
            return {'600519':pack}
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:fresh,refresh=lambda:fresh,fetch=fetch,
                                   calendar=lambda _:days+['2026-11-10'],renew=renew)
        runner.tick(now=now[0])
        archive=self.account.snapshot()['candidate_snapshot']
        self.assertEqual(archive['strategy_candidates'],[])
        self.assertEqual(archive['renewed_candidates'][0]['original_signal_date'],'2026-11-06')
        now[0]=clock(day=10);runner.tick(now=now[0])
        self.assertEqual(self.account.snapshot()['positions'],[])
        now[0]=clock(day=10,second=5);runner.tick(now=now[0])
        state=self.account.snapshot()
        self.assertEqual(state['used_keys'],['2026-11-06:600519'])
        self.assertEqual(state['positions'][0]['plan']['revalidated_on'],'2026-11-09')
        self.assertEqual(state['positions'][0]['entry_price'],10)
        later=dict(fresh,signal_date='2026-11-10')
        self.assertEqual(P.renew_pullbacks(state,later,days+['2026-11-10'],checks,now[0]),[])

    def test_renewal_rejects_filled_plan_broken_stop_and_fresh_replacement(self):
        old=dict(radar(),market_policy=P.FIXED_BUDGET_POLICY)
        fresh=dict(radar('2026-11-09'),market_policy=P.FIXED_BUDGET_POLICY,strategy_candidates=[])
        days=[(datetime(2026,10,1)+timedelta(days=i)).date().isoformat() for i in range(25)]+self.calendar
        rows=[dict(date=d,close=9.75+i*.02,low=9.3,high=10.5) for i,d in enumerate(days)]
        rows[-2]['close']=10.2
        state=dict(candidate_snapshot=old,positions=[],used_keys=['2026-11-06:600519'],config=P.DEFAULTS)
        self.assertEqual(P.renew_pullbacks(state,fresh,days,lambda *_:rows,clock(hour=16)),[])
        state['used_keys']=[]
        rows[-1]['low']=9.
        self.assertEqual(P.renew_pullbacks(state,fresh,days,lambda *_:rows,clock(hour=16)),[])
        rows[-1]['low']=9.3
        self.assertEqual(P.renew_pullbacks(state,radar('2026-11-09'),days,lambda *_:rows,clock(hour=16)),[])
        state['config']=dict(P.DEFAULTS,per_stock_budget=900.)
        self.assertEqual(P.renew_pullbacks(state,fresh,days,lambda *_:rows,clock(hour=16)),[])
    def test_watch_pool_bad_market_and_not_ready_never_buy(self):
        self.account.set_enabled(True,now=clock())
        for kind in ['watch','market','ready']:
            r=radar()
            if kind=='watch':r['watch_pool']=r['strategy_candidates'];r['strategy_candidates']=[]
            elif kind=='market':r['market_pass']=False
            else:r['strategy_candidates'][0]['trade_plan']['plan_ready']=False
            self.step(plans=r);self.step(clock(second=5),plans=r)
        self.assertEqual(self.account.snapshot()['positions'],[])
    def test_stale_late_recorded_same_day_and_nonconsecutive_plan_rejected(self):
        self.account.set_enabled(True,now=clock())
        for r in [radar('2026-11-05'),radar('2026-11-09'),dict(radar(),generated_at='2026-11-09T09:00:00+08:00')]:
            self.step(plans=r);self.step(clock(second=5),plans=r)
        self.assertEqual(self.account.snapshot()['positions'],[])
    def test_outside_plan_and_filled_price_above_band_not_bought(self):
        self.account.set_enabled(True,now=clock())
        for price in [10.1,9.4,10]:
            self.step(data=observation(price=price));self.step(clock(second=5),data=observation(clock(second=5),price=price))
        self.assertEqual(self.account.snapshot()['positions'],[])

    def test_plan_reports_why_it_waits_through_subsequent_quotes(self):
        self.account.set_enabled(True,now=clock())
        for second, price, reason in [
            (0,10.1,'卖一未进入买入区间'),
            (5,10,'计入滑点后的买价超出计划或涨跌停限制'),
            (10,9.99,'已到价，等待后续新报价'),
            (15,9.99,'已模拟买入'),
        ]:
            now=clock(second=second)
            self.step(now,data=observation(now,price=price))
            s=self.account.snapshot(now=now)
            self.assertEqual(s.get('plan_status',{}).get('600519'),reason)
        self.assertEqual(len(s['positions']),1)

    def test_frozen_plan_outside_actual_limits_has_specific_status(self):
        self.account.set_enabled(True,now=clock())
        self.step(data=observation(price=10.1,lower_limit=10.05))
        s=self.account.snapshot()
        self.assertEqual(s['plan_status']['600519'],'当日涨跌停范围内无可执行买价')
        self.assertEqual(s['positions'],[])
    def test_t_plus_one_blocks_stop_or_profit_and_next_day_rechecks(self):
        self.buy();self.step(clock(second=10),data=observation(clock(second=10),price=8.9))
        s=self.account.snapshot();self.assertEqual(len(s['positions']),1);self.assertEqual(s['trades'],[])
        self.assertIn('T+1',s['note'])
        self.step(clock(day=10),data=observation(clock(day=10),price=11),plans={})
        self.assertEqual(len(self.account.snapshot()['positions']),1)
        self.step(clock(day=10,second=5),data=observation(clock(day=10,second=5),price=12.1),plans={})
        s=self.account.snapshot();self.assertEqual(s['positions'],[]);self.assertEqual(s['trades'][0]['reason'],'target')
    def test_stop_uses_current_bid_and_full_sell_taxes_without_short(self):
        bought=self.buy();self.account.set_enabled(False)
        self.step(clock(day=10),data=observation(clock(day=10),price=8.9),plans={})
        s=self.account.snapshot();t=s['trades'][0]
        self.assertEqual(t['exit_price'],8.88);self.assertGreater(t['exit_costs']['stamp'],0)
        self.assertEqual(t['entry_costs']['stamp'],0)
        self.assertAlmostEqual(t['net_pnl'],(8.88-10)*1900-t['fees'])
        self.assertAlmostEqual(s['equity'],100000+t['net_pnl'])
        self.assertFalse(s['enabled']);self.assertEqual(s['positions'],[])
    def test_sell_can_wait_several_days_and_uses_complete_ma10(self):
        self.buy();data=observation(clock(day=10),price=10.5)
        data['daily'][-1]['close']=9.7;data['quote']['previous_close']=9.7
        self.step(clock(day=10),data=data,plans={})
        self.assertEqual(self.account.snapshot()['trades'][0]['reason'],'ma10_exit')
    def test_limits_missing_quotes_stale_lunch_st_and_foreign_codes_no_fill(self):
        self.account.set_enabled(True,now=clock())
        bad=[dict(quote_at=clock()-31000),dict(quote_at=clock()+1000),dict(source='OKX'),dict(name='*ST测试'),dict(ask=0),dict(volume=0),dict(upper_limit=9.99)]
        for change in bad:
            self.step(data=observation(**change));self.step(clock(second=5),data=observation(clock(second=5),**change))
        self.step(clock(hour=12));self.assertEqual(self.account.snapshot()['positions'],[])
        for code in ['510300','920001','689001','900001']:
            with self.assertRaises(ValueError):P.stock_code(code)
    def test_limit_down_does_not_forge_exit(self):
        self.buy();data=observation(clock(day=10),price=9,lower_limit=9,bid=0)
        self.step(clock(day=10),data=data,plans={});self.assertEqual(len(self.account.snapshot()['positions']),1)
    def test_adjustment_mismatch_preserves_old_valuation_and_blocks_fills(self):
        before=self.buy();data=observation(clock(day=10),price=8,previous_close=8)
        self.step(clock(day=10),data=data,plans={})
        s=self.account.snapshot(now=clock(day=10));self.assertEqual(s['positions'][0]['last_price'],before['positions'][0]['last_price'])
        self.assertFalse(s['valuation_fresh']);self.assertIn('除权',s['error'])
    def test_pause_and_restart_clear_pending_keep_plan_and_history(self):
        self.buy();self.account.recover(now=clock(second=6));s=self.account.snapshot()
        self.assertEqual(len(s['positions']),1);self.assertEqual(s['positions'][0]['signal_date'],'2026-11-06')
        self.account.set_enabled(False);self.assertEqual(self.account.snapshot()['pending'],{})
    def test_same_plan_not_rebought_after_exit(self):
        self.buy();self.step(clock(day=10),data=observation(clock(day=10),price=12.1))
        self.step(clock(day=10,second=5),data=observation(clock(day=10,second=5)))
        self.assertEqual(self.account.snapshot()['positions'],[])
    def test_star_board_minimum_200_shares_and_config_only_flat_paused(self):
        self.assertEqual(P.minimum_shares('688001'),200)
        self.account.configure(dict(P.DEFAULTS,per_stock_budget=1000))
        self.account.set_enabled(True,now=clock())
        with self.assertRaises(ValueError):self.account.configure(P.DEFAULTS)
        for bad in [dict(max_positions=1.5),dict(per_stock_budget=-1),dict(commission_rate=float('nan')),dict(capital=1)]:
            with self.assertRaises(ValueError):P.normalize_config(dict(P.DEFAULTS,**bad))
    def test_overnight_plan_archive_survives_next_morning_file_rewrite(self):
        current=[clock(hour=16)]
        self.account.set_enabled(True,now=current[0])
        source=[radar('2026-11-09')]
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:source[0],refresh=lambda:source[0],
            fetch=lambda symbols:{c:observation(current[0],symbol=c) for c in symbols},calendar=lambda today:['2026-11-06','2026-11-09','2026-11-10'])
        runner.tick(now=current[0])
        source[0]=dict(radar('2026-11-09'),generated_at='2026-11-10T09:00:00+08:00')
        current[0]=clock(day=10);runner.tick(now=current[0])
        current[0]=clock(day=10,second=5);runner.tick(now=current[0])
        p=self.account.snapshot()['positions'][0]
        self.assertEqual(p['signal_date'],'2026-11-09');self.assertEqual(p['plan']['generated_at'],'2026-11-09T16:00:00+08:00')

    def test_unknown_trading_calendar_does_not_sell_even_after_calendar_date_changes(self):
        self.buy();self.step(clock(day=10),data=observation(clock(day=10),price=8.9),plans={},calendar=[])
        self.assertEqual(len(self.account.snapshot()['positions']),1)

    def test_real_runner_checks_quote_against_time_after_network_fetch(self):
        self.account.set_enabled(True,now=clock())
        runner=P.ASharePaperRunner(self.account,load_radar=radar,fetch=lambda symbols:{'600519':observation(clock(second=5))},calendar=lambda today:self.calendar)
        with patch.object(P,'milliseconds',side_effect=[clock(),clock(second=5)]):runner.tick()
        self.assertIn('600519',self.account.snapshot()['pending'])

    def test_runner_no_fetch_while_paused_and_nightly_scan_once(self):
        calls=[]
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:{},refresh=lambda:calls.append('scan') or radar('2026-11-09'),fetch=lambda symbols:{},calendar=lambda today:self.calendar)
        runner.tick(now=clock(hour=16));self.assertEqual(calls,[])
        self.account.set_enabled(True,now=clock(hour=16));runner.tick(now=clock(hour=16));runner.tick(now=clock(hour=17))
        self.assertEqual(calls,['scan'])

    def test_daily_archive_survives_the_next_signal_date_and_is_exportable(self):
        current=[radar('2026-11-09')]
        current[0]['watch_pool']=[dict(code='600007',name='观察股')]
        self.account.set_enabled(True,now=clock(hour=16))
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:current[0],refresh=lambda:current[0])
        runner.tick(now=clock(hour=16))
        runner.tick(now=clock(hour=17))
        current[0]=radar('2026-11-10')
        runner.tick(now=clock(day=10,hour=16))
        old=runner.snapshot(include_all_trades=True)['candidate_archives']
        self.assertEqual([r['signal_date'] for r in old],['2026-11-09','2026-11-10'])
        self.assertEqual(old[0]['watch_pool'][0]['code'],'600007')
        self.assertEqual(runner.snapshot()['candidate_snapshot']['signal_date'],'2026-11-10')

    def test_new_revision_regenerates_same_day_old_archive_once_without_reset(self):
        self.account.set_enabled(True,now=clock(hour=16))
        with self.account.transaction() as s:
            s.update(scan_attempt_day='2026-11-09',candidate_snapshot=radar('2026-11-09'),plan_date='2026-11-09')
        calls=[]
        r=dict(radar('2026-11-09'),entry_revision=P.C.ENTRY_REVISION,continuation_market_pass=True)
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:radar('2026-11-09'),refresh=lambda:calls.append(1) or r)
        runner.tick(now=clock(hour=16));runner.tick(now=clock(hour=17))
        s=self.account.snapshot()
        self.assertEqual(calls,[1]);self.assertEqual(s['candidate_snapshot']['entry_revision'],P.C.ENTRY_REVISION)
        self.assertEqual(s['cash'],100000);self.assertTrue(s['enabled']);self.assertEqual(s['trades'],[])

    def test_nightly_scan_requires_configured_full_market_scope(self):
        self.account.set_enabled(True,now=clock(hour=16))
        old=radar('2026-11-09')
        fresh=dict(old,universe_scope=P.FULL_MARKET_SCOPE)
        runner=P.ASharePaperRunner(self.account,load_radar=lambda:old,refresh=lambda:fresh,
                                  scan_scope=P.FULL_MARKET_SCOPE)
        runner.tick(now=clock(hour=16))
        stored=runner.snapshot()
        self.assertEqual(stored['candidate_snapshot']['universe_scope'],P.FULL_MARKET_SCOPE)
        self.assertEqual(stored['configured_scan_scope'],P.FULL_MARKET_SCOPE)


if __name__=='__main__':unittest.main()
