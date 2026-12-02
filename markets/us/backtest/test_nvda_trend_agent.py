import unittest
from types import SimpleNamespace

from nvda_trend_agent import (
    DAY, STEP, TrendJudgmentAgent, filter_research_entries, four_hour_macd, nvda_weak_short_protection,
    research_management_minutes,
    trend_agent_entries, workflow_route,
)


def bar(t,c):
    return dict(t=t,o=c,h=c+1,l=c-1,c=c)


class TrendJudgmentTests(unittest.TestCase):
    def test_research_candidate_uses_daily_confirmation_and_weak_short_protection(self):
        states = {
            1: ('up', .3), 2: ('observe', -.2), 3: ('down', -1),
            4: ('rebound', -1.1), 5: ('up', .2),
        }
        agent = SimpleNamespace(at=lambda stamp: SimpleNamespace(
            phase=states[stamp][0], ema21_slope_pct=states[stamp][1]))
        entries = {1: 1, 2: 1, 3: -1, 4: -1, 5: -1}
        eligible = filter_research_entries(entries, agent, require_daily_up_for_longs=True)
        self.assertEqual(eligible, {1: 1, 3: -1, 4: -1, 5: -1})
        protection = nvda_weak_short_protection(eligible, [bar(0, 100)], agent)
        self.assertEqual(protection['closed_trail_entry_times'], {'NVDA': {3}})
        self.assertEqual(protection['closed_trail'], {'NVDA': ({STEP: 100}, .015, .02)})
        self.assertEqual(protection['closed_trail_reentry_pause'], DAY)

    def test_long_momentum_uses_previous_closed_daily_value_and_keeps_shorts(self):
        class Agent:
            def at(self, stamp):
                n=stamp//DAY
                return SimpleNamespace(available_at=n*DAY,macd_histogram={1:1,2:2,3:1}[n])

        entries={2*DAY:1,3*DAY:1,3*DAY+1:-1}
        self.assertEqual(filter_research_entries(entries,Agent(),confirm_long_momentum=True),
                         {2*DAY:1,3*DAY+1:-1})
        self.assertEqual(filter_research_entries(entries,Agent(),short_only=True),{3*DAY+1:-1})

    def test_slower_management_requires_aligned_daily_and_four_hour_strength(self):
        cases=(('up',1,.5,240),('down',-1,-.5,240),('down',-1,-.13,60),
               ('up',-1,1.2,60),('rebound',-1,-1.2,60))
        for phase,side,slope,want in cases:
            with self.subTest(phase=phase,side=side,slope=slope):
                self.assertEqual(research_management_minutes(
                    SimpleNamespace(phase=phase,ema21_slope_pct=slope),side),want)

    def test_each_daily_phase_routes_to_the_corresponding_strategy(self):
        self.assertEqual(workflow_route('up',1),'trend_pullback_long')
        self.assertEqual(workflow_route('down',-1),'trend_rejection_short')
        self.assertEqual(workflow_route('down',-1,rebound_warning=True),'rebound_watch')
        self.assertEqual(workflow_route('up',-1),'wait')
        self.assertEqual(workflow_route('down',1),'wait')
        self.assertEqual(workflow_route('rebound',1),'rebound_watch')
        self.assertEqual(workflow_route('rebound',-1),'rebound_watch')
        self.assertEqual(workflow_route('observe',1),'wait')

    def test_four_hour_rebound_warning_clears_when_dif_falls_below_dea(self):
        prices=[200-i for i in range(100)]+[103]
        rows=[bar(i*STEP,p) for i,p in enumerate(prices)]
        self.assertEqual(four_hour_macd(rows)['active_underwater_cross_at'],101*STEP)
        self.assertIsNone(four_hour_macd(rows+[bar(101*STEP,88)])['active_underwater_cross_at'])

    def test_current_daily_candle_cannot_change_a_previous_assessment(self):
        rows=[bar(i*DAY,100+i) for i in range(48)]
        updated=rows[:-1]+[bar(47*DAY,80)]
        agent=TrendJudgmentAgent(rows)
        changed=TrendJudgmentAgent(updated)
        self.assertEqual(agent.at(48*DAY-1),changed.at(48*DAY-1))
        self.assertEqual(agent.at(48*DAY-1).phase,'up')
        self.assertNotEqual(agent.at(48*DAY),changed.at(48*DAY))

    def test_extension_uses_filled_price_and_leaves_short_rules_in_place(self):
        agent=TrendJudgmentAgent([bar(i*DAY,100+i/5) for i in range(45)])
        t=45*DAY
        level=agent.at(t).ema21
        entries={t:1,t+1:-1}
        accepted=trend_agent_entries(entries,{t:level*1.0299},agent,.0005,max_long_extension_pct=3)
        self.assertEqual(accepted,{t+1:-1})
