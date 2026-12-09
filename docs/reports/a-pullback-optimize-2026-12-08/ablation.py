"""Exploratory setup-family ablation; preserve all other archived execution rules."""
from study import *
if __name__=='__main__':
    s=json.load(gzip.open(CACHE/'sample.json.gz','rt'));by_day,daily,archives=prepare(s)
    subset={d:dict(a,strategy_candidates=[r for r in a['strategy_candidates'] if r['trade_plan'].get('strategy_rule')!='volume_breakout']) for d,a in archives.items()}
    results={}
    for label,start,end,stress in [('whole','2026-11-26','2026-12-08',False),('early','2026-11-26','2026-12-04',False),('late','2026-12-07','2026-12-08',False),('double_cost','2026-11-26','2026-12-08',True)]:
        r=run(s,(by_day,daily,subset),'base',start,end,stress)
        results[label]=r
        print(label,r['buys'],r['summary']['closed_trades'],round(r['summary']['return_pct'],4),round(r['summary']['max_drawdown_pct'],4),r['counts'],flush=True)
    (OUT/'ablation-results.json').write_text(json.dumps(dict(execution_enabled=False,profile='without_volume_breakout',results=results),ensure_ascii=False,indent=2))
