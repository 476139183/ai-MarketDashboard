"""Completed-month direction and five-session daily research labels, never orders."""
from datetime import date
from math import isfinite
import json,re
from urllib.request import Request,urlopen
from urllib.parse import urlencode

VERSION='a-monthly-daily-week-v1'
HORIZON=5


def daily_week_setup(daily_rows,monthly,as_of):
    from stock_setups import valid_bars,cent
    result=dict(version=VERSION,state='wait_monthly_trend',horizon_trading_days=5,
                decision_period='daily_close',execution_enabled=False,reason=monthly.get('reason','等待已完成月线上行'))
    if monthly.get('state')!='up' or not monthly.get('completed_only'):return result
    rows=[r for r in daily_rows if r.get('date','')<=as_of]
    result.update(state='wait_daily_setup',reason='等待月线上行中的日线缩量回踩与收复')
    if len(rows)<60 or rows[-1]['date']!=as_of or not valid_bars(rows):return result
    rows=[dict(r,**{k:float(r[k]) for k in ('open','high','low','close','volume')}) for r in rows]
    if sum(r['close']*r['volume'] for r in rows[-20:])/20<5e7:
        return dict(result,reason='近20日估算成交额不足5000万元')
    c=[float(r['close']) for r in rows];v=[float(r['volume']) for r in rows]
    ma5=sum(c[-5:])/5;ma10=sum(c[-10:])/10;ma20=sum(c[-20:])/20
    atr=sum(max(b['high']-b['low'],abs(b['high']-a['close']),abs(b['low']-a['close'])) for a,b in zip(rows[-15:-1],rows[-14:]))/14
    if atr<=0:return result
    last=rows[-1];change=c[-1]/c[-2]-1
    if not (ma20*.98<=c[-1]<=ma20+atr and c[-1]>ma5>sum(c[-6:-1])/5 and
            c[-1]>c[-2] and c[-1]>=last['open'] and 0<change<=.05):return result
    if not (min(r['low'] for r in rows[-5:-1])<=max(ma10,ma20)+.25*atr and
            sum(v[-4:-1])/3<=sum(v[-21:-1])/20 and
            sum(v[-6:-1])/5<=v[-1]<=sum(v[-21:-1])/20*3):return result
    lower,upper=cent(c[-1]-.5*atr,True),cent(c[-1]+.25*atr)
    stop=cent(min(r['low'] for r in rows[-5:])-.25*atr)
    if not 0<stop<lower<upper or upper-lower<.009999 or (upper-stop)/upper>.08:return result
    result.update(state='candidate',reason='已完成月线上行，日线回踩后收复且量能恢复',
                  lower=lower,upper=upper,stop=stop,atr14=atr,rule='monthly_trend_daily_pullback')
    return result


def fetch_monthly(code,cache_dir,expected_last_day):
    if not re.fullmatch(r'(?:60[0135]|688|00[0-3]|30[01])\d{3}',code):raise ValueError('该月线源只接入沪深普通A股')
    path=cache_dir/(code+'.json')
    if path.exists():
        try:
            rows=json.loads(path.read_text())
            if any(r.get('date')==expected_last_day for r in rows):return rows
        except (ValueError,TypeError,AttributeError):pass
    symbol=('sh' if code.startswith(('60','688')) else 'sz')+code
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'+urlencode({'param':symbol+',month,,,36,'})
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=10) as response:payload=json.load(response)
    raw=payload.get('data',{}).get(symbol,{}).get('month')
    if payload.get('code')!=0 or not raw:raise ValueError('未取得未复权月线，不用复权或日线冒充')
    rows=[dict(date=r[0],open=float(r[1]),close=float(r[2]),high=float(r[3]),low=float(r[4]),volume=float(r[5])*100) for r in raw]
    if not any(r['date']==expected_last_day for r in rows):raise ValueError('月线未更新到上一完整月末')
    cache_dir.mkdir(parents=True,exist_ok=True);temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(rows));temporary.replace(path)
    return rows


def _number(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and isfinite(value) and value>0


def monthly_context(months,as_of,calendar,daily_rows=()):
    result=dict(version=VERSION,state='unavailable',completed_only=True,execution_enabled=False)
    date.fromisoformat(as_of)
    ordinal=int(as_of[:4])*12+int(as_of[5:7])-2
    keys=[f'{n//12:04d}-{n%12+1:02d}' for n in range(ordinal-6,ordinal+1)]
    closed=[r for r in months if r.get('date','')[:7]<as_of[:7]]
    if len({r['date'][:7] for r in closed})!=len(closed):
        return dict(result,reason='月线月份重复')
    mapped={r['date'][:7]:r for r in closed}
    ends={d[:7]:d for d in sorted(calendar) if d[:7]<as_of[:7]}
    if any(k not in mapped or k not in ends for k in keys):
        return dict(result,reason='至少需要连续7根完整月线及对应交易日历')
    rows=[mapped[k] for k in keys]
    if any(r['date']!=ends[k] for r,k in zip(rows,keys)):
        return dict(result,reason='月线没有落在已核验月份最后交易日')
    for r in rows:
        if not all(_number(r.get(k)) for k in ('open','high','low','close')) or not r['low']<=min(r['open'],r['close'])<=max(r['open'],r['close'])<=r['high']:
            return dict(result,reason='月线价格无效')
    days={r['date']:r for r in daily_rows if r.get('date','')<=as_of}
    if any(r['date'] in days and (not _number(days[r['date']].get('close')) or abs(days[r['date']]['close']-r['close'])>.011) for r in rows):
        return dict(result,reason='未复权月线与日线月末收盘不一致')
    c=[r['close'] for r in rows];ma3=sum(c[-3:])/3;ma6=sum(c[-6:])/6
    previous3=sum(c[-4:-1])/3;previous6=sum(c[-7:-1])/6
    state='up' if c[-1]>ma3>ma6 and ma6>previous6 else 'recovering' if c[-1]>ma3>previous3 else 'pullback' if ma6>previous6 else 'weak'
    return dict(result,state=state,completed_through=rows[-1]['date'],ma3=ma3,ma6=ma6,
                previous_ma6=previous6,close=c[-1],return3_pct=(c[-1]/c[-4]-1)*100,
                reason=dict(up='已完成月线价格及均线同向上行',recovering='月线修复，长期方向尚未同向',pullback='月线均线仍上行，价格处于回落',weak='月线方向偏弱')[state])


def five_day_outcome(daily_rows,signal_date,calendar,fee_rate=.0015,slippage=.01):
    """Close-profit opportunity and later-open execution are deliberately separate."""
    result=dict(version=VERSION,horizon_trading_days=HORIZON,complete_5=False,execution_verified=False)
    if signal_date not in calendar:return dict(result,reason='缺少信号交易日')
    index=calendar.index(signal_date);dates=calendar[index+1:index+6]
    mapped={r['date']:r for r in daily_rows}
    if len(dates)!=5 or any(d not in mapped for d in dates):return dict(result,reason='后续5个交易日未完整，不计为亏损')
    rows=[mapped[d] for d in dates]
    if any(not _number(r.get(k)) for r in rows for k in ('open','close')):return dict(result,reason='后续价格无效')
    entry=rows[0]['open']+slippage
    def net(price):return ((price-slippage)*(1-fee_rate)/(entry*(1+fee_rate))-1)*100
    closes=[net(r['close']) for r in rows]
    profitable=next((d for d,v in zip(dates[1:],closes[1:]) if v>0),None)
    decision=next((d for d,v in zip(dates,closes) if v>0),None)
    def next_open(day):
        n=calendar.index(day)+1
        if n>=len(calendar):return None
        row=mapped.get(calendar[n])
        return net(row['open']) if row and _number(row.get('open')) else None
    return dict(result,complete_5=True,entry_date=dates[0],entry_price=entry,fifth_day=dates[-1],
                fifth_close_net_pct=closes[-1],ever_profitable_close_after_t1=bool(profitable),
                first_profitable_close=profitable,first_profit_next_open_net_pct=next_open(profitable) if profitable else None,
                first_daily_profit_signal_close=decision,first_daily_profit_next_open_net_pct=next_open(decision) if decision else None,
                fifth_close_next_open_net_pct=next_open(dates[-1]),
                max_sellable_close_net_pct=max(closes[1:]),min_close_net_pct=min(closes),
                label_cost_per_side=fee_rate,slippage_per_side=slippage)
