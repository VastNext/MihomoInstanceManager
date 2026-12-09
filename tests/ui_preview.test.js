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
  t, EN, applyLanguage, saveLanguage, init, render, settingsView, mainView, otherView,
  submitCreate, renderCore, confirmBox, deleteInstance, saveSettings, installCore,
  summaryMetric, portError, updateSummaryDom, openErrorDialog, loadLog, call,
  setLanguage: v => { uiLanguage = v; },
  setPage: v => { page = v; },
  setRules: v => { rules = v; },
  getLanguage: () => uiLanguage,
  setDyn: v => { dyn = v; },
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
    getAttribute(name) { return this[name]; },
  };
  return el;
}

function loadUi() {
  const elements = new Map();
  const document = {
    documentElement: { lang: '' },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, makeElement(id));
      return elements.get(id);
    },
    querySelectorAll(selector) {
      return [...elements.values()].filter(el => selector === '[data-i18n]' ? el.dataset.i18n :
        selector.startsWith('[data-i18n-') && el[selector.slice(1, -1)]);
    },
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

test('国际化不遍历或替换用户 DOM 文本', () => {
  assert.doesNotMatch(script, /createTreeWalker|MutationObserver/);
  assert.match(html, /data-i18n/);
});

test('页面标题随语言切换', () => {
  assert.match(script, /document\.title=uiLanguage==='en'\?'Mihomo Multi-Instance Manager':'Mihomo 多实例管理器'/);
});

test('全部显式界面词条都有英文翻译和一致的参数', () => {
  const ui = loadUi();
  const keys = [...script.matchAll(/\bt\((['"])([^'"\n]+)\1/g)].map(m => m[2]);
  keys.push(...[...html.split('<script>')[0].matchAll(/data-i18n(?:-[\w-]+)?="([^"]+)"/g)].map(m => m[1]));
  for (const key of new Set(keys)) {
    assert.ok(Object.hasOwn(ui.EN, key), `缺少英文词条：${key}`);
    const params = s => [...s.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort();
    assert.deepEqual(params(ui.EN[key]), params(key), `参数不一致：${key}`);
  }
});

test('仅翻译标记元素，双向切换静态文本和属性，不改用户输入', () => {
  const ui = loadUi();
  const label = ui.getEl('marked'); label.dataset.i18n = '实例名称';
  const input = ui.getEl('new-name'); input.value = '启动失败';
  input['data-i18n-placeholder'] = '例如：开发工具';
  input.setAttribute = (name, value) => { input[name] = value; };
  const user = ui.getEl('user-node'); user.textContent = '启动失败';
  ui.setLanguage('en'); ui.applyLanguage();
  assert.equal(label.textContent, 'Instance name');
  assert.equal(input.placeholder, 'For example: Development tools');
  assert.equal(input.value, '启动失败');
  assert.equal(user.textContent, '启动失败');
  ui.setLanguage('zh-CN'); ui.applyLanguage();
  assert.equal(label.textContent, '实例名称');
  assert.equal(input.placeholder, '例如：开发工具');
});

test('启动先加载英文再渲染，保存语言切回中文并明确重启要求', async () => {
  const ui = loadUi();
  const calls = [];
  let language = 'en';
  ui.setCall(async (name, value) => {
    calls.push(name);
    if (name === 'get_app_settings') return { language, resolved_language: language };
    if (name === 'set_language') { language = value; return value; }
    if (name === 'list_instances') return [];
    if (name === 'core_info') return { installed: false };
    return 'exit';
  });
  await ui.init();
  assert.equal(calls[0], 'get_app_settings');
  assert.equal(ui.getLanguage(), 'en');
  assert.match(ui.getEl('main').innerHTML, /No instances yet/);
  ui.setPage('settings');
  ui.getEl('language-choice').value = 'zh-CN';
  await ui.saveLanguage();
  assert.equal(ui.getLanguage(), 'zh-CN');
  assert.match(ui.getEl('main').innerHTML, /界面语言/);
  assert.match(ui.getEl('language-status').textContent, /重启/);
});

test('英文各页面所有分支不漏中文，原始规则与日志数据保留', async () => {
  const ui = readyUi(); ui.setLanguage('en');
  const clean = { ...instance, name: 'Development', source_label: 'Subscription' };
  ui.setInstances([clean]);
  for (const running of [true, false]) {
    for (const name of ['代理', '连接', '规则', '日志', '设置']) {
      ui.setTab(name);
      const markup = ui.mainView({ ...clean, running, allow_lan: true, lan_ipv4: ['192.168.1.2'] });
      assert.doesNotMatch(markup.replace(/data-(?:tab|mode)="[^"]*"/g, ''), /[\u3400-\u9fff]/, name);
    }
  }
  ui.setTab('规则'); ui.setRules([{ type: 'DOMAIN', payload: '用户规则', proxy: '启动失败' }]);
  assert.match(ui.otherView(clean), /用户规则/);
  ui.setTab('日志');
  ui.setCall(async () => '启动失败 用户核心日志 <raw>');
  await ui.loadLog();
  assert.equal(ui.getEl('log-box').textContent, '启动失败 用户核心日志 <raw>');
  ui.setCall(async () => { throw new Error('<raw>'); });
  await ui.loadLog();
  assert.equal(ui.getEl('log-box').textContent, 'Could not read logs: <raw>');
});

test('英文动态界面完整翻译且用户节点名称和参数安全转义', () => {
  const ui = readyUi();
  ui.setLanguage('en');
  const dangerous = '启动失败 <img src=x onerror="bad()"> & \' 节点';
  ui.setInstances([{ ...instance, name: dangerous }]);
  ui.setProxyData({ mode: 'rule', groups: [{ name: '规则', type: 'Selector', now: dangerous, all: [dangerous] }] });
  ui.setGroup('规则');
  const markup = ui.mainView({ ...instance, name: dangerous });
  assert.match(markup, /Instance Settings/);
  assert.match(markup, /Stop Instance/);
  assert.doesNotMatch(markup, />实例设置<|>代理策略<|搜索节点/);
  ui.renderNodes();
  const nodes = ui.getEl('nodes').innerHTML;
  assert.match(nodes, /启动失败 &lt;img/);
  assert.doesNotMatch(nodes, /<img|onerror="bad/);
  assert.match(nodes, /Retest latency/);
  ui.setLanguage('zh-CN');
  assert.match(ui.mainView(instance), /实例设置/);
});

test('英文状态、错误、确认参数和设置页面使用显式翻译', async () => {
  const ui = readyUi();
  ui.setLanguage('en');
  assert.equal(ui.latencyInfo({ status: 'queued' }).text, 'Queued…');
  assert.equal(ui.portError(7890, 19093), 'This port is reserved for an existing proxy. Choose another port.');
  assert.match(ui.settingsView(), /Follow Windows system language/);
  ui.openErrorDialog({ ...instance, name: '用户名字' });
  assert.match(ui.getEl('err-notice').textContent, /用户名字.*failed to start/);
  ui.setCall(async () => { throw new Error('disk unavailable'); });
  await ui.loadCloseBehavior();
  assert.equal(ui.getEl('close-behavior-status').textContent, 'Could not load: disk unavailable');
});

test('英文删除确认保留用户名称，取消不调用后端', async () => {
  const ui = readyUi(); ui.setLanguage('en');
  const name = '启动失败 <script> & {name}';
  ui.setInstances([{ ...instance, name }]);
  let calls = 0; ui.setCall(async () => { calls++; });
  const done = ui.deleteInstance(instance.id);
  assert.equal(ui.getEl('confirm-title').textContent, 'Delete Instance');
  assert.equal(ui.getEl('confirm-text').textContent, `Delete “${name}” and its local configuration and logs? This cannot be undone.`);
  ui.getEl('confirm-cancel').onclick(); await done;
  assert.equal(calls, 0);
});

test('英文测速进度、汇总和失败提示不漏译', async () => {
  const ui = readyUi(); ui.setLanguage('en');
  ui.setCall(async () => ({ status: 'timeout' }));
  await ui.testDelay();
  assert.match(ui.getEl('toast').textContent, /Latency test complete: success 0 · timeout 5 · failed 0/);
  assert.equal(ui.normalizeDelayResult(null).error, 'Unrecognized latency result');
  ui.setCall(async () => { throw new Error('原始诊断'); });
  await ui.installCore();
  assert.equal(ui.getEl('toast').textContent, 'Core download failed: 原始诊断');
});

test('英文表单错误和语言保存失败保持选择一致', async () => {
  const ui = readyUi(); ui.setLanguage('en');
  ui.getEl('new-name').value = 'name';
  ui.getEl('source-type').value = 'url';
  ui.getEl('new-url').value = 'invalid';
  ui.getEl('new-port').value = 17891; ui.getEl('new-control').value = 19094;
  await ui.submitCreate({ preventDefault() {} });
  assert.equal(ui.getEl('form-error').textContent, 'Enter an HTTP or HTTPS subscription URL.');
  assert.equal(ui.portError(0, 19093), 'Ports must be integers from 1 to 65535.');
  ui.getEl('language-choice').value = 'zh-CN';
  ui.setCall(async () => { throw new Error('permission denied'); });
  await ui.saveLanguage();
  assert.equal(ui.getLanguage(), 'en');
  assert.equal(ui.getEl('language-status').textContent, 'Could not save language setting: permission denied');
});

test('表单使用应用自己的本地化校验，不依赖浏览器系统语言', () => {
  assert.match(html, /id="create-form" novalidate/);
  assert.match(script, /id="settings" novalidate/);
});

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
  const editAt = script.indexOf('id="edit">');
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
  assert.match(script, /coreInfo\.path\|\|t\('尚未安装，路径未知'\)/);
});
