import unittest
from unittest.mock import patch

from crypto_ema_replay import Rules
from crypto_replay_engine import SMALL, STEP, simulate
from nvda_trend_hold_replay import (
    DAY, HOUR, daily_ema_obstacle, daily_reversal_votes, entry_context, hourly_loss_levels,
    structure_breaks, structure_risk_bands, trend_entry_variants,
)


def bar(stamp, close=100, *, high=101, low=99):
    return dict(t=stamp, o=100, h=high, l=low, c=close)


class NvdaTrendHoldTests(unittest.TestCase):
    def test_rebound_blocks_short_until_a_closed_four_hour_breakdown(self):
        daily=[bar(i*DAY,110 if i<2 else 90,high=111,low=89) for i in range(4)]
        slow=[bar(i*STEP) for i in range(25)]
        slow[18]=bar(18*STEP,97,low=97)
        before,after=18*STEP+SMALL,19*STEP
        indicators=[dict(k=40,d=40,j=40,rsi=40,macd=i) for i in range(4)]
        with patch('nvda_trend_hold_replay.entry_indicators',return_value=indicators):
            result=trend_entry_variants({before:-1,after:-1},daily,slow)
        self.assertEqual(result['short_rebound_veto'],{after:-1})
        self.assertEqual(result['daily_ema21'],{before:-1,after:-1})

    def test_daily_reversal_votes_require_momentum_to_persist(self):
        now=dict(k=43,d=35,j=59,rsi=46,macd=-.11)
        previous=dict(k=39,d=34,j=49,rsi=42,macd=-.14)
        older=dict(k=29,d=31,j=25,rsi=40,macd=-.20)
        self.assertEqual(daily_reversal_votes(now,previous,older,1),(True,True,True))
        self.assertEqual(daily_reversal_votes(now,previous,older,-1),(False,False,False))
        older['rsi']=45
        self.assertEqual(daily_reversal_votes(now,previous,older,1),(True,False,True))

    def test_long_filter_preserves_shorts_and_waits_for_the_breakout_close(self):
        daily=[bar(i*DAY,110 if i<2 else 90,high=111,low=89) for i in range(4)]
        slow=[bar(i*STEP) for i in range(25)]
        slow[18]=bar(18*STEP,105,high=106)
        before=18*STEP+SMALL
        confirmed=19*STEP
        entries={before:1,confirmed:1,confirmed+SMALL:-1}
        result=trend_entry_variants(entries,daily,slow)
        self.assertEqual(result['daily_ema21'],{confirmed+SMALL:-1})
        self.assertEqual(result['daily_ema21_or_4h_breakout'],{confirmed:1,confirmed+SMALL:-1})

    def test_structure_risk_cap_uses_only_completed_bars_and_limits_both_sides(self):
        rows=[bar(i*STEP,high=105,low=95) for i in range(11)]
        rows[-1]=bar(10*STEP,high=150,low=60)
        long,short=10*STEP,10*STEP+SMALL
        bands=structure_risk_bands(rows,{long:1,short:-1},{long:(99.5,100.5),short:(99.5,100.5)})
        self.assertEqual(bands,{long:(99.5,100),short:(100,100.5)})

    def test_profit_trail_only_acts_on_completed_closes_and_mirrors_short(self):
        for side in (1,-1):
            with self.subTest(side=side):
                rows=[bar(i*SMALL,high=114,low=86) for i in range(8)]
                signals={'NVDA':{0:side}}
                closes={2*SMALL:100+side*9,4*SMALL:100+side*5,6*SMALL:100+side*2}
                result=simulate({'NVDA':rows},signals,0,8*SMALL,
                                rules=Rules(stop_pct=None,target_pct=None),
                                closed_trail={'NVDA':(closes,.08,.06)})
                trade=result['trades'][0]
                self.assertEqual((trade['exit_at'],trade['exit_reason']),(6*SMALL,'closed_trail'))

    def test_hourly_loss_filter_requires_both_loss_and_confirmed_midline_break(self):
        rows = [bar(i*SMALL, low=96) for i in range(8)]
        signals = {'NVDA':{0:1}}
        confirmations = {'NVDA':{2*SMALL:(99,100),3*SMALL:(97,96),4*SMALL:(97,100)}}
        result = simulate({'NVDA':rows},signals,0,8*SMALL,
                          rules=Rules(stop_pct=None,target_pct=None),
                          confirmed_loss_exits=confirmations,confirmed_loss_pct=.02)
        self.assertEqual((result['trades'][0]['exit_at'],result['trades'][0]['exit_reason']),
                         (4*SMALL,'hourly_loss_break'))
        hours=[bar(i*HOUR) for i in range(20)]
        hours[19]=bar(19*HOUR,80,low=79)
        self.assertEqual(hourly_loss_levels(hours,19*HOUR,21*HOUR),{20*HOUR:(80,99)})

    def test_daily_ema_is_directional_and_only_visible_after_close(self):
        self.assertTrue(daily_ema_obstacle(1,99.5,100))
        self.assertFalse(daily_ema_obstacle(1,100.5,100))
        self.assertTrue(daily_ema_obstacle(-1,100.5,100))
        self.assertFalse(daily_ema_obstacle(-1,101.5,100))
        slow = [bar(i*STEP,100+i) for i in range(40)]
        daily = [bar(i*DAY,100+i) for i in range(30)]
        levels,macd = entry_context(slow,daily)
        changed_levels,changed_macd = entry_context(slow[:-1],daily[:-1])
        self.assertNotIn(0,levels)
        self.assertEqual({t:levels[t] for t in changed_levels},changed_levels)
        self.assertEqual({t:macd[t] for t in changed_macd},changed_macd)

    def test_prior_channel_ignores_current_wick_and_waits_for_close(self):
        rows = [bar(i*STEP) for i in range(23)]
        rows[20] = bar(20*STEP, low=98)
        rows[21] = bar(21*STEP, 97, low=97)
        rows[22] = bar(22*STEP, 103, high=103)
        breaks = structure_breaks(rows,STEP,channel=True)
        self.assertEqual(breaks[21*STEP],())
        self.assertEqual(breaks[22*STEP],(1,))
        self.assertEqual(breaks[23*STEP],(-1,))

    def test_channel_lookback_changes_only_prior_comparison_bars(self):
        rows = [bar(i*STEP) for i in range(21)]
        rows[11] = bar(11*STEP, low=95)
        rows[20] = bar(20*STEP, 97, low=96)
        self.assertEqual(structure_breaks(rows,STEP,channel=True,lookback=8)[21*STEP],(1,))
        self.assertEqual(structure_breaks(rows,STEP,channel=True,lookback=12)[21*STEP],())

    def test_structure_hold_ignores_entry_trend_flip_and_exits_at_break_open(self):
        rows = [bar(i*SMALL) for i in range(6)]
        rows[2] = bar(2*SMALL, 95, low=95)
        signals = {'NVDA':{0:1,2*SMALL:-1,4*SMALL:-1}}
        exits = {'NVDA':{0:(),2*SMALL:(),4*SMALL:(1,)}}
        result = simulate({'NVDA':rows},signals,0,6*SMALL,window=2*SMALL,
                          holding_exits=exits,rules=Rules(stop_pct=None,target_pct=None))
        trade = result['trades'][0]
        self.assertEqual((trade['entry_at'],trade['exit_at'],trade['exit_reason']),
                         (SMALL,4*SMALL,'structure_break'))
