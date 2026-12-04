"""A股分型信号与回踩计划；只使用调用方传入的已完成日线。"""
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR,ROUND_HALF_UP
from math import isfinite
from daily_strategy import entry_signal
from trade_plan import build_trade_plan

VERSION='a-setups-v2'
PLAN_REVISION='a-pullback-wait-v1'
EXECUTION_PLAN_REVISION='a-pullback-reachable-v1'
MARKET_BUDGET_POLICY='hs300-ma20-budget-v1'
FIXED_BUDGET_POLICY='a-paper-fixed-budget-v1'
WEAK_MARKET_BUDGET_FACTOR=.5
SELECTION_PRICE_CEILING = 60
LABELS={'ma20_reclaim':'重返MA20确认','trend_pullback':'持续趋势回踩','volume_breakout':'放量突破确认'}
PRIORITY=('trend_pullback','ma20_reclaim','volume_breakout')


# 中证银行（399986）与中证全指保险行业（932136）成分，2026-12-03 核对。
BANK_CODES = frozenset((
    '000001', '001227', '002142', '002807', '002839', '002936', '002948', '002958', '002966',
    '600000', '600015', '600016', '600036', '600908', '600919', '600926', '600928',
    '601009', '601077', '601128', '601166', '601169', '601187', '601229', '601288', '601328',
    '601398', '601528', '601577', '601658', '601665', '601818', '601825', '601838', '601860',
    '601916', '601939', '601963', '601988', '601997', '601998', '603323',
))
INSURER_CODES = frozenset(('601318', '601319', '601336', '601601', '601628'))


def paper_entry_exclusion(code, name=''):
    if code.startswith(('688', '689')):
        return '科创板'
    if code in BANK_CODES or '银行' in (name or '') or '农商行' in (name or ''):
        return '银行'
    if code in INSURER_CODES or '保险' in (name or ''):
        return '保险'
    return None


def ma(values,n):return sum(values[-n:])/n


def cent(value,up=False):
    return float(Decimal(str(value)).quantize(Decimal('.01'),rounding=ROUND_CEILING if up else ROUND_FLOOR))


def valid_bars(rows):
    if len(rows)<25:return False
    try:
        if any(a['date']>=b['date'] for a,b in zip(rows,rows[1:])):return False
        for r in rows:
            o,h,l,c,v=(float(r[k]) for k in ('open','high','low','close','volume'))
            if not all(isfinite(x) for x in (o,h,l,c,v)) or v<=0 or l<=0 or not l<=min(o,c)<=max(o,c)<=h:return False
    except (KeyError,TypeError,ValueError):return False
    return True


def build_setup_plan(rows,rule):
    if rule not in LABELS:raise ValueError('未知A股分型')
    if not valid_bars(rows):return None
    base=build_trade_plan(rows);closes=[float(r['close']) for r in rows]
    pivot=ma(closes,20) if rule=='ma20_reclaim' else ma(closes,10) if rule=='trend_pullback' else max(float(r['high']) for r in rows[-21:-1])
    atr=sum(max(float(b['high'])-float(b['low']),abs(float(b['high'])-float(a['close'])),abs(float(b['low'])-float(a['close']))) for a,b in zip(rows[-15:-1],rows[-14:]))/14
    lower,upper=cent(pivot*.995,True),cent(pivot*1.005)
    stop=cent(pivot-1.5*atr);target=pivot+3*atr
    resistance=max(float(r['high']) for r in rows[-61:-1])
    if resistance>upper:target=min(target,resistance)
    target=cent(target);risk=upper-stop
    rr=(target-upper)/risk if risk>0 else 0
    issues=[]
    if atr<=0 or not 0<stop<lower<=upper<target:issues.append('止损、买入区间与目标结构无效')
    if upper-lower<.009999:issues.append('整分区间不足一档滑点空间')
    if rr<1.5:issues.append('区间上沿至目标的毛盈亏比不足1.5')
    distant=closes[-1]>pivot*1.05
    warnings=['昨日收盘距离回踩中心超过5%，等待回踩；区间外不买入'] if distant else []
    base.update(strategy_version=VERSION,strategy_rule=rule,strategy_label=LABELS[rule],plan_ready=not issues,
                plan_revision=PLAN_REVISION,warnings=warnings,
                pivot=round(pivot,4),atr14=round(atr,4),risk_reward=round(rr,4),rejection_reasons=issues,
                chase_risk=distant,
                summary='；'.join(issues) if issues else LABELS[rule]+'：次日仅在回踩区间内观察买入'+('；'+warnings[0] if warnings else ''))
    base['sniper']=dict(ideal_buy=upper,secondary_buy=lower,stop_loss=stop,take_profit=target,
        note=LABELS[rule]+'独立回踩区间；整分报价；1.5ATR保护与上方空间检查')
    base['checklist']=[dict(item='分型确认',detail=LABELS[rule]+'量价条件已满足',status='满足'),
        dict(item='买入区间',detail=f'{lower:.2f}～{upper:.2f}；仅下一交易日有效',status='满足' if upper-lower>=.009999 else '不满足'),
        dict(item='入场纪律',detail=f'昨日收盘距回踩中心 {(closes[-1]/pivot-1)*100:+.2f}%；次日报价及含滑点成交价均须在买入区间内',status='等待回踩' if distant else '满足'),
        dict(item='结构空间',detail=f'止损{stop:.2f}；目标{target:.2f}；毛盈亏比{rr:.2f}',status='满足' if rr>=1.5 and stop>0 else '不满足')]
    return base


def evaluate_setups(rows):
    if not valid_bars(rows):return []
    closes=[float(r['close']) for r in rows];last=rows[-1]
    ma5,ma10,ma20=(ma(closes,n) for n in (5,10,20))
    rising=ma20>ma(closes[:-5],20)
    mean_volume=sum(float(r['volume']) for r in rows[-21:-1])/20
    strength=float(last['high'])>float(last['low']) and (float(last['close'])-float(last['low']))/(float(last['high'])-float(last['low']))>=.6
    volume=float(last['volume'])
    touch=False
    for i in range(len(rows)-6,len(rows)-1):
        if float(rows[i]['low'])<=ma(closes[:i+1],10)*1.01:touch=True
    matched={
        'ma20_reclaim':entry_signal(rows,'trend') and rising and strength and volume>=mean_volume*1.2,
        'trend_pullback':ma5>ma10>ma20 and rising and touch and closes[-1]>ma5 and closes[-1]>closes[-2] and closes[-1]>=float(last['open']) and volume>=mean_volume*.8,
        'volume_breakout':entry_signal(rows,'breakout') and rising and strength and volume>=mean_volume*1.5,
    }
    return [dict(rule=rule,plan=build_setup_plan(rows,rule)) for rule in PRIORITY if matched[rule]]


def selected_setup(setups):
    return next((s for s in setups if s['plan']['plan_ready']),setups[0] if setups else None)


def buy_interval_has_room(lower, upper, lower_limit, upper_limit, slippage_ticks):
    """Match the simulator's cent-based buy range and strict limits on the fill."""
    lower, upper, lower_limit, upper_limit = map(lambda price: Decimal(str(price)),
                                                 (lower, upper, lower_limit, upper_limit))
    tick = Decimal('.01')
    slippage = slippage_ticks * tick
    first_ask = max(lower, lower_limit, lower_limit + tick - slippage)
    last_ask = min(upper - slippage, upper_limit - tick - slippage)
    return first_ask <= last_ask


def estimated_next_limits(close, code):
    """Usual next-session price limits estimated from the close."""
    ratio = Decimal('.20') if code.startswith(('300', '301', '688', '689')) else Decimal('.10')
    close = Decimal(str(close))
    tick = Decimal('.01')
    low = max(tick, min(close - tick, (close * (1 - ratio)).quantize(tick, rounding=ROUND_HALF_UP)))
    high = max(close + tick, (close * (1 + ratio)).quantize(tick, rounding=ROUND_HALF_UP))
    return dict(lower=float(low), upper=float(high))


def review_next_session_setups(setups, close, code):
    """Screen confirmed plans against estimated next-session price limits."""
    limits = estimated_next_limits(close, code)
    low, high = limits['lower'], limits['upper']
    reviewed = []
    for setup in setups:
        plan = setup['plan']
        prices = plan['sniper']
        reachable = buy_interval_has_room(prices['secondary_buy'], prices['ideal_buy'], low, high, 1)
        reason = '次日预计涨跌停范围内无可执行买价（含1档滑点）'
        detail = f'按信号日收盘预计可交易价 {low:.2f}～{high:.2f}；次日以行情源限价为准'
        check = dict(item='次日价格可达性', detail=detail, status='满足' if reachable else '不满足')
        checked = dict(plan, plan_revision=EXECUTION_PLAN_REVISION,
                       estimated_next_limits=limits,
                       checklist=[*plan['checklist'], check])
        if not reachable:
            checked.update(plan_ready=False, rejection_reasons=[*plan['rejection_reasons'], reason],
                           summary='；'.join([*plan['rejection_reasons'], reason]))
        reviewed.append(dict(setup, plan=checked))
    return reviewed
