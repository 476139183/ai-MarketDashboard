const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function page(pins=null){
 const nodes=new Map(),pending=[],requests=[];
 const element=()=>({textContent:'',innerHTML:'',hidden:false,children:[],handlers:{},setAttribute(){},classList:{toggle(){},remove(){}},addEventListener(k,f){this.handlers[k]=f;},appendChild(n){this.children.push(n);},replaceChildren(...n){this.children=n;}});
 for(const [,id]of fs.readFileSync(path.join(__dirname,'static/a-radar.html'),'utf8').matchAll(/id="([^"]+)"/g))nodes.set(id,element());
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'static/a-radar.js'),'utf8'),{document:{getElementById:id=>nodes.get(id),querySelectorAll:()=>[],createElement:element},Intl,Date,Number,JSON,Set,Object,encodeURIComponent,localStorage:{getItem(){return pins&&JSON.stringify({items:pins});},setItem(){}},location:{},setTimeout(){},fetch:(url,options)=>{requests.push({url,options});return new Promise(resolve=>pending.push(resolve));}});
 return {nodes,requests,reply(data){pending.shift()({ok:true,json:async()=>data});},settle:()=>new Promise(r=>setImmediate(r))};
}
test('全市场研究明确显示日期与缺失数据，不能冒充可执行候选，名称用文本渲染',async()=>{
 const p=page();p.reply({strategy_candidates:[],watch_pool:[],selection_research:{signal_date:'2026-11-11',total:5224,candidate_count:1,stages:{candidate:1,data:5223},candidates:[{name:'<img src=x>',code:'601628',plan:{signal_close:34.7,sniper:{secondary_buy:34.42,ideal_buy:35.05,stop_loss:34.18,take_profit:35.26}}}]}});
 await p.settle();assert.equal(p.nodes.get('selection-panel').hidden,false);assert.match(p.nodes.get('selection-status').textContent,/2026-11-11.*5224.*数据未就绪 5223/);
 assert.match(p.nodes.get('selection-summary-date').textContent,/历史研究 2026-11-11/);
 const row=p.nodes.get('selection-list').children[0];assert.equal(row.children[0].textContent,'<img src=x> 601628');assert.equal(row.children[0].innerHTML,'');assert.match(row.children[1].textContent,/等待盘中确认/);
 assert.equal(p.requests.length,1);assert.equal(p.requests[0].options.method,undefined);
});
test('没有全市场快照时隐藏该区域，不把原热榜说成全市场',async()=>{const p=page();p.reply({strategy_candidates:[],watch_pool:[]});await p.settle();assert.equal(p.nodes.get('selection-panel').hidden,true);});

test('旧盯盘缓存按当前范围显示',async()=>{
 const p=page([{code:'688475'},{code:'601318'},{code:'601077'},{code:'600000',name:'浦发银行'},{code:'002226'}]);
 assert.equal(p.nodes.get('pin-count').textContent,'0');
 p.reply({excluded_industry_codes:['601318','601077'],strategy_candidates:[],watch_pool:[]});
 await p.settle();
 assert.equal(p.nodes.get('pin-count').textContent,'1');
 assert.match(p.nodes.get('pin-list').children[0].innerHTML,/002226/);
});
test('强趋势手动观察独立展示盘后排名和 MA10',async()=>{
 const p=page();
 p.reply({signal_date:'2026-12-03',strategy_candidates:[],watch_pool:[],manual_trend_matched_count:9,manual_trend_watch:[
  {name:'观察股',code:'002226',close:6.78,ma10:6.5,ma20:6.32,distance_ma10_pct:4.31,volume_ratio:1.3,amplitude_pct:5,return20:12}
 ]});
 await p.settle();
 assert.equal(p.nodes.get('manual-trend-status').textContent,'2026-12-03收盘');
 assert.match(p.nodes.get('setup-summary-date').textContent,/2026-12-03/);
 assert.equal(p.nodes.get('manual-trend-count').textContent,'1');
 const item=p.nodes.get('manual-trend-list').children[0];
 assert.equal(item.children[0].href,'/research?symbol=002226');
 assert.match(item.children[1].textContent,/MA10 6.5.*量比 1.3 倍.*振幅 5.00%/);
 assert.equal(p.nodes.get('board-list').children.length,0);
});
test('持续强趋势在精选和研究与回踩均可直接查看',async()=>{
 const p=page();
 p.reply({signal_date:'2026-12-04',strategy_candidates:[],watch_pool:[],manual_trend_watch:[
  {name:'趋势观察股',code:'600410',watch_kind:'strong_trend',close:27.5,return5:25,return20:45,ma5:25,extended:true}
 ]});
 await p.settle();
 assert.match(p.nodes.get('manual-trend-list').children[0].children[1].textContent,/强趋势观察.*等回踩/);
 assert.equal(p.nodes.get('research-trend').hidden,false);
 assert.equal(p.nodes.get('research-trend-list').children[0].href,'/research?symbol=600410');
});

test('默认只展开手动精选，批量盯住只加入精选',async()=>{
 const p=page();p.reply({signal_date:'2026-12-03',strategy_count:1,watch_count:1,
  strategy_candidates:[{code:'000034',name:'回踩样例'}],watch_pool:[{code:'000062',name:'观察样例'}],
  manual_trend_watch:[{code:'002414',name:'精选样例',amplitude_pct:6}]});
 await p.settle();
 assert.equal(p.nodes.get('manual-trend-count').textContent,'1');
 assert.equal(p.nodes.get('board-list').children.length,0);
 p.nodes.get('btn-pin-all').handlers.click();
 assert.equal(p.nodes.get('pin-count').textContent,'1');
 assert.match(p.nodes.get('pin-list').children[0].innerHTML,/002414/);
 assert.equal(p.nodes.get('saved-watch').open,true);
 const html=fs.readFileSync(path.join(__dirname,'static/a-radar.html'),'utf8');
 for(const id of ['setup-board','selection-panel','saved-watch']){
  const tag=html.match(new RegExp('<details id="'+id+'"[^>]*>'))[0];
  assert.doesNotMatch(tag,/\bopen\b/);
 }
});

test('精选页和研究页可以独立切换',async()=>{
 const p=page();
 p.reply({signal_date:'2026-12-03',strategy_candidates:[],watch_pool:[],manual_trend_watch:[]});
 await p.settle();
 const html=fs.readFileSync(path.join(__dirname,'static/a-radar.html'),'utf8');
 assert.match(html,/<div id="research-view" hidden>/);
 p.nodes.get('radar-view-research').handlers.click();
 assert.equal(p.nodes.get('featured-view').hidden,true);
 assert.equal(p.nodes.get('research-view').hidden,false);
 p.nodes.get('radar-view-featured').handlers.click();
 assert.equal(p.nodes.get('featured-view').hidden,false);
 assert.equal(p.nodes.get('research-view').hidden,true);
});
