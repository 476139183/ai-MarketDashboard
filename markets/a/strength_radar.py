"""A股走强形态研究；仅使用指定日及以前的数据，不发布交易计划。"""
from collections import Counter
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import gzip
import json
from math import isfinite
from pathlib import Path
import threading
from zoneinfo import ZoneInfo
import weekly_strategy as W
from published_json import read_published_json
from macd_pullback import classify as classify_macd_pullback
from stock_setups import SELECTION_PRICE_CEILING

BJ=ZoneInfo('Asia/Shanghai')
ROOT=Path(__file__).resolve().parents[2]
CACHE=ROOT/'.cache/a-strength-radar'
LATEST=CACHE/'latest.json'
VERSION='a-strength-research-v4.3'
TREND_VERSION='a-trend-structure-v1'
TOMORROW_MIN_AMPLITUDE_PCT = 5
TOMORROW_MIN_TURNOVER = 100_000_000
TOMORROW_MIN_VOLUME_RATIO = 1.2
LABELS={'base_recovery':'底部修复（高风险）','early_ma20_reclaim':'放量站回MA20（早期观察）','early_turn':'初步转强','steady_rise':'连续走强','volume_breakout':'温和放量突破','pullback_restart':'回踩再启动'}


def day_amplitude_pct(row, previous_close):
    return round((float(row['high'])-float(row['low']))/float(previous_close)*100, 8)


def cached_day_amplitude(code, signal_date):
    """用信号日留存日线兼容未记录振幅的旧走强快照。"""
    if not code.isascii() or len(code) != 6 or not code.isdigit():
        return None
    try:
        session = datetime.fromisoformat(signal_date).date().isoformat()
        rows = json.loads((CACHE/session/(code+'.json')).read_text())
        previous, last = rows[-2:]
        if last['date'] != session or previous['date'] >= session:
            return None
        amplitude = day_amplitude_pct(last, previous['close'])
        return amplitude if isfinite(amplitude) and amplitude >= 0 else None
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def passes_tomorrow_quality(close, metrics):
    ma10 = metrics.get('ma10')
    amplitude = metrics.get('amplitude_pct')
    turnover = metrics.get('avg_turnover20')
    volume_ratio = metrics.get('volume_ratio')
    return (all(_finite_number(x) for x in (close, ma10, amplitude, turnover, volume_ratio))
            and ma10 < close < SELECTION_PRICE_CEILING and amplitude >= TOMORROW_MIN_AMPLITUDE_PCT
            and turnover >= TOMORROW_MIN_TURNOVER and volume_ratio >= TOMORROW_MIN_VOLUME_RATIO)


def _finite_number(value):
    return isinstance(value, (int, float)) and isfinite(value)


def trend_context(rows,metrics,limit):
    """Research state, calculated after the caller validates the historical prefix."""
    from stock_setups import cent
    result=dict(version=TREND_VERSION,active=False,state='not_trending',execution_enabled=False)
    c=[float(r['close']) for r in rows];m=metrics;last=rows[-1]
    if not (m['ma5']>m['ma10']>m['ma20'] and m['ma20_slope']>0 and c[-1]>m['ma20'] and m['return20']>2):return result
    result.update(active=True,state='wait_confirmation',reason='趋势仍在；等待缩量回踩后的收复或放量突破确认')
    atr=sum(max(float(b['high'])-float(b['low']),abs(float(b['high'])-float(a['close'])),abs(float(b['low'])-float(a['close']))) for a,b in zip(rows[-15:-1],rows[-14:]))/14
    if atr<=0:return result
    result.update(atr14=atr,distance_ma5_atr=(c[-1]-m['ma5'])/atr)
    if last['high']==last['low'] or m['change_pct']>=limit*.9:
        result.update(state='wait_pullback',reason='一字或近涨停，保留趋势跟踪；不假定可追入');return result
    if c[-1]>m['ma5']+1.5*atr:
        result.update(state='wait_pullback',reason='距离MA5超过1.5ATR，保留趋势，等待回踩');return result
    touch=any(float(rows[i]['low'])<=sum(c[i-4:i+1])/5+.5*atr and
              float(rows[i]['volume'])<=sum(float(r['volume']) for r in rows[i-5:i])/5*.9
              for i in range(len(rows)-3,len(rows)-1))
    strength=(c[-1]-float(last['low']))/(float(last['high'])-float(last['low']))
    reclaim=touch and c[-1]>float(rows[-2]['high']) and c[-1]>=float(last['open']) and strength>=.6 and .8<=m['volume_ratio']<=2.5
    breakout=c[-1]>max(float(r['high']) for r in rows[-21:-1]) and strength>=.6 and 1.2<=m['volume_ratio']<=3
    if not (reclaim or breakout):return result
    stop=cent(max(min(float(r['low']) for r in rows[-3:]),m['ma10'])-.25*atr)
    lower,upper=cent(c[-1]-.5*atr,True),cent(min(c[-1]+.25*atr,m['ma5']+1.5*atr))
    if not 0<stop<lower<upper or upper-lower<.009999 or (upper-stop)/upper>.08:
        result.update(reason='趋势确认但价格区间或计划风险不合格');return result
    result.update(state='entry_confirmed',reason='回踩后收复前日高点' if reclaim else '放量突破此前20日高点',
                  rule='pullback_reclaim' if reclaim else 'volume_breakout',lower=lower,upper=upper,stop=stop,
                  target=None,risk_fraction=.0025,exit_rule='收盘失守MA10后观察后续新报价退出；T+1')
    return result


def _evaluate_daily(stock, rows, signal_date, *, calendar=None, checked_history=False):
    def reject(stage, reason):return dict(stage=stage,reason=reason,patterns=[],metrics={},execution_enabled=False)
    name=stock.get('name','')
    if not name or 'ST' in name.upper() or '退' in name:return reject('security','风险警示、退市名称或名称缺失')
    rows=[r for r in rows if r.get('date','')<=signal_date]
    if len(rows)<60 or rows[-1]['date']!=signal_date:return reject('data','缺少信号日或不足60根日线')
    if calendar:
        index=bisect_left(calendar,signal_date)
        if (24<=index<len(calendar) and calendar[index]==signal_date
                and [r['date'] for r in rows[-25:]]!=list(calendar[index-24:index+1])):
            return reject('data','最近25个市场交易日日线不完整')
    try:
        if not checked_history:
            if any(a['date']>=b['date'] for a,b in zip(rows,rows[1:])):return reject('data','日线重复或乱序')
            for r in rows:
                o,h,l,c,v=[float(r[k]) for k in ('open','high','low','close','volume')]
                if not all(isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:return reject('data','OHLCV非法或缺失')
        closes=[float(r['close']) for r in rows];volumes=[float(r['volume']) for r in rows]
    except (KeyError,ValueError,TypeError):return reject('data','OHLCV不可用')
    if volumes[-1]<=0:return reject('suspended','信号日没有有效成交量')
    ma=lambda n,offset=0:sum(closes[len(closes)-offset-n:len(closes)-offset])/n
    last=rows[-1];price=closes[-1];ma5,ma10,ma20,ma60=[ma(n) for n in (5,10,20,60)]
    v20=sum(volumes[-21:-1])/20
    amount20=sum(float(r['close'])*float(r['volume']) for r in rows[-20:])/20
    if amount20<5e7:return reject('liquidity',f'近20日估算日均成交额{amount20/1e4:,.0f}万元，低于5000万元')
    if v20<=0:return reject('liquidity','此前20日均量无效')
    ret=lambda n:(price/closes[-n-1]-1)*100
    ret3,ret5,ret20=ret(3),ret(5),ret(20);bias=(price/ma20-1)*100;vr=volumes[-1]/v20
    change=(price/closes[-2]-1)*100
    # 只提示此前已发生的过热，不为涨停排队或公司行动假设可交易价格。
    limit=30 if stock.get('board')=='北交所' else 20 if stock.get('board') in ('创业板','科创板') else 10
    extended=ret5>15 or bias>12 or change>=limit*.9
    if any(abs(closes[i]/closes[i-1]-1)>.35 for i in range(len(closes)-25,len(closes))):return reject('data','近期价格跳变，未复权口径需核验')
    locked=float(last['high'])==float(last['low'])
    up=sum(closes[i]>closes[i-1] for i in range(len(closes)-5,len(closes)))
    high10=max(float(r['high']) for r in rows[-11:-1]);high20=max(float(r['high']) for r in rows[-21:-1])
    ma20_slope=(ma20/ma(20,5)-1)*100
    strength=(price-float(last['low']))/(float(last['high'])-float(last['low'])) if not locked else 0
    base=price>=ma20 and ma20_slope>=-.2
    touch=any(float(rows[i]['low'])<=sum(closes[i-9:i+1])/10*1.015 for i in range(len(rows)-5,len(rows)-1))
    patterns=[]
    # 修复与趋势分型：短均线刚交叉时，不提前宣称长均线已修复。
    cross_recent=ma5>ma10 and ma(5,3)<=ma(10,3)
    up3=sum(closes[i]>closes[i-1] for i in range(len(closes)-3,len(closes)))
    if ma20_slope<0 and cross_recent and price>ma5 and -12<=bias<=5 and 1<=ret3<=12 and up3>=2 and .8<=vr<=3:
        patterns.append('base_recovery')
    if 0<price<50 and closes[-2]<=ma(20,1) and price>ma20 and ma20_slope<=0 and vr>=1.2:
        patterns.append('early_ma20_reclaim')
    if base and ma5>ma10 and ma5>ma(5,3) and .5<=ret3<=6 and ret5<=8 and high10*.985<=price<=high10*1.02 and .9<=vr<=1.8:
        patterns.append('early_turn')
    if base and ma20_slope>0 and ma5>ma10>ma20 and 2<=ret5<=12 and up>=3 and change>=-2 and .65<=vr<=2.5:
        patterns.append('steady_rise')
    if base and price>high20 and .5<=change<=7 and 1.2<=vr<=3 and strength>=.55:
        patterns.append('volume_breakout')
    if base and ret20>2 and touch and price>ma5 and price>closes[-2] and price>=float(last['open']) and 1.05<=vr<=2.5 and strength>=.55:
        patterns.append('pullback_restart')
    metrics=dict(change_pct=round(change,3),amplitude_pct=day_amplitude_pct(last,closes[-2]),
        return3=round(ret3,3),return5=round(ret5,3),return20=round(ret20,3),
        up_days5=up,volume_ratio=round(vr,3),bias20=round(bias,3),ma5=round(ma5,4),ma10=round(ma10,4),ma20=round(ma20,4),ma60=round(ma60,4),
        ma20_slope=round(ma20_slope,3),avg_turnover20=round(amount20),distance_high10=round((price/high10-1)*100,3))
    context=trend_context(rows,metrics,limit)
    if locked:return dict(stage='locked',reason='一字线，执行条件不可核验',patterns=[],metrics=metrics,close=price,score=0,execution_enabled=False,trend_context=context,risk_note='一字线仅保留历史跟踪，不假定可以排队成交')
    if extended:return dict(stage='extended',reason='涨幅、MA20乖离或近涨停风险过高；等待重新形成结构',patterns=[],metrics=metrics,close=price,score=0,execution_enabled=False,trend_context=context,risk_note=context.get('reason','过热跟踪，不能当作当前新机会'))
    score=round(20*len(patterns)+up*3+max(0,6-abs(bias-3))*2+min(2,vr)*4,2)
    return dict(stage='matched' if patterns else 'shape',reason=' / '.join(LABELS[p] for p in patterns) or '未满足固定走强形态',patterns=patterns,
        metrics=metrics,close=price,score=score,execution_enabled=False,trend_context=context,
        risk_note=('MA20尚未转升，放量收复仅作早期观察' if 'early_ma20_reclaim' in patterns
                   else '底部修复：MA20仍向下，不能当作已成趋势，回落风险较高' if 'base_recovery' in patterns
                   else '近5日上涨偏快，留意回踩' if ret5>8 else '与市场指数及事件分别核对，不代表后续必涨'))


def manual_trend_watch(stock, rows, signal_date, calendar, *, include_strong=False):
    rows = [row for row in rows if row['date'] <= signal_date]
    result = _evaluate_daily(stock, rows, signal_date, calendar=calendar)
    if result['stage'] not in ('matched', 'shape', 'extended', 'locked') or not result['trend_context']['active']:
        return None
    metrics = result['metrics']
    close = result['close']
    ma10 = sum(row['close'] for row in rows[-10:]) / 10
    volume_ratio = rows[-1]['volume'] / (sum(row['volume'] for row in rows[-21:-1]) / 20)
    rising_ma10=ma10 > sum(row['close'] for row in rows[-15:-5]) / 10
    near_watch=(rising_ma10 and result['stage'] in ('matched', 'shape')
                and passes_tomorrow_quality(close, dict(metrics, ma10=ma10, volume_ratio=volume_ratio)))
    strong_watch=(include_strong and rising_ma10 and 0 < close < SELECTION_PRICE_CEILING
                  and close > metrics['ma5'] and metrics['return5'] >= 5 and metrics['return20'] >= 12
                  and metrics['up_days5'] >= 3 and metrics['avg_turnover20'] >= TOMORROW_MIN_TURNOVER)
    if not (near_watch or strong_watch):
        return None
    item = dict(code=stock['code'], name=stock['name'], close=close, ma10=metrics['ma10'],
                ma20=metrics['ma20'], distance_ma10_pct=round((close/ma10-1)*100, 2),
                volume_ratio=metrics['volume_ratio'], amplitude_pct=metrics['amplitude_pct'], return20=metrics['return20'],
                turnover20=metrics['avg_turnover20'])
    if include_strong:
        item.update(near_watch=near_watch,strong_watch=strong_watch,return5=metrics['return5'],
                    ma5=metrics['ma5'],extended=result['stage'] in ('extended', 'locked'))
    return item


def evaluate(stock,rows,signal_date,monthly_rows=None,calendar=None):
    result=_evaluate_daily(stock,rows,signal_date,calendar=calendar)
    monthly=W.monthly_context(monthly_rows,signal_date,calendar,rows) if monthly_rows is not None and calendar else dict(state='unavailable',reason='月线数据未就绪',completed_only=True)
    weekly=(W.daily_week_setup(rows,monthly,signal_date)
            if result['stage'] in ('matched','shape','extended') else
            dict(version=W.VERSION,state='blocked',reason=result['reason'],
                 horizon_trading_days=5,decision_period='daily_close',execution_enabled=False))
    macd_setup=(classify_macd_pullback([r for r in rows if r['date']<=signal_date])
                if result['stage'] in ('matched','shape','extended') else None)
    return dict(result,monthly_context=monthly,weekly_setup=weekly,macd_setup=macd_setup)


def screen(stocks,histories,signal_date,monthly_histories=None,calendar=None):
    results=[]
    for stock in stocks:
        result=evaluate(stock,histories.get(stock['code'],[]),signal_date,monthly_rows=(monthly_histories or {}).get(stock['code']),calendar=calendar)
        results.append(dict(**stock,**result))
    counts=Counter(r['stage'] for r in results)
    items, tracking = [], []
    for result in results:
        stage = result['stage']
        if stage not in ('matched', 'shape', 'extended', 'locked'):
            continue
        rows = [r for r in histories[result['code']] if r['date'] <= signal_date]
        last = len(rows) - 1
        daily = {last: result}

        def at(index):
            if index not in daily:
                # 当日通过了完整数据检查。回看仍逐日核对交易日与价格跳变。
                daily[index] = _evaluate_daily(result, rows[:index+1], rows[index]['date'],
                                               calendar=calendar, checked_history=True)
            return daily[index]

        if stage == 'matched':
            item = result
            items.append(item)
        else:
            if result['trend_context']['active']:
                basis = 'trend_structure'
            elif any(at(i)['stage']=='matched' for i in range(last-1, max(58, last-6), -1)):
                basis = 'prior_pattern'
            else:
                continue
            item = dict(result, tracking=True, tracking_basis=basis)
            tracking.append(item)

        recent = [at(i) for i in range(max(59, last-19), last+1)]
        dates = [row['date'] for row in rows[max(59, last-19):]]
        events = [(date, day['patterns']) for date, day in zip(dates, recent) if day['patterns']]
        continuous = 0
        for row in reversed(recent):
            if not row['patterns']:break
            continuous+=1
        item.update(first_signal_date=events[0][0] if events else None,latest_signal_date=events[-1][0] if events else None,
                    tracking_patterns=events[-1][1] if events else [],matched_sessions_last20=len(events),
                    continuing_sessions=continuous,first_signal_scope='最近20根日线内首现')
        if item['stage']=='matched':
            item['signal_state']='continuing' if continuous>1 else 'returning' if len(events)>1 else 'new'
        if item.get('tracking_basis')=='trend_structure':
            structures=[date for date, day in zip(dates, recent) if day.get('trend_context',{}).get('active')]
            item['first_structure_date']=structures[0] if structures else None
            item['latest_structure_date']=structures[-1] if structures else None
    items.sort(key=lambda r:(-r['score'],r['code']))
    tracking.sort(key=lambda r:(r.get('latest_structure_date') or r.get('latest_signal_date') or '',r['code']),reverse=True)
    macd_items=[r for r in results if r['macd_setup']]
    macd_order={'pullback':0,'restart':1,'zero_cross':2}
    macd_items.sort(key=lambda r:(macd_order[r['macd_setup']['state']],r['close']>=50,r['code']))
    ready=len(results)-counts['data']
    return dict(kind='a_share_strength_research',rule_version=VERSION,signal_date=signal_date,execution_enabled=False,validation_status='research_only',
        monthly_items=[r for r in results if r.get('monthly_context',{}).get('state')=='up' and r['stage'] in ('matched','shape','extended','locked')],
        weekly_items=[r for r in results if r.get('weekly_setup',{}).get('state')=='candidate'],
        macd_items=macd_items,macd_counts=dict(Counter(r['macd_setup']['state'] for r in macd_items)),
        monthly_coverage=dict(states=dict(Counter(r['monthly_context']['state'] for r in results)),completed_only=True),
        holding_horizon_trading_days=5,decision_period='daily_close',
        lookup={r['code']:dict(name=r['name'],stage=r['stage'],reason=r['reason']) for r in results if r['stage']!='matched'},
        signal_counts=dict(Counter(r['signal_state'] for r in items)),
        generated_at=datetime.now(BJ).isoformat(timespec='seconds'),items=items,tracking_items=tracking,stages=dict(counts),
        pattern_counts={k:sum(k in r['patterns'] for r in items) for k in LABELS},
        coverage=dict(total=len(stocks),ready=ready,missing=counts['data'],complete=bool(stocks) and not counts['data']),
        limitations=['仅筛选已经发生的量价形态，不保证提前预测上涨','证券名单为当前快照，不是历史全市场成分',
            '日线未复权，成交额为收盘价乘股数估算；真实资金流与涨停队列未接入','评分仅是固定规则匹配排序，不是胜率；不触发模拟交易'])


def replay_stock(stock,rows,start=None,*,calendar=None):
    """逐日截断回放：命中发生日与后续涨跌分开，不改规则或账户。"""
    events=[];previous=set()
    first = next((i for i in range(59, len(rows)) if not start or rows[i]['date']>=start), len(rows))
    for i in range(max(59, first-1),len(rows)):
        day=rows[i]['date'];result=_evaluate_daily(stock,rows[:i+1],day,calendar=calendar);current=set(result['patterns'])
        if start and day<start:previous=current;continue
        if current:
            item=dict(date=day,patterns=result['patterns'],new_patterns=sorted(current-previous),close=result['close'],metrics=result['metrics'])
            # 完整后续窗口才计算；不声称盘中成交或策略收益。
            item['forward5_close_pct']=round((float(rows[i+5]['close'])/result['close']-1)*100,3) if i+5<len(rows) else None
            events.append(item)
        previous=current
    return events


class StrengthService:
    def __init__(self):
        self.lock=threading.Lock();self.state=dict(status='idle',completed=0,total=0,error=None)
    def snapshot(self, *, project=None):
        with self.lock:
            state = dict(self.state)
            try:
                report = dict(read_published_json(LATEST, project=project))
            except (OSError, ValueError):
                report = dict(items=[], coverage={}, signal_date=None, execution_enabled=False)
                if project is not None:
                    report = project(report)
        from hot_backtest import as_of_date
        from datetime import timedelta
        now=datetime.now(BJ);expected=datetime.fromisoformat(as_of_date(now)).date()
        while expected.weekday()>4:expected-=timedelta(days=1)
        report['stale']=report.get('signal_date')!=expected.isoformat()
        try:
            validation=read_published_json(CACHE/'validation.json')
            if validation.get('rule_version')==report.get('rule_version'):report['validation']=validation
        except (OSError,ValueError):pass
        return dict(report,**state)
    def start(self):
        with self.lock:
            if self.state['status']=='running':return False
            self.state.update(status='running',completed=0,total=0,error=None)
        threading.Thread(target=self._job,daemon=True).start();return True
    def _job(self):
        try:
            report=collect(self.progress)
            publish(report)
        except Exception as exc:
            with self.lock:self.state['error']=str(exc)[:180]
        finally:
            with self.lock:self.state['status']='idle'
    def progress(self,completed,total):
        with self.lock:self.state.update(completed=completed,total=total)


def publish(report):
    CACHE.mkdir(parents=True,exist_ok=True);reports=CACHE/'reports';reports.mkdir(exist_ok=True)
    try:
        current = read_published_json(LATEST)
    except (OSError, ValueError):
        current = {}
    if isinstance(current, dict) and (current.get('signal_date') or '') > report['signal_date']:
        raise ValueError(f"行情最近仅到 {report['signal_date']}，已保留 {current['signal_date']} 快照")
    payload=json.dumps(report,ensure_ascii=False,allow_nan=False)
    daily=reports/(report['signal_date']+'-'+report['rule_version']+'.json');tmp=daily.with_suffix('.tmp');tmp.write_text(payload);tmp.replace(daily)
    tmp=LATEST.with_suffix('.tmp');tmp.write_text(payload);tmp.replace(LATEST)


def collect(progress=lambda done,total:None):
    from market_scan import fetch_universe,fetch_recent
    from radar import _hs300
    from hot_backtest import as_of_date
    now=datetime.now(BJ);end=as_of_date(now);benchmark=_hs300(end)
    if not benchmark:raise ValueError('无法核验最近完整指数交易日，保留上次名单')
    day=benchmark[-1]['date']
    if (now.date()-datetime.fromisoformat(day).date()).days>7:raise ValueError('指数日期超过7天，保留旧名单并等待来源恢复')
    raw_count,stocks,excluded=fetch_universe();progress(0,len(stocks));path=CACHE/day;path.mkdir(parents=True,exist_ok=True)
    (path/'universe.json').write_text(json.dumps(dict(collected_at=now.isoformat(),total=raw_count,stocks=stocks,excluded=excluded),ensure_ascii=False))
    histories={};failures={};monthly_histories={};monthly_failures={}
    calendar=[b['date'] for b in benchmark]
    previous_month=[d for d in calendar if d[:7]<day[:7]]
    if not previous_month:raise ValueError('没有上一完整月份的交易日历')
    month_end=previous_month[-1];month_cache=ROOT/'.cache/a-monthly-bars'
    # 只按信号日存档复用，不把过期窗口当成本日数据。
    local=ROOT/'markets/a/.cache/full-market'/f'{day}-daily.json.gz'
    if local.exists():
        try:histories=json.load(gzip.open(local,'rt'))
        except (OSError,ValueError):pass
    def one(stock):
        cache=path/(stock['code']+'.json')
        def reusable(rows):
            return (isinstance(rows,list) and len(rows)>=60
                    and isinstance(rows[-1],dict) and rows[-1].get('date')==day)
        try:
            rows=histories.get(stock['code'])
            if not reusable(rows):
                try:
                    rows=json.loads(cache.read_text())
                except (OSError,ValueError):
                    rows=[]
            if not reusable(rows):
                rows=fetch_recent(stock,day,count=120)
                rows=[r for r in rows if r['date']<=day]
                if rows and rows[-1]['date']==day:
                    temporary=cache.with_suffix('.tmp')
                    temporary.write_text(json.dumps(rows))
                    temporary.replace(cache)
            if not rows or rows[-1]['date']!=day:raise ValueError('信号日日线未就绪')
            try:monthly=W.fetch_monthly(stock['code'],month_cache,month_end);month_error=None
            except Exception as exc:monthly=[];month_error=str(exc)[:140]
            return rows,None,monthly,month_error
        except Exception as exc:return [],str(exc)[:140],[],None
    ready={}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(one,s):s for s in stocks}
        for i,future in enumerate(as_completed(jobs),1):
            stock=jobs[future];rows,error,monthly,month_error=future.result();ready[stock['code']]=rows
            monthly_histories[stock['code']]=monthly
            if month_error:monthly_failures[stock['code']]=month_error
            if error:failures[stock['code']]=error
            progress(i,len(stocks))
    report=screen(stocks,ready,day,monthly_histories,calendar)
    report.update(universe_total=raw_count,security_excluded=len(excluded),failures=failures,
                  monthly_failures=monthly_failures,requested_cutoff_date=end,source='新浪日线 · 腾讯未复权月线')
    report['lookup'].update({code:dict(stage='security',reason=reason) for code,reason in excluded.items()})
    if not report['coverage']['ready']:raise ValueError('没有取得可用日线，保留上次名单')
    return report

SERVICE=StrengthService()
