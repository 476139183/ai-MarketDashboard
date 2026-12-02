"""Replay the selected NVDA perpetual strategy on prepared historical data."""

from dataclasses import replace

from crypto_ema_replay import Rules, strategy_signals
from crypto_replay_engine import SMALL, STEP, simulate
from nvda_partial_exit_replay import replay_partial_exit
from nvda_pullback_replay import HOUR, SYMBOL, fast_reclaim_signals
from nvda_trend_agent import (
    TrendJudgmentAgent,
    daily_rebound_exit_signals,
    filter_research_entries,
    nvda_weak_short_protection,
    research_management_minutes,
    trend_agent_entries,
)
from nvda_trend_hold_replay import hourly_loss_levels, structure_breaks, trend_entry_variants


def replay_nvda_optimized(fast, slow, hourly, daily, halves, spec, funding, marks, start, end, *, rules=None):
    """Replay the NVDA candidate from five-minute bars and warmed-up higher timeframes.

    Supply confirmed OHLCV rows and funding and mark data for the replay window.
    This entry point only evaluates historical data.
    """
    rules = replace(rules or Rules(), stop_pct=None, target_pct=None)
    sample = [row for row in fast if start <= row['t'] < end]
    fast_by_time = {row['t']: row for row in sample}
    agent = TrendJudgmentAgent(daily)
    trends = strategy_signals(slow, start // STEP * STEP - STEP, end)
    directions, setups, bands = fast_reclaim_signals(sample, halves, trends, end, volume=True)

    structure = structure_breaks(slow, STEP, channel=True)
    trends_5m = {t: trends[t // STEP * STEP] for t in fast_by_time}
    exits = {t: structure[t // STEP * STEP] for t in fast_by_time}
    valid = {t: side for t, side in directions.items() if side not in exits[t]}
    entries = trend_entry_variants(valid, daily, slow)['strict_long_and_short_veto']
    entries = trend_agent_entries(
        entries, {t: row['o'] for t, row in fast_by_time.items()}, agent, rules.slippage_rate,
        max_long_extension_pct=3,
    )
    entries = filter_research_entries(
        entries, agent, confirm_long_momentum=True, require_daily_up_for_longs=True,
    )
    long_risk = {t: {'stop_pct': .03} for t, side in entries.items() if side == 1}
    window_funding = {t: rate for t, rate in funding.items() if start <= t < end}
    base = simulate(
        {SYMBOL: sample}, {SYMBOL: trends_5m}, start, end, rules=rules, window=SMALL,
        specs={SYMBOL: spec}, funding={SYMBOL: window_funding}, marks={SYMBOL: marks},
        entry_signals={SYMBOL: entries}, entry_setup_times={SYMBOL: setups},
        confirmed_entry_bands={SYMBOL: bands}, holding_exits={SYMBOL: exits},
        risk_schedule={SYMBOL: long_risk},
        confirmed_profit_exits={SYMBOL: daily_rebound_exit_signals(daily)},
        **nvda_weak_short_protection(entries, slow, agent),
    )
    hourly_levels = hourly_loss_levels(hourly, start - HOUR, end)
    four_hour_levels = {
        row['t'] + STEP: (row['c'], sum(bar['c'] for bar in slow[i - 19:i + 1]) / 20)
        for i, row in enumerate(slow) if i >= 19
    }
    steady = {}
    for t in range(start // HOUR * HOUR, end, HOUR):
        previous_close = t - SMALL
        side = trends[previous_close // STEP * STEP]
        if research_management_minutes(agent.at(previous_close), side) == 240:
            steady[t] = side
    marks_by_time = {row['t']: row for row in marks}
    return replay_partial_exit(
        base, fast_by_time, slow, hourly_levels, window_funding, marks_by_time,
        rules, spec, mode='split_entry_trend_midline', recovery_minutes=30,
        four_hour_levels=four_hour_levels, trend_sides=steady, require_profitable_second_leg=True,
    )
