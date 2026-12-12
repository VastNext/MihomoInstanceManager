'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'fnos.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
test('all fnOS address inputs are visible and disable password autofill',()=>{
  assert.doesNotMatch(html,/type\s*=\s*["']password["']|autocomplete\s*=\s*["'](?:new-password|current-password)["']/i);
  for(const id of ['source','update-source','download-proxy','instance-edit-source']){
    const input=html.match(new RegExp('<input\\b[^>]*\\bid="'+id+'"[^>]*>'))?.[0];
    assert.ok(input,id);
    assert.match(input,/type="(?:url|text)"/);
    assert.match(input,/autocomplete="off"/);
  }
});
function harness(fetchImpl, pathname='/apps/mihomo/', hostname='nas.local', language='zh-CN', globalSettings=async()=>response({language:'auto'}), clipboardWrite=async()=>{}, dom={}) {
  const els = new Map();
   function element(tag='div') { return {tag,textContent:'',value:'',checked:false,disabled:false,dataset:{},children:[],handlers:{},attrs:{},className:'',scrollTop:0,scrollLeft:0,append(...xs){for(const x of xs)x.parentNode=this;this.children.push(...xs)},appendChild(node){this.append(node);return node},replaceChildren(...xs){if(this.contains(document.activeElement))document.activeElement=document.body;for(const child of this.children)child.parentNode=null;this.children=[];dom.onClear?.(this);this.append(...xs)},async click(){if(this.disabled)return;let stopped=false;const event={target:this,stopPropagation(){stopped=true}};const jobs=[];for(let node=this;node&&!stopped;node=node.parentNode)if(node.handlers.click)jobs.push(node.handlers.click(event));await Promise.all(jobs)},contains(node){return this===node||this.children.some(child=>child.contains(node))},addEventListener(n,fn){this.handlers[n]=fn},getAttribute(n){return this.attrs[n]??null},setAttribute(n,v){this.attrs[n]=String(v)},showModal(){this.open=true},close(){this.open=false;this.handlers.close?.()},focus(options){if(this.disabled)return;document.activeElement=this;dom.onFocus?.(this,options)},reset(){},}; }
  const ranges=[];
  const selection={rangeCount:0,getRangeAt:i=>ranges[i],removeAllRanges(){ranges.length=0;this.rangeCount=0},addRange(range){ranges.push(range);this.rangeCount=ranges.length}};
  const createElement=tag=>{
    const node=element(tag);node.style={};node.selectionStart=0;node.selectionEnd=0;node.selectionDirection='none';
    node.select=function(){this.setSelectionRange(0,this.value.length)};
    node.setSelectionRange=function(start,end,direction='none'){this.selectionStart=start;this.selectionEnd=end;this.selectionDirection=direction};
    node.remove=function(){document.body.children=document.body.children.filter(child=>child!==this)};
    return node;
  };
  const document={documentElement:{lang:''},getElementById(id){if(!els.has(id))els.set(id,createElement('input'));return els.get(id)},createElement,querySelectorAll(){return []},getSelection:()=>selection,createRange:()=>({selectNodeContents(node){this.node=node},cloneRange(){return this}})};
  document.body=createElement('body');
  if(dom.execCommand)document.execCommand=command=>dom.execCommand(command,document);
  const context=vm.createContext({document,location:{pathname,hostname},fetch:(url,options)=>url.endsWith('/api/settings')?globalSettings(url,options):fetchImpl(url,options),navigator:{language,languages:[language],...(clipboardWrite?{clipboard:{writeText:clipboardWrite}}:{})},confirm:dom.confirm||(()=>true),window:{},URL,encodeURIComponent,Error,Set,Array,String,Number,JSON});
   Object.assign(context.window,{scrollX:0,scrollY:0,scrollTo(x,y){this.scrollX=x;this.scrollY=y}});
   vm.runInContext(script,context);return {ui:context.window.FnosUI,el:id=>document.getElementById(id),document,selection,window:context.window};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const response=data=>({ok:true,json:async()=>({ok:true,data})});
const nodeData=(name)=>({nodes:[{name,type:'ss'}],groups:[]});
const isNodes=url=>url.endsWith('/nodes');
const text=el=>[el.textContent,...el.children.map(text)].join(' ');
test('builds API URLs under the current gateway application prefix',()=>{
  const h=harness(async()=>({ok:true,json:async()=>({ok:true,data:[]})}),'/apps/mihomo');
  assert.equal(h.ui.api('instances'),'/apps/mihomo/api/instances');
  assert.equal(h.ui.api('instances/a/start'),'/apps/mihomo/api/instances/a/start');
  assert.equal(h.ui.api('settings'),'/apps/mihomo/api/settings');
});
test('sends JSON contract and surfaces API errors',async()=>{
  const calls=[];const h=harness(async(url,options)=>{calls.push([url,options]);return {ok:true,json:async()=>({ok:true,data:[{id:'x',name:'<img>',proxy_port:7890,running:false,allow_lan:false}]})}});
  await new Promise(resolve=>setImmediate(resolve));await h.ui.load();assert.equal(calls[0][0],'/apps/mihomo/api/instances');
   assert.match(text(h.el('list')),/<img>/);
   assert.equal(h.el('list').children[0].innerHTML,undefined);
  const bad=harness(async()=>({ok:false,status:400,json:async()=>({ok:false,error:'bad input'})}));
  await assert.rejects(bad.ui.request(),/bad input/);
  const leaked=harness(async()=>({ok:false,status:400,json:async()=>({ok:false,error:'failed https://secret.example/sub?token=abc'})}));
  await assert.rejects(leaked.ui.request(),e=>{assert.doesNotMatch(e.message,/secret\.example|token=abc/);return true});
});
test('always shows the loopback address with an icon copy button and lists backend LAN addresses only when enabled',async()=>{
  const h=harness(async()=>({ok:true,json:async()=>({ok:true,data:[{id:'v6',name:'nas',proxy_port:1080,running:true,allow_lan:true,has_source:true,lan_ipv4:['192.168.1.2']}]})}),'/apps/demo/','2001:db8::1');
  await new Promise(resolve=>setImmediate(resolve));await h.ui.load();
  const connection=h.el('summary').children[0];
  // 与桌面一致：⧉ 图标按钮放在地址右侧同一行，保留 aria-label 与 title；局域网地址来自后端 lan_ipv4。
  const copy=connection.children[1].children[1];
  assert.equal(copy.textContent,'⧉');
  assert.match(copy.attrs['aria-label'],/复制/);
  assert.match(copy.attrs['title'],/复制/);
  assert.match(text(connection),/http:\/\/127\.0\.0\.1:1080/);
  assert.match(text(connection),/http:\/\/192\.168\.1\.2:1080/);
  assert.doesNotMatch(text(h.el('summary')),/2001:db8/);
  assert.match(text(connection),/允许局域网设备连接此实例/);
  assert.equal(h.el('instance-name').textContent,'nas');
  await copy.handlers.click();
  assert.match(h.el('notice').textContent,/已复制连接地址/);
  const lanCopy=connection.children[4].children[1];
   assert.equal(lanCopy.textContent,'⧉');
  await lanCopy.handlers.click();
  assert.match(h.el('notice').textContent,/已复制连接地址/);
  const off=harness(async()=>({ok:true,json:async()=>({ok:true,data:[{id:'x',name:'nas',proxy_port:1080,running:true,allow_lan:false,has_source:true,lan_ipv4:[]}]})}),'/apps/demo/','nas.local','zh-CN',undefined,async()=>{throw Error('denied')});
  await new Promise(resolve=>setImmediate(resolve));await off.ui.load();
  const closed=off.el('summary').children[0];
  assert.match(text(closed),/http:\/\/127\.0\.0\.1:1080/);
  assert.doesNotMatch(text(off.el('summary')),/nas\.local/);
  assert.match(text(closed),/默认仅限本机访问；开启后同一局域网的设备可连接代理端口。/);
  assert.equal(closed.children.length,4);
  assert.equal(closed.children[2].children[0].checked,false);
  await closed.children[1].children[1].handlers.click();
  assert.match(off.el('notice').textContent,/复制失败，请手动复制地址/);
  assert.doesNotMatch(off.el('notice').textContent,/nas\.local|127\.0\.0\.1/);
});
test('LAN toggle posts the backend lan endpoint, reloads state and rolls the checkbox back on failure',async()=>{
  let allowLan=false,lanFail=false;const calls=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/lan')){
      calls.push([url,JSON.parse(options.body)]);
      if(lanFail)return failure('切换失败');
      allowLan=JSON.parse(options.body).enabled;
      return response({allow_lan:allowLan,lan_ipv4:['192.168.1.2']});
    }
    return response([{id:'a',name:'first',proxy_port:7890,running:true,allow_lan:allowLan,has_source:true,lan_ipv4:allowLan?['192.168.1.2']:[]}]);
  });
  await tick();
  const checkbox=h.el('summary').children[0].children[2].children[0];
  assert.equal(checkbox.checked,false);
  checkbox.checked=true;await checkbox.handlers.change();
  assert.deepEqual(calls,[['/apps/mihomo/api/instances/a/lan',{enabled:true}]]);
  const refreshed=h.el('summary').children[0];
  assert.equal(refreshed.children[2].children[0].checked,true);
  assert.match(text(refreshed),/http:\/\/192\.168\.1\.2:7890/);
  lanFail=true;
  const box=refreshed.children[2].children[0];
  box.checked=false;await box.handlers.change();
  assert.match(h.el('notice').textContent,/切换失败/);
  assert.doesNotMatch(h.el('notice').textContent,/127\.0\.0\.1|192\.168/);
  assert.equal(h.el('summary').children[0].children[2].children[0].checked,true);
});
test('creation form defaults LAN off and validates HTTP schemes',()=>{
  assert.match(html,/id="lan" type="checkbox"/);
  assert.match(html,/allow_lan:\$\('lan'\)\.checked/);
  assert.match(html,/\^https\?:/);
  assert.match(html,/button\.disabled=true/);
});
test('新建订阅地址可见且禁用自动填充',()=>{
  assert.match(html,/<input id="source" type="(?:url|text)"[^>]*autocomplete="off"/);
});
for(const [code,status,pattern] of [
  ['untrusted_origin',403,/访问来源未获授权/],
  ['invalid_response',403,/访问来源未获授权/],
  ['port_conflict',400,/端口已被占用/],
  ['subscription_fetch_failed',400,/订阅拉取失败/],
  ['invalid_config',400,/订阅解析失败或配置不受支持/],
  ['invalid_source',400,/订阅地址无效/],
  ['unknown-private-code',500,/创建失败/],
  ['network_error',0,/网络连接失败/],
])test(`创建失败 ${code} 使用固定文案、保留输入，关闭才清空`,async()=>{
  const h=harness(async(url,options)=>{
    if(options.method!=='POST')return response([]);
    if(!status)throw Error('private-token');
    return {ok:false,status,json:async()=>{if(code==='invalid_response')throw Error('private-token');return {ok:false,error:'private-token https://private.invalid',code}}};
  });
  await tick();h.el('add').handlers.click();
  h.el('name').value='示例';h.el('source').value='http://example.invalid/sub?token=fixture';h.el('port').value='17891';h.el('lan').checked=true;
  await submit(h.el('create-form'));
  assert.equal(h.el('source').value,'http://example.invalid/sub?token=fixture');
  assert.equal(h.el('name').value,'示例');assert.equal(h.el('port').value,'17891');assert.equal(h.el('lan').checked,true);
  assert.equal(h.el('create').open,true);assert.equal(h.el('create-button').disabled,false);
  assert.match(h.el('form-error').textContent,pattern);assert.doesNotMatch(h.el('form-error').textContent,/private|fixture/);
  await h.el('cancel-create').click();assert.equal(h.el('source').value,'');assert.equal(h.el('form-error').textContent,'');
});
test('飞牛页面保持与桌面版相同的侧栏、摘要和策略区层级，并支持窄屏',()=>{
  assert.match(html,/grid-template-columns:244px minmax\(0,1fr\)/);
  assert.match(html,/@media\(max-width:620px\)/);
  assert.match(html,/#list\{display:flex;overflow-x:auto/);
  assert.match(html,/\.proxy-cols\{grid-template-columns:minmax\(0,1fr\)\}/);
});
test('follows browser language and exposes the close-page lifecycle warning',()=>{
  const h=harness(async()=>({ok:true,json:async()=>({ok:true,data:[]})}),'/apps/mihomo/','nas.local','en-US');
  assert.equal(h.el('language-choice').value,'auto');
  assert.match(h.el('notice').textContent,/Loading/);
  assert.match(html,/Closing this management page does not stop a running Mihomo core/);
  assert.match(html,/关闭此管理页面不会停止正在运行的 Mihomo 核心/);
});
test('creates with an optional manual port and never renders the subscription source',async()=>{
   let sent;
   const h=harness(async(url,options)=>{
     if(options&&options.method==='POST'){sent=JSON.parse(options.body);return {ok:true,json:async()=>({ok:true,data:{id:'new'}})}}
     if(isNodes(url))return response(nodeData('safe node'));
     return response([{id:'i',name:'safe',proxy_port:1080,running:false,allow_lan:false,source:'https://user:secret@example.test/sub.yaml'}]);
  });
  await new Promise(resolve=>setImmediate(resolve));
  h.el('name').value='safe';h.el('source').value='https://user:secret@example.test/sub.yaml';
  h.el('port').value='1080';h.el('create-form').handlers.submit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),{name:'safe',source:'https://user:secret@example.test/sub.yaml',allow_lan:false,proxy_port:1080});
   for(const id of ['list','instance-name','summary','nodes'])assert.doesNotMatch(text(h.el(id)),/secret|sub\.yaml/);
   assert.equal(h.el('lan').checked,false);
   assert.equal(h.el('source').value,'');
});
test('posts lifecycle actions and only offers delete for stopped instances',async()=>{
  const calls=[];
  const h=harness(async(url,options)=>{
    if(options.method==='POST')calls.push([url,options.headers['Content-Type'],options.body]);
    return {ok:true,json:async()=>({ok:true,data:[{id:'a/b',name:'one',proxy_port:7890,running:true,allow_lan:false},{id:'two',name:'two',proxy_port:7891,running:false,allow_lan:false}]})};
  });
  await new Promise(resolve=>setImmediate(resolve));await h.ui.load();
   assert.equal(h.el('delete').hidden,true);
   await h.el('power').handlers.click();
   h.el('list').children[1].handlers.click();
   assert.equal(h.el('delete').hidden,false);
   await h.el('power').handlers.click();
   await h.el('delete').handlers.click();
  assert.deepEqual(calls,[
    ['/apps/mihomo/api/instances/a%2Fb/stop','application/json','{}'],
    ['/apps/mihomo/api/instances/two/start','application/json','{}'],
    ['/apps/mihomo/api/instances/two/delete','application/json','{}'],
  ]);
});

for(const action of ['create','stop']){
  test(`refreshes again when ${action} succeeds during an older refresh`,async()=>{
    let reads=0, writes=0, finishOldRefresh;
    const item={id:'one',name:'original',proxy_port:7890,running:true,allow_lan:false};
    const created={...item,id:'new',name:'new instance',proxy_port:7891,running:false};
    const fresh=action==='create'?[item,created]:[{...item,running:false}];
     const h=harness(async(url,options)=>{
       if(options.method==='POST'){writes++;return response({})}
       if(isNodes(url))return response(nodeData('node'));
      if(++reads===2)return new Promise(resolve=>{finishOldRefresh=()=>resolve(response([item]))});
      return response(reads===1?[item]:fresh);
    });
    await new Promise(resolve=>setImmediate(resolve));
    const oldRefresh=h.ui.load();
    assert.equal(h.el('refresh').disabled,true);
    let write;
    if(action==='create'){
      h.el('name').value=created.name;h.el('source').value='https://example.test/sub.yaml';
      write=h.el('create-form').handlers.submit({preventDefault(){}});
    }else{
       write=h.el('power').handlers.click();
    }
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(writes,1);
    assert.equal(reads,2);
    finishOldRefresh();
    await oldRefresh;await write;
    assert.equal(reads,3);
    assert.equal(h.el('refresh').disabled,false);
    const cards=h.el('list').children;
     if(action==='create')assert.match(text(cards[1]),/new instance/);
     else assert.match(text(cards[0]),/已停止/);
   });
 }

test('lists only subscription groups, defaults to the first and filters by group and name',async()=>{
  const calls=[];
  const h=harness(async url=>{
    calls.push(url);
    if(url.endsWith('/a/nodes'))return response(nodeData('first node'));
    if(isNodes(url))return response({nodes:[{name:'<img>',type:'ss',password:'mock-secret'},{name:'second',type:'trojan'}],groups:[{name:'<b>',type:'select',nodes:['DIRECT','<img>'],now:'<img>'},{name:'alt',type:'url-test',nodes:['second'],now:'second'}]});
    return response([{id:'a',name:'running',running:true},{id:'b/c',name:'<iframe>',running:false}]);
  },'/apps/demo/fnos.html');
  await tick();
  assert.equal(h.el('list').children[0].attrs['aria-pressed'],'true');
  h.el('list').children[1].handlers.click();
  await tick();
  assert.equal(h.el('instance-name').textContent,'<iframe>');
  assert.equal(h.el('list').children[1].attrs['aria-pressed'],'true');
  assert.equal(calls.at(-1),'/apps/demo/api/instances/b%2Fc/nodes');
  assert.doesNotMatch(text(h.el('groups')),/全部节点|All nodes/);
  assert.equal(h.el('groups').children.length,2);
  assert.equal(h.el('groups').children[0].attrs['aria-pressed'],'true');
  assert.match(text(h.el('groups')),/<b>.*select.*alt.*url-test/);
  assert.match(text(h.el('nodes')),/DIRECT.*<img>.*ss/);
  assert.doesNotMatch(text(h.el('nodes')),/second|mock-secret|first node/);
  h.el('groups').children[1].handlers.click();
  assert.equal(h.el('groups').children[1].attrs['aria-pressed'],'true');
  assert.match(text(h.el('nodes')), /second.*trojan/);
  assert.doesNotMatch(text(h.el('nodes')),/<img>|DIRECT/);
  h.el('search').value='img';h.el('search').handlers.input();
  assert.doesNotMatch(text(h.el('nodes')),/<img>/);
  assert.match(text(h.el('nodes')),/没有匹配的节点/);
  h.el('search').value='';h.el('search').handlers.input();
  assert.match(text(h.el('nodes')), /second/);
});

test('手动 select 策略组节点可点击并调用后端切换接口',async()=>{
  const writes=[];let group;
   const h=harness(async(url,options)=>{
    if(url.endsWith('/node')){const value=JSON.parse(options.body);writes.push([url,value]);group=value;return response({})}
    if(isNodes(url))return response({mode:'rule',nodes:[{name:'node-a',type:'ss'},{name:'node-b',type:'vless'}],groups:[{name:'manual',type:'select',nodes:['node-a','node-b'],now:group?.node||'node-a'}]});
    return response([{id:'a',name:'first',running:true,proxy_port:7890}]);
  });
  await tick();await tick();
  const node=h.el('nodes').children[0];
  const pick=node.children.find(child=>child.attrs['data-node']);
   assert.ok(pick,'select 组中的节点应有可键盘访问的主点击区');
   assert.equal(pick.disabled,true);
  const target=pick.attrs['aria-pressed']==='true'?'node-b':'node-a';
   const targetPick=h.el('nodes').children.find(n=>n.children.some(c=>c.attrs['data-node']===target)).children.find(c=>c.attrs['data-node']);
   assert.equal(targetPick.disabled,false);
  await targetPick.handlers.click();await tick();
  assert.deepEqual(writes,[['/apps/mihomo/api/instances/a/node',{group:'manual',node:target}]]);
  assert.equal(h.el('nodes').children.find(n=>n.children.some(c=>c.attrs['data-node']===target)).children.find(c=>c.attrs['data-node']===target).attrs['aria-pressed'],'true');
});

for(const type of ['select','Selector'])test(`卡片主点击区兼容 ${type}，延迟按钮不冒泡切换`,async()=>{
  const writes=[];let now='one';
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[{name:'manual',type,nodes:['one','two'],now}]});
    if(url.endsWith('/node')){now=JSON.parse(options.body).node;writes.push(now);return response({})}
    if(url.endsWith('/delay'))return response({delay:42});
    return response([a]);
  });
  await tick();
  const cards=()=>h.el('nodes').children;
  assert.equal(typeof cards()[1].handlers.click,'function','卡片本身必须响应点击');
   const pick=cards()[0].children[0];
   assert.equal(cards()[0].children.length,2,'仅保留主点击区和独立测速按钮');
   assert.equal(pick.tag,'button');assert.equal(pick.type,'button');
   assert.equal(pick.attrs['data-node'],'one');
   assert.equal(pick.attrs['aria-pressed'],'true');
   assert.match(text(pick),/one.*✓.*ss/);
   assert.match(cards()[0].className,/selected/);
   assert.doesNotMatch(text(h.el('nodes')),/选择|已选择|Select/);
   assert.match(html,/\.node-pick\{[^}]*flex:1[^}]*border:0[^}]*background:transparent/);
   assert.match(html,/button:focus-visible/);
   await cards()[1].children[1].click();assert.deepEqual(writes,[]);
   await cards()[1].children[0].children[0].children[0].click();assert.deepEqual(writes,['two']);
   assert.equal(cards()[1].children[0].attrs['aria-pressed'],'true');
   await cards()[0].children[0].click();assert.deepEqual(writes,['two','one']);
  await cards()[1].click();assert.deepEqual(writes,['two','one','two']);
  await cards()[1].click();assert.deepEqual(writes,['two','one','two']);
});

test('停止实例不可通过卡片或主点击区切换',async()=>{
  const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:[{name:'one',type:'ss'}],groups:[{name:'manual',type:'select',nodes:['one']}]});
    if(options.method==='POST'){writes.push(url);return response({})}
    return response([{...a,running:false}]);
  });
  await tick();const card=h.el('nodes').children[0];
   assert.equal(card.children[0].disabled,true);
   assert.match(card.children[0].attrs.title,/启动/);
   await card.click();await card.children[0].click();assert.deepEqual(writes,[]);
   await card.children[0].handlers.click();assert.deepEqual(writes,[]);
});

test('data-node only selects manual select groups, reflects now and refreshes state',async()=>{
  const writes=[];let now='node-a',mode='rule';
  const h=harness(async(url,options)=>{
    if(url.endsWith('/node')){writes.push([url,JSON.parse(options.body)]);now=JSON.parse(options.body).node;return response({})}
    if(isNodes(url))return response({mode,nodes:[{name:'node-a',type:'ss'},{name:'node-b',type:'vless'}],groups:[
      {name:'manual',type:'select',nodes:['node-a','node-b'],now},
      {name:'automatic',type:'url-test',nodes:['node-a','node-b'],now:'node-a'},
    ]});
    return response([{id:'a',name:'first',running:true,proxy_port:7890}]);
  });
  await tick();await tick();
  const buttons=()=>h.el('nodes').children.map(card=>card.children.find(child=>child.attrs['data-node']));
  assert.ok(buttons().every(Boolean));
  assert.equal(buttons()[0].disabled,true);
  h.el('groups').children[0].handlers.click();
  assert.equal(buttons()[0].attrs['aria-pressed'],'true');
  assert.equal(buttons()[1].attrs['aria-pressed'],'false');
  h.el('groups').children[1].handlers.click();
   assert.equal(buttons()[0].disabled,true);
   assert.equal(buttons()[0].attrs['aria-pressed'],'true');
   await h.el('nodes').children[1].click();assert.deepEqual(writes,[]);
  h.el('groups').children[0].handlers.click();
  mode='direct';await h.ui.load();await tick();
  h.el('groups').children[0].handlers.click();
   assert.equal(buttons()[1].disabled,true);
   await h.el('nodes').children[1].click();assert.deepEqual(writes,[]);
  mode='rule';await h.ui.load();await tick();h.el('groups').children[0].handlers.click();
  await buttons()[1].handlers.click();
  assert.deepEqual(writes,[['/apps/mihomo/api/instances/a/node',{group:'manual',node:'node-b'}]]);
  assert.equal(buttons()[0].attrs['aria-pressed'],'false');
  assert.equal(buttons()[1].attrs['aria-pressed'],'true');
});

test('data-node failure shows a safe message and refreshes authoritative selection',async()=>{
  let fail=true,now='one';
  const h=harness(async(url,options)=>{
    if(url.endsWith('/node')){if(fail)return failure('private-token');now=JSON.parse(options.body).node;return response({})}
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[{name:'manual',type:'select',nodes:['one','two'],now}]});
    return response([{id:'a',name:'first',running:true,proxy_port:7890}]);
  });
  await tick();await tick();h.el('groups').children[0].handlers.click();
  await h.el('nodes').children[1].children.find(child=>child.attrs['data-node']).handlers.click();
  assert.match(h.el('notice').textContent,/切换节点失败/);
  assert.doesNotMatch(h.el('notice').textContent,/private-token/);
  assert.equal(h.el('nodes').children[0].children.find(child=>child.attrs['data-node']).attrs['aria-pressed'],'true');
  fail=false;h.el('notice').textContent='';
  await h.el('nodes').children[1].children.find(child=>child.attrs['data-node']).handlers.click();
  assert.equal(h.el('nodes').children[0].children.find(child=>child.attrs['data-node']).attrs['aria-pressed'],'false');
  assert.equal(h.el('nodes').children[1].children.find(child=>child.attrs['data-node']).attrs['aria-pressed'],'true');
});

test('refresh preserves a valid group and selects the first real group when stale',async()=>{
  let group='first';
  const h=harness(async url=>isNodes(url)?response({nodes:[{name:'n',type:'ss'}],groups:[{name:group,type:'select',nodes:['n']}]}):response([a]));
  await tick();assert.equal(h.el('groups').children[0].attrs['aria-pressed'],'true');
  await h.ui.load();assert.equal(h.el('groups').children[0].attrs['aria-pressed'],'true');
  h.el('groups').children[0].handlers.click();
  group='next';await h.ui.load();assert.match(text(h.el('groups').children[0]).trim(),/^first select/);
  assert.equal(h.el('groups').children[0].attrs['aria-pressed'],'true');
});

test('keeps selection on refresh, ignores stale node responses and falls back when removed',async()=>{
  const a={id:'a',name:'first'}, b={id:'b',name:'second'};
  let list=[a,b];const pending=[];
  const h=harness(async url=>isNodes(url)?new Promise(resolve=>pending.push(resolve)):response(list));
  await tick();
  h.el('list').children[1].handlers.click();
  await h.ui.load();
  assert.equal(h.el('instance-name').textContent,'second');
  assert.equal(pending.length,3);
  pending[2](response(nodeData('current')));await tick();
  pending[0](response(nodeData('wrong instance')));
  pending[1](response(nodeData('stale refresh')));await tick();
  assert.match(text(h.el('nodes')), /current/);
  assert.doesNotMatch(text(h.el('nodes')), /wrong instance|stale refresh/);
  list=[a];await h.ui.load();
  assert.equal(h.el('instance-name').textContent,'first');
  list=[];await h.ui.load();
  pending[3](response(nodeData('removed')));await tick();
  assert.equal(h.el('empty').hidden,false);
  assert.equal(h.el('detail').hidden,true);
  assert.doesNotMatch(text(h.el('nodes')), /removed/);
  h.el('empty-add').handlers.click();
  assert.equal(h.el('create').open,true);
});

test('distinguishes empty configuration from node request failure without exposing errors',async()=>{
  let fail=true;
  const h=harness(async url=>isNodes(url)?(fail?{ok:false,status:404,json:async()=>({ok:false,error:'mock-secret'})}:response({nodes:[],groups:[]})):response([{id:'a',name:'first'}]),'/','localhost','en-US');
  await tick();
  assert.match(text(h.el('nodes')),/Could not load/);
  assert.doesNotMatch(text(h.el('nodes')),/mock-secret/);
  fail=false;await h.ui.load();await tick();
  assert.match(text(h.el('nodes')),/No nodes/);
  assert.match(text(h.el('groups')),/No proxy groups/);
});

const submit=el=>el.handlers.submit({preventDefault(){}});
const failure=(error,code)=>({ok:false,status:400,json:async()=>({ok:false,error,code})});
const a={id:'a',name:'first',proxy_port:7890,running:true,allow_lan:false};
const b={...a,id:'b',name:'second',proxy_port:7891};

test('global settings use the gateway, restrict the core choice and return to the empty homepage',async()=>{
  const calls=[];
  const h=harness(async()=>response([]),'/apps/demo','localhost','zh-CN',async(url,options)=>{
    calls.push([url,options]);return response({core_path:'/package/bin/mihomo',download_proxy:'',language:'en',core_options:[{path:'/package/bin/mihomo',label:'package'}]});
  });
  await tick();await Promise.resolve();await h.el('global-settings').handlers.click();
  assert.equal(h.el('empty').hidden,true);
  assert.equal(h.el('language-choice').value,'en');
  assert.equal(h.el('settings-status').textContent,'');
  assert.equal(h.el('global-form').hidden,false);
  assert.match(html,/<select id="core-choice"/);
  h.el('language-choice').value='zh-CN';h.el('core-choice').value='/tmp/untrusted';
  await submit(h.el('global-form'));
  assert.equal(calls.some(([,o])=>o.method==='POST'),false);
  h.el('core-choice').value='/package/bin/mihomo';h.el('download-proxy').value='http://proxy.invalid:8080';
  await submit(h.el('global-form'));
  const [url,options]=calls.find(([,o])=>o.method==='POST');
  assert.equal(url,'/apps/demo/api/settings');
  assert.deepEqual(JSON.parse(options.body),{core_path:'/package/bin/mihomo',download_proxy:'http://proxy.invalid:8080',language:'zh-CN'});
  h.el('settings-back').handlers.click();assert.equal(h.el('empty').hidden,false);
});

test('instance settings ignore late reads and require stopping only for port or LAN changes',async()=>{
  const writes=[];let finish;
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/a/settings'))return new Promise(resolve=>{finish=()=>resolve(response({...a,source:''}))});
    if(url.endsWith('/b/settings')){
      if(options.method==='POST')writes.push(JSON.parse(options.body));
      return response({...b,source:''});
    }
    return response([a,b]);
  });
  await tick();const old=h.el('instance-settings').handlers.click();
  h.el('list').children[1].handlers.click();await h.el('instance-settings').handlers.click();
  finish();await old;
  assert.equal(h.el('instance-edit-name').value,'second');
  assert.equal(h.el('instance-edit-port').disabled,true);
  assert.equal(h.el('instance-edit-lan').disabled,true);
  h.el('instance-edit-name').value='renamed';await submit(h.el('instance-form'));
  assert.deepEqual(writes,[{name:'renamed',proxy_port:7891,allow_lan:false}]);
  h.el('settings-back').handlers.click();assert.equal(h.el('instance-name').textContent,'second');
});

test('实例设置按需读取可见订阅地址，运行中只保存地址并提示手动更新',async()=>{
  const calls=[],source='https://example.invalid/sub?token=fixture';
  const h=harness(async(url,options)=>{
    calls.push([url,options]);
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/a/settings'))return response({...a,source});
    return response([a]);
  });
  await tick();assert.equal(calls.some(([url])=>url.endsWith('/settings')),false);
  await h.el('instance-settings').handlers.click();
  assert.equal(h.el('instance-edit-source').value,source);
  assert.equal(h.el('instance-edit-source').disabled,false);
  assert.equal(h.el('instance-edit-port').disabled,true);
  assert.equal(h.el('instance-edit-lan').disabled,true);
  h.el('instance-edit-source').value='https://example.invalid/new';
  await submit(h.el('instance-form'));
  const writes=calls.filter(([,options])=>options.method==='POST');
  assert.equal(writes.length,1);
  assert.equal(writes[0][0],'/apps/mihomo/api/instances/a/settings');
  assert.deepEqual(JSON.parse(writes[0][1].body),{name:'first',proxy_port:7890,allow_lan:false,source:'https://example.invalid/new'});
  assert.match(h.el('settings-status').textContent,/更新订阅.*生效/);
  h.el('settings-back').handlers.click();assert.equal(h.el('instance-edit-source').value,'');
});

test('订阅地址读取失败或过期时不复用旧地址，保存错误不回显秘密',async()=>{
  let finish,fail=false;const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/a/settings'))return new Promise(resolve=>{finish=()=>resolve(response({...a,source:'https://example.invalid/stale'}))});
    if(url.endsWith('/b/settings')){
      if(options.method==='POST'){writes.push(JSON.parse(options.body));return failure('fixture-private https://secret.invalid','invalid_source')}
      return fail?failure('fixture-private'):response({...b,source:'https://example.invalid/current'});
    }
    return response([a,b]);
  });
  await tick();const old=h.el('instance-settings').handlers.click();
  h.el('list').children[1].handlers.click();await h.el('instance-settings').handlers.click();finish();await old;
  assert.equal(h.el('instance-edit-source').value,'https://example.invalid/current');
  h.el('instance-edit-source').value='https://example.invalid/new';await submit(h.el('instance-form'));
  assert.equal(writes.length,1);assert.match(h.el('settings-status').textContent,/订阅地址无效/);
  assert.doesNotMatch(h.el('settings-status').textContent,/fixture-private|secret/);
  h.el('settings-back').handlers.click();fail=true;await h.el('instance-settings').handlers.click();
  assert.equal(h.el('instance-edit-source').value,'');
  await submit(h.el('instance-form'));assert.equal(writes.length,1);
});

test('停止实例同时修改订阅和端口或 LAN 时明确拒绝而不发送保存',async()=>{
  const writes=[],item={...a,running:false,source:'https://example.invalid/old'};
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(options.method==='POST'){writes.push(JSON.parse(options.body));return response({})}
    return response(url.endsWith('/settings')?item:[item]);
  });
  await tick();await h.el('instance-settings').handlers.click();
  h.el('instance-edit-source').value='https://example.invalid/new';
  h.el('instance-edit-port').value='8080';await submit(h.el('instance-form'));
  assert.match(h.el('settings-status').textContent,/分开保存/);assert.equal(writes.length,0);
  h.el('instance-edit-port').value='7890';h.el('instance-edit-lan').checked=true;
  await submit(h.el('instance-form'));assert.equal(writes.length,0);
  h.el('instance-edit-source').value=item.source;
  await submit(h.el('instance-form'));assert.deepEqual(writes,[{name:'first',proxy_port:7890,allow_lan:true}]);
});

test('mode uses the server state and a late write does not affect the selected instance',async()=>{
  let finish;const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({...nodeData('node'),mode:url.endsWith('/a/nodes')?'rule':'direct'});
    if(url.endsWith('/mode')){writes.push([url,JSON.parse(options.body)]);return new Promise(resolve=>{finish=()=>resolve(response({}))});}
    return response([a,b]);
  });
  await tick();assert.equal(h.el('mode').value,'rule');
  h.el('mode').value='global';const pending=h.el('mode').handlers.change();
  h.el('list').children[1].handlers.click();await tick();finish();await pending;
  assert.deepEqual(writes,[['/apps/mihomo/api/instances/a/mode',{mode:'global'}]]);
  assert.equal(h.el('mode').value,'direct');
});

test('measures only visible nodes sequentially and shows sanitized failures',async()=>{
  const pending=[];const calls=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['hit1','hit2','hit3','other'].map(name=>({name,type:'ss'})),groups:[{name:'group',type:'select',nodes:['hit1','hit2','other']}]});
    if(url.endsWith('/delay')){calls.push(JSON.parse(options.body).node);return new Promise(resolve=>pending.push(resolve));}
    return response([a,b]);
  });
  await tick();
  assert.match(html,/data-zh="◴ 测试延迟" data-en="◴ Test latency"/);
  assert.equal(h.el('groups').children[0].attrs['aria-pressed'],'true');
  h.el('search').value='hit';h.el('search').handlers.input();
  const job=h.el('measure').handlers.click();
  assert.deepEqual(calls,['hit1']);assert.equal(h.el('measure').disabled,true);
  pending[0](response({delay:42}));await tick();assert.deepEqual(calls,['hit1','hit2']);
  pending[1](failure('backend-private'));await job;
  assert.match(text(h.el('nodes')),/42 ms.*测速失败/);
  assert.doesNotMatch(text(h.el('nodes')),/backend-private|hit3/);
});

test('subscription update omits source by default and only sends a freshly entered masked source',async()=>{
  const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/update')){
      writes.push(JSON.parse(options.body));return writes.length===1?failure('mock-token','source_required'):response({});
    }
    return response([{...a,source:'never-prefill'}]);
  });
  await tick();await h.el('update').handlers.click();
  assert.deepEqual(writes,[{}]);assert.doesNotMatch(h.el('notice').textContent,/mock-token/);
  assert.match(h.el('notice').textContent,/此实例未保存订阅地址，请补填后重试。/);
  assert.equal(h.el('refill-source').hidden,false);
  assert.match(html,/<input id="update-source" type="url"/);
  h.el('refill-source').handlers.click();assert.equal(h.el('update-source').value,'');
  h.el('update-source').value='https://example.invalid/private';await submit(h.el('subscription-form'));
  assert.deepEqual(writes,[{},{source:'https://example.invalid/private'}]);
  assert.equal(h.el('update-source').value,'');
  assert.equal(h.el('refill-source').hidden,true);
  assert.doesNotMatch(h.el('notice').textContent,/private|mock-token/);
});

test('core choices use exact backend paths and labels including the downloaded gzip archive',async()=>{
  const options=[{path:'/apps/demo/bin/mihomo',label:'package'},{path:'/opt/admin/custom-core',label:'admin'},{path:'/data/demo/mihomo-official.gz',label:'downloaded'}];
  const writes=[];
  const h=harness(async()=>response([]),'/apps/demo/','localhost','zh-CN',async(url,request)=>{
    if(request.method==='POST')writes.push(JSON.parse(request.body));
    return response({core_path:options[0].path,core_options:options,download_proxy:'',language:'en'});
  });
  await tick();await h.el('global-settings').handlers.click();
  assert.equal(h.el('core-choice').children.length,3);
  for(const [index,label] of ['Bundled','Administrator','Downloaded'].entries()){
    assert.equal(h.el('core-choice').children[index].value,options[index].path);
    assert.match(text(h.el('core-choice').children[index]),new RegExp(label));
  }
  h.el('core-choice').value=options[2].path;await submit(h.el('global-form'));
  assert.equal(writes[0].core_path,options[2].path);
  h.el('core-choice').value='/arbitrary/mihomo.gz';await submit(h.el('global-form'));
  assert.equal(writes.length,1);
});

test('missing core_options falls back only to the current full path including gzip',async()=>{
  const core_path='/data/demo/mihomo-official.gz',writes=[];
  const h=harness(async()=>response([]),'/','localhost','zh-CN',async(url,options)=>{
    if(options.method==='POST')writes.push(JSON.parse(options.body));
    return response({core_path,download_proxy:'',language:'zh-CN'});
  });
  await tick();await h.el('global-settings').handlers.click();
  assert.equal(h.el('global-form').hidden,false);
  assert.equal(h.el('core-choice').children.length,1);
  assert.equal(h.el('core-choice').value,core_path);
  await submit(h.el('global-form'));assert.equal(writes[0].core_path,core_path);
});

test('downloads the official core with an empty body, reloads choices and requires saving selection',async()=>{
  const writes=[];let finish,downloaded=false;
  const archive='/data/demo/mihomo-official.gz';
  const h=harness(async(url,options)=>{
    if(url.endsWith('/api/instances'))return response([]);
    assert.equal(url,'/apps/demo/api/settings/core/download');
    writes.push([url,JSON.parse(options.body)]);
    return new Promise(resolve=>{finish=()=>{downloaded=true;resolve(response({core_path:archive,version:'v1'}))}});
  },'/apps/demo','localhost','zh-CN',async()=>response({core_path:'/package/bin/mihomo',language:'en',download_proxy:'http://saved:8080',core_options:[{path:'/package/bin/mihomo',label:'package'},...(downloaded?[{path:archive,label:'downloaded'}]:[])]}));
  await tick();await h.el('global-settings').handlers.click();
  h.el('download-proxy').value='http://unsaved:8080';
  assert.match(html,/id="download-core"[^>]*type="button"/);
  assert.match(html,/已保存的下载代理/);
  const job=h.el('download-core').handlers.click();
  assert.equal(h.el('download-core').disabled,true);
  assert.equal(h.el('save-global').disabled,true);
  assert.match(h.el('settings-status').textContent,/Downloading/);
  await h.el('download-core').handlers.click();assert.equal(writes.length,1);
  finish();await job;
  assert.deepEqual(writes,[['/apps/demo/api/settings/core/download',{}]]);
  assert.equal(h.el('download-core').disabled,false);
  assert.equal(h.el('save-global').disabled,false);
  assert.equal(h.el('core-choice').value,archive);
  assert.equal(h.el('download-proxy').value,'http://unsaved:8080');
  assert.match(h.el('settings-status').textContent,/downloaded.*[Ss]ave/);
});

test('download errors stay private and late completion cannot reopen settings after returning',async()=>{
  let finish;
  const h=harness(async(url)=>url.endsWith('/core/download')?new Promise(resolve=>{finish=resolve}):response([]),'/','localhost','zh-CN',async()=>response({core_path:'/package/bin/mihomo',language:'zh-CN',download_proxy:''}));
  await tick();await h.el('global-settings').handlers.click();
  const failed=h.el('download-core').handlers.click();finish(failure('private-token https://secret.invalid'));await failed;
  assert.match(h.el('settings-status').textContent,/下载失败/);
  assert.doesNotMatch(h.el('settings-status').textContent,/private-token|secret/);
  const late=h.el('download-core').handlers.click();h.el('settings-back').handlers.click();
  finish(response({core_path:'/data/mihomo-official.gz'}));await late;
  assert.equal(h.el('settings').hidden,true);
  assert.equal(h.el('empty').hidden,false);
  assert.equal(h.el('settings-status').textContent,'');
});

test('ordinary subscription failures do not enable the missing-source form',async()=>{
  const h=harness(async url=>isNodes(url)?response(nodeData('node')):url.endsWith('/update')?failure('private-token'):response([a]));
  await tick();await h.el('update').handlers.click();
  assert.equal(h.el('refill-source').hidden,true);
  assert.match(h.el('notice').textContent,/后端校验未通过/);
  h.el('refill-source').handlers.click();
  assert.equal(h.el('subscription-form').hidden,true);
});

test('instances listed without a saved source offer the refill form before any failed update',async()=>{
  const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/update')){writes.push(JSON.parse(options.body));return failure('gateway-stripped-code');}
    return response([{...a,has_source:false},{...b,has_source:true}]);
  });
  await tick();
  assert.equal(h.el('refill-source').hidden,false);
  await h.el('update').handlers.click();
  assert.deepEqual(writes,[{}]);
  // 即使网关剥掉了 code=source_required，清单里的 has_source=false 也会兜底提示补填。
  assert.match(h.el('notice').textContent,/此实例未保存订阅地址，请补填后重试。/);
  assert.doesNotMatch(h.el('notice').textContent,/gateway-stripped|更新订阅失败/);
  h.el('refill-source').handlers.click();
  assert.equal(h.el('subscription-form').hidden,false);
});

test('saved backend language overrides the browser language',async()=>{
  const h=harness(async()=>response([]),'/','localhost','en-US',async()=>response({core_path:'/data/mihomo-official.gz',language:'zh-CN',download_proxy:''}));
  await tick();await h.el('global-settings').handlers.click();
  assert.equal(h.el('language-choice').value,'zh-CN');
  assert.equal(h.el('settings-title').textContent,'全局设置');
});

test('switching instances stops the old measurement queue and drops its result',async()=>{
  const calls=[];let finish;
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]});
    if(url.endsWith('/delay')){calls.push(url);return new Promise(resolve=>{finish=resolve})}
    return response([a,b]);
  });
  await tick();const job=h.el('measure').handlers.click();
  h.el('list').children[1].handlers.click();await tick();
  finish(response({delay:123}));await job;
  assert.deepEqual(calls,['/apps/mihomo/api/instances/a/delay']);
  assert.doesNotMatch(text(h.el('nodes')),/123 ms/);
  assert.equal(h.el('measure').disabled,false);
});

test('single node latency button retests only that node and marks the result',async()=>{
  const calls=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]});
    if(url.endsWith('/delay')){
      const node=JSON.parse(options.body).node;calls.push(node);
      return node==='one'?response({delay:250}):failure('private-token');
    }
    return response([a]);
  });
  await tick();
  const first=h.el('nodes').children[0].children[1];
  assert.equal(first.textContent,'—');
  assert.match(first.className,/latency/);
  await first.handlers.click();
  assert.deepEqual(calls,['one']);
  const updated=h.el('nodes').children[0].children[1];
  assert.equal(updated.textContent,'250 ms');
  assert.match(updated.className,/bad/);
  assert.equal(h.el('nodes').children[1].children[1].textContent,'—');
  const second=h.el('nodes').children[1].children[1];
  await second.handlers.click();
  assert.deepEqual(calls,['one','two']);
  const failed=h.el('nodes').children[1].children[1];
  assert.equal(failed.textContent,'测速失败');
  assert.match(failed.className,/bad/);
  assert.doesNotMatch(text(h.el('nodes')),/private-token/);
});

for(const mobile of [false,true])for(const action of ['delay','node','batch','failure'])test(`${mobile?'移动端窗口':'桌面 content'}底部${action}保留实际滚动容器位置`,async()=>{
  let h,finish,now='one';const cleared=[];
  const content={scrollTop:0,scrollLeft:0,parentNode:null};
  const dom={onClear(root){
    if(!h)return;
    if(root===h.el('nodes')||root===h.el('groups')||root===h.el('summary')){
      cleared.push(root);
      // 模拟真实布局：移除内容后立即 clamp，不能等追加完成才收缩。
      content.scrollTop=0;content.scrollLeft=0;
      h.window.scrollTo(0,0);
      if(root===h.el('groups'))root.scrollTop=root.scrollLeft=0;
    }
  },onFocus(node,options){if(!options?.preventScroll){content.scrollTop=0;h.window.scrollTo(0,0)}}};
  h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:Array.from({length:30},(_,i)=>({name:'group-'+i,type:'select',nodes:['one','two'],now}))});
    if(url.endsWith('/delay')||url.endsWith('/node'))return new Promise(resolve=>{finish=()=>{
      if(url.endsWith('/node'))now=JSON.parse(options.body).node;
      resolve(action==='failure'?failure('private-token'):response({delay:42}));
    }});
    return response([a]);
  },undefined,undefined,undefined,undefined,undefined,dom);
  await tick();
  for(const id of ['nodes','groups','summary'])h.el(id).parentNode=content;
  h.el('groups').scrollTop=340;h.el('groups').scrollLeft=275;
  content.scrollTop=mobile?0:1250;content.scrollLeft=mobile?0:19;
  h.window.scrollTo(mobile?17:0,mobile?1850:0);
  const expected=[content.scrollTop,content.scrollLeft,340,275,h.window.scrollX,h.window.scrollY];
  const position=()=>[content.scrollTop,content.scrollLeft,h.el('groups').scrollTop,h.el('groups').scrollLeft,h.window.scrollX,h.window.scrollY];
  const focused=h.el('nodes').children[0].children[1];focused.focus({preventScroll:true});
  const button=action==='node'?h.el('nodes').children[1].children[0]:action==='batch'?h.el('measure'):h.el('nodes').children[1].children[1];
  const job=button.handlers.click();
  assert.deepEqual(position(),expected,'请求开始重绘也不能跳回顶部');
  // 等待期间的手动滚动应成为后续重绘的新位置，而非恢复点击时旧坐标。
  if(mobile)h.window.scrollTo(21,1700);else content.scrollTop=1100;
  const moved=position();
  finish();await tick();
  assert.deepEqual(position(),moved,'异步响应重绘应保留最新位置');
  if(action==='batch'){finish();await tick()}
  await job;
  assert.deepEqual(position(),moved,'最终 render 也应保留位置');
  assert.ok(cleared.length,'测试确实覆盖替换内容');
  if(action==='delay'||action==='failure')assert.equal(h.document.activeElement,h.el('nodes').children[0].children[1],'未禁用的同一节点按钮恢复焦点');
});

test('策略组键盘切换恢复焦点但不滚动，搜索输入焦点不被节点重绘抢走',async()=>{
  const h=harness(async url=>isNodes(url)?response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:['first','next'].map(name=>({name,type:'select',nodes:['one','two']}))}):response([a]));
  await tick();
  const groups=h.el('groups');groups.scrollTop=320;groups.scrollLeft=240;
  const button=groups.children[1];button.focus();
  await button.handlers.click();
  assert.equal(h.document.activeElement,groups.children[1]);
  assert.deepEqual([groups.scrollTop,groups.scrollLeft],[320,240]);
  const search=h.el('search');search.focus();search.value='missing';search.handlers.input();
  assert.equal(h.document.activeElement,search);
  assert.match(text(h.el('nodes')),/没有匹配的节点/);
});

test('single node retest drops stale results after switching instances',async()=>{
  const calls=[];let finish;
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response({mode:'rule',nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]});
    if(url.endsWith('/delay')){calls.push([url,JSON.parse(options.body).node]);return new Promise(resolve=>{finish=resolve})}
    return response([a,b]);
  });
  await tick();
  const job=h.el('nodes').children[0].children[1].handlers.click();
  assert.deepEqual(calls,[['/apps/mihomo/api/instances/a/delay','one']]);
  assert.equal(h.el('nodes').children[0].children[1].textContent,'测试中…');
  h.el('list').children[1].handlers.click();
  finish(response({delay:88}));await job;
  assert.doesNotMatch(text(h.el('nodes')),/88 ms|测试中/);
  assert.equal(h.el('nodes').children[0].children[1].textContent,'—');
});

test('延迟缓存按实例保留，切回和普通刷新不丢失，单测只覆盖目标节点',async()=>{
  let delay=42;
  const h=harness(async url=>isNodes(url)?response({nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]}):url.endsWith('/delay')?response({delay:delay++}):response([a,b]));
  const latency=i=>h.el('nodes').children[i].children[1];
  const switchTo=async i=>{h.el('list').children[i].handlers.click();await tick()};
  await tick();await h.el('measure').handlers.click();
  assert.equal(latency(0).textContent,'42 ms');assert.equal(latency(1).textContent,'43 ms');
  await switchTo(1);assert.equal(latency(0).textContent,'—');
  await latency(0).handlers.click();assert.equal(latency(0).textContent,'44 ms');
  await switchTo(0);await h.ui.load();await tick();
  assert.equal(latency(0).textContent,'42 ms');assert.equal(latency(1).textContent,'43 ms');
  await latency(0).handlers.click();
  assert.equal(latency(0).textContent,'45 ms');assert.equal(latency(1).textContent,'43 ms');
  await switchTo(1);assert.equal(latency(0).textContent,'44 ms');
});

for(const action of ['stop','delete','update'])test(`${action} 成功后仅清理目标实例延迟，失败保留`,async()=>{
  let items=[a,b],finish,fail=true;
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('one'));
    if(url.endsWith('/delay'))return response({delay:url.includes('/a/')?42:84});
    if(options.method==='POST')return new Promise(resolve=>{finish=()=>{
      if(!fail&&action==='stop')items=[{...a,running:false},b];
      if(!fail&&action==='delete')items=[b];
      resolve(fail?failure('失败'):response({}));
    }});
    return response(items);
  });
  const latency=()=>h.el('nodes').children[0].children[1];
  const switchTo=async i=>{h.el('list').children[i].handlers.click();await tick()};
  await tick();await latency().handlers.click();await switchTo(1);await latency().handlers.click();await switchTo(0);
  if(action==='delete'){items=[{...a,running:false},b];await h.ui.load();await tick()}
  const button=()=>h.el(action==='stop'?'power':action==='delete'?'delete':'update');
  if(action!=='delete'){
    const failed=button().handlers.click();finish();await failed;
    assert.equal(latency().textContent,'42 ms');
  }
  fail=false;const job=button().handlers.click();await switchTo(1);finish();await job;await tick();
  assert.equal(latency().textContent,'84 ms');
  if(action==='delete')items=[{...a,running:true},b];
  await h.ui.load();await tick();await switchTo(0);
  assert.equal(latency().textContent,'—');
  await switchTo(1);assert.equal(latency().textContent,'84 ms');
});

for(const action of ['stop','update'])test(`${action} 清理后旧测速不能恢复失效缓存`,async()=>{
  let running=true;const pending=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('one'));
    if(url.endsWith('/delay'))return new Promise(resolve=>pending.push(resolve));
    if(options.method==='POST'){
      if(url.endsWith('/stop'))running=false;
      if(url.endsWith('/start'))running=true;
      return response({});
    }
    return response([{...a,running},b]);
  });
  const latency=()=>h.el('nodes').children[0].children[1];
  await tick();const old=latency().handlers.click();
  await h.el(action==='stop'?'power':'update').handlers.click();await tick();
  if(action==='stop'){await h.el('power').handlers.click();await tick()}
  const current=latency().handlers.click();
  pending[0](response({delay:999}));await old;
  assert.equal(latency().textContent,'测试中…');
  pending[1](response({delay:42}));await current;
  h.el('list').children[1].handlers.click();await tick();
  h.el('list').children[0].handlers.click();await tick();
  assert.equal(latency().textContent,'42 ms');
});

for(const denied of [false,true])test(`旧单测${denied?'拒绝':'成功'}响应不清除新实例同名节点的测试状态`,async()=>{
  const pending=[];
  const h=harness(async url=>isNodes(url)?response(nodeData('one')):url.endsWith('/delay')?new Promise(resolve=>pending.push(resolve)):response([a,b]));
  const latency=()=>h.el('nodes').children[0].children[1];
  await tick();const old=latency().handlers.click();
  h.el('list').children[1].handlers.click();await tick();const current=latency().handlers.click();
  pending[0](denied?{ok:false,status:403,json:async()=>({ok:false})}:response({delay:999}));await old;
  assert.equal(latency().textContent,'测试中…');
  pending[1](response({delay:84}));await current;
  assert.equal(latency().textContent,'84 ms');
  h.el('list').children[0].handlers.click();await tick();assert.equal(latency().textContent,'—');
});

test('mode failures restore the backend mode without rendering private errors',async()=>{
  const h=harness(async url=>isNodes(url)?response({...nodeData('node'),mode:'rule'}):url.endsWith('/mode')?failure('private-token'):response([a]));
  await tick();h.el('mode').value='direct';await h.el('mode').handlers.change();
  assert.equal(h.el('mode').value,'rule');
  assert.equal(h.el('mode').disabled,false);
  assert.match(h.el('notice').textContent,/切换模式失败/);
  assert.doesNotMatch(h.el('notice').textContent,/private-token/);
});

test('stopped instance settings save name, port and LAN access then return to the same instance',async()=>{
  let item={...a,running:false};const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('node'));
    if(url.endsWith('/settings')){
      if(options.method==='POST'){const data=JSON.parse(options.body);writes.push(data);item={...item,...data}}
      return response({...item,source:''});
    }
    return response([item]);
  });
  await tick();await h.el('instance-settings').handlers.click();
  assert.equal(h.el('instance-edit-port').disabled,false);
  assert.equal(h.el('instance-edit-lan').disabled,false);
  h.el('instance-edit-name').value='renamed';h.el('instance-edit-port').value='8080';h.el('instance-edit-lan').checked=true;
  await submit(h.el('instance-form'));
  assert.deepEqual(writes,[{name:'renamed',proxy_port:8080,allow_lan:true}]);
  h.el('settings-back').handlers.click();
  assert.equal(h.el('detail').hidden,false);
  assert.equal(h.el('instance-name').textContent,'renamed');
  assert.match(text(h.el('summary')),/8080.*局域网/);
});

test('同步复制优先使用挂载的 readonly textarea 并恢复焦点及两种选区',async()=>{
  let copied=false,asyncCalls=0;
  const h=harness(async url=>isNodes(url)?response(nodeData('one')):response([a]),undefined,undefined,undefined,undefined,async()=>{asyncCalls++},{execCommand(command,document){
    assert.equal(command,'copy');const area=document.body.children[0];
    assert.equal(area.tag,'textarea');assert.equal(area.readOnly,true);
    assert.equal(document.activeElement,area);assert.equal(area.selectionEnd,area.value.length);
    assert.equal(area.value,'http://127.0.0.1:7890');copied=true;return true;
  }});
  await tick();const input=h.el('search');input.value='abcdef';input.focus();input.setSelectionRange(1,4,'backward');
  const range=h.document.createRange();range.selectNodeContents(input);h.selection.addRange(range);
  const job=h.el('summary').children[0].children[1].children[1].handlers.click();
  assert.equal(copied,true);await job;
  assert.equal(asyncCalls,0);assert.equal(h.document.activeElement,input);
  assert.deepEqual([input.selectionStart,input.selectionEnd,input.selectionDirection],[1,4,'backward']);
  assert.equal(h.selection.getRangeAt(0),range);assert.equal(h.document.body.children.length,0);
});

for(const mode of ['false','throw','absent'])test(`同步复制${mode}且无 clipboard 时选中原地址并提示`,async()=>{
  const dom=mode==='absent'?{}:{execCommand(){if(mode==='throw')throw Error('禁用');return false}};
  const h=harness(async url=>isNodes(url)?response(nodeData('one')):response([a]),undefined,undefined,undefined,undefined,null,dom);
  await tick();const head=h.el('summary').children[0].children[1];await head.children[1].handlers.click();
  assert.match(h.el('notice').textContent,/复制失败，请手动复制地址/);
  assert.equal(h.selection.getRangeAt(0).node,head.children[0]);assert.equal(h.document.body.children.length,0);
});

test('同步复制不支持时才回退异步写入且恢复焦点',async()=>{
  const order=[];const h=harness(async url=>isNodes(url)?response(nodeData('one')):response([a]),undefined,undefined,undefined,undefined,async value=>{order.push(value)},{execCommand(){order.push('sync');return false}});
  await tick();const button=h.el('summary').children[0].children[1].children[1];button.focus();await button.handlers.click();
  assert.deepEqual(order,['sync','http://127.0.0.1:7890']);assert.equal(h.document.activeElement,button);
  assert.match(h.el('notice').textContent,/已复制/);
});

test('同步与异步复制都拒绝时恢复焦点并选中对应 LAN 原地址',async()=>{
  const h=harness(async url=>isNodes(url)?response(nodeData('one')):response([{...a,allow_lan:true,lan_ipv4:['192.168.1.2']}]),undefined,undefined,undefined,undefined,async()=>{throw Error('拒绝')},{execCommand(){return false}});
  await tick();const line=h.el('summary').children[0].children[4],button=line.children[1];button.focus();await button.handlers.click();
  assert.equal(h.document.activeElement,button);assert.equal(h.selection.getRangeAt(0).node,line.children[0]);
  assert.equal(line.children[0].textContent,'http://192.168.1.2:7890');assert.equal(h.document.body.children.length,0);
  assert.match(h.el('notice').textContent,/手动复制地址/);
});

test('创建与设置表单的 LAN 复选框开启需确认，取消回退，关闭不确认',async()=>{
  let calls=0,accepted=false;
  const h=harness(async()=>response([]),undefined,undefined,undefined,undefined,undefined,{confirm(){calls++;return accepted}});
  await tick();
  for(const id of ['lan','instance-edit-lan']){
    const box=h.el(id);box.checked=true;box.handlers.change();assert.equal(box.checked,false);
    accepted=true;box.checked=true;box.handlers.change();assert.equal(box.checked,true);
    box.checked=false;box.handlers.change();accepted=false;
  }
  assert.equal(calls,4);
});

for(const single of [false,true])for(const invalidJSON of [false,true])test(`403 ${single?'单个':'批量'}测速停止且不标记节点失败，JSON异常=${invalidJSON}`,async()=>{
  let calls=0;
  const h=harness(async url=>{
    if(isNodes(url))return response({nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]});
    if(url.endsWith('/delay')){calls++;return {ok:false,status:403,json:async()=>{if(invalidJSON)throw Error('网关 HTML');return {ok:false,error:'private-token',code:'untrusted_origin'}}}}
    return response([a]);
  });
  await tick();await (single?h.el('nodes').children[0].children[1]:h.el('measure')).handlers.click();
  assert.equal(calls,1);assert.match(h.el('notice').textContent,/访问来源未获授权，请检查应用访问地址/);
  assert.doesNotMatch(text(h.el('nodes')),/测速失败|测试中/);assert.doesNotMatch(h.el('notice').textContent,/private-token/);
  assert.equal(h.el('measure').disabled,false);
});

test('网络超时继续逐个测速',async()=>{
  const calls=[];const h=harness(async(url,options)=>{
    if(isNodes(url))return response({nodes:['one','two'].map(name=>({name,type:'ss'})),groups:[]});
    if(url.endsWith('/delay')){calls.push(JSON.parse(options.body).node);throw Error('timeout private-token')}
    return response([a]);
  });
  await tick();await h.el('measure').handlers.click();assert.deepEqual(calls,['one','two']);
  assert.match(text(h.el('nodes')),/测速失败.*测速失败/);assert.doesNotMatch(text(h.el('nodes')),/private-token/);
});

test('request 保留安全 status/code，包括非 JSON 的 403',async()=>{
  for(const invalidJSON of [false,true]){
    const h=harness(async()=>({ok:false,status:403,json:async()=>{if(invalidJSON)throw Error();return {ok:false,error:'private-token',code:'untrusted_origin'}}}));
    await assert.rejects(h.ui.request('instances',{},true),e=>e.status===403&&e.code===(invalidJSON?'invalid_response':'untrusted_origin')&&!/private-token/.test(e.message));
  }
});

for(const kind of ['403','network','validation'])test(`订阅更新区分 ${kind} 且不显示秘密`,async()=>{
  const h=harness(async url=>{
    if(isNodes(url))return response(nodeData('one'));
    if(url.endsWith('/update')){
      if(kind==='network')throw Error('private-token');
      return {ok:false,status:kind==='403'?403:400,json:async()=>({ok:false,error:'private-token',code:'invalid_config'})};
    }
    return response([{...a,has_source:kind==='403'?false:true}]);
  });
  await tick();await h.el('update').handlers.click();
  assert.match(h.el('notice').textContent,kind==='403'?/访问来源未获授权，请检查应用访问地址/:kind==='network'?/网络连接失败/:/后端校验/);
  assert.doesNotMatch(h.el('notice').textContent,/private-token/);
});

test('LAN 开启取消不请求，确认后提示 restarted，关闭不确认',async()=>{
  let accepted=false,enabled=false,confirmCalls=0;const writes=[];
  const h=harness(async(url,options)=>{
    if(isNodes(url))return response(nodeData('one'));
    if(url.endsWith('/lan')){enabled=JSON.parse(options.body).enabled;writes.push(enabled);return response({restarted:true})}
    return response([{...a,allow_lan:enabled}]);
  },undefined,undefined,undefined,undefined,undefined,{confirm(message){confirmCalls++;assert.match(message,/可信网络/);assert.match(message,/无认证/);assert.match(message,/公网/);assert.match(message,/防火墙/);return accepted}});
  await tick();const toggle=()=>h.el('summary').children[0].children[2].children[0];
  toggle().checked=true;await toggle().handlers.change();assert.equal(writes.length,0);assert.equal(toggle().checked,false);
  accepted=true;toggle().checked=true;await toggle().handlers.change();assert.deepEqual(writes,[true]);assert.match(h.el('notice').textContent,/已重启/);
  toggle().checked=false;await toggle().handlers.change();assert.deepEqual(writes,[true,false]);assert.equal(confirmCalls,2);
  assert.doesNotMatch(html,/只有订阅配置了代理认证|需要订阅配置代理认证/);
});
