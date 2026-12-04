(() => {
  'use strict';
  const el=id=>document.getElementById(id);
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num=value=>Number.isFinite(value)?value.toLocaleString('zh-CN',{maximumFractionDigits:4}):'—';
  const stamp=value=>Number.isFinite(value)?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'未提供';
  const fields=['per_stock_budget','max_positions','exit_ma','slippage_ticks','commission_rate','min_commission','transfer_rate','stamp_rate'];
  const ratios=['commission_rate','transfer_rate','stamp_rate'];
  const reasons={stop:'结构止损',target:'计划止盈',target_after_limit_up:'收盘复核 · 次日止盈',ma10_exit:'完整日线跌破退出均线',continuation_structure_exit:'两根完整15分钟线失守突破位与均价',oversold_reversal_failed:'完整日线失守原反转低点',oversold_reversal_recovered:'短期超跌已经修复'};
  const modeName=p=>({continuation:'强势延续',trend_reclaim:'趋势回踩收复',oversold_reversal:'超跌反转'}[p?.entry_mode]||'回踩计划');
  let state=null,busy=false,dirty=false,formLoaded=false,timer,controller;
  function locks(verified=true){
    const editable=verified&&state&&!state.enabled&&!state.positions.length&&!busy;
    for(const key of fields)el('ap-'+key).disabled=!editable;
    el('ap-save').disabled=!editable;
    el('ap-refresh').disabled=busy;
    el('ap-toggle').disabled=busy||!verified||!state||(!state.enabled&&dirty);
  }
  function fillForm(){
    for(const key of fields)el('ap-'+key).value=ratios.includes(key)?state.config[key]*100:state.config[key];
    formLoaded=true;
  }
  function render(){
    el('ap-toggle').textContent=state.enabled?'暂停新买入':'启用A股自动模拟';
    const age=Date.now()-state.runner_last_tick_at;
    const live=state.runner_alive===true&&Number.isFinite(state.runner_last_tick_at)&&age>=0&&age<120000;
    el('ap-running').textContent=(state.enabled||state.positions.length)&&!live?'后台心跳待核实 · 账户启用状态不代表正在执行':state.enabled?'A股自动模拟运行中 · 盘后准备/盘中执行':state.positions.length?'新买入暂停 · 旧持仓按T+1与策略管理':'A股自动模拟尚未启用';
    el('ap-status').textContent=[state.runner_error||state.error,state.scan_error,state.renewal_error,state.note,'后台心跳 '+stamp(state.runner_last_tick_at),'账户更新 '+stamp(state.updated_at)].filter(Boolean).join(' · ');
    el('ap-equity-label').textContent=state.valuation_fresh?'估算权益 / CNY':'上次估算权益 / CNY';
    for(const [id,value] of [['equity',state.equity],['cash',state.cash],['realized',state.realized_pnl],['unrealized',state.unrealized_pnl]])el('ap-'+id).textContent=num(value);
    el('ap-value').textContent='股票市值 '+num(state.market_value)+' CNY';
    el('ap-win-rate').textContent='已平仓胜率 '+(state.total_trades?num(100*state.winning_trades/state.total_trades)+'%':'—');
    el('ap-pending').textContent=Object.keys(state.pending||{}).length+' 个计划等待后续报价';
    const diagnostic=state.source_diagnostics;
    const marketBlocked=state.source_data_ready===true&&state.source_candidate_count===0&&diagnostic?.market_blocked>0;
    const marketMessage=marketBlocked?'合格计划均被大盘过滤 · ':'';
    const planSummary=marketMessage+'盘后名单 '+(state.source_plan_date||state.plan_date||'未生成')+' · 策略候选 '+(state.source_candidate_count||0)+' 个';
    el('ap-plan-summary').textContent=planSummary+(state.plan_error?' · '+state.plan_error:'');
    el('ap-plan-status').textContent=planSummary+' · '+(state.market_label||'')+(state.plan_error?' · '+state.plan_error:'');
    if(Number.isFinite(state.focus_price)&&state.plans?.length){
      const focused=state.plans.filter(p=>Number.isFinite(p.signal_close)&&p.signal_close<state.focus_price);
      el('ap-plan-status').textContent+=' · 前收低于 '+num(state.focus_price)+' 元 '+focused.length+' 只优先';
      if(Number.isFinite(state.focus_distance_pct)){
        const nearby=focused.filter(p=>Number.isFinite(p.entry_band_distance_pct)&&p.entry_band_distance_pct<=state.focus_distance_pct).length;
        el('ap-plan-status').textContent+='，其中 '+nearby+' 只距买入区间不超 '+num(state.focus_distance_pct)+'%';
      }
    }
    if(state.source_renewed_count)el('ap-plan-status').textContent+=' · 原计划续期 '+state.source_renewed_count+' 个';
    if(state.source_entry_revision)el('ap-plan-status').textContent+=state.source_continuation_enabled?' · 回踩＋强势延续（待盘中确认 '+(state.source_continuation_count||0)+'只）':' · 强势延续待验证，尚未启用';
    if(state.source_reversal_enabled)el('ap-plan-status').textContent+=' · 超跌反转 '+(state.source_reversal_count||0)+'只'+(state.source_reversal_paper_trial?' · 模拟试运行，未完成收益验证':'');
    if(state.source_data_ready===false)el('ap-plan-status').textContent+=' · 日线未就绪，等待重试';
    const exclusions=Object.entries(state.source_exclusion_summary||{}).map(([reason,count])=>reason+' '+count+'只');
    if(exclusions.length)el('ap-plan-status').textContent+=' · 排除：'+exclusions.join('；');
    if(diagnostic){
      const scopeLabel={sh_sz_main_chinext_no_banks_insurers:'沪深主板及创业板（剔除银行与保险）',sh_sz_main_chinext:'沪深主板及创业板（旧范围）',sh_sz_a:'沪深股票（旧范围）'}[diagnostic.scope];
      const coverage=scopeLabel
        ? scopeLabel+' '+diagnostic.universe+'只，市值初筛后日线 '+diagnostic.scanned+'/'+diagnostic.daily_requested+'只'
        : '热榜池 '+(diagnostic.universe??'未知')+'只';
      el('ap-plan-status').textContent+=' · 最新盘后扫描：'+coverage+' · 量价确认 '+diagnostic.confirmed+'只 · 计划合格 '+diagnostic.ready_before_market+'只 · 大盘拦截 '+diagnostic.market_blocked+'只';
      const rejected=Object.entries(diagnostic.plan_rejections||{}).map(([reason,count])=>reason+' '+count+'只');
      if(rejected.length)el('ap-plan-status').textContent+=' · 计划未通过：'+rejected.join('；');
    }
    const planAge=Date.now()-state.updated_at;
    const showPlanStatus=live&&state.enabled&&Number.isFinite(state.updated_at)&&planAge>=0&&planAge<120000;
    el('ap-plans').innerHTML=(state.plans||[]).map(p=>{
      const label=p.entry_mode==='continuation'?'强势延续：等待放量突破后确认':modeName(p)+' '+num(p.lower)+'–'+num(p.upper);
      const renewal=p.original_signal_date?' · 原计划 '+esc(p.original_signal_date)+' 续期一日':'';
      const budget=p.market_policy&&p.budget_factor<1?' · 弱市预算上限 '+num(state.config.per_stock_budget*p.budget_factor)+' 元':'';
      const status=showPlanStatus&&state.plan_status?.[p.code];
      return `<span>${esc(p.name)} ${esc(p.code)} · ${label}${renewal}${budget}${status?' · '+esc(status):''}</span>`;
    }).join('');
    el('ap-position-note').textContent=state.valuation_fresh?'上次报价估值；新买持仓T+1解锁后仍需符合策略才卖出':'报价过期或口径待核对，保留上次估值，未假定可卖出';
    el('ap-positions').innerHTML=state.positions.map(p=>`<tr><td>${esc(p.name)} ${esc(p.code)}<small>候选 ${esc(p.signal_date)} · ${modeName(p.plan)}</small>${p.entry_exclusion?`<small>${esc(p.entry_exclusion)} · 原持仓按策略退出</small>`:''}${p.exit_status?`<small>${esc(p.exit_status)}${p.limit_up_review?.book?.amount!=null?` · ${esc(p.limit_up_review.date)} 收盘封单 ${num(p.limit_up_review.book.amount/10000)} 万元`:p.last_limit_up_book?.amount!=null?` · 盘中封单 ${num(p.last_limit_up_book.amount/10000)} 万元`:''}</small>`:''}</td><td>${num(p.shares)} / ${num(p.sellable_shares)}<small>${p.sellable_shares?'满足T+1，仍须策略触发':'T+1锁定'}</small></td><td>${num(p.entry_price)}<small>${num(p.last_price)}</small></td><td>${num(p.stop)}<small>${p.plan?.entry_mode==='continuation'?'结构跟随退出':num(p.target)}</small></td><td>${num(p.unrealized_pnl)}</td><td>${stamp(p.entry_at)}</td><td>${stamp(p.quote_at)}</td></tr>`).join('');
    el('ap-positions-empty').hidden=state.positions.length>0;
    el('ap-trades').innerHTML=[...state.trades].reverse().map(t=>`<tr><td>${esc(t.name)} ${esc(t.code)}<small>${num(t.shares)} 股 · 候选 ${esc(t.signal_date)}</small></td><td>${num(t.entry_price)}<small>${num(t.exit_price)}</small></td><td>${stamp(t.entry_at)}</td><td>${stamp(t.exit_at)}</td><td>${esc(reasons[t.reason]||t.reason)}</td><td>${num(t.fees)}</td><td>${num(t.net_pnl)}<small>${num(t.return_pct)}%</small></td></tr>`).join('');
    el('ap-trades-empty').hidden=state.trades.length>0;
    el('ap-trade-summary').textContent=state.total_trades+' 笔已平仓 · 最近100条';
    el('ap-fees').textContent='累计费税 '+num(state.fees)+' CNY';
    if(!formLoaded||!dirty)fillForm();
    el('ap-config-status').textContent=state.enabled||state.positions.length?'暂停且空仓后可修改参数':dirty?'参数尚未保存，请先保存再启用':'参数已读取；保存后仍需手动启用';
  }
  async function request(action,body){
    if(busy)return;
    clearTimeout(timer);busy=true;locks();
    if(controller)controller.abort();controller=new AbortController();
    const ctl=controller,timeout=setTimeout(()=>ctl.abort(),12000);let verified=false;
    try{
      const options=action?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{};
      const response=await fetch('/api/a-paper'+(action?'/'+action:''),{...options,signal:ctl.signal,cache:'no-store'});
      const data=await response.json();
      if(!response.ok)throw Error(data.error||'账户读取失败');
      if(data.currency!=='CNY'||data.market!=='a_share'||!Array.isArray(data.positions)||!Array.isArray(data.trades))throw Error('A股账户身份或响应不一致');
      state=data;if(action==='config'){dirty=false;formLoaded=false;}
      render();verified=true;
      if(action==='config')el('ap-config-status').textContent='配置已保存，账户仍暂停；可手动启用';
    }catch(error){el('ap-running').textContent='连接中断 · 运行状态待核实';el('ap-status').textContent='读取 / 控制失败：'+error.message+' · 保留上次快照，运行状态待核实';}
    finally{clearTimeout(timeout);busy=false;locks(verified);timer=setTimeout(()=>request(),5000);}
  }
  function changed(){dirty=true;locks();el('ap-config-status').textContent='参数尚未保存，请先保存再启用';}
  el('ap-form').addEventListener('input',changed);
  el('ap-form').addEventListener('submit',event=>{
    event.preventDefault();if(!state||state.enabled||state.positions.length)return;
    const cfg={};
    for(const key of fields)cfg[key]=Number(el('ap-'+key).value)/(ratios.includes(key)?100:1);
    request('config',cfg);
  });
  el('ap-toggle').addEventListener('click',()=>{if(state&&(!dirty||state.enabled))request('control',{enabled:!state.enabled});});
  el('ap-refresh').addEventListener('click',()=>request());
  el('ap-open-rules').addEventListener('click',()=>el('ap-rule-dialog').showModal());
  el('ap-market').addEventListener('change',()=>{location.href=el('ap-market').value;});
  request();
})();
