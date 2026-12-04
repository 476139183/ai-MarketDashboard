(()=>{
 'use strict';const el=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const labels={base_recovery:'底部修复（高风险）',early_ma20_reclaim:'放量站回MA20（早期观察）',early_turn:'初步转强',steady_rise:'连续走强',volume_breakout:'温和放量突破',pullback_restart:'回踩再启动'};
 const stages={security:'风险证券',price:'超出价格范围',data:'日线未就绪',suspended:'无成交量',liquidity:'流动性不足',extended:'涨幅或乖离过大',locked:'一字线',shape:'未达形态',matched:'命中'};
 const signalStates={new:'近20日首次命中',returning:'再次入选',continuing:'持续命中'};
 const macdStates={pullback:'水上回踩观察',restart:'再启动确认',zero_cross:'突破时双线站上零轴'};
 const num=v=>v==null||!Number.isFinite(Number(v))?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
 const pct=v=>v==null?'—':`${Number(v)>0?'+':''}${num(v)}%`;
 const lineValue=v=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:4});
 const beijingTime=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
 let report={items:[]},pattern='all',page=1,timer=null,seq=0;
 function selectionTime(label){
  const stamp=report.generated_at;
  const timestamp=typeof stamp==='string'&&/(?:Z|[+-]d{2}:d{2})$/.test(stamp)?Date.parse(stamp):NaN;
  const time=Number.isFinite(timestamp)
   ?`<time datetime="${esc(stamp)}">${esc(beijingTime.format(timestamp))}</time>（北京）`
   :'时间未记录';
  return `<p class="strength-first">${label} ${time}</p>`;
 }
 function renderMacd(row){
  const setup=row.macd_setup;
  const levels=[setup.support!=null?'支撑 '+num(setup.support):'', '前高 '+num(setup.resistance)].filter(Boolean).join(' · ');
  const volume=setup.breakout_volume_ratio!=null
   ?(setup.state==='zero_cross'?'较前一日成交量 ':'较回踩日成交量 ')+num(setup.breakout_volume_ratio)+' 倍'
   :'回踩日成交量为前一日的 '+num(setup.pullback_volume_ratio)+' 倍';
  const notes=[setup.state==='pullback'?'等待收盘放量突破前高':'',
   setup.intraday_undercut?'盘中跌破支撑后收回':'',row.stage==='extended'?'涨幅或均线乖离偏高':''].filter(Boolean);
  return `<article class="strength-card"><div class="strength-card-top"><a href="/research?symbol=${encodeURIComponent(row.code)}"><strong>${esc(row.name)}</strong><span>${esc(row.code)} · 看日线 ↗</span></a><div class="strength-price"><strong>${num(row.close)}</strong><span>${pct(row.metrics?.change_pct)} · 收盘</span></div></div><div class="strength-badges"><span>${esc(macdStates[setup.state])}</span></div>${selectionTime('本次形态记录')}<p class="strength-first">${levels} · DIF ${lineValue(setup.dif)} / DEA ${lineValue(setup.dea)}</p><p class="strength-first">${setup.pullback_date?'回踩 '+esc(setup.pullback_date)+' · ':''}${volume}</p>${notes.length?`<p class="strength-risk">${notes.join(' · ')}</p>`:''}</article>`;
 }
 function render(){
  const query=el('strength-search').value.trim().toLowerCase(),sort=el('strength-sort').value;
  let source=report.items||[];
  if(pattern==='monthly')source=report.monthly_items||[];
  if(pattern==='weekly')source=report.weekly_items||[];
  if(pattern==='tracking')source=report.tracking_items||[];
  if(pattern==='macd')source=report.macd_items||[];
  if(pattern==='under50')source=source.filter(r=>r.close>0&&r.close<50);
  if(pattern==='fresh')source=source.filter(r=>r.signal_state==='new'||r.signal_state==='returning');
  if(pattern==='all'&&query){
   const byCode=new Map();
   for(const row of [...source,...(report.macd_items||[]),...(report.tracking_items||[]),...(report.monthly_items||[])])
    if(!byCode.has(row.code))byCode.set(row.code,row);
   source=Array.from(byCode.values());
  }
  const isPattern=Object.hasOwn(labels,pattern);
  const rows=source.filter(r=>(!isPattern||(r.patterns||[]).includes(pattern))&&
   (!query||String(r.name).toLowerCase().includes(query)||String(r.code).includes(query)));
  const lookup=pattern==='all'&&/^\d{6}$/.test(query)?report.lookup?.[query]:null;
  if(pattern!=='macd'||sort!=='score')
   rows.sort((a,b)=>sort==='early'?String(b.first_signal_date||'').localeCompare(String(a.first_signal_date||''))||Number(b.score)-Number(a.score):Number(sort==='return5'?b.metrics?.return5:sort==='volume'?b.metrics?.volume_ratio:b.score)-Number(sort==='return5'?a.metrics?.return5:sort==='volume'?a.metrics?.volume_ratio:a.score));
  const limit=report.shortlist_limit;
  const visible=limit?rows.slice(0,limit):rows;
  const pages=Math.max(1,Math.ceil(visible.length/20));page=Math.min(page,pages);
  el('strength-pages').hidden=!!limit;
  el('strength-filter-note').textContent=pattern==='macd'
   ?`MACD 形态 ${rows.length} 只${limit?'，展示 '+visible.length+' 只':''} · 日线收盘确认 · 研究观察，不生成买入计划`
   :`筛选匹配 ${rows.length} 只 · ${limit?'按当前排序展示 '+visible.length+' 只':'每页20只'} · 匹配度只表示规则排序，不是上涨概率${pattern==='tracking'||pattern==='monthly'||pattern==='weekly'||query?' · 独立跟踪或研究筛选不计当日形态命中':''}`;
  el('strength-list').innerHTML=visible.slice((page-1)*20,page*20).map(r=>{
   if(r.macd_setup&&(pattern==='macd'||(pattern==='all'&&query&&r.stage!=='matched')))return renderMacd(r);
   const signal=signalStates[r.signal_state];
   const m=r.metrics||{},t=r.trend_context||{},month=r.monthly_context||{},week=r.weekly_setup||{};const monthText=({up:'月线向上',recovering:'月线修复',pullback:'月线回落',weak:'月线偏弱',unavailable:'月线未就绪'})[month.state]||'月线未核验';const monthLine=`<p class="strength-first">${esc(monthText)} · 已完成至 ${esc(month.completed_through||'待核验')} · 月MA3 ${num(month.ma3)} / 月MA6 ${num(month.ma6)}</p>`;const first=r.tracking_basis==='trend_structure'?`近20根内结构首现 ${esc(r.first_structure_date||'待计算')} · ${r.first_signal_date?'旧形态首现 '+esc(r.first_signal_date):'旧形态未命中'}`:`近20根日线回看首现 ${esc(r.first_signal_date||'待计算')} · 连续命中 ${num(r.continuing_sessions)} 个完整日线`;const entry=week.state==='candidate'?`<p class="strength-first">一周研究区间 ${num(week.lower)}～${num(week.upper)} · 保护参考 ${num(week.stop)} · 5个交易日观察，日线收盘判断；尚未接入自动模拟</p>`:!week.state&&t.state==='entry_confirmed'?`<p class="strength-first">研究入场区间 ${num(t.lower)}～${num(t.upper)} · 保护参考 ${num(t.stop)} · ${esc(t.reason)}；尚未接入自动模拟</p>`:'';return `<article class="strength-card"><div class="strength-card-top"><a href="/research?symbol=${encodeURIComponent(r.code)}"><strong>${esc(r.name)}</strong><span>${esc(r.code)} · 看指标 ↗</span></a><div class="strength-price"><strong>${num(r.close)}</strong><span>${pct(m.change_pct)} · 收盘</span></div></div><div class="strength-badges">${signal?`<span class="tracking-tag">${esc(signal)}</span>`:''}${r.tracking?`<span class="tracking-tag">${r.stage==='locked'?'一字线跟踪 · 成交未核验':r.tracking_basis==='trend_structure'?'趋势结构跟踪':r.stage==='extended'?'过热跟踪':'未再命中 · 历史跟踪'}</span>`:''}${(r.tracking?r.tracking_patterns||[]:r.patterns||[]).map(k=>`<span>${esc(labels[k]||k)}</span>`).join('')}<small>匹配度 ${num(r.score)}</small></div><div class="strength-card-metrics"><div><span>近3日 / 5日</span><strong>${pct(m.return3)} / ${pct(m.return5)}</strong></div><div><span>近5日上涨</span><strong>${num(m.up_days5)} 天</strong></div><div><span>相对成交量</span><strong>${num(m.volume_ratio)} ×</strong></div><div><span>MA20乖离</span><strong>${pct(m.bias20)}</strong></div><div><span>日振幅</span><strong>${num(m.amplitude_pct)}%</strong></div></div>${selectionTime(r.tracking?'本次跟踪记录':signal||r.stage==='matched'?'本次入选':'本次研究记录')}<p class="strength-first">${first}</p>${monthLine}${entry}<p class="strength-risk">${esc(r.risk_note||'独立研究候选，需结合价格结构核对')}</p></article>`;
  }).join('')||(lookup
   ?`<p class="radar-empty"><strong>${esc(lookup.name||query)} ${esc(lookup.name?query:'')}</strong> · ${esc(stages[lookup.stage]||'未入选')} · ${esc(lookup.reason)}</p>`
   :'<p class="radar-empty">当前筛选没有匹配个股。输入六位代码可查该票在本次扫描中的状态。</p>');
  el('strength-page').textContent=`${page} / ${pages} 页`;el('strength-prev').disabled=page<=1;el('strength-next').disabled=page>=pages;
 }
 function paint(data){report=data;const coverage=data.coverage||{};
  const running=data.status==='running';
  const summaryDate=el('strength-summary-date');
  if(summaryDate)summaryDate.textContent=data.signal_date
   ?` · ${running||data.stale?'上次快照 ':''}${data.signal_date}`:'';
  el('strength-date').textContent=data.signal_date
   ?`${running||data.stale?'上次快照 · ':''}${data.signal_date}`
   :'尚未扫描';
  const matched=(data.items||[]).length;
  el('strength-coverage').textContent=`${num(coverage.ready)} / ${num(coverage.total)}`;el('strength-total').textContent=data.shortlist_limit?`${num(Math.min(matched,data.shortlist_limit))} / ${num(matched)}`:num(matched);el('strength-missing').textContent=num(coverage.missing);el('strength-tracking-count').textContent=num((data.tracking_items||[]).length);
  const validation=data.validation;el('strength-validation').textContent=validation?`历史回看 ${validation.start}～${validation.as_of}：命中后5根上涨比例 ${num(validation.positive_pct)}%，同日期加权对照 ${num(validation.baseline_positive_pct)}%；样本重叠，不能作为未来胜率。`:'研究规则，尚未完成独立样本外验证；请结合价格结构与事件核对。';
  el('strength-refresh').disabled=running;
  el('strength-refresh').textContent=running?'扫描中…':'扫描全市场 ↻';
  el('strength-status').textContent=running?`${data.total?`已扫描 ${num(data.completed)} / ${num(data.total)} 只`:'正在核验交易日和股票名单'} · 完成后自动更新日期和名单`:(data.signal_date?`采集于 ${(data.generated_at||'未知').replace('T',' ')}${data.stale?' · 等待更新的完整交易日日线':''}${coverage.complete===false?' · 覆盖不完整':''}${data.error?' · 最近刷新失败：'+data.error:''}`:'尚无走强名单，点击「扫描全市场」显式采集。'+(data.error||''));
  el('strength-exclusions').textContent=`证券快照 ${num(data.universe_total)} 只，名称风险剔除 ${num(data.security_excluded)} 只；原始扫描状态：`+Object.entries(data.stages||{}).map(([k,v])=>`${stages[k]||k} ${v}`).join(' / ');
  el('strength-limitations').textContent=(data.limitations||[]).join('；');render();
 }
 async function load(start=false){const id=++seq;if(timer)clearTimeout(timer);el('strength-refresh').disabled=true;
  try{const response=await fetch('/api/a-strength?view=tomorrow',{cache:'no-store',...(start?{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}:{})});const data=await response.json();if(id!==seq)return;if(!response.ok)throw Error(data.error||'读取失败');paint(data);if(data.status==='running')timer=setTimeout(()=>load(),3500);}
  catch(error){if(id===seq){
   if(report.status==='running'){
    el('strength-status').textContent='暂时读不到扫描进度，正在重试。';
    timer=setTimeout(()=>load(),3500);
   }else{
    el('strength-status').textContent='走强名单读取失败：'+error.message+'。已有内容仅为上次快照。';
    el('strength-refresh').disabled=false;
    el('strength-refresh').textContent='扫描全市场 ↻';
   }
  }}
 }
 el('strength-refresh').addEventListener('click',()=>load(true));
 el('strength-filters').addEventListener('click',event=>{const button=event.target.closest('[data-pattern]');if(!button)return;pattern=button.dataset.pattern;page=1;for(const node of document.querySelectorAll('[data-pattern]'))node.classList.toggle('selected',node.dataset.pattern===pattern);render();});
 el('strength-search').addEventListener('input',()=>{page=1;render();});el('strength-sort').addEventListener('change',()=>{page=1;render();});
 el('strength-prev').addEventListener('click',()=>{if(page>1){page--;render();}});el('strength-next').addEventListener('click',()=>{page++;render();});load();
})();
