'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const HTML_PATH = path.join(__dirname, '..', 'ui-preview.html');
const html = fs.readFileSync(HTML_PATH, 'utf8');
const css = (html.match(/<style>([\s\S]*?)<\/style>/) || ['', ''])[1];
const script = (html.match(/<script>([\s\S]*?)<\/script>/) || ['', ''])[1];

const HOOK = `
;globalThis.__uiTestHook = {
  normalizeDelayResult, latencyRank, latencyInfo,
  testDelay, retestNode, testNodeDelay, renderNodes,
  loadCloseBehavior, saveCloseBehavior,
  loadAppSettings, saveDownloadProxy, openCreate,
  getEl: id => $(id),
  setInstances: v => { instances = v; },
  setCurrent: v => { current = v; },
  setTab: v => { tab = v; },
  setGroup: v => { groupName = v; },
  setProxyData: v => { proxyData = v; },
  setCall: fn => { call = fn; },
  setLatency: v => { latency = v; },
  bumpGen: () => { latencyGen++; },
  getState: () => ({ latency: { ...latency }, busy: latencyBusy, gen: latencyGen }),
};
`;

function makeElement(id) {
  const el = {
    id,
    textContent: '',
    innerHTML: '',
    value: '',
    disabled: false,
    hidden: false,
    style: {},
    dataset: {},
    onclick: null,
    onchange: null,
    onsubmit: null,
    querySelector: () => null,
    querySelectorAll: () => [],
    classList: { add() {}, remove() {}, toggle() {} },
    close() {},
    showModal() {},
    reset() {},
    setAttribute() {},
  };
  return el;
}

function loadUi() {
  const elements = new Map();
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, makeElement(id));
      return elements.get(id);
    },
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener() {},
  };
  const window = {
    addEventListener() {},
    setTimeout: () => 0,
    clearTimeout() {},
  };
  const context = vm.createContext({
    window,
    document,
    console,
    setTimeout: () => 0,
    clearTimeout: () => {},
    setInterval: () => 0,
  });
  vm.runInContext(script + HOOK, context, { filename: 'ui-preview.inline.js' });
  return context.__uiTestHook;
}

const instance = {
  id: 'a',
  name: '开发工具',
  source_type: 'url',
  source_label: '远程订阅',
  proxy_port: 17890,
  controller_port: 19093,
  running: true,
  error: '',
};

const proxyData = {
  mode: 'rule',
  groups: [
    { name: 'G', type: 'Selector', now: 'n1', all: ['n1', 'n2', 'n3', 'n4', 'n5'] },
  ],
};

const tick = () => new Promise(resolve => setImmediate(resolve));

function readyUi() {
  const ui = loadUi();
  ui.setInstances([instance]);
  ui.setCurrent(instance.id);
  ui.setTab('代理');
  ui.setGroup('G');
  ui.setProxyData(proxyData);
  return ui;
}

test('桌面布局：内容区占满可用宽高，左右区域各自独立滚动', () => {
  assert.match(css, /html,body\{height:100%\}/);
  assert.match(css, /body\{margin:0;overflow:hidden/);
  assert.match(css, /\.app\{[^}]*height:100vh[^}]*height:100dvh/);
  const contentRule = (css.match(/\.content\{[^}]*\}/) || [''])[0];
  assert.ok(contentRule, '存在 .content 规则');
  assert.doesNotMatch(contentRule, /max-width/);
  assert.match(contentRule, /width:100%/);
  assert.match(contentRule, /overflow-y:auto/);
  assert.match(css, /\.side-main\{[^}]*min-height:0[^}]*overflow-y:auto/);
  assert.match(css, /\.shell\{[^}]*display:flex[^}]*flex-direction:column/);
});

test('小窗口仍可整体滚动，恢复响应式布局', () => {
  const mobile = (css.match(/@media\(max-width:700px\)\{[\s\S]*?\}\}/) || [''])[0];
  assert.ok(mobile, '存在 700px 媒体查询');
  assert.match(mobile, /body\{overflow-y:auto\}/);
  assert.match(mobile, /\.app\{display:block/);
  assert.match(mobile, /\.side-main\{overflow:visible\}/);
});

test('侧栏包含固定全局设置入口，关闭行为移入全局设置页', () => {
  assert.match(html, /<div class="side-main">/);
  assert.match(html, /<div class="side-entry">/);
  assert.match(html, /id="nav-settings"/);
  assert.match(html, /⚙ 全局设置/);
  assert.match(script, /id="close-behavior"/);
  assert.match(script, /<option value="exit">/);
  assert.match(script, /<option value="tray">/);
  assert.match(script, /id="close-behavior-status"/);
});

test('normalizeDelayResult 规范化各状态', () => {
  const ui = loadUi();
  assert.deepEqual({ ...ui.normalizeDelayResult({ status: 'ok', delay: 88 }) }, { status: 'ok', delay: 88 });
  assert.equal(ui.normalizeDelayResult({ status: 'timeout' }).status, 'timeout');
  assert.equal(ui.normalizeDelayResult({ status: 'error', error: 'x' }).status, 'error');
  assert.equal(ui.normalizeDelayResult({ status: 'ok' }).status, 'error');
  assert.deepEqual({ ...ui.normalizeDelayResult(42) }, { status: 'ok', delay: 42 });
  assert.equal(ui.normalizeDelayResult(null).status, 'error');
});

test('latencyRank 将成功结果按延迟升序，异常结果靠后', () => {
  const ui = loadUi();
  const ranks = {
    ok50: ui.latencyRank({ status: 'ok', delay: 50 }),
    ok200: ui.latencyRank({ status: 'ok', delay: 200 }),
    timeout: ui.latencyRank({ status: 'timeout' }),
    error: ui.latencyRank({ status: 'error' }),
    testing: ui.latencyRank({ status: 'testing' }),
  };
  assert.ok(ranks.ok50 < ranks.ok200);
  assert.ok(ranks.ok200 < ranks.timeout);
  assert.ok(ranks.timeout < ranks.error);
  assert.ok(ranks.error < ranks.testing);
});

test('批量队列标为排队中，执行时区分测试中', () => {
  const ui = loadUi();
  assert.equal(ui.latencyInfo({ status: 'queued' }).text, '排队中…');
  assert.equal(ui.latencyInfo({ status: 'testing' }).text, '测试中…');
});

test('运行中也可提交订阅更新，不再先要求停止实例', () => {
  assert.doesNotMatch(script, /if\(x\.running\)\{toast\('更新配置前请先停止/);
  assert.match(script, /await call\('update_subscription',id\)/);
});

test('切换实例时动态请求过期仍释放轮询锁', () => {
  assert.match(script, /finally\{polling=false\}/);
});

test('批量测试逐节点调用 test_node_delay，并发不超过 4 并汇总状态', async () => {
  const ui = readyUi();
  const pending = [];
  let active = 0;
  let maxActive = 0;
  const started = [];
  ui.setCall((name, id, node) => {
    assert.equal(name, 'test_node_delay');
    assert.equal(id, instance.id);
    active += 1;
    maxActive = Math.max(maxActive, active);
    started.push(node);
    return new Promise(resolve => {
      pending.push({ node, resolve: value => { active -= 1; resolve(value); } });
    });
  });

  const done = ui.testDelay();
  await tick();
  assert.equal(started.length, 4, '首批只启动 4 个请求');
  assert.ok(maxActive <= 4);
  assert.equal(ui.getEl('test').textContent, '已完成 0/5');

  const answers = {
    n1: { status: 'ok', delay: 80 },
    n2: { status: 'timeout' },
    n3: { status: 'error', error: 'boom' },
    n4: { status: 'ok', delay: 240 },
    n5: { status: 'ok', delay: 30 },
  };
  while (pending.length) {
    const item = pending.shift();
    item.resolve(answers[item.node]);
    await tick();
    if (started.length < 5 || pending.length) {
      assert.match(ui.getEl('test').textContent, /已完成 \d\/5/);
    }
  }
  await done;

  const state = ui.getState();
  assert.equal(state.busy, false);
  assert.deepEqual(started.sort(), ['n1', 'n2', 'n3', 'n4', 'n5']);
  assert.equal(state.latency.n1.status, 'ok');
  assert.equal(state.latency.n1.delay, 80);
  assert.equal(state.latency.n2.status, 'timeout');
  assert.equal(state.latency.n3.status, 'error');
  assert.equal(state.latency.n3.error, 'boom');
  assert.equal(state.latency.n4.delay, 240);
  assert.equal(state.latency.n5.delay, 30);
  assert.ok(maxActive <= 4, '并发峰值不超过 4');
  assert.match(ui.getEl('toast').textContent, /成功 3 · 超时 1 · 失败 1/);
});

test('切换实例后，进行中的批量结果全部丢弃', async () => {
  const ui = readyUi();
  const pending = [];
  ui.setCall((name, id, node) => new Promise(resolve => {
    pending.push({ node, resolve });
  }));

  const done = ui.testDelay();
  await tick();
  assert.ok(pending.length > 0);
  ui.setCurrent('other');
  ui.bumpGen();
  while (pending.length) {
    pending.shift().resolve({ status: 'ok', delay: 10 });
    await tick();
  }
  await done;

  const state = ui.getState();
  const settled = Object.values(state.latency).filter(v => ['ok', 'timeout', 'error'].includes(v.status));
  assert.equal(settled.length, 0, '实例切换后过时结果不写入');
});

test('单节点点击重新测试只更新该节点', async () => {
  const ui = readyUi();
  ui.setLatency({ n1: { status: 'ok', delay: 50 }, n2: { status: 'ok', delay: 60 } });
  let resolveCall;
  ui.setCall(name => {
    assert.equal(name, 'test_node_delay');
    return new Promise(resolve => { resolveCall = resolve; });
  });

  const done = ui.retestNode('n1');
  await tick();
  assert.equal(ui.getState().latency.n1.status, 'testing');
  assert.equal(ui.getState().latency.n2.status, 'ok');
  resolveCall({ status: 'timeout' });
  await done;

  const state = ui.getState();
  assert.equal(state.latency.n1.status, 'timeout');
  assert.equal(state.latency.n2.delay, 60);
});

test('单节点测试在实例切换后丢弃结果', async () => {
  const ui = readyUi();
  let resolveCall;
  ui.setCall(() => new Promise(resolve => { resolveCall = resolve; }));
  const done = ui.retestNode('n1');
  await tick();
  ui.setCurrent('other');
  ui.bumpGen();
  resolveCall({ status: 'ok', delay: 10 });
  await done;
  assert.notEqual(ui.getState().latency.n1.status, 'ok');
});

test('关闭行为：桥接就绪后读取并写入选择框', async () => {
  const ui = readyUi();
  ui.setCall(async name => {
    assert.equal(name, 'get_close_behavior');
    return 'tray';
  });
  await ui.loadCloseBehavior();
  assert.equal(ui.getEl('close-behavior').value, 'tray');
  assert.equal(ui.getEl('close-behavior-status').textContent, '');
});

test('关闭行为：保存时调用 set_close_behavior，失败时明确提示', async () => {
  const ui = readyUi();
  let saved = null;
  ui.setCall(async (name, value) => {
    if (name === 'set_close_behavior') { saved = value; return true; }
    if (name === 'get_close_behavior') return 'tray';
    return null;
  });
  ui.getEl('close-behavior').value = 'exit';
  await ui.saveCloseBehavior();
  assert.equal(saved, 'exit');
  assert.match(ui.getEl('close-behavior-status').textContent, /已保存/);

  ui.setCall(async () => { throw new Error('无法写入设置'); });
  ui.getEl('close-behavior').value = 'tray';
  await ui.saveCloseBehavior();
  assert.match(ui.getEl('close-behavior-status').textContent, /失败/);
  assert.match(ui.getEl('close-behavior-status').textContent, /无法写入设置/);
  assert.equal(ui.getEl('close-behavior').disabled, false);
});

test('代理页删除右侧检查栏，策略组与节点区占满宽度', () => {
  assert.doesNotMatch(script, /class="inspector"/);
  assert.doesNotMatch(css, /\.inspector\{/);
  assert.doesNotMatch(css, /\.workspace\{/);
  assert.doesNotMatch(script, /应用如何连接/);
  assert.doesNotMatch(script, /隔离边界/);
  assert.doesNotMatch(script, /到期时间/);
  assert.match(script, /<div class="proxy-cols">/);
});

test('更新订阅按钮位于标题操作区、停止实例按钮左侧', () => {
  const editAt = script.indexOf('id="edit">实例设置');
  const updateAt = script.indexOf('<button id="update"');
  const powerAt = script.indexOf('id="power"');
  assert.ok(editAt > -1, '存在实例设置按钮');
  assert.ok(updateAt > editAt, '更新订阅在实例设置之后');
  assert.ok(updateAt < powerAt, '更新订阅在停止实例左侧');
  assert.match(script, /↻ 更新订阅/);
  assert.match(script, /await call\('update_subscription',id\)/);
});

test('摘要区显式提供并复制完整 HTTP 代理 URL', () => {
  assert.match(script, /const localUrl=`http:\/\/127\.0\.0\.1:\$\{x\.proxy_port\}`/);
  assert.match(script, /if\(\$\('copy'\)\)\$\('copy'\)\.onclick=\(\)=>\{const x=inst\(current\);if\(x\)copy\('http:\/\/127\.0\.0\.1:'\+x\.proxy_port\)\}/);
  assert.doesNotMatch(script, /copy\('127\.0\.0\.1:'/);
  assert.doesNotMatch(script, /\$\('copy-url'\)/);
});

test('连接地址字号缩小、局域网开关逐实例调用桥接并提示风险', () => {
  assert.match(html, /\.proxy-address\{font-size:17px/);
  assert.match(html, /id="allow-lan" type="checkbox"/);
  assert.match(script, /call\('set_instance_lan',id,enabled\)/);
  assert.match(script, /Windows 防火墙/);
  assert.match(script, /lan_ipv4/);
  assert.match(script, /copy-lan/);
});

test('局域网复制使用与本机地址一致的图标且保留可访问名称', () => {
  assert.match(script, /b\.textContent='⧉'/);
  assert.match(script, /复制局域网 HTTP 代理 URL/);
});

test('新建实例默认代理端口从 17891 起依次 +1 避开已分配端口', () => {
  const ui = readyUi();
  ui.openCreate();
  assert.equal(ui.getEl('new-port').value, 17891);
  assert.equal(ui.getEl('new-control').value, 19094);

  const five = [1, 2, 3, 4, 5].map(i => ({
    id: 'i' + i, name: '实例' + i, source_type: 'url', source_label: '远程订阅',
    proxy_port: 17890 + i, controller_port: 19092 + i, running: false, error: '',
  }));
  ui.setInstances(five);
  ui.openCreate();
  assert.equal(ui.getEl('new-port').value, 17896);
  assert.equal(ui.getEl('new-control').value, 19098);

  five.push({ id: 'i6', name: '占位', source_type: 'url', source_label: 'x', proxy_port: 17896, controller_port: 19098, running: false, error: '' });
  ui.setInstances(five);
  ui.openCreate();
  assert.equal(ui.getEl('new-port').value, 17897);
  assert.equal(ui.getEl('new-control').value, 19099);
});

test('全局设置页预留后端接口，入口固定在侧栏', () => {
  assert.match(script, /await call\('get_app_settings'\)/);
  assert.match(script, /await call\('set_download_proxy',value\)/);
  assert.match(script, /await call\('open_core_folder'\)/);
  assert.match(script, /await call\('get_close_behavior'\)/);
  assert.match(script, /await call\('set_close_behavior',value\)/);
  assert.match(script, /if\(\$\('nav-settings'\)\)\$\('nav-settings'\)\.onclick/);
  assert.match(script, /function settingsView\(\)/);
});

test('下载代理：读取 get_app_settings 写入输入框，失败明确提示', async () => {
  const ui = readyUi();
  ui.setCall(async name => {
    assert.equal(name, 'get_app_settings');
    return { download_proxy: 'http://127.0.0.1:17890' };
  });
  await ui.loadAppSettings();
  assert.equal(ui.getEl('download-proxy').value, 'http://127.0.0.1:17890');
  assert.equal(ui.getEl('download-proxy-status').textContent, '');

  ui.setCall(async () => { throw new Error('设置尚未就绪'); });
  await ui.loadAppSettings();
  assert.match(ui.getEl('download-proxy-status').textContent, /读取失败/);
  assert.match(ui.getEl('download-proxy-status').textContent, /设置尚未就绪/);

  ui.setCall(async () => ({}));
  await ui.loadAppSettings();
  assert.equal(ui.getEl('download-proxy').value, 'http://127.0.0.1:7890', '未提供时回落到默认代理');
});

test('下载代理：保存调用 set_download_proxy，非法输入与失败均明确提示', async () => {
  const ui = readyUi();
  const saved = [];
  ui.setCall(async (name, value) => {
    if (name === 'set_download_proxy') { saved.push(value); return true; }
    if (name === 'get_app_settings') return { download_proxy: 'http://127.0.0.1:7890' };
    return null;
  });

  ui.getEl('download-proxy').value = ' http://127.0.0.1:17890 ';
  await ui.saveDownloadProxy();
  assert.deepEqual(saved, ['http://127.0.0.1:17890']);
  assert.match(ui.getEl('download-proxy-status').textContent, /已保存/);
  assert.equal(ui.getEl('download-proxy').disabled, false);

  ui.getEl('download-proxy').value = '17890';
  await ui.saveDownloadProxy();
  assert.match(ui.getEl('download-proxy-status').textContent, /http:\/\//);
  assert.equal(saved.length, 1, '非法输入不提交');

  ui.setCall(async () => { throw new Error('无法写入设置'); });
  ui.getEl('download-proxy').value = '';
  await ui.saveDownloadProxy();
  assert.match(ui.getEl('download-proxy-status').textContent, /保存失败/);
  assert.match(ui.getEl('download-proxy-status').textContent, /无法写入设置/);
  assert.equal(ui.getEl('download-proxy').disabled, false);
});

test('设置页响应式：桌面双列，窄屏单列堆叠', () => {
  assert.match(css, /\.settings-grid\{display:grid;grid-template-columns:1fr 1fr;gap:26px;align-items:start\}/);
  const mobile = (css.match(/@media\(max-width:700px\)\{[\s\S]*?\}\}/) || [''])[0];
  assert.match(mobile, /\.settings-grid\{grid-template-columns:1fr\}/);
});

test('设置页提供核心管理：路径展示、打开文件夹、下载更新与更换核心', () => {
  assert.match(script, /id="core-path"/);
  assert.match(script, /if\(\$\('open-core-folder'\)\)\$\('open-core-folder'\)\.onclick/);
  assert.match(script, /if\(\$\('core-install'\)\)\$\('core-install'\)\.onclick=installCore/);
  assert.match(script, /if\(\$\('core-pick'\)\)\$\('core-pick'\)\.onclick=pickCore/);
  assert.match(script, /打开核心文件所在文件夹/);
  assert.match(script, /coreInfo\.path\|\|'尚未安装，路径未知'/);
});
