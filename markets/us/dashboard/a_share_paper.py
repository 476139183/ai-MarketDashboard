"""A-share candidate-plan paper trading. Independent cash account, T+1 and no shorting."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime
from decimal import Decimal,ROUND_HALF_UP,ROUND_CEILING,ROUND_FLOOR
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo
import a_share_feed as A
from market_states import market_session

BJ=ZoneInfo('Asia/Shanghai')
SOURCE='tencent_cn'
VERSION='cn-candidate-plan-paper-v1'
INITIAL_BALANCE=100000.
DEFAULTS=dict(per_stock_budget=20000.,max_positions=3,commission_rate=.0003,min_commission=5.,
              transfer_rate=.00001,stamp_rate=.0005,slippage_ticks=1,exit_ma=10)
RADAR_PATH=Path(__file__).resolve().parents[2]/'a'/'radar-latest.json'
if str(RADAR_PATH.parent) not in sys.path:sys.path.append(str(RADAR_PATH.parent))
import continuation as C
import trend_reclaim as T
import oversold_reversal as M
from published_json import read_published_json
from radar import FULL_MARKET_SCOPE
from stock_setups import EXECUTION_PLAN_REVISION as SETUP_PLAN_REVISION
from stock_setups import FIXED_BUDGET_POLICY, MARKET_BUDGET_POLICY, SELECTION_PRICE_CEILING, WEAK_MARKET_BUDGET_FACTOR, buy_interval_has_room, estimated_next_limits, paper_entry_exclusion
CARRY_POLICY='a-paper-pullback-renew-once-v1'
FOCUS_PRICE=50.
FOCUS_DISTANCE_PCT=2.
SECONDARY_FOCUS_DISTANCE_PCT=5.
ENTRY_RULES={'continuation':C,'trend_reclaim':T,'oversold_reversal':M}
RADAR_ARCHIVE_FIELDS=('signal_date','generated_at','market_pass','market_policy','market_label','strategy_candidates','renewed_candidates','plan_revision',
    'strategy_version','data_ready','entry_revision','universe_scope','continuation_enabled','continuation_market_pass',
    'trend_reclaim_enabled','trend_reclaim_market_pass','oversold_reversal_enabled','oversold_reversal_market_pass','oversold_reversal_paper_trial')


def scan_revision():return M.active_version() if M.RELEASED or M.PAPER_TRIAL else C.ENTRY_REVISION


def milliseconds():return int(time.time()*1000)
def day(stamp):return datetime.fromtimestamp(stamp/1000,BJ).date().isoformat()
def finite(x):return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def money(x):return float(Decimal(str(x)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
def session(stamp):return market_session(datetime.fromtimestamp(stamp/1000,BJ),'cn')['is_rth']


def previous_session(calendar, now):
    if calendar and len(calendar)>=2 and calendar[-1]==day(now) and calendar==sorted(set(calendar)):
        return calendar[-2]
    return None


def stock_code(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:60[0135]|688|00[0-3]|30[01])\d{3}',value):
        raise ValueError('模拟仅支持沪深普通A股；北交所、ETF、CDR等暂不接入')
    return value


def minimum_shares(code):return 200 if stock_code(code).startswith('688') else 100


def normalize_config(params):
    if not isinstance(params,dict) or set(params)-set(DEFAULTS):raise ValueError('配置包含未知字段；不允许重置本金')
    cfg=dict(DEFAULTS,**params)
    for key,value in cfg.items():
        if not finite(value):raise ValueError(key+'必须为有限数')
    if cfg['exit_ma'] not in (10,20):raise ValueError('退出均线仅支持MA10或MA20')
    if not 100<=cfg['per_stock_budget']<=100000:raise ValueError('每票预算须在100至100000元之间')
    for key,low,high in [('max_positions',1,10),('slippage_ticks',0,100)]:
        if cfg[key]!=int(cfg[key]) or not low<=cfg[key]<=high:raise ValueError(key+'必须为范围内整数')
        cfg[key]=int(cfg[key])
    if not 0<=cfg['min_commission']<=1000 or any(not 0<=cfg[k]<=.01 for k in ['commission_rate','transfer_rate','stamp_rate']):raise ValueError('模拟费率超出范围')
    return cfg


def load_radar():
    try:
        data=read_published_json(RADAR_PATH)
    except FileNotFoundError:
        data={}
    if not isinstance(data,dict):raise ValueError('候选名单结构无效')
    return data


def radar_diagnostics(radar):
    # Diagnose the actual paper source, not the separate full-market research radar.
    rows=radar.get('strategy_candidates',[])+radar.get('watch_pool',[])
    legacy=[r for r in rows if not (r.get('trade_plan') or {}).get('entry_mode')]
    confirmed=[r for r in legacy if r.get('confirmed_rules')]
    ready=[r for r in confirmed if (r.get('trade_plan') or {}).get('plan_ready')]
    market_budget_policy=radar.get('market_policy') in (MARKET_BUDGET_POLICY,FIXED_BUDGET_POLICY)
    reasons=Counter(reason for r in confirmed for reason in
                    dict.fromkeys((r.get('trade_plan') or {}).get('rejection_reasons',[])))
    return dict(universe=radar.get('universe_size'),scope=radar.get('universe_scope'),
                daily_requested=radar.get('daily_requested_count'),scanned=radar.get('scanned'),
                excluded=radar.get('excluded_count'),confirmed=len(confirmed),
                ready_before_market=len(ready),market_blocked=len(ready) if radar.get('market_pass') is False and not market_budget_policy else 0,
                plan_rejections=dict(reasons))


def refresh_radar():
    path=str(RADAR_PATH.parent)
    if path not in sys.path:sys.path.append(path)
    import radar
    return radar.scan(full_market=True)


@lru_cache(maxsize=1024)
def daily_rows(code,today):
    from feeds.cn import from_sina
    previous=market_calendar(today)[-2]
    try:
        rows,_=from_sina(code,days=60)
        rows=[r for r in rows if r['date']<today]
        if rows and rows[-1]['date']==previous:return rows
    except Exception:
        pass
    path=str(RADAR_PATH.parent)
    if path not in sys.path:sys.path.append(path)
    from radar import _current_history
    # 校验失败必须抛出，不能把滞后日线缓存一整天。
    rows,_=_current_history(dict(code=code,board='沪深A股'),previous)
    return rows


@lru_cache(maxsize=32)
def market_calendar(today):
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'+urlencode({'param':'sh000300,day,,,80,qfq'})
    payload=json.loads(A._read(url))['data']['sh000300']
    rows=payload.get('day') or payload.get('qfqday') or []
    days=[r[0] for r in rows if r[0]<=today]
    if len(days)<2 or days[-1]!=today or days!=sorted(set(days)):raise ValueError('指数交易日序列未更新到今天，暂停新买入')
    return days


@lru_cache(maxsize=128)
def minute_rows(code,bucket):
    from replay import fetch
    return fetch(code)[2]


def fetch_observations(symbols, *, minute_codes=()):
    today=day(milliseconds())
    def one(code):
        try:
            rows=daily_rows(code,today)
            minutes=[]
            if code in minute_codes:
                try:minutes=minute_rows(code,milliseconds()//60000)
                except Exception:pass
            return code,dict(daily=rows,minutes=minutes)
        except Exception as exc:return code,dict(error=str(exc)[:180])

    def batch(codes):
        try:quotes=A.fetch_quotes(codes)
        except (OSError,ValueError) as exc:return {code:dict(error=str(exc)[:180]) for code in codes}
        result={}
        for code,quote in quotes.items():
            upper,lower=quote.pop('limits')
            result[code]=dict(quote=dict(quote,symbol=code,source=SOURCE,quote_at=quote.pop('time').timestamp()*1000,
                                         upper_limit=upper,lower_limit=lower))
        return result

    with ThreadPoolExecutor(max_workers=8,thread_name_prefix='a-paper-feed') as pool:
        observations=dict(pool.map(one,symbols))
        ready=[code for code in symbols if 'daily' in observations[code]]
        for results in pool.map(batch,(ready[i:i+40] for i in range(0,len(ready),40))):
            for code,pack in results.items():observations[code].update(pack)
    return observations


def valid_quote(q,code,now,source=SOURCE):
    ts=q.get('quote_at');price=q.get('price');lo=q.get('lower_limit');hi=q.get('upper_limit')
    return (q.get('source')==source and q.get('symbol')==code and finite(ts) and 0<=now-ts<=30000
            and day(ts)==day(now) and session(now) and session(ts)
            and finite(price) and finite(lo) and finite(hi) and 0<lo<=price<=hi and hi>lo
            and finite(q.get('volume')) and q['volume']>0)


def limit_up_book(quote):
    upper = quote['upper_limit']
    if not (quote['price'] == quote.get('bid') == upper and quote.get('ask') == 0):
        return None
    bid_lots = quote.get('bid_lots')
    known = finite(bid_lots) and bid_lots >= 0
    return dict(quote_at=quote['quote_at'], bid_lots=bid_lots if known else None,
                amount=money(bid_lots*100*upper) if known else None,
                volume_ratio=bid_lots/quote['volume'] if known else None)


def historical_check(pack,q,now):
    rows=pack.get('daily') or []
    previous=[r for r in rows if r['date']<day(now)]
    if not previous or [r['date'] for r in previous]!=sorted({r['date'] for r in previous}):raise ValueError('未复权日线缺失或乱序，暂停撮合')
    if any(not finite(r.get('close')) or r['close']<=0 for r in previous):raise ValueError('未复权日线价格无效')
    if not finite(q.get('previous_close')) or abs(previous[-1]['close']-q['previous_close'])>.011:
        raise ValueError('前收与未复权日线不符，需核对除权除息或数据口径；保留旧估值')
    return previous


def approved_plans(radar,previous_day,now,*,historical_research=False):
    if radar.get('data_ready') is False:raise ValueError('信号日日线未就绪，不能归档为有效空名单')
    generated=datetime.fromisoformat(radar['generated_at'])
    if generated.tzinfo is None:raise ValueError('名单缺少时区')
    local=generated.astimezone(BJ)
    if radar.get('signal_date')!=previous_day or local.date().isoformat()!=previous_day or local.hour*60+local.minute<905 or generated.timestamp()*1000>=now:
        raise ValueError('名单必须在上一交易日盘后生成，旧名单/事后补记不买入')
    market_policy=radar.get('market_policy')
    market_budget_policy=market_policy in (MARKET_BUDGET_POLICY,FIXED_BUDGET_POLICY)
    if not market_budget_policy and not any(radar.get(k) for k in ('market_pass','continuation_market_pass','trend_reclaim_market_pass','oversold_reversal_market_pass')):return []
    result=[];seen=set()
    for row in (radar.get('strategy_candidates') or [])+(radar.get('renewed_candidates') or []):
        try:
            code=stock_code(row['code']);plan=row['trade_plan'];s=plan['sniper']
            if not historical_research and paper_entry_exclusion(code,row.get('name')):continue
            if not historical_research and row['close'] >= SELECTION_PRICE_CEILING:continue
            mode=plan.get('entry_mode');module=ENTRY_RULES.get(mode)
            if mode not in (None,'legacy') and module is None:continue
            if module:
                valid_version=plan.get('strategy_version') in M.VERSIONS if module is M else plan.get('strategy_version')==module.VERSION
                if radar.get(mode+'_enabled') is not True or not radar.get(mode+'_market_pass') or not valid_version or not finite(plan.get('atr14')) or plan['atr14']<=0:continue
                if mode=='trend_reclaim' and (not finite(plan.get('center')) or plan['center']<=0):continue
                if mode=='oversold_reversal' and (not finite(plan.get('reference_low')) or plan['reference_low']<=0):continue
            elif not market_budget_policy and not radar.get('market_pass'):continue
            if code in seen or row.get('category')!='策略候选' or row.get('market_pass') is not True or row.get('plan_ready') is not True or plan.get('plan_ready') is not True:continue
            values=[s.get(k) for k in ['stop_loss','secondary_buy','ideal_buy','take_profit']]
            if not all(finite(v) and v>0 for v in values) or not values[0]<values[1]<=values[2]<values[3]:continue
            seen.add(code);result.append(dict(code=code,name=row.get('name',code),signal_date=previous_day,
                generated_at=radar['generated_at'],lower=s['secondary_buy'],upper=s['ideal_buy'],stop=s['stop_loss'],
                target=s['take_profit'],signal_close=row['close'],key=previous_day+':'+code))
            result[-1].update(strategy_version=plan.get('strategy_version',row.get('strategy_version','legacy-ma20-v1')),
                              strategy_rule=plan.get('strategy_rule','legacy'))
            if plan.get('plan_revision'):result[-1]['plan_revision']=plan['plan_revision']
            if plan.get('estimated_next_limits'):
                result[-1]['estimated_next_limits']=plan['estimated_next_limits']
            original=row.get('original_signal_date')
            if original:
                result[-1].update(original_signal_date=original,revalidated_on=previous_day,
                                  key=original+':'+code)
            if module:result[-1].update(entry_mode=mode,atr14=plan['atr14'],budget_factor=getattr(module,'BUDGET_FACTOR',.5),risk_fraction=module.RISK_FRACTION)
            elif market_budget_policy:
                reduce_budget=market_policy==MARKET_BUDGET_POLICY and radar.get('market_pass') is not True
                result[-1].update(market_policy=market_policy,budget_factor=WEAK_MARKET_BUDGET_FACTOR if reduce_budget else 1.)
            if mode=='trend_reclaim':result[-1].update(center=plan['center'],exit_ma=20)
            if mode=='oversold_reversal':result[-1].update(reference_low=plan['reference_low'])
        except (ValueError,TypeError,KeyError):continue
    return result


def renew_pullbacks(state, radar, calendar, load_history, now):
    """Renew eligible, unfilled plans for just one more trading session."""
    old=state.get('candidate_snapshot') or {}
    signal=radar['signal_date']
    if len(calendar)<25 or calendar[-1]!=signal or old.get('signal_date')!=calendar[-2]:
        return []
    existing={row['code'] for row in radar['strategy_candidates']}
    existing.update(p['code'] for p in state['positions'])
    original_rows={row['code']:row for row in old['strategy_candidates']}
    renewed=[]
    for plan in approved_plans(old,calendar[-2],now):
        code=plan['code']
        if (plan.get('entry_mode') or plan.get('original_signal_date') or code in existing
                or plan['key'] in state['used_keys'] or code not in original_rows):
            continue
        row=original_rows[code]
        try:
            history=load_history(code,row,signal)[-25:]
        except (ValueError,OSError,KeyError):
            continue
        if [b['date'] for b in history]!=calendar[-25:]:
            continue
        closes=[b['close'] for b in history]
        average=sum(closes[-20:])/20
        last=history[-1]
        if last['close'] >= SELECTION_PRICE_CEILING:
            continue
        if not (abs(closes[-2]-plan['signal_close'])<=.011 and
                last['close']>average>sum(closes[:20])/20 and
                last['low']>plan['stop'] and last['high']<plan['target']):
            continue
        limits=estimated_next_limits(last['close'],code)
        cfg=state['config']
        if not buy_interval_has_room(plan['lower'],plan['upper'],limits['lower'],limits['upper'],
                                     cfg['slippage_ticks']):
            continue
        price=ASharePaperAccount.fill(max(plan['lower'],limits['lower']),True,cfg)
        minimum=money(max(price,limits['lower']+.01)*minimum_shares(code))
        if money(minimum+ASharePaperAccount.costs(minimum,True,cfg)['total'])>cfg['per_stock_budget']:
            continue
        renewed.append(dict(row,close=last['close'],original_signal_date=calendar[-2],
                            trade_plan=dict(row['trade_plan'],estimated_next_limits=limits)))
    return renewed


def prepare_renewals(state, radar, now):
    from radar import _current_history
    def history(code,row,signal):
        return _current_history(dict(code=code,board=row['board']),signal)[0]
    return renew_pullbacks(state,radar,market_calendar(radar['signal_date']),history,now)


def prioritize_live_plans(plans):
    for plan in plans:
        close=plan['signal_close']
        if finite(close) and close>0:
            outside=max(close/plan['upper']-1,plan['lower']/close-1,0.)
            plan['entry_band_distance_pct']=round(100*outside,4)
    def priority(plan):
        close=plan['signal_close']
        low_price=finite(close) and 0<close<FOCUS_PRICE
        if not low_price:return 3
        distance=plan['entry_band_distance_pct']
        if distance<=FOCUS_DISTANCE_PCT:return 0
        if distance<=SECONDARY_FOCUS_DISTANCE_PCT:return 1
        return 2
    plans.sort(key=priority)


class ASharePaperAccount:
    def __init__(self,path,source=SOURCE):self.path=Path(path);self.source=source
    def _decode_state(self, saved):
        state=json.loads(saved[0]) if saved else dict(version=VERSION,source=self.source,market='a_share',currency='CNY',enabled=False,
            cash=INITIAL_BALANCE,config=dict(DEFAULTS),positions=[],trades=[],pending={},used_keys=[],
            plans=[],candidate_snapshot={},plan_date=None,plan_error=None,scan_attempt_day=None,scan_error=None,activated_at=0,
            updated_at=None,error=None,note='尚未启用A股自动模拟',fees=0.,realized_pnl=0.,total_trades=0,winning_trades=0)
        if not isinstance(state,dict) or state.get('version')!=VERSION or state.get('market')!='a_share' or state.get('currency')!='CNY' or state.get('source')!=self.source:
            raise ValueError('A股账本身份不一致，拒绝迁移或重置')
        if not finite(state.get('cash')):
            raise ValueError('A股账本资金无效')
        return state

    def _read_connection(self):
        return closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5))

    @contextmanager
    def transaction(self,*,radar_archive=None):
        self.path.parent.mkdir(parents=True,exist_ok=True);db=sqlite3.connect(self.path,timeout=5)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS a_paper_state (id INTEGER PRIMARY KEY,body TEXT NOT NULL)');db.execute('BEGIN IMMEDIATE')
            saved=db.execute('SELECT body FROM a_paper_state WHERE id=1').fetchone()
            s=self._decode_state(saved)
            yield s
            text=json.dumps(s,ensure_ascii=False,allow_nan=False)
            if not saved or saved[0]!=text:db.execute('INSERT OR REPLACE INTO a_paper_state VALUES (1,?)',(text,))
            if radar_archive is not None:
                db.execute('CREATE TABLE IF NOT EXISTS a_paper_candidate_archive (signal_date TEXT, generated_at TEXT, '
                           'body TEXT NOT NULL, PRIMARY KEY(signal_date, generated_at))')
                db.execute('INSERT OR IGNORE INTO a_paper_candidate_archive VALUES (?,?,?)',
                           (radar_archive['signal_date'],radar_archive['generated_at'],
                            json.dumps(radar_archive,ensure_ascii=False,allow_nan=False)))
            db.commit()
        finally:db.close()
    def candidate_archives(self):
        if not self.path.exists():
            return []
        with self._read_connection() as db:
            exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='a_paper_candidate_archive'").fetchone()
            if not exists:return []
            return [json.loads(row[0]) for row in db.execute(
                'SELECT body FROM a_paper_candidate_archive ORDER BY signal_date, generated_at')]
    def set_enabled(self,enabled,now=None):
        if not isinstance(enabled,bool):raise ValueError('enabled必须为布尔值')
        with self.transaction() as s:
            if s['enabled']!=enabled:
                s['pending']={};s['enabled']=enabled
                if enabled:s['activated_at']=milliseconds() if now is None else now
            s['note']='等待上一交易日策略候选与盘中计划到价' if enabled else '新买入已暂停；已有持仓仍按T+1与策略管理'
    def configure(self,params):
        cfg=normalize_config(params)
        with self.transaction() as s:
            if s['enabled'] or s['positions']:raise ValueError('请先暂停且空仓，再修改参数')
            s.update(config=cfg,pending={},error=None,note='配置已保存；本金和历史保留，账户仍暂停')
    def review_limit_up_exits(self,quotes,now):
        current_day=day(now)
        with self.transaction() as s:
            for p in s['positions']:
                if p.get('limit_up_checked_date')==current_day:
                    continue
                raw=quotes.get(p['code'])
                if not raw:
                    continue
                stamp=raw.get('time')
                if (not isinstance(stamp,datetime) or stamp.tzinfo is None
                        or stamp.astimezone(BJ).date().isoformat()!=current_day
                        or stamp.astimezone(BJ).hour<15 or stamp.timestamp()*1000>now):
                    continue
                price,volume=raw.get('price'),raw.get('volume')
                upper,lower=raw.get('limits',(None,None))
                if not (all(finite(x) for x in (price,volume,upper,lower)) and 0<lower<=price<=upper and volume>0):
                    continue
                book=limit_up_book(dict(raw,upper_limit=upper,quote_at=stamp.timestamp()*1000))
                ask=raw.get('ask')
                if price==upper and (not finite(ask) or (ask==0 and book is None)):
                    continue
                if (book is not None and raw.get('day_high')==raw.get('day_low')==upper
                        and finite(p.get('target')) and price>=p['target']):
                    p['limit_up_take_profit']=True
                if not p.get('limit_up_take_profit'):
                    p['limit_up_checked_date']=current_day
                    continue
                if book and book['volume_ratio'] is None:
                    continue
                hold=book is not None and book['volume_ratio']>=1
                p['limit_up_checked_date']=current_day
                p['limit_up_review']=dict(date=current_day,action='hold' if hold else 'sell',
                                          close=price,quote_at=stamp.timestamp()*1000,book=book)
                p['exit_status']='收盘封单充足，下一交易日继续持有' if hold else '收盘复核通过，下一交易日按报价卖出'
    def recover(self,now=None):
        with self.transaction() as s:
            s['pending']={};s['activated_at']=milliseconds() if now is None else now
            if self.source==SOURCE:
                s['plans']=[p for p in s['plans'] if not paper_entry_exclusion(p['code'],p.get('name'))
                            and p.get('signal_close',0) < SELECTION_PRICE_CEILING]
                active_codes={p['code'] for p in s['plans']}
                s['plan_status']={code:status for code,status in (s.get('plan_status') or {}).items() if code in active_codes}
            s['note']='服务已恢复，等待新的报价；不补造离线期间成交'
    def snapshot(self,now=None,include_all_trades=False):
        now=milliseconds() if now is None else now
        saved=None
        if self.path.exists():
            with self._read_connection() as db:
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='a_paper_state'").fetchone()
                if exists:
                    saved=db.execute('SELECT body FROM a_paper_state WHERE id=1').fetchone()
        out=self._decode_state(saved)
        if not include_all_trades:out['trades']=out['trades'][-100:]
        market_value=0.;unrealized=0.
        for p in out['positions']:
            if self.source==SOURCE:
                p['entry_exclusion']=paper_entry_exclusion(p['code'],p.get('name'))
            value=p['last_price']*p['shares'];market_value+=value
            p['unrealized_pnl']=money(value-p['entry_price']*p['shares']-p['entry_fee']);unrealized+=p['unrealized_pnl']
            p['sellable_shares']=p['shares'] if day(p['quote_at'])>p['entry_day'] else 0
        out.update(initial_balance=INITIAL_BALANCE,available=out['cash'],market_value=money(market_value),equity=money(out['cash']+market_value),
                   unrealized_pnl=money(unrealized),valuation_fresh=all(0<=now-p['quote_at']<=30000 and not p.get('valuation_blocked') for p in out['positions']))
        return out
    @staticmethod
    def fill(price,buy,cfg):
        rounding=ROUND_CEILING if buy else ROUND_FLOOR
        ticks=int((Decimal(str(price))/Decimal('.01')).to_integral_value(rounding=rounding))
        return money((ticks+(cfg['slippage_ticks'] if buy else -cfg['slippage_ticks']))*.01)
    @staticmethod
    def costs(notional,buy,cfg):
        parts=dict(commission=money(max(cfg['min_commission'],notional*cfg['commission_rate'])),
                   transfer=money(notional*cfg['transfer_rate']),stamp=0. if buy else money(notional*cfg['stamp_rate']))
        return dict(parts,total=money(sum(parts.values())))
    @staticmethod
    def exit_reason(position,quote,rows):
        if quote['price']<=position['stop']:return 'stop'
        if quote['price']>=position['target']:return 'target'
        period=position['costs']['exit_ma']
        if len(rows)>=period and rows[-1]['date']>=position['entry_day'] and rows[-1]['close']<sum(r['close'] for r in rows[-period:])/period:
            return 'ma10_exit'
        return None

    def step(self,radar,calendar,observations,now=None,*,prepare_only=False):
        if prepare_only and self.source==SOURCE:raise ValueError('仅历史研究允许收盘观察模式，前向账户必须使用真实新报价')
        now=milliseconds() if now is None else now
        with self.transaction() as s:
            radar=radar if isinstance(radar,dict) else {}
            s['updated_at']=now;s['error']=None;cfg=s['config'];issues=[]
            prev=previous_session(calendar,now)
            try:
                plans=approved_plans(radar,prev,now,historical_research=self.source!=SOURCE) if prev else []
                if prev:s['candidate_snapshot']={k:deepcopy(radar.get(k)) for k in RADAR_ARCHIVE_FIELDS}
                s['plan_error']=None if prev else '交易日序列未更新到今天，暂停新买入'
            except (ValueError,KeyError,TypeError) as exc:plans=[];s['plan_error']=str(exc)
            if self.source==SOURCE and not C.RELEASED:
                plans=[p for p in plans if p.get('entry_mode')!='continuation']
            if self.source==SOURCE and not T.RELEASED:
                plans=[p for p in plans if p.get('entry_mode')!='trend_reclaim']
            if self.source==SOURCE and not (M.RELEASED or M.PAPER_TRIAL):
                plans=[p for p in plans if p.get('entry_mode')!='oversold_reversal']
            if self.source==SOURCE:
                plans=[p for p in plans if p.get('entry_mode')!='oversold_reversal' or p.get('strategy_version')==M.active_version()]
                prioritize_live_plans(plans)
                for plan in plans:
                    if plan.get('market_policy')==MARKET_BUDGET_POLICY:
                        plan.update(archived_market_policy=MARKET_BUDGET_POLICY,
                                    market_policy=FIXED_BUDGET_POLICY,budget_factor=1.)
            s['plans']=plans;s['plan_date']=radar.get('signal_date')
            plan_status=s['plan_status']={}
            checked={}
            quote_issues={}
            for code,pack in observations.items():
                q=pack.get('quote') or {}
                if not valid_quote(q,code,now,self.source):
                    reason=pack.get('error') or '等待连续竞价30秒内有效报价'
                    quote_issues[code]=reason;issues.append(code+'：'+reason);s['pending'].pop(code,None)
                    continue
                try:rows=historical_check(pack,q,now)
                except (ValueError,TypeError,KeyError) as exc:
                    quote_issues[code]=str(exc);issues.append(code+'：'+str(exc));s['pending'].pop(code,None)
                    for p in s['positions']:
                        if p['code']==code:p['valuation_blocked']=True
                    continue
                checked[code]=(q,rows)
            for p in list(s['positions']):
                if p['code'] not in checked:continue
                q,rows=checked[p['code']];ts=q['quote_at']
                if ts<=p['quote_at']:continue
                p.update(last_price=q['price'],quote_at=ts,valuation_blocked=False)
                if prev is None:
                    issues.append(p['code']+'：交易日序列不可核验，保留持仓并等待')
                    continue
                module=ENTRY_RULES.get(p['plan'].get('entry_mode'))
                if module:
                    context=observations[p['code']].get('minutes',[]) if module is C else rows
                    managed=module.manage(p,context,min(now,ts))
                    p['stop']=max(p['stop'],managed['stop'])
                    reason='stop' if q['price']<=p['stop'] else 'target' if finite(p.get('target')) and q['price']>=p['target'] else managed['exit_reason']
                    if not reason and module is C:
                        daily_position=dict(p,target=float('inf'))
                        reason=self.exit_reason(daily_position,q,rows)
                else:reason=self.exit_reason(p,q,rows)
                if prepare_only:continue
                if (self.source==SOURCE and reason=='target'
                        and q.get('day_low')==q.get('day_high')==q['upper_limit']):
                    book=limit_up_book(q)
                    if book is not None:
                        p['last_limit_up_book']=book
                        p['limit_up_take_profit']=True
                if self.source==SOURCE and p.get('limit_up_take_profit'):
                    review=p.get('limit_up_review',{})
                    valid_review=review.get('date')==prev
                    if reason in (None,'target'):
                        if valid_review and review.get('action')=='sell':
                            reason='target_after_limit_up'
                        else:
                            p['exit_status']=('上一交易日复核继续持有，等今天收盘' if valid_review else '等收盘复核涨停封单')
                            continue
                if day(ts)<=p['entry_day']:
                    if reason:s['note']='T+1锁定：当前触发退出条件，当日新买不能卖出；后续重新核验策略'
                    continue
                if not reason:continue
                bid=q.get('bid')
                if not finite(bid) or bid<=q['lower_limit']:issues.append(p['code']+'：跌停或买一缺失，无法模拟卖出');continue
                price=self.fill(bid,False,p['costs'])
                if not q['lower_limit']<=price<=q['upper_limit']:issues.append(p['code']+'：滑点后卖价超涨跌停，等待');continue
                notional=money(price*p['shares']);fees=self.costs(notional,False,p['costs']);net=money(notional-fees['total']-p['entry_price']*p['shares']-p['entry_fee'])
                trade=dict(code=p['code'],name=p['name'],shares=p['shares'],entry_at=p['entry_at'],exit_at=ts,
                    entry_price=p['entry_price'],exit_price=price,signal_date=p['signal_date'],stop=p['stop'],target=p['target'],
                    entry_costs=p['entry_costs'],exit_costs=fees,fees=money(p['entry_fee']+fees['total']),net_pnl=net,
                    return_pct=net/(p['entry_price']*p['shares']+p['entry_fee'])*100,reason=reason,plan=p['plan'],config=p['costs'])
                if 'last_limit_up_book' in p:
                    trade['last_limit_up_book']=p['last_limit_up_book']
                if p.get('limit_up_review'):
                    trade['limit_up_review']=p['limit_up_review']
                s['cash']=money(s['cash']+notional-fees['total']);s['fees']=money(s['fees']+fees['total']);s['realized_pnl']=money(s['realized_pnl']+net)
                s['total_trades']+=1;s['winning_trades']+=net>0;s['trades'].append(trade);s['positions'].remove(p)
                s['note']='已按T+1与策略条件模拟卖出：'+p['code']
            if not s['enabled']:s['pending']={};s['error']='；'.join(issues) or None;return
            active={p['code'] for p in plans};s['pending']={k:v for k,v in s['pending'].items() if k in active}
            for plan in plans:
                code=plan['code']
                if any(p['code']==code for p in s['positions']) or plan['key'] in s['used_keys']:
                    plan_status[code]='本计划已使用' if plan['key'] in s['used_keys'] else '账户已有该股持仓'
                    continue
                if len(s['positions'])>=cfg['max_positions']:
                    plan_status[code]='已达最大持仓数'
                    continue
                if code not in checked:
                    plan_status[code]=quote_issues.get(code,'等待有效报价')
                    continue
                q,rows=checked[code];ask=q.get('ask');name=q.get('name','')
                if self.source==SOURCE and plan['strategy_rule']=='volume_breakout':
                    quote_time=datetime.fromtimestamp(q['quote_at']/1000,BJ)
                    if quote_time.hour*60+quote_time.minute<9*60+35:
                        plan_status[code]='放量突破计划等待首根5分钟K线结束'
                        s['pending'].pop(code,None)
                        continue
                excluded_group=paper_entry_exclusion(code,name) if self.source==SOURCE else None
                if excluded_group:
                    plan_status[code]='新买入范围排除'+excluded_group
                    s['pending'].pop(code,None)
                    continue
                if self.source==SOURCE and rows[-1]['close'] >= SELECTION_PRICE_CEILING:
                    plan_status[code]=f'信号日收盘达到{SELECTION_PRICE_CEILING}元'
                    s['pending'].pop(code,None)
                    continue
                if 'ST' in name.upper() or '退' in name or rows[-1]['date']!=prev or abs(rows[-1]['close']-plan['signal_close'])>.011:
                    plan_status[code]='股票风险标记或信号日日线口径不符'
                    continue
                execution_key=plan['key']
                module=ENTRY_RULES.get(plan.get('entry_mode'))
                if module:
                    decision=module.assess(plan,observations[code].get('minutes',[]),min(now,q['quote_at']))
                    if not decision['ready']:
                        plan_status[code]=decision['reason']
                        s['pending'].pop(code,None);issues.append(code+'：'+decision['reason']);continue
                    plan=dict(plan,**{k:v for k,v in decision.items() if k not in ('ready','reason')})
                    execution_key+=':'+decision['signal_id']
                if not buy_interval_has_room(plan['lower'],plan['upper'],q['lower_limit'],q['upper_limit'],cfg['slippage_ticks']):
                    plan_status[code]='当日涨跌停范围内无可执行买价'
                    s['pending'].pop(code,None)
                    continue
                if not finite(ask) or not plan['lower']<=ask<=plan['upper'] or ask>=q['upper_limit']:
                    plan_status[code]='卖一缺失或触及涨停' if not finite(ask) or ask>=q['upper_limit'] else '卖一未进入买入区间'
                    s['pending'].pop(code,None);continue
                price=self.fill(ask,True,cfg)
                if not plan['lower']<=price<=plan['upper'] or not q['lower_limit']<price<q['upper_limit']:
                    plan_status[code]='计入滑点后的买价超出计划或涨跌停限制'
                    s['pending'].pop(code,None);continue
                pending=s['pending'].get(code);ts=q['quote_at']
                plan_status[code]='已到价，等待后续新报价'
                if not pending or pending['key']!=execution_key:
                    s['pending'][code]=dict(key=execution_key,quote_at=ts,observed_at=now);continue
                if prepare_only:continue
                if ts<=max(pending['quote_at'],pending['observed_at'],s['activated_at']):continue
                budget=min(cfg['per_stock_budget']*plan.get('budget_factor',1.),s['cash'])
                shares=min(100000,int(budget/price/100)*100)
                risk_budget=None
                if module:
                    equity=s['cash']+sum(p['shares']*p['last_price'] for p in s['positions'])
                    risk_budget=equity*module.RISK_FRACTION
                    stop_fill=self.fill(plan['stop'],False,cfg)
                    shares=min(shares,int(risk_budget/max(price-stop_fill,.01)/100)*100)
                while shares>=minimum_shares(code):
                    fees=self.costs(money(price*shares),True,cfg)
                    risk=money(shares*(price-stop_fill)+fees['total']+self.costs(money(stop_fill*shares),False,cfg)['total']) if risk_budget is not None else 0
                    if price*shares+fees['total']<=budget and (risk_budget is None or risk<=risk_budget):break
                    shares-=100
                if shares<minimum_shares(code):
                    plan_status[code]='预算或风险上限不足以覆盖最小买入股数及费用'
                    issues.append(code+'：'+plan_status[code]);continue
                required_rr=M.net_rr(plan['strategy_version']) if module is M else getattr(module,'MIN_NET_RR',0) if module else 0
                if required_rr or (module is M and required_rr is not None):
                    target_fill=self.fill(plan['target'],False,cfg)
                    net_reward=money((target_fill-price)*shares-fees['total']-self.costs(money(target_fill*shares),False,cfg)['total'])
                    stress=dict(cfg)
                    for field in ('commission_rate','min_commission','transfer_rate','stamp_rate','slippage_ticks'):stress[field]*=2
                    stress_entry=money(price+cfg['slippage_ticks']*.01)
                    stress_exit=self.fill(plan['target'],False,stress)
                    stress_reward=money((stress_exit-stress_entry)*shares-self.costs(money(stress_entry*shares),True,stress)['total']-self.costs(money(stress_exit*shares),False,stress)['total'])
                    if (required_rr==0 and stress_reward<=0) or (required_rr and net_reward<risk*required_rr):
                        plan_status[code]='双倍成本后的净目标空间不足' if required_rr==0 else '净目标空间不足以覆盖止损风险'
                        s['pending'].pop(code,None);issues.append(code+'：'+plan_status[code]);continue
                    plan.update(estimated_net_reward=net_reward,paired_expected_net_reward=stress_reward,net_risk_reward=net_reward/risk if risk>0 else 0)
                if risk_budget is not None:plan.update(estimated_stop_risk=risk,risk_budget=risk_budget)
                s['cash']=money(s['cash']-price*shares-fees['total']);s['fees']=money(s['fees']+fees['total'])
                s['positions'].append(dict(code=code,name=name,shares=shares,entry_price=price,entry_at=ts,entry_day=day(ts),
                    entry_fee=fees['total'],entry_costs=fees,costs=dict(cfg,exit_ma=plan.get('exit_ma',cfg['exit_ma'])),signal_date=plan['signal_date'],plan=deepcopy(plan),
                    stop=plan['stop'],target=plan['target'],last_price=q['price'],quote_at=ts,valuation_blocked=False))
                s['used_keys'].append(plan['key']);s['pending'].pop(code,None);s['note']='计划到价，已按后续新报价模拟买入：'+code
                plan_status[code]='已模拟买入'
            s['error']='；'.join(issues) or None
            if not plans and not s['positions']:s['note']='没有可执行策略候选，等待合格盘后名单；不使用观察池买入'


class ASharePaperRunner:
    def __init__(self,account,load_radar=load_radar,refresh=refresh_radar,fetch=None,calendar=market_calendar,renew=None,*,scan_scope=None,close_quotes=A.fetch_quotes):
        self.account=account;self.load_radar=load_radar;self.refresh=refresh;self.fetch=fetch;self.calendar=calendar
        self.error=None;self.lock=threading.Lock();self.thread=None;self.stop_event=threading.Event()
        self.last_tick_at=None
        self.renew=renew
        self.scan_scope=scan_scope
        self.close_quotes=close_quotes
    def tick(self,now=None):
        explicit_now=now is not None
        now=milliseconds() if now is None else now;s=self.account.snapshot(now=now);self.error=None
        self.last_tick_at=now
        if not s['enabled'] and not s['positions']:self.error=None;return
        local=datetime.fromtimestamp(now/1000,BJ)
        try:radar=self.load_radar()
        except (ValueError,OSError):radar={}
        if not session(now):
            review_codes=[p['code'] for p in s['positions'] if p.get('limit_up_checked_date')!=day(now)]
            if review_codes and local.weekday()<5 and local.hour*60+local.minute>=905:
                try:self.account.review_limit_up_exits(self.close_quotes(review_codes),now)
                except (ValueError,OSError) as exc:self.error='收盘封单复核失败：'+str(exc)[:140]
            retry_due=s.get('scan_error') and now>=s.get('scan_retry_after',0)
            revision_due=(s.get('scan_entry_revision')!=scan_revision() or s.get('scan_plan_revision')!=SETUP_PLAN_REVISION or s.get('scan_market_policy')!=FIXED_BUDGET_POLICY or s.get('scan_continuation_enabled') is not C.RELEASED or s.get('scan_reversal_enabled',False)!=(M.RELEASED or M.PAPER_TRIAL) or (self.scan_scope and (s.get('candidate_snapshot') or {}).get('universe_scope')!=self.scan_scope)) and not s.get('scan_error')
            if s['enabled'] and local.weekday()<5 and local.hour*60+local.minute>=910 and (s['scan_attempt_day']!=day(now) or retry_due or revision_due):
                with self.account.transaction() as state:state['scan_attempt_day']=day(now)
                try:
                    if radar.get('signal_date')!=day(now) or radar.get('data_ready') is False or radar.get('entry_revision')!=scan_revision() or radar.get('plan_revision')!=SETUP_PLAN_REVISION or radar.get('market_policy')!=FIXED_BUDGET_POLICY or radar.get('continuation_enabled') is not C.RELEASED or radar.get('oversold_reversal_enabled',False)!=(M.RELEASED or M.PAPER_TRIAL) or (self.scan_scope and radar.get('universe_scope')!=self.scan_scope):radar=self.refresh()
                    if self.scan_scope and radar.get('universe_scope')!=self.scan_scope:
                        raise ValueError('盘后名单缺少沪深全市场扫描标记')
                    effective=now if explicit_now else milliseconds()
                    approved_plans(radar,day(effective),effective+1)
                    renewal_error=None
                    if self.renew and s.get('candidate_snapshot',{}).get('strategy_candidates'):
                        try:radar=dict(radar,renewed_candidates=self.renew(s,radar,effective+1))
                        except (ValueError,TypeError,KeyError,OSError) as exc:renewal_error='续期复核失败：'+str(exc)[:150]
                    with self.account.transaction(radar_archive=radar) as state:
                        snapshot={k:deepcopy(radar.get(k)) for k in RADAR_ARCHIVE_FIELDS}
                        state.update(candidate_snapshot=snapshot,plan_date=radar.get('signal_date'),scan_error=None,scan_retry_after=0,scan_entry_revision=scan_revision(),scan_plan_revision=SETUP_PLAN_REVISION,scan_market_policy=FIXED_BUDGET_POLICY,scan_continuation_enabled=C.RELEASED,scan_reversal_enabled=M.RELEASED or M.PAPER_TRIAL,note='盘后候选已归档，等待下一交易日计划到价/反转确认')
                        state['renewal_error']=renewal_error
                except Exception as exc:
                    with self.account.transaction() as state:
                        state.update(scan_error=str(exc)[:180],scan_retry_after=now+15*60*1000)
            return
        try:calendar=self.calendar(day(now))
        except Exception as exc:calendar=[];self.error=str(exc)[:180]
        prev=previous_session(calendar,now)
        if prev:
            archived=s.get('candidate_snapshot') or {}
            if archived.get('signal_date')==prev and archived.get('renewed_candidates'):
                radar=archived
            try:approved_plans(radar,prev,now)
            except (ValueError,TypeError,KeyError):radar=s.get('candidate_snapshot') or radar
        codes={p['code'] for p in s['positions']}
        minute_codes={p['code'] for p in s['positions'] if (p.get('plan') or {}).get('entry_mode')=='continuation'}
        if s['enabled'] and prev:
            try:
                plans=approved_plans(radar,prev,now)
                codes.update(p['code'] for p in plans)
                minute_codes.update(p['code'] for p in plans if p.get('entry_mode') in ('continuation','oversold_reversal'))
            except (ValueError,TypeError,KeyError):pass
        data=(self.fetch(sorted(codes)) if self.fetch else fetch_observations(sorted(codes),minute_codes=minute_codes)) if codes else {}
        self.account.step(radar,calendar,data,now=now if explicit_now else milliseconds())
    def start(self):
        with self.lock:
            if self.thread is None:
                try:self.account.recover()
                except (ValueError,OSError,sqlite3.Error) as exc:self.error=str(exc)[:180];return
                self.thread=threading.Thread(target=self.run,daemon=True,name='a-share-paper');self.thread.start()
    def run(self):
        while not self.stop_event.is_set():
            try:self.tick()
            except Exception as exc:self.error=str(exc)[:180]
            self.stop_event.wait(15)
    def snapshot(self,include_all_trades=False):
        s=self.account.snapshot(include_all_trades=include_all_trades)
        s['configured_scan_scope']=self.scan_scope
        if include_all_trades:
            s['candidate_archives']=self.account.candidate_archives()
        try:
            r=self.load_radar();s['source_plan_date']=r.get('signal_date');s['source_candidate_count']=len(r.get('strategy_candidates',[]));s['market_label']=r.get('market_label')
            if r.get('market_policy')==MARKET_BUDGET_POLICY and r.get('market_pass') is False:
                s['market_label']='沪深300未站上MA20（回踩使用原单票预算）'
            s['source_data_ready']=r.get('data_ready');s['source_exclusion_summary']=r.get('exclusion_summary',{})
            archived=s.get('candidate_snapshot') or {}
            if archived.get('signal_date')==s['source_plan_date']:
                s['source_renewed_count']=len(archived.get('renewed_candidates') or [])
            s['source_diagnostics']=radar_diagnostics(r)
            s['source_continuation_count']=r.get('continuation_count',0);s['source_entry_revision']=r.get('entry_revision')
            s['source_continuation_enabled']=r.get('continuation_enabled',False)
            s['source_reversal_count']=r.get('reversal_count',0);s['source_reversal_enabled']=r.get('oversold_reversal_enabled',False)
            s['source_reversal_paper_trial']=r.get('oversold_reversal_paper_trial',False)
        except (ValueError,OSError,TypeError):s['source_plan_date']=None;s['source_candidate_count']=0
        return dict(s,runner_error=self.error,runner_alive=bool(self.thread and self.thread.is_alive()),runner_last_tick_at=self.last_tick_at,
                    active_plan_revision=SETUP_PLAN_REVISION,active_market_policy=FIXED_BUDGET_POLICY,
                    active_carry_policy=CARRY_POLICY if self.renew else None,
                    focus_price=FOCUS_PRICE,
                    focus_distance_pct=FOCUS_DISTANCE_PCT,
                    active_entry_revision=M.active_version() if M.RELEASED or M.PAPER_TRIAL else T.ENTRY_REVISION if T.RELEASED else C.ENTRY_REVISION if C.RELEASED else 'a-setups-v2',
                    continuation_released=C.RELEASED,trend_reclaim_released=T.RELEASED,oversold_reversal_released=M.RELEASED,oversold_reversal_paper_trial=M.PAPER_TRIAL)


ACCOUNT=ASharePaperAccount(Path(__file__).parent/'cache'/'a-share-paper.sqlite3')
RUNNER=ASharePaperRunner(ACCOUNT,renew=prepare_renewals,scan_scope=FULL_MARKET_SCOPE)
