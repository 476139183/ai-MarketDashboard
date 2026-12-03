const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function page(){
 const html=fs.readFileSync(path.join(__dirname,'static/a-paper.html'),'utf8'),nodes=new Map(),requests=[],pending=[];
 const element=()=>({value:'',textContent:'',innerHTML:'',disabled:false,hidden:false,open:false,showModal(){this.open=true;},handlers:{},addEventListener(n,f){this.handlers[n]=f;}});
 for(const [,id] of html.matchAll(/id="([^"]+)"/g))nodes.set(id,element());
 const context=vm.createContext({document:{getElementById:id=>nodes.get(id)},Date,Number,JSON,URLSearchParams,AbortController,Object,setTimeout:()=>1,clearTimeout(){},
 fetch:(url,options)=>new Promise(resolve=>{requests.push({url,options});pending.push(resolve);})});
 vm.runInContext(fs.readFileSync(path.join(__dirname,'static/a-paper.js'),'utf8'),context);
 return{nodes,requests,settle:()=>new Promise(r=>setImmediate(r)),reply(i,data,ok=true){pending[i]({ok,json:async()=>data});}};
}
const state=(enabled=false)=>({market:'a_share',currency:'CNY',enabled,cash:100000,equity:100000,market_value:0,unrealized_pnl:0,positions:[],plans:[],trades:[],total_trades:0,winning_trades:0,realized_pnl:0,fees:0,valuation_fresh:true,source_candidate_count:0,config:{per_stock_budget:20000,max_positions:3,commission_rate:.0003,min_commission:5,transfer_rate:.00001,stamp_rate:.0005,slippage_ticks:1,exit_ma:10}});
test('运行中的计划显示盘中未成交原因',async()=>{
 const p=page(),s=state(true);
 s.runner_alive=true;s.runner_last_tick_at=Date.now();s.updated_at=s.runner_last_tick_at;
 s.plans=[{name:'测试',code:'600000',lower:9.5,upper:10}];
 s.plan_status={'600000':'卖一未进入买入区间'};
 p.reply(0,s);await p.settle();
 assert.match(p.nodes.get('ap-plans').innerHTML,/卖一未进入买入区间/);
});
test('弱市候选显示减半后的单票预算',async()=>{
 const p=page(),s=state(true);
 s.plans=[{name:'测试',code:'600000',lower:9.5,upper:10,market_policy:'hs300-ma20-budget-v1',budget_factor:.5}];
 p.reply(0,s);await p.settle();
 assert.match(p.nodes.get('ap-plans').innerHTML,/弱市预算上限 10,000 元/);
});
test('未开仓时展示热榜范围与计划大盘拦截，不能误称全市场无机会',async()=>{
 const p=page(),s=state();s.source_data_ready=true;s.source_diagnostics={universe:100,confirmed:2,ready_before_market:1,market_blocked:1,plan_rejections:{'距离回踩中心超过5%，不追高':1}};
 p.reply(0,s);await p.settle();const text=p.nodes.get('ap-plan-status').textContent;
 assert.match(text,/^合格计划均被大盘过滤/);assert.match(text,/热榜.*100/);assert.match(text,/量价确认 2/);assert.match(text,/大盘拦截 1/);assert.match(text,/不追高.*1只/);
});
test('反转试运行必须显示验证状态及独立计划名称',async()=>{
 const p=page(),s=state();s.source_reversal_enabled=true;s.source_reversal_paper_trial=true;s.source_reversal_count=3;
 s.plans=[{name:'测试',code:'600000',entry_mode:'oversold_reversal',lower:10,upper:11}];
 p.reply(0,s);await p.settle();assert.match(p.nodes.get('ap-plan-status').textContent,/模拟试运行.*未完成收益验证/);assert.match(p.nodes.get('ap-plans').innerHTML,/超跌反转/);
});
test('A股页面只读加载，显式点击后才启用',async()=>{const p=page();p.reply(0,state());await p.settle();assert.equal(p.requests[0].url,'/api/a-paper');assert.equal(p.requests[0].options.method,undefined);p.nodes.get('ap-toggle').handlers.click();assert.equal(p.requests[1].url,'/api/a-paper/control');assert.equal(JSON.parse(p.requests[1].options.body).enabled,true);});
test('T+1和来源安全展示，计划摘要不混入其他市场账户',async()=>{const p=page();const s=state();s.positions=[{code:'600000',name:'<img src=x>',shares:100,sellable_shares:0,entry_price:10,last_price:10,stop:9,target:12}];p.reply(0,s);await p.settle();assert.match(p.nodes.get('ap-positions').innerHTML,/T\+1/);assert.match(p.nodes.get('ap-positions').innerHTML,/&lt;img/);assert.equal(p.nodes.get('ap-save').disabled,true);});
test('保存配置可调整退出均线，失败保留状态待核实',async()=>{const p=page();p.reply(0,state());await p.settle();p.nodes.get('ap-exit_ma').value='20';p.nodes.get('ap-form').handlers.submit({preventDefault(){}});assert.equal(JSON.parse(p.requests[1].options.body).exit_ma,20);p.reply(1,{error:'offline'},false);await p.settle();assert.match(p.nodes.get('ap-status').textContent,/待核实/);assert.equal(p.nodes.get('ap-toggle').disabled,true);});
test('启用标记不能冒充后台运行，心跳过期或请求失败必须显示待核实',async()=>{
 const p=page();p.reply(0,state(true));await p.settle();assert.match(p.nodes.get('ap-running').textContent,/待核实/);
 p.nodes.get('ap-refresh').handlers.click();p.reply(1,{...state(true),runner_alive:true,runner_last_tick_at:Date.now()});await p.settle();assert.match(p.nodes.get('ap-running').textContent,/运行中/);
 p.nodes.get('ap-refresh').handlers.click();p.reply(2,{...state(true),runner_alive:true,runner_last_tick_at:Date.now()-600000});await p.settle();assert.match(p.nodes.get('ap-running').textContent,/待核实/);
 p.nodes.get('ap-refresh').handlers.click();p.reply(3,{error:'offline'},false);await p.settle();assert.match(p.nodes.get('ap-running').textContent,/连接中断/);
});
test('延续候选显示等待确认，持仓显示结构退出而非固定小目标',async()=>{
 const p=page(),s=state();s.source_entry_revision='a-dual-entry-v3';s.source_continuation_enabled=true;s.source_continuation_count=2;
 s.plans=[{name:'测试',code:'600000',entry_mode:'continuation'}];
 s.positions=[{name:'测试',code:'600000',shares:100,sellable_shares:0,entry_price:10,last_price:10.1,stop:9.8,target:null,plan:{entry_mode:'continuation'}}];
 p.reply(0,s);await p.settle();assert.match(p.nodes.get('ap-plans').innerHTML,/等待放量突破后确认/);assert.match(p.nodes.get('ap-positions').innerHTML,/结构跟随退出/);assert.match(p.nodes.get('ap-plan-status').textContent,/待盘中确认 2只/);
});

test('交易规则按需弹出，平仓记录和复盘默认折叠',async()=>{
 const p=page();p.reply(0,state());await p.settle();
 assert.equal(p.nodes.get('ap-rule-dialog').open,false);
 p.nodes.get('ap-open-rules').handlers.click();
 assert.equal(p.nodes.get('ap-rule-dialog').open,true);
 assert.equal(p.requests.length,1);
 const html=fs.readFileSync(path.join(__dirname,'static/a-paper.html'),'utf8');
 assert.match(html,/<form method="dialog">/);
 for(const id of ['ap-trade-history','ap-config-panel','a-research']){
  const tag=html.match(new RegExp('<details id="'+id+'"[^>]*>'))[0];
  assert.doesNotMatch(tag,/\bopen\b/);
 }
});
