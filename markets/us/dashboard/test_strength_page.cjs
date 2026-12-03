const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function page(extraTracking=[],extraReport={}){const nodes=new Map(),requests=[];const el=()=>({textContent:'',innerHTML:'',value:'',disabled:false,handlers:{},classList:{toggle(){}},addEventListener(n,f){this.handlers[n]=f;}});for(const[,id]of fs.readFileSync(path.join(__dirname,'static/a-radar.html'),'utf8').matchAll(/id="([^"]+)"/g))nodes.set(id,el());nodes.get('strength-sort').value='score';
 const items=Array.from({length:25},(_,i)=>({code:String(300324+i),name:i?'测试股':'<img src=x>',patterns:[i?'steady_rise':'early_turn'],close:10,score:100-i,first_signal_date:'2026-11-13',continuing_sessions:2,metrics:{return3:3,return5:5,return20:8,up_days5:4,volume_ratio:1.3,bias20:3},risk_note:'<script>x</script>'}));
 const context={document:{getElementById:id=>nodes.get(id),querySelectorAll:()=>[]},URLSearchParams,AbortController,Number,Date,Intl,setTimeout:()=>1,clearTimeout(){},fetch:async(url,options={})=>{requests.push({url,options});return{ok:true,json:async()=>({items,tracking_items:[{code:'301209',name:'联合化学',stage:'extended',tracking:true,patterns:[],tracking_patterns:['base_recovery'],first_signal_date:'2026-11-12',metrics:{},score:0},{code:'002685',name:'华东重机',stage:'locked',tracking:true,patterns:[],tracking_patterns:['base_recovery'],first_signal_date:'2026-11-09',close:6.7,metrics:{},score:0},...extraTracking],signal_date:'2026-11-17',status:'idle',execution_enabled:false,coverage:{total:5382,ready:5300,missing:82},stages:{data:82},limitations:['研究'],...extraReport})};}};vm.runInNewContext(fs.readFileSync(path.join(__dirname,'static/strength-radar.js'),'utf8'),context);return{nodes,requests,settle:()=>new Promise(r=>setImmediate(r))};}
test('初始只读、披露日期和覆盖，研究名单不控制模拟账户',async()=>{const p=page();await p.settle();assert.equal(p.requests.length,1);assert.equal(p.requests[0].options.method,undefined);assert.match(p.nodes.get('strength-coverage').textContent,/5,300.*5,382/);assert.match(p.nodes.get('strength-date').textContent,/2026-11-17/);});
test('形态筛选与搜索重置分页，不只显示前五，标题和风险安全渲染',async()=>{const p=page();await p.settle();assert.ok(!p.nodes.get('strength-list').innerHTML.includes('<img'));assert.ok(!p.nodes.get('strength-list').innerHTML.includes('<script>'));await p.nodes.get('strength-next').handlers.click();assert.match(p.nodes.get('strength-page').textContent,/2/);await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'early_turn'}})}});assert.match(p.nodes.get('strength-page').textContent,/1/);assert.match(p.nodes.get('strength-filter-note').textContent,/1/);});
test('只有点击扫描才POST，不能发送账户控制参数',async()=>{const p=page();await p.settle();await p.nodes.get('strength-refresh').handlers.click();const r=p.requests.find(r=>r.options.method==='POST');assert.equal(r.url,'/api/a-strength?view=tomorrow');assert.deepEqual(JSON.parse(r.options.body),{});});

test('历史信号与今日命中分开，搜索可以找到过热跟踪样例',async()=>{const p=page();await p.settle();assert.equal(p.nodes.get('strength-total').textContent,'25');await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'tracking'}})}});assert.match(p.nodes.get('strength-list').innerHTML,/联合化学.*301209/);assert.match(p.nodes.get('strength-list').innerHTML,/过热跟踪/);await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'all'}})}});p.nodes.get('strength-search').value='301209';p.nodes.get('strength-search').handlers.input();assert.match(p.nodes.get('strength-list').innerHTML,/联合化学/);assert.equal(p.nodes.get('strength-total').textContent,'25');});

test('一字线只保留历史信号跟踪，明确标注成交未核验',async()=>{const p=page();await p.settle();p.nodes.get('strength-search').value='002685';p.nodes.get('strength-search').handlers.input();assert.match(p.nodes.get('strength-list').innerHTML,/华东重机/);assert.match(p.nodes.get('strength-list').innerHTML,/一字线跟踪 · 成交未核验/);assert.equal(p.nodes.get('strength-total').textContent,'25');});

test('持续趋势不冒充旧形态命中，结构首现与研究区间分开显示',async()=>{
 const p=page([{code:'002242',name:'九阳股份',stage:'extended',tracking:true,tracking_basis:'trend_structure',patterns:[],tracking_patterns:[],first_signal_date:null,first_structure_date:'2026-10-20',metrics:{},score:0,trend_context:{active:true,state:'entry_confirmed',lower:10,upper:11,stop:9,reason:'回踩收复<script>',execution_enabled:false}}]);await p.settle();
 p.nodes.get('strength-search').value='002242';p.nodes.get('strength-search').handlers.input();const html=p.nodes.get('strength-list').innerHTML;
 assert.match(html,/趋势结构跟踪/);assert.match(html,/结构首现 2026-10-20/);assert.match(html,/旧形态未命中/);assert.match(html,/研究入场区间/);assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
});

test('月线与一周候选独立筛选，显示已收月线日期和日线持有目标',async()=>{
 const r={code:'002242',name:'月线样例',patterns:[],metrics:{},score:0,monthly_context:{state:'up',completed_through:'2026-10-30',ma3:10,ma6:9},weekly_setup:{state:'candidate',lower:10,upper:11,stop:9,horizon_trading_days:5,execution_enabled:false}};
 const p=page([],{monthly_items:[r],weekly_items:[r],holding_horizon_trading_days:5});await p.settle();
 p.nodes.get('strength-search').value='002242';p.nodes.get('strength-search').handlers.input();assert.match(p.nodes.get('strength-list').innerHTML,/月线样例/);p.nodes.get('strength-search').value='';
 await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'monthly'}})}});
 assert.match(p.nodes.get('strength-list').innerHTML,/月线向上.*2026-10-30/);
 await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'weekly'}})}});
 assert.match(p.nodes.get('strength-list').innerHTML,/5个交易日.*日线收盘/);
});

test('搜索保留当日命中的证据，未入选时显示具体原因',async()=>{
 const p=page([],{monthly_items:[{code:'300324',name:'重叠样本',patterns:[],score:0}],
   lookup:{'301107':{name:'瑜欣电子',stage:'liquidity',reason:'近20日估算日均成交额不足5000万元'}}});
 await p.settle();
 const search=p.nodes.get('strength-search');
 search.value='300324';search.handlers.input();
 assert.match(p.nodes.get('strength-list').innerHTML,/连续命中 2/);
 search.value='301107';search.handlers.input();
 assert.match(p.nodes.get('strength-list').innerHTML,/瑜欣电子.*日均成交额不足5000万元/);
});

test('低价和新入选筛选只显示符合口径的当日候选',async()=>{
 const items=[
  {code:'300001',name:'持续样本',close:20,signal_state:'continuing',patterns:['steady_rise'],score:100},
  {code:'300002',name:'新样本',close:50,signal_state:'new',patterns:['early_turn'],score:99},
  {code:'300003',name:'回归样本',close:18,signal_state:'returning',patterns:['steady_rise'],score:98},
 ];
 const p=page([],{items});await p.settle();
 const select=pattern=>p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern}})}});
 await select('under50');
 assert.match(p.nodes.get('strength-list').innerHTML,/持续样本/);
 assert.doesNotMatch(p.nodes.get('strength-list').innerHTML,/新样本/);
 await select('fresh');
 assert.match(p.nodes.get('strength-list').innerHTML,/近20日首次命中/);
 assert.match(p.nodes.get('strength-list').innerHTML,/再次入选/);
 assert.doesNotMatch(p.nodes.get('strength-list').innerHTML,/持续样本/);
});

test('MACD 研究单独展示等待、突破和零轴状态',async()=>{
 const macd_items=[
  {code:'300561',name:'回踩样本',close:18.73,macd_setup:{state:'pullback',support:16.04,resistance:19.88,dif:.85,dea:.52}},
  {code:'300324',name:'再启动样本',close:5.04,macd_setup:{state:'restart',support:4.17,resistance:4.99,dif:.31,dea:.17,intraday_undercut:true}},
  {code:'300812',name:'越过零轴样本',close:20.01,macd_setup:{state:'zero_cross',resistance:19.5,dif:.68,dea:.11}},
 ];
 const p=page([],{macd_items});await p.settle();
 await p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'macd'}})}});
 const html=p.nodes.get('strength-list').innerHTML;
 assert.match(html,/水上回踩观察.*支撑 16\.04.*前高 19\.88/);
 assert.match(html,/再启动确认.*盘中跌破支撑后收回/);
 assert.match(html,/突破时双线站上零轴/);
 assert.doesNotMatch(html,/匹配度/);
});

test('整体名单先排序再限量，保留符合总数',async()=>{
 const p=page([],{shortlist_limit:20});await p.settle();
 assert.equal(p.nodes.get('strength-total').textContent,'20 / 25');
 assert.equal((p.nodes.get('strength-list').innerHTML.match(/<article/g)||[]).length,20);
 assert.match(p.nodes.get('strength-filter-note').textContent,/25 只.*展示 20 只/);
 assert.equal(p.nodes.get('strength-pages').hidden,true);
});

test('本次入选的北京时间与历史回看首现分别显示',async()=>{
 const p=page([],{generated_at:'2026-11-17T07:55:22Z',items:[
  {code:'002241',name:'歌尔股份',patterns:['early_turn'],signal_state:'returning',first_signal_date:'2026-11-06',close:23.96}
 ]});
 await p.settle();
 const html=p.nodes.get('strength-list').innerHTML;
 assert.match(html,/本次入选 <time datetime="2026-11-17T07:55:22Z">2026-11-17 15:55<\/time>（北京）/);
 assert.match(html,/历史|近20根日线回看首现 2026-11-06/);
 p.nodes.get('strength-filters').handlers.click({target:{closest:()=>({dataset:{pattern:'tracking'}})}});
 const tracking=p.nodes.get('strength-list').innerHTML;
 assert.match(tracking,/本次跟踪记录 <time/);
 assert.doesNotMatch(tracking,/本次入选/);
});

test('扫描时将旧信号日明确标为上次快照',async()=>{
 const p=page([],{signal_date:'2026-11-30',status:'running',completed:189,total:5386});
 await p.settle();
 assert.equal(p.nodes.get('strength-date').textContent,'上次快照 · 2026-11-30');
 assert.equal(p.nodes.get('strength-refresh').textContent,'扫描中…');
 assert.match(p.nodes.get('strength-status').textContent,/189 \/ 5,386.*完成后自动更新/);
});
