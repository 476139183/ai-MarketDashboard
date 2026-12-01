"""Freeze one historical selection, then reveal future bars for review only."""
import argparse,ast,csv,gzip,hashlib,json,re,sys
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'markets/a'),str(ROOT)]
import importlib.util
_frozen_path=ROOT/'docs/reports/a-month-trends-2026-11-20/frozen_strength_v3.py'
_spec=importlib.util.spec_from_file_location('frozen_strength_v3',_frozen_path)
G=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(G)
import stock_setups as S
from strategy import classify

def run(sample_path,universe_path,out,signal='2026-10-20',end='2026-11-19'):
    x=json.load(gzip.open(sample_path,'rt'));u=json.loads(universe_path.read_text())
    assert u['as_of']==signal,'Require the historical universe, not a current replacement'
    calendar=[b['date'] for b in x['benchmark'] if b['date']<=end];ci={d:i for i,d in enumerate(calendar)}
    assert signal in ci and end in ci
    next_day=calendar[ci[signal]+1];stocks=[];excluded=Counter()
    for row in u['stocks']:
        raw=row['code'];code=raw.split('.')[-1];name=row['code_name']
        if not re.fullmatch(r'(?:60[0135]|688|00[0-3]|30[01])\d{3}',code):excluded['非沪深普通A股']+=1;continue
        try:symbol,board=classify(raw)
        except ValueError:excluded['代码与交易所不匹配']+=1;continue
        if 'ST' in name.upper() or '退' in name:excluded['历史当日名称风险']+=1;continue
        stocks.append(dict(code=code,name=name,board=board,exchange=symbol[:2].upper(),trade_status=row['tradeStatus']))
    def freeze(histories):
        rows=[]
        required=calendar[ci[signal]-59:ci[signal]+1]
        for stock in stocks:
            prefix=[b for b in histories.get(stock['code'],[]) if b['date']<=signal]
            if stock['trade_status']!='1':result=dict(stage='historical_suspended',patterns=[],reason='历史当日交易状态非交易')
            elif len(prefix)<60 or [b['date'] for b in prefix[-60:]]!=required:result=dict(stage='data',patterns=[],reason='不足连续60根市场日线')
            else:result=G.evaluate(stock,prefix,signal)
            setups=S.evaluate_setups(prefix) if result['stage'] not in ('data','historical_suspended') else []
            chosen=S.selected_setup(setups)
            rows.append(dict(**stock,**result,legacy_plan_ready=bool(chosen and chosen['plan']['plan_ready'])))
        return rows
    frozen=freeze(x['histories'])
    # Freeze these identifiers before reading any later outcome or constructing entry events.
    candidates=[r for r in frozen if (r.get('trend_context') or {}).get('state')=='entry_confirmed']
    candidates.sort(key=lambda r:(-r['metrics']['return20'],-r['metrics']['avg_turnover20'],r['code']))
    frozen_digest=hashlib.sha256(json.dumps(frozen,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    perturbed=dict(x['histories'])
    for row in candidates[:5]:
        perturbed[row['code']]=[dict(b,**{k:b[k]*37 for k in ('open','high','low','close')}) if b['date']>signal else b for b in x['histories'][row['code']]]
    suffix_invariant=frozen==freeze(perturbed)
    assert suffix_invariant,'Future price perturbation changed historical selection'
    prefix_only_invariant=frozen==freeze({code:[b for b in rows if b['date']<=signal] for code,rows in x['histories'].items()})
    assert prefix_only_invariant,'Removing all future bars changed historical selection'
    out.mkdir(parents=True,exist_ok=True)
    (out/'frozen-selection.json').write_text(json.dumps(dict(signal_date=signal,source=u['source'],rule_version=G.VERSION,frozen_digest=frozen_digest,rows=frozen),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    # From here onward it is permitted to reveal the following bars for execution proxies/outcomes.
    events=[];reviews=[]
    for rank,row in enumerate(candidates,1):
        code=row['code'];ctx=row['trend_context'];future={b['date']:b for b in x['histories'][code] if signal<b['date']<=end}
        n=future.get(next_day);last=future.get(end)
        review=dict(rank=rank,code=code,name=row['name'],rule=ctx['rule'],signal_close=row['close'],return20=row['metrics']['return20'],volume_ratio=row['metrics']['volume_ratio'],lower=ctx['lower'],upper=ctx['upper'],stop=ctx['stop'],next_open=n['open'] if n else None,end_close=last['close'] if last else None,signal_to_end_pct=(last['close']/row['close']-1)*100 if last else None)
        reason=None;price=round(n['open']+.01,2) if n else None;lim=.2 if row['board'] in ('科创板','创业板') else .1
        if not n:reason='次日日线缺失'
        elif n['volume']<=0 or n['high']==n['low']:reason='次日成交条件不能核验（含一字日）'
        elif n['open']>=row['close']*(1+lim*.95) or n['open']<=row['close']*(1-lim*.95):reason='次日开盘接近估算涨跌停'
        elif not ctx['lower']<=price<=ctx['upper']:reason='次日开盘含滑点超出冻结区间'
        else:
            events.append(dict(code=code,name=row['name'],signal_date=signal,entry_date=next_day,entry_price=price,lower=ctx['lower'],upper=ctx['upper'],stop=ctx['stop'],rule=ctx['rule'],return20=row['metrics']['return20'],turnover=row['metrics']['avg_turnover20']))
        review['opening_proxy_reason']=reason or '开盘价格代理符合区间';reviews.append(review)
    # Load just the existing model functions, without its report-writing top-level side effects.
    engine_path=ROOT/'docs/reports/a-month-trends-2026-11-20/portfolio.py'
    tree=ast.parse(engine_path.read_text());functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('fee','limit','run')]
    model_sample=dict(x,start=signal,end=end);meta={r['code']:r for r in stocks}
    env=dict(sample=model_sample,data=dict(events=events),meta=meta,bars={c:{b['date']:b for b in rs} for c,rs in x['histories'].items()},cal=calendar,ci=ci,Counter=Counter,defaultdict=defaultdict)
    exec(compile(ast.Module(body=functions,type_ignores=[]),str(engine_path),'exec'),env)
    portfolio=env['run']();picked={p['code'] for p in portfolio['trades']+portfolio['open_positions']}
    for review in reviews:
        independent=env['run'](eligible_codes={review['code']});pos=independent['trades']+independent['open_positions'];t=pos[0] if pos else None
        review.update(portfolio_picked=review['code'] in picked,independent_entry_price=t['entry_price'] if t else None,independent_exit_date=t.get('exit_date') if t else None,independent_exit_price=t.get('exit_price') if t else None,independent_exit_reason=t.get('reason') if t else None,independent_net_pnl=(t['net_pnl'] if 'net_pnl' in t else round((t['last_price']-t['entry_price'])*t['qty']-t['entry_fee'],2)) if t else None,independent_qty=t['qty'] if t else None,independent_status=('已平仓' if 'net_pnl' in t else '期末持仓，仅估值') if t else ('预算或风险不够最小股数' if review['opening_proxy_reason']=='开盘价格代理符合区间' else '未入场'))
        review['after_entry_to_end_pct']=(review['end_close']/t['entry_price']-1)*100 if t and review['end_close'] else None
    benchmark=[b for b in x['benchmark'] if b['date']<=signal];c=[b['close'] for b in benchmark];market_pass=c[-1]>sum(c[-20:])/20
    summary=dict(signal_date=signal,next_day=next_day,end=end,universe_records=len(u['stocks']),historical_eligible=len(stocks),excluded=dict(excluded),stages=dict(Counter(r['stage'] for r in frozen)),legacy_shape_plan_ready=sum(r['legacy_plan_ready'] for r in frozen),legacy_index_allowed=market_pass,legacy_index_bias_pct=(c[-1]/(sum(c[-20:])/20)-1)*100,legacy_after_market_count=0 if not market_pass else None,old_pattern_matches=sum(r['stage']=='matched' for r in frozen),trend_structures=sum((r.get('trend_context') or {}).get('active',False) for r in frozen),new_research_candidates=len(candidates),next_open_in_zone=len(events),individually_fundable=sum(r['independent_entry_price'] is not None for r in reviews),prefix_only_invariance_passed=prefix_only_invariant,suffix_invariance_passed=suffix_invariant,frozen_digest=frozen_digest,sample_sha256=hashlib.sha256(sample_path.read_bytes()).hexdigest(),universe_sha256=hashlib.sha256(universe_path.read_bytes()).hexdigest(),engine_sha256=hashlib.sha256(engine_path.read_bytes()).hexdigest(),reviews=reviews,portfolio=portfolio,limitations=['历史证券名单来自指定日期，信号仅消费该日及以前价格；当前算法在该日之后开发，仍是事后反事实复盘，不是严格样本外验证。','没有10月20日真实热榜100只、流通市值及当时账户配置归档；原账户仅核验指数闸门，不冒充完整历史账户复现。','次日开盘代理及日线保护成交不能验证真实盘口；一字日和成交量过滤含整根日线信息，仅作保守可执行性代理。','后续历史ST、停牌及真实涨跌停价与公司行动不完整，未复权数据不代表总回报。','单只独立结果不相加作为组合收益，组合只取冻结名单、最多3仓，不在后续日期增加新候选。','所有研究均不修改现有账户、参数、持仓及启用状态。'])
    (out/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    with (out/'stock-review.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(reviews[0]));w.writeheader();w.writerows(reviews)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('reviews','portfolio','limitations')},ensure_ascii=False,indent=2))
    print('PORTFOLIO',json.dumps({k:portfolio[k] for k in ('return_pct','max_close_drawdown_pct','closed_trades','winning_trades','rejected')},ensure_ascii=False))
    for r in reviews[:12]:print('REVIEW',json.dumps(r,ensure_ascii=False))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--sample',type=Path,default=ROOT/'.cache/a-month-entry-study-2026-11-20/sample.json.gz');p.add_argument('--universe',type=Path,default=ROOT/'.cache/a-asof-2026-10-20/universe.json');p.add_argument('--output',type=Path,default=Path(__file__).parent);a=p.parse_args();run(a.sample,a.universe,a.output)
