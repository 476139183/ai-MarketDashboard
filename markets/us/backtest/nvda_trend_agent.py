"""Point-in-time daily trend assessment for NVDA perpetual research."""
import argparse
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from zoneinfo import ZoneInfo

from crypto_ema_replay import STEP, download, ema, strategy_signals
from nvda_pullback_replay import HOUR, entry_indicators
from nvda_trend_hold_replay import daily_reversal_votes

DAY = 24*HOUR
STRATEGY_BY_PHASE = {
    'up': 'trend_pullback_long',
    'down': 'trend_rejection_short',
    'rebound': 'rebound_watch',
    'observe': 'wait',
}


@dataclass(frozen=True)
class TrendAssessment:
    available_at: int
    phase: str
    close: float
    ema21: float
    ema21_slope_pct: float
    rsi: float
    kdj: tuple[float,float,float]
    macd_histogram: float
    bullish_votes: tuple[bool,bool,bool]
    bearish_votes: tuple[bool,bool,bool]

    def entry_extension_pct(self, side, price):
        return side*(price/self.ema21-1)*100


class TrendJudgmentAgent:
    """Use completed UTC daily candles, with no access to execution or positions."""

    def __init__(self, daily):
        if len(daily)<35 or any(b['t']-a['t']!=DAY for a,b in zip(daily,daily[1:])):
            raise ValueError('Trend assessment needs 35 or more contiguous daily candles')
        values=ema([row['c'] for row in daily],21)
        indicators=entry_indicators(daily)
        self._times=[]
        self._states=[]
        for i in range(34,len(daily)):
            row=daily[i]
            current,prior,older=indicators[i],indicators[i-1],indicators[i-2]
            bullish=daily_reversal_votes(current,prior,older,1)
            bearish=daily_reversal_votes(current,prior,older,-1)
            slope=100*(values[i]/values[i-3]-1)
            if row['c']>values[i] and slope>0:
                phase='up'
            elif row['c']<values[i] and (bullish[2] or all(bullish[:2])):
                phase='rebound'
            elif row['c']<values[i] and slope<0:
                phase='down'
            else:
                phase='observe'
            stamp=row['t']+DAY
            self._times.append(stamp)
            self._states.append(TrendAssessment(stamp,phase,row['c'],values[i],slope,current['rsi'],
                (current['k'],current['d'],current['j']),current['macd'],bullish,bearish))

    def at(self, stamp):
        index=bisect_right(self._times,stamp)-1
        if index<0:
            raise ValueError('No completed daily trend at requested timestamp')
        return self._states[index]


def trend_agent_entries(entries, fast_open, agent, slippage_rate, *, directional=False, max_long_extension_pct=None):
    """Apply daily direction and entry price checks after the asymmetric entry rules."""
    accepted={}
    for stamp,side in entries.items():
        verdict=agent.at(stamp)
        if directional and verdict.phase!=('up' if side==1 else 'down'):
            continue
        if side==1:
            fill=fast_open[stamp]*(1+slippage_rate)
            if (max_long_extension_pct is not None
                    and verdict.entry_extension_pct(side,fill)>max_long_extension_pct):
                continue
        accepted[stamp]=side
    return accepted


def filter_research_entries(entries, agent, *, short_only=False, confirm_long_momentum=False,
                            require_daily_up_for_longs=False):
    accepted={}
    for stamp,side in entries.items():
        if side==-1:
            accepted[stamp]=side
        elif not short_only:
            if require_daily_up_for_longs and agent.at(stamp).phase != 'up':
                continue
            if confirm_long_momentum:
                current=agent.at(stamp)
                previous=agent.at(current.available_at-DAY)
                if current.macd_histogram<=previous.macd_histogram:
                    continue
            accepted[stamp]=side
    return accepted


def four_hour_macd(rows):
    closes=[row['c'] for row in rows]
    dif=[a-b for a,b in zip(ema(closes,12),ema(closes,26))]
    dea=ema(dif,9)
    active_cross=None
    for i in range(1,len(rows)):
        if dif[i]<=dea[i]:
            active_cross=None
        elif dif[i-1]<=dea[i-1] and dif[i]<0 and dea[i]<0:
            active_cross=rows[i]['t']+STEP
    return dict(dif=dif[-1],dea=dea[-1],active_underwater_cross_at=active_cross)


def daily_rebound_exit_signals(rows):
    oscillator=entry_indicators(rows)
    return {row['t']+DAY:(-1,) for i,row in enumerate(rows) if i>=34
            and row['c']>rows[i-1]['h'] and oscillator[i]['macd']>oscillator[i-1]['macd']}


def nvda_weak_short_protection(entries, four_hour_rows, agent):
    """Build replay options for the NVDA weak-trend short exit candidate."""
    allowed_entries = set()
    for stamp, side in entries.items():
        if side != -1:
            continue
        daily = agent.at(stamp)
        if daily.phase != 'up' and daily.ema21_slope_pct >= -1:
            allowed_entries.add(stamp)
    confirmed_closes = {row['t'] + STEP: row['c'] for row in four_hour_rows}
    return dict(
        closed_trail={'NVDA': (confirmed_closes, .015, .02)},
        closed_trail_entry_times={'NVDA': allowed_entries},
        closed_trail_reentry_pause=DAY,
    )


def workflow_route(phase, four_hour_side, *, rebound_warning=False):
    if phase=='down' and rebound_warning:
        return 'rebound_watch'
    if phase=='up' and four_hour_side!=1:
        return 'wait'
    if phase=='down' and four_hour_side!=-1:
        return 'wait'
    return STRATEGY_BY_PHASE[phase]


def research_management_minutes(assessment, four_hour_side):
    aligned=(assessment.phase,four_hour_side) in (('up',1),('down',-1))
    if aligned and four_hour_side*assessment.ema21_slope_pct>=.5:
        return 240
    return 60


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of',help='ISO 8601 timestamp with an offset. Defaults to current time.')
    args=parser.parse_args()
    try:
        as_of=datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
    except ValueError as exc:
        parser.error(str(exc))
    if as_of.tzinfo is None or as_of>datetime.now(timezone.utc):
        parser.error('As-of must have an offset and cannot be in the future')
    stamp=int(as_of.timestamp()*1000)
    day_end=stamp//DAY*DAY
    four_hour_end=stamp//STEP*STEP
    daily,daily_source=download('NVDA','1Dutc',DAY,day_end-80*DAY,day_end)
    slow,slow_source=download('NVDA','4H',STEP,four_hour_end-120*STEP,four_hour_end)
    assessment=TrendJudgmentAgent(daily).at(stamp)
    four_hour_side=strategy_signals(slow,four_hour_end,four_hour_end+STEP)[four_hour_end]
    macd=four_hour_macd(slow)
    warning=macd['active_underwater_cross_at'] is not None
    tz=ZoneInfo('Asia/Shanghai')
    beijing=lambda t:datetime.fromtimestamp(t/1000,tz).isoformat()
    print(json.dumps(dict(
        product='OKX NVDA-USDT-SWAP', as_of=beijing(stamp),
        daily_close_at=beijing(assessment.available_at), daily=asdict(assessment),
        four_hour_close_at=beijing(four_hour_end), four_hour_close=slow[-1]['c'],
        four_hour_side=four_hour_side, four_hour_macd=macd,
        workflow_route=workflow_route(assessment.phase,four_hour_side,rebound_warning=warning),
        research_management_minutes=research_management_minutes(assessment,four_hour_side),
        sources=[daily_source,slow_source],
    ),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
